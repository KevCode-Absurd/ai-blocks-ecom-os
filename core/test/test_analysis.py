"""Tests for the analysis engines: stats helpers, copy features, decision-replay parsing, taxonomy schema.
Synthetic data only; no client data needed."""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from core.engine.stats import bh, ols, wcorr, weighted_ratio_ci

REPO = Path(__file__).resolve().parents[2]
SK = REPO / "agents/d2c-meta-media-buyer/skills"


def load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, SK / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_ols_recovers_slope_and_weights_matter():
    rng = np.random.default_rng(1)
    x = rng.normal(size=400)
    y = 2 + 0.7 * x + rng.normal(scale=0.1, size=400)
    m = ols(y, np.column_stack([np.ones(400), x]), ["c", "x"])
    assert abs(m["coef"]["x"]["b"] - 0.7) < 0.03 and m["coef"]["x"]["p"] < 0.001
    # a heavy-weighted outlier group pulls the weighted fit
    y2 = y.copy()
    y2[:20] += 5
    w = np.ones(400)
    w[:20] = 50
    assert ols(y2, np.column_stack([np.ones(400), x]), ["c", "x"], w=w)["coef"]["c"]["b"] > ols(y2, np.column_stack([np.ones(400), x]), ["c", "x"])["coef"]["c"]["b"]


def test_ratio_ci_brackets_truth_and_bh():
    rng = np.random.default_rng(2)
    spend_a, spend_b = rng.uniform(1, 2, 60), rng.uniform(1, 2, 60)
    ratio, lo, hi, p = weighted_ratio_ci(spend_a * 4, spend_a, spend_b * 2, spend_b)
    assert abs(ratio - 2) < 1e-9 and lo <= 2 <= hi and p < 0.05
    assert bh([0.001, 0.2, 0.04, 0.9], q=0.1) == [True, False, True, False]
    assert wcorr([1, 2, 3], [2, 4, 6], [1, 1, 1]) > 0.999


def test_copy_features_reads_offers_proof_and_occasion():
    cr = load("creative-intel/scripts/creative_regression.py", "creative_regression")
    f = cr.copy_features("✨ Up To 20% OFF this Diwali!\n⭐ “Every time I wear my necklace it is a conversation piece” ✔ BIS Hallmark ✔ 7 Day Return")
    assert f["copy_discount_pct"] == 20 and f["copy_offer"] and f["copy_review_quote"] and f["copy_certification"]
    assert f["copy_guarantee"] and f["copy_occasion"] == "diwali" and f["copy_checklist"] == 2
    assert cr.role("BL - BOF - ATC 180 days", "catalog_dpa") == "retargeting"
    assert cr.role("All Products - Catalogue Sales", "catalog_dpa") == "catalogue"
    assert cr.role("TOF - Rakhi video", "video") == "prospecting"


def test_replay_money_parser():
    dr = load("decision-planner/scripts/decision_replay.py", "decision_replay")
    assert dr.money("12500.0 INR Per day") == 12500.0 and dr.money("₹1,250 per day") == 1250.0 and dr.money(None) is None


def test_taxonomy_builds_a_gemini_schema():
    gt = load("creative-intel/scripts/gemini_tag.py", "gemini_tag")
    s = gt.schema(["rings", "earrings", "mixed", "none"])
    assert s["type"] == "OBJECT" and set(s["required"]) == set(json.loads((SK / "creative-intel/taxonomy.json").read_text(encoding="utf-8"))["fields"])
    assert s["properties"]["product_category"]["enum"] == ["rings", "earrings", "mixed", "none"]
    assert s["properties"]["hook_type"]["type"] == "STRING" and "unboxing" in s["properties"]["hook_type"]["enum"]


def test_brand_brain_loader_sections_and_missing(tmp_path):
    from core.knowledge.brand_brain_loader import load_for_skill, section
    txt = "# T\n\n## Personas\nA\n\n## Personas extra\nB\n\n## Other\nC\n"
    assert section(txt, "Personas") == "## Personas\nA\n\n## Personas extra\nB" and section(txt, "Nope") is None
    (tmp_path / "brand_brain").mkdir()
    (tmp_path / "brand_brain" / "04_voice.md").write_text("## Words\nuse plain words\n", encoding="utf-8")
    parts = {p["ref"]: p["status"] for p in load_for_skill(tmp_path, "creative-intel")}
    assert parts["04_voice.md"] == "present" and parts["07_design.md"] == "missing"


