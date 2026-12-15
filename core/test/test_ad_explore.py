"""Explore (core/engine/ad_explore.py): stacked filters, layers and winners, best combinations, the new traits (budget
type, angle, who is in it, video length, funnel stage, objective) and Meta's pair limits, on the small synthetic
warehouse from test_ad_analytics plus a campaigns table. No network, no model, no Meta."""

from __future__ import annotations

import json

import duckdb
import pytest

from core.engine import ad_analytics as aa
from core.engine import ad_explore as ax
from core.test.test_ad_analytics import BE, FROM, TO, _warehouse


@pytest.fixture
def brand(tmp_path, monkeypatch):
    root = tmp_path / "brand-ax"
    root.mkdir()
    (root / "connections.yaml").write_text("meta:\n  route: mcp\n  account_id: act_42\n", encoding="utf-8")
    _warehouse(root)
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    con.execute("""CREATE TABLE raw.meta_campaigns (campaign_id VARCHAR, objective VARCHAR, budget_level VARCHAR,
        smart_promotion_type VARCHAR, daily_budget VARCHAR, lifetime_budget VARCHAR)""")
    con.execute("INSERT INTO raw.meta_campaigns VALUES ('c1', 'OUTCOME_SALES', 'CBO (campaign budget)', 'GUIDED_CREATION', '5000', NULL), "
                "('c2', 'OUTCOME_SALES', NULL, 'AUTOMATED_SHOPPING_ADS', '2000', NULL), ('c3', 'OUTCOME_TRAFFIC', NULL, NULL, NULL, NULL)")
    con.execute("ALTER TABLE main.adset_audiences ADD COLUMN funnel_stage VARCHAR")
    con.execute("UPDATE main.adset_audiences SET funnel_stage = CASE adset_id WHEN 's2' THEN 'BOF' ELSE 'TOF' END")
    con.execute("UPDATE main.meta_creatives SET video_lengths_s = '12.5' WHERE ad_id IN ('1', '2')")
    con.close()
    monkeypatch.setattr(aa, "breakeven", lambda r: BE)
    aa.clear_cache()
    return root


def test_new_traits_come_from_campaigns_elements_and_videos(brand):
    a = aa.ad_attrs(brand)
    assert a["1"]["budget"] == "CBO" and a["2"]["budget"] == "Advantage+ shopping" and a["4"]["budget"] == "ABO"
    assert a["1"]["objective"] == "Sales" and a["4"]["objective"] == "Traffic"
    assert a["1"]["funnel"] == "Prospecting (TOF)" and a["2"]["funnel"] == "Retargeting (BOF)"
    assert a["1"]["angle"] == "Gift" and a["3"]["angle"] == aa.NOT_TAGGED and a["1"]["talent"] == "Model"
    assert a["1"]["length"] == "Under 15s" and a["3"]["length"] == "Not a video" and a["4"]["length"] == "Video, length unknown"
    for d in ("budget", "objective", "funnel", "angle", "talent", "length"):
        assert aa.DIMS[d]["src"] == "ad"


def test_filters_narrow_the_grid_and_say_what_share_is_left(brand):
    full = ax.explore(brand, "format", "audience", None, None, FROM, TO)
    r = ax.explore(brand, "format", "audience", None, {"budget": ["CBO"]}, FROM, TO)
    assert r["ok"] and r["total"]["spend"] < full["total"]["spend"]
    assert r["total"]["spend"] == 7000 + 2100                # ads 1 and 3 run in the CBO campaign c1
    assert 0 < r["share_of_all"] < 1
    j = ax.explore(brand, "format", "audience", None, json.dumps({"budget": ["CBO"]}), FROM, TO)
    assert j["total"] == r["total"]                           # filters arrive as JSON text from the route


def test_ad_traits_stack_on_age_and_gender_rows(brand):
    r = ax.explore(brand, "age", "gender", None, {"budget": ["CBO"], "audience": ["Broad"], "format": ["Video"]}, FROM, TO)
    assert r["ok"] and r["source"] == "demo"
    cell = {(r["cols"][c["x"]], r["rows"][c["y"]]): c for c in r["cells"]}
    assert cell[("25-34", "Female")]["spend"] == 600 and cell[("25-34", "Female")]["orders"] == 2


def test_layers_name_a_winner_per_cell_and_ages_run_in_order(brand):
    r = ax.explore(brand, "age", "gender", "format", None, FROM, TO)
    assert r["ok"] and {l["value"] for l in r["layers"]} == {"Video", "Image"}
    assert r["cols"] == sorted(r["cols"])
    c = next(c for c in r["cells"] if r["cols"][c["x"]] == "25-34" and r["rows"][c["y"]] == "Female")
    assert c["best"]["value"] in ("Video", "Image") and c["best"]["conf"] == "Hunch"
    assert sum(l["spend"] for l in r["layers"]) == r["total"]["spend"]


def test_traits_meta_cannot_cross_are_refused_even_as_filters(brand):
    r = ax.explore(brand, "format", "audience", None, {"age": ["25-34"], "placement": ["Instagram Reels"]}, FROM, TO)
    assert not r["ok"] and "Meta can't" in r["why"]
    assert not ax.explore(brand, "age", "gender", "age", None, FROM, TO)["ok"]
    assert not ax.best(brand, ["age", "region"], None, FROM, TO)["ok"]
    assert ax.check(["format", "hook", "angle", "talent", "length", "budget", "audience", "age", "gender"]) is None
    assert "up to 5" in ax.best(brand, ["format", "hook", "angle", "talent", "length", "budget"], None, FROM, TO)["why"]


def test_best_ranks_on_the_cautious_number_and_labels_confidence(brand):
    r = ax.best(brand, ["format", "audience"], None, FROM, TO, sort="roas", min_orders=1)
    assert r["ok"] and r["rows"]
    adj = [x["roas_adj"] for x in r["rows"]]
    assert adj == sorted(adj, reverse=True)
    assert all(x["conf"] in ("Firm", "Likely", "Hunch") for x in r["rows"])
    assert all(x["orders"] >= 1 for x in r["rows"])
    none = ax.best(brand, ["format", "audience"], None, FROM, TO, min_orders=999)
    assert none["ok"] and not none["rows"] and any("No combination" in n for n in none["notes"])


def test_shrinkage_pulls_thin_wins_toward_the_average():
    st = ax._stats(100, 1, 2000, BE, False, 2.0, 50.0)      # one lucky order at 20x
    assert st["roas"] == 20 and st["roas_adj"] == 5.0 and st["conf"] == "Hunch"
    assert st["poas"] == round(20 / BE, 2)


def test_values_list_what_a_trait_takes_inside_the_filters(brand):
    v = ax.values(brand, "format", {"audience": ["Retargeting"]}, FROM, TO)
    assert v["ok"] and [x["value"] for x in v["values"]] == ["Video"]


def test_routes_answer(brand):
    from core.console import desk_routes
    desk_routes.load()
    for p in ("desk/ad_analytics/explore", "desk/ad_analytics/values", "desk/ad_analytics/best"):
        assert p in desk_routes.GET
    r = desk_routes.handle_get(brand, "desk/ad_analytics/explore",
                               {"x": "age", "y": "gender", "z": "format", "filters": '{"budget":["CBO"]}', "from": FROM, "to": TO}, {})
    assert r["ok"] and r["layers"]
    b = desk_routes.handle_get(brand, "desk/ad_analytics/best", {"dims": "format,audience", "min_orders": "1", "from": FROM, "to": TO}, {})
    assert b["ok"] and len(json.dumps(b)) < 100_000
