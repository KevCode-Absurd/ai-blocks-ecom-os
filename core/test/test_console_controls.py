"""Owner controls (core/console/controls.py): a Pause or Turn on press is a ticket approved by the owner, run by one
executor that never calls anything outside this computer; with dry run on it ends as "dry run: would pause <name>".
The always-on agent's off switch makes a tick skip all work. Synthetic data only."""

from __future__ import annotations

import json
import socket
import subprocess
import urllib.request
from datetime import timedelta

import pytest

from core.act import deploy, mcp_runner
from core.alwayson import __main__ as cli
from core.alwayson import store, timers, worker
from core.console import controls
from core.memory.warehouse import connect, init_schema

DAYS = ["2026-11-20", "2026-11-21", "2026-11-22", "2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26"]


def _brand(tmp_path):
    root = tmp_path / "brand-x"
    root.mkdir()
    con = connect(root / "warehouse.duckdb")
    init_schema(con)
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("CREATE TABLE raw.meta_campaigns (campaign_id VARCHAR, campaign_name VARCHAR, status VARCHAR, "
                "effective_status VARCHAR, daily_budget VARCHAR, bid_strategy VARCHAR)")
    con.execute("CREATE TABLE raw.meta_adsets (adset_id VARCHAR, adset_name VARCHAR, campaign_id VARCHAR, status VARCHAR, "
                "effective_status VARCHAR, daily_budget VARCHAR, bid_strategy VARCHAR, bid_amount VARCHAR, targeting_json VARCHAR)")
    con.execute("CREATE TABLE raw.meta_ads (ad_id VARCHAR, ad_name VARCHAR, adset_id VARCHAR, campaign_id VARCHAR, "
                "status VARCHAR, effective_status VARCHAR)")
    con.execute("INSERT INTO raw.meta_campaigns VALUES ('111', 'Gold rings - TOF', 'ACTIVE', 'ACTIVE', '5000', NULL), "
                "('112', 'Old sale', 'PAUSED', 'PAUSED', '2000', NULL)")
    con.execute("INSERT INTO raw.meta_adsets VALUES ('211', 'Broad', '111', 'ACTIVE', 'ACTIVE', NULL, NULL, NULL, NULL)")
    con.execute("INSERT INTO raw.meta_ads VALUES ('311', 'Reel 1', '211', '111', 'ACTIVE', 'ACTIVE')")
    for day in DAYS:
        for level, eid in (("account", "act"), ("campaign", "111"), ("adset", "211"), ("ad", "311")):
            con.execute("INSERT INTO main.meta_daily_insights (date, level, entity_id, entity_name, spend, purchases, "
                        "purchase_value) VALUES (?, ?, ?, ?, 1000, 1, 4000)", [day, level, eid, eid])
    con.execute("CREATE SCHEMA IF NOT EXISTS safe")
    con.execute("CREATE TABLE safe.orders_daily AS SELECT CAST(d AS DATE) date, 10000.0 revenue, 3000.0 gross_profit, 3 orders "
                "FROM (VALUES " + ", ".join(f"('{d}')" for d in DAYS) + ") t(d)")
    con.close()
    return money_ready(root)


def money_ready(root, cap=100000, signal="PASS"):
    """The money rules (validators.py) need the brand's spend cap and a passing tracking check before a raise or a
    launch: add both to a test brand (keeping any Brand Brain it already has)."""
    bp = root / "brand_brain.json"
    brain = json.loads(bp.read_text(encoding="utf-8")) if bp.exists() else {}
    brain.setdefault("guardrails", {}).update({"max_daily_spend": cap, "max_scale_pct_48h": 20})
    bp.write_text(json.dumps(brain), encoding="utf-8")
    (root / "outputs" / "signal-qa").mkdir(parents=True, exist_ok=True)
    (root / "outputs" / "signal-qa" / "signal.json").write_text(json.dumps({"status": signal}), encoding="utf-8")
    return root


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch):
    """No test here ever finds the real claude CLI; the ones that need one hand in a fake."""
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)


