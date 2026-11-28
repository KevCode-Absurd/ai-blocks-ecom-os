"""Input costs and hedging, for any brand whose product cost follows a market price.

Jewellery follows gold and silver, apparel follows cotton, food follows milk or sugar, packaging follows crude. The
owner lists the brand's main inputs once; this module then answers five questions from the warehouse:

    trends()              each input's price now and its change over 30, 90 and 365 days, and what that move does to a
                          month of gross profit at today's volumes
    daily_gp_swing()      each recent day's change in profit after ads, split into sales, ad spend and input price
    media_buyer_signal()  falling input costs with ROAS holding = room to scale; rising = break-even ROAS goes up, tighten
                          (a proposal for the owner, never a change by itself)
    exposure()            how much of each input the next 30, 60 and 90 days of sales need, what a 1/5/10% move does,
                          and how much of it a recorded hedge already covers
    hedged_vs_unhedged()  daily gross profit at market cost and at the locked rate for the covered quantity

Brand files (all in the brand folder; the pack ships only the template agents/<agent>/templates/input_materials.yaml):
    inputs/input_materials.yaml   one entry per input (name, price series, unit, how much of COGS it drives, sources)
    inputs/hedges.yaml            hedges the owner recorded (quantity, locked rate, start, end); written by record_hedge()
    inputs/cost_index_weekly.csv  the price series the cost index already keeps (gold_inr_10g, silver_inr_kg ...)
    inputs/input_prices.csv       prices for inputs that name a public symbol instead (written by refresh_prices())

How much of an order's cost an input drives (`share` in input_materials.yaml):
    share: rules          use the cost index rules (inputs/cost_index_rules.yaml): each SKU's indexed share of its cost.
                          Booked COGS already follows the price, so the price part of the daily swing is real money.
    share: 0.6            a fixed part of COGS (optionally only for lines matching `match: {product_group, sku}`).
    weight_column: gold_g read the quantity per unit from that column of inputs/sku_cogs.csv (e.g. grams of gold).
For a fixed share or a weight column, booked COGS does not follow the price (unless the cost index also re-costs it), so
the price part is shown as a replacement-cost effect beside the swing, not inside it.

    python -m core.engine.input_costs clients/<brand>            print everything the console shows
    python -m core.engine.input_costs clients/<brand> --refresh  fetch prices for inputs that name a public symbol

This is planning and education, not financial advice.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import yaml

MATERIALS = "input_materials.yaml"
HEDGES = "hedges.yaml"
PRICES = "input_prices.csv"
WEEKLY = "cost_index_weekly.csv"
HEDGE_KINDS = ("buy_ahead", "supplier_contract", "metal_loan", "futures", "options", "other")
DISCLAIMER = ("Education and planning only, not financial advice. Talk to your accountant or a registered adviser "
              "before you hedge, borrow metal or trade futures or options.")
SWING_METHOD = ("Each day is compared with the average of the 28 days before it. Profit after ads = store gross profit "
                "minus Meta spend. Input price part = minus (the day's input quantity x (the day's price minus the "
                "28-day average price)), only for inputs your booked costs follow. Ad spend part = minus (the day's "
                "spend minus the 28-day average spend). Sales part = the rest of the change in gross profit: more or "
                "fewer orders, product mix, discounts and returns. The three parts add up to the change exactly.")


# ------------------------------------------------------------------ setup

def materials(root: Path) -> list[dict]:
    p = Path(root) / "inputs" / MATERIALS
    if not p.exists():
        return []
    cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    out = []
    for i, m in enumerate(cfg.get("inputs") or []):
        if not isinstance(m, dict) or not m.get("name"):
            continue
        key = str(m.get("key") or re.sub(r"[^a-z0-9]+", "_", str(m["name"]).lower()).strip("_") or f"input_{i}")
        out.append({**m, "key": key, "series": m.get("series") or key,
                    "qty_unit": str(m.get("qty_unit") or m.get("unit") or "unit"),
                    "qty_per_price_unit": float(m.get("qty_per_price_unit") or 1.0)})
    return out


def hedges(root: Path) -> list[dict]:
    p = Path(root) / "inputs" / HEDGES
    if not p.exists():
        return []
    return [h for h in ((yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("hedges") or []) if isinstance(h, dict)]


def record_hedge(root: Path, body: dict, by: str = "owner") -> dict:
    """Write one hedge to inputs/hedges.yaml (the old file is kept as hedges.yaml.bak). Quantity is in the input's
    qty_unit (e.g. grams); the locked rate is per price unit (e.g. per 10 g), the same unit as the price series."""
    root = Path(root)
    mats = {m["key"]: m for m in materials(root)}
    key = str(body.get("input") or "")
    if key not in mats:
        raise ValueError(f"Unknown input {key!r}. Known: {', '.join(mats) or 'none (write inputs/input_materials.yaml first)'}.")
    try:
        qty, rate = float(body.get("quantity")), float(body.get("locked_rate"))
    except (TypeError, ValueError):
        raise ValueError("quantity and locked_rate must be numbers") from None
    if qty <= 0 or rate <= 0:
        raise ValueError("quantity and locked_rate must be above zero")
    try:
        start, end = date.fromisoformat(str(body.get("start"))), date.fromisoformat(str(body.get("end")))
    except ValueError:
        raise ValueError("start and end must be dates (YYYY-MM-DD)") from None
    if end < start:
        raise ValueError("end must be on or after start")
    kind = str(body.get("kind") or "other")
    if kind not in HEDGE_KINDS:
        raise ValueError(f"kind must be one of {', '.join(HEDGE_KINDS)}")
    p = root / "inputs" / HEDGES
    p.parent.mkdir(parents=True, exist_ok=True)
    old = hedges(root)
    backup = None
    if p.exists():
        shutil.copy2(p, p.with_name(HEDGES + ".bak"))
        backup = str(p.with_name(HEDGES + ".bak").relative_to(root)).replace("\\", "/")
    n = sum(1 for h in old if str(h.get("id", "")).startswith(f"h-{date.today():%Y%m%d}")) + 1
    h = {"id": f"h-{date.today():%Y%m%d}-{n}", "input": key, "kind": kind, "quantity": qty, "qty_unit": mats[key]["qty_unit"],
         "locked_rate": rate, "start": str(start), "end": str(end), "note": str(body.get("note") or "")[:300],
         "recorded_by": by, "recorded_at": datetime.now().isoformat(timespec="seconds")}
    head = "# Hedges the owner recorded in the console (Input costs). quantity is in qty_unit; locked_rate is per price unit.\n"
    p.write_text(head + yaml.safe_dump({"hedges": old + [h]}, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return {"saved": True, "hedge": h, "file": f"inputs/{HEDGES}", "backup": backup}


# ------------------------------------------------------------------ prices

def _yahoo_daily(symbol: str, start: str):
    from core.engine.cost_index import _yahoo_daily as f  # noqa: PLC0415
    return f(symbol, start)


def refresh_prices(root: Path, days: int = 400, fetch=_yahoo_daily) -> dict:
    """For inputs that name a public `source.primary.symbol` (not a cost-index column): fetch the primary feed, fall back
    to `source.fallback` when it fails, and flag a gap over `source.tolerance_pct` (default 3%) between the two. The
    owner's rate (source.owner_rate) is not written here: it wins at read time. Writes inputs/input_prices.csv."""
    from core.engine.cost_index import build_weekly  # noqa: PLC0415
    root = Path(root)
    weekly_cols = set(_weekly(root).columns)
    start = (pd.Timestamp.now().normalize() - pd.Timedelta(days=days)).strftime("%Y-%m-%d")
    p = root / "inputs" / PRICES
    old = pd.read_csv(p, parse_dates=["date"]).set_index("date") if p.exists() else pd.DataFrame()
    cols, report = {}, {}
    for m in materials(root):
        src = m.get("source") or {}
        if m["series"] in weekly_cols or not (src.get("primary") or {}).get("symbol"):
            continue
        got, used, err = {}, None, []
        for tier in ("primary", "fallback"):
            spec = src.get(tier) or {}
            if not spec.get("symbol"):
                continue
            try:
                got[tier] = build_weekly({m["series"]: spec}, start, fetch=fetch)[m["series"]]
                used = used or tier
            except Exception as e:  # noqa: BLE001  (fall back to the next source instead of failing)
                err.append(f"{tier}: {type(e).__name__}: {e}"[:160])
        if used is None:
            report[m["key"]] = {"ok": False, "errors": err, "kept": m["series"] in old.columns}
            continue
        cols[m["series"]] = got[used]
        gap = None
        if "primary" in got and "fallback" in got:
            a, b = float(got["primary"].iloc[-1]), float(got["fallback"].iloc[-1])
            gap = round(100 * (a / b - 1), 2) if b else None
        tol = float(src.get("tolerance_pct", 3.0))
        report[m["key"]] = {"ok": True, "source": used, "last": f"{got[used].index.max():%Y-%m-%d}",
                            "price": round(float(got[used].iloc[-1]), 2), "gap_pct": gap,
                            "flag": gap is not None and abs(gap) > tol, "errors": err}
    if cols:
        new = pd.DataFrame(cols)
        out = new.combine_first(old) if len(old) else new
        out.index.name = "date"
        out.sort_index().round(4).to_csv(p)
    return report


