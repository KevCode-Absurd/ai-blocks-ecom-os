"""No Meta money on sold-out products (core/connect/meta_catalog.py, core/engine/catalog_stock.py): the nightly reads are
planned only when needed and never repeated after ingest; the page check reads JSON-LD, og tags, microdata and a
disabled Sold out button; the store's stock beats the page, the page beats Meta; money at stake is the last 7 days'
spend; the connector whitelist takes only visibility changes of 1 to 25 products; Hide runs in batches of 25 and is read
back; Show again touches only our own hides; automatic mode is off by default; dry run sends nothing; a stock file can
be uploaded (any column names, CSV or Excel), linked (https only) or read from the store (keys only in .env).
Synthetic brands in tmp_path; the runner, the page fetcher and the file fetcher are fakes: nothing leaves this machine."""

from __future__ import annotations

import base64
import io
import json
import socket
import subprocess
import urllib.request
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from core.act import autonomy, mcp_runner
from core.connect import meta_catalog, meta_mcp
from core.console import api, controls, desk_routes, manager
from core.engine import catalog_stock, stock

TODAY = date(2026, 11, 30)
CAT = "555000111"
CAMP, SINGLE = "9001", "9002"
DAYS = [f"2026-11-{d:02d}" for d in range(23, 30)]


@pytest.fixture(autouse=True)
def no_outside(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("an outside call was made")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)


# ------------------------------------------------------------------ a synthetic brand

def _raw(item: str, args: dict, result: dict) -> dict:
    return {"plan_item": item, "input": args, "result_raw": json.dumps(result)}


def _product(i: int, avail="in stock", vis="published") -> dict:
    return {"product_id": f"7000{i:03d}", "retailer_id": f"SKU-{i}", "name": f"Ring {i}", "url": f"https://shop.example.com/p/{i}",
            "availability": avail, "visibility": vis, "price": "1999.00 INR"}


def _brand(tmp_path: Path, n: int = 4, spend: float = 70.0) -> Path:
    """A catalogue campaign that showed products 1..n for 7 days (spend per product per day = spend / 7)."""
    root = tmp_path / "brand"
    meta = root / "meta"
    meta.mkdir(parents=True)
    pd.DataFrame([{"campaign_id": CAMP, "campaign_name": "Catalogue sales", "product_catalog_id": CAT,
                   "promoted_object": json.dumps({"product_catalog_id": CAT})},
                  {"campaign_id": SINGLE, "campaign_name": "Single ads", "product_catalog_id": "", "promoted_object": ""}]
                 ).to_csv(meta / "campaigns.csv", index=False)
    live = root / "outputs" / "console" / "live_status.json"
    live.parent.mkdir(parents=True)
    live.write_text(json.dumps({"campaigns": [{"id": CAMP}, {"id": SINGLE}], "adsets": [], "ads": [{"id": "8001"}, {"id": "8002"}]}),
                    encoding="utf-8")
    ents = [{"id": "8001", "name": "DPA", "campaign_id": CAMP, "adset_id": "8501", "date_start": d,
             "product_id": f"7000{i:03d}, Ring {i}", "amount_spent": str(spend / 7 * i), "impressions": "100"}
            for d in DAYS for i in range(1, n + 1)]
    args = {"time_range": json.dumps({"since": DAYS[0], "until": DAYS[-1]}),
            "filtering": [{"field": "campaign.id", "operator": "IN", "value": [CAMP]}]}
    snap = _raw("catalog_snapshot", {"entity_id": CAT}, {"data": [_product(i) for i in range(1, n + 1)], "page_info": {}})
    meta_catalog.ingest(root, {"catalog_delivery": [_raw("catalog_delivery", args, {"ad_entities": ents})],
                               "catalog_snapshot": [snap]}, TODAY)
    manager.set_mode(root, "read")
    return root


