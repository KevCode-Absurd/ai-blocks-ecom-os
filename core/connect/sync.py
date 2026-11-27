"""One sync for one brand: fetch what is new -> land it -> load the warehouse -> rebuild core tables -> check -> report.

    python -m core.pack sync <brand>                 the daily run (also what the scheduler calls)
    python -m core.pack sync <brand> --plan          only write the Meta connector plan (what to fetch, read-only)
    python -m core.pack sync <brand> --no-fetch      reload the warehouse from the landing files only
    python -m core.pack sync <brand> --full          reload every row, not just new or changed ones

Routes come from clients/<brand>/connections.yaml (see core/connect/connections.py):
  Meta   mcp: fold in what the AI fetched with the Meta connector (meta/incoming/), then write the next plan
         api: pull the plan's window with the read-only token in the brand's .env (core/connect/meta_pull.py)
  Store  csv_drop: newest export in inputs/drop/ through inputs/store_mapping.yaml
         shopify_api / woocommerce_api: orders changed since the last pull
  Costs  csv files in inputs/, or a Google Sheet (sku, unit_cogs, valid_from) shared as "anyone with the link can view"
Checks (outputs/sync/last_sync.json and sync_report.md): Meta days add up, no duplicate keys, revenue against the
owner's own report, freshness, and what is still waiting on the owner.
"""

from __future__ import annotations

import json
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import pandas as pd

from core.connect import calendar_draft, connections, meta_mcp
from core.connect.landing import merge_rows, read

# ------------------------------------------------------------------ fetch


