"""Pick the past calls in a brand's own ad account most worth asking the owner about. Deterministic: no model.

    from core.expert.interview_cases import pick
    res = pick("clients/brand-01")                  # default bar: one average day of ad spend (last 365 days)
    res = pick("clients/brand-01", min_rupees=0)    # every case, however small

Reads (each one optional; a brand with less history simply gets fewer cases):
  outputs/decision-planner/replay_events.csv   every past budget raise, cut, pause and launch (built from
                                               meta/activity_log.csv) with the replay's own verdict
  outputs/decision-planner/replay_summary.json break-even ROAS and target cost per sale the replay used
  outputs/decision-planner/slow_kills.csv      campaigns that kept losing money month after month
  meta/insights_campaign_daily.csv             daily spend, sales and value per campaign (the before/after numbers)
  outputs/data-analyst/retro_monthly.csv       each month's gross-profit ratio (so rupees are gross profit)
  inputs/business_tracker/sales_calendar.csv   sale and festival windows
  tuning                                       the pack's numbers that still have no brand value

What becomes a case (each with dated, numbered evidence and the reason it is worth asking):
  mistakes   raise_broke (a raise, or run of raises, after which gross profit fell), raise_turned (a run of raises
             that paid at first, then stopped paying), cut_a_payer (a cut that removed money still earning above
             break-even), paused_winner (a pause while the last 14 days were above break-even), slow_kill (a loser
             left running well past the switch-off point), launch_never_paid
  wins       raise_paid (a raise, or run, after which gross profit rose), slow_starter (a launch below break-even in
             its first 14 days that you kept and that paid back)
  sales      one case per sale or festival window: the ramp, the pauses at the end, what the window made
  habits     raise_size, pause_lag, pause_roas, judge_window: your usual way, measured over all your calls
  contrasts  two campaigns that looked alike the week before, where you raised one and paused the other
  numbers    pack thresholds the agent still uses at their default for this brand

Ranking: by rupees at stake (gross profit, never spend), largest first. Each case states how its rupees were
worked out. Cases below `min_rupees` are left out (counted, never silently): the default bar is one average day
of ad spend over the last 365 days of data. Cases without a rupee figure (habits with no money attached, numbers)
come after the ranked ones and are always kept.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pandas as pd

from core.engine import currency as _cur
from core.engine.tuning import Tuning

EVENT_COLS = ("campaign_id", "day", "action", "change_pct", "old_budget", "new_budget", "actor", "campaign_name", "pre_spend",
              "pre_roas", "post_spend", "post_roas", "acct_roas_change", "marginal_roas", "gp_change_7d", "verdict", "pre14_roas",
              "pre14_spend", "pre14_gp", "kill_rule_fired", "days_late", "gp_lost_while_late", "first14_spend", "first14_roas",
              "first14_gp", "lifetime_spend", "lifetime_roas", "lifetime_gp")
PAUSED = {"Paused", "Inactive", "Campaign Paused", "Adset Paused", "Deleted", "Archived"}
SALE_WORDS = re.compile(r"\b(sale|countdown|hours left|last \d+ days?|eoss|bfcm|black friday|diwali|dhanteras|dhantheras|festive|festival|rakhi|raksha|"
                        r"valentine|akshaya|navratri|karwa|onam|anniversary|christmas|new year|holi|independence)\b", re.I)
RAISE_GAP_DAYS = 3        # raises (or cuts) on one campaign this close together are one run, asked about once
CONTRAST_DAYS = 21        # a contrast pairs calls made within this many days of each other
MERGE_DAYS = 7            # calls on one campaign this close together are one story (a cut then a pause)
MATERIAL_SHARE = 0.01     # default bar: a call worth at least 1% of the last year's ad spend
OWNER_KNOBS = ("decisions.max_scale_pct_48h", "decisions.kill_floor_cpa_multiple", "decisions.kill_roas_share_of_breakeven",
               "decisions.replay_window_days", "decisions.replay_held_share", "spend.incrementality_band",
               "creative.library_min_spend")
KNOB_WORDS = {
    "decisions.max_scale_pct_48h": "the largest budget raise the agent allows in 48 hours",
    "decisions.kill_floor_cpa_multiple": "how much a campaign must spend (in target costs per sale) before it can be switched off",
    "decisions.kill_roas_share_of_breakeven": "how low 7-day ROAS must fall, as a share of break-even, before switching off",
    "decisions.replay_window_days": "how many days after a change the agent waits to judge it",
    "decisions.replay_held_share": "how much of its ROAS a campaign must keep after a raise for the raise to count as holding",
    "spend.incrementality_band": "the share of Meta's claimed sales the agent assumes would not have happened without the ads",
    "creative.library_min_spend": "how much an ad must spend before the agent learns from it",
}


KNOB_WHY = {
    "decisions.max_scale_pct_48h": "Big jumps can knock a campaign back into Meta's learning phase and push it to dearer buyers.",
    "decisions.kill_floor_cpa_multiple": "Below this spend a campaign has not had enough money to show what it can do.",
    "decisions.kill_roas_share_of_breakeven": "Far enough under break-even that a bad week is not just noise.",
    "decisions.replay_window_days": "Long enough for sales that follow a click by a few days to show up, short enough to act on.",
    "decisions.replay_held_share": "A raise usually costs some ROAS; losing more than this means the extra money is buying weaker sales.",
    "spend.incrementality_band": "Meta counts some sales that would have happened anyway (repeat buyers, people who searched for "
                                 "you). A lift test would measure this for your brand.",
    "creative.library_min_spend": "About twice your target cost per sale, so every ad the agent learns from has had a fair chance.",
}

# ------------------------------------------------------------------ formatting in the owner's words

def knob_value(knob: str | None, v, sym: str = "₹") -> str:
    if isinstance(v, list):
        return " to ".join(knob_value(knob, x, sym) for x in (v[0], v[-1])) if v else "none"
    if knob and (knob.endswith("_spend") or knob.endswith("min_spend")):
        return inr(v, sym)
    if knob and (knob.endswith("_share") or knob.endswith("_band") or "share_of" in knob):
        return f"{float(v) * 100:.0f}%" if num(v) is not None else str(v)
    if knob and knob.endswith("_pct_48h"):
        return f"{v}%"
    if knob and knob.endswith("_days"):
        return f"{v} days"
    return str(v)


def num(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else v


_CODE_OF = {s: c for c, s in _cur.SYMBOLS.items()}


def code_of(sym: str) -> str:
    """The currency a symbol stands for ("$" -> USD); a code written as the symbol ("XYZ ") stays that code."""
    return _CODE_OF.get(sym) or _cur.code(sym)


def unit(sym: str = "₹") -> str:
    """One unit of that money in words: "rupee", "dollar"."""
    return _cur.word(code_of(sym))


def inr(x, sym: str = "₹") -> str:
    """₹34,730 / ₹3.29 lakh / ₹1.25 crore (Indian grouping). Any other currency: $34,730 / $329K / $12.5M."""
    v = num(x)
    if v is None:
        return "n/a"
    if sym != "₹":
        return _cur.fmt_money(v, code_of(sym)).replace(_cur.MINUS, "-")
    sign, v = ("-" if v < 0 else ""), abs(v)
    if v >= 1e7:
        return f"{sign}{sym}{v / 1e7:.2f} crore"
    if v >= 1e5:
        return f"{sign}{sym}{v / 1e5:.2f} lakh"
    s = f"{round(v):d}"
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        s = head + "," + tail
    return f"{sign}{sym}{s}"


def roas(x) -> str:
    v = num(x)
    return "n/a" if v is None else f"{v:.2f}"


def day(d) -> str:
    d = pd.Timestamp(d)
    return f"{d.day} {d:%b %Y}"


def pct(x) -> str:
    v = num(x)
    return "n/a" if v is None else f"{v:+.0f}%"


# ------------------------------------------------------------------ loading

def _csv(p: Path) -> pd.DataFrame | None:
    if not p.exists():
        return None
    try:
        df = pd.read_csv(p)
    except (pd.errors.EmptyDataError, pd.errors.ParserError):
        return None
    return df if len(df) else None


def _json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except json.JSONDecodeError:
        return {}


class History:
    """Everything the picker reads, with what was missing."""

    def __init__(self, root: Path):
        self.root = Path(root)
        r = self.root
        self.missing: list[str] = []
        self.events = self._need(r / "outputs/decision-planner/replay_events.csv", "the decision replay (past raises, cuts, "
                                 "pauses and launches); run decision_replay.py to get questions about past calls")
        self.summary = _json(r / "outputs/decision-planner/replay_summary.json")
        self.slow = _csv(r / "outputs/decision-planner/slow_kills.csv")
        self.daily = self._need(r / "meta/insights_campaign_daily.csv", "daily campaign results (meta/insights_campaign_daily.csv)")
        self.calendar = self._need(r / "inputs/business_tracker/sales_calendar.csv", "the sales calendar "
                                   "(inputs/business_tracker/sales_calendar.csv); without it there are no sale questions")
        rm = _csv(r / "outputs/data-analyst/retro_monthly.csv")
        brain = _json(r / "brand_brain.json")
        targets = brain.get("targets") or {}
        ident = {**(brain.get("identity") or {})}
        ident["currency"] = ident.get("currency") or brain.get("currency")
        self.currency = _cur.brand_currency(r, ident)   # brand_brain.json identity.currency, workspace.yaml, founder.yaml
        self.sym = _cur.symbol(self.currency)
        self.be = num(self.summary.get("breakeven_roas")) or num(_json(r / "outputs/data-analyst/retro_summary.json").get("breakeven_roas")) \
            or num(targets.get("breakeven_roas"))
        gp = dict(zip(rm.month.astype(str), rm.gp_ratio_used)) if rm is not None and "gp_ratio_used" in rm else {}
        gp = {k: v for k, v in gp.items() if num(v)}
        self.gp_fallback = (sum(gp.values()) / len(gp)) if gp else (1 / self.be if self.be else 0.3)
        self.gp_assumed = not gp and not self.be
        self.be = self.be or round(1 / self.gp_fallback, 2)
        self.target_cpa = num(self.summary.get("target_cpa_used")) or num(targets.get("target_cpa"))
        self.by_c: dict[str, pd.DataFrame] = {}
        self.acct = None
        if self.daily is not None:
            d = self.daily.copy()
            d["day"] = pd.to_datetime(d.date_start)
            d["campaign_id"] = d.campaign_id.astype(str)
            for c in ("spend", "purchases", "purchase_value"):
                d[c] = pd.to_numeric(d.get(c, 0), errors="coerce").fillna(0)
            month = d.day.dt.strftime("%Y-%m")
            d["gp"] = d.purchase_value * month.map(gp).fillna(self.gp_fallback) - d.spend
            self.by_c = {c: g.sort_values("day") for c, g in d.groupby("campaign_id")}
            self.acct = d.groupby("day")[["spend", "purchases", "purchase_value", "gp"]].sum().reset_index()
            if self.target_cpa is None and d.purchases.sum():
                self.target_cpa = d.purchase_value.sum() / d.purchases.sum() / (num(targets.get("target_roas")) or 3.0)
        if self.events is not None:
            e = self.events.copy()
            for col in EVENT_COLS:  # an older or thinner replay may lack some columns
                if col not in e:
                    e[col] = "" if col in ("action", "verdict", "actor", "campaign_name", "kill_rule_fired") else float("nan")
            e["campaign_id"] = e.campaign_id.astype(str)
            e["day"] = pd.to_datetime(e.day)
            self.events = e
        self.windows = []
        if self.calendar is not None:
            for r_ in self.calendar.itertuples():
                try:
                    self.windows.append((f"{r_.event} {r_.year}", pd.Timestamp(r_.start), pd.Timestamp(r_.end), getattr(r_, "type", "")))
                except (ValueError, TypeError):
                    continue
        # Campaign on/off events, to tell a real pause from an off-and-on toggle logged in the same minute.
        self.status: dict[str, pd.DataFrame] = {}
        log = _csv(r / "meta/activity_log.csv")
        if log is not None and {"event_type", "object_id", "datetime_ist", "old_value", "new_value"} <= set(log.columns):
            s = log[log.event_type == "Campaign status updated"].copy()
            s["seq"] = -s.index  # the export is newest first: a later row in the file happened earlier
            s["ts"] = pd.to_datetime(s.datetime_ist, errors="coerce")
            s["cid"] = s.object_id.astype(str).str.extract(r"(\d{6,})", expand=False)
            self.status = {c: g.sort_values(["ts", "seq"]) for c, g in s.dropna(subset=["ts", "cid"]).groupby("cid")}
        self.toggles = 0
        self.usual_actor = (self.events.actor.astype(str).mode().iloc[0] if self.events is not None and "actor" in self.events
                            and self.events.actor.notna().any() else None)

    def real_pause(self, cid: str, d) -> bool:
        """True if the campaign was switched off that day and stayed off for 24 hours. Without the activity log: no spend
        in the 2 to 4 days after. An off-and-on toggle (Meta logs these when a campaign is edited) is not a pause."""
        d = pd.Timestamp(d)
        g = self.status.get(str(cid))
        if g is not None:
            off = g[(g.ts.dt.normalize() == d) & (g.old_value == "Active") & g.new_value.isin(PAUSED)]
            for _, r in off.iterrows():
                later = (g.ts > r.ts) | ((g.ts == r.ts) & (g.seq > r.seq))
                if not len(g[later & (g.ts <= r.ts + pd.Timedelta(hours=24)) & (g.new_value == "Active")]):
                    return True
            if len(off):
                return False
        w = self.win(cid, d + pd.Timedelta(days=2), d + pd.Timedelta(days=4))
        return not (w["spend"] or 0) > 0

    def sale_note(self, d, name: str | None = None) -> str | None:
        """How a date sits against the sales calendar, in words (strictly inside, just before or just after a window)."""
        d = pd.Timestamp(d)
        for n, s, e, _ in self.windows:
            if s <= d <= e:
                return f"This was during {n} ({day(s)} to {day(e)} on your sales calendar)."
        for n, s, e, _ in self.windows:
            if e < d <= e + pd.Timedelta(days=3):
                return (f"This was {plural((d - e).days, 'day')} after {n} ended on your sales calendar ({day(s)} to {day(e)})"
                        + ("; the campaign name says it is a sale campaign, so check the calendar dates." if name and SALE_WORDS.search(str(name)) else "."))
            if s - pd.Timedelta(days=3) <= d < s:
                return f"This was {plural((s - d).days, 'day')} before {n} started ({day(s)} to {day(e)} on your sales calendar)."
        if name and SALE_WORDS.search(str(name)):
            return "The campaign name says it is a sale campaign, but no sale is on your calendar for these dates."
        return None

    def _need(self, p: Path, what: str) -> pd.DataFrame | None:
        df = _csv(p)
        if df is None:
            self.missing.append(what)
        return df

    def win(self, cid: str | None, start, end) -> dict:
        """Spend, sales, value, gross profit and ROAS of one campaign (or the account, cid None) over [start, end]."""
        d = self.acct if cid is None else self.by_c.get(str(cid))
        if d is None:
            return {"spend": None, "purchases": None, "value": None, "gp": None, "roas": None, "days": 0}
        w = d[(d.day >= pd.Timestamp(start)) & (d.day <= pd.Timestamp(end))]
        s, v = float(w.spend.sum()), float(w.purchase_value.sum())
        return {"spend": s, "purchases": float(w.purchases.sum()), "value": v, "gp": float(w.gp.sum()),
                "roas": v / s if s > 0 else None, "days": int(w.day.nunique())}

    def sale_window(self, d) -> tuple | None:
        d = pd.Timestamp(d)
        for w in self.windows:
            if w[1] - pd.Timedelta(days=3) <= d <= w[2] + pd.Timedelta(days=3):
                return w
        return None

    def materiality(self) -> dict:
        if self.acct is not None and len(self.acct):
            last = self.acct[self.acct.day > self.acct.day.max() - pd.Timedelta(days=365)]
            span = max(1, (last.day.max() - last.day.min()).days + 1)
            per_day = float(last.spend.sum()) / span
            year = float(last.spend.sum())
            return {"per_day_spend": per_day, "days": span, "spend": year, "bar": year * MATERIAL_SHARE,
                    "basis": f"1% of your ad spend over the last {span} days of data ({inr(year, self.sym)}), about "
                             f"{year * MATERIAL_SHARE / per_day:.1f} average days of spend"}
        if self.events is not None and "pre_spend" in self.events:
            per_day = float(pd.to_numeric(self.events.pre_spend, errors="coerce").median() or 0) / 7
            if per_day > 0:
                return {"per_day_spend": per_day, "days": None, "spend": None, "bar": per_day * 3.65,
                        "basis": "about 3.65 days of a typical campaign's spend (no daily account data)"}
        return {"per_day_spend": None, "days": None, "spend": None, "bar": 10000.0, "basis": "a flat 10,000 (no spend data to size it)"}


# ------------------------------------------------------------------ evidence lines

def _at_sale_end(h: History, d) -> bool:
    sw = h.sale_window(d)
    return sw is not None and sw[2] - pd.Timedelta(days=1) <= pd.Timestamp(d) <= sw[2] + pd.Timedelta(days=3)


def wline(h: History, label: str, w: dict) -> str:
    if not w or w.get("spend") is None:
        return f"{label}: no daily data"
    if not w["spend"]:
        return f"{label}: no spend"
    return (f"{label}: spent {inr(w['spend'], h.sym)}, ROAS {roas(w['roas'])}, {plural(w['purchases'], 'sale')}, "
            f"gross profit after ads {inr(w['gp'], h.sym)}")


def before_after(h: History, cid: str, d0, d1=None) -> tuple[list[str], dict]:
    d0, d1 = pd.Timestamp(d0), pd.Timestamp(d1 if d1 is not None else d0)
    D = pd.Timedelta(days=1)
    b14, b7, a7 = h.win(cid, d0 - 14 * D, d0 - D), h.win(cid, d0 - 7 * D, d0 - D), h.win(cid, d1 + D, d1 + 7 * D)
    lines = [wline(h, "14 days before", b14), wline(h, "7 days before", b7), wline(h, "7 days after", a7)]
    return lines, {"before_14d": b14, "before_7d": b7, "after_7d": a7}


def plural(n, word: str) -> str:
    n = int(round(n or 0))
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def rel(d, start) -> str:
    n = (pd.Timestamp(d) - pd.Timestamp(start)).days
    return "on the first day" if n == 0 else (f"{plural(-n, 'day')} before the start" if n < 0 else f"day {n + 1} of the window")


def short(name: str, n: int = 70) -> str:
    name = str(name)
    return name if len(name) <= n else name[: n - 1] + "…"


# ------------------------------------------------------------------ the case builders

def _runs(ev: pd.DataFrame, action: str) -> list[pd.DataFrame]:
    out = []
    for _, g in ev[ev.action == action].sort_values("day").groupby("campaign_id"):
        cur = [g.iloc[0]]
        for _, r in list(g.iterrows())[1:]:
            if (r.day - cur[-1].day).days <= RAISE_GAP_DAYS:
                cur.append(r)
            else:
                out.append(pd.DataFrame(cur))
                cur = [r]
        out.append(pd.DataFrame(cur))
    return out


def _worked(r) -> bool:
    """A raise worked when the replay found the extra money paid for itself and gross profit did not fall the week after."""
    return str(r.verdict) == "paid" and (num(r.gp_change_7d) or 0) >= 0


def _step_words(h: History, r, action: str) -> str:
    mr, pre_s, post_s = num(r.marginal_roas), num(r.pre_spend), num(r.post_spend)
    out = (f"{day(r.day)}: budget {inr(r.old_budget, h.sym)} → {inr(r.new_budget, h.sym)} a day ({pct(r.change_pct)}). "
           f"Next 7 days: spent {inr(post_s, h.sym)}, ROAS {roas(r.post_roas)} "
           + (f"(7 days before: {inr(pre_s, h.sym)}, ROAS {roas(r.pre_roas)}); " if pre_s else "(no spend in the 7 days before); ")
           + f"gross profit {inr(r.gp_change_7d, h.sym)} vs the week before")
    if action == "scale_up" and pre_s and post_s is not None and post_s < pre_s:
        out += "; spend fell the week after, so the raise bought no extra sales"
    elif action == "scale_up":
        out += {"paid": f"; each extra {unit(h.sym)} of spend brought back {mr:.2f} in sales, so the extra money paid for itself" if mr is not None else "",
                "broke": "; ROAS fell and the extra money did not pay for itself",
                "held_but_unprofitable": "; ROAS held up but the extra money did not pay for itself"}.get(str(r.verdict), "")
    else:
        out += (f"; each {unit(h.sym)} you took out had been bringing back {mr:.2f}, above break-even ({roas(h.be)})"
                if str(r.verdict) == "cut_a_payer" and mr is not None else
                "; the money you took out had been earning below break-even" if str(r.verdict) == "right_cut" else "")
    acct = num(r.acct_roas_change)
    return out + (f". The whole account's ROAS moved {pct(100 * acct)} over the same days." if acct is not None else ".")


def budget_cases(h: History) -> list[dict]:
    if h.events is None:
        return []
    cases = []
    for action in ("scale_up", "cut"):
        for run in _runs(h.events, action):
            gps = [g for g in (num(x) for x in run.gp_change_7d) if g is not None]
            verdicts = list(run.verdict.astype(str))
            first, last = run.iloc[0], run.iloc[-1]
            if action == "scale_up":
                worked = [_worked(r) for _, r in run.iterrows()]
                if all(worked):
                    cat, stake = "raise_paid", max([g for g in gps if g > 0], default=0)
                    basis = "the largest rise in gross profit over the 7 days after a raise, vs the 7 days before"
                elif not any(worked):
                    cat, stake = "raise_broke", max([-g for g in gps if g < 0], default=0)
                    basis = "the largest fall in gross profit over the 7 days after a raise, vs the 7 days before"
                else:
                    cat = "raise_turned"
                    stake = max([abs(g) for g in gps], default=0)
                    basis = "the largest swing in gross profit over the 7 days after any one raise in the run"
            else:
                if "cut_a_payer" not in verdicts:
                    continue
                cat = "cut_a_payer"
                stake = max([-num(r.gp_change_7d) for _, r in run.iterrows()
                             if r.verdict == "cut_a_payer" and (num(r.gp_change_7d) or 0) < 0], default=0)
                basis = "the fall in gross profit over the 7 days after the cut, vs the 7 days before"
            if stake <= 0:
                continue
            cid, name = first.campaign_id, first.campaign_name
            steps = [_step_words(h, r, action) for _, r in run.iterrows()]
            step_facts = [{"day": str(r.day.date()), "old_budget": num(r.old_budget), "new_budget": num(r.new_budget),
                           "change_pct": num(r.change_pct), "pre7_spend": num(r.pre_spend), "pre7_roas": num(r.pre_roas),
                           "post7_spend": num(r.post_spend), "post7_roas": num(r.post_roas), "marginal_roas": num(r.marginal_roas),
                           "gp_change_7d": num(r.gp_change_7d), "replay_verdict": str(r.verdict),
                           "worked": _worked(r) if action == "scale_up" else None} for _, r in run.iterrows()]
            lines, win = before_after(h, cid, first.day, last.day)
            sw = h.sale_window(first.day)
            note = h.sale_note(first.day, name)
            who = {str(a) for a in run.actor if str(a) not in ("nan", "")}
            n = len(run)
            verb = "raise" if action == "scale_up" else "cut"
            title = {"raise_paid": f"{'Raises' if n > 1 else 'A raise'} that paid", "raise_broke": f"{'Raises' if n > 1 else 'A raise'} that lost money",
                     "raise_turned": "Raises that paid at first, then stopped paying",
                     "cut_a_payer": "A cut that took money from a campaign still earning"}[cat]
            why = {"raise_paid": "Gross profit rose after the raise; the agent should learn what you saw before it.",
                   "raise_broke": "Gross profit fell after the raise; what you expected and what was missing is the lesson.",
                   "raise_turned": "The first raises paid and later ones did not; where you saw (or missed) the turn is the lesson.",
                   "cut_a_payer": "The money you removed was still earning above break-even."}[cat]
            cases.append({
                "category": cat, "title": f"{title}: “{short(name)}”", "campaign": name, "campaign_id": cid,
                "date": str(first.day.date()), "date_to": str(last.day.date()) if n > 1 else None,
                "change": f"{n} {verb}s, {day(first.day)} to {day(last.day)}: {inr(first.old_budget, h.sym)} → {inr(last.new_budget, h.sym)} a day"
                if n > 1 else f"budget {inr(first.old_budget, h.sym)} → {inr(first.new_budget, h.sym)} a day ({pct(first.change_pct)})",
                "rupees": round(stake), "rupees_basis": basis, "why_interesting": why,
                "evidence": lines[:2] + steps + ([lines[2].replace("7 days after", "7 days after the last change")] if n > 1 else [])
                + ([note] if note else []) + ([f"Made by {', '.join(sorted(who))}."] if who - {h.usual_actor} else []),
                "facts": {"steps": step_facts, **win, "sale_window": sw[0] if sw else None}, "sale": sw[0] if sw else None})
    return cases


def pause_cases(h: History) -> tuple[list[dict], list[dict]]:
    """Paused winners (outside sale ends) as cases; pauses at a sale's end are returned separately for the sale case."""
    if h.events is None:
        return [], []
    cases, sale_end = [], []
    p = h.events[(h.events.action == "pause") & (h.events.verdict == "paused_a_winner")]
    launches = h.events[h.events.action == "launch"].set_index("campaign_id")
    for _, r in p.iterrows():
        pre14_gp = num(r.pre14_gp)
        if pre14_gp is None or pre14_gp <= 0:
            continue
        if not h.real_pause(r.campaign_id, r.day):
            h.toggles += 1  # switched off and straight back on: not a pause
            continue
        stake = pre14_gp / 2
        sw = h.sale_window(r.day)
        at_end = _at_sale_end(h, r.day)
        lines, win = before_after(h, r.campaign_id, r.day)
        lines = lines[:2]
        later = None
        d = h.by_c.get(r.campaign_id)
        if d is not None:
            after = d[(d.day > r.day + pd.Timedelta(days=1)) & (d.spend > 0)]
            later = str(after.day.min().date()) if len(after) else None
        lines.append(f"It spent again later, from {day(later)}." if later else "It did not spend again after the pause.")
        if r.campaign_id in launches.index:
            ln = launches.loc[[r.campaign_id]].iloc[0]
            lines.append(f"Launched {day(ln.day)}; over its life it spent {inr(ln.lifetime_spend, h.sym)} at ROAS "
                         f"{roas(ln.lifetime_roas)}, gross profit after ads {inr(ln.lifetime_gp, h.sym)}.")
        note = h.sale_note(r.day, r.campaign_name)
        if note:
            lines.append(note)
        c = {"category": "paused_winner", "title": f"A pause while still above break-even: “{short(r.campaign_name)}”",
             "campaign": r.campaign_name, "campaign_id": r.campaign_id, "date": str(r.day.date()), "change": "paused",
             "rupees": round(stake), "rupees_basis": "a week of the gross profit it was making in the 14 days before the pause",
             "why_interesting": f"Its last 14 days were at ROAS {roas(r.pre14_roas)}, above break-even ({roas(h.be)}), so the numbers "
                                "alone do not explain the pause; your reason is the lesson.",
             "evidence": lines, "facts": {**win, "pre14_roas": num(r.pre14_roas), "pre14_spend": num(r.pre14_spend),
                                          "pre14_gp": pre14_gp, "spent_again_from": later, "sale_window": sw[0] if sw else None},
             "sale": sw[0] if sw else None}
        (sale_end if at_end else cases).append(c)
    return cases, sale_end


