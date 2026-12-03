"""Run one job with the Deep Agents runtime (step 1: autonomy level 1, shadow, local).

    python -m core.runtime.run clients/brand-01 --job history_review                 # subscription (default)
    python -m core.runtime.run clients/brand-01 --job daily_check --model claude-sonnet-5-5
    python -m core.runtime.run clients/brand-01 --engine deepagents                  # Deep Agents, paid API
    python -m core.runtime.run clients/brand-01 --scripts-only     # no model: run every step through the tools

Engines: `subscription` (default; Claude Code via the Agent SDK on the owner's Claude plan, API keys stripped)
and `deepagents` (LangChain Deep Agents; needs ANTHROPIC_API_KEY and bills the API).
Writes outputs/agent/: brief.md, agent_tickets.json, outbox/, and runs/<run_id>/ with the transcript,
tool calls, token use and the harness audit. State is checkpointed in outputs/agent/checkpoints.sqlite.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from core.engine.workspace import AGENT_DIR, REPO, Workspace
from core.orchestrator.run import start_run, write_manifest
from core.runtime.action_log import write as write_actions
from core.runtime.audit import run_audit, summary_line
from core.runtime.tools import agent_dir, autonomy_level, make_tools

DEFAULT_MODEL = {"history_review": "claude-opus-5-5", "weekly_review": "claude-opus-5-5",
                 "daily_check": "claude-sonnet-5-5"}
KEY_FOR = {"anthropic": "ANTHROPIC_API_KEY", "google_genai": "GOOGLE_API_KEY", "deepseek": "DEEPSEEK_API_KEY",
           "openai": "OPENAI_API_KEY"}


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


class Recorder(BaseCallbackHandler):
    """Every tool call (main agent and subagents) and every model call's token use."""

    def __init__(self) -> None:
        self.tool_calls: list[dict] = []
        self.usage: dict[str, dict[str, int]] = {}

    def on_tool_start(self, serialized: dict, input_str: str, *, inputs: dict | None = None, **kw: Any) -> None:
        name = (serialized or {}).get("name") or kw.get("name") or "?"
        inp: Any = inputs
        if inp is None:
            try:
                inp = json.loads(input_str)
            except (TypeError, ValueError):
                inp = input_str
        self.tool_calls.append({"name": name, "input": inp, "t": round(time.time(), 1)})

    def on_llm_end(self, response, **kw: Any) -> None:
        for gens in response.generations:
            for g in gens:
                msg = getattr(g, "message", None)
                um = getattr(msg, "usage_metadata", None) or {}
                model = (getattr(msg, "response_metadata", None) or {}).get("model_name", "?")
                u = self.usage.setdefault(model, {"calls": 0, "input_tokens": 0, "output_tokens": 0,
                                                  "cache_read": 0, "cache_creation": 0})
                u["calls"] += 1
                u["input_tokens"] += um.get("input_tokens", 0)
                u["output_tokens"] += um.get("output_tokens", 0)
                d = um.get("input_token_details") or {}
                u["cache_read"] += d.get("cache_read", 0)
                u["cache_creation"] += d.get("cache_creation", 0)


