"""Scenarios on monthly data (placements, ad sets, ads), day-of-week budgets and the optimisation goal.

Ad set, ad and placement numbers come from Meta by month, so these rules decide at a month end for the months that
follow. Same honesty as the daily replay: a decision uses months before it only; effects are the real later months.
"""

from __future__ import annotations

from fnmatch import fnmatch

import numpy as np

from core.sim.engine import Context, combos, csum, span
from core.engine import currency as _cur


def _months(test_from: str, test_to: str, months: list[str]) -> list[int]:
    return [i for i, m in enumerate(months) if test_from[:7] <= m <= test_to[:7]]


def _learn_pick(score_fn, settings: list[dict], mi: int, lookback: int = 6) -> tuple[int, list]:
    """Best setting over the `lookback` months before month mi (each scored with only the months before it)."""
    rng = list(range(max(1, mi - lookback), mi))
    if len(rng) < 3:
        return 0, []
    scores = [sum(score_fn(k, j) for j in rng) for k in settings]
    return int(np.argmax(np.round(scores))), [round(s) for s in scores]


def _gain(S, V, rest, be, eff, mode):
    return (S - V / be) if mode == "cut" else (S * rest * eff - V) / be


# ---------------------------------------------------------------- placements

def placements(con, be: float, rules: dict, test_from: str, test_to: str, mode: str, already_excluded=()) -> dict:
    d = con.execute("SELECT month, publisher_platform || ':' || platform_position AS pl, "
                    "sum(try_cast(spend AS DOUBLE)) s, sum(coalesce(try_cast(purchase_value AS DOUBLE), 0)) v "
                    "FROM raw.meta_campaign_monthly_by_placement GROUP BY 1, 2").df()
    if d.empty:
        return {"available": False, "why": "no placement data"}
    S = d.pivot_table(index="pl", columns="month", values="s", aggfunc="sum").fillna(0)
    V = d.pivot_table(index="pl", columns="month", values="v", aggfunc="sum").reindex_like(S).fillna(0)
    months, pls = list(S.columns), list(S.index)
    S, V = S.to_numpy(float), V.to_numpy(float)
    eff = float(rules["money"].get("move_efficiency", 0.8))
    grid = rules["monthly_rules"]["placement_exclusion"]["grid"]
    settings = combos(grid)

    def excluded(k, mi):
        lo = max(0, mi - int(k["lookback_months"]))
        s, v = S[:, lo:mi].sum(1), V[:, lo:mi].sum(1)
        tot = s.sum()
        roas = np.where(s > 0, v / np.where(s > 0, s, 1), 0)
        ex = (s >= k["min_spend_share"] * tot) & (roas < k["share_of_breakeven"] * be) & (s > 0)
        keep_s, keep_v = s[~ex].sum(), v[~ex].sum()
        return ex, (keep_v / keep_s if keep_s else 0.0)

    def score(k, mi):
        ex, rest = excluded(k, mi)
        return float(_gain(S[ex, mi].sum(), V[ex, mi].sum(), rest, be, eff, mode))

    test = _months(test_from, test_to, months)
    lines = {}
    for label in ("fixed_defaults", "learned", "hindsight_best"):
        lines[label] = {"gain": 0.0, "by_month": []}
    hind = int(np.argmax([sum(score(k, mi) for mi in test) for k in settings])) if test else 0
    per_pl: dict = {}
    for mi in test:
        pick, sc = _learn_pick(score, settings, mi)
        for label, k in (("fixed_defaults", settings[0]), ("learned", settings[pick]), ("hindsight_best", settings[hind])):
            ex, rest = excluded(k, mi)
            g = float(_gain(S[ex, mi].sum(), V[ex, mi].sum(), rest, be, eff, mode))
            lines[label]["gain"] += g
            lines[label]["by_month"].append({"month": months[mi], "knobs": k, "excluded": [pls[i] for i in np.where(ex)[0]],
                                             "spend_moved_or_cut": round(S[ex, mi].sum()), "revenue_lost": round(V[ex, mi].sum()),
                                             "gain": round(g)})
            if label == "learned":
                for i in np.where(ex)[0]:
                    r = per_pl.setdefault(pls[i], {"placement": pls[i], "months_excluded": 0, "spend": 0.0, "revenue": 0.0,
                                                   "gain": 0.0, "already_in_launch_defaults": any(fnmatch(pls[i], x) for x in already_excluded)})
                    r["months_excluded"] += 1
                    r["spend"] += S[i, mi]
                    r["revenue"] += V[i, mi]
                    r["gain"] += float(_gain(S[i, mi], V[i, mi], rest, be, eff, mode))
    for v in lines.values():
        v["gain"] = round(v["gain"])
    rows = sorted(({**r, "spend": round(r["spend"]), "revenue": round(r["revenue"]), "gain": round(r["gain"]),
                    "roas_while_excluded": round(r["revenue"] / r["spend"], 2) if r["spend"] else None}
                   for r in per_pl.values()), key=lambda r: -r["spend"])
    lo = max(0, len(months) - 6)
    s6, v6 = S[:, lo:].sum(1), V[:, lo:].sum(1)
    last6 = sorted(({"placement": pls[i], "spend": round(s6[i]), "share": round(s6[i] / s6.sum(), 3),
                     "roas": round(v6[i] / s6[i], 2) if s6[i] else None} for i in range(len(pls)) if s6[i] > 0),
                   key=lambda r: -r["spend"])
    return {"available": True, "test_months": [months[i] for i in test], "lines": lines, "placements": rows,
            "last_6_months": last6[:20], "hindsight_knobs": settings[hind],
            "note": ("Monthly placement data: an exclusion is decided before each month from the months before it. "
                     + ("Budget stays: the excluded spend moves to the kept placements at their ROAS from those months "
                        f"x {eff}." if mode == "move" else "The excluded spend is not spent."))}


