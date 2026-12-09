"""Stock and reorder plan for founder mode (ticket T9.8): a sales forecast per product and part, when to order or start
making more, how many, what it costs and where the stock sits. Generic for any D2C brand. Read-only on the brand's data:
the only files it writes are its own settings and the "mark as ordered" log under outputs/reorder/. It never writes
founder.yaml, never places a purchase order, never calls a supplier. Pure Python and pandas, deterministic.

    from core.engine import reorder
    reorder.plan(root, today=None, cash="auto")   the plan (GET /api/desk/reorder/plan)
    reorder.forecast_series(y, end, ...)          one daily series -> Forecast (level, trend, weekday pattern, error)
    reorder.backtest(y, end, ...)                 hold out the last 14 days, forecast them, report the error
    reorder.save_settings(root, body)             outputs/reorder/settings.json (POST desk/reorder/settings)
    reorder.mark_ordered(root, body, by)          outputs/reorder/orders.jsonl (POST desk/reorder/mark_ordered)
    reorder.set_order_status(root, body, by)      received or cancelled (POST desk/reorder/order_status)
    reorder.export_csv(root, today=None)          the purchase list for the supplier (GET desk/reorder/export.csv)
    python -m core.engine.reorder clients/<brand> prints the plan's top lines

Where the numbers come from (all the brand's own files):
    sales by day   order lines (warehouse orders_enriched, else inputs/order_lines.csv; cancelled lines and returns left
                   out), zero-filled per day from the item's first sale. A part's daily use = each product's daily units x
                   the pieces of that part in its recipe (inputs/sku_recipe.csv x inputs/bom.csv).
    sold-out days  left out of the history (missing, not zero), so a stock-out does not drag the forecast down. They come
                   from inputs/stock_history.csv (date, sku, on_hand) when kept; for parts with no stock file, from the
                   day-by-day estimate (purchases minus use); and for an item sold out now, the days since its last sale.
    on hand        inputs/stock.csv (core/engine/stock.py's columns; plus an optional location / warehouse and supplier
                   column read here). No stock file and a bill of materials in founder mode: an estimate per part (bought
                   in founder.yaml inventory.purchases, units_kits x pieces per kit, minus used by orders since launch).
    lead time      stock.csv lead_time_days, else the item's setting, else its supplier's, else the default lead time in
                   settings, else STATED_LEAD_DAYS (shown as assumed, with a message to set it).
    unit cost      settings items[...].unit_cost, else inputs/sku_cogs.csv, else the recipe's bill of materials cost, else
                   the part's cost in inputs/bom.csv. Before GST. Founder mode adds GST on the purchase the way founder.yaml
                   says (core.engine.founder._purchase).

The forecast (forecast_series), per item:
    level          a blend of the average units a day over the last 7, 14, 28 and 56 days (weights 0.4, 0.3, 0.2, 0.1;
                   a window counts only when the item has that much history), on weekday-adjusted values
    trend          the least-squares slope over the last 8 weeks (21+ days with sales data), capped at
                   max_trend_per_month (30% of the level a month by default) and damped (each day ahead adds 0.98 of the
                   day before), so it levels off instead of running away: the most it can add is about 49 days of slope
    weekday        with 8+ weeks of history: each weekday's sales / the 7-day average centred on that day (so a trend is
                   not read as a weekday pattern), averaged per weekday and pulled a third of the way back to 1
    forecast(day)  max(0, level now + slope x damped days ahead) x weekday index x the sale multiplier you set (bumps)
    new items      under new_item_days (14) days of history: low confidence; the average of products of the same type
                   is mixed in (own weight = days / 14) and the trend is left out
    slow items     no sale in dead_days (30) days: forecast 0, flagged slow with the cash tied up at cost
    error (sigma)  the standard deviation of daily sales around the 8-week fit
    safety stock   z x sigma x square root of lead time, z from the service level (95% = 1.645). With under 14 days of
                   data, safety_days x the forecast rate instead
    confidence     high: 56+ days of data and weekly sales that swing 35% or less; medium: 28+ days and 70% or less; else low
    back-test      the forecast made 14 days ago (from the data before then) against what really sold: error = the gap
                   on the 14-day total / units sold; daily error = the daily misses added up / units sold (WAPE)

The plan, per item (C(a, b) = units the forecast says sell from day a to day b):
    position       on hand + incoming (stock file, later stock purchases, open orders marked here)
    runs out       the day on hand runs out, incoming added on the day it lands
    order by       C(0, t + lead) = position - safety stock: the day you must order (or start making) so new stock lands
                   before you dip into the safety stock
    suggested qty  at the order-by day (today when past): C(0, day + lead + target cover) + safety stock - position,
                   rounded up to the minimum order, then to a whole case pack or batch
    status         sold out; order now (order by past or within now_days); order soon (within soon_days); slow (no sale in
                   dead_days days, or more than slow_cover_days of cover); else fine
    production     week by week for plan_weeks weeks: when the stock would end a week below the safety stock, a batch big
                   enough for target cover days lands that week; start it (or order it) lead time days before
    transfer       a place under lead time + safety days of cover and another with spare: move enough that both last the
                   same number of days, only if the sender keeps more than lead time + safety days
    cash check     cash needed for order now and order soon vs founder cash (Founder > Balance sheet). If short, first the
                   items that sell out before a new order could land (the ones that earn most per unit first), then the
                   rest, soonest to sell out first
"""

from __future__ import annotations

import bisect
import csv
import io
import json
import math
import os
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import NormalDist

import pandas as pd

from core.engine import stock as sk

STATED_LEAD_DAYS = 14
HORIZON = 800                          # days the forecast is worked out for
SETTINGS_FILE = "outputs/reorder/settings.json"
ORDERS_FILE = "outputs/reorder/orders.jsonl"
HISTORY_FILE = "inputs/stock_history.csv"
STORE_LABEL = {"shopify_api": "Shopify", "shopify_mcp": "Shopify", "woocommerce_api": "WooCommerce",
               "csv_url": "your shared stock sheet"}
STALE_HOURS = 6                        # the screen reads the store again when its counts are older than this
AUTO = "auto"
WINDOWS = ((7, 0.4), (14, 0.3), (28, 0.2), (56, 0.1))
DAMP = 0.98
DAMP_SUM = DAMP / (1 - DAMP)          # the most damped days a slope can add (49)
HOLDOUT = 14
CHART_PAST = 84
CHART_AHEAD = 56
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DEFAULTS: dict = {
    "service_level": 0.95,             # chance of not running out while an order is on its way
    "target_cover_days": 45,           # days of sales an order should cover after it lands
    "safety_days": 7,                  # safety stock in days when there is too little history to measure the swing
    "max_trend_per_month": 0.3,        # the trend may add or take at most this share of the level a month
    "slow_cover_days": None,           # None: the stock screen's slow line (stock.slow_cover_days, 120)
    "sell_rate_days": None,            # None: the stock screen's window (stock.sell_rate_days, 28): the "sold" column
    "dead_days": 30,                   # no sale in this many days: slow-moving
    "new_item_days": 14,               # under this many days of sales: a new item
    "plan_weeks": 12,                  # weeks in the production plan
    "now_days": 3,
    "soon_days": 14,
    "default_lead_time_days": None,    # the owner's usual lead time for any supplier
    "default_moq": 0,
    "default_case_pack": 1,
    "suppliers": {},                   # name -> {lead_time_days, moq, case_pack}
    "items": {},                       # SKU or part -> {supplier, lead_time_days, moq, case_pack, unit_cost}
    "bumps": [],                       # [{name, start, end, multiplier}]: sales, launches, festivals
    "location_shares": {},             # place -> share of sales (relative weights)
}
STATUS_LABEL = {"sold_out": "Sold out", "order_now": "Order now", "order_soon": "Order soon", "fine": "Fine",
                "slow": "Slow or overstocked", "no_sales": "Slow-moving", "idle": "Not selling", "unknown": "Needs stock count"}
STATUS_ORDER = {"sold_out": 0, "order_now": 1, "order_soon": 2, "fine": 3, "slow": 4, "no_sales": 5, "unknown": 6, "idle": 7}
LOC_COLS = ("location", "warehouse", "location_name", "warehouse_name", "store_location", "godown")
SUP_COLS = ("supplier", "vendor", "supplier_name", "vendor_name")


# ------------------------------------------------------------------ small helpers

def _key(v) -> str:
    return re.sub(r"\s+", "", str(v or "")).strip().upper()