def _pages(root: Path, verdicts: dict[int, str]) -> None:
    """Cache today's page verdicts (as refresh_pages would) for products by number."""
    html = {"sold_out": '<script type="application/ld+json">{"@type":"Product","offers":{"availability":"https://schema.org/OutOfStock"}}</script>',
            "in_stock": '<script type="application/ld+json">{"@type":"Product","offers":{"availability":"https://schema.org/InStock"}}</script>'}
    urls = {f"https://shop.example.com/p/{i}": html[v] for i, v in verdicts.items()}
    p = root / "outputs" / "stock" / "page_checks.json"
    if p.exists():   # a new day for these pages
        p.write_text(json.dumps({k: v for k, v in json.loads(p.read_text(encoding="utf-8")).items() if k not in urls}), encoding="utf-8")
    catalog_stock.check_pages(root, list(urls), fetch=lambda u: urls[u], today=date.today())


class FakeRunner:
    """Stands in for core.act.mcp_runner: records each call and answers like the connector."""

    def __init__(self, warn: bool = False, fail_at: int | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.vis: dict[str, str] = {}
        self.warn, self.fail_at = warn, fail_at

    @staticmethod
    def find_claude(*a, **k):
        return "claude"

    def run_call(self, tool, args, **kw):
        mcp_runner.check_allowed(tool, args)            # the real whitelist, every call
        self.calls.append((tool, args))
        if tool == "ads_catalog_update_product":
            if self.fail_at is not None and len([c for c in self.calls if c[0] == tool]) == self.fail_at:
                return {"ok": False, "tool": tool, "error": "the tool call failed", "response": None}
            for it in args["items"]:
                self.vis[it["retailer_id"]] = it["visibility"]
            resp = {"success": True, "handles": ["h1"]}
            if self.warn:
                resp["warnings"] = [{"code": "SOURCE_MAY_OVERWRITE", "message": "the feed may overwrite this"}]
            return {"ok": True, "tool": tool, "response": resp}
        if tool == "ads_catalog_list_products":
            ids = [x["retailer_id"]["eq"] for x in json.loads(args["filter"])["or"]]
            return {"ok": True, "tool": tool, "response": {"data": [{"id": "1", "retailer_id": r, "visibility": self.vis.get(r, "published")}
                                                                    for r in ids]}}
        raise AssertionError(tool)


# ------------------------------------------------------------------ the plan: only what is needed

def test_plan_asks_delivery_and_snapshot_once_then_nothing_after_ingest(tmp_path):
    root = tmp_path / "b"
    (root / "meta").mkdir(parents=True)
    pd.DataFrame([{"campaign_id": CAMP, "product_catalog_id": CAT, "promoted_object": ""}]).to_csv(root / "meta" / "campaigns.csv", index=False)
    assert meta_catalog.plan_items(root, "act_123", TODAY) == []          # no live campaign known: nothing at all
    (root / "outputs" / "console").mkdir(parents=True)
    (root / "outputs" / "console" / "live_status.json").write_text(json.dumps({"campaigns": [{"id": CAMP}]}), encoding="utf-8")
    items = meta_catalog.plan_items(root, "act_123", TODAY)
    by = {i["item"]: i for i in items}
    assert set(by) == {"catalog_delivery", "catalog_snapshot"} and all(i["why"] for i in items)
    d = by["catalog_delivery"]["args"]
    assert d["breakdowns"] == ["product_id"] and d["ad_account_id"] == "123" and d["level"] == "ad"
    assert json.loads(d["time_range"]) == {"since": "2026-11-23", "until": "2026-11-29"}
    assert {"field": "campaign.id", "operator": "IN", "value": [CAMP]} in d["filtering"]
    assert by["catalog_snapshot"]["args"]["entity_id"] == CAT and by["catalog_snapshot"]["tool"] == "ads_catalog_list_products"
    assert {i["tool"] for i in items} <= mcp_runner.READ_ONLY_PULL
    # the AI saves the results; the follow-up hop asks for nothing the snapshot already covers
    inc = root / "meta" / "incoming"
    inc.mkdir()
    ents = [{"id": "8001", "campaign_id": CAMP, "adset_id": "1", "date_start": "2026-11-29", "product_id": "7000001, Ring 1",
             "amount_spent": "50", "impressions": "10"}]
    (inc / "catalog_delivery_p1.json").write_text(json.dumps(_raw("catalog_delivery", by["catalog_delivery"]["args"], {"ad_entities": ents})), encoding="utf-8")
    (inc / "catalog_snapshot_p1.json").write_text(json.dumps(_raw("catalog_snapshot", by["catalog_snapshot"]["args"],
                                                                  {"data": [_product(1)], "page_info": {"has_next_page": False}})), encoding="utf-8")
    assert meta_catalog.followup_items(root, "act_123", TODAY) == []
    stats = meta_mcp.ingest(root, today=TODAY)
    assert stats["catalog_delivery"]["rows"] == 1 and stats["catalog_products"]["added"] == 1
    got = pd.read_csv(root / "meta" / "product_delivery_daily.csv", dtype=str)
    assert got.product_id.tolist() == ["7000001"] and got.product_label.tolist() == ["Ring 1"]
    assert meta_catalog.plan_items(root, "act_123", TODAY) == []             # held: no repeat the same day
    assert meta_catalog.followup_items(root, "act_123", TODAY) == []         # read today: no repeat


def test_followup_asks_shown_products_by_retailer_id_or_by_id(tmp_path):
    root = _brand(tmp_path, n=2)
    tomorrow = date(2026, 12, 1)
    inc = root / "meta" / "incoming"
    inc.mkdir()
    ents = [{"id": "8001", "campaign_id": CAMP, "date_start": "2026-11-30", "product_id": pid, "amount_spent": "9"}
            for pid in ("7000001", "7000999")]                           # one known to the snapshot, one new
    (inc / "catalog_delivery_p1.json").write_text(json.dumps(_raw("catalog_delivery", {}, {"ad_entities": ents})), encoding="utf-8")
    items = meta_catalog.followup_items(root, "act_1", tomorrow)
    flt = [json.loads(i["args"]["filter"]) for i in items if "filter" in i["args"]]
    assert flt == [{"or": [{"retailer_id": {"eq": "SKU-1"}}]}]
    assert [i["args"]["entity_id"] for i in items if "filter" not in i["args"]] == ["7000999"]
    assert all(i["item"] == "catalog_lookup" and i["tool"] == "ads_catalog_list_products" for i in items)


def test_hidden_products_are_looked_up_until_read_and_snapshot_is_weekly(tmp_path):
    root = _brand(tmp_path)
    p = root.joinpath(*meta_catalog.HIDDEN_LOG)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"retailer_id": "SKU-9", "catalog_id": CAT, "visibility": "hidden"}) + "\n", encoding="utf-8")
    later = date(2026, 12, 2)
    items = meta_catalog.plan_items(root, "act_1", later)
    hid = [i for i in items if i["item"] == "catalog_products"]
    assert len(hid) == 1 and json.loads(hid[0]["args"]["filter"]) == {"or": [{"retailer_id": {"eq": "SKU-9"}}]}
    assert not any(i["item"] == "catalog_snapshot" for i in items)         # snapshot held from 30 Nov
    assert any(i["item"] == "catalog_snapshot" for i in meta_catalog.plan_items(root, "act_1", date(2026, 12, 7)))


