"""Simulator Path 3 — Agent-Proposed Campaign Simulator vs Account Baseline (PRD 16).

Synthesizes launch-ready campaign proposals from three grounded sources:
  1. Warehouse Vector-Cluster x Audience Opportunity Miner (deterministic DuckDB + PRD 13 Vector Store)
  2. Saved Creative Studio campaigns (cached JSON under outputs/creative_studio/ or outputs/studio/, zero LLM calls)
  3. Saved Plan Next blueprints (cached JSON under outputs/plan_next/, zero LLM calls)

Benchmarks every proposed campaign apples-to-apples against the brand's trailing Current Account Baseline
at the exact same daily budget and horizon, producing:
  - Day 1..H trajectories (ROAS, revenue, gross profit, p20/p80 confidence bands, baseline comparison)
  - 5-tier budget sensitivity curves (0.5x, 1.0x, 1.5x, 2.0x, 3.0x)
  - Empirical demographic/audience multipliers (clamped [0.75, 1.35]) for interactive what-if tuning
  - Unified 3D vector coordinates (sem, perf, joint) and 1-click Launch Studio blueprints

Strictly read-only on warehouse.duckdb, deterministic, and offline-safe (ECOMOS_AI_OFF=1).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from core.memory.warehouse import connect as wh_connect
from core.sim.vector_store import (
    JOINT_WEIGHT_PERF,
    JOINT_WEIGHT_SEM,
    build_vector_store,
    encode_semantic_query,
    project_with_basis,
    query_neighbors,
)

# ---------------------------------------------------------------- constants

BUDGET_TIER_MULTIPLIERS = (0.5, 1.0, 1.5, 2.0, 3.0)
LEARNING_RAMP = (0.72, 0.86, 0.95)  # Realistic Meta 3-day learning / attribution ramp for new campaigns
DEMO_MULT_MIN = 0.75
DEMO_MULT_MAX = 1.35
DEFAULT_HORIZON_DAYS = 30

_FORMAT_LABELS = {
    "video": "Video",
    "single_image": "Static Image",
    "image": "Static Image",
    "static": "Static Image",
    "carousel": "Carousel",
    "catalog_dpa": "Catalog DPA",
    "dynamic_creative": "Dynamic Creative",
}

_FORMAT_MIX_DESC = {
    "video": "Video (9:16 Reels / 4:5 Feed)",
    "single_image": "Static Image (4:5 Feed & Explore)",
    "image": "Static Image (4:5 Feed & Explore)",
    "static": "Static Image (4:5 Feed & Explore)",
    "carousel": "Carousel (1:1 Multi-Card Feed)",
    "catalog_dpa": "Catalog DPA (Dynamic Product Feed)",
    "dynamic_creative": "Dynamic Creative (Video + Static Mix)",
}

_DEFAULT_PLACEMENTS_BY_FORMAT = {
    "video": ["Instagram Reels", "Instagram Stories", "Instagram Feed", "Facebook Feed"],
    "single_image": ["Instagram Feed", "Facebook Feed", "Instagram Explore"],
    "image": ["Instagram Feed", "Facebook Feed", "Instagram Explore"],
    "static": ["Instagram Feed", "Facebook Feed", "Instagram Explore"],
    "carousel": ["Instagram Feed", "Facebook Feed", "Instagram Explore"],
    "catalog_dpa": ["Instagram Feed", "Facebook Feed", "Instagram Stories"],
    "dynamic_creative": ["Instagram Feed", "Instagram Reels", "Facebook Feed"],
}

_PRESET_MAP = {
    "broad": "broad",
    "retargeting": "retargeting",
    "past_buyers": "retargeting",
    "lookalike": "lookalike",
    "lookalike (suggested)": "lookalike",
    "interest": "interest",
    "interest (suggested)": "interest",
}


# ---------------------------------------------------------------- helpers

def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _clean_str(v: Any) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "null", "nat", "<na>") else s


def _humanize(s: str) -> str:
    cleaned = _clean_str(s).replace("_", " ").strip()
    if not cleaned:
        return "Core"
    return " ".join(w.capitalize() if not w.isupper() else w for w in cleaned.split())


def _l2(v: np.ndarray) -> np.ndarray:
    arr = np.asarray(v, dtype=np.float64)
    n = float(np.linalg.norm(arr))
    return arr / n if n > 1e-12 else arr


def _round_nice_budget(amount: float) -> float:
    amt = max(100.0, float(amount))
    if amt >= 25000:
        return float(round(amt / 1000.0) * 1000.0)
    if amt >= 2500:
        return float(round(amt / 500.0) * 500.0)
    if amt >= 500:
        return float(round(amt / 100.0) * 100.0)
    return float(round(amt / 50.0) * 50.0)


def _norm_gender(raw: Any) -> tuple[str, str]:
    """Return (short_code, canonical_warehouse_label) for gender targeting."""
    s = _clean_str(raw).lower()
    if any(k in s for k in ("women", "female", "woman")):
        return "women", "women only"
    if any(k in s for k in ("men", "male", "man")) and "women" not in s:
        return "men", "men only"
    return "all", "all genders"


def _norm_audience(raw: Any) -> str:
    s = _clean_str(raw).lower()
    if not s:
        return "broad"
    if "retarget" in s or "warm" in s or "visitor" in s or "engager" in s:
        return "retargeting"
    if "past" in s and "buyer" in s:
        return "past_buyers"
    if "lookalike" in s or "lal" in s:
        return "lookalike (suggested)" if "suggest" in s else "lookalike"
    if "interest" in s:
        return "interest (suggested)" if "suggest" in s else "interest"
    return "broad"


def _norm_format(raw: Any) -> str:
    s = _clean_str(raw).lower()
    if "catalog" in s or "dpa" in s:
        return "catalog_dpa"
    if "carousel" in s or "multi" in s:
        return "carousel"
    if "dynamic" in s:
        return "dynamic_creative"
    if any(k in s for k in ("video", "reel", "story", "stories", "ugc", "motion")):
        return "video"
    if any(k in s for k in ("image", "static", "photo", "grid", "graphic")):
        return "single_image"
    return s or "single_image"


def _parse_age_bounds(age_range: Any) -> tuple[int, int, str]:
    s = _clean_str(age_range)
    m = re.search(r"(\d{2})\s*[-–+]\s*(\d{2})?", s)
    if m:
        lo = max(18, min(65, int(m.group(1))))
        hi = max(lo, min(65, int(m.group(2)))) if m.group(2) else 65
        return lo, hi, f"{lo}-{hi}"
    return 18, 65, "18-65"


def _norm_placements_list(raw: Any, fmt: str) -> list[str]:
    if isinstance(raw, list):
        items = [_clean_str(x) for x in raw if _clean_str(x)]
        if items:
            return items[:6]
    s = _clean_str(raw)
    if s and s.lower() not in ("auto", "advantage plus placements", "manual", "all"):
        parts = [p.strip() for p in re.split(r"[,/|]+", s) if p.strip()]
        if parts:
            return parts[:6]
    return list(_DEFAULT_PLACEMENTS_BY_FORMAT.get(fmt, _DEFAULT_PLACEMENTS_BY_FORMAT["single_image"]))


def _placements_mode(raw: Any) -> str:
    if isinstance(raw, list):
        return "manual" if len(raw) <= 4 else "advantage plus placements"
    s = _clean_str(raw).lower()
    if not s or "advantage" in s or s == "auto":
        return "advantage plus placements"
    return "manual"


def _infer_funnel_stage(audience_type: str, fallback: str = "TOF") -> str:
    aud = _norm_audience(audience_type)
    if aud in ("retargeting", "past_buyers"):
        return "BOF"
    fb = _clean_str(fallback).upper()
    return fb if fb in ("TOF", "MOF", "BOF") else "TOF"


def _stable_id(prefix: str, key: str) -> str:
    digest = hashlib.blake2b(key.encode("utf-8"), digest_size=4).hexdigest()
    slug = re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")[:24]
    return f"{prefix}-{slug}-{digest}" if slug else f"{prefix}-{digest}"


def _classify_proposal_bucket(pred_roas: float, be: float, decay_lambda: float) -> str:
    if pred_roas >= be and decay_lambda <= 0.014:
        return "evergreen_scaler"
    if pred_roas >= be and decay_lambda > 0.014:
        return "fast_burner"
    if pred_roas >= 0.85 * be:
        return "steady_core"
    return "sub_breakeven"


# ---------------------------------------------------------------- Account Baseline (T16.1)

def simulate_baseline_trajectory(
    baseline: dict[str, Any],
    *,
    daily_budget: float,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    cutoff_date: str | None = None,
) -> dict[str, Any]:
    """Simulate the Account Baseline trajectory at an arbitrary daily budget and horizon."""
    h = max(1, min(365, int(horizon_days or DEFAULT_HORIZON_DAYS)))
    budget = max(1.0, float(daily_budget))
    base_roas = max(0.05, _safe_float(baseline.get("baseline_roas"), 2.0))
    be = max(0.1, _safe_float(baseline.get("breakeven_roas"), 2.5))
    ref_spend = max(100.0, _safe_float(baseline.get("avg_campaign_daily_spend"), budget))
    b_eff = float(np.clip(_safe_float(baseline.get("baseline_elasticity_b"), 0.84), 0.74, 0.94))
    # Ongoing account baseline refreshes creatives gradually -> gentle effective drift
    lam_raw = _safe_float(baseline.get("baseline_decay_lambda"), 0.005)
    lam_eff = float(np.clip(lam_raw * 0.25, 0.0005, 0.004))

    sp_ratio = float(np.clip(budget / ref_spend, 0.25, 4.0))
    scale_mult = sp_ratio ** (b_eff - 1.0)
    cut_str = _clean_str(cutoff_date or baseline.get("cutoff_date")) or date.today().isoformat()
    cut_dt = date.fromisoformat(cut_str[:10])

    traj: list[dict[str, Any]] = []
    tot_spend = 0.0
    tot_rev = 0.0
    tot_gp = 0.0
    for d in range(1, h + 1):
        dt_str = (cut_dt + timedelta(days=d)).isoformat()
        roas_d = max(0.05, base_roas * scale_mult * math.exp(-lam_eff * (d - 1)))
        rev_d = budget * roas_d
        gp_d = rev_d / be - budget
        tot_spend += budget
        tot_rev += rev_d
        tot_gp += gp_d
        traj.append({
            "day": d,
            "date": dt_str,
            "spend": round(budget, 2),
            "roas": round(roas_d, 3),
            "revenue": round(rev_d, 2),
            "gp": round(gp_d, 2),
        })

    blended_roas = (tot_rev / tot_spend) if tot_spend > 0 else base_roas
    return {
        "daily_budget": round(budget, 2),
        "horizon_days": h,
        "total_spend": round(tot_spend, 2),
        "total_revenue": round(tot_rev, 2),
        "total_gp": round(tot_gp, 2),
        "blended_roas": round(blended_roas, 3),
        "trajectory": traj,
    }


def compute_account_baseline(
    root: str | Path,
    store: dict[str, Any],
    *,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    daily_budget: float | None = None,
) -> dict[str, Any]:
    """Compute the account's trailing live baseline (14-30d up to cutoff_date) from store + read-only warehouse."""
    root = Path(root)
    meta = store.get("meta") or {}
    cutoff = _clean_str(meta.get("cutoff_date")) or date.today().isoformat()
    cut_dt = date.fromisoformat(cutoff[:10])
    be = max(0.1, _safe_float(meta.get("breakeven_roas"), 2.5))
    baseline_roas = max(0.05, _safe_float(meta.get("baseline_roas"), be))
    pooled_b = _safe_float(meta.get("pooled_b"), 0.78)

    entities = store.get("entities") or []
    ads = [e for e in entities if e.get("level") == "ad"]
    live_ads = [e for e in ads if e.get("is_live")]
    camps = [e for e in entities if e.get("level") == "campaign"]
    live_camps = [e for e in camps if e.get("is_live")]

    # Exact trailing 30d & 14d spend/revenue from read-only warehouse up to cutoff_date
    live_daily_spend = 0.0
    trailing_14d_roas = baseline_roas
    n_live_campaigns = len(live_camps)
    wh_path = root / "warehouse.duckdb"
    if wh_path.exists():
        con = wh_connect(wh_path, read_only=True)
        try:
            d30 = (cut_dt - timedelta(days=30)).isoformat()
            d14 = (cut_dt - timedelta(days=14)).isoformat()
            r30 = con.execute(
                """
                SELECT COUNT(DISTINCT date), SUM(COALESCE(spend, 0)), SUM(COALESCE(purchase_value, 0)),
                       COUNT(DISTINCT entity_id)
                FROM meta_daily_insights
                WHERE level = 'campaign' AND COALESCE(spend, 0) > 0
                  AND CAST(date AS DATE) > CAST(? AS DATE)
                  AND CAST(date AS DATE) <= CAST(? AS DATE)
                """,
                [d30, cutoff],
            ).fetchone()
            r14 = con.execute(
                """
                SELECT COUNT(DISTINCT date), SUM(COALESCE(spend, 0)), SUM(COALESCE(purchase_value, 0)),
                       COUNT(DISTINCT entity_id)
                FROM meta_daily_insights
                WHERE level = 'campaign' AND COALESCE(spend, 0) > 0
                  AND CAST(date AS DATE) > CAST(? AS DATE)
                  AND CAST(date AS DATE) <= CAST(? AS DATE)
                """,
                [d14, cutoff],
            ).fetchone()
            if r14 and _safe_float(r14[1]) > 0:
                days14 = max(1, int(r14[0] or 1))
                sp14 = _safe_float(r14[1])
                rv14 = _safe_float(r14[2])
                live_daily_spend = sp14 / days14
                trailing_14d_roas = rv14 / sp14
                if int(r14[3] or 0) > 0:
                    n_live_campaigns = int(r14[3])
            elif r30 and _safe_float(r30[1]) > 0:
                days30 = max(1, int(r30[0] or 1))
                live_daily_spend = _safe_float(r30[1]) / days30
                if int(r30[3] or 0) > 0:
                    n_live_campaigns = int(r30[3])
            if r30 and _safe_float(r30[1]) > 0:
                baseline_roas = _safe_float(r30[2]) / _safe_float(r30[1])
        except Exception:
            pass
        finally:
            con.close()

    if live_daily_spend <= 0:
        live_daily_spend = sum(_safe_float(e.get("recent_daily_spend")) for e in (live_camps or live_ads))
    if live_daily_spend <= 0 and ads:
        live_daily_spend = sum(_safe_float(e.get("spend")) for e in ads) / 30.0
    live_daily_spend = max(500.0, live_daily_spend)

    avg_camp_daily_spend = live_daily_spend / max(1, n_live_campaigns)

    # Spend-weighted decay & campaign-level elasticity across live ads (fallback to all ads)
    pool = live_ads or ads
    if pool:
        weights = np.array([max(1.0, _safe_float(e.get("spend"))) for e in pool], dtype=np.float64)
        weights = weights / weights.sum()
        baseline_decay_lambda = float(np.sum(weights * np.array([_safe_float(e.get("decay_lambda"), 0.006) for e in pool])))
        raw_b = float(np.sum(weights * np.array([_safe_float(e.get("elasticity_b"), pooled_b) for e in pool])))
        # Campaign-level budget elasticity is gentler than intraday ad-level CBO variance
        baseline_elasticity_b = float(np.clip(0.35 * raw_b + 0.65 * 0.86, 0.76, 0.93))
    else:
        baseline_decay_lambda = 0.006
        baseline_elasticity_b = float(np.clip(0.35 * pooled_b + 0.65 * 0.86, 0.76, 0.93))

    baseline_decay_lambda = float(np.clip(baseline_decay_lambda, 0.001, 0.035))
    ref_budget = float(daily_budget) if (daily_budget is not None and daily_budget > 0) else _round_nice_budget(avg_camp_daily_spend)

    base_core = {
        "cutoff_date": cutoff,
        "horizon_days": int(horizon_days),
        "baseline_roas": round(baseline_roas, 3),
        "trailing_14d_roas": round(trailing_14d_roas, 3),
        "breakeven_roas": round(be, 3),
        "gross_margin_pct": round(100.0 / be, 2) if be > 0 else 0.0,
        "live_daily_spend": round(live_daily_spend, 2),
        "baseline_daily_spend": round(live_daily_spend, 2),
        "baseline_daily_revenue": round(live_daily_spend * baseline_roas, 2),
        "baseline_daily_gp": round(live_daily_spend * baseline_roas / be - live_daily_spend, 2),
        "avg_campaign_daily_spend": round(avg_camp_daily_spend, 2),
        "n_live_campaigns": int(n_live_campaigns),
        "n_live_ads": len(live_ads),
        "baseline_decay_lambda": round(baseline_decay_lambda, 5),
        "baseline_elasticity_b": round(baseline_elasticity_b, 3),
        "reference_daily_budget": round(ref_budget, 2),
    }
    traj_info = simulate_baseline_trajectory(
        base_core,
        daily_budget=ref_budget,
        horizon_days=horizon_days,
        cutoff_date=cutoff,
    )
    base_core["trajectory"] = traj_info["trajectory"]
    base_core["projected_total_spend"] = traj_info["total_spend"]
    base_core["projected_total_revenue"] = traj_info["total_revenue"]
    base_core["projected_total_gp"] = traj_info["total_gp"]
    base_core["projected_roas"] = traj_info["blended_roas"]
    return base_core


