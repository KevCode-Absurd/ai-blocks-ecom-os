"""Daily campaign replay, the money counting and the walk-forward learner. Deterministic numpy; see __init__.py."""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import yaml
from core.engine.workspace import AGENT_DIR  # the brand's pack version (core/pack/versions.py)
from core.engine import currency as _cur

REPO = Path(__file__).resolve().parents[2]
PACK_RULES = AGENT_DIR / "sim_rules.yaml"


def _merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in (b or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_rules(root: Path | None = None) -> dict:
    rules = yaml.safe_load(PACK_RULES.read_text(encoding="utf-8"))
    if root is not None and (Path(root) / "sim_rules.yaml").exists():
        rules = _merge(rules, yaml.safe_load((Path(root) / "sim_rules.yaml").read_text(encoding="utf-8")) or {})
    return rules


def combos(grid: dict) -> list[dict]:
    """Every knob setting; the first one is the pack default (the first value of each list)."""
    keys = list(grid)
    return [dict(zip(keys, vals)) for vals in itertools.product(*[grid[k] for k in keys])]


def csum(x: np.ndarray) -> np.ndarray:
    z = np.zeros(x.shape[:-1] + (1,))
    return np.concatenate([z, np.cumsum(x, axis=-1)], axis=-1)


def roll(cs: np.ndarray, w: int) -> np.ndarray:
    """Sum of the w days ending on each day (inclusive), from a cumulative sum with a leading zero."""
    t = cs.shape[-1] - 1
    idx = np.arange(t)
    return cs[..., idx + 1] - cs[..., np.maximum(0, idx + 1 - w)]


def span(cs: np.ndarray, a, b) -> np.ndarray:
    """Sum over days a..b inclusive (a > b gives 0)."""
    a, b = np.asarray(a), np.asarray(b)
    return np.where(b >= a, np.take_along_axis(cs, (b + 1)[..., None], -1)[..., 0]
                    - np.take_along_axis(cs, np.maximum(a, 0)[..., None], -1)[..., 0], 0.0) if cs.ndim > 1 else \
        np.where(b >= a, cs[b + 1] - cs[np.maximum(a, 0)], 0.0)


@dataclass
class Panel:
    dates: pd.DatetimeIndex
    ids: list
    names: list
    S: np.ndarray
    V: np.ndarray
    P: np.ndarray
    aS: np.ndarray
    aV: np.ndarray
    aP: np.ndarray
    hold: np.ndarray
    promo: np.ndarray
    be: float
    raw: pd.DataFrame

    def idx(self, d) -> int:
        return int(np.clip(self.dates.searchsorted(pd.Timestamp(d)), 0, len(self.dates) - 1))


def sale_days(cal: pd.DataFrame | None, dates: pd.DatetimeIndex, hold_days: int) -> tuple[np.ndarray, np.ndarray]:
    """(hold, on): hold = a confirmed sale is on or starts within hold_days; on = a confirmed sale is on."""
    hold, on = np.zeros(len(dates), bool), np.zeros(len(dates), bool)
    if cal is None or cal.empty:
        return hold, on
    c = cal[cal.status.astype(str).str.lower().eq("confirmed")] if "status" in cal else cal
    for r in c.itertuples():
        s, e = pd.Timestamp(r.start_date), pd.Timestamp(r.end_date)
        hold |= (dates >= s - pd.Timedelta(days=hold_days)) & (dates <= e)
        on |= (dates >= s) & (dates <= e)
    return hold, on


LEVELS = ("campaign", "adset", "ad", "placement")


def _placement_days(con) -> pd.DataFrame:
    """Account-wide placement days (publisher:position), summed over campaigns, from the campaign x placement x day
    backfill. An exclusion is set per placement, so the placement is the thing a rule pauses."""
    n = lambda c: f"COALESCE(TRY_CAST(NULLIF({c}, '') AS DOUBLE), 0)"
    return con.execute(f"""
        SELECT CAST(date_start AS DATE) AS date, publisher_platform || ':' || platform_position AS cid,
               publisher_platform || ' ' || replace(platform_position, '_', ' ') AS nm,
               sum({n('spend')}) spend, sum({n('impressions')}) impressions, sum({n('link_clicks')}) link_clicks,
               sum({n('add_to_cart')}) add_to_cart, sum({n('initiate_checkout')}) initiate_checkout,
               sum({n('purchases')}) purchases, sum({n('purchase_value')}) purchase_value, 0.0 video_3s_plays,
               sum({n('thruplays')}) thruplays, false is_promo_day
        FROM raw.meta_campaign_daily_by_placement GROUP BY 1, 2, 3""").df()


def has_level(con, level: str) -> bool:
    if level == "placement":
        return bool(con.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='raw' AND "
                                "table_name='meta_campaign_daily_by_placement'").fetchone()[0])
    return bool(con.execute("SELECT count(*) FROM main.meta_daily_insights WHERE level = ?", [level]).fetchone()[0])


