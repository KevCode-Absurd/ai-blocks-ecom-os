"""What makes an ad make money for this brand: funnel decomposition, attention regressions, trait effects.

    python agents/d2c-meta-media-buyer/skills/creative-intel/scripts/creative_regression.py clients/brand-01 [--min-spend 40000]

Reads  meta/insights_ad_monthly.csv, meta/creatives.csv (structure pull), creative_library/tags/*.json
       (Gemini labels, optional), inputs/category_margins.csv, inputs/cost_assumptions.csv.
Writes outputs/creative-intel/
  ads_scored.csv          one row per ad over the spend floor: metrics, estimated gross profit, copy features, tags
  funnel_decomposition.json  why one ad's CPA differs from another's: CPM vs click rate vs conversion rate
  attention.json          hook rate and hold rate -> click rate, conversion rate, ROAS (weighted regressions)
  hook_quintiles.csv      ROAS / CPA / POAS by hook-rate fifth (videos)
  trait_effects.csv       every trait value vs the rest: spend-weighted ROAS ratio with bootstrap 90% CI,
                          FDR-controlled "discovery" flag, plus hook/hold/POAS
  trait_model.json        one weighted regression of log ROAS on the strongest traits together (controls for role/year)
  fatigue.csv             click rate and ROAS by months since launch, relative to month 1
  creative_regression.json  the summary the skill reads

Definitions: hook rate = 2-second continuous plays / impressions (Meta no longer returns 3-second plays
per ad); hold rate = ThruPlays / 2-second plays. Spend-weighted throughout so tiny ads do not dominate.
The model never computes any of this; it reads the JSON and writes the narrative.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.metrics import current  # noqa: E402
from core.engine.stats import bh, ols, wcorr, weighted_ratio_ci  # noqa: E402
from core.engine.tuning import Tuning  # noqa: E402
from core.engine.workspace import Workspace  # noqa: E402

MIN_N, MIN_SP, FDR = 5, 200_000, 0.10  # set from tuning.yaml in run()
SUM = ["spend", "impressions", "link_clicks", "landing_page_views", "add_to_cart", "initiate_checkout", "purchases",
       "purchase_value", "video_plays", "video_2s_continuous_plays", "thruplays", "video_p25", "video_p50", "video_p75", "video_p100"]
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿⭐✨]")
FESTIVALS = {"valentine": r"valentin", "akshaya_tritiya": r"akshay", "diwali": r"diwali|dhanteras|deepavali", "rakhi": r"rakhi|raksha",
             "karwa_chauth": r"karwa", "black_friday": r"black friday|bfcm", "wedding": r"wedding|bride|bridal", "gifting": r"gift",
             "eoss": r"end of season|eoss"}


def role(name: str, fmt: str) -> str:
    n = f"{name} {fmt}".lower()
    if re.search(r"\bbof\b|retarget|\brt\b|atc|visitor|engag|warm|\bmof\b|existing", n):
        return "retargeting"
    if re.search(r"catalog|catalogue|dpa|product set|advantage\+ catalog", n):
        return "catalogue"
    return "prospecting"


def copy_features(text: str) -> dict:
    t = str(text or "")
    low = t.lower()
    pcts = [int(x) for x in re.findall(r"(\d{1,2})\s?%", t)]
    first = t.strip().split("\n")[0] if t.strip() else ""
    f = {
        "copy_words": len(re.findall(r"\w+", t)),
        "copy_first_line_words": len(re.findall(r"\w+", first)),
        "copy_emojis": len(EMOJI.findall(t)),
        "copy_question": "?" in first,
        "copy_discount_pct": max(pcts) if pcts else 0,
        "copy_offer": bool(pcts) or bool(re.search(r"\boff\b|sale|discount|free |code |coupon", low)),
        "copy_review_quote": bool(re.search(r"[\"“”].{20,}[\"“”]|⭐", t)),
        "copy_customer_count": bool(re.search(r"\d[\d,]*\+?\s*(happy )?customers", low)),
        "copy_certification": bool(re.search(r"\bbis\b|hallmark|igi|certif", low)),
        "copy_guarantee": bool(re.search(r"return|exchange|buyback|refund", low)),
        "copy_emi": "emi" in re.findall(r"\b\w+\b", low),
        "copy_urgency": bool(re.search(r"last \d+ hours|last day|ends|only|hurry|almost here|limited|final", low)),
        "copy_checklist": t.count("✔") + t.count("✅"),
        "copy_price": bool(re.search(r"₹\s?\d|rs\.?\s?\d|under \d", low)),
        "copy_handcrafted": bool(re.search(r"handcraft|handmade|crafts", low)),
    }
    fest = [k for k, rx in FESTIVALS.items() if re.search(rx, low)]
    f["copy_occasion"] = fest[0] if fest else "none"
    return f


def load(ws: Workspace, min_spend: float) -> pd.DataFrame:
    m = ws.csv("meta/insights_ad_monthly.csv")
    cr = ws.csv("meta/creatives.csv")
    if m is None or cr is None:
        raise SystemExit("needs meta/insights_ad_monthly.csv and meta/creatives.csv (structure pull)")
    for c in SUM:
        if c not in m:
            m[c] = 0.0
    m["ad_id"] = m.ad_id.astype(str)
    m["w_watch"] = m.video_avg_watch_time_s.fillna(0) * m.video_plays.fillna(0)
    a = m.groupby("ad_id").agg(**{c: (c, "sum") for c in SUM}, w_watch=("w_watch", "sum"), first_month=("month", "min"),
                               last_month=("month", "max"), months=("month", "nunique"), ad_name=("ad_name", "last"),
                               campaign_name=("campaign_name", "last"), adset_name=("adset_name", "last")).reset_index()
    a = a[a.spend >= min_spend].copy()
    cr["ad_id"] = cr.ad_id.astype(str)
    keep = ["ad_id", "format", "primary_text", "headline", "cta", "video_ids", "video_lengths_s", "image_hash", "product_set_id",
            "n_primary_texts", "n_videos", "n_images", "n_carousel_cards", "advantage_plus_creative_on"]
    a = a.merge(cr[[c for c in keep if c in cr]].drop_duplicates("ad_id"), on="ad_id", how="left")
    # derived metrics
    a["roas"] = a.purchase_value / a.spend
    a["cpa"] = a.spend / a.purchases.replace(0, np.nan)
    a["cpm"] = 1000 * a.spend / a.impressions
    a["ctr"] = a.link_clicks / a.impressions
    a["cvr"] = a.purchases / a.link_clicks.replace(0, np.nan)
    a["lpv_rate"] = a.landing_page_views / a.link_clicks.replace(0, np.nan)
    a["atc_rate"] = a.add_to_cart / a.landing_page_views.replace(0, np.nan)
    # Hook and hold. Best available definition wins and is recorded per ad:
    #   3s  = 3-second plays / impressions (creative_library/ad_lifetime.csv if the pull got it)
    #   2s  = 2-second continuous plays / impressions
    #   p25 = plays reaching 25% / impressions (proxy; depends on length, so models control for length)
    # Hold = ThruPlays / hook plays for 3s/2s; p75 / p25 for the proxy. video_plays is not used: it counts autoplay starts.
    a["is_video"] = (a.format.astype(str) == "video") | (a.video_p25 > 0.005 * a.impressions)
    lt = ws.csv("creative_library/ad_lifetime.csv")
    three = None
    if lt is not None:
        # 3-second plays: a direct column if the pull has one, else spend / cost-per-3s-play (matches ad-set totals within ~2%)
        col = next((c for c in lt.columns if re.search(r"(video_)?3_?s(ec)?_plays|video_view$", c) and not c.startswith("cost")), None)
        if col and lt[col].fillna(0).sum() > 0:
            lt["ad_id"] = lt.ad_id.astype(str)
            three = lt.set_index("ad_id")[col]
    a["video_3s"] = a.ad_id.map(three) if three is not None else np.nan
    has3 = a.video_3s.fillna(0) > 0
    has2 = a.video_2s_continuous_plays.fillna(0) > 0
    a["hook_def"] = np.where(~a.is_video, None, np.where(has3, "3s", np.where(has2, "2s", "p25")))
    hook_plays = np.where(has3, a.video_3s, np.where(has2, a.video_2s_continuous_plays, a.video_p25))
    a["hook_rate"] = np.where(a.is_video, hook_plays / a.impressions, np.nan)
    a["hold_rate"] = np.where(a.is_video, np.where(a.hook_def == "p25", a.video_p75 / a.video_p25.replace(0, np.nan),
                                                    a.thruplays / pd.Series(hook_plays, index=a.index).replace(0, np.nan)), np.nan)
    a["hold_rate"] = a.hold_rate.replace([np.inf, -np.inf], np.nan).clip(upper=1)
    a["thruplay_rate"] = np.where(a.is_video, a.thruplays / a.impressions, np.nan)
    a["p50_rate"] = np.where(a.is_video, a.video_p50 / a.impressions, np.nan)
    a["avg_watch_s"] = np.where(a.is_video, a.w_watch / a.video_plays.replace(0, np.nan), np.nan)
    lens = pd.to_numeric(a.video_lengths_s.astype(str).str.extract(r"([\d.]+)", expand=False), errors="coerce")
    a["video_length_s"] = np.where(a.is_video, lens, np.nan)
    a["role"] = [role(f"{c} {s}", str(f)) for c, s, f in zip(a.campaign_name, a.adset_name, a.format)]
    a["year"] = a.first_month.str[:4]
    a["format"] = a.format.fillna("unknown")
    # named columns so the copy features exist even when no ad passed the spend floor
    feats = pd.DataFrame([copy_features(f"{h or ''}\n{p or ''}") for p, h in zip(a.primary_text, a.headline)], index=a.index,
                         columns=list(copy_features("")))
    a = pd.concat([a, feats], axis=1)
    a["copy_long"] = a.copy_words > a.copy_words.median()
    a["copy_has_discount"] = a.copy_discount_pct > 0
    return a


def add_gp(ws: Workspace, a: pd.DataFrame) -> pd.DataFrame:
    c = current(ws.costs())     # dated cost files give a list of periods: score ads on today's costs
    mt = ws.margins()
    cats = []
    if mt is not None:
        cats = sorted({pt for _, pt, _ in mt.rows if pt != "*"})
    if not cats:
        cm = ws.csv("inputs/category_margins.csv")
        cats = [x for x in cm.product_type.unique() if x != "*"] if cm is not None and "product_type" in cm else []

    def cat_of(r):
        if isinstance(r.get("tag_product_category"), str) and r["tag_product_category"] not in ("mixed", "none", "nan"):
            return r["tag_product_category"]
        txt = f"{r['ad_name']} {r['campaign_name']} {r['adset_name']} {r.get('headline') or ''}".lower()
        for k in cats:
            stem = str(k).lower().rstrip("s")
            if stem and stem in txt:
                return k
        return "mixed"

    a["product_category"] = [cat_of(r) for r in a.to_dict("records")]

    def margin(cat):
        if mt is None:
            return 0.2
        try:
            return mt.margin("*", cat if cat != "mixed" else "*")
        except Exception:
            return 0.2

    a["margin"] = a.product_category.map(margin)
    net = a.purchase_value / (1 + c.tax_pct)
    a["est_gp"] = net * a.margin - a.purchases * (c.per_order_fixed) - net * c.gateway_pct - a.spend
    a["est_poas"] = (a.est_gp + a.spend) / a.spend
    return a


def manifest_assets(ws: Workspace) -> dict[str, list[str]]:
    """ad_id -> asset stems in priority order (the ad's own media, then posters). Catalogue previews are
    skipped: they show whatever products the catalogue served, not the ad's creative."""
    man = ws.csv("creative_library/manifest.csv")
    if man is None:
        return {}
    out = {}
    for r in man.to_dict("records"):
        stems = []
        for col in ("local_files", "poster_files"):
            v = r.get(col)
            if isinstance(v, str):
                stems += [Path(x).stem for x in v.split("|") if x and not Path(x).name.startswith("dpa_preview_")]
        out[str(r["ad_id"])] = stems
    return out


def add_tags(ws: Workspace, a: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    tdir = ws.root / "creative_library/tags"
    tags = {}
    if tdir.exists():
        for p in tdir.glob("*.json"):
            try:
                tags[p.stem] = json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
    if not tags:
        return a, 0

    man = manifest_assets(ws)

    def first_asset(r):
        for stem in man.get(str(r["ad_id"]), []):
            if stem in tags:
                return stem
        for col in ("video_ids", "image_hash"):
            v = r.get(col)
            if isinstance(v, str) and v.strip():
                for x in re.split(r"[;,|\s]+", v):
                    if x in tags:
                        return x
        return None

    a["asset_id"] = [first_asset(r) for r in a.to_dict("records")]
    fields = [k for k in next(iter(tags.values())) if not k.startswith("_")]
    for f in fields:
        a[f"tag_{f}"] = a.asset_id.map(lambda x: tags.get(x, {}).get(f) if x else None)
    return a, int(a.asset_id.notna().sum())


TRAIT_COLS = ["trait", "value", "ads", "spend", "spend_share", "roas", "roas_rest", "roas_ratio", "ci90_lo", "ci90_hi", "p", "est_poas",
              "cpa", "ctr_pct", "hook_rate", "hold_rate", "discovery_fdr10", "direction"]
QUINT_COLS = ["hook_quintile", "ads", "hook_from", "hook_to", "spend", "value", "purchases", "gp", "link_clicks", "impressions", "p25",
              "p75", "thru", "roas", "cpa", "est_poas", "ctr", "hold_rate_p75_over_p25", "thruplay_rate"]


def funnel_decomp(a: pd.DataFrame) -> dict:
    d = a[(a.purchases > 0) & (a.link_clicks > 0)]
    if len(d) < 3:
        return {"ads": int(len(d)), "status": "too few ads with purchases to split CPA (needs 3)"}
    lc, lm, lt, lv = np.log(d.cpa), np.log(d.cpm), -np.log(d.ctr), -np.log(d.cvr)
    w = d.spend
    var = np.cov(lc, lc, aweights=w)[0, 1]
    if not var > 0:
        return {"ads": int(len(d)), "status": "the ads' CPAs do not differ, so there is no gap to split"}
    share = {k: float(np.cov(x, lc, aweights=w)[0, 1] / var) for k, x in (("cpm", lm), ("click_rate", lt), ("conversion_rate", lv))}
    return {"ads": int(len(d)), "share_of_cpa_variation": {k: round(v, 3) for k, v in share.items()},
            "reading": "Shares add to 1. The biggest share is where ads differ most: "
                       + max(share, key=share.get).replace("_", " ") + " drives most of the gap between cheap and expensive purchases.",
            "spread": {"cpm_p10_p90": [round(float(d.cpm.quantile(q))) for q in (0.1, 0.9)],
                       "ctr_pct_p10_p90": [round(100 * float(d.ctr.quantile(q)), 2) for q in (0.1, 0.9)],
                       "cvr_pct_p10_p90": [round(100 * float(d.cvr.quantile(q)), 2) for q in (0.1, 0.9)]}}


def attention(a: pd.DataFrame) -> tuple[dict, pd.DataFrame]:
    v = a[a.is_video & a.hook_rate.notna() & a.hold_rate.notna() & (a.purchases > 0)].copy()
    out = {"video_ads": int(len(v))}
    if len(v) < 12:
        out["status"] = "too few video ads"
        return out, pd.DataFrame()
    z = lambda s: (s - np.average(s, weights=v.spend)) / np.sqrt(np.cov(s, aweights=v.spend))
    roles = [r for r in sorted(v.role.unique())[1:]]
    ln = np.log(v.video_length_s.fillna(v.video_length_s.median()).clip(lower=3))
    base = [np.ones(len(v)), z(v.hook_rate), z(v.hold_rate), ln.values] + [(v.role == r).astype(float) for r in roles]
    names = ["const", "hook_z", "hold_z", "log_length"] + [f"role_{r}" for r in roles]
    out["hook_definition"] = v.hook_def.value_counts().to_dict()
    X = np.column_stack(base)
    for ylab, y in (("log_click_rate", np.log(v.ctr)), ("log_conversion_rate", np.log(v.cvr)), ("log_roas", np.log(v.roas)),
                    ("log_cpa", np.log(v.cpa))):
        m = ols(y, X, names, w=v.spend)
        out[ylab] = {k: m["coef"][k] for k in ("hook_z", "hold_z")} | {"r2": m["r2"], "n": m["n"]}
    out["correlations_spend_weighted"] = {
        "hook_vs_ctr": round(wcorr(v.hook_rate, v.ctr, v.spend), 3), "hold_vs_cvr": round(wcorr(v.hold_rate, v.cvr, v.spend), 3),
        "hook_vs_roas": round(wcorr(v.hook_rate, v.roas, v.spend), 3), "hold_vs_roas": round(wcorr(v.hold_rate, v.roas, v.spend), 3)}
    out["reading"] = ("Coefficients are log changes for one standard deviation more hook or hold: 0.10 is about +10%. "
                      f"One SD of hook rate is {100 * np.sqrt(np.cov(v.hook_rate, aweights=v.spend)):.1f} points; "
                      f"one SD of hold rate is {100 * np.sqrt(np.cov(v.hold_rate, aweights=v.spend)):.1f} points.")
    v["hook_quintile"] = pd.qcut(v.hook_rate.rank(method="first"), 5, labels=["Q1 lowest", "Q2", "Q3", "Q4", "Q5 highest"])
    q = v.groupby("hook_quintile", observed=True).agg(ads=("ad_id", "size"), hook_from=("hook_rate", "min"), hook_to=("hook_rate", "max"),
                                                       spend=("spend", "sum"), value=("purchase_value", "sum"), purchases=("purchases", "sum"),
                                                       gp=("est_gp", "sum"), link_clicks=("link_clicks", "sum"), impressions=("impressions", "sum"),
                                                       p25=("video_p25", "sum"), p75=("video_p75", "sum"), thru=("thruplays", "sum")).reset_index()
    q["roas"], q["cpa"], q["est_poas"] = q.value / q.spend, q.spend / q.purchases, (q.gp + q.spend) / q.spend
    q["ctr"], q["hold_rate_p75_over_p25"], q["thruplay_rate"] = q.link_clicks / q.impressions, q.p75 / q.p25, q.thru / q.impressions
    out["hook_floor_top_two_fifths"] = round(float(q.hook_from.iloc[3]), 4)
    return out, q


def hook_hold(g: pd.DataFrame) -> tuple[float | None, float | None]:
    """Pooled hook rate (3-second plays / impressions) and hold rate (ThruPlays / 3-second plays) over the
    group's video ads with a 3-second count. None when the group has no such ads."""
    v = g[g.is_video & g.video_3s.notna() & (g.video_3s > 0)]
    if v.empty or v.impressions.sum() <= 0:
        return None, None
    return round(float(v.video_3s.sum() / v.impressions.sum()), 4), round(float(v.thruplays.sum() / v.video_3s.sum()), 4)


def trait_effects(a: pd.DataFrame) -> pd.DataFrame:
    free_text = {"tag_hook_note", "tag_hook_text_on_screen", "tag_offer_note", "tag_summary", "tag_transcript"}
    is_bool = lambda c: set(a[c].dropna().unique()) <= {True, False} and a[c].notna().any()
    tag_cols = [c for c in a.columns if c.startswith("tag_") and c not in free_text and not c.endswith("_score")
                and not pd.api.types.is_numeric_dtype(a[c].dropna().infer_objects())]
    bools = [c for c in a.columns if c.startswith("copy_") and is_bool(c)] + [c for c in tag_cols if is_bool(c)]
    cats = ["format", "role", "product_category", "copy_occasion"] + [c for c in tag_cols if not is_bool(c)]
    rows = []
    for col in cats + bools:
        vals = [True] if col in bools else a[col].dropna().unique()
        for val in vals:
            g = a[a[col] == val]
            r = a[(a[col] != val) & a[col].notna()] if col.startswith("tag_") else a[a[col] != val]  # tags: compare within tagged ads
            if len(g) < MIN_N or len(r) < MIN_N or g.spend.sum() < MIN_SP:
                continue
            ratio, lo, hi, p = weighted_ratio_ci(g.purchase_value, g.spend, r.purchase_value, r.spend)
            rows.append({"trait": col, "value": str(val), "ads": len(g), "spend": round(g.spend.sum()), "spend_share": round(g.spend.sum() / a.spend.sum(), 3),
                         "roas": round(g.purchase_value.sum() / g.spend.sum(), 2), "roas_rest": round(r.purchase_value.sum() / r.spend.sum(), 2),
                         "roas_ratio": round(ratio, 2), "ci90_lo": round(lo, 2), "ci90_hi": round(hi, 2), "p": round(p, 3),
                         "est_poas": round((g.est_gp.sum() + g.spend.sum()) / g.spend.sum(), 2),
                         "cpa": round(g.spend.sum() / max(g.purchases.sum(), 1)),
                         "ctr_pct": round(100 * g.link_clicks.sum() / g.impressions.sum(), 2),
                         "hook_rate": hook_hold(g)[0], "hold_rate": hook_hold(g)[1]})
    t = pd.DataFrame(rows)
    if len(t):
        t["discovery_fdr10"] = bh(t.p.values, FDR)
        t["direction"] = np.where(t.roas_ratio >= 1, "better", "worse")
        t = t.sort_values(["discovery_fdr10", "roas_ratio"], ascending=[False, False])
    return t


def trait_model(a: pd.DataFrame, t: pd.DataFrame) -> dict:
    d = a[a.purchases > 0].copy()
    top = t[t.discovery_fdr10].head(10) if len(t) else t
    cols, names = [np.ones(len(d))], ["const"]
    for r in top.itertuples():
        x = (d[r.trait].astype(str) == r.value).astype(float).values
        if 0 < x.sum() < len(d):
            cols.append(x)
            names.append(f"{r.trait}={r.value}")
    for rr in sorted(d.role.unique())[1:]:
        cols.append((d.role == rr).astype(float).values)
        names.append(f"control role={rr}")
    for y in sorted(d.year.unique())[1:]:
        cols.append((d.year == y).astype(float).values)
        names.append(f"control year={y}")
    if len(names) >= len(d) - 5:
        return {"status": "too many traits for the sample"}
    m = ols(np.log(d.roas.values), np.column_stack(cols), names, w=d.spend.values)
    return {"n": m["n"], "r2": m["r2"], "outcome": "log ROAS (0.10 = about +10%)",
            "traits": {k: v for k, v in m["coef"].items() if not k.startswith("control") and k != "const"},
            "controls": [k for k in names if k.startswith("control")]}


def fatigue(ws: Workspace, ads: pd.Series, min_spend: float = 40000) -> pd.DataFrame:
    m = ws.csv("meta/insights_ad_monthly.csv")
    m["ad_id"] = m.ad_id.astype(str)
    month_floor = min(5000.0, 0.5 * float(min_spend))   # a month counts once it has real spend; small accounts scale it down
    m = m[m.ad_id.isin(ads) & (m.spend > month_floor)].sort_values("month")
    m["age"] = m.groupby("ad_id").cumcount()
    m["ctr"] = m.link_clicks / m.impressions
    m["roas"] = m.purchase_value / m.spend
    first = m[m.age == 0].set_index("ad_id")[["ctr", "roas"]]
    m = m.merge(first.add_suffix("_m1"), left_on="ad_id", right_index=True, how="left")
    m["ctr_index"], m["roas_index"] = m.ctr / m.ctr_m1, m.roas / m.roas_m1.replace(0, np.nan)
    f = m.groupby("age").agg(ads=("ad_id", "nunique"), ctr_index=("ctr_index", "median"), roas_index=("roas_index", "median"),
                             spend=("spend", "sum")).reset_index().rename(columns={"age": "months_since_launch"})
    return f[f.ads >= MIN_N]


def run(path: str, min_spend: float | None) -> dict:
    global MIN_N, MIN_SP, FDR
    tune = Tuning(path)
    MIN_N, MIN_SP, FDR = tune.get("creative.trait_test_min_ads"), tune.get("creative.trait_test_min_spend"), tune.get("stats.false_discovery_rate")
    min_spend = tune.get("creative.library_min_spend") if min_spend is None else min_spend
    ws = Workspace(path)
    out = ws.outputs / "creative-intel"
    out.mkdir(parents=True, exist_ok=True)
    a = load(ws, min_spend)
    a, tagged = add_tags(ws, a)
    a = add_gp(ws, a)
    a.to_csv(out / "ads_scored.csv", index=False)
    if a.empty:
        # A young or small account: no ad has spent the floor yet. The empty table keeps later steps reading the same file.
        summary = {"status": "SKIPPED", "reason": f"no ad has spent the creative library floor ({min_spend:,.0f} lifetime, "
                                                    "tuning creative.library_min_spend) yet", "min_spend": min_spend, "ads": 0,
                   "ads_tagged_by_gemini": 0, "spend_covered": 0, "video_ads": 0, "funnel_decomposition": {},
                   "fatigue_ctr_half_life_months": None}
        (out / "creative_regression.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
        return summary
    fd = funnel_decomp(a)
    att, q = attention(a)
    t = trait_effects(a)
    tm = trait_model(a, t) if len(t) else {"status": "no traits"}
    fat = fatigue(ws, a.ad_id, min_spend)
    # empty parts keep their columns, and the summary says why each one is empty (a young account has few ads)
    if t.empty:
        t = pd.DataFrame(columns=TRAIT_COLS)
    if q.empty:
        q = pd.DataFrame(columns=QUINT_COLS)
    skipped = {}
    if fd.get("status"):
        skipped["funnel_decomposition"] = fd["status"]
    if att.get("status"):
        skipped["attention"] = f"{att['status']}: {att['video_ads']} video ads with hook, hold and purchases (needs 12)"
        skipped["hook_quintiles"] = skipped["attention"]
    if t.empty:
        skipped["trait_effects"] = (f"no trait has {MIN_N}+ ads and {MIN_SP:,.0f}+ spend on both sides "
                                    "(tuning creative.trait_test_min_ads, creative.trait_test_min_spend)")
    if tm.get("status"):
        skipped["trait_model"] = tm["status"]
    if fat.empty:
        skipped["fatigue"] = f"no month since launch has {MIN_N}+ ads with real spend"
    (out / "funnel_decomposition.json").write_text(json.dumps(fd, indent=2), encoding="utf-8")
    (out / "attention.json").write_text(json.dumps(att, indent=2), encoding="utf-8")
    q.to_csv(out / "hook_quintiles.csv", index=False)
    t.to_csv(out / "trait_effects.csv", index=False)
    (out / "trait_model.json").write_text(json.dumps(tm, indent=2), encoding="utf-8")
    fat.to_csv(out / "fatigue.csv", index=False)
    half = fat[fat.ctr_index < 0.7].months_since_launch.min() if len(fat) else None
    summary = {
        "status": "OK", "min_spend": min_spend, "ads": int(len(a)), "ads_tagged_by_gemini": tagged,
        "spend_covered": round(float(a.spend.sum())), "video_ads": int(a.is_video.sum()),
        "funnel_decomposition": fd, "attention": {k: v for k, v in att.items()},
        "hook_quintiles": q.round(4).to_dict("records") if len(q) else [],
        "top_traits_better": t[(t.direction == "better")].head(8).to_dict("records") if len(t) else [],
        "top_traits_worse": t[(t.direction == "worse")].sort_values("roas_ratio").head(8).to_dict("records") if len(t) else [],
        "trait_model": tm, "fatigue_ctr_half_life_months": None if half is None or half != half else int(half),
        "fatigue": fat.round(3).to_dict("records"), "skipped_parts": skipped,
        "notes": ["hook = 2-second continuous plays / impressions; hold = ThruPlays / 2-second plays",
                  "est_gp uses category margins (test values for the pilot) on Meta-claimed value",
                  "trait effects are associations across ads, not causal tests; 'discovery' = survives a 10% false-discovery bar"],
    }
    (out / "creative_regression.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace")
    ap.add_argument("--min-spend", type=float, default=None, help="default: tuning creative.library_min_spend")
    x = ap.parse_args()
    r = run(x.workspace, x.min_spend)
    print(json.dumps({k: r[k] for k in ("ads", "ads_tagged_by_gemini", "spend_covered", "video_ads", "funnel_decomposition",
                                         "fatigue_ctr_half_life_months")}, indent=2, default=str))
