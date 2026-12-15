"""The buyer's goal on the desk (PRD-buyer-desk.md section 3): the first priority, the order of the rest, and the floors
that must hold while chasing it. Every ranking, lever and recommendation on the desk reads this.

    get(root)            {"first", "order": [4 ids], "floors": {min_roas, max_daily_loss, max_budget_step_pct},
                          "mode_line", "labels", "defaults", "source", "set_by", "set_at"}
    save(root, body, by) the same, after saving {first?, order?, floors?}

    GET  /api/desk/goal
    POST /api/desk/goal {first?, order?, floors?: {min_roas?, max_daily_loss?, max_budget_step_pct?}}   (owner)

Where it comes from. The brand's business goal already lives in <root>/goal.yaml (core/sim/goals.py: a priority list
of revenue, gross_profit, roas, orders, tested on the past and adopted from the Goals screen; adopting one also
rewrites the pause knobs). The desk does not rewrite that file. It reads it for the starting order, and stores only
what is new, the buyer's priority order and floors, in <root>/outputs/console/goal_prefs.json. Once saved, that file
wins on the desk; the Goals screen still owns the tested goal and the knobs it writes.

Floors default to the brand's own rules:
  min_roas             break-even ROAS x the pause rule's share of break-even (the bar the pause rule uses), or
                       goal.yaml's "min_roas_x_breakeven" x break-even when the owner set one
  max_daily_loss       none (no rule sets one today); the buyer may set one in rupees
  max_budget_step_pct  the scale step (tuning decisions.scale_step_pct), never above the brand's guard rail
                       (brand_brain guardrails.max_scale_pct_48h) or the hard 20% ceiling (rules.md R4)
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import currency as _cur

IDS = ("gp_after_ads", "revenue", "roas", "new_customers")
LABELS = {"gp_after_ads": "Gross profit after ads", "revenue": "Revenue", "roas": "ROAS", "new_customers": "New customers"}
MODES = {"gp_after_ads": "Protect profit", "revenue": "Scale fast", "roas": "Hold efficiency", "new_customers": "Grow customers"}
FIRST_WORDS = {"gp_after_ads": "gross profit after ads first", "revenue": "revenue first", "roas": "ROAS first",
               "new_customers": "new customers first"}
# goal.yaml metric (core/sim/goals.py) -> desk id
FROM_GOALS = {"gross_profit": "gp_after_ads", "revenue": "revenue", "roas": "roas", "orders": "new_customers"}
HARD_STEP_CEILING = 20.0   # rules.md R4 [hard]; also core/act/autonomy.HARD_CEILING
FLOOR_KEYS = ("min_roas", "max_daily_loss", "max_budget_step_pct")


def path(root: Path) -> Path:
    return Path(root) / "outputs" / "console" / "goal_prefs.json"


def _read(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, ValueError):
        return {}


def _goal_yaml(root: Path) -> dict:
    p = Path(root) / "goal.yaml"
    if not p.exists():
        return {}
    try:
        import yaml
        d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    return d.get("goal") or d


def _complete(order) -> list[str]:
    out = []
    for x in order or []:
        if x in IDS and x not in out:
            out.append(x)
    return out + [x for x in IDS if x not in out]


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


_defaults_cache: dict = {}


def defaults(root: Path) -> dict:
    """The floors from the brand's own rules (see the module docstring). Cached until one of their files changes."""
    root = Path(root)
    key = (str(root), *(_mtime(root / f) for f in ("warehouse.duckdb", "tuning.yaml", "tuning.expert.yaml", "goal.yaml",
                                                   "brand_brain.json")))
    if _defaults_cache.get(str(root), (None,))[0] == key:
        return dict(_defaults_cache[str(root)][1])
    d = _defaults(root)
    _defaults_cache[str(root)] = (key, d)
    return dict(d)


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _defaults(root: Path) -> dict:
    from core.console import manager
    be = None
    try:
        be = manager._breakeven(root)
    except Exception:
        be = None
    share, step = 1.0, HARD_STEP_CEILING
    try:
        from core.console.api import tuning
        t = tuning(root)
        share = float(t.get("decisions.pause_share_of_breakeven", 1.0) or 1.0)
        step = float(t.get("decisions.scale_step_pct", HARD_STEP_CEILING) or HARD_STEP_CEILING)
    except Exception:
        pass
    bb = Path(root) / "brand_brain.json"
    try:
        g = (json.loads(bb.read_text(encoding="utf-8")).get("guardrails") or {}) if bb.exists() else {}
        cap = _num(g.get("max_scale_pct_48h"))
        if cap:
            step = min(step, cap)
    except (OSError, ValueError):
        pass
    mult = _num((_goal_yaml(root).get("floors") or {}).get("min_roas_x_breakeven"))
    min_roas = round(be * (mult if mult else share), 2) if be else None
    return {"min_roas": min_roas, "max_daily_loss": None, "max_budget_step_pct": min(step, HARD_STEP_CEILING)}


