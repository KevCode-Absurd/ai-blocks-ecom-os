"""Turn an ask-bench folder into one data.json for the review page.

    python -m core.eval.ask_bench_report clients/brand-01 clients/brand-01/evals/questions_23nov.json BENCH_DIR OUT.json [EARLIER_BENCH_DIR]

Per question: both answers, what each side retrieved (agent: files read, card searches and hits, cards inside the packs
it read, cards cited, warehouse queries, creative searches; plain: files read and commands run), both judges' grades
with the agent/plain labels restored, and the totals. Card sources are not included, only ids and titles.
"""

from __future__ import annotations

import json
import re
import statistics
import sys
from pathlib import Path

import core.eval.ask_bench as AB
from core.engine.workspace import AGENT_DIR
from core.knowledge.card_retriever import load_cards_for


def side(v: dict, agent_is: str, arm: str) -> dict | None:
    if not v:
        return None
    key = agent_is if arm == "agent" else ("B" if agent_is == "A" else "A")
    return v.get(key)


LOCAL = re.compile(r"[A-Za-z]:[\\/][^\s\"']*?plain_snapshot[\\/]?|/[a-z]/Users/[^\s\"']*?plain_snapshot/?", re.I)


def local(s: str) -> str:
    """Show paths relative to the data folder; never the local machine's folders."""
    return LOCAL.sub("./", s or "")


def plain_retrieval(rec: dict) -> dict:
    reads, cmds, searches = [], [], []
    for c in rec.get("tool_calls", []):
        i = c.get("input", {})
        if c["name"] == "Read":
            reads.append(local(i.get("file_path", "")))
        elif c["name"] == "Bash":
            cmds.append(local(i.get("command", "")))
        elif c["name"] in ("Grep", "Glob"):
            searches.append(local(f"{c['name']} {i.get('pattern', '')} {i.get('path') or ''}").strip())
    return {"files_read": reads, "commands": cmds, "searches": searches}


def build(brand: Path, qfile: Path, bench: Path) -> dict:
    AB.configure(brand)
    titles = {c["id"]: c["title"] for c in load_cards_for(brand)}
    qs = json.loads(qfile.read_text(encoding="utf-8"))
    out, totals = [], {"agent": {k: [] for k in [*AB.GRADES, "overall"]}, "plain": {k: [] for k in [*AB.GRADES, "overall"]}}
    wins = {"agent": 0, "plain": 0, "tie": 0}
    for q in qs:
        ag = json.loads((bench / f"{q['id']}_agent.json").read_text(encoding="utf-8")) if (bench / f"{q['id']}_agent.json").exists() else {}
        pl = json.loads((bench / f"{q['id']}_plain.json").read_text(encoding="utf-8")) if (bench / f"{q['id']}_plain.json").exists() else {}
        judges = []
        for k in (0, 1):
            p = bench / f"{q['id']}_judge{k}.json"
            if not p.exists():
                continue
            j = json.loads(p.read_text(encoding="utf-8"))
            v = j.get("verdict") or {}
            if not v:
                continue                       # no verdict (plan limit or unparsed reply): not a tie, not counted
            w = v.get("winner")
            winner = "tie" if w not in ("A", "B") else ("agent" if w == j["agent_is"] else "plain")
            wins[winner] += 1
            a, b = side(v, j["agent_is"], "agent"), side(v, j["agent_is"], "plain")
            for arm, s in (("agent", a), ("plain", b)):
                for g in totals[arm]:
                    if s and isinstance(s.get(g), (int, float)):
                        totals[arm][g].append(s[g])
            judges.append({"judge": j["judge"], "winner": winner, "why": v.get("why"), "agent": a, "plain": b,
                           "checks": len(j.get("checks") or [])})
        out.append({
            **q,
            "agent": {"answer": ag.get("answer", ""), "seconds": ag.get("seconds"),
                      "turns": (ag.get("result") or {}).get("num_turns"),
                      "files_read": ag.get("files_read", []), "searches": ag.get("searches", []),
                      "card_searches": [{**s, "hits": [{**h, "title": titles.get(h["id"], h.get("title"))} for h in s.get("hits", [])]}
                                        for s in ag.get("card_searches", [])],
                      "pack_cards_read": ag.get("pack_cards_read", []),
                      "cards_cited": [{"id": c, "title": titles.get(c, "")} for c in ag.get("cards_cited", [])],
                      "warehouse_queries": ag.get("warehouse_queries", []),
                      "python_runs": [{k: r.get(k) for k in ("code", "exit_code", "error")} for r in ag.get("python_runs", [])],
                      "actions": [{k: a.get(k) for k in ("n", "actor", "action", "why", "result", "error")} for a in ag.get("actions", [])]},
            "plain": {"answer": pl.get("answer", ""), "seconds": round(((pl.get("result") or {}).get("duration_ms") or 0) / 1000),
                      "turns": (pl.get("result") or {}).get("num_turns"), **plain_retrieval(pl)},
            "judges": judges,
        })
    mean = {arm: {g: round(statistics.mean(v), 2) if v else None for g, v in d.items()} for arm, d in totals.items()}
    roots = {brand.resolve().as_posix(): "/workspace/", AGENT_DIR.resolve().as_posix(): "/agent/"}
    return scrub({"questions": out, "summary": {"wins": wins, "mean": mean, "grades": AB.GRADES, "verdicts": sum(wins.values())}}, roots)


def scrub(o, roots: dict[str, str]):
    """Every string: brand folder -> /workspace/, pack -> /agent/, any other local user folder -> (local folder)."""
    if isinstance(o, dict):
        return {k: scrub(v, roots) for k, v in o.items()}
    if isinstance(o, list):
        return [scrub(v, roots) for v in o]
    if isinstance(o, str):
        s = local(o)
        for real, v in roots.items():
            # the same folder written with / or \ (or \\ inside code), in any letter case
            pat = re.escape(real).replace("/", r"[\\/]{1,2}")
            s = re.sub(pat + r"[\\/]{0,2}", v, s, flags=re.I)
        return re.sub(r"(?i)\b[a-z]:[\\/]{1,2}users[\\/]{1,2}[^\s\"']*", "(local folder)", s)
    return o


if __name__ == "__main__":
    b, qf, bench, out = (Path(x) for x in sys.argv[1:5])
    data = build(b, qf, bench)
    if len(sys.argv) > 5:  # an earlier round of the same questions, for the before/after line
        prev = build(b, qf, Path(sys.argv[5]))
        data["previous"] = {"summary": prev["summary"],
                            "by_question": {q["id"]: [j["winner"] for j in q["judges"]] for q in prev["questions"]}}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
    print(json.dumps(data["summary"], indent=1))
