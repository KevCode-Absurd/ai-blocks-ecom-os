"""Shipping analytics (optional): where orders fail after the sale, and what to do about it. Generic for any brand,
India (pincodes, COD, RTO) or the US and elsewhere (ZIP codes, prepaid, chargebacks).

Source (connections.yaml `shipping`, all optional): a CSV drop at inputs/shipments.csv; a courier aggregator
(Shiprocket, Delhivery, ShipStation, AfterShip, Shopify fulfillments) whose export or nightly pull lands as that same
file; or the store's own order addresses. The data contract (agents/d2c-meta-media-buyer/data_contract.yaml,
`shipments`) has these columns, only order_id and status required:

    order_id, ship_date, pincode or zip, city, state, country, courier, payment_mode,
    status (delivered | rto | returned | chargeback | in_transit | lost), status_date, shipping_cost

The sync lands the file as raw.store_shipments (core/connect/dlt_sources.py, contract columns only: a name, phone or
street address in the export never lands) and core/memory/models.py builds main.shipments, one row per order (the
latest status), which joins main.orders_enriched on order_id.

What it reports: the RTO, return and chargeback rates, with counts and money lost, by state, city, postcode area
(first 3 digits of an Indian pincode, ZIP3 in the US), courier, payment mode, product group and the order's
utm_campaign (matched to the Meta campaign by name or id, the launch defaults' utm_campaign={{campaign.name}}).

Small samples (min_orders, tuning shipping.min_orders, default 30): a group with fewer finished orders (delivered,
RTO, returned, charged back or lost; in transit does not count) is shown but never flagged. A group is flagged high
only when the lower end of its 95% Wilson interval is above the account's rate, and low only when the upper end is
below it, so a region is never called bad on noise.

Feedback, every part a proposal (nothing is sent, uploaded or changed):
  to Meta     exclude_locations tickets (owner yes only) for states or postcode areas whose estimated RTO-adjusted ROAS
              is under break-even; the region-aware COD RTO rate for the profit value (capi_rates); a described,
              never uploaded, exclusion list of high-RTO postcodes
  to store    switch off COD (or ask for prepaid) on the top-RTO pincodes: text plus outputs/shipping/cod_off_pincodes.csv
  to buyers   a short digest for the daily report and the always-on message (held while sending is off)
"""

from __future__ import annotations

import io
import json
import math
import re
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

CONTRACT = ["order_id", "ship_date", "pincode", "zip", "city", "state", "country", "courier", "payment_mode", "status",
            "status_date", "shipping_cost"]
REQUIRED = ["order_id", "status"]
STATUSES = ("delivered", "rto", "returned", "chargeback", "in_transit", "lost")
FINAL = ("delivered", "rto", "returned", "chargeback", "lost")
FAILED = ("rto", "returned", "chargeback", "lost")
# Column names couriers and stores use for the contract's columns (lower-case, spaces as _).
COLUMN_ALIASES = {
    "order_id": ("order_id", "order_number", "order_no", "channel_order_id", "order", "name"),
    "ship_date": ("ship_date", "shipped_date", "pickup_date", "shipped_at", "created_at", "fulfillment_date"),
    "pincode": ("pincode", "pin_code", "pin", "delivery_pincode", "customer_pincode", "shipping_pincode"),
    "zip": ("zip", "zip_code", "zipcode", "postal_code", "postcode", "ship_to_postal_code", "shipping_zip"),
    "city": ("city", "customer_city", "shipping_city", "ship_to_city", "delivery_city"),
    "state": ("state", "customer_state", "shipping_state", "ship_to_state", "province", "province_code", "region"),
    "country": ("country", "country_code", "ship_to_country", "shipping_country"),
    "courier": ("courier", "courier_name", "carrier", "carrier_code", "courier_company", "service"),
    "payment_mode": ("payment_mode", "payment_method", "payment", "payment_type", "cod_prepaid"),
    "status": ("status", "shipment_status", "current_status", "delivery_status", "tracking_status", "tag"),
    "status_date": ("status_date", "delivered_date", "status_updated_at", "updated_at", "rto_date", "last_update"),
    "shipping_cost": ("shipping_cost", "freight", "freight_charges", "shipping_charges", "label_cost", "shipment_cost"),
}
# Courier status words -> the contract's statuses. Anything not listed counts as in_transit (not finished yet).
STATUS_WORDS = [
    (r"\brto\b|return(ed)?.to.origin|rto.delivered|rto.initiated|rto.in.transit|undelivered.returned|returned.to.sender|"
     r"refused|return.to.sender", "rto"),
    (r"charge(d)?.?back|dispute", "chargeback"),
    (r"\blost\b|damaged|destroyed|missing", "lost"),
    (r"\breturn(ed)?\b|customer.return|reverse.(pickup|delivered)", "returned"),
    (r"\bdelivered\b|completed", "delivered"),
]
TICKET_PREFIX = "L"


# ------------------------------------------------------------------ the file: contract columns only, one row per order

