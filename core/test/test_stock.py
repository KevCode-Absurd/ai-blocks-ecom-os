"""Stock and margin-aware ads (core/engine/stock.py), on small made-up brands in tmp folders, plus the real brand's
empty state. Store readers run on fake transports only.

The test brand (data to 27 Nov, today 28 Nov), every SKU sold at 1,000:
    E1, E2  Earrings   sold out
    R1      Rings      30 on hand, sells 1 a day   -> healthy, cost 400 (60% margin)
    R2      Rings      500 on hand, sells 0.5 a day -> slow, cost 800 (20% margin)
    N1      Necklace   3 on hand, sells 1 a day, 50 more in 30 days (too late) -> low, cost 500
Ads (last 7 days): A "Earrings hoop video" (ad set S1, 1,000), B "Necklace story" (S2, 700), C "Rings carousel" (S2, 300),
D "Spotlight" (S3, 1,000, mapped to R1 in inputs/ad_products.csv), E "Mixed" (S4, 500, its own orders say R1)."""

import json
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from core.engine import stock as sk

LAST = pd.Timestamp("2026-11-27")
TODAY = date(2026, 11, 28)
REAL = Path(__file__).resolve().parents[2] / "clients" / "brand-01"


def make_brand(root: Path, with_stock: bool = True) -> Path:
    inp = root / "inputs"
    inp.mkdir(parents=True)
    pd.DataFrame({"product_group": ["Gold"] * 3, "product_type": ["Earrings", "Rings", "Necklace"],
                  "gross_margin_pct": [50, 40, 45], "basis": "test"}).to_csv(inp / "category_margins.csv", index=False)
    pd.DataFrame({"sku": ["R1", "R2", "N1"], "unit_cogs": [400, 800, 500], "valid_from": "2026-01-01"}).to_csv(inp / "sku_cogs.csv", index=False)
    if with_stock:
        pd.DataFrame({"SKU": ["E1", "E2", "R1", "R2", "N1"], "Available": [0, 0, 30, 500, 3], "incoming": [0, 20, 0, 0, 50],
                      "incoming_date": ["", "2026-12-05", "", "", "2026-12-28"]}).to_csv(inp / "stock.csv", index=False)
        (root / "connections.yaml").write_text("stock:\n  route: csv\n", encoding="utf-8")
    days = pd.date_range(LAST - pd.Timedelta(days=27), LAST, freq="D")
    rows = []
    for i, d in enumerate(days):
        for s, t, every in (("R1", "Rings", 1), ("R2", "Rings", 2), ("N1", "Necklace", 1), ("E1", "Earrings", 1), ("E2", "Earrings", 2)):
            if i % every == 0:
                rows.append({"order_id": f"o{i}{s}", "order_date": d, "sku": s, "product_name": f"{t} {s}", "product_group": "Gold",
                             "product_type": t, "quantity": 1, "price": 1000.0, "returned": False, "status": "completed",
                             "utm_campaign": "", "utm_content": "adE" if (s == "R1" and i < 4) else "", "gross_profit": 300.0})
    lines = pd.DataFrame(rows)
    ads = [("adA", "Earrings hoop video", "S1", "Set one", "C1", 1000), ("adB", "Necklace story", "S2", "Set two", "C1", 700),
           ("adC", "Rings carousel", "S2", "Set two", "C1", 300), ("adD", "Spotlight", "S3", "Set three", "C1", 1000),
           ("adE", "Mixed", "S4", "Set four", "C1", 500)]
    md = pd.DataFrame([{"date": d, "level": "ad", "entity_id": a, "entity_name": n, "adset_id": s, "campaign_id": c,
                        "spend": sp / 7, "purchase_value": sp / 7 * 4} for a, n, s, _, c, sp in ads for d in days[-7:]])
    acct = pd.DataFrame({"date": days, "level": "account", "entity_id": "act", "entity_name": "acct", "adset_id": None,
                         "campaign_id": None, "spend": 500.0, "purchase_value": 2000.0})
    meta_ads = pd.DataFrame([{"ad_id": a, "ad_name": n, "adset_id": s, "adset_name": sn, "campaign_id": c, "campaign_name": "Campaign one",
                              "effective_status": "ACTIVE"} for a, n, s, sn, c, _ in ads])
    meta_sets = pd.DataFrame({"adset_id": ["S1", "S2", "S3", "S4"], "daily_budget": ["1000", "1000", "2000", "500"]})
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    con.execute("CREATE SCHEMA raw")
    for name, df in (("main.orders_enriched", lines), ("main.meta_daily_insights", pd.concat([md, acct])),
                     ("raw.meta_ads", meta_ads), ("raw.meta_adsets", meta_sets)):
        con.register("x", df)
        con.execute(f"CREATE TABLE {name} AS SELECT * FROM x")
        con.unregister("x")
    con.close()
    pd.DataFrame({"entity_id": ["adD"], "sku": ["R1"]}).to_csv(inp / "ad_products.csv", index=False)
    return root


