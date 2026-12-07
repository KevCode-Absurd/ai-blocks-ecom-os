"""The desk's insights engine (core/console/insights.py) and the buyer's goal (core/console/goal_prefs.py), on a small
synthetic brand: which campaigns are live (fresh status file or the structure tables), the confidence rule, findings
ranked by the goal, levers, the sale split, the brief, the facts payload, the cache, and the routes. One smoke test
reads the safe test brand when this computer has it (C:/aib/brand-test, dry run); nothing here writes to it."""

from __future__ import annotations

import json
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

from core.console import desk_routes, goal_prefs, insights
from core.memory.warehouse import connect, init_schema

LAST = date(2026, 6, 30)
DAYS = [str(LAST - timedelta(days=i)) for i in range(59, -1, -1)]      # 60 days ending LAST
SALE = set(DAYS[-20:-10])                                              # ten sale days inside the 30-day window

# ad: (campaign, ad set, spend a day, purchases a day, value a day, days it ran)
ADS = {"301": ("101", "201", 1500.0, 3.0, 12000.0, DAYS),               # strong seller
       "302": ("101", "201", 500.0, 0.1, 500.0, DAYS),                  # weak, still on
       "311": ("102", "202", 800.0, 1.0, 3000.0, DAYS[:40]),            # on, but stopped spending 20 days ago
       "321": ("103", "203", 300.0, 0.0, 0.0, DAYS),                    # traffic campaign
       "331": ("104", "204", 900.0, 1.0, 2500.0, DAYS[:30]),            # paused
       "351": ("105", "205", 700.0, 1.0, 4000.0, DAYS[-2:])}            # launched after the structure snapshot