def _weekly(root: Path) -> pd.DataFrame:
    p = Path(root) / "inputs" / WEEKLY
    if not p.exists():
        return pd.DataFrame()
    return pd.read_csv(p, parse_dates=["week"]).set_index("week").sort_index()


def price_series(root: Path, m: dict) -> tuple[pd.Series, str]:
    """The input's market price by day (rows dated by week, then by day; the latest row on or before a date applies)."""
    w = _weekly(root)
    if m["series"] in w.columns:
        return w[m["series"]].dropna().astype(float), f"inputs/{WEEKLY} ({m['series']})"
    p = Path(root) / "inputs" / PRICES
    if p.exists():
        d = pd.read_csv(p, parse_dates=["date"]).set_index("date").sort_index()
        if m["series"] in d.columns:
            return d[m["series"]].dropna().astype(float), f"inputs/{PRICES} ({m['series']})"
    return pd.Series(dtype=float), "no price series yet"


def _asof(s: pd.Series, when) -> float | None:
    if s.empty:
        return None
    t = pd.Timestamp(when)
    return float(s.iloc[0]) if t < s.index[0] else float(s.asof(t))


def _at(s: pd.Series, days: pd.DatetimeIndex | pd.Series) -> pd.Series:
    d = pd.DatetimeIndex(pd.to_datetime(days))
    pos = (s.index.searchsorted(d.values, side="right") - 1).clip(0)
    return pd.Series(s.values[pos], index=d)


