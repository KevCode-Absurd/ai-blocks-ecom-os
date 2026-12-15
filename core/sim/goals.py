"""The brand's business goal: what the agent optimises for, in the owner's priority order, tested on the brand's past.

From first principles. A media buyer controls three things: which campaigns (ad sets, ads, placements) keep money,
what happens to the money a pause frees (moved to the rest of the account, or not spent), and when to raise a
budget. Each business goal wants a different answer:

  revenue       keep money working: pause only what the rest of the account would beat, move the freed money,
                raise budgets while ROAS stays above the floor
  gross_profit  pause what loses money after costs (break-even), move freed money only where it earns
  roas          pause below-average spend and do not re-spend it, raise budgets only on very strong campaigns
  orders        like revenue, counted in orders (cheaper products count the same as dear ones)

A goal is an ordered list of these metrics with weights (rank 1 weighs most), plus floors the agent may never cross
to win the goal (for example "account ROAS never under break-even" or "gross profit falls at most 10%"). The goal's
rubric scores any outcome: the weighted sum of each metric's change in percent; an outcome that breaks a floor is
out. The same rubric picks the pause rule's knobs walk-forward on the brand's own past (as core/sim/engine.learn does
for gross profit), so every goal is tested on the months before it is used, never on hindsight.

    goal = goals.make(["revenue", "gross_profit"])              # rank weights 70/30, default floors
    r = goals.evaluate(sim, goal, "2025-11-01")                  # walk-forward: outcome, knobs by month, decisions
    c = goals.compare(sim, [goal, goals.preset("roas")])        # same months, every goal side by side
    goals.adopt(root, goal, r, by="owner", why="...")           # clients/<brand>/goal.yaml + tuning.yaml + ledger

Nothing here talks to Meta. Hard rules (rules.md) are never loosened: the knobs searched stay inside tuning.yaml's
ranges, and the R5 spend floor and the sale hold apply to every candidate.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from core.sim.engine import Context, actual, combos, first_fire, month_starts, roll, span
from core.engine import currency as _cur

METRICS = {
    "revenue": {"label": "Revenue", "unit": "inr", "higher": True,
                "why": "Sales Meta credits to the ads (7-day click, 1-day view)."},
    "gross_profit": {"label": "Gross profit", "unit": "inr", "higher": True,
                     "why": "Revenue after product, shipping, fees and returns, minus ad spend (revenue / break-even ROAS - spend)."},
    "roas": {"label": "ROAS", "unit": "x", "higher": True,
             "why": "Revenue per rupee of ad spend, for the whole account."},
    "orders": {"label": "Orders", "unit": "n", "higher": True,
               "why": "Purchases Meta credits to the ads."},
}
RANK_WEIGHTS = {1: [1.0], 2: [0.7, 0.3], 3: [0.6, 0.3, 0.1], 4: [0.5, 0.25, 0.15, 0.1]}
FREED = ("auto", "move", "cut")      # auto: whichever the goal scores higher, decided on the training months

PRESETS = {
    "revenue": {"label": "Revenue first", "priority": ["revenue", "gross_profit"]},
    "gross_profit": {"label": "Profit first", "priority": ["gross_profit", "revenue"]},
    "roas": {"label": "ROAS first", "priority": ["roas", "gross_profit"]},
    "revenue_profit": {"label": "Revenue and profit", "priority": ["revenue", "gross_profit"], "weights": [0.5, 0.5]},
    "orders": {"label": "Orders first", "priority": ["orders", "gross_profit"]},
}
DEFAULT_FLOORS = {"min_roas_x_breakeven": None, "max_gross_profit_drop_pct": 10.0, "max_revenue_drop_pct": 15.0}
FLOOR_LABELS = {"min_roas_x_breakeven": "Account ROAS never under this x break-even",
                "max_gross_profit_drop_pct": "Gross profit falls at most this % (of gross profit before ads)",
                "max_revenue_drop_pct": "Revenue falls at most this %"}
# How each metric sets the scale rule (decisions.scale_headroom, x break-even). Not replayed: the budget curves decide
# whether a raise really holds, and they are only used once they beat 'ROAS stays the same' on the brand.
SCALE_HEADROOM = {"revenue": 1.0, "gross_profit": 1.15, "roas": 1.5, "orders": 1.0}
SEARCH = {   # knobs the goal may move: inside tuning.yaml's ranges; the first value is the pack default
    "below_bar": {"window_days": [14, 7, 21], "share_of_account": [0.75, 0.5, 1.0], "launch_days": [14, 7, 21],
                  "share_of_breakeven": [1.0, 0.75, 0.5, 1.25, 1.5]},
    "no_purchase": {"cpa_multiple": [3.0, 2.0, 1.5, 6.0]},
}
TUNING_KEY = {("below_bar", "window_days"): "decisions.pause_window_days",
              ("below_bar", "share_of_account"): "decisions.pause_share_of_account",
              ("below_bar", "launch_days"): "decisions.launch_grace_days",
              ("below_bar", "share_of_breakeven"): "decisions.pause_share_of_breakeven",
              ("no_purchase", "cpa_multiple"): "decisions.no_purchase_cpa_multiple"}


# ---------------------------------------------------------------- the goal itself

def make(priority, weights=None, floors=None, freed_budget: str = "auto", name: str | None = None,
         label: str | None = None) -> dict:
    """A goal from an ordered list of metrics. Weights default to the rank weights; they are normalised to 1."""
    pr = [m for m in dict.fromkeys(priority or []) if m in METRICS]
    if not pr:
        raise ValueError(f"a goal needs at least one of {sorted(METRICS)}")
    w = list(weights) if weights else RANK_WEIGHTS[len(pr)]
    if len(w) != len(pr) or any(float(x) < 0 for x in w) or sum(float(x) for x in w) <= 0:
        raise ValueError("one weight per metric, none negative, not all zero")
    tot = sum(float(x) for x in w)
    fl = {**DEFAULT_FLOORS, **{k: v for k, v in (floors or {}).items() if k in DEFAULT_FLOORS}}
    if freed_budget not in FREED:
        raise ValueError(f"freed_budget must be one of {FREED}")
    nm = name or "_".join(pr)
    return {"name": nm, "label": label or " then ".join(METRICS[m]["label"] for m in pr),
            "priority": pr, "weights": {m: round(float(x) / tot, 4) for m, x in zip(pr, w)},
            "floors": {k: (None if v in (None, "") else float(v)) for k, v in fl.items()}, "freed_budget": freed_budget}


def preset(name: str) -> dict:
    p = PRESETS[name]
    return make(p["priority"], p.get("weights"), p.get("floors"), p.get("freed_budget", "auto"), name, p["label"])


def presets() -> list[dict]:
    return [preset(k) for k in PRESETS]


def from_dict(d: dict) -> dict:
    d = d or {}
    pr = d.get("priority") or ["gross_profit"]
    w = d.get("weights")
    if isinstance(w, dict):
        w = [w.get(m, 0) for m in pr]
    return make(pr, w, d.get("floors"), d.get("freed_budget", "auto"), d.get("name"), d.get("label"))


def path(root: Path) -> Path:
    return Path(root) / "goal.yaml"


def load(root: Path) -> dict:
    """The brand's adopted goal, or the pack default (profit first: what every rule was written for)."""
    p = path(root)
    if p.exists():
        d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        g = from_dict(d.get("goal") or d)
        return {**g, "set_by": d.get("set_by"), "set_at": d.get("set_at"), "why": d.get("why"), "adopted": True}
    return {**preset("gross_profit"), "adopted": False}


