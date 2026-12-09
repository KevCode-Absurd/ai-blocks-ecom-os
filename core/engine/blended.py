"""Blended numbers across every store and ad channel: what all the ads together bought, and how much Meta claims of it.

    python -m core.engine.blended clients/<brand>           print the blended read-out as JSON
    python -m core.engine.blended clients/<brand> --days 30 one window only

What it works out (deterministic, no model; 7 and 30 days ending on the last day both Meta and the store have):
    MER                  store sales / all ad spend (Meta from the Meta pull, every other channel from main.channel_spend)
    Meta share           Meta spend / all ad spend
    Blended CAC          all ad spend / new customers (a customer whose first ever order falls in the window)
    Meta claimed vs real Meta's own purchases and purchase value next to the store's real orders and sales, and, when
                         the store kept UTMs or click ids, next to the orders the store itself tags as Meta
    Over-claim ratio     Meta's claimed value / the store's Meta-tagged sales (when there are enough tagged orders),
                         else Meta's claimed value / all store sales (then above 1 means Meta claims more than the store sold)
    The flag             when the 7-day over-claim ratio moves more than ad_channels.flag_move_pct (25%) from the 30-day one
    Organic, derived     sales from orders the store tags as organic, direct or email; and the part of store sales no
                         channel claims (store sales minus every channel's own claimed value)

This sits next to core/act/reconcile.py, which checks the warehouse still matches Meta's own totals. This module never
asks Meta anything: it compares what Meta says with what the store sold. Its result points at reconcile.json, so a gap
in Meta's own numbers is never read as over-claiming.

build_tables(con, root) is called by the sync's model build (core/memory/models.py): it writes main.channel_spend (every
non-Meta channel, one row per date x channel x campaign) and main.order_channels (one row per order: its sales channel
and the ad channel that brought it), from the landing files core/connect/ad_channels.py and store_api.py write.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from core.connect import ad_channels
from core.connect.ad_channels import PAID, classify, label

WINDOWS = (7, 30)
TREND_DAYS = 90
MOVE_PCT = 25.0            # flag when the 7-day over-claim ratio is this % away from the 30-day one
MIN_TAGGED_ORDERS = 5      # fewer Meta-tagged orders than this in a window: compare with all store sales instead
CUSTOMER_COVERAGE = 0.8    # below this share of orders with a customer id, blended CAC is marked partial (below half: none)
CANCELLED = ("cancelled", "canceled", "voided", "failed", "trash")
ORDER_CHANNEL_COLS = ["order_id", "order_ts", "store", "sales_channel", "source_name", "landing_path", "referrer_host", "click_id",
                      "first_utm_source", "first_utm_medium", "first_utm_campaign", "utm_source", "utm_medium", "utm_campaign",
                      "ad_channel"]


# ------------------------------------------------------------------ warehouse tables (sync build step)

def build_tables(con, root: Path) -> dict:
    """main.channel_spend and main.order_channels from the landing files. Inside the build's transaction."""
    root = Path(root)
    # read and check both files first: a failed SQL statement would spoil the build's whole transaction
    spend = ad_channels.spend_rows(root)
    if not spend.empty:
        spend = spend.assign(date=pd.to_datetime(spend.date, errors="coerce").dt.strftime("%Y-%m-%d")).dropna(subset=["date"])
    oc = _order_channel_file(root)
    con.execute("CREATE TABLE IF NOT EXISTS main.channel_spend (date DATE, channel VARCHAR, campaign_id VARCHAR, campaign VARCHAR, "
                "spend DOUBLE, clicks DOUBLE, conversions DOUBLE, conversion_value DOUBLE, source VARCHAR)")
    con.execute("DELETE FROM main.channel_spend")
    if not spend.empty:
        con.register("_cs", spend[ad_channels.SPEND_COLUMNS])
        con.execute("INSERT INTO main.channel_spend SELECT CAST(date AS DATE), channel, campaign_id, campaign, spend, clicks, "
                    "conversions, conversion_value, source FROM _cs")
        con.unregister("_cs")
    con.execute("CREATE TABLE IF NOT EXISTS main.order_channels (" + ", ".join(f"{c} VARCHAR" for c in ORDER_CHANNEL_COLS) + ")")
    con.execute("DELETE FROM main.order_channels")
    if oc is not None and not oc.empty:
        con.register("_oc", oc[ORDER_CHANNEL_COLS])
        con.execute("INSERT INTO main.order_channels SELECT * FROM _oc")
        con.unregister("_oc")
    return {"channel_spend": len(spend), "order_channels": 0 if oc is None else len(oc)}