def _picked(root: Path, a) -> dict:
    """Settings > Models for the long reviews (core/models.py), unless --engine / --model were given. Sets a.engine."""
    try:
        from core import models  # noqa: PLC0415
        c = models.choice(root, "deep_jobs")
    except Exception:  # noqa: BLE001
        c = {"provider": "anthropic", "connection": "plan", "model": ""}
    if a.engine is None:
        a.engine = "subscription" if c["provider"] == "anthropic" and c["connection"] == "plan" else "deepagents"
    if a.model or not c.get("model"):
        return {}
    if a.engine == "subscription":
        return {"model": c["model"]} if c["provider"] == "anthropic" else {}
    from core import models  # noqa: PLC0415
    return {"model": models.langchain_id(c), "provider": c["provider"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace")
    ap.add_argument("--job", default="history_review")
    ap.add_argument("--engine", choices=["subscription", "deepagents"], default=None,
                    help="default: from Settings > Models (models.yaml): Claude on the plan -> subscription, else deepagents")
    ap.add_argument("--model", default=None, help="e.g. claude-opus-5-5 (deepagents takes provider:model too)")
    ap.add_argument("--scripts-only", action="store_true", help="no model: run every step through the tools")
    ap.add_argument("--max-model-calls", type=int, default=None,
                    help="optional cap on model calls; by default there is none and the agent runs until it is done")
    a = ap.parse_args(argv)

    ws = Workspace(a.workspace)
    ctx = start_run(ws, a.job, actor="deep-agent")
    if not ctx.readiness["ready"]:
        print(f"BLOCKED by {ctx.readiness['blocked_by']}: see {ws.outputs / 'data_requests.md'}")
        return 2
    steps = [s["skill"] for s in ctx.job["steps"]]
    audit: dict = {}
    run_dir = agent_dir(ctx) / "runs" / ctx.run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    if a.scripts_only:
        tools = make_tools(ctx, audit)
        for s in steps:
            json.loads(tools["run_job_step"].invoke({"skill": s}))
        write_manifest(ctx)
        print(f"scripts-only {ctx.run_id}: {len(audit['steps_run'])}/{len(steps)} steps; tools available: {sorted(tools)}")
        return 0

    picked = _picked(ws.root, a)
    model = a.model or picked.get("model") or DEFAULT_MODEL.get(a.job, "claude-sonnet-5-5")
    brand = ctx.brain.get("identity", {}).get("name", ws.root.name)
    ask = (f"Run the {a.job} job for {brand}: {ctx.job.get('purpose', '')} "
           f"Autonomy level {autonomy_level(ctx)}. Follow your instructions step by step and finish with the brief, "
           f"the reviewer's check and notify_owner.")
    t0 = time.time()
    status, extra = "ok", {}
    if a.engine == "subscription":
        from core.runtime.subscription import run_subscription  # noqa: PLC0415

        model = model.split(":", 1)[-1]
        try:
            rec = run_subscription(ctx, model, ask, audit, run_dir, max_turns=a.max_model_calls)
        except Exception as e:  # noqa: BLE001 - keep the audit even when the run dies
            rec = {"tool_calls": [], "auth": None, "result": None}
            status = f"error: {type(e).__name__}: {e}"
            print(status, file=sys.stderr)
        tool_calls = rec["tool_calls"]
        usage = rec.get("result")
        extra = {"auth": rec.get("auth"), "api_env_removed": rec.get("api_env_removed"), "denied": audit.get("denied", []),
                 "rounds": rec.get("turns", []), "unfinished": rec.get("unfinished")}
        src = (rec.get("auth") or {}).get("apiKeySource")
        if src not in (None, "none"):
            print(f"WARNING: Claude Code reported apiKeySource={src!r}; this run may have billed the API.")
        if rec.get("result") and rec["result"].get("is_error"):
            status = f"error: {rec['result'].get('subtype')}"
    else:
        load_dotenv(ws.root / ".env")     # the brand's keys first, then the repo's
        load_dotenv(REPO / ".env")
        if picked.get("provider") == "custom":   # an OpenAI-compatible service: point the OpenAI client at it
            os.environ["OPENAI_API_KEY"] = os.environ.get("CUSTOM_LLM_API_KEY", "")
            os.environ["OPENAI_BASE_URL"] = os.environ["OPENAI_API_BASE"] = os.environ.get("CUSTOM_LLM_BASE_URL", "")
        model = model if ":" in model else f"anthropic:{model}"
        key = KEY_FOR.get(model.split(":", 1)[0])
        if key and not os.environ.get(key):
            print(f"{key} is not set. Set it in your own shell or in the repo's .env (gitignored), then run again.")
            return 3
        from langgraph.checkpoint.sqlite import SqliteSaver  # noqa: PLC0415 - only needed for API runs

        from core.runtime.agent import build_agent  # noqa: PLC0415

        saver = SqliteSaver(sqlite3.connect(str(agent_dir(ctx) / "checkpoints.sqlite"), check_same_thread=False))
        agent = build_agent(ctx, model, checkpointer=saver, audit=audit, model_call_limit=a.max_model_calls)
        rec_cb = Recorder()
        config = {"configurable": {"thread_id": ctx.run_id}, "recursion_limit": a.max_model_calls * 10 if a.max_model_calls else sys.maxsize, "callbacks": [rec_cb]}
        with open(run_dir / "transcript.jsonl", "w", encoding="utf-8") as tf:
            try:
                for update in agent.stream({"messages": [{"role": "user", "content": ask}]}, config=config, stream_mode="updates"):
                    tf.write(json.dumps(update, default=str, ensure_ascii=False) + "\n")
                    tf.flush()
            except Exception as e:  # noqa: BLE001 - keep the audit even when the run dies
                status = f"error: {type(e).__name__}: {e}"
                print(status, file=sys.stderr)
        tool_calls, usage = rec_cb.tool_calls, rec_cb.usage
    secs = round(time.time() - t0)

    write_manifest(ctx)
    report = run_audit(ws.root, steps, audit.get("steps_run", []), tool_calls)
    brief = ws.outputs / "agent" / "brief.md"
    if brief.exists() and brief.stat().st_mtime < t0:  # a brief left by an earlier run is not this run's brief
        report["number_trace"] = {"brief": False, "numbers": 0, "untraced": [], "note": "brief.md is from an earlier run"}
    if brief.exists() and brief.stat().st_mtime >= t0:   # kept per run, so the next run of this job reads its own last brief
        (run_dir / "brief.md").write_bytes(brief.read_bytes())
    report.update({"run_id": ctx.run_id, "job": a.job, "engine": a.engine, "model": model, "status": status,
                   "seconds": secs, "usage": usage, **extra, "memory": ctx.manifest.get("memory"),
                   "tickets_drafted": [{"ticket_id": t.get("ticket_id"),
                                                             "verdict": (t.get("validator") or {}).get("verdict")}
                                                            for t in audit.get("tickets", [])]})
    if a.engine == "subscription":  # every action in plain words, hash-chained, tied to the ledger
        al = write_actions(run_dir, {ws.root.resolve().as_posix(): "/workspace/", AGENT_DIR.resolve().as_posix(): "/agent/"},
                           title=f"{a.job} for {ws.root.name}, {ctx.run_id}")
        report["action_log"] = al
        ctx.log(ticket_id=ctx.run_id, event_type="note", actor="harness", skill=None,
                payload={"action_log": f"outputs/agent/runs/{ctx.run_id}/actions.jsonl", "actions": al["actions"],
                         "errors": al["errors"], "last_hash": al["last_hash"]})
    # The owner's full report embeds the brief, which the agent writes after the record-keeper step: rebuild it now.
    rep_script = AGENT_DIR / "skills" / "record-keeper" / "scripts" / "build_owner_report.py"
    if rep_script.exists() and brief.exists() and brief.stat().st_mtime >= t0:
        import subprocess  # noqa: PLC0415
        rc = subprocess.run([sys.executable, str(rep_script), str(ws.root)], capture_output=True, text=True, encoding="utf-8",
                            errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        report["owner_report"] = {"path": "outputs/report/index.html", "ok": rc.returncode == 0,
                                  "error": rc.stderr.strip().splitlines()[-1:] if rc.returncode else []}
    (run_dir / "audit.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (run_dir / "tool_calls.json").write_text(json.dumps(tool_calls, indent=1, default=str), encoding="utf-8")
    print(f"run {ctx.run_id} ({a.engine}, {model}, {secs}s): {summary_line(report)}")
    print(f"usage: {json.dumps(usage, default=str)}")
    if a.engine == "subscription":
        print(f"auth: {json.dumps(extra.get('auth'), default=str)[:300]}")
    print(f"audit: {run_dir / 'audit.json'}")
    return 0 if status == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
