"""The autonomy dial: per action type, ask every time, act within limits then report, or never.

Two layers, both owner-set:
- control mode (whole brand): view_only (level 1: nothing is written), drafts_paused (level 1.5: new things are
  created paused, nothing live changes), approve (level 2: live changes, each one approved).
- per action type, inside "approve": ask (default for every new brand), auto (act within limits, then report), never.

The dial is only trusted from the decision ledger. Editing tuning.yaml by hand changes nothing: `set_mode` writes a
`note` event with kind `autonomy_set` (who, when, why, the limits) and `current()` reads the latest one per action.
A write the standing approval covers is logged as `approved` by the actor `autonomy` (kind `auto_approved`). Hard rules and the
daily spend cap apply in every mode (validators.py runs before any route).
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from core.memory.episodic_ledger import append_event

ACTIONS = {
    "pause": "Pause a campaign, ad set or ad",
    "restart": "Switch a paused campaign, ad set or ad back on",
    "budget": "Change a daily budget",
    "duplicate_draft": "Copy a campaign, ad set or ad as a paused draft",
    "bid_strategy": "Switch the bid strategy or move a cost cap or bid cap",
    "launch": "Publish a new campaign, ad set or ad",
    "placements": "Exclude or include placements",
    "enhancements": "Switch Meta's automatic creative extras on or off",
    "locations": "Exclude or bid down on a region or postcode area (from shipping data)",
    "catalog_visibility": "Hide sold-out products in the catalogue, and show them again when back in stock",
}
MODES = ("ask", "auto", "never")
CONTROL_MODES = {"view_only": 1, "drafts_paused": 1, "approve": 2}

# What "act within limits" means for each action. The owner can tighten these; widening past them needs a code change.
DEFAULT_LIMITS = {
    "pause": {"only_rule": "baseline_pause_rules", "max_per_day": 3},
    "restart": {"only_if_agent_paused_within_days": 7, "max_per_day": 2},
    "budget": {"max_step_pct": 20, "max_per_day": 5},
    "duplicate_draft": {"max_per_day": 5},
    "bid_strategy": {"max_cap_step_pct": 10, "max_per_day": 2},
    "launch": {"max_per_day": 0},          # never auto: a launch always asks
    "placements": {"max_per_day": 0},
    "locations": {"max_per_day": 0},        # never auto: the owner says yes to every location change
    "enhancements": {"only_turn_off": True, "max_per_day": 10},
    "catalog_visibility": {"max_per_day": 2},   # the nightly run: one hide and one show-again ticket
}
HARD_CEILING = {"budget": {"max_step_pct": 20}, "bid_strategy": {"max_cap_step_pct": 20}}

TICKET_ACTION = {
    "pause": "pause", "kill": "pause", "restart": "restart", "unpause": "restart",
    "scale": "budget", "reduce": "budget", "reallocate_in": "budget", "reallocate_out": "budget",
    "duplicate": "duplicate_draft", "duplicate_draft": "duplicate_draft", "launch_test": "duplicate_draft",
    "bid_strategy": "bid_strategy", "cost_cap": "bid_strategy", "bid_cap": "bid_strategy",
    "launch": "launch", "relaunch": "launch", "refresh_creative": "launch",
    "exclude_placements": "placements", "enhancements_off": "enhancements",
    "exclude_locations": "locations",
    "catalog_hide": "catalog_visibility", "catalog_show": "catalog_visibility",
}


def action_type(ticket: dict) -> str | None:
    return TICKET_ACTION.get(str(ticket.get("action", "")).lower())


def set_mode(con, action: str, mode: str, *, by: str, why: str = "", limits: dict | None = None) -> dict:
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}; one of {sorted(ACTIONS)}")
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    if mode == "auto" and DEFAULT_LIMITS[action].get("max_per_day") == 0:
        raise ValueError(f"'{action}' always asks: it cannot be set to act on its own")
    lim = {**DEFAULT_LIMITS[action], **(limits or {})}
    for k, ceiling in HARD_CEILING.get(action, {}).items():
        if lim.get(k, 0) > ceiling:
            raise ValueError(f"{action}.{k} cannot go above {ceiling} (rules.md R4)")
    payload = {"kind": "autonomy_set", "action": action, "mode": mode, "limits": lim, "why": why}
    append_event(con, ticket_id="AUTONOMY", event_type="note", actor=by, payload=payload)
    return payload


def set_control_mode(con, mode: str, *, by: str, why: str = "") -> dict:
    if mode not in CONTROL_MODES:
        raise ValueError(f"control mode must be one of {list(CONTROL_MODES)}")
    payload = {"kind": "control_mode_set", "control_mode": mode, "why": why}
    append_event(con, ticket_id="AUTONOMY", event_type="note", actor=by, payload=payload,
                 autonomy_level=CONTROL_MODES[mode])
    return payload


def current(con) -> dict:
    """{'control_mode': ..., 'actions': {action: {'mode', 'limits', 'by', 'at'}}}. New brands: view_only, all ask."""
    out = {"control_mode": "view_only", "actions": {a: {"mode": "ask", "limits": DEFAULT_LIMITS[a], "by": None, "at": None}
                                                      for a in ACTIONS}}
    rows = con.execute("SELECT event_type, actor, CAST(payload AS VARCHAR), created_at FROM decision_ledger "
                       "WHERE ticket_id = 'AUTONOMY' AND event_type = 'note' ORDER BY seq").fetchall()
    for _, actor, p, at in rows:
        p = json.loads(p)
        if p.get("kind") == "control_mode_set":
            out["control_mode"] = p["control_mode"]
        elif p.get("kind") == "autonomy_set":
            out["actions"][p["action"]] = {"mode": p["mode"], "limits": p["limits"], "by": actor, "at": str(at)[:16]}
    return out


@dataclass
class Route:
    decision: str      # write_now | ask_owner | draft_only | blocked | view_only
    reason: str
    action: str | None = None


def _auto_count_today(con, action: str, today: str) -> int:
    return con.execute("SELECT count(*) FROM decision_ledger WHERE event_type = 'approved' AND actor = 'autonomy' "
                       "AND CAST(created_at AS DATE) = CAST(? AS DATE) "
                       "AND json_extract_string(payload, '$.action') = ?", [today, action]).fetchone()[0]


def _agent_paused_recently(con, entity_id: str, days: int) -> bool:
    return con.execute("SELECT count(*) FROM decision_ledger WHERE event_type = 'executed' "
                       "AND json_extract_string(payload, '$.op') = 'pause' "
                       "AND json_extract_string(payload, '$.entity_id') = ? "
                       "AND created_at >= now() - to_days(CAST(? AS INTEGER))", [str(entity_id), days]).fetchone()[0] > 0


def within_limits(con, ticket: dict, action: str, lim: dict, today: str) -> tuple[bool, str]:
    if _auto_count_today(con, action, today) >= lim.get("max_per_day", 0):
        return False, f"already {lim.get('max_per_day', 0)} automatic '{action}' changes today"
    if action == "pause" and lim.get("only_rule") and ticket.get("rule") != lim["only_rule"]:
        return False, f"automatic pauses only come from the {lim['only_rule']} rule"
    if action == "restart" and not _agent_paused_recently(con, ticket.get("entity_id"), lim["only_if_agent_paused_within_days"]):
        return False, f"automatic restarts only undo the agent's own pause from the last {lim['only_if_agent_paused_within_days']} days"
    if action == "budget":
        cur, new = ticket.get("current_daily_budget"), ticket.get("proposed_daily_budget")
        if not cur or new is None:
            return False, "budget before or after is unknown"
        step = 100 * (new - cur) / cur
        if abs(step) > lim["max_step_pct"] + 1e-9:
            return False, f"step {step:+.0f}% is over the {lim['max_step_pct']}% automatic limit"
    if action == "bid_strategy":
        step = ticket.get("cap_step_pct")
        if step is None or abs(step) > lim["max_cap_step_pct"] + 1e-9 or ticket.get("switches_strategy"):
            return False, "only cap moves within the limit are automatic; switching strategy asks"
    if action == "enhancements" and lim.get("only_turn_off") and ticket.get("turns_on"):
        return False, "switching an extra on always asks"
    return True, "within the owner's limits"


def route(con, ticket: dict, today: str) -> Route:
    """What happens to a ticket that already passed its validators."""
    st = current(con)
    action = action_type(ticket)
    if action is None:
        return Route("ask_owner", "not an account change the dial knows; the owner decides", None)
    if st["control_mode"] == "view_only":
        return Route("view_only", "control mode is view only: the owner makes the change in Ads Manager", action)
    dial = st["actions"][action]
    if dial["mode"] == "never":
        return Route("blocked", f"the owner set '{action}' to never", action)
    if st["control_mode"] == "drafts_paused":
        if action in ("duplicate_draft", "launch"):
            return Route("draft_only", "drafts-paused mode: created paused, the owner switches it on", action)
        return Route("view_only", "drafts-paused mode: live changes are the owner's", action)
    if dial["mode"] == "auto":
        ok, why = within_limits(con, ticket, action, dial["limits"], today)
        if ok:
            return Route("write_now", f"standing approval by {dial['by']} on {dial['at']}: {why}", action)
        return Route("ask_owner", f"outside the automatic limits ({why})", action)
    return Route("ask_owner", "set to ask every time", action)