# ------------------------------------------------------------------ the product page

@pytest.mark.parametrize("html, verdict, how", [
    ('<script type="application/ld+json">{"@type":"Product","offers":{"@type":"Offer","availability":"https://schema.org/InStock"}}</script>', "in_stock", "json-ld"),
    ('<script type="application/ld+json">{"@type":"Product","offers":{"availability":"http://schema.org/OutOfStock"}}</script>', "sold_out", "json-ld"),
    ('<script type="application/ld+json">[{"@type":"Product","offers":[{"availability":"SoldOut"},{"availability":"Discontinued"}]}]</script>', "sold_out", "json-ld"),
    ('<script type="application/ld+json">{"offers":[{"availability":"OutOfStock"},{"availability":"InStock"}]}</script>', "in_stock", "json-ld"),
    ('<meta property="og:availability" content="oos" />', "sold_out", "og"),
    ("<meta content='instock' property='og:availability'>", "in_stock", "og"),
    ('<meta property="product:availability" content="out of stock">', "sold_out", "og"),
    ('<link itemprop="availability" href="https://schema.org/OutOfStock">', "sold_out", "microdata"),
    ('<button type="submit" name="add" disabled>  <span>Sold out</span></button>', "sold_out", "button"),
    ('<p>Our sold out favourites are back soon</p><button name="add">Add to cart</button>', None, None),
    ('<script type="application/ld+json">{not json</script>', None, None),
])
def test_page_check_parser(html, verdict, how):
    assert catalog_stock.parse_page(html) == {"verdict": verdict, "how": how}


