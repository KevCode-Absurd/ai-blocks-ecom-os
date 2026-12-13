"""Hands-free data: only the days that move come in, and they are written over in place. No Claude task, no click.

Everything older than yesterday is already in the warehouse and is never asked for again. A pull asks only for:

    quick    today so far, and yesterday while it is not final: the account and campaign day rows for [yesterday,
             today] in ONE call each, ad and placement rows for yesterday, the live on/off list, and structure calls
             for campaigns, ad sets and ads that are new or were edited. All in ONE headless Claude run with read-only
             Meta tools (--permission-mode dontAsk, so it can never stop to ask). The store's orders for the same days
             (Metabase straight over its API, the Shopify connector asked only for orders since yesterday 00:00, or a key)
             run at the same time. Today's rows go straight into the warehouse's live_today table (the screens show
             them first); yesterday's are folded into the landing files and the warehouse in place: only the changed
             rows are loaded and only those days of the core tables rebuilt (core/connect/sync.py fold_window).
             Used by the worker every few hours, the console's Refresh button, the Today screen and the app opening.
    nightly  yesterday final (+ today's first minutes), the change log since the last event held, the day's ranking
             snapshot and any short-day repairs; then the other nightly steps (metal prices, the COGS sheet, stock,
             other ad channels) and the full warehouse build, the value rules and the settle check. Monday's nightly
             re-reads the last 7 days once when notifications.yaml refresh.recheck_week is on (Meta credits a purchase
             to the click's day for 7 days), with the breakdowns and the catalogue.
    resync   the owner's "Resync catalog & creatives": the catalogue, every creative and media file not held yet,
             the breakdowns and the change log, then the full build.
    settle   is yesterday right? "Settled" only when Meta has the day, the store has the day, and every
             cross-screen check of core/console/numbers_engine.verify_window passes. Written to
             outputs/sync/settle.json (overwritten); the brief reads it.

Yesterday is final once a pull that included it ran at or after FINAL_AFTER (00:30) today and it settled: from then on a
quick pull asks for today only. Last 7 / 14 day numbers are never pulled: the screens add them up from the warehouse.

Every step is read-only. One pull runs per brand at a time (outputs/sync/.pull.lock, across processes). Sources a
headless run cannot reach (a signed-in browser: Shiprocket, GA4 without a key) are listed as `manual`.

    python -m core.alwayson autosync <brand> quick|nightly|settle
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
STATE = "autosync.json"
LOCK = ".pull.lock"
LOCK_STALE_MIN = 20          # a lock older than this is from a pull that died
FINAL_AFTER = "00:30"        # a pull of yesterday at or after this time today can make yesterday final
RECHECK_DAYS = 7
_RUNS: dict[str, dict] = {}  # brand -> {"thread": ..., "result": ...}: one pull per brand in this process
_GUARD = threading.Lock()
_TIER2_LOCK = threading.Lock()
_TIER2_STATE: dict[str, dict] = {}
_FATAL_PULL_RE = re.compile(
    r"weekly limit|usage limit|limit .{0,20}resets|rate limit|credit balance|not logged in|"
    r"failed to authenticate|oauth session expired|session expired|unauthorized|invalid_token|"
    r"\b401\b|\b403\b|claude_not_found|refused",
    re.I,
)


def _state_path(root: Path) -> Path:
    return Path(root) / "outputs" / "sync" / STATE


def state(root: Path) -> dict:
    try:
        return json.loads(_state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(root: Path, **kv) -> dict:
    s = {**state(root), **kv}
    p = _state_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(s, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(p)
    return s


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def minutes_since_last(root: Path) -> float | None:
    """Minutes since the last pull of any kind (quick, nightly, resync, or the console's Refresh button)."""
    st = state(root)
    times = [(st.get(k) or {}).get("finished") for k in ("quick", "nightly", "resync")]
    log = Path(root) / "outputs" / "sync" / "refresh_log.jsonl"
    try:
        last = log.read_text(encoding="utf-8").strip().splitlines()[-1]
        times.append(json.loads(last).get("finished"))
    except (OSError, ValueError, IndexError):
        pass
    times = [t for t in times if t]
    if not times:
        return None
    return (datetime.now() - datetime.fromisoformat(max(times)[:19])).total_seconds() / 60


def yesterday_final(root: Path, today: date | None = None) -> bool:
    """True once a pull that included yesterday ran at or after FINAL_AFTER today and yesterday settled."""
    today = today or date.today()
    st = state(root)
    s = st.get("settle") or {}
    at = str(st.get("yesterday_pulled_at") or "")
    return (s.get("day") == (today - timedelta(days=1)).isoformat() and bool(s.get("settled"))
            and at[:10] == today.isoformat() and at[11:16] >= FINAL_AFTER)


# ------------------------------------------------------------------ one pull at a time
def _lock_path(root: Path) -> Path:
    return Path(root) / "outputs" / "sync" / LOCK


def running(root: Path) -> dict | None:
    """The pull running now for this brand (in any process), from its lock file: {mode, started, message, pid}."""
    p = _lock_path(root)
    try:
        if (time.time() - p.stat().st_mtime) / 60 > LOCK_STALE_MIN:
            return None
        return json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        return None


def _take_lock(root: Path, mode: str) -> bool:
    p = _lock_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if (time.time() - p.stat().st_mtime) / 60 > LOCK_STALE_MIN:
                    p.unlink()
                    continue
            except OSError:
                continue
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({"mode": mode, "started": _now(), "pid": os.getpid(), "message": "Starting…"}))
        return True
    return False


