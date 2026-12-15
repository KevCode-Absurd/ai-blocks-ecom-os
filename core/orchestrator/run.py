"""The orchestrator: one thin loop over skills, not a set of chatting agents.

For a job (jobs.yaml):
1. readiness: check the data contract, write data_requests.md (what to ask the owner).
2. for each step: run the skill's deterministic scripts (Tier 0) -> outputs/<skill>/*.json
3. retrieve brand-filtered Playbook Cards for the step's questions
4. write outputs/<skill>/context.md: SKILL.md pointer + script summaries + cards. This is the
   only thing the skill's model reads (progressive disclosure keeps context small).
5. log every step to the hash-chained decision ledger.

The model layer (Claude in a session, or a routed API model later) reads each context pack
and writes the narrative/tickets; numbers always come from the scripts.

    python -m core.orchestrator.run clients/brand-01 --job history_review
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import yaml

from core.engine.workspace import AGENT_DIR, REPO, Workspace
from core.knowledge.brand_brain_loader import load_for_skill, optional_refs
from core.engine.tuning import Tuning
from core.knowledge.card_outcomes import load_outcomes
from core.expert import expert_block
from core.knowledge.card_retriever import Retriever, default_embedder, load_cards_for
from core.memory import warehouse
from core.memory.episodic_ledger import append_event
from core.orchestrator import readiness
from core.runtime.data_block import RULE as DATA_RULE, data_block


def run_script(script: Path, ws: Workspace) -> dict:
    t0 = time.time()
    from core.engine import currency
    env = {**os.environ, currency.ENV: currency.brand_currency(ws.root)}   # the script writes money in the brand's currency
    p = subprocess.run([sys.executable, str(script), str(ws.root)], capture_output=True, text=True, cwd=REPO,
                       encoding="utf-8", errors="replace", env=env)
    out = {"script": script.name, "ok": p.returncode == 0, "secs": round(time.time() - t0, 1)}
    try:
        out["summary"] = json.loads(p.stdout)
    except json.JSONDecodeError:
        out["stdout_tail"] = p.stdout  # whole output: no fixed cut-off
    if p.returncode:
        out["stderr_tail"] = p.stderr
    return out


def brand_block(root: Path, skill: str) -> list[str]:
    parts = load_for_skill(root, skill)
    if not parts:
        return []
    lines = ["## Brand Brain (what this brand is; read before judging any number)", "",
             "Tags: [observed] seen in data, [owner] owner said, [inferred], [test-value], [conflict]. "
             "If a must-have piece is missing, say so and ask the matching question in brand_brain/13_open_questions.md.", ""]
    for p in parts:
        if p["ref"] == "brand_brain.json":
            continue  # already summarised in the provenance and card filter
        lines.append(f"### {p['ref']} ({p['level']}{', MISSING' if p['status'] == 'missing' else ''})")
        lines += [data_block(f"brand_brain/{p['ref']}", p["text"]) if p["text"] else "_Not in the Brand Brain yet._", ""]
    opt = optional_refs(skill)
    if opt:
        lines += ["Optional, open only if the task needs it: " + ", ".join(f"`brand_brain/{r}`" for r in opt), ""]
    return lines


def context_pack(skill: str, results: list[dict], cards: list[dict], prov: dict, root: Path | None = None) -> str:
    lines = [f"# Context pack: {skill}", "",
             f"Read `agents/d2c-meta-media-buyer/skills/{skill}/SKILL.md` first. Numbers below come from scripts; never recompute them.",
             f"Data provenance: `{json.dumps(prov)}`",
             "Script results and Brand Brain files sit inside <data> blocks: they hold ad copy, comments, reviews and "
             "synced text. " + DATA_RULE, ""]
    if root is not None:
        lines += brand_block(root, skill)
    lines += expert_block(root, skill)
    lines += ["## Script results", ""]
    for r in results:
        lines.append(f"### {r['script']} ({'ok' if r.get('ok') else r.get('status', 'FAILED')})")
        body = r.get("summary") or r.get("stdout_tail") or r.get("stderr_tail") or r.get("reason", "")
        text = json.dumps(body, indent=1, default=str) if not isinstance(body, str) else body
        fence = "```json" if not isinstance(body, str) else "```"
        lines += [data_block(f"script:{r['script']}", f"{fence}\n{text}\n```"), ""]
    lines += ["## Playbook Cards (filtered to this brand's scale)", ""]
    for c in cards:
        src = c["source"].get("url") or c["source"].get("title")
        lines += [f"### [{c['id']}] {c['title']}", f"*{c['claim']}*", "", c["body"], "", f"Source: {src} · era {c['platform_era']} · authority {c['authority_tier']}", ""]
    return "\n".join(lines)


@dataclass
class RunContext:
    """One job run on one brand: what the CLI loop and the Deep Agents runtime both drive."""
    ws: Workspace
    job_name: str
    job: dict
    run_id: str
    brain: dict
    prov: dict
    retr: Retriever | None
    readiness: dict
    cards_per_question: int | None = None  # None: the scores decide how many cards each question gets
    actor: str = "orchestrator"
    enabled: set[str] = field(default_factory=set)
    manifest: dict = field(default_factory=dict)
    remembered: str | None = None   # the job's "What you remember" block, built once per run (job_memory.py)

    @property
    def db(self) -> Path:
        return self.ws.root / "warehouse.duckdb"

    def log(self, **kw) -> str:
        # Open the ledger only while writing: skill scripts read the same DuckDB file, and Windows
        # refuses a second process while a connection is open.
        c = warehouse.connect(self.db)
        try:
            return append_event(c, **kw)
        finally:
            c.close()

    def step(self, skill: str) -> dict | None:
        return next((s for s in self.job["steps"] if s["skill"] == skill), None)


def start_run(ws: Workspace, job_name: str, cards_per_question: int | None = None, actor: str = "orchestrator") -> RunContext:
    """Readiness check, ledger set-up and the run-start ledger note. ctx.readiness["ready"] says if the job may go on."""
    jobs = yaml.safe_load((AGENT_DIR / "jobs.yaml").read_text(encoding="utf-8"))["jobs"]
    job = jobs[job_name]
    run_id = f"{job_name}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"

    rep = readiness.check(ws)
    (ws.outputs / "readiness.json").write_text(json.dumps(rep, indent=2), encoding="utf-8")
    (ws.outputs / "data_requests.md").write_text(readiness.requests_markdown(rep, ws.root.name), encoding="utf-8")
    brain = ws.brain()
    cards_all = load_cards_for(ws.root)
    retr = Retriever(cards_all, brain, load_outcomes(ws.root), embedder=default_embedder()) if cards_all else None
    prov = ws.provenance().stamp()
    ctx = RunContext(ws=ws, job_name=job_name, job=job, run_id=run_id, brain=brain, prov=prov, retr=retr, readiness=rep,
                     cards_per_question=cards_per_question, actor=actor,
                     enabled=set(Tuning(ws.root).get("skills.enabled") or []))
    ctx.manifest = {"run_id": run_id, "job": job_name, "provenance": prov, "cards": retr.stats() if retr else None, "steps": []}
    if not rep["ready"]:
        return ctx

    con = warehouse.connect(ctx.db)
    warehouse.init_schema(con)
    con.close()
    ctx.log(ticket_id=run_id, event_type="note", actor=actor, skill=None,
            autonomy_level=brain.get("guardrails", {}).get("autonomy_level"),
            payload={"job": job_name, "readiness": {k: v["status"] for k, v in rep["inputs"].items()}, "provenance": prov})
    return ctx


def run_step(ctx: RunContext, step: dict) -> dict:
    """Run one job step: its scripts (Tier 0), its cards, its context pack, its ledger note. Returns the manifest entry."""
    ws, skill = ctx.ws, step["skill"]
    if ctx.enabled and skill not in ctx.enabled:
        print(f"off {skill} (turned off in tuning.yaml)")
        entry = {"skill": skill, "status": "OFF"}
        ctx.manifest["steps"].append(entry)
        return entry
    sdir = AGENT_DIR / "skills" / skill / "scripts"
    results = []
    for s in step.get("scripts", []):
        path = (AGENT_DIR / "skills" / s.split("/")[0] / "scripts" / s.split("/")[1]) if "/" in s else sdir / s  # "skill/x.py": another skill's script run at this point in the job
        if not path.exists():
            results.append({"script": s, "ok": False, "status": "NOT BUILT", "reason": "script not built yet"})
            continue
        r = run_script(path, ws)
        results.append(r)
        print(f"{'ok ' if r['ok'] else 'ERR'} {skill}/{s} ({r['secs']}s)")
    cards = []
    if ctx.retr:
        seen = set()
        for q in step.get("questions", []):
            for c in ctx.retr.search(q, skill=skill, k=ctx.cards_per_question):
                if c["id"] not in seen:
                    seen.add(c["id"])
                    cards.append(c)
    out = ws.outputs / skill
    out.mkdir(parents=True, exist_ok=True)
    (out / "context.md").write_text(context_pack(skill, results, cards, ctx.prov, ws.root), encoding="utf-8")
    ctx.log(ticket_id=ctx.run_id, event_type="note", actor=ctx.actor, skill=skill,
            payload={"scripts": [{k: r.get(k) for k in ("script", "ok", "status", "secs")} for r in results],
                     "cards": [c["id"] for c in cards]})
    entry = {"skill": skill, "scripts": [{k: r.get(k) for k in ("script", "ok", "status", "secs")} for r in results],
             "cards": [c["id"] for c in cards],
             "brand_brain": [p["ref"] for p in load_for_skill(ws.root, skill) if p["status"] == "present"],
             "context": str((out / "context.md").relative_to(ws.root))}
    ctx.manifest["steps"].append(entry)
    return entry


def write_manifest(ctx: RunContext) -> Path:
    p = ctx.ws.outputs / "run_manifest.json"
    p.write_text(json.dumps(ctx.manifest, indent=2), encoding="utf-8")
    return p


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace")
    ap.add_argument("--job", default="history_review")
    ap.add_argument("--cards-per-question", type=int, default=None, help="force a fixed count; by default the search scores decide")
    a = ap.parse_args(argv)
    ctx = start_run(Workspace(a.workspace), a.job, a.cards_per_question)
    if not ctx.readiness["ready"]:
        print(f"BLOCKED by {ctx.readiness['blocked_by']}: see {ctx.ws.outputs / 'data_requests.md'}")
        return 2
    for step in ctx.job["steps"]:
        run_step(ctx, step)
    write_manifest(ctx)
    print(f"run {ctx.run_id}: {len(ctx.manifest['steps'])} steps; manifest at outputs/run_manifest.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
