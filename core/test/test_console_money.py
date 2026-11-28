"""Who can see costs and profit (core/console/access.py money_visible_to / see_money, enforced in core/console/serve.py).

scrub() takes money keys out at any depth and keeps the ad metrics; with the default (everyone) nothing changes; a person
below the setting, or switched off one by one, gets no cost or profit key from any JSON answer, 403 on the money screens,
the money POSTs and money tables in Data, and no money columns in the other tables; owners and this computer always see
everything. Tmp brands only: the API functions are stubbed with payloads shaped like the real ones."""

from __future__ import annotations

import json

import pytest

from core.console import access, api, controls
from core.test.test_console_access import _call, _people, _server

MONEY = {"cogs", "unit_cost", "unit_cogs", "gross_profit", "gp", "gp_rate", "profit", "profit_after_ads", "profit_roas",
         "poas", "margin_tier", "gross_margin_pct", "margins", "breakeven_roas", "be", "gp_at_stake", "waiting_gp_at_stake",
         "hedges", "gold", "exposure", "losses", "share_of_cogs", "order_costs", "returns_loss"}
KEEP = {"spend", "revenue", "roas", "purchases", "cpa", "cpm", "cpc", "ctr", "aov", "cost_per_atc", "cost_per_lpv",
        "marginal_roas", "cost_usd", "store_revenue", "store_orders", "verdict", "golden"}

TODAY = {"from": "2026-11-01", "to": "2026-11-27", "breakeven_roas": 5.82,
         "kpis": {"spend": 1084521.0, "revenue": 3591416.0, "roas": 3.31, "purchases": 125.0, "cpa": 8676.0, "cpm": 41.0,
                  "cpc": 1.1, "aov": 28731.0, "gross_profit": 819025.0, "profit_after_ads": -265496.0, "profit_roas": 0.76},
         "change": {"spend": 0.2, "roas": 0.24, "gross_profit": 0.69, "profit_after_ads": 0.34},
         "series": [{"date": "2026-11-01", "spend": 55698.0, "revenue": 94262.0, "gross_profit": 20862.0, "roas": 1.69,
                     "store_revenue": 203469.0, "store_orders": 9.0}],
         "store": {"revenue": 8505839.0, "orders": 241, "gross_profit": 1900000.0, "mer": 7.84, "change": {"gross_profit": 0.1}},
         "waiting_gp_at_stake": 42000}
PROFIT = {"breakeven_roas": 5.82, "margin_tier": "POAS_EXACT", "gp_rate": 0.2291,
          "totals": {"spend": 1.0, "roas": 3.31, "gross_profit": 2.0, "profit_after_ads": -1.0},
          "campaigns": [{"campaign_id": "1", "spend": 425780.0, "roas": 3.22, "cost_per_atc": 554.0, "gross_profit": 293270.0,
                         "profit_after_ads": -132510.0, "daily": [{"date": "2026-11-01", "spend": 1.0, "profit": -25397.0}]}]}
ADS = {"breakeven_roas": 5.82, "poas": True,
       "rows": [{"id": "a1", "name": "Ad", "spend": 900.0, "roas": 2.1, "ctr": 0.012, "cpm": 40.0, "poas": 0.44, "cost_usd": 0.02}]}
ACTIONS = {"dry_run": True, "items": [{"ticket_id": "T-1", "status": "waiting", "gp_at_stake": 12000, "revenue_at_stake": 50000,
                                       "spend": 3000, "why": "below the bar"}]}
LOG = {"items": [{"kind": "cost_edit", "title": "SKU S1 cost 6,000 to 6,500"}, {"kind": "run", "title": "daily run"}],
       "counts": {"cost_edit": 1, "run": 1}}


def keys(x) -> set[str]:
    out: set[str] = set()
    if isinstance(x, dict):
        for k, v in x.items():
            out.add(str(k))
            out |= keys(v)
    elif isinstance(x, list):
        for v in x:
            out |= keys(v)
    return out


