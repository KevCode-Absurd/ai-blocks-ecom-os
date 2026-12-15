"""Bottleneck analysis (PRD 27): why did net sales move, and what is the one lever to fix.

The method, in order: (1) the revenue equation: net sales = gross sales - discounts - returns - tax + shipping charged,
and gross sales = sessions x conversion rate x order value; (2) new vs returning customers; (3) seasonal or structural
(the same weeks last year); (4) walk the tree of formulas down to one leaf; (5) up to three likely causes there;
(6) a data check that tries to kill each one; (7) the fix and the time it needs; (8) one change at a time.

    python -m core.engine.bottleneck clients/<brand> [--compare week|month|year] [--customers all|new|returning]

    from core.engine import bottleneck
    bottleneck.analyse(root, compare="week", customers="all") -> dict   (the contract in docs/prds/27-PRD-BOTTLENECK-ANALYSIS.md)
    bottleneck.track(root, node_id, hypothesis_id) -> dict              logs one fix with its check date
    bottleneck.stop(root) -> dict                                        ends the running fix early

Every split is exact. A sum splits by each part's money change. A product splits with the log-mean (LMDI): part i
gets L(after, before) x ln(part_i after / part_i before) of its parent's money change, so the parts always add up.
Reads only the brand's own files (read-only): inputs/orders.csv (or inputs/order_lines.csv), inputs/ga4/*.csv,
meta/insights_account_daily.csv, meta/ads.csv, meta/activity_log.csv, inputs/stock_history.csv, inputs/sales_calendar.csv.
Writes only outputs/bottleneck/fixes.jsonl (the fix log).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from core.engine import compare_range

SCHEMA = 1
COMPARES = {
    "week": ("Last 7 days vs the 7 before", 7, False),
    "month": ("Last 28 days vs the 28 before", 28, False),
    "year": ("Last 7 days vs the same days last year", 7, True),
}
CUSTOMERS = ("all", "new", "returning")
MIN_SHARE = 0.15          # a part that explains less than this of its parent's change never becomes the path
FLAT = 0.01               # a change under 1% is flat
LY = 364                  # days back to the same weekdays last year

# ------------------------------------------------------------------ small helpers


def _f(v: Any) -> float:
    try:
        x = float(v)
        return x if math.isfinite(x) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _true(v: Any) -> bool:
    return str(v or "").strip().lower() in ("true", "1", "yes", "y")


def _day(s: Any) -> date | None:
    try:
        return date.fromisoformat(str(s or "")[:10])
    except ValueError:
        return None


def _div(a: float, b: float) -> float | None:
    return a / b if b else None


def _pct(now: float | None, before: float | None) -> float | None:
    if now is None or before is None or before == 0:
        return None
    return now / before - 1


def _lmdi(a: float, b: float) -> float:
    """Log-mean of two positives: (a - b) / (ln a - ln b), and a when they are equal."""
    if a <= 0 or b <= 0:
        return 0.0
    if abs(a - b) < 1e-12 * max(a, b):
        return a
    return (a - b) / (math.log(a) - math.log(b))


def _read(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        return list(csv.DictReader(fh))


def _stream(path: Path):
    if not path.exists():
        return
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        yield from csv.DictReader(fh)


def _stamp(p: Path) -> tuple[str, float, int]:
    try:
        st = p.stat()
        return (p.name, st.st_mtime, st.st_size)
    except OSError:
        return (p.name, 0.0, 0)


# ------------------------------------------------------------------ the brand's daily data, read once per file version

ORDER_KEYS = ("orders", "units", "gross", "disc", "returns", "tax", "ship", "disc_orders", "multi_orders", "ship_orders")


@dataclass
class Data:
    end: date | None = None
    start: date | None = None
    has_tax_incl: bool = False
    has_customers: bool = False
    orders_file: str = ""
    # day -> segment ("new" | "returning" | "unknown") -> ORDER_KEYS sums
    orders: dict[date, dict[str, dict[str, float]]] = field(default_factory=dict)
    # day -> channel -> {sessions, purchases}
    traffic: dict[date, dict[str, dict[str, float]]] = field(default_factory=dict)
    # day -> {sessions, view_item, add_to_cart, begin_checkout, purchase}
    funnel: dict[date, dict[str, float]] = field(default_factory=dict)
    # day -> device -> {sessions, purchase}
    device: dict[date, dict[str, dict[str, float]]] = field(default_factory=dict)
    # day -> region -> sessions, purchases
    geo: dict[date, dict[str, list[float]]] = field(default_factory=dict)
    # day -> order source -> orders (from order UTMs, for brands without GA4)
    order_src: dict[date, dict[str, dict[str, float]]] = field(default_factory=dict)
    # day -> Meta account numbers
    meta: dict[date, dict[str, float]] = field(default_factory=dict)
    ads_created: list[date] = field(default_factory=list)
    activity: list[dict[str, str]] = field(default_factory=list)
    calendar: list[dict[str, str]] = field(default_factory=list)
    stock_history: Path | None = None
    orders_path: Path | None = None
    lines_path: Path | None = None


_CACHE: dict[str, tuple[tuple, Data]] = {}
_RESULT: dict[tuple, dict] = {}
_LOCK = threading.Lock()


def _source(us: str, um: str, tags: str = "") -> str:
    s = f"{us} {um} {tags}".lower()
    if any(k in s for k in ("facebook", "instagram", "meta", " fb", "fb ", " ig", "ig ")) or s.startswith(("fb", "ig")):
        return "Meta"
    if "google" in s:
        return "Google"
    if any(k in s for k in ("email", "klaviyo", "sms", "whatsapp", "push")):
        return "Email and SMS"
    if not us.strip() and not um.strip():
        return "Direct and organic"
    if any(k in s for k in ("organic", "referral", "direct")):
        return "Direct and organic"
    return "Other"


CHANNEL_NAME = {"meta_paid": "Meta", "paid_social": "Meta", "google_cpc": "Google", "paid_search": "Google", "google": "Google",
                "email": "Email and SMS", "sms": "Email and SMS", "direct": "Direct", "organic": "Organic search",
                "organic_search": "Organic search", "organic_social": "Organic social", "referral": "Referral"}


def _channel(ch: str, meta_paid: str) -> str:
    if _true(meta_paid):
        return "Meta"
    c = (ch or "").strip().lower()
    return CHANNEL_NAME.get(c, c.replace("_", " ").capitalize() or "Other")


def load(root: Path) -> Data:
    root = Path(root)
    inp = root / "inputs"
    files = [inp / "orders.csv", inp / "order_lines.csv", inp / "ga4" / "traffic_daily.csv", inp / "ga4" / "funnel_daily.csv",
             inp / "ga4" / "geo_daily.csv", root / "meta" / "insights_account_daily.csv", root / "meta" / "ads.csv",
             root / "meta" / "activity_log.csv", inp / "sales_calendar.csv", inp / "stock_history.csv"]
    sig = tuple(_stamp(p) for p in files)
    key = str(root.resolve())
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] == sig:
            return hit[1]
    d = _load(root)
    with _LOCK:
        _CACHE.clear()
        _CACHE[key] = (sig, d)
    return d


def _add(bucket: dict[str, float], **kw: float) -> None:
    for k, v in kw.items():
        bucket[k] = bucket.get(k, 0.0) + v


def _orders_py(d: Data, inp: Path) -> None:
    """The same as _orders_duck, in plain Python (used when DuckDB is missing or fails)."""
    # customers: the first order of each customer id is "new"; every later one is "returning"
    cust: dict[str, str] = {}
    src_of: dict[str, str] = {}
    lines_path = inp / "order_lines.csv"
    by_order_lines: dict[str, dict[str, float | str]] = {}
    orders_path = inp / "orders.csv"
    use_lines_only = not orders_path.exists()
    for ln in _stream(lines_path):
        oid = str(ln.get("order_id") or "")
        if not oid:
            continue
        cid = (ln.get("customer_id") or "").strip()
        if cid and oid not in cust:
            cust[oid] = cid
        if oid not in src_of:
            src_of[oid] = _source(ln.get("utm_source") or "", ln.get("utm_medium") or "")
        if use_lines_only:
            if (ln.get("status") or "").strip().lower() in ("cancelled", "canceled"):
                continue
            o = by_order_lines.setdefault(oid, {"ts": ln.get("order_ts") or "", "gross": 0.0, "disc": 0.0, "refund": 0.0, "units": 0.0})
            o["gross"] = float(o["gross"]) + _f(ln.get("price")) + _f(ln.get("discount"))
            o["disc"] = float(o["disc"]) + _f(ln.get("discount"))
            o["refund"] = float(o["refund"]) + _f(ln.get("refund"))
            o["units"] = float(o["units"]) + _f(ln.get("quantity"))
    rows: list[tuple[date, str, str, dict[str, float]]] = []   # (day, ts, order id, values)
    if not use_lines_only:
        d.orders_file = "inputs/orders.csv"
        d.orders_path = orders_path
        for o in _stream(orders_path):
            if _true(o.get("owner_test")) or (o.get("excluded_reason") or "").strip() or _true(o.get("cancelled")):
                continue
            day = _day(o.get("created_at"))
            if not day:
                continue
            sub, disc, tax, ship = _f(o.get("subtotal")), _f(o.get("discounts")), _f(o.get("tax")), _f(o.get("shipping_collected"))
            total = _f(o.get("gross_total"))
            # tax counts against net sales only when prices include it (gross_total = subtotal + shipping)
            incl = tax > 0 and abs(total - (sub + ship)) < 0.02
            d.has_tax_incl = d.has_tax_incl or incl
            oid = str(o.get("order_id") or "")
            units = _f(o.get("units"))
            if oid not in src_of:
                src_of[oid] = _source("", "", o.get("tags") or "")
            rows.append((day, o.get("created_at") or "", oid, {
                "gross": sub + disc, "disc": disc, "returns": _f(o.get("refunded")), "tax": tax if incl else 0.0, "ship": ship,
                "units": units}))
    else:
        d.orders_file = "inputs/order_lines.csv"
        for oid, o in by_order_lines.items():
            day = _day(o["ts"])
            if not day:
                continue
            rows.append((day, str(o["ts"]), oid, {"gross": float(o["gross"]), "disc": float(o["disc"]), "returns": float(o["refund"]),
                                                  "tax": 0.0, "ship": 0.0, "units": float(o["units"])}))
    d.lines_path = lines_path if lines_path.exists() else None
    rows.sort(key=lambda r: (r[1], r[2]))
    seen: set[str] = set()
    d.has_customers = bool(cust)
    for day, _ts, oid, v in rows:
        cid = cust.get(oid, "")
        if not cid:
            seg = "unknown"
        elif cid in seen:
            seg = "returning"
        else:
            seen.add(cid)
            seg = "new"
        b = d.orders.setdefault(day, {}).setdefault(seg, {})
        _add(b, orders=1, units=v["units"], gross=v["gross"], disc=v["disc"], returns=v["returns"], tax=v["tax"], ship=v["ship"],
             disc_orders=1.0 if v["disc"] > 0 else 0.0, multi_orders=1.0 if v["units"] >= 2 else 0.0,
             ship_orders=1.0 if v["ship"] > 0 else 0.0)
        s = d.order_src.setdefault(day, {}).setdefault(src_of.get(oid, "Direct and organic"), {})
        _add(s, orders=1, gross=v["gross"])


def _duck():
    import duckdb  # the app's warehouse engine; optional here
    con = duckdb.connect()
    con.execute("SET threads=2")
    con.execute("SET memory_limit='1GB'")
    return con


def _q(p: Path) -> str:
    return str(p).replace("\\", "/").replace("'", "''")


def _orders_duck(d: Data, inp: Path) -> None:
    """Orders by day x customer type x source in one DuckDB pass (new = a customer's first order ever)."""
    con = _duck()
    try:
        if d.lines_path:
            con.execute(f"""CREATE TEMP TABLE l AS SELECT order_id,
                max(nullif(trim(customer_id), '')) AS cid, any_value(coalesce(order_ts, '')) AS ts,
                any_value(lower(coalesce(utm_source, '') || ' ' || coalesce(utm_medium, ''))) AS um,
                sum(TRY_CAST(price AS DOUBLE)) AS price, sum(TRY_CAST(discount AS DOUBLE)) AS disc,
                sum(TRY_CAST(refund AS DOUBLE)) AS refund, sum(TRY_CAST(quantity AS DOUBLE)) AS units,
                bool_and(lower(coalesce(status, '')) IN ('cancelled', 'canceled')) AS cancelled
                FROM read_csv('{_q(d.lines_path)}', all_varchar=true, header=true) GROUP BY order_id""")
        else:
            con.execute("CREATE TEMP TABLE l (order_id VARCHAR, cid VARCHAR, ts VARCHAR, um VARCHAR, price DOUBLE, disc DOUBLE, "
                        "refund DOUBLE, units DOUBLE, cancelled BOOLEAN)")
        if d.orders_path:
            con.execute(f"""CREATE TEMP TABLE o AS SELECT o.order_id, o.created_at AS ts,
                coalesce(TRY_CAST(o.subtotal AS DOUBLE), 0) AS sub, coalesce(TRY_CAST(o.discounts AS DOUBLE), 0) AS disc,
                coalesce(TRY_CAST(o.tax AS DOUBLE), 0) AS tax, coalesce(TRY_CAST(o.shipping_collected AS DOUBLE), 0) AS ship,
                coalesce(TRY_CAST(o.gross_total AS DOUBLE), 0) AS total, coalesce(TRY_CAST(o.refunded AS DOUBLE), 0) AS refund,
                coalesce(TRY_CAST(o.units AS DOUBLE), 0) AS units, lower(coalesce(o.tags, '')) AS tags
                FROM read_csv('{_q(d.orders_path)}', all_varchar=true, header=true) o
                WHERE lower(coalesce(o.owner_test, '')) NOT IN ('true', '1', 'yes', 'y')
                  AND trim(coalesce(o.excluded_reason, '')) = ''
                  AND lower(coalesce(o.cancelled, '')) NOT IN ('true', '1', 'yes', 'y')""")
            con.execute("""CREATE TEMP TABLE x AS SELECT o.ts, o.order_id, l.cid,
                coalesce(l.um, o.tags) AS s, o.sub + o.disc AS gross, o.disc, o.refund AS returns,
                CASE WHEN o.tax > 0 AND abs(o.total - (o.sub + o.ship)) < 0.02 THEN o.tax ELSE 0 END AS tax, o.ship, o.units
                FROM o LEFT JOIN l USING (order_id)""")
        else:
            con.execute("""CREATE TEMP TABLE x AS SELECT ts, order_id, cid, um AS s, coalesce(price, 0) + coalesce(disc, 0) AS gross,
                coalesce(disc, 0) AS disc, coalesce(refund, 0) AS returns, 0.0 AS tax, 0.0 AS ship, coalesce(units, 0) AS units
                FROM l WHERE NOT coalesce(cancelled, false)""")
        rows = con.execute("""WITH r AS (SELECT *, row_number() OVER (PARTITION BY cid ORDER BY ts, order_id) AS rn,
                TRY_CAST(substr(ts, 1, 10) AS DATE) AS day FROM x)
            SELECT day, CASE WHEN cid IS NULL THEN 'unknown' WHEN rn = 1 THEN 'new' ELSE 'returning' END AS seg,
                CASE
        WHEN regexp_matches(s, '(facebook|instagram|meta|^fb|\\bfb\\b|^ig|\\big\\b)') THEN 'Meta'
        WHEN s LIKE '%google%' THEN 'Google'
        WHEN regexp_matches(s, '(email|klaviyo|sms|whatsapp|push)') THEN 'Email and SMS'
        WHEN trim(s) = '' THEN 'Direct and organic'
        WHEN regexp_matches(s, '(organic|referral|direct)') THEN 'Direct and organic'
        ELSE 'Other' END AS src,
                count(*), sum(units), sum(gross), sum(disc), sum(returns), sum(tax), sum(ship),
                count(*) FILTER (WHERE disc > 0), count(*) FILTER (WHERE units >= 2), count(*) FILTER (WHERE ship > 0)
            FROM r WHERE day IS NOT NULL GROUP BY ALL""").fetchall()
        d.has_customers = bool(con.execute("SELECT count(*) FROM x WHERE cid IS NOT NULL").fetchone()[0])
        d.has_tax_incl = bool(con.execute("SELECT count(*) FROM x WHERE tax > 0").fetchone()[0])
    finally:
        con.close()
    for day, seg, src, n, units, gross, disc, ret, tax, ship, dn, mn, sn in rows:
        b = d.orders.setdefault(day, {}).setdefault(seg, {})
        _add(b, orders=float(n), units=units or 0.0, gross=gross or 0.0, disc=disc or 0.0, returns=ret or 0.0, tax=tax or 0.0,
             ship=ship or 0.0, disc_orders=float(dn), multi_orders=float(mn), ship_orders=float(sn))
        _add(d.order_src.setdefault(day, {}).setdefault(src, {}), orders=float(n), gross=gross or 0.0)


def _load(root: Path) -> Data:
    inp = root / "inputs"
    d = Data()
    d.orders_path = (inp / "orders.csv") if (inp / "orders.csv").exists() else None
    d.lines_path = (inp / "order_lines.csv") if (inp / "order_lines.csv").exists() else None
    d.orders_file = "inputs/orders.csv" if d.orders_path else ("inputs/order_lines.csv" if d.lines_path else "")
    try:
        _orders_duck(d, inp)
    except Exception:   # no DuckDB, or a file it can't read: the slower plain read gives the same numbers
        d.orders, d.order_src, d.has_customers, d.has_tax_incl = {}, {}, False, False
        _orders_py(d, inp)
    if d.orders:
        d.start, d.end = min(d.orders), max(d.orders)
    ga = inp / "ga4"
    for r in _stream(ga / "traffic_daily.csv"):
        day = _day(r.get("date"))
        if day:
            _add(d.traffic.setdefault(day, {}).setdefault(_channel(r.get("channel") or "", r.get("is_meta_paid") or ""), {}),
                 sessions=_f(r.get("sessions")), purchases=_f(r.get("purchases")))
    for r in _stream(ga / "funnel_daily.csv"):
        day = _day(r.get("date"))
        if day:
            _add(d.funnel.setdefault(day, {}), sessions=_f(r.get("sessions")), view_item=_f(r.get("view_item")),
                 add_to_cart=_f(r.get("add_to_cart")), begin_checkout=_f(r.get("begin_checkout")), purchase=_f(r.get("purchase")))
            _add(d.device.setdefault(day, {}).setdefault((r.get("device") or "other").lower(), {}),
                 sessions=_f(r.get("sessions")), purchase=_f(r.get("purchase")))
    for r in _stream(ga / "geo_daily.csv"):
        day = _day(r.get("date"))
        if day:
            reg = f"{r.get('region') or ''}, {r.get('country') or ''}".strip(", ")
            cell = d.geo.setdefault(day, {}).setdefault(reg, [0.0, 0.0])
            cell[0] += _f(r.get("sessions"))
            cell[1] += _f(r.get("purchases"))
    for r in _stream(root / "meta" / "insights_account_daily.csv"):
        day = _day(r.get("date_start"))
        if day:
            imp = _f(r.get("impressions"))
            _add(d.meta.setdefault(day, {}), spend=_f(r.get("spend")), impressions=imp, link_clicks=_f(r.get("link_clicks")),
                 lpv=_f(r.get("landing_page_views")), atc=_f(r.get("add_to_cart")), ic=_f(r.get("initiate_checkout")),
                 purchases=_f(r.get("purchases")), value=_f(r.get("purchase_value")), freq_w=_f(r.get("frequency")) * imp)
    d.ads_created = sorted(x for x in (_day(r.get("created_time")) for r in _stream(root / "meta" / "ads.csv")) if x)
    d.activity = _read(root / "meta" / "activity_log.csv")
    d.calendar = _read(inp / "sales_calendar.csv")
    sh = inp / "stock_history.csv"
    d.stock_history = sh if sh.exists() else None
    return d


# ------------------------------------------------------------------ windows and period sums


@dataclass
class Window:
    start: date
    end: date

    def days(self) -> list[date]:
        return [self.start + timedelta(days=i) for i in range((self.end - self.start).days + 1)]

    def shift(self, n: int) -> "Window":
        return Window(self.start - timedelta(days=n), self.end - timedelta(days=n))

    def j(self) -> dict[str, str]:
        return {"from": self.start.isoformat(), "to": self.end.isoformat()}


def windows(d: Data, compare: str, today: date | None = None) -> tuple[Window, Window]:
    _label, n, yoy = COMPARES[compare]
    end = d.end or (today or date.today())
    if end >= (today or date.today()):
        end = end - timedelta(days=1)   # today is not over yet
    now = Window(end - timedelta(days=n - 1), end)
    return now, (now.shift(LY) if yoy else now.shift(n))


def segs(customers: str) -> tuple[str, ...]:
    return ("new", "returning", "unknown") if customers == "all" else (customers,)


def period(d: Data, w: Window, customers: str) -> dict[str, Any]:
    """Every base number for one window (sums; ratios are taken later)."""
    p: dict[str, Any] = {k: 0.0 for k in ORDER_KEYS}
    p["by_seg"] = {s: {k: 0.0 for k in ORDER_KEYS} for s in ("new", "returning", "unknown")}
    p["channels"], p["src"], p["devices"] = {}, {}, {}
    p["funnel"] = {k: 0.0 for k in ("sessions", "view_item", "add_to_cart", "begin_checkout", "purchase")}
    p["meta"] = {k: 0.0 for k in ("spend", "impressions", "link_clicks", "lpv", "atc", "ic", "purchases", "value", "freq_w")}
    p["sessions"] = 0.0
    p["has_sessions"] = p["has_meta"] = p["has_funnel"] = False
    p["order_days"] = p["meta_days"] = p["session_days"] = 0
    keep = segs(customers)
    for day in w.days():
        od = d.orders.get(day)
        if od:
            p["order_days"] += 1
            for s, v in od.items():
                for k in ORDER_KEYS:
                    p["by_seg"][s][k] += v.get(k, 0.0)
                    if s in keep:
                        p[k] += v.get(k, 0.0)
        for ch, v in (d.traffic.get(day) or {}).items():
            p["has_sessions"] = True
            c = p["channels"].setdefault(ch, {"sessions": 0.0, "purchases": 0.0})
            c["sessions"] += v.get("sessions", 0.0)
            c["purchases"] += v.get("purchases", 0.0)
            p["sessions"] += v.get("sessions", 0.0)
        if day in d.traffic:
            p["session_days"] += 1
        fd = d.funnel.get(day)
        if fd:
            p["has_funnel"] = True
            for k in p["funnel"]:
                p["funnel"][k] += fd.get(k, 0.0)
        for dev, v in (d.device.get(day) or {}).items():
            c = p["devices"].setdefault(dev, {"sessions": 0.0, "purchase": 0.0})
            c["sessions"] += v.get("sessions", 0.0)
            c["purchase"] += v.get("purchase", 0.0)
        for src, v in (d.order_src.get(day) or {}).items():
            c = p["src"].setdefault(src, {"orders": 0.0, "gross": 0.0})
            c["orders"] += v.get("orders", 0.0)
            c["gross"] += v.get("gross", 0.0)
        md = d.meta.get(day)
        if md:
            p["has_meta"] = True
            p["meta_days"] += 1
            for k in p["meta"]:
                p["meta"][k] += md.get(k, 0.0)
    if not p["has_sessions"] and p["has_funnel"]:
        p["sessions"] = p["funnel"]["sessions"]
        p["has_sessions"] = p["funnel"]["sessions"] > 0
    p["net"] = p["gross"] - p["disc"] - p["returns"] - p["tax"] + p["ship"]
    return p


# ------------------------------------------------------------------ the tree

FMT_MONEY, FMT_COUNT, FMT_PCT, FMT_RATE = "money", "count", "pct", "rate"


@dataclass
class Node:
    id: str
    label: str
    fmt: str
    now: float | None
    before: float | None
    kind: str = "leaf"              # sum | product | link | leaf
    sign: int = 1                   # -1 for lines that take away from their parent (discounts, returns, tax, CPM)
    impact: float = 0.0             # money this node moved net sales by
    share: float | None = None      # its part of the parent's change (0..1 when it moved the same way)
    children: list["Node"] = field(default_factory=list)
    note: str = ""
    help: str = ""

    @property
    def pct(self) -> float | None:
        return _pct(self.now, self.before)


def _sum_split(parent: Node, kids: list[Node], money: Callable[[Node], float]) -> None:
    """Sum parent: each part's own money change is its impact, scaled so the parts add up to the parent's impact."""
    raw = [money(k) for k in kids]
    tot = sum(raw)
    scale = (parent.impact / tot) if abs(tot) > 1e-9 else 0.0
    for k, r in zip(kids, raw):
        k.impact = r * scale if scale else r
        k.share = (k.impact / parent.impact) if abs(parent.impact) > 1e-9 else None
    parent.children = kids


def _product_split(parent: Node, kids: list[Node]) -> None:
    """Product parent: LMDI. ln(parent ratio) = sum of ln(part ratios) (CPM-like parts enter with sign -1)."""
    logs = []
    for k in kids:
        if k.now and k.before and k.now > 0 and k.before > 0:
            logs.append(k.sign * math.log(k.now / k.before))
        else:
            logs.append(0.0)
    tot = sum(logs)
    for k, lg in zip(kids, logs):
        k.impact = parent.impact * (lg / tot) if abs(tot) > 1e-9 else 0.0
        k.share = (lg / tot) if abs(tot) > 1e-9 else None
    parent.children = kids


def _meta_tree(parent: Node, a: dict, b: dict, a_cnt: float, b_cnt: float, what: str) -> None:
    """Meta clicks = spend x CTR / CPM x 1000, under a node of `what` (sessions or orders) from Meta."""
    ma, mb = a["meta"], b["meta"]
    if not (ma["link_clicks"] and mb["link_clicks"] and ma["impressions"] and mb["impressions"]):
        return
    clicks = Node("meta_clicks", "Meta link clicks", FMT_COUNT, ma["link_clicks"], mb["link_clicks"], kind="product",
                  help="Clicks Meta counts in its own report. Clicks = spend ÷ cost per click.")
    # how much of the change in Meta sessions (or orders) Meta's own click count explains
    d_cnt = a_cnt - b_cnt
    per_click = b_cnt / mb["link_clicks"] if mb["link_clicks"] else 0.0
    explained = ((ma["link_clicks"] - mb["link_clicks"]) * per_click / d_cnt) if abs(d_cnt) > 1e-9 else 0.0
    explained = max(0.0, min(1.0, explained))
    clicks.impact = parent.impact * explained
    clicks.share = explained
    clicks.kind = "product"
    clicks.note = f"Meta's own click count explains {round(explained * 100)}% of the change in {what} from Meta."
    spend = Node("meta_spend", "Meta spend", FMT_MONEY, ma["spend"], mb["spend"], help="What you spent on Meta in the window.")
    ctr = Node("meta_ctr", "Click-through rate", FMT_RATE, ma["link_clicks"] / ma["impressions"], mb["link_clicks"] / mb["impressions"],
               help="Link clicks ÷ impressions.")
    cpm = Node("meta_cpm", "CPM", FMT_MONEY, ma["spend"] / ma["impressions"] * 1000,
               mb["spend"] / mb["impressions"] * 1000, sign=-1, help="Cost per 1,000 views: spend ÷ impressions × 1,000. Higher CPM means fewer clicks for the same spend.")
    _product_split(clicks, [spend, ctr, cpm])
    parent.children.append(clicks)
    parent.kind = "link"


def build_tree(a: dict, b: dict, customers: str) -> Node:
    net = Node("net", "Net sales", FMT_MONEY, a["net"], b["net"], kind="product",
               help="Gross sales − discounts − returns − tax in the price + shipping charged.")
    net.impact = a["net"] - b["net"]
    net.share = 1.0
    gross = Node("gross", "Gross sales", FMT_MONEY, a["gross"], b["gross"], kind="product",
                 help="Product sales before discounts.")
    lines = [("disc", "Discounts", -1, "Discount codes and automatic discounts, as a share of gross sales."),
             ("returns", "Returns", -1, "Money refunded on orders placed in the window, as a share of gross sales.")]
    if a["tax"] or b["tax"]:
        lines.append(("tax", "Tax in the price", -1, "Tax inside your prices (GST or VAT), as a share of gross sales. "
                      "More sales from a taxed region raises it."))
    lines.append(("ship", "Shipping charged", 1, "Shipping customers paid at checkout, as a share of gross sales. "
                  "Shopify's order value leaves this out."))
    rates = [Node(i, lbl, FMT_PCT, _div(a[i], a["gross"]), _div(b[i], b["gross"]), sign=sg, help=hp) for i, lbl, sg, hp in lines]
    for r, (i, _l, _s, _h) in zip(rates, lines):
        r.note = f"{_money(a[i])} now, {_money(b[i])} before."
    _net_split(net, gross, rates, a, b)
    # gross sales = sessions x conversion rate x order value (or orders x order value with no sessions)
    aov = Node("aov", "Order value", FMT_MONEY, _div(a["gross"], a["orders"]), _div(b["gross"], b["orders"]), kind="product",
               help="Gross sales ÷ orders, before discounts.")
    if a["has_sessions"] and b["has_sessions"] and a["sessions"] and b["sessions"]:
        sess = Node("sessions", "Sessions", FMT_COUNT, a["sessions"], b["sessions"], kind="sum", help="Visits to the store (GA4).")
        cvr = Node("cvr", "Conversion rate", FMT_RATE, a["orders"] / a["sessions"], b["orders"] / b["sessions"], kind="product",
                   help="Orders ÷ sessions." + (" New or returning orders ÷ all sessions: close enough to compare." if customers != "all" else ""))
        _product_split(gross, [sess, cvr, aov])
        _sessions_tree(sess, a, b)
        _cvr_tree(cvr, a, b)
    else:
        orders = Node("orders", "Orders", FMT_COUNT, a["orders"], b["orders"], kind="sum",
                      help="Connect GA4 to split orders into sessions and conversion rate.")
        _product_split(gross, [orders, aov])
        _orders_tree(orders, a, b)
    _aov_tree(aov, a, b)
    return net


def _net_split(net: Node, gross: Node, rates: list[Node], a: dict, b: dict) -> None:
    """Net sales = gross sales x (1 - discount rate - return rate - tax rate + shipping rate). Gross and the kept share
    split by LMDI; the kept share's part then splits across the rates by each one's own change. Exact."""
    n1, n0, g1, g0 = a["net"], b["net"], a["gross"], b["gross"]
    if min(n1, n0, g1, g0) <= 0:
        gross.impact, gross.share = net.impact, 1.0 if net.impact else None
        for r in rates:
            r.impact, r.share = 0.0, 0.0
        net.children = [gross, *rates]
        return
    lm = _lmdi(n1, n0)
    gross.impact = lm * math.log(g1 / g0)
    kept = lm * math.log((n1 / g1) / (n0 / g0))
    moves = [r.sign * ((r.now or 0.0) - (r.before or 0.0)) for r in rates]
    dm = sum(moves)
    for r, mv in zip(rates, moves):
        r.impact = kept * (mv / dm) if abs(dm) > 1e-12 else 0.0
    for k in (gross, *rates):
        k.share = (k.impact / net.impact) if abs(net.impact) > 1e-9 else None
    net.children = [gross, *rates]


def _sessions_tree(sess: Node, a: dict, b: dict) -> None:
    names = sorted(set(a["channels"]) | set(b["channels"]), key=lambda c: -(b["channels"].get(c, {}).get("sessions", 0.0)))
    kids = [Node(f"src_{_slug(c)}", c, FMT_COUNT, a["channels"].get(c, {}).get("sessions", 0.0),
                 b["channels"].get(c, {}).get("sessions", 0.0), help=f"Sessions from {c}.") for c in names]
    _sum_split(sess, kids, lambda k: (k.now or 0.0) - (k.before or 0.0))
    for k in kids:
        if k.label == "Meta":
            _meta_tree(k, a, b, k.now or 0.0, k.before or 0.0, "sessions")


def _orders_tree(orders: Node, a: dict, b: dict) -> None:
    live = [c for c in set(a["src"]) | set(b["src"]) if a["src"].get(c, {}).get("orders") or b["src"].get(c, {}).get("orders")]
    ma, mb = a["meta"], b["meta"]
    if len(live) <= 1 and ma["link_clicks"] and mb["link_clicks"] and ma["impressions"] and mb["impressions"]:
        # no order sources to split by: orders = Meta link clicks x orders per click (exact), and the clicks open up as usual
        clicks = Node("meta_clicks", "Meta link clicks", FMT_COUNT, ma["link_clicks"], mb["link_clicks"], kind="product",
                      help="Clicks Meta counts in its own report. Clicks = spend ÷ cost per click.")
        opc = Node("opc", "Orders per Meta click", FMT_RATE, a["orders"] / ma["link_clicks"], b["orders"] / mb["link_clicks"],
                   help="Store orders ÷ Meta link clicks. Stands in for conversion rate until GA4 sessions are connected.")
        _product_split(orders, [clicks, opc])
        orders.kind = "product"
        spend = Node("meta_spend", "Meta spend", FMT_MONEY, ma["spend"], mb["spend"], help="What you spent on Meta in the window.")
        ctr = Node("meta_ctr", "Click-through rate", FMT_RATE, ma["link_clicks"] / ma["impressions"], mb["link_clicks"] / mb["impressions"],
                   help="Link clicks ÷ impressions.")
        cpm = Node("meta_cpm", "CPM", FMT_MONEY, ma["spend"] / ma["impressions"] * 1000,
                   mb["spend"] / mb["impressions"] * 1000, sign=-1, help="Spend ÷ impressions × 1,000.")
        _product_split(clicks, [spend, ctr, cpm])
        return
    names = sorted(set(a["src"]) | set(b["src"]), key=lambda c: -(b["src"].get(c, {}).get("orders", 0.0)))
    kids = [Node(f"osrc_{_slug(c)}", f"{c} orders", FMT_COUNT, a["src"].get(c, {}).get("orders", 0.0),
                 b["src"].get(c, {}).get("orders", 0.0), help=f"Orders whose link came from {c} (order UTMs).") for c in names]
    _sum_split(orders, kids, lambda k: (k.now or 0.0) - (k.before or 0.0))
    for k in kids:
        if k.label.startswith("Meta"):
            _meta_tree(k, a, b, k.now or 0.0, k.before or 0.0, "orders")


def _cvr_tree(cvr: Node, a: dict, b: dict) -> None:
    fa, fb = a["funnel"], b["funnel"]
    if not (fa["sessions"] and fb["sessions"] and fa["view_item"] and fb["view_item"] and fa["add_to_cart"] and fb["add_to_cart"]
            and fa["begin_checkout"] and fb["begin_checkout"] and fa["purchase"] and fb["purchase"]):
        cvr.kind = "leaf"
        return
    sa, sb = a["orders"] / a["sessions"], b["orders"] / b["sessions"]
    step = [
        ("cvr_view", "Product view rate", "view_item", "sessions", "Sessions that open a product page."),
        ("cvr_atc", "Add-to-cart rate", "add_to_cart", "view_item", "Product views that add to cart."),
        ("cvr_checkout", "Reach-checkout rate", "begin_checkout", "add_to_cart", "Carts that start checkout."),
        ("cvr_buy", "Checkout completion", "purchase", "begin_checkout", "Checkouts that pay."),
    ]
    kids = [Node(i, lbl, FMT_RATE, fa[n] / fa[dn], fb[n] / fb[dn], help=hp) for i, lbl, n, dn, hp in step]
    # store orders per tracked purchase closes the product exactly (GA4 purchases are not store orders)
    ta, tb = sa / (fa["purchase"] / fa["sessions"]), sb / (fb["purchase"] / fb["sessions"])
    kids.append(Node("cvr_track", "Tracking match", FMT_RATE, ta, tb,
                     help="Store orders ÷ GA4 purchases. If this moves, tracking changed, not shoppers."))
    _product_split(cvr, kids)


def _aov_tree(aov: Node, a: dict, b: dict) -> None:
    if not (a["orders"] and b["orders"] and a["units"] and b["units"]):
        aov.kind = "leaf"
        return
    upt = Node("upt", "Units per order", FMT_RATE, a["units"] / a["orders"], b["units"] / b["orders"], help="Units ÷ orders.")
    aur = Node("aur", "Average unit price", FMT_MONEY, a["gross"] / a["units"], b["gross"] / b["units"], help="Gross sales ÷ units.")
    _product_split(aov, [upt, aur])


def _slug(s: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in s.lower()).strip("_") or "other"


def walk(root: Node, sign: int = -1) -> list[Node]:
    """The path: at each node, the child that moved net sales most in one direction (sign -1: down, +1: up).
    Below the top, a child must carry at least MIN_SHARE of its parent's move to be followed."""
    path = [root]
    cur = root
    while cur.children:
        cands = [k for k in cur.children if k.impact * sign > 1e-9]
        if not cands:
            break
        nxt = max(cands, key=lambda k: k.impact * sign)
        if cur is not root and nxt.impact * sign < MIN_SHARE * abs(cur.impact):
            break
        path.append(nxt)
        cur = nxt
    return path


def flat(node: Node) -> dict[str, Node]:
    out = {node.id: node}
    for k in node.children:
        out.update(flat(k))
    return out


# ------------------------------------------------------------------ seasonal or structural


def seasonal(this: float | None, ly: float | None) -> dict[str, Any]:
    if this is None:
        return {"verdict": "none", "ly": None}
    if ly is None:
        return {"verdict": "no_ly", "ly": None}
    if abs(this) < FLAT:
        return {"verdict": "flat", "ly": ly}
    same = (this > 0) == (ly > 0) and abs(ly) >= FLAT
    if same and abs(this - ly) <= max(0.03, 0.35 * abs(ly)):
        return {"verdict": "seasonal", "ly": ly}
    if same and abs(this) > abs(ly):
        return {"verdict": "both", "ly": ly}
    return {"verdict": "structural", "ly": ly}


SEASON_WORDS = {
    "seasonal": "Seasonal: the same weeks last year moved the same way.",
    "both": "Seasonal, and worse than last year.",
    "structural": "Not seasonal: last year these weeks did not move like this.",
    "no_ly": "No data from a year ago to compare.",
    "flat": "Flat.",
    "none": "",
}


# ------------------------------------------------------------------ hypotheses: name up to three, try to kill each


@dataclass
class Hyp:
    id: str
    title: str
    verdict: str            # holds | killed | cant
    reason: str
    fix: str
    time_to_fix: str
    days: int
    weight: float = 0.0     # how strongly the data supports it (ranks the ones that hold)

    def j(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "verdict": self.verdict, "reason": self.reason, "fix": self.fix,
                "time_to_fix": self.time_to_fix, "days": self.days}


def _p(x: float | None, signed: bool = True) -> str:
    if x is None:
        return "n/a"
    v = x * 100
    txt = f"{abs(v):,.0f}%" if abs(v) >= 100 else f"{abs(v):.1f}%"
    if not signed:
        return txt
    return ("+" if v > 0 else "−" if v < 0 else "") + txt


class Ctx:
    """What the hypothesis checks may read: the data, both windows, both period sums, and a few on-demand pulls."""

    def __init__(self, d: Data, wa: Window, wb: Window, a: dict, b: dict, customers: str):
        self.d, self.wa, self.wb, self.a, self.b, self.customers = d, wa, wb, a, b, customers
        self.node: Node | None = None
        self._sku: dict[str, dict[str, dict[str, float]]] | None = None
        self._names: dict[str, str] = {}
        self._bands: dict[str, Any] | None = None

    def activity(self, *words: str) -> list[dict[str, str]]:
        """Account changes logged in the window now or the one before that mention any of the words."""
        lo, hi = min(self.wa.start, self.wb.start), max(self.wa.end, self.wb.end)
        out = []
        for r in self.d.activity:
            day = _day(r.get("datetime_ist") or r.get("date") or "")
            if not day or not (lo <= day <= hi):
                continue
            text = f"{r.get('event_type', '')} {r.get('change_type', '')}".lower()
            if any(w in text for w in words):
                out.append(r)
        return out

    def ads_launched(self, w: Window) -> int:
        return sum(1 for x in self.d.ads_created if w.start <= x <= w.end)

    def sales_in(self, w: Window) -> list[str]:
        out = []
        for r in self.d.calendar:
            s, e = _day(r.get("start_date")), _day(r.get("end_date"))
            if s and e and s <= w.end and e >= w.start and (_true(r.get("is_sale")) or _f(r.get("discount_pct")) > 0):
                out.append(r.get("event_name") or "a sale")
        return out

    def sku(self) -> dict[str, dict[str, dict[str, float]]]:
        """sku -> {"a": {units, value, refund, name}, "b": {...}} from order lines in both windows."""
        if self._sku is not None:
            return self._sku
        out: dict[str, dict[str, dict[str, float]]] = {}
        if self.d.lines_path:
            for ln in _stream(self.d.lines_path):
                day = _day(ln.get("order_ts"))
                if not day:
                    continue
                side = "a" if self.wa.start <= day <= self.wa.end else "b" if self.wb.start <= day <= self.wb.end else ""
                if not side:
                    continue
                k = ln.get("sku") or ln.get("product_name") or "?"
                self._names.setdefault(k, ln.get("product_name") or k)
                c = out.setdefault(k, {"a": {}, "b": {}})[side]
                _add(c, units=_f(ln.get("quantity")), value=_f(ln.get("price")) + _f(ln.get("discount")), refund=_f(ln.get("refund")))
        self._sku = out
        return out

    def bands(self) -> dict[str, Any]:
        """Order value histogram for both windows (gross per order)."""
        if self._bands is not None:
            return self._bands
        vals: dict[str, list[float]] = {"a": [], "b": []}
        if self.d.orders_path:
            for o in _stream(self.d.orders_path):
                if _true(o.get("owner_test")) or _true(o.get("cancelled")) or (o.get("excluded_reason") or "").strip():
                    continue
                day = _day(o.get("created_at"))
                if not day:
                    continue
                side = "a" if self.wa.start <= day <= self.wa.end else "b" if self.wb.start <= day <= self.wb.end else ""
                if side:
                    vals[side].append(_f(o.get("subtotal")) + _f(o.get("discounts")))
        allv = sorted(vals["a"] + vals["b"])
        if len(allv) < 20:
            self._bands = {"edges": [], "a": [], "b": []}
            return self._bands
        hi = allv[int(len(allv) * 0.97)]
        step = _nice(hi / 8)
        edges = [step * i for i in range(int(hi // step) + 2)]
        def hist(xs: list[float]) -> list[int]:
            h = [0] * len(edges)
            for x in xs:
                i = min(len(edges) - 1, int(x // step))
                h[i] += 1
            return h
        self._bands = {"edges": edges, "a": hist(vals["a"]), "b": hist(vals["b"]), "na": len(vals["a"]), "nb": len(vals["b"])}
        return self._bands

    def stockouts(self, skus: list[str]) -> dict[str, tuple[int, int]]:
        """sku -> (days at zero in the window now, days at zero before)."""
        out: dict[str, list[int]] = {s: [0, 0] for s in skus}
        if not self.d.stock_history or not skus:
            return {}
        want = set(skus)
        for r in _stream(self.d.stock_history):
            s = r.get("sku") or ""
            if s not in want or _f(r.get("on_hand")) > 0:
                continue
            day = _day(r.get("date"))
            if not day:
                continue
            if self.wa.start <= day <= self.wa.end:
                out[s][0] += 1
            elif self.wb.start <= day <= self.wb.end:
                out[s][1] += 1
        return {k: (v[0], v[1]) for k, v in out.items()}


def _nice(x: float) -> float:
    if x <= 0:
        return 1.0
    m = 10 ** math.floor(math.log10(x))
    for f in (1, 2, 2.5, 5, 10):
        if x <= f * m:
            return f * m
    return 10 * m


def _top_sellers(c: Ctx, n: int = 8) -> list[str]:
    s = c.sku()
    return sorted(s, key=lambda k: -(s[k]["b"].get("units", 0.0) + s[k]["a"].get("units", 0.0)))[:n]


def _sku_name(c: Ctx, k: str) -> str:
    c.sku()
    return c._names.get(k, k)


def h_stockout(c: Ctx) -> Hyp:
    step = c.node.id if c.node else ""
    fix = "Restock the sold-out sizes or variants, or move ads and the collection page off them until stock is back."
    if not c.d.stock_history:
        return Hyp("stockout", "A best seller or its main size sold out", "cant",
                   "No stock history file (inputs/stock_history.csv), so out-of-stock days can't be checked.", fix, "Days, once stock lands", 7)
    tops = _top_sellers(c)
    so = c.stockouts(tops)
    worse = [(k, a, b) for k, (a, b) in so.items() if a > b]
    if not worse:
        return Hyp("stockout", "A best seller or its main size sold out", "killed",
                   f"None of the top {len(tops)} sellers spent more days out of stock than before.", fix, "Days, once stock lands", 7)
    k, a, b = max(worse, key=lambda t: t[1] - t[2])
    return Hyp("stockout", "A best seller or its main size sold out", "holds",
               f"{_sku_name(c, k)} was out of stock {a} of {len(c.wa.days())} days (before: {b}).", fix,
               "Days, once stock lands", 7, weight=0.9 if step in ("cvr_atc", "cvr", "upt") else 0.6)


def h_offer(c: Ctx) -> Hyp:
    fix = "Bring back the offer that ended, or make the new one as easy to see on the first screen."
    ra, rb = _div(c.a["disc"], c.a["gross"]), _div(c.b["disc"], c.b["gross"])
    sales_a, sales_b = c.sales_in(c.wa), c.sales_in(c.wb)
    if sales_b and not sales_a:
        return Hyp("offer", "A promo or sale ended", "holds", f"{sales_b[0]} ran in the window before and not now.", fix, "Instant once live", 3, 0.85)
    if ra is not None and rb is not None and rb - ra > 0.02:
        return Hyp("offer", "A promo or sale ended", "holds", f"The discount rate fell from {_p(rb, False)} to {_p(ra, False)} of gross sales.",
                   fix, "Instant once live", 3, 0.7)
    return Hyp("offer", "A promo or sale ended", "killed",
               f"The discount rate held ({_p(rb, False)} before, {_p(ra, False)} now) and no sale ended.", fix, "Instant once live", 3)


def h_price(c: Ctx) -> Hyp:
    fix = "Check the price change against competitors; test the old price on the top seller for a week."
    s = c.sku()
    moved = []
    for k, v in s.items():
        ua, ub = v["a"].get("units", 0.0), v["b"].get("units", 0.0)
        if ua >= 5 and ub >= 5:
            pa, pb = v["a"]["value"] / ua, v["b"]["value"] / ub
            if pb and abs(pa / pb - 1) >= 0.05:
                moved.append((k, pa / pb - 1, ub))
    if not s:
        return Hyp("price", "A price went up", "cant", "No order lines, so unit prices can't be compared.", fix, "1 to 2 weeks", 10)
    if not moved:
        return Hyp("price", "A price went up", "killed", "No product's average list price moved 5% or more.", fix, "1 to 2 weeks", 10)
    k, ch, _ = max(moved, key=lambda t: abs(t[1]) * t[2])
    return Hyp("price", "A price changed" if ch < 0 else "A price went up", "holds",
               f"{_sku_name(c, k)} sells at {_p(ch)} list price vs before.", fix, "1 to 2 weeks", 10, 0.6)


def h_mix(c: Ctx) -> Hyp:
    fix = "Put the higher-value products back in front: first slot on the collection page and in the top ads."
    s = c.sku()
    if not s:
        return Hyp("mix", "Sales moved to cheaper products", "cant", "No order lines to compare the product mix.", fix, "1 to 2 weeks", 10)
    ua = sum(v["a"].get("units", 0.0) for v in s.values())
    ub = sum(v["b"].get("units", 0.0) for v in s.values())
    if not ua or not ub:
        return Hyp("mix", "Sales moved to cheaper products", "cant", "Too few units to compare.", fix, "1 to 2 weeks", 10)
    pb = {k: (v["b"]["value"] / v["b"]["units"]) for k, v in s.items() if v["b"].get("units")}
    # mix effect: units-share shift valued at the old prices
    mix = sum((v["a"].get("units", 0.0) / ua - v["b"].get("units", 0.0) / ub) * pb.get(k, 0.0) for k, v in s.items())
    aur_b = sum(v["b"].get("value", 0.0) for v in s.values()) / ub
    rel = mix / aur_b if aur_b else 0.0
    if rel < -0.02:
        lost = min(s, key=lambda k: s[k]["a"].get("units", 0.0) / ua - s[k]["b"].get("units", 0.0) / ub)
        return Hyp("mix", "Sales moved to cheaper products", "holds",
                   f"The product mix alone moved the unit price {_p(rel)}. Biggest share lost: {_sku_name(c, lost)}.", fix, "1 to 2 weeks", 10, 0.75)
    return Hyp("mix", "Sales moved to cheaper products", "killed", f"The mix moved the unit price only {_p(rel)}.", fix, "1 to 2 weeks", 10)


def h_bundle(c: Ctx) -> Hyp:
    fix = "Bring the bundle or multi-buy back to the product page and the cart."
    ma, mb = _div(c.a["multi_orders"], c.a["orders"]), _div(c.b["multi_orders"], c.b["orders"])
    if ma is None or mb is None:
        return Hyp("bundle", "A bundle or multi-buy offer stopped", "cant", "No unit counts per order.", fix, "Instant once live", 3)
    if ma == 0 and mb > 0.05:
        return Hyp("bundle", "A bundle or multi-buy offer stopped", "cant",
                   "No order in the window has more than one unit. That usually means the order feed changed (one row per item), "
                   "not shoppers. Check the store sync before acting.", fix, "Instant once live", 3)
    if mb - ma > 0.02:
        return Hyp("bundle", "A bundle or multi-buy offer stopped", "holds",
                   f"Orders with 2+ units fell from {_p(mb, False)} to {_p(ma, False)}.", fix, "Instant once live", 3, 0.8)
    return Hyp("bundle", "A bundle or multi-buy offer stopped", "killed",
               f"Orders with 2+ units held ({_p(mb, False)} before, {_p(ma, False)} now).", fix, "Instant once live", 3)


def h_band(c: Ctx) -> Hyp:
    fix = "Find what was in those baskets (often an add-on or a marked-down item) and put it back in front of the same buyers."
    bd = c.bands()
    if not bd["edges"]:
        return Hyp("band", "One price band lost orders", "cant", "Too few orders to draw the order value curve.", fix, "1 to 2 weeks", 10)
    na, nb = bd["na"] or 1, bd["nb"] or 1
    diffs = [(i, bd["a"][i] / na - bd["b"][i] / nb) for i in range(len(bd["edges"]))]
    i, dv = min(diffs, key=lambda t: t[1])
    lo = bd["edges"][i]
    hi = bd["edges"][i + 1] if i + 1 < len(bd["edges"]) else None
    band = f"{_money(lo)} to {_money(hi)}" if hi else f"{_money(lo)} and up"
    if dv < -0.03:
        return Hyp("band", f"Orders of {band} fell away", "holds",
                   f"Orders in the {band} band went from {_p(bd['b'][i] / nb, False)} to {_p(bd['a'][i] / na, False)} of all orders.", fix,
                   "1 to 2 weeks", 10, 0.7)
    return Hyp("band", "One price band lost orders", "killed", "No order value band lost more than 3 points of share.", fix, "1 to 2 weeks", 10)


def _money(x: float | None) -> str:
    if x is None:
        return ""
    return f"{x:,.0f}"


def h_traffic_mix(c: Ctx) -> Hyp:
    fix = "Send the extra traffic to the pages and offers that convert, or trim the low-converting source."
    ca, cb = c.a["channels"], c.b["channels"]
    if not ca or not cb or not c.a["sessions"] or not c.b["sessions"]:
        return Hyp("traffic_mix", "More traffic from a low-converting source", "cant", "No sessions by source (GA4).", fix, "1 to 2 weeks", 10)
    rate_b = {k: v["purchases"] / v["sessions"] for k, v in cb.items() if v["sessions"]}
    tot_b = sum(v["purchases"] for v in cb.values()) / c.b["sessions"]
    mix = sum((ca.get(k, {}).get("sessions", 0.0) / c.a["sessions"] - cb.get(k, {}).get("sessions", 0.0) / c.b["sessions"]) * r
              for k, r in rate_b.items())
    rel = mix / tot_b if tot_b else 0.0
    if rel < -0.03:
        grew = max(ca, key=lambda k: ca[k]["sessions"] / c.a["sessions"] - cb.get(k, {}).get("sessions", 0.0) / c.b["sessions"])
        return Hyp("traffic_mix", "More traffic from a low-converting source", "holds",
                   f"The traffic mix alone moved conversion {_p(rel)}. {grew} grew its share of sessions.", fix, "1 to 2 weeks", 10, 0.7)
    return Hyp("traffic_mix", "More traffic from a low-converting source", "killed", f"The traffic mix moved conversion only {_p(rel)}.",
               fix, "1 to 2 weeks", 10)


def h_bots(c: Ctx) -> Hyp:
    fix = "Filter the bot region out of sessions and compare again. If it was last week's spike, nothing is broken."
    title = "Bot traffic in one of the two windows"
    if not c.d.geo:
        return Hyp("bots", title, "cant", "No sessions by region (GA4 geo file).", fix, "Instant", 1)
    reg: dict[str, list[float]] = {}   # region -> [sessions now, sessions before, purchases now, purchases before]
    for w, side in ((c.wa, 0), (c.wb, 1)):
        for day in w.days():
            for r, (sv, pv) in (c.d.geo.get(day) or {}).items():
                cell = reg.setdefault(r, [0.0, 0.0, 0.0, 0.0])
                cell[side] += sv
                cell[2 + side] += pv
    tot = [sum(v[i] for v in reg.values()) for i in range(4)]
    if not tot[0] or not tot[1]:
        return Hyp("bots", title, "cant", "Too few sessions by region.", fix, "Instant", 1)
    rate = (tot[2] + tot[3]) / (tot[0] + tot[1])
    hit = None
    for r, v in reg.items():
        for side, other, when in ((0, 1, "now"), (1, 0, "in the window before")):
            jump = v[side] / tot[side] - v[other] / tot[other]
            if jump > 0.05 and v[side] > 200 and v[2 + side] / v[side] < 0.25 * rate and (hit is None or jump > hit[1]):
                hit = (r, jump, when)
    if hit:
        return Hyp("bots", title, "holds", f"{hit[0]} jumped {_p(hit[1])} of sessions {hit[2]} with almost no purchases.", fix, "Instant", 1, 0.9)
    return Hyp("bots", title, "killed", "No region jumped in sessions with almost no purchases in either window.", fix, "Instant", 1)


def h_device(c: Ctx) -> Hyp:
    fix = "Open the store on that device and buy something: look for a broken step, slow page or hidden button."
    da, db = c.a["devices"], c.b["devices"]
    if not da or not db:
        return Hyp("device", "Something broke on one device", "cant", "No funnel by device (GA4).", fix, "Instant once fixed", 2)
    worst = None
    for dev in set(da) & set(db):
        if db[dev]["sessions"] < 200 or da[dev]["sessions"] < 200:
            continue
        ra, rb = da[dev]["purchase"] / da[dev]["sessions"], db[dev]["purchase"] / db[dev]["sessions"]
        ch = _pct(ra, rb)
        if ch is not None and (worst is None or ch < worst[1]):
            worst = (dev, ch)
    others = [(_pct(da[x]["purchase"] / da[x]["sessions"], db[x]["purchase"] / db[x]["sessions"]) or 0.0)
              for x in set(da) & set(db) if worst and x != worst[0] and db[x]["sessions"] and da[x]["sessions"]]
    if worst and worst[1] < -0.15 and all(o > worst[1] + 0.1 for o in others):
        return Hyp("device", f"Something broke on {worst[0]}", "holds",
                   f"Conversion on {worst[0]} moved {_p(worst[1])}; other devices held up.", fix, "Instant once fixed", 2, 0.85)
    return Hyp("device", "Something broke on one device", "killed", "Every device moved about the same way.", fix, "Instant once fixed", 2)


def h_shipping(c: Ctx) -> Hyp:
    fix = "Check the shipping fee and the free-shipping threshold. Put the old one back if it changed."
    sa, sb = _div(c.a["ship_orders"], c.a["orders"]), _div(c.b["ship_orders"], c.b["orders"])
    pa, pb = _div(c.a["ship"], c.a["orders"]), _div(c.b["ship"], c.b["orders"])
    if sa is None or sb is None:
        return Hyp("shipping", "Shipping fee or free-shipping threshold changed", "cant", "No orders to compare.", fix, "Instant", 2)
    if (sa - sb > 0.05) or (pa and pb and pa / pb - 1 > 0.15):
        return Hyp("shipping", "Shipping fee or free-shipping threshold changed", "holds",
                   f"Orders paying shipping went from {_p(sb, False)} to {_p(sa, False)}.", fix, "Instant", 2, 0.7)
    return Hyp("shipping", "Shipping fee or free-shipping threshold changed", "killed",
               f"Orders paying shipping held ({_p(sb, False)} before, {_p(sa, False)} now).", fix, "Instant", 2)


def h_page_change(c: Ctx) -> Hyp:
    return Hyp("site_change", "A page, theme or app changed", "cant",
               "The store's change log is not connected. Check theme and app changes in the window, and 404s from ads.",
               "Undo the change on the page that lost the most, then compare a week.", "Instant once undone", 3)


def h_match(c: Ctx) -> Hyp:
    return Hyp("match", "Ads and the landing page no longer match", "cant",
               "Run Coherence (Brand Brain) to score each ad against its page.",
               "Send each ad to a page that repeats its promise, picture and offer.", "Days", 5)


def h_competitor(c: Ctx) -> Hyp:
    return Hyp("competitor", "A competitor went on sale", "cant", "Competitor prices are not tracked yet. Check their sites and the Ad Library.",
               "Match on the hero product or lean on what they can't offer.", "1 to 2 weeks", 10)


def h_spend_cut(c: Ctx) -> Hyp:
    fix = "If spend was cut for poor results, fix the cause first (often conversion), then add spend back in 20% steps."
    ma, mb = c.a["meta"], c.b["meta"]
    logs = c.activity("budget", "status", "paused")
    if mb["spend"] and ma["spend"] < mb["spend"] * 0.95:
        ra, rb = _div(ma["value"], ma["spend"]), _div(mb["value"], mb["spend"])
        why = f"{len(logs)} budget or status changes were logged. " if logs else ""
        loop = ""
        if ra is not None and rb is not None and rb > 0 and ra / rb < 0.9:
            loop = "ROAS also fell, so this may be a loop: conversion fell, then spend was pulled."
        return Hyp("spend_cut", "Spend was cut", "holds", f"{why}Meta spend moved {_p(_pct(ma['spend'], mb['spend']))}. {loop}".strip(),
                   fix, "1 to 2 weeks to rebuild", 10, 0.9 if logs else 0.6)
    return Hyp("spend_cut", "Spend was cut", "killed", "Meta spend did not fall.", fix, "1 to 2 weeks to rebuild", 10)


def h_spend_results(c: Ctx) -> Hyp:
    """Spend pulled because results got worse: ROAS fell in the window before or across the two windows."""
    title = "Results got worse, so spend was pulled"
    fix = "Find what broke results first (conversion, offer or tired ads), fix it, then raise spend again in 20% steps."
    ma, mb = c.a["meta"], c.b["meta"]
    ra, rb = _div(ma["value"], ma["spend"]), _div(mb["value"], mb["spend"])
    if ra is None or rb is None or not rb:
        return Hyp("spend_results", title, "cant", "No Meta purchase value to compute ROAS.", fix, "1 to 3 weeks", 14)
    if ra / rb < 0.9:
        return Hyp("spend_results", title, "holds", f"ROAS went from {rb:.2f} to {ra:.2f}, so the cut may have followed weaker results.",
                   fix, "1 to 3 weeks", 14, 0.7)
    return Hyp("spend_results", title, "killed", f"ROAS held ({rb:.2f} before, {ra:.2f} now), so the cut was a choice, not a reaction to results.",
               fix, "1 to 3 weeks", 14)


def h_sale_over(c: Ctx) -> Hyp:
    """A sale ended and spend was planned down with it."""
    title = "A sale ended and spend was planned down"
    fix = "Nothing broke. Plan the next push: a new offer or a new product drop, with spend set ahead of it."
    before, now = c.sales_in(c.wb), c.sales_in(c.wa)
    if before and not now:
        return Hyp("sale_over", title, "holds", f"{before[0]} ran in the window before and has ended.", fix, "Until the next sale", 21, 0.95)
    da, db = _div(c.a["disc"], c.a["gross"]), _div(c.b["disc"], c.b["gross"])
    if da is not None and db is not None and db - da > 0.03:
        return Hyp("sale_over", title, "holds", f"Discounts went from {db * 100:.1f}% to {da * 100:.1f}% of gross sales, so a sale likely ended.",
                   fix, "Until the next sale", 21, 0.6)
    if not c.d.calendar:
        return Hyp("sale_over", title, "cant", "No sales calendar, and the discount rate did not drop.", fix, "Until the next sale", 21)
    return Hyp("sale_over", title, "killed", "No sale ended between the two windows.", fix, "Until the next sale", 21)


def h_fatigue(c: Ctx) -> Hyp:
    fix = "Launch new ads on the winning concepts: new hooks and visuals, same angle."
    ma, mb = c.a["meta"], c.b["meta"]
    fa = _div(ma["freq_w"], ma["impressions"])
    fb = _div(mb["freq_w"], mb["impressions"])
    la, lb = c.ads_launched(c.wa), c.ads_launched(c.wb)
    if fa is None or fb is None:
        return Hyp("fatigue", "Ads are tired: frequency up, too few new ads", "cant", "No frequency in the Meta data.", fix, "1 to 3 weeks", 14)
    lb_txt = f"New ads launched: {lb} before, {la} now." if c.d.ads_created else "Ad launch dates are not in the data."
    if fa / fb - 1 > 0.05 or (c.d.ads_created and la < lb * 0.6):
        return Hyp("fatigue", "Ads are tired: frequency up, too few new ads", "holds",
                   f"Frequency went from {fb:.2f} to {fa:.2f}. {lb_txt}", fix, "1 to 3 weeks", 14, 0.8)
    return Hyp("fatigue", "Ads are tired: frequency up, too few new ads", "killed",
               f"Frequency held ({fb:.2f} before, {fa:.2f} now). {lb_txt}", fix, "1 to 3 weeks", 14)


def h_targeting(c: Ctx) -> Hyp:
    fix = "Undo the narrowing, or widen to broad targeting and let the creative pick the buyer."
    if not c.d.activity:
        return Hyp("targeting", "Targeting was narrowed", "cant", "No account activity log (meta/activity_log.csv).", fix, "1 to 2 weeks", 10)
    logs = c.activity("targeting", "audience")
    if logs:
        return Hyp("targeting", "Targeting was narrowed", "holds", f"{len(logs)} targeting changes were logged in the two windows.", fix,
                   "1 to 2 weeks", 10, 0.6)
    return Hyp("targeting", "Targeting was narrowed", "killed", "No targeting change in the activity log.", fix, "1 to 2 weeks", 10)


def h_objective(c: Ctx) -> Hyp:
    fix = "Keep prospecting on the purchase goal; judge traffic campaigns on their own cost per visit."
    if not c.d.activity:
        return Hyp("objective", "The campaign goal changed", "cant", "No account activity log.", fix, "1 to 2 weeks", 10)
    logs = c.activity("objective", "optimization", "optimisation", "create")
    if logs:
        return Hyp("objective", "The campaign goal or mix changed", "holds", f"{len(logs)} new campaigns or goal changes were logged.", fix,
                   "1 to 2 weeks", 10, 0.4)
    return Hyp("objective", "The campaign goal changed", "killed", "No new campaign or goal change in the activity log.", fix, "1 to 2 weeks", 10)


def h_quality(c: Ctx) -> Hyp:
    return Hyp("quality", "Meta marked ads as low quality", "cant",
               "Check Account Quality for rejected ads and the ad relevance ranks (Signals & Tracking).",
               "Fix or pull the flagged claims in ads and on the page.", "4 to 8 weeks", 42)


def h_season_cpm(c: Ctx) -> Hyp:
    s = c.node.note if c.node else ""
    return Hyp("season", "Normal for this time of year", "holds" if "Seasonal" in s else "killed",
               s or "No last-year data.", "Nothing to fix: plan spend around the season.", "Passes with the season", 21, 0.5 if "Seasonal" in s else 0)


def h_returns(c: Ctx) -> Hyp:
    fix = "Read the return reasons for that product; fix the size guide, photos or quality issue."
    s = c.sku()
    if not s:
        return Hyp("return_sku", "One product is being sent back", "cant", "No order lines with refunds.", fix, "2 to 4 weeks", 21)
    tot = sum(v["a"].get("refund", 0.0) - v["b"].get("refund", 0.0) for v in s.values())
    k = max(s, key=lambda x: s[x]["a"].get("refund", 0.0) - s[x]["b"].get("refund", 0.0))
    dk = s[k]["a"].get("refund", 0.0) - s[k]["b"].get("refund", 0.0)
    if tot > 0 and dk / tot >= 0.4:
        return Hyp("return_sku", "One product is being sent back", "holds", f"{_sku_name(c, k)} is {round(dk / tot * 100)}% of the rise in refunds.",
                   fix, "2 to 4 weeks", 21, 0.8)
    return Hyp("return_sku", "One product is being sent back", "killed", "No single product explains most of the rise in refunds.", fix, "2 to 4 weeks", 21)


def h_code(c: Ctx) -> Hyp:
    fix = "Pull the code from ads, or cap it; check how many orders use it each day."
    da, db = _div(c.a["disc_orders"], c.a["orders"]), _div(c.b["disc_orders"], c.b["orders"])
    sales = c.sales_in(c.wa)
    if sales and not c.sales_in(c.wb):
        return Hyp("code", "A sale or discount code spread", "holds", f"{sales[0]} is running now.", fix, "Instant", 2, 0.85)
    if da is not None and db is not None and da - db > 0.03:
        return Hyp("code", "A discount code spread", "holds", f"Orders using a discount went from {_p(db, False)} to {_p(da, False)}.", fix,
                   "Instant", 2, 0.8)
    return Hyp("code", "A discount code spread", "killed", f"Orders with a discount held ({_p(db, False)} before, {_p(da, False)} now).", fix, "Instant", 2)


def h_disc_depth(c: Ctx) -> Hyp:
    """Each discounted order got a bigger discount (deeper offer), as against more orders using one."""
    title = "The discount got deeper"
    fix = "Go back to the old discount depth, or set a floor price on the offer."
    def depth(w: dict[str, Any]) -> float | None:
        share = _div(w["disc_orders"], w["orders"])   # gross sales of discounted orders, by their share of orders
        return _div(w["disc"], w["gross"] * share) if share and w["disc_orders"] >= 10 else None
    da, db = depth(c.a), depth(c.b)
    if da is None or db is None:
        return Hyp("disc_depth", title, "cant", "Too few discounted orders to compare.", fix, "Instant", 2)
    if da - db > 0.03:
        return Hyp("disc_depth", title, "holds", f"Discounted orders gave away {db * 100:.1f}% of their value before and {da * 100:.1f}% now.",
                   fix, "Instant", 2, 0.7)
    return Hyp("disc_depth", title, "killed", f"Discounted orders gave away about the same share ({db * 100:.1f}% before, {da * 100:.1f}% now).",
               fix, "Instant", 2)


def h_tax_region(c: Ctx) -> Hyp:
    return Hyp("tax_region", "More sales came from a taxed region", "holds" if (c.a["tax"] - c.b["tax"]) > 0 else "killed",
               f"Tax in the price moved {_p(_pct(c.a['tax'], c.b['tax']))} while gross sales moved {_p(_pct(c.a['gross'], c.b['gross']))}.",
               "Nothing to fix unless margins suffer: price each region with its tax in mind.", "No fix needed", 0, 0.5)


def h_tracking(c: Ctx) -> Hyp:
    return Hyp("tracking", "Tracking changed, not shoppers", "holds",
               "Store orders per GA4 purchase moved: a tag, consent banner or checkout app changed.",
               "Check the GA4 purchase tag and the consent banner; compare GA4 purchases with store orders by day.", "Instant once fixed", 2, 0.8)


def h_new_customers(c: Ctx) -> Hyp:
    fix = "Look at the email and SMS flows: sends, open rates and the last campaign that worked."
    sa, sb = c.a["by_seg"]["returning"]["orders"], c.b["by_seg"]["returning"]["orders"]
    if sb and sa / sb - 1 < -0.1:
        return Hyp("owned", "Email and SMS sent less or worse", "holds", f"Returning-customer orders moved {_p(sa / sb - 1)}.", fix, "1 to 2 weeks", 10, 0.7)
    return Hyp("owned", "Email and SMS sent less or worse", "killed", f"Returning-customer orders moved {_p((sa / sb - 1) if sb else None)}.", fix,
               "1 to 2 weeks", 10)


def h_direct(c: Ctx) -> Hyp:
    return Hyp("direct", "Last year's push (influencers, PR, TV) or a tagging change", "cant",
               "Direct traffic needs business context: what drove it before? Influencers, gifting, PR, a viral moment, or email links "
               "that lost their tags.", "Name the source with the team, then rebuild or replace it.", "2 to 6 weeks", 28)


# leaf -> the checks to run there (up to three kept: the ones that hold first)
LIBRARY: dict[str, list[Callable[..., Hyp]]] = {
    "cvr_view": [h_traffic_mix, h_stockout, h_match, h_page_change],
    "cvr_atc": [h_stockout, h_price, h_offer, h_competitor],
    "cvr_checkout": [h_shipping, h_device, h_page_change],
    "cvr_buy": [h_device, h_shipping, h_page_change],
    "cvr_track": [h_tracking],
    "cvr": [h_offer, h_stockout, h_traffic_mix, h_device, h_competitor],
    "opc": [h_offer, h_stockout, h_price, h_competitor],
    "upt": [h_bundle, h_stockout, h_band],
    "aur": [h_mix, h_price, h_band],
    "aov": [h_bundle, h_mix, h_price, h_band],
    "disc": [h_code, h_disc_depth],
    "returns": [h_returns],
    "tax": [h_tax_region],
    "ship": [h_shipping],
    "meta_spend": [h_spend_cut, h_spend_results, h_sale_over],
    "meta_cpm": [h_fatigue, h_targeting, h_objective, h_quality],
    "meta_ctr": [h_fatigue, h_offer, h_objective],
    "meta_clicks": [h_spend_cut, h_fatigue, h_spend_results],
    "sessions": [h_bots, h_spend_cut],
    "orders": [h_spend_cut, h_offer],
}


def hypotheses(c: Ctx, node: Node) -> list[Hyp]:
    key = node.id
    if key.startswith("src_") or key.startswith("osrc_"):
        lbl = node.label.lower()
        if "email" in lbl:
            fns: list[Callable[..., Hyp]] = [h_new_customers]
        elif "direct" in lbl or "organic" in lbl or "referral" in lbl:
            fns = [h_direct, h_bots]
        elif "meta" in lbl:
            fns = [h_spend_cut, h_fatigue, h_spend_results]
        else:
            fns = [h_bots, h_direct]
    else:
        fns = LIBRARY.get(key, [h_page_change])
    out: list[Hyp] = []
    c.node = node
    for fn in fns:
        try:
            hy = fn(c)
        except (ZeroDivisionError, KeyError, ValueError, TypeError) as e:
            hy = Hyp(fn.__name__[2:], fn.__name__[2:].replace("_", " "), "cant", f"Check failed: {e}", "", "", 0)
        out.append(hy)
    if key in ("meta_cpm", "meta_ctr") and node.note:
        out.append(h_season_cpm(c))
    order = {"holds": 0, "cant": 1, "killed": 2}
    out.sort(key=lambda hy: (order.get(hy.verdict, 3), -hy.weight))
    return out[:3]


# ------------------------------------------------------------------ assemble


def _node_json(n: Node, on_path: set[str], ly: dict[str, Node] | None, yoy: bool) -> dict[str, Any]:
    s = seasonal(n.pct, ly[n.id].pct if ly and n.id in ly else None) if not yoy else {"verdict": "none", "ly": None}
    return {
        "id": n.id, "label": n.label, "fmt": n.fmt, "now": n.now, "before": n.before, "pct": n.pct, "kind": n.kind, "sign": n.sign,
        "impact": round(n.impact, 2), "share": None if n.share is None else round(n.share, 4), "on_path": n.id in on_path,
        "season": {"verdict": s["verdict"], "ly_pct": s["ly"], "text": SEASON_WORDS.get(s["verdict"], "")},
        "note": n.note, "help": n.help, "children": [_node_json(k, on_path, ly, yoy) for k in n.children],
    }


def _series(d: Data, wa: Window, wb: Window, node_id: str, customers: str, yoy: bool) -> dict[str, Any]:
    """The bottleneck's daily value now, before, and the same days last year (when the compare is not already last year)."""
    def one(w: Window) -> list[dict[str, Any]]:
        out = []
        for day in w.days():
            p = period(d, Window(day, day), customers)
            n = flat(build_tree(p, p, customers)).get(node_id)
            out.append({"date": day.isoformat(), "v": None if n is None else n.now})
        return out
    res = {"now": one(wa), "before": one(wb)}
    if not yoy:
        res["ly"] = one(wa.shift(LY))
    return res


def fixes_path(root: Path) -> Path:
    return Path(root) / "outputs" / "bottleneck" / "fixes.jsonl"


def _fixes(root: Path) -> list[dict[str, Any]]:
    p = fixes_path(root)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def active_fix(root: Path, today: date | None = None) -> dict[str, Any] | None:
    t = today or date.today()
    live = [f for f in _fixes(root) if not f.get("stopped") and (_day(f.get("check_on")) or t) >= t]
    return live[-1] if live else None


VS_LABEL = {"previous": "Vs the days before", "year": "Vs the same days last year", "custom": "Vs the days you picked"}


def analyse(root: Path, compare: str = "week", customers: str = "all", today: date | None = None,
            rng: "compare_range.Spec | None" = None) -> dict[str, Any]:
    """rng (compare_range.Spec): the owner's own range and what to compare it with. Without it, compare picks the
    default windows (last 7 or 28 days vs the days before, or vs the same weekdays last year)."""
    root = Path(root)
    compare = compare if compare in COMPARES else "week"
    customers = customers if customers in CUSTOMERS else "all"
    d = load(root)
    fix = active_fix(root, today)
    past = [f for f in _fixes(root) if f is not fix][-5:]
    if not d.orders:
        return {"schema": SCHEMA, "ready": False, "reason": "No orders yet. Connect the store (Sources) so orders land in inputs/orders.csv.",
                "fix": fix, "past_fixes": past}
    key = (str(root.resolve()), compare, customers, today, rng, tuple(_stamp(p) for p in (fixes_path(root),)), id(d))
    hit = _RESULT.get(key)
    if hit:
        return hit
    if rng:
        wa, wb, yoy, vs = Window(rng.start, rng.end), Window(rng.cmp_start, rng.cmp_end), rng.yoy, rng.mode
        label = VS_LABEL[vs]
    else:
        label, _n, yoy = COMPARES[compare]
        vs = "year" if yoy else "previous"
        wa, wb = windows(d, compare, today)
    cmp_json = {"key": compare, "label": label, "now": wa.j(), "before": wb.j(), "yoy": yoy, "vs": vs, "picked": bool(rng)}
    a, b = period(d, wa, customers), period(d, wb, customers)
    # a window with no orders at all: say so, rather than draw a tree of zeros (most often last year, before the store began)
    empty = "now" if not a["orders"] else ("before" if not b["orders"] else None)
    if empty:
        res = {"schema": SCHEMA, "ready": True, "empty": empty, "reason": "No data for that period.",
               "compare": cmp_json, "customers": customers, "as_of": d.end.isoformat() if d.end else None,
               "data_from": d.start.isoformat() if d.start else None,
               "sources": {"orders": d.orders_file, "customers": d.has_customers}, "fix": fix, "past_fixes": past}
        _RESULT[key] = res
        return res
    tree = build_tree(a, b, customers)
    ly_tree: dict[str, Node] | None = None
    have_ly = bool(d.start and d.start <= wb.shift(LY).start)
    if not yoy and have_ly:
        ly_tree = flat(build_tree(period(d, wa.shift(LY), customers), period(d, wb.shift(LY), customers), customers))
    # a fall: walk down the fall. A rise: name what drove it, then walk the biggest drag (the bottleneck even in a good week)
    falling = tree.impact < 0
    path = walk(tree, -1)
    drivers = [] if falling else [n.id for n in walk(tree, +1)]
    if not falling and len(path) > 1 and abs(path[-1].impact) < 0.005 * abs(tree.before or 0.0):
        path = [tree]
    mode = "fall" if falling else ("drag" if len(path) > 1 else "none")
    on = {n.id for n in path}
    nodes = flat(tree)
    for n in nodes.values():
        if ly_tree and n.id in ly_tree and n.id in ("meta_cpm", "meta_ctr"):
            n.note = SEASON_WORDS.get(seasonal(n.pct, ly_tree[n.id].pct)["verdict"], "")
    leaf = path[-1]
    ctx = Ctx(d, wa, wb, a, b, customers)
    hyps = hypotheses(ctx, leaf) if leaf is not tree else []
    best = next((hy for hy in hyps if hy.verdict == "holds"), None)
    # new vs returning split of net sales (always on all customers)
    split = {}
    for s in ("new", "returning"):
        sa, sb = a["by_seg"][s], b["by_seg"][s]
        na = sa["gross"] - sa["disc"] - sa["returns"] - sa["tax"] + sa["ship"]
        nb = sb["gross"] - sb["disc"] - sb["returns"] - sb["tax"] + sb["ship"]
        split[s] = {"now": na, "before": nb, "pct": _pct(na, nb), "change": na - nb}
    drove = None
    unknown = max(_div(a["by_seg"]["unknown"]["orders"], sum(a["by_seg"][s]["orders"] for s in a["by_seg"])) or 0.0,
                  _div(b["by_seg"]["unknown"]["orders"], sum(b["by_seg"][s]["orders"] for s in b["by_seg"])) or 0.0)
    if d.has_customers and customers == "all" and unknown < 0.2:
        chs = {s: split[s]["change"] for s in split}
        tot = a["net"] - b["net"]
        if abs(tot) > 1e-9:
            k = max(chs, key=lambda s: chs[s] / tot)
            if chs[k] / tot >= 0.6:
                drove = k
    root_season = seasonal(tree.pct, ly_tree["net"].pct if ly_tree else None) if not yoy else {"verdict": "none", "ly": None}
    # the loop warning: conversion fell and spend was cut after it
    loop = None
    if "meta_spend" in on and nodes.get("cvr") and (nodes["cvr"].pct or 0) < -0.05:
        loop = "Conversion also fell. If spend was cut because returns dropped, fix conversion first, then add spend back."
    elif leaf.id.startswith("cvr") and nodes.get("meta_spend") and (nodes["meta_spend"].pct or 0) < -0.1:
        loop = "Spend was also cut. Lower conversion makes Meta charge more and shrinks spend: fix conversion before judging ads."
    res = {
        "schema": SCHEMA, "ready": True, "empty": None, "compare": cmp_json,
        "customers": customers, "as_of": d.end.isoformat() if d.end else None,
        "sources": {"orders": d.orders_file, "sessions": bool(a["has_sessions"] and b["has_sessions"]), "funnel": bool(a["has_funnel"]),
                    "meta": bool(a["has_meta"]), "customers": d.has_customers, "stock_history": bool(d.stock_history),
                    "activity_log": bool(d.activity), "last_year": have_ly},
        "headline": {
            "net": {"now": a["net"], "before": b["net"], "pct": tree.pct, "change": a["net"] - b["net"]},
            "sessions": {"now": a["sessions"] or None, "before": b["sessions"] or None, "pct": _pct(a["sessions"], b["sessions"]) if a["has_sessions"] else None},
            "cvr": {"now": _div(a["orders"], a["sessions"]), "before": _div(b["orders"], b["sessions"]),
                    "pct": _pct(_div(a["orders"], a["sessions"]), _div(b["orders"], b["sessions"])) if a["has_sessions"] else None},
            "orders": {"now": a["orders"], "before": b["orders"], "pct": _pct(a["orders"], b["orders"])},
            "aov": {"now": _div(a["gross"], a["orders"]), "before": _div(b["gross"], b["orders"]),
                    "pct": _pct(_div(a["gross"], a["orders"]), _div(b["gross"], b["orders"]))},
            "season": {"verdict": root_season["verdict"], "ly_pct": root_season["ly"], "text": SEASON_WORDS.get(root_season["verdict"], "")},
            "drove": drove,
        },
        "split": split,
        "tree": _node_json(tree, on, ly_tree, yoy),
        "path": [n.id for n in path], "drivers": drivers, "mode": mode,
        "bottleneck": None if leaf is tree else {
            "id": leaf.id, "label": leaf.label, "fmt": leaf.fmt, "now": leaf.now, "before": leaf.before, "pct": leaf.pct,
            "impact": round(leaf.impact, 2), "share_of_net": (leaf.impact / tree.impact) if abs(tree.impact) > 1e-9 else None,
            "hypotheses": [hy.j() for hy in hyps], "best": best.id if best else None,
            "fix": (best or hyps[0]).fix if hyps else "", "time_to_fix": (best or hyps[0]).time_to_fix if hyps else "",
            "days": (best or hyps[0]).days if hyps else 7, "loop": loop,
            "series": _series(d, wa, wb, leaf.id, customers, yoy),
            "bands": ctx.bands() if leaf.id in ("aov", "upt", "aur") else None,
        },
        "sentence": _sentence(tree, path, drivers and nodes.get(drivers[-1]), drove, root_season, yoy),
        "cautions": _cautions(a, b, d),
        "fix": fix,
        "past_fixes": past,
    }
    if len(_RESULT) > 24:
        _RESULT.clear()
    _RESULT[key] = res
    return res


def _moved(n: Node) -> str:
    """How far a lever moved, for the sentence: points for a share of gross sales, percent for the rest."""
    if n.fmt == FMT_PCT and n.now is not None and n.before is not None:
        pts = (n.now - n.before) * 100
        return f" ({'+' if pts >= 0 else '−'}{abs(pts):.1f} pts)"
    return f" ({_p(n.pct)})" if n.pct is not None else ""


def _mid(label: str) -> str:
    """A label inside a sentence: lowercase the first word unless it is a name or a short form (Meta, CPM, GA4)."""
    first, _, rest = label.partition(" ")
    if first[:1].isupper() and (first[1:2].isupper() or first in _NAMES):
        return label
    return (first[:1].lower() + first[1:] + (" " + rest if rest else ""))


_NAMES = {"Meta", "Google", "Email", "SMS", "Shopify", "Instagram", "Facebook", "TikTok", "YouTube"}


def _sentence(tree: Node, path: list[Node], driver: Node | None, drove: str | None, season: dict[str, Any], yoy: bool) -> str:
    pct = tree.pct
    if pct is None:
        return "Not enough orders in both windows to compare."
    vs = "the same days last year" if yoy else "the window before"
    leaf = path[-1] if len(path) > 1 else None
    if abs(pct) < FLAT:
        parts = [f"Net sales were flat vs {vs}."]
    else:
        parts = [f"Net sales {'rose' if pct > 0 else 'fell'} {_p(abs(pct), False)} vs {vs}."]
    if pct < 0 and leaf:
        share = leaf.impact / tree.impact if abs(tree.impact) > 1e-9 else None
        moved = _moved(leaf)
        if share and share > 1.05:
            tail = ", more than the whole fall (other levers moved up)."
        elif share and share > 0:
            tail = f", {round(share * 100)}% of the fall."
        else:
            tail = "."
        parts.append(f"Most of it traces to {_mid(leaf.label)}{moved}{tail}")
    if pct >= 0 and driver is not None and driver is not tree:
        parts.append(f"Driven by {_mid(driver.label)}.")
    if pct >= 0 and leaf:
        moved = _moved(leaf)
        parts.append(f"The biggest drag is {_mid(leaf.label)}{moved}.")
    if drove:
        parts.append(f"Mostly {drove} customers.")
    if season.get("verdict") in ("seasonal", "both", "structural"):
        parts.append(SEASON_WORDS[season["verdict"]])
    return " ".join(parts)


def _cautions(a: dict, b: dict, d: Data) -> list[str]:
    out = ["Shopify's order value leaves out shipping charged. Here shipping is its own line, so nothing is lost."]
    if a["has_sessions"]:
        out.append("Sessions come from GA4. Bot traffic in either window can make conversion look worse or better: see the bot check.")
    else:
        out.append("No sessions yet: connect GA4 to split orders into sessions and conversion rate.")
    if a["order_days"] < 0.8 * (a["meta_days"] or a["order_days"] or 1):
        out.append("Some days in the window have no orders: the store sync may be behind.")
    if not d.has_customers:
        out.append("Orders carry no customer id, so new vs returning can't be split.")
    else:
        unk = sum(x["by_seg"]["unknown"]["orders"] for x in (a, b))
        tot = sum(x["orders"] for x in (a, b)) or 1.0
        if unk / tot >= 0.2:
            out.append(f"{round(unk / tot * 100)}% of orders in these windows carry no customer id, so new vs returning is partial.")
    if min(a["orders"], b["orders"]) < 30:
        out.append("Few orders in a window: changes this size can be noise. Try the 28-day compare.")
    return out


def track(root: Path, node_id: str, hypothesis_id: str, compare: str = "week", customers: str = "all", today: date | None = None,
          rng: "compare_range.Spec | None" = None) -> dict[str, Any]:
    """Log one change with the date to judge it. One change at a time: refuses while another fix is running."""
    t = today or date.today()
    cur = active_fix(root, t)
    if cur:
        raise ValueError(f"One change at a time: \"{cur.get('fix')}\" runs until {cur.get('check_on')}. Stop it first.")
    res = analyse(root, compare, customers, today, rng)
    bn = res.get("bottleneck") or {}
    if bn.get("id") != node_id:
        raise ValueError("The bottleneck changed since the page loaded. Reload and try again.")
    hy = next((h for h in bn.get("hypotheses") or [] if h["id"] == hypothesis_id), None)
    if not hy:
        raise ValueError("Unknown cause for this bottleneck.")
    days = max(1, int(hy.get("days") or 7))
    rec = {"started": t.isoformat(), "check_on": (t + timedelta(days=days)).isoformat(), "node": node_id, "label": bn.get("label"),
           "hypothesis": hypothesis_id, "title": hy.get("title"), "fix": hy.get("fix"), "time_to_fix": hy.get("time_to_fix"),
           "baseline": {"now": bn.get("now"), "pct": bn.get("pct")}, "compare": compare, "customers": customers,
           "range": rng.j() if rng else None, "logged_at": datetime.now().isoformat(timespec="seconds")}
    p = fixes_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    _RESULT.clear()
    return {"ok": True, "fix": rec}


def stop(root: Path, today: date | None = None) -> dict[str, Any]:
    cur = active_fix(root, today)
    if not cur:
        raise ValueError("No fix is running.")
    rows = _fixes(root)
    for r in rows:
        if r.get("logged_at") == cur.get("logged_at") and r.get("node") == cur.get("node"):
            r["stopped"] = (today or date.today()).isoformat()
    p = fixes_path(root)
    p.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    _RESULT.clear()
    return {"ok": True}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.engine.bottleneck")
    ap.add_argument("root")
    ap.add_argument("--compare", default="week", choices=list(COMPARES))
    ap.add_argument("--customers", default="all", choices=list(CUSTOMERS))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = analyse(Path(a.root), a.compare, a.customers)
    if a.json:
        print(json.dumps(res, indent=1, default=str))
        return 0
    if not res.get("ready"):
        print(res.get("reason"))
        return 0
    print(res["sentence"])
    print("Path:", " > ".join(res["path"]))
    bn = res.get("bottleneck") or {}
    for hy in bn.get("hypotheses") or []:
        print(f"  [{hy['verdict']}] {hy['title']}: {hy['reason']}")
    if bn:
        print("Fix:", bn.get("fix"), "|", bn.get("time_to_fix"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