@pytest.fixture
def no_outside(monkeypatch):
    """Anything that would leave this computer, or start another program, fails the test."""
    def boom(*a, **k):
        raise AssertionError("an outside call was made")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(deploy, "_http", boom)
    monkeypatch.setattr(deploy.ApiExecutor, "run", boom)


def _ledger(root):
    con = connect(root / "warehouse.duckdb", read_only=True)
    try:
        return con.execute("SELECT ticket_id, event_type, actor, CAST(payload AS VARCHAR) FROM decision_ledger ORDER BY seq").fetchall()
    finally:
        con.close()


def test_ads_lists_every_level_with_seven_day_numbers(tmp_path):
    d = controls.ads(_brand(tmp_path))
    assert d["dry_run"] is True and d["banner"].startswith("Dry run is on")
    assert d["counts"] == {"campaign": 2, "adset": 1, "ad": 1}
    camp = next(r for r in d["rows"] if r["id"] == "111")
    assert camp["spend"] == 7000 and camp["y_spend"] == 1000 and camp["roas"] == 4.0 and camp["poas"] == 1.2
    ad = next(r for r in d["rows"] if r["id"] == "311")
    assert ad["parent"] == "211" and ad["level"] == "ad"


def test_dry_run_press_is_a_logged_ticket_and_calls_nothing_outside(tmp_path, no_outside):
    root = _brand(tmp_path)
    t = controls.create(root, {"level": "campaign", "entity_id": "111", "action": "pause"})
    assert t["status"] == "dry_run" and t["result"] == "dry run: would pause Gold rings - TOF"
    assert t["ticket_id"].startswith("OC-") and t["seven_day"]["spend"] == 7000
    assert t["calls"][0]["tool"] == "ads_update_entity" and json.loads(t["calls"][0]["args"]["fields"]) == {"status": "PAUSED"}
    ev = [(e, a) for tid, e, a, _ in _ledger(root) if tid == t["ticket_id"]]
    assert ev == [("approved", "owner"), ("note", "owner_control")]
    assert (root / "outputs" / "act" / "dry_run" / f"{t['ticket_id']}.json").exists()      # deploy's own dry-run record
    assert not (root / "outputs" / "act" / "mcp_queue.json").exists()                     # nothing queued for Meta
    log = [json.loads(x) for x in (root / "outputs" / "act" / "controls.jsonl").read_text(encoding="utf-8").splitlines()]
    assert log[-1]["ticket_id"] == t["ticket_id"] and controls.ads(root)["controls"][0]["result"] == t["result"]
    from core.console import signals
    titles = [x["title"] for x in signals.log(root)["items"]]
    assert any("would pause" in x.lower() for x in titles)                                # shows in the console's log


def test_press_is_refused_when_it_changes_nothing(tmp_path):
    root = _brand(tmp_path)
    with pytest.raises(ValueError):
        controls.create(root, {"level": "campaign", "entity_id": "112", "action": "pause"})   # already paused
    with pytest.raises(ValueError):
        controls.create(root, {"level": "campaign", "entity_id": "111", "action": "restart"})  # already on
    with pytest.raises(ValueError):
        controls.create(root, {"level": "campaign", "entity_id": "abc", "action": "pause"})


def test_without_the_claude_cli_the_live_route_only_queues_the_exact_call(tmp_path, no_outside, monkeypatch):
    root = _brand(tmp_path)
    monkeypatch.setattr(controls, "config", lambda r: {"dry_run": False, "route": "mcp", "account_id": "act_9"})
    t = controls.create(root, {"level": "campaign", "entity_id": "112", "action": "restart"})
    assert t["status"] == "waiting_for_agent" and "ads_activate_entity" in t["result"]
    q = json.loads((root / "outputs" / "act" / "mcp_queue.json").read_text(encoding="utf-8"))
    assert q[0]["ticket_id"] == t["ticket_id"] and q[0]["calls"][0]["args"]["entity_id"] == "112"


