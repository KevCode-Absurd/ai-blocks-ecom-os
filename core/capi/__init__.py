"""Profit events for Meta (Phase 6): the reference maths, the worker's cost config, and the send rules.

Each paid order becomes up to two custom events in the brand's Meta dataset, beside the store's own `Purchase`
event, which is never touched (rules.md R14):

    AIB_GrossProfit              value = the order's gross profit after product cost, shipping, packaging,
                                 gateway fee (prepaid), and the losses after the sale the brand has switched on
                                 (core/engine/post_purchase.py): expected return-to-origin cost (cash on delivery;
                                 the order's own postcode-area rate when shipping data exists, else the account rate),
                                 expected returns (the brand's refund rate x the order's product profit + pickup +
                                 any restock write-off), expected chargebacks (prepaid) and refunds where the item is kept
    AIB_GrossProfit_NewCustomer  the same, only for a customer's first order

event_id = aib_gp_{order_id} (and aib_gpnc_{order_id}), so a webhook that fires three times is one event in Meta.

Margin tier per order (the worst of its lines):
    POAS_EXACT          every line has a SKU cost (re-costed to this week's input price when the brand has a cost index)
    POAS_ESTIMATED      some line falls back to its category margin, or the brand default margin
    ROAS_MER_FALLBACK   a line has neither: no profit event is sent; the order is logged and skipped

The Cloudflare worker in workers/profit-capi-worker/ runs the same maths in JavaScript on live webhooks;
tests/fixtures shared by both sides keep them equal to the paisa. This module also runs the maths on a brand's
order export (dry run), for stores without webhooks and for checking a config before it goes live.

    python -m core.capi config  clients/<brand>                 # write clients/<brand>/capi/worker_config.json
    python -m core.capi dry-run clients/<brand> [--days 7]      # payloads for recent orders, nothing sent
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

EVENT_GP = "AIB_GrossProfit"
EVENT_GP_NEW = "AIB_GrossProfit_NewCustomer"
TIERS = ("POAS_EXACT", "POAS_ESTIMATED", "ROAS_MER_FALLBACK")
ACTION_SOURCES = ("website", "phone_call", "business_messaging", "physical_store", "system_generated")
MAX_EVENT_AGE_DAYS = 7          # Meta refuses website events older than 7 days
UNCONFIRMED = {"pending", "cancelled", "canceled", "refunded", "failed", "abandoned"}   # no profit event until confirmed
COD = re.compile(r"cash.?on.?delivery|\bcod\b", re.I)


# ---- config the worker reads -------------------------------------------------------------------------------------
def build_config(root: str | Path) -> dict:
    """Everything the worker needs to price an order, from the brand's own files. No secrets, no customer data."""
    import csv

    import yaml

    root = Path(root)
    brain = json.loads((root / "brand_brain.json").read_text(encoding="utf-8")) if (root / "brand_brain.json").exists() else {}
    eco = brain.get("economics") or {}
    from core.engine import post_purchase as pp
    ca = pp.from_csv(root / "inputs/cost_assumptions.csv")   # latest value per key (dated edits: the newest wins)
    on = pp.state(ca)

    def num(k, d=0.0):
        try:
            return float(ca.get(k, d))
        except (TypeError, ValueError):
            return d

    shipping = num("shipping_per_order", eco.get("flat_fulfillment_cost") or 0)
    cfg = {
        "version": 1,
        "currency": (brain.get("identity") or {}).get("currency") or brain.get("currency") or "INR",
        "tax_pct": num("tax_pct_included_in_price") / 100,
        "shipping": shipping, "packaging": num("packaging_per_order"),
        "gateway_pct": num("gateway_fee_pct_prepaid", eco.get("payment_gateway_fee_pct") or 0) / 100,
        "rto_rate_of_cod": num("rto_rate_of_cod_pct", eco.get("cod_rto_pct") or 0) / 100 if on["cod_rto"] else 0.0,
        "rto_cost": num("rto_cost_per_rto_order") if on["cod_rto"] else 0.0,
        "return_rate": None, "reverse_shipping": num("reverse_shipping_per_return") if on["returns"] else 0.0,
        "restock_loss_pct": num("restock_loss_pct") / 100 if on["returns"] else 0.0,
        "chargeback_rate": num("chargeback_rate_pct_prepaid") / 100 if on["chargebacks"] else 0.0,
        "chargeback_fee": num("chargeback_fee") if on["chargebacks"] else 0.0,
        "chargeback_goods_lost": pp.truthy(ca.get("chargeback_goods_lost"), True),
        "refund_no_return_rate": num("refund_no_return_rate_pct") / 100 if on["refunds_no_return"] else 0.0,
        "rto_by_region": None, "losses": [k for k, v in on.items() if v],
        "category_margins": [], "default_margin": None, "sku_costs": {}, "derive": {}, "overrides": [],
        "action_sources": ["website"], "default_country_code": "",
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "costs_priced_for": None,
    }
    ident = brain.get("identity") or {}
    cc = {"INR": "91", "USD": "1", "GBP": "44", "AED": "971", "AUD": "61", "SGD": "65", "CAD": "1", "EUR": ""}
    cfg["default_country_code"] = ident.get("phone_country_code") or ("91" if str(ident.get("market", "")).startswith("india")
                                                                       else cc.get(cfg["currency"], ""))
    cfg["store_domain"] = ident.get("store_domain") or ""
    # expected returns: an order is priced when it is paid, before any return, so the share of sales refunded over the
    # last 12 months (or the owner's return_rate_pct) is taken off as product profit that will come back
    sm = root / "inputs/store_monthly.csv"
    if not on["returns"]:
        pass
    elif "return_rate_pct" in ca:
        cfg["return_rate"] = num("return_rate_pct") / 100
    elif sm.exists():
        import pandas as pd
        m = pd.read_csv(sm).tail(12)
        if {"refunds", "sales"} <= set(m.columns) and m.sales.sum() > 0:
            base = float(m.sales.sum())
            ol = root / "inputs/order_lines.csv"
            if ol.exists():   # refunds come only from confirmed orders, so divide by confirmed sales, not by orders never confirmed
                lines = pd.read_csv(ol, usecols=["order_ts", "price", "status"], parse_dates=["order_ts"])
                lines = lines[lines.order_ts.dt.strftime("%Y-%m").isin(set(m.month.astype(str)))]
                conf = lines[~lines.status.astype(str).str.lower().isin(UNCONFIRMED)].price.sum()
                base = float(conf) if conf > 0 else base
            cfg["return_rate"] = round(float(m.refunds.sum()) / base, 4)
    cfg["return_rate"] = cfg["return_rate"] or 0.0
    if on["cod_rto"]:   # region-aware RTO: each order's pincode / ZIP area rate, when the brand has shipping data
        try:
            from core.engine import shipping
            cfg["rto_by_region"] = shipping.capi_rates(root, cfg["rto_rate_of_cod"])
        except Exception:
            cfg["rto_by_region"] = None
    # category margins: brand brain {"Gold/Chain": 17.3, "*/*": 19.2, "default": 19.2} or inputs/category_margins.csv
    cm = eco.get("category_margins_pct") or {}
    for k, v in cm.items():
        if k == "default":
            cfg["default_margin"] = float(v) / 100
        elif "/" in k:
            g, t = k.split("/", 1)
            cfg["category_margins"].append([g, t, float(v) / 100])
    if not cm and (root / "inputs/category_margins.csv").exists():
        for r in csv.DictReader(open(root / "inputs/category_margins.csv", encoding="utf-8")):
            g = r.get("product_group") or r.get("metal") or "*"
            cfg["category_margins"].append([g, r.get("product_type") or "*", float(r["gross_margin_pct"]) / 100])
    if cfg["default_margin"] is None:
        star = [m for g, t, m in cfg["category_margins"] if g == "*" and t == "*"]
        cfg["default_margin"] = star[0] if star else None
    # SKU costs, re-costed to the latest week of the brand's cost index (gold, cotton...) when it has one
    if (root / "inputs/sku_cogs.csv").exists():
        import pandas as pd
        s = pd.read_csv(root / "inputs/sku_cogs.csv", dtype={"sku": str})
        s = s[pd.to_numeric(s.unit_cogs, errors="coerce").gt(0)].copy()
        s["unit_cogs"] = s.unit_cogs.astype(float)
        from core.engine.cost_index import CostIndex
        ci = CostIndex.load(root)
        if ci is not None and len(s):
            latest = ci.weekly.index.max()
            s["order_ts"] = latest
            for c in ("product_group", "product_type"):
                s[c] = s[c].fillna("") if c in s else ""
            f, _ = ci.factor(s)
            s["unit_cogs"] = s.unit_cogs * f
            cfg["costs_priced_for"] = latest.date().isoformat()
        cfg["sku_costs"] = {str(k).strip().upper(): round(float(v), 2) for k, v in zip(s.sku, s.unit_cogs)}
    # how to tell a product's group and type from its title, for lines with no SKU cost
    mp = root / "inputs/store_mapping.yaml"
    if mp.exists():
        m = yaml.safe_load(mp.read_text(encoding="utf-8")) or {}
        for std in ("product_group", "product_type"):
            r = (m.get("derive") or {}).get(std)
            if r:
                cfg["derive"][std] = {"default": r.get("default", ""), "unless": r.get("unless"),
                                      "rules": [[v, rx] for v, rx in r.get("rules") or []]}
        cfg["overrides"] = [o for o in (m.get("overrides") or []) if o.get("field") in ("product_group", "product_type")]
    return cfg


