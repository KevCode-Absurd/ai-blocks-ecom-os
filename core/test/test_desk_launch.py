"""Launch builder (core/console/launch.py): defaults from the data, the checks, the call plan (paused everywhere), drafts,
uploads, and Create through deploy's dry run or queue. A fake runner stands in for anything that would reach Meta.
Synthetic brands, plus one dry-run check on the safe test brand (C:/aib/brand-test, read mode) when it is there."""

from __future__ import annotations

import base64
import json
import socket
import subprocess
import urllib.request
from pathlib import Path

import pytest

from core.act import deploy, mcp_runner
from core.console import launch
from core.memory.warehouse import connect, init_schema

TEST_BRAND = Path("C:/aib/brand-test")


@pytest.fixture(autouse=True)
def no_outside(monkeypatch):
    """Nothing in these tests may leave this computer or start another program."""
    def boom(*a, **k):
        raise AssertionError("an outside call was made")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(deploy, "_http", boom)
    monkeypatch.setattr(mcp_runner, "run_call", boom)
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)
    launch._cache.clear()


def _brand(tmp_path, mode="read"):
    root = tmp_path / "brand-x"
    (root / "outputs" / "act").mkdir(parents=True)
    (root / "outputs" / "act" / "mode.json").write_text(json.dumps({"mode": mode}), encoding="utf-8")
    (root / "connections.yaml").write_text("meta:\n  route: mcp\n  account_id: act_123456\n", encoding="utf-8")
    con = connect(root / "warehouse.duckdb")
    init_schema(con)
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("CREATE TABLE raw.meta_campaigns (campaign_id VARCHAR, campaign_name VARCHAR, objective VARCHAR, budget_level VARCHAR, "
                "daily_budget DOUBLE, created_time VARCHAR, effective_status VARCHAR)")
    con.execute("""INSERT INTO raw.meta_campaigns VALUES
        ('c1', 'XY - TOF - Rings - 01/09', 'OUTCOME_SALES', 'CBO (campaign budget)', 4000, '2026-09-01', 'ACTIVE'),
        ('c2', 'XY - TOF - Chains - 05/09', 'OUTCOME_SALES', 'CBO (campaign budget)', 6000, '2026-09-05', 'PAUSED'),
        ('c3', 'XY - BOF - Visitors - 10/09', 'OUTCOME_SALES', 'CBO (campaign budget)', 9000, '2026-09-10', 'PAUSED')""")
    con.execute("CREATE TABLE raw.meta_adsets (adset_id VARCHAR, campaign_id VARCHAR, objective VARCHAR, optimization_goal VARCHAR, "
                "conversion_event VARCHAR, attribution_setting VARCHAR, pixel_id VARCHAR, geo_countries VARCHAR, created_time VARCHAR)")
    con.execute("""INSERT INTO raw.meta_adsets VALUES
        ('a1', 'c1', 'OUTCOME_SALES', 'OFFSITE_CONVERSIONS', 'PURCHASE', '1d_view_7d_click', '999', 'IN', '2026-09-01'),
        ('a2', 'c2', 'OUTCOME_SALES', 'OFFSITE_CONVERSIONS', 'PURCHASE', '1d_view_7d_click', '999', 'IN', '2026-09-05'),
        ('a3', 'c3', 'OUTCOME_SALES', 'OFFSITE_CONVERSIONS', 'PURCHASE', '1d_view_7d_click', '999', 'IN', '2026-09-10')""")
    con.execute("CREATE TABLE main.adset_audiences (adset_id VARCHAR, audience_type VARCHAR)")
    con.execute("INSERT INTO main.adset_audiences VALUES ('a1', 'broad'), ('a2', 'lookalike'), ('a3', 'retargeting')")
    con.execute("CREATE TABLE raw.meta_creatives (ad_id VARCHAR, page_id VARCHAR, instagram_user_id VARCHAR)")
    con.execute("INSERT INTO raw.meta_creatives VALUES ('ad1', '555', '777')")
    con.execute("CREATE TABLE raw.meta_ads (ad_id VARCHAR, adset_id VARCHAR, effective_status VARCHAR, created_time VARCHAR)")
    con.execute("INSERT INTO raw.meta_ads VALUES ('ad1', 'a1', 'ACTIVE', '2026-09-01'), ('ad2', 'a2', 'PAUSED', '2026-09-05')")
    con.execute("DROP TABLE IF EXISTS main.meta_creatives")
    con.execute("CREATE TABLE main.meta_creatives (ad_id VARCHAR, creative_id VARCHAR, ad_name VARCHAR, format VARCHAR, primary_text VARCHAR, "
                "headline VARCHAR, cta VARCHAR, destination_url VARCHAR, thumbnail_url VARCHAR, image_url VARCHAR, video_lengths_s VARCHAR)")
    con.execute("""INSERT INTO main.meta_creatives VALUES
        ('ad1', 'cr1', 'Ring video', 'video', 'Rings for every day', 'Shop rings', 'SHOP_NOW', 'https://shop.example/rings', 'https://img/1', NULL, '15'),
        ('ad2', 'cr2', 'Chain photo', 'single_image', 'Chains', 'Shop chains', 'SHOP_NOW', 'https://shop.example/chains', 'https://img/2', NULL, NULL)""")
    con.execute("CREATE TABLE raw.meta_audiences (audience_id VARCHAR, name VARCHAR, subtype VARCHAR, delivery_status VARCHAR, approx_size_lower BIGINT, "
                "adsets_including_lifetime_spend_inr DOUBLE, adsets_excluding_n BIGINT, time_created VARCHAR)")
    con.execute("""INSERT INTO raw.meta_audiences VALUES
        ('1001', 'Lookalike (IN, 1%) - Purchasers', 'LOOKALIKE', 'ACTIVE', 900000, 50000, 0, '2026-01-01'),
        ('1002', 'Site visitors - 30 days', 'WEBSITE', 'ACTIVE', 20000, 30000, 0, '2026-01-01'),
        ('1003', 'Purchasers - 180 days', 'WEBSITE', 'ACTIVE', 5000, 0, 4, '2026-01-01'),
        ('1004', 'Engaged (no buyers)', 'ENGAGEMENT', 'ACTIVE', 9000, 0, 0, '2026-01-01')""")
    days = [f"2026-09-{d:02d}" for d in range(1, 31)] + [f"2026-10-{d:02d}" for d in range(1, 31)]
    for day in days:
        for cid, aid, ad, s, p, v in (("c1", "a1", "ad1", 1000, 1, 4000), ("c2", "a2", "ad2", 1000, 1, 2000)):
            for level, eid in (("campaign", cid), ("adset", aid), ("ad", ad)):
                con.execute("INSERT INTO main.meta_daily_insights (date, level, entity_id, entity_name, spend, purchases, purchase_value, "
                            "attribution_setting) VALUES (?, ?, ?, ?, ?, ?, ?, '7d_click_1d_view')", [day, level, eid, eid, s, p, v])
    con.close()
    return root


