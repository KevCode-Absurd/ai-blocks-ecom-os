"""Multi-domain Playbook RAG tests (Phase 8 T8.2): schema, card hygiene, scale gating, desk_rag, outcomes."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import jsonschema
import pytest

from core.knowledge import card_compiler as comp
from core.knowledge import card_outcomes as co
from core.knowledge import card_retriever as cr
from core.knowledge import desk_rag

REPO = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO / "core" / "knowledge" / "playbook_card.schema.json"
NEW_DOMAIN_FILES: dict[str, tuple[Path, str]] = {
    "creative": (REPO / "knowledge" / "playbooks" / "creative" / "ecomos_creative.jsonl", "CR-"),
    "landing_cro": (REPO / "knowledge" / "playbooks" / "landing_cro" / "ecomos_cro.jsonl", "LP-"),
    "google_ads": (REPO / "knowledge" / "playbooks" / "google_ads" / "ecomos_google.jsonl", "GA-"),
    "seo_aeo": (REPO / "knowledge" / "playbooks" / "seo_aeo" / "ecomos_seo_aeo.jsonl", "SA-"),
}

SOLO_TIGHT_BRAIN = {
    "identity": {
        "name": "Example Solo Studio",
        "spend_tier": "under_2l",
        "conversion_volume": "under_50",
        "aov_tier": "1k_to_3k",
        "market": "india_prepaid",
        "cash_position": "tight",
        "team_capacity": "solo",
    }
}

SCALE_STRONG_BRAIN = {
    "identity": {
        "name": "Example Scale Brand",
        "spend_tier": "50l_to_2cr",
        "conversion_volume": "over_1000",
        "aov_tier": "1k_to_3k",
        "market": "global_prepaid",
        "cash_position": "strong",
        "team_capacity": "full",
    }
}


def _load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _has_em_dash(obj) -> bool:
    if isinstance(obj, str):
        return "\u2014" in obj
    if isinstance(obj, list):
        return any(_has_em_dash(x) for x in obj)
    if isinstance(obj, dict):
        return any(_has_em_dash(v) for v in obj.values())
    return False


def test_new_domain_cards_schema_bounds_hygiene_and_brand_wall(tmp_path):
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)

    client_tokens: set[str] = set()
    clients_dir = REPO / "clients"
    if clients_dir.exists():
        for bb in clients_dir.glob("*/brand_brain.json"):
            data = json.loads(bb.read_text(encoding="utf-8"))
            ident = data.get("identity") or data
            for key in ("name", "store_domain"):
                val = str(ident.get(key) or "").strip().lower()
                if len(val) > 2:
                    client_tokens.add(val)
                    client_tokens.add(val.split()[0])

    banned_tokens = client_tokens | {
        "vitareds", "archies", "pela", "olipop", "im8", "hyro", "caraway",
        "blue sense", "blue illusion", "kookai", "magic mind", "athletic greens",
        "dropship", "dropshipping",
    }

    total_new = 0
    all_ids: set[str] = set()
    for domain, (fp, prefix) in NEW_DOMAIN_FILES.items():
        assert fp.exists(), f"Missing domain file: {fp}"
        cards = _load_jsonl(fp)
        assert 30 <= len(cards) <= 40, f"{domain} count {len(cards)} outside 30-40"
        total_new += len(cards)

        # check() writes <cards>.check.json beside the file it reads: read a private copy so no report is written
        # into (and deleted from) knowledge/, where it raced with any other test run on this machine
        copy = tmp_path / fp.name
        copy.write_bytes(fp.read_bytes())
        res = comp.check(copy, None, date(2026, 12, 2))
        assert res["refused"] == 0, f"Compiler refused cards in {domain}: {[r for r in res['rows'] if r['errors']]}"

        for c in cards:
            errors = list(validator.iter_errors(c))
            assert not errors, f"{c['id']} schema errors: {[e.message for e in errors]}"
            assert c["id"].startswith(prefix), f"{c['id']} missing prefix {prefix}"
            assert c["id"] not in all_ids, f"Duplicate card ID {c['id']}"
            all_ids.add(c["id"])

            wc = len(comp.words(c["body"]))
            assert 60 <= wc <= 400, f"{c['id']} word count {wc} out of 60-400"
            assert len(c["claim"].split()) <= 40, f"{c['id']} claim exceeds 40 words"
            assert not _has_em_dash(c), f"{c['id']} contains em dash"

            raw_low = json.dumps(c, ensure_ascii=False).lower()
            for tok in banned_tokens:
                assert not re.search(rf"\b{re.escape(tok)}\b", raw_low), f"{c['id']} leaked banned term '{tok}'"

    assert total_new >= 140


def test_schema_accepts_all_new_prefixes_skills_topics_and_eras():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    sample = {
        "id": "OS-EO-0001",
        "title": "Cross-domain experiment calibration gate",
        "claim": "Log experiment hypotheses and sample sizes across 14 days before promoting changes.",
        "body": ("Every cross-domain test requires clear baseline tracking, single-variable isolation, and verified "
                 "order reconciliation across channels before promoting changes into permanent brand playbooks. ") * 4,
        "skill": "experiment-scientist",
        "topic": "experiment_design",
        "card_type": "rule",
        "applies_when": {"spend_tier": ["any"], "conversion_volume": ["any"], "aov_tier": ["any"], "market": ["any"]},
        "platform_era": "google_2026",
        "authority_tier": 2,
        "source": {"kind": "drive_library", "title": "OS Calibration"},
    }
    assert list(validator.iter_errors(sample)) == []
    for era in ("google_2026", "shopify_2026", "aeo_2026"):
        assert list(validator.iter_errors({**sample, "platform_era": era})) == []


def test_load_cards_backward_compatible_and_domain_filtering(tmp_path):
    meta_only = cr.load_cards()
    assert meta_only
    assert all(c["id"].startswith("MB-") for c in meta_only)

    all_cards = cr.load_cards(domains="all")
    prefixes = {c["id"].split("-")[0] for c in all_cards}
    assert {"MB", "CR", "LP", "GA", "SA"} <= prefixes
    assert len(all_cards) > len(meta_only)

    cro_only = cr.load_cards(domains=["landing_cro"])
    assert cro_only and all(c["id"].startswith("LP-") for c in cro_only)

    multi = cr.load_cards(domains=["google_ads", "seo_aeo"])
    assert {c["id"].split("-")[0] for c in multi} == {"GA", "SA"}

    with pytest.raises(ValueError, match="Unknown playbook domain"):
        cr.load_cards(domains="unknown_domain")

    # load_cards_for appends brand-local expert_cards cleanly
    (tmp_path / "knowledge").mkdir()
    expert_card = {
        "id": "OS-EX-0099",
        "title": "Brand local expert card",
        "claim": "Keep flagship warranty badge visible above fold.",
        "body": ("Brand local rule ensuring warranty duration stays visible near price on mobile PDPs. ") * 8,
        "skill": "cro-auditor",
        "topic": "cro_pdp",
        "card_type": "rule",
        "applies_when": {"spend_tier": ["any"], "conversion_volume": ["any"], "aov_tier": ["any"], "market": ["any"]},
        "platform_era": "evergreen",
        "authority_tier": 1,
        "source": {"kind": "founder", "title": "Owner rule"},
    }
    (tmp_path / "knowledge" / "expert_cards.jsonl").write_text(json.dumps(expert_card) + "\n", encoding="utf-8")
    meta_with_expert = cr.load_cards_for(tmp_path)
    assert any(c["id"] == "OS-EX-0099" for c in meta_with_expert)
    assert all(c["id"].startswith(("MB-", "OS-")) for c in meta_with_expert)


def test_scale_hard_filtering_on_spend_cash_and_team(tmp_path):
    solo_root = tmp_path / "solo"
    solo_root.mkdir()
    (solo_root / "brand_brain.json").write_text(json.dumps(SOLO_TIGHT_BRAIN), encoding="utf-8")

    scale_root = tmp_path / "scale"
    scale_root.mkdir()
    (scale_root / "brand_brain.json").write_text(json.dumps(SCALE_STRONG_BRAIN), encoding="utf-8")

    # Sample-size heavy A/B card (LP-EO-0018) requires high volume + normal/strong cash + small/full team
    solo_res = desk_rag.retrieve_for_desk(
        solo_root, "landing_cro", "sample size 21000 visitors 2% CVR split test", limit=10
    )
    solo_ids = {c["id"] for c in solo_res["cards"]}
    assert "LP-EO-0018" not in solo_ids
    assert "LP-EO-0019" in solo_ids  # low-traffic big swings fits solo/under_2l
    assert solo_res["stats"]["filtered_out"] > 0

    scale_res = desk_rag.retrieve_for_desk(
        scale_root, "landing_cro", "sample size 21000 visitors 2% CVR split test", limit=10
    )
    scale_ids = {c["id"] for c in scale_res["cards"]}
    assert "LP-EO-0018" in scale_ids
    assert "LP-EO-0019" not in scale_ids  # under-300k low-traffic card excluded for over_1000/50l_to_2cr


def test_desk_rag_retrieve_and_library_summary(tmp_path):
    root = tmp_path / "brand"
    root.mkdir()
    (root / "brand_brain.json").write_text(json.dumps(SCALE_STRONG_BRAIN), encoding="utf-8")

    cases = [
        ("creative", "hook rate hold rate matrix 25%", "CR-EO-0001", ["creative", "meta"]),
        ("creative", "Andromeda Entity ID similarity clustering", "CR-EO-0019", ["creative", "meta"]),
        ("landing_cro", "Core Web Vitals LCP INP CLS field p75", "LP-EO-0028", ["landing_cro"]),
        ("landing_cro", "free shipping threshold mode mean cart", "LP-EO-0010", ["landing_cro"]),
        ("google_ads", "Merchant Center 70 character product title", "GA-EO-0014", ["google_ads", "landing_cro"]),
        ("google_ads", "PMax brand exclusion 30% cannibalization", "GA-EO-0019", ["google_ads", "landing_cro"]),
        ("seo_aeo", "collection page cannibalization 60 days", "SA-EO-0002", ["seo_aeo", "landing_cro"]),
        ("seo_aeo", "40 to 60 question citation panel llms.txt", "SA-EO-0012", ["seo_aeo", "landing_cro"]),
        ("experiment", "sample size 21000 visitors 2% baseline CVR", "LP-EO-0018", ["meta", "creative", "landing_cro", "google_ads", "seo_aeo", "email_sms"]),
        ("meta", "kill new creative cost per purchase", "MB-EO-0001", ["meta"]),
    ]

    for desk, query, expected_id, expected_domains in cases:
        res = desk_rag.retrieve_for_desk(root, desk, f"{query} \u2014 check", limit=6)
        assert res["ok"] is True
        assert res["desk"] == desk
        assert res["domains"] == expected_domains
        assert "\u2014" not in json.dumps(res, ensure_ascii=False)
        assert res["stats"]["returned"] == len(res["cards"]) <= 6
        assert len(res["citations"]) == len(res["cards"])
        assert res["prompt_block"]
        scores = [c["score"] for c in res["cards"]]
        assert scores == sorted(scores, reverse=True)
        if desk == "meta":
            assert all(c["id"].startswith("MB-") for c in res["cards"])
        else:
            assert expected_id in {c["id"] for c in res["cards"]}

    # Verify skill + topic filtering works cleanly
    filtered = desk_rag.retrieve_for_desk(
        root, "seo_aeo", "citation panel", skill="seo-aeo-strategist", topic="aeo_citations", limit=5
    )
    assert filtered["cards"] and all(c["topic"] == "aeo_citations" for c in filtered["cards"])

    with pytest.raises(ValueError, match="Unknown desk"):
        desk_rag.retrieve_for_desk(root, "invalid_desk", "hooks")

    summary = desk_rag.library_summary(root)
    assert summary["ok"] is True
    assert set(summary["domains"]) == {"meta", "creative", "landing_cro", "google_ads", "seo_aeo", "email_sms"}
    assert summary["total_cards"] == sum(summary["domains"].values())
    assert summary["fit_brand"] + summary["filtered_out"] == summary["total_cards"]
    assert sum(summary["tier_counts"].values()) == summary["total_cards"]


def test_card_outcomes_regex_and_record_experiment_outcome(tmp_path):
    for cid in ("MB-EO-0001", "CR-EO-0012", "LP-EO-0005", "GA-EO-0014", "SA-EO-0002", "OS-ABCD-0042"):
        assert co.CARD_ID.fullmatch(cid), f"CARD_ID failed on {cid}"

    r1 = co.record_experiment_outcome(
        tmp_path,
        ["LP-EO-0005", "LP-EO-0005", "CR-EO-0012"],
        won=True,
        source_id="exp-001",
        note="Risk reversal under ATC \u2014 lifted RPV",
    )
    assert r1["ok"] is True and r1["duplicate"] is False and r1["recorded"] == 2
    assert r1["cards"]["LP-EO-0005"]["cited"] == 1
    assert r1["cards"]["LP-EO-0005"]["scored"] == 1
    assert r1["cards"]["LP-EO-0005"]["right"] == 1
    assert r1["cards"]["LP-EO-0005"]["wrong"] == 0

    # Same source_id must NOT double count
    dup = co.record_experiment_outcome(
        tmp_path,
        ["LP-EO-0005", "CR-EO-0012"],
        won=True,
        source_id="exp-001",
        note="Duplicate replay",
    )
    assert dup["ok"] is True and dup["duplicate"] is True and dup["recorded"] == 0
    assert dup["cards"]["LP-EO-0005"]["cited"] == 1

    # Second distinct experiment with won=False
    r2 = co.record_experiment_outcome(
        tmp_path,
        ["LP-EO-0005"],
        won=False,
        source_id="exp-002",
        note="Second test lost",
    )
    assert r2["cards"]["LP-EO-0005"]["cited"] == 2
    assert r2["cards"]["LP-EO-0005"]["scored"] == 2
    assert r2["cards"]["LP-EO-0005"]["right"] == 1
    assert r2["cards"]["LP-EO-0005"]["wrong"] == 1

    # Verify load_outcomes and desk_rag.library_summary pick it up
    loaded = co.load_outcomes(tmp_path)
    assert loaded["LP-EO-0005"]["right"] == 1 and loaded["LP-EO-0005"]["wrong"] == 1
    (tmp_path / "brand_brain.json").write_text(json.dumps(SCALE_STRONG_BRAIN), encoding="utf-8")
    summary = desk_rag.library_summary(tmp_path)
    assert {o["id"] for o in summary["top_outcomes"]} >= {"LP-EO-0005", "CR-EO-0012"}