# ------------------------------------------------------------------ the data: lines with input quantity, days

class Book:
    """Everything the screen needs, loaded once: order lines with each input's quantity and cost, daily totals,
    Meta spend and revenue by day, prices by day, hedges."""

    def __init__(self, root: Path, lines: pd.DataFrame, meta: pd.DataFrame, campaigns: pd.DataFrame | None = None,
                 breakeven: float | None = None):
        self.root = Path(root)
        self.mats = materials(self.root)
        self.hedges = hedges(self.root)
        self.breakeven = breakeven
        self.notes: list[str] = []
        self.campaigns = campaigns if campaigns is not None else pd.DataFrame()
        L = lines.copy()
        L["order_date"] = pd.to_datetime(L.order_date)
        for c in ("quantity", "price", "net_revenue", "product_gp", "gross_profit"):
            L[c] = pd.to_numeric(L[c], errors="coerce").astype(float)
        L["returned"] = L.returned.astype(str).str.lower().isin(["true", "1", "yes"])
        L["line_cogs"] = (L.net_revenue - L.product_gp).where(~L.returned, 0.0).clip(lower=0).fillna(0.0)
        self.last = L.order_date.max().normalize() if len(L) else pd.Timestamp(date.today())
        self.first = L.order_date.min().normalize() if len(L) else self.last
        self.prices: dict[str, pd.Series] = {}
        self.price_src: dict[str, str] = {}
        self.booked: dict[str, bool] = {}
        ci = None
        rules_series = set()
        try:
            from core.engine.cost_index import CostIndex  # noqa: PLC0415
            ci = CostIndex.load(self.root)
            rules_series = {r["index"] for r in (ci.rules if ci else [])}
        except Exception as e:  # noqa: BLE001
            self.notes.append(f"Cost index rules not read: {e}")
        for m in self.mats:
            s, src = price_series(self.root, m)
            self.prices[m["key"]], self.price_src[m["key"]] = s, src
            q, cost = self._quantity(L, m, s, ci)
            L[f"q_{m['key']}"], L[f"c_{m['key']}"] = q, cost
            self.booked[m["key"]] = bool(ci is not None and m["series"] in rules_series)
        days = pd.date_range(self.first, self.last, freq="D")
        agg = {"revenue": ("price", "sum"), "gross_profit": ("gross_profit", "sum"), "cogs": ("line_cogs", "sum"),
               "orders": ("order_id", "nunique")}
        for m in self.mats:
            agg[f"q_{m['key']}"] = (f"q_{m['key']}", "sum")
            agg[f"c_{m['key']}"] = (f"c_{m['key']}", "sum")
        D = L.groupby(L.order_date.dt.normalize()).agg(**agg).reindex(days).fillna(0.0)
        M = meta.copy()
        if len(M):
            M["date"] = pd.to_datetime(M.date).dt.normalize()
            for c in ("spend", "purchase_value"):
                M[c] = pd.to_numeric(M[c], errors="coerce").fillna(0.0).astype(float)
            M = M.groupby("date")[["spend", "purchase_value"]].sum()
        else:
            M = pd.DataFrame(columns=["spend", "purchase_value"], dtype=float)
        D = D.join(M.reindex(days).fillna(0.0))
        for m in self.mats:
            s = self.prices[m["key"]]
            D[f"p_{m['key']}"] = _at(s, D.index).values if len(s) else float("nan")
        self.lines, self.days = L, D

    @classmethod
    def load(cls, root: Path) -> "Book":
        import duckdb  # noqa: PLC0415
        root = Path(root)
        con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
        try:
            lines = con.execute("""SELECT order_id, order_date, sku, product_group, product_type, quantity, price, net_revenue,
                    product_gp, gross_profit, returned FROM main.orders_enriched""").df()
            meta = con.execute("""SELECT date, spend, purchase_value FROM main.meta_daily_insights WHERE level='account'""").df()
            try:
                camp = con.execute("""SELECT date, entity_id, any_value(entity_name) AS name, sum(spend) AS spend,
                        sum(purchase_value) AS purchase_value FROM main.meta_daily_insights WHERE level='campaign'
                        GROUP BY 1, 2""").df()
            except Exception:  # noqa: BLE001
                camp = None
        finally:
            con.close()
        be = None
        try:
            from core.console.api import breakeven  # noqa: PLC0415
            be = breakeven(root)
        except Exception:  # noqa: BLE001
            be = None
        return cls(root, lines, meta, camp, be)

    def _quantity(self, L: pd.DataFrame, m: dict, s: pd.Series, ci) -> tuple[pd.Series, pd.Series]:
        """Per line: quantity of the input in price units (e.g. units of 10 g) and its cost at that day's price."""
        zero = pd.Series(0.0, index=L.index)
        if s.empty:
            self.notes.append(f"{m['name']}: no price series yet ({m['series']}); add it to inputs/{WEEKLY} or run --refresh.")
            return zero, zero
        p = pd.Series(_at(s, L.order_date).values, index=L.index)
        keep = ~L.returned
        match = m.get("match") or {}
        sel = keep.copy()
        if match.get("product_group"):
            sel &= L.product_group.astype(str).str.lower().eq(str(match["product_group"]).lower())
        if match.get("product_type"):
            sel &= L.product_type.astype(str).str.lower().eq(str(match["product_type"]).lower())
        if match.get("sku"):
            sel &= L.sku.astype(str).str.contains(str(match["sku"]), case=False, regex=True, na=False)
        if m.get("weight_column"):
            f = self.root / "inputs" / "sku_cogs.csv"
            sc = pd.read_csv(f) if f.exists() else pd.DataFrame()
            if m["weight_column"] not in sc.columns:
                self.notes.append(f"{m['name']}: inputs/sku_cogs.csv has no {m['weight_column']} column; nothing counted.")
                return zero, zero
            w = sc.assign(k=sc.sku.astype(str).str.strip().str.upper()).drop_duplicates("k", keep="last").set_index("k")[m["weight_column"]]
            per = L.sku.astype(str).str.strip().str.upper().map(pd.to_numeric(w, errors="coerce")).fillna(0.0)
            q = (per * L.quantity / m["qty_per_price_unit"]).where(sel, 0.0)
            return q, q * p
        share = m.get("share", "rules")
        if share == "rules":
            if ci is None or not ci.rules:
                self.notes.append(f"{m['name']}: share is 'rules' but inputs/cost_index_rules.yaml has none; nothing counted.")
                return zero, zero
            keys = list(zip(L.sku.astype(str), L.product_group, L.product_type))
            found = {k: ci.rule_for(*k) for k in set(keys)}
            sh = pd.Series([(float(found[k]["share"]) if found[k] and found[k]["index"] == m["series"] else 0.0) for k in keys],
                           index=L.index)
            r = p / ci.value(m["series"], ci.as_of)
            # booked unit cost = today's cost x (1 - s + s x r); the indexed part is today's cost x s x r
            cost = (L.line_cogs * (sh * r) / (1 - sh + sh * r)).where(sel & (sh > 0), 0.0).fillna(0.0)
        else:
            cost = (L.line_cogs * float(share)).where(sel, 0.0)
        return cost / p, cost

    # ---- helpers
    def window(self, n: int, end=None) -> pd.DataFrame:
        end = pd.Timestamp(end) if end is not None else self.last
        return self.days.loc[end - pd.Timedelta(days=n - 1): end]

    def price_now(self, m: dict) -> tuple[float | None, str, str | None]:
        """Today's rate: the owner's rate wins when set; else the newest market price."""
        own = ((m.get("source") or {}).get("owner_rate") or {})
        if isinstance(own, dict) and own.get("value") not in (None, ""):
            return float(own["value"]), "owner's rate", str(own.get("as_of") or "")
        s = self.prices[m["key"]]
        if s.empty:
            return None, "none", None
        return float(s.iloc[-1]), self.price_src[m["key"]], f"{s.index[-1]:%Y-%m-%d}"

    def cover(self, key: str, frm: pd.Timestamp, to: pd.Timestamp) -> float:
        """Hedged quantity (price units) falling inside [frm, to], each hedge spread evenly over its days."""
        m = next(x for x in self.mats if x["key"] == key)
        total = 0.0
        for h in self.hedges:
            if h.get("input") != key:
                continue
            a, b = pd.Timestamp(str(h["start"])), pd.Timestamp(str(h["end"]))
            span = (b - a).days + 1
            lo, hi = max(a, frm), min(b, to)
            if hi >= lo and span > 0:
                total += float(h["quantity"]) / m["qty_per_price_unit"] * ((hi - lo).days + 1) / span
        return total


