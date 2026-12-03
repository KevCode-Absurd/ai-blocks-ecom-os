"""Phase 1 exit gate: landing -> dlt -> warehouse is incremental, never duplicates, keeps the maths, and keeps data private."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from core.connect import calendar_draft, connections, landing, meta_mcp, store_api, store_map
from core.connect.dlt_sources import load
from core.memory import models, safe_query


# ------------------------------------------------------------------ a tiny brand

def tiny_brand(root: Path, margins: bool = True) -> Path:
    (root / "meta").mkdir(parents=True)
    (root / "inputs").mkdir()
    days = pd.date_range("2026-10-01", "2026-10-20").strftime("%Y-%m-%d")
    acc = pd.DataFrame({"date_start": days, "date_stop": days, "month": "2026-10", "spend": 100.0, "purchases": 1,
                        "purchase_value": 300.0, "impressions": 1000})
    acc.to_csv(root / "meta" / "insights_account_daily.csv", index=False)
    camp = pd.concat([acc.assign(campaign_id=c, campaign_name=n, spend=50.0, purchase_value=150.0)
                      for c, n in (("1", "BL - TOF - Diwali Sale - Chains - 05/10"), ("2", "BL - TOF - Foundation ads"))])
    camp.to_csv(root / "meta" / "insights_campaign_daily.csv", index=False)
    pd.DataFrame({"order_id": ["A", "A", "B", "C"], "line_id": [1, 2, 1, 1], "customer_id": ["x", "x", "y", "x"],
                  "order_ts": ["2026-10-02 10:00", "2026-10-02 10:00", "2026-10-06 12:00", "2026-10-15 09:00"],
                  "sku": ["s1", "s2", "s1", "s3"], "product_name": ["Gold Chain", "Gold Ring", "Gold Chain", "Gold Earrings"],
                  "metal": "Gold", "product_type": ["Chain", "Rings", "Chain", "Earrings"], "quantity": 1,
                  "price": [10000, 5000, 10000, 8000], "discount": [0, 0, 2000, 0], "payment_mode": ["prepaid", "prepaid", "cod", "prepaid"],
                  "status": "completed", "returned": False, "refund": 0}).to_csv(root / "inputs" / "order_lines.csv", index=False)
    pd.DataFrame({"month": ["2026-10"], "sales": [33000], "orders": [3], "items": [4], "return_items": [0], "refunds": [0],
                  "cod_share_pct": [33.3]}).to_csv(root / "inputs" / "store_monthly.csv", index=False)
    if margins:
        pd.DataFrame({"metal": ["Gold", "Gold", "*"], "product_type": ["Chain", "Rings", "*"], "gross_margin_pct": [60, 50, 50],
                      "basis": "test"}).to_csv(root / "inputs" / "category_margins.csv", index=False)
    pd.DataFrame({"key": ["tax_pct_included_in_price", "shipping_per_order", "gateway_fee_pct_prepaid"],
                  "value": [3, 100, 2], "unit": "", "basis": "test"}).to_csv(root / "inputs" / "cost_assumptions.csv", index=False)
    return root


def raw_dupes(db: Path) -> dict:
    con = duckdb.connect(str(db), read_only=True)
    out = {}
    for (t,) in con.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='raw' AND table_name NOT LIKE '_dlt%'").fetchall():
        n, k = con.execute(f'SELECT count(*), count(DISTINCT _row_key) FROM raw."{t}"').fetchone()
        out[t] = n - k
    con.close()
    return out


# ------------------------------------------------------------------ landing

def test_merge_replaces_a_window_and_refuses_personal_data(tmp_path):
    p = tmp_path / "f.csv"
    pd.DataFrame({"date_start": ["2026-01-01", "2026-01-02", "2026-01-03"], "spend": ["1", "2", "3"]}).to_csv(p, index=False)
    s = landing.merge_rows(p, pd.DataFrame({"date_start": ["2026-01-02", "2026-01-04"], "spend": ["5", "4"]}), ["date_start"],
                           window=("2026-01-02", "2026-01-04"), window_col="date_start")
    df = landing.read(p)
    assert s == {"added": 1, "changed": 1, "dropped": 1, "total": 3}  # 01-03 was in the re-sent window but not returned
    assert df.spend.tolist() == ["1", "5", "4"]
    with pytest.raises(ValueError, match="personal data"):
        landing.merge_rows(p, pd.DataFrame({"date_start": ["x"], "email": ["a@b.c"]}), ["date_start"])


# ------------------------------------------------------------------ dlt + models

@pytest.fixture(scope="module")
def loaded(tmp_path_factory):
    root = tiny_brand(tmp_path_factory.mktemp("b") / "brand-t")
    first = load(root)
    built = models.build(root)
    second = load(root)
    return root, first, second, built


def test_first_load_then_resync_adds_nothing(loaded):
    root, first, second, _ = loaded
    assert first["meta_account_daily"] == 20 and first["store_order_lines"] == 4
    assert second == {}
    assert not any(raw_dupes(root / "warehouse.duckdb").values())


def test_a_restated_day_replaces_the_old_row(loaded):
    root, *_ = loaded
    p = root / "meta" / "insights_account_daily.csv"
    df = landing.read(p)
    df.loc[df.date_start == "2026-10-05", "purchases"] = "2"  # Meta added a late purchase
    df.to_csv(p, index=False)
    assert load(root, only=["meta"]) == {"meta_account_daily": 1}
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    assert con.execute("SELECT count(*), sum(CAST(purchases AS DOUBLE)) FROM raw.meta_account_daily").fetchone() == (20, 21.0)
    con.close()


def test_warehouse_profit_matches_the_scripts_and_days_are_tagged(loaded):
    root, *_ = loaded
    from core.engine.workspace import Workspace
    g, _ = Workspace(root).lines_with_gp()
    pd.DataFrame({"event_name": ["Diwali 2026"], "start_date": ["2026-10-05"], "end_date": ["2026-10-07"], "event_type": ["sale"],
                  "discount_pct": [20], "is_sale": [True], "status": ["draft"]}).to_csv(root / "inputs" / "sales_calendar.csv", index=False)
    load(root, only=["calendar"])
    models.build(root)
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    gp = con.execute("SELECT sum(gross_profit), any_value(margin_mode) FROM orders_enriched").fetchone()
    assert round(float(gp[0]), 2) == round(g.gross_profit.sum(), 2) and gp[1] == "POAS_ESTIMATED"
    assert con.execute("SELECT count(*) FROM meta_daily_insights WHERE level='account' AND is_promo_day").fetchone()[0] == 3
    assert con.execute("SELECT promo_event FROM orders_enriched WHERE order_id='B'").fetchone()[0] == "Diwali 2026"
    assert con.execute("SELECT count(DISTINCT customer_key) FROM orders_enriched").fetchone()[0] == 2
    assert "x" not in {r[0] for r in con.execute("SELECT customer_key FROM orders_enriched").fetchall()}  # hashed
    con.close()


def test_no_margins_falls_back_to_roas_cleanly(tmp_path):
    root = tiny_brand(tmp_path / "brand-f", margins=False)
    load(root, only=["store", "costs"])
    out = models.build(root)
    assert out["margin_mode"] == "ROAS_MER_FALLBACK" and out["orders_enriched"] == 4


# ------------------------------------------------------------------ privacy wall

def test_privacy_wall(loaded):
    root, *_ = loaded
    for q in ("SELECT * FROM orders_enriched", "select customer_key from main.orders_enriched", "SELECT * FROM raw.store_order_lines",
              "SELECT * FROM read_csv('inputs/order_lines.csv')", "ATTACH 'x.duckdb'", "SELECT * FROM _dlt_loads"):
        assert safe_query.check(q), q
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    for q in ("SELECT * FROM safe.orders_daily", "SELECT sum(spend) FROM meta_daily_insights", "SELECT * FROM safe.orders_monthly_by_product"):
        assert safe_query.check(q) is None, q
        con.execute(q).fetchall()
    assert con.execute("SELECT count(*) FROM safe.customers_monthly").fetchone()[0] == 0  # 2 customers < MIN_GROUP: blanked
    con.close()
    assert safe_query.private_path("C:/x/clients/b/inputs/order_lines.csv") and not safe_query.private_path("/b/meta/ads.csv")
    # the owner's switch: on by default (order lines readable, hashed ids only); raw tables and exports hidden either way
    assert safe_query.order_rows_allowed(root) is True
    assert safe_query.check("SELECT count(DISTINCT customer_key) FROM orders_enriched", order_rows=True) is None
    assert safe_query.check("SELECT * FROM raw.store_order_lines", order_rows=True)
    assert not safe_query.private_path("C:/x/clients/b/inputs/order_lines.csv", order_rows=True)
    assert safe_query.private_path("C:/x/clients/b/inputs/drop/export.xlsx", order_rows=True)
    (root / "tuning.yaml").write_text("privacy:\n  agent_reads_order_rows: false\n", encoding="utf-8")
    assert safe_query.order_rows_allowed(root) is False
    (root / "tuning.yaml").unlink()


# ------------------------------------------------------------------ Meta connector plan and ingest

def test_plan_asks_only_for_new_days_plus_lookback_and_repairs_short_days(tmp_path):
    root = tiny_brand(tmp_path / "brand-p")
    c = landing.read(root / "meta" / "insights_campaign_daily.csv")
    c.loc[(c.date_start == "2026-10-03") & (c.campaign_id == "2"), "spend"] = "10"  # a short day, outside the lookback
    c.to_csv(root / "meta" / "insights_campaign_daily.csv", index=False)
    p = meta_mcp.plan(root, "act_123", today=date(2026, 11, 20))
    items = {i["item"]: i for i in p["items"]}
    assert items["account_daily"]["window"] == ["2026-10-14", "2026-11-19"]  # last held day 10-20 minus 6 (7-day lookback), to yesterday
    assert items["campaign_daily_repair"]["window"] == ["2026-10-03", "2026-10-03"]
    assert all(i["tool"] in ("ads_get_ad_entities", "ads_account_get_activity_logs") for i in p["items"])


def test_ad_calls_are_packed_under_the_connector_limit(tmp_path):
    meta = tmp_path / "meta"
    meta.mkdir()
    # ad A spent in Sep and Oct (61 days), B and C only in Oct (31 each), D in all three months of a 92-day window
    pd.DataFrame({"month": ["2026-09", "2026-10", "2026-10", "2026-10", "2026-09", "2026-10", "2026-11"],
                  "ad_id": ["A", "A", "B", "C", "D", "D", "D"], "spend": [1, 1, 1, 1, 1, 1, 1]}).to_csv(meta / "insights_ad_monthly.csv", index=False)
    b = meta_mcp.ad_batches(meta, date(2026, 9, 1), date(2026, 11, 30))
    for x in b:
        days = (x["until"] - x["since"]).days + 1
        assert len(x["ads"]) == 1 or len(x["ads"]) * 31 <= meta_mcp.AD_ROWS_PER_CALL or days <= meta_mcp.AD_ROWS_PER_CALL
    assert [x["ads"] for x in b if x["ads"] == ["D"]] and sum(1 for x in b if x["ads"] == ["D"]) == 2  # 91 days: split in two
    assert sorted(a for x in b for a in x["ads"] if a != "D") == ["A", "B", "C"]


def _entity(day, spend, **kw):
    return {"date_start": day, "date_stop": day, "amount_spent": {"value": str(spend), "unit": "INR"}, "impressions": "10",
            "omni_purchase": "1", "omni_purchase_values": {"value": "300", "unit": "INR"}, **kw}


def test_ingest_lands_ad_days_that_add_up_and_queues_padded_ads(tmp_path):
    root = tiny_brand(tmp_path / "brand-i")
    inc = root / "meta" / "incoming"
    inc.mkdir()
    win = json.dumps({"since": "2026-10-20", "until": "2026-10-21"})
    acc = [_entity("2026-10-20", 100), _entity("2026-10-21", 120)]
    (inc / "account_daily_p1.json").write_text(json.dumps({"plan_item": "account_daily", "input": {"time_range": win},
                                                           "result_raw": json.dumps({"ad_entities": json.dumps(acc)})}))
    # campaign 1 spent 50 on 10-20 and its ad says 50 (lands); campaign 2 spent 50 but its ad came back padded with 0
    ads = [_entity("2026-10-20", 50, id="9", name="a", campaign_id="1", adset_id="5"),
           _entity("2026-10-20", 0, id="8", name="b", campaign_id="2", adset_id="6", impressions="0")]
    (inc / "ad_daily_p1.json").write_text(json.dumps({"plan_item": "ad_daily", "input": {"time_range": win},
                                                      "result_raw": json.dumps({"ad_entities": json.dumps(ads)})}))
    stats = meta_mcp.ingest(root)
    assert stats["account_daily"]["added"] == 1
    assert stats["ad_daily"]["landed_rows"] == 1 and stats["ad_daily"]["ads_to_fetch_alone"] == 1
    assert landing.read(root / "meta" / "insights_ad_daily.csv").ad_id.tolist() == ["9"]
    assert json.loads((root / "meta" / ".sync_state.json").read_text())["ad_daily_retry"] == {"8": ["2026-10-20", "2026-10-20"]}
    p = meta_mcp.plan(root, "act_1", today=date(2026, 10, 22))
    assert any(i["item"] == "ad_daily" and i["args"].get("object_ids") == ["8"] for i in p["items"])  # asked again, alone
    assert not list(inc.glob("*.json")) and list((root / "meta" / "raw" / "mcp_sync").glob("*/*.json"))


def test_capture_takes_the_connector_answer_not_a_shell_echo(tmp_path):
    from core.connect.mcp_capture import from_transcript
    t = tmp_path / "s.jsonl"
    good = json.dumps({"ad_entities": "[{\"amount_spent\": 30506.47}]"})
    lines = [{"message": {"content": [{"type": "tool_result", "content": [{"type": "text", "text": good}]}]}},
             {"message": {"content": [{"type": "tool_result", "content": "grep found 30506.47 in a file"}]}}]
    t.write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    assert from_transcript(t, "30506.47") == good


# ------------------------------------------------------------------ store

def test_mapping_turns_any_export_into_order_lines(tmp_path):
    root = tmp_path / "brand-s"
    (root / "inputs" / "drop").mkdir(parents=True)
    pd.DataFrame({"Ref": ["o1", "o1", "o2"], "When": ["2026-01-01", "2026-01-01", "2026-01-02"], "Item": ["Lab grown earrings", "Silver ring", "Gold chain"],
                  "Qty": [1, 1, 2], "Unit": [100, 50, 70], "Off": [0, 5, 0], "Cust": ["c1", "c1", "c2"]}).to_csv(root / "inputs" / "drop" / "x.csv", index=False)
    (root / "inputs" / "store_mapping.yaml").write_text("""