def fetch_meta(root: Path, conn: dict, today: date) -> dict:
    out: dict = {"route": conn["meta"]["route"]}
    if conn["meta"]["route"] == "mcp":
        out["ingested"] = meta_mcp.ingest(root)
    else:
        out["pulled"] = fetch_meta_api(root, conn, today)
    acct = conn["meta"].get("account_id")
    if acct:
        plan = meta_mcp.plan(root, acct, today=today)
        (root / "outputs" / "sync").mkdir(parents=True, exist_ok=True)
        (root / "outputs" / "sync" / "meta_mcp_plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
        out["next_plan"] = [{"item": i["item"], "window": i["window"]} for i in plan["items"]]
    return out


def fetch_meta_api(root: Path, conn: dict, today: date) -> dict:
    from core.connect.meta_pull import MetaPuller
    token = connections.env(root).get("META_ACCESS_TOKEN")
    if not token:
        return {"skipped": "no META_ACCESS_TOKEN in this brand's .env"}
    plan = meta_mcp.plan(root, conn["meta"]["account_id"], today=today)
    stats = {}
    with tempfile.TemporaryDirectory() as tmp:
        for item in plan["items"]:
            step = {"account_daily": "insights_account_daily", "campaign_daily": "insights_campaign_daily",
                    "activity_log": "activity_log"}.get(item["item"])
            if not step:
                continue
            since, until = (date.fromisoformat(x) for x in item["window"])
            MetaPuller(Path(tmp), conn["meta"]["account_id"], since, min(until, today - timedelta(days=1)), token=token,
                       only=[step], today=today, log=lambda *_: None).run()
            spec = meta_mcp.ITEMS[item["item"]]
            new = read(Path(tmp) / "meta" / spec["file"])
            if new is None:
                continue
            if item["item"] == "activity_log":
                old = read(root / "meta" / spec["file"])
                both = pd.concat([old, new]) if old is not None else new
                both.drop_duplicates().sort_values("datetime_ist", ascending=False).to_csv(root / "meta" / spec["file"], index=False)
                stats[item["item"]] = {"rows": len(new)}
            else:
                stats[item["item"]] = merge_rows(root / "meta" / spec["file"], new, spec["key"], window=(str(since), str(until)),
                                                 window_col="date_start")
    return stats


def fetch_store(root: Path, conn: dict) -> dict:
    route = conn["store"]["route"]
    keys = connections.env(root)
    if route == "csv_drop":
        drop = root / "inputs" / "drop"
        if not (root / "inputs" / "store_mapping.yaml").exists() or not drop.exists() or not any(drop.iterdir()):
            return {"route": route, "skipped": "no export in inputs/drop/ (or no store_mapping.yaml)"}
        from core.connect import store_map
        return {"route": route, **store_map.run(root)}
    from core.connect import store_api
    if route == "shopify_api":
        if not keys.get("SHOPIFY_ACCESS_TOKEN"):
            return {"route": route, "skipped": "no SHOPIFY_ACCESS_TOKEN in this brand's .env"}
        return {"route": route, **store_api.pull_shopify(root, conn["store"]["domain"], keys["SHOPIFY_ACCESS_TOKEN"])}
    if not (keys.get("WOO_CONSUMER_KEY") and keys.get("WOO_CONSUMER_SECRET")):
        return {"route": route, "skipped": "no WOO_CONSUMER_KEY / WOO_CONSUMER_SECRET in this brand's .env"}
    return {"route": route, **store_api.pull_woocommerce(root, conn["store"]["domain"], keys["WOO_CONSUMER_KEY"],
                                                         keys["WOO_CONSUMER_SECRET"])}


def fetch_costs(root: Path, conn: dict) -> dict:
    if conn["costs"]["route"] != "google_sheet" or not conn["costs"].get("google_sheet_id"):
        return {"route": "csv"}
    import httpx
    url = f"https://docs.google.com/spreadsheets/d/{conn['costs']['google_sheet_id']}/export?format=csv"
    r = httpx.get(url, follow_redirects=True, timeout=60)
    r.raise_for_status()
    tmp = root / "inputs" / "sku_cogs.csv.download"
    tmp.write_bytes(r.content)
    df = pd.read_csv(tmp, dtype=str)
    tmp.unlink()
    missing = {"sku", "unit_cogs", "valid_from"} - set(df.columns)
    if missing:
        return {"route": "google_sheet", "error": f"sheet needs columns sku, unit_cogs, valid_from (missing {sorted(missing)})"}
    return {"route": "google_sheet", **merge_rows(root / "inputs" / "sku_cogs.csv", df, ["sku", "valid_from"])}


# ------------------------------------------------------------------ checks

def checks(root: Path, conn: dict, today: date) -> dict:
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    try:
        out: dict = {}
        # 1. Meta: every day's campaigns add up to the account (a short page from Meta would show here)
        d = con.execute("""
            SELECT a.date, a.spend AS account, coalesce(c.spend, 0) AS campaigns
            FROM (SELECT date, spend FROM meta_daily_insights WHERE level='account') a
            LEFT JOIN (SELECT date, sum(spend) spend FROM meta_daily_insights WHERE level='campaign' GROUP BY 1) c USING (date)""").df()
        if not d.empty:
            d["ratio"] = d.campaigns / d.account.where(d.account > 0)
            bad = d[(d.ratio < 0.995) | (d.ratio > 1.005)]
            out["meta_days_add_up"] = {"days": len(d), "days_off_by_more_than_0_5pct": len(bad),
                                       "account_spend": round(float(d.account.sum()), 2),
                                       "campaign_spend": round(float(d.campaigns.sum()), 2),
                                       "gap_pct": round(100 * (1 - d.campaigns.sum() / d.account.sum()), 3),
                                       "worst_days": bad.sort_values("ratio").head(5).astype(str).to_dict("records"),
                                       "explained": len(meta_mcp._sync_state(root / "meta").get("accepted_short_days", {}))}
        # 2. Landing file vs warehouse, to the paisa
        acc = read(root / "meta" / "insights_account_daily.csv")
        if acc is not None:
            wh = con.execute("SELECT sum(spend) FROM meta_daily_insights WHERE level='account'").fetchone()[0] or 0
            out["meta_file_vs_warehouse"] = {"file": round(pd.to_numeric(acc.spend).sum(), 2), "warehouse": round(float(wh), 2)}
        # 3. No duplicate keys anywhere
        dups = {}
        for (t,) in con.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='raw' "
                                "AND table_name NOT LIKE '_dlt%'").fetchall():
            n, k = con.execute(f'SELECT count(*), count(DISTINCT _row_key) FROM raw."{t}"').fetchone()
            if n != k:
                dups[f"raw.{t}"] = n - k
        out["duplicate_rows"] = dups
        # 4. Revenue: warehouse vs the owner's own report, and order lines vs that report
        rep = con.execute("SELECT month, revenue, orders FROM store_monthly_report ORDER BY month").df()
        truth = read(root / conn["store"]["revenue_truth"])
        if not rep.empty and truth is not None:
            col = next(c for c in ("revenue", "sales", "sales_rs") if c in truth.columns)
            src_total = float(pd.to_numeric(truth[col]).sum())
            lines = con.execute("""SELECT strftime(order_date, '%Y-%m') AS month, sum(price) AS lines_revenue,
                                          count(DISTINCT order_id) AS lines_orders FROM orders_enriched GROUP BY 1""").df()
            m = rep.merge(lines, on="month", how="left")
            m["gap_pct"] = 100 * (m.lines_revenue / m.revenue - 1)
            refunds = con.execute("SELECT coalesce(sum(refunds), 0) FROM store_monthly_report").fetchone()[0]
            last = m.month.max()  # the newest month is usually partial, and the two files are rarely pulled the same day
            full = m[m.month < last]
            out["revenue"] = {
                "truth": conn["store"]["revenue_truth"], "basis": conn["store"].get("revenue_basis") or "not stated yet",
                "warehouse_vs_report_pct": round(100 * (float(rep.revenue.sum()) / src_total - 1), 4),
                "months": len(m), "report_total": round(float(m.revenue.sum())), "order_lines_total": round(float(m.lines_revenue.sum())),
                "order_lines_gap_pct": round(100 * (m.lines_revenue.sum() / m.revenue.sum() - 1), 1),
                "months_within_1pct": int((full.gap_pct.abs() <= 1).sum()), "months_compared": len(full),
                "partial_month": {"month": last, "gap_pct": round(float(m[m.month == last].gap_pct.iloc[0]), 1)},
                "refunds_total": round(float(refunds)), "net_revenue_total": round(float(m.revenue.sum()) - float(refunds)),
                "orders_report": int(m.orders.sum()), "orders_lines": int(m.lines_orders.sum())}
        # 5. Freshness
        fresh = {}
        for name, sql in {"meta": "SELECT max(date) FROM meta_daily_insights", "orders": "SELECT max(order_date) FROM orders_enriched",
                          "store_report": "SELECT max(month) FROM store_monthly_report"}.items():
            v = con.execute(sql).fetchone()[0]
            fresh[name] = str(v) if v else None
        if fresh.get("meta"):
            fresh["meta_days_behind"] = (today - date.fromisoformat(fresh["meta"])).days
        out["freshness"] = fresh
        # 6. Calendar and margins
        out["calendar"] = dict(con.execute("SELECT status, count(*) FROM sales_calendar GROUP BY 1").fetchall())
        out["margin_mode"] = con.execute("SELECT any_value(margin_mode) FROM orders_enriched").fetchone()[0]
        out["promo_split"] = con.execute("""SELECT is_promo_day, count(*) AS n_days, round(sum(spend)) AS spend,
                                                   round(sum(purchase_value) / nullif(sum(spend), 0), 2) AS roas
                                            FROM meta_daily_insights WHERE level='account' GROUP BY 1""").df().astype(str).to_dict("records")
        return out
    finally:
        con.close()


