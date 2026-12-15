"""Explore (PRD 21 T4, the Combine grid grown up): stack any traits as filters, drill in and roll back out, add a third
trait as layers, and rank the best and worst combinations. Read-only, from the warehouse only, like ad_analytics.

    explore(root, x, y, z=None, filters=None, frm, to)    a heat grid of x by y inside the filters; with z, one grid per
                                                           z value (layers, for the 3D view) and, in every cell, the z
                                                           value that did best there (the winner)
    values(root, dim, filters, frm, to)                    the values one trait takes inside the filters, by spend
    best(root, dims, filters, frm, to, sort, min_orders)   every combination of 1 to 5 traits, ranked, with a
                                                           confidence label; plus the combinations losing the most

Which rows answer. Traits come from one of four Meta sources (ad_analytics.DIMS "src"): ad x day (format, hook, angle,
audience, budget type...), ad x month x age x gender, ad lifetime x placement, campaign x month x region. Every trait in
one question (rows, columns, layers, filters, ranking) has to come from sources Meta can cross: age or gender never
with placement or region, region never with placement (ad_analytics.CANT). So "CBO, broad, women 45-54, video, problem
scene hook" is one question (ad-level traits on the age x gender rows), but "women on Reels" is not: Meta does not
return that split, and the answer says so instead of guessing.

Small numbers. A ROAS on 3 orders is mostly luck. Every cell and combination carries its orders, a confidence label
(Firm: 30+ orders, Likely: 10+, Hunch: fewer) and a cautious ROAS: the cell's own sales plus ten orders' worth of the
filtered average, over its spend plus ten orders' worth of spend (roas_adj). Rankings and winners use the cautious
number, so a lucky ad with two orders can't top the list; the table still shows the plain ROAS.

POAS here is gross profit per $1 of ads, from the break-even ROAS every screen uses: POAS = ROAS / break-even ROAS, so
1.0 is break-even. Profit after ads = sales / break-even ROAS - spend (ad_analytics._profit).
"""

from __future__ import annotations

import json
import math
from itertools import combinations
from pathlib import Path

import pandas as pd

from core.engine import ad_analytics as aa

METRICS = ("spend", "orders", "roas", "poas", "cpa", "profit")
MAX_DIMS = 10           # traits one grid may use: rows, columns, layers and filters together (every Meta trait fits)
MAX_RANK = 5            # traits one ranked combination may hold (combinations multiply fast)
LAYERS = 6              # layers (z values) a 3D view shows; the rest are summed into "Other"
PRIOR_ORDERS = 10       # the cautious ROAS borrows this many orders' worth of the filtered average
FIRM, LIKELY = 30, 10   # orders for "Firm" and "Likely"
TOP_ROWS = 25


def _conf(orders) -> str:
    o = orders or 0
    return "Firm" if o >= FIRM else "Likely" if o >= LIKELY else "Hunch"


def parse_filters(raw) -> dict[str, list[str]]:
    """{"gender": ["Female"], "age": ["45-54", "55-64"]} from a dict or its JSON text; unknown traits are dropped."""
    if not raw:
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as e:
            raise ValueError("filters must be JSON, like {\"gender\": [\"Female\"]}") from e
    if not isinstance(raw, dict):
        raise ValueError("filters must be an object of trait -> values")
    out = {}
    for k, v in raw.items():
        k = str(k)
        if k not in aa.DIMS:
            continue
        vals = [str(x) for x in (v if isinstance(v, list) else [v]) if str(x)]
        if vals:
            out[k] = vals
    return out


def source(dims) -> str:
    s = {aa.DIMS[d]["src"] for d in dims}
    for k in ("region", "placement", "demo"):
        if k in s:
            return k
    return "ad"


def check(dims, cap: int = MAX_DIMS) -> str | None:
    """Why these traits can't be asked together, or None."""
    ds = list(dict.fromkeys(d for d in dims if d))
    bad = [d for d in ds if d not in aa.DIMS]
    if bad:
        return f"Unknown trait: {bad[0]}."
    if len(ds) > cap:
        return f"Use up to {cap} traits at once."
    for a, b in combinations(ds, 2):
        why = aa.pair_reason(a, b)
        if why:
            return f"{aa.DIMS[a]['label']} and {aa.DIMS[b]['label']}: {why}"
    return None