def _num(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if x != x or x in (float("inf"), float("-inf")) else x


def _r(v, n: int = 2):
    if v is None:
        return None
    x = round(float(v), n)
    return 0.0 if x == 0 else x


def _iso(d) -> str | None:
    return d.isoformat() if isinstance(d, date) else None


def _day(v) -> date | None:
    if v is None or v == "" or (isinstance(v, float) and v != v):
        return None
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.date()
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        return None


def _mean(xs) -> float | None:
    v = [x for x in xs if x is not None]
    return sum(v) / len(v) if v else None


def _pstdev(xs) -> float | None:
    v = [x for x in xs if x is not None]
    if len(v) < 2:
        return None
    m = sum(v) / len(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / len(v))


def _founder_settings(root: Path) -> dict | None:
    """founder.yaml merged over the founder defaults, or None when founder mode is off."""
    if not (Path(root) / "founder.yaml").is_file():
        return None
    from core.engine import founder as fe
    s = fe.load_settings(Path(root))
    return s if s.get("founder_mode") is True else None


# ------------------------------------------------------------------ the forecast

class Forecast:
    """One item's forecast. at(h): units on the day h days after `end` (h = 1 is the day after the last day of data)."""

    def __init__(self, end: date, level: float, slope: float, dow: list[float], info: dict):
        self.end, self.level, self.slope, self.dow, self.info = end, level, slope, dow, info

    def at(self, h: int) -> float:
        h = max(1, int(h))
        damped = DAMP * (1 - DAMP ** h) / (1 - DAMP)
        return max(0.0, self.level + self.slope * damped) * self.dow[(self.end + timedelta(days=h)).weekday()]

    def daily(self, start: date, days: int) -> list[float]:
        off = (start - self.end).days
        return [self.at(off + i) for i in range(days)]


def _fit(points: list[tuple[int, float]]) -> tuple[float, float] | None:
    """Least squares y = a + b t."""
    n = len(points)
    if n < 2:
        return None
    mt = sum(t for t, _ in points) / n
    my = sum(y for _, y in points) / n
    sxx = sum((t - mt) ** 2 for t, _ in points)
    if sxx <= 0:
        return None
    b = sum((t - mt) * (y - my) for t, y in points) / sxx
    return my - b * mt, b


def forecast_series(y: list[float | None], end: date, *, cap: float = 0.3, category_rate: float | None = None,
                    new_days: int = 14) -> Forecast:
    """y: units per day, oldest first, y[-1] is `end`; None = a sold-out day (left out, not zero)."""
    n = len(y)
    days = [end - timedelta(days=n - 1 - i) for i in range(n)]
    n_obs = sum(1 for v in y if v is not None)
    info: dict = {"history_days": n, "observed_days": n_obs, "missing_days": n - n_obs}
    # weekday pattern: 8+ weeks, every weekday seen at least 4 times in the last 8 weeks
    dow = [1.0] * 7
    seasonal = False
    if n >= 56:
        # each day against the centred 7-day average around it, so a trend does not look like a weekday pattern
        per: dict[int, list] = {}
        for i in range(max(3, n - 59), n - 3):
            win7 = y[i - 3:i + 4]
            if y[i] is None or any(v is None for v in win7):
                continue
            ma = sum(win7) / 7
            if ma > 0:
                per.setdefault(days[i].weekday(), []).append(y[i] / ma)
        if all(len(per.get(k, [])) >= 4 for k in range(7)):
            shrink = 8 / (8 + 4)
            idx = [1 + (max(0.25, min(3.0, _mean(per[k]))) - 1) * shrink for k in range(7)]
            m = sum(idx) / 7
            dow = [x / m for x in idx]
            seasonal = True
    info["weekday_index"] = [_r(x, 3) for x in dow]
    info["weekday_pattern"] = seasonal
    yd = [None if v is None else v / dow[d.weekday()] for d, v in zip(days, y)]
    # level: recent windows, weighted toward recent
    num = den = lag = 0.0
    for w, wt in WINDOWS:
        if n < w:
            continue
        seg = yd[-w:]
        if sum(1 for v in seg if v is not None) < max(3, w / 2):
            continue
        num += wt * _mean(seg)
        den += wt
        lag += wt * (w - 1) / 2
    if den:
        level, lag = num / den, lag / den
    else:
        level, lag = (_mean(yd) or 0.0), (n - 1) / 2
    info["level_windows"] = round(level, 4)
    # trend: least squares over the last 8 weeks
    win = list(range(max(0, n - 56), n))
    pts = [(i, yd[i]) for i in win if yd[i] is not None]
    slope_raw, fit = 0.0, None
    if len(pts) >= 21:
        fit = _fit(pts)
        if fit:
            slope_raw = fit[1]
    lim = max(0.0, cap) * max(level, 0.0) / 30
    slope = max(-lim, min(lim, slope_raw))
    info["trend_capped"] = bool(abs(slope_raw) > lim + 1e-12 and level > 0)
    info["slope_raw"] = round(slope_raw, 5)
    info["slope"] = round(slope, 5)
    # a new item: mix in the average of similar products, no trend
    info["new"] = n_obs < new_days
    info["category_used"] = False
    if info["new"]:
        slope = 0.0
        if category_rate is not None and category_rate > 0:
            w = n_obs / new_days
            level = w * level + (1 - w) * category_rate
            info["category_used"] = True
            info["category_rate"] = round(category_rate, 4)
    level_now = max(0.0, level + slope * lag)
    info["level_now"] = round(level_now, 4)
    # how much daily sales swing around the fit
    sigma = None
    if fit and len(pts) >= 14:
        a, b = fit
        res = [y[i] - (a + b * i) * dow[days[i].weekday()] for i, _ in pts]
        sigma = math.sqrt(sum(r * r for r in res) / max(1, len(res) - 2))
    elif n_obs >= 14:
        sigma = _pstdev(y[-28:])
    info["sigma"] = _r(sigma, 4)
    # now vs 4 weeks ago (two 14-day windows, 28 days apart)
    now = _mean(y[-14:]) if n >= 7 else None
    then = _mean(y[-42:-28]) if n >= 42 else None
    info["now_rate"] = _r(now, 3)
    info["then_rate"] = _r(then, 3)
    tp = (now / then - 1) if (now is not None and then) else None
    info["trend_pct"] = _r(tp, 3)
    info["arrow"] = None if tp is None else ("up" if tp > 0.1 else "down" if tp < -0.1 else "flat")
    # weekly swing (coefficient of variation of weekly averages, last 8 weeks)
    weeks = []
    for k in range(min(8, n // 7)):
        seg = [v for v in y[n - 7 * (k + 1): n - 7 * k] if v is not None]
        if len(seg) >= 4:
            weeks.append(sum(seg) / len(seg))
    cv = (_pstdev(weeks) / _mean(weeks)) if len(weeks) >= 3 and _mean(weeks) else None
    info["weekly_swing"] = _r(cv, 3)
    if info["new"]:
        conf = "low"
    elif n_obs >= 56 and cv is not None and cv <= 0.35:
        conf = "high"
    elif n_obs >= 28 and cv is not None and cv <= 0.7:
        conf = "medium"
    else:
        conf = "low"
    info["confidence"] = conf
    info["reason"] = _reason(info, cap)
    return Forecast(end, level_now, slope, dow, info)


def _reason(i: dict, cap: float) -> str:
    out = []
    if i["new"]:
        out.append(f"New: only {i['observed_days']} days of sales" + (
            ", so the average of similar products is mixed in." if i["category_used"] else ", so this is a rough guess."))
    tp = i.get("trend_pct")
    if tp is not None and not i["new"]:
        if tp > 0.1:
            out.append(f"Sales up {tp:.0%} over 4 weeks, so we planned for more.")
        elif tp < -0.1:
            out.append(f"Sales down {abs(tp):.0%} over 4 weeks, so we planned for less.")
        else:
            out.append("Sales steady over 4 weeks.")
    elif not i["new"]:
        out.append("Under 6 weeks of sales, so the trend is not compared yet.")
    if i["trend_capped"]:
        out.append(f"The trend is capped at {cap:.0%} a month so the plan does not run away.")
    if i["weekday_pattern"]:
        idx = i["weekday_index"]
        hi = [WEEKDAYS[k] for k in range(7) if idx[k] >= 1.2]
        if hi:
            out.append("Busier on " + " and ".join(hi) + ".")
    if i["missing_days"]:
        out.append(f"{i['missing_days']} sold-out days left out.")
    return " ".join(out)


def backtest(y: list[float | None], end: date, *, cap: float = 0.3, holdout: int = HOLDOUT) -> dict | None:
    """Forecast the last `holdout` days from the data before them, and compare with what really sold."""
    if len(y) < holdout + 28:
        return None
    fit_part, test = y[:-holdout], y[-holdout:]
    f = forecast_series(fit_part, end - timedelta(days=holdout), cap=cap)
    pred = [f.at(h) for h in range(1, holdout + 1)]
    pairs = [(p, a) for p, a in zip(pred, test) if a is not None]
    actual = sum(a for _, a in pairs)
    if not pairs or actual <= 0:
        return None
    miss = sum(abs(p - a) for p, a in pairs)
    fc = sum(p for p, _ in pairs)
    return {"days": holdout, "days_compared": len(pairs), "actual": _r(actual, 1), "forecast": _r(fc, 1),
            "error_pct": _r(abs(fc - actual) / actual, 3), "bias_pct": _r(fc / actual - 1, 3),
            "daily_abs_error": _r(miss, 2), "daily_error_pct": _r(miss / actual, 3),
            "daily_forecast": [_r(p, 2) for p in pred]}


# ------------------------------------------------------------------ settings

def _settings_path(root: Path) -> Path:
    return Path(root) / SETTINGS_FILE


def load_settings(root: Path) -> dict:
    """outputs/reorder/settings.json over DEFAULTS, with the stock screen's window and slow line filled in."""
    p = _settings_path(root)
    raw = {}
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8")) or {}
        except (ValueError, OSError):
            raw = {}
    out = json.loads(json.dumps(DEFAULTS))
    for k, v in (raw if isinstance(raw, dict) else {}).items():
        if k in out:
            out[k] = v
    k = sk.knobs(Path(root))
    if out["slow_cover_days"] is None:
        out["slow_cover_days"] = int(k["slow_cover_days"])
    if out["sell_rate_days"] is None:
        out["sell_rate_days"] = int(k["sell_rate_days"])
    return out


def _int(v, what: str, lo: int, hi: int, allow_none: bool = False):
    if allow_none and (v is None or v == ""):
        return None
    x = _num(v)
    if x is None or x != int(x):
        raise ValueError(f"{what} must be a whole number")
    if not lo <= x <= hi:
        raise ValueError(f"{what} must be between {lo} and {hi}")
    return int(x)


def _share(v, what: str, lo: float, hi: float) -> float:
    x = _num(v)
    if x is None or not lo <= x <= hi:
        raise ValueError(f"{what} must be between {lo} and {hi}")
    return round(x, 4)


def _money(v, what: str):
    if v is None or v == "":
        return None
    x = _num(v)
    if x is None or x < 0 or x > 1e9:
        raise ValueError(f"{what} must be a number, 0 or more")
    return round(x, 2)


def _name(v, what: str, n: int = 60) -> str:
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    if not s:
        raise ValueError(f"{what} is empty")
    if len(s) > n:
        raise ValueError(f"{what} is longer than {n} characters")
    return s


def _rules(v: dict, what: str, fields: tuple) -> dict:
    if not isinstance(v, dict):
        raise ValueError(f"{what} must be an object")
    extra = set(v) - set(fields)
    if extra:
        raise ValueError(f"{what}: unknown field {sorted(extra)[0]}")
    out = {}
    if v.get("lead_time_days") not in (None, ""):
        out["lead_time_days"] = _int(v["lead_time_days"], f"{what} lead time", 1, 365)
    if v.get("moq") not in (None, ""):
        out["moq"] = _int(v["moq"], f"{what} minimum order", 0, 10_000_000)
    if v.get("case_pack") not in (None, ""):
        out["case_pack"] = _int(v["case_pack"], f"{what} case pack or batch", 1, 1_000_000)
    if "unit_cost" in fields and v.get("unit_cost") not in (None, ""):
        out["unit_cost"] = _money(v["unit_cost"], f"{what} unit cost")
    if "supplier" in fields and v.get("supplier") not in (None, ""):
        out["supplier"] = _name(v["supplier"], f"{what} supplier")
    return out


def validate_settings(body: dict) -> dict:
    """The clean settings from a (partial) body, or ValueError naming the first problem."""
    if not isinstance(body, dict):
        raise ValueError("settings must be an object")
    extra = set(body) - set(DEFAULTS)
    if extra:
        raise ValueError(f"unknown setting {sorted(extra)[0]}")
    out: dict = {}
    lims = {"safety_days": ("Safety days", 0, 180), "target_cover_days": ("Target cover", 1, 365),
            "slow_cover_days": ("Slow line", 30, 1000), "sell_rate_days": ("Sales window", 7, 180),
            "dead_days": ("Days with no sale before an item is slow", 7, 365), "new_item_days": ("New item days", 7, 90),
            "plan_weeks": ("Weeks in the production plan", 4, 26),
            "now_days": ("Order now window", 0, 30), "soon_days": ("Order soon window", 1, 90),
            "default_moq": ("Default minimum order", 0, 10_000_000), "default_case_pack": ("Default case pack", 1, 1_000_000)}
    for k, (what, lo, hi) in lims.items():
        if k in body:
            out[k] = _int(body[k], what, lo, hi)
    if "service_level" in body:
        out["service_level"] = _share(body["service_level"], "Service level", 0.5, 0.999)
    if "max_trend_per_month" in body:
        out["max_trend_per_month"] = _share(body["max_trend_per_month"], "Trend cap a month", 0, 1)
    if "default_lead_time_days" in body:
        out["default_lead_time_days"] = _int(body["default_lead_time_days"], "Default lead time", 1, 365, allow_none=True)
    if "suppliers" in body:
        if not isinstance(body["suppliers"], dict) or len(body["suppliers"]) > 200:
            raise ValueError("suppliers must be an object of at most 200 suppliers")
        out["suppliers"] = {_name(n, "Supplier name"): _rules(v, f"Supplier {n}", ("lead_time_days", "moq", "case_pack"))
                            for n, v in body["suppliers"].items()}
    if "items" in body:
        if not isinstance(body["items"], dict) or len(body["items"]) > 5000:
            raise ValueError("items must be an object of at most 5,000 items")
        items = {}
        for n, v in body["items"].items():
            k = _key(_name(n, "Item", 80))
            r = _rules(v, f"Item {n}", ("supplier", "lead_time_days", "moq", "case_pack", "unit_cost"))
            if r:
                items[k] = r
        out["items"] = items
    if "bumps" in body:
        b = body["bumps"]
        if not isinstance(b, list) or len(b) > 20:
            raise ValueError("bumps must be a list of at most 20 sale periods")
        rows = []
        for i, r in enumerate(b, 1):
            if not isinstance(r, dict):
                raise ValueError(f"Sale period {i} must be an object")
            extra = set(r) - {"name", "start", "end", "multiplier"}
            if extra:
                raise ValueError(f"Sale period {i}: unknown field {sorted(extra)[0]}")
            a, z = _day(r.get("start")), _day(r.get("end"))
            if a is None or z is None:
                raise ValueError(f"Sale period {i}: start and end must be dates like 2026-12-20")
            if z < a:
                raise ValueError(f"Sale period {i}: the end is before the start")
            if (z - a).days > 120:
                raise ValueError(f"Sale period {i}: at most 120 days long")
            m = _num(r.get("multiplier"))
            if m is None or not 0.1 <= m <= 10:
                raise ValueError(f"Sale period {i}: the multiplier must be between 0.1 and 10 (2 = twice the usual sales)")
            rows.append({"name": _name(r.get("name") or f"Sale {i}", f"Sale period {i} name"), "start": a.isoformat(),
                         "end": z.isoformat(), "multiplier": round(m, 2)})
        out["bumps"] = rows
    if "location_shares" in body:
        v = body["location_shares"]
        if not isinstance(v, dict) or len(v) > 100:
            raise ValueError("location_shares must be an object of at most 100 places")
        sh = {_name(n, "Place name"): _share(x, f"Share for {n}", 0, 1) for n, x in v.items()}
        if sh and sum(sh.values()) <= 0:
            raise ValueError("At least one place must have a share above 0")
        out["location_shares"] = sh
    now = out.get("now_days", body.get("now_days"))
    soon = out.get("soon_days", body.get("soon_days"))
    if now is not None and soon is not None and soon < now:
        raise ValueError("The order soon window must be at least the order now window")
    return out


def save_settings(root: Path, body: dict) -> dict:
    """Merge a (partial) body into outputs/reorder/settings.json; the old file is kept as .bak."""
    clean = validate_settings(body)
    p = _settings_path(root)
    cur = {}
    if p.is_file():
        try:
            cur = json.loads(p.read_text(encoding="utf-8")) or {}
        except ValueError:
            cur = {}
    merged = {**{k: v for k, v in cur.items() if k in DEFAULTS}, **clean}
    eff = {**DEFAULTS, **merged}
    if eff["soon_days"] < eff["now_days"]:
        raise ValueError("The order soon window must be at least the order now window")
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.is_file():
        p.with_name(p.name + ".bak").write_bytes(p.read_bytes())
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)
    return {"saved": sorted(clean), "file": SETTINGS_FILE, "settings": load_settings(root)}


# ------------------------------------------------------------------ the stock file, with places and suppliers

def read_stock_rows(path: Path) -> pd.DataFrame:
    """inputs/stock.csv row by row: key, sku, on_hand, incoming, incoming_date, lead_time_days, location, supplier.
    Same column names as stock.py (ALIASES) plus an optional location / warehouse and supplier column."""
    raw = pd.read_csv(path, dtype=str)
    raw = raw.rename(columns=lambda c: re.sub(r"[\s.-]+", "_", str(c).strip().lower()))
    out = pd.DataFrame(index=raw.index)
    for std, names in {**sk.ALIASES, "location": LOC_COLS, "supplier": SUP_COLS}.items():
        c = sk._pick(raw.columns, names)
        out[std] = raw[c] if c is not None else None
    if out.sku.isna().all():
        raise ValueError(f"{Path(path).name}: no sku column (columns seen: {list(raw.columns)[:12]})")
    if out.on_hand.isna().all():
        raise ValueError(f"{Path(path).name}: no on_hand column (columns seen: {list(raw.columns)[:12]})")
    out["sku"] = out.sku.fillna("").astype(str).str.strip()
    out["key"] = [_key(x) for x in out.sku]
    out = out[out.key.ne("") & out.key.ne("NAN")].copy()
    for c in ("on_hand", "incoming", "lead_time_days"):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    out["on_hand"] = out.on_hand.fillna(0)
    out["incoming"] = out.incoming.fillna(0)
    out["incoming_date"] = [_day(x) for x in out.incoming_date]
    for c in ("location", "supplier"):
        out[c] = out[c].fillna("").astype(str).str.strip()
    return out


def _stock_history(root: Path) -> dict[str, set]:
    """inputs/stock_history.csv (date, sku, on_hand): the days each item had nothing on hand."""
    p = Path(root) / HISTORY_FILE
    out: dict[str, set] = {}
    if not p.is_file():
        return out
    try:
        h = pd.read_csv(p, dtype=str)
    except (ValueError, OSError):
        return out
    h = h.rename(columns=lambda c: re.sub(r"[\s.-]+", "_", str(c).strip().lower()))
    s, o, d = sk._pick(h.columns, sk.ALIASES["sku"]), sk._pick(h.columns, sk.ALIASES["on_hand"]), sk._pick(h.columns, ("date", "day", "as_of"))
    if not (s and o and d):
        return out
    for sku, oh, dd in zip(h[s], h[o], h[d]):
        x, day = _num(oh), _day(dd)
        if x is not None and day is not None and x <= 0:
            out.setdefault(_key(sku), set()).add(day)
    return out


# ------------------------------------------------------------------ orders marked here

def _orders_path(root: Path) -> Path:
    return Path(root) / ORDERS_FILE


def load_orders(root: Path) -> list[dict]:
    """Every order marked here, with its latest status (the file is append-only: status changes are later lines)."""
    p = _orders_path(root)
    if not p.is_file():
        return []
    rows: dict[str, dict] = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or not r.get("id"):
            continue
        if r.get("event") == "status" and r["id"] in rows:
            rows[r["id"]].update({"status": r.get("status"), "status_at": r.get("at"), "status_by": r.get("by")})
        elif r.get("event", "ordered") == "ordered":
            rows[r["id"]] = {**r, "status": r.get("status", "open")}
    return list(rows.values())


def _append(root: Path, rec: dict) -> None:
    p = _orders_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def mark_ordered(root: Path, body: dict, by: str = "", today: date | None = None) -> dict:
    """Record a planned purchase or production run (nothing is sent anywhere). It counts as incoming in the plan until
    it is marked received or cancelled, or (with a stock file) the stock file is saved on or after the day it was due."""
    if not isinstance(body, dict):
        raise ValueError("body must be an object")
    extra = set(body) - {"item", "qty", "expected_date", "unit_cost", "supplier", "note"}
    if extra:
        raise ValueError(f"unknown field {sorted(extra)[0]}")
    k = _key(_name(body.get("item"), "Item", 80))
    today = today or date.today()
    pl = plan(root, today=today, cash=None, detail=False)
    it = next((x for x in pl.get("items", []) if x["key"] == k), None)
    if it is None:
        raise ValueError(f"{body.get('item')} is not in the stock plan")
    qty = _num(body.get("qty"))
    if qty is None or qty <= 0 or qty > 10_000_000 or qty != int(qty):
        raise ValueError("Quantity must be a whole number above 0")
    exp = _day(body.get("expected_date")) if body.get("expected_date") not in (None, "") else _day(it["lands_if_today"])
    if exp is None:
        raise ValueError("Expected date must be a date like 2026-12-20")
    if exp < today - timedelta(days=1) or exp > today + timedelta(days=730):
        raise ValueError("Expected date must be from today to two years ahead")
    cost = _money(body.get("unit_cost"), "Unit cost") if body.get("unit_cost") not in (None, "") else it.get("unit_cost")
    rec = {"event": "ordered", "id": uuid.uuid4().hex[:12], "at": datetime.now().isoformat(timespec="seconds"),
           "by": str(by or "")[:120], "item": k, "name": it["name"], "kind": it["kind"], "qty": int(qty),
           "expected_date": exp.isoformat(), "unit_cost": cost,
           "supplier": (_name(body["supplier"], "Supplier") if body.get("supplier") else it.get("supplier") or ""),
           "note": re.sub(r"\s+", " ", str(body.get("note") or "")).strip()[:200], "status": "open"}
    _append(root, rec)
    return {"saved": rec, "file": ORDERS_FILE, "note": "Recorded here only. No order was sent to anyone."}


def set_order_status(root: Path, body: dict, by: str = "") -> dict:
    if not isinstance(body, dict):
        raise ValueError("body must be an object")
    oid, st = str(body.get("id") or ""), str(body.get("status") or "")
    if st not in ("received", "cancelled", "open"):
        raise ValueError("status must be received, cancelled or open")
    if not any(o["id"] == oid for o in load_orders(root)):
        raise ValueError("no marked order with that id")
    _append(root, {"event": "status", "id": oid, "status": st, "at": datetime.now().isoformat(timespec="seconds"),
                   "by": str(by or "")[:120]})
    return {"id": oid, "status": st}


# ------------------------------------------------------------------ the demand curve from today

class Curve:
    """Units the forecast says sell per day from today (bumps included), with C(0, t) and its inverse."""

    def __init__(self, daily: list[float]):
        self.daily = [max(0.0, float(x)) for x in daily]
        c = [0.0]
        for x in self.daily:
            c.append(c[-1] + x)
        self.c = c
        self.tail = self.daily[-1] if self.daily else 0.0

    def cum(self, t: float) -> float:
        if t <= 0:
            return 0.0
        n = len(self.daily)
        if t >= n:
            return self.c[-1] + self.tail * (t - n)
        i = int(t)
        return self.c[i] + (t - i) * self.daily[i]

    def between(self, a: float, b: float) -> float:
        return self.cum(b) - self.cum(a)

    def inv(self, x: float) -> float | None:
        """The first day t with C(0, t) >= x; None when it is beyond the horizon."""
        if x <= 0:
            return 0.0
        if x > self.c[-1]:
            return None
        i = bisect.bisect_left(self.c, x) - 1
        step = self.c[i + 1] - self.c[i]
        return i + ((x - self.c[i]) / step if step > 0 else 0.0)


def _bump_mult(bumps: list[dict], d: date) -> float:
    m = 1.0
    for b in bumps or []:
        a, z, x = _day(b.get("start")), _day(b.get("end")), _num(b.get("multiplier"))
        if a and z and x is not None and a <= d <= z:
            m = x if m == 1.0 else max(m, x)
    return m


# ------------------------------------------------------------------ the brand's data

def _load(root: Path, days: int):
    con = sk._ro(root)
    try:
        lines = sk.load_lines(root, con)
    finally:
        if con is not None:
            con.close()
    last = lines.order_date.max() if len(lines) else None
    data_end = pd.Timestamp(last).date() if last is not None and pd.notna(last) else None
    rates = sk.sell_rates(lines, data_end + timedelta(days=1), days) if data_end else pd.DataFrame(
        columns=["product_name", "product_group", "product_type", "last_sold", "units", "revenue", "rate_per_day", "avg_price"])
    rates = rates.copy()
    rates.index = [_key(x) for x in rates.index]
    return lines, rates, data_end


def _daily_units(lines: pd.DataFrame) -> dict[str, dict[date, float]]:
    """{item key: {day: units}} from order lines (returns left out)."""
    out: dict[str, dict[date, float]] = {}
    if lines.empty:
        return out
    x = lines[~lines.returned]
    g = x.groupby([_keys(x.sku), x.order_date]).quantity.sum()
    for (k, d), q in g.items():
        out.setdefault(k, {})[d.date()] = float(q)
    return out


def _keys(s: pd.Series) -> pd.Series:
    """s.map(_key), worked out once per distinct value (a large store has a million lines and a few hundred SKUs)."""
    return s.map({v: _key(v) for v in s.unique()})


def _series(by_day: dict[date, float], start: date, end: date, missing: set) -> list[float | None]:
    n = (end - start).days + 1
    return [None if (start + timedelta(days=i)) in missing else by_day.get(start + timedelta(days=i), 0.0) for i in range(n)]


def _costing(root: Path, fs: dict | None):
    from core.engine import founder as fe
    try:
        c = fe.Costing.load(Path(root), fs)
    except Exception:
        return None
    return c if c.bom else None


def _purchases(fs: dict | None, costing) -> tuple[list[tuple[date | None, str, float]], list[dict]]:
    """Parts bought, from founder.yaml stock purchases: [(date, part key, pieces)]."""
    out, shown = [], []
    if not fs or costing is None:
        return out, shown
    for p in ((fs.get("inventory") or {}).get("purchases") or []):
        if not isinstance(p, dict):
            continue
        d = _day(p.get("date"))
        parts: dict[str, float] = {}
        kits = _num(p.get("units_kits"))
        if kits:
            for c, q in costing.kit.items():
                parts[c] = parts.get(c, 0.0) + kits * q
        comps = p.get("components") if isinstance(p.get("components"), dict) else {}
        for c, q in comps.items():
            if _num(q):
                parts[str(c)] = parts.get(str(c), 0.0) + float(q)
        if not parts:
            continue
        shown.append({"date": _iso(d), "item": str(p.get("item") or ""), "kits": kits})
        out += [(d, _key(c), q) for c, q in parts.items()]
    return out, shown


def _founder_cash(root: Path) -> dict:
    try:
        from core.console import founder_routes
        from core.engine import founder as engine
        # cash is a balance as of the report's end day, the same whatever day it starts: ask for that one day, not
        # every day since the first order (that report carries every order: ~1 GB held on a 428k-order store)
        end = engine.data_end(Path(root)).isoformat()
        rep = founder_routes.build_report(Path(root), end, end)
    except Exception as e:
        return {"balance": None, "why": f"The founder report could not be read ({type(e).__name__})."}
    h = rep.get("headline") if isinstance(rep, dict) else None
    if not rep.get("enabled", True) or not isinstance(h, dict) or _num(h.get("cash")) is None:
        return {"balance": None, "why": rep.get("why") or "The founder report has no cash figure yet."}
    return {"balance": float(h["cash"]), "as_of": rep.get("as_of"), "basis": "estimate",
            "source": "Founder > Balance sheet: cash worked out from the cash flow (orders, courier payouts, Meta, "
                      "stock, loans, GST), not read from a bank statement"}


def _calendar(root: Path, today: date, bumps: list[dict]) -> list[dict]:
    """Upcoming events from inputs/sales_calendar.csv and your sale periods, and the multiplier set for each."""
    out = [{"name": b["name"], "start": b["start"], "end": b["end"], "multiplier": b["multiplier"], "source": "your settings"}
           for b in bumps or [] if (_day(b.get("end")) or today) >= today]
    have = {str(b["name"]).lower() for b in bumps or []}
    p = Path(root) / "inputs" / "sales_calendar.csv"
    if p.is_file():
        try:
            cal = pd.read_csv(p, dtype=str).fillna("")
        except (ValueError, OSError):
            cal = pd.DataFrame()
        for r in cal.to_dict("records"):
            a, z = _day(r.get("start_date")), _day(r.get("end_date") or r.get("start_date"))
            if a is None or z is None or z < today or z > today + timedelta(days=365):
                continue
            if str(r.get("status", "")).lower() in ("rejected", "cancelled"):
                continue
            nm = str(r.get("event_name") or "Event").strip()[:60]
            if nm.lower() in have:
                continue
            out.append({"name": nm, "start": a.isoformat(), "end": z.isoformat(), "multiplier": None,
                        "source": "your sales calendar (inputs/sales_calendar.csv)",
                        "say": "No multiplier set, so the plan does not plan for it. Add it in Settings with how much "
                               "more you expect to sell (2 = twice as much)."})
    return sorted(out, key=lambda e: e["start"])


# ------------------------------------------------------------------ one item's plan

def _lead(key: str, supplier: str, s: dict, file_lead: float | None) -> tuple[int, str, str]:
    it = (s.get("items") or {}).get(key) or {}
    sup = (s.get("suppliers") or {}).get(supplier or it.get("supplier") or "") or {}
    if file_lead and file_lead > 0:
        return int(math.ceil(file_lead)), "fact", "lead_time_days in your stock file"
    if it.get("lead_time_days"):
        return int(it["lead_time_days"]), "owner", "your setting for this item"
    if sup.get("lead_time_days"):
        return int(sup["lead_time_days"]), "owner", f"your setting for supplier {supplier or it.get('supplier')}"
    if s.get("default_lead_time_days"):
        return int(s["default_lead_time_days"]), "owner", "your default lead time"
    return STATED_LEAD_DAYS, "assumed", f"assumed {STATED_LEAD_DAYS} days: no lead time given (set it in Settings)"


def _pack(key: str, supplier: str, s: dict) -> tuple[int, int, str]:
    it = (s.get("items") or {}).get(key) or {}
    sup = (s.get("suppliers") or {}).get(supplier or it.get("supplier") or "") or {}
    moq = it.get("moq", sup.get("moq", s.get("default_moq") or 0)) or 0
    case = it.get("case_pack", sup.get("case_pack", s.get("default_case_pack") or 1)) or 1
    where = "your item setting" if ("moq" in it or "case_pack" in it) else (
        "your supplier setting" if ("moq" in sup or "case_pack" in sup) else "your defaults")
    return int(moq), max(1, int(case)), where


def round_qty(raw: float, moq: int, case: int) -> int:
    """Up to the minimum order, then up to a whole case pack or batch. 0 when nothing is needed."""
    if raw is None or raw <= 1e-9:
        return 0
    q = max(int(math.ceil(raw - 1e-9)), int(moq or 0))
    case = max(1, int(case or 1))
    return int(math.ceil(q / case) * case)


def _z(service: float) -> float:
    return NormalDist().inv_cdf(min(0.999, max(0.5, float(service))))


def _plan_item(it: dict, s: dict, today: date, tax_fn, end: date | None) -> dict:
    L, lead_basis, lead_where = _lead(it["key"], it.get("supplier", ""), s, it.get("file_lead"))
    T = int(s["target_cover_days"])
    moq, case, pack_where = _pack(it["key"], it.get("supplier", ""), s)
    f: Forecast | None = it.get("forecast")
    dead = bool(it.get("dead"))
    bumps = s.get("bumps") or []
    if f is not None and not dead and end is not None:
        base = f.daily(today, HORIZON)
        daily = [x * _bump_mult(bumps, today + timedelta(days=i)) for i, x in enumerate(base)]
    else:
        base = daily = [0.0] * HORIZON
    cv = Curve(daily)
    rate = sum(daily[:28]) / 28
    info = (f.info if f is not None else {}) or {}
    sigma = info.get("sigma")
    if sigma is not None and not info.get("new"):
        ss = _z(s["service_level"]) * sigma * math.sqrt(L)
        ss_basis = (f"{s['service_level']:.0%} service level: {_z(s['service_level']):.2f} x daily swing {sigma:.2f} "
                    f"x square root of {L} days lead time")
    else:
        ss = float(s["safety_days"]) * rate
        ss_basis = f"{s['safety_days']} safety days x the forecast (too little history to measure the swing)"
    out = {k: it.get(k) for k in ("key", "name", "kind", "action", "supplier", "on_hand_basis", "units_sold", "cost_basis",
                                  "pieces_per_kit", "product_type", "last_sold")}
    out.update({"lead_time_days": L, "lead_basis": lead_basis, "lead_source": lead_where, "target_cover_days": T,
                "moq": moq, "case_pack": case, "pack_source": pack_where, "rate_per_day": _r(rate, 3),
                "rate_basis": "the forecast's average units a day over the next 4 weeks" + (
                    " (sale periods included)" if any(_bump_mult(bumps, today + timedelta(days=i)) != 1 for i in range(28)) else ""),
                "unit_cost": _r(it.get("unit_cost")), "margin_per_unit": _r(it.get("margin_per_unit")),
                "lands_if_today": _iso(today + timedelta(days=L)), "safety_stock": _r(ss, 1), "safety_basis": ss_basis,
                "safety_days_equiv": _r(ss / rate, 1) if rate > 0 else None,
                "now_rate": info.get("now_rate"), "then_rate": info.get("then_rate"), "trend_pct": info.get("trend_pct"),
                "arrow": info.get("arrow"), "confidence": "low" if dead else info.get("confidence", "low"),
                "reason": (f"No sale in {s['dead_days']}+ days, so no sales are planned." if dead else info.get("reason", "")),
                "history_days": info.get("history_days", 0), "missing_days": info.get("missing_days", 0),
                "weekday_index": info.get("weekday_index"), "trend_capped": info.get("trend_capped", False),
                "backtest": it.get("backtest")})
    on_hand = it.get("on_hand")
    arr, late = [], 0.0
    for d, q, what in it.get("arrivals") or []:
        if q <= 0:
            continue
        off = (d - today).days if d is not None else L
        if d is not None and off < 0:
            late += q
        arr.append((max(0, off), float(q), what, d))
    arr.sort(key=lambda x: x[0])
    incoming = sum(a[1] for a in arr)
    out.update({"on_hand": _r(on_hand, 1), "incoming": _r(incoming, 1), "incoming_late": _r(late, 1),
                "incoming_next": _iso(today + timedelta(days=arr[0][0])) if arr else None,
                "incoming_parts": [{"qty": _r(a[1], 1), "date": _iso(today + timedelta(days=a[0])), "what": a[2],
                                    "date_given": a[3] is not None} for a in arr]})
    empty = {"cover_days": None, "runs_out": None, "back_in": None, "order_by": None, "days_to_order": None,
             "order_day": None, "qty_raw": 0, "qty": 0, "kits_equivalent": None, "lands_if_ordered_by": None,
             "cost": 0.0, "gst": 0.0, "cash": 0.0, "position_cover_days": None, "reorder_point": _r(cv.cum(L) + ss, 1),
             "weeks": []}
    if on_hand is None:
        out.update({**empty, "status": "unknown", "position": None, "cost": None, "gst": None, "cash": None})
        out["status_label"] = STATUS_LABEL["unknown"]
        return out
    on_hand = max(0.0, float(on_hand))
    pos = on_hand + incoming
    out["position"] = _r(pos, 1)
    if rate <= 0 and cv.c[-1] <= 0:
        st = "no_sales" if on_hand > 0 else "idle"
        out.update({**empty, "status": st, "status_label": STATUS_LABEL[st]})
        return out
    out["reorder_point"] = _r(cv.cum(L) + ss, 1)
    avail, run, back = on_hand, None, None
    for off, q, _, _ in arr:
        t = cv.inv(avail)
        if t is not None and t < off:
            run, back = t, off
            break
        avail += q
    if run is None:
        run = cv.inv(avail)
    out["cover_days"] = _r(run, 1) if run is not None else None
    out["runs_out"] = _iso(today + timedelta(days=int(run))) if run is not None else None
    out["back_in"] = _iso(today + timedelta(days=back)) if back is not None else None
    t_pos = cv.inv(pos)
    t_ss = cv.inv(max(0.0, pos - ss))
    tstar = (t_ss - L) if t_ss is not None else None
    out["position_cover_days"] = _r(t_pos, 1) if t_pos is not None else None
    out["order_by"] = _iso(today + timedelta(days=math.floor(tstar))) if tstar is not None else None
    out["days_to_order"] = int(math.floor(tstar)) if tstar is not None else None
    if on_hand <= 0:
        st = "sold_out"
    elif tstar is not None and tstar <= s["now_days"]:
        st = "order_now"
    elif tstar is not None and tstar <= s["soon_days"]:
        st = "order_soon"
    elif t_pos is None or t_pos > s["slow_cover_days"]:
        st = "slow"
    else:
        st = "fine"
    out["status"], out["status_label"] = st, STATUS_LABEL[st]
    t0 = max(0.0, tstar) if tstar is not None else None
    raw = (cv.cum(t0 + L + T) + ss - pos) if t0 is not None else 0.0
    q = round_qty(raw, moq, case)
    out.update({"order_day": _iso(today + timedelta(days=int(t0))) if t0 is not None else None, "qty_raw": _r(max(0.0, raw), 1),
                "qty": q, "kits_equivalent": _r(q / it["pieces_per_kit"], 1) if it.get("pieces_per_kit") else None,
                "lands_if_ordered_by": _iso(today + timedelta(days=int(t0) + L)) if t0 is not None else None})
    if it.get("unit_cost") is not None:
        cost = q * float(it["unit_cost"])
        g, cash = tax_fn(cost)
        out.update({"cost": _r(cost), "gst": _r(g), "cash": _r(cash)})
    else:
        out.update({"cost": None, "gst": None, "cash": None})
    out["weeks"] = production_weeks(cv, on_hand, arr, ss, L, T, moq, case, today, int(s["plan_weeks"]))
    return out


def production_weeks(cv: Curve, on_hand: float, arrivals: list, ss: float, lead: int, target: int, moq: int, case: int,
                     today: date, weeks: int) -> list[dict]:
    """Week by week: forecast sales, stock at the end of the week, and the batch that must land that week (start it,
    or order it, lead time days before) so the stock never ends a week under the safety stock."""
    out, stock = [], float(on_hand)
    for w in range(weeks):
        a, b = 7 * w, 7 * (w + 1)
        demand = cv.between(a, b)
        stock += sum(q for off, q, *_ in arrivals if a <= off < b)
        make = 0
        if stock - demand < ss:
            make = round_qty(cv.between(a, b + target) + ss - stock, moq, case)
        stock = stock + make - demand
        start = today + timedelta(days=a)
        out.append({"week": start.isoformat(), "demand": _r(demand, 1), "make": make,
                    "start_by": (start - timedelta(days=lead)).isoformat() if make else None,
                    "late": bool(make and a < lead), "stock_end": _r(stock, 1)})
    return out


# ------------------------------------------------------------------ places and transfers

def _locations(rows: pd.DataFrame | None, items: dict[str, dict], s: dict, unit_cost: dict) -> dict | None:
    if rows is None or rows.empty or not rows.location.ne("").any():
        return None
    names = sorted(x for x in rows.location.unique() if x)
    shares_set = {k: float(v) for k, v in (s.get("location_shares") or {}).items()}
    table, transfers = [], []
    for key, g in rows[rows.location.ne("")].groupby("key"):
        it = items.get(key)
        if it is None:
            continue
        locs = g.groupby("location").agg(on_hand=("on_hand", "sum"), incoming=("incoming", "sum"))
        given = all(lo in shares_set for lo in locs.index) and sum(shares_set.get(lo, 0) for lo in locs.index) > 0
        share = ({lo: shares_set[lo] / sum(shares_set[x] for x in locs.index) for lo in locs.index} if given
                 else {lo: 1 / len(locs) for lo in locs.index})
        r = float(it.get("rate_per_day") or 0)
        line = it["lead_time_days"] + (it.get("safety_days_equiv") or 0)
        rec = []
        for lo, v in locs.iterrows():
            rl = r * share[lo]
            cov = (v.on_hand / rl) if rl > 0 else None
            rec.append({"key": key, "name": it["name"], "location": lo, "on_hand": _r(v.on_hand, 1), "incoming": _r(v.incoming, 1),
                        "share": _r(share[lo], 3), "share_basis": "your setting" if given else "equal split (assumed)",
                        "rate_per_day": _r(rl, 3), "cover_days": _r(cov, 1) if cov is not None else None,
                        "low": bool(rl > 0 and cov is not None and cov < line),
                        "value": _r(v.on_hand * unit_cost[key], 0) if unit_cost.get(key) is not None else None})
        table += rec
        if len(rec) < 2 or r <= 0:
            continue
        work = {x["location"]: float(x["on_hand"]) for x in rec}
        rates = {x["location"]: float(x["rate_per_day"] or 0) for x in rec}
        for lo in sorted((x for x in rec if x["low"]), key=lambda x: x["cover_days"] or 0):
            to, best = lo["location"], None
            for d in rec:
                fr = d["location"]
                if fr == to or d["low"] or work[fr] <= 0:
                    continue
                rl, rd, ol, od = rates[to], rates[fr], work[to], work[fr]
                if rd > 0:
                    x = (od * rl - ol * rd) / (rl + rd)
                    after = (od - math.floor(x)) / rd
                    if after < line:
                        continue
                else:
                    x, after = min(od, rl * (line + it["target_cover_days"]) - ol), None
                x = math.floor(x)
                if x >= 1 and (best is None or x > best[1]):
                    best = (fr, x, after)
            if best:
                fr, x, after = best
                work[fr] -= x
                work[to] += x
                transfers.append({"key": key, "name": it["name"], "from": fr, "to": to, "qty": int(x),
                                  "to_cover_after": _r(work[to] / rates[to], 1) if rates[to] else None,
                                  "from_cover_after": _r(after, 1) if after is not None else None,
                                  "why": f"{to} has under {line:.0f} days of cover (lead time + safety stock); {fr} has spare."})
    summary = []
    raw = rows[rows.location.ne("")]
    for lo in names:
        x = raw[raw.location == lo]
        val = sum(float(v) * unit_cost[k] for k, v in zip(x.key, x.on_hand) if unit_cost.get(k) is not None)
        summary.append({"location": lo, "items": int(x.key.nunique()), "units": _r(float(x.on_hand.sum()), 1), "value": _r(val, 0),
                        "low": sum(1 for t in table if t["location"] == lo and t["low"])})
    return {"names": names, "summary": summary, "rows": table, "transfers": transfers,
            "shares_note": ("Each place's share of sales comes from your Settings." if shares_set else
                            "Your orders do not say which place shipped them, so each place is given an equal share of an "
                            "item's sales. Set the real split in Settings (share of sales per place).")}


# ------------------------------------------------------------------ the plan

def _empty(why: str = "", src: dict | None = None) -> dict:
    return {"configured": False, "route": (src or {}).get("route"), "file": (src or {}).get("file", "inputs/stock.csv"),
            "empty": {"title": "No stock count yet",
                      "say": why or "Connect your stock and this screen tells you what to buy or make, how much, by when, "
                                    "and what it costs.",
                      "how": ["Keep a file: inputs/stock.csv with sku and on_hand. Add incoming, incoming_date, "
                              "lead_time_days, location and supplier columns if you have them.",
                              "Or read it from your store (Shopify or WooCommerce), or a shared Google Sheet, from Sources.",
                              "Founder mode with a bill of materials: add units_kits to each stock purchase in "
                              "founder.yaml and the parts left are worked out for you."],
                      "link": "#sources/add/stock"}}


def plan(root: Path, today: date | None = None, cash=AUTO, detail: bool = True) -> dict:
    """The stock and reorder plan. cash: "auto" (Founder cash), None (skip), or {balance, basis, source}.
    detail=False skips the charts (used by mark_ordered and the CSV)."""
    root = Path(root)
    today = today or date.today()
    s = load_settings(root)
    fs = _founder_settings(root)
    src = sk.source(root)
    has_file = src["route"] != "none" and src["path"].is_file()
    costing = _costing(root, fs)
    buys, purchases_shown = _purchases(fs, costing)
    if not has_file and not buys:
        why = ""
        if src["route"] != "none" and not src["path"].is_file():
            why = f"The stock source is set ({src['route']}) but {src['file']} is not there yet."
        elif costing is not None and fs:
            why = ("You have a bill of materials, but no stock file and no units on your stock purchases in founder.yaml "
                   "(add units_kits to each purchase), so the parts left cannot be worked out.")
        return _empty(why, src)

    needs: list[str] = []
    warnings: list[str] = []
    lines, rates, data_end = _load(root, int(s["sell_rate_days"]))
    if data_end is None:
        needs.append("No orders found (inputs/order_lines.csv or the warehouse), so there is no forecast. Land your orders first.")
    elif (today - data_end).days > 3:
        warnings.append(f"Orders end on {data_end.isoformat()}, {(today - data_end).days} days ago, so the forecast starts "
                        "from there. Sync the store for fresher numbers.")
    costs = {_key(k): v for k, v in sk.unit_costs(root, today).items()}
    tax = None
    gst_rate, incl_price = None, False
    if fs:
        from core.engine import founder as fe
        tax = fe.Tax(fs)
        gst_rate, incl_price = tax.rate, bool(tax.incl and tax.registered)

    def tax_fn(cost: float) -> tuple[float, float]:
        if tax is None:
            return 0.0, cost
        from core.engine import founder as fe
        _, g, c = fe._purchase({"amount": cost}, tax, False)
        return g, c

    st_items = s.get("items") or {}
    comp_keys = {_key(b["component"]): b for b in (costing.bom if costing else [])}
    cap = float(s["max_trend_per_month"])

    # ---- the stock file and orders marked here
    rows = read_stock_rows(src["path"]) if has_file else None
    file_mtime = datetime.fromtimestamp(src["path"].stat().st_mtime) if has_file else None
    file_keys = set(rows.key) if rows is not None else set()
    open_orders, marked = [], {}
    for o in load_orders(root):
        if o.get("status") != "open":
            continue
        exp = _day(o.get("expected_date"))
        if has_file and exp is not None and file_mtime.date() >= exp and o.get("item") in file_keys:
            o = {**o, "counted": False, "why": "Your stock file was saved on or after the day it was due, so it is taken "
                                               "as already in the file. Mark it received or cancelled."}
        else:
            o = {**o, "counted": True, "why": "Counted as incoming until you mark it received or cancelled."}
            marked.setdefault(o["item"], []).append((exp, float(o.get("qty") or 0), "marked as ordered here"))
        open_orders.append(o)

    # ---- sales by day, sold-out days, part use
    daily = _daily_units(lines)
    hist_out = _stock_history(root)
    recovered = bool(((fs or {}).get("returns") or {}).get("rto_product_recovered", True))
    part_daily: dict[str, dict[date, float]] = {}
    recipe_of: dict[str, list] = {}
    if costing is not None:
        names = lines.assign(k=_keys(lines.sku)).groupby("k").product_name.last().to_dict() if len(lines) else {}
        for k, name in names.items():
            m = costing.match(name)
            if m and costing.products[m]["components"]:
                recipe_of[k] = costing.products[m]["components"]
                for d, q in daily.get(k, {}).items():
                    for c, n in recipe_of[k]:
                        part_daily.setdefault(_key(c), {})
                        part_daily[_key(c)][d] = part_daily[_key(c)].get(d, 0.0) + q * n
    # estimated part levels day by day (no stock file for that part): bought so far minus used so far
    est_level: dict[str, dict] = {}
    if costing is not None and buys and data_end:
        used_by_day: dict[str, dict[date, float]] = {}
        x = lines if not recovered else lines[~lines.returned]
        if len(x):
            g = x.groupby([_keys(x.sku), x.order_date]).quantity.sum()
            for (k, ts), q in g.items():
                d = ts.date()
                for c, n in recipe_of.get(k, []):
                    used_by_day.setdefault(_key(c), {})
                    used_by_day[_key(c)][d] = used_by_day[_key(c)].get(d, 0.0) + q * n
        starts = [d for d, _, _ in buys if d] + ([lines.order_date.min().date()] if len(lines) else [])
        first = min(starts) if starts else data_end
        for ck in comp_keys:
            if ck in file_keys:
                continue
            got = [(d, q) for d, k, q in buys if k == ck]
            if not got:
                continue
            lvl, out_days, cur, d = {}, set(), 0.0, first
            while d <= data_end:
                cur += sum(q for bd, q in got if (bd or first) == d)
                if cur <= 1e-9:
                    out_days.add(d)
                cur -= used_by_day.get(ck, {}).get(d, 0.0)
                lvl[d] = cur
                d += timedelta(days=1)
            bought_now = sum(q for bd, q in got if (bd or first) <= today)
            used_all = sum(used_by_day.get(ck, {}).values())
            est_level[ck] = {"out_days": out_days, "bought": bought_now, "used": used_all,
                             "future": [(bd, q) for bd, q in got if bd and bd > today]}
    # a product whose recipe parts were out on a day could not sell that day
    prod_out: dict[str, set] = {}
    for k, comps in recipe_of.items():
        for c, _ in comps:
            prod_out.setdefault(k, set()).update(est_level.get(_key(c), {}).get("out_days", set()))

    def price_ex(k: str) -> float | None:
        if k not in rates.index:
            return None
        p = _num(rates.loc[k, "avg_price"])
        if p is None:
            return None
        return p / (1 + gst_rate) if incl_price and gst_rate else p

    def sku_cost(k: str, name: str) -> tuple[float | None, str]:
        if (st_items.get(k) or {}).get("unit_cost") is not None:
            return float(st_items[k]["unit_cost"]), "your setting"
        if costs.get(k) is not None:
            return float(costs[k]), "inputs/sku_cogs.csv (before GST)"
        if costing is not None:
            m = costing.match(name)
            if m and costing.products[m]["components"] and not costing.products[m]["unknown"]:
                return float(costing.products[m]["unit"]), "bill of materials cost of its recipe (before GST)"
        return None, "missing"

    base: dict[str, dict] = {}
    if rows is not None:
        for k, x in rows.groupby("key"):
            if k in comp_keys:
                continue   # a part counted in the stock file: planned with the parts below
            name = str(rates.loc[k, "product_name"]) if k in rates.index and str(rates.loc[k, "product_name"]) else str(x.sku.iloc[0])
            sup = (st_items.get(k) or {}).get("supplier") or next((v for v in x.supplier if v), "")
            arrivals = [(d, float(q), "incoming in your stock file") for d, q in zip(x.incoming_date, x.incoming) if q and q > 0]
            arrivals += marked.get(k, [])
            cst, cb = sku_cost(k, name)
            pe = price_ex(k)
            base[k] = {"key": k, "name": name, "kind": "product", "action": "make" if k in recipe_of else "buy",
                       "supplier": sup, "on_hand": float(x.on_hand.sum()), "on_hand_basis": f"your stock file ({src['file']})",
                       "arrivals": arrivals, "units_sold": _r(rates.loc[k, "units"], 1) if k in rates.index else 0.0,
                       "product_type": str(rates.loc[k, "product_type"]) if k in rates.index else "",
                       "file_lead": _num(x.lead_time_days.max()), "unit_cost": cst, "cost_basis": cb,
                       "margin_per_unit": (pe - cst) if (pe is not None and cst is not None) else None}
        untracked = [k for k in rates.index if k not in base and k not in comp_keys and float(rates.loc[k, "units"]) > 0]
        if untracked:
            needs.append(f"{len(untracked)} products sold in the last {s['sell_rate_days']} days are not in your stock file: "
                         f"add them to {src['file']} ({', '.join(untracked[:5])}{'...' if len(untracked) > 5 else ''}).")

    comp_info = None
    if costing is not None:
        margin_num: dict[str, float] = {}
        margin_den: dict[str, float] = {}
        units_c: dict[str, float] = {}
        for k, comps in recipe_of.items():
            if k not in rates.index:
                continue
            r, pe, pc = float(rates.loc[k, "rate_per_day"]), price_ex(k), sum(costing.unit_cost.get(c, 0.0) * n for c, n in comps)
            for c, n in comps:
                ck = _key(c)
                units_c[ck] = units_c.get(ck, 0.0) + float(rates.loc[k, "units"]) * n
                if pe is not None and r > 0:
                    margin_num[ck] = margin_num.get(ck, 0.0) + r * (pe - pc)
                    margin_den[ck] = margin_den.get(ck, 0.0) + r * n
        n_est = 0
        for ck, b in comp_keys.items():
            name = b["component"]
            x = rows[rows.key == ck] if rows is not None else None
            arrivals, sup, flead = [], "", None
            if x is not None and len(x):
                oh, basis = float(x.on_hand.sum()), f"your stock file ({src['file']})"
                arrivals += [(d, float(q), "incoming in your stock file") for d, q in zip(x.incoming_date, x.incoming) if q and q > 0]
                sup = next((v for v in x.supplier if v), "")
                flead = _num(x.lead_time_days.max())
            elif ck in est_level:
                e = est_level[ck]
                oh = e["bought"] - e["used"]
                basis = ("estimate: bought (founder.yaml stock purchases x pieces per kit) minus used by orders since launch"
                         + (", returns put back" if recovered else ""))
                n_est += 1
                if oh < 0:
                    warnings.append(f"{name}: orders used {e['used']:,.0f} but purchases add up to only {e['bought']:,.0f}. "
                                    "Check the units and dates on your stock purchases in founder.yaml.")
                    oh = 0.0
                arrivals += [(d, q, "stock purchase in founder.yaml dated later") for d, q in e["future"]]
            else:
                oh, basis = None, "missing"
            arrivals += marked.get(ck, [])
            sup = (st_items.get(ck) or {}).get("supplier") or sup
            uc = (st_items.get(ck) or {}).get("unit_cost")
            cb = "your setting" if uc is not None else "inputs/bom.csv (before GST)"
            uc = float(uc) if uc is not None else (float(b["unit_cost"]) if b["unit_cost"] else None)
            if uc is None:
                cb = "missing"
            base[ck] = {"key": ck, "name": name, "kind": "part", "action": "buy", "supplier": sup, "on_hand": oh,
                        "on_hand_basis": basis, "arrivals": arrivals, "units_sold": _r(units_c.get(ck, 0.0), 1),
                        "product_type": "", "file_lead": flead, "unit_cost": uc, "cost_basis": cb,
                        "pieces_per_kit": b["pieces_per_kit"] or None,
                        "margin_per_unit": (margin_num[ck] / margin_den[ck]) if margin_den.get(ck) else None}
            if oh is None:
                needs.append(f"No count for the part {name}: add it to {src['file']} (sku {name}) or put units_kits on your "
                             "stock purchases in founder.yaml.")
        comp_info = {"n_estimated": n_est, "kit_cost": _r(costing.kit_cost), "pieces_per_kit": dict(costing.kit)}

    if not base:
        return _empty("The stock file has no rows.", src)

    # Finished kits on hand already hold their parts: the next kit sales come from them, not from loose parts.
    # Only for products made of two or more parts (a single-part listing is the part itself, sold on its own).
    for k, it in list(base.items()):
        comps = recipe_of.get(k) or []
        if it["kind"] != "product" or len(comps) < 2 or not (it.get("on_hand") or 0) > 0:
            continue
        built = float(it["on_hand"])
        for c, n in comps:
            part = base.get(_key(c))
            if part is not None and part["kind"] == "part":
                part["arrivals"] = list(part.get("arrivals") or []) + [
                    (today, built * float(n), f"already built into {built:,.0f} finished {it['name']} on hand")]

    # ---- forecasts
    def series_for(k: str, it: dict) -> tuple[list | None, date | None]:
        src_days = part_daily.get(k) if it["kind"] == "part" else daily.get(k)
        if not src_days or data_end is None:
            return None, None
        start = min(src_days)
        miss = set(hist_out.get(k, set()))
        if it["kind"] == "part":
            miss |= est_level.get(k, {}).get("out_days", set())
        else:
            miss |= prod_out.get(k, set())
            if (it.get("on_hand") or 0) <= 0 and it.get("on_hand") is not None:
                last = max(d for d, q in src_days.items() if q > 0)
                miss |= {last + timedelta(days=i) for i in range(1, (data_end - last).days + 1)}
        return _series(src_days, start, data_end, miss), start

    sers: dict[str, list] = {}
    for k, it in base.items():
        y, start = series_for(k, it)
        if y is None:
            continue
        sers[k] = y
        last_sale = max((d for d, q in (part_daily.get(k) if it["kind"] == "part" else daily.get(k)).items() if q > 0), default=None)
        it["last_sold"] = _iso(last_sale)
        sold_out = it.get("on_hand") is not None and it["on_hand"] <= 0   # no sale because there was nothing to sell
        it["dead"] = bool(not sold_out and (last_sale is None or (data_end - last_sale).days >= int(s["dead_days"])))
    cat_rates: dict[str, list] = {}
    for k, y in sers.items():
        it = base[k]
        if it["kind"] == "product" and it.get("product_type") and not it["dead"]:
            f = forecast_series(y, data_end, cap=cap, new_days=int(s["new_item_days"]))
            if not f.info["new"]:
                cat_rates.setdefault(it["product_type"], []).append(f.level)
    errs = []
    for k, it in base.items():
        y = sers.get(k)
        if y is None:   # never sold
            it["forecast"], it["dead"], it["backtest"] = None, True, None
            continue
        cat = cat_rates.get(it.get("product_type") or "")
        cat_rate = (sum(cat) / len(cat)) if cat else None
        it["forecast"] = forecast_series(y, data_end, cap=cap, category_rate=cat_rate, new_days=int(s["new_item_days"]))
        bt = backtest(y, data_end, cap=cap) if not it["dead"] else None
        it["backtest"] = bt
        if bt:
            errs.append((abs(bt["forecast"] - bt["actual"]), bt["actual"], bt["daily_abs_error"]))

    planned = {k: _plan_item(v, s, today, tax_fn, data_end) for k, v in base.items()}

    # ---- charts: weekly sparkline and daily actual vs forecast
    if detail:
        for k, p in planned.items():
            y, f = sers.get(k), base[k].get("forecast")
            p["chart"] = _chart(y, data_end, f, base[k].get("backtest"), s, today) if y is not None else None

    n_assumed = sum(1 for p in planned.values() if p["lead_basis"] == "assumed" and p["status"] not in ("idle",))
    if n_assumed:
        needs.append(f"{n_assumed} items have no lead time, so {STATED_LEAD_DAYS} days is assumed. Set lead times per supplier "
                     "or item in Settings, or a lead_time_days column in your stock file.")
    no_cost = [p["name"] for p in planned.values() if p["unit_cost"] is None and p["qty"]]
    if no_cost:
        needs.append(f"No unit cost for {', '.join(no_cost[:5])}{'...' if len(no_cost) > 5 else ''}: add it to "
                     "inputs/sku_cogs.csv or in Settings, so the cash needed is complete.")

    order_list = sorted(planned.values(), key=lambda p: (p["order_by"] is None, p["order_by"] or "",
                                                          STATUS_ORDER[p["status"]], p["name"]))

    if comp_info is not None:
        kit, can = comp_info["pieces_per_kit"], []
        for c, q in kit.items():
            p = planned.get(_key(c))
            if p and p["on_hand"] is not None and q:
                can.append((math.floor(p["on_hand"] / q), c))
        full = bool(can) and len(can) == len(kit)
        comp_info["kits_can_make"] = int(min(can)[0]) if full else None
        comp_info["limited_by"] = min(can)[1] if full else None
        comp_info["rows"] = [planned[_key(b["component"])] for b in costing.bom]

    unit_cost = {k: base[k]["unit_cost"] for k in base}
    loc = _locations(rows, planned, s, unit_cost) if rows is not None else None

    # ---- counts, cash, slow stock
    need_now = [p for p in planned.values() if p["qty"] > 0 and p["status"] in ("sold_out", "order_now")]
    need_soon = [p for p in planned.values() if p["qty"] > 0 and p["status"] == "order_soon"]

    # A product made from tracked parts costs nothing extra to make here: its cash is in the parts it uses.
    for p in planned.values():
        if p["kind"] == "product" and p["action"] == "make" and comp_info is not None:
            p["cash_in_parts"] = True
            p["cash_note"] = "Made from the parts in this plan: the cash to make it is counted on those parts."

    def tot(xs, f):
        return _r(sum(float(x[f] or 0) for x in xs if not x.get("cash_in_parts")), 0)

    cash_needed = {"now": tot(need_now, "cash"), "soon": tot(need_soon, "cash"), "total": tot(need_now + need_soon, "cash"),
                   "before_gst": tot(need_now + need_soon, "cost"), "gst": tot(need_now + need_soon, "gst"),
                   "missing_cost": sum(1 for x in need_now + need_soon if x["cost"] is None),
                   "gst_note": ("GST is added the way founder.yaml says (" + (
                       "registered: paid to the supplier and claimed back as input credit" if tax.registered
                       else "not registered") + ").") if tax else "No GST is added (founder mode is off)."}
    if isinstance(cash, str) and cash == AUTO:
        cash = _founder_cash(root) if fs else {"balance": None, "why": "Founder mode is off, so there is no cash figure."}
    cash = cash or {"balance": None, "why": "Cash was not checked."}
    bal = _num(cash.get("balance"))
    pri = []
    for p in need_now + need_soon:
        sell_out = p["cover_days"] if p["cover_days"] is not None else 0
        urgent = sell_out <= p["lead_time_days"]
        m = p["margin_per_unit"] or 0
        pri.append(((0, -m, sell_out) if urgent else (1, sell_out, -m), p["name"], urgent, p))
    pri.sort(key=lambda x: (x[0], x[1]))
    run, prio = 0.0, []
    for _, _, urgent, p in pri:
        c = 0.0 if p.get("cash_in_parts") else float(p["cash"] or 0)
        fits = None if bal is None else (run + c <= bal + 1e-6)
        if fits or bal is None:
            run += c
        prio.append({"key": p["key"], "name": p["name"], "qty": p["qty"], "cash": p["cash"], "cover_days": p["cover_days"],
                     "margin_per_unit": p["margin_per_unit"], "sells_out_before_new_stock": urgent, "fits": fits,
                     "running_total": _r(run, 0) if (fits or bal is None) else None})
    cash_out = {"balance": _r(bal, 0) if bal is not None else None, "basis": cash.get("basis"), "source": cash.get("source"),
                "as_of": cash.get("as_of"), "why": cash.get("why"), "needed": cash_needed["total"],
                "short": bool(bal is not None and cash_needed["total"] > bal),
                "gap": _r(max(0.0, cash_needed["total"] - bal), 0) if bal is not None else None, "priority": prio,
                "rule": "First the items that sell out before a new order could land, the ones that earn most per unit "
                        "first; then the rest, soonest to sell out first."}
    if bal is None:
        cash_out["say"] = "Cash on hand is not known: " + (cash.get("why") or "no figure.")
    elif cash_out["short"]:
        cash_out["say"] = (f"You need {cash_needed['total']:,.0f} for what to order now and soon, and cash is about {bal:,.0f}. "
                           "Order in the order below until the cash runs out.")
    else:
        cash_out["say"] = f"Cash (about {bal:,.0f}) covers what to order now and soon ({cash_needed['total']:,.0f})."

    dead = []
    for p in planned.values():
        if p["status"] in ("no_sales", "slow") and (p["on_hand"] or 0) > 0:
            uc = base[p["key"]]["unit_cost"]
            dead.append({"key": p["key"], "name": p["name"], "kind": p["kind"], "status": p["status"],
                         "status_label": p["status_label"], "on_hand": p["on_hand"], "last_sold": p.get("last_sold"),
                         "cover_days": p["position_cover_days"], "value": _r(p["on_hand"] * uc, 0) if uc is not None else None})
    dead.sort(key=lambda d: -(d["value"] or 0))
    dead_out = {"items": dead, "units": _r(sum(d["on_hand"] for d in dead), 0), "value": _r(sum(d["value"] or 0 for d in dead), 0),
                "missing_cost": sum(1 for d in dead if d["value"] is None),
                "rule": f"Stock with no sale in {s['dead_days']}+ days, or more than {s['slow_cover_days']} days of cover, "
                        "at unit cost before GST."}

    counts = {k: sum(1 for p in planned.values() if p["status"] == k) for k in STATUS_LABEL}
    counts["order_now_total"] = len(need_now)
    counts["order_soon_total"] = len(need_soon)
    a_err, a_act, a_day = sum(e[0] for e in errs), sum(e[1] for e in errs), sum(e[2] for e in errs)
    accuracy = {"items": len(errs), "days": HOLDOUT, "error_pct": _r(a_err / a_act, 3) if a_act else None,
                "daily_error_pct": _r(a_day / a_act, 3) if a_act else None,
                "say": (f"Tested on the last {HOLDOUT} days of sales: the forecast made {HOLDOUT} days ago was off by "
                        f"{a_err / a_act:.0%} on the total sold, and by {a_day / a_act:.0%} day by day "
                        f"({len(errs)} items with enough history)." if a_act else
                        f"Not enough history to test yet (needs {HOLDOUT + 28}+ days of sales).")}
    store_name = STORE_LABEL.get(src["route"])
    if file_mtime:
        stock_src = {"kind": "store" if store_name else "file", "file": src["file"], "route": src["route"],
                     "updated": file_mtime.isoformat(timespec="minutes"),
                     "note": (f"Stock counts read from {store_name} on {file_mtime.strftime('%d %b at %H:%M')}."
                              if store_name else f"Stock counts from {src['file']}, saved {file_mtime.date().isoformat()}.")}
        if comp_info and comp_info["n_estimated"]:
            stock_src["note"] += (f" {comp_info['n_estimated']} parts are not tracked in "
                                  f"{store_name or 'the file'} and are estimated from purchases.")
    else:
        stock_src = {"kind": "estimate", "file": "founder.yaml", "route": src["route"], "updated": None,
                     "note": ((f"{store_name} is connected but its stock has not been read yet: press Read stock from "
                               f"{store_name}. Until then parts left are an estimate (bought minus used by orders).")
                              if store_name else
                              "No stock source: parts left are an estimate (bought in founder.yaml stock purchases minus "
                              "used by orders since launch). Connect the store on Sources, or add inputs/stock.csv."),
                     "purchases": purchases_shown}
    stock_src["store"] = store_name
    stock_src["can_refresh"] = bool(store_name)
    stock_src["stale"] = bool(store_name) and (file_mtime is None or
                                               (datetime.now() - file_mtime).total_seconds() > STALE_HOURS * 3600)
    weeks = [(today + timedelta(days=7 * w)).isoformat() for w in range(int(s["plan_weeks"]))]
    production = {"weeks": weeks, "rows": [{"key": p["key"], "name": p["name"], "kind": p["kind"], "action": p["action"],
                                            "lead_time_days": p["lead_time_days"], "weeks": p["weeks"],
                                            "total_make": sum(w["make"] for w in p["weeks"]),
                                            "total_demand": _r(sum(w["demand"] or 0 for w in p["weeks"]), 0)}
                                           for p in order_list if p["weeks"] and any(w["demand"] for w in p["weeks"])]}
    return {
        "configured": True, "as_of": today.isoformat(), "sales_to": _iso(data_end),
        "currency": (fs or {}).get("currency", "INR"), "stock_source": stock_src, "settings": s, "status_labels": STATUS_LABEL,
        "counts": counts, "cash_needed": cash_needed, "dead_stock": dead_out, "cash": cash_out, "accuracy": accuracy,
        "items": order_list, "components": comp_info, "locations": loc, "production": production,
        "orders": sorted(open_orders, key=lambda o: o.get("expected_date") or ""),
        "events": _calendar(root, today, s.get("bumps") or []), "needs": needs, "warnings": warnings,
        "takeaway": _takeaway(counts, cash_needed, cash_out, dead_out, order_list, s,
                              cur=(fs or {}).get("currency", "INR"), gst=bool(gst_rate)), "method": method(s),
    }


def _chart(y: list, end: date, f: Forecast | None, bt: dict | None, s: dict, today: date) -> dict:
    past = y[-CHART_PAST:]
    start = end - timedelta(days=len(past) - 1)
    ahead = []
    if f is not None:
        days = [today + timedelta(days=i) for i in range(CHART_AHEAD)]
        ahead = [_r(f.at((d - end).days) * _bump_mult(s.get("bumps") or [], d), 2) for d in days]
    wk_actual = []
    for w in range(min(12, len(y) // 7)):
        seg = y[len(y) - 7 * (w + 1): len(y) - 7 * w]
        obs = [v for v in seg if v is not None]
        wk_actual.append(_r(sum(obs) * 7 / len(obs), 1) if obs else None)
    wk_ahead = [_r(sum(ahead[i:i + 7]), 1) for i in range(0, min(len(ahead), 56), 7)] if ahead else []
    return {"past_start": start.isoformat(), "past": [None if v is None else _r(v, 2) for v in past],
            "ahead_start": today.isoformat(), "ahead": ahead,
            "backtest": (bt or {}).get("daily_forecast"), "backtest_start": (end - timedelta(days=HOLDOUT - 1)).isoformat(),
            "weeks_actual": list(reversed(wk_actual)), "weeks_ahead": wk_ahead}


def _takeaway(counts: dict, need: dict, cash: dict, dead: dict, items: list, s: dict, cur: str = "INR",
              gst: bool = True) -> str:
    from core.engine.currency import fmt_money
    m = lambda v: fmt_money(v, cur)
    now, soon = counts["order_now_total"], counts["order_soon_total"]
    if not now and not soon:
        first = next((p for p in items if p.get("order_by")), None)
        t = (f"Nothing to order in the next {s['soon_days']} days" +
             (f"; the next order is due {first['order_by']} ({first['name']})" if first else "") + ".")
    else:
        t = f"{now} to order now and {soon} soon, {m(need['total'])}" + (" with GST." if gst else ".")
        if cash.get("short"):
            t += f" Cash is short by about {m(cash['gap'])}: order in the priority list's order."
    if dead["value"]:
        t += f" {m(dead['value'])} sits in slow or unsold stock."
    return t


def method(s: dict) -> list[dict]:
    cap = float(s["max_trend_per_month"])
    return [
        {"name": "Forecast", "formula": "A blend of average units a day over the last 7, 14, 28 and 56 days (recent weeks "
                                        "count most), plus the 8-week trend. Sold-out days are left out so they do not pull it down."},
        {"name": "Trend", "formula": f"The straight-line slope of the last 8 weeks, capped at {cap:.0%} of sales a month and "
                                     "damped so it levels off: it never adds more than about 7 weeks of the slope."},
        {"name": "Weekdays", "formula": "With 8 or more weeks of sales, busy and quiet weekdays are planned for."},
        {"name": "Sale periods", "formula": "On the days of a sale you set, the forecast is multiplied by its multiplier."},
        {"name": "Safety stock", "formula": f"{s['service_level']:.0%} service level x how much daily sales swing x the square "
                                            f"root of the lead time. New items: {s['safety_days']} days of the forecast."},
        {"name": "Order by", "formula": "The last day to order (or start making) so new stock lands before you dip into the "
                                        "safety stock."},
        {"name": "Suggested quantity", "formula": f"Forecast sales until it lands, then {s['target_cover_days']} days more, "
                                                  "plus the safety stock, minus what you have and what is on the way. Rounded "
                                                  "up to the minimum order, then to a whole case pack or batch."},
        {"name": "Confidence", "formula": "High: 8+ weeks of sales that swing little from week to week. Medium: 4+ weeks. "
                                          "Low: new items or sales that jump around."},
        {"name": "Accuracy", "formula": f"The forecast made {HOLDOUT} days ago against what really sold since: the gap on the "
                                        "total / units sold, and the day-by-day misses added up / units sold."},
        {"name": "Lead time", "formula": "Your stock file's lead_time_days, else the item's setting, else its supplier's, "
                                         f"else your default, else {STATED_LEAD_DAYS} days (shown as assumed)."},
        {"name": "Cash needed", "formula": "Quantity x unit cost before GST, plus GST on the purchase as founder.yaml says."},
        {"name": "Transfers", "formula": "When one place runs low and another has spare, move enough that both last the "
                                         "same number of days, only if the sender keeps enough."},
    ]


# ------------------------------------------------------------------ the purchase list

CSV_COLS = ["supplier", "item", "name", "kind", "make_or_buy", "status", "order_by", "qty", "moq", "case_pack",
            "unit_cost_before_gst", "cost_before_gst", "gst", "total_with_gst", "lands_if_ordered_today", "lead_time_days",
            "on_hand", "incoming", "days_of_cover", "forecast_per_day", "confidence"]


def _cell(v):
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return "" if v is None else v


def export_csv(root: Path, today: date | None = None) -> tuple[bytes, str, str]:
    """The purchase list (sold out, order now, order soon) for the supplier, by supplier then order-by date."""
    p = plan(root, today=today, cash=None, detail=False)
    if not p.get("configured"):
        raise ValueError("No stock count yet: connect your stock on the Sources screen.")
    rows = [x for x in p["items"] if x["qty"] > 0 and x["status"] in ("sold_out", "order_now", "order_soon")]
    rows.sort(key=lambda x: (x.get("supplier") or "~", x.get("order_by") or "", x["name"]))
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLS)
    for x in rows:
        w.writerow([_cell(v) for v in (x.get("supplier") or "", x["key"], x["name"], x["kind"], x["action"], x["status_label"],
                                       x.get("order_by"), x["qty"], x["moq"], x["case_pack"], x.get("unit_cost"), x.get("cost"),
                                       x.get("gst"), x.get("cash"), x.get("lands_if_today"), x["lead_time_days"],
                                       x.get("on_hand"), x.get("incoming"), x.get("cover_days"), x.get("rate_per_day"),
                                       x.get("confidence"))])
    return buf.getvalue().encode("utf-8"), "text/csv", f"purchase_list_{p['as_of']}.csv"


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Stock and reorder plan (read only).")
    ap.add_argument("brand_root")
    a = ap.parse_args(argv)
    p = plan(Path(a.brand_root), cash=None, detail=False)
    if not p.get("configured"):
        print(p["empty"]["say"])
        return 0
    print(p["takeaway"])
    print(p["accuracy"]["say"])
    for x in p["items"][:20]:
        print(f"  {x['status_label']:<20} {x['name'][:40]:<40} order by {x.get('order_by') or 'n/a':<10} qty {x['qty']:>6} "
              f"{x['confidence']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
