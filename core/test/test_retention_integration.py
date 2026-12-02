"""Retention desk wiring outside the desk itself (PRD-08 section 4.5): Copilot, Sources and the test log."""

from __future__ import annotations

import json
from pathlib import Path

from core.console import copilot, sources
from core.engine import experiment_log


def test_copilot_routes_email_sms_and_whatsapp_questions_to_the_retention_cards():
    assert copilot._detect_rag_desks("How do I fix my abandoned cart emails?")[0] == "retention"  # noqa: SLF001
    assert copilot._detect_rag_desks("Write a WhatsApp message for our sale") == ["retention"]  # noqa: SLF001
    assert copilot._detect_rag_desks("Is our Klaviyo welcome flow any good?") == ["retention"]  # noqa: SLF001
    assert copilot._detect_rag_desks("How do we get named in ChatGPT answers?") == ["seo_aeo"]  # noqa: SLF001
    assert copilot._screen_rag_desk("ret-flows") == "retention"  # noqa: SLF001
    assert copilot.PLAYBOOK_CARD_ID_RE.search("see [EM-FLW-0003]")


def test_copilot_retention_context_reads_saved_files_only(tmp_path: Path):
    root = tmp_path / "brand-x"
    root.mkdir()
    assert copilot._retention_context(root) == {}  # noqa: SLF001
    assert not (root / "outputs").exists()
    base = root / "outputs" / "retention_desk"
    (base / "platform").mkdir(parents=True)
    (base / "flows").mkdir()
    (base / "platform" / "klaviyo_snapshot.json").write_text(json.dumps(
        {"pulled_at": "2026-12-01T09:00:00", "flows": [{"name": "Welcome", "status": "live"},
                                                     {"name": "Winback", "status": "draft"}]}), encoding="utf-8")
    (base / "audit.json").write_text(json.dumps({"score": 62, "fixes": [{"label": "Add DMARC", "fix": "Publish a record",
                                                                        "cards": ["EM-DLV-0001"]}]}), encoding="utf-8")
    (base / "flows" / "f1.json").write_text(json.dumps({"id": "f1", "kind": "flow", "flow_key": "welcome",
                                                         "name": "Welcome series", "lint": {"ok": True}}), encoding="utf-8")
    (base / "push_log.jsonl").write_text(json.dumps({"platform": "klaviyo", "object_type": "flow", "object_id": "f1",
                                                     "at": "2026-12-01T10:00:00", "ok": True}) + "\n", encoding="utf-8")
    ctx = copilot._retention_context(root)  # noqa: SLF001
    assert ctx["klaviyo"]["live_flows"] == 1
    assert ctx["audit"]["score"] == 62 and ctx["audit"]["top_fixes"][0]["cards"] == ["EM-DLV-0001"]
    assert ctx["flows"][0]["flow_key"] == "welcome" and ctx["flows"][0]["checks_ok"] is True
    assert ctx["recent_pushes"][0]["platform"] == "klaviyo"
    assert "—" not in json.dumps(ctx)


def test_sources_lists_messaging_platforms_without_key_values(tmp_path: Path):
    root = tmp_path / "brand-x"
    root.mkdir()
    secret = "pk_live_should_never_show_123"
    (root / ".env").write_text(f"KLAVIYO_PRIVATE_API_KEY={secret}\n", encoding="utf-8")
    e = sources._messaging_entry(root)  # noqa: SLF001
    assert e["id"] == "messaging" and e["used"] is True
    assert {x["name"]: x["set"] for x in e["env"]}["KLAVIYO_PRIVATE_API_KEY"] is True
    assert [s["id"] for s in e["screens"]][:4] == ["ret-overview", "ret-email", "ret-flows", "ret-messages"]
    assert secret not in json.dumps(e)


def test_experiment_log_accepts_retention_tests():
    assert "retention" in experiment_log.DESKS
    assert experiment_log.DESK_NAV_HASH["retention"] == "#ret-flows"
    assert {"subject_line", "send_timing"} <= set(experiment_log.MUTATION_AXES)
    assert set(experiment_log.DESK_DEFAULT_AXES["retention"]) <= set(experiment_log.MUTATION_AXES)