def test_page_checks_are_https_only_and_cached_per_day(tmp_path):
    seen = []

    def fetch(u):
        seen.append(u)
        return '<meta property="og:availability" content="instock">'
    urls = ["https://shop.example.com/a", "http://shop.example.com/b", "https://127.0.0.1/c", "https://localhost/d"]
    r = catalog_stock.check_pages(tmp_path, urls, fetch=fetch, today=TODAY)
    assert seen == ["https://shop.example.com/a"] and r["read"] == 1
    catalog_stock.check_pages(tmp_path, urls, fetch=fetch, today=TODAY)
    assert len(seen) == 1                                                   # same day: from the cache
    catalog_stock.check_pages(tmp_path, urls, fetch=fetch, today=date(2026, 12, 1))
    assert len(seen) == 2
    c = catalog_stock.page_cache(tmp_path)
    assert c["https://shop.example.com/a"]["verdict"] == "in_stock" and c["http://shop.example.com/b"]["error"]


# ------------------------------------------------------------------ the verdict and the money

def test_verdict_precedence_store_then_page_then_meta():
    page_sold = {"verdict": "sold_out", "how": "og"}
    store = {"SKU-1": 0.0, "SKU-2": 5.0}
    assert catalog_stock.decide("sku-1", store, "Shopify stock", {"verdict": "in_stock"}, "in stock")["source"] == "store"
    v = catalog_stock.decide("SKU-2", store, "x", page_sold, "out of stock")
    assert v["verdict"] == "in_stock" and v["source"] == "store"
    v = catalog_stock.decide("SKU-3", store, "x", page_sold, "in stock")
    assert v["verdict"] == "sold_out" and v["source"] == "page"
    v = catalog_stock.decide("SKU-3", None, None, None, "OUT_OF_STOCK")
    assert v["verdict"] == "sold_out" and v["source"] == "meta"
    assert catalog_stock.decide("SKU-3", None, None, None, "")["verdict"] == "unknown"


def test_money_at_stake_is_seven_days_of_spend_on_sold_out_still_shown(tmp_path):
    root = _brand(tmp_path, n=4, spend=70.0)            # product i spends 70*i over the 7 days
    _pages(root, {1: "sold_out", 2: "sold_out", 3: "in_stock"})
    r = catalog_stock.report(root, TODAY)
    assert [x["retailer_id"] for x in r["hide"]] == ["SKU-2", "SKU-1"]       # biggest spend first
    assert r["count"] == 2 and r["spend_week"] == 210 and r["spend_day"] == 30
    assert {x["source"] for x in r["hide"]} == {"page"} and r["checked"]["meta"] == 1   # product 4: no page, Meta decides
    assert r["stock"]["connected"] is False and r["connect"] and "Connect your stock" in r["note"]
    # Meta already says out of stock, or it is already hidden: nothing to hide
    held = pd.read_csv(root / "meta" / "catalog_products.csv", dtype=str)
    held.loc[held.retailer_id == "SKU-1", "availability"] = "out of stock"
    held.loc[held.retailer_id == "SKU-2", "visibility"] = "hidden"
    held.to_csv(root / "meta" / "catalog_products.csv", index=False)
    assert catalog_stock.report(root, TODAY)["count"] == 0


def test_store_stock_decides_when_connected(tmp_path):
    root = _brand(tmp_path, n=3)
    (root / "inputs").mkdir()
    pd.DataFrame({"sku": ["SKU-1", "SKU-2", "SKU-3"], "on_hand": [0, 4, 0]}).to_csv(root / "inputs" / "stock.csv", index=False)
    _pages(root, {1: "in_stock", 2: "sold_out"})       # the store wins over the page
    r = catalog_stock.report(root, TODAY)
    assert sorted(x["retailer_id"] for x in r["hide"]) == ["SKU-1", "SKU-3"] and {x["source"] for x in r["hide"]} == {"store"}
    assert r["connect"] is None and r["stock"]["connected"]


