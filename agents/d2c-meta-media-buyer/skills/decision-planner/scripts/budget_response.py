"""What past budget changes did to ROAS, so the scale step is learned from this account instead of a flat 20%.

    python agents/d2c-meta-media-buyer/skills/decision-planner/scripts/budget_response.py clients/<brand>

Reads the warehouse only (main.budget_events, main.meta_daily_insights); run `python -m core.memory.derived` first
if main.budget_events is missing. Writes outputs/decision-planner/
  budget_steps.csv     one row per budget change: step %, spend and ROAS 7 days before and 3 / 7 days after,
                       the same for the rest of the account, net ROAS change, marginal ROAS, flags
  budget_bands.csv     per step band: changes, median net ROAS change with a 90% range, share that held,
                       median marginal ROAS, median CPA change
  budget_summary.json  the learned step and how sure it is

Net ROAS change = (entity ROAS after / before) / (rest of account ROAS after / before) - 1, so a sale or a slow
week that hit the whole account cancels out. Marginal ROAS = extra value per extra rupee, with the after value
deflated by the rest-of-account change. The change day itself is left out of both windows.

A change is "clean" when the same budget was not changed again inside the 3-day window after it; only clean
changes with enough purchases before (min_purchases_before) and spend on most days count toward the bands.
The learned step is the largest increase band whose median net change stays above -tolerance and whose median
marginal ROAS clears break-even, on at least min_changes clean changes. It is firm when the band's 90% range
lower end also stays above -2x tolerance. Otherwise the default (tuning decisions.scale_step_pct) stands.
"""

from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.tuning import Tuning

BANDS = [(-1000, 0, "cut"), (0, 10, "+0-10%"), (10, 20, "+10-20%"), (20, 30, "+20-30%"), (30, 50, "+30-50%"),
         (50, 100, "+50-100%"), (100, 1e9, "over +100%")]
DEFAULTS = {"tolerance_pct": 10.0, "min_changes": 8, "min_purchases_before": 3, "ramp_gap_days": 3, "max_sale_mix_gap": 0.34, "pre_days": 7, "post_days": 3, "post_days_long": 7}


def band(step: float) -> str:
    for lo, hi, name in BANDS:
        if lo < step <= hi:
            return name
    return "cut"


def _knobs(root: Path) -> dict:
    t = Tuning(root)
    k = {key: t.get(f"budget_learning.{key}", v) for key, v in DEFAULTS.items()}
    k["default_step_pct"] = t.get("decisions.scale_step_pct", 20)
    return k


def _breakeven(root: Path) -> float | None:
    try:
        from core.sim.run import breakeven
        return breakeven(root)
    except BaseException:
        return None


def load(con) -> tuple[pd.DataFrame, pd.DataFrame]:
    ev = con.execute("SELECT * FROM main.budget_events").df()
    d = con.execute("""SELECT date, level, entity_id, CAST(spend AS DOUBLE) AS spend, CAST(purchase_value AS DOUBLE) AS "value",
                              CAST(purchases AS DOUBLE) AS purchases, coalesce(is_promo_day, false) AS promo
                       FROM main.meta_daily_insights WHERE level IN ('account','campaign','adset')""").df()
    d["date"] = pd.to_datetime(d.date)
    return ev, d


def _win(s: pd.DataFrame, a, b) -> tuple[float, float, float, int]:
    w = s[(s.date >= a) & (s.date <= b)]
    return float(w.spend.sum()), float(w.value.sum()), float(w.purchases.sum()), int((w.spend > 0).sum())


def _share(promo: set, a, b) -> float:
    days = pd.date_range(a, b)
    return sum(d in promo for d in days) / max(len(days), 1)


