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
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from core.connect import calendar_draft, connections, meta_mcp
from core.connect.landing import merge_rows, read
from core.memory.warehouse import open_db


def metered(name: str, root: Path, fn, *a, **k):
    """One fetch step through the meter (core/trace.py): its time, ok or error. The fetch's own result and exceptions
    pass through unchanged."""
    from core import trace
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
    except Exception as e:
        return {"error": f"{type(e).__name__}: {str(e)[:200]}", "step_failed": True}

# ------------------------------------------------------------------ fetch


def fetch_meta(root: Path, conn: dict, today: date) -> dict:
    out: dict = {"route": conn["meta"]["route"]}
    if conn["meta"]["route"] != "mcp":
        out["pulled"] = fetch_meta_api(root, conn, today)
    out["ingested"] = meta_mcp.ingest(root, today=today)
    from core.connect import meta_monthly
    out["monthly_from_daily"] = meta_monthly.rollup(root / "meta")
    acct = conn["meta"].get("account_id")
    if acct:
        plan = meta_mcp.plan(root, acct, today=today)
        (root / "outputs" / "sync").mkdir(parents=True, exist_ok=True)
        (root / "outputs" / "sync" / "meta_mcp_plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
        out["next_plan"] = [{"item": i["item"], "window": i["window"]} for i in plan["items"]]
    return out


MEDIA_HOPS = 3     # creatives, then their images and videos, then anything those make known


def fetch_meta_api(root: Path, conn: dict, today: date, plan: dict | None = None, *, transport=None) -> dict:
    """The token route: every call of the plan (the same plan the connector route hands to Claude, month backfills
    included) answered from the Graph API with the read-only token, saved to meta/incoming/ exactly as the connector
    route saves it, then the creative and media hops. meta_mcp.ingest folds it in (fetch_meta). No AI model runs."""
    from core.connect import meta_api_runner
    token = meta_api_runner.token(root)
    acct = str(conn["meta"].get("account_id") or "")
    if not token:
        return {"skipped": "no META_ACCESS_TOKEN in this brand's .env"}
    if not acct:
        return {"skipped": "no Meta ad account id in connections.yaml"}
    run = meta_api_runner.GraphRunner(token, acct, transport=transport)
    plan = plan or meta_mcp.plan(root, acct, today=today)
    stats: dict = {"calls": 0, "saved": 0, "errors": [], "graph_calls": 0}

    def go(items: list[dict]) -> dict:
        r = run.run_pull(items, cwd=root)
        stats["calls"] += len(items)
        stats["graph_calls"] = run.client.calls
        if r.get("error"):
            stats["errors"].append(r["error"])
        for x in r.get("results") or []:
            it = items[x["index"]]
            f = root / "meta" / "incoming" / f"{it['item']}_p{it.get('part') or 1}.json"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"plan_item": it["item"], "input": it["args"], "result_raw": x["text"]}, ensure_ascii=False),
                         encoding="utf-8")
            stats["saved"] += 1
        return r

    r = go(plan["items"])
    if (r.get("error") or "").startswith("token"):
        return {**stats, "error": r["error"]}
    for _ in range(MEDIA_HOPS):
        items = meta_mcp.media_plan(root, acct, today=today).get("items") or []
        if not items:
            break
        if not go(items).get("results"):
            break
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
            from core.connect import shopify_mcp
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
        from core.connect import shiprocket
        return shiprocket.pull(root, email, pwd, today=today)
    return {"provider": prov, "skipped": f"{prov} uses CSV drop or Claude connector sync"}


