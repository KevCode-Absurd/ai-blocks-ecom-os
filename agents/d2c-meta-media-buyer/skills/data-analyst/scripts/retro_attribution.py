"""Go back in time: which months and campaigns made gross profit, and which were ROAS traps?

Tiers and tags:
- POAS_EXACT / POAS_ESTIMATED / ROAS_MER_FALLBACK from the workspace (costs available).
- UTM_VERIFIED when real order lines carry utm_campaign ids; otherwise MARGIN_ESTIMATED:
  Meta-claimed value x the gross-profit ratio of the product the campaign sells (read from
  its name), else the month's store-wide ratio. With exact costs (POAS_EXACT) that ratio is
  measured from the store's own order lines for that product type and year; otherwise it comes
  from the category margin table less the average order-level costs.
Months before the store data use the average ratio of the months we have (tag RATIO_BACKFILLED).

    python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/retro_attribution.py clients/brand-01
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.founder import pack_breakeven
from core.engine.store_gp import monthly_gp, type_ratios
from core.engine.products import focus_from_name, matchers
from core.engine.workspace import Workspace

WINDOWS = {"lifetime": None, "last_12m": 12, "last_3m": 3}


def campaign_months(ws: Workspace) -> pd.DataFrame | None:
    d = ws.meta_table("insights_campaign_monthly.csv")
    if d is None:
        d = ws.meta_table("insights_campaign_daily.csv")
    if d is None:
        return None
    keep = [c for c in ("campaign_id", "campaign_name", "objective") if c in d.columns]
    num = [c for c in ("spend", "purchases", "purchase_value", "impressions", "link_clicks", "add_to_cart") if c in d.columns]
    d["campaign_id"] = d.campaign_id.astype(str)
    names = d.sort_values("month").groupby("campaign_id")[[c for c in keep if c != "campaign_id"]].last()
    agg = d.groupby(["campaign_id", "month"], as_index=False)[num].sum()
    return agg.merge(names, on="campaign_id", how="left")


def focus_of(name: str, ms=None):
    """(label, product_group, product_type) a campaign sells, read with the brand's own product types and synonyms."""
    hit = focus_from_name(name, ms or [])
    if hit:
        return hit[1], hit[0], hit[1]
    return "Mixed (catalogue/all products)", None, None