def load_panel(con, be: float, hold_days: int = 3, level: str = "campaign") -> Panel:
    """One row per entity at `level` (campaign, adset, ad or placement), one column per day. The account's own days
    are the same at every level, so the rules and the money counting are the same at every level."""
    if level not in LEVELS:
        raise ValueError(f"level must be one of {LEVELS}")
    d = _placement_days(con) if level == "placement" else con.execute(
        "SELECT date, entity_id AS cid, entity_name AS nm, spend, impressions, link_clicks, add_to_cart, "
        "initiate_checkout, purchases, purchase_value, video_3s_plays, thruplays, is_promo_day "
        "FROM main.meta_daily_insights WHERE level = ?", [level]).df()
    for c in ("spend", "impressions", "link_clicks", "add_to_cart", "initiate_checkout", "purchases", "purchase_value",
              "video_3s_plays", "thruplays"):
        d[c] = pd.to_numeric(d[c], errors="coerce").fillna(0.0)
    d["is_promo_day"] = d.is_promo_day.fillna(False).astype(bool)
    d["date"] = pd.to_datetime(d.date)
    d["cid"] = d.cid.astype(str)
    a = con.execute("SELECT date, spend, purchase_value, purchases FROM main.meta_daily_insights WHERE level='account'").df()
    if a.empty:
        a = d.groupby("date", as_index=False)[["spend", "purchase_value", "purchases"]].sum()
    a["date"] = pd.to_datetime(a.date)
    dates = pd.date_range(min(d.date.min(), a.date.min()), max(d.date.max(), a.date.max()))
    piv = lambda col: d.pivot_table(index="cid", columns="date", values=col, aggfunc="sum").reindex(columns=dates, fill_value=0).fillna(0)
    S = piv("spend")
    ids = list(S.index)
    names = d.sort_values("date").groupby("cid").nm.last().reindex(ids).fillna("").tolist()
    acc = a.groupby("date")[["spend", "purchase_value", "purchases"]].sum().reindex(dates, fill_value=0)
    try:
        cal = con.execute("SELECT event_name, start_date, end_date, status FROM main.sales_calendar").df()
    except Exception:
        cal = None
    hold, on = sale_days(cal, dates, hold_days)
    return Panel(dates, ids, names, S.to_numpy(float), piv("purchase_value").reindex(ids).to_numpy(float),
                 piv("purchases").reindex(ids).to_numpy(float), acc.spend.to_numpy(float),
                 acc.purchase_value.to_numpy(float), acc.purchases.to_numpy(float), hold, on, float(be), d)


