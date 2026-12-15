"""Creative elements by who saw them and where: which shot types, shoot styles, talent, hooks, offers, lengths,
formats and CTA buttons earn more for each age-gender group, placement and format.

    python agents/d2c-meta-media-buyer/skills/creative-intel/scripts/creative_cells.py clients/<brand>

Reads the warehouse only: main.ad_elements (labels per ad, built by core.memory.derived from the tagger's files),
main.adset_audiences (funnel stage), raw.meta_ad_monthly_by_age_gender, raw.meta_ad_lifetime_by_placement.
Writes outputs/creative-intel/
  element_cells.csv     every element value x segment / placement / format cell: spend, ROAS, index, 90% range, firm
  element_winners.json  firm cells in words, the CTA-button reading, and caveats

Comparison groups (so an element is compared like for like):
  by age-gender:           the same month, the same age-gender segment and the same funnel stage
  by age-gender x format:  the same month, segment, stage and format ("videos for women 45+")
  by placement x format:   the same placement, format and stage
Index, ranges and the false-discovery flag: core/engine/cells.py. Only firm cells are patterns; the rest are tests.
Meta cannot split one ad's results by age, gender and placement at once, so those stay separate views.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.cells import cell_table, expected_by, say
from core.engine.tuning import Tuning

ELEMENTS = ["format", "cta_button", "shot", "el_production", "el_talent", "el_talent_age_band", "el_hook_type", "el_angle",
            "el_offer_type", "el_proof_type", "el_length_bucket", "el_aspect_ratio", "el_text_density", "el_tone",
            "el_language", "el_voiceover", "el_cta_on_creative", "el_price_shown", "el_first_frame_face_visible",
            # v2 visual fields, present once the visual tagger has run
            "el_v2_shot_type", "el_v2_shoot_style", "el_v2_talent_gender", "el_v2_people_count", "el_v2_setting",
            "el_v2_background", "el_v2_lighting", "el_v2_styling", "el_v2_body_area", "el_v2_product_scale",
            "el_v2_colour_mood", "el_v2_text_overlay_type", "el_v2_skin_visible_with_product"]
NAMES = {"format": "format", "cta_button": "CTA button", "shot": "shot (from v1 labels)", "el_production": "shoot style",
         "el_talent": "talent", "el_talent_age_band": "talent age", "el_hook_type": "hook", "el_angle": "angle",
         "el_offer_type": "offer", "el_proof_type": "proof", "el_length_bucket": "length", "el_aspect_ratio": "aspect ratio",
         "el_text_density": "text on creative", "el_tone": "tone", "el_language": "language", "el_voiceover": "voiceover",
         "el_cta_on_creative": "CTA drawn on creative", "el_price_shown": "price shown", "el_first_frame_face_visible": "face in first frame"}


def _shot(r) -> str | None:
    """Shot type from the v1 labels, until the v2 visual tagger has run."""
    t, prod = r.get("el_talent"), r.get("el_production")
    if t is None and prod is None:
        return None
    if prod == "ugc_phone" or t == "creator_ugc":
        return "UGC"
    if t in ("model", "multiple_people", "founder_or_staff"):
        return "model shot"
    if t == "hands_only":
        return "hands / try-on"
    if prod == "catalogue_template":
        return "catalogue template"
    return "product only"


def load(root: Path) -> dict:
    from core.memory import warehouse
    con = warehouse.connect(root / "warehouse.duckdb", read_only=True)
    try:
        el = con.execute("SELECT * FROM main.ad_elements").df()
        st = con.execute("SELECT adset_id, funnel_stage FROM main.adset_audiences").df()
        # Breakdown pulls are optional: None when this brand has not pulled them yet (that view is then skipped)
        ag = con.execute("""SELECT month, adset_id, ad_id, age, gender, spend, purchase_value AS "value", purchases
                            FROM raw.meta_ad_monthly_by_age_gender""").df() \
            if warehouse.has_table(con, "raw.meta_ad_monthly_by_age_gender") else None
        pl = con.execute("""SELECT adset_id, ad_id, publisher_platform, platform_position, spend, purchase_value AS "value", purchases
                            FROM raw.meta_ad_lifetime_by_placement""").df() \
            if warehouse.has_table(con, "raw.meta_ad_lifetime_by_placement") else None
    finally:
        con.close()
    for d in (x for x in (ag, pl) if x is not None):
        for c in ("spend", "value", "purchases"):
            d[c] = pd.to_numeric(d[c], errors="coerce").fillna(0)
        d["ad_id"], d["adset_id"] = d.ad_id.astype(str), d.adset_id.astype(str)
    el["ad_id"] = el.ad_id.astype(str)
    el["shot"] = [_shot(r) for r in el.to_dict("records")]
    st["adset_id"] = st.adset_id.astype(str)
    return {"el": el, "stage": st, "ag": None if ag is None else ag[ag.spend > 0], "pl": None if pl is None else pl[pl.spend > 0]}


def _skipped(dest: Path, reason: str) -> dict:
    """Nothing to compare yet: say why, and leave an empty cells file so the console shows no stale cells."""
    pd.DataFrame(columns=["view", "element", "value_label", "segment", "placement", "format", "units", "spend", "value",
                          "purchases", "roas", "index", "ci90_lo", "ci90_hi", "p", "firm", "share_of_spend"]
                 ).to_csv(dest / "element_cells.csv", index=False)
    res = {"status": "BLOCKED", "reason": reason, "data_request": "meta_breakdowns", "ads_with_labels": 0, "cells": 0,
           "firm_cells": 0, "better": [], "worse": [], "cta_buttons": {}, "caveats": []}
    (dest / "element_winners.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return res


def _long(df: pd.DataFrame, el: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """One row per breakdown row per element (element, value)."""
    m = df.merge(el[["ad_id"] + cols], on="ad_id", how="inner")
    parts = []
    for c in cols:
        x = m.drop(columns=[k for k in cols if k != c]).rename(columns={c: "value_label"})
        x = x[x.value_label.notna() & (x.value_label.astype(str) != "")]
        x["element"] = NAMES.get(c, c.replace("el_v2_", "").replace("el_", "").replace("_", " "))
        x["value_label"] = x.value_label.astype(str)
        parts.append(x)
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def run(path: str) -> dict:
    root = Path(path).resolve()
    d = load(root)
    el = d["el"]
    dest = root / "outputs" / "creative-intel"
    dest.mkdir(parents=True, exist_ok=True)
    if d["ag"] is None and d["pl"] is None:
        return _skipped(dest, "no Meta age-gender or placement breakdown pulled yet")
    agree = root / "creative_library/tags_v2_agree/agreement.json"     # fields two engines disagree on are not read
    unreliable = json.loads(agree.read_text(encoding="utf-8")).get("unreliable", []) if agree.exists() else []
    cols = [c for c in ELEMENTS if c in el.columns and el[c].notna().any() and c.replace("el_v2_", "") not in unreliable]
    t = Tuning(root)
    ag = pl = None
    if d["ag"] is not None:
        ag = d["ag"].merge(d["stage"], on="adset_id", how="left").fillna({"funnel_stage": "unknown"})
        ag["segment"] = ag.gender.astype(str) + " " + ag.age.astype(str)
    if d["pl"] is not None:
        pl = d["pl"].merge(d["stage"], on="adset_id", how="left").fillna({"funnel_stage": "unknown"})
        pl["placement"] = pl.publisher_platform.astype(str) + " " + pl.platform_position.astype(str).str.replace("instagram_", "").str.replace("facebook_", "")
    base = ag if ag is not None else pl     # the account's CPA comes from whichever breakdown exists
    cpa = float(base.spend.sum() / base.purchases.sum()) if base.purchases.sum() else 0.0
    min_spend = float(t.get("creative.cell_min_cpa_multiple", 2)) * cpa
    out = []
    if ag is not None:
        ag = ag.merge(el[["ad_id", "format"]], on="ad_id", how="left")
        ag["expected"] = expected_by(ag, ["month", "segment", "funnel_stage"])
        ag["expected_f"] = expected_by(ag, ["month", "segment", "funnel_stage", "format"])
        la = _long(ag.drop(columns=["format"]), el, cols)
        c = cell_table(la, ["element", "value_label", "segment"], "ad_id", min_spend)
        c.insert(0, "view", "by age-gender")
        out.append(c)
        lf = la.merge(el[["ad_id", "format"]], on="ad_id").assign(expected=lambda x: x.expected_f)
        lf = lf[lf.element != "format"]
        c = cell_table(lf, ["element", "value_label", "segment", "format"], "ad_id", min_spend)
        c.insert(0, "view", "by age-gender x format")
        out.append(c)
    if pl is not None:
        pl = pl.merge(el[["ad_id", "format"]], on="ad_id", how="left")
        pl["expected"] = expected_by(pl, ["placement", "format", "funnel_stage"])
        lp = _long(pl, el, [x for x in cols if x != "format"])
        c = cell_table(lp, ["element", "value_label", "placement", "format"], "ad_id", min_spend)
        c.insert(0, "view", "by placement x format")
        out.append(c)
    cells = pd.concat(out, ignore_index=True)
    cells.to_csv(dest / "element_cells.csv", index=False)

    # CTA button: a reading only when there is real variation
    cta = el.groupby("cta_button").ad_id.count()
    spend_by_cta = (ag if ag is not None else pl).merge(el[["ad_id", "cta_button"]], on="ad_id").groupby("cta_button").spend.sum()
    top_share = float(spend_by_cta.max() / spend_by_cta.sum()) if spend_by_cta.sum() else 1.0
    cta_note = ("No spend by CTA button in the breakdown yet." if spend_by_cta.empty else
                f"{spend_by_cta.idxmax()} carries {100 * top_share:.0f}% of spend: the CTA button is untested here. "
                "Test it with Meta's A/B test on one strong ad (Shop now vs Learn more vs See more) rather than reading old ads."
                if top_share > 0.9 else "CTA buttons vary enough to compare; see the CTA button rows.")
    firm = cells[cells.firm.astype(bool)] if not cells.empty else cells
    def words(df):
        res, seen = [], set()
        for r in df.sort_values("spend", ascending=False).to_dict("records"):
            same = (r["view"], r.get("segment"), r.get("placement"), r.get("format"), r["spend"], r["index"])
            if same in seen:          # the same ads under another label (e.g. no voiceover = static): say it once
                continue
            seen.add(same)
            dims = ["element", "value_label"] + [k for k in ("segment", "placement", "format") if k in r and pd.notna(r.get(k))]
            res.append(f"[{r['view']}] " + say(r, dims))
            if len(res) == 25:
                break
        return res
    res = {"status": "OK", "ads_with_labels": int(el.drop(columns=["format", "cta_button", "shot"]).filter(like="el_").notna().any(axis=1).sum()),
           "ads": int(len(el)), "elements": [NAMES.get(c, c) for c in cols], "cell_min_spend": round(min_spend),
           "cells": int(len(cells)), "firm_cells": int(len(firm)),
           "better": words(firm[firm["index"] > 1]) if len(firm) else [], "worse": words(firm[firm["index"] < 1]) if len(firm) else [],
           "cta_buttons": {"ads": cta.to_dict(), "top_share_of_spend": round(top_share, 3), "reading": cta_note},
           "v2_visual_labels": any(c.startswith("el_v2_") for c in cols), "left_out_unreliable": unreliable,
           "caveats": ["Labels cover the ads in the creative library (lifetime spend over the library floor); format and CTA cover all ads.",
                       "Meta-attributed value. Compared like for like by month, segment or placement, format and funnel stage.",
                       "Meta cannot split one ad's results by age, gender and placement at once."]}
    (dest / "element_winners.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return res


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    from core.engine import currency
    currency.set_default(currency.brand_currency(Path(sys.argv[1])))   # cell lines in the brand's money
    r = run(sys.argv[1])
    print(json.dumps({k: r[k] for k in ("ads_with_labels", "cells", "firm_cells", "better", "worse", "cta_buttons")}, indent=1, ensure_ascii=False))
