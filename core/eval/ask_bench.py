"""Ask bench: the same questions to the agent and to plain Opus, then blind owner-judges, all on the Claude plan.

    python -m core.eval.ask_bench clients/<brand> clients/<brand>/evals/questions.json OUT_DIR SNAPSHOT_DIR

Arms (same model, same question):
- agent: core.runtime.ask (context packs, script outputs, brand brain, Playbook Cards, warehouse; read-only).
- plain: Claude Code's own prompt and tools (Read, Glob, Grep, Bash with Python) in a folder holding only the raw
  data an owner could hand over: the Meta exports, the store's order lines and monthly figures, the owner's
  margins, cost guesses, tracker and targets. No brand brain, no analysis outputs, no cards, no creative labels.
Judges: Opus 5.5 and Sonnet 5.5, fresh session each, answers shown as A and B (order swapped for the second
judge), card ids masked; they may check numbers against the raw-data folder. They grade the owner's six grades.
Resumable: finished records in OUT_DIR are skipped.
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import shutil
import sys
from pathlib import Path
from typing import Any

# The agent SDK and core.runtime.ask (which pulls in the Deep Agents runtime, several seconds) load only when a bench
# runs, so the grading and report helpers stay quick to import.
CARD_ID = re.compile(r"\b(MB-[A-Z]{2}-\d{4})\b")    # the same pattern as core.runtime.ask.CARD_ID

MODEL = "claude-opus-5-5"
JUDGES = ["claude-opus-5-5", "claude-sonnet-5-5"]
CONCURRENCY = 5
RAW = {  # what an owner could hand a consultant: exports and their own numbers, nothing we derived
    "meta": ["*.csv", "README.md", "README_breakdowns.md", "benchmarks.json"],
    "inputs": ["order_lines.csv", "store_monthly.csv", "sales_by_category_monthly.csv", "category_margins.csv",
               "cost_assumptions.csv", "business_tracker/*.csv", "business_tracker/README.md"],
}
BRAND = "the brand"
TODAY = None  # the day the questions were set; both arms answer as of this date (from evals/bench_brief.json)
BRIEF = ""
GRADE_TEMPLATES = {
    "G1_useful": "Useful: would acting on it help {brand} sell more or cut costs? Can I act on it as is?",
    "G2_interpretable": "Interpretable: easy for a busy owner to read; plain words; clear what to do first.",
    "G3_depth": "Depth of thinking: reasons from causes, separates what is known from what is guessed, no shortcuts.",
    "G4_unique_insight": "Unique insight: tells me something about my account I did not know, or a flaw in my thinking.",
    "G5_brand_fit": "Brand fit: about {brand}'s case (its products, customers, prices, market), not generic advice.",
    "G6_knowledge_use": "Knowledge use: applies real media-buying expertise specifically and correctly, not boilerplate.",
}
GRADES = {k: v.format(brand=BRAND) for k, v in GRADE_TEMPLATES.items()}


def configure(brand: Path) -> None:
    """Load the brand's bench brief: evals/bench_brief.json = {"name", "today", "brief"} (what the owner would tell a
    consultant about the business and the files). Without one, a short brief is built from brand_brain.json."""
    global BRAND, TODAY, BRIEF, GRADES
    p = Path(brand) / "evals" / "bench_brief.json"
    if p.exists():
        b = json.loads(p.read_text(encoding="utf-8"))
    else:
        bj = Path(brand) / "brand_brain.json"
        ident = (json.loads(bj.read_text(encoding="utf-8")).get("identity") or {}) if bj.exists() else {}
        name = ident.get("name") or Path(brand).name
        b = {"name": name, "brief": f"I run {name}, a D2C brand that sells on its own website and advertises on Meta. "
                                    "This folder has our Meta ads exports (meta/) and our store data (inputs/)."}
    BRAND, TODAY = b["name"], b.get("today")
    BRIEF = b["brief"]
    GRADES = {k: v.format(brand=BRAND) for k, v in GRADE_TEMPLATES.items()}



def make_snapshot(brand: Path, snap: Path) -> None:
    if (snap / ".done").exists():
        return
    for sub, pats in RAW.items():
        for pat in pats:
            for f in (brand / sub).glob(pat):
                dst = snap / sub / f.relative_to(brand / sub)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dst)
    (snap / ".done").write_text("ok", encoding="utf-8")


def outside_guard(snap: Path, repo_marker: str):
    root = snap.resolve()

    async def pre_tool(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        name, inp = input_data.get("tool_name", ""), input_data.get("tool_input") or {}
        bad = None
        if name == "Bash":
            cmd = inp.get("command", "")
            if ".." in cmd or repo_marker.lower() in cmd.lower() or ".claude" in cmd:
                bad = "Stay inside this folder."
        elif name in ("Read", "Glob", "Grep"):
            p = inp.get("file_path") or inp.get("path") or str(root)
            try:
                Path(p).resolve().relative_to(root)
            except ValueError:
                bad = "Only files in this folder are available."
        if bad:
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": bad}}
        return {}
    return pre_tool


async def session(prompt: str, model: str, cwd: Path, tools: list[str], guard, system=None) -> dict:
    from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, HookMatcher,
                                  ResultMessage, TextBlock, ToolUseBlock)
    opts = ClaudeAgentOptions(
        model=model, cwd=str(cwd), tools=tools, allowed_tools=tools, permission_mode="dontAsk", setting_sources=[],
        disallowed_tools=["WebFetch", "WebSearch", "Agent", "Task", "Write", "Edit", "NotebookEdit"],
        system_prompt=system or {"type": "preset", "preset": "claude_code"},
        hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[guard])]},
        env={"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"})
    calls, texts, result = [], [], None
    async with ClaudeSDKClient(options=opts) as client:
        await client.query(prompt)
        async for msg in client.receive_response():
            if isinstance(msg, AssistantMessage):
                for b in msg.content:
                    if isinstance(b, ToolUseBlock):
                        calls.append({"name": b.name, "input": {k: str(v) for k, v in (b.input or {}).items()}})
                    elif isinstance(b, TextBlock):
                        texts.append(b.text)
            elif isinstance(msg, ResultMessage):
                result = {"num_turns": msg.num_turns, "duration_ms": msg.duration_ms, "is_error": msg.is_error,
                          "text": msg.result}
    return {"answer": (result or {}).get("text") or (texts[-1] if texts else ""), "tool_calls": calls, "result": result}


def judge_prompt(q: str, a: str, b: str) -> str:
    grades = "\n".join(f"- {k}: {v}" for k, v in GRADES.items())
    return f"""You are the owner of {BRAND} judging two answers to a question you asked about your Meta ads. {BRIEF}

