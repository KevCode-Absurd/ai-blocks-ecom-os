"""Re-cost past orders when a cost sheet is priced "as of today" but an input price moves week to week.

Jewellery follows gold and silver, apparel follows cotton, many goods follow freight or a currency. When the owner's
SKU costs are today's costs, an order from two years ago is re-costed with the input price of its own week:

    cost on the order's week = today's cost x (1 - share + share x index[order week] / index[as_of])

`share` is the part of the cost that moves with the index. It is set per rule and can be fitted from sales history:
the right share is the one that keeps cost / list price flat over time (`--fit`).

Brand files:
    inputs/cost_index_rules.yaml    as_of, band, rules (first match wins), fetch (how to build each index)
    inputs/cost_index_weekly.csv    week, <index columns>       (written by --fetch, or dropped in by the owner)

    python -m core.pack cost-index clients/<brand> --fetch     build the weekly series from public market prices
    python -m core.pack cost-index clients/<brand> --fit       suggest a share per rule from sales history
    python -m core.pack cost-index clients/<brand> --bands     gross profit by month at low / base / high shares

Example rules (jewellery, India):
    as_of: 2026-11-25
    band: 0.10                        # low / high = share -/+ band
    rules:
      - {name: diamond,      index: gold_inr_10g, share: 0.70, sku: '^GH(?:CU)?DI'}
      - {name: colour_stone, index: gold_inr_10g, share: 0.85, sku: 'CS'}
      - {name: plain_gold,   index: gold_inr_10g, share: 0.90, product_group: Gold}
    fetch:
      gold_inr_10g: {symbol: GC=F, fx: USDINR=X, per_troy_oz: 0.3215, duty: [[2021-02-01, 0.1075], [2022-07-01, 0.15], [2024-07-23, 0.06]]}
"""

from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import yaml

RULES = "cost_index_rules.yaml"
WEEKLY = "cost_index_weekly.csv"


@dataclass
class CostIndex:
    weekly: pd.DataFrame          # index = week start (Timestamp), one column per index
    rules: list[dict]
    as_of: pd.Timestamp
    band: float = 0.10

    @classmethod
    def load(cls, root: str | Path) -> "CostIndex | None":
        inputs = Path(root) / "inputs"
        if not (inputs / RULES).exists() or not (inputs / WEEKLY).exists():
            return None
        cfg = yaml.safe_load((inputs / RULES).read_text(encoding="utf-8")) or {}
        w = pd.read_csv(inputs / WEEKLY, parse_dates=["week"]).set_index("week").sort_index()
        return cls(w, cfg.get("rules") or [], pd.Timestamp(str(cfg["as_of"])), float(cfg.get("band", 0.10)))

    def rule_for(self, sku: str, group, ptype) -> dict | None:
        for r in self.rules:
            if "sku" in r and not re.search(r["sku"], str(sku or ""), re.I):
                continue
            if "product_group" in r and str(group).lower() != str(r["product_group"]).lower():
                continue
            if "product_type" in r and str(ptype).lower() != str(r["product_type"]).lower():
                continue
            return r
        return None

    def value(self, name: str, when) -> pd.Series | float:
        """The index in force on each date (the latest week starting on or before it; the first week before the series)."""
        s = self.weekly[name].dropna()
        if isinstance(when, pd.Series):
            d = pd.to_datetime(when)
            if d.dt.tz is not None:
                d = d.dt.tz_localize(None)
            pos = (s.index.searchsorted(d.values, side="right") - 1).clip(0)
            return pd.Series(s.values[pos], index=when.index)
        return float(s.asof(pd.Timestamp(when)) if pd.Timestamp(when) >= s.index[0] else s.iloc[0])

    def factor(self, df: pd.DataFrame, shift: float = 0.0) -> tuple[pd.Series, pd.Series]:
        """Per line: multiplier on today's cost, and the rule name used ('' = no rule, factor 1)."""
        keys = list(zip(df.sku.astype(str), df.product_group, df.product_type))
        found = {k: self.rule_for(*k) for k in set(keys)}
        rule = pd.Series([found[k] for k in keys], index=df.index)
        out = pd.Series(1.0, index=df.index)
        for name in {r["index"] for r in self.rules}:
            m = rule.map(lambda r, n=name: bool(r) and r["index"] == n)
            if not m.any():
                continue
            share = rule[m].map(lambda r: min(max(float(r["share"]) + shift, 0.0), 1.0))
            ratio = self.value(name, df.loc[m, "order_ts"]) / self.value(name, self.as_of)
            out[m] = 1 - share + share * ratio
        return out, rule.map(lambda r: r["name"] if r else "")


