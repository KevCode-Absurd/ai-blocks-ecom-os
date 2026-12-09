"""The learned layer: a boosted-tree learner on top of the structural forecast (PRD 19, section 6).

  structural forecast (model.py)  x  exp(learned correction from every other signal we have)

Same rolling Monday origins as the backtest. The learner is fitted on train origins, its size picked on validation,
then refitted on train + validation and scored once on the holdout. Rows whose actual window ends after the first
scored origin are dropped from fitting (an embargo), so no answer leaks into the test.

Two extra reports: which data sources earn their place (drop one group, refit, see the holdout error move), and
which single features the trees used most.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from core.oracle import backtest as B
from core.oracle import model as M
from core.oracle import store
from core.oracle.features import GROUPS, Extras, build
from core.oracle.learner import GBM, GBMParams
from core.oracle.model import Params
from core.oracle.panel import Panel

LEVELS = ("campaign", "adset", "ad")
TREE_STEPS = (25, 50, 100, 200, 400)
CLIP = 1.6          # the learner may move a forecast by at most about 5x either way (exp(1.6))


def dataset(p: Panel, ex: Extras, orig: list[int], params: Params, levels: tuple[str, ...] = LEVELS,
            horizons: tuple[int, ...] = B.HORIZONS) -> tuple[pd.DataFrame, np.ndarray, list[str], list[str]]:
    """Rows like backtest.run (efficiency mode: forecast at the spend that happened) plus a feature matrix."""
    metas: list[pd.DataFrame] = []
    feats: list[np.ndarray] = []
    names: list[str] = []
    groups: list[str] = []
    for t in orig:
        sts = M.states(p, t, params)
        for level in levels:
            g = p.grids[level]
            st = sts[level]
            for h in horizons:
                if t + h >= p.n_days:
                    continue
                act_s = g.spend[:, t + 1 : t + 1 + h].sum(axis=1)
                act_r = g.revenue[:, t + 1 : t + 1 + h].sum(axis=1)
                m = st.live & (act_s > 0)
                if not m.any():
                    continue
                roas, _ = M.forecast(p, t, h, params, level, daily_spend=act_s / h, sts=sts)
                X, names, groups = build(p, ex, t, level, h, st, sts, roas, act_s / h)
                idx = np.flatnonzero(m)
                metas.append(pd.DataFrame({"origin": t, "level": level, "h": h, "i": idx, "spend": act_s[idx],
                                           "rev": act_r[idx], "pred": roas[idx] * act_s[idx],
                                           "naive7": M.naive(st, 7)[idx] * act_s[idx],
                                           "naive28": M.naive(st, 28)[idx] * act_s[idx]}))
                feats.append(X[idx])
    if not metas:
        return pd.DataFrame(), np.zeros((0, 0)), names, groups
    return pd.concat(metas, ignore_index=True), np.vstack(feats), names, groups


def _target(df: pd.DataFrame, a: float) -> tuple[np.ndarray, np.ndarray]:
    y = np.log((df["rev"].to_numpy() + a) / (df["pred"].to_numpy() + a))
    w = np.sqrt(df["pred"].to_numpy() + a)        # bigger windows count more, but not linearly (one big campaign
    return np.clip(y, -3, 3), w / w.mean()          # would otherwise decide everything)


def _level_col(df: pd.DataFrame) -> np.ndarray:
    return df["level"].map({"campaign": 0.0, "adset": 1.0, "ad": 2.0}).to_numpy(dtype=float)


def _with_level(df: pd.DataFrame, X: np.ndarray) -> np.ndarray:
    return np.column_stack([X, _level_col(df)])


def _apply(df: pd.DataFrame, corr: np.ndarray, shift: float) -> np.ndarray:
    return df["pred"].to_numpy() * np.exp(np.clip(corr + shift, -CLIP, CLIP))


def _wape_by(df: pd.DataFrame, pred: np.ndarray) -> dict[str, float]:
    out = {}
    for (lv, h), g in df.assign(_p=pred).groupby(["level", "h"]):
        out[f"{lv}:{h}"] = round(B.wape(g["_p"], g["rev"]), 4)
    return out


def _mean_wape(df: pd.DataFrame, pred: np.ndarray) -> float:
    return float(np.mean(list(_wape_by(df, pred).values())))


def _embargo(df: pd.DataFrame, first_scored: int) -> np.ndarray:
    return (df["origin"] + df["h"] < first_scored).to_numpy()


def _fit(X: np.ndarray, y: np.ndarray, w: np.ndarray, n_trees: int, seed: int = 7) -> GBM:
    return GBM(GBMParams(n_trees=n_trees, seed=seed)).fit(X, y, w)


def _shift(df: pd.DataFrame, corr: np.ndarray) -> float:
    """One number that removes the learner's average under- or over-shoot (log-mean vs mean), fitted on the rows given."""
    best, best_s = None, 0.0
    for s in np.linspace(-0.4, 0.4, 33):
        v = _mean_wape(df, _apply(df, corr, s))
        if best is None or v < best:
            best, best_s = v, float(s)
    return best_s