def _brand(tmp_path: Path) -> Path:
    root = tmp_path / "brand-y"
    root.mkdir()
    con = connect(root / "warehouse.duckdb")
    init_schema(con)
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("CREATE SCHEMA IF NOT EXISTS safe")
    con.execute("CREATE TABLE raw.meta_campaigns (campaign_id VARCHAR, campaign_name VARCHAR, objective VARCHAR, status VARCHAR, "
                "effective_status VARCHAR, budget_level VARCHAR, daily_budget VARCHAR, spend_2026_01_01_to_2026_06_25 VARCHAR)")
    con.execute("INSERT INTO raw.meta_campaigns VALUES "
                "('101', 'Rings - broad', 'OUTCOME_SALES', 'ACTIVE', 'ACTIVE', 'CBO (campaign budget)', '5000', NULL), "
                "('102', 'Old sale', 'OUTCOME_SALES', 'ACTIVE', 'ACTIVE', 'CBO (campaign budget)', '2000', NULL), "
                "('103', 'Blog traffic', 'OUTCOME_TRAFFIC', 'ACTIVE', 'ACTIVE', 'CBO (campaign budget)', '300', NULL), "
                "('104', 'Paused test', 'OUTCOME_SALES', 'PAUSED', 'PAUSED', 'ABO (ad set budget)', NULL, NULL)")
    con.execute("CREATE TABLE raw.meta_adsets (adset_id VARCHAR, adset_name VARCHAR, campaign_id VARCHAR, status VARCHAR, "
                "effective_status VARCHAR, budget_level VARCHAR, daily_budget VARCHAR)")
    con.execute("INSERT INTO raw.meta_adsets VALUES ('201', 'Broad', '101', 'ACTIVE', 'ACTIVE', 'CBO (campaign budget)', NULL), "
                "('202', 'Broad', '102', 'ACTIVE', 'ACTIVE', 'CBO (campaign budget)', NULL), "
                "('203', 'Readers', '103', 'ACTIVE', 'ACTIVE', 'CBO (campaign budget)', NULL), "
                "('204', 'LAL', '104', 'PAUSED', 'CAMPAIGN_PAUSED', 'ABO (ad set budget)', '900')")
    con.execute("CREATE TABLE raw.meta_ads (ad_id VARCHAR, ad_name VARCHAR, adset_id VARCHAR, campaign_id VARCHAR, status VARCHAR, "
                "effective_status VARCHAR)")
    con.execute("INSERT INTO raw.meta_ads VALUES ('301', 'Reel 1', '201', '101', 'ACTIVE', 'ACTIVE'), "
                "('302', 'Static 2', '201', '101', 'ACTIVE', 'ACTIVE'), ('311', 'Sale reel', '202', '102', 'ACTIVE', 'ACTIVE'), "
                "('321', 'Blog', '203', '103', 'ACTIVE', 'ACTIVE'), ('331', 'LAL reel', '204', '104', 'PAUSED', 'CAMPAIGN_PAUSED')")
    rows = []
    for ad, (cid, sid, s, p, v, days) in ADS.items():
        for d in days:
            rows.append((d, "ad", ad, f"ad {ad}", cid, sid, ad, s, p, v, d in SALE))
    # campaign, ad set and account rows are the sums of the ads
    import pandas as pd
    df = pd.DataFrame(rows, columns=["date", "level", "entity_id", "entity_name", "campaign_id", "adset_id", "ad_id", "spend",
                                     "purchases", "purchase_value", "is_promo_day"])
    for lvl, key in (("campaign", "campaign_id"), ("adset", "adset_id")):
        g = df.groupby(["date", key], as_index=False).agg(spend=("spend", "sum"), purchases=("purchases", "sum"),
                                                          purchase_value=("purchase_value", "sum"), is_promo_day=("is_promo_day", "max"),
                                                          campaign_id=("campaign_id", "first"), adset_id=("adset_id", "first"))
        for r in g.to_dict("records"):
            rows.append((r["date"], lvl, r[key], f"{lvl} {r[key]}", r["campaign_id"], r["adset_id"] if lvl == "adset" else None,
                         None, r["spend"], r["purchases"], r["purchase_value"], r["is_promo_day"]))
    a = df.groupby("date", as_index=False).agg(spend=("spend", "sum"), purchases=("purchases", "sum"),
                                               purchase_value=("purchase_value", "sum"), is_promo_day=("is_promo_day", "max"))
    for r in a.to_dict("records"):
        rows.append((r["date"], "account", "act", "act", None, None, None, r["spend"], r["purchases"], r["purchase_value"], r["is_promo_day"]))
    con.executemany("INSERT INTO main.meta_daily_insights (date, level, entity_id, entity_name, campaign_id, adset_id, ad_id, spend, "
                    "purchases, purchase_value, is_promo_day, impressions, link_clicks) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1000, 20)",
                    [(*r[:11],) for r in rows])
    con.execute("UPDATE main.meta_daily_insights SET campaign_id = entity_id WHERE level = 'campaign'")
    # placements for campaign 101 (daily): Instagram reels sells, Audience Network does not
    con.execute("CREATE TABLE raw.meta_campaign_daily_by_placement (date_start VARCHAR, campaign_id VARCHAR, publisher_platform VARCHAR, "
                "platform_position VARCHAR, attribution_setting VARCHAR, spend VARCHAR, impressions VARCHAR, link_clicks VARCHAR, "
                "purchases VARCHAR, purchase_value VARCHAR)")
    con.executemany("INSERT INTO raw.meta_campaign_daily_by_placement VALUES (?, '101', ?, ?, '7d_click', ?, '1000', '20', ?, ?)",
                    [(d, pf, pos, s, p, v) for d in DAYS for pf, pos, s, p, v in
                     (("instagram", "instagram_reels", "1500", "3", "12000"), ("audience_network", "an_classic", "500", "0.1", "500"))])
    con.execute("CREATE TABLE main.adset_audiences (adset_id VARCHAR, adset_name VARCHAR, campaign_id VARCHAR, audience_type VARCHAR, "
                "funnel_stage VARCHAR, budget_level VARCHAR)")
    con.execute("INSERT INTO main.adset_audiences VALUES ('201', 'Broad', '101', 'broad', 'TOF', 'CBO (campaign budget)'), "
                "('202', 'Broad', '102', 'broad', 'TOF', 'CBO (campaign budget)'), ('204', 'LAL', '104', 'lookalike', 'TOF', 'ABO (ad set budget)')")
    con.execute("INSERT INTO main.meta_creatives (ad_id, ad_name, format, primary_text, headline, n_videos, video_lengths_s) VALUES "
                "('301', 'Reel 1', 'video', 'Gold hoops at ₹999 😍 20% off today', 'Shop now', 1, '14.5'), "
                "('302', 'Static 2', 'single_image', 'Made by hand in Jaipur, in small batches, for every day', 'See the range', 0, NULL)")
    con.execute("CREATE TABLE safe.orders_daily AS SELECT CAST(d AS DATE) date, 20000.0 revenue, 6000.0 gross_profit, 5 orders "
                "FROM (VALUES " + ", ".join(f"('{d}')" for d in DAYS) + ") t(d)")
    con.close()
    return root