def _r(x, nd=2):
    try:
        return None if x is None or pd.isna(x) else round(float(x), nd)
    except (TypeError, ValueError):
        return None


def _disp(m: dict, q: float | None) -> float | None:
    """Quantity in price units -> the unit the owner thinks in (e.g. units of 10 g -> grams)."""
    return None if q is None else q * m["qty_per_price_unit"]


# ------------------------------------------------------------------ 1. trends

def trends(b: Book) -> list[dict]:
    out = []
    month = b.window(30)
    gp_month = float(month.gross_profit.sum())
    cogs_month = float(month.cogs.sum())
    for m in b.mats:
        k, s = m["key"], b.prices[m["key"]]
        now, src, as_of = b.price_now(m)
        q = float(month[f"q_{k}"].sum())
        cost = float(month[f"c_{k}"].sum())
        row = {"key": k, "name": m["name"], "unit": m.get("unit") or "", "qty_unit": m["qty_unit"], "price_now": _r(now),
               "price_source": src, "price_day": as_of, "market_source": b.price_src[k], "booked": b.booked[k],
               "qty_month": _r(_disp(m, q), 1), "cost_month": _r(cost, 0),
               "share_of_cogs": _r(cost / cogs_month, 4) if cogs_month else None,
               "gp_month": _r(gp_month, 0), "gp_per_1pct": _r(-q * (now or 0) * 0.01, 0), "changes": {},
               "why": {}}
        for n in (30, 90, 365):
            then = _asof(s, (pd.Timestamp(as_of) if as_of and src != "owner's rate" else b.last) - pd.Timedelta(days=n))
            if now is None or then is None or (len(s) and pd.Timestamp(s.index[0]) > b.last - pd.Timedelta(days=n)):
                row["changes"][str(n)] = None
                continue
            eff = -q * (now - then)
            row["changes"][str(n)] = {"then": _r(then), "pct": _r(now / then - 1, 4), "gp_effect_month": _r(eff, 0),
                                      "gp_effect_pct": _r(eff / gp_month, 4) if gp_month else None}
        row["why"] = {
            "price_now": f"{m['name']} per {m.get('unit') or 'unit'} on {as_of}, from {src}. The owner's rate wins when you set one.",
            "change": f"Today's price against the price N days before. A rise costs gross profit, a fall adds to it.",
            "gp_effect": (f"The last 30 days used {_r(_disp(m, q), 1)} {m['qty_unit']} of {m['name'].lower()}. Bought at today's price "
                          "instead of the price N days ago, a month of gross profit changes by this much, if selling prices stay the same."),
            "share": f"{m['name']} cost in the last 30 days divided by all product cost (COGS) in those days.",
            "per_1pct": f"What a 1% rise in the {m['name'].lower()} price does to a month of gross profit at the last 30 days' volume.",
        }
        row["spark"] = [{"x": f"{d:%Y-%m-%d}", "y": _r(v)} for d, v in s[s.index >= b.last - pd.Timedelta(days=365)].items()]
        out.append(row)
    return out


