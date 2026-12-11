"""The hands-free pull asks only for the days that move and writes them over in place (core/alwayson/autosync.py,
core/connect/meta_mcp.window_plan, core/connect/sync.fold_window, core/console/live_today.save).

Synthetic brand (core/test/test_phase1_pipeline.tiny_brand: Meta days 1-20 Oct 2026), today 22 Oct, a fake Claude
runner. No network, no model."""

from __future__ import annotations

import json
from datetime import date

import duckdb
import pytest

from core.alwayson import autosync
from core.connect import meta_mcp, meta_structure
from core.connect import sync as S
from core.connect.dlt_sources import load
from core.console import live_today, numbers_engine
from core.memory import models
from core.test.test_phase1_pipeline import tiny_brand

TODAY = date(2026, 10, 22)
Y = "2026-10-21"
T = "2026-10-22"


def _ent(day, spend, **kw):
    return {"date_start": day, "date_stop": day, "amount_spent": {"value": str(spend), "unit": "INR"}, "impressions": "10",
            "omni_purchase": "1", "omni_purchase_values": {"value": str(spend * 3), "unit": "INR"}, **kw}


def _brand(tmp_path):
    root = tiny_brand(tmp_path / "brand-w")
    (root / "connections.yaml").write_text("meta:\n  route: mcp\n  account_id: act_1\n", encoding="utf-8")
    return root


class Fake:
    """Answers each read-only call: the day rows for yesterday and today, nothing for the rest."""

    def __init__(self, spend_y=70, spend_t=33):
        self.asked: list[list[dict]] = []
        self.spend_y, self.spend_t = spend_y, spend_t

    def find_claude(self, *a):
        return "claude"

    def run_pull(self, items, **k):
        self.asked.append(items)
        out = []
        for i, it in enumerate(items):
            ents = []
            if it["item"] in ("account_daily", "campaign_daily"):
                lo, hi = it["window"]
                camp = {"id": "1", "name": "BL - TOF - Diwali Sale - Chains - 05/10", "objective": "OUTCOME_SALES"} \
                    if it["item"] == "campaign_daily" else {}
                if lo <= Y <= hi:
                    ents.append(_ent(Y, self.spend_y, **camp))
                if lo <= T <= hi:
                    ents.append(_ent(T, self.spend_t, **camp))
            out.append({"index": i, "item": it["item"], "part": it.get("part") or 1, "page": 1,
                        "text": json.dumps({"ad_entities": json.dumps(ents)})})
        return {"ok": True, "results": out, "seconds": 1.0, "cost_usd": 0.01}


def apply_quiet(monkeypatch):
    """No structure calls, no store, no cross-screen checks: only the Meta days move."""
    monkeypatch.setattr(meta_structure, "structure_items", lambda *a, **k: [])
    monkeypatch.setattr(meta_structure, "new_structure_ids", lambda *a, **k: {"campaign": [], "adset": [], "ad": []})
    monkeypatch.setattr(S, "fetch_store_window", lambda *a, **k: {"today": {"revenue": 5000.0, "orders": 2, "source": "Test store"},
                                                                  "note": None, "landed": False})
    monkeypatch.setattr(autosync, "settle", lambda root, day=None: {"day": str(day), "settled": True, "why_not": []})
    monkeypatch.setattr(numbers_engine, "write_last_verify", lambda root: None)


@pytest.fixture
def quiet(monkeypatch):
    apply_quiet(monkeypatch)


# ------------------------------------------------------------------ the plan

def test_window_plan_asks_yesterday_and_today_in_one_call_each(tmp_path):
    root = _brand(tmp_path)
    p = meta_mcp.window_plan(root, "act_1", TODAY)
    days = {i["item"]: i for i in p["items"] if i["item"] in ("account_daily", "campaign_daily")}
    assert set(days) == {"account_daily", "campaign_daily"}
    for it in days.values():
        assert it["window"] == [Y, T] and it["today_split"]
        assert json.loads(it["args"]["time_range"]) == {"since": Y, "until": T}
    assert any(i["item"] == "live_status" for i in p["items"])
    assert not any(i.get("backfill") for i in p["items"])
    # the weekly re-check reaches back 7 days; extras add only what they name
    p7 = meta_mcp.window_plan(root, "act_1", TODAY, recheck_days=7, extras=("activity",))
    acc = next(i for i in p7["items"] if i["item"] == "account_daily")
    assert acc["window"] == ["2026-10-15", T]
    assert {i["item"] for i in p7["items"]} >= {"activity_log"}


