"""Live forecasts, budget what-ifs, keep or cut, and optimization tick boxes (PRD 19, section 9 tab 1).

All numbers stand on the last day of data. Meta keeps adding conversions for a few days, so the newest 3 days look a
little worse than they will; the screen says so.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from core.oracle import backtest as B
from core.oracle import model as M
from core.oracle import store
from core.oracle.panel import POOL_LABEL, Panel, load, load_cached, open_warehouse
from core.oracle.train import current_params

INCREMENTAL = {"prospecting": 1.0, "retargeting": 0.5, "past_buyers": 0.3}   # PRD 19 section 5; replace with lift tests
DEFAULT_B = 0.6
UNSETTLED = 3


def _dates(p: Panel, start: str | None, end: str | None) -> tuple[date, date, int, int]:
    last = p.days[-1].date()
    s = date.fromisoformat(start) if start else last + timedelta(days=1)
    e = date.fromisoformat(end) if end else s + timedelta(days=13)
    if e < s:
        s, e = e, s
    s = max(s, last + timedelta(days=1))
    e = max(e, s)
    e = min(e, s + timedelta(days=89))
    return s, e, (e - s).days + 1, (s - last).days


def _grade(w: float) -> str:
    return "Measured" if w >= 0.5 else ("Estimated" if w >= 0.15 else "Borrowed")


def _grade_why(w: float) -> str:
    return (f"{w * 100:.0f}% of this forecast comes from its own results; the rest comes from similar campaigns "
            "in the same funnel pool.")


def _ctx(root: Path, p: Panel | None = None) -> dict[str, Any]:
    p = p or load_cached(root)
    params, raw = current_params(root)
    rep = store.load_report(root) or {}
    b = float(((raw.get("budget_b") or {}).get("b")) or DEFAULT_B)
    bsd = float(((raw.get("budget_b") or {}).get("sd")) or 0.15)
    # One break-even for the whole app: the brand's own (all costs after the product), else the order margin.
    from core.console.api import breakeven
    be = breakeven(Path(root)) or (p.breakeven(p.n_days - 1) if p.n_days else 0.0)
    margin = 1.0 / be if be else (float(p.margin[-1]) if p.n_days else 0.0)
    from core.oracle.stack import load_learned
    return {"p": p, "params": params, "raw": raw, "report": rep, "b": b, "bsd": bsd, "be": be, "margin": margin,
            "root": Path(root), "learned": load_learned(Path(root))}


def _extras(c: dict[str, Any]) -> Any:
    """Every other data source, loaded once per context (only needed when the learner is in use)."""
    if "extras" not in c:
        from core.oracle.features import load_extras
        con = open_warehouse(c["root"])
        try:
            c["extras"] = load_extras(con, c["p"], c["root"])
        finally:
            con.close()
    return c["extras"]


def _learned_mult(c: dict[str, Any], level: str, h: int, sts: dict[str, Any], roas: np.ndarray, daily: np.ndarray,
                  off: int, share: float) -> np.ndarray:
    from core.oracle.stack import live_multiplier
    p: Panel = c["p"]
    try:
        return live_multiplier(c.get("learned") or {}, p, _extras(c), p.n_days - 1, level, h, sts, roas, daily,
                               start_offset=off, event_share=share)
    except (RuntimeError, ValueError, KeyError, IndexError):
        return np.ones(len(roas))


def _accuracy(rep: dict[str, Any], level: str, h: int) -> dict[str, Any] | None:
    hold = rep.get("holdout") or {}
    keys = [k for k in hold if k.startswith(level + ":")]
    if not keys:
        return None
    k = min(keys, key=lambda x: abs(int(x.split(":")[1]) - h))
    v = hold[k]
    return {"horizon": v["h"], "wape": v["wape"], "naive": v.get("wape_naive28"), "coverage80": v.get("coverage80"),
            "gap_closed": v.get("gap_closed"), "noise_floor": v.get("noise_floor")}


def forecast_level(root: Path, level: str = "campaign", start: str | None = None, end: str | None = None,
                   mults: dict[str, float] | None = None, campaign_id: str | None = None,
                   ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    """Forecast every live entity of a level (optionally only inside one campaign) over [start, end]."""
    c = ctx or _ctx(root)
    p: Panel = c["p"]
    if p.is_empty():
        return {"ok": False, "reason": "No ad data yet for this channel.", "rows": []}
    params = c["params"]
    t = p.n_days - 1
    s, e, h, off = _dates(p, start, end)
    sts = M.states(p, t, params)
    g = p.grids[level]
    st = sts[level]
    mults = mults or {}
    m = np.array([float(mults.get(eid, mults.get(g.campaign[i], 1.0))) for i, eid in enumerate(g.ids)])
    daily = st.spend7 / 7.0 * m
    share = p.event_share(s, e)
    roas, _ = M.forecast(p, t, h, params, level, daily_spend=daily, sts=sts, event_share=share, start_offset=off,
                         b_override=c["b"])
    learned_on = bool((c.get("learned") or {}).get("live_champion"))
    if learned_on:
        roas = roas * _learned_mult(c, level, h, sts, roas, daily, off, share)
    cal = (c["report"] or {}).get("calibration") or {}
    rng = B.apply_ranges(cal, level, h, roas, roas * daily * h) / np.maximum(roas, 1e-9)[:, None] if cal else \
        np.tile([0.6, 1.0, 1.5], (len(roas), 1))
    widen = np.exp(c["bsd"] * np.abs(np.log(np.maximum(m, 1e-3))))
    adj = range_adjust(c, level)
    lo_f = np.power(np.clip(rng[:, 0], 1e-6, None), adj) / widen
    hi_f = np.power(np.clip(rng[:, 2], 1e-6, None), adj) * widen
    margin = float(c["margin"])
    be = float(c["be"])
    ow = M.own_weight(p, t, params, level, st)
    naive = M.naive(st, 7)
    cg, cst = p.grids["campaign"], sts["campaign"]
    rows: list[dict[str, Any]] = []
    lo28 = max(0, t - 27)
    for i in np.flatnonzero(st.live):
        if campaign_id and g.campaign[i] != campaign_id:
            continue
        sp = float(daily[i] * h)
        r50 = float(roas[i])
        pool = g.pool[i]
        rev = sp * r50
        row = {
            "id": g.ids[i], "name": g.names[i], "level": level, "campaign_id": g.campaign[i],
            "campaign_name": cg.names[cg.index[g.campaign[i]]] if g.campaign[i] in cg.index else "",
            "pool": pool, "pool_label": POOL_LABEL.get(pool, pool),
            "spend_7d": round(float(st.spend7[i])), "roas_7d": round(float(naive[i]), 2),
            "roas_28d": round(float(st.rev28[i] / st.spend28[i]), 2) if st.spend28[i] > 0 else None,
            "budget_mult": round(float(m[i]), 3), "daily_spend": round(float(daily[i])),
            "spend": round(sp), "roas": round(r50, 2),
            "roas_p10": round(r50 * float(lo_f[i]), 2), "roas_p90": round(r50 * float(hi_f[i]), 2),
            "revenue": round(rev), "revenue_p10": round(rev * float(lo_f[i])), "revenue_p90": round(rev * float(hi_f[i])),
            "gross_profit": round(rev * margin - sp),
            "gross_profit_p10": round(rev * float(lo_f[i]) * margin - sp),
            "gross_profit_p90": round(rev * float(hi_f[i]) * margin - sp),
            "poas": round(r50 * margin, 2), "marginal_roas": round(c["b"] * r50, 2),
            "incremental_roas": round(r50 * INCREMENTAL.get(pool, 1.0), 2),
            "own_share": round(float(ow[i]), 3), "grade": _grade(float(ow[i])), "grade_why": _grade_why(float(ow[i])),
            "age_days": int(st.age[i]),
            "history": {"spend": [round(float(x)) for x in g.spend[i, lo28 : t + 1]],
                        "revenue": [round(float(x)) for x in g.revenue[i, lo28 : t + 1]]},
        }
        if level != "campaign" and g.campaign[i] in cg.index:
            j = cg.index[g.campaign[i]]
            row["campaign_roas_7d"] = round(float(cst.rev7[j] / cst.spend7[j]), 2) if cst.spend7[j] > 0 else None
            row["share_of_campaign_7d"] = round(float(st.spend7[i] / cst.spend7[j]), 3) if cst.spend7[j] > 0 else 0.0
        rows.append(row)
    rows.sort(key=lambda r: -r["spend"])
    tot_s = sum(r["spend"] for r in rows)
    tot_r = sum(r["revenue"] for r in rows)
    by_pool: dict[str, dict[str, float]] = {}
    for r in rows:
        bp = by_pool.setdefault(r["pool"], {"spend": 0.0, "revenue": 0.0})
        bp["spend"] += r["spend"]
        bp["revenue"] += r["revenue"]
    return {
        "ok": True, "level": level, "as_of": p.days[-1].date().isoformat(), "unsettled_days": UNSETTLED,
        "start": s.isoformat(), "end": e.isoformat(), "days": h, "event_share": round(share, 3),
        "margin": round(margin, 4), "breakeven_roas": round(be, 2), "budget_b": round(c["b"], 3),
        "rows": rows,
        "totals": {"spend": round(tot_s), "revenue": round(tot_r), "roas": round(tot_r / tot_s, 2) if tot_s else None,
                   "gross_profit": round(tot_r * margin - tot_s), "poas": round(tot_r * margin / tot_s, 2) if tot_s else None,
                   "by_pool": {k: {"spend": round(v["spend"]), "revenue": round(v["revenue"]),
                                   "roas": round(v["revenue"] / v["spend"], 2) if v["spend"] else None}
                               for k, v in by_pool.items()}},
        "accuracy": _accuracy(c["report"], level, h), "version": (c["report"] or {}).get("version"),
        "range_adjust": round(adj, 3), "model": "learned" if learned_on else "oracle",
    }


def range_adjust(c: dict[str, Any], level: str) -> float:
    """Adaptive ranges: once 30+ live forecasts at this level are scored, stretch or shrink the range (in log
    terms) so that about 8 in 10 real results land inside. 1.0 = the backtest's own range."""
    if "live_acc" not in c:
        try:
            c["live_acc"] = live_accuracy(c["root"]) if c.get("root") else {}
        except Exception:   # the ledger is busy or missing: keep the backtest range
            c["live_acc"] = {}
    rows = [b for b in (c["live_acc"] or {}).get("by", []) if b["level"] == level]
    n = sum(b["n"] for b in rows)
    if n < 30:
        return 1.0
    cov = sum(b["coverage80"] * b["n"] for b in rows) / n
    return float(np.clip(1.0 + 2.5 * (0.8 - cov), 0.7, 1.8))