def _draft(**over):
    d = {"id": "dtest0001",
         "campaign": {"objective": "OUTCOME_SALES", "budget_level": "CBO", "daily_budget": 5000, "stage": "TOF", "name": "Gold rings", "date": "29/11"},
         "adsets": [{"preset": "broad", "age_min": 25, "age_max": 54, "gender": "women", "placements": "manual",
                     "positions": ["facebook:feed", "instagram:reels"], "exclusions": ["1003"], "include": []}],
         "ads": [{"source": "existing", "creative_id": "cr1", "label": "Ring video"}],
         "setup": {"optimization_goal": "OFFSITE_CONVERSIONS"}}
    d.update(over)
    return d


D_UNIT = {"account_id": "123456", "naming": {"prefix": "XY", "stages": ["TOF"], "dated": True},
          "setup": {"optimization_goal": "OFFSITE_CONVERSIONS", "event": "PURCHASE", "pixel_id": "999", "countries": ["IN"], "page_id": "555",
                    "instagram_user_id": "777", "advantage_audience": 0, "attribution_spec": [{"event_type": "CLICK_THROUGH", "window_days": 7}]},
          "audiences": {"buyers": [{"id": "1003", "name": "Purchasers"}]}, "data": {"account": {"cpa": 1000}}}


# ------------------------------------------------------------------ the plan

