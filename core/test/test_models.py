"""Settings > Models (core/models.py): per-job provider and model, keys only as set / not set, provider calls."""

import json

import pytest

from core import models


def brand(tmp_path, env=""):
    (tmp_path / ".env").write_text(env, encoding="utf-8")
    return tmp_path


def test_defaults_are_claude_on_the_plan(tmp_path):
    b = brand(tmp_path)
    for t in models.TASKS:
        c = models.choice(b, t)
        assert c["provider"] == "anthropic" and c["connection"] == "plan" and c["model"].startswith("claude-")


def test_meta_reads_stay_on_claude(tmp_path):
    b = brand(tmp_path, "OPENAI_API_KEY=sk-x\n")
    with pytest.raises(ValueError):
        models.set_task(b, "meta_reads", "openai", "gpt-x")
    models.set_task(b, "meta_reads", "anthropic", "claude-haiku-5-5", "api")
    assert models.choice(b, "meta_reads") == {"provider": "anthropic", "connection": "plan", "model": "claude-haiku-5-5"}
    from core.act import mcp_runner
    assert mcp_runner.model_for(b) == "claude-haiku-5-5"


def test_api_needs_its_key_and_info_never_shows_it(tmp_path):
    b = brand(tmp_path)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        models.set_task(b, "questions", "openai", "gpt-x")
    (b / ".env").write_text("OPENAI_API_KEY=sk-secret-123\nGEMINI_API_KEY=g-secret\n", encoding="utf-8")
    models.set_task(b, "questions", "openai", "gpt-x", by="owner@x")
    assert models.choice(b, "questions") == {"provider": "openai", "connection": "api", "model": "gpt-x"}
    i = models.info(b)
    assert i["providers"]["openai"]["key_set"] and i["providers"]["google"]["key_set"]
    assert "secret" not in json.dumps(i)


def test_custom_needs_base_url(tmp_path):
    b = brand(tmp_path, "CUSTOM_LLM_API_KEY=k\n")
    with pytest.raises(ValueError, match="CUSTOM_LLM_BASE_URL"):
        models.set_task(b, "run_reviews", "custom", "meta-llama/llama-4")
    (b / ".env").write_text("CUSTOM_LLM_API_KEY=k\nCUSTOM_LLM_BASE_URL=https://openrouter.ai/api/v1/\n", encoding="utf-8")
    models.set_task(b, "run_reviews", "custom", "meta-llama/llama-4")
    seen = {}

    def post(url, h, body, timeout):
        seen.update(url=url, h=h, body=body)
        return {"choices": [{"message": {"content": "looks fine"}}], "usage": {"prompt_tokens": 9, "completion_tokens": 2}}
    r = models.complete(b, "run_reviews", "sys", "hi", post=post)
    assert r["ok"] and r["text"] == "looks fine" and r["tokens_in"] == 9
    assert seen["url"] == "https://openrouter.ai/api/v1/chat/completions" and seen["h"]["Authorization"] == "Bearer k"


def test_gemini_and_anthropic_api_shapes(tmp_path):
    b = brand(tmp_path, "GOOGLE_API_KEY=g\nANTHROPIC_API_KEY=a\n")
    models.set_task(b, "questions", "google", "gemini-x-pro")
    calls = []

    def post(url, h, body, timeout):
        calls.append((url, h, body))
        if "generativelanguage" in url:
            return {"candidates": [{"content": {"parts": [{"text": "hello"}]}}], "usageMetadata": {"promptTokenCount": 5}}
        return {"content": [{"type": "text", "text": "hi"}], "usage": {"input_tokens": 3, "output_tokens": 1}}
    assert models.complete(b, "questions", "s", "p", post=post)["text"] == "hello"
    assert calls[-1][0].endswith("/models/gemini-x-pro:generateContent") and calls[-1][1] == {"x-goog-api-key": "g"}
    models.set_task(b, "questions", "anthropic", "claude-opus-5-5", "api")
    r = models.complete(b, "questions", "s", "p", post=post)
    assert r["text"] == "hi" and calls[-1][0] == "https://api.anthropic.com/v1/messages" and calls[-1][1]["x-api-key"] == "a"