# ------------------------------------------------------------------ 2. daily GP swing

def daily_gp_swing(b: Book, days: int = 30, base: str = "avg28") -> dict:
    D = b.days
    keys = [m["key"] for m in b.mats]
    rows = []
    for t in D.index[D.index > b.last - pd.Timedelta(days=days)]:
        prior = D.loc[t - pd.Timedelta(days=28): t - pd.Timedelta(days=1)] if base == "avg28" else D.loc[[t - pd.Timedelta(days=1)]] \
            if t - pd.Timedelta(days=1) in D.index else D.iloc[0:0]
        if prior.empty:
            continue
        d = D.loc[t]
        gp0, sp0 = float(prior.gross_profit.mean()), float(prior.spend.mean())
        price_part, repl, parts = 0.0, 0.0, {}
        for k in keys:
            p0 = float(prior[f"p_{k}"].mean())
            e = -float(d[f"q_{k}"]) * (float(d[f"p_{k}"]) - p0) if pd.notna(d[f"p_{k}"]) and pd.notna(p0) else 0.0
            parts[k] = _r(e, 0)
            if b.booked[k]:
                price_part += e
            else:
                repl += e
        change = (float(d.gross_profit) - float(d.spend)) - (gp0 - sp0)
        spend_part = -(float(d.spend) - sp0)
        sales_part = (float(d.gross_profit) - gp0) - price_part
        rows.append({"date": f"{t:%Y-%m-%d}", "gross_profit": _r(d.gross_profit, 0), "spend": _r(d.spend, 0),
                     "profit_after_ads": _r(d.gross_profit - d.spend, 0), "base_profit_after_ads": _r(gp0 - sp0, 0),
                     "change": _r(change, 0), "sales": _r(sales_part, 0), "ad_spend": _r(spend_part, 0),
                     "input_price": _r(price_part, 0), "by_input": parts, "replacement_effect": _r(repl, 0) if repl else None,
                     "prices": {k: _r(d[f"p_{k}"]) for k in keys}, "orders": int(d.orders)})
    tot = {k: _r(sum(r[k] or 0 for r in rows), 0) for k in ("change", "sales", "ad_spend", "input_price")}
    absum = sum(abs(r["sales"] or 0) + abs(r["ad_spend"] or 0) + abs(r["input_price"] or 0) for r in rows) or 1
    share = {k: _r(sum(abs(r[k] or 0) for r in rows) / absum, 3) for k in ("sales", "ad_spend", "input_price")}
    return {"base": base, "days": rows, "totals": tot, "share_of_swing": share, "method": SWING_METHOD if base == "avg28"
            else SWING_METHOD.replace("the average of the 28 days before it", "the day before").replace("28-day average", "previous day's"),
            "booked_inputs": [m["name"] for m in b.mats if b.booked[m["key"]]],
            "replacement_only": [m["name"] for m in b.mats if not b.booked[m["key"]]]}


# ------------------------------------------------------------------ 3. the media buyer's signal

def _gp_at(b: Book, month: pd.DataFrame, price: dict[str, float]) -> float:
    """The window's booked gross profit with the booked inputs re-priced at `price` (per input key)."""
    gp = float(month.gross_profit.sum())
    for m in b.mats:
        k = m["key"]
        if b.booked[k] and price.get(k) is not None:
            gp -= float((month[f"q_{k}"] * (price[k] - month[f"p_{k}"])).sum())
    return gp