def test_single_product_ads_to_sold_out_pages(tmp_path):
    root = _brand(tmp_path, n=1)
    pd.DataFrame([{"date_start": d, "ad_id": "8002", "ad_name": "Ring 1 video", "campaign_id": SINGLE, "spend": "100"} for d in DAYS]
                 ).to_csv(root / "meta" / "insights_ad_daily.csv", index=False)
    pd.DataFrame([{"ad_id": "8002", "creative_id": "1", "link_url": "https://shop.example.com/p/77"}]).to_csv(root / "meta" / "creatives.csv", index=False)
    assert "https://shop.example.com/p/77" in catalog_stock.pages_wanted(root, TODAY)
    catalog_stock.check_pages(root, ["https://shop.example.com/p/77"], fetch=lambda u: '<meta property="og:availability" content="oos">',
                              today=date.today())
    r = catalog_stock.report(root, TODAY)
    assert [a["ad_id"] for a in r["ads"]] == ["8002"] and r["ads_spend_week"] == 700 and r["ads"][0]["source"] == "page"


# ------------------------------------------------------------------ the whitelist

def test_whitelist_accepts_only_visibility_changes_of_1_to_25_products():
    ok = {"catalog_id": "123", "items": [{"retailer_id": f"S{i}", "visibility": "hidden"} for i in range(25)]}
    mcp_runner.check_allowed("ads_catalog_update_product", ok)
    mcp_runner.check_allowed("ads_catalog_update_product", {"catalog_id": "123", "items": [{"retailer_id": "S", "visibility": "published"}]})
    bad = [
        {"catalog_id": "123", "items": [{"retailer_id": f"S{i}", "visibility": "hidden"} for i in range(26)]},
        {"catalog_id": "123", "items": []},
        {"catalog_id": "abc", "items": [{"retailer_id": "S", "visibility": "hidden"}]},
        {"catalog_id": "123", "items": [{"retailer_id": "S", "visibility": "deleted"}]},
        {"catalog_id": "123", "items": [{"retailer_id": "S", "visibility": "hidden", "price": "1"}]},
        {"catalog_id": "123", "items": [{"retailer_id": "S", "availability": "out of stock"}]},
        {"catalog_id": "123", "items": [{"retailer_id": 5, "visibility": "hidden"}]},
        {"catalog_id": "123", "items": [{"retailer_id": "S", "visibility": "hidden"}], "hide_ui": True},
        {"catalog_id": "123", "items": json.dumps([{"retailer_id": "S", "visibility": "hidden"}])},
    ]
    for args in bad:
        with pytest.raises(mcp_runner.Refused):
            mcp_runner.check_allowed("ads_catalog_update_product", args)
    mcp_runner.check_allowed("ads_catalog_list_products", {"entity_id": "123", "fields": ["retailer_id", "visibility"],
                                                           "filter": '{"or": []}', "limit": 100})
    for args in ({"entity_id": "x1", "fields": ["retailer_id"]}, {"entity_id": "1", "fields": ["retailer_id"], "limit": 101},
                 {"entity_id": "1", "fields": ["secret"]}, {"entity_id": "1", "fields": [], "catalog_id": "2"}):
        with pytest.raises(mcp_runner.Refused):
            mcp_runner.check_allowed("ads_catalog_list_products", args)
    assert "ads_catalog_list_products" in mcp_runner.READ_ONLY_PULL and "ads_catalog_update_product" not in mcp_runner.READ_ONLY_PULL
    with pytest.raises(mcp_runner.Refused):
        mcp_runner.pull_argv("claude", [{"tool": "ads_catalog_update_product", "args": ok}])


# ------------------------------------------------------------------ hide, read back, show again

