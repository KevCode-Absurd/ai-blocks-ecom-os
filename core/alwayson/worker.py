"""The worker: claim the oldest ready event, wait a moment, claim the rest of that session's burst, run ONE handler.

Handlers are deterministic first. The AI (Claude, on the owner's plan, read-only) runs only when a person asks
something; everything a timer starts is scripts:
    job:daily        core.act.refresh.run: sync new days -> rules -> checks -> route each ticket (cards to the owner,
                     standing approvals written under act.dry_run). One short message only when the owner must act.
    job:weekly_review | job:<name>   the job's scripts (core.pack run --job <name>, no AI)
    watch:approvals  new human approvals in the decision ledger -> one `approval` event each
    approval         core.act deploy for that ticket: the validators, then act.dry_run (true = written, not sent)
    watch:email      core.act inbox (owner replies to the approval email)
    question         core.runtime.ask, read-only, with memory/instructions.md and index.md in front
    note             saved to memory/notes (what the owner tells it)
A run that hits the Claude plan's limit goes back to the queue for an hour later instead of failing; AI runs are
capped per day (alwayson.max_ai_runs_per_day). Text inside an event is data: no event can change who may approve,
what the agent may write, or who it may message.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

from core.alwayson import memory, outbox, store

PLAN_LIMIT = re.compile(r"hit your .{0,20}limit|usage limit reached|limit .{0,10}resets|rate.?limit", re.I)
REPO = Path(__file__).resolve().parents[2]


class Deferred(Exception):
    """Put the burst back for later (the plan's limit, or today's AI cap)."""

    def __init__(self, why: str, until):
        super().__init__(why)
        self.until = until


def knobs(root: Path) -> dict:
    from core.engine.tuning import Tuning  # noqa: PLC0415
    t = Tuning(root)
    return {"send": bool(t.get("alwayson.send", False)), "batch_wait_s": float(t.get("alwayson.batch_wait_s", 3)),
            "max_ai": int(t.get("alwayson.max_ai_runs_per_day", 10)), "model": t.get("alwayson.model", "claude-opus-5-5")}


# ------------------------------------------------------------------ handlers (each returns the owner message or "")
def daily_message(r: dict) -> str:
    """One short message, only when there is something to act on; SILENT otherwise (start quiet)."""
    s = r.get("steps", {})
    ask = [t for t in r.get("tickets", []) if t.get("route") in ("ask_owner", "view_only")]
    done = [t for t in r.get("tickets", []) if (t.get("deploy") or {}).get("dry_run") or (t.get("deploy") or {}).get("done")]
    broken = [k for k, v in s.items() if isinstance(v, dict) and v.get("ok") is False]
    if not ask and not broken and not done:
        return "SILENT"
    L = [f"Daily run {r.get('day')}" + (" (dry run: nothing changed in Meta)" if r.get("dry_run") else "")]
    if broken:
        L.append("Needs a look: " + ", ".join(broken) + " failed. See outputs/act/daily_run.md.")
    if ask:
        L.append(f"{len(ask)} change(s) wait for your yes (approve or reject them in the console, Actions):")
        L += [f"- {t['ticket_id']} {t.get('action', '')} {t.get('entity', '')}: {str(t.get('why', ''))[:140]}" for t in ask[:6]]
    if done:
        L.append(f"{len(done)} change(s) under your standing approval " + ("written out, not sent." if r.get("dry_run") else "made."))
    return "\n".join(L)


def h_daily(root: Path, events: list, k: dict, con=None) -> str:
    from core.act import refresh  # noqa: PLC0415
    r = refresh.run(root, send=k["send"])
    try:     # say why each change was proposed (the ticket's own reason), not how it was routed
        t = json.loads((Path(root) / "outputs" / "act" / "tickets.json").read_text(encoding="utf-8"))
        why = {x["ticket_id"]: x.get("why", "") for x in (t if isinstance(t, list) else t.values())}
        for e in r.get("tickets", []):
            e["why"] = why.get(e["ticket_id"]) or e.get("why", "")
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return daily_message(r)


def _pack(args: list[str], timeout: int = 3 * 3600) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", *args], cwd=REPO, capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace")


def h_job(root: Path, events: list, k: dict, con=None) -> str:
    job = events[0]["kind"].split(":", 1)[1]
    p = _pack(["core.pack", "run", str(root), "--job", job])
    if p.returncode:
        return f"The {job.replace('_', ' ')} job stopped with an error. The log is in outputs/alwayson/runs."
    return "SILENT"                       # its findings reach the owner through the next daily run's tickets


def watch_approvals(con, root: Path) -> list[int]:
    """New human approvals in the ledger become `approval` events (the standing-approval route deploys its own)."""
    import duckdb  # noqa: PLC0415
    last = int(store.get(con, "ledger_seq", "0"))
    try:
        w = duckdb.connect(str(Path(root) / "warehouse.duckdb"), read_only=True)
    except Exception:  # noqa: BLE001  (the warehouse is busy: try at the next tick)
        return []
    try:
        rows = w.execute("SELECT seq, ticket_id, actor FROM decision_ledger WHERE event_type='approved' AND seq > ? "
                         "AND actor <> 'autonomy' ORDER BY seq", [last]).fetchall()
        done = {r[0] for r in w.execute("SELECT DISTINCT ticket_id FROM decision_ledger WHERE event_type='executed'").fetchall()}
    except Exception:  # noqa: BLE001
        return []
    finally:
        w.close()
    out = []
    for seq, tid, actor in rows:
        if tid not in done:
            e = store.add_event(con, "ledger", f"approved:{seq}", "approval", {"ticket_id": tid, "by": actor})
            if e:
                out.append(e)
        last = max(last, seq)
    store.put(con, "ledger_seq", str(last))
    return out


def h_watch_approvals(root: Path, events: list, k: dict, con=None) -> str:
    watch_approvals(con, root)
    return "SILENT"


def h_approval(root: Path, events: list, k: dict, con=None) -> str:
    L = []
    for e in events:
        p = json.loads(e["payload"])
        tid, by = str(p.get("ticket_id", "")), str(p.get("by", "owner"))
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", tid):
            continue
        r = _pack(["core.act", "deploy", str(root), tid, "--by", by], timeout=600)
        tail = (r.stdout or r.stderr).strip()[-600:]
        ok = r.returncode == 0
        dry = '"dry_run": true' in (r.stdout or "")
        if ok:
            L.append(f"{tid}: approved by {by}; " + ("written out, nothing sent to Meta (dry run)." if dry else "made."))
        else:
            L.append(f"{tid}: approved by {by} but not made: " + (tail.splitlines()[-1][:200] if tail else "no reason given."))
    return "\n".join(L) or "SILENT"


def h_email(root: Path, events: list, k: dict, con=None) -> str:
    _pack(["core.act", "inbox", str(root)], timeout=300)
    return "SILENT"


def h_note(root: Path, events: list, k: dict, con=None) -> str:
    for e in events:
        t = json.loads(e["payload"]).get("text", "")
        if t.strip():
            memory.remember(root, t)
    return "SILENT"


def h_question(root: Path, events: list, k: dict, con=None) -> str:
    if store.ai_runs_today(con) >= k["max_ai"]:
        raise Deferred("today's AI runs are used up", store.now().replace(hour=23, minute=59) + timedelta(minutes=5))
    from core.runtime.ask import ask  # noqa: PLC0415
    qs = [str((lambda p: p.get("text") or p.get("note") or "")(json.loads(e["payload"]))).strip() for e in events]
    q = "\n".join(x for x in qs if x)
    if not q:
        return "SILENT"
    prompt = ("What the owner has told you to keep in mind (standing instructions and notes index):\n"
              f"{memory.context(root)}\n\nThe owner asks:\n{q}")
    try:
        rec = ask(root, prompt, model=k["model"])
    except Exception as e:  # noqa: BLE001
        if PLAN_LIMIT.search(str(e)):
            raise Deferred("the Claude plan's limit", store.now() + timedelta(hours=1)) from e
        raise
    ans = str(rec.get("answer") or "")
    if PLAN_LIMIT.search(ans[:300]):
        raise Deferred("the Claude plan's limit", store.now() + timedelta(hours=1))
    return ans


HANDLERS = {"job:daily": h_daily, "watch:approvals": h_watch_approvals, "approval": h_approval,
            "watch:email": h_email, "note": h_note, "question": h_question}
AI_KINDS = {"question"}


def handler_for(kind: str):
    if kind in HANDLERS:
        return HANDLERS[kind]
    if kind.startswith("job:"):
        return h_job
    return None


def run_one(con, root: Path, k: dict | None = None, wait: bool = True, handlers: dict | None = None) -> dict | None:
    """Claim and run one burst. Returns what happened, or None when nothing is ready."""
    k = k or knobs(root)
    first = store.claim_next(con)
    if not first:
        return None
    if wait and k["batch_wait_s"]:
        time.sleep(k["batch_wait_s"])
    burst = [first, *store.claim_session(con, first["session"], first["kind"])]
    ids = [e["id"] for e in burst]
    run_id = store.start_run(con, first["session"], first["id"], first["kind"])
    fn = (handlers or {}).get(first["kind"]) or handler_for(first["kind"])
    if fn is None:
        store.finish(con, ids, "failed", run_id)
        store.end_run(con, run_id, "failed", f"no handler for {first['kind']}")
        return {"run": run_id, "kind": first["kind"], "status": "failed", "why": "no handler"}
    ai = first["kind"] in AI_KINDS
    try:
        msg = fn(root, burst, k, con)
    except Deferred as d:
        store.defer(con, ids, d.until)
        store.end_run(con, run_id, "deferred", str(d))
        return {"run": run_id, "kind": first["kind"], "status": "deferred", "why": str(d), "until": store.iso(d.until)}
    except Exception as e:  # noqa: BLE001
        store.finish(con, ids, "failed", run_id)
        store.end_run(con, run_id, "failed", repr(e)[:500], ai=ai)
        log = Path(root) / "outputs" / "alwayson" / "runs"
        log.mkdir(parents=True, exist_ok=True)
        (log / f"{run_id}.txt").write_text(repr(e), encoding="utf-8")
        outbox.queue(con, root, f"{run_id}:err", f"A {first['kind']} run failed. The reason is in "
                                                 f"outputs/alwayson/runs/{run_id}.txt.")
        return {"run": run_id, "kind": first["kind"], "status": "failed", "why": repr(e)[:200]}
    queued = outbox.queue(con, root, f"{run_id}:0", msg, first["session"])
    store.finish(con, ids, "done", run_id)
    store.end_run(con, run_id, "done", (msg or "")[:500], ai=ai)
    return {"run": run_id, "kind": first["kind"], "status": "done", "events": len(ids), "message": bool(queued)}
