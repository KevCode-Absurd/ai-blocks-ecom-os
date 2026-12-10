"""Every proposal and message explains itself the same way (core/orchestrator/explain.py, 10 Dec)."""
import json

import pytest

from core.act import notify
from core.orchestrator import board, explain

LOSING = {"ticket_id": "T-1", "action": "pause", "entity_name": "Prospecting", "level": "campaign", "confidence": "high",
          "gp_at_stake_per_month": 78981, "revenue_at_stake_per_month": 459672,
          "evidence": {"roas_window": 1.56, "breakeven_roas": 5.82, "spend": 21000, "purchases": 6, "window_days": 7}}


def test_a_ticket_explains_why_numbers_pros_cons_confidence_and_outcomes():
    ex = notify.card(LOSING)["explain"]
    assert "1.56" in ex["summary"] and "5.82" in ex["summary"]
    assert ex["evidence"] and ex["steps"] and ex["pros"] and ex["cons"]
    assert ex["confidence"]["score"] == 8 and "21,000" in ex["confidence"]["why"]
    assert "78,981" in ex["outcomes"]["profit"] and "4,59,672" in ex["outcomes"]["revenue"] or "459,672" in ex["outcomes"]["revenue"]
    assert ex["outcomes"]["time_saved"] == ""                                 # not in the facts: never guessed
    assert "₹3,000 a day" in ex["if_nothing"] and ex["undo"] and "Prospecting" in ex["touches"]


def test_slack_and_email_cards_carry_the_whole_explanation():
    c = notify.card(LOSING)
    body = notify.slack(c, "C1")["blocks"][0]["text"]["text"]
    for part in ("*The numbers behind it*", "*Pros and cons*", "*How sure we are*", "*What it should do*", "*Undo*"):
        assert part in body
    mail = notify.email_batch([c], "Brand", "B1", "s" * 32)["body"]
    assert "PROS AND CONS" in mail and "HOW SURE WE ARE" in mail and "8/10" in mail


def test_confidence_reads_words_fractions_and_scores():
    assert explain.confidence("high")["score"] == 8
    assert explain.confidence(0.65)["score"] == 6.5
    assert explain.confidence(3)["label"].startswith("Low")
    assert explain.confidence(None)["score"] is None


def test_empty_sections_are_left_out():
    ex = explain.blank()
    ex["headline"], ex["summary"] = "Hide 2 sold-out products", "They are sold out but still advertised."
    lines = explain.text_lines(ex)
    assert lines == ["Hide 2 sold-out products", "", "They are sold out but still advertised."]
    assert "Pros" not in explain.html_block(ex)


def test_an_agents_own_explanation_wins_and_gaps_are_filled():
    base = explain.from_card({"title": "Make 3 Rakhi ads", "why": "Rakhi is in 3 weeks", "kind": "creative_brief",
                              "money_at_stake": 12000, "confidence": "medium", "payload": {}})
    m = explain.merge(base, {"pros": ["Seasonal demand"], "outcomes": {"time_saved": "Saves 2 hours"}})
    assert m["pros"] == ["Seasonal demand"] and m["cons"] == base["cons"]
    assert m["outcomes"]["time_saved"] == "Saves 2 hours" and "12,000" in m["outcomes"]["revenue"]


@pytest.fixture
def root(tmp_path):
    (tmp_path / "outputs").mkdir()
    return tmp_path


def test_every_board_card_gets_an_explanation_and_money_is_hidden_when_it_must_be(root):
    c = board.post_card(root, agent="store_commerce", kind="stock_visibility", title="Hide 2 sold-out products",
                        why="Sold out, still advertised. ₹4,200 spent on them in 7 days.", money_at_stake=4200,
                        confidence="high", payload={"action": "hide", "money_unit": "7 days of spend"})
    assert c["explain"]["steps"] and c["explain"]["cons"] and "4,200" in c["explain"]["outcomes"]["profit"]
    v = board.view(root, money=False)["cards"][0]["explain"]
    assert v["outcomes"]["profit"] == "" and "₹" not in json.dumps(v, ensure_ascii=False)


def test_the_writer_keeps_the_rules_version_when_a_number_is_invented(root):
    draft = notify.card(LOSING)["explain"]
    items = [{"id": "a", "draft": draft, "facts": {"spend": 21000}}, {"id": "b", "draft": draft, "facts": {}}]

    def caller(system, prompt):
        return json.dumps({"items": [
            {"id": "a", "headline": "Pause Prospecting", "summary": "It brings back 1.56 for every ₹1; you need 5.82.",
             "pros": ["Stops the loss"], "cons": ["It might recover"]},
            {"id": "b", "headline": "Pause it", "summary": "This will add ₹9,99,999 a month."}]})
    out = explain.write(root, items, caller=caller)
    assert out["a"]["written_by"] == "injected" and out["a"]["pros"] == ["Stops the loss"]
    assert out["a"]["undo"] == draft["undo"]                                   # the undo is never the model's
    assert out["b"]["written_by"] == "rules"