@pytest.fixture(autouse=True)
def fresh_cache():
    insights.clear_cache()
    goal_prefs._defaults_cache.clear()
    yield
    insights.clear_cache()


def _live(root, payload):
    p = root / "outputs" / "console" / "live_status.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload), encoding="utf-8")


# ------------------------------------------------------------------ campaign sets

def test_campaign_sets_from_the_structure_tables(tmp_path):
    s = insights.campaign_sets(_brand(tmp_path))
    assert s["as_of"] == str(LAST) and s["status_source"] == "structure_table" and s["status_as_of"] == "2026-06-25"
    assert [x["id"] for x in s["live"]] == ["101", "105"]
    rings = s["live"][0]
    assert rings["budget_level"] == "CBO" and rings["daily_budget"] == 5000 and rings["live_adsets"] == 1 and rings["live_ads"] == 2
    assert rings["spend_7d"] == 14000 and rings["last_spend_date"] == str(LAST) and rings["status"] == "ACTIVE"
    new = s["live"][1]                         # not in the snapshot, spent in the last 2 data days
    assert new["status"] == "unknown" and new["new_since_structure"] and new["objective"] is None
    assert [x["id"] for x in s["not_delivering"]] == ["102"]
    assert s["not_delivering"][0]["last_spend_date"] == DAYS[39] and "no spend" in s["not_delivering"][0]["reason"]
    assert [x["id"] for x in s["non_sales"]] == ["103"]
    assert set(rings) >= {"id", "name", "objective", "budget_level", "daily_budget", "live_adsets", "live_ads", "last_spend_date"}


def test_a_fresher_live_status_file_wins(tmp_path):
    root = _brand(tmp_path)
    _live(root, {"as_of": "2026-06-30T10:00:00+05:30", "campaigns": [
        {"id": "101", "name": "Rings - broad", "effective_status": "ACTIVE", "daily_budget": 6000, "objective": "OUTCOME_SALES", "spend_7d": 14000},
        {"id": "102", "name": "Old sale", "effective_status": "ACTIVE", "daily_budget": 2000, "objective": "OUTCOME_SALES", "spend_7d": 0}],
        "adsets": [{"id": "201", "campaign_id": "101", "effective_status": "ACTIVE"}, {"id": "202", "campaign_id": "102", "effective_status": "ACTIVE"}],
        "ads": [{"id": "301", "campaign_id": "101", "adset_id": "201", "effective_status": "ACTIVE"},
                {"id": "311", "campaign_id": "102", "adset_id": "202", "effective_status": "ACTIVE"}]})
    s = insights.campaign_sets(root)
    assert s["status_source"] == "meta_live" and s["status_as_of"].startswith("2026-06-30")
    assert [x["id"] for x in s["live"]] == ["101"] and s["live"][0]["daily_budget"] == 6000 and s["live"][0]["live_ads"] == 1
    assert [x["id"] for x in s["not_delivering"]] == ["102"] and s["non_sales"] == []   # 103 and 105 are not on per Meta


def test_an_older_live_status_file_is_ignored(tmp_path):
    root = _brand(tmp_path)
    _live(root, {"as_of": "2026-06-01T10:00:00", "campaigns": [], "adsets": [], "ads": []})
    assert insights.campaign_sets(root)["status_source"] == "structure_table"


# ------------------------------------------------------------------ the confidence rule and effects

class _C:
    metric, step, acct_cpa = "roas", 0.2, 500.0


