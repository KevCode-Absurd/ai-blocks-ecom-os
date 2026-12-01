"""The generic creative-library builder (core/connect/creative_library.py) on a small synthetic brand: lifetime sums,
the spend floor, media mapping, copy variants, the reconciliation, and that it never overwrites a library it did not
build. Synthetic data only; no network, no client data."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import yaml

from core.connect import creative_library as cl

AGENT = Path(__file__).resolve().parents[2] / "agents" / "d2c-meta-media-buyer"


def _brand(root: Path) -> Path:
    meta, assets = root / "meta", root / "creative_library" / "media" / "assets"
    meta.mkdir(parents=True)
    assets.mkdir(parents=True)
    # three ads over two months: A (video, big), B (carousel, big), C (image, small)
    month = []
    for m, a, sp, imp, pu, pv in [("2026-09", "A", 6000, 60000, 4, 9000), ("2026-10", "A", 4000, 40000, 2, 4000),
                                  ("2026-09", "B", 7000, 50000, 5, 10000), ("2026-10", "C", 900, 9000, 0, 0)]:
        month.append({"month": m, "date_start": f"{m}-01", "date_stop": f"{m}-30", "campaign_id": "k1", "campaign_name": "Prospecting",
                      "adset_id": "s1", "adset_name": "Broad", "ad_id": a, "ad_name": f"ad {a}", "creative_id": f"cr{a}",
                      "spend": sp, "impressions": imp, "link_clicks": imp // 100, "landing_page_views": imp // 120,
                      "add_to_cart": pu * 3, "initiate_checkout": pu * 2, "purchases": pu, "purchase_value": pv,
                      "video_plays": imp if a == "A" else 0, "thruplays": imp // 10 if a == "A" else 0, "reach": imp // 2})
    pd.DataFrame(month).to_csv(meta / "insights_ad_monthly.csv", index=False)
    daily = [{"date_start": f"{r['month']}-05", "month": r["month"], "ad_id": r["ad_id"], "spend": r["spend"], "video_3s_plays": ""}
             for r in month]
    pd.DataFrame(daily).to_csv(meta / "insights_ad_daily.csv", index=False)
    acct = [{"date_start": "2026-09-05", "spend": 13000}, {"date_start": "2026-10-05", "spend": 4900},
            {"date_start": "2026-10-31", "spend": 100}]                        # one later day the ad pull has not reached
    pd.DataFrame(acct).to_csv(meta / "insights_account_daily.csv", index=False)
    pd.DataFrame([{"ad_id": a, "ad_name": f"ad {a}", "status": "ACTIVE", "effective_status": "ACTIVE", "creative_id": f"cr{a}",
                   "objective": "OUTCOME_SALES", "created_time": "2026-08-30T10:00:00+0000"} for a in "ABC"]).to_csv(meta / "ads.csv", index=False)
    afs = {"bodies": [{"text": "Body one"}, {"text": "Body two"}], "titles": [{"text": "Title one"}, {"text": "Title two"}],
           "optimization_type": "DEGREES_OF_FREEDOM", "ad_formats": ["AUTOMATIC_FORMAT"]}
    cards = [{"name": "Card 1", "image_hash": "h1", "call_to_action_type": "SHOP_NOW", "link": "https://x"},
             {"name": "Card 2", "image_hash": "h2", "call_to_action_type": "SHOP_NOW", "link": "https://x"}]
    pd.DataFrame([
        {"ad_id": "A", "format": "video", "primary_text": "Body one ||| Body two", "headline": "Title one ||| Title two",
         "video_ids": "v1,v2", "video_lengths_s": "30.5,", "image_hash": "", "asset_feed_spec_json": json.dumps(afs)},
        {"ad_id": "B", "format": "carousel", "primary_text": "Carousel body", "headline": "", "video_ids": "", "image_hash": "",
         "child_attachments_json": json.dumps(cards)},
        {"ad_id": "C", "format": "single_image", "primary_text": "Small ad", "headline": "Small", "image_hash": "h9"},
    ]).to_csv(meta / "creatives.csv", index=False)
    # Meta's cost per 3-second play for ad A's video asset: 10,000 / 0.5 = 20,000 plays
    pd.DataFrame([{"ad_id": "A", "asset_type": "video", "asset_id": "v1", "spend": 10000, "cost_per_3s_play": 0.5},
                  {"ad_id": "A", "asset_type": "body", "asset_id": "b1", "spend": 10000, "cost_per_3s_play": ""}]).to_csv(
        meta / "insights_ad_lifetime_by_asset.csv", index=False)
    # media: v1 is stored only under the id of the same footage (v9); v2 has a thumbnail; h1 stored, h2 missing
    for name in ("v9.mp4", "v2_picture.jpg", "h1.png", "h9.jpg"):
        (assets / name).write_bytes(b"x")
    pd.DataFrame([{"meta_asset_id": "v1", "asset_kind": "video", "meta_length_s": 30.5, "canonical_asset_id": "v9"}]).to_csv(
        root / "creative_library" / "local_matches.csv", index=False)
    return root


def test_build_selects_maps_and_reconciles(tmp_path):
    root = _brand(tmp_path / "brand")
    r = cl.build(root, min_spend=5000)
    assert r["status"] == "OK" and r["ads_with_spend"] == 3 and r["ads_selected"] == 2
    lib = root / "creative_library"
    life = pd.read_csv(lib / "ad_lifetime.csv", dtype={"ad_id": str}).set_index("ad_id")
    assert life.loc["A", "spend"] == 10000 and life.loc["A", "purchases"] == 6
    assert life.loc["A", "first_spend_month"] == "2026-09" and life.loc["A", "last_spend_month"] == "2026-10"
    assert life.loc["A", "video_3s_plays_derived"] == 20000            # spend / Meta's cost per 3-second play
    assert life.loc["A", "reach"] == 30000                              # largest month (a floor), never the sum
    man = pd.read_csv(lib / "manifest.csv", dtype=str).set_index("ad_id")
    assert list(man.index) == ["A", "B"]                                # by spend, C is under the floor
    assert man.loc["A", "local_files"] == "media/assets/v9.mp4"         # found through the same-footage match
    assert man.loc["A", "media_status"] == "video_downloaded" and "v2" in man.loc["A", "assets_not_stored"]
    assert float(man.loc["A", "hook_rate_3s"]) == 0.2
    assert man.loc["B", "media_type"] == "carousel" and man.loc["B", "media_status"] == "partial"
    assert man.loc["B", "assets_not_stored"] == "h2"
    mon = pd.read_csv(lib / "ad_monthly.csv", dtype={"ad_id": str})
    assert set(mon.ad_id) == {"A", "B"} and mon[mon.ad_id == "A"].month_index.tolist() == [0, 1]
    assert r["reconciliation"]["gap_same_window"] == 0 and r["reconciliation"]["account_days_after_ad_data"]["spend"] == 100
    assert "Reconciliation" in (lib / "README.md").read_text(encoding="utf-8")
    assert json.loads((lib / cl.MARKER).read_text(encoding="utf-8"))["builder"] == cl.BUILDER


def test_copy_library_keeps_every_variant(tmp_path):
    root = _brand(tmp_path / "brand")
    cl.build(root, min_spend=5000)
    c = pd.read_csv(root / "creative_library" / "copy" / "meta_ad_copies.csv", dtype=str)
    a = c[c.ad_id == "A"]
    assert a.variant.tolist() == ["base", "afs_body_2", "afs_title_2"]
    assert a[a.variant == "base"].body.iloc[0] == "Body one" and a[a.variant == "afs_body_2"].body.iloc[0] == "Body two"
    assert c[c.ad_id == "B"].variant.tolist() == ["base", "card_1", "card_2"]
    u = pd.read_csv(root / "creative_library" / "copy" / "unique_copies.csv", dtype=str)
    assert set(u[u.text_type == "body"].text) == {"Body one", "Body two", "Carousel body", "Small ad"}
    assert float(u[u.text == "Body two"].total_spend.iloc[0]) == 10000  # the ad's whole spend counts toward each variant
    assert "Body two" in (root / "creative_library" / "copy" / "ALL_COPIES.md").read_text(encoding="utf-8")


def test_never_overwrites_a_library_it_did_not_build(tmp_path):
    root = _brand(tmp_path / "brand")
    hand = root / "creative_library" / "manifest.csv"
    hand.write_text("ad_id\nhand-made\n", encoding="utf-8")
    r = cl.build(root, min_spend=5000)
    assert r["status"] == "REFUSED"
    assert hand.read_text(encoding="utf-8") == "ad_id\nhand-made\n"
    assert not (root / "creative_library" / "ad_lifetime.csv").exists()


def test_rebuilds_its_own_library(tmp_path):
    root = _brand(tmp_path / "brand")
    assert cl.build(root, min_spend=5000)["ads_selected"] == 2
    assert cl.build(root, min_spend=500)["ads_selected"] == 3         # marker present: rebuilt with the new floor


def test_floor_comes_from_tuning(tmp_path):
    root = _brand(tmp_path / "brand")
    assert cl.build(root)["min_spend"] == 40000                         # pack default: no ad is over it
    (root / "tuning.yaml").write_text("creative:\n  library_min_spend: 5000\n", encoding="utf-8")
    assert cl.build(root)["ads_selected"] == 2


def test_blocked_without_ad_months(tmp_path):
    (tmp_path / "b" / "meta").mkdir(parents=True)
    assert cl.build(tmp_path / "b")["status"] == "BLOCKED"


def test_jobs_build_the_library_first():
    jobs = yaml.safe_load((AGENT / "jobs.yaml").read_text(encoding="utf-8"))["jobs"]
    for name in ("history_review", "weekly_review"):
        step = next(s for s in jobs[name]["steps"] if s["skill"] == "creative-intel")
        assert step["scripts"][0] == "creative_library.py"
    assert (AGENT / "skills" / "creative-intel" / "scripts" / "creative_library.py").exists()


def test_digest_puts_gemini_labels_next_to_results(tmp_path):
    from core.console import creative_digest
    root = _brand(tmp_path / "brand")
    cl.build(root, min_spend=5000)
    lib = root / "creative_library"
    for d, body in (("tags", {"hook_type": "problem_moment", "angle": "safety_protection"}),
                    ("script_beats", {"archetype": "problem_solution", "first_line": "Is your home safe?", "time_to_product_s": 4,
                                      "beats": [{"beat": "hook"}, {"beat": "product_reveal"}, {"beat": "cta"}]})):
        (lib / d).mkdir()
        (lib / d / "v9.json").write_text(json.dumps(body), encoding="utf-8")   # ad A's video is stored as v9
    d = creative_digest.digest(root)
    a = d["library_ads"][0]
    assert a["ad"] == "ad A" and a["hook_type"] == "problem_moment" and a["script_archetype"] == "problem_solution"
    assert a["beats"] == "hook > product_reveal > cta" and a["spend"] == 10000 and a["hook_rate_3s"] == 0.2
    md = creative_digest.markdown(root)
    assert "What Gemini Saw" in md and "problem_moment / safety_protection" in md
    assert creative_digest.digest(tmp_path / "empty") == {} and creative_digest.markdown(tmp_path / "empty") == ""


def test_regression_on_a_few_ads_says_which_parts_did_not_run(tmp_path):
    """Four ads over the floor: the regression still writes every file, empty tables keep their columns, and the
    summary names each part that needs more ads (a young account), instead of an empty file with no reason."""
    import importlib.util
    from core.test.test_young_brand import _brand as young
    root = young(tmp_path / "b")
    spec = importlib.util.spec_from_file_location("_cl_reg", AGENT / "skills/creative-intel/scripts/creative_regression.py")
    reg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reg)
    r = reg.run(str(root), 5000)                         # each synthetic ad spent 6,000 over three months
    assert r["status"] == "OK" and r["ads"] == 4
    assert {"trait_effects", "attention"} <= set(r["skipped_parts"])
    out = root / "outputs" / "creative-intel"
    t = pd.read_csv(out / "trait_effects.csv")
    assert t.empty and {"trait", "roas_ratio", "discovery_fdr10"} <= set(t.columns)
    assert {"hook_quintile", "roas"} <= set(pd.read_csv(out / "hook_quintiles.csv").columns)