def clean(df: pd.DataFrame) -> pd.DataFrame:
    """A shipments export in the contract's columns: aliases renamed, statuses mapped, every other column (names,
    phones, street addresses) dropped, one row per order (the latest status). Values stay text."""
    if df is None:
        return df
    cols = {c: re.sub(r"[^a-z0-9]+", "_", str(c).strip().lower()).strip("_") for c in df.columns}
    df = df.rename(columns=cols)
    out = pd.DataFrame(index=df.index)
    for std, names in COLUMN_ALIASES.items():
        hit = next((n for n in names if n in df.columns), None)
        if hit is not None:
            out[std] = df[hit]
    missing = [c for c in REQUIRED if c not in out.columns]
    if missing:
        raise ValueError(f"shipments.csv needs the columns {', '.join(REQUIRED)}; missing {', '.join(missing)}")
    for c in CONTRACT:
        if c not in out.columns:
            out[c] = ""
    out = out[CONTRACT].astype(object).where(out[CONTRACT].notna(), "").astype(str).replace({"nan": "", "None": ""})
    out["order_id"] = out.order_id.str.strip().str.lstrip("#")
    out = out[out.order_id.ne("")]
    out["status"] = out.status.map(status_of)
    out["payment_mode"] = out.payment_mode.map(payment_of)
    when = out.status_date.where(out.status_date.ne(""), out.ship_date)
    out = out.assign(_w=when).sort_values("_w", kind="stable").drop_duplicates("order_id", keep="last").drop(columns="_w")
    return out.reset_index(drop=True)


def status_of(v) -> str:
    s = re.sub(r"[_\-]+", " ", str(v or "")).strip().lower()
    if s in STATUSES:
        return s
    if s.replace(" ", "_") in STATUSES:
        return s.replace(" ", "_")
    for rx, st in STATUS_WORDS:
        if re.search(rx, s):
            return st
    return "in_transit"


def payment_of(v) -> str:
    s = str(v or "").strip().lower()
    if not s:
        return ""
    return "cod" if re.search(r"\bcod\b|cash.?on.?delivery|postpaid", s) else "prepaid"


def postal_prefix(code, n: int = 3) -> str | None:
    from core.capi import postal_prefix as pp
    return pp(code, n)


# ------------------------------------------------------------------ reading what the brand has

def source(root: Path) -> dict:
    """Is shipping data connected? {connected, route, file, rows, newest}."""
    root = Path(root)
    import yaml
    cp = root / "connections.yaml"
    try:
        cn = (yaml.safe_load(cp.read_text(encoding="utf-8")) or {}) if cp.exists() else {}
    except (OSError, yaml.YAMLError):
        cn = {}
    blk = (cn.get("shipping") if isinstance(cn, dict) else None) or {}
    f = root / "inputs" / "shipments.csv"
    out = {"connected": False, "route": blk.get("route") or ("csv" if f.exists() else None), "provider": blk.get("provider"),
           "file": "inputs/shipments.csv", "file_exists": f.exists(), "rows": 0, "newest": None, "configured": bool(blk)}
    st = _warehouse_stats(root)
    if st is not None:   # counted in the warehouse, nothing loaded
        n, last = st
        out.update(connected=True, rows=n, newest=str(last)[:10] if last is not None else None)
        return out
    d = frame(root)
    if d is not None and len(d):
        out.update(connected=True, rows=int(len(d)), newest=str(d.when.max())[:10] if d.when.notna().any() else None)
    return out


_PG_SQL = ("arg_max(product_group, (price, product_group)) "
           "FILTER (WHERE price IS NOT NULL AND product_group IS NOT NULL)")
# the day frame() dates a shipment by: its status date, else its ship date, else its order's first order date
_WHEN_SQL = """SELECT count(*), max(coalesce(s.status_date, s.ship_date, o.d)), count(*) FILTER (WHERE s.order_id IS NULL)
               FROM main.shipments s LEFT JOIN (
                   SELECT order_id, min(order_date) AS d FROM main.orders_enriched
                   WHERE order_id IN (SELECT order_id FROM main.shipments WHERE status_date IS NULL AND ship_date IS NULL)
                   GROUP BY order_id) o USING (order_id)"""


def _when_sql_ok(con) -> bool:
    """The warehouse's shipments and orders have the date columns the SQL shortcuts need, typed as dates."""
    ty = {(t, c): str(d).upper() for t, c, d in con.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns WHERE table_schema = 'main' "
        "AND table_name IN ('shipments', 'orders_enriched')").fetchall()}
    return all(ty.get(k) == "DATE" for k in (("shipments", "status_date"), ("shipments", "ship_date"),
                                              ("orders_enriched", "order_date")))


def _stats(con) -> tuple[int, date | None] | None:
    """(rows, newest day) of main.shipments, worked out in SQL; None when frame() has to load it to know."""
    if not _when_sql_ok(con):
        return None
    n, last, no_id = con.execute(_WHEN_SQL).fetchone()
    return (int(n), last) if n and not no_id else None


def _warehouse_stats(root: Path) -> tuple[int, date | None] | None:
    db = Path(root) / "warehouse.duckdb"
    if not db.exists():
        return None
    from core.memory.warehouse import connect
    try:
        con = connect(db, read_only=True)
    except Exception:
        return None
    try:
        return _stats(con)
    except Exception:
        return None
    finally:
        con.close()


def _shared(df: pd.DataFrame) -> pd.DataFrame:
    """The same frame with one string object per distinct value in each text column but order_id (a state, a
    courier or a status repeats over hundreds of thousands of rows)."""
    for c in df.columns:
        if c != "order_id" and pd.api.types.is_string_dtype(df[c].dtype):
            codes, uniq = pd.factorize(df[c])
            df[c] = pd.Series(pd.api.extensions.take(uniq, codes, allow_fill=True), index=df.index, dtype=df[c].dtype)
    return df


