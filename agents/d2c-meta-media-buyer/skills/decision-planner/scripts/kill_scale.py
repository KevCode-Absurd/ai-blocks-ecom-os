"""Kill, test or scale: every prospecting ad on one chart, judged by how sure we can be about its CPA.

    python agents/d2c-meta-media-buyer/skills/decision-planner/scripts/kill_scale.py clients/<brand> [--days 90]

Reads the warehouse only (main.meta_daily_insights ad days, main.adset_audiences for the funnel stage).
Writes outputs/decision-planner/kill_scale.json: one dot per ad (rows with the same ad name combined), the cut and
scale lines, and each zone's ad count and share of spend.

Purchases are treated as Poisson: an ad that truly hits the target CPA expects spend / target purchases.
  Kill   under a (1 - certainty) chance that an ad truly at target would have this few purchases (or none, once
         spend passes about 2.3x target at 90%)
  Scale  under the same chance that an ad truly at target would have this many
  Test   everything in between: not sure yet, keep spending
The cut line and scale line are those two thresholds drawn as CPA against spend (smooth, from the regularized
incomplete gamma function). The target CPA is the brand's: average order value over the window / the brand's
target ROAS (brand_brain economics.target_roas, else break-even ROAS). Certainty comes from tuning
decisions.kill_scale_certainty (default 0.9).
"""

from __future__ import annotations

import json
import math
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.tuning import Tuning


