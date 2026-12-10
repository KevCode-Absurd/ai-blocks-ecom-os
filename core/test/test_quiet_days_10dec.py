"""10 Dec fixes found while test-sending the morning brief:
- a Meta day with add-to-carts but no purchases is a real 0 (Meta leaves zero actions out), not a half-loaded day;
- the same notice raised on two days goes in the brief once;
- an empty Meta reply (every campaign paused) does not fail the warehouse update, and the account's closed days land
  as 0 so the day can settle;
- a day with no store orders is a quiet day, not missing data, once a store pull landed after it."""

from __future__ import annotations

import json
from datetime import date, timedelta

import duckdb
import pandas as pd

from core.alwayson import autosync, comms, store, watchers
from core.connect import meta_mcp


def _wh(path, *, last_purchases, last_atc):
    w = duckdb.connect(str(path))
    w.execute("CREATE TABLE meta_daily_insights(date DATE, level VARCHAR, spend DOUBLE, purchases DOUBLE, "
              "purchase_value DOUBLE, add_to_cart DOUBLE, initiate_checkout DOUBLE)")
    w.execute("CREATE TABLE orders_enriched(order_id VARCHAR, order_date DATE, net_revenue DOUBLE)")
    end = date(2026, 12, 2)
    for i in range(14, 0, -1):
        d = end - timedelta(days=i)
        w.execute("INSERT INTO meta_daily_insights VALUES (?, 'account', 10000, 20, 30000, 60, 30)", [d])
        for o in range(50):
            w.execute("INSERT INTO orders_enriched VALUES (?, ?, 600)", [f"{d}-{o}", d])
    w.execute("INSERT INTO meta_daily_insights VALUES (?, 'account', 10000, ?, ?, ?, ?)",
              [end, last_purchases, last_purchases, last_atc, last_atc])
    for o in range(50):
        w.execute("INSERT INTO orders_enriched VALUES (?, ?, 600)", [f"{end}-{o}", end])
    return w


def test_carts_but_no_purchases_is_a_real_zero_and_a_roas_drop(tmp_path):
    w = _wh(tmp_path / "w.duckdb", last_purchases=None, last_atc=36)
    types = [s["type"] for s in watchers.detect(tmp_path, today=date(2026, 12, 3), w=w)]
    assert "roas_drop" in types and "conversions_pending" not in types


def test_no_actions_at_all_is_still_waiting(tmp_path):
    w = _wh(tmp_path / "w.duckdb", last_purchases=None, last_atc=None)
    assert [s["type"] for s in watchers.detect(tmp_path, today=date(2026, 12, 3), w=w)] == ["conversions_pending"]


def test_the_same_notice_on_two_days_goes_in_the_brief_once(tmp_path):
    con = store.connect(tmp_path)
    for i, age in enumerate((4, 5)):
        con.execute("INSERT INTO digest(key, kind, text, money, created_at) VALUES (?, ?, ?, 0, ?)",
                    (f"k{i}", "signal:data_stale", f"The newest Meta day in the warehouse is 2026-12-05 ({age} days old).",
                     store.iso(store.now())))
    con.commit()
    items = comms.collect(tmp_path, con)
    shown = [i for i in items if i.get("kind") != "skip"]
    assert len(shown) == 1 and "5 days old" in shown[0]["title"]
    assert sorted(i["digest_id"] for i in items if i.get("digest_id")) == [1, 2]   # both marked sent with the brief


def _raw(item, since, until, entities="[]"):
    return {"plan_item": item, "input": {"time_range": json.dumps({"since": since, "until": until})},
            "result_raw": json.dumps({"ad_entities": entities, "client_conversation_id": "x"})}


def test_an_empty_meta_reply_lands_zero_account_days_and_keeps_campaign_days(tmp_path):
    meta = tmp_path / "meta"
    (meta / "incoming").mkdir(parents=True)
    acct = meta / meta_mcp.ITEMS["account_daily"]["file"]
    camp = meta / meta_mcp.ITEMS["campaign_daily"]["file"]
    pd.DataFrame([{c: "1" for c in meta_mcp.DAILY_COLS} | {"date_start": "2026-12-05", "date_stop": "2026-12-05",
                                                           "month": "2026-12"}]).to_csv(acct, index=False)
    pd.DataFrame([{c: "1" for c in meta_mcp.DAILY_COLS} | {"date_start": "2026-12-09", "date_stop": "2026-12-09",
                   "month": "2026-12", "campaign_id": "c1", "campaign_name": "x", "objective": "",
                   "attribution_setting": ""}]).to_csv(camp, index=False)
    for item in ("account_daily", "campaign_daily"):
        (meta / "incoming" / f"{item}_p1.json").write_text(json.dumps(_raw(item, "2026-12-09", "2026-12-10")))
    stats = meta_mcp.ingest(tmp_path, today=date(2026, 12, 10))
    a = pd.read_csv(acct, dtype=str)
    assert list(a.date_start) == ["2026-12-05", "2026-12-09"]          # 9 Dec lands as 0; today (10 Dec) does not
    assert a.loc[a.date_start == "2026-12-09", "spend"].iloc[0] == "0"
    assert stats["campaign_daily"].get("empty_reply") and len(pd.read_csv(camp)) == 1   # nothing emptied


