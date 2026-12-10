"""Per-brand DuckDB warehouse: clients/<brand>/warehouse.duckdb.

Two layers in one file:
  raw.*   what the dlt pipeline loaded from each source (Meta, store, costs, calendar), one table per source file.
          dlt owns these tables; rows merge on fixed keys, so a re-sync never adds duplicates.
  main.*  the core tables below. The money tables are rebuilt from raw.* on every sync by core/memory/models.py;
          the app tables (decision_ledger, experiments, eval_runs, ...) are only ever appended to.

All math on these tables runs in Python/SQL, never in a model. Every connection is capped at 2 GB of memory (1 GB when
read-only) and 4 threads.

Usage:
    python -m core.memory.warehouse init clients/brand-01/warehouse.duckdb
    python -m core.memory.warehouse check clients/brand-01/warehouse.duckdb
"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import time
from pathlib import Path

import duckdb

SCHEMA_VERSION = "0.2"
MEMORY_LIMIT = "2GB"
READ_ONLY_MEMORY_LIMIT = "1GB"   # reads only; a bigger job spills to the temp folder instead of failing
THREADS = 4                      # DuckDB's default is every core, each with its own working memory
MARGIN_MODES = "('POAS_EXACT','POAS_ESTIMATED','ROAS_MER_FALLBACK')"

_METRICS = """
            spend                DECIMAL(18,4) NOT NULL DEFAULT 0,
            impressions          BIGINT,
            reach                BIGINT,
            frequency            DOUBLE,
            link_clicks          BIGINT,
            landing_page_views   BIGINT,
            add_to_cart          BIGINT,
            initiate_checkout    BIGINT,
            purchases            DOUBLE,
            purchase_value       DECIMAL(18,4),
            video_3s_plays       BIGINT,
            thruplays            BIGINT,"""

DDL: dict[str, str] = {
    # Day grain, any level (account, campaign, adset, ad). Tagged with the sales calendar (promo days).
    "meta_daily_insights": f"""
        CREATE TABLE IF NOT EXISTS meta_daily_insights (
            date                 DATE NOT NULL,
            level                VARCHAR NOT NULL CHECK (level IN ('account','campaign','adset','ad')),
            entity_id            VARCHAR NOT NULL,
            entity_name          VARCHAR,
            campaign_id          VARCHAR,
            adset_id             VARCHAR,
            ad_id                VARCHAR,
            attribution_setting  VARCHAR NOT NULL DEFAULT 'default',{_METRICS}
            is_promo_day         BOOLEAN NOT NULL DEFAULT false,
            promo_event          VARCHAR,
            confounder_type      VARCHAR,
            discount_pct         DOUBLE,
            -- how far plays got (ad days only so far): NULL until a pull asked Meta for them, never 0 for "not pulled"
            video_p25            BIGINT,
            video_p50            BIGINT,
            video_p75            BIGINT,
            video_p100           BIGINT,
            PRIMARY KEY (level, entity_id, date, attribution_setting)
        )""",
    # Month grain for campaigns, ad sets and ads (Meta's own monthly numbers, incl. video depth).
    "meta_monthly_insights": f"""
        CREATE TABLE IF NOT EXISTS meta_monthly_insights (
            month                VARCHAR NOT NULL,
            level                VARCHAR NOT NULL CHECK (level IN ('campaign','adset','ad')),
            entity_id            VARCHAR NOT NULL,
            entity_name          VARCHAR,
            campaign_id          VARCHAR,
            adset_id             VARCHAR,
            ad_id                VARCHAR,
            creative_id          VARCHAR,
            attribution_setting  VARCHAR NOT NULL DEFAULT 'default',{_METRICS}
            video_plays          BIGINT,
            video_p25            BIGINT,
            video_p50            BIGINT,
            video_p75            BIGINT,
            video_p100           BIGINT,
            video_avg_watch_time_s DOUBLE,
            PRIMARY KEY (level, entity_id, month, attribution_setting)
        )""",
    # One row per ad: its creative, copy and media.
    "meta_creatives": """
        CREATE TABLE IF NOT EXISTS meta_creatives (
            ad_id                VARCHAR PRIMARY KEY,
            creative_id          VARCHAR,
            ad_name              VARCHAR,
            adset_id             VARCHAR,
            campaign_id          VARCHAR,
            campaign_name        VARCHAR,
            format               VARCHAR,
            object_type          VARCHAR,
            primary_text         VARCHAR,
            headline             VARCHAR,
            description          VARCHAR,
            cta                  VARCHAR,
            destination_url      VARCHAR,
            n_images             INTEGER,
            n_videos             INTEGER,
            n_carousel_cards     INTEGER,
            video_ids            VARCHAR,
            video_lengths_s      VARCHAR,
            image_url            VARCHAR,
            thumbnail_url        VARCHAR
        )""",
    # Every change made in the ad account (who, what, old and new value).
    "meta_activity_log": """
        CREATE TABLE IF NOT EXISTS meta_activity_log (
            row_key              VARCHAR PRIMARY KEY,
            event_time           TIMESTAMP NOT NULL,
            event_type           VARCHAR,
            actor_id             VARCHAR,
            actor_name           VARCHAR,
            application_name     VARCHAR,
            object_id            VARCHAR,
            object_name          VARCHAR,
            campaign_id          VARCHAR,
            change_type          VARCHAR,
            old_value            VARCHAR,
            new_value            VARCHAR,
            extra_data           VARCHAR
        )""",
    # Line-item grain so the LTV engine can follow product sequences per customer. Any store maps into this.
    # customer_key is a one-way hash of the store's customer id: no names, emails, phones or addresses land here.
    "orders_enriched": f"""
        CREATE TABLE IF NOT EXISTS orders_enriched (
            order_id             VARCHAR NOT NULL,
            line_id              VARCHAR NOT NULL,
            customer_key         VARCHAR,
            order_ts             TIMESTAMP NOT NULL,
            order_date           DATE NOT NULL,
            sku                  VARCHAR,
            product_name         VARCHAR,
            product_type         VARCHAR,
            product_group        VARCHAR,
            quantity             INTEGER NOT NULL,
            price                DECIMAL(18,4) NOT NULL,
            discount             DECIMAL(18,4) DEFAULT 0,
            net_revenue          DECIMAL(18,4),
            returned             BOOLEAN NOT NULL DEFAULT false,
            refund               DECIMAL(18,4) DEFAULT 0,
            payment_mode         VARCHAR,
            is_cod               BOOLEAN,
            status               VARCHAR,
            utm_source           VARCHAR,
            utm_medium           VARCHAR,
            utm_campaign         VARCHAR,
            utm_content          VARCHAR,
            unit_cogs            DECIMAL(18,4),
            product_gp           DECIMAL(18,4),
            order_costs          DECIMAL(18,4),
            returns_loss         DECIMAL(18,4),
            gross_profit         DECIMAL(18,4),
            margin_mode          VARCHAR NOT NULL CHECK (margin_mode IN {MARGIN_MODES}),
            is_promo_day         BOOLEAN NOT NULL DEFAULT false,
            promo_event          VARCHAR,
            source_system        VARCHAR,
            PRIMARY KEY (order_id, line_id)
        )""",
    # Optional shipping data, one row per order (its latest status), from inputs/shipments.csv (core/engine/shipping.py).
    # Area-level location only (pincode or ZIP, city, state, country); no names, phones or street addresses.
    "shipments": """
        CREATE TABLE IF NOT EXISTS shipments (
            order_id        VARCHAR NOT NULL PRIMARY KEY,
            ship_date       DATE,
            postal          VARCHAR,
            postal_prefix   VARCHAR,
            city            VARCHAR,
            state           VARCHAR,
            country         VARCHAR,
            courier         VARCHAR,
            payment_mode    VARCHAR,
            status          VARCHAR NOT NULL CHECK (status IN ('delivered','rto','returned','chargeback','in_transit','lost')),
            status_date     DATE,
            shipping_cost   DOUBLE,
            source_system   VARCHAR
        )""",
    # One row per SKU cost period. Tier 1 (POAS_EXACT) reads this.
    "sku_cogs_master": """
        CREATE TABLE IF NOT EXISTS sku_cogs_master (
            sku             VARCHAR NOT NULL,
            variant_id      VARCHAR,
            product_title   VARCHAR,
            unit_cogs       DECIMAL(18,4) NOT NULL CHECK (unit_cogs >= 0),
            currency        VARCHAR NOT NULL,
            cogs_source     VARCHAR NOT NULL CHECK (cogs_source IN ('google_sheet','csv','csv_file','shopify_unit_cost','order_line_cost','database','console')),
            valid_from      DATE NOT NULL,
            valid_to        DATE,
            PRIMARY KEY (sku, valid_from)
        )""",
    # Tier 2 (POAS_ESTIMATED): gross margin by product group and product type ('*' = any).
    "category_margins": """
        CREATE TABLE IF NOT EXISTS category_margins (
            product_group    VARCHAR NOT NULL,
            product_type     VARCHAR NOT NULL,
            gross_margin_pct DOUBLE NOT NULL CHECK (gross_margin_pct BETWEEN 0 AND 100),
            basis            VARCHAR,
            PRIMARY KEY (product_group, product_type)
        )""",
    # Sales, festivals, launches, stockouts and tracking outages. Every insight and order day is joined to it.
    "sales_calendar": """
        CREATE TABLE IF NOT EXISTS sales_calendar (
            event_name     VARCHAR NOT NULL,
            start_date     DATE NOT NULL,
            end_date       DATE NOT NULL,
            event_type     VARCHAR NOT NULL CHECK (event_type IN ('sale','festival','launch','stockout','tracking_bug','other')),
            discount_pct   DOUBLE,
            is_sale        BOOLEAN NOT NULL,
            status         VARCHAR NOT NULL CHECK (status IN ('draft','confirmed','rejected')),
            source         VARCHAR,
            evidence       VARCHAR,
            notes          VARCHAR,
            gift_min_order DOUBLE,
            gift_cost      DOUBLE,
            PRIMARY KEY (event_name, start_date),
            CHECK (end_date >= start_date)
        )""",
    # The store's own monthly report: the owner's source of truth for revenue.
    "store_monthly_report": """
        CREATE TABLE IF NOT EXISTS store_monthly_report (
            month          VARCHAR PRIMARY KEY,
            revenue        DECIMAL(18,2) NOT NULL,
            orders         INTEGER,
            items          INTEGER,
            return_items   INTEGER,
            refunds        DECIMAL(18,2),
            cod_share_pct  DOUBLE,
            source         VARCHAR NOT NULL
        )""",
    # Pre-registered tests: hypothesis, metric and readout date fixed before launch.
    "experiments": """
        CREATE TABLE IF NOT EXISTS experiments (
            experiment_id   VARCHAR PRIMARY KEY,
            name            VARCHAR NOT NULL,
            hypothesis      VARCHAR NOT NULL,
            primary_metric  VARCHAR NOT NULL,
            design          JSON,
            status          VARCHAR NOT NULL CHECK (status IN ('planned','running','stopped','read_out')),
            start_date      DATE,
            readout_date    DATE,
            result          JSON,
            created_at      TIMESTAMP NOT NULL DEFAULT current_timestamp
        )""",
    # Output of retro_attribution.py (Milestone 1).
    "campaign_retro_poas": """
        CREATE TABLE IF NOT EXISTS campaign_retro_poas (
            run_id               VARCHAR NOT NULL,
            window_start         DATE NOT NULL,
            window_end           DATE NOT NULL,
            campaign_id          VARCHAR NOT NULL,
            campaign_name        VARCHAR,
            spend                DECIMAL(18,4),
            meta_purchase_value  DECIMAL(18,4),
            meta_roas            DOUBLE,
            shopify_net_sales    DECIMAL(18,4),
            shopify_gross_profit DECIMAL(18,4),
            poas                 DOUBLE,
            blended_mer          DOUBLE,
            margin_mode          VARCHAR NOT NULL CHECK (margin_mode IN ('POAS_EXACT','POAS_ESTIMATED','ROAS_MER_FALLBACK')),
            data_quality_tags    VARCHAR[],
            target_roas          DOUBLE,
            is_roas_trap         BOOLEAN,
            computed_at          TIMESTAMP NOT NULL DEFAULT current_timestamp,
            PRIMARY KEY (run_id, campaign_id)
        )""",
    # Output of ltv_sequence_engine.py (Milestone 1): X -> Y edges.
    "product_transition_graph": """
        CREATE TABLE IF NOT EXISTS product_transition_graph (
            run_id                    VARCHAR NOT NULL,
            from_sku                  VARCHAR NOT NULL,
            to_sku                    VARCHAR NOT NULL,
            step                      INTEGER NOT NULL DEFAULT 1,
            window_days               INTEGER NOT NULL,
            n_from_customers          INTEGER NOT NULL,
            n_transitions             INTEGER NOT NULL,
            p_y_given_x               DOUBLE,
            lift                      DOUBLE,
            median_days               DOUBLE,
            expected_incremental_gp   DECIMAL(18,4),
            computed_at               TIMESTAMP NOT NULL DEFAULT current_timestamp,
            PRIMARY KEY (run_id, from_sku, to_sku, step)
        )""",
    # Append-only, hash-chained event log. Write only through episodic_ledger.py.
    "decision_ledger": """
        CREATE TABLE IF NOT EXISTS decision_ledger (
            seq          BIGINT PRIMARY KEY,
            ticket_id    VARCHAR NOT NULL,
            event_type   VARCHAR NOT NULL CHECK (event_type IN (
                             'proposed','validated','blocked','approved','rejected',
                             'executed','rolled_back','outcome','note')),
            skill        VARCHAR,
            actor        VARCHAR NOT NULL,
            autonomy_level INTEGER,
            payload      JSON NOT NULL,
            created_at   TIMESTAMP NOT NULL,
            prev_hash    VARCHAR NOT NULL,
            row_hash     VARCHAR NOT NULL UNIQUE
        )""",
    # One row per graded response in the Golden Suite / Blind Arena (Milestone 4).
    "eval_runs": """
        CREATE TABLE IF NOT EXISTS eval_runs (
            run_id             VARCHAR NOT NULL,
            case_id            VARCHAR NOT NULL,
            suite              VARCHAR NOT NULL,
            skill              VARCHAR,
            model              VARCHAR NOT NULL,
            prompt_version     VARCHAR,
            blind_label        VARCHAR,
            score_total        DOUBLE CHECK (score_total BETWEEN 0 AND 8),
            rubric             JSON,
            why_note           VARCHAR,
            judge              VARCHAR,
            input_tokens       BIGINT,
            output_tokens      BIGINT,
            cache_read_tokens  BIGINT,
            ttft_ms            DOUBLE,
            latency_ms         DOUBLE,
            cost_usd           DECIMAL(18,6),
            trace_id           VARCHAR,
            created_at         TIMESTAMP NOT NULL DEFAULT current_timestamp,
            PRIMARY KEY (run_id, case_id, model)
        )""",
}

CORE_TABLES: tuple[str, ...] = tuple(DDL)
# The playbook's nine core tables (all in CORE_TABLES).
PLAYBOOK_TABLES = ("meta_daily_insights", "meta_creatives", "meta_activity_log", "orders_enriched", "sku_cogs_master",
                   "sales_calendar", "decision_ledger", "experiments", "eval_runs")
# Rebuilt from raw.* on every sync. Everything else is append-only app state and is never rebuilt.
DERIVED_TABLES = ("meta_daily_insights", "meta_monthly_insights", "meta_creatives", "meta_activity_log", "orders_enriched",
                  "sku_cogs_master", "category_margins", "sales_calendar", "store_monthly_report", "shipments")


def tune(con: duckdb.DuckDBPyConnection, read_only: bool = False, path: str | Path = ":memory:") -> duckdb.DuckDBPyConnection:
    """Cap memory and threads. DuckDB keeps these per open file, so every connection to one file in this process
    shares them; a read-only file spills to a folder of its own under the OS temp folder (always writable)."""
    sets = [f"SET memory_limit = '{READ_ONLY_MEMORY_LIMIT if read_only else MEMORY_LIMIT}'", f"SET threads = {THREADS}"]
    if read_only and str(path) != ":memory:":
        tag = hashlib.sha1(str(Path(path).resolve()).lower().encode()).hexdigest()[:12]
        tmp = Path(tempfile.gettempdir()) / "aib-duckdb" / f"{os.getpid()}-{tag}"
        try:
            tmp.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        sets.append("SET temp_directory = '" + str(tmp).replace("'", "''") + "'")
    for sql in sets:
        try:
            con.execute(sql)
        except duckdb.Error:   # e.g. a lower limit while another reader of the same file holds more: keep the current one
            pass
    return con


def open_db(path: str | Path = ":memory:", read_only: bool = False, config: dict | None = None) -> duckdb.DuckDBPyConnection:
    """duckdb.connect with the caps above and nothing else: no retry, the same errors as duckdb.connect."""
    con = duckdb.connect(str(path), read_only=read_only, config=config or {})
    return tune(con, read_only, path)


def connect(path: str | Path = ":memory:", read_only: bool = False) -> duckdb.DuckDBPyConnection:
    if path != ":memory:" and not read_only:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    last_err: Exception | None = None
    for attempt, delay in enumerate((0.0, 0.12, 0.25, 0.45, 0.8)):
        if delay:
            time.sleep(delay)
        try:
            con = duckdb.connect(str(path), read_only=read_only)
            return tune(con, read_only, path)
        except duckdb.ConnectionException as exc:
            last_err = exc
            msg = str(exc).lower()
            if read_only and "different configuration" in msg:
                # Same process already holds a RW connection (e.g. background sync write):
                # reuse compatible mode rather than crashing read endpoints with HTTP 500.
                try:
                    con = duckdb.connect(str(path), read_only=False)
                    return tune(con, False, path)
                except Exception:
                    continue
            if not read_only and "different configuration" in msg:
                # A read in another thread of this process (a screen loading) holds a read-only connection for a
                # moment; wait for it like a lock instead of failing the write.
                continue
            if "conflicting lock" in msg or "being used by another process" in msg or "could not set lock" in msg:
                continue
            raise
        except duckdb.IOException as exc:
            last_err = exc
            msg = str(exc).lower()
            if any(k in msg for k in ("being used by another process", "conflicting lock", "could not set lock")):
                continue
            raise
    if last_err is not None:
        raise last_err
    con = duckdb.connect(str(path), read_only=read_only)
    return tune(con, read_only, path)


def _cols(con, table: str) -> list[str]:
    return [r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema='main' AND table_name=? ORDER BY ordinal_position",
        [table]).fetchall()]


def init_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Create any missing core tables. Safe to run again.

    A derived table left over from schema 0.1 (other columns) is dropped and recreated: it holds nothing the next
    sync does not rebuild. When the only change is new columns at the end (10 Dec 2026: the video depth columns of
    meta_daily_insights), they are added in place instead, empty (NULL), so the history stays readable until the next
    full build fills them: a hands-free build only rewrites its own days. App tables (decision_ledger, experiments,
    eval_runs, ...) are never dropped.
    """
    for name, ddl in DDL.items():
        have = _cols(con, name)
        if have and name in DERIVED_TABLES:
            probe = duckdb.connect()
            probe.execute(ddl)
            want = _cols(probe, name)
            info = {r[0]: (r[1], r[2]) for r in probe.execute(
                "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                "WHERE table_schema='main' AND table_name=?", [name]).fetchall()}
            types = {c: t for c, (t, _n) in info.items()}
            probe.close()
            if have != want and want[:len(have)] == have and all(info[c][1] == "YES" for c in want[len(have):]):
                for c in want[len(have):]:
                    con.execute(f"ALTER TABLE {name} ADD COLUMN {c} {types[c]}")
            elif have != want:
                con.execute(f"DROP TABLE {name}")
        con.execute(ddl)


def missing_tables(con: duckdb.DuckDBPyConnection) -> list[str]:
    present = {row[0] for row in con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
    ).fetchall()}
    return [name for name in CORE_TABLES if name not in present]


def has_table(con: duckdb.DuckDBPyConnection, name: str) -> bool:
    """True when `schema.table` exists. Optional pulls (Meta age/gender or placement breakdowns) may not be there yet."""
    schema, table = name.split(".")
    return bool(con.execute("SELECT 1 FROM information_schema.tables WHERE table_schema=? AND table_name=?",
                            [schema, table]).fetchone())


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in {"init", "check"}:
        print(__doc__)
        return 2
    command, path = argv
    con = connect(path)
    if command == "init":
        init_schema(con)
    missing = missing_tables(con)
    if missing:
        print("Missing tables: " + ", ".join(missing))
        return 1
    print(f"OK: {len(CORE_TABLES)} core tables in {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