def test_plan_is_campaign_then_adsets_then_creatives_then_ads_all_paused():
    draft = _draft(adsets=[_draft()["adsets"][0], {"preset": "lookalike", "include": ["1001"], "age_min": 18, "age_max": 65, "gender": "all",
                                                    "placements": "advantage", "exclusions": ["1003"]}],
                   ads=[{"source": "existing", "creative_id": "cr1", "label": "Ring video"},
                        {"source": "new", "upload": "x.png", "name": "New ring", "primary_text": "Rings", "headline": "Shop", "cta": "SHOP_NOW",
                         "link_url": "https://shop.example"}])
    p = launch.build_plan(draft, D_UNIT, "LA-test")
    tools = [c["tool"] for c in p["mcp"]]
    assert tools == ["ads_create_campaign", "ads_create_ad_set", "ads_create_ad_set", "ads_create_creative"] + ["ads_create_ad"] * 4
    assert all(c["status_after"] == "PAUSED" for c in p["mcp"]) and p["status_after"] == "PAUSED"
    assert "ads_activate_entity" not in tools and "ACTIVE" not in json.dumps(p["mcp"]).replace("INACTIVE", "")
    camp = p["mcp"][0]["args"]
    assert camp["campaign_name"] == "XY - TOF - Gold rings - 29/11" and camp["campaign_daily_budget"] == 500000   # minor units
    s1 = p["mcp"][1]["args"]
    assert s1["campaign_id"] == "{{campaign_id}}" and "daily_budget" not in s1           # CBO: no ad set budget
    t1 = json.loads(s1["targeting"])
    assert t1["genders"] == [2] and (t1["age_min"], t1["age_max"]) == (25, 54)
    assert t1["publisher_platforms"] == ["facebook", "instagram"] and t1["instagram_positions"] == ["reels"]
    assert t1["excluded_custom_audiences"] == [{"id": "1003"}] and t1["targeting_automation"] == {"advantage_audience": 0}
    assert json.loads(s1["promoted_object"]) == {"pixel_id": "999", "custom_event_type": "PURCHASE"}
    t2 = json.loads(p["mcp"][2]["args"]["targeting"])
    assert t2["custom_audiences"] == [{"id": "1001"}] and "publisher_platforms" not in t2            # Advantage+ placements
    cr = p["mcp"][3]["args"]
    assert cr["image_hash"] == "{{upload:x.png}}" and cr["page_id"] == "555" and cr["primary_texts"] == ["Rings"]
    assert "utm_source=meta" in cr["url_tags"] and "OPT_OUT" in cr["degrees_of_freedom_spec"]
    ads = [c["args"] for c in p["mcp"][4:]]
    assert [a["ad_set_id"] for a in ads] == ["{{ad_set_id:1}}", "{{ad_set_id:1}}", "{{ad_set_id:2}}", "{{ad_set_id:2}}"]
    assert json.loads(ads[0]["creative"]) == {"creative_id": "cr1"} and json.loads(ads[1]["creative"]) == {"creative_id": "{{creative_id:1}}"}
    assert p["pending"][0]["upload"] == "x.png"


def test_abo_puts_budget_on_each_adset_and_retargeting_is_custom_audience_only():
    draft = _draft(campaign={**_draft()["campaign"], "budget_level": "ABO"},
                   adsets=[{"preset": "retargeting", "include": ["1002"], "age_min": 18, "age_max": 65, "gender": "all",
                            "placements": "advantage", "exclusions": ["1003"], "daily_budget": 1500}])
    p = launch.build_plan(draft, D_UNIT, "LA-abo")
    assert "campaign_daily_budget" not in p["mcp"][0]["args"]
    s = p["mcp"][1]["args"]
    assert s["daily_budget"] == 150000 and s["advantage_audience_off_reason"] == "CUSTOM_AUDIENCE_ONLY"


def test_assert_paused_refuses_activation():
    good = launch.build_plan(_draft(), D_UNIT, "LA-x")
    bad = json.loads(json.dumps(good))
    bad["mcp"].append({"ref": "go", "tool": "ads_activate_entity", "args": {}, "status_after": "PAUSED"})
    with pytest.raises(ValueError, match="not a create call"):
        launch.assert_paused(bad)
    bad = json.loads(json.dumps(good))
    bad["mcp"][0]["args"]["status"] = "ACTIVE"
    with pytest.raises(ValueError, match="active"):
        launch.assert_paused(bad)


# ------------------------------------------------------------------ checks

