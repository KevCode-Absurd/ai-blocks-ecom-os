"""Levers: the action plan for one campaign (PRD-buyer-desk.md 5.3). 5 to 10 proposed changes, each one row the buyer
can edit, tick and apply in one click. Numbers come from code; nothing here calls Meta.

    for_campaign(root, campaign_id)   {"campaign", "goal", "levers", "as_of", "mode", "window_days", "muted"}
    apply(root, body, by)             {"campaign_id", "mode", "dry_run", "results": [{id, ok, ticket_id, ticket_ids, status, message}]}
    skip(root, body, by)              {"campaign_id", "skipped": [{id, ok, muted_days, message}]}

    GET  /api/desk/levers?id=<campaign id>
    POST /api/desk/levers/apply {campaign_id, levers: [{id, kind, target_id, level, proposed}], skipped: [{id, reason?}]}
    POST /api/desk/levers/skip  {campaign_id, levers: [{id, reason?, reason_kind?}]}   (or {campaign_id, id, reason?})

Where levers come from, deterministically:
  1. findings  insights.analyse(root, campaign) findings that carry a lever (placements to exclude, ad sets and ads to
               pause, paused winners to restart, ad set budgets, tests). Strong and likely first, then early ones.
  2. rules     the agent's own pause and scale rules (manager.recommendations(): the daily run's verdicts) for the
               campaign, its ad sets and its ads. (There is no per-ad fatigue verdict in the rules yet.)
  3. the step  one budget step (goal floors.max_budget_step_pct, never above 20%) up when the goal metric beat its
               target over the rule's window and in both of its halves, with ROAS at or above floors.min_roas; or one
               step down when ROAS over the window is under floors.min_roas. Campaigns with fewer spending days than half
               the window are learning, and get no step. On an ABO campaign the step runs per live ad set, and money
               moves (shift_budget) from the worst ad set under the floor to the best one above target.
One lever per target and kind (a test or a placement per idea). A pause wins over a budget change on the same target;
an ad pause is dropped when its ad set's pause covers the same money. Never a raise while ROAS is under the floor.
Ranked by the size of the effect for the goal, then confidence; at most 10.

Effects (effect_week_inr, an estimate in the goal's unit a week, like insights.py): a pause moves the weekly spend to the
campaign's (or account's) rate at half the gap; a budget step is the weekly change in spend times half of today's return
(gross profit after ads for POAS: (POAS - 1); revenue for ROAS); a test or placement keeps the finding's estimate.
Confidence follows insights.CONFIDENCE_RULE. default_on: strong or likely, within the floors, applicable today, and not
covered by a campaign pause that is on by default.

The owner's no. Skipping a lever (with or without a reason) goes to memory through manager.reject (an episode, a fact
when there are words, and manager_rejects.jsonl), and the same lever is not proposed for 14 days. A lever from the pause
or scale rule is muted under the rule's own verdict, so the Ads Manager stops showing it too.

Catalogue stock (core/engine/catalog_stock.py). On a live catalogue campaign, "Hide N sold-out products in the catalogue
(₹X/week of spend)" and "Show N products again: back in stock" come first, from the products that campaign showed in the
last 7 days; applying one is one catalog_stock ticket (ads_catalog_update_product in batches of 25, read back after).

Applying. Every lever is checked again (the floors, the step, the editor's bounds) and goes through controls.create, the
only path to Meta: budget -> action budget, pause/restart, exclude_placement -> action placements on the campaign (one
ticket per live ad set), shift_budget -> two budget changes (down, then up), test -> experiments.create_from_lever when
that module has it, else a line in outputs/desk/test_ideas.jsonl. Dry run (mode read) writes the plan and sends nothing.
Every apply is a line in outputs/desk/lever_log.jsonl with check_after 7 days later (the Experiments screen reads it).
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from core.console import api, controls, goal_prefs, insights, manager
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import currency as _cur

MAX_LEVERS = 10
CHECK_AFTER_DAYS = 7
HALF = insights.CONSERVATIVE          # share of a gap (or of a return) counted, as in insights.py
DEFAULT_WINDOW = 14                   # the pause rule's window when the rules give none
KINDS = ("budget", "pause", "restart", "exclude_placement", "shift_budget", "test", "catalog_hide", "catalog_show")
CONF_RANK = insights.CONF_RANK
LEVEL_WORD = {"campaign": "campaign", "adset": "ad set", "ad": "ad", "account": "account"}
# Meta's placement breakdown (publisher_platform, platform_position) -> the targeting position controls/deploy write
POSITION = {
    "facebook": {"feed": "feed", "facebook_profile_feed": "profile_feed", "marketplace": "marketplace", "video_feeds": "video_feeds",
                 "right_hand_column": "right_hand_column", "facebook_stories": "story", "facebook_reels": "facebook_reels",
                 "facebook_reels_overlay": "facebook_reels_overlay", "instream_video": "instream_video", "search": "search",
                 "facebook_notification": "notification"},
    "instagram": {"feed": "stream", "instagram_profile_feed": "profile_feed", "instagram_explore": "explore",
                  "instagram_explore_grid_home": "explore_home", "instagram_stories": "story", "instagram_reels": "reels",
                  "instagram_profile_reels": "profile_reels", "instagram_search": "ig_search"},
    "audience_network": {"an_classic": "classic", "classic": "classic", "rewarded_video": "rewarded_video"},
    "messenger": {"messenger_inbox": "messenger_home", "messenger_stories": "story", "sponsored_messages": "sponsored_messages"},
    "threads": {"threads_feed": "threads_stream"},
}
NOT_PULLED = "Not in the last full Meta pull yet. Refresh the data, then apply."

_f, _r, _x, _inr, _mtxt = insights._f, insights._r, insights._x, insights._inr, insights._mtxt


# ------------------------------------------------------------------ paths and small helpers

def _desk(root: Path) -> Path:
    return Path(root) / "outputs" / "desk"


def log_path(root: Path) -> Path:
    return _desk(root) / "lever_log.jsonl"


def ideas_path(root: Path) -> Path:
    return _desk(root) / "test_ideas.jsonl"


def _append(p: Path, row: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


def lever_id(cid: str, kind: str, level: str, target_id: str, key=None) -> str:
    raw = "|".join(str(x) for x in (cid, kind, level, target_id, json.dumps(key, sort_keys=True, default=str) if key is not None else ""))
    return "lv_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def to_target(value: str) -> str | None:
    """"instagram:instagram_stories" (the placement breakdown) -> "instagram:story" (what controls and deploy write)."""
    pf, _, pos = str(value or "").partition(":")
    if pos in ("", "*"):
        return f"{pf}:*" if pf in POSITION else None
    t = POSITION.get(pf, {}).get(pos)
    return f"{pf}:{t}" if t else None


def _round_to(v: float, cur: float) -> float:
    """A new budget in whole hundreds, rounded toward today's budget so a step never grows past its cap."""
    if v >= cur:
        return float(max(math.floor(v / 100) * 100, cur + 1 if v > cur else cur))
    return float(min(math.ceil(v / 100) * 100, cur))


