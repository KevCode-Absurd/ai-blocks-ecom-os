"""Saved eval cases: past days with a known right answer, re-run against every change to the rules or prompts.

    python -m core.eval.cases <brand_folder> --seed     add cases from the brand's decision ledger (only real labels)
    python -m core.eval.cases <brand_folder>            run every case on the rules this process loads, record the run

A case is one past moment from the decision ledger, with the inputs the rules saw and the answer that is known to be
right for it:
  owner_label    the owner approved or rejected a ticket the agent proposed. Approved: the hard rules must still let
                 it through. Rejected: the hard rules must now stop it, or the owner's reason must have become an
                 accepted change (core/learn/rejections.py). Owner controls (OC-...) are the owner's own action, not a
                 label on a proposal, so they are not cases.
  rule_outcome   what the hard rules (agents/<agent>/validators.py) said about a proposed ticket on that day, rule by
                 rule. A case that newly fails means a change to the rules changed a past verdict: check it is on purpose.
Nothing is labelled by a model and nothing is invented: a brand with no approvals or rejections has no owner cases.

Stored in <brand>/evals/cases.jsonl (one case per line) and <brand>/evals/runs.jsonl (one run per line, with the rules
and prompts version hash, the pass rate, each case's result and the cases that newly fail).
The rule engine is deterministic and costs no AI. The brand brain is not in the ledger, so each case keeps the
guardrails as they were when it was saved.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

CASES = "evals/cases.jsonl"
RUNS = "evals/runs.jsonl"


# ------------------------------------------------------------------ files
def _jsonl(p: Path) -> list[dict]:
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def _append(p: Path, rows: list[dict]) -> None:
    if not rows:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")


def load_cases(root) -> list[dict]:
    return _jsonl(Path(root) / CASES)


def load_runs(root) -> list[dict]:
    return _jsonl(Path(root) / RUNS)


# ------------------------------------------------------------------ the rules and prompts version
def _agent_dir() -> Path:
    from core.engine.workspace import AGENT_DIR  # noqa: PLC0415
    return Path(AGENT_DIR)


def version(root=None) -> dict:
    """SHA-256 over what decides a verdict or an answer: the hard rules, the rules text, the tuning, the skills'
    prompts, and the brand's own tuning and rules."""
    a = _agent_dir()
    files = [a / "validators.py", a / "rules.md", a / "tuning.yaml", a / "sim_rules.yaml"]
    files += sorted((a / "skills").glob("*/SKILL.md")) + sorted((a / "runtime").glob("*.md")) if (a / "skills").exists() else []
    if root:
        r = Path(root)
        files += [r / "tuning.yaml", r / "knowledge" / "founder_rules.jsonl", r / "sim_rules.yaml"]
    h = hashlib.sha256()
    used = []
    for f in files:
        if f.is_file():
            h.update(str(f.name).encode())
            h.update(f.read_bytes())
            try:
                used.append("pack/" + f.relative_to(a).as_posix())
            except ValueError:
                used.append("brand/" + f.relative_to(Path(root)).as_posix() if root else f.name)
    return {"hash": h.hexdigest()[:12], "pack": a.name, "files": used}


# ------------------------------------------------------------------ the rules' own words (the "why" tooltips)
def rule_text() -> dict[int, dict]:
    """rule number -> {id, what, why, hard, section}: what it checks (plain words) and why (the rule's own text)."""
    from core.console import explore  # noqa: PLC0415
    p = _agent_dir() / "rules.md"
    text = p.read_text(encoding="utf-8") if p.exists() else ""
    out = {}
    for r in explore._parse_rules(text):  # noqa: SLF001
        out[r["n"]] = {"id": f"R{r['n']}", "what": explore.PLAIN.get(r["n"]) or r["full"].split(". ")[0] + ".",
                       "why": r["full"], "hard": r["hard"], "section": r["section"]}
    return out


def why_for(label: str, rules: dict[int, dict] | None = None) -> dict | None:
    """The tooltip for a check label such as 'R4 max scale step' or 'R10-13 Meta API payload'."""
    from core.console import explore  # noqa: PLC0415
    rules = rules if rules is not None else rule_text()
    ns = [n for n in explore._rule_ids(label) if n in rules]  # noqa: SLF001
    if not ns:
        return None
    if len(ns) == 1:
        return {**rules[ns[0]], "label": label}
    return {"id": label.split()[0], "label": label, "hard": all(rules[n]["hard"] for n in ns),
            "what": " ".join(rules[n]["what"] for n in ns), "why": " ".join(f"R{n}: {rules[n]['why']}" for n in ns),
            "section": rules[ns[0]]["section"]}


