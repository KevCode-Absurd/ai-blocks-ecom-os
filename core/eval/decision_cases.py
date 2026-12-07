"""Every decision a person makes on a proposed change becomes an owner-labelled eval case, the moment it is made.

approvals.record calls `on_decision` after it writes the approved or rejected event, for every channel: email replies,
Slack and WhatsApp buttons, Teams and email links, and the console. The case goes into the same store as
core/eval/cases.py (<brand>/evals/cases.jsonl), with the same id the ledger seeding would give it
(owner:<ticket>:<ledger seq>), so `cases.seed` never adds it twice.

    label   the owner's call: approved, rejected, or edited (approved after changing it; the edit is kept)
    inputs  the ticket as proposed, the day's numbers (the run's day and goal; spend, purchases, revenue and ROAS over
            the 7 days before, for the account and for the ticket's own campaign, ad set or ad), the R6 signal status
            and the brand's guardrails

Decisions by the autonomy dial and undo tickets are not labels from a person, so they are not cases.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from core.eval import cases

SKIP_ACTORS = ("autonomy",)
SKIP_CHANNELS = ("undo",)


def _root_of(con) -> Path | None:
    """The brand folder: the warehouse file's folder."""
    try:
        r = con.execute("SELECT path FROM duckdb_databases() WHERE database_name = current_database()").fetchone()
    except Exception:
        return None
    return Path(r[0]).parent if r and r[0] else None


def _ticket(root: Path, ticket_id: str) -> dict | None:
    for p in (root / "outputs" / "act" / "tickets.json", root / "outputs" / "decision-planner" / "tickets.json"):
        try:
            tk = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
        except ValueError:
            continue
        tk = tk.get("tickets", tk) if isinstance(tk, dict) else tk
        for t in tk if isinstance(tk, list) else []:
            if isinstance(t, dict) and t.get("ticket_id") == ticket_id:
                return t
    return None


def _run(root: Path) -> dict:
    try:
        return json.loads((root / "outputs" / "act" / "daily_run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _sums(con, day: str, where: str = "", args: list | None = None) -> dict | None:
    """Spend, purchases, revenue and ROAS over the 7 days before `day` (campaign rows, so nothing counts twice)."""
    try:
        end = date.fromisoformat(day)
    except ValueError:
        return None
    start = end - timedelta(days=7)
    try:
        r = con.execute("SELECT SUM(spend), SUM(purchases), SUM(purchase_value), COUNT(DISTINCT date) "
                        f"FROM main.meta_daily_insights WHERE date >= ? AND date < ? {where}",
                        [start, end, *(args or [])]).fetchone()
    except Exception:
        return None
    if not r or r[0] is None:
        return None
    spend, buys, value = float(r[0] or 0), float(r[1] or 0), float(r[2] or 0)
    return {"from": str(start), "to": str(end - timedelta(days=1)), "days": int(r[3] or 0), "spend": round(spend, 2),
            "purchases": round(buys, 2), "revenue": round(value, 2), "roas": round(value / spend, 3) if spend else None}


def numbers(con, root: Path, ticket: dict, day: str) -> dict:
    run = _run(root)
    out = {"day": day, "run_day": run.get("day"), "goal": run.get("goal"), "dry_run": run.get("dry_run", True)}
    out["account_7d"] = _sums(con, day, "AND level = 'campaign'")
    lvl, eid = str(ticket.get("level") or ""), str(ticket.get("entity_id") or "")
    if lvl in ("campaign", "adset", "ad") and eid:
        out[f"{lvl}_7d"] = _sums(con, day, "AND level = ? AND entity_id = ?", [lvl, eid])
    ev = ticket.get("evidence") or {}
    out["evidence"] = {k: ev.get(k) for k in ("window_days", "roas_window", "breakeven_roas", "spend", "purchases", "margin_mode")
                       if ev.get(k) is not None}
    return out


def on_decision(con, ticket_id: str, decision: str, actor: str, channel: str, why: str = "", *, edit: dict | None = None,
                root=None) -> dict | None:
    """Save the decision as an owner-labelled case. Returns the case, or None when it is not a person's label on a
    known ticket (or it is saved already)."""
    if decision not in ("approved", "rejected") or str(actor).startswith(SKIP_ACTORS) or channel in SKIP_CHANNELS:
        return None
    root = Path(root) if root else _root_of(con)
    if root is None:
        return None
    t = _ticket(root, ticket_id)
    if not t:
        return None
    seq = con.execute("SELECT MAX(seq) FROM decision_ledger WHERE ticket_id = ? AND event_type = ?", [ticket_id, decision]).fetchone()[0]
    cid = f"owner:{ticket_id}:{seq}"
    if any(c.get("id") == cid for c in cases.load_cases(root)):
        return None
    now = datetime.now()
    day = str(now.date())
    call = "edited" if edit and decision == "approved" else decision
    exp = {"kind": "owner_label", "decision": decision, "call": call, "why": why or "", "by": actor, "channel": channel}
    if edit:
        exp["edit"] = edit
    proposed = {**t, "ticket_id": ticket_id}
    proposed.pop("validator", None)
    ins = {"ticket": proposed, "signal": cases._signal((t.get("validator") or {}).get("checks") or []),
           "today": day, "brain": cases._guardrails(root),
           "numbers": numbers(con, root, t, str(_run(root).get("day") or day))}
    verb = {"approved": "approved", "rejected": "rejected", "edited": "edited and approved"}[call]
    case = {"id": cid, "source": "owner_label", "day": day, "at": now.isoformat(timespec="seconds"), "ticket_id": ticket_id,
            "title": f"You {verb} {str(t.get('action') or 'change').replace('_', ' ')}: {t.get('entity_name') or ticket_id}"[:140],
            "inputs": ins, "expected": exp, "channel": channel,
            "label_from": f"decision_ledger seq {seq} ({decision} by {actor} via {channel})",
            "key": cases._key(proposed, exp, day), "saved_at": now.isoformat(timespec="seconds")}
    cases._append(root / cases.CASES, [case])
    return case


def counts(root) -> dict:
    """Owner-labelled cases by call and by channel (the Approvals screen and the Evals tab show these)."""
    by_call: dict[str, int] = {}
    by_channel: dict[str, int] = {}
    for c in cases.load_cases(root):
        if c.get("source") != "owner_label":
            continue
        e = c.get("expected") or {}
        k = e.get("call") or e.get("decision") or "?"
        by_call[k] = by_call.get(k, 0) + 1
        ch = e.get("channel") or c.get("channel") or "earlier"
        by_channel[ch] = by_channel.get(ch, 0) + 1
    return {"total": sum(by_call.values()), "by_call": by_call, "by_channel": by_channel}