def _window(root: Path, frm, to):
    con = aa._ro(root)
    try:
        return aa.window(con, frm, to)
    finally:
        con.close()


def _frame(root: Path, dims: list[str], frm: str, to: str):
    """Fact rows of the source these traits need, with one column "d:<trait>" per trait (a list for creative type)."""
    src = source(dims)
    df, note = aa._facts(root, src, frm, to)
    if note.get("missing") or df.empty:
        return df, note, src
    attrs = aa.ad_attrs(root)
    d = df.copy()
    for dim in dims:
        d["d:" + dim] = aa._values(d, dim, attrs, note).values
    return d, note, src


def _apply(d: pd.DataFrame, filters: dict) -> pd.DataFrame:
    for dim, vals in filters.items():
        col = d["d:" + dim]
        want = set(vals)
        if aa.DIMS[dim].get("multi"):
            d = d[col.map(lambda L: bool(want & set(L if isinstance(L, list) else [L])))]
        else:
            d = d[col.isin(want)]
    return d


def _n(v) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if math.isnan(x) else x


def _stats(spend, orders, value, be, no_sales, base_roas, base_cpa) -> dict:
    sp = _n(spend)
    o = None if no_sales else _n(orders)
    v = None if no_sales else _n(value)
    roas = None if no_sales else aa._div(v, sp)
    adj = None
    if not no_sales and base_roas is not None and base_cpa:
        m = PRIOR_ORDERS * base_cpa
        adj = (v + m * base_roas) / (sp + m) if sp + m else None
    low = None
    if roas is not None and o:
        low = roas * max(0.0, 1 - 1.645 / math.sqrt(o))
    return {"spend": round(sp), "orders": None if o is None else aa._r(o, 1), "roas": aa._r(roas, 2),
            "roas_adj": aa._r(adj, 2), "roas_low": aa._r(low, 2),
            "poas": aa._r(roas / be, 2) if roas is not None and be else None,
            "poas_adj": aa._r(adj / be, 2) if adj is not None and be else None,
            "cpa": aa._r(aa._div(sp, o), 2) if o else None,
            "profit": aa._r(aa._profit(v, sp, be), 0) if v is not None and be else None,
            "conf": None if no_sales else _conf(o)}


def _base(d: pd.DataFrame, no_sales: bool):
    sp, o, v = float(d.spend.sum()), float(d.orders.fillna(0).sum()), float(d.value.fillna(0).sum())
    if no_sales or not sp:
        return sp, None, None
    return sp, aa._div(v, sp), (sp / o if o else None)


ORDINAL = {"age": ["13-17", "18-24", "25-34", "35-44", "45-54", "55-64", "65+"],
           "length": ["Under 15s", "15 to 30s", "31 to 60s", "Over 60s", "Video, length unknown", "Not a video"]}


def _top(g: pd.DataFrame, col: str, n: int, dim: str | None = None):
    """The n values with the most spend; ages and video lengths then run in their natural order."""
    s = g.groupby(col).spend.sum().sort_values(ascending=False)
    keep = list(s.index[:n])
    if dim in ORDINAL:
        o = ORDINAL[dim]
        keep.sort(key=lambda v: (o.index(v) if v in o else len(o), str(v)))
    return keep, len(s) > n


def _notes(src: str, note: dict, d: pd.DataFrame, dims: list[str], no_sales: bool) -> list[str]:
    out = [f"Basis: {aa.BASIS[src]}."]
    if no_sales:
        out.append("Meta's rows for this split hold spend only (no purchases), so ROAS, POAS, profit and orders can't be shown.")
    if any(aa.DIMS[x].get("multi") for x in dims):
        out.append("An ad with several creative types counts once in each, so rows add up to more than the total.")
    tot = float(d.spend.sum()) or 0
    for dim in ("hook", "angle", "talent"):
        if dim in dims and tot:
            share = float(d[d["d:" + dim] != aa.NOT_TAGGED].spend.sum()) / tot
            out.append(f"{aa.DIMS[dim]['label']} is known for {share:.0%} of this spend (ads Gemini tagged); the rest show as "
                       f"{aa.NOT_TAGGED}.")
    if src == "placement" and note.get("cover") is not None and note["cover"] < 0.9:
        out.append(f"Meta's placement split holds {note['cover']:.0%} of these ads' lifetime spend. A Resync brings it up to date.")
    return out