def media_buyer_signal(b: Book, threshold: float = 0.01) -> dict:
    month = b.window(30)
    rev, gp = float(month.revenue.sum()), float(month.gross_profit.sum())
    if not rev or gp <= 0 or not b.mats:
        return {"state": "none", "text": "Not enough sales in the last 30 days to read a signal.", "proposal_only": True,
                "automatic": False}
    now = {m["key"]: b.price_now(m)[0] for m in b.mats}
    then = {m["key"]: _asof(b.prices[m["key"]], b.last - pd.Timedelta(days=30)) for m in b.mats}
    gp_now, gp_then = _gp_at(b, month, now), _gp_at(b, month, then)
    be_base = b.breakeven or (rev / gp)
    be_src = "your break-even ROAS" if b.breakeven else "store sales / gross profit over the last 30 days"
    be_now = be_base * gp / gp_now if gp_now > 0 else None
    be_then = be_base * gp / gp_then if gp_then > 0 else None
    # hedged: the part of the next 30 days already locked keeps the locked rate
    hedged = None
    for m in b.mats:
        k = m["key"]
        need = float(b.window(28)[f"q_{k}"].sum()) / 28 * 30
        cov = min(b.cover(k, b.last + pd.Timedelta(days=1), b.last + pd.Timedelta(days=30)), need) if need else 0.0
        if cov > 0 and b.booked[k]:
            locked = [float(h["locked_rate"]) for h in b.hedges if h.get("input") == k]
            f = cov / need
            mix = dict(now)
            mix[k] = (1 - f) * now[k] + f * (sum(locked) / len(locked))
            g = _gp_at(b, month, mix)
            hedged = {"input": m["name"], "covered_pct": _r(f, 3), "breakeven_roas": _r(be_base * gp / g, 2) if g > 0 else None}
    M = b.days
    r7 = M.loc[b.last - pd.Timedelta(days=6): b.last]
    r28 = M.loc[b.last - pd.Timedelta(days=34): b.last - pd.Timedelta(days=7)]
    roas7 = float(r7.purchase_value.sum() / r7.spend.sum()) if r7.spend.sum() else None
    roas28 = float(r28.purchase_value.sum() / r28.spend.sum()) if r28.spend.sum() else None
    holding = roas7 is not None and roas28 is not None and roas7 >= 0.9 * roas28
    move = (gp_now - gp_then) / gp  # + = costs fell (more profit per rupee of sales)
    moves = []
    for m in b.mats:
        k = m["key"]
        if now[k] and then[k]:
            moves.append(f"{m['name'].lower()} {100 * (now[k] / then[k] - 1):+.1f}%")
    moved = ", ".join(moves)
    squeezed, above = [], []
    if be_now and be_then and len(b.campaigns):
        c = b.campaigns.copy()
        c["date"] = pd.to_datetime(c.date)
        c = c[c.date > b.last - pd.Timedelta(days=7)].groupby("entity_id").agg(name=("name", "last"), spend=("spend", "sum"),
                                                                               value=("purchase_value", "sum"))
        c = c[c.spend > 0]
        c["roas"] = c.value / c.spend
        lo, hi = sorted((be_then, be_now))
        squeezed = [{"campaign": r.name, "roas": _r(r.roas, 2), "spend_7d": _r(r.spend, 0)}
                    for r in c[(c.roas >= lo) & (c.roas < hi)].sort_values("spend", ascending=False).itertuples()][:8]
        above = [{"campaign": r.name, "roas": _r(r.roas, 2), "spend_7d": _r(r.spend, 0)}
                 for r in c[c.roas >= be_now].sort_values("spend", ascending=False).itertuples()][:8]
    f = lambda x: f"{x:.2f}×" if x else "n/a"  # noqa: E731
    roas_txt = f"ROAS over the last 7 days is {f(roas7)} against {f(roas28)} in the 4 weeks before"
    if move >= threshold and holding and roas7 is not None and be_now and roas7 < be_now:
        state = "hold"
        text = (f"Input costs fell over 30 days ({moved}). Break-even ROAS moved down from {f(be_then)} to {f(be_now)}, but the account's "
                f"7-day ROAS of {f(roas7)} is still under it. Proposal: keep the account budget. "
                + (f"Only the {len(above)} campaign(s) above {f(be_now)} have room; raise those by no more than 20% at a time." if above
                   else f"No campaign is above {f(be_now)} over the last 7 days, so there is no room to scale yet."))
    elif move >= threshold and holding:
        state = "scale"
        text = (f"Input costs fell over 30 days ({moved}). Break-even ROAS moved down from {f(be_then)} to {f(be_now)}. {roas_txt}, so it is holding. "
                f"Proposal: there is room to scale. Raise budgets on campaigns above {f(be_now)} by no more than 20% at a time and "
                "check ROAS after 3 days.")
    elif move >= threshold:
        state = "hold"
        text = (f"Input costs fell over 30 days ({moved}) and break-even ROAS moved down to {f(be_now)}, but {roas_txt}. "
                "Proposal: hold budgets until ROAS steadies; lower costs alone are not a reason to scale.")
    elif move <= -threshold:
        state = "tighten"
        text = (f"Input costs rose over 30 days ({moved}). Break-even ROAS moved up from {f(be_then)} to {f(be_now)}. "
                + (f"{len(squeezed)} campaign(s) now sit between the old and the new break-even and lose money after ads. " if squeezed else "")
                + f"Proposal: tighten. Review campaigns under {f(be_now)} first and hold any budget increases.")
    else:
        state = "steady"
        text = f"Input costs moved little over 30 days ({moved or 'no price data'}). Break-even ROAS stays near {f(be_now)}. No change proposed."
    if hedged and hedged.get("breakeven_roas"):
        text += (f" {100 * hedged['covered_pct']:.0f}% of the next 30 days of {hedged['input'].lower()} is locked by a hedge; "
                 f"on the hedged cost break-even is {f(hedged['breakeven_roas'])}.")
    text += " This is a proposal for you; the agent changes nothing on its own."
    return {"state": state, "text": text, "proposal_only": True, "automatic": False,
            "breakeven_base": _r(be_base, 2), "breakeven_source": be_src, "breakeven_then": _r(be_then, 2),
            "breakeven_now": _r(be_now, 2), "hedged": hedged, "roas_7d": _r(roas7, 2), "roas_prior_28d": _r(roas28, 2),
            "roas_holding": holding, "gp_rate_change": _r(move, 4), "campaigns_between": squeezed, "campaigns_above": above,
            "why": {"breakeven_now": (f"Starts from {be_src} ({be_base:.2f}×) and scales it by how much gross profit per rupee of sales changes "
                                      "when the last 30 days' input quantities are priced at today's rate instead of what they cost."),
                    "breakeven_then": "The same, with input prices from 30 days ago.",
                    "roas": "Meta-credited revenue / Meta spend at account level. Holding = the last 7 days are at least 90% of the 4 weeks before.",
                    "rule": "Costs fell by at least 1% of gross profit, ROAS holds and is above the new break-even: room to scale. "
                            "Fell but ROAS is under the new break-even or slipping: hold. Rose by 1% or more: tighten. Between: no change."}}


