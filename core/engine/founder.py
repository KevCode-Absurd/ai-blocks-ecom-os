"""Founder mode: what is left after everything. Per-order economics, income statement, GST ledger, cash flow, balance
sheet, unit economics, COGS calculator and shipping / RTO views for one brand. Generic: every brand fact lives in
clients/<brand>/founder.yaml and the brand's inputs/. Read-only: it never writes to the store, courier or ad account.

    python -m core.engine.founder clients/<brand> [--start D] [--end D]
        writes outputs/founder/report.json and prints a short summary (lands fresh raw pulls first if they are newer)

    from core.engine.founder import report, price_items
    report(root, start=None, end=None) -> dict      the contract in docs/founder-mode/PRD.md
    price_items(root, [{"product": "...", "qty": 2}]) -> {"lines": [...], "packaging": .., "total": ..}

Reads (landed by core.connect.founder_ingest): inputs/orders.csv, inputs/order_lines.csv, inputs/shipments.csv,
inputs/bom.csv, inputs/sku_recipe.csv, meta/insights_account_daily.csv, founder.yaml; when landed also
inputs/shipping_ledger.csv (the courier's wallet passbook: it wins over shipment charges), inputs/cod_remittances.csv
(COD payouts and their fee), inputs/platform_billing.csv (store platform plan, apps, transaction fees) and
inputs/gateway_ledger.csv (gateway fees per payment). The report's break_even block (blended and at today's price) is
the break-even the media-buyer pack uses for a founder-mode brand (pack_breakeven); the CLI also writes the measured
per-order costs into inputs/cost_assumptions.csv and brand_brain/09_economics.md (sync_pack).

The money model per order (PRD): gross price (GST included) - owner discounts (prepaid, collected outside the store) =
collected; - output GST = net revenue; - COGS (recipe x BOM, ex GST, + packaging for orders of loose parts) = gross
profit; - shipping (forward freight incl. COD fee, weight-dispute extra, RTO return freight; shown as founder.yaml
gst.show says) - payment gateway fee (prepaid) = contribution. Outcomes: delivered (all of it), rto (no revenue, stock
back, freight still paid), cancelled (dropped; a charged shipment still costs), open (expected value from the brand's
own RTO rate by payment mode), stale (never shipped after returns.stale_unshipped_days: dropped and listed).

Every number carries a basis: fact (an order, a courier charge), owner (a founder.yaml answer) or estimate.
"""

from __future__ import annotations

import argparse
import calendar
import copy
import csv
import json
import re
import sys
import threading
import time
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

from core.engine import currency as _cur

DEFAULTS: dict = {
    "founder_mode": False,
    "currency": "INR",
    "start_date": None,
    "gst": {"rate": 0.18, "prices_include_gst": True, "registered": True,
            "input_credit_on": ["ads", "cogs", "shipping", "gateway"],
            "show": {"ads": "before_gst", "cogs": "before_gst", "shipping": "after_gst", "gateway": "before_gst"},
            "shipping_rates_include_gst": False, "ads_gst_billed_on_top": True},
    "pricing": {"prepaid_discount_per_order": 0, "prepaid_discount_applies_to": "all_prepaid_orders", "cod_extra_fee": 0},
    "payment_gateway": {"name": "", "fee_pct": 0.02, "fee_gst": 0.18},
    # the store platform's own cut per order (e.g. a transaction fee when the store does not use the platform's own
    # payments). 0 until the owner confirms; applies_to: prepaid (online payments only) or all.
    "platform_fee": {"name": "", "fee_pct": 0.0, "applies_to": "prepaid", "fee_gst": 0.18},
    "break_even": {"window_days": 30, "min_orders": 5},
    "exclude": {"owner_name_patterns": [], "order_names": [], "shopify_test_orders": True},
    "returns": {"method": "observed_by_payment_mode", "lookback_days": 120, "min_finished_orders": 10,
                "fallback_rto_rate": {"cod": 0.12, "prepaid": 0.03}, "rto_product_recovered": True,
                "rto_restock_loss_pct": 0.0, "stale_unshipped_days": 21},
    "shipping_estimate": {"window_days": 14, "by": ["payment_mode", "zone"],
                          "remote_state_uplift": {"states": [], "uplift_pct": 0.0}},
    "cogs": {"source": "inputs/bom.csv", "recipes": "inputs/sku_recipe.csv", "part_order_packaging": 0},
    "opex_monthly": {},
    # named monthly costs, each its own P&L line under its category: [{name, amount, category: software|rent_and_utilities|
    # professional_fees|employees|other, gst_included: bool, from: 'YYYY-MM' (default: the business start month)}]
    "opex_items": [],
    "one_off_costs": [],
    "marketing_other": [],
    "capital": {"founder_equity_in": None, "loans": [], "opening_cash": 0},
    "inventory": {"purchases": [], "amounts_include_gst": True},
    "income_tax": {"provision_rate": 0.0},
}
MODES = ("prepaid", "cod")
COUNTED = ("delivered", "rto", "lost", "open")


# ------------------------------------------------------------------ settings

def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(base[k], v) if isinstance(base.get(k), dict) and isinstance(v, dict) else v
    return out


def load_settings(root: Path) -> dict:
    """founder.yaml over DEFAULTS. A missing file gives the defaults with founder_mode false."""
    p = Path(root) / "founder.yaml"
    raw = {}
    if p.exists():
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    s = _merge(DEFAULTS, raw if isinstance(raw, dict) else {})
    if not (isinstance(raw, dict) and raw.get("currency")):   # founder.yaml names no currency: the brand's own, else INR
        from core.engine.currency import brand_currency
        s["currency"] = brand_currency(root)
    return s


def _owner_notes(root: Path) -> dict[str, tuple[str, str]]:
    """{yaml key: (owner's words, 'D Mon')} for settings whose line or comment block says '(owner, <date>)'."""
    p = Path(root) / "founder.yaml"
    if not p.exists():
        return {}
    out: dict[str, tuple[str, str]] = {}
    pending: list[str] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("#"):
            pending.append(s.lstrip("# ").strip())
            continue
        m = re.match(r"^-?\s*([A-Za-z_][\w]*)\s*:", s)
        if m:
            comment = s.split("#", 1)[1].strip() if "#" in s else ""
            texts = [t for t in pending + [comment] if t]
            said = next((t for t in texts if "(owner" in t), "")
            if said:
                d = re.search(r"\(owner,\s*([0-9]{1,2}\s+[A-Za-z]{3,9})", said)
                out[m.group(1)] = (said, d.group(1) if d else "")
        if s and not s.startswith("#"):
            pending = []
    return out


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _r(v, n: int = 2) -> float:
    x = round(float(v or 0.0), n)
    return 0.0 if x == 0 else x


