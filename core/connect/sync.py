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


def metered(name: str, root: Path, fn, *a, **k):
    """One fetch step through the meter (core/trace.py): its time, ok or error. The fetch's own result and exceptions
    pass through unchanged."""
    from core import trace  # noqa: PLC0415
    with trace.meter("tool", name, root=root, standalone_kind="sync_fetch") as m:
        r = fn(*a, **k)
        err = None
        if isinstance(r, dict):
            err = r.get("error") or next((v.get("error") for v in r.values() if isinstance(v, dict) and v.get("error")), None)
            m.set(result={k2: (v if isinstance(v, (str, int, float, bool)) or v is None else type(v).__name__)
                          for k2, v in list(r.items())[:10]})
        m.set(ok=not err, error=str(err)[:300] if err else None)
        return r


def guarded(name: str, root: Path, fn, *a, **k):
    """A fetch step that never stops the sync. One source failing (a connector reply the parser cannot read, a sheet
    that will not open) used to skip the warehouse load, so the files on disk ran ahead of the warehouse and the
    Founder screen (files) and Overview (warehouse) showed different numbers. Now the error is kept in the run and
    the load still runs."""
    try:
        return metered(name, root, fn, *a, **k)
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {str(e)[:200]}", "step_failed": True}

# ------------------------------------------------------------------ fetch


def fetch_meta(root: Path, conn: dict, today: date) -> dict:
    out: dict = {"route": conn["meta"]["route"]}
    if conn["meta"]["route"] == "mcp":
        out["ingested"] = meta_mcp.ingest(root)
        from core.connect import meta_monthly  # noqa: PLC0415
        out["monthly_from_daily"] = meta_monthly.rollup(root / "meta")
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
            if conn["store"].get("metabase"):
                from core.connect import metabase
                return {"route": route, "metabase": metered("Metabase daily pull", root, metabase.fetch, root, conn, date.today())}
            from core.connect import shopify_mcp  # noqa: PLC0415
            ok_mcp, dom = shopify_mcp.can_pull(root, conn)
            if ok_mcp:
                return {"route": "shopify_mcp", "shopify_mcp": metered("Shopify MCP pull", root, shopify_mcp.pull, root, dom)}
            return {"route": route, "skipped": "no export in inputs/drop/ (or no store_mapping.yaml)"}
        from core.connect import store_map
        res = {"route": route, **store_map.run(root)}
        if conn["store"].get("metabase"):  # daily numbers after the last export, from the store's Metabase
            from core.connect import metabase
            res["metabase"] = metered("Metabase daily pull", root, metabase.fetch, root, conn, date.today())
        return res
    if route == "metabase":   # the store's own Metabase: daily totals (and SKU lines where its cards have them)
        if not conn["store"].get("metabase"):
            return {"route": route, "skipped": "no store.metabase block in connections.yaml"}
        from core.connect import metabase
        return {"route": route, "metabase": metered("Metabase daily pull", root, metabase.fetch, root, conn, date.today())}
    from core.connect import store_api
    if route == "custom_api":   # the brand's own orders API: its own site, an ERP or an order hub
        if not (conn["store"].get("custom_api") or {}).get("url"):
            return {"route": route, "skipped": "no store.custom_api.url in connections.yaml"}
        return {"route": route, **store_api.pull_custom(root, conn["store"], keys)}
    if route == "shopify_api":
        if not keys.get("SHOPIFY_ACCESS_TOKEN"):
            return {"route": route, "skipped": "no SHOPIFY_ACCESS_TOKEN in this brand's .env"}
        return {"route": route, **store_api.pull_shopify(root, conn["store"]["domain"], keys["SHOPIFY_ACCESS_TOKEN"])}
    if not (keys.get("WOO_CONSUMER_KEY") and keys.get("WOO_CONSUMER_SECRET")):
        return {"route": route, "skipped": "no WOO_CONSUMER_KEY / WOO_CONSUMER_SECRET in this brand's .env"}
    return {"route": route, **store_api.pull_woocommerce(root, conn["store"]["domain"], keys["WOO_CONSUMER_KEY"],
                                                         keys["WOO_CONSUMER_SECRET"])}


