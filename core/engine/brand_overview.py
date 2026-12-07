"""Overall Brand executive overview engine (T7.2).

Combines canonical Meta + Store performance (`core.console.api.today`), non-Meta paid
channel spend (`main.channel_spend`), Google Analytics 4 traffic/funnel (`ga4.*`),
Founder ledger headline (`core.console.founder_routes`), Brand Brain health, and
Cross-Domain Coherence into one read-only executive snapshot.

Hard rules:
  - Never duplicate or drift from `api.today` store/Meta/profit math.
  - Never fabricate Google Ads metrics when Google Ads is not connected.
  - Zero Unicode em dashes (\\u2014) in any generated copy or payload.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from core.connect import ad_channels
from core.engine import brand_brain, coherence


def _num(x: Any, nd: int = 2) -> float | None:
    try:
        if x is None or pd.isna(x):
            return None
        val = round(float(x), nd)
        return 0.0 if val == 0 else val
    except (TypeError, ValueError):
        return None


def _div(a: Any, b: Any) -> float | None:
    if a is None or b is None:
        return None
    try:
        fb = float(b)
        if fb == 0.0:
            return None
        return float(a) / fb
    except (TypeError, ValueError):
        return None


def _clean_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return brand_brain.strip_em_dashes(obj)
    if isinstance(obj, list):
        return [_clean_obj(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _clean_obj(v) for k, v in obj.items()}
    return obj


def _has_table(con: duckdb.DuckDBPyConnection, schema: str, table: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM information_schema.tables WHERE table_schema = ? AND table_name = ?",
        [schema, table],
    ).fetchone()
    return bool(row)


def _table_cols(con: duckdb.DuckDBPyConnection, schema: str, table: str) -> set[str]:
    try:
        rows = con.execute(f"DESCRIBE {schema}.{table}").fetchall()
        return {str(r[0]).lower() for r in rows}
    except Exception:
        return set()


def _has_google_csv_inputs(root: Path) -> bool:
    gdir = root / "inputs" / "google_ads"
    if gdir.is_dir() and any(gdir.glob("*.csv")):
        return True
    gfile = root / ad_channels.GOOGLE_FILE
    if gfile.is_file() and gfile.stat().st_size > 0:
        try:
            df = pd.read_csv(gfile, nrows=1)
            if not df.empty:
                return True
        except Exception:
            pass
    return False


def _has_google_config(root: Path) -> bool:
    try:
        cfg = ad_channels.config(root)
        g = cfg.get("google_ads") if isinstance(cfg, dict) else None
        return isinstance(g, dict) and bool(g)
    except Exception:
        return False


def _fallback_window(root: Path, db_path: Path, frm: str | None, to: str | None) -> tuple[str, str]:
    if frm and to:
        return str(frm)[:10], str(to)[:10]
    last_iso: str | None = None
    if db_path.is_file():
        con = None
        try:
            from core.memory.read_scope import ro
            con = ro(db_path)
            candidates: list[str] = []
            for schema, table, col in (
                ("main", "meta_daily_insights", "date"),
                ("safe", "orders_daily", "date"),
                ("main", "channel_spend", "date"),
                ("ga4", "traffic_daily", "date"),
            ):
                if _has_table(con, schema, table):
                    row = con.execute(f"SELECT max(CAST({col} AS DATE)) FROM {schema}.{table}").fetchone()
                    if row and row[0] is not None:
                        candidates.append(str(row[0])[:10])
            if candidates:
                last_iso = max(candidates)
        except Exception:
            last_iso = None
        finally:
            if con is not None:
                con.close()
    to_used = str(to)[:10] if to else (last_iso or (date.today() - timedelta(days=1)).isoformat())
    if frm:
        frm_used = str(frm)[:10]
    else:
        frm_used = (date.fromisoformat(to_used) - timedelta(days=29)).isoformat()
    return frm_used, to_used


def _empty_ga4() -> dict[str, Any]:
    return {
        "connected": False,
        "date_min": None,
        "date_max": None,
        "sessions": None,
        "engaged_sessions": None,
        "purchases": None,
        "revenue": None,
        "channels": {},
        "search_bridge": {
            "sessions": None,
            "engaged_sessions": None,
            "purchases": None,
            "revenue": None,
        },
    }


def _read_channel_spend(
    con: duckdb.DuckDBPyConnection | None,
    root: Path,
    frm_used: str,
    to_used: str,
) -> tuple[dict[str, dict[str, float]], dict[tuple[str, str], dict[str, float]], bool]:
    """Return (by_channel_in_window, daily_by_date_and_channel, google_any_in_source)."""
    by_ch: dict[str, dict[str, float]] = {}
    daily: dict[tuple[str, str], dict[str, float]] = {}
    google_any = False

    if con is not None and _has_table(con, "main", "channel_spend"):
        total_rows = int(con.execute("SELECT count(*) FROM main.channel_spend").fetchone()[0] or 0)
        if total_rows > 0:
            google_any = bool(
                con.execute(
                    "SELECT count(*) FROM main.channel_spend WHERE lower(coalesce(channel, '')) = 'google_ads'"
                ).fetchone()[0]
            )
            agg_rows = con.execute(
                """
                SELECT lower(coalesce(channel, '')) AS ch,
                       coalesce(sum(spend), 0.0)::DOUBLE AS spend,
                       coalesce(sum(clicks), 0.0)::DOUBLE AS clicks,
                       coalesce(sum(conversions), 0.0)::DOUBLE AS conversions,
                       coalesce(sum(conversion_value), 0.0)::DOUBLE AS conversion_value,
                       count(*)::BIGINT AS cnt
                FROM main.channel_spend
                WHERE CAST(date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
                GROUP BY 1
                """,
                [frm_used, to_used],
            ).fetchall()
            for ch, sp, cl, cv, cv_val, cnt in agg_rows:
                cid = ad_channels.channel_id(ch) if ch else ""
                if not cid or cid == "meta":
                    continue
                cur = by_ch.setdefault(cid, {"spend": 0.0, "clicks": 0.0, "conversions": 0.0, "conversion_value": 0.0, "rows": 0})
                cur["spend"] += float(sp or 0.0)
                cur["clicks"] += float(cl or 0.0)
                cur["conversions"] += float(cv or 0.0)
                cur["conversion_value"] += float(cv_val or 0.0)
                cur["rows"] += int(cnt or 0)

            day_rows = con.execute(
                """
                SELECT strftime(CAST(date AS DATE), '%Y-%m-%d') AS dt,
                       lower(coalesce(channel, '')) AS ch,
                       coalesce(sum(spend), 0.0)::DOUBLE AS spend,
                       coalesce(sum(conversion_value), 0.0)::DOUBLE AS conversion_value
                FROM main.channel_spend
                WHERE CAST(date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
                GROUP BY 1, 2
                ORDER BY 1, 2
                """,
                [frm_used, to_used],
            ).fetchall()
            for dt, ch, sp, cv_val in day_rows:
                cid = ad_channels.channel_id(ch) if ch else ""
                if not dt or not cid or cid == "meta":
                    continue
                cur = daily.setdefault((str(dt), cid), {"spend": 0.0, "conversion_value": 0.0})
                cur["spend"] += float(sp or 0.0)
                cur["conversion_value"] += float(cv_val or 0.0)
            return by_ch, daily, google_any

    # Fallback: landing CSVs exist on disk before sync populates main.channel_spend
    try:
        df = ad_channels.spend_rows(root)
    except Exception:
        df = pd.DataFrame()
    if df is not None and not df.empty:
        df = df.copy()
        df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
        df["channel"] = df["channel"].map(ad_channels.channel_id)
        google_any = bool((df["channel"] == "google_ads").any())
        sub = df[(df["date"] >= frm_used) & (df["date"] <= to_used)]
        for _, r in sub.iterrows():
            cid = str(r.get("channel") or "")
            dt = str(r.get("date") or "")
            if not cid or cid == "meta" or not dt:
                continue
            sp = float(r.get("spend") or 0.0)
            cl = float(r.get("clicks") or 0.0)
            cv = float(r.get("conversions") or 0.0)
            cv_val = float(r.get("conversion_value") or 0.0)
            cur = by_ch.setdefault(cid, {"spend": 0.0, "clicks": 0.0, "conversions": 0.0, "conversion_value": 0.0, "rows": 0})
            cur["spend"] += sp
            cur["clicks"] += cl
            cur["conversions"] += cv
            cur["conversion_value"] += cv_val
            cur["rows"] += 1
            dcur = daily.setdefault((dt, cid), {"spend": 0.0, "conversion_value": 0.0})
            dcur["spend"] += sp
            dcur["conversion_value"] += cv_val
    return by_ch, daily, google_any


def _read_ga4(
    con: duckdb.DuckDBPyConnection | None,
    frm_used: str,
    to_used: str,
) -> tuple[dict[str, Any], dict[str, float]]:
    ga4 = _empty_ga4()
    daily_sessions: dict[str, float] = {}
    if con is None:
        return ga4, daily_sessions

    has_traffic = _has_table(con, "ga4", "traffic_daily")
    has_funnel = _has_table(con, "ga4", "funnel_daily")
    if not has_traffic and not has_funnel:
        return ga4, daily_sessions

    mins: list[str] = []
    maxs: list[str] = []
    for tbl, exists in (("traffic_daily", has_traffic), ("funnel_daily", has_funnel)):
        if not exists:
            continue
        row = con.execute(
            f"SELECT min(CAST(date AS DATE)), max(CAST(date AS DATE)) FROM ga4.{tbl}"
        ).fetchone()
        if row and row[0] is not None and row[1] is not None:
            mins.append(str(row[0])[:10])
            maxs.append(str(row[1])[:10])

    if not mins:
        return ga4, daily_sessions

    ga4["connected"] = True
    ga4["date_min"] = min(mins)
    ga4["date_max"] = max(maxs)

    if has_traffic:
        tcols = _table_cols(con, "ga4", "traffic_daily")
        sess_expr = "coalesce(sum(sessions), 0.0)::DOUBLE" if "sessions" in tcols else "0.0"
        eng_expr = "coalesce(sum(engaged_sessions), 0.0)::DOUBLE" if "engaged_sessions" in tcols else "0.0"
        pur_expr = "coalesce(sum(purchases), 0.0)::DOUBLE" if "purchases" in tcols else "0.0"
        rev_expr = "coalesce(sum(revenue), 0.0)::DOUBLE" if "revenue" in tcols else "0.0"

        tot_row = con.execute(
            f"""
            SELECT count(*)::BIGINT, {sess_expr}, {eng_expr}, {pur_expr}, {rev_expr}
            FROM ga4.traffic_daily
            WHERE CAST(date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
            """,
            [frm_used, to_used],
        ).fetchone()

        if tot_row and int(tot_row[0] or 0) > 0:
            ga4["sessions"] = int(round(float(tot_row[1] or 0.0)))
            ga4["engaged_sessions"] = int(round(float(tot_row[2] or 0.0))) if "engaged_sessions" in tcols else None
            ga4["purchases"] = int(round(float(tot_row[3] or 0.0))) if "purchases" in tcols else None
            ga4["revenue"] = _num(tot_row[4], 2) if "revenue" in tcols else None

            if "channel" in tcols:
                ch_rows = con.execute(
                    f"""
                    SELECT coalesce(nullif(trim(CAST(channel AS VARCHAR)), ''), 'unknown') AS ch,
                           {sess_expr}, {pur_expr}, {rev_expr}
                    FROM ga4.traffic_daily
                    WHERE CAST(date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
                    GROUP BY 1
                    """,
                    [frm_used, to_used],
                ).fetchall()
                channels_map: dict[str, dict[str, Any]] = {}
                for ch, s_v, p_v, r_v in ch_rows:
                    channels_map[str(ch)] = {
                        "sessions": int(round(float(s_v or 0.0))),
                        "purchases": int(round(float(p_v or 0.0))) if "purchases" in tcols else None,
                        "revenue": _num(r_v, 2) if "revenue" in tcols else None,
                    }
                ga4["channels"] = channels_map

            # Search bridge (organic + paid Google/Search traffic visible in GA4)
            preds: list[str] = []
            if "channel" in tcols:
                preds.append("lower(coalesce(CAST(channel AS VARCHAR), '')) IN ('search', 'paid_search', 'organic_search', 'google', 'google_ads')")
            if "source" in tcols:
                preds.append("lower(coalesce(CAST(source AS VARCHAR), '')) IN ('google', 'bing', 'yahoo', 'duckduckgo', 'ecosia')")
            if "source_medium" in tcols:
                preds.append("lower(coalesce(CAST(source_medium AS VARCHAR), '')) LIKE 'google%'")

            if preds:
                sb_row = con.execute(
                    f"""
                    SELECT count(*)::BIGINT, {sess_expr}, {eng_expr}, {pur_expr}, {rev_expr}
                    FROM ga4.traffic_daily
                    WHERE CAST(date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
                      AND ({' OR '.join(preds)})
                    """,
                    [frm_used, to_used],
                ).fetchone()
                if sb_row and int(sb_row[0] or 0) > 0:
                    ga4["search_bridge"] = {
                        "sessions": int(round(float(sb_row[1] or 0.0))),
                        "engaged_sessions": int(round(float(sb_row[2] or 0.0))) if "engaged_sessions" in tcols else None,
                        "purchases": int(round(float(sb_row[3] or 0.0))) if "purchases" in tcols else None,
                        "revenue": _num(sb_row[4], 2) if "revenue" in tcols else None,
                    }
                else:
                    ga4["search_bridge"] = {
                        "sessions": 0,
                        "engaged_sessions": 0 if "engaged_sessions" in tcols else None,
                        "purchases": 0 if "purchases" in tcols else None,
                        "revenue": 0.0 if "revenue" in tcols else None,
                    }

            if "sessions" in tcols:
                d_rows = con.execute(
                    """
                    SELECT strftime(CAST(date AS DATE), '%Y-%m-%d') AS dt,
                           coalesce(sum(sessions), 0.0)::DOUBLE
                    FROM ga4.traffic_daily
                    WHERE CAST(date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
                    GROUP BY 1
                    ORDER BY 1
                    """,
                    [frm_used, to_used],
                ).fetchall()
                for dt, sv in d_rows:
                    if dt:
                        daily_sessions[str(dt)] = float(sv or 0.0)

    if has_funnel:
        fcols = _table_cols(con, "ga4", "funnel_daily")
        fsess = "coalesce(sum(sessions), 0.0)::DOUBLE" if "sessions" in fcols else "0.0"
        feng = "coalesce(sum(engaged_sessions), 0.0)::DOUBLE" if "engaged_sessions" in fcols else "0.0"
        fatc = "coalesce(sum(add_to_cart), 0.0)::DOUBLE" if "add_to_cart" in fcols else "0.0"
        fchk = "coalesce(sum(begin_checkout), 0.0)::DOUBLE" if "begin_checkout" in fcols else "0.0"
        fpur_col = "ecommerce_purchases" if "ecommerce_purchases" in fcols else ("purchase" if "purchase" in fcols else None)
        fpur = f"coalesce(sum({fpur_col}), 0.0)::DOUBLE" if fpur_col else "0.0"
        frev = "coalesce(sum(revenue), 0.0)::DOUBLE" if "revenue" in fcols else "0.0"

        f_row = con.execute(
            f"""
            SELECT count(*)::BIGINT, {fsess}, {feng}, {fatc}, {fchk}, {fpur}, {frev}
            FROM ga4.funnel_daily
            WHERE CAST(date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
            """,
            [frm_used, to_used],
        ).fetchone()

        if f_row and int(f_row[0] or 0) > 0:
            ga4["funnel"] = {
                "sessions": int(round(float(f_row[1] or 0.0))) if "sessions" in fcols else None,
                "engaged_sessions": int(round(float(f_row[2] or 0.0))) if "engaged_sessions" in fcols else None,
                "add_to_cart": int(round(float(f_row[3] or 0.0))) if "add_to_cart" in fcols else None,
                "begin_checkout": int(round(float(f_row[4] or 0.0))) if "begin_checkout" in fcols else None,
                "purchases": int(round(float(f_row[5] or 0.0))) if fpur_col else None,
                "revenue": _num(f_row[6], 2) if "revenue" in fcols else None,
            }
            if ga4["sessions"] is None and "sessions" in fcols:
                ga4["sessions"] = int(round(float(f_row[1] or 0.0)))
                ga4["engaged_sessions"] = int(round(float(f_row[2] or 0.0))) if "engaged_sessions" in fcols else None
                ga4["purchases"] = int(round(float(f_row[5] or 0.0))) if fpur_col else None
                ga4["revenue"] = _num(f_row[6], 2) if "revenue" in fcols else None
            if not daily_sessions and "sessions" in fcols:
                fd_rows = con.execute(
                    """
                    SELECT strftime(CAST(date AS DATE), '%Y-%m-%d') AS dt,
                           coalesce(sum(sessions), 0.0)::DOUBLE
                    FROM ga4.funnel_daily
                    WHERE CAST(date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
                    GROUP BY 1
                    ORDER BY 1
                    """,
                    [frm_used, to_used],
                ).fetchall()
                for dt, sv in fd_rows:
                    if dt:
                        daily_sessions[str(dt)] = float(sv or 0.0)

    return ga4, daily_sessions


def get_os_pulse(root: Path) -> dict:
    """The Overall Brand screen's pulse: Brand Brain, coherence and the creative, SEO and landing desks.

    Its own read (GET /api/desk/brand/overview/pulse) so the screen draws its numbers first: the cross-desk summary
    is about 0.7 s of a cold 1 s overview."""
    root = Path(root)
    try:
        desk_sum = coherence.cross_desk_summary(root)
    except Exception:
        desk_sum = {}
    return _os_pulse(root, desk_sum)


def _os_pulse(root: Path, desk_sum: dict, pending: bool = False) -> dict:
    """Brand Brain + coherence + the four non-ads desks from a cross-desk summary ({} with pending=True: not read yet)."""
    bb_files = brand_brain.list_files(root)
    canon_files = [f for f in bb_files if f.get("kind") == "canonical"]
    files_ok = sum(1 for f in canon_files if f.get("status") == "present")
    files_total = len(brand_brain.CANONICAL_FILES)
    bb_sum = desk_sum.get("brand_brain") or {}
    coh_sum = desk_sum.get("coherence") or {}
    cd_sum = desk_sum.get("creative_desk") or {}
    seo_sum = desk_sum.get("seo_aeo") or {}
    lp_sum = desk_sum.get("landing_cro") or {}

    creative_items = int(cd_sum.get("static_items") or 0) + int(cd_sum.get("video_projects") or 0) + int(cd_sum.get("influencer_deals") or 0)
    bb_score = bb_sum.get("health_score", 0)
    coh_score = coh_sum.get("overall_score")
    coh_open = int(coh_sum.get("open_mismatches") or 0)

    desks = [
        {
            "id": "brandbrain",
            "label": "Brand Brain",
            "href": "#brandbrain",
            "ready": files_ok > 0,
            "status": "ready" if files_ok >= 7 else ("partial" if files_ok > 0 else "setup"),
            "metric": f"{bb_score}/100",
            "detail": f"{files_ok}/{files_total} files · {bb_sum.get('avatars_count', 0)} avatars",
        },
        {
            "id": "creative",
            "label": "Creative Desk",
            "href": "#creative-static",
            "ready": creative_items > 0,
            "status": "ready" if creative_items > 0 else "idle",
            "metric": f"{creative_items} assets",
            "detail": f"{cd_sum.get('static_batches', 0)} static · {cd_sum.get('video_projects', 0)} video · {cd_sum.get('influencer_deals', 0)} creators",
        },
        {
            "id": "seo",
            "label": "SEO / AEO / GEO",
            "href": "#seo-geo",
            "ready": bool(seo_sum.get("prompts_count") or seo_sum.get("audit_score") is not None or seo_sum.get("content_assets")),
            "status": "ready" if (seo_sum.get("mention_rate") is not None or seo_sum.get("audit_score") is not None) else "idle",
            "metric": f"{seo_sum.get('mention_rate')}% AEO" if seo_sum.get("mention_rate") is not None else (f"{seo_sum.get('audit_score')}/100 SEO" if seo_sum.get("audit_score") is not None else "Ready"),
            "detail": f"{seo_sum.get('prompts_count', 0)} prompts · {seo_sum.get('content_assets', 0)} assets",
        },
        {
            "id": "landing",
            "label": "Landing / CRO / Speed",
            "href": "#lp-builder",
            "ready": bool(lp_sum.get("pages_built") or lp_sum.get("cro_score") is not None or lp_sum.get("speed_score") is not None),
            "status": "ready" if (lp_sum.get("pages_built") or lp_sum.get("cro_score") is not None) else "idle",
            "metric": f"{lp_sum.get('pages_built', 0)} LPs",
            "detail": (
                f"CRO {lp_sum.get('cro_score')}/100"
                if lp_sum.get("cro_score") is not None
                else (f"Speed {lp_sum.get('speed_score')}/100" if lp_sum.get("speed_score") is not None else "Funnel Builder, CRO & Speed")
            ),
        },
    ]

    out = {
        "brand_brain": {
            "score": bb_score,
            "grade": bb_sum.get("grade", "incomplete"),
            "files_ok": files_ok,
            "files_total": files_total,
            "hero_product": bb_sum.get("hero_product") or "",
            "avatars_count": bb_sum.get("avatars_count", 0),
        },
        "coherence": {
            "audited": bool(coh_sum.get("audited", False)),
            "score": coh_score,
            "open_mismatches": coh_open,
            "critical_flags": int(coh_sum.get("critical_flags") or 0),
        },
        "desks": desks,
    }
    if pending:
        out["pending"] = True
    return out


def get_brand_overview(root: Path, frm: str | None = None, to: str | None = None, pulse: bool = True) -> dict:
    """Return the Overall Brand executive overview payload for [frm, to]."""
    from core.console import api, founder_routes

    root = Path(root)
    db_path = root / "warehouse.duckdb"

    # 1. Canonical Meta + Store metrics via api.today (handles live overlay + exact profit parity)
    t: dict[str, Any] = {}
    if db_path.is_file():
        try:
            t = api.today(root, frm, to)
        except Exception:
            t = {}

    if t and t.get("from") and t.get("to") and str(t.get("from")) != "None" and str(t.get("to")) != "None":
        frm_used = str(t["from"])[:10]
        to_used = str(t["to"])[:10]
    else:
        frm_used, to_used = _fallback_window(root, db_path, frm, to)
        t = {}

    st_raw = t.get("store") or {}
    store = {
        "revenue": st_raw.get("revenue"),
        "orders": st_raw.get("orders"),
        "gross_profit": st_raw.get("gross_profit"),
        "mer": st_raw.get("mer"),
        "aov": st_raw.get("aov"),
        "change": st_raw.get("change") or {},
    }

    kpis = t.get("kpis") or {}
    meta = {
        "spend": kpis.get("spend"),
        "revenue": kpis.get("revenue"),
        "purchases": kpis.get("purchases"),
        "roas": kpis.get("roas"),
        "poas": kpis.get("profit_roas"),
        "gross_profit": kpis.get("gross_profit"),
        "profit_after_ads": kpis.get("profit_after_ads"),
        "cpa": kpis.get("cpa"),
    }

    breakeven_roas = t.get("breakeven_roas")
    today_str = date.today().isoformat()
    today_only = bool(t.get("today_only")) if t else bool(frm_used == today_str and to_used == today_str)
    includes_today = bool(t.get("includes_today")) if t else bool(frm_used <= today_str <= to_used)
    today_live_as_of = t.get("today_live_as_of")

    # 2. Read main.channel_spend + ga4.* safely from warehouse.duckdb (read-only)
    con = None
    try:
        if db_path.is_file():
            try:
                from core.memory.read_scope import ro
                con = ro(db_path)
            except Exception:
                con = None
        by_ch, cs_daily, google_any_in_db = _read_channel_spend(con, root, frm_used, to_used)
        ga4, ga4_daily_sessions = _read_ga4(con, frm_used, to_used)
    finally:
        if con is not None:
            con.close()

    # 3. Google Ads connection & KPIs (never fabricate!)
    g_win = by_ch.get("google_ads")
    has_google_csv = _has_google_csv_inputs(root)
    has_google_cfg = _has_google_config(root)
    google_connected = bool((g_win and g_win["rows"] > 0) or google_any_in_db or has_google_csv or has_google_cfg)

    search_bridge_sessions = (ga4.get("search_bridge") or {}).get("sessions")
    if google_connected:
        google_state = "connected"
        if g_win and g_win["rows"] > 0:
            g_spend_val = float(g_win["spend"])
            g_rev_val = float(g_win["conversion_value"])
            g_clicks_val = float(g_win["clicks"])
            g_conv_val = float(g_win["conversions"])
            google = {
                "spend": _num(g_spend_val, 2),
                "revenue": _num(g_rev_val, 2),
                "roas": _num(_div(g_rev_val, g_spend_val), 2),
                "clicks": int(round(g_clicks_val)),
                "conversions": _num(g_conv_val, 2),
            }
        elif google_any_in_db:
            google = {
                "spend": 0.0,
                "revenue": 0.0,
                "roas": None,
                "clicks": 0,
                "conversions": 0.0,
            }
        else:
            google = {
                "spend": None,
                "revenue": None,
                "roas": None,
                "clicks": None,
                "conversions": None,
            }
    else:
        google_state = (
            "ga4_only"
            if (ga4["connected"] and search_bridge_sessions is not None and search_bridge_sessions > 0)
            else "not_connected"
        )
        google = {
            "spend": None,
            "revenue": None,
            "roas": None,
            "clicks": None,
            "conversions": None,
        }

    # Other non-Meta, non-Google paid channels
    other_channels: list[dict[str, Any]] = []
    other_spend_num = 0.0
    other_rev_num = 0.0
    other_conv_num = 0.0
    for cid, stats in sorted(by_ch.items(), key=lambda kv: -kv[1]["spend"]):
        if cid in ("meta", "google_ads"):
            continue
        sp = float(stats["spend"])
        rv = float(stats["conversion_value"])
        cv = float(stats["conversions"])
        cl = float(stats["clicks"])
        other_spend_num += sp
        other_rev_num += rv
        other_conv_num += cv
        other_channels.append({
            "channel": cid,
            "label": ad_channels.label(cid),
            "spend": _num(sp, 2),
            "clicks": int(round(cl)),
            "conversions": _num(cv, 2),
            "conversion_value": _num(rv, 2),
            "roas": _num(_div(rv, sp), 2),
        })

    # 4. Overall blended totals
    meta_spend_num = float(meta["spend"] or 0.0)
    google_spend_num = float(google["spend"] or 0.0)
    has_any_spend = (meta["spend"] is not None) or (google["spend"] is not None) or (other_spend_num > 0.0)
    total_ad_spend_num = meta_spend_num + google_spend_num + other_spend_num
    total_ad_spend = round(total_ad_spend_num, 2) if has_any_spend else None

    store_rev = store["revenue"]
    store_gp = store["gross_profit"]
    meta_rev_num = float(meta["revenue"] or 0.0)
    google_rev_num = float(google["revenue"] or 0.0)

    overall = {
        "store_revenue": store_rev,
        "store_orders": store["orders"],
        "store_gross_profit": store_gp,
        "store_aov": store["aov"],
        "meta_spend": meta["spend"],
        "meta_revenue": meta["revenue"],
        "meta_roas": meta["roas"],
        "meta_poas": meta["poas"],
        "google_spend": google["spend"],
        "google_revenue": google["revenue"],
        "google_roas": google["roas"],
        "other_spend": round(other_spend_num, 2),
        "total_ad_spend": total_ad_spend,
        "blended_mer": _num(_div(store_rev, total_ad_spend_num), 2) if (store_rev is not None and total_ad_spend_num > 0) else None,
        "blended_poas": _num(_div(store_gp, total_ad_spend_num), 2) if (store_gp is not None and total_ad_spend_num > 0) else None,
        "profit_after_all_ads": round(float(store_gp) - total_ad_spend_num, 2) if store_gp is not None else None,
        "unclaimed_revenue": round(max(0.0, float(store_rev) - (meta_rev_num + google_rev_num)), 2) if store_rev is not None else None,
        "meta_spend_share": round(meta_spend_num / total_ad_spend_num, 3) if (meta["spend"] is not None and total_ad_spend_num > 0) else None,
    }

    # 5. Merged daily series
    meta_series = {str(r["date"])[:10]: r for r in (t.get("series") or []) if r.get("date")}
    all_dates = sorted(
        set(meta_series)
        | {dt for dt, _ in cs_daily}
        | set(ga4_daily_sessions)
    )
    series: list[dict[str, Any]] = []
    for dt in all_dates:
        mr = meta_series.get(dt, {})
        st_rev_d = mr.get("store_revenue")
        st_ord_d = mr.get("store_orders")
        m_sp_d = mr.get("spend")
        m_rev_d = mr.get("revenue")
        g_sp_d_raw = cs_daily.get((dt, "google_ads"), {}).get("spend")
        g_sp_d = (
            round(float(g_sp_d_raw or 0.0), 2)
            if google_connected and (g_sp_d_raw is not None or google_any_in_db)
            else None
        )
        o_sp_d = sum(
            float(vals.get("spend") or 0.0)
            for (d_key, ch_key), vals in cs_daily.items()
            if d_key == dt and ch_key not in ("meta", "google_ads")
        )
        tot_sp_d = round(float(m_sp_d or 0.0) + float(g_sp_d or 0.0) + o_sp_d, 2)
        mer_d = _num(_div(st_rev_d, tot_sp_d), 2) if (st_rev_d is not None and tot_sp_d > 0) else None
        ga4_sess_d = int(round(ga4_daily_sessions[dt])) if dt in ga4_daily_sessions else None
        series.append({
            "date": dt,
            "store_revenue": st_rev_d,
            "store_orders": st_ord_d,
            "meta_spend": m_sp_d,
            "meta_revenue": m_rev_d,
            "google_spend": g_sp_d,
            "other_spend": round(o_sp_d, 2),
            "total_spend": tot_sp_d,
            "blended_mer": mer_d,
            "ga4_sessions": ga4_sess_d,
        })

    # 6. Channel comparison matrix
    store_connected = store["revenue"] is not None or (store["orders"] or 0) > 0
    meta_connected = meta["spend"] is not None
    other_connected = bool(other_channels)
    if google_state == "connected":
        g_note = f"{google['clicks']} clicks" if google["clicks"] is not None else "Google Ads configured"
    elif google_state == "ga4_only":
        g_note = f"GA4 Search shows {search_bridge_sessions} sessions; connect Google Ads for spend & ROAS"
    else:
        g_note = "Not connected - connect Google Ads API or upload CSV"

    if ga4["connected"]:
        if ga4["sessions"] is not None:
            ga4_note = f"{ga4['sessions']} sessions ({ga4['engaged_sessions'] or 0} engaged)"
        else:
            ga4_note = f"Available {ga4['date_min']} to {ga4['date_max']} (outside selected range)"
    else:
        ga4_note = "Not connected - pull GA4 traffic & funnel data"

    channels = [
        {
            "id": "store",
            "label": "Store Truth",
            "status": "connected" if store_connected else "not_connected",
            "spend": None,
            "attributed_revenue": store["revenue"],
            "roas": overall["blended_mer"],
            "orders_or_conversions": store["orders"],
            "note": "Canonical store sales & orders (Blended MER shown)" if store_connected else "No store orders in selected range",
        },
        {
            "id": "meta",
            "label": "Meta Ads",
            "status": "connected" if meta_connected else "not_connected",
            "spend": meta["spend"],
            "attributed_revenue": meta["revenue"],
            "roas": meta["roas"],
            "orders_or_conversions": meta["purchases"],
            "note": (f"POAS {meta['poas']:.2f}x" if meta["poas"] is not None else "Meta account insights") if meta_connected else "No Meta spend in selected range",
        },
        {
            "id": "google_ads",
            "label": "Google Ads",
            "status": google_state,
            "spend": google["spend"],
            "attributed_revenue": google["revenue"],
            "roas": google["roas"],
            "orders_or_conversions": google["conversions"],
            "note": g_note,
        },
        {
            "id": "ga4",
            "label": "GA4 / Web Analytics",
            "status": "connected" if ga4["connected"] else "not_connected",
            "spend": None,
            "attributed_revenue": ga4["revenue"],
            "roas": None,
            "orders_or_conversions": ga4["purchases"],
            "note": ga4_note,
        },
        {
            "id": "other",
            "label": "Other Channels",
            "status": "connected" if other_connected else "not_connected",
            "spend": round(other_spend_num, 2) if other_connected else None,
            "attributed_revenue": round(other_rev_num, 2) if other_connected else None,
            "roas": _num(_div(other_rev_num, other_spend_num), 2) if (other_connected and other_spend_num > 0) else None,
            "orders_or_conversions": _num(other_conv_num, 2) if other_connected else None,
            "note": ", ".join(c["label"] for c in other_channels) if other_connected else "No TikTok, Snap, affiliate, or influencer spend imported",
        },
    ]

    # 7. Founder headline (when founder_mode is on)
    founder_block: dict[str, Any] = {"enabled": False}
    try:
        if founder_routes.founder_on(root):
            rep = founder_routes.build_report(root, start=frm, end=to)
            if isinstance(rep, dict) and rep.get("enabled") is not False and rep.get("headline"):
                founder_block = {
                    "enabled": True,
                    "range": rep.get("range"),
                    "headline": rep.get("headline"),
                }
            elif isinstance(rep, dict) and rep.get("why"):
                founder_block = {"enabled": False, "why": rep.get("why")}
    except Exception:
        founder_block = {"enabled": False}

    # 8. OS Pulse: Brand Brain + Coherence + 6-desk readiness. pulse=False leaves the cross-desk part pending: the
    # console's first screen asks for it separately (get_os_pulse) so its numbers draw first.
    pulse_part = get_os_pulse(root) if pulse else _os_pulse(root, {}, pending=True)
    desks = [
        pulse_part["desks"][0],
        {
            "id": "meta",
            "label": "Meta Ads",
            "href": "#today",
            "ready": meta_connected,
            "status": "connected" if meta_connected else "not_connected",
            "metric": f"{meta['roas']:.2f}x ROAS" if meta["roas"] is not None else ("Connected" if meta_connected else "No data"),
            "detail": f"Spend {meta['spend']:,.0f}" if meta["spend"] is not None else "Meta Overview & Ads Manager",
        },
        {
            "id": "google",
            "label": "Google Ads",
            "href": "#google-overview",
            "ready": google_connected,
            "status": google_state,
            "metric": (
                f"{google['roas']:.2f}x ROAS"
                if google["roas"] is not None
                else ("Connected" if google_connected else ("GA4 Search" if google_state == "ga4_only" else "Not connected"))
            ),
            "detail": (
                f"Spend {google['spend']:,.0f}"
                if google["spend"] is not None
                else (f"{search_bridge_sessions} GA4 search sessions" if google_state == "ga4_only" else "Connect Google Ads or CSV")
            ),
        },
        *pulse_part["desks"][1:],
    ]
    os_pulse = {**pulse_part, "desks": desks}

    has_data = bool(store_connected or meta_connected or google_connected or other_connected or ga4["connected"])

    payload = {
        "brand": root.name,
        "from": frm_used,
        "to": to_used,
        "today_only": today_only,
        "includes_today": includes_today,
        "today_live_as_of": today_live_as_of,
        "breakeven_roas": breakeven_roas,
        "google_connected": google_connected,
        "google_state": google_state,
        "overall": overall,
        "store": store,
        "meta": meta,
        "google": google,
        "other_channels": other_channels,
        "ga4": ga4,
        "channels": channels,
        "series": series,
        "founder": founder_block,
        "os_pulse": os_pulse,
        "has_data": has_data,
    }
    return _clean_obj(payload)