@pytest.fixture
def brand(tmp_path, monkeypatch):
    monkeypatch.setattr("core.knowledge.embed.api_key", lambda *a, **k: None)
    root = tmp_path / "clients" / "brand-x"
    (root / "memory").mkdir(parents=True)
    monkeypatch.setattr(api, "today", lambda r, a=None, b=None: json.loads(json.dumps(TODAY)))
    monkeypatch.setattr(api, "profit", lambda r, a=None, b=None, c="all": json.loads(json.dumps(PROFIT)))
    monkeypatch.setattr(api, "brand", lambda r: {"id": "brand-x", "name": "X", "breakeven_roas": 5.82, "margin_tier": "POAS_EXACT"})
    monkeypatch.setattr(api, "actions", lambda r: json.loads(json.dumps(ACTIONS)))
    monkeypatch.setattr(api, "costs", lambda r, q="": {"skus": [{"sku": "S1", "unit_cost": 6000}], "margins": [], "losses": []})
    monkeypatch.setattr(controls, "ads", lambda r: json.loads(json.dumps(ADS)))
    monkeypatch.setattr("core.console.signals.log", lambda r, **q: json.loads(json.dumps(LOG)), raising=False)
    return root


def _warehouse(root):
    import duckdb
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    con.execute("CREATE TABLE orders_enriched (order_id VARCHAR, order_date DATE, net_revenue DOUBLE, unit_cogs DOUBLE, "
                "gross_profit DOUBLE, order_costs DOUBLE)")
    con.execute("INSERT INTO orders_enriched VALUES ('A', '2026-11-01', 10300, 6000, 3000, 250)")
    con.execute("CREATE TABLE sku_cogs_master (sku VARCHAR, unit_cogs DOUBLE)")
    con.execute("INSERT INTO sku_cogs_master VALUES ('S1', 6000)")
    con.close()


# ------------------------------------------------------------------ scrub
def test_scrub_takes_money_out_at_any_depth_and_keeps_ad_metrics():
    payload = {"a": [{"b": {"c": [{k: 1 for k in MONEY | KEEP}]}}], **{k: 2 for k in MONEY | KEEP}}
    out = access.scrub(payload)
    got = keys(out)
    assert not (got & MONEY), got & MONEY
    assert KEEP <= got and out["money_hidden"] is True
    assert out["a"][0]["b"]["c"][0]["spend"] == 1
    assert access.scrub([{"profit": 1, "spend": 2}]) == [{"spend": 2}]          # a list at the top
    assert access.scrub(LOG)["items"] == [{"kind": "run", "title": "daily run"}]  # a cost edit's words carry its numbers
    assert payload["gross_profit"] == 2                                           # a copy: the original is untouched
    for k in ("marginal_roas", "cost_per_purchase", "cost_usd", "golden_passed", "net_roas_change", "budget"):
        assert not access.is_money_key(k), k
    for k in ("breakeven_roas", "share_of_breakeven", "min_roas_x_breakeven", "gp_per_day_now", "product_gp", "shipping_cost",
              "hedged_vs_unhedged", "net_profit_effect", "margin_tier", "POAS_EXACT", "silver"):
        assert access.is_money_key(k), k


def test_who_sees_money_setting_and_override(brand):
    d = access.load(brand)
    assert d["money_visible_to"] == "viewer"                                     # default: everyone, as before
    me = {"email": "v@b.test", "role": "viewer", "via": "header"}
    assert access.sees_money(brand, me, d)
    d["money_visible_to"] = "guide"
    d["people"] = [{"email": "v@b.test", "role": "viewer"}, {"email": "e@b.test", "role": "editor", "see_money": True},
                   {"email": "g@b.test", "role": "guide", "see_money": False}, {"email": "o@b.test", "role": "owner", "see_money": False}]
    assert not access.sees_money(brand, me, d)
    assert access.sees_money(brand, {"email": "e@b.test", "role": "editor"}, d)      # the person's own switch wins
    assert not access.sees_money(brand, {"email": "g@b.test", "role": "guide"}, d)
    assert access.sees_money(brand, {"email": "o@b.test", "role": "owner"}, d)       # owners always see
    assert access.sees_money(brand, {"email": "owner", "role": "owner", "via": "this computer"}, d)
    assert not access.sees_money(brand, {"email": None, "role": None}, d)
    access.save(brand, d)
    again = access.load(brand)
    assert again["money_visible_to"] == "guide" and [p.get("see_money") for p in again["people"]] == [None, True, False, False]
    (brand / "people.yaml").write_text("money_visible_to: editr\npeople: []\n", encoding="utf-8")
    assert access.load(brand)["money_visible_to"] == "owner"                     # a typo hides money, never shows it