def _orders_from_warehouse(root: Path, days: int | None = None):
    db = Path(root) / "warehouse.duckdb"
    if not db.exists():
        return None, None
    from core.memory.warehouse import connect
    try:
        con = connect(db, read_only=True)
    except Exception:
        return None, None
    try:
        have = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='main'").fetchall()}
        if "shipments" not in have:
            return None, None
        # a days window: leave out in SQL the shipments frame() would drop (dated before the newest day - days), and
        # the orders of those; frame() still makes the same cut itself
        where, args = "", []
        if days:
            try:
                st = _stats(con)
            except Exception:
                st = None
            if st is not None and st[1] is not None:
                where = (" WHERE coalesce(status_date, ship_date) IS NULL OR coalesce(status_date, ship_date) >= ?")
                args = [st[1] - timedelta(days=days)]
        sh = con.execute("SELECT * FROM main.shipments" + where, args).df()
        if sh is None or sh.empty:
            return None, None
        # product_group: the dearest line's (ties go to the last name, so the answer is the same on every run)
        o = con.execute(f"""SELECT order_id, min(order_date) AS order_date, sum(price) AS revenue, sum(net_revenue) AS net,
                                  sum(product_gp) AS product_gp, any_value(payment_mode) AS order_payment,
                                  {_PG_SQL} AS product_group, any_value(utm_campaign) AS utm_campaign
                           FROM main.orders_enriched
                           {"WHERE order_id IN (SELECT order_id FROM main.shipments" + where + ")" if where else ""}
                           GROUP BY order_id""", args).df()
        return _shared(sh), _shared(o)
    finally:
        con.close()


def _orders_from_files(root: Path):
    root = Path(root)
    f = root / "inputs" / "shipments.csv"
    if not f.exists():
        return None, None
    from core.connect.landing import read
    sh = clean(read(f))
    sh = typed(sh)
    o = None
    from core.engine.workspace import Workspace
    try:
        g, _ = Workspace(root).lines_with_gp()
    except Exception:
        g = None
    if g is not None and len(g):
        g = g.assign(utm_campaign=g.get("utm_campaign"), order_date=pd.to_datetime(g.order_ts).dt.date)
        o = (g.sort_values("price").groupby("order_id")
             .agg(order_date=("order_date", "min"), revenue=("price", "sum"), net=("net_revenue", "sum"),
                  product_gp=("product_gp", "sum"), order_payment=("payment_mode", "first"),
                  product_group=("product_group", "last"), utm_campaign=("utm_campaign", "first")).reset_index())
        o["order_id"] = o.order_id.astype(str)
    return sh, o


def typed(sh: pd.DataFrame) -> pd.DataFrame:
    """Cleaned shipments with dates, cost and the postcode area (the shape of main.shipments)."""
    sh = sh.copy()
    for c in ("ship_date", "status_date"):
        sh[c] = pd.to_datetime(sh[c], errors="coerce").dt.date
    sh["shipping_cost"] = pd.to_numeric(sh.shipping_cost, errors="coerce")
    sh["postal"] = sh.pincode.where(sh.pincode.astype(str).str.strip().ne(""), sh.zip).astype(str).str.strip().str.upper()
    sh["postal_prefix"] = sh.postal.map(postal_prefix)
    for c in ("city", "state", "country", "courier"):
        sh[c] = sh[c].astype(str).str.strip().str.title().replace({"": None, "Nan": None})
    return sh.drop(columns=["pincode", "zip"], errors="ignore")


def frame(root: Path, days: int | None = None) -> pd.DataFrame | None:
    """One row per shipped order: the shipment joined to its order (revenue, product profit, product group,
    utm_campaign). From the warehouse when it holds shipments, else straight from inputs/shipments.csv."""
    sh, o = _orders_from_warehouse(root, days)
    if sh is None:
        try:
            sh, o = _orders_from_files(root)
        except ValueError:
            return None
    if sh is None or sh.empty:
        return None
    sh = sh.copy()
    sh["order_id"] = sh.order_id.astype(str)
    if o is not None and len(o):
        o = o.copy()
        o["order_id"] = o.order_id.astype(str)
        sh = sh.merge(o, on="order_id", how="left")
    for c in ("order_date", "revenue", "net", "product_gp", "order_payment", "product_group", "utm_campaign"):
        if c not in sh.columns:
            sh[c] = None
    sh["payment_mode"] = sh.payment_mode.where(sh.payment_mode.astype(str).str.strip().ne(""),
                                               sh.order_payment.map(lambda v: payment_of(v) if str(v or "").lower() not in ("", "unknown", "none") else ""))
    sh["payment_mode"] = sh.payment_mode.replace({"": "unknown"}).fillna("unknown")
    sh["when"] = pd.to_datetime(sh.status_date, errors="coerce").fillna(pd.to_datetime(sh.ship_date, errors="coerce")) \
        .fillna(pd.to_datetime(sh.order_date, errors="coerce"))
    if days:
        last = sh.when.max()
        if pd.notna(last):
            sh = sh[sh.when.isna() | (sh.when >= last - pd.Timedelta(days=days))]
    return sh.reset_index(drop=True)


# ------------------------------------------------------------------ the maths

