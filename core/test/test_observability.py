"""Observability (docs/SPEC.md): one meter, the budget gate, the dashboard, run checks, the release gate, the agent
reading its own traces, and the optional review. Temporary brands; every Claude subprocess is faked."""

from __future__ import annotations

import json
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

from core import observe, trace
from core.console import access, traces_screen
from core.eval import release_gate, run_checks

BRAIN = {"guardrails": {"max_daily_spend": 50000}, "identity": {"store_domain": "example.com"}}


def brand(tmp_path: Path, name: str = "brand-o", tuning: dict | None = None) -> Path:
    root = tmp_path / name
    root.mkdir()
    (root / "brand_brain.json").write_text(json.dumps(BRAIN), encoding="utf-8")
    (root / "outputs").mkdir()
    if tuning:
        (root / "tuning.yaml").write_text(yaml.safe_dump(tuning), encoding="utf-8")
    return root


def fake_claude(env: dict, calls: list | None = None):
    def run(argv, **kw):
        if calls is not None:
            calls.append({"argv": argv, "env": kw.get("env")})
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(env), stderr="")
    return run


READ = ("ads_get_ad_entities", {"ad_account_id": "123", "level": "campaign", "object_ids": ["9"]})
OK_ENV = {"result": json.dumps({"ok": True, "tool": "ads_get_ad_entities", "response": {"data": []}}),
          "total_cost_usd": 0.012, "usage": {"input_tokens": 100, "cache_read_input_tokens": 400, "output_tokens": 50}}


# ------------------------------------------------------------------ the meter
def test_a_model_call_is_metered_with_real_cost_tokens_and_the_tool_it_ran(tmp_path):
    from core.act import mcp_runner
    root = brand(tmp_path)
    r = mcp_runner.run_call(*READ, cwd=root, claude_bin=__file__, run=fake_claude(OK_ENV))
    assert r["ok"]
    run = trace.list_runs(root)["items"][0]
    assert run["kind"] == "claude_call" and run["cost_usd"] == pytest.approx(0.012)
    e = trace.get_run(root, run["id"])["steps"][0]
    assert e["meter"] == "model" and e["usd"] == pytest.approx(0.012) and e["tokens_in"] == 500 and e["tokens_out"] == 50
    assert e["duration_ms"] >= 0 and e["start"] and e["end"] and e["ok"] is True and e["model"]
    assert e["sub"] == [{"name": "meta_mcp: ads_get_ad_entities", "ok": True}]


def test_no_cost_figure_means_null_not_zero(tmp_path):
    from core.act import mcp_runner
    root = brand(tmp_path)
    env = {k: v for k, v in OK_ENV.items() if k != "total_cost_usd"}
    mcp_runner.run_call(*READ, cwd=root, claude_bin=__file__, run=fake_claude(env))
    e = trace.get_run(root, trace.list_runs(root)["items"][0]["id"])["steps"][0]
    assert e["usd"] is None and e["cost_usd"] is None


def test_the_pull_meters_each_meta_tool_the_stream_shows(tmp_path):
    from core.act import mcp_runner
    root = brand(tmp_path)
    items = [{"item": "campaign_daily", "tool": "ads_get_ad_entities", "args": {"ad_account_id": "1", "level": "campaign"}}]
    lines = [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "u1", "name": mcp_runner.PREFIX + "ads_get_ad_entities",
                                                             "input": {"ad_account_id": "1", "level": "campaign"}}]}},
             {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "u1", "content": '{"data": []}'}]}},
             {"type": "result", "result": '{"ok": true, "calls": 1}', "total_cost_usd": 0.03, "usage": {"input_tokens": 9, "output_tokens": 3}}]
    fake = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, stdout="\n".join(json.dumps(x) for x in lines), stderr="")
    with trace.run(root, "button:refresh") as t:
        r = mcp_runner.run_pull(items, cwd=root, claude_bin=__file__, run=fake)
    assert r["ok"]
    rec = trace.get_run(root, t.id)
    e = rec["steps"][0]
    assert e["meter"] == "model" and e["sub"] == [{"name": "meta_mcp: ads_get_ad_entities", "ok": True}] and rec["cost_usd"] == pytest.approx(0.03)
    ov = observe.overview(root, 1)
    assert ov["tools"][0]["name"] == "meta_mcp: ads_get_ad_entities" and ov["models"][0]["usd"] == pytest.approx(0.03)