class Context:
    """Everything a rule may look at on day t, computed once. Nothing here looks past day t."""

    def __init__(self, p: Panel, rules: dict):
        self.p = p
        self.rules = rules
        m = rules["money"]
        self.floor_k = float(m.get("hard_floor_cpa_multiple", 1.5))
        self.eff = float(m.get("move_efficiency", 0.8))
        self.lag = int(m.get("pause_lag_days", 0))
        self.min_window_cpa = float(rules["campaign_rules"].get("min_window_cpa", 1.0))
        self.csS, self.csV, self.csP = csum(p.S), csum(p.V), csum(p.P)
        self.caS, self.caV, self.caP = csum(p.aS), csum(p.aV), csum(p.aP)
        self.cpa90 = roll(self.caS, 90) / np.maximum(roll(self.caP, 90), 1.0)
        s7 = roll(self.caS, 7)
        self.acct_roas7 = np.where(s7 > 0, roll(self.caV, 7) / np.where(s7 > 0, s7, 1), 0.0)
        T = p.S.shape[1]
        has = p.S > 0
        self.first = np.where(has.any(1), has.argmax(1), T + 1)
        self.age = np.arange(T)[None, :] - self.first[:, None] + 1
        self.lifeS, self.lifeP = self.csS[:, 1:], self.csP[:, 1:]
        self.live = has
        self.floor = self.lifeS >= self.floor_k * self.cpa90[None, :]
        self._roll: dict = {}
        cS7, cV7 = self.rolls(7)
        rs, rv = s7[None, :] - cS7, roll(self.caV, 7)[None, :] - cV7
        self.rest_roas7 = np.where(rs > 0, rv / np.where(rs > 0, rs, 1), 0.0)

    def rolls(self, w: int):
        if w not in self._roll:
            self._roll[w] = (roll(self.csS, w), roll(self.csV, w))
        return self._roll[w]

    # ---------------------------------------------------------------- the base rules (sim_rules.yaml)
    def below_breakeven(self, window_days, share_of_breakeven, launch_days):
        rs, rv = self.rolls(int(window_days))
        return ((self.age >= launch_days) & (rs >= self.min_window_cpa * self.cpa90) &
                (rv < share_of_breakeven * self.p.be * rs) & self.live & self.floor & ~self.p.hold[None, :])

    def below_baseline(self, window_days, share_of_baseline, launch_days):
        rs, rv = self.rolls(int(window_days))
        return ((self.age >= launch_days) & (rs >= self.min_window_cpa * self.cpa90) &
                (rv < share_of_baseline * self.acct_roas7[None, :] * rs) & self.live & self.floor & ~self.p.hold[None, :])

    def bar(self, share_of_account, share_of_breakeven=1.0):
        """The pack's pause bar on each day: the lower of break-even and a share of the account's own 7-day ROAS. An
        account under break-even is judged against itself; one above break-even never pauses a profitable campaign."""
        return np.minimum(share_of_breakeven * self.p.be, share_of_account * self.acct_roas7)

    def below_bar(self, window_days, share_of_account, launch_days, share_of_breakeven=1.0):
        rs, rv = self.rolls(int(window_days))
        return ((self.age >= launch_days) & (rs >= self.min_window_cpa * self.cpa90) &
                (rv < self.bar(share_of_account, share_of_breakeven)[None, :] * rs) & self.live & self.floor &
                ~self.p.hold[None, :])

    def no_purchase(self, cpa_multiple):
        k = max(float(cpa_multiple), self.floor_k)
        return (self.lifeP == 0) & (self.lifeS >= k * self.cpa90[None, :]) & self.live & ~self.p.hold[None, :]

    def why(self, rule: str, kn: dict, c: int, t: int) -> str:
        cpa = self.cpa90[t]
        if rule == "no_purchase":
            return f"{_cur.sym()}{self.lifeS[c, t]:,.0f} spent with no purchase (over {kn['cpa_multiple']}x target CPA {_cur.sym()}{cpa:,.0f})"
        if rule == "early_read":
            return kn.get("_why", "early read called it a likely loser")
        w = int(kn["window_days"])
        rs, rv = self.rolls(w)
        r = rv[c, t] / rs[c, t] if rs[c, t] else 0
        if rule == "below_bar":
            bar = float(self.bar(kn["share_of_account"], kn.get("share_of_breakeven", 1.0))[t])
            return (f"{w}-day ROAS {r:.2f} under the pause bar {bar:.2f} (lower of break-even {self.p.be:.2f} and "
                    f"{kn['share_of_account']}x the account's 7-day ROAS {self.acct_roas7[t]:.2f})")
        if rule == "below_breakeven":
            return f"{w}-day ROAS {r:.2f} under {kn['share_of_breakeven']}x break-even ({kn['share_of_breakeven'] * self.p.be:.2f})"
        return (f"{w}-day ROAS {r:.2f} under {kn['share_of_baseline']}x the account's 7-day ROAS "
                f"({kn['share_of_baseline'] * self.acct_roas7[t]:.2f})")

    # ---------------------------------------------------------------- money
    def gains(self, fire: np.ndarray, end: int) -> dict:
        """fire[c] = day index the rule fired (-1 = never). Effects are days fire+1+lag .. end, real numbers."""
        on = fire >= 0
        a = np.where(on, fire + 1 + self.lag, end + 1)
        S = span(self.csS, a, np.full_like(a, end))
        V = span(self.csV, a, np.full_like(a, end))
        r = np.where(on, self.rest_roas7[np.arange(len(fire)), np.clip(fire, 0, None)], 0.0)
        cut = S - V / self.p.be
        move = (S * r * self.eff - V) / self.p.be
        return {"spend": S, "value": V, "rest_roas": r, "cut": np.where(on, cut, 0), "move": np.where(on, move, 0)}