# ------------------------------------------------------------------ the grid, its layers and winners

def explore(root: Path, x: str, y: str, z: str | None = None, filters=None, frm: str | None = None, to: str | None = None) -> dict:
    root = Path(root)
    x, y, z = str(x or ""), str(y or ""), (str(z) if z else None)
    f = parse_filters(filters)
    frm, to = _window(root, frm, to)
    base = {"x": x, "y": y, "z": z, "filters": f, "from": frm, "to": to}
    if not x or not y or x == y or (z and z in (x, y)):
        return {**base, "ok": False, "why": "Pick different traits for rows, columns and layers."}
    why = check([x, y] + ([z] if z else []) + list(f))
    if why:
        return {**base, "ok": False, "why": why}
    key = ("explore", str(root.resolve()), aa.data_version(root), x, y, z, json.dumps(f, sort_keys=True), frm, to)
    return aa._cached(key, lambda: _explore(root, x, y, z, f, frm, to, base))


def _explore(root, x, y, z, f, frm, to, base) -> dict:
    dims = list(dict.fromkeys([x, y] + ([z] if z else []) + list(f)))
    d, note, src = _frame(root, dims, frm, to)
    base = {**base, "source": src, "basis": aa.BASIS[src]}
    if note.get("missing"):
        return {**base, "ok": False, "why": note["missing"]}
    if d.empty:
        return {**base, "ok": False, "why": "Nothing spent in these dates."}
    all_spend = float(d.spend.sum())
    d = _apply(d, f)
    if d.empty:
        return {**base, "ok": False, "why": "Nothing spent inside these filters. Remove one to widen it."}
    no_sales = bool(note.get("no_sales"))
    be = aa.breakeven(root)
    tot_sp, R0, CPA0 = _base(d, no_sales)
    S = lambda sp, o, v: _stats(sp, o, v, be, no_sales, R0, CPA0)  # noqa: E731
    g = d.rename(columns={"d:" + x: "_x", "d:" + y: "_y", **({"d:" + z: "_z"} if z else {})})
    for c, dim in (("_x", x), ("_y", y)) + ((("_z", z),) if z else ()):
        if aa.DIMS[dim].get("multi"):
            g = g.explode(c)
    keys = ["_x", "_y"] + (["_z"] if z else [])
    g = g.groupby(keys, dropna=False)[["spend", "orders", "value"]].sum(min_count=1).reset_index()
    xs, xm = _top(g, "_x", aa.TOP, x)
    ys, ym = _top(g, "_y", aa.TOP, y)
    g["_x"] = g["_x"].where(g["_x"].isin(xs), "Other")
    g["_y"] = g["_y"].where(g["_y"].isin(ys), "Other")
    cols, rows = xs + (["Other"] if xm else []), ys + (["Other"] if ym else [])
    zs = []
    if z:
        zs, zm = _top(g, "_z", LAYERS, z)
        g["_z"] = g["_z"].where(g["_z"].isin(zs), "Other")
        zs = zs + (["Other"] if zm else [])
    g = g.groupby(keys)[["spend", "orders", "value"]].sum(min_count=1).reset_index()
    xy = g.groupby(["_x", "_y"])[["spend", "orders", "value"]].sum(min_count=1).reset_index()

    def thin(st):
        return bool(st["spend"] < aa.THIN_SHARE * tot_sp or (not no_sales and (st["orders"] or 0) < aa.THIN_ORDERS))

    cells = []
    win = {}
    if z:
        for (cx, cy), part in g.groupby(["_x", "_y"]):
            cand = []
            for r in part.to_dict("records"):
                if r["_z"] == "Other":
                    continue
                st = S(r["spend"], r["orders"], r["value"])
                if not no_sales and (st["orders"] or 0) >= 1:
                    cand.append((st["roas_adj"] or 0, r["_z"], st))
            if cand:
                cand.sort(key=lambda t: -t[0])
                _, zv, st = cand[0]
                win[(cx, cy)] = {"value": zv, "roas": st["roas"], "poas": st["poas"], "orders": st["orders"], "conf": st["conf"],
                                 "share": aa._r(st["spend"] / max(1, float(part.spend.sum())), 2),
                                 "runner_up": cand[1][1] if len(cand) > 1 else None}
    for r in xy.to_dict("records"):
        st = S(r["spend"], r["orders"], r["value"])
        c = {"x": cols.index(r["_x"]), "y": rows.index(r["_y"]), **st, "thin": thin(st)}
        if (r["_x"], r["_y"]) in win:
            c["best"] = win[(r["_x"], r["_y"])]
        cells.append(c)
    layers = []
    for zv in zs:
        part = g[g["_z"] == zv]
        lt = S(part.spend.sum(), part.orders.sum(min_count=1), part.value.sum(min_count=1))
        lc = []
        for r in part.to_dict("records"):
            st = S(r["spend"], r["orders"], r["value"])
            lc.append({"x": cols.index(r["_x"]), "y": rows.index(r["_y"]), **st, "thin": thin(st)})
        layers.append({"value": zv, **lt, "cells": lc})

    def totals(col, labels):
        t = xy.groupby(col)[["spend", "orders", "value"]].sum(min_count=1)
        return [S(t.spend.get(k), t.orders.get(k), t.value.get(k)) for k in labels]
    out = {**base, "ok": True, "cols": cols, "rows": rows, "cells": cells, "layers": layers,
           "col_totals": totals("_x", cols), "row_totals": totals("_y", rows),
           "total": S(d.spend.sum(), d.orders.sum(min_count=1), d.value.sum(min_count=1)),
           "share_of_all": aa._r(tot_sp / all_spend, 3) if all_spend else None,
           "breakeven_roas": be, "no_sales": no_sales,
           "notes": _notes(src, note, d, dims, no_sales)}
    return out


