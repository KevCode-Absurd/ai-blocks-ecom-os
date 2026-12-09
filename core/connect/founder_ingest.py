"""Founder mode landers: raw store and courier pulls -> the brand's landing files. Generic, read-only, no PII.

    python -m core.connect.founder_ingest clients/<brand>
            lands inputs/source/shopify_orders.json and inputs/source/shiprocket_pull.json (the defaults)
    python -m core.connect.founder_ingest clients/<brand> --shopify-json P --shiprocket-json P --bom-csv P
    python -m core.connect.founder_ingest clients/<brand> --passbook P
            also lands a Shiprocket wallet passbook + COD remittances file (the compact .txt export or the raw JSON
            {"passbook": [...], "remittances": [...]}). Without the flag: the pull's own passbook, else the newest
            inputs/source/shiprocket_passbook*.(txt|json).
    python -m core.connect.founder_ingest clients/<brand> --browser-js [--since D] [--until D]
            prints the script an AI runs in the owner's signed-in Shiprocket tab (app.shiprocket.in). It starts the
            pull and returns at once; read window.__aibShiprocket until done is true, save .payload to
            inputs/source/shiprocket_pull.json and land it with this command. The payload carries orders, shipments,
            the wallet passbook and the COD remittances (no names, no UTR numbers).

Inputs
    Shopify orders (GraphQL Admin shape, from the Claude Shopify connector): {"orders": [{name, createdAt, cancelledAt,
    test, displayFinancialStatus, displayFulfillmentStatus, paymentGatewayNames, totalPriceSet, subtotalPriceSet,
    totalDiscountsSet, totalTaxSet, totalShippingPriceSet, totalRefundedSet, tags, province, zip, owner_test,
    lineItems.nodes[...]}]}. Customer names, emails and addresses are never read; owner_test is computed at pull time.
    Shiprocket pull: {"orders": [...], "shipments": [...]} as returned by the --browser-js script (or an API user).
    BOM sheet export (optional): any CSV with a component, a unit cost and pieces per kit.

Writes (whole files: the pulls are full histories)
    inputs/orders.csv        one row per store order (ORDER_COLUMNS), owner test orders flagged, never names
    inputs/order_lines.csv   the pack's order_lines contract (core.connect.landing.ORDER_COLUMNS) for real,
                             non-cancelled orders; price is what the customer paid (owner discounts from founder.yaml
                             taken off), status from the courier
    inputs/shipments.csv     core.engine.shipping CONTRACT columns plus courier charge columns, one row per order
                             (reshipments such as '1073-C' fold into order 1073 as extra cost)
    inputs/bom.csv           only with --bom-csv
    inputs/shipping_ledger.csv   one row per wallet passbook entry (LEDGER_COLUMNS): what the courier really billed,
                             per order (reshipments such as '1073-C' carry reship=true and fold into order 1073)
    inputs/cod_remittances.csv   one row per COD payout (REMIT_COLUMNS); UTR numbers are never stored

Shiprocket charge semantics (observed): freight_charges on a shipment is a QUOTE: forward freight plus the courier's COD
charge quote for delivered and in-flight COD shipments (it equals applied_weight_amount); for RTO shipments it is
applied - cod (the COD fee reversed). The wallet passbook shows many delivered COD shipments were never billed that COD
fee, so the shipment quote alone never books one: it lands as cod_quote and cod_fee stays 0 until the passbook says
otherwise. charge_weight_amount above applied_weight_amount is a weight-dispute surcharge. RTO return freight is
charged_weight_amount_rto when above 0, else applied_weight_amount_rto, and only when the shipment went RTO.
Where the passbook has rows for an order, they win over the shipment quote (ship_source=ledger). A cancelled shipment
with no AWB costs nothing. Whether the passbook amounts include 18% GST is the founder.yaml setting
gst.shipping_rates_include_gst (the engine reports net income under both readings).

Passbook categories (Shiprocket name -> ledger category; amount = debit - credit):
    Freight Charges -> forward_freight          COD Charge -> cod_fee            COD Charge Reversed -> cod_fee_reversed
    Cancelled -> cancel_credit                  Freight Charge Reversed (AWB re-assigned) -> awb_reassign_reversal
    Forward Excess Weight Charge -> weight_extra_forward (dispute accepted / rejected from the description)
    RTO Excess Weight Charge -> weight_extra_rto      RTO Freight Charge -> rto_freight      anything else: skipped

Never writes to Shopify or Shiprocket.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from core.connect.landing import ORDER_COLUMNS

IST = timezone(timedelta(hours=5, minutes=30))
ORDER_COLUMNS_FOUNDER = ["order_id", "order_name", "created_at", "payment_mode", "gross_total", "subtotal", "discounts",
                         "tax", "shipping_collected", "refunded", "cancelled", "financial_status", "fulfillment_status",
                         "state", "pincode", "products", "units", "owner_test", "excluded_reason", "tags"]
SHIPMENT_EXTRA = ["awb", "zone", "freight_fwd", "cod_fee", "weight_extra", "rto_freight", "delivered_date", "rto_date", "raw_status", "sr_status", "shipments", "rto_shipments", "reshipments",
                  "applied_weight", "charged_weight", "rto_quote", "freight_missing", "cancelled", "owner_test",
                  "cod_quote", "weight_extra_rto", "ship_source"]
LEDGER_COLUMNS = ["date", "order_id", "order_ref", "reship", "awb", "category", "amount", "dispute"]
LEDGER_CATEGORIES = ("forward_freight", "cod_fee", "cod_fee_reversed", "cancel_credit", "awb_reassign_reversal",
                     "weight_extra_forward", "weight_extra_rto", "rto_freight")
REMIT_COLUMNS = ["date", "cod_payable", "deduction", "moved_to_wallet", "reversal", "remitted"]
_COMPACT_CODES = {"F": "forward_freight", "C": "cod_fee", "CR": "cod_fee_reversed", "X": "cancel_credit",
                  "FR": "awb_reassign_reversal", "W": "weight_extra_forward", "RW": "weight_extra_rto", "R": "rto_freight"}
# Keys the browser script keeps from passbook and remittance rows (no UTR, no bank details).
SR_PASSBOOK_KEYS = ["awb_code", "courier_name", "category", "debit", "credit", "created_at", "description",
                    "channel_order_id"]
SR_REMIT_KEYS = ["created_at", "cod_payble", "cod_payable", "deduction_value", "recharge_value", "reversal_value",
                 "remitted_value", "remittance_type"]
BOM_COLUMNS = ["component", "unit", "unit_cost", "pieces_per_kit", "kit_line_cost", "valid_from", "source"]
# Keys the browser script keeps from each Shiprocket record (everything else, names, phones, addresses, emails, stays
# in the page).
SR_ORDER_KEYS = ["sr_order_id", "channel_order_id", "shopify_order_id", "created_at", "channel_created_at", "status",
                 "status_code", "payment_method", "total", "discount", "tax", "shipping_charges_collected", "subtotal",
                 "taxes_included", "customer_state", "customer_pincode", "zone", "is_return", "products", "awb", "courier",
                 "weight", "volumetric_weight", "dimensions", "pickup_date", "shipped_date", "delivered_date",
                 "rto_initiated_date", "rto_delivered_date", "etd", "owner_test"]
SR_CHARGE_KEYS = ["zone", "cod_charges", "applied_weight_amount", "freight_charges", "applied_weight", "charged_weight",
                  "charge_weight_amount", "charged_weight_amount_rto", "applied_weight_amount_rto"]


# ------------------------------------------------------------------ small parsers

def num(v) -> float | None:
    """A money or weight value from Shiprocket or Shopify: '186.24', 47.58 -> float; 'N/A', '-', '', None -> None."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "").replace("₹", "")
    if not s or s.upper() in {"N/A", "NA", "-", "--", "NONE", "NULL"}:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def money(o: dict, key: str) -> float:
    v = o.get(key)
    if isinstance(v, dict):
        v = (v.get("shopMoney") or v.get("presentmentMoney") or {}).get("amount")
    return num(v) or 0.0