def loser_cases(h: History, median_late: float | None) -> list[dict]:
    """Slow kills and launches that never paid, one case per campaign."""
    if h.events is None:
        return []
    E = h.events
    by_name: dict[str, dict] = {}
    late_bar = max(7.0, median_late or 0)
    for _, r in E[(E.action == "pause") & E.days_late.notna()].iterrows():
        lost = num(r.gp_lost_while_late)
        if (num(r.days_late) or 0) >= late_bar and lost is not None and lost < 0 and h.real_pause(r.campaign_id, r.day):
            by_name.setdefault(r.campaign_name, {})["late"] = r
    if h.slow is not None:
        for r in h.slow.itertuples():
            by_name.setdefault(r.campaign, {})["slow"] = r
    floor = 3 * (h.target_cpa or 0)
    for _, r in E[(E.action == "launch") & (E.verdict == "never_paid")].iterrows():
        if (num(r.lifetime_spend) or 0) >= floor:
            by_name.setdefault(r.campaign_name, {})["launch"] = r
    launches = {r.campaign_name: r for _, r in E[E.action == "launch"].iterrows()}
    cases = []
    for name, parts in by_name.items():
        late, slow = parts.get("late"), parts.get("slow")
        ln = parts["launch"] if parts.get("launch") is not None else launches.get(name)
        stakes = [(-num(late.gp_lost_while_late), "gross profit lost between the day the switch-off rule fired and the pause")
                  if late is not None else (0, ""),
                  (num(slow.gp_saved_if_cut) or 0, "gross profit it lost after its second losing month in a row")
                  if slow is not None else (0, ""),
                  (-(num(ln.lifetime_gp) or 0), "gross profit it lost over its whole life")
                  if parts.get("launch") is not None else (0, "")]
        stake, basis = max(stakes, key=lambda x: x[0])
        if stake <= 0:
            continue
        lines = []
        if ln is not None:
            lines.append(f"Launched {day(ln.day)}. First 14 days: spent {inr(ln.first14_spend, h.sym)} at ROAS {roas(ln.first14_roas)}, "
                         f"gross profit {inr(ln.first14_gp, h.sym)}.")
            lines.append(f"Over its life: spent {inr(ln.lifetime_spend, h.sym)} at ROAS {roas(ln.lifetime_roas)}, gross profit after ads "
                         f"{inr(ln.lifetime_gp, h.sym)}.")
        if slow is not None:
            lines.append(f"It lost money in {slow.losing_months} months; after its second losing month in a row it ran {slow.months_after_cut_point} "
                         f"more months and spent {inr(slow.spend_after_cut_point, h.sym)}.")
        if late is not None:
            lines.append(f"The agent's switch-off point (spend at least {h_kill(h)} with 7-day ROAS under {roas(h.be * kill_share(h))}) "
                         f"came on {day(late.kill_rule_fired)}; it was paused on {day(late.day)}, {num(late.days_late):.0f} days later, "
                         f"losing {inr(-num(late.gp_lost_while_late), h.sym)} of gross profit in between.")
        cid = (late.campaign_id if late is not None else ln.campaign_id if ln is not None else None)
        cat = "slow_kill" if (late is not None or slow is not None) else "launch_never_paid"
        d0 = (late.day if late is not None else ln.day if ln is not None else None)
        cases.append({"category": cat, "title": (f"A loser left running: “{short(name)}”" if cat == "slow_kill"
                                                 else f"A launch that never paid back: “{short(name)}”"),
                      "campaign": name, "campaign_id": cid, "date": str(pd.Timestamp(d0).date()) if d0 is not None else None,
                      "change": "paused late" if late is not None else ("kept running while losing" if slow is not None else "launched"),
                      "rupees": round(stake), "rupees_basis": basis,
                      "why_interesting": ("It kept spending after the numbers said stop; what kept it running is the lesson."
                                          if cat == "slow_kill" else "It never made its money back; what you expected at launch is the lesson."),
                      "evidence": lines,
                      "facts": {"days_late": num(late.days_late) if late is not None else None,
                                "kill_rule_fired": str(late.kill_rule_fired) if late is not None else None,
                                "gp_lost_while_late": num(late.gp_lost_while_late) if late is not None else None,
                                "losing_months": int(slow.losing_months) if slow is not None else None,
                                "gp_saved_if_cut": num(slow.gp_saved_if_cut) if slow is not None else None,
                                "lifetime_spend": num(ln.lifetime_spend) if ln is not None else None,
                                "lifetime_gp": num(ln.lifetime_gp) if ln is not None else None}, "sale": None})
    return cases