def test_token_route_is_guarded(tmp_path, no_outside, monkeypatch):
    root = _brand(tmp_path)
    monkeypatch.setattr(controls, "config", lambda r: {"dry_run": False, "route": "api", "account_id": "act_9"})
    t = controls.create(root, {"level": "ad", "entity_id": "311", "action": "pause"})
    assert t["status"] == "not_sent" and not (root / "outputs" / "act" / "mcp_queue.json").exists()


def test_owner_tickets_are_not_redeployed_by_the_approval_watch(tmp_path, no_outside):
    root = _brand(tmp_path)
    controls.create(root, {"level": "campaign", "entity_id": "111", "action": "pause"})
    con = store.connect(root)
    assert worker.watch_approvals(con, root) == []


def test_agent_off_makes_the_tick_skip_work(tmp_path):
    root = tmp_path
    con = store.connect(root)
    tid = timers.add(con, "note", note="later", when=store.now() + timedelta(minutes=1))
    con.execute("UPDATE timers SET due_at=? WHERE id=?", (store.iso(store.now() - timedelta(minutes=1)), tid))   # now due
    store.add_event(con, "cli", "q1", "note", {"text": "keep this"})
    st = controls.set_agent_state(root, False)
    assert st["on"] is False and st["ready"] is True
    k = {"send": False, "batch_wait_s": 0, "max_ai": 1, "model": "x"}
    r = cli.tick(root, con, k)
    assert r["skipped"] and r["runs"] == [] and r["timers_fired"] == 0
    assert con.execute("SELECT COUNT(*) FROM events WHERE status='pending'").fetchone()[0] == 1
    assert controls.agent_state(root)["last_tick"]["skipped"]
    controls.set_agent_state(root, True)
    r = cli.tick(root, con, k)
    assert not r.get("skipped") and r["timers_fired"] == 1 and r["runs"]


def test_agent_switch_needs_the_agent_set_up(tmp_path):
    with pytest.raises(ValueError):
        controls.set_agent_state(tmp_path, False)


# ------------------------------------------------------------------ mcp_runner: one whitelisted call through `claude -p`

PAUSE = {"ad_account_id": "9", "entity_id": "111", "entity_type": "campaign", "fields": json.dumps({"status": "PAUSED"})}


class FakeClaude:
    """Stands in for subprocess.run: records argv, answers like `claude -p --output-format json`."""

    def __init__(self, reply=None, status="PAUSED", envelope=None, raise_=None):
        self.calls, self.reply, self.status, self.envelope, self.raise_ = [], reply, status, envelope, raise_

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        if self.raise_:
            raise self.raise_
        tool = argv[argv.index("--allowedTools") + 1].removeprefix(mcp_runner.PREFIX)
        if self.envelope is not None:
            env = self.envelope
        else:
            resp = ({"ad_entities": [{"id": "111", "status": self.status, "effective_status": self.status}]}
                    if tool == "ads_get_ad_entities" else {"success": True, "is_draft": False})
            reply = self.reply if self.reply is not None and tool != "ads_get_ad_entities" else {"ok": True, "tool": tool, "response": resp}
            env = {"type": "result", "is_error": False, "result": json.dumps(reply), "permission_denials": [],
                   "total_cost_usd": 0.01}
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(env), stderr="")


def test_the_whitelist_refuses_before_anything_starts():
    fake = FakeClaude()
    bad = [("ads_update_entity", {**PAUSE, "fields": json.dumps({"status": "ACTIVE"})}),
           ("ads_update_entity", {**PAUSE, "fields": json.dumps({"status": "PAUSED", "daily_budget": 100})}),
           ("ads_update_entity", {**PAUSE, "name": "x"}),
           ("ads_activate_entity", {"ad_account_id": "9", "entity_id": "111", "entity_type": "campaign", "object_ids": ["1"]}),
           ("ads_activate_entity", {"ad_account_id": "9", "entity_id": "abc", "entity_type": "campaign"}),
           ("ads_create_campaign", {"ad_account_id": "9"}),
           ("ads_duplicate_entity", {"ad_account_id": "9"})]
    for tool, args in bad:
        with pytest.raises(mcp_runner.Refused):
            mcp_runner.run_call(tool, args, claude_bin="claude", run=fake)
    assert fake.calls == []