def ist_iso(ts: str | None) -> str:
    """A Shopify UTC timestamp as an IST ISO string ('2026-08-24T17:33:39+05:30')."""
    if not ts:
        return ""
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(IST).isoformat(timespec="seconds")


_SR_FORMATS = ("%d %b %Y, %I:%M %p", "%d %b %Y %I:%M %p", "%d %B %Y, %I:%M %p", "%d %B %Y %I:%M %p",
               "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d %b %Y", "%d-%m-%Y %H:%M:%S",
               "%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d-%b-%Y")


def sr_time(v) -> str:
    """A Shiprocket date (IST) as 'YYYY-MM-DDTHH:MM:SS'; '' for none. Handles '1 Dec 2026, 12:19 AM',
    '27th Aug 2026 11:01 PM', '2026-11-30 14:21:00' and the '0000-00-00 00:00:00' placeholder."""
    if v is None:
        return ""
    s = str(v).strip()
    if not s or s.startswith("0000") or s.upper() in {"N/A", "NA", "-"}:
        return ""
    s = re.sub(r"(\d{1,2})(st|nd|rd|th)\b", r"\1", s)
    for f in _SR_FORMATS:
        try:
            return datetime.strptime(s, f).isoformat(timespec="seconds")
        except ValueError:
            continue
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is not None:
            d = d.astimezone(IST).replace(tzinfo=None)
        return d.isoformat(timespec="seconds")
    except ValueError:
        return ""


def payment_mode(gateways) -> str:
    names = " ".join(gateways or []) if isinstance(gateways, (list, tuple)) else str(gateways or "")
    s = names.lower()
    if not s.strip():
        return ""
    return "cod" if re.search(r"\bcod\b|cash.?on.?delivery|postpaid", s) else "prepaid"


def _b(v) -> str:
    return "true" if v else "false"


def _f(v) -> str:
    return "" if v is None else f"{round(float(v), 2):.2f}"


def _write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: ("" if r.get(c) is None else r.get(c)) for c in columns})
    tmp.replace(path)


def _settings(root: Path) -> dict:
    from core.engine.founder import load_settings
    return load_settings(root)


def _costing(root: Path, settings: dict):
    from core.engine.founder import Costing
    try:
        return Costing.load(root, settings)
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ Shopify

def _lines(o: dict) -> list[dict]:
    li = o.get("lineItems") or {}
    nodes = li.get("nodes") if isinstance(li, dict) else li
    if nodes is None and isinstance(li, dict):
        nodes = [e.get("node") for e in li.get("edges") or [] if isinstance(e, dict)]
    return [n for n in (nodes or []) if isinstance(n, dict)]


def _title(line: dict) -> str:
    v = line.get("variant") or {}
    p = v.get("product") if isinstance(v, dict) else None
    return str((p or {}).get("title") or line.get("title") or line.get("name") or "").strip()


def _variant_id(line: dict) -> str:
    v = line.get("variant") or {}
    vid = str(v.get("id") or "") if isinstance(v, dict) else ""
    return vid.rsplit("/", 1)[-1] if vid else ""


def excluded_reason(o: dict, settings: dict) -> str:
    ex = settings.get("exclude") or {}
    names = {str(n).strip().lstrip("#") for n in ex.get("order_names") or []}
    oid = str(o.get("name") or "").strip().lstrip("#")
    if o.get("owner_test"):
        return "owner test order (matched the owner's name at pull time)"
    if oid in names:
        return "owner test order (listed in founder.yaml exclude.order_names)"
    if o.get("test") and ex.get("shopify_test_orders", True):
        return "Shopify test order"
    return ""


