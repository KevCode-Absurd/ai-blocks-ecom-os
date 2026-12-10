"""Build the typed core tables (main.*) from what dlt loaded (raw.*). Deterministic SQL and Python, no model.

    python -m core.memory.models clients/brand-01

Runs after every sync, inside one transaction: either every derived table is rebuilt or none is. App tables
(decision_ledger, experiments, eval_runs, campaign_retro_poas, product_transition_graph) are never touched.

What each table gets:
  meta_daily_insights   account / campaign / ad set / ad days, tagged with the sales calendar (is_promo_day, event)
  meta_monthly_insights campaign / ad set / ad months
  meta_creatives, meta_activity_log
  orders_enriched       every order line with gross profit under the brand's margin tier (same code as the scripts),
                        a hashed customer key, and the promo tag of its day
  sku_cogs_master, category_margins, sales_calendar, store_monthly_report
  shipments             optional: one row per order with its shipping status and area (core/engine/shipping.py)
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pandas as pd

from core.engine.metrics import MarginTable, load_cost_assumptions
from core.engine.workspace import AGENT_DIR, add_gross_profit
from core.memory import safe_query, warehouse

NUM = "TRY_CAST(NULLIF({c}, '') AS DOUBLE)"


def _raw_tables(con) -> set[str]:
    return {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='raw'").fetchall()}


def _raw_cols(con, t: str) -> set[str]:
    return {r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema='raw' AND table_name=?", [t]).fetchall()}


def _col(cols: set[str], name: str, cast: str | None = None, *alts: str) -> str:
    for n in (name, *alts):
        if n in cols:
            return f"TRY_CAST(NULLIF({n}, '') AS {cast})" if cast else n
    return "NULL"


def _metrics(cols: set[str]) -> str:
    return ", ".join([
        f"COALESCE({_col(cols, 'spend', 'DOUBLE')}, 0) AS spend",
        f"{_col(cols, 'impressions', 'BIGINT')} AS impressions",
        f"{_col(cols, 'reach', 'BIGINT')} AS reach",
        f"{_col(cols, 'frequency', 'DOUBLE')} AS frequency",
        f"{_col(cols, 'link_clicks', 'BIGINT')} AS link_clicks",
        f"{_col(cols, 'landing_page_views', 'BIGINT')} AS landing_page_views",
        f"{_col(cols, 'add_to_cart', 'BIGINT')} AS add_to_cart",
        f"{_col(cols, 'initiate_checkout', 'BIGINT')} AS initiate_checkout",
        f"{_col(cols, 'purchases', 'DOUBLE')} AS purchases",
        f"{_col(cols, 'purchase_value', 'DOUBLE')} AS purchase_value",
        f"{_col(cols, 'video_3s_plays', 'BIGINT')} AS video_3s_plays",
        f"{_col(cols, 'thruplays', 'BIGINT')} AS thruplays",
    ])


# How far the plays got (plays that reached 25/50/75/100% of the video). Only ad days have them so far; a file pulled
# before they were asked for has no such columns, and its days load as NULL ("not pulled"), never as 0.
DEPTH = ("video_p25", "video_p50", "video_p75", "video_p100")


def _depth(cols: set[str]) -> str:
    return ", ".join(f"{_col(cols, c, 'BIGINT')} AS {c}" for c in DEPTH)


def _attr(cols: set[str]) -> str:
    return "COALESCE(NULLIF(attribution_setting, ''), 'default')" if "attribution_setting" in cols else "'default'"


# ------------------------------------------------------------------ the calendar

def build_calendar(con, raw: set[str]) -> int:
    con.execute("DELETE FROM sales_calendar")
    if "sales_calendar" not in raw:
        return 0
    c = _raw_cols(con, "sales_calendar")
    con.execute(f"""
        INSERT INTO sales_calendar
        SELECT event_name, CAST(start_date AS DATE), CAST(end_date AS DATE),
               COALESCE(NULLIF(event_type, ''), 'other'),
               {_col(c, 'discount_pct', 'DOUBLE')},
               COALESCE(TRY_CAST(NULLIF({_col(c, 'is_sale')}, '') AS BOOLEAN), event_type = 'sale'),
               COALESCE(NULLIF({_col(c, 'status')}, ''), 'draft'),
               {_col(c, 'source')}, {_col(c, 'evidence')}, {_col(c, 'notes')},
               {_col(c, 'gift_min_order', 'DOUBLE')}, {_col(c, 'gift_cost', 'DOUBLE')}
        FROM raw.sales_calendar""")
    return con.execute("SELECT count(*) FROM sales_calendar").fetchone()[0]


# One row per calendar day that any live (draft or confirmed) event covers. Sales win over other events.
DAY_TAGS = """
    WITH days AS (
        SELECT CAST(d AS DATE) AS day, e.*
        FROM sales_calendar e, range(e.start_date, e.end_date + INTERVAL 1 DAY, INTERVAL 1 DAY) t(d)
        WHERE e.status <> 'rejected'
    )
    SELECT day,
           bool_or(is_sale) AS is_promo_day,
           string_agg(event_name, ' + ' ORDER BY is_sale DESC, discount_pct DESC NULLS LAST) AS promo_event,
           arg_max(event_type, CASE WHEN is_sale THEN 2 ELSE 1 END) AS confounder_type,
           max(discount_pct) AS discount_pct
    FROM days GROUP BY day