def h_kill(h: History) -> str:
    m = Tuning(h.root).get("decisions.kill_floor_cpa_multiple")
    return f"{m}× your target cost per sale ({inr((h.target_cpa or 0) * m, h.sym)})" if h.target_cpa else f"{m}× your target cost per sale"


def kill_share(h: History) -> float:
    return float(Tuning(h.root).get("decisions.kill_roas_share_of_breakeven"))


def slow_starter_cases(h: History) -> list[dict]:
    if h.events is None:
        return []
    L = h.events[(h.events.action == "launch") & (h.events.verdict == "paid_back")]
    cases = []
    for _, r in L.iterrows():
        f14, life = num(r.first14_roas), num(r.lifetime_gp)
        if f14 is None or life is None or f14 >= h.be or life <= 0 or (num(r.lifetime_spend) or 0) < 2 * (num(r.first14_spend) or 0):
            continue
        cases.append({"category": "slow_starter", "title": f"A slow start you kept, and it paid: “{short(r.campaign_name)}”",
                      "campaign": r.campaign_name, "campaign_id": r.campaign_id, "date": str(r.day.date()), "change": "launched and kept",
                      "rupees": round(life), "rupees_basis": "gross profit after ads over its whole life",
                      "why_interesting": f"Its first 14 days were below break-even (ROAS {roas(f14)} vs {roas(h.be)}), yet it paid back; "
                                         "what told you to wait is the lesson.",
                      "evidence": [f"Launched {day(r.day)}. First 14 days: spent {inr(r.first14_spend, h.sym)} at ROAS {roas(f14)}, gross profit "
                                   f"{inr(r.first14_gp, h.sym)}.",
                                   f"Over its life: spent {inr(r.lifetime_spend, h.sym)} at ROAS {roas(r.lifetime_roas)}, gross profit after ads "
                                   f"{inr(life, h.sym)}."],
                      "facts": {"first14_roas": f14, "first14_spend": num(r.first14_spend), "lifetime_spend": num(r.lifetime_spend),
                                "lifetime_gp": life}, "sale": None})
    return cases