def shopify_orders(payload: dict | list, settings: dict, costing=None) -> list[dict]:
    """(orders rows, order line rows) from a Shopify GraphQL orders pull. No names, emails, phones or addresses."""
    orders = payload.get("orders") if isinstance(payload, dict) else payload
    rows = []
    for o in orders or []:
        name = str(o.get("name") or "").strip()
        oid = name.lstrip("#")
        if not oid:
            continue
        mode = payment_mode(o.get("paymentGatewayNames"))
        reason = excluded_reason(o, settings)
        prod, units = [], 0
        for ln in _lines(o):
            q = int(num(ln.get("quantity")) or 0)
            units += q
            label = costing.short_name(ln.get("name"), _title(ln)) if costing else (_title(ln) or ln.get("name") or "")
            prod.append(f"{label} ×{q}")
        rows.append({
            "order_id": oid, "order_name": name, "created_at": ist_iso(o.get("createdAt")), "payment_mode": mode,
            "gross_total": _f(money(o, "totalPriceSet")), "subtotal": _f(money(o, "subtotalPriceSet")),
            "discounts": _f(money(o, "totalDiscountsSet")), "tax": _f(money(o, "totalTaxSet")),
            "shipping_collected": _f(money(o, "totalShippingPriceSet")), "refunded": _f(money(o, "totalRefundedSet")),
            "cancelled": _b(o.get("cancelledAt")), "financial_status": str(o.get("displayFinancialStatus") or "").lower(),
            "fulfillment_status": str(o.get("displayFulfillmentStatus") or "").lower(),
            "state": str(o.get("province") or "").strip(), "pincode": str(o.get("zip") or "").strip(),
            "products": "; ".join(prod), "units": str(units), "owner_test": _b(bool(reason)), "excluded_reason": reason,
            "tags": "|".join(str(t) for t in (o.get("tags") or [])),
        })
    rows.sort(key=lambda r: (r["created_at"], r["order_id"]))
    return rows


def order_lines(payload: dict | list, settings: dict, outcome: dict[str, str] | None = None, costing=None) -> list[dict]:
    """The pack's order_lines contract for real, non-cancelled orders. price = what the customer paid for the line:
    Shopify's line price after its discounts, less the owner's off-store prepaid discount (founder.yaml
    pricing.prepaid_discount_per_order) spread over the order's lines by value. With prepaid_discount_applies_to:
    kit_orders the discount only goes to prepaid orders holding a full kit (decided by the recipe costing)."""
    orders = payload.get("orders") if isinstance(payload, dict) else payload
    outcome = outcome or {}
    pr = settings.get("pricing") or {}
    disc = float(pr.get("prepaid_discount_per_order") or 0)
    kit_only = str(pr.get("prepaid_discount_applies_to") or "") == "kit_orders"
    out = []
    for o in orders or []:
        oid = str(o.get("name") or "").strip().lstrip("#")
        if not oid or o.get("cancelledAt") or excluded_reason(o, settings):
            continue
        mode = payment_mode(o.get("paymentGatewayNames"))
        nodes = _lines(o)
        vals = [max(0.0, money(ln, "originalUnitPriceSet") * (num(ln.get("quantity")) or 0) - money(ln, "totalDiscountSet"))
                for ln in nodes]
        total = sum(vals)
        # Shopify's order total can differ from the sum of lines (order-level discounts, shipping): scale to it.
        order_total = money(o, "totalPriceSet") - money(o, "totalShippingPriceSet")
        scale = (order_total / total) if total > 0 else 0.0
        owner_off = min(disc, order_total) if mode == "prepaid" else 0.0
        if owner_off and kit_only and costing is not None:
            if not costing.price([([ln.get("name"), _title(ln)], num(ln.get("quantity")) or 0) for ln in nodes])["has_kit"]:
                owner_off = 0.0
        st = outcome.get(oid, "in_transit")
        for i, (ln, v) in enumerate(zip(nodes, vals), 1):
            paid = v * scale
            share = (paid / order_total) if order_total > 0 else 0.0
            off = owner_off * share
            q = int(num(ln.get("quantity")) or 0)
            line_price = round(paid - off, 2)
            out.append({
                "order_id": oid, "line_id": str(i), "customer_id": "", "order_ts": ist_iso(o.get("createdAt"))[:19].replace("T", " "),
                "sku": str(ln.get("sku") or _variant_id(ln) or ""), "product_name": str(ln.get("name") or "").strip(),
                "product_group": "", "product_type": _title(ln), "quantity": str(q), "price": f"{line_price:.2f}",
                "discount": f"{round(money(ln, 'originalUnitPriceSet') * q - line_price, 2):.2f}", "payment_mode": mode,
                "status": st, "returned": _b(st == "rto"), "refund": f"{line_price:.2f}" if (st == "rto" and mode == "prepaid") else "0.00",
                "utm_source": "", "utm_medium": "", "utm_campaign": "", "utm_content": "",
            })
    return out


# ------------------------------------------------------------------ Shiprocket

def shipment_charges(ch: dict | None, status: str, awb: str) -> dict:
    """Charges for one Shiprocket shipment, from the shipment record (a quote, not the wallet bill). status is the
    contract status (rto / delivered / ...). Returns {freight_fwd, cod_fee, cod_quote, weight_extra, rto_freight, total,
    missing, rto_quote, applied_weight, charged_weight}. The courier's COD charge inside freight_charges is a quote: it
    lands as cod_quote and is NOT booked (cod_fee 0, total without it); the wallet passbook books the real COD fee."""
    ch = ch or {}
    applied = num(ch.get("applied_weight_amount"))
    fr = num(ch.get("freight_charges"))
    cod = num(ch.get("cod_charges")) or 0.0
    cwa = num(ch.get("charge_weight_amount"))
    is_rto = status == "rto"
    rto_c, rto_a = num(ch.get("charged_weight_amount_rto")), num(ch.get("applied_weight_amount_rto"))
    quote = rto_c if (rto_c or 0) > 0 else (rto_a or 0.0)
    base = {"freight_fwd": 0.0, "cod_fee": 0.0, "cod_quote": cod, "weight_extra": 0.0, "rto_freight": 0.0, "total": 0.0,
            "missing": False, "rto_quote": quote, "applied_weight": num(ch.get("applied_weight")),
            "charged_weight": num(ch.get("charged_weight"))}
    if fr is None and applied is None:
        base["missing"] = True  # not billed yet: the engine estimates it (a cancelled shipment with no AWB costs nothing)
        base["unbilled"] = True
        return base
    fwd_total = fr if fr is not None else (applied - (cod if is_rto else 0.0))
    if applied is not None:
        cod_in = cod if (cod and fwd_total >= applied - 0.01) else 0.0
    else:
        cod_in = 0.0 if is_rto else cod
    cod_in = min(cod_in, fwd_total) if fwd_total > 0 else 0.0
    extra = max(0.0, cwa - applied) if (cwa is not None and applied is not None) else 0.0
    rto = quote if is_rto else 0.0
    base.update(freight_fwd=fwd_total - cod_in, cod_fee=0.0, weight_extra=extra, rto_freight=rto,
                total=fwd_total - cod_in + extra + rto)
    return base


