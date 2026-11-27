"""Account lessons maths (PRD-ACCOUNT-LEARNING): cell index and its guards, the Poisson kill/scale zones and lines,
budget-step ramps and pooled bands, the derived-table parsers, audience families, the visual tagger's guards.
Synthetic data only; no network, no client data."""

from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from core.engine.cells import cell_table, expected_by
from core.memory import derived

SK = Path(__file__).resolve().parents[2] / "agents" / "d2c-meta-media-buyer" / "skills"


def _mod(skill: str, name: str):
    spec = importlib.util.spec_from_file_location(f"_t_{name}", SK / skill / "scripts" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


KS = _mod("decision-planner", "kill_scale")
BR = _mod("decision-planner", "budget_response")


# ---------------------------------------------------------------- cells
def _rows(n_ads=10, good=1.5, seed=1):
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n_ads * 2):
        g = "A" if i < n_ads else "B"
        sp = 10000
        roas = (3 * good if g == "A" else 3) * rng.uniform(0.9, 1.1)
        rows.append({"ad": f"ad{i}", "group": g, "spend": sp, "value": sp * roas, "purchases": 5})
    df = pd.DataFrame(rows)
    df["expected"] = expected_by(df.assign(k=1), ["k"])
    return df


def test_cell_index_and_firm():
    t = cell_table(_rows(), ["group"], "ad", min_spend=0)
    a = t.set_index("group").loc["A"]
    assert a["index"] == pytest.approx(1.2, abs=0.05)                 # 4.5 vs a pooled 3.75
    assert bool(a.firm) and a.ci90_lo > 1
    assert t.share_of_spend.sum() == pytest.approx(1.0)


def test_cell_needs_purchases_from_two_ads():
    df = _rows()
    df.loc[df.group == "A", "purchases"] = 0
    df.loc[df.ad == "ad0", "purchases"] = 9                         # all of A's sales in one ad
    t = cell_table(df, ["group"], "ad", min_spend=0)
    assert "A" not in set(t.group)


# ---------------------------------------------------------------- kill or scale
def test_poisson_tails_match_a_direct_sum():
    lam = 3.7
    for k in range(7):
        direct = sum(math.exp(-lam) * lam ** i / math.factorial(i) for i in range(k + 1))
        assert KS.p_at_most(k, lam) == pytest.approx(direct, abs=1e-9)
        assert KS.p_at_least(k + 1, lam) == pytest.approx(1 - direct, abs=1e-9)


def test_zones_match_the_reference_chart():
    assert KS.zone(240, 3, 50, 0.1) == "test"         # A: $80 CPA at $240 spent, keep testing
    assert KS.zone(2000, 25, 50, 0.1) == "kill"       # B: the same $80 CPA at $2,000, cut it
    assert KS.zone(100, 0, 50, 0.1) == "test"         # no purchase yet, under 2.3x target
    assert KS.zone(130, 0, 50, 0.1) == "kill"         # no purchase past 2.3x target
    assert KS.zone(5000, 160, 50, 0.1) == "scale"     # CPA $31 on real volume


def test_lines_close_in_on_target():
    pts = KS.lines(50, 0.1, 50, 100000)
    cut = [p["cut_cpa"] for p in pts if p["cut_cpa"]]
    sc = [p["scale_cpa"] for p in pts if p["scale_cpa"]]
    assert cut[0] > cut[-1] > 50 and sc[0] < sc[-1] < 50             # both lines tighten toward target as spend grows
    assert all(b <= a + 1e-6 for a, b in zip(cut, cut[1:])) and all(b >= a - 1e-6 for a, b in zip(sc, sc[1:]))


# ---------------------------------------------------------------- budget steps
def test_bands_and_ramps():
    assert BR.band(-30) == "cut" and BR.band(15) == "+10-20%" and BR.band(20) == "+10-20%" and BR.band(250) == "over +100%"
    d = pd.to_datetime
    ev = pd.DataFrame([
        {"event_time": d("2026-01-01 10:00"), "date": d("2026-01-01"), "level": "campaign", "entity_id": "c1", "entity_name": "c",
         "old_budget": 1000, "new_budget": 1200},
        {"event_time": d("2026-01-02 10:00"), "date": d("2026-01-02"), "level": "campaign", "entity_id": "c1", "entity_name": "c",
         "old_budget": 1200, "new_budget": 1440},
        {"event_time": d("2026-01-10 10:00"), "date": d("2026-01-10"), "level": "campaign", "entity_id": "c1", "entity_name": "c",
         "old_budget": 1440, "new_budget": 1000}])
    r = BR.ramps(ev, {"ramp_gap_days": 3})
    assert len(r) == 2 and r.n_changes.tolist() == [2, 1]
    assert r.step_pct.iloc[0] == pytest.approx(44.0) and r.end_date.iloc[0] == d("2026-01-02")


def test_pooled_band_is_spend_weighted():
    steps = pd.DataFrame({"band": ["+20-30%"] * 3, "clean": [True] * 3, "step_pct": [25] * 3, "pre_lift": [1.0] * 3,
                          "value_after_3d": [90.0, 0.0, 300.0], "expected_value_3d": [100.0, 10.0, 300.0],
                          "net_roas_change_3d": [-0.1, -1.0, 0.0], "extra_spend_per_day_3d": [10.0, 1.0, 10.0],
                          "extra_value_per_day_3d": [60.0, 0.0, 60.0], "cpa_change_3d": [0.1, None, 0.0], "spend_change_3d": [0.25] * 3})
    b = BR.bands(steps, {"tolerance_pct": 10, "min_changes": 3}, be=5.0).set_index("band").loc["+20-30%"]
    assert b.net_roas_change == pytest.approx(390 / 410 - 1, abs=1e-3)   # a zero-sale small campaign barely moves it
    assert b.marginal_roas == pytest.approx(120 / 21, abs=0.01)
    assert bool(b.holds)


