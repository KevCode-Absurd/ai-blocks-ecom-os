"""Console routes for the Oracle forecast engine (docs/prds/19-PRD-ORACLE.md).

Routes:
  GET  /api/desk/oracle/live?level=campaign&from=&to=            live forecasts with ranges
  GET  /api/desk/oracle/ads?campaign_id=&from=&to=               keep, watch or cut per ad
  GET  /api/desk/oracle/options?campaign_id=                     tick boxes: placements, ages, genders
  POST /api/desk/oracle/scenario   {campaign_id, budget_mult, from, to, exclude: {placement: [], age: [], gender: []}}
  GET  /api/desk/oracle/accuracy                                  backtest report + live ledger scores
  POST /api/desk/oracle/retrain    (owner) re-run the backtest and hill climb now
  GET  /api/desk/oracle/early-signals?segment=all&target=roas&window=3&horizon=28&campaign_ids=&fresh=
                                                                  which first-days numbers predict a winning ad (PRD 22)

Everything reads the brand's warehouse (read-only) and writes only outputs/oracle/. Nothing calls Meta.
"""

from __future__ import annotations

from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post

HIDDEN = {"hidden": True, "why": "The Oracle shows spend, revenue and profit, so it is hidden for your role."}


def _mults(q: dict) -> dict[str, float]:
    out: dict[str, float] = {}
    raw = str(q.get("mults") or "")
    for part in raw.split(","):
        if ":" in part:
            k, v = part.split(":", 1)
            try:
                out[k.strip()] = max(0.0, min(5.0, float(v)))
            except ValueError:
                continue
    return out


@route_get("desk/oracle/live")
def get_live(root: Path, q: dict, ctx: dict) -> dict:
    if (ctx or {}).get("nomoney"):
        return HIDDEN
    from core.oracle import live
    level = str(q.get("level") or "campaign")
    if level not in ("campaign", "adset", "ad"):
        raise ValueError("level must be campaign, adset or ad")
    return live.forecast_level(root, level, q.get("from") or None, q.get("to") or None, _mults(q),
                               campaign_id=q.get("campaign_id") or None)


get_live.nocache = True


@route_get("desk/oracle/ads")
def get_ads(root: Path, q: dict, ctx: dict) -> dict:
    if (ctx or {}).get("nomoney"):
        return HIDDEN
    from core.oracle import live
    cid = str(q.get("campaign_id") or "")
    if not cid:
        raise ValueError("campaign_id is required")
    return live.ads(root, cid, q.get("from") or None, q.get("to") or None)


get_ads.nocache = True


@route_get("desk/oracle/options")
def get_options(root: Path, q: dict, ctx: dict) -> dict:
    if (ctx or {}).get("nomoney"):
        return HIDDEN
    from core.oracle import live
    cid = str(q.get("campaign_id") or "")
    if not cid:
        raise ValueError("campaign_id is required")
    return live.options(root, cid)


get_options.nocache = True


@route_post("desk/oracle/scenario", role="viewer")
def post_scenario(root: Path, body: dict, ctx: dict) -> dict:
    if (ctx or {}).get("nomoney"):
        return HIDDEN
    from core.oracle import live
    b = body or {}
    cid = str(b.get("campaign_id") or "")
    if not cid:
        raise ValueError("campaign_id is required")
    try:
        mult = max(0.0, min(5.0, float(b.get("budget_mult", 1.0))))
    except (TypeError, ValueError) as e:
        raise ValueError("budget_mult must be a number") from e
    ex = b.get("exclude") or {}
    exclude = {k: [str(x) for x in (ex.get(k) or [])] for k in ("placement", "age", "gender")}
    return live.scenario(root, cid, mult, b.get("from") or None, b.get("to") or None, exclude)


@route_get("desk/oracle/accuracy")
def get_accuracy(root: Path, q: dict, ctx: dict) -> dict:
    if (ctx or {}).get("nomoney"):
        return HIDDEN
    from core.oracle import live, store
    rep = store.load_report(root)
    try:
        led = live.live_accuracy(root)
    except RuntimeError as e:   # the daily job is writing the ledger right now
        led = {"n": 0, "note": str(e)}
    return {"report": rep, "live": led, "trained": rep is not None}


get_accuracy.nocache = True


@route_post("desk/oracle/retrain", role="owner", write=True)
def post_retrain(root: Path, body: dict, ctx: dict) -> dict:
    from core.oracle.train import train
    try:
        rep = train(root, quick=bool((body or {}).get("quick")))
    except RuntimeError as e:   # the warehouse is busy (a sync is writing it)
        return {"ok": False, "error": str(e)}
    return {"ok": bool(rep.get("ok")), "version": rep.get("version"), "promoted": rep.get("promoted"),
            "reason": rep.get("promotion_reason"), "seconds": rep.get("seconds")}


@route_get("desk/oracle/early-signals")
def get_early_signals(root: Path, q: dict, ctx: dict) -> dict:
    """Which first-days numbers go with an ad's later ROAS, profit or revenue (docs/prds/22-PRD-EARLY-SIGNALS.md).
    Read only; cached in outputs/oracle/early_signals/ until the warehouse changes; ?fresh=1 recomputes."""
    if (ctx or {}).get("nomoney"):
        return HIDDEN
    import duckdb

    from core.oracle import early_signals as E

    def num(name: str, default: int) -> int:
        try:
            return int(str(q.get(name) or default))
        except ValueError as e:
            raise ValueError(f"{name} must be a whole number") from e

    cids = [c.strip() for c in str(q.get("campaign_ids") or "").split(",") if c.strip()]
    fresh = str(q.get("fresh") or "").lower() in ("1", "true", "yes")
    try:
        return E.early_signals(root, segment=str(q.get("segment") or "all"), target=str(q.get("target") or "roas"),
                               window=num("window", 3), horizon=num("horizon", 28), campaign_ids=cids, fresh=fresh,
                               level=str(q.get("level") or "ad"))
    except FileNotFoundError as e:
        return {"ok": False, "error": str(e)}
    except (RuntimeError, duckdb.Error) as e:   # the warehouse is busy (a sync is writing it)
        return {"ok": False, "error": f"The warehouse could not be read right now ({e}). Try again in a minute."}