def _base_order(channel_id: str, known: set[str]) -> tuple[str, bool]:
    """'1073-C' -> ('1073', True) when 1073 is a store order; a plain id -> (id, False)."""
    cid = str(channel_id or "").strip().lstrip("#")
    if cid in known or not known:
        return cid, False
    m = re.match(r"^(.+?)[-_][A-Za-z0-9]{1,3}$", cid)
    if m and m.group(1) in known:
        return m.group(1), True
    return cid, False


def shiprocket_shipments(payload: dict, known_orders: set[str] | None = None,
                         order_meta: dict[str, dict] | None = None) -> list[dict]:
    """One shipments.csv row per store order from a Shiprocket orders+shipments pull (costs summed over the order's
    shipments; status from the latest shipment that has an AWB)."""
    from core.engine.shipping import status_of
    known = set(known_orders or ())
    order_meta = order_meta or {}
    sr_orders = payload.get("orders") or []
    by_sr: dict[str, list[dict]] = {}
    for s in payload.get("shipments") or []:
        by_sr.setdefault(str(s.get("sr_order_id")), []).append(s)
    groups: dict[str, list[tuple[dict, dict | None, bool]]] = {}
    for o in sr_orders:
        oid, reship = _base_order(o.get("channel_order_id"), known)
        if not oid:
            continue
        shs = by_sr.get(str(o.get("sr_order_id"))) or [None]
        for s in shs:
            groups.setdefault(oid, []).append((o, s, reship))
    rows = []
    for oid, items in groups.items():
        parts = []
        for o, s, reship in items:
            raw = str(o.get("status") or (s or {}).get("status") or "")
            awb = str((s or {}).get("awb") or o.get("awb") or "").strip()
            st = status_of(raw)
            ch = shipment_charges((s or {}).get("charges"), st, awb)
            when = sr_time(o.get("created_at")) or sr_time((s or {}).get("created_at"))
            parts.append({"o": o, "s": s, "reship": reship, "raw": raw, "awb": awb, "status": st, "ch": ch, "when": when,
                          "cancelled": ("cancel" in raw.lower()) and not awb})
        live = [p for p in parts if p["awb"]] or parts
        live.sort(key=lambda p: p["when"])
        main = live[-1]
        o, ch = main["o"], main["ch"]
        billed = [p for p in parts if not p["cancelled"]]
        tot = {k: sum(p["ch"][k] for p in billed) for k in ("freight_fwd", "cod_fee", "weight_extra", "rto_freight", "total")}
        # the COD charge the courier quotes on the live shipment (a returned shipment's quote is reversed anyway)
        cod_q = main["ch"].get("cod_quote", 0.0) if (main["status"] != "rto" and not main["cancelled"]) else 0.0
        # Not billed yet when the live (latest) shipment has no charge: shipped without a bill, or not shipped at all.
        missing = bool(billed) and main["ch"].get("missing", False)
        rto_dates = [sr_time(p["o"].get("rto_delivered_date")) or sr_time(p["o"].get("rto_initiated_date")) for p in parts
                     if p["status"] == "rto"]
        meta = order_meta.get(oid, {})
        zone = str((main["s"] or {}).get("charges", {}).get("zone") or o.get("zone") or "").strip()
        zone = "" if zone.upper() in {"N/A", "NA", "-"} else zone
        delivered = sr_time(o.get("delivered_date")) if main["status"] == "delivered" else ""
        rows.append({
            "order_id": oid, "ship_date": (sr_time(o.get("shipped_date")) or sr_time(o.get("pickup_date")))[:10],
            "pincode": str(o.get("customer_pincode") or meta.get("pincode") or "").strip(), "zip": "", "city": "",
            "state": str(o.get("customer_state") or meta.get("state") or "").strip(), "country": "IN",
            "courier": str(o.get("courier") or "").strip(), "payment_mode": str(o.get("payment_method") or "").lower(),
            "status": main["status"], "status_date": (delivered or (rto_dates[-1] if rto_dates else ""))[:10],
            "shipping_cost": "" if (missing and tot["total"] == 0) else _f(tot["total"]),
            "awb": main["awb"], "zone": zone, "freight_fwd": _f(tot["freight_fwd"]), "cod_fee": _f(tot["cod_fee"]),
            "weight_extra": _f(tot["weight_extra"]), "rto_freight": _f(tot["rto_freight"]),
            "delivered_date": delivered, "rto_date": rto_dates[-1] if rto_dates else "", "raw_status": main["raw"],
            "sr_status": str((main["s"] or {}).get("status") or ""), "shipments": str(sum(1 for p in parts if p["awb"])),
            "rto_shipments": str(sum(1 for p in parts if p["status"] == "rto" and p["awb"])),
            "reshipments": str(sum(1 for p in parts if p["reship"] and p["awb"])),
            "applied_weight": _f(ch["applied_weight"]), "charged_weight": _f(ch["charged_weight"]),
            "rto_quote": _f(ch["rto_quote"]), "freight_missing": _b(missing),
            "cancelled": _b(all(p["cancelled"] for p in parts)), "owner_test": _b(any(p["o"].get("owner_test") for p in parts)),
            "cod_quote": _f(cod_q), "weight_extra_rto": _f(0.0),
            "ship_source": "none" if (missing and tot["total"] == 0) else "shipment",
        })
    rows.sort(key=lambda r: (len(r["order_id"]), r["order_id"]))
    return rows


# ------------------------------------------------------------------ Shiprocket wallet passbook and COD remittances