def run(path: str) -> dict:
    ws = Workspace(path)
    out = ws.outputs / "data-analyst"
    out.mkdir(parents=True, exist_ok=True)
    brain = ws.brain()
    target_roas = brain.get("economics", {}).get("target_roas") or 2.5
    store = monthly_gp(ws)
    meta, meta_src = ws.meta_account_monthly()
    tracker = ws.csv("inputs/business_tracker/monthly_tracker.csv")
    if meta is None:
        return {"status": "BLOCKED", "reason": "no Meta data", "data_request": "meta_insights_monthly"}
    mode = store.margin_mode.iloc[0] if store is not None else "ROAS_MER_FALLBACK"
    c = ws.costs()

    # ---- monthly ------------------------------------------------------------------------
    mo = meta.rename(columns={"spend": "meta_spend", "purchases": "meta_purchases", "purchase_value": "meta_value"})
    if store is not None:
        mo = mo.merge(store[["month", "sales", "orders", "gp", "gp_ratio", "product_ratio", "overhead_ratio", "gp_per_order",
                             "breakeven_roas", "mix_margin"]], on="month", how="left")
    if tracker is not None:
        mo = mo.merge(tracker[["month", "google_spend", "total_sales", "new_customers", "repeat_customers"]], on="month", how="left")
    avg_ratio = store.gp_ratio.mean() if store is not None else None
    mo["ratio_tag"] = mo.gp_ratio.notna().map({True: "STORE_MONTH", False: "RATIO_BACKFILLED"}) if store is not None else "NONE"
    if store is not None:
        mo["gp_ratio_used"] = mo.gp_ratio.fillna(avg_ratio)
        mo["meta_claimed_gp"] = mo.meta_value * mo.gp_ratio_used
        mo["poas_meta_claim"] = mo.meta_claimed_gp / mo.meta_spend
        all_ads = mo.meta_spend + mo.get("google_spend", pd.Series(0.0, index=mo.index)).fillna(0)
        mo["poas_blended_all_ads"] = mo.gp / all_ads
        mo["mer_all_ads"] = mo.sales / all_ads
        mo["meta_share_of_orders_pct"] = 100 * mo.meta_purchases / mo.orders
    mo["meta_roas"] = mo.meta_value / mo.meta_spend
    mo["meta_cpa"] = mo.meta_spend / mo.meta_purchases
    if "poas_meta_claim" in mo:
        mo["roas_trap"] = (mo.meta_roas >= target_roas) & (mo.poas_meta_claim < 1)
    mo = mo.sort_values("month")
    mo.to_csv(out / "retro_monthly.csv", index=False)

    # ---- campaigns ----------------------------------------------------------------------
    cm = campaign_months(ws)
    camp_rows = []
    if cm is not None:
        ratio_by_month = mo.set_index("month").get("gp_ratio_used")
        overhead = store.overhead_ratio.mean() if store is not None else None
        mt = ws.margins()
        ms = matchers(ws.root)
        measured = None
        if store is not None and store.get("gp_source", pd.Series([""])).iloc[0] == "order_lines":
            tr = type_ratios(ws.lines_with_gp()[0], min_sales=500_000)   # too few sales -> fall back to all years
            measured = {(r.year, str(r.product_group).lower(), str(r.product_type).lower()): r.gp_ratio for r in tr.itertuples()}
        last = sorted(cm.month.unique())
        for cid, g in cm.groupby("campaign_id"):
            name = g.campaign_name.dropna().iloc[-1] if g.campaign_name.notna().any() else cid
            label, group, ptype = focus_of(name, ms)
            if measured is not None and group:
                gk, tk = str(group).lower(), str(ptype).lower()
                fallback = ratio_by_month.reindex(g.month).fillna(avg_ratio).values if ratio_by_month is not None else float("nan")
                every = measured.get(("all", gk, tk))
                ratio_series = pd.Series([measured.get((m[:4], gk, tk), every) for m in g.month], index=g.index, dtype=float)
                ratio_series = ratio_series.fillna(pd.Series(fallback, index=g.index))
                basis = f"{label} measured profit ratio"
            elif mt is not None and group:
                ratio_series = pd.Series(mt.margin(group, ptype) / (1 + c.tax_pct) - overhead, index=g.index)
                basis = f"{label} margin"
            elif ratio_by_month is not None:
                ratio_series = g.month.map(ratio_by_month).fillna(avg_ratio)
                basis = "month's store mix"
            else:
                ratio_series = None
                basis = "no costs"
            g = g.assign(est_gp=g.purchase_value * ratio_series if ratio_series is not None else float("nan"))
            row = {"campaign_id": cid, "campaign_name": name, "objective": g.objective.iloc[-1] if "objective" in g else None,
                   "focus": label, "margin_basis": basis, "first_month": g.month.min(), "last_month": g.month.max(),
                   "months_active": g.month.nunique(), "attribution_tag": "MARGIN_ESTIMATED", "margin_mode": mode}
            for wname, n in WINDOWS.items():
                gg = g if n is None else g[g.month.isin(last[-n:])]
                sp, val, pur, gp = gg.spend.sum(), gg.purchase_value.sum(), gg.purchases.sum(), gg.est_gp.sum()
                row.update({f"{wname}_spend": sp, f"{wname}_purchases": pur, f"{wname}_value": val,
                            f"{wname}_roas": val / sp if sp else None, f"{wname}_est_gp": gp,
                            f"{wname}_poas": gp / sp if sp else None, f"{wname}_gp_after_ads": gp - sp,
                            f"{wname}_roas_trap": bool(sp and val / sp >= target_roas and gp / sp < 1)})
            camp_rows.append(row)
    camp = pd.DataFrame(camp_rows).sort_values("lifetime_spend", ascending=False) if camp_rows else pd.DataFrame()
    camp.to_csv(out / "retro_campaigns.csv", index=False)

    # ---- summary ------------------------------------------------------------------------
    def tot(df, col):
        return float(df[col].sum()) if col in df else None
    s = {"status": "OK", "margin_mode": mode, "meta_source": meta_src, "target_roas_for_traps": target_roas,
         "months": [mo.month.min(), mo.month.max()], "meta_spend": tot(mo, "meta_spend"), "meta_value": tot(mo, "meta_value"),
         "meta_roas": tot(mo, "meta_value") / tot(mo, "meta_spend")}
    if store is not None:
        both = mo[mo.gp.notna()]
        s.update({
            "store_window": [both.month.min(), both.month.max()],
            "store_gp_per_order": float(both.gp.sum() / both.orders.sum()),
            "store_gp_margin": float(both.gp.sum() / both.sales.sum()),
            "breakeven_roas": float(both.sales.sum() / both.gp.sum()),
            "poas_meta_claim": float((both.meta_value * both.gp_ratio).sum() / both.meta_spend.sum()),
            "poas_blended_all_ads": float(both.gp.sum() / (both.meta_spend + both.get("google_spend", pd.Series(0.0, index=both.index)).fillna(0)).sum()),
            "roas_trap_months": int(mo.get("roas_trap", pd.Series(dtype=bool)).sum()), "months_total": int(len(mo)),
        })
    fbe = pack_breakeven(ws.root)   # founder mode: the founder engine's measured current break-even is the bar
    if fbe:
        s["store_breakeven_roas"] = s.get("breakeven_roas")
        s["breakeven_roas"] = fbe
        s["breakeven_source"] = "founder engine, current break-even (outputs/founder/report.json break_even.current)"
    if len(camp):
        for w in WINDOWS:
            live = camp[camp[f"{w}_spend"] > 0]
            s[f"campaigns_{w}"] = {
                "count": int(len(live)), "spend": float(live[f"{w}_spend"].sum()),
                "poas_ge_1": int((live[f"{w}_poas"] >= 1).sum()), "poas_ge_1_spend": float(live.loc[live[f"{w}_poas"] >= 1, f"{w}_spend"].sum()),
                "roas_traps": int(live[f"{w}_roas_trap"].sum()), "roas_trap_spend": float(live.loc[live[f"{w}_roas_trap"], f"{w}_spend"].sum()),
                "est_gp_after_ads": float(live[f"{w}_gp_after_ads"].sum()),
            }
        top = camp.sort_values("lifetime_gp_after_ads", ascending=False)
        cols = ["campaign_name", "focus", "lifetime_spend", "lifetime_roas", "lifetime_poas", "lifetime_gp_after_ads", "last_month"]
        s["best_campaigns"] = top.head(8)[cols].round(2).to_dict("records")
        s["worst_campaigns"] = top.tail(8)[cols].round(2).to_dict("records")
        by_focus = camp.groupby("focus").agg(spend=("lifetime_spend", "sum"), value=("lifetime_value", "sum"), gp=("lifetime_est_gp", "sum"))
        by_focus["roas"] = by_focus.value / by_focus.spend
        by_focus["poas"] = by_focus.gp / by_focus.spend
        s["by_focus"] = by_focus.reset_index().round(2).to_dict("records")
    (out / "retro_summary.json").write_text(json.dumps(s, indent=2, default=str), encoding="utf-8")
    return s


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str))