# ---- pricing one order ------------------------------------------------------------------------------------------
def _derive(title: str, cfg: dict) -> tuple[str, str]:
    text = (title or "").lower()
    out = {}
    for std in ("product_group", "product_type"):
        r = cfg.get("derive", {}).get(std)
        if not r:
            out[std] = "*"
            continue
        val = r.get("default", "")
        blocked = bool(r.get("unless")) and re.search(r["unless"], text) is not None
        if not blocked:
            for v, rx in r["rules"]:
                if re.search(rx, text):
                    val = v
                    break
        out[std] = val
    for ov in cfg.get("overrides") or []:
        f = ov["field"]
        ok = all(re.search(rx, (text if col == "product_name" else str(out.get(col, "")).lower())) for col, rx in ov["when"].items())
        if ok and out.get(f) in ov["map"]:
            out[f] = ov["map"][out[f]]
    return out["product_group"], out["product_type"]


def _margin(group: str, ptype: str, cfg: dict) -> float | None:
    best, score = None, -1
    for g, t, m in cfg.get("category_margins") or []:
        if g not in ("*", group) or t not in ("*", ptype):
            continue
        s = (g != "*") * 2 + (t != "*")
        if s > score:
            best, score = m, s
    return best if best is not None else cfg.get("default_margin")


