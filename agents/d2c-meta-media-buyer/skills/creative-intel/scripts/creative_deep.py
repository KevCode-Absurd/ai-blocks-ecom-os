"""Creative intelligence, deep pass: what stops the scroll, what sells, for whom, where, in what script, with what copy.

    python agents/d2c-meta-media-buyer/skills/creative-intel/scripts/creative_deep.py clients/brand-01

Run after creative_regression.py (needs outputs/creative-intel/ads_scored.csv). Uses, when present:
  meta/insights_ad_monthly.csv                    month x ad results, to remove seasonality
  meta/insights_ad_lifetime_by_age_gender.csv     ad x age x gender (else meta/insights_ad_monthly_by_age_gender.csv)
  meta/insights_ad_lifetime_by_placement.csv      ad x placement
  meta/insights_ad_lifetime_by_asset.csv          ad x copy / media variant inside dynamic and Advantage+ ads
  creative_library/script_beats/*.json            Gemini script maps (gemini_script.py)
  meta/creatives.csv, creative_library/ad_lifetime.csv   every ad's copy and media, for same-media copy tests

Every comparison uses an index, not raw ROAS: value earned / value expected if each rupee had earned the ROAS of
the same month AND the same role (prospecting, retargeting, catalogue). 1.20 = 20% better than like-for-like.
Sale seasons and retargeting's easy buyers cancel out. 90% ranges come from resampling ads; "firm" survives the
false-discovery check (10%) across every comparison in that file.

Writes outputs/creative-intel/deep/
  creative_profiles.csv     every label value (hook, angle, talent, offer, script, length, copy...): hook rate,
                            hold rate, click rate, conversion, ROAS, index, gross profit
  hook_quadrants.csv        each hook type: does it stop the scroll (hook rate) and does it sell (index)?
  segment_traits.csv        label value x age-gender segment: index inside that segment
  placement_traits.csv      label value x placement: index inside that placement
  segment_mix.csv           where each label's spend lands (age-gender and placement shares)
  script_beats_compare.csv  each beat: share of top-third vs bottom-third ads that use it, median start second
  script_template.json      the beat order the top third of video ads share, with timings
  script_sequences.csv      opening sequences (first three distinct beats): ads, spend, index
  length_curve.csv          video length bands: hook, hold, ROAS, index
  copy_same_media.csv       the same image or video run with different primary texts: each copy's index
  copy_variants.csv         per-copy results inside dynamic / Advantage+ ads (Meta's asset breakdown)
  copy_models.json          copy features with media held fixed, and within the same angle
  deep_summary.json         readings for the agent and the dashboard
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from core.engine.stats import bh, month_adjusted_index, ols, weighted_ratio_ci  # noqa: E402
from core.engine.tuning import Tuning  # noqa: E402
from core.engine.workspace import Workspace  # noqa: E402
from creative_regression import copy_features, manifest_assets, role  # noqa: E402

MIN_ADS, MIN_SPEND, SEG_MIN, FDR, LIB_MIN = 3, 100_000, 50_000, 0.10, 40_000  # set from tuning.yaml in run()
CAT_DIMS = ["tag_hook_type", "tag_angle", "tag_talent", "tag_talent_age_band", "tag_offer_type", "tag_proof_type", "tag_occasion",
            "tag_production", "tag_aspect_ratio", "tag_length_bucket", "tag_text_density", "tag_tone", "tag_language",
            "tag_products_shown", "s_archetype", "s_hook_promise", "s_ending", "s_pacing", "s_product_by", "s_opening",
            "length_band", "format", "role", "product_category", "copy_occasion"]
BOOL_DIMS = ["tag_first_frame_product_visible", "tag_first_frame_face_visible", "tag_motion_in_first_second", "tag_voiceover",
             "tag_music", "tag_captions", "tag_logo_first_3s", "tag_cta_on_creative", "tag_price_shown",
             "s_has_social_proof", "s_has_credibility", "s_has_offer", "s_has_price", "s_has_cta", "s_has_try_on", "s_has_gift_moment",
             "copy_offer", "copy_review_quote", "copy_question", "copy_has_discount", "copy_long", "copy_emi", "copy_price",
             "copy_urgency", "copy_certification", "copy_guarantee", "copy_handcrafted"]
SEG_DIMS = ["tag_hook_type", "tag_angle", "tag_talent", "tag_offer_type", "tag_proof_type", "s_archetype", "s_hook_promise",
            "tag_aspect_ratio", "length_band", "format", "product_category", "tag_tone"]
LABEL = {"tag_": "", "s_": "script: ", "copy_": "copy: "}
COPY_X = ["c_long", "c_emojis", "c_question", "c_offer", "c_review_quote", "c_customer_count", "c_certification", "c_guarantee",
          "c_emi", "c_urgency", "c_checklist", "c_price", "c_handcrafted", "c_occasion"]


def nice(dim: str) -> str:
    for p, r in LABEL.items():
        if dim.startswith(p):
            return r + dim[len(p):].replace("_", " ")
    return dim.replace("_", " ")


def norm_hash(t) -> str | None:
    if not isinstance(t, str) or not t.strip():
        return None
    x = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", t).lower()).strip()
    return hashlib.sha1(x.encode("utf-8")).hexdigest()[:12]


def copy_x(text: str) -> dict:
    f = copy_features(text or "")
    return {"c_long": float(f["copy_words"] > 60), "c_emojis": float(f["copy_emojis"] >= 4), "c_question": float(bool(f["copy_question"])),
            "c_offer": float(bool(f["copy_offer"])), "c_review_quote": float(bool(f["copy_review_quote"])),
            "c_customer_count": float(bool(f["copy_customer_count"])), "c_certification": float(bool(f["copy_certification"])),
            "c_guarantee": float(bool(f["copy_guarantee"])), "c_emi": float(bool(f["copy_emi"])), "c_urgency": float(bool(f["copy_urgency"])),
            "c_checklist": float(f["copy_checklist"] >= 2), "c_price": float(bool(f["copy_price"])),
            "c_handcrafted": float(bool(f["copy_handcrafted"])), "c_occasion": float(bool(f["copy_occasion"]))}


# ---------------------------------------------------------------- per-ad index (month x role adjusted)

def ad_month_rows(ws: Workspace, roles: dict[str, str]) -> pd.DataFrame | None:
    m = ws.csv("meta/insights_ad_monthly.csv")
    if m is None:
        return None
    m["ad_id"] = m.ad_id.astype(str)
    for c in ("spend", "purchase_value"):
        m[c] = pd.to_numeric(m[c], errors="coerce").fillna(0)
    m["role"] = m.ad_id.map(roles).fillna("prospecting")
    return m[m.spend > 0][["ad_id", "month", "role", "spend", "purchase_value"]]


def ad_index(m: pd.DataFrame) -> pd.DataFrame:
    s = m.groupby(["month", "role"])[["purchase_value", "spend"]].sum()
    r = (s.purchase_value / s.spend).rename("r").reset_index()
    d = m.merge(r, on=["month", "role"])
    d["exp"] = d.spend * d.r
    g = d.groupby("ad_id").agg(value=("purchase_value", "sum"), expected=("exp", "sum"), spend_m=("spend", "sum")).reset_index()
    g["ad_index"] = g.value / g.expected.replace(0, np.nan)
    return g


# ---------------------------------------------------------------- script features

def script_features(ws: Workspace, ads: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    sdir = ws.root / "creative_library/script_beats"
    maps = {}
    if sdir.exists():
        for p in sdir.glob("*.json"):
            try:
                maps[p.stem] = json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
    man = manifest_assets(ws)
    pick = {}
    for ad in ads.ad_id:
        for stem in man.get(ad, []):
            if stem in maps:
                pick[ad] = stem
                break
    rows = []
    for ad, stem in pick.items():
        s = maps[stem]
        beats = [b for b in s.get("beats", []) if isinstance(b, dict)]
        seq = []
        for b in beats:
            if not seq or seq[-1] != b["beat"]:
                seq.append(b["beat"])
        kinds = {b["beat"] for b in beats}
        dur = float(s.get("duration_s") or (beats[-1]["end_s"] if beats else 0) or 0)
        tp = float(s.get("time_to_product_s", -1))
        rows.append({"ad_id": ad, "script_asset": stem, "s_archetype": s.get("archetype"), "s_hook_promise": s.get("hook_promise"),
                     "s_ending": s.get("ending"), "s_pacing": s.get("pacing"), "s_first_line": s.get("first_line"),
                     "s_opening": " > ".join(seq[:3]), "s_sequence": " > ".join(seq), "s_n_beats": len(beats),
                     "s_duration": dur, "s_time_to_product": tp, "s_time_to_offer": float(s.get("time_to_offer_s", -1)),
                     "s_time_to_cta": float(s.get("time_to_cta_s", -1)), "s_spoken_words": s.get("spoken_words"),
                     "s_product_by": "no clear product" if tp < 0 else ("in first 2s" if tp <= 2 else ("2-5s" if tp <= 5 else "after 5s")),
                     "s_has_social_proof": "social_proof" in kinds, "s_has_credibility": "credibility" in kinds,
                     "s_has_offer": "offer" in kinds, "s_has_price": "price" in kinds, "s_has_cta": "cta" in kinds,
                     "s_has_try_on": "try_on_or_styling" in kinds, "s_has_gift_moment": "gift_moment" in kinds,
                     "_beats": beats})
    return pd.DataFrame(rows), maps


# ---------------------------------------------------------------- profiles

def pooled(g: pd.DataFrame) -> dict:
    sp, imp = g.spend.sum(), g.impressions.sum()
    v = g[g.is_video & g.video_3s.notna() & (g.video_3s > 0)]
    return {"spend": sp, "hook_rate": float(v.video_3s.sum() / v.impressions.sum()) if len(v) and v.impressions.sum() else None,
            "hold_rate": float(v.thruplays.sum() / v.video_3s.sum()) if len(v) and v.video_3s.sum() else None,
            "ctr_pct": 100 * g.link_clicks.sum() / imp if imp else None,
            "cvr_pct": 100 * g.purchases.sum() / g.link_clicks.sum() if g.link_clicks.sum() else None,
            "roas": g.purchase_value.sum() / sp if sp else None, "cpa": sp / g.purchases.sum() if g.purchases.sum() else None,
            "est_poas": (g.est_gp.sum() + sp) / sp if sp and "est_gp" in g else None}


def profiles(a: pd.DataFrame, m: pd.DataFrame) -> pd.DataFrame:
    rows = []
    total = a.spend.sum()
    for dim in CAT_DIMS + BOOL_DIMS:
        if dim not in a:
            continue
        col = a[dim]
        if dim in BOOL_DIMS:
            col = col.map(lambda x: "yes" if x is True or x == 1 or str(x).lower() == "true" else ("no" if pd.notna(x) else None))
        lab = col.fillna("(not labelled)").astype(str)
        mm = m.merge(pd.DataFrame({"ad_id": a.ad_id, "_k": lab}), on="ad_id")
        idx = month_adjusted_index(mm, "_k", "ad_id", month=["month", "role"], min_units=MIN_ADS)
        for r in idx.to_dict("records"):
            val = r["_k"]
            if val == "(not labelled)" or (dim in BOOL_DIMS and val == "no"):
                continue
            g = a[lab == val]
            if g.spend.sum() < MIN_SPEND:
                continue
            p = pooled(g)
            rows.append({"dimension": nice(dim), "dim_key": dim, "value": val, "ads": len(g), "spend": round(p["spend"]),
                         "spend_share": round(p["spend"] / total, 3),
                         "hook_rate": None if p["hook_rate"] is None else round(p["hook_rate"], 4),
                         "hold_rate": None if p["hold_rate"] is None else round(p["hold_rate"], 4),
                         "ctr_pct": round(p["ctr_pct"], 2) if p["ctr_pct"] else None, "cvr_pct": round(p["cvr_pct"], 2) if p["cvr_pct"] else None,
                         "roas": round(p["roas"], 2), "cpa": round(p["cpa"]) if p["cpa"] else None,
                         "est_poas": round(p["est_poas"], 2) if p["est_poas"] else None,
                         "index": round(r["index"], 2), "ci90_lo": round(r["ci_lo"], 2), "ci90_hi": round(r["ci_hi"], 2), "p": round(r["p"], 3)})
    t = pd.DataFrame(rows)
    if len(t):
        t["firm"] = bh(t.p.values, FDR)
        t = t.sort_values(["dimension", "index"], ascending=[True, False])
    return t


def hook_quadrants(t: pd.DataFrame, a: pd.DataFrame) -> pd.DataFrame:
    h = t[(t.dim_key == "tag_hook_type") & t.hook_rate.notna()].copy()
    if h.empty:
        return h
    v = a[a.is_video & a.video_3s.notna() & (a.video_3s > 0)]
    base_hook = v.video_3s.sum() / v.impressions.sum()
    h["stops_scroll"] = h.hook_rate >= base_hook
    h["sells"] = h["index"] >= 1
    h["quadrant"] = np.select([h.stops_scroll & h.sells, h.stops_scroll & ~h.sells, ~h.stops_scroll & h.sells],
                              ["stops and sells", "stops, does not sell", "sells without stopping many"], "neither")
    h["account_video_hook_rate"] = round(base_hook, 4)
    return h[["value", "ads", "spend", "hook_rate", "account_video_hook_rate", "hold_rate", "ctr_pct", "cvr_pct", "roas", "index",
              "ci90_lo", "ci90_hi", "firm", "quadrant"]].sort_values("index", ascending=False)


# ---------------------------------------------------------------- segments and placements

def seg_label(age, gender) -> str | None:
    g, a = str(gender).lower(), str(age)
    if g == "male":
        return "men 18-34" if a in ("18-24", "25-34") else ("men 35+" if a in ("35-44", "45-54", "55-64", "65+") else None)
    if g == "female":
        return {"18-24": "women 18-24", "25-34": "women 25-34", "35-44": "women 35-44", "45-54": "women 45-54",
                "55-64": "women 55+", "65+": "women 55+"}.get(a)
    return None


def place_label(pub, pos) -> str:
    pub, pos = str(pub).lower(), str(pos).lower()
    if pub == "instagram":
        return {"reels": "Instagram Reels", "instagram_reels": "Instagram Reels", "feed": "Instagram Feed", "instagram_stories": "Instagram Stories",
                "story": "Instagram Stories", "instagram_explore": "Instagram Explore", "instagram_explore_grid_home": "Instagram Explore",
                "profile_feed": "Instagram Feed", "instagram_profile_feed": "Instagram Feed"}.get(pos, "Instagram other")
    if pub == "facebook":
        return {"feed": "Facebook Feed", "facebook_reels": "Facebook Reels", "facebook_stories": "Facebook Stories",
                "video_feeds": "Facebook Feed", "marketplace": "Facebook Marketplace"}.get(pos, "Facebook other")
    return {"audience_network": "Audience Network", "messenger": "Messenger", "threads": "Threads"}.get(pub, "Other")


def load_segments(ws: Workspace) -> tuple[pd.DataFrame | None, str]:
    src = "meta/insights_ad_lifetime_by_age_gender.csv"
    d = ws.csv(src)
    if d is None:
        src = "meta/insights_ad_monthly_by_age_gender.csv"
        d = ws.csv(src)
    if d is None:
        return None, "none"
    d["seg"] = [seg_label(a, g) for a, g in zip(d.age, d.gender)]
    return d[d.seg.notna()], src


def load_placements(ws: Workspace) -> tuple[pd.DataFrame | None, str]:
    src = "meta/insights_ad_lifetime_by_placement.csv"
    d = ws.csv(src)
    if d is None:
        return None, "none"
    d["seg"] = [place_label(p, q) for p, q in zip(d.publisher_platform, d.platform_position)]
    return d, src


def segment_table(seg: pd.DataFrame, a: pd.DataFrame, min_spend: float | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    min_spend = SEG_MIN if min_spend is None else min_spend
    seg = seg.copy()
    seg["ad_id"] = seg.ad_id.astype(str)
    for c in ("spend", "purchase_value", "impressions"):
        seg[c] = pd.to_numeric(seg[c], errors="coerce").fillna(0)
    seg = seg[seg.ad_id.isin(set(a.ad_id))]
    seg["role"] = seg.ad_id.map(dict(zip(a.ad_id, a.role))).fillna("prospecting")
    per = seg.groupby(["ad_id", "seg", "role"]).agg(spend=("spend", "sum"), value=("purchase_value", "sum"), imp=("impressions", "sum")).reset_index()
    if "video_3s_plays_derived" in seg:
        seg["v3"] = pd.to_numeric(seg.video_3s_plays_derived, errors="coerce")
        per = per.merge(seg.groupby(["ad_id", "seg", "role"]).v3.sum(min_count=1).reset_index(), on=["ad_id", "seg", "role"], how="left")
    rows, mix, cache = [], [], {}
    seg_roas = per.groupby("seg").apply(lambda g: g.value.sum() / g.spend.sum() if g.spend.sum() else np.nan, include_groups=False)
    for dim in SEG_DIMS:
        if dim not in a:
            continue
        lab = a.set_index("ad_id")[dim].map(lambda x: None if pd.isna(x) else str(x))
        p = per.assign(val=per.ad_id.map(lab)).dropna(subset=["val"])
        for val, gv in p.groupby("val"):
            tot = gv.spend.sum()
            if tot <= 0:
                continue
            for sname, gs in gv.groupby("seg"):
                mix.append({"dimension": nice(dim), "value": val, "segment": sname, "spend": round(gs.spend.sum()),
                            "share_of_value_spend": round(gs.spend.sum() / tot, 3)})
            for sname in sorted(p.seg.unique()):
                g = gv[gv.seg == sname]
                if len(g) < MIN_ADS or g.spend.sum() < min_spend:
                    continue
                if (sname, dim) not in cache:
                    ps = p[p.seg == sname].rename(columns={"value": "pv"})
                    ix = month_adjusted_index(ps, "val", "ad_id", month=["role"], value="pv", reps=500, min_units=MIN_ADS)
                    cache[(sname, dim)] = ix.set_index("val") if len(ix) else None
                ix = cache[(sname, dim)]
                if ix is None or val not in ix.index:
                    continue
                r = ix.loc[val]
                row = {"dimension": nice(dim), "dim_key": dim, "value": val, "segment": sname, "ads": len(g), "spend": round(g.spend.sum()),
                       "roas": round(g.value.sum() / g.spend.sum(), 2), "segment_roas": round(float(seg_roas.get(sname, np.nan)), 2),
                       "index_in_segment": round(float(r["index"]), 2), "ci90_lo": round(float(r.ci_lo), 2), "ci90_hi": round(float(r.ci_hi), 2),
                       "p": round(float(r.p), 3)}
                if "v3" in g and g.imp.sum():
                    row["hook_rate"] = round(float(g.v3.sum() / g.imp.sum()), 4) if g.v3.notna().any() else None
                rows.append(row)
    t = pd.DataFrame(rows)
    if len(t):
        t["firm"] = bh(t.p.values, FDR)
        t = t.sort_values(["segment", "dimension", "index_in_segment"], ascending=[True, True, False])
    return t, pd.DataFrame(mix)


def best_by_segment(t: pd.DataFrame, top: int = 3) -> dict:
    out = {}
    if t is None or t.empty:
        return out
    for sname, g in t.groupby("segment"):
        g = g[g.ci90_lo > 1].sort_values("index_in_segment", ascending=False)
        out[sname] = [f"{r.dimension} = {r.value}: index {r.index_in_segment:.2f} ({r.ci90_lo:.2f}-{r.ci90_hi:.2f}), {r.ads} ads"
                      + (" [firm]" if r.firm else "") for _, r in g.head(top).iterrows()]
    return out


# ---------------------------------------------------------------- script structure

def script_analysis(sf: pd.DataFrame, idx: pd.DataFrame) -> tuple[pd.DataFrame, dict, pd.DataFrame]:
    d = sf.merge(idx[["ad_id", "ad_index", "spend_m"]], on="ad_id").dropna(subset=["ad_index"])
    d = d[d.spend_m >= LIB_MIN]     # the library floor (tuning creative.library_min_spend), not a fixed rupee amount
    if len(d) < 9:
        return pd.DataFrame(), {"status": f"too few video ads with a script map ({len(d)} of 9 needed)", "ads": len(d)}, pd.DataFrame()
    d["third"] = pd.qcut(d.ad_index.rank(method="first"), 3, labels=["bottom", "middle", "top"])
    rows = []
    for beat in ["hook", "problem_or_desire", "product_reveal", "product_detail", "try_on_or_styling", "social_proof", "credibility",
                 "offer", "price", "urgency", "gift_moment", "story", "cta", "brand_signoff"]:
        r = {"beat": beat}
        for part in ("top", "bottom"):
            g = d[d.third == part]
            starts = [min(b["start_s"] for b in bs if b["beat"] == beat) for bs in g._beats if any(b["beat"] == beat for b in bs)]
            share = np.mean([any(b["beat"] == beat for b in bs) for bs in g._beats])
            r[f"share_{part}"] = round(float(share), 2)
            r[f"median_start_s_{part}"] = round(float(np.median(starts)), 1) if starts else None
        r["difference"] = round(r["share_top"] - r["share_bottom"], 2)
        rows.append(r)
    comp = pd.DataFrame(rows).sort_values("difference", ascending=False)
    top = d[d.third == "top"]
    tmpl = []
    for beat in comp.beat:
        starts, ends = [], []
        for bs in top._beats:
            hit = [b for b in bs if b["beat"] == beat]
            if hit:
                starts.append(min(b["start_s"] for b in hit))
                ends.append(max(b["end_s"] for b in hit))
        diff = float(comp.loc[comp.beat == beat, "difference"].iloc[0])
        if len(starts) / max(len(top), 1) >= 0.5 or (len(starts) / max(len(top), 1) >= 0.3 and diff >= 0.1):
            tmpl.append({"beat": beat, "used_by_top_third": round(len(starts) / len(top), 2), "more_than_bottom_third_by": diff,
                         "typical_start_s": round(float(np.median(starts)), 1), "typical_end_s": round(float(np.median(ends)), 1)})
    tmpl.sort(key=lambda x: x["typical_start_s"])
    med = lambda part, c: (lambda s: round(float(s.median()), 1) if len(s) else None)(d[(d.third == part) & (d[c] >= 0)][c])
    template = {"status": "OK", "video_ads": int(len(d)), "top_third_index_from": round(float(top.ad_index.min()), 2),
                "beats_in_order": tmpl,
                "timings_top_vs_bottom": {c.replace("s_", ""): {"top": med("top", c), "bottom": med("bottom", c)}
                                          for c in ("s_duration", "s_n_beats", "s_time_to_product", "s_time_to_offer", "s_time_to_cta")},
                "archetypes_top_third": top.s_archetype.value_counts().to_dict(),
                "example_top_ads": top.sort_values("ad_index", ascending=False)[["ad_id", "s_first_line", "s_sequence"]].head(5).to_dict("records"),
                "note": "Template = beats used by at least half of the top third, or by 30%+ of it and 10+ points more often than the bottom third of video ads (by like-for-like index), in their usual order. "
                        "It describes what winners shared; test it, do not treat it as proof that the order causes the result."}
    seqs = d.groupby("s_opening").agg(ads=("ad_id", "size"), spend=("spend_m", "sum")).reset_index()
    seqs = seqs.merge(d.groupby("s_opening").apply(lambda g: np.average(g.ad_index, weights=g.spend_m), include_groups=False)
                      .rename("index").reset_index(), on="s_opening").sort_values(["ads", "index"], ascending=False)
    seqs["index"] = seqs["index"].round(2)
    return comp, template, seqs


# ---------------------------------------------------------------- length

def length_curve(a: pd.DataFrame, idx: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    v = a[a.is_video & a.video_length_s.notna()].merge(idx[["ad_id", "ad_index"]], on="ad_id").dropna(subset=["ad_index"])
    if len(v) < 10:
        return pd.DataFrame(), {"status": "too few video ads with a length"}
    rows = []
    for band, g in v.groupby("length_band", observed=True):
        p = pooled(g)
        rows.append({"length_band": band, "ads": len(g), "spend": round(p["spend"]), "hook_rate": p["hook_rate"] and round(p["hook_rate"], 4),
                     "hold_rate": p["hold_rate"] and round(p["hold_rate"], 4), "ctr_pct": p["ctr_pct"] and round(p["ctr_pct"], 2),
                     "roas": round(p["roas"], 2), "index": round(float(np.average(g.ad_index, weights=g.spend)), 2)})
    roles = sorted(v.role.unique())[1:]
    X = np.column_stack([np.ones(len(v)), np.log(v.video_length_s.clip(lower=3))] + [(v.role == r).astype(float) for r in roles])
    mdl = ols(np.log(v.ad_index.clip(lower=0.05)), X, ["const", "log_length"] + [f"role_{r}" for r in roles], w=v.spend)
    b = mdl["coef"]["log_length"]
    return pd.DataFrame(rows), {"video_ads": int(len(v)), "elasticity": b, "reading":
                                f"Doubling video length changes the like-for-like index by about {100 * (2 ** b['b'] - 1):+.0f}% "
                                f"(p = {b['p']:.2f}), holding role fixed."}


# ---------------------------------------------------------------- copy isolation

def fe_model(d: pd.DataFrame, group: str, y: str, w: str, xs: list[str]) -> dict:
    """Weighted regression of y on copy features with a fixed effect per group (demeaned within group)."""
    d = d.dropna(subset=[y]).copy()
    d = d[d.groupby(group)[group].transform("size") >= 2]
    xs = [x for x in xs if d[x].sum() >= 3 and (1 - d[x]).sum() >= 3 and d.groupby(group)[x].transform("std").fillna(0).gt(0).sum() >= 4]
    if len(d) < 12 or not xs:
        return {"status": "too few comparisons", "rows": int(len(d))}
    dm = d[[y] + xs].copy()
    for c in [y] + xs:
        gm = d.groupby(group).apply(lambda g: np.average(g[c], weights=g[w]), include_groups=False)
        dm[c] = d[c] - d[group].map(gm)
    m = ols(dm[y].values, dm[xs].values, xs, w=d[w].values)
    coefs = [{"feature": k.replace("c_", "").replace("_", " "), "effect_pct": round(100 * (np.exp(v["b"]) - 1), 1),
              "p": round(v["p"], 3)} for k, v in m["coef"].items() if v.get("p") is not None and v.get("b") is not None]
    fd = bh([c["p"] for c in coefs], FDR)
    for c, f in zip(coefs, fd):
        c["firm"] = bool(f)
    return {"status": "OK", "rows": int(len(d)), "groups": int(d[group].nunique()),
            "effects": sorted(coefs, key=lambda c: -c["effect_pct"])}


def feature_pairs(d: pd.DataFrame, group: str, xs: list[str], reps: int = 500, seed: int = 7) -> dict:
    """For each copy feature: inside groups (ads, or media) that ran texts both with and without it, value earned
    over value expected (expected = text spend x the group's ROAS) for the texts with it, divided by the same for
    the texts without it. Range by resampling groups. Sturdier than a regression when few distinct texts exist."""
    rng = np.random.default_rng(seed)
    out = []
    for x in xs:
        g = d[d.groupby(group)[x].transform("nunique") == 2]
        if g[group].nunique() < 5:
            continue
        per = g.groupby([group, x]).agg(v=("value_", "sum"), e=("expected_", "sum"), s=("spend", "sum")).reset_index()
        w, wo = per[per[x] == 1].set_index(group), per[per[x] == 0].set_index(group)
        ids = np.array(sorted(set(w.index) & set(wo.index)))
        if len(ids) < 5:
            continue
        def ratio(sel):
            a, b = w.loc[sel], wo.loc[sel]
            return (a.v.sum() / a.e.sum()) / (b.v.sum() / b.e.sum()) if a.e.sum() > 0 and b.e.sum() > 0 and b.v.sum() > 0 else np.nan
        base = ratio(ids)
        bs = np.array([ratio(ids[rng.integers(0, len(ids), len(ids))]) for _ in range(reps)])
        bs = bs[~np.isnan(bs)]
        if not len(bs) or np.isnan(base):
            continue
        lo, hi = np.quantile(bs, [0.05, 0.95])
        out.append({"feature": x.replace("c_", "").replace("_", " "), "groups": int(len(ids)), "spend_with": round(float(w.loc[ids].s.sum())),
                    "spend_without": round(float(wo.loc[ids].s.sum())), "effect_pct": round(100 * (base - 1), 1),
                    "ci90": [round(100 * (lo - 1), 1), round(100 * (hi - 1), 1)],
                    "p": round(float(min(1.0, 2 * min((bs <= 1).mean(), (bs >= 1).mean()))), 3)})
    if not out:
        return {"status": "too few groups ran texts with and without any one feature", "rows": int(len(d))}
    for o, f in zip(out, bh([o["p"] for o in out], FDR)):
        o["firm"] = bool(f)
    return {"status": "OK", "method": "paired inside the same " + group, "effects": sorted(out, key=lambda o: -o["effect_pct"])}


def copy_same_media(ws: Workspace, idx_all: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    f = ws.root / "meta/creatives.csv"
    if not f.exists():
        return pd.DataFrame(), {"status": "needs meta/creatives.csv"}
    cr = pd.read_csv(f, dtype=str)  # ids as text: a single numeric video id would otherwise turn into a float
    cr["ad_id"] = cr.ad_id.astype(str)
    cr = cr[pd.to_numeric(cr.n_primary_texts, errors="coerce").fillna(1) <= 1]
    media = cr.video_ids.where(cr.video_ids.notna(), cr.image_hash)
    cr["media"] = media.astype("object").map(lambda v: [x for x in re.split(r"[;,|\s]+", v) if x] if isinstance(v, str) and v.strip() else None)
    cr["copy_hash"] = cr.primary_text.map(norm_hash)
    d = cr.dropna(subset=["media", "copy_hash"]).explode("media").merge(idx_all, on="ad_id")
    d = d[(d.spend_m >= 5_000) & d.ad_index.notna()]
    agg = d.groupby(["media", "copy_hash"]).agg(ads=("ad_id", "size"), spend=("spend_m", "sum"), value=("value", "sum"),
                                                expected=("expected", "sum"), text=("primary_text", "first")).reset_index()
    multi = agg[agg.groupby("media").copy_hash.transform("nunique") >= 2].copy()
    if multi.empty:
        return multi, {"status": "no media ran with two or more different texts"}
    multi["index"] = multi.value / multi.expected
    gidx = multi.groupby("media").apply(lambda g: g.value.sum() / g.expected.sum(), include_groups=False)
    multi["vs_same_media"] = (multi["index"] / multi.media.map(gidx)).round(2)
    multi["index"] = multi["index"].round(2)
    multi["text_start"] = multi.text.astype(str).str.replace(r"\s+", " ", regex=True).str[:140]
    feats = pd.DataFrame([copy_x(t) for t in multi.text])
    multi = pd.concat([multi.reset_index(drop=True), feats], axis=1)
    multi["value_"], multi["expected_"] = multi.value, multi.expected * multi.media.map(gidx)
    model = feature_pairs(multi, "media", COPY_X)
    out = multi[["media", "copy_hash", "ads", "spend", "index", "vs_same_media", "text_start"] + COPY_X]
    return out.sort_values(["media", "vs_same_media"], ascending=[True, False]), model


def copy_variants(ws: Workspace) -> tuple[pd.DataFrame, dict]:
    v = ws.csv("meta/insights_ad_lifetime_by_asset.csv")
    if v is None:
        return pd.DataFrame(), {"status": "no asset breakdown file yet"}
    v["ad_id"] = v.ad_id.astype(str)
    # Meta returns asset ids only; the text was matched back exactly where possible, else inferred from feed order.
    if "inferred_text" in v:
        v["text_source"] = np.where(v.asset_text.notna(), "exact", np.where(v.inferred_text.notna(), "inferred", None))
        v["asset_text"] = v.asset_text.fillna(v.inferred_text)
        v["asset_hash"] = v.asset_hash.fillna(v.inferred_hash)
    else:
        v["text_source"] = np.where(v.asset_text.notna(), "exact", None)
    for c in ("spend", "purchase_value", "impressions", "link_clicks"):
        if c in v:
            v[c] = pd.to_numeric(v[c], errors="coerce").fillna(0)
    out, models = [], {}
    for kind in ("body", "title"):
        b = v[(v.asset_type == kind) & (v.spend > 0)].copy()
        if b.empty:
            continue
        ad = b.groupby("ad_id").agg(ad_spend=("spend", "sum"), ad_value=("purchase_value", "sum"), n=("asset_hash", "nunique")).reset_index()
        b = b.merge(ad, on="ad_id")
        b = b[(b.n >= 2) & (b.ad_value > 0)]
        if b.empty:
            continue
        b["expected"] = b.spend * b.ad_value / b.ad_spend
        b["vs_same_ad"] = b.purchase_value / b.expected.replace(0, np.nan)
        g = b.groupby("asset_hash").agg(ads=("ad_id", "nunique"), spend=("spend", "sum"), value=("purchase_value", "sum"),
                                        expected=("expected", "sum"), text=("asset_text", "first"),
                                        inferred_share=("text_source", lambda x: float((x == "inferred").mean()))).reset_index()
        g["vs_same_ad"] = (g.value / g.expected).round(2)
        g["roas"] = (g.value / g.spend).round(2)
        g["kind"] = kind
        g["text_start"] = g.text.astype(str).str.replace(r"\s+", " ", regex=True).str[:140]
        out.append(g.sort_values("spend", ascending=False))
        feats = pd.DataFrame([copy_x(t) for t in b.asset_text.fillna("")])
        bb = pd.concat([b.reset_index(drop=True), feats], axis=1)
        bb = bb.dropna(subset=["asset_hash"])
        bb["value_"], bb["expected_"] = bb.purchase_value, bb.expected
        models[kind] = feature_pairs(bb, "ad_id", COPY_X)
    t = pd.concat(out) if out else pd.DataFrame()
    return t, models


# ---------------------------------------------------------------- run

def run(path: str) -> dict:
    global MIN_ADS, MIN_SPEND, SEG_MIN, FDR, LIB_MIN
    ws = Workspace(path)
    tune = Tuning(ws.root)
    LIB_MIN = float(tune.get("creative.library_min_spend"))
    MIN_ADS, MIN_SPEND = int(tune.get("creative.min_ads_per_label")), tune.get("creative.min_spend_per_label")
    SEG_MIN, FDR = tune.get("creative.min_spend_per_segment_cell"), tune.get("stats.false_discovery_rate")
    a = ws.csv("outputs/creative-intel/ads_scored.csv")
    if a is None:
        raise SystemExit("run creative_regression.py first (needs outputs/creative-intel/ads_scored.csv)")
    if a.empty:  # no ad over the library spend floor yet (creative_regression says why): nothing to compare
        out = ws.root / "outputs/creative-intel/deep"
        out.mkdir(parents=True, exist_ok=True)
        summary = {"status": "SKIPPED", "reason": "no scored ads yet: no ad has spent the creative library floor", "ads": 0}
        (out / "deep_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return summary
    a["ad_id"] = a.ad_id.astype(str)
    for c in ("is_video",):
        a[c] = a[c].astype(str).str.lower().eq("true")
    for c in ("video_3s", "thruplays", "impressions", "link_clicks", "purchases", "purchase_value", "spend", "est_gp", "video_length_s"):
        a[c] = pd.to_numeric(a[c], errors="coerce")
    a["length_band"] = pd.cut(a.video_length_s, [0, 10, 15, 20, 30, 45, 999], labels=["under 10s", "10-15s", "15-20s", "20-30s", "30-45s", "45s+"])
    a.loc[~a.is_video, "length_band"] = np.nan
    a["length_band"] = a.length_band.astype("object")

    cre = ws.csv("meta/creatives.csv")
    ads_meta = ws.csv("meta/ads.csv")
    fmt = dict(zip(cre.ad_id.astype(str), cre.format)) if cre is not None else {}
    cname = dict(zip(ads_meta.ad_id.astype(str), ads_meta.campaign_name)) if ads_meta is not None and "campaign_name" in ads_meta else {}
    roles_all = {ad: role(str(cname.get(ad, "")), str(fmt.get(ad, ""))) for ad in set(fmt) | set(cname)}
    roles_all.update(dict(zip(a.ad_id, a.role)))
    m_all = ad_month_rows(ws, roles_all)
    if m_all is None:
        raise SystemExit("needs meta/insights_ad_monthly.csv")
    idx_all = ad_index(m_all)
    m = m_all[m_all.ad_id.isin(set(a.ad_id))]
    idx = ad_index(m)

    sf, _ = script_features(ws, a)
    if len(sf):
        a = a.merge(sf.drop(columns=["_beats"]), on="ad_id", how="left")
    out = ws.root / "outputs/creative-intel/deep"
    out.mkdir(parents=True, exist_ok=True)

    prof = profiles(a, m)
    prof.to_csv(out / "creative_profiles.csv", index=False)
    quad = hook_quadrants(prof, a)
    quad.to_csv(out / "hook_quadrants.csv", index=False)

    seg, seg_src = load_segments(ws)
    seg_t, seg_mix = segment_table(seg, a) if seg is not None else (pd.DataFrame(), pd.DataFrame())
    seg_t.to_csv(out / "segment_traits.csv", index=False)
    pl, pl_src = load_placements(ws)
    pl_t, pl_mix = segment_table(pl, a) if pl is not None else (pd.DataFrame(), pd.DataFrame())
    pl_t.to_csv(out / "placement_traits.csv", index=False)
    mix = pd.concat([seg_mix.assign(kind="age-gender") if len(seg_mix) else seg_mix, pl_mix.assign(kind="placement") if len(pl_mix) else pl_mix])
    mix.to_csv(out / "segment_mix.csv", index=False)

    comp, template, seqs = script_analysis(sf, idx) if len(sf) else (pd.DataFrame(), {"status": "no script maps"}, pd.DataFrame())
    comp.to_csv(out / "script_beats_compare.csv", index=False)
    seqs.to_csv(out / "script_sequences.csv", index=False)
    (out / "script_template.json").write_text(json.dumps(template, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    lc, lmodel = length_curve(a, idx)
    lc.to_csv(out / "length_curve.csv", index=False)

    same, same_model = copy_same_media(ws, idx_all)
    same.to_csv(out / "copy_same_media.csv", index=False)
    var, var_models = copy_variants(ws)
    var.to_csv(out / "copy_variants.csv", index=False)
    aa = a.merge(idx[["ad_id", "ad_index"]], on="ad_id")
    aa = pd.concat([aa.reset_index(drop=True), pd.DataFrame([copy_x(t if isinstance(t, str) else "") for t in aa.primary_text])], axis=1)
    aa["log_idx"] = np.log(aa.ad_index.clip(lower=0.05))
    within_angle = fe_model(aa.dropna(subset=["tag_angle"]), "tag_angle", "log_idx", "spend", COPY_X)
    models = {"same_media_different_copy": same_model, "inside_dynamic_ads": var_models, "within_same_angle": within_angle,
              "how_to_read": "effect_pct = change in like-for-like results when the copy has that feature, holding the media (or ad, "
                             "or angle) fixed. Same-media and inside-ad comparisons are the cleanest; within-angle still mixes media."}
    (out / "copy_models.json").write_text(json.dumps(models, indent=2, ensure_ascii=False), encoding="utf-8")

    def top_rows(dim, n=4, asc=False):
        t = prof[prof.dim_key == dim].sort_values("index", ascending=asc).head(n)
        return [f"{r.value}: index {r['index']:.2f} ({r.ci90_lo:.2f}-{r.ci90_hi:.2f}), hook {'' if pd.isna(r.hook_rate) else f'{100 * r.hook_rate:.1f}%'}"
                f", {r.ads} ads, {100 * r.spend_share:.0f}% of spend" + (" [firm]" if r.firm else "") for _, r in t.iterrows()]

    summary = {
        "status": "OK", "ads": int(len(a)), "video_ads_with_script_map": int(len(sf)),
        "segment_source": seg_src, "placement_source": pl_src,
        "best": {d: top_rows(d) for d in ("tag_hook_type", "tag_angle", "s_archetype", "s_hook_promise", "tag_talent", "tag_offer_type", "s_opening")},
        "worst": {d: top_rows(d, 3, True) for d in ("tag_hook_type", "tag_angle", "s_archetype", "tag_talent")},
        "hook_quadrants": quad[["value", "quadrant", "hook_rate", "index"]].to_dict("records") if len(quad) else [],
        "by_segment": best_by_segment(seg_t), "by_placement": best_by_segment(pl_t),
        "script_template": template, "length": lmodel,
        "copy": {k: (v.get("effects") if isinstance(v, dict) and v.get("status") == "OK" else v) for k, v in models.items() if k != "how_to_read"},
        "caveats": ["Index = like-for-like (same month, same role). It removes seasons and retargeting's easy buyers, not every difference between ads.",
                    "Labels come from Gemini watching the ad without seeing its results; age-gender and placement splits of purchases are Meta's estimates.",
                    "Few ads per label means wide ranges: act on [firm] rows, test the rest."],
    }
    (out / "deep_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, ensure_ascii=False, default=str))