@pytest.fixture()
def brand(tmp_path):
    return make_brand(tmp_path / "b")


def test_read_stock_takes_any_column_names_and_sums_locations(tmp_path):
    p = tmp_path / "s.csv"
    pd.DataFrame({"Variant SKU": [" ab-1 ", "AB-1", "cd-2"], "Qty": [2, 3, 0], "ETA": ["", "2026-12-01", ""]}).rename(
        columns={"Variant SKU": "variant_sku"}).to_csv(p, index=False)
    s = sk.read_stock(p)
    assert dict(zip(s.sku, s.on_hand)) == {"AB-1": 5, "CD-2": 0}
    assert str(s.set_index("sku").incoming_date["AB-1"].date()) == "2026-12-01"
    pd.DataFrame({"name": ["x"]}).to_csv(p, index=False)
    with pytest.raises(ValueError, match="no sku column"):
        sk.read_stock(p)


def test_cover_status_margin_and_incoming(brand):
    d = sk.stock(brand, TODAY)
    assert d["configured"] and d["as_of"] == "2026-11-28"
    p = {r["sku"]: r for r in d["products"]}
    assert p["E1"]["status"] == "sold_out" and p["E2"]["status"] == "sold_out"
    assert p["E2"]["back_on"] == "2026-12-05"          # sold out now, 20 land on 5 Dec
    assert p["R1"]["status"] == "healthy" and p["R1"]["cover_days"] == pytest.approx(30, abs=0.5)
    assert p["R2"]["status"] == "slow"                  # 500 on hand at 0.5 a day = 1,000 days
    assert p["N1"]["status"] == "low" and p["N1"]["incoming_counted"] == 0   # lands after the 14-day low line
    assert p["R1"]["margin"] == pytest.approx(0.6) and p["R1"]["margin_from"] == "sku"
    assert p["E1"]["margin"] == pytest.approx(0.5) and p["E1"]["margin_from"] == "type"
    assert p["R1"]["band"] == "high" and p["R2"]["band"] == "low"
    assert p["R2"]["breakeven_roas"] == pytest.approx(5.0)
    assert d["counts"] == {"sold_out": 2, "low": 1, "healthy": 1, "slow": 1}


def test_incoming_within_the_low_line_counts(brand):
    s = pd.read_csv(brand / "inputs" / "stock.csv")
    s.loc[s.SKU == "N1", "incoming_date"] = "2026-12-01"
    s.to_csv(brand / "inputs" / "stock.csv", index=False)
    p = {r["sku"]: r for r in sk.stock(brand, TODAY)["products"]}
    assert p["N1"]["incoming_counted"] == 50 and p["N1"]["status"] == "healthy"