# ------------------------------------------------------------------ 4. exposure

def exposure(b: Book) -> list[dict]:
    out = []
    rate_win = b.window(28)
    for m in b.mats:
        k = m["key"]
        now, _, _ = b.price_now(m)
        per_day = float(rate_win[f"q_{k}"].sum()) / 28
        rows = []
        for n in (30, 60, 90):
            need = per_day * n
            cov = min(b.cover(k, b.last + pd.Timedelta(days=1), b.last + pd.Timedelta(days=n)), need)
            open_ = need - cov
            rows.append({"days": n, "need": _r(_disp(m, need), 1), "covered": _r(_disp(m, cov), 1), "open": _r(_disp(m, open_), 1),
                         "value": _r(need * (now or 0), 0),
                         "moves": {f"{p:+d}": {"unhedged": _r(-need * (now or 0) * p / 100, 0), "hedged": _r(-open_ * (now or 0) * p / 100, 0)}
                                   for p in (-10, -5, -1, 1, 5, 10)}})
        out.append({"key": k, "name": m["name"], "qty_unit": m["qty_unit"], "unit": m.get("unit") or "", "price_now": _r(now),
                    "per_day": _r(_disp(m, per_day), 2), "windows": rows,
                    "why": {"need": (f"The last 28 days used {_disp(m, per_day * 28):,.1f} {m['qty_unit']} of {m['name'].lower()} in sold "
                                     f"(not returned) orders; the next N days are assumed to sell at the same daily rate."),
                            "covered": "Hedged quantity whose dates fall inside the window (each hedge spread evenly over its days).",
                            "moves": (f"Gross profit change if the {m['name'].lower()} price moves by this much from today and selling prices "
                                      "stay the same. Hedged = only the uncovered quantity moves.")}})
    return out


# ------------------------------------------------------------------ 5. hedged vs unhedged

def hedged_vs_unhedged(b: Book, days: int = 60) -> dict:
    if not b.hedges:
        return {"has_hedge": False, "days": [], "hedges": []}
    D = b.days.loc[b.last - pd.Timedelta(days=days - 1): b.last]
    hedged = D.gross_profit.copy()
    hs = []
    for h in b.hedges:
        m = next((x for x in b.mats if x["key"] == h.get("input")), None)
        if m is None:
            continue
        a, z = pd.Timestamp(str(h["start"])), pd.Timestamp(str(h["end"]))
        span = (z - a).days + 1
        per_day = float(h["quantity"]) / m["qty_per_price_unit"] / span
        inside = (D.index >= a) & (D.index <= z)
        covered = pd.Series(0.0, index=D.index)
        covered[inside] = D.loc[inside, f"q_{m['key']}"].clip(upper=per_day)
        gain = covered * (D[f"p_{m['key']}"] - float(h["locked_rate"]))
        hedged = hedged + gain.fillna(0.0)
        hs.append({**h, "name": m["name"], "days_in_data": int(inside.sum()), "used": _r(_disp(m, float(covered.sum())), 1),
                   "gp_effect": _r(float(gain.sum()), 0),
                   "status": "ended" if z < b.last - pd.Timedelta(days=days) else "not started" if a > b.last else "on"})
    rows = [{"date": f"{t:%Y-%m-%d}", "unhedged": _r(D.gross_profit[t], 0), "hedged": _r(hedged[t], 0)} for t in D.index]
    return {"has_hedge": True, "days": rows, "hedges": hs,
            "total_unhedged": _r(float(D.gross_profit.sum()), 0), "total_hedged": _r(float(hedged.sum()), 0),
            "why": ("Unhedged = gross profit as booked, at market cost. Hedged = the same days with the covered quantity "
                    "(each hedge's quantity spread evenly over its days, never more than the day used) costed at the locked rate.")}