def fetch_shipping(root: Path, conn: dict, today: date) -> dict:
    """Pull shipments when a live shipping aggregator API (e.g. Shiprocket) is configured with credentials in .env."""
    sh = conn.get("shipping") or {}
    if not isinstance(sh, dict) or sh.get("route") != "aggregator" or sh.get("via") != "api_key":
        return {"route": sh.get("route") or "none", "skipped": "no live shipping API configured"}
    prov = str(sh.get("provider") or "").lower()
    keys = connections.env(root)
    if prov == "shiprocket":
        email, pwd = keys.get("SHIPROCKET_EMAIL"), keys.get("SHIPROCKET_PASSWORD")
        if not (email and pwd):
            return {"provider": "shiprocket", "skipped": "no SHIPROCKET_EMAIL / SHIPROCKET_PASSWORD in this brand's .env"}
        from core.connect import shiprocket  # noqa: PLC0415
        return shiprocket.pull(root, email, pwd, today=today)
    return {"provider": prov, "skipped": f"{prov} uses CSV drop or Claude connector sync"}


def fetch_costs(root: Path, conn: dict) -> dict:
    """Costs from the owner's Google Sheet. The sheet may show today's metal-adjusted cost, but the warehouse keeps the
    base cost (costs.columns maps unit_cogs to the base column, costs.valid_from is the date those costs were set), and
    the engine re-costs each order with the metal price of its own week (core/engine/cost_index.py). So a gold move is
    counted once. A private sheet can't be read by URL: the nightly AI run saves it to inputs/cogs_sheet_export.csv."""
    c = conn["costs"]
    if c["route"] != "google_sheet" or not c.get("google_sheet_id"):
        return {"route": "csv"}
    local = root / "inputs" / "cogs_sheet_export.csv"
    src = "local export"
    if local.exists() and (datetime.now().timestamp() - local.stat().st_mtime) < 36 * 3600:
        df = pd.read_csv(local, dtype=str)
    else:
        import httpx
        url = f"https://docs.google.com/spreadsheets/d/{c['google_sheet_id']}/export?format=csv"
        try:
            r = httpx.get(url, follow_redirects=True, timeout=60)
            r.raise_for_status()
            if "text/csv" not in r.headers.get("content-type", ""):
                raise ValueError("the sheet is private (Google returned a sign-in page)")
        except Exception as e:  # noqa: BLE001 - costs stay as they were; the report says why
            return {"route": "google_sheet", "skipped": f"could not read the sheet: {e}. Costs kept from inputs/sku_cogs.csv"}
        from io import StringIO
        df, src = pd.read_csv(StringIO(r.text), dtype=str), "sheet link"
    for std, col in (c.get("columns") or {}).items():
        if col in df.columns:
            df[std] = df[col]
    if c.get("valid_from"):
        df["valid_from"] = str(c["valid_from"])
    missing = {"sku", "unit_cogs", "valid_from"} - set(df.columns)
    if missing:
        return {"route": "google_sheet", "error": f"sheet needs columns sku, unit_cogs, valid_from (missing {sorted(missing)})"}
    gold = gold_check(root, df)
    df = df[pd.to_numeric(df.unit_cogs, errors="coerce").notna() & df.sku.fillna("").ne("")]
    keep = [x for x in ("sku", "product_title", "product_group", "product_type", "unit_cogs", "valid_from") if x in df.columns]
    out = {"route": "google_sheet", "from": src, **merge_rows(root / "inputs" / "sku_cogs.csv", df[keep], ["sku", "valid_from"])}
    if gold:
        out["gold_check"] = gold
    return out