def values(root: Path, dim: str, filters=None, frm: str | None = None, to: str | None = None) -> dict:
    """The values one trait takes inside the filters, biggest spend first (for the filter picker)."""
    root = Path(root)
    f = {k: v for k, v in parse_filters(filters).items() if k != dim}
    frm, to = _window(root, frm, to)
    if dim not in aa.DIMS:
        return {"dim": dim, "ok": False, "why": "Unknown trait."}
    why = check([dim] + list(f))
    if why:
        return {"dim": dim, "ok": False, "why": why}
    key = ("values", str(root.resolve()), aa.data_version(root), dim, json.dumps(f, sort_keys=True), frm, to)

    def run():
        d, note, src = _frame(root, list(dict.fromkeys([dim] + list(f))), frm, to)
        if note.get("missing") or d.empty:
            return {"dim": dim, "ok": True, "values": []}
        d = _apply(d, f)
        if aa.DIMS[dim].get("multi"):
            d = d.explode("d:" + dim)
        s = d.groupby("d:" + dim).spend.sum().sort_values(ascending=False)
        tot = float(s.sum()) or 1.0
        return {"dim": dim, "ok": True, "values": [{"value": str(k), "spend": round(float(v)), "share": aa._r(float(v) / tot, 3)}
                                                   for k, v in s.items() if float(v) > 0][:60]}
    return aa._cached(key, run)


# ------------------------------------------------------------------ best and worst combinations

def best(root: Path, dims, filters=None, frm: str | None = None, to: str | None = None, sort: str = "poas",
         min_orders: float = 3, top: int = TOP_ROWS) -> dict:
    root = Path(root)
    dims = [d for d in dict.fromkeys(str(x) for x in (dims or []) if x)]
    f = parse_filters(filters)
    frm, to = _window(root, frm, to)
    sort = sort if sort in ("poas", "roas", "profit", "spend", "orders", "cpa") else "poas"
    base = {"dims": dims, "filters": f, "from": frm, "to": to, "sort": sort, "min_orders": min_orders}
    if not dims:
        return {**base, "ok": False, "why": "Pick at least one trait to rank."}
    if len(dims) > MAX_RANK:
        return {**base, "ok": False, "why": f"Combine up to {MAX_RANK} traits at once; filter on the rest."}
    why = check(dims + list(f))
    if why:
        return {**base, "ok": False, "why": why}
    key = ("best", str(root.resolve()), aa.data_version(root), tuple(dims), json.dumps(f, sort_keys=True), frm, to, sort,
           float(min_orders), int(top))
    return aa._cached(key, lambda: _best(root, dims, f, frm, to, sort, float(min_orders), int(top), base))