def test_checks_budget_missing_creative_and_text_too_long():
    ok = launch.check(_draft(), D_UNIT)
    assert ok["ok"] and not ok["errors"]
    c = launch.check(_draft(campaign={**_draft()["campaign"], "daily_budget": 50}), D_UNIT)
    assert any("Daily budget must be at least" in e["text"] for e in c["errors"])
    c = launch.check(_draft(ads=[{"source": "existing", "creative_id": ""}]), D_UNIT)
    assert any("pick a creative" in e["text"] for e in c["errors"])
    c = launch.check(_draft(ads=[]), D_UNIT)
    assert any("at least one ad" in e["text"] for e in c["errors"])
    new = {"source": "new", "upload": "x.png", "link_url": "https://shop.example", "cta": "SHOP_NOW", "primary_text": "x" * 2300, "headline": "h" * 300}
    c = launch.check(_draft(ads=[new]), D_UNIT)
    texts = " ".join(e["text"] for e in c["errors"])
    assert "primary text is 2300 characters; Meta allows 2200" in texts and "headline is 300 characters; Meta allows 255" in texts
    c = launch.check(_draft(ads=[{**new, "primary_text": "x" * 200, "headline": "ok"}]), D_UNIT)
    assert c["ok"] and any("people see about 125" in w["text"] for w in c["warnings"])
    c = launch.check(_draft(ads=[{**new, "upload": None, "primary_text": "hi", "headline": "ok"}]), D_UNIT)
    assert any("add an image or video" in e["text"] for e in c["errors"])


def test_checks_warn_on_learning_phase_overlap_and_missing_exclusions():
    two = [{"preset": "broad", "age_min": 18, "age_max": 65, "gender": "all", "placements": "advantage", "exclusions": []},
           {"preset": "broad", "age_min": 18, "age_max": 65, "gender": "all", "placements": "advantage", "exclusions": ["1003"]}]
    c = launch.check(_draft(adsets=two), D_UNIT)
    w = " ".join(x["text"] for x in c["warnings"])
    assert "does not leave out past buyers" in w
    assert "reach the same people" in w
    assert "learning phase wants about 50" in w            # ₹5,000 a day over 2 ad sets at ₹1,000 CPA = 17 a week each


# ------------------------------------------------------------------ data, drafts, uploads, create

def test_defaults_come_from_the_data(tmp_path):
    root = _brand(tmp_path)
    d = launch.defaults(root)
    assert d["mode"] == "read" and d["dry_run"] is True and d["account_id"] == "123456"
    assert d["naming"]["prefix"] == "XY" and d["naming"]["stages"][0] == "TOF"
    assert d["campaign"]["budget_level"] == "CBO"
    assert d["adset"]["preset"] == "broad"                                    # broad 4.0× beat lookalike 2.0×
    assert d["why"]["audience"].startswith("From your data: broad 4.0×")
    assert d["adset"]["exclusions"] == ["1003"]                               # the buyers' audience, not "no buyers"
    assert d["setup"]["pixel_id"] == "999" and d["setup"]["page_id"] == "555"
    assert d["data"]["account"]["cpa"] == 1000
    cr = launch.creatives(root, {"sort": "roas"})
    assert [x["creative_id"] for x in cr["creatives"]][:2] == ["cr1", "cr2"] and cr["creatives"][0]["roas"] == 4.0
    assert launch.creatives(root, {"format": "single_image"})["total"] == 1


def test_draft_autosave_and_upload_stay_local(tmp_path):
    root = _brand(tmp_path)
    r = launch.save_draft(root, {"draft": _draft(id=None)})
    assert (root / "outputs" / "launch" / "drafts" / f"{r['id']}.json").exists() and r["ok"]
    assert launch.drafts(root)["drafts"][0]["id"] == r["id"]
    png = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
    u = launch.save_upload(root, {"name": "My ring.png", "type": "image/png", "data": "data:image/png;base64," + png})
    assert (root / "outputs" / "launch" / "uploads" / u["upload"]).exists() and u["kind"] == "image"
    assert launch.read_upload(root, {"name": u["upload"]})[1] == "image/png"
    with pytest.raises(ValueError):
        launch.save_upload(root, {"name": "x.exe", "type": "application/x-msdownload", "data": png})
    with pytest.raises(ValueError):
        launch.read_upload(root, {"name": "../warehouse.duckdb"})