def _lock_note(root: Path, message: str, stage: str | None = None) -> None:
    p = _lock_path(root)
    try:
        cur = json.loads(p.read_text(encoding="utf-8") or "{}")
        cur.update(message=message, stage=stage, at=_now())
        p.write_text(json.dumps(cur), encoding="utf-8")
    except (OSError, ValueError):
        pass


def _drop_lock(root: Path) -> None:
    try:
        _lock_path(root).unlink()
    except OSError:
        pass


# ------------------------------------------------------------------ pieces
def _write_incoming(root: Path, item: str, part: int, args: dict, text: str, suffix: str = "") -> Path:
    out = Path(root) / "meta" / "incoming" / f"{item}_p{part}{suffix}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"plan_item": item, "input": args, "result_raw": text}, ensure_ascii=False), encoding="utf-8")
    return out


def _pull(run, items: list[dict], root: Path, tries: int = 3, *, fast: bool = False) -> dict:
    """One headless read-only run; retries only transient connector warmup failures, failing fast on quota/auth errors."""
    from core.act import mcp_runner
    r: dict = {}
    model = mcp_runner.model_for(root, fast=fast)
    for attempt in range(1, tries + 1):
        r = run.run_pull(items, cwd=root, timeout=600, model=model)
        err = str(r.get("error") or "")
        if (
            r.get("results")
            or r.get("waiting") == "budget"
            or (err and _FATAL_PULL_RE.search(err))
            or attempt == tries
            or run is not mcp_runner
        ):
            break
        time.sleep(min(6, 3 * attempt))
    return r


def _fold_results(root: Path, items: list[dict], results: list[dict], today: date) -> dict:
    """Split today's rows off the day results (they go to the warehouse's live_today table, never to meta/), save the
    rest to meta/incoming/ as returned, and write the live on/off list now. Returns today's Meta numbers."""
    from core.connect import meta_mcp
    y = today - timedelta(days=1)
    today_ents: dict[str, list] = {}
    got: set[str] = set()
    live_raws, saved = [], 0
    for x in results:
        it = items[x["index"]]
        sfx = "" if x["page"] == 1 else f"_c{x['page']}"
        if it.get("today_split"):
            t_ents, rest, parsed = meta_mcp.split_today(x["text"], today)
            if parsed is None:
                continue
            got.add(it["item"])
            today_ents.setdefault(it["item"], []).extend(t_ents)
            lo = it["window"][0]
            if lo <= str(y):
                args = {**it["args"], "time_range": json.dumps({"since": lo, "until": str(y)})}
                _write_incoming(root, it["item"], it.get("part") or 1, args, json.dumps({**parsed, "ad_entities": rest}), sfx)
                saved += 1
        elif it["item"] == "live_status":
            live_raws.append({"plan_item": "live_status", "input": it["args"], "result_raw": x["text"]})
        else:
            _write_incoming(root, it["item"], it.get("part") or 1, it["args"], x["text"], sfx)
            saved += 1
    out = {"saved": saved, "meta": None, "campaigns": [], "ads": None, "live_status": None}
    from core.console import live_today
    if "account_daily" in got:
        out["meta"] = live_today.meta_totals(json.dumps({"ad_entities": today_ents.get("account_daily") or []}))
    if "campaign_daily" in got:
        out["campaigns"] = live_today.campaign_totals(json.dumps({"ad_entities": today_ents.get("campaign_daily") or []}))
    if "ad_daily" in got:
        out["ads"] = live_today.ad_totals(json.dumps({"ad_entities": today_ents.get("ad_daily") or []}))
    if live_raws:
        try:
            out["live_status"] = meta_mcp.ingest_live_status(root, live_raws)
        except Exception as e:
            out["live_status_error"] = f"{type(e).__name__}: {str(e)[:160]}"
    return out


def _media_rounds(run, root: Path, acct: str, rounds: int, backfill: bool | None) -> dict:
    """Creatives, images and videos of NEW ads only (and new or edited structure), each round one headless run."""
    from core.connect import meta_mcp
    done, saved = [], 0
    for n in range(rounds):
        items = meta_mcp.media_plan(root, acct, backfill=backfill).get("items") or []
        if not items:
            break
        r = _pull(run, items, root, tries=1)
        for x in r.get("results") or []:
            it = items[x["index"]]
            _write_incoming(root, it["item"], it.get("part") or 1, it["args"], x["text"], "" if x["page"] == 1 else f"_c{x['page']}")
            saved += 1
        done.append({"round": n + 1, "calls": len(items), "ok": r.get("ok"), "error": r.get("error"),
                     "seconds": r.get("seconds"), "cost_usd": r.get("cost_usd")})
        if not r.get("ok"):
            break
    return {"saved": saved, "rounds": done}


def _store_since(root: Path, include_y: bool, today: date, recheck: bool, *, delta_only: bool = False) -> tuple[date, date | None]:
    """(first day of the store window, first day for Metabase's daily rows when a day is missing since the last held).
    When delta_only=True (Tier-1 fast refresh), strictly pulls [yesterday, today] (or [today, today] if yesterday is
    already final) so Refresh stays fast; multi-day gaps are filled on Resync or Tier-2 nightly."""
    y = today - timedelta(days=1)
    since = y if include_y else today
    mb_since = None
    if not delta_only:
        try:
            from core.connect.landing import read
            d = read(Path(root) / "inputs" / "store_daily.csv")
            if d is not None and not d.empty:
                last = date.fromisoformat(str(d.date.max())[:10])
                if last + timedelta(days=1) < since:
                    mb_since = last + timedelta(days=1)
        except Exception:
            pass
        if recheck:
            since = min(since, y - timedelta(days=13))      # cancellations and refunds keep changing a day for ~2 weeks
    return since, mb_since