def sale_cases(h: History, sale_end: list[dict]) -> list[dict]:
    if not h.windows or h.acct is None:
        return []
    lo, hi = h.acct.day.min(), h.acct.day.max()
    D = pd.Timedelta(days=1)
    cases = []
    for name, s, e, kind in h.windows:
        if s < lo + 14 * D or e > hi:
            continue
        n = (e - s).days + 1
        dur, bef, aft = h.win(None, s, e), h.win(None, s - 14 * D, s - D), h.win(None, e + D, e + 14 * D)
        if not dur["spend"]:
            continue
        normal_gp = (bef["gp"] or 0) / 14 * n
        lines = [f"Your sales calendar: {day(s)} to {day(e)} ({n} days).",
                 f"14 days before: {inr(bef['spend'] / 14, h.sym)} a day, ROAS {roas(bef['roas'])}, {plural(bef['purchases'], 'sale')}.",
                 f"During: {inr(dur['spend'] / n, h.sym)} a day, ROAS {roas(dur['roas'])}, {plural(dur['purchases'], 'sale')}, gross profit after ads "
                 f"{inr(dur['gp'], h.sym)} (at the 14-days-before pace it would have been {inr(normal_gp, h.sym)}).",
                 f"14 days after: {inr(aft['spend'] / 14, h.sym)} a day, ROAS {roas(aft['roas'])}, {plural(aft['purchases'], 'sale')}."]
        ends = [c for c in sale_end if c.get("sale") == name]
        if h.events is not None:
            E = h.events[(h.events.day >= s - 10 * D) & (h.events.day <= e + 5 * D)]
            la = E[E.action == "launch"].sort_values("day")
            if len(la):
                lines.append(f"Launches: {len(la)}, the first on {day(la.day.iloc[0])} ({rel(la.day.iloc[0], s)}).")
            up = E[E.action == "scale_up"].sort_values("day")
            if len(up):
                lines.append(f"Budget raises: {len(up)} (median {pct(up.change_pct.median())}), the first on {day(up.day.iloc[0])} "
                             f"({rel(up.day.iloc[0], s)}), the last on {day(up.day.iloc[-1])}; "
                             f"{sum(_worked(r) for _, r in up.iterrows())} paid for themselves without gross profit falling.")
            cu = E[E.action == "cut"]
            if len(cu):
                lines.append(f"Budget cuts: {len(cu)}, the first on {day(cu.day.min())}.")
            pa = E[(E.action == "pause") & (E.verdict != "idle_already")]
            pa = pa[[h.real_pause(c, d) for c, d in zip(pa.campaign_id, pa.day)]]
            if len(pa):
                lines.append(f"Pauses: {len(pa)}, {(pa.verdict == 'paused_a_winner').sum()} of them while the campaign's last 14 days were "
                             f"above break-even.")
        for c in ends[:4]:
            f = c["facts"]
            lines.append(f"Paused at the end: “{short(c['campaign'])}” on {day(c['date'])}, last 14 days ROAS {roas(f['pre14_roas'])} on "
                         f"{inr(f['pre14_spend'], h.sym)}" + (f"; it spent again from {day(f['spent_again_from'])}" if f.get("spent_again_from") else "") + ".")
        if len(ends) > 4:
            lines.append(f"…and {len(ends) - 4} more paused at the end while above break-even.")
        swing = abs((dur["gp"] or 0) - normal_gp)
        end_gp = sum(c["rupees"] for c in ends)
        stake, basis = max((swing, "gross profit during the window vs the same days at the pace of the 14 days before"),
                           (end_gp, "a week of gross profit from the campaigns paused at the end while still above break-even"))
        cases.append({"category": "sale", "title": f"How you ran {name}", "campaign": None, "campaign_id": None,
                      "date": str(s.date()), "date_to": str(e.date()), "change": "",
                      "rupees": round(stake), "rupees_basis": basis,
                      "why_interesting": "Sale ramps are where the money is made or lost fastest; how you time the ramp and the "
                                         "switch-off is a procedure the agent can copy.",
                      "evidence": lines, "facts": {"before_14d": bef, "during": dur, "after_14d": aft, "normal_gp": normal_gp,
                                                   "paused_at_end": [c["campaign"] for c in ends]},
                      "sale": name, "ended_winners": len(ends)})
    return cases