def evaluate(p: Panel, ex: Extras, params: Params, splits: dict[str, list[int]],
             drop_groups: tuple[str, ...] = (), data: dict[str, Any] | None = None,
             n_trees: int | None = None) -> dict[str, Any]:
    """Pick the tree count on validation, refit on train + validation, score on the holdout."""
    if data is None:
        data = {k: dataset(p, ex, splits[k], params) for k in ("train", "validation", "holdout")}
    tr, Xtr, names, groups = data["train"]
    va, Xva, _, _ = data["validation"]
    ho, Xho, _, _ = data["holdout"]
    keep = np.array([g not in drop_groups for g in groups])
    a = max(p.aov, 1.0) * 0.5
    Xtr_, Xva_, Xho_ = (_with_level(tr, Xtr[:, keep]), _with_level(va, Xva[:, keep]), _with_level(ho, Xho[:, keep]))
    m_tr = _embargo(tr, splits["validation"][0])
    y, w = _target(tr, a)
    if n_trees is None:
        model = _fit(Xtr_[m_tr], y[m_tr], w[m_tr], max(TREE_STEPS))
        best = None
        for n in TREE_STEPS:
            part = GBM(model.params, model.edges, model.trees[:n], model.base)
            v = _mean_wape(va, _apply(va, part.predict(Xva_), 0.0))
            if best is None or v < best[0]:
                best = (v, n)
        n_trees = best[1] if best else 100
        val_corr = GBM(model.params, model.edges, model.trees[:n_trees], model.base).predict(Xva_)
        shift = _shift(va, val_corr)
    else:
        model = _fit(Xtr_[m_tr], y[m_tr], w[m_tr], n_trees)
        shift = _shift(va, model.predict(Xva_))
    # refit on train + validation (embargoed before the holdout), score once on the holdout
    both = pd.concat([tr, va], ignore_index=True)
    Xb = np.vstack([Xtr_, Xva_])
    m_b = _embargo(both, splits["holdout"][0])
    yb, wb = _target(both, a)
    final = _fit(Xb[m_b], yb[m_b], wb[m_b], n_trees)
    corr = final.predict(Xho_)
    pred = _apply(ho, corr, shift)
    fnames = [n for n, k in zip(names, keep) if k] + ["level"]
    return {"n_trees": n_trees, "shift": round(shift, 3), "holdout": _wape_by(ho, pred),
            "structural": _wape_by(ho, ho["pred"].to_numpy()), "mean": round(_mean_wape(ho, pred), 4),
            "mean_structural": round(_mean_wape(ho, ho["pred"].to_numpy()), 4),
            "bias": round(B.bias(pred, ho["rev"]), 4), "model": final, "features": fnames, "pred": pred, "rows": ho,
            "gain": sorted(zip(fnames, (final.gain / max(final.gain.sum(), 1e-12)).round(4).tolist()),
                           key=lambda x: -x[1])}


def group_value(p: Panel, ex: Extras, params: Params, splits: dict[str, list[int]], base: dict[str, Any],
                data: dict[str, Any]) -> list[dict[str, Any]]:
    """Drop one data source at a time (same tree count), refit, and see how much worse the holdout gets."""
    present = sorted(set(data["train"][3]))
    out = []
    for grp in [g for g in GROUPS if g in present]:
        r = evaluate(p, ex, params, splits, drop_groups=(grp,), data=data, n_trees=base["n_trees"])
        out.append({"group": grp, "mean_without": r["mean"], "worse_by": round(r["mean"] - base["mean"], 4),
                    "campaign14_without": r["holdout"].get("campaign:14"), "ad14_without": r["holdout"].get("ad:14")})
    return sorted(out, key=lambda x: -x["worse_by"])


# ----------------------------------------------------------------- choosing what to use, on validation only