# ---------------------------------------------------------------- Empirical Audience Multipliers

def _build_audience_stats(store: dict[str, Any]) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """Compute empirical shrunk ROAS multipliers & UI options for audience/gender/age/placements <= cutoff_date."""
    ads = [e for e in (store.get("entities") or []) if e.get("level") == "ad" and _safe_float(e.get("spend")) > 0]
    tot_spend = sum(_safe_float(a.get("spend")) for a in ads)
    tot_rev = sum(_safe_float(a.get("revenue")) for a in ads)
    hist_roas = (tot_rev / tot_spend) if tot_spend > 0 else _safe_float((store.get("meta") or {}).get("baseline_roas"), 2.5)
    prior_spend = max(5000.0, 0.015 * tot_spend)

    dim_buckets: dict[str, dict[str, dict[str, float]]] = {
        "audience_type": defaultdict(lambda: {"spend": 0.0, "rev": 0.0, "ads": 0.0}),
        "gender_target": defaultdict(lambda: {"spend": 0.0, "rev": 0.0, "ads": 0.0}),
        "age_range": defaultdict(lambda: {"spend": 0.0, "rev": 0.0, "ads": 0.0}),
        "placements": defaultdict(lambda: {"spend": 0.0, "rev": 0.0, "ads": 0.0}),
    }

    for a in ads:
        sp = _safe_float(a.get("spend"))
        rv = _safe_float(a.get("revenue"))
        attrs = a.get("attrs") or {}
        vals = {
            "audience_type": _clean_str(a.get("audience_type") or attrs.get("audience_type")).lower() or "broad",
            "gender_target": _norm_gender(attrs.get("gender_target"))[1],
            "age_range": _parse_age_bounds(attrs.get("age_range"))[2],
            "placements": _placements_mode(attrs.get("placements")),
        }
        for dim, v in vals.items():
            b = dim_buckets[dim][v]
            b["spend"] += sp
            b["rev"] += rv
            b["ads"] += 1.0

    multipliers: dict[str, dict[str, dict[str, Any]]] = {}
    options: dict[str, list[dict[str, Any]]] = {}
    for dim, groups in dim_buckets.items():
        multipliers[dim] = {}
        opts = []
        for val, st in sorted(groups.items(), key=lambda kv: (-kv[1]["spend"], kv[0])):
            sp = st["spend"]
            rv = st["rev"]
            emp_roas = (rv / sp) if sp > 0 else hist_roas
            shrunk = (rv + prior_spend * hist_roas) / (sp + prior_spend)
            mult = float(np.clip(shrunk / max(hist_roas, 0.25), DEMO_MULT_MIN, DEMO_MULT_MAX))
            entry = {
                "value": val,
                "label": _humanize(val) if dim != "age_range" else val,
                "ad_count": int(st["ads"]),
                "spend": round(sp, 2),
                "roas": round(emp_roas, 3),
                "multiplier": round(mult, 3),
            }
            multipliers[dim][val] = entry
            opts.append(entry)
        options[dim] = opts

    # Ensure UI has helpful standard preset choices even if warehouse used wide bands
    seen_ages = {o["value"] for o in options["age_range"]}
    for std_age in ("18-65", "25-54", "25-44", "35-44", "35-54", "45-64"):
        if std_age not in seen_ages:
            options["age_range"].append({
                "value": std_age, "label": std_age, "ad_count": 0, "spend": 0.0,
                "roas": round(hist_roas, 3), "multiplier": 1.0,
            })
    seen_genders = {o["value"] for o in options["gender_target"]}
    for std_g in ("women only", "all genders", "men only"):
        if std_g not in seen_genders:
            options["gender_target"].append({
                "value": std_g, "label": _humanize(std_g), "ad_count": 0, "spend": 0.0,
                "roas": round(hist_roas, 3), "multiplier": 1.0,
            })

    return multipliers, options


