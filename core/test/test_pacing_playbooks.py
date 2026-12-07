"""Month pacing (core/engine/pacing.py) and sale playbooks (core/engine/playbooks.py), on a small made-up brand in a
tmp folder, plus a read of the real brand (nothing written).

The test brand: Meta spend 1,000 a day, 2,000 on Saturdays, doubled on sale days; sales 5x spend. Data to 19 Sep 2026.
Calendar: Diwali sales 2024 and 2025 (8 days before the festival day both years), Valentine's Day 2026."""

from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import pytest
import yaml

from core.engine import pacing as pc
from core.engine import playbooks as pb

UNTIL = pd.Timestamp("2026-09-19")
REAL = Path(__file__).resolve().parents[2] / "clients" / "brand-01"
CAL = pd.DataFrame([
    {"event_name": "Diwali / festive sale 2024", "start_date": "2024-10-24", "end_date": "2024-11-02", "event_type": "sale",
     "discount_pct": 15, "is_sale": True, "status": "confirmed", "gift_min_order": 30000},
    {"event_name": "Diwali / festive sale 2025", "start_date": "2025-10-12", "end_date": "2025-10-21", "event_type": "sale",
     "discount_pct": 20, "is_sale": True, "status": "confirmed", "gift_min_order": None},
    {"event_name": "Valentine's Day 2026", "start_date": "2026-02-05", "end_date": "2026-02-14", "event_type": "sale",
     "discount_pct": 15, "is_sale": True, "status": "confirmed", "gift_min_order": None},
    {"event_name": "Old idea 2026", "start_date": "2026-09-25", "end_date": "2026-09-27", "event_type": "sale",
     "discount_pct": 10, "is_sale": True, "status": "rejected", "gift_min_order": None},
])


def spend_on(d: pd.Timestamp) -> float:
    s = 2000.0 if d.day_of_week == 5 else 1000.0
    sale = any(pd.Timestamp(r.start_date) <= d <= pd.Timestamp(r.end_date) for r in CAL[CAL.status == "confirmed"].itertuples())
    return s * (2 if sale else 1)


_UNSET = object()
_DEFAULT_TARGET = {"spend": 40000, "revenue": 150000}


def make_brand(root: Path, target: object = _UNSET, tracker: bool = False) -> Path:
    if target is _UNSET:
        target = dict(_DEFAULT_TARGET)
    inp = root / "inputs"
    inp.mkdir(parents=True)
    CAL.to_csv(inp / "sales_calendar.csv", index=False)
    if target:
        (inp / "pacing.yaml").write_text(yaml.safe_dump({"months": {"2026-09": target}}), encoding="utf-8")
    days = pd.date_range("2024-09-01", UNTIL, freq="D")
    sp = [spend_on(d) for d in days]
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    con.execute("CREATE SCHEMA safe")
    con.execute("CREATE SCHEMA raw")
    con.register("m", pd.DataFrame({"date": days, "level": "account", "entity_id": "act", "spend": sp}))
    con.execute("CREATE TABLE main.meta_daily_insights AS SELECT * FROM m")
    con.register("o", pd.DataFrame({"date": days, "revenue": [5 * x for x in sp], "gross_profit": [1.5 * x for x in sp]}))
    con.execute("CREATE TABLE safe.orders_daily AS SELECT * FROM o")
    if tracker:
        con.execute("CREATE TABLE raw.biz_targets AS SELECT '2026-09' AS month, 50000 AS planned_total_ad_spend, "
                    "200000 AS sales_target, 'Sale' AS key_event")
        con.execute("CREATE TABLE raw.biz_monthly_tracker AS SELECT * FROM (VALUES ('2026-06', 1000, 800), ('2026-07', 1000, 800), "
                    "('2026-08', 1000, 800)) t(month, ads_spend, facebook_spend)")
    con.close()
    return root


@pytest.fixture()
def brand(tmp_path):
    return make_brand(tmp_path / "b")


def test_weekday_and_sale_weights_come_from_the_brands_own_days(brand):
    hist = pc.history(brand)
    days = pd.date_range("2026-09-01", "2026-09-30", freq="D")
    w, how = pc.weights(hist, CAL, days, "spend", 182, UNTIL)
    assert how["weekday"][5] == pytest.approx(2 * 7 / 8, rel=0.05)     # Saturday 2,000 vs an average of 8,000/7
    assert how["sale_weight_from"] == "default" and how["sale_weight"] == 1.5    # no sale day in the last 182 days
    w, how = pc.weights(hist, CAL, days, "spend", 400, UNTIL)
    assert how["sale_weight_from"] == "your sale days" and how["sale_weight"] == pytest.approx(2.0, rel=0.15)
    assert w[pd.Timestamp("2026-09-26")] > w[pd.Timestamp("2026-09-25")]   # a Saturday weighs more
    assert how["sale_days_this_month"] == 0                                 # the rejected row is ignored