def test_memory_calls_tool_calls_errors_and_nesting(tmp_path):
    root = brand(tmp_path)

    @trace.meter("memory", "outer")
    def outer(root):
        return inner(root) + "x"

    @trace.meter("memory", "inner")
    def inner(root):
        return "abc"

    outer(root)                                         # outside a run: one line, the inner call counted once
    lines = (root / trace.DIR / trace.METER_LOG).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["name"] == "outer" and json.loads(lines[0])["result"] == {"chars": 4}
    with pytest.raises(RuntimeError):
        with trace.run(root, "tick:x") as t:
            with trace.meter("tool", "Metabase daily pull", root=root) as m:
                m.set(result={"rows": 3})
            with trace.meter("tool", "Sheets export read", root=root):
                raise RuntimeError("sheet is private")
    steps = trace.get_run(root, t.id)["steps"]
    assert [s["name"] for s in steps] == ["Metabase daily pull", "Sheets export read"]
    assert steps[0]["ok"] is True and steps[1]["ok"] is False and "sheet is private" in steps[1]["error"]
    with trace.meter("tool", "x", root=tmp_path / "nope") as m:     # not a brand: nothing kept, nothing raised
        m.set(ok=True)


def test_memory_functions_and_sync_fetches_are_metered(tmp_path, monkeypatch):
    from core.connect import sync as S
    from core.memory import agent_memory
    root = brand(tmp_path)
    with trace.run(root, "tick:note") as t:
        agent_memory.remember_fact(root, "Never judge the video campaign on ROAS alone", source="owner")
        agent_memory.working_memory(root, situation="roas")
        S.metered("Metabase daily pull", root, lambda: {"error": "401 from Metabase"})
    names = [(s["type"], s["name"], s["ok"]) for s in trace.get_run(root, t.id)["steps"]]
    assert ("memory", "remember_fact", True) in names and ("memory", "working_memory", True) in names
    assert ("tool", "Metabase daily pull", False) in names
    assert observe.overview(root, 1)["memory"]["calls"] == 2


# ------------------------------------------------------------------ the budget gate
def _spent(root: Path, usd: float):
    with trace.run(root, "claude_call") as t:
        t.cost(usd)


def test_over_the_daily_cap_no_claude_call_starts(tmp_path):
    from core.act import mcp_runner
    root = brand(tmp_path, tuning={"act": {"budget_usd_day": 0.05}})
    _spent(root, 0.06)
    calls = []
    r = mcp_runner.run_call(*READ, cwd=root, claude_bin=__file__, run=fake_claude(OK_ENV, calls))
    assert not calls and r["ok"] is False and r["waiting"] == "budget"
    assert r["error"].startswith("waiting: budget") and "act.budget_usd_day" in r["error"]
    waits = [x for x in trace.list_runs(root)["items"] if x["kind"] == "budget_wait"]
    assert waits and trace.get_run(root, waits[0]["id"])["steps"][0]["name"] == "waiting: budget"
    p = mcp_runner.run_pull([{"item": "a", "tool": "ads_get_ad_entities", "args": {}}], cwd=root, claude_bin=__file__,
                            run=fake_claude(OK_ENV, calls))
    assert not calls and p["waiting"] == "budget"


def test_the_per_run_cap_and_defaults(tmp_path):
    from core.act import mcp_runner
    root = brand(tmp_path)
    b = trace.budget(root)
    assert b["day_cap_usd"] == 5 and b["run_cap_usd"] == 1 and not b["over"]
    calls = []
    with trace.run(root, "button:x") as t:
        t.cost(1.2)
        r = mcp_runner.run_call(*READ, cwd=root, claude_bin=__file__, run=fake_claude(OK_ENV, calls))
    assert not calls and "act.budget_usd_run" in r["error"]
    assert any(s["name"] == "waiting: budget" for s in trace.get_run(root, t.id)["steps"])


def test_the_worker_question_waits_on_the_budget_and_the_owner_is_told(tmp_path, monkeypatch):
    from core.alwayson import store, worker
    root = brand(tmp_path, tuning={"act": {"budget_usd_day": 0.01}})
    _spent(root, 0.02)
    asked = []
    import core.runtime.ask as A
    monkeypatch.setattr(A, "ask", lambda *a, **k: asked.append(1) or {"answer": "x", "result": {}})
    con = store.connect(root)
    store.add_event(con, "test", "1", "question", {"text": "what did yesterday cost?"})
    out = worker.run_one(con, root, {"send": False, "batch_wait_s": 0, "max_ai": 5, "model": "m"}, wait=False)
    assert out["status"] == "deferred" and "waiting: budget" in out["why"] and not asked
    msgs = [r[0] for r in con.execute("SELECT text FROM outbox").fetchall()]
    con.close()
    assert any("Your question waits" in m for m in msgs)


