"""The pack's daily rules one level down: ad sets, ads and placements, walk-forward, from the daily backfill.

Each level is its own panel (one row per ad set, ad or placement, one column per day) with the account's own days
beside it, so the rules, the hard floor, the sale hold, the learner and the money counting are exactly the campaign
ones (core/sim/engine.py). The rules a level runs are listed in sim_rules.yaml `levels.rules`.

    run_level(sim, "ad", rules, "2026-05-01", "2026-11-25", "move")  -> lines, per-rule record, decisions
    level_now(sim, "placement")                                      -> knobs the learner would use now, what fires today
"""

from __future__ import annotations

import numpy as np

from core.sim.engine import Context, actual, combos, decisions, first_fire, learn, roll, totals

ENTITY = {"campaign": "Campaign", "adset": "Ad set", "ad": "Ad", "placement": "Placement"}


def _rules(rules: dict) -> list[str]:
    return list((rules.get("levels") or {}).get("rules") or ["below_bar", "no_purchase"])


def allowed(ctx: Context, level: str, rules: dict) -> np.ndarray | None:
    """Placements only: which (placement, day) may be excluded. Never the core feeds, and only while the placement
    takes under max_spend_share of account spend over the trailing 28 days, so its money can really go elsewhere."""
    if level != "placement":
        return None
    cfg = (rules.get("levels") or {}).get("placement") or {}
    never = set(cfg.get("never") or [])
    share = float(cfg.get("max_spend_share", 1.0))
    s28 = roll(ctx.csS, 28)
    a28 = roll(ctx.caS, 28)[None, :]
    ok = s28 < share * np.where(a28 > 0, a28, 1)
    ok[[i for i, x in enumerate(ctx.p.ids) if x in never], :] = False
    return ok


def _cond(ctx: Context, rule: str, k: dict, mask):
    c = getattr(ctx, rule)(**k)
    return c if mask is None else c & mask


def run_level(sim, level: str, rules: dict, test_from: str, test_to: str, mode: str, max_decisions: int = 80) -> dict:
    p = sim.panel_for(level)
    ctx = Context(p, rules)
    mask = allowed(ctx, level, rules)
    a, b = p.idx(test_from), p.idx(test_to)
    base = actual(ctx, a, b)
    names = _rules(rules)
    per, months = {}, {}
    sets = {"fixed_defaults": [], "learned": [], "hindsight_best": []}
    for rule in names:
        settings = combos(rules["campaign_rules"][rule]["grid"])
        conds = [_cond(ctx, rule, k, mask) for k in settings]
        L = learn(ctx, conds, settings, a, b, mode)
        hind = int(np.argmax([ctx.gains(first_fire(c, a, b), b)[mode].sum() for c in conds]))
        sets["fixed_defaults"].append(conds[0])
        sets["learned"].append(L["cond"])
        sets["hindsight_best"].append(conds[hind])
        months[rule] = {m["month"]: m["knobs"] for m in L["by_month"]}
        fire = first_fire(L["cond"], a, b)
        per[rule] = {"learned": totals(ctx.gains(fire, b), fire, base, sim.be, mode),
                     "default_knobs": settings[0], "learned_by_month": L["by_month"]}
    lines, decs = {}, []
    for lab, conds in sets.items():
        cond = np.logical_or.reduce(conds)
        fire = first_fire(cond, a, b)
        g = ctx.gains(fire, b)
        lines[lab] = totals(g, fire, base, sim.be, mode)
        if lab == "learned":
            learned = dict(zip(names, conds))

            def label_of(c, t):
                for r in names:
                    if learned[r][c, t]:
                        return r, months[r][str(p.dates[t].date())[:7]]
                return "?", {}
            decs = decisions(ctx, fire, g, b, label_of, mode)[:max_decisions]
    what = ((rules.get("levels") or {}).get(level) or {}).get("what", "")
    return {"level": level, "entity": ENTITY[level], "rules": names, "what": what, "entities": len(p.ids),
            "lines": lines, "by_rule": per, "decisions": decs}


def level_now(sim, level: str, rules: dict | None = None) -> dict:
    """For each rule: the knobs the learner picks on the train window ending today, and what they flag today."""
    rules = rules or sim.rules0
    mode = rules["money"]["count"]
    p = sim.panel_for(level)
    ctx = Context(p, rules)
    mask = allowed(ctx, level, rules)
    td = int(rules["learn"]["train_days"])
    b = len(p.dates) - 1
    a = max(0, b - td + 1)
    live = p.S[:, b] > 0
    out = {}
    for rule in _rules(rules):
        settings = combos(rules["campaign_rules"][rule]["grid"])
        scores = [float(ctx.gains(first_fire(_cond(ctx, rule, k, mask), a, b), b)[mode].sum()) for k in settings]
        k = settings[int(np.argmax(np.round(scores)))]

        def fires(kn):
            cond = _cond(ctx, rule, kn, mask)
            f = [{"id": p.ids[c], "name": p.names[c], "why": ctx.why(rule, kn, c, b),
                  "spend_7d": round(float(p.S[c, max(0, b - 6):b + 1].sum()))} for c in np.where(cond[:, b] & live)[0]]
            return sorted(f, key=lambda x: -x["spend_7d"])
        out[rule] = {"knobs_now": k, "fires_today": fires(k), "default_knobs": settings[0],
                     "default_fires_today": fires(settings[0])}
    return out
