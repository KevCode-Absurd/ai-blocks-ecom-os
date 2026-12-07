"""Tests for Phase 8 Recursive Experimentation Hub & Self-Reflection Loop (T8.6)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from core.console import access, desk_routes, experiment_log_routes
from core.engine import brand_brain, experiment_log, landing_desk
from core.knowledge import card_outcomes
from core.test.test_brand_grounding import _seed_grounding_corpus


def _collect_em_dashes(obj, prefix: str = "root") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, str):
        if "\u2014" in obj:
            hits.append(f"{prefix}: {obj[:90]}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits.extend(_collect_em_dashes(v, f"{prefix}[{i}]"))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            hits.extend(_collect_em_dashes(v, f"{prefix}.{k}"))
    return hits


def _seed_multi_source_brand(root: Path) -> Path:
    _seed_grounding_corpus(root)

    # Clear pre-seeded dummy recursive_experiments from _seed_grounding_corpus if needed?
    # Keep or test separately; here we add CRO winner + Meta ledger winner too.
    landing_desk.upsert_experiment(root, {
        "title": "Pin 30-Day Guarantee Below ATC",
        "hypothesis": "Showing the transit guarantee below Add to Cart lifts PDP conversion rate.",
        "target_section": "hero",
        "variant_desc": "30-day guarantee pill right beneath ATC button",
        "status": "won",
        "lift_pct": 14.2,
        "notes": "Verified +14.2% CVR lift across 1,400 sessions.",
    })

    (root / "outputs" / "desk" / "experiments.json").write_text(json.dumps({
        "experiments": [
            {
                "id": "EX-20261201-0001",
                "kind": "element",
                "title": "Try the morning ritual angle",
                "hypothesis": "Morning ritual framing lifts Meta ROAS by 20%.",
                "status": "finished",
                "metric_label": "ROAS",
                "result": {"verdict": "worked", "note": "Held 4.1x ROAS at scale."},
            }
        ]
    }, indent=2), encoding="utf-8")
    return root


# ------------------------------------------------------------------ Creation & Validation

def test_create_experiment_validation_and_persistence(tmp_path: Path):
    root = tmp_path / "brand_create"
    brand_brain.ensure_structure(root)

    with pytest.raises(ValueError, match="title"):
        experiment_log.create_experiment(root, {"hypothesis": "Missing title"})
    with pytest.raises(ValueError, match="hypothesis"):
        experiment_log.create_experiment(root, {"title": "Missing hypothesis"})
    with pytest.raises(ValueError, match="desk"):
        experiment_log.create_experiment(root, {
            "title": "Bad Desk",
            "hypothesis": "Should fail",
            "desk": "tiktok_unknown",
        })
    with pytest.raises(ValueError, match="mutation_axis"):
        experiment_log.create_experiment(root, {
            "title": "Bad Axis",
            "hypothesis": "Should fail",
            "desk": "meta",
            "mutation_axis": "invalid_axis",
        })
    with pytest.raises(ValueError, match="Parent experiment not found"):
        experiment_log.create_experiment(root, {
            "title": "Bad Parent",
            "hypothesis": "Should fail",
            "parent_experiment_id": "exp_missing",
        })

    created = experiment_log.create_experiment(root, {
        "title": "Hook Test \u2014 Thermal Steam Intro",
        "hypothesis": "Show visible steam in first 2s \u2014 referencing CR-HOOK-0001.",
        "desk": "creative_video",
        "mutation_axis": "hook",
        "status": "running",
        "baseline_ref": "Morning Pour Stoneware Set \u2014 Ad 1",
        "grounded_cards": ["CR-HOOK-0001"],
        "grounded_sources": ["ads_manager"],
        "metric_name": "ROAS",
    }, by="media_buyer")

    assert created["ok"] is True
    exp = created["experiment"]
    assert exp["version"] == 1
    assert exp["lineage_root_id"] == exp["id"]
    assert exp["desk"] == "creative_video"
    assert exp["mutation_axis"] == "hook"
    assert exp["navigate_hash"] == "#creative-video"
    assert 15 <= exp["probability_score"] <= 95
    assert "CR-HOOK-0001" in exp["grounded_cards"]
    assert "playbook_rag" in exp["grounded_sources"]
    assert exp["created_by"] == "media_buyer"
    assert _collect_em_dashes(created) == []

    # Canonical store & append-only events JSONL written atomically without em dashes
    store_file = root / "outputs" / "desk" / "recursive_experiments.json"
    events_file = root / "outputs" / "desk" / "recursive_experiments_events.jsonl"
    assert store_file.is_file()
    assert events_file.is_file()
    assert "\u2014" not in store_file.read_text(encoding="utf-8")
    assert "\u2014" not in events_file.read_text(encoding="utf-8")
    events = [json.loads(ln) for ln in events_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(events) == 1 and events[0]["event_type"] == "created"


# ------------------------------------------------------------------ Recursive Lineage v1 -> v2 -> v3

def test_recursive_lineage_v1_to_v2_to_v3_and_iterate_from_winner(tmp_path: Path):
    root = tmp_path / "brand_lineage"
    brand_brain.ensure_structure(root)

    # Create v1
    r1 = experiment_log.create_experiment(root, {
        "title": "Stoneware Heat Retention Static",
        "hypothesis": "Lead with 'Still warm on your last sip' headline.",
        "desk": "creative_static",
        "mutation_axis": "headline",
        "status": "running",
        "baseline_ref": "Kiln-Fired Mug Set 4:5 Studio",
        "grounded_cards": ["CR-COPY-0001"],
    })
    v1 = r1["experiment"]
    assert v1["version"] == 1

    # Cannot iterate before winning
    with pytest.raises(ValueError, match="won"):
        experiment_log.iterate_from_winner(root, v1["id"])

    # v1 wins
    ver1 = experiment_log.record_verdict(root, v1["id"], {
        "status": "won",
        "observed_value": "4.6x ROAS",
        "sample_size": 42,
        "lift_pct": 24.5,
        "learnings": "Heat-retention headline beat generic gift framing.",
    })
    assert ver1["ok"] is True
    assert 2 <= len(ver1["next_mutations"]) <= 3

    # Iterate v1 -> v2 (keeps winning baseline_ref constant, mutates 1 axis)
    it2 = experiment_log.iterate_from_winner(root, v1["id"], mutation_axis="visual_lever", by="owner")
    assert it2["ok"] is True
    assert it2["navigate_hash"] == "#creative-static"
    v2 = it2["experiment"]
    assert v2["version"] == 2
    assert v2["parent_experiment_id"] == v1["id"]
    assert v2["lineage_root_id"] == v1["id"]
    assert v2["baseline_ref"] == v1["baseline_ref"]
    assert v2["mutation_axis"] == "visual_lever"
    assert v2["status"] == "draft"
    assert v2["probability_score"] > v1["probability_score"]

    # v2 runs and wins
    experiment_log.record_verdict(root, v2["id"], {"status": "running"})
    experiment_log.record_verdict(root, v2["id"], {
        "status": "won",
        "observed_value": "5.3x ROAS",
        "sample_size": 58,
        "lift_pct": 15.2,
        "learnings": "Macro steam rim shot lifted CTR and maintained ROAS.",
    })

    # Iterate v2 -> v3 (auto-picks next complementary single variable)
    it3 = experiment_log.iterate_from_winner(root, v2["id"], by="owner")
    v3 = it3["experiment"]
    assert v3["version"] == 3
    assert v3["parent_experiment_id"] == v2["id"]
    assert v3["lineage_root_id"] == v1["id"]
    assert v3["baseline_ref"] == v1["baseline_ref"]
    assert v3["mutation_axis"] != v2["mutation_axis"]
    assert v3["mutation_axis"] in experiment_log.MUTATION_AXES

    hub = experiment_log.get_experiment_hub(root)
    assert hub["summary"]["total"] == 3
    assert hub["summary"]["won_count"] == 2
    assert hub["summary"]["max_lineage_depth"] == 3
    assert len(hub["lineage_trees"]) == 1
    tree = hub["lineage_trees"][0]
    assert tree["depth"] == 3
    assert [n["version"] for n in tree["chain"]] == [1, 2, 3]
    assert [n["id"] for n in tree["chain"]] == [v1["id"], v2["id"], v3["id"]]
    assert _collect_em_dashes(hub) == []


# ------------------------------------------------------------------ Deterministic Probability Scoring

def test_deterministic_probability_score_and_clamping(tmp_path: Path):
    root = tmp_path / "brand_prob"
    brand_brain.ensure_structure(root)

    # Cold start determinism
    s1, r1 = experiment_log.compute_probability_score(
        root, desk="creative_video", mutation_axis="hook", grounded_cards=["CR-HOOK-0001"]
    )
    s2, r2 = experiment_log.compute_probability_score(
        root, desk="creative_video", mutation_axis="hook", grounded_cards=["CR-HOOK-0001"]
    )
    assert (s1, r1) == (s2, r2)
    assert 15 <= s1 <= 95
    assert "\u2014" not in r1

    # Seed winning parent + winning axis/desk history + positive card outcomes -> boosts score
    won_parent = experiment_log.create_experiment(root, {
        "title": "Parent Winner",
        "hypothesis": "Winning hook baseline",
        "desk": "creative_video",
        "mutation_axis": "hook",
        "status": "running",
        "grounded_cards": ["CR-HOOK-0001"],
    })["experiment"]
    experiment_log.record_verdict(root, won_parent["id"], {
        "status": "won",
        "observed_value": "4.5x",
        "sample_size": 30,
        "lift_pct": 18.0,
        "learnings": "Strong hook.",
    })
    for i in range(4):
        card_outcomes.record_experiment_outcome(
            root, ["CR-HOOK-0001"], won=True, source_id=f"hist_{i}", note="worked"
        )

    boosted, r_boost = experiment_log.compute_probability_score(
        root,
        desk="creative_video",
        mutation_axis="hook",
        parent_experiment_id=won_parent["id"],
        grounded_cards=["CR-HOOK-0001"],
    )
    assert boosted > s1
    assert "+15" in r_boost
    assert 15 <= boosted <= 95

    # Extreme losing history + losing card outcomes clamps cleanly at >= 15
    bad_exps = [
        {
            "id": f"bad_{i}",
            "title": f"Loss {i}",
            "hypothesis": "Failed",
            "desk": "meta",
            "mutation_axis": "cta_button",
            "status": "lost",
        }
        for i in range(6)
    ]
    for i in range(20):
        card_outcomes.record_experiment_outcome(
            root, ["MB-BAD-0001"], won=False, source_id=f"bad_card_{i}", note="failed"
        )
    low_score, r_low = experiment_log.compute_probability_score(
        root,
        desk="meta",
        mutation_axis="cta_button",
        grounded_cards=["MB-BAD-0001"],
        experiments=bad_exps,
    )
    assert low_score == 15
    assert "clamped" in r_low
    assert "\u2014" not in r_low


# ------------------------------------------------------------------ Record Verdict Side-Effects & Brand Wall

def test_record_verdict_updates_card_outcomes_recent_changes_and_respects_brand_wall(tmp_path: Path):
    root = tmp_path / "brand_a"
    sibling = tmp_path / "brand_b"
    brand_brain.ensure_structure(root)
    brand_brain.ensure_structure(sibling)
    (sibling / "brand_brain" / "recent-changes.md").write_text("# Sibling Untouched\n", encoding="utf-8")
    sibling_before = (sibling / "brand_brain" / "recent-changes.md").read_text(encoding="utf-8")

    e_win = experiment_log.create_experiment(root, {
        "title": "Offer Framing Test \u2014 Transit Guarantee",
        "hypothesis": "Highlight double-walled transit replacement guarantee per LP-CRO-0001 and CR-OFFER-0002.",
        "desk": "landing_cro",
        "mutation_axis": "offer_framing",
        "status": "running",
        "baseline_ref": "PDP Hero Above Fold",
        "grounded_cards": ["LP-CRO-0001", "CR-OFFER-0002"],
    })["experiment"]

    res1 = experiment_log.record_verdict(root, e_win["id"], {
        "status": "won",
        "observed_value": "4.2% CVR",
        "sample_size": 950,
        "lift_pct": 19.4,
        "learnings": "Guarantee under ATC reduced checkout drop-off \u2014 keep permanent.",
    }, by="owner")
    assert res1["ok"] is True
    assert res1["card_outcomes_updated"] == 2
    assert res1["recent_change_logged"] is True
    assert 2 <= len(res1["next_mutations"]) <= 3
    assert _collect_em_dashes(res1) == []

    # Verify card_outcomes.json updated accurately
    outcomes = card_outcomes.load_outcomes(root)
    assert outcomes["LP-CRO-0001"]["right"] == 1 and outcomes["LP-CRO-0001"]["wrong"] == 0
    assert outcomes["CR-OFFER-0002"]["right"] == 1 and outcomes["CR-OFFER-0002"]["wrong"] == 0

    # Verify brand_brain/recent-changes.md updated cleanly without em dashes
    rc_path = root / "brand_brain" / "recent-changes.md"
    rc_text = rc_path.read_text(encoding="utf-8")
    assert "Experiment Win" in rc_text
    assert "Offer Framing Test" in rc_text
    assert "\u2014" not in rc_text

    # Idempotency: re-recording verdict on already-won experiment must NOT double-increment or re-log
    res2 = experiment_log.record_verdict(root, e_win["id"], {
        "status": "won",
        "learnings": "Updated wording only.",
    }, by="owner")
    assert res2["card_outcomes_updated"] == 0
    assert res2["recent_change_logged"] is False
    outcomes_after = card_outcomes.load_outcomes(root)
    assert outcomes_after["LP-CRO-0001"]["right"] == 1
    assert rc_path.read_text(encoding="utf-8").count("Offer Framing Test") == 1

    # Loss verdict updates 'wrong' count and does not propose winner follow-ups
    e_loss = experiment_log.create_experiment(root, {
        "title": "Pop-up Discount Wheel",
        "hypothesis": "Spin wheel lifts email opt-in without hurting CVR.",
        "desk": "offers",
        "mutation_axis": "offer_framing",
        "status": "running",
        "grounded_cards": ["LP-CRO-0001"],
    })["experiment"]
    res_loss = experiment_log.record_verdict(root, e_loss["id"], {
        "status": "lost",
        "observed_value": "2.1% CVR",
        "sample_size": 600,
        "lift_pct": -11.5,
        "learnings": "Discount wheel cheapened brand perception.",
    })
    assert res_loss["card_outcomes_updated"] == 1
    assert res_loss["recent_change_logged"] is True
    assert res_loss["next_mutations"] == []
    outcomes_final = card_outcomes.load_outcomes(root)
    assert outcomes_final["LP-CRO-0001"]["right"] == 1
    assert outcomes_final["LP-CRO-0001"]["wrong"] == 1
    assert "Experiment Loss" in rc_path.read_text(encoding="utf-8")

    # Sibling brand completely untouched (brand wall intact)
    assert (sibling / "brand_brain" / "recent-changes.md").read_text(encoding="utf-8") == sibling_before
    assert not (sibling / "outputs").exists()


# ------------------------------------------------------------------ Baselines, RAG Fallback & Hub

def test_proven_winners_discovery_and_suggest_next_mutations_with_and_without_rag(tmp_path: Path, monkeypatch):
    root = _seed_multi_source_brand(tmp_path / "solis")

    winners = experiment_log._discover_proven_winners(root)
    sources_found = {w["source"] for w in winners}
    assert "ads_manager" in sources_found
    assert "cro_tracker" in sources_found
    assert "meta_ledger" in sources_found
    assert "experiment_log" in sources_found
    assert _collect_em_dashes(winners) == []

    # With real core.knowledge.desk_rag
    muts_rag = experiment_log.suggest_next_mutations(root, limit=8)
    assert 1 <= len(muts_rag) <= 8
    scores = [m["probability_score"] for m in muts_rag]
    assert scores == sorted(scores, reverse=True)
    assert all(m["navigate_hash"].startswith("#") for m in muts_rag)
    assert _collect_em_dashes(muts_rag) == []

    # Graceful fallback when core.knowledge.desk_rag is unavailable
    monkeypatch.setitem(sys.modules, "core.knowledge.desk_rag", None)
    muts_offline = experiment_log.suggest_next_mutations(root, limit=6)
    assert len(muts_offline) == 6
    scores_off = [m["probability_score"] for m in muts_offline]
    assert scores_off == sorted(scores_off, reverse=True)
    assert _collect_em_dashes(muts_offline) == []


def test_experiment_log_routes_and_hub_end_to_end(tmp_path: Path):
    root = _seed_multi_source_brand(tmp_path / "solis_routes")

    # Verify routes registered by importing experiment_log_routes
    for gp in ("desk/experiment-log",):
        assert gp in desk_routes.GET
        assert getattr(desk_routes.GET[gp], "nocache", False) is True
    for pp in ("desk/experiment-log/create", "desk/experiment-log/verdict", "desk/experiment-log/iterate"):
        assert pp in desk_routes.POST
        assert access.needed(pp, {}) == "editor"

    # GET hub directly via route handler and desk_routes
    hub_direct = experiment_log_routes.get_experiment_log_hub(root, {}, {"by": "owner"})
    hub_route = desk_routes.handle_get(root, "desk/experiment-log", {}, {"by": "owner"})
    assert hub_direct["summary"]["total"] == hub_route["summary"]["total"]
    for key in (
        "as_of", "desks", "mutation_axes", "summary", "proven_winners",
        "ranked_next_mutations", "experiments", "lineage_trees", "axis_win_rates", "top_rag_cards",
    ):
        assert key in hub_route

    # POST create via route handler
    c_res = desk_routes.handle_post(
        root,
        "desk/experiment-log/create",
        {
            "title": "AEO FAQ Schema on Mug PDP",
            "hypothesis": "Adding structured FAQ schema increases AI citation rate.",
            "desk": "seo_aeo",
            "mutation_axis": "aeo_schema",
            "status": "running",
            "baseline_ref": "Solis Stoneware Mug Set PDP",
            "grounded_cards": ["SA-AEO-0001"],
        },
        {"by": "editor@example.com"},
    )
    assert c_res["ok"] is True
    eid = c_res["experiment"]["id"]
    assert c_res["experiment"]["navigate_hash"] == "#seo-geo"

    # Missing exp_id / parent_id raises ValueError cleanly
    with pytest.raises(ValueError, match="exp_id"):
        experiment_log_routes.post_experiment_log_verdict(root, {"status": "won"}, {"by": "owner"})
    with pytest.raises(ValueError, match="parent_id"):
        experiment_log_routes.post_experiment_log_iterate(root, {}, {"by": "owner"})

    # POST verdict won via route handler
    v_res = desk_routes.handle_post(
        root,
        "desk/experiment-log/verdict",
        {
            "exp_id": eid,
            "status": "won",
            "observed_value": "42% mention rate",
            "sample_size": 50,
            "lift_pct": 16.0,
            "learnings": "FAQ schema lifted Perplexity and ChatGPT citations.",
        },
        {"by": "owner"},
    )
    assert v_res["ok"] is True
    assert v_res["card_outcomes_updated"] == 1
    assert v_res["recent_change_logged"] is True
    assert len(v_res["next_mutations"]) >= 2

    # POST iterate via route handler
    i_res = desk_routes.handle_post(
        root,
        "desk/experiment-log/iterate",
        {"parent_id": eid, "mutation_axis": "headline"},
        {"by": "owner"},
    )
    assert i_res["ok"] is True
    assert i_res["experiment"]["version"] == 2
    assert i_res["experiment"]["parent_experiment_id"] == eid
    assert i_res["experiment"]["baseline_ref"] == "Solis Stoneware Mug Set PDP"
    assert i_res["navigate_hash"] == "#seo-geo"

    final_hub = desk_routes.handle_get(root, "desk/experiment-log", {}, {"by": "owner"})
    assert final_hub["summary"]["max_lineage_depth"] >= 2
    assert len(final_hub["axis_win_rates"]) >= 1
    assert len(final_hub["top_rag_cards"]) >= 1
    assert _collect_em_dashes(final_hub) == []
