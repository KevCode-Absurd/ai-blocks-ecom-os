"""The worker: claim the oldest ready event, wait a moment, claim the rest of that session's burst, run ONE handler.

Handlers are deterministic first. The AI (Claude, on the owner's plan, read-only) runs only when a person asks
something; everything a timer starts is scripts:
    job:daily        core.act.refresh.run: sync new days -> rules -> checks -> route each ticket (cards to the owner,
                     standing approvals written under act.dry_run). One short message only when the owner must act.
    job:weekly_review | job:<name>   the job's scripts (core.pack run --job <name>, no AI)
    watch:approvals  new human approvals in the decision ledger -> one `approval` event each
    approval         core.act deploy for that ticket: the validators, then act.dry_run (true = written, not sent)
    watch:email      core.act inbox (owner replies to the approval email)
    job:memory_reflect  core.memory.agent_memory.reflect (no AI): outcomes now due, duplicate facts merged, stale
                     candidates retired, repeated patterns promoted to candidates, memory/facts.md; just before job:daily
    question         core.runtime.ask, read-only, with its working memory in front (core.memory.agent_memory:
                     instructions.md and the notes index, today's facts, similar past episodes, playbook cards)
    note             saved to memory/notes and as an owner fact in memory/memory.db (what the owner tells it)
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

from core import trace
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
    ship = (r.get("shipping") or {}).get("say") or []
    if not ask and not broken and not done and not ship:
        return "SILENT"
    L = [f"Daily run {r.get('day')}" + (" (dry run: nothing changed in Meta)" if r.get("dry_run") else "")]
    if broken:
        L.append("Needs a look: " + ", ".join(broken) + " failed. See outputs/act/daily_run.md.")
    if ask:
        L.append(f"{len(ask)} change(s) wait for your yes (approve or reject them in the console, Actions):")
        L += [f"- {t['ticket_id']} {t.get('action', '')} {t.get('entity', '')}: {str(t.get('why', ''))[:140]}" for t in ask[:6]]
    if done:
        L.append(f"{len(done)} change(s) under your standing approval " + ("written out, not sent." if r.get("dry_run") else "made."))
    if ship:   # shipping data: where orders fail (held with the rest while sending is off)
        L.append("Shipping:")
        L += [f"- {x}" for x in ship[:3]]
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
    trace.current().tool(f"core.pack run --job {job}", {"job": job}, (p.stdout or p.stderr or "")[-300:], ok=p.returncode == 0)
    if p.returncode:
        return f"The {job.replace('_', ' ')} job stopped with an error. The log is in outputs/alwayson/runs."
    return "SILENT"                       # its findings reach the owner through the next daily run's tickets


def watch_approvals(con, root: Path) -> list[int]:
    """New human approvals in the ledger become `approval` events (the standing-approval route deploys its own; an
    owner control `OC-...` from the console's Ads screen is executed by core/console/controls.py at the press)."""
    import duckdb  # noqa: PLC0415
    last = int(store.get(con, "ledger_seq", "0"))
    try:
        w = duckdb.connect(str(Path(root) / "warehouse.duckdb"), read_only=True)
    except Exception:  # noqa: BLE001  (the warehouse is busy: try at the next tick)
        return []
    try:
        rows = w.execute("SELECT seq, ticket_id, actor FROM decision_ledger WHERE event_type='approved' AND seq > ? "
                         "AND actor <> 'autonomy' AND ticket_id NOT LIKE 'OC-%' ORDER BY seq", [last]).fetchall()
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
    new = watch_approvals(con, root)
    if new:
        trace.current().step("new approvals in the ledger", {"events": len(new)})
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
        trace.current().tool("core.act deploy", {"ticket_id": tid, "by": by},
                             ("dry run: written, not sent" if dry else "made") if ok else tail[-300:], ok=ok)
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
            p = memory.remember(root, t)
            try:      # the same note as a dated owner fact; the file note above stays if the store cannot be written
                from core.memory import agent_memory  # noqa: PLC0415
                ids = ENTITY_ID.findall(t)
                agent_memory.remember_fact(root, t.strip(), source="owner", by="note",
                                           subject=ids[0] if len(ids) == 1 else "account",
                                           kind=agent_memory._guess_kind(t),  # noqa: SLF001
                                           evidence=[f"memory/notes/{p.name}"], key=f"note:{p.name}")
            except Exception:  # noqa: BLE001
                pass
    return "SILENT"


def h_reflect(root: Path, events: list, k: dict, con=None) -> str:
    from core.memory import agent_memory  # noqa: PLC0415
    agent_memory.reflect(root)
    return "SILENT"                       # candidates wait on the Memory screen; nothing to message


ENTITY_ID = re.compile(r"\b\d{9,20}\b")   # Meta campaign, ad set and ad ids


def working_memory(root: Path, text: str) -> str:
    """The run's memory block: core memory, facts, similar episodes and cards for what the owner asked. Falls back to
    the file memory alone if the store cannot be read."""
    try:
        from core.memory import agent_memory  # noqa: PLC0415
        return agent_memory.working_memory(root, entities=list(dict.fromkeys(ENTITY_ID.findall(text))), situation=text)
    except Exception:  # noqa: BLE001
        return memory.context(root)


def h_question(root: Path, events: list, k: dict, con=None) -> str:
    if store.ai_runs_today(con) >= k["max_ai"]:
        raise Deferred("today's AI runs are used up", store.now().replace(hour=23, minute=59) + timedelta(minutes=5))
    from core.runtime.ask import ask  # noqa: PLC0415
    qs = [str((lambda p: p.get("text") or p.get("note") or "")(json.loads(e["payload"]))).strip() for e in events]
    q = "\n".join(x for x in qs if x)
    if not q:
        return "SILENT"
    gate = trace.budget_gate(root, "the owner's question")      # core/trace.py: act.budget_usd_day / _run
    if gate:
        try:     # the owner is told once a day; the question waits for tomorrow, it is not dropped
            if con is not None:
                outbox.queue(con, root, f"budget:{store.now():%Y-%m-%d}", "Your question waits: " + gate["error"])
        except Exception:  # noqa: BLE001
            pass
        raise Deferred(gate["error"], store.now().replace(hour=23, minute=59) + timedelta(minutes=5))
    mem = working_memory(root, q)
    try:     # what failed, what was slow, what it cost (core/observe.py), unless working memory already has it
        from core import observe  # noqa: PLC0415
        tc = "" if observe.CONTEXT_HEAD in mem else observe.trace_context(root)
    except Exception:  # noqa: BLE001
        tc = ""
    prompt = ("What you remember (standing instructions and notes index, then dated facts, past episodes with what "
              "happened next, and playbook cards; each item names its source and date: cite it, and say you do not "
              "know when memory does not say):\n"
              f"{mem}" + (f"\n\n{tc}" if tc else "") + f"\n\nThe owner asks:\n{q}")
    trace.current().step("working memory", {"chars": len(prompt) - len(q)})
    from core import models  # noqa: PLC0415
    c = models.choice(root, "questions")
    k = {**k, "model": c["model"] or k["model"]}
    if not models.on_plan(c):    # another provider (or Claude by API key): it answers from the memory put in front of it
        return _ask_other(root, prompt, q, c)
    with trace.meter("model", "Claude ask (read-only)", root=root, model=k["model"], via="core.runtime.ask") as m:
        try:
            rec = ask(root, prompt, model=k["model"])
        except Exception as e:  # noqa: BLE001
            if PLAN_LIMIT.search(str(e)):
                raise Deferred("the Claude plan's limit", store.now() + timedelta(hours=1)) from e
            raise
        ans = str(rec.get("answer") or "")
        res = rec.get("result") or {}
        tin, tout = trace.usage_tokens(res.get("usage"))
        m.set(usd=res.get("notional_cost_usd"), ok=not res.get("is_error"), tokens_in=tin, tokens_out=tout,
              error=str(res.get("text") or "")[:300] if res.get("is_error") else None,
              args={"model": k["model"], "question": q[:300]},
              result={"answer_chars": len(ans), "turns": res.get("num_turns"), "files_read": len(rec.get("files_read") or []),
                      "cards_cited": rec.get("cards_cited"), "denied": len(rec.get("denied") or []),
                      "is_error": res.get("is_error")})
    if PLAN_LIMIT.search(ans[:300]):
        raise Deferred("the Claude plan's limit", store.now() + timedelta(hours=1))
    return ans


OTHER_SYSTEM = ("You are this brand's Meta media-buying agent, answering the owner. You cannot open files or call tools: use "
                "only what is written below (your memory, past episodes, playbook cards and the latest summaries). Write "
                "plainly, for a busy owner, short paragraphs, no jargon. Name the source and date of every number you use. "
                "If what is below does not say, say you do not know and what the owner could check. Never invent numbers.")


def _ask_other(root: Path, prompt: str, q: str, c: dict) -> str:
    from core import models  # noqa: PLC0415
    with trace.meter("model", f"{models.PROVIDERS[c['provider']]['label']} ask (memory only)", root=root, model=c["model"],
                     via="core.models.complete") as m:
        r = models.complete(root, "questions", OTHER_SYSTEM, prompt)
        m.set(usd=r.get("usd"), ok=r["ok"], tokens_in=r.get("tokens_in"), tokens_out=r.get("tokens_out"), error=r.get("error"),
              args={"model": c["model"], "provider": c["provider"], "question": q[:300]}, result={"answer_chars": len(r["text"])})
    if not r["ok"]:
        raise RuntimeError(f"{c['provider']} {c['model']}: {r.get('error')}")
    return r["text"]


HANDLERS = {"job:daily": h_daily, "job:memory_reflect": h_reflect, "watch:approvals": h_watch_approvals, "approval": h_approval,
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
    fn = trace.wrap_handler(fn, root, first["kind"], {"run_id": run_id, "events": len(ids), "session": first["session"],
                                                      "ai": ai})   # core/trace.py: outputs/traces/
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