def habit_cases(h: History) -> list[dict]:
    if h.events is None:
        return []
    E, t = h.events, Tuning(h.root)
    cases = []
    su = E[E.action == "scale_up"].copy()
    lim = t.get("decisions.max_scale_pct_48h")
    if len(su) >= 5:
        big, small = su[su.change_pct > lim], su[su.change_pct <= lim]
        gp_big = float(pd.to_numeric(big.gp_change_7d, errors="coerce").sum())
        lines = [f"{len(su)} budget raises from {day(su.day.min())} to {day(su.day.max())}; your median raise was {pct(su.change_pct.median())} "
                 f"in one go (middle half: {pct(su.change_pct.quantile(.25))} to {pct(su.change_pct.quantile(.75))}).",
                 f"{len(big)} raises ({100 * len(big) / len(su):.0f}%) were bigger than the agent's limit of {lim}% in 48 hours.",
                 f"Raises above the limit paid for themselves {(big.verdict == 'paid').sum()} of {len(big)} times; total gross profit change "
                 f"in the week after: {inr(gp_big, h.sym)}.",
                 f"Raises at or under the limit paid {(small.verdict == 'paid').sum()} of {len(small)} times; total "
                 f"{inr(pd.to_numeric(small.gp_change_7d, errors='coerce').sum(), h.sym)}."]
        cases.append(_habit("raise_size", "How big you raise budgets", abs(gp_big),
                            "the total change in gross profit in the week after raises bigger than the agent's limit", lines,
                            {"n": len(su), "median_pct": float(su.change_pct.median()), "above_limit": len(big), "limit": lim,
                             "above_paid": int((big.verdict == "paid").sum()), "under_paid": int((small.verdict == "paid").sum()),
                             "under": len(small)}, "decisions.max_scale_pct_48h", t))
    late = E[(E.action == "pause") & E.days_late.notna()]
    late = late[[h.real_pause(c, d) for c, d in zip(late.campaign_id, late.day)]]
    if len(late) >= 3:
        lost = -float(pd.to_numeric(late.gp_lost_while_late, errors="coerce").clip(upper=0).sum())
        lines = [f"{len(late)} times a campaign hit the agent's switch-off point (spend at least {h_kill(h)} with 7-day ROAS under "
                 f"{roas(h.be * kill_share(h))}) before you paused it.",
                 f"You paused a median of {late.days_late.median():.0f} days later (middle half {late.days_late.quantile(.25):.0f} to "
                 f"{late.days_late.quantile(.75):.0f} days; longest {late.days_late.max():.0f}).",
                 f"Gross profit lost in those days, all cases: {inr(lost, h.sym)}."]
        cases.append(_habit("pause_lag", "How long you wait before switching off a loser", lost,
                            "gross profit lost between the switch-off point and your pause, across all such pauses", lines,
                            {"n": len(late), "median_days_late": float(late.days_late.median()), "gp_lost": lost},
                            "decisions.kill_floor_cpa_multiple", t))
    pa = E[(E.action == "pause") & (E.verdict != "idle_already") & E.pre14_roas.notna()]
    pa = pa[[not _at_sale_end(h, d) and h.real_pause(c, d) for c, d in zip(pa.campaign_id, pa.day)]]
    if len(pa) >= 5:
        win = pa[pa.verdict == "paused_a_winner"]
        g = float(pd.to_numeric(win.pre14_gp, errors="coerce").clip(lower=0).sum()) / 2
        lines = [f"{len(pa)} pauses of campaigns that were still spending (pauses at the end of a sale, and off-and-on toggles, left "
                 f"out). The median campaign "
                 f"you paused had ROAS "
                 f"{roas(pa.pre14_roas.median())} in its last 14 days (break-even is {roas(h.be)}).",
                 f"{len(win)} of them ({100 * len(win) / len(pa):.0f}%) were above break-even when you paused them.",
                 f"A week of the gross profit those were making adds up to {inr(g, h.sym)}."]
        cases.append(_habit("pause_roas", "What you look at when you pause", g,
                            "a week of gross profit from every campaign paused while above break-even", lines,
                            {"n": len(pa), "median_pre14_roas": float(pa.pre14_roas.median()), "winners": len(win)}, None, t))
    bud = E[E.action.isin(["scale_up", "cut"])].sort_values("day")
    gaps = bud.groupby("campaign_id").day.diff().dt.days.dropna()
    if len(gaps) >= 5:
        lines = [f"When you changed a campaign's budget, you changed the same campaign again a median of {gaps.median():.0f} days later "
                 f"(middle half {gaps.quantile(.25):.0f} to {gaps.quantile(.75):.0f} days; {len(gaps)} follow-up changes).",
                 f"{(gaps <= 2).sum()} follow-ups came within 2 days."]
        cases.append(_habit("judge_window", "How long you wait to judge a budget change", None, "", lines,
                            {"median_gap_days": float(gaps.median()), "n": int(len(gaps))}, "decisions.replay_window_days", t))
    return cases


