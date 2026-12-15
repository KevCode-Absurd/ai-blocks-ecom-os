"""Run the scenarios, write outputs/sim/, and turn the learner's current picks into rule-tuning proposals."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from core.engine import currency as _cur
from core.sim import levels, monthly
from core.sim.engine import (Context, actual, combos, decisions, early_read_cond, first_fire, has_level, learn,
                             load_panel, load_rules, totals)

CAMPAIGN_RULES = ("below_bar", "below_breakeven", "below_baseline", "no_purchase")
PACK_POLICY = ("below_bar", "no_purchase", "early_read")   # what the daily run uses for every brand
SCENARIOS = CAMPAIGN_RULES + ("early_read", "agent_policy", "placements", "adsets", "ads", "weekdays", "goals")
LABELS = {
    "below_bar": "Pause campaigns under the pause bar (the pack rule)",
    "below_breakeven": "Pause campaigns under break-even (old pack rule)",
    "below_baseline": "Pause campaigns under the account's own 7-day ROAS",
    "no_purchase": "Pause campaigns that spend with no purchase",
    "early_read": "Pause launches early on the early-read model",
    "agent_policy": "All campaign rules together (as the agent would run them)",
    "placements": "Exclude weak placements",
    "adsets": "Pause weak ad sets",
    "ads": "Pause weak ads",
    "weekdays": "Cut budgets on weak weekdays",
    "goals": "Maximise value or maximise purchases",
}


def breakeven(root: Path) -> float:
    from core.act.refresh import _breakeven
    from core.engine.workspace import Workspace
    ws = Workspace(str(root))
    be = _breakeven(root, ws.brain())
    if not be:
        wfile = Path(root) / "workspace.yaml"
        meta = (yaml.safe_load(wfile.read_text(encoding="utf-8")) or {}) if wfile.is_file() else {}
        gm = meta.get("gross_margin") if isinstance(meta, dict) else None
        if isinstance(gm, (int, float)) and not isinstance(gm, bool) and 0.05 <= float(gm) <= 0.99:
            return round(1.0 / float(gm), 4)
        raise SystemExit("No break-even ROAS for this brand yet (run the data-analyst retro first).")
    return float(be)


class Sim:
    """Loads the warehouse once; `run` can then be called many times (the picker page does this)."""

    def __init__(self, root: Path, con=None):
        from core.engine.tuning import Tuning
        self.root = Path(root).resolve()
        self.con = con            # None: the warehouse is opened read-only only while loading or running, so the
        self.be = breakeven(self.root)   # daily run can still write to it while the picker page is open
        self.rules0 = load_rules(self.root)
        self.hold_days = int(Tuning(self.root).get("decisions.sale_hold_days", 3))
        c = self._open()
        try:
            self.panel = load_panel(c, self.be, self.hold_days)
            self.daily_levels = {lv for lv in ("adset", "ad", "placement") if has_level(c, lv)}
        finally:
            self._close(c)
        self._panels = {"campaign": self.panel}

    def panel_for(self, level: str):
        """Ad set, ad and placement panels load on first use (the ad panel is the big one)."""
        if level not in self._panels:
            c = self._open()
            try:
                self._panels[level] = load_panel(c, self.be, self.hold_days, level)
            finally:
                self._close(c)
        return self._panels[level]

    def _open(self):
        from core.memory.warehouse import connect
        return self.con or connect(self.root / "warehouse.duckdb", read_only=True)

    def _close(self, c) -> None:
        if c is not self.con:
            c.close()

    def info(self) -> dict:
        p = self.panel
        from core.act.notify import load_config
        from core.engine.workspace import Workspace
        ident = (Workspace(str(self.root)).brain().get("identity") or {})
        name = load_config(self.root).get("brand_name") or ident.get("brand_name") or ident.get("name") or self.root.name
        return {"brand": name, "first_day": str(p.dates[0].date()), "last_day": str(p.dates[-1].date()),
                "breakeven_roas": self.be, "scenarios": [{"id": s, "label": LABELS[s]} for s in SCENARIOS],
                "rules": {k: v for k, v in self.rules0["campaign_rules"].items() if isinstance(v, dict)},
                "monthly_rules": self.rules0["monthly_rules"], "money": self.rules0["money"],
                "daily_levels": sorted(self.daily_levels)}

    def run(self, test_from: str, test_to: str | None = None, mode: str | None = None, efficiency: float | None = None,
            scenarios=None, policy_rules=None) -> dict:
        rules = json.loads(json.dumps(self.rules0))
        if mode:
            rules["money"]["count"] = mode
        if efficiency is not None:
            rules["money"]["move_efficiency"] = float(efficiency)
        mode = rules["money"]["count"]
        scenarios = list(scenarios or SCENARIOS)
        p = self.panel
        ctx = Context(p, rules)
        a = p.idx(test_from)
        b = p.idx(test_to) if test_to else len(p.dates) - 1
        if a < 120:
            raise ValueError(f"The replay needs 120 days of data before the first day it judges. Data starts on "
                         f"{p.dates[0]:%d %b %Y}, so it can judge days from {p.dates[0] + pd.Timedelta(days=120):%d %b %Y}.")
        base = actual(ctx, a, b)
        out = {"brand": self.root.name, "ran_at": datetime.now().isoformat(timespec="seconds"),
               "test_from": str(p.dates[a].date()), "test_to": str(p.dates[b].date()), "money_mode": mode,
               "move_efficiency": rules["money"]["move_efficiency"], "breakeven_roas": self.be, "actual": base,
               "scenarios": {}}
        learned_conds = {}
        for rule in CAMPAIGN_RULES:
            if rule not in scenarios and "agent_policy" not in scenarios:
                continue
            settings = combos(rules["campaign_rules"][rule]["grid"])
            conds = [getattr(ctx, rule)(**k) for k in settings]
            L = learn(ctx, conds, settings, a, b, mode)
            learned_conds[rule] = (L["cond"], {r["month"]: r["knobs"] for r in L["by_month"]})
            if rule not in scenarios:
                continue
            hind = int(np.argmax([ctx.gains(first_fire(c, a, b), b)[mode].sum() for c in conds]))
            res = {"label": LABELS[rule], "what": rules["campaign_rules"][rule]["what"], "lines": {},
                   "learned_by_month": L["by_month"], "default_knobs": settings[0], "hindsight_knobs": settings[hind]}
            for label, cond in (("fixed_defaults", conds[0]), ("learned", L["cond"]), ("hindsight_best", conds[hind])):
                fire = first_fire(cond, a, b)
                g = ctx.gains(fire, b)
                res["lines"][label] = totals(g, fire, base, self.be, mode)
                if label == "learned":
                    km = learned_conds[rule][1]
                    res["decisions"] = decisions(ctx, fire, g, b, lambda c, t, km=km, rule=rule: (rule, km[str(p.dates[t].date())[:7]]), mode)
            out["scenarios"][rule] = res
        er_label = "baseline" if mode == "move" else "breakeven"
        er_why: dict = {}
        if "early_read" in scenarios:
            res = {"label": LABELS["early_read"], "what": rules["campaign_rules"]["early_read"]["what"], "lines": {},
                   "models_by_month": {},
                   "note": "Retrained before each test month on launches that had finished by then. Two versions: "
                           "'vs break-even' learns which launches reach break-even by day 14; 'vs account' learns which "
                           "beat the account's own ROAS over the same 14 days. Lines count every month; the agent only "
                           "uses the model in months it passed its own held-out test."}
            for lab, key in (("breakeven", "vs_breakeven"), ("baseline", "vs_account")):
                cond, models, why = early_read_cond(ctx, a, b, label=lab)
                fire = first_fire(cond, a, b)
                g = ctx.gains(fire, b)
                res["lines"][key] = totals(g, fire, base, self.be, mode)
                res["models_by_month"][key] = models
                if lab == er_label:
                    res["decisions"] = decisions(ctx, fire, g, b, lambda c, t, why=why: ("early_read", {"_why": why.get(c, "")}), mode)
            out["scenarios"]["early_read"] = res
        if "agent_policy" in scenarios:
            chosen = list(policy_rules or PACK_POLICY)
            parts = []
            for r in chosen:
                if r in learned_conds:
                    parts.append((r, learned_conds[r][0]))
                elif r == "early_read":
                    usable, _, why_u = early_read_cond(ctx, a, b, require_usable=True, label=er_label)
                    parts.append(("early_read", usable))
                    er_why = {**er_why, **why_u}
            cond = np.zeros_like(p.S, dtype=bool)
            for _, c in parts:
                cond |= c
            fire = first_fire(cond, a, b)
            g = ctx.gains(fire, b)

            def label_of(c, t):
                for r, cc in parts:
                    if cc[c, t]:
                        return r, ({"_why": er_why.get(c, "")} if r == "early_read" else learned_conds[r][1][str(p.dates[t].date())[:7]])
                return "?", {}
            out["scenarios"]["agent_policy"] = {"label": LABELS["agent_policy"], "rules": chosen,
                                                "lines": {"learned": totals(g, fire, base, self.be, mode)},
                                                "decisions": decisions(ctx, fire, g, b, label_of, mode)}
        tf, tt = out["test_from"], out["test_to"]
        con = self._open()
        try:
            self._monthly(out, con, rules, scenarios, ctx, p, tf, tt, mode, a, b)
        finally:
            self._close(con)
        out["caveats"] = caveats(mode, rules)
        return out

    def _monthly(self, out, con, rules, scenarios, ctx, p, tf, tt, mode, a, b) -> None:
        for sc, level in (("adsets", "adset"), ("ads", "ad"), ("placements", "placement")):
            if sc in scenarios and level in self.daily_levels:     # daily backfill: the same rules, walk-forward
                out["scenarios"][sc] = {"label": LABELS[sc], "grain": "daily",
                                        **levels.run_level(self, level, rules, tf, tt, mode)}
        if "placements" in scenarios and "placement" not in self.daily_levels:
            from core.act import launch_defaults
            try:
                ex = launch_defaults.load(self.root)["placements"]["excluded"]
            except Exception:
                ex = []
            out["scenarios"]["placements"] = {"label": LABELS["placements"], "grain": "monthly",
                                              **monthly.placements(con, self.be, rules, tf, tt, mode, ex)}
        cpa_m = {str(d.date())[:7]: float(ctx.cpa90[i]) for i, d in enumerate(p.dates) if (i + 1 == len(p.dates) or p.dates[i + 1].day == 1)}
        for sc, level in (("adsets", "adset"), ("ads", "ad")):
            if sc in scenarios and level not in self.daily_levels:
                out["scenarios"][sc] = {"label": LABELS[sc] + " (monthly)", "grain": "monthly",
                                        **monthly.monthly_pause(con, self.be, rules, level, tf, tt, mode, cpa_m)}
        if "weekdays" in scenarios:
            out["scenarios"]["weekdays"] = {"label": LABELS["weekdays"], **monthly.weekdays(ctx, a, b, mode)}
        if "goals" in scenarios:
            out["scenarios"]["goals"] = {"label": LABELS["goals"], **monthly.goals(con, tf, tt)}


def caveats(mode: str, rules: dict) -> list[str]:
    return [
        "Decisions use only data up to the day they are made; results are the account's real spend and revenue after.",
        ("Money is counted as moved: paused spend goes to the rest of the account at the rest-of-account 7-day ROAS "
         f"known that day x {rules['money']['move_efficiency']}." if mode == "move" else
         "Money is counted as cut: paused spend is simply not spent."),
        "Gain is in gross profit: revenue / break-even ROAS minus spend. Meta's own numbers only (7-day click, 1-day view).",
        "A paused campaign stays paused to the end of the test. Restarts are not simulated: a paused campaign has no data to judge it on.",
        "Ad sets, ads and placements run the same daily rules as campaigns. Money moved from a paused ad goes to the rest of the account at its ROAS; in practice Meta moves it within the ad set first.",
        "Scenarios overlap (a campaign can be caught by several rules), so their gains do not add up; 'All campaign rules together' counts each campaign once.",
        "Hindsight best picks the knobs on the test period itself. It is a ceiling, not something the agent could have done.",
    ]


def summary_md(r: dict) -> str:
    a = r["actual"]
    lines = [f"# Simulation: {r['brand']}, {r['test_from']} to {r['test_to']}",
             f"Break-even ROAS {r['breakeven_roas']:.2f}. Money counted as **{r['money_mode']}**. What really happened: "
             f"spend {_cur.sym()}{a['spend']:,}, revenue {_cur.sym()}{a['revenue']:,}, ROAS {a['roas']}.", "",
             "| Scenario | Fixed defaults | Learned (walk-forward) | Hindsight ceiling |", "|---|---|---|---|"]
    for s in r["scenarios"].values():
        L = s.get("lines") or {}
        if not L:
            continue
        cell = lambda k: (f"{_cur.sym()}{L[k]['gain']:,}" + (f" ({L[k]['pauses']} pauses)" if "pauses" in L[k] else "")) if k in L else "-"
        if "vs_account" in L:
            for k, nm in (("vs_breakeven", "vs break-even"), ("vs_account", "vs the account")):
                lines.append(f"| {s['label']} ({nm}) | - | {cell(k)} | - |")
            continue
        lines.append(f"| {s['label']} | {cell('fixed_defaults')} | {cell('learned')} | {cell('hindsight_best')} |")
    g = r["scenarios"].get("goals")
    if g and g.get("available"):
        lines += ["", f"Optimisation goal: the trailing-6-month pick was right {g['hit_rate']:.0%} of {len(g['months'])} months."]
    lines += ["", "Caveats:"] + [f"- {c}" for c in r["caveats"]]
    return "\n".join(lines) + "\n"


def write(root: Path, r: dict) -> Path:
    out = Path(root) / "outputs" / "sim"
    out.mkdir(parents=True, exist_ok=True)
    p = out / f"sim_{r['test_from']}_{r['test_to']}_{r['money_mode']}.json"
    p.write_text(json.dumps(r, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    (out / "latest.json").write_text(json.dumps(r, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    (out / "latest.md").write_text(summary_md(r), encoding="utf-8")
    return p


# ---------------------------------------------------------------- learn now, propose, adopt

ADOPTABLE = {   # learner knob -> brand tuning.yaml key (decisions.*), only for rules the daily run uses
    "below_bar": {"window_days": "decisions.pause_window_days", "launch_days": "decisions.launch_grace_days",
                  "share_of_account": "decisions.pause_share_of_account",
                  "share_of_breakeven": "decisions.pause_share_of_breakeven"},
    "no_purchase": {"cpa_multiple": "decisions.no_purchase_cpa_multiple"},
}


def learn_now(sim: Sim, months_back: int = 12) -> dict:
    """The learner's pick for next month (best on the train window ending today), with its walk-forward record over
    the last `months_back` months against the fixed defaults. A proposal only: nothing changes until adopted."""
    p = sim.panel
    end = p.dates[-1]
    start = (end - pd.DateOffset(months=months_back)).replace(day=1)
    rec = sim.run(str(start.date()), str(end.date()),
                  scenarios=list(CAMPAIGN_RULES) + ["placements", "weekdays", "adsets", "ads"])
    rules = sim.rules0
    mode = rules["money"]["count"]
    ctx = Context(p, rules)
    td = int(rules["learn"]["train_days"])
    b = len(p.dates) - 1
    a = max(0, b - td + 1)
    props = {}
    for rule in CAMPAIGN_RULES:
        settings = combos(rules["campaign_rules"][rule]["grid"])
        scores = [float(ctx.gains(first_fire(getattr(ctx, rule)(**k), a, b), b)[mode].sum()) for k in settings]
        pick = int(np.argmax(np.round(scores)))
        L = rec["scenarios"][rule]["lines"]
        props[rule] = {"label": LABELS[rule], "now_best_knobs": settings[pick], "default_knobs": settings[0],
                       "train_window": f"{p.dates[a].date()} to {p.dates[b].date()}",
                       "train_gain_best": round(scores[pick]), "train_gain_default": round(scores[0]),
                       "walk_forward_gain_learned": L["learned"]["gain"], "walk_forward_gain_defaults": L["fixed_defaults"]["gain"],
                       "beats_defaults": L["learned"]["gain"] > L["fixed_defaults"]["gain"],
                       "adoptable_as": {ADOPTABLE[rule][k]: v for k, v in settings[pick].items()} if rule in ADOPTABLE else None}
    for sc, level in (("adsets", "adset"), ("ads", "ad"), ("placements", "placement")):
        r = rec["scenarios"].get(sc)
        if not r or r.get("grain") != "daily":
            continue
        now = levels.level_now(sim, level)
        props[sc] = {"label": LABELS[sc], "level": level, "entity": r["entity"], "rules": r["rules"],
                     "walk_forward_gain_learned": r["lines"]["learned"]["gain"],
                     "walk_forward_gain_defaults": r["lines"]["fixed_defaults"]["gain"],
                     "by_rule": {k: v["learned"]["gain"] for k, v in r["by_rule"].items()}, "now": now}
        if sc == "placements":
            use = "fires_today" if r["lines"]["learned"]["gain"] >= r["lines"]["fixed_defaults"]["gain"] else "default_fires_today"
            props[sc]["exclude_next_month"] = sorted({f["id"] for v in now.values() for f in v[use]})
    pl = rec["scenarios"]["placements"]
    if pl.get("grain") == "monthly" and pl.get("available"):
        last = pl["lines"]["learned"]["by_month"][-1] if pl["lines"]["learned"]["by_month"] else {}
        props["placements"] = {"label": LABELS["placements"], "exclude_next_month": last.get("excluded", []),
                               "knobs": last.get("knobs"), "walk_forward_gain_learned": pl["lines"]["learned"]["gain"],
                               "walk_forward_gain_defaults": pl["lines"]["fixed_defaults"]["gain"]}
    wd = rec["scenarios"]["weekdays"]
    props["weekdays"] = {"label": LABELS["weekdays"], "weekday_index_now": wd["weekday_index_now"],
                         "weekday_roas_now": wd["weekday_roas_now"], "window_now": wd["window_now"],
                         "pattern_stability": wd["pattern_stability"], "walk_forward_gain_learned": wd["lines"]["learned"]["gain"]}
    out = {"brand": sim.root.name, "made": str(date.today()), "money_mode": mode, "record_from": str(start.date()),
           "proposals": props}
    d = sim.root / "outputs" / "sim"
    d.mkdir(parents=True, exist_ok=True)
    (d / "learned_rules.json").write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return out


def adopt(root: Path, rule: str, by: str, why: str = "") -> dict:
    """Owner adopts the learner's knobs for one rule: written to clients/<brand>/tuning.yaml and logged. The pack's
    ranges still apply (Tuning refuses values outside them), so a [hard] rule cannot be loosened this way."""
    from core.memory.episodic_ledger import append_event
    from core.memory.warehouse import connect
    root = Path(root)
    lr = json.loads((root / "outputs" / "sim" / "learned_rules.json").read_text(encoding="utf-8"))
    prop = lr["proposals"].get(rule) or {}
    knobs = prop.get("adoptable_as")
    if not knobs:
        raise ValueError(f"'{rule}' has no knobs the daily run uses yet; adoptable: {sorted(ADOPTABLE)}")
    tp = root / "tuning.yaml"
    cur = yaml.safe_load(tp.read_text(encoding="utf-8")) if tp.exists() else {}
    cur = cur or {}
    for key, v in knobs.items():
        sec, k = key.split(".", 1)
        cur.setdefault(sec, {})[k] = v
    tp.write_text(yaml.safe_dump(cur, sort_keys=False, allow_unicode=True), encoding="utf-8")
    con = connect(root / "warehouse.duckdb")
    try:
        append_event(con, ticket_id="SIM", event_type="note", actor=by,
                     payload={"kind": "rule_tuning_adopted", "rule": rule, "knobs": knobs, "why": why,
                              "walk_forward_gain_learned": prop.get("walk_forward_gain_learned"),
                              "walk_forward_gain_defaults": prop.get("walk_forward_gain_defaults")})
    finally:
        con.close()
    return {"rule": rule, "written": knobs, "file": str(tp)}