def gold_check(root: Path, sheet: pd.DataFrame, tolerance_pct: float = 3.0) -> dict | None:
    """Cross-check the metal rate the owner's sheet used today against the agent's own daily price.
    Both should move together; a gap means the sheet's live price failed, an owner override is stale, or the agent's
    price feed is off. Written to the sync report and shown as waiting-on-owner when it is out of tolerance."""
    if "rate_today" not in sheet.columns or "index" not in sheet.columns:
        return None
    w = root / "inputs" / "cost_index_weekly.csv"
    if not w.exists():
        return None
    series = pd.read_csv(w, parse_dates=["week"]).set_index("week").sort_index()
    out = {}
    for idx in sorted(set(sheet["index"].dropna()) & set(series.columns)):
        rows = sheet[sheet["index"] == idx]
        rate = pd.to_numeric(rows["rate_today"], errors="coerce").dropna()
        source = str(rows["rate_source"].dropna().iloc[0]) if "rate_source" in rows and rows["rate_source"].notna().any() else ""
        agent = float(series[idx].dropna().iloc[-1])
        sheet_rate = float(rate.median()) if len(rate) else None
        gap = None if sheet_rate is None else round(100 * (sheet_rate / agent - 1), 2)
        out[idx] = {"sheet_rate": sheet_rate, "sheet_source": source or ("none" if sheet_rate is None else "?"),
                    "agent_rate": round(agent, 2), "agent_day": f"{series[idx].dropna().index[-1]:%Y-%m-%d}", "gap_pct": gap,
                    "ok": gap is not None and abs(gap) <= tolerance_pct and source != "none"}
    return out or None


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
    for k in ("meta", "store", "costs", "calendar") + (("ad_channels",) if "ad_channels" in run["fetch"] else ()):
        L.append(f"- **{k}**: `{json.dumps(run['fetch'].get(k), default=str)[:400]}`")
    if run.get("creative_library"):
        cl = run["creative_library"]
        L.append(f"- **creative library**: {cl.get('status', 'error')}: " + (f"{cl.get('ads_selected')} ads over the floor, "
                 f"{100 * (cl.get('selected_spend_share') or 0):.0f}% of ad spend" if cl.get("status") == "OK" else str(cl.get("reason") or cl.get("error"))[:200]))
    L.append(f"- **warehouse**: {sum(run['loaded'].values()):,} new or changed rows loaded "
             f"({', '.join(f'{t} {n:,}' for t, n in sorted(run['loaded'].items())) or 'nothing new'})")
    L += ["", "## Checks"]
    for idx, g in (c.get("gold_check") or {}).items():
        sheet = "no live price" if g["sheet_rate"] is None else f"{g['sheet_rate']:,.0f} ({g['sheet_source']})"
        verdict = "agree" if g["ok"] else (f"{g['gap_pct']:+.1f}% apart, check" if g["gap_pct"] is not None else "not checked")
        L.append(f"- COGS sheet {idx}: sheet {sheet}, market {g['agent_rate']:,.0f} on {g['agent_day']}: {verdict}.")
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


def step_errors(run: dict) -> list[str]:
    """A line for each fetch step that raised (guarded() caught it): the rest of the data still loaded."""
    return [f"The {k} step failed ({v['error'][:160]}); everything else still loaded. The next sync tries it again."
            for k, v in (run.get("fetch") or {}).items()
            if isinstance(v, dict) and v.get("step_failed")]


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
    for idx, g in ((c.get("gold_check") or {}).items()):
        if not g.get("ok"):
            why = ("the sheet has no live price today (Google Finance gave none), so its unit_cogs use the 25 Nov rate; the "
                   "agent costs orders with its own daily price" if g.get("sheet_rate") is None or g.get("sheet_source") == "none"
                   else f"the sheet uses {g['sheet_rate']:,.0f} ({g['sheet_source']}) but the market price was {g['agent_rate']:,.0f} "
                        f"on {g['agent_day']} ({g['gap_pct']:+.1f}%): update or clear your own rate in the sheet")
            w.append(f"COGS sheet {idx}: {why}.")
    if (c.get("freshness") or {}).get("meta_days_behind", 0) > 2:
        w.append("Meta data is more than 2 days old: run the connector plan in outputs/sync/meta_mcp_plan.json.")
    return w