# ---------------------------------------------------------------- the rubric

def outcome(base: dict, dS: float, dV: float, dP: float, be: float) -> dict:
    """Account totals after a change, and each metric's change in percent of the baseline."""
    S0, V0, P0 = base["spend"], base["revenue"], base["orders"]
    S1, V1, P1 = S0 + dS, V0 + dV, P0 + dP
    G0, G1 = V0 / be - S0, V1 / be - S1
    r0, r1 = (V0 / S0 if S0 else 0.0), (V1 / S1 if S1 > 0 else 0.0)
    gscale = max(V0 / be, 1.0)     # gross profit before ad spend: always positive, and 1% of revenue moved = 1% here
    return {"spend": S1, "revenue": V1, "orders": P1, "gross_profit": G1, "roas": r1,
            "change": {"spend": dS, "revenue": dV, "orders": dP, "gross_profit": G1 - G0, "roas": r1 - r0},
            "pct": {"revenue": 100 * dV / V0 if V0 else 0.0, "orders": 100 * dP / P0 if P0 else 0.0,
                    "gross_profit": 100 * (G1 - G0) / gscale, "roas": 100 * (r1 / r0 - 1) if r0 else 0.0},
            "base": {"spend": S0, "revenue": V0, "orders": P0, "gross_profit": G0, "roas": r0}}


def breaks(goal: dict, o: dict, be: float) -> list[str]:
    """Floors this outcome crosses. A floor already crossed before the change only counts if the change makes it worse."""
    f, out = goal["floors"], []
    b = o["base"]
    if f.get("min_roas_x_breakeven") is not None:
        bar = f["min_roas_x_breakeven"] * be
        if o["roas"] < bar and o["roas"] < b["roas"] - 1e-9:
            out.append(f"account ROAS {o['roas']:.2f} under {bar:.2f}")
    if f.get("max_gross_profit_drop_pct") is not None and o["pct"]["gross_profit"] < -f["max_gross_profit_drop_pct"]:
        out.append(f"gross profit down {-o['pct']['gross_profit']:.1f}%")
    if f.get("max_revenue_drop_pct") is not None and o["pct"]["revenue"] < -f["max_revenue_drop_pct"]:
        out.append(f"revenue down {-o['pct']['revenue']:.1f}%")
    return out


def score(goal: dict, o: dict, be: float) -> float:
    """Weighted % change; -inf when a floor breaks. Rounded so near-ties go to the pack default (listed first)."""
    if breaks(goal, o, be):
        return float("-inf")
    return round(sum(w * o["pct"][m] for m, w in goal["weights"].items()), 3)


# ---------------------------------------------------------------- replaying a policy on the past

