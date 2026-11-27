"""The owner's blind grading sheet and the +30% gate (core/eval/owner_grades.py), on a synthetic bench run.
No network, no client data."""

from __future__ import annotations

import json

import pytest

from core.eval import owner_grades as O

K = O.GRADE_KEYS


def _bench(root, n=16, spent=("Q17",)):
    run = root / "evals" / "ask_bench_01jan"
    run.mkdir(parents=True)
    qs = []
    for i in range(1, n + 2):
        qid = f"Q{i:02d}"
        qs.append({"id": qid, "who": "owner", "topic": "budget", "q": f"Question {i}?"})
        agent = f"Agent answer {i}. Pause it (MB-EO-0037). Expert rule MB-BS-0173 says so."
        if qid in spent:
            agent = "You've hit your usage limit. Your limit resets at 5pm."
        (run / f"{qid}_agent.json").write_text(json.dumps({"question": f"'Question {i}?'", "answer": agent}), encoding="utf-8")
        (run / f"{qid}_plain.json").write_text(json.dumps({"answer": f"Plain answer {i}."}), encoding="utf-8")
    (root / "evals" / "questions_01jan.json").write_text(json.dumps(qs), encoding="utf-8")
    return run


def _grades(agent: int, plain: int, qid: str) -> tuple[dict, dict]:
    a, p = {k: agent for k in K}, {k: plain for k in K}
    return (a, p) if O.agent_side(qid) == "A" else (p, a)


def test_sheet_is_blind_and_skips_spent_answers(tmp_path):
    _bench(tmp_path)
    s = O.sheet(tmp_path)
    assert s["run"] == "ask_bench_01jan" and len(s["items"]) == 16           # Q17 holds a plan-limit message
    assert "Q17" not in {x["qid"] for x in s["items"]}
    assert [g["key"] for g in s["grades"]] == K
    text = json.dumps(s)
    assert "MB-EO-0037" not in text and "MB-BS-0173" not in text            # card ids would give the agent away
    assert all(set(x) == {"qid", "question", "who", "topic", "A", "B", "done"} for x in s["items"])
    assert "agent_was" not in text and "reveal" not in text                 # which side is the agent stays hidden
    sides = {O.agent_side(x["qid"]) for x in s["items"]}
    assert sides == {"A", "B"}                                               # the agent is not always on one side
    q = s["items"][0]
    assert (q["A"].startswith("Agent")) == (O.agent_side(q["qid"]) == "A")


def test_bad_grades_are_refused(tmp_path):
    _bench(tmp_path)
    good = {k: 7 for k in K}
    with pytest.raises(ValueError, match="whole number from 1 to 10"):
        O.save(tmp_path, "ask_bench_01jan", "Q01", {**good, "G3_depth": 11}, good)
    with pytest.raises(ValueError, match="whole number"):
        O.save(tmp_path, "ask_bench_01jan", "Q01", {k: 7 for k in K[:5]}, good)
    with pytest.raises(ValueError, match="not on the"):
        O.save(tmp_path, "ask_bench_01jan", "Q17", good, good)


def test_gate_waits_for_fifteen_then_passes_at_thirty_percent(tmp_path):
    _bench(tmp_path)
    items = [x["qid"] for x in O.sheet(tmp_path)["items"]]
    for qid in items[:14]:
        O.save(tmp_path, "ask_bench_01jan", qid, *_grades(8, 6, qid))
    g = O.gate(tmp_path)
    assert g["status"] == "waiting" and g["graded"] == 14 and "reveal" not in g
    assert g["lift_pct"] == pytest.approx(33.3, abs=0.1)
    O.save(tmp_path, "ask_bench_01jan", items[14], *_grades(8, 6, items[14]))
    g = O.gate(tmp_path)
    assert g["status"] == "pass" and g["wins"]["agent"] == 15 and "reveal" not in g   # one question still ungraded
    O.save(tmp_path, "ask_bench_01jan", items[15], *_grades(6, 6, items[15]))
    g = O.gate(tmp_path)
    assert g["graded"] == g["of"] == 16 and len(g["reveal"]) == 16 and g["wins"]["tie"] == 1
    assert {r["agent_was"] for r in g["reveal"]} == {"A", "B"}
    assert json.loads((tmp_path / "evals" / "ask_bench_01jan" / "owner_gate.json").read_text(encoding="utf-8"))["status"] == "pass"


def test_regrade_replaces_and_twenty_percent_fails(tmp_path):
    _bench(tmp_path)
    items = [x["qid"] for x in O.sheet(tmp_path)["items"]]
    for qid in items:
        O.save(tmp_path, "ask_bench_01jan", qid, *_grades(9, 5, qid))
    for qid in items:                                                         # the owner changes his mind: last entry wins
        O.save(tmp_path, "ask_bench_01jan", qid, *_grades(6, 5, qid))
    g = O.gate(tmp_path)
    assert g["lift_pct"] == pytest.approx(20.0) and g["status"] == "fail"
    assert g["by_grade"]["G1_useful"] == {"agent": 6.0, "plain": 5.0}


def test_ingest_from_a_file(tmp_path):
    _bench(tmp_path)
    rows = []
    for x in O.sheet(tmp_path)["items"]:
        a, b = _grades(9, 6, x["qid"])
        rows.append({"qid": x["qid"], "A": a, "B": b, "note": "ok"})
    f = tmp_path / "grades.json"
    f.write_text(json.dumps({"run": "ask_bench_01jan", "grades": rows}), encoding="utf-8")
    assert O.main([str(tmp_path), "--ingest", str(f)]) == 0
    g = O.gate(tmp_path, write=False)
    assert g["graded"] == 16 and g["status"] == "pass" and g["lift_pct"] == pytest.approx(50.0)


def test_no_sheet_without_enough_pairs(tmp_path):
    _bench(tmp_path, n=10)
    s = O.sheet(tmp_path)
    assert s["run"] is None and s["items"] == [] and "15 answer pairs" in s["note"]