def _best(root, dims, f, frm, to, sort, min_orders, top, base) -> dict:
    all_dims = list(dict.fromkeys(dims + list(f)))
    d, note, src = _frame(root, all_dims, frm, to)
    base = {**base, "source": src, "basis": aa.BASIS[src]}
    if note.get("missing"):
        return {**base, "ok": False, "why": note["missing"]}
    d = _apply(d, f) if not d.empty else d
    if d.empty:
        return {**base, "ok": False, "why": "Nothing spent inside these filters."}
    no_sales = bool(note.get("no_sales"))
    if no_sales and sort not in ("spend",):
        return {**base, "ok": False, "why": "Meta's rows for this split hold spend only, so nothing can be ranked on results."}
    be = aa.breakeven(root)
    tot_sp, R0, CPA0 = _base(d, no_sales)
    cols = ["d:" + x for x in dims]
    g = d
    for x in dims:
        if aa.DIMS[x].get("multi"):
            g = g.explode("d:" + x)
    g = g.groupby(cols, dropna=False)[["spend", "orders", "value"]].sum(min_count=1).reset_index()
    rows = []
    for r in g.to_dict("records"):
        st = _stats(r["spend"], r["orders"], r["value"], be, no_sales, R0, CPA0)
        vals = {x: str(r["d:" + x]) for x in dims}
        if any(v in ("Unknown", aa.NOT_TAGGED, "Other") for v in vals.values()):
            continue
        rows.append({"values": vals, **st, "share": aa._r(st["spend"] / tot_sp, 3) if tot_sp else None,
                     "lift": aa._r((st["roas"] / R0 - 1), 3) if st["roas"] is not None and R0 else None})
    keyf = {"poas": lambda r: r.get("poas_adj") if r.get("poas_adj") is not None else r.get("roas_adj") or 0,
            "roas": lambda r: r.get("roas_adj") or 0, "profit": lambda r: r.get("profit") or 0,
            "spend": lambda r: r["spend"], "orders": lambda r: r.get("orders") or 0, "cpa": lambda r: -(r.get("cpa") or 1e12)}[sort]
    enough = [r for r in rows if no_sales or (r.get("orders") or 0) >= min_orders]
    top_rows = sorted(enough, key=keyf, reverse=True)[:top]
    # where money leaks: at least 1% of the spend, ranked by money lost after ads
    leaks = sorted([r for r in rows if (r.get("share") or 0) >= 0.01 and r.get("profit") is not None and r["profit"] < 0],
                   key=lambda r: r["profit"])[:10]
    if be is None:
        leaks = sorted([r for r in rows if (r.get("share") or 0) >= 0.01 and r.get("roas_adj") is not None],
                       key=lambda r: r["roas_adj"])[:10]
    total = _stats(d.spend.sum(), d.orders.sum(min_count=1), d.value.sum(min_count=1), be, no_sales, R0, CPA0)
    notes = _notes(src, note, d, all_dims, no_sales)
    notes.append(f"Ranked on the cautious {'POAS' if sort == 'poas' else sort.upper() if sort in ('roas', 'cpa') else sort}: "
                 f"each combination borrows {PRIOR_ORDERS} orders' worth of the average, so thin wins don't top the list. "
                 f"Firm = {FIRM}+ orders, Likely = {LIKELY}+, Hunch = fewer.")
    if not enough and rows:
        notes.append(f"No combination has {min_orders:g} or more orders. Lower the minimum or use fewer traits.")
    return {**base, "ok": True, "rows": top_rows, "leaks": leaks, "count": len(rows), "kept": len(enough), "total": total,
            "breakeven_roas": be, "no_sales": no_sales, "notes": notes}