# ---- building the weekly series --------------------------------------------------------------------
def _yahoo_weekly(symbol: str, start: str = "2019-01-01") -> pd.Series:
    p1 = int(pd.Timestamp(start).timestamp())
    p2 = int(pd.Timestamp.now().timestamp()) + 86400 * 7
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1wk&period1={p1}&period2={p2}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    r = json.load(urllib.request.urlopen(req, timeout=30))["chart"]["result"][0]
    s = pd.Series(r["indicators"]["quote"][0]["close"], index=pd.to_datetime(r["timestamp"], unit="s").normalize())
    return s.dropna().groupby(level=0).last()


def build_weekly(spec: dict, start: str = "2019-01-01", fetch=_yahoo_weekly) -> pd.DataFrame:
    """Each index = market price x fx x unit factor x (1 + import duty in force that week)."""
    cols = {}
    for name, f in spec.items():
        s = fetch(f["symbol"], start)
        weeks = s.index
        if f.get("fx"):
            fx = fetch(f["fx"], start)
            s = s * fx.reindex(fx.index.union(weeks)).sort_index().ffill().bfill().loc[weeks].values
        s = s * float(f.get("per_troy_oz", f.get("multiplier", 1.0)))
        if f.get("duty"):
            duty = pd.Series({pd.Timestamp(str(d)): float(v) for d, v in f["duty"]}).sort_index()
            s = s * (1 + pd.Series([duty.asof(w) if w >= duty.index[0] else duty.iloc[0] for w in weeks], index=weeks))
        cols[name] = s
    out = pd.DataFrame(cols).sort_index().ffill()
    out.index.name = "week"
    return out.round(2)


def _yahoo_daily(symbol: str, start: str) -> pd.Series:
    p1 = int(pd.Timestamp(start).timestamp())
    p2 = int(pd.Timestamp.now().timestamp()) + 86400
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&period1={p1}&period2={p2}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    r = json.load(urllib.request.urlopen(req, timeout=30))["chart"]["result"][0]
    s = pd.Series(r["indicators"]["quote"][0]["close"], index=pd.to_datetime(r["timestamp"], unit="s").normalize())
    return s.dropna().groupby(level=0).last()


def update_daily(root: str | Path, days: int = 35, fetch=_yahoo_daily) -> dict:
    """The nightly run: add one row per market day for the last `days` days to the series, so yesterday's orders are
    costed at yesterday's metal price, not the week's. Rows are dated by day; value() takes the latest on or before."""
    inputs = Path(root) / "inputs"
    if not (inputs / RULES).exists():
        return {"skipped": "no cost_index_rules.yaml"}
    cfg = yaml.safe_load((inputs / RULES).read_text(encoding="utf-8")) or {}
    start = (pd.Timestamp.now().normalize() - pd.Timedelta(days=days)).strftime("%Y-%m-%d")
    try:
        d = build_weekly(cfg.get("fetch") or {}, start, fetch=fetch)
    except Exception as e:
        return {"skipped": f"metal prices not reachable: {e}"}
    old = pd.read_csv(inputs / WEEKLY, parse_dates=["week"]).set_index("week") if (inputs / WEEKLY).exists() else None
    out = d if old is None else pd.concat([old[old.index < d.index.min()], d]).sort_index()
    out.index.name = "week"
    out.round(2).to_csv(inputs / WEEKLY)
    last = d.iloc[-1]
    return {"days": len(d), "last": f"{d.index.max():%Y-%m-%d}", **{k: round(float(v), 2) for k, v in last.items()}}