class Space:
    """Every candidate the goal may pick, computed once per simulator (shared by all goals compared)."""

    def __init__(self, sim, search: dict | None = None):
        self.sim = sim
        p = sim.panel
        rules = json.loads(json.dumps(sim.rules0))
        self.ctx = ctx = Context(p, rules)
        g = rules.get("goals") or {}
        sr = search or g.get("search") or SEARCH
        self.margin = float(g.get("switch_margin_points", 0.5))
        self.current = _current(sim)
        self.bb = _first(combos(sr["below_bar"]), self.current["below_bar"])     # today's settings first: ties and
        self.np_ = _first(combos(sr["no_purchase"]), self.current["no_purchase"])  # small wins keep them
        self.cbb = [ctx.below_bar(**k) for k in self.bb]
        self.cnp = [ctx.no_purchase(**k) for k in self.np_]
        self.csP = ctx.csP
        v7, p7 = roll(ctx.caV, 7), roll(ctx.caP, 7)
        self.aov7 = np.where(p7 > 0, v7 / np.where(p7 > 0, p7, 1), 0.0)
        self.be, self.eff, self.lag = p.be, ctx.eff, ctx.lag

    def base(self, a: int, b: int) -> dict:
        c = self.ctx
        return {"spend": float(span(c.caS, a, b)), "revenue": float(span(c.caV, a, b)), "orders": float(span(c.caP, a, b))}

    @staticmethod
    def combine(f1: np.ndarray, f2: np.ndarray) -> np.ndarray:
        both = (f1 >= 0) & (f2 >= 0)
        return np.where(both, np.minimum(f1, f2), np.maximum(f1, f2))

    def effects(self, fire: np.ndarray, end: int) -> dict:
        """Per campaign: what it spent and earned after the pause, and what the freed money earns if moved."""
        g = self.ctx.gains(fire, end)
        on = fire >= 0
        a = np.where(on, fire + 1 + self.lag, end + 1)
        P = span(self.csP, a, np.full_like(a, end))
        aov = np.where(on, self.aov7[np.clip(fire, 0, None)], 0.0)
        mv = g["spend"] * g["rest_roas"] * self.eff
        return {"on": on, "S": g["spend"], "V": g["value"], "P": P,
                "move": {"dS": np.zeros_like(mv), "dV": np.where(on, mv - g["value"], 0),
                         "dP": np.where(on, np.where(aov > 0, mv / np.where(aov > 0, aov, 1), 0) - P, 0)},
                "cut": {"dS": np.where(on, -g["spend"], 0), "dV": np.where(on, -g["value"], 0), "dP": np.where(on, -P, 0)}}

    def total(self, e: dict, mode) -> tuple[float, float, float]:
        """mode: 'move', 'cut', or an array of per-campaign modes."""
        if isinstance(mode, str):
            m = e[mode]
            return float(m["dS"].sum()), float(m["dV"].sum()), float(m["dP"].sum())
        mv = np.asarray(mode) == "move"
        pick = lambda k: float(np.where(mv, e["move"][k], e["cut"][k]).sum())
        return pick("dS"), pick("dV"), pick("dP")

    def best(self, goal: dict, t0: int, t1: int) -> dict:
        """The candidate the goal scores highest on days t0..t1 (decisions and effects both inside them)."""
        base = self.base(t0, t1)
        fb = [first_fire(c, t0, t1) for c in self.cbb]
        fn = [first_fire(c, t0, t1) for c in self.cnp]
        modes = ["move", "cut"] if goal["freed_budget"] == "auto" else [goal["freed_budget"]]
        if goal["freed_budget"] == "auto" and self.sim.rules0["money"].get("count") == "cut":
            modes = ["cut", "move"]          # the owner's own counting goes first in a tie
        own = self.current["freed_budget"] if self.current["freed_budget"] in modes else modes[0]
        best, cur = None, None
        for i, f1 in enumerate(fb):
            for j, f2 in enumerate(fn):
                e = self.effects(self.combine(f1, f2), t1)
                for md in modes:
                    o = outcome(base, *self.total(e, md), self.be)
                    sc = score(goal, o, self.be)
                    if best is None or sc > best["score"]:
                        best = {"score": sc, "i": i, "j": j, "mode": md, "outcome": o}
                    if i == 0 and j == 0 and md == own:
                        cur = {"score": sc, "i": 0, "j": 0, "mode": md, "outcome": o}
        if cur["score"] > float("-inf") and best["score"] < cur["score"] + self.margin:
            best = {**cur, "note": f"kept today's settings: nothing beat them by {self.margin} goal points on these months"}
        if best["score"] == float("-inf"):                  # nothing keeps every floor: change nothing
            best = {"score": 0.0, "i": None, "j": None, "mode": modes[0], "outcome": outcome(base, 0, 0, 0, self.be),
                    "note": "no setting kept every floor on these months, so the agent pauses nothing new"}
        return best

    def knobs(self, i, j) -> dict:
        return {"below_bar": None if i is None else self.bb[i], "no_purchase": None if j is None else self.np_[j]}


def _first(grid: list[dict], cur: dict) -> list[dict]:
    cur = {k: cur[k] for k in grid[0]} if all(k in cur for k in grid[0]) else None
    if cur is None:
        return grid
    rest = [g for g in grid if g != cur]
    return [cur] + rest