def first_fire(cond: np.ndarray, a: int, b: int) -> np.ndarray:
    if b < a:
        return np.full(cond.shape[0], -1)
    w = cond[:, a:b + 1]
    hit = w.any(1)
    return np.where(hit, w.argmax(1) + a, -1)


def month_starts(p: Panel, a: int, b: int) -> list[int]:
    out = [a]
    for i in range(a + 1, b + 1):
        if p.dates[i].day == 1:
            out.append(i)
    return out


def actual(ctx: Context, a: int, b: int) -> dict:
    s, v = float(span(ctx.caS, a, b)), float(span(ctx.caV, a, b))
    return {"spend": round(s), "revenue": round(v), "roas": round(v / s, 2) if s else None,
            "profit_after_ads": round(v / ctx.p.be - s)}


def totals(g: dict, fire: np.ndarray, base: dict, be: float, mode: str) -> dict:
    on = fire >= 0
    S, V = float(g["spend"][on].sum()), float(g["value"][on].sum())
    out = {"pauses": int(on.sum()), "spend_paused": round(S), "revenue_lost": round(V),
           "roas_of_paused_spend": round(V / S, 2) if S else None,
           "gain_if_cut": round(float(g["cut"].sum())), "gain_if_moved": round(float(g["move"].sum()))}
    gain = out["gain_if_cut"] if mode == "cut" else out["gain_if_moved"]
    out["gain"] = gain
    out["sim_spend"] = base["spend"] - (round(S) if mode == "cut" else 0)
    out["sim_profit_after_ads"] = base["profit_after_ads"] + gain
    return out


def learn(ctx: Context, conds: list[np.ndarray], kn: list[dict], a: int, b: int, mode: str) -> dict:
    """Walk-forward: before each test month, score every knob setting on the train_days before it (decisions and
    effects both inside that window) and use the best for that month. Ties go to the earlier setting (pack default
    first). Returns the month-by-month choice and the stitched condition over the test window."""
    L = ctx.rules["learn"]
    td, mintd = int(L.get("train_days", 180)), int(L.get("min_train_days", 90))
    chosen, stitched = [], np.zeros_like(conds[0])
    ms = month_starts(ctx.p, a, b)
    for j, m0 in enumerate(ms):
        m1 = (ms[j + 1] - 1) if j + 1 < len(ms) else b
        t0, t1 = max(0, m0 - td), m0 - 1
        if t1 - t0 + 1 < mintd:
            pick, scores = 0, None
        else:
            scores = [float(ctx.gains(first_fire(c, t0, t1), t1)[mode].sum()) for c in conds]
            pick = int(np.argmax(np.round(scores)))
        stitched[:, m0:m1 + 1] = conds[pick][:, m0:m1 + 1]
        chosen.append({"month": str(ctx.p.dates[m0].date())[:7], "knobs": kn[pick],
                       "train": f"{ctx.p.dates[t0].date()} to {ctx.p.dates[max(t1, t0)].date()}",
                       "train_gain_of_pick": None if scores is None else round(scores[pick]),
                       "train_gain_of_default": None if scores is None else round(scores[0])})
    return {"by_month": chosen, "cond": stitched}