def test_confidence_rule():
    base = {"spend": 100000.0, "purchases": 200.0, "purchase_value": 400000.0, "gross_profit": None}   # ROAS 4, CPA 500
    strong = insights._judge({"spend": 20000.0, "purchases": 40.0, "purchase_value": 120000.0, "gross_profit": None}, base, _C, 30)
    assert strong["confidence"] == "strong" and strong["direction"] == "good" and round(strong["gap"], 2) == 0.5
    assert round(strong["effect"]) == round(20000 / 30 * 7 * 0.2 * (6 - 4))                     # one 20% step at the edge
    likely = insights._judge({"spend": 3000.0, "purchases": 12.0, "purchase_value": 15000.0, "gross_profit": None}, base, _C, 30)
    assert likely["confidence"] == "likely"                                                       # 12 purchases, gap 25%, spend under 3x CPA
    early = insights._judge({"spend": 1000.0, "purchases": 3.0, "purchase_value": 6000.0, "gross_profit": None}, base, _C, 30)
    assert early["confidence"] == "early"
    # a big spender with no sales is not hidden: it counts the purchases its spend would have bought
    dud = insights._judge({"spend": 16000.0, "purchases": 0.0, "purchase_value": 0.0, "gross_profit": None}, base, _C, 30)
    assert dud["direction"] == "bad" and dud["confidence"] == "strong"
    assert round(dud["effect"]) == round(16000 / 30 * 7 * 4 * insights.CONSERVATIVE)
    assert "30 purchases" in insights.CONFIDENCE_RULE and "early" in insights.CONFIDENCE_RULE.lower()


# ------------------------------------------------------------------ analyse

def test_analyse_a_campaign(tmp_path):
    root = _brand(tmp_path)
    a = insights.analyse(root, "101")
    assert set(a) >= {"scope", "scope_name", "window", "goal", "as_of", "sections", "metric", "totals"}
    assert a["scope"] == "101" and a["scope_name"] == "Rings - broad" and a["as_of"] == str(LAST)
    assert a["window"] == {"from": DAYS[-30], "to": str(LAST)} and a["goal"]["first"] == "gp_after_ads" and a["metric"] == "poas"
    ids = {s["id"] for s in a["sections"]}
    assert ids == {"placements", "age_gender", "region_device", "audiences", "structure", "budget", "creatives", "copy"}
    for s in a["sections"]:
        assert set(s) >= {"id", "title", "window", "takeaway", "chart", "findings", "table", "needs", "sale_split"}
        assert len(s["findings"]) <= 3 and all(f["confidence"] != "early" for f in s["findings"])
        assert s["chart"]["kind"] in ("bars", "split", "compare")
    pl = next(s for s in a["sections"] if s["id"] == "placements")
    an = next(f for f in pl["findings"] if "Audience Network" in f["text"])
    assert an["direction"] == "bad" and an["confidence"] in ("likely", "strong") and an["effect_week_inr"] > 0
    assert an["lever"]["kind"] == "exclude_placement" and an["lever"]["value"] == "audience_network:an_classic"
    assert an["lever"]["id"] == "101" and 0 < an["share_spend"] < 1
    assert pl["takeaway"].startswith("Instagram reels") and "Audience Network classic" in pl["takeaway"]
    assert pl["sale_split"] and set(pl["sale_split"]) == {"sale", "non_sale"}
    assert {r[0] for r in pl["table"]["rows"]} == {"Instagram reels", "Audience Network classic"}
    cr = next(s for s in a["sections"] if s["id"] == "creatives")
    assert cr["needs"] == "gemini" and cr["tagged_share"] == 0 and isinstance(cr["gemini_key"], bool) and cr["needs_note"]
    weak = next(f for f in cr["findings"] if f["id"] == "creatives:ad:302")
    assert weak["lever"] == {**weak["lever"], "kind": "pause", "level": "ad", "id": "302"}
    cp = next(s for s in a["sections"] if s["id"] == "copy")
    assert any(r[0] == "Price in the copy" for r in cp["table"]["rows"])
    assert next(s for s in a["sections"] if s["id"] == "budget")["needs"] == "more_data"   # no budget history at all
    assert a["totals"]["spend"] == 60000 and a["totals"]["roas"] == 6.25 and a["totals"]["poas"] == pytest.approx(1.875, abs=0.01)


def test_early_findings_show_only_when_asked(tmp_path):
    root = _brand(tmp_path)
    shown = sum(len(s["findings"]) for s in insights.analyse(root, "101")["sections"])
    every = insights.analyse(root, "101", include_early=True)
    assert sum(len(s["findings"]) for s in every["sections"]) >= shown
    assert any(f["confidence"] == "early" for s in every["sections"] for f in s["findings"])


