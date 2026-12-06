"""Live Campaigns, Ad Sets & Ads Trajectory Forecaster (PRD 14).

Implements Path 1 of the Dual-Space Simulator built on top of `core.sim.vector_store`:
- Live entity discovery & bottom-up Ad -> Ad Set -> Campaign hierarchy (`get_live_overview`).
- Own-performance-overweighted + dual-space lookalike trajectory forecasting (`forecast_entity`)
  with diminishing-returns budget elasticity, fatigue acceleration, confidence bands (`p20`–`p80`),
  constituent ad attribution, and budget sensitivity sweeps.

Pure deterministic NumPy/Python; works cleanly offline (`ECOMOS_AI_OFF=1`) and reads through the
frozen vector store without mutating `warehouse.duckdb`.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from core.sim.vector_store import (
    build_vector_store,
    query_neighbors,
    run_backtest_30d,
)

BUDGET_SWEEP_MULTS = (0.5, 0.75, 1.0, 1.5, 2.0)

VERDICT_LABELS = {
    "holds_up": "Holds up",
    "gradual_taper": "Gradual taper",
    "fast_taper": "Fast taper",
    "below_breakeven": "Below break-even",
}


# ---------------------------------------------------------------- helpers

def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _classify_verdict(
    current_roas: float,
    projected_roas: float,
    end_roas: float,
    be: float,
) -> str:
    """Classify trajectory health into canonical PRD 14 verdicts."""
    if current_roas < be:
        return "below_breakeven"
    decline = (current_roas - projected_roas) / max(current_roas, 1e-6)
    if decline > 0.25 or projected_roas < be or end_roas < be:
        return "fast_taper"
    if decline > 0.10:
        return "gradual_taper"
    return "holds_up"


def _ad_current_daily_spend(ad: dict[str, Any]) -> float:
    s = _safe_float(ad.get("recent_daily_spend"), 0.0)
    if s > 0:
        return s
    spend = _safe_float(ad.get("spend"), 0.0)
    days = max(int(ad.get("active_days") or 1), 1)
    return spend / days if spend > 0 else 0.0


def _ad_trailing_roas(ad: dict[str, Any]) -> float:
    rec = _safe_float(ad.get("recent_roas"), 0.0)
    if rec > 0:
        return rec
    return _safe_float(ad.get("roas"), 0.0)


def _format_ad_history(store: dict[str, Any], ad_id: str, be: float, limit: int = 21) -> list[dict[str, Any]]:
    raw = (store.get("ad_trajectories") or {}).get(str(ad_id)) or []
    out: list[dict[str, Any]] = []
    for pt in raw[-limit:]:
        sp = _safe_float(pt.get("spend"), 0.0)
        rv = _safe_float(pt.get("revenue"), 0.0)
        ro = _safe_float(pt.get("roas"), (rv / sp) if sp > 0 else 0.0)
        gp = (rv / be - sp) if be > 0 else 0.0
        out.append({
            "date": str(pt.get("date") or "")[:10],
            "age": int(pt.get("age") or 0),
            "spend": round(sp, 2),
            "revenue": round(rv, 2),
            "roas": round(ro, 3),
            "gp": round(gp, 2),
            "freq": round(_safe_float(pt.get("freq"), 0.0), 3),
            "promo": bool(pt.get("promo")),
        })
    return out


def _aggregate_composite_history(
    store: dict[str, Any],
    child_ads: list[dict[str, Any]],
    be: float,
    limit: int = 21,
) -> list[dict[str, Any]]:
    by_date: dict[str, list[float]] = {}
    trajs = store.get("ad_trajectories") or {}
    for ad in child_ads:
        aid = str(ad["entity_id"])
        for pt in trajs.get(aid) or []:
            d = str(pt.get("date") or "")[:10]
            if not d:
                continue
            sp = _safe_float(pt.get("spend"), 0.0)
            rv = _safe_float(pt.get("revenue"), 0.0)
            acc = by_date.get(d)
            if acc is None:
                by_date[d] = [sp, rv]
            else:
                acc[0] += sp
                acc[1] += rv
    dates_sorted = sorted(by_date.keys())[-limit:]
    out: list[dict[str, Any]] = []
    for d in dates_sorted:
        sp, rv = by_date[d]
        ro = (rv / sp) if sp > 0 else 0.0
        gp = (rv / be - sp) if be > 0 else 0.0
        out.append({
            "date": d,
            "spend": round(sp, 2),
            "revenue": round(rv, 2),
            "roas": round(ro, 3),
            "gp": round(gp, 2),
        })
    return out


def _enrich_neighbors(store: dict[str, Any], neighbors: list[dict[str, Any]], limit: int = 6) -> list[dict[str, Any]]:
    trajs = store.get("ad_trajectories") or {}
    out: list[dict[str, Any]] = []
    for n in neighbors[:limit]:
        aid = str(n.get("entity_id") or "")
        curve = [
            {
                "age": int(pt.get("age") or idx + 1),
                "roas": round(_safe_float(pt.get("roas"), 0.0), 3),
                "spend": round(_safe_float(pt.get("spend"), 0.0), 2),
            }
            for idx, pt in enumerate((trajs.get(aid) or [])[:30])
        ]
        item = dict(n)
        item["realized_curve"] = curve
        out.append(item)
    return out


# ---------------------------------------------------------------- ad forecaster

def _prepare_ad_params(store: dict[str, Any], ad: dict[str, Any]) -> dict[str, Any]:
    """Compute own-vs-cohort shrinkage parameters and neighbors once per ad."""
    meta = store["meta"]
    be = max(_safe_float(meta.get("breakeven_roas"), 2.5), 0.25)
    baseline_roas = max(_safe_float(meta.get("baseline_roas"), be), 0.1)
    pooled_b = float(np.clip(_safe_float(meta.get("pooled_b"), 0.78), 0.35, 1.0))

    ad_id = str(ad["entity_id"])
    active_days = int(ad.get("active_days") or 0)
    w_own = min(0.85, active_days / (active_days + 10.0))
    w_cohort = 1.0 - w_own

    nbr_space = "joint" if active_days >= 7 else "sem"
    nbr_res = query_neighbors(
        store,
        entity_id=ad_id,
        level="ad",
        space=nbr_space,
        limit=10,
        target_level="ad",
    )
    cohort = nbr_res.get("cohort") or {}
    neighbors_raw = nbr_res.get("neighbors") or []

    r_own = _ad_trailing_roas(ad)
    cohort_roas = _safe_float(cohort.get("weighted_roas"), baseline_roas)
    if cohort_roas <= 0:
        cohort_roas = baseline_roas
    r_base = w_own * r_own + w_cohort * cohort_roas

    own_decay = _safe_float(ad.get("decay_lambda"), 0.006)
    cohort_decay = _safe_float(cohort.get("weighted_decay_lambda"), 0.006)
    lambda_eff = float(np.clip(w_own * own_decay + w_cohort * cohort_decay, -0.006, 0.065))

    own_b = _safe_float(ad.get("elasticity_b"), pooled_b)
    cohort_b = _safe_float(cohort.get("weighted_elasticity_b"), pooled_b)
    b_eff = float(np.clip(w_own * own_b + w_cohort * cohort_b, 0.35, 1.0))

    c_p20 = _safe_float(cohort.get("p20_roas"), 0.75 * cohort_roas)
    c_p50 = _safe_float(cohort.get("p50_roas"), cohort_roas)
    c_p80 = _safe_float(cohort.get("p80_roas"), 1.25 * cohort_roas)
    base_rel_spread = float(np.clip((c_p80 - c_p20) / (2.0 * max(c_p50, 0.5)), 0.12, 0.45))

    return {
        "ad": ad,
        "be": be,
        "baseline_roas": baseline_roas,
        "s_now": _ad_current_daily_spend(ad),
        "r_own": r_own,
        "w_own": w_own,
        "w_cohort": w_cohort,
        "cohort_roas": cohort_roas,
        "r_base": r_base,
        "own_decay": own_decay,
        "cohort_decay": cohort_decay,
        "lambda_eff": lambda_eff,
        "own_b": own_b,
        "cohort_b": cohort_b,
        "b_eff": b_eff,
        "base_rel_spread": base_rel_spread,
        "nbr_space": nbr_space,
        "neighbors_raw": neighbors_raw,
        "budget_events_count": int(ad.get("budget_events_count") or 0),
    }


def _simulate_ad_curve(
    params: dict[str, Any],
    *,
    s_target: float,
    horizon_days: int,
    cutoff_date: str,
) -> dict[str, Any]:
    """Run deterministic day-by-day trajectory for one ad at target daily spend."""
    be = params["be"]
    s_now = params["s_now"]
    r_own = params["r_own"]
    r_base = params["r_base"]
    lambda_eff = params["lambda_eff"]
    b_eff = params["b_eff"]
    base_rel_spread = params["base_rel_spread"]
    roas_cap = max(r_base * 1.5, params["baseline_roas"] * 4.0, 20.0)

    cut_dt = date.fromisoformat(cutoff_date[:10])
    s_target = max(0.0, float(s_target))
    trajectory: list[dict[str, Any]] = []

    if s_target <= 0.0:
        ratio = 0.0
        scale_mult = 0.0
        fatigue_accel = 1.0
        for t in range(1, horizon_days + 1):
            d_str = (cut_dt + timedelta(days=t)).isoformat()
            trajectory.append({
                "date": d_str,
                "day": t,
                "spend": 0.0,
                "roas": 0.0,
                "revenue": 0.0,
                "gp": 0.0,
                "roas_p20": 0.0,
                "roas_p80": 0.0,
                "rev_p20": 0.0,
                "rev_p80": 0.0,
                "gp_p20": 0.0,
                "gp_p80": 0.0,
            })
        # Verdict evaluated on unscaled trajectory so paused state keeps true health signal
        base_end = max(0.05, min(roas_cap, r_base * math.exp(-lambda_eff * horizon_days)))
        base_mid = max(0.05, min(roas_cap, r_base * math.exp(-lambda_eff * (horizon_days / 2.0))))
        verdict = _classify_verdict(r_own, base_mid, base_end, be)
        totals = {
            "total_spend": 0.0,
            "total_revenue": 0.0,
            "total_gp": 0.0,
            "avg_roas": 0.0,
            "end_roas": 0.0,
            "delta_roas_pct": -100.0 if r_own > 0 else 0.0,
            "gp_vs_today": 0.0,
            "rev_p20": 0.0,
            "rev_p80": 0.0,
            "gp_p20": 0.0,
            "gp_p80": 0.0,
        }
        return {
            "trajectory": trajectory,
            "totals": totals,
            "verdict": verdict,
            "ratio": ratio,
            "scale_mult": scale_mult,
            "fatigue_accel": fatigue_accel,
        }

    ratio = max(0.05, s_target / max(s_now, 1.0))
    scale_mult = ratio ** (b_eff - 1.0)
    fatigue_accel = 1.0 + 0.25 * max(0.0, ratio - 1.0)
    eff_rate = (
        lambda_eff * fatigue_accel
        if lambda_eff >= 0.0
        else lambda_eff + 0.005 * (fatigue_accel - 1.0)
    )
    extrap_pad = 0.15 * abs(math.log(ratio))

    tot_spend = 0.0
    tot_rev = 0.0
    tot_gp = 0.0
    tot_rev_p20 = 0.0
    tot_rev_p80 = 0.0
    tot_gp_p20 = 0.0
    tot_gp_p80 = 0.0

    for t in range(1, horizon_days + 1):
        d_str = (cut_dt + timedelta(days=t)).isoformat()
        roas_t = max(0.05, min(roas_cap, r_base * scale_mult * math.exp(-eff_rate * t)))
        rev_t = s_target * roas_t
        gp_t = rev_t / be - s_target

        half_width = min(0.75, base_rel_spread * (1.0 + 0.35 * math.sqrt(t / 30.0)) + extrap_pad)
        roas_p20 = max(0.05, roas_t * max(0.15, 1.0 - half_width))
        roas_p80 = roas_t * (1.0 + half_width)
        rev_p20 = s_target * roas_p20
        rev_p80 = s_target * roas_p80
        gp_p20 = rev_p20 / be - s_target
        gp_p80 = rev_p80 / be - s_target

        tot_spend += s_target
        tot_rev += rev_t
        tot_gp += gp_t
        tot_rev_p20 += rev_p20
        tot_rev_p80 += rev_p80
        tot_gp_p20 += gp_p20
        tot_gp_p80 += gp_p80

        trajectory.append({
            "date": d_str,
            "day": t,
            "spend": round(s_target, 2),
            "roas": round(roas_t, 3),
            "revenue": round(rev_t, 2),
            "gp": round(gp_t, 2),
            "roas_p20": round(roas_p20, 3),
            "roas_p80": round(roas_p80, 3),
            "rev_p20": round(rev_p20, 2),
            "rev_p80": round(rev_p80, 2),
            "gp_p20": round(gp_p20, 2),
            "gp_p80": round(gp_p80, 2),
        })

    avg_roas = (tot_rev / tot_spend) if tot_spend > 0 else 0.0
    end_roas = trajectory[-1]["roas"] if trajectory else 0.0
    delta_roas_pct = ((avg_roas - r_own) / max(r_own, 1e-6)) * 100.0 if r_own > 0 else 0.0
    verdict = _classify_verdict(r_own, avg_roas, end_roas, be)

    totals = {
        "total_spend": round(tot_spend, 2),
        "total_revenue": round(tot_rev, 2),
        "total_gp": round(tot_gp, 2),
        "avg_roas": round(avg_roas, 3),
        "end_roas": round(end_roas, 3),
        "delta_roas_pct": round(delta_roas_pct, 2),
        "gp_vs_today": 0.0,  # populated relative to 1.0x baseline below
        "rev_p20": round(tot_rev_p20, 2),
        "rev_p80": round(tot_rev_p80, 2),
        "gp_p20": round(tot_gp_p20, 2),
        "gp_p80": round(tot_gp_p80, 2),
    }
    return {
        "trajectory": trajectory,
        "totals": totals,
        "verdict": verdict,
        "ratio": ratio,
        "scale_mult": scale_mult,
        "fatigue_accel": fatigue_accel,
    }


def _build_ad_weights(params: dict[str, Any], sim: dict[str, Any]) -> dict[str, Any]:
    return {
        "own_weight": round(params["w_own"], 3),
        "cohort_weight": round(params["w_cohort"], 3),
        "own_roas": round(params["r_own"], 3),
        "cohort_roas": round(params["cohort_roas"], 3),
        "base_roas": round(params["r_base"], 3),
        "own_decay": round(params["own_decay"], 5),
        "cohort_decay": round(params["cohort_decay"], 5),
        "effective_decay": round(params["lambda_eff"], 5),
        "elasticity_b": round(params["b_eff"], 3),
        "own_elasticity_b": round(params["own_b"], 3),
        "cohort_elasticity_b": round(params["cohort_b"], 3),
        "scale_mult": round(sim["scale_mult"], 4),
        "fatigue_accel": round(sim["fatigue_accel"], 4),
        "budget_events_count": params["budget_events_count"],
        "neighbor_space": params["nbr_space"],
    }


def _forecast_single_ad(
    store: dict[str, Any],
    ad: dict[str, Any],
    *,
    daily_budget: float | None = None,
    budget_mult: float | None = None,
    horizon_days: int = 30,
    include_sweep: bool = True,
    include_neighbors: bool = True,
    include_history: bool = True,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    meta = store["meta"]
    cutoff = meta["cutoff_date"]
    p = params if params is not None else _prepare_ad_params(store, ad)
    s_now = p["s_now"]

    if daily_budget is not None:
        s_target = max(0.0, float(daily_budget))
    elif budget_mult is not None:
        s_target = max(0.0, s_now * max(0.0, float(budget_mult)))
    else:
        s_target = s_now

    sim = _simulate_ad_curve(p, s_target=s_target, horizon_days=horizon_days, cutoff_date=cutoff)
    if abs(s_target - s_now) <= 1e-6:
        base_1x_gp = sim["totals"]["total_gp"]
    else:
        sim_1x = _simulate_ad_curve(p, s_target=s_now, horizon_days=horizon_days, cutoff_date=cutoff)
        base_1x_gp = sim_1x["totals"]["total_gp"]

    sim["totals"]["gp_vs_today"] = round(sim["totals"]["total_gp"] - base_1x_gp, 2)
    today_daily_gp = (s_now * p["r_own"] / p["be"] - s_now) if p["be"] > 0 else 0.0
    sim["totals"]["gp_vs_flat_runrate"] = round(sim["totals"]["total_gp"] - today_daily_gp * horizon_days, 2)

    sweep: list[dict[str, Any]] = []
    if include_sweep:
        for m in BUDGET_SWEEP_MULTS:
            sm_spend = s_now * m
            sm_res = _simulate_ad_curve(p, s_target=sm_spend, horizon_days=horizon_days, cutoff_date=cutoff)
            sweep.append({
                "mult": m,
                "label": f"{m:g}x",
                "daily_spend": round(sm_spend, 2),
                "total_spend": sm_res["totals"]["total_spend"],
                "total_revenue": sm_res["totals"]["total_revenue"],
                "total_gp": sm_res["totals"]["total_gp"],
                "avg_roas": sm_res["totals"]["avg_roas"],
                "end_roas": sm_res["totals"]["end_roas"],
                "gp_vs_today": round(sm_res["totals"]["total_gp"] - base_1x_gp, 2),
                "verdict": sm_res["verdict"],
            })

    neighbors = _enrich_neighbors(store, p["neighbors_raw"], limit=6) if include_neighbors else []
    history = _format_ad_history(store, str(ad["entity_id"]), p["be"], limit=21) if include_history else []
    mult_eff = (s_target / s_now) if s_now > 0 else (1.0 if s_target == 0 else 0.0)

    return {
        "entity_id": str(ad["entity_id"]),
        "entity_name": ad["entity_name"],
        "level": "ad",
        "campaign_id": ad.get("campaign_id") or "",
        "campaign_name": ad.get("campaign_name") or "",
        "adset_id": ad.get("adset_id") or "",
        "adset_name": ad.get("adset_name") or "",
        "is_live": bool(ad.get("is_live")),
        "active_days": int(ad.get("active_days") or 0),
        "bucket": ad.get("bucket") or "early_signal",
        "format": ad.get("format") or "",
        "funnel_stage": ad.get("funnel_stage") or "",
        "audience_type": ad.get("audience_type") or "",
        "cutoff_date": cutoff,
        "horizon_days": horizon_days,
        "breakeven_roas": round(p["be"], 3),
        "baseline_roas": round(p["baseline_roas"], 3),
        "current_daily_spend": round(s_now, 2),
        "target_daily_spend": round(s_target, 2),
        "budget_mult": round(mult_eff, 3),
        "trailing_roas": round(p["r_own"], 3),
        "lifetime_roas": round(_safe_float(ad.get("roas"), 0.0), 3),
        "verdict": sim["verdict"],
        "verdict_label": VERDICT_LABELS.get(sim["verdict"], sim["verdict"]),
        "history": history,
        "trajectory": sim["trajectory"],
        "totals": sim["totals"],
        "weights": _build_ad_weights(p, sim),
        "constituents": [],
        "budget_sweep": sweep,
        "neighbors": neighbors,
    }


# ---------------------------------------------------------------- composite forecaster

def _child_ads_for_parent(
    store: dict[str, Any],
    *,
    entity_id: str,
    level: str,
) -> list[dict[str, Any]]:
    key_field = "adset_id" if level == "adset" else "campaign_id"
    eid = str(entity_id)
    all_children = [
        e for e in store["entities"]
        if e["level"] == "ad" and str(e.get(key_field) or "") == eid
    ]
    live_children = [e for e in all_children if e.get("is_live")]
    chosen = live_children if live_children else sorted(all_children, key=lambda e: -_safe_float(e.get("spend"), 0.0))[:25]
    chosen.sort(key=lambda e: (-_ad_current_daily_spend(e), -_safe_float(e.get("spend"), 0.0)))
    return chosen


def _allocate_child_budgets(
    child_ads: list[dict[str, Any]],
    s_target: float,
    be: float,
) -> tuple[list[float], list[float], float]:
    """Allocate target spend across child ads proportionally, with a gentle ROAS/fatigue tilt when scaling up."""
    s_now_list = [_ad_current_daily_spend(ad) for ad in child_ads]
    s_now_total = float(sum(s_now_list))
    n = len(child_ads)
    if n == 0:
        return [], [], 0.0

    if s_now_total > 0:
        base_shares = [s / s_now_total for s in s_now_list]
    else:
        base_shares = [1.0 / n] * n

    if s_target <= 0.0:
        return [0.0] * n, base_shares, s_now_total

    mult = (s_target / s_now_total) if s_now_total > 0 else 1.0
    if mult <= 1.0 + 1e-9:
        shares = base_shares
    else:
        tilt_strength = min(0.35, 0.25 * math.log(mult))
        raw_w: list[float] = []
        for ad, p_i in zip(child_ads, base_shares):
            r_i = _ad_trailing_roas(ad)
            roas_score = float(np.clip(r_i / max(be, 0.5), 0.4, 2.0))
            decay_i = max(0.0, _safe_float(ad.get("decay_lambda"), 0.006))
            fatigue_score = float(np.clip(1.0 - 15.0 * decay_i, 0.5, 1.2))
            quality = math.sqrt(roas_score * fatigue_score)
            raw_w.append(p_i * (quality ** tilt_strength))
        tot_w = sum(raw_w)
        shares = [w / tot_w for w in raw_w] if tot_w > 0 else base_shares

    allocated = [s_target * sh for sh in shares]
    return allocated, shares, s_now_total


def _combine_child_curves(
    child_params_list: list[dict[str, Any]],
    child_sims: list[dict[str, Any]],
    allocated: list[float],
    shares: list[float],
    *,
    horizon_days: int,
    be: float,
    cutoff_date: str,
) -> dict[str, Any]:
    """Sum child ad trajectories bottom-up into a single composite trajectory + totals + constituents."""
    cut_dt = date.fromisoformat(cutoff_date[:10])
    trajectory: list[dict[str, Any]] = []

    tot_spend = 0.0
    tot_rev = 0.0
    tot_gp = 0.0
    tot_rev_p20 = 0.0
    tot_rev_p80 = 0.0
    tot_gp_p20 = 0.0
    tot_gp_p80 = 0.0

    for t_idx in range(horizon_days):
        d_str = (cut_dt + timedelta(days=t_idx + 1)).isoformat()
        sp_t = sum(s["trajectory"][t_idx]["spend"] for s in child_sims)
        rv_t = sum(s["trajectory"][t_idx]["revenue"] for s in child_sims)
        gp_t = sum(s["trajectory"][t_idx]["gp"] for s in child_sims)
        rv_p20_t = sum(s["trajectory"][t_idx]["rev_p20"] for s in child_sims)
        rv_p80_t = sum(s["trajectory"][t_idx]["rev_p80"] for s in child_sims)
        gp_p20_t = sum(s["trajectory"][t_idx]["gp_p20"] for s in child_sims)
        gp_p80_t = sum(s["trajectory"][t_idx]["gp_p80"] for s in child_sims)

        ro_t = (rv_t / sp_t) if sp_t > 0 else 0.0
        ro_p20_t = (rv_p20_t / sp_t) if sp_t > 0 else 0.0
        ro_p80_t = (rv_p80_t / sp_t) if sp_t > 0 else 0.0

        tot_spend += sp_t
        tot_rev += rv_t
        tot_gp += gp_t
        tot_rev_p20 += rv_p20_t
        tot_rev_p80 += rv_p80_t
        tot_gp_p20 += gp_p20_t
        tot_gp_p80 += gp_p80_t

        trajectory.append({
            "date": d_str,
            "day": t_idx + 1,
            "spend": round(sp_t, 2),
            "roas": round(ro_t, 3),
            "revenue": round(rv_t, 2),
            "gp": round(gp_t, 2),
            "roas_p20": round(ro_p20_t, 3),
            "roas_p80": round(ro_p80_t, 3),
            "rev_p20": round(rv_p20_t, 2),
            "rev_p80": round(rv_p80_t, 2),
            "gp_p20": round(gp_p20_t, 2),
            "gp_p80": round(gp_p80_t, 2),
        })

    # Current trailing ROAS weighted by current daily spend of constituents
    cur_sp_sum = sum(p["s_now"] for p in child_params_list)
    cur_rv_sum = sum(p["s_now"] * p["r_own"] for p in child_params_list)
    trailing_roas = (cur_rv_sum / cur_sp_sum) if cur_sp_sum > 0 else (
        float(np.mean([p["r_own"] for p in child_params_list])) if child_params_list else 0.0
    )

    avg_roas = (tot_rev / tot_spend) if tot_spend > 0 else 0.0
    end_roas = trajectory[-1]["roas"] if trajectory else 0.0
    delta_roas_pct = ((avg_roas - trailing_roas) / max(trailing_roas, 1e-6)) * 100.0 if trailing_roas > 0 else 0.0

    if tot_spend <= 0.0 and child_params_list:
        # Evaluate verdict on current run-rate decay when slider is at 0
        w_sum = sum(max(p["s_now"], 1.0) for p in child_params_list)
        avg_lam = sum(max(p["s_now"], 1.0) * p["lambda_eff"] for p in child_params_list) / max(w_sum, 1.0)
        base_end = max(0.05, trailing_roas * math.exp(-avg_lam * horizon_days))
        base_mid = max(0.05, trailing_roas * math.exp(-avg_lam * (horizon_days / 2.0)))
        verdict = _classify_verdict(trailing_roas, base_mid, base_end, be)
    else:
        verdict = _classify_verdict(trailing_roas, avg_roas, end_roas, be)

    # Spend-weighted composite weights
    w_alloc = [a if sum(allocated) > 0 else sh for a, sh in zip(allocated, shares)]
    w_tot = sum(w_alloc)
    norm_w = [x / w_tot for x in w_alloc] if w_tot > 0 else ([1.0 / len(child_params_list)] * len(child_params_list) if child_params_list else [])

    def _wavg(vals: list[float]) -> float:
        return float(sum(v * wt for v, wt in zip(vals, norm_w))) if vals else 0.0

    weights = {
        "own_weight": round(_wavg([p["w_own"] for p in child_params_list]), 3),
        "cohort_weight": round(_wavg([p["w_cohort"] for p in child_params_list]), 3),
        "own_roas": round(trailing_roas, 3),
        "cohort_roas": round(_wavg([p["cohort_roas"] for p in child_params_list]), 3),
        "base_roas": round(_wavg([p["r_base"] for p in child_params_list]), 3),
        "own_decay": round(_wavg([p["own_decay"] for p in child_params_list]), 5),
        "cohort_decay": round(_wavg([p["cohort_decay"] for p in child_params_list]), 5),
        "effective_decay": round(_wavg([p["lambda_eff"] for p in child_params_list]), 5),
        "elasticity_b": round(_wavg([p["b_eff"] for p in child_params_list]), 3),
        "own_elasticity_b": round(_wavg([p["own_b"] for p in child_params_list]), 3),
        "cohort_elasticity_b": round(_wavg([p["cohort_b"] for p in child_params_list]), 3),
        "scale_mult": round(_wavg([s["scale_mult"] for s in child_sims]), 4),
        "fatigue_accel": round(_wavg([s["fatigue_accel"] for s in child_sims]), 4),
        "budget_events_count": max((p["budget_events_count"] for p in child_params_list), default=0),
        "neighbor_space": "joint",
    }

    constituents: list[dict[str, Any]] = []
    for p, s, alloc_sp, sh in zip(child_params_list, child_sims, allocated, shares):
        ad = p["ad"]
        constituents.append({
            "entity_id": str(ad["entity_id"]),
            "entity_name": ad["entity_name"],
            "adset_id": ad.get("adset_id") or "",
            "adset_name": ad.get("adset_name") or "",
            "campaign_id": ad.get("campaign_id") or "",
            "campaign_name": ad.get("campaign_name") or "",
            "is_live": bool(ad.get("is_live")),
            "active_days": int(ad.get("active_days") or 0),
            "bucket": ad.get("bucket") or "early_signal",
            "format": ad.get("format") or "",
            "current_daily_spend": round(p["s_now"], 2),
            "allocated_daily_spend": round(alloc_sp, 2),
            "spend_share": round(sh, 4),
            "trailing_roas": round(p["r_own"], 3),
            "projected_roas": s["totals"]["avg_roas"],
            "projected_end_roas": s["totals"]["end_roas"],
            "projected_revenue": s["totals"]["total_revenue"],
            "projected_gp": s["totals"]["total_gp"],
            "verdict": s["verdict"],
            "verdict_label": VERDICT_LABELS.get(s["verdict"], s["verdict"]),
            "decay_lambda": ad.get("decay_lambda"),
            "elasticity_b": ad.get("elasticity_b"),
        })
    constituents.sort(key=lambda c: (-c["allocated_daily_spend"], -c["current_daily_spend"]))

    totals = {
        "total_spend": round(tot_spend, 2),
        "total_revenue": round(tot_rev, 2),
        "total_gp": round(tot_gp, 2),
        "avg_roas": round(avg_roas, 3),
        "end_roas": round(end_roas, 3),
        "delta_roas_pct": round(delta_roas_pct, 2),
        "gp_vs_today": 0.0,
        "rev_p20": round(tot_rev_p20, 2),
        "rev_p80": round(tot_rev_p80, 2),
        "gp_p20": round(tot_gp_p20, 2),
        "gp_p80": round(tot_gp_p80, 2),
    }

    return {
        "trajectory": trajectory,
        "totals": totals,
        "verdict": verdict,
        "trailing_roas": trailing_roas,
        "weights": weights,
        "constituents": constituents,
    }


def _forecast_composite(
    store: dict[str, Any],
    ent: dict[str, Any],
    *,
    level: str,
    daily_budget: float | None = None,
    budget_mult: float | None = None,
    horizon_days: int = 30,
    include_sweep: bool = True,
    include_neighbors: bool = True,
    include_history: bool = True,
    params_cache: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    meta = store["meta"]
    cutoff = meta["cutoff_date"]
    be = max(_safe_float(meta.get("breakeven_roas"), 2.5), 0.25)
    baseline_roas = max(_safe_float(meta.get("baseline_roas"), be), 0.1)

    child_ads = _child_ads_for_parent(store, entity_id=str(ent["entity_id"]), level=level)
    child_params: list[dict[str, Any]] = []
    for ad in child_ads:
        aid = str(ad["entity_id"])
        if params_cache is not None and aid in params_cache:
            child_params.append(params_cache[aid])
        else:
            p = _prepare_ad_params(store, ad)
            if params_cache is not None:
                params_cache[aid] = p
            child_params.append(p)

    s_now = float(sum(p["s_now"] for p in child_params))
    if s_now <= 0:
        s_now = _safe_float(ent.get("recent_daily_spend"), 0.0)

    if daily_budget is not None:
        s_target = max(0.0, float(daily_budget))
    elif budget_mult is not None:
        s_target = max(0.0, s_now * max(0.0, float(budget_mult)))
    else:
        s_target = s_now

    def _run_at_budget(target_sp: float) -> dict[str, Any]:
        alloc, sh, _ = _allocate_child_budgets(child_ads, target_sp, be)
        sims = [
            _simulate_ad_curve(p, s_target=a_sp, horizon_days=horizon_days, cutoff_date=cutoff)
            for p, a_sp in zip(child_params, alloc)
        ]
        return _combine_child_curves(
            child_params,
            sims,
            alloc,
            sh,
            horizon_days=horizon_days,
            be=be,
            cutoff_date=cutoff,
        )

    res = _run_at_budget(s_target)
    if abs(s_target - s_now) <= 1e-6:
        base_1x_gp = res["totals"]["total_gp"]
    else:
        base_1x_gp = _run_at_budget(s_now)["totals"]["total_gp"]

    res["totals"]["gp_vs_today"] = round(res["totals"]["total_gp"] - base_1x_gp, 2)
    today_daily_gp = (s_now * res["trailing_roas"] / be - s_now) if be > 0 else 0.0
    res["totals"]["gp_vs_flat_runrate"] = round(res["totals"]["total_gp"] - today_daily_gp * horizon_days, 2)

    sweep: list[dict[str, Any]] = []
    if include_sweep:
        for m in BUDGET_SWEEP_MULTS:
            sm_spend = s_now * m
            sm_res = _run_at_budget(sm_spend)
            sweep.append({
                "mult": m,
                "label": f"{m:g}x",
                "daily_spend": round(sm_spend, 2),
                "total_spend": sm_res["totals"]["total_spend"],
                "total_revenue": sm_res["totals"]["total_revenue"],
                "total_gp": sm_res["totals"]["total_gp"],
                "avg_roas": sm_res["totals"]["avg_roas"],
                "end_roas": sm_res["totals"]["end_roas"],
                "gp_vs_today": round(sm_res["totals"]["total_gp"] - base_1x_gp, 2),
                "verdict": sm_res["verdict"],
            })

    neighbors: list[dict[str, Any]] = []
    if include_neighbors:
        nbr_space = "joint" if int(ent.get("active_days") or 0) >= 7 else "sem"
        nbr_res = query_neighbors(
            store,
            entity_id=str(ent["entity_id"]),
            level=level,
            space=nbr_space,
            limit=6,
            target_level="ad",
        )
        neighbors = _enrich_neighbors(store, nbr_res.get("neighbors") or [], limit=6)
        res["weights"]["neighbor_space"] = nbr_space

    history = _aggregate_composite_history(store, child_ads, be, limit=21) if include_history else []
    mult_eff = (s_target / s_now) if s_now > 0 else (1.0 if s_target == 0 else 0.0)

    return {
        "entity_id": str(ent["entity_id"]),
        "entity_name": ent["entity_name"],
        "level": level,
        "campaign_id": ent.get("campaign_id") or (str(ent["entity_id"]) if level == "campaign" else ""),
        "campaign_name": ent.get("campaign_name") or (ent["entity_name"] if level == "campaign" else ""),
        "adset_id": ent.get("adset_id") or (str(ent["entity_id"]) if level == "adset" else ""),
        "adset_name": ent.get("adset_name") or (ent["entity_name"] if level == "adset" else ""),
        "is_live": bool(ent.get("is_live")),
        "active_days": int(ent.get("active_days") or 0),
        "bucket": ent.get("bucket") or "early_signal",
        "format": ent.get("format") or "",
        "funnel_stage": ent.get("funnel_stage") or "",
        "audience_type": ent.get("audience_type") or "",
        "cutoff_date": cutoff,
        "horizon_days": horizon_days,
        "breakeven_roas": round(be, 3),
        "baseline_roas": round(baseline_roas, 3),
        "current_daily_spend": round(s_now, 2),
        "target_daily_spend": round(s_target, 2),
        "budget_mult": round(mult_eff, 3),
        "trailing_roas": round(res["trailing_roas"], 3),
        "lifetime_roas": round(_safe_float(ent.get("roas"), 0.0), 3),
        "verdict": res["verdict"],
        "verdict_label": VERDICT_LABELS.get(res["verdict"], res["verdict"]),
        "history": history,
        "trajectory": res["trajectory"],
        "totals": res["totals"],
        "weights": res["weights"],
        "constituents": res["constituents"],
        "budget_sweep": sweep,
        "neighbors": neighbors,
    }


# ---------------------------------------------------------------- public APIs

def forecast_entity(
    root: str | Path,
    *,
    entity_id: str,
    level: str = "campaign",
    daily_budget: float | None = None,
    budget_mult: float | None = None,
    horizon_days: int = 30,
    cutoff_date: str | None = None,
    backtest: bool = False,
    store: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Forecast a single live/historical ad, ad set, or campaign over `horizon_days`."""
    level = level if level in ("ad", "adset", "campaign") else "campaign"
    horizon_days = max(1, min(int(horizon_days or 30), 365))
    st = store if store is not None else build_vector_store(root, cutoff_date=cutoff_date, backtest=backtest)

    key = (level, str(entity_id))
    if key not in st["index"]:
        raise ValueError(f"{level} {entity_id} not found in vector store")
    ent = st["entities"][st["index"][key]]

    if level == "ad":
        return _forecast_single_ad(
            st,
            ent,
            daily_budget=daily_budget,
            budget_mult=budget_mult,
            horizon_days=horizon_days,
            include_sweep=True,
            include_neighbors=True,
            include_history=True,
        )
    return _forecast_composite(
        st,
        ent,
        level=level,
        daily_budget=daily_budget,
        budget_mult=budget_mult,
        horizon_days=horizon_days,
        include_sweep=True,
        include_neighbors=True,
        include_history=True,
    )


