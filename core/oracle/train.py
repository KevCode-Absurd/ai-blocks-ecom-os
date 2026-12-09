"""Train, check and (maybe) promote the Oracle (PRD 19, section 7).

    report = train(root)            # backtest, hill climb, ranges, ablation; saves a version
    report = train(root, quick=True)  # skip the hill climb, re-score the champion (used by the daily job)

The champion only changes when a challenger beats it on the validation weeks and is not worse on the holdout.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from core.oracle import backtest as B
from core.oracle import budget, store
from core.oracle.model import LevelParams, Params
from core.oracle.panel import LEVELS, POOL_LABEL, POOLS, Panel, load

RANKER_GRID = [(h, k, d) for h in (3.0, 7.0, 14.0, 28.0) for k in (0.0, 7.0, 28.0) for d in (0.0, 0.2)]


def _vid(params: dict[str, Any]) -> str:
    return datetime.now().strftime("%Y%m%d-%H%M") + "-" + hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()[:6]


def _dates(p: Panel, orig: list[int]) -> dict[str, Any]:
    return {"n": len(orig), "from": p.days[orig[0]].date().isoformat() if orig else None,
            "to": p.days[orig[-1]].date().isoformat() if orig else None}


def tune_ranker(p: Panel, validation: list[int], params: Params) -> tuple[LevelParams, dict[str, Any]]:
    """Keep or cut is a ranking job with its own settings: pick the ad settings that order same-campaign ads best."""
    best, best_s, tried = params.ad, -1.0, []
    for h, k, d in RANKER_GRID:
        lp = replace(params.ad, half_life=h, k_days=k, delta=d)
        df = B.run(p, validation, params.with_level("ad", lp), levels=("ad",), horizons=(14,))
        r = B.rank_skill(df, p)
        s = float(r.get("oracle", 0.0)) if r else 0.0
        tried.append({"half_life": h, "k_days": k, "delta": d, "rank": s})
        if s > best_s:
            best, best_s = lp, s
    return best, {"validation_rank": round(best_s, 4), "tried": len(tried)}


def _pool_facts(p: Panel) -> list[dict[str, Any]]:
    g = p.grids["campaign"]
    t = p.n_days - 1
    lo = max(0, t - 89)
    out = []
    tot = float(g.spend[:, lo:].sum())
    for pool in POOLS:
        m = np.array([q == pool for q in g.pool])
        s, r = float(g.spend[m, lo:].sum()), float(g.revenue[m, lo:].sum())
        out.append({"pool": pool, "label": POOL_LABEL[pool], "spend_90d": round(s), "revenue_90d": round(r),
                    "roas_90d": round(r / s, 2) if s > 0 else None, "share": round(s / tot, 3) if tot > 0 else 0})
    return out


def _verdict_words(abl: list[dict[str, Any]], params: Params) -> list[str]:
    """Plain-English answers to 'what matters most' from the ablation (14-day, holdout)."""
    by = {r["key"]: r for r in abl}
    words: list[str] = []
    h = params.campaign.half_life
    words.append(f"Recent days matter, but slowly: a campaign's past halves in weight every {h:.0f} days, "
                 f"and the forecast borrows heavily from its funnel pool's long-run ROAS.")
    def gain(key: str, level: str) -> float:
        d = by.get(key, {}).get("delta_" + level)
        return float(d) if isinstance(d, (int, float)) else 0.0
    items = [("no_shrink", "Borrowing from the parent (ad to ad set to campaign to pool)"),
             ("no_events", "The sale and festival calendar"),
             ("no_fatigue", "Ad fatigue (ads wear out with age)"),
             ("slow_memory", "Weighting recent days more than old ones")]
    ranked = sorted(items, key=lambda kv: -max(gain(kv[0], lv) for lv in LEVELS))
    for key, label in ranked:
        g = max(gain(key, lv) for lv in LEVELS)
        if g > 0.002:
            words.append(f"{label} lowers the error by up to {g * 100:.1f} points.")
        else:
            words.append(f"{label} does not change the error much here.")
    return words


def train(root: Path, quick: bool = False, panel: Panel | None = None) -> dict[str, Any]:
    t0 = time.time()
    p = panel or load(root)
    if p.is_empty():
        rep = {"ok": False, "reason": "no ad data yet", "channel": p.channel}
        store.save_report(root, rep)
        return rep
    orig = B.origins(p)
    sp = B.split(orig)
    champ = store.champion(root)
    champ_params = Params.from_dict(champ["params"]) if champ else None
    log = B.TuneLog()
    if quick and champ_params is not None:
        params = champ_params
    else:
        params = B.tune(p, sp["train"], sp["validation"], start=champ_params, log=log)
    ranker, ranker_info = tune_ranker(p, sp["validation"], params)

    val = B.run(p, sp["validation"], params)
    cal = B.calibrate(val)
    hold = B.run(p, sp["holdout"], params)
    hold_score = B.score(hold, cal, p.aov_cv)
    val_loss, hold_loss = B.loss(val), B.loss(hold)

    promote, why = True, "first version"
    if champ_params is not None and champ_params != params:
        c_val, c_hold = B.loss(B.run(p, sp["validation"], champ_params)), B.loss(B.run(p, sp["holdout"], champ_params))
        promote = val_loss < c_val - 1e-4 and hold_loss <= c_hold + 0.01
        why = (f"challenger validation {val_loss:.3f} vs champion {c_val:.3f}; holdout {hold_loss:.3f} vs {c_hold:.3f}")
    elif champ_params is not None:
        promote, why = True, "same settings, re-scored"

    ranked_hold = B.run(p, sp["holdout"], params.with_level("ad", ranker), levels=("campaign", "ad"), horizons=(14,))
    rank = {"ad": B.rank_skill(ranked_hold, p), "ranker": {**ranker_info, "half_life": ranker.half_life,
                                                            "k_days": ranker.k_days, "delta": ranker.delta}}
    abl = B.ablation(p, sp["holdout"], params, cal)
    el = budget.elasticity(p)
    hold_time = (hold.groupby(["origin", "level", "h"]).apply(
        lambda d: pd.Series({"wape": B.wape(d["pred"], d["rev"]), "naive": B.wape(d["naive28"], d["rev"])}),
        include_groups=False).reset_index() if len(hold) else pd.DataFrame())
    val_time = (val.groupby(["origin", "level", "h"]).apply(
        lambda d: pd.Series({"wape": B.wape(d["pred"], d["rev"]), "naive": B.wape(d["naive28"], d["rev"])}),
        include_groups=False).reset_index() if len(val) else pd.DataFrame())
    over_time = []
    for split_name, dfx in (("validation", val_time), ("holdout", hold_time)):
        for r in dfx.itertuples(index=False):
            if r.level == "campaign" and r.h == 14:
                over_time.append({"date": p.days[int(r.origin)].date().isoformat(), "split": split_name,
                                  "wape": round(float(r.wape), 4), "naive": round(float(r.naive), 4)})
    pd_dict = params.to_dict()
    pd_dict["ranker"] = {"half_life": ranker.half_life, "k_days": ranker.k_days, "delta": ranker.delta}
    pd_dict["budget_b"] = el
    version = _vid(pd_dict)
    report: dict[str, Any] = {
        "ok": True, "version": version, "made_at": datetime.now().isoformat(timespec="seconds"),
        "channel": p.channel, "data": {"from": p.days[0].date().isoformat(), "to": p.days[-1].date().isoformat(),
                                       "entities": {lv: len(p.grids[lv].ids) for lv in LEVELS},
                                       "aov_cv": round(p.aov_cv, 3), "aov": round(p.aov), "breakeven_roas": round(_breakeven(root, p), 2)},
        "splits": {k: _dates(p, v) for k, v in sp.items()},
        "params": pd_dict, "tune_log": log.steps, "calibration": cal,
        "holdout": hold_score, "loss": {"validation": round(val_loss, 4), "holdout": round(hold_loss, 4)},
        "rank": rank, "ablation": abl, "budget": el, "pools": _pool_facts(p),
        "what_matters": _verdict_words(abl, params), "over_time": over_time,
        "promoted": promote, "promotion_reason": why, "seconds": round(time.time() - t0, 1),
    }
    report["learned"] = _learned(root, p, params, sp, quick)
    report["seconds"] = round(time.time() - t0, 1)
    store.save_version(root, version, pd_dict, report, promote)
    if promote or store.load_report(root) is None:
        store.save_report(root, report)
    return report


def _learned(root: Path, p: Panel, params: Params, sp: dict[str, list[int]], quick: bool) -> dict[str, Any]:
    """The challenger: a boosted-tree learner over every other data source (core.oracle.stack)."""
    from core.oracle import stack
    from core.oracle.features import load_extras
    from core.oracle.panel import open_warehouse
    try:
        con = open_warehouse(root)
        try:
            ex = load_extras(con, p, root)
        finally:
            con.close()
        return stack.fit_learned(root, p, ex, params, sp, quick=quick)
    except (RuntimeError, ValueError, KeyError, OSError) as e:   # the structural model stands on its own
        return {"ok": False, "reason": f"learner skipped: {e}"}


def _breakeven(root: Path, p: Panel) -> float:
    """The same break-even the rest of the app shows (the brand's own), else the order margin's."""
    from core.console.api import breakeven
    return float(breakeven(Path(root)) or p.breakeven(p.n_days - 1))


def current_params(root: Path) -> tuple[Params, dict[str, Any]]:
    """The champion's settings (or defaults before the first training)."""
    c = store.champion(root)
    raw = (c or {}).get("params") or {}
    return Params.from_dict(raw), raw
