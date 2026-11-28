"""Profit to Meta (core/capi/send.py, core/console/capi_screen.py): the master switch is off by default and an off
switch sends nothing even when the always-on tick runs; on, a fake transport sees correct batched payloads (hashed
customer data only, never Purchase), dedupe by event_id across runs, the watermark, retries with backoff, the gates
refuse the switch while keys are missing, and the switch route is owner-only. Never calls Meta: every send goes
through an injected transport, on a tmp brand."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
import yaml

from core.capi import send
from core.console import access

NOW = datetime(2026, 11, 27, 6, 30, tzinfo=timezone.utc)          # 12:00 in India
DATASET, TOKEN = "123456789012345", "fake_capi_token_for_tests"
EMAIL = "Buyer.One@Example.com"
HEAD = "order_id,line_id,customer_id,order_ts,sku,product_name,product_group,product_type,quantity,price,discount,payment_mode,status,returned,refund,customer_email\n"


def _line(oid, day, cust="c1", status="completed", pay="prepaid", email="", price=11300, sku="SKU-1"):
    return f"{oid},1,{cust},2026-11-{day:02d} 10:00:00,{sku},Gold Ring,Gold,Ring,1,{price},0,{pay},{status},False,0,{email}\n"


@pytest.fixture
def brand(tmp_path, monkeypatch):
    monkeypatch.setattr(send, "http_post", lambda *a, **k: pytest.fail("the real transport must never be called"))
    root = tmp_path / "clients" / "brand-t"
    (root / "inputs").mkdir(parents=True)
    (root / "brand_brain.json").write_text(json.dumps({"identity": {"currency": "INR"}}), encoding="utf-8")
    (root / "inputs" / "cost_assumptions.csv").write_text(
        "key,value\ntax_pct_included_in_price,13\nshipping_per_order,100\npackaging_per_order,0\ngateway_fee_pct_prepaid,2\n"
        "returns_on,0\ncod_rto_on,1\nrto_rate_of_cod_pct,10\nrto_cost_per_rto_order,200\n", encoding="utf-8")
    (root / "inputs" / "sku_cogs.csv").write_text("sku,unit_cogs\nSKU-1,6000\n", encoding="utf-8")
    (root / "inputs" / "order_lines.csv").write_text(
        HEAD + _line("1001", 25, "c1", email=EMAIL) + _line("1002", 26, "c2") + _line("1003", 26, "c1", pay="cod")
        + _line("1004", 26, "c3", status="cancelled") + _line("0999", 10, "c4"), encoding="utf-8")
    return root


def _keys(root, test_code=False):
    (root / ".env").write_text(f"META_DATASET_ID={DATASET}\nMETA_CAPI_TOKEN={TOKEN}\n" + ("META_TEST_EVENT_CODE=TEST123\n" if test_code else ""),
                               encoding="utf-8")


def _on(root, route="batch"):
    (root / "tuning.yaml").write_text(yaml.safe_dump({"capi": {"send": True, "route": route}}), encoding="utf-8")


class Fake:
    def __init__(self, answers=None):
        self.calls, self.answers = [], list(answers or [])

    def __call__(self, url, body):
        self.calls.append((url, json.loads(json.dumps(body))))
        if self.answers:
            a = self.answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        return 200, {"events_received": len(body["data"]), "fbtrace_id": "trace1"}


def _files_text(root):
    return "".join(p.read_text(encoding="utf-8") for p in (root / "outputs").rglob("*") if p.is_file() and p.suffix in (".json", ".jsonl"))


# ------------------------------------------------------------------ off by default
def test_off_by_default_and_the_tick_sends_nothing(brand):
    _keys(brand)
    assert send.settings(brand) == {"send": False, "route": "batch"}
    fake = Fake()
    assert send.run(brand, transport=fake, now=NOW) == {"sent": 0, "skipped": "off"}
    from core.alwayson import __main__ as cli   # the real tick, with the real (failing) transport patched in
    out = cli.tick(brand)
    assert out["capi"] == {"sent": 0, "skipped": "off"}
    assert fake.calls == [] and not (brand / "outputs" / "capi" / "sent.jsonl").exists()


def test_worker_route_sends_nothing_from_here(brand):
    _keys(brand)
    _on(brand, route="worker")
    fake = Fake()
    assert send.run(brand, transport=fake, now=NOW)["sent"] == 0 and fake.calls == []


# ------------------------------------------------------------------ on: payloads, dedupe, watermark
def test_on_sends_correct_batched_payloads_hashed_only(brand):
    _keys(brand)
    _on(brand)
    fake = Fake()
    r = send.run(brand, transport=fake, now=NOW)
    assert r["sent"] == 5 and r["orders"] == 3 and len(fake.calls) == 1          # 3 paid orders, 2 first orders; cancelled and old ones out
    url, body = fake.calls[0]
    assert url == f"https://graph.facebook.com/{send.API_VERSION}/{DATASET}/events"
    assert body["access_token"] == TOKEN and "test_event_code" not in body
    names = sorted(e["event_name"] for e in body["data"])
    assert names == ["AIB_GrossProfit"] * 3 + ["AIB_GrossProfit_NewCustomer"] * 2 and "Purchase" not in names
    ev = {e["event_id"]: e for e in body["data"]}
    one = ev["aib_gp_1001"]
    assert one["user_data"]["em"] == [send.capi.sha(EMAIL.strip().lower())] and EMAIL not in json.dumps(body)
    assert one["action_source"] == "other"                 # a store export has no browser data for a website event
    # value: 11300 incl 13% tax -> 10000 net - 6000 cost - 100 shipping - 2% gateway (226) = 3674
    assert one["custom_data"]["value"] == pytest.approx(3674.0) and one["custom_data"]["margin_tier"] == "POAS_EXACT"
    assert ev["aib_gp_1003"]["custom_data"]["value"] == pytest.approx(10000 - 6000 - 100 - 0.1 * 200)   # COD: RTO, no gateway
    rows = [json.loads(x) for x in (brand / "outputs/capi/sent.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {x["event_id"] for x in rows} == set(ev) and all("user_data" not in x for x in rows)
    text = _files_text(brand)
    assert TOKEN not in text and EMAIL.lower() not in text.lower()


def test_dedupe_across_runs_and_watermark(brand):
    _keys(brand)
    _on(brand)
    fake = Fake()
    send.run(brand, transport=fake, now=NOW)
    r2 = send.run(brand, transport=fake, now=NOW)
    assert len(fake.calls) == 1 and r2["sent"] == 0 and r2["already_sent"] == 3   # 1001 is before the watermark now; 1002 and 1003 are in the sent log
    assert send.state(brand)["watermark"].startswith("2026-11-26")
    with open(brand / "inputs/order_lines.csv", "a", encoding="utf-8") as f:   # a new paid order, and one dated before the watermark
        f.write(_line("1005", 27, "c5") + _line("1006", 24, "c6"))
    r3 = send.run(brand, transport=fake, now=NOW)
    assert len(fake.calls) == 2 and r3["sent"] == 2
    assert {e["event_id"] for e in fake.calls[1][1]["data"]} == {"aib_gp_1005", "aib_gpnc_1005"}
    assert send.state(brand)["watermark"].startswith("2026-11-27")


def test_batches_of_max_size(brand, monkeypatch):
    _keys(brand)
    _on(brand)
    monkeypatch.setattr(send, "MAX_BATCH", 2)
    fake = Fake()
    r = send.run(brand, transport=fake, now=NOW)
    assert [len(c[1]["data"]) for c in fake.calls] == [2, 2, 1] and r["batches"] == 3 and r["sent"] == 5


def test_retry_with_backoff_then_success(brand):
    _keys(brand)
    _on(brand)
    waits = []
    fake = Fake([(500, {"error": {"message": "busy"}}), ConnectionError("reset"), (200, {"events_received": 5})])
    r = send.run(brand, transport=fake, now=NOW, sleep=waits.append)
    assert r["sent"] == 5 and len(fake.calls) == 3 and waits == [2, 8]


def test_client_error_is_not_retried_and_keeps_the_watermark(brand):
    _keys(brand)
    _on(brand)
    waits = []
    fake = Fake([(400, {"error": {"message": "Invalid parameter", "fbtrace_id": "x"}})])
    r = send.run(brand, transport=fake, now=NOW, sleep=waits.append)
    assert r["sent"] == 0 and r["failed"] == 5 and len(fake.calls) == 1 and waits == []
    assert "watermark" not in send.state(brand) and not (brand / "outputs/capi/sent.jsonl").exists()
    err = [json.loads(x) for x in (brand / "outputs/capi/errors.jsonl").read_text(encoding="utf-8").splitlines()]
    assert err[-1]["status"] == 400 and "Invalid parameter" in err[-1]["error"]
    r2 = send.run(brand, transport=Fake(), now=NOW)        # the next tick sends them
    assert r2["sent"] == 5


def test_metered_as_a_tool_call(brand):
    _keys(brand)
    _on(brand)
    send.run(brand, transport=Fake(), now=NOW)
    runs = list((brand / "outputs" / "traces").rglob("*.json"))
    text = "".join(p.read_text(encoding="utf-8") for p in runs)
    assert "Meta Conversions API: profit events" in text and "capi_send" in text and TOKEN not in text


def test_bad_events_are_refused():
    ok = {"event_name": "AIB_GrossProfit", "event_id": "aib_gp_1", "action_source": "website", "user_data": {"em": ["a" * 64]},
          "custom_data": {"value": 10, "revenue": 100}}
    assert send.check_event(ok) is None
    assert "Purchase" in send.check_event({**ok, "event_name": "Purchase"})
    assert send.check_event({**ok, "custom_data": {"value": -1, "revenue": 100}})
    assert send.check_event({**ok, "custom_data": {"value": float("nan"), "revenue": 100}})
    assert send.check_event({**ok, "user_data": {"em": ["buyer@example.com"]}})        # raw email never goes out


# ------------------------------------------------------------------ gates and the switch
def test_gates_refuse_the_switch_while_keys_are_missing(brand):
    send.run_gate_dry_run(brand, now=NOW)
    g = send.gates(brand, now=NOW)
    assert not g["ready"] and [x["id"] for x in g["items"] if not x["ok"]] == ["keys", "test_event"]
    with pytest.raises(ValueError, match=r"\.env"):
        send.set_switch(brand, True, "owner@brand.test", now=NOW)
    assert send.settings(brand)["send"] is False
    with pytest.raises(ValueError, match="META_DATASET_ID"):
        send.test_send(brand, "owner@brand.test", code="TEST123", transport=Fake(), now=NOW)
    _on(brand)                                              # even forced on in the file, no keys = nothing sent
    fake = Fake()
    assert "missing" in send.run(brand, transport=fake, now=NOW)["error"] and fake.calls == []


def test_all_gates_then_owner_turns_it_on_and_it_is_logged(brand):
    _keys(brand, test_code=True)
    dr = send.run_gate_dry_run(brand, now=NOW)
    assert dr["passed"] and dr["purchase_untouched"] and dr["tiers"]["POAS_EXACT"] == 3 and dr["orders"] == 3
    fake = Fake()
    ts = send.test_send(brand, "owner@brand.test", transport=fake, now=NOW)   # code from .env
    assert ts["ok"] and fake.calls[0][1]["test_event_code"] == "TEST123" and "_test_" in ts["event_id"]
    assert send.sent_ids(brand) == set()                    # a test event never blocks the real one
    assert send.gates(brand, now=NOW)["ready"]
    assert send.set_switch(brand, True, "owner@brand.test", now=NOW)["send"] is True
    log = [json.loads(x) for x in (brand / "outputs/capi/switch_log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert log[-1]["on"] is True and log[-1]["by"] == "owner@brand.test"
    assert send.state(brand)["turned_on_by"] == "owner@brand.test"
    r = send.run(brand, transport=Fake(), now=NOW)          # from then on: orders from the start of today only
    assert r["orders"] == 0 and r["sent"] == 0
    assert send.set_switch(brand, False, "owner@brand.test", now=NOW)["send"] is False


def test_gate_dry_run_fails_on_unpriced_orders(brand):
    (brand / "inputs" / "sku_cogs.csv").write_text("sku,unit_cogs\nOTHER,1\n", encoding="utf-8")
    dr = send.run_gate_dry_run(brand, now=NOW)
    assert not dr["passed"] and "cannot be priced" in " ".join(dr["problems"])


def test_switch_and_test_send_are_owner_only_dry_run_editor():
    assert access.needed("capi/switch", {}) == "owner" and access.needed("capi/test_send", {}) == "owner"
    assert access.needed("capi/route", {}) == "owner" and access.needed("capi/dry_run", {}) == "editor"
    assert not access.allowed("editor", access.needed("capi/switch", {}))
    assert access.allowed("editor", access.needed("capi/dry_run", {}))


def test_switch_route_over_http_is_owner_only(brand, monkeypatch):
    from core.test.test_console_access import _call, _people, _server
    monkeypatch.setattr("core.knowledge.embed.api_key", lambda *a, **k: None)
    (brand / "memory").mkdir(exist_ok=True)
    srv = _server(brand, monkeypatch, stub=False)
    try:
        keys = _people(brand, srv)
        s, d, _ = _call(srv, "POST", "/api/capi/switch", {"on": True}, {"X-Console-Key": keys["editor"]})
        assert s == 403 and d["needs"] == "owner"
        s, d, _ = _call(srv, "POST", "/api/capi/switch", {"on": True}, {"X-Console-Key": keys["owner"]})
        assert s == 400 and "not done yet" in d["error"]            # the owner reaches it; the gates say no
        s, d, _ = _call(srv, "GET", "/api/capi", None, {"X-Console-Key": keys["viewer"]})
        assert s == 200 and d["send"] is False and d["gates"]["ready"] is False and d["totals"]["orders"] == 3
    finally:
        srv.shutdown()
    assert send.settings(brand)["send"] is False