def fetch_costs(root: Path, conn: dict, skip_if_sig: str | None = None) -> dict:
    """Costs from the owner's Google Sheet. The sheet may show today's metal-adjusted cost, but the warehouse keeps the
    base cost (costs.columns maps unit_cogs to the base column, costs.valid_from is the date those costs were set), and
    the engine re-costs each order with the metal price of its own week (core/engine/cost_index.py). So a gold move is
    counted once. A private sheet can't be read by URL: the nightly AI run saves it to inputs/cogs_sheet_export.csv.
    The result carries `sig` (the export's time and size, or the sheet text's hash); when it equals `skip_if_sig` the
    sheet has not changed since the last read and nothing is merged ({"skipped": "unchanged"})."""
    c = conn["costs"]
    if c["route"] != "google_sheet" or not c.get("google_sheet_id"):
        return {"route": "csv"}
    local = root / "inputs" / "cogs_sheet_export.csv"
    src = "local export"
    if local.exists() and (datetime.now().timestamp() - local.stat().st_mtime) < 36 * 3600:
        st_ = local.stat()
        sig = f"file:{st_.st_mtime_ns}:{st_.st_size}"
        if skip_if_sig and sig == skip_if_sig:
            return {"route": "google_sheet", "from": src, "skipped": "unchanged", "sig": sig}
        df = pd.read_csv(local, dtype=str)
    else:
        import httpx
        url = f"https://docs.google.com/spreadsheets/d/{c['google_sheet_id']}/export?format=csv"
        try:
            r = httpx.get(url, follow_redirects=True, timeout=60)
            r.raise_for_status()
            if "text/csv" not in r.headers.get("content-type", ""):
                raise ValueError("the sheet is private (Google returned a sign-in page)")
        except Exception as e:
            return {"route": "google_sheet", "skipped": f"could not read the sheet: {e}. Costs kept from inputs/sku_cogs.csv"}
        import hashlib
        from io import StringIO
        sig = "sheet:" + hashlib.sha256(r.text.encode("utf-8")).hexdigest()[:24]
        if skip_if_sig and sig == skip_if_sig:
            return {"route": "google_sheet", "from": "sheet link", "skipped": "unchanged", "sig": sig}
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
    out = {"route": "google_sheet", "from": src, "sig": sig,
           **merge_rows(root / "inputs" / "sku_cogs.csv", df[keep], ["sku", "valid_from"])}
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
    con = open_db(str(root / "warehouse.duckdb"), read_only=True)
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
         only: list[str] | None = None, store_done: dict | None = None) -> dict:
    """The sync (see _sync). Its fetch steps are metered onto the running trace (the daily run's); a sync started on its
    own (the console's Refresh data, the CLI) gets one trace of its own, kind "sync"."""
    from core import trace
    if plan_only or no_fetch or trace.current().active:
        return _sync(brand_root, plan_only, no_fetch, full, today, only, store_done)
    with trace.run(brand_root, "sync", {"full": full, "only": only}) as t:
        r = _sync(brand_root, plan_only, no_fetch, full, today, only, store_done)
        try:
            t.outcome("done", f"{sum((r.get('loaded') or {}).values())} rows loaded")
        except Exception:
            pass
        return r