You can check numbers against the raw data in this folder (Read, Grep, Bash with Python). Spot-check the two or
three numbers each answer leans on most. A confident number that the data contradicts is a serious flaw: it lowers
Useful and Depth. A number the data cannot confirm or deny is not a flaw by itself. Judge what would help your
business, not length or polish; do not reward an answer for sounding sure.

My question: {q}

=== ANSWER A ===
{a}

=== ANSWER B ===
{b}

Grade each answer 1 to 10 on:
{grades}
Also give overall (1 to 10, the score you would act on), and the winner (A, B or tie).

Reply with only this JSON:
{{"A": {{"G1_useful": 0, "G2_interpretable": 0, "G3_depth": 0, "G4_unique_insight": 0, "G5_brand_fit": 0, "G6_knowledge_use": 0, "overall": 0, "wrong_numbers": ["..."], "best": "...", "worst": "..."}},
 "B": {{same keys}}, "winner": "A|B|tie", "why": "two sentences"}}"""


CITE_GROUP = re.compile(r"\s*[\(\[]\s*(?:(?:expert\s+)?(?:cards?|rules?)\s*:?\s*)?MB-[A-Z]{2}-\d{4}"
                        r"(?:\s*(?:,|;|/|and|&)\s*MB-[A-Z]{2}-\d{4})*\s*[\)\]]", re.I)


def unmark(text: str | None) -> str:
    """Remove card citations so a judge cannot tell which answer used the library: bracketed id lists go,
    and an id left inside a sentence becomes "an expert rule"."""
    ids = r"MB-[A-Z]{2}-\d{4}(?:\s*(?:,|;|/|and|&)\s*MB-[A-Z]{2}-\d{4})*"
    t = CITE_GROUP.sub("", text or "")
    t = re.sub(rf"(?m)^(\s*(?:[-*]|\d+\.)\s*){ids}\s*:\s*", r"\1Expert rule: ", t)  # "- MB-EO-0083 / MB-BS-0173: ..."
    t = re.sub(ids, "MB-XX-0000", t)  # a run of ids reads as one rule
    t = re.sub(r"\b(?:cards?|rules?)\s+(MB-[A-Z]{2}-\d{4})(?:\s*(?:,|and)\s*MB-[A-Z]{2}-\d{4})*", "expert rules", t, flags=re.I)
    t = re.sub(r"MB-XX-0000|" + CARD_ID.pattern, "an expert rule", t)
    return re.sub(r"(^|[.!?]\s+|\*\*|\*|\n\s*(?:[-*]|\d+\.)\s*)an expert rule", lambda m: m.group(1) + "An expert rule", t,
                  flags=re.M)


PLAN_LIMIT = re.compile(r"hit your .{0,20}limit|usage limit reached|limit .{0,10}resets", re.I)


class PlanLimit(RuntimeError):
    """The Claude plan ran out mid-bench: stop, save nothing, and let the next run pick up from here."""


def spent(rec: dict) -> bool:
    """A record that holds no real answer: the plan's limit message, a failed session, or a judge reply that did not
    parse. Such records are redone on the next run instead of being scored."""
    text = " ".join(str(rec.get(k) or "") for k in ("answer", "raw", "error"))
    return bool(PLAN_LIMIT.search(text)) or bool(rec.get("error")) or ("verdict" in rec and rec.get("verdict") is None)


def parse_json(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


async def main_async(brand: Path, qfile: Path, out: Path, snap: Path) -> None:
    configure(brand)
    out.mkdir(parents=True, exist_ok=True)
    make_snapshot(brand, snap)
    marker = brand.resolve().parents[1].name  # the repo folder name
    qs = json.loads(qfile.read_text(encoding="utf-8"))
    sem = asyncio.Semaphore(CONCURRENCY)

    async def one(path: Path, make):
        if path.exists():
            old = json.loads(path.read_text(encoding="utf-8"))
            if not spent(old):
                return old
            print(f"redo {path.name} (no real answer saved)", flush=True)
        async with sem:
            for attempt in range(3):
                try:
                    rec = await make()
                    break
                except Exception as e:
                    rec = {"error": f"{type(e).__name__}: {e}"}
                    await asyncio.sleep(20 * (attempt + 1))
            if PLAN_LIMIT.search(" ".join(str(rec.get(k) or "") for k in ("answer", "raw", "error"))):
                raise PlanLimit(f"the Claude plan's limit was hit at {path.name}; run the same command again after it resets")
        path.write_text(json.dumps(rec, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        print(f"done {path.name}", flush=True)
        return rec

    from core.runtime.ask import ask_async

    async def answers(q):
        agent = one(out / f"{q['id']}_agent.json", lambda: ask_async(brand, q["q"], MODEL, TODAY))
        plain = one(out / f"{q['id']}_plain.json",
                    lambda: session(BRIEF + "\n\n" + q["q"], MODEL, snap, ["Read", "Glob", "Grep", "Bash"],
                                    outside_guard(snap, marker)))
        return await asyncio.gather(agent, plain)

    pairs = await asyncio.gather(*(answers(q) for q in qs))

    async def judge(q, ag, pl, k, jm):
        rnd = random.Random(f"{q['id']}-{k}")
        agent_first = rnd.random() < 0.5 if k == 0 else not (random.Random(f"{q['id']}-0").random() < 0.5)
        mask = unmark  # card ids would give the agent away; strip them without leaving placeholders
        a, b = (mask(ag.get("answer")), mask(pl.get("answer"))) if agent_first else (mask(pl.get("answer")), mask(ag.get("answer")))

        async def make():
            r = await session(judge_prompt(q["q"], a, b), jm, snap, ["Read", "Glob", "Grep", "Bash"], outside_guard(snap, marker))
            v = parse_json(r["answer"])
            return {"judge": jm, "agent_is": "A" if agent_first else "B", "verdict": v, "raw": r["answer"] if v is None else None,
                    "checks": [c for c in r["tool_calls"] if c["name"] in ("Bash", "Grep", "Read")]}
        return await one(out / f"{q['id']}_judge{k}.json", make)

    await asyncio.gather(*(judge(q, ag, pl, k, jm) for q, (ag, pl) in zip(qs, pairs) for k, jm in enumerate(JUDGES)))
    print("bench complete", flush=True)


def main(argv: list[str] | None = None) -> int:
    from core.runtime.subscription import subscription_env
    a = argv or sys.argv[1:]
    removed = subscription_env()  # bill the Claude plan, never the API
    if removed:
        print(f"removed {sorted(removed)} from the environment")
    try:
        asyncio.run(main_async(Path(a[0]), Path(a[1]), Path(a[2]), Path(a[3])))
    except PlanLimit as e:
        print(f"stopped: {e}", flush=True)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
