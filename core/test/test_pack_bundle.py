"""The downloadable pack: what ships, what never ships, and the scan that stops a leaky build."""

from __future__ import annotations

import json

import duckdb

from core.memory.episodic_ledger import append_event
from core.memory.warehouse import connect, init_schema
from core.pack import bundle
from core.pack.decide import main as decide


def test_brand_files_that_never_ship():
    keep = lambda rel: bundle.keep_brand(rel, with_media=False)
    for rel in (".env", "inputs/simulated/order_lines.csv", "category_margins_test.csv", "inputs/category_margins_test_30_20.csv",
                "brand_brain/archive/09_old.md", "evals/ask_bench_24nov/Q01_agent.json", "inputs/source/export.xlsx",
                "outputs/agent/runs/r1/transcript.jsonl", "creative_library/media/assets/a.mp4", "meta/raw/001.json",
                "meta/scripts/probe.py", "notes.md"):
        assert not keep(rel), rel
    for rel in ("brand_brain/09_economics.md", "inputs/order_lines.csv", "meta/campaigns.csv", "outputs/report/index.html",
                "evals/golden.jsonl", "expert/inputs.jsonl", "warehouse.duckdb", ".env.example", "brand_theme.json"):
        assert keep(rel), rel
    assert bundle.keep_brand("creative_library/media/assets/a.png", with_media=True)


def test_cards_lose_private_sources():
    prac = bundle.clean_card({"id": "MB-EO-0001", "source": {"kind": "drive_library", "file": "D:" + "\\x\\course\\a.docx", "title": "t"}}, True)
    assert prac["source"] == {"kind": "practitioner_library"}
    fr = bundle.clean_card({"id": "MB-FR-0001", "source": {"kind": "founder", "title": "Someone, planning brief"}}, False)
    assert fr["source"]["title"] == "Pack author's rules"
    yt = bundle.clean_card({"id": "MB-BS-0001", "source": {"kind": "youtube", "url": "https://youtu.be/x", "file": "local"}}, False)
    assert "file" not in yt["source"] and yt["source"]["url"]


def test_scan_stops_keys_paths_and_names(tmp_path):
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "a.py").write_text("KEY = 'AIza" + "x" * 35 + "'\n", encoding="utf-8")
    (tmp_path / "core" / "b.md").write_text("see C:" + "\\Users\\someone\\file.csv\n", encoding="utf-8")  # split: this file ships too
    (tmp_path / "core" / "img.html").write_text('<img src="data:image/png;base64,EAA' + "A" * 60 + '">', encoding="utf-8")
    (tmp_path / "core" / "c.md").write_text("Built by Alex Example.\n", encoding="utf-8")
    (tmp_path / "clients" / "acme").mkdir(parents=True)
    (tmp_path / "clients" / "acme" / "log.csv").write_text("actor\nAlex Example\n", encoding="utf-8")
    hits = bundle.scan(tmp_path, ["Alex"], "acme")
    assert any("a.py: Google API key" in h for h in hits)
    assert any("b.md: local Windows path" in h for h in hits)
    assert any("c.md: personal name" in h for h in hits)
    assert not any("clients/acme" in h for h in hits)  # a brand's own exports may name its own people
    assert not any("img.html" in h for h in hits)  # image data is not a token


def test_owner_decisions_go_to_the_ledger(tmp_path):
    ws = tmp_path / "acme"
    (ws / "outputs" / "agent").mkdir(parents=True)
    (ws / "workspace.yaml").write_text("brand: acme\n", encoding="utf-8")
    (ws / "outputs" / "agent" / "agent_tickets.json").write_text(json.dumps([
        {"ticket_id": "T-2026-11-24-001", "action": "launch_test", "entity_name": "x", "validator": {"verdict": "PASS"}},
        {"ticket_id": "T-2026-11-24-002", "action": "scale", "entity_name": "y", "validator": {"verdict": "BLOCK"}}]), encoding="utf-8")
    con = connect(ws / "warehouse.duckdb")
    init_schema(con)
    append_event(con, ticket_id="T-2026-11-24-001", event_type="proposed", actor="agent", payload={})
    con.close()
    assert decide(["approve", str(ws), "T-2026-11-24-001", "--why", "yes"]) == 0
    assert decide(["approve", str(ws), "T-2026-11-24-002"]) == 1  # blocked proposals cannot be approved
    assert decide(["reject", str(ws), "T-2026-11-24-001"]) == 1  # a decision is final
    con = duckdb.connect(str(ws / "warehouse.duckdb"), read_only=True)
    rows = con.execute("SELECT event_type, CAST(payload AS VARCHAR) FROM decision_ledger ORDER BY seq").fetchall()
    con.close()
    assert [r[0] for r in rows] == ["proposed", "approved"] and json.loads(rows[1][1])["why"] == "yes"
    assert decide(["verify", str(ws)]) == 0
