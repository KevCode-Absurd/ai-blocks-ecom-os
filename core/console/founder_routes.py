"""Founder mode routes (docs/founder-mode/PRD.md, ticket F4): the money picture for a brand owner who runs the store.

    GET  /api/desk/founder?start=&end=      the report from core.engine.founder.report() (cached until inputs change),
                                            with the newest ORDERS_SHOWN orders and orders_total
    GET  /api/desk/founder/orders           the report's orders a page at a time: filter, search, sort, totals
    GET  /api/desk/founder/cogs             bill of materials, kit cost and what is inside each product
    POST /api/desk/founder/cogs/price       {items: [{product, qty}]} -> {lines, total}
    POST /api/desk/founder/settings         (owner) allowed keys in founder.yaml; writes founder.yaml.bak first
    POST /api/desk/founder/recipe           (owner) {product, components: [{component, qty}]} -> inputs/sku_recipe.csv

A brand has founder mode when clients/<id>/founder.yaml says `founder_mode: true`. Without it every GET answers
{"enabled": false, "why": ...} and the console hides the Founder screen (api.brand() carries `founder_mode`).

FOUNDER_FIXTURE=<path to a report .json> serves that file instead of running the engine (tests and UI work). The engine
is imported lazily, so the console runs before core/engine/founder.py exists. Read-only towards every outside system:
the only writes are founder.yaml and inputs/sku_recipe.csv in the brand's own folder, each with a .bak first.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import os
import re
import shutil
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

from core.console.desk_routes import get, post

FOUNDER_YAML = "founder.yaml"
_LOCK = threading.Lock()
# One engine build at a time. Each build of a large store holds several hundred MB of working memory for about a
# minute; two date ranges built side by side (the warm-up and the first screen, say) took the server past 6 GB and
# left it near 4 GB. Taking turns costs no time on the whole (the builds share one Python), and the second build
# reuses the orders the first one read.
_BUILD = threading.Lock()
_CACHE: dict[tuple, tuple] = {}   # (root, start, end) -> (signature, report)
_CACHE_MAX = 24
# Each report carries every order in its date range (about 3 KB each in memory). A store with 400,000 orders made
# one all-time report ~1.5 GB, and 24 date ranges of it could pass 10 GB. So the cache also stops at this many
# orders in all; the newest report is always kept, however big.
_CACHE_ORDERS = 250_000
_BUSY: dict[tuple, threading.Event] = {}   # (root, start, end, signature) being built: a second asker waits for it
CRLF, LF = chr(13) + chr(10), chr(10)

# Settings the console may change: the path in founder.yaml -> a check that returns the clean value (or raises)
OPEX_KEYS = ("employees", "software", "rent_and_utilities", "professional_fees", "other")


def _money(v, what: str, places: int = 2) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number") from None
    if x != x or x < 0 or x > 1e9:
        raise ValueError(f"{what} must be 0 or more")
    return int(x) if x == int(x) else round(x, places)


def _rate(v, what: str, hi: float = 1.0) -> float:
    x = _money(v, what, 4)
    if x > hi:
        raise ValueError(f"{what} must be a share between 0 and {hi} (for example 0.02 for 2%)")
    return x


def _day(v, what: str) -> str:
    s = str(v or "").strip()
    try:
        date.fromisoformat(s)
    except ValueError:
        raise ValueError(f"{what} must be a date like 2026-11-15") from None
    return s


def _text(v, what: str, n: int = 120) -> str:
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    if not s:
        raise ValueError(f"{what} is empty")
    return s[:n]


def _marketing_rows(v) -> list:
    if not isinstance(v, list):
        raise ValueError("marketing_other must be a list of rows")
    out = []
    for i, r in enumerate(v, 1):
        if not isinstance(r, dict):
            raise ValueError(f"marketing_other row {i} must be an object")
        extra = set(r) - {"date", "channel", "item", "amount", "gst_included"}
        if extra:
            raise ValueError(f"marketing_other row {i}: unknown field {sorted(extra)[0]}")
        out.append({"date": _day(r.get("date"), f"Row {i} date"), "channel": _text(r.get("channel") or "other", f"Row {i} channel", 40),
                    "item": _text(r.get("item"), f"Row {i} item"), "amount": _money(r.get("amount"), f"Row {i} amount"),
                    "gst_included": bool(r.get("gst_included", False))})
    return out


def _loan_rows(v) -> list:
    if not isinstance(v, list):
        raise ValueError("loans must be a list of rows")
    out = []
    for i, r in enumerate(v, 1):
        if not isinstance(r, dict):
            raise ValueError(f"Loan {i} must be an object")
        extra = set(r) - {"name", "amount", "date"}
        if extra:
            raise ValueError(f"Loan {i}: unknown field {sorted(extra)[0]}")
        out.append({"name": _text(r.get("name"), f"Loan {i} name"), "amount": _money(r.get("amount"), f"Loan {i} amount"),
                    "date": _day(r.get("date"), f"Loan {i} date")})
    return out


def _rto_rates(v) -> dict:
    if not isinstance(v, dict) or not v or set(v) - {"cod", "prepaid"}:
        raise ValueError("fallback_rto_rate takes cod and prepaid only")
    return {k: _rate(x, f"Fallback RTO rate ({k})") for k, x in v.items()}


def _equity(v):
    return None if v is None or v == "" else _money(v, "Founder money in")


def _yes_no(v, what: str) -> bool:
    if isinstance(v, bool):
        return v
    raise ValueError(f"{what} must be true or false")


ALLOWED: dict[tuple, callable] = {
    **{("opex_monthly", k): (lambda v, k=k: _money(v, k.replace("_", " ").capitalize())) for k in OPEX_KEYS},
    ("marketing_other",): _marketing_rows,
    ("pricing", "prepaid_discount_per_order"): lambda v: _money(v, "Prepaid discount"),
    ("payment_gateway", "fee_pct"): lambda v: _rate(v, "Gateway fee", 0.2),
    ("platform_fee", "fee_pct"): lambda v: _rate(v, "Platform transaction fee", 0.2),
    ("gst", "shipping_rates_include_gst"): lambda v: _yes_no(v, "Courier figures include GST"),
    ("returns", "fallback_rto_rate"): _rto_rates,
    ("capital", "founder_equity_in"): _equity,
    ("capital", "loans"): _loan_rows,
    ("capital", "opening_cash"): lambda v: _money(v, "Opening cash"),
}
_ALLOWED_PREFIXES = {p[:i] for p in ALLOWED for i in range(1, len(p))}


# ------------------------------------------------------------------ gating

def _yaml(root: Path) -> dict:
    f = Path(root) / FOUNDER_YAML
    if not f.is_file():
        return {}
    try:
        d = yaml.safe_load(f.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        return {}
    return d if isinstance(d, dict) else {}


def founder_on(root: Path) -> bool:
    """True when the brand's founder.yaml turns founder mode on."""
    return _yaml(root).get("founder_mode") is True