def tier2_status(root: Path) -> dict:
    """Current background Tier-2 enrichment state for this brand (non-blocking, separate from Tier-1 KPI refresh)."""
    k = str(Path(root).resolve())
    with _TIER2_LOCK:
        st = _TIER2_STATE.get(k)
        return dict(st) if st else {"state": "idle", "stage": None, "started": None, "finished": None}


def schedule_tier2(
    root: Path,
    *,
    acct: str = "",
    today: date | None = None,
    include_creatives: bool = True,
    include_nightly: bool = False,
) -> dict:
    """Run non-critical secondary enrichments asynchronously in the background AFTER Tier-1 numeric KPIs have landed:
    new-ad creative metadata/thumbnails, cross-screen verification cache, stock/COGS/calendar, and value rules.
    Never blocks the Refresh button or UI KPI rendering, and skips cleanly if already running for this brand."""
    root = Path(root).resolve()
    k = str(root)
    if os.environ.get("ECOMOS_AI_OFF") == "1" or os.environ.get("PYTEST_CURRENT_TEST"):
        return tier2_status(root)
    with _TIER2_LOCK:
        cur = _TIER2_STATE.get(k) or {}
        if cur.get("state") == "running":
            return dict(cur)
        st = {"state": "running", "stage": "queued", "started": _now(), "finished": None, "error": None}
        _TIER2_STATE[k] = st

    day = today or date.today()

    def _set(stage: str | None = None, **kw) -> None:
        with _TIER2_LOCK:
            d = _TIER2_STATE.setdefault(k, {})
            if stage is not None:
                d["stage"] = stage
            d.update(kw)

    def _bg() -> None:
        try:
            # 1-2. the verification cache and new-ad creatives: in a child process (its memory goes back when it ends)
            from core.alwayson import sync_child
            if sync_child.use_child():
                def on_event(ev: dict) -> None:
                    if ev.get("event") == "stage":
                        _set(ev.get("stage"))
                    elif ev.get("event") == "clear_caches":
                        _clear_caches(root)
                sync_child.call("tier2_heavy", {"root": str(root), "acct": acct, "today": day.isoformat(),
                                                "include_creatives": include_creatives}, on_event=on_event)
            else:
                _tier2_heavy(root, acct, day, include_creatives, _set)

            # 3. Nightly secondary tables (metal prices, COGS diff, stock, playbooks, value rules)
            if include_nightly:
                _set("enrich")
                try:
                    from core.engine.cost_index import update_daily
                    update_daily(root)
                except Exception:
                    pass
                try:
                    from core.console import playbooks
                    playbooks.refresh_if_due(root)
                except Exception:
                    pass
                _set("value_rules")
                try:
                    _value_rules(root)
                except Exception:
                    pass
                _clear_caches(root)
            _set("done", state="done", finished=_now())
        except Exception as e:
            _set("error", state="error", error=f"{type(e).__name__}: {str(e)[:200]}", finished=_now())

    threading.Thread(target=_bg, name=f"tier2-enrich-{root.name}", daemon=True).start()
    return tier2_status(root)


def _tier2_heavy(root: Path, acct: str, day: date, include_creatives: bool, set_stage) -> None:
    """Tier-2 steps 1 and 2: the cross-screen verification cache, then new-ad creatives folded in (only when genuinely
    new ad/adset/campaign IDs appeared). Each step is best-effort."""
    # 1. Cross-screen verification cache (was blocking every quick pull synchronously)
    set_stage("verify")
    try:
        from core.console import numbers_engine
        numbers_engine.write_last_verify(root)
    except Exception:
        pass

    # 2. New-ad creatives & thumbnails (ONLY when genuinely new ad/adset/campaign IDs appeared)
    if include_creatives and acct:
        try:
            from core.act import mcp_runner
            from core.connect import meta_api_runner, meta_mcp, meta_structure, sync as S
            new_ids = meta_structure.new_structure_ids(root, day)
            run_ = meta_api_runner.for_brand(root) or mcp_runner
            # The token route and Direct Python MCP cost $0: new ads' creatives come in now. On the Claude CLI route a run
            # is a model call, so they wait for the next pull's one call (window_plan) instead of a second run here.
            can_meta = run_.can_run(root) if hasattr(run_, "can_run") else bool(run_.find_claude())
            if any(new_ids.values()) and not uses_model(run_, root) and can_meta:
                set_stage("creatives")
                _media_rounds(run_, root, acct, 1, backfill=False)
                if (root / "meta" / "incoming").exists():
                    stats = meta_mcp.ingest(root, today=day)
                    touched = (stats or {}).pop("touched", {}) if stats else {}
                    fresh = list((stats or {}).pop("new_creative_ids", None) or [])
                    if touched:
                        S.fold_window(root, touched, store_landed=False, structure=True)
                        _clear_caches(root)
                    if fresh:
                        check_new_creatives(root, fresh)
        except Exception:
            pass


def uses_model(run, root: Path | None = None) -> bool:
    """True when a pull through this runner is a model call (Claude CLI); False for the token route
    (core/connect/meta_api_runner.GraphRunner) or zero-LLM direct Python MCP ($0)."""
    try:
        from core.connect import meta_api_runner
        if isinstance(run, meta_api_runner.GraphRunner):
            return False
    except Exception:
        pass
    if root is not None and hasattr(run, "uses_direct_mcp"):
        try:
            if run.uses_direct_mcp(root):
                return False
        except Exception:
            pass
    return True