def _habit(cat, title, stake, basis, lines, facts, knob, t) -> dict:
    return {"category": cat, "title": title, "campaign": None, "campaign_id": None, "date": None, "change": "your usual way",
            "rupees": round(stake) if stake else None, "rupees_basis": basis,
            "why_interesting": "A habit across many calls is judgement the agent should either copy or check with you.",
            "evidence": lines, "facts": facts, "knob": knob,
            "knob_now": {"value": t.get(knob), "set_by": t.source(knob)} if knob else None, "sale": None}


def contrast_cases(h: History) -> list[dict]:
    if h.events is None:
        return []
    E = h.events
    ups = E[(E.action == "scale_up")].dropna(subset=["pre_roas", "pre_spend"])
    pas = E[(E.action == "pause") & (E.verdict != "idle_already")].dropna(subset=["pre_roas", "pre_spend"])
    pas = pas[[h.real_pause(c, d) for c, d in zip(pas.campaign_id, pas.day)]]
    floor = h.target_cpa or 1000
    pairs = []
    for _, u in ups.iterrows():
        if u.pre_spend < floor or u.pre_roas <= 0:
            continue
        near = pas[(abs((pas.day - u.day).dt.days) <= CONTRAST_DAYS) & (pas.campaign_id != u.campaign_id) & (pas.pre_spend >= floor)]
        for _, p in near.iterrows():
            if p.pre_roas <= 0 or not (0.85 <= p.pre_roas / u.pre_roas <= 1.18) or not (0.5 <= p.pre_spend / u.pre_spend <= 2):
                continue
            if _at_sale_end(h, p.day) or SALE_WORDS.search(str(p.campaign_name)):
                continue  # a sale campaign's pause may just be the sale ending: not a like-for-like call
            stake = abs(num(u.gp_change_7d) or 0) + max(num(p.pre14_gp) or 0, 0) / 2
            pairs.append((stake, u, p))
    used, cases = set(), []
    for stake, u, p in sorted(pairs, key=lambda x: -x[0]):
        if u.campaign_id in used or p.campaign_id in used or stake <= 0:
            continue
        used |= {u.campaign_id, p.campaign_id}
        cases.append({"category": "contrast", "title": "Two campaigns that looked alike: you raised one and paused the other",
                      "campaign": f"{u.campaign_name} | {p.campaign_name}", "campaign_id": f"{u.campaign_id}|{p.campaign_id}",
                      "date": str(min(u.day, p.day).date()), "change": "raise vs pause",
                      "rupees": round(stake), "rupees_basis": "the raise's 7-day gross-profit change plus a week of the paused one's gross profit",
                      "why_interesting": "Same numbers, opposite calls: what told them apart is judgement the numbers do not hold.",
                      "evidence": [f"Raised: “{u.campaign_name}” on {day(u.day)} ({pct(u.change_pct)}, {inr(u.old_budget, h.sym)} → "
                                   f"{inr(u.new_budget, h.sym)} a day). 7 days before: spent {inr(u.pre_spend, h.sym)}, ROAS {roas(u.pre_roas)}. "
                                   f"7 days after: ROAS {roas(u.post_roas)}, gross profit {inr(u.gp_change_7d, h.sym)} vs the week before.",
                                   f"Paused: “{p.campaign_name}” on {day(p.day)}. 7 days before: spent {inr(p.pre_spend, h.sym)}, ROAS "
                                   f"{roas(p.pre_roas)}; 14 days before: ROAS {roas(p.pre14_roas)}, gross profit {inr(p.pre14_gp, h.sym)}."],
                      "facts": {"raised": {"campaign": u.campaign_name, "day": str(u.day.date()), "pre7_spend": num(u.pre_spend),
                                           "pre7_roas": num(u.pre_roas), "post7_roas": num(u.post_roas), "gp_change_7d": num(u.gp_change_7d)},
                                "paused": {"campaign": p.campaign_name, "day": str(p.day.date()), "pre7_spend": num(p.pre_spend),
                                           "pre7_roas": num(p.pre_roas), "pre14_roas": num(p.pre14_roas), "pre14_gp": num(p.pre14_gp)}},
                      "sale": None})
    return cases