def wilson(k: float, n: float, z: float = 1.96) -> tuple[float | None, float | None]:
    """95% Wilson score interval for k successes in n trials (better than k/n +- 2 SE for small n and rates near 0)."""
    if not n:
        return None, None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def _costs(root: Path) -> dict:
    """The brand's own loss numbers (as entered, even for a loss switched off: this is what the data shows)."""
    from core.engine import post_purchase as pp
    rows = pp.for_brand(root)

    def num(k, d):
        try:
            return float(rows.get(k))
        except (TypeError, ValueError):
            return d
    return {"rto_cost": num("rto_cost_per_rto_order", 150.0), "reverse": num("reverse_shipping_per_return", 80.0),
            "cb_fee": num("chargeback_fee", 15.0), "cod_rto_assumed": num("rto_rate_of_cod_pct", 0.0) / 100,
            "state": pp.state(rows)}


def money_lost(d: pd.DataFrame, k: dict) -> pd.Series:
    """What each failed order cost: an RTO costs shipping both ways (2 x its shipping cost, else the brand's RTO cost);
    a return its product profit plus the pickup; a chargeback the fee plus the sale; a lost parcel its product cost."""
    gp = pd.to_numeric(d.product_gp, errors="coerce")
    net = pd.to_numeric(d.net, errors="coerce")
    ship = pd.to_numeric(d.shipping_cost, errors="coerce")
    rto = (2 * ship).where(ship > 0, k["rto_cost"])
    out = pd.Series(0.0, index=d.index)
    out = out.where(d.status != "rto", rto)
    out = out.where(d.status != "returned", gp.fillna(0) + k["reverse"])
    out = out.where(d.status != "chargeback", k["cb_fee"] + net.fillna(0))
    out = out.where(d.status != "lost", (net - gp).fillna(0).clip(lower=0))
    return out.fillna(0.0)


def lead_metric(d: pd.DataFrame) -> str:
    """The failure that matters most for this brand: RTO if it has any, else chargebacks, else returns."""
    for s in ("rto", "chargeback", "returned"):
        if (d.status == s).any():
            return s
    return "rto"


def table(d: pd.DataFrame, col: str, lead: str, acct: float, min_orders: int, label=None) -> list[dict]:
    fin = d[d.status.isin(FINAL)]
    open_keys = d[col].fillna("Unknown").astype(str)[~d.status.isin(FINAL)].value_counts()
    rows = []
    for key, g in fin.groupby(fin[col].fillna("Unknown").astype(str).replace({"": "Unknown", "None": "Unknown"})):
        n = len(g)
        cnt = {s: int((g.status == s).sum()) for s in FINAL}
        k = cnt[lead]
        lo, hi = wilson(k, n)
        cod = g[g.payment_mode == "cod"]
        enough = n >= min_orders
        flag = None
        if enough and lo is not None and lo > acct:
            flag = "high"
        elif enough and hi is not None and hi < acct:
            flag = "low"
        rows.append({"key": key, "label": label(key) if label else key, "orders": n,
                     "open": int(open_keys.get(key, 0)),
                     **cnt, "rto_rate": cnt["rto"] / n, "return_rate": cnt["returned"] / n, "chargeback_rate": cnt["chargeback"] / n,
                     "rate": k / n, "ci_low": lo, "ci_high": hi, "money_lost": round(float(g.lost_money.sum()), 2),
                     "cod_orders": len(cod), "cod_rto": int((cod.status == "rto").sum()),
                     "cod_rto_rate": (int((cod.status == "rto").sum()) / len(cod)) if len(cod) else None,
                     "enough": enough, "flag": flag})
    rows.sort(key=lambda r: (not r["enough"], -r["rate"], -r["orders"]))
    return rows


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def campaign_names(root: Path) -> dict[str, str]:
    """utm_campaign as written -> the Meta campaign name, matched on the campaign's id or its name."""
    db = Path(root) / "warehouse.duckdb"
    if not db.exists():
        return {}
    from core.memory.warehouse import connect
    try:
        con = connect(db, read_only=True)
    except Exception:
        return {}
    try:
        rows = con.execute("SELECT entity_id, any_value(entity_name) FROM main.meta_daily_insights WHERE level='campaign' "
                           "GROUP BY 1").fetchall()
    except Exception:
        rows = []
    finally:
        con.close()
    out = {}
    for cid, name in rows:
        out[_norm(cid)] = name or str(cid)
        if name:
            out[_norm(name)] = name
    return out


def _meta_window(root: Path, days: int = 90) -> dict:
    """Account ROAS over the last `days`, and ROAS by Meta region (state) from the region breakdown, if pulled."""
    db = Path(root) / "warehouse.duckdb"
    out = {"roas": None, "regions": {}, "spend": None}
    if not db.exists():
        return out
    from core.memory.warehouse import connect
    try:
        con = connect(db, read_only=True)
    except Exception:
        return out
    try:
        r = con.execute("""SELECT sum(spend), sum(purchase_value) FROM main.meta_daily_insights WHERE level='account'
                           AND date > (SELECT max(date) FROM main.meta_daily_insights WHERE level='account') - to_days(?)""",
                        [days]).fetchone()
        if r and r[0]:
            out.update(roas=float(r[1] or 0) / float(r[0]), spend=float(r[0]))
        ok = con.execute("SELECT 1 FROM information_schema.tables WHERE table_schema='raw' AND table_name='meta_account_monthly_by_region'").fetchone()
        if ok:
            reg = con.execute("""SELECT region, sum(TRY_CAST(spend AS DOUBLE)), sum(TRY_CAST(purchase_value AS DOUBLE))
                                 FROM raw.meta_account_monthly_by_region
                                 WHERE month >= (SELECT strftime(CAST(max(month) || '-01' AS DATE) - INTERVAL 2 MONTH, '%Y-%m')
                                                 FROM raw.meta_account_monthly_by_region)
                                 GROUP BY 1""").fetchall()
            out["regions"] = {_norm(a): {"name": a, "spend": float(b or 0), "value": float(c or 0)} for a, b, c in reg if b}
    except Exception:
        pass
    finally:
        con.close()
    return out