def _sync(brand_root: Path, plan_only: bool = False, no_fetch: bool = False, full: bool = False, today: date | None = None,
          only: list[str] | None = None, store_done: dict | None = None) -> dict:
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
        # the hands-free nightly pulls the store's short window itself (fetch_store_window) and passes the result
        run["fetch"]["store"] = store_done if store_done is not None else guarded("store export", root, fetch_store, root, conn)
        from core.engine.cost_index import update_daily  # yesterday's orders at yesterday's gold / silver price
        run["fetch"]["metal_prices"] = guarded("cost index (daily metal price)", root, update_daily, root)
        run["fetch"]["costs"] = guarded("Sheets export read (COGS)", root, fetch_costs, root, conn)
        if isinstance(conn.get("shipping"), dict) and conn["shipping"].get("route") == "aggregator" and conn["shipping"].get("via") == "api_key":
            try:
                run["fetch"]["shipping"] = metered("shipping pull", root, fetch_shipping, root, conn, today)
            except Exception as e:
                run["fetch"]["shipping"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        try:   # stock from a shared file or the store, product-page checks, and the catalogue auto mode when it is on
            from core.engine import catalog_stock
            run["fetch"]["catalog_stock"] = metered("catalogue stock check", root, catalog_stock.nightly, root)
        except Exception as e:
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
    except Exception as e:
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
    except Exception as e:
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


# ------------------------------------------------------------------ the short window: a few days in, in place

def _ist_midnight_utc(d: date) -> str:
    """00:00 of day d in India (the brands' clock) as a UTC time Shopify's search takes."""
    from datetime import timezone
    ist = timezone(timedelta(hours=5, minutes=30))
    return datetime(d.year, d.month, d.day, tzinfo=ist).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_store_window(root: Path, conn: dict, since: date, today: date, *, allow_mcp: bool = True,
                       metabase_since: date | None = None) -> dict:
    """The store's orders for [since, today] only, whichever source the brand uses. Whole days before today land in
    the store files as always; today's totals so far come back for the warehouse's live_today table and never land as
    a day. Returns {"today": {revenue, orders, source} | None, "note": str | None, "landed": bool, ...}."""
    root = Path(root)
    st = conn.get("store") or {}
    route = st.get("route", "csv_drop")
    keys = connections.env(root)
    out: dict = {"route": route, "today": None, "note": None, "landed": False}
    try:
        from core.connect import store_api
        if route in ("shopify_api", "woocommerce_api", "custom_api"):
            # these pull only what changed since their last pull already; then today's totals
            if route == "shopify_api" and keys.get("SHOPIFY_ACCESS_TOKEN") and st.get("domain"):
                out["pull"] = store_api.pull_shopify(root, st["domain"], keys["SHOPIFY_ACCESS_TOKEN"])
            elif route == "woocommerce_api" and keys.get("WOO_CONSUMER_KEY") and keys.get("WOO_CONSUMER_SECRET"):
                out["pull"] = store_api.pull_woocommerce(root, st["domain"], keys["WOO_CONSUMER_KEY"], keys["WOO_CONSUMER_SECRET"])
            elif route == "custom_api" and (st.get("custom_api") or {}).get("url"):
                out["pull"] = store_api.pull_custom(root, st, keys)
            out["landed"] = bool(out.get("pull"))
            out["today"] = store_api.today_totals(root, conn, today)
            return out
        if st.get("metabase"):
            from core.connect import metabase
            lo = min(since, metabase_since or since)
            try:
                payload = metabase.pull(st["metabase"], keys, lo, today, root=root, skip_sku_for_day=today)
            except PermissionError:
                out["note"] = "This store's orders load overnight."
                return out
            t = today.isoformat()
            rows = [r for r in payload.get("daily") or [] if str(r[0])[:10] == t]
            if rows:
                out["today"] = {"revenue": round(sum(float(r[1] or 0) for r in rows), 2),
                                "orders": int(sum(float(r[2] or 0) for r in rows)), "source": "Metabase"}
            whole = {**payload, "daily": [r for r in payload.get("daily") or [] if str(r[0])[:10] < t],
                     "sku_lines": [r for r in payload.get("sku_lines") or [] if str(r[0])[:10] < t]}
            if whole["daily"]:
                out["metabase"] = metabase.land(root, whole)
                out["landed"] = True
            out["days"] = [str(lo), t]
            return out
        from core.connect import shopify_mcp
        ok_mcp, dom = shopify_mcp.can_pull(root, conn)
        if ok_mcp and allow_mcp:
            r = shopify_mcp.pull(root, dom, today=today, since=_ist_midnight_utc(since))
            out["shopify_mcp"] = {k: r.get(k) for k in ("ok", "fetched", "added", "updated", "total_orders", "seconds",
                                                        "cost_usd", "error")}
            if r.get("ok"):
                out["today"], out["landed"] = r.get("today"), bool(r.get("landed_whole", True))
            else:
                out["note"] = f"Shopify not read: {str(r.get('error') or '')[:160]}"
            return out
        out["note"] = "This store's orders load overnight."
        return out
    except Exception as e:
        out["note"] = f"Store not read: {type(e).__name__}: {str(e)[:160]}"
        out["error"] = out["note"]
        return out


WINDOW_OK_OTHER = {"structure", "creatives", "media_images", "media_videos", "live_status"}
STRUCTURE_FILES = ("campaigns.csv", "adsets.csv", "ads.csv", "creatives.csv")


def _pipeline(root: Path):
    import dlt
    db = root / "warehouse.duckdb"
    return dlt.pipeline(pipeline_name="aib_" + root.name.replace("-", "_"), pipelines_dir=str(root / ".dlt"),
                        destination=dlt.destinations.duckdb(str(db)), dataset_name="raw")


def _fast_upsert_raw_window(
    db: Path, table: str, prepared: pd.DataFrame | None, date_col: str, lo: str, hi: str
) -> int | None:
    """Sub-second direct DuckDB windowed upsert into raw."<table>" for [lo, hi] when the table already exists
    with matching schema. Returns upserted row count, or None to fall back to dlt (new table or new columns)."""
    if not db.exists():
        return None
    con = open_db(str(db))
    try:
        cols_info = con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema='raw' AND table_name=? ORDER BY ordinal_position",
            [table],
        ).fetchall()
        if not cols_info:
            return None
        existing_cols = [r[0] for r in cols_info]
        existing_set = set(existing_cols)
        if date_col not in existing_set or "_row_key" not in existing_set:
            return None
        if prepared is not None and not prepared.empty:
            if not set(prepared.columns).issubset(existing_set):
                return None
        con.execute("BEGIN")
        try:
            con.execute(
                f'DELETE FROM raw."{table}" WHERE TRY_CAST("{date_col}" AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)',
                [lo, hi],
            )
            n = 0
            if prepared is not None and not prepared.empty:
                ins = prepared.replace({"": None}).copy()
                # Remove any rows matching the incoming _row_key even if their date shifted across the window boundary
                keys = [str(k) for k in ins["_row_key"].dropna().tolist()]
                if keys:
                    con.register("_win_keys", pd.DataFrame({"k": keys}))
                    try:
                        con.execute(f'DELETE FROM raw."{table}" WHERE _row_key IN (SELECT k FROM _win_keys)')
                    finally:
                        con.unregister("_win_keys")
                load_id = f"win_{int(datetime.now().timestamp())}"
                for col in existing_cols:
                    if col not in ins.columns:
                        if col == "_dlt_load_id":
                            ins[col] = load_id
                        elif col == "_dlt_id":
                            ins[col] = [f"{load_id}_{i}" for i in range(len(ins))]
                        else:
                            ins[col] = None
                ins = ins[existing_cols]
                col_list = ", ".join(f'"{c}"' for c in existing_cols)
                con.register("_win_rows", ins)
                try:
                    con.execute(f'INSERT INTO raw."{table}" ({col_list}) SELECT {col_list} FROM _win_rows')
                finally:
                    con.unregister("_win_rows")
                n = len(ins)
            con.execute("COMMIT")
            return n
        except Exception:
            con.execute("ROLLBACK")
            return None
    finally:
        con.close()