def check_new_creatives(root: Path, creative_ids: list[str]) -> dict:
    """Hand the creative ids a sync stored for the first time to the coherence check (core.engine.coherence.check_new:
    a meaning check of each new ad against its landing page). Best effort: a missing or failing check never fails the pull."""
    ids = sorted({str(i) for i in creative_ids if str(i)})
    if not ids:
        return {"skipped": "no new creatives"}
    try:
        from core.engine import coherence
        fn = getattr(coherence, "check_new", None)
        if fn is None:
            return {"skipped": "coherence.check_new is not available yet", "creative_ids": ids}
        res = fn(Path(root), ids)
        return {"ok": True, "creative_ids": ids, "result": res if isinstance(res, (dict, list, str, int, float, type(None))) else str(res)}
    except Exception as e:
        return {"ok": False, "creative_ids": ids, "error": f"{type(e).__name__}: {str(e)[:200]}"}


def _value_rules(root: Path) -> dict:
    script = REPO / "agents" / "d2c-meta-media-buyer" / "skills" / "data-analyst" / "scripts" / "value_rules.py"
    if not script.exists():
        return {"skipped": "no value_rules script"}
    p = subprocess.run([sys.executable, str(script), str(root)], cwd=REPO, capture_output=True, text=True, timeout=900,
                       encoding="utf-8", errors="replace")
    return {"ok": p.returncode == 0, **({} if p.returncode == 0 else {"error": (p.stderr or p.stdout)[-300:]})}


def manual_sources(root: Path) -> list[dict]:
    """Sources only a signed-in browser can reach today: shown in the brief with when they last came in."""
    from core.connect import connections
    c = connections.load(Path(root))
    out = []
    for key, label, f in (("shipping", "Shiprocket", "inputs/source/shiprocket_pull.json"),
                          ("analytics", "Google Analytics", "inputs/source/ga4_pull.txt")):
        sec = c.get(key) or {}
        route = str(sec.get("route") or "")
        if route in ("browser", "aggregator") or (key == "shipping" and route and not connections.env(root).get("SHIPROCKET_EMAIL")):
            p = Path(root) / f
            if p.exists():
                out.append({"source": label, "last": datetime.fromtimestamp(p.stat().st_mtime).date().isoformat(),
                            "how": "needs the signed-in browser (or an API user), so it is not pulled on its own"})
    return out


def _clear_caches(root: Path) -> None:
    for mod, fn in (("core.console.insights", "clear_cache"), ("core.console.bundle", "invalidate_all_caches"),
                    ("core.console.founder_routes", "clear_cache")):
        try:
            getattr(__import__(mod, fromlist=[fn]), fn)()
        except Exception:
            pass


def _log(root: Path, r: dict) -> None:
    """One line per pull in outputs/sync/refresh_log.jsonl (the Log and minutes_since_last read it)."""
    p = Path(root) / "outputs" / "sync" / "refresh_log.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    ms = r.get("meta_store") or {}
    line = {"started": r.get("started"), "finished": r.get("finished"), "state": ms.get("state"), "mode": r.get("mode"),
            "message": ms.get("message"), "pull": r.get("pull"), "timings": r.get("timings"),
            "result": {"days": (r.get("fold") or {}).get("days"), "seconds": r.get("seconds")}}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, default=str) + "\n")


# ------------------------------------------------------------------ what each source last pulled, and when it is next due
WEEKLY_DAYS = 7


def _days_since(entry: dict | None, today: date) -> float:
    try:
        return (today - date.fromisoformat(str((entry or {}).get("last_pulled"))[:10])).days
    except ValueError:
        return 9999


def _first_install(root: Path) -> bool:
    """No Meta days in the warehouse yet: the first nightly runs the full load and build."""
    try:
        from core.memory.warehouse import open_db
        con = open_db(str(Path(root) / "warehouse.duckdb"), read_only=True)
        try:
            return not con.execute("SELECT count(*) FROM main.meta_daily_insights").fetchone()[0]
        finally:
            con.close()
    except Exception:
        return not (Path(root) / "warehouse.duckdb").exists()


def _next_quick(root: Path) -> str:
    try:
        from core.alwayson import notifications
        pol = notifications.load(Path(root))["refresh"]
        if pol.get("on", True):
            return (datetime.now() + timedelta(hours=float(pol.get("every_hours") or 3))).isoformat(timespec="minutes")
    except Exception:
        pass
    return "on Refresh"