def _inr(v: float) -> str:
    v = float(v)
    if not _cur.is_inr():   # another currency: its own symbol and units; INR below exactly as always
        return _cur.money(v)
    if v >= 100000:
        return f"₹{v / 100000:.1f}L".replace(".0L", "L")
    if v >= 1000:
        return f"₹{v / 1000:.1f}k".replace(".0k", "k")
    return f"₹{v:,.0f}"


def mode_line(first: str, floors: dict) -> str:
    parts = [f"{MODES[first]}: {FIRST_WORDS[first]}"]
    if floors.get("min_roas") is not None:
        parts.append(f"ROAS at least {floors['min_roas']:g}")
    if floors.get("max_daily_loss") is not None:
        parts.append(f"loss at most {_inr(floors['max_daily_loss'])} a day")
    return ", ".join(parts)


def get(root: Path) -> dict:
    root = Path(root)
    saved = _read(path(root))
    if saved.get("order"):
        order, source = _complete(saved["order"]), "desk"
    else:
        pr = _goal_yaml(root).get("priority")
        mapped = [FROM_GOALS[m] for m in (pr or []) if m in FROM_GOALS]
        order, source = _complete(mapped), ("goal.yaml" if mapped else "default")
    d = defaults(root)
    floors = dict(d)
    for k, v in (saved.get("floors") or {}).items():
        if k in FLOOR_KEYS:
            floors[k] = v
    first = order[0]
    return {"first": first, "order": order, "floors": floors, "mode_line": mode_line(first, floors),
            "labels": LABELS, "defaults": d, "source": source, "set_by": saved.get("by"), "set_at": saved.get("at")}


def _check_floors(f: dict) -> dict:
    out = {}
    for k, v in (f or {}).items():
        if k not in FLOOR_KEYS:
            raise ValueError(f"unknown floor {k}: use {', '.join(FLOOR_KEYS)}")
        if v is None or v == "":
            out[k] = None            # back to "no floor" (min_roas, max_daily_loss) or the default (step)
            continue
        n = _num(v)
        if n is None:
            raise ValueError(f"{k} must be a number")
        if k == "min_roas" and not 0 < n <= 50:
            raise ValueError("min_roas must be between 0 and 50")
        if k == "max_daily_loss" and n < 0:
            raise ValueError("max_daily_loss must be 0 or more")
        if k == "max_budget_step_pct" and not 1 <= n <= HARD_STEP_CEILING:
            raise ValueError(f"max_budget_step_pct must be between 1 and {HARD_STEP_CEILING:g} (the hard ceiling)")
        out[k] = round(n, 2)
    return out


def save(root: Path, body: dict, by: str = "owner") -> dict:
    root = Path(root)
    body = body or {}
    cur = get(root)
    order = cur["order"]
    if body.get("order") is not None:
        o = list(body["order"])
        if sorted(o) != sorted(IDS):
            raise ValueError("order must list each of " + ", ".join(IDS) + " once")
        order = o
    if body.get("first") is not None:
        f = body["first"]
        if f not in IDS:
            raise ValueError("first must be one of " + ", ".join(IDS))
        order = [f] + [x for x in order if x != f]
    saved = _read(path(root))
    floors = dict(saved.get("floors") or {})
    new = _check_floors(body.get("floors") or {})
    for k, v in new.items():
        if v is None and k == "max_budget_step_pct":
            floors.pop(k, None)
        else:
            floors[k] = v
    p = path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"order": order, "floors": floors, "by": by,
                             "at": datetime.now().isoformat(timespec="seconds")}, indent=1), encoding="utf-8")
    try:
        from core.console import insights
        insights.clear_cache()
    except Exception:
        pass
    return get(root)


# ------------------------------------------------------------------ routes

@route_get("desk/goal")
def _route_get(root, q, ctx):
    return get(root)


@route_post("desk/goal", role="owner", write=True)
def _route_save(root, body, ctx):
    return save(root, body, (ctx or {}).get("by") or "owner")
