"""Console desk routes for the Overall Brand executive hub (T7.2).

Routes:
  GET  /api/desk/brand/overview?from=&to=[&pulse=later]
  GET  /api/desk/brand/overview/pulse     Brand Brain, coherence and desk readiness (the part pulse=later leaves out)
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from core.console import access
from core.console.desk_routes import get as route_get
from core.engine import brand_overview


def _opt_date(val: Any, name: str) -> str | None:
    s = str(val or "").strip()
    if not s:
        return None
    try:
        date.fromisoformat(s)
    except ValueError:
        raise ValueError(f"{name} must be yyyy-mm-dd") from None
    return s


def _scrub_for_viewer(data: dict[str, Any]) -> dict[str, Any]:
    out = dict(data)
    out["founder"] = {
        "enabled": False,
        "why": "The owner keeps costs and profit private, so the founder view is hidden for you.",
    }
    channels = []
    for ch in out.get("channels") or []:
        if isinstance(ch, dict):
            c = dict(ch)
            if c.get("id") == "meta" and "poas" in str(c.get("note") or "").lower():
                c["note"] = "Meta account insights"
            channels.append(c)
        else:
            channels.append(ch)
    out["channels"] = channels
    return access.scrub(out)


@route_get("desk/brand/overview")
def get_brand_overview(root: Path, q: dict, ctx: dict) -> dict:
    q = q or {}
    ctx = ctx or {}
    frm = _opt_date(q.get("from"), "from")
    to = _opt_date(q.get("to"), "to")
    later = str(q.get("pulse") or "").strip().lower() == "later"   # the screen asks for the pulse on its own after
    data = brand_overview.get_brand_overview(root, frm=frm, to=to, pulse=not later)
    if ctx.get("nomoney"):
        return _scrub_for_viewer(data)
    return data


# Short cache (12 s, serve.py SHORT): its coherence pulse reads desk files outside the cache's data version, so it is
# never kept long; a quick return to the first screen or a hover prefetch still answers from memory. Writes clear it.
get_brand_overview.short = True


@route_get("desk/brand/overview/pulse")
def get_brand_overview_pulse(root: Path, q: dict, ctx: dict) -> dict:
    """The Overall Brand pulse on its own: the screen draws its numbers from ?pulse=later, then fills this in."""
    data = brand_overview.get_os_pulse(root)
    return access.scrub(data) if (ctx or {}).get("nomoney") else data


get_brand_overview_pulse.short = True   # reads desk files outside the cache's data version (see above)