def _lookup_dim_multiplier(
    mults: dict[str, dict[str, dict[str, Any]]],
    dim: str,
    raw_value: Any,
) -> float:
    table = mults.get(dim) or {}
    if not table:
        return 1.0
    if dim == "gender_target":
        key = _norm_gender(raw_value)[1]
    elif dim == "audience_type":
        key = _norm_audience(raw_value)
    elif dim == "age_range":
        key = _parse_age_bounds(raw_value)[2]
    elif dim == "placements":
        key = _placements_mode(raw_value)
    else:
        key = _clean_str(raw_value).lower()

    if key in table:
        return _safe_float(table[key].get("multiplier"), 1.0)
    # Soft fallback for audience_type variants (e.g. "lookalike (suggested)" -> "lookalike")
    if dim == "audience_type":
        base_key = _PRESET_MAP.get(key, key)
        if base_key in table:
            return _safe_float(table[base_key].get("multiplier"), 1.0)
    # Soft fallback for age_range: pick the empirical band with highest age-span overlap
    if dim == "age_range":
        lo, hi, _ = _parse_age_bounds(key)
        best_m, best_ov = 1.0, -1.0
        for k, entry in table.items():
            if entry.get("ad_count", 0) <= 0:
                continue
            klo, khi, _ = _parse_age_bounds(k)
            ov = max(0, min(hi, khi) - max(lo, klo)) / max(1, max(hi, khi) - min(lo, klo))
            if ov > best_ov:
                best_ov = ov
                best_m = _safe_float(entry.get("multiplier"), 1.0)
        return best_m
    return 1.0


def _compute_override_multiplier(
    mults: dict[str, dict[str, dict[str, Any]]],
    base_cfg: dict[str, Any],
    eff_cfg: dict[str, Any],
    *,
    is_custom: bool = False,
) -> float:
    """Compute realistic empirical demographic/audience multiplier clamped to [0.75, 1.35]."""
    ratio = 1.0
    dims = (
        ("audience_type", "audience_type"),
        ("gender_target", "gender_target"),
        ("age_range", "age_range"),
        ("placements", "placements"),
    )
    for dim, field in dims:
        m_new = _lookup_dim_multiplier(mults, dim, eff_cfg.get(field))
        if is_custom:
            # Blend each dimension gently so multiplying 4 dims doesn't saturate bounds prematurely
            ratio *= (m_new ** 0.65)
        else:
            m_old = _lookup_dim_multiplier(mults, dim, base_cfg.get(field))
            if abs(m_new - m_old) > 1e-6:
                ratio *= (m_new / max(m_old, 0.25))
    return float(np.clip(ratio, DEMO_MULT_MIN, DEMO_MULT_MAX))


# ---------------------------------------------------------------- Multi-Source Proposal Mining (T16.1)

