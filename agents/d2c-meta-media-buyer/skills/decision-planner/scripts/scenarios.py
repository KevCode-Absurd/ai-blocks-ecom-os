"""Scenario and sensitivity maths: how much to spend, which assumption moves profit most, what a shift is worth.

    python agents/d2c-meta-media-buyer/skills/decision-planner/scripts/scenarios.py clients/brand-01

Writes outputs/decision-planner/
  response_curve.json   weekly spend -> Meta-claimed value, log-log fit with sale-week and year controls:
                        elasticity b, marginal ROAS now, profit-optimal weekly spend, fit quality.
  spend_scenarios.csv   weekly spend at 50%..150% of now: value, orders, gross profit, profit after ads.
  sensitivity.csv       tornado: profit after ads (last 12 months) when each assumption moves low/high.
  reallocation.csv      move spend from the weakest audience/placement slices to the strongest, with
                        diminishing returns from the same elasticity.
  stress_grid.csv       weekly spend -30%..+50% x product margin -5/0/+5 points x CPM +0/+15% x incrementality band,
                        at the middle elasticity: weekly and yearly gross profit after ads.
  scenarios_summary.json

Honesty rules baked in: Meta's claimed value is a floor/claim, not proven incremental sales, so every
profit line carries an `incrementality` factor (1.0 = trust Meta's claim). Spend is higher in sale weeks,
which inflates the elasticity; the sale-week control reduces that bias but does not remove it, so the
optimum is a direction ("spend less / more"), never a precise budget. Margins are whatever tier the
workspace has (inputs/category_margins.csv) and the output names the tier.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.tuning import Tuning
from core.engine.workspace import Workspace


def ols(y: np.ndarray, X: np.ndarray, names: list[str]) -> dict:
    """OLS with HC1 robust standard errors; returns coefficients, 95% CIs and R²."""
    n, k = X.shape
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    xtx_inv = np.linalg.pinv(X.T @ X)
    meat = (X * resid[:, None] ** 2).T @ X
    cov = xtx_inv @ meat @ xtx_inv * n / max(n - k, 1)
    se = np.sqrt(np.diag(cov))
    r2 = 1 - (resid ** 2).sum() / ((y - y.mean()) ** 2).sum()
    return {"n": int(n), "r2": round(float(r2), 3), "coef": {nm: {"b": round(float(b), 4), "se": round(float(s), 4),
            "lo": round(float(b - 1.96 * s), 4), "hi": round(float(b + 1.96 * s), 4)} for nm, b, s in zip(names, beta, se)},
            "_beta": beta, "_resid_sd": float(resid.std(ddof=k))}


def sale_days(ws: Workspace) -> set:
    cal = ws.csv("inputs/business_tracker/sales_calendar.csv")
    days: set = set()
    if cal is not None:
        for r in cal.dropna(subset=["start", "end"]).itertuples():
            days.update(pd.date_range(r.start, r.end).date)
    return days


def weekly(ws: Workspace) -> pd.DataFrame:
    d = ws.meta_table("insights_account_daily.csv")
    if d is None:
        raise SystemExit("needs meta/insights_account_daily.csv")
    d["date"] = pd.to_datetime(d["date"] if "date" in d else d["date_start"])
    sd = sale_days(ws)
    d["sale"] = d.date.dt.date.isin(sd).astype(float)
    w = d.set_index("date").resample("W-SUN").agg(spend=("spend", "sum"), value=("purchase_value", "sum"),
                                                     purchases=("purchases", "sum"), sale=("sale", "mean"), days=("spend", "size"))
    w = w[(w.days == 7) & (w.spend > 0) & (w.value > 0)].reset_index()
    w["year"] = w.date.dt.year
    return w


def fit_curve(w: pd.DataFrame) -> dict:
    years = sorted(w.year.unique())
    cols = [np.ones(len(w)), np.log(w.spend), w.sale.values] + [(w.year == y).astype(float).values for y in years[1:]]
    names = ["const", "log_spend", "sale_share"] + [f"year_{y}" for y in years[1:]]
    m = ols(np.log(w.value.values), np.column_stack(cols), names)
    m["years"] = [int(y) for y in years]
    return m


def gp_ratio_last12(ws: Workspace) -> tuple[float, float, float, str]:
    """Gross profit per ₹ of sales (after product cost and per-order costs), product ratio, overhead ratio, source."""
    rm = ws.csv("outputs/data-analyst/retro_monthly.csv")
    if rm is not None and "gp_ratio_used" in rm:
        t = rm.dropna(subset=["gp_ratio_used"]).tail(12)
        pr = t.product_ratio.dropna().mean() if "product_ratio" in t else np.nan
        oh = t.overhead_ratio.dropna().mean() if "overhead_ratio" in t else np.nan
        return float(t.gp_ratio_used.mean()), float(pr), float(oh), "retro_monthly last 12 months"
    raise SystemExit("run data-analyst/retro_attribution.py first")


def profit_optimal_spend(k: float, b: float) -> float | None:
    """Weekly spend where an extra rupee returns exactly one rupee of gross profit: k ** (1 / (1 - b)).

    k is gp_ratio x incrementality x b x A. Worked in logs because with b near 1 the power is huge and the plain form
    overflows (OverflowError) and takes the whole run down. None when there is no finite optimum: b outside (0, 1),
    or an optimum too large to be a number (returns barely fall, so the curve never says "stop").
    """
    if not 0 < b < 1 or not k > 0:
        return None
    log_s = float(np.log(k)) / (1.0 - b)
    if log_s > 700:  # exp(709) is the float ceiling
        return None
    return float(np.exp(log_s))


def run(path: str) -> dict:
    ws = Workspace(path)
    out = ws.outputs / "decision-planner"
    out.mkdir(parents=True, exist_ok=True)
    gp_ratio, prod_ratio, oh_ratio, gp_src = gp_ratio_last12(ws)
    margin_mode = ws.margin_mode()

    # 1. Response curve. Fit what the data says, then show why it cannot be trusted alone: budgets have
    # always risen with demand (sales, festivals), so spend and sales move together for reasons other
    # than the ads. Decisions use a band of plausible elasticities and only act on what holds across it.
    w = weekly(ws)
    w["ym"] = w.date.dt.to_period("M").astype(str)
    naive = fit_curve(w)
    X = [np.ones(len(w)), np.log(w.spend).values, w.sale.values] + [(w.ym == v).astype(float).values for v in sorted(w.ym.unique())[1:]]
    within = ols(np.log(w.value.values), np.column_stack(X), ["const", "log_spend", "sale_share"] + [f"m{i}" for i in range(len(X) - 3)])
    store_fit = None
    t = ws.csv("inputs/business_tracker/monthly_tracker.csv")
    mm, _ = ws.meta_account_monthly()
    if t is not None and mm is not None:
        j = t.dropna(subset=["total_sales"]).merge(mm[["month", "spend"]], on="month")
        j = j[j.spend > 0]
        if len(j) >= 12:
            moy = pd.PeriodIndex(j.month, freq="M").month
            Xs = np.column_stack([np.ones(len(j)), np.log(j.spend), np.arange(len(j)) / 12,
                                  np.isin(moy, [10, 11]).astype(float), np.isin(moy, [4, 5]).astype(float)])
            store_fit = ols(np.log(j.total_sales.values), Xs, ["const", "log_meta_spend", "trend", "diwali_months", "akshaya_months"])
    corr = float(np.corrcoef(w.sale, np.log(w.spend))[0, 1])
    b_data = within["coef"]["log_spend"]["b"]
    tune = Tuning(ws.root)
    band = list(tune.get("spend.elasticity_band"))  # 1.0 = sales grow in step with spend (what Meta's own ROAS assumes); below 1 = diminishing returns
    cur = w.tail(13)
    cur_spend = float(cur.spend.median())
    cur_roas = float(cur.value.sum() / cur.spend.sum())
    aov = float(cur.value.sum() / max(cur.purchases.sum(), 1))

    def curve_at(b: float):
        A = cur_roas * cur_spend / cur_spend ** b
        opt = profit_optimal_spend(gp_ratio * b * A, b)
        return A, opt

    by_b = []
    for b in band:
        A, opt = curve_at(b)
        for incr in tune.get("spend.incrementality_band"):
            m = gp_ratio * incr * b * cur_roas
            by_b.append({"elasticity": b, "incrementality": incr, "marginal_roas": round(b * cur_roas, 2),
                         "gp_per_extra_rupee": round(m, 2), "verdict": "spend less" if m < 1 else "spend more",
                         "profit_optimal_weekly_spend": (None if (o := profit_optimal_spend(gp_ratio * incr * b * A, b)) is None else round(o))})
    robust = {r["verdict"] for r in by_b}
    clean = lambda m: {k: v for k, v in m.items() if not k.startswith("_")} if m else None
    curve = {
        "status": "OK", "weeks_used": int(len(w)), "weeks": [str(w.date.min().date()), str(w.date.max().date())],
        "data_fits": {
            "weekly_claimed_value_year_controls": {"b": naive["coef"]["log_spend"], "r2": naive["r2"], "n": naive["n"]},
            "weekly_claimed_value_within_month": {"b": within["coef"]["log_spend"], "r2": within["r2"], "n": within["n"]},
            "monthly_store_sales_vs_meta_spend": {"b": clean(store_fit)["coef"]["log_meta_spend"], "r2": store_fit["r2"], "n": store_fit["n"]} if store_fit else None,
        },
        "why_not_trusted": (f"Every fit gives an elasticity near or above 1 (within-month {b_data:.2f}), which would mean each extra rupee "
                            "works harder than the last. That is the signature of budgets following demand: spend was raised in sale and "
                            f"festival weeks (sale-week vs spend correlation {corr:.2f}) and Meta credits itself with buyers who would have come anyway. "
                            "Only a holdout or conversion-lift test can measure the true curve."),
        "band_used": band, "now": {"weekly_spend": round(cur_spend), "avg_roas_meta_claim": round(cur_roas, 2),
                                    "gp_per_rupee_of_sales": round(gp_ratio, 3), "breakeven_roas": round(1 / gp_ratio, 2)},
        "by_elasticity": by_b,
        "optimal_spend_note": ("Profit-optimal spend counts first-order gross profit only. It ignores repeat purchases, brand halo and "
                               "fixed team costs, so read it as a direction, never a budget. Real SKU costs and a lift test move it most."),
        "robust_verdict": robust.pop() if len(robust) == 1 else "depends on the curve: run a lift test before moving budget",
        "next_test": "Conversion-lift or geo-holdout test (experiment-manager) to replace the band with a measured number.",
        "margin_mode": margin_mode,
    }
    (out / "response_curve.json").write_text(json.dumps(curve, indent=2), encoding="utf-8")

    # 2. Spend scenarios across the band.
    rows = []
    for b in band:
        A, _ = curve_at(b)
        for mult in [0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.5]:
            S = cur_spend * mult
            V = A * S ** b
            for incr in tune.get("spend.incrementality_band"):
                rows.append({"elasticity": b, "spend_multiple": mult, "weekly_spend": round(S), "incrementality": incr,
                             "claimed_value": round(V), "roas": round(V / S, 2), "orders": round(V / aov, 1),
                             "gross_profit": round(gp_ratio * incr * V), "profit_after_ads": round(gp_ratio * incr * V - S)})
    pd.DataFrame(rows).to_csv(out / "spend_scenarios.csv", index=False)
    b = tune.get("spend.reallocation_elasticity")  # middle of the band for the reallocation maths below

    # 3. Sensitivity tornado on the last 12 months of Meta results.
    rm = ws.csv("outputs/data-analyst/retro_monthly.csv").tail(12)
    S12, V12, P12 = float(rm.meta_spend.sum()), float(rm.meta_value.sum()), float(rm.meta_purchases.sum())
    aov12 = V12 / P12
    oh_per_order = oh_ratio * aov12 if oh_ratio == oh_ratio else (prod_ratio - gp_ratio) * aov12
    ltv = ws.csv("outputs/data-analyst/ltv_gateway_by_type.csv")
    _, orders_kind = ws.order_lines()
    repeat_gp = 0.0
    if ltv is not None:
        c = [x for x in ltv.columns if x.startswith("repeat_gp_") and x.endswith("d")]
        if c and "customers" in ltv:
            repeat_gp = float((ltv[c[-1]] * ltv.customers).sum() / max(ltv.customers.sum(), 1))

    def p12(margin=prod_ratio, aov_m=1.0, cpa_m=1.0, incr=1.0, oh_m=1.0, rep=0.0):
        orders = P12 / cpa_m * incr
        return orders * (aov12 * aov_m * margin - oh_per_order * oh_m + rep) - S12

    base = p12()
    drivers = [
        ("Product margin ±5 points", dict(margin=prod_ratio - 0.05), dict(margin=prod_ratio + 0.05),
         {"POAS_EXACT": "SKU costs re-costed by input prices; moves with gold or input prices",
          "POAS_ESTIMATED": "category margins, not product costs; SKU costs would settle it"}.get(margin_mode, "no costs: margin is a guess")),
        ("Cost per purchase ±20%", dict(cpa_m=1.2), dict(cpa_m=0.8), "what better creative or targeting buys"),
        ("Meta incrementality 0.7 to 1.2", dict(incr=0.7), dict(incr=1.2), "how much of Meta's claim is real; a lift test settles it"),
        ("Order value ±10%", dict(aov_m=0.9), dict(aov_m=1.1), "bundles, price mix, upsell"),
        ("Per-order costs ±30%", dict(oh_m=1.3), dict(oh_m=0.7), "shipping, packaging, gateway, returns"),
        (f"Repeat profit per buyer in a year (0 to {'real customers' if orders_kind == 'real' else 'sample'})", dict(rep=0.0), dict(rep=repeat_gp),
         "real website customers; counts every repeat order, not only those Meta caused" if orders_kind == "real"
         else "SIMULATED until real order lines with customer ids exist"),
    ]
    tor = []
    for name, lo, hi, note in drivers:
        a, z = p12(**lo), p12(**hi)
        tor.append({"driver": name, "low_case": round(a), "high_case": round(z), "swing": round(abs(z - a)), "note": note})
    tor = sorted(tor, key=lambda r: -r["swing"])
    pd.DataFrame(tor).to_csv(out / "sensitivity.csv", index=False)
    breakeven_margin = (S12 / P12 + oh_per_order) / aov12
    breakeven_cpa = aov12 * prod_ratio - oh_per_order

    # 4. Reallocation between slices with diminishing returns.
    re_rows = []
    for dim, f in (("age_gender", "slices_age_gender_last_12m.csv"), ("placement", "slices_placement_last_12m.csv")):
        s = ws.csv(f"outputs/data-analyst/{f}")
        if s is None or "roas" not in s:
            continue
        s = s[(s.spend > 0.02 * s.spend.sum())].copy()
        key = s.columns[0] if dim == "placement" else "age"
        s["slice"] = s.apply(lambda r: " ".join(str(r[c]) for c in s.columns[:2]), axis=1)
        s = s.sort_values("roas")
        give, take = s.iloc[: max(1, len(s) // 4)], s.iloc[-max(1, len(s) // 4):]
        for share in (0.25, 0.5):
            moved = float(give.spend.sum() * share)
            lost = float((give.purchase_value / give.spend * give.spend * share).sum())  # proportional cut at average ROAS
            gained = 0.0
            for r in take.itertuples():
                add = moved * r.spend / take.spend.sum()
                gained += r.purchase_value * (((r.spend + add) / r.spend) ** b - 1)
            delta_v = gained - lost
            re_rows.append({"elasticity_assumed": b, "dimension": dim, "from": ", ".join(give.slice), "to": ", ".join(take.slice), "share_moved": share,
                            "spend_moved_12m": round(moved), "claimed_value_change": round(delta_v),
                            "gross_profit_change": round(gp_ratio * delta_v)})
    pd.DataFrame(re_rows).to_csv(out / "reallocation.csv", index=False)

    # 5. Stress grid: the spec's spend, margin, CPM and incrementality shifts together, at the middle elasticity.
    A_mid, _ = curve_at(b)
    grid = []
    for mult in (0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.5):
        S = cur_spend * mult
        for m_shift in (-0.05, 0.0, 0.05):
            for cpm in (0.0, 0.15):
                V = A_mid * (S / (1 + cpm)) ** b          # dearer views: the same rupees buy fewer
                for incr in tune.get("spend.incrementality_band"):
                    gp = (gp_ratio + m_shift) * incr * V
                    grid.append({"spend_change_pct": round(100 * (mult - 1)), "margin_shift_pts": round(100 * m_shift),
                                 "cpm_change_pct": round(100 * cpm), "incrementality": incr, "elasticity": b,
                                 "weekly_spend": round(S), "claimed_value": round(V), "gross_profit": round(gp),
                                 "profit_after_ads_week": round(gp - S), "profit_after_ads_year": round(52 * (gp - S))})
    grid = pd.DataFrame(grid)
    grid.to_csv(out / "stress_grid.csv", index=False)
    base_g = grid[(grid.margin_shift_pts == 0) & (grid.cpm_change_pct == 0)]
    best = base_g.loc[base_g.groupby("incrementality").profit_after_ads_week.idxmax()]
    owner = [f"Today: about {cur_spend:,.0f} a week on Meta at a claimed ROAS of {cur_roas:.2f}; each rupee of sales leaves "
             f"{gp_ratio:.2f} of gross profit, so break-even ROAS is {1 / gp_ratio:.1f}."]
    lo_edge, hi_edge = base_g.spend_change_pct.min(), base_g.spend_change_pct.max()
    for r in best.itertuples():
        head = f"If {r.incrementality:.0%} of Meta's claimed sales are real, "
        if r.spend_change_pct == lo_edge:
            owner.append(head + f"profit rises with every cut tested; even at {r.spend_change_pct:+d}% ({r.weekly_spend:,.0f} a week) "
                         f"it is {r.profit_after_ads_week:,.0f} a week after ads.")
        elif r.spend_change_pct == hi_edge:
            owner.append(head + f"profit rises with every increase tested, up to {r.spend_change_pct:+d}% "
                         f"({r.profit_after_ads_week:,.0f} a week after ads).")
        else:
            owner.append(head + f"the most profitable spend is {r.spend_change_pct:+d}% ({r.weekly_spend:,.0f} a week), "
                         f"{r.profit_after_ads_week:,.0f} a week after ads.")
    hit = grid[(grid.spend_change_pct == 0) & (grid.incrementality == 1.0)].set_index(["margin_shift_pts", "cpm_change_pct"]).profit_after_ads_year
    if (0, 0) in hit.index and (0, 15) in hit.index and (-5, 0) in hit.index:
        owner.append(f"At today's spend, a 15% rise in view costs changes the year by {hit[(0, 15)] - hit[(0, 0)]:,.0f}; "
                     f"5 points less margin changes it by {hit[(-5, 0)] - hit[(0, 0)]:,.0f}.")
    owner.append("These come from a curve the data cannot pin down (see why_not_trusted). Use them for direction; a holdout test "
                 "gives the real number.")

    summary = {
        "status": "OK", "margin_mode": margin_mode, "owner_lines": owner,
        "stress_best_by_incrementality": best.to_dict("records"),
        "response_curve": {k: curve[k] for k in ("data_fits", "why_not_trusted", "band_used", "now", "by_elasticity", "robust_verdict", "next_test")},
        "last_12m_base": {"meta_spend": round(S12), "meta_value": round(V12), "purchases": round(P12), "aov": round(aov12),
                          "product_margin_net": round(prod_ratio, 3), "per_order_costs": round(oh_per_order),
                          "profit_after_ads_meta_claim": round(base),
                          "breakeven_product_margin": round(breakeven_margin, 3), "breakeven_cpa": round(breakeven_cpa)},
        "tornado": tor, "reallocation": re_rows,
    }
    (out / "scenarios_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str))