def _order_channel_file(root: Path) -> pd.DataFrame | None:
    p = Path(root) / "inputs" / "order_channels.csv"
    if not p.exists():
        return None
    df = pd.read_csv(p, dtype=str, keep_default_na=False)
    for c in ORDER_CHANNEL_COLS:
        if c not in df.columns:
            df[c] = ""
    return df


def _table(con, name: str) -> bool:
    s, t = name.split(".")
    return bool(con.execute("SELECT 1 FROM information_schema.tables WHERE table_schema=? AND table_name=?", [s, t]).fetchone())


# ------------------------------------------------------------------ reading

def _meta_daily(con) -> pd.DataFrame:
    if not _table(con, "main.meta_daily_insights"):
        return pd.DataFrame(columns=["date", "meta_spend", "claimed_purchases", "claimed_value", "attribution"])
    return con.execute("""
        SELECT date, sum(spend)::DOUBLE AS meta_spend, sum(purchases)::DOUBLE AS claimed_purchases,
               sum(purchase_value)::DOUBLE AS claimed_value, any_value(attribution_setting) AS attribution
        FROM main.meta_daily_insights WHERE level = 'account' GROUP BY date ORDER BY date""").df()


def _orders(con, root: Path) -> pd.DataFrame:
    """One row per store order: day, sales, customer, status, and the channel the store says brought it."""
    cols = ["order_id", "date", "ts", "revenue", "customer", "utm_source", "utm_medium", "ad_channel"]
    if not _table(con, "main.orders_enriched"):
        return pd.DataFrame(columns=cols)
    o = con.execute("""
        SELECT order_id, min(order_date) AS date, min(order_ts) AS ts, sum(price)::DOUBLE AS revenue,
               max(nullif(customer_key, '')) AS customer, max(nullif(utm_source, '')) AS utm_source,
               max(nullif(utm_medium, '')) AS utm_medium, max(lower(coalesce(status, ''))) AS status
        FROM main.orders_enriched GROUP BY order_id""").df()
    o = o[~o.status.isin(CANCELLED)].drop(columns="status")
    oc = None
    if _table(con, "main.order_channels"):
        oc = con.execute("SELECT order_id, ad_channel FROM main.order_channels").df()
    if oc is None or oc.empty:
        f = _order_channel_file(root)
        oc = f[["order_id", "ad_channel"]] if f is not None else None
    tagged = dict(zip(oc.order_id, oc.ad_channel)) if oc is not None and not oc.empty else {}
    memo: dict[tuple, str] = {}   # classify once per (source, medium) pair, not once per order

    def chan(s: str, m: str) -> str:
        if (s, m) not in memo:
            memo[(s, m)] = classify(s, m)
        return memo[(s, m)]
    o["ad_channel"] = [tagged.get(i) or chan(s, m) for i, s, m in zip(o.order_id, o.utm_source.fillna(""), o.utm_medium.fillna(""))]
    o["date"] = pd.to_datetime(o.date).dt.date
    return o[cols]


def _channel_spend(con, root: Path) -> pd.DataFrame:
    if _table(con, "main.channel_spend"):
        df = con.execute("SELECT * FROM main.channel_spend").df()
        if not df.empty:
            df["date"] = pd.to_datetime(df.date).dt.date
            return df
    df = ad_channels.spend_rows(root)
    if not df.empty:
        df["date"] = pd.to_datetime(df.date).dt.date
    return df


