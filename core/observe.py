"""Observability read-outs from the traces (core/trace.py): the dashboard, the agent's own context block, and the
text answers behind `python -m core.trace query`.

    overview(root, days=1|7|30)   runs, errors and spend; per tool calls, errors, avg_ms and usd; per model calls and
                                  usd; memory calls; the slowest steps; failed run checks; the budget
    trace_context(root, days=2)   a short block (at most ~800 chars) for the agent's Claude ask and working memory
    query_text(root, failed=, slow=, cost=, since=)

Every figure is counted from what the traces recorded. Dollars are Claude's own total_cost_usd; a call without one
counts as unknown, never as zero dollars spent. Reading never writes, except the run checks it stores on each finished
trace the first time it reads one (core/eval/run_checks.py).
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from core import trace

CONTEXT_HEAD = "## Your recent runs (from your own traces)"
CONTEXT_MAX = 800


# ------------------------------------------------------------------ loading
def since_day(since) -> str:
    """A number of days back (1 = today only) or a date, as YYYY-MM-DD."""
    s = str(since if since is not None else "1").strip()
    try:
        return str(date.fromisoformat(s))
    except ValueError:
        pass
    try:
        n = max(1, min(3650, int(float(s))))
    except ValueError:
        n = 1
    return str(date.today() - timedelta(days=n - 1))


def runs_since(root, first_day: str, checks: bool = True) -> list[dict]:
    """Each saved run started on or after first_day, newest first, full record (with its run checks)."""
    root = Path(root)
    rows = [r for r in trace._index(root) if str(r.get("day") or str(r.get("started", ""))[:10]) >= first_day]
    rows.sort(key=lambda r: (str(r.get("started")), str(r.get("id"))), reverse=True)
    out, seen = [], set()
    for r in rows:
        if r.get("id") in seen:
            continue
        seen.add(r.get("id"))
        p = trace.run_path(root, str(r.get("id")))
        if p is None:
            continue
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    if checks and out:
        try:
            from core.eval import run_checks
            run_checks.ensure_many(root, out)
        except Exception:
            pass
    return out


def meter_log(root, first_day: str) -> list[dict]:
    p = Path(root) / trace.DIR / trace.METER_LOG
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if str(e.get("start", ""))[:10] >= first_day:
                out.append(e)
    return out


# ------------------------------------------------------------------ one step, read the same way old and new
def entry(s: dict) -> dict | None:
    """A tool, model or memory step as {kind, name, ms, usd, ok, model, error, sub}. Steps written before the meter
    (plain tool steps) count as tools, or as model calls when they were Claude calls."""
    if s.get("type") not in ("tool", "memory"):
        return None
    name = str(s.get("name") or "")
    kind = s.get("meter") or ("memory" if s.get("type") == "memory"
                              else "model" if name.startswith(("claude -p", "Claude ask")) else "tool")
    ms = s.get("duration_ms")
    if ms is None and isinstance(s.get("seconds"), (int, float)):
        ms = float(s["seconds"]) * 1000
    usd = s.get("usd") if "usd" in s else s.get("cost_usd")
    model = s.get("model") or ((s.get("args") or {}).get("model") if isinstance(s.get("args"), dict) else None)
    return {"kind": kind, "name": name, "ms": ms, "usd": usd if isinstance(usd, (int, float)) else None,
            "ok": s.get("ok"), "model": model or ("unknown" if kind == "model" else None), "error": s.get("error"),
            "sub": s.get("sub") or [], "tokens_in": s.get("tokens_in"), "tokens_out": s.get("tokens_out"),
            "timing": s.get("timing")}


def _step_ms(s: dict):
    if isinstance(s.get("duration_ms"), (int, float)):
        return float(s["duration_ms"])
    if isinstance(s.get("seconds"), (int, float)):
        return float(s["seconds"]) * 1000
    return None


def _failed(rec: dict) -> bool:
    return rec.get("status") == "failed"


# ------------------------------------------------------------------ the dashboard
def _agg(d: dict, key: str, e: dict) -> None:
    a = d.setdefault(key, {"calls": 0, "errors": 0, "ms_total": 0.0, "ms_n": 0, "usd": 0.0, "usd_known": 0})
    a["calls"] += 1
    if e.get("ok") is False:
        a["errors"] += 1
    if isinstance(e.get("ms"), (int, float)):
        a["ms_total"] += float(e["ms"])
        a["ms_n"] += 1
    if isinstance(e.get("usd"), (int, float)):
        a["usd"] += float(e["usd"])
        a["usd_known"] += 1
    for k in ("tokens_in", "tokens_out"):
        if isinstance(e.get(k), (int, float)):
            a[k] = a.get(k, 0) + float(e[k])


def _rows(d: dict, name_key: str = "name") -> list[dict]:
    out = []
    for k, a in d.items():
        r = {name_key: k, "calls": a["calls"], "errors": a["errors"],
             "avg_ms": round(a["ms_total"] / a["ms_n"], 1) if a["ms_n"] else None,
             "usd": round(a["usd"], 4) if a["usd_known"] else None, "usd_known_calls": a["usd_known"]}
        for t in ("tokens_in", "tokens_out"):
            if t in a:
                r[t] = int(a[t])
        out.append(r)
    out.sort(key=lambda r: (-(r["usd"] or 0), -r["calls"], str(r[name_key])))
    return out


def overview(root, days=1) -> dict:
    root = Path(root)
    try:
        n = int(days)
    except (TypeError, ValueError):
        n = 1
    n = n if n in (1, 7, 30) else max(1, min(30, n))
    first = str(date.today() - timedelta(days=n - 1))
    recs = runs_since(root, first)
    tools: dict = {}
    models: dict = {}
    memory: dict = {}
    slow = []
    by_kind: dict = {}
    by_day: dict = {}
    checks_failed: dict = {}
    for rec in recs:
        k = str(rec.get("kind") or "")
        bk = by_kind.setdefault(k, {"runs": 0, "errors": 0, "usd": 0.0})
        bk["runs"] += 1
        bk["errors"] += int(_failed(rec))
        bk["usd"] += float(rec.get("cost_usd") or 0)
        d = str(rec.get("started", ""))[:10]
        bd = by_day.setdefault(d, {"day": d, "runs": 0, "errors": 0, "usd": 0.0})
        bd["runs"] += 1
        bd["errors"] += int(_failed(rec))
        bd["usd"] += float(rec.get("cost_usd") or 0)
        for c in rec.get("checks") or []:
            if c.get("passed") is False:
                checks_failed.setdefault(c["id"], []).append(rec.get("id"))
        for s in rec.get("steps") or []:
            e = entry(s)
            ms = _step_ms(s)
            if ms is not None and s.get("type") in ("tool", "memory", "step"):
                slow.append({"trace": rec.get("id"), "kind": k, "name": s.get("name"), "ms": round(ms, 1),
                             "ok": s.get("ok"), "timing": s.get("timing") or "measured", "at": s.get("at")})
            if e is None:
                continue
            if e["kind"] == "model":
                _agg(models, e["model"], e)
                for sub in e["sub"]:
                    _agg(tools, str(sub.get("name")), {"ok": sub.get("ok")})
            elif e["kind"] == "memory":
                _agg(memory, e["name"], e)
            else:
                _agg(tools, e["name"], e)
    loose = meter_log(root, first)
    for e in loose:
        _agg(memory, str(e.get("name")), {"ok": e.get("ok"), "ms": e.get("duration_ms"), "usd": e.get("usd")})
    slow.sort(key=lambda x: -x["ms"])
    spend = round(sum(float(r.get("cost_usd") or 0) for r in recs), 4)
    mem_rows = _rows(memory)
    return {"brand": root.name, "days": n, "from": first, "to": str(date.today()),
            "runs": len(recs), "errors": sum(1 for r in recs if _failed(r)),
            "error_steps": sum(1 for r in recs for s in r.get("steps") or [] if s.get("ok") is False),
            "spend_usd": spend, "spend_basis": "Claude's own total_cost_usd per call (notional on a subscription); "
                                               "calls without a figure are not counted as spend",
            "by_kind": [{"kind": k, **{x: (round(v, 4) if isinstance(v, float) else v) for x, v in a.items()}}
                        for k, a in sorted(by_kind.items(), key=lambda kv: -kv[1]["runs"])],
            "by_day": [{**v, "usd": round(v["usd"], 4)} for v in sorted(by_day.values(), key=lambda v: v["day"])],
            "tools": _rows(tools), "models": _rows(models, "model"),
            "memory": {"calls": sum(r["calls"] for r in mem_rows), "errors": sum(r["errors"] for r in mem_rows),
                       "outside_runs": len(loose), "by_name": mem_rows},
            "slowest": slow[:10],
            "checks_failed": [{"id": c, "runs": len(ids), "traces": ids[:10]} for c, ids in sorted(checks_failed.items())],
            "budget": trace.budget(root)}


# ------------------------------------------------------------------ what the agent reads
def _hm(rec: dict) -> str:
    s = str(rec.get("started", ""))
    return f"{s[5:10]} {s[11:16]}"


def _fail_lines(recs: list[dict], limit: int = 6) -> list[str]:
    out = []
    for r in recs:
        bad = [s for s in r.get("steps") or [] if s.get("ok") is False]
        if not (_failed(r) or bad):
            continue
        what = "; ".join(f"{s.get('name')}" + (f" ({trace.redact_text(str(s.get('error')), 90)})" if s.get("error") else "")
                         for s in bad[:2])
        o = (r.get("outcome") or {}).get("summary")
        out.append(f"- {_hm(r)} {r.get('kind')} {r.get('status')}: " + (what or trace.redact_text(str(o or ''), 120)))
        if len(out) >= limit:
            break
    return out


def _slow_lines(recs: list[dict], limit: int = 3) -> list[str]:
    xs = []
    for r in recs:
        for s in r.get("steps") or []:
            ms = _step_ms(s)
            if ms is not None and s.get("type") in ("tool", "memory", "step"):
                xs.append((ms, r, s))
    xs.sort(key=lambda x: -x[0])
    return [f"- {s.get('name')}: {ms / 1000:.1f}s in {r.get('kind')} {_hm(r)}"
            + (" (recorded after the run)" if s.get("timing") == "after the run" else "") for ms, r, s in xs[:limit]]


def _check_lines(recs: list[dict], limit: int = 4) -> list[str]:
    out = []
    for r in recs:
        for c in r.get("checks") or []:
            if c.get("passed") is False:
                out.append(f"- {c['id']} failed on {r.get('kind')} {_hm(r)}: {trace.redact_text(str(c.get('detail') or ''), 110)}")
                if len(out) >= limit:
                    return out
    return out


def trace_context(root, days: int = 2, max_chars: int = CONTEXT_MAX) -> str:
    """Failures, slow steps, spend and failed run checks of the last `days` days, at most ~800 chars; "" with no runs."""
    try:
        root = Path(root)
        if not (root / trace.DIR / trace.INDEX).exists():
            return ""
        recs = runs_since(root, since_day(days))
        if not recs:
            return ""
        b = trace.budget(root)
        spend = sum(float(r.get("cost_usd") or 0) for r in recs)
        head = [CONTEXT_HEAD,
                f"{len(recs)} runs in {days} days, {sum(1 for r in recs if _failed(r))} failed; Claude spend ${spend:.2f} "
                f"(today ${b['spent_today_usd']:.2f} of ${b['day_cap_usd'] or 0:.2f} a day)."]
        parts = [("Failed:", _fail_lines(recs)), ("Slowest:", _slow_lines(recs)), ("Run checks failed:", _check_lines(recs))]
        text = "\n".join(head)
        for title, lines in parts:
            if not lines:
                continue
            block = title
            for ln in lines:
                if len(text) + len(block) + len(ln) + 2 > max_chars:
                    break
                block += "\n" + ln
            if block != title:
                text += "\n" + block
        return text[:max_chars]
    except Exception:
        return ""


def query_text(root, failed: bool = False, slow: bool = False, cost: bool = False, since="2") -> str:
    root = Path(root)
    first = since_day(since)
    recs = runs_since(root, first)
    if not recs:
        return f"No runs recorded for {root.name} since {first} (outputs/traces/)."
    every = not (failed or slow or cost)
    L = [f"{root.name}: {len(recs)} runs since {first}, {sum(1 for r in recs if _failed(r))} failed, "
         f"Claude spend ${sum(float(r.get('cost_usd') or 0) for r in recs):.2f}."]
    if failed or every:
        fl, cl = _fail_lines(recs, 12), _check_lines(recs, 10)
        L += ["Failed runs and steps:", *(fl or ["- none"])]
        L += ["Run checks failed:", *(cl or ["- none"])]
    if slow or every:
        L += ["Slowest steps:", *(_slow_lines(recs, 8) or ["- no timed steps"])]
    if cost or every:
        ov = overview(root, 30 if first < str(date.today() - timedelta(days=6)) else 7 if first < str(date.today()) else 1)
        b = ov["budget"]
        L.append("Spend by day (Claude's own figures): " + ", ".join(f"{d['day']} ${d['usd']:.2f}" for d in ov["by_day"] if d["day"] >= first))
        L += [f"- model {m['model']}: {m['calls']} calls, " + (f"${m['usd']:.4f}" if m["usd"] is not None else "cost unknown") for m in ov["models"][:5]]
        L.append(f"Today ${b['spent_today_usd']:.2f} of the ${b['day_cap_usd'] or 0:.2f} daily cap; per-run cap ${b['run_cap_usd'] or 0:.2f}."
                 + (f" Over: {b['why']}." if b["over"] else ""))
    return "\n".join(L)


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")