def _breakeven(root: Path) -> float | None:
    try:
        from core.sim.run import breakeven
        return breakeven(Path(root))
    except BaseException:
        return None


def settings(root: Path) -> dict:
    try:
        from core.engine.tuning import Tuning
        t = Tuning(root)
        return {"min_orders": int(t.get("shipping.min_orders", 30) or 30), "min_pincode_orders": int(t.get("shipping.min_pincode_orders", 10) or 10),
                "days": int(t.get("shipping.days", 180) or 180)}
    except Exception:
        return {"min_orders": 30, "min_pincode_orders": 10, "days": 180}


METHOD = ("Rates count finished orders only (delivered, RTO, returned, charged back or lost; in transit waits). A group "
          "with fewer than {n} finished orders is shown but never flagged. A group is flagged high only when the low end of "
          "its 95% Wilson interval is above the account rate, and low only when the high end is below it. RTO-adjusted ROAS "
          "is Meta's ROAS for the area (the state's own when Meta's region breakdown has it, else the account's) times the "
          "share of order value the area keeps, over the share the whole account keeps; break-even already allows for the "
          "account's average losses. Postcode areas are the first 3 digits of a pincode or ZIP.")


def analyse(root: Path, today: date | None = None, breakeven: float | None = None, min_orders: int | None = None,
            days: int | None = None) -> dict:
    """Everything the Shipping screen, the daily run and the profit value need. {connected: False} without data."""
    root = Path(root)
    cfg = settings(root)
    min_orders = int(min_orders or cfg["min_orders"])
    days = days or cfg["days"]
    d = frame(root, days)
    ws_currency = _currency(root)
    if d is None or d.empty:
        return {"connected": False, "currency": ws_currency, "min_orders": min_orders, "empty": EMPTY}
    k = _costs(root)
    d["lost_money"] = money_lost(d, k)
    lead = lead_metric(d)
    fin = d[d.status.isin(FINAL)]
    n = len(fin)
    acct = float((fin.status == lead).sum() / n) if n else 0.0
    camp = campaign_names(root)
    d["campaign"] = d.utm_campaign.map(lambda u: camp.get(_norm(u)) or (str(u) if str(u or "").strip() not in ("", "None", "nan") else None))
    fin = d[d.status.isin(FINAL)]
    by = {
        "state": table(d, "state", lead, acct, min_orders),
        "city": table(d, "city", lead, acct, min_orders),
        "postal_prefix": table(d, "postal_prefix", lead, acct, min_orders),
        "courier": table(d, "courier", lead, acct, min_orders),
        "payment_mode": table(d, "payment_mode", lead, acct, min_orders, label=lambda x: {"cod": "Cash on delivery", "prepaid": "Prepaid"}.get(x, x.title())),
        "product_group": table(d, "product_group", lead, acct, min_orders),
        "campaign": table(d, "campaign", lead, acct, min_orders),
    }
    totals = {s: int((d.status == s).sum()) for s in STATUSES}
    cod = fin[fin.payment_mode == "cod"]
    summary = {"orders": int(len(d)), "finished": n, **totals, "lead": lead, "lead_rate": acct,
               "rto_rate": totals["rto"] / n if n else None, "return_rate": totals["returned"] / n if n else None,
               "chargeback_rate": totals["chargeback"] / n if n else None,
               "cod_orders": int(len(cod)), "cod_rto_rate": float((cod.status == "rto").mean()) if len(cod) else None,
               "money_lost": round(float(d.lost_money.sum()), 2),
               "from": str(d.when.min())[:10] if d.when.notna().any() else None,
               "to": str(d.when.max())[:10] if d.when.notna().any() else None}
    flagged_states = [r for r in by["state"] if r["flag"] == "high"]
    flagged_areas = [r for r in by["postal_prefix"] if r["flag"] == "high"]
    # where each campaign's orders go: the share landing in a flagged state or postcode area
    bad_states = {r["key"] for r in flagged_states}
    bad_areas = {r["key"] for r in flagged_areas}
    into = []
    for r in by["campaign"]:
        g = fin[fin.campaign.astype(str) == r["key"]]
        if not len(g):
            continue
        share = float((g.state.isin(bad_states) | g.postal_prefix.isin(bad_areas)).mean())
        r["share_to_flagged"] = share
        if share > 0 and r["key"] != "Unknown":
            into.append({"campaign": r["key"], "share": share, "orders": r["orders"]})
    into.sort(key=lambda x: -x["share"] * x["orders"])
    try:
        from core.engine.workspace import Workspace
        mode = Workspace(root).margin_mode()
    except Exception:
        mode = "ROAS_MER_FALLBACK"
    r = {"connected": True, "currency": ws_currency, "margin_mode": mode, "min_orders": min_orders, "days": days, "lead": lead,
         "lead_label": LEAD_LABEL[lead], "account_rate": acct, "summary": summary, "by": by, "campaign_into_flagged": into[:8],
         "method": METHOD.format(n=min_orders), "losses_on": k["state"]}
    be = breakeven if breakeven is not None else _breakeven(root)
    r["proposals"] = proposals(root, d, r, be, today or date.today(), cfg, k)
    r["say"] = digest(r)
    return r