# ---------------------------------------------------------------- ad sets and ads

def monthly_pause(con, be: float, rules: dict, level: str, test_from: str, test_to: str, mode: str,
                  cpa_by_month: dict) -> dict:
    tbl, idc, nmc = (("raw.meta_ad_monthly", "ad_id", "ad_name") if level == "ad"
                     else ("raw.meta_adset_monthly", "adset_id", "adset_name"))
    d = con.execute(f"SELECT month, {idc} AS eid, any_value({nmc}) nm, sum(try_cast(spend AS DOUBLE)) s, "
                    f"sum(coalesce(try_cast(purchase_value AS DOUBLE), 0)) v FROM {tbl} GROUP BY 1, 2").df()
    if d.empty:
        return {"available": False, "why": f"no {level} monthly data"}
    S = d.pivot_table(index="eid", columns="month", values="s", aggfunc="sum").fillna(0)
    V = d.pivot_table(index="eid", columns="month", values="v", aggfunc="sum").reindex_like(S).fillna(0)
    names = d.groupby("eid").nm.last().reindex(S.index).fillna("").tolist()
    months, ids = list(S.columns), list(S.index)
    S, V = S.to_numpy(float), V.to_numpy(float)
    cS, cV = csum(S), csum(V)
    life = cS[:, 1:]
    aS, aV = S.sum(0), V.sum(0)
    cpa = np.array([cpa_by_month.get(m, np.nan) for m in months])
    eff = float(rules["money"].get("move_efficiency", 0.8))
    floor_k = float(rules["money"].get("hard_floor_cpa_multiple", 1.5))
    settings = combos(rules["monthly_rules"][f"{level}_below_breakeven"]["grid"])

    def cond(k):   # decided at the end of month j, for months j+1 on
        roas = np.where(S > 0, V / np.where(S > 0, S, 1), 0)
        return (S >= cpa[None, :]) & (life >= floor_k * cpa[None, :]) & (roas < k["share_of_breakeven"] * be)

    conds = [cond(k) for k in settings]
    rest = np.where(aS > 0, aV / np.where(aS > 0, aS, 1), 0)

    def run(cmat, a, b):
        """First month-end j in [a-1, b-1] that fires; effect months j+1..b."""
        w = cmat[:, a - 1:b]
        hit = w.any(1)
        j = np.where(hit, w.argmax(1) + a - 1, -1)
        st = np.where(hit, j + 1, b + 1)
        s = span(cS, st, np.full_like(st, b))
        v = span(cV, st, np.full_like(st, b))
        r = np.where(hit, rest[np.clip(j, 0, None)], 0)
        return j, s, v, _gain(s, v, r, be, eff, mode) * hit

    test = _months(test_from, test_to, months)
    if not test:
        return {"available": False, "why": "no test months"}
    a, b = test[0], test[-1]

    def score(k_i, mi):   # one month's effect of decisions made at the end of month mi-1
        _, _, _, g = run(conds[k_i], mi, mi)
        return float(g.sum())

    stitched = np.zeros_like(conds[0])
    picks = []
    for mi in test:
        pick, _ = _learn_pick(lambda k, j: score(settings.index(k), j), settings, mi)
        stitched[:, mi - 1] = conds[pick][:, mi - 1]
        picks.append({"month": months[mi], "knobs": settings[pick]})
    out = {"available": True, "level": level, "test_months": [months[i] for i in test], "learned_by_month": picks,
           "lines": {}}
    hind = int(np.argmax([run(c, a, b)[3].sum() for c in conds]))
    for label, cm in (("fixed_defaults", conds[0]), ("learned", stitched), ("hindsight_best", conds[hind])):
        j, s, v, g = run(cm, a, b)
        on = j >= 0
        out["lines"][label] = {"pauses": int(on.sum()), "spend_after": round(float(s[on].sum())),
                      "revenue_after": round(float(v[on].sum())), "gain": round(float(g.sum()))}
        if label == "learned":
            rows = [{"id": ids[i], "name": names[i], "paused_after": months[j[i]], "spend_after": round(float(s[i])),
                     "revenue_after": round(float(v[i])), "roas_after": round(float(v[i] / s[i]), 2) if s[i] else None,
                     "gain": round(float(g[i]))} for i in np.where(on)[0]]
            out["decisions"] = sorted(rows, key=lambda r: -r["spend_after"])[:40]
    out["hindsight_knobs"] = settings[hind]
    return out