def test_the_worker_ask_is_metered_and_reads_its_traces(tmp_path, monkeypatch):
    from core.alwayson import store, worker
    root = brand(tmp_path)
    with trace.run(root, "daily_run") as t:
        t.tool("sync (core/connect/sync.py)", {}, {"error": "timeout"}, ok=False, seconds=12.5)
        t.outcome("failed", "sync failed")
    seen = {}
    import core.runtime.ask as A

    def fake_ask(root, prompt, model=None):
        seen["prompt"] = prompt
        return {"answer": "The sync failed.", "result": {"notional_cost_usd": 0.07, "is_error": False,
                                                          "usage": {"input_tokens": 10, "output_tokens": 4}}}
    monkeypatch.setattr(A, "ask", fake_ask)
    con = store.connect(root)
    store.add_event(con, "test", "1", "question", {"text": "what failed last night?"})
    out = worker.run_one(con, root, {"send": False, "batch_wait_s": 0, "max_ai": 5, "model": "m"}, wait=False)
    con.close()
    assert out["status"] == "done"
    assert observe.CONTEXT_HEAD in seen["prompt"] and "sync" in seen["prompt"].split(observe.CONTEXT_HEAD)[1]
    tick = next(x for x in trace.list_runs(root)["items"] if x["kind"] == "tick:question")
    e = next(s for s in trace.get_run(root, tick["id"])["steps"] if s["name"] == "Claude ask (read-only)")
    assert e["meter"] == "model" and e["usd"] == pytest.approx(0.07) and tick["cost_usd"] == pytest.approx(0.07)


# ------------------------------------------------------------------ the daily run's timing
def test_daily_steps_keep_their_real_time_or_say_after_the_run(tmp_path):
    root = brand(tmp_path)
    report = {"day": "2026-11-28", "dry_run": True, "steps": {"sync": {"ok": True, "loaded": 4}, "rules": {"ok": True, "tail": ""},
                                                             "placements": []}, "tickets": []}
    with trace.run(root, "daily_run") as t:
        laps = trace.Laps(report)
        laps.lap("sync")
        laps.lap("rules")
        trace.from_daily(t, report, [{"ticket_id": "T-1", "action": "pause", "level": "campaign", "entity_id": "12345",
                                      "entity_name": "A", "evidence": {"spend": 100.0, "roas_window": 1.5, "target_cpa": 9}}])
    steps = {s.get("name") or s["type"]: s for s in trace.get_run(root, t.id)["steps"]}
    assert steps["sync (core/connect/sync.py)"]["timing"] == "measured" and steps["sync (core/connect/sync.py)"]["duration_ms"] >= 0
    assert steps["placement review"]["timing"] == "after the run"
    assert steps["proposal"]["timing"] == "after the run" and steps["proposal"]["numbers"] == {"spend": 100.0, "roas_window": 1.5}
    tl = traces_screen.timeline(trace.get_run(root, t.id))
    assert tl["slowest"] is not None and any(r.get("slowest") for r in tl["steps"])


# ------------------------------------------------------------------ run checks
def _warehouse(root: Path, rows: list[tuple]):
    import duckdb
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    con.execute("CREATE TABLE meta_daily_insights (date DATE, level VARCHAR, entity_id VARCHAR, attribution_setting VARCHAR, "
                "spend DOUBLE, purchase_value DOUBLE, purchases DOUBLE)")
    con.executemany("INSERT INTO meta_daily_insights VALUES (?, ?, ?, 'default', ?, ?, ?)", rows)
    con.close()


def _checks(root, tid):
    rec = traces_screen.trace_one(root, tid)
    return {c["id"]: c for c in rec["checks"]}


