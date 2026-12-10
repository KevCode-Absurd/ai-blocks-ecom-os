"""PRD 24: this week's moves (core/engine/weekly_moves.py): budget moves by profit, creative refresh dates, briefs
from winning elements, the purchase check and the holdout planner. Offline: fake profit, ad rows, lift and writer."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from core.console import desk_routes
from core.engine import desk_common, weekly_moves as W
from core.orchestrator import board


def _camp(cid, name, spend, gp, purchases=10):
    return {"campaign_id": cid, "campaign": name, "live": True, "spend": spend, "gross_profit": gp,
            "profit_after_ads": gp - spend, "profit_roas": gp / spend, "purchases": purchases, "roas": 3.0}


def _profit(*camps, mvs=None):
    return {"breakeven_roas": 4.0, "campaigns": list(camps), "meta_vs_store": mvs or []}


def test_budget_moves_shift_from_loser_to_winner_by_twenty_percent():
    p = _profit(_camp("1", "Prospecting A", 70000, 98000), _camp("2", "Retarget B", 35000, 21000), _camp("3", "Tiny", 500, 100))
    res = W.budget_moves(Path("."), date(2026, 12, 10), profit=p, budget_of=lambda cid: {"1": 10000.0, "2": 5000.0}.get(cid))
    v = {c["campaign_id"]: c["verdict"] for c in res["campaigns"]}
    assert v == {"1": "winner", "2": "loser", "3": "small"}
    m = {x["action"]: x for x in res["moves"]}
    assert m["shift_out"]["campaign_id"] == "2" and m["shift_out"]["budget_after"] == 4000  # 20% of its 5,000 budget
    assert m["shift_in"]["campaign_id"] == "1" and m["shift_in"]["budget_after"] == 11000
    assert m["shift_out"]["weekly_profit_effect"] == round(1000 * 7 * (1.4 - 0.6))
    assert res["from"] == "2026-12-03" and res["to"] == "2026-12-09"


def test_budget_moves_cut_losers_when_nothing_wins_and_scale_a_lone_winner():
    cut = W.budget_moves(Path("."), date(2026, 12, 10), profit=_profit(_camp("1", "A", 70000, 46000), _camp("2", "B", 50000, 36500)),
                         budget_of=lambda cid: None)
    assert [x["action"] for x in cut["moves"]] == ["reduce", "reduce"] and cut["moves"][0]["campaign_id"] == "1"
    assert not cut["moves"][0]["has_budget"] and cut["moves"][0]["budget_now"] == 10000  # falls back to daily spend
    up = W.budget_moves(Path("."), date(2026, 12, 10), profit=_profit(_camp("1", "A", 70000, 98000)), budget_of=lambda cid: 10000.0)
    assert [x["action"] for x in up["moves"]] == ["scale"] and up["moves"][0]["budget_after"] == 12000


def test_budget_cards_post_once_a_day_and_a_yes_runs_the_guarded_change(tmp_path, monkeypatch):
    moves = W.budget_moves(tmp_path, date(2026, 12, 10), profit=_profit(_camp("11", "A", 70000, 46000)), budget_of=lambda c: 8000.0)["moves"]
    W.post_budget_cards(tmp_path, moves, date(2026, 12, 10))
    W.post_budget_cards(tmp_path, moves, date(2026, 12, 10))
    cards = [c for c in board.list_cards(tmp_path) if c["kind"] == "budget_move"]
    assert len(cards) == 1 and cards[0]["payload"]["budget_after"] == 6400
    seen = {}
    from core.console import controls
    monkeypatch.setattr(controls, "create", lambda root, body, by="owner", executor=None: seen.update(body) or {"status": "dry_run", "result": "Dry run: written out."})
    out = W.execute_budget_move(tmp_path, {**cards[0], "approved_by": "owner"})
    assert out["ok"] and seen == {"level": "campaign", "entity_id": "11", "action": "budget", "value": 6400}
    no_own = W.execute_budget_move(tmp_path, {"payload": {**cards[0]["payload"], "has_budget": False}})
    assert not no_own["ok"] and "ad sets" in no_own["result"]


def _rows(ad, start: date, ctrs, imp=4000, freq=None):
    return [{"date": (start + timedelta(days=i)).isoformat(), "ad_id": ad, "ad_name": f"Ad {ad}", "impressions": imp,
             "link_clicks": imp * c, "spend": 900.0, "frequency": (freq or [1.5] * len(ctrs))[i]} for i, c in enumerate(ctrs)]


def test_fatigue_dates_project_when_the_click_rate_falls_to_seventy_percent():
    start = date(2026, 11, 20)
    falling = _rows("1", start, [0.03, 0.031, 0.03, 0.029, 0.028, 0.027, 0.026, 0.025, 0.024, 0.023, 0.0225, 0.022, 0.0215, 0.021, 0.0212, 0.0215, 0.022, 0.0225, 0.023, 0.0235])
    tired = _rows("2", start, [0.03] * 8 + [0.018] * 12)
    steady = _rows("3", start, [0.02] * 20, freq=[1.0] * 16 + [3.8] * 4)
    res = W.fatigue_dates(Path("."), date(2026, 12, 10), rows=falling + tired + steady)
    a = {x["ad_id"]: x for x in res["ads"]}
    assert a["2"]["status"] == "now" and a["2"]["refresh_on"] == "2026-12-10"
    assert a["3"]["status"] == "fresh" and a["3"]["high_frequency"]
    assert res["ads"][0]["ad_id"] == "2" and res["tired_now"] >= 1
    assert res["as_of"] == "2026-12-09"


def test_briefs_come_from_firm_winners_and_need_the_writer(tmp_path):
    from core.test.test_seo_desk import _seed_example_brand
    root = _seed_example_brand(tmp_path / "a")
    ci = root / "outputs" / "creative-intel"
    ci.mkdir(parents=True, exist_ok=True)
    better = [
        "[by placement x format] hook, problem first, instagram feed, video: index 1.90 (1.4-2.2), 30 units, Rs 5L spend, ROAS 5.1",
        "[by placement x format] proof, customer review, facebook feed, video: index 1.70 (1.3-2.0), 30 units, Rs 4L spend, ROAS 4.8",
        "[by placement x format] format, carousel, instagram feed, image: index 1.50 (1.2-1.8), 30 units, Rs 3L spend, ROAS 4.2",
        "[by placement x format] talent age, none, facebook feed, video: index 2.50 (1.2-1.8), 30 units, Rs 3L spend, ROAS 4.2",
    ]
    (ci / "element_winners.json").write_text(json.dumps({"better": better}), encoding="utf-8")
    wins = W.winning_elements(root)
    assert [w["element"] for w in wins] == ["hook", "proof", "format"]  # "none" values are not a brief
    off = W.write_briefs(root, today=date(2026, 12, 14))
    assert not off["written"] and len(off["combos"]) == 3 and off["note"]
    briefs = {"briefs": [{"name": f"B{i}", "hook_line": "Cold coffee by ten?", "concept": "A desk at 4 pm.", "format": "video 20s 4:5",
                          "elements_used": ["hook: problem first"], "why": "Builds on the hook winner."} for i in range(3)]}
    res = W.write_briefs(root, writer=lambda *a, **k: json.dumps(briefs), checker=lambda *a, **k: json.dumps({"issues": []}), today=date(2026, 12, 14))
    assert res["written"] and len(res["briefs"]) == 3 and res["week"] == "2026-W51"
    W.send_brief(root, "2026-W51", 1)
    cards = [c for c in board.list_cards(root) if c["kind"] == "creative_brief"]
    assert len(cards) == 1 and "B1" in cards[0]["title"]
    with pytest.raises(ValueError):
        W.send_brief(root, "2026-W51", 9)


def test_purchase_check_flags_double_counting_and_silence():
    today = date(2026, 12, 10)
    mvs = []
    for i in range(28):
        d = (today - timedelta(days=28 - i)).isoformat()
        meta, store = 4, 10
        if i == 20:
            meta, store = 14, 9        # Meta counts more than the store took
        if i in (25, 26):
            meta = 0                   # nothing reaches Meta while the store sells
        mvs.append({"date": d, "meta_purchases": meta, "store_orders": store, "spend": 20000})
    res = W.purchase_check(Path("."), today, profit={"meta_vs_store": mvs})
    kinds = {f["kind"] for f in res["flags"]}
    assert {"over", "silent"} <= kinds
    assert next(x for x in res["days"] if x["meta"] == 14)["status"] == "over"
    ok = W.purchase_check(Path("."), today, profit={"meta_vs_store": [{**m, "meta_purchases": 4, "store_orders": 10} for m in mvs]})
    assert ok["flags"] == [] and ok["share_7d"] == 40


def test_holdout_plan_picks_the_cheapest_test_that_reads_and_dates_it():
    lift = {"tests": [], "design": {
        "geo": {"ready": False, "needs_data": "Orders carry no region.", "why": {"label": "Geo holdout"}},
        "lift": {"ready": True, "why": {"label": "Meta Conversion Lift", "what": "Meta holds out people."},
                 "options": [{"holdout": 0.1, "days": 28, "detects_half_of_meta": True, "net_profit_effect": 100},
                             {"holdout": 0.1, "days": 21, "detects_half_of_meta": True, "net_profit_effect": 50},
                             {"holdout": 0.05, "days": 14, "detects_half_of_meta": False}]}}}
    p = W.holdout_plan(Path("."), date(2026, 12, 10), lift=lift)
    assert p["ready"] and p["kind"] == "lift" and p["option"]["days"] == 21
    assert p["start"] == "2026-12-14" and p["end"] == "2027-01-03" and p["read_on"] == "2027-01-10"
    assert p["blocked"][0]["kind"] == "geo" and "region" in p["blocked"][0]["needs"]
    none = W.holdout_plan(Path("."), date(2026, 12, 10), lift={"design": {"geo": {"ready": False, "needs_data": "x"}}})
    assert not none["ready"] and none["blocked"]


def test_tick_runs_once_a_day_after_eight_and_feeds_the_brief(tmp_path, monkeypatch):
    st = {"budget": {"moves": []}, "fatigue": {"tired_now": 2, "soon": 1, "as_of": "2026-12-09"},
          "purchases": {"flags": [{"kind": "over", "date": "2026-12-08", "text": "Meta counted 14; the store took 9."}]},
          "winning_elements": []}
    monkeypatch.setattr(W, "state", lambda root, today=None: st)
    assert not W.tick(tmp_path, datetime(2026, 12, 10, 7, 0))["ran"]
    assert W.tick(tmp_path, datetime(2026, 12, 10, 9, 0))["ran"]
    assert not W.tick(tmp_path, datetime(2026, 12, 10, 15, 0))["ran"]
    q = desk_common.read_json(tmp_path / "outputs" / "weekly_moves" / "owner_queue.json", {})
    assert {i["title"] for i in q["items"]} == {"Meta's purchase count does not match the store", "2 ads are tired now"}


def test_routes_are_registered():
    desk_routes.load()
    assert "desk/moves/state" in desk_routes.GET
    for p in ("desk/moves/budget/propose", "desk/moves/briefs/write", "desk/moves/briefs/send", "desk/moves/fatigue/brief", "desk/moves/holdout/save"):
        assert p in desk_routes.POST
    assert board.KIND_LABEL["budget_move"] == "Budget move"
