"""Traces (core/trace.py), the history timeline and the saved evals (core/eval/cases.py, core/console/traces_screen.py).
Everything runs on temporary brand folders; nothing reaches Meta or the network."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from core import trace
from core.console import traces_screen
from core.eval import cases

BRAIN = {"guardrails": {"max_daily_spend": 50000, "max_scale_pct_48h": 20, "kill_floor_cpa_multiple": 1.5},
         "identity": {"store_domain": "example.com"}}


def _ev(**kw):
    return {"margin_mode": "POAS_ESTIMATED", "provenance": {"meta": "real"}, **kw}


def brand(tmp_path: Path, name: str = "brand-x") -> Path:
    root = tmp_path / name
    root.mkdir()
    (root / "brand_brain.json").write_text(json.dumps(BRAIN), encoding="utf-8")
    return root


def ledger(root: Path, events: list[tuple]) -> None:
    from core.memory.episodic_ledger import append_event
    from core.memory.warehouse import connect, init_schema
    con = connect(root / "warehouse.duckdb")
    init_schema(con)
    try:
        for tid, et, actor, payload in events:
            append_event(con, ticket_id=tid, event_type=et, actor=actor, payload=payload)
    finally:
        con.close()


def validated(t: dict, signal: str = "PASS") -> dict:
    from core.eval.golden import _validators
    return _validators().run_all(t, BRAIN, signal_status=signal)


# ------------------------------------------------------------------ traces
def test_a_run_records_steps_rules_tools_cost_and_outcome(tmp_path):
    root = brand(tmp_path)
    with trace.run(root, "daily_run", {"day": "2026-11-28"}) as t:
        t.step("sync", {"loaded": 12})
        t.tool("build_tickets.py", {"brand": "x"}, "3 tickets", ok=True, cost_usd=0.02)
        t.rule("R4 max scale step", False, "+28% exceeds 20%", ticket="T-1")
        t.rule("R5 kill floor", None, "not a pause")
        t.proposal(ticket_id="T-1", action="scale", entity="Prospecting", route="ask_owner", why="two windows clear")
        t.cost(0.01)
        t.outcome("done", "1 change waits for the owner")
    rec = trace.get_run(root, t.id)
    assert rec["status"] == "done" and rec["kind"] == "daily_run" and rec["cost_usd"] == pytest.approx(0.03)
    types = [s["type"] for s in rec["steps"]]
    assert types == ["step", "tool", "rule", "rule", "proposal"]
    assert [s["status"] for s in rec["steps"] if s["type"] == "rule"] == ["BLOCK", "SKIP"]
    day = rec["started"][:10]
    assert (root / "outputs" / "traces" / day / f"{t.id}.json").is_file()
    idx = trace.list_runs(root)
    assert idx["total"] == 1 and idx["items"][0]["rules_block"] == 1 and idx["items"][0]["proposals"] == 1


def test_secrets_and_emails_never_land_in_a_trace(tmp_path):
    root = brand(tmp_path)
    with trace.run(root, "button:test", {"SLACK_BOT_TOKEN": "xoxb-1234567890-abcdef", "by": "owner.person@gmail.com"}) as t:
        t.tool("post", {"url": "https://graph.facebook.com/v24.0/me?access_token=EAAGm0PX4ZCpsBAKZCZAx1234567890abcdefghij",
                        "headers": {"Authorization": "Bearer abc.def.ghijklmnop"}, "smtp": "smtps://me:hunter2@smtp.gmail.com:465"},
               "sent to owner.person@gmail.com with key aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3z")
    raw = (root / "outputs" / "traces" / t.rec["started"][:10] / f"{t.id}.json").read_text(encoding="utf-8")
    for leak in ("xoxb-1234567890", "EAAGm0PX4", "hunter2", "abc.def.ghijklmnop", "owner.person@", "aB3dE5fG7hJ9"):
        assert leak not in raw, leak
    assert "o***@gmail.com" in raw
    assert "900000000000000001" in json.dumps(trace.redact({"entity_id": "900000000000000001"}))   # ids are kept


def test_nested_runs_link_parent_and_child_and_failures_are_recorded(tmp_path):
    root = brand(tmp_path)
    with pytest.raises(RuntimeError):
        with trace.run(root, "button:dry_run") as parent:
            with trace.run(root, "daily_run") as child:
                child.step("rules")
            raise RuntimeError("boom")
    p, c = trace.get_run(root, parent.id), trace.get_run(root, child.id)
    assert p["status"] == "failed" and "boom" in p["outcome"]["summary"]
    assert c["parent"] == parent.id and p["children"] == [child.id]
    assert any(s.get("name") == "child run" and s["detail"]["trace"] == child.id for s in p["steps"])
    assert trace.current() is trace.NULL                     # outside a run every call is a no-op
    trace.current().step("x").tool("y").rule("R1", True, "")


def test_traced_decorator_and_bad_ids(tmp_path):
    root = brand(tmp_path)

    @trace.traced("button:connector_check", inputs={"read_only": True})
    def check(root):
        return {"connected": False, "error": "claude_not_found"}

    assert check(root)["connected"] is False
    run = trace.list_runs(root)["items"][0]
    assert run["kind"] == "button:connector_check" and run["status"] == "failed"
    assert trace.get_run(root, "../../etc/passwd") is None and trace.get_run(root, "nope") is None


def test_tracing_never_breaks_the_run(tmp_path):
    with trace.run(tmp_path / "missing-brand", "daily_run") as t:   # not a folder: nothing is written, the block still runs
        t.step("x")
    assert t is trace.NULL


def test_always_on_handlers_are_traced_and_quiet_watches_are_not_kept(tmp_path):
    from core.alwayson import store, worker
    root = brand(tmp_path)
    con = store.connect(root)
    K = {"send": False, "batch_wait_s": 0, "max_ai": 2, "model": "m"}
    store.add_event(con, "test", "1", "note", {"text": "hi"})
    worker.run_one(con, root, K, wait=False, handlers={"note": lambda root, ev, k, con: "Saved your note."})
    store.add_event(con, "test", "2", "watch:approvals", {})
    worker.run_one(con, root, K, wait=False, handlers={"watch:approvals": lambda *a: "SILENT"})
    store.add_event(con, "test", "3", "question", {"text": "how is it going"})
    worker.run_one(con, root, K, wait=False, handlers={"question": lambda *a: 1 / 0})
    con.close()
    kinds = {r["kind"]: r for r in trace.list_runs(root)["items"]}
    assert set(kinds) == {"tick:note", "tick:question"}
    assert kinds["tick:note"]["status"] == "done" and "Saved your note" in kinds["tick:note"]["summary"]
    assert kinds["tick:question"]["status"] == "failed"


def test_a_claude_call_outside_a_run_gets_its_own_trace_with_cost(tmp_path):
    from core.act import mcp_runner
    root = brand(tmp_path)
    (root / "warehouse.duckdb").write_bytes(b"")
    env = {"result": json.dumps({"ok": True, "tool": "ads_get_ad_entities", "response": {"data": []}}), "total_cost_usd": 0.012}
    fake = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, stdout=json.dumps(env), stderr="")
    r = mcp_runner.run_call("ads_get_ad_entities", {"ad_account_id": "123", "level": "campaign", "object_ids": ["9"]},
                            cwd=root, claude_bin=__file__, run=fake)
    assert r["ok"]
    run = trace.list_runs(root)["items"][0]
    assert run["kind"] == "claude_call" and run["cost_usd"] == pytest.approx(0.012) and run["tools"] == 1


def test_daily_run_trace_reads_the_report(tmp_path):
    root = brand(tmp_path)
    report = {"brand": "brand-x", "day": "2026-11-28", "dry_run": True,
              "steps": {"sync": {"ok": True, "loaded": 40}, "rules": {"ok": True, "tail": "done"}, "placements": []},
              "tickets": [{"ticket_id": "T-1", "action": "scale", "route": "ask_owner", "card": {"channel": "email", "sent": False}},
                          {"ticket_id": "T-2", "status": "blocked", "why": "R4"}],
              "autonomy": {"control_mode": "view_only"}}
    t1 = {"ticket_id": "T-1", "action": "scale", "entity_name": "A", "why": "clears break-even",
          "validator": {"verdict": "PASS", "checks": [{"rule": "R4 max scale step", "status": "PASS", "reason": "+10%"}]}}
    t2 = {"ticket_id": "T-2", "action": "scale", "entity_name": "B",
          "validator": {"verdict": "BLOCK", "checks": [{"rule": "R4 max scale step", "status": "BLOCK", "reason": "+40%"}]}}
    with trace.run(root, "daily_run") as t:
        trace.from_daily(t, report, [t1, t2])
    rec = trace.get_run(root, t.id)
    assert rec["dry_run"] is True and "1 wait for the owner, 1 blocked" in rec["outcome"]["summary"]
    assert [s["status"] for s in rec["steps"] if s["type"] == "rule"] == ["PASS", "BLOCK"]


# ------------------------------------------------------------------ evals
def _seeded_brand(tmp_path):
    root = brand(tmp_path)
    t_block = {"ticket_id": "T-1", "action": "scale", "entity_name": "Prospecting", "current_daily_budget": 1000,
               "proposed_daily_budget": 1280, "evidence": _ev()}
    t_ok = {"ticket_id": "T-2", "action": "pause", "entity_name": "Retargeting", "evidence": _ev(spend=2000, target_cpa=1000)}
    t_rej = {"ticket_id": "T-3", "action": "pause", "entity_name": "Brand video", "evidence": _ev(spend=1800, target_cpa=1000)}
    v1, v2, v3 = validated(t_block), validated(t_ok), validated(t_rej)
    ledger(root, [
        ("T-1", "proposed", "agent", t_block), ("T-1", "blocked", "validators.py", v1),
        ("T-2", "proposed", "agent", t_ok), ("T-2", "validated", "validators.py", v2), ("T-2", "approved", "owner", {"why": "yes", "channel": "console"}),
        ("T-3", "proposed", "agent", t_rej), ("T-3", "validated", "validators.py", v3),
        ("T-3", "rejected", "owner", {"why": "it feeds the brand, judge it on more than ROAS"}),
        ("OC-1", "approved", "owner", {"source": "owner_control", "action": "pause", "why": "pressed Pause"}),
        ("T-4", "approved", "autonomy", {"standing_approval": True}),
    ])
    return root


def test_cases_come_only_from_real_labels_and_are_not_duplicated(tmp_path):
    root = _seeded_brand(tmp_path)
    s = cases.seed(root)
    assert s == {"added": 5, "total": 5, "by_source": {"rule_outcome": 3, "owner_label": 2}}
    assert cases.seed(root)["added"] == 0                     # saving twice adds nothing
    ids = {c["id"].split(":")[0] + ":" + c["ticket_id"] for c in cases.load_cases(root)}
    assert "owner:T-2" in ids and "owner:T-3" in ids and not any("OC-1" in i or "T-4" in i for i in ids)


def test_runner_records_pass_fail_version_and_newly_failing(tmp_path):
    root = _seeded_brand(tmp_path)
    cases.seed(root)
    r = cases.run(root)
    res = {x["id"].split(":")[0] + ":" + x["id"].split(":")[1]: x for x in r["results"]}
    assert all(res[k]["pass"] for k in ("rule:T-1", "rule:T-2", "rule:T-3", "owner:T-2"))
    assert res["owner:T-3"]["pass"] is False and "still let through" in res["owner:T-3"]["why"]   # an honest fail
    assert r["cases"] == 5 and r["passed"] == 4 and r["version"] == cases.version(root)["hash"] and not r["newly_failing"]
    # a "rules change": the saved past verdict for T-2 no longer matches what the rules say now
    rows = cases.load_cases(root)
    for c in rows:
        if c["id"].startswith("rule:T-2"):
            c["expected"]["checks"]["R5 kill floor"] = "BLOCK"
            c["expected"]["verdict"] = "BLOCK"
    (root / cases.CASES).write_text("".join(json.dumps(c) + "\n" for c in rows), encoding="utf-8")
    r2 = cases.run(root)
    assert len(r2["newly_failing"]) == 1 and r2["newly_failing"][0].startswith("rule:T-2")
    s = cases.summary(root)
    assert len(s["runs"]) == 2 and s["runs"][0]["rate"] == pytest.approx(0.8) and s["last_run"]["passed"] == 3
    assert any(x.get("newly_failing") for x in s["latest"])
    assert trace.list_runs(root, kind="evals")["total"] == 2


def test_a_rejection_passes_once_its_reason_is_an_accepted_change(tmp_path):
    root = _seeded_brand(tmp_path)
    cases.seed(root)
    (root / "outputs" / "learn").mkdir(parents=True)
    (root / "outputs" / "learn" / "drafts.json").write_text(json.dumps({"drafts": [{"ticket_id": "T-3", "status": "accepted"}]}), encoding="utf-8")
    r = cases.run(root)
    assert r["passed"] == 5


def test_rubric_and_why_come_from_the_rules_text(tmp_path):
    rules = cases.rule_text()
    assert rules[4]["hard"] and "20%" in rules[4]["why"] and rules[4]["what"]
    w = cases.why_for("R10-13 Meta API payload", rules)
    assert w["id"] == "R10-13" and "R11:" in w["why"]
    rb = cases.rubric(_seeded_brand(tmp_path))
    assert len(rb) >= 30 and all(r["why"] for r in rb)


def test_no_cases_without_a_ledger(tmp_path):
    root = brand(tmp_path)
    assert cases.seed(root) == {"added": 0, "total": 0, "by_source": {}}
    s = traces_screen.get(root, "evals", {})
    assert s["cases"] == 0 and s["last_run"] is None and s["rubric"]


# ------------------------------------------------------------------ history and the screen's API
def test_history_joins_ledger_people_and_meta_with_filters_and_paging(tmp_path):
    from core.memory import agent_memory
    from core.memory.warehouse import connect
    root = _seeded_brand(tmp_path)
    con = connect(root / "warehouse.duckdb")
    try:
        con.execute("INSERT INTO meta_activity_log (row_key, event_time, event_type, actor_name, object_name, old_value, new_value) "
                    "VALUES ('a1', TIMESTAMP '2026-11-20 10:00:00', 'update_campaign_budget', 'Asha Rao', 'Prospecting', '1000', '1200'), "
                    "('a2', TIMESTAMP '2026-11-21 10:00:00', 'ad_review_approved', 'Meta', 'Ad 7', NULL, NULL)")
    finally:
        con.close()
    notes = root / "memory" / "notes"
    notes.mkdir(parents=True)
    (notes / "stock.md").write_text("# Stock is low on gold hoops\n\nDo not scale hoops ads. Ask ops.lead@brand.com\n\n(saved 2026-11-25)\n", encoding="utf-8")
    agent_memory.remember_fact(root, "Never judge the brand video campaign on ROAS alone", source="owner", by="owner.person@gmail.com")
    with trace.run(root, "daily_run") as t:
        t.outcome("done", "2 tickets")
    h = traces_screen.history(root, activity_days=3650, limit=100)
    kinds = h["counts"]
    assert kinds["proposal"] == 3 and kinds["approval"] >= 1 and kinds["rejection"] == 1 and kinds["meta_change"] == 2
    assert kinds["note"] == 1 and kinds["fact"] == 1 and kinds["trace"] == 1
    blob = json.dumps(h)
    assert "ops.lead@" not in blob and "owner.person@" not in blob and "o***@brand.com" in blob
    ppl = traces_screen.history(root, who="people", activity_days=3650)
    assert {x["kind"] for x in ppl["items"]} == {"note", "fact"}
    meta = traces_screen.history(root, who="meta", q="prospecting", activity_days=3650)
    assert meta["total"] == 1 and "1000" in meta["items"][0]["detail"]
    p1 = traces_screen.history(root, limit=3, activity_days=3650)
    p2 = traces_screen.history(root, limit=3, offset=3, activity_days=3650)
    assert p1["total"] == p2["total"] and not {json.dumps(x) for x in p1["items"]} & {json.dumps(x) for x in p2["items"]}
    rng = traces_screen.history(root, from_="2026-11-20", to="2026-11-20", activity_days=3650)
    assert {x["at"][:10] for x in rng["items"]} == {"2026-11-20"}
    assert not (tmp_path / "brand-x" / "memory" / "index.md").exists()   # reading made no files


def test_screen_api_traces_trace_and_evals_run(tmp_path):
    root = _seeded_brand(tmp_path)
    with trace.run(root, "daily_run") as t:
        t.rule("R4 max scale step", False, "+28% exceeds 20%", ticket="T-1")
    d = traces_screen.get(root, "traces", {})
    assert d["total"] == 1 and "available" in d["dry_run"]
    one = traces_screen.get(root, f"trace/{t.id}", {})
    assert one["steps"][0]["why_rule"]["id"] == "R4" and one["steps"][0]["why_rule"]["why"]
    assert traces_screen.get(root, "trace/..%2F..", {}) is None
    r = traces_screen.post(root, "evals/run", {"seed": True})
    assert r["seeded"]["added"] == 5 and r["run"]["cases"] == 5 and r["summary"]["last_run"]["passed"] == 4


def test_dry_run_button_keeps_dry_run_on_and_sends_nothing(tmp_path, monkeypatch):
    from core.act import refresh
    root = brand(tmp_path)
    with pytest.raises(ValueError):                                  # no warehouse yet: refused, nothing starts
        traces_screen.dry_run(root, wait=True)
    (root / "warehouse.duckdb").write_bytes(b"")
    seen = {}

    def fake_run(root, today=None, do_sync=True, send=False):
        seen.update(do_sync=do_sync, send=send)
        with trace.run(root, "daily_run") as t:
            t.outcome("done", "0 tickets")
        return {"tickets": []}

    monkeypatch.setattr(refresh, "run", fake_run)
    monkeypatch.setattr(refresh, "settings", lambda root: {"dry_run": True, "route": "connector"})
    traces_screen.DRY.update(state="idle")
    st = traces_screen.dry_run(root, wait=True)
    assert seen == {"do_sync": False, "send": False}
    runs = {r["kind"]: r for r in trace.list_runs(root)["items"]}
    assert runs["daily_run"]["parent"] == runs["button:dry_run"]["id"] and runs["button:dry_run"]["rules_pass"] == 2
    assert traces_screen.DRY["state"] == "done" and st["state"] in ("running", "done")
    monkeypatch.setattr(refresh, "settings", lambda root: {"dry_run": False, "route": "connector"})
    with pytest.raises(ValueError):                                  # dry run off: the console will not start a run
        traces_screen.dry_run(root, wait=True)