LEAD_LABEL = {"rto": "RTO rate", "chargeback": "Chargeback rate", "returned": "Return rate"}
EMPTY = {"title": "Connect shipping data to see where orders fail",
         "hint": "Optional. With it the agent shows where orders come back (RTO), get returned or charged back, by state, "
                 "city, pincode or ZIP area, courier, payment mode, product and campaign, and proposes what to change.",
         "columns": CONTRACT, "required": REQUIRED,
         "options": [
             {"id": "csv", "label": "A CSV file", "detail": "Save inputs/shipments.csv with order_id and status (delivered, rto, returned, chargeback, in_transit, lost); the other columns help."},
             {"id": "shiprocket", "label": "Shiprocket", "detail": "India. Export the shipments report, or a nightly pull with SHIPROCKET_EMAIL and SHIPROCKET_PASSWORD (an API user) in .env."},
             {"id": "delhivery", "label": "Delhivery", "detail": "India. Export the shipment status report, or DELHIVERY_API_TOKEN in .env."},
             {"id": "shipstation", "label": "ShipStation", "detail": "US. Export shipments, or SHIPSTATION_API_KEY and SHIPSTATION_API_SECRET in .env."},
             {"id": "aftership", "label": "AfterShip", "detail": "US and global tracking. AFTERSHIP_API_KEY in .env, or its export."},
             {"id": "store", "label": "Store addresses", "detail": "Your store's fulfillments and order addresses (Shopify fulfillments, Metabase or the store API): state, city and pincode or ZIP per order."},
         ]}


def _currency(root: Path) -> str:
    try:
        b = json.loads((Path(root) / "brand_brain.json").read_text(encoding="utf-8"))
        return (b.get("identity") or {}).get("currency") or "INR"
    except (OSError, ValueError):
        return "INR"


def _money(v: float, cur: str) -> str:
    sym = {"INR": "₹", "USD": "$", "GBP": "£", "EUR": "€", "AUD": "A$", "CAD": "C$", "SGD": "S$", "AED": "AED "}.get(cur, cur + " ")
    if cur == "INR":
        return sym + f"{v:,.0f}" if abs(v) < 1e5 else sym + (f"{v / 1e5:.1f} lakh" if abs(v) < 1e7 else f"{v / 1e7:.2f} crore")
    return sym + f"{v:,.0f}"


# ------------------------------------------------------------------ feedback: every part a proposal

def proposals(root: Path, d: pd.DataFrame, r: dict, be: float | None, today: date, cfg: dict, k: dict) -> dict:
    cur = r["currency"]
    fin = d[d.status.isin(FINAL)]
    kept_acct = _kept_share(fin)
    meta = _meta_window(root)
    months = max(1.0, (pd.to_datetime(r["summary"]["to"]) - pd.to_datetime(r["summary"]["from"])).days / 30.4) \
        if r["summary"]["from"] and r["summary"]["to"] else 1.0
    tickets, why_none = [], None
    if not be:
        why_none = "No break-even ROAS yet (run the history review), so no exclusion is proposed."
    elif not meta["roas"]:
        why_none = "No Meta ROAS in the warehouse yet, so no exclusion is proposed."
    else:
        i = 0
        for level, rows in (("state", r["by"]["state"]), ("postal_prefix", r["by"]["postal_prefix"])):
            for row in rows:
                if row["flag"] != "high":
                    continue
                g = fin[fin[level].fillna("Unknown").astype(str) == row["key"]]
                fail_lo, _ = wilson(int(g.status.isin(FAILED).sum()), len(g))
                kept_hi = _kept_share(g, optimistic=fail_lo)     # the kindest reading of the data
                reg = meta["regions"].get(_norm(row["key"])) if level == "state" else None
                base = (reg["value"] / reg["spend"]) if reg and reg["spend"] > 0 and reg["value"] > 0 else meta["roas"]
                adj = base * kept_hi / kept_acct if kept_acct else None
                row["adjusted_roas"], row["roas_basis"] = adj, ("Meta's ROAS for this state" if reg and reg["value"] else "the account's ROAS")
                if adj is None or adj >= be:
                    continue
                i += 1
                kind = "exclude" if adj < 0.8 * be else "bid_down"
                excess = max(0.0, row["rate"] - r["account_rate"]) * row["orders"]
                avg = float(g[g.status.isin(FAILED)].lost_money.mean()) if g.status.isin(FAILED).any() else 0.0
                stake = round(excess * avg / months, 0)
                tickets.append(location_ticket(today, i, level, row, adj, be, kind, stake, r, cur, base_label=row["roas_basis"]))
    capi = capi_summary(root, d, cfg, k, same_window=r.get("days") == cfg["days"])
    store = cod_off(d, r, cfg, k, cur)
    areas = [x for x in r["by"]["postal_prefix"] if x["flag"] == "high"]
    audience = {"postal_prefixes": [x["key"] for x in areas][:50],
                "text": (f"An exclusion list of {len(areas)} high-{r['lead_label'].split()[0]} postcode area(s): "
                         + ", ".join(x["key"] for x in areas[:12]) + (" ..." if len(areas) > 12 else "")
                         + ". In Ads Manager: the ad set's Locations > Exclude, paste the postcodes (where Meta supports "
                           "postcodes for that country), or a customer list of past RTO buyers hashed by Meta. The agent "
                           "only describes this list; it never uploads it.") if areas else
                        "No postcode area has enough orders and a clearly higher rate than the account, so there is no list to exclude."}
    return {"meta": {"tickets": tickets, "why_none": why_none, "breakeven_roas": be, "account_roas": meta["roas"]},
            "capi": capi, "audience": audience, "store": store}