def test_pace_projection_alert_and_capped_proposal(brand):
    d = pc.pacing(brand)
    sp = d["spend"]
    assert d["month"] == "2026-09" and d["as_of"] == "2026-09-19" and d["targets"]["source"] == "inputs/pacing.yaml"
    actual = sum(spend_on(x) for x in pd.date_range("2026-09-01", UNTIL))
    assert sp["to_date"] == round(actual) and sp["days_done"] == 19 and sp["days_left"] == 11
    assert sp["days"][-1]["pace"] == 40000                                  # the pace line ends on the target
    assert sp["projected"] == pytest.approx(actual + 11 * 8000 / 7, rel=0.03)   # the last 7 days' rate, 11 more days
    assert sp["state"] == "under" and d["alert"]["kind"] == "under"
    t = [x for x in d["proposals"] if x["action"] == "pace_budget"][0]
    assert t["cut_pct"] == 20 and t["proposal_only"] and t["dry_run"]       # one 20% step at most
    assert t["ticket_id"] == "T-2026-09-20-P01"
    assert d["revenue"]["target"] == 150000 and d["profit"]["to_date"] == pytest.approx(0.5 * actual, rel=0.01)


def test_on_pace_when_the_target_matches(tmp_path):
    days = pd.date_range("2026-09-01", "2026-09-30")
    b = make_brand(tmp_path / "b", {"spend": sum(spend_on(x) for x in days)})
    d = pc.pacing(b)
    assert d["spend"]["state"] == "on_pace" and not [x for x in d["proposals"] if x["action"] == "pace_budget"]


def test_targets_fall_back_to_the_tracker_then_to_the_last_three_months(tmp_path):
    b = make_brand(tmp_path / "t", target=None, tracker=True)
    t = pc.pacing(b)["targets"]
    assert t["spend_all_channels"] == 50000 and t["meta_share"] == pytest.approx(0.8) and t["spend"] == 40000
    assert "business tracker" in t["source"] and t["revenue"] == 200000
    n = make_brand(tmp_path / "n", target=None)
    t = pc.pacing(n)["targets"]
    assert t["set"] is False and "no target set" in t["source"] and t["spend"] > 0


def test_playbooks_learn_from_past_sales_and_date_the_next_diwali(brand):
    d = pc.pacing(brand)
    names = [p["name"] for p in d["playbooks"]]
    assert "Diwali / festive sale 2026" in names
    dw = next(p for p in d["playbooks"] if p["name"] == "Diwali / festive sale 2026")
    assert dw["start"] == "2026-10-31" and dw["source"] == "expected"     # festival day 8 Nov, 8 days before, as in past years
    assert dw["learned"] and len(dw["past_sales"]) == 2
    ph = {x["id"]: x for x in dw["phases"]}
    assert ph["launch"]["from"] == "learned" and 1.7 < ph["launch"]["mult"] < 2.3
    assert 0.8 < ph["warm_up"]["mult"] < 1.2 and 0.8 < ph["cool_down"]["mult"] < 1.2
    kinds = {s["kind"] for s in dw["steps"]}
    assert kinds == {"offer", "creative", "check", "budget"}
    assert dw["steps"][0]["date"] == "2026-10-10" and "18% off" in dw["steps"][0]["text"]   # median of 15% and 20%
    assert any(r["id"] == "wider_kill" for r in dw["rules"]) and any(r["id"] == "learning" for r in dw["rules"])
    assert "Old idea 2026" not in names                                      # rejected rows never get a plan
    tk = [t for t in d["proposals"] if t["action"] == "sale_budget_plan"]
    assert tk and all(t["proposal_only"] and t["dry_run"] for t in tk)
    assert [x["phase"] for x in tk[0]["schedule"]][:2] == ["warm_up", "launch"]


def test_a_picked_template_without_history_says_default(brand):
    r = pb.pick(brand, "wedding_season", True)
    assert r["picked"] == ["wedding_season"]
    assert yaml.safe_load((brand / "inputs" / "sale_playbooks.yaml").read_text(encoding="utf-8"))["picked"] == ["wedding_season"]
    d = pc.pacing(brand)
    w = next(p for p in d["playbooks"] if p["template"] == "wedding_season")
    assert w["start"] == "2026-11-20" and w["source"] == "template" and not w["learned"]
    assert all(x["from"] == "default" for x in w["phases"]) and "pack defaults" in w["learned_label"]
    assert next(t for t in d["templates"] if t["id"] == "wedding_season")["picked"]
    pb.pick(brand, "wedding_season", False)
    assert not any(p["template"] == "wedding_season" for p in pc.pacing(brand)["playbooks"])
    with pytest.raises(ValueError):
        pb.pick(brand, "not_a_template", True)


def test_templates_cover_the_generic_sales_and_their_dates():
    ids = {t["id"] for t in pb.TEMPLATES}
    assert ids == {"diwali", "dhanteras", "wedding_season", "bfcm", "eoss", "valentines", "akshaya_tritiya"}
    assert pb.TPL["bfcm"]["window"](2026) == (date(2026, 11, 27), date(2026, 11, 30))   # Thanksgiving 26 Nov 2026
    assert pb.TPL["dhanteras"]["window"](2027) == (date(2027, 10, 24), date(2027, 10, 27))


def test_propose_saves_tickets_only_in_outputs(brand):
    r = pc.propose(brand)
    assert r["dry_run"] and (brand / "outputs" / "pacing" / "tickets.json").exists() and r["saved"] >= 1


def test_real_brand_paces_from_its_own_goals_and_data():
    if not (REAL / "warehouse.duckdb").exists():
        return
    before = sorted(p.name for p in (REAL / "inputs").iterdir())
    d = pc.pacing(REAL)
    assert d["spend"]["to_date"] > 0 and d["spend"]["state"] in ("over", "under", "on_pace", "none")
    assert len(d["spend"]["days"]) in (28, 29, 30, 31)
    assert sorted(p.name for p in (REAL / "inputs").iterdir()) == before
    assert not (REAL / "outputs" / "pacing").exists()