# ---------------------------------------------------------------- weekdays

def weekdays(ctx: Context, a: int, b: int, mode: str) -> dict:
    p, rules = ctx.p, ctx.rules
    cfg = rules["monthly_rules"]["weak_weekdays"]
    settings = combos(cfg["grid"])
    el = float(cfg.get("revenue_elasticity", 1.0))
    wd = p.dates.day_of_week.to_numpy()
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

    def index_before(m0):
        return index_range(max(0, m0 - 84), m0)

    def index_range(lo, hi):
        sel = np.arange(lo, min(hi, len(p.dates)))
        sel = sel[~p.promo[sel]]
        s = np.array([p.aS[sel][wd[sel] == k].sum() for k in range(7)])
        v = np.array([p.aV[sel][wd[sel] == k].sum() for k in range(7)])
        avg = v.sum() / s.sum() if s.sum() else 0
        return np.where(s > 0, v / np.where(s > 0, s, 1), 0) / (avg or 1), np.where(s > 0, v / np.where(s > 0, s, 1), 0)

    def month_effect(k, m0, m1):
        idx, roas = index_before(m0)
        weak = idx < k["weekday_index_below"]
        strong_roas = (roas[~weak].mean() if (~weak).any() else 0)
        sel = np.arange(m0, m1 + 1)
        sel = sel[weak[wd[sel]] & ~p.promo[sel]]
        cut = k["cut_pct"] / 100.0
        s, v = float(p.aS[sel].sum() * cut), float(p.aV[sel].sum() * cut * el)
        g = (s - v / p.be) if mode == "cut" else (s * strong_roas * ctx.eff - v) / p.be
        return g, s, v, [days[i] for i in np.where(weak)[0]]

    from core.sim.engine import month_starts
    ms = month_starts(p, a, b)
    bounds = [(m0, (ms[j + 1] - 1) if j + 1 < len(ms) else b) for j, m0 in enumerate(ms)]
    lines = {"fixed_defaults": [], "learned": [], "hindsight_best": []}
    hind = int(np.argmax([sum(month_effect(k, m0, m1)[0] for m0, m1 in bounds) for k in settings]))
    hits = []
    for m0, m1 in bounds:
        prior = []
        x = m0
        for _ in range(6):
            pm1 = x - 1
            if pm1 < 120:
                break
            pm0 = pm1 - p.dates[pm1].day + 1
            prior.append((pm0, pm1))
            x = pm0
        if len(prior) >= 3:
            sc = [sum(month_effect(k, q0, q1)[0] for q0, q1 in prior) for k in settings]
            pick = int(np.argmax(np.round(sc)))
        else:
            pick = 0
        for label, k in (("fixed_defaults", settings[0]), ("learned", settings[pick]), ("hindsight_best", settings[hind])):
            g, s, v, weak = month_effect(k, m0, m1)
            lines[label].append({"month": str(p.dates[m0].date())[:7], "knobs": k, "weak_days": weak,
                                 "spend_cut": round(s), "revenue_lost": round(v), "gain": round(g)})
        idx_before, _ = index_before(m0)
        idx_after, _ = index_range(m0, m1 + 1)   # the month itself, known only afterwards
        hits.append(float(np.corrcoef(idx_before, idx_after)[0, 1]) if np.std(idx_before) and np.std(idx_after) else 0.0)
    out = {k: {"gain": round(sum(r["gain"] for r in v)), "by_month": v} for k, v in lines.items()}
    n = len(p.dates)
    idx_now, roas_now = index_before(n)
    win = np.arange(max(0, n - 84), n)
    sale = p.promo[win]
    plain = win[~sale]
    return {"lines": out, "hindsight_knobs": settings[hind],
            "weekday_index_now": {days[i]: round(float(idx_now[i]), 2) for i in range(7)},
            "weekday_roas_now": {days[i]: round(float(roas_now[i]), 2) for i in range(7)},
            "window_now": {"days": int(len(win)), "sale_days_left_out": int(sale.sum()), "days_used": int(len(plain)),
                           "roas_without_sale_days": round(float(p.aV[plain].sum() / p.aS[plain].sum()), 2) if p.aS[plain].sum() else None,
                           "roas_all_days": round(float(p.aV[win].sum() / p.aS[win].sum()), 2) if p.aS[win].sum() else None,
                           "days_per_weekday": {days[k]: int((wd[plain] == k).sum()) for k in range(7)}},
            "pattern_stability": round(float(np.mean(hits)), 2) if hits else None,
            "note": (f"Revenue lost per {_cur.unit_word()} cut is assumed at {el} x that day's average ROAS (cautious: the last {_cur.unit_word()} "
                     "of a day usually earns less than the average one). Sale days are never cut. Pattern stability is "
                     "the correlation between the weekday pattern known before each month and the month's own pattern; "
                     "near 0 means the pattern does not hold from month to month.")}


