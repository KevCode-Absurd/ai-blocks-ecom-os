"""Export the run's tables for the owner dashboard as two JSON files.

outputs/dashboard/desk_data.json   real data (Meta API, store aggregates, owner tracker) + agent outputs
outputs/dashboard/desk_sample.json SIMULATED order-line outputs (gateway products, next purchase, paths)

Each file is {"tables": {name: [rows...]}, "meta": [...]}. The dashboard reads one table per
dataset with a loader, so every figure on the page traces back to a named table here.

    python agents/d2c-meta-media-buyer/skills/record-keeper/scripts/export_dashboard.py clients/brand-01
"""

from __future__ import annotations

import json
import math
import sys
from collections import Counter
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))
from core.engine.workspace import AGENT_DIR, Workspace  # noqa: E402
from core.knowledge.card_retriever import Retriever, load_cards  # noqa: E402


def clean(v):
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, dict):
        return {k: clean(x) for k, x in v.items()}
    return v


def rows(df: pd.DataFrame | None, cols: list[str] | None = None, rnd: int = 4) -> list[dict]:
    if df is None:
        return []
    if cols:
        df = df[[c for c in cols if c in df.columns]]
    return [clean(r) for r in json.loads(df.round(rnd).to_json(orient="records"))]


def rd(ws, rel):
    p = ws.outputs / rel
    if not p.exists():
        return None
    if p.suffix == ".json":
        return json.loads(p.read_text(encoding="utf-8"))
    try:
        return pd.read_csv(p)
    except pd.errors.EmptyDataError:  # a step that found nothing wrote a file with no columns: same as missing
        return None


