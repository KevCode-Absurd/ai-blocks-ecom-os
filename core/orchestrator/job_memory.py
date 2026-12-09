"""What a scheduled job remembers: the "What you remember" block in every job run's prompt.

A daily check, weekly review or history review that proposes spend must build on what came before. The block holds,
inside a fixed budget and in this order:

1. the agent's working memory (core/memory/agent_memory.working_memory): standing instructions, facts valid today,
   similar past episodes with their outcomes, playbook cards, for the entities in recent tickets and the job's goal;
2. the owner's decisions on tickets in the last 7 days (approved or rejected, with the owner's reasons), from the
   decision ledger;
3. the top of the last brief this same job wrote (outputs/agent/runs/<job>-<time>/brief.md, else the owner's
   outbox note for that run), as a data block.

Every part fails soft: a broken memory store, ledger or brief never stops the job; the block says what could not be
read. What went in (characters per part, sources, errors) is returned for the run record.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.runtime.data_block import data_block

MEMORY_CHARS = 5000      # working memory (agent_memory keeps its own order inside this)
DECISIONS_CHARS = 1500   # the owner's recent decisions
BRIEF_CHARS = 3000       # the top of the previous brief
DECISION_DAYS = 7
ENTITY_DAYS = 14


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _ledger_rows(db: Path, sql: str, args: list) -> list[tuple]:
    from core.memory.warehouse import open_db
    if not Path(db).exists():
        return []
    con = open_db(str(db), read_only=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def recent_entities(db: Path, now: datetime | None = None, limit: int = 20) -> list[str]:
    """Ids of the campaigns, ad sets and ads in tickets proposed lately: today's decision is most likely about them."""
    since = (now or _utc_now()) - timedelta(days=ENTITY_DAYS)
    rows = _ledger_rows(db, "SELECT json_extract_string(payload, '$.entity_id') FROM decision_ledger "
                            "WHERE event_type = 'proposed' AND created_at >= ? ORDER BY seq DESC", [since])
    return list(dict.fromkeys(str(r[0]) for r in rows if r[0]))[:limit]


def recent_decisions(db: Path, now: datetime | None = None, days: int = DECISION_DAYS) -> list[str]:
    """The owner's approvals and rejections in the last `days` days, newest first, with the reason in their words.
    Standing approvals the app applied itself (actor `autonomy`) are left out: they are not the owner's call."""
    since = (now or _utc_now()) - timedelta(days=days)
    rows = _ledger_rows(db, "SELECT ticket_id, event_type, actor, CAST(payload AS VARCHAR), created_at FROM decision_ledger "
                            "WHERE event_type IN ('proposed', 'approved', 'rejected') ORDER BY seq", [])
    proposed, out = {}, []
    for tid, ev, actor, pl, at in rows:
        p = json.loads(pl or "{}")
        if ev == "proposed":
            proposed[tid] = p
            continue
        if actor == "autonomy" or at < since:
            continue
        t = proposed.get(tid, {})
        what = " on ".join(x for x in (str(t.get("action") or p.get("action") or ""),
                                       str(t.get("entity_name") or p.get("entity") or t.get("entity_id") or "")) if x)
        why = str(p.get("why") or "").strip() or "no reason given"
        out.append(f"- {str(at)[:10]} {ev} {tid}{f' ({what})' if what else ''} by {actor}: {why}")
    return out[::-1]


def _run_time(name: str) -> str:
    return name.rsplit("-", 1)[-1]


