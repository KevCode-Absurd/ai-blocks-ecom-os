"""Every store and channel, for blended numbers: hardened Shopify / WooCommerce pulls (recorded answers), Google Ads
and the channel CSV as spend sources, core/engine/blended.py, the Channels mix payload and the Sources nodes.
No network: every HTTP call goes through an injected transport."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from core.connect import ad_channels, landing, store_api
from core.engine import blended as bl

REPO = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------ Shopify (recorded answers)

def _shop_order(name, updated, lines=2, refunds=None, test=False, landing_page=None, more_lines=False):
    return {"name": name, "createdAt": "2026-11-01T10:00:00Z", "updatedAt": updated, "displayFinancialStatus": "PARTIALLY_REFUNDED",
            "cancelledAt": None, "test": test, "paymentGatewayNames": ["razorpay"], "sourceName": "web",
            "channelInformation": {"channelDefinition": {"channelName": "Online Store"}},
            "customer": {"id": "gid://shopify/Customer/7"},
            "customerJourneySummary": {
                "firstVisit": {"landingPage": "https://shop.example/?utm_source=google&utm_medium=cpc", "referrerUrl": "https://www.google.com/search?q=rings",
                               "utmParameters": {"source": "google", "medium": "cpc", "campaign": "brand", "content": None}},
                "lastVisit": {"landingPage": landing_page or "https://shop.example/products/ring?utm_source=facebook&utm_medium=paid&fbclid=AbC&email=a%40b.com",
                              "referrerUrl": "https://l.facebook.com/l.php?u=x",
                              "utmParameters": {"source": "facebook", "medium": "paid", "campaign": "c1", "content": "ad9"}}},
            "totalRefundedSet": {"shopMoney": {"amount": "150.0"}},
            "refunds": refunds if refunds is not None else [{"totalRefundedSet": {"shopMoney": {"amount": "150.0"}},
                                                               "refundLineItems": {"nodes": [{"lineItem": {"id": "L2"}, "subtotalSet": {"shopMoney": {"amount": "120.0"}}}]}}],
            "lineItems": {"pageInfo": {"hasNextPage": more_lines},
                          "nodes": [{"id": f"L{i}", "sku": f"s{i}", "name": "Ring", "quantity": 1, "product": {"productType": "Rings"},
                                     "discountedTotalSet": {"shopMoney": {"amount": "200.0"}}, "totalDiscountSet": {"shopMoney": {"amount": "0"}}}
                                    for i in range(1, lines + 1)]}}


def _page(nodes, more=False, cursor=None):
    return {"data": {"orders": {"pageInfo": {"hasNextPage": more, "endCursor": cursor}, "nodes": nodes}}}


def test_shopify_refund_lines_channels_throttle_and_test_orders(tmp_path):
    root = tmp_path / "b"
    (root / "inputs").mkdir(parents=True)
    answers = [{"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}]},
               _page([_shop_order("#1", "2026-11-02T00:00:00Z"), _shop_order("#T", "2026-11-02T01:00:00Z", test=True)], True, "c1"),
               _page([_shop_order("#2", "2026-11-03T00:00:00Z", lines=1, refunds=[], more_lines=True)])]
    calls, slept = [], []

    def transport(method, url, headers, body):
        calls.append(body)
        return answers[len(calls) - 1]

    r = store_api.pull_shopify(root, "x.myshopify.com", "tok", transport, sleep=slept.append)
    assert slept and r["test_orders_skipped"] == 1 and any("more than 100 lines" in w for w in r["warnings"])
    assert calls[2]["variables"]["cursor"] == "c1"
    assert not any(w in store_api.SHOPIFY_QUERY for w in ("email", "phone", "firstName", "lastName", "address"))
    lines = landing.read(root / "inputs" / "order_lines.csv")
    o1 = lines[lines.order_id == "#1"].sort_values("line_id")
    # 120 refunded on line 2 (its refund line), the other 30 (shipping) on line 1; the order total still matches the store
    assert o1.refund.astype(float).tolist() == [30.0, 120.0] and o1.returned.tolist() == ["False", "True"]
    assert "#T" not in set(lines.order_id)
    ch = landing.read(root / "inputs" / "order_channels.csv").set_index("order_id")
    row = ch.loc["#1"]
    assert row.ad_channel == "meta" and row.click_id == "fbclid" and row.sales_channel == "Online Store"
    assert row.referrer_host == "l.facebook.com" and row.first_utm_source == "google"
    assert "email" not in row.landing_path and "fbclid" not in row.landing_path and row.landing_path.startswith("/products/ring?utm_source=facebook")
    assert "a%40b.com" not in (root / "inputs" / "order_channels.csv").read_text(encoding="utf-8")


def test_shopify_falls_back_to_the_basic_query_when_a_field_is_missing(tmp_path):
    root = tmp_path / "b"
    (root / "inputs").mkdir(parents=True)
    seen = []

    def transport(method, url, headers, body):
        seen.append(body["query"])
        if body["query"] is store_api.SHOPIFY_QUERY:
            return {"errors": [{"message": "Field 'channelInformation' doesn't exist on type 'Order'"}]}
        o = _shop_order("#9", "2026-11-05T00:00:00Z", refunds=[])
        for k in ("refunds", "channelInformation", "sourceName", "test"):
            o.pop(k)
        return _page([o])

    r = store_api.pull_shopify(root, "x.myshopify.com", "tok", transport)
    assert seen[1] is store_api.SHOPIFY_QUERY_BASIC and "warnings" in r
    assert json.loads((root / "inputs" / ".store_pull_state.json").read_text())["shopify_query"] == "basic"
    lines = landing.read(root / "inputs" / "order_lines.csv")
    assert lines.refund.astype(float).tolist() == [150.0, 0.0]  # no refund lines: all on line 1, as before


# ------------------------------------------------------------------ WooCommerce (recorded answers)

def _woo(i, attr=True):
    meta = [{"key": "_wc_order_attribution_source_type", "value": "utm"},
            {"key": "_wc_order_attribution_utm_source", "value": "facebook"}, {"key": "_wc_order_attribution_utm_medium", "value": "paid"},
            {"key": "_wc_order_attribution_session_entry", "value": "https://shop.example/rings/?utm_source=facebook&token=secret"},
            {"key": "_wc_order_attribution_referrer", "value": "https://m.facebook.com/"},
            {"key": "_billing_phone", "value": "999"}] if attr else []
    return {"id": i, "customer_id": 0, "date_created_gmt": "2026-11-01T10:00:00", "date_modified_gmt": f"2026-11-01T1{i % 10}:00:00",
            "status": "completed", "payment_method": "razorpay", "created_via": "checkout", "refunds": [{"total": "-10.00"}],
            "meta_data": meta, "line_items": [{"sku": "s", "name": "Ring", "quantity": 1, "total": "90", "subtotal": "100", "total_tax": "0"}]}


def test_woocommerce_pages_attribution_and_errors(tmp_path):
    root = tmp_path / "w"
    (root / "inputs").mkdir(parents=True)
    urls = []
    pages = [[_woo(i) for i in range(100)], [_woo(100, attr=False)]]

    def transport(method, url, headers, body):
        urls.append(url)
        return pages[len(urls) - 1]

    r = store_api.pull_woocommerce(root, "https://shop.example/", "ck", "cs", transport)
    assert r["added"] == 101 and len(urls) == 2 and "status=any" in urls[0] and "page=2" in urls[1]
    assert all("ck" not in u.split("?")[0] and "cs_" not in u for u in urls)
    ch = landing.read(root / "inputs" / "order_channels.csv").set_index("order_id")
    assert ch.loc["5"].ad_channel == "meta" and ch.loc["5"].landing_path == "/rings/?utm_source=facebook"
    assert ch.loc["100"].ad_channel == "unknown" and ch.loc["5"].sales_channel == "checkout"
    assert "secret" not in (root / "inputs" / "order_channels.csv").read_text() and "999" not in (root / "inputs" / "order_channels.csv").read_text()
    with pytest.raises(RuntimeError, match="cannot view"):
        store_api.pull_woocommerce(root, "shop.example", "ck", "cs", lambda *a: {"code": "woocommerce_rest_cannot_view", "message": "Sorry, you cannot view"})


def test_store_setup_checklist_ticks_what_is_done(tmp_path):
    root = tmp_path / "s"
    (root / "inputs").mkdir(parents=True)
    (root / "connections.yaml").write_text("store: {route: shopify_api, domain: x.myshopify.com}\n", encoding="utf-8")
    (root / ".env").write_text("SHOPIFY_ACCESS_TOKEN=abc\n", encoding="utf-8")
    st = store_api.setup_status(root)
    sh = st["routes"]["shopify_api"]
    assert sh["in_use"] and [s["done"] for s in sh["steps"]] == [True, True, True, True, False]
    assert {s["name"] for s in sh["scopes"]} == {"read_orders", "read_all_orders", "read_products", "read_customers"}
    assert "abc" not in json.dumps(st)


def test_classify():
    c = ad_channels.classify
    assert c("facebook", "paid") == "meta" and c("ig", "") == "meta" and c("facebook", "social") == "organic"
    assert c("", "", "fbclid") == "meta" and c("", "", "gclid") == "google_ads" and c("google", "cpc") == "google_ads"
    assert c("google", "organic") == "organic" and c("klaviyo", "email") == "email" and c("cuelinks", "affiliate") == "affiliate"
    assert c("tiktok", "paid") == "tiktok" and c("bing", "cpc") == "other_paid" and c("", "", "", "www.google.com") == "organic"
    assert c("", "") == "unknown"


# ------------------------------------------------------------------ the channel CSV and Google Ads

def test_channel_csv_is_checked_and_meta_rows_left_out(tmp_path):
    root = tmp_path / "c"
    (root / "inputs").mkdir(parents=True)
    (root / "inputs" / "channel_spend.csv").write_text(
        "Date,Channel,Spend,Clicks,Conversions,Conversion value\n"
        "2026-11-01,TikTok,\"4,200\",310,6,18900\n2026-11-01,tiktok,800,10,0,0\n2026-11-01,Facebook,999,0,0,0\n"
        "nope,snap,10,0,0,0\n2026-11-02,Influencers,15000,,,\n2026-11-02,snap,-5,0,0,0\n", encoding="utf-8")
    df, problems = ad_channels.read_csv_spend(root)
    got = df.set_index(["date", "channel"]).spend.to_dict()
    assert got == {("2026-11-01", "tiktok"): 5000.0, ("2026-11-02", "influencer"): 15000.0}
    text = " ".join(problems)
    assert "Meta row" in text and "cannot read" in text and "negative" in text and "added together" in text


def _google_transport(log, pages):
    def t(method, url, headers, body):
        log.append((method, url, dict(headers), body))
        if url == ad_channels.TOKEN_URL:
            assert headers["Content-Type"].startswith("application/x-www-form-urlencoded") and body["grant_type"] == "refresh_token"
            return {"access_token": "ya29.test", "expires_in": 3599}
        return pages[sum(1 for x in log if x[1] != ad_channels.TOKEN_URL) - 1]
    return t


KEYS = {"GOOGLE_ADS_DEVELOPER_TOKEN": "dev", "GOOGLE_ADS_CLIENT_ID": "cid", "GOOGLE_ADS_CLIENT_SECRET": "csec",
        "GOOGLE_ADS_REFRESH_TOKEN": "rtok", "GOOGLE_ADS_LOGIN_CUSTOMER_ID": "111-222-3333"}


def test_google_ads_pull_pages_and_window(tmp_path):
    root = tmp_path / "g"
    (root / "inputs").mkdir(parents=True)
    res = lambda d, cid, micros: {"segments": {"date": d}, "campaign": {"id": cid, "name": f"C{cid}"},  # noqa: E731
                                  "metrics": {"costMicros": str(micros), "clicks": "12", "conversions": 2.0, "conversionsValue": 900.0}}
    log = []
    pages = [{"results": [res("2026-11-01", "1", 1_500_000_000)], "nextPageToken": "p2"},
             {"results": [res("2026-11-02", "1", 2_000_000_000), res("2026-11-02", "2", 250_000_000)]}]
    r = ad_channels.pull_google_ads(root, "123-456-7890", KEYS, date(2026, 11, 1), date(2026, 11, 2), _google_transport(log, pages))
    assert r["rows"] == 3 and r["pages"] == 2 and r["spend"] == 3750.0
    _, url, headers, body = log[1]
    assert url.endswith("/customers/1234567890/googleAds:search") and headers["developer-token"] == "dev"
    assert headers["login-customer-id"] == "1112223333" and headers["Authorization"] == "Bearer ya29.test"
    assert "2026-11-01" in body["query"] and log[2][3]["pageToken"] == "p2"
    assert not any(v in url for _, url, _, _ in log for v in ("rtok", "csec", "dev"))
    # a re-pull of 2 Nov replaces that day (campaign 2 is gone now) and keeps 1 Nov
    r2 = ad_channels.pull_google_ads(root, "1234567890", KEYS, date(2026, 11, 2), date(2026, 11, 2),
                                     _google_transport([], [{"results": [res("2026-11-02", "1", 1_000_000_000)]}]))
    assert r2["dropped"] == 1
    df = landing.read(root / ad_channels.GOOGLE_FILE)
    assert sorted(zip(df.date, df.campaign_id, df.spend)) == [("2026-11-01", "1", "1500.0"), ("2026-11-02", "1", "1000.0")]


def test_fetch_says_what_is_missing_and_never_raises(tmp_path):
    root = tmp_path / "f"
    (root / "inputs").mkdir(parents=True)
    (root / "connections.yaml").write_text("ad_channels:\n  google_ads: {route: api, customer_id: '1234567890'}\n", encoding="utf-8")
    out = ad_channels.fetch(root, today=date(2026, 11, 28))
    assert "GOOGLE_ADS_DEVELOPER_TOKEN" in out["google_ads"]["skipped"]
    (root / ".env").write_text("\n".join(f"{k}={v}" for k, v in KEYS.items()), encoding="utf-8")

    def broken(*a):
        raise RuntimeError("HTTP 401 from googleads.googleapis.com: UNAUTHENTICATED")
    out = ad_channels.fetch(root, today=date(2026, 11, 28), transport=broken)
    assert "UNAUTHENTICATED" in out["google_ads"]["error"]
    log = []
    ok = ad_channels.fetch(root, today=date(2026, 11, 28), transport=_google_transport(log, [{"results": []}]))
    assert ok["google_ads"]["window"] == ["2025-11-28", "2026-11-27"]   # first pull: 365 days to yesterday
    nxt = ad_channels.google_window(root, {"lookback_days": 30}, date(2026, 11, 29))
    assert nxt == (date(2026, 10, 28), date(2026, 11, 28))
    steps = {s["id"]: s for s in ad_channels.setup(root)}["google_ads"]["steps"]
    assert [s["done"] for s in steps][:5] == [True, True, True, True, True] and "rtok" not in json.dumps(ad_channels.setup(root))


# ------------------------------------------------------------------ blended numbers on a small warehouse

END = date(2026, 11, 27)


def _warehouse(root: Path, days=40, meta_value_per_day=600.0, jump_last_7=1.0, utm_meta_share=0.0):
    """30+ days of a toy brand: 1,000 a day of store sales in 4 orders, Meta spends 200 a day and claims 600."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "inputs").mkdir(exist_ok=True)
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    meta, lines = [], []
    for i in range(days):
        d = END - timedelta(days=i)
        v = meta_value_per_day * (jump_last_7 if i < 7 else 1.0)
        meta.append({"date": d, "level": "account", "spend": 200.0, "purchases": 2.0, "purchase_value": v, "attribution_setting": "7d_click_1d_view"})
        for k in range(4):
            oid = f"o{i}-{k}"
            tagged = k < round(4 * utm_meta_share)
            lines.append({"order_id": oid, "order_date": d, "order_ts": pd.Timestamp(d), "price": 250.0,
                          "customer_key": f"c{i}-{k}" if k < 3 else f"c{i + 1}-0", "status": "completed",
                          "utm_source": "facebook" if tagged else "", "utm_medium": "paid" if tagged else ""})
    md, ol = pd.DataFrame(meta), pd.DataFrame(lines)
    con.register("md", md)
    con.register("ol", ol)
    con.execute("CREATE TABLE main.meta_daily_insights AS SELECT * FROM md")
    con.execute("CREATE TABLE main.orders_enriched AS SELECT * FROM ol")
    con.close()
    return root


