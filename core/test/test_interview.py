"""Owner interview: cases are picked from the brand's own history, a sheet is written, answers become draft inputs.

Synthetic workspace only (no client data). No model calls: every test runs with use_model=False.
"""

from __future__ import annotations

import json
import shutil

import pandas as pd
import pytest

import core.expert as ex
from core.engine.tuning import Tuning
from core.engine.workspace import AGENT_DIR
from core.expert.interview_cases import pick, template_questions

CAMPS = {"100001": "TOF - Alpha", "100002": "TOF - Beta", "100003": "TOF - Gamma", "100004": "TOF - Delta",
         "100005": "TOF - Epsilon", "100006": "TOF - Zeta"}


def _events() -> list[dict]:
    return [
        {"campaign_id": "100001", "day": "2026-02-01", "action": "scale_up", "change_pct": 100, "old_budget": 1000, "new_budget": 2000,
         "actor": "Owner", "campaign_name": CAMPS["100001"], "pre_spend": 7000, "pre_roas": 4.0, "post_spend": 14000, "post_roas": 1.5,
         "acct_roas_change": 0.0, "marginal_roas": 0.5, "gp_change_7d": -90000, "verdict": "broke"},
        {"campaign_id": "100002", "day": "2026-02-10", "action": "scale_up", "change_pct": 50, "old_budget": 2000, "new_budget": 3000,
         "actor": "Owner", "campaign_name": CAMPS["100002"], "pre_spend": 7000, "pre_roas": 3.0, "post_spend": 10500, "post_roas": 3.2,
         "acct_roas_change": 0.0, "marginal_roas": 3.0, "gp_change_7d": 60000, "verdict": "paid"},
        {"campaign_id": "100003", "day": "2026-02-15", "action": "cut", "change_pct": -50, "old_budget": 2000, "new_budget": 1000,
         "actor": "Owner", "campaign_name": CAMPS["100003"], "pre_spend": 7000, "pre_roas": 3.0, "post_spend": 3500, "post_roas": 3.0,
         "acct_roas_change": 0.0, "marginal_roas": 3.5, "gp_change_7d": -40000, "verdict": "cut_a_payer"},
        {"campaign_id": "100004", "day": "2026-03-01", "action": "pause", "actor": "Owner", "campaign_name": CAMPS["100004"],
         "pre_spend": 7000, "pre_roas": 3.6, "verdict": "paused_a_winner", "pre14_roas": 3.5, "pre14_spend": 20000, "pre14_gp": 50000},
        {"campaign_id": "100005", "day": "2026-03-05", "action": "pause", "actor": "Owner", "campaign_name": CAMPS["100005"],
         "pre_spend": 7000, "pre_roas": 3.6, "verdict": "paused_a_winner", "pre14_roas": 3.5, "pre14_spend": 20000, "pre14_gp": 80000},
        {"campaign_id": "100006", "day": "2026-01-05", "action": "launch", "actor": "Owner", "campaign_name": CAMPS["100006"],
         "verdict": "never_paid", "first14_spend": 14000, "first14_roas": 0.8, "first14_gp": -8000, "lifetime_spend": 30000,
         "lifetime_roas": 0.9, "lifetime_gp": -20000},
    ]


def make_brand(root, replay=True):
    days = pd.date_range("2026-01-01", "2026-03-31")
    rows = []
    for cid, name in CAMPS.items():
        for d in days:
            sale = pd.Timestamp("2026-02-20") <= d <= pd.Timestamp("2026-02-25")
            rows.append({"date_start": d.date().isoformat(), "date_stop": d.date().isoformat(), "month": d.strftime("%Y-%m"),
                         "campaign_id": cid, "campaign_name": name, "spend": 1000.0, "purchases": 1.0,
                         "purchase_value": 6000.0 if sale else 3000.0})
    (root / "meta").mkdir(parents=True)
    pd.DataFrame(rows).to_csv(root / "meta" / "insights_campaign_daily.csv", index=False)
    log = [  # newest first, like the Meta export: Epsilon is switched off and straight back on (a toggle, not a pause)
        {"datetime_ist": "2026-03-05 11:56", "event_type": "Campaign status updated", "actor_id": 1, "actor_name": "Owner",
         "object_id": "100005", "object_name": CAMPS["100005"], "campaign_id": "", "old_value": "Inactive", "new_value": "Active"},
        {"datetime_ist": "2026-03-05 11:56", "event_type": "Campaign status updated", "actor_id": 1, "actor_name": "Owner",
         "object_id": "100005", "object_name": CAMPS["100005"], "campaign_id": "", "old_value": "Active", "new_value": "Inactive"},
        {"datetime_ist": "2026-03-01 10:00", "event_type": "Campaign status updated", "actor_id": 1, "actor_name": "Owner",
         "object_id": "100004", "object_name": CAMPS["100004"], "campaign_id": "", "old_value": "Active", "new_value": "Inactive"},
    ]
    pd.DataFrame(log).to_csv(root / "meta" / "activity_log.csv", index=False)
    (root / "inputs" / "business_tracker").mkdir(parents=True)
    pd.DataFrame([{"year": 2026, "event": "Test Sale", "start": "2026-02-20", "end": "2026-02-25", "type": "major", "notes": ""}]).to_csv(
        root / "inputs" / "business_tracker" / "sales_calendar.csv", index=False)
    if replay:
        dp = root / "outputs" / "decision-planner"
        dp.mkdir(parents=True)
        pd.DataFrame(_events()).to_csv(dp / "replay_events.csv", index=False)
        (dp / "replay_summary.json").write_text(json.dumps({"breakeven_roas": 2.0, "target_cpa_used": 5000}), encoding="utf-8")
    (root / "brand_brain").mkdir()
    return root