def _category(name: str, description: str = "") -> str | None:
    """A Shiprocket passbook category (+ description) -> a ledger category, None for rows that are not shipping costs
    (wallet recharges, COD moved to the wallet, ...)."""
    s = f"{name or ''}".strip().lower()
    if not s:
        return None
    if "weight" in s:
        return "weight_extra_rto" if "rto" in s else "weight_extra_forward"
    if "cod" in s:
        return "cod_fee_reversed" if ("revers" in s or "return" in s) else "cod_fee"
    if "rto" in s:
        return "rto_freight"
    if "revers" in s and "freight" in s:
        return "awb_reassign_reversal"
    if "cancel" in s:
        return "cancel_credit"
    if "freight" in s:
        return "forward_freight"
    return None


def _dispute(text: str) -> str:
    s = str(text or "").strip().lower()
    if s.startswith("acc") or "accepted" in s:
        return "accepted"
    if s.startswith("rej") or "rejected" in s:
        return "rejected"
    return ""


def parse_passbook_compact(text: str) -> tuple[list[dict], list[dict]]:
    """The compact passbook export (#PASSBOOK rows 'created_at,channel_order_id,awb,code,net,dispute' and #REMIT rows
    'epoch,cod_payable,deduction,recharged_to_wallet,reversal,remitted') -> (passbook entries, remittance rows), both in
    the normalised shape that passbook_entries() / remittance_rows() return."""
    pb, rm, sec = [], [], None
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#PASSBOOK"):
            sec = "pb"
            continue
        if line.startswith("#REMIT"):
            sec = "rm"
            continue
        if line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",")]
        if sec == "pb" and len(parts) >= 5:
            cat = _COMPACT_CODES.get(parts[3].upper())
            if cat is None:
                continue
            pb.append({"date": sr_time(parts[0]), "order_ref": parts[1], "awb": parts[2], "category": cat,
                       "amount": num(parts[4]) or 0.0, "dispute": _dispute(parts[5]) if len(parts) > 5 else ""})
        elif sec == "rm" and len(parts) >= 6:
            rm.append(_remit({"created_at": parts[0], "cod_payable": parts[1], "deduction_value": parts[2],
                              "recharge_value": parts[3], "reversal_value": parts[4], "remitted_value": parts[5]}))
    return pb, [r for r in rm if r]


def passbook_entries(rows: list[dict]) -> tuple[list[dict], dict[str, int]]:
    """Raw passbook API rows ({awb_code, category, debit, credit, created_at, description, channel_order_id}) ->
    (normalised entries, {skipped category: count})."""
    out, skipped = [], {}
    for r in rows or []:
        cat = _category(r.get("category"), r.get("description"))
        if cat is None:
            k = str(r.get("category") or "blank")
            skipped[k] = skipped.get(k, 0) + 1
            continue
        amt = (num(r.get("debit")) or 0.0) - (num(r.get("credit")) or 0.0)
        out.append({"date": sr_time(r.get("created_at")), "order_ref": str(r.get("channel_order_id") or "").strip(),
                    "awb": str(r.get("awb_code") or r.get("awb") or "").strip(), "category": cat, "amount": amt,
                    "dispute": _dispute(r.get("description")) if cat == "weight_extra_forward" else ""})
    return out, skipped


def _remit(r: dict) -> dict | None:
    ts = r.get("created_at")
    d = ""
    n = num(ts)
    if n is not None and n > 1e8:
        d = datetime.fromtimestamp(n, tz=timezone.utc).astimezone(IST).replace(tzinfo=None).isoformat(timespec="seconds")
    else:
        d = sr_time(ts)
    if not d:
        return None
    payable = num(r.get("cod_payble") if r.get("cod_payble") is not None else r.get("cod_payable")) or 0.0
    return {"date": d, "cod_payable": payable, "deduction": num(r.get("deduction_value")) or 0.0,
            "moved_to_wallet": num(r.get("recharge_value")) or 0.0, "reversal": num(r.get("reversal_value")) or 0.0,
            "remitted": num(r.get("remitted_value")) or 0.0}


def remittance_rows(rows: list[dict]) -> list[dict]:
    """Raw remittance API rows -> REMIT_COLUMNS rows (UTR and everything else dropped)."""
    return [x for x in (_remit(r) for r in rows or []) if x]


def ledger_rows(entries: list[dict], known_orders: set[str] | None = None) -> list[dict]:
    """Normalised passbook entries -> shipping_ledger.csv rows (base order id + reship flag), oldest first."""
    known = set(known_orders or ())
    out = []
    for e in entries:
        oid, reship = _base_order(e["order_ref"], known)
        out.append({"date": e["date"], "order_id": oid, "order_ref": e["order_ref"], "reship": _b(reship),
                    "awb": e["awb"], "category": e["category"], "amount": _f(e["amount"]), "dispute": e["dispute"]})
    out.sort(key=lambda r: (r["date"], r["order_id"], r["awb"], r["category"]))
    return out


def load_passbook(path: Path) -> tuple[list[dict], list[dict], dict]:
    """A passbook file (compact .txt, or JSON {"passbook": [...], "remittances": [...]} / a bare list of passbook rows)
    -> (entries, remittances, skipped)."""
    text = Path(path).read_text(encoding="utf-8")
    if Path(path).suffix.lower() != ".json" and "#PASSBOOK" in text:
        pb, rm = parse_passbook_compact(text)
        return pb, rm, {}
    data = json.loads(text)
    return _passbook_from_payload(data)


def _passbook_from_payload(data) -> tuple[list[dict], list[dict], dict]:
    if isinstance(data, list):
        pb, skipped = passbook_entries(data)
        return pb, [], skipped
    raw_pb = data.get("passbook") or []
    raw_rm = data.get("remittances") or data.get("remittance") or []
    if isinstance(raw_pb, dict):
        raw_pb = raw_pb.get("data") or []
    if isinstance(raw_rm, dict):
        raw_rm = raw_rm.get("data") or []
    pb, skipped = passbook_entries(raw_pb)
    return pb, remittance_rows(raw_rm), skipped


def ledger_by_order(ledger: list[dict]) -> dict[str, dict]:
    """{order_id: {forward_freight, cod_fee, ..., weight_extra_forward, ...}} summed from ledger rows (strings or floats)."""
    out: dict[str, dict] = {}
    for r in ledger:
        oid = str(r.get("order_id") or "")
        if not oid:
            continue
        d = out.setdefault(oid, {c: 0.0 for c in LEDGER_CATEGORIES})
        cat = r.get("category")
        if cat in d:
            d[cat] += float(num(r.get("amount")) or 0.0)
    return out