def report_md(brand: str, run: dict) -> str:
    c = run["checks"]
    L = [f"# Sync report: {brand}", "", f"Run {run['finished']}. Mode: {run['mode']}.", ""]
    L.append("## What came in")
    for k in ("meta", "store", "costs", "calendar"):
        L.append(f"- **{k}**: `{json.dumps(run['fetch'].get(k), default=str)[:400]}`")
    L.append(f"- **warehouse**: {sum(run['loaded'].values()):,} new or changed rows loaded "
             f"({', '.join(f'{t} {n:,}' for t, n in sorted(run['loaded'].items())) or 'nothing new'})")
    L += ["", "## Checks"]
    mu = c.get("meta_days_add_up", {})
    if mu:
        L.append(f"- Meta: campaigns add up to the account on {mu['days'] - mu['days_off_by_more_than_0_5pct']} of {mu['days']} days "
                 f"(total gap {mu['gap_pct']}%)." + (f" {mu['explained']} short day(s) are explained: still short after a "
                                                     "re-fetch, so the spend sits in a deleted campaign the connector cannot list."
                                                     if mu.get("explained") else ""))
    mf = c.get("meta_file_vs_warehouse")
    if mf:
        L.append(f"- Meta file vs warehouse spend: {mf['file']:,.2f} vs {mf['warehouse']:,.2f}.")
    L.append(f"- Duplicate rows: {'none' if not c['duplicate_rows'] else c['duplicate_rows']}.")
    r = c.get("revenue")
    if r:
        L.append(f"- Revenue in the warehouse vs your report ({r['truth']}): {r['warehouse_vs_report_pct']}% apart.")
        L.append(f"- Report totals: sales {r['report_total']:,}, refunds {r['refunds_total']:,}, net revenue {r['net_revenue_total']:,} "
                 f"(basis: {r['basis']}).")
        L.append(f"- Order lines vs that report: {r['months_within_1pct']} of {r['months_compared']} full months within 1%; "
                 f"{r['orders_lines']:,} orders vs {r['orders_report']:,}. Latest month {r['partial_month']['month']} is partial "
                 f"({r['partial_month']['gap_pct']}% apart, the two files were pulled on different days).")
    f = c.get("freshness", {})
    L.append(f"- Fresh to: Meta {f.get('meta')} ({f.get('meta_days_behind', '?')} day(s) behind), orders {f.get('orders')}, "
             f"store report {f.get('store_report')}.")
    L.append(f"- Margin tier: {c.get('margin_mode')}. Calendar: {c.get('calendar')}.")
    L += ["", "## Waiting on the owner"] + [f"- {w}" for w in run["waiting_on_owner"]]
    return "\n".join(L) + "\n"