def test_exact_argv_allows_only_the_one_tool(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: "C:/fake/claude.exe")
    fake = FakeClaude()
    r = mcp_runner.run_call("ads_update_entity", PAUSE, cwd=tmp_path, run=fake)
    assert r["ok"] and r["response"] == {"success": True, "is_draft": False}
    argv, kw = fake.calls[0]
    assert argv[0] == "C:/fake/claude.exe" and argv[1] == "-p" and json.dumps(PAUSE) in argv[2]
    assert argv[3:] == ["--tools", "ToolSearch", "--allowedTools", "mcp__claude_ai_Meta_MCP__ads_update_entity",
                        "--permission-mode", "dontAsk", "--output-format", "json", "--no-session-persistence",
                        "--model", "claude-sonnet-5-5"]
    assert sum(a.startswith("mcp__") for a in argv) == 1 and kw["cwd"] == str(tmp_path) and kw["timeout"] == 180


@pytest.mark.parametrize("fake, why", [
    (FakeClaude(raise_=subprocess.TimeoutExpired("claude", 180)), "timeout"),
    (FakeClaude(reply={"ok": True, "tool": "ads_activate_entity", "response": {}}), "different tool"),
    (FakeClaude(envelope={"is_error": True, "result": "boom", "permission_denials": []}), "error"),
    (FakeClaude(envelope={"is_error": False, "result": "done!", "permission_denials": [{"tool_name": "Bash"}]}), "denied"),
    (FakeClaude(envelope={"is_error": False, "result": "I paused it.", "permission_denials": []}), "not the JSON"),
    (FakeClaude(reply={"ok": False, "tool": "ads_update_entity", "response": "no access"}), "failed"),
])
def test_it_fails_closed(fake, why, monkeypatch):
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: "claude")
    r = mcp_runner.run_call("ads_update_entity", PAUSE, run=fake)
    assert r["ok"] is False and why in r["error"]


def test_dry_run_never_spawns_claude(tmp_path, no_outside, monkeypatch):
    root = _brand(tmp_path)
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: "claude")      # the CLI is there...
    t = controls.create(root, {"level": "campaign", "entity_id": "111", "action": "pause"})
    assert t["status"] == "dry_run" and t["ticket_id"] not in controls.RUNNING      # ...and dry run still never starts it


def _live(monkeypatch, fake):
    monkeypatch.setattr(controls, "config", lambda r: {"dry_run": False, "route": "mcp", "account_id": "act_9"})
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: "claude")
    monkeypatch.setattr(mcp_runner.subprocess, "run", fake)


