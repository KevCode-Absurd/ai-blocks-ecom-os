"""The Account history report (core/engine/account_history.py): inference rules, totals that add up, empty and
partial data, Google missing, the build, the console routes and the setup step. Synthetic data only."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from core.engine import account_history as ah

MONTHS = ("2026-01", "2026-02", "2026-03")
# ad id -> (adset id, campaign id, name, spend per month, purchases per month, sales per month)
ADS = {
    "1001": ("201", "301", "Mugs | Static | 01", 400.0, 10, 1200.0),
    "1002": ("201", "301", "Mugs | UGC video | 02", 600.0, 20, 2400.0),
    "1003": ("201", "301", "Plates | Static | 03", 300.0, 2, 250.0),     # under break-even: loses money
    "1004": ("202", "302", "DPA | Catalog | 04", 200.0, 12, 1500.0),
    "1005": ("203", "303", "Bowls | Static | 05", 120.0, 0, 0.0),        # spent, sold nothing
}
ADSETS = {"201": ("301", "Broad | All"), "202": ("302", "Cart 7d"), "203": ("303", "Engagers 30d")}
CAMPS = {"301": "Prospecting | Sales", "302": "Retargeting | Sales", "303": "Warm-up | Reach"}


def _row(month, level, eid, name, cid, asid, adid, spend, purch, val):
    return {"month": month, "level": level, "entity_id": eid, "entity_name": name, "campaign_id": cid, "adset_id": asid,
            "ad_id": adid, "attribution_setting": "7d_click_1d_view", "spend": spend, "impressions": spend * 100,
            "link_clicks": spend * 2, "purchases": float(purch), "purchase_value": val}


def meta_rows(months=MONTHS, levels=("campaign", "adset", "ad")) -> pd.DataFrame:
    rows = []
    for mo in months:
        for adid, (asid, cid, name, sp, pu, val) in ADS.items():
            if "ad" in levels:
                rows.append(_row(mo, "ad", adid, name, cid, asid, adid, sp, pu, val))
        for asid, (cid, name) in ADSETS.items():
            ads = [a for a in ADS.values() if a[0] == asid]
            if "adset" in levels:
                rows.append(_row(mo, "adset", asid, name, cid, asid, None, sum(a[3] for a in ads), sum(a[4] for a in ads),
                                 sum(a[5] for a in ads)))
        for cid, name in CAMPS.items():
            ads = [a for a in ADS.values() if a[1] == cid]
            if "campaign" in levels:
                rows.append(_row(mo, "campaign", cid, name, cid, None, None, sum(a[3] for a in ads), sum(a[4] for a in ads),
                                 sum(a[5] for a in ads)))
    return pd.DataFrame(rows)


def frames(*, costs=True, creatives=True, audiences=True, levels=("campaign", "adset", "ad")) -> dict:
    f = {"meta_m": meta_rows(levels=levels),
         "campaigns": pd.DataFrame([{"campaign_id": "301", "campaign_name": CAMPS["301"], "objective": "OUTCOME_SALES"},
                                    {"campaign_id": "302", "campaign_name": CAMPS["302"], "objective": "OUTCOME_SALES"},
                                    {"campaign_id": "303", "campaign_name": CAMPS["303"], "objective": "OUTCOME_ENGAGEMENT"}]),
         "adsets": pd.DataFrame([{"adset_id": k, "campaign_id": v[0], "adset_name": v[1]} for k, v in ADSETS.items()]),
         "audiences": pd.DataFrame(), "creatives": pd.DataFrame(), "store_m": pd.DataFrame(), "lines": pd.DataFrame(),
         "margin_mode": None, "data_to": "2026-03-31"}
    if audiences:
        f["audiences"] = pd.DataFrame([
            {"adset_id": "201", "audience_type": "broad", "funnel_stage": "TOF", "advantage_audience": "on"},
            {"adset_id": "202", "audience_type": "retargeting", "funnel_stage": "BOF"},
            {"adset_id": "203", "audience_type": "retargeting", "funnel_stage": "MOF"}])
    if creatives:
        f["creatives"] = pd.DataFrame([
            {"ad_id": "1001", "format": "single_image", "primary_text": "Get 20% off this week only", "headline": "Sale"},
            {"ad_id": "1002", "format": "video", "primary_text": "Loved by 10,000 customers. Read the reviews.", "headline": ""},
            {"ad_id": "1003", "format": "single_image", "primary_text": "", "headline": ""},
            {"ad_id": "1004", "format": "catalog_dpa", "primary_text": "Still thinking about it?", "headline": ""},
            {"ad_id": "1005", "format": "carousel", "primary_text": "Meet our bowls", "headline": ""}])
    if costs:   # the store's gross profit is half of its sales every month: break-even ROAS 2.0
        f["store_m"] = pd.DataFrame([{"month": m, "orders": 500, "revenue": 20000.0, "gross_profit": 10000.0} for m in MONTHS])
        f["margin_mode"] = "POAS_EXACT"
    return f


def has_em_dash(text: str) -> bool:
    return "—" in text


# ------------------------------------------------------------------ inference rules

@pytest.mark.parametrize("adset, campaign, audience, want", [
    ({"adset_name": "Anything"}, {}, {"funnel_stage": "BOF", "audience_type": "retargeting"}, ("Bottom", "targeting")),
    ({"adset_name": "Anything"}, {}, {"funnel_stage": "retention", "audience_type": "past_buyers"}, ("Bottom", "targeting")),
    ({"adset_name": "Anything"}, {}, {"funnel_stage": "MOF", "audience_type": "retargeting"}, ("Middle", "targeting")),
    ({"adset_name": "Retargeting 7d"}, {}, {"funnel_stage": "TOF"}, ("Bottom", "name")),
    ({"adset_name": "Cart abandoners"}, {}, None, ("Bottom", "name")),
    ({"adset_name": "MOF engagers"}, {}, None, ("Middle", "name")),
    ({"adset_name": "Set 1"}, {}, {"funnel_stage": "TOF", "audience_type": "broad"}, ("Top", "targeting")),
    ({"adset_name": "Prospecting LAL 1%"}, {}, None, ("Top", "name")),
    ({"adset_name": "Set 1"}, {"objective": "OUTCOME_ENGAGEMENT"}, None, ("Middle", "objective")),
    ({"adset_name": "Set 1"}, {"objective": "OUTCOME_AWARENESS"}, None, ("Top", "objective")),
    ({"adset_name": "Set 1"}, {"smart_promotion_type": "AUTOMATED_SHOPPING_ADS"}, None, ("Top", "Advantage+ shopping")),
    ({"adset_name": "Set 1"}, {"objective": "OUTCOME_SALES"}, None, ("Unknown", "no targeting")),
    (None, None, None, ("Unknown", "no targeting")),
])
def test_stage_inference_says_how_it_was_told(adset, campaign, audience, want):
    stage, basis = ah.infer_stage(adset, campaign, audience)
    assert stage == want[0]
    assert basis.startswith(want[1])


def test_warm_audience_beats_a_cold_campaign_name():
    assert ah.infer_stage({"adset_name": "Prospecting"}, {"campaign_name": "Prospecting"},
                          {"funnel_stage": "BOF", "audience_type": "retargeting"})[0] == "Bottom"


@pytest.mark.parametrize("fmt, name, otype, want", [
    ("single_image", "", "", ("Image", "creative")),
    ("video", "", "", ("Video", "creative")),
    ("carousel", "", "", ("Carousel", "creative")),
    ("catalog_dpa", "", "", ("Catalog (DPA)", "creative")),
    ("collection", "", "", ("Catalog (DPA)", "creative")),
    ("dynamic_creative", "", "", ("Flexible or dynamic", "creative")),
    (None, "", "VIDEO", ("Video", None)),
    (None, "Summer | UGC reel | 4", "", ("Video", "ad name")),
    (None, "DPA | all products", "", ("Catalog (DPA)", "ad name")),
    (None, "Static 1080", "", ("Image", "ad name")),
    (None, "Ad 7", "", ("Unknown", "no creative data")),
])
def test_format_grouping(fmt, name, otype, want):
    group, basis = ah.format_group(fmt, name, otype)
    assert group == want[0]
    if want[1]:
        assert basis == want[1]


@pytest.mark.parametrize("aud, camp, want", [
    ({"audience_type": "broad"}, {}, "Broad"),
    ({"audience_type": "broad", "advantage_audience": "on"}, {}, "Advantage+ audience"),
    ({"audience_type": "lookalike_1pct"}, {}, "Lookalike"),
    ({"audience_type": "interest"}, {}, "Interest"),
    ({"audience_type": "retargeting"}, {}, "Custom (site and social)"),
    ({"audience_type": "past_buyers"}, {}, "Past buyers"),
    ({"audience_type": "broad"}, {"smart_promotion_type": "AUTOMATED_SHOPPING_ADS"}, "Advantage+ shopping"),
    (None, {}, "Not known"),
])
def test_audience_groups(aud, camp, want):
    assert ah.audience_group(aud, camp) == want


def test_copy_angles():
    assert ah.copy_angle("Get 20% off this week", "") == "Offer or discount"
    assert ah.copy_angle("", "") == "No copy saved"
    assert ah.copy_angle(None, None) == "No copy saved"


# ------------------------------------------------------------------ totals reconcile with the source

def _close(a, b, tol=0.02):
    return abs(float(a) - float(b)) <= tol


def test_totals_reconcile_with_source_spend():
    f = frames()
    rep = ah.analyse(f, today="2026-04-01")
    m = f["meta_m"]
    src = float(m[m.level == "campaign"].spend.sum())
    assert rep["has_meta"] and rep["spend_level"] == "campaign"
    assert _close(rep["totals"]["spend"], src)
    assert _close(sum(x["spend"] for x in rep["months"]), src)
    assert _close(sum(x["spend"] for x in rep["stages"]["rows"]), src)          # every ad set has a stage
    ad_src = float(m[m.level == "ad"].spend.sum())
    assert _close(sum(x["spend"] for x in rep["formats"]), ad_src)
    assert _close(sum(x["spend"] for x in rep["audiences"]), ad_src)
    assert _close(sum(x["spend"] for x in rep["angles"]), ad_src)
    assert _close(sum(b["spend"] for b in rep["roas_bands"]), ad_src)
    assert _close(rep["totals"]["revenue"], float(m[m.level == "campaign"].purchase_value.sum()))
    assert rep["totals"]["months"] == 3 and rep["totals"]["ads"] == 5 and rep["totals"]["campaigns"] == 3


def test_stages_formats_and_profit_come_out_right():
    rep = ah.analyse(frames(), today="2026-04-01")
    by_stage = {r["stage"]: r for r in rep["stages"]["rows"]}
    assert set(by_stage) == {"Top", "Middle", "Bottom"}
    assert _close(by_stage["Bottom"]["spend"], 600.0) and _close(by_stage["Middle"]["spend"], 360.0)
    assert rep["stages"]["basis"] == {"targeting": 1.0}
    fm = {r["format"]: r for r in rep["formats"]}
    assert set(fm) == {"Image", "Video", "Catalog (DPA)", "Carousel"}
    assert fm["Image"]["ads"] == 2
    assert rep["costs"]["known"] and _close(rep["costs"]["breakeven_roas"], 2.0)
    # profit = sales x 0.5 - spend, summed
    m = frames()["meta_m"]
    c = m[m.level == "campaign"]
    assert _close(rep["totals"]["profit"], float((c.purchase_value * 0.5 - c.spend).sum()), tol=0.1)
    names = [a["name"] for a in rep["losing_ads"]["worst"]]
    assert names[0] in {"Plates | Static | 03", "Bowls | Static | 05"} and len(names) == 2
    assert rep["no_sale_ads"]["ads"] == 1


def test_findings_are_ranked_and_tied_to_numbers():
    rep = ah.analyse(frames(), today="2026-04-01")
    fs = rep["findings"]
    assert fs, "a losing ad and a no-sale ad should both be found"
    assert fs[0]["id"] == "losing_ads"
    for x in fs:
        assert any(ch.isdigit() for ch in x["text"]) or x.get("numbers"), x
    titles = [p["title"] for p in rep["day_one"]]
    assert titles[:2] == ["What has been spent", "Did it make money"] and titles[-1] == "Biggest thing to fix"
    assert "What sells" not in titles          # no orders are tracked to ads in these frames


def test_products_and_the_ads_that_sold_them():
    f = frames()
    rows = []
    for i in range(30):   # 30 tracked lines for the video ad, 5 for the catalog ad, 10 not from Meta
        rows.append({"order_id": f"o{i}", "product_name": "Big Mug", "price": 40.0, "quantity": 1, "gross_profit": 24.0,
                     "utm_source": "facebook", "utm_medium": "paid", "utm_content": "1002"})
    for i in range(5):
        rows.append({"order_id": f"p{i}", "product_name": "Plate Set", "price": 60.0, "quantity": 1, "gross_profit": 12.0,
                     "utm_source": "ig", "utm_medium": "cpc", "utm_content": "DPA | Catalog | 04"})
    for i in range(10):
        rows.append({"order_id": f"q{i}", "product_name": "Plate Set", "price": 60.0, "quantity": 1, "gross_profit": 12.0,
                     "utm_source": "google", "utm_medium": "cpc", "utm_content": ""})
    f["lines"] = pd.DataFrame(rows)
    rep = ah.analyse(f, today="2026-04-01")
    meta = rep["products"]["meta"]
    assert meta[0]["product"] == "Big Mug" and meta[0]["top_ads"][0]["name"] == "Mugs | UGC video | 02"
    assert {p["product"] for p in rep["products"]["store"]} == {"Big Mug", "Plate Set"}
    assert rep["tracking"]["tracked_lines"] == 35 and rep["tracking"]["ads_with_orders"] == 2
    video = next(a for a in rep["top_ads"] + rep["bottom_ads"] if a["ad_id"] == "1002")
    assert video["gp_basis"].startswith("its own sales mix")      # 30 tracked lines: its own margin, 60%
    assert "What sells" in [p["title"] for p in rep["day_one"]]


# ------------------------------------------------------------------ empty and partial data

def test_empty_data_says_why_and_still_renders():
    rep = ah.analyse({}, today="2026-04-01")
    assert rep["has_meta"] is False and "No Meta ad history" in rep["why_empty"]
    assert rep["day_one"] == [] and rep["findings"] == []
    html = ah.render_html(rep)
    assert "<html" in html and not has_em_dash(html)


def test_no_costs_ranks_by_roas_and_never_shows_profit_as_zero():
    rep = ah.analyse(frames(costs=False), today="2026-04-01")
    assert rep["costs"]["known"] is False and rep["rank_by"] == "roas"
    assert rep["totals"]["profit"] is None
    assert rep["losing_ads"] is None and rep["roas_bands"] == []
    assert rep["findings"][0]["kind"] == "data"      # "add product costs" comes first
    html = ah.render_html(rep)
    assert "Profit view" not in html and not has_em_dash(html)


def test_ad_level_only_and_no_creatives_or_audiences():
    f = frames(creatives=False, audiences=False, levels=("ad",))
    f["adsets"] = pd.DataFrame()
    f["campaigns"] = pd.DataFrame()
    rep = ah.analyse(f, today="2026-04-01")
    assert rep["has_meta"] and rep["spend_level"] == "ad"
    assert _close(rep["totals"]["spend"], float(f["meta_m"].spend.sum()))
    fm = {r["format"] for r in rep["formats"]}
    assert "Video" in fm and "Catalog (DPA)" in fm      # from the ad names
    assert {r["audience"] for r in rep["audiences"]} == {"Not known"}
    assert _close(sum(r["spend"] for r in rep["stages"]["rows"]), rep["totals"]["spend"])
    assert not has_em_dash(ah.render_html(rep))


def test_google_missing_is_said_plainly():
    rep = ah.analyse(frames(), google=None, today="2026-04-01")
    assert rep["google"]["connected"] is False
    assert "not connected" in rep["google"]["why"]
    html = ah.render_html(rep)
    assert "Google Ads" in html and "not connected" in html


def test_google_connected_rows_and_negatives():
    g = {"connected": True, "route": "api", "brand_tokens": [],
         "campaign_rows": [{"date": "2026-01-05", "campaign": "Brand", "campaign_type": "search_brand", "spend": 100,
                            "clicks": 50, "conversions": 10, "conversion_value": 900},
                           {"date": "2026-01-05", "campaign": "PMax all", "campaign_type": "pmax", "spend": 300,
                            "clicks": 80, "conversions": 6, "conversion_value": 600}],
         "keywords": {"search_terms": [{"term": "free mugs", "spend": 40, "conversions": 0},
                                       {"term": "buy mug", "spend": 20, "conversions": 2, "conversion_value": 120}],
                      "saved_negatives": [{"term": "free", "match_type": "phrase"}],
                      "negative_candidates": [{"term": "cheap", "match_type": "phrase", "wasted_spend": 15}]},
         "ads": []}
    rep = ah.analyse(frames(), google=g, today="2026-04-01")
    go = rep["google"]
    assert go["connected"] and _close(go["totals"]["spend"], 400)
    assert {r["type"] for r in go["by_type"]} == {"Search (brand)", "Performance Max"}
    assert go["negatives"]["in_place_count"] == 1 and go["negatives"]["to_add"][0]["term"] == "cheap"
    assert go["search_terms"]["wasted_count"] == 1
    assert not has_em_dash(ah.render_html(rep))


def test_full_report_html_has_every_section_and_no_em_dash():
    html = ah.render_html(ah.analyse(frames(), today="2026-04-01"))
    for h in ("Five things to know on day one", "Spend and results over time", "Funnel stages", "Formats and audiences",
              "Messaging and angles", "Top 10 and bottom 10 ads", "Profit view", "What could have been done better",
              "How this report was made", "Save as PDF"):
        assert h in html, h
    assert not has_em_dash(html)


# ------------------------------------------------------------------ the optional AI paragraph

def test_ai_summary_drops_invented_numbers():
    rep = ah.analyse(frames(), today="2026-04-01")
    calls = []

    def writer(system, prompt):
        calls.append(prompt)
        return json.dumps({"summary": "The account spent 999,999 and made a fortune."})

    out = ah.ai_summary(Path("."), rep, writer=writer, checker=lambda s, p: '{"issues": []}')
    assert calls and "FACTS" in calls[0]
    assert not out.get("text") or "999,999" not in out["text"]


def test_ai_summary_is_off_without_a_writer_in_tests():
    rep = ah.analyse(frames(), today="2026-04-01")
    assert ah.ai_summary(Path("."), rep) is None


# ------------------------------------------------------------------ build, files, status, sync hook

@pytest.fixture
def brand(tmp_path, monkeypatch):
    root = tmp_path / "clients" / "demo-brand"
    root.mkdir(parents=True)
    state = {"f": frames()}
    monkeypatch.setattr(ah, "load", lambda r: state["f"])
    monkeypatch.setattr(ah, "brand_info", lambda r: {"id": "demo-brand", "name": "Demo Brand", "currency": "USD", "demo": True})
    monkeypatch.setattr(ah, "load_google", lambda r: {"connected": False, "why": "Google Ads is not connected, so this report covers Meta only."})
    return root, state


def fake_pdf(html_path, pdf_path):
    Path(pdf_path).write_bytes(b"%PDF-1.4 test")
    return {"ok": True, "how": "test printer"}


def test_build_writes_html_pdf_and_json(brand):
    root, _ = brand
    assert ah.needs_first_build(root)
    res = ah.build(root, pdf_fn=fake_pdf)
    assert res["ok"] and res["has_meta"] and res["pdf"]
    d = root / "outputs" / "account_history"
    assert (d / "report.html").is_file() and (d / "report.pdf").is_file() and (d / "report.json").is_file()
    assert not ah.needs_first_build(root)
    st = ah.status(root)
    assert st["built"] and st["has_pdf"] and st["has_html"] and st["totals"]["ads"] == 5
    body, ctype, fname = ah.pdf_bytes(root)
    assert body.startswith(b"%PDF") and ctype == "application/pdf" and fname.endswith(".pdf")
    page, ptype = ah.html_bytes(root)
    assert ptype == "text/html" and b"Account history" in page


def test_failed_print_removes_an_old_pdf(brand):
    root, _ = brand
    ah.build(root, pdf_fn=fake_pdf)
    res = ah.build(root, pdf_fn=lambda h, p: {"ok": False, "error": "no browser"})
    assert res["pdf"] is None and res["pdf_error"] == "no browser"
    assert not (root / "outputs" / "account_history" / "report.pdf").exists()
    assert ah.status(root)["has_pdf"] is False
    with pytest.raises(ValueError):
        ah.pdf_bytes(root)


def test_pdf_printing_is_off_in_tests(tmp_path):
    (tmp_path / "r.html").write_text("<html></html>", encoding="utf-8")
    r = ah.html_to_pdf(tmp_path / "r.html", tmp_path / "r.pdf")
    assert r["ok"] is False and not (tmp_path / "r.pdf").exists()


def test_sync_hook_builds_once_and_only_with_meta_data(brand):
    root, state = brand
    state["f"] = {**frames(), "meta_m": pd.DataFrame()}
    assert ah.build_on_sync(root, pdf_fn=fake_pdf) == {"skipped": "no Meta history yet"}
    assert ah.needs_first_build(root)
    state["f"] = frames()
    assert ah.build_on_sync(root, pdf_fn=fake_pdf)["ok"]
    assert ah.build_on_sync(root, pdf_fn=fake_pdf) == {"skipped": "already built"}


def test_status_before_any_build(tmp_path):
    assert ah.status(tmp_path) == {"built": False, "has_pdf": False, "has_html": False}
    with pytest.raises(ValueError):
        ah.html_bytes(tmp_path)


# ------------------------------------------------------------------ console routes and the setup step

def test_console_routes(brand, monkeypatch):
    from core.console import desk_routes
    root, _ = brand
    monkeypatch.setattr(ah, "html_to_pdf", fake_pdf)
    assert desk_routes.handle_get(root, "desk/history", {}, {"nomoney": True})["hidden"] is True
    assert desk_routes.handle_get(root, "desk/history", {}, {})["built"] is False
    assert desk_routes.post_role("desk/history/build") == "owner"
    out = desk_routes.POST["desk/history/build"]["fn"](root, {"ai": False}, {"by": "owner"})
    assert out["ok"] and out["status"]["built"]
    pdf = desk_routes.handle_get(root, "desk/history/pdf", {}, {})
    assert out["status"]["has_pdf"] and len(pdf) == 3 and pdf[1] == "application/pdf"
    page = desk_routes.handle_get(root, "desk/history/html", {}, {})
    assert len(page) == 2 and page[1] == "text/html"
    with pytest.raises(ValueError):
        desk_routes.handle_get(root, "desk/history/html", {}, {"nomoney": True})


def test_setup_checklist_has_an_optional_history_step(tmp_path):
    from core.pack.setup import checklist
    ws = tmp_path / "clients" / "demo-brand"
    ws.mkdir(parents=True)
    c = checklist(ws)
    step = next(s for s in c["steps"] if s["id"] == "history")
    assert step["optional"] and step["status"] == "todo" and "core.pack history demo-brand" in step["cmd"]
    (ws / "outputs" / "account_history").mkdir(parents=True)
    (ws / "outputs" / "account_history" / "report.html").write_text("x", encoding="utf-8")
    assert next(s for s in checklist(ws)["steps"] if s["id"] == "history")["status"] == "done"


def test_screen_is_in_the_meta_ads_group():
    ui = Path(__file__).resolve().parents[1] / "console" / "ui"
    lib = (ui / "lib.js").read_text(encoding="utf-8")
    assert 'history: "Meta Ads"' in lib and '"playbooks", "history"' in lib
    idx = (ui / "index.html").read_text(encoding="utf-8")
    assert "screens/history.js" in idx and "screens/history.css" in idx
    js = (ui / "screens" / "history.js").read_text(encoding="utf-8")
    assert "/api/desk/history/pdf" in js and "Download PDF" in js and not has_em_dash(js)
