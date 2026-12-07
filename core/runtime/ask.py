"""Ask the agent one question, on the owner's Claude plan, and keep a record of everything it retrieved.

    python -m core.runtime.ask clients/brand-01 "Should I raise my Meta budget next month?"

The agent answers from the latest job run's context packs and script outputs, the brand brain, the
Playbook Cards (BM25 search, filtered to the brand's scale) and read-only warehouse queries. It cannot
rerun jobs, draft tickets or write anything. The record lists every file read (with line ranges), every
card search with its hits, every SQL query, the cards that sat inside the packs it read, and the card
ids the answer cites.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, HookMatcher, ResultMessage,
                              SystemMessage, TextBlock, ToolUseBlock, create_sdk_mcp_server)

from core.engine.workspace import AGENT_DIR, Workspace
import yaml

from core.knowledge.card_outcomes import load_outcomes
from core.knowledge.card_retriever import Retriever, default_embedder, load_cards_for
from core.orchestrator.run import RunContext
from core.runtime.action_log import actions_from_transcript, chain
from core.runtime.agent import AUTONOMY_WORDS, RUNTIME_DIR
from core.runtime.subscription import SERVER, Paths, _jsonable, _mcp_tools, _normalise_call, guard, subscription_env
from core.runtime.tools import autonomy_level

ASK_TOOLS = ("query_warehouse", "run_python", "get_cards", "read_cards", "similar_ads")
READ_ONLY = ["Read", "Glob", "Grep"]
CARD_ID = re.compile(r"\b(MB-[A-Z]{2}-\d{4})\b")
PACK_CARD = re.compile(r"^### \[(MB-[A-Z]{2}-\d{4})\] (.+)$")
SOURCES_NOTE = re.compile(r"<!--\s*(?:cards|sources)\s*:.*?-->", re.I | re.S)


def ask_prompt(ctx, today: str | None = None) -> str:
    level = autonomy_level(ctx)
    text = (RUNTIME_DIR / "ask.md").read_text(encoding="utf-8")
    text = text.replace("{today}", today or time.strftime("%d %B %Y")).replace("{autonomy_level}", str(level)).replace("{autonomy_words}", AUTONOMY_WORDS.get(level, AUTONOMY_WORDS[2]))
    from core.runtime.agent import losses_note
    return text + losses_note(ctx) + "\n\n## rules.md (always applies)\n\n" + (AGENT_DIR / "rules.md").read_text(encoding="utf-8") + (
        "\n\n## Tool names here\n`mcp__aib__get_cards`, `mcp__aib__read_cards`, `mcp__aib__similar_ads`, `mcp__aib__query_warehouse`, `mcp__aib__run_python`; read files with `Read` "
        "(use offset and limit for long files), and search with `Glob` and `Grep`.")


def pack_cards_read(paths: Paths, calls: list[dict]) -> list[dict]:
    """Cards that sat inside the line ranges of the context packs the agent read."""
    seen: dict[str, dict] = {}
    for c in calls:
        if c["name"] != "read_file":
            continue
        vp = c["input"].get("file_path") or ""
        if not vp.endswith("/context.md"):
            continue
        real = Path(paths.real(vp))
        if not real.exists():
            continue
        lines = real.read_text(encoding="utf-8").splitlines()
        start = int(c["input"].get("offset") or 1)
        end = start + int(c["input"].get("limit") or 2000)
        for i, line in enumerate(lines, 1):
            m = PACK_CARD.match(line)
            if m and start <= i < end:
                seen.setdefault(m.group(1), {"id": m.group(1), "title": m.group(2), "pack": vp})
    return list(seen.values())


async def _ask(ctx, question: str, model: str, today: str | None = None) -> dict:
    paths = Paths(ctx)
    audit: dict = {}
    tools = [t for t in _mcp_tools(ctx, audit, paths) if t.name in ASK_TOOLS]
    server = create_sdk_mcp_server(SERVER, tools=tools)
    mcp_names = [f"mcp__{SERVER}__{n}" for n in ASK_TOOLS]

    async def pre_tool(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        reason = guard(paths, input_data.get("tool_name", ""), input_data.get("tool_input") or {})
        if reason:
            audit.setdefault("denied", []).append({"tool": input_data.get("tool_name"), "reason": reason})
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": reason}}
        return {}

    options = ClaudeAgentOptions(
        system_prompt=paths.real(ask_prompt(ctx, today)), model=model, tools=READ_ONLY, allowed_tools=READ_ONLY + mcp_names,
        disallowed_tools=["Bash", "Write", "Edit", "WebFetch", "WebSearch", "NotebookEdit", "Agent", "Task"],
        permission_mode="dontAsk", mcp_servers={SERVER: server}, strict_mcp_config=True, setting_sources=[],
        hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[pre_tool])]}, cwd=str(paths.ws), add_dirs=[str(paths.agent)],
        env={"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"},
    )
    calls, texts, transcript, result, auth = [], [], [], None, None
    async with ClaudeSDKClient(options=options) as client:
        await client.query(question)
        async for msg in client.receive_response():
            transcript.append(_jsonable(msg))
            if isinstance(msg, SystemMessage) and getattr(msg, "subtype", "") == "init":
                auth = (msg.data or {}).get("apiKeySource")
            elif isinstance(msg, AssistantMessage):
                for b in msg.content:
                    if isinstance(b, ToolUseBlock):
                        calls.append(_normalise_call(b.name, b.input or {}, paths))
                    elif isinstance(b, TextBlock):
                        texts.append(b.text)
            elif isinstance(msg, ResultMessage):
                result = {"num_turns": msg.num_turns, "duration_ms": msg.duration_ms, "is_error": msg.is_error,
                          "notional_cost_usd": msg.total_cost_usd, "text": msg.result,
                          "usage": getattr(msg, "usage", None) if isinstance(getattr(msg, "usage", None), dict) else None}
    raw = (result or {}).get("text") or (texts[-1] if texts else "")
    # The owner reads plain words; the card ids the answer used ride in a trailing comment, kept for the record.
    answer = SOURCES_NOTE.sub("", raw).rstrip()
    reads =[{"file": c["input"]["file_path"], "offset": c["input"].get("offset"), "limit": c["input"].get("limit")}
             for c in calls if c["name"] == "read_file"]
    return {
        "question": question, "answer": answer, "model": model, "api_key_source": auth, "result": result,
        "files_read": reads,
        "searches": [{"tool": c["name"], "input": c["input"]} for c in calls if c["name"] in ("Glob", "Grep")],
        "card_searches": [r for r in audit.get("retrievals", []) if r["kind"] == "cards"],
        "warehouse_queries": [r for r in audit.get("retrievals", []) if r["kind"] == "warehouse"],
        "python_runs": [r for r in audit.get("retrievals", []) if r["kind"] == "python"],
        "pack_cards_read": pack_cards_read(paths, calls),
        "cards_cited": sorted(set(CARD_ID.findall(raw))),
        "denied": audit.get("denied", []),
        "actions": chain(actions_from_transcript(transcript, {paths.ws.as_posix(): "/workspace/", paths.agent.as_posix(): "/agent/"})),
        "transcript": transcript,
    }


def ask_context(ws: Workspace) -> RunContext:
    """A read-only context: no readiness files, no ledger writes, so many questions can run side by side."""
    jobs = yaml.safe_load((AGENT_DIR / "jobs.yaml").read_text(encoding="utf-8"))["jobs"]
    brain = ws.brain()
    return RunContext(ws=ws, job_name="ask", job=jobs["history_review"], run_id=f"ask-{time.strftime('%Y%m%dT%H%M%S')}",
                      brain=brain, prov={}, retr=Retriever(load_cards_for(ws.root), brain, load_outcomes(ws.root), embedder=default_embedder()), readiness={"ready": True}, actor="ask")


async def ask_async(workspace: str | Path, question: str, model: str = "claude-opus-5-5", today: str | None = None) -> dict:
    t0 = time.time()
    rec = await _ask(ask_context(Workspace(workspace)), question, model, today)
    rec["seconds"] = round(time.time() - t0)
    return rec


def ask(workspace: str | Path, question: str, model: str = "claude-opus-5-5") -> dict:
    ws = Workspace(workspace)
    ctx = ask_context(ws)
    removed = subscription_env()
    t0 = time.time()
    try:
        rec = asyncio.run(_ask(ctx, question, model))
    finally:
        os.environ.update(removed)
    rec["seconds"] = round(time.time() - t0)
    return rec


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace")
    ap.add_argument("question")
    ap.add_argument("--model", default="claude-opus-5-5")
    ap.add_argument("--out", help="write the full record (answer, retrievals, transcript) to this JSON file")
    a = ap.parse_args(argv)
    rec = ask(a.workspace, a.question, a.model)
    if a.out:
        Path(a.out).write_text(json.dumps(rec, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print(rec["answer"])
    print(f"\n-- {len(rec['files_read'])} reads, {len(rec['card_searches'])} card searches, "
          f"{len(rec['warehouse_queries'])} queries, cites {rec['cards_cited']}, {rec['seconds']}s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