def test_live_click_runs_claude_then_reads_back_and_records_the_receipt(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    fake = FakeClaude(status="PAUSED")
    _live(monkeypatch, fake)
    t = controls.create(root, {"level": "campaign", "entity_id": "111", "action": "pause"})
    assert t["status"] == "running"
    controls.wait(t["ticket_id"], 30)
    done = controls.controls(root)[0]
    assert done["status"] == "done" and done["result"] == "Paused Gold rings - TOF in Meta (checked: PAUSED)"
    assert done["receipt"]["readback"]["live"] == {"status": "PAUSED", "effective_status": "PAUSED"}
    tools = [a[a.index("--allowedTools") + 1] for a, _ in fake.calls]
    assert tools == ["mcp__claude_ai_Meta_MCP__ads_update_entity", "mcp__claude_ai_Meta_MCP__ads_get_ad_entities"]
    ev = [(e, json.loads(p).get("kind")) for tid, e, a, p in _ledger(root) if tid == t["ticket_id"]]
    assert ("executed", None) in ev and ("outcome", "verified") in ev                    # the `core.act receipt` path
    assert json.loads((root / "outputs" / "act" / "mcp_queue.json").read_text(encoding="utf-8")) == []


def test_live_click_that_fails_is_marked_failed_and_leaves_the_queue(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    _live(monkeypatch, FakeClaude(reply={"ok": False, "tool": "ads_update_entity", "response": "no permission"}, status="ACTIVE"))
    t = controls.create(root, {"level": "campaign", "entity_id": "111", "action": "pause"})
    controls.wait(t["ticket_id"], 30)
    done = controls.controls(root)[0]
    assert done["status"] == "failed" and "no permission" in done["result"] and "Meta shows ACTIVE" in done["result"]
    assert json.loads((root / "outputs" / "act" / "mcp_queue.json").read_text(encoding="utf-8")) == []
    assert "executed" not in [e for tid, e, a, p in _ledger(root) if tid == t["ticket_id"]]


def test_check_connection_is_one_read(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    (root / "connections.yaml").write_text("meta:\n  route: mcp\n  account_id: act_9\n", encoding="utf-8")
    fake = FakeClaude(status="ACTIVE")
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: "claude")
    monkeypatch.setattr(mcp_runner.subprocess, "run", fake)
    r = controls.check(root)
    assert r["connected"] and r["campaign_id"] == "111" and r["live"]["effective_status"] == "ACTIVE"
    assert len(fake.calls) == 1 and "ads_get_ad_entities" in fake.calls[0][0][fake.calls[0][0].index("--allowedTools") + 1]
    assert controls.ads(root)["check"]["connected"]


# ------------------------------------------------------------------ Refresh data: a read-only Meta pull, then the sync

PLAN_ITEMS = [
    {"item": "account_daily", "tool": "ads_get_ad_entities", "window": ["2026-11-01", "2026-11-27"],
     "args": {"ad_account_id": "9", "level": "ad_account", "time_increment": "1",
              "time_range": json.dumps({"since": "2026-11-01", "until": "2026-11-27"}), "fields": ["amount_spent"]}},
    {"item": "activity_log", "tool": "ads_account_get_activity_logs", "window": ["2026-11-26", "2026-11-28"],
     "args": {"ad_account_id": "9", "start_time": "2026-11-26T00:00:00+05:30", "limit": 1000}},
]


def test_the_pull_session_may_only_read():
    argv = mcp_runner.pull_argv("claude", PLAN_ITEMS)
    allowed = argv[argv.index("--allowedTools") + 1:argv.index("--permission-mode")]
    assert allowed == ["mcp__claude_ai_Meta_MCP__ads_account_get_activity_logs", "mcp__claude_ai_Meta_MCP__ads_get_ad_entities"]
    joined = " ".join(argv[3:])
    for bad in ("update", "activate", "create", "delete", "duplicate", "Bash", "Write", "Edit"):
        assert bad not in joined.replace(mcp_runner.pull_prompt(PLAN_ITEMS), "")
    assert argv[argv.index("--tools") + 1] == "ToolSearch" and argv[argv.index("--model") + 1] == "claude-sonnet-5-5"
    with pytest.raises(mcp_runner.Refused):
        mcp_runner.pull_argv("claude", [{**PLAN_ITEMS[0], "tool": "ads_update_entity"}])


def _stream(items, results):
    lines = [{"type": "system", "subtype": "init"}]
    for n, (it, text) in enumerate(zip(items, results)):
        lines.append({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"u{n}",
                      "name": mcp_runner.PREFIX + it["tool"], "input": {**it["args"], "client_conversation_id": "x" * 20}}]}})
        lines.append({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": f"u{n}",
                      "content": [{"type": "text", "text": text}]}]}})
    lines.append({"type": "result", "is_error": False, "result": '{"ok": true, "calls": 2}', "permission_denials": [],
                  "total_cost_usd": 0.12})
    return "\n".join(json.dumps(x) for x in lines)


def test_pull_takes_each_result_from_the_stream_as_returned(monkeypatch):
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: "claude")
    texts = [json.dumps({"ad_entities": [{"date_start": "2026-11-27", "amount_spent": "1000.5"}]}), json.dumps({"result": []})]
    run = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, stdout=_stream(PLAN_ITEMS, texts), stderr="")
    r = mcp_runner.run_pull(PLAN_ITEMS, run=run)
    assert r["ok"] and [x["item"] for x in r["results"]] == ["account_daily", "activity_log"]
    assert r["results"][0]["text"] == texts[0] and r["cost_usd"] == 0.12


