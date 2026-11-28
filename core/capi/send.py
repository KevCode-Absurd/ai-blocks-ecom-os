"""Profit to Meta: the owner's master switch, the safety gates, and the batch sender (the maths is core/capi/__init__.py).

Two knobs per brand, in clients/<brand>/tuning.yaml (pack defaults in agents/d2c-meta-media-buyer/tuning.yaml):

    capi.send    false (default) = nothing is ever sent. true = profit events go to Meta from then on.
    capi.route   batch (default) = this computer sends them on each always-on tick (core/alwayson tick -> on_tick)
                 worker          = the Cloudflare worker (workers/profit-capi-worker/) sends them from live store
                                   webhooks; this computer sends nothing

The batch route: every confirmed order paid since the watermark (and no older than Meta's 7-day limit) is priced,
turned into AIB_GrossProfit (+ AIB_GrossProfit_NewCustomer) events, checked against the sent log by event_id, and
posted to Graph API /{dataset_id}/events in batches of up to 1000, with retries and backoff on 429, 5xx and network
errors. Keys come from the brand's .env (META_CAPI_TOKEN, META_DATASET_ID; META_TEST_EVENT_CODE for test sends) and
are never logged. Customer data: only what the store gives, normalised and SHA-256 hashed (email, phone, customer
id); raw values are never written anywhere. The store's own Purchase event is never sent or changed (rules.md R14).

The switch can only be turned on when every gate passes (gates()): keys present, a passing dry run on the last 7
days, the store's Purchase event untouched, and a test-event send the owner pressed. Turning it on is owner-only and
logged (outputs/capi/switch_log.jsonl). Files, all under outputs/capi/:
    sent.jsonl        one line per event Meta accepted (event id, order, value, tier; never customer data)
    errors.jsonl      failed sends (status, Meta's message), redacted
    state.json        watermark, last run
    gate_dry_run.json the last gate dry run; test_send.json the last test-event send

    python -m core.capi gates clients/<brand>        # the checklist
    python -m core.capi send  clients/<brand>        # one batch pass now (does nothing while capi.send is false)
"""

from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import core.capi as capi

API_VERSION = "v25.0"                 # the same Graph version as the worker (wrangler.toml)
GRAPH = "https://graph.facebook.com"
MAX_BATCH = 1000                      # Meta takes up to 1000 events per request
RETRIES = 3
BACKOFF_S = (2, 8, 30)
ROUTES = ("batch", "worker")
ENV_TOKEN, ENV_DATASET, ENV_TEST = "META_CAPI_TOKEN", "META_DATASET_ID", "META_TEST_EVENT_CODE"
GATE_DAYS = 7                         # the dry run covers the last 7 days of orders
FRESH_DAYS = 7                        # a gate result older than this has to be run again
OUR_EVENTS = (capi.EVENT_GP, capi.EVENT_GP_NEW)

Transport = Callable[[str, dict], tuple]   # (url, json body) -> (status, parsed json)


# ------------------------------------------------------------------ files and settings
def folder(root) -> Path:
    p = Path(root) / "outputs" / "capi"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(p: Path, data) -> None:
    p.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str), encoding="utf-8")


def _append(p: Path, rows: list[dict]) -> None:
    if rows:
        with p.open("a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")


