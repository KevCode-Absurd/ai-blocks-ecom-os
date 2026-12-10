"""The worker: claim the oldest ready event, wait a moment, claim the rest of that session's burst, run ONE handler.

Handlers are deterministic first. The AI (Claude, on the owner's plan, read-only) runs when a person asks something,
and, on its own, when the observer takes a look (alwayson.observer, default on; counted in the daily AI cap):
    job:refresh      core.alwayson.autosync.quick: today so far + yesterday, every few hours in the day (no click)
    job:brief        core.alwayson.brief: the ONE morning message (notifications.yaml); notes wait for it
    job:daily        core.alwayson.autosync.nightly (pull everything new), then core.act.refresh.run: rules -> checks ->
                     route each ticket (cards to the owner,
                     standing approvals written under act.dry_run). One short message only when the owner must act.
    job:weekly_review | job:<name>   the job's scripts (core.pack run --job <name>, no AI)
    watch:approvals  new human approvals in the decision ledger -> one `approval` event each; then the Agent Board's
                     orchestrator pass (core.orchestrator.board.tick: mirror the ledger, finish cards, assist/auto approvals)
    job:board        the Agent Board's orchestrator pass on its own; job:board_propose: every agent posts its ideas
                     (job:daily also asks every agent for ideas after the rules run: the nightly propose)
    approval         core.act deploy for that ticket: the validators, then act.dry_run (true = written, not sent)
    watch:email      core.act inbox (owner replies to the approval email)
    job:memory_reflect  core.memory.agent_memory.reflect (no AI): outcomes now due, duplicate facts merged, stale
                     candidates retired, repeated patterns promoted to candidates, memory/facts.md; just before job:daily
    question         core.runtime.ask, read-only, with its working memory in front (core.memory.agent_memory:
                     instructions.md and the notes index, today's facts, similar past episodes, playbook cards)
    note             saved to memory/notes and as an owner fact in memory/memory.db (what the owner tells it)
    job:watch        core.alwayson.watchers: cheap code checks on the warehouse -> one `signal` event per new finding
    signal           urgent ones start an `investigate` look; the rest go through the interrupt gate (core.alwayson.gate)
    investigate | job:observe   core.alwayson.observer: Claude looks into it read-only and returns a checked JSON result;
                     code writes memory/progress/<task>.md, at most one follow-up timer per task, an episode, and the
                     message through the gate (ping now, or the evening digest). Proposals are suggestions, never changes.
    job:digest       one evening message with everything the gate kept back
    job:catchup      after the laptop was away 6+ hours: check everything, then ONE "while you were away" message
A run that raises is tried again after 5 min, 30 min and 2 h, then marked failed and the owner is told once.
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
from datetime import datetime, timedelta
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
    from core.engine.tuning import Tuning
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
    """The nightly close: pull everything new on its own (core/alwayson/autosync.py, no click, no Claude task), then
    the rules, checks and tickets. While the morning brief is on, the tickets wait for it instead of going out now."""
    from core.act import refresh
    from core.alwayson import autosync, notifications
    pulled = None
    try:
        pulled = autosync.nightly(root)
        trace.current().tool("autosync nightly", {}, json.dumps({k_: (v.get("state") if isinstance(v, dict) else v)
                                                                 for k_, v in pulled.items()}, default=str)[:300],
                             ok=autosync.ok(pulled))
    except Exception as e:
        trace.current().tool("autosync nightly", {}, repr(e)[:300], ok=False)
    brief_on = notifications.brief_mode(root)
    # never a full re-pull here: a failed nightly is retried by the next quick refresh (only the short window)
    r = refresh.run(root, do_sync=False, send=k["send"] and not brief_on)
    try:     # say why each change was proposed (the ticket's own reason), not how it was routed
        t = json.loads((Path(root) / "outputs" / "act" / "tickets.json").read_text(encoding="utf-8"))
        why = {x["ticket_id"]: x.get("why", "") for x in (t if isinstance(t, list) else t.values())}
        for e in r.get("tickets", []):
            e["why"] = why.get(e["ticket_id"]) or e.get("why", "")
    except (OSError, ValueError, KeyError, TypeError):
        pass
    _board(root, "propose")      # PRD 21: the nightly propose (every agent's ideas become cards on the Agent Board)
    return daily_message(r)


def _board(root: Path, what: str) -> dict | None:
    """The Agent Board's orchestrator (core/orchestrator/board_exec.py): `tick` (mirror the ledger, finish executing
    cards, sort rejections, assist/auto approvals) or `propose` (every agent posts its ideas, then the tick). Never
    stops the handler that calls it."""
    try:
        from core.orchestrator import board
        r = board.propose(root, by="orchestrator:nightly") if what == "propose" else board.tick(root, by="orchestrator")
        lv = (r.get("tick") or r).get("level") or {}
        trace.current().tool(f"board {what}", {}, json.dumps({"posted": r.get("posted"), "approved": lv.get("approved")},
                                                             default=str)[:300], ok=True)
        return r
    except Exception as e:
        try:
            trace.current().tool(f"board {what}", {}, repr(e)[:300], ok=False)
        except Exception:
            pass
        return None


def h_refresh(root: Path, events: list, k: dict, con=None) -> str:
    """A quick pull in the day (today so far + yesterday again), only inside the owner's refresh window and when the
    last pull (this, the nightly one, or the app's Refresh button) is older than the refresh interval."""
    from datetime import datetime as _dt
    from core.alwayson import autosync, notifications
    pol = notifications.load(root)["refresh"]
    if not pol["on"] or not notifications.in_refresh_window(root, _dt.now().strftime("%H:%M")):
        return "SILENT"
    age = autosync.minutes_since_last(root)
    if age is not None and age < pol["every_hours"] * 60 * 0.75:
        return "SILENT"
    r = autosync.quick(root)
    trace.current().tool("autosync quick", {}, str((r.get("meta_store") or {}).get("message"))[:300], ok=autosync.ok(r))
    return "SILENT"


def h_brief(root: Path, events: list, k: dict, con=None) -> str:
    """The morning brief (core/alwayson/brief.py): one message, after a last quick pull so yesterday can settle."""
    from core.alwayson import autosync, brief, notifications
    if not notifications.brief_mode(root):
        return "SILENT"
    age = autosync.minutes_since_last(root)
    if age is None or age > 45:
        try:
            autosync.quick(root)
        except Exception as e:
            trace.current().tool("autosync quick", {}, repr(e)[:300], ok=False)
    r = brief.queue(con, root, send=k["send"])
    trace.current().tool("brief", {}, r.get("subject", ""), ok=bool(r.get("queued")))
    return "SILENT"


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
    from core.memory.warehouse import open_db
    last = int(store.get(con, "ledger_seq", "0"))
    try:
        w = open_db(str(Path(root) / "warehouse.duckdb"), read_only=True)
    except Exception:
        return []
    try:
        rows = w.execute("SELECT seq, ticket_id, actor FROM decision_ledger WHERE event_type='approved' AND seq > ? "
                         "AND actor <> 'autonomy' AND ticket_id NOT LIKE 'OC-%' ORDER BY seq", [last]).fetchall()
        done = {r[0] for r in w.execute("SELECT DISTINCT ticket_id FROM decision_ledger WHERE event_type='executed'").fetchall()}
    except Exception:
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
    if (Path(root) / "outputs" / "board" / "board.json").exists():
        _board(root, "tick")           # the board's own approvals (assist / auto) land in the ledger for the next watch
    return "SILENT"


def h_board(root: Path, events: list, k: dict, con=None) -> str:
    _board(root, "propose" if events[0]["kind"] == "job:board_propose" else "tick")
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
    """The owner's replies to approval emails and the brief (PRD 21): core.act.inbox reads unread replies over IMAP
    (peek only while sending is off), keeps only signed replies from listed approvers, moves the board cards, and
    queues one short confirmation (the dispatcher sends it only while sending is on)."""
    from core.act import inbox
    inbox.poll(root, con=con, mark_seen=bool(k.get("send")))
    return "SILENT"


def h_note(root: Path, events: list, k: dict, con=None) -> str:
    for e in events:
        t = json.loads(e["payload"]).get("text", "")
        if t.strip():
            p = memory.remember(root, t)
            try:      # the same note as a dated owner fact; the file note above stays if the store cannot be written
                from core.memory import agent_memory
                ids = ENTITY_ID.findall(t)
                agent_memory.remember_fact(root, t.strip(), source="owner", by="note",
                                           subject=ids[0] if len(ids) == 1 else "account",
                                           kind=agent_memory._guess_kind(t),
                                           evidence=[f"memory/notes/{p.name}"], key=f"note:{p.name}")
            except Exception:
                pass
    return "SILENT"


def h_reflect(root: Path, events: list, k: dict, con=None) -> str:
    from core.memory import agent_memory
    agent_memory.reflect(root)
    return "SILENT"                       # candidates wait on the Memory screen; nothing to message


ENTITY_ID = re.compile(r"\b\d{9,20}\b")   # Meta campaign, ad set and ad ids


def working_memory(root: Path, text: str) -> str:
    """The run's memory block: core memory, facts, similar episodes and cards for what the owner asked. Falls back to
    the file memory alone if the store cannot be read."""
    try:
        from core.memory import agent_memory
        return agent_memory.working_memory(root, entities=list(dict.fromkeys(ENTITY_ID.findall(text))), situation=text)
    except Exception:
        return memory.context(root)


def _claude(root: Path, prompt: str, k: dict, con, *, label: str, what: str, args: dict,
            waits: str = "This waits") -> str:
    """One read-only AI run on the owner's plan (or the provider models.yaml names), with the shared guards: the
    daily AI cap and the budget gate defer it, the plan's limit defers it an hour, and the call is metered."""
    if con is not None and store.ai_runs_today(con) >= k["max_ai"]:
        raise Deferred("today's AI runs are used up", store.now().replace(hour=23, minute=59) + timedelta(minutes=5))
    gate_ = trace.budget_gate(root, what)      # core/trace.py: act.budget_usd_day / _run
    if gate_:
        try:     # the owner is told once a day; the work waits for tomorrow, it is not dropped
            if con is not None:
                outbox.queue(con, root, f"budget:{store.now():%Y-%m-%d}", f"{waits}: " + gate_["error"])
        except Exception:
            pass
        raise Deferred(gate_["error"], store.now().replace(hour=23, minute=59) + timedelta(minutes=5))
    from core import models
    c = models.choice(root, "questions")
    k = {**k, "model": c["model"] or k["model"]}
    if not models.on_plan(c):    # another provider (or Claude by API key): it answers from the memory put in front of it
        return _ask_other(root, prompt, args.get("question", what), c)
    from core.runtime.ask import ask
    with trace.meter("model", label, root=root, model=k["model"], via="core.runtime.ask") as m:
        try:
            rec = ask(root, prompt, model=k["model"])
        except Exception as e:
            if PLAN_LIMIT.search(str(e)):
                raise Deferred("the Claude plan's limit", store.now() + timedelta(hours=1)) from e
            raise
        ans = str(rec.get("answer") or "")
        res = rec.get("result") or {}
        tin, tout = trace.usage_tokens(res.get("usage"))
        m.set(usd=res.get("notional_cost_usd"), ok=not res.get("is_error"), tokens_in=tin, tokens_out=tout,
              error=str(res.get("text") or "")[:300] if res.get("is_error") else None,
              args={"model": k["model"], **args},
              result={"answer_chars": len(ans), "turns": res.get("num_turns"), "files_read": len(rec.get("files_read") or []),
                      "cards_cited": rec.get("cards_cited"), "denied": len(rec.get("denied") or []),
                      "is_error": res.get("is_error")})
    if PLAN_LIMIT.search(ans[:300]):
        raise Deferred("the Claude plan's limit", store.now() + timedelta(hours=1))
    return ans


def h_question(root: Path, events: list, k: dict, con=None) -> str:
    qs = [str((lambda p: p.get("text") or p.get("note") or "")(json.loads(e["payload"]))).strip() for e in events]
    q = "\n".join(x for x in qs if x)
    if not q:
        return "SILENT"
    mem = working_memory(root, q)
    try:     # what failed, what was slow, what it cost (core/observe.py), unless working memory already has it
        from core import observe
        tc = "" if observe.CONTEXT_HEAD in mem else observe.trace_context(root)
    except Exception:
        tc = ""
    prompt = ("What you remember (standing instructions and notes index, then dated facts, past episodes with what "
              "happened next, and playbook cards; each item names its source and date: cite it, and say you do not "
              "know when memory does not say):\n"
              f"{mem}" + (f"\n\n{tc}" if tc else "") + f"\n\nThe owner asks:\n{q}")
    trace.current().step("working memory", {"chars": len(prompt) - len(q)})
    return _claude(root, prompt, k, con, label="Claude ask (read-only)", what="the owner's question",
                   args={"question": q[:300]}, waits="Your question waits")


# ------------------------------------------------------------------ proactive: watchers, signals, the observer, the digest
def observer_on(root: Path) -> bool:
    from core.engine.tuning import Tuning
    return bool(Tuning(root).get("alwayson.observer", True))


def h_watch(root: Path, events: list, k: dict, con=None) -> str:
    """Cheap code checks on the warehouse; each new finding becomes one `signal` event (once a day per finding)."""
    from core.alwayson import watchers
    sigs = watchers.detect(root)
    new = watchers.to_events(con, sigs) if con is not None else []
    trace.current().step("watchers", {"signals": len(sigs), "new": len(new)})
    try:  # once a day: profit budget moves as Board cards, purchase and fatigue lines for the brief, Monday briefs
        from core.engine import weekly_moves
        wm = weekly_moves.tick(root)
        if wm.get("ran"):
            trace.current().step("weekly moves", {"budget_moves": wm.get("moves")})
    except Exception as exc:
        trace.current().step("weekly moves tick failed", {"error": str(exc)[:160]})
    try:  # the AEO board's weekly rerun (owner's setting on the board) and its line for the morning brief
        from core.engine import aeo_insights
        r = aeo_insights.tick(root)
        if r.get("ran"):
            trace.current().step("aeo weekly rerun started", {"engines": (r.get("job") or {}).get("engines")})
    except Exception as exc:
        trace.current().step("aeo weekly tick failed", {"error": str(exc)[:160]})
    return "SILENT"


def h_signal(root: Path, events: list, k: dict, con=None) -> str:
    """Urgent signals start a look by the observer (one per day per set of signal types); the rest go through the
    interrupt gate, which usually keeps them for the evening digest."""
    from core.alwayson import gate
    sigs = [json.loads(e["payload"]) for e in events]
    urgent = [s for s in sigs if s.get("severity") == "urgent"]
    look = bool(urgent) and observer_on(root) and store.ai_runs_today(con) < k["max_ai"]
    for s in sigs:
        if look and s in urgent:
            continue
        gate.offer(con, root, f"signal:{s['type']}:{s.get('entity')}:{s.get('day')}", s.get("text", ""),
                   kind=f"signal:{s['type']}", money=float(s.get("money") or 0), urgent=s.get("severity") == "urgent")
    if look:
        day = store.now().date().isoformat()
        types = "+".join(sorted({s["type"] for s in urgent}))
        store.add_event(con, "watch", f"investigate:{day}:{types}", "investigate",
                        {"reason": f"watchers raised {types}", "signals": urgent})
    return "SILENT"


def _new_data_since_last_look(root: Path) -> bool:
    """True when a pull finished after the last scheduled look (or there was no look yet). Records this look's time in
    outputs/alwayson/last_look.json (one small file, overwritten)."""
    from core.alwayson import autosync
    p = Path(root) / "outputs" / "alwayson" / "last_look.json"
    try:
        last = json.loads(p.read_text(encoding="utf-8")).get("at", "")
    except (OSError, ValueError):
        last = ""
    s = autosync.state(root)
    pulled = max((str((s.get(m) or {}).get("finished") or "") for m in ("quick", "nightly", "resync")), default="")
    fresh = not last or (pulled and pulled > last)
    if fresh:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"at": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
    return bool(fresh)


def h_investigate(root: Path, events: list, k: dict, con=None) -> str:
    """A look by the observer (core/alwayson/observer.py): read-only Claude, structured result, then code writes the
    progress file, the follow-up timer, the episode and the message (through the gate). Returns SILENT: the gate
    already decided whether and when the owner hears about it."""
    from core.alwayson import observer
    if not observer_on(root):
        return "SILENT"
    payloads = [json.loads(e["payload"]) for e in events]
    signals = [s for p in payloads for s in (p.get("signals") or [])]
    scheduled = events[0]["kind"] == "job:observe"
    notes = [] if scheduled else [p.get("note", "") for p in payloads if p.get("note")]   # a follow-up's own question
    if scheduled:
        reason = "the scheduled look (observe timer)"
        try:
            from core.alwayson import watchers
            signals = signals or watchers.detect(root)
        except Exception:
            pass
        if not signals and not _new_data_since_last_look(root):
            return "SILENT"    # nothing flagged and no new numbers since the last look: no Claude run
    elif notes and not signals:
        reason = "a follow-up you set for yourself came due"
    else:
        reason = "; ".join(dict.fromkeys(p.get("reason", "") for p in payloads if p.get("reason"))) or "a signal"
    situation = reason + " " + " ".join(s.get("text", "") for s in signals) + " " + " ".join(notes)
    ents = [s.get("entity") for s in signals if str(s.get("entity", "")).isdigit()]
    try:
        from core.memory import agent_memory
        mem = agent_memory.working_memory(root, entities=ents, situation=situation[:2000], budget_chars=5000)
    except Exception:
        mem = memory.context(root)
    prompt = observer.build_prompt(root, reason, signals, mem, note="\n".join(notes))
    trace.current().step("observer prompt", {"chars": len(prompt), "signals": len(signals), "notes": len(notes)})
    ans = _claude(root, prompt, k, con, label="Claude observer (read-only)", what="a look on its own",
                  args={"question": reason[:300]}, waits="A look the agent wanted to take waits")
    r = observer.parse(ans)
    from core.engine.tuning import Tuning
    done = observer.apply(con, root, events[0]["id"], r, signals, reason=reason,
                          max_followups=int(Tuning(root).get("alwayson.max_followups", 5)))
    trace.current().step("observer result", {"severity": r["severity"], "proposals": len(r.get("proposals") or []),
                                             "parse_problems": r.get("parse_problems"), **{k_: v for k_, v in done.items()
                                                                                          if k_ != "progress"}})
    return "SILENT"


def h_digest(root: Path, events: list, k: dict, con=None) -> str:
    from core.alwayson import gate
    gate.send_digest(con, root)
    gate.prune(con)
    return "SILENT"


def h_catchup(root: Path, events: list, k: dict, con=None) -> str:
    """The laptop was asleep or off for a while: check everything now and send ONE "while you were away" message with
    what waited, instead of a burst of old alarms."""
    from core.alwayson import gate, watchers
    p = json.loads(events[0]["payload"])
    watchers.to_events(con, watchers.detect(root))
    for e in list(_drain_signals(con)):
        s = json.loads(e["payload"])
        gate.offer(con, root, f"signal:{s['type']}:{s.get('entity')}:{s.get('day')}", s.get("text", ""),
                   kind=f"signal:{s['type']}", money=float(s.get("money") or 0), urgent=False)
    gate.send_digest(con, root, heading=f"While you were away ({p.get('away', 'a while')}), the agent noticed:")
    return "SILENT"


def _drain_signals(con):
    """Claim every ready signal event (they are folded into the catch-up message, so no separate look is started)."""
    rows = con.execute("SELECT * FROM events WHERE status='pending' AND kind='signal'").fetchall()
    con.executemany("UPDATE events SET status='done' WHERE id=?", [(r["id"],) for r in rows])
    return rows


OTHER_SYSTEM = ("You are this brand's Meta media-buying agent, answering the owner. You cannot open files or call tools: use "
                "only what is written below (your memory, past episodes, playbook cards and the latest summaries). Write "
                "plainly, for a busy owner, short paragraphs, no jargon. Name the source and date of every number you use. "
                "If what is below does not say, say you do not know and what the owner could check. Never invent numbers.")


def _ask_other(root: Path, prompt: str, q: str, c: dict) -> str:
    from core import models
    with trace.meter("model", f"{models.PROVIDERS[c['provider']]['label']} ask (memory only)", root=root, model=c["model"],
                     via="core.models.complete") as m:
        r = models.complete(root, "questions", OTHER_SYSTEM, prompt)
        m.set(usd=r.get("usd"), ok=r["ok"], tokens_in=r.get("tokens_in"), tokens_out=r.get("tokens_out"), error=r.get("error"),
              args={"model": c["model"], "provider": c["provider"], "question": q[:300]}, result={"answer_chars": len(r["text"])})
    if not r["ok"]:
        raise RuntimeError(f"{c['provider']} {c['model']}: {r.get('error')}")
    return r["text"]


HANDLERS = {"job:daily": h_daily, "job:memory_reflect": h_reflect, "watch:approvals": h_watch_approvals, "approval": h_approval,
            "watch:email": h_email, "note": h_note, "question": h_question, "job:watch": h_watch, "signal": h_signal,
            "investigate": h_investigate, "job:observe": h_investigate, "job:digest": h_digest,
            "job:catchup": h_catchup, "job:refresh": h_refresh, "job:brief": h_brief, "job:board": h_board,
            "job:board_propose": h_board}
AI_KINDS = {"question", "investigate", "job:observe"}
RETRY_AFTER = [timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2)]   # then the run is marked failed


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
    except Exception as e:
        tries = max(int(e_["attempts"] or 0) for e_ in burst)
        if tries < len(RETRY_AFTER):   # a passing problem (busy warehouse, network, a crash): try again later, capped
            store.defer(con, ids, store.now() + RETRY_AFTER[tries])
            store.end_run(con, run_id, "retrying", f"try {tries + 1} of {len(RETRY_AFTER) + 1}: {repr(e)[:400]}", ai=ai)
            return {"run": run_id, "kind": first["kind"], "status": "retrying", "why": repr(e)[:200],
                    "until": store.iso(store.now() + RETRY_AFTER[tries])}
        store.finish(con, ids, "failed", run_id)
        store.end_run(con, run_id, "failed", repr(e)[:500], ai=ai)
        log = Path(root) / "outputs" / "alwayson" / "runs"
        log.mkdir(parents=True, exist_ok=True)
        (log / f"{run_id}.txt").write_text(repr(e), encoding="utf-8")
        outbox.queue(con, root, f"{run_id}:err", f"A {first['kind']} run failed {tries + 1} times. The reason is in "
                                                 f"outputs/alwayson/runs/{run_id}.txt.")
        return {"run": run_id, "kind": first["kind"], "status": "failed", "why": repr(e)[:200]}
    queued = outbox.queue(con, root, f"{run_id}:0", msg, first["session"],
                          kind="reply" if first["kind"] == "question" else "note")
    store.finish(con, ids, "done", run_id)
    store.end_run(con, run_id, "done", (msg or "")[:500], ai=ai)
    return {"run": run_id, "kind": first["kind"], "status": "done", "events": len(ids), "message": bool(queued)}