@pytest.fixture
def brand(tmp_path, monkeypatch):
    pack = tmp_path / "pack"
    pack.mkdir()
    shutil.copy(AGENT_DIR / "tuning.yaml", pack / "tuning.yaml")
    monkeypatch.setattr(ex, "AGENT_DIR", pack)
    monkeypatch.setattr(ex, "PACK_CARDS", tmp_path / "library" / "expert.jsonl")
    return make_brand(tmp_path / "brand")


def test_cases_are_picked_and_ranked_from_the_brands_own_history(brand):
    res = pick(brand, min_rupees=0)
    by = {c.get("campaign"): c for c in res["cases"]}
    assert by["TOF - Alpha"]["category"] == "raise_broke" and by["TOF - Alpha"]["rupees"] == 90000
    assert by["TOF - Beta"]["category"] == "raise_paid"
    assert by["TOF - Gamma"]["category"] == "cut_a_payer"
    assert by["TOF - Delta"]["category"] == "paused_winner" and by["TOF - Delta"]["rupees"] == 25000  # a week of 14-day profit
    assert by["TOF - Zeta"]["category"] == "launch_never_paid"
    assert "TOF - Epsilon" not in by  # switched off and on in the same minute: not a pause
    assert any(c["category"] == "sale" and c["sale"] == "Test Sale 2026" for c in res["cases"])
    ranked = [c["rupees"] for c in res["cases"] if c["rupees"] is not None]
    assert ranked == sorted(ranked, reverse=True)
    assert [c["id"] for c in res["cases"]] == [f"C{i:02d}" for i in range(1, len(res["cases"]) + 1)]
    unranked = [c for c in res["cases"] if c["rupees"] is None]
    assert unranked and all(c["category"] == "number" for c in unranked)
    assert res["cases"].index(unranked[0]) == len(ranked)  # numbers come after every ranked case
    alpha = by["TOF - Alpha"]
    text = "\n".join(alpha["evidence"])
    assert "1 Feb 2026" in text and "₹1,000 → ₹2,000 a day (+100%)" in text and "7 days before" in text

    # default bar: 1% of the last 365 days' spend (6 campaigns x ₹1,000 x 90 days = ₹5.4 lakh -> ₹5,000)
    dflt = pick(brand)
    assert dflt["min_rupees"] == 5000 and dflt["materiality"]["set_by"] == "default"
    high = pick(brand, min_rupees=50000)
    kept = {c.get("campaign") for c in high["cases"] if c["rupees"] is not None and c["category"] != "sale"}
    assert kept == {"TOF - Alpha", "TOF - Beta"} and high["left_out"]["n"] >= 3


def test_a_brand_with_less_history_gets_fewer_questions(tmp_path):
    root = make_brand(tmp_path / "thin", replay=False)
    res = pick(root, min_rupees=0)
    assert any("decision replay" in m for m in res["missing"])
    assert {c["category"] for c in res["cases"]} <= {"sale", "number"}
    for c in res["cases"]:
        assert template_questions(c)


def test_offline_sheet_has_evidence_and_blank_answer_slots(brand):
    md = ex.interview(brand, use_model=False, min_rupees=0)
    s = json.loads(md.with_suffix(".json").read_text(encoding="utf-8"))
    assert md.name.startswith("interview_") and s["phrased_by"].startswith("templates")
    qs = [q for c in s["cases"] for q in c["questions"]]
    assert qs and all(q["becomes"] in ex.TYPES and q["answer"] == "" and q["id"].startswith("C") for q in qs)
    assert all(q["knob"] for q in qs if q["becomes"] == "threshold")
    text = md.read_text(encoding="utf-8")
    assert "TOF - Alpha" in text and "1 Feb 2026" in text and "₹90,000" in text
    assert text.count("<!-- end answer ") == len(qs)
    for word in ("case_label", "verdict", "replay", "knob"):  # no internal labels for the owner
        assert word not in text
    assert ex.interview(brand, use_model=False).name != md.name  # a second run in the same minute never overwrites