# ---- fitting and bands -----------------------------------------------------------------------------
def fit(ci: CostIndex, lines: pd.DataFrame, cogs: pd.Series) -> list[dict]:
    """For each rule, the share that keeps today's-cost / list-price flattest across half-years."""
    d = lines[(lines.price > 0) & (lines.quantity > 0)].copy()
    d["unit_cogs"] = d.sku.astype(str).str.strip().str.upper().map(cogs)
    d = d.dropna(subset=["unit_cogs"])
    d["list_unit"] = (d.price + d.get("discount", 0)) / d.quantity
    d["half"] = d.order_ts.dt.year.astype(str) + "H" + ((d.order_ts.dt.month > 6) + 1).astype(str)
    _, d["rule"] = ci.factor(d)
    out = []
    for r in ci.rules:
        g = d[d.rule == r["name"]]
        if len(g) < 30:
            out.append({"rule": r["name"], "lines": int(len(g)), "note": "too few sales to fit"})
            continue
        ratio = ci.value(r["index"], g.order_ts) / ci.value(r["index"], ci.as_of)
        best = None
        for sh in [i / 20 for i in range(21)]:
            m = (g.unit_cogs * (1 - sh + sh * ratio) / g.list_unit).groupby(g.half).median()
            spread = float(m.std() / m.mean())
            if best is None or spread < best[1]:
                best = (sh, spread, m)
        out.append({"rule": r["name"], "lines": int(len(g)), "current_share": r["share"], "fitted_share": best[0],
                    "spread_after": round(best[1], 3), "cost_to_list_by_half": best[2].round(3).to_dict()})
    return out


def bands(lines_with_gp, ci: CostIndex) -> pd.DataFrame:
    """Monthly gross profit with the base shares, and with every share moved down / up by the band."""
    g = lines_with_gp
    m = g.order_ts.dt.strftime("%Y-%m")
    rows = {"sales": g.price.groupby(m).sum(), "gp_base": g.gross_profit.groupby(m).sum()}
    if "cogs_today" in g:
        base_f, _ = ci.factor(g)
        for tag, sh in (("gp_low_share", -ci.band), ("gp_high_share", ci.band)):
            f, _ = ci.factor(g, sh)
            rows[tag] = (g.gross_profit + ((g.cogs_today * g.quantity) * (base_f - f)).fillna(0)).groupby(m).sum()
    out = pd.DataFrame(rows)
    for c in [c for c in out if c.startswith("gp_")]:
        out[c.replace("gp_", "margin_")] = out[c] / out.sales
    return out.reset_index(names="month")


def cmd_cost_index(a) -> int:
    root = Path(a.brand)
    inputs = root / "inputs"
    cfg = yaml.safe_load((inputs / RULES).read_text(encoding="utf-8")) if (inputs / RULES).exists() else None
    if cfg is None:
        raise SystemExit(f"Write {inputs / RULES} first (see the example in core/engine/cost_index.py).")
    if getattr(a, "daily", False):
        print(json.dumps(update_daily(root), indent=2))
    if a.fetch:
        w = build_weekly(cfg.get("fetch") or {}, a.start)
        w.to_csv(inputs / WEEKLY)
        print(f"{len(w)} weeks {w.index.min():%Y-%m-%d}..{w.index.max():%Y-%m-%d} -> {inputs / WEEKLY}")
        print(w.iloc[[0, len(w) // 2, -1]].to_string())
    ci = CostIndex.load(root)
    if a.fit and ci:
        from core.engine.workspace import Workspace
        ws = Workspace(root)
        lines, _ = ws.order_lines()
        cogs = pd.read_csv(inputs / ("sku_cogs.csv" if (inputs / "sku_cogs.csv").exists() else "sku_cogs_staged.csv"))
        print(json.dumps(fit(ci, lines, cogs.set_index(cogs.sku.astype(str).str.upper()).unit_cogs), indent=2))
    if a.bands and ci:
        from core.engine.workspace import Workspace
        g, prov = Workspace(root).lines_with_gp()
        b = bands(g, ci)
        out = root / "outputs" / "costs"
        out.mkdir(parents=True, exist_ok=True)
        b.to_csv(out / "gp_bands_monthly.csv", index=False)
        print(prov.margin_mode, prov.notes)
        print(b.tail(14).round(3).to_string(index=False))
    return 0


def add_parser(sub) -> None:
    p = sub.add_parser("cost-index", help="re-cost past orders with a weekly input-price index")
    p.add_argument("brand")
    p.add_argument("--fetch", action="store_true", help="build inputs/cost_index_weekly.csv from market prices")
    p.add_argument("--daily", action="store_true", help="add the last 35 days of daily metal prices (the nightly run)")
    p.add_argument("--start", default="2019-01-01")
    p.add_argument("--fit", action="store_true", help="suggest a share per rule from sales history")
    p.add_argument("--bands", action="store_true", help="monthly gross profit at low / base / high shares")
    p.set_defaults(fn=cmd_cost_index)