def _kept_share(g: pd.DataFrame, optimistic: float | None = None) -> float:
    """Share of order value kept (not RTO, returned, charged back or lost). optimistic: use this failure share instead."""
    if not len(g):
        return 1.0
    if optimistic is not None:
        return 1.0 - optimistic
    v = pd.to_numeric(g.revenue, errors="coerce")
    if v.notna().sum() and v.fillna(0).sum() > 0:
        return float(v[~g.status.isin(FAILED)].fillna(0).sum() / v.fillna(0).sum())
    return float(1 - g.status.isin(FAILED).mean())


def location_ticket(today: date, i: int, level: str, row: dict, adj: float, be: float, kind: str, stake: float, r: dict,
                    cur: str, base_label: str) -> dict:
    where = row["label"] if level == "state" else f"Postcode area {row['key']}xxx"
    lead = r["lead_label"].split()[0]
    verb = "Exclude" if kind == "exclude" else "Bid down on"
    return {
        "ticket_id": f"T-{today}-{TICKET_PREFIX}{i:02d}", "level": "account", "entity_id": "account",
        "entity_name": where, "action": "exclude_locations", "kind": kind,
        "locations": [{"type": "region" if level == "state" else "postal_prefix", "value": row["key"]}],
        "evidence": {"margin_mode": r.get("margin_mode") or "ROAS_MER_FALLBACK",
                     "provenance": {"shipments": "real", "meta": "real"}, "orders": row["orders"],
                     "rate": round(row["rate"], 4), "ci_low": round(row["ci_low"] or 0, 4), "account_rate": round(r["account_rate"], 4),
                     "adjusted_roas": round(adj, 2), "breakeven_roas": round(be, 2), "roas_basis": base_label,
                     "money_lost": row["money_lost"]},
        "gp_at_stake_per_month": stake,
        "why": (f"{where}: {lead} {row['rate']:.0%} on {row['orders']} finished orders (95% range {row['ci_low']:.0%} to "
                f"{row['ci_high']:.0%}) against {r['account_rate']:.0%} for the account; {_money(row['money_lost'], cur)} lost. "
                f"After those losses its ROAS works out near {adj:.1f} (from {base_label}), under break-even {be:.1f}."),
        "change_text": f"{verb} {where} in Meta location targeting",
        "undo_text": "Undo removes the exclusion (or puts the bid back).",
        "rollback_trigger": "If sales from the rest of the account drop, or the area's delivery improves, include it again.",
        "confidence": "medium" if row["orders"] >= 2 * r["min_orders"] else "low",
        "override_allowed": True, "owner_only": True,
    }


def capi_rates(root: Path, account_rate: float | None = None, d: pd.DataFrame | None = None) -> dict | None:
    """COD return-to-origin rate per postcode area for the profit value sent to Meta, only for areas with at least
    min_orders finished COD orders. Each rate is pulled toward the account rate by min_orders orders of weight
    ((rto + m x account) / (n + m)), so a small area moves only part of the way to its own rate. d: the shipping
    frame for the settings window when the caller already has it."""
    if d is None:
        d = frame(root, settings(root)["days"])
    if d is None or d.empty:
        return None
    m = settings(root)["min_orders"]
    cod = d[(d.payment_mode == "cod") & d.status.isin(FINAL) & d.postal_prefix.notna()]
    if cod.empty:
        return None
    acct = account_rate if account_rate is not None else float((cod.status == "rto").mean())
    rates = {}
    for pre, g in cod.groupby("postal_prefix"):
        n = len(g)
        if n < m:
            continue
        rates[str(pre)] = round(float(((g.status == "rto").sum() + m * acct) / (n + m)), 4)
    return {"len": 3, "rates": rates, "min_orders": m, "account_rate": acct, "orders": int(len(cod))} if rates else None


def capi_summary(root: Path, d: pd.DataFrame, cfg: dict, k: dict, same_window: bool = False) -> dict:
    if not k["state"]["cod_rto"]:
        return {"on": False, "text": "COD returns-to-origin are switched off for this brand, so the profit value sent to "
                                     "Meta carries no RTO cost, by region or otherwise."}
    rates = capi_rates(root, k["cod_rto_assumed"], d if same_window else None)
    if not rates:
        return {"on": False, "text": f"No postcode area has {cfg['min_orders']} finished COD orders yet, so every order's "
                                     f"profit value uses the account RTO rate ({k['cod_rto_assumed']:.0%})."}
    hi = sorted(rates["rates"].items(), key=lambda x: -x[1])[:5]
    return {"on": True, "areas": len(rates["rates"]), "account_rate": rates["account_rate"], "top": [{"area": a, "rate": v} for a, v in hi],
            "text": (f"The profit value sent to Meta now uses each order's own postcode-area RTO rate for {len(rates['rates'])} "
                     f"area(s) with {cfg['min_orders']}+ finished COD orders (highest: "
                     + ", ".join(f"{a}xxx {v:.0%}" for a, v in hi) + f"); every other order uses the account rate "
                     f"{rates['account_rate']:.0%}. Rebuild the worker config (python -m core.capi config) to send it.")}