def _test_outcome(sp: Space, goal: dict, a: int, b: int, month_picks: list[dict]) -> tuple[dict, list, np.ndarray]:
    """Stitch the month-by-month picks over the test window, pause each campaign at most once, count to the end."""
    ctx, p = sp.ctx, sp.sim.panel
    cbar = np.zeros_like(p.S, dtype=bool)
    cnop = np.zeros_like(p.S, dtype=bool)
    mode_day = np.empty(len(p.dates), dtype=object)
    mode_day[:] = "move"
    for mp in month_picks:
        m0, m1 = mp["_m0"], mp["_m1"]
        if mp["_i"] is not None:
            cbar[:, m0:m1 + 1] = sp.cbb[mp["_i"]][:, m0:m1 + 1]
        if mp["_j"] is not None:
            cnop[:, m0:m1 + 1] = sp.cnp[mp["_j"]][:, m0:m1 + 1]
        mode_day[m0:m1 + 1] = mp["freed_budget"]
    fire = first_fire(cbar | cnop, a, b)
    e = sp.effects(fire, b)
    modes = np.where(fire >= 0, mode_day[np.clip(fire, 0, None)], "move")
    o = outcome(sp.base(a, b), *sp.total(e, modes), sp.be)
    dec = []
    for c in np.where(fire >= 0)[0]:
        t, md = int(fire[c]), str(modes[c])
        m = e[md]
        oc = outcome(sp.base(a, b), float(m["dS"][c]), float(m["dV"][c]), float(m["dP"][c]), sp.be)
        dec.append({"campaign_id": p.ids[c], "campaign": p.names[c], "paused_on": str(p.dates[t].date()),
                    "rule": "no_purchase" if cnop[c, t] else "below_bar",
                    "freed_budget": md, "spend_after": round(float(e["S"][c])), "revenue_after": round(float(e["V"][c])),
                    "roas_after": round(float(e["V"][c] / e["S"][c]), 2) if e["S"][c] else None,
                    "revenue_change": round(float(m["dV"][c])), "gross_profit_change": round(oc["change"]["gross_profit"]),
                    "orders_change": round(float(m["dP"][c]), 1),
                    "goal_points": round(sum(w * oc["pct"][k] for k, w in goal["weights"].items()), 3)})
    for d in dec:
        d["call"] = "right" if d["goal_points"] > 0 else ("no spend after" if d["spend_after"] < 1 else "wrong")
    dec.sort(key=lambda d: -abs(d["goal_points"]))
    return o, dec, fire


def _current(sim) -> dict:
    """The knobs the daily run uses now (pack defaults merged with the brand's tuning.yaml)."""
    from core.engine.tuning import Tuning
    t = Tuning(sim.root)
    g = lambda k, d: t.get(k, d)
    return {"below_bar": {"window_days": int(g("decisions.pause_window_days", 14)),
                          "share_of_account": float(g("decisions.pause_share_of_account", 0.75)),
                          "launch_days": int(g("decisions.launch_grace_days", 14)),
                          "share_of_breakeven": float(g("decisions.pause_share_of_breakeven", 1.0))},
            "no_purchase": {"cpa_multiple": float(g("decisions.no_purchase_cpa_multiple", 3.0))},
            "freed_budget": sim.rules0["money"].get("count", "move")}


def _fixed_outcome(sp: Space, goal: dict, kn: dict, a: int, b: int) -> dict:
    ctx = sp.ctx
    cond = ctx.below_bar(**kn["below_bar"]) | ctx.no_purchase(**kn["no_purchase"])
    fire = first_fire(cond, a, b)
    e = sp.effects(fire, b)
    o = outcome(sp.base(a, b), *sp.total(e, kn["freed_budget"]), sp.be)
    return {**_pub(o, goal, sp.be), "pauses": int((fire >= 0).sum())}


def _pub(o: dict, goal: dict, be: float) -> dict:
    r = lambda x, n=0: round(float(x), n)
    return {"spend": r(o["spend"]), "revenue": r(o["revenue"]), "orders": r(o["orders"]),
            "gross_profit": r(o["gross_profit"]), "roas": r(o["roas"], 2),
            "change": {k: r(v, 2 if k == "roas" else 0) for k, v in o["change"].items()},
            "pct": {k: r(v, 2) for k, v in o["pct"].items()},
            "score": None if breaks(goal, o, be) else round(sum(w * o["pct"][m] for m, w in goal["weights"].items()), 2),
            "breaks": breaks(goal, o, be)}