def apply_ledger(ships: list[dict], ledger: list[dict]) -> int:
    """Overwrite each shipments.csv row's charge columns with what the passbook billed, where it has rows for the order
    (the ledger wins over the shipment quote). Returns the number of rows changed."""
    by = ledger_by_order(ledger)
    n = 0
    for r in ships:
        c = by.get(str(r.get("order_id")))
        if not c:
            continue
        fwd = c["forward_freight"] + c["awb_reassign_reversal"] + c["cancel_credit"]
        cod = c["cod_fee"] + c["cod_fee_reversed"]
        r.update(freight_fwd=_f(fwd), cod_fee=_f(cod), weight_extra=_f(c["weight_extra_forward"]),
                 weight_extra_rto=_f(c["weight_extra_rto"]), rto_freight=_f(c["rto_freight"]),
                 shipping_cost=_f(fwd + cod + c["weight_extra_forward"] + c["weight_extra_rto"] + c["rto_freight"]),
                 freight_missing="false", ship_source="ledger")
        n += 1
    return n


# ------------------------------------------------------------------ BOM

_BOM_ALIASES = {
    "component": ("component", "item", "part", "name", "material", "product"),
    "unit": ("unit", "uom", "pack"),
    "unit_cost": ("unit_cost", "cost", "price", "unit_price", "cost_per_unit", "rate"),
    "pieces_per_kit": ("pieces_per_kit", "qty_per_kit", "qty", "quantity", "pieces", "per_kit"),
    "valid_from": ("valid_from", "from", "date"),
    "source": ("source", "note", "notes"),
}


def land_bom(src: Path, dest: Path, valid_from: str | None = None) -> int:
    """A BOM sheet export -> inputs/bom.csv (BOM_COLUMNS). Keeps a .bak of the old file. Returns rows written."""
    with Path(src).open(encoding="utf-8-sig", newline="") as fh:
        raw = list(csv.DictReader(fh))
    if not raw:
        raise ValueError(f"{src} has no rows")
    norm = {c: re.sub(r"[^a-z0-9]+", "_", str(c).strip().lower()).strip("_") for c in raw[0]}
    pick = {}
    for std, names in _BOM_ALIASES.items():
        pick[std] = next((orig for orig, n in norm.items() if n in names), None)
    if not pick["component"] or not pick["unit_cost"]:
        raise ValueError("the BOM export needs a component and a unit cost column")
    rows = []
    for r in raw:
        comp = re.sub(r"[^a-z0-9]+", "_", str(r.get(pick["component"]) or "").strip().lower()).strip("_")
        cost = num(r.get(pick["unit_cost"]))
        if not comp or cost is None:
            continue
        pcs = num(r.get(pick["pieces_per_kit"])) if pick["pieces_per_kit"] else None
        rows.append({"component": comp, "unit": str(r.get(pick["unit"]) or "").strip() if pick["unit"] else "",
                     "unit_cost": f"{cost:g}", "pieces_per_kit": f"{(pcs or 0):g}", "kit_line_cost": f"{cost * (pcs or 0):g}",
                     "valid_from": str(r.get(pick["valid_from"]) or "").strip() if pick["valid_from"] else (valid_from or ""),
                     "source": str(r.get(pick["source"]) or "").strip() if pick["source"] else f"BOM sheet export {date.today()}"})
    if dest.exists():
        shutil.copyfile(dest, dest.with_suffix(dest.suffix + ".bak"))
    _write_csv(dest, BOM_COLUMNS, rows)
    return len(rows)


# ------------------------------------------------------------------ store platform bills (plan, credits, apps, fees)

PLATFORM_COLUMNS = ["date", "category", "amount", "invoice", "paid_on", "orders", "rate", "service_period", "description"]
_PLATFORM_CATS = {"subscription_fee": "plan", "order_commission": "transaction_fee", "transaction_fee": "transaction_fee",
                  "application_fee": "app", "app_fee": "app"}


def parse_platform_billing(text: str) -> list[dict]:
    """The store platform's billing export (a #BILLS section: invoice, issued, total_paid, transaction_fees, apps,
    subscription, subscription_credit; then #CHARGES: a CSV with created_at, category, billed_inr, invoice, orders,
    rate, service_period, description) -> PLATFORM_COLUMNS rows. Categories: plan, plan_credit (a subscription credit,
    negative), transaction_fee, app. paid_on is the bill's issue date ('' for the upcoming bill: still to pay)."""
    bills: dict[str, dict] = {}
    charges: list[str] = []
    sec = None
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#BILLS"):
            sec = "bills"
            continue
        if line.startswith("#CHARGES"):
            sec = "charges"
            continue
        if line.startswith("#"):
            continue
        if sec == "bills":
            p = [x.strip() for x in line.split(",")]
            if len(p) >= 2 and p[0] != "invoice":
                bills[p[0]] = {"issued": p[1][:10], "credit": num(p[6]) if len(p) > 6 else None}
        elif sec == "charges":
            charges.append(raw)
    out = []
    for r in csv.DictReader(charges):
        cat = _PLATFORM_CATS.get(str(r.get("category") or "").strip().lower())
        if not cat:
            continue
        inv = str(r.get("invoice") or "").strip()
        issued = (bills.get(inv) or {}).get("issued", "")
        paid = issued if (inv and inv != "upcoming" and issued) else ""
        out.append({"date": sr_time(r.get("created_at"))[:10] or str(r.get("created_at") or "")[:10], "category": cat,
                    "amount": _f(num(r.get("billed_inr")) or 0.0), "invoice": inv, "paid_on": paid,
                    "orders": str(r.get("orders") or ""), "rate": str(r.get("rate") or ""),
                    "service_period": str(r.get("service_period") or ""), "description": str(r.get("description") or "")[:120]})
    for inv, b in bills.items():
        if b["credit"]:
            out.append({"date": b["issued"], "category": "plan_credit", "amount": _f(b["credit"]), "invoice": inv,
                        "paid_on": b["issued"] if inv != "upcoming" else "", "orders": "", "rate": "", "service_period": "",
                        "description": "subscription credit"})
    out.sort(key=lambda x: (x["date"], x["category"]))
    return out


