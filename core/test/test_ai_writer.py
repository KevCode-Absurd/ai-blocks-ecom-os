"""ai_writer: AI writes, the Brand Brain checks. No model is called: writer/checker are fakes."""

import json

from core.engine import ai_writer as aw

FACTS = {"products": [{"title": "Cold Brew Kit", "price": "Rs 1,290"}], "approved_offer": "none"}


def test_parse_json_reads_fenced_and_chatty_replies():
    assert aw.parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert aw.parse_json('Sure, here it is: {"a": {"b": "x}"}} thanks') == {"a": {"b": "x}"}}
    assert aw.parse_json("no json") is None


def test_hard_rules_flag_numbers_offers_claims_and_banned_words():
    texts = {"a": "Only Rs 1,290 for the kit.", "b": "Save 30% off this week", "c": "Our certified kit",
             "d": "A superfood blend", "e": "Hi {{ first_name }}, 3 ways to use it", "f": "Hi [Name]"}
    issues = aw.check(texts, FACTS, banned_words=["superfood"])
    by = {(i["field"], i["kind"]) for i in issues}
    assert ("a", "claim") not in by                       # the price is a fact
    assert ("b", "claim") in by and ("c", "claim") in by and ("d", "voice") in by and ("f", "voice") in by
    assert not any(i["field"] == "e" for i in issues)     # small counts and merge tags are fine
    assert not aw.check({"b": "Save 30% off"}, {**FACTS, "approved_offer": {"text": "30% off"}}, offer_ok=True)


def test_write_checked_scrubs_em_dashes_and_reports_open_issues():
    draft = {"headline": "Cold brew " + chr(0x2014) + " ready by morning", "body": "Now 50% cheaper"}
    calls = []

    def writer(system, prompt):
        calls.append(prompt)
        return json.dumps(draft)
    res = aw.write_checked(".", job="t", brief="b", facts=FACTS, schema="{}", writer=writer,
                           checker=lambda s, p: '{"issues": []}')
    assert res["ok"] and chr(0x2014) not in res["data"]["headline"]
    assert [i["field"] for i in res["open_issues"]] == ["body"] and len(calls) == 2
    notes = aw.drop_open(res["data"], res["open_issues"])
    assert res["data"]["body"] == "" and notes


def test_no_model_means_not_ok(monkeypatch):
    monkeypatch.setenv(aw.OFF_ENV, "1")
    res = aw.write_checked(".", job="t", brief="b", facts=FACTS, schema="{}")
    assert not res["ok"] and "off" in res["error"]