source: inputs/drop/*.csv
columns: {order_id: Ref, order_ts: When, product_name: Item, quantity: Qty, discount: "Off", customer_id: Cust}
compute: {price: "{Unit} * {Qty} - {Off}"}
derive:
  product_type: {from: product_name, default: Other, rules: [[Earrings, 'earring'], [Rings, '\\bring']]}
  metal: {from: product_name, default: Gold, rules: [[Silver, 'silver']]}
overrides:
  - {field: product_type, when: {product_name: 'lab[- ]?grown'}, map: {Earrings: Earrings - LGD}}
hash: [customer_id]
line_id: per_order
""", encoding="utf-8")
    bad = {"columns": {"discount": False}}  # what YAML makes of an unquoted Off
    with pytest.raises(ValueError, match="quotes"):
        store_map.apply(pd.read_csv(root / "inputs" / "drop" / "x.csv"), bad, "brand-s")
    rep = store_map.run(root)
    df = landing.read(root / "inputs" / "order_lines.csv")
    assert rep["rows"] == 3 and df.product_type.tolist() == ["Earrings - LGD", "Rings", "Other"]
    assert df.product_group.tolist() == ["Gold", "Silver", "Gold"] and df.line_id.tolist() == ["1", "2", "1"]
    assert df.price.tolist() == ["100", "45", "140"] and "c1" not in set(df.customer_id)
    assert store_map.run(root)["merge"] == {"added": 0, "changed": 0, "dropped": 0, "total": 3}  # same file again: nothing new


def test_shopify_pull_is_incremental_and_never_asks_for_personal_data(tmp_path):
    root = tmp_path / "brand-shop"
    (root / "inputs").mkdir(parents=True)
    calls = []

    def order(name, updated):
        return {"name": name, "createdAt": "2026-11-01T10:00:00Z", "updatedAt": updated, "displayFinancialStatus": "PAID",
                "cancelledAt": None, "paymentGatewayNames": ["Cash on Delivery (COD)"], "customer": {"id": "gid://shopify/Customer/1"},
                "customerJourneySummary": {"lastVisit": {"utmParameters": {"source": "facebook", "medium": "paid", "campaign": "c1", "content": None}}},
                "totalRefundedSet": {"shopMoney": {"amount": "0.0"}},
                "lineItems": {"nodes": [{"id": "1", "sku": "s", "name": "Ring", "quantity": 1, "product": {"productType": "Rings"},
                                         "discountedTotalSet": {"shopMoney": {"amount": "90.0"}},
                                         "totalDiscountSet": {"shopMoney": {"amount": "10.0"}}}]}}

    pages = [{"data": {"orders": {"pageInfo": {"hasNextPage": True, "endCursor": "c"}, "nodes": [order("#1", "2026-11-02T00:00:00Z")]}}},
             {"data": {"orders": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [order("#2", "2026-11-03T00:00:00Z")]}}},
             {"data": {"orders": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}}}]

    def transport(method, url, headers, body):
        calls.append(body)
        return pages[len(calls) - 1]

    assert store_api.pull_shopify(root, "x.myshopify.com", "tok", transport)["added"] == 2
    assert not any(w in store_api.SHOPIFY_QUERY for w in ("email", "phone", "firstName", "address"))
    df = landing.read(root / "inputs" / "order_lines.csv")
    assert df.payment_mode.tolist() == ["cod", "cod"] and df.utm_source.tolist() == ["facebook", "facebook"]
    store_api.pull_shopify(root, "x.myshopify.com", "tok", transport)
    assert calls[2]["variables"]["q"].startswith("updated_at:>='2026-10-31")  # newest seen minus a 3-day overlap


def test_woocommerce_keys_stay_out_of_the_url(tmp_path):
    root = tmp_path / "brand-woo"
    (root / "inputs").mkdir(parents=True)
    seen = []

    def transport(method, url, headers, body):
        seen.append((url, headers))
        return [{"id": 5, "customer_id": 3, "date_created_gmt": "2026-11-01T10:00:00", "date_modified_gmt": "2026-11-01T11:00:00",
                 "status": "completed", "payment_method": "cod", "refunds": [], "meta_data": [],
                 "line_items": [{"sku": "s", "name": "Ring", "quantity": 1, "total": "90", "subtotal": "100", "total_tax": "0"}]}]

    assert store_api.pull_woocommerce(root, "shop.example", "ck_secret", "cs_secret", transport)["added"] == 1
    url, headers = seen[0]
    assert "ck_secret" not in url and "cs_secret" not in url and headers["Authorization"].startswith("Basic ")


# ------------------------------------------------------------------ calendar, connections, sync

def test_calendar_draft_splits_reused_campaigns_and_keeps_owner_decisions(loaded):
    root, *_ = loaded
    runs = pd.DataFrame({"campaign_id": ["1", "1"], "campaign_name": ["Diwali Sale"] * 2, "family": ["Diwali / festive sale"] * 2,
                         "run": [0, 1], "start": pd.to_datetime(["2025-10-10", "2026-10-20"]), "end": pd.to_datetime(["2025-10-20", "2026-11-05"]),
                         "spend": [100.0, 200.0], "is_sale_name": [True, True]})
    assert len(calendar_draft.cluster(runs)) == 2  # one campaign reused a year later = two events
    calendar_draft.write(root)
    cal = landing.read(root / "inputs" / "sales_calendar.csv")
    cal.loc[0, "status"] = "confirmed"
    cal.loc[0, "notes"] = "owner: 20% off sitewide"
    cal.to_csv(root / "inputs" / "sales_calendar.csv", index=False)
    calendar_draft.write(root)
    again = landing.read(root / "inputs" / "sales_calendar.csv")
    assert (again.notes == "owner: 20% off sitewide").sum() == 1 and (again.status == "confirmed").sum() == 1


def test_keys_come_only_from_the_brands_own_env(tmp_path):
    a, b = tmp_path / "brand-a", tmp_path / "brand-b"
    a.mkdir(), b.mkdir()
    (a / ".env").write_text("META_ACCESS_TOKEN=aaa\n", encoding="utf-8")
    (tmp_path / ".env").write_text("META_ACCESS_TOKEN=repo\n", encoding="utf-8")
    assert connections.env(a) == {"META_ACCESS_TOKEN": "aaa"} and connections.env(b) == {}
    with pytest.raises(ValueError):
        (b / "connections.yaml").write_text("meta: {route: scrape}\n", encoding="utf-8")
        connections.load(b)


def test_sync_end_to_end_writes_a_report(loaded):
    from core.connect.sync import sync
    root, *_ = loaded
    run = sync(root, no_fetch=True, today=date(2026, 10, 21))
    assert run["checks"]["duplicate_rows"] == {}
    assert run["checks"]["meta_days_add_up"]["days_off_by_more_than_0_5pct"] == 0
    assert run["checks"]["revenue"]["warehouse_vs_report_pct"] == 0
    assert (root / "outputs" / "sync" / "sync_report.md").exists()
    assert any("revenue report counts" in w for w in run["waiting_on_owner"])


def test_a_failing_source_step_still_loads_the_warehouse(loaded, monkeypatch):
    """3 Dec: the store pull crashed after Meta landed new spend in the files, so the warehouse load was skipped and
    Founder (files) and Overview (warehouse) showed different spend for the same day. The load must run anyway."""
    from core.connect import sync as S
    from core.engine import cost_index
    root, *_ = loaded
    p = root / "meta" / "insights_account_daily.csv"
    df = landing.read(p)
    df.loc[df.date_start == "2026-10-05", "spend"] = "102.04"   # Meta restated the day; the file has it, the warehouse not

    def meta_lands(*_a, **_k):
        df.to_csv(p, index=False)
        return {"route": "mcp"}

    def store_breaks(*_a, **_k):
        raise AttributeError("'str' object has no attribute 'get'")
    monkeypatch.setattr(S, "fetch_meta", meta_lands)
    monkeypatch.setattr(S, "fetch_store", store_breaks)
    monkeypatch.setattr(S, "fetch_costs", lambda *a, **k: {})
    monkeypatch.setattr(cost_index, "update_daily", lambda *a, **k: {})
    run = S.sync(root, today=date(2026, 10, 21))
    assert run["fetch"]["store"]["step_failed"] and "AttributeError" in run["fetch"]["store"]["error"]
    assert run["loaded"].get("meta_account_daily") == 1
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    got = con.execute("SELECT CAST(spend AS DOUBLE) FROM raw.meta_account_daily WHERE date_start = '2026-10-05'").fetchone()[0]
    con.close()
    assert got == 102.04
    assert any(w.startswith("The store step failed") for w in run["waiting_on_owner"])


def test_owner_calendar_rules_apply_on_every_draft(tmp_path):
    root = tiny_brand(tmp_path / "brand-r")
    c = landing.read(root / "meta" / "insights_campaign_daily.csv")
    deal = c[c.campaign_id == "1"].copy()
    deal["campaign_id"], deal["campaign_name"] = "3", "BL - TOF - Deal of the day - 07/10"
    deal = deal[(deal.date_start >= "2026-10-07") & (deal.date_start <= "2026-10-09")]
    pd.concat([c, deal]).to_csv(root / "meta" / "insights_campaign_daily.csv", index=False)
    pd.DataFrame({"ad_id": ["a1", "a2"], "campaign_name": ["BL - TOF - Diwali Sale - Chains - 05/10"] * 2,
                  "primary_text": ["Flat 15% off this Diwali + free silver coin", "Shop the festive edit"],
                  "headline": ["", ""], "description": ["", ""]}).to_csv(root / "meta" / "creatives.csv", index=False)
    load(root)
    models.build(root)
    (root / "connections.yaml").write_text("calendar: {market: india}\n", encoding="utf-8")  # picks the India festival preset
    (root / "inputs" / "calendar_rules.yaml").write_text(
        "sale_named_campaigns_are_sales: true\ntypical_discount_pct: [10, 15]\n"
        "gifts:\n  - {events: ['Diwali / festive sale'], min_order: 35000, cost: 1000, what: free silver coin}\n"
        "absorb_overlapping: ['Flash / deal']\n", encoding="utf-8")
    calendar_draft.write(root)
    cal = landing.read(root / "inputs" / "sales_calendar.csv")
    assert cal.event_name.tolist() == ["Diwali / festive sale 2026"]  # the deal inside it was absorbed
    r = cal.iloc[0]
    assert r.status == "confirmed" and float(r.discount_pct) == 15.0 and float(r.gift_cost) == 1000
    assert "1 of 2 mention an offer" in r.evidence and "free gift" in r.evidence and "from ad copy" in r.notes


def test_offer_percent_reading():
    found = [int(m) for t in ("Flat 20% OFF", "upto 15 % off", "Get 10%", "925 silver", "100% hallmarked") for m in calendar_draft.OFFER_PCT.findall(t)
             if 5 <= int(m) <= 80]
    assert found == [20, 15, 10]


def test_a_row_removed_from_a_small_file_leaves_the_warehouse(tmp_path):
    root = tiny_brand(tmp_path / "brand-d")
    cal = pd.DataFrame({"event_name": ["A", "B"], "start_date": ["2026-10-01", "2026-10-10"], "end_date": ["2026-10-02", "2026-10-11"],
                        "event_type": "sale", "is_sale": "true", "status": "draft"})
    cal.to_csv(root / "inputs" / "sales_calendar.csv", index=False)
    load(root, only=["calendar"])
    cal[cal.event_name == "A"].to_csv(root / "inputs" / "sales_calendar.csv", index=False)  # owner deletes B
    load(root, only=["calendar"])
    assert load(root, only=["calendar"]) == {}  # unchanged file: nothing reloads
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    assert [r[0] for r in con.execute("SELECT event_name FROM raw.sales_calendar").fetchall()] == ["A"]
    con.close()