def test_load_models_keeps_chat_models(tmp_path):
    b = brand(tmp_path, "DEEPSEEK_API_KEY=d\n")
    got = models.load_models(b, "deepseek", fetch=lambda url, h: {"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}, {"id": "text-embedding-x"}]})
    assert [m["id"] for m in got["models"]] == ["deepseek-chat", "deepseek-reasoner"]
    assert [m["id"] for m in models.info(b)["providers"]["deepseek"]["models"]] == ["deepseek-chat", "deepseek-reasoner"]
    with pytest.raises(ValueError, match="did not answer"):
        models.load_models(b, "deepseek", fetch=lambda url, h: (_ for _ in ()).throw(RuntimeError("401: bad key")))


def test_plan_call_strips_api_keys(tmp_path, monkeypatch):
    b = brand(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-pass")
    seen = {}

    class P:
        stdout = json.dumps({"result": "ok then", "total_cost_usd": 0.01, "usage": {"input_tokens": 4}})
        stderr = ""

    def run(argv, **kw):
        seen.update(argv=argv, env=kw["env"])
        return P()
    r = models.complete(b, "run_reviews", "sys", "body", claude_runner=run)
    assert r["ok"] and r["text"] == "ok then" and "ANTHROPIC_API_KEY" not in seen["env"]
    assert seen["argv"][seen["argv"].index("--model") + 1] == "claude-sonnet-5-5"


def test_deep_jobs_pick_the_engine(tmp_path):
    from types import SimpleNamespace

    from core.runtime import run
    b = brand(tmp_path, "OPENAI_API_KEY=k\n")
    a = SimpleNamespace(engine=None, model=None)
    assert run._picked(b, a) == {"model": "claude-opus-5-5"} and a.engine == "subscription"
    models.set_task(b, "deep_jobs", "openai", "gpt-x")
    a = SimpleNamespace(engine=None, model=None)
    assert run._picked(b, a) == {"model": "openai:gpt-x", "provider": "openai"} and a.engine == "deepagents"


def test_plan_call_is_lean_and_counts_cache_tokens(tmp_path):
    b = brand(tmp_path)
    seen = {}

    class P:
        stdout = json.dumps({"result": "fine", "total_cost_usd": 0.001,
                             "usage": {"input_tokens": 2, "cache_creation_input_tokens": 600,
                                       "cache_read_input_tokens": 1800, "output_tokens": 5}})
        stderr = ""

    def run(argv, **kw):
        seen.update(argv=argv, cwd=kw["cwd"])
        return P()
    r = models.complete(b, "run_reviews", "sys", "body", claude_runner=run)
    a = seen["argv"]
    assert a[a.index("--setting-sources") + 1] == "" and "--disable-slash-commands" in a and "--strict-mcp-config" in a
    assert a[a.index("--tools") + 1] == "" and a[a.index("--system-prompt") + 1] == "sys"
    assert seen["cwd"] != str(b)                     # an empty folder, so no project files or memory are read
    assert r["tokens_in"] == 2402 and r["tokens_out"] == 5
    assert r["tokens_cache_read"] == 1800 and r["tokens_cache_write"] == 600


def test_plan_call_passes_json_schema_and_reads_structured_output(tmp_path):
    b = brand(tmp_path)
    seen = {}
    schema = {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}}

    class P:
        stdout = json.dumps({"result": "{\"name\":\"Ada\"}", "structured_output": {"name": "Ada"}, "usage": {}})
        stderr = ""

    def run(argv, **kw):
        seen.update(argv=argv)
        return P()
    r = models.complete(b, "copywriting", "sys", "body", claude_runner=run, json_schema=schema)
    a = seen["argv"]
    assert json.loads(a[a.index("--json-schema") + 1]) == schema and a[a.index("--output-format") + 1] == "json"
    assert r["ok"] and json.loads(r["text"]) == {"name": "Ada"}
    models.complete(b, "copywriting", "sys", "body", claude_runner=run)
    assert "--json-schema" not in seen["argv"]                # no schema asked: the flag is left out