def previous_brief(root: Path, job: str, run_id: str = "") -> tuple[str, str]:
    """(text, where) of the last brief this job wrote before this run; ("", "") when there is none.
    Looks in order at: a copy kept in the job's run folder, the shared brief.md when the newest earlier run was this
    job, and the owner's outbox note for this job."""
    agent = Path(root) / "outputs" / "agent"
    runs = sorted((d for d in (agent / "runs").glob("*-*") if d.is_dir() and d.name != run_id),
                  key=lambda d: _run_time(d.name), reverse=True) if (agent / "runs").exists() else []
    for d in runs:
        if d.name.startswith(f"{job}-") and (d / "brief.md").exists():
            return (d / "brief.md").read_text(encoding="utf-8"), f"outputs/agent/runs/{d.name}/brief.md"
    if runs and runs[0].name.startswith(f"{job}-") and (agent / "brief.md").exists():
        return (agent / "brief.md").read_text(encoding="utf-8"), "outputs/agent/brief.md"
    box = agent / "outbox"
    for f in sorted(box.glob("*.md"), reverse=True) if box.exists() else []:
        text = f.read_text(encoding="utf-8")
        first = text.splitlines()[0] if text else ""
        if f"({job}, run " in first and (not run_id or run_id not in first):
            return text, f"outputs/agent/outbox/{f.name}"
    return "", ""


def top_of(text: str, cap: int = BRIEF_CHARS) -> str:
    """The start of a brief, cut at a paragraph break before cap, saying how much was left out."""
    text = text.strip()
    if len(text) <= cap:
        return text
    cut = text.rfind("\n\n", 0, cap)
    head = text[:cut if cut > cap // 2 else cap].rstrip()
    return f"{head}\n\n[... {len(text) - len(head):,} more characters in the full brief]"


def _part(stats: dict, name: str, fn):
    """Run one part; on any error note it and return an empty result so the job goes on."""
    try:
        return fn()
    except Exception as e:
        stats["errors"].append(f"{name}: {type(e).__name__}: {str(e)[:160]}")
        return None


def job_memory(root: Path, job: str, purpose: str = "", run_id: str = "", now: datetime | None = None,
               memory_fn=None) -> tuple[str, dict]:
    """The "What you remember" block for one job run, and what went in: {chars: {part: n}, entities, brief_source,
    decisions, errors}. memory_fn stands in for agent_memory.working_memory in tests."""
    root = Path(root)
    db = root / "warehouse.duckdb"
    stats: dict = {"chars": {}, "errors": [], "entities": [], "brief_source": "", "decisions": 0}
    entities = _part(stats, "entities", lambda: recent_entities(db, now)) or []
    stats["entities"] = entities

    def mem() -> str:
        if memory_fn is None:
            from core.memory import agent_memory
            fn = agent_memory.working_memory
        else:
            fn = memory_fn
        return str(fn(root, entities=entities, situation=f"{job}: {purpose}".strip(), budget_chars=MEMORY_CHARS))
    memory = (_part(stats, "working_memory", mem) or "")[:MEMORY_CHARS]
    decisions = _part(stats, "decisions", lambda: recent_decisions(db, now)) or []
    stats["decisions"] = len(decisions)
    dec_text, used = [], 0
    for line in decisions:
        if used + len(line) + 1 > DECISIONS_CHARS:
            dec_text.append(f"- ... and {len(decisions) - len(dec_text)} older decisions")
            break
        dec_text.append(line)
        used += len(line) + 1
    brief, where = _part(stats, "previous_brief", lambda: previous_brief(root, job, run_id)) or ("", "")
    stats["brief_source"] = where

    out = ["## What you remember", "",
           "What came before this run, so it builds on it: do not propose again what the owner just rejected for the "
           "same reason, follow up on what was approved, and say what changed since the last brief.", ""]
    out += ["### Agent memory (instructions, facts, past episodes and their outcomes)", "",
            memory.strip() or "_Nothing in the memory store yet._", ""]
    out += [f"### The owner's decisions on tickets, last {DECISION_DAYS} days", "",
            "\n".join(dec_text) or "_No approvals or rejections in the last 7 days._", ""]
    out += [f"### The last {job} brief ({where or 'none yet'})", "",
            data_block(f"previous_brief:{where}", top_of(brief)) if brief else "_This job has no earlier brief._", ""]
    if stats["errors"]:
        out += ["_Some memory could not be read this run: " + "; ".join(stats["errors"]) + "._", ""]
    stats["chars"] = {"working_memory": len(memory), "decisions": sum(len(x) + 1 for x in dec_text),
                      "previous_brief": len(top_of(brief)) if brief else 0}
    text = "\n".join(out)
    stats["chars"]["total"] = len(text)
    return text, stats
