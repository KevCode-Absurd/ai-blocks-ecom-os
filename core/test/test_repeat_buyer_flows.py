"""Repeat buyers: collectors and gifters, email + WhatsApp sequences, send approval (core/engine/repeat_buyers.py).

A tiny fictional brand in tmp_path with fake orders: two collectors, two gifters and one customer who is neither.
AI writing is a fake writer and checker (conftest sets ECOMOS_AI_OFF=1). Nothing touches the network: platform pushes
use a fake transport that records every call.
"""

from __future__ import annotations

import csv
import json
import re
from datetime import date
from pathlib import Path

import pytest

from core.engine import brand_brain
from core.engine import repeat_buyers as rb
from core.engine import retention_desk as rd

TODAY = date(2026, 12, 10)
EMAIL_ID = "gina.gifter@example.com"
PHONE_ID = "+91 98765 43210"
SHIP_NAME, BILL_NAME = "Rahul Testname", "Priya Testname"
EM = chr(0x2014)


def _seed(root: Path) -> Path:
    brand_brain.ensure_structure(root)
    (root / "brand_brain.json").write_text(json.dumps({
        "schema_version": "0.1",
        "identity": {"name": "Tidewell Studio", "store_domain": "tidewell-studio.example", "currency": "INR",
                     "market": "india", "category": "jewellery"},
        "creative": {"banned_claims": [], "banned_words": ["bling"]},
    }), encoding="utf-8")
    brand_brain.write_file(root, "brand-guidelines.md", (
        "# Brand Guidelines: Tidewell Studio\n\n## Brand Overview\n\n"
        "- **Brand Story**: Tidewell Studio makes small silver pieces meant to be worn every day.\n"
        "- **Website**: https://tidewell-studio.example\n- **Category**: Jewellery\n\n"
        "## Brand Voice & Tone\n\n- **Personality**: Calm, plain, warm\n"), auto_strip_em_dash=True, log_change=False)
    brand_brain.write_file(root, "products-and-positioning.md", (
        "# Products & Positioning: Tidewell Studio\n\n## Product Catalog\n\n"
        "### Tide Ring\n- **Price**: Rs 1,900\n- **URL**: https://tidewell-studio.example/products/tide-ring\n"
        "- **What it is**: A thin stacking ring from the Rings line.\n\n"
        "### Shore Ring\n- **Price**: Rs 2,100\n- **URL**: https://tidewell-studio.example/products/shore-ring\n"
        "- **What it is**: A textured stacking ring from the Rings line.\n\n"
        "### Drift Earrings\n- **Price**: Rs 1,500\n- **URL**: https://tidewell-studio.example/products/drift-earrings\n"
        "- **What it is**: Small hoop earrings.\n"), auto_strip_em_dash=True, log_change=False)
    cols = ["order_id", "customer_id", "order_date", "product_name", "product_group", "quantity", "returned",
            "gift_note", "tags", "shipping_name", "billing_name"]
    rows = [
        # collector by repeat orders: three Rings orders, 40 and 42 days apart
        ["1001", "cust_aa1001", "2026-08-01", "Tide Ring", "Rings", 1, "false", "", "", "", ""],
        ["1002", "cust_aa1001", "2026-09-10", "Shore Ring", "Rings", 1, "false", "", "", "", ""],
        ["1003", "cust_aa1001", "2026-10-22", "Tide Ring", "Rings", 1, "false", "", "", "", ""],
        # collector by pieces: one order, two pieces from the Earrings line
        ["1010", "cust_bb2002", "2026-11-01", "Drift Earrings", "Earrings", 2, "false", "", "", "", ""],
        # gifter by gift note (customer id is an email: it must never show)
        ["1020", EMAIL_ID, "2026-03-02", "Tide Ring", "Rings", 1, "false", "Happy birthday, love you", "", "", ""],
        # gifter by ship-to name differing from billing (the names must never show)
        ["1030", "cust_cc3003", "2026-06-14", "Drift Earrings", "Earrings", 1, "false", "", "", SHIP_NAME, BILL_NAME],
        # neither: one order, one piece, no gift sign (customer id is a phone number: it must never show)
        ["1040", PHONE_ID, "2026-07-10", "Shore Ring", "Rings", 1, "false", "", "", "", ""],
        # a returned line never counts
        ["1041", PHONE_ID, "2026-07-30", "Shore Ring", "Rings", 1, "true", "", "", "", ""],
    ]
    (root / "inputs").mkdir(parents=True, exist_ok=True)
    with (root / "inputs" / "order_lines.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        w.writerows(rows)
    return root


@pytest.fixture()
def brand(tmp_path: Path) -> Path:
    return _seed(tmp_path / "shop")


def _no_issues(system, prompt):
    return '{"issues": []}'


EMAILS = {
    "collector_next_piece": {"emails": [
        {"step": 1, "subject": "A new piece for your ring stack", "preview_text": "Pieces from the Rings line that sit well with the ones you wear.",
         "heading": "Your stack, one more", "body": "Hi {{ first_name|default:'there' }},\n\nYou keep coming back to the Rings line. Here are the pieces that sit well next to yours.",
         "cta_label": "See the rings"},
        {"step": 2, "subject": "The ring that goes with yours", "preview_text": "One matching piece that pairs with what you already own.",
         "heading": "Made to stack", "body": "The Shore Ring pairs with the Tide Ring you already wear.", "cta_label": "Have a look"}],
        "why": "Speak to the line they collect."},
    "gifter_occasion": {"emails": [
        {"step": 1, "subject": "Thank you for choosing a gift with us", "preview_text": "We hope it made someone smile when they opened it.",
         "heading": "Thank you", "body": "Hi {{ first_name|default:'there' }},\n\nThank you for picking a gift with us. We hope it landed well.",
         "cta_label": "Visit the store"},
        {"step": 2, "subject": "That date is coming round again", "preview_text": "Last year you found a gift here. There is still time to plan this one.",
         "heading": "Time to plan", "body": "Last year you picked a gift around this time. If the day matters again, there is time to plan.",
         "cta_label": "Find a gift"},
        {"step": 3, "subject": "Planning a Christmas gift?", "preview_text": "A calm head start on the Christmas gift, before the rush begins.",
         "heading": "Christmas, sorted early", "body": "Christmas is close. Pick the gift now and skip the rush.",
         "cta_label": "Find a gift"}],
        "why": "Thank first, then help them plan."},
}
WHATSAPP = {
    "collector_next_piece": {"messages": [
        {"step": 1, "body": "Hi {{1}}, a few pieces in {{2}} just went up that sit well with the ones you have. Take a look when you have a minute.", "button": "See the pieces"},
        {"step": 2, "body": "Hi {{1}}, one last look at the pieces that go with yours. No rush at all.", "button": "Take a look"}],
        "why": "short and personal"},
    "gifter_occasion": {"messages": [
        {"step": 1, "body": "Hi {{1}}, your order should have reached its person by now. Thank you for choosing us for it.", "button": ""},
        {"step": 2, "body": "Hi {{1}}, the date you picked a gift for last year is coming up again. We are here when you are ready.", "button": "Find a gift"},
        {"step": 3, "body": "Hi {{1}}, {{2}} is close. If a gift is on your list, now is a calm time to pick it.", "button": "Find a gift"}],
        "why": "thank, then remind"},
}


def _writer(overrides: dict | None = None):
    """A fake copywriting model: picks the reply by the job (email or WhatsApp sequence) and the flow name."""
    calls = []

    def call(system, prompt):
        calls.append(prompt)
        key = "collector_next_piece" if "Collectors: the next piece" in prompt else "gifter_occasion"
        job = "whatsapp" if "JOB\nwhatsapp sequence" in prompt else "email"
        reply = (overrides or {}).get((key, job)) or (WHATSAPP if job == "whatsapp" else EMAILS)[key]
        return json.dumps(reply)
    call.calls = calls
    return call


def _everything(root: Path) -> str:
    out = []
    for p in (root / "outputs").rglob("*"):
        if p.is_file():
            out.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(out)


def _private_bits_absent(text: str) -> None:
    for bit in (EMAIL_ID, "98765", "43210", SHIP_NAME, BILL_NAME, "Rahul", "Priya", "cust_aa1001", "cust_bb2002",
                "cust_cc3003", "Happy birthday"):
        assert bit not in text, bit


# ------------------------------------------------------------------ segments

def test_segments_find_collectors_and_gifters_with_masked_customers(brand: Path):
    seg = rb.segments(brand, today=TODAY)
    assert seg["source"] == "inputs/order_lines.csv" and seg["market"] == "IN"
    assert seg["customers"] == 5
    assert seg["collectors"]["count"] == 2 and seg["gifters"]["count"] == 2
    assert seg["neither"] == 1 and seg["in_both"] == 0
    whys = {s["why"] for s in seg["collectors"]["samples"]}
    assert "3 orders, 3 pieces from Rings" in whys and "2 pieces from Earrings" in whys
    gwhy = " ".join(s["why"] for s in seg["gifters"]["samples"])
    assert "gift note" in gwhy and "sent to a different name" in gwhy
    assert {x["signal"] for x in seg["gifters"]["signals_seen"]} == {"gift note", "sent to a different name"}
    for s in seg["collectors"]["samples"] + seg["gifters"]["samples"]:
        assert s["ref"] and "@example.com" not in s["ref"]
    assert any(s["ref"] == "g***@***.com" for s in seg["gifters"]["samples"])
    _private_bits_absent(json.dumps(seg))
    assert EM not in json.dumps(seg)


def test_collector_timing_uses_their_own_gap(brand: Path):
    seg = rb.segments(brand, today=TODAY)
    c1 = next(s for s in seg["collectors"]["samples"] if s["orders"] == 3)
    assert c1["own_gap_days"] == 41 and c1["gap_source"] == "their own gap between orders"
    assert c1["last_order"] == "2026-10-22" and c1["next_message_on"] == "2026-11-29"   # 41 days minus 3
    assert c1["status"] == "due now" and c1["line"] == "Rings"
    c2 = next(s for s in seg["collectors"]["samples"] if s["orders"] == 1)
    assert c2["own_gap_days"] == rb.DEFAULT_COLLECTOR_GAP and "default" in c2["gap_source"]


def test_gifter_dates_and_next_occasion(brand: Path):
    seg = rb.segments(brand, today=TODAY)["gifters"]
    note = next(s for s in seg["samples"] if s["last_gift_order"] == "2026-03-02")
    assert note["same_date_reminder_on"] == "2027-02-09"           # 21 days before 2 Mar 2027
    nxt = seg["next_occasion"]
    assert nxt["name"] == "Christmas" and nxt["date"] == "2026-12-25" and nxt["remind_on"] == "2026-12-11"


def test_occasion_rules_by_market(tmp_path: Path):
    root = tmp_path / "x"
    root.mkdir()
    def on(market, key, year):
        occ = rb.market_occasions(root, market, date(year, 1, 1), date(year, 12, 31))
        return next(o["date"] for o in occ if o["key"] == key)
    assert on("IN", "mothers_day", 2026) == date(2026, 5, 10)
    assert on("US", "fathers_day", 2026) == date(2026, 6, 21)
    assert on("UK", "mothering_sunday", 2026) == date(2026, 3, 15)      # Easter 5 Apr 2026 minus 3 weeks
    assert on("IN", "diwali", 2026) == date(2026, 11, 8) and on("IN", "dhanteras", 2026) == date(2026, 11, 6)
    assert on("XX", "christmas", 2026) == date(2026, 12, 25)          # unknown market falls back to global
    raw = (Path(rb.__file__).resolve().parents[1] / "templates" / "retention" / "gifting_occasions.json").read_text(
        encoding="utf-8")
    assert EM not in raw


# ------------------------------------------------------------------ writing

def test_ai_off_says_needs_the_writer_and_makes_no_copy(brand: Path):
    d = rb.write_flow(brand, {"flow_key": "gifter_occasion"}, today=TODAY)
    for ch in ("email", "whatsapp"):
        assert d[ch]["state"] == "needs_writer" and "Needs the writer" in d[ch]["error"]
        assert not any(s.get("body") or s.get("subject") for s in d[ch]["steps"])
    desk = brand / "outputs" / "retention_desk"
    assert not list((desk / "emails").glob("*.json")) if (desk / "emails").is_dir() else True
    assert not list((desk / "messages").glob("*.json")) if (desk / "messages").is_dir() else True
    with pytest.raises(ValueError, match="not written yet"):
        rb.ask_to_send(brand, {"flow_key": "gifter_occasion"}, today=TODAY)


def test_writer_builds_email_and_whatsapp_sequences(brand: Path):
    w = _writer()
    d = rb.write_flow(brand, {"flow_key": "collector_next_piece"}, writer=w, checker=_no_issues, today=TODAY)
    assert len(w.calls) == 2 and any("Variables: {{1}} = first name, {{2}} = the product line" in c for c in w.calls)
    em, wa = d["email"], d["whatsapp"]
    assert em["state"] == "written" and wa["state"] == "written"
    assert [s["step"] for s in em["steps"]] == [1, 2] and em["steps"][0]["subject"] == "A new piece for your ring stack"
    assert "usual gap of 41 days" in em["steps"][0]["timing"]            # measured gaps only, not the default
    flow = rd.get_item(brand, em["flow_id"])
    assert flow["kind"] == "flow" and flow["flow_key"] == "collector_next_piece"
    assert [s["message_ref"]["kind"] for s in flow["steps"]] == ["email", "email"]
    first = rd.get_item(brand, em["steps"][0]["email_id"])
    assert first["html"].startswith("<!DOCTYPE html>") and "{% unsubscribe %}" in first["html"]
    assert first["copy_source"] == "ai" and not first["lint"]["errors"]
    m1 = rd.get_item(brand, wa["steps"][0]["message_id"])
    t = m1["whatsapp"]
    assert t["category"] == "MARKETING" and t["body"].startswith("Hi {{1}}") and "{{2}}" in t["body"]
    assert t["examples"]["body"] == ["Alex", "Rings"]
    assert any(b["text"] == "Stop promotions" for b in t["buttons"]) and t["footer"]
    assert m1["lint"]["ok"], m1["lint"]
    assert any("opt-in" in r or "opted in" in r or "agreed" in r for r in d["whatsapp_rules"])
    assert EM not in json.dumps(d)


def test_gifter_whatsapp_thank_you_is_a_clean_utility_template(brand: Path):
    d = rb.write_flow(brand, {"flow_key": "gifter_occasion"}, writer=_writer(), checker=_no_issues, today=TODAY)
    steps = d["whatsapp"]["steps"]
    assert [s["category"] for s in steps] == ["UTILITY", "MARKETING", "MARKETING"]
    thanks = rd.get_item(brand, steps[0]["message_id"])["whatsapp"]
    assert thanks["buttons"] == [] and thanks["footer"] == ""
    assert not steps[0]["errors"]
    occ = rd.get_item(brand, steps[2]["message_id"])["whatsapp"]
    assert occ["examples"]["body"] == ["Alex", "Christmas"]
    em = d["email"]
    assert len(em["campaign_email_ids"]) == 1                          # the dated occasion email is its own draft
    assert rd.get_item(brand, em["campaign_email_ids"][0])["purpose"] == "campaign"
    assert len(rd.get_item(brand, em["flow_id"])["steps"]) == 2
    assert all(not s["errors"] for s in em["steps"]), [s["errors"] for s in em["steps"]]
    assert any(WA in d["whatsapp_rules"] for WA in (rb.WA_UTILITY_NOTE, rb.WA_OPT_IN_NOTE))


def test_promotion_in_a_utility_template_is_flagged(brand: Path):
    bad = json.loads(json.dumps(WHATSAPP["gifter_occasion"]))
    bad["messages"][0]["body"] = "Hi {{1}}, thank you for your order. Shop the new collection while you are here."
    d = rb.write_flow(brand, {"flow_key": "gifter_occasion", "channels": ["whatsapp"]},
                      writer=_writer({("gifter_occasion", "whatsapp"): bad}), checker=_no_issues, today=TODAY)
    errs = " ".join(d["whatsapp"]["steps"][0]["errors"])
    assert "Utility templates cannot promote" in errs
    assert d["email"]["state"] == "not_written"                        # only the asked channel was written


# ------------------------------------------------------------------ approval and drafts: nothing is sent

def test_ask_to_send_posts_one_deduped_card_and_sends_nothing(brand: Path, monkeypatch):
    from core.connect import messaging_platforms as mp
    from core.orchestrator import board

    def never(*a, **kw):
        raise AssertionError("nothing may be pushed or sent when asking for approval")
    monkeypatch.setattr(mp, "push", never)
    rb.write_flow(brand, {"flow_key": "collector_next_piece"}, writer=_writer(), checker=_no_issues, today=TODAY)
    first = rb.ask_to_send(brand, {"flow_key": "collector_next_piece", "channel": "both"}, by="owner", today=TODAY)
    again = rb.ask_to_send(brand, {"flow_key": "collector_next_piece", "channel": "both"}, by="owner", today=TODAY)
    assert first["sent"] is False and not first["deduped"] and again["deduped"] and again["card_id"] == first["card_id"]
    cards = [c for c in board._load(brand)["cards"] if c["kind"] == "retention_send"]
    assert len(cards) == 1
    card = cards[0]
    assert card["dedupe_key"] == "retention_send:collector_next_piece:collectors:both:2026-12-10"
    p = card["payload"]
    assert p["segment_size"] == 2 and p["channels"] == ["email", "whatsapp"] and p["sends_anything"] is False
    assert {m["channel"] for m in p["messages"]} == {"email", "whatsapp"} and len(p["messages"]) == 4
    assert "Nothing" in first["message"] or "nothing" in card["why"]
    other = rb.ask_to_send(brand, {"flow_key": "collector_next_piece", "channel": "email"}, today=TODAY)
    assert other["card_id"] != first["card_id"]                       # a different channel is its own card
    assert rd.get_push_log(brand) == []
    _private_bits_absent(json.dumps(board._load(brand)) + _everything(brand))


def test_push_as_draft_needs_confirm_and_only_creates_drafts(brand: Path):
    (brand / ".env").write_text("KLAVIYO_PRIVATE_API_KEY=pk_test_fake_123456\nWHATSAPP_TOKEN=wa_fake_token_123\n"
                                "WHATSAPP_BUSINESS_ACCOUNT_ID=1234567890\n", encoding="utf-8")
    rb.write_flow(brand, {"flow_key": "gifter_occasion"}, writer=_writer(), checker=_no_issues, today=TODAY)
    with pytest.raises(ValueError, match="confirm"):
        rb.push_drafts(brand, {"flow_key": "gifter_occasion", "channel": "email"}, confirm=False)
    assert rd.get_push_log(brand) == []
    pre = rb.preview_drafts(brand, {"flow_key": "gifter_occasion", "channel": "whatsapp"})
    assert len(pre["items"]) == 3 and pre["sends_anything"] is False

    seen = []

    def transport(method, url, headers, body):
        seen.append((method, url))
        if "message_templates" in url:
            return 200, {"id": "wt1", "status": "PENDING"}
        return 201, {"data": {"id": "x1", "relationships": {"campaign-messages": {"data": [{"id": "cm1"}]}}}}

    res = rb.push_drafts(brand, {"flow_key": "gifter_occasion", "channel": "whatsapp"}, by="owner", confirm=True,
                         transport=transport)
    assert res["sent"] is False and len(res["results"]) == 3
    assert all(r["ok"] for r in res["results"]), res
    rb.push_drafts(brand, {"flow_key": "gifter_occasion", "channel": "email"}, by="owner", confirm=True,
                   transport=transport)
    assert seen and all(m == "POST" for m, _ in seen)
    for _m, url in seen:   # template reviews, templates, draft flows and draft campaigns only: never a send job
        assert not re.search(r"send-job|/messages$|campaign-send", url), url
    assert len(rd.get_push_log(brand)) >= 4


def test_routes_validate_and_call_the_engine(brand: Path):
    from core.console import retention_desk_routes as r
    ctx = {"by": "owner@test"}
    out = r.get_ret_repeat(brand, {}, ctx)
    assert [f["flow_key"] for f in out["flows"]] == list(rb.REPEAT_FLOW_KEYS)
    assert out["flows"][0]["email"]["state"] == "not_written"
    with pytest.raises(ValueError, match="flow_key"):
        r.post_ret_repeat_write(brand, {"flow_key": "nope"}, ctx)
    with pytest.raises(ValueError, match="channels"):
        r.post_ret_repeat_write(brand, {"flow_key": "gifter_occasion", "channels": ["sms"]}, ctx)
    with pytest.raises(ValueError, match="confirm"):
        r.post_ret_repeat_push(brand, {"flow_key": "gifter_occasion", "channel": "email"}, ctx)
    d = r.post_ret_repeat_write(brand, {"flow_key": "gifter_occasion"}, ctx)   # AI is off in tests
    assert d["email"]["state"] == "needs_writer"
    text = Path(r.__file__).read_text(encoding="utf-8")
    assert EM not in text


def test_engine_file_has_no_em_dash_and_no_client_names():
    from core.test.conftest import name_hits
    for p in (Path(rb.__file__), Path(__file__)):
        text = p.read_text(encoding="utf-8")
        assert EM not in text
        assert not name_hits(text), p.name
