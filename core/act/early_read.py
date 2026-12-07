"""Early read: from a new campaign's first days, will it reach break-even by day 14?

Trained on the brand's own past launches (campaign daily rows). Features from days 1 to N (default 5): cost per
thousand impressions, click-through rate, cost per click, cost per add-to-cart, cost per checkout, add-to-cart rate,
video hook rate and hold rate, and early ROAS. Label: ROAS over days 1 to 14 at or above break-even.
Sale launches (most of the first 14 days inside a sale) are modelled apart from everyday launches when there are
enough of each; otherwise a sale flag is a feature.

Honesty: logistic regression in numpy, scored on the most recent 30% of launches it never saw. It may shorten the
launch window for clear losers only when, on those held-out launches, at least 90% of the ones it called losers
really were (and there were at least 20 held-out launches). Until then it is shown, never used.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

FEATURES = ["log_cpm", "ctr", "log_cpc", "log_cost_atc", "log_cost_ic", "atc_rate", "hook", "hold", "roas_early", "sale"]


def launches(con, breakeven_roas: float, early_days: int = 5, horizon: int = 14) -> pd.DataFrame:
    d = con.execute("SELECT date, entity_id cid, entity_name AS nm, spend, impressions, link_clicks, add_to_cart, "
                    "initiate_checkout, purchases, purchase_value, video_3s_plays, thruplays, is_promo_day "
                    "FROM main.meta_daily_insights WHERE level='campaign' AND spend > 0").df()
    return launches_from(d, breakeven_roas, early_days, horizon)


def launches_from(d: pd.DataFrame, breakeven_roas: float, early_days: int = 5, horizon: int = 14,
                  label: str = "breakeven", account: pd.DataFrame | None = None) -> pd.DataFrame:
    """Same, from campaign daily rows already in memory. Cut the rows at a date to see only what was known then:
    a launch counts as finished only if its day 14 is inside the rows.
    label "breakeven": won = 14-day ROAS at or above break-even. label "baseline": won = 14-day ROAS at or above the
    account's own ROAS over the same 14 days (needs `account` with date, spend, purchase_value). Use baseline when
    nearly every launch misses break-even, or the model only learns that."""
    d = d[d.spend > 0].copy()
    if d.empty:
        return pd.DataFrame()
    d["date"] = pd.to_datetime(d.date)
    first_data = d.date.min()
    last_data = d.date.max()
    rows = []
    for cid, g in d.groupby("cid"):
        start = g.date.min()
        if start <= first_data + timedelta(days=7):      # was already running when history starts
            continue
        g = g.assign(day=(g.date - start).dt.days + 1)
        e, h = g[g.day <= early_days], g[g.day <= horizon]
        if e.spend.sum() <= 0:
            continue
        s, imp, clk = e.spend.sum(), e.impressions.sum(), e.link_clicks.sum()
        atc, ic, v3 = e.add_to_cart.sum(), e.initiate_checkout.sum(), e.video_3s_plays.sum()
        sl = lambda x: np.log1p(x)
        complete = start + timedelta(days=horizon - 1) <= last_data
        rows.append({
            "campaign_id": cid, "name": g["nm"].iloc[0], "launched": start.date(), "complete": complete,
            "log_cpm": sl(1000 * s / imp) if imp else sl(1000 * s),
            "ctr": clk / imp if imp else 0.0,
            "log_cpc": sl(s / clk) if clk else sl(s),
            "log_cost_atc": sl(s / atc) if atc else sl(s),
            "log_cost_ic": sl(s / ic) if ic else sl(s),
            "atc_rate": atc / clk if clk else 0.0,
            "hook": v3 / imp if imp else 0.0,
            "hold": e.thruplays.sum() / v3 if v3 else 0.0,
            "roas_early": min(e.purchase_value.sum() / s, 30.0),
            "sale": float(h.is_promo_day.astype(float).mean() > 0.5),
            "spend_14": h.spend.sum(), "roas_14": h.purchase_value.sum() / h.spend.sum() if h.spend.sum() else 0.0,
            "acct_roas_14": _acct_roas(account, start, horizon),
        })
    out = pd.DataFrame(rows)
    if not out.empty:
        bar = out.acct_roas_14 if label == "baseline" else breakeven_roas
        out["won"] = (out.roas_14 >= bar).astype(int)
    return out.sort_values("launched").reset_index(drop=True) if not out.empty else out


def _acct_roas(account: pd.DataFrame | None, start, horizon: int) -> float:
    if account is None or account.empty:
        return float("nan")
    w = account[(account.date >= start) & (account.date < start + timedelta(days=horizon))]
    return float(w.purchase_value.sum() / w.spend.sum()) if w.spend.sum() else float("nan")


def _fit(X: np.ndarray, y: np.ndarray, l2: float = 1.0, iters: int = 3000, lr: float = 0.1):
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = np.c_[np.ones(len(X)), (X - mu) / sd]
    w = np.zeros(Z.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-Z @ w))
        g = Z.T @ (p - y) / len(y) + l2 * np.r_[0, w[1:]] / len(y)
        w -= lr * g
    return w, mu, sd


def _predict(model, X: np.ndarray) -> np.ndarray:
    w, mu, sd = model
    return 1 / (1 + np.exp(-(np.c_[np.ones(len(X)), (X - mu) / sd] @ w)))


def _score(p: np.ndarray, won: np.ndarray, cut: float) -> dict:
    called = p < cut
    prec = float((won[called] == 0).mean()) if called.any() else None
    winners = won == 1
    killed = float(called[winners].mean()) if winners.any() else 0.0
    caught = float(called[~winners].mean()) if (~winners).any() else None
    return {"cut": cut, "called_losers": int(called.sum()), "loser_precision": prec, "losers_caught": caught,
            "winners_wrongly_called": killed, "winners_in_test": int(winners.sum())}


def train(df: pd.DataFrame, cuts=(0.05, 0.1, 0.2), min_test: int = 20, min_precision: float = 0.9,
          min_lift: float = 0.03, max_winners_killed: float = 0.2) -> dict:
    """Usable only if, on held-out launches, some cut-off gives: called-loser precision >= 90% AND at least 3 points
    better than calling every launch a loser (the base rate) AND no more than 20% of real winners called losers.
    The highest cut-off that passes is used (it catches the most losers)."""
    full = df[df.complete] if "complete" in df else df
    if len(full) < 30 or full.won.nunique() < 2:
        return {"usable": False, "why": f"{len(full)} finished launches; need at least 30 with both winners and losers",
                "n": int(len(full))}
    cut_at = int(len(full) * 0.7)
    tr, te = full.iloc[:cut_at], full.iloc[cut_at:]
    model = _fit(tr[FEATURES].to_numpy(float), tr.won.to_numpy(float))
    p = _predict(model, te[FEATURES].to_numpy(float))
    won = te.won.to_numpy()
    base = float(1 - won.mean())
    acc = float(((p >= 0.5).astype(int) == won).mean())
    scored = [_score(p, won, c) for c in cuts]

    def passes(s):
        return (s["loser_precision"] is not None and s["called_losers"] >= 3 and s["loser_precision"] >= min_precision
                and s["loser_precision"] - base >= min_lift and s["winners_wrongly_called"] <= max_winners_killed)
    ok = [s for s in scored if passes(s)]
    best = max(ok, key=lambda s: s["cut"]) if ok and len(te) >= min_test else None
    show = best or scored[-1]
    w = model[0][1:]
    weights = sorted(zip(FEATURES, w.round(3)), key=lambda x: -abs(x[1]))
    if best:
        why = (f"may shorten the launch window: on {len(te)} held-out launches, {best['loser_precision']:.0%} of called "
               f"losers lost (base rate {base:.0%}) and {best['winners_wrongly_called']:.0%} of winners were wrongly called")
    else:
        why = (f"shown only, not used: on {len(te)} held-out launches calling every launch a loser is already {base:.0%} "
               f"right; at its best cut-off the model was {show['loser_precision'] or 0:.0%} right and wrongly called "
               f"{show['winners_wrongly_called']:.0%} of the {show['winners_in_test']} winners losers (limits: "
               f"{min_precision:.0%}, +{min_lift:.0%} over base, at most {max_winners_killed:.0%} of winners)")
    return {"usable": bool(best), "n_train": int(len(tr)), "n_test": int(len(te)), "test_from": str(te.launched.iloc[0]),
            "accuracy": round(acc, 3), "base_loser_rate": round(base, 3), "loser_cut": show["cut"],
            "loser_precision": None if show["loser_precision"] is None else round(show["loser_precision"], 3),
            "losers_caught": None if show["losers_caught"] is None else round(show["losers_caught"], 3),
            "winners_wrongly_called": round(show["winners_wrongly_called"], 3), "called_losers": show["called_losers"],
            "by_cut": [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in s.items()} for s in scored],
            "strongest_signals": [{"feature": f, "weight": float(x)} for f, x in weights[:5]],
            "why": why, "_model": model}


def score_live(con, df: pd.DataFrame, model_info: dict, today: date, early_days: int = 5, horizon: int = 14) -> list[dict]:
    """Launches now between day `early_days` and day `horizon`: their chance of reaching break-even by day 14."""
    if "_model" not in model_info or df.empty:
        return []
    live_ids = {r[0] for r in con.execute("SELECT campaign_id FROM raw.meta_campaigns WHERE effective_status='ACTIVE'").fetchall()}
    cur = df[(~df.complete) & df.campaign_id.astype(str).isin(live_ids)]
    out = []
    for r in cur.itertuples():
        age = (today - r.launched).days
        if age < early_days:
            continue
        p = float(_predict(model_info["_model"], np.array([[getattr(r, f) for f in FEATURES]], float))[0])
        out.append({"campaign_id": r.campaign_id, "name": r.name, "age_days": age, "p_breakeven_by_day14": round(p, 2),
                    "call": "likely loser" if p < model_info["loser_cut"] else ("likely winner" if p >= 0.5 else "unclear"),
                    "acts_on_it": bool(model_info["usable"] and p < model_info["loser_cut"])})
    return out