def _sources(root: Path, mode: str, r: dict, today: date, include_y: bool, meta_ok: bool, fold_ok: bool,
             weekly_pages: bool) -> dict:
    """outputs/sync/autosync.json `sources`: per source, when it was last pulled, when it is next due, and why it was
    skipped this time. "Pulled once, kept": the catalogue and old creatives are only read again on Resync."""
    now = _now()
    tomorrow_close = f"{today + timedelta(days=1)}T{FINAL_AFTER}"
    src = dict(state(root).get("sources") or {})

    def put(name: str, pulled: bool, next_due: str, why: str | None = None, **kw) -> None:
        cur = dict(src.get(name) or {})
        if pulled:
            cur["last_pulled"] = now
            cur.pop("skipped", None)
        elif why:
            cur["skipped"] = why
        cur.update(next_due=next_due, last_checked=now, **kw)
        src[name] = cur

    nq = _next_quick(root)
    put("meta_today", meta_ok, nq, None if meta_ok else str((r.get("pull") or {}).get("error") or "pull failed"))
    final = yesterday_final(root, today)
    put("meta_yesterday", include_y and meta_ok, tomorrow_close if final else nq,
        None if include_y else "final already: kept", final=final,
        ad_rows="pulled" if (mode != "quick" and include_y and meta_ok) else "at the nightly close only")
    st = r.get("store") or {}
    put("store", bool(st.get("today") or st.get("landed")), nq, st.get("note"))
    fold = r.get("fold") or {}
    fs = fold.get("sources") or {}
    if mode == "quick":
        for name in ("cogs", "stock", "pages"):
            put(name, False, tomorrow_close, "nightly only")
    else:
        put("cogs", fs.get("costs") == "pulled" or bool(fold.get("full")), tomorrow_close,
            None if fs.get("costs") == "pulled" else f"sheet {fs.get('costs') or 'kept'}", sig=fold.get("costs_sig"))
        put("stock", fold_ok, tomorrow_close)
        put("pages", weekly_pages or mode == "resync", str(today + timedelta(days=WEEKLY_DAYS)), None if weekly_pages else "weekly")
        if fold.get("drop_sig"):
            put("store_export", fs.get("store") == "landed", tomorrow_close, None, sig=fold.get("drop_sig"))
    ex = set(r.get("extras") or [])
    put("catalog", "catalog" in ex and meta_ok, "on Resync", None if "catalog" in ex else "on Resync only: kept")
    put("breakdowns", "breakdowns" in ex and meta_ok, "on Resync",
        None if "breakdowns" in ex else "on Resync only: kept")
    put("creatives", bool(r.get("structure_changed") or r.get("media")) or mode == "resync",
        "when new or edited ads appear, or on Resync", None if r.get("structure_changed") else "no new or edited ads: kept")
    return src


# ------------------------------------------------------------------ the engine
def run(root: Path, mode: str = "quick", *, progress=None, today: date | None = None, runner=None,
        force_yesterday: bool = False, include_live_status: bool = True) -> dict:
    """One hands-free pull (quick | nightly | resync). Waits for (and returns) a pull of the same brand already running
    in this process; returns at once with state "busy" when another process holds the brand's pull."""
    root = Path(root).resolve()
    k = str(root)
    with _GUARD:
        cur = _RUNS.get(k)
        mine = cur is None or cur["done"].is_set() or cur["thread"] is threading.current_thread()
        if mine:
            box: dict = {"thread": threading.current_thread(), "result": None, "done": threading.Event()}
            _RUNS[k] = box
    if not mine:
        cur["done"].wait(900)
        return {**(cur.get("result") or {}), "joined": True}
    try:
        if not _take_lock(root, mode):
            other = running(root) or {}
            r = {"mode": mode, "busy": True, "started": _now(), "finished": _now(),
                 "meta_store": {"state": "busy", "message": f"Another pull is running ({other.get('mode', '?')}, "
                                                            f"since {str(other.get('started', ''))[11:16]})."}}
            box["result"] = r
            return r
        try:
            from core.alwayson import sync_child
            if runner is None and sync_child.use_child():
                r = _run_in_child(root, mode, progress=progress, today=today, force_yesterday=force_yesterday,
                                  include_live_status=include_live_status)
            else:
                r = _run(root, mode, progress=progress, today=today, runner=runner, force_yesterday=force_yesterday,
                         include_live_status=include_live_status)
        finally:
            _drop_lock(root)
        box["result"] = r
        return r
    finally:
        box["done"].set()


def _run_in_child(root: Path, mode: str, *, progress, today: date | None, force_yesterday: bool,
                  include_live_status: bool = True) -> dict:
    """_run in a short-lived child process (core/alwayson/sync_child.py): the same steps, files and answer, and its
    memory goes back to Windows when it ends. This process keeps the lock, the progress messages, the cache clears
    and the Tier-2 thread."""
    from core.alwayson import sync_child
    box: dict = {}

    def on_event(ev: dict) -> None:
        kind = ev.get("event")
        if kind == "progress" and progress:
            try:
                progress(ev.get("msg"), ev.get("stage"))
            except Exception:
                pass
        elif kind == "clear_caches":
            _clear_caches(root)
        elif kind == "live_saved":
            from core.console import live_today
            live_today._SNAP_CACHE.pop(str(Path(root).resolve()), None)
        elif kind == "tier2":
            kw = dict(ev.get("kw") or {})
            if kw.get("today"):
                kw["today"] = date.fromisoformat(kw["today"])
            box["tier2"] = schedule_tier2(root, **kw)

    r = sync_child.call("autosync_run", {"root": str(root), "mode": mode, "today": today.isoformat() if today else None,
                                         "force_yesterday": force_yesterday, "include_live_status": include_live_status},
                        on_event=on_event)
    if "tier2" in box:
        r["tier2"] = box["tier2"]
    return r


