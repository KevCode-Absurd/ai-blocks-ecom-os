"""The owner's blind grades: the Phase 9 gate (+30% over plain Claude) counts these, not the Claude judges.

The newest bench run with at least MIN_ITEMS real answer pairs is the grading sheet. Each question shows two answers,
A and B, in an order fixed per question (its own seed, not the judges'), with card ids stripped so the agent cannot be
spotted. Which side is the agent never leaves this module until every question is graded. The owner gives each
answer his six grades (1 to 10); an answer's score is the mean of the six.

    python -m core.eval.owner_grades clients/<brand>                       # progress and the gate
    python -m core.eval.owner_grades clients/<brand> --ingest grades.json  # grades given elsewhere, then the gate

An ingest file is a list of {"qid": "Q01", "A": {"G1_useful": 8, ...}, "B": {...}, "note": "..."} (or {"grades": [...]}).
Grades are kept in evals/<run>/owner_grades.jsonl (the last entry per question wins); the gate goes to owner_gate.json.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import datetime
from pathlib import Path

MIN_ITEMS = 15
NEEDS_LIFT_PCT = 30.0
GRADE_KEYS = ["G1_useful", "G2_interpretable", "G3_depth", "G4_unique_insight", "G5_brand_fit", "G6_knowledge_use"]


def _bench():
    from core.eval import ask_bench
    return ask_bench


def _read(p: Path) -> dict | None:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _pairs(run: Path) -> list[dict]:
    """Questions in this run where both arms hold a real answer."""
    B = _bench()
    out = []
    for a in sorted(run.glob("Q*_agent.json")):
        qid = a.name.split("_")[0]
        ag, pl = _read(a), _read(run / f"{qid}_plain.json")
        if not ag or not pl or B.spent(ag) or B.spent(pl) or not (ag.get("answer") or "").strip() or not (pl.get("answer") or "").strip():
            continue
        out.append({"qid": qid, "question": ag.get("question") or "", "agent": ag["answer"], "plain": pl["answer"]})
    return out


def pick_run(root: Path, run: str | None = None) -> Path | None:
    ev = Path(root) / "evals"
    if run:
        p = ev / run
        return p if p.is_dir() else None
    runs = sorted((p for p in ev.glob("ask_bench_*") if p.is_dir()), key=lambda p: p.name, reverse=True) if ev.exists() else []
    return next((p for p in runs if len(_pairs(p)) >= MIN_ITEMS), None)


def agent_side(qid: str) -> str:
    return "A" if random.Random(f"owner-{qid}").random() < 0.5 else "B"


def _questions(root: Path) -> dict:
    meta = {}
    for f in sorted((Path(root) / "evals").glob("questions_*.json")):
        for q in _read(f) or []:
            meta[q["id"]] = q
    return meta


def _labels(root: Path) -> dict:
    B = _bench()
    try:
        B.configure(Path(root))
    except Exception:
        pass
    return {k: B.GRADE_TEMPLATES[k].format(brand=B.BRAND) for k in GRADE_KEYS}


def _grades_file(run: Path) -> Path:
    return run / "owner_grades.jsonl"


def given(run: Path) -> dict:
    """{qid: last entry} from the run's grades file."""
    f = _grades_file(run)
    out = {}
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                out[r["qid"]] = r
    return out


def sheet(root: Path, run: str | None = None) -> dict:
    """What the grading page shows: the questions with answers A and B (blind), the six grades, and what is done."""
    r = pick_run(root, run)
    if r is None:
        return {"run": None, "items": [], "grades": [], "gate": None,
                "note": f"No bench run with {MIN_ITEMS} answer pairs yet (python -m core.eval.ask_bench {Path(root).as_posix()})."}
    B = _bench()
    meta = _questions(root)
    done = given(r)
    items = []
    for p in _pairs(r):
        side = agent_side(p["qid"])
        a, b = (p["agent"], p["plain"]) if side == "A" else (p["plain"], p["agent"])
        q = meta.get(p["qid"], {})
        items.append({"qid": p["qid"], "question": q.get("q") or p["question"].strip("'\""), "who": q.get("who"),
                      "topic": q.get("topic"), "A": B.unmark(a), "B": B.unmark(b),
                      "done": {k: done[p["qid"]].get(k) for k in ("A", "B", "note", "at")} if p["qid"] in done else None})
    lab = _labels(root)
    return {"run": r.name, "items": items, "grades": [{"key": k, "label": lab[k]} for k in GRADE_KEYS],
            "min_items": MIN_ITEMS, "gate": gate(root, r.name, write=False)}


def _check(g: dict, side: str) -> dict:
    if not isinstance(g, dict):
        raise ValueError(f"answer {side}: give all six grades")
    out = {}
    for k in GRADE_KEYS:
        v = g.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 1 <= v <= 10 or int(v) != v:
            raise ValueError(f"answer {side}: {k} must be a whole number from 1 to 10")
        out[k] = int(v)
    return out