# ---------------------------------------------------------------- derived tables
def test_budget_amount_and_lookalike_width():
    assert derived._amount("12500.0 INR Per day") == 12500.0 and derived._amount("Lifetime 5000 INR") is None
    assert derived._width(["Lookalike (IN, 2%) - x", "Lookalike (IN, 8% to 10%) - x"]) == "stacked 0-10%"
    assert derived._width(["Lookalike (IN, 3% to 5%) - x"]) == "up to 5%"
    assert derived._width(["Lookalike (IN, 1%) - x"]) == "0-2%"
    assert derived._seed(["Lookalike - CA - Purchase - 180 days"]) == "purchase"
    assert derived._seed(["Lookalike - CA - Purchase", "Lookalike - CA - Add to Cart"]) == "mixed"


# ---------------------------------------------------------------- audiences
def test_audience_families_and_verdicts():
    A = _mod("data-analyst", "audience_scale")
    a = pd.DataFrame([
        {"adset_id": "1", "audience_type": "broad", "funnel_stage": "TOF", "advantage_audience": "off", "interest_stack": "none",
         "lal_seed": None, "lal_width": None, "retarget_window_days": None, "catalogue": False, "excludes_buyers": False,
         "age_min": 18, "age_max": 65, "gender_target": "women only", "placements": "advantage plus placements"},
        {"adset_id": "2", "audience_type": "lookalike", "funnel_stage": "TOF", "advantage_audience": "off", "interest_stack": "none",
         "lal_seed": "purchase", "lal_width": "stacked 0-10%", "retarget_window_days": None, "catalogue": False, "excludes_buyers": True,
         "age_min": 25, "age_max": 65, "gender_target": "all genders", "placements": "manual"}])
    days = pd.DataFrame({"adset_id": ["1"] * 120 + ["2"] * 2, "date": list(pd.date_range("2026-01-01", periods=120)) + [pd.Timestamp("2026-03-01")] * 2,
                         "spend": [1000.0] * 120 + [100.0] * 2, "value": [3000.0] * 122, "purchases": [1.0] * 122})
    cov = A.coverage(a, days, cpa=1000).set_index("family")
    assert cov.loc["broad, Advantage+ audience off", "verdict"] == "scaled"
    assert cov.loc["lookalike: purchase seed, stacked 0-10%", "verdict"] == "under-tested"
    assert cov.loc["lookalike: engagers seed, 0-2%", "verdict"] == "never tried"
    assert cov.loc["past buyers", "group"] == "retention" and cov.loc["past buyers", "test_idea"]


# ---------------------------------------------------------------- creative elements and the visual tagger
def test_shot_from_v1_labels():
    C = _mod("creative-intel", "creative_cells")
    assert C._shot({"el_talent": "model", "el_production": "studio_photo"}) == "model shot"
    assert C._shot({"el_talent": "creator_ugc", "el_production": "ugc_phone"}) == "UGC"
    assert C._shot({"el_talent": "none", "el_production": "studio_photo"}) == "product only"
    assert C._shot({}) is None


def test_visual_tagger_keeps_closed_lists_and_finds_a_key_above(tmp_path, monkeypatch):
    V = _mod("creative-intel", "visual_tag")
    v = V.valid({"shot_type": "model_shot", "shoot_style": "made_up", "packaging_shown": "yes"})
    assert v["shot_type"] == "model_shot" and v["shoot_style"] is None and v["packaging_shown"] is None
    assert set(v) == set(V.FIELDS)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    ws = tmp_path / "repo" / "clients" / "b1"
    ws.mkdir(parents=True)
    assert V.gemini_key(ws) is None
    (tmp_path / ".env").write_text("OTHER=1\nGEMINI_API_KEY=k-test\n", encoding="utf-8")
    assert V.gemini_key(ws) == "k-test"
    assert V.PLAN_LIMIT.search("Claude Code returned an error result: You've hit your 5-hour limit")
    s = V.schema()
    assert s["properties"]["shot_type"]["enum"][0] == "model_shot" and json.dumps(s)


def test_learned_step_never_passes_r4(tmp_path):
    PR = _mod("decision-planner", "pause_rules")
    out = tmp_path / "outputs" / "decision-planner"
    out.mkdir(parents=True)
    f = out / "budget_summary.json"
    f.write_text(json.dumps({"learned": {"step_pct": 40, "source": "account", "firm": True}}), encoding="utf-8")
    assert PR.knobs(None, tmp_path)["scale_step_pct"] == 20                # R4 caps a learned +40%
    f.write_text(json.dumps({"learned": {"step_pct": 12, "source": "account", "firm": True}}), encoding="utf-8")
    assert PR.knobs(None, tmp_path)["scale_step_pct"] == 12
    f.write_text(json.dumps({"learned": {"step_pct": 12, "source": "account", "firm": False}}), encoding="utf-8")
    assert PR.knobs(None, tmp_path)["scale_step_pct"] == 20                # not firm: the default stands