def _off(root: Path) -> dict | None:
    f = Path(root) / FOUNDER_YAML
    if not f.is_file():
        return {"enabled": False, "why": "Founder mode is off for this brand: there is no founder.yaml in its folder."}
    if not founder_on(root):
        return {"enabled": False, "why": "Founder mode is off for this brand (founder.yaml does not say founder_mode: true)."}
    return None


# ------------------------------------------------------------------ the report, cached until an input changes

def _stamp(p: Path) -> tuple:
    try:
        st = p.stat()
        return (p.name, st.st_mtime_ns, st.st_size)
    except OSError:
        return (p.name, 0, 0)


def _signature(root: Path) -> tuple:
    root = Path(root)
    files = [
        root / FOUNDER_YAML,
        root / "meta" / "insights_account_daily.csv",
        root / "outputs" / "live" / "today.json",
        root / "inputs" / "source" / "shopify_orders.json",
    ]
    inputs = root / "inputs"
    if inputs.is_dir():
        files += sorted(inputs.glob("*.csv"))
    fx = os.environ.get("FOUNDER_FIXTURE")
    if fx:
        files.append(Path(fx))
    eng = Path(__file__).resolve().parents[1] / "engine" / "founder.py"   # the engine's own edits refresh too
    return tuple(_stamp(p) for p in files) + (_stamp(eng), fx or "")


def _engine_report(root: Path, start: str | None, end: str | None) -> dict:
    fx = os.environ.get("FOUNDER_FIXTURE")
    if fx:
        return json.loads(Path(fx).read_text(encoding="utf-8"))
    try:
        from core.engine import founder as engine
    except ImportError as e:
        return {"enabled": False, "why": f"The founder engine is not installed yet ({e})."}
    return engine.report(root, start=start, end=end)


def _report_orders(rep) -> int:
    o = rep.get("orders") if isinstance(rep, dict) else None
    return len(o) if isinstance(o, list) else 0


def _trim_cache() -> None:
    """Under _LOCK: drop the least recently used reports until the cache is within _CACHE_MAX reports and
    _CACHE_ORDERS orders. The newest (last) report always stays."""
    total = sum(_report_orders(v[1]) for v in _CACHE.values())
    while len(_CACHE) > 1 and (len(_CACHE) > _CACHE_MAX or total > _CACHE_ORDERS):
        total -= _report_orders(_CACHE.pop(next(iter(_CACHE)))[1])