def test_hide_runs_in_batches_of_25_and_reads_back(tmp_path):
    root = _brand(tmp_path, n=30)
    _pages(root, {i: "sold_out" for i in range(1, 31)})
    manager.set_mode(root, "publish")
    fake = FakeRunner(warn=True)
    t = catalog_stock.apply(root, {"action": "hide"}, by="owner", runner=fake, wait=True)
    ups = [a for tool, a in fake.calls if tool == "ads_catalog_update_product"]
    assert [len(a["items"]) for a in ups] == [25, 5] and all(a["catalog_id"] == CAT for a in ups)
    assert {i["visibility"] for a in ups for i in a["items"]} == {"hidden"}
    assert any(tool == "ads_catalog_list_products" for tool, _ in fake.calls)
    assert t["status"] == "done" and "checked: 30 of 30" in t["result"] and t["warning"] == "SOURCE_MAY_OVERWRITE"
    assert "SOURCE_MAY_OVERWRITE" in t["result"]
    assert len(meta_catalog.hidden_by_us(root)) == 30
    last = controls.controls(root, 5)[0]
    assert last["ticket_id"] == t["ticket_id"] and last["status"] == "done"
    assert catalog_stock.report(root, TODAY)["count"] == 0          # the read-back marked them hidden in catalog_products.csv


def test_a_failed_batch_stops_and_says_what_was_done(tmp_path):
    root = _brand(tmp_path, n=30)
    _pages(root, {i: "sold_out" for i in range(1, 31)})
    manager.set_mode(root, "publish")
    t = catalog_stock.apply(root, {"action": "hide"}, runner=FakeRunner(fail_at=2), wait=True)
    assert t["status"] == "done" and "stopped" in t["result"] and len(meta_catalog.hidden_by_us(root)) == 25


def test_show_again_touches_only_our_own_hides(tmp_path):
    root = _brand(tmp_path, n=3)
    _pages(root, {1: "sold_out", 2: "sold_out"})
    manager.set_mode(root, "publish")
    fake = FakeRunner()
    catalog_stock.apply(root, {"action": "hide", "retailer_ids": ["SKU-1"]}, runner=fake, wait=True)
    held = pd.read_csv(root / "meta" / "catalog_products.csv", dtype=str)
    held.loc[held.retailer_id == "SKU-3", "visibility"] = "hidden"          # hidden by hand in Commerce Manager
    held.to_csv(root / "meta" / "catalog_products.csv", index=False)
    _pages(root, {1: "in_stock", 2: "in_stock", 3: "in_stock"})
    r = catalog_stock.report(root, TODAY)
    assert [x["retailer_id"] for x in r["restore"]] == ["SKU-1"]
    fake.calls.clear()
    t = catalog_stock.apply(root, {"action": "show"}, runner=fake, wait=True)
    ups = [a for tool, a in fake.calls if tool == "ads_catalog_update_product"]
    assert ups == [{"catalog_id": CAT, "items": [{"retailer_id": "SKU-1", "visibility": "published"}]}] and t["status"] == "done"
    assert meta_catalog.hidden_by_us(root) == {}
    with pytest.raises(ValueError, match="no longer on the list"):
        catalog_stock.apply(root, {"action": "show", "retailer_ids": ["SKU-3"]}, runner=fake, wait=True)


def test_dry_run_sends_nothing(tmp_path):
    root = _brand(tmp_path, n=2)
    _pages(root, {1: "sold_out"})

    class Boom(FakeRunner):
        def run_call(self, *a, **k):
            raise AssertionError("a Meta call in dry run")
    t = catalog_stock.apply(root, {"action": "hide"}, runner=Boom(), wait=True)
    assert t["status"] == "dry_run" and "would hide 1 product" in t["result"]
    assert (root / "outputs" / "act" / "dry_run" / f"{t['ticket_id']}.json").exists()
    assert not root.joinpath(*meta_catalog.HIDDEN_LOG).exists()
    manager.set_mode(root, "draft")
    with pytest.raises(ValueError, match="Publish"):
        catalog_stock.apply(root, {"action": "hide"}, runner=Boom())