def _conf(spend: float, purchases: float, gap, acct_cpa) -> str:
    """insights.CONFIDENCE_RULE on one entity: a loser's purchase count is at least what its spend would have bought."""
    if gap is None:
        return "early"
    p_eff = purchases if gap >= 0 or not acct_cpa else max(purchases, spend / acct_cpa)
    floor = 3 * acct_cpa if acct_cpa else float("inf")
    if p_eff >= 30 and spend >= floor and abs(gap) >= 0.20:
        return "strong"
    if p_eff >= 10 and abs(gap) >= 0.15:
        return "likely"
    return "early"


def _val(s: dict, metric: str):
    return insights._val(s, metric)


def _gap(v, b, metric: str):
    if b in (None, 0):
        return None
    if metric == "cpa":
        return -1.0 if v is None else (b - v) / b
    return ((v or 0) - b) / b


def _move_effect(weekly: float, v, b, metric: str):
    """Money moved off a worse entity at its baseline's rate, half of the gap (insights.py's rule for bad slices)."""
    if b is None or weekly < 1:
        return None
    if metric == "cpa":
        return weekly * (1 - (b / v if v else 0)) * HALF
    return weekly * (b - (v or 0)) * HALF


def _step_effect(delta_week: float, s: dict, metric: str):
    """A budget change: the weekly spend it adds (or takes away) times half of today's return, in the goal's unit."""
    sp = s.get("spend") or 0
    if not sp or metric == "cpa":
        return None
    if metric == "poas":
        if s.get("gross_profit") is None:
            return None
        return delta_week * (s["gross_profit"] / sp - 1) * HALF
    return delta_week * (s.get("purchase_value") or 0) / sp * HALF


def _metric_word(metric: str) -> str:
    return {"poas": "POAS", "roas": "ROAS", "cpa": "cost per purchase"}[metric]


# ------------------------------------------------------------------ the campaign's numbers over the rule's window