def sync(brand_root: Path, plan_only: bool = False, no_fetch: bool = False, full: bool = False, today: date | None = None,
         only: list[str] | None = None) -> dict:
    """The sync (see _sync). Its fetch steps are metered onto the running trace (the daily run's); a sync started on its
    own (the console's Refresh data, the CLI) gets one trace of its own, kind "sync"."""
    from core import trace  # noqa: PLC0415
    if plan_only or no_fetch or trace.current().active:
        return _sync(brand_root, plan_only, no_fetch, full, today, only)
    with trace.run(brand_root, "sync", {"full": full, "only": only}) as t:
        r = _sync(brand_root, plan_only, no_fetch, full, today, only)
        try:
            t.outcome("done", f"{sum((r.get('loaded') or {}).values())} rows loaded")
        except Exception:  # noqa: BLE001
            pass
        return r


def _sync(brand_root: Path, plan_only: bool = False, no_fetch: bool = False, full: bool = False, today: date | None = None,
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
        run["fetch"]["meta"] = guarded("Meta pull", root, fetch_meta, root, conn, today)
        run["fetch"]["store"] = guarded("store export", root, fetch_store, root, conn)
        from core.engine.cost_index import update_daily  # yesterday's orders at yesterday's gold / silver price
        run["fetch"]["metal_prices"] = guarded("cost index (daily metal price)", root, update_daily, root)
        run["fetch"]["costs"] = guarded("Sheets export read (COGS)", root, fetch_costs, root, conn)
        if isinstance(conn.get("shipping"), dict) and conn["shipping"].get("route") == "aggregator" and conn["shipping"].get("via") == "api_key":
            try:
                run["fetch"]["shipping"] = metered("shipping pull", root, fetch_shipping, root, conn, today)
            except Exception as e:  # noqa: BLE001  (never stops the sync)
                run["fetch"]["shipping"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        try:   # stock from a shared file or the store, product-page checks, and the catalogue auto mode when it is on
            from core.engine import catalog_stock
            run["fetch"]["catalog_stock"] = metered("catalogue stock check", root, catalog_stock.nightly, root)
        except Exception as e:  # noqa: BLE001  (never stops the sync)
            run["fetch"]["catalog_stock"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        from core.connect import ad_channels  # other ad channels' spend (Google Ads, the channel CSV); nothing when unset
        if conn.get("ad_channels") or (root / ad_channels.CSV_FILE).exists():
            run["fetch"]["ad_channels"] = guarded("other ad channels' spend", root, ad_channels.fetch, root, conn, today)
        if (root / "warehouse.duckdb").exists():
            run["fetch"]["calendar"] = guarded("sales calendar draft", root, calendar_draft.write, root)
    try:   # the creative library (ad lifetime, manifest, copy) from the Meta files and media on disk; local files only,
        # before the warehouse load because the derived creative tables read its manifest
        from core.connect import creative_library
        run["creative_library"] = metered("creative library build", root, creative_library.build, root)
    except Exception as e:  # noqa: BLE001  (never stops the sync)
        run["creative_library"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    run["loaded"] = load(root, only=only, full=full)
    run["built"] = build(root)
    if not no_fetch and "calendar" in run["fetch"]:  # the draft reads the warehouse, so load the newest draft too
        run["loaded"] |= {f"calendar:{k}": v for k, v in load(root, only=["calendar"]).items()}
        run["built"] = build(root)
    run["checks"] = checks(root, conn, today)
    if (run["fetch"].get("costs") or {}).get("gold_check"):  # sheet gold rate vs the agent's own daily price
        run["checks"]["gold_check"] = run["fetch"]["costs"]["gold_check"]
    try:   # the account history report, built once when the brand's Meta history first lands (local data only)
        from core.engine import account_history
        if account_history.needs_first_build(root):
            run["account_history"] = metered("account history report", root, account_history.build_on_sync, root)
    except Exception as e:  # noqa: BLE001  (never stops the sync)
        run["account_history"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    run["waiting_on_owner"] = waiting(root, conn, run["checks"]) + step_errors(run)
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