def _fill_md(md, qid, answer):
    t = md.read_text(encoding="utf-8")
    start = t.index(f"<!-- answer {qid}:")
    start = t.index("-->", start) + 3
    end = t.index(f"<!-- end answer {qid} -->")
    md.write_text(t[:start] + "\n" + answer + "\n" + t[end:], encoding="utf-8")


def test_answers_become_draft_inputs_linked_to_their_case(brand):
    md = ex.interview(brand, use_model=False, min_rupees=0)
    jp = md.with_suffix(".json")
    s = json.loads(jp.read_text(encoding="utf-8"))
    alpha = next(c for c in s["cases"] if c.get("campaign") == "TOF - Alpha")
    scale = next(c for c in s["cases"] if c.get("knob") == "decisions.max_scale_pct_48h")
    window = next(c for c in s["cases"] if c.get("knob") == "decisions.replay_window_days")
    alpha["questions"][0]["answer"] = "ROAS was 4 and I thought it could take double. It could not."
    scale["questions"][0]["answer"] = "30"
    window["questions"][0]["answer"] = "I give a change 10 days."
    jp.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    _fill_md(md, alpha["questions"][1]["id"], "I would hold until 7 days of ROAS above 3.")

    rep = ex.answers(brand, jp.name, use_model=False)
    assert len(rep["added"]) == 4 and not rep["conflicts"]
    n_q = sum(len(c["questions"]) for c in s["cases"])
    assert len(rep["open"]) == n_q - 4  # empty answers are skipped and listed
    st = {e["id"]: e for e in ex.state(brand)}
    first = st[rep["added"][0]["input"]]
    assert first["status"] == "draft" and first["type"] == alpha["questions"][0]["becomes"]
    assert first["source"] == f"interview {s['stamp']} case {alpha['id']} question {alpha['questions'][0]['id']}"
    assert first["case"]["id"] == alpha["id"] and first["case"]["evidence"] == alpha["evidence"]
    assert first["raw"].startswith("ROAS was 4")
    rule = next(st[a["input"]] for a in rep["added"] if a["id"] == alpha["questions"][1]["id"])
    assert rule["type"] == "rule" and rule["structured"]["claim"].startswith("I would hold")
    back = json.loads(jp.read_text(encoding="utf-8"))
    assert next(c for c in back["cases"] if c["id"] == alpha["id"])["questions"][1]["input_id"] == rule["id"]

    again = ex.answers(brand, md.name, use_model=False)  # the .md name works too; nothing is added twice
    assert not again["added"] and len(again["already"]) == 4

    _fill_md(md, alpha["questions"][1]["id"], "Hold until 10 days above 3.")
    third = ex.answers(brand, jp.name, use_model=False)
    assert third["replaced"] == [rule["id"]] and len(third["added"]) == 1
    assert {e["id"]: e for e in ex.state(brand)}[rule["id"]]["status"] == "rejected"

    # the usual confirm -> compile flow applies: the owner's number reaches the brand's tuning, within the pack's ranges
    ths = {a["id"]: a["input"] for a in rep["added"] if a["type"] == "threshold"}
    for eid in ths.values():
        ex.set_status(brand, eid, "confirmed")
    out = ex.compile_all(brand)
    assert Tuning(brand).get("decisions.replay_window_days") == 10
    assert ths[scale["questions"][0]["id"]] in [r["id"] for r in out["refused"]]  # 30% breaks the hard 20%-in-48h rule
    assert Tuning(brand).get("decisions.max_scale_pct_48h") == 20


def test_model_questions_with_invented_numbers_are_refused(brand):
    res = pick(brand, min_rupees=0)
    c = next(x for x in res["cases"] if x.get("campaign") == "TOF - Alpha")
    c["questions"] = template_questions(c, res["sym"], res["basis"]["breakeven_roas"])
    ok = [{"ask": "On 1 Feb 2026 you doubled it (+100%). What did you see that day?", "becomes": "case_label"}]
    assert ex._phrase_ok(c, ok)[0]["becomes"] == "case_label"
    assert ex._phrase_ok(c, [{"ask": "Why did you raise it by 35%?", "becomes": "case_label"}]) is None
    assert ex._phrase_ok(c, [{"ask": "What did you see?", "becomes": "made_up_type"}]) is None