def number_cases(h: History, covered: set[str]) -> list[dict]:
    t = Tuning(h.root)
    cases = []
    for r in t.table():
        if r["knob"] not in OWNER_KNOBS or r["knob"] in covered or r["set_by"] != "pack default":
            continue
        cases.append({"category": "number", "title": f"Your number for {KNOB_WORDS[r['knob']]}", "campaign": None, "campaign_id": None,
                      "date": None, "change": "pack default", "rupees": None, "rupees_basis": "",
                      "why_interesting": "The agent still uses its starting value here; nobody has set one for your brand.",
                      "evidence": [f"The agent uses {knob_value(r['knob'], r['value'], h.sym)} today, the starting value it ships with. "
                                   f"Why: {KNOB_WHY.get(r['knob'], r['why'])}"],
                      "facts": {"value": r["value"], "default": r["default"]}, "knob": r["knob"],
                      "knob_now": {"value": r["value"], "set_by": r["set_by"]}, "sale": None})
    return cases


# ------------------------------------------------------------------ pick and rank

STORY = {"raise_broke", "raise_turned", "raise_paid", "cut_a_payer", "paused_winner", "slow_kill", "launch_never_paid"}


def _span(c: dict) -> tuple[pd.Timestamp, pd.Timestamp]:
    a = pd.Timestamp(c["date"])
    return a, pd.Timestamp(c.get("date_to") or c["date"])


def merge_stories(cases: list[dict]) -> list[dict]:
    """Calls on one campaign within MERGE_DAYS of each other (a cut, then a pause) become one case: asked once, ranked by the larger."""
    out, by_c = [], {}
    for c in cases:
        if c["category"] in STORY and c.get("campaign_id") and c.get("date"):
            by_c.setdefault(c["campaign_id"], []).append(c)
        else:
            out.append(c)
    for group in by_c.values():
        group.sort(key=lambda c: _span(c)[0])
        cur = [group[0]]
        for c in group[1:]:
            if (_span(c)[0] - _span(cur[0])[1]).days <= MERGE_DAYS and len(cur) < 3:
                cur.append(c)
            else:
                out.append(_merge(cur))
                cur = [c]
        out.append(_merge(cur))
    return out


def _merge(cur: list[dict]) -> dict:
    if len(cur) == 1:
        return cur[0]
    main = max(cur, key=lambda c: c["rupees"] or 0)
    rest = [c for c in cur if c is not main]
    first, last = min(_span(c)[0] for c in cur), max(_span(c)[1] for c in cur)
    m = {**main, "date": str(first.date()), "date_to": str(last.date()) if last > first else None, "merged": rest,
         "change": "; then ".join(f"{c['change']} ({day(c['date'])})" for c in sorted(cur, key=lambda c: _span(c)[0]))}
    ev = []
    for c in sorted(cur, key=lambda c: _span(c)[0]):
        label = {"cut_a_payer": "The cut", "paused_winner": "The pause", "slow_kill": "Running at a loss",
                 "launch_never_paid": "The launch"}.get(c["category"], "The raise" if "date_to" not in c or not c.get("date_to") else "The raises")
        ev.append(f"{label} on {day(c['date'])}:")
        ev += ["    " + line for line in c["evidence"]]
    m["evidence"] = ev
    m["why_interesting"] = main["why_interesting"] + " It is one story: " + m["change"] + "."
    return m


def pick(brand_root, min_rupees: float | None = None) -> dict:
    h = History(Path(brand_root))
    mat = h.materiality()
    bar = float(min_rupees) if min_rupees is not None else float(round(mat["bar"], -3) or 1000)
    median_late = None
    if h.events is not None and "days_late" in h.events:
        m = pd.to_numeric(h.events.days_late, errors="coerce").median()
        median_late = None if pd.isna(m) else float(m)
    paused, sale_end = pause_cases(h)
    habits = habit_cases(h)
    allc = (budget_cases(h) + paused + loser_cases(h, median_late) + slow_starter_cases(h) + sale_cases(h, sale_end)
            + habits + contrast_cases(h))
    allc = merge_stories(allc)
    covered = {c.get("knob") for c in habits if c.get("knob")}
    if any(c["category"] == "pause_lag" for c in habits):
        covered.add("decisions.kill_roas_share_of_breakeven")
    numbers = number_cases(h, covered)
    ranked = sorted([c for c in allc if c["rupees"] is not None], key=lambda c: -c["rupees"])
    keep = [c for c in ranked if c["rupees"] >= bar]
    below = [c for c in ranked if c["rupees"] < bar]
    unranked = [c for c in allc if c["rupees"] is None] + numbers
    cases = keep + unranked
    width = max(2, len(str(len(cases))))
    for i, c in enumerate(cases, 1):
        c["id"] = f"C{i:0{width}d}"
        c["rank"] = i
    return {"cases": cases, "min_rupees": bar,
            "materiality": {"bar": bar, "default_basis": mat["basis"], "per_day_spend": round(mat["per_day_spend"] or 0),
                            "set_by": "you (--min-rupees)" if min_rupees is not None else "default"},
            "left_out": {"n": len(below), "rupees": round(sum(c["rupees"] for c in below)),
                         "by_category": dict(pd.Series([c["category"] for c in below]).value_counts()) if below else {}},
            "basis": {"breakeven_roas": round(h.be, 2), "target_cpa": round(h.target_cpa) if h.target_cpa else None,
                      "gross_profit": "Meta's claimed sales value x each month's gross-profit ratio, minus ad spend"
                                      + (" (ratio assumed: no margins found)" if h.gp_assumed else ""),
                      "currency": h.currency, "data_to": str(h.acct.day.max().date()) if h.acct is not None else None},
            "missing": h.missing, "sym": h.sym}


# ------------------------------------------------------------------ template questions (critical decision method)

