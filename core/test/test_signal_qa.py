import importlib.util
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "signal_check", ROOT / "agents/d2c-meta-media-buyer/skills/signal-qa/scripts/signal_check.py")
sc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sc)


def _event(name, emq, dedupe, coverage=100):
    return {"event_name": name, "event_match_quality": {"composite_score": emq, "match_key_feedback": [
                {"identifier": "email", "coverage": {"percentage": 75}}]},
            "event_coverage": {"percentage": coverage},
            "dedupe_key_feedback": [{"dedupe_key": "event_id", "overall_browser_coverage_from_dedupe_key": {"percentage": dedupe}},
                                    {"dedupe_key": "fbp", "overall_browser_coverage_from_dedupe_key": {"percentage": 0}}]}


def test_quality_summary_reads_match_quality_dedupe_and_coverage():
    q = sc.quality_summary({"quality": {"web": [_event("Purchase", 8.5, 100), _event("AddToCart", 5.0, 60, 50),
                                                {"event_name": "__missing_event"}]}})
    assert set(q) == {"Purchase", "AddToCart"}
    assert q["Purchase"]["emq"] == 8.5 and q["Purchase"]["dedupe_pct"] == 100 and q["Purchase"]["coverage"]["email"] == 75
    assert q["AddToCart"]["dedupe_pct"] == 60 and q["AddToCart"]["server_coverage_pct"] == 50


def test_quality_summary_falls_back_to_old_shape():
    q = sc.quality_summary({"summary_emq": {"web:Purchase": {"emq": 7.1, "coverage": {"email": 10}}}})
    assert q == {"Purchase": {"emq": 7.1, "coverage": {"email": 10}}}


def test_purchase_totals_stop_at_the_store_export_day():
    raw = {"purchase_daily_by_source": [{"day": "2026-11-01", "server": 3, "browser": 1},
                                        {"day": "2026-11-02", "server": 5, "browser": 2},
                                        {"day": "2026-11-03", "server": 7, "browser": 4}]}
    assert sc.purchase_totals(raw, "2026-11-02") == (8, 3, "2026-11-01", "2026-11-02")
    assert sc.purchase_totals(raw)[0] == 15


def test_blackouts_need_spend_and_three_dark_days():
    d = pd.DataFrame({"date": pd.date_range("2026-01-01", periods=8),
                      "spend": [100, 100, 100, 100, 5, 5, 5, 100], "purchases": [1, 0, 0, 0, 0, 0, 0, 1]})
    runs = sc.blackouts(d, min_spend=50)
    assert runs == [{"from": "2026-01-02", "to": "2026-01-04", "days": 3, "spend": 300.0}]   # low-spend quiet days are not a blackout


def test_test_site_purchases_are_named_and_counted():
    rows = [{"day": "2026-11-01", "host": "www.shop.com", "count": 18}, {"day": "2026-11-01", "host": "staging.shop.com", "count": 1},
            {"day": "2026-11-02", "host": "localhost", "count": 1}, {"day": "2026-11-02", "host": "dev-api.shop.com", "count": 0},
            {"day": "2026-11-02", "host": "www.devonshop.com", "count": 5}]
    ts = sc.test_site_purchases({"purchase_daily_by_host": rows})
    assert ts["hosts"] == {"staging.shop.com": 1, "localhost": 1, "dev-api.shop.com": 0} and ts["events"] == 2
    assert ts["share"] == 0.08 and (ts["first"], ts["last"]) == ("2026-11-01", "2026-11-02")
    assert sc.test_site_purchases({}) is None


def test_server_sending_twice_is_dated():
    days = [f"2026-11-{d:02d}" for d in range(1, 17)]
    browser = [5, 8, 4, 10, 6, 7, 9, 5, 6, 8, 4, 7, 9, 5, 6, 8]
    server = [b if i < 6 else 2 * b for i, b in enumerate(browser)]
    spb = sc.server_per_browser({"purchase_daily_by_source": [{"day": d, "server": s, "browser": b} for d, s, b in zip(days, server, browser)]})
    assert spb["changed_on"] == "2026-11-07" and spb["before"] == 1.0 and spb["after"] == 2.0 and spb["recent_median"] == 2.0
    assert spb["follows_browser"]
    one = sc.server_per_browser({"purchase_daily_by_source": [{"day": d, "server": b, "browser": b} for d, b in zip(days, browser)]})
    assert one["changed_on"] is None and one["recent_median"] == 1.0