def test_window_plan_asks_today_only_once_yesterday_is_held_and_final(tmp_path):
    root = _brand(tmp_path)
    import pandas as pd
    for f in ("insights_account_daily.csv", "insights_campaign_daily.csv"):
        df = pd.read_csv(root / "meta" / f, dtype=str)
        last = df[df.date_start == "2026-10-20"].assign(date_start=Y, date_stop=Y)
        pd.concat([df, last]).to_csv(root / "meta" / f, index=False)
    p = meta_mcp.window_plan(root, "act_1", TODAY, yesterday=False)
    acc = next(i for i in p["items"] if i["item"] == "account_daily")
    assert acc["window"] == [T, T]


def test_split_today_keeps_today_apart():
    text = json.dumps({"ad_entities": json.dumps([_ent(Y, 10), _ent(T, 5)])})
    t, rest, parsed = meta_mcp.split_today(text, TODAY)
    assert [e["date_start"] for e in t] == [T] and [e["date_start"] for e in rest] == [Y] and parsed is not None
    assert meta_mcp.split_today("not json", TODAY)[2] is None


# ------------------------------------------------------------------ today in the warehouse

def test_live_today_is_written_to_the_warehouse_and_read_back(tmp_path):
    root = _brand(tmp_path)
    assert live_today.from_warehouse(root) == (False, None)
    meta = {"spend": 120.0, "purchase_value": 480.0, "purchases": 2, "impressions": 900, "link_clicks": 30}
    camps = [{"id": "1", "name": "A", "objective": "OUTCOME_SALES", "spend": 120.0, "purchase_value": 480.0, "purchases": 2}]
    live_today.save(root, date.today(), meta=meta, campaigns=camps, meta_source="test")
    s = live_today.today_data(root)
    assert s["from"] == "warehouse" and s["meta"]["spend"] == 120.0 and s["campaigns"][0]["id"] == "1" and s["store"] is None
    live_today.save(root, date.today(), store={"revenue": 9000.0, "orders": 3, "source": "Shop"}, store_done=True)
    snap = live_today.snapshot(root)
    assert snap["fresh"] and snap["snapshot"]["store"]["orders"] == 3 and snap["snapshot"]["meta"]["spend"] == 120.0
    assert not (root / "outputs" / "live" / "today.json").exists()
    # a later pull overwrites; an earlier day's rows are dropped
    live_today.save(root, date.today(), meta={**meta, "spend": 150.0}, campaigns=[], meta_source="test")
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    try:
        assert con.execute("SELECT count(*) FROM main.live_today WHERE level='account'").fetchone()[0] == 1
        assert con.execute("SELECT count(*) FROM main.live_today WHERE level='campaign'").fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM main.live_today_info").fetchone()[0] == 1
    finally:
        con.close()
    assert live_today.today_data(root)["meta"]["spend"] == 150.0


# ------------------------------------------------------------------ the whole quick pull

def _meta_days(root):
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    try:
        return {str(d)[:10]: float(s) for d, s in con.execute(
            "SELECT date, sum(spend) FROM main.meta_daily_insights WHERE level='account' GROUP BY 1").fetchall()}
    finally:
        con.close()


