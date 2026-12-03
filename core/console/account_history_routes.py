"""Console routes for the Account history report (core/engine/account_history.py).

Routes:
  GET  /api/desk/history          the last build: headline numbers, day-one points, findings, file status
  POST /api/desk/history/build    rebuild the report now (owner), body {"ai": false}
  GET  /api/desk/history/pdf      the PDF, as a download
  GET  /api/desk/history/html     the print-ready page, shown inline (the screen's preview and "Open page")

Everything here reads the brand's own files and warehouse. Nothing calls Meta or Google.
"""

from __future__ import annotations

from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import account_history

HIDDEN = {"hidden": True, "why": "The account history report shows spend and profit, so it is hidden for your role."}


@route_get("desk/history")
def get_history(root: Path, q: dict, ctx: dict) -> dict:
    if (ctx or {}).get("nomoney"):
        return HIDDEN
    return account_history.status(root)


get_history.nocache = True


@route_post("desk/history/build", role="owner", write=True)
def post_history_build(root: Path, body: dict, ctx: dict) -> dict:
    ai = bool((body or {}).get("ai"))
    try:
        res = account_history.build(root, ai=ai)
    except RuntimeError as e:   # the warehouse is busy (a sync is writing it)
        return {"ok": False, "error": str(e)}
    return {**res, "status": account_history.status(root)}


@route_get("desk/history/pdf")
def get_history_pdf(root: Path, q: dict, ctx: dict):
    if (ctx or {}).get("nomoney"):
        raise ValueError(HIDDEN["why"])
    return account_history.pdf_bytes(root)


get_history_pdf.nocache = True


@route_get("desk/history/html")
def get_history_html(root: Path, q: dict, ctx: dict):
    if (ctx or {}).get("nomoney"):
        raise ValueError(HIDDEN["why"])
    return account_history.html_bytes(root)


get_history_html.nocache = True
