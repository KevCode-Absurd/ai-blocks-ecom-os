"""Retrieval without fixed counts: the knee cut, hybrid search, card track records, creative lookalikes."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from core.engine.select import knee
from core.knowledge.card_retriever import Retriever, outcome_weight
from core.knowledge.creative_search import CreativeIndex


def test_knee_keeps_the_head_and_flat_lists_whole():
    assert knee([9.1, 8.7, 8.5, 3.2, 3.0, 2.9]) == 3
    assert knee([5, 5, 5, 5]) == 4
    assert knee([10, 1, 1, 1, 1]) == 1
    assert knee([]) == 0


def card(i, title, body, **kw):
    return {"id": f"MB-TS-{i:04d}", "title": title, "claim": title, "body": body, "skill": kw.get("skill", "decision-planner"),
            "topic": "t", "card_type": "rule", "applies_when": {"spend_tier": ["any"]}, "platform_era": "meta_2026",
            "authority_tier": 2, "source": {"title": "test"}}


CARDS = [card(1, "Kill a creative after 3x target CPA", "kill creative spend target cpa three times"),
         card(2, "Kill rule for new creatives", "kill new creative after enough spend"),
         card(3, "Plan festive budgets early", "festive season budget pre-season funding"),
         card(4, "Hook rate basics", "hook rate three seconds"),
         card(5, "Lookalike audiences", "lookalike audience seed size")]


def test_bm25_only_search_has_no_fixed_count_and_respects_k():
    r = Retriever(CARDS, {})
    hits = r.search("when to kill a new creative")
    assert hits and all(h["match"] == "strong" for h in hits)
    assert {h["id"] for h in hits} <= {"MB-TS-0001", "MB-TS-0002"}
    assert len(r.search("kill creative", k=1)) == 1


class FakeEmbedder:
    """Unit vectors from a tiny vocabulary, so meaning search can be tested offline."""
    VOCAB = ["kill", "creative", "festive", "budget", "hook", "lookalike", "sale", "season"]

    def embed(self, texts, task="RETRIEVAL_DOCUMENT"):
        m = np.array([[t.lower().count(w) for w in self.VOCAB] for t in texts], dtype=float) + 1e-9
        return m / np.linalg.norm(m, axis=1, keepdims=True)


def test_hybrid_marks_strong_and_possible_and_merges_duplicates():
    cards = CARDS + [card(6, "Kill a creative after 3x target CPA", "kill creative spend target cpa three times")]
    r = Retriever(cards, {}, embedder=FakeEmbedder())
    hits = r.search("kill creative", include_possible=True)
    ids = [h["id"] for h in hits]
    assert "MB-TS-0001" in ids and "MB-TS-0006" not in ids  # the duplicate is folded into the first
    assert any("MB-TS-0006" in h.get("same_as", []) for h in hits)
    assert r.stats()["search"].startswith("hybrid")


def test_track_record_moves_a_card_up():
    assert outcome_weight(None) == 1.0
    assert outcome_weight({"right": 8, "wrong": 0}) > 1.3 and outcome_weight({"right": 0, "wrong": 8}) < 0.7
    tie = [card(1, "Raise budget slowly", "raise budget slowly"), card(2, "Raise budget fast", "raise budget fast")]
    plain = Retriever(tie, {}).search("raise budget", k=2)
    favoured = Retriever(tie, {}, outcomes={plain[1]["id"]: {"right": 9, "wrong": 0}}).search("raise budget", k=2)
    assert favoured[0]["id"] == plain[1]["id"]


def test_card_outcomes_scores_a_scale_ticket_once(tmp_path, monkeypatch):
    from core.knowledge import card_outcomes as co
    from core.memory import warehouse
    from core.memory.episodic_ledger import append_event

    (tmp_path / "meta").mkdir()
    days = pd.date_range("2026-11-01", "2026-11-20")
    pd.DataFrame({"date_start": days.strftime("%Y-%m-%d"), "month": "2026-11", "campaign_id": "111",
                  "spend": 1000.0, "purchase_value": 5000.0}).to_csv(tmp_path / "meta/insights_campaign_daily.csv", index=False)
    con = warehouse.connect(tmp_path / "warehouse.duckdb")
    warehouse.init_schema(con)
    append_event(con, ticket_id="T-1", event_type="proposed", actor="test", skill="decision-planner",
                 payload={"action": "scale_budget", "level": "campaign", "entity_id": "111", "cards": ["MB-TS-0001"]})
    con.close()
    con = warehouse.connect(tmp_path / "warehouse.duckdb")
    con.execute("UPDATE decision_ledger SET created_at = '2026-11-05 10:00:00'")  # test fixture only: back-date it
    con.close()
    out = co.run(tmp_path)
    assert out["scored_now"] == 2                 # the 7- and 14-day windows are complete; 30 days is still waiting
    doc = json.loads((tmp_path / co.OUT).read_text(encoding="utf-8"))
    rec = doc["cards"]["MB-TS-0001"]
    assert rec["right"] == 1 and rec["wrong"] == 0      # one ticket, counted once, at its longest scored window
    assert rec["by_horizon"]["7"]["right"] == 1 and rec["by_horizon"]["30"]["right"] == 0
    assert doc["tickets"][0]["horizons"]["30"]["status"].startswith("waiting")
    assert doc["by_action"]["scale"]["14"]["right"] == 1
    assert co.run(tmp_path)["scored_now"] == 0  # never scored twice


def test_creative_lookalikes_rank_same_labels_first():
    def row(i, labels, beats, idx):
        return {"ad_id": str(i), "ad_name": f"ad {i}", "campaign_name": "c", "format": "video", "role": "prospecting",
                "first_month": "2026-01", "last_month": "2026-02", "media": [f"m{i}.mp4"], "labels": labels, "beats": beats,
                "text": {"summary": " ".join(labels.values())},
                "results": {"spend": 1000, "roas": 3, "purchases": 3, "index": idx, "value": 1000 * idx, "expected": 1000,
                            "hook_rate": 0.2, "hold_rate": 0.3, "cvr": 0.01, "est_gp": 0, "video_length_s": 12}}
    base = {"hook_type": "question", "talent": "model", "product": "chain"}
    rows = [row(1, base, ["hook", "product_reveal", "cta"], 1.6),
            row(2, base, ["hook", "product_reveal", "cta"], 1.4),
            row(3, {"hook_type": "founder", "talent": "founder", "product": "ring"}, ["story", "cta"], 0.7),
            row(4, {"hook_type": "founder", "talent": "founder", "product": "ring"}, ["story", "offer", "cta"], 0.8)]
    ix = CreativeIndex(rows, embedder=None)
    res = ix.similar(ad_id="1")
    assert res["lookalikes"][0]["ad_id"] == "2"
    assert res["group"]["ads"] == len(res["lookalikes"])
