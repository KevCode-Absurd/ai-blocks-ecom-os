"""The Traces screen's API: runs (core/trace.py), one history timeline, and the saved evals (core/eval/cases.py).

    GET  /api/traces?kind=&status=&day=&q=&offset=&limit=    runs, newest first, plus the dry-run button's state
    GET  /api/trace/<id>                                     one run: inputs, each step, rule checks with their "why"
    GET  /api/history?kind=&who=&q=&from=&to=&offset=&limit=&activity_days=
                                                             agent actions and proposals (decision ledger), owner
                                                             approvals and rejections, people's instructions and notes
                                                             (memory notes, the instructions log, owner facts in
                                                             memory/memory.db), Meta's own changes (meta_activity_log),
                                                             and the agent's traced runs
    GET  /api/evals                                          pass rate over time, the newest run, newly failing, rubric
    POST /api/evals/run {seed?: true}                        add new ledger cases (seed), then run every case
    POST /api/traces/dry_run                                 the daily run with dry run on, no sync, nothing sent
    GET  /api/traces/overview?days=1|7|30                    the dashboard (core/observe.py): runs, errors, spend, tools,
                                                             models, memory calls, slowest steps, failed checks, budget
    GET  /api/evals/gate                                     the release gate (core/eval/release_gate.py), newest first
    POST /api/evals/gate/run {tests?: "run"|"recorded"}      run the gate in the background (editor; tests "run"
                                                             runs pytest now, else the recorded result is used)
    POST /api/evals/gate/ack {trace, check, why}             accept one failed run check (editor)
    POST /api/traces/<id>/review                             a Claude review of the run on the owner's plan (owner; only
                                                             while act.review_runs is true; labelled a model's view)

Reads are read-only: SQLite opened with mode=ro, DuckDB read_only, no folder is created. Emails are masked.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from core import trace

DRY = {"state": "idle", "started": None, "finished": None, "trace": None, "message": None}
_dry_lock = threading.Lock()


# ------------------------------------------------------------------ runs
def _with_why(rec: dict) -> dict:
    from core.eval import cases  # noqa: PLC0415
    try:
        rules = cases.rule_text()
    except Exception:  # noqa: BLE001
        rules = {}
    seen: dict = {}
    for s in rec.get("steps") or []:
        if s.get("type") == "rule":
            lab = str(s.get("rule") or "")
            if lab not in seen:
                seen[lab] = cases.why_for(lab, rules) if rules else None
            s["why_rule"] = seen[lab]
    return rec


def traces(root: Path, q: dict) -> dict:
    out = trace.list_runs(root, q.get("kind"), q.get("status"), q.get("day"), q.get("q"), q.get("offset", 0), q.get("limit", 50))
    out["dry_run"] = {**DRY, "available": dry_run_available(root)}
    return out


def trace_one(root: Path, tid: str) -> dict | None:
    rec = trace.get_run(root, tid)
    if not rec:
        return None
    try:
        from core.eval import run_checks  # noqa: PLC0415
        run_checks.ensure(root, rec)
        ak = run_checks.acks(root)
        for c in rec.get("checks") or []:
            c["acknowledged"] = (tid, c.get("id")) in ak
    except Exception:  # noqa: BLE001
        pass
    rec["timeline"] = timeline(rec)
    rec["review_available"] = review_available(root)
    return _with_why(rec)


def timeline(rec: dict) -> dict:
    """The run's steps on its own time axis: each step's offset and duration (ms), the slowest marked."""
    from core import observe  # noqa: PLC0415
    rows, total = [], (rec.get("seconds") or 0) * 1000
    for i, s in enumerate(rec.get("steps") or []):
        ms = observe._step_ms(s)  # noqa: SLF001
        rows.append({"i": i, "name": s.get("name") or s.get("rule") or s.get("ticket_id") or s.get("type"), "type": s.get("type"),
                     "t_ms": round(float(s.get("t") or 0) * 1000, 1), "ms": ms, "usd": s.get("usd", s.get("cost_usd")),
                     "ok": s.get("ok"), "timing": s.get("timing") or ("measured" if ms is not None else "point")})
    timed = [r for r in rows if r["ms"] is not None]
    slow = max(timed, key=lambda r: r["ms"]) if timed else None
    if slow:
        slow["slowest"] = True
    return {"total_ms": round(total, 1), "slowest": slow["i"] if slow else None, "steps": rows}


# ------------------------------------------------------------------ the optional Claude review (off by default)
REVIEW_PROMPT = ("You are checking one run of a Meta ad-buying agent for its owner. Below is the run as recorded: its "
                 "reply or outcome, and its tool outputs. In at most 150 words, say what looks wrong, unsupported or "
                 "risky, and what the owner should check. Use only what is below; do not invent numbers. If it all "
                 "looks fine, say so in one line.\n\n")


def review_available(root: Path) -> dict:
    try:
        from core.console.api import tuning  # noqa: PLC0415
        on = bool(tuning(root).get("act.review_runs", False))
    except Exception:  # noqa: BLE001
        on = False
    return {"ok": on, "why": "" if on else "Run reviews are off: set act.review_runs: true in the brand's tuning.yaml",
            "label": "a model's view", "who": "owner"}


def review(root: Path, tid: str, by: str = "owner", runner=None, claude_bin: str | None = None) -> dict:
    """claude -p on the owner's plan (no API key: any key is removed from the call's environment), with no tools at
    all, reads the run's reply and tool outputs; the answer is stored on the trace as review, labelled a model's view."""
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    from core.act import mcp_runner  # noqa: PLC0415
    from core.runtime.subscription import API_ENV  # noqa: PLC0415
    root = Path(root)
    av = review_available(root)
    if not av["ok"]:
        raise ValueError(av["why"])
    rec = trace.get_run(root, tid)
    if rec is None:
        raise ValueError("no such run")
    from core import models  # noqa: PLC0415
    mc = models.choice(root, "run_reviews")
    claude = mcp_runner.find_claude(claude_bin)
    if not claude and models.on_plan(mc):
        raise ValueError("the Claude CLI was not found on this computer")
    gate = trace.budget_gate(root, "the run review")
    if gate:
        raise ValueError(gate["error"])
    keep = {"kind": rec.get("kind"), "status": rec.get("status"), "outcome": rec.get("outcome"), "cost_usd": rec.get("cost_usd"),
            "tools": [{k: s.get(k) for k in ("name", "ok", "error", "result", "args", "duration_ms") if s.get(k) is not None}
                      for s in rec.get("steps") or [] if s.get("type") in ("tool", "memory")][:40],
            "proposals": [{k: s.get(k) for k in ("ticket_id", "action", "entity", "route", "why", "numbers")}
                          for s in rec.get("steps") or [] if s.get("type") == "proposal"][:20],
            "checks": [{k: c.get(k) for k in ("id", "passed", "detail")} for c in rec.get("checks") or []]}
    body = json.dumps(trace.redact(keep), ensure_ascii=False, default=str)[:24000]
    model = mc["model"] or mcp_runner.model_for(root)
    if not models.on_plan(mc):   # another provider: one plain call, no tools, same prompt
        r = models.complete(root, "run_reviews", "You review one run of an ads agent for its owner.", REVIEW_PROMPT + body)
        out = {"label": "a model's view", "at": datetime.now().isoformat(timespec="seconds"), "by": by, "model": model,
               "provider": mc["provider"], "text": trace.redact_text(r["text"], 3000) if r["ok"] else None, "usd": r.get("usd"),
               "ok": r["ok"], "error": r.get("error")}
        with trace.meter("model", f"{mc['provider']}: run review", root=root, standalone_kind="button:review", model=model,
                         via="traces/review", trace=tid) as m:
            m.set(usd=r.get("usd"), ok=r["ok"], error=r.get("error"), tokens_in=r.get("tokens_in"), tokens_out=r.get("tokens_out"))
        trace.update_run(root, tid, lambda x: x.update(review=out))
        return out
    argv = [claude, "-p", REVIEW_PROMPT + body, "--tools", "", "--strict-mcp-config", *models._PLAN_LEAN, "--permission-mode",
            "dontAsk", "--output-format", "json", "--no-session-persistence", "--model", model]
    env = {k: v for k, v in os.environ.items() if k not in API_ENV}
    out = {"label": "a model's view", "at": datetime.now().isoformat(timespec="seconds"), "by": by, "model": model,
           "text": None, "usd": None, "ok": False, "error": None}
    with trace.meter("model", "claude -p: run review", root=root, standalone_kind="button:review", model=model,
                     via="traces/review", trace=tid) as m:
        try:
            p = (runner or subprocess.run)(argv, cwd=models._neutral_cwd(root), capture_output=True, text=True, timeout=300, encoding="utf-8",
                                           errors="replace", stdin=subprocess.DEVNULL, env=env)
            envj = json.loads(p.stdout or "{}")
            out["usd"] = envj.get("total_cost_usd")
            if envj.get("is_error"):
                out["error"] = str(envj.get("result"))[:300]
            else:
                out["text"], out["ok"] = trace.redact_text(str(envj.get("result") or ""), 3000), True
            tin, tout = trace.usage_tokens(envj.get("usage"))
            m.set(usd=out["usd"], ok=out["ok"], error=out["error"], tokens_in=tin, tokens_out=tout)
        except (subprocess.TimeoutExpired, OSError, ValueError) as e:
            out["error"] = f"{type(e).__name__}: {str(e)[:200]}"
            m.set(ok=False, error=out["error"])
    trace.update_run(root, tid, lambda r: r.update(review=out))
    return out


# ------------------------------------------------------------------ the dry-run button
def dry_run_available(root: Path) -> dict:
    """The daily run is safe to start from here only while act.dry_run is on (nothing reaches Meta) and nothing is sent
    (send=False: cards and the approval email stay in the outbox)."""
    try:
        from core.act import refresh  # noqa: PLC0415
        on = bool(refresh.settings(root)["dry_run"])
    except Exception:  # noqa: BLE001
        on = False
    ready = (Path(root) / "warehouse.duckdb").exists()
    why = ("" if on and ready else "act.dry_run is off for this brand, so the console will not start a run"
           if not on else "no warehouse yet: run the first sync")
    return {"ok": on and ready, "why": why, "what": "The daily run on the data already here (no sync), with dry run on "
                                                   "and sending off: rules, checks and routes run; nothing goes to Meta "
                                                   "and no message is sent. Its outputs replace today's daily run files."}


def dry_run(root: Path, wait: bool = False) -> dict:
    root = Path(root)
    av = dry_run_available(root)
    if not av["ok"]:
        raise ValueError(av["why"])
    with _dry_lock:
        if DRY["state"] == "running":
            return dict(DRY)
        DRY.update(state="running", started=datetime.now().isoformat(timespec="seconds"), finished=None, trace=None, message="Running…")

    def job():
        try:
            with trace.run(root, "button:dry_run", {"sync": False, "send": False}) as t:
                from core.act import refresh  # noqa: PLC0415
                if not refresh.settings(root)["dry_run"]:      # checked again at the start, in case it changed
                    t.rule("R26 dry run on", False, "act.dry_run is off: not started")
                    raise ValueError("act.dry_run is off")
                t.rule("R26 dry run on", True, "act.dry_run is on: nothing reaches Meta")
                t.rule("R34 sending off for this run", True, "send=False: cards and emails stay in the outbox")
                r = refresh.run(root, do_sync=False, send=False)
                child = next((s["detail"]["trace"] for s in t.rec["steps"] if s.get("name") == "child run"), None) if isinstance(t, trace.Trace) else None
                n = len(r.get("tickets") or [])
                t.outcome("done", f"Dry run done: {n} tickets routed, nothing sent", child=child)
                DRY.update(state="done", trace=child or t.id, message=f"Done: {n} tickets routed, nothing sent.")
        except Exception as e:  # noqa: BLE001
            DRY.update(state="failed", message=f"{type(e).__name__}: {str(e)[:200]}")
        DRY["finished"] = datetime.now().isoformat(timespec="seconds")

    th = threading.Thread(target=job, daemon=True)
    th.start()
    if wait:
        th.join()
    return dict(DRY)


# ------------------------------------------------------------------ history
EMAIL = re.compile(r"\b([A-Za-z0-9])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
GROUP = {"proposal": "agent", "check": "agent", "run": "agent", "executed": "agent", "outcome": "agent", "trace": "agent",
         "daily_run": "agent", "approval": "owner", "rejection": "owner", "autonomy": "owner", "rule": "owner",
         "note": "people", "instruction": "people", "fact": "people", "person action": "people", "meta_change": "meta"}
KINDS = ["proposal", "check", "executed", "outcome", "run", "trace", "approval", "rejection", "autonomy", "rule",
         "instruction", "note", "fact", "person action", "meta_change"]


def _mask(s) -> str:
    return EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", str(s or ""))


def _ro_sqlite(p: Path):
    if not p.exists():
        return None
    try:
        con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        return con
    except sqlite3.Error:
        return None


def _notes(root: Path) -> list[dict]:
    out = []
    d = root / "memory" / "notes"
    if d.is_dir():
        for p in sorted(d.glob("*.md")):
            try:
                t = p.read_text(encoding="utf-8")
            except OSError:
                continue
            lines = [x for x in t.splitlines() if x.strip()]
            title = lines[0].lstrip("# ").strip() if lines else p.stem
            m = re.search(r"\(saved (\d{4}-\d{2}-\d{2})\)", t)
            at = (m.group(1) + "T00:00:00") if m else datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")
            body = " ".join(lines[1:])[:400]
            out.append({"at": at, "who": "people", "actor": "owner", "kind": "note", "title": title[:120],
                        "detail": re.sub(r"\(saved \d{4}-\d{2}-\d{2}\)", "", body).strip(), "ref": f"memory/notes/{p.name}"})
    log = root / "memory" / "progress" / "_instructions_log.md"
    if log.is_file():
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"^- (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}) (.+)$", line.strip())
            if m:
                out.append({"at": f"{m.group(1)}T{m.group(2)}:00", "who": "people", "actor": "owner", "kind": "instruction",
                            "title": m.group(3)[:120], "detail": "", "ref": "memory/progress/_instructions_log.md"})
    return out


def _owner_facts(root: Path) -> list[dict]:
    con = _ro_sqlite(root / "memory" / "memory.db")
    if con is None:
        return []
    try:
        rows = con.execute("SELECT id, statement, subject, kind, status, source_by, valid_from, created_at FROM facts "
                           "WHERE source = 'owner' OR source LIKE 'guide:%' ORDER BY id").fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    from core.console.explore import _local  # noqa: PLC0415  (facts are stored in UTC; the screen shows local time)
    return [{"at": _local(r["created_at"])[:19], "who": "people", "actor": r["source_by"] or "owner", "kind": "fact",
             "title": str(r["statement"])[:120], "detail": f"{r['kind']} about {r['subject']} · {r['status']}"
             + (f" · from {r['valid_from']}" if r["valid_from"] else ""), "ref": f"memory fact {r['id']}", "fact_id": r["id"]}
            for r in rows]


def _person_actions(root: Path) -> list[dict]:
    """Every console POST a person made, from outputs/console/access_log.jsonl (core/console/access.py)."""
    from core.console import access  # noqa: PLC0415
    out = []
    for r in access.read_log(root):
        what = r.get("what") or {}
        ok = int(r.get("status") or 0) < 400
        out.append({"at": str(r.get("at") or ""), "who": "people", "actor": r.get("email") or "nobody", "kind": "person action",
                    "title": f"{access.LABEL.get(r.get('role') or '', 'Nobody')}: {r.get('path')}" + ("" if ok else f" (refused, {r.get('status')})"),
                    "detail": ", ".join(f"{k} {v}" for k, v in what.items())[:300], "status": "ok" if ok else "refused",
                    "ref": "outputs/console/access_log.jsonl"})
    return out


def _traced(root: Path) -> list[dict]:
    rows = trace.list_runs(root, limit=500)["items"]
    return [{"at": r.get("started"), "who": "agent", "actor": r.get("kind"), "kind": "trace",
             "title": f"Run: {str(r.get('kind', '')).replace('_', ' ').replace(':', ' · ')}", "status": r.get("status"),
             "detail": r.get("summary") or f"{r.get('steps')} steps", "trace": r.get("id"),
             "money": None} for r in rows]


def history(root: Path, kind=None, who=None, q=None, from_=None, to=None, offset=0, limit=50, activity_days=90, **_) -> dict:
    from core.console import explore, signals  # noqa: PLC0415
    root = Path(root)
    try:
        adays = max(0, min(3650, int(activity_days)))
    except (TypeError, ValueError):
        adays = 90
    items = []
    for x in signals._ledger(root):  # noqa: SLF001
        items.append({**x, "who": "owner" if x.get("kind") in ("approval", "rejection", "autonomy", "rule") and x.get("who") != "autonomy"
                      else x.get("who") or "agent"})
    items += _notes(root) + _owner_facts(root) + _person_actions(root) + _traced(root)
    if adays:
        items += explore.activity_items(root, adays, limit=20000)
    for x in items:
        x["group"] = "meta" if x.get("kind") == "meta_change" else GROUP.get(x.get("kind"), "agent")
        if x.get("kind") in ("approval", "rejection") and x.get("who") == "autonomy":
            x["group"] = "agent"
        x["actor"] = _mask(x.get("actor"))
        x["title"] = _mask(x.get("title"))
        x["detail"] = _mask(x.get("detail"))
        x.pop("skills", None)
        x["at"] = str(x.get("at") or "")
    items.sort(key=lambda x: (x["at"], x.get("seq", 0)), reverse=True)
    counts = {k: sum(1 for x in items if x.get("kind") == k) for k in KINDS}
    groups = {g: sum(1 for x in items if x["group"] == g) for g in ("agent", "owner", "people", "meta")}
    if kind:
        ks = set(str(kind).split(","))
        items = [x for x in items if x.get("kind") in ks]
    if who:
        ws = set(str(who).split(","))
        items = [x for x in items if x["group"] in ws]
    if from_:
        items = [x for x in items if x["at"][:10] >= str(from_)]
    if to:
        items = [x for x in items if x["at"][:10] <= str(to)]
    if q:
        ql = str(q).lower()
        items = [x for x in items if ql in (x["title"] + " " + x["detail"] + " " + str(x.get("ticket_id") or "") + " " + x["actor"]).lower()]
    try:
        off, n = max(0, int(offset or 0)), max(1, min(500, int(limit or 50)))
    except (TypeError, ValueError):
        off, n = 0, 50
    days = sorted({x["at"][:10] for x in items if x["at"]})
    return {"brand": root.name, "total": len(items), "offset": off, "limit": n, "items": items[off:off + n],
            "counts": counts, "groups": groups, "kinds": KINDS, "first": days[0] if days else None, "last": days[-1] if days else None,
            "activity_days": adays}


# ------------------------------------------------------------------ dispatch (serve.py)
def get(root: Path, p: str, q: dict):
    from core.eval import cases  # noqa: PLC0415
    if p == "traces":
        return traces(root, q)
    if p.startswith("trace/"):
        return trace_one(root, p.split("/", 1)[1])
    if p == "history":
        return history(root, q.get("kind"), q.get("who"), q.get("q"), q.get("from"), q.get("to"), q.get("offset", 0),
                       q.get("limit", 50), q.get("activity_days", 90))
    if p == "evals":
        return cases.summary(root)
    if p == "traces/overview":
        from core import observe  # noqa: PLC0415
        return observe.overview(root, q.get("days", 1))
    if p == "evals/gate":
        from core.eval import release_gate  # noqa: PLC0415
        return release_gate.summary(root)
    return None


def post(root: Path, p: str, b: dict, by: str = "owner"):
    from core.eval import cases  # noqa: PLC0415
    if p == "evals/run":
        seeded = cases.seed(root) if b.get("seed", True) else None
        r = cases.run(root, by=by)
        return {"seeded": seeded, "run": {k: r[k] for k in ("at", "version", "cases", "passed", "rate", "newly_failing")},
                "summary": cases.summary(root)}
    if p == "traces/dry_run":
        return dry_run(root)
    if p == "evals/gate/run":
        from core.eval import release_gate  # noqa: PLC0415
        tests = "run" if b.get("tests") == "run" else "recorded"
        return {**release_gate.start(root, tests=tests, by=by), "summary": release_gate.summary(root)}
    if p == "evals/gate/ack":
        from core.eval import run_checks  # noqa: PLC0415
        return run_checks.ack(root, str(b.get("trace") or ""), str(b.get("check") or ""), by, str(b.get("why") or ""))
    m = re.fullmatch(r"traces/([A-Za-z0-9_.:-]{1,120})/review", p)
    if m:
        return review(root, m.group(1), by)
    return None
