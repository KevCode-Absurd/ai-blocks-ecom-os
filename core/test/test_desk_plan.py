"""Plan next (core/console/plan_next.py): the board built from the account's history (who, where, what, how; sale and
other days; items with confidence and "from N campaigns"), gaps, fatigue, the creative and client briefs, the AI
version's fallback and number check, and the routes. Runs on the small synthetic brand of test_desk_insights.py; one
smoke test reads the safe test brand (dry run) when this computer has it, and writes nothing there."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from core.console import desk_routes, goal_prefs, insights, plan_next
from core.memory.warehouse import connect
from core.test.test_desk_insights import DAYS, _brand

ITEM_KEYS = {"label", "key", "value", "share", "spend", "n", "camps", "conf", "dir", "eff"}


@pytest.fixture(autouse=True)
def fresh_cache():
    insights.clear_cache()
    goal_prefs._defaults_cache.clear()
    yield
    insights.clear_cache()


def _with_elements(root: Path) -> Path:
    con = connect(root / "warehouse.duckdb")
    try:
        con.execute("CREATE TABLE IF NOT EXISTS main.ad_elements (ad_id VARCHAR, el_angle VARCHAR, el_hook_type VARCHAR, el_talent VARCHAR, "
                    "el_v2_shot_type VARCHAR, el_offer_type VARCHAR, el_production VARCHAR)")
        con.execute("INSERT INTO main.ad_elements VALUES ('301', 'trust_proof', 'text_question', 'none', 'product_only_packshot', 'none', 'studio_video'), "
                    "('302', 'everyday_wear', 'model_wearing', 'model', 'model_shot', 'none', 'studio_photo')")
        con.execute("INSERT INTO main.sales_calendar (event_name, start_date, end_date, event_type, discount_pct, is_sale, status, source) "
                    "VALUES ('Summer Sale 2025', DATE '2025-07-10', DATE '2025-07-15', 'sale', 20, true, 'confirmed', 'test')")
    finally:
        con.close()
    return root


def test_board_shape_blocks_and_items(tmp_path):
    root = _with_elements(_brand(tmp_path))
    b = plan_next.board(root)
    assert set(b) >= {"as_of", "window", "metric", "effect_unit", "goal", "confidence_rule", "periods", "numbers", "blocks"}
    assert b["as_of"] == DAYS[-1] and b["window"] == {"from": DAYS[0], "to": DAYS[-1], "days": 60} and b["confidence_rule"] == insights.CONFIDENCE_RULE
    assert [x["id"] for x in b["blocks"]] == ["who", "where", "what", "how"]
    assert set(b["periods"]) == {"all", "sale", "non_sale"} and b["periods"]["sale"]["days"] == 10
    for blk in b["blocks"]:
        assert set(blk) >= {"id", "title", "takeaway", "next", "charts"} and len(blk["next"]) <= 4
        for ch in blk["charts"]:
            assert set(ch) >= {"id", "title", "kind", "metric", "periods"} and "all" in ch["periods"]
            for p in ch["periods"].values():
                for it in p["items"]:
                    assert ITEM_KEYS <= set(it)
                    assert it["conf"] in (None, "strong", "likely", "early")
    where = next(x for x in b["blocks"] if x["id"] == "where")
    pl = where["charts"][0]
    labels = [i["label"] for i in pl["periods"]["all"]["items"]]
    assert labels == ["Instagram reels", "Audience Network classic"]          # ranked by the goal metric, best first
    ig = pl["periods"]["all"]["items"][0]
    assert ig["camps"] == 1 and ig["spend"] == 1500 * 60 and ig["dir"] == "good"
    assert set(pl["periods"]) == {"all", "sale", "non_sale"}
    assert where["exclude"] and where["exclude"][0]["key"] == "audience_network:an_classic"
    assert any("Exclude" in n for n in where["next"])
    who = next(x for x in b["blocks"] if x["id"] == "who")
    assert {c["id"] for c in who["charts"]} >= {"audiences", "funnel"}
    json.dumps(b)                                                               # plain JSON, nothing exotic


def test_board_numbers_match_the_analysis(tmp_path):
    root = _brand(tmp_path)
    b = plan_next.board(root)
    a = insights.analyse(root, "account", b["window"]["from"], b["window"]["to"])
    pa = next(s for s in a["sections"] if s["id"] == "placements")
    want = {i["label"]: i["value"] for i in pa["chart"]["items"]}
    got = {i["label"]: i["value"] for i in next(x for x in b["blocks"] if x["id"] == "where")["charts"][0]["periods"]["all"]["items"]}
    assert got == want
    assert b["baseline"] == a["totals"]["poas"] if b["metric"] == "poas" else True


def test_what_gaps_and_model_or_product(tmp_path):
    root = _with_elements(_brand(tmp_path))
    what = next(x for x in plan_next.board(root)["blocks"] if x["id"] == "what")
    gaps = {g["label"]: g for g in what["gaps"]}
    assert any(g["never"] and g["field"] == "angle" for g in what["gaps"])     # e.g. gift, self reward: never tried
    assert "Angle: trust proof" not in gaps and "Format: carousel" in gaps and gaps["Format: carousel"]["never"]
    assert what["gaps"][0]["never"]
    ids = {c["id"] for c in what["charts"]}
    assert {"formats", "angle", "hook_type", "model_product"} <= ids
    mp = next(c for c in what["charts"] if c["id"] == "model_product")["periods"]["all"]["items"]
    assert {i["label"] for i in mp} == {"Product only", "Model or person"}


def test_fatigue_life_and_creatives_a_month():
    days = [str(date(2026, 1, 1) + timedelta(days=i)) for i in range(120)]
    rows = []
    for ad in range(8):                        # 8 ads launched 1 Jan; strong for 3 weeks, then ROAS falls to a third
        for i, d in enumerate(days[:60]):
            v = 6000.0 if i < 21 else 2000.0
            rows.append({"ad_id": f"a{ad}", "date": d, "spend": 1000.0, "impressions": 10000.0, "link_clicks": 100.0 if i < 21 else 60.0,
                         "purchases": 1.0, "purchase_value": v})
    ads = pd.DataFrame(rows)

    class C:
        long_frm, to, acct_cpa = "2025-12-01", days[-1], 1000.0
    fz = plan_next._fatigue(ads, C)
    assert fz["winners"] == 8 and fz["tested"] == 8 and fz["hit_rate"] == 1.0
    assert fz["life_days"] == 21                                                # weeks 2-3 rolling falls under 70% at week 3
    assert fz["curve"][0]["week"] == 0 and fz["curve"][4]["roas"] < 0.5
    assert fz["per_month"] is None or fz["per_month"] >= 1


def test_creative_brief(tmp_path):
    root = _with_elements(_brand(tmp_path))
    r = plan_next.brief(root, "creative")
    assert set(r) >= {"kind", "title", "markdown", "facts", "filename", "ai"} and r["ai"] is False
    md = r["markdown"]
    assert md.startswith("# Creative brief: the next ") and "| # | Format | Angle | Hook (first 3 s)" in md
    assert "## Sizes per placement" in md and "9:16" in md and "1080 x 1350" in md
    f = r["facts"]
    assert f["batch"]["n"] == sum(f["batch"]["counts"].values()) + f["batch"]["test_slot"] == len(f["batch"]["rows"])
    assert r["filename"] == f"creative-brief-{DAYS[-1]}.md"
    assert "clients/" not in md and "brand-01" not in md   # no brand folder leaks into a brief


def test_client_brief_and_next_sale(tmp_path):
    root = _with_elements(_brand(tmp_path))
    p = root / "outputs" / "desk"
    p.mkdir(parents=True)
    (p / "lever_log.jsonl").write_text(json.dumps({"at": "2099-01-01T10:00:00", "kind": "budget", "level": "campaign", "target_id": "101",
                                                   "target_name": "Rings - broad", "current": 5000, "proposed": 6000, "status": "dry_run",
                                                   "decision": "apply", "check_after": "2099-01-08"}) + "\n", encoding="utf-8")
    md = plan_next.brief(root, "client")["markdown"]
    for head in ("## What we see", "## What we'll do", "## What we need from you"):
        assert head in md
    assert "Set the budget of Rings - broad to ₹6k a day (dry run" in md
    assert "Summer Sale" in md and "going by last year's date" in md
    s = plan_next._next_sale(root, DAYS[-1])
    assert s["name"] == "Summer Sale" and s["start"] == "2026-07-10" and s["guessed"]


def test_ai_brief_falls_back_and_checks_numbers(tmp_path, monkeypatch):
    root = _with_elements(_brand(tmp_path))
    from core.console import explain
    monkeypatch.setattr(explain, "_call", lambda *a, **k: {"ok": False, "error": "no claude"})
    r = plan_next.ai_brief(root, "client")
    assert r["ai"] is False and "no claude" in r["note"] and r["markdown"].startswith("# Client brief")
    spend = plan_next.board(root)["numbers"]["purchases"]
    text = (f"SEE: The account made {spend} purchases. It made 98765 purchases last week. DO: We will move budget. "
            "NEED: Please send new photos.")
    monkeypatch.setattr(explain, "_call", lambda *a, **k: {"ok": True, "text": text})
    monkeypatch.setattr("core.trace.budget_gate", lambda *a, **k: None)
    r = plan_next.ai_brief(root, "client", fresh=True)
    assert r["ai"] is True and f"The account made {spend} purchases." in r["markdown"]
    assert "98765" not in r["markdown"]                                         # a made-up number is dropped
    assert "## What we need from you\n\nPlease send new photos." in r["markdown"] and "- " in r["markdown"].split("from you")[1]
    again = plan_next.ai_brief(root, "client")
    assert again["cached"] is True and again["markdown"] == r["markdown"]


def test_routes(tmp_path):
    root = _brand(tmp_path)
    desk_routes.load()
    assert "desk/plan" in desk_routes.GET and "desk/plan/brief" in desk_routes.GET
    assert desk_routes.post_role("desk/plan/brief") == "editor"
    b = desk_routes.handle_get(root, "desk/plan", {}, {"by": "owner", "nomoney": False})
    assert b["blocks"]
    r = desk_routes.handle_get(root, "desk/plan/brief", {"kind": "client"}, {"by": "owner", "nomoney": True})
    assert r["kind"] == "client"
    with pytest.raises(ValueError):
        plan_next.brief(root, "poem")
    r = desk_routes.handle_post(root, "desk/plan/brief", {"kind": "creative"}, {"by": "owner"})
    assert r["kind"] == "creative" and r["ai"] is False


TEST_BRAND = Path("C:/aib/brand-test")


def test_smoke_on_the_test_brand():
    if not (TEST_BRAND / "warehouse.duckdb").exists():
        return
    import duckdb
    try:
        b = plan_next.board(TEST_BRAND)
    except duckdb.IOException:
        return
    assert b["window"]["days"] == 365 and len(b["blocks"]) == 4 and b["ms"] < 5000
    assert len(json.dumps(b, ensure_ascii=False)) < 120_000
    md = plan_next.brief(TEST_BRAND, "creative")["markdown"]
    assert "## The batch" in md