def _move_pct(root: Path) -> float:
    try:
        return float((ad_channels.config(root) or {}).get("flag_move_pct", MOVE_PCT))
    except Exception:
        return MOVE_PCT


def _reconcile(root: Path) -> dict:
    p = Path(root) / "outputs" / "sync" / "reconcile.json"
    if not p.exists():
        return {"status": "not run", "windows": [], "note": "Meta's own totals have not been checked against the warehouse yet."}
    w = (json.loads(p.read_text(encoding="utf-8")).get("windows") or {})
    bad = [k for k, v in w.items() if not v.get("ok")]
    return {"status": "gap" if bad else "green", "windows": sorted(w), "gaps": bad,
            "note": ("Some stored Meta days differ from Meta's own totals; those windows are re-pulled first." if bad
                     else "Stored Meta days match Meta's own totals.")}


# ------------------------------------------------------------------ the maths

def _r(x, n=2):
    return None if x is None or pd.isna(x) else round(float(x), n)


def _div(a, b):
    return None if not b else float(a) / float(b)


def window(orders: pd.DataFrame, meta: pd.DataFrame, spend: pd.DataFrame, first_order: pd.Series, end: date, days: int) -> dict:
    start = end - timedelta(days=days - 1)
    o = orders[(orders.date >= start) & (orders.date <= end)]
    m = meta[(meta.date >= start) & (meta.date <= end)]
    s = spend[(spend.date >= start) & (spend.date <= end)] if not spend.empty else spend
    revenue, n_orders = float(o.revenue.sum()), int(len(o))
    meta_spend = float(m.meta_spend.sum())
    by_ch = (s.groupby("channel")[["spend", "clicks", "conversions", "conversion_value"]].sum() if not s.empty
             else pd.DataFrame(columns=["spend", "clicks", "conversions", "conversion_value"]))
    other = {c: float(v) for c, v in by_ch.spend.items() if v}
    total = meta_spend + sum(other.values())
    new = first_order[(first_order >= start) & (first_order <= end)]
    with_cust = int(o.customer.notna().sum())
    known = o[o.ad_channel != "unknown"]
    meta_tag = o[o.ad_channel == "meta"]
    claimed_v, claimed_p = float(m.claimed_value.sum()), float(m.claimed_purchases.sum())
    use_tag = len(meta_tag) >= MIN_TAGGED_ORDERS
    ratio = _div(claimed_v, meta_tag.revenue.sum()) if use_tag else _div(claimed_v, revenue)
    others_claimed = float(by_ch.conversion_value.sum()) if not by_ch.empty else 0.0
    paid_tagged = o[o.ad_channel.isin(PAID)]
    return {
        "days": days, "from": str(start), "to": str(end),
        "store_revenue": _r(revenue, 0), "store_orders": n_orders,
        "new_customers": int(len(new)), "orders_with_customer": with_cust,
        "customer_coverage": _r(_div(with_cust, n_orders), 3),
        "meta_spend": _r(meta_spend, 0), "other_spend": {c: _r(v, 0) for c, v in sorted(other.items(), key=lambda kv: -kv[1])},
        "total_spend": _r(total, 0), "mer": _r(_div(revenue, total)), "meta_share": _r(_div(meta_spend, total), 3),
        # under half the orders with a customer id: no CAC at all rather than a number that is mostly missing buyers
        "blended_cac": _r(_div(total, len(new)), 0) if n_orders and with_cust / n_orders >= 0.5 else None,
        "cac_partial": bool(n_orders and with_cust / n_orders < CUSTOMER_COVERAGE),
        "meta_claimed_purchases": _r(claimed_p, 1), "meta_claimed_value": _r(claimed_v, 0),
        "meta_roas_claimed": _r(_div(claimed_v, meta_spend)),
        "utm_coverage": _r(_div(len(known), n_orders), 3),
        "utm_meta_orders": int(len(meta_tag)), "utm_meta_revenue": _r(meta_tag.revenue.sum(), 0),
        "claimed_vs_store": _r(_div(claimed_v, revenue), 3),
        "claimed_vs_utm": _r(_div(claimed_v, meta_tag.revenue.sum()), 3) if use_tag else None,
        "purchases_vs_orders": _r(_div(claimed_p, n_orders), 3),
        "purchases_vs_utm_orders": _r(_div(claimed_p, len(meta_tag)), 3) if use_tag else None,
        "overclaim_ratio": _r(ratio, 3), "overclaim_basis": "utm" if use_tag else "store",
        "organic_revenue": _r(o[o.ad_channel.isin(["organic", "email"])].revenue.sum(), 0) if len(known) else None,
        "paid_tagged_revenue": _r(paid_tagged.revenue.sum(), 0) if len(known) else None,
        "unclaimed_revenue": _r(max(revenue - claimed_v - others_claimed, 0.0), 0),
        "channels": [{"channel": c, "label": label(c), "spend": _r(r.spend, 0), "clicks": _r(r.clicks, 0),
                      "conversions": _r(r.conversions, 1), "conversion_value": _r(r.conversion_value, 0),
                      "roas_claimed": _r(_div(r.conversion_value, r.spend))} for c, r in by_ch.iterrows() if r.spend],
    }