def waiting(root: Path, conn: dict, c: dict) -> list[str]:
    w = []
    if c.get("calendar", {}).get("draft"):
        w.append(f"{c['calendar']['draft']} sales calendar rows are drafts: confirm, fix or reject them (inputs/sales_calendar.csv).")
    if not conn["store"].get("revenue_basis"):
        w.append("Say what your revenue report counts: before or after GST, returns and cancellations (connections.yaml store.revenue_basis).")
    r = c.get("revenue")
    if r and r["months_compared"] and r["months_within_1pct"] < r["months_compared"]:
        w.append(f"Order lines and your revenue report disagree in {r['months_compared'] - r['months_within_1pct']} full month(s): "
                 "check which orders one has and the other does not.")
    if c.get("margin_mode") != "POAS_EXACT":
        w.append("Share product costs by SKU (sku, unit_cogs, valid_from) to move from estimated to exact profit.")
    if conn["meta"]["route"] == "mcp":
        retry = len(meta_mcp._sync_state(root / "meta").get("ad_daily_retry") or {})
        if not (root / "meta" / "insights_ad_daily.csv").exists():
            w.append("Ad-level days are not loaded yet: run the ad batches in outputs/sync/meta_mcp_plan.json (small calls, checked ad by ad).")
        elif retry:
            w.append(f"{retry} ad(s) came back short from the connector and are queued to fetch one at a time in the next plan.")
    if (c.get("freshness") or {}).get("meta_days_behind", 0) > 2:
        w.append("Meta data is more than 2 days old: run the connector plan in outputs/sync/meta_mcp_plan.json.")
    return w


def sync(brand_root: Path, plan_only: bool = False, no_fetch: bool = False, full: bool = False, today: date | None = None,
         only: list[str] | None = None) -> dict:
    from core.connect.dlt_sources import load
    from core.memory.models import build
    root = Path(brand_root).resolve()
    today = today or date.today()
    conn = connections.load(root)
    if plan_only:
        return _plan_only(root, conn, today)
    run: dict = {"brand": root.name, "started": datetime.now().isoformat(timespec="seconds"),
                 "mode": "reload only" if no_fetch else ("full reload" if full else "incremental"), "fetch": {}}
    if not no_fetch:
        run["fetch"]["meta"] = fetch_meta(root, conn, today)
        run["fetch"]["store"] = fetch_store(root, conn)
        run["fetch"]["costs"] = fetch_costs(root, conn)
        if (root / "warehouse.duckdb").exists():
            run["fetch"]["calendar"] = calendar_draft.write(root)
    run["loaded"] = load(root, only=only, full=full)
    run["built"] = build(root)
    if not no_fetch and "calendar" in run["fetch"]:  # the draft reads the warehouse, so load the newest draft too
        run["loaded"] |= {f"calendar:{k}": v for k, v in load(root, only=["calendar"]).items()}
        run["built"] = build(root)
    run["checks"] = checks(root, conn, today)
    run["waiting_on_owner"] = waiting(root, conn, run["checks"])
    run["finished"] = datetime.now().isoformat(timespec="seconds")
    out = root / "outputs" / "sync"
    out.mkdir(parents=True, exist_ok=True)
    (out / "last_sync.json").write_text(json.dumps(run, indent=2, default=str), encoding="utf-8")
    (out / "sync_report.md").write_text(report_md(root.name, run), encoding="utf-8")
    with open(out / "sync_log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"finished": run["finished"], "mode": run["mode"], "loaded": sum(run["loaded"].values()),
                            "checks_ok": not run["checks"]["duplicate_rows"]}) + "\n")
    return run


def _plan_only(root: Path, conn: dict, today: date) -> dict:
    acct = conn["meta"].get("account_id")
    if not acct:
        raise SystemExit("set meta.account_id in connections.yaml first")
    plan = meta_mcp.plan(root, acct, today=today)
    (root / "outputs" / "sync").mkdir(parents=True, exist_ok=True)
    p = root / "outputs" / "sync" / "meta_mcp_plan.json"
    p.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    return {"file": str(p), "items": [{"item": i["item"], "window": i["window"], "why": i["why"]} for i in plan["items"]]}


def cmd_sync(a) -> int:
    from core.pack.agency import Agency, BrandWallError
    try:
        scope = Agency().scope(a.brand)
    except BrandWallError as e:
        print("refused:", e)
        return 1
    res = sync(scope.root, plan_only=a.plan, no_fetch=a.no_fetch, full=a.full)
    if a.plan:
        print(json.dumps(res, indent=2))
        return 0
    print((scope.root / "outputs" / "sync" / "sync_report.md").read_text(encoding="utf-8"))
    return 1 if res["checks"]["duplicate_rows"] else 0