def _run(root: Path, mode: str, *, progress, today: date | None, runner, force_yesterday: bool,
         include_live_status: bool = True) -> dict:
    from core.act import mcp_runner
    from core.connect import connections, meta_mcp, sync as S
    from core.console import live_today
    today = today or date.today()
    y = today - timedelta(days=1)
    from core.connect import mcp_client, meta_api_runner
    api_run = None
    if runner is None:
        api_run = meta_api_runner.for_brand(root)
        # Zero-cost fallback priority: Direct Meta MCP ($0) -> Read-only Graph API token ($0) -> Claude CLI
        if api_run is None and not mcp_client.is_ready(root, "meta"):
            api_run = meta_api_runner.fallback_for_brand(root)
    run_ = runner or api_run or mcp_runner
    T: dict = {}
    t_all = time.perf_counter()

    def say(msg: str, stage: str) -> None:
        _lock_note(root, msg, stage)
        if progress:
            try:
                progress(msg, stage)
            except Exception:
                pass

    def tick(name: str, t0: float) -> None:
        T[name] = round(time.perf_counter() - t0, 2)

    r: dict = {"mode": mode, "started": _now(), "today": today.isoformat()}
    conn = connections.load(root)
    acct = str((conn.get("meta") or {}).get("account_id") or "")
    route = str((conn.get("meta") or {}).get("route") or "mcp").lower()
    include_y = mode != "quick" or force_yesterday or not yesterday_final(root, today)
    recheck = False
    if mode == "nightly" and today.weekday() == 0:
        try:
            from core.alwayson import notifications
            recheck = bool(notifications.load(root)["refresh"].get("recheck_week"))
        except Exception:
            recheck = False
    srcs = state(root).get("sources") or {}
    weekly_pages = mode == "nightly" and _days_since(srcs.get("pages"), today) >= WEEKLY_DAYS
    extras = {"quick": (), "nightly": ("activity", "rankings", "repair"),
              "resync": ("activity", "breakdowns", "catalog")}.get(mode, ())
    ad_rows = "today" if mode == "quick" else "yesterday"
    r.update(yesterday=include_y, recheck=recheck, extras=list(extras), ad_rows=ad_rows)

    # ---- the store's window, at the same time as Meta when it needs no Claude session
    from core.connect import mcp_client, shopify_mcp
    st_cfg = conn.get("store") or {}
    store_by_claude = (not st_cfg.get("metabase") and st_cfg.get("route") in (None, "csv_drop")
                       and shopify_mcp.can_pull(root, conn)[0] and not mcp_client.is_ready(root, "shopify"))
    since, mb_since = _store_since(root, include_y, today, recheck, delta_only=(mode == "quick"))
    store_box: dict = {}

    def pull_store() -> None:
        t0 = time.perf_counter()
        store_box["r"] = S.fetch_store_window(root, conn, since, today, allow_mcp=runner is None, metabase_since=mb_since)
        tick("store", t0)

    th = None
    if not store_by_claude or route in ("api", "token"):
        th = threading.Thread(target=pull_store, name=f"store-{root.name}", daemon=True)
        th.start()

    # ---- Meta: Tier-1 read-only numeric pull for [yesterday, today] (never historical backfill)
    pull: dict = {}
    meta_ok = False
    is_tier1_quick = (mode == "quick")
    if runner is None and hasattr(run_, "can_run"):
        claude = bool(run_.can_run(root))
    else:
        claude = bool(run_.find_claude()) if hasattr(run_, "find_claude") else True
    by_api = route in ("api", "token") or api_run is not None
    if route in ("api", "token") and runner is None and api_run is None:
        pull = {"route": "api", "skipped": "no META_ACCESS_TOKEN in this brand's .env (Settings > Sources > Meta ads)"}
    elif acct and (claude or by_api):
        t0 = time.perf_counter()
        # Token & speed minimization:
        # - On Claude CLI fallback (`uses_model`), quick pulls stay lean (account + campaign KPIs only).
        # - On Overview refresh (`include_live_status=False`), even $0 routes skip ad_daily + live_status (~2x faster).
        lean_quick = is_tier1_quick and ((runner is None and uses_model(run_, root)) or not include_live_status)
        eff_ad_rows = "none" if lean_quick else ad_rows
        wplan = meta_mcp.window_plan(
            root, acct, today, yesterday=include_y, recheck_days=RECHECK_DAYS if recheck else 0,
            extras=extras, ad_rows=eff_ad_rows,
            max_days=2 if is_tier1_quick else None, include_structure=not is_tier1_quick,
            include_live_status=not lean_quick,
        )
        plan_p = root / "outputs" / "sync" / "meta_window_plan.json"
        plan_p.parent.mkdir(parents=True, exist_ok=True)
        plan_p.write_text(json.dumps(wplan, indent=1), encoding="utf-8")
        items = wplan["items"]
        tick("plan", t0)
        say(f"Reading {len(items)} Meta KPI feeds (read only{', Meta API' if by_api else ''})…", "meta")
        t0 = time.perf_counter()
        res = _pull(run_, items, root, fast=is_tier1_quick)
        tick("meta_pull", t0)
        pull = {"route": "api" if by_api else "mcp", "ok": res.get("ok"), "calls": len(items), "saved": 0, "seconds": res.get("seconds"),
                "cost_usd": res.get("cost_usd"), "error": res.get("error"), "unmatched": len(res.get("unmatched") or []),
                "refused_tools": res.get("refused_tools"), "items": sorted({i["item"] for i in items})}
        t0 = time.perf_counter()
        got = _fold_results(root, items, res.get("results") or [], today)
        pull["saved"] = got["saved"]
        if got["meta"] is not None:
            meta_src = (
                meta_api_runner.ROUTE_LABEL if by_api
                else ("Direct Meta MCP" if res.get("via") == "direct_mcp" else "Meta connector in Claude")
            )
            live_today.save(root, today, meta=live_today.reconcile_snapshot_meta(got["meta"], got["campaigns"]),
                            campaigns=got["campaigns"], ads=got.get("ads"),
                            meta_source=meta_src,
                            cost_usd=res.get("cost_usd"),
                            seconds=res.get("seconds"), live_status=got.get("live_status"))
            say("Today's Meta numbers are in.", "today")
        tick("today_meta_saved", t0)
        meta_ok = bool(res.get("results"))
        # Tier-1 quick defers non-numeric creative/media downloads to Tier-2 async background.
        # Nightly/resync only fetch media rounds when genuinely new IDs exist (never unconditional).
        if not is_tier1_quick:
            from core.connect import meta_structure
            rounds = {"nightly": 2, "resync": 3}.get(mode, 1)
            new_ids = {"x": [1]} if mode == "resync" else meta_structure.new_structure_ids(root, today)
            if meta_ok and any(new_ids.values()) and mode != "resync" and uses_model(run_, root):
                # One model call per pull on the connector route (PRD 21 T6): the creatives and media of the ads this
                # pull made known ride in the next pull's one call (window_plan adds them); never a second run now.
                r["media"] = {"deferred": "next pull", "new": {k: len(v) for k, v in new_ids.items()}}
            elif meta_ok and any(new_ids.values()):
                t0 = time.perf_counter()
                say("New ads came in: reading their settings and creatives…", "creatives")
                r["media"] = _media_rounds(run_, root, acct, rounds, backfill=None if mode == "resync" else False)
                tick("new_items", t0)
    else:
        pull = {"skipped": "no Meta account id" if not acct else "the claude app is not on this computer"}

    # ---- the store (after Meta only when BOTH Meta and Store share a Claude connector)
    if store_by_claude and th is None:
        say("Reading store orders since yesterday…", "store")
        pull_store()
    elif th is not None:
        th.join(300)
    store = store_box.get("r") or {"today": None, "note": "Store not read in time.", "landed": False}
    t0 = time.perf_counter()
    try:
        live_today.save(root, today, store=store.get("today"), store_note=store.get("note"), store_done=True)
    except Exception as e:
        store["save_error"] = f"{type(e).__name__}: {str(e)[:160]}"
    tick("today_store_saved", t0)
    r["pull"], r["store"] = pull, {k: v for k, v in store.items() if k != "pull"}

    # ---- fold into the warehouse, in place (sub-second windowed upsert for yesterday+today)
    say("Updating yesterday + today in the warehouse…" if include_y else "Updating today in the warehouse…", "loading")
    t0 = time.perf_counter()
    new_creatives: list[str] = []
    try:
        stats = meta_mcp.ingest(root, today=today) if (root / "meta" / "incoming").exists() else {}
        touched = (stats or {}).pop("touched", {}) if stats else {}
        new_creatives = list((stats or {}).pop("new_creative_ids", None) or [])
        structure = any(x in (touched.get("_other") or []) for x in ("structure", "creatives", "media_images", "media_videos"))
        r["structure_changed"] = structure
        ingested = {k: (v if isinstance(v, (int, str)) else type(v).__name__) for k, v in (stats or {}).items()}
        if mode == "quick":
            r["fold"] = S.fold_window(
                root, touched, store_landed=bool(store.get("landed")), structure=structure,
                store_window=(str(since), str(today)),
            )
        elif mode == "resync" or _first_install(root):
            # the full load and build: the owner's Resync, or a brand whose warehouse has no days yet
            s = S.sync(root, today=today, store_done=r["store"])
            r["fold"] = {"full": True, "loaded": sum((s.get("loaded") or {}).values()),
                         "waiting_on_owner": s.get("waiting_on_owner"), "days": [str(y), str(y)]}
        else:
            try:
                nc = S.nightly_close(root, touched, today=today, store_done=r["store"], structure=structure,
                                     costs_sig=(srcs.get("cogs") or {}).get("sig"), weekly=weekly_pages,
                                     drop_sig=(srcs.get("store_export") or {}).get("sig"))
                r["fold"] = {"full": False, "days": nc.get("days"), "timings": nc.get("timings"), "sources": nc.get("sources"),
                             "loaded": sum((nc.get("loaded") or {}).values()), "waiting_on_owner": nc.get("waiting_on_owner"),
                             "costs_sig": nc.get("costs_sig"), "drop_sig": nc.get("drop_sig")}
            except Exception as e:
                s = S.sync(root, today=today, no_fetch=True)
                r["fold"] = {"full": True, "fold_error": f"{type(e).__name__}: {str(e)[:200]}",
                             "loaded": sum((s.get("loaded") or {}).values()), "days": [str(y), str(y)]}
        r["fold"]["ingested"] = ingested
        fold_ok = True
    except Exception as e:
        r["fold"] = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
        fold_ok = False
    tick("fold", t0)
    if include_y and meta_ok and fold_ok:
        _save(root, yesterday_pulled_at=_now())
    _clear_caches(root)
    if fold_ok and new_creatives:
        r["coherence_new"] = check_new_creatives(root, new_creatives)

    # ---- Tier-2 secondary steps (deferred to async background in live quick pulls so UI updates immediately)
    if mode != "quick":
        t0 = time.perf_counter()
        r["value_rules"] = _value_rules(root)
        tick("value_rules", t0)
        r["manual"] = manual_sources(root)
    if include_y or mode != "quick":
        t0 = time.perf_counter()
        r["settle"] = settle(root, y)
        tick("settle", t0)
    if runner is not None or mode != "quick":
        t0 = time.perf_counter()
        try:
            from core.console import numbers_engine
            numbers_engine.write_last_verify(root)
        except Exception:
            pass
        tick("verify", t0)
    elif meta_ok and fold_ok:
        r["tier2"] = schedule_tier2(root, acct=acct, today=today, include_creatives=True, include_nightly=False)

    ok_ = meta_ok and fold_ok
    days = f"yesterday ({y}) and today" if include_y else "today"
    msg = (f"Pulled {days} from Meta and the store" if ok_ else
           f"Meta pull failed ({pull.get('error') or pull.get('skipped')})" if not meta_ok else
           f"Pulled, but the warehouse update failed: {r['fold'].get('error')}")
    if store.get("note") and not store.get("today"):
        msg += f" · {store['note']}"
    r["meta_store"] = {"state": "done" if ok_ else "failed", "message": msg + ".", "pull": pull}
    r["seconds"] = round(time.perf_counter() - t_all, 1)
    r["timings"] = T
    r["finished"] = _now()
    _save(root, **{mode: r}, **({"settle": r["settle"]} if "settle" in r else {}))
    _save(root, sources=_sources(root, mode, r, today, include_y, meta_ok, fold_ok, weekly_pages))
    _log(root, r)
    say(msg, "done")
    return r