def test_tuning_merges_brand_values_and_refuses_unsafe_ones(tmp_path):
    from core.engine.tuning import Tuning
    (tmp_path / "tuning.yaml").write_text(
        "creative:\n  library_min_spend: 25000\ndecisions:\n  max_scale_pct_48h: 35\n  kill_floor_cpa_multiple: 2.0\nnope: 1\n", encoding="utf-8")
    t = Tuning(tmp_path)
    assert t.get("creative.library_min_spend") == 25000 and t.source("creative.library_min_spend") == "brand"
    assert t.get("decisions.max_scale_pct_48h") == 20          # 35 breaks the hard 20% rule, so the default stands
    assert t.get("decisions.kill_floor_cpa_multiple") == 2.0   # stricter than 1.5 is allowed
    probs = " ".join(t.problems())
    assert "max_scale_pct_48h" in probs and "nope" in probs and "kill_floor" not in probs
    assert Tuning(None).get("spend.elasticity_band") == [0.6, 0.8, 1.0]


def test_month_adjusted_index_removes_season_and_role():
    import pandas as pd
    from core.engine.stats import month_adjusted_index
    rows = []
    for ad, grp, role in (("a1", "x", "pro"), ("a2", "x", "pro"), ("a3", "x", "pro"), ("b1", "y", "pro"), ("b2", "y", "pro"), ("b3", "y", "pro")):
        for month, r in (("2025-10", 6.0), ("2025-11", 2.0)):   # a sale month and a slow month
            lift = 1.5 if grp == "x" else 1.0
            spend = 300 if (grp == "x") == (month == "2025-11") else 100   # x spent mostly in the slow month
            rows.append({"k": grp, "ad": ad, "month": month, "role": role, "spend": spend, "purchase_value": spend * r * lift})
    d = pd.DataFrame(rows)
    ix = month_adjusted_index(d, "k", "ad", month=["month", "role"], reps=200).set_index("k")
    raw_x = d[d.k == "x"].purchase_value.sum() / d[d.k == "x"].spend.sum()
    raw_y = d[d.k == "y"].purchase_value.sum() / d[d.k == "y"].spend.sum()
    assert raw_x < raw_y                       # raw ROAS says x is worse (it spent in the slow month)
    assert ix.loc["x", "index"] > 1 > ix.loc["y", "index"]   # like-for-like says x is better


def test_audience_classifier():
    import importlib.util
    spec = importlib.util.spec_from_file_location("aud", SK / "data-analyst/scripts/audience_analysis.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    lal = m.classify({"custom_audiences": "Lookalike (IN, 2%) - Purchase [1|LOOKALIKE]", "lookalike_audiences": "Lookalike (IN, 2%) - Purchase",
                      "advantage_audience": 0, "genders": "female"})
    assert lal["audience_type"] == "lookalike" and lal["funnel_stage"] == "TOF" and lal["gender_target"] == "women only"
    rt = m.classify({"custom_audiences": "CA - Add to Cart - 180 days [2|PLATFORM]; CA - Instagram engagers - 365 days [3|PLATFORM]"})
    assert rt["audience_type"] == "retargeting" and rt["funnel_stage"] == "MOF+BOF"
    assert m.classify({"detailed_targeting": "interests:Gold", "advantage_audience": 1})["audience_type"] == "interest (suggested)"
    assert m.classify({})["audience_type"] == "broad"


def test_script_template_schema_is_closed():
    gs = load("creative-intel/scripts/gemini_script.py", "gemini_script")
    assert gs.SCHEMA["properties"]["beats"]["items"]["properties"]["beat"]["enum"] == gs.BEATS
    assert set(gs.SCHEMA["required"]) >= {"beats", "archetype", "time_to_product_s", "time_to_cta_s"}


def test_profit_optimal_spend_does_not_overflow_when_elasticity_is_near_one():
    sc = load("decision-planner/scripts/scenarios.py", "scenarios_opt")
    for k, b in [(0.9, 0.5), (1.4, 0.6), (3.2, 0.8), (12.0, 0.3)]:
        assert sc.profit_optimal_spend(k, b) == pytest.approx(k ** (1 / (1 - b)), rel=1e-9)
    # b = 0.999 with k = 3 is 3 ** 1000: the plain form raises OverflowError; there is no finite optimum
    with pytest.raises(OverflowError):
        _ = 3.0 ** (1 / (1 - 0.999))
    assert sc.profit_optimal_spend(3.0, 0.999) is None
    assert sc.profit_optimal_spend(0.5, 0.999) == pytest.approx(0.5 ** 1000, rel=1e-6)
    assert sc.profit_optimal_spend(3.0, 1.0) is None and sc.profit_optimal_spend(0.0, 0.6) is None