# ---------------------------------------------------------------- optimisation goal

def goals(con, test_from: str, test_to: str) -> dict:
    d = con.execute("SELECT m.month, coalesce(a.optimization_goal, 'unknown') goal, sum(try_cast(m.spend AS DOUBLE)) s, "
                    "sum(coalesce(try_cast(m.purchase_value AS DOUBLE), 0)) v FROM raw.meta_adset_monthly m "
                    "LEFT JOIN raw.meta_adsets a USING (adset_id) GROUP BY 1, 2").df()
    if d.empty:
        return {"available": False}
    d = d[d.goal.isin(["VALUE", "OFFSITE_CONVERSIONS"])]
    S = d.pivot_table(index="month", columns="goal", values="s", aggfunc="sum").fillna(0)
    V = d.pivot_table(index="month", columns="goal", values="v", aggfunc="sum").reindex_like(S).fillna(0)
    if S.shape[1] < 2:
        return {"available": False, "why": "only one optimisation goal was ever used"}
    months = list(S.index)
    rows = []
    for i, m in enumerate(months):
        if not (test_from[:7] <= m <= test_to[:7]) or i < 3:
            continue
        lo = max(0, i - 6)
        ps, pv = S.iloc[lo:i].sum(), V.iloc[lo:i].sum()
        if (ps < 20000).any():
            continue
        pred = (pv / ps).idxmax()
        if (S.loc[m] < 20000).any():
            continue
        act = (V.loc[m] / S.loc[m])
        rows.append({"month": m, "roas_before_value": round(float(pv["VALUE"] / ps["VALUE"]), 2),
                     "roas_before_purchases": round(float(pv["OFFSITE_CONVERSIONS"] / ps["OFFSITE_CONVERSIONS"]), 2),
                     "picked": "maximise value" if pred == "VALUE" else "maximise purchases",
                     "roas_value": round(float(act["VALUE"]), 2), "roas_purchases": round(float(act["OFFSITE_CONVERSIONS"]), 2),
                     "spend_value": round(float(S.loc[m, "VALUE"])), "spend_purchases": round(float(S.loc[m, "OFFSITE_CONVERSIONS"])),
                     "pick_was_right": bool(act.idxmax() == pred)})
    tot_s, tot_v = S.sum(), V.sum()
    return {"available": True, "months": rows,
            "hit_rate": round(sum(r["pick_was_right"] for r in rows) / len(rows), 2) if rows else None,
            "all_time": {"maximise value": {"spend": round(float(tot_s["VALUE"])), "roas": round(float(tot_v["VALUE"] / tot_s["VALUE"]), 2)},
                         "maximise purchases": {"spend": round(float(tot_s["OFFSITE_CONVERSIONS"])),
                                                "roas": round(float(tot_v["OFFSITE_CONVERSIONS"] / tot_s["OFFSITE_CONVERSIONS"]), 2)}},
            "note": ("Observed, not a controlled test: different ad sets ran on each goal, with different audiences and "
                     f"creatives. A month counts only when both goals spent at least {_cur.sym()}20,000. To settle it, run a Meta "
                     "A/B test (same creative and audience, one goal each).")}
