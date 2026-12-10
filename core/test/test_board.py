"""The Agent Board (PRD 21, section 1): core/orchestrator/board.py, board_exec.py, feedback.py and the desk/board routes.

Synthetic brands in tmp folders only. No model is called (the classifier's runner is a stub), nothing is sent to Meta
(dry run is on and the meta executor never calls anything), no email or Slack."""

from __future__ import annotations

import json
import subprocess
from datetime import date

import pytest

from core.act import approvals, autonomy
from core.console import api
from core.memory.warehouse import connect, init_schema
from core.orchestrator import board, board_exec, feedback


@pytest.fixture(autouse=True)
def _sync_learning(monkeypatch):
    monkeypatch.setattr(feedback, "LEARN_IN_BACKGROUND", False)


@pytest.fixture()
def root(tmp_path):
    r = tmp_path / "brand-b"
    r.mkdir()
    return r


def _ticket(tid, action="pause", name="Weak prospecting", now=5000, after=0, **kw):
    t = {"ticket_id": tid, "level": "campaign", "entity_id": "C-100", "entity_name": name, "action": action,
         "override_allowed": True, "proposed_daily_budget": after, "current_daily_budget": now,
         "evidence": {"spend": 42000, "purchases": 3, "roas_window": 1.1, "breakeven_roas": 4.0},
         "why": "7-day ROAS 1.10 under break-even 4.00.", "gp_at_stake_per_month": 90000,
         "validator": {"verdict": "PASS", "checks": [{"rule": "R6 signal gate", "status": "PASS"}]}}
    t.update(kw)
    return t


@pytest.fixture()
def brand(tmp_path):
    """Three tickets waiting on the owner (one blocked), an empty decision ledger, dry run (Ads Manager mode read)."""
    r = tmp_path / "brand-m"
    (r / "outputs" / "act").mkdir(parents=True)
    tickets = [_ticket("T-1"), _ticket("T-2", "reduce", "Retargeting", 5000, 4000),
               _ticket("T-3", "scale", "Blocked one", 5000, 9000)]
    (r / "outputs" / "act" / "tickets.json").write_text(json.dumps(tickets), encoding="utf-8")
    routes = {"T-1": "ask_owner", "T-2": "ask_owner", "T-3": "blocked"}
    (r / "outputs" / "act" / "daily_run.json").write_text(json.dumps({
        "day": date.today().isoformat(), "dry_run": True,
        "tickets": [{"ticket_id": t, "route": rt, "why": "set to ask every time"} for t, rt in routes.items()]}),
        encoding="utf-8")
    con = connect(r / "warehouse.duckdb")
    init_schema(con)
    con.close()
    return r


def _ledger(root, tid):
    con = api._ro(root)
    try:
        return con.execute("SELECT event_type, actor, CAST(payload AS VARCHAR) FROM decision_ledger WHERE ticket_id=? "
                           "ORDER BY seq", [tid]).fetchall()
    finally:
        con.close()


# ------------------------------------------------------------------ the store

