"""Audiences: what has been tested, what has not, what holds up as spend grows, and which audience x age x
gender and audience x placement x format combinations earn most.

    python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/audience_scale.py clients/<brand>

Reads the warehouse only: main.adset_audiences (built by core.memory.derived), main.meta_daily_insights
(ad set days), raw.meta_ad_monthly_by_age_gender, raw.meta_ad_lifetime_by_placement, main.ad_elements.
Writes outputs/data-analyst/
  audience_coverage.csv     every audience family: spend, ad sets, months, last month, verdict
                            (never tried / under-tested / tested / scaled)
  audience_scale_curve.csv  audience type x spend level (the ad set's weekly spend as a multiple of its own usual
                            week): ROAS index against the ad set's own usual ROAS, after the account's week
  audience_cells.csv        audience type x age x gender, and audience type x placement x format (index, 90% range, firm)
  audience_scale.json       readings in words, untested ideas, elasticities, caveats

Index rules: see core/engine/cells.py. Warm audiences (retargeting, past buyers) always look better on Meta's
own numbers because many of those people would have bought anyway; their index is an upper bound.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.cells import cell_table, expected_by, say
from core.engine.stats import ols
from core.engine.tuning import Tuning

LAL_SEEDS = ["purchase", "add_to_cart", "visitors", "engagers"]
LAL_WIDTHS = ["0-2%", "up to 5%", "5-10%", "stacked 0-10%"]
SPEND_BANDS = [(0, 0.5, "under 0.5x"), (0.5, 0.8, "0.5-0.8x"), (0.8, 1.25, "usual (0.8-1.25x)"), (1.25, 2, "1.25-2x"),
               (2, 4, "2-4x"), (4, 1e9, "over 4x")]


def _con(root: Path):
    from core.memory import warehouse
    return warehouse.connect(root / "warehouse.duckdb", read_only=True)


def _num(df, cols):
    for c in cols:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
    return df


def load(root: Path) -> dict:
    from core.memory import warehouse
    con = _con(root)
    try:
        aud = con.execute("SELECT * FROM main.adset_audiences").df()
        days = con.execute("""SELECT date, entity_id AS adset_id, CAST(spend AS DOUBLE) AS spend,
                                     CAST(purchase_value AS DOUBLE) AS "value", CAST(purchases AS DOUBLE) AS purchases
                              FROM main.meta_daily_insights WHERE level = 'adset' AND spend > 0""").df()
        acct = con.execute("""SELECT date, CAST(spend AS DOUBLE) AS spend, CAST(purchase_value AS DOUBLE) AS "value"
                              FROM main.meta_daily_insights WHERE level = 'account'""").df()
        # Breakdown pulls are optional: None when this brand has not pulled them yet (that view is then skipped)
        ag = con.execute("""SELECT month, adset_id, ad_id, age, gender, spend, purchase_value AS "value", purchases
                            FROM raw.meta_ad_monthly_by_age_gender""").df() \
            if warehouse.has_table(con, "raw.meta_ad_monthly_by_age_gender") else None
        pl = con.execute("""SELECT adset_id, ad_id, publisher_platform, platform_position, spend, purchase_value AS "value", purchases
                            FROM raw.meta_ad_lifetime_by_placement""").df() \
            if warehouse.has_table(con, "raw.meta_ad_lifetime_by_placement") else None
        fm = con.execute("SELECT ad_id, format FROM main.ad_elements").df()
    finally:
        con.close()
    for d in (x for x in (ag, pl) if x is not None):
        _num(d, ["spend", "value", "purchases"])
        d["adset_id"] = d.adset_id.astype(str)
    aud["adset_id"] = aud.adset_id.astype(str)
    days["adset_id"] = days.adset_id.astype(str)
    days["date"] = pd.to_datetime(days.date)
    acct["date"] = pd.to_datetime(acct.date)
    return {"aud": aud, "days": days, "acct": acct, "ag": ag, "pl": pl, "fmt": fm}


def families(a: pd.DataFrame) -> pd.DataFrame:
    """One row per ad set per family it belongs to (an ad set can sit in several families)."""
    rows = []
    t = a.audience_type.str.replace(" (suggested)", "", regex=False)
    tof = a.funnel_stage.eq("TOF")
    def add(mask, fam, group):
        for i in a.index[mask.fillna(False)]:
            rows.append({"adset_id": a.at[i, "adset_id"], "group": group, "family": fam})
    add(t.eq("broad") & a.advantage_audience.eq("off"), "broad, Advantage+ audience off", "broad")
    add(t.eq("broad") & a.advantage_audience.eq("on"), "broad, Advantage+ audience on", "broad")
    for st in ["single", "2-3", "4+"]:
        add(t.eq("interest") & a.interest_stack.eq(st), f"interests: {st}", "interest")
    for s in LAL_SEEDS + ["mixed", "other"]:
        for w in LAL_WIDTHS:
            add(t.eq("lookalike") & a.lal_seed.eq(s) & a.lal_width.eq(w), f"lookalike: {s} seed, {w}", "lookalike")
    win = pd.to_numeric(a.retarget_window_days, errors="coerce")
    for lo, hi, nm in [(0, 30, "up to 30 days"), (31, 90, "31-90 days"), (91, 180, "91-180 days"), (181, 10000, "over 180 days")]:
        add(t.eq("retargeting") & win.between(lo, hi), f"retargeting: {nm}", "retargeting")
    add(t.eq("past_buyers"), "past buyers", "retention")
    add(a.catalogue & tof, "catalogue ads to new people", "catalogue")
    add(a.catalogue & ~tof, "catalogue ads to warm people", "catalogue")
    add(tof & a.excludes_buyers, "prospecting that excludes past buyers", "exclusions")
    add(tof & ~a.excludes_buyers, "prospecting that does not exclude past buyers", "exclusions")
    for lo, hi, nm in [(18, 18, "18+"), (19, 24, "20-24+"), (25, 29, "25+"), (30, 34, "30+"), (35, 99, "35+")]:
        add(tof & a.age_min.between(lo, hi), f"age floor {nm}", "age")
    add(tof & (a.age_max < 65), "age ceiling under 65", "age")
    add(tof & a.gender_target.eq("women only"), "women only", "gender")
    add(tof & a.gender_target.eq("all genders"), "all genders", "gender")
    add(tof & a.placements.str.contains("advantage", case=False), "Advantage+ placements", "placements")
    add(tof & ~a.placements.str.contains("advantage", case=False), "manual placements", "placements")
    return pd.DataFrame(rows)


IDEAS = {  # families worth a test when never tried or under-tested (generic: any D2C brand on Meta)
    "lookalike: purchase seed, 0-2%": "a 1-2% lookalike of purchasers on its own, not stacked with wider slices",
    "lookalike: add_to_cart seed, 0-2%": "a 1-2% lookalike of add-to-cart visitors",
    "lookalike: purchase seed, 5-10%": "a wide 5-10% purchaser lookalike as a broad-like test",
    "lookalike: engagers seed, stacked 0-10%": "a lookalike of Instagram engagers",
    "interests: single": "one interest per ad set, to learn which interest carries the stack",
    "broad, Advantage+ audience on": "broad with Advantage+ audience on (Meta's default for sales)",
    "retargeting: up to 30 days": "a short 30-day visitor and cart window",
    "past buyers": "a past-buyer ad set for repeat and new launches",
    "prospecting that excludes past buyers": "prospecting with past buyers excluded, to see the true new-customer cost",
    "age floor 25+": "a 25+ or 30+ age floor on prospecting",
    "age floor 30+": "a 30+ age floor on prospecting",
    "age ceiling under 65": "an age ceiling, if older buyers convert poorly",
    "manual placements": "a manual Feed + Reels only placement test",
    "catalogue ads to new people": "catalogue (DPA) ads to broad new audiences",
}


def _group(family: str) -> str:
    for pre, g in (("lookalike", "lookalike"), ("interests", "interest"), ("broad", "broad"), ("retargeting", "retargeting"),
                   ("past buyers", "retention"), ("catalogue", "catalogue"), ("prospecting", "exclusions"), ("age", "age"),
                   ("manual placements", "placements"), ("advantage+ placements", "placements"), ("women", "gender"), ("all genders", "gender")):
        if family.lower().startswith(pre):
            return g
    return "other"


def coverage(a: pd.DataFrame, days: pd.DataFrame, cpa: float) -> pd.DataFrame:
    fam = families(a)
    per = days.groupby("adset_id").agg(spend=("spend", "sum"), value=("value", "sum"), purchases=("purchases", "sum"),
                                       first=("date", "min"), last=("date", "max"),
                                       months=("date", lambda s: s.dt.to_period("M").nunique()))
    f = fam.merge(per, left_on="adset_id", right_index=True, how="left").fillna({"spend": 0, "value": 0, "purchases": 0})
    g = f.groupby(["group", "family"]).agg(adsets=("adset_id", "nunique"), spend=("spend", "sum"), value=("value", "sum"),
                                           purchases=("purchases", "sum"), months=("months", "max"),
                                           last=("last", "max")).reset_index()
    allf = pd.DataFrame([(grp, nm) for grp, nm in
                         [("lookalike", f"lookalike: {s} seed, {w}") for s in LAL_SEEDS for w in LAL_WIDTHS]
                         + [("interest", f"interests: {x}") for x in ["single", "2-3", "4+"]]
                         + [(_group(k), k) for k in IDEAS]],
                        columns=["group", "family"]).drop_duplicates("family")
    g = allf.merge(g, on=["group", "family"], how="outer").drop_duplicates("family")
    g[["adsets", "spend", "value", "purchases"]] = g[["adsets", "spend", "value", "purchases"]].fillna(0)
    tot = g.loc[~g.group.isin(["age", "gender", "placements", "exclusions"]), "spend"].sum()
    def verdict(r):
        if r.spend <= 0:
            return "never tried"
        if r.spend < 3 * cpa:
            return "under-tested"
        if (r.months or 0) >= 3 and r.spend >= 0.05 * tot:
            return "scaled"
        return "tested"
    g["verdict"] = g.apply(verdict, axis=1)
    g["roas"] = (g.value / g.spend.replace(0, np.nan)).round(2)
    g["last_month"] = pd.to_datetime(g["last"]).dt.strftime("%Y-%m")
    g["test_idea"] = g.apply(lambda r: IDEAS.get(r.family) if r.verdict in ("never tried", "under-tested") else None, axis=1)
    return g.drop(columns="last").sort_values(["group", "spend"], ascending=[True, False]).reset_index(drop=True)


def scale_curve(a: pd.DataFrame, days: pd.DataFrame, acct: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Ad set weeks. Expected value = spend x the ad set's own ROAS over its life x how the account's ROAS that week
    compared with its average, so a sale week does not look like a scale win. Spend level = the week's spend as
    a multiple of the ad set's median week."""
    d = days.copy()
    d["week"] = d.date.dt.to_period("W").dt.start_time
    w = d.groupby(["adset_id", "week"], as_index=False)[["spend", "value", "purchases"]].sum()
    aw = acct.assign(week=acct.date.dt.to_period("W").dt.start_time).groupby("week")[["spend", "value"]].sum()
    aw["f"] = (aw.value / aw.spend) / (aw.value.sum() / aw.spend.sum())
    w = w.merge(aw[["f"]], left_on="week", right_index=True, how="left").fillna({"f": 1})
    life = w.groupby("adset_id")[["spend", "value"]].sum()
    life["roas_life"] = life.value / life.spend
    w = w.merge(life[["roas_life"]], left_on="adset_id", right_index=True)
    med = w.groupby("adset_id").spend.median().rename("usual")
    nweeks = w.groupby("adset_id").size().rename("weeks")
    w = w.merge(med, left_on="adset_id", right_index=True).merge(nweeks, left_on="adset_id", right_index=True)
    w = w[(w.weeks >= 4) & (w.usual > 0)]
    w["mult"] = w.spend / w.usual
    w["level"] = pd.cut(w.mult, [b[0] for b in SPEND_BANDS] + [1e9], labels=[b[2] for b in SPEND_BANDS], right=False)
    w["expected"] = w.spend * w.roas_life * w.f
    w = w.merge(a[["adset_id", "audience_type"]], on="adset_id", how="left")
    w["audience_type"] = w.audience_type.fillna("unknown").str.replace(" (suggested)", "", regex=False)
    curve = cell_table(w, ["audience_type", "level"], "adset_id", min_spend=0, min_units=3)
    el = {}
    for t, g in w[w.expected > 0].groupby("audience_type"):
        g = g[(g.value > 0)]
        if len(g) < 30:
            continue
        y = np.log(g.value / g.expected)
        X = np.column_stack([np.ones(len(g)), np.log(g.mult)])
        m = ols(y, X, ["const", "log_mult"], w=g.expected.values)
        el[t] = {"weeks": int(len(g)), "adsets": int(g.adset_id.nunique()), "roas_elasticity": m["coef"]["log_mult"]["b"],
                 "ci95": [m["coef"]["log_mult"]["lo"], m["coef"]["log_mult"]["hi"]],
                 "say": f"each doubling of an ad set's weekly spend moved its ROAS by "
                        f"{100 * (2 ** m['coef']['log_mult']['b'] - 1):+.0f}% (weeks with at least one purchase)"}
    return curve, el