def test_auto_is_off_by_default_and_runs_at_night_only_when_on(tmp_path):
    root = _brand(tmp_path, n=2)
    _pages(root, {1: "sold_out"})
    assert catalog_stock.report(root, TODAY)["auto"] == {"on": False, "label": "Do this every night by itself"}

    class Boom(FakeRunner):
        def run_call(self, *a, **k):
            raise AssertionError("no change while auto is off")
    assert catalog_stock.auto_run(root, runner=Boom()) == {"auto": False}
    assert autonomy.DEFAULT_LIMITS["catalog_visibility"]["max_per_day"] == 2
    catalog_stock.set_auto(root, True)
    assert catalog_stock.auto_on(root)
    manager.set_mode(root, "publish")
    fake = FakeRunner()
    out = catalog_stock.auto_run(root, runner=fake, today=TODAY)
    assert out["tickets"][0]["status"] == "done" and "SKU-1" in meta_catalog.hidden_by_us(root)
    con = api._ro(root)
    try:
        n = con.execute("SELECT count(*) FROM decision_ledger WHERE event_type='approved' AND actor='autonomy'").fetchone()[0]
    finally:
        con.close()
    assert n == 1
    catalog_stock.set_auto(root, False)
    assert not catalog_stock.auto_on(root)


def test_nightly_checks_only_needed_pages_and_skips_brands_without_catalogue(tmp_path):
    empty = tmp_path / "none"
    empty.mkdir()
    assert catalog_stock.nightly(empty, page_fetch=lambda u: 1 / 0) == {}
    root = _brand(tmp_path, n=3)
    (root / "inputs").mkdir()
    pd.DataFrame({"sku": ["SKU-1"], "on_hand": [0]}).to_csv(root / "inputs" / "stock.csv", index=False)
    seen = []
    out = catalog_stock.nightly(root, page_fetch=lambda u: seen.append(u) or "<html></html>")
    assert sorted(seen) == ["https://shop.example.com/p/2", "https://shop.example.com/p/3"]   # SKU-1 is in the stock file
    assert out["auto"] == {"auto": False}


# ------------------------------------------------------------------ the lever

def test_lever_for_a_catalogue_campaign_only(tmp_path):
    root = _brand(tmp_path, n=3, spend=70.0)
    _pages(root, {2: "sold_out", 3: "sold_out"})
    lv = catalog_stock.levers_for(root, CAMP)
    assert len(lv) == 1 and lv[0]["kind"] == "catalog_hide" and lv[0]["target_id"] == CAT
    assert lv[0]["verb"] == "Hide 2 sold-out products in the catalogue (₹350/week of spend)"
    assert lv[0]["auto"]["on"] is False and lv[0]["default_on"] and sorted(lv[0]["retailer_ids"]) == ["SKU-2", "SKU-3"]
    assert catalog_stock.levers_for(root, SINGLE) == []
    from core.console import levers
    assert {"catalog_hide", "catalog_show"} <= set(levers.KINDS)


# ------------------------------------------------------------------ connecting stock from the block

def test_upload_maps_any_column_names_csv_and_excel(tmp_path):
    root = tmp_path / "b"
    root.mkdir()
    csv = "Variant SKU;Available;Brand\nSKU-1;0;x\nSKU-2;7;x\n".encode()
    r = catalog_stock.upload(root, {"name": "stock.csv", "data": base64.b64encode(csv).decode()})
    assert r["saved"] and r["skus"] == 2 and r["sold_out"] == 1 and r["columns"]["sku"] == "variant_sku"
    assert r["columns"]["on_hand"] == "available"
    got = stock.read_stock(root / "inputs" / "stock.csv")
    assert dict(zip(got.sku, got.on_hand)) == {"SKU-1": 0, "SKU-2": 7}
    assert stock.source(root)["route"] == "csv"
    buf = io.BytesIO()
    pd.DataFrame({"Item SKU": ["A-1", "A-2"], "Qty": [3, 0]}).to_excel(buf, index=False)
    r = catalog_stock.upload(root, {"name": "stock.xlsx", "data": "data:application/octet-stream;base64," + base64.b64encode(buf.getvalue()).decode()})
    assert r["skus"] == 2 and r["sold_out"] == 1 and r["backup"] == "stock.csv.bak"
    with pytest.raises(ValueError, match="no stock column"):
        catalog_stock.upload(root, {"name": "x.csv", "data": base64.b64encode(b"sku,colour\nA,red\n").decode()})
    with pytest.raises(ValueError, match="pick it again"):
        catalog_stock.upload(root, {"name": "x.csv", "data": "not base64!!"})