def r2(x: float) -> float:
    """Round half away from zero to 2 places, the same in Python and JavaScript."""
    return math.copysign(math.floor(abs(x) * 100 + 0.5) / 100, x)


def order_profit(order: dict, cfg: dict) -> dict:
    """Gross profit of one normalised order (see workers/profit-capi-worker/README.md for the shape)."""
    tax = cfg.get("tax_pct", 0.0)
    lines, product_gp, revenue, worst = [], 0.0, 0.0, 0
    for ln in order.get("lines") or []:
        qty = float(ln.get("quantity") or 1)
        gross = float(ln.get("price") or 0)                      # what the customer paid for the line, tax included
        net = gross / (1 + tax)
        sku = str(ln.get("sku") or "").strip().upper()
        cost = (cfg.get("sku_costs") or {}).get(sku)
        if cost is not None:
            gp, tier, basis = net - cost * qty, 0, "sku_cost"
        else:
            g, t = _derive(ln.get("title") or "", cfg)
            m = _margin(g, t, cfg)
            if m is None:
                gp, tier, basis = 0.0, 2, "no_cost"
            else:
                gp, tier, basis = net * m, 1, f"margin {g}/{t}"
        revenue += gross
        product_gp += gp
        worst = max(worst, tier)
        lines.append({"sku": sku, "quantity": qty, "price": r2(gross), "product_gp": r2(gp), "basis": basis})
    cod = order.get("payment") == "cod"
    gateway = 0.0 if cod else revenue * cfg.get("gateway_pct", 0.0)
    rto_rate, rto_basis = region_rto_rate(order, cfg) if cod else (0.0, None)
    rto = rto_rate * cfg.get("rto_cost", 0.0) if cod else 0.0
    rr = cfg.get("return_rate", 0.0)
    net = revenue / (1 + tax)
    restock = (cfg.get("restock_loss_pct") or 0.0) * (net - product_gp)
    returns = rr * (product_gp + cfg.get("reverse_shipping", 0.0) + restock) if product_gp > 0 else 0.0
    cbr = 0.0 if cod else (cfg.get("chargeback_rate") or 0.0)
    chargeback = cbr * ((cfg.get("chargeback_fee") or 0.0) + (net if cfg.get("chargeback_goods_lost", True) else product_gp))
    kept = (cfg.get("refund_no_return_rate") or 0.0) * net
    ship_in = float(order.get("shipping_charged") or 0) / (1 + tax)
    gp = product_gp + ship_in - cfg.get("shipping", 0.0) - cfg.get("packaging", 0.0) - gateway - rto - returns - chargeback - kept
    out = {"order_id": str(order["order_id"]), "revenue": r2(revenue), "product_gp": r2(product_gp),
           "shipping_packaging": r2(cfg.get("shipping", 0.0) + cfg.get("packaging", 0.0)), "gateway_fee": r2(gateway),
           "expected_rto": r2(rto), "expected_returns": r2(returns), "gross_profit": r2(gp), "margin_tier": TIERS[worst] if lines else TIERS[2], "lines": lines}
    if chargeback or kept:
        out["expected_chargeback"], out["expected_refund_kept"] = r2(chargeback), r2(kept)
    if rto_basis:
        out["rto_basis"] = rto_basis
    return out