# ------------------------------------------------------------------ settle: is yesterday right?
def settle(root: Path, day: date | None = None) -> dict:
    root = Path(root)
    y = day or (date.today() - timedelta(days=1))
    ys = y.isoformat()
    reasons = []
    meta_to = store_to = None
    try:
        from core.memory.warehouse import open_db
        con = open_db(str(root / "warehouse.duckdb"), read_only=True)
        try:
            meta_to = con.execute("SELECT max(date) FROM meta_daily_insights WHERE level='account'").fetchone()[0]
            store_to = con.execute("SELECT max(order_date) FROM orders_enriched").fetchone()[0]
        finally:
            con.close()
    except Exception as e:
        reasons.append(f"the warehouse could not be read ({type(e).__name__})")
    meta_to = str(meta_to)[:10] if meta_to else None
    store_to = str(store_to)[:10] if store_to else None
    if not meta_to or meta_to < ys:
        reasons.append(f"Meta has days only up to {meta_to or 'none'}")
    if (not store_to or store_to < ys) and not _store_quiet(root, ys, store_to):
        reasons.append(f"store orders only up to {store_to or 'none'}")
    v = {}
    try:
        from core.console import numbers_engine
        v = numbers_engine.verify_window(root, ys, ys)
        for c in v.get("checks") or []:
            if not c.get("ok") and c.get("severity") == "error":
                reasons.append(f"{c.get('name')}: {c.get('expected')} vs {c.get('actual')}")
    except Exception as e:
        reasons.append(f"the number checks could not run ({type(e).__name__}: {str(e)[:120]})")
    out = {"day": ys, "settled": not reasons, "why_not": reasons, "meta_to": meta_to, "store_to": store_to,
           "numbers": (v.get("canonical") or {}), "checked_at": _now(),
           "checks": {"passed": sum(1 for c in v.get("checks") or [] if c.get("ok")), "total": len(v.get("checks") or [])}}
    p = root / "outputs" / "sync" / "settle.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(p)
    return out