def _d(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, datetime):
        return v.date()
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _month(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def _months(a: date, b: date) -> list[str]:
    out, y, m = [], a.year, a.month
    while (y, m) <= (b.year, b.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _iter_csv(path: Path):
    """_read_csv one row at a time, for loops that only pass over a file: a big file is never held whole."""
    if not path.exists():
        return
    with path.open(encoding="utf-8-sig", newline="") as fh:
        yield from csv.DictReader(fh)


def _count_and_last(path: Path, field: str | None = None) -> tuple[int, str | None]:
    """(rows, the largest first-10-characters of field) without keeping the rows: what the sources list shows."""
    n, last = 0, None
    if not path.exists():
        return n, last
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rd = csv.reader(fh)
        head = next(rd, None)
        if not head:
            return n, last
        i = head.index(field) if field and field in head else None
        for row in rd:
            if row == []:
                continue   # csv.DictReader skips blank lines; count the same rows it would
            n += 1
            if field:
                v = (row[i] if i is not None and i < len(row) else "")[:10]
                if v and (last is None or v > last):
                    last = v
    return n, last


def _true(v) -> bool:
    return str(v).strip().lower() in {"true", "1", "yes", "y"}


# ------------------------------------------------------------------ COGS: bill of materials x recipes

class Costing:
    """What each product costs to make. bom: [{component, unit_cost, pieces_per_kit}]; recipes: [{product_match,
    component, qty_per_unit}]. A product is a full kit when its recipe holds every kit component (pieces_per_kit > 0)
    at least pieces_per_kit times. An order with no full kit pays part_order_packaging once."""

    def __init__(self, bom: list[dict], recipes: list[dict], packaging: float = 0.0):
        self.bom = [{"component": str(b.get("component") or "").strip(), "unit": str(b.get("unit") or ""),
                     "unit_cost": _f(b.get("unit_cost")), "pieces_per_kit": _f(b.get("pieces_per_kit")),
                     "valid_from": str(b.get("valid_from") or ""), "source": str(b.get("source") or "")}
                    for b in bom if str(b.get("component") or "").strip()]
        self.unit_cost = {b["component"]: b["unit_cost"] for b in self.bom}
        self.kit = {b["component"]: b["pieces_per_kit"] for b in self.bom if b["pieces_per_kit"] > 0}
        self.kit_cost = sum(self.unit_cost[c] * q for c, q in self.kit.items())
        self.packaging = float(packaging or 0)
        self.products: dict[str, dict] = {}
        for r in recipes:
            name = str(r.get("product_match") or "").strip()
            if not name:
                continue
            p = self.products.setdefault(name, {"components": [], "unknown": []})
            comp = str(r.get("component") or "").strip()
            qty = _f(r.get("qty_per_unit"))
            if not comp or comp.lower() in {"none", "-", "n/a"} or qty == 0:
                continue
            p["components"].append((comp, qty))
            if comp not in self.unit_cost:
                p["unknown"].append(comp)
        for name, p in self.products.items():
            have: dict[str, float] = {}
            for c, q in p["components"]:
                have[c] = have.get(c, 0.0) + q
            p["unit"] = sum(self.unit_cost.get(c, 0.0) * q for c, q in p["components"])
            p["is_kit"] = bool(self.kit) and all(have.get(c, 0.0) >= q for c, q in self.kit.items())
        self._keys = sorted(self.products, key=len, reverse=True)
        self._lkeys = [(k, k.lower()) for k in self._keys]
        self._hits: dict = {}   # names -> match: a store sells a few hundred names across hundreds of thousands of lines

    @classmethod
    def load(cls, root: Path, settings: dict | None = None) -> "Costing":
        root = Path(root)
        s = settings or load_settings(root)
        c = s.get("cogs") or {}
        bom = _read_csv(root / (c.get("source") or "inputs/bom.csv"))
        rec = _read_csv(root / (c.get("recipes") or "inputs/sku_recipe.csv"))
        return cls(bom, rec, _f(c.get("part_order_packaging")))

    def match(self, *names, partial: bool = False) -> str | None:
        """The recipe whose product_match is (case-insensitively) inside one of the names; the longest wins.
        partial=True (the calculator) also accepts a name that is part of exactly one product_match."""
        low = tuple(str(n or "").strip().lower() for n in names if n and str(n).strip())
        key = (low, partial)
        if key in self._hits:
            return self._hits[key]
        found = next((k for k, kl in self._lkeys if any(kl in n for n in low)), None)
        if found is None and partial:
            hits = [k for k, kl in self._lkeys if any(n in kl for n in low)]
            found = hits[0] if len(hits) == 1 else None
        self._hits[key] = found
        return found

    def short_name(self, name, title=None) -> str:
        k = self.match(name, title)
        if k and self.products[k]["is_kit"]:
            return "Kit"
        label = str(k or title or name or "").strip()
        return label if len(label) <= 40 else label[:39] + "…"

    def group_of(self, name, title=None) -> str:
        k = self.match(name, title)
        if not k:
            return ""
        p = self.products[k]
        return "Kit" if p["is_kit"] else ("Free item" if not p["components"] else "Parts")

    def price(self, lines: list[tuple], partial: bool = False) -> dict:
        """lines: [(names, qty)] with names a string or a list of strings (line name, product title).
        Returns {lines, packaging, total, has_kit, unmatched}."""
        out, has_kit, unmatched = [], False, []
        for names, qty in lines:
            names = [names] if isinstance(names, str) else list(names)
            qty = _f(qty)
            k = self.match(*names, partial=partial)
            label = next((n for n in names if n), "")
            if k is None:
                unmatched.append(label)
                out.append({"product": label, "match": None, "qty": qty, "unit_cogs": 0.0, "cogs": 0.0, "is_kit": False,
                            "components": []})
                continue
            p = self.products[k]
            has_kit = has_kit or (p["is_kit"] and qty > 0)
            out.append({"product": label, "match": k, "qty": qty, "unit_cogs": p["unit"], "cogs": p["unit"] * qty,
                        "is_kit": p["is_kit"],
                        "components": [{"component": c, "qty": q * qty, "unit_cost": self.unit_cost.get(c, 0.0),
                                        "cost": self.unit_cost.get(c, 0.0) * q * qty} for c, q in p["components"]]})
        pack = self.packaging if (out and not has_kit) else 0.0
        return {"lines": out, "packaging": pack, "total": sum(x["cogs"] for x in out) + pack, "has_kit": has_kit,
                "unmatched": unmatched}

    def table(self) -> dict:
        return {
            "bom": [{"component": b["component"], "unit": b["unit"], "unit_cost": _r(b["unit_cost"]),
                     "pieces_per_kit": b["pieces_per_kit"], "kit_line_cost": _r(b["unit_cost"] * b["pieces_per_kit"]),
                     "valid_from": b["valid_from"], "source": b["source"]} for b in self.bom],
            "kit_cost": _r(self.kit_cost),
            "part_order_packaging": _r(self.packaging),
            "recipes": [{"product": k, "is_kit": p["is_kit"], "unit_cogs": _r(p["unit"]), "unknown_components": p["unknown"],
                         "components": [{"component": c, "qty": q, "unit_cost": _r(self.unit_cost.get(c, 0.0)),
                                         "cost": _r(self.unit_cost.get(c, 0.0) * q)} for c, q in p["components"]]}
                        for k, p in self.products.items()],
        }


def price_items(root: Path, items: list[dict]) -> dict:
    """COGS of a hypothetical order: items [{product, qty}] -> {lines, packaging, total} (ex GST, rounded)."""
    c = Costing.load(Path(root))
    res = c.price([(str(i.get("product") or ""), i.get("qty", 1)) for i in items or []], partial=True)
    return {"lines": [{**ln, "unit_cogs": _r(ln["unit_cogs"]), "cogs": _r(ln["cogs"]),
                       "components": [{**x, "unit_cost": _r(x["unit_cost"]), "cost": _r(x["cost"])} for x in ln["components"]]}
                      for ln in res["lines"]],
            "packaging": _r(res["packaging"]), "total": _r(res["total"]), "has_kit": res["has_kit"],
            "unmatched": res["unmatched"]}


# ------------------------------------------------------------------ GST helpers

class Tax:
    def __init__(self, s: dict):
        g = s.get("gst") or {}
        self.rate = _f(g.get("rate", 0.18))
        self.registered = bool(g.get("registered", True))
        self.incl = bool(g.get("prices_include_gst", True))
        self.itc_on = set(g.get("input_credit_on") or [])
        self.show = g.get("show") or {}
        self.ship_incl = bool(g.get("shipping_rates_include_gst", False))
        self.ads_on_top = bool(g.get("ads_gst_billed_on_top", True))

    def output(self, collected: float, shop_tax: float = 0.0) -> float:
        """GST inside what the customer paid."""
        if not self.registered:
            return 0.0
        if self.incl:
            return collected * self.rate / (1 + self.rate)
        return shop_tax

    def cost(self, ex: float, kind: str, gst: float | None = None) -> tuple[float, float, float]:
        """(shown in P&L, input credit, credited-but-shown). gst defaults to ex x rate."""
        g = ex * self.rate if gst is None else gst
        itc = g if (self.registered and kind in self.itc_on) else 0.0
        after = self.show.get(kind, "before_gst") == "after_gst" or itc == 0.0
        shown = ex + g if after else ex
        return shown, itc, (itc if after else 0.0)

    def credited(self, kind: str) -> bool:
        return self.registered and kind in self.itc_on

    def econ(self, ex: float, kind: str) -> float:
        """What a cost really costs the business: before GST when its GST is credited, else with GST."""
        return ex if self.credited(kind) else ex * (1 + self.rate)

    def ship_ex(self, amount: float) -> float:
        """A courier figure (passbook / shipment charge) before GST."""
        return amount / (1 + self.rate) if self.ship_incl else amount

    def ship_cash(self, amount: float) -> float:
        """The cash a courier figure took from the wallet."""
        return amount if self.ship_incl else amount * (1 + self.rate)


# ------------------------------------------------------------------ loading the landed inputs

_ORDERS_CACHE: dict = {}   # the three order files, parsed once per version (a large store has hundreds of thousands)


def _stamp(p: Path):
    try:
        st = p.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _load_orders(root: Path) -> tuple[list[dict], dict[str, list[dict]], dict[str, dict]]:
    """Read-only for callers: the same lists and dicts come back while the files are unchanged."""
    inp = Path(root) / "inputs"
    key = str(inp.resolve())
    sig = tuple(_stamp(inp / n) for n in ("orders.csv", "order_lines.csv", "shipments.csv"))
    hit = _ORDERS_CACHE.get(key)
    if hit and hit[0] == sig:
        return hit[1]
    hit = None
    _ORDERS_CACHE.clear()   # one brand at a time, and let go of the old copy before reading the new one
    res = _load_orders_files(inp)
    _ORDERS_CACHE[key] = (sig, res)
    return res


class _Row(Mapping):
    """One CSV row, read-only. It answers like csv.DictReader's dict (get, [], in, keys, items) but keeps its values in
    a tuple and shares the column names with every other row of its file: about a fifth of a dict's memory. A large
    store's order files are close to two million rows, so this is the difference between ~0.6 GB and ~3 GB held."""
    __slots__ = ("_ix", "_v")

    def __init__(self, ix: dict[str, int], values: tuple):
        self._ix = ix
        self._v = values

    def __getitem__(self, k):
        i = self._ix[k]
        return self._v[i] if i < len(self._v) else None   # a short row: csv.DictReader fills the rest with None

    def get(self, k, default=None):
        i = self._ix.get(k)
        if i is None:
            return default
        return self._v[i] if i < len(self._v) else None

    def __iter__(self):
        return iter(self._ix)

    def __len__(self):
        return len(self._ix)

    def __repr__(self):
        return f"_Row({dict(self)!r})"


_ORDER_FIELDS = (
    "applied_weight", "awb", "awb_count", "charged_weight", "cod_charged", "cod_quote", "cod_remit", "cod_remit_ex",
    "cod_reversed", "cogs", "cogs_ex", "cogs_full", "cogs_recovered", "collected", "contribution", "courier", "date",
    "delivered_date", "discount_counted", "est_revenue", "excluded", "excluded_reason", "financial_status",
    "fulfillment_status", "gateway", "gateway_basis", "gateway_ex", "gateway_gst", "gross", "gross_counted", "gst",
    "gst_saved", "gw", "has_ledger", "has_ship_fact", "inv_out", "is_kit_order", "itc_cogs", "itc_gateway",
    "itc_platform", "itc_ship", "kits", "ledger_rows", "mode", "month", "name", "net_revenue", "order_id", "outcome",
    "owner_discount", "p_rto", "packaging_lost", "platform", "platform_alloc", "platform_ex", "platform_gst", "products",
    "refunded", "reserve", "reshipments", "returns", "rto_date", "rto_quote", "rto_shipments", "sf", "ship_basis",
    "ship_date", "ship_est", "ship_est_ex", "ship_ex", "ship_fact", "ship_fwd_fact", "ship_fwd_shown", "ship_k",
    "ship_note", "ship_notes", "ship_part_ex", "ship_part_shown", "ship_rto_fact", "ship_rto_shown", "ship_shown",
    "ship_source", "shop_tax", "sr_status", "state", "status", "tags", "units", "w_acc", "w_rej", "w_rev", "w_rto",
    "weight_extra", "zone",
)


class _Order:
    """One order's working record while the report is built. It behaves like the dict it replaced (o["k"], o["k"] = v,
    get, in, update, items) but keeps its fields in fixed slots: ~0.8 KB instead of ~4.5 KB a dict of ~95 keys takes.
    A large store builds 400,000+ of these, twice per report. A field not listed above still works (it goes in the
    rarely used __dict__), so the list only decides how compact a record is, never whether the report runs."""
    __slots__ = _ORDER_FIELDS + ("__dict__",)

    def __init__(self, fields: dict):
        for k, v in fields.items():
            setattr(self, k, v)

    def __getitem__(self, k):
        try:
            return getattr(self, k)
        except AttributeError:
            raise KeyError(k) from None

    def __setitem__(self, k, v):
        setattr(self, k, v)

    def __contains__(self, k):
        return hasattr(self, k)

    def get(self, k, default=None):
        return getattr(self, k, default)

    def update(self, other=(), **kw):
        for k, v in (other.items() if hasattr(other, "items") else other):
            setattr(self, k, v)
        for k, v in kw.items():
            setattr(self, k, v)

    def setdefault(self, k, default=None):
        if not hasattr(self, k):
            setattr(self, k, default)
        return getattr(self, k)

    def keys(self):
        return [k for k in _ORDER_FIELDS if hasattr(self, k)] + list(self.__dict__)

    def __iter__(self):
        return iter(self.keys())

    def __len__(self):
        return len(self.keys())

    def items(self):
        return [(k, getattr(self, k)) for k in self.keys()]

    def values(self):
        return [getattr(self, k) for k in self.keys()]

    def __repr__(self):
        return f"_Order({dict(self.items())!r})"


def _read_rows(path: Path) -> list[_Row]:
    """_read_csv for the big order files: compact read-only rows, and one copy of each repeated value (payment
    modes, statuses, dates, SKUs, prices) instead of one per row."""
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rd = csv.reader(fh)
        head = next(rd, None)
        if not head:
            return []
        ix: dict[str, int] = {}
        for i, name in enumerate(head):
            ix.setdefault(name, i)   # a repeated column name: csv.DictReader keeps the last; rare enough to ignore
        n = len(head)
        pool: dict[str, str] = {}
        keep = pool.setdefault
        out = []
        for row in rd:
            if not row:
                continue   # csv.DictReader skips blank lines too
            out.append(_Row(ix, tuple(keep(v, v) for v in row[:n])))
    return out


def _load_orders_files(inp: Path) -> tuple[list[_Row], dict[str, list[_Row]], dict[str, _Row]]:
    orders = _read_rows(inp / "orders.csv")
    lines: dict[str, list[_Row]] = {}
    for ln in _read_rows(inp / "order_lines.csv"):
        lines.setdefault(str(ln.get("order_id")), []).append(ln)
    ships = {str(r.get("order_id")): r for r in _read_rows(inp / "shipments.csv")}
    return orders, lines, ships


def _live_today(root: Path) -> dict | None:
    """Today's numbers so far from the warehouse's live_today table (core/console/live_today.today_data)."""
    try:
        from core.console import live_today
        return live_today.today_data(Path(root))
    except Exception:
        return None


def _load_meta(root: Path) -> list[tuple[date, float]]:
    by_day: dict[date, float] = {}
    for r in _iter_csv(Path(root) / "meta" / "insights_account_daily.csv"):
        d = _d(r.get("date_start") or r.get("date"))
        if d:
            by_day[d] = by_day.get(d, 0.0) + _f(r.get("spend"))
    # Keep today's Meta spend synced 1-to-1 with Overview & Ads Manager when today's numbers (warehouse live_today) are fresher
    snap = _live_today(root)
    if snap:
        try:
            snap_day = _d(snap.get("date")) if isinstance(snap, dict) else None
            if snap_day == date.today():
                from core.console import live_today
                lm = live_today.reconcile_snapshot_meta(snap.get("meta"), snap.get("campaigns"))
                live_spend = _f(lm.get("spend"))
                if live_spend > by_day.get(snap_day, 0.0):
                    by_day[snap_day] = live_spend
        except (OSError, ValueError):
            pass
    return sorted(by_day.items())


def _load_meta_value(root: Path) -> list[tuple[date, float, float]]:
    """[(date, purchases, purchase_value)] Meta's own pixel counts (never used as revenue; only to read what value Meta
    records per purchase, the base of its ROAS)."""
    by_day: dict[date, list[float]] = {}
    for r in _iter_csv(Path(root) / "meta" / "insights_account_daily.csv"):
        d = _d(r.get("date_start") or r.get("date"))
        if d:
            cur = by_day.setdefault(d, [0.0, 0.0])
            cur[0] += _f(r.get("purchases"))
            cur[1] += _f(r.get("purchase_value"))
    snap = _live_today(root)
    if snap:
        try:
            snap_day = _d(snap.get("date")) if isinstance(snap, dict) else None
            if snap_day == date.today():
                from core.console import live_today
                lm = live_today.reconcile_snapshot_meta(snap.get("meta"), snap.get("campaigns"))
                lp, lv = _f(lm.get("purchases")), _f(lm.get("revenue"))
                cur = by_day.get(snap_day, [0.0, 0.0])
                if lp > cur[0] or lv > cur[1]:
                    by_day[snap_day] = [lp, lv]
        except (OSError, ValueError):
            pass
    return sorted((d, v[0], v[1]) for d, v in by_day.items())


LEDGER_CATS = ("forward_freight", "cod_fee", "cod_fee_reversed", "cancel_credit", "awb_reassign_reversal",
               "weight_extra_forward", "weight_extra_rto", "rto_freight")


def _load_ledger(root: Path) -> list[dict] | None:
    """inputs/shipping_ledger.csv (the courier wallet passbook, landed by founder_ingest) or None when absent."""
    p = Path(root) / "inputs" / "shipping_ledger.csv"
    if not p.exists():
        return None
    out = []
    for r in _iter_csv(p):
        if r.get("category") not in LEDGER_CATS:
            continue
        d = _d(r.get("date"))
        out.append({"date": d, "order_id": str(r.get("order_id") or ""), "reship": _true(r.get("reship")),
                    "awb": str(r.get("awb") or ""), "category": r["category"], "amount": _f(r.get("amount")),
                    "dispute": str(r.get("dispute") or "")})
    return out


def _load_remits(root: Path) -> list[dict]:
    out = []
    for r in _iter_csv(Path(root) / "inputs" / "cod_remittances.csv"):
        d = _d(r.get("date"))
        if d:
            out.append({"date": d, "cod_payable": _f(r.get("cod_payable")), "deduction": _f(r.get("deduction")),
                        "moved_to_wallet": _f(r.get("moved_to_wallet")), "reversal": _f(r.get("reversal")),
                        "remitted": _f(r.get("remitted"))})
    return sorted(out, key=lambda x: x["date"])


def _load_gateway(root: Path, known: set[str]) -> dict[str, dict]:
    """inputs/gateway_ledger.csv (a payment gateway payments export) -> {order_id: {fee_ex, fee_gst, amount, n}}.
    Columns (any case): payment id, an order reference (order_id / order_reference / receipt / notes / description),
    amount, fee (the gateway's total fee, GST included), tax (the GST inside fee), method, created_at, status. Rows whose
    status says failed are skipped; amounts in rupees."""
    p = Path(root) / "inputs" / "gateway_ledger.csv"
    out: dict[str, dict] = {}
    for r in _iter_csv(p):
        low = {str(k).strip().lower(): v for k, v in r.items() if k}
        if "fail" in str(low.get("status") or "").lower():
            continue
        ref = " ".join(str(low.get(k) or "") for k in ("order_id", "order_reference", "order_receipt", "receipt", "notes",
                                                      "description", "order"))
        oid = next((x for x in re.findall(r"\d+", ref) if x in known), None)
        if not oid:
            continue
        fee, tx = _f(low.get("fee")), _f(low.get("tax"))
        g = out.setdefault(oid, {"fee_ex": 0.0, "fee_gst": 0.0, "amount": 0.0, "n": 0})
        g["fee_ex"] += fee - tx
        g["fee_gst"] += tx
        g["amount"] += _f(low.get("amount"))
        g["n"] += 1
    return out


def _service_span(text: str) -> tuple[date, date] | None:
    """Parse 'YYYY-MM-DD..YYYY-MM-DD' into (start_date, end_date), or None when absent/invalid."""
    s = str(text or "").strip()
    if ".." not in s:
        return None
    a, b = s.split("..", 1)
    d1, d2 = _d(a), _d(b)
    if d1 and d2 and d1 <= d2:
        return (d1, d2)
    return None


def _load_platform(root: Path) -> list[dict]:
    """inputs/platform_billing.csv (the store platform's bills, landed by founder_ingest): [{date, category (plan,
    plan_credit, transaction_fee, app), amount, invoice, paid_on (None = on the upcoming bill), service_span,
    description}]. A plan_credit with no service_period inherits the service_span of the matching plan on the same
    invoice (or date) so credited subscriptions net cleanly across the billing cycle."""
    out = []
    for r in _iter_csv(Path(root) / "inputs" / "platform_billing.csv"):
        d = _d(r.get("date"))
        if d and r.get("category") in ("plan", "plan_credit", "transaction_fee", "app"):
            out.append({"date": d, "category": r["category"], "amount": _f(r.get("amount")), "paid_on": _d(r.get("paid_on")),
                        "invoice": str(r.get("invoice") or "").strip(),
                        "service_span": _service_span(r.get("service_period") or ""),
                        "rate": _f(r.get("rate")), "description": str(r.get("description") or "")})
    plan_by_inv = {r["invoice"]: r["service_span"] for r in out if r["category"] == "plan" and r["invoice"] and r["service_span"]}
    plan_by_day = {r["date"]: r["service_span"] for r in out if r["category"] == "plan" and r["service_span"]}
    for r in out:
        if r["category"] == "plan_credit" and not r["service_span"]:
            r["service_span"] = plan_by_inv.get(r["invoice"]) or plan_by_day.get(r["date"])
    return sorted(out, key=lambda x: x["date"])


def _products_from_text(text: str) -> list[tuple[str, float]]:
    out = []
    for part in str(text or "").split(";"):
        m = re.match(r"^\s*(.*?)\s*×\s*([0-9.]+)\s*$", part)
        if m:
            out.append((m.group(1), _f(m.group(2))))
    return out


# ------------------------------------------------------------------ the engine

def _ledger_summary(ledger: list[dict] | None, end: date) -> dict[str, dict]:
    """{order_id: {category sums..., w_acc, w_rej, rows, first, awbs}} from the passbook rows up to end."""
    out: dict[str, dict] = {}
    for r in ledger or []:
        if r["date"] and r["date"] > end:
            continue
        g = out.setdefault(r["order_id"], {**{c: 0.0 for c in LEDGER_CATS}, "w_acc": 0.0, "w_rej": 0.0, "rows": [],
                                           "first": None, "awbs": set()})
        g[r["category"]] += r["amount"]
        if r["category"] == "weight_extra_forward":
            g["w_acc" if r["dispute"] == "accepted" else "w_rej"] += r["amount"]
        g["rows"].append(r)
        g["awbs"].add(r["awb"])
        if r["date"] and (g["first"] is None or r["date"] < g["first"]):
            g["first"] = r["date"]
    return out


def _order_rows(root: Path, s: dict, tax: Tax, costing: Costing, end: date, warnings: list[str],
                ledger_by: dict[str, dict] | None = None, gateway_by: dict[str, dict] | None = None) -> list[dict]:
    """Every order with its outcome and facts (before expected values)."""
    ledger_by = ledger_by or {}
    gateway_by = gateway_by or {}
    orders, lines, ships = _load_orders(root)
    pr = s.get("pricing") or {}
    disc = _f(pr.get("prepaid_discount_per_order"))
    disc_to = str(pr.get("prepaid_discount_applies_to") or "all_prepaid_orders")
    ret = s.get("returns") or {}
    stale_days = int(ret.get("stale_unshipped_days") or 21)
    out = []
    unmatched: dict[str, int] = {}
    for o in orders:
        when = str(o.get("created_at") or "")
        d = _d(when)
        if d is None or d > end:
            continue
        oid = str(o.get("order_id"))
        sh = ships.get(oid) or {}
        mode = (o.get("payment_mode") or sh.get("payment_mode") or "").lower() or "prepaid"
        gross = _f(o.get("gross_total"))
        ols = lines.get(oid) or []
        if ols:
            items = [([ln.get("product_name"), ln.get("product_type")], ln.get("quantity")) for ln in ols]
        else:
            items = [([n], q) for n, q in _products_from_text(o.get("products"))]
        pc = costing.price(items)
        excluded = _true(o.get("owner_test")) or bool(o.get("excluded_reason"))
        cancelled = _true(o.get("cancelled")) or _true(sh.get("cancelled"))
        status = (sh.get("status") or "").lower()
        awb = (sh.get("awb") or "").strip()
        ship_cost = sh.get("shipping_cost", "")
        lg = ledger_by.get(oid)
        has_cost = ship_cost not in ("", None) or bool(lg)
        if lg:  # the courier's wallet passbook: what was really billed for this order (it wins over the shipment)
            sf = {"fwd": lg["forward_freight"] + lg["awb_reassign_reversal"] + lg["cancel_credit"],
                  "cod": lg["cod_fee"] + lg["cod_fee_reversed"], "wt": lg["weight_extra_forward"] + lg["weight_extra_rto"],
                  "rto": lg["rto_freight"]}
            cod_charged, cod_reversed = lg["cod_fee"], lg["cod_fee_reversed"]
            w_acc, w_rej, w_rto = lg["w_acc"], lg["w_rej"], lg["weight_extra_rto"]
            src = "ledger"
        else:
            sf = {"fwd": _f(sh.get("freight_fwd")), "cod": _f(sh.get("cod_fee")),
                  "wt": _f(sh.get("weight_extra")) + _f(sh.get("weight_extra_rto")), "rto": _f(sh.get("rto_freight"))}
            cod_charged, cod_reversed = max(0.0, sf["cod"]), min(0.0, sf["cod"])
            w_acc, w_rej, w_rto = 0.0, _f(sh.get("weight_extra")), _f(sh.get("weight_extra_rto"))
            src = "shipment" if has_cost else "none"
        fwd = sf["fwd"] + sf["cod"] + sf["wt"]
        rto_f = sf["rto"]
        if excluded:
            outcome = "excluded"
        elif cancelled and not awb:
            outcome = "cancelled"
        elif cancelled:
            outcome = "cancelled"  # cancelled after a label: the charge still counts below
        elif status in ("rto", "returned", "chargeback") and _f(sh.get("reshipments")) == 0:
            outcome = "rto"
        elif status == "lost":
            outcome = "lost"
        elif status == "delivered":
            outcome = "delivered"
        elif not awb and (end - d).days > stale_days:
            outcome = "stale"
        else:
            outcome = "open"
        is_kit_order = pc["has_kit"]
        owner_disc = 0.0
        if mode == "prepaid" and outcome in COUNTED and disc > 0 and (disc_to != "kit_orders" or is_kit_order):
            owner_disc = min(disc, gross)
        if outcome in COUNTED:
            for u in pc["unmatched"]:
                unmatched[u] = unmatched.get(u, 0) + 1
        kits = sum(ln["qty"] for ln in pc["lines"] if ln["is_kit"])
        out.append(_Order({
            "order_id": oid, "name": o.get("order_name") or f"#{oid}", "date": d, "month": _month(d), "mode": mode,
            "gross": gross, "owner_discount": owner_disc, "shop_tax": _f(o.get("tax")),
            "collected": max(0.0, gross - owner_disc - (_f(o.get("refunded")) if outcome in COUNTED else 0.0)),
            "excluded": excluded, "excluded_reason": o.get("excluded_reason") or "", "outcome": outcome,
            "status": status or ("cancelled" if cancelled else "unshipped"), "sr_status": sh.get("raw_status") or "",
            "products": o.get("products") or "", "units": _f(o.get("units")), "kits": kits, "is_kit_order": is_kit_order,
            "cogs_full": pc["total"], "state": (sh.get("state") or o.get("state") or "").strip(),
            "zone": sh.get("zone") or "", "courier": sh.get("courier") or "", "awb": awb,
            "has_ship_fact": has_cost and (bool(lg) or not _true(sh.get("freight_missing"))), "ship_fwd_fact": fwd,
            "ship_rto_fact": rto_f, "sf": sf, "ship_source": src, "has_ledger": bool(lg),
            "ledger_rows": (lg or {}).get("rows", []), "awb_count": len((lg or {}).get("awbs", ())),
            "cod_charged": cod_charged, "cod_reversed": cod_reversed, "w_acc": w_acc, "w_rej": w_rej, "w_rto": w_rto,
            "cod_quote": _f(sh.get("cod_quote")), "gw": gateway_by.get(oid),
            "weight_extra": w_acc + w_rej + w_rto, "applied_weight": _f(sh.get("applied_weight")),
            "charged_weight": _f(sh.get("charged_weight")), "rto_quote": _f(sh.get("rto_quote")),
            "rto_shipments": int(_f(sh.get("rto_shipments"))), "reshipments": int(_f(sh.get("reshipments"))),
            "delivered_date": _d(sh.get("delivered_date")), "rto_date": _d(sh.get("rto_date")),
            "ship_date": _d(sh.get("ship_date")) or (lg or {}).get("first"), "financial_status": o.get("financial_status") or "",
            "fulfillment_status": o.get("fulfillment_status") or "", "tags": o.get("tags") or "",
            "refunded": _f(o.get("refunded")),
        }))
    for u, n in sorted(unmatched.items()):
        warnings.append(f"No recipe matches the product '{u}' ({n} order(s)); its COGS is counted as 0. Add it to "
                        "inputs/sku_recipe.csv.")
    return out


def _rto_rates(rows: list[dict], s: dict, end: date) -> dict:
    ret = s.get("returns") or {}
    look = int(ret.get("lookback_days") or 120)
    need = int(ret.get("min_finished_orders") or 10)
    fb = ret.get("fallback_rto_rate") or {}
    out = {}
    for m in MODES:
        fin = rto = dlv = opn = 0
        for o in rows:
            if o["mode"] != m or o["outcome"] not in COUNTED or (end - o["date"]).days > look:
                continue
            went_rto = o["outcome"] in ("rto", "lost") or o["rto_shipments"] > 0
            if went_rto:
                rto += 1
                fin += 1
            elif o["outcome"] == "delivered":
                dlv += 1
                fin += 1
            else:
                opn += 1
        obs = rto / fin if fin else None
        used = obs if (obs is not None and fin >= need) else _f(fb.get(m, 0.0))
        out[m] = {"mode": m, "finished": fin, "delivered": dlv, "rto": rto, "open": opn,
                  "observed_rate": obs, "used_rate": used,
                  "basis": "fact" if (obs is not None and fin >= need) else "estimate",
                  "note": (f"observed over {fin} finished orders in the last {look} days" if fin >= need else
                           f"only {fin} finished orders in the last {look} days (need {need}); fallback rate used")}
    return out


class ShipStats:
    """What the brand's own courier bills say, used for estimates: forward freight by payment mode and zone, how often
    and how much a COD fee is billed, whether COD fees post late, and what one return to origin costs."""

    def __init__(self, rows: list[dict], s: dict, end: date, ledger_on: bool):
        se = s.get("shipping_estimate") or {}
        self.win = int(se.get("window_days") or 14)
        up = se.get("remote_state_uplift") or {}
        self.remote = {str(x).strip().lower() for x in up.get("states") or []}
        self.upct = _f(up.get("uplift_pct"))
        self.ledger_on = ledger_on
        live = [o for o in rows if o["outcome"] not in ("excluded",)]
        self.facts = [o for o in live if o["has_ship_fact"] and o["sf"]["fwd"] > 0]
        self.recent = [o for o in self.facts if (end - (o["ship_date"] or o["date"])).days < self.win]
        # COD fee: share of shipped COD orders the courier billed one, and the average fee billed
        cod_shipped = [o for o in live if o["mode"] == "cod" and o["has_ledger"] and o["sf"]["fwd"] > 0]
        billed = [o for o in cod_shipped if o["cod_charged"] > 0]
        self.cod_n, self.cod_billed_n = len(cod_shipped), len(billed)
        self.cod_share = (len(billed) / len(cod_shipped)) if cod_shipped else (0.0 if ledger_on else 1.0)
        self.cod_avg = (sum(o["cod_charged"] for o in billed) / len(billed)) if billed else 0.0
        self.cod_rate = (sum(o["cod_charged"] / o["gross"] for o in billed if o["gross"]) / len(billed)) if billed else 0.0
        self.by_courier: dict[str, tuple[float, int]] = {}
        for c in {o["courier"] for o in cod_shipped}:
            xs = [o for o in cod_shipped if o["courier"] == c]
            self.by_courier[c] = (sum(1 for o in xs if o["cod_charged"] > 0) / len(xs), len(xs))
        # do COD fees post after the forward freight? (days between an AWB's first freight row and its COD row)
        late = n_c = 0
        for o in live:
            first_f: dict[str, date] = {}
            for r in o["ledger_rows"]:
                if r["category"] == "forward_freight" and r["date"]:
                    first_f[r["awb"]] = min(first_f.get(r["awb"], r["date"]), r["date"])
            for r in o["ledger_rows"]:
                if r["category"] == "cod_fee" and r["date"]:
                    n_c += 1
                    f0 = first_f.get(r["awb"])
                    if f0 and (r["date"] - f0).days > 1:
                        late += 1
        self.cod_rows, self.cod_late = n_c, late
        self.late_share = late / n_c if n_c else 0.0
        # one return to origin: return freight + return weight charge, from the bills
        rto = [o for o in live if o["sf"]["rto"] > 0]
        self.rto_n = len(rto)
        self.rto_avg = sum(o["sf"]["rto"] + o["w_rto"] for o in rto) / len(rto) if rto else 0.0

    def _avg(self, pool, mode=None, zone=None):
        xs = [o["sf"]["fwd"] for o in pool if (mode is None or o["mode"] == mode) and (zone is None or o["zone"] == zone)]
        return (sum(xs) / len(xs), len(xs)) if xs else (None, 0)

    def fwd(self, o) -> tuple[float, str]:
        """Forward freight for an order with no bill yet."""
        for pool, label in ((self.recent, f"last {self.win} days"), (self.facts, "all time")):
            for mode, zone, how in ((o["mode"], o["zone"] or None, "payment mode and zone"), (o["mode"], None, "payment mode"),
                                    (None, None, "all orders")):
                if how == "payment mode and zone" and zone is None:
                    continue
                v, n = self._avg(pool, mode, zone)
                if v is not None:
                    note = f"average forward freight of {n} {label} by {how}"
                    if o["state"].strip().lower() in self.remote and self.upct:
                        v *= 1 + self.upct
                        note += f", +{self.upct:.0%} remote state"
                    return v, note
        return 0.0, "no shipping history to estimate from"

    def cod_expected(self, o) -> tuple[float, str]:
        """Expected COD fee (courier units, before the P(delivered) weight) for a COD order with no fee billed yet."""
        if not self.ledger_on:
            if o["cod_quote"] > 0:
                return o["cod_quote"], "the courier's COD charge quote (no wallet passbook to check it against)"
            return 0.0, ""
        if o["has_ledger"] and o["sf"]["fwd"] > 0:  # shipped: a fee only comes if this courier posts it late
            return (self.late_share * self.cod_avg,
                    f"{self.cod_late} of {self.cod_rows} COD fees were billed after the freight; none expected"
                    if not self.cod_late else f"{self.cod_late} of {self.cod_rows} COD fees were billed after the freight")
        share, n = self.by_courier.get(o["courier"], (None, 0))
        if share is None or n < 3:
            share, n, who = self.cod_share, self.cod_n, "all couriers"
        else:
            who = o["courier"]
        fee = self.cod_rate * o["gross"] if self.cod_rate else self.cod_avg
        return share * fee, f"{who}: a COD fee was billed on {share:.0%} of {n} shipped COD orders, averaging {self.cod_rate:.2%} of the order"

    def rto_cost(self, o) -> tuple[float, str]:
        if self.rto_avg > 0:
            return self.rto_avg, f"average return freight of {self.rto_n} returned shipments"
        if o["rto_quote"] > 0:
            return o["rto_quote"], "the courier's return freight quote"
        return 0.0, "no return freight seen yet"

    def describe(self) -> dict:
        return {"cod_fee_billed_share": _r(self.cod_share, 4), "cod_orders_shipped": self.cod_n,
                "cod_orders_billed_a_fee": self.cod_billed_n, "cod_fee_avg": _r(self.cod_avg),
                "cod_fee_avg_pct_of_order": _r(self.cod_rate, 4), "cod_fee_rows": self.cod_rows,
                "cod_fee_rows_billed_late": self.cod_late, "rto_shipments": self.rto_n, "rto_cost_avg": _r(self.rto_avg),
                "window_days": self.win, "basis": "courier units as billed (see gst.shipping_rates_include_gst)"}


def _ship_estimator(rows: list[dict], s: dict, end: date, ledger_on: bool = False) -> ShipStats:
    return ShipStats(rows, s, end, ledger_on)


SHIP_PARTS = ("fwd", "cod", "wt", "rto")


def _economics(rows: list[dict], s: dict, tax: Tax, rates: dict, end: date, stats: ShipStats,
               platform_billed: bool = False) -> None:
    """Adds expected revenue, costs and contribution to every row (in place). Shipping is kept in four parts (forward
    freight, COD fee, weight-dispute charges, return freight), each split into what the courier billed (fact) and what
    is still expected (estimate)."""
    ret = s.get("returns") or {}
    recovered = bool(ret.get("rto_product_recovered", True))
    loss = _f(ret.get("rto_restock_loss_pct"))
    gw = s.get("payment_gateway") or {}
    fee_pct, fee_gst = _f(gw.get("fee_pct")), _f(gw.get("fee_gst", tax.rate))
    pf = s.get("platform_fee") or {}
    pf_pct, pf_gst, pf_to = _f(pf.get("fee_pct")), _f(pf.get("fee_gst", tax.rate)), str(pf.get("applies_to") or "prepaid")
    for o in rows:
        oc = o["outcome"]
        z = dict(p_rto=0.0, w_rev=0.0, net_revenue=0.0, gst=0.0, gst_saved=0.0, returns=0.0, cogs_ex=0.0, cogs=0.0,
                 cogs_recovered=0.0, itc_cogs=0.0, inv_out=0.0, gateway_gst=0.0, ship_ex=0.0, ship_shown=0.0,
                 itc_ship=0.0, reserve=0.0, gateway_ex=0.0, gateway=0.0, itc_gateway=0.0, gateway_basis="none",
                 platform_ex=0.0, platform=0.0, platform_gst=0.0, itc_platform=0.0, ship_basis="fact", ship_note="",
                 ship_est_ex=0.0, contribution=0.0, est_revenue=0.0, gross_counted=0.0, discount_counted=0.0,
                 packaging_lost=0.0)
        o.update(z)
        o["ship_fact"] = {k: 0.0 for k in SHIP_PARTS}   # courier units as billed
        o["ship_est"] = {k: 0.0 for k in SHIP_PARTS}
        o["ship_notes"] = {}
        if oc in ("excluded", "stale"):
            _finish(o, tax)
            continue
        if o["has_ship_fact"]:
            o["ship_fact"] = dict(o["sf"])
        if oc == "cancelled":
            _finish(o, tax)
            continue
        full_gst = tax.output(o["collected"], o["shop_tax"] * (o["collected"] / o["gross"]) if o["gross"] else 0.0)
        full_net = o["collected"] - full_gst if tax.registered else o["collected"]
        if oc == "delivered":
            p_rto, w = 0.0, 1.0
        elif oc in ("rto", "lost"):
            p_rto, w = 1.0, 0.0
        else:
            p_rto = rates.get(o["mode"], {}).get("used_rate", 0.0)
            w = 1.0 - p_rto
        o["p_rto"], o["w_rev"] = p_rto, w
        o["gross_counted"], o["discount_counted"] = o["gross"], o["owner_discount"]
        o["net_revenue"], o["gst"] = full_net * w, full_gst * w
        o["gst_saved"] = full_gst * (1 - w)
        o["returns"] = o["collected"] * (1 - w) + (o["gross"] - o["owner_discount"] - o["collected"])
        if oc == "open":
            o["est_revenue"] = o["net_revenue"]
        # COGS: goods kept by the customer, plus what cannot be resold from a return (recovered stock comes back).
        if oc == "lost" or not recovered:
            o["cogs_ex"] = o["cogs_full"]
            o["packaging_lost"] = o["cogs_full"] * (1 - w)
            o["cogs_recovered"] = 0.0
        else:
            o["cogs_ex"] = o["cogs_full"] * w + o["cogs_full"] * (1 - w) * loss
            o["packaging_lost"] = o["cogs_full"] * (1 - w) * loss
            o["cogs_recovered"] = o["cogs_full"] * (1 - w) * (1 - loss)
        est, notes = o["ship_est"], o["ship_notes"]
        # forward freight: the bill, else the brand's recent average
        if not o["has_ship_fact"]:
            v, note = stats.fwd(o)
            est["fwd"], notes["fwd"] = v, note
        # COD fee: billed at label time and reversed when the parcel comes back
        if o["mode"] == "cod":
            if oc in ("rto", "lost"):
                if oc == "rto" and o["cod_charged"] > 0 and o["cod_reversed"] == 0 and o["has_ledger"]:
                    est["cod"], notes["cod"] = -o["cod_charged"], "the courier reverses the COD fee on a return"
            elif o["cod_charged"] > 0:
                if p_rto:
                    est["cod"], notes["cod"] = -p_rto * o["cod_charged"], "COD fee reversed if the parcel comes back"
            else:
                v, note = stats.cod_expected(o)
                if v:
                    est["cod"], notes["cod"] = v * w, note
        # return freight: billed on a return; expected on an open order at the brand's RTO rate
        if oc == "rto" and o["sf"]["rto"] == 0:
            v, note = stats.rto_cost(o)
            est["rto"], notes["rto"] = v, note
        elif oc == "open" and p_rto:
            v, note = stats.rto_cost(o)
            est["rto"], notes["rto"] = p_rto * v, f"{p_rto:.0%} RTO chance x {note}"
        if any(abs(est[k]) > 1e-9 for k in SHIP_PARTS):
            o["ship_basis"] = "fact+estimate" if o["has_ship_fact"] else "estimate"
            o["ship_note"] = "; ".join(f"{k}: {v}" for k, v in notes.items() if v)
        # payment gateway: the gateway's own export when there is one, else the fee rate on what was collected
        if o["gw"]:
            fee, fee_g, o["gateway_basis"] = o["gw"]["fee_ex"], o["gw"]["fee_gst"], "fact"
        elif o["mode"] == "prepaid":
            fee = o["collected"] * fee_pct
            fee_g, o["gateway_basis"] = fee * fee_gst, "estimate"
        else:
            fee = fee_g = 0.0
        # the platform's transaction fee: booked from its bills when they are landed (dated P&L line), else here
        pfee = o["gross"] * pf_pct if (pf_pct and not platform_billed and (pf_to == "all" or o["mode"] == "prepaid")) else 0.0
        _finish(o, tax, fee, fee_g, pfee, pfee * pf_gst)


def _finish(o: dict, tax: Tax, fee: float = 0.0, fee_g: float = 0.0, pfee: float = 0.0, pfee_g: float = 0.0) -> None:
    fact = {k: tax.ship_ex(v) for k, v in o["ship_fact"].items()}
    est = {k: tax.ship_ex(v) for k, v in o["ship_est"].items()}
    o["ship_part_fact_ex"], o["ship_part_est_ex"] = fact, est
    ship_ex = sum(fact.values()) + sum(est.values())
    o["ship_est_ex"] = sum(est.values())
    shown, itc, res = tax.cost(ship_ex, "shipping")
    o["ship_ex"], o["ship_shown"], o["itc_ship"] = ship_ex, shown, itc
    k = (1 + tax.rate) if (tax.show.get("shipping", "before_gst") == "after_gst" or not tax.credited("shipping")) else 1.0
    o["ship_k"] = k
    o["ship_part_shown"] = {p: (fact[p] + est[p]) * k for p in SHIP_PARTS}
    o["ship_part_ex"] = {p: fact[p] + est[p] for p in SHIP_PARTS}
    o["ship_fwd_ex"], o["ship_rto_ex"] = o["ship_part_ex"]["fwd"], o["ship_part_ex"]["rto"]
    # the old two-part view (forward incl. COD fee and weight; return freight) for older readers
    o["ship_fwd_shown"] = (o["ship_part_ex"]["fwd"] + o["ship_part_ex"]["cod"] + o["ship_part_ex"]["wt"]) * k
    o["ship_rto_shown"] = o["ship_part_ex"]["rto"] * k
    c_shown, c_itc, c_res = tax.cost(o["cogs_ex"], "cogs")
    o["cogs"], o["itc_cogs"] = c_shown, c_itc
    o["inv_out"] = o["cogs_ex"] if c_itc else c_shown
    g_shown, g_itc, g_res = tax.cost(fee, "gateway", fee_g)
    o["gateway_ex"], o["gateway"], o["itc_gateway"], o["gateway_gst"] = fee, g_shown, g_itc, fee_g
    p_shown, p_itc, p_res = tax.cost(pfee, "platform", pfee_g)
    o["platform_ex"], o["platform"], o["itc_platform"], o["platform_gst"] = pfee, p_shown, p_itc, pfee_g
    o["reserve"] = res + c_res + g_res + p_res
    o["contribution"] = o["net_revenue"] - o["cogs"] - o["ship_shown"] - o["gateway"] - o["platform"]


# ------------------------------------------------------------------ statements

IS_LINES = [
    ("gross_sales", "Gross sales (incl. GST)", "revenue", 0), ("discounts", "Owner discounts (prepaid, off-store)", "cost", 1),
    ("returns", "Returns (RTO reversals, incl. GST)", "cost", 1), ("gst_collected", "GST collected", "cost", 1),
    ("net_revenue", "Net revenue", "subtotal", 0), ("cogs", "Cost of goods (BOM, ex GST)", "cost", 1),
    ("gross_profit", "Gross profit", "subtotal", 0),
    ("shipping", "Shipping & fulfilment (courier)", "cost", 1),
    ("ship_forward", "Forward freight (net of AWB re-assign reversals and cancel credits)", "cost", 2),
    ("ship_cod_fee", "COD handling fee (net of reversals on RTO)", "cost", 2),
    ("ship_weight", "Weight-dispute charges (under dispute; owner expects most back)", "cost", 2),
    ("ship_rto", "RTO return freight", "cost", 2),
    ("ship_other", "Courier charges not tied to a real order", "cost", 2),
    ("cod_remittance_fee", "COD remittance fee", "cost", 1),
    ("payment_fees", "Payment gateway fees", "cost", 1), ("platform_fees", "Platform transaction fees", "cost", 1),
    ("contribution", "Contribution", "subtotal", 0),
    ("marketing_meta", "Meta ads (ex GST)", "cost", 1), ("marketing_influencer", "Influencers", "cost", 1),
    ("marketing_other", "Other marketing", "cost", 1), ("contribution_after_marketing", "Contribution after marketing", "subtotal", 0),
    ("opex_employees", "Employees", "cost", 1), ("opex_software", "Software and apps", "cost", 1),
    ("opex_rent", "Rent and utilities", "cost", 1), ("opex_professional", "Professional fees", "cost", 1),
    ("opex_other", "Other opex", "cost", 1), ("opex_one_off", "One-off costs", "cost", 1), ("ebitda", "EBITDA", "subtotal", 0),
    ("depreciation", "Depreciation", "cost", 1), ("profit_before_tax", "Profit before tax", "subtotal", 0),
    ("income_tax", "Income tax provision", "cost", 1), ("net_income", "Net income", "subtotal", 0),
]
SHIP_LINE = {"fwd": "ship_forward", "cod": "ship_cod_fee", "wt": "ship_weight", "rto": "ship_rto"}
SHIP_CHILDREN = ("ship_forward", "ship_cod_fee", "ship_weight", "ship_rto", "ship_other")
OPEX_KEY = {"employees": "opex_employees", "software": "opex_software", "rent_and_utilities": "opex_rent",
            "professional_fees": "opex_professional", "other": "opex_other"}
OPEX_CATS = ("opex_employees", "opex_software", "opex_rent", "opex_professional", "opex_other", "opex_one_off")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")[:40] or "item"


def _opex_items(s: dict) -> list[dict]:
    """founder.yaml opex_items -> [{key, label, parent, amount, gst_included, from}] (each its own P&L line)."""
    out, seen = [], set()
    for it in s.get("opex_items") or []:
        if not isinstance(it, dict) or not str(it.get("name") or "").strip():
            continue
        key = "opex_item_" + _slug(it["name"])
        while key in seen:
            key += "_2"
        seen.add(key)
        cat = str(it.get("category") or "other")
        out.append({"key": key, "label": str(it["name"]).strip(), "parent": OPEX_KEY.get(cat, "opex_other"),
                    "amount": _f(it.get("amount")), "gst_included": bool(it.get("gst_included", False)),
                    "from": str(it.get("from") or "")[:7]})
    return out


def _is_lines(s: dict, platform_billed: bool = False) -> list[tuple]:
    """IS_LINES with labels naming the brand's gateway / platform and the owner's named fixed costs as child lines:
    [(key, label, kind, level, parent)]."""
    gw = str((s.get("payment_gateway") or {}).get("name") or "").strip()
    pf = str((s.get("platform_fee") or {}).get("name") or "").strip()
    items = _opex_items(s)
    if platform_billed:
        items = items + [{"key": "opex_platform_plan", "label": f"{pf or 'Store platform'} plan (as billed, net of credits)",
                          "parent": "opex_software"},
                         {"key": "opex_platform_apps", "label": f"{pf or 'Store platform'} apps", "parent": "opex_software"}]
    out = []
    for k, label, kind, level in IS_LINES:
        if k == "payment_fees" and gw:
            label = f"Payment gateway fees ({gw})"
        if k == "platform_fees" and pf:
            label = f"{pf} transaction fee"
        out.append((k, label, kind, level, "shipping" if k in SHIP_CHILDREN else None))
        out += [(it["key"], it["label"], "cost", 2, k) for it in items if it["parent"] == k]
    return out


def _purchase(p: dict, tax: Tax, incl: bool) -> tuple[float, float, float]:
    """A stock purchase -> (inventory value, GST credit, cash paid)."""
    a = _f(p.get("amount"))
    itc_on = tax.credited("cogs")
    if incl:
        g = a * tax.rate / (1 + tax.rate)
        return (a - g, g, a) if itc_on else (a, 0.0, a)
    g = a * tax.rate if tax.registered else 0.0   # bill before GST: GST is paid on top
    return (a, g, a + g) if itc_on else (a + g, 0.0, a + g)


def _cost_item(d, line, value, basis, cash, cash_line, itc_ads=0.0, itc_ship=0.0, itc_opex=0.0, reserve=0.0,
               cash_date=None, unpaid=False, prepaid=0.0, cash_only=False) -> dict:
    """cash_date: when the cash leaves (default: d); unpaid: still owed at the report date (a payable);
    prepaid: portion paid upfront for service days after the report date (a prepaid asset)."""
    return {"date": d, "line": line, "value": value, "basis": basis, "itc_ads": itc_ads, "itc_ship": itc_ship,
            "itc_opex": itc_opex, "reserve": reserve, "cash": cash, "cash_line": cash_line, "cash_date": cash_date or d,
            "unpaid": unpaid, "prepaid": prepaid, "cash_only": cash_only}


def _dated_costs(s: dict, tax: Tax, meta: list[tuple[date, float]], months_all: list[str], end: date,
                 first: date, remits: list[dict] | None = None, other_ship: list[dict] | None = None,
                 platform: list[dict] | None = None, platform_est: list[tuple] | None = None) -> list[dict]:
    """Non-order P&L items: [{date, line, value, basis, itc_ads, itc_ship, itc_opex, reserve, cash, cash_line}].
    Recurring monthly fixed costs (opex_monthly, opex_items) are pro-rated equally across the calendar days of each
    month so single-day and short-window views never dump a full month's subscription onto the 1st of the month.
    Store platform subscriptions/apps with a service_period are amortized daily across their billing period."""
    out = []
    for d, spend in meta:
        if d > end:
            continue
        g = spend * tax.rate if tax.ads_on_top else 0.0
        shown, itc, res = tax.cost(spend, "ads", g)
        out.append(_cost_item(d, "marketing_meta", shown, "fact", spend + g, "meta_ads", itc_ads=itc, reserve=res))
    for m in s.get("marketing_other") or []:
        d = _d(m.get("date"))
        if d is None or d > end:
            continue
        amt = _f(m.get("amount"))
        line = "marketing_influencer" if str(m.get("channel") or "").lower().startswith("influenc") else "marketing_other"
        out.append(_cost_item(d, line, amt, "owner", amt, "marketing_other"))
    opex_from = _d(s.get("start_date")) or first  # fixed costs run from the business start date
    items = _opex_items(s)
    for mth in months_all:
        y, mm = int(mth[:4]), int(mth[5:])
        if mth < _month(opex_from):
            continue
        dim = calendar.monthrange(y, mm)[1]
        d0 = max(date(y, mm, 1), opex_from)
        d1 = min(date(y, mm, dim), end)
        if d0 > d1:
            continue
        frac = 1.0 / dim
        # Pro-rate non-zero monthly fixed categories across active calendar days of the month
        active_monthly = []
        for k, line in OPEX_KEY.items():
            amt = _f((s.get("opex_monthly") or {}).get(k))
            if amt:
                active_monthly.append((line, amt))
            else:
                out.append(_cost_item(d0, line, 0.0, "owner", 0.0, "opex"))
        active_items = []
        for it in items:
            if it["from"] and mth < it["from"]:
                continue
            a = it["amount"]
            if it["gst_included"] and tax.registered:
                ex = a / (1 + tax.rate)
                shown, itc, res = tax.cost(ex, "opex", a - ex)
            else:
                shown, itc, res = a, 0.0, 0.0
            if a:
                active_items.append((it["key"], shown, a, itc, res))
            else:
                out.append(_cost_item(d0, it["key"], 0.0, "owner", 0.0, "opex"))
        if active_monthly or active_items:
            cur = d0
            while cur <= d1:
                for line, amt in active_monthly:
                    out.append(_cost_item(cur, line, amt * frac, "owner", amt * frac, "opex"))
                for key, shown, a, itc, res in active_items:
                    out.append(_cost_item(cur, key, shown * frac, "owner", a * frac, "opex",
                                          itc_opex=itc * frac, reserve=res * frac))
                cur += timedelta(days=1)
    for c in s.get("one_off_costs") or []:
        d = _d(c.get("date"))
        if d is None or d > end:
            continue
        amt = _f(c.get("amount"))
        out.append(_cost_item(d, "opex_one_off", amt, "owner", amt, "opex"))
    # the courier's fee on each COD payout (a courier charge: same GST reading as freight)
    for r in remits or []:
        if r["date"] > end or not r["deduction"]:
            continue
        ex = tax.ship_ex(r["deduction"])
        shown, itc, res = tax.cost(ex, "shipping")
        out.append(_cost_item(r["date"], "cod_remittance_fee", shown, "fact", tax.ship_cash(r["deduction"]),
                              "cod_remittance_fee", itc_ship=itc, reserve=res))
    # courier charges on owner test orders or references that match no store order: still money out of the wallet
    for r in other_ship or []:
        if not r["date"] or r["date"] > end:
            continue
        ex = tax.ship_ex(r["amount"])
        shown, itc, res = tax.cost(ex, "shipping")
        out.append(_cost_item(r["date"], "ship_other", shown, "fact", tax.ship_cash(r["amount"]), "shipping",
                              itc_ship=itc, reserve=res))
    # the store platform's own bills: plan (net of credits), apps, transaction fees; amounts as paid (no GST credit).
    # Recurring subscriptions (plan, plan_credit, app) with a service_span are amortized daily across their period;
    # paid future days sit on the balance sheet as prepaid subscriptions so cash flow & balance sheet stay exact.
    line_of = {"plan": "opex_platform_plan", "plan_credit": "opex_platform_plan", "app": "opex_platform_apps",
               "transaction_fee": "platform_fees"}
    for r in platform or []:
        if r["date"] > end:
            continue
        paid = r["paid_on"] is not None and r["paid_on"] <= end
        span = r.get("service_span") if r["category"] in ("plan", "plan_credit", "app") else None
        cash_line = "payment_fees" if r["category"] == "transaction_fee" else "opex"
        if span:
            p_start, p_end = span
            n_days = (p_end - p_start).days + 1
            daily = r["amount"] / n_days
            rec_end = min(p_end, end)
            n_rec = (rec_end - p_start).days + 1 if p_start <= rec_end else 0
            recognized = daily * n_rec
            cur = p_start
            while cur <= rec_end:
                out.append(_cost_item(cur, line_of[r["category"]], daily, "fact",
                                      0.0 if paid else daily, cash_line, unpaid=not paid))
                cur += timedelta(days=1)
            if paid:
                out.append(_cost_item(r["date"], line_of[r["category"]], 0.0, "fact", r["amount"], cash_line,
                                      cash_date=r["paid_on"], unpaid=False,
                                      prepaid=r["amount"] - recognized, cash_only=True))
        else:
            out.append(_cost_item(r["date"], line_of[r["category"]], r["amount"], "fact", r["amount"], cash_line,
                                  cash_date=r["paid_on"] if paid else None, unpaid=not paid))
    for d, amt in platform_est or []:  # prepaid orders the bills do not cover yet
        if d <= end and amt:
            out.append(_cost_item(d, "platform_fees", amt, "estimate", amt, "payment_fees", unpaid=True))
    return out


def _income_statement(rows: list[dict], costs: list[dict], months: list[str], lo: date, hi: date, tax_rate: float,
                      lines_def: list[tuple] | None = None) -> dict:
    lines_def = lines_def or [(*x, None) for x in IS_LINES]
    keys = [x[0] for x in lines_def]
    parent = {x[0]: x[4] for x in lines_def if x[4]}
    vals = {k: {m: 0.0 for m in months} for k in keys}
    est = {k: 0.0 for k in keys}
    basis: dict[str, set] = {k: set() for k in keys}
    for o in rows:
        if not (lo <= o["date"] <= hi) or o["outcome"] in ("excluded", "stale"):
            continue
        m = o["month"]
        if m not in vals["gross_sales"]:
            continue
        add = {"gross_sales": o["gross_counted"], "discounts": o["discount_counted"], "returns": o["returns"],
               "gst_collected": o["gst"], "cogs": o["cogs"], "payment_fees": o["gateway"], "platform_fees": o["platform"]}
        for p, line in SHIP_LINE.items():
            add[line] = o["ship_part_shown"][p]
        for k, v in add.items():
            vals[k][m] += v
        if o["outcome"] == "open":
            p = o["p_rto"]
            est["returns"] += o["returns"]
            est["gst_collected"] += o["gst"] if p else 0.0
            est["cogs"] += o["cogs"] if p else 0.0
            basis["returns"].add("estimate")
        for p, line in SHIP_LINE.items():
            e = o["ship_part_est_ex"][p]
            if abs(e) > 1e-9:
                est[line] += e * o["ship_k"]
                basis[line].add("estimate")
            elif o["ship_part_fact_ex"][p]:
                basis[line].add("fact")
        if o["gateway"]:
            basis["payment_fees"].add(o["gateway_basis"])
        if o["platform"]:
            basis["platform_fees"].add("owner")
        if o["owner_discount"]:
            basis["discounts"].add("owner")
    for c in costs:
        if c.get("cash_only") or not (lo <= c["date"] <= hi):
            continue
        m = _month(c["date"])
        if c["line"] in vals and m in vals[c["line"]]:
            vals[c["line"]][m] += c["value"]
            basis[c["line"]].add(c["basis"])
    for child, par in parent.items():   # a parent line holds its own amounts plus its children's
        for m in months:
            vals[par][m] += vals[child][m]
        basis[par] |= basis[child]
        est[par] += est[child]
    for m in months:
        v = {k: vals[k][m] for k in vals}
        v["net_revenue"] = v["gross_sales"] - v["discounts"] - v["returns"] - v["gst_collected"]
        v["gross_profit"] = v["net_revenue"] - v["cogs"]
        v["contribution"] = v["gross_profit"] - v["shipping"] - v["cod_remittance_fee"] - v["payment_fees"] - v["platform_fees"]
        v["contribution_after_marketing"] = v["contribution"] - v["marketing_meta"] - v["marketing_influencer"] - v["marketing_other"]
        v["ebitda"] = v["contribution_after_marketing"] - sum(v[k] for k in OPEX_CATS)
        v["profit_before_tax"] = v["ebitda"] - v["depreciation"]
        for k in ("net_revenue", "gross_profit", "contribution", "contribution_after_marketing", "ebitda", "profit_before_tax"):
            vals[k][m] = v[k]
    # Income tax: provision on cumulative profit, never below what was already provided.
    cum, provided = 0.0, 0.0
    for m in months:
        cum += vals["profit_before_tax"][m]
        want = max(0.0, cum * tax_rate)
        vals["income_tax"][m] = max(0.0, want - provided)
        provided += vals["income_tax"][m]
        vals["net_income"][m] = vals["profit_before_tax"][m] - vals["income_tax"][m]
    est["net_revenue"] = sum(o["est_revenue"] for o in rows if lo <= o["date"] <= hi)
    net_total = sum(vals["net_revenue"].values())
    any_est = bool(est["net_revenue"] or est["shipping"])
    fixed_keys = set(OPEX_CATS) | {"ebitda", "depreciation", "profit_before_tax", "income_tax", "net_income"}
    lines = []
    for k, label, kind, level, par in lines_def:
        total = sum(vals[k].values())
        b = basis[k]
        if kind == "subtotal":
            bs = "estimate" if any_est and k != "net_revenue" else ("estimate" if est["net_revenue"] else "fact")
        elif "estimate" in b or est.get(k):
            bs = "estimate"
        elif b == {"owner"}:
            bs = "owner"
        else:
            bs = "fact"
        ln = {"key": k, "label": label, "values": {m: _r(vals[k][m]) for m in months}, "total": _r(total),
              "basis": bs, "level": level, "kind": kind, "sign": -1 if kind == "cost" else 1,
              "section": "fixed" if (k in fixed_keys or par in OPEX_CATS) else "direct",
              "estimated": _r(est.get(k, 0.0)),
              "pct_of_net_revenue": _r(total / net_total, 4) if net_total else 0.0}
        if par:
            ln["parent"] = par
        lines.append(ln)
    return {"months": months, "lines": lines, "_vals": vals}


GST_KEYS = ["output_gst", "itc_ads", "itc_cogs", "itc_shipping", "itc_gateway", "itc_opex", "net_payable"]


def _gst_ledger(rows: list[dict], costs: list[dict], months: list[str], lo: date, hi: date, end: date) -> dict:
    keys = GST_KEYS
    v = {k: {m: 0.0 for m in months} for k in keys}
    for o in rows:
        if not (lo <= o["date"] <= hi) or o["month"] not in v["output_gst"]:
            continue
        m = o["month"]
        v["output_gst"][m] += o["gst"]
        v["itc_cogs"][m] += o["itc_cogs"]
        v["itc_shipping"][m] += o["itc_ship"]
        v["itc_gateway"][m] += o["itc_gateway"] + o["itc_platform"]
    for c in costs:
        if lo <= c["date"] <= hi and _month(c["date"]) in v["itc_ads"]:
            m = _month(c["date"])
            v["itc_ads"][m] += c["itc_ads"]
            v["itc_shipping"][m] += c["itc_ship"]
            v["itc_opex"][m] += c["itc_opex"]
    for m in months:
        v["net_payable"][m] = v["output_gst"][m] - sum(v[k][m] for k in keys if k.startswith("itc_"))
    labels = {"output_gst": "Output GST on sales", "itc_ads": "Input credit: Meta ads", "itc_cogs": "Input credit: goods (18% of COGS)",
              "itc_shipping": "Input credit: courier (freight, COD fees, payout fees)",
              "itc_gateway": "Input credit: gateway and platform fees", "itc_opex": "Input credit: software and fixed costs",
              "net_payable": "Net GST payable"}
    has_open = any(o["outcome"] == "open" and lo <= o["date"] <= hi for o in rows)
    has_est_ship = any(o["ship_est_ex"] and lo <= o["date"] <= hi for o in rows)
    basis = {"output_gst": "estimate" if has_open else "fact", "itc_ads": "fact",
             "itc_cogs": "estimate",  # 18% of COGS: a simplification of the credit taken when stock is bought
             "itc_shipping": "estimate" if has_est_ship else "fact", "itc_gateway": "fact", "itc_opex": "owner",
             "net_payable": "estimate"}
    return {"months": months,
            "lines": [{"key": k, "label": labels[k], "values": {m: _r(v[k][m]) for m in months}, "total": _r(sum(v[k].values())),
                       "kind": "subtotal" if k == "net_payable" else ("revenue" if k == "output_gst" else "cost"),
                       "basis": basis[k]} for k in keys],
            "_vals": v}


def _settle_dates(month: str) -> date:
    y, m = int(month[:4]), int(month[5:])
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return date(y, m, 20)


def _cash_events(rows: list[dict], costs: list[dict], s: dict, tax: Tax, gst_month_net: dict[str, float], end: date,
                 remits: list[dict] | None = None) -> list[tuple]:
    """[(date, line, amount)], amount signed (+ in, - out). COD cash lands on the courier's payout dates when the
    payouts are known (cod_remittances.csv), else on the delivery date. Courier charges leave the wallet on the
    passbook dates."""
    ev: list[tuple] = []
    for o in rows:
        oc = o["outcome"]
        if oc in ("excluded", "stale"):
            continue
        if oc in COUNTED:
            if o["mode"] == "prepaid":
                ev.append((o["date"], "cash_in_prepaid", o["collected"]))
                if oc in ("rto", "lost") and o["collected"] > 0:  # the store recorded no refund: the gateway paid it back
                    ev.append((min(o["rto_date"] or o["date"], end), "refunds", -o["collected"]))
            elif oc == "delivered" and not remits:
                ev.append((min(o["delivered_date"] or o["date"], end), "cash_in_cod", o["collected"]))
            if o["gateway_ex"] or o["platform_ex"]:
                ev.append((o["date"], "payment_fees", -(o["gateway_ex"] + o["gateway_gst"] + o["platform_ex"] + o["platform_gst"])))
        if o["has_ledger"] and o["has_ship_fact"]:
            for r in o["ledger_rows"]:
                ev.append((min(r["date"] or o["date"], end), "shipping", -tax.ship_cash(r["amount"])))
        else:
            paid = sum(o["ship_fact"].values())
            if abs(paid) > 0.000001:
                ev.append((min(o["ship_date"] or o["date"], end), "shipping", -tax.ship_cash(paid)))
    for r in remits or []:
        if r["date"] <= end:
            ev.append((r["date"], "cash_in_cod", r["cod_payable"] - r["reversal"]))
    for c in costs:
        if c["cash"] and not c.get("unpaid"):
            ev.append((min(c.get("cash_date") or c["date"], end), c["cash_line"], -c["cash"]))
    inv = s.get("inventory") or {}
    incl = bool(inv.get("amounts_include_gst", True))
    for p in inv.get("purchases") or []:
        d = _d(p.get("date"))
        if d and d <= end:
            ev.append((d, "stock_purchases", -_purchase(p, tax, incl)[2]))
    for ln in (s.get("capital") or {}).get("loans") or []:
        d = _d(ln.get("date"))
        if d and d <= end:
            ev.append((d, "loans", _f(ln.get("amount"))))
    # GST: each month's net payable is paid on the 20th of the next month; a credit carries forward.
    cum = paid = 0.0
    for m in sorted(gst_month_net):
        cum += gst_month_net[m]
        due = _settle_dates(m)
        if due <= end and cum - paid > 0.005:
            ev.append((due, "gst_paid", -(cum - paid)))
            paid = cum
    return ev


CF_LINES = [
    ("cash_in_prepaid", "Prepaid orders (at order)", "revenue", 1), ("cash_in_cod", "COD collected (courier payouts)", "revenue", 1),
    ("refunds", "Refunds", "cost", 1), ("stock_purchases", "Stock purchases", "cost", 1),
    ("meta_ads", "Meta ads (incl. GST)", "cost", 1), ("shipping", "Courier charges (wallet, incl. GST)", "cost", 1),
    ("cod_remittance_fee", "COD remittance fee", "cost", 1),
    ("payment_fees", "Gateway and platform fees (incl. GST)", "cost", 1), ("marketing_other", "Influencers and other marketing", "cost", 1),
    ("opex", "Opex and one-off costs", "cost", 1), ("gst_paid", "GST paid", "cost", 1),
    ("operating", "Operating cash flow", "subtotal", 0), ("investing", "Investing cash flow", "subtotal", 0),
    ("loans", "Loans in", "revenue", 1), ("founder_money_in", "Founder money in", "revenue", 1),
    ("financing", "Financing cash flow", "subtotal", 0), ("net_change", "Net change in cash", "subtotal", 0),
]
CF_OPERATING = ("cash_in_prepaid", "cash_in_cod", "refunds", "stock_purchases", "meta_ads", "shipping", "cod_remittance_fee",
                "payment_fees", "marketing_other", "opex", "gst_paid")


def _cash_flow(events: list[tuple], s: dict, months: list[str], lo: date, hi: date, first: date,
               cod_basis: str = "estimate") -> dict:
    cap = s.get("capital") or {}
    fixed = cap.get("founder_equity_in")
    opening = _f(cap.get("opening_cash"))
    evs = sorted(events, key=lambda e: e[0])
    if fixed is None:
        bal, low = opening, opening
        by_day: dict[date, float] = {}
        for d, _, a in evs:
            by_day[d] = by_day.get(d, 0.0) + a
        for d in sorted(by_day):
            bal += by_day[d]
            low = min(low, bal)
        founder = max(0.0, -low)
        f_basis = "estimate"
    else:
        founder = _f(fixed)
        f_basis = "owner"
    if founder:
        evs = [(min(first, evs[0][0]) if evs else first, "founder_money_in", founder)] + evs
    vals = {k: {m: 0.0 for m in months} for k, *_ in CF_LINES}
    before = opening
    for d, line, a in evs:
        if d < lo:
            before += a
            continue
        if d > hi:
            continue
        m = _month(d)
        if m in vals[line]:
            vals[line][m] += a
    closing, run = {}, before
    for m in months:
        op = sum(vals[k][m] for k in CF_OPERATING)
        fin = vals["loans"][m] + vals["founder_money_in"][m]
        vals["operating"][m], vals["investing"][m], vals["financing"][m] = op, 0.0, fin
        vals["net_change"][m] = op + fin
        run += op + fin
        closing[m] = _r(run)
    lines = []
    for k, label, kind, level in CF_LINES:
        sign = 1
        values = vals[k]
        if kind == "cost":  # outflows shown as positive amounts with sign -1, like the income statement
            values = {m: -x for m, x in values.items()}
            sign = -1
        if k == "cash_in_cod" and cod_basis != "fact":
            label = "COD collected (at delivery)"
        lines.append({"key": k, "label": label, "values": {m: _r(x) for m, x in values.items()},
                      "total": _r(sum(values.values())), "kind": kind, "level": level, "sign": sign,
                      "basis": (f_basis if k == "founder_money_in" else
                                cod_basis if k in ("cash_in_cod",) else "fact")})
    total_close = sum(a for d, _, a in evs if d <= hi) + opening
    return {"months": months, "lines": lines, "opening_cash": _r(before), "closing_cash": closing,
            "_founder": founder, "_founder_basis": f_basis, "_close": total_close, "_opening": opening}


def _balance_sheet(rows: list[dict], s: dict, tax: Tax, costs: list[dict], is_full: dict, gst_full: dict,
                   cf_full: dict, events: list[tuple], end: date, remits: list[dict] | None = None) -> dict:
    inv = s.get("inventory") or {}
    incl = bool(inv.get("amounts_include_gst", True))
    bought = bought_gst = 0.0
    for p in inv.get("purchases") or []:
        d = _d(p.get("date"))
        if d and d <= end:
            v, g, _ = _purchase(p, tax, incl)
            bought += v
            bought_gst += g
    live = [o for o in rows if o["outcome"] not in ("excluded", "stale")]
    cogs_cum = sum(o["inv_out"] for o in live)
    itc_cogs_cum = sum(o["itc_cogs"] for o in live)
    inventory = bought - cogs_cum
    stock_credit = bought_gst - itc_cogs_cum
    gv = gst_full["_vals"]
    gst_net = sum(gv["net_payable"].values())
    gst_paid = -sum(a for d, line, a in events if line == "gst_paid" and d <= end)
    gst_bal = gst_net - gst_paid
    cod_expected = sum(o["collected"] * o["w_rev"] for o in live if o["outcome"] == "open" and o["mode"] == "cod")
    if remits:
        delivered_cod = sum(o["collected"] for o in live if o["outcome"] == "delivered" and o["mode"] == "cod")
        paid_out = sum(r["cod_payable"] - r["reversal"] for r in remits if r["date"] <= end)
        cod_recv, recv_basis = delivered_cod - paid_out, "fact"
        recv_note = (f"COD on delivered orders {delivered_cod:,.2f} less the courier's payouts {paid_out:,.2f} "
                     "(cod_remittances.csv)")
    else:
        cod_recv, recv_basis, recv_note = 0.0, "estimate", "no courier payout file: COD counted as cash at delivery"
    refunds_expected = sum(o["collected"] * o["p_rto"] for o in live if o["outcome"] == "open" and o["mode"] == "prepaid")
    ship_accrued = sum(o["ship_est_ex"] * (1 + tax.rate) for o in live)
    loans = sum(_f(x.get("amount")) for x in (s.get("capital") or {}).get("loans") or [] if (_d(x.get("date")) or end) <= end)
    tax_payable = sum(is_full["_vals"]["income_tax"].values())
    retained = sum(is_full["_vals"]["net_income"].values())
    reserve = sum(o["reserve"] for o in live) + sum(c["reserve"] for c in costs)
    payables = sum(c["cash"] for c in costs if c.get("unpaid") and c["date"] <= end)
    prepaid_opex = sum(c.get("prepaid", 0.0) for c in costs)
    cash = cf_full["_close"]
    founder = cf_full["_founder"] + cf_full["_opening"]

    def item(k, label, v, b, note=""):
        d = {"key": k, "label": label, "value": _r(v), "basis": b}
        if note:
            d["note"] = note
        return d

    assets = [
        item("cash", "Cash (bank and courier wallet)", cash, "estimate",
             "derived from the cash flow (orders, courier payouts and charges, Meta, stock, loans, GST)"),
        item("cod_receivable", "COD delivered, not yet paid out by the courier", cod_recv, recv_basis, recv_note),
        item("cod_expected", "COD to collect on open orders (expected)", cod_expected, "estimate"),
        item("inventory", "Inventory at cost", inventory, "estimate",
             "stock bought (founder.yaml inventory.purchases) less COGS of goods shipped and not returned"),
        item("gst_credit_stock", "GST paid on stock not yet sold", stock_credit, "estimate"),
        item("gst_credit_carried", "GST input credit carried forward", max(0.0, -gst_bal), "estimate"),
    ]
    if abs(prepaid_opex) > 0.005:
        assets.append(item("prepaid_expenses", "Prepaid subscriptions", prepaid_opex, "fact",
                           "paid platform plan and app bills covering service days after this report date"))
    liabilities = [
        item("gst_payable", "GST payable", max(0.0, gst_bal), "estimate"),
        item("loans", "Loans", loans, "owner"),
        item("refunds_expected", "Refunds expected on open prepaid orders", refunds_expected, "estimate"),
        item("shipping_accrued", "Courier charges not yet billed (estimate, incl. GST)", ship_accrued, "estimate"),
        item("income_tax_payable", "Income tax provision", tax_payable, "estimate"),
        item("payables", "Bills not yet paid (store platform)", payables, "fact" if payables else "owner",
             "charges on the platform's upcoming bill and fees on orders it has not billed yet"),
    ]
    equity = [
        item("founder_money_in", "Founder money in" + (" (derived)" if cf_full["_founder_basis"] == "estimate" else ""),
             founder, cf_full["_founder_basis"],
             "the cash the founder had to put in so cash never went below 0 (founder.yaml capital.founder_equity_in is "
             "empty)" if cf_full["_founder_basis"] == "estimate" else "founder.yaml capital.founder_equity_in"),
        item("retained_earnings", "Retained earnings", retained, "estimate"),
        item("gst_credit_shown_as_cost", "GST credited on costs the P&L shows after GST", reserve, "fact",
             "the P&L shows these costs (shipping) after GST, yet their GST is credited against GST collected"),
    ]
    ta, tl, te = (sum(x["value"] for x in g) for g in (assets, liabilities, equity))
    raw_check = (cash + cod_recv + cod_expected + inventory + stock_credit + max(0.0, -gst_bal) + prepaid_opex) - \
                (max(0.0, gst_bal) + loans + refunds_expected + ship_accrued + tax_payable + payables) - (founder + retained + reserve)
    return {"as_of": end.isoformat(), "assets": assets, "liabilities": liabilities, "equity": equity,
            "totals": {"assets": _r(ta), "liabilities": _r(tl), "equity": _r(te)}, "check": _r(raw_check),
            "_inventory": inventory, "_cod_receivable": cod_recv}


# ------------------------------------------------------------------ unit economics

UE_KEYS = ["orders", "kits", "price", "discount", "gst", "net_revenue", "cogs", "shipping", "gateway", "rto_cost",
           "contribution", "cac_meta", "contribution_after_marketing"]


def _remit_alloc(rows: list[dict], tax: Tax, remits: list[dict]) -> float:
    """Spreads the courier's COD payout fees over COD orders: the fee per rupee of COD paid out (as the P&L shows it),
    put on each COD order's expected collection as o['cod_remit'] (for per-order views; the P&L books the real fees on
    the payout dates). Returns the rate."""
    payable = sum(r["cod_payable"] for r in remits)
    fee = sum(r["deduction"] for r in remits)
    k = (1 + tax.rate) if (tax.show.get("shipping", "before_gst") == "after_gst" or not tax.credited("shipping")) else 1.0
    rate = tax.ship_ex(fee) * k / payable if payable else 0.0
    rate_ex = tax.ship_ex(fee) / payable if payable else 0.0
    for o in rows:
        on = o["mode"] == "cod" and o["outcome"] in ("delivered", "open")
        o["cod_remit"] = rate * o["collected"] * o["w_rev"] if on else 0.0
        o["cod_remit_ex"] = rate_ex * o["collected"] * o["w_rev"] if on else 0.0
    return rate


def _unit(rows: list[dict], meta: list[tuple[date, float]], end: date, start_all: date, tax: Tax) -> dict:
    wins = {"last_14d": (end - timedelta(days=13), end), "all_time": (start_all, end)}
    out: dict = {"windows": list(wins), "by_mode": {}, "by_mode_kit": {}, "by_outcome": {}}

    def part(o, p):
        return o["ship_part_shown"][p]
    for scope in ("by_mode", "by_mode_kit"):
        for mode in ("prepaid", "cod", "all"):
            out[scope][mode] = {}
            for w, (a, b) in wins.items():
                base = [o for o in rows if o["outcome"] in COUNTED and a <= o["date"] <= b]
                spend = sum(x for d, x in meta if a <= d <= b)
                cac = spend / len(base) if base else 0.0
                sel = [o for o in base if mode == "all" or o["mode"] == mode]
                if scope == "by_mode_kit":
                    sel = [o for o in sel if o["kits"] == 1 and o["is_kit_order"] and o["units"] <= 1]
                n = len(sel)

                def avg(f):
                    return sum(f(o) for o in sel) / n if n else 0.0
                rec = {"orders": n, "kits": _r(sum(o["kits"] for o in sel)), "price": avg(lambda o: o["gross"]),
                       "discount": avg(lambda o: o["owner_discount"]), "gst": avg(lambda o: o["gst"]),
                       "net_revenue": avg(lambda o: o["net_revenue"]), "cogs": avg(lambda o: o["cogs"]),
                       "ship_forward": avg(lambda o: part(o, "fwd")), "cod_fee": avg(lambda o: part(o, "cod")),
                       "weight": avg(lambda o: part(o, "wt")),
                       "shipping": avg(lambda o: part(o, "fwd") + part(o, "cod") + part(o, "wt")),
                       "gateway": avg(lambda o: o["gateway"]),
                       "platform": avg(lambda o: o["platform"] + o.get("platform_alloc", 0.0)),
                       "cod_remittance_fee": avg(lambda o: o.get("cod_remit", 0.0)),
                       "rto_cost": avg(lambda o: part(o, "rto")),
                       "contribution": avg(lambda o: o["contribution"] - o.get("cod_remit", 0.0) - o.get("platform_alloc", 0.0)),
                       "cac_meta": cac if n else 0.0, "meta_spend_window": spend, "orders_all_modes": len(base)}
                rec["contribution_after_marketing"] = rec["contribution"] - rec["cac_meta"]
                rec["breakeven_roas"] = (rec["price"] / rec["contribution"]) if rec["contribution"] > 0 else None
                rec["p_rto_avg"] = avg(lambda o: o["p_rto"])
                out[scope][mode][w] = {k: (_r(v) if isinstance(v, float) else v) for k, v in rec.items()}
    # finished orders, one row per payment mode and outcome: what a delivered order leaves and what one RTO costs
    for mode in ("prepaid", "cod"):
        for oc in ("delivered", "rto"):
            sel = [o for o in rows if o["mode"] == mode and o["outcome"] == oc]
            n = len(sel)

            def avg(f):
                return _r(sum(f(o) for o in sel) / n) if n else 0.0
            k = sel[0]["ship_k"] if sel else 1.0
            out["by_outcome"][f"{mode}_{oc}"] = {
                "mode": mode, "outcome": oc, "orders": n, "price": avg(lambda o: o["gross"]),
                "collected": avg(lambda o: o["collected"] * o["w_rev"]), "gst": avg(lambda o: o["gst"]),
                "gst_saved": avg(lambda o: o["gst_saved"]), "net_revenue": avg(lambda o: o["net_revenue"]),
                "cogs": avg(lambda o: o["cogs"]), "cogs_recovered": avg(lambda o: o["cogs_recovered"]),
                "packaging_lost": avg(lambda o: o["packaging_lost"]),
                "ship_forward": avg(lambda o: part(o, "fwd")),
                "cod_fee_charged": avg(lambda o: tax.ship_ex(o["cod_charged"]) * k),
                "cod_fee_reversed": avg(lambda o: tax.ship_ex(o["cod_reversed"]) * k + (o["ship_part_est_ex"]["cod"] * k if oc == "rto" else 0.0)),
                "weight": avg(lambda o: part(o, "wt")), "rto_freight": avg(lambda o: part(o, "rto")),
                "gateway": avg(lambda o: o["gateway"]), "platform": avg(lambda o: o["platform"] + o.get("platform_alloc", 0.0)),
                "cod_remittance_fee": avg(lambda o: o.get("cod_remit", 0.0)),
                "contribution": avg(lambda o: o["contribution"] - o.get("cod_remit", 0.0) - o.get("platform_alloc", 0.0)),
            }
    a = out["by_mode"]["all"]["last_14d"]
    out["last_14d_breakeven_cac"] = _r(a["contribution"]) if a["orders"] else 0.0
    out["last_14d_breakeven_roas"] = _r(a["price"] / a["contribution"]) if a["contribution"] and a["contribution"] > 0 else None
    out["breakeven_cac"], out["breakeven_roas"] = out["last_14d_breakeven_cac"], out["last_14d_breakeven_roas"]
    out["note"] = ("Per order, as the P&L shows it (shipping after GST when founder.yaml shows it so). by_mode_kit keeps "
                   "single-kit orders only; by_outcome averages finished orders: what a delivered order leaves and what one "
                   "return to origin costs end to end. Meta CAC = Meta spend in the window / real non-cancelled orders in "
                   "the window. The break-even used everywhere else is break_even.current (no assumptions).")
    return out


# ------------------------------------------------------------------ break-even: blended to date and at today's price

def _price_periods(rows: list[dict], min_run: int = 3) -> list[dict]:
    """Store price periods of a single-kit order, read from the orders themselves: [{price, from, to, orders}].
    A run shorter than min_run orders (a one-off code, a manual price) folds into the run before it."""
    xs = sorted(((o["date"], round(o["gross"], 2)) for o in rows
                 if not o["excluded"] and o["is_kit_order"] and o["kits"] == 1 and o["units"] <= 1 and o["gross"] > 0))
    runs: list[dict] = []
    for d, p in xs:
        if runs and runs[-1]["price"] == p:
            runs[-1]["to"], runs[-1]["orders"] = d, runs[-1]["orders"] + 1
        else:
            runs.append({"price": p, "from": d, "to": d, "orders": 1, "other_prices": 0})
    merged: list[dict] = []
    for r in runs:
        if merged and (r["orders"] < min_run or merged[-1]["price"] == r["price"]):
            m = merged[-1]
            if m["price"] != r["price"]:
                m["other_prices"] += r["orders"]
            else:
                m["orders"] += r["orders"]
            m["to"] = r["to"]
        else:
            merged.append(dict(r))
    for i, m in enumerate(merged):
        m["current"] = i == len(merged) - 1
        m["from"], m["to"] = m["from"].isoformat(), m["to"].isoformat()
    return merged


def _break_even(rows: list[dict], s: dict, tax: Tax, costing: Costing, rates: dict, stats: ShipStats,
                meta: list[tuple[date, float]], meta_val: list[tuple[date, float, float]], remits: list[dict],
                end: date, first: date) -> dict:
    """Break-even Meta CAC and ROAS from the brand's own data, no assumed numbers. Economic basis: costs before GST
    when their GST is credited (as founder.yaml says), output GST taken off what was collected."""
    be = s.get("break_even") or {}
    win = int(be.get("window_days") or 30)
    need = int(be.get("min_orders") or 5)
    lo = end - timedelta(days=win - 1)
    counted = [o for o in rows if o["outcome"] in COUNTED]
    rate = tax.rate
    remit_payable = sum(r["cod_payable"] for r in remits)
    remit_rate_ex = tax.ship_ex(sum(r["deduction"] for r in remits)) / remit_payable if remit_payable else 0.0
    sx = tax.ship_ex

    def econ_contribution(o):  # the order's contribution with credited GST added back, less its share of payout fees
        return o["contribution"] + o["reserve"] - tax.econ(o.get("cod_remit_ex", 0.0), "shipping") - o.get("platform_alloc", 0.0)

    def meta_vpp(a, b):
        p = sum(x for d, x, _ in meta_val if a <= d <= b)
        v = sum(y for d, _, y in meta_val if a <= d <= b)
        return (v / p if p else None), p

    periods = _price_periods(rows)
    for pp in periods:
        a, b = date.fromisoformat(pp["from"]), date.fromisoformat(pp["to"])
        sel = [o for o in counted if a <= o["date"] <= b]
        c = sum(econ_contribution(o) for o in sel) / len(sel) if sel else 0.0
        v, _ = meta_vpp(a, b)
        pp.update(contribution_per_order=_r(c), breakeven_cac=_r(c), meta_value_per_purchase=_r(v) if v else None,
                  breakeven_roas=_r(v / c) if (v and c > 0) else None, orders_counted=len(sel))
    # (a) blended: every real order to date
    n = len(counted)
    c_all = sum(econ_contribution(o) for o in counted) / n if n else 0.0
    vpp_all, purchases_all = meta_vpp(first, end)
    gross_all = sum(o["gross"] for o in counted) / n if n else 0.0
    blended = {"orders": n, "from": first.isoformat(), "to": end.isoformat(), "contribution_per_order": _r(c_all),
               "cac": _r(c_all), "meta_value_per_purchase": _r(vpp_all) if vpp_all else None,
               "store_gross_per_order": _r(gross_all),
               "roas": _r(vpp_all / c_all) if (vpp_all and c_all > 0) else (_r(gross_all / c_all) if c_all > 0 else None),
               "roas_on_store_gross": _r(gross_all / c_all) if c_all > 0 else None,
               "note": "all real orders since launch at both prices; open orders at their expected value"}
    # (b) current: today's price, mix, RTO rates and courier bills
    price = periods[-1]["price"] if periods else (max((o["gross"] for o in counted), default=0.0))
    pr = s.get("pricing") or {}
    disc = _f(pr.get("prepaid_discount_per_order"))
    disc_pre = min(disc, price)  # a kit order gets the prepaid discount under either setting
    recent = [o for o in counted if o["date"] >= lo]
    mix_pre = (sum(1 for o in recent if o["mode"] == "prepaid") / len(recent)) if recent else 0.0

    def window_avg(pool_all, f, label):
        pool = [o for o in pool_all if (o["ship_date"] or o["date"]) >= lo]
        if len(pool) < need:
            pool, used = pool_all, "all time"
        else:
            used = f"last {win} days"
        return (sum(f(o) for o in pool) / len(pool) if pool else 0.0), len(pool), used
    shipped = [o for o in rows if o["outcome"] not in ("excluded", "stale", "cancelled") and o["has_ship_fact"]
               and o["sf"]["fwd"] > 0]
    fwd = {}
    for m in MODES:
        v, k, used = window_avg([o for o in shipped if o["mode"] == m], lambda o: sx(o["sf"]["fwd"]), "")
        if k == 0:
            v, k, used = window_avg(shipped, lambda o: sx(o["sf"]["fwd"]), "")
        fwd[m] = (v, k, used)
    cod_shipped = [o for o in shipped if o["mode"] == "cod" and (o["has_ledger"] or not stats.ledger_on)]
    cod_fee, cod_k, cod_used = window_avg(cod_shipped, lambda o: sx(o["cod_charged"]), "")
    wt, wt_k, _ = (sum(sx(o["w_acc"] + o["w_rej"]) for o in shipped) / len(shipped), len(shipped), "all time") if shipped else (0.0, 0, "")
    rto_freight = sx(stats.rto_avg)
    rto_w = (sum(sx(o["w_rto"]) for o in rows if o["sf"]["rto"] > 0) / stats.rto_n) if stats.rto_n else 0.0
    kit = next((p["unit"] for p in costing.products.values() if p["is_kit"]), costing.kit_cost)
    if not costing.kit and recent:  # many products and no kit: price and goods are what a recent order averages
        price = sum(o["gross"] for o in recent) / len(recent)
        kit = sum(o["cogs_full"] for o in recent) / len(recent)
        disc_pre = min(disc, price)
    ret = s.get("returns") or {}
    lost_share = 1.0 if not ret.get("rto_product_recovered", True) else _f(ret.get("rto_restock_loss_pct"))
    gw = s.get("payment_gateway") or {}
    gw_rows = [o["gw"] for o in counted if o["gw"]]
    if gw_rows and sum(g["amount"] for g in gw_rows):
        gw_rate, gw_basis = sum(g["fee_ex"] for g in gw_rows) / sum(g["amount"] for g in gw_rows), "fact"
    else:
        gw_rate, gw_basis = _f(gw.get("fee_pct")), "estimate"
    pf = s.get("platform_fee") or {}
    pf_pct, pf_to = _f(pf.get("fee_pct")), str(pf.get("applies_to") or "prepaid")
    pf_k = 1.0 if tax.credited("platform") else 1 + _f(pf.get("fee_gst", 0.0))

    def model(m: str, weight_on: bool = True) -> dict:
        collected = price - (disc_pre if m == "prepaid" else 0.0) + (_f(pr.get("cod_extra_fee")) if m == "cod" else 0.0)
        p = rates[m]["used_rate"]
        gst = tax.output(collected) if tax.registered else 0.0
        goods = tax.econ(kit, "cogs")
        f = tax.econ(fwd[m][0], "shipping")
        c = tax.econ(cod_fee, "shipping") if m == "cod" else 0.0
        w = tax.econ(wt, "shipping") if weight_on else 0.0
        g = tax.econ(gw_rate * collected, "gateway") if m == "prepaid" else 0.0
        pl = pf_pct * price * pf_k if (pf_pct and (pf_to == "all" or m == "prepaid")) else 0.0
        rem = tax.econ(remit_rate_ex * collected, "shipping") if m == "cod" else 0.0
        rf = tax.econ(rto_freight - (0.0 if weight_on else rto_w), "shipping")
        delivered = {"price": price, "discount": price - collected if collected < price else 0.0, "gst": gst,
                     "net_revenue": collected - gst, "goods": goods, "forward_freight": f, "cod_fee": c, "weight": w,
                     "gateway": g, "platform": pl, "cod_remittance_fee": rem}
        delivered["contribution"] = delivered["net_revenue"] - goods - f - c - w - g - pl - rem
        rto = {"gst_saved": gst, "cogs_recovered": goods * (1 - lost_share),
               "forward_freight": f, "cod_fee_charged": c, "cod_fee_reversed": -c, "rto_freight": rf,
               "freight_loss": f + rf, "packaging_lost": goods * lost_share, "weight": w, "gateway": g, "platform": pl}
        rto["contribution"] = -(f + rf + goods * lost_share + w + g + pl)
        exp = (1 - p) * delivered["contribution"] + p * rto["contribution"]
        return {"mode": m, "collected": _r(collected), "rto_rate": _r(p, 4), "rto_basis": rates[m]["basis"],
                "delivered": {k: _r(v) for k, v in delivered.items()}, "rto": {k: _r(v) for k, v in rto.items()},
                "expected_contribution": _r(exp), "_exp": exp}
    per_mode = {m: model(m) for m in MODES}
    cac = mix_pre * per_mode["prepaid"]["_exp"] + (1 - mix_pre) * per_mode["cod"]["_exp"]
    no_w = {m: model(m, weight_on=False) for m in MODES}
    cac_now = mix_pre * no_w["prepaid"]["_exp"] + (1 - mix_pre) * no_w["cod"]["_exp"]
    vpp30, purchases30 = meta_vpp(lo, end)
    gross30 = [o["gross"] for o in recent]
    # fixed costs a month (before GST when credited), for the view after fixed costs
    fixed = sum(_f(v) for v in (s.get("opex_monthly") or {}).values())
    fixed_lines = [{"name": k, "amount": _r(_f(v))} for k, v in (s.get("opex_monthly") or {}).items() if _f(v)]
    for it in _opex_items(s):
        a = it["amount"] / (1 + rate) if (it["gst_included"] and tax.credited("opex")) else it["amount"]
        fixed += a
        fixed_lines.append({"name": it["label"], "amount": _r(a), "paid": _r(it["amount"])})
    if _f(pf.get("plan_monthly")):
        fixed += _f(pf.get("plan_monthly"))
        fixed_lines.append({"name": f"{pf.get('name') or 'Store platform'} plan (list price, steady state)",
                            "amount": _r(_f(pf.get("plan_monthly"))), "paid": _r(_f(pf.get("plan_monthly")))})
    orders_month = len(recent) * 30.0 / win
    cac_fixed = cac - (fixed / orders_month if orders_month else 0.0)
    for d in list(per_mode.values()) + list(no_w.values()):
        d.pop("_exp", None)
    inputs = [
        {"name": "Kit price on the store (what Meta's pixel records)", "value": _r(price), "basis": "fact",
         "source": f"price periods from the orders ({len(periods)} found)"},
        {"name": "Collected per prepaid kit", "value": per_mode["prepaid"]["collected"], "basis": "owner",
         "source": "founder.yaml pricing.prepaid_discount_per_order"},
        {"name": "Collected per COD kit", "value": per_mode["cod"]["collected"], "basis": "fact", "source": "store price"},
        {"name": f"Prepaid share of orders, last {win} days", "value": _r(mix_pre, 4), "basis": "fact",
         "source": f"{len(recent)} real orders"},
        {"name": "COD RTO rate", "value": _r(rates["cod"]["used_rate"], 4), "basis": rates["cod"]["basis"], "source": rates["cod"]["note"]},
        {"name": "Prepaid RTO rate", "value": _r(rates["prepaid"]["used_rate"], 4), "basis": rates["prepaid"]["basis"],
         "source": rates["prepaid"]["note"]},
        {"name": "Forward freight per COD order", "value": _r(fwd["cod"][0]), "basis": "fact",
         "source": f"courier bills, {fwd['cod'][1]} orders, {fwd['cod'][2]}"},
        {"name": "Forward freight per prepaid order", "value": _r(fwd["prepaid"][0]), "basis": "fact",
         "source": f"courier bills, {fwd['prepaid'][1]} orders, {fwd['prepaid'][2]}"},
        {"name": "COD fee per shipped COD order", "value": _r(cod_fee), "basis": "fact",
         "source": f"courier bills, {cod_k} COD orders, {cod_used} (billed on {stats.cod_billed_n} of {stats.cod_n} all time)"},
        {"name": "Weight-dispute charges per shipped order", "value": _r(wt), "basis": "fact",
         "source": f"courier bills, {wt_k} shipped orders, all time (under dispute)"},
        {"name": "Return freight per RTO (incl. return weight charge)", "value": _r(rto_freight), "basis": "fact",
         "source": f"{stats.rto_n} returned shipments"},
        {"name": "Kit cost (bill of materials)", "value": _r(kit), "basis": "owner", "source": "inputs/bom.csv x recipe"},
        {"name": "Gateway fee rate on prepaid", "value": _r(gw_rate, 4), "basis": gw_basis,
         "source": "gateway export" if gw_basis == "fact" else "founder.yaml payment_gateway.fee_pct"},
        {"name": "Platform transaction fee rate (on the store price, prepaid)", "value": _r(pf_pct, 4), "basis": "owner",
         "source": "founder.yaml platform_fee.fee_pct (from the platform's bills when landed)"},
        {"name": f"COD remittance fee per {_cur.word(s.get('currency'))} of COD", "value": _r(remit_rate_ex, 5), "basis": "fact" if remits else "estimate",
         "source": f"{len(remits)} courier payouts"},
        {"name": "GST rate", "value": rate, "basis": "fact", "source": "output GST = collected x 18/118; input GST credited"},
    ]
    current = {
        "price": _r(price), "window_days": win, "orders_in_window": len(recent), "mix": {"prepaid": _r(mix_pre, 4), "cod": _r(1 - mix_pre, 4)},
        "per_mode": per_mode, "cac": _r(cac), "roas": _r(price / cac) if cac > 0 else None,
        "meta_value_per_purchase": _r(vpp30) if vpp30 else None, "meta_purchases": _r(purchases30),
        "store_gross_per_order": _r(sum(gross30) / len(gross30)) if gross30 else None,
        "roas_at_meta_value": _r(vpp30 / cac) if (vpp30 and cac > 0) else None,
        "if_weight_disputes_refunded": {"cac": _r(cac_now), "roas": _r(price / cac_now) if cac_now > 0 else None},
        "after_fixed_costs": {"fixed_costs_month": _r(fixed), "lines": fixed_lines, "orders_per_month": _r(orders_month, 1),
                              "cac": _r(cac_fixed), "roas": _r(price / cac_fixed) if cac_fixed > 0 else None,
                              "note": f"fixed costs a month spread over the last {win} days' order rate"},
        "inputs": inputs,
    }
    return {
        "basis": ("Economic: costs before GST where their GST is credited, output GST taken off what was collected. "
                  "Break-even CAC = contribution per order before marketing; break-even ROAS = the value Meta records per "
                  "purchase / break-even CAC."),
        "roas_base": ("Meta's pixel records the store order total including GST (a prepaid kit too: the prepaid discount "
                      "is given outside the store). current.roas uses the kit's store price; roas_at_meta_value uses "
                      "Meta's own value per purchase over the window (it mixes kits and small part orders)."),
        "blended": blended, "current": current, "price_periods": periods,
    }


# ------------------------------------------------------------------ shipping & RTO views

def _shipping_views(rows: list[dict], rates: dict, tax: Tax, end: date, win: int, ledger: list[dict] | None,
                    other_ship: list[dict], remits: list[dict], stats: ShipStats) -> dict:
    live = [o for o in rows if o["outcome"] not in ("excluded", "stale")]
    shipped = [o for o in live if o["has_ship_fact"] and (o["ship_fwd_fact"] + o["ship_rto_fact"]) > 0]
    k = 1 + tax.rate if tax.show.get("shipping") == "after_gst" or not tax.credited("shipping") else 1.0

    def show(x):  # a courier figure as the P&L shows it
        return tax.ship_ex(x) * k

    def group(name, keyf):
        g: dict[str, list[dict]] = {}
        for o in shipped:
            g.setdefault(keyf(o) or "unknown", []).append(o)
        res = []
        for key, xs in g.items():
            fin = [o for o in xs if o["outcome"] in ("delivered", "rto", "lost") or o["rto_shipments"]]
            rto = [o for o in fin if o["outcome"] in ("rto", "lost") or o["rto_shipments"]]
            fwd = sum(o["sf"]["fwd"] for o in xs)
            allx = sum(o["ship_fwd_fact"] + o["ship_rto_fact"] for o in xs)
            res.append({name: key, "orders": len(xs), "freight": _r(show(allx)), "avg_freight": _r(show(allx) / len(xs)),
                        "finished": len(fin), "rto": len(rto), "rto_rate": _r(len(rto) / len(fin), 4) if fin else None,
                        "forward_avg": _r(show(fwd) / len(xs)), "cod_fees": _r(show(sum(o["sf"]["cod"] for o in xs))),
                        "weight_charges": _r(show(sum(o["sf"]["wt"] for o in xs))),
                        "rto_freight": _r(show(sum(o["ship_rto_fact"] for o in xs))), "key": key})
        return sorted(res, key=lambda r: -r["orders"])

    recent = [o for o in shipped if (end - (o["ship_date"] or o["date"])).days < win and o["ship_fwd_fact"] > 0]

    def avg_recent(mode=None):
        xs = [o["ship_fwd_fact"] for o in recent if mode is None or o["mode"] == mode]
        return _r(show(sum(xs) / len(xs))) if xs else None

    by_state: dict[str, dict] = {}
    for o in live:
        if o["outcome"] not in COUNTED:
            continue
        st = by_state.setdefault(o["state"] or "unknown", {"state": o["state"] or "unknown", "finished": 0, "rto": 0, "open": 0,
                                                         "delivered": 0})
        if o["outcome"] in ("rto", "lost") or o["rto_shipments"]:
            st["finished"] += 1
            st["rto"] += 1
        elif o["outcome"] == "delivered":
            st["finished"] += 1
            st["delivered"] += 1
        else:
            st["open"] += 1
    for st in by_state.values():
        st["rto_rate"] = _r(st["rto"] / st["finished"], 4) if st["finished"] else None
    disputes = []
    for o in rows:
        if o["outcome"] == "excluded":
            continue
        if o["has_ledger"]:
            for r in o["ledger_rows"]:
                if r["category"] in ("weight_extra_forward", "weight_extra_rto"):
                    disputes.append({"order": o["name"], "date": r["date"].isoformat() if r["date"] else "",
                                     "courier": o["courier"], "leg": "forward" if r["category"] == "weight_extra_forward" else "return",
                                     "status": r["dispute"] or ("return leg" if r["category"] == "weight_extra_rto" else ""),
                                     "amount": _r(show(r["amount"])), "applied_weight": o["applied_weight"],
                                     "charged_weight": o["charged_weight"]})
        elif o["weight_extra"] > 0:
            disputes.append({"order": o["name"], "date": "", "courier": o["courier"], "leg": "forward", "status": "",
                             "amount": _r(show(o["weight_extra"])), "applied_weight": o["applied_weight"],
                             "charged_weight": o["charged_weight"]})
    open_rows = [{"order": o["name"], "date": o["date"].isoformat(), "mode": o["mode"], "status": o["status"],
                  "courier_status": o["sr_status"], "p_rto": _r(o["p_rto"], 4), "expected_net_revenue": _r(o["net_revenue"]),
                  "expected_contribution": _r(o["contribution"]), "shipping_basis": o["ship_basis"], "state": o["state"]}
                 for o in sorted(live, key=lambda x: x["date"]) if o["outcome"] == "open"]
    wd = {"accepted": sum(o["w_acc"] for o in rows if o["outcome"] != "excluded"),
          "rejected": sum(o["w_rej"] for o in rows if o["outcome"] != "excluded"),
          "return_leg": sum(o["w_rto"] for o in rows if o["outcome"] != "excluded")}
    return {
        "by_courier": group("courier", lambda o: o["courier"]), "by_zone": group("zone", lambda o: o["zone"]),
        "by_state": group("state", lambda o: o["state"]), "by_mode": group("mode", lambda o: o["mode"]),
        "avg_last_14d": {"cod": avg_recent("cod"), "prepaid": avg_recent("prepaid"), "all": avg_recent()},
        "avg_basis": f"forward freight incl. COD fee and weight charges, last {win} days, " +
                     ("after GST (as the P&L shows it)" if k > 1 else "before GST"),
        "rto_by_mode": [{"mode": r["mode"], "finished": r["finished"], "rto": r["rto"],
                         "rto_rate": _r(r["observed_rate"], 4) if r["observed_rate"] is not None else None,
                         "used_rate": _r(r["used_rate"], 4), "basis": r["basis"], "delivered": r["delivered"],
                         "open": r["open"], "note": r["note"]} for r in rates.values()],
        "rto_by_state": sorted(by_state.values(), key=lambda r: (-r["finished"], r["state"])),
        "open_orders": open_rows, "weight_disputes": disputes,
        "weight_dispute_totals": {kk: _r(show(v)) for kk, v in wd.items()} | {"total": _r(show(sum(wd.values())))},
        "courier_stats": stats.describe(),
        "reconciliation": _reconcile(rows, ledger, other_ship, remits, tax, end, show),
    }


def _reconcile(rows: list[dict], ledger: list[dict] | None, other_ship: list[dict], remits: list[dict], tax: Tax,
               end: date, show) -> dict:
    """The courier's wallet passbook against what the engine booked, and COD collected against the courier's payouts."""
    if ledger is None:
        return {"available": False, "note": "No wallet passbook landed (inputs/shipping_ledger.csv); shipping comes from "
                                            "shipment charges and estimates."}
    rows_in = [r for r in ledger if not r["date"] or r["date"] <= end]
    by_cat = {c: 0.0 for c in LEDGER_CATS}
    for r in rows_in:
        by_cat[r["category"]] += r["amount"]
    passbook = sum(by_cat.values())
    booked_orders = sum(sum(o["ship_fact"].values()) for o in rows if o["outcome"] not in ("excluded", "stale"))
    booked_other = sum(r["amount"] for r in other_ship if not r["date"] or r["date"] <= end)
    est = sum(sum(o["ship_est"].values()) for o in rows if o["outcome"] not in ("excluded", "stale"))
    # an AWB re-assignment that gives back more than the old AWB's own posted charges (a COD fee never posted)
    excess = []
    for o in rows:
        if not o["has_ledger"]:
            continue
        for awb in {r["awb"] for r in o["ledger_rows"] if r["category"] == "awb_reassign_reversal"}:
            own = [r for r in o["ledger_rows"] if r["awb"] == awb]
            back = -sum(r["amount"] for r in own if r["category"] == "awb_reassign_reversal")
            posted = sum(r["amount"] for r in own if r["category"] in ("forward_freight", "cod_fee"))
            if back - posted > 0.5:
                excess.append({"order": o["name"], "awb": awb, "reversed": _r(back), "posted": _r(posted),
                               "extra_credit": _r(back - posted)})
    shipped_cod = [o for o in rows if o["mode"] == "cod" and o["outcome"] not in ("excluded", "stale", "cancelled")
                   and o["has_ledger"] and o["sf"]["fwd"] > 0]
    no_cod_fee = [o["name"] for o in shipped_cod if o["cod_charged"] == 0]
    delivered_cod = sum(o["collected"] for o in rows if o["outcome"] == "delivered" and o["mode"] == "cod")
    pay = {k: sum(r[k] for r in remits if r["date"] <= end) for k in ("cod_payable", "deduction", "moved_to_wallet", "reversal", "remitted")}
    return {
        "available": True,
        "passbook_total": _r(passbook), "passbook_by_category": {k: _r(v) for k, v in by_cat.items()},
        "booked_on_orders": _r(booked_orders), "booked_not_on_a_real_order": _r(booked_other),
        "difference": _r(passbook - booked_orders - booked_other),
        "estimates_on_top": _r(est), "engine_total": _r(booked_orders + booked_other + est),
        "as_the_pnl_shows": _r(show(booked_orders + booked_other + est)),
        "units": "as billed by the courier (passbook rows; GST " + ("included" if tax.ship_incl else "on top") + ")",
        "orders_billed": sum(1 for o in rows if o["has_ledger"]),
        "orders_on_shipment_quotes": sum(1 for o in rows if o["ship_source"] == "shipment" and o["outcome"] not in ("excluded", "stale")),
        "orders_estimated": sum(1 for o in rows if o["ship_basis"] == "estimate" and o["outcome"] in COUNTED),
        "reassign_extra_credits": excess,
        "cod_orders_shipped": len(shipped_cod), "cod_orders_without_a_cod_fee": len(no_cod_fee),
        "cod_payouts": {**{k: _r(v) for k, v in pay.items()}, "payouts": sum(1 for r in remits if r["date"] <= end),
                        "cod_delivered": _r(delivered_cod),
                        "not_yet_paid_out": _r(delivered_cod - pay["cod_payable"] + pay["reversal"])},
    }


# ------------------------------------------------------------------ sources, assumptions, warnings

def _sources(root: Path, rows: list[dict], meta: list[tuple[date, float]], costing: Costing) -> list[dict]:
    inp = Path(root) / "inputs"
    out = []

    def pulled(p: Path) -> str:
        try:
            return str((json.loads(p.read_text(encoding="utf-8")) or {}).get("pulled_at") or "")[:10]
        except (OSError, ValueError, AttributeError):
            return ""
    sp = inp / "source" / "shopify_orders.json"
    last = max((o["date"] for o in rows), default=None)
    out.append({"name": "Shopify orders", "rows": len(rows), "last": last.isoformat() if last else None,
                "status": "ok" if rows else "missing", "file": "inputs/orders.csv",
                "note": f"pulled {pulled(sp)}; prices include GST; owner test orders excluded" if sp.exists() else
                        "inputs/orders.csv"})
    n_ships, _ = _count_and_last(inp / "shipments.csv")   # only counted: never held
    sr = inp / "source" / "shiprocket_pull.json"
    out.append({"name": "Shiprocket shipments and charges", "rows": n_ships,
                "last": pulled(sr) or None, "status": "ok" if n_ships else "missing", "file": "inputs/shipments.csv",
                "note": "shipment records: status, courier, zone; freight quotes only where the passbook has no rows"})
    n_led, last_led = _count_and_last(inp / "shipping_ledger.csv", "date")
    led = n_led
    out.append({"name": "Courier wallet passbook", "rows": n_led,
                "last": last_led or None,
                "status": "ok" if led else "missing", "file": "inputs/shipping_ledger.csv",
                "note": "what the courier really billed per order: freight, COD fees and reversals, weight charges, RTO"
                        if led else "not landed: shipping uses shipment quotes and estimates"})
    n_rem, last_rem = _count_and_last(inp / "cod_remittances.csv", "date")
    rem = n_rem
    out.append({"name": "COD payouts", "rows": n_rem, "last": last_rem or None,
                "status": "ok" if rem else "missing", "file": "inputs/cod_remittances.csv",
                "note": "COD cash on the payout dates; the courier's fee on each payout" if rem else
                        "not landed: COD counted as cash on delivery"})
    gwl, _ = _count_and_last(inp / "gateway_ledger.csv")
    out.append({"name": "Payment gateway export", "rows": gwl, "last": None, "status": "ok" if gwl else "missing",
                "file": "inputs/gateway_ledger.csv",
                "note": "actual fees per payment" if gwl else "not landed: gateway fee = founder.yaml fee_pct (estimate)"})
    out.append({"name": "Bill of materials", "rows": len(costing.bom), "last": None,
                "status": "ok" if costing.bom else "missing", "file": "inputs/bom.csv",
                "note": f"kit cost {costing.kit_cost:,.2f} ex GST"})
    out.append({"name": "Product recipes", "rows": len(costing.products), "last": None,
                "status": "ok" if costing.products else "missing", "file": "inputs/sku_recipe.csv", "note": "owner-edited"})
    out.append({"name": "Meta spend (daily)", "rows": len(meta), "last": meta[-1][0].isoformat() if meta else None,
                "status": "ok" if meta else "missing", "file": "meta/insights_account_daily.csv",
                "note": "spend before GST; Meta's claimed purchases are never used as revenue"})
    out.append({"name": "Owner settings", "rows": 1, "last": None,
                "status": "ok" if (Path(root) / "founder.yaml").exists() else "missing", "file": "founder.yaml",
                "note": "GST, discounts, opex, loans, stock, influencers"})
    return out


def _assumptions(root: Path, s: dict, rates: dict, end: date) -> list[dict]:
    notes = _owner_notes(root)
    g, pr, gw, ret = s["gst"], s["pricing"], s["payment_gateway"], s["returns"]

    def a(key, value, basis, said="", note=""):
        n = notes.get(key)
        if n:
            basis = "owner"
            said = said or n[0]
            when = n[1]
            try:
                d = datetime.strptime(f"{when} {end.year}", "%d %b %Y").date().isoformat() if when else ""
            except ValueError:
                d = ""
        else:
            d = ""
        x = {"key": key, "value": value, "basis": basis, "said": said, "date": d}
        if note:
            x["note"] = note
        return x
    out = [
        a("gst.rate", g["rate"], "fact", note="GST on the kit"),
        a("prices_include_gst", g["prices_include_gst"], "owner"),
        a("registered", g["registered"], "owner", note="input tax credit claimed on " + ", ".join(g.get("input_credit_on") or [])),
        a("shipping_rates_include_gst", g["shipping_rates_include_gst"], "estimate",
          note=("courier figures read as including GST (input credit 18/118 of each)" if g["shipping_rates_include_gst"]
                else "courier figures read as before GST (18% on top)") + "; the P&L shows shipping " +
               str(g["show"].get("shipping"))),
        a("ads_gst_billed_on_top", g["ads_gst_billed_on_top"], "fact"),
        a("prepaid_discount_per_order", pr["prepaid_discount_per_order"], "owner",
          note=f"applies to {pr.get('prepaid_discount_applies_to')}"),
        a("prepaid_discount_applies_to", pr.get("prepaid_discount_applies_to"), "owner",
          note="kit_orders: only prepaid orders holding a full kit (from the recipes) get the discount"),
        a("owner_expects_back", (s.get("weight_disputes") or {}).get("owner_expects_back", ""), "owner",
          note="weight-dispute charges stay booked as a cost (courier bill) on their own line; the headline also shows "
               "net income if they come back"),
        a("fee_pct", gw["fee_pct"], "estimate", note=f"{gw.get('name') or 'gateway'} fee on prepaid, + {gw.get('fee_gst', 0.18):.0%} GST"),
        a("rto_rate_cod", _r(rates["cod"]["used_rate"], 4), rates["cod"]["basis"], note=rates["cod"]["note"]),
        a("rto_rate_prepaid", _r(rates["prepaid"]["used_rate"], 4), rates["prepaid"]["basis"], note=rates["prepaid"]["note"]),
        a("rto_product_recovered", ret["rto_product_recovered"], "owner", note=f"restock loss {ret['rto_restock_loss_pct']:.0%}"),
        a("stale_unshipped_days", ret.get("stale_unshipped_days", 21), "estimate",
          note="an order with no courier label after this many days is treated as never shipped (no revenue, no cost)"),
        a("window_days", s["shipping_estimate"]["window_days"], "estimate",
          note="orders without a courier bill use the average of this many recent days by payment mode and zone"),
        a("uplift_pct", (s["shipping_estimate"].get("remote_state_uplift") or {}).get("uplift_pct", 0), "owner",
          note="extra on estimated freight to far states"),
        a("part_order_packaging", s["cogs"]["part_order_packaging"], "owner"),
        a("amounts_include_gst", (s.get("inventory") or {}).get("amounts_include_gst", True), "estimate",
          note="stock purchase amounts read as bill totals including GST"),
        a("founder_equity_in", (s.get("capital") or {}).get("founder_equity_in"), "estimate" if (s.get("capital") or {}).get("founder_equity_in") is None else "owner",
          note="empty: derived as the cash the founder had to put in"),
        (a("cod_remittance", "courier payout dates", "fact", note="COD cash on the courier's payout dates (cod_remittances.csv)")
         if (Path(root) / "inputs" / "cod_remittances.csv").exists() else
         a("cod_remittance", "at delivery", "estimate", note="COD cash counted on the delivery date (remittance lag ignored)")),
        a("platform_fee_pct", (s.get("platform_fee") or {}).get("fee_pct", 0), "owner",
          note=f"{(s.get('platform_fee') or {}).get('name') or 'store platform'} transaction fee on "
               f"{(s.get('platform_fee') or {}).get('applies_to', 'prepaid')} orders; 0 until confirmed"),
        a("gst_settlement", "20th of next month", "estimate", note="net GST payable paid the month after; credits carry forward"),
        a("employees", (s.get("opex_monthly") or {}).get("employees", 0), "owner"),
        a("provision_rate", (s.get("income_tax") or {}).get("provision_rate", 0), "owner"),
    ]
    return out


def _warnings(rows: list[dict], s: dict, tax: Tax, costing: Costing, bs: dict, rates: dict, meta, end: date,
              warnings: list[str]) -> None:
    ex = [o for o in rows if o["outcome"] == "excluded"]
    if ex:
        warnings.append(f"{len(ex)} owner test order(s) excluded: " + ", ".join(o["name"] for o in ex) + ".")
    stale = [o for o in rows if o["outcome"] == "stale"]
    if stale:
        warnings.append("Never shipped and left out of revenue (no courier label after "
                        f"{s['returns'].get('stale_unshipped_days', 21)} days): " +
                        ", ".join(f"{o['name']} ({o['date'].isoformat()}, {o['mode']}, {o['gross']:,.0f})" for o in stale) +
                        ". Cancel them in the store if they are dead.")
    pr = s["pricing"]
    disc = _f(pr.get("prepaid_discount_per_order"))
    small = [o for o in rows if o["owner_discount"] and not o["is_kit_order"]]
    if small:
        warnings.append(f"The prepaid discount of {disc:,.0f} was taken off {len(small)} prepaid order(s) of loose parts too "
                        "(" + ", ".join(f"{o['name']} price {o['gross']:,.0f}" for o in small) + "). If the discount was for kits "
                        "only, set pricing.prepaid_discount_applies_to: kit_orders.")
    paid_cancel = [o for o in rows if o["outcome"] == "cancelled" and o["mode"] == "prepaid" and o["financial_status"] == "paid"
                   and o["refunded"] == 0]
    if paid_cancel:
        warnings.append("Cancelled prepaid order(s) still show PAID with no refund in the store: " +
                        ", ".join(o["name"] for o in paid_cancel) + ". Check the gateway that the money went back; they "
                        "are left out of revenue.")
    tagged = [o for o in rows if "rto" in o["tags"].lower() and o["outcome"] == "delivered"]
    if tagged:
        warnings.append("Store tags say RTO but the courier says delivered: " + ", ".join(o["name"] for o in tagged) +
                        " (counted as delivered).")
    resh = [o for o in rows if o["reshipments"] and o["outcome"] not in ("excluded",)]
    if resh:
        warnings.append("Reshipped after a return to origin: " + ", ".join(o["name"] for o in resh) +
                        "; both legs and the return freight are counted, the outcome follows the new shipment.")
    att = [o for o in rows if o["outcome"] == "open" and "undelivered" in o["sr_status"].lower()]
    if att:
        warnings.append("Failed delivery attempts, likely to return: " + ", ".join(f"{o['name']} ({o['mode']})" for o in att) +
                        " (still forecast at their payment mode's RTO rate).")
    disp = [o for o in rows if o["weight_extra"] > 0 and o["outcome"] not in ("excluded",)]
    big = [o for o in disp if o["applied_weight"] and o["charged_weight"] >= 3 * o["applied_weight"]]
    if disp:
        acc = sum(o["w_acc"] for o in disp)
        rej = sum(o["w_rej"] for o in disp)
        rto_w = sum(o["w_rto"] for o in disp)
        warnings.append(f"Courier weight disputes: charges of {sum(o['weight_extra'] for o in disp):,.2f} (as billed) on "
                        f"{len(disp)} orders are booked as a cost on their own line (under dispute): "
                        f"{rej:,.2f} where the courier rejected the dispute, {acc:,.2f} accepted, {rto_w:,.2f} on return "
                        "legs. Orders: " + ", ".join(o["name"] for o in disp) + "." +
                        (f" {len(big)} were billed at 3x or more the declared weight (" +
                        ", ".join(f"{o['name']} {o['charged_weight']:g} kg" for o in big[:12]) +
                        ("…" if len(big) > 12 else "") + "): raise them with the courier." if big else ""))
    inv = s.get("inventory") or {}
    kits_bought = sum(_f(p.get("units_kits")) for p in inv.get("purchases") or [])
    kits_out = sum(o["kits"] * o["w_rev"] for o in rows if o["outcome"] in COUNTED)
    if bs["_inventory"] < 0:
        warnings.append(f"Inventory is negative ({bs['_inventory']:,.2f}): the goods shipped cost more at BOM prices than the "
                        "stock purchases in founder.yaml. A stock purchase is missing (add it under inventory.purchases); "
                        "cash and the founder money in are understated by the same amount.")
    if kits_bought and kits_out > kits_bought:
        warnings.append(f"About {kits_out:,.0f} kits have gone to customers but founder.yaml records {kits_bought:,.0f} kits "
                        "bought. Add the later stock batch(es).")
    paid = sum(_f(p.get("amount")) for p in inv.get("purchases") or [])
    if kits_bought and costing.kit_cost:
        per = paid / kits_bought
        if per < 0.8 * costing.kit_cost or per > 1.25 * costing.kit_cost:
            warnings.append(f"Stock bought works out at {per:,.0f} per kit but the BOM kit cost is {costing.kit_cost:,.0f}. "
                            "One of them is off (missing bills, or BOM prices that include more than the batch did).")
    for m in MODES:
        r = rates[m]
        if r["basis"] == "estimate":
            warnings.append(f"{m.upper()} RTO rate uses the fallback {r['used_rate']:.0%}: {r['note']}.")
    if meta and meta[-1][0] < end - timedelta(days=2):
        warnings.append(f"Meta spend is only known to {meta[-1][0].isoformat()}; later days count as 0.")
    if not meta:
        warnings.append("No Meta spend file (meta/insights_account_daily.csv); marketing shows 0.")
    if bs["check"] and abs(bs["check"]) > 0.05:
        warnings.append(f"Balance sheet does not balance by {bs['check']:,.2f}. This is an engine bug: report it.")
    est_ship = [o for o in rows if o["ship_basis"] == "estimate" and o["outcome"] in COUNTED]
    if est_ship:
        warnings.append(f"{len(est_ship)} order(s) have no courier bill yet; their freight is an estimate.")
    if (s.get("capital") or {}).get("founder_equity_in") is None:
        warnings.append("Founder money in is derived (the cash needed so the bank never went below 0). Enter the real "
                        "amount in founder.yaml capital.founder_equity_in.")


# ------------------------------------------------------------------ report

def _clean(o: dict) -> dict:
    return {k: v for k, v in o.items() if not k.startswith("_")}


def report(root: Path, start=None, end=None) -> dict:
    """The founder report for one brand (docs/founder-mode/PRD.md contract). start/end: ISO dates or date objects;
    defaults: founder.yaml start_date and the newest data date. Statements cover [start, end]; the balance sheet is as
    of end and includes everything before it."""
    root = Path(root)
    s = load_settings(root)
    out = _build(root, s, start, end)
    # the same books under the other reading of the courier's figures (GST included or on top), so the owner sees what
    # that one setting is worth
    alt = copy.deepcopy(s)
    alt["gst"]["shipping_rates_include_gst"] = not bool(s["gst"].get("shipping_rates_include_gst"))
    other = None
    if Tax(s).rate:   # with no GST both readings are the same books: skip the second build (it doubles the time)
        try:
            other = _build(root, alt, start, end, light=True)
        except Exception:
            other = None
    now = bool(s["gst"].get("shipping_rates_include_gst"))
    h = out["headline"]
    out["sensitivity"] = {"shipping_rates_include_gst": {
        "setting": now, "owner_confirmed": "shipping_rates_include_gst" in _owner_notes(root),
        "net_income": h["net_income"], "net_income_other_reading": other["headline"]["net_income"] if other else None,
        "shipping_as_shown": next((ln["total"] for ln in out["income_statement"]["lines"] if ln["key"] == "shipping"), None),
        "shipping_as_shown_other_reading": next((ln["total"] for ln in other["income_statement"]["lines"]
                                                 if ln["key"] == "shipping"), None) if other else None,
        "breakeven_cac_other_reading": other["break_even"]["current"]["cac"] if other else None,
        "note": ("Courier figures read as INCLUDING 18% GST (input credit 18/118 of each)" if now else
                 "Courier figures read as BEFORE GST (18% paid on top)") +
                "; the other reading is shown for comparison."}}
    return out


# The per-order work (order records, their economics, the full-history statements, break-even, unit economics,
# shipping views, warnings) depends on the end date and the settings, never on the start date. A large store's base
# takes about a minute and the console asks for several ranges that end on the same day (yesterday, the last 7, 30
# and 90 days), so it is built once per end date and reused. It holds every order (about 2 GB on a 428k-order store,
# with the other GST reading's), so it is let go after 90 idle seconds: long enough for the burst of ranges the
# console asks for on open, short enough that the server is back near its resting size soon after.
_BASE: dict = {}
_BASE_LOCK = threading.Lock()
_BASE_IDLE = 90.0   # seconds without a report before the base is let go
_BASE_LAST = [0.0]
_BASE_TIMER: list = [None]


def _inputs_stamp(root: Path) -> tuple:
    """Every file the base reads: inputs/ and meta/ (any depth), the settings files, today's live numbers and this
    engine. A change to any of them builds a new base."""
    root = Path(root)
    files: list[Path] = []
    for d in ("inputs", "meta"):
        if (root / d).is_dir():
            files += sorted(x for x in (root / d).rglob("*") if x.is_file())
    files += [root / "founder.yaml", root / "workspace.yaml", root / "outputs" / "live" / "today.json", Path(__file__)]
    return tuple((str(f), _stamp(f)) for f in files)


def _drop_idle_base() -> None:
    with _BASE_LOCK:
        if time.monotonic() - _BASE_LAST[0] >= _BASE_IDLE - 1:
            _BASE.clear()
            _BASE_TIMER[0] = None
            return
        wait = _BASE_IDLE - (time.monotonic() - _BASE_LAST[0])
        t = _BASE_TIMER[0] = threading.Timer(wait, _drop_idle_base)
        t.daemon = True
        t.start()


def clear_base() -> None:
    """Let go of the shared base now (tests, or a caller that knows the data changed)."""
    with _BASE_LOCK:
        _BASE.clear()


_DATA_END: dict = {}   # (root, inputs stamp, today) -> the day; one brand's latest only


def data_end(root: Path, stamp: tuple | None = None) -> date:
    """The day a report with no end date ends on: the newest order or Meta day (today when there is no data). Worked
    out once per version of the data: it reads every order."""
    stamp = stamp or _inputs_stamp(root)
    key = (str(Path(root).resolve()), stamp, date.today().isoformat())
    hit = _DATA_END.get(key)
    if hit is None:
        raw_orders = _load_orders(root)[0]
        newest = [d for d in (_d(o.get("created_at")) for o in raw_orders) if d] + [d for d, _ in _load_meta(root)]
        hit = max(newest) if newest else date.today()
        _DATA_END.clear()
        _DATA_END[key] = hit
    return hit


def _base_for(root: Path, s: dict, end, light: bool) -> dict:
    stamp = _inputs_stamp(root)
    # keyed by the day the report really ends, so "no end given" and "ends on the newest data day" share one base
    key = (str(Path(root).resolve()), json.dumps(s, sort_keys=True, default=str), str(_d(end) or data_end(root, stamp)),
           bool(light), stamp, date.today().isoformat())
    with _BASE_LOCK:
        _BASE_LAST[0] = time.monotonic()
        hit = _BASE.get(key)
        if hit is None:
            for k in [k for k in _BASE if k[2] != key[2] or k[4] != key[4] or k[5] != key[5] or k[0] != key[0]]:
                _BASE.pop(k)   # another end date or older data: let go before building, so two never sit side by side
    if hit is not None:
        return hit
    b = _base(root, s, end, light)
    with _BASE_LOCK:
        _BASE[key] = b
        _BASE_LAST[0] = time.monotonic()
        if _BASE_TIMER[0] is None:
            t = _BASE_TIMER[0] = threading.Timer(_BASE_IDLE, _drop_idle_base)
            t.daemon = True
            t.start()
    return b


def _build(root: Path, s: dict, start=None, end=None, light: bool = False) -> dict:
    b = _base_for(root, s, end, light)
    tax, costing, meta, rows, costs = b["tax"], b["costing"], b["meta"], b["rows"], b["costs"]
    end_d, first, months_all, prov, lines_def = b["end_d"], b["first"], b["months_all"], b["prov"], b["lines_def"]
    is_full, gst_full, events, cf_full, cod_basis = b["is_full"], b["gst_full"], b["events"], b["cf_full"], b["cod_basis"]
    start_d = _d(start) or first
    months = [m for m in months_all if m >= _month(start_d)]

    inc = _income_statement(rows, costs, months, start_d, end_d, prov, lines_def) if start_d > first else is_full
    gst = _gst_ledger(rows, costs, months, start_d, end_d, end_d) if start_d > first else gst_full
    cf = _cash_flow(events, s, months, start_d, end_d, first, cod_basis) if start_d > first else cf_full
    be = copy.deepcopy(b["be"])
    tot = {ln["key"]: ln["total"] for ln in inc["lines"]}
    head = {"net_income": tot["net_income"]}
    if light:
        return {"headline": head, "income_statement": copy.deepcopy(_clean(inc)), "break_even": be}
    bs, rates = b["bs"], b["rates"]
    ue, ship, warnings = copy.deepcopy(b["ue"]), copy.deepcopy(b["ship"]), list(b["warnings"])
    return _finish_report(root, s, tax, costing, meta, rows, rates, start_d, end_d, months, inc, gst, cf, cf_full, bs,
                          be, ue, ship, warnings, tot, b)


def _base(root: Path, s: dict, end, light: bool) -> dict:
    """Everything in a report that depends only on the end date and the settings (see _BASE)."""
    tax = Tax(s)
    warnings: list[str] = []
    costing = Costing.load(root, s)
    meta = _load_meta(root)
    meta_val = _load_meta_value(root)
    raw_orders = _load_orders(root)[0]   # read-only; shared with _order_rows
    newest = [d for d in (_d(o.get("created_at")) for o in raw_orders) if d] + [d for d, _ in meta]
    end_d = _d(end) or (max(newest) if newest else date.today())
    first_data = min(newest) if newest else end_d
    start_cfg = _d(s.get("start_date"))
    platform_all = _load_platform(root)
    dated = [_d(x.get("date")) for x in (s.get("one_off_costs") or []) + (s.get("marketing_other") or []) +
             ((s.get("inventory") or {}).get("purchases") or []) + ((s.get("capital") or {}).get("loans") or [])]
    dated += [r["service_span"][0] for r in platform_all if r.get("service_span") and r["date"] <= end_d]
    first = min([d for d in dated + [start_cfg, first_data] if d] or [end_d])
    months_all = _months(first, end_d)

    ledger = _load_ledger(root)
    remits = [r for r in _load_remits(root) if r["date"] <= end_d]
    known = {str(o.get("order_id")) for o in raw_orders}
    gateway_by = _load_gateway(root, known)
    excluded_ids = {str(o.get("order_id")) for o in raw_orders if _true(o.get("owner_test")) or o.get("excluded_reason")}
    ledger_by = _ledger_summary([r for r in ledger or [] if r["order_id"] in known and r["order_id"] not in excluded_ids], end_d)
    other_ship = [r for r in ledger or [] if r["order_id"] not in known or r["order_id"] in excluded_ids]
    platform = [r for r in platform_all if r["date"] <= end_d]
    billed = bool(platform)
    rows = _order_rows(root, s, tax, costing, end_d, warnings, ledger_by, gateway_by)
    rates = _rto_rates(rows, s, end_d)
    stats = _ship_estimator(rows, s, end_d, ledger_on=ledger is not None)
    _economics(rows, s, tax, rates, end_d, stats, platform_billed=billed)
    _remit_alloc(rows, tax, remits)
    platform_est = _platform_alloc(rows, s, platform) if billed else []
    costs = _dated_costs(s, tax, meta, months_all, end_d, first, remits, other_ship, platform, platform_est)
    lines_def = _is_lines(s, billed)
    prov = _f(s["income_tax"].get("provision_rate"))

    is_full = _income_statement(rows, costs, months_all, first, end_d, prov, lines_def)
    gst_full = _gst_ledger(rows, costs, months_all, first, end_d, end_d)
    events = _cash_events(rows, costs, s, tax, gst_full["_vals"]["net_payable"], end_d, remits)
    cod_basis = "fact" if remits else "estimate"
    cf_full = _cash_flow(events, s, months_all, first, end_d, first, cod_basis)
    bs = _balance_sheet(rows, s, tax, costs, is_full, gst_full, cf_full, events, end_d, remits)
    be = _break_even(rows, s, tax, costing, rates, stats, meta, meta_val, remits, end_d, first)
    b = {"tax": tax, "costing": costing, "meta": meta, "rows": rows, "costs": costs, "end_d": end_d, "first": first,
         "months_all": months_all, "prov": prov, "lines_def": lines_def, "is_full": is_full, "gst_full": gst_full,
         "events": events, "cf_full": cf_full, "cod_basis": cod_basis, "be": be}
    if light:
        return b
    ue = _unit(rows, meta, end_d, first, tax)
    ue["breakeven_cac"], ue["breakeven_roas"] = be["current"]["cac"], be["current"]["roas"]
    ship = _shipping_views(rows, rates, tax, end_d, stats.win, ledger, other_ship, remits, stats)
    _warnings(rows, s, tax, costing, bs, rates, meta, end_d, warnings)
    _ledger_warnings(rows, ship, bs, remits, stats, warnings)
    b.update(bs=bs, rates=rates, ue=ue, ship=ship, warnings=warnings,
             sources=_sources(root, rows, meta, costing), assumptions=_assumptions(root, s, rates, end_d),
             cogs=costing.table())
    return b


def _finish_report(root, s, tax, costing, meta, rows, rates, start_d, end_d, months, inc, gst, cf, cf_full, bs, be, ue,
                   ship, warnings, tot, b) -> dict:
    in_range = [o for o in rows if start_d <= o["date"] <= end_d]
    counted = [o for o in in_range if o["outcome"] in COUNTED]
    spend = sum(x for d, x in meta if start_d <= d <= end_d)
    est_rev = sum(o["est_revenue"] for o in counted)
    cash_close = cf["closing_cash"].get(months[-1]) if months else cf_full["_close"]
    gst_total = sum(gst["_vals"]["net_payable"].values())
    brand = Path(root).name
    try:
        ws = yaml.safe_load((root / "workspace.yaml").read_text(encoding="utf-8")) or {}
        brand = str(ws.get("brand") or brand)
    except (OSError, yaml.YAMLError):
        pass

    def order_out(o: dict) -> dict:
        sp = o["ship_part_shown"]
        return {"order": o["name"], "date": o["date"].isoformat(), "mode": o["mode"], "status": o["status"],
                "outcome": o["outcome"], "products": o["products"],
                "collected": _r(o["collected"] if o["outcome"] in ("delivered", "open") else 0),
                "net_revenue": _r(o["net_revenue"]), "cogs": _r(o["cogs"]), "cogs_recovered": _r(o["cogs_recovered"]),
                "shipping": _r(o["ship_shown"]),
                "shipping_basis": o["ship_basis"] if (o["ship_ex"] or o["outcome"] in COUNTED) else "none",
                "shipping_source": o["ship_source"],
                "gateway": _r(o["gateway"]), "gateway_basis": o["gateway_basis"], "platform_fee": _r(o["platform"]),
                "p_rto": _r(o["p_rto"], 4), "contribution": _r(o["contribution"]),
                "state": o["state"], "zone": o["zone"], "courier": o["courier"], "excluded": o["excluded"],
                "excluded_reason": o["excluded_reason"], "exclude_reason": o["excluded_reason"], "gross": _r(o["gross"]),
                "gross_price": _r(o["gross"]), "discount": _r(o["owner_discount"]),
                "gst": _r(o["gst"]), "gst_saved": _r(o["gst_saved"]),
                "shipping_forward": _r(sp["fwd"]), "shipping_cod_fee": _r(sp["cod"]),
                "shipping_weight": _r(sp["wt"]), "shipping_rto": _r(sp["rto"]),
                "weight_extra_ex_gst": _r(tax.ship_ex(o["weight_extra"])), "kits": o["kits"], "sr_status": o["sr_status"],
                "awbs": o["awb_count"], "shipping_note": o["ship_note"]}

    wt_line = tot.get("ship_weight", 0.0)
    fixed_recurring = sum(tot.get(k, 0.0) for k in ("opex_employees", "opex_software", "opex_rent", "opex_professional", "opex_other"))
    fixed_one_off = tot.get("opex_one_off", 0.0)
    fixed_total = fixed_recurring + fixed_one_off + tot.get("depreciation", 0.0)
    rto_finished = [o for o in counted if o["outcome"] == "rto"]
    rto_econ = {
        "rto_orders": len(rto_finished),
        "open_orders": sum(1 for o in counted if o["outcome"] == "open"),
        "gst_saved": _r(sum(o["gst_saved"] for o in counted)),
        "cogs_recovered": _r(sum(o["cogs_recovered"] for o in counted)),
        "forward_freight_lost": _r(sum(o["ship_part_shown"]["fwd"] for o in rto_finished)),
        "reverse_freight_lost": _r(sum(o["ship_part_shown"]["rto"] for o in counted)),
        "finished_rto_loss": _r(sum(-o["contribution"] for o in rto_finished)),
        "note": "On returned packages, GST is not owed (saved) and goods return to inventory (COGS recovered); only forward + reverse freight are lost.",
    }
    out = {
        "brand": brand, "currency": s.get("currency") or "INR", "as_of": end_d.isoformat(),
        "range": {"start": start_d.isoformat(), "end": end_d.isoformat()},
        "enabled": bool(s.get("founder_mode")),
        "sources": copy.deepcopy(b["sources"]),
        "assumptions": copy.deepcopy(b["assumptions"]),
        "headline": {
            "net_revenue": tot["net_revenue"], "gross_profit": tot["gross_profit"],
            "contribution_after_marketing": tot["contribution_after_marketing"],
            "fixed_costs_recurring": _r(fixed_recurring),
            "fixed_costs_one_off": _r(fixed_one_off),
            "fixed_costs_total": _r(fixed_total),
            "period_days": max(1, (end_d - start_d).days + 1),
            "net_income": tot["net_income"],
            "net_income_if_weight_disputes_refunded": _r(tot["net_income"] + wt_line),
            "weight_disputes": _r(wt_line),
            "rto_economics": rto_econ,
            "orders_real": sum(1 for o in in_range if not o["excluded"]),
            "orders_excluded": sum(1 for o in in_range if o["excluded"]),
            "orders_counted": len(counted),
            "orders_cancelled": sum(1 for o in in_range if o["outcome"] == "cancelled"),
            "orders_stale": sum(1 for o in in_range if o["outcome"] == "stale"),
            "orders_open": sum(1 for o in in_range if o["outcome"] == "open"),
            "rto_rate": {m: _r(rates[m]["used_rate"], 4) for m in MODES},
            "meta_spend": _r(spend), "cac_meta": _r(spend / len(counted)) if counted else 0.0,
            "breakeven_roas": be["current"]["roas"], "breakeven_cac": be["current"]["cac"],
            "breakeven_roas_blended": be["blended"]["roas"], "breakeven_cac_blended": be["blended"]["cac"],
            "cash": _r(cash_close), "gst_payable": _r(gst_total),
            "cod_receivable": _r(bs["_cod_receivable"]),
            "estimate_share": _r(est_rev / tot["net_revenue"], 4) if tot["net_revenue"] else 0.0,
            "contribution": tot["contribution"],
        },
        "income_statement": copy.deepcopy(_clean(inc)),
        "gst": copy.deepcopy(_clean(gst)),
        "cash_flow": copy.deepcopy(_clean(cf)),
        "balance_sheet": copy.deepcopy(_clean(bs)),
        "unit_economics": ue,
        "break_even": be,
        "orders": [order_out(o) for o in sorted(in_range, key=lambda x: (x["date"], x["name"]), reverse=True)],
        "shipping": ship,
        "cogs": copy.deepcopy(b["cogs"]),
        "warnings": warnings,
    }
    return out


def _platform_alloc(rows: list[dict], s: dict, platform: list[dict]) -> list[tuple]:
    """With the platform's bills landed, its transaction fees are booked from the bills. This spreads them over the
    orders they cover (o['platform_alloc'], for per-order views) and returns [(date, fee)] estimates for orders newer
    than the last billed fee (at founder.yaml platform_fee.fee_pct)."""
    pf = s.get("platform_fee") or {}
    pct, to = _f(pf.get("fee_pct")), str(pf.get("applies_to") or "prepaid")
    fees = [r for r in platform if r["category"] == "transaction_fee"]
    last = max((r["date"] for r in fees), default=None)
    pays = [o for o in rows if o["outcome"] in COUNTED and (to == "all" or o["mode"] == "prepaid")]
    covered = [o for o in pays if last and o["date"] <= last]
    total = sum(r["amount"] for r in fees)
    gross = sum(o["gross"] for o in covered)
    rate = total / gross if gross else 0.0
    est = []
    for o in rows:
        o["platform_alloc"] = 0.0
    for o in pays:
        if last and o["date"] <= last:
            o["platform_alloc"] = rate * o["gross"] if o["outcome"] in COUNTED else 0.0
        elif o["outcome"] in COUNTED:
            o["platform_alloc"] = pct * o["gross"]
            est.append((o["date"], pct * o["gross"]))
    return est


def _ledger_warnings(rows: list[dict], ship: dict, bs: dict, remits: list[dict], stats: ShipStats,
                     warnings: list[str]) -> None:
    rec = ship.get("reconciliation") or {}
    if not rec.get("available"):
        return
    if abs(rec.get("difference") or 0) > 0.5:
        warnings.append(f"The courier passbook total {rec['passbook_total']:,.2f} and the charges booked "
                        f"{rec['booked_on_orders'] + rec['booked_not_on_a_real_order']:,.2f} differ by "
                        f"{rec['difference']:,.2f}. This is an engine bug: report it.")
    xs = rec.get("reassign_extra_credits") or []
    if xs:
        warnings.append(f"{len(xs)} AWB re-assignment credit(s) gave back {sum(x['extra_credit'] for x in xs):,.2f} more "
                        "than the courier posted on the old AWB (about the COD fee quote, never posted as its own row): " +
                        ", ".join(f"{x['order']} +{x['extra_credit']:,.2f}" for x in xs) +
                        ". Booked as billed (it lowers forward freight); the courier may claw it back later.")
    if stats.cod_n:
        warnings.append(f"The courier billed a COD fee on only {stats.cod_billed_n} of {stats.cod_n} shipped COD orders "
                        f"(always with the freight: {stats.cod_late} of {stats.cod_rows} fee rows came later). Only billed "
                        "fees are booked; the shipment's COD charge quote is never booked.")
    recv = bs.get("_cod_receivable") or 0.0
    if remits and recv < -1:
        warnings.append(f"The courier has paid out {abs(recv):,.2f} more COD than the delivered COD orders hold: an order "
                        "counted as open or returned was delivered and paid. Check the courier status.")


def summary(rep: dict) -> str:
    h = rep["headline"]
    cur = rep.get("currency", "")
    lines = [f"Founder report: {rep['brand']}  {rep['range']['start']} to {rep['range']['end']} ({cur})",
             f"  orders: {h['orders_real']} real, {h['orders_excluded']} owner tests excluded, {h['orders_counted']} counted "
             f"({h['orders_cancelled']} cancelled, {h['orders_stale']} never shipped, {h['orders_open']} open)",
             f"  RTO rate used: COD {h['rto_rate']['cod']:.1%}, prepaid {h['rto_rate']['prepaid']:.1%}",
             f"  net revenue {h['net_revenue']:,.2f}  gross profit {h['gross_profit']:,.2f}  contribution {h['contribution']:,.2f}",
             f"  Meta {h['meta_spend']:,.2f}  CAC {h['cac_meta']:,.2f}  break-even CAC {h['breakeven_cac']:,.2f}  "
             f"break-even ROAS {h['breakeven_roas'] if h['breakeven_roas'] is not None else 'n/a'}",
             f"  contribution after marketing {h['contribution_after_marketing']:,.2f}  net income {h['net_income']:,.2f}",
             f"  cash {h['cash']:,.2f}  GST payable {h['gst_payable']:,.2f}  balance sheet check {rep['balance_sheet']['check']:,.2f}",
             f"  estimates: {h['estimate_share']:.1%} of net revenue"]
    if rep["warnings"]:
        lines.append(f"  {len(rep['warnings'])} warning(s):")
        lines += [f"   - {w}" for w in rep["warnings"]]
    return "\n".join(lines)


def _land_if_newer(root: Path) -> dict | None:
    from core.connect import founder_ingest as fi
    inp = root / "inputs"
    pairs = [(inp / "source" / "shopify_orders.json", inp / "orders.csv"),
             (inp / "source" / "shiprocket_pull.json", inp / "shipments.csv")]
    pb, bill = fi.default_passbook(root), fi.default_platform_billing(root)
    if pb:
        pairs.append((pb, inp / "shipping_ledger.csv"))
    if bill:
        pairs.append((bill, inp / "platform_billing.csv"))
    if any(src.exists() and (not dst.exists() or src.stat().st_mtime > dst.stat().st_mtime) for src, dst in pairs):
        return fi.land(root)
    return None


# ------------------------------------------------------------------ the media-buyer pack reads the founder break-even

def pack_breakeven(root: Path) -> float | None:
    """For a founder-mode brand: the founder engine's CURRENT break-even ROAS (outputs/founder/report.json
    break_even.current.roas), the bar the media-buyer pack judges Meta against. None for any other brand, or before the
    founder report exists, so the pack falls back to its own figure."""
    root = Path(root)
    try:
        s = yaml.safe_load((root / "founder.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    if not (isinstance(s, dict) and s.get("founder_mode") is True):
        return None
    try:
        rep = json.loads((root / "outputs" / "founder" / "report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    v = ((rep.get("break_even") or {}).get("current") or {}).get("roas")
    try:
        return float(v) if v else None
    except (TypeError, ValueError):
        return None


def _write_text_like(path: Path, text: str) -> None:
    """Write text keeping the old file's line endings."""
    crlf = path.exists() and b"\r\n" in path.read_bytes()[:4096]
    data = text.replace("\r\n", "\n")
    path.write_bytes((data.replace("\n", "\r\n") if crlf else data).encode("utf-8"))


def sync_pack(root: Path, rep: dict) -> dict:
    """Hands the founder engine's measured numbers to the media-buyer pack, for a founder-mode brand:
    inputs/cost_assumptions.csv per-order cost rows (computed, marked [observed]) and the 'Break-even (measured)'
    section of brand_brain/09_economics.md. Writes only files that already exist. Returns what changed."""
    from core.engine.currency import code, symbol
    root = Path(root)
    rep_cur = code(rep.get("currency"))
    sym = symbol(rep_cur)
    be = rep.get("break_even") or {}
    cur, bl = be.get("current") or {}, be.get("blended") or {}
    if not cur.get("cac"):
        return {}
    done: dict = {}
    pm = cur.get("per_mode") or {}
    mix = cur.get("mix") or {}
    today = rep.get("as_of") or date.today().isoformat()
    ship = sum(mix.get(m, 0) * ((pm.get(m) or {}).get("delivered", {}).get("forward_freight", 0) +
                                (pm.get(m) or {}).get("delivered", {}).get("weight", 0) +
                                (1 - (pm.get(m) or {}).get("rto_rate", 0)) * (pm.get(m) or {}).get("delivered", {}).get("cod_fee", 0))
               for m in MODES)
    cod = pm.get("cod") or {}
    pre = pm.get("prepaid") or {}
    price = cur.get("price") or 0
    pay = ((pre.get("delivered") or {}).get("gateway", 0) + (pre.get("delivered") or {}).get("platform", 0))
    vals = {
        "shipping_per_order": (round(ship), f"[observed] founder engine {today}: forward freight + weight-dispute charges + "
                               "COD fee per order from the courier passbook, mixed by payment mode, before GST (credited)"),
        "rto_rate_of_cod_pct": (round(100 * (cod.get("rto_rate") or 0), 1),
                                f"[observed] founder engine {today}: COD returns to origin over finished COD orders"),
        "rto_cost_per_rto_order": (round((cod.get("rto") or {}).get("rto_freight", 0)),
                                   f"[observed] founder engine {today}: return freight + return weight charge per RTO from "
                                   "the courier passbook, before GST (forward freight is in shipping_per_order)"),
        "gateway_fee_pct_prepaid": (round(100 * pay / price, 2) if price else 0,
                                    f"[observed] founder engine {today}: gateway fee + platform transaction fee per prepaid "
                                    "order as a share of the store price"),
    }
    ca = root / "inputs" / "cost_assumptions.csv"
    if ca.exists():
        with ca.open(encoding="utf-8-sig", newline="") as fh:
            rd = csv.DictReader(fh)
            cols = rd.fieldnames or ["key", "value", "unit", "basis", "valid_from"]
            rows = list(rd)
        seen = set()
        for r in rows:
            if r.get("key") in vals and not str(r.get("valid_from") or "").strip():
                v, why = vals[r["key"]]
                r["value"], r["basis"] = (f"{v:g}" if isinstance(v, float) else str(v)), why
                seen.add(r["key"])
        for k, (v, why) in vals.items():
            if k not in seen:
                rows.append({"key": k, "value": f"{v:g}" if isinstance(v, float) else str(v),
                             "unit": "%" if k.endswith("_pct") or k.endswith("pct_prepaid") else (rep_cur or "INR"), "basis": why,
                             "valid_from": ""})
        import io
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
        _write_text_like(ca, buf.getvalue())
        done["cost_assumptions"] = {k: v for k, (v, _) in vals.items()}
    md = root / "brand_brain" / "09_economics.md"
    if md.exists():
        text = md.read_text(encoding="utf-8").replace("\r\n", "\n")
        cf = (cur.get("after_fixed_costs") or {})
        periods = be.get("price_periods") or []
        per = "; ".join(f"{sym}{p['price']:,.0f} from {p['from']} to {p['to']} ({p['orders']} single-kit orders, break-even "
                        f"ROAS {p.get('breakeven_roas') or 'n/a'})" for p in periods)
        wr = cur.get("if_weight_disputes_refunded") or {}
        body = "\n".join([
            "## Break-even (measured)", "",
            f"- Current break-even (the bar the pack judges Meta against): **ROAS {cur.get('roas')}**, or a Meta cost per "
            f"order of **{sym}{cur.get('cac'):,.0f}**, at today's kit price {sym}{price:,.0f} (prepaid collects "
            f"{sym}{pre.get('collected', 0):,.0f}), the last {cur.get('window_days')} days' mix ({mix.get('prepaid', 0):.0%} prepaid), "
            f"RTO {cod.get('rto_rate', 0):.1%} COD / {pre.get('rto_rate', 0):.1%} prepaid, courier costs from the passbook, "
            f"before GST where it is credited [observed: outputs/founder/report.json break_even.current, {today}].",
            f"- Blended since launch (both prices): ROAS {bl.get('roas')}, cost per order {sym}{(bl.get('cac') or 0):,.0f}, over "
            f"{bl.get('orders')} real orders [observed: outputs/founder/report.json break_even.blended, {today}].",
            f"- Price periods: {per or 'none found'} [observed: orders].",
            f"- Per order: a delivered COD kit leaves {sym}{(cod.get('delivered') or {}).get('contribution', 0):,.0f}, a delivered "
            f"prepaid kit {sym}{(pre.get('delivered') or {}).get('contribution', 0):,.0f}; one COD return to origin costs "
            f"{sym}{-(cod.get('rto') or {}).get('contribution', 0):,.0f} [observed: break_even.current.per_mode].",
            f"- If the weight-dispute charges come back: break-even ROAS {wr.get('roas')} (cost per order {sym}{(wr.get('cac') or 0):,.0f}).",
            f"- After fixed costs ({sym}{cf.get('fixed_costs_month', 0):,.0f} a month over {cf.get('orders_per_month', 0):g} orders a "
            f"month): ROAS {cf.get('roas')}, cost per order {sym}{(cf.get('cac') or 0):,.0f}.",
            "- Meta's pixel records the store order total incl. GST (prepaid too: the discount is off-store); "
            f"Meta's value per purchase over the window was {sym}{(cur.get('meta_value_per_purchase') or 0):,.0f}.",
            "- Per-order costs the pack uses are written to inputs/cost_assumptions.csv by the founder engine [observed].",
            "- Target ROAS: not set by the owner yet. Until it is, the agent judges against the current break-even.", ""])
        i = text.find("## Break-even (measured)")
        if i >= 0:
            j = text.find("\n## ", i + 5)
            new = text[:i] + body + (text[j + 1:] if j >= 0 else "")
        else:
            new = text.rstrip("\n") + "\n\n" + body
        if new != text:
            _write_text_like(md, new)
            done["brand_brain"] = "09_economics.md Break-even (measured)"
    return done


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.engine.founder")
    ap.add_argument("brand_folder")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--no-land", action="store_true", help="do not land newer raw pulls first")
    ap.add_argument("--no-pack", action="store_true", help="do not hand the break-even and per-order costs to the pack")
    a = ap.parse_args(argv)
    root = Path(a.brand_folder).resolve()
    t0 = time.perf_counter()
    if not a.no_land:
        landed = _land_if_newer(root)
        if landed:
            print("landed fresh pulls:", json.dumps(landed))
    rep = report(root, a.start, a.end)
    out = root / "outputs" / "founder" / "report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    print(summary(rep))
    if rep.get("enabled") and not a.no_pack and not a.start and not a.end:
        synced = sync_pack(root, rep)
        if synced:
            print("  pack:", json.dumps(synced, ensure_ascii=False))
    print(f"  wrote {out} in {time.perf_counter() - t0:.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
