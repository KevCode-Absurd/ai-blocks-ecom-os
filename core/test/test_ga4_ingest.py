"""GA4 lander (core/connect/ga4_ingest.py): parser, privacy guard, paid-Meta marking, reconciliation, segment
conversion, warehouse load and the quiet skip for a brand without GA4. Synthetic captured payloads only."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import duckdb
import pytest

from core.connect import ga4_ingest as g

PULL = """#GA4 account=111 property=222 from=2026-09-01 to=2026-09-14 pulled_at=2026-09-15T00:00:00Z
#TABLE traffic rows=4 ga_rows=4 modeled=false truncated=false sampled=false
#TOTAL 1000,300,9000,6,20,5,15000
date,session_source_medium,session_campaign_name,session_manual_ad_content,total_sessions,total_engaged_sessions,user_engagement_duration,add_to_carts,checkouts,ecommerce_purchases,revenue
20260901,facebook / paid,Sale - Broad,Video 1,600,150,3000,3,12,3,9000
20260902,(direct) / (none),(not set),(not set),300,120,5000,2,6,2,6000
20260903,l.facebook.com / referral,(not set),(not set),80,20,800,1,2,0,0
20260903,someone@example.com / referral,(not set),(not set),20,10,200,0,0,0,0
#TABLE funnel_sessions rows=2 ga_rows=2 modeled=false truncated=false sampled=false
#TOTAL 1000,300,5,15000
date,device_category,total_sessions,total_engaged_sessions,ecommerce_purchases,revenue
20260901,mobile,900,250,4,12000
20260901,desktop,100,50,1,3000
#TABLE funnel_events rows=4 ga_rows=4 modeled=false truncated=false sampled=false
#TOTAL 1915
date,device_category,event_name,event_count
20260901,mobile,view_item,1500
20260901,mobile,begin_checkout,18
20260901,mobile,purchase,4
20260901,mobile,session_start,393
#TABLE geo rows=4 ga_rows=4 modeled=false truncated=false sampled=false
#TOTAL 1000,300,6,20,5,15000
date,country,region,device_category,operating_system,session_source_medium,total_sessions,total_engaged_sessions,add_to_carts,checkouts,ecommerce_purchases,revenue
20260901,India,Maharashtra,mobile,Android,facebook / paid,500,150,3,10,4,12000
20260902,India,Punjab,mobile,iOS,facebook / paid,300,80,2,6,1,3000
20260902,India,Kerala,desktop,Windows,(direct) / (none),150,50,1,4,0,0
20260903,United States,California,mobile,iOS,(direct) / (none),50,20,0,0,0,0
#TABLE landing rows=3 ga_rows=40 modeled=false truncated=false sampled=false
#TOTAL 1000,300,5,15000
landing_page,session_source_medium,total_sessions,total_engaged_sessions,ecommerce_purchases,revenue
/products/kit-for-6-rooms,facebook / paid,700,200,4,12000
/checkouts/cn/hWNIabcDEF1234567890abcd/en-in,(direct) / (none),5,1,0,0
"/?fbclid=IwAR0abc123xyz456,def",facebook / paid,295,99,1,3000
"""


def _brand(tmp_path: Path, pull: str = PULL) -> Path:
    root = tmp_path / "brand-x"
    (root / "inputs" / "source").mkdir(parents=True)
    (root / "meta").mkdir()
    (root / "inputs" / "source" / "ga4_pull.txt").write_text(pull, encoding="utf-8")
    (root / "founder.yaml").write_text("start_date: '2026-09-01'\nexclude:\n  order_names: ['#9001']\n", encoding="utf-8")
    with (root / "meta" / "creatives.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["ad_id", "url_tags"])
        w.writerow(["1", "utm_source=facebook&utm_medium=paid&utm_campaign={{campaign.name}}"])
    with (root / "inputs" / "orders.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["order_id", "order_name", "created_at", "gross_total", "cancelled", "owner_test"])
        w.writerow(["1", "#1", "2026-09-01T10:00:00+05:30", "3000", "false", "false"])
        w.writerow(["2", "#2", "2026-09-02T10:00:00+05:30", "3000", "true", "false"])
        w.writerow(["3", "#3", "2026-09-02T11:00:00+05:30", "3000", "false", "true"])     # owner test by name
        w.writerow(["4", "#9001", "2026-09-03T11:00:00+05:30", "3000", "false", "false"])  # owner test by order name
        w.writerow(["5", "#5", "2026-10-30T11:00:00+05:30", "3000", "false", "false"])  # outside the GA window
    with (root / "meta" / "insights_account_daily.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["date_start", "spend", "purchases", "purchase_value"])
        w.writerow(["2026-09-01", "1000", "2", "6000"])
        w.writerow(["2026-09-08", "500", "1", "3000"])
    return root


def test_parse_pull_reads_tables_and_totals():
    d = g.parse_pull(PULL)
    assert d["meta"]["property"] == "222"
    assert set(d["tables"]) == {"traffic", "funnel_sessions", "funnel_events", "geo", "landing"}
    tr = d["tables"]["traffic"]
    assert len(tr["rows"]) == 4 and tr["total"][-1] == 15000
    assert tr["rows"][0]["revenue"] == 9000.0


def test_pii_guard_cleans_values():
    d = g.parse_pull(PULL)
    sms = {r["session_source_medium"] for r in d["tables"]["traffic"]["rows"]}
    assert "(redacted)" in sms and not any("@" in s for s in sms)
    paths = {r["landing_page"] for r in d["tables"]["landing"]["rows"]}
    assert "/" in paths and "/checkouts/cn/:id/en-in" in paths and "/products/kit-for-6-rooms" in paths
    assert not any("fbclid" in p or "?" in p for p in paths)
    assert g.pii_clean("region", "+91 98765 43210") == "(redacted)"
    assert g.pii_clean("session_campaign_name", "Sale 120254491201670769") == "Sale 120254491201670769"  # brand ids keep
    assert g.clean_path("/orders/0f8fad5b-d9cb-469f-a165-70867728950e") == "/orders/:id"


def test_banned_dimension_refused():
    bad = "#TABLE x rows=1\n#TOTAL 1\ncity,total_sessions\nPune,1\n"
    with pytest.raises(ValueError):
        g.parse_pull(bad)


def test_browser_js_renders(tmp_path):
    root = _brand(tmp_path)
    js = g.browser_js(root)
    assert "%(" not in js and '"2026-09-01"' in js and "venus?accessmode=read" in js and "GA_XSRF_TOKEN" in js
    for q in g.QUERIES:
        assert not g.BANNED_DIMS.intersection(q["dims"])


def test_channel_marking():
    pairs = {("meta", "ads")}
    assert g.channel_of("Meta / Ads", pairs) == ("meta_paid", True)
    assert g.channel_of("facebook / paid") == ("meta_paid", True)
    assert g.channel_of("l.facebook.com / referral") == ("meta_other", False)
    assert g.channel_of("adsmanager.facebook.com / referral") == ("meta_other", False)
    assert g.channel_of("(direct) / (none)") == ("direct", False)
    assert g.channel_of("google / organic") == ("search", False)
    assert g.meta_device("tablet") == "mobile" and g.meta_os("iOS") == "ios" and g.meta_region("Punjab") == "Punjab region"


def test_land_writes_csvs_reconciliation_and_segments(tmp_path):
    root = _brand(tmp_path)
    res = g.land(root)
    assert res["rows"] == {"traffic_daily": 4, "funnel_daily": 2, "geo_daily": 4, "landing_pages": 3}
    assert all(v["ok"] for v in res["totals_check"].values())
    tr = list(csv.DictReader((root / "inputs/ga4/traffic_daily.csv").open(encoding="utf-8")))
    assert tr[0]["date"] == "2026-09-01" and tr[0]["is_meta_paid"] == "true" and tr[0]["engagement_rate"] == "0.2500"
    fu = list(csv.DictReader((root / "inputs/ga4/funnel_daily.csv").open(encoding="utf-8")))
    mob = next(r for r in fu if r["device"] == "mobile")
    assert mob["view_item"] == "1500" and mob["purchase"] == "4" and mob["add_payment_info"] == "0"
    rec = json.loads((root / "outputs/ga4/reconciliation.json").read_text(encoding="utf-8"))
    t = rec["totals"]
    assert t["ga_purchases"] == 5 and t["store_orders"] == 2 and t["store_orders_not_cancelled"] == 1
    assert t["owner_test_orders"] == 2 and t["meta_purchases"] == 3 and t["ga_meta_paid_purchases"] == 3
    seg = list(csv.DictReader((root / "outputs/ga4/segment_conversion.csv").open(encoding="utf-8")))
    assert seg and set(seg[0]) == set(g.SEGMENT_COLUMNS)
    regions = {r["segment"] for r in seg if r["dimension"] == "region"}
    assert "Punjab region" in regions and "California" not in regions     # home country only, Meta names
    paid_os = {r["segment"]: r for r in seg if r["scope"] == "meta_paid" and r["window"] == "all" and r["dimension"] == "os"}
    assert set(paid_os) == {"android", "ios"} and float(paid_os["android"]["cvr"]) == pytest.approx(4 / 500)
    assert float(paid_os["android"]["cvr_index"]) > 1 > float(paid_os["ios"]["cvr_index"])


def test_warehouse_load_and_skip(tmp_path):
    empty = tmp_path / "no-ga"
    empty.mkdir()
    con = duckdb.connect()
    assert "skipped" in g.load_warehouse(empty, con)
    assert not con.execute("SELECT 1 FROM information_schema.schemata WHERE schema_name='ga4'").fetchone()
    root = _brand(tmp_path)
    out = g.load_warehouse(root, con)   # lands the pull first (no CSVs yet), then loads
    assert out["ga4.traffic_daily"] == 4 and out["ga4.segment_conversion"] > 0 and out["ga4.reconciliation_weekly"] == 2
    paid = con.execute("SELECT sum(purchases) FROM ga4.traffic_daily WHERE is_meta_paid").fetchone()[0]
    assert paid == 3


def test_sources_entry_unused_without_ga(tmp_path):
    root = tmp_path / "brand-y"
    root.mkdir()
    e = g.sources_entry(root)
    assert e["id"] == "web_analytics" and e["status"] == "unused" and e["tables"] == []
    landed = _brand(tmp_path)
    g.land(landed)
    e2 = g.sources_entry(landed)
    assert e2["used"] and e2["route"] == "browser" and e2["newest"] == "2026-09-14" and "ga4.geo_daily" in e2["tables"]