def decisions(ctx: Context, fire: np.ndarray, g: dict, b: int, label_of, mode: str = "move") -> list[dict]:
    """`call`: right when pausing earned money under the chosen way of counting (cut: it stayed under break-even;
    move: the rest of the account would have earned more with that money)."""
    out = []
    for c in np.where(fire >= 0)[0]:
        t = int(fire[c])
        rule, kn = label_of(c, t)
        S, V = float(g["spend"][c]), float(g["value"][c])
        rafter = V / S if S else None
        out.append({"campaign_id": ctx.p.ids[c], "campaign": ctx.p.names[c], "paused_on": str(ctx.p.dates[t].date()),
                    "rule": rule, "knobs": {k: v for k, v in kn.items() if not k.startswith("_")},
                    "why": ctx.why(rule, kn, c, t), "account_roas_7d_then": round(float(ctx.acct_roas7[t]), 2),
                    "spend_after": round(S), "revenue_after": round(V),
                    "roas_after": None if rafter is None else round(rafter, 2),
                    "gain_if_cut": round(float(g["cut"][c])), "gain_if_moved": round(float(g["move"][c])),
                    "call": ("no spend after (already stopped)" if S < 1 else
                             ("right" if g[mode][c] > 0 else "wrong") + (
                                 (": it stayed under break-even" if rafter < ctx.p.be else ": it reached break-even")
                                 if mode == "cut" else
                                 (": the rest of the account earned more" if g[mode][c] > 0 else
                                  ": it did better than the rest of the account would have")))})
    return sorted(out, key=lambda r: -max(r["spend_after"], 0))


# ---------------------------------------------------------------- early read, retrained before each test month

def early_read_cond(ctx: Context, a: int, b: int, early_days: int = 5, require_usable: bool = False,
                    label: str = "breakeven") -> tuple[np.ndarray, list, dict]:
    """label: breakeven (will it reach break-even by day 14) or baseline (will it beat the account's own ROAS)."""
    from core.act import early_read
    p = ctx.p
    cond = np.zeros_like(p.S, dtype=bool)
    acct = pd.DataFrame({"date": p.dates, "spend": p.aS, "purchase_value": p.aV})
    full = early_read.launches_from(p.raw, p.be, early_days=early_days, label=label, account=acct)
    if full.empty:
        return cond, [], {}
    full["dday"] = [p.idx(pd.Timestamp(x) + pd.Timedelta(days=early_days - 1)) for x in full.launched]
    pos = {cid: i for i, cid in enumerate(p.ids)}
    models, why = [], {}
    ms = month_starts(p, a, b)
    for j, m0 in enumerate(ms):
        m1 = (ms[j + 1] - 1) if j + 1 < len(ms) else b
        train_df = early_read.launches_from(p.raw[p.raw.date < p.dates[m0]], p.be, early_days=early_days, label=label,
                                            account=acct[acct.date < p.dates[m0]])
        info = early_read.train(train_df) if not train_df.empty else {"usable": False, "why": "no launches yet"}
        models.append({"month": str(p.dates[m0].date())[:7], "usable": bool(info.get("usable")),
                       "n_train": info.get("n_train", info.get("n", 0)), "cut": info.get("loser_cut"),
                       "why": info.get("why"), "strongest_signals": info.get("strongest_signals")})
        if "_model" not in info or (require_usable and not info["usable"]):
            continue
        cur = full[(full.dday >= m0) & (full.dday <= m1)]
        if cur.empty:
            continue
        pr = early_read._predict(info["_model"], cur[early_read.FEATURES].to_numpy(float))
        for r, pv in zip(cur.itertuples(), pr):
            if pv < info["loser_cut"] and str(r.campaign_id) in pos:
                c = pos[str(r.campaign_id)]
                cond[c, r.dday:r.dday + 15 - early_days] = True     # only until day 14; then the base rules judge it
                goal = "beating the account's ROAS" if label == "baseline" else "break-even"
                why[c] = (f"day {early_days}: early read gave {pv:.0%} chance of {goal} by day 14 "
                          f"(cut-off {info['loser_cut']:.0%}; model {'passed' if info['usable'] else 'had not passed'} its test)")
    cond &= ctx.live & ctx.floor & ~p.hold[None, :]
    return cond, models, why
