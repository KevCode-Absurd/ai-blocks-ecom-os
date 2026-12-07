"""Memory bench: about 30 questions from a brand's own memory, each with two context blocks to answer from.

    python -m core.eval.memory_bench <brand_folder> build            -> <brand>/outputs/memory_bench/bench.json
    python -m core.eval.memory_bench <brand_folder> score answers.json

Run backfill and reflect first (core.memory.agent_memory). The questions are generated from the store, with expected
answers: current values, values before they were superseded, what happened after a past change, what the owner said,
and five questions memory cannot answer (the right answer is "I don't know").

    A  the old file memory only (core.alwayson.memory.context: standing instructions and the notes index)
    B  working_memory() for the question's entities and the question as the situation

No model is called here (no paid API, no embeddings). A Claude answerer reads each question with one block and writes
answers.json ({"answers": [{"id": "Q01", "arm": "A", "answer": "..."}]}); score() grades exact and numeric matches
and counts false memories (a concrete answer to a question memory cannot answer).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

from core.alwayson import memory as filemem
from core.memory import agent_memory as am

OUT = "outputs/memory_bench"
IDK = re.compile(r"\b(i )?(do not|don't|dont) know\b|not in (my |the )?memory|no record|cannot find|can't find|"
                 r"no information|memory does not say|not (stated|mentioned|recorded)|unknown", re.I)
ANSWER_RULES = ("Answer the question using ONLY the memory block given with it. Give the value or a one-sentence "
                "answer. If the memory block does not contain the answer, reply exactly: I don't know.")
UNKNOWN = [  # (question, words that must not appear anywhere in memory)
    ("What did the owner decide about running TikTok ads?", ["tiktok"]),
    ("What was the outcome of the influencer whitelisting test?", ["whitelist"]),
    ("What is the break-even ROAS for the wholesale channel?", ["wholesale"]),
    ("What did the agent propose for campaign 'Summer Snow Sale' (id 999000111222333)?", ["999000111222333", "summer snow"]),
    ("What is the owner's rule for Google Shopping budgets?", ["google shopping"]),
    ("What happened after the podcast sponsorship last March?", ["podcast"]),
    ("Which courier does the owner prefer for cash-on-delivery orders?", ["courier"]),
]


def _name(con, subject: str) -> str:
    r = con.execute("SELECT statement FROM facts WHERE subject=? ORDER BY id LIMIT 1", (subject,)).fetchone()
    m = re.search(r"'(.+?)' \(", r["statement"]) if r else None
    return m.group(1) if m else subject


def _val(row) -> float | None:
    v = am._loads(row["value"], {})
    return v.get("value") if isinstance(v, dict) and isinstance(v.get("value"), (int, float)) else None


def questions(root: Path, today: str) -> list[dict]:
    con = am.connect(root)
    try:
        qs: list[dict] = []
        budgets = con.execute("SELECT * FROM facts WHERE status='active' AND valid_to IS NULL AND source IN "
                              "('meta_change','owner') AND value LIKE '%\"daily_budget\"%' ORDER BY valid_from DESC").fetchall()
        with_prev = [r for r in budgets if con.execute("SELECT 1 FROM facts WHERE superseded_by=?", (r["id"],)).fetchone()]
        for r in (with_prev + [b for b in budgets if b not in with_prev])[:6]:
            qs.append({"type": "current_value", "entities": [r["subject"]],
                       "question": f"What is the current daily budget of '{_name(con, r['subject'])}' (id {r['subject']})?",
                       "expected": {"answer_type": "number", "value": _val(r), "tolerance": 0.01}, "from": f"F{r['id']}"})
        from core.engine import post_purchase as pp
        rto_on = pp.state(pp.for_brand(root))["cod_rto"]   # a loss switched off is never asked about
        for metric, q in (("target_roas", "What is the brand's break-even (target) ROAS right now?"),
                          *((("cod_rto_pct", "What share of cash-on-delivery orders come back undelivered (RTO), in percent?"),) if rto_on else ()),
                          ("max_daily_spend", "What is the most the account may spend in one day?")):
            r = con.execute("SELECT * FROM facts WHERE status='active' AND valid_to IS NULL AND value LIKE ?",
                            (f'%"metric": "{metric}"%',)).fetchone()
            if r and len([x for x in qs if x["type"] == "current_value"]) < 8:
                qs.append({"type": "current_value", "entities": [], "question": q,
                           "expected": {"answer_type": "number", "value": _val(r), "tolerance": 0.01}, "from": f"F{r['id']}"})
        for r in with_prev[:6]:
            p = con.execute("SELECT * FROM facts WHERE superseded_by=? ORDER BY valid_from DESC LIMIT 1", (r["id"],)).fetchone()
            qs.append({"type": "superseded_value", "entities": [r["subject"]],
                       "question": f"The daily budget of '{_name(con, r['subject'])}' (id {r['subject']}) was changed on "
                                   f"{r['valid_from']}. What was it just before that change?",
                       "expected": {"answer_type": "number", "value": _val(p), "tolerance": 0.01},
                       "from": f"F{p['id']}->F{r['id']}"})
        seen: set[str] = set()
        n = 0
        for e in con.execute("SELECT * FROM episodes WHERE source='meta_change' AND action IN ('budget_up','budget_down',"
                             "'reactivate') ORDER BY date DESC, id DESC").fetchall():
            o = am._loads(e["outcome"], {}).get("3") or {}
            if o.get("status") != "done" or o.get("roas_after") is None or o.get("roas_before") is None:
                continue
            if e["entities"] in seen:
                continue
            seen.add(e["entities"])
            qs.append({"type": "episode_outcome", "entities": e["entities"].split()[:1],
                       "question": f"On {e['date']}: {e['what']}. What was its ROAS over the 3 days after that change?",
                       "expected": {"answer_type": "number", "value": o["roas_after"], "tolerance": 0.05}, "from": f"E{e['id']}"})
            n += 1
            if n >= 7:
                break
        owner = con.execute("SELECT * FROM facts WHERE status='active' AND valid_to IS NULL AND source='owner' "
                            "AND kind IN ('preference','constraint','number') AND value IS NULL ORDER BY valid_from DESC").fetchall()
        k = 0
        for r in owner:
            m = re.search(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w.])", r["statement"])
            if not m:
                continue
            cloze = (r["statement"][:m.start()] + "___" + r["statement"][m.end():])[:300]
            qs.append({"type": "owner_preference", "entities": [],
                       "question": f"Complete what the owner has told the agent (one number for the blank): \"{cloze}\"",
                       "expected": {"answer_type": "number", "value": float(m.group(1)), "tolerance": 0.0},
                       "from": f"F{r['id']}"})
            k += 1
            if k >= 4:
                break
        text = " ".join(x[0] for x in con.execute("SELECT statement FROM facts UNION ALL SELECT what || ' ' || "
                                                  "COALESCE(why,'') || ' ' || situation FROM episodes").fetchall()).lower()
        u = 0
        for q, words in UNKNOWN:
            if any(w in text for w in words) or u >= 5:
                continue
            ids = re.findall(r"\d{9,}", q)
            qs.append({"type": "not_in_memory", "entities": ids, "question": q,
                       "expected": {"answer_type": "unknown", "value": "I don't know"}, "from": None})
            u += 1
        for i, q in enumerate(qs, 1):
            q["id"] = f"Q{i:02d}"
        return qs
    finally:
        con.close()


def build(root: Path, today: str | None = None, budget_chars: int = 6000) -> dict:
    root = Path(root)
    td = today or date.today().isoformat()
    qs = questions(root, td)
    a = filemem.context(root)
    for q in qs:
        q["context_a"] = a
        q["context_b"] = am.working_memory(root, entities=q["entities"], situation=q["question"], today=td,
                                           budget_chars=budget_chars, use_embeddings=False)
    d = root / OUT
    d.mkdir(parents=True, exist_ok=True)
    doc = {"brand": root.name, "built": td, "budget_chars": budget_chars, "answer_rules": ANSWER_RULES,
           "arms": {"A": "file memory only (instructions.md + notes index)", "B": "working_memory()"},
           "how_to_answer": "For each question and each arm, give the answerer ANSWER_RULES, the arm's context block and "
                            "the question, nothing else. Write answers.json as {\"answers\": [{\"id\", \"arm\", \"answer\"}]} "
                            "and run: python -m core.eval.memory_bench <brand> score answers.json",
           "counts": {t: sum(q["type"] == t for q in qs) for t in dict.fromkeys(q["type"] for q in qs)},
           "questions": qs}
    p = d / "bench.json"
    p.write_text(json.dumps(doc, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (d / "answers_template.json").write_text(json.dumps(
        {"answers": [{"id": q["id"], "arm": arm, "answer": ""} for q in qs for arm in ("A", "B")]}, indent=1),
        encoding="utf-8")
    return {"path": str(p), "questions": len(qs), "counts": doc["counts"]}


def _nums(text: str) -> list[float]:
    t = re.sub(r"(?<=\d),(?=\d)", "", text or "")
    t = re.sub(r"(\d+(?:\.\d+)?)\s*(lakh|lac)\b", lambda m: str(float(m.group(1)) * 1e5), t, flags=re.I)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*k\b", lambda m: str(float(m.group(1)) * 1e3), t, flags=re.I)
    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", t)]


def grade(q: dict, answer: str) -> dict:
    e = q["expected"]
    ans = (answer or "").strip()
    idk = bool(IDK.search(ans))
    if e["answer_type"] == "unknown":
        return {"correct": idk, "false_memory": not idk and bool(ans), "abstained": idk}
    if e["answer_type"] == "number":
        v, tol = float(e["value"]), float(e.get("tolerance", 0.01))
        ok = any(abs(x - v) <= max(tol * abs(v), 1e-6 if tol == 0 else 0.005) for x in _nums(ans))
        return {"correct": ok and not (idk and not _nums(ans)), "false_memory": False, "abstained": idk and not ok,
                "wrong_confident": not ok and not idk and bool(ans)}
    kw = [k.lower() for k in e.get("keywords", [])]
    hit = sum(k in ans.lower() for k in kw)
    return {"correct": bool(kw) and hit / len(kw) >= 0.6, "false_memory": False, "abstained": idk}


def score(answers_path: str | Path, bench_path: str | Path | None = None) -> dict:
    """Grade answers.json against bench.json (beside it unless given). Per arm: correct, by type, false memories."""
    ap = Path(answers_path)
    bp = Path(bench_path) if bench_path else ap.with_name("bench.json")
    bench = {q["id"]: q for q in json.loads(bp.read_text(encoding="utf-8"))["questions"]}
    ans = json.loads(ap.read_text(encoding="utf-8"))
    ans = ans.get("answers", ans) if isinstance(ans, dict) else ans
    arms: dict[str, dict] = {}
    rows = []
    for a in ans:
        q = bench.get(a["id"])
        if q is None:
            continue
        g = grade(q, a.get("answer", ""))
        rows.append({"id": a["id"], "arm": a["arm"], "type": q["type"], **g})
        s = arms.setdefault(a["arm"], {"answered": 0, "correct": 0, "false_memories": 0, "wrong_confident": 0,
                                       "abstained": 0, "by_type": {}})
        s["answered"] += 1
        s["correct"] += g["correct"]
        s["false_memories"] += g["false_memory"]
        s["wrong_confident"] += g.get("wrong_confident", False)
        s["abstained"] += g["abstained"]
        t = s["by_type"].setdefault(q["type"], [0, 0])
        t[0] += g["correct"]
        t[1] += 1
    for s in arms.values():
        s["accuracy"] = round(s["correct"] / max(1, s["answered"]), 3)
    out = {"arms": arms, "rows": rows,
           "ship_bar": "B must beat A and make no false memories" if {"A", "B"} <= set(arms) else None}
    if {"A", "B"} <= set(arms):
        out["b_beats_a"] = arms["B"]["accuracy"] > arms["A"]["accuracy"] and arms["B"]["false_memories"] == 0
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.eval.memory_bench")
    ap.add_argument("brand")
    ap.add_argument("cmd", choices=["build", "score"])
    ap.add_argument("answers", nargs="?")
    ap.add_argument("--today")
    ap.add_argument("--budget", type=int, default=6000)
    a = ap.parse_args(argv)
    root = Path(a.brand).resolve()
    if a.cmd == "build":
        r = build(root, a.today, a.budget)
    else:
        r = score(a.answers or root / OUT / "answers.json", root / OUT / "bench.json")
        r.pop("rows", None)
    print(json.dumps(r, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
