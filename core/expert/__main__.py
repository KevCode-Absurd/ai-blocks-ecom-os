"""CLI for the expert layer. See core/expert/__init__.py for what each input type becomes.

    python -m core.expert add <brand> --type rule|procedure|threshold|correction|preference|case_label|fact|case_study [--scope pack|brand] [--skill S] [--by NAME] "your words"
    python -m core.expert add <brand> --type procedure --file my_monday_review.md
    python -m core.expert list <brand> [--status draft|confirmed|rejected|retired]
    python -m core.expert show <brand> EX-0003
    python -m core.expert confirm <brand> EX-0003 [--why "..."]
    python -m core.expert reject <brand> EX-0003 --why "..."
    python -m core.expert retire <brand> EX-0003 --why "no longer true"
    python -m core.expert compile <brand>
    python -m core.expert learn <brand>
    python -m core.expert interview <brand> [--no-model] [--min-rupees 50000] [--skill decision-planner]
                                            # picks your costliest, most surprising and most repeated past calls from your own
                                            # account and writes expert/interview_<stamp>.md (to fill in) and .json; --no-model
                                            # phrases the questions from templates (offline), otherwise on your Claude plan
    python -m core.expert answers <brand> interview_<stamp>.json [--no-model]
                                            # each filled answer (in the .json or the edited .md) becomes a draft input of the
                                            # type its question names, linked to its case; unanswered ones are listed
    python -m core.expert ingest <brand> feedback.json     # rows from the review page: {type, raw, structured?, by?, source?}
    python -m core.expert add <brand> --type case_study --file diwali_scaling.md   # a past win or disaster in your words
    python -m core.expert audit <brand>     # bias audit: your habits vs gross profit; each guardrail becomes a draft to confirm
    python -m core.expert gate <brand>      # Phase 5 exit gate: confirmed rules, calendar confounders, anti-mirage proof
    python -m core.expert verify <brand>
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import core.expert as ex


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.expert")
    ap.add_argument("cmd", choices=["add", "list", "show", "confirm", "reject", "retire", "compile", "learn", "interview",
                                    "answers", "ingest", "verify", "audit", "gate"])
    ap.add_argument("brand")
    ap.add_argument("rest", nargs="*")
    ap.add_argument("--type", choices=ex.TYPES)
    ap.add_argument("--scope", choices=["brand", "pack"], default="brand")
    ap.add_argument("--skill")
    ap.add_argument("--by", default="owner")
    ap.add_argument("--file")
    ap.add_argument("--why", default="")
    ap.add_argument("--status")
    ap.add_argument("--no-model", action="store_true", help="interview/answers: templates only, no model call (works offline)")
    ap.add_argument("--min-rupees", type=float, help="interview: leave out cases with less gross profit at stake than this "
                    "(default: 1%% of the last 365 days' ad spend)")
    a = ap.parse_args(argv)
    root = Path(a.brand)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # rupee signs on a Windows console

    if a.cmd == "add":
        raw = Path(a.file).read_text(encoding="utf-8") if a.file else " ".join(a.rest)
        if not raw.strip() or not a.type:
            ap.error("add needs --type and your words (or --file)")
        r = ex.add(root, a.type, raw, scope=a.scope, by=a.by, skill=a.skill)
        print(f"{r['id']} saved as a draft. Here is how the agent will read it; confirm with "
              f"`python -m core.expert confirm {a.brand} {r['id']}` or fix it and add again.\n")
        print(json.dumps(r["structured"], indent=2, ensure_ascii=False) if r["structured"] else "(could not structure it; edit by hand)")
    elif a.cmd == "list":
        for e in ex.state(root):
            if a.status and e["status"] != a.status:
                continue
            s = e.get("structured") or {}
            what = s.get("title") or s.get("claim") or s.get("lesson") or s.get("knob") or s.get("text") or e["raw"]
            print(f"{e['id']}  {e['status']:<9} {e['type']:<10} {e['scope']:<5} {e['by']:<10} {str(what)[:100]}")
    elif a.cmd == "show":
        print(json.dumps(next(e for e in ex.state(root) if e["id"] == a.rest[0]), indent=2, ensure_ascii=False))
    elif a.cmd in ("confirm", "reject", "retire"):
        status = {"confirm": "confirmed", "reject": "rejected", "retire": "retired"}[a.cmd]
        for eid in a.rest:
            ex.set_status(root, eid, status, a.why, a.by)
            print(f"{eid} {status}")
        if a.cmd != "reject":
            print("Run `compile` to put it into the agent.")
    elif a.cmd == "compile":
        print(json.dumps(ex.compile_all(root), indent=2, ensure_ascii=False))
        print(f"Index: {root / 'expert' / 'EXPERT.md'}")
    elif a.cmd == "learn":
        out = ex.learn(root)
        print(json.dumps({k: v for k, v in out.items() if k != "rules"}, indent=2, ensure_ascii=False))
        print(f"Report: {root / 'expert' / 'learning_report.md'}")
    elif a.cmd == "interview":
        md = ex.interview(root, a.skill, use_model=not a.no_model, min_rupees=a.min_rupees)
        s = json.loads(md.with_suffix(".json").read_text(encoding="utf-8"))
        n_q = sum(len(c["questions"]) for c in s["cases"])
        print(f"{len(s['cases'])} cases, {n_q} questions; bar {s['materiality']['bar']:,.0f} ({s['materiality']['default_basis']}"
              f"{'' if s['materiality']['set_by'] == 'default' else ', overridden by --min-rupees'}); "
              f"{s['left_out']['n']} smaller cases left out. Questions by {s['phrased_by']}.")
        for m in s["missing"]:
            print(f"  missing: {m}")
        print(f"Sheet to fill in: {md}")
        print(f"Machine form:     {md.with_suffix('.json')}")
        print(f"Then: python -m core.expert answers {a.brand} {md.with_suffix('.json').name}")
    elif a.cmd == "answers":
        if not a.rest:
            ap.error("answers needs the sheet, e.g. interview_20261124_1530.json")
        r = ex.answers(root, a.rest[0], use_model=not a.no_model, by=a.by)
        for x in r["added"]:
            print(f"{x['input']} draft ({x['type']}) from {x['id']}")
        for x in r["already"]:
            print(f"{x['id']} already added as {x['input']}")
        if r["replaced"]:
            print(f"Replaced earlier drafts (the answer changed): {', '.join(r['replaced'])}")
        for x in r["conflicts"]:
            print(f"{x['id']}: the .json and the .md answers differ; used {x['used']} (the newer file)")
        print(f"{len(r['added'])} added, {len(r['already'])} already in, {len(r['open'])} still open.")
        for x in r["open"]:
            print(f"  open {x['id']}: {x['ask'][:110]}")
        if r["added"]:
            print(f"Check each draft with `python -m core.expert show {a.brand} EX-....`, then `confirm` and `compile`.")
    elif a.cmd == "ingest":
        rows = json.loads(Path(a.rest[0]).read_text(encoding="utf-8"))
        for r in rows:
            e = ex.add(root, r["type"], r["raw"], scope=r.get("scope", "brand"), by=r.get("by", a.by),
                       structured=r.get("structured"), source=r.get("source"))
            print(f"{e['id']} draft ({r['type']}) from {r.get('source', 'review page')}")
    elif a.cmd == "audit":
        from core.expert import bias_auditor
        return bias_auditor.main([a.brand, "--propose"])
    elif a.cmd == "gate":
        print(json.dumps(ex.gate(root), indent=1, ensure_ascii=False))
    elif a.cmd == "verify":
        print(json.dumps({"pack_log_intact": ex.verify(ex.store_path("pack", None)),
                          "brand_log_intact": ex.verify(ex.store_path("brand", root))}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