def test_the_goal_picks_the_metric(tmp_path):
    root = _brand(tmp_path)
    assert insights.analyse(root, "101", goal="revenue")["metric"] == "roas"
    a = insights.analyse(root, "101", goal="new_customers")
    assert a["metric"] == "cpa" and a["effect_unit"] == "ad spend"
    assert "a purchase" in next(s for s in a["sections"] if s["id"] == "placements")["takeaway"]
    assert insights.analyse(root, "101", money=False)["metric"] == "roas"            # no gross profit for who may not see money
    assert "poas" not in insights.analyse(root, "101", money=False)["totals"]


def test_analyse_the_account_and_bad_input(tmp_path):
    root = _brand(tmp_path)
    a = insights.analyse(root)
    assert a["scope"] == "account" and a["scope_name"] == "Whole account" and a["totals"]["spend"] == 78400   # 311 ran 10 days into the window
    with pytest.raises(ValueError):
        insights.analyse(root, "1; drop table x")
    with pytest.raises(ValueError):
        insights.analyse(root, "999")
    with pytest.raises(ValueError):
        insights.analyse(root, "101", frm="30/06/2026")


def test_cache_is_warm_and_follows_the_goal(tmp_path):
    root = _brand(tmp_path)
    a = insights.analyse(root, "101")
    t = time.perf_counter()
    assert insights.analyse(root, "101") is a and time.perf_counter() - t < 0.01
    goal_prefs.save(root, {"first": "roas"}, "owner")
    b = insights.analyse(root, "101")
    assert b is not a and b["goal"]["first"] == "roas" and b["metric"] == "roas"


def test_copy_features():
    import pandas as pd
    f = insights._copy_features(pd.DataFrame({"ad_id": ["1", "2", "3"], "primary_text": ["Now ₹1,499 only ✨", "Flat 30% off", None],
                                              "headline": ["सोने की बालियाँ", "Shop", None]}))
    r = f.set_index("ad_id").to_dict("index")
    assert r["1"]["price"] == "Price in the copy" and r["1"]["emoji"] == "Emoji in the copy" and r["1"]["script"] == "Indian script in the copy"
    assert r["2"]["offer"] == "Offer in the copy" and r["2"]["price"] == "No price in the copy"
    assert r["3"]["length"] == "No primary text" and r["1"]["length"].startswith("Short")


# ------------------------------------------------------------------ brief and facts

def test_brief(tmp_path):
    root = _brand(tmp_path)
    b = insights.brief(root, "101")
    assert b["campaign"]["id"] == "101" and b["campaign"]["group"] == "live" and b["as_of"] == str(LAST)
    assert 3 <= len(b["lines"]) <= 5 and b["lines"][0].startswith("Last 30 days:")
    assert b["lines"][-1].startswith("Next:")
    assert 1 <= len(b["top_levers"]) <= 3 and all(set(x) >= {"kind", "level", "id", "name", "value", "why"} for x in b["top_levers"])
    assert insights.brief(root, "102")["campaign"]["group"] == "not_delivering"
    with pytest.raises(ValueError):
        insights.brief(root, "account")


def test_facts_are_compact_and_hold_only_computed_numbers(tmp_path):
    root = _brand(tmp_path)
    f = insights.facts(root, "101")
    text = json.dumps(f, ensure_ascii=False)
    assert len(text) < 12000 and "rows" not in text
    assert f["metric"] == "poas" and f["totals"]["spend"] == 60000 and len(f["sections"]) == 8


# ------------------------------------------------------------------ goal prefs

def test_goal_defaults_follow_goal_yaml_and_the_rules(tmp_path):
    root = _brand(tmp_path)
    g = goal_prefs.get(root)
    assert g["first"] == "gp_after_ads" and g["order"] == list(goal_prefs.IDS) and g["source"] == "default"
    assert g["floors"]["max_budget_step_pct"] == 20 and g["floors"]["max_daily_loss"] is None
    assert g["mode_line"].startswith("Protect profit: gross profit after ads first")
    (root / "goal.yaml").write_text("goal:\n  priority: [revenue, gross_profit]\n", encoding="utf-8")
    g = goal_prefs.get(root)
    assert g["first"] == "revenue" and g["order"][:2] == ["revenue", "gp_after_ads"] and g["source"] == "goal.yaml"