def budget_curve(root: Path, campaign_id: str, start: str | None = None, end: str | None = None,
                 ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    """Revenue, gross profit and ROAS for one campaign across budget levels (0.5x to 2x of today)."""
    c = ctx or _ctx(root)
    pts = []
    for mlt in (0.5, 0.75, 1.0, 1.25, 1.5, 2.0):
        f = forecast_level(root, "campaign", start, end, {campaign_id: mlt}, ctx=c)
        row = next((r for r in f.get("rows", []) if r["id"] == campaign_id), None)
        if row:
            pts.append({"mult": mlt, "spend": row["spend"], "revenue": row["revenue"], "roas": row["roas"],
                        "gross_profit": row["gross_profit"], "marginal_roas": row["marginal_roas"],
                        "roas_p10": row["roas_p10"], "roas_p90": row["roas_p90"]})
    best = max(pts, key=lambda x: x["gross_profit"]) if pts else None
    return {"campaign_id": campaign_id, "points": pts, "best_mult_for_profit": best["mult"] if best else None,
            "b": round(c["b"], 3), "b_sd": round(c["bsd"], 3),
            "note": "Learned from past budget changes compared with the rest of the pool. Beyond 1.5x the account "
                    "has little history, so treat it as a test."}


def ads(root: Path, campaign_id: str, start: str | None = None, end: str | None = None,
        ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    """Keep, watch or cut for each live ad in a campaign. Ranking ads is hard (see accuracy), so a cut needs both a
    weak recent ROAS and a small share of Meta's own spend."""
    c = ctx or _ctx(root)
    f = forecast_level(root, "ad", start, end, campaign_id=campaign_id, ctx=c)
    p: Panel = c["p"]
    t = p.n_days - 1
    raw = c["raw"].get("ranker") or {}
    if raw:
        from dataclasses import replace as _r
        rp = c["params"].with_level("ad", _r(c["params"].ad, half_life=float(raw.get("half_life", 3)),
                                              k_days=float(raw.get("k_days", 0)), delta=float(raw.get("delta", 0))))
        sts = M.states(p, t, rp)
        rk, _ = M.forecast(p, t, 14, rp, "ad", sts=sts)
    else:
        rk = None
    g = p.grids["ad"]
    rep_rank = ((c["report"] or {}).get("rank") or {}).get("ad") or {}
    for r in f.get("rows", []):
        i = g.index[r["id"]]
        rr = float(rk[i]) if rk is not None else r["roas_7d"]
        camp = r.get("campaign_roas_7d") or 0.0
        rel = rr / camp if camp else 1.0
        sh = float(r.get("share_of_campaign_7d") or 0.0)
        i28 = float(g.spend[i, max(0, t - 27) : t + 1].sum())
        expected_orders = i28 * camp / max(p.aov, 1.0)
        enough = expected_orders >= 2.0      # at the campaign's ROAS it should have sold 2+ orders by now
        if rel < 0.6 and sh < 0.15 and enough:
            v, why = "Cut", (f"Recent ROAS is {rel * 100:.0f}% of the campaign's, Meta gives it only {sh * 100:.0f}% of "
                             f"spend, and at the campaign's ROAS it should have sold about {expected_orders:.0f} orders "
                             "in 28 days.")
        elif rel < 0.6 and sh < 0.15:
            v, why = "Watch", (f"Weak so far ({rel * 100:.0f}% of the campaign's ROAS), but at the campaign's ROAS it "
                               f"would have sold only about {expected_orders:.1f} orders in 28 days. Too early to call.")
        elif rel < 0.85 or sh < 0.05:
            v, why = "Watch", f"Recent ROAS is {rel * 100:.0f}% of the campaign's; Meta gives it {sh * 100:.0f}% of spend."
        else:
            v, why = "Keep", f"Holding up: {rel * 100:.0f}% of the campaign's ROAS with {sh * 100:.0f}% of spend."
        r.update({"verdict": v, "why": why, "rank_roas": round(rr, 2), "relative_to_campaign": round(rel, 2),
                  "expected_orders_28d": round(expected_orders, 1)})
    order = {"Cut": 0, "Watch": 1, "Keep": 2}
    f["rows"] = sorted(f.get("rows", []), key=lambda r: (order[r["verdict"]], -r["spend"]))
    f["rank_skill"] = rep_rank
    f["rank_note"] = ("In past weeks, ordering ads inside a campaign by any rule was right only "
                      f"{(rep_rank.get('oracle') or 0.5) * 100:.0f}% of the time (a coin flip is 50%). "
                      f"Meta's own spend split scored {(rep_rank.get('meta_share') or 0.5) * 100:.0f}%. "
                      "So treat Cut as a small test, not a verdict.")
    return f


# ------------------------------------------------------------------ optimizations (test ideas, two bounds)

def _breakdown(con: Any, campaign_id: str, since: date) -> dict[str, pd.DataFrame]:
    out: dict[str, pd.DataFrame] = {}
    try:
        out["placement"] = con.execute(
            "select publisher_platform || ' / ' || platform_position as k, sum(try_cast(spend as double)) as spend, "
            "sum(try_cast(purchase_value as double)) as revenue from raw.meta_campaign_daily_by_placement "
            "where cast(campaign_id as varchar) = ? and try_cast(date_start as date) >= ? group by 1",
            [campaign_id, since]).df()
    except Exception:
        out["placement"] = pd.DataFrame()
    try:
        out["age"] = con.execute(
            "select age as k, sum(try_cast(spend as double)) as spend, sum(try_cast(purchase_value as double)) as revenue "
            "from raw.meta_campaign_monthly_by_age_gender where cast(campaign_id as varchar) = ? and month >= ? group by 1",
            [campaign_id, since.strftime("%Y-%m")]).df()
        out["gender"] = con.execute(
            "select gender as k, sum(try_cast(spend as double)) as spend, sum(try_cast(purchase_value as double)) as revenue "
            "from raw.meta_campaign_monthly_by_age_gender where cast(campaign_id as varchar) = ? and month >= ? group by 1",
            [campaign_id, since.strftime("%Y-%m")]).df()
    except Exception:
        out["age"], out["gender"] = pd.DataFrame(), pd.DataFrame()
    return out


def options(root: Path, campaign_id: str, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    """The tick boxes for one campaign: each placement, age band and gender with its recent spend share and ROAS."""
    c = ctx or _ctx(root)
    p: Panel = c["p"]
    since = (p.days[-1] - pd.Timedelta(days=27)).date()
    con = open_warehouse(root)
    try:
        bd = _breakdown(con, campaign_id, since)
    finally:
        con.close()
    out: dict[str, Any] = {"campaign_id": campaign_id, "since": since.isoformat()}
    for kind, df in bd.items():
        items = []
        if not df.empty:
            tot = float(df["spend"].fillna(0).sum())
            df = df.fillna({"spend": 0.0, "revenue": 0.0})
            for r in df.sort_values("spend", ascending=False).itertuples(index=False):
                sp = float(r.spend or 0)
                rv = float(r.revenue or 0)
                if sp <= 0:
                    continue
                items.append({"key": str(r.k), "spend": round(sp), "share": round(sp / tot, 3) if tot else 0,
                              "roas": round(rv / sp, 2)})
        out[kind] = items
    return out


def scenario(root: Path, campaign_id: str, budget_mult: float = 1.0, start: str | None = None, end: str | None = None,
             exclude: dict[str, list[str]] | None = None, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    """Budget change plus optimization tick boxes for one campaign. Optimizations come back as a low and a high
    bound: 'drop' (that spend and its revenue simply go away) and 'reallocate' (Meta moves the spend to what is
    left, which then earns its marginal ROAS = b x its average). The truth is usually in between."""
    c = ctx or _ctx(root)
    base = forecast_level(root, "campaign", start, end, {campaign_id: 1.0}, ctx=c)
    scen = forecast_level(root, "campaign", start, end, {campaign_id: budget_mult}, ctx=c)
    b0 = next((r for r in base.get("rows", []) if r["id"] == campaign_id), None)
    s0 = next((r for r in scen.get("rows", []) if r["id"] == campaign_id), None)
    if not b0 or not s0:
        return {"ok": False, "reason": "This campaign has not spent in the last 7 days."}
    exclude = {k: v for k, v in (exclude or {}).items() if v}
    levers: list[dict[str, Any]] = []
    sp, rv = float(s0["spend"]), float(s0["revenue"])
    lo_rev, hi_rev, lo_sp = rv, rv, sp
    if exclude:
        opts = options(root, campaign_id, ctx=c)
        margin = float(base["margin"])
        for kind, keys in exclude.items():
            items = {it["key"]: it for it in opts.get(kind, [])}
            tot = sum(it["spend"] for it in items.values()) or 0.0
            if not tot:
                continue
            ex_s = sum(items[k]["spend"] for k in keys if k in items)
            ex_r = sum(items[k]["spend"] * items[k]["roas"] for k in keys if k in items)
            rest_s, rest_r = tot - ex_s, sum(it["spend"] * it["roas"] for it in items.values()) - ex_r
            if ex_s <= 0 or rest_s <= 0:
                continue
            share_s = ex_s / tot
            share_r = ex_r / max(ex_r + rest_r, 1e-9)
            rest_roas = rest_r / rest_s
            # scale the 28-day mix onto the forecast window
            drop_sp, drop_rev = sp * (1 - share_s), rv * (1 - share_r)
            realloc_rev = rv * (1 - share_r) + sp * share_s * c["b"] * rest_roas * (rv / sp) / max(
                (ex_r + rest_r) / tot, 1e-9)
            levers.append({
                "kind": kind, "excluded": keys, "share_of_spend": round(share_s, 3), "share_of_revenue": round(share_r, 3),
                "excluded_roas": round(ex_r / ex_s, 2), "rest_roas": round(rest_roas, 2),
                "drop": {"spend": round(drop_sp), "revenue": round(drop_rev), "roas": round(drop_rev / drop_sp, 2),
                         "gross_profit": round(drop_rev * margin - drop_sp)},
                "reallocate": {"spend": round(sp), "revenue": round(realloc_rev), "roas": round(realloc_rev / sp, 2),
                               "gross_profit": round(realloc_rev * margin - sp)},
                "label": "Test idea",
                "note": "Meta still spends up to about 5% on excluded placements, and it may not move the spend "
                        "the way this assumes. Run it as a test and the Oracle will score it.",
            })
            lo_rev, hi_rev = min(lo_rev, drop_rev, realloc_rev), max(hi_rev, drop_rev, realloc_rev)
            lo_sp = min(lo_sp, drop_sp)
    return {"ok": True, "campaign_id": campaign_id, "budget_mult": budget_mult, "base": b0, "scenario": s0,
            "levers": levers, "range_with_levers": {"revenue_low": round(lo_rev), "revenue_high": round(hi_rev),
                                                    "spend_low": round(lo_sp)},
            "curve": budget_curve(root, campaign_id, start, end, ctx=c)}


# ------------------------------------------------------------------ the ledger (daily)

def record(root: Path, horizons: tuple[int, ...] = (7, 14, 30), ctx: dict[str, Any] | None = None) -> int:
    """Write today's forecasts for every live campaign, ad set and ad into the ledger."""
    c = ctx or _ctx(root)
    p: Panel = c["p"]
    if p.is_empty():
        return 0
    last = p.days[-1].date()
    made = pd.Timestamp.now()
    version = (c["report"] or {}).get("version") or "default"
    rows = []
    for level in ("campaign", "adset", "ad"):
        for h in horizons:
            s, e = last + timedelta(days=1), last + timedelta(days=h)
            f = forecast_level(root, level, s.isoformat(), e.isoformat(), ctx=c)
            used = f.get("model", "oracle")
            other = _other_model(c, level, h, f, used)
            for r in f.get("rows", []):
                pid = f"{last.isoformat()}:{p.channel}:{level}:{r['id']}:{h}:base"
                rows.append((pid, made, last, version, used, p.channel, level, r["id"], r["name"][:200], r["pool"], h,
                             s, e, "base", float(r["spend"]), float(r["roas"]), float(r["roas_p10"]), float(r["roas"]),
                             float(r["roas_p90"]), float(r["roas_7d"])))
                k = other.get(r["id"])
                if k is not None:
                    name = "oracle" if used == "learned" else "learned"
                    rows.append((pid[: -len("base")] + name, made, last, version, name, p.channel, level, r["id"],
                                 r["name"][:200], r["pool"], h, s, e, "base", float(r["spend"]), float(r["roas"]) * k,
                                 float(r["roas_p10"]) * k, float(r["roas"]) * k, float(r["roas_p90"]) * k,
                                 float(r["roas_7d"])))
    con = store.connect(root)
    try:
        con.executemany("insert or replace into oracle_predictions values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        rows)
    finally:
        con.close()
    return len(rows)


def _other_model(c: dict[str, Any], level: str, h: int, f: dict[str, Any], used: str) -> dict[str, float]:
    """For the ledger: the factor that turns today's forecast into the other model's (champion vs challenger)."""
    lr = c.get("learned") or {}
    if not lr.get("model"):
        return {}
    p: Panel = c["p"]
    params = c["params"]
    t = p.n_days - 1
    sts = M.states(p, t, params)
    g = p.grids[level]
    daily = sts[level].spend7 / 7.0
    roas, _ = M.forecast(p, t, h, params, level, daily_spend=daily, sts=sts, b_override=c["b"])
    mult = _learned_mult(c, level, h, sts, roas, daily, 1, float(f.get("event_share") or 0.0))
    k = (1.0 / np.maximum(mult, 1e-6)) if used == "learned" else mult
    return {g.ids[i]: float(k[i]) for i in range(len(g.ids))}


def champion_check(root: Path, min_pairs: int = 60) -> dict[str, Any]:
    """Champion vs challenger on the live ledger: the same entity, day and window, scored at the real spend. The
    learner takes over when it is at least 1 point better; it steps back when it is worse."""
    from core.oracle.stack import load_learned, save_learned
    lr = load_learned(root)
    if not lr or not store.path(root).exists():
        return {"pairs": 0}
    con = store.connect(root)
    try:
        df = con.execute("""
            select p.model, p.as_of, p.level, p.entity_id, p.horizon, s.actual_revenue, s.pred_revenue_at_actual_spend as pred
            from oracle_scores s join oracle_predictions p using (pred_id) where s.actual_spend > 0""").df()
    finally:
        con.close()
    if df.empty:
        return {"pairs": 0}
    w = df.pivot_table(index=["as_of", "level", "entity_id", "horizon"], columns="model", values="pred", aggfunc="first")
    act = df.groupby(["as_of", "level", "entity_id", "horizon"])["actual_revenue"].first()
    if "oracle" not in w or "learned" not in w:
        return {"pairs": 0}
    both = w.dropna(subset=["oracle", "learned"]).join(act)
    n = int(len(both))
    if n < min_pairs:
        return {"pairs": n, "note": f"{n} of {min_pairs} matched forecasts scored so far"}
    wo, wl = B.wape(both["oracle"], both["actual_revenue"]), B.wape(both["learned"], both["actual_revenue"])
    was = bool(lr.get("live_champion"))
    now = wl < wo - 0.01 if not was else wl <= wo
    lr["live_champion"] = bool(now)
    lr["live_note"] = (f"Live check on {n} matched forecasts: learner error {wl:.3f} vs structural {wo:.3f}. "
                       + ("The learner is in charge." if now else "The structural model is in charge."))
    save_learned(root, lr)
    return {"pairs": n, "learned": round(wl, 4), "oracle": round(wo, 4), "learned_in_charge": now}


def score(root: Path, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    """Score every ledger prediction whose window closed at least 3 days ago (efficiency mode: at the real spend)."""
    c = ctx or _ctx(root)
    p: Panel = c["p"]
    if p.is_empty():
        return {"scored": 0}
    cutoff = p.days[-1].date() - timedelta(days=UNSETTLED)
    con = store.connect(root)
    try:
        todo = con.execute("select pred_id, level, entity_id, start_date, end_date, pred_roas, p10, p90, naive_roas "
                           "from oracle_predictions where end_date <= ? and pred_id not in (select pred_id from oracle_scores)",
                           [cutoff]).fetchall()
        out = []
        for pid, level, eid, s, e, pr, p10, p90, nr in todo:
            g = p.grids.get(level)
            if g is None:
                continue
            a, b = p.day_index(s), p.day_index(e)
            i = g.index.get(eid)
            sp = float(g.spend[i, a : b + 1].sum()) if i is not None else 0.0
            rv = float(g.revenue[i, a : b + 1].sum()) if i is not None else 0.0
            inside = bool(sp > 0 and p10 * sp <= rv <= p90 * sp)
            out.append((pid, pd.Timestamp.now(), sp, rv, pr * sp, nr * sp, inside))
        if out:
            con.executemany("insert or replace into oracle_scores values (?, ?, ?, ?, ?, ?, ?)", out)
    finally:
        con.close()
    return {"scored": len(out)}


def live_accuracy(root: Path) -> dict[str, Any]:
    """How the live ledger has done so far (only windows that really spent count)."""
    if not store.path(root).exists():
        return {"n": 0}
    con = store.connect(root)
    try:
        df = con.execute("""
            select p.pred_id, p.level, p.horizon, p.as_of, p.model, s.actual_spend, s.actual_revenue, s.pred_revenue_at_actual_spend as pred,
                   s.naive_revenue_at_actual_spend as naive, s.inside_range
            from oracle_scores s join oracle_predictions p using (pred_id) where s.actual_spend > 0""").df()
    finally:
        con.close()
    if df.empty:
        return {"n": 0, "note": "The first live forecasts are scored once their window has closed and settled."}
    out: dict[str, Any] = {"n": int(len(df)), "by": [], "by_model": []}
    for mdl, d in df.groupby("model"):
        out["by_model"].append({"model": mdl, "n": int(len(d)), "wape": round(B.wape(d["pred"], d["actual_revenue"]), 4)})
    df = df[df["pred_id"].str.endswith(":base")]          # the model that was in charge that day
    for (lv, h), d in df.groupby(["level", "horizon"]):
        w = B.wape(d["pred"], d["actual_revenue"])
        n = B.wape(d["naive"], d["actual_revenue"])
        out["by"].append({"level": lv, "horizon": int(h), "n": int(len(d)), "wape": round(w, 4),
                          "naive": round(n, 4), "coverage80": round(float(d["inside_range"].mean()), 4),
                          "skill": round(1 - w / n, 4) if n and not math.isnan(n) else None})
    return out


def daily(root: Path) -> dict[str, Any]:
    """The daily job: score what matured, write today's forecasts, and on Mondays re-tune."""
    from core.oracle.train import train
    p = load(root)
    rep = store.load_report(root)
    retrained = None
    if rep is None or date.today().weekday() == 0:
        retrained = train(root, panel=p)
    sc = score(root, ctx=_ctx(root, p))
    champ = champion_check(root)
    c = _ctx(root, p)
    n = record(root, ctx=c)
    return {"scored": sc.get("scored", 0), "recorded": n, "champion": champ,
            "retrained": (retrained or {}).get("version"), "promoted": (retrained or {}).get("promoted")}