def _at(s: pd.DataFrame, acct: pd.DataFrame, promo: set, day, k: dict, end=None) -> dict | None:
    """Before / after numbers for one entity around a change on `day` (or a ramp of changes from `day` to `end`).
    The week before ends the day before the first change; the window after starts the day after the last one.
    None when the week before had no spend."""
    end = end if end is not None else day
    pre = (day - timedelta(days=k["pre_days"]), day - timedelta(days=1))
    sp0, v0, p0, n0 = _win(s, *pre)
    if sp0 <= 0:
        return None
    hs, hv, _, _ = _win(s, day - timedelta(days=67), day - timedelta(days=k["pre_days"] + 1))
    ap0, av0, _, _ = _win(acct, *pre)
    roas0 = v0 / sp0
    r = {"spend_before": sp0, "value_before": v0, "purchases_before": p0, "roas_before": roas0,
         "pre_lift": roas0 / (hv / hs) if hs > 0 and hv > 0 else None,      # how lucky the week before was
         "sale_share_before": _share(promo, *pre),
         "enough_before": bool(p0 >= k["min_purchases_before"] and n0 >= k["pre_days"] - 2)}
    for tag, n in (("3d", k["post_days"]), ("7d", k["post_days_long"])):
        post = (end + timedelta(days=1), end + timedelta(days=n))
        sp1, v1, p1, _ = _win(s, *post)
        ap1, av1, _, _ = _win(acct, *post)
        rest0 = (av0 - v0) / (ap0 - sp0) if ap0 - sp0 > 0 else None
        rest1 = (av1 - v1) / (ap1 - sp1) if ap1 - sp1 > 0 else None
        f = rest1 / rest0 if rest0 and rest1 else None                       # what the rest of the account did
        roas1 = v1 / sp1 if sp1 else None
        r.update({f"spend_after_{tag}": sp1, f"value_after_{tag}": v1, f"roas_after_{tag}": roas1,
                  f"spend_change_{tag}": (sp1 / n) / (sp0 / k["pre_days"]) - 1, f"rest_factor_{tag}": f,
                  f"net_raw_{tag}": (roas1 / roas0) / f - 1 if roas1 is not None and f and roas0 else None,
                  f"cf_value_{tag}": sp1 * roas0 * f if f else None,
                  f"cpa_change_{tag}": ((sp1 / p1) / (sp0 / p0) - 1) if p0 and p1 else None,
                  f"sale_share_{tag}": _share(promo, *post)})
    return r


def baseline(by: dict, acct: pd.DataFrame, promo: set, ev: pd.DataFrame, k: dict, last_day) -> pd.DataFrame:
    """The same numbers on days with no budget change within a week either side, sale-free, every 3rd day."""
    changed: dict[str, list] = {}
    for e in ev.itertuples():
        changed.setdefault(str(e.entity_id), []).append(e.date)
    levels = set(ev.level)
    rows = []
    for (lvl, eid), s in by.items():
        if lvl not in levels:
            continue
        cds = changed.get(eid, [])
        days = s.loc[s.spend > 0, "date"]
        for day in days.iloc[k["pre_days"]::3]:
            if day + timedelta(days=k["post_days_long"]) > last_day or any(abs((day - c).days) <= 7 for c in cds):
                continue
            r = _at(s, acct, promo, day, k)
            if r and r["enough_before"] and abs(r["sale_share_before"] - r["sale_share_3d"]) <= k["max_sale_mix_gap"] and r["net_raw_3d"] is not None:
                rows.append(r)
    return pd.DataFrame(rows)


def _expect(base: pd.DataFrame):
    """How much of the week-before ROAS carries into the days after when nothing changes, by how lucky the week
    before was (quintiles of pre_lift). Pooled: total value after / total counterfactual value, so a few
    zero-sale days in small campaigns do not drag the figure down the way a median of ratios does."""
    if base.empty or "pre_lift" not in base:
        return None, None
    b = base.dropna(subset=["pre_lift", "cf_value_3d", "cf_value_7d"])
    b = b[(b.cf_value_3d > 0) & (b.cf_value_7d > 0)]
    if len(b) < 50:
        return None, None
    edges = np.unique(np.quantile(b.pre_lift, [0, .2, .4, .6, .8, 1]))
    edges[0], edges[-1] = -np.inf, np.inf
    b = b.assign(bin=pd.cut(b.pre_lift, edges, labels=False))
    exp = {w: (b.groupby("bin")[f"value_after_{w}"].sum() / b.groupby("bin")[f"cf_value_{w}"].sum()).to_dict() for w in ("3d", "7d")}
    return edges, exp


def ramps(ev: pd.DataFrame, k: dict) -> pd.DataFrame:
    """Chain same-direction changes to one budget that sit at most ramp_gap_days apart into one ramp: a daily
    +20% staircase over four days is one +107% ramp, measured after its last step."""
    out = []
    for eid, g in ev.sort_values("event_time").groupby("entity_id", sort=False):
        cur = None
        for e in g.itertuples():
            up = e.new_budget > e.old_budget
            if cur and cur["up"] == up and (e.date - cur["end_date"]).days <= k["ramp_gap_days"]:
                cur.update(new_budget=e.new_budget, end_date=e.date, n_changes=cur["n_changes"] + 1)
                continue
            if cur:
                out.append(cur)
            cur = {"event_time": e.event_time, "date": e.date, "end_date": e.date, "level": e.level, "entity_id": e.entity_id,
                   "entity_name": e.entity_name, "old_budget": e.old_budget, "new_budget": e.new_budget, "n_changes": 1, "up": up}
        if cur:
            out.append(cur)
    r = pd.DataFrame(out, columns=["event_time", "date", "end_date", "level", "entity_id", "entity_name", "old_budget",
                                   "new_budget", "n_changes", "up"])   # columns kept when no budget ever changed
    if r.empty:
        return r.drop(columns="up").assign(step_pct=pd.Series(dtype=float))
    r["step_pct"] = (100 * (r.new_budget / r.old_budget - 1)).round(1)
    return r.drop(columns="up").reset_index(drop=True)