# ------------------------------------------------------------------ 6. hedge options, explained

def hedge_options() -> list[dict]:
    return [
        {"id": "buy_ahead", "name": "Buy ahead (hold stock)",
         "how": "Buy the material, or finished stock, now for the sales you expect in the next weeks or months.",
         "cost": "Cash tied up in stock, storage, insurance and the interest you could have earned. For metal, making charges are paid upfront too.",
         "cover": "The quantity you buy, at today's price, for as long as it lasts.",
         "not_protected": "A price fall after you buy (you paid more than you needed), designs that do not sell, and sales that come in above or below the plan.",
         "risks": "Cash runs short if sales slow. Stock can be stolen, damaged or go out of fashion. You cannot sell back at your cost if the price falls."},
        {"id": "supplier_contract", "name": "Fixed-price contract with the supplier",
         "how": "Agree a fixed rate with your supplier or karigar for a set quantity over set dates.",
         "cost": "Usually a premium over today's rate, or a minimum order you must take.",
         "cover": "The contracted quantity and dates only.",
         "not_protected": "Anything above the contracted quantity, and price falls (you still pay the fixed rate).",
         "risks": "The supplier may not deliver if the market moves hard against them. A minimum-take clause costs you if sales fall. Read the exit terms."},
        {"id": "metal_loan", "name": "Gold loan or metal leasing",
         "how": "A bank lends you metal (not money) to make stock; you repay in metal or at the price on the day you sell.",
         "cost": "A lease rate (a yearly percentage of the metal's value), plus fees and usually collateral or a credit limit.",
         "cover": "Your stock's metal is matched by metal you owe, so a price move changes both sides together.",
         "not_protected": "Metal you sell before repaying at a different price than you planned, and any stock beyond the loan.",
         "risks": "You must repay in metal or at the market price, so a rise raises what you owe. Banks can call the loan or change the rate. "
                  "Eligibility and rules depend on your country and bank."},
        {"id": "futures", "name": "Exchange futures or options (for example MCX in India)",
         "how": "Futures lock a price for a quantity on a future date. Options give the right, not the duty, to buy at a set price, for a fee.",
         "cost": "Futures: margin money held by the broker and topped up daily when the price moves against you, plus brokerage. "
                 "Options: the premium, which you lose if the price does not move your way.",
         "cover": "Only the contract sizes and expiry dates the exchange offers; these rarely match your exact quantity and dates.",
         "not_protected": "The gap between the exchange price and what your supplier charges (basis risk), quantity mismatches, and dates between expiries.",
         "risks": "Daily margin calls can drain cash even when the hedge is right in the end. Losses on futures can be large. "
                  "Trading needs a broker account, and the tax and rules differ by country. This is the hardest option to run well."},
    ]


# ------------------------------------------------------------------ everything for the screen

def inputs(root: Path) -> dict:
    root = Path(root)
    mats = materials(root)
    if not mats:
        return {"configured": False, "disclaimer": DISCLAIMER, "options": hedge_options(),
                "setup": ("List your main input materials in inputs/input_materials.yaml (copy the template from "
                          "agents/d2c-meta-media-buyer/templates/input_materials.yaml).")}
    b = Book.load(root)
    sw = daily_gp_swing(b, 60)
    return {"configured": True, "as_of": f"{b.last:%Y-%m-%d}", "currency": "INR", "materials": [
                {"key": m["key"], "name": m["name"], "unit": m.get("unit") or "", "qty_unit": m["qty_unit"],
                 "qty_per_price_unit": m["qty_per_price_unit"], "series": m["series"], "booked": b.booked[m["key"]]} for m in mats],
            "trends": trends(b), "swing": sw, "signal": media_buyer_signal(b), "exposure": exposure(b),
            "hedges": b.hedges, "hedged_vs_unhedged": hedged_vs_unhedged(b), "options": hedge_options(),
            "hedge_kinds": list(HEDGE_KINDS), "disclaimer": DISCLAIMER, "notes": b.notes}


def main(argv=None) -> int:
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(prog="python -m core.engine.input_costs")
    ap.add_argument("brand")
    ap.add_argument("--refresh", action="store_true", help="fetch prices for inputs that name a public symbol")
    a = ap.parse_args(argv)
    if a.refresh:
        print(json.dumps(refresh_prices(Path(a.brand)), indent=2, default=str))
    print(json.dumps(inputs(Path(a.brand)), indent=2, default=str)[:20000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