# ---------------------------------------------------------------- Poisson tails without scipy
def _gser(a: float, x: float) -> float:
    s = term = 1.0 / a
    ap = a
    for _ in range(500):
        ap += 1
        term *= x / ap
        s += term
        if abs(term) < abs(s) * 1e-12:
            break
    return s * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gcf(a: float, x: float) -> float:
    b, c, d = x + 1 - a, 1e300, 1 / (x + 1 - a)
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        h *= d * c
        if abs(d * c - 1) < 1e-12:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def upper_gamma_q(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x). For whole k: P(Poisson(lam) <= k) = Q(k + 1, lam)."""
    if x <= 0:
        return 1.0
    return 1 - _gser(a, x) if x < a + 1 else _gcf(a, x)


def p_at_most(k: float, lam: float) -> float:
    return upper_gamma_q(k + 1, lam)


def p_at_least(k: float, lam: float) -> float:
    return 1.0 if k <= 0 else 1 - upper_gamma_q(k, lam)


def zone(spend: float, purchases: float, target: float, alpha: float) -> str:
    lam = spend / target
    if p_at_most(purchases, lam) < alpha:
        return "kill"
    if purchases > 0 and p_at_least(purchases, lam) < alpha:
        return "scale"
    return "test"


def _solve(f, lo: float, hi: float) -> float | None:
    """Bisection for an increasing function crossing 0 on [lo, hi]."""
    flo, fhi = f(lo), f(hi)
    if flo > 0 or fhi < 0:
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        if f(mid) < 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def lines(target: float, alpha: float, s_min: float, s_max: float, n: int = 90) -> list[dict]:
    """CPA at the cut and scale thresholds across spend (log-spaced). Purchases are treated as continuous so the
    lines are smooth; a dot exactly on a line is a coin flip between zones."""
    out = []
    for s in np.geomspace(max(s_min, target * 0.2), s_max, n):
        lam = s / target
        kc = _solve(lambda k: p_at_most(k, lam) - alpha, 0.0, lam * 3 + 10)            # purchases at the cut line
        ks = _solve(lambda k: alpha - p_at_least(k, lam), 1e-6, lam * 6 + 20)          # purchases at the scale line
        out.append({"spend": round(float(s), 2), "cut_cpa": round(s / kc, 2) if kc and kc > 0 else None,
                    "scale_cpa": round(s / ks, 2) if ks and ks > 0 else None})
    return out


def run(path: str, days: int = 90) -> dict:
    from core.memory import warehouse
    from core.engine.workspace import Workspace
    root = Path(path).resolve()
    con = warehouse.connect(root / "warehouse.duckdb", read_only=True)
    try:
        last = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='ad'").fetchone()[0]
        start = last - timedelta(days=days - 1)
        rows = con.execute("""
            SELECT coalesce(nullif(trim(d.entity_name), ''), d.entity_id) AS ad_name, count(DISTINCT d.entity_id) AS ads,
                   coalesce(sum(CAST(d.spend AS DOUBLE)), 0) AS spend, coalesce(sum(CAST(d.purchases AS DOUBLE)), 0) AS purchases,
                   coalesce(sum(CAST(d.purchase_value AS DOUBLE)), 0) AS "value"
            FROM main.meta_daily_insights d
            LEFT JOIN main.adset_audiences a ON a.adset_id = CAST(d.adset_id AS VARCHAR)
            WHERE d.level = 'ad' AND d.date >= ? AND coalesce(a.funnel_stage, 'TOF') = 'TOF'
            GROUP BY 1 HAVING sum(CAST(d.spend AS DOUBLE)) > 0""", [start]).fetchall()
    finally:
        con.close()
    t = Tuning(root)
    alpha = 1 - float(t.get("decisions.kill_scale_certainty", 0.9))
    eco = Workspace(str(root)).brain().get("economics") or {}
    tot_sp = sum(r[2] for r in rows)
    tot_p = sum(r[3] for r in rows)
    tot_v = sum(r[4] for r in rows)
    aov = tot_v / tot_p if tot_p else None
    target_roas = eco.get("target_roas")
    src = "brand target ROAS"
    if not target_roas:
        try:
            from core.sim.run import breakeven
            target_roas, src = breakeven(root), "break-even ROAS"
        except BaseException:
            target_roas = None
    target = float(eco.get("target_cpa") or (aov / float(target_roas) if aov and target_roas else (tot_sp / tot_p if tot_p else 0)))
    if eco.get("target_cpa"):
        src = "brand target CPA"
    ads = []
    for name, n, sp, p, v in rows:
        z = zone(sp, p, target, alpha) if target else "test"
        ads.append({"ad": name, "ads": n, "spend": round(sp, 2), "purchases": p, "cpa": round(sp / p, 2) if p else None,
                    "roas": round(v / sp, 2) if sp else None, "zone": z})
    zones = {}
    for z in ("scale", "test", "kill"):
        g = [a for a in ads if a["zone"] == z]
        zones[z] = {"ads": len(g), "spend": round(sum(a["spend"] for a in g)), "share_of_spend": round(sum(a["spend"] for a in g) / tot_sp, 3) if tot_sp else 0}
    s_max = max([a["spend"] for a in ads] + [target * 10])
    top = sorted(ads, key=lambda a: -a["spend"])
    k = max(1, round(0.02 * len(ads)))
    res = {"status": "OK" if ads else "NO_DATA", "window": [str(start), str(last)], "days": days,
           "target_cpa": round(target, 2), "target_source": src, "target_roas": target_roas, "aov": round(aov, 2) if aov else None,
           "certainty": 1 - alpha, "ads": sorted(ads, key=lambda a: -a["spend"]), "zones": zones,
           "lines": lines(target, alpha, min([a["spend"] for a in ads] or [target]), s_max) if target else [],
           "no_purchase_kill_spend": round(target * -math.log(alpha), 2) if target else None,
           "top_2pct_share_of_spend": round(sum(a["spend"] for a in top[:k]) / tot_sp, 3) if tot_sp else None,
           "healthy": "the top 1-2% of ads take about half the spend, and no ad sits in Kill"}
    out = root / "outputs" / "decision-planner"
    out.mkdir(parents=True, exist_ok=True)
    (out / "kill_scale.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return res


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    days = int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else 90
    r = run(sys.argv[1], days)
    print(json.dumps({k: r[k] for k in ("window", "target_cpa", "target_source", "zones", "no_purchase_kill_spend",
                                        "top_2pct_share_of_spend")}, indent=1, default=str))