BECOMES = {"case_label": "a note on this past call: what was right or wrong, and what to do next time",
           "rule": "a rule the agent follows", "threshold": "a number the agent uses",
           "procedure": "a step-by-step way of working the agent copies", "fact": "a fact about your business the agent keeps",
           "correction": "a correction the agent is tested on", "preference": "how the agent's answers are judged"}


def _q(ask: str, becomes: str, knob: str | None = None) -> dict:
    return {"ask": ask, "becomes": becomes, "knob": knob}


def template_questions(c: dict, sym: str = "₹", be: float | None = None) -> list[dict]:
    qs = _template(c, sym, be)
    others = c.get("merged") or []
    if others:  # a cut, then a pause: one question about how the calls hang together
        words = {"cut_a_payer": "cut its budget", "paused_winner": "paused it", "raise_broke": "raised it", "raise_paid": "raised it",
                 "raise_turned": "raised it", "slow_kill": "kept it running", "launch_never_paid": "launched it"}
        what = "; ".join(f"{words.get(o['category'], 'changed it')} on {day(o['date'])}" for o in others)
        qs.append(_q(f"You also {what}. Was that one decision carried out in steps, or did something change in between? What?",
                     "case_label"))
    return qs


def _template(c: dict, sym: str = "₹", be: float | None = None) -> list[dict]:
    cat, f, d = c["category"], c.get("facts") or {}, (day(c["date"]) if c.get("date") else "")
    steps = f.get("steps") or []
    s0 = steps[0] if steps else {}
    if cat == "raise_broke":
        worst = min(steps, key=lambda x: x.get("gp_change_7d") or 0) if steps else {}
        when = f" after the {day(worst['day'])} raise" if len(steps) > 1 and worst.get("day") else " after"
        return [_q(f"On {d} you raised it {pct(s0.get('change_pct'))}. What did you see in the account that day that made you raise it, "
                   "and what did you expect the next week to look like?", "case_label"),
                _q(f"In the week{when}, ROAS was {roas(worst.get('post7_roas'))} and gross profit moved {inr(worst.get('gp_change_7d'), sym)}. "
                   "Looking back, what would have told you to hold, and what number would have made you wait?", "rule")]
    if cat == "raise_turned":
        bad_i = next((i for i, x in enumerate(steps) if not x.get("worked")), 0)
        good = [x for x in steps[:bad_i] if x.get("worked")]
        t1 = day(good[-1]["day"]) if good else d
        t2 = day(steps[bad_i]["day"]) if steps else d
        lead = (f"Your raises up to {t1} paid for themselves; the one on {t2} did not." if good else
                f"Your raise on {t2} did not pay, but later ones did.")
        return [_q(f"{lead} What were you watching while you kept raising, "
                   "and what told you (or should have told you) that it had stopped working?", "case_label"),
                _q("Next time a campaign is taking extra money well, how far and how fast would you push it, and what is your sign to stop?",
                   "rule")]
    if cat == "raise_paid":
        return [_q(f"On {d} you raised it {pct(s0.get('change_pct'))} and the extra money paid for itself. What told you it could take more?",
                   "case_label"),
                _q("What do you check before a raise like this, and when would you not do it even if ROAS looks good?", "rule")]
    if cat == "cut_a_payer":
        mr = s0.get("marginal_roas")
        return [_q(f"On {d} you cut its budget{f', but the money you removed had been bringing back {mr:.2f} per {unit(sym)}' if mr else ''} "
                   f"(break-even is {roas(be)}). What made you cut it?", "case_label"),
                _q("Was something going on that the ad numbers do not show, such as stock, cash, a sale ending or moving money to another "
                   "campaign? Tell the agent what it was.", "fact")]
    if cat == "paused_winner":
        return [_q(f"On {d} you paused it while its last 14 days were at ROAS {roas(f.get('pre14_roas'))} on {inr(f.get('pre14_spend'), sym)}. "
                   "What made you switch it off?", "case_label"),
                _q("If there was a reason outside the ad account (stock, a new version of the ad, a price change), what was it? If not, "
                   "what would make you pause a campaign that is still above break-even?", "rule")]
    if cat == "slow_kill":
        lead = (f"The agent's switch-off point came on {day(f['kill_rule_fired'])} and you paused it {f['days_late']:.0f} days later."
                if f.get("days_late") else f"It lost money in {f.get('losing_months')} months.")
        return [_q(f"{lead} What kept it running? What were you hoping to see?", "case_label"),
                _q("What is your own rule for when a campaign is done: how much spend, how many days, and below what ROAS?", "threshold",
                   "decisions.kill_floor_cpa_multiple")]
    if cat == "launch_never_paid":
        return [_q(f"What did you expect from it when you launched it on {d}, and when did you know it would not work?", "case_label"),
                _q(f"How much would you let a new campaign like this spend before you call it, in {unit(sym)}s or in sales?", "threshold",
                   "decisions.kill_floor_cpa_multiple")]
    if cat == "slow_starter":
        return [_q(f"Its first 14 days were below break-even (ROAS {roas(f.get('first14_roas'))}), but you kept it and it paid back. "
                   "What told you to wait?", "case_label"),
                _q("How do you tell a slow starter from a dud in its first two weeks?", "rule")]
    if cat == "sale":
        qs = [_q(f"Walk me through how you ran the ads for {c['sale']}: when you started putting in more money, how far you pushed, what you "
                 "watched each day, and when you pulled back.", "procedure")]
        if c.get("ended_winners"):
            qs.append(_q(f"You switched off {c['ended_winners']} campaign(s) at the end while they were still above break-even. Do you always "
                         "stop sale campaigns when the sale ends, or what decides it?", "rule"))
        else:
            event = re.sub(r" \d{4}$", "", c["sale"])
            qs.append(_q(f"What would you do differently next {event}?", "case_label"))
        return qs
    if cat == "raise_size":
        return [_q(f"Your usual raise is {pct(f.get('median_pct'))} in one go; the agent's limit is {f.get('limit')}% in 48 hours. What is your "
                   "own rule for how much to raise at once, and when do you go bigger?", "threshold", "decisions.max_scale_pct_48h"),
                _q("After a big raise, what do you look at in the first two or three days to decide whether to keep it?", "procedure")]
    if cat == "pause_lag":
        return [_q(f"You usually paused a losing campaign about {f.get('median_days_late', 0):.0f} days after the agent would have. What do you "
                   "wait to see before you switch off a loser, and how much would you let it spend first?", "threshold",
                   "decisions.kill_floor_cpa_multiple"),
                _q(f"The agent switches off when 7-day ROAS falls under half of break-even ({roas((be or 0) / 2)}). Is that the right line for "
                   "you, or what ROAS do you use?", "threshold", "decisions.kill_roas_share_of_breakeven")]
    if cat == "pause_roas":
        return [_q(f"{f.get('winners')} of the campaigns you paused were still above break-even. Besides ROAS, what do you look at when you "
                   "decide to pause (frequency, the ad getting tired, stock, a newer version)?", "rule")]
    if cat == "judge_window":
        return [_q(f"You usually touch a campaign's budget again about {f.get('median_gap_days', 0):.0f} days after the last change. How many "
                   "days do you wait before you judge whether a budget change worked?", "threshold", "decisions.replay_window_days")]
    if cat == "contrast":
        return [_q("In the week before, these two campaigns had similar spend and ROAS, yet you raised one and paused the other. What told "
                   "them apart?", "rule"),
                _q("Knowing what happened next, which of the two calls would you make again, and why?", "case_label")]
    if cat == "number":
        return [_q(f"The agent uses {knob_value(c.get('knob'), f.get('value'), sym)} for {KNOB_WORDS.get(c.get('knob'), c.get('knob'))}. "
                   "What number would you use for your brand, and why?", "threshold", c.get("knob"))]
    return [_q("What did you see, what did you expect, and what would you do now?", "case_label")]