def test_quick_pull_writes_yesterday_in_place_and_today_apart(tmp_path, quiet):
    root = _brand(tmp_path)
    load(root)
    models.build(root)
    before = _meta_days(root)
    assert max(before) == "2026-10-20"
    fake = Fake()
    r = autosync.run(root, "quick", today=TODAY, runner=fake)
    assert autosync.ok(r), r
    assert r["yesterday"] and set(r["timings"]) >= {"meta_pull", "fold"}
    items = {i["item"] for i in fake.asked[0]}
    assert {"account_daily", "campaign_daily", "live_status"} <= items and "placement_daily" not in items
    ad = next(i for i in fake.asked[0] if i["item"] == "ad_daily")     # in the day: today's ad rows only
    assert ad["window"] == [T, T] and ad["today_split"]
    after = _meta_days(root)
    assert after[Y] == 70.0 and T not in after                      # yesterday in the day table, never today
    assert {k: v for k, v in after.items() if k != Y} == before       # older days untouched
    snap = live_today.from_warehouse(root)[1]
    assert snap["date"] == T and snap["meta"]["spend"] == 33.0 and snap["store"]["revenue"] == 5000.0
    assert len(snap["campaigns"]) == 1
    # one archive folder, emptied each run: no pile-up
    kept = [p.name for p in (root / "meta" / "raw" / "mcp_sync").iterdir()]
    assert kept == ["latest"] and not list((root / "meta" / "incoming").glob("*.json"))
    assert not (root / "outputs" / "sync" / autosync.LOCK).exists()
    st = autosync.state(root)
    assert st["quick"]["timings"] and st.get("yesterday_pulled_at")
    assert autosync.minutes_since_last(root) is not None and autosync.minutes_since_last(root) < 5

    # the windowed rebuild gives the same day table as a full rebuild
    load(root)
    models.build(root)
    assert _meta_days(root) == after

    # a second pull: Meta raised yesterday's number; it is written over, not added
    r = autosync.run(root, "quick", today=TODAY, runner=Fake(spend_y=75, spend_t=40))
    assert autosync.ok(r) and _meta_days(root)[Y] == 75.0
    assert live_today.from_warehouse(root)[1]["meta"]["spend"] == 40.0


def test_once_yesterday_is_final_a_quick_pull_asks_for_today_only(tmp_path, quiet, monkeypatch):
    root = _brand(tmp_path)
    load(root)
    models.build(root)
    autosync.run(root, "quick", today=TODAY, runner=Fake())
    autosync._save(root, settle={"day": Y, "settled": True}, yesterday_pulled_at=f"{T}T00:45:00")
    assert autosync.yesterday_final(root, TODAY)
    fake = Fake(spend_t=50)
    r = autosync.run(root, "quick", today=TODAY, runner=fake)
    assert autosync.ok(r) and not r["yesterday"]
    acc = next(i for i in fake.asked[0] if i["item"] == "account_daily")
    assert acc["window"] == [T, T]
    assert live_today.from_warehouse(root)[1]["meta"]["spend"] == 50.0
    assert _meta_days(root)[Y] == 70.0


def test_a_pull_before_0030_never_makes_yesterday_final(tmp_path):
    root = _brand(tmp_path)
    autosync._save(root, settle={"day": Y, "settled": True}, yesterday_pulled_at=f"{T}T00:10:00")
    assert not autosync.yesterday_final(root, TODAY)


def test_one_pull_per_brand_at_a_time(tmp_path, quiet):
    root = _brand(tmp_path)
    assert autosync._take_lock(root, "nightly")
    try:
        r = autosync.run(root, "quick", today=TODAY, runner=Fake())
        assert r["meta_store"]["state"] == "busy" and not autosync.ok(r)
        assert autosync.running(root)["mode"] == "nightly"
        assert not autosync.on_open_due(root)
    finally:
        autosync._drop_lock(root)
    assert autosync.running(root) is None


