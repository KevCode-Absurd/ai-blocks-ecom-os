"""Every job run builds on what came before (core/orchestrator/job_memory.py): working memory, the owner's decisions of
the last 7 days and the top of this job's last brief go into the job prompt, inside a budget, failing soft."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from core.memory import warehouse
from core.memory.episodic_ledger import append_event
from core.orchestrator import job_memory as jm

NOW = datetime(2026, 12, 3, 9, 0)


def brand(tmp_path: Path) -> Path:
    con = warehouse.connect(tmp_path / "warehouse.duckdb")
    warehouse.init_schema(con)
    append_event(con, ticket_id="T-1", event_type="proposed", actor="deep-agent",
                 payload={"action": "scale", "entity_id": "120211", "entity_name": "Prospecting Broad"})
    append_event(con, ticket_id="T-1", event_type="rejected", actor="owner",
                 payload={"why": "no raises during the sale week"})
    append_event(con, ticket_id="T-2", event_type="proposed", actor="deep-agent",
                 payload={"action": "pause", "entity_id": "120299", "entity_name": "Retargeting"})
    append_event(con, ticket_id="T-2", event_type="approved", actor="owner", payload={"why": "agreed"})
    append_event(con, ticket_id="T-3", event_type="approved", actor="autonomy", payload={"kind": "auto_approved"})
    con.execute("UPDATE decision_ledger SET created_at = ?", [NOW - timedelta(days=1)])   # test clock only
    append_event(con, ticket_id="T-0", event_type="rejected", actor="owner", payload={"why": "too old to show"})
    con.execute("UPDATE decision_ledger SET created_at = ? WHERE ticket_id = 'T-0'", [NOW - timedelta(days=12)])
    con.close()
    return tmp_path


def write_run(root: Path, name: str, brief: str | None) -> None:
    d = root / "outputs" / "agent" / "runs" / name
    d.mkdir(parents=True)
    if brief is not None:
        (d / "brief.md").write_text(brief, encoding="utf-8")


def fake_memory(seen: list):
    def fn(root, entities=None, situation="", budget_chars=0):
        seen.append({"entities": entities, "situation": situation, "budget": budget_chars})
        return "## Core memory\nNever scale on Fridays.\n\n## Similar past episodes\n- 26 Nov: paused, recovered by 29 Nov"
    return fn


def test_decisions_last_7_days_owner_only_with_reasons(tmp_path):
    lines = jm.recent_decisions(brand(tmp_path) / "warehouse.duckdb", NOW)
    assert lines == ["- 2026-12-02 approved T-2 (pause on Retargeting) by owner: agreed",
                     "- 2026-12-02 rejected T-1 (scale on Prospecting Broad) by owner: no raises during the sale week"]


def test_block_has_memory_decisions_and_this_jobs_last_brief(tmp_path):
    root = brand(tmp_path)
    write_run(root, "weekly_review-20261123T060000Z", "# Old weekly\n\nOlder brief.")
    write_run(root, "weekly_review-20261130T060000Z", "# Weekly 30 Nov\n\nRaise Prospecting by 15%.\n\n" + "x" * 5000)
    write_run(root, "daily_check-20261202T060000Z", "# Daily 2 Dec\n\nA daily brief.")
    seen = []
    text, stats = jm.job_memory(root, "weekly_review", "Every Monday.", "weekly_review-20261207T060000Z", now=NOW,
                                memory_fn=fake_memory(seen))
    assert text.startswith("## What you remember")
    assert "Never scale on Fridays." in text and "recovered by 29 Nov" in text
    assert "no raises during the sale week" in text and "too old to show" not in text and "T-3" not in text
    assert "Raise Prospecting by 15%." in text and "A daily brief" not in text and "Older brief" not in text
    assert '<data source="previous_brief:outputs/agent/runs/weekly_review-20261130T060000Z/brief.md">' in text
    assert "more characters in the full brief" in text                 # capped near 3,000 characters
    assert seen == [{"entities": ["120299", "120211"], "situation": "weekly_review: Every Monday.",
                     "budget": jm.MEMORY_CHARS}]
    assert stats["brief_source"].endswith("weekly_review-20261130T060000Z/brief.md") and stats["decisions"] == 2
    assert stats["chars"]["previous_brief"] <= jm.BRIEF_CHARS + 80 and stats["chars"]["working_memory"] > 0
    assert stats["chars"]["total"] == len(text) and stats["errors"] == []
    assert len(text) < jm.MEMORY_CHARS + jm.DECISIONS_CHARS + jm.BRIEF_CHARS + 1500


def test_brief_falls_back_to_shared_brief_then_outbox(tmp_path):
    root = brand(tmp_path)
    agent = root / "outputs" / "agent"
    write_run(root, "history_review-20261124T064213Z", None)            # older installs kept no copy per run
    (agent / "brief.md").write_text("# Shared brief from the history review", encoding="utf-8")
    assert jm.previous_brief(root, "history_review", "history_review-20261203T000000Z")[1] == "outputs/agent/brief.md"
    (agent / "outbox").mkdir()
    (agent / "outbox" / "20261202T060000Z.md").write_text(
        "# For the owner (daily_check, run daily_check-20261202T060000Z)\n\nSpend is on pace.", encoding="utf-8")
    text, where = jm.previous_brief(root, "daily_check", "daily_check-20261203T060000Z")
    assert "Spend is on pace." in text and where == "outputs/agent/outbox/20261202T060000Z.md"
    assert jm.previous_brief(root, "weekly_review") == ("", "")


def test_a_broken_memory_store_never_stops_the_job(tmp_path):
    root = brand(tmp_path)

    def broken(*a, **k):
        raise RuntimeError("memory.db is locked")
    text, stats = jm.job_memory(root, "daily_check", "Every morning.", now=NOW, memory_fn=broken)
    assert "no raises during the sale week" in text                    # the other parts still go in
    assert stats["errors"] and "memory.db is locked" in stats["errors"][0]
    assert "could not be read this run" in text
    (root / "warehouse.duckdb").write_bytes(b"not a database")       # a broken ledger too
    text, stats = jm.job_memory(root, "daily_check", now=NOW, memory_fn=fake_memory([]))
    assert "Never scale on Fridays." in text and len(stats["errors"]) == 2


def test_job_prompt_carries_the_block_once_and_records_it(tmp_path, monkeypatch):
    from core.runtime import agent
    from core.test.test_runtime import make_ctx

    ctx = make_ctx(tmp_path)
    calls = []

    def fake_job_memory(root, job, purpose="", run_id=""):
        calls.append(job)
        return "## What you remember\n\nthe owner said no to raises", {"chars": {"total": 44}, "errors": []}
    monkeypatch.setattr(jm, "job_memory", fake_job_memory)
    p1, p2 = agent.system_prompt(ctx), agent.system_prompt(ctx)
    assert "## What you remember" in p1 and p1 == p2 and calls == ["test_job"]   # built once per run
    assert ctx.manifest["memory"] == {"chars": {"total": 44}, "errors": []}


def test_virtual_paths_map_once(tmp_path):
    from core.runtime.subscription import Paths
    from core.test.test_runtime import make_ctx

    p = Paths(make_ctx(tmp_path))
    out = p.real("Write `/workspace/outputs/agent/brief.md`; read /agent/rules.md and outputs/agent/runs/x")
    assert f"`{p.ws.as_posix()}/outputs/agent/brief.md`" in out and f" {p.agent.as_posix()}/rules.md" in out
    assert "outputs/agent/runs/x" in out
    assert json.loads(json.dumps(out)) == out
