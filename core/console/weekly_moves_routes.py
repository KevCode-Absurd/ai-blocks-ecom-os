"""This week's moves (PRD 24, core/engine/weekly_moves.py).

    GET  /api/desk/moves/state?days=7              days: the look-back for budget moves (1 to 365)
    POST /api/desk/moves/budget/propose {days}     posts the budget moves to the Board (a yes there makes the change)
    POST /api/desk/moves/briefs/write              five briefs from the winning elements (AI writes, Brand Brain checks)
    POST /api/desk/moves/briefs/send   {week, index}   one brief to the Board as a creative brief card
    POST /api/desk/moves/fatigue/brief {ad_id}     a replacement brief for a tiring ad
    POST /api/desk/moves/holdout/save              writes the holdout plan to the lift tests

Nothing here changes Meta: budget changes happen only after a yes on the Board, through the guarded controls.
"""

from __future__ import annotations

from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import weekly_moves


@route_get("desk/moves/state")
def get_state(root: Path, q: dict, ctx: dict) -> dict:
    return weekly_moves.state(root, days=weekly_moves.window_days((q or {}).get("days"), 7))


get_state.nocache = True


@route_post("desk/moves/budget/propose", role="editor", write=True)
def post_budget(root: Path, body: dict, ctx: dict) -> dict:
    days = weekly_moves.window_days((body or {}).get("days"), 7)
    moves = weekly_moves.budget_moves(root, days=days).get("moves") or []
    if not moves:
        raise ValueError(f"No budget move from the last {days} days: no live campaign is clearly winning or losing on profit.")
    return weekly_moves.post_budget_cards(root, moves)


@route_post("desk/moves/briefs/write", role="editor", write=True)
def post_briefs(root: Path, body: dict, ctx: dict) -> dict:
    return weekly_moves.write_briefs(root)


@route_post("desk/moves/briefs/send", role="editor", write=True)
def post_brief_send(root: Path, body: dict, ctx: dict) -> dict:
    return weekly_moves.send_brief(root, str(body.get("week") or ""), int(body.get("index") or 0))


@route_post("desk/moves/fatigue/brief", role="editor", write=True)
def post_fatigue_brief(root: Path, body: dict, ctx: dict) -> dict:
    aid = str(body.get("ad_id") or "")
    ad = next((a for a in weekly_moves.fatigue_dates(root).get("ads") or [] if a["ad_id"] == aid), None)
    if not ad:
        raise ValueError("That ad is not in the refresh list any more.")
    return weekly_moves.brief_replacement(root, ad)


@route_post("desk/moves/holdout/save", role="editor", write=True)
def post_holdout(root: Path, body: dict, ctx: dict) -> dict:
    return {"ok": True, "test": weekly_moves.save_holdout(root, weekly_moves.holdout_plan(root), by=str(ctx.get("by") or "owner"))}