def test_ads_map_to_products_four_ways_and_spend_shares(brand):
    d = sk.stock(brand, TODAY)
    ads = {a["ad_id"]: a for a in d["ads"]}
    assert ads["adA"]["how"] == "ad name: Earrings" and ads["adA"]["share_sold_out"] == pytest.approx(1.0)
    assert ads["adB"]["share_low"] == pytest.approx(1.0)
    assert ads["adD"]["how"] == "your map" and ads["adD"]["share_healthy"] == pytest.approx(1.0)
    assert ads["adE"]["how"] == "orders from this ad"
    sets = {s["adset_id"]: s for s in d["adsets"]}
    assert sets["S2"]["share_low"] == pytest.approx(0.7, abs=0.01)
    assert d["spend_by_status"]["sold_out"] == pytest.approx(1000, abs=1)
    assert "1,000" in d["takeaway"] and "sold out" in d["takeaway"]


def test_proposals_pause_cut_move_and_push_slow_stock(brand):
    d = sk.stock(brand, TODAY)
    tk = d["proposals"]
    by = {(t["action"], t["entity_id"]): t for t in tk}
    assert ("pause", "adA") in by
    cut = by[("reduce", "S2")]
    assert cut["cut_pct"] == -20 and cut["current_daily_budget"] == 1000 and cut["proposed_daily_budget"] == 800
    assert ("reduce", "S1") not in by                   # its only ad is already proposed for a pause
    mv = [t for t in tk if t["action"] == "reallocate_in"]
    assert mv and all(t["entity_id"] in ("S3", "S4") for t in mv) and all(t["cut_pct"] <= 20 for t in mv)
    slow = by[("slow_stock_push", "slow_stock")]
    assert slow["evidence"]["skus"] == ["R2"] and slow["evidence"]["breakeven_roas_median"] == pytest.approx(5.0)
    assert all(t["proposal_only"] and t["dry_run"] for t in tk)
    assert [t["ticket_id"] for t in tk] == [f"T-2026-11-28-K{i:02d}" for i in range(1, len(tk) + 1)]


def test_product_sets_csv_and_propose_writes_only_outputs(brand):
    body, ctype, fname = sk.sets_csv(brand, TODAY)
    df = pd.read_csv(pd.io.common.BytesIO(body))
    assert ctype == "text/csv" and fname == "product_sets_2026-11-28.csv"
    assert set(df.retailer_id) == {"R1", "R2", "N1"}             # sold-out products are in no set
    assert set(df.product_set) >= {"High margin, in stock", "Slow stock, push at break-even"}
    r = sk.propose(brand, TODAY)
    tk = json.loads((brand / "outputs" / "stock" / "tickets.json").read_text(encoding="utf-8"))
    assert r["saved"] == len(tk) and r["dry_run"] and tk[0]["proposal_only"]


def test_no_source_is_the_empty_state(tmp_path):
    b = make_brand(tmp_path / "b", with_stock=False)
    d = sk.stock(b, TODAY)
    assert d["configured"] is False and d["route"] == "none" and d["empty"]["link"] == "#sources"
    (b / "connections.yaml").write_text("stock:\n  route: none\n", encoding="utf-8")
    assert sk.stock(b, TODAY)["configured"] is False
    with pytest.raises(ValueError):
        sk.sets_csv(b, TODAY)


def test_real_brand_has_no_stock_file_so_the_screen_is_empty():
    if not (REAL / "connections.yaml").exists():
        return
    d = sk.stock(REAL)
    assert d["configured"] is False and d["empty"]["link"] == "#sources"
    assert not (REAL / "outputs" / "stock").exists()


# ------------------------------------------------------------------ store readers on fake transports