def rubric(root=None) -> list[dict]:
    """Every rule, with what it checks, why it matters and whether the saved cases test it."""
    rules = rule_text()
    tested: dict[str, int] = {}
    for c in load_cases(root) if root else []:
        for lab in (c.get("expected") or {}).get("checks") or {}:
            tested[lab] = tested.get(lab, 0) + 1
    from core.console import explore  # noqa: PLC0415
    by_n: dict[int, int] = {}
    for lab, n in tested.items():
        for k in explore._rule_ids(lab):  # noqa: SLF001
            by_n[k] = by_n.get(k, 0) + n
    return [{**r, "n": n, "cases": by_n.get(n, 0), "in_code": r["hard"]} for n, r in sorted(rules.items())]


# ------------------------------------------------------------------ seeding from the ledger
def _ledger(root: Path) -> list[dict]:
    from core.memory.warehouse import connect  # noqa: PLC0415
    p = Path(root) / "warehouse.duckdb"
    if not p.exists():
        return []
    con = connect(p, read_only=True)
    try:
        rows = con.execute("SELECT seq, ticket_id, event_type, actor, CAST(payload AS VARCHAR), created_at "
                           "FROM main.decision_ledger ORDER BY seq").fetchall()
    finally:
        con.close()
    out = []
    for seq, tid, et, actor, payload, created in rows:
        try:
            pl = json.loads(payload or "{}")
        except ValueError:
            pl = {}
        out.append({"seq": int(seq), "ticket_id": str(tid), "event_type": et, "actor": actor,
                    "payload": pl if isinstance(pl, dict) else {}, "at": str(created)[:19].replace(" ", "T")})
    return out


def _signal(checks: list[dict]) -> str | None:
    for c in checks or []:
        if str(c.get("rule", "")).startswith("R6") and c.get("status") != "SKIP":
            m = re.search(r"\b(PASS|WARN|FAIL)\b", str(c.get("reason", "")))
            if m:
                return m.group(1)
    return None