def get_live_overview(
    root: str | Path,
    *,
    cutoff_date: str | None = None,
    horizon_days: int = 30,
    backtest: bool = False,
) -> dict[str, Any]:
    """Build the full bottom-up Live Campaigns -> Ad Sets -> Ads tree, KPIs, and default forecast."""
    horizon_days = max(1, min(int(horizon_days or 30), 365))
    store = build_vector_store(root, cutoff_date=cutoff_date, backtest=backtest)
    meta = store["meta"]
    cutoff = meta["cutoff_date"]
    be = max(_safe_float(meta.get("breakeven_roas"), 2.5), 0.25)
    baseline_roas = _safe_float(meta.get("baseline_roas"), be)

    live_ads = [e for e in store["entities"] if e["level"] == "ad" and e.get("is_live")]
    live_adsets = [e for e in store["entities"] if e["level"] == "adset" and e.get("is_live")]
    live_campaigns = [e for e in store["entities"] if e["level"] == "campaign" and e.get("is_live")]

    # Step 1: Forecast every live ad once at 1.0x current spend
    params_cache: dict[str, dict[str, Any]] = {}
    ad_sim_map: dict[str, dict[str, Any]] = {}
    ad_node_map: dict[str, dict[str, Any]] = {}

    for ad in live_ads:
        aid = str(ad["entity_id"])
        p = _prepare_ad_params(store, ad)
        params_cache[aid] = p
        sim = _simulate_ad_curve(p, s_target=p["s_now"], horizon_days=horizon_days, cutoff_date=cutoff)
        ad_sim_map[aid] = sim
        attrs = ad.get("attrs") or {}
        ad_node_map[aid] = {
            "entity_id": aid,
            "entity_name": ad["entity_name"],
            "level": "ad",
            "campaign_id": ad.get("campaign_id") or "",
            "campaign_name": ad.get("campaign_name") or "",
            "adset_id": ad.get("adset_id") or "",
            "adset_name": ad.get("adset_name") or "",
            "daily_spend": round(p["s_now"], 2),
            "trailing_roas": round(p["r_own"], 3),
            "lifetime_roas": round(_safe_float(ad.get("roas"), 0.0), 3),
            "lifetime_spend": round(_safe_float(ad.get("spend"), 0.0), 2),
            "active_days": int(ad.get("active_days") or 0),
            "bucket": ad.get("bucket") or "early_signal",
            "format": ad.get("format") or "",
            "funnel_stage": ad.get("funnel_stage") or "",
            "audience_type": ad.get("audience_type") or "",
            "decay_lambda": ad.get("decay_lambda"),
            "elasticity_b": ad.get("elasticity_b"),
            "angle": attrs.get("el_angle") or "",
            "thumbnail_url": attrs.get("thumbnail_url") or "",
            "verdict": sim["verdict"],
            "verdict_label": VERDICT_LABELS.get(sim["verdict"], sim["verdict"]),
            "forecast_summary": {
                "horizon_days": horizon_days,
                "total_spend": sim["totals"]["total_spend"],
                "total_revenue": sim["totals"]["total_revenue"],
                "total_gp": sim["totals"]["total_gp"],
                "avg_roas": sim["totals"]["avg_roas"],
                "end_roas": sim["totals"]["end_roas"],
                "delta_roas_pct": sim["totals"]["delta_roas_pct"],
                "rev_p20": sim["totals"]["rev_p20"],
                "rev_p80": sim["totals"]["rev_p80"],
                "gp_p20": sim["totals"]["gp_p20"],
                "gp_p80": sim["totals"]["gp_p80"],
            },
        }

    # Index live ads by adset_id and campaign_id
    ads_by_adset: dict[str, list[dict[str, Any]]] = {}
    ads_by_camp: dict[str, list[dict[str, Any]]] = {}
    for ad in live_ads:
        asid = str(ad.get("adset_id") or "")
        cid = str(ad.get("campaign_id") or "")
        if asid:
            ads_by_adset.setdefault(asid, []).append(ad)
        if cid:
            ads_by_camp.setdefault(cid, []).append(ad)

    def _rollup_summary(child_list: list[dict[str, Any]]) -> dict[str, Any]:
        c_params = [params_cache[str(a["entity_id"])] for a in child_list]
        c_sims = [ad_sim_map[str(a["entity_id"])] for a in child_list]
        alloc = [p["s_now"] for p in c_params]
        tot_s = sum(alloc)
        shares = [s / tot_s for s in alloc] if tot_s > 0 else ([1.0 / len(alloc)] * len(alloc) if alloc else [])
        return _combine_child_curves(
            c_params,
            c_sims,
            alloc,
            shares,
            horizon_days=horizon_days,
            be=be,
            cutoff_date=cutoff,
        )

    # Step 2: Roll up live ad sets bottom-up from their live ads
    adset_nodes_by_camp: dict[str, list[dict[str, Any]]] = {}
    for aset in live_adsets:
        asid = str(aset["entity_id"])
        cid = str(aset.get("campaign_id") or "")
        c_ads = ads_by_adset.get(asid) or []
        if not c_ads:
            continue
        comp = _rollup_summary(c_ads)
        child_nodes = sorted(
            [ad_node_map[str(a["entity_id"])] for a in c_ads],
            key=lambda x: (-x["daily_spend"], -x["lifetime_spend"]),
        )
        as_daily = float(sum(params_cache[str(a["entity_id"])]["s_now"] for a in c_ads))
        as_node = {
            "entity_id": asid,
            "entity_name": aset["entity_name"],
            "level": "adset",
            "campaign_id": cid,
            "campaign_name": aset.get("campaign_name") or "",
            "daily_spend": round(as_daily, 2),
            "trailing_roas": round(comp["trailing_roas"], 3),
            "lifetime_roas": round(_safe_float(aset.get("roas"), 0.0), 3),
            "lifetime_spend": round(_safe_float(aset.get("spend"), 0.0), 2),
            "active_days": int(aset.get("active_days") or 0),
            "bucket": aset.get("bucket") or "early_signal",
            "format": aset.get("format") or "",
            "funnel_stage": aset.get("funnel_stage") or "",
            "audience_type": aset.get("audience_type") or "",
            "verdict": comp["verdict"],
            "verdict_label": VERDICT_LABELS.get(comp["verdict"], comp["verdict"]),
            "forecast_summary": {
                "horizon_days": horizon_days,
                "total_spend": comp["totals"]["total_spend"],
                "total_revenue": comp["totals"]["total_revenue"],
                "total_gp": comp["totals"]["total_gp"],
                "avg_roas": comp["totals"]["avg_roas"],
                "end_roas": comp["totals"]["end_roas"],
                "delta_roas_pct": comp["totals"]["delta_roas_pct"],
                "rev_p20": comp["totals"]["rev_p20"],
                "rev_p80": comp["totals"]["rev_p80"],
                "gp_p20": comp["totals"]["gp_p20"],
                "gp_p80": comp["totals"]["gp_p80"],
            },
            "ad_count": len(child_nodes),
            "ads": child_nodes,
        }
        adset_nodes_by_camp.setdefault(cid, []).append(as_node)

    # Step 3: Roll up live campaigns bottom-up from all their live ads
    campaign_nodes: list[dict[str, Any]] = []
    for camp in live_campaigns:
        cid = str(camp["entity_id"])
        c_ads = ads_by_camp.get(cid) or []
        if not c_ads:
            continue
        comp = _rollup_summary(c_ads)
        c_adsets = sorted(
            adset_nodes_by_camp.get(cid) or [],
            key=lambda x: (-x["daily_spend"], -x["lifetime_spend"]),
        )
        c_daily = float(sum(params_cache[str(a["entity_id"])]["s_now"] for a in c_ads))
        campaign_nodes.append({
            "entity_id": cid,
            "entity_name": camp["entity_name"],
            "level": "campaign",
            "daily_spend": round(c_daily, 2),
            "trailing_roas": round(comp["trailing_roas"], 3),
            "lifetime_roas": round(_safe_float(camp.get("roas"), 0.0), 3),
            "lifetime_spend": round(_safe_float(camp.get("spend"), 0.0), 2),
            "active_days": int(camp.get("active_days") or 0),
            "bucket": camp.get("bucket") or "early_signal",
            "format": camp.get("format") or "",
            "funnel_stage": camp.get("funnel_stage") or "",
            "audience_type": camp.get("audience_type") or "",
            "verdict": comp["verdict"],
            "verdict_label": VERDICT_LABELS.get(comp["verdict"], comp["verdict"]),
            "forecast_summary": {
                "horizon_days": horizon_days,
                "total_spend": comp["totals"]["total_spend"],
                "total_revenue": comp["totals"]["total_revenue"],
                "total_gp": comp["totals"]["total_gp"],
                "avg_roas": comp["totals"]["avg_roas"],
                "end_roas": comp["totals"]["end_roas"],
                "delta_roas_pct": comp["totals"]["delta_roas_pct"],
                "rev_p20": comp["totals"]["rev_p20"],
                "rev_p80": comp["totals"]["rev_p80"],
                "gp_p20": comp["totals"]["gp_p20"],
                "gp_p80": comp["totals"]["gp_p80"],
            },
            "adset_count": len(c_adsets),
            "ad_count": len(c_ads),
            "adsets": c_adsets,
        })

    campaign_nodes.sort(key=lambda x: (-x["daily_spend"], -x["lifetime_spend"]))

    # Step 4: Summary KPIs across all live entities
    holds_up_count = sum(1 for n in ad_node_map.values() if n["verdict"] == "holds_up")
    gradual_taper_count = sum(1 for n in ad_node_map.values() if n["verdict"] == "gradual_taper")
    fast_taper_count = sum(1 for n in ad_node_map.values() if n["verdict"] == "fast_taper")
    below_be_count = sum(1 for n in ad_node_map.values() if n["verdict"] == "below_breakeven")

    current_daily_spend = sum(n["daily_spend"] for n in ad_node_map.values())
    proj_spend = sum(n["forecast_summary"]["total_spend"] for n in ad_node_map.values())
    proj_rev = sum(n["forecast_summary"]["total_revenue"] for n in ad_node_map.values())
    proj_gp = sum(n["forecast_summary"]["total_gp"] for n in ad_node_map.values())
    proj_roas = (proj_rev / proj_spend) if proj_spend > 0 else 0.0

    summary = {
        "live_campaigns": len(campaign_nodes),
        "live_adsets": sum(c["adset_count"] for c in campaign_nodes),
        "live_ads": len(ad_node_map),
        "holds_up_count": holds_up_count,
        "taper_count": gradual_taper_count + fast_taper_count,
        "gradual_taper_count": gradual_taper_count,
        "fast_taper_count": fast_taper_count,
        "below_be_count": below_be_count,
        "current_daily_spend": round(current_daily_spend, 2),
        "projected_30d_spend": round(proj_spend, 2),
        "projected_30d_revenue": round(proj_rev, 2),
        "projected_30d_gp": round(proj_gp, 2),
        "projected_30d_roas": round(proj_roas, 3),
        "breakeven_roas": round(be, 3),
        "baseline_roas": round(baseline_roas, 3),
        "cutoff_date": cutoff,
        "horizon_days": horizon_days,
        "backtest_mode": bool(backtest),
    }

    # Step 5: Full default forecast for highest-spend live campaign
    default_forecast: dict[str, Any] | None = None
    if campaign_nodes:
        top_cid = campaign_nodes[0]["entity_id"]
        top_ent = store["entities"][store["index"][("campaign", top_cid)]]
        default_forecast = _forecast_composite(
            store,
            top_ent,
            level="campaign",
            horizon_days=horizon_days,
            include_sweep=True,
            include_neighbors=True,
            include_history=True,
            params_cache=params_cache,
        )

    bt = run_backtest_30d(root) if backtest else None

    return {
        "summary": summary,
        "campaigns": campaign_nodes,
        "default_forecast": default_forecast,
        "backtest": bt,
    }
