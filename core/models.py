"""Which model does each job, and through which connection (28 Nov: the owner picks, per job).

Providers: Claude (on the owner's Claude plan, or a Claude API key), OpenAI, Google Gemini, DeepSeek, and any other
OpenAI-compatible service (OpenRouter, Groq, Mistral, xAI, a local Ollama...) by base URL. Keys live only in the
brand's .env; this module reports whether each key is set, never its value.

Jobs:
    meta_reads   reads from Meta (Refresh data, Today so far, a pause's read-back). Meta is connected through the
                 owner's Claude account, so this job is always Claude on the plan; only the Claude model is a choice.
    questions    answers the owner's questions. Claude opens the brand's files itself; any other model answers from
                 the agent's memory and summaries, which is put in front of it.
    deep_jobs    the long reviews (history and weekly review). Claude on the plan runs them through Claude Code; any
                 other model (or Claude by API key) runs them through the Deep Agents runtime with the same tools.
    run_reviews  "a model's view" of one run on the Traces screen: plain text in, plain text out, any model.

The choice is kept in the brand's models.yaml. Without it the older knobs still apply (act.claude_model for Meta
reads, alwayson.model for questions).

Model lists: Claude's are fixed below. For the others the list comes from the provider itself (its /models call,
which costs nothing), saved in outputs/models/<provider>.json, so it is never a stale list typed into this file.
Any model name can also be typed in.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import yaml

CLAUDE_MODELS = [
    {"id": "claude-opus-5-5", "label": "Claude Opus 5.5", "note": "most capable; slowest and uses the most of your plan"},
    {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5", "note": "strong and quicker; a good default"},
    {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5", "note": "fastest and lightest; fine for fixed, simple jobs"},
    {"id": "claude-fable-5-2", "label": "Claude Fable 5.2", "note": ""},
]

PROVIDERS = {
    "anthropic": {"label": "Claude (Anthropic)", "keys": ["ANTHROPIC_API_KEY"], "plan": True,
                  "base": "https://api.anthropic.com/v1", "lc": "anthropic"},
    "openai": {"label": "OpenAI (GPT)", "keys": ["OPENAI_API_KEY"], "base": "https://api.openai.com/v1", "lc": "openai"},
    "google": {"label": "Google Gemini", "keys": ["GOOGLE_API_KEY", "GEMINI_API_KEY"],
               "base": "https://generativelanguage.googleapis.com/v1beta", "lc": "google_genai"},
    "deepseek": {"label": "DeepSeek", "keys": ["DEEPSEEK_API_KEY"], "base": "https://api.deepseek.com", "lc": "deepseek"},
    "custom": {"label": "Other (OpenAI-compatible)", "keys": ["CUSTOM_LLM_API_KEY"], "base_key": "CUSTOM_LLM_BASE_URL",
               "lc": "openai", "hint": "OpenRouter, Groq, Mistral, xAI, Together or a local Ollama: set CUSTOM_LLM_BASE_URL "
                                       "(for example https://openrouter.ai/api/v1) and CUSTOM_LLM_API_KEY in .env"},
}

TASKS = {
    "meta_reads": {"label": "Reading from Meta", "default": "claude-sonnet-5-5", "claude_only": True,
                   "what": "Refresh data, Today so far and the read-back after a pause. One fixed job per run, so a lighter "
                           "model is enough.",
                   "why_locked": "Meta is connected through your Claude account, so these reads always run on Claude with "
                                 "your plan. You can still pick which Claude model."},
    "questions": {"label": "Answering your questions", "default": "claude-opus-5-5",
                  "what": "What you ask on the Agent screen, by email or in Slack.",
                  "other": "Claude opens your data files itself. Other models answer from the agent's memory and "
                           "summaries, which are put in front of them."},
    "deep_jobs": {"label": "Long reviews", "default": "claude-opus-5-5",
                  "what": "The history review and the weekly review: many steps, many tools.",
                  "other": "Runs through the Deep Agents runtime with the same tools and checks. Billed by the provider."},
    "run_reviews": {"label": "Checking a run", "default": "claude-sonnet-5-5",
                    "what": "\"A model's view\" of one run on the Traces screen: what looks wrong or risky."},
    "owner_comms": {"label": "Talking to you (the morning brief and your replies)", "default": "claude-sonnet-5-5",
                    "what": "The communications agent: writes the one morning email (every open decision from every "
                            "agent, in priority order, with pros, risks and money at stake), checks it against the "
                            "numbers before it goes, and reads your replies (YES 1 3, NO 2 because...)."},
    "creative_briefs": {
        "label": "Creative & strategy briefs",
        "default": "claude-opus-5-5",
        "what": "Detailed on-demand creative, media-buyer, and designer briefs generated from Creative Studio ideas.",
        "other": "Runs through the selected model with your brand's 13 Playbooks, Gemini visual analysis, and warehouse data.",
    },
    "creative_analysis": {
        "label": "Creative studio analysis & ideas",
        "default": "claude-sonnet-5-5",
        "what": "Historical creative intelligence synthesis and 15–20 campaign/creative strategy recommendations.",
        "other": "When Google Gemini is configured (e.g. gemini-4-hydrogen or gemini-4-neon), runs fast batched JSON analysis directly.",
    },
    "copywriting": {
        "label": "Writing emails, pages and ads",
        "default": "claude-opus-5-5",
        "what": "Writes every email, flow, SMS, WhatsApp and push message, landing page, SEO article and ad copy, and "
                "picks the layout. The Brand Brain does not script it: it is the source of facts the draft is checked "
                "against.",
    },
    "design": {
        "label": "Designing pages, emails and ad images",
        "default": "claude-opus-5-5",
        "what": "Designs whole landing pages and emails (sections, layout, type, colour use and images) and art-directs "
                "static ad images, with the brand's "
                "design guide and its live site as context. The Brand Brain checks the facts and the brand's own design "
                "rules afterwards; it does not set the layout.",
    },
    "brand_check": {
        "label": "Checking drafts against the Brand Brain",
        "default": "claude-sonnet-5-5",
        "what": "Reads each draft next to the Brand Brain facts and flags any claim the facts do not back up, or a line "
                "that does not sound like the brand. Flagged lines are rewritten once, then left out if still wrong.",
    },
    "copilot": {
        "label": "Atlas AI (chat & actions)",
        "default": "claude-opus-5-5",
        "what": "Interactive chat across all your data, playbooks, live campaigns, and scheduled Meta actions.",
        "other": "Uses the selected model with live account data, 13 Playbooks, and campaign tables in context. Meta execution always runs through Claude Meta MCP.",
    },
    "sales_calls": {
        "label": "Reading sales calls",
        "default": "claude-sonnet-5-5",
        "claude_only": True,
        "what": "Reads a call transcript in the agency CRM: summary, pains, budget, objections, next step, fit score and tags.",
        "why_locked": "Sales calls hold a prospect's words, so they stay on Claude with your plan. You can still pick "
                      "which Claude model.",
    },
}

MODEL_ID = re.compile(r"[A-Za-z0-9._:/@\[\]-]{2,120}")
CONNECTIONS = ("plan", "api")


# ------------------------------------------------------------------ reading the brand's choice
def _path(root: Path) -> Path:
    return Path(root) / "models.yaml"


def _env(root: Path) -> dict:
    p = Path(root) / ".env"
    out = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def key_for(provider: str, env: dict) -> str | None:
    for k in PROVIDERS.get(provider, {}).get("keys", []):
        if env.get(k):
            return env[k]
    return None


def base_for(provider: str, env: dict) -> str | None:
    p = PROVIDERS.get(provider) or {}
    if p.get("base_key"):
        b = env.get(p["base_key"]) or ""
        return b.rstrip("/") if re.match(r"https?://", b) else None
    return p.get("base")


def _legacy(root: Path, task: str) -> str:
    if task not in ("meta_reads", "questions"):     # only these two had an older knob
        return TASKS[task]["default"]
    try:
        from core.engine.tuning import Tuning  # noqa: PLC0415
        t = Tuning(root)
        if task == "meta_reads":
            return str(t.get("act.claude_model", TASKS[task]["default"]) or TASKS[task]["default"])
        if task == "questions":
            return str(t.get("alwayson.model", TASKS[task]["default"]) or TASKS[task]["default"])
    except Exception:  # noqa: BLE001
        pass
    return TASKS[task]["default"]


def _load(root: Path) -> dict:
    from core.engine.tuning import _yaml  # noqa: PLC0415  (parsed once while the file is unchanged)
    try:
        d = _yaml(_path(root)) or {}
    except (OSError, yaml.YAMLError):
        d = {}
    return d if isinstance(d, dict) else {}


def choice(root, task: str) -> dict:
    """{provider, connection, model} for one job; always a usable answer (falls back to Claude on the plan)."""
    if task not in TASKS:
        raise ValueError(f"unknown job {task!r}")
    c = (_load(Path(root)).get("tasks") or {}).get(task) or {}
    out = {"provider": c.get("provider") or "anthropic", "connection": c.get("connection") or "plan",
           "model": str(c.get("model") or "") or _legacy(Path(root), task)}
    if out["provider"] not in PROVIDERS:
        out["provider"] = "anthropic"
    if out["provider"] != "anthropic" or out["connection"] not in CONNECTIONS:
        out["connection"] = "api"
    if out["provider"] == "anthropic" and c.get("connection") in CONNECTIONS:
        out["connection"] = c["connection"]
    if TASKS[task].get("claude_only"):
        out["provider"], out["connection"] = "anthropic", "plan"
        if not out["model"].startswith("claude-"):
            out["model"] = TASKS[task]["default"]
    if not MODEL_ID.fullmatch(out["model"]):
        out["model"] = TASKS[task]["default"] if out["provider"] == "anthropic" else ""
    return out


def creative_analysis_choice(root) -> dict:
    """Model choice for Creative Studio analysis & ideation.

    Uses the explicit models.yaml setting when saved; otherwise defaults to Gemini 4 Hydrogen/Neon when a Google
    Gemini API key is configured in .env, falling back to choice(root, 'creative_analysis').
    """
    root = Path(root)
    if (_load(root).get("tasks") or {}).get("creative_analysis"):
        return choice(root, "creative_analysis")
    if key_for("google", _env(root)):
        return {
            "provider": "google",
            "connection": "api",
            "model": "gemini-4-hydrogen",
            "fallback_models": ["gemini-4-neon", "gemini-flash-latest", "gemini-3-flash-preview"],
            "implicit": True,
        }
    return choice(root, "creative_analysis")


def on_plan(c: dict) -> bool:
    return c["provider"] == "anthropic" and c["connection"] == "plan"


def langchain_id(c: dict) -> str:
    """provider:model for init_chat_model (the Deep Agents runtime)."""
    return f"{PROVIDERS[c['provider']]['lc']}:{c['model']}"


# ------------------------------------------------------------------ the Settings card
def info(root) -> dict:
    root = Path(root)
    env = _env(root)
    cached = {p: _cached(root, p) for p in PROVIDERS if p != "anthropic"}
    provs = {}
    for k, p in PROVIDERS.items():
        provs[k] = {"label": p["label"], "keys": p["keys"], "key_set": bool(key_for(k, env)), "plan": bool(p.get("plan")),
                    "base_key": p.get("base_key"), "base_set": bool(base_for(k, env)) if p.get("base_key") else None,
                    "hint": p.get("hint", ""),
                    "models": CLAUDE_MODELS if k == "anthropic" else (cached[k] or {}).get("models", []),
                    "models_at": None if k == "anthropic" else (cached[k] or {}).get("at")}
    tasks = {t: {**{k: v for k, v in d.items() if k != "default"}, "current": choice(root, t), "default": d["default"]}
             for t, d in TASKS.items()}
    return {"providers": provs, "tasks": tasks, "file": "models.yaml", "saved": _path(root).exists()}


def set_task(root, task: str, provider: str, model: str, connection: str = "api", by: str = "owner") -> dict:
    root = Path(root)
    if task not in TASKS:
        raise ValueError(f"unknown job {task!r}")
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider {provider!r}")
    model = str(model or "").strip()
    if not MODEL_ID.fullmatch(model):
        raise ValueError("enter a model name (letters, numbers and . _ - : / only)")
    if TASKS[task].get("claude_only") and (provider != "anthropic" or not model.startswith("claude-")):
        raise ValueError(TASKS[task]["why_locked"])
    conn = connection if provider == "anthropic" and connection in CONNECTIONS else "api"
    if TASKS[task].get("claude_only"):
        conn = "plan"
    if conn == "api" and not key_for(provider, _env(root)):
        raise ValueError(f"add {PROVIDERS[provider]['keys'][0]} to the brand's .env first")
    if provider == "custom" and not base_for(provider, _env(root)):
        raise ValueError("add CUSTOM_LLM_BASE_URL to the brand's .env first")
    d = _load(root)
    d.setdefault("tasks", {})[task] = {"provider": provider, "connection": conn, "model": model,
                                       "set_by": by, "set_at": datetime.now().isoformat(timespec="seconds")}
    _path(root).write_text("# Which model does each job (Settings > Models). Keys stay in .env.\n"
                           + yaml.safe_dump(d, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return {"ok": True, "task": task, "current": choice(root, task)}


# ------------------------------------------------------------------ provider calls (stdlib only)
def _req(url: str, headers: dict, body: dict | None = None, timeout: int = 60) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, headers={**headers, **({"Content-Type": "application/json"} if data else {})},
                               method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as f:  # noqa: S310  (fixed provider hosts, or the owner's base URL)
            return json.loads(f.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8", "replace"))
            msg = (msg.get("error") or {}).get("message") if isinstance(msg.get("error"), dict) else msg.get("error") or msg
        except Exception:  # noqa: BLE001
            msg = e.reason
        raise RuntimeError(f"{e.code}: {str(msg)[:200]}") from None


def _headers(provider: str, key: str) -> dict:
    if provider == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if provider == "google":
        return {"x-goog-api-key": key}
    return {"Authorization": f"Bearer {key}"}


def _cached(root: Path, provider: str) -> dict | None:
    p = Path(root) / "outputs" / "models" / f"{provider}.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        return None


SKIP = re.compile(r"embed|whisper|tts|dall-e|image|audio|realtime|transcri|moderation|davinci|babbage|aqa|imagen|veo|search", re.I)


def load_models(root, provider: str, fetch=None) -> dict:
    """Ask the provider which models this key can use (a free call), keep the chat models, save the list."""
    root = Path(root)
    if provider not in PROVIDERS or provider == "anthropic":
        raise ValueError("Claude's models are fixed; pick one from the list")
    env = _env(root)
    key, base = key_for(provider, env), base_for(provider, env)
    if not key:
        raise ValueError(f"add {PROVIDERS[provider]['keys'][0]} to the brand's .env first")
    if not base:
        raise ValueError("add CUSTOM_LLM_BASE_URL to the brand's .env first")
    raw_get = fetch or _req

    def get(url, h):
        try:
            return raw_get(url, h)
        except (RuntimeError, urllib.error.URLError, OSError) as e:
            raise ValueError(f"{PROVIDERS[provider]['label']} did not answer: {str(e)[:200]}") from None
    if provider == "google":
        raw, out, tok = [], [], ""
        for _ in range(10):
            j = get(f"{base}/models?pageSize=1000" + (f"&pageToken={tok}" if tok else ""), _headers(provider, key))
            raw += j.get("models") or []
            tok = j.get("nextPageToken") or ""
            if not tok:
                break
        for m in raw:
            if "generateContent" in (m.get("supportedGenerationMethods") or []):
                mid = str(m.get("name", "")).removeprefix("models/")
                if mid and not SKIP.search(mid):
                    out.append({"id": mid, "label": m.get("displayName") or mid, "note": ""})
    else:
        j = get(f"{base}/models", _headers(provider, key))
        out = [{"id": m["id"], "label": m.get("name") or m["id"], "note": ""}
               for m in (j.get("data") or []) if m.get("id") and not SKIP.search(m["id"])]
    out.sort(key=lambda m: m["id"])
    rec = {"provider": provider, "at": datetime.now().isoformat(timespec="minutes"), "models": out}
    p = root / "outputs" / "models" / f"{provider}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec


def complete(root, task: str, system: str, prompt: str, *, max_tokens: int = 4000, timeout: int = 300,
             post=None, claude_runner=None, json_schema: dict | None = None) -> dict:
    """One plain-text call with the model chosen for this job. Returns {ok, text, model, provider, connection,
    tokens_in, tokens_out, tokens_cache_read, tokens_cache_write, usd, error}. tokens_in includes cache reads and writes.
    Claude on the plan goes through claude -p (no tools, API keys removed). json_schema: Claude on the plan gets it as
    --json-schema and text is then the structured JSON it returned; other providers ignore it (the caller's prompt
    asks for JSON, and the caller checks the shape)."""
    root = Path(root)
    c = choice(root, task)
    out = {"ok": False, "text": "", "model": c["model"], "provider": c["provider"], "connection": c["connection"],
           "tokens_in": None, "tokens_out": None, "tokens_cache_read": None, "tokens_cache_write": None, "usd": None,
           "error": None, "seconds": None}
    t0 = time.time()
    try:
        if on_plan(c):
            out.update(_claude_plan(root, c["model"], system, prompt, timeout, claude_runner, json_schema))
        else:
            env = _env(root)
            key, base = key_for(c["provider"], env), base_for(c["provider"], env)
            if not key or not base:
                raise RuntimeError(f"{PROVIDERS[c['provider']]['label']} is not set up: add its key to .env")
            send = post or _req
            h = _headers(c["provider"], key)
            if c["provider"] == "anthropic":
                j = send(f"{base}/messages", h, {"model": c["model"], "max_tokens": max_tokens, "system": system,
                                                  "messages": [{"role": "user", "content": prompt}]}, timeout)
                out["text"] = "".join(b.get("text", "") for b in j.get("content") or [] if b.get("type") == "text")
                out.update(_usage(j.get("usage")))
            elif c["provider"] == "google":
                j = send(f"{base}/models/{c['model']}:generateContent", h,
                         {"systemInstruction": {"parts": [{"text": system}]},
                          "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                          "generationConfig": {"maxOutputTokens": max(max_tokens, 4096)}}, timeout)
                cand = (j.get("candidates") or [{}])[0]
                parts = (cand.get("content") or {}).get("parts") or []
                non_thought = [p.get("text", "") for p in parts if not p.get("thought")]
                out["text"] = "".join(non_thought or [p.get("text", "") for p in parts])
                u = j.get("usageMetadata") or {}
                out["tokens_in"], out["tokens_out"] = u.get("promptTokenCount"), u.get("candidatesTokenCount")
            else:   # OpenAI, DeepSeek and every OpenAI-compatible service
                j = send(f"{base}/chat/completions", h, {"model": c["model"], "messages": [
                    {"role": "system", "content": system}, {"role": "user", "content": prompt}]}, timeout)
                out["text"] = str((((j.get("choices") or [{}])[0]).get("message") or {}).get("content") or "")
                u = j.get("usage") or {}
                out["tokens_in"], out["tokens_out"] = u.get("prompt_tokens"), u.get("completion_tokens")
            out["ok"] = bool(out["text"].strip())
            if not out["ok"]:
                out["error"] = "the model returned no text"
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)[:300]
    out["seconds"] = round(time.time() - t0, 1)
    return out


_PLAN_STRIP_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")
# A one-shot call needs only its own system prompt and prompt. These flags stop Claude Code loading user and project
# settings (hooks, plugins, CLAUDE.md files, memory) and skills, and the call runs from an empty folder so no project
# files are found. Measured 2 Dec 2026 on a tiny call: 2,336 input tokens from the brand folder, 687 after.
_PLAN_LEAN = ("--setting-sources", "", "--disable-slash-commands")


def _neutral_cwd(root: Path) -> str:
    """An empty folder outside any project for one-shot calls (the brand folder if it cannot be made)."""
    import tempfile  # noqa: PLC0415
    d = Path(tempfile.gettempdir()) / "ai-blocks-oneshot"
    try:
        d.mkdir(exist_ok=True)
        return str(d)
    except OSError:
        return str(root)


def _usage(u) -> dict:
    """Token counts from a Claude usage block. tokens_in counts cache reads and writes too (as trace.usage_tokens does),
    so the console shows what the call really used; the cache parts are kept on their own as well."""
    if not isinstance(u, dict):
        return {}
    n = lambda k: u.get(k) if isinstance(u.get(k), (int, float)) else None  # noqa: E731
    parts = [n("input_tokens"), n("cache_creation_input_tokens"), n("cache_read_input_tokens")]
    return {"tokens_in": int(sum(x for x in parts if x is not None)) if any(x is not None for x in parts) else None,
            "tokens_out": n("output_tokens"), "tokens_cache_write": parts[1], "tokens_cache_read": parts[2]}


def _claude_plan(root: Path, model: str, system: str, prompt: str, timeout: int, runner=None,
                 json_schema: dict | None = None) -> dict:
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    import sys  # noqa: PLC0415
    from core.act import mcp_runner  # noqa: PLC0415
    claude = mcp_runner.find_claude()
    if not claude and not runner:
        raise RuntimeError("the Claude CLI was not found on this computer")
    env = {k: v for k, v in os.environ.items() if k not in _PLAN_STRIP_ENV}
    # On Windows, long prompts (>8 KB) can exceed CreateProcess's 32 KB argv limit; pipe via stdin when running live.
    # A long system prompt goes in a file for the same reason.
    use_stdin = runner is None and len(prompt) > 8000
    cwd = _neutral_cwd(root)
    sys_file = None
    if runner is None and len(system) > 8000:
        import tempfile  # noqa: PLC0415
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", dir=cwd, delete=False) as f:
            f.write(system)
            sys_file = f.name
    argv = [claude or "claude", "-p", *([] if use_stdin else [prompt]),
            *(["--system-prompt-file", sys_file] if sys_file else ["--system-prompt", system]), "--tools", "",
            "--strict-mcp-config", *_PLAN_LEAN, "--permission-mode", "dontAsk", "--output-format", "json",
            "--no-session-persistence", "--model", model,
            *(["--json-schema", json.dumps(json_schema, separators=(",", ":"))] if json_schema else [])]
    kw: dict = {"cwd": cwd, "capture_output": True, "text": True, "timeout": timeout,
                "encoding": "utf-8", "errors": "replace", "env": env}
    if use_stdin:
        kw["input"] = prompt
    else:
        kw["stdin"] = subprocess.DEVNULL
    if runner is None and sys.platform == "win32":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        p = (runner or subprocess.run)(argv, **kw)
    finally:
        if sys_file:
            Path(sys_file).unlink(missing_ok=True)
    j = json.loads(p.stdout or "{}")
    text = str(j.get("result") or "")
    if isinstance(j.get("structured_output"), (dict, list)):   # --json-schema: the CLI's checked object
        text = json.dumps(j["structured_output"], ensure_ascii=False)
    ok = not j.get("is_error") and bool(text.strip())
    return {"ok": ok, "text": text if ok else "", "usd": j.get("total_cost_usd"),
            "tokens_in": None, "tokens_out": None, **_usage(j.get("usage")),
            "error": None if ok else str(j.get("result") or p.stderr or "no answer")[:300]}