def default_platform_billing(root: Path) -> Path | None:
    src = Path(root) / "inputs" / "source"
    found = [p for p in src.glob("*_billing*.txt")] if src.is_dir() else []
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


# ------------------------------------------------------------------ land everything

def default_passbook(root: Path) -> Path | None:
    """The newest inputs/source/shiprocket_passbook*.txt|json, or None."""
    src = Path(root) / "inputs" / "source"
    found = [p for p in src.glob("shiprocket_passbook*") if p.suffix.lower() in (".txt", ".json")] if src.is_dir() else []
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def land(root: Path, shopify_json: Path | None = None, shiprocket_json: Path | None = None,
         bom_csv: Path | None = None, passbook: Path | None = None, platform_billing: Path | None = None,
         shopify_payload: dict | list | None = None) -> dict:
    """Land the raw pulls into inputs/. Paths default to inputs/source/shopify_orders.json and
    inputs/source/shiprocket_pull.json. The passbook comes from `passbook`, else the pull's own passbook, else
    default_passbook(root). `shopify_payload`: the Shopify file's content when the caller has just written it (not
    read again). Returns counts."""
    root = Path(root)
    inp = root / "inputs"
    shopify_json = Path(shopify_json) if shopify_json else inp / "source" / "shopify_orders.json"
    shiprocket_json = Path(shiprocket_json) if shiprocket_json else inp / "source" / "shiprocket_pull.json"
    settings = _settings(root)
    out: dict = {}
    if bom_csv:
        out["bom_rows"] = land_bom(Path(bom_csv), inp / "bom.csv")
    costing = _costing(root, settings)
    if shopify_payload is not None:
        sp = shopify_payload
    else:
        sp = json.loads(shopify_json.read_text(encoding="utf-8")) if shopify_json.exists() else None
    sr = json.loads(shiprocket_json.read_text(encoding="utf-8")) if shiprocket_json.exists() else None
    orders: list[dict] = []
    if sp is not None:
        orders = shopify_orders(sp, settings, costing)
        _write_csv(inp / "orders.csv", ORDER_COLUMNS_FOUNDER, orders)
        out["orders"] = len(orders)
        out["orders_excluded"] = sum(1 for r in orders if r["owner_test"] == "true")
    outcome: dict[str, str] = {}
    known = {r["order_id"] for r in orders}
    if not known and (inp / "orders.csv").exists():
        with (inp / "orders.csv").open(encoding="utf-8-sig", newline="") as fh:
            known = {r.get("order_id", "") for r in csv.DictReader(fh)}
    # the wallet passbook and COD remittances: an explicit file, else the pull's own, else the newest source file
    entries = remits = None
    skipped: dict = {}
    if passbook:
        entries, remits, skipped = load_passbook(Path(passbook))
        out["passbook_file"] = Path(passbook).name
    elif isinstance(sr, dict) and (sr.get("passbook") or sr.get("remittances")):
        entries, remits, skipped = _passbook_from_payload(sr)
        out["passbook_file"] = shiprocket_json.name
    elif default_passbook(root):
        entries, remits, skipped = load_passbook(default_passbook(root))
        out["passbook_file"] = default_passbook(root).name
    ledger: list[dict] = []
    if entries is not None:
        ledger = ledger_rows(entries, known)
        _write_csv(inp / "shipping_ledger.csv", LEDGER_COLUMNS, ledger)
        out["ledger_rows"] = len(ledger)
        out["ledger_total"] = round(sum(float(r["amount"]) for r in ledger), 2)
        out["ledger_unmatched_orders"] = sorted({r["order_id"] for r in ledger if known and r["order_id"] not in known})
        if skipped:
            out["ledger_skipped"] = skipped
    if remits:
        remits.sort(key=lambda r: r["date"])
        _write_csv(inp / "cod_remittances.csv", REMIT_COLUMNS,
                   [{k: (_f(v) if isinstance(v, float) else v) for k, v in r.items()} for r in remits])
        out["remittances"] = len(remits)
    if sr is not None:
        meta = {r["order_id"]: r for r in orders}
        ships = shiprocket_shipments(sr, known, meta)
        if ledger:
            out["shipments_from_ledger"] = apply_ledger(ships, ledger)
        cols = ["order_id", "ship_date", "pincode", "zip", "city", "state", "country", "courier", "payment_mode", "status",
                "status_date", "shipping_cost"] + SHIPMENT_EXTRA
        _write_csv(inp / "shipments.csv", cols, ships)
        out["shipments"] = len(ships)
        out["shipments_unmatched"] = sorted(r["order_id"] for r in ships if known and r["order_id"] not in known)
        outcome = {r["order_id"]: ("cancelled" if r["cancelled"] == "true" else r["status"]) for r in ships}
    if sp is not None:
        lines = order_lines(sp, settings, outcome, costing)
        if costing is not None:
            for ln in lines:
                ln["product_group"] = costing.group_of(ln["product_name"], ln["product_type"])
        _write_csv(inp / "order_lines.csv", ORDER_COLUMNS, lines)
        out["order_lines"] = len(lines)
    pb_file = Path(platform_billing) if platform_billing else default_platform_billing(root)
    if pb_file and pb_file.exists():
        prow = parse_platform_billing(pb_file.read_text(encoding="utf-8"))
        _write_csv(inp / "platform_billing.csv", PLATFORM_COLUMNS, prow)
        out["platform_billing_rows"] = len(prow)
        out["platform_billing_total"] = round(sum(float(r["amount"]) for r in prow), 2)
    return out


# ------------------------------------------------------------------ the signed-in Shiprocket tab