def _store_quiet(root: Path, ys: str, store_to: str | None) -> bool:
    """A day with no store orders is a real quiet day, not missing data, when a store pull landed after the day ended
    and the warehouse already holds every order that pull brought (10 Dec: a brand had its ads paused and a single
    order in four days, and the brief kept saying the numbers were not final)."""
    st = state(root)
    fresh = any(str((st.get(k) or {}).get("started") or "")[:10] > ys and ((st.get(k) or {}).get("store") or {}).get("landed")
                for k in ("quick", "nightly"))
    if not fresh or not store_to:
        return False
    f = root / "inputs" / "orders.csv"
    if not f.exists():
        return False
    try:
        import pandas as pd
        o = pd.read_csv(f, dtype=str)
        if "owner_test" in o.columns:     # the owner's test orders never reach the warehouse
            o = o[o["owner_test"].fillna("").str.lower() != "true"]
        newest = o["created_at"].dropna().str[:10]
        newest = newest[newest <= ys].max() if len(newest) else None
    except Exception:
        return False
    return not newest or str(newest) <= store_to


# ------------------------------------------------------------------ the public runs (the worker calls these)
def quick(root: Path, progress=None, force_yesterday: bool = False, include_live_status: bool = True) -> dict:
    """Today so far, and yesterday while it is not final; written over in place."""
    return run(root, "quick", progress=progress, force_yesterday=force_yesterday, include_live_status=include_live_status)


def nightly(root: Path, progress=None) -> dict:
    """Yesterday final (+ today's first minutes), the change log, then the full nightly close and the settle check."""
    return run(root, "nightly", progress=progress)


def resync(root: Path, progress=None) -> dict:
    """The owner's Resync: catalogue, creatives and media not held yet, breakdowns, then the full build."""
    return run(root, "resync", progress=progress)


def on_open_due(root: Path) -> bool:
    """Should the app pull now that it opened? When refresh is on and the last pull is older than
    notifications.yaml refresh.on_open_if_older_min (default 60), and no pull is running."""
    try:
        from core.alwayson import notifications
        pol = notifications.load(Path(root))["refresh"]
    except Exception:
        pol = {"on": True, "on_open_if_older_min": 60}
    if not pol.get("on", True) or running(root):
        return False
    age = minutes_since_last(root)
    return age is None or age >= float(pol.get("on_open_if_older_min") or 60)


def ok(r: dict) -> bool:
    return (r.get("meta_store") or {}).get("state") == "done"
