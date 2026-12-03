"""Retention knowledge (Phase 9 T9.2, PRD-08 section 4.1): EM cards, the structured retention files, and the
email_sms domain / retention desk wiring."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import jsonschema
import pytest

from core.knowledge import card_compiler as comp
from core.knowledge import card_retriever as cr
from core.knowledge import desk_rag

REPO = Path(__file__).resolve().parents[2]
CARDS = REPO / "knowledge" / "playbooks" / "email_sms" / "ecomos_email.jsonl"
RET = REPO / "knowledge" / "retention"
SCHEMA_PATH = REPO / "core" / "knowledge" / "playbook_card.schema.json"
STRUCTURED = ["flow_blueprints.json", "copy_frameworks.json", "segments.json", "audit_checklist.json",
              "email_recipes.json", "compliance.json", "benchmarks.json"]
FLOW_KEYS = ["welcome", "abandoned_checkout", "abandoned_cart", "browse_abandon", "post_purchase_education",
             "review_request", "replenishment", "winback", "vip", "sunset"]
CATEGORIES = {"beauty", "supplements", "fashion", "home", "food", "pet", "baby", "fitness", "jewelry"}
MODULE_TYPES = {"header", "hero", "text", "product_feature", "product_grid", "proof", "offer", "steps", "faq",
                "founder_note", "cta", "divider", "footer"}
CHANNELS = {"email", "sms", "whatsapp", "push"}
EM_DASH = chr(0x2014)

SCALE_BRAIN = {"identity": {"name": "Example Scale Brand", "spend_tier": "10l_to_50l", "conversion_volume": "200_to_1000",
                            "aov_tier": "1k_to_3k", "market": "india_prepaid", "cash_position": "normal",
                            "team_capacity": "small"}}


def _cards() -> list[dict]:
    return [json.loads(ln) for ln in CARDS.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _load(name: str) -> dict:
    return json.loads((RET / name).read_text(encoding="utf-8"))


def _card_ids() -> set[str]:
    return {c["id"] for c in _cards()}


def _brand_tokens() -> set[str]:
    """Client brand names, slugs and store domains: none may appear in shared knowledge."""
    toks: set[str] = set()
    clients = REPO / "clients"
    if not clients.exists():
        return toks
    for d in clients.iterdir():
        if not d.is_dir() or d.name.startswith((".", "_")) or d.name == "example-brand":
            continue
        toks |= {d.name.lower(), d.name.lower().replace("-", " ")}
        bb = d / "brand_brain.json"
        if bb.exists():
            data = json.loads(bb.read_text(encoding="utf-8"))
            ident = data.get("identity") or data
            for key in ("name", "store_domain"):
                val = str(ident.get(key) or "").strip().lower()
                if len(val) > 2:
                    toks.add(val)
    return toks


# ---- cards ------------------------------------------------------------------------------------------------------
def test_cards_schema_ids_counts_and_bounds():
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
    cards = _cards()
    assert 45 <= len(cards) <= 70, f"{len(cards)} EM cards, want 45 to 70"
    seen: set[str] = set()
    for c in cards:
        errors = [e.message for e in validator.iter_errors(c)]
        assert not errors, f"{c['id']} schema errors: {errors}"
        assert re.fullmatch(r"EM-[A-Z]{2,4}-\d{4}", c["id"]), c["id"]
        assert c["id"] not in seen, f"duplicate {c['id']}"
        seen.add(c["id"])
        wc = len(comp.words(c["body"]))
        assert 60 <= wc <= 400, f"{c['id']} body is {wc} words"
        assert len(c["claim"].split()) <= 40, f"{c['id']} claim over 40 words"
        src = c["source"]
        assert src.get("title"), f"{c['id']} has no source title"
        assert src.get("url") or src.get("file"), f"{c['id']} has no source url or file"
        if src["kind"] in ("youtube", "drive_library"):
            assert src.get("tier", 3) >= 3, f"{c['id']}: a practitioner source is tier 3, never higher"
            assert c["authority_tier"] != 1, f"{c['id']}: practitioner cards are never authority 1"
        if c.get("rights") in ("licensed", "study_only"):
            assert not src.get("quote"), f"{c['id']}: licensed sources may not carry quotes"
    assert {cid.split("-")[1] for cid in seen} >= {"FLW", "SEG", "DLV", "CAL", "CPY", "DES", "SMS", "WAP", "PSH", "CXP"}


def test_cards_pass_card_compiler_check(tmp_path):
    assert comp.CARD_ID_RE.match("EM-FLW-0001"), (
        "card_compiler.CARD_ID_RE does not accept the EM- prefix yet: add EM to its alternation, "
        "(?:MB|CR|LP|GA|SA|OS|EM), as the schema pattern already does")
    # check() writes <cards>.check.json beside the file it reads, so it reads a private copy: writing and deleting
    # that report inside knowledge/ raced with any other test run on this machine (one run's delete made the other's
    # delete fail with FileNotFoundError)
    cards = tmp_path / CARDS.name
    cards.write_bytes(CARDS.read_bytes())
    res = comp.check(cards, None, date(2026, 12, 2))
    assert cards.with_suffix(".check.json").is_file()                 # the report lands beside the copy, in tmp
    assert res["refused"] == 0, [r for r in res["rows"] if r["errors"]]
    assert res["cards"] == len(_cards())


def test_cards_cover_the_prd_topics():
    topics = {c["topic"] for c in _cards()}
    assert {"email_flows", "email_segmentation", "email_deliverability", "email_calendar", "email_copy",
            "email_design", "sms", "whatsapp", "push", "post_purchase", "reviews_and_ugc", "loyalty_vip"} <= topics
    text = " ".join(f"{c['title']} {c['claim']} {c['body']}" for c in _cards()).lower()
    for must in ("spf", "dkim", "dmarc", "one-click unsubscribe", "sunset", "frequency", "600 pixel", "job",
                 "{#var#}", "stop", "quiet", "dark mode", "workhorse"):
        assert must in text, f"no card covers {must!r}"


# ---- structured files --------------------------------------------------------------------------------------------
def test_structured_files_load_with_version():
    for name in STRUCTURED:
        data = _load(name)
        assert data.get("version") == 1, name


def test_flow_blueprints_keys_steps_and_references():
    fb = _load("flow_blueprints.json")
    frameworks = {f["key"] for f in _load("copy_frameworks.json")["frameworks"]}
    recipes = {r["key"] for r in _load("email_recipes.json")["recipes"]}
    ids = _card_ids()
    flows = fb["flows"]
    assert [f["key"] for f in sorted(flows, key=lambda f: f["build_order"])] == FLOW_KEYS
    assert sorted(f["build_order"] for f in flows) == list(range(1, len(FLOW_KEYS) + 1))

    assert set(fb["stages"]) == {"starting", "growing", "established"}
    for stage, keys in fb["stages"].items():
        assert set(keys) <= set(FLOW_KEYS), f"unknown flow key in stage {stage}"
        assert len(keys) == len(set(keys))
    assert set(fb["stages"]["starting"]) <= set(fb["stages"]["growing"]) <= set(fb["stages"]["established"])
    assert set(fb["stages"]["established"]) == set(FLOW_KEYS)

    for f in flows:
        assert f["min_stage"] in fb["stages"] and f["key"] in fb["stages"][f["min_stage"]], f["key"]
        for k in ("name", "tier", "trigger", "filters", "exit_conditions", "goal", "kpi", "steps", "category_notes", "cards"):
            assert k in f, f"{f['key']} missing {k}"
        assert f["trigger"]["type"] in {"list", "metric", "segment"}
        assert set(f["category_notes"]) == CATEGORIES, f["key"]
        assert all(isinstance(v, str) and v for v in f["category_notes"].values())
        assert f["cards"] and set(f["cards"]) <= ids, f"{f['key']} cites unknown cards {set(f['cards']) - ids}"
        sms_steps = 0
        for s in f["steps"]:
            assert isinstance(s["delay_hours"], (int, float)) and s["delay_hours"] >= 0
            assert s["delay_from"] in {"trigger", "previous"}
            assert s["channel"] in CHANNELS
            assert s["goal"]
            assert s["framework"] in frameworks, f"{f['key']}: unknown framework {s['framework']}"
            assert "condition" in s
            if s["channel"] == "email":
                assert s["recipe"] in recipes, f"{f['key']}: unknown recipe {s['recipe']}"
            else:
                assert s["recipe"] is None, f"{f['key']}: non-email step with a recipe"
            sms_steps += s["channel"] == "sms"
        assert sms_steps <= 3, f"{f['key']} has {sms_steps} SMS steps"
    by_key = {f["key"]: f for f in flows}
    assert any(s["channel"] == "sms" for s in by_key["welcome"]["steps"])
    assert any(s["channel"] == "sms" for s in by_key["abandoned_checkout"]["steps"])
    assert any(s["channel"] == "whatsapp" for s in by_key["abandoned_checkout"]["steps"])


def test_frameworks_recipes_and_modules():
    fw = _load("copy_frameworks.json")["frameworks"]
    keys = [f["key"] for f in fw]
    assert len(keys) == len(set(keys))
    for f in fw:
        assert f["kind"] in {"subject", "hook", "cta", "full_email"}, f["key"]
        assert f["name"] and f["structure"] and f["example_shape"]
        assert set(f["best_for"]) <= set(FLOW_KEYS) | {"campaign"}, f["key"]
    assert {f["kind"] for f in fw} == {"subject", "hook", "cta", "full_email"}

    er = _load("email_recipes.json")
    assert {m["type"] for m in er["modules"]} == MODULE_TYPES
    assert all(m["purpose"] and m["fields"] for m in er["modules"])
    rkeys = [r["key"] for r in er["recipes"]]
    assert len(rkeys) == len(set(rkeys))
    for r in er["recipes"]:
        assert r["tier"] in {"hero", "workhorse"}
        assert r["arc"] and set(r["arc"]) <= MODULE_TYPES, r["key"]
        assert set(r["best_for"]) <= set(FLOW_KEYS) | {"campaign"}, r["key"]
    assert {r["tier"] for r in er["recipes"]} == {"hero", "workhorse"}
    for a in er["art_directions"]:
        assert a["key"] and a["name"] and a["palette_rule"] and a["type_rule"]


def test_segments_and_audit_checklist():
    segs = _load("segments.json")["segments"]
    assert len(segs) == 12
    assert len({s["key"] for s in segs}) == 12
    for s in segs:
        assert s["group"] in {"engagement", "purchase", "interest"}
        assert s["name"] and s["definition"] and s["klaviyo_conditions"] and s["use_for"]
    fb = _load("flow_blueprints.json")
    seg_keys = {s["key"] for s in segs}
    for f in fb["flows"]:
        if f["trigger"]["type"] == "segment":
            assert f["trigger"]["segment"] in seg_keys, f["key"]

    checks = _load("audit_checklist.json")["checks"]
    keys = {c["key"] for c in checks}
    assert len(keys) == len(checks)
    ids = _card_ids()
    for c in checks:
        assert c["area"] in {"account", "hygiene", "flows", "integration", "deliverability", "frequency"}
        assert c["check"] in {"api", "dns", "manual", "data"}
        assert c["label"] and c["why"] and c["fix"] and c["weight"] > 0
        assert set(c.get("cards", [])) <= ids, c["key"]
    assert sum(c["weight"] for c in checks) == 100
    assert {"spf_record", "dkim_record", "dmarc_record", "one_click_unsubscribe", "spam_rate_under_limit",
            "sunset_segment", "frequency_caps"} <= keys
    assert {c["check"] for c in checks if c["key"] in {"spf_record", "dkim_record", "dmarc_record"}} == {"dns"}


def test_compliance_rules():
    comp_rules = _load("compliance.json")
    sms = comp_rules["sms"]
    for j in ("US", "IN", "UK", "EU", "global"):
        rule = sms[j]
        assert rule["consent"] and rule["quiet_hours"]["start"] and rule["quiet_hours"]["end"], j
        assert rule["opt_out"], j
        assert rule["sender"], j
    assert (sms["US"]["quiet_hours"]["start"], sms["US"]["quiet_hours"]["end"]) == ("08:00", "21:00")
    assert "STOP" in sms["US"]["opt_out"]["keywords"]
    ind = sms["IN"]
    assert (ind["quiet_hours"]["start"], ind["quiet_hours"]["end"]) == ("09:00", "21:00")
    assert ind["sender"]["dlt_required"] is True and ind["sender"]["header_length"] == 6
    assert ind["sender"]["variable_token"] == "{#var#}" and ind["sender"]["template_required"] is True
    enc = sms["encoding"]
    assert enc["gsm7"]["single_segment"] == 160 and enc["ucs2"]["single_segment"] == 70

    wa = comp_rules["whatsapp"]
    assert set(wa["categories"]) == {"MARKETING", "UTILITY", "AUTHENTICATION"}
    assert wa["name"]["max_length"] == 512 and re.fullmatch(wa["name"]["pattern"], "cart_reminder_v2")
    assert not re.fullmatch(wa["name"]["pattern"], "Cart Reminder")
    assert wa["body"]["max_length"] == 1024 and wa["header"]["text_max"] == 60 and wa["footer"]["max_length"] == 60
    assert wa["variables"]["format"] == "{{n}}" and wa["variables"]["example_required_for_each"] is True
    assert wa["buttons"]["max_total"] >= wa["buttons"]["max_url"] >= 1
    assert wa["opt_in"]["required"] is True

    push = comp_rules["push"]
    assert push["title_max"] == 50 and push["body_max"] == 150 and push["url_scheme"] == "https"


def test_benchmarks_point_at_cards_that_carry_the_number():
    by_id = {c["id"]: c for c in _cards()}
    items = _load("benchmarks.json")["items"]
    assert items and len({i["key"] for i in items}) == len(items)
    for it in items:
        assert it["stage"] in {"starting", "growing", "established", "any"}
        assert it["label"] and it["unit"] and it["value"]
        card = by_id.get(it["card"])
        assert card, f"{it['key']} points at unknown card {it['card']}"
        num = re.search(r"\d+(?:\.\d+)?", str(it["value"])).group(0)
        text = " ".join([card["claim"], card["body"]] + [f"{n['metric']} {n['value']}" for n in card.get("numbers", [])])
        assert re.search(rf"(?<![\d.]){re.escape(num)}(?!\d)", text), f"{it['key']}: {num} not in {it['card']}"


# ---- hygiene -----------------------------------------------------------------------------------------------------
def _my_files() -> list[Path]:
    return [CARDS, *(RET / n for n in STRUCTURED)]


def test_no_em_dash_anywhere():
    for p in _my_files() + [Path(__file__)]:
        assert EM_DASH not in p.read_text(encoding="utf-8"), f"em dash in {p.name}"


def test_brand_wall():
    toks = _brand_tokens()
    for p in _my_files():
        low = p.read_text(encoding="utf-8").lower()
        for t in toks:
            assert not re.search(rf"\b{re.escape(t)}\b", low), f"client brand term {t!r} in {p.name}"


# ---- retrieval wiring --------------------------------------------------------------------------------------------
def test_domain_and_desk_wiring_keeps_meta_default(tmp_path):
    assert cr.DOMAIN_DIRS["email_sms"] == cr.PLAYBOOKS_DIR / "email_sms"
    assert desk_rag.DESK_DOMAINS["retention"] == ["email_sms", "landing_cro"]
    assert all(c["id"].startswith("MB-") for c in cr.load_cards())
    em = cr.load_cards(domains=["email_sms"])
    assert em and all(c["id"].startswith("EM-") for c in em)
    assert any(c["id"].startswith("EM-") for c in cr.load_cards(domains="all"))

    root = tmp_path / "brand"
    root.mkdir()
    (root / "brand_brain.json").write_text(json.dumps(SCALE_BRAIN), encoding="utf-8")
    res = desk_rag.retrieve_for_desk(root, "retention", "abandoned checkout reminder timing first email", limit=6)
    assert res["ok"] is True and res["desk"] == "retention" and res["domains"] == ["email_sms", "landing_cro"]
    assert res["cards"] and any(c["id"] == "EM-FLW-0004" for c in res["cards"])
    assert EM_DASH not in json.dumps(res, ensure_ascii=False)

    dlt = desk_rag.retrieve_for_desk(root, "retention", "India DLT header template var promotional SMS", limit=6)
    assert any(c["id"] == "EM-SMS-0005" for c in dlt["cards"])


def test_market_gating_on_sms_law_cards(tmp_path):
    us_only = {c["id"] for c in _cards() if c["applies_when"]["market"] == ["global_prepaid"]}
    in_only = {c["id"] for c in _cards() if set(c["applies_when"]["market"]) == {"india_cod_heavy", "india_prepaid"}}
    assert "EM-SMS-0004" in us_only and "EM-SMS-0005" in in_only
    india = cr.Retriever(cr.load_cards(domains=["email_sms"]), {"identity": {"market": "india_cod_heavy"}})
    kept = {c["id"] for c in india.cards}
    assert "EM-SMS-0005" in kept and "EM-SMS-0004" not in kept
    us = cr.Retriever(cr.load_cards(domains=["email_sms"]), {"identity": {"market": "global_prepaid"}})
    kept_us = {c["id"] for c in us.cards}
    assert "EM-SMS-0004" in kept_us and "EM-SMS-0005" not in kept_us


@pytest.mark.parametrize("name", STRUCTURED)
def test_structured_files_have_no_banned_or_invented_brand_names(name):
    low = (RET / name).read_text(encoding="utf-8").lower()
    for t in ("magic mind", "brandslane", "blue sense"):
        assert t not in low