def flag(w7: dict, w30: dict, move_pct: float = MOVE_PCT) -> dict:
    """Did Meta's over-claim move? Both windows on the same basis (tagged orders only if both have enough)."""
    basis = "utm" if w7["overclaim_basis"] == "utm" and w30["overclaim_basis"] == "utm" else "store"
    k = "claimed_vs_utm" if basis == "utm" else "claimed_vs_store"
    r7, r30 = w7.get(k), w30.get(k)
    if not r7 or not r30:
        return {"moved": False, "basis": basis, "ratio_7": r7, "ratio_30": r30, "change_pct": None,
                "text": "Not enough days yet to compare the last 7 days with the last 30."}
    ch = 100 * (r7 / r30 - 1)
    moved = abs(ch) >= move_pct
    what = "the orders your store tags as Meta" if basis == "utm" else "everything your store sold"
    text = (f"Meta claims {r7:.2f}× {what} over the last 7 days, against {r30:.2f}× over 30 days"
            + (f": {'up' if ch > 0 else 'down'} {abs(ch):.0f}%." if moved
               else f" ({'+' if ch > 0 else '−' if round(ch) else ''}{abs(ch):.0f}%, within {move_pct:.0f}%)."))
    if moved and ch > 0:
        text += " Meta's numbers look better than the store's: check tracking and recent changes before scaling on them."
    elif moved:
        text += " Meta now claims less than before: a tracking break, or real sales from other channels."
    return {"moved": moved, "direction": "up" if ch > 0 else "down", "basis": basis, "ratio_7": r7, "ratio_30": r30,
            "change_pct": round(ch, 1), "threshold_pct": move_pct, "text": text}