CELL_COLS = ["view", "audience_type", "units", "spend", "value", "purchases", "roas", "index", "ci90_lo", "ci90_hi", "p",
             "firm", "share_of_spend"]


def cells(data: dict, a: pd.DataFrame, min_spend: float) -> pd.DataFrame:
    t = a[["adset_id", "audience_type"]].assign(audience_type=a.audience_type.str.replace(" (suggested)", "", regex=False))
    parts = []
    if data["ag"] is not None:
        ag = data["ag"].merge(t, on="adset_id", how="left")
        ag = ag[ag.spend > 0]
        ag["segment"] = ag.gender.astype(str) + " " + ag.age.astype(str)
        ag["expected"] = expected_by(ag, ["month", "segment"])        # same month, same age-gender
        c1 = cell_table(ag, ["audience_type", "segment"], "adset_id", min_spend)
        c1.insert(0, "view", "audience x age-gender (vs the same segment and month)")
        parts.append(c1)
    if data["pl"] is not None:
        pl = data["pl"].merge(t, on="adset_id", how="left").merge(data["fmt"], on="ad_id", how="left")
        pl = pl[pl.spend > 0]
        pl["placement"] = pl.publisher_platform.astype(str) + " " + pl.platform_position.astype(str)
        pl["expected"] = expected_by(pl, ["placement", "format"])     # same placement, same format
        c2 = cell_table(pl, ["audience_type", "placement", "format"], "adset_id", min_spend)
        c2.insert(0, "view", "audience x placement x format (vs the same placement and format)")
        parts.append(c2)
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=CELL_COLS)