def _key(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()[:16]


def _guardrails(root: Path) -> dict:
    p = Path(root) / "brand_brain.json"
    try:
        b = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        b = {}
    return {"guardrails": b.get("guardrails") or {}, "identity": b.get("identity") or {},
            **({"compliance": b["compliance"]} if isinstance(b.get("compliance"), dict) else {})}


def build(root) -> list[dict]:
    """Every case the ledger supports, with real labels only (not yet saved)."""
    root = Path(root)
    rows = _ledger(root)
    brain = _guardrails(root)
    saved_at = datetime.now().isoformat(timespec="seconds")
    proposed: dict[str, dict] = {}
    out = []
    for r in rows:
        tid, et, p = r["ticket_id"], r["event_type"], r["payload"]
        if et == "proposed":
            proposed[tid] = {**p, "ticket_id": p.get("ticket_id") or tid}
            continue
        t = proposed.get(tid)
        if et in ("validated", "blocked") and t is not None and p.get("checks"):
            checks = {c["rule"]: c["status"] for c in p["checks"] if c.get("rule")}
            exp = {"kind": "rule_outcome", "verdict": p.get("verdict") or ("BLOCK" if et == "blocked" else "PASS"), "checks": checks}
            ins = {"ticket": t, "signal": _signal(p["checks"]), "today": r["at"][:10], "brain": brain}
            out.append({"id": f"rule:{tid}:{r['seq']}", "source": "rule_outcome", "day": r["at"][:10], "at": r["at"],
                        "ticket_id": tid, "title": f"{str(t.get('action') or 'change').replace('_', ' ')}: {t.get('entity_name') or tid}"[:140],
                        "inputs": ins, "expected": exp, "label_from": f"decision_ledger seq {r['seq']} ({et} by {r['actor']})",
                        "key": _key(t, exp, ins["signal"], ins["today"]), "saved_at": saved_at})
        elif et in ("approved", "rejected") and t is not None and r["actor"] != "autonomy" and p.get("source") != "owner_control":
            last_check = next((x for x in reversed(rows) if x["ticket_id"] == tid and x["seq"] < r["seq"]
                               and x["event_type"] in ("validated", "blocked")), None)
            sig = _signal((last_check or {}).get("payload", {}).get("checks") or [])
            exp = {"kind": "owner_label", "decision": et, "why": p.get("why") or p.get("reason") or "", "by": r["actor"]}
            ins = {"ticket": t, "signal": sig, "today": r["at"][:10], "brain": brain}
            out.append({"id": f"owner:{tid}:{r['seq']}", "source": "owner_label", "day": r["at"][:10], "at": r["at"],
                        "ticket_id": tid, "title": f"You {et} {str(t.get('action') or 'change').replace('_', ' ')}: {t.get('entity_name') or tid}"[:140],
                        "inputs": ins, "expected": exp, "label_from": f"decision_ledger seq {r['seq']} ({et} by {r['actor']})",
                        "key": _key(t, exp, ins["today"]), "saved_at": saved_at})
    return out


def seed(root) -> dict:
    """Add the ledger's cases that are not saved yet (by id, and by content: the same ticket checked the same way on
    the same day is one case). Never rewrites a saved case."""
    root = Path(root)
    have = load_cases(root)
    ids, keys = {c.get("id") for c in have}, {c.get("key") for c in have}
    new = []
    for c in build(root):
        if c["id"] in ids or c["key"] in keys:
            continue
        ids.add(c["id"])
        keys.add(c["key"])
        new.append(c)
    _append(root / CASES, new)
    allc = have + new
    by = {}
    for c in allc:
        by[c["source"]] = by.get(c["source"], 0) + 1
    return {"added": len(new), "total": len(allc), "by_source": by}


# ------------------------------------------------------------------ running
def _accepted_drafts(root: Path) -> set[str]:
    p = root / "outputs" / "learn" / "drafts.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        return set()
    items = d.get("drafts") if isinstance(d, dict) else d
    out = set()
    for x in items if isinstance(items, list) else (d.values() if isinstance(d, dict) else []):
        if isinstance(x, dict) and str(x.get("status", "")).lower() in ("accepted", "applied"):
            out.add(str(x.get("ticket_id")))
    return out


def judge(case: dict, got: dict, accepted: set[str]) -> tuple[bool, str]:
    exp = case.get("expected") or {}
    actual = {c["rule"]: c["status"] for c in got.get("checks") or []}
    verdict = got.get("verdict")
    if exp.get("kind") == "rule_outcome":
        diffs = [f"{r}: was {s}, now {actual.get(r, 'not checked')}" for r, s in (exp.get("checks") or {}).items()
                 if actual.get(r) != s]
        if verdict != exp.get("verdict"):
            new_blocks = [f"{r} BLOCK" for r, s in actual.items() if s == "BLOCK" and r not in (exp.get("checks") or {})]
            diffs.append(f"verdict was {exp.get('verdict')}, now {verdict}" + (f" ({', '.join(new_blocks)})" if new_blocks else ""))
        return (not diffs, "same verdict, rule by rule" if not diffs else "; ".join(diffs))
    if exp.get("kind") == "owner_label":
        if exp.get("decision") == "approved":
            blk = [r for r, s in actual.items() if s == "BLOCK"]
            return (verdict == "PASS", "the rules still let your yes through" if verdict == "PASS"
                    else "the rules would now stop what you approved: " + ", ".join(blk))
        if verdict == "BLOCK":
            return True, "the rules now stop what you turned down"
        if str(case.get("ticket_id")) in accepted:
            return True, "your reason became an accepted change"
        return False, "the rules would still let through what you turned down" + (f" (you said: {exp['why'][:120]})" if exp.get("why") else "")
    return False, "unknown case kind"


def run(root, by: str = "owner", record: bool = True) -> dict:
    """Run every saved case through the rules this process loads; append the run to evals/runs.jsonl."""
    from core import trace  # noqa: PLC0415
    from core.eval.golden import _validators  # noqa: PLC0415
    root = Path(root)
    cases = load_cases(root)
    ver = version(root)
    with trace.run(root, "evals", {"cases": len(cases), "version": ver["hash"]}) as t:
        V = _validators()
        accepted = _accepted_drafts(root)
        prev = next((r for r in reversed(load_runs(root))), None)
        prev_pass = {x["id"]: x["pass"] for x in (prev or {}).get("results") or []}
        results = []
        for c in cases:
            ins = c.get("inputs") or {}
            try:
                got = V.run_all(dict(ins.get("ticket") or {}), ins.get("brain") or {"guardrails": {}}, signal_status=ins.get("signal"),
                                approved=set(), brand_root=root, today=ins.get("today"))
                ok, why = judge(c, got, accepted)
            except Exception as e:  # noqa: BLE001  (a case the rules cannot read fails, with the reason)
                ok, why, got = False, f"the rules could not run: {type(e).__name__}: {str(e)[:160]}", {}
            res = {"id": c["id"], "pass": ok, "why": why, "verdict": got.get("verdict"), "source": c.get("source")}
            if prev_pass.get(c["id"]) is True and not ok:
                res["newly_failing"] = True
            results.append(res)
            t.rule(c["id"], ok, why, case=c.get("title"))
        n, passed = len(results), sum(r["pass"] for r in results)
        rec = {"at": datetime.now().isoformat(timespec="seconds"), "by": by, "version": ver["hash"], "pack": ver["pack"],
               "files": ver["files"], "cases": n, "passed": passed, "rate": round(passed / n, 4) if n else None,
               "by_source": {s: {"cases": sum(1 for r in results if r["source"] == s),
                                 "passed": sum(1 for r in results if r["source"] == s and r["pass"])}
                             for s in sorted({r["source"] for r in results})},
               "newly_failing": [r["id"] for r in results if r.get("newly_failing")],
               "version_changed": bool(prev and prev.get("version") != ver["hash"]), "results": results}
        t.outcome("done", f"{passed} of {n} cases pass" + (f"; {len(rec['newly_failing'])} newly failing" if rec["newly_failing"] else ""),
                  version=ver["hash"])
        if record:
            _append(root / RUNS, [rec])
        return rec


def summary(root) -> dict:
    """What the Evals tab shows: pass rate over time, the newest run's cases, what newly fails, and the rubric."""
    root = Path(root)
    cases = load_cases(root)
    runs = load_runs(root)
    last = runs[-1] if runs else None
    by_id = {c["id"]: c for c in cases}
    rules = rule_text()
    latest = []
    for r in (last or {}).get("results") or []:
        c = by_id.get(r["id"]) or {}
        exp = c.get("expected") or {}
        latest.append({**r, "title": c.get("title"), "day": c.get("day"), "ticket_id": c.get("ticket_id"),
                       "label_from": c.get("label_from"), "expected": exp,
                       "rules": [{"label": lab, "status": st, "why": why_for(lab, rules)} for lab, st in (exp.get("checks") or {}).items()]})
    by = {}
    for c in cases:
        by[c.get("source")] = by.get(c.get("source"), 0) + 1
    ver = version(root)
    from core.eval import decision_cases  # noqa: PLC0415  (owner-labelled cases by call and channel)
    ran = {r["id"] for r in (last or {}).get("results") or []}
    return {"brand": root.name, "cases": len(cases), "by_source": by, "decisions": decision_cases.counts(root),
            "not_run_yet": sum(1 for c in cases if c.get("id") not in ran),
            "runs": [{k: r.get(k) for k in ("at", "version", "pack", "cases", "passed", "rate", "newly_failing", "by_source")} for r in runs[-120:]],
            "latest": latest, "last_run": {k: (last or {}).get(k) for k in ("at", "version", "pack", "cases", "passed", "rate", "newly_failing", "by_source")} if last else None,
            "version_now": ver["hash"], "needs_run": bool(cases) and (not last or last.get("version") != ver["hash"]),
            "rubric": rubric(root), "files": {"cases": CASES, "runs": RUNS}}


def main(argv=None) -> int:
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(prog="python -m core.eval.cases")
    ap.add_argument("brand_folder")
    ap.add_argument("--seed", action="store_true", help="add cases from the decision ledger first")
    ap.add_argument("--no-run", action="store_true")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    root = Path(a.brand_folder)
    if a.seed:
        print(json.dumps(seed(root)))
    if not a.no_run:
        r = run(root)
        print(json.dumps({k: r[k] for k in ("at", "version", "cases", "passed", "rate", "newly_failing")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