def _stats(root: Path, cid: str, window: int, money: bool) -> dict:
    """Per entity of the campaign (campaign, ad sets, ads) over the rule's window and its two halves, plus who belongs
    to it (120 days of rows), the live status and the account's cost per purchase."""
    con = api._ro(root)
    try:
        last = insights._last_date(con)
        if last is None:
            raise ValueError("no Meta days in the warehouse yet")
        frm = insights._day(last, -(window - 1))
        mid = insights._day(last, -(window // 2) + 1)
        sql = ("SELECT CAST(date AS VARCHAR) date, level, CAST(entity_id AS VARCHAR) eid, entity_name AS ename, "
               "CAST(adset_id AS VARCHAR) adset_id, attribution_setting, CAST(spend AS DOUBLE) spend, "
               "CAST(purchases AS DOUBLE) purchases, CAST(purchase_value AS DOUBLE) purchase_value "
               "FROM main.meta_daily_insights WHERE level IN ('campaign', 'adset', 'ad') AND date BETWEEN ? AND ? AND "
               "(CAST(campaign_id AS VARCHAR) = ? OR (level = 'campaign' AND CAST(entity_id AS VARCHAR) = ?))")
        df = insights._q(con, sql, [insights._day(last, -119), last, cid, cid])
        ratio, win = api._gp_ratio(con, frm, last) if money else (pd.Series(dtype=float), None)
        st = insights._status(root, con)
        a = con.execute("SELECT CAST(sum(spend) AS DOUBLE), CAST(sum(purchases) AS DOUBLE) FROM main.meta_daily_insights "
                        "WHERE level='account' AND date BETWEEN ? AND ?", [insights._day(last, -89), last]).fetchone()
    finally:
        con.close()
    acct_cpa = _f(a[0]) / _f(a[1]) if a and _f(a[1]) else None
    out = {"last": last, "frm": frm, "mid": mid, "window": window, "acct_cpa": acct_cpa, "status": st, "has_gp": win is not None,
           "ents": {}, "acct": None}
    if df.empty:
        return out
    for k in ("spend", "purchases", "purchase_value"):
        df[k] = pd.to_numeric(df[k], errors="coerce").fillna(0.0)
    if df["attribution_setting"].nunique() > 1:
        df = manager._one_setting(df, ["level", "eid"])
    names = df.sort_values("date").groupby(["level", "eid"])["ename"].last().to_dict()
    parent = df[df.level == "ad"].groupby("eid")["adset_id"].last().to_dict()
    w = df[df["date"] >= frm].copy()
    if win is not None and not w.empty:
        w = api._with_gp(w, ratio, win)
    else:
        w["gross_profit"] = float("nan")
    for (lv, eid), g in df.groupby(["level", "eid"]):
        x = w[(w.level == lv) & (w.eid == eid)]
        s = _sum(x)
        s["first_half"] = _sum(x[x["date"] < mid])
        s["second_half"] = _sum(x[x["date"] >= mid])
        s["days_spent"] = int((x.groupby("date")["spend"].sum() > 0).sum()) if not x.empty else 0
        s["name"] = names.get((lv, eid)) or eid
        s["adset_id"] = parent.get(eid) if lv == "ad" else None
        out["ents"][(lv, eid)] = s
    return out


def _sum(x: pd.DataFrame) -> dict:
    s = {k: float(x[k].sum()) if not x.empty else 0.0 for k in ("spend", "purchases", "purchase_value")}
    gp = x["gross_profit"].sum(min_count=1) if not x.empty and "gross_profit" in x else None
    s["gross_profit"] = None if gp is None or gp != gp else float(gp)
    return s


def _account_base(root: Path, frm: str, to: str, money: bool) -> dict:
    con = api._ro(root)
    try:
        x = insights._q(con, "SELECT CAST(date AS VARCHAR) date, attribution_setting, CAST(spend AS DOUBLE) spend, "
                             "CAST(purchases AS DOUBLE) purchases, CAST(purchase_value AS DOUBLE) purchase_value "
                             "FROM main.meta_daily_insights WHERE level='account' AND date BETWEEN ? AND ?", [frm, to])
        ratio, win = api._gp_ratio(con, frm, to) if money else (pd.Series(dtype=float), None)
    finally:
        con.close()
    if x.empty:
        return _sum(x)
    if x["attribution_setting"].nunique() > 1:
        x["level"], x["eid"] = "account", "act"
        x = manager._one_setting(x, ["level", "eid"])
    if win is not None:
        x = api._with_gp(x, ratio, win)
    else:
        x["gross_profit"] = float("nan")
    return _sum(x)


# ------------------------------------------------------------------ building the levers

class _B:
    """The context one build shares."""


def _new(b: _B, kind: str, level: str, target_id: str, target_name: str, *, current=None, proposed=None, editable=None,
         effect=None, confidence="early", why="", rule="", key=None, **extra) -> dict:
    lv = {"id": lever_id(b.cid, kind, level, target_id, key), "kind": kind, "level": level, "target_id": str(target_id),
          "target_name": str(target_name or target_id), "current": current, "proposed": proposed,
          "editable": editable or {"type": "none"}, "effect_week_inr": _r(effect, 0) if effect is not None else None,
          "confidence": confidence, "why": why, "rule": rule, "default_on": False}
    lv.update(extra)
    return lv


def _budget_edit(cur: float, step: float, raise_ok: bool) -> dict:
    lo = _round_to(cur * (1 - step), cur)
    hi = _round_to(cur * (1 + step), cur) if raise_ok else cur
    return {"type": "money", "min": _r(lo, 0), "max": _r(hi, 0), "step": 100}


def _budget_lever(b: _B, level: str, eid: str, name: str, cur: float, new: float, s: dict, why: str, rule: str, conf: str,
                  effect=None) -> dict:
    roas = (s.get("purchase_value") or 0) / s["spend"] if s.get("spend") else None
    raise_ok = b.min_roas is None or (roas is not None and roas >= b.min_roas)
    if effect is None:
        effect = _step_effect((new - cur) * 7, s, b.metric)
    return _new(b, "budget", level, eid, name, current=_r(cur, 0), proposed=_r(new, 0), editable=_budget_edit(cur, b.step, raise_ok),
                effect=effect, confidence=conf, why=why, rule=rule, verb="Raise budget" if new > cur else "Cut budget",
                _roas=roas, _raise_ok=raise_ok)


def _pause_lever(b: _B, level: str, eid: str, name: str, why: str, rule: str, conf: str, effect, kind="pause", **extra) -> dict:
    cur, prop = ("on", "paused") if kind == "pause" else ("paused", "on")
    verb = ("Pause " if kind == "pause" else "Restart ") + LEVEL_WORD[level]
    return _new(b, kind, level, eid, name, current=cur, proposed=prop, effect=effect, confidence=conf, why=why, rule=rule, verb=verb,
                **extra)


def _stop(b: _B, s: dict, share: float = 1.0) -> tuple:
    """Money that stops (a campaign paused or cut, an ad set with its own budget paused): nothing moves elsewhere, so the
    goal loses what that spend earned. Returns (goal effect, profit after ads a week); + is better."""
    weekly = (s.get("spend") or 0) / b.window * 7 * share
    if weekly < 1:
        return None, None
    sp = s["spend"]
    roas = (s.get("purchase_value") or 0) / sp
    poas = s["gross_profit"] / sp if s.get("gross_profit") is not None else None
    profit = weekly * (1 - poas) if poas is not None else None
    if b.metric == "poas":
        goal = profit
    elif b.metric == "cpa":
        goal = weekly                      # ad spend saved
    else:
        goal = -weekly * roas              # revenue lost
    return goal, profit


def _stops(b: _B, level: str, eid: str) -> bool:
    """Pausing it stops the money (a campaign, or an ad set with its own budget); else the budget flows to its siblings."""
    return level == "campaign" or (level == "adset" and ("adset", eid) in b.budgets)


def _floor_broken(b: _B, s: dict) -> str | None:
    """The floor this spend breaks, in words, or None."""
    if not s or not s.get("spend"):
        return None
    roas = (s.get("purchase_value") or 0) / s["spend"]
    if b.min_roas is not None and roas < b.min_roas:
        return f"under the {_x(b.min_roas)}× ROAS floor"
    loss = b.max_daily_loss
    if loss is not None and s.get("gross_profit") is not None:
        day = (s["spend"] - s["gross_profit"]) / b.window
        if day > loss:
            return f"losing {_inr(day)} a day, over the {_inr(loss)} limit"
    return None


def _from_rules(b: _B) -> list[dict]:
    out = []
    for key, rec in b.recs.items():
        if not isinstance(key, tuple):
            continue        # "_basis"
        lv, eid = key
        if lv not in ("campaign", "adset", "ad") or (lv, eid) not in b.members:
            continue
        s = b.st["ents"].get((lv, eid)) or {"spend": 0.0, "purchases": 0.0, "purchase_value": 0.0, "gross_profit": None}
        name = s.get("name") or eid
        base = b.camp_s if lv != "campaign" else b.acct_s
        v, bv = _val(s, b.metric), _val(base, b.metric)
        gap = _gap(v, bv, b.metric)
        weekly = (s.get("spend") or 0) / b.window * 7
        if rec.get("verdict") == "pause":
            bar = rec.get("pause_bar")
            rw = rec.get("roas_window")
            g2 = ((rw - bar) / bar) if rw is not None and bar else gap
            conf = _conf(s.get("spend") or _f(rec.get("spend_window")), s.get("purchases") or 0, g2, b.st["acct_cpa"])
            roas_txt = f"ROAS {_x(rw)}× in the last {b.window} days on {_inr(s.get('spend') or rec.get('spend_window'))}" \
                if rw is not None else "The pause rule fired"
            if _stops(b, lv, eid):
                broken = _floor_broken(b, s)
                if not broken:
                    continue        # pausing a whole campaign (or a budgeted ad set) only to hold a floor
                eff, profit = _stop(b, s)
                out.append(_pause_lever(b, lv, eid, name, f"{roas_txt}, {broken}", "rule:pause", conf, eff, _verdict="pause",
                                        _guard=True, protects=broken, profit_week_inr=_r(profit, 0) if profit is not None else None))
                continue
            why = f"{roas_txt}, under the {_x(bar)}× pause bar" if rw is not None and bar else roas_txt
            out.append(_pause_lever(b, lv, eid, name, why, "rule:pause", conf, _move_effect(weekly, v, bv, b.metric),
                                    _verdict="pause"))
        elif rec.get("verdict") == "scale" and lv != "ad":
            cur = b.budgets.get((lv, eid))
            if not cur:
                continue
            new = _round_to(cur * (1 + b.step), cur)
            conf = _conf(s.get("spend") or 0, s.get("purchases") or 0, gap if gap is not None else 0.2, b.st["acct_cpa"])
            why = f"The scale rule: {_mtxt(v, b.metric)} for {b.window} days; raise {b.step * 100:g}%"
            out.append({**_budget_lever(b, lv, eid, name, cur, new, s, why, "rule:scale", conf), "_verdict": "scale"})
    return out


def _from_step(b: _B) -> list[dict]:
    """One budget step on the campaign (CBO) or on each live ad set with its own budget (ABO), and the ABO shift."""
    targets = []
    if b.budgets.get(("campaign", b.cid)):
        targets.append(("campaign", b.cid))
    else:
        targets += [k for k in b.budgets if k[0] == "adset" and k in b.members]
    tgt = b.target
    out, judged = [], []
    for lv, eid in targets:
        s = b.st["ents"].get((lv, eid))
        if not s or not s.get("spend"):
            continue
        cur = b.budgets[(lv, eid)]
        name = s.get("name") or eid
        if s["days_spent"] < max(2, b.window // 2):
            continue    # learning: too few spending days to judge a step
        roas = s["purchase_value"] / s["spend"]
        v = _val(s, b.metric)
        halves = [_val(s[h], b.metric) for h in ("first_half", "second_half")]
        beats = lambda x: x is not None and tgt is not None and (x <= tgt if b.metric == "cpa" else x >= tgt)
        judged.append((lv, eid, name, cur, s, roas))
        if b.min_roas is not None and roas < b.min_roas:
            new = _round_to(cur * (1 - b.step), cur)
            gap = (roas - b.min_roas) / b.min_roas
            conf = _conf(s["spend"], s["purchases"], gap, b.st["acct_cpa"])
            broken = _floor_broken(b, s)
            why = f"ROAS {_x(roas)}× in the last {b.window} days, {broken}"
            eff, profit = _stop(b, s, (cur - new) / cur)
            out.append({**_budget_lever(b, lv, eid, name, cur, new, s, why, "rule:floor", conf, effect=eff), "_guard": lv == "campaign",
                        "protects": broken, "profit_week_inr": _r(profit, 0) if profit is not None else None})
        elif beats(v) and all(beats(x) for x in halves):
            new = _round_to(cur * (1 + b.step), cur)
            gap = _gap(v, tgt, b.metric)
            conf = _conf(s["spend"], s["purchases"], gap, b.st["acct_cpa"])
            why = (f"{_mtxt(v, b.metric)} for {b.window} days, past the {_mtxt(tgt, b.metric)} target in both weeks; "
                   f"raise {b.step * 100:g}%")
            out.append(_budget_lever(b, lv, eid, name, cur, new, s, why, "rule:step", conf))
    # ABO: move one step of the worst ad set's budget to the best one
    sets = [j for j in judged if j[0] == "adset"]
    if len(sets) >= 2 and b.min_roas is not None:
        worst = min(sets, key=lambda j: j[5])
        best = max(sets, key=lambda j: j[5])
        if worst is not best and worst[5] < b.min_roas <= best[5]:
            amt = _round_to(worst[3] * b.step, 0) if worst[3] * b.step >= 100 else round(worst[3] * b.step)
            delta = (best[5] - worst[5]) * amt * 7 * HALF if b.metric != "poas" else None
            if b.metric == "poas":
                pw, pb = _val(worst[4], "poas"), _val(best[4], "poas")
                delta = (pb - pw) * amt * 7 * HALF if pw is not None and pb is not None else None
            gap = (best[5] - worst[5]) / worst[5] if worst[5] else 1.0
            conf = min(_conf(worst[4]["spend"], worst[4]["purchases"], -abs(gap), b.st["acct_cpa"]),
                       _conf(best[4]["spend"], best[4]["purchases"], abs(gap), b.st["acct_cpa"]), key=lambda c: -CONF_RANK[c])
            out.append(_new(b, "shift_budget", "adset", best[1], best[2], current=_r(amt, 0), proposed=_r(amt, 0),
                            editable={"type": "money", "min": 100 if amt >= 100 else 1, "max": _r(_round_to(worst[3] * b.step, 0), 0) or _r(amt, 0), "step": 100},
                            effect=delta, confidence=conf, key=worst[1], verb="Move budget",
                            why=f"{_x(worst[5])}× ROAS on {worst[2]} vs {_x(best[5])}× on {best[2]}",
                            rule="rule:shift", from_id=worst[1], from_name=worst[2], from_budget=_r(worst[3], 0),
                            to_budget=_r(best[3], 0)))
    return out


def _from_findings(b: _B) -> list[dict]:
    out, seen = [], set()
    for a, early in ((b.a, False), (b.a_early, True)):
        for sec in a["sections"]:
            # Account-wide structure comparisons (e.g. "Campaigns with 1 ad set", CBO vs ABO) are account-level
            # insights, not levers inside an individual running campaign.
            if sec["id"] == "structure" or sec.get("basis") == "account":
                continue
            for f in sec["findings"]:
                lv = f.get("lever")
                if not lv or f["id"] in seen or lv.get("kind") not in KINDS:
                    continue
                seen.add(f["id"])
                x = _finding_lever(b, f, lv)
                if x:
                    out.append(x)
    return out


def _finding_lever(b: _B, f: dict, lv: dict) -> dict | None:
    kind, conf, eff = lv["kind"], f["confidence"], f.get("effect_week_inr")
    rule = f"finding:{f['id']}"
    why = lv.get("why") or f.get("text") or ""
    tid = str(lv.get("id") or b.cid)
    level = lv.get("level") or "campaign"
    if kind == "exclude_placement":
        t = to_target(lv.get("value"))
        if not t:
            return None     # a placement controls cannot exclude (WhatsApp, business discovery): stays a finding
        return _new(b, kind, "campaign", b.cid, lv.get("name") or t, current="on", proposed="excluded", effect=eff, confidence=conf,
                    why=why, rule=rule, key=lv.get("value"), value=lv.get("value"), placement=t, verb="Exclude placement")
    if kind == "test":
        return _new(b, kind, "campaign", b.cid, lv.get("name") or "Test", current=None, proposed=lv.get("value"), effect=eff,
                    confidence=conf, why=why, rule=rule, key=lv.get("value"), value=lv.get("value"), section=f["id"].split(":")[0],
                    verb="Test idea")
    if kind in ("pause", "restart"):
        if level not in ("campaign", "adset", "ad"):
            return None
        extra = {}
        if kind == "pause" and _stops(b, level, tid):     # its money stops instead of moving to its siblings
            s = b.st["ents"].get((level, tid)) or {}
            eff, profit = _stop(b, s)
            extra = {"profit_week_inr": _r(profit, 0) if profit is not None else None}
            if level == "campaign":
                broken = _floor_broken(b, s)
                if not broken:
                    return None
                extra.update(_guard=True, protects=broken)
        return _pause_lever(b, level, tid, lv.get("name") or tid, why, rule, conf, eff, kind=kind, **extra)
    if kind == "budget":
        if tid == b.cid:
            level = "campaign"
        cur = b.budgets.get((level, tid))
        if not cur or not lv.get("value"):
            return None
        s = b.st["ents"].get((level, tid)) or b.camp_s
        new = min(_f(lv["value"]), _round_to(cur * (1 + b.step), cur)) if _f(lv["value"]) > cur else max(_f(lv["value"]), _round_to(cur * (1 - b.step), cur))
        return _budget_lever(b, level, tid, lv.get("name") or tid, cur, new, s, why, rule, conf,
                             effect=eff if eff is not None else None)
    return None


def _budgets(b: _B) -> dict:
    """Daily budgets now: the live status file (fresh from Meta) over the structure tables."""
    st = b.st["status"]
    out = {}
    camp = st["camps"].get(b.cid) or {}
    if _f(camp.get("daily_budget")) > 0:
        out[("campaign", b.cid)] = _f(camp["daily_budget"])
    elif b.camp and _f(b.camp.get("daily_budget")) > 0 and b.camp.get("budget_level") != "ABO":
        out[("campaign", b.cid)] = _f(b.camp["daily_budget"])
    for sid, a in st["adsets"].items():
        if str(a.get("campaign_id")) == b.cid and _f(a.get("daily_budget")) > 0:
            out[("adset", sid)] = _f(a["daily_budget"])
    return out


def _pulled(b: _B) -> dict:
    """Ids controls can change: the ones in the structure tables (controls reads the entity from there)."""
    s = b.st["status"]["structure"]
    ids = lambda df: set(df["id"].astype(str)) if not df.empty and "id" in df else set()
    live_sets = set()
    if not s["adsets"].empty and "campaign_id" in s["adsets"]:
        a = s["adsets"]
        live_sets = set(a[(a["campaign_id"].astype(str) == b.cid) & (a["eff"].astype(str) == "ACTIVE")]["id"].astype(str))
    return {"campaign": ids(s["campaigns"]), "adset": ids(s["adsets"]), "ad": ids(s["ads"]), "live_sets": live_sets}


def _live_now(b: _B, level: str, eid: str) -> bool | None:
    st = b.st["status"]
    pool = {"campaign": st["camps"], "adset": st["adsets"], "ad": st["ads"]}[level]
    if eid in pool:
        return True
    known = b.pulled.get(level, set())
    return False if eid in known or st["source"] == "meta_live" else None


def _finish(b: _B, cands: list[dict], include_muted: bool) -> tuple[list[dict], int]:
    # one per target and kind (a test or a placement per idea): keep the stronger, then the bigger effect
    best: dict = {}
    order = []
    for x in cands:
        k = (x["kind"], x["level"], x["target_id"], x["id"] if x["kind"] in ("test", "exclude_placement", "shift_budget") else "")
        old = best.get(k)
        if old is None:
            best[k] = x
            order.append(k)
            continue
        better = (CONF_RANK[x["confidence"]], -abs(x["effect_week_inr"] or 0)) < (CONF_RANK[old["confidence"]], -abs(old["effect_week_inr"] or 0))
        keep, drop = (x, old) if better else (old, x)
        keep = {**keep, "also": sorted({*(keep.get("also") or []), drop["rule"]})}
        if old.get("_verdict") or x.get("_verdict"):
            keep["_verdict"] = old.get("_verdict") or x.get("_verdict")
        best[k] = keep
    levers = [best[k] for k in order]
    # a pause wins over a budget change on the same target; nothing to pause or restart twice
    paused = {(x["level"], x["target_id"]) for x in levers if x["kind"] == "pause"}
    levers = [x for x in levers if not (x["kind"] == "budget" and (x["level"], x["target_id"]) in paused)]
    levers = [x for x in levers if not (x["kind"] == "pause" and _live_now(b, x["level"], x["target_id"]) is False)]
    levers = [x for x in levers if not (x["kind"] == "restart" and _live_now(b, x["level"], x["target_id"]) is True)]
    # an ad or ad set whose parent is paused by another lever with (nearly) the same money: one lever, not two
    drop = set()
    for x in levers:
        if x["kind"] != "pause" or x["level"] not in ("ad", "adset"):
            continue
        s = b.st["ents"].get((x["level"], x["target_id"])) or {}
        parents = [("campaign", b.cid)] + ([("adset", s.get("adset_id"))] if x["level"] == "ad" and s.get("adset_id") else [])
        for p in parents:
            ps = b.st["ents"].get(p) or {}
            if p in paused and _f(ps.get("spend")) and _f(s.get("spend")) >= 0.9 * _f(ps.get("spend")):
                drop.add(x["id"])
    levers = [x for x in levers if x["id"] not in drop]
    # the owner said no in the last 14 days
    muted = manager._muted(b.root)
    n_muted = 0
    keep = []
    for x in levers:
        lvl = x["level"] if x["level"] in manager.LEVELS else "campaign"
        tid = x["target_id"] if x["level"] in manager.LEVELS else b.cid
        m = (lvl, tid, f"lever:{x['id']}") in muted or (x.get("_verdict") and (lvl, tid, x["_verdict"]) in muted)
        if m:
            n_muted += 1
            if not include_muted:
                continue
            x = {**x, "muted": True}
        keep.append(x)
    levers = keep
    # can controls change it today?
    for x in levers:
        if x["kind"] == "test":
            continue
        if x["kind"] == "exclude_placement":
            if not b.pulled["live_sets"]:
                x["blocked"] = NOT_PULLED
        elif x["kind"] == "shift_budget":
            if x["target_id"] not in b.pulled["adset"] or x.get("from_id") not in b.pulled["adset"]:
                x["blocked"] = NOT_PULLED
        elif x["target_id"] not in b.pulled.get(x["level"], set()):
            x["blocked"] = NOT_PULLED
    # ranked by the effect for the goal, signed (+ is better), then confidence. At most one floor guard (a campaign-wide
    # pause or cut) per campaign; it is kept even past the cap, after the fixes inside the campaign
    guards = [x for x in levers if x.get("_guard")]
    guard = min(guards, key=lambda x: (0 if x["kind"] == "pause" else 1, CONF_RANK[x["confidence"]])) if guards else None
    levers = [x for x in levers if not x.get("_guard")]
    levers.sort(key=lambda x: (-(x["effect_week_inr"] or 0), CONF_RANK[x["confidence"]], KINDS.index(x["kind"])))
    levers = levers[:MAX_LEVERS - (1 if guard else 0)]
    for x in levers:
        within = not (x["kind"] == "budget" and x["proposed"] is not None and x["current"] is not None
                      and x["proposed"] > x["current"] and not x.get("_raise_ok", True))
        better = x["effect_week_inr"] is None or x["effect_week_inr"] >= 0
        x["default_on"] = bool(x["confidence"] in ("strong", "likely") and within and better and not x.get("blocked")
                               and not x.get("muted"))
    if guard:
        # it holds a floor at a cost to the goal: on by default only when no fix inside the campaign is on
        inside = any(x["default_on"] and x["kind"] != "test" for x in levers)
        guard["default_on"] = bool(guard["confidence"] in ("strong", "likely") and not inside and not guard.get("blocked")
                                   and not guard.get("muted"))
        levers.append(guard)
    camp_pause = guard if guard and guard["kind"] == "pause" else None
    if camp_pause:
        camp_pause["covers"] = [x["id"] for x in levers if x is not camp_pause and x["kind"] != "test"]
        if camp_pause["default_on"]:
            for x in levers:
                if x["id"] in camp_pause["covers"]:
                    x["default_on"] = False
    return levers, n_muted


def _build(root: Path, campaign_id: str, money: bool = True, include_muted: bool = False) -> dict:
    root = Path(root)
    cid = insights._scope_ok(campaign_id)
    if cid == "account":
        raise ValueError("give a campaign id")
    b = _B()
    b.root, b.cid, b.money = root, cid, money
    sets = insights.campaign_sets(root)
    b.camp, group = None, None
    for k in ("live", "not_delivering", "non_sales"):
        for x in sets[k]:
            if x["id"] == cid:
                b.camp, group = x, k
    b.a = insights.analyse(root, cid, money=money)
    b.a_early = insights.analyse(root, cid, include_early=True, money=money)
    g = goal_prefs.get(root)
    b.metric = b.a["metric"]
    b.step = min(_f(g["floors"].get("max_budget_step_pct") or goal_prefs.HARD_STEP_CEILING), goal_prefs.HARD_STEP_CEILING) / 100
    b.min_roas = g["floors"].get("min_roas")
    b.max_daily_loss = g["floors"].get("max_daily_loss")
    try:
        b.recs = manager.recommendations(root)
    except Exception:
        b.recs = {}
    basis = b.recs.get("_basis") or {}
    b.window = int(basis.get("window_days") or DEFAULT_WINDOW)
    b.st = _stats(root, cid, b.window, money)
    b.members = set(b.st["ents"])
    b.camp_s = b.st["ents"].get(("campaign", cid)) or _sum(pd.DataFrame())
    b.acct_s = _account_base(root, b.st["frm"], b.st["last"], money)
    if b.metric == "poas":
        b.target = 1.0          # gross profit covers the ad spend
    elif b.metric == "cpa":
        b.target = _f(basis.get("target_cpa")) or b.st["acct_cpa"]
    else:
        b.target = b.min_roas if b.min_roas is not None else basis.get("breakeven_roas")
    b.budgets = _budgets(b)
    b.pulled = _pulled(b)
    cands = _from_rules(b) + _from_step(b) + _from_findings(b)
    levers, n_muted = _finish(b, cands, include_muted)
    try:   # catalogue campaigns: hide what is sold out, show ours again (first: it is money on nothing to buy)
        from core.engine import catalog_stock
        levers = catalog_stock.levers_for(root, cid, lambda *k: lever_id(*k)) + levers
    except Exception:
        pass
    camp = {"id": cid, "name": (b.camp or {}).get("name") or b.a["scope_name"], "group": group,
            "budget_level": (b.camp or {}).get("budget_level"), "daily_budget": _r(b.budgets.get(("campaign", cid)), 0)}
    cfg = controls.config(root)
    goal = {"first": g["first"], "label": goal_prefs.LABELS[g["first"]], "mode_line": g["mode_line"], "metric": b.metric,
            "unit": b.a.get("effect_unit"), "target": _r(b.target, 0 if b.metric == "cpa" else 2),
            "floors": {"min_roas": b.min_roas, "max_budget_step_pct": _r(b.step * 100, 1)}}
    return {"campaign": camp, "goal": goal, "levers": levers, "as_of": b.st["last"], "window_days": b.window, "muted": n_muted,
            "mode": {"mode": cfg["mode"], "dry_run": cfg["dry_run"], "route": cfg["route"]}}


def _public(x: dict) -> dict:
    return {k: v for k, v in x.items() if not k.startswith("_")}


def for_campaign(root: Path, campaign_id: str, money: bool = True) -> dict:
    """5 to 10 levers for a campaign (fewer when the data does not support more), ranked, with defaults."""
    d = _build(root, campaign_id, money)
    d["levers"] = [_public(x) for x in d["levers"]]
    return d


# ------------------------------------------------------------------ apply and skip

def _money(v) -> float:
    try:
        f = float(str(v).replace(",", "").replace("₹", "").strip())
    except (TypeError, ValueError):
        raise ValueError("give the amount as a number, for example 15000") from None
    if f != f or f <= 0:
        raise ValueError("the amount must be more than 0")
    return round(f, 0)


def _ticket(t: dict) -> dict:
    return {"ticket_id": t.get("ticket_id"), "status": t.get("status"), "message": t.get("result") or ""}


def _create(root: Path, body: dict, by: str) -> list[dict]:
    t = controls.create(root, body, by)
    if t.get("status") == "fanned_out":
        return [_ticket(x) for x in t.get("tickets") or []]
    return [_ticket(t)]


def _test(root: Path, lv: dict, by: str) -> dict:
    try:
        from core.console import experiments
        r = experiments.create_from_lever(root, lv, by)
        return {"ticket_id": (r or {}).get("id"), "status": "test_draft", "message": "Saved as a draft test"}
    except (ImportError, AttributeError):
        pass
    _append(ideas_path(root), {"at": datetime.now().isoformat(timespec="seconds"), "by": by, "campaign_id": lv.get("campaign_id"),
                               "lever_id": lv["id"], "name": lv["target_name"], "value": lv.get("value"), "why": lv["why"],
                               "effect_week_inr": lv.get("effect_week_inr"), "confidence": lv["confidence"], "rule": lv["rule"]})
    return {"ticket_id": None, "status": "test_idea", "message": "Saved as a test idea"}


def _apply_one(root: Path, b: dict, lv: dict, item: dict, by: str) -> tuple[list[dict], object]:
    kind = lv["kind"]
    if lv.get("blocked"):
        raise ValueError(lv["blocked"])
    why = f"Lever: {lv['why']}"[:300]
    if kind == "test":
        return [_test(root, {**lv, "campaign_id": b["campaign"]["id"]}, by)], lv.get("proposed")
    if kind in ("catalog_hide", "catalog_show"):
        from core.engine import catalog_stock
        t = catalog_stock.apply(root, {"action": "hide" if kind == "catalog_hide" else "show", "campaign_id": b["campaign"]["id"],
                                       "retailer_ids": lv.get("retailer_ids"), "why": why}, by)
        return [_ticket(t)], lv["proposed"]
    if kind in ("pause", "restart"):
        return _create(root, {"level": lv["level"], "entity_id": lv["target_id"], "action": kind, "why": why}, by), lv["proposed"]
    if kind == "exclude_placement":
        t = lv.get("placement") or to_target(lv.get("value"))
        if not t:
            raise ValueError("that placement cannot be excluded from here")
        return _create(root, {"level": "campaign", "entity_id": b["campaign"]["id"], "action": "placements", "exclude": [t],
                              "why": why}, by), "excluded"
    ed = lv["editable"]
    new = _money(item.get("proposed") if item.get("proposed") not in (None, "") else lv["proposed"])
    if ed.get("min") is not None and new < ed["min"] - 0.5 or ed.get("max") is not None and new > ed["max"] + 0.5:
        step = b["goal"]["floors"]["max_budget_step_pct"]
        raise ValueError(f"{_cur.sym()}{new:,.0f} is outside {_cur.sym()}{ed['min']:,.0f} to {_cur.sym()}{ed['max']:,.0f} (one {step:g}% step)")
    if kind == "budget":
        cur = _f(lv["current"])
        if new > cur and not lv.get("_raise_ok", True):
            raise ValueError(f"ROAS {_x(lv.get('_roas') or 0)}× is under the {_x(b['goal']['floors']['min_roas'])}× floor: no raise")
        return _create(root, {"level": lv["level"], "entity_id": lv["target_id"], "action": "budget", "value": new, "why": why}, by), new
    if kind == "shift_budget":
        fb, tb = _f(lv.get("from_budget")), _f(lv.get("to_budget"))
        if not fb or not tb or new >= fb:
            raise ValueError("the move must leave the first ad set some budget")
        down = _create(root, {"level": "adset", "entity_id": lv["from_id"], "action": "budget", "value": fb - new, "why": why}, by)
        if any(x["status"] in ("failed", "not_sent") for x in down):
            return down, new
        up = _create(root, {"level": "adset", "entity_id": lv["target_id"], "action": "budget", "value": tb + new, "why": why}, by)
        return down + up, new
    raise ValueError(f"unknown lever kind {kind}")


BAD = ("failed", "not_sent")


def apply(root: Path, body: dict, by: str = "owner") -> dict:
    """Apply the ticked levers (each re-checked), and record the skipped ones that carry a reason."""
    root = Path(root)
    body = body or {}
    cid = insights._scope_ok(body.get("campaign_id"))
    if cid == "account":
        raise ValueError("give campaign_id")
    items = [x for x in body.get("levers") or [] if isinstance(x, dict)]
    skipped = [x for x in body.get("skipped") or [] if isinstance(x, dict)]
    if not items and not skipped:
        raise ValueError("give levers to apply")
    if len(items) > MAX_LEVERS:
        raise ValueError(f"at most {MAX_LEVERS} levers at once")
    b = _build(root, cid, include_muted=True)
    by_id = {x["id"]: x for x in b["levers"]}
    mode = b["mode"]
    now = datetime.now()
    results = []
    for it in items:
        lv = by_id.get(str(it.get("id") or ""))
        res = {"id": it.get("id"), "ok": False, "ticket_id": None, "ticket_ids": [], "status": "refused", "message": ""}
        if lv is None:
            res["message"] = "This lever is no longer proposed. Reload the list."
            results.append(res)
            continue
        if any(it.get(k) not in (None, "") and str(it[k]) != str(lv[k2]) for k, k2 in (("kind", "kind"), ("target_id", "target_id"), ("level", "level"))):
            res["message"] = "This lever changed since the list loaded. Reload the list."
            results.append(res)
            continue
        proposed = None
        try:
            tickets, proposed = _apply_one(root, b, lv, it, by)
            ids = [t["ticket_id"] for t in tickets if t.get("ticket_id")]
            bad = [t for t in tickets if t["status"] in BAD]
            sts = {t["status"] for t in tickets}
            res.update(ok=not bad and bool(tickets), ticket_id=ids[0] if ids else None, ticket_ids=ids,
                       status=(bad[0]["status"] if bad else sts.pop() if len(sts) == 1 else "mixed"),
                       message=(bad[0]["message"] if bad else tickets[0]["message"] if len(tickets) == 1
                                else f"{len(tickets)} changes: " + "; ".join(t["message"] for t in tickets[:3])))
        except ValueError as e:
            res["message"] = str(e)
        results.append(res)
        _append(log_path(root), {"at": now.isoformat(timespec="seconds"), "by": by, "campaign_id": cid, "decision": "apply",
                                 "lever_id": lv["id"], "kind": lv["kind"], "level": lv["level"], "target_id": lv["target_id"],
                                 "target_name": lv["target_name"], "current": lv["current"],
                                 "proposed": proposed if proposed is not None else lv["proposed"], "default": lv["proposed"],
                                 "effect_week_inr": lv["effect_week_inr"], "confidence": lv["confidence"], "rule": lv["rule"],
                                 "why": lv["why"], "goal": b["goal"]["first"], "metric": b["goal"]["metric"], "mode": mode["mode"],
                                 "ok": res["ok"], "status": res["status"], "ticket_id": res["ticket_id"], "ticket_ids": res["ticket_ids"],
                                 "message": res["message"], "as_of": b["as_of"],
                                 "check_after": (now.date() + timedelta(days=CHECK_AFTER_DAYS)).isoformat()})
    sk = [x for x in skipped if str(x.get("reason") or "").strip()]
    skip_out = _skip(root, b, sk, by)["skipped"] if sk else []
    return {"campaign_id": cid, "mode": mode["mode"], "dry_run": mode["dry_run"], "results": results, "skipped": skip_out}


def _skip(root: Path, b: dict, items: list[dict], by: str) -> dict:
    by_id = {x["id"]: x for x in b["levers"]}
    cid = b["campaign"]["id"]
    out = []
    for it in items:
        lv = by_id.get(str(it.get("id") or ""))
        if lv is None:
            out.append({"id": it.get("id"), "ok": False, "message": "This lever is no longer proposed."})
            continue
        lvl = lv["level"] if lv["level"] in manager.LEVELS else "campaign"
        tid = lv["target_id"] if lv["level"] in manager.LEVELS and str(lv["target_id"]).isdigit() else cid
        reason = str(it.get("reason") or "").strip()[:500]
        kind = str(it.get("reason_kind") or "other")
        verdict = lv.get("_verdict") or f"lever:{lv['id']}"
        label = f"{lv.get('verb') or lv['kind']}" + (f" to {_cur.sym()}{_f(lv['proposed']):,.0f}" if lv["kind"] == "budget" else "")
        try:
            r = manager.reject(root, {"level": lvl, "id": tid, "verdict": verdict, "label": label, "kind": kind, "note": reason,
                                      "name": lv["target_name"]}, by)
        except ValueError as e:
            out.append({"id": lv["id"], "ok": False, "message": str(e)})
            continue
        out.append({"id": lv["id"], "ok": True, "muted_days": r.get("muted_days"), "message": "Skipped. Not proposed again for "
                    f"{r.get('muted_days')} days."})
        _append(log_path(root), {"at": datetime.now().isoformat(timespec="seconds"), "by": by, "campaign_id": cid, "decision": "skip",
                                 "lever_id": lv["id"], "kind": lv["kind"], "level": lv["level"], "target_id": lv["target_id"],
                                 "target_name": lv["target_name"], "current": lv["current"], "proposed": lv["proposed"],
                                 "effect_week_inr": lv["effect_week_inr"], "confidence": lv["confidence"], "rule": lv["rule"],
                                 "reason": reason, "reason_kind": kind, "as_of": b["as_of"]})
    return {"campaign_id": cid, "skipped": out}


def skip(root: Path, body: dict, by: str = "owner") -> dict:
    """The owner skipped levers: each goes to memory as a rejection and is muted for 14 days."""
    root = Path(root)
    body = body or {}
    cid = insights._scope_ok(body.get("campaign_id"))
    if cid == "account":
        raise ValueError("give campaign_id")
    items = [x for x in body.get("levers") or [] if isinstance(x, dict)]
    if not items and body.get("id"):
        items = [{"id": body["id"], "reason": body.get("reason"), "reason_kind": body.get("reason_kind")}]
    if not items:
        raise ValueError("give the levers to skip")
    return _skip(root, _build(root, cid, include_muted=True), items, by)


# ------------------------------------------------------------------ routes

def _by(ctx) -> str:
    return (ctx or {}).get("by") or "owner"


@route_get("desk/levers")
def _route_levers(root, q, ctx):
    return for_campaign(root, (q or {}).get("id") or "", money=not (ctx or {}).get("nomoney"))


@route_post("desk/levers/apply", role="owner", write=True)
def _route_apply(root, body, ctx):
    return apply(root, body, _by(ctx))


@route_post("desk/levers/skip", role="editor", write=True)
def _route_skip(root, body, ctx):
    return skip(root, body, _by(ctx))