def run(path: str) -> dict:
    root = Path(path).resolve()
    data = load(root)
    a, days = data["aud"], data["days"]
    tot_sp, tot_p = days.spend.sum(), days.purchases.sum()
    cpa = float(tot_sp / tot_p) if tot_p else 0.0
    min_spend = float(Tuning(root).get("audience.cell_min_cpa_multiple", 2)) * cpa
    out = root / "outputs" / "data-analyst"
    out.mkdir(parents=True, exist_ok=True)
    cov = coverage(a, days, cpa)
    curve, el = scale_curve(a, days, data["acct"])
    cl = cells(data, a, min_spend)
    cov.to_csv(out / "audience_coverage.csv", index=False)
    curve.to_csv(out / "audience_scale_curve.csv", index=False)
    cl.to_csv(out / "audience_cells.csv", index=False)
    firm = cl[cl.firm.astype(bool)] if not cl.empty else cl
    res = {"status": "OK", "account_cpa": round(cpa), "cell_min_spend": round(min_spend),
           "coverage": {v: cov.loc[cov.verdict == v, "family"].tolist() for v in ["scaled", "tested", "under-tested", "never tried"]},
           "test_ideas": cov.dropna(subset=["test_idea"])[["family", "verdict", "test_idea"]].to_dict("records"),
           "scale_elasticity": el,
           "scale_curve": {t: {r["level"]: {"index": r["index"], "range": [r["ci90_lo"], r["ci90_hi"]], "adsets": r["units"]}
                               for r in g.to_dict("records")} for t, g in curve.groupby("audience_type")} if not curve.empty else {},
           "firm_cells": {
               "better": [say(r, ["audience_type", "segment"] if pd.notna(r.get("segment")) else ["audience_type", "placement", "format"])
                          for r in firm[firm["index"] > 1].sort_values("spend", ascending=False).head(15).to_dict("records")],
               "worse": [say(r, ["audience_type", "segment"] if pd.notna(r.get("segment")) else ["audience_type", "placement", "format"])
                         for r in firm[firm["index"] < 1].sort_values("spend", ascending=False).head(15).to_dict("records")]},
           "caveats": ["Meta-attributed value. Warm audiences (retargeting, past buyers) look better than they are: many of "
                       "those buyers would have bought anyway, so read their index as an upper bound.",
                       "Meta cannot split one ad set's results by age, gender and placement at once; the two views are separate.",
                       "With Advantage+ audience on, interests and lookalikes are suggestions and Meta may go wider."]}
    skipped = [f"audience x {nm} cells: no Meta {nm} breakdown pulled yet" for k, nm in (("ag", "age-gender"), ("pl", "placement"))
               if data[k] is None]
    if skipped:
        res.update(status="PARTIAL", skipped=skipped, data_request="meta_breakdowns")
    (out / "audience_scale.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return res


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    from core.engine import currency
    currency.set_default(currency.brand_currency(Path(sys.argv[1])))   # cell lines in the brand's money
    r = run(sys.argv[1])
    print(json.dumps({k: r[k] for k in ("coverage", "scale_elasticity", "firm_cells")}, indent=1, ensure_ascii=False)[:6000])