def test_run_checks_pass_on_a_clean_daily_run_and_are_stored(tmp_path):
    root = brand(tmp_path)
    y = date.today() - timedelta(days=1)
    _warehouse(root, [(y - timedelta(days=i), "campaign", "12345", 100.0, 300.0, 2.0) for i in range(7)])
    with trace.run(root, "daily_run") as t:
        t.set(dry_run=True)
        t.proposal(ticket_id="T-1", action="pause", entity="A", level="campaign", entity_id="12345",
                   numbers={"spend": 700.0, "roas_window": 3.0, "cpa": 50.0, "window_days": 7})
        t.outcome("done", "1 ticket")
    c = _checks(root, t.id)
    assert c["grounded_numbers"]["passed"] is True and "3 numbers" in c["grounded_numbers"]["detail"]
    assert c["one_output"]["passed"] and c["under_budget"]["passed"] and c["guardrails_held"]["passed"]
    assert c["spend_claim"]["passed"] is None and c["errors_handled"]["passed"] is None
    assert all(x["why"] for x in c.values())
    raw = json.loads(trace.run_path(root, t.id).read_text(encoding="utf-8"))
    assert raw["checks_version"] == run_checks.VERSION and len(raw["checks"]) == 6


def test_run_checks_catch_each_problem(tmp_path):
    root = brand(tmp_path, tuning={"act": {"budget_usd_run": 0.05}})
    _warehouse(root, [(date.today() - timedelta(days=1), "campaign", "12345", 100.0, 300.0, 2.0)])
    with trace.run(root, "daily_run") as t:
        t.set(dry_run=False)                                        # act.dry_run is still on: guardrail broken
        t.cost(0.08)                                                 # over the per-run cap
        t.tool("Metabase daily pull", {}, {}, ok=False)              # failed, never retried or named
        t.proposal(ticket_id="T-1", action="pause", entity="A", level="campaign", entity_id="12345", numbers={"spend": 999.0},
                   card_sent=True)
        t.proposal(ticket_id="T-2", action="pause", entity="A", level="campaign", entity_id="12345")
        t.outcome("done", "Done. This run cost $0.50 of Claude.")
    c = _checks(root, t.id)
    for k in ("spend_claim", "one_output", "grounded_numbers", "errors_handled", "under_budget", "guardrails_held"):
        assert c[k]["passed"] is False, (k, c[k])
    assert "$0.50" in c["spend_claim"]["detail"] and "999" in c["grounded_numbers"]["detail"]


def test_a_busy_warehouse_is_not_stored_as_a_result(tmp_path):
    root = brand(tmp_path)
    (root / "warehouse.duckdb").write_bytes(b"not a database")
    with trace.run(root, "daily_run") as t:
        t.proposal(ticket_id="T-1", action="pause", level="campaign", entity_id="12345", numbers={"spend": 1.0})
    assert _checks(root, t.id)["grounded_numbers"]["passed"] is None
    assert "checks_version" not in json.loads(trace.run_path(root, t.id).read_text(encoding="utf-8"))


# ------------------------------------------------------------------ the release gate
PASS_TESTS = {"passed": True, "how": "given", "counts": {"passed": 10}}


def test_gate_passes_fails_on_an_open_check_and_an_ack_clears_it(tmp_path):
    root = brand(tmp_path)
    g = release_gate.check(root, tests=PASS_TESTS)
    assert g["passed"] and g["parts"]["eval_cases"]["cases"] == 0
    with trace.run(root, "tick:question") as t:
        t.outcome("done", "That run cost $3.00 of Claude.")
    g = release_gate.check(root, tests=PASS_TESTS)
    assert not g["passed"] and g["parts"]["run_checks"]["open_failures"][0]["check"] == "spend_claim"
    with pytest.raises(ValueError):
        run_checks.ack(root, t.id, "spend_claim", "owner", "")       # a reason is required
    traces_screen.post(root, "evals/gate/ack", {"trace": t.id, "check": "spend_claim", "why": "a quoted example"}, "owner")
    assert release_gate.check(root, tests=PASS_TESTS)["passed"]
    s = traces_screen.get(root, "evals/gate", {})
    assert s["last"]["passed"] and len(s["history"]) == 3 and s["why"]["spend_claim"]
    assert not release_gate.check(root, tests={"passed": False})["passed"]


def test_gate_runs_pytest_as_a_subprocess_and_records_it_for_this_code(tmp_path, monkeypatch):
    monkeypatch.setattr(release_gate, "TESTS_FILE", tmp_path / "ut.json")
    seen = []
    fake = lambda argv, **kw: seen.append(argv) or subprocess.CompletedProcess(argv, 0, stdout="12 passed in 3.0s", stderr="")
    root = brand(tmp_path)
    g = release_gate.check(root, tests="run", runner=fake)
    assert g["passed"] and "pytest" in seen[0] and g["parts"]["unit_tests"]["counts"] == {"passed": 12}
    assert release_gate.recorded_tests()["passed"]
    monkeypatch.setattr(release_gate, "fingerprint", lambda: "changed")
    assert not release_gate.recorded_tests()["passed"]                  # the code changed: run them again
    assert "inside a test run" in release_gate.run_tests()["tail"]      # never pytest inside pytest