def build_report(root: Path, start: str | None = None, end: str | None = None) -> dict:
    root = Path(root)
    off = _off(root)
    if off:
        return off
    key = (str(root.resolve()), start or "", end or "")
    sig = _signature(root)
    while True:   # one build per key: screens that ask together (overview, Meta, founder) share it
        with _LOCK:
            hit = _CACHE.get(key)
            if hit and hit[0] == sig:
                _CACHE[key] = _CACHE.pop(key)   # most recently used goes last, so it is evicted last
                return hit[1]
            if hit:
                _CACHE.pop(key, None)   # the data changed: let go of the old report before building the new one
            hit = None
            busy = _BUSY.get(key + (sig,))
            if busy is None:
                done = _BUSY[key + (sig,)] = threading.Event()
                break
        busy.wait(timeout=600)
        with _LOCK:
            hit = _CACHE.get(key)
        if hit and hit[0] == sig:
            return hit[1]
        if busy.is_set():
            continue   # the other build failed: try once ourselves
    try:
        try:
            with _BUILD:
                rep = _engine_report(root, start, end)
        except Exception as e:
            return {"enabled": False, "why": f"The founder report could not be built: {type(e).__name__}: {e}"}
        if not isinstance(rep, dict):
            return {"enabled": False, "why": "The founder engine returned no report."}
        rep.setdefault("enabled", True)
        with _LOCK:
            for k in [k for k, v in _CACHE.items() if k[0] == key[0] and v[0] != sig]:
                _CACHE.pop(k)   # this brand's reports on older data: never served again
            _CACHE.pop(key, None)
            _CACHE[key] = (sig, rep)
            _trim_cache()
        return rep
    finally:
        with _LOCK:
            _BUSY.pop(key + (sig,), None)
        done.set()


def _opening_range(root: Path, today: date | None = None) -> tuple[str, str]:
    """The dates the console opens on (core/console/ui/lib.js buildRange): yesterday, or the last 7 days for a demo
    brand. A warm-up for any other range is a second full build when the first screen asks."""
    today = today or date.today()
    y = (today - timedelta(days=1)).isoformat()
    ws = Path(root) / "workspace.yaml"
    try:
        demo = ws.is_file() and bool((yaml.safe_load(ws.read_text(encoding="utf-8")) or {}).get("demo"))
    except Exception:
        demo = False
    return ((today - timedelta(days=7)).isoformat(), y) if demo else (y, y)


def _town_range(root: Path) -> tuple[str, str] | None:
    """The dates the D2C Town app's first read asks the founder report for: its overview has no dates, so it takes the
    overview's own window (core/console/api.py _window: the last 30 days of Meta data). None when there is no
    warehouse to read it from."""
    db = Path(root) / "warehouse.duckdb"
    if not db.is_file():
        return None
    try:
        from core.console import api
        from core.memory.read_scope import ro
        con = ro(db)
        try:
            frm, to = api._window(con, None, None)
        finally:
            con.close()
        return str(frm)[:10], str(to)[:10]
    except Exception:
        return None


def prewarm(root: Path, wait: bool = False) -> None:
    """Build the report the app's first screen asks for, so it finds it ready (a large store's report takes a minute or
    more): the Town's overview window in the D2C Town app, else the dates the console opens on. In a background
    thread, or in the caller's thread with wait=True. Never raises."""
    try:
        if founder_on(Path(root)):
            town = os.environ.get("AIB_DESKTOP_VARIANT", "").strip().lower() == "town"
            frm, to = (town and _town_range(Path(root))) or _opening_range(Path(root))
            if wait:
                build_report(Path(root), frm, to)
            else:
                threading.Thread(target=build_report, args=(Path(root), frm, to), name="founder-prewarm", daemon=True).start()
    except Exception:
        pass


def _write_like(path: Path, text: str, like: Path | None = None) -> None:
    """Write text atomically, keeping the line endings the old file used (LF unless it had CRLF)."""
    crlf = bool(like and like.is_file() and CRLF.encode() in like.read_bytes()[:4096])
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        f.write(text.replace(CRLF, LF).replace(LF, CRLF) if crlf else text)
    os.replace(tmp, path)


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def _range_arg(q: dict, k: str) -> str | None:
    v = (q.get(k) or "").strip()
    if not v:
        return None
    try:
        date.fromisoformat(v)
    except ValueError:
        raise ValueError(f"{k} must be a date like 2026-11-01") from None
    return v


# The report answer carries only the newest orders. Every order in the range made the all-time answer ~140 MB on a
# 160,000-order store (about 850 bytes an order as JSON): too big for a browser tab, a phone or a static host. The
# Orders view pages, filters, sorts and totals the rest on the server (desk/founder/orders). The cached report keeps
# every order, so the Excel export and the numbers engine still see them all.
ORDERS_SHOWN = 2000
ORDERS_PAGE_MAX = 1000
_ORDER_NUM = ("collected", "net_revenue", "cogs", "shipping", "gateway", "p_rto", "contribution", "gross", "discount",
              "platform_fee", "kits", "awbs")
_ORDER_TEXT = ("order", "date", "mode", "outcome", "products", "state", "courier", "zone", "status")
_ORDER_MODES = ("all", "cod", "prepaid")
_ORDER_OUTCOMES = ("all", "delivered", "rto", "returned", "open", "cancelled", "stale", "excluded")


def _nomoney() -> dict:
    return {"enabled": False, "why": "The owner keeps costs and profit private, so the founder view is hidden for you."}