def cod_off(d: pd.DataFrame, r: dict, cfg: dict, k: dict, cur: str) -> dict:
    """Pincodes (full codes) with enough COD orders and an RTO rate clearly above the account's COD rate."""
    cod = d[(d.payment_mode == "cod") & d.status.isin(FINAL) & d.postal.astype(str).str.strip().ne("")]
    if cod.empty:
        return {"rows": [], "csv": "", "text": "No cash-on-delivery orders in the shipping data, so there is nothing to switch off."}
    acct = float((cod.status == "rto").mean())
    rows = []
    for pin, g in cod.groupby("postal"):
        n, x = len(g), int((g.status == "rto").sum())
        lo, hi = wilson(x, n)
        if n >= cfg["min_pincode_orders"] and lo is not None and lo > acct:
            rows.append({"pincode": str(pin), "city": g.city.dropna().iloc[0] if g.city.notna().any() else "",
                         "state": g.state.dropna().iloc[0] if g.state.notna().any() else "", "cod_orders": n, "rto": x,
                         "rto_rate": round(x / n, 4), "ci_low": round(lo, 4), "money_lost": round(float(g.lost_money.sum()), 2)})
    rows.sort(key=lambda x: (-x["ci_low"], -x["cod_orders"]))
    buf = io.StringIO()
    if rows:
        from core.common import render_safe_csv
        headers = list(rows[0].keys())
        buf.write(render_safe_csv(headers, [[r[h] for h in headers] for r in rows]))
    text = (f"Switch off cash on delivery (or ask for prepaid) on {len(rows)} pincode(s) where COD orders come back far more "
            f"than the {acct:.0%} average: " + ", ".join(f"{x['pincode']} ({x['rto_rate']:.0%} of {x['cod_orders']})" for x in rows[:6])
            + (" ..." if len(rows) > 6 else "") + ". The list is a CSV for your store or courier settings "
            "(Shopify COD rules app, Shiprocket or the checkout's pincode blocklist). Nothing changes until you do it."
            if rows else f"No pincode has {cfg['min_pincode_orders']}+ COD orders with an RTO rate clearly above {acct:.0%}.")
    return {"rows": rows[:200], "csv": buf.getvalue(), "text": text, "account_cod_rto_rate": acct,
            "min_orders": cfg["min_pincode_orders"]}


def digest(r: dict) -> list[str]:
    """A few lines for the media buyers: where the lead failure is highest and which campaigns send orders there."""
    if not r.get("connected"):
        return []
    cur, lead = r["currency"], r["lead_label"].split()[0]
    out = []
    tops = [x for x in r["by"]["state"] if x["flag"] == "high"][:2] or [x for x in r["by"]["postal_prefix"] if x["flag"] == "high"][:2]
    for x in tops:
        base = x["cod_orders"] if lead == "RTO" and x["cod_orders"] else x["orders"]
        rate = x["cod_rto_rate"] if lead == "RTO" and x["cod_orders"] else x["rate"]
        word = "COD orders" if lead == "RTO" and x["cod_orders"] else "orders"
        line = f"{lead} is highest in {x['label']}: {rate:.0%} on {base} {word}, {_money(x['money_lost'], cur)} lost"
        c = next((c for c in r.get("campaign_into_flagged") or []), None)
        if c and x is tops[0]:
            line += f"; campaign '{c['campaign']}' sends {c['share']:.0%} of its orders to the flagged areas"
        out.append(line + ".")
    tk = (r.get("proposals") or {}).get("meta", {}).get("tickets") or []
    if tk:
        out.append(f"{len(tk)} location change(s) proposed for your yes (Actions): " + "; ".join(t["change_text"] for t in tk[:3]) + ".")
    st = (r.get("proposals") or {}).get("store", {}).get("rows") or []
    if st:
        out.append(f"Store: switch off COD on {len(st)} pincode(s) (outputs/shipping/cod_off_pincodes.csv).")
    return out


def write_outputs(root: Path, r: dict) -> dict:
    """outputs/shipping/: the analysis (shipping.json) and the store's COD-off list (cod_off_pincodes.csv)."""
    out = Path(root) / "outputs" / "shipping"
    out.mkdir(parents=True, exist_ok=True)
    slim = {k: v for k, v in r.items() if k != "proposals"}
    slim["proposals"] = {k: ({kk: vv for kk, vv in v.items() if kk != "csv"} if isinstance(v, dict) else v)
                         for k, v in (r.get("proposals") or {}).items()}
    (out / "shipping.json").write_text(json.dumps(slim, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
    csv_text = ((r.get("proposals") or {}).get("store") or {}).get("csv") or ""
    p = out / "cod_off_pincodes.csv"
    if csv_text:
        p.write_text(csv_text, encoding="utf-8")
    elif p.exists():
        p.unlink()
    return {"json": str(out / "shipping.json"), "cod_off_csv": str(p) if csv_text else None}


def for_daily_run(root: Path, today: date, be: float | None) -> dict:
    """The daily run's shipping step: the digest, the proposal tickets, the store list. {} without shipping data."""
    r = analyse(root, today=today, breakeven=be)
    if not r.get("connected"):
        return {}
    files = write_outputs(root, r)
    return {"say": r["say"], "tickets": r["proposals"]["meta"]["tickets"], "store": r["proposals"]["store"]["text"],
            "capi": r["proposals"]["capi"]["text"], "files": files,
            "flags": [x["label"] for x in r["by"]["state"] + r["by"]["postal_prefix"] if x["flag"] == "high"][:10]}


__all__ = ["clean", "frame", "analyse", "wilson", "capi_rates", "for_daily_run", "digest", "source", "EMPTY", "CONTRACT"]
