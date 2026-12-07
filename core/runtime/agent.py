"""Build the Deep Agents runtime around one RunContext.

The agent gets: our six tools (five at level 1), the pack's skills with progressive disclosure, rules.md
as always-loaded memory, read-only access to the pack and the brand folder (writes only under
outputs/agent/), two subagents (creative-intel, reviewer) and no shell, no general-purpose subagent.
"""

from __future__ import annotations

from typing import Literal

from deepagents import (FilesystemPermission, GeneralPurposeSubagentProfile, HarnessProfile, create_deep_agent,
                        register_harness_profile)
from deepagents.backends import CompositeBackend, FilesystemBackend, StateBackend
from langchain.agents.middleware import ModelCallLimitMiddleware
from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from core.engine.paths import AGENT_DIR
from core.orchestrator.run import RunContext
from core.runtime.tools import autonomy_level, make_tools

RUNTIME_DIR = AGENT_DIR / "runtime"
LOCKED_PROFILE = HarnessProfile(
    excluded_tools=frozenset({"execute"}),  # no shell, ever
    general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),  # only our two subagents
)
AUTONOMY_WORDS = {
    1: "shadow, read-only. You propose; nothing in the Meta account changes.",
    2: "the owner approves each ticket; you never execute one yourself.",
}


class Pattern(BaseModel):
    pattern: str = Field(description="hook, format, length, offer or angle, in a few words")
    works_for: str = Field(description="age, gender, placement or 'all'")
    evidence: str = Field(description="index values copied from the pack, with the file they came from")
    confidence: Literal["low", "medium", "high"]


class Brief(BaseModel):
    title: str
    segment: str
    pattern_used: str
    concept: str


class CreativeDNA(BaseModel):
    winning_patterns: list[Pattern]
    losing_patterns: list[Pattern]
    briefs: list[Brief]
    caveats: list[str]


class Issue(BaseModel):
    severity: Literal["high", "medium", "low"]
    where: str
    problem: str
    fix: str


class ReviewVerdict(BaseModel):
    verdict: Literal["pass", "revise"]
    issues: list[Issue]
    untraced_numbers: list[str]


def _provider_key(model: str | BaseChatModel) -> str | None:
    if isinstance(model, str):
        return model.split(":", 1)[0] if ":" in model else None
    try:  # pre-built model instance (tests, custom clients)
        from deepagents._models import get_model_provider
        return get_model_provider(model)
    except Exception:
        return None


def resolve_model(model: str | BaseChatModel, max_tokens: int = 16000) -> BaseChatModel:
    if not isinstance(model, str):
        return model
    # No temperature or top_p: newer Claude models reject non-default values.
    return init_chat_model(model, max_tokens=max_tokens)


def system_prompt(ctx: RunContext) -> str:
    level = autonomy_level(ctx)
    steps = ", ".join(s["skill"] for s in ctx.job["steps"])
    text = (RUNTIME_DIR / "prompt.md").read_text(encoding="utf-8")
    return (text.replace("{autonomy_level}", str(level))
                .replace("{autonomy_words}", AUTONOMY_WORDS.get(level, AUTONOMY_WORDS[2]))
                .replace("{steps}", steps)) + losses_note(ctx) + memory_note(ctx)


def memory_note(ctx) -> str:
    """What this job remembers (core/orchestrator/job_memory.py): working memory, the owner's decisions of the last
    7 days and the top of this job's last brief. Built once per run; what went in is kept in the run manifest. A
    memory that cannot be read never stops the job."""
    if ctx.remembered is None:
        try:
            from core.orchestrator.job_memory import job_memory
            ctx.remembered, stats = job_memory(ctx.ws.root, ctx.job_name, ctx.job.get("purpose", ""), ctx.run_id)
        except Exception as e:
            ctx.remembered, stats = "", {"errors": [f"{type(e).__name__}: {str(e)[:160]}"], "chars": {"total": 0}}
        ctx.manifest["memory"] = stats
    return "\n\n" + ctx.remembered if ctx.remembered else ""


def losses_note(ctx) -> str:
    """The brand's losses after the sale, on and off (core/engine/post_purchase.py), so the agent never counts or
    mentions one the owner switched off (no RTO talk for a US prepaid store, no chargebacks for a COD one)."""
    try:
        from core.engine import post_purchase as pp
        return "\n\n## Losses after the sale (this brand)\n\n" + pp.words(pp.for_brand(ctx.ws.root)) + "\n"
    except Exception:
        return ""


def build_agent(ctx: RunContext, model: str | BaseChatModel, *, checkpointer=None, audit: dict | None = None,
                model_call_limit: int | None = None):
    key = _provider_key(model)
    if key:
        register_harness_profile(key, LOCKED_PROFILE)
    llm = resolve_model(model)
    tools = make_tools(ctx, audit)
    read_tools = [tools[n] for n in ("query_warehouse", "run_python", "get_cards", "read_cards", "similar_ads")]
    read_only = [FilesystemPermission(operations=["write"], paths=["/**"], mode="deny")]

    subagents = [
        {"name": "creative-intel",
         "description": "Reads the creative-intel context pack and returns Creative DNA (winning and losing patterns, "
                        "next 3 briefs, caveats). Call it after run_job_step('creative-intel').",
         "system_prompt": (RUNTIME_DIR / "creative_intel.md").read_text(encoding="utf-8"),
         "tools": read_tools, "permissions": read_only, "response_format": CreativeDNA},
        {"name": "reviewer",
         "description": "Read-only senior reviewer. Checks /workspace/outputs/agent/brief.md against the context packs, "
                        "tickets and rules.md; returns a verdict, issues with fixes, and untraced numbers.",
         "system_prompt": (RUNTIME_DIR / "reviewer.md").read_text(encoding="utf-8"),
         "tools": read_tools, "permissions": read_only, "response_format": ReviewVerdict},
    ]
    backend = CompositeBackend(default=StateBackend(), routes={
        "/workspace/": FilesystemBackend(root_dir=ctx.ws.root, virtual_mode=True),
        "/agent/": FilesystemBackend(root_dir=AGENT_DIR, virtual_mode=True),
    })
    permissions = [
        FilesystemPermission(operations=["write"], paths=["/workspace/outputs/agent/**"], mode="allow"),
        FilesystemPermission(operations=["write"], paths=["/**"], mode="deny"),
    ]
    # No fixed caps: the agent runs until the job is done and drafts as many tickets as the data supports.
    # A cap is added only when the caller asks for one (--max-model-calls).
    middleware = [ModelCallLimitMiddleware(run_limit=model_call_limit, exit_behavior="end")] if model_call_limit else []
    interrupt_on = {"meta_write": {"allowed_decisions": ["approve", "reject"]}} if "meta_write" in tools else None
    return create_deep_agent(
        model=llm,
        tools=list(tools.values()),
        system_prompt=system_prompt(ctx),
        subagents=subagents,
        skills=["/agent/skills/"],
        memory=["/agent/rules.md"],
        permissions=permissions,
        backend=backend,
        middleware=middleware,
        interrupt_on=interrupt_on,
        checkpointer=checkpointer,
        name="d2c-meta-media-buyer",
    )