def test_on_open_follows_the_owner_setting(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    from core.alwayson import notifications
    monkeypatch.setattr(notifications, "load", lambda r: {"refresh": {"on": True, "on_open_if_older_min": 60}})
    assert autosync.on_open_due(root)                      # never pulled
    monkeypatch.setattr(autosync, "minutes_since_last", lambda r: 20.0)
    assert not autosync.on_open_due(root)
    monkeypatch.setattr(autosync, "minutes_since_last", lambda r: 61.0)
    assert autosync.on_open_due(root)
    monkeypatch.setattr(notifications, "load", lambda r: {"refresh": {"on": False}})
    assert not autosync.on_open_due(root)


def test_monday_nightly_rechecks_the_week_only_when_the_owner_asked(tmp_path, quiet, monkeypatch):
    root = _brand(tmp_path)
    from core.alwayson import notifications
    seen = {}

    def fake_window_plan(brand_root, account_id, today=None, **k):
        seen.update(k)
        return {"items": []}
    monkeypatch.setattr(meta_mcp, "window_plan", fake_window_plan)
    monkeypatch.setattr(S, "sync", lambda *a, **k: {"loaded": {}, "waiting_on_owner": []})
    monkeypatch.setattr(autosync, "_value_rules", lambda root: {"skipped": "test"})
    monday = date(2026, 10, 26)
    monkeypatch.setattr(notifications, "load", lambda r: {"refresh": {"recheck_week": True}})
    autosync.run(root, "nightly", today=monday, runner=Fake())
    assert seen["recheck_days"] == 7 and "activity" in seen["extras"] and "catalog" not in seen["extras"]
    assert seen["ad_rows"] == "yesterday"
    monkeypatch.setattr(notifications, "load", lambda r: {"refresh": {"recheck_week": False}})
    autosync.run(root, "nightly", today=monday, runner=Fake())
    assert seen["recheck_days"] == 0 and "catalog" not in seen["extras"]


def test_nightly_folds_yesterday_without_the_full_rebuild_and_records_each_source(tmp_path, quiet, monkeypatch):
    root = _brand(tmp_path)
    load(root)
    models.build(root)
    full = []
    monkeypatch.setattr(models, "build", lambda *a, **k: full.append(1) or {})
    monkeypatch.setattr(autosync, "_value_rules", lambda root: {"skipped": "test"})
    # breakdowns and product pages were read this week: an ordinary night (once a week they come in, with a full build)
    autosync._save(root, sources={"breakdowns": {"last_pulled": f"{T}T00:31:00"}, "pages": {"last_pulled": f"{T}T00:31:00"}})
    r = autosync.run(root, "nightly", today=TODAY, runner=Fake())
    assert autosync.ok(r), r
    assert "breakdowns" not in r["extras"] and "catalog" not in r["extras"]
    assert r["fold"]["full"] is False and not full, (r["fold"], r.get("pull", {}).get("items"))
    assert _meta_days(root)[Y] == 70.0
    src = autosync.state(root)["sources"]
    assert {"meta_today", "meta_yesterday", "store", "cogs", "stock", "catalog", "creatives", "breakdowns"} <= set(src)
    assert src["catalog"]["skipped"].startswith("on Resync") and src["meta_yesterday"]["last_pulled"]
    assert all("next_due" in v for v in src.values())
    assert json.loads((root / "outputs" / "sync" / "last_sync.json").read_text(encoding="utf-8"))["mode"] == "nightly window"


def test_quick_pull_keeps_todays_ad_rows_apart(tmp_path, quiet):
    root = _brand(tmp_path)
    load(root)
    models.build(root)

    class WithAds(Fake):
        def run_pull(self, items, **k):
            r = super().run_pull(items, **k)
            for x in r["results"]:
                if x["item"] == "ad_daily":
                    x["text"] = json.dumps({"ad_entities": json.dumps([_ent(T, 12, id="a1", name="Reel", campaign_id="1")])})
            return r
    r = autosync.run(root, "quick", today=TODAY, runner=WithAds())
    assert autosync.ok(r)
    ads = live_today.from_warehouse(root)[1]["ads"]
    assert ads == [{**ads[0], "id": "a1", "campaign_id": "1", "spend": 12.0}]
    assert not (root / "meta" / "insights_ad_daily.csv").exists()   # today never lands as a day


def test_the_cogs_sheet_is_read_only_when_it_changed(tmp_path):
    root = _brand(tmp_path)
    (root / "inputs" / "cogs_sheet_export.csv").write_text("sku,unit_cogs\ns1,100\n", encoding="utf-8")
    conn = {"costs": {"route": "google_sheet", "google_sheet_id": "x", "valid_from": "2026-10-01"}}
    first = S.fetch_costs(root, conn)
    assert first.get("sig") and not first.get("skipped")
    again = S.fetch_costs(root, conn, skip_if_sig=first["sig"])
    assert again["skipped"] == "unchanged"


def test_non_monday_nightly_never_asks_for_7d_catalog_or_breakdowns(tmp_path, quiet, monkeypatch):
    root = _brand(tmp_path)
    load(root)
    models.build(root)
    seen = {}

    def fake_window_plan(brand_root, account_id, today=None, **k):
        seen.update(k)
        return {"items": []}

    monkeypatch.setattr(meta_mcp, "window_plan", fake_window_plan)
    monkeypatch.setattr(autosync, "_value_rules", lambda root: {"skipped": "test"})
    tuesday = date(2026, 10, 27)
    r = autosync.run(root, "nightly", today=tuesday, runner=Fake())
    assert seen["recheck_days"] == 0
    assert "catalog" not in seen["extras"] and "breakdowns" not in seen["extras"]
    assert "catalog" not in r["extras"] and "breakdowns" not in r["extras"]


def test_failed_nightly_never_falls_back_to_full_sync(tmp_path, monkeypatch):
    from core.act import refresh
    from core.alwayson import notifications, worker

    root = _brand(tmp_path)
    monkeypatch.setattr(autosync, "nightly", lambda r: {"meta_store": {"state": "failed", "message": "timeout"}})
    monkeypatch.setattr(notifications, "brief_mode", lambda r: True)
    called = []
    monkeypatch.setattr(S, "_sync", lambda *a, **k: called.append("full_sync") or {})
    seen_refresh = {}

    def fake_refresh(r, **k):
        seen_refresh.update(k)
        return {"day": T, "steps": {}, "tickets": []}

    monkeypatch.setattr(refresh, "run", fake_refresh)
    worker.h_daily(root, [{"kind": "job:daily", "payload": "{}"}], {"send": False})
    assert seen_refresh.get("do_sync") is False
    assert not called


def test_scheduled_observe_skips_claude_when_no_signals_and_no_new_data(tmp_path, monkeypatch):
    from core.alwayson import watchers, worker

    root = _brand(tmp_path)
    p = root / "outputs" / "alwayson" / "last_look.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"at": "2099-01-01T00:00:00"}), encoding="utf-8")
    autosync._save(root, quick={"finished": "2026-10-22T09:00:00"})
    monkeypatch.setattr(worker, "observer_on", lambda r: True)
    monkeypatch.setattr(watchers, "detect", lambda r: [])
    called = []
    monkeypatch.setattr(worker, "_claude", lambda *a, **k: called.append(1) or "should not run")
    res = worker.h_investigate(root, [{"kind": "job:observe", "payload": "{}"}], {"send": False, "max_ai": 10})
    assert res == "SILENT" and not called


def test_h_email_does_not_read_shared_inbox_when_send_is_off(tmp_path, monkeypatch):
    from core.alwayson import worker

    root = _brand(tmp_path)
    called = []
    monkeypatch.setattr(worker, "_pack", lambda *a, **k: called.append(a))
    res = worker.h_email(root, [{"kind": "watch:email", "payload": "{}"}], {"send": False})
    assert res == "SILENT" and not called


def test_campaign_window_includes_paused_campaign_with_delayed_purchase(tmp_path):
    root = _brand(tmp_path)
    p = meta_mcp.window_plan(root, "act_1", TODAY)
    camp = next(i for i in p["items"] if i["item"] == "campaign_daily")
    assert "filtering" not in camp["args"]  # must not drop paused campaigns with spend=0 and delayed sales
    raw = json.dumps({"ad_entities": json.dumps([
        _ent(T, 1000, id="c1", name="Active", objective="OUTCOME_SALES"),
        {"date_start": T, "date_stop": T, "id": "c2", "name": "Paused Delayed Sale", "objective": "OUTCOME_SALES",
         "amount_spent": {"value": "0", "unit": "INR"}, "impressions": "0",
         "omni_purchase": "1", "omni_purchase_values": {"value": "19840", "unit": "INR"}},
        {"date_start": T, "date_stop": T, "id": "c3", "name": "Idle Zero", "objective": "OUTCOME_SALES",
         "amount_spent": {"value": "0", "unit": "INR"}, "impressions": "0",
         "omni_purchase": "0", "omni_purchase_values": {"value": "0", "unit": "INR"}},
    ])})
    camps = live_today.campaign_totals(raw)
    assert [c["id"] for c in camps] == ["c1", "c2"]
    assert sum(c["purchase_value"] for c in camps) == 22840.0


def test_tier1_delta_cap_and_fast_fail_on_quota_error(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    # Even when the last landed Meta day is 2026-10-20 and today is 2026-11-10, max_days=2 strictly pulls [yesterday, today]
    later = date(2026, 11, 10)
    p = meta_mcp.window_plan(root, "act_1", later, yesterday=True, max_days=2, include_structure=False)
    acc = next(i for i in p["items"] if i["item"] == "account_daily")
    assert acc["window"] == ["2026-11-09", "2026-11-10"]

    # Fatal quota error must fail fast on attempt 1 without sleeping
    calls = []
    from core.act import mcp_runner
    monkeypatch.setattr(mcp_runner, "run_pull", lambda items, **k: calls.append(k) or {"ok": False, "results": [], "error": "You've hit your weekly limit"})
    monkeypatch.setattr(autosync.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("should not sleep on fatal quota error")))
    res = autosync._pull(mcp_runner, [{"item": "account_daily"}], root, tries=3, fast=True)
    assert len(calls) == 1 and "weekly limit" in res["error"]


def test_windowed_orders_upsert_updates_only_recent_days(tmp_path):
    import pandas as pd
    root = _brand(tmp_path)
    load(root)
    models.build(root)
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    try:
        hist_before = con.execute("SELECT count(*), round(sum(net_revenue), 2) FROM main.orders_enriched WHERE order_date < DATE '2026-10-21'").fetchone()
    finally:
        con.close()
    assert hist_before[0] > 0

    # Append one order for yesterday (2026-10-21) to inputs/order_lines.csv and run fast windowed store upsert
    p = root / "inputs" / "order_lines.csv"
    df = pd.read_csv(p, dtype=str)
    sample = df.iloc[0].to_dict()
    sample.update(order_id="ORD-WIN-1", line_id="1", order_ts="2026-10-21 11:00:00", price="2500", discount="0", refund="0", quantity="1")
    pd.concat([df, pd.DataFrame([sample])], ignore_index=True).to_csv(p, index=False)

    out = S.fold_window(root, {}, store_landed=True, store_window=(Y, T))
    assert out["store"].get("store_order_lines") == 1
    assert out["built"].get("orders_enriched_window") == 1
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    try:
        hist_after = con.execute("SELECT count(*), round(sum(net_revenue), 2) FROM main.orders_enriched WHERE order_date < DATE '2026-10-21'").fetchone()
        new_row = con.execute("SELECT count(*), round(sum(net_revenue), 2) FROM main.orders_enriched WHERE order_date = DATE '2026-10-21'").fetchone()
    finally:
        con.close()
    assert hist_after == hist_before
    assert new_row[0] == 1 and float(new_row[1]) > 0
    # Verify exact parity against a full rebuild
    load(root)
    models.build(root)
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    try:
        full_row = con.execute("SELECT count(*), round(sum(net_revenue), 2) FROM main.orders_enriched WHERE order_date = DATE '2026-10-21'").fetchone()
    finally:
        con.close()
    assert new_row == full_row


def test_sync_desk_skips_demo_brands_and_control_plane_sync_routes_cleanly(tmp_path, monkeypatch):
    from core.console import control_plane_routes, sync_desk
    live_b = tmp_path / "live-brand"
    demo_b = tmp_path / "demo-brand"
    for b, is_demo in ((live_b, False), (demo_b, True)):
        b.mkdir()
        (b / "workspace.yaml").write_text(f"brand: {b.name}\ndemo: {'true' if is_demo else 'false'}\n", encoding="utf-8")
        (b / "warehouse.duckdb").write_bytes(b"")
    found = sync_desk._discover_brands(live_b)
    assert [p.name for p in found] == ["live-brand"]
    assert sync_desk.reconcile_needed(demo_b) == (False, "")

    called = []
    monkeypatch.setattr(sync_desk, "trigger_live", lambda r, b=None: called.append(("live", b)) or {"ok": True})
    monkeypatch.setattr(sync_desk, "trigger_all", lambda r, b=None: called.append(("all", b)) or {"ok": True})
    assert control_plane_routes.trigger_sync(live_b, {"mode": "live"}, {}) == {"ok": True}
    assert control_plane_routes.trigger_sync(live_b, {"mode": "all"}, {}) == {"ok": True}
    assert [c[0] for c in called] == ["live", "all"]