def test_create_in_read_mode_writes_the_plan_and_sends_nothing(tmp_path):
    root = _brand(tmp_path, "read")
    r = launch.create(root, {"draft": _draft()}, by="owner")
    assert r["status"] == "dry_run" and r["ticket_id"].startswith("LA-") and "Nothing was sent" in r["result"]
    plan = json.loads((root / "outputs" / "act" / "dry_run" / f"{r['ticket_id']}.json").read_text(encoding="utf-8"))
    assert plan["status_after"] == "PAUSED" and [c["tool"] for c in plan["mcp"]][0] == "ads_create_campaign"
    assert not (root / "outputs" / "act" / "mcp_queue.json").exists()
    con = connect(root / "warehouse.duckdb", read_only=True)
    try:
        ev = con.execute("SELECT event_type, actor FROM decision_ledger WHERE ticket_id = ? ORDER BY seq", [r["ticket_id"]]).fetchall()
    finally:
        con.close()
    assert ev == [("approved", "owner"), ("note", "launch")]
    with pytest.raises(ValueError, match="Fix these first"):
        launch.create(root, {"draft": _draft(ads=[])})
    with pytest.raises(ValueError, match="read mode"):
        launch.run_queued(root, r["ticket_id"], runner=object())


class FakeRunner:
    def __init__(self):
        self.calls = []

    def run_call(self, tool, args, cwd=None):
        self.calls.append((tool, args))
        return {"ok": True, "response": {"id": str(9000 + len(self.calls))}}


def test_create_in_draft_mode_queues_and_a_runner_fills_the_ids(tmp_path):
    root = _brand(tmp_path, "draft")
    draft = _draft(ads=[{"source": "existing", "creative_id": "cr1", "label": "Ring video"},
                        {"source": "new", "upload": "x.png", "name": "New", "primary_text": "Rings", "cta": "SHOP_NOW", "link_url": "https://shop.example"}])
    r = launch.create(root, {"draft": draft})
    assert r["status"] == "waiting_for_agent"
    q = json.loads((root / "outputs" / "act" / "mcp_queue.json").read_text(encoding="utf-8"))
    assert q[0]["ticket_id"] == r["ticket_id"] and len(q[0]["calls"]) == 5
    with pytest.raises(ValueError, match="needs an earlier id or an upload"):   # the new image has not been uploaded yet
        launch.run_queued(root, r["ticket_id"], FakeRunner())
    fake = FakeRunner()
    out = launch.run_queued(root, r["ticket_id"], fake, uploads={"x.png": "hash123"})
    assert out["done"] and out["campaign_id"] == "9001"
    assert [t for t, _ in fake.calls] == ["ads_create_campaign", "ads_create_ad_set", "ads_create_creative", "ads_create_ad", "ads_create_ad"]
    assert fake.calls[1][1]["campaign_id"] == "9001" and fake.calls[2][1]["image_hash"] == "hash123"
    assert fake.calls[4][1]["ad_set_id"] == "9002" and json.loads(fake.calls[4][1]["creative"]) == {"creative_id": "9003"}
    assert json.loads((root / "outputs" / "act" / "mcp_queue.json").read_text(encoding="utf-8")) == []


def test_routes_are_registered_with_their_roles():
    from core.console import desk_routes
    desk_routes.load()
    for p in ("desk/launch/defaults", "desk/launch/creatives", "desk/launch/drafts", "desk/launch/upload", "desk/launch/thumb"):
        assert p in desk_routes.GET
    assert desk_routes.POST["desk/launch/create"]["role"] == "owner" and desk_routes.POST["desk/launch/create"]["write"]
    assert desk_routes.POST["desk/launch/draft"]["role"] == "editor"


def test_test_brand_dry_run_writes_the_plan_and_sends_nothing():
    if not (TEST_BRAND / "warehouse.duckdb").exists():
        return
    from core.console import controls
    cfg = controls.config(TEST_BRAND)
    assert cfg["mode"] == "read" and cfg["dry_run"] is True, "the test brand must be in read mode before any create"
    q = TEST_BRAND / "outputs" / "act" / "mcp_queue.json"
    before = q.read_text(encoding="utf-8") if q.exists() else None
    d = launch.defaults(TEST_BRAND)
    pick = launch.creatives(TEST_BRAND, {"limit": 1})["creatives"][0]
    draft = {"campaign": {**d["campaign"], "name": "Test launch", "date": "29/11"}, "adsets": [d["adset"]],
             "ads": [{"source": "existing", "creative_id": pick["creative_id"], "label": pick["name"]}], "setup": {}}
    r = launch.create(TEST_BRAND, {"draft": draft}, by="test")
    assert r["status"] == "dry_run"
    plan = json.loads((TEST_BRAND / "outputs" / "act" / "dry_run" / f"{r['ticket_id']}.json").read_text(encoding="utf-8"))
    launch.assert_paused(plan)
    assert (q.read_text(encoding="utf-8") if q.exists() else None) == before       # nothing queued for Meta
