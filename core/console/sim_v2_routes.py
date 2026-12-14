"""Console API routes for Predictive Creative Vector Simulator (PRDs 13–16).

Registered automatically via `core.console.desk_routes` under `/api/desk/sim2/*`:
  GET  /api/desk/sim2/space?cutoff=&space=joint&level=ad&backtest=0&refresh=0&metrics=0
  GET  /api/desk/sim2/neighbors?entity_id=&level=ad&space=joint&cutoff=&limit=10
  GET  /api/desk/sim2/live?cutoff=&horizon=30&backtest=0
  POST /api/desk/sim2/live/forecast        {entity_id, level, daily_budget?, budget_mult?, horizon_days?, cutoff?, backtest?}
  GET  /api/desk/sim2/sample_files
  POST /api/desk/sim2/upload/simulate      {files: [...], daily_budget?, horizon_days?, campaign_name?, objective?, cutoff?}
  GET  /api/desk/sim2/proposed?cutoff=&horizon=30
  POST /api/desk/sim2/proposed/simulate    {proposal_id, daily_budget?, horizon_days?, audience_type?, age_range?, gender?, placements?, cutoff?}

Note: never uses `?k=` query parameters (reserved by `serve.py` for share-link tokens).
Read-only against `warehouse.duckdb`; never writes to Meta.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from core.console.desk_routes import get, post
from core.sim import live_forecast, proposed_sim, upload_sim, vector_store


def _bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


def _int(v: Any, default: int, lo: int = 1, hi: int = 365) -> int:
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def _float_or_none(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _cutoff(v: Any) -> str | None:
    s = str(v or "").strip()
    return s[:10] if len(s) >= 10 else None


@get("desk/sim2/space")
def sim2_space(root: Path, q: dict, ctx: dict):
    space = str(q.get("space") or "joint")
    level = str(q.get("level") or "ad")
    backtest = _bool(q.get("backtest"))
    refresh = _bool(q.get("refresh"))
    metrics = _bool(q.get("metrics"))
    cutoff = _cutoff(q.get("cutoff"))
    return vector_store.get_space_payload(
        root,
        cutoff_date=cutoff,
        space=space,
        level=level,
        backtest=backtest,
        refresh=refresh,
        include_backtest_metrics=metrics,
    )


@get("desk/sim2/neighbors")
def sim2_neighbors(root: Path, q: dict, ctx: dict):
    eid = str(q.get("entity_id") or "").strip()
    if not eid:
        raise ValueError("entity_id is required")
    level = str(q.get("level") or "ad")
    space = str(q.get("space") or "joint")
    limit = _int(q.get("limit"), 10, lo=1, hi=30)
    cutoff = _cutoff(q.get("cutoff"))
    backtest = _bool(q.get("backtest"))
    store = vector_store.build_vector_store(root, cutoff_date=cutoff, backtest=backtest)
    return vector_store.query_neighbors(
        store,
        entity_id=eid,
        level=level,
        space=space,
        limit=limit,
    )


def _resolve_horizon(raw_horizon: Any, start_date: Any = None, end_date: Any = None, default: int = 30) -> int:
    if end_date:
        try:
            from datetime import date as _d
            e = _d.fromisoformat(str(end_date).strip()[:10])
            s = _d.fromisoformat(str(start_date).strip()[:10]) if start_date else None
            if s is not None:
                diff = (e - s).days
                if diff >= 1:
                    return max(7, min(365, diff))
        except ValueError:
            pass
    return _int(raw_horizon, default, lo=7, hi=365)


@get("desk/sim2/live")
def sim2_live(root: Path, q: dict, ctx: dict):
    cutoff = _cutoff(q.get("cutoff"))
    horizon = _resolve_horizon(q.get("horizon"), cutoff, q.get("end_date"), default=30)
    backtest = _bool(q.get("backtest"))
    return live_forecast.get_live_overview(
        root,
        cutoff_date=cutoff,
        horizon_days=horizon,
        backtest=backtest,
    )


sim2_live.cacheable = True


@post("desk/sim2/live/forecast", role="viewer")
def sim2_live_forecast(root: Path, body: dict, ctx: dict):
    eid = str(body.get("entity_id") or "").strip()
    if not eid:
        raise ValueError("entity_id is required")
    level = str(body.get("level") or "campaign")
    if level not in ("ad", "adset", "campaign"):
        raise ValueError("level must be ad, adset, or campaign")
    cutoff = _cutoff(body.get("cutoff"))
    horizon = _resolve_horizon(body.get("horizon_days"), cutoff, body.get("end_date"), default=30)
    daily_budget = _float_or_none(body.get("daily_budget"))
    budget_mult = _float_or_none(body.get("budget_mult"))
    backtest = _bool(body.get("backtest"))
    return live_forecast.forecast_entity(
        root,
        entity_id=eid,
        level=level,
        daily_budget=daily_budget,
        budget_mult=budget_mult,
        horizon_days=horizon,
        cutoff_date=cutoff,
        backtest=backtest,
    )


@get("desk/sim2/sample_files")
def sim2_sample_files(root: Path, q: dict, ctx: dict):
    limit = _int(q.get("limit"), 16, lo=1, hi=30)
    return {"files": upload_sim.list_sample_creatives(root, max_files=limit)}


@post("desk/sim2/upload/simulate", role="viewer")
def sim2_upload_simulate(root: Path, body: dict, ctx: dict):
    from core.common import confine_path
    files = body.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("Provide at least one creative in files")
    if len(files) > 20:
        raise ValueError("At most 20 creatives per simulation")
    # Confine any caller-supplied file path strictly inside brand uploads or creative_library
    allowed_dirs = (
        (Path(root) / "outputs" / "launch" / "uploads").resolve(),
        (Path(root) / "creative_library").resolve(),
        (Path(root) / "inputs" / "new_creatives").resolve(),
    )
    for spec in files:
        if isinstance(spec, dict) and spec.get("path"):
            raw_p = Path(str(spec["path"]))
            ok = False
            for base in allowed_dirs:
                try:
                    confine_path(base, raw_p)
                    ok = True
                    break
                except ValueError:
                    continue
            if not ok:
                raise ValueError("Creative file path must reside inside the brand's uploads, new_creatives or creative_library folder")
    daily_budget = _float_or_none(body.get("daily_budget"))
    cutoff = _cutoff(body.get("cutoff"))
    horizon = _resolve_horizon(body.get("horizon_days"), cutoff, body.get("end_date"), default=30)
    campaign_name = str(body.get("campaign_name") or "").strip() or None
    objective = str(body.get("objective") or "roas")
    allow_api = os.environ.get("ECOMOS_AI_OFF") != "1"
    if body.get("allow_api") is False:
        allow_api = False
    return upload_sim.simulate_upload(
        root,
        files=files,
        daily_budget=daily_budget,
        horizon_days=horizon,
        campaign_name=campaign_name,
        objective=objective,
        cutoff_date=cutoff,
        allow_api=allow_api,
    )


@get("desk/sim2/proposed")
def sim2_proposed(root: Path, q: dict, ctx: dict):
    cutoff = _cutoff(q.get("cutoff"))
    horizon = _resolve_horizon(q.get("horizon"), cutoff, q.get("end_date"), default=30)
    allow_api = os.environ.get("ECOMOS_AI_OFF") != "1"
    return proposed_sim.get_proposed_campaigns(
        root,
        cutoff_date=cutoff,
        horizon_days=horizon,
        allow_api=allow_api,
    )


@post("desk/sim2/proposed/simulate", role="viewer")
def sim2_proposed_simulate(root: Path, body: dict, ctx: dict):
    pid = str(body.get("proposal_id") or "").strip() or "custom"
    daily_budget = _float_or_none(body.get("daily_budget"))
    cutoff = _cutoff(body.get("cutoff"))
    horizon = _resolve_horizon(body.get("horizon_days"), cutoff, body.get("end_date"), default=30)
    allow_api = os.environ.get("ECOMOS_AI_OFF") != "1"
    return proposed_sim.simulate_proposed_campaign(
        root,
        proposal_id=pid,
        daily_budget=daily_budget,
        horizon_days=horizon,
        audience_type=body.get("audience_type"),
        age_range=body.get("age_range"),
        gender=body.get("gender"),
        placements=body.get("placements"),
        cutoff_date=cutoff,
        allow_api=allow_api,
    )


# ---------- Stage 19: Lazy Visual Creative Gallery Wall ----------

@get("desk/sim2/gallery")
def sim2_gallery(root: Path, q: dict, ctx: dict):
    limit = _int(q.get("limit"), 24, lo=4, hi=60)
    fmt_filter = str(q.get("format") or "").strip().lower()
    store = vector_store.build_vector_store(root)
    ads = [e for e in (store.get("entities") or []) if e.get("level") == "ad"]
    if fmt_filter:
        ads = [a for a in ads if fmt_filter in str(a.get("format") or "").lower()]
    ads.sort(key=lambda a: (float(a.get("spend") or 0.0), float(a.get("roas") or 0.0)), reverse=True)
    items = []
    for a in ads[:limit]:
        attrs = a.get("attrs") or {}
        items.append({
            "entity_id": a.get("entity_id"),
            "name": a.get("entity_name"),
            "campaign": a.get("campaign_name"),
            "format": a.get("format") or "Unknown",
            "angle": attrs.get("el_angle") or a.get("funnel_stage") or "Core",
            "spend": round(float(a.get("spend") or 0.0), 2),
            "roas": round(float(a.get("roas") or 0.0), 2),
            "bucket": a.get("bucket") or "middle",
            "hook_rate_3s": a.get("hook_rate_3s"),
            "hold_rate": a.get("hold_rate"),
            "hook_pattern": a.get("hook_pattern") or "Static / Catalog",
            "thumbnail_url": attrs.get("thumbnail_url") or "",
            "headline": attrs.get("headline") or "",
        })
    be = float((store.get("meta") or {}).get("breakeven_roas") or 2.2)
    return {"count": len(items), "breakeven_roas": be, "items": items}


# ---------- Stage 21: Cross-Channel Blended MER Simulator ----------

@post("desk/sim2/blended", role="viewer")
def sim2_blended_mer(root: Path, body: dict, ctx: dict):
    from core.common import safe_float
    from core.memory.warehouse import connect as wh_connect

    meta_spend = max(0.0, safe_float(body.get("meta_spend"), default=300000.0))
    google_spend = max(0.0, safe_float(body.get("google_spend"), default=80000.0))
    retention_spend = max(0.0, safe_float(body.get("retention_spend"), default=20000.0))
    gross_margin = max(0.15, min(0.95, safe_float(body.get("gross_margin"), default=0.55)))

    base_meta_roas = 3.2
    base_meta_spend = 300000.0
    wh = root / "warehouse.duckdb"
    if wh.exists():
        try:
            con = wh_connect(wh, read_only=True)
            try:
                r = con.execute(
                    "SELECT COALESCE(SUM(spend),0), COALESCE(SUM(purchase_value),0) FROM meta_daily_insights WHERE level='account' AND date >= (SELECT MAX(date) - INTERVAL 30 DAY FROM meta_daily_insights)"
                ).fetchone()
                if r and float(r[0] or 0) > 1000:
                    base_meta_spend = float(r[0])
                    base_meta_roas = max(1.0, float(r[1] or 0) / base_meta_spend)
            finally:
                con.close()
        except Exception:
            pass

    def _diminish(spend: float, base_s: float, base_r: float, elasticity: float) -> float:
        if spend <= 0:
            return 0.0
        ratio = max(0.15, spend / max(1000.0, base_s))
        eff_roas = base_r * (ratio ** (-elasticity))
        return spend * max(0.6, eff_roas)

    meta_rev = _diminish(meta_spend, base_meta_spend, base_meta_roas, 0.22)
    google_rev = _diminish(google_spend, max(50000.0, base_meta_spend * 0.28), base_meta_roas * 1.18, 0.26)
    ret_rev = _diminish(retention_spend, max(15000.0, base_meta_spend * 0.08), base_meta_roas * 2.4, 0.35)
    organic_rev = base_meta_spend * base_meta_roas * 0.32

    total_spend = meta_spend + google_spend + retention_spend
    total_rev = meta_rev + google_rev + ret_rev + organic_rev
    blended_mer = round(total_rev / total_spend, 2) if total_spend > 0 else 0.0
    contrib_profit = round(total_rev * gross_margin - total_spend, 2)
    return {
        "total_spend": round(total_spend, 2),
        "total_revenue": round(total_rev, 2),
        "blended_mer": blended_mer,
        "contribution_profit": contrib_profit,
        "gross_margin": gross_margin,
        "channels": [
            {"channel": "Meta Prospecting & Scale", "spend": round(meta_spend, 2), "revenue": round(meta_rev, 2), "roas": round(meta_rev / meta_spend, 2) if meta_spend > 0 else 0.0},
            {"channel": "Google Search & PMax", "spend": round(google_spend, 2), "revenue": round(google_rev, 2), "roas": round(google_rev / google_spend, 2) if google_spend > 0 else 0.0},
            {"channel": "Retention (Email/SMS/WA)", "spend": round(retention_spend, 2), "revenue": round(ret_rev, 2), "roas": round(ret_rev / retention_spend, 2) if retention_spend > 0 else 0.0},
            {"channel": "Organic & Direct Halo", "spend": 0.0, "revenue": round(organic_rev, 2), "roas": None},
        ],
    }


# ---------- Stage 22: Creative Fatigue Early-Warning Radar ----------

@get("desk/sim2/fatigue-radar")
def sim2_fatigue_radar(root: Path, q: dict, ctx: dict):
    from core.memory.warehouse import connect as wh_connect

    wh = root / "warehouse.duckdb"
    alerts: list[dict] = []
    if not wh.exists():
        return {"count": 0, "alerts": []}

    con = wh_connect(wh, read_only=True)
    try:
        mx = con.execute("SELECT MAX(date) FROM meta_daily_insights WHERE level='ad'").fetchone()
        if not mx or not mx[0]:
            return {"count": 0, "alerts": []}
        max_d = mx[0]
        rows = con.execute(
            """
            WITH win30 AS (
                SELECT entity_id, MAX(entity_name) AS name, MAX(campaign_id) AS cid,
                       SUM(spend) AS sp30, SUM(purchase_value) AS rev30, AVG(COALESCE(frequency, 1.0)) AS freq30
                FROM meta_daily_insights
                WHERE level='ad' AND date > ? - INTERVAL 30 DAY AND date <= ?
                GROUP BY entity_id
                HAVING SUM(spend) > 1000
            ),
            win7 AS (
                SELECT entity_id, SUM(spend) AS sp7, SUM(purchase_value) AS rev7, AVG(COALESCE(frequency, 1.0)) AS freq7
                FROM meta_daily_insights
                WHERE level='ad' AND date > ? - INTERVAL 7 DAY AND date <= ?
                GROUP BY entity_id
                HAVING SUM(spend) > 200
            )
            SELECT w30.entity_id, w30.name, w30.sp30, w30.rev30, w30.freq30,
                   w7.sp7, w7.rev7, w7.freq7
            FROM win30 w30
            JOIN win7 w7 ON w7.entity_id = w30.entity_id
            ORDER BY w7.sp7 DESC
            LIMIT 40
            """,
            [max_d, max_d, max_d, max_d],
        ).fetchall()
    finally:
        con.close()

    for r in rows:
        eid, name, sp30, rev30, freq30, sp7, rev7, freq7 = r
        roas30 = float(rev30 or 0) / float(sp30 or 1)
        roas7 = float(rev7 or 0) / float(sp7 or 1)
        decay_pct = round(((roas7 - roas30) / max(0.2, roas30)) * 100.0, 1)
        freq_rise = round(float(freq7 or 1.0) - float(freq30 or 1.0), 2)
        if decay_pct <= -12.0 or freq_rise >= 0.45:
            days_left = max(3, min(10, int(round(7.0 + decay_pct / 8.0))))
            alerts.append({
                "entity_id": str(eid),
                "name": str(name or eid),
                "roas_30d": round(roas30, 2),
                "roas_7d": round(roas7, 2),
                "decay_pct": decay_pct,
                "freq_7d": round(float(freq7 or 1.0), 2),
                "est_days_before_breakeven": days_left,
                "spend_7d": round(float(sp7 or 0), 2),
                "severity": "broken" if decay_pct <= -25.0 else "warn",
            })
    alerts.sort(key=lambda x: (x["decay_pct"], -x["spend_7d"]))
    return {"count": len(alerts), "alerts": alerts[:12]}


# ---------- Stage 23: 1-Click "Winner Clone & Remix" Pipeline ----------

@post("desk/sim2/clone-dna", role="viewer")
def sim2_clone_dna(root: Path, body: dict, ctx: dict):
    name = str(body.get("name") or body.get("entity_name") or "Winning Creative").strip()
    fmt_name = str(body.get("format") or "Video").strip()
    angle = str(body.get("angle") or "Problem-Solution Proof").strip()
    roas_val = float(body.get("roas") or 3.5)

    briefs = [
        {
            "id": "remix_hook",
            "title": f"{name} — Fast 3s Visual Hook Remix",
            "format": fmt_name,
            "angle": angle,
            "hypothesis": f"Keep winning '{angle}' body from {roas_val:.1f}× winner; swap opening 3 seconds with high-contrast product close-up + price/benefit callout.",
            "cta": "Shop Now",
        },
        {
            "id": "remix_proof",
            "title": f"{name} — Social Proof & UGC Remix",
            "format": "UGC Video" if "video" in fmt_name.lower() else "Carousel",
            "angle": f"{angle} + Customer Proof",
            "hypothesis": "Layer real 5-star customer review quote over the exact winning visual frame and audience blueprint.",
            "cta": "See Why Customers Switch",
        },
        {
            "id": "remix_offer",
            "title": f"{name} — Bundle / Comparison Static Remix",
            "format": "Static Image",
            "angle": f"{angle} + Value Anchor",
            "hypothesis": "Distill top performing hook into a clean 1-frame comparison static to lower CPM and expand TOF reach.",
            "cta": "Claim Bundle",
        },
    ]
    return {"ok": True, "source": name, "briefs": briefs}


# ---------- Stage 24: Cohort LTV & Repeat-Purchase Profit Overlay ----------

@get("desk/sim2/ltv-overlay")
def sim2_ltv_overlay(root: Path, q: dict, ctx: dict):
    from core.memory.warehouse import connect as wh_connect

    wh = root / "warehouse.duckdb"
    if not wh.exists():
        return {"available": False, "ltv_30d_mult": 1.0, "ltv_60d_mult": 1.0, "ltv_90d_mult": 1.0, "campaigns": []}

    con = wh_connect(wh, read_only=True)
    try:
        # Compute real repeat-purchase multiplier from orders_enriched when customer_id exists
        mult_30, mult_60, mult_90 = 1.08, 1.18, 1.29
        repeat_rate = 0.0
        try:
            cols = {r[0] for r in con.execute("SELECT column_name FROM information_schema.columns WHERE table_name='orders_enriched'").fetchall()}
            cust_col = "customer_key" if "customer_key" in cols else ("customer_id" if "customer_id" in cols else ("customer_email" if "customer_email" in cols else None))
            val_col = "net_revenue" if "net_revenue" in cols else ("total_price" if "total_price" in cols else ("order_value" if "order_value" in cols else None))
            dt_col = "order_date" if "order_date" in cols else ("created_at" if "created_at" in cols else None)
            if cust_col and val_col and dt_col:
                row = con.execute(
                    f"""
                    WITH firsts AS (
                        SELECT {cust_col} AS cid, MIN(CAST({dt_col} AS DATE)) AS fday
                        FROM orders_enriched
                        WHERE {cust_col} IS NOT NULL
                        GROUP BY 1
                    ),
                    joined AS (
                        SELECT o.{cust_col} AS cid,
                               CAST(o.{dt_col} AS DATE) - f.fday AS age_d,
                               COALESCE(o.{val_col}, 0) AS rev
                        FROM orders_enriched o
                        JOIN firsts f ON f.cid = o.{cust_col}
                    )
                    SELECT
                        SUM(CASE WHEN age_d = 0 THEN rev ELSE 0 END) AS d0,
                        SUM(CASE WHEN age_d <= 30 THEN rev ELSE 0 END) AS d30,
                        SUM(CASE WHEN age_d <= 60 THEN rev ELSE 0 END) AS d60,
                        SUM(CASE WHEN age_d <= 90 THEN rev ELSE 0 END) AS d90,
                        COUNT(DISTINCT CASE WHEN age_d > 0 THEN cid END) * 1.0 / NULLIF(COUNT(DISTINCT cid), 0) AS rep
                    FROM joined
                    """
                ).fetchone()
                if row and float(row[0] or 0) > 0:
                    d0 = float(row[0])
                    mult_30 = round(max(1.0, float(row[1] or d0) / d0), 2)
                    mult_60 = round(max(mult_30, float(row[2] or d0) / d0), 2)
                    mult_90 = round(max(mult_60, float(row[3] or d0) / d0), 2)
                    repeat_rate = round(float(row[4] or 0.0), 3)
        except Exception:
            pass

        # Overlay onto top active campaigns
        mx = con.execute("SELECT MAX(date) FROM meta_daily_insights WHERE level='campaign'").fetchone()
        camps = []
        if mx and mx[0]:
            rows = con.execute(
                """
                SELECT entity_id, MAX(entity_name), SUM(spend), SUM(purchase_value)
                FROM meta_daily_insights
                WHERE level='campaign' AND date > ? - INTERVAL 30 DAY AND date <= ?
                GROUP BY entity_id
                HAVING SUM(spend) > 500
                ORDER BY SUM(spend) DESC
                LIMIT 12
                """,
                [mx[0], mx[0]],
            ).fetchall()
            for cid, cname, sp, rv in rows:
                sp_f, rv_f = float(sp or 0), float(rv or 0)
                d1 = round(rv_f / sp_f, 2) if sp_f > 0 else 0.0
                ltv90 = round(d1 * mult_90, 2)
                camps.append({
                    "id": str(cid),
                    "name": str(cname or cid),
                    "spend_30d": round(sp_f, 2),
                    "day1_roas": d1,
                    "ltv30_roas": round(d1 * mult_30, 2),
                    "ltv60_roas": round(d1 * mult_60, 2),
                    "ltv90_roas": ltv90,
                    "protected_by_ltv": d1 < 2.2 <= ltv90,
                })
    finally:
        con.close()

    return {
        "available": True,
        "repeat_rate": repeat_rate,
        "ltv_30d_mult": mult_30,
        "ltv_60d_mult": mult_60,
        "ltv_90d_mult": mult_90,
        "campaigns": camps,
    }