def save(root: Path, run: str, qid: str, a: dict, b: dict, by: str = "owner", note: str = "") -> dict:
    r = pick_run(root, run)
    if r is None:
        raise ValueError(f"no bench run {run!r}")
    if qid not in {p["qid"] for p in _pairs(r)}:
        raise ValueError(f"{qid} is not on the {r.name} grading sheet")
    rec = {"qid": qid, "A": _check(a, "A"), "B": _check(b, "B"), "note": (note or "").strip()[:2000], "by": by,
           "at": datetime.now().isoformat(timespec="seconds")}
    with _grades_file(r).open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    g = gate(root, r.name)
    return {"saved": qid, "graded": g["graded"], "of": g["of"], "gate": g}


def _mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 2) if xs else None


def gate(root: Path, run: str | None = None, write: bool = True) -> dict:
    """Unblind the owner's grades and test the gate: the agent's mean grade at least 30% above plain Claude's,
    over at least MIN_ITEMS graded questions. Which side was the agent is shown only once every question is graded."""
    r = pick_run(root, run)
    if r is None:
        return {"run": None, "graded": 0, "of": 0, "status": "no sheet"}
    pairs = _pairs(r)
    done = given(r)
    per = {"agent": {k: [] for k in GRADE_KEYS}, "plain": {k: [] for k in GRADE_KEYS}}
    overall = {"agent": [], "plain": []}
    wins = {"agent": 0, "plain": 0, "tie": 0}
    rows = []
    for p in pairs:
        g = done.get(p["qid"])
        if not g:
            continue
        side = agent_side(p["qid"])
        arm = {"A": "agent" if side == "A" else "plain", "B": "plain" if side == "A" else "agent"}
        sc = {}
        for s in ("A", "B"):
            for k in GRADE_KEYS:
                per[arm[s]][k].append(g[s][k])
            sc[arm[s]] = sum(g[s][k] for k in GRADE_KEYS) / len(GRADE_KEYS)
            overall[arm[s]].append(sc[arm[s]])
        w = "tie" if abs(sc["agent"] - sc["plain"]) < 1e-9 else ("agent" if sc["agent"] > sc["plain"] else "plain")
        wins[w] += 1
        rows.append({"qid": p["qid"], "agent_was": side, "agent": round(sc["agent"], 2), "plain": round(sc["plain"], 2), "winner": w})
    n, of = len(rows), len(pairs)
    ma, mp = _mean(overall["agent"]), _mean(overall["plain"])
    lift = round(100 * (ma / mp - 1), 1) if ma is not None and mp else None
    status = "waiting" if n < MIN_ITEMS else ("pass" if lift is not None and lift >= NEEDS_LIFT_PCT else "fail")
    out = {"run": r.name, "graded": n, "of": of, "min_items": MIN_ITEMS, "needs_lift_pct": NEEDS_LIFT_PCT,
           "agent_mean": ma, "plain_mean": mp, "lift_pct": lift, "wins": wins, "status": status,
           "by_grade": {k: {"agent": _mean(per["agent"][k]), "plain": _mean(per["plain"][k])} for k in GRADE_KEYS},
           "say": _say(status, n, of, ma, mp, lift, wins)}
    if n == of and n:
        out["reveal"] = rows                # every question graded: show which side was the agent
    if write:
        (r / "owner_gate.json").write_text(json.dumps({**out, "at": datetime.now().isoformat(timespec="seconds")},
                                                      ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def _say(status, n, of, ma, mp, lift, wins) -> str:
    if not n:
        return f"No grades yet: 0 of {of} questions."
    head = f"{n} of {of} questions graded. The agent averages {ma:.2f} and plain Claude {mp:.2f} on your six grades"
    head += f" ({'+' if lift >= 0 else ''}{lift:.1f}%); the agent wins {wins['agent']}, plain Claude {wins['plain']}, ties {wins['tie']}."
    if status == "waiting":
        return head + f" The gate needs at least {MIN_ITEMS} graded questions."
    return head + (f" The gate passes (needs +{NEEDS_LIFT_PCT:.0f}%)." if status == "pass"
                   else f" The gate does not pass yet (needs +{NEEDS_LIFT_PCT:.0f}%).")


def ingest(root: Path, path: Path, run: str | None = None, by: str = "owner") -> dict:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = doc.get("grades", doc) if isinstance(doc, dict) else doc
    r = pick_run(root, run or (doc.get("run") if isinstance(doc, dict) else None))
    if r is None:
        raise ValueError("no grading sheet for this brand")
    n = 0
    for x in rows:
        save(root, r.name, x["qid"], x["A"], x["B"], by=x.get("by", by), note=x.get("note", ""))
        n += 1
    return {"ingested": n, **gate(root, r.name)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.eval.owner_grades", description=__doc__.split("\n\n")[0])
    ap.add_argument("brand", type=Path)
    ap.add_argument("--run")
    ap.add_argument("--ingest", type=Path)
    ap.add_argument("--by", default="owner")
    a = ap.parse_args(argv)
    res = ingest(a.brand, a.ingest, a.run, a.by) if a.ingest else gate(a.brand, a.run)
    print(res.get("say") or json.dumps(res, ensure_ascii=False))
    if a.ingest:
        print(f"ingested {res['ingested']} questions into {res['run']}")
    return 0 if res.get("status") in ("pass", "waiting", "fail") else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