def load_store_window(root: Path, lo: str, hi: str) -> dict:
    """Fast windowed upsert of store_order_lines and store_daily_report for [lo, hi] directly into DuckDB.
    Falls back to dlt load(root, only=['store']) only when tables don't exist yet or schema changed."""
    from core.connect import dlt_sources as D
    root = Path(root).resolve()
    db = root / "warehouse.duckdb"
    inp = root / "inputs"
    fast_counts: dict[str, int] = {}
    need_full = False
    for fname, date_col in (("order_lines.csv", "order_ts"), ("store_daily.csv", "date")):
        p = inp / fname
        if not p.exists():
            continue
        table, key = D.STORE_FILES[fname]
        df = read(p)
        if df is None or df.empty:
            continue
        if date_col not in df.columns:
            need_full = True
            break
        part = df[(df[date_col].astype(str).str[:10] >= lo) & (df[date_col].astype(str).str[:10] <= hi)]
        prepared = D.prepare(part, key) if len(part) else None
        n = _fast_upsert_raw_window(db, table, prepared, date_col, lo, hi)
        if n is None:
            need_full = True
            break
        fast_counts[table] = n
    if need_full:
        return D.load(root, only=["store"])
    return fast_counts


def load_window(root: Path, touched: dict, structure: bool = False) -> dict:
    """Load only the rows a hands-free pull changed into raw.*, instead of re-reading every landing file.

    Uses direct DuckDB windowed upserts for existing daily Meta tables (sub-second) and falls back to dlt only for
    new tables, new columns, whole-file updates, or structure files."""
    import dlt
    from core.connect import dlt_sources as D
    root = Path(root).resolve()
    db = root / "warehouse.duckdb"
    meta = root / "meta"
    other = set(touched.get("_other") or [])
    if other - WINDOW_OK_OTHER:
        return {"full_meta": D.load(root, only=["meta"])}
    windows, cleanup, resources = {}, [], []
    fast_counts: dict[str, int] = {}
    for f, win in touched.items():
        if f == "_other":
            continue
        p = meta / f
        if not p.exists():
            continue
        table, key = D.META_FILES.get(f) or ("meta_" + p.stem.removeprefix("insights_"), None)
        if key is None:
            key = D.breakdown_key(list(pd.read_csv(p, nrows=0).columns))
        if win is None or "date_start" not in key:
            r = D.file_resource(p, table, key, db)
            if r is not None:
                resources.append(r)
            continue
        df = read(p)
        if df is None or df.empty:
            continue
        lo, hi = win
        part = df[(df.date_start.astype(str).str[:10] >= lo) & (df.date_start.astype(str).str[:10] <= hi)]
        prepared = D.prepare(part, key) if len(part) else None
        fast_n = _fast_upsert_raw_window(db, table, prepared, "date_start", lo, hi)
        if fast_n is not None:
            fast_counts[table] = fast_n
            windows[table] = fast_n
            continue
        hints = {c: {"data_type": "text"} for c in [*df.columns, "_row_key", "_row_hash"]}
        seen = D._existing_hashes(db, table)
        if prepared is not None:
            changed = prepared[[seen.get(k) != h for k, h in zip(prepared["_row_key"], prepared["_row_hash"])]]
            if len(changed):
                recs = changed.replace({"": None}).to_dict("records")
                resources.append(dlt.resource(recs, name=table, primary_key="_row_key", write_disposition="merge", columns=hints))
            windows[table] = len(changed)
        cleanup.append((table, lo, hi, set(prepared["_row_key"]) if prepared is not None else set()))
    if structure:
        for f in STRUCTURE_FILES:
            p = meta / f
            if p.exists() and f not in touched:
                r = D.file_resource(p, D.META_FILES[f][0], D.META_FILES[f][1], db)
                if r is not None:
                    resources.append(r)
    counts: dict = dict(fast_counts)
    if resources:
        @dlt.source(name="meta")
        def window_source():
            yield from resources
        pipe = _pipeline(root)
        info = pipe.run(window_source())
        info.raise_on_failed_jobs()
        counts |= {t: n for t, n in (pipe.last_trace.last_normalize_info.row_counts or {}).items() if not t.startswith("_dlt")}
    removed = {}
    if cleanup and db.exists():
        con = open_db(str(db))
        try:
            have = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='raw'").fetchall()}
            for table, lo, hi, keep in cleanup:
                if table not in have:
                    continue
                con.register("_keep", pd.DataFrame({"k": sorted(keep) or [""]}))
                n = con.execute(f'''SELECT count(*) FROM raw."{table}" WHERE TRY_CAST(date_start AS DATE) BETWEEN ? AND ?
                                    AND _row_key NOT IN (SELECT k FROM _keep)''', [lo, hi]).fetchone()[0]
                if n:
                    con.execute(f'''DELETE FROM raw."{table}" WHERE TRY_CAST(date_start AS DATE) BETWEEN ? AND ?
                                    AND _row_key NOT IN (SELECT k FROM _keep)''', [lo, hi])
                    removed[table] = int(n)
                con.unregister("_keep")
        finally:
            con.close()
    return {"loaded": counts, "window_rows": windows, "removed": removed}


