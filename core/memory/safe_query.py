"""The privacy wall: what the AI may read from a brand's warehouse and files, and what it may never see.

Raw order rows, customer keys, store exports and dlt's raw tables stay behind the wall. The AI gets the core Meta tables,
the calendar, the store's own monthly report, costs, the ledger, and the aggregate views in schema `safe` below, which
scripts compute in SQL (no model). Groups smaller than MIN_GROUP customers are blanked, so no view can point at a person.

    safe.orders_daily              day: orders, lines, units, revenue, discount, gross profit, promo tag
    safe.orders_monthly_by_product month x product group x product type: orders, units, revenue, gross profit
    safe.customers_monthly         month: buying customers, first-time vs returning, their revenue
    safe.product_paths             first product type -> second product type bought later (customers, median days)
    safe.shipping_by_state         state x payment mode: finished orders, RTO, returned, charged back (optional shipping data)

check(sql) is called by the agent's query_warehouse tool before every query; PRIVATE_PATHS is used by the agent's
file-read guards (core/runtime/pysandbox.py and subscription.py).
"""

from __future__ import annotations

import re

import duckdb

MIN_GROUP = 5
BLOCKED_SCHEMAS = {"raw"}
BLOCKED_TABLES = {"orders_enriched", "shipments"}
# Never readable by an AI tool: original store exports (unhashed ids), keys, dlt state and the warehouse file itself.
PRIVATE_PATHS = ("/inputs/drop/", "/inputs/source/", "/inputs/import_purchases.py", "/inputs/order_lines_import_report.json",
                 "/.dlt/", "/warehouse.duckdb", "/.env")
# Order lines (hashed customer ids, no personal data): readable unless the owner turns privacy.agent_reads_order_rows off.
ORDER_ROW_PATHS = ("/inputs/order_lines.csv", "/inputs/shipments.csv")
ORDER_ROW_TABLES = {"orders_enriched", "shipments"}
FILE_FUNCS = re.compile(r"\b(read_csv\w*|read_parquet|read_json\w*|read_text|read_blob|glob|attach|copy|export|import|install|load)\b",
                        re.IGNORECASE)

VIEWS = {
    "orders_daily": """
        SELECT order_date AS date, count(DISTINCT order_id) AS orders, count(*) AS lines, sum(quantity) AS units,
               round(sum(price), 2) AS revenue, round(sum(discount), 2) AS discount, round(sum(gross_profit), 2) AS gross_profit,
               any_value(margin_mode) AS margin_mode, bool_or(is_promo_day) AS is_promo_day, any_value(promo_event) AS promo_event
        FROM main.orders_enriched GROUP BY 1""",
    "orders_monthly_by_product": """
        SELECT strftime(order_date, '%Y-%m') AS month, product_group, product_type,
               count(DISTINCT order_id) AS orders, sum(quantity) AS units, round(sum(price), 2) AS revenue,
               round(sum(gross_profit), 2) AS gross_profit, any_value(margin_mode) AS margin_mode
        FROM main.orders_enriched GROUP BY 1, 2, 3""",
    "customers_monthly": f"""
        WITH firsts AS (SELECT customer_key, min(order_date) AS first_date FROM main.orders_enriched GROUP BY 1),
             m AS (SELECT strftime(o.order_date, '%Y-%m') AS month, o.customer_key,
                          (strftime(f.first_date, '%Y-%m') = strftime(o.order_date, '%Y-%m')) AS is_new, sum(o.price) AS revenue
                   FROM main.orders_enriched o JOIN firsts f USING (customer_key) GROUP BY 1, 2, 3)
        SELECT month, count(*) AS customers, count(*) FILTER (WHERE is_new) AS new_customers,
               count(*) FILTER (WHERE NOT is_new) AS returning_customers,
               round(sum(revenue) FILTER (WHERE NOT is_new), 2) AS returning_revenue
        FROM m GROUP BY 1 HAVING count(*) >= {MIN_GROUP}""",
    "product_paths": f"""
        WITH o AS (SELECT customer_key, order_id, min(order_ts) AS ts, arg_min(product_type, price) AS product_type
                   FROM main.orders_enriched WHERE customer_key IS NOT NULL GROUP BY 1, 2),
             r AS (SELECT customer_key, product_type, ts, row_number() OVER (PARTITION BY customer_key ORDER BY ts) AS n FROM o)
        SELECT a.product_type AS first_product_type, b.product_type AS next_product_type,
               count(*) AS customers, median(date_diff('day', a.ts, b.ts)) AS median_days
        FROM r a JOIN r b ON a.customer_key = b.customer_key AND a.n = 1 AND b.n = 2
        GROUP BY 1, 2 HAVING count(*) >= {MIN_GROUP}""",
}


VIEWS["shipping_by_state"] = f"""
        SELECT coalesce(state, 'Unknown') AS state, payment_mode, count(*) AS finished_orders,
               count(*) FILTER (WHERE status = 'rto') AS rto, count(*) FILTER (WHERE status = 'returned') AS returned,
               count(*) FILTER (WHERE status = 'chargeback') AS chargebacks, count(*) FILTER (WHERE status = 'lost') AS lost
        FROM main.shipments WHERE status <> 'in_transit' GROUP BY 1, 2 HAVING count(*) >= {MIN_GROUP}"""


def build_views(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("CREATE SCHEMA IF NOT EXISTS safe")
    for name, sql in VIEWS.items():
        con.execute(f"CREATE OR REPLACE VIEW safe.{name} AS {sql}")


def order_rows_allowed(brand_root) -> bool:
    """The owner's switch (tuning.yaml privacy.agent_reads_order_rows). Default on; off means totals only."""
    from core.engine.tuning import Tuning
    try:
        return bool(Tuning(brand_root).get("privacy.agent_reads_order_rows"))
    except Exception:
        return False


def check(sql: str, order_rows: bool = False) -> str | None:
    """A reason to refuse this query, or None if it only touches what the AI may see."""
    if FILE_FUNCS.search(sql):
        return "REFUSED: no file, extension or database access from SQL."
    try:
        names = duckdb.get_table_names(sql, qualified=True)
    except duckdb.Error as e:
        return f"REFUSED: could not read the query ({str(e).splitlines()[0]})"
    for n in names:
        base = n.split(" AS ")[0].strip().strip('"').lower()
        parts = [p.strip('"') for p in base.split(".")]
        schema, table = (parts[-2], parts[-1]) if len(parts) > 1 else ("main", parts[0])
        if order_rows and table in ORDER_ROW_TABLES and schema == "main":
            continue
        if schema in BLOCKED_SCHEMAS or table in BLOCKED_TABLES or table.startswith("_dlt"):
            return (f"REFUSED: {base} holds raw rows. Use the safe.* views (orders_daily, orders_monthly_by_product, "
                    "customers_monthly, product_paths) or the core tables.")
    return None


def private_path(path: str, order_rows: bool = False) -> bool:
    p = path.replace("\\", "/").lower()
    return any(x in p for x in PRIVATE_PATHS + (() if order_rows else ORDER_ROW_PATHS))