ALPHAS = (0.0, 0.25, 0.5, 0.75, 1.0)
STRONG = GBMParams(n_trees=200, lr=0.03, depth=3, min_leaf=120.0, lam=30.0, subsample=0.7, colsample=0.7)


def _cols(groups: list[str], use: tuple[str, ...]) -> np.ndarray:
    return np.array([g in use for g in groups])


def _fit_p(X: np.ndarray, y: np.ndarray, w: np.ndarray, gp: GBMParams) -> GBM:
    return GBM(GBMParams(**gp.__dict__)).fit(X, y, w)


def _val_score(data: dict[str, Any], splits: dict[str, list[int]], use: tuple[str, ...], a: float,
               gp: GBMParams) -> tuple[float, float, float]:
    """Fit on train (embargoed), return (best validation error, its damping alpha, its shift)."""
    tr, Xtr, _, groups = data["train"]
    va, Xva, _, _ = data["validation"]
    base = _mean_wape(va, va["pred"].to_numpy())
    if not use:
        return base, 0.0, 0.0
    keep = _cols(groups, use)
    m = _embargo(tr, splits["validation"][0])
    y, w = _target(tr, a)
    model = _fit_p(_with_level(tr, Xtr[:, keep])[m], y[m], w[m], gp)
    corr = model.predict(_with_level(va, Xva[:, keep]))
    best = (base, 0.0, 0.0)
    for al in ALPHAS[1:]:
        v = _mean_wape(va, _apply(va, al * corr, 0.0))
        if v < best[0]:
            best = (v, al, 0.0)
    return best


def select_groups(p: Panel, data: dict[str, Any], splits: dict[str, list[int]], gp: GBMParams = STRONG,
                  log: list[dict[str, Any]] | None = None) -> tuple[tuple[str, ...], float]:
    """Greedy forward choice of data sources: add the one that lowers validation error most, stop when none does."""
    a = max(p.aov, 1.0) * 0.5
    present = [g for g in GROUPS if g in set(data["train"][3])]
    use: tuple[str, ...] = ()
    cur, alpha, _ = _val_score(data, splits, use, a, gp)
    if log is not None:
        log.append({"step": 0, "added": None, "validation": round(cur, 4)})
    while True:
        trials = []
        for g in present:
            if g in use:
                continue
            v, al, _ = _val_score(data, splits, use + (g,), a, gp)
            trials.append((v, g, al))
        if not trials:
            break
        v, g, al = min(trials)
        if v >= cur - 0.002:          # must earn at least 0.2 points of error
            break
        use, cur, alpha = use + (g,), v, al
        if log is not None:
            log.append({"step": len(use), "added": g, "validation": round(v, 4), "alpha": al,
                        "tried": {t[1]: round(t[0], 4) for t in trials}})
    return use, alpha


def rolling_holdout(p: Panel, data: dict[str, Any], splits: dict[str, list[int]], use: tuple[str, ...], alpha: float,
                    every: int = 4, gp: GBMParams = STRONG) -> dict[str, Any]:
    """Score the holdout the way the app will run: refit every `every` weeks on everything already known."""
    ho = data["holdout"][0]
    if not use or alpha == 0.0:
        pred = ho["pred"].to_numpy()
        return {"holdout": _wape_by(ho, pred), "mean": round(_mean_wape(ho, pred), 4), "pred": pred, "refits": 0}
    a = max(p.aov, 1.0) * 0.5
    keep = _cols(data["train"][3], use)
    allm = pd.concat([data[k][0] for k in ("train", "validation", "holdout")], ignore_index=True)
    allX = np.vstack([_with_level(data[k][0], data[k][1][:, keep]) for k in ("train", "validation", "holdout")])
    y, w = _target(allm, a)
    hX = _with_level(ho, data["holdout"][1][:, keep])
    pred = ho["pred"].to_numpy().copy()
    ho_orig = splits["holdout"]
    refits = 0
    for j in range(0, len(ho_orig), every):
        block = ho_orig[j : j + every]
        known = (allm["origin"] + allm["h"] < block[0]).to_numpy()
        model = _fit_p(allX[known], y[known], w[known], gp)
        refits += 1
        rows = ho["origin"].isin(block).to_numpy()
        pred[rows] = _apply(ho[rows], alpha * model.predict(hX[rows]), 0.0)
    return {"holdout": _wape_by(ho, pred), "mean": round(_mean_wape(ho, pred), 4), "pred": pred, "refits": refits,
            "bias": round(B.bias(pred, ho["rev"]), 4)}


