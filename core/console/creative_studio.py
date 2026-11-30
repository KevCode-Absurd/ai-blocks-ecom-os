"""Two-Way Creative Strategy Studio & 2-Year Gemini Creative Analyzer (PRD-two-way-playbooks-creative-studio-v5.md).

Reverse-engineers what creatives a brand should build next from 1–2 years of ad performance, visual element tags,
demographics, category margins, and all 11 Living Brand Playbooks:
  1. 2-Year Creative Analysis (statistical visual-element ROAS lifts + Gemini synthesis of drivers & customer avatars)
  2. Generate 5 Ready-to-Test Creative Campaigns (format, avatar demographics + psychographics, winning elements,
     bare-bones script, Existing-vs-New campaign recommendation, ABO/CBO, objective)
  3. 1-Click Agency-Ready Creative Designer Brief (Markdown copy / download)
  4. Closed-Loop Drop-In: drop finished creative(s) or Drive link directly onto a test campaign card -> launches
     Autonomous Launch pre-loaded with 100% of that campaign's strategy context ready for 1-click publish.

Routes:
  GET  /api/desk/studio/state      latest 2-year analysis, element lifts, saved 5 test campaigns
  POST /api/desk/studio/analyze    run 24-month element ROAS analysis + Gemini synthesis
  POST /api/desk/studio/generate   generate 5 distinct creative test campaigns from all 11 Playbooks + analysis
  POST /api/desk/studio/brief      generate/save designer brief Markdown for a test campaign
  POST /api/desk/studio/attach     drop finished creative(s)/Drive link onto a test campaign -> Autonomous Proposal
"""

from __future__ import annotations

import html as _html
import json
import math
import secrets
from datetime import date, datetime
from pathlib import Path

from core.console import api, launch, launch_studio, playbooks
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post

ELEMENT_DIMS = [
    ("el_first_frame_face_visible", "First-Frame Face Visible"),
    ("el_talent", "Talent / Subject"),
    ("el_v2_shot_type", "Shot Type"),
    ("el_hook_type", "Hook Type"),
    ("el_angle", "Creative Angle"),
    ("el_production", "Production Style"),
    ("el_v2_shoot_style", "Shoot Style"),
    ("el_proof_type", "Trust / Proof Type"),
    ("el_v2_text_overlay_type", "Text Overlay"),
    ("el_length_bucket", "Length / Format"),
    ("el_v2_colour_mood", "Colour Mood"),
    ("el_v2_lighting", "Lighting"),
    ("el_product_category", "Product Category"),
    ("el_v2_body_area", "Body Area / Framing"),
]


def _num(v, default: float = 0.0) -> float:
    if v is None:
        return default
    try:
        f = float(v)
        return default if math.isnan(f) or math.isinf(f) else f
    except (TypeError, ValueError):
        return default


def _studio_dir(root: Path) -> Path:
    p = Path(root) / "outputs" / "creative_studio"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _analysis_path(root: Path) -> Path:
    p = Path(root) / "playbooks" / "creative_analysis.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _campaigns_path(root: Path) -> Path:
    return _studio_dir(root) / "campaigns.json"


def _read_json(p: Path, default):
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return default