def postal_prefix(code, n: int = 3) -> str | None:
    """The area part of a postcode: the first n digits of an Indian pincode or a US ZIP (ZIP3); for letter postcodes
    (UK, Canada) the first n letters and digits. None when there is no code."""
    s = re.sub(r"[^0-9A-Za-z]", "", str(code or "")).upper()
    if not s or s in ("NAN", "NONE"):
        return None
    return s[:n] if len(s) >= n else None


def region_rto_rate(order: dict, cfg: dict) -> tuple[float, str | None]:
    """The COD return-to-origin rate for this order: its postcode area's rate when the brand's shipping data has
    enough orders there (cfg.rto_by_region, built by core/engine/shipping.capi_rates), else the account rate."""
    acct = cfg.get("rto_rate_of_cod", 0.0)
    reg = cfg.get("rto_by_region") or {}
    rates = reg.get("rates") or {}
    if not rates or not cfg.get("rto_cost"):
        return acct, None
    pre = postal_prefix((order.get("customer") or {}).get("zip"), int(reg.get("len") or 3))
    if pre and pre in rates:
        return float(rates[pre]), f"region {pre}"
    return acct, "account"


# ---- customer data: normalised then SHA-256, as Meta asks -------------------------------------------------------
def sha(v: str) -> str:
    return hashlib.sha256(v.encode("utf-8")).hexdigest()


def norm_user(c: dict, default_cc: str = "") -> dict:
    """Meta's normalisation rules; returns plain normalised strings (hashed by user_data())."""
    out = {}
    if c.get("email"):
        out["em"] = str(c["email"]).strip().lower()
    if c.get("phone"):
        d = re.sub(r"\D", "", str(c["phone"]))
        d = d.lstrip("0")
        if default_cc and len(d) <= 10:
            d = default_cc + d
        out["ph"] = d
    for k, src in (("fn", "first_name"), ("ln", "last_name")):
        if c.get(src):
            out[k] = re.sub(r"[^\w]", "", str(c[src]).strip().lower())
    if c.get("city"):
        out["ct"] = re.sub(r"[^a-z]", "", str(c["city"]).lower())
    if c.get("state"):
        out["st"] = re.sub(r"[^a-z]", "", str(c["state"]).lower())
    if c.get("zip"):
        out["zp"] = re.sub(r"\s", "", str(c["zip"]).lower())
    if c.get("country"):
        out["country"] = str(c["country"]).strip().lower()[:2]
    if c.get("id"):
        out["external_id"] = str(c["id"]).strip()
    return out


def user_data(order: dict, default_cc: str = "") -> dict:
    u = {k: [sha(v)] for k, v in norm_user(order.get("customer") or {}, default_cc).items() if v}
    cl = order.get("client") or {}
    for k, src in (("client_ip_address", "ip"), ("client_user_agent", "user_agent"), ("fbp", "fbp"), ("fbc", "fbc")):
        if cl.get(src):
            u[k] = str(cl[src])                                   # Meta wants these unhashed
    return u