def _fake_sync(calls):
    def sync(root, plan_only=False, no_fetch=False, **k):
        calls.append("plan" if plan_only else "local" if no_fetch else "incremental")
        if plan_only:
            p = root / "outputs" / "sync"
            p.mkdir(parents=True, exist_ok=True)
            (p / "meta_mcp_plan.json").write_text(json.dumps({"items": PLAN_ITEMS}), encoding="utf-8")
            return {}
        return {"loaded": {"meta": 12}, "waiting_on_owner": []}
    return sync


def test_refresh_pulls_through_the_one_engine(tmp_path, monkeypatch):
    """The Refresh button no longer runs the full plan and sync: it asks core/alwayson/autosync for today and
    yesterday only, and shows the engine's message and timings."""
    root = _brand(tmp_path)
    monkeypatch.setattr(controls, "REFRESH", dict(controls.REFRESH, state="idle"))
    from core.alwayson import autosync
    calls = []

    def fake_run(root_, mode, progress=None, runner=None, **k):
        calls.append(mode)
        progress("Claude is reading 6 things from Meta (read only)…", "meta")
        return {"mode": mode, "seconds": 41.0, "timings": {"meta_pull": 30.1, "fold": 4.2}, "yesterday": True,
                "pull": {"ok": True, "calls": 6, "cost_usd": 0.1},
                "meta_store": {"state": "done", "message": "Pulled yesterday (2026-12-03) and today from Meta and the store."}}
    monkeypatch.setattr(autosync, "run", fake_run)

    class R:
        find_claude = staticmethod(lambda *a: "claude")
    st = controls.refresh(root, runner=R, wait=True)
    assert calls == ["quick"] and st["state"] == "done" and "yesterday" in st["message"]
    assert st["result"]["timings"]["meta_pull"] == 30.1 and st["pull"]["calls"] == 6
    st = controls.resync(root, runner=R, wait=True)
    assert calls == ["quick", "resync"]


def test_refresh_reports_a_failed_pull(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    monkeypatch.setattr(controls, "REFRESH", dict(controls.REFRESH, state="idle"))
    from core.alwayson import autosync
    monkeypatch.setattr(autosync, "run", lambda *a, **k: {"meta_store": {"state": "failed", "message": "Meta pull failed (timeout after 600s)."}})

    class R:
        find_claude = staticmethod(lambda *a: "claude")
    st = controls.refresh(root, runner=R, wait=True)
    assert st["state"] == "failed" and "timeout after 600s" in st["message"]


def test_rebuild_from_files_still_runs_the_local_rebuild(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    monkeypatch.setattr(controls, "REFRESH", dict(controls.REFRESH, state="idle"))
    calls = []
    import core.connect.sync as S
    monkeypatch.setattr(S, "sync", _fake_sync(calls))
    st = controls.refresh(root, local=True, wait=True)
    assert calls == ["local"] and st["state"] == "done"
    assert (root / "outputs" / "sync" / "refresh_log.jsonl").exists()


def _with_stray(stream: str, is_error: bool) -> str:
    lines = stream.splitlines()
    stray = [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "s1", "name": "Bash", "input": {"command": "dir"}}]}},
             {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "s1", "is_error": is_error,
                                                       "content": "No such tool available: Bash" if is_error else "ok"}]}}]
    return "\n".join(lines[:-1] + [json.dumps(x) for x in stray] + lines[-1:])


@pytest.mark.parametrize("is_error", [True, False])
def test_a_stray_tool_is_tolerated_only_when_it_did_not_run(monkeypatch, is_error):
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: "claude")
    texts = [json.dumps({"ad_entities": []}), json.dumps({"result": []})]
    out = _with_stray(_stream(PLAN_ITEMS, texts), is_error)
    r = mcp_runner.run_pull(PLAN_ITEMS, run=lambda argv, **kw: subprocess.CompletedProcess(argv, 0, stdout=out, stderr=""))
    if is_error:
        assert r["ok"] and r["refused_tools"] == ["Bash"] and len(r["results"]) == 2
    else:
        assert not r["ok"] and r["results"] == [] and "ran" in r["error"]