def _write_json(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


# ------------------------------------------------------------------ 1. Statistical 2-Year Element Lift + Gemini Analysis

def _compute_element_lifts(root: Path, lookback_days: int | None = None, cfg: dict | None = None) -> dict:
    """Compute element-level ROAS lift vs baseline honoring brand Playbook filters (all-time visual tags >= min_spend,
    winning ad analysis >= analysis_min_spend & >=1 purchase when toggled ON)."""
    cfg = cfg or playbooks.load_config(root)
    lm = str(cfg.get("lookback_mode") or "all_time")
    if lookback_days is None:
        lookback_days = None if lm == "all_time" else (730 if lm == "24m" else 365)
    min_sp = max(1000, int(cfg.get("min_spend") or 5000))
    an_min_sp = max(1000, int(cfg.get("analysis_min_spend") or 10000))
    max_sp = cfg.get("max_spend")
    req_purch = bool(cfg.get("require_purchase", True))

    date_w = (
        "" if lookback_days is None else
        f"AND TRY_CAST(date AS DATE) >= (SELECT MAX(TRY_CAST(date AS DATE)) - INTERVAL {int(lookback_days)} DAY FROM main.meta_daily_insights)"
    )
    m_date_w = date_w.replace("TRY_CAST(date", "TRY_CAST(m.date")
    max_sp_h = f" AND SUM(TRY_CAST(m.spend AS DOUBLE)) <= {int(max_sp)}" if max_sp else ""
    purch_h = " AND SUM(TRY_CAST(m.purchases AS DOUBLE)) >= 1" if req_purch else ""

    out = {
        "lookback_mode": lm,
        "lookback_days": lookback_days,
        "filters": {"min_spend": min_sp, "analysis_min_spend": an_min_sp, "max_spend": max_sp, "require_purchase": req_purch},
        "baseline_roas": 0.0,
        "total_ads_analyzed": 0,
        "total_spend": 0.0,
        "boosters": [],
        "killers": [],
        "top_ads": [],
        "flop_ads": [],
    }
    try:
        con = api._ro(root)  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return out

    try:
        base_row = con.execute(f"""
            SELECT COUNT(DISTINCT entity_id) AS n_ads,
                   SUM(TRY_CAST(spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(purchase_value AS DOUBLE)) AS rev
            FROM main.meta_daily_insights
            WHERE level = 'ad' AND TRY_CAST(spend AS DOUBLE) > 0
              {date_w}
        """).fetchone()
        if base_row and _num(base_row[1]) > 0:
            out["total_ads_analyzed"] = int(_num(base_row[0]))
            out["total_spend"] = round(_num(base_row[1]), 0)
            out["baseline_roas"] = round(_num(base_row[2]) / _num(base_row[1]), 2)
        base_roas = out["baseline_roas"] or 2.5

        existing_cols = set()
        try:
            existing_cols = {r[0] for r in con.execute("DESCRIBE main.ad_elements").fetchall()}
        except Exception:  # noqa: BLE001
            pass

        lifts = []
        for col, dim_label in ELEMENT_DIMS:
            if col not in existing_cols:
                continue
            try:
                # Per-ad spend >= min_spend (default ₹5,000, including ads before 24m in all_time mode!)
                rows = con.execute(f"""
                    WITH per_ad AS (
                        SELECT e.ad_id, ANY_VALUE(CAST(e.{col} AS VARCHAR)) AS val,
                               SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                               SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                               SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purch
                        FROM main.ad_elements e
                        JOIN main.meta_daily_insights m ON m.entity_id = e.ad_id AND m.level = 'ad'
                        WHERE e.{col} IS NOT NULL {m_date_w}
                        GROUP BY 1
                        HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= {min_sp}{max_sp_h}{purch_h}
                    )
                    SELECT val, COUNT(*) AS n_ads, SUM(spend) AS spend, SUM(rev) AS rev, SUM(purch) AS purch
                    FROM per_ad
                    GROUP BY 1
                    HAVING SUM(spend) >= {max(8000, min_sp)} AND COUNT(*) >= 3
                """).fetchall()
            except Exception:  # noqa: BLE001
                continue
            for val, n_ads, sp, rv, pu in rows:
                sval = str(val or "").strip()
                if not sval or sval.lower() in ("none", "unknown", "null", "nan"):
                    continue
                spf, rvf = _num(sp), _num(rv)
                roas = round(rvf / spf, 2) if spf > 0 else 0.0
                lift_pct = round((roas - base_roas) * 100.0 / max(0.5, base_roas), 1)
                lifts.append({
                    "dimension": dim_label,
                    "column": col,
                    "value": sval.replace("_", " "),
                    "n_ads": int(_num(n_ads)),
                    "spend": round(spf, 0),
                    "purchases": int(_num(pu)),
                    "roas": roas,
                    "lift_pct": lift_pct,
                })

        lifts.sort(key=lambda x: -x["lift_pct"])
        out["boosters"] = [x for x in lifts if x["lift_pct"] >= 5][:12]
        out["killers"] = sorted([x for x in lifts if x["lift_pct"] <= -10], key=lambda x: x["lift_pct"])[:10]

        # Top winning ads (spend >= analysis_min_spend default ₹10,000 & >=1 purchase when required) + worst spend bleeders
        try:
            el_sel = ", ANY_VALUE(e.el_talent) AS talent, ANY_VALUE(e.el_hook_type) AS hook, ANY_VALUE(e.el_angle) AS angle, ANY_VALUE(e.el_v2_shot_type) AS shot" if existing_cols else ", '' AS talent, '' AS hook, '' AS angle, '' AS shot"
            el_join = "LEFT JOIN main.ad_elements e ON e.ad_id = c.ad_id" if existing_cols else ""
            ad_rows = con.execute(f"""
                SELECT c.ad_name, c.format, c.headline, LEFT(c.primary_text, 200) AS excerpt
                       {el_sel},
                       SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                       SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                       SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purch
                FROM main.meta_creatives c
                JOIN main.meta_daily_insights m ON m.entity_id = c.ad_id AND m.level = 'ad'
                {el_join}
                WHERE 1=1 {m_date_w}
                GROUP BY 1, 2, 3, 4
                HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= {an_min_sp}{max_sp_h}
            """).df().to_dict("records")
            for r in ad_rows:
                sp, rv = _num(r.get("spend")), _num(r.get("rev"))
                r["spend"] = round(sp, 0)
                r["roas"] = round(rv / sp, 2) if sp > 0 else 0.0
                r["purchases"] = int(_num(r.get("purch")))
                for k in ("ad_name", "format", "headline", "excerpt", "talent", "hook", "angle", "shot"):
                    v = str(r.get(k) or "").strip()
                    r[k] = "" if v.lower() in ("nan", "none", "null") else v
            win_pool = [r for r in ad_rows if (r["purchases"] >= 1 if req_purch else True)]
            out["top_ads"] = sorted(win_pool, key=lambda x: -x["roas"])[:14]
            out["flop_ads"] = sorted(ad_rows, key=lambda x: (x["roas"], -x["spend"]))[:10]
        except Exception:  # noqa: BLE001
            pass
    finally:
        con.close()
    return out


def analyze_historical_creatives(root: Path, body: dict | None = None) -> dict:
    """Run all-time (or configured window) creative element ROAS analysis + Gemini synthesis honoring Playbook filters."""
    root = Path(root)
    body = body or {}
    cfg = playbooks.load_config(root)
    req_days = body.get("lookback_days")
    lookback_days = max(90, min(1825, int(req_days))) if req_days not in (None, "", 0) else None
    stats = _compute_element_lifts(root, lookback_days=lookback_days, cfg=cfg)
    pb_bundle = playbooks.get_bundle(root)
    books = {b["id"]: b["content"][:1400] for b in (pb_bundle.get("playbooks") or [])}

    key = launch_studio._gemini_key(root)  # noqa: SLF001
    ai_syn = None
    if key:
        prompt = (
            "You are a world-class D2C Creative Strategist & Performance Media Buyer analyzing 1–2 years of real Meta ad data.\n"
            "Return ONLY valid JSON with these exact keys:\n"
            "- executive_summary: 2 crisp sentences summarizing what actually drives ROAS & profit in this account vs what burns spend.\n"
            "- must_include_elements: array of 6 concise objects [{element, why_it_lifts_roas, proof}] grounded strictly in the boosters data.\n"
            "- avoid_elements: array of 5 concise objects [{element, why_it_hurts, proof}] grounded strictly in the killers & flops data.\n"
            "- customer_avatars: array of 3 distinct buyer personas [{name, demographics (age/gender/geo), psychographics (values, lifestyle, mindset), core_desire, main_objection, best_categories, best_formats}].\n"
            "- category_opportunities: array of 4 objects [{scope ('category'|'product'|'general'), target, rationale, suggested_angle}].\n"
            "Be hyper-specific to this brand's real numbers and products — zero generic marketing platitudes."
        )
        ctx_blob = json.dumps({
            "baseline_roas": stats["baseline_roas"],
            "total_ads_analyzed": stats["total_ads_analyzed"],
            "total_spend": stats["total_spend"],
            "roas_boosters": stats["boosters"][:10],
            "roas_killers": stats["killers"][:8],
            "top_winning_ads": stats["top_ads"][:10],
            "worst_flop_ads": stats["flop_ads"][:8],
            "demographics_playbook": books.get("demographics", ""),
            "campaign_structure_and_margins": books.get("campaign_structure", ""),
            "live_website_and_offers": books.get("live_context", ""),
        }, ensure_ascii=False)
        ai_syn = launch_studio._gemini_json(key, [{"text": prompt + "\n\nDATA:\n" + ctx_blob}], timeout=60, max_tokens=3600)  # noqa: SLF001

    if not isinstance(ai_syn, dict) or not ai_syn.get("customer_avatars"):
        # Deterministic fallback grounded directly in warehouse numbers
        ai_syn = {
            "executive_summary": (
                f"Analyzed {stats['total_ads_analyzed']} ads across ₹{int(stats['total_spend']):,} spend (baseline {stats['baseline_roas']}× ROAS). "
                "Lead with proven top-lift visual elements and proven converting demographics while cutting low-ROAS placements and enhancements."
            ),
            "must_include_elements": [
                {"element": f"{b['dimension']}: {b['value']}", "why_it_lifts_roas": f"{b['roas']}× ROAS (+{b['lift_pct']}% vs baseline)", "proof": f"{b['n_ads']} ads · ₹{int(b['spend']):,}"}
                for b in stats["boosters"][:6]
            ],
            "avoid_elements": [
                {"element": f"{k['dimension']}: {k['value']}", "why_it_hurts": f"{k['roas']}× ROAS ({k['lift_pct']}% vs baseline)", "proof": f"{k['n_ads']} ads · ₹{int(k['spend']):,}"}
                for k in stats["killers"][:5]
            ],
            "customer_avatars": [
                {
                    "name": "Core Self-Buyer (35–54)",
                    "demographics": "Women 35–54, metro & tier-1 cities",
                    "psychographics": "Values verified quality, everyday wearability, and transparent craftsmanship over loud hype.",
                    "core_desire": "Invest in timeless pieces worn on repeat with total confidence.",
                    "main_objection": "Hesitation buying high-ticket items online without touching them first.",
                    "best_categories": "Core bestsellers & everyday staples",
                    "best_formats": "Single Image 4:5 + Founder / Trust Video 9:16",
                },
                {
                    "name": "Occasion & Festive Shopper (25–44)",
                    "demographics": "Women 25–44, broad national reach",
                    "psychographics": "Triggered by seasonal moments (BFCM, Festive, Gifting) and social proof from real buyers.",
                    "core_desire": "Curated festive/gift pieces with timely delivery and easy exchange.",
                    "main_objection": "Worry about sizing, exchange policy, or missing the best sale offer.",
                    "best_categories": "Gifting sets, occasion highlights & bundles",
                    "best_formats": "Carousel 1:1 + Offer / Review Static 4:5",
                },
            ],
            "category_opportunities": [
                {"scope": "general", "target": "Brand Trust + Best-Sellers", "rationale": "Highest conversion volume & repeat proof.", "suggested_angle": "trust_proof"},
            ],
            "ai": False,
        }
    else:
        ai_syn["ai"] = True

    result = {
        "analyzed_at": datetime.now().isoformat(timespec="seconds"),
        "lookback_days": lookback_days,
        "stats": {
            "baseline_roas": stats["baseline_roas"],
            "total_ads_analyzed": stats["total_ads_analyzed"],
            "total_spend": stats["total_spend"],
            "boosters": stats["boosters"],
            "killers": stats["killers"],
        },
        "synthesis": ai_syn,
    }
    _write_json(_analysis_path(root), result)
    return result


# ------------------------------------------------------------------ 2. Generate 5 Ready-to-Test Creative Campaigns

def generate_test_campaigns(root: Path, body: dict | None = None) -> dict:
    """Reverse-engineer 5 distinct, ready-to-produce Creative Test Campaigns from all 11 Playbooks + 2-Year Analysis."""
    root = Path(root)
    body = body or {}
    focus_note = str(body.get("note") or "").strip()
    objective = str(body.get("objective") or "roas").lower()
    if objective not in ("roas", "poas", "gp_per_order"):
        objective = "roas"

    analysis = _read_json(_analysis_path(root), None)
    if not analysis or body.get("reanalyze"):
        analysis = analyze_historical_creatives(root)

    pb_bundle = playbooks.get_bundle(root)
    books = {b["id"]: b["content"][:1500] for b in (pb_bundle.get("playbooks") or [])}
    evn = playbooks.existing_vs_new_summary(root)
    d = launch.defaults(root)
    base_budget = int((d.get("campaign") or {}).get("daily_budget") or 5000)

    key = launch_studio._gemini_key(root)  # noqa: SLF001
    ai_camps = None
    opt_text = {
        "roas": "Maximize ROAS",
        "poas": "Maximize Profit Margin (POAS)",
        "gp_per_order": "Maximize Gross Profit per Order (higher-AOV / higher-margin categories & bundles)",
    }[objective]

    if key:
        prompt = (
            f"You are an autonomous D2C Creative Director & Senior Meta Media Buyer. Today is {date.today().isoformat()}.\n"
            f"OBJECTIVE: {opt_text}.\n"
            "Reverse-engineer EXACTLY 5 distinct, high-probability Creative Test Campaigns this brand should produce and test next.\n"
            "Spread the 5 campaigns across diverse formats (e.g. 9:16 Video, 4:5 Static, 1:1 Carousel, Founder/UGC, Review/Offer), "
            "product categories AND/OR general brand angles, and distinct funnel stages.\n"
            "Return ONLY valid JSON: {\"campaigns\": [ ... 5 objects ... ]}.\n"
            "Each campaign object MUST have these exact keys:\n"
            "- title: crisp 3-6 word campaign concept title\n"
            "- scope: 'category' | 'product' | 'general'\n"
            "- category_or_product: specific product category, hero SKU type, or 'General Brand'\n"
            "- stage: 'TOF' | 'MOF' | 'BOF'\n"
            "- audience_preset: 'broad' | 'lookalike' | 'retargeting'\n"
            "- launch_mode: 'new_campaign' | 'existing_campaign' (follow the Existing vs New Campaign Playbook strictly!)\n"
            "- target_campaign_name: running campaign name if launch_mode=='existing_campaign', else null\n"
            "- budget_level: 'CBO' | 'ABO'\n"
            "- daily_budget: integer in INR (e.g. 5000)\n"
            "- format: e.g. 'Video (9:16 Reels/Stories)', 'Static Image (4:5 Feed)', 'Carousel (1:1 Feed)'\n"
            "- aspect_ratio: '9:16' | '4:5' | '1:1'\n"
            "- placements: array of 2-4 winning placements (e.g. ['Instagram Feed', 'Facebook Feed', 'Instagram Explore'])\n"
            "- avatar: {name, age_range (e.g. '35-54'), gender ('women'|'all'|'men'), regions, psychographics (2 crisp lines), core_desire, key_objection}\n"
            "- angle: short creative angle label\n"
            "- winning_elements: array of 4 specific visual/audio/copy elements proven to lift ROAS to include in this creative\n"
            "- avoid_elements: array of 2-3 specific ROAS-killing elements to keep out\n"
            "- bare_bones_script: {hook_0_3s, body_3_12s, proof_offer_12_20s, cta_end, on_screen_text (array of 3 short overlays), starter_headlines (array of 3 headlines <=40 chars)}\n"
            "- why_it_will_win: 1-2 crisp sentences citing exact metrics from the brand's Playbooks & 2-year analysis."
        )
        ctx_blob = json.dumps({
            "objective": opt_text,
            "buyer_focus_note": focus_note or None,
            "default_daily_budget": base_budget,
            "existing_vs_new_summary": evn,
            "gemini_2yr_analysis": analysis.get("synthesis"),
            "top_element_boosters": (analysis.get("stats") or {}).get("boosters", [])[:8],
            "top_element_killers": (analysis.get("stats") or {}).get("killers", [])[:6],
            "playbooks": {
                "ad_copy": books.get("ad_copy", "")[:1100],
                "creative_archetypes": books.get("creative_archetypes", "")[:1100],
                "campaign_structure": books.get("campaign_structure", "")[:1000],
                "optimization_goal": books.get("optimization_goal", "")[:900],
                "launch_placement": books.get("launch_placement", "")[:900],
                "demographics": books.get("demographics", "")[:900],
                "placements": books.get("placements", "")[:700],
                "live_context": books.get("live_context", "")[:800],
            },
        }, ensure_ascii=False)
        res = launch_studio._gemini_json(key, [{"text": prompt + "\n\nCONTEXT:\n" + ctx_blob}], timeout=75, max_tokens=6000)  # noqa: SLF001
        if isinstance(res, dict) and isinstance(res.get("campaigns"), list) and len(res["campaigns"]) >= 3:
            ai_camps = res["campaigns"][:5]

    if not ai_camps:
        # Clean deterministic 5-campaign generator grounded directly in the brand's Playbooks
        def_mode = evn.get("default_mode") or "new_campaign"
        top_run = (evn.get("running_campaigns") or [{}])[0].get("name") if def_mode == "existing_campaign" else None
        boosters = [f"{b['dimension']}: {b['value']} ({b['roas']}×)" for b in ((analysis.get("stats") or {}).get("boosters") or [])[:4]] or ["Clear product visibility in frame 1", "Verified brand trust proof", "Offer clarity"]
        killers = [f"{k['dimension']}: {k['value']}" for k in ((analysis.get("stats") or {}).get("killers") or [])[:3]] or ["Meta Advantage+ auto-enhancements", "Unfocused 18–24 broad traffic"]
        avatars = (analysis.get("synthesis") or {}).get("customer_avatars") or [
            {"name": "Core Buyer (35–54)", "age_range": "35-54", "gender": "women", "regions": "Top converting metros", "psychographics": "Values craftsmanship, purity & effortless daily wear.", "core_desire": "Timeless high-trust pieces", "key_objection": "Buying fine items online without seeing in person"}
        ]
        templates = [
            ("Hero Bestseller Craft Macro", "category", "Bestselling Category", "TOF", "broad", "Static Image (4:5 Feed)", "4:5", ["Instagram Feed", "Facebook Feed", "Instagram Explore"], "Product Macro + Trust Proof", "CBO"),
            ("Founder Trust & Story Explainer", "general", "General Brand Trust", "TOF", "broad", "Video (9:16 Reels/Stories)", "9:16", ["Instagram Stories", "Instagram Reels"], "Founder Talking Head", "ABO"),
            ("Customer Review Social Proof Static", "category", "High-Margin Hero Category", "BOF", "retargeting", "Static Image (4:5 Feed)", "4:5", ["Instagram Feed", "Facebook Feed"], "Review Quote + Rating", "CBO"),
            ("Multi-Piece Styling & Occasion Carousel", "category", "Gifting & Occasion Picks", "TOF", "broad", "Carousel (1:1 Feed)", "1:1", ["Instagram Feed", "Facebook Feed", "Instagram Explore"], "Occasion / Multi-SKU Showcase", "CBO"),
            ("Hands Try-On Scale & Detail Reel", "product", "Hero High-AOV Piece", "MOF", "lookalike", "Video (9:16 Reels/Stories)", "9:16", ["Instagram Stories", "Instagram Reels"], "Close-Up Try-On + Offer", "ABO"),
        ]
        ai_camps = []
        for idx, (title, scope, cat, stage, aud, fmt_s, ar, pls, ang, bl) in enumerate(templates):
            av = avatars[idx % len(avatars)]
            ai_camps.append({
                "title": title, "scope": scope, "category_or_product": cat,
                "stage": stage, "audience_preset": aud, "launch_mode": def_mode,
                "target_campaign_name": top_run, "budget_level": bl, "daily_budget": base_budget,
                "format": fmt_s, "aspect_ratio": ar, "placements": pls,
                "avatar": {
                    "name": av.get("name", "Core Buyer"),
                    "age_range": av.get("age_range") or "25-54",
                    "gender": av.get("gender") or "women",
                    "regions": av.get("regions") or "Top converting regions",
                    "psychographics": av.get("psychographics") or "Quality-conscious buyer valuing authenticity & effortless wear.",
                    "core_desire": av.get("core_desire") or "Trusted craft with transparent value",
                    "key_objection": av.get("key_objection") or "Online purchase confidence & exchange ease",
                },
                "angle": ang, "winning_elements": boosters, "avoid_elements": killers,
                "bare_bones_script": {
                    "hook_0_3s": f"Open with {ang.lower()} — immediate product clarity & bold question/proof hook.",
                    "body_3_12s": f"Show {cat} in natural lighting on-skin/close-up; highlight craft & wearability.",
                    "proof_offer_12_20s": "Overlay verified customer count, certification & active website offer.",
                    "cta_end": "Clean end card with product collection name and 'Shop Direct' CTA.",
                    "on_screen_text": ["Certified Craftsmanship", "Loved by 10,000+ Buyers", "Shop Direct Today"],
                    "starter_headlines": [f"Shop {cat}"[:38], "Handcrafted Fine Detail", "Certified Purity · Easy Returns"],
                },
                "why_it_will_win": f"Combines your brand's top-ROAS visual elements with proven {stage} {aud} targeting and locked-off Meta enhancements.",
            })
        ai_used = False
    else:
        ai_used = True

    now = datetime.now().isoformat(timespec="seconds")
    normalized = []
    for idx, c in enumerate(ai_camps[:5], 1):
        cid = f"CS-{datetime.now().strftime('%m%d')}-{idx}-{secrets.token_hex(2)}"
        av = c.get("avatar") if isinstance(c.get("avatar"), dict) else {}
        sc = c.get("bare_bones_script") if isinstance(c.get("bare_bones_script"), dict) else {}
        fmt_str = str(c.get("format") or "Video (9:16)")[:60]
        fmt_key = "carousel" if "carousel" in fmt_str.lower() else "video" if "video" in fmt_str.lower() or "reel" in fmt_str.lower() else "single_image"
        aud_p = str(c.get("audience_preset") or "broad").lower()
        stg_p = str(c.get("stage") or "TOF").upper() if str(c.get("stage") or "").upper() in ("TOF", "MOF", "BOF") else "TOF"
        opt_rec = playbooks.recommend_optimization_goal(root, audience=aud_p, fmt=fmt_key, stage=stg_p, optimize_for=objective)
        normalized.append({
            "id": cid,
            "rank": idx,
            "created_at": now,
            "objective": objective,
            "optimization_goal": opt_rec["goal"],
            "optimization_label": opt_rec["label"],
            "optimization_reason": opt_rec["reason"],
            "status": "planned",
            "title": str(c.get("title") or f"Creative Test #{idx}")[:90],
            "scope": str(c.get("scope") or "category"),
            "category_or_product": str(c.get("category_or_product") or "Core Collection")[:80],
            "stage": stg_p,
            "audience_preset": aud_p,
            "launch_mode": "existing_campaign" if c.get("launch_mode") == "existing_campaign" else "new_campaign",
            "target_campaign_name": c.get("target_campaign_name"),
            "budget_level": "ABO" if str(c.get("budget_level") or "").upper() == "ABO" else "CBO",
            "daily_budget": max(500, int(_num(c.get("daily_budget"), base_budget))),
            "format": fmt_str,
            "aspect_ratio": str(c.get("aspect_ratio") or "4:5")[:10],
            "placements": list(c.get("placements") or ["Instagram Feed", "Facebook Feed"])[:5],
            "avatar": {
                "name": str(av.get("name") or "Core Buyer")[:60],
                "age_range": str(av.get("age_range") or "25-54")[:20],
                "gender": str(av.get("gender") or "women").lower(),
                "regions": str(av.get("regions") or "Top converting regions")[:80],
                "psychographics": str(av.get("psychographics") or "")[:320],
                "core_desire": str(av.get("core_desire") or "")[:180],
                "key_objection": str(av.get("key_objection") or "")[:180],
            },
            "angle": str(c.get("angle") or "Craft & Trust")[:80],
            "winning_elements": [str(x)[:120] for x in (c.get("winning_elements") or [])][:6],
            "avoid_elements": [str(x)[:120] for x in (c.get("avoid_elements") or [])][:5],
            "bare_bones_script": {
                "hook_0_3s": str(sc.get("hook_0_3s") or "")[:240],
                "body_3_12s": str(sc.get("body_3_12s") or "")[:280],
                "proof_offer_12_20s": str(sc.get("proof_offer_12_20s") or "")[:240],
                "cta_end": str(sc.get("cta_end") or "")[:180],
                "on_screen_text": [str(x)[:80] for x in (sc.get("on_screen_text") or [])][:4],
                "starter_headlines": [str(x)[:50] for x in (sc.get("starter_headlines") or [])][:4],
            },
            "why_it_will_win": str(c.get("why_it_will_win") or "")[:360],
            "brief_md": "",
            "uploaded_files": [],
        })

    payload = {
        "generated_at": now,
        "objective": objective,
        "focus_note": focus_note,
        "ai": ai_used,
        "campaigns": normalized,
    }
    _write_json(_campaigns_path(root), payload)
    return payload


# ------------------------------------------------------------------ 3. 1-Click Agency-Ready Creative Designer Brief

def _render_brief_md(camp: dict, site: dict, rag_winners: list[dict]) -> str:
    av = camp.get("avatar") or {}
    sc = camp.get("bare_bones_script") or {}
    ar = camp.get("aspect_ratio") or "4:5"
    safe_zone = (
        "1080×1920 (9:16). Keep top 14% and bottom 20% clear of text/logos for Instagram/Facebook Reels & Stories UI."
        if ar == "9:16" else
        "1080×1350 (4:5) or 1080×1080 (1:1). Keep key visual & headline inside the center 85% safe zone."
    )
    offers = [_html.unescape(str(o)) for o in (site.get("offers") or ["Use evergreen brand positioning (no unapproved discounts)."])]
    trust = [_html.unescape(str(t)) for t in (site.get("trust_signals") or ["Include confirmed brand guarantees & return policy."])]
    refs = []
    for w in rag_winners[:4]:
        if w.get("source") != "warehouse":
            continue
        r_val = _num(w.get("roas"))
        if r_val <= 0:
            continue
        hl = _html.unescape(str(w.get("headline") or "Top winner"))
        pt = _html.unescape(str(w.get("primary_text") or "")[:130].replace("\n", " "))
        refs.append(f"- **{r_val:.2f}× ROAS** (`{w.get('format')}`): *{hl}* — {pt}")
    return "\n".join([
        f"# Creative Designer Brief — {camp['title']}",
        "",
        f"> **Brief ID**: `{camp['id']}` · **Generated**: {date.today().isoformat()} · **Category / Scope**: {camp['category_or_product']} ({camp['scope'].title()})",
        "",
        "## 1. Deliverable Specs",
        f"- **Format**: {camp['format']}",
        f"- **Aspect Ratio & Safe Zone**: {safe_zone}",
        f"- **Target Placements**: {', '.join(camp.get('placements') or [])}",
        f"- **Funnel Stage & Campaign Objective**: {camp['stage']} ({camp.get('audience_preset', 'broad').title()}) · Optimize for **{camp.get('objective', 'roas').replace('_', ' ').upper()}**",
        f"- **Meta Conversion Goal**: **{camp.get('optimization_label') or 'Maximise value of conversions'}** (`{camp.get('optimization_goal') or 'VALUE'}`) — {camp.get('optimization_reason') or ''}",
        f"- **Launch Plan**: {'Add to existing campaign: ' + str(camp.get('target_campaign_name') or '') if camp.get('launch_mode') == 'existing_campaign' else 'Launch as dedicated New Campaign'} ({camp.get('budget_level', 'CBO')}, ₹{int(camp.get('daily_budget') or 5000):,}/day)",
        "",
        "## 2. Target Customer Avatar (Demographics & Psychographics)",
        f"- **Persona**: **{av.get('name', 'Core Buyer')}**",
        f"- **Demographics**: {str(av.get('gender', 'women')).title()}, ages **{av.get('age_range', '25-54')}**, {av.get('regions', 'Top converting regions')}",
        f"- **Psychographics**: {av.get('psychographics', '')}",
        f"- **Core Desire**: {av.get('core_desire', '')}",
        f"- **Key Objection to Overcome**: {av.get('key_objection', '')}",
        "",
        "## 3. Must-Include Visual Elements (Proven ROAS Boosters)",
        *[f"- {e}" for e in (camp.get("winning_elements") or [])],
        "",
        "## 4. Do NOT Include (Proven ROAS Killers)",
        *[f"- {e}" for e in (camp.get("avoid_elements") or [])],
        "- Do NOT rely on Meta auto-enhancements, auto-captions, or stock music overlays (all 22 Meta enhancements are locked OFF at launch).",
        "",
        "## 5. Bare-Bones Script / Visual Beat Sheet",
        f"1. **0–3s Hook (Stop the Scroll)**: {sc.get('hook_0_3s', '')}",
        f"2. **3–12s Product & Story**: {sc.get('body_3_12s', '')}",
        f"3. **12–20s Trust Proof & Offer**: {sc.get('proof_offer_12_20s', '')}",
        f"4. **End Frame / CTA**: {sc.get('cta_end', '')}",
        "",
        "### Suggested On-Screen Text Overlays",
        *[f"- `{t}`" for t in (sc.get("on_screen_text") or [])],
        "",
        "### Starter Headlines",
        *[f"- {hl}" for hl in (sc.get("starter_headlines") or [])],
        "",
        "## 6. Approved Live Offers & Brand Trust Markers",
        *[f"- **Offer**: {o}" for o in offers[:3]],
        *[f"- **Trust**: {t}" for t in trust[:4]],
        "",
        "## 7. Data Proof & Winning Account References",
        f"- **Why we are testing this**: {camp.get('why_it_will_win', '')}",
        *(refs or ["- Refer to Playbooks > Ad Copy & Creative Visuals for brand tone references."]),
        "",
        "---",
        "*Once exported, drop the finished asset directly onto this campaign card in **Plan next → Creative Studio** to auto-build and publish to Meta in one click.*",
    ])


def build_designer_brief(root: Path, body: dict) -> dict:
    root = Path(root)
    cid = str((body or {}).get("campaign_id") or "").strip()
    store = _read_json(_campaigns_path(root), {"campaigns": []})
    camps = store.get("campaigns") or []
    camp = next((c for c in camps if c.get("id") == cid), None)
    if not camp:
        raise ValueError(f"Creative test campaign '{cid}' not found. Generate campaigns first.")

    site = _read_json(Path(root) / "playbooks" / "website_context.json", {})
    rag = playbooks.retrieve_similar_copies(root, f"{camp.get('category_or_product','')} {camp.get('angle','')} {camp.get('title','')}", k=4)
    brief_md = _render_brief_md(camp, site, rag)
    camp["brief_md"] = brief_md
    camp["brief_generated_at"] = datetime.now().isoformat(timespec="seconds")
    if camp.get("status") == "planned":
        camp["status"] = "brief_sent"
    _write_json(_campaigns_path(root), store)
    return {"ok": True, "campaign": camp, "brief_md": brief_md}


# ------------------------------------------------------------------ 4. Closed-Loop Creative Drop-In -> Autonomous Launch

def attach_and_plan(root: Path, body: dict) -> dict:
    """Drop finished creative(s) or Drive link directly onto a Creative Studio campaign card ->
    runs Autonomous Launch pre-loaded with 100% of that campaign's avatar, script, ABO/CBO, and Existing-vs-New context."""
    root = Path(root)
    body = body or {}
    cid = str(body.get("campaign_id") or "").strip()
    uploads = list(body.get("uploads") or [])
    drive_url = str(body.get("drive_url") or "").strip()
    store = _read_json(_campaigns_path(root), {"campaigns": []})
    camps = store.get("campaigns") or []
    camp = next((c for c in camps if c.get("id") == cid), None)
    if not camp:
        raise ValueError(f"Creative test campaign '{cid}' not found.")

    av = camp.get("avatar") or {}
    sc = camp.get("bare_bones_script") or {}
    # Synthesize a crisp structured buyer note carrying all avatar/campaign directives so Autonomous Launch honors everything
    age_s = str(av.get("age_range") or "25-54")
    gen_s = f"{av.get('gender', 'women')} only" if av.get("gender") in ("women", "men") else "all genders"
    mode_s = f"add to existing campaign {camp.get('target_campaign_name') or ''}" if camp.get("launch_mode") == "existing_campaign" else "new campaign"
    context_note = (
        f"Creative Studio Campaign '{camp['title']}' ({camp['category_or_product']}). "
        f"Use {camp.get('budget_level', 'CBO')}, {mode_s}, target {gen_s} ages {age_s}. "
        f"Angle: {camp.get('angle', '')}. Hook: {sc.get('hook_0_3s', '')}. "
        f"Avatar psychographics: {av.get('psychographics', '')}"
    )

    plan = launch_studio.autonomous_plan(root, {
        "uploads": uploads,
        "drive_url": drive_url,
        "n_primary": int(body.get("n_primary") or 5),
        "n_headlines": int(body.get("n_headlines") or 5),
        "optimize_for": camp.get("objective") or "roas",
        "note": context_note,
        "studio_context": camp,
    })

    camp["status"] = "creative_ready"
    camp["uploaded_files"] = list(dict.fromkeys((camp.get("uploaded_files") or []) + [s.get("upload") for s in (plan.get("scans") or []) if s.get("upload")]))
    camp["last_planned_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json(_campaigns_path(root), store)
    return {"ok": True, "campaign": camp, "proposal": plan}


def get_state(root: Path) -> dict:
    """Return latest 2-year creative analysis + saved 5 test campaigns + Playbook #11 summary."""
    root = Path(root)
    analysis = _read_json(_analysis_path(root), None)
    store = _read_json(_campaigns_path(root), {"campaigns": [], "generated_at": None})
    evn = playbooks.existing_vs_new_summary(root)
    return {
        "analysis": analysis,
        "campaigns": store.get("campaigns") or [],
        "generated_at": store.get("generated_at"),
        "objective": store.get("objective") or "roas",
        "existing_vs_new": evn,
    }


# ------------------------------------------------------------------ routes

@route_get("desk/studio/state")
def _r_studio_state(root, q, ctx):
    return get_state(root)


_r_studio_state.nocache = True


@route_post("desk/studio/analyze", role="owner")
def _r_studio_analyze(root, body, ctx):
    return analyze_historical_creatives(root, body or {})


@route_post("desk/studio/generate", role="owner")
def _r_studio_generate(root, body, ctx):
    return generate_test_campaigns(root, body or {})


@route_post("desk/studio/brief", role="owner")
def _r_studio_brief(root, body, ctx):
    return build_designer_brief(root, body or {})


@route_post("desk/studio/attach", role="owner")
def _r_studio_attach(root, body, ctx):
    return attach_and_plan(root, body or {})