def build_events(order: dict, cfg: dict, now: float | None = None) -> dict:
    """{events: [...], profit: {...}, skipped: reason or None}. Never a Purchase event."""
    p = order_profit(order, cfg)
    if p["margin_tier"] == "ROAS_MER_FALLBACK":
        return {"events": [], "profit": p, "skipped": "no_cost_data"}
    t = int(datetime.fromisoformat(str(order["created_at"]).replace("Z", "+00:00")).timestamp())
    now = now if now is not None else datetime.now(timezone.utc).timestamp()
    if now - t > MAX_EVENT_AGE_DAYS * 86400:
        return {"events": [], "profit": p, "skipped": "older_than_7_days"}
    src = order.get("action_source") or "website"
    if src not in ACTION_SOURCES or src not in (cfg.get("action_sources") or ["website"]):
        return {"events": [], "profit": p, "skipped": "source_not_enabled"}
    custom = {"value": max(p["gross_profit"], 0.0), "currency": order.get("currency") or cfg.get("currency", "INR"), "order_id": p["order_id"],
              "gross_profit": p["gross_profit"], "revenue": p["revenue"], "margin_tier": p["margin_tier"],
              "num_items": int(sum(ln["quantity"] for ln in p["lines"])),
              "content_ids": [ln["sku"] for ln in p["lines"] if ln["sku"]]}
    base = {"event_time": t, "action_source": src, "user_data": user_data(order, cfg.get("default_country_code", "")),
            "custom_data": custom}
    if src == "website" and order.get("source_url"):
        base["event_source_url"] = order["source_url"]
    events = [{"event_name": EVENT_GP, "event_id": f"aib_gp_{p['order_id']}", **base}]
    if order.get("customer_order_index") == 1:
        events.append({"event_name": EVENT_GP_NEW, "event_id": f"aib_gpnc_{p['order_id']}", **base})
    return {"events": events, "profit": p, "skipped": None}


# ---- dry run on a brand's order export ----------------------------------------------------------------------------
def orders_from_lines(root: str | Path, days: int = 7) -> list[dict]:
    """Normalised orders from inputs/order_lines.csv (hashed customer ids only: no email or phone here)."""
    import numpy as np
    import pandas as pd
    p = Path(root) / "inputs/order_lines.csv"
    # one read of the columns used (a large store's file is hundreds of MB); a missing key column still raises
    head = list(pd.read_csv(p, nrows=0).columns)
    used = ["order_id", "order_ts", "status", "payment_mode", "sku", "product_name", "quantity", "price", "customer_id"]
    cols = [c for c in head if c in used] + [c for c in ("order_id", "customer_id", "order_ts") if c not in head]
    every = pd.read_csv(p, usecols=cols, parse_dates=["order_ts"], dtype={"sku": str, "order_id": str})
    d = every[every.order_ts > every.order_ts.max() - pd.Timedelta(days=days)]
    d = d[~d.status.astype(str).str.lower().isin(UNCONFIRMED)]
    first = every[["order_id", "customer_id", "order_ts"]].sort_values("order_ts")
    del every
    idx = first.drop_duplicates("order_id").assign(n=lambda x: x.groupby("customer_id").cumcount() + 1).set_index("order_id").n
    del first
    # one pass over the lines, order by order in order_id order (as groupby gives them), lines in file order
    codes, keys = pd.factorize(d.order_id, sort=True)
    pos = np.argsort(codes, kind="stable")
    pos = pos[codes[pos] >= 0]
    starts = np.flatnonzero(np.r_[True, codes[pos][1:] != codes[pos][:-1]]) if len(pos) else np.array([], dtype=int)
    sku, title, qty, price = (d[c].tolist() for c in ("sku", "product_name", "quantity", "price"))
    out = []
    for s, e in zip(starts, [*starts[1:], len(pos)]):
        rows = pos[s:e]
        i = rows[0]
        oid = keys[codes[i]]
        pm = str(d.payment_mode.iloc[i] or "")
        cid = d.customer_id.iloc[i]
        out.append({"order_id": oid, "created_at": d.order_ts.iloc[i].strftime("%Y-%m-%dT%H:%M:%S+05:30"),
                    "payment": "cod" if COD.search(pm) else "prepaid",
                    "lines": [{"sku": sku[r], "title": title[r], "quantity": qty[r], "price": price[r]} for r in rows],
                    "customer": {"id": cid} if pd.notna(cid) else {},
                    # a row with no customer id has no order index (NaN): not known to be a first order
                    "customer_order_index": int(idx.get(oid)) if pd.notna(idx.get(oid)) and idx.get(oid) else None})
    return out
