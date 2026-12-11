"""Subscription engine: the same agent on Claude Code (Claude Agent SDK), billed to the owner's Claude plan.

Deep Agents (LangChain) can only call the paid API. This engine runs the same job with the same tools,
rules, subagents, write guard and audit through the local `claude` CLI and its logged-in subscription.
Any ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN is removed from the environment first, and the run records
the auth source Claude Code reports, so a run can never silently bill the API.

Isolation: no user or project settings, no other MCP servers, no plugins; only Read/Glob/Grep/Write/Edit,
the subagent tool and our MCP tools. A PreToolUse hook allows reads only in the brand folder and the pack,
and writes only under outputs/agent/.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from claude_agent_sdk import (AgentDefinition, AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, HookMatcher,
                              ResultMessage, SystemMessage, ToolUseBlock, create_sdk_mcp_server, tool)

from core.engine.paths import AGENT_DIR
from core.orchestrator.run import RunContext
from core.runtime.agent import RUNTIME_DIR, system_prompt
from core.runtime.tools import make_tools

from core.memory.safe_query import order_rows_allowed, private_path

SERVER = "aib"
BUILTIN = ["Read", "Glob", "Grep", "Write", "Edit", "Agent", "Task"]
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
READ_TOOLS = {"Read", "Glob", "Grep"}
SECRET_NAMES = (".env", ".dev.vars", "credentials", ".mcp.json", ".mcp_oauth")
# Superseded, simulated or test-value files stay on disk for history; no tool reads them for an answer.
SUPERSEDED = ("/brand_brain/archive/", "/inputs/simulated/", "_test.", "_test_")
API_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")
VIRTUAL_ROOT = re.compile(r"(?<![\w.-])/(workspace|agent)/")   # a virtual path in a prompt or tool result


class Paths:
    """Maps the virtual paths in prompts and tool results to real folders, and back for the audit."""

    def __init__(self, ctx: RunContext):
        self.ws = ctx.ws.root.resolve()
        self.agent = AGENT_DIR.resolve()
        self.out = (ctx.ws.outputs / "agent").resolve()

    def real(self, text: str) -> str:
        """One pass, and only where a virtual path starts: `/workspace/outputs/agent/brief.md` keeps its
        `outputs/agent/` (two chained replaces turned it into the pack's folder)."""
        roots = {"workspace": self.ws.as_posix() + "/", "agent": self.agent.as_posix() + "/"}
        return VIRTUAL_ROOT.sub(lambda m: roots[m.group(1)], text)

    def virtual(self, p: str) -> str:
        q = Path(p).resolve().as_posix() if p else ""
        for root, v in ((self.ws, "/workspace/"), (self.agent, "/agent/")):
            if q.lower().startswith(root.as_posix().lower() + "/"):
                return v + q[len(root.as_posix()) + 1:]
        return p

    def inside(self, p: str, root: Path) -> bool:
        try:
            Path(p).resolve().relative_to(root)
            return True
        except ValueError:
            return False


def guard(paths: Paths, tool_name: str, tool_input: dict) -> str | None:
    """Reason to deny this call, or None to allow it."""
    if tool_name in WRITE_TOOLS:
        p = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        if not p or not paths.inside(p, paths.out):
            return f"Writes are allowed only under {paths.out.as_posix()}/ (level 1 shadow)."
    if tool_name in ("Agent", "Task") and tool_input.get("run_in_background"):
        return "Run subagents in the foreground here and wait for their answer (call again without run_in_background)."
    if tool_name in READ_TOOLS:
        p = tool_input.get("file_path") or tool_input.get("path") or str(paths.ws)
        if any(s in part.lower() for part in Path(p).parts for s in SECRET_NAMES):
            return "Secrets files are never read."
        if not (paths.inside(p, paths.ws) or paths.inside(p, paths.agent)):
            return "Reads are allowed only in the brand folder and the agent pack."
        if private_path(Path(p).as_posix(), order_rows_allowed(paths.ws)):
            return "Raw order rows and store exports stay behind the privacy wall: use query_warehouse on the safe.* views."
        if tool_name == "Grep" and not order_rows_allowed(paths.ws) and paths.inside(str(paths.ws / "inputs"), Path(p).resolve()):
            return "Grep a narrower folder (meta/, outputs/, brand_brain/, inputs/<file>): inputs/ holds raw order rows."
        if tool_name == "Read" and any(s in Path(p).as_posix().lower() for s in SUPERSEDED):
            return "Superseded, simulated or test-value file: kept for history only, never used for an answer."
    return None


def subscription_env() -> dict[str, str]:
    """Strip API credentials so the CLI falls back to the logged-in subscription."""
    removed = {}
    for k in API_ENV:
        if k in os.environ:
            removed[k] = os.environ.pop(k)
    return removed


def _mcp_tools(ctx: RunContext, audit: dict, paths: Paths) -> list:
    out = []
    for name, lc in make_tools(ctx, audit).items():
        schema = lc.args_schema.model_json_schema() if hasattr(lc.args_schema, "model_json_schema") else dict(lc.args_schema)

        def make(lc_tool=lc):
            async def handler(args: dict[str, Any]) -> dict[str, Any]:
                try:
                    text = await asyncio.to_thread(lc_tool.invoke, args)
                except Exception as e:
                    text = f"TOOL ERROR: {type(e).__name__}: {e}"
                return {"content": [{"type": "text", "text": paths.real(str(text))}]}
            return handler

        out.append(tool(name, lc.description, schema)(make()))
    return out


def _subagents(paths: Paths, model: str) -> dict[str, AgentDefinition]:
    read = ["Read", "Glob", "Grep"] + [f"mcp__{SERVER}__{n}" for n in ("query_warehouse", "run_python", "get_cards", "read_cards", "similar_ads")]
    return {
        "creative-intel": AgentDefinition(
            description="Reads the creative-intel context pack and returns Creative DNA as JSON (winning_patterns, "
                        "losing_patterns, briefs, caveats). Call it after run_job_step('creative-intel').",
            prompt=paths.real((RUNTIME_DIR / "creative_intel.md").read_text(encoding="utf-8"))
            + "\n\nReturn only a JSON object with keys winning_patterns, losing_patterns, briefs, caveats.",
            tools=read, model=model, background=False),
        "reviewer": AgentDefinition(
            description="Read-only senior reviewer. Checks outputs/agent/brief.md against the context packs, tickets "
                        "and rules.md; returns JSON with verdict, issues (severity, where, problem, fix), untraced_numbers.",
            prompt=paths.real((RUNTIME_DIR / "reviewer.md").read_text(encoding="utf-8"))
            + "\n\nReturn only a JSON object with keys verdict (pass or revise), issues, untraced_numbers.",
            tools=read, model=model, background=False),
    }


def tool_names_note(mcp_names: list[str]) -> str:
    """The prompt's list of tool names, built from the tools this run really has (so none is left out)."""
    names = ", ".join(f"`{n}`" for n in mcp_names)
    return (f"\n\n## Tool names here\nYour tools are {names}; read files with `Read` (use offset and limit for long "
            "files), write the brief with `Write`, and call subagents with the subagent tool.")


def _jsonable(m: Any) -> Any:
    if is_dataclass(m):
        return {"type": type(m).__name__, **{k: _jsonable(v) for k, v in asdict(m).items()}}
    if isinstance(m, (list, tuple)):
        return [_jsonable(x) for x in m]
    if isinstance(m, dict):
        return {k: _jsonable(v) for k, v in m.items()}
    return m if isinstance(m, (str, int, float, bool, type(None))) else str(m)


async def _run(ctx: RunContext, model: str, ask: str, audit: dict, run_dir: Path, max_turns: int | None) -> dict:
    paths = Paths(ctx)
    server = create_sdk_mcp_server(SERVER, tools=_mcp_tools(ctx, audit, paths))
    mcp_names = [f"mcp__{SERVER}__{n}" for n in make_tools(ctx, {}).keys()]
    rules = (AGENT_DIR / "rules.md").read_text(encoding="utf-8")
    prompt = paths.real(system_prompt(ctx)) + "\n\n## rules.md (always applies)\n\n" + rules + tool_names_note(mcp_names)

    async def pre_tool(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        reason = guard(paths, input_data.get("tool_name", ""), input_data.get("tool_input") or {})
        if reason:
            audit.setdefault("denied", []).append({"tool": input_data.get("tool_name"), "reason": reason})
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": reason}}
        return {}

    options = ClaudeAgentOptions(
        system_prompt=prompt,
        model=model,
        tools=BUILTIN,
        allowed_tools=BUILTIN + mcp_names,
        disallowed_tools=["Bash", "WebFetch", "WebSearch", "NotebookEdit", "KillShell", "BashOutput"],
        permission_mode="dontAsk",
        mcp_servers={SERVER: server},
        strict_mcp_config=True,
        setting_sources=[],
        agents=_subagents(paths, model),
        hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[pre_tool])]},
        cwd=str(paths.ws),
        add_dirs=[str(paths.agent)],
        max_turns=max_turns,
        # Subagents answer in the foreground, and nothing waits on a fixed clock: 0 = no ceiling on the CLI's wait.
        env={"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1", "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": "0"},
    )
    rec: dict = {"tool_calls": [], "auth": None, "result": None, "turns": []}
    started = time.time()
    steps = [s["skill"] for s in ctx.job["steps"]]
    with open(run_dir / "transcript.jsonl", "w", encoding="utf-8") as tf:
        async with ClaudeSDKClient(options=options) as client:
            prompt_text = ask
            while True:
                calls_before = len(rec["tool_calls"])
                await client.query(prompt_text)
                async for msg in client.receive_response():
                    tf.write(json.dumps(_jsonable(msg), ensure_ascii=False, default=str) + "\n")
                    tf.flush()
                    if isinstance(msg, SystemMessage) and getattr(msg, "subtype", "") == "init":
                        d = msg.data or {}
                        rec["auth"] = {"apiKeySource": d.get("apiKeySource"), "model": d.get("model"),
                                       "tools": d.get("tools"), "mcp_servers": d.get("mcp_servers")}
                    elif isinstance(msg, AssistantMessage):
                        for b in msg.content:
                            if isinstance(b, ToolUseBlock):
                                rec["tool_calls"].append(_normalise_call(b.name, b.input or {}, paths))
                    elif isinstance(msg, ResultMessage):
                        rec["result"] = _merge_result(rec["result"], msg)
                gaps = finish_gaps(paths, steps, audit, rec["tool_calls"], started)
                progressed = len(rec["tool_calls"]) > calls_before
                rec["turns"].append({"gaps_after": gaps, "tool_calls": len(rec["tool_calls"]) - calls_before})
                # No fixed number of rounds: keep going while the job is unfinished and the agent is still doing work.
                if not gaps or not progressed or (rec["result"] or {}).get("is_error"):
                    rec["unfinished"] = gaps
                    break
                prompt_text = ("You ended your turn before the job was finished. Still missing: " + "; ".join(gaps)
                               + ". Subagents run in the foreground here, so call them and wait for their answer. "
                                 "Carry on from where you stopped; do not redo finished steps.")
    return rec