def blended(root: Path, con=None, today: date | None = None) -> dict:
    """The read-out for one brand (opens its warehouse read-only unless given a connection)."""
    from core.memory.read_scope import ro
    root = Path(root)
    own = con is None
    if own:
        db = root / "warehouse.duckdb"
        if not db.exists():
            raise FileNotFoundError("no warehouse yet: run the first sync")
        con = ro(db)
    try:
        meta, orders, spend = _meta_daily(con), _orders(con, root), _channel_spend(con, root)
    finally:
        if own:
            con.close()
    if not meta.empty:
        meta["date"] = pd.to_datetime(meta.date).dt.date
    if spend.empty:
        spend = pd.DataFrame(columns=ad_channels.SPEND_COLUMNS)
    ends = [x for x in (meta.date.max() if not meta.empty else None, orders.date.max() if not orders.empty else None) if x]
    if not ends:
        return {"brand": root.name, "ready": False, "note": "No Meta days and no store orders yet: run the first sync."}
    end = min(ends)
    if today:
        end = min(end, today - timedelta(days=1))
    first = orders.dropna(subset=["customer"]).sort_values(["date", "ts"]).groupby("customer").date.first()
    wins = {str(d): window(orders, meta, spend, first, end, d) for d in WINDOWS}
    other_channels = sorted(set(spend.channel)) if not spend.empty else []
    only_meta = not other_channels
    note = ("Only Meta is connected, so MER here is store sales ÷ Meta spend. Add Google Ads or a channel CSV to see the "
            "full mix." if only_meta else
            f"Ad spend counts Meta and {', '.join(label(c) for c in other_channels)}.")
    w30 = wins["30"]
    if w30["utm_coverage"] is not None and w30["utm_coverage"] < 0.05:
        note += " The store keeps no UTMs or click ids on its orders, so Meta's claim is compared with all store sales."
    if w30["cac_partial"]:
        note += (f" Only {w30['customer_coverage']:.0%} of orders carry a customer id, so new customers are undercounted "
                 "and blended CAC reads high.")
    # the daily trend: MER and the over-claim, both on 7-day rolling sums so one big day does not swing the line
    start = end - timedelta(days=TREND_DAYS - 1)
    days = pd.DataFrame({"date": [start + timedelta(days=i) for i in range(TREND_DAYS)]})
    od = orders.groupby("date").agg(store_revenue=("revenue", "sum"), store_orders=("order_id", "count"))
    md = meta.set_index("date")[["meta_spend", "claimed_value", "claimed_purchases"]] if not meta.empty else None
    sd = spend.groupby("date").spend.sum().rename("other_spend") if not spend.empty else None
    tg = orders[orders.ad_channel == "meta"].groupby("date").revenue.sum().rename("utm_meta_revenue")
    d = days.set_index("date")
    for part in (od, md, sd, tg):
        if part is not None and len(part):
            d = d.join(part)
    d = d.fillna(0.0)
    for c in ("store_revenue", "store_orders", "meta_spend", "claimed_value", "claimed_purchases", "other_spend", "utm_meta_revenue"):
        if c not in d:
            d[c] = 0.0
    d["total_spend"] = d.meta_spend + d.other_spend
    roll = d.rolling(7, min_periods=7).sum()
    daily = [{"date": str(i), "store_revenue": _r(r.store_revenue, 0), "store_orders": int(r.store_orders),
              "meta_spend": _r(r.meta_spend, 0), "other_spend": _r(r.other_spend, 0), "total_spend": _r(r.total_spend, 0),
              "meta_claimed_value": _r(r.claimed_value, 0), "meta_claimed_purchases": _r(r.claimed_purchases, 1),
              "utm_meta_revenue": _r(r.utm_meta_revenue, 0),
              "mer_7d": _r(_div(roll.store_revenue[i], roll.total_spend[i])),
              "overclaim_7d": _r(_div(roll.claimed_value[i], roll.store_revenue[i]), 3)}
             for i, r in d.iterrows()]
    attribution = next((a for a in meta.attribution.dropna().tolist()[::-1] if a), None) if "attribution" in meta else None
    return {"brand": root.name, "ready": True, "as_of": str(end), "only_meta": only_meta, "channels": ["meta", *other_channels],
            "note": note, "windows": wins, "flag": flag(wins["7"], wins["30"], _move_pct(root)), "daily": daily,
            "meta_attribution": attribution, "meta_totals_check": _reconcile(root),
            "basis": {"store_revenue": "store sales by order day, before refunds, cancelled orders left out",
                      "meta": "Meta's own purchases and purchase value at the account's attribution setting",
                      "new_customer": "a customer id whose first ever order falls in the window"}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.engine.blended")
    ap.add_argument("brand_folder")
    ap.add_argument("--days", type=int, choices=WINDOWS)
    a = ap.parse_args(argv)
    r = blended(Path(a.brand_folder))
    if a.days and r.get("ready"):
        r = {k: v for k, v in r.items() if k != "daily"} | {"windows": {str(a.days): r["windows"][str(a.days)]}}
    print(json.dumps({k: v for k, v in r.items() if k != "daily"}, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