@get("desk/founder")
def founder(root, q, ctx):
    if ctx.get("nomoney"):
        return _nomoney()
    rep = build_report(root, _range_arg(q, "start"), _range_arg(q, "end"))
    out = _apply_warning_resolutions(root, rep)
    orders = out.get("orders") if isinstance(out, dict) else None
    if not isinstance(orders, list):
        return out
    out = dict(out)   # never trim the cached report itself
    out["orders"] = orders[:ORDERS_SHOWN]   # the engine sorts newest first
    out["orders_total"] = len(orders)
    out["orders_capped"] = len(orders) > ORDERS_SHOWN
    return out


founder.nocache = True   # this module caches on its own inputs (meta/ is outside the server's signature)


def _int_arg(q: dict, k: str, default: int, lo: int, hi: int) -> int:
    v = str(q.get(k) or "").strip()
    if not v:
        return default
    try:
        n = int(v)
    except ValueError:
        raise ValueError(f"{k} must be a whole number") from None
    return max(lo, min(hi, n))


def order_page(orders: list[dict], q: dict) -> dict:
    """One page of the report's orders, as the Orders view shows them: filtered (mode, outcome, a search over order,
    products, state and courier, test orders hidden unless excluded=1), sorted (sort=<column>, dir=asc|desc) and cut
    to offset/limit. `sum` totals the whole filtered set, test orders left out, like the view's summary line."""
    mode = str(q.get("mode") or "all").strip().lower()
    outcome = str(q.get("outcome") or "all").strip().lower()
    if mode not in _ORDER_MODES:
        raise ValueError(f"mode must be one of {', '.join(_ORDER_MODES)}")
    if outcome not in _ORDER_OUTCOMES:
        raise ValueError(f"outcome must be one of {', '.join(_ORDER_OUTCOMES)}")
    search = str(q.get("q") or "").strip().lower()[:200]
    show_test = str(q.get("excluded") or "").strip().lower() in ("1", "true", "yes", "on")
    sort = str(q.get("sort") or "date").strip()
    if sort not in _ORDER_NUM + _ORDER_TEXT:
        raise ValueError("sort must be an order column such as date, net_revenue or contribution")
    desc = str(q.get("dir") or "desc").strip().lower() in ("desc", "-1")
    offset = _int_arg(q, "offset", 0, 0, 10**9)
    limit = _int_arg(q, "limit", 200, 1, ORDERS_PAGE_MAX)

    def keep(o: dict) -> bool:
        if not show_test and o.get("excluded"):
            return False
        if mode != "all" and str(o.get("mode") or "").lower() != mode:
            return False
        oc = o.get("outcome")
        if outcome != "all" and oc != outcome and not (outcome == "rto" and oc == "returned"):
            return False
        return not search or any(search in str(o.get(k) or "").lower() for k in ("order", "products", "state", "courier"))

    rows = [o for o in orders if isinstance(o, dict) and keep(o)]
    if sort in _ORDER_NUM:
        rows.sort(key=lambda o: _num(o.get(sort)), reverse=desc)
    else:
        rows.sort(key=lambda o: str(o.get(sort) or "").casefold(), reverse=desc)
    counted = [o for o in rows if not o.get("excluded")]
    return {"total": len(rows), "offset": offset, "limit": limit, "orders": rows[offset:offset + limit],
            "sum": {"orders": len(rows), "net_revenue": round(sum(_num(o.get("net_revenue")) for o in counted), 2),
                    "contribution": round(sum(_num(o.get("contribution")) for o in counted), 2)}}


@get("desk/founder/orders")
def founder_orders(root, q, ctx):
    """GET /api/desk/founder/orders?start=&end=&mode=&outcome=&q=&excluded=&sort=&dir=&offset=&limit= : the report's
    orders a page at a time (the report answer itself carries the newest ORDERS_SHOWN)."""
    if ctx.get("nomoney"):
        return _nomoney()
    rep = build_report(root, _range_arg(q, "start"), _range_arg(q, "end"))
    if not isinstance(rep, dict) or rep.get("enabled") is False:
        return rep
    return {"enabled": True, "range": rep.get("range"), "currency": rep.get("currency"),
            **order_page(rep.get("orders") or [], q)}


founder_orders.nocache = True


# ------------------------------------------------------------------ COGS: bill of materials, recipes, price an order

