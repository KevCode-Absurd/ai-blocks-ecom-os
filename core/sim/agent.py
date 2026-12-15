"""How the agent uses the simulator: before it proposes anything, ask what the rules (with the knobs the learner
picked on the brand's own past) would do today, and how those same rules did over the last year, walk-forward.

    now(sim)                 -> per rule: recommend / not yet / avoid, with the track record, and what fires today
    whatif(sim, rule, knobs) -> one rule with fixed knobs over a test window, so the agent (or owner) can try a change
    ticket_note(now, ticket) -> one plain line for an approval card: how this rule did in the replay

All numbers come from Python. The agent may explain them, never change them.

    python -m core.sim agent clients/brand-01 now
    python -m core.sim agent clients/brand-01 whatif --rule below_baseline --knobs '{"window_days":14,"share_of_baseline":0.5,"launch_days":14}' --test-from 2026-05-01
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np

from core.sim.engine import Context, actual, early_read_cond, first_fire, totals
from core.sim.run import CAMPAIGN_RULES, LABELS, Sim, learn_now
from core.engine import currency as _cur

RULE_OF_TICKET = {"baseline_pause_rules": "below_bar", "early_read": "early_read", "no_purchase": "no_purchase",
                  "below_baseline": "below_baseline"}


def _verdict(learned: float, default: float | None) -> tuple[str, str, str]:
    """(verdict, why, which knobs to use: 'learned' or 'defaults')."""
    if default is not None and default > learned:
        if default > 0:
            return ("recommend", "it made money in the replay with the pack defaults, more than with the learner's monthly "
                                 "picks, so the agent keeps the defaults", "defaults")
        return "avoid", "it lost money in the replay; the agent should not lean on it for this brand yet", "defaults"
    if learned > 0:
        return "recommend", "it made money in the replay and the learner's picks did at least as well as the pack defaults", "learned"
    return "avoid", "it lost money in the replay; the agent should not lean on it for this brand yet", "learned"


def now(sim: Sim, months_back: int = 12, cache: bool = True) -> dict:
    p = sim.panel
    out_p = sim.root / "outputs" / "sim" / "agent_now.json"
    last = str(p.dates[-1].date())
    if cache and out_p.exists():
        old = json.loads(out_p.read_text(encoding="utf-8"))
        if old.get("data_through") == last and old.get("months_back") == months_back:
            return old
    lr = learn_now(sim, months_back)
    rules = sim.rules0
    ctx = Context(p, rules)
    t = len(p.dates) - 1
    live_today = p.S[:, t] > 0
    out = {"brand": sim.root.name, "made": str(date.today()), "data_through": last, "months_back": months_back,
           "money_mode": lr["money_mode"], "record_from": lr["record_from"], "rules": {}, "placements": None,
           "weekdays": None}
    for rule in CAMPAIGN_RULES:
        pr = lr["proposals"][rule]
        v, why, use = _verdict(pr["walk_forward_gain_learned"], pr["walk_forward_gain_defaults"])
        kn = pr["now_best_knobs"] if use == "learned" else pr["default_knobs"]
        cond = getattr(ctx, rule)(**kn)
        fires = [{"campaign_id": p.ids[c], "campaign": p.names[c], "why": ctx.why(rule, kn, c, t)}
                 for c in np.where(cond[:, t] & live_today)[0]]
        out["rules"][rule] = {"label": LABELS[rule], "verdict": v, "why": why, "knobs_now": kn, "knobs_from": use,
                              "default_knobs": pr["default_knobs"], "gain_learned_12m": pr["walk_forward_gain_learned"],
                              "gain_defaults_12m": pr["walk_forward_gain_defaults"], "fires_today": fires,
                              "adoptable_as": pr.get("adoptable_as")}
    er_cond, models, er_why = early_read_cond(ctx, t, t, label="baseline" if lr["money_mode"] == "move" else "breakeven")
    rec = sim.run(lr["record_from"], last, scenarios=["early_read"])["scenarios"]["early_read"]["lines"]
    key = "vs_account" if lr["money_mode"] == "move" else "vs_breakeven"
    v, why, _ = _verdict(rec[key]["gain"], None)
    out["rules"]["early_read"] = {
        "label": LABELS["early_read"], "verdict": v if (models and models[-1]["usable"]) else "not yet",
        "why": why if (models and models[-1]["usable"]) else "the model has not passed its own held-out test this month",
        "gain_learned_12m": rec[key]["gain"], "gain_defaults_12m": None,
        "fires_today": [{"campaign_id": p.ids[c], "campaign": p.names[c], "why": er_why.get(c, "")}
                        for c in np.where(er_cond[:, t] & live_today)[0]],
        "model": models[-1] if models else None}
    pl = lr["proposals"].get("placements")
    if pl:
        v, why, _ = _verdict(pl["walk_forward_gain_learned"], pl["walk_forward_gain_defaults"])
        out["placements"] = {"verdict": v, "why": why, "exclude_next_month": pl["exclude_next_month"],
                             "gain_learned_12m": pl["walk_forward_gain_learned"], "gain_defaults_12m": pl["walk_forward_gain_defaults"],
                             "grain": "daily" if "now" in pl else "monthly"}
    out["levels"] = {}
    for sc in ("adsets", "ads"):
        lv = lr["proposals"].get(sc)
        if not lv:
            continue
        v, why, use = _verdict(lv["walk_forward_gain_learned"], lv["walk_forward_gain_defaults"])
        key, kkey = ("fires_today", "knobs_now") if use == "learned" else ("default_fires_today", "default_knobs")
        fires = [{**f, "rule": r} for r, x in lv["now"].items() for f in x[key]]
        out["levels"][sc] = {"label": lv["label"], "entity": lv["entity"], "verdict": v, "why": why, "knobs_from": use,
                             "gain_learned_12m": lv["walk_forward_gain_learned"], "gain_defaults_12m": lv["walk_forward_gain_defaults"],
                             "by_rule": lv["by_rule"], "knobs_now": {r: x[kkey] for r, x in lv["now"].items()},
                             "fires_today": sorted(fires, key=lambda f: -f["spend_7d"])}
    wd = lr["proposals"]["weekdays"]
    stable = (wd["pattern_stability"] or 0) >= 0.4
    out["weekdays"] = {"verdict": "recommend" if stable and wd["walk_forward_gain_learned"] > 0 else "avoid",
                       "why": (f"the weekday pattern holds from month to month (stability {wd['pattern_stability']})" if stable else
                               f"the weekday pattern does not hold from month to month (stability {wd['pattern_stability']}; "
                               "it needs 0.4 or more), so weekday budget cuts would be guessing"),
                       "index_now": wd["weekday_index_now"], "roas_now": wd["weekday_roas_now"],
                       "window_now": wd["window_now"], "gain_learned_12m": wd["walk_forward_gain_learned"]}
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return out


def whatif(sim: Sim, rule: str, knobs: dict, test_from: str, test_to: str | None = None, money: str | None = None) -> dict:
    """One campaign rule with fixed knobs over a window: the agent's way to test a change before proposing it."""
    if rule not in CAMPAIGN_RULES:
        raise ValueError(f"rule must be one of {CAMPAIGN_RULES}")
    rules = json.loads(json.dumps(sim.rules0))
    if money:
        rules["money"]["count"] = money
    mode = rules["money"]["count"]
    ctx = Context(sim.panel, rules)
    a = sim.panel.idx(test_from)
    b = sim.panel.idx(test_to) if test_to else len(sim.panel.dates) - 1
    fire = first_fire(getattr(ctx, rule)(**knobs), a, b)
    g = ctx.gains(fire, b)
    base = actual(ctx, a, b)
    return {"rule": rule, "knobs": knobs, "money_mode": mode, "test_from": str(sim.panel.dates[a].date()),
            "test_to": str(sim.panel.dates[b].date()), "actual": base, **totals(g, fire, base, sim.be, mode)}


def ticket_note(nw: dict | None, ticket: dict) -> str:
    """One line for an approval card from the last `now` result, or '' if the simulator has nothing on this rule."""
    if not nw:
        return ""
    r = (nw.get("rules") or {}).get(RULE_OF_TICKET.get(str(ticket.get("rule")), ""))
    if not r:
        return ""
    g = r["gain_learned_12m"]
    word = "gained" if g >= 0 else "lost"
    return (f"Simulator: over the last {nw['months_back']} months this rule {word} {_cur.sym()}{abs(g):,.0f} of gross profit "
            f"({nw['money_mode']} counting); verdict {r['verdict']}.")


def load_now(root: Path) -> dict | None:
    p = Path(root) / "outputs" / "sim" / "agent_now.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
