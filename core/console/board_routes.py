"""Agent Board routes (PRD 21, section 1). The board itself: core/orchestrator/board.py; the orchestrator:
core/orchestrator/board_exec.py.

    GET  desk/board                       the cards, counts, level, agents and modules. Reads only: no pull, no
                                          orchestrator run (the worker ticks every few minutes; Refresh ticks now)
    POST desk/board/move     {card_id, to, note?, edit?}   a drag or a button; fires the orchestrator. A rejection needs
                                          a note. edit: {"proposed_daily_budget": n} before approving a budget change
    POST desk/board/comment  {card_id, text}
    POST desk/board/level    {level: manual | assist | auto}   then one orchestrator pass at the new level
    POST desk/board/tick     {}            the orchestrator's pass now (mirror the ledger, finish, level approvals)
    POST desk/board/propose  {}            ask every agent for fresh ideas, then the pass
"""

from __future__ import annotations

from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.orchestrator import board


def _by(ctx: dict) -> str:
    return str((ctx or {}).get("by") or "owner")


def _money(ctx: dict) -> bool:
    return not (ctx or {}).get("nomoney")


def _card_out(card: dict, ctx: dict) -> dict:
    if _money(ctx):
        return card
    return {**card, "money_at_stake": None,
            "payload": {k: v for k, v in (card.get("payload") or {}).items() if k not in board.MONEY_KEYS}}


@route_get("desk/board")
def board_get(root: Path, q: dict, ctx: dict) -> dict:
    return board.view(root, money=_money(ctx))


@route_post("desk/board/move", role="editor", write=True)
def board_move(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    cid, to = str(body.get("card_id") or "").strip(), str(body.get("to") or "").strip()
    if not cid or not to:
        raise ValueError("card_id and to are required")
    edit = body.get("edit") if isinstance(body.get("edit"), dict) and body.get("edit") else None
    if edit:
        bad = set(edit) - {"proposed_daily_budget"}
        if bad:
            raise ValueError(f"only the daily budget can be edited before approving (not {sorted(bad)})")
        try:
            v = float(edit["proposed_daily_budget"])
        except (TypeError, ValueError):
            raise ValueError("the edited budget must be a number") from None
        if v <= 0:
            raise ValueError("the edited budget must be above zero")
        edit = {"proposed_daily_budget": round(v, 2)}
    note = str(body.get("note") or body.get("why") or "")
    card = board.move_card(root, cid, to, by=_by(ctx), note=note, edit=edit)
    return {"ok": True, "card": _card_out(card, ctx), "level": board.get_level(root)}


@route_post("desk/board/comment", role="editor", write=True)
def board_comment(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    card = board.comment(root, str(body.get("card_id") or ""), by=_by(ctx), text=str(body.get("text") or ""))
    return {"ok": True, "card": _card_out(card, ctx)}


@route_post("desk/board/level", role="owner", write=True)
def board_level(root: Path, body: dict, ctx: dict) -> dict:
    r = board.set_level(root, str((body or {}).get("level") or ""), _by(ctx))
    r["tick"] = board.tick(root, by=_by(ctx))
    return r


@route_post("desk/board/tick", role="editor", write=True)
def board_tick(root: Path, body: dict, ctx: dict) -> dict:
    return {"ok": True, "tick": board.tick(root, by=_by(ctx))}


@route_post("desk/board/propose", role="editor", write=True)
def board_propose(root: Path, body: dict, ctx: dict) -> dict:
    return {"ok": True, **board.propose(root, by=_by(ctx))}