def _read_csv(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    with p.open(encoding="utf-8-sig", newline="") as f:
        return [{k.strip(): (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(f)]


def _cogs_paths(root: Path) -> tuple[Path, Path]:
    c = _yaml(root).get("cogs") or {}
    root = Path(root).resolve()

    def inside(rel: str, default: str) -> Path:
        p = (root / (rel or default)).resolve()
        return p if root in p.parents else (root / default)
    return inside(c.get("source"), "inputs/bom.csv"), inside(c.get("recipes"), "inputs/sku_recipe.csv")


def _num(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _bom(root: Path) -> dict[str, dict]:
    """component -> its row as of today (the latest valid_from that has started)."""
    today = date.today().isoformat()
    out: dict[str, dict] = {}
    for r in _read_csv(_cogs_paths(root)[0]):
        c = r.get("component")
        if not c or (r.get("valid_from") or "") > today:
            continue
        if c not in out or (r.get("valid_from") or "") >= (out[c].get("valid_from") or ""):
            out[c] = r
    return out


def _is_packaging(component: str) -> bool:
    return "packag" in component.lower()


def cogs_tables(root: Path) -> dict:
    """{bom, kit_cost, recipes, part_order_packaging, components} from the brand's CSVs (or the report when they are missing)."""
    root = Path(root)
    bom = _bom(root)
    pack = _num((_yaml(root).get("cogs") or {}).get("part_order_packaging"), 0.0)
    rows = _read_csv(_cogs_paths(root)[1])
    if not bom and not rows:   # no CSVs (a fixture brand): the engine's own tables
        rep = build_report(root)
        c = rep.get("cogs") or {} if rep.get("enabled") else {}
        comps = sorted({x.get("component") for x in c.get("bom") or [] if x.get("component")})
        return {**c, "part_order_packaging": pack, "components": comps, "editable": False}
    recipes: dict[str, dict] = {}
    for r in rows:
        prod, comp = r.get("product_match") or r.get("product"), r.get("component")
        if not prod:
            continue
        rec = recipes.setdefault(prod, {"product": prod, "components": [], "unit_cogs": 0.0})
        if not comp or comp == "none":
            continue
        qty = _num(r.get("qty_per_unit") or r.get("qty"))
        unit = _num((bom.get(comp) or {}).get("unit_cost"))
        cost = round(qty * unit, 2)
        rec["components"].append({"component": comp, "qty": qty, "unit_cost": unit, "cost": cost, "note": r.get("note", ""),
                                  "known": comp in bom})
        rec["unit_cogs"] = round(rec["unit_cogs"] + cost, 2)
    bom_rows = [{"component": c, "unit": r.get("unit", ""), "unit_cost": _num(r.get("unit_cost")),
                 "pieces_per_kit": _num(r.get("pieces_per_kit")), "kit_line_cost": _num(r.get("kit_line_cost")) or
                 round(_num(r.get("unit_cost")) * _num(r.get("pieces_per_kit")), 2), "valid_from": r.get("valid_from", ""),
                 "source": r.get("source", "")} for c, r in bom.items()]
    return {"bom": bom_rows, "kit_cost": round(sum(b["kit_line_cost"] for b in bom_rows), 2), "recipes": list(recipes.values()),
            "part_order_packaging": pack, "components": sorted(bom), "editable": True}


@get("desk/founder/cogs")
def founder_cogs(root, q, ctx):
    off = _off(root)
    if off:
        return off
    if ctx.get("nomoney"):
        return {"enabled": False, "why": "The owner keeps costs private."}
    return {"enabled": True, **cogs_tables(root)}


founder_cogs.nocache = True


@post("desk/founder/cogs/price", role="viewer")
def founder_price(root, body, ctx):
    """Price an order: {items: [{product, qty}]} -> {lines, total}. Loose parts with no kit packaging add the
    part-order packaging once."""
    if ctx.get("nomoney"):
        raise PermissionError("The owner keeps costs private.")
    off = _off(root)
    if off:
        raise ValueError(off["why"])
    items = (body or {}).get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("Pick at least one product")
    t = cogs_tables(root)
    by = {r["product"]: r for r in t.get("recipes") or []}
    lines, total, packed = [], 0.0, False
    for i, it in enumerate(items, 1):
        if not isinstance(it, dict):
            raise ValueError(f"Item {i} must be an object")
        prod = str(it.get("product") or "")
        if prod not in by:
            raise ValueError(f"No recipe for {prod or 'item ' + str(i)}")
        qty = _num(it.get("qty"), -1)
        if qty <= 0 or qty > 1000:
            raise ValueError(f"Quantity for {prod} must be 1 or more")
        r = by[prod]
        unit = float(r.get("unit_cogs") or 0)
        packed = packed or any(_is_packaging(c.get("component", "")) for c in r.get("components") or [])
        cost = round(unit * qty, 2)
        total += cost
        lines.append({"product": prod, "qty": qty, "unit_cogs": unit, "cost": cost,
                      "components": [{**c, "qty": c.get("qty", 0) * qty, "cost": round(float(c.get("cost") or 0) * qty, 2)} for c in r.get("components") or []]})
    pack = float(t.get("part_order_packaging") or 0)
    if not packed and pack:
        lines.append({"product": "Packaging for loose parts", "qty": 1, "unit_cogs": pack, "cost": pack, "components": [], "basis": "owner"})
        total += pack
    return {"lines": lines, "total": round(total, 2)}


# ------------------------------------------------------------------ settings: founder.yaml, comments kept where possible

def _flatten(body: dict, prefix: tuple = ()) -> dict[tuple, object]:
    out = {}
    for k, v in body.items():
        p = prefix + (str(k),)
        if p in ALLOWED:
            out[p] = v
        elif isinstance(v, dict) and p in _ALLOWED_PREFIXES:
            out.update(_flatten(v, p))
        else:
            raise ValueError(f"{'.'.join(p)} cannot be changed here")
    return out


def _get(d, path):
    for k in path:
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def _set(d: dict, path: tuple, v) -> None:
    for k in path[:-1]:
        if not isinstance(d.get(k), dict):
            d[k] = {}
        d = d[k]
    d[path[-1]] = v


def _flow(v) -> str:
    s = yaml.safe_dump(v, default_flow_style=True, width=10**6, allow_unicode=True, sort_keys=False).strip()
    return s[:-3].strip() if s.endswith("...") else s


def _split_comment(rest: str) -> tuple[str, str]:
    """' 0.02   # note' -> ('0.02', '   # note'): the first # outside quotes that follows a space."""
    q = None
    for i, ch in enumerate(rest):
        if q:
            q = None if ch == q else q
        elif ch in "'\"":
            q = ch
        elif ch == "#" and (i == 0 or rest[i - 1] in " \t"):
            j = i
            while j > 0 and rest[j - 1] in " \t":
                j -= 1
            return rest[:j].strip(), rest[j:]
    return rest.strip(), ""


def _ind(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _content(line: str) -> bool:
    s = line.strip()
    return bool(s) and not s.startswith("#")


def _block_end(lines: list[str], i: int, ind: int) -> int:
    """The line after the block that belongs to the key on line i (deeper lines), trailing comments left to the next key."""
    j = i + 1
    last = i
    while j < len(lines):
        if _content(lines[j]):
            if _ind(lines[j]) <= ind:
                break
            last = j
        j += 1
    return last + 1


def _find(lines: list[str], path: tuple) -> tuple[int, int] | None:
    lo, hi, parent = 0, len(lines), -1
    for depth, key in enumerate(path):
        pat = re.compile(rf"^( *){re.escape(key)}\s*:(.*)$")
        hit = None
        for i in range(lo, hi):
            m = pat.match(lines[i])
            if m and _content(lines[i]) and len(m.group(1)) > parent:
                kids = [_ind(x) for x in lines[lo:hi] if _content(x) and not x.lstrip().startswith("- ")]
                if kids and len(m.group(1)) == min(kids):
                    hit = (i, len(m.group(1)))
                    break
        if hit is None:
            return None
        if depth == len(path) - 1:
            return hit
        lo, hi, parent = hit[0] + 1, _block_end(lines, hit[0], hit[1]), hit[1]
    return None


def _keep_column(old: str, new: str, comment: str) -> str:
    """new + the old line's comment, with the # in the same column when it fits."""
    if not comment.strip():
        return new
    c = comment.lstrip()
    return new + " " * max(1, old.rfind(c) - len(new)) + c


def _edit_text(text: str, changes: dict[tuple, object]) -> str | None:
    """Apply each change in place, keeping comments; None when a key cannot be placed."""
    lines = text.splitlines()
    for path, v in changes.items():
        at = _find(lines, path)
        if at is None:
            return None
        i, ind = at
        m = re.match(rf"^( *{re.escape(path[-1])}\s*:)(.*)$", lines[i])
        val, comment = _split_comment(m.group(2))
        end = _block_end(lines, i, ind)
        if isinstance(v, list) and not val:   # a block list: keep the comments above the first row, rewrite the rows
            head = [x for x in lines[i + 1:end] if not _content(x)]
            first = next((x for x in lines[i + 1:end] if _content(x)), None)
            pad = " " * (_ind(first) if first else ind + 2)
            rows = [f"{pad}- {_flow(x)}" for x in v]
            lines[i:end] = [lines[i]] + head + rows if v else [f"{m.group(1)} []{comment}"] + head
        elif isinstance(v, dict) and not val:   # a block mapping: one line per key
            for k, x in v.items():
                sub = _find(lines, path + (k,))
                if sub is None:
                    return None
                mm = re.match(rf"^( *{re.escape(k)}\s*:)(.*)$", lines[sub[0]])
                _, c2 = _split_comment(mm.group(2))
                lines[sub[0]] = _keep_column(lines[sub[0]], f"{mm.group(1)} {_flow(x)}", c2)
        else:
            lines[i:end] = [_keep_column(lines[i], f"{m.group(1)} {_flow(v)}", comment)]
    return "\n".join(lines) + ("\n" if text.endswith("\n") else "")


def save_settings(root: Path, body: dict) -> dict:
    root = Path(root)
    f = root / FOUNDER_YAML
    if not f.is_file():
        raise ValueError("This brand has no founder.yaml")
    if not isinstance(body, dict) or not body:
        raise ValueError("Nothing to save")
    changes = {p: ALLOWED[p](v) for p, v in _flatten(body).items()}
    text = f.read_text(encoding="utf-8")
    before = yaml.safe_load(text) or {}
    for p, v in list(changes.items()):   # merge partial maps (fallback RTO) with what is there
        old = _get(before, p)
        if isinstance(v, dict) and isinstance(old, dict):
            changes[p] = {**old, **v}
    want = copy.deepcopy(before)
    for p, v in changes.items():
        _set(want, p, v)
    new = _edit_text(text, changes)
    kept = True
    try:
        ok = new is not None and yaml.safe_load(new) == want
    except yaml.YAMLError:
        ok = False
    if not ok:   # could not edit in place safely: write the whole file (comments are lost; the .bak keeps them)
        kept = False
        new = "# Founder mode settings (rewritten by the console; the previous file with its comments is founder.yaml.bak)\n" + \
              yaml.safe_dump(want, sort_keys=False, allow_unicode=True, width=120)
    shutil.copy2(f, f.with_name(FOUNDER_YAML + ".bak"))
    _write_like(f, new, f)
    clear_cache()
    return {"ok": True, "changed": [".".join(p) for p in changes], "comments_kept": kept, "backup": FOUNDER_YAML + ".bak"}


def settings_view(root: Path) -> dict:
    d = _yaml(root)
    return {".".join(p): _get(d, p) for p in ALLOWED}


@get("desk/founder/settings")
def founder_settings_get(root, q, ctx):
    off = _off(root)
    if off:
        return off
    if ctx.get("nomoney"):
        return {"enabled": False, "why": "The owner keeps costs private."}
    return {"enabled": True, "settings": settings_view(root)}


founder_settings_get.nocache = True


@post("desk/founder/settings", role="owner", write=True)
def founder_settings(root, body, ctx):
    off = _off(root)
    if off:
        raise ValueError(off["why"])
    return save_settings(root, body)


# ------------------------------------------------------------------ recipe: what is inside one product

def save_recipe(root: Path, body: dict) -> dict:
    root = Path(root)
    prod = _text((body or {}).get("product"), "Product", 200)
    comps = (body or {}).get("components")
    if not isinstance(comps, list):
        raise ValueError("components must be a list")
    bom = _bom(root)
    _, path = _cogs_paths(root)
    old = _read_csv(path)
    notes = {(r.get("product_match"), r.get("component")): r.get("note", "") for r in old}
    rows, seen = [], set()
    for i, c in enumerate(comps, 1):
        if not isinstance(c, dict):
            raise ValueError(f"Component {i} must be an object")
        name = str(c.get("component") or "").strip()
        if name not in bom and name != "none":
            raise ValueError(f"{name or 'Component ' + str(i)} is not in the bill of materials")
        if name in seen:
            raise ValueError(f"{name} is listed twice")
        seen.add(name)
        qty = _num(c.get("qty"), -1)
        if qty < 0 or qty > 10000:
            raise ValueError(f"Quantity for {name} must be 0 or more")
        qty = int(qty) if qty == int(qty) else qty
        rows.append({"product_match": prod, "component": name, "qty_per_unit": qty,
                     "note": str(c.get("note", notes.get((prod, name), "")) or "")[:200]})
    if not rows:
        rows = [{"product_match": prod, "component": "none", "qty_per_unit": 0, "note": "no stock cost"}]
    fields = ["product_match", "component", "qty_per_unit", "note"]
    out, placed = [], False
    for r in old:
        if r.get("product_match") == prod:
            if not placed:
                out += rows
                placed = True
            continue
        out.append(r)
    if not placed:
        out += rows
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    w.writerows(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        shutil.copy2(path, path.with_name(path.name + ".bak"))
    _write_like(path, buf.getvalue(), path)
    clear_cache()
    rec = next((r for r in cogs_tables(root).get("recipes") or [] if r["product"] == prod), None)
    return {"ok": True, "product": prod, "rows": len(rows), "recipe": rec}


@post("desk/founder/recipe", role="owner", write=True)
def founder_recipe(root, body, ctx):
    off = _off(root)
    if off:
        raise ValueError(off["why"])
    return save_recipe(root, body)


# ------------------------------------------------------------------ warning resolutions (per-brand, with context)

WARNINGS_FILE = "founder_warnings_resolved.json"


def _warnings_path(root: Path) -> Path:
    return Path(root) / "outputs" / "console" / WARNINGS_FILE


def _norm_warning(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def warning_key(text: str) -> str:
    return hashlib.sha1(_norm_warning(text).encode("utf-8")).hexdigest()[:12]


def warning_topic_key(text: str) -> str:
    """Normalized key that stays stable even when order numbers or counts shift."""
    s = _norm_warning(text).lower()
    s = re.sub(r"#\d+", "#N", s)
    s = re.sub(r"\d{4}-\d{2}-\d{2}", "DATE", s)
    s = re.sub(r"\b\d+(?:[.,]\d+)*\b", "N", s)
    s = re.sub(r"(#N(?:,\s*#N)+)", "#LIST", s)
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


def _load_resolved_warnings(root: Path) -> list[dict]:
    p = _warnings_path(root)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        items = data.get("items") if isinstance(data, dict) else data
        return [x for x in (items or []) if isinstance(x, dict) and x.get("key")]
    except (OSError, ValueError):
        return []


def _save_resolved_warnings(root: Path, items: list[dict]) -> None:
    p = _warnings_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"items": items}, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def _apply_warning_resolutions(root: Path, rep: dict) -> dict:
    if not isinstance(rep, dict) or rep.get("enabled") is False:
        return rep
    raw_warnings = [str(w) for w in (rep.get("warnings") or []) if str(w or "").strip()]
    resolved = _load_resolved_warnings(root)
    by_key = {str(x.get("key")): x for x in resolved}
    by_topic = {str(x.get("topic_key")): x for x in resolved if x.get("match_topic") and x.get("topic_key")}

    unresolved: list[str] = []
    unresolved_items: list[dict] = []
    matched_keys: set[str] = set()

    for text in raw_warnings:
        k = warning_key(text)
        tk = warning_topic_key(text)
        hit = by_key.get(k) or by_topic.get(tk)
        if hit:
            matched_keys.add(str(hit.get("key")))
            continue
        unresolved.append(text)
        unresolved_items.append({"key": k, "topic_key": tk, "text": text})

    resolved_out = [
        {**x, "active_match": str(x.get("key")) in matched_keys}
        for x in sorted(resolved, key=lambda r: str(r.get("resolved_at") or ""), reverse=True)
    ]
    out = dict(rep)
    out["warnings"] = unresolved
    out["warning_items"] = unresolved_items
    out["resolved_warnings"] = resolved_out
    return out


def resolve_warning(root: Path, body: dict, by: str = "owner") -> dict:
    if not isinstance(body, dict):
        raise ValueError("Send a JSON object with text and note.")
    text = _norm_warning(body.get("text") or "")
    if not text:
        raise ValueError("Warning text is required.")
    note = _norm_warning(body.get("note") or "")
    if not note:
        raise ValueError("Add context explaining how this was checked or resolved.")
    note = note[:600]
    match_topic = bool(body.get("match_topic", False))
    save_to_memory = bool(body.get("save_to_memory", True))

    key = str(body.get("key") or "").strip() or warning_key(text)
    tkey = warning_topic_key(text)
    now_iso = datetime.now().isoformat(timespec="seconds")

    with _LOCK:
        items = _load_resolved_warnings(root)
        prev = next((x for x in items if str(x.get("key")) == key), None)
        prev_fid = prev.get("memory_fact_id") if isinstance(prev, dict) else None
        prev_saved = bool(prev.get("saved_to_memory")) if isinstance(prev, dict) else False

        saved_mem = prev_saved
        mem_fid = prev_fid
        short_w = text[:180] + ("…" if len(text) > 180 else "")
        stmt = f"Founder check resolved: {short_w} — Context: {note}"
        if save_to_memory or prev_fid:
            try:
                from core.console import memory_screen
                if prev_fid:
                    res = memory_screen.write(root, "edit", {"id": prev_fid, "statement": stmt}, by=by)
                else:
                    res = memory_screen.write(root, "add", {
                        "statement": stmt,
                        "kind": "constraint",
                        "subject": "brand",
                    }, by=by)
                mem_fid = res.get("id") or prev_fid
                saved_mem = True
            except Exception:
                saved_mem = prev_saved

        entry = {
            "key": key,
            "topic_key": tkey,
            "text": text,
            "note": note,
            "match_topic": match_topic,
            "resolved_by": str(by or "owner"),
            "resolved_at": now_iso,
            "saved_to_memory": saved_mem,
            "memory_fact_id": mem_fid,
        }
        items = [x for x in items if str(x.get("key")) != key]
        items.insert(0, entry)
        _save_resolved_warnings(root, items)

    try:
        from core.console import bundle as _bundle
        _bundle.invalidate_all_caches()
    except Exception:
        pass
    return {"ok": True, "item": entry, "resolved_count": len(items)}


def reopen_warning(root: Path, body: dict, by: str = "owner") -> dict:
    if not isinstance(body, dict):
        raise ValueError("Send a JSON object with key.")
    key = str(body.get("key") or "").strip()
    if not key:
        raise ValueError("Warning key is required.")
    with _LOCK:
        items = _load_resolved_warnings(root)
        removed = next((x for x in items if str(x.get("key")) == key), None)
        after = [x for x in items if str(x.get("key")) != key]
        _save_resolved_warnings(root, after)
        prev_fid = removed.get("memory_fact_id") if isinstance(removed, dict) else None
        if prev_fid:
            try:
                from core.console import memory_screen
                memory_screen.write(root, "retire", {"id": prev_fid, "why": "Reopened founder check"}, by=by)
            except Exception:
                pass
    try:
        from core.console import bundle as _bundle
        _bundle.invalidate_all_caches()
    except Exception:
        pass
    return {"ok": True, "key": key, "resolved_count": len(after)}


@post("desk/founder/warnings/resolve", role="editor", write=True)
def founder_warning_resolve(root, body, ctx):
    off = _off(root)
    if off:
        raise ValueError(off["why"])
    return resolve_warning(root, body, by=ctx.get("by") or "owner")


@post("desk/founder/warnings/reopen", role="editor", write=True)
def founder_warning_reopen(root, body, ctx):
    off = _off(root)
    if off:
        raise ValueError(off["why"])
    return reopen_warning(root, body, by=ctx.get("by") or "owner")