def measure(ev: pd.DataFrame, d: pd.DataFrame, k: dict) -> tuple[pd.DataFrame, dict]:
    acct = d[d.level == "account"].groupby("date", as_index=False)[["spend", "value", "purchases"]].sum()
    promo = set(d.loc[(d.level == "account") & d.promo, "date"])
    by = {(lvl, str(eid)): g.sort_values("date") for (lvl, eid), g in d[d.level != "account"].groupby(["level", "entity_id"])}
    last_day = d.date.max() - timedelta(days=2)                              # the last two days are still settling
    ev = ev.copy()
    ev["date"] = pd.to_datetime(ev.date)
    base = baseline(by, acct, promo, ev, k, last_day)
    ev = ramps(ev, k)
    nxt = ev.groupby("entity_id").date.shift(-1)
    edges, exp = _expect(base)
    rows = []
    for i, e in ev.iterrows():
        s = by.get((e.level, str(e.entity_id)))
        r = _at(s, acct, promo, e.date, k, e.end_date) if s is not None else None
        if r is None:
            continue
        r = {"event_time": e.event_time, "date": e.date.date(), "level": e.level, "entity_id": e.entity_id,
             "entity_name": e.entity_name, "old_budget": e.old_budget, "new_budget": e.new_budget,
             "step_pct": e.step_pct, "band": band(e.step_pct), "n_changes": e.n_changes, "end_date": e.end_date.date(), **r}
        b = int(np.searchsorted(edges, r["pre_lift"], side="right") - 1) if edges is not None and r["pre_lift"] else None
        for w, n in (("3d", k["post_days"]), ("7d", k["post_days_long"])):
            carry = exp[w].get(b, 1.0) if exp and b is not None else 1.0
            cf = r[f"cf_value_{w}"]
            r[f"carry_no_change_{w}"] = carry
            r[f"expected_value_{w}"] = cf * carry if cf is not None else None
            r[f"net_roas_change_{w}"] = (r[f"value_after_{w}"] / r[f"expected_value_{w}"] - 1) if cf else None
            d0, d1 = r["spend_before"] / k["pre_days"], r[f"spend_after_{w}"] / n
            r[f"extra_spend_per_day_{w}"] = d1 - d0
            r[f"extra_value_per_day_{w}"] = (r[f"value_after_{w}"] - r[f"expected_value_{w}"] * (d0 * n) / max(r[f"spend_after_{w}"], 1e-9)) / n if cf else None
        nx = nxt.loc[i]
        r["changed_again_within_3d"] = bool(pd.notna(nx) and (nx - e.end_date).days <= k["post_days"])
        r["clean"] = bool(r["enough_before"] and not r["changed_again_within_3d"] and r["net_roas_change_3d"] is not None
                          and abs(r["sale_share_before"] - r["sale_share_3d"]) <= k["max_sale_mix_gap"]
                          and e.end_date + timedelta(days=k["post_days_long"]) <= last_day)
        rows.append(r)
    info = {"baseline_days": len(base),
            "carry_by_luck_quintile_3d": {str(kk): round(v, 3) for kk, v in (exp or {}).get("3d", {}).items()},
            "note": "carry = value after / (spend after x ROAS before x rest-of-account change) on days with no budget change; "
                    "quintile 0 = the unluckiest week before, 4 = the luckiest"}
    return pd.DataFrame(rows), info


def _pooled(g: pd.DataFrame, w: str) -> tuple[float | None, float | None]:
    ev = g[f"expected_value_{w}"].sum()
    net = float(g[f"value_after_{w}"].sum() / ev - 1) if ev > 0 else None
    up = g[g[f"extra_spend_per_day_{w}"] > 0]
    xs = up[f"extra_spend_per_day_{w}"].sum()
    marg = float(up[f"extra_value_per_day_{w}"].sum() / xs) if xs > 0 else None
    return net, marg


def _boot(g: pd.DataFrame, w: str, reps: int = 1000, seed: int = 11) -> tuple[float, float]:
    rng = np.random.default_rng(seed)
    xs = []
    for _ in range(reps):
        n, _ = _pooled(g.iloc[rng.integers(0, len(g), len(g))], w)
        if n is not None:
            xs.append(n)
    return float(np.percentile(xs, 5)), float(np.percentile(xs, 95))