def fold_window(
    root: Path,
    touched: dict,
    *,
    store_landed: bool = False,
    structure: bool = False,
    store_window: tuple[str, str] | None = None,
) -> dict:
    """Into the warehouse, in place: the changed Meta rows and days, the store files when they changed, then the core
    tables for those days only (core/memory/models.py build_window). Sub-second on yesterday+today deltas."""
    from core.connect.dlt_sources import load
    from core.memory.models import build_window
    root = Path(root).resolve()
    out: dict = {}
    t0 = datetime.now()
    out["meta"] = load_window(root, touched, structure=structure)
    if store_landed:
        if store_window and store_window[0] and store_window[1]:
            out["store"] = load_store_window(root, store_window[0], store_window[1])
        else:
            out["store"] = load(root, only=["store"])
    days = [w for f, w in touched.items() if f != "_other" and isinstance(w, list)]
    lo = min((w[0] for w in days), default=None)
    hi = max((w[1] for w in days), default=None)
    full_meta = "full_meta" in out["meta"]
    orders_lo, orders_hi = store_window if (store_window and not full_meta) else (None, None)
    out["built"] = build_window(
        root, None if full_meta else lo, None if full_meta else hi,
        orders=store_landed, orders_lo=orders_lo, orders_hi=orders_hi,
        structure=structure, activity="activity_log.csv" in touched,
    )
    if full_meta:   # breakdowns or catalogue came in: the whole core build, as the nightly does
        from core.memory.models import build
        out["built"] = build(root)
    out["days"] = [lo, hi]
    out["seconds"] = round((datetime.now() - t0).total_seconds(), 1)
    return out