def test_a_reply_we_could_not_read_lands_nothing(tmp_path):
    assert not meta_mcp._said_empty({"result_raw": json.dumps({"error": "boom"})})
    assert not meta_mcp._said_empty({"result_raw": "not json"})
    assert meta_mcp._said_empty(_raw("account_daily", "2026-12-09", "2026-12-09"))


def test_no_store_orders_after_a_fresh_pull_is_a_quiet_day(tmp_path):
    (tmp_path / "inputs").mkdir()
    pd.DataFrame({"created_at": ["2026-12-05T10:00:00+05:30", "2026-12-08T18:00:00+05:30", "2026-12-09T09:00:00+05:30"],
                  "owner_test": ["false", "false", "true"]}).to_csv(tmp_path / "inputs" / "orders.csv", index=False)
    autosync._save(tmp_path, quick={"started": "2026-12-10T09:00:00", "store": {"landed": True}})
    assert autosync._store_quiet(tmp_path, "2026-12-09", "2026-12-08")         # the 9 Dec order is the owner's test
    assert not autosync._store_quiet(tmp_path, "2026-12-09", "2026-12-05")     # 8 Dec order not in the warehouse yet
    autosync._save(tmp_path, quick={"started": "2026-12-09T09:00:00", "store": {"landed": True}})
    assert not autosync._store_quiet(tmp_path, "2026-12-09", "2026-12-08")     # no pull after the day ended


def test_coherence_posts_one_card_per_problem_and_one_for_stopped_ads(tmp_path):
    """10 Dec: the first baseline put 214 cards on the Board, mostly one missing discount code on many old ads."""
    from core.engine import coherence
    from core.orchestrator import board
    (tmp_path / "outputs" / "console").mkdir(parents=True)
    (tmp_path / "outputs" / "console" / "live_status.json").write_text(json.dumps(
        {"ads": [{"id": "a1", "effective_status": "ACTIVE"}, {"id": "a9", "effective_status": "PAUSED"}]}))

    def flag(i, quote, ads):
        return {"id": f"cf_{i}", "kind": "offer", "severity": "medium", "status": "open", "ad_ids": ads,
                "ad_name": f"Ad {i}", "lp_url": "https://shop.example/x", "ad_quote": quote,
                "page_quote": "Easy returns", "explanation": "The page shows no code.", "suggested_fix": "Show it."}
    st = coherence._empty_state()
    st["flags"] = [flag(1, "5% OFF with code SAVE5", ["a1"]), flag(2, "5% off with code SAVE5!", ["a2"]),
                   flag(3, "Free gift", ["a9"]), flag(4, "Buyback", ["a8"])]
    coherence._save_state(tmp_path, st)
    r = coherence.regroup_board_cards(tmp_path)
    cards = [c for c in board._load(tmp_path)["cards"] if c["agent"] == "coherence"]
    assert r["problems"] == 3 and len(cards) == 2
    live = next(c for c in cards if "SAVE5" in c["title"])
    assert live["payload"]["ad_count"] == 2 and "(2 ads)" in live["title"]
    past = next(c for c in cards if c["title"].startswith("Past ads"))
    assert past["payload"]["problems"] == 2
    assert coherence.regroup_board_cards(tmp_path)["cards"] == 2      # run again: still two, nothing piles up


def test_a_quiet_store_is_not_reported_as_old_data(monkeypatch, tmp_path):
    from datetime import date

    from core.alwayson import autosync, watchers
    today = date(2026, 12, 10)
    orders = [{"day": date(2026, 12, 8), "orders": 1.0, "revenue": 500.0}]
    sig = watchers.check_stale([], orders, today)
    assert [s["entity"] for s in sig] == ["store"]
    monkeypatch.setattr(autosync, "_store_quiet", lambda root, ys, to: ys == "2026-12-09" and to == "2026-12-08")
    assert watchers._quiet_store(tmp_path, today, sig[0])
    monkeypatch.setattr(autosync, "_store_quiet", lambda root, ys, to: False)
    assert not watchers._quiet_store(tmp_path, today, sig[0])