def test_link_is_https_only_and_read_again_by_the_nightly_pull(tmp_path):
    root = tmp_path / "b"
    root.mkdir()
    for bad in ("http://example.com/s.csv", "https://127.0.0.1/s.csv", "ftp://x.com/a", "https://localhost/a.csv"):
        with pytest.raises(ValueError, match="url"):
            catalog_stock.link(root, {"url": bad}, fetch=lambda u: b"")
    asked = []
    sheet = "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345/edit#gid=42"
    r = catalog_stock.link(root, {"url": sheet}, fetch=lambda u: asked.append(u) or b"sku,stock\nS1,0\nS2,3\n")
    assert asked == ["https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345/export?format=csv&gid=42"]
    assert r["route"] == "csv_url" and r["skus"] == 2 and (root / "inputs" / "stock.csv").exists()
    src = stock.source(root)
    assert src["route"] == "csv_url" and src["url"] == asked[0]
    p = stock.pull(root, fetch=lambda u: b"SKU,Quantity\nS1,5\n")
    assert p["pulled"] and p["skus"] == 1
    assert stock.source_info(root, set())["route"] == "link"
    with pytest.raises(ValueError, match="not a CSV"):
        stock.table_from_bytes(b"<!doctype html><html>sign in</html>")


def test_store_connect_keeps_keys_out_of_the_page(tmp_path):
    root = tmp_path / "b"
    root.mkdir()
    with pytest.raises(ValueError, match=".env"):
        catalog_stock.store(root, {"route": "shopify_api", "domain": "x.myshopify.com", "token": "shpat_secret"})
    r = catalog_stock.store(root, {"route": "shopify_api", "domain": "x.myshopify.com"})
    assert r["saved"] and [k["name"] for k in r["env"]] == ["SHOPIFY_ACCESS_TOKEN"] and r["env"][0]["set"] is False
    text = (root / "connections.yaml").read_text(encoding="utf-8")
    assert "shopify_api" in text and "x.myshopify.com" in text and "shpat" not in text
    with pytest.raises(ValueError):
        catalog_stock.store(root, {"route": "csv"})


def test_routes_are_owner_only_writes():
    desk_routes.load()
    assert "desk/catalog-stock" in desk_routes.GET
    for p in ("apply", "auto", "check", "upload", "link", "store"):
        r = desk_routes.POST[f"desk/catalog-stock/{p}"]
        assert r["role"] == "owner" and r["write"] is True


def test_levers_list_and_apply_the_catalogue_lever_in_dry_run(tmp_path, monkeypatch):
    from core.console import insights, levers
    from core.test.test_desk_levers import CID, _root
    root = _root(tmp_path / "w", {"min_roas": 1.5})
    ents = [{"id": "8001", "campaign_id": CID, "adset_id": "1", "date_start": d, "product_id": "7000001", "amount_spent": "10"}
            for d in DAYS]
    meta_catalog.ingest(root, {"catalog_delivery": [_raw("catalog_delivery", {"time_range": json.dumps({"since": DAYS[0], "until": DAYS[-1]})},
                                                         {"ad_entities": ents})],
                               "catalog_snapshot": [_raw("catalog_snapshot", {"entity_id": CAT}, {"data": [_product(1)]})]}, TODAY)
    _pages(root, {1: "sold_out"})
    insights.clear_cache()
    d = levers.for_campaign(root, CID)
    lv = d["levers"][0]
    assert lv["kind"] == "catalog_hide" and lv["spend_week_inr"] == 70 and "₹70/week" in lv["verb"]
    r = levers.apply(root, {"campaign_id": CID, "levers": [{"id": lv["id"], "kind": lv["kind"], "target_id": lv["target_id"],
                                                            "level": lv["level"]}]})
    res = r["results"][0]
    assert res["ok"] and res["status"] == "dry_run" and res["ticket_id"].startswith("CS-")
    assert not root.joinpath(*meta_catalog.HIDDEN_LOG).exists()