def _mine_vector_opportunities(
    store: dict[str, Any],
    baseline: dict[str, Any],
    max_items: int = 4,
) -> list[dict[str, Any]]:
    """Deterministically mine high-ROAS, under-allocated creative x audience pockets from store entities."""
    ads = [e for e in (store.get("entities") or []) if e.get("level") == "ad" and _safe_float(e.get("spend")) > 0]
    if not ads:
        return []

    be = _safe_float(baseline.get("breakeven_roas"), 2.5)
    base_roas = _safe_float(baseline.get("baseline_roas"), be)
    live_daily_spend = max(500.0, _safe_float(baseline.get("live_daily_spend"), 5000.0))
    tot_hist_spend = sum(_safe_float(a.get("spend")) for a in ads)
    min_pocket_spend = max(1500.0, min(15000.0, 0.0015 * tot_hist_spend))

    # Group ads by (angle_or_format, format, audience_type, gender_target, age_range)
    groups: dict[tuple[str, str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for a in ads:
        attrs = a.get("attrs") or {}
        fmt = _norm_format(a.get("format") or attrs.get("format"))
        raw_angle = _clean_str(attrs.get("el_angle")).lower()
        angle_key = raw_angle if (raw_angle and raw_angle not in ("other", "unknown", "none")) else fmt
        aud = _clean_str(a.get("audience_type") or attrs.get("audience_type")).lower() or "broad"
        gender_lbl = _norm_gender(attrs.get("gender_target"))[1]
        age_lbl = _parse_age_bounds(attrs.get("age_range"))[2]
        groups[(angle_key, fmt, aud, gender_lbl, age_lbl)].append(a)

    # Build robust (winsorized) pocket stats so single extreme outlier ads cannot inflate a pocket
    roas_cap = max(8.0, 2.2 * max(base_roas, be))
    candidates: list[dict[str, Any]] = []
    for (angle_key, fmt, aud, gender_lbl, age_lbl), pocket_ads in groups.items():
        if len(pocket_ads) < 3:
            continue
        sp = sum(_safe_float(x.get("spend")) for x in pocket_ads)
        if sp < min_pocket_spend:
            continue
        rv = sum(min(_safe_float(x.get("revenue")), roas_cap * _safe_float(x.get("spend"))) for x in pocket_ads)
        emp_roas = rv / sp if sp > 0 else 0.0
        if emp_roas <= 0.1:
            continue

        live_pocket_daily = sum(_safe_float(x.get("recent_daily_spend")) for x in pocket_ads if x.get("is_live"))
        saturation = live_pocket_daily / live_daily_spend
        # High headroom when currently under-allocated relative to live spend
        headroom = float(np.clip(1.0 - min(0.85, saturation * 2.2), 0.15, 1.0))

        beats_be = emp_roas >= be
        beats_base = emp_roas > base_roas
        tier = 3 if (beats_be and beats_base) else (2 if beats_base else (1 if beats_be else 0))

        # Rank score rewards ROAS edge, low live saturation (headroom), and empirical volume
        roas_edge = emp_roas / max(base_roas, 0.25)
        score = roas_edge * (0.55 + 0.45 * headroom) * math.log1p(sp / 1000.0) * math.log1p(len(pocket_ads))

        # Determine dominant placements & funnel stage
        pl_counts: dict[str, int] = defaultdict(int)
        stage_counts: dict[str, int] = defaultdict(int)
        for x in pocket_ads:
            at = x.get("attrs") or {}
            pl_counts[_placements_mode(at.get("placements"))] += 1
            stage_counts[_infer_funnel_stage(aud, x.get("funnel_stage") or "TOF")] += 1
        dom_stage = max(stage_counts.items(), key=lambda kv: kv[1])[0]
        dom_pl_mode = max(pl_counts.items(), key=lambda kv: kv[1])[0]

        candidates.append({
            "tier": tier,
            "score": score,
            "angle_key": angle_key,
            "fmt": fmt,
            "aud": aud,
            "aud_norm": _PRESET_MAP.get(aud, "broad"),
            "gender_lbl": gender_lbl,
            "age_lbl": age_lbl,
            "stage": dom_stage,
            "pl_mode": dom_pl_mode,
            "emp_roas": emp_roas,
            "spend": sp,
            "live_pocket_daily": live_pocket_daily,
            "saturation": saturation,
            "headroom": headroom,
            "ads": pocket_ads,
        })

    # Relaxation for tiny test workspaces with <3 ads per pocket
    if not candidates:
        for (angle_key, fmt, aud, gender_lbl, age_lbl), pocket_ads in groups.items():
            sp = sum(_safe_float(x.get("spend")) for x in pocket_ads)
            rv = sum(_safe_float(x.get("revenue")) for x in pocket_ads)
            if sp <= 0:
                continue
            emp_roas = rv / sp
            candidates.append({
                "tier": 2 if emp_roas > base_roas else 0,
                "score": emp_roas * math.log1p(sp),
                "angle_key": angle_key,
                "fmt": fmt,
                "aud": aud,
                "aud_norm": _PRESET_MAP.get(aud, "broad"),
                "gender_lbl": gender_lbl,
                "age_lbl": age_lbl,
                "stage": _infer_funnel_stage(aud),
                "pl_mode": "manual",
                "emp_roas": emp_roas,
                "spend": sp,
                "live_pocket_daily": 0.0,
                "saturation": 0.0,
                "headroom": 1.0,
                "ads": pocket_ads,
            })

    candidates.sort(key=lambda c: (-c["tier"], -c["score"], -c["emp_roas"], c["angle_key"]))

    selected: list[dict[str, Any]] = []
    seen_combos: set[tuple[str, str]] = set()
    aud_counts: dict[str, int] = defaultdict(int)

    for c in candidates:
        if len(selected) >= max_items:
            break
        combo = (c["angle_key"], c["aud_norm"])
        if combo in seen_combos:
            continue
        # Keep the slate diverse: at most 2 retargeting pockets so prospecting/TOF headroom also surfaces
        if c["aud_norm"] == "retargeting" and aud_counts["retargeting"] >= 2:
            continue
        seen_combos.add(combo)
        aud_counts[c["aud_norm"]] += 1
        selected.append(c)

    # Backfill if diversity cap left slots empty
    if len(selected) < max_items:
        for c in candidates:
            if len(selected) >= max_items:
                break
            if c in selected:
                continue
            selected.append(c)

    proposals: list[dict[str, Any]] = []
    for idx, c in enumerate(selected, start=1):
        fmt = c["fmt"]
        fmt_lbl = _FORMAT_LABELS.get(fmt, _humanize(fmt))
        angle_lbl = _humanize(c["angle_key"]) if c["angle_key"] != fmt else f"{fmt_lbl} Core"
        aud_lbl = _humanize(c["aud"])
        gender_short, gender_lbl = _norm_gender(c["gender_lbl"])
        gender_disp = "Women" if gender_short == "women" else ("Men" if gender_short == "men" else "All Genders")

        if c["angle_key"] != fmt:
            title = f"{angle_lbl} {fmt_lbl} · {aud_lbl} ({gender_disp} {c['age_lbl']})"
        else:
            title = f"{aud_lbl} {fmt_lbl} Scale · {gender_disp} {c['age_lbl']}"

        # Recommended budget: 10%-20% of live daily spend (BOF/retargeting more conservative: 10%-14%)
        if c["stage"] == "BOF":
            share = 0.10 + 0.04 * c["headroom"]
        else:
            share = 0.12 + 0.08 * c["headroom"]
        rec_budget = _round_nice_budget(live_daily_spend * share)

        sat_pct = round(100.0 * c["saturation"], 1)
        why = (
            f"{len(c['ads'])} historical ads in this {angle_lbl.lower()} × {aud_lbl.lower()} pocket delivered "
            f"{c['emp_roas']:.2f}x ROAS (vs {base_roas:.2f}x account baseline) with only {sat_pct:.1f}% of current live spend."
        )

        pocket_sorted = sorted(c["ads"], key=lambda x: (-_safe_float(x.get("roas")), -_safe_float(x.get("spend"))))
        proposals.append({
            "proposal_id": _stable_id("opp", f"{c['angle_key']}|{fmt}|{c['aud']}|{gender_lbl}|{c['age_lbl']}"),
            "title": title,
            "source": "vector_opportunity",
            "source_label": "Vector Opportunity",
            "creative_angle": angle_lbl,
            "format": fmt,
            "format_mix": _FORMAT_MIX_DESC.get(fmt, fmt_lbl),
            "funnel_stage": c["stage"],
            "target_audience": aud_lbl,
            "audience_type": c["aud"],
            "age_range": c["age_lbl"],
            "gender": gender_short,
            "gender_target": gender_lbl,
            "placements": _norm_placements_list(c["pl_mode"], fmt),
            "placements_mode": c["pl_mode"],
            "enhancements_off": True,
            "budget_level": "CBO",
            "recommended_daily_budget": rec_budget,
            "budget_share_pct": round(100.0 * rec_budget / live_daily_spend, 1),
            "why": why,
            "hook": "",
            "pocket_stats": {
                "ad_count": len(c["ads"]),
                "spend": round(c["spend"], 2),
                "empirical_roas": round(c["emp_roas"], 3),
                "live_daily_spend": round(c["live_pocket_daily"], 2),
                "live_saturation_pct": sat_pct,
                "headroom_score": round(c["headroom"], 3),
            },
            "_pocket_ad_ids": [str(a["entity_id"]) for a in pocket_sorted],
            "_raw_angle": c["angle_key"],
        })

    return proposals


def _load_saved_studio_proposals(
    root: Path,
    baseline: dict[str, Any],
    max_items: int = 2,
) -> list[dict[str, Any]]:
    """Safely read cached Creative Studio campaigns from disk (zero LLM calls)."""
    candidates_paths = [
        root / "outputs/creative_studio/campaigns.json",
        root / "outputs/studio/campaigns.json",
    ]
    studio_dir = root / "outputs/studio"
    if studio_dir.exists() and studio_dir.is_dir():
        for p in sorted(studio_dir.glob("*.json")):
            if p not in candidates_paths:
                candidates_paths.append(p)

    live_daily_spend = max(500.0, _safe_float(baseline.get("live_daily_spend"), 5000.0))
    raw_items: list[dict[str, Any]] = []
    for p in candidates_paths:
        if not p.exists():
            continue
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        camps = doc.get("campaigns") if isinstance(doc, dict) else (doc if isinstance(doc, list) else [])
        if isinstance(camps, list):
            for c in camps:
                if isinstance(c, dict) and _clean_str(c.get("status")).lower() not in ("dismissed", "archived"):
                    raw_items.append(c)
        if raw_items:
            break

    if not raw_items:
        return []

    raw_items.sort(key=lambda c: (_safe_float(c.get("rank"), 999.0), _clean_str(c.get("id"))))

    proposals: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    for c in raw_items:
        if len(proposals) >= max_items:
            break
        fmt = _norm_format(c.get("format_kind") or c.get("format"))
        aud = _norm_audience(c.get("audience_preset") or c.get("audience_type"))
        key = (fmt, aud)
        if key in seen_keys and len(raw_items) > max_items:
            continue
        seen_keys.add(key)

        avatar = c.get("avatar") if isinstance(c.get("avatar"), dict) else {}
        gender_short, gender_lbl = _norm_gender(avatar.get("gender") or c.get("gender"))
        _, _, age_lbl = _parse_age_bounds(avatar.get("age_range") or c.get("age_range") or "25-54")
        stage = _infer_funnel_stage(aud, _clean_str(c.get("stage")) or "TOF")
        rec_budget = _safe_float(c.get("daily_budget"), 0.0)
        if rec_budget <= 0:
            rec_budget = _round_nice_budget(live_daily_spend * 0.15)
        else:
            rec_budget = _round_nice_budget(rec_budget)

        cid = _clean_str(c.get("id")) or _stable_id("studio", _clean_str(c.get("title")))
        title = _clean_str(c.get("title")) or "Creative Studio Proposal"
        angle = _clean_str(c.get("angle")) or _clean_str(c.get("strategy_track")) or "Creative Concept"
        ref_ids = [
            _clean_str(r.get("ad_id"))
            for r in (c.get("reference_creatives") or [])
            if isinstance(r, dict) and _clean_str(r.get("ad_id"))
        ]

        proposals.append({
            "proposal_id": f"studio-{cid}" if not cid.lower().startswith("studio") else cid,
            "title": title,
            "source": "creative_studio",
            "source_label": "Creative Studio",
            "creative_angle": angle,
            "format": fmt,
            "format_mix": _clean_str(c.get("format")) or _FORMAT_MIX_DESC.get(fmt, _humanize(fmt)),
            "funnel_stage": stage,
            "target_audience": _humanize(aud),
            "audience_type": aud,
            "age_range": age_lbl,
            "gender": gender_short,
            "gender_target": gender_lbl,
            "placements": _norm_placements_list(c.get("placements"), fmt),
            "placements_mode": _placements_mode(c.get("placements")),
            "enhancements_off": True,
            "budget_level": _clean_str(c.get("budget_level")).upper() or "CBO",
            "recommended_daily_budget": rec_budget,
            "budget_share_pct": round(100.0 * rec_budget / live_daily_spend, 1),
            "why": _clean_str(c.get("why_it_will_win")) or _clean_str(c.get("one_line_hook")) or "Saved Creative Studio concept.",
            "hook": _clean_str(c.get("one_line_hook")),
            "strategy_track": _clean_str(c.get("strategy_track")),
            "_pocket_ad_ids": ref_ids,
            "_raw_angle": angle.lower(),
        })
    return proposals


def _load_saved_plan_next_proposals(
    root: Path,
    baseline: dict[str, Any],
    max_items: int = 1,
) -> list[dict[str, Any]]:
    """Safely read cached Plan Next blueprints from outputs/plan_next/ if present (zero LLM calls)."""
    pn_dir = root / "outputs/plan_next"
    if not pn_dir.exists() or not pn_dir.is_dir():
        return []

    live_daily_spend = max(500.0, _safe_float(baseline.get("live_daily_spend"), 5000.0))
    raw_bps: list[dict[str, Any]] = []
    for p in sorted(pn_dir.glob("*.json")):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(doc, dict) and isinstance(doc.get("blueprints"), list):
            raw_bps.extend(b for b in doc["blueprints"] if isinstance(b, dict))
        elif isinstance(doc, list):
            raw_bps.extend(b for b in doc if isinstance(b, dict))
        if raw_bps:
            break

    proposals: list[dict[str, Any]] = []
    for bp in raw_bps[:max_items]:
        lp = bp.get("launch_payload") if isinstance(bp.get("launch_payload"), dict) else {}
        camp = lp.get("campaign") if isinstance(lp.get("campaign"), dict) else {}
        adsets = lp.get("adsets") if isinstance(lp.get("adsets"), list) and lp["adsets"] else [{}]
        a0 = adsets[0] if isinstance(adsets[0], dict) else {}

        aud = _norm_audience(a0.get("preset") or bp.get("audience"))
        fmt = _norm_format(bp.get("creative_spec") or bp.get("title"))
        gender_short, gender_lbl = _norm_gender(a0.get("gender") or "women")
        age_min = int(_safe_float(a0.get("age_min"), 25))
        age_max = int(_safe_float(a0.get("age_max"), 65))
        age_lbl = f"{max(18, age_min)}-{min(65, max(age_min, age_max))}"
        rec_budget = _round_nice_budget(
            _safe_float(bp.get("daily_budget") or camp.get("daily_budget"), live_daily_spend * 0.15)
        )
        bid = _clean_str(bp.get("id")) or _stable_id("plan", _clean_str(bp.get("title")))

        proposals.append({
            "proposal_id": f"plan-{bid}" if not bid.lower().startswith("plan") else bid,
            "title": _clean_str(bp.get("title")) or "Plan Next Blueprint",
            "source": "plan_next",
            "source_label": "Plan Next",
            "creative_angle": _clean_str(bp.get("tag")) or _clean_str(bp.get("creative_spec")) or "Account Blueprint",
            "format": fmt,
            "format_mix": _clean_str(bp.get("creative_spec")) or _FORMAT_MIX_DESC.get(fmt, _humanize(fmt)),
            "funnel_stage": _infer_funnel_stage(aud, _clean_str(camp.get("stage")) or "TOF"),
            "target_audience": _clean_str(bp.get("audience")) or _humanize(aud),
            "audience_type": aud,
            "age_range": age_lbl,
            "gender": gender_short,
            "gender_target": gender_lbl,
            "placements": _norm_placements_list(bp.get("placements"), fmt),
            "placements_mode": _placements_mode(bp.get("placements")),
            "enhancements_off": True,
            "budget_level": _clean_str(camp.get("budget_level")).upper() or "CBO",
            "recommended_daily_budget": rec_budget,
            "budget_share_pct": round(100.0 * rec_budget / live_daily_spend, 1),
            "why": _clean_str(bp.get("why")) or "Saved Plan Next campaign blueprint.",
            "hook": _clean_str(lp.get("prompt")),
            "_pocket_ad_ids": [],
            "_raw_angle": _clean_str(bp.get("tag")).lower(),
        })
    return proposals


def _collect_raw_proposals(
    root: Path,
    store: dict[str, Any],
    baseline: dict[str, Any],
) -> list[dict[str, Any]]:
    opps = _mine_vector_opportunities(store, baseline, max_items=4)
    studio = _load_saved_studio_proposals(root, baseline, max_items=2)
    plan = _load_saved_plan_next_proposals(root, baseline, max_items=1)
    # Assemble 4-6 proposals (up to 4 opportunity + up to 2 saved studio/plan_next)
    saved = (studio + plan)[:2]
    return opps[:4] + saved


# ---------------------------------------------------------------- Simulation Core (T16.2)

def _run_horizon_curve(
    *,
    r_start: float,
    decay_lambda: float,
    elasticity_b: float,
    ref_daily_spend: float,
    daily_budget: float,
    horizon_days: int,
    breakeven_roas: float,
    cutoff_date: str,
    low_ratio: float,
    high_ratio: float,
    baseline_sim: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Simulate a daily trajectory and aggregate KPIs for a single budget & horizon."""
    h = max(1, min(180, int(horizon_days)))
    budget = max(1.0, float(daily_budget))
    sp_ratio = float(np.clip(budget / max(ref_daily_spend, 100.0), 0.25, 4.0))
    scale_mult = sp_ratio ** (elasticity_b - 1.0)
    cut_dt = date.fromisoformat(cutoff_date[:10])
    base_traj = baseline_sim["trajectory"]

    traj: list[dict[str, Any]] = []
    tot_spend = 0.0
    tot_rev = 0.0
    tot_gp = 0.0
    cum_gp = 0.0
    payback_day: int | None = None

    for d in range(1, h + 1):
        dt_str = (cut_dt + timedelta(days=d)).isoformat()
        ramp = LEARNING_RAMP[d - 1] if d <= len(LEARNING_RAMP) else 1.0
        roas_d = max(0.05, r_start * scale_mult * ramp * math.exp(-decay_lambda * (d - 1)))
        # Uncertainty widens modestly with forecast horizon
        spread_grow = 1.0 + 0.08 * math.sqrt(max(0, d - 1) / 30.0)
        p20_d = max(0.05, roas_d * max(0.45, 1.0 - (1.0 - low_ratio) * spread_grow))
        p80_d = roas_d * min(1.85, 1.0 + (high_ratio - 1.0) * spread_grow)

        rev_d = budget * roas_d
        gp_d = rev_d / breakeven_roas - budget
        tot_spend += budget
        tot_rev += rev_d
        tot_gp += gp_d
        cum_gp += gp_d
        if payback_day is None and cum_gp >= 0.0:
            payback_day = d

        bday = base_traj[d - 1] if (d - 1) < len(base_traj) else {
            "roas": baseline_sim["blended_roas"],
            "revenue": budget * baseline_sim["blended_roas"],
            "gp": budget * baseline_sim["blended_roas"] / breakeven_roas - budget,
        }
        traj.append({
            "day": d,
            "date": dt_str,
            "spend": round(budget, 2),
            "roas": round(roas_d, 3),
            "revenue": round(rev_d, 2),
            "gp": round(gp_d, 2),
            "roas_p20": round(p20_d, 3),
            "roas_p80": round(p80_d, 3),
            "baseline_roas": bday["roas"],
            "baseline_revenue": bday["revenue"],
            "baseline_gp": bday["gp"],
        })

    pred_roas = (tot_rev / tot_spend) if tot_spend > 0 else r_start
    base_roas = baseline_sim["blended_roas"]
    roas_lift_pct = 100.0 * (pred_roas - base_roas) / max(base_roas, 0.05)
    extra_gp = tot_gp - baseline_sim["total_gp"]

    return traj, {
        "pred_roas": round(pred_roas, 3),
        "baseline_roas": round(base_roas, 3),
        "roas_lift_pct": round(roas_lift_pct, 1),
        "total_spend": round(tot_spend, 2),
        "total_revenue": round(tot_rev, 2),
        "total_gp": round(tot_gp, 2),
        "baseline_total_revenue": baseline_sim["total_revenue"],
        "baseline_total_gp": baseline_sim["total_gp"],
        "extra_gp": round(extra_gp, 2),
        "payback_day": payback_day,
    }


def _build_launch_blueprint(prop: dict[str, Any], daily_budget: float) -> dict[str, Any]:
    """Build a pre-fill blueprint compatible with Launch Studio (sessionStorage['aib-launch-blueprint'])."""
    aud_norm = _norm_audience(prop.get("audience_type"))
    preset = _PRESET_MAP.get(aud_norm, "broad")
    gender_short, _ = _norm_gender(prop.get("gender") or prop.get("gender_target"))
    age_min, age_max, age_lbl = _parse_age_bounds(prop.get("age_range"))
    placements = _norm_placements_list(prop.get("placements"), _norm_format(prop.get("format")))
    title = _clean_str(prop.get("title")) or "Proposed Campaign"
    angle = _clean_str(prop.get("creative_angle")) or "Core"
    fmt_mix = _clean_str(prop.get("format_mix")) or _humanize(_norm_format(prop.get("format")))
    stage = _infer_funnel_stage(aud_norm, _clean_str(prop.get("funnel_stage")) or "TOF")
    budget_int = int(round(max(100.0, daily_budget)))

    prompt = (
        f"Launch {stage} {fmt_mix} campaign with {angle} angle targeting "
        f"{_humanize(aud_norm)} ({gender_short}, {age_lbl}) on {', '.join(placements[:3])} "
        f"at {budget_int}/day CBO with Meta enhancements OFF"
    )
    return {
        "title": title,
        "prompt": prompt,
        "campaign": {
            "name": title[:48],
            "stage": stage,
            "budget_level": _clean_str(prop.get("budget_level")).upper() or "CBO",
            "daily_budget": budget_int,
        },
        "adsets": [
            {
                "name": f"{_humanize(preset)} - {gender_short.capitalize()} {age_lbl}"[:48],
                "preset": preset,
                "gender": gender_short,
                "age_min": age_min,
                "age_max": age_max,
                "placements": placements,
            }
        ],
        "enhancements_off": True,
        "source": prop.get("source") or "vector_opportunity",
        "proposal_id": prop.get("proposal_id") or "",
    }


def simulate_proposal_dict(
    root: str | Path,
    store: dict[str, Any],
    baseline: dict[str, Any],
    proposal: dict[str, Any],
    *,
    audience_multipliers: dict[str, dict[str, dict[str, Any]]] | None = None,
    daily_budget: float | None = None,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    demo_multiplier: float = 1.0,
    allow_api: bool = True,
) -> dict[str, Any]:
    """Simulate trajectory, 5 budget tiers, 3D coords, evidence ads, and launch blueprint for one proposal."""
    root = Path(root)
    cutoff = _clean_str(baseline.get("cutoff_date") or (store.get("meta") or {}).get("cutoff_date")) or date.today().isoformat()
    be = max(0.1, _safe_float(baseline.get("breakeven_roas"), 2.5))
    base_roas = max(0.05, _safe_float(baseline.get("baseline_roas"), be))
    live_daily_spend = max(500.0, _safe_float(baseline.get("live_daily_spend"), 5000.0))

    fmt = _norm_format(proposal.get("format") or proposal.get("format_mix"))
    aud = _norm_audience(proposal.get("audience_type"))
    gender_short, gender_lbl = _norm_gender(proposal.get("gender") or proposal.get("gender_target"))
    _, _, age_lbl = _parse_age_bounds(proposal.get("age_range"))
    placements = _norm_placements_list(proposal.get("placements"), fmt)
    stage = _infer_funnel_stage(aud, _clean_str(proposal.get("funnel_stage")) or "TOF")

    rec_budget = _round_nice_budget(
        _safe_float(proposal.get("recommended_daily_budget"), live_daily_spend * 0.15)
    )
    eff_budget = max(100.0, float(daily_budget) if (daily_budget is not None and daily_budget > 0) else rec_budget)
    h = max(1, min(365, int(horizon_days or DEFAULT_HORIZON_DAYS)))

    # 1) Encode synthetic semantic query vector v_sem
    sem_parts = [
        f"format: {fmt}",
        f"funnel: {stage}",
        f"audience: {aud}",
        f"gender: {gender_lbl}",
        f"age: {age_lbl}",
        f"placements: {', '.join(placements)}",
        f"angle: {_clean_str(proposal.get('creative_angle'))}",
        f"title: {_clean_str(proposal.get('title'))}",
    ]
    if _clean_str(proposal.get("hook")):
        sem_parts.append(f"hook: {_clean_str(proposal.get('hook'))}")
    sem_text = " | ".join(p for p in sem_parts if not p.endswith(": "))

    attrs = {
        "format": fmt,
        "funnel_stage": stage,
        "audience_type": aud,
        "gender_target": gender_lbl,
        "age_range": age_lbl,
        "placements": _placements_mode(placements),
        "el_angle": _clean_str(proposal.get("_raw_angle") or proposal.get("creative_angle")).lower().replace(" ", "_"),
        "video_band": "10_18s" if fmt == "video" else "static",
    }
    v_sem = encode_semantic_query(root, sem_text, attrs, store["basis"], allow_api=allow_api)

    # 2) Query vector neighbors & align with empirical pocket / reference ads
    nbr_res = query_neighbors(store, query_v_sem=v_sem, space="sem", limit=18, min_active_days=3, target_level="ad")
    neighbors = nbr_res.get("neighbors") or []

    entities = store.get("entities") or []
    idx_map = store.get("index") or {}
    pocket_ids = [str(aid) for aid in (proposal.get("_pocket_ad_ids") or []) if ("ad", str(aid)) in idx_map]
    pocket_ents = [entities[idx_map[("ad", aid)]] for aid in pocket_ids]

    # Weight neighbors with soft alignment boost for matching audience & format, winsorizing outlier ROAS
    aud_preset = _PRESET_MAP.get(aud, "broad")
    roas_cap = max(8.0, 2.2 * max(base_roas, be))
    w_nbrs: list[tuple[float, dict[str, Any]]] = []
    for n in neighbors:
        n_aud = _PRESET_MAP.get(_norm_audience(n.get("audience_type")), "broad")
        n_fmt = _norm_format(n.get("format"))
        sim = max(0.05, _safe_float(n.get("similarity"), 0.2) + 0.15)
        aud_boost = 1.45 if n_aud == aud_preset else 0.75
        fmt_boost = 1.25 if n_fmt == fmt else 0.88
        vol_w = math.sqrt(max(100.0, _safe_float(n.get("spend"))))
        w_nbrs.append((sim * aud_boost * fmt_boost * vol_w, n))

    if w_nbrs:
        ws = np.array([w for w, _ in w_nbrs], dtype=np.float64)
        ws = ws / ws.sum()
        roas_arr = np.array(
            [float(np.clip(_safe_float(n.get("roas"), base_roas), 0.1, roas_cap)) for _, n in w_nbrs],
            dtype=np.float64,
        )
        lam_arr = np.array(
            [float(np.clip(_safe_float(n.get("decay_lambda"), 0.007), 0.0, 0.035)) for _, n in w_nbrs],
            dtype=np.float64,
        )
        b_arr = np.array([_safe_float(n.get("elasticity_b"), baseline["baseline_elasticity_b"]) for _, n in w_nbrs], dtype=np.float64)
        nbr_roas = float(np.sum(ws * roas_arr))
        nbr_lam = float(np.sum(ws * lam_arr))
        nbr_b = float(np.sum(ws * b_arr))
        p20_n = float(np.percentile(roas_arr, 20))
        p50_n = max(0.1, float(np.percentile(roas_arr, 50)))
        p80_n = float(np.percentile(roas_arr, 80))
    else:
        nbr_roas = base_roas
        nbr_lam = _safe_float(baseline.get("baseline_decay_lambda"), 0.006)
        nbr_b = _safe_float(baseline.get("baseline_elasticity_b"), 0.82)
        p20_n, p50_n, p80_n = 0.78 * base_roas, base_roas, 1.24 * base_roas

    # Blend empirical pocket stats (if mined from a real pocket or backed by reference ads)
    is_opp = proposal.get("source") == "vector_opportunity"
    if pocket_ents:
        p_sp = sum(_safe_float(e.get("spend")) for e in pocket_ents)
        p_rv = sum(min(_safe_float(e.get("revenue")), roas_cap * _safe_float(e.get("spend"))) for e in pocket_ents)
        p_roas_raw = (p_rv / p_sp) if p_sp > 0 else nbr_roas
        # Bayesian shrinkage of empirical pocket ROAS toward baseline for honest forecasts
        shrink_prior = max(12000.0, 0.003 * max(1.0, sum(_safe_float(e.get("spend")) for e in entities if e.get("level") == "ad")))
        p_roas = (p_rv + shrink_prior * base_roas) / (p_sp + shrink_prior)
        pw = np.array([max(1.0, _safe_float(e.get("spend"))) for e in pocket_ents], dtype=np.float64)
        pw = pw / pw.sum()
        p_lam = float(np.sum(pw * np.array([float(np.clip(_safe_float(e.get("decay_lambda"), 0.007), 0.0, 0.035)) for e in pocket_ents])))
        p_b = float(np.sum(pw * np.array([_safe_float(e.get("elasticity_b"), nbr_b) for e in pocket_ents])))
        w_pocket = 0.72 if is_opp else min(0.45, 0.15 * len(pocket_ents))
        r_blended = w_pocket * p_roas + (1.0 - w_pocket) * nbr_roas
        lam_blended = w_pocket * p_lam + (1.0 - w_pocket) * nbr_lam
        b_blended = w_pocket * p_b + (1.0 - w_pocket) * nbr_b
        # Also include pocket dispersion in confidence bands
        p_roas_vals = np.array(
            [float(np.clip(_safe_float(e.get("roas"), p_roas_raw), 0.1, roas_cap)) for e in pocket_ents],
            dtype=np.float64,
        )
        if len(p_roas_vals) >= 3:
            p20_n = 0.5 * p20_n + 0.5 * float(np.percentile(p_roas_vals, 20))
            p50_n = max(0.1, 0.5 * p50_n + 0.5 * float(np.percentile(p_roas_vals, 50)))
            p80_n = 0.5 * p80_n + 0.5 * float(np.percentile(p_roas_vals, 80))
    else:
        r_blended = nbr_roas
        lam_blended = nbr_lam
        b_blended = nbr_b
        # For non-opportunity proposals (studio / plan_next / custom), apply empirical audience multiplier
        if audience_multipliers and proposal.get("source") in ("creative_studio", "plan_next"):
            aud_m = _lookup_dim_multiplier(audience_multipliers, "audience_type", aud)
            gen_m = _lookup_dim_multiplier(audience_multipliers, "gender_target", gender_lbl)
            r_blended *= float(np.clip((aud_m * gen_m) ** 0.55, DEMO_MULT_MIN, DEMO_MULT_MAX))

    # Apply demographic/audience override multiplier (clamped [0.75, 1.35])
    eff_demo_mult = float(np.clip(demo_multiplier, DEMO_MULT_MIN, DEMO_MULT_MAX))
    r_start = float(np.clip(r_blended * eff_demo_mult, 0.10, roas_cap))
    # Multi-ad campaign rotates fresh hooks -> gentler campaign-level decay than single unrefreshed ad
    decay_lambda = float(np.clip(lam_blended * 0.50, 0.002, 0.018))
    base_b = _safe_float(baseline.get("baseline_elasticity_b"), 0.82)
    elasticity_b = float(np.clip(0.35 * b_blended + 0.65 * base_b, 0.72, 0.93))

    low_ratio = float(np.clip(p20_n / max(p50_n, 0.1), 0.62, 0.88))
    high_ratio = float(np.clip(p80_n / max(p50_n, 0.1), 1.12, 1.42))

    # Anchor reference daily spend at the proposal's recommended budget so 1.0x is the calibrated operating point
    ref_daily_spend = max(100.0, rec_budget)

    # 3) Apples-to-apples Account Baseline & Proposal trajectory at eff_budget over horizon_days
    base_sim = simulate_baseline_trajectory(
        baseline,
        daily_budget=eff_budget,
        horizon_days=h,
        cutoff_date=cutoff,
    )
    trajectory, kpis = _run_horizon_curve(
        r_start=r_start,
        decay_lambda=decay_lambda,
        elasticity_b=elasticity_b,
        ref_daily_spend=ref_daily_spend,
        daily_budget=eff_budget,
        horizon_days=h,
        breakeven_roas=be,
        cutoff_date=cutoff,
        low_ratio=low_ratio,
        high_ratio=high_ratio,
        baseline_sim=base_sim,
    )

    # 4) 5-tier budget sensitivity curve (0.5x, 1.0x, 1.5x, 2.0x, 3.0x of recommended daily budget)
    budget_tiers: list[dict[str, Any]] = []
    for mult in BUDGET_TIER_MULTIPLIERS:
        tier_b = _round_nice_budget(rec_budget * mult)
        tb_sim = simulate_baseline_trajectory(
            baseline,
            daily_budget=tier_b,
            horizon_days=h,
            cutoff_date=cutoff,
        )
        _, tk = _run_horizon_curve(
            r_start=r_start,
            decay_lambda=decay_lambda,
            elasticity_b=elasticity_b,
            ref_daily_spend=ref_daily_spend,
            daily_budget=tier_b,
            horizon_days=h,
            breakeven_roas=be,
            cutoff_date=cutoff,
            low_ratio=low_ratio,
            high_ratio=high_ratio,
            baseline_sim=tb_sim,
        )
        budget_tiers.append({
            "multiplier": mult,
            "label": f"{mult:.1f}x",
            "daily_budget": round(tier_b, 2),
            "pred_roas": tk["pred_roas"],
            "baseline_roas": tk["baseline_roas"],
            "roas_lift_pct": tk["roas_lift_pct"],
            "total_spend": tk["total_spend"],
            "total_revenue": tk["total_revenue"],
            "total_gp": tk["total_gp"],
            "baseline_total_gp": tk["baseline_total_gp"],
            "extra_gp_vs_baseline": tk["extra_gp"],
            "above_breakeven": bool(tk["pred_roas"] >= be),
        })

    # 5) Evidence ads (top 5 supporting historical ads: prioritize empirical pocket ads, then top semantic lookalikes)
    evidence_ads: list[dict[str, Any]] = []
    seen_eids: set[str] = set()
    v_sem_mat = store["vectors"]["v_sem"]
    v_perf_mat = store["vectors"]["v_perf"]

    def _append_evidence(ent: dict[str, Any], sim_val: float | None = None, match_tag: str = "lookalike") -> None:
        eid = str(ent.get("entity_id"))
        if not eid or eid in seen_eids:
            return
        seen_eids.add(eid)
        at = ent.get("attrs") or {}
        if sim_val is None and ("ad", eid) in idx_map:
            sim_val = float(v_sem_mat[idx_map[("ad", eid)]] @ v_sem)
        evidence_ads.append({
            "ad_id": eid,
            "ad_name": _clean_str(ent.get("entity_name")) or eid,
            "campaign_name": _clean_str(ent.get("campaign_name")),
            "format": _clean_str(ent.get("format")),
            "audience_type": _clean_str(ent.get("audience_type")),
            "age_range": _clean_str(at.get("age_range")),
            "gender_target": _clean_str(at.get("gender_target")),
            "angle": _clean_str(at.get("el_angle")),
            "roas": round(_safe_float(ent.get("roas")), 3),
            "spend": round(_safe_float(ent.get("spend")), 2),
            "revenue": round(_safe_float(ent.get("revenue")), 2),
            "active_days": int(ent.get("active_days") or 0),
            "bucket": _clean_str(ent.get("bucket")) or "steady_core",
            "similarity": round(_safe_float(sim_val, 0.5), 4),
            "match_type": match_tag,
            "thumbnail_url": _clean_str(at.get("thumbnail_url")),
        })

    for pe in sorted(pocket_ents, key=lambda x: (-_safe_float(x.get("spend")) * max(0.1, _safe_float(x.get("roas")))))[:5]:
        _append_evidence(pe, match_tag="pocket")
    for _, n in sorted(w_nbrs, key=lambda pair: -pair[0]):
        if len(evidence_ads) >= 5:
            break
        _append_evidence(n, sim_val=_safe_float(n.get("similarity")), match_tag="lookalike")
    evidence_ads = evidence_ads[:5]

    # 6) 3D coordinates in unified vector space (sem, perf, joint)
    basis = store.get("basis") or {}
    sem_xyz = project_with_basis(v_sem, basis["sem"]) if "sem" in basis else [0.0, 0.0, 0.0]
    ev_idxs = [idx_map[("ad", ev["ad_id"])] for ev in evidence_ads if ("ad", ev["ad_id"]) in idx_map]
    if ev_idxs and len(v_perf_mat) > 0:
        ev_w = np.array([max(1.0, _safe_float(entities[i].get("spend"))) for i in ev_idxs], dtype=np.float64)
        ev_w = ev_w / ev_w.sum()
        v_perf_est = _l2(np.sum(v_perf_mat[ev_idxs] * ev_w[:, None], axis=0))
        v_joint_est = _l2(np.concatenate([JOINT_WEIGHT_SEM * v_sem, JOINT_WEIGHT_PERF * v_perf_est]))
        perf_xyz = project_with_basis(v_perf_est, basis["perf"]) if "perf" in basis else [0.0, 0.0, 0.0]
        joint_xyz = project_with_basis(v_joint_est, basis["joint"]) if "joint" in basis else [0.0, 0.0, 0.0]
    else:
        perf_xyz = [0.0, 0.0, 0.0]
        joint_xyz = sem_xyz

    # 7) Confidence label based on backing sample size, spend, and dispersion
    n_support = len(pocket_ents) if is_opp else len(evidence_ads)
    support_spend = sum(_safe_float(e.get("spend")) for e in (pocket_ents or evidence_ads))
    dispersion = high_ratio - low_ratio
    if n_support >= 8 and support_spend >= 100000 and dispersion <= 0.65:
        conf_label, conf_score = "High", 0.84
    elif n_support >= 3 and support_spend >= 20000:
        conf_label, conf_score = "Medium", 0.68
    else:
        conf_label, conf_score = "Low", 0.48

    bucket = _classify_proposal_bucket(kpis["pred_roas"], be, decay_lambda)
    summary = {
        **kpis,
        "bucket": bucket,
        "confidence_label": conf_label,
        "confidence_score": conf_score,
        "demo_multiplier": round(eff_demo_mult, 3),
        "decay_lambda": round(decay_lambda, 5),
        "elasticity_b": round(elasticity_b, 3),
    }

    out_prop = {
        "proposal_id": proposal.get("proposal_id"),
        "title": proposal.get("title"),
        "source": proposal.get("source"),
        "source_label": proposal.get("source_label") or _humanize(str(proposal.get("source") or "")),
        "creative_angle": proposal.get("creative_angle"),
        "format": fmt,
        "format_mix": proposal.get("format_mix") or _FORMAT_MIX_DESC.get(fmt, _humanize(fmt)),
        "funnel_stage": stage,
        "target_audience": proposal.get("target_audience") or _humanize(aud),
        "audience_type": aud,
        "age_range": age_lbl,
        "gender": gender_short,
        "gender_target": gender_lbl,
        "placements": placements,
        "enhancements_off": True,
        "budget_level": _clean_str(proposal.get("budget_level")).upper() or "CBO",
        "recommended_daily_budget": rec_budget,
        "simulated_daily_budget": round(eff_budget, 2),
        "budget_share_pct": round(100.0 * eff_budget / live_daily_spend, 1),
        "horizon_days": h,
        "why": _clean_str(proposal.get("why")),
        "hook": _clean_str(proposal.get("hook")),
        "pocket_stats": proposal.get("pocket_stats"),
        "summary": summary,
        "trajectory": trajectory,
        "budget_tiers": budget_tiers,
        "coords": {"sem": sem_xyz, "perf": perf_xyz, "joint": joint_xyz},
        "launch_blueprint": _build_launch_blueprint(
            {
                **proposal,
                "format": fmt,
                "audience_type": aud,
                "gender": gender_short,
                "gender_target": gender_lbl,
                "age_range": age_lbl,
                "placements": placements,
                "funnel_stage": stage,
            },
            eff_budget,
        ),
        "evidence_ads": evidence_ads,
    }
    return out_prop


# ---------------------------------------------------------------- Public APIs

def get_proposed_campaigns(
    root: str | Path,
    *,
    cutoff_date: str | None = None,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    allow_api: bool = True,
) -> dict[str, Any]:
    """Return Account Baseline, ranked Proposed Campaigns with trajectories & budget tiers, and audience options."""
    root = Path(root)
    h = max(1, min(365, int(horizon_days or DEFAULT_HORIZON_DAYS)))
    store = build_vector_store(root, cutoff_date=cutoff_date, allow_api=allow_api)
    baseline = compute_account_baseline(root, store, horizon_days=h)
    mults, audience_options = _build_audience_stats(store)

    raw_proposals = _collect_raw_proposals(root, store, baseline)
    simulated = [
        simulate_proposal_dict(
            root,
            store,
            baseline,
            p,
            audience_multipliers=mults,
            horizon_days=h,
            demo_multiplier=1.0,
            allow_api=allow_api,
        )
        for p in raw_proposals
    ]

    # Rank proposals by extra_gp descending, then roas_lift_pct descending
    simulated.sort(
        key=lambda p: (
            -_safe_float((p.get("summary") or {}).get("extra_gp")),
            -_safe_float((p.get("summary") or {}).get("roas_lift_pct")),
            _clean_str(p.get("proposal_id")),
        )
    )
    for rank_idx, p in enumerate(simulated, start=1):
        p["rank"] = rank_idx

    top_summary = (simulated[0].get("summary") or {}) if simulated else {}
    return {
        "meta": {
            "cutoff_date": baseline["cutoff_date"],
            "horizon_days": h,
            "n_proposals": len(simulated),
            "sources": sorted({str(p.get("source")) for p in simulated}),
            "embedding_mode": (store.get("meta") or {}).get("embedding_mode"),
            "top_proposal_id": simulated[0]["proposal_id"] if simulated else None,
            "top_roas_lift_pct": top_summary.get("roas_lift_pct", 0.0),
            "top_extra_gp": top_summary.get("extra_gp", 0.0),
        },
        "baseline": baseline,
        "proposals": simulated,
        "audience_options": audience_options,
    }


def simulate_proposed_campaign(
    root: str | Path,
    *,
    proposal_id: str,
    daily_budget: float | None = None,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    audience_type: str | None = None,
    age_range: str | None = None,
    gender: str | None = None,
    placements: list[str] | str | None = None,
    cutoff_date: str | None = None,
    allow_api: bool = True,
    creative_angle: str | None = None,
    format_name: str | None = None,
    funnel_stage: str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Re-simulate a chosen proposed campaign (or custom config) with user budget/horizon/demographic overrides."""
    root = Path(root)
    h = max(1, min(365, int(horizon_days or DEFAULT_HORIZON_DAYS)))
    store = build_vector_store(root, cutoff_date=cutoff_date, allow_api=allow_api)
    baseline = compute_account_baseline(root, store, horizon_days=h, daily_budget=daily_budget)
    mults, audience_options = _build_audience_stats(store)

    pid = _clean_str(proposal_id)
    is_custom = pid.lower() == "custom"

    if is_custom:
        fmt = _norm_format(format_name or "video")
        aud = _norm_audience(audience_type or "broad")
        gender_short, gender_lbl = _norm_gender(gender or "all")
        _, _, age_lbl = _parse_age_bounds(age_range or "25-54")
        pl_list = _norm_placements_list(placements, fmt)
        rec_b = _round_nice_budget(
            daily_budget if (daily_budget is not None and daily_budget > 0) else baseline["avg_campaign_daily_spend"]
        )
        base_prop = {
            "proposal_id": "custom",
            "title": _clean_str(title) or f"Custom {_humanize(creative_angle or fmt)} Campaign",
            "source": "custom",
            "source_label": "Custom Scenario",
            "creative_angle": _humanize(creative_angle or "Core Value"),
            "format": fmt,
            "format_mix": _FORMAT_MIX_DESC.get(fmt, _humanize(fmt)),
            "funnel_stage": _infer_funnel_stage(aud, funnel_stage or "TOF"),
            "target_audience": _humanize(aud),
            "audience_type": aud,
            "age_range": age_lbl,
            "gender": gender_short,
            "gender_target": gender_lbl,
            "placements": pl_list,
            "placements_mode": _placements_mode(pl_list),
            "enhancements_off": True,
            "budget_level": "CBO",
            "recommended_daily_budget": rec_b,
            "why": "Interactive custom campaign configuration benchmarked against account baseline.",
            "hook": "",
            "_pocket_ad_ids": [],
            "_raw_angle": _clean_str(creative_angle).lower().replace(" ", "_"),
        }
        eff_prop = dict(base_prop)
    else:
        raw_proposals = _collect_raw_proposals(root, store, baseline)
        base_prop = next(
            (p for p in raw_proposals if _clean_str(p.get("proposal_id")).lower() == pid.lower()),
            None,
        )
        if base_prop is None:
            raise ValueError(f"Proposed campaign '{proposal_id}' not found")
        eff_prop = dict(base_prop)

    # Apply interactive overrides
    overrides_applied: dict[str, Any] = {}
    if daily_budget is not None and daily_budget > 0:
        overrides_applied["daily_budget"] = round(float(daily_budget), 2)
    if audience_type:
        new_aud = _norm_audience(audience_type)
        eff_prop["audience_type"] = new_aud
        eff_prop["target_audience"] = _humanize(new_aud)
        eff_prop["funnel_stage"] = _infer_funnel_stage(new_aud, funnel_stage or eff_prop.get("funnel_stage") or "TOF")
        overrides_applied["audience_type"] = new_aud
    if age_range:
        _, _, new_age = _parse_age_bounds(age_range)
        eff_prop["age_range"] = new_age
        overrides_applied["age_range"] = new_age
    if gender:
        g_short, g_lbl = _norm_gender(gender)
        eff_prop["gender"] = g_short
        eff_prop["gender_target"] = g_lbl
        overrides_applied["gender"] = g_lbl
    if placements:
        new_pl = _norm_placements_list(placements, _norm_format(eff_prop.get("format")))
        eff_prop["placements"] = new_pl
        eff_prop["placements_mode"] = _placements_mode(new_pl)
        overrides_applied["placements"] = new_pl

    # If user changed targeting away from mined pocket, dampen direct pocket lock-in so lookalikes + multiplier lead
    if not is_custom and any(k in overrides_applied for k in ("audience_type", "gender", "age_range")):
        eff_prop["_pocket_ad_ids"] = eff_prop.get("_pocket_ad_ids", [])[:3]

    demo_mult = _compute_override_multiplier(mults, base_prop, eff_prop, is_custom=is_custom)
    eff_budget = float(daily_budget) if (daily_budget is not None and daily_budget > 0) else _safe_float(eff_prop.get("recommended_daily_budget"))

    sim_prop = simulate_proposal_dict(
        root,
        store,
        baseline,
        eff_prop,
        audience_multipliers=mults,
        daily_budget=eff_budget,
        horizon_days=h,
        demo_multiplier=demo_mult,
        allow_api=allow_api,
    )

    # Recompute apples-to-apples baseline summary at exact simulated budget & horizon
    base_at_budget = compute_account_baseline(root, store, horizon_days=h, daily_budget=eff_budget)
    return {
        "meta": {
            "cutoff_date": base_at_budget["cutoff_date"],
            "horizon_days": h,
            "proposal_id": sim_prop["proposal_id"],
            "is_custom": is_custom,
            "demo_multiplier": round(demo_mult, 3),
            "embedding_mode": (store.get("meta") or {}).get("embedding_mode"),
        },
        "baseline": base_at_budget,
        "proposal": sim_prop,
        "overrides_applied": overrides_applied,
        "audience_options": audience_options,
    }