"""


# ------------------------------------------------------------------ Meta

def _meta_daily_parts(con, raw: set[str], where: str = "") -> list[str]:
    """The SELECTs of meta_daily_insights, one per level; `where` (on date_start) narrows each to some days."""
    parts = []
    levels = [("account", "meta_account_daily", "'account'", "'account'", "NULL", "NULL", "NULL"),
              ("campaign", "meta_campaign_daily", "campaign_id", "campaign_name", "campaign_id", "NULL", "NULL"),
              ("adset", "meta_adset_daily", "adset_id", "adset_name", "campaign_id", "adset_id", "NULL"),
              ("ad", "meta_ad_daily", "ad_id", "ad_name", "campaign_id", "adset_id", "ad_id")]
    for level, t, eid, ename, cid, asid, adid in levels:
        if t not in raw:
            continue
        c = _raw_cols(con, t)
        ename = ename if ename.startswith("'") or ename in c else "NULL"
        parts.append(f"""SELECT CAST(date_start AS DATE) AS date, '{level}' AS level, {eid} AS entity_id, {ename} AS entity_name,
                                {cid} AS campaign_id, {asid} AS adset_id, {adid} AS ad_id, {_attr(c)} AS attribution_setting,
                                {_metrics(c)}, {_depth(c)} FROM raw.{t}{(" WHERE " + where) if where else ""}""")
    if "meta_ad_daily" in raw and "meta_adset_daily" not in raw:
        # Ad set days are the sum of their ads' days (the pull fetches ads only). Reach and frequency do not add up: blank.
        c = _raw_cols(con, "meta_ad_daily")
        name = ("(SELECT any_value(adset_name) FROM raw.meta_adsets s WHERE s.adset_id = a.adset_id)"
                if "meta_adsets" in raw and "adset_name" in _raw_cols(con, "meta_adsets") else "NULL")
        S = lambda n, t="DOUBLE": f"sum({_col(c, n, t)})"
        parts.append(f"""SELECT date, 'adset', adset_id, {name.replace('a.adset_id', 'g.adset_id')}, campaign_id, adset_id, NULL,
                                attribution_setting, spend, impressions, NULL, NULL, link_clicks, landing_page_views, add_to_cart,
                                initiate_checkout, purchases, purchase_value, NULL, thruplays, {", ".join(DEPTH)}
                         FROM (SELECT CAST(date_start AS DATE) AS date, adset_id, any_value(campaign_id) AS campaign_id,
                                      {_attr(c)} AS attribution_setting, COALESCE({S('spend')}, 0) AS spend,
                                      {S('impressions', 'BIGINT')} AS impressions, {S('link_clicks', 'BIGINT')} AS link_clicks,
                                      {S('landing_page_views', 'BIGINT')} AS landing_page_views,
                                      {S('add_to_cart', 'BIGINT')} AS add_to_cart, {S('initiate_checkout', 'BIGINT')} AS initiate_checkout,
                                      {S('purchases')} AS purchases, {S('purchase_value')} AS purchase_value,
                                      {S('thruplays', 'BIGINT')} AS thruplays,
                                      {", ".join(f"{S(x, 'BIGINT')} AS {x}" for x in DEPTH)}
                               FROM raw.meta_ad_daily WHERE adset_id IS NOT NULL AND adset_id <> ''{(" AND " + where) if where else ""}
                               GROUP BY 1, 2, 4) g""")
    return parts


def _insert_meta_daily(con, parts: list[str]) -> None:
    if parts:
        con.execute(f"""
            INSERT INTO meta_daily_insights
            SELECT m.* EXCLUDE ({", ".join(DEPTH)}), COALESCE(t.is_promo_day, false), t.promo_event, t.confounder_type,
                   t.discount_pct, {", ".join("m." + c for c in DEPTH)}
            FROM ({' UNION ALL '.join(parts)}) m LEFT JOIN ({DAY_TAGS}) t ON t.day = m.date""")


def build_meta_days(con, raw: set[str], lo: str, hi: str) -> int:
    """meta_daily_insights again for the days [lo, hi] only (a hands-free pull touched just those): the same rows a
    full build makes, without rewriting the rest of the history."""
    con.execute("DELETE FROM meta_daily_insights WHERE date BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)", [lo, hi])
    where = f"TRY_CAST(date_start AS DATE) BETWEEN DATE '{lo}' AND DATE '{hi}'"
    _insert_meta_daily(con, _meta_daily_parts(con, raw, where))
    return con.execute("SELECT count(*) FROM meta_daily_insights WHERE date BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)",
                       [lo, hi]).fetchone()[0]


def build_meta(con, raw: set[str]) -> dict:
    out = {}
    con.execute("DELETE FROM meta_daily_insights")
    _insert_meta_daily(con, _meta_daily_parts(con, raw))
    out["meta_daily_insights"] = con.execute("SELECT count(*) FROM meta_daily_insights").fetchone()[0]

    con.execute("DELETE FROM meta_monthly_insights")
    parts = []
    for level, t, eid, ename in [("campaign", "meta_campaign_monthly", "campaign_id", "campaign_name"),
                                 ("adset", "meta_adset_monthly", "adset_id", "adset_name"),
                                 ("ad", "meta_ad_monthly", "ad_id", "ad_name")]:
        if t not in raw:
            continue
        c = _raw_cols(con, t)
        parts.append(f"""SELECT month, '{level}', {eid}, {_col(c, ename)}, {_col(c, 'campaign_id')}, {_col(c, 'adset_id')},
                                {_col(c, 'ad_id')}, {_col(c, 'creative_id')}, {_attr(c)}, {_metrics(c)},
                                {_col(c, 'video_plays', 'BIGINT')}, {_col(c, 'video_p25', 'BIGINT')}, {_col(c, 'video_p50', 'BIGINT')},
                                {_col(c, 'video_p75', 'BIGINT')}, {_col(c, 'video_p100', 'BIGINT')},
                                {_col(c, 'video_avg_watch_time_s', 'DOUBLE')} FROM raw.{t}""")
    if parts:
        con.execute("INSERT INTO meta_monthly_insights " + " UNION ALL ".join(parts))
    out["meta_monthly_insights"] = con.execute("SELECT count(*) FROM meta_monthly_insights").fetchone()[0]

    out["meta_creatives"] = build_creatives(con, raw)
    out["meta_activity_log"] = build_activity(con, raw)
    return out


def build_creatives(con, raw: set[str]) -> int:
    con.execute("DELETE FROM meta_creatives")
    if "meta_creatives" in raw:
        c = _raw_cols(con, "meta_creatives")
        cols = ["ad_id", "creative_id", "ad_name", "adset_id", "campaign_id", "campaign_name", "format", "object_type",
                "primary_text", "headline", "description", "cta", "destination_url"]
        ints = ["n_images", "n_videos", "n_carousel_cards"]
        tail = ["video_ids", "video_lengths_s", "image_url", "thumbnail_url"]
        sel = [_col(c, x) for x in cols] + [_col(c, x, "INTEGER") for x in ints] + [_col(c, x) for x in tail]
        con.execute(f"INSERT INTO meta_creatives SELECT {', '.join(sel)} FROM raw.meta_creatives")
    return con.execute("SELECT count(*) FROM meta_creatives").fetchone()[0]


def build_activity(con, raw: set[str]) -> int:
    con.execute("DELETE FROM meta_activity_log")
    if "meta_activity_log" in raw:
        c = _raw_cols(con, "meta_activity_log")
        rest = ["event_type", "actor_id", "actor_name", "application_name", "object_id", "object_name", "campaign_id",
                "change_type", "old_value", "new_value", "extra_data"]
        # The file holds the account's own clock time with no offset ("2026-11-27 19:39" IST). The loader may type it as
        # a UTC timestamp-with-zone; read it back as the wall-clock value it was, never shifted by the machine's zone.
        typ = con.execute("""SELECT data_type FROM information_schema.columns WHERE table_schema = 'raw'
                             AND table_name = 'meta_activity_log' AND column_name = 'datetime_ist'""").fetchone()
        ts = "timezone('UTC', datetime_ist)" if typ and "TIME ZONE" in typ[0] else "TRY_CAST(datetime_ist AS TIMESTAMP)"
        con.execute(f"""INSERT INTO meta_activity_log
            SELECT _row_key, {ts}, {', '.join(_col(c, x) for x in rest)}
            FROM raw.meta_activity_log WHERE {ts} IS NOT NULL""")
    return con.execute("SELECT count(*) FROM meta_activity_log").fetchone()[0]


# ------------------------------------------------------------------ store and costs

def _df(con, t: str) -> pd.DataFrame | None:
    return con.execute(f"SELECT * EXCLUDE (_dlt_load_id, _dlt_id) FROM raw.{t}").df()


def build_costs(con, raw: set[str]) -> dict:
    con.execute("DELETE FROM category_margins")
    if "cost_category_margins" in raw:
        cm = _raw_cols(con, "cost_category_margins")
        con.execute(f"""INSERT INTO category_margins SELECT {_col(cm, 'product_group', None, 'metal')}, product_type,
                       CAST(gross_margin_pct AS DOUBLE), basis FROM raw.cost_category_margins""")
    # Rebuilt whole every time, so it is dropped and created from the current schema: a warehouse made before the
    # 'console' cost source (an owner's dated edit in the console) existed still gets the new CHECK.
    con.execute("DROP TABLE IF EXISTS sku_cogs_master")
    con.execute(warehouse.DDL["sku_cogs_master"])
    if "cost_sku_cogs" in raw:
        c = _raw_cols(con, "cost_sku_cogs")
        con.execute(f"""INSERT INTO sku_cogs_master
            SELECT sku, {_col(c, 'variant_id')}, {_col(c, 'product_title', None, 'product_name')}, CAST(unit_cogs AS DOUBLE),
                   COALESCE({_col(c, 'currency')}, 'INR'), COALESCE({_col(c, 'cogs_source')}, 'csv'),
                   CAST(valid_from AS DATE), {_col(c, 'valid_to', 'DATE')}
            FROM raw.cost_sku_cogs""")
    con.execute("DELETE FROM store_monthly_report")
    if "store_monthly_report" in raw:
        c = _raw_cols(con, "store_monthly_report")
        con.execute(f"""INSERT INTO store_monthly_report
            SELECT month, CAST({_col(c, 'revenue', None, 'sales', 'sales_rs')} AS DOUBLE), {_col(c, 'orders', 'INTEGER')},
                   {_col(c, 'items', 'INTEGER')}, {_col(c, 'return_items', 'INTEGER')}, {_col(c, 'refunds', 'DOUBLE')},
                   {_col(c, 'cod_share_pct', 'DOUBLE')}, 'inputs/store_monthly.csv'
            FROM raw.store_monthly_report""")
    return {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("category_margins", "sku_cogs_master", "store_monthly_report")}


def margin_mode(con) -> str:
    if con.execute("SELECT count(*) FROM sku_cogs_master").fetchone()[0]:
        return "POAS_EXACT"
    if con.execute("SELECT count(*) FROM category_margins").fetchone()[0]:
        return "POAS_ESTIMATED"
    return "ROAS_MER_FALLBACK"


def _cost_order_lines(con, raw: set[str], brand: str, df_raw: pd.DataFrame, brand_root: Path | None = None) -> tuple[pd.DataFrame, str, list[str], str]:
    from core.engine.products import normalize
    df = normalize(df_raw.drop(columns=["_row_key", "_row_hash"], errors="ignore"))
    for c in ("utm_source", "utm_medium", "utm_campaign", "utm_content", "customer_id", "payment_mode", "status", "product_group",
              "product_type", "sku", "product_name"):
        if c not in df.columns:
            df[c] = None
    df["order_ts"] = pd.to_datetime(df.order_ts, format="mixed")
    for c in ("quantity", "price", "discount", "refund"):
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
    df["returned"] = df.returned.astype(str).str.lower().isin(["true", "1", "yes"])
    mode = margin_mode(con)
    ca = con.execute("SELECT * FROM raw.cost_assumptions").df() if "cost_assumptions" in raw else None
    if ca is not None and len(ca):
        from core.engine.metrics import dated_cost_assumptions
        periods = dated_cost_assumptions(ca.fillna("").to_dict("records"), "brand")
        costs = periods if len(periods) > 1 else periods[0][1]
    else:
        costs = load_cost_assumptions(AGENT_DIR / "templates" / "cost_assumptions.csv", "default")
    mt = MarginTable(con.execute("SELECT product_group, product_type, gross_margin_pct FROM category_margins").df()) \
        if mode != "ROAS_MER_FALLBACK" else None
    cogs = con.execute("SELECT sku, unit_cogs, valid_from, cogs_source FROM sku_cogs_master ORDER BY valid_from").df() if mode == "POAS_EXACT" else None
    notes: list[str] = []
    from core.engine.cost_index import CostIndex
    cal = con.execute("SELECT start_date, end_date, status, gift_min_order, gift_cost FROM sales_calendar").df()
    g = add_gross_profit(df, mode, costs, mt, cogs, notes, CostIndex.load(brand_root) if brand_root else None, cal)
    # Ids from the store are hashed again with the brand id, so a key never matches across brands.
    g["customer_key"] = g.customer_id.map(lambda x: None if x in (None, "") or pd.isna(x)
                                          else hashlib.sha256(f"{brand}:{x}".encode()).hexdigest()[:20])
    g["order_date"] = g.order_ts.dt.date
    g["is_cod"] = g.payment_mode.astype(str).str.lower().eq("cod")
    g["unit_cogs"] = g["unit_cogs"] if "unit_cogs" in g else None
    g["margin_mode"] = mode
    g["source_system"] = "inputs/order_lines.csv"
    cost_src = (costs[-1][1] if isinstance(costs, list) else costs).source
    return g, mode, notes, cost_src


_ORDER_ENRICHED_COLS = [
    "order_id", "line_id", "customer_key", "order_ts", "order_date", "sku", "product_name", "product_type", "product_group",
    "quantity", "price", "discount", "net_revenue", "returned", "refund", "payment_mode", "is_cod", "status",
    "utm_source", "utm_medium", "utm_campaign", "utm_content", "unit_cogs", "product_gp", "order_costs",
    "returns_loss", "gross_profit", "margin_mode",
]


def _insert_orders_enriched(con, g: pd.DataFrame) -> None:
    if g.empty:
        return
    con.register("_orders", g[_ORDER_ENRICHED_COLS])
    try:
        con.execute(f"""INSERT INTO orders_enriched
            SELECT o.*, COALESCE(t.is_promo_day, false), t.promo_event, o_src.src
            FROM _orders o
            LEFT JOIN ({DAY_TAGS}) t ON t.day = o.order_date
            CROSS JOIN (SELECT 'inputs/order_lines.csv' AS src) o_src""")
    finally:
        con.unregister("_orders")


def build_orders(con, raw: set[str], brand: str, brand_root: Path | None = None) -> dict:
    con.execute("DELETE FROM orders_enriched")
    if "store_order_lines" not in raw:
        return {"orders_enriched": 0, "margin_mode": margin_mode(con)}
    df_raw = _df(con, "store_order_lines")
    if df_raw is None or df_raw.empty:
        return {"orders_enriched": 0, "margin_mode": margin_mode(con)}
    g, mode, notes, cost_src = _cost_order_lines(con, raw, brand, df_raw, brand_root)
    _insert_orders_enriched(con, g)
    return {"orders_enriched": len(g), "margin_mode": mode, "notes": notes, "cost_assumptions": cost_src}


def build_orders_window(con, raw: set[str], brand: str, lo: str, hi: str, brand_root: Path | None = None) -> dict:
    """In-place windowed order upsert for [lo, hi] only (e.g. yesterday + today): avoids wiping/re-costing 10k+
    historical lines on every quick refresh. Falls back to full build_orders when orders_enriched is empty."""
    if "store_order_lines" not in raw:
        return {"orders_enriched": 0, "margin_mode": margin_mode(con)}
    existing = con.execute("SELECT count(*) FROM orders_enriched").fetchone()[0]
    if not existing:
        return build_orders(con, raw, brand, brand_root)
    df_raw = con.execute(
        """SELECT * EXCLUDE (_dlt_load_id, _dlt_id) FROM raw.store_order_lines
           WHERE TRY_CAST(order_ts AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)""",
        [lo, hi],
    ).df()
    con.execute("DELETE FROM orders_enriched WHERE order_date BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)", [lo, hi])
    if df_raw.empty:
        return {"orders_enriched_window": 0, "margin_mode": margin_mode(con)}
    # Also drop any matching order_id whose timestamp shifted into this window so PK (order_id, line_id) never collides
    oids = sorted({str(x) for x in df_raw["order_id"].dropna().tolist() if str(x)})
    if oids:
        con.register("_win_oids", pd.DataFrame({"oid": oids}))
        try:
            con.execute("DELETE FROM orders_enriched WHERE order_id IN (SELECT oid FROM _win_oids)")
        finally:
            con.unregister("_win_oids")
    g, mode, notes, cost_src = _cost_order_lines(con, raw, brand, df_raw, brand_root)
    _insert_orders_enriched(con, g)
    return {"orders_enriched_window": len(g), "margin_mode": mode, "notes": notes, "cost_assumptions": cost_src}


def build_shipments(con, raw: set[str]) -> dict:
    """main.shipments from raw.store_shipments (already in the contract's columns, one row per order)."""
    con.execute("DELETE FROM shipments")
    if "store_shipments" not in raw:
        return {"shipments": 0}
    from core.engine.shipping import STATUSES, typed
    df = _df(con, "store_shipments").drop(columns=["_row_key", "_row_hash"], errors="ignore").fillna("")
    if df.empty:
        return {"shipments": 0}
    for c in ("ship_date", "pincode", "zip", "city", "state", "country", "courier", "payment_mode", "status_date", "shipping_cost"):
        if c not in df.columns:
            df[c] = ""
    g = typed(df)
    g = g[g.status.isin(STATUSES)].assign(source_system="inputs/shipments.csv")
    g["postal"] = g.postal.replace({"": None})
    cols = ["order_id", "ship_date", "postal", "postal_prefix", "city", "state", "country", "courier", "payment_mode", "status",
            "status_date", "shipping_cost", "source_system"]
    con.register("_ship", g[cols])
    con.execute("INSERT INTO shipments SELECT * FROM _ship")
    con.unregister("_ship")
    return {"shipments": len(g)}


def build_window(brand_root: str | Path, lo: str | None, hi: str | None, *, orders: bool = False,
                 orders_lo: str | None = None, orders_hi: str | None = None,
                 structure: bool = False, activity: bool = False, costs: bool = False, calendar: bool = False,
                 channels: bool = False) -> dict:
    """The build after a hands-free pull: meta_daily_insights for [lo, hi] only, and the order, cost, calendar,
    channel, creative and change-log tables only when their files changed. When orders_lo/orders_hi are provided and
    costs did not change, updates only that date window of orders_enriched in place instead of wiping all history."""
    brand_root = Path(brand_root).resolve()
    con = warehouse.connect(brand_root / "warehouse.duckdb")
    try:
        raw = _raw_tables(con)
        con.execute("BEGIN")
        out: dict = {}
        if calendar:
            out["sales_calendar"] = build_calendar(con, raw)
        if costs:
            out |= build_costs(con, raw)
        if lo and hi:
            out["meta_days"] = build_meta_days(con, raw, lo, hi)
        if structure:
            out["meta_creatives"] = build_creatives(con, raw)
        if activity:
            out["meta_activity_log"] = build_activity(con, raw)
        if orders or costs:      # order margins are costed from the cost tables
            if orders and not costs and orders_lo and orders_hi:
                out |= build_orders_window(con, raw, brand_root.name, orders_lo, orders_hi, brand_root)
            else:
                out |= build_orders(con, raw, brand_root.name, brand_root)
        if orders or costs or channels:
            try:
                from core.engine import blended
                out |= blended.build_tables(con, brand_root)
            except Exception as e:
                out["channel_spend"] = {"error": f"{type(e).__name__}: {e}"[:300]}
        if structure or activity:
            try:
                from core.memory import derived
                out["derived"] = derived.build(brand_root, con)
            except Exception as e:
                out["derived"] = {"error": f"{type(e).__name__}: {e}"[:300]}
        con.execute("COMMIT")
        return out
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()


def build(brand_root: str | Path) -> dict:
    brand_root = Path(brand_root).resolve()
    con = warehouse.connect(brand_root / "warehouse.duckdb")
    try:
        warehouse.init_schema(con)
        raw = _raw_tables(con)
        con.execute("BEGIN")
        out = {"sales_calendar": build_calendar(con, raw)}
        out |= build_costs(con, raw)
        out |= build_meta(con, raw)
        out |= build_orders(con, raw, brand_root.name, brand_root)
        out |= build_shipments(con, raw)
        try:  # other ad channels' spend and each order's channel (core/engine/blended.py); never blocks the money tables
            from core.engine import blended
            out |= blended.build_tables(con, brand_root)
        except Exception as e:
            out["channel_spend"] = {"error": f"{type(e).__name__}: {e}"[:300]}
        try:  # derived tables (budget events, audiences, ad elements); a gap here never blocks the money tables
            from core.memory import derived
            out["derived"] = derived.build(brand_root, con)
        except Exception as e:
            out["derived"] = {"error": f"{type(e).__name__}: {e}"[:300]}
        try:  # web analytics (GA4) from inputs/ga4: schema ga4; a brand without it is skipped quietly
            from core.connect import ga4_ingest
            out["ga4"] = ga4_ingest.load_warehouse(brand_root, con)
        except Exception as e:
            out["ga4"] = {"error": f"{type(e).__name__}: {e}"[:300]}
        safe_query.build_views(con)
        con.execute("COMMIT")
        return out
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()


if __name__ == "__main__":
    import json
    print(json.dumps(build(sys.argv[1]), indent=2, default=str))