def _tail(p: Path, n: int) -> list[dict]:
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines()[-n:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out[::-1]


def env(root) -> dict:
    """The brand's .env as {name: value}. Values stay in memory; callers only ever show the names."""
    p = Path(root) / ".env"
    out = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def keys(root) -> dict:
    e = env(root)
    return {"dataset": bool(e.get(ENV_DATASET)), "token": bool(e.get(ENV_TOKEN)), "test_code": bool(e.get(ENV_TEST))}


def settings(root) -> dict:
    from core.engine.tuning import Tuning  # noqa: PLC0415
    t = Tuning(root)
    route = t.get("capi.route", "batch")
    return {"send": t.get("capi.send", False) is True, "route": route if route in ROUTES else "batch"}


def state(root) -> dict:
    return _read_json(folder(root) / "state.json", {}) or {}


def _put_state(root, **kw) -> dict:
    s = {**state(root), **kw}
    _write_json(folder(root) / "state.json", s)
    return s


def sent_ids(root) -> set[str]:
    """Event ids Meta has already accepted (test sends do not count: they never reach live data)."""
    p = folder(root) / "sent.jsonl"
    out = set()
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not r.get("test") and r.get("event_id"):
                out.add(r["event_id"])
    return out


def _redact(s) -> str:
    try:
        from core import trace  # noqa: PLC0415
        return trace.redact_text(str(s), 500)
    except Exception:  # noqa: BLE001
        return str(s)[:500]


# ------------------------------------------------------------------ the brand's tuning.yaml (owner switch, route)
def _write_tuning(root, key: str, value) -> None:
    import yaml  # noqa: PLC0415
    from core.engine.tuning import Tuning  # noqa: PLC0415
    msg = Tuning(root)._check(f"capi.{key}", value)  # noqa: SLF001
    if msg:
        raise ValueError(msg)
    p = Path(root) / "tuning.yaml"
    raw = p.read_text(encoding="utf-8") if p.exists() else ""
    data = yaml.safe_load(raw) or {}
    data.setdefault("capi", {})[key] = value
    header = "".join(ln for ln in raw.splitlines(True) if ln.startswith("#"))
    p.write_text(header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def set_switch(root, on: bool, by: str, now: datetime | None = None) -> dict:
    """The master switch. On: only when every gate passes; sending starts with orders from the start of today (the
    watermark), never older ones. Off: always allowed. Both are logged with who pressed it."""
    now = now or _now()
    if on:
        g = gates(root, now=now)
        if not g["ready"]:
            raise ValueError("Not turned on. These checks are not done yet: " + "; ".join(x["label"] for x in g["items"] if not x["ok"]))
    _write_tuning(root, "send", bool(on))
    if on:
        local = now.astimezone()
        _put_state(root, watermark=_iso(local.replace(hour=0, minute=0, second=0, microsecond=0)), turned_on_at=_iso(now),
                   turned_on_by=by)
    else:
        _put_state(root, turned_off_at=_iso(now), turned_off_by=by)
    _append(folder(root) / "switch_log.jsonl", [{"at": _iso(now), "on": bool(on), "by": by, "route": settings(root)["route"]}])
    return {"send": settings(root)["send"], "route": settings(root)["route"]}


def set_route(root, route: str, by: str) -> dict:
    if route not in ROUTES:
        raise ValueError(f"route is one of {', '.join(ROUTES)}")
    _write_tuning(root, "route", route)
    _append(folder(root) / "switch_log.jsonl", [{"at": _iso(_now()), "route": route, "by": by}])
    return settings(root)


# ------------------------------------------------------------------ orders and events
CONTACT_COLS = {"email": ("customer_email", "email"), "phone": ("customer_phone", "phone"),
                "zip": ("shipping_zip", "zip", "pincode")}
HASHED_COLS = {"em": ("em_sha256", "email_sha256"), "ph": ("ph_sha256", "phone_sha256")}


def _contacts(root, ids: set[str]) -> dict:
    """Optional customer contact columns the store export may carry, by order id. Read into memory only: raw values
    are hashed by capi.user_data() before they leave, and never written to any file."""
    import pandas as pd  # noqa: PLC0415
    p = Path(root) / "inputs" / "order_lines.csv"
    cols = pd.read_csv(p, nrows=0).columns
    want = {c for grp in (*CONTACT_COLS.values(), *HASHED_COLS.values()) for c in grp if c in cols}
    if not want or not ids:
        return {}
    d = pd.read_csv(p, usecols=["order_id", *sorted(want)], dtype=str)
    d = d[d.order_id.isin(ids)].drop_duplicates("order_id")
    out = {}
    for r in d.to_dict("records"):
        c, h = {}, {}
        for k, names in CONTACT_COLS.items():
            v = next((r[n] for n in names if n in r and isinstance(r[n], str) and r[n].strip()), None)
            if v:
                c[k] = v
        for k, names in HASHED_COLS.items():
            v = next((r[n].strip().lower() for n in names if n in r and isinstance(r[n], str) and len(r[n].strip()) == 64), None)
            if v:
                h[k] = v
        out[r["order_id"]] = {"customer": c, "hashed": h}
    return out


def paid_orders(root, since: datetime | None, now: datetime) -> list[dict]:
    """Confirmed orders created at or after `since` and inside Meta's 7-day window, with any contact data merged in."""
    p = Path(root) / "inputs" / "order_lines.csv"
    if not p.exists():
        return []
    floor = now - timedelta(days=capi.MAX_EVENT_AGE_DAYS)
    since = max(since, floor) if since else floor
    orders = [o for o in capi.orders_from_lines(root, days=capi.MAX_EVENT_AGE_DAYS + 1)
              if (t := _parse(o["created_at"])) is not None and since <= t <= now + timedelta(hours=1)]
    extra = _contacts(root, {o["order_id"] for o in orders})
    for o in orders:
        x = extra.get(o["order_id"])
        if x:
            o["customer"] = {**(o.get("customer") or {}), **x["customer"]}
            if x["hashed"]:
                o["_hashed"] = x["hashed"]
    return orders


def events_for(order: dict, cfg: dict, now_ts: float) -> dict:
    """capi.build_events, plus pre-hashed contact columns. Meta needs the browser's user agent and the page address
    for a `website` event; a store export has neither, so an order without them goes as action_source `other`
    (the worker route, on live webhooks, has them and sends `website`)."""
    r = capi.build_events(order, cfg, now=now_ts)
    out = []
    for e in r["events"]:
        e = {**e, "user_data": dict(e["user_data"])}
        for k, v in (order.get("_hashed") or {}).items():   # already SHA-256 in the export: sent as given
            e["user_data"].setdefault(k, [v])
        if e["action_source"] == "website" and not (e["user_data"].get("client_user_agent") and e.get("event_source_url")):
            e["action_source"] = "other"
            e.pop("event_source_url", None)
        out.append(e)
    r["events"] = out
    return r


MATCH_KEYS = ("em", "ph", "external_id", "fn", "ln", "zp", "client_ip_address", "client_user_agent", "fbp", "fbc")


def matchable(e: dict) -> bool:
    """Meta drops an event it cannot tie to a person: it needs at least one customer field."""
    return any((e.get("user_data") or {}).get(k) for k in MATCH_KEYS)


def check_event(e: dict) -> str | None:
    """None if the event is safe to send; else what is wrong with it."""
    if e.get("event_name") not in OUR_EVENTS:
        return f"event name {e.get('event_name')!r} is not one of ours (the store's Purchase event is never sent)"
    if e.get("action_source") not in (*capi.ACTION_SOURCES, "other"):
        return f"action_source {e.get('action_source')!r} is not one Meta takes"
    if not str(e.get("event_id", "")).startswith(("aib_gp_", "aib_gpnc_")):
        return "event id is not aib_gp_ / aib_gpnc_"
    cd = e.get("custom_data") or {}
    v = cd.get("value")
    if not isinstance(v, (int, float)) or math.isnan(v) or math.isinf(v) or v < 0:
        return f"value {v!r} is not a number of 0 or more"
    if v > (cd.get("revenue") or 0) + 0.01:
        return "value is more than the order's revenue"
    ud = e.get("user_data") or {}
    for k in ("em", "ph", "fn", "ln", "ct", "st", "zp", "country", "external_id"):
        for x in ud.get(k) or []:
            if not (isinstance(x, str) and len(x) == 64 and all(c in "0123456789abcdef" for c in x)):
                return f"user_data.{k} is not a SHA-256 hash"
    return None


# ------------------------------------------------------------------ the transport and the post
def http_post(url: str, body: dict, timeout: float = 30) -> tuple:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310  (a fixed https Graph API URL)
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {"error": {"message": f"HTTP {e.code}"}}


def _retryable(status: int) -> bool:
    return status == 0 or status == 429 or status >= 500


def post_batch(url: str, body: dict, transport: Transport, sleep=time.sleep) -> dict:
    last = {}
    for attempt in range(RETRIES + 1):
        try:
            status, resp = transport(url, body)
        except Exception as e:  # noqa: BLE001  (network: retried)
            status, resp = 0, {"error": {"message": f"{type(e).__name__}: {e}"}}
        resp = resp if isinstance(resp, dict) else {"raw": str(resp)[:300]}
        if 200 <= int(status) < 300:
            return {"ok": True, "status": status, "body": resp, "attempts": attempt + 1}
        last = {"ok": False, "status": status, "body": resp, "attempts": attempt + 1}
        if not _retryable(int(status)) or attempt == RETRIES:
            break
        sleep(BACKOFF_S[min(attempt, len(BACKOFF_S) - 1)])
    return last


def _error_text(res: dict) -> str:
    err = (res.get("body") or {}).get("error") or {}
    msg = err.get("error_user_msg") or err.get("message") or (res.get("body") or {}).get("raw") or f"HTTP {res.get('status')}"
    return _redact(msg)


def send_events(root, events: list[dict], token: str, dataset: str, *, test_code: str | None = None,
                transport: Transport | None = None, sleep=time.sleep, api_version: str = API_VERSION) -> list[dict]:
    """Post events in batches of MAX_BATCH, metered as one tool call. Returns one result per batch."""
    from core import trace  # noqa: PLC0415
    transport = transport or http_post
    url = f"{GRAPH}/{api_version}/{dataset}/events"
    out = []
    with trace.meter("tool", "Meta Conversions API: profit events", root=root, tool="capi_send", via="core.capi.send") as m:
        for i in range(0, len(events), MAX_BATCH):
            chunk = events[i:i + MAX_BATCH]
            body = {"data": chunk, "access_token": token}
            if test_code:
                body["test_event_code"] = test_code
            r = post_batch(url, body, transport, sleep)
            r["events"] = chunk
            out.append(r)
            m.sub_call(f"POST /{api_version}/<dataset>/events", ok=r["ok"], events=len(chunk), attempts=r["attempts"])
        ok = all(r["ok"] for r in out)
        m.set(ok=ok, error=None if ok else next(_error_text(r) for r in out if not r["ok"]),
              args={"events": len(events), "batches": len(out), "test": bool(test_code)},
              result={"accepted": sum(int((r.get("body") or {}).get("events_received") or 0) for r in out if r["ok"])})
    return out


def _sent_rows(r: dict, now: datetime, test: bool) -> list[dict]:
    body = r.get("body") or {}
    return [{"at": _iso(now), "event_id": e["event_id"], "event_name": e["event_name"],
             "order_id": e["custom_data"].get("order_id"), "value": e["custom_data"].get("value"),
             "currency": e["custom_data"].get("currency"), "margin_tier": e["custom_data"].get("margin_tier"),
             "event_time": e.get("event_time"), "test": test, "fbtrace_id": body.get("fbtrace_id")} for e in r["events"]]


# ------------------------------------------------------------------ one batch pass (the always-on tick calls this)
def run(root, *, transport: Transport | None = None, now: datetime | None = None, sleep=time.sleep) -> dict:
    """Send profit events for new paid orders. Does nothing at all while capi.send is false."""
    s = settings(root)
    if not s["send"]:
        return {"sent": 0, "skipped": "off"}
    if s["route"] != "batch":
        return {"sent": 0, "skipped": "route is worker: the Cloudflare worker sends from store webhooks"}
    now = now or _now()
    e = env(root)
    if not (e.get(ENV_TOKEN) and e.get(ENV_DATASET)):
        why = f"{ENV_DATASET} or {ENV_TOKEN} is missing from .env: nothing sent"
        _append(folder(root) / "errors.jsonl", [{"at": _iso(now), "error": why}])
        _put_state(root, last_run={"at": _iso(now), "sent": 0, "error": why})
        return {"sent": 0, "error": why}
    st = state(root)
    wm = _parse(st.get("watermark"))
    cfg = capi.build_config(root)
    orders = paid_orders(root, wm, now)
    done = sent_ids(root)
    refused = set(st.get("refused") or [])
    events, skipped, dup, bad, newest = [], Counter(), 0, [], wm
    for o in orders:
        r = events_for(o, cfg, now.timestamp())
        t = _parse(o["created_at"])
        if r["skipped"]:
            skipped[r["skipped"]] += 1
        for ev in r["events"]:
            if ev["event_id"] in done:
                dup += 1
                continue
            if not matchable(ev):
                skipped["no_customer_data"] += 1
                continue
            why = check_event(ev)
            if why:
                if ev["event_id"] not in refused:   # told once, not on every tick
                    bad.append({"order_id": o["order_id"], "event_id": ev["event_id"], "error": why})
                continue
            events.append(ev)
        newest = t if newest is None or (t and t > newest) else newest
    res = send_events(root, events, e[ENV_TOKEN], e[ENV_DATASET], transport=transport, sleep=sleep) if events else []
    ok_rows, errs = [], []
    for r in res:
        if r["ok"]:
            ok_rows += _sent_rows(r, now, test=False)
        else:
            errs.append({"at": _iso(now), "status": r["status"], "events": len(r["events"]), "attempts": r["attempts"],
                         "error": _error_text(r), "first_event_id": r["events"][0]["event_id"]})
    errs += [{"at": _iso(now), "order_id": b["order_id"], "error": "not sent: " + b["error"]} for b in bad]
    _append(folder(root) / "sent.jsonl", ok_rows)
    _append(folder(root) / "errors.jsonl", errs)
    out = {"at": _iso(now), "orders": len(orders), "sent": len(ok_rows), "already_sent": dup, "skipped": dict(skipped),
           "failed": sum(len(r["events"]) for r in res if not r["ok"]), "refused": len(bad), "batches": len(res)}
    kw = {"last_run": out}
    if bad:
        kw["refused"] = sorted(refused | {b["event_id"] for b in bad})[-500:]
    if not any(not r["ok"] for r in res) and newest is not None:   # a failed batch keeps the watermark: retried next tick
        kw["watermark"] = _iso(newest)
    _put_state(root, **kw)
    return out


def on_tick(root, **kw) -> dict:
    """The always-on tick's hook. Never raises: a failure is logged and the tick goes on."""
    try:
        return run(root, **kw)
    except Exception as e:  # noqa: BLE001
        why = _redact(f"{type(e).__name__}: {e}")
        try:
            _append(folder(root) / "errors.jsonl", [{"at": _iso(_now()), "error": why}])
        except OSError:
            pass
        return {"sent": 0, "error": why}


# ------------------------------------------------------------------ the gates
def dry_run(root, days: int = GATE_DAYS, cfg: dict | None = None) -> dict:
    """Price the last `days` days of confirmed orders as if each had just been paid. Sends nothing."""
    cfg = cfg or capi.build_config(root)
    p = Path(root) / "inputs" / "order_lines.csv"
    orders = capi.orders_from_lines(root, days) if p.exists() else []
    rows = []
    for o in orders:
        r = events_for(o, cfg, _parse(o["created_at"]).timestamp())
        rows.append({"order": o, **r})
    return {"cfg": cfg, "rows": rows}


def run_gate_dry_run(root, days: int = GATE_DAYS, by: str = "", now: datetime | None = None) -> dict:
    now = now or _now()
    d = dry_run(root, days)
    rows = d["rows"]
    tiers = Counter(r["profit"]["margin_tier"] for r in rows)
    skipped = Counter(r["skipped"] for r in rows if r["skipped"])
    names = sorted({e["event_name"] for r in rows for e in r["events"]})
    bad = [{"order_id": r["profit"]["order_id"], "error": w} for r in rows for e in r["events"] if (w := check_event(e))]
    problems = []
    if not rows:
        problems.append(f"no confirmed orders in the last {days} days of order data")
    if skipped.get("no_cost_data"):
        problems.append(f"{skipped['no_cost_data']} order(s) have no product cost or margin, so they cannot be priced")
    if bad:
        problems.append(f"{len(bad)} event(s) failed the value or hashing check")
    evs = [e for r in rows for e in r["events"]]
    no_match = sum(not matchable(e) for e in evs)
    if evs and no_match > len(evs) / 2:
        problems.append(f"{no_match} of {len(evs)} events carry no customer data (email, phone or customer id), so Meta "
                        "could not match them: add customer ids to the order export, or use the worker route")
    purchase_ok = all(n in OUR_EVENTS for n in names)
    if not purchase_ok:
        problems.append("an event other than AIB_GrossProfit would be sent")
    rev = sum(r["profit"]["revenue"] for r in rows)
    val = sum(e["custom_data"]["value"] for r in rows for e in r["events"] if e["event_name"] == capi.EVENT_GP)
    out = {"at": _iso(now), "by": by, "days": days, "orders": len(rows), "passed": not problems, "problems": problems,
           "tiers": {t: tiers.get(t, 0) for t in capi.TIERS}, "skipped": dict(skipped), "bad": bad[:20],
           "event_names": names, "purchase_untouched": purchase_ok, "revenue": round(rev, 2), "value": round(val, 2),
           "negative_profit_orders": sum(r["profit"]["gross_profit"] < 0 for r in rows), "no_customer_data": no_match,
           "with_email_or_phone": sum(bool((e["user_data"] or {}).get("em") or (e["user_data"] or {}).get("ph")) for e in evs),
           "new_customer_events": sum(e["event_name"] == capi.EVENT_GP_NEW for r in rows for e in r["events"])}
    _write_json(folder(root) / "gate_dry_run.json", out)
    return out


def test_send(root, by: str, code: str | None = None, *, transport: Transport | None = None, now: datetime | None = None,
              sleep=time.sleep) -> dict:
    """One AIB_GrossProfit event for the latest priced order, sent with test_event_code so it shows only in Events
    Manager > Test events. Its event id has a _test suffix, so the real event for that order is never blocked."""
    now = now or _now()
    e = env(root)
    code = (code or e.get(ENV_TEST) or "").strip()
    if not (e.get(ENV_TOKEN) and e.get(ENV_DATASET)):
        raise ValueError(f"Add {ENV_DATASET} and {ENV_TOKEN} to the brand's .env first")
    if not code or len(code) > 40 or not code.replace("_", "").isalnum():
        raise ValueError("Paste the test code from Events Manager > Test events (for example TEST12345)")
    d = dry_run(root, GATE_DAYS)
    rows = sorted((r for r in d["rows"] if r["events"] and matchable(r["events"][0])), key=lambda r: r["events"][0]["event_time"])
    if not rows:
        raise ValueError("There is no priced order in the last 7 days to send as a test")
    ev = json.loads(json.dumps(rows[-1]["events"][0]))
    ev["event_id"] = f"{ev['event_id']}_test_{int(now.timestamp())}"
    ev["event_time"] = int(now.timestamp())
    why = check_event(ev)
    if why:
        raise ValueError("The test event failed its own check: " + why)
    r = send_events(root, [ev], e[ENV_TOKEN], e[ENV_DATASET], test_code=code, transport=transport, sleep=sleep)[0]
    out = {"at": _iso(now), "by": by, "ok": r["ok"], "status": r["status"], "event_id": ev["event_id"],
           "order_id": ev["custom_data"]["order_id"], "value": ev["custom_data"]["value"],
           "events_received": (r.get("body") or {}).get("events_received"), "error": None if r["ok"] else _error_text(r)}
    _write_json(folder(root) / "test_send.json", out)
    if r["ok"]:
        _append(folder(root) / "sent.jsonl", _sent_rows(r, now, test=True))
    else:
        _append(folder(root) / "errors.jsonl", [{"at": out["at"], "status": r["status"], "error": out["error"], "test": True}])
    return out


def _fresh(rec: dict | None, now: datetime) -> bool:
    t = _parse((rec or {}).get("at"))
    return t is not None and now - t <= timedelta(days=FRESH_DAYS)


def gates(root, now: datetime | None = None) -> dict:
    """The checklist the switch needs, in order. Each item: id, label, ok, detail."""
    now = now or _now()
    k = keys(root)
    dr = _read_json(folder(root) / "gate_dry_run.json")
    ts = _read_json(folder(root) / "test_send.json")
    miss = [n for n, ok in ((ENV_DATASET, k["dataset"]), (ENV_TOKEN, k["token"])) if not ok]
    items = [
        {"id": "keys", "label": "Dataset id and Conversions API token are in .env", "ok": not miss,
         "detail": "Both are set." if not miss else "Missing from .env: " + ", ".join(miss)},
        {"id": "dry_run", "label": f"A dry run on the last {GATE_DAYS} days passes", "ok": bool(dr and dr.get("passed") and _fresh(dr, now)),
         "detail": ("Not run yet." if not dr else
                    ("Passed" if dr.get("passed") else "Failed: " + "; ".join(dr.get("problems") or []))
                    + f" on {dr.get('orders', 0)} orders, {str(dr.get('at', ''))[:10]}."
                    + ("" if _fresh(dr, now) else " Older than 7 days: run it again."))},
        {"id": "purchase", "label": "The store's own Purchase event is untouched", "ok": bool(dr and dr.get("purchase_untouched") and _fresh(dr, now)),
         "detail": ("Checked by the dry run: only " + ", ".join(dr.get("event_names") or OUR_EVENTS) + " are built."
                    if dr and dr.get("purchase_untouched") else "Checked by the dry run (not run yet)." if not dr
                    else "The dry run found another event name.")},
        {"id": "test_event", "label": "A test event reached Meta's Test events tab", "ok": bool(ts and ts.get("ok") and _fresh(ts, now)),
         "detail": ("Not sent yet. The owner presses Send a test event." if not ts else
                    (f"Meta received it {str(ts.get('at', ''))[:10]} (order {ts.get('order_id')})." if ts.get("ok")
                     else f"Failed {str(ts.get('at', ''))[:10]}: {ts.get('error')}")
                    + ("" if not ts.get("ok") or _fresh(ts, now) else " Older than 7 days: send it again."))},
    ]
    return {"ready": all(x["ok"] for x in items), "items": items}