def test_meta_only_mer_and_note(tmp_path):
    root = _warehouse(tmp_path / "m")
    r = bl.blended(root)
    w = r["windows"]["30"]
    assert r["only_meta"] and r["channels"] == ["meta"] and "Only Meta is connected" in r["note"]
    assert w["store_revenue"] == 30000 and w["meta_spend"] == 6000 and w["mer"] == 5.0 and w["meta_share"] == 1.0
    assert w["overclaim_basis"] == "store" and w["claimed_vs_store"] == 0.6 and w["unclaimed_revenue"] == 12000
    # 3 first-time buyers a day (the 4th order each day is a repeat buyer from the day before), CAC = spend / new
    assert w["new_customers"] == 90 and w["blended_cac"] == round(6000 / 90)
    assert not r["flag"]["moved"] and len(r["daily"]) == bl.TREND_DAYS and r["daily"][-1]["mer_7d"] == 5.0
    assert r["meta_attribution"] == "7d_click_1d_view" and r["meta_totals_check"]["status"] == "not run"


def test_other_channels_utm_basis_and_the_flag(tmp_path):
    root = _warehouse(tmp_path / "u", jump_last_7=1.6, utm_meta_share=0.5)
    rows = ["date,channel,spend,clicks,conversions,conversion_value"]
    rows += [f"{END - timedelta(days=i)},google_ads,100,10,1,300" for i in range(30)]
    rows += [f"{END - timedelta(days=i)},tiktok,50,5,0,0" for i in range(10)]
    (root / "inputs" / "channel_spend.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    r = bl.blended(root)
    w30, w7 = r["windows"]["30"], r["windows"]["7"]
    assert not r["only_meta"] and r["channels"] == ["meta", "google_ads", "tiktok"]
    assert w30["total_spend"] == 6000 + 3000 + 500 and w30["other_spend"] == {"google_ads": 3000, "tiktok": 500}
    assert w30["mer"] == round(30000 / 9500, 2) and w30["meta_share"] == round(6000 / 9500, 3)
    assert w30["overclaim_basis"] == "utm" and w30["utm_meta_orders"] == 60 and w30["utm_meta_revenue"] == 15000
    assert w7["claimed_vs_utm"] == round(7 * 960 / 3500, 3)
    f = r["flag"]
    assert f["moved"] and f["direction"] == "up" and f["basis"] == "utm" and "check tracking" in f["text"]
    assert {c["channel"] for c in w30["channels"]} == {"google_ads", "tiktok"}
    # the flag threshold is the brand's own
    (root / "connections.yaml").write_text("ad_channels:\n  flag_move_pct: 60\n", encoding="utf-8")
    assert not bl.blended(root)["flag"]["moved"]


def test_build_tables_write_the_warehouse_tables(tmp_path):
    root = _warehouse(tmp_path / "t")
    (root / "inputs" / "channel_spend.csv").write_text("date,channel,spend\n2026-11-01,snap,40\n", encoding="utf-8")
    pd.DataFrame([{c: "" for c in store_api.CHANNEL_COLUMNS} | {"order_id": "o1-0", "ad_channel": "meta"}]).to_csv(
        root / "inputs" / "order_channels.csv", index=False)
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    try:
        assert bl.build_tables(con, root) == {"channel_spend": 1, "order_channels": 1}
        assert con.execute("SELECT channel, spend FROM main.channel_spend").fetchall() == [("snap", 40.0)]
        r = bl.blended(root, con=con)
    finally:
        con.close()
    assert r["windows"]["30"]["utm_meta_orders"] == 1   # the store's own tag from order_channels wins over empty UTMs


def test_mix_payload_and_sources_nodes(tmp_path):
    from core.console import mix_screen, sources, sources_channels
    root = _warehouse(tmp_path / "x")
    d = mix_screen.mix(root)
    mix = {r["channel"]: r for r in d["spend_mix"]}
    assert mix["meta"]["connected"] and mix["meta"]["share_30"] == 1.0 and not mix["google_ads"]["connected"]
    ids = [s["id"] for s in d["sources"]]
    assert ids == ["meta", "google_ads", "channel_csv", "store", "organic"]
    assert all(not s["connected"] for s in d["sources"] if s["id"] in ("google_ads", "channel_csv"))
    ent = {e["id"]: e for e in sources_channels.entries(root, {}, None)}
    assert ent["google_ads"]["status"] == "unused" and ent["channel_csv"]["status"] == "unused"
    (root / "inputs" / "channel_spend.csv").write_text(f"date,channel,spend\n{END},tiktok,40\n", encoding="utf-8")
    ent = {e["id"]: e for e in sources_channels.entries(root, {}, None)}
    assert ent["channel_csv"]["used"] and ent["channel_csv"]["screens"] == [{"id": "mix", "label": "Channels mix"}]
    assert "google_ads" in sources.WHY and "mix" in sources.SCREEN_LABEL


def test_screen_is_registered_in_overall_hub():
    lib = (REPO / "core" / "console" / "ui" / "lib.js").read_text(encoding="utf-8")
    order = lib.split("const ORDER = [", 1)[1].split("]", 1)[0]
    names = [x.strip().strip('"') for x in order.replace("\n", " ").split(",") if x.strip()]
    assert "mix" in names and names.index("mix") < names.index("today")
    html = (REPO / "core" / "console" / "ui" / "index.html").read_text(encoding="utf-8")
    assert "screens/mix.js" in html and "screens/mix.css" in html
    js = (REPO / "core" / "console" / "ui" / "screens" / "mix.js").read_text(encoding="utf-8")
    assert 'id: "mix"' in js and "/api/mix" in js and "method:" not in js   # read only


def test_real_brand_meta_only(tmp_path):
    """The real brand folder, when it is on this computer: Meta only, so MER = store sales / Meta spend."""
    root = REPO / "clients" / "brand-01"
    if not (root / "warehouse.duckdb").exists():
        pytest.skip("no brand-01 warehouse on this computer")
    try:
        r = bl.blended(root)
    except duckdb.IOException:
        pytest.skip("the brand's warehouse is busy")
    w = r["windows"]["30"]
    assert r["only_meta"] and "Only Meta is connected" in r["note"]
    assert w["mer"] == round(w["store_revenue"] / w["meta_spend"], 2) and w["meta_share"] == 1.0
    assert w["overclaim_basis"] == "store" and 0 < w["claimed_vs_store"] < 1.5