def finish_gaps(paths: Paths, steps: list[str], audit: dict, tool_calls: list[dict], started: float) -> list[str]:
    """What the job still lacks: every step run, a brief written in this run, the reviewer called, the owner told."""
    gaps = []
    missed = [s for s in steps if s not in audit.get("steps_run", [])]
    if missed:
        gaps.append("run_job_step for " + ", ".join(missed))
    brief = paths.out / "brief.md"
    # file times can read slightly earlier than the clock (coarse filesystem timestamps), so allow 2 seconds
    if not brief.exists() or brief.stat().st_mtime < started - 2:
        gaps.append("the brief at outputs/agent/brief.md (not written in this run yet)")
    called = {(c["input"] or {}).get("subagent_type") for c in tool_calls if c["name"] == "task" and isinstance(c["input"], dict)}
    if "reviewer" not in called:
        gaps.append("the reviewer subagent's check of the brief")
    if not any(c["name"] == "notify_owner" for c in tool_calls):
        gaps.append("notify_owner")
    return gaps


def _merge_result(prev: dict | None, msg: ResultMessage) -> dict:
    cur = {"subtype": msg.subtype, "is_error": msg.is_error, "num_turns": msg.num_turns, "duration_ms": msg.duration_ms,
           "usage": msg.usage, "notional_cost_usd": msg.total_cost_usd}
    rounds = (prev or {}).get("rounds", []) + [dict(cur)]
    cur["num_turns"] = sum(r["num_turns"] or 0 for r in rounds)  # several rounds in one session: add up turns and time
    cur["duration_ms"] = sum(r["duration_ms"] or 0 for r in rounds)
    cur["rounds"] = rounds
    return cur


def _normalise_call(name: str, inp: dict, paths: Paths) -> dict:
    """Map Claude Code tool calls onto the audit's names: read_file, task, run_job_step..."""
    if name == "Read":
        return {"name": "read_file", "input": {"file_path": paths.virtual(inp.get("file_path", "")),
                                               "offset": inp.get("offset"), "limit": inp.get("limit")}}
    if name in ("Agent", "Task"):
        return {"name": "task", "input": {"subagent_type": inp.get("subagent_type"), "description": inp.get("description")}}
    if name.startswith(f"mcp__{SERVER}__"):
        return {"name": name.split("__", 2)[2], "input": inp}
    return {"name": name, "input": inp}


def run_subscription(ctx: RunContext, model: str, ask: str, audit: dict, run_dir: Path, max_turns: int | None = None) -> dict:
    removed = subscription_env()
    try:
        rec = asyncio.run(_run(ctx, model, ask, audit, run_dir, max_turns))
    finally:
        os.environ.update(removed)
    rec["api_env_removed"] = sorted(removed)
    return rec