def evaluate(sim, goal: dict, test_from: str | None = None, test_to: str | None = None, space: Space | None = None,
             months_back: int = 12) -> dict:
    """Walk-forward on the brand's past: before each test month, pick the candidate the goal scores highest on the
    train_days before it, use it for that month; count the real days after each pause. Also: the rules as they are
    now, under the same rubric, and what really happened."""
    sp = space or Space(sim)
    p = sim.panel
    end = p.dates[-1]
    tf = pd.Timestamp(test_from) if test_from else (end - pd.DateOffset(months=months_back)).replace(day=1)
    a = p.idx(tf)
    b = p.idx(test_to) if test_to else len(p.dates) - 1
    if a < 120:
        raise ValueError(f"The replay needs 120 days of data before the first day it judges. Data starts on "
                         f"{p.dates[0]:%d %b %Y}, so it can judge days from {p.dates[0] + pd.Timedelta(days=120):%d %b %Y}.")
    L = sim.rules0["learn"]
    td, mintd = int(L.get("train_days", 180)), int(L.get("min_train_days", 90))
    ms = month_starts(p, a, b)
    picks = []
    for k, m0 in enumerate(ms):
        m1 = (ms[k + 1] - 1) if k + 1 < len(ms) else b
        t0, t1 = max(0, m0 - td), m0 - 1
        if t1 - t0 + 1 < mintd:
            bst = {"score": 0.0, "i": 0, "j": 0, "mode": "move", "outcome": None}
        else:
            bst = sp.best(goal, t0, t1)
        picks.append({"month": str(p.dates[m0].date())[:7], "knobs": sp.knobs(bst["i"], bst["j"]),
                      "freed_budget": bst["mode"], "train_score": bst["score"], "note": bst.get("note"),
                      "_m0": m0, "_m1": m1, "_i": bst["i"], "_j": bst["j"]})
    o, dec, fire = _test_outcome(sp, goal, a, b, picks)
    # the pick for next month: best on the train window ending today
    bn = sp.best(goal, max(0, b - td + 1), b)
    now = {"knobs": sp.knobs(bn["i"], bn["j"]), "freed_budget": bn["mode"], "train_score": bn["score"],
           "train_window": f"{p.dates[max(0, b - td + 1)].date()} to {p.dates[b].date()}", "note": bn.get("note")}
    cur = sp.current
    base = sp.base(a, b)
    act = actual(sp.ctx, a, b)
    gl = {**_pub(o, goal, sp.be), "pauses": int((fire >= 0).sum())}
    cr = {**_fixed_outcome(sp, goal, cur, a, b), "knobs": cur}
    beats = gl["score"] is not None and (cr["score"] is None or gl["score"] >= cr["score"] + sp.margin)
    verdict = {"use_goal_knobs": beats,
               "why": (f"Under this goal's rubric the goal-tuned rules scored {gl['score']} against {cr['score']} for "
                       "today's rules on the same months, so the goal's settings are used." if beats else
                       f"The goal-tuned rules scored {gl['score']} against {cr['score']} for today's rules: not a clear "
                       "win, so today's pause settings stay. The goal still sets what happens to freed budget, the "
                       "scale bar and the order of tickets.")}
    return {"goal": goal, "brand": sim.root.name, "ran_at": datetime.now().isoformat(timespec="seconds"),
            "test_from": str(p.dates[a].date()), "test_to": str(p.dates[b].date()), "breakeven_roas": sp.be,
            "move_efficiency": sp.eff,
            "actual": {"spend": round(base["spend"]), "revenue": round(base["revenue"]), "orders": round(base["orders"]),
                       "gross_profit": act["profit_after_ads"], "roas": act["roas"]},
            "goal_line": gl, "current_rules": cr, "verdict": verdict,
            "by_month": [{k: v for k, v in x.items() if not k.startswith("_")} for x in picks],
            "now": now, "scale_headroom": scale_headroom(goal),
            "decisions": dec[:60], "decision_record": _record(dec),
            "rubric": rubric(goal, sp.be),
            "caveats": caveats(sp)}


def _record(dec: list) -> dict:
    n = len(dec)
    right = sum(d["call"] == "right" for d in dec)
    wrong = sum(d["call"] == "wrong" for d in dec)
    return {"pauses": n, "right": right, "wrong": wrong, "hit_rate": round(right / (right + wrong), 3) if right + wrong else None}


def compare(sim, goals_list: list[dict], test_from: str | None = None, test_to: str | None = None,
            space: Space | None = None) -> dict:
    """Several goals on the same months, with the same candidates: the trade-off between them, side by side."""
    sp = space or Space(sim)
    runs = [evaluate(sim, g, test_from, test_to, space=sp) for g in goals_list]
    rows = [{"name": r["goal"]["name"], "label": r["goal"]["label"], "priority": r["goal"]["priority"],
             "weights": r["goal"]["weights"], **{k: r["goal_line"][k] for k in ("revenue", "gross_profit", "roas", "orders", "spend", "pct", "change", "pauses", "breaks")},
             "now": r["now"], "record": r["decision_record"]} for r in runs]
    first = runs[0] if runs else {}
    return {"test_from": first.get("test_from"), "test_to": first.get("test_to"), "actual": first.get("actual"),
            "current_rules": first.get("current_rules"), "breakeven_roas": sp.be, "goals": rows}


def scale_headroom(goal: dict) -> dict:
    v = sum(w * SCALE_HEADROOM[m] for m, w in goal["weights"].items())
    v = round(min(2.0, max(1.0, v)), 2)
    return {"value": v, "tested": False,
            "why": "Raise a budget only when two windows in a row clear this multiple of break-even. Set from the goal's "
                   "weights; not replayed, because a raise's effect needs the budget curves, which are only trusted once "
                   "they beat 'ROAS stays the same' on this brand."}


def metrics() -> dict:
    """METRICS with their words in the active brand's money ("Revenue per dollar of ad spend")."""
    return {m: {**v, "why": _cur.words(v["why"])} for m, v in METRICS.items()}