def test_post_writes_board_and_events_and_dedupes(root):
    c = board.post_card(root, agent="seo", kind="seo_fix", title="Fix the title tags", why="12 pages share one title",
                        module="seo", money_at_stake=1200, dedupe_key="seo:titles")
    assert c["stage"] == "proposed" and c["id"].startswith("C-") and c["version"] == 1
    assert (root / "outputs" / "board" / "board.json").exists()
    ev = [json.loads(x) for x in (root / "outputs" / "board" / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert ev[0]["type"] == "posted" and ev[0]["card_id"] == c["id"]
    same = board.post_card(root, agent="seo", kind="seo_fix", title="Fix the title tags", why="12 pages share one title",
                           module="seo", money_at_stake=1200, dedupe_key="seo:titles")
    assert same["id"] == c["id"] and same["deduped"] and same["version"] == 1
    rev = board.post_card(root, agent="seo", kind="seo_fix", title="Fix the title tags", why="14 pages now",
                          module="seo", money_at_stake=1200, dedupe_key="seo:titles")
    assert rev["id"] == c["id"] and rev["version"] == 2 and rev["versions"][0]["why"] == "12 pages share one title"
    assert len(board.list_cards(root)) == 1 and board.list_cards(root, "proposed")[0]["why"] == "14 pages now"
    t = board.post_card(root, agent="meta_ads", kind="meta_action", title="Pause X", ticket_id="T-9")
    assert t["dedupe_key"] == "ticket:T-9" and board.find_card(root, ticket_id="T-9")["id"] == t["id"]
    with pytest.raises(ValueError):
        board.post_card(root, agent="", kind="x", title="t")
    with pytest.raises(ValueError):
        board.list_cards(root, "nowhere")


def test_level_default_assist_and_set(root):
    assert board.get_level(root) == "assist"
    r = board.set_level(root, "manual", "owner")
    assert r["level"] == "manual" and board.get_level(root) == "manual"
    with pytest.raises(ValueError):
        board.set_level(root, "yolo", "owner")


# ------------------------------------------------------------------ moves and executors

def test_handoff_executor_never_claims_done(root):
    c = board.post_card(root, agent="seo", kind="seo_fix", title="Fix the title tags")
    out = board.move_card(root, c["id"], "approved", by="owner")
    assert out["stage"] == "executing"
    assert "Handed to SEO & AEO. Not done yet" in out["result"]["text"]
    assert any(l["href"] == "#seo-audit" for l in out["links"])
    rec = json.loads((root / "outputs" / "board" / "handoffs" / "seo.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert rec["card_id"] == c["id"] and rec["status"] == "handed_over"
    done = board.move_card(root, c["id"], "done", by="owner")
    assert done["stage"] == "done"
    with pytest.raises(ValueError):
        board.move_card(root, c["id"], "proposed", by="owner")       # done is final


def test_creative_brief_becomes_a_studio_job(root):
    c = board.post_card(root, agent="creative_lab", kind="creative_brief", title="3 new reels on gifting")
    out = board.move_card(root, c["id"], "approved", by="owner")
    jobs = json.loads((root / "outputs" / "creative_studio" / "board_jobs.json").read_text(encoding="utf-8"))
    assert jobs[0]["card_id"] == c["id"] and jobs[0]["status"] == "queued"
    assert out["stage"] == "executing" and "Not made yet" in out["result"]["text"]


def test_failed_executor_goes_back_to_approved(root, monkeypatch):
    monkeypatch.setitem(board.EXECUTORS, "seo_fix", lambda r, c: {"ok": False, "result": "the SEO desk is off"})
    c = board.post_card(root, agent="seo", kind="seo_fix", title="Fix")
    out = board.move_card(root, c["id"], "approved", by="owner")
    assert out["stage"] == "approved" and out["error"] == "the SEO desk is off"


def test_register_executor(root):
    seen = []
    board.register_executor("custom_kind", lambda r, c: seen.append(c["id"]) or {"ok": True, "result": "made it"})
    try:
        c = board.post_card(root, agent="x", kind="custom_kind", title="Do it")
        out = board.move_card(root, c["id"], "approved", by="owner")
        assert seen == [c["id"]] and out["stage"] == "done" and out["result"]["text"] == "made it"
    finally:
        board.EXECUTORS.pop("custom_kind", None)


def test_reject_needs_a_reason_and_teaches_a_general_rule(root):
    c = board.post_card(root, agent="meta_ads", kind="meta_insight", title="Pause the new reel", payload={"entity": "Reel 7"})
    with pytest.raises(ValueError, match="say why"):
        board.move_card(root, c["id"], "rejected", by="owner")
    out = board.move_card(root, c["id"], "rejected", by="owner", note="We never pause an ad in its first 3 days.")
    rej = out["rejection"]
    assert out["stage"] == "rejected" and rej["status"] == "done" and rej["scope"] == "general" and rej["via"] == "keywords"
    md = (root / "memory" / "agents" / "meta_ads.md").read_text(encoding="utf-8")
    assert "## Rules" in md and "first 3 days" in md.split("## Cases")[0]
    assert feedback.rules_for(root, "meta_ads")
    nxt = board.post_card(root, agent="meta_ads", kind="meta_insight", title="Another idea")
    assert nxt["memory"]["rules"] and nxt["memory"]["file"] == "memory/agents/meta_ads.md"


def test_specific_rejection_goes_to_brand_memory(root):
    c = board.post_card(root, agent="meta_ads", kind="meta_insight", title="Cut budget on Diwali sale",
                        payload={"entity": "Diwali sale", "entity_id": "C-555"})
    out = board.move_card(root, c["id"], "rejected", by="owner", note="This campaign has a sale on this week.")
    rej = out["rejection"]
    assert rej["scope"] == "specific" and rej["entity"] == "Diwali sale"
    md = (root / "memory" / "agents" / "meta_ads.md").read_text(encoding="utf-8")
    assert "Diwali sale" in md.split("## Cases")[1]
    assert rej["stored"].get("fact") or rej["stored"].get("brand_memory_error") is None
    later = board.post_card(root, agent="meta_ads", kind="meta_insight", title="Again", payload={"entity": "Diwali sale"})
    assert "Diwali sale" in (later["memory"]["case"] or "")


def test_classifier_uses_claude_json_and_falls_back(root):
    card = {"id": "C-1", "agent": "meta_ads", "kind": "meta_insight", "title": "Scale X", "payload": {"entity": "X"}}
    calls = []

    def good(argv, **kw):
        calls.append(argv)
        out = {"result": "", "structured_output": {"scope": "general", "rule": "Never scale during a sale.", "entity": ""}}
        return subprocess.CompletedProcess(argv, 0, json.dumps(out), "")

    r = feedback.classify(root, card, "not during sales", runner=good)
    assert r == {"scope": "general", "rule": "Never scale during a sale.", "entity": "", "via": "claude:haiku"}
    argv = calls[0]
    assert "--model" in argv and argv[argv.index("--model") + 1] == "haiku" and "--json-schema" in argv

    def bad(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, json.dumps({"result": "sure! it is general"}), "")

    r = feedback.classify(root, card, "We never scale on weekends", runner=bad)
    assert r["via"] == "keywords" and r["scope"] == "general" and "JSON" in r["error"]

    def boom(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 1)

    r = feedback.classify(root, card, "this one is already paused", runner=boom)
    assert r["via"] == "keywords" and r["scope"] == "specific" and r["entity"] == "X"
    r = feedback.classify(root, card, "We never do that")            # AI off in tests: keywords, no runner
    assert r["via"] == "keywords" and "AI is off" in r["error"]


def test_learn_logs_the_claude_result_on_the_card(root, monkeypatch):
    def good(argv, **kw):
        out = {"structured_output": {"scope": "specific", "rule": "Reel 7 is the founder's favourite.", "entity": "Reel 7"}}
        return subprocess.CompletedProcess(argv, 0, json.dumps(out), "")
    c = board.post_card(root, agent="meta_ads", kind="meta_insight", title="Pause Reel 7", payload={"entity": "Reel 7"})
    board.move_card(root, c["id"], "rejected", by="ledger:email", note="keep it")    # from email: sorted later
    assert board.get_card(root, c["id"])["rejection"]["status"] == "pending"
    assert feedback.process_pending(root, runner=good, min_age_s=0) == 1
    rej = board.get_card(root, c["id"])["rejection"]
    assert rej["via"] == "claude:haiku" and rej["scope"] == "specific" and rej["entity"] == "Reel 7"
    assert any(h["type"] == "learned" for h in board.get_card(root, c["id"])["history"])


def test_comment_goes_to_the_agent_inbox(root):
    c = board.post_card(root, agent="seo", kind="seo_fix", title="Fix")
    out = board.comment(root, c["id"], by="owner", text="Do the product pages first")
    assert out["comments"][0]["text"] == "Do the product pages first"
    assert feedback.inbox_for(root, "seo")[0]["card_id"] == c["id"]
    with pytest.raises(ValueError):
        board.comment(root, c["id"], by="owner", text="  ")


# ------------------------------------------------------------------ the level

def test_level_gating_for_non_meta_cards(root):
    a = board.post_card(root, agent="seo", kind="seo_fix", title="Fix titles")
    launch = board.post_card(root, agent="plan_next", kind="launch_blueprint", title="Scale winner")
    board.set_level(root, "manual", "owner")
    assert board_exec.run_level(root)["approved"] == []
    board.set_level(root, "assist", "owner")
    r = board_exec.run_level(root)
    assert r["approved"] == [] and "no autonomy setting" in board.get_card(root, a["id"])["auto_wait"]
    board.set_level(root, "auto", "owner")
    r = board_exec.run_level(root)
    assert r["approved"] == [a["id"]]
    got = board.get_card(root, a["id"])
    assert got["stage"] == "executing" and got["approved_by"] == board.AUTO_ACTOR
    assert board.get_card(root, launch["id"])["stage"] == "proposed"
    assert "launches always wait" in board.get_card(root, launch["id"])["auto_wait"]


# ------------------------------------------------------------------ Meta tickets and the decision ledger

def test_sync_mirrors_tickets_and_approve_goes_through_decide(brand):
    r = board_exec.sync_meta(brand)
    assert r["tickets"] == 3 and r["posted"] == 3
    again = board_exec.sync_meta(brand)
    assert again["posted"] == 0 and len(board.list_cards(brand)) == 3
    c1 = board.find_card(brand, ticket_id="T-1")
    assert c1["kind"] == "meta_action" and c1["money_at_stake"] == 90000 and c1["payload"]["checks"]
    out = board.move_card(brand, c1["id"], "approved", by="owner@brand.test")
    assert out["stage"] == "executing" and "Dry run is on" in out["result"]["text"]
    rows = _ledger(brand, "T-1")
    assert [r[0] for r in rows] == ["approved"] and rows[0][1] == "owner@brand.test"
    with pytest.raises(ValueError):          # a ledger decision cannot be taken back from the board
        board.move_card(brand, c1["id"], "proposed", by="owner")


def test_budget_edit_reaches_the_ledger(brand):
    board_exec.sync_meta(brand)
    c2 = board.find_card(brand, ticket_id="T-2")
    assert c2["payload"]["editable_budget"]
    board.move_card(brand, c2["id"], "approved", by="owner", edit={"proposed_daily_budget": 4500})
    pl = json.loads(_ledger(brand, "T-2")[0][2])
    assert json.dumps(pl).find("4500") >= 0


def test_reject_and_blocked_through_the_ledger(brand):
    board_exec.sync_meta(brand)
    c1 = board.find_card(brand, ticket_id="T-1")
    with pytest.raises(ValueError):
        board.move_card(brand, c1["id"], "rejected", by="owner")
    board.move_card(brand, c1["id"], "rejected", by="owner", note="This campaign is in its sale week.")
    rows = _ledger(brand, "T-1")
    assert rows[0][0] == "rejected" and "sale week" in rows[0][2]
    c3 = board.find_card(brand, ticket_id="T-3")
    assert c3["payload"]["blocked"]
    with pytest.raises(ValueError, match="BLOCKED"):
        board.move_card(brand, c3["id"], "approved", by="owner")
    assert _ledger(brand, "T-3") == [] and board.get_card(brand, c3["id"])["stage"] == "proposed"


def test_a_decision_by_email_moves_the_card(brand):
    board_exec.sync_meta(brand)
    con = connect(brand / "warehouse.duckdb")
    try:
        r = approvals.record(con, "T-1", "approved", "owner@brand.test", "email", "", root=brand)
    finally:
        con.close()
    assert r["ok"]
    c1 = board.find_card(brand, ticket_id="T-1")
    assert c1["stage"] == "executing" and c1["approved_by"] == "ledger:owner@brand.test"
    assert [x[0] for x in _ledger(brand, "T-1")] == ["approved"]      # the hook never writes a second decision


def test_hook_does_nothing_without_a_board(brand):
    con = connect(brand / "warehouse.duckdb")
    try:
        assert approvals.record(con, "T-1", "approved", "owner", "email", "", root=brand)["ok"]
    finally:
        con.close()
    assert not (brand / "outputs" / "board" / "board.json").exists()
    board_exec.sync_meta(brand)                     # the next tick catches up from the ledger
    assert board.find_card(brand, ticket_id="T-1")["stage"] == "executing"


def test_dry_run_plan_finishes_the_card(brand):
    board_exec.sync_meta(brand)
    c1 = board.find_card(brand, ticket_id="T-1")
    board.move_card(brand, c1["id"], "approved", by="owner")
    d = brand / "outputs" / "act" / "dry_run"
    d.mkdir(parents=True)
    (d / "T-1.json").write_text("{}", encoding="utf-8")
    assert board_exec.sync_executing(brand)["done"] == 1
    out = board.get_card(brand, c1["id"])
    assert out["stage"] == "done" and "nothing was sent" in out["result"]["text"]


def test_assist_approves_only_what_the_dial_allows(brand):
    board_exec.sync_meta(brand)
    board.set_level(brand, "assist", "owner")
    r = board_exec.run_level(brand)                 # new brand: control mode view only
    assert r["approved"] == []
    assert "view only" in board.find_card(brand, ticket_id="T-2")["auto_wait"]
    con = connect(brand / "warehouse.duckdb")
    try:
        autonomy.set_control_mode(con, "approve", by="owner")
        autonomy.set_mode(con, "budget", "auto", by="owner")
    finally:
        con.close()
    r = board_exec.run_level(brand)
    c2 = board.find_card(brand, ticket_id="T-2")      # -20%: within the limit
    assert r["approved"] == [c2["id"]] and c2["stage"] == "executing"
    assert _ledger(brand, "T-2")[0][:2] == ("approved", board.AUTO_ACTOR)
    assert board.find_card(brand, ticket_id="T-1")["stage"] == "proposed"     # pause is still "ask"
    assert board.find_card(brand, ticket_id="T-3")["stage"] == "proposed"     # blocked


def test_stale_ticket_expires_without_learning(brand):
    board_exec.sync_meta(brand)
    run = json.loads((brand / "outputs" / "act" / "daily_run.json").read_text(encoding="utf-8"))
    run["tickets"] = run["tickets"][1:]
    (brand / "outputs" / "act" / "daily_run.json").write_text(json.dumps(run), encoding="utf-8")
    board_exec.sync_meta(brand)
    c1 = board.find_card(brand, ticket_id="T-1")
    assert c1["stage"] == "rejected" and c1["rejection"]["status"] == "none"
    assert not (brand / "memory" / "agents" / "meta_ads.md").exists()


def test_tick_and_propose_summaries(brand):
    t = board.tick(brand)
    assert t["meta"]["ok"] and t["level"]["ok"] and board.view(brand)["last_tick"]["at"]
    p = board.propose(brand)
    assert set(p["sources"]) == {"meta_daily_run", "agent_os", "plan_next", "catalog_stock"}
    assert board.view(brand)["last_propose"]["at"]


# ------------------------------------------------------------------ routes

def test_routes(brand):
    from core.console import desk_routes
    desk_routes.load()
    get = desk_routes.GET["desk/board"]
    post = {k: v for k, v in desk_routes.POST.items() if k.startswith("desk/board/")}
    assert set(post) == {"desk/board/move", "desk/board/comment", "desk/board/level", "desk/board/tick", "desk/board/propose"}
    assert post["desk/board/level"]["role"] == "owner" and all(v["write"] for v in post.values())
    fn = lambda p: post[p]["fn"]       # noqa: E731
    v = get(brand, {}, {"by": "owner"}) if callable(get) else get["fn"](brand, {}, {"by": "owner"})
    assert v["cards"] == [] and not v["exists"] and v["level"] == "assist"
    assert not (brand / "outputs" / "board" / "board.json").exists()           # a GET only reads
    fn("desk/board/tick")(brand, {}, {"by": "owner"})
    v = (get if callable(get) else get["fn"])(brand, {}, {"by": "owner"})
    assert v["counts"]["proposed"] == 3
    c1 = board.find_card(brand, ticket_id="T-2")
    with pytest.raises(ValueError):
        fn("desk/board/move")(brand, {"card_id": c1["id"], "to": "approved", "edit": {"spend": 1}}, {"by": "owner"})
    with pytest.raises(ValueError):
        fn("desk/board/move")(brand, {"card_id": c1["id"], "to": "approved", "edit": {"proposed_daily_budget": -5}}, {"by": "owner"})
    r = fn("desk/board/move")(brand, {"card_id": c1["id"], "to": "approved"}, {"by": "editor@brand.test", "nomoney": True})
    assert r["card"]["stage"] == "executing" and r["card"]["money_at_stake"] is None
    assert "budget_now" not in r["card"]["payload"]
    r = fn("desk/board/comment")(brand, {"card_id": c1["id"], "text": "thanks"}, {"by": "owner"})
    assert r["card"]["comments"][-1]["by"] == "owner"
    r = fn("desk/board/level")(brand, {"level": "manual"}, {"by": "owner"})
    assert r["level"] == "manual" and "tick" in r
    nm = (get if callable(get) else get["fn"])(brand, {}, {"nomoney": True})
    assert all(c["money_at_stake"] is None for c in nm["cards"])


# ------------------------------------------------------------------ Agent OS and the worker

def test_agent_os_get_only_reads_and_feedback_goes_through_the_board(brand):
    from core.orchestrator import agent_os
    ov = agent_os.get_overview(brand)
    assert ov["loop"]["never_run"] and not (brand / "outputs" / "agents_os" / "daily_loop.json").exists()
    loop = agent_os.run_orchestrator_cycle(brand)
    tick_actions = [a for a in loop["prioritized_actions"] if a.get("source") == "ticket"]
    assert tick_actions, "daily-run tickets show in the specialists' list"
    r = agent_os.record_feedback(brand, {"kind": "decision", "action_id": "T-1", "decision": "approved", "by": "owner"})
    assert r["card"]["stage"] == "executing" and [x[0] for x in _ledger(brand, "T-1")] == ["approved"]
    with pytest.raises(ValueError):
        agent_os.record_feedback(brand, {"kind": "decision", "action_id": "T-2", "decision": "rejected"})   # no reason
    ov = agent_os.get_overview(brand)
    assert ov["board"]["meta_ads"]["executing"] == 1


def test_worker_has_board_jobs():
    from core.alwayson import worker
    assert worker.HANDLERS["job:board"] is worker.h_board and worker.HANDLERS["job:board_propose"] is worker.h_board


def test_plan_next_only_posts_grounded_blueprints(root):
    from core.console import plan_next
    with pytest.raises(ValueError, match="missing account numbers"):
        plan_next.post_blueprint(root, {"id": "bp-gap-test", "title": "Test", "grounded": False, "missing": ["age group"]})
    c = plan_next.post_blueprint(root, {"id": "bp-scale-winner", "title": "Scale Reels", "grounded": True,
                                        "weekly_upside": 12000, "daily_budget": 3000, "launch_payload": {"title": "x"}})
    assert c["kind"] == "launch_blueprint" and c["money_at_stake"] == 12000 and c["payload"]["money_unit"] == "a week"
    out = board.move_card(root, c["id"], "approved", by="owner")
    assert out["stage"] == "executing" and "Launch Studio" in out["result"]["text"]