# ----------------------------------------------------------------- training, saving and live use

def learned_path(root: Path) -> Path:
    return store.path(root).parent / "learned.json"


def load_learned(root: Path) -> dict[str, Any] | None:
    f = learned_path(root)
    if not f.is_file():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_learned(root: Path, d: dict[str, Any]) -> None:
    learned_path(root).write_text(json.dumps(d, default=str), encoding="utf-8")


def fit_learned(root: Path, p: Panel, ex: Extras, params: Params, splits: dict[str, list[int]],
                quick: bool = False) -> dict[str, Any]:
    """Choose data sources on validation, score the holdout with rolling refits, then fit on everything that has
    closed and save it as the challenger. It runs at half strength; the live ledger decides if it takes over."""
    prev = load_learned(root) or {}
    data = {k: dataset(p, ex, splits[k], params) for k in ("train", "validation", "holdout")}
    if data["train"][0].empty or data["validation"][0].empty or data["holdout"][0].empty:
        return {"ok": False, "reason": "not enough history for the learner yet"}
    sel_log: list[dict[str, Any]] = []
    if quick and prev.get("groups"):
        use, val_alpha = tuple(prev["groups"]), float(prev.get("validation_alpha", 1.0))
    else:
        use, val_alpha = select_groups(p, data, splits, log=sel_log)
    alpha = round(0.5 * val_alpha, 3)
    ho = data["holdout"][0]
    roll = rolling_holdout(p, data, splits, use, alpha, every=4)
    struct = ho["pred"].to_numpy()
    a = max(p.aov, 1.0) * 0.5
    keep = _cols(data["train"][3], use)
    allm = pd.concat([data[k][0] for k in ("train", "validation", "holdout")], ignore_index=True)
    allX = np.vstack([_with_level(data[k][0], data[k][1][:, keep]) for k in ("train", "validation", "holdout")])
    y, w = _target(allm, a)
    model = _fit_p(allX, y, w, STRONG) if use else None
    fnames = [n for n, k in zip(data["train"][2], keep) if k] + ["level"]
    gain = (sorted(zip(fnames, (model.gain / max(model.gain.sum(), 1e-12)).round(4).tolist()), key=lambda x: -x[1])
            if model is not None else [])
    single = next((s["tried"] for s in sel_log if s.get("step") == 1), prev.get("single_source", {}))
    out = {
        "ok": True, "groups": list(use), "validation_alpha": val_alpha, "alpha": alpha, "features": fnames,
        "selection": sel_log or prev.get("selection", []), "single_source": single,
        "base_validation": next((s["validation"] for s in sel_log if s.get("step") == 0), prev.get("base_validation")),
        "holdout": roll["holdout"], "holdout_mean": roll["mean"], "holdout_bias": roll.get("bias"),
        "structural": _wape_by(ho, struct), "structural_mean": round(_mean_wape(ho, struct), 4),
        "structural_bias": round(B.bias(struct, ho["rev"]), 4), "refits": roll["refits"], "gain": gain[:25],
        "model": model.to_dict() if model is not None else None, "params_version": params.to_dict(),
        "live_champion": bool(prev.get("live_champion", False)), "live_note": prev.get("live_note", ""),
    }
    save_learned(root, out)
    return {k: v for k, v in out.items() if k != "model"}


def live_multiplier(learned: dict[str, Any], p: Panel, ex: Extras, t: int, level: str, h: int, sts: dict[str, Any],
                    roas: np.ndarray, daily: np.ndarray, start_offset: int = 1,
                    event_share: float | None = None) -> np.ndarray:
    """exp(alpha x correction) for every entity of the level, from the saved learner (1.0 when there is none)."""
    n = len(p.grids[level].ids)
    if not learned or not learned.get("model") or not learned.get("groups"):
        return np.ones(n)
    X, _, groups = build(p, ex, t, level, h, sts[level], sts, roas, daily, start_offset=start_offset,
                         event_share=event_share)
    keep = _cols(groups, tuple(learned["groups"]))
    lv = {"campaign": 0.0, "adset": 1.0, "ad": 2.0}[level]
    Xk = np.column_stack([X[:, keep], np.full(n, lv)])
    if Xk.shape[1] != len(learned.get("features") or []):
        return np.ones(n)          # the data has changed shape since training: stay with the structural forecast
    corr = GBM.from_dict(learned["model"]).predict(Xk)
    return np.exp(np.clip(float(learned["alpha"]) * corr, -CLIP, CLIP))
