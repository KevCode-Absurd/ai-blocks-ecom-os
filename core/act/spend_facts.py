"""Budget and spend numbers for a ticket, from the brand's own data, never from the ticket.

The money rules (R3 account spend cap, R4 at most +20% in 48 hours) used to read the current budget, the account's
spend after the change and the raises already made from the ticket itself. A ticket is written by a script, the agent
or a button, so a wrong number there could slip past the cap. Here the same numbers come from the warehouse:

    current_daily_budget       the entity's daily budget (raw.meta_campaigns / raw.meta_adsets, or the caller's live read)
    account_daily_budget       the daily budgets of everything switched on: campaign budgets, plus ad set budgets in
                               campaigns without one
    account_daily_spend_after  account_daily_budget with this entity's budget swapped for the proposed one; when no
                               budgets are on file, the last 7 days' average account spend (meta_daily_insights) plus
                               the change
    raised_pct_48h             budget raises on this entity in the last 48 hours: changes made (`executed`) and owner
                               changes on their way to Meta (queued or running), from the decision ledger

Every read fails soft to None: the validators then decide (block a live write, let a draft through with a note).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOLERANCE = 0.10          # a ticket number more than 10% away from the recomputed one is blocked
PENDING = ("running", "waiting_for_agent", "queued", "done")   # owner changes that did or will reach Meta


def _rows(con, sql: str, args: list | None = None) -> list | None:
    try:
        return con.execute(sql, args or []).fetchall()
    except Exception:
        return None


def _f(v) -> float | None:
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def entity_budget(con, level: str, entity_id: str) -> float | None:
    """The entity's daily budget as the warehouse has it (None for an ad, or one with no budget of its own)."""
    tbl, idc = ("meta_adsets", "adset_id") if level in ("adset", "ad_set") else ("meta_campaigns", "campaign_id")
    if level == "ad":
        return None
    r = _rows(con, f"SELECT try_cast(daily_budget AS DOUBLE) FROM raw.{tbl} WHERE {idc} = ?", [str(entity_id)])
    return _f(r[0][0]) if r else None


def account_budgets(con) -> dict[str, float] | None:
    """{campaign or ad set id: daily budget} for everything switched on that spends on its own budget: campaign
    budgets, plus ad set budgets in live campaigns without one. None when the campaigns table cannot be read."""
    camps = _rows(con, "SELECT campaign_id, try_cast(daily_budget AS DOUBLE), upper(coalesce(status, '')) "
                       "FROM raw.meta_campaigns")
    if camps is None:
        return None
    on = {str(c): (_f(b) or 0.0) for c, b, s in camps if s == "ACTIVE"}
    out = {c: b for c, b in on.items() if b}
    sets = _rows(con, "SELECT adset_id, campaign_id, try_cast(daily_budget AS DOUBLE), upper(coalesce(status, '')) "
                      "FROM raw.meta_adsets") or []
    out.update({str(a): _f(b) for a, c, b, s in sets if s == "ACTIVE" and str(c) in on and not on[str(c)] and _f(b)})
    return out


def account_daily_budget(con) -> float | None:
    """The account's daily budgets switched on, added up (None when they cannot be read)."""
    b = account_budgets(con)
    return round(sum(b.values()), 2) if b is not None else None


def recent_account_spend(con, days: int = 7) -> float | None:
    """Average daily account spend over the last `days` days on file (meta_daily_insights, account level)."""
    r = _rows(con, "SELECT avg(s) FROM (SELECT date, sum(spend) AS s FROM meta_daily_insights WHERE level = 'account' "
                   "AND date > (SELECT max(date) FROM meta_daily_insights WHERE level = 'account') - ? "
                   "GROUP BY date)", [days])
    return _f(r[0][0]) if r else None


def raised_pct_48h(con, entity_id: str, now: datetime | None = None) -> float:
    """Percent raises on this entity's budget in the last 48 hours, added up: changes made, and owner changes queued
    or running (an owner change that was only a dry run, failed or was not sent does not count)."""
    since = (now or datetime.now(timezone.utc).replace(tzinfo=None)) - timedelta(hours=48)
    rows = _rows(con, "SELECT ticket_id, event_type, CAST(payload AS VARCHAR) FROM decision_ledger "
                      "WHERE created_at >= ? AND event_type IN ('executed', 'approved', 'note') ORDER BY seq",
                 [since]) or []
    executed, owner, status = {}, {}, {}
    for tid, ev, pl in rows:
        p = json.loads(pl or "{}")
        if ev == "executed" and p.get("op") == "budget" and str(p.get("entity_id")) == str(entity_id):
            b, a = _f((p.get("before") or {}).get("daily_budget")), _f((p.get("after") or {}).get("daily_budget"))
            if b and a and a > b:
                executed[tid] = 100 * (a - b) / b
        elif ev == "approved" and p.get("source") == "owner_control" and p.get("action") == "budget" \
                and str(p.get("entity_id")) == str(entity_id):
            b, a = _f(p.get("budget_before")), _f(p.get("value"))
            if b and a and a > b:
                owner[tid] = 100 * (a - b) / b
        elif ev == "note" and p.get("kind") == "owner_control":
            status[tid] = p.get("status")
    pending = {t: pct for t, pct in owner.items() if t not in executed and status.get(t) in PENDING}
    return round(sum(executed.values()) + sum(pending.values()), 2)


def recompute(root, t: dict, con=None, current: float | None = None, now: datetime | None = None) -> dict:
    """The ticket's money numbers from the brand's data. `current`: the entity's budget from a fresher live read (the
    console's live status), used instead of the warehouse's. Every value is None when it cannot be read."""
    out = {"current_daily_budget": None, "account_daily_budget": None, "account_daily_spend_after": None,
           "raised_pct_48h": None, "source": "", "errors": []}
    own = con is None
    if own:
        db = Path(root) / "warehouse.duckdb" if root else None
        if db is None or not db.exists():
            out["errors"].append("no warehouse")
            return out
        try:
            from core.memory.warehouse import open_db
            con = open_db(str(db), read_only=True)
        except Exception as e:
            out["errors"].append(f"warehouse: {type(e).__name__}")
            return out
    try:
        level, eid = str(t.get("level") or "campaign"), str(t.get("entity_id") or "")
        wh = entity_budget(con, level, eid)
        cur = _f(current) if current is not None else wh
        new = _f(t.get("proposed_daily_budget"))
        budgets = account_budgets(con)
        total = round(sum(budgets.values()), 2) if budgets is not None else None
        out.update(current_daily_budget=cur, account_daily_budget=total, raised_pct_48h=raised_pct_48h(con, eid, now))
        if new is not None and budgets:
            out["account_daily_spend_after"] = round(total - budgets.get(eid, 0.0) + new, 2)
            out["source"] = "daily budgets switched on (raw.meta_campaigns, raw.meta_adsets)"
        elif new is not None:
            avg = recent_account_spend(con)
            if avg is not None:
                out["account_daily_spend_after"] = round(avg + new - (cur or 0.0), 2)
                out["source"] = "last 7 days' account spend (meta_daily_insights)"
    finally:
        if own:
            con.close()
    return out