def _changed(r) -> bool:
    """Did a fetch step land new or changed rows? (merge_rows counts; a step that only says it skipped did not.)"""
    if not isinstance(r, dict) or r.get("skipped") or r.get("error"):
        return False
    n = sum(int(r.get(k) or 0) for k in ("added", "changed", "dropped") if isinstance(r.get(k), (int, float)))
    return n > 0 or not any(k in r for k in ("added", "changed", "dropped"))


def nightly_close(root: Path, touched: dict, *, today: date, store_done: dict | None, structure: bool = False,
                  costs_sig: str | None = None, weekly: bool = False, drop_sig: str | None = None) -> dict:
    """The nightly close without the full rebuild: yesterday's Meta rows (already in meta/ via ingest) and the store's
    short window (store_done) go in with fold_window, and the slow steps run only when their source changed:

      metal prices   one value a day (cost_index.update_daily), always
      COGS sheet     read; merged and reloaded only when the export or the sheet text changed (costs_sig)
      stock          the live stock source, nightly (stock is fast-moving)
      product pages  page checks and the catalogue auto mode: weekly only (weekly=True), or on Resync
      store export   an export dropped in inputs/drop/: mapped only when the folder changed (drop_sig)
      ad channels    other channels' spend, when the brand has any
      calendar       the sales calendar draft and its load
      creatives      the creative library, only when structure or creatives changed

    then the core tables for the changed days only (models.build_window), the checks, last_sync.json. Returns the run
    with `sources` (what was pulled or skipped and why) and `costs_sig` / `drop_sig` for next time. Raises when the
    fold fails, so the caller can fall back to the full build."""
    from core.connect.dlt_sources import load
    from core.memory.models import build_window
    root = Path(root).resolve()
    conn = connections.load(root)
    run: dict = {"brand": root.name, "started": datetime.now().isoformat(timespec="seconds"), "mode": "nightly window",
                 "fetch": {"store": store_done or {}}, "timings": {}}
    T = run["timings"]

    def timed(name, fn, *a, **k):
        t0 = datetime.now()
        try:
            return fn(*a, **k)
        finally:
            T[name] = round((datetime.now() - t0).total_seconds(), 2)

    from core.engine.cost_index import update_daily
    run["fetch"]["metal_prices"] = timed("metal_prices", guarded, "cost index (daily metal price)", root, update_daily, root)
    run["fetch"]["costs"] = timed("costs", guarded, "Sheets export read (COGS)", root, fetch_costs, root, conn, costs_sig)
    costs_changed = _changed(run["fetch"]["costs"]) and (run["fetch"]["costs"] or {}).get("route") == "google_sheet"
    if isinstance(conn.get("shipping"), dict) and conn["shipping"].get("route") == "aggregator" and conn["shipping"].get("via") == "api_key":
        try:
            run["fetch"]["shipping"] = timed("shipping", metered, "shipping pull", root, fetch_shipping, root, conn, today)
        except Exception as e:
            run["fetch"]["shipping"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    try:
        from core.engine import catalog_stock, stock
        if weekly:
            run["fetch"]["catalog_stock"] = timed("stock_pages", metered, "catalogue stock check", root, catalog_stock.nightly, root)
        elif stock.source(root)["route"] in stock.LIVE_ROUTES:
            r = timed("stock", stock.pull, root)
            run["fetch"]["catalog_stock"] = {"stock": {k: r.get(k) for k in ("pulled", "route", "skus")},
                                             "pages": {"skipped": "weekly, or on Resync"}}
        else:
            run["fetch"]["catalog_stock"] = {"skipped": "no live stock source"}
    except Exception as e:
        run["fetch"]["catalog_stock"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    store_landed = bool((store_done or {}).get("landed"))
    drop = root / "inputs" / "drop"
    if (conn.get("store") or {}).get("route") == "csv_drop" and (root / "inputs" / "store_mapping.yaml").exists() \
            and drop.exists() and any(drop.iterdir()):
        sig = "drop:" + str(max(f.stat().st_mtime_ns for f in drop.rglob("*") if f.is_file()))
        if sig != drop_sig:
            from core.connect import store_map
            run["fetch"]["store_export"] = timed("store_export", guarded, "store export", root, store_map.run, root)
            store_landed = True
        else:
            run["fetch"]["store_export"] = {"skipped": "unchanged"}
        run["drop_sig"] = sig
    channels = False
    from core.connect import ad_channels
    if conn.get("ad_channels") or (root / ad_channels.CSV_FILE).exists():
        run["fetch"]["ad_channels"] = timed("ad_channels", guarded, "other ad channels' spend", root, ad_channels.fetch, root, conn, today)
        channels = True
    calendar = False
    if (root / "warehouse.duckdb").exists():
        run["fetch"]["calendar"] = timed("calendar", guarded, "sales calendar draft", root, calendar_draft.write, root)
        calendar = True
    if structure:
        try:
            from core.connect import creative_library
            run["creative_library"] = timed("creative_library", metered, "creative library build", root, creative_library.build, root)
        except Exception as e:
            run["creative_library"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    # into the warehouse: only what changed
    only = (["costs"] if costs_changed else []) + (["calendar"] if calendar else []) + (["store"] if store_landed else [])
    run["loaded"] = timed("load_other", load, root, only=only) if only else {}
    t0 = datetime.now()
    meta_part = load_window(root, touched, structure=structure)
    T["load_meta_window"] = round((datetime.now() - t0).total_seconds(), 2)
    run["loaded"] |= {k: v for k, v in (meta_part.get("loaded") or {}).items()}
    days = [w for f, w in touched.items() if f != "_other" and isinstance(w, list)]
    lo, hi = min((w[0] for w in days), default=None), max((w[1] for w in days), default=None)
    full_meta = "full_meta" in meta_part
    if full_meta:
        from core.memory.models import build
        run["built"] = timed("build_full", build, root)
    else:
        run["built"] = timed("build_window", build_window, root, lo, hi, orders=store_landed, structure=structure,
                             activity="activity_log.csv" in touched, costs=costs_changed, calendar=calendar,
                             channels=channels)
    run["days"] = [lo, hi]
    run["checks"] = timed("checks", checks, root, conn, today)
    if (run["fetch"].get("costs") or {}).get("gold_check"):
        run["checks"]["gold_check"] = run["fetch"]["costs"]["gold_check"]
    run["costs_sig"] = (run["fetch"].get("costs") or {}).get("sig") or costs_sig
    run["sources"] = {"costs": "pulled" if costs_changed else (run["fetch"]["costs"] or {}).get("skipped") or "kept",
                      "store": "landed" if store_landed else "unchanged", "full_build": full_meta}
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
    from core.engine import currency
    currency.set_default(currency.brand_currency(scope.root))   # this process syncs one brand: its money in every file
    res = sync(scope.root, plan_only=a.plan, no_fetch=a.no_fetch, full=a.full)
    if a.plan:
        print(json.dumps(res, indent=2))
        return 0
    print((scope.root / "outputs" / "sync" / "sync_report.md").read_text(encoding="utf-8"))
    return 1 if res["checks"]["duplicate_rows"] else 0