# ------------------------------------------------------------------ the server
GETS = ("/api/today", "/api/ads", "/api/actions", "/api/brand", "/api/log")


def test_default_unchanged_everyone_sees_money(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    try:
        k = _people(brand, srv, ("viewer", "owner"))
        hdr = {"X-Console-Key": k["viewer"]}
        s, d, _ = _call(srv, "GET", "/api/today", None, hdr)
        assert s == 200 and d == TODAY
        s, d, _ = _call(srv, "GET", "/api/profit", None, hdr)
        assert s == 200 and d["campaigns"][0]["profit_after_ads"] == -132510.0
        assert _call(srv, "GET", "/api/me", None, hdr)[1]["see_money"] is True
    finally:
        srv.shutdown()


def test_hidden_money_is_scrubbed_blocked_and_refused(brand, monkeypatch):
    srv = _server(brand, monkeypatch, stub=False)
    monkeypatch.setattr(api, "edit_sku_cost", lambda *a, **k: {"ok": True})
    try:
        k = _people(brand, srv)
        own = {"X-Console-Key": k["owner"]}
        s, d, _ = _call(srv, "POST", "/api/people/settings", {"money_visible_to": "owner"}, own)
        assert s == 200 and d["money_visible_to"] == "owner" and d["money_label"] == "Owners only"
        assert _call(srv, "POST", "/api/people/settings", {"money_visible_to": "boss"}, own)[0] == 400
        for role in ("viewer", "editor", "guide"):
            hdr = {"X-Console-Key": k[role]}
            me = _call(srv, "GET", "/api/me", None, hdr)[1]
            assert me["see_money"] is False and me["role"] == role
            for path in GETS:
                s, d, _ = _call(srv, "GET", path, None, hdr)
                assert s == 200, (role, path, d)
                assert d["money_hidden"] is True and not (keys(d) & MONEY), (role, path, keys(d) & MONEY)
            t = _call(srv, "GET", "/api/today", None, hdr)[1]
            assert t["kpis"]["spend"] == 1084521.0 and t["kpis"]["roas"] == 3.31 and t["kpis"]["cpa"] == 8676.0
            assert t["series"][0]["revenue"] == 94262.0 and t["store"]["mer"] == 7.84
            assert _call(srv, "GET", "/api/ads", None, hdr)[1]["rows"][0]["ctr"] == 0.012
            assert [x["kind"] for x in _call(srv, "GET", "/api/log", None, hdr)[1]["items"]] == ["run"]
            for path in ("/api/profit", "/api/costs", "/api/inputs", "/api/capi", "/api/capi/guide", "/api/goals", "/api/goals/report",
                         "/api/versions/scorecard"):
                s, d, _ = _call(srv, "GET", path, None, hdr)
                assert s == 403 and d["needs"] == "money" and "hidden by the owner" in d["error"], (role, path, s)
            for route in ("costs/sku", "costs/assumption", "costs/post_purchase", "inputs/hedge", "capi/dry_run", "goals/set", "goals/test"):
                s, d, _ = _call(srv, "POST", "/api/" + route, {"sku": "S1", "unit_cost": 1}, hdr)
                assert s == 403, (role, route, s)
                if access.allowed(role, access.needed(route, {})):
                    assert d["needs"] == "money", (role, route, d)
        # the owner, by link and from this computer: everything, as before
        for hdr in (own, {}):
            s, d, _ = _call(srv, "GET", "/api/today", None, hdr)
            assert s == 200 and d == TODAY
            assert _call(srv, "GET", "/api/profit", None, hdr)[0] == 200
            assert _call(srv, "GET", "/api/costs", None, hdr)[1]["skus"][0]["unit_cost"] == 6000
            assert _call(srv, "POST", "/api/costs/sku", {"sku": "S1", "unit_cost": 1}, hdr)[0] == 200
        # one person switched back on, then off again with the setting at everyone
        assert _call(srv, "POST", "/api/people/money", {"email": "editor.person@brand.test", "see_money": True}, own)[0] == 200
        ed = {"X-Console-Key": k["editor"]}
        assert _call(srv, "GET", "/api/today", None, ed)[1] == TODAY
        assert _call(srv, "POST", "/api/costs/sku", {"sku": "S1", "unit_cost": 1}, ed)[0] == 200
        assert _call(srv, "POST", "/api/people/settings", {"money_visible_to": "viewer"}, own)[0] == 200
        s, d, _ = _call(srv, "POST", "/api/people/money", {"email": "viewer.person@brand.test", "see_money": False}, own)
        assert s == 200 and next(p for p in d["people"] if p["role"] == "viewer")["sees_money"] is False
        assert "gross_profit" not in keys(_call(srv, "GET", "/api/today", None, {"X-Console-Key": k["viewer"]})[1])
        assert _call(srv, "GET", "/api/today", None, {"X-Console-Key": k["guide"]})[1] == TODAY
        assert _call(srv, "POST", "/api/people/money", {"email": "viewer.person@brand.test", "see_money": "yes"}, own)[0] == 400
        assert _call(srv, "POST", "/api/people/money", {"email": "viewer.person@brand.test"}, ed)[0] == 403   # owner only
        s, d, _ = _call(srv, "POST", "/api/people/money", {"email": "viewer.person@brand.test", "see_money": None}, own)
        assert next(p for p in d["people"] if p["role"] == "viewer")["see_money_override"] is None
    finally:
        srv.shutdown()


def test_data_screen_without_money(brand, monkeypatch):
    _warehouse(brand)
    srv = _server(brand, monkeypatch, stub=False)
    try:
        k = _people(brand, srv, ("viewer", "owner"), money_visible_to="editor")
        hdr = {"X-Console-Key": k["viewer"]}
        s, d, _ = _call(srv, "GET", "/api/data", None, hdr)
        assert s == 200 and [t["id"] for t in d["tables"]] == ["main.orders_enriched"]
        s, d, _ = _call(srv, "GET", "/api/data/table?name=main.orders_enriched", None, hdr)
        assert s == 200 and [c["name"] for c in d["columns"]] == ["order_id", "order_date", "net_revenue"]
        assert d["rows"][0][:1] == ["A"] and len(d["rows"][0]) == 3
        for q in ("name=main.sku_cogs_master", "name=main.orders_enriched&col=unit_cogs&q=6000",
                  "name=main.orders_enriched&sort=gross_profit"):
            s, d, _ = _call(srv, "GET", "/api/data/table?" + q, None, hdr)
            assert s == 403 and d["needs"] == "money", q
            assert _call(srv, "GET", "/api/data/csv?" + q, None, hdr)[0] == 403
        s, body, _ = _call(srv, "GET", "/api/data/csv?name=main.orders_enriched", None, hdr)
        assert s == 200 and "unit_cogs" not in str(body) and "gross_profit" not in str(body) and "net_revenue" in str(body)
        s, d, _ = _call(srv, "GET", "/api/data/table?name=main.sku_cogs_master", None, {"X-Console-Key": k["owner"]})
        assert s == 200 and d["rows"] == [["S1", 6000.0]]
        assert len(_call(srv, "GET", "/api/data", None, {})[1]["tables"]) == 2
    finally:
        srv.shutdown()