def run(path: str) -> dict:
    ws = Workspace(path)
    out = ws.outputs / "dashboard"
    out.mkdir(parents=True, exist_ok=True)
    T: dict[str, list] = {}

    m = rd(ws, "data-analyst/retro_monthly.csv")
    tl = rd(ws, "data-analyst/timeline.csv")
    if m is not None and tl is not None:
        m = m.merge(tl[["month"] + [c for c in ("cpm", "ctr", "live_campaigns", "live_ads", "new_ads", "events") if c in tl]], on="month", how="left")
    T["monthly"] = rows(m, ["month", "meta_spend", "meta_purchases", "meta_value", "meta_roas", "meta_cpa", "sales", "orders", "gp", "gp_ratio",
                            "gp_ratio_used", "ratio_tag", "breakeven_roas", "poas_meta_claim", "poas_blended_all_ads", "mer_all_ads", "google_spend",
                            "total_sales", "new_customers", "repeat_customers", "meta_share_of_orders_pct", "roas_trap", "cpm", "ctr",
                            "live_campaigns", "live_ads", "new_ads", "events"])
    c = rd(ws, "data-analyst/retro_campaigns.csv")
    if c is not None:
        c = c.sort_values("lifetime_spend", ascending=False)
        c["status"] = c.last_month.map(lambda x: "running" if x == c.last_month.max() else "ended")
    T["campaigns"] = rows(c, ["campaign_id", "campaign_name", "focus", "margin_basis", "first_month", "last_month", "status", "months_active",
                              "lifetime_spend", "lifetime_purchases", "lifetime_value", "lifetime_roas", "lifetime_poas", "lifetime_gp_after_ads", "lifetime_roas_trap",
                              "last_12m_spend", "last_12m_roas", "last_12m_poas", "last_12m_gp_after_ads", "last_12m_roas_trap",
                              "last_3m_spend", "last_3m_roas", "last_3m_poas", "last_3m_gp_after_ads", "last_3m_roas_trap"], 3)
    for w in ("last_12m", "lifetime"):
        a = rd(ws, f"data-analyst/slices_age_gender_{w}.csv")
        if a is not None:
            a["cell"] = a.gender.str.title() + " " + a.age.astype(str)
            a["window"] = w
            T.setdefault("audiences", []).extend(rows(a, ["window", "cell", "gender", "age", "spend", "purchases", "purchase_value", "spend_share",
                                                         "value_share", "roas", "cpa", "return_index", "est_poas", "verdict", "small"]))
    p = rd(ws, "data-analyst/slices_placement_last_12m.csv")
    if p is not None:
        p["placement"] = (p.publisher_platform.str.replace("_", " ").str.title() + " · " + p.platform_position.str.replace("_", " "))
        T["placements"] = rows(p[p.spend_share >= 0.005], ["placement", "spend", "purchases", "purchase_value", "spend_share", "value_share", "roas", "cpa",
                                                           "return_index", "est_poas", "verdict"])
    af = rd(ws, "data-analyst/slices_age_gender_format.csv")
    if af is not None:
        T["audience_format"] = rows(af[~af.small], ["gender", "age", "fmt", "spend", "purchases", "purchase_value", "roas", "cpa", "spend_share"])

    ca = rd(ws, "creative-intel/creative_ads.csv")
    if ca is not None:
        T["creative_ads"] = rows(ca.sort_values("spend", ascending=False).head(150),
                                 ["ad_id", "ad_name", "format", "product", "first_month", "last_month", "months_live", "spend", "purchases", "purchase_value",
                                  "roas", "poas", "gp_after_ads", "ctr", "hook_rate", "hold_rate", "cpm", "ctr_half_life_months"])
    cs = rd(ws, "creative-intel/creative_stats.json") or {}
    T["creative_formats"] = rows(pd.DataFrame(cs.get("by_format", [])))
    T["creative_traits"] = rows(pd.DataFrame(cs.get("trait_performance", [])))
    T["launches"] = rows(pd.DataFrame(cs.get("new_ads_per_month_last_12", [])))

    tk = rd(ws, "decision-planner/tickets.json") or {"tickets": []}
    T["tickets"] = [clean({
        "ticket_id": t["ticket_id"], "action": t["action"], "level": t.get("level"), "entity": t.get("entity_name"),
        "current_daily": t.get("current_daily_budget"), "proposed_daily": t.get("proposed_daily_budget"), "why": t.get("why"),
        "gp_at_stake_per_month": t.get("gp_at_stake_per_month"), "confidence": t.get("confidence"),
        "rollback": t.get("rollback_trigger"), "test": t.get("test"), "verdict": t["validator"]["verdict"],
        "blocked_by": "; ".join(f"{c['rule']}: {c['reason']}" for c in t["validator"]["checks"] if c["status"] == "BLOCK"),
        "checks_passed": sum(c["status"] == "PASS" for c in t["validator"]["checks"]),
        "cards": ", ".join(t.get("cards", [])), "margin_mode": t.get("evidence", {}).get("margin_mode"),
    }) for t in tk["tickets"]]

    ls = rd(ws, "decision-planner/lessons.json") or {"lessons": []}
    for le in ls["lessons"]:
        if le["lesson"] == "sale windows":
            T["sale_windows"] = [clean({"event": e["event"], "type": e["type"], "spend_per_day": e["during"]["spend_per_day"],
                                        "roas": e["during"]["roas"], "roas_14d_before": e["before"]["roas"], "roas_14d_after": e["after"]["roas"],
                                        "spend_lift": e["spend_lift"], "roas_lift": e["roas_lift"], "purchases": e["during"]["purchases"]})
                                 for e in le["events"]]
        elif le["lesson"] == "scaling":
            T["scaling_summary"] = [clean({k: v for k, v in le.items() if k != "examples"})]
            T["scale_examples"] = [clean(e) for e in le.get("examples", [])]
        elif le["lesson"] == "slow kills":
            T["slow_kills"] = [clean(e) for e in le.get("examples", [])]
            T["slow_kills_total"] = [clean({k: v for k, v in le.items() if k != "examples"})]
    sk = rd(ws, "decision-planner/slow_kills.csv")
    if sk is not None:
        T["slow_kills"] = rows(sk.head(15))

    sg = rd(ws, "signal-qa/signal.json") or {}
    T["signal"] = [clean({"level": f["level"], "finding": f["text"]}) for f in sg.get("findings", [])]
    T["signal_status"] = [{"status": sg.get("status")}]
    mvs = rd(ws, "signal-qa/meta_vs_store_monthly.csv")
    au = rd(ws, "account-auditor/audit.json") or {}
    T["audit"] = [clean({"area": a["area"], "check": a["check"], "finding": a["finding"], "severity": a["severity"],
                         "rupees_per_month": a.get("rupees_per_month")}) for a in au.get("checks", [])]
    tp = rd(ws, "experiment-manager/test_plan.json") or {}
    T["test_plan"] = rows(pd.DataFrame(tp.get("creative_batches", [])))
    T["test_basics"] = [clean({k: tp.get(k) for k in ("spend_per_day", "purchases_per_week", "cpa", "landing_page_views_per_day", "lpv_to_purchase_cvr")})]

    rdy = rd(ws, "readiness.json") or {"inputs": {}}
    T["data_status"] = [clean({"input": k, "label": v["label"], "status": v["status"], "effect": v.get("effect"),
                               "question": v.get("ask", {}).get("question"), "why": v.get("ask", {}).get("why"),
                               "unlocks": ", ".join(v.get("unlocks", [])), "needed_by": ", ".join(v.get("needed_by", []))})
                        for k, v in rdy["inputs"].items()]

    # decision replay: every past budget / pause / launch call and what happened next
    rs = rd(ws, "decision-planner/replay_summary.json") or {}
    T["decision_scorecard"] = [clean({"action": a, "n": v["n"], **{f"v_{k}": n for k, n in v["verdicts"].items()},
                                      **{k: v.get(k) for k in ("gp_change_7d_total", "median_marginal_roas", "median_days_late",
                                                               "gp_lost_while_late_total", "median_first14_roas")}})
                               for a, v in rs.get("scorecard", {}).items()]
    T["decision_by_quarter"] = [clean({"quarter": q, "action": a, **v}) for q, d in rs.get("by_quarter", {}).items() for a, v in d.items()]
    ev = rd(ws, "decision-planner/replay_events.csv")
    T["decisions"] = rows(ev, ["day", "action", "campaign_name", "actor", "change_pct", "old_budget", "new_budget", "pre_spend", "pre_roas",
                               "post_spend", "post_roas", "acct_roas_change", "marginal_roas", "gp_change_7d", "pre14_roas", "days_late",
                               "gp_lost_while_late", "first14_roas", "lifetime_roas", "lifetime_gp", "verdict"], 3)
    # scenarios and sensitivity
    sc = rd(ws, "decision-planner/scenarios_summary.json") or {}
    rc = sc.get("response_curve", {})
    T["response_band"] = [clean(r) for r in rc.get("by_elasticity", [])]
    T["response_fits"] = [clean({"fit": k, "elasticity": (v or {}).get("b", {}).get("b"), "lo": (v or {}).get("b", {}).get("lo"),
                                 "hi": (v or {}).get("b", {}).get("hi"), "n": (v or {}).get("n"), "r2": (v or {}).get("r2")})
                          for k, v in rc.get("data_fits", {}).items() if v]
    T["response_note"] = [clean({"verdict": rc.get("robust_verdict"), "why_not_trusted": rc.get("why_not_trusted"), "next_test": rc.get("next_test"),
                                 **{f"now_{k}": v for k, v in rc.get("now", {}).items()}, **{f"base_{k}": v for k, v in sc.get("last_12m_base", {}).items()}})]
    T["spend_scenarios"] = rows(rd(ws, "decision-planner/spend_scenarios.csv"))
    T["sensitivity"] = rows(rd(ws, "decision-planner/sensitivity.csv"))
    T["reallocation"] = rows(rd(ws, "decision-planner/reallocation.csv"))
    # creative regression
    T["creative_traits_tested"] = rows(rd(ws, "creative-intel/trait_effects.csv"), None, 3)
    T["hook_quintiles"] = rows(rd(ws, "creative-intel/hook_quintiles.csv"))
    T["creative_fatigue"] = rows(rd(ws, "creative-intel/fatigue.csv"), None, 3)
    sa = rd(ws, "creative-intel/ads_scored.csv")
    tagcols = [c for c in (sa.columns if sa is not None else []) if c.startswith("tag_") and c not in ("tag_transcript",)]
    T["creative_scored"] = rows(None if sa is None else sa.sort_values("spend", ascending=False),
                                ["ad_id", "ad_name", "campaign_name", "role", "format", "product_category", "first_month", "last_month", "spend", "purchases",
                                 "purchase_value", "roas", "cpa", "est_gp", "est_poas", "cpm", "ctr", "cvr", "hook_rate", "hold_rate", "hook_def",
                                 "video_length_s", "copy_words", "copy_discount_pct", "copy_occasion", "headline", "primary_text"] + tagcols, 4)
    cr = rd(ws, "creative-intel/creative_regression.json") or {}
    fd = cr.get("funnel_decomposition", {})
    T["funnel_decomp"] = [clean({"part": k, "share": v}) for k, v in fd.get("share_of_cpa_variation", {}).items()]
    att = cr.get("attention", {})
    T["attention_model"] = [clean({"outcome": k, "hook_b": v["hook_z"]["b"], "hook_p": v["hook_z"]["p"], "hold_b": v["hold_z"]["b"],
                                   "hold_p": v["hold_z"]["p"], "n": v.get("n"), "r2": v.get("r2")}) for k, v in att.items()
                            if isinstance(v, dict) and "hook_z" in v]
    # deep creative pass + audiences
    T["creative_profiles"] = rows(rd(ws, "creative-intel/deep/creative_profiles.csv"), None, 4)
    T["hook_quadrants"] = rows(rd(ws, "creative-intel/deep/hook_quadrants.csv"), None, 4)
    T["segment_traits"] = rows(rd(ws, "creative-intel/deep/segment_traits.csv"), None, 3)
    T["placement_traits"] = rows(rd(ws, "creative-intel/deep/placement_traits.csv"), None, 3)
    T["script_beats"] = rows(rd(ws, "creative-intel/deep/script_beats_compare.csv"), None, 2)
    T["script_sequences"] = rows(rd(ws, "creative-intel/deep/script_sequences.csv"), None, 2)
    st = rd(ws, "creative-intel/deep/script_template.json") or {}
    T["script_template"] = [clean(b) for b in st.get("beats_in_order", [])]
    T["script_timings"] = [clean({"measure": k, "top_third": v.get("top"), "bottom_third": v.get("bottom")})
                           for k, v in st.get("timings_top_vs_bottom", {}).items()]
    T["script_examples"] = [clean(x) for x in st.get("example_top_ads", [])]
    T["length_curve"] = rows(rd(ws, "creative-intel/deep/length_curve.csv"), None, 4)
    T["copy_same_media"] = rows(rd(ws, "creative-intel/deep/copy_same_media.csv"),
                                ["media", "ads", "spend", "index", "vs_same_media", "text_start"], 2)
    T["copy_variants"] = rows(rd(ws, "creative-intel/deep/copy_variants.csv"),
                              ["kind", "asset_hash", "ads", "spend", "roas", "vs_same_ad", "inferred_share", "text_start"], 2)
    cm = rd(ws, "creative-intel/deep/copy_models.json") or {}
    flat = []
    for test, v in cm.items():
        if test == "how_to_read":
            continue
        for sub, vv in ((v.items() if isinstance(v, dict) and "status" not in v else [("", v)])):
            for e in (vv or {}).get("effects", []) if isinstance(vv, dict) else []:
                flat.append(clean({"test": test.replace("_", " ") + (f" ({sub})" if sub else ""), **e}))
    T["copy_effects"] = flat
    ds = rd(ws, "creative-intel/deep/deep_summary.json") or {}
    T["length_note"] = [clean({"reading": (ds.get("length") or {}).get("reading"), "video_ads": (ds.get("length") or {}).get("video_ads")})]
    T["audience_effects"] = rows(rd(ws, "data-analyst/audience_effects.csv"), None, 3)
    T["audience_by_year"] = rows(rd(ws, "data-analyst/audience_by_year.csv"), None, 3)
    from core.engine.tuning import Tuning
    T["tuning"] = [clean({**r, "value": json.dumps(r["value"]), "default": json.dumps(r["default"])}) for r in Tuning(ws.root).table()]

    # knowledge library + how it is built
    cards = load_cards()
    r = Retriever(cards, ws.brain())
    src_name = {"bluesense.jsonl": "Public practitioner videos", "practitioner.jsonl": "Practitioner library", "founder.jsonl": "Founder rules", "youtube_extra.jsonl": "Public practitioner videos"}
    cnt = Counter((src_name.get(c["_file"], c["_file"]), c["skill"]) for c in cards)
    T["cards_by_skill"] = [{"source": s, "skill": k, "cards": n} for (s, k), n in sorted(cnt.items())]
    T["cards_filter"] = [clean(r.stats() | {"brand_filter": json.dumps(r.filter)})]
    man = rd(ws, "run_manifest.json") or {"steps": []}
    used = {cid for s in man["steps"] for cid in s.get("cards", [])}
    by_id = {c["id"]: c for c in cards}
    T["cards_used"] = [clean({"id": i, "skill": by_id[i]["skill"], "title": by_id[i]["title"], "claim": by_id[i]["claim"],
                              "source": src_name.get(by_id[i]["_file"], by_id[i]["_file"]), "url": by_id[i]["source"].get("url"),
                              "era": by_id[i]["platform_era"], "authority": by_id[i]["authority_tier"]}) for i in sorted(used) if i in by_id]
    jobs = yaml.safe_load((AGENT_DIR / "jobs.yaml").read_text(encoding="utf-8"))["jobs"]["history_review"]["steps"]
    T["build_steps"] = [{"order": i + 1, "skill": s["skill"], "scripts": ", ".join(s.get("scripts", [])),
                         "status": next((("ran" if all(x.get("ok") for x in st["scripts"]) else "partly ran") for st in man["steps"] if st["skill"] == s["skill"]), "not run"),
                         "cards_given": next((len(st.get("cards", [])) for st in man["steps"] if st["skill"] == s["skill"]), 0)} for i, s in enumerate(jobs)]

    # what-if inputs
    T["store_monthly"] = rows(ws.csv("inputs/store_monthly.csv"))
    T["category_sales"] = rows(ws.csv("inputs/sales_by_category_monthly.csv"))
    T["margins_default"] = rows(ws.csv("inputs/category_margins.csv"))
    T["costs_default"] = rows(ws.csv("inputs/cost_assumptions.csv"))
    T["targets_2026"] = rows(ws.csv("inputs/business_tracker/targets_2026.csv"))

    meta = [{"label": "Built by", "value": "agents/d2c-meta-media-buyer/skills/record-keeper/scripts/export_dashboard.py"},
            {"label": "Margin tier", "value": ws.margin_mode()},
            {"label": "Margins", "value": "; ".join(sorted(set(cm_basis.basis.astype(str)))) if (cm_basis := ws.csv("inputs/category_margins.csv")) is not None and "basis" in cm_basis else "none"},
            {"label": "Run", "value": man.get("run_id", "")}]
    S = {"gateways": rows(rd(ws, "data-analyst/ltv_gateway_by_type.csv")),
         "next_purchase": rows(None if (tr := rd(ws, "data-analyst/ltv_transitions_by_type.csv")) is None else tr.head(60)),
         "paths": rows(rd(ws, "data-analyst/ltv_paths_xyz.csv")),
         "summary": [clean({k: v for k, v in (rd(ws, "data-analyst/ltv_summary.json") or {}).items() if not isinstance(v, (list, dict))})]}
    _, orders_kind = ws.order_lines()
    if orders_kind == "real":
        # Real customers: the repeat tables live with everything else, and the sample file goes away.
        T.update(S)
        meta.append({"label": "Orders", "value": "Real order lines (inputs/order_lines.csv)"})
        (out / "desk_sample.json").unlink(missing_ok=True)
    else:
        smeta = [{"label": "SIMULATED", "value": "Order lines built by core/engine/simulate_orders.py from store aggregates and the owner's new-vs-repeat counts; not real customers."}]
        (out / "desk_sample.json").write_text(json.dumps({"tables": S, "meta": smeta}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (out / "desk_data.json").write_text(json.dumps({"tables": T, "meta": meta}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {"status": "OK", "tables": {k: len(v) for k, v in T.items()}, "sample_tables": {k: len(v) for k, v in S.items()},
            "orders": orders_kind, "bytes": [(out / f).stat().st_size for f in ("desk_data.json", "desk_sample.json") if (out / f).exists()]}


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2))