def rubric(goal: dict, be: float) -> dict:
    """What the agent is judged on under this goal, in words and numbers."""
    lines = [{"metric": m, "label": METRICS[m]["label"], "weight": w, "why": _cur.words(METRICS[m]["why"])}
             for m, w in goal["weights"].items()]
    fl = []
    for k, v in goal["floors"].items():
        if v is None:
            continue
        fl.append({"floor": k, "label": FLOOR_LABELS[k], "value": v,
                   "means": (f"account ROAS {v * be:.2f}" if k == "min_roas_x_breakeven" else f"{v:g}%")})
    return {"score": "Sum over metrics of weight x the metric's change in percent of what really happened. A result "
                     "that crosses a floor scores nothing, whatever it gains.",
            "metrics": lines, "floors": fl, "freed_budget": goal["freed_budget"],
            "decision_call": "A pause is right when it adds goal points (its own change, scored by the same weights)."}


def caveats(sp: Space) -> list[str]:
    return [
        "Each month's knobs were chosen only on the months before it; results are the account's real days after.",
        f"Moved money earns {sp.eff} x the rest of the account's 7-day ROAS that day; cut money is not spent.",
        "Revenue, ROAS and orders are Meta's own numbers (7-day click, 1-day view); gross profit is revenue / break-even "
        "ROAS minus spend, so it moves with Meta revenue.",
        "Only the campaign pause rules and what happens to freed money are replayed. Budget raises follow the goal's "
        "scale bar but are not replayed.",
        "A goal cannot loosen a hard rule: the R5 spend floor and the sale hold apply to every setting tried.",
    ]


# ---------------------------------------------------------------- adopt, report, ticket order