BROWSER_JS = r"""(() => {
  // Read-only Shiprocket pull from a signed-in app.shiprocket.in tab. Keeps only the whitelisted keys; names, phones,
  // emails and street addresses never leave the page. Owner test orders are flagged here (by name) and the name dropped.
  const FROM = %(start)s, TO = %(end)s, OWNER = %(owner)s;
  const ORDER_KEYS = %(order_keys)s, CHARGE_KEYS = %(charge_keys)s;
  const PASSBOOK_KEYS = %(passbook_keys)s, REMIT_KEYS = %(remit_keys)s;
  const token = localStorage.getItem("satellizer_token");
  const st = window.__aibShiprocket = {done: false, error: null, warnings: [], pages: 0, payload: null};
  if (!token) { st.error = "not signed in to Shiprocket in this tab (no satellizer_token)"; st.done = true; return st.error; }
  const H = {Authorization: "Bearer " + token, Accept: "application/json"};
  const get = async (path, page) => {
    const u = `https://apiv2.shiprocket.in/v1/${path}?from=${FROM}&to=${TO}&per_page=100&page=${page}`;
    for (let i = 0; i < 3; i++) {
      const r = await fetch(u, {headers: H});
      if (r.status === 401 || r.status === 403) throw new Error("Shiprocket refused the token (sign in again)");
      if (r.ok) return r.json();
      await new Promise(res => setTimeout(res, 800));
    }
    throw new Error(`${path} page ${page} failed 3 times`);
  };
  const all = async (path) => {
    const rows = [];
    for (let p = 1; p < 200; p++) {
      const j = await get(path, p); st.pages++;
      const data = Array.isArray(j.data) ? j.data : (j.data && Array.isArray(j.data.data) ? j.data.data : []);
      rows.push(...data);
      const pg = (j.meta && j.meta.pagination) || (j.data && j.data.meta && j.data.meta.pagination) || {};
      if (!data.length || (pg.total_pages && p >= pg.total_pages)) break;
    }
    return rows;
  };
  const isOwner = (o) => {
    const who = [o.customer_name, o.billing_name, o.customer_first_name, o.customer_last_name,
                 (o.others || {}).billing_name].filter(Boolean).join(" ").toLowerCase();
    return OWNER.some(p => p && who.includes(p.toLowerCase()));
  };
  const pick = (o, keys) => Object.fromEntries(keys.filter(k => k in o).map(k => [k, o[k]]));
  (async () => {
    try {
      const [orders, shipments] = await Promise.all([all("orders"), all("shipments")]);
      // the wallet passbook (what the courier really billed) and COD payouts; a failure here keeps the rest
      const soft = async (path) => { try { return await all(path); } catch (e) { st.warnings.push(path + ": " + (e.message || e)); return null; } };
      const [passbook, remits] = [await soft("account/details/passbook"), await soft("account/details/remittance")];
      st.payload = {
        passbook: passbook ? passbook.map(r => pick(r, PASSBOOK_KEYS)) : undefined,
        remittances: remits ? remits.map(r => pick(r, REMIT_KEYS)) : undefined,
        pulled_at: new Date().toISOString(), from: FROM, to: TO,
        orders: orders.map(o => {
          const sh = Array.isArray(o.shipments) ? (o.shipments[0] || {}) : (o.shipments || {});
          const x = pick({...o, sr_order_id: o.id, shopify_order_id: o.channel_order_id_ref || o.shopify_order_id || null,
                          awb: o.awb || sh.awb || sh.awb_code || "", courier: o.courier || sh.courier || sh.sr_courier_name || "",
                          weight: sh.weight || o.weight, volumetric_weight: sh.volumetric_weight, dimensions: sh.dimensions,
                          pickup_date: o.pickup_date || sh.pickup_scheduled_date || null, shipped_date: sh.shipped_date || null,
                          delivered_date: sh.delivered_date || o.delivered_date || null,
                          rto_initiated_date: sh.rto_initiated_date || o.rto_initiated_date, rto_delivered_date: sh.rto_delivered_date || o.rto_delivered_date,
                          zone: o.zone || sh.zone || "", etd: sh.etd || o.etd,
                          products: (o.products || []).map(p => ({name: p.name, sku: p.channel_sku || p.sku, qty: p.quantity || p.qty,
                                                                   price: p.price, discount: p.discount}))}, ORDER_KEYS);
          x.owner_test = isOwner(o);
          return x;
        }),
        shipments: shipments.map(s => ({sr_shipment_id: s.id, sr_order_id: s.order_id, awb: s.awb || s.awb_code || "",
          status: s.status, payment_method: s.payment_method, created_at: s.created_at,
          charges: pick(s.charges || {}, CHARGE_KEYS)})),
      };
    } catch (e) { st.error = String(e.message || e); }
    st.done = true;
  })();
  return "started " + FROM + " to " + TO;
})()"""


def browser_js(root: Path, since: date | None = None, until: date | None = None) -> str:
    settings = _settings(root)
    start = since or date.fromisoformat(str(settings.get("start_date") or (date.today() - timedelta(days=120))))
    end = until or date.today()
    owner = [str(p) for p in ((settings.get("exclude") or {}).get("owner_name_patterns") or [])]
    return BROWSER_JS % {"start": json.dumps(start.isoformat()), "end": json.dumps(end.isoformat()),
                         "owner": json.dumps(owner), "order_keys": json.dumps(SR_ORDER_KEYS),
                         "charge_keys": json.dumps(SR_CHARGE_KEYS), "passbook_keys": json.dumps(SR_PASSBOOK_KEYS),
                         "remit_keys": json.dumps(SR_REMIT_KEYS)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.connect.founder_ingest")
    ap.add_argument("brand_folder")
    ap.add_argument("--shopify-json")
    ap.add_argument("--shiprocket-json")
    ap.add_argument("--bom-csv")
    ap.add_argument("--passbook", help="Shiprocket passbook + remittances: compact .txt export or raw .json")
    ap.add_argument("--platform-billing", help="store platform billing export (.txt with #BILLS and #CHARGES)")
    ap.add_argument("--browser-js", action="store_true")
    ap.add_argument("--since")
    ap.add_argument("--until")
    a = ap.parse_args(argv)
    root = Path(a.brand_folder).resolve()
    if a.browser_js:
        print(browser_js(root, date.fromisoformat(a.since) if a.since else None,
                         date.fromisoformat(a.until) if a.until else None))
        return 0
    res = land(root, a.shopify_json, a.shiprocket_json, a.bom_csv, a.passbook, a.platform_billing)
    print(json.dumps(res, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