def bands(steps: pd.DataFrame, k: dict, be: float | None, window: str = "3d") -> pd.DataFrame:
    """Per step band, spend-weighted: net ROAS change = total value after / total expected value - 1, and
    marginal ROAS = extra value per day / extra spend per day, with 90% ranges by resampling changes."""
    tol = k["tolerance_pct"] / 100
    rows = []
    for lo, hi, name in BANDS:
        g = steps[(steps.band == name) & steps.clean & steps[f"expected_value_{window}"].notna()]
        g = g[g[f"expected_value_{window}"] > 0]
        r = {"band": name, "changes": len(g), "changes_all": int((steps.band == name).sum()),
             "median_step_pct": float(g.step_pct.median()) if len(g) else None}
        if len(g):
            net, marg = _pooled(g, window)
            lo90, hi90 = _boot(g, window) if len(g) >= 3 else (None, None)
            x = g[f"net_roas_change_{window}"]
            r.update(net_roas_change=round(net, 3) if net is not None else None,
                     ci90_lo=round(lo90, 3) if lo90 is not None else None, ci90_hi=round(hi90, 3) if hi90 is not None else None,
                     share_held=round(float((x >= -tol).mean()), 2),
                     marginal_roas=round(marg, 2) if marg is not None and name != "cut" else None,
                     median_cpa_change=round(float(g[f"cpa_change_{window}"].median()), 3) if g[f"cpa_change_{window}"].notna().any() else None,
                     median_spend_change=round(float(g[f"spend_change_{window}"].median()), 3),
                     median_luck_before=round(float(g.pre_lift.median()), 2) if g.pre_lift.notna().any() else None)
            r["holds"] = bool(name != "cut" and len(g) >= k["min_changes"] and net is not None and net >= -tol
                              and (be is None or (marg or 0) >= be))
            r["firm"] = bool(r["holds"] and lo90 is not None and lo90 >= -2 * tol)
        rows.append(r)
    return pd.DataFrame(rows)


def learned(b: pd.DataFrame, k: dict, be: float | None) -> dict:
    ok = b[b.get("holds", pd.Series(False, index=b.index)).fillna(False).astype(bool)]
    order = [n for _, _, n in BANDS]
    if ok.empty:
        return {"step_pct": k["default_step_pct"], "source": "default", "firm": False,
                "why": f"No increase band has {k['min_changes']}+ clean changes that held ROAS within {k['tolerance_pct']:.0f}%"
                       + (f" and earned at least break-even ({be:.2f}) on the extra spend" if be else "") + "; the default step stands."}
    top = max(ok.band, key=order.index)
    r = ok[ok.band == top].iloc[0]
    step = int(round(r.median_step_pct))
    return {"step_pct": step, "band": top, "source": "account", "firm": bool(r.firm), "changes": int(r.changes),
            "net_roas_change": r.net_roas_change, "ci90": [r.ci90_lo, r.ci90_hi],
            "marginal_roas": r.marginal_roas,
            "why": f"{int(r.changes)} clean changes of {top}: net ROAS moved {100 * r.net_roas_change:+.0f}% "
                   f"(90% range {100 * r.ci90_lo:+.0f}% to {100 * r.ci90_hi:+.0f}%), and the extra spend earned ROAS "
                   f"{r.marginal_roas}" + (f" against break-even {be:.2f}" if be else "") + "."}


def run(path: str) -> dict:
    from core.memory import warehouse
    root = Path(path).resolve()
    con = warehouse.connect(root / "warehouse.duckdb", read_only=True)
    try:
        ev, d = load(con)
    finally:
        con.close()
    k = _knobs(root)
    be = _breakeven(root)
    out = root / "outputs" / "decision-planner"
    out.mkdir(parents=True, exist_ok=True)
    steps, base_info = measure(ev, d, k)
    if steps.empty:
        res = {"status": "NO_DATA", "changes": 0, "learned": learned(pd.DataFrame(columns=["band"]), k, be)}
    else:
        b = bands(steps, k, be, "3d")
        b7 = bands(steps, k, be, "7d").add_suffix("_7d").rename(columns={"band_7d": "band"})
        b = b.merge(b7[["band", "net_roas_change_7d", "share_held_7d", "marginal_roas_7d"]], on="band", how="left")
        steps.to_csv(out / "budget_steps.csv", index=False)
        b.to_csv(out / "budget_bands.csv", index=False)
        res = {"status": "OK", "changes": len(steps), "clean_changes": int(steps.clean.sum()),
               "period": [str(steps.date.min()), str(steps.date.max())], "breakeven_roas": be, "knobs": k, "baseline": base_info,
               "learned": learned(b, k, be),
               "bands": json.loads(b.to_json(orient="records")),
               "note": "Meta-attributed value; net of the rest of the account on the same days. Cuts are shown for "
                       "reference and never set the step."}
    (out / "budget_summary.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    return res


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    r = run(sys.argv[1])
    print(json.dumps({k: r[k] for k in ("status", "changes", "clean_changes", "learned") if k in r}, indent=1, default=str))