def test_goal_save_and_checks(tmp_path):
    root = _brand(tmp_path)
    g = goal_prefs.save(root, {"order": ["roas", "revenue", "gp_after_ads", "new_customers"],
                               "floors": {"min_roas": 1.6, "max_daily_loss": 5000, "max_budget_step_pct": 15}}, "owner")
    assert g["first"] == "roas" and g["source"] == "desk" and g["set_by"] == "owner"
    assert g["mode_line"] == "Hold efficiency: ROAS first, ROAS at least 1.6, loss at most ₹5k a day"
    g = goal_prefs.save(root, {"first": "gp_after_ads"}, "owner")
    assert g["order"] == ["gp_after_ads", "roas", "revenue", "new_customers"] and g["floors"]["min_roas"] == 1.6
    assert g["mode_line"].startswith("Protect profit: gross profit after ads first, ROAS at least 1.6")
    assert goal_prefs.save(root, {"floors": {"max_budget_step_pct": None}}, "owner")["floors"]["max_budget_step_pct"] == 20
    for bad in ({"first": "likes"}, {"order": ["roas", "roas", "revenue", "gp_after_ads"]}, {"floors": {"max_budget_step_pct": 35}},
                {"floors": {"min_roas": "lots"}}, {"floors": {"speed": 1}}, {"floors": {"max_daily_loss": -1}}):
        with pytest.raises(ValueError):
            goal_prefs.save(root, bad, "owner")
    assert json.loads(goal_prefs.path(root).read_text(encoding="utf-8"))["order"][0] == "gp_after_ads"


# ------------------------------------------------------------------ routes

def test_routes_are_registered(tmp_path):
    desk_routes.load()
    for p in ("desk/campaigns", "desk/analysis", "desk/brief", "desk/goal"):
        assert p in desk_routes.GET
    assert desk_routes.POST["desk/goal"]["role"] == "owner" and desk_routes.POST["desk/goal"]["write"] is True
    root = _brand(tmp_path)
    ctx = {"by": "owner", "nomoney": False}
    assert desk_routes.handle_get(root, "desk/campaigns", {}, ctx)["live"][0]["id"] == "101"
    a = desk_routes.handle_get(root, "desk/analysis", {"scope": "101", "early": "1"}, ctx)
    assert a["scope"] == "101" and any(f["confidence"] == "early" for s in a["sections"] for f in s["findings"])
    assert desk_routes.handle_get(root, "desk/analysis", {"scope": "101"}, {"by": "x", "nomoney": True})["metric"] == "roas"
    assert desk_routes.handle_get(root, "desk/brief", {"id": "101"}, ctx)["campaign"]["id"] == "101"
    assert desk_routes.handle_post(root, "desk/goal", {"first": "revenue"}, ctx)["first"] == "revenue"


# ------------------------------------------------------------------ the safe test brand (read only)

TEST_BRAND = Path("C:/aib/brand-test")


def test_smoke_on_the_test_brand():
    if not (TEST_BRAND / "warehouse.duckdb").exists():
        return
    import duckdb
    try:
        s = insights.campaign_sets(TEST_BRAND)
    except duckdb.IOException:
        return
    assert all((x["spend_7d"] or 0) > 0 for x in s["live"])
    if s["status_source"] == "meta_live":
        assert len(s["live"]) == 3 and len(s["not_delivering"]) == 1     # what Meta showed on 29 Nov
    else:   # the stale snapshot: the campaign launched since it still shows as live (status unknown)
        assert len(s["live"]) >= 3 and any(x["new_since_structure"] for x in s["live"]) and s["not_delivering"]
    old = s["not_delivering"][0]
    assert old["last_spend_date"] is None or old["last_spend_date"] < s["as_of"]
    top = s["live"][0]["id"]
    insights.clear_cache()
    t = time.perf_counter()
    a = insights.analyse(TEST_BRAND, top)
    assert len(a["sections"]) == 8 and a["scope"] == top and time.perf_counter() - t < 3
    b = insights.brief(TEST_BRAND, top)
    assert 3 <= len(b["lines"]) <= 5
    assert len(json.dumps(insights.facts(TEST_BRAND, top), ensure_ascii=False)) < 12000