def test_shopify_reader_pages_and_sums_locations():
    calls = []

    def fake(method, url, headers, body):
        calls.append((url, headers.get("X-Shopify-Access-Token"), body["variables"]["cursor"]))
        if body["variables"]["cursor"] is None:
            return {"data": {"productVariants": {"pageInfo": {"hasNextPage": True, "endCursor": "c1"}, "nodes": [
                {"sku": "A-1", "inventoryQuantity": 9, "inventoryItem": {"tracked": True, "inventoryLevels": {"nodes": [
                    {"quantities": [{"name": "available", "quantity": 4}, {"name": "incoming", "quantity": 10}]},
                    {"quantities": [{"name": "available", "quantity": 5}, {"name": "incoming", "quantity": 0}]}]}}},
                {"sku": "", "inventoryQuantity": 3, "inventoryItem": {"tracked": True}}]}}}
        return {"data": {"productVariants": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [
            {"sku": "B-2", "inventoryQuantity": 2, "inventoryItem": {"tracked": True, "inventoryLevels": {"nodes": []}}},
            {"sku": "C-3", "inventoryQuantity": 7, "inventoryItem": {"tracked": False}}]}}}

    rows = sk.shopify_stock("shop.example.com", "test-token", fake)
    # one row per SKU and location (read_stock adds the places up)
    assert [(r["sku"], r["on_hand"], r["incoming"]) for r in rows] == [("A-1", 4, 10), ("A-1", 5, 0), ("B-2", 2, 0)]
    summed = {}
    for r in rows:
        summed[r["sku"]] = summed.get(r["sku"], 0) + r["on_hand"]
    assert summed == {"A-1": 9, "B-2": 2}
    assert calls[0][0] == "https://shop.example.com/admin/api/2026-10/graphql.json" and calls[1][2] == "c1"


def test_woo_reader_reads_variations_and_keeps_keys_out_of_the_url():
    seen = []

    def fake(method, url, headers, body):
        seen.append(url)
        assert headers["Authorization"].startswith("Basic ")
        if "/variations" in url:
            return [{"sku": "V-1", "manage_stock": True, "stock_quantity": 4}, {"sku": "V-2", "manage_stock": True, "stock_quantity": 0}]
        return [{"id": 7, "type": "variable", "sku": "P-7"}, {"id": 8, "type": "simple", "sku": "S-8", "manage_stock": True, "stock_quantity": 12},
                {"id": 9, "type": "simple", "sku": "S-9", "manage_stock": False, "stock_quantity": None, "stock_status": "instock"}]

    rows = sk.woo_stock("shop.example.com", "key-x", "secret-y", fake)
    assert [(r["sku"], r["on_hand"]) for r in rows] == [("V-1", 4), ("V-2", 0), ("S-8", 12)]
    assert not any("key-x" in u or "secret-y" in u for u in seen)


def test_pull_writes_the_stock_file_with_a_backup(tmp_path):
    b = make_brand(tmp_path / "b")
    (b / "connections.yaml").write_text("store:\n  route: csv_drop\n  domain: shop.example.com\nstock:\n  route: shopify_api\n", encoding="utf-8")
    (b / ".env").write_text("SHOPIFY_ACCESS_TOKEN=test-token\n", encoding="utf-8")

    def fake(method, url, headers, body):
        return {"data": {"productVariants": {"pageInfo": {"hasNextPage": False}, "nodes": [
            {"sku": "R1", "inventoryQuantity": 0, "inventoryItem": {"tracked": True, "inventoryLevels": {"nodes": []}}}]}}}

    r = sk.pull(b, fake)
    assert r["pulled"] and r["skus"] == 1 and r["backup"] == "stock.csv.bak"
    assert sk.read_stock(b / "inputs" / "stock.csv").on_hand.tolist() == [0]
    (b / ".env").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="SHOPIFY_ACCESS_TOKEN"):
        sk.pull(b, fake)


def test_routes_are_in_post_roles_and_connections_accepts_stock(tmp_path):
    from core.connect import connections
    from core.console import access
    for r in ("stock/pull", "stock/propose", "pacing/propose", "pacing/playbook"):
        assert access.POST_ROLES[r][0] == "editor"
    (tmp_path / "connections.yaml").write_text("stock:\n  route: woocommerce_api\n", encoding="utf-8")
    assert connections.load(tmp_path)["stock"]["route"] == "woocommerce_api"
    (tmp_path / "connections.yaml").write_text("stock:\n  route: carrier_pigeon\n", encoding="utf-8")
    with pytest.raises(ValueError):
        connections.load(tmp_path)


def test_memory_knows_stock_words():
    from core.memory.agent_memory import concepts
    assert "stock" in concepts("which ads sell products that are out of stock?")