def adopt(root: Path, goal: dict, evaluation: dict | None, by: str, why: str = "") -> dict:
    """The owner sets the goal: clients/<brand>/goal.yaml (with the rubric and the replay record), the knobs the goal
    picked for next month in tuning.yaml (inside the pack's ranges), freed-money counting in sim_rules.yaml, a brand
    brief the agent reads (knowledge/goal.md), and a ledger event."""
    from core.engine.tuning import Tuning
    from core.memory.episodic_ledger import append_event
    from core.memory.warehouse import connect
    root = Path(root)
    goal = from_dict(goal)
    knobs, freed = {}, goal["freed_budget"]
    if evaluation:
        now = evaluation.get("now") or {}
        use = (evaluation.get("verdict") or {}).get("use_goal_knobs", True)
        for rule, kv in ((now.get("knobs") or {}) if use else {}).items():
            for k, v in (kv or {}).items():
                if (rule, k) in TUNING_KEY:
                    knobs[TUNING_KEY[(rule, k)]] = v
        if freed == "auto":
            freed = now.get("freed_budget") or "move"
    knobs["decisions.scale_headroom"] = scale_headroom(goal)["value"]
    tp = root / "tuning.yaml"
    cur = (yaml.safe_load(tp.read_text(encoding="utf-8")) if tp.exists() else {}) or {}
    spec = Tuning(None).spec
    refused = {}
    for key, v in knobs.items():
        s = spec.get(key) or {}
        if ("min" in s and v < s["min"]) or ("max" in s and v > s["max"]):
            refused[key] = v
            continue
        sec, k = key.split(".", 1)
        cur.setdefault(sec, {})[k] = v
    text = tp.read_text(encoding="utf-8") if tp.exists() else ""
    head = "".join(ln for ln in text.splitlines(True) if ln.startswith("#"))
    tp.write_text(head + yaml.safe_dump(cur, sort_keys=False, allow_unicode=True), encoding="utf-8")
    sr = root / "sim_rules.yaml"
    sd = (yaml.safe_load(sr.read_text(encoding="utf-8")) if sr.exists() else {}) or {}
    sd.setdefault("money", {})["count"] = freed
    sr.write_text(yaml.safe_dump(sd, sort_keys=False, allow_unicode=True), encoding="utf-8")
    rec = None
    if evaluation:
        rec = {"test_from": evaluation["test_from"], "test_to": evaluation["test_to"],
               "goal_line": {k: evaluation["goal_line"][k] for k in ("revenue", "gross_profit", "roas", "orders", "pct", "pauses")},
               "current_rules": {k: evaluation["current_rules"][k] for k in ("revenue", "gross_profit", "roas", "orders", "pct", "pauses")},
               "actual": evaluation["actual"]}
    doc = {"goal": {k: goal[k] for k in ("name", "label", "priority", "weights", "floors", "freed_budget")},
           "set_by": by, "set_at": datetime.now().isoformat(timespec="seconds"), "why": why,
           "freed_budget_now": freed, "knobs_written": {k: v for k, v in knobs.items() if k not in refused},
           "knobs_refused": refused, "replay": rec}
    path(root).write_text("# The brand's business goal (core/sim/goals.py). Set from the console's Goals screen or\n"
                          "# `python -m core.sim goal <brand> --set ...`; every change is a ledger event.\n"
                          + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    kd = root / "knowledge"
    kd.mkdir(exist_ok=True)
    (kd / "goal.md").write_text(brief_md(goal, freed, doc["knobs_written"], evaluation), encoding="utf-8")
    con = connect(root / "warehouse.duckdb")
    try:
        append_event(con, ticket_id="GOAL", event_type="note", actor=by,
                     payload={"kind": "goal_set", "goal": doc["goal"], "why": why, "knobs": doc["knobs_written"],
                              "freed_budget": freed, "replay": rec})
    finally:
        con.close()
    return {"goal": doc["goal"], "file": str(path(root)), "knobs_written": doc["knobs_written"], "refused": refused,
            "freed_budget": freed, "brief": str(kd / "goal.md")}


def brief_md(goal: dict, freed: str, knobs: dict, ev: dict | None) -> str:
    """The brand's goal in words, for the agent: knowledge/goal.md (outranked only by rules.md hard rules)."""
    w = ", ".join(f"{METRICS[m]['label']} {int(round(v * 100))}%" for m, v in goal["weights"].items())
    fl = [f"- {FLOOR_LABELS[k]}: {v:g}" for k, v in goal["floors"].items() if v is not None]
    lines = [f"# Business goal: {goal['label']}", "",
             f"Optimise for, in this order: {w}. Every recommendation says what it does to each of these, in {_cur.unit_word()}s "
             "(or x for ROAS), and tickets are ranked by the same weights.", "",
             "Floors (never crossed to win the goal):", *(fl or ["- none"]), "",
             f"Freed budget: {'moved to the rest of the account' if freed == 'move' else 'not spent'}.",
             "", "Rule settings the goal picked on this brand's past (tuning.yaml):",
             *[f"- {k}: {v}" for k, v in knobs.items()], ""]
    if ev:
        g, c = ev["goal_line"], ev["current_rules"]
        lines += [f"Replay {ev['test_from']} to {ev['test_to']} (walk-forward, Meta's numbers): revenue "
                  f"{g['pct']['revenue']:+.1f}%, gross profit {g['pct']['gross_profit']:+.1f}%, ROAS {g['roas']:.2f} "
                  f"(the rules before: revenue {c['pct']['revenue']:+.1f}%, gross profit {c['pct']['gross_profit']:+.1f}%).", ""]
    lines += ["Hard rules in rules.md still apply in full. A goal never loosens them."]
    return "\n".join(lines) + "\n"


def ticket_points(t: dict, goal: dict, monthly: dict) -> float:
    """Rank a ticket by the goal: its gross profit and revenue at stake a month, each as % of a month of the account,
    weighted like the rubric (ROAS and orders follow revenue and spend for a ticket that does not say)."""
    gp, rv = t.get("gp_at_stake_per_month") or 0.0, t.get("revenue_at_stake_per_month")
    rv = gp if rv is None else rv
    m_rev, m_gp = max(monthly.get("revenue") or 1, 1), max(abs(monthly.get("gross_profit") or 0), 0.1 * (monthly.get("revenue") or 1), 1)
    pct = {"gross_profit": 100 * gp / m_gp, "revenue": 100 * rv / m_rev,
           "orders": 100 * rv / m_rev, "roas": 100 * (t.get("roas_points_per_month") or 0)}
    return sum(w * pct[m] for m, w in goal["weights"].items())


def report_md(ev: dict, comp: dict | None = None) -> str:
    g = ev["goal"]
    r = ev["rubric"]
    gl, cr, a = ev["goal_line"], ev["current_rules"], ev["actual"]
    inr = lambda x: f"{_cur.sym()}{x:,.0f}"
    sg = lambda x: f"{x:+.1f}%"
    dv = lambda line, k: f"{'+' if line['change'][k] >= 0 else '-'}{inr(abs(line['change'][k]))} ({sg(line['pct'][k])})"
    L = [f"# Goal test: {g['label']}", "",
         f"Brand {ev['brand']}. Replay {ev['test_from']} to {ev['test_to']}, walk-forward. Break-even ROAS "
         f"{ev['breakeven_roas']:.2f}. Made {ev['ran_at'][:16].replace('T', ' ')}.", "",
         "## The rubric", "", r["score"], "", "| Metric | Weight | What it is |", "|---|---|---|",
         *[f"| {x['label']} | {x['weight']:.0%} | {x['why']} |" for x in r["metrics"]], "",
         "Floors: " + ("; ".join(f"{x['label']} ({x['means']})" for x in r["floors"]) or "none") + ".",
         f"Freed budget: {r['freed_budget']}.", "",
         "## What it would have done", "",
         "| | Revenue | Gross profit | ROAS | Orders | Pauses |", "|---|---|---|---|---|---|",
         f"| What really happened | {inr(a['revenue'])} | {inr(a['gross_profit'])} | {a['roas']} | {a['orders']:,} | - |",
         f"| Rules as they are now | {dv(cr, 'revenue')} | {dv(cr, 'gross_profit')} | {cr['roas']} | "
         f"{sg(cr['pct']['orders'])} | {cr['pauses']} |",
         f"| This goal | {dv(gl, 'revenue')} | {dv(gl, 'gross_profit')} | {gl['roas']} | "
         f"{sg(gl['pct']['orders'])} | {gl['pauses']} |", "",
         "Gross profit's % is of gross profit before ad spend (revenue / break-even ROAS), so a rupee of revenue moved "
         "counts the same % in both.", "", f"Verdict: {ev['verdict']['why']}", ""]
    rec = ev["decision_record"]
    if rec["pauses"]:
        L += [f"Pauses that added goal points: {rec['right']} of {rec['right'] + rec['wrong']}"
              + (f" ({rec['hit_rate']:.0%})." if rec["hit_rate"] is not None else "."), ""]
    if comp:
        L += ["## Every goal on the same months", "", "| Goal | Revenue | Gross profit | ROAS | Orders | Pauses |",
              "|---|---|---|---|---|---|"]
        for x in comp["goals"]:
            L.append(f"| {x['label']} | {dv(x, 'revenue')} | {dv(x, 'gross_profit')} | {x['roas']} | "
                     f"{sg(x['pct']['orders'])} | {x['pauses']} |")
        L.append("")
    n = ev["now"]
    L += ["## The rules this goal sets for next month", "",
          f"Chosen on {n['train_window']}. Freed budget: {n['freed_budget']}.", ""]
    for rule, kv in (n["knobs"] or {}).items():
        L.append(f"- {rule}: " + (", ".join(f"{k} {v}" for k, v in kv.items()) if kv else "off"))
    L += [f"- scale bar: {ev['scale_headroom']['value']}x break-even (set from the weights, not replayed)", "",
          "## Month by month", "", "| Month | Pause bar knobs | No-purchase | Freed budget |", "|---|---|---|---|"]
    for m in ev["by_month"]:
        bb, np_ = (m["knobs"] or {}).get("below_bar"), (m["knobs"] or {}).get("no_purchase")
        L.append(f"| {m['month']} | " + (", ".join(f"{k} {v}" for k, v in bb.items()) if bb else "off") + " | "
                 + (f"{np_['cpa_multiple']}x CPA" if np_ else "off") + f" | {m['freed_budget']} |")
    L += ["", "## Biggest decisions", "", "| Campaign | Paused | Freed budget | Revenue | Gross profit | Call |",
          "|---|---|---|---|---|---|"]
    for d in ev["decisions"][:15]:
        L.append(f"| {d['campaign']} | {d['paused_on']} | {d['freed_budget']} | {inr(d['revenue_change'])} | "
                 f"{inr(d['gross_profit_change'])} | {d['call']} |")
    L += ["", "## Caveats", "", *[f"- {c}" for c in ev["caveats"]]]
    return "\n".join(L) + "\n"


def report_html(ev: dict, comp: dict | None = None) -> str:
    """The same report as one self-contained page (prints cleanly to PDF)."""
    import html
    md = report_md(ev, comp)
    out, table = [], []

    def flush():
        if not table:
            return
        rows = [r for r in table if not set(r.replace("|", "").strip()) <= {"-"}]
        cells = [[html.escape(c.strip()) for c in r.strip().strip("|").split("|")] for r in rows]
        out.append("<table><thead><tr>" + "".join(f"<th>{c}</th>" for c in cells[0]) + "</tr></thead><tbody>"
                   + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in cells[1:]) + "</tbody></table>")
        table.clear()
    for ln in md.splitlines():
        if ln.startswith("|"):
            table.append(ln)
            continue
        flush()
        if ln.startswith("# "):
            out.append(f"<h1>{html.escape(ln[2:])}</h1>")
        elif ln.startswith("## "):
            out.append(f"<h2>{html.escape(ln[3:])}</h2>")
        elif ln.startswith("- "):
            out.append(f"<li>{html.escape(ln[2:])}</li>")
        elif ln.strip():
            out.append(f"<p>{html.escape(ln)}</p>")
    flush()
    css = ("body{font:15px/1.5 system-ui,sans-serif;max-width:880px;margin:32px auto;padding:0 20px;color:#111}"
           "h1{font-size:26px}h2{font-size:18px;margin-top:28px;border-top:1px solid #ddd;padding-top:16px}"
           "table{border-collapse:collapse;width:100%;margin:8px 0}th,td{border-bottom:1px solid #e5e5e5;padding:6px 8px;"
           "text-align:left;font-variant-numeric:tabular-nums}th{background:#f6f6f6}li{margin:2px 0}")
    return (f"<!doctype html><html lang=\"en\"><meta charset=\"utf-8\"><title>{html.escape(ev['goal']['label'])} - goal test"
            f"</title><style>{css}</style><body>" + "\n".join(out) + "</body></html>")


def write_report(root: Path, ev: dict, comp: dict | None = None) -> dict:
    d = Path(root) / "outputs" / "goals"
    d.mkdir(parents=True, exist_ok=True)
    stem = f"goal_{ev['goal']['name']}_{date.today()}"
    (d / f"{stem}.json").write_text(json.dumps({"evaluation": ev, "comparison": comp}, indent=2, ensure_ascii=False,
                                               default=str), encoding="utf-8")
    (d / f"{stem}.md").write_text(report_md(ev, comp), encoding="utf-8")
    (d / f"{stem}.html").write_text(report_html(ev, comp), encoding="utf-8")
    (d / "latest.html").write_text(report_html(ev, comp), encoding="utf-8")
    (d / "latest.md").write_text(report_md(ev, comp), encoding="utf-8")
    return {"html": str(d / f"{stem}.html"), "md": str(d / f"{stem}.md"), "json": str(d / f"{stem}.json")}