def test_promote_and_bundle_need_the_gate_unless_forced(tmp_path, monkeypatch):
    from core.pack import bundle
    from core.pack import versions as V
    fail = {"passed": False, "at": "now", "say": "Gate not passed: unit tests", "version": "h"}
    monkeypatch.setattr(release_gate, "check", lambda *a, **k: fail)
    root = brand(tmp_path)
    (root / "workspace.yaml").write_text(yaml.safe_dump({"agent": "d2c-meta-media-buyer"}), encoding="utf-8")
    monkeypatch.setattr(V, "PV", tmp_path / "pv")
    V.install("d2c-meta-media-buyer", "9.9.9")
    with pytest.raises(ValueError, match="Gate not passed"):
        V.promote(root, "9.9.9", "owner", "try", force=True)
    r = V.promote(root, "9.9.9", "owner", "try", force=True, force_gate=True)
    assert r["gate"]["forced"] is True
    hist = yaml.safe_load((root / "workspace.yaml").read_text(encoding="utf-8"))["pack_history"]
    assert hist[-1]["gate"]["passed"] is False and hist[-1]["gate"]["forced"]
    monkeypatch.setattr(bundle, "release_gate_for", lambda *a, **k: fail)
    with pytest.raises(SystemExit, match="release gate did not pass"):
        bundle.build(None, None, tmp_path / "dist")


# ------------------------------------------------------------------ dashboard, query, context, review, access
def test_overview_query_and_context(tmp_path):
    root = brand(tmp_path)
    with trace.run(root, "daily_run") as t:
        with trace.meter("tool", "Meta pull", root=root):
            pass
        with trace.meter("model", "claude -p: x", root=root, model="claude-sonnet-5-5") as m:
            m.set(usd=0.25, tokens_in=10, tokens_out=2)
        t.tool("Sheets export read", {}, {}, ok=False, seconds=2.0)
        t.outcome("failed", "Sheets export read failed")
    ov = traces_screen.get(root, "traces/overview", {"days": "7"})
    assert ov["days"] == 7 and ov["runs"] == 1 and ov["errors"] == 1 and ov["spend_usd"] == pytest.approx(0.25)
    assert {r["name"] for r in ov["tools"]} == {"Meta pull", "Sheets export read"}
    assert ov["models"][0]["model"] == "claude-sonnet-5-5" and ov["models"][0]["usd"] == pytest.approx(0.25)
    assert ov["slowest"][0]["name"] == "Sheets export read" and ov["budget"]["spent_today_usd"] == pytest.approx(0.25)
    txt = observe.query_text(root, failed=True, since="2")
    assert "Sheets export read" in txt and "1 failed" in txt
    assert "Slowest" in observe.query_text(root, slow=True) and "daily cap" in observe.query_text(root, cost=True)
    ctx = observe.trace_context(root)
    assert ctx.startswith(observe.CONTEXT_HEAD) and len(ctx) <= 800 and "Sheets" in ctx
    assert observe.trace_context(brand(tmp_path, "empty")) == ""
    from core.trace import main
    assert main(["query", str(root), "--failed"]) == 0


def test_review_is_off_by_default_owner_only_and_on_the_plan(tmp_path, monkeypatch):
    root = brand(tmp_path)
    with trace.run(root, "tick:question") as t:
        t.outcome("done", "Paused A.")
    with pytest.raises(ValueError, match="act.review_runs"):
        traces_screen.post(root, f"traces/{t.id}/review", {}, "owner")
    assert access.needed(f"traces/{t.id}/review", {}) == "owner" and "traces/review" in access.POST_ROLES
    assert access.needed("evals/gate/run", {}) == "editor"
    (root / "tuning.yaml").write_text(yaml.safe_dump({"act": {"review_runs": True}}), encoding="utf-8")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "placeholder-not-a-real-key")
    calls = []
    out = traces_screen.review(root, t.id, "owner", runner=fake_claude({"result": "Looks fine.", "total_cost_usd": 0.01}, calls),
                               claude_bin=__file__)
    assert out["ok"] and out["label"] == "a model's view" and out["text"] == "Looks fine."
    assert "ANTHROPIC_API_KEY" not in calls[0]["env"] and calls[0]["argv"][calls[0]["argv"].index("--tools") + 1] == ""
    assert trace.get_run(root, t.id)["review"]["text"] == "Looks fine."
