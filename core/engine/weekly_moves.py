"""This week's moves (PRD 24): five Meta jobs a D2C owner should not have to work out by hand.

  1. Budget moves by profit. Each live campaign's last 7 days judged on profit after ads (gross profit / spend =
     POAS; the break-even line is 1.0 on that scale, the same as the brand's break-even ROAS on Meta's). Move money
     from campaigns losing profit to ones making it, 20% a step; cut a loser when there is no winner; scale a winner
     when there is no loser. Each move becomes a Board card; a yes runs the console's guarded budget change
     (core/console/controls.py: validators, the 3x step limit, dry run while dry run is on).
  2. Creative refresh dates. Per live ad, the click rate's trend over the last 14 days and its best 3-day stretch:
     the date the trend crosses 70% of that best (a tired ad), or "now". Frequency 3.5+ over 7 days is flagged too.
     "Brief a replacement" posts a creative brief card.
  3. Next briefs from winning elements. The account's firm winners (outputs/creative-intel/element_winners.json:
     hook, angle, format, proof, offer and the rest, each with an index against the account) become five briefs a
     week. The AI writes the concept; the Brand Brain checks it (core/engine/ai_writer.py). With no model, the
     winning-element combinations are shown and the copy waits for the writer.
  4. Purchase check. Meta's purchases against real store orders each day. Meta counting more purchases than the store
     took means duplicate events (Meta then optimises on noise); Meta reporting none for two days while spending and
     the store selling means events stopped. Either goes into the morning brief.
  5. Holdout planner. For a brand that has never run one: the cheapest test the incrementality engine says can read
     what Meta really adds (geo holdout when orders carry a region, else Meta Conversion Lift, else a time split),
     with a start date, an end date and the date to read it. "Save the plan" writes it to the lift tests.

Nothing here changes Meta on its own. Brand wall: no client names.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path

from core.engine import currency, desk_common

STEP = 0.20            # one budget move = 20% of the campaign's daily spend
WIN_POAS = 1.15        # profit after ads is clearly positive
LOSE_POAS = 0.85       # clearly losing profit
MIN_SPEND_SHARE = 0.03
TIRED_AT = 0.70        # refresh when the click rate falls to 70% of its best 3-day stretch
FREQ_HIGH = 3.5
_now = desk_common.now_iso


def _dir(root: Path) -> Path:
    return desk_common.desk_dir(Path(root), "weekly_moves")


def _state_path(root: Path) -> Path:
    return _dir(root) / "state.json"


def _load(root: Path) -> dict:
    d = desk_common.read_json(_state_path(root), {}) or {}
    d.setdefault("briefs", {})
    d.setdefault("posted", {})
    return d


def _save(root: Path, d: dict) -> None:
    d["updated_at"] = _now()
    desk_common.write_json(_state_path(root), d)


def _money(v: float) -> str:
    return f"{v:,.0f}"


# ------------------------------------------------------------------ 1. budget moves

def _window(today: date | None, days: int) -> tuple[str, str]:
    end = (today or date.today()) - timedelta(days=1)
    return (end - timedelta(days=days - 1)).isoformat(), end.isoformat()


def _campaign_budget(root: Path, cid: str) -> float | None:
    try:
        from core.console import controls
        b = controls._entity(Path(root), "campaign", str(cid)).get("budget")
        return float(b) if b else None
    except Exception:
        return None


def window_days(v, default: int = 7) -> int:
    """The look-back the owner picked, in days (1 to 365)."""
    try:
        return max(1, min(365, int(v)))
    except (TypeError, ValueError):
        return default


def budget_moves(root: Path, today: date | None = None, profit=None, budget_of=None, days: int = 7) -> dict:
    """Budget moves judged on profit after ads over the last `days` days (the owner picks the window)."""
    root = Path(root)
    unit = currency.word(currency.brand_currency(root))
    days = window_days(days)
    frm, to = _window(today, days)
    if profit is None:
        from core.console import api
        profit = api.profit(root, frm=frm, to=to)
    _bf = budget_of or (lambda cid: _campaign_budget(root, cid))
    _cache: dict[str, float | None] = {}

    def budget_of(cid: str) -> float | None:
        if cid not in _cache:
            _cache[cid] = _bf(cid)
        return _cache[cid]

    def step(r: dict) -> float:
        return (budget_of(r["campaign_id"]) or r["daily_spend"]) * STEP
    camps = [c for c in profit.get("campaigns") or [] if c.get("live") and (c.get("spend") or 0) > 0]
    total = sum(c["spend"] for c in camps) or 1.0
    rows = []
    for c in camps:
        poas = c.get("profit_roas")
        poas = float(poas) if poas is not None else 0.0
        big = c["spend"] / total >= MIN_SPEND_SHARE
        verdict = "winner" if poas >= WIN_POAS and (c.get("purchases") or 0) >= 3 else "loser" if poas < LOSE_POAS else "hold"
        rows.append({"campaign_id": str(c["campaign_id"]), "campaign": c.get("campaign"), "spend": c["spend"],
                     "daily_spend": round(c["spend"] / days), "purchases": c.get("purchases") or 0, "roas": c.get("roas"),
                     "poas": round(poas, 2), "profit_after_ads": c.get("profit_after_ads"), "verdict": verdict if big else "small"})
    winners = sorted([r for r in rows if r["verdict"] == "winner"], key=lambda r: -r["poas"])
    losers = sorted([r for r in rows if r["verdict"] == "loser"], key=lambda r: r["poas"])
    moves = []

    def mk(r: dict, action: str, delta: float, why: str, gain: float, pair: str = "") -> dict:
        cur = budget_of(r["campaign_id"])
        base = cur or r["daily_spend"]
        after = round(base + delta if action in ("scale", "shift_in") else base - delta)
        return {"id": f"{action}:{r['campaign_id']}", "campaign_id": r["campaign_id"], "campaign": r["campaign"], "action": action,
                "budget_now": round(base), "budget_after": max(1, after), "has_budget": bool(cur), "poas": r["poas"],
                "why": why, "weekly_profit_effect": round(gain), "pair": pair}

    if winners and losers:
        best = winners[0]
        for lo in losers[:2]:
            x = step(lo)
            gain = x * 7 * (best["poas"] - lo["poas"])
            moves.append(mk(lo, "shift_out", x, f"Profit after ads {lo['poas']:.2f} per {unit} spent (break-even is 1.00). "
                            f"Move {_money(x)} a day to {best['campaign']}, which returns {best['poas']:.2f}.", gain, best["campaign_id"]))
            moves.append(mk(best, "shift_in", x, f"Returns {best['poas']:.2f} per {unit} after product cost. Takes {_money(x)} a day "
                            f"from {lo['campaign']}.", 0, lo["campaign_id"]))
    elif losers:
        for lo in losers[:2]:
            x = step(lo)
            moves.append(mk(lo, "reduce", x, f"Profit after ads {lo['poas']:.2f} per {unit} spent over {days} days, and no campaign is "
                            f"clearly making profit to move it to. Cut 20% and read again in 3 days.", x * 7 * (1 - lo["poas"])))
    elif winners:
        w = winners[0]
        x = step(w)
        moves.append(mk(w, "scale", x, f"Returns {w['poas']:.2f} per {unit} after product cost over {days} days with "
                        f"{w['purchases']:.0f} purchases. Add 20% and watch it hold for 3 days.", x * 7 * (w["poas"] - 1) * 0.7))
    return {"from": frm, "to": to, "days": days, "breakeven_roas": profit.get("breakeven_roas"), "campaigns": rows, "moves": moves,
            "rule": f"Winner: profit after ads {WIN_POAS:.2f}+ per {unit} with 3+ purchases. Loser: under {LOSE_POAS:.2f}. "
                    f"One move is 20% of a day's spend. Campaigns under {int(MIN_SPEND_SHARE * 100)}% of spend are left alone."}


def post_budget_cards(root: Path, moves: list[dict], today: date | None = None) -> dict:
    """One Board card per move, once a day per campaign and action. A yes runs the guarded budget change."""
    from core.orchestrator import board
    day = (today or date.today()).isoformat()
    posted = []
    for m in moves:
        title = {"shift_out": "Move budget out of", "shift_in": "Move budget into", "reduce": "Cut budget on",
                 "scale": "Add budget to"}[m["action"]] + f" {m['campaign']}"
        card = board.post_card(root, agent="meta_ads", kind="budget_move", title=title, why=m["why"], module="meta_ads",
                               payload={k: m[k] for k in ("campaign_id", "campaign", "action", "budget_now", "budget_after",
                                                          "has_budget", "poas", "pair")},
                               money_at_stake=m.get("weekly_profit_effect") or None, confidence=6,
                               dedupe_key=f"budget_move:{m['campaign_id']}:{m['action']}:{day}",
                               links=[{"label": "Campaign Profit", "href": "#profit"}])
        posted.append(card.get("id") if isinstance(card, dict) else card)
    d = _load(root)
    d["posted"]["budget"] = {"at": _now(), "day": day, "cards": len(posted)}
    _save(root, d)
    return {"ok": True, "posted": len(posted)}


def execute_budget_move(root, card: dict) -> dict:
    """Board executor for kind budget_move: the owner's yes becomes the console's own guarded budget change."""
    from core.console import controls
    p = card.get("payload") or {}
    if not p.get("has_budget"):
        return {"ok": False, "result": "This campaign's budget is set on its ad sets (or it uses a lifetime budget). "
                                       "Change the ad set budgets in Ads Manager by the same 20%.",
                "links": [{"label": "Ads Manager", "href": "#manager"}]}
    try:
        t = controls.create(Path(root), {"level": "campaign", "entity_id": str(p.get("campaign_id")), "action": "budget",
                                         "value": p.get("budget_after")}, by=str(card.get("approved_by") or "owner"))
    except ValueError as exc:
        return {"ok": False, "result": str(exc), "links": [{"label": "Ads Manager", "href": "#manager"}]}
    st = str(t.get("status") or "")
    return {"ok": st not in ("failed", "error", "blocked"), "result": str(t.get("result") or st or "Sent to the deployer."),
            "stage": "executing" if st == "running" else "done", "links": [{"label": "Ads Manager", "href": "#manager"}]}


# ------------------------------------------------------------------ 2. creative refresh dates

def _slope(xs: list[float], ys: list[float], ws: list[float]) -> float:
    sw = sum(ws) or 1.0
    mx = sum(x * w for x, w in zip(xs, ws)) / sw
    my = sum(y * w for y, w in zip(ys, ws)) / sw
    num = sum(w * (x - mx) * (y - my) for x, y, w in zip(xs, ys, ws))
    den = sum(w * (x - mx) ** 2 for x, w in zip(xs, ws))
    return num / den if den else 0.0


def fatigue_dates(root: Path, today: date | None = None, rows=None, limit: int = 25) -> dict:
    """rows: [{date, ad_id, ad_name, impressions, link_clicks, spend, frequency}], newest data from the ad-day file."""
    root = Path(root)
    today = today or date.today()
    if rows is None:
        rows = _ad_rows(root, today - timedelta(days=60))
    by_ad: dict[str, list[dict]] = {}
    for r in rows:
        by_ad.setdefault(str(r["ad_id"]), []).append(r)
    last_day = max((r["date"] for r in rows), default=None)
    out = []
    for aid, rs in by_ad.items():
        rs.sort(key=lambda r: r["date"])
        recent = [r for r in rs if r["date"] > (date.fromisoformat(last_day) - timedelta(days=7)).isoformat()] if last_day else []
        spend7 = sum(r["spend"] for r in recent)
        if not recent or spend7 <= 0 or recent[-1]["date"] != last_day:
            continue
        days = [r for r in rs if r["impressions"] > 0]
        if len(days) < 6 or sum(r["impressions"] for r in days) < 3000:
            continue
        ctr = [r["link_clicks"] / r["impressions"] for r in days]
        roll = [sum(ctr[i:i + 3]) / 3 for i in range(len(ctr) - 2)]
        best = max(roll) if roll else 0
        cur = sum(ctr[-3:]) / 3
        tail = days[-14:]
        t0 = date.fromisoformat(tail[0]["date"])
        xs = [(date.fromisoformat(r["date"]) - t0).days for r in tail]
        sl = _slope(xs, [r["link_clicks"] / r["impressions"] for r in tail], [r["impressions"] for r in tail])
        imp7 = sum(r["impressions"] for r in recent)
        freq7 = max((r.get("frequency") or 0) for r in recent) if recent else 0
        if best <= 0:
            continue
        if cur <= TIRED_AT * best:
            when, status = today.isoformat(), "now"
        elif sl < 0:
            d_left = (cur - TIRED_AT * best) / -sl
            when = (date.fromisoformat(last_day) + timedelta(days=max(1, round(d_left)))).isoformat()
            status = "soon" if d_left <= 14 else "later"
        else:
            when, status = None, "fresh"
        out.append({"ad_id": aid, "ad_name": rs[-1].get("ad_name") or aid, "spend_7d": round(spend7), "impressions_7d": imp7,
                    "ctr_best": round(100 * best, 2), "ctr_now": round(100 * cur, 2), "ctr_slope_per_day": round(100 * sl, 3),
                    "frequency": round(freq7, 2) if freq7 else None, "high_frequency": bool(freq7 and freq7 >= FREQ_HIGH),
                    "refresh_on": when, "status": status, "days_live": len(days)})
    rank = {"now": 0, "soon": 1, "later": 2, "fresh": 3}
    out.sort(key=lambda r: (rank[r["status"]] - (0.5 if r["high_frequency"] else 0), r["refresh_on"] or "9999", -r["spend_7d"]))
    return {"as_of": last_day, "ads": out[:limit], "tired_now": sum(1 for r in out if r["status"] == "now"),
            "soon": sum(1 for r in out if r["status"] == "soon"), "rule": "Refresh date: when the click rate's 14-day trend reaches "
            f"{int(TIRED_AT * 100)}% of its best 3-day stretch. Frequency {FREQ_HIGH}+ in 7 days is flagged as well."}


def _ad_rows(root: Path, since: date) -> list[dict]:
    import pandas as pd
    p = Path(root) / "meta" / "insights_ad_daily.csv"
    if not p.exists():
        return []
    cols = ["date_start", "ad_id", "ad_name", "impressions", "link_clicks", "spend", "frequency"]
    df = pd.read_csv(p, usecols=lambda c: c in cols, dtype={"ad_id": str})
    df = df[df["date_start"] >= since.isoformat()]
    for c in ("impressions", "link_clicks", "spend", "frequency"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
    g = df.groupby(["date_start", "ad_id"], as_index=False).agg(
        ad_name=("ad_name", "last"), impressions=("impressions", "sum"), link_clicks=("link_clicks", "sum"),
        spend=("spend", "sum"), frequency=("frequency", "max") if "frequency" in df.columns else ("spend", "size"))
    return [{"date": r.date_start, "ad_id": r.ad_id, "ad_name": r.ad_name, "impressions": float(r.impressions),
             "link_clicks": float(r.link_clicks), "spend": float(r.spend), "frequency": float(r.frequency)} for r in g.itertuples()]


def brief_replacement(root: Path, ad: dict) -> dict:
    from core.orchestrator import board
    card = board.post_card(Path(root), agent="creative", kind="creative_brief", title=f"Replace a tiring ad: {ad.get('ad_name')}",
                           why=f"Click rate {ad.get('ctr_now')}% against a best of {ad.get('ctr_best')}%"
                               + (f", frequency {ad.get('frequency')}" if ad.get("frequency") else "")
                               + f". Refresh by {ad.get('refresh_on') or 'soon'}. Keep what worked, change the hook and the first frame.",
                           module="creative", payload={"ad_id": ad.get("ad_id"), "refresh_on": ad.get("refresh_on")},
                           dedupe_key=f"refresh:{ad.get('ad_id')}", links=[{"label": "Creatives", "href": "#ads"}])
    return {"ok": True, "card": card}


# ------------------------------------------------------------------ 3. next briefs from winning elements

_WIN = re.compile(r"^\[(?P<slice>[^\]]*)\]\s*(?P<el>[^,]+),\s*(?P<val>[^,]+),\s*(?P<rest>.*?):\s*index\s*(?P<idx>[\d.]+).*?ROAS\s*(?P<roas>[\d.]+)", re.I)
_BRIEF_ELEMENTS = ("hook", "angle", "offer", "proof", "format", "talent", "tone", "length", "text on creative", "shot",
                   "setting", "background", "price shown", "face in first frame", "aspect ratio", "text overlay type", "shoot style")


def winning_elements(root: Path) -> list[dict]:
    d = desk_common.read_json(Path(root) / "outputs" / "creative-intel" / "element_winners.json", {}) or {}
    seen, out = set(), []
    for line in d.get("better") or []:
        m = _WIN.match(str(line))
        if not m:
            continue
        el = m.group("el").strip().replace("el_v2_", "").replace("_", " ")
        val = m.group("val").strip().replace("_", " ")
        key = (el, val)
        if key in seen or not any(b in el for b in _BRIEF_ELEMENTS) or val.lower() in ("none", "unknown", "other"):
            continue
        seen.add(key)
        out.append({"element": el, "value": val, "where": m.group("rest").strip(), "index": float(m.group("idx")),
                    "roas": float(m.group("roas")), "line": str(line)})
    out.sort(key=lambda x: -x["index"])
    return out[:15]


BRIEF_SCHEMA = """{"briefs": [{"name": "short working name", "hook_line": "the first words on screen or spoken", "concept": "what happens in the ad, 2 to 3 sentences", "format": "video or static, length, aspect ratio", "elements_used": ["element: value"], "why": "which winners it builds on"}]}"""


def write_briefs(root: Path, *, writer=None, checker=None, today: date | None = None) -> dict:
    root = Path(root)
    wins = winning_elements(root)
    week = (today or date.today()).isocalendar()
    key = f"{week[0]}-W{week[1]:02d}"
    if not wins:
        raise ValueError("No firm winning elements yet. They come from the weekly creative labels "
                         "(Ad Analytics > Breakdowns). Label at least a few dozen ads first.")
    # Five combinations: each leads with one of the top winners and borrows a second from a different element.
    combos = []
    for w in wins:
        if len(combos) >= 5:
            break
        partner = next((x for x in wins if x["element"] != w["element"] and x not in [c[1] for c in combos]), None)
        combos.append((w, partner))
    from core.engine import ai_writer, seo_desk
    truth = seo_desk._brand_truth(root)
    facts = {"brand": truth.get("brand_name"), "category": truth.get("category"), "usps": truth.get("usps"),
             "best_sellers": truth.get("best_sellers"), "offers": truth.get("offers"),
             "winning_elements": [c[0]["line"] + (" + " + c[1]["line"] if c[1] else "") for c in combos]}
    res = ai_writer.write_checked(root, job="creative_briefs", facts=facts, voice=truth.get("voice") or {}, schema=BRIEF_SCHEMA,
                                  brief="Write five Meta ad briefs for this brand, one per pair of winning elements in the "
                                        "facts, in that order. Each brief must use both elements of its pair. Plain words.",
                                  banned_claims=truth.get("banned_claims") or (), writer=writer, checker=checker)
    skeleton = [{"lead": f"{c[0]['element']}: {c[0]['value']}", "with": f"{c[1]['element']}: {c[1]['value']}" if c[1] else "",
                 "index": c[0]["index"], "roas": c[0]["roas"], "where": c[0]["where"]} for c in combos]
    briefs = ((res.get("data") or {}).get("briefs") or []) if res.get("ok") else []
    entry = {"week": key, "at": _now(), "combos": skeleton, "briefs": briefs[:5], "written": bool(briefs),
             "open_issues": res.get("open_issues") or [], "model": res.get("model") or "",
             "note": "" if briefs else "No writer reached (the AI is off or not signed in). The winning combinations are ready; press Write again once it is on."}
    d = _load(root)
    d["briefs"] = {**{k: v for k, v in d["briefs"].items() if k >= f"{week[0] - 1}"}, key: entry}
    _save(root, d)
    return {"ok": True, **entry}


def send_brief(root: Path, week: str, index: int) -> dict:
    from core.orchestrator import board
    d = _load(root)
    e = d["briefs"].get(week)
    if not e:
        raise ValueError("No briefs for that week.")
    items = e["briefs"] or []
    if not (0 <= index < len(items)):
        raise ValueError("No brief at that position.")
    b = items[index]
    combo = (e.get("combos") or [{}] * 5)[min(index, len(e.get("combos") or [1]) - 1)] if e.get("combos") else {}
    card = board.post_card(Path(root), agent="creative", kind="creative_brief", title=f"Brief: {b.get('name')}",
                           why=f"{b.get('hook_line', '')}. {b.get('concept', '')} Built on {combo.get('lead', '')}"
                               + (f" and {combo['with']}" if combo.get("with") else "") + ".",
                           module="creative", payload={"brief": b, "combo": combo, "week": week},
                           dedupe_key=f"weekly_brief:{week}:{index}", links=[{"label": "Creatives", "href": "#ads"}])
    e.setdefault("sent", []).append(index)
    _save(root, d)
    return {"ok": True, "card": card}


# ------------------------------------------------------------------ 4. purchase check

def purchase_check(root: Path, today: date | None = None, profit=None, days: int = 28) -> dict:
    frm, to = _window(today, days)
    if profit is None:
        from core.console import api
        profit = api.profit(Path(root), frm=frm, to=to)
    rows = [r for r in profit.get("meta_vs_store") or [] if r.get("store_orders") is not None]
    rows.sort(key=lambda r: r["date"])
    out, flags = [], []
    for r in rows:
        mp, so, sp = r.get("meta_purchases") or 0, r.get("store_orders") or 0, r.get("spend") or 0
        st = "ok"
        if mp > so * 1.2 and mp - so >= 2:
            st = "over"
        out.append({"date": r["date"], "meta": mp, "store": so, "spend": sp, "status": st})
    for r in out[-14:]:
        if r["status"] == "over":
            flags.append({"date": r["date"], "kind": "over", "text": f"Meta counted {r['meta']:.0f} purchases on {r['date']}; the store took {r['store']:.0f} orders. "
                                                                    "Duplicate purchase events: Meta learns from purchases that did not happen."})
    run = 0
    for r in out[-7:]:
        run = run + 1 if (r["meta"] == 0 and r["spend"] > 0 and r["store"] > 0) else 0
        if run >= 2:
            flags.append({"date": r["date"], "kind": "silent", "text": f"Meta reported no purchases for {run} days in a row up to {r['date']} "
                                                                     "while spending and while the store took orders. Check the pixel and Conversions API."})
    last7 = out[-7:]
    prev = out[:-7]
    share = lambda xs: (sum(x["meta"] for x in xs) / sum(x["store"] for x in xs)) if sum(x["store"] for x in xs) else None
    s7, s_prev = share(last7), share(prev)
    if s7 is not None and s_prev and s_prev > 0.1 and s7 < s_prev * 0.5:
        flags.append({"date": out[-1]["date"], "kind": "drop", "text": f"Meta claimed {100 * s7:.0f}% of store orders in the last 7 days, against "
                                                                     f"{100 * s_prev:.0f}% before. Either the ads stopped working or the events did."})
    seen, uniq = set(), []
    for f in flags:
        if (f["kind"], f["date"]) not in seen:
            seen.add((f["kind"], f["date"]))
            uniq.append(f)
    return {"days": out, "flags": uniq, "share_7d": round(100 * s7) if s7 is not None else None,
            "share_before": round(100 * s_prev) if s_prev is not None else None,
            "note": "Meta credits only orders it thinks the ads drove, so fewer Meta purchases than store orders is normal. "
                    "More than the store, or none at all while the store sells, is not."}


# ------------------------------------------------------------------ 5. holdout planner

def _next_monday(today: date) -> date:
    return today + timedelta(days=(7 - today.weekday()) % 7 or 7)


def holdout_plan(root: Path, today: date | None = None, lift=None) -> dict:
    root = Path(root)
    today = today or date.today()
    if lift is None:
        from core.engine import incrementality
        lift = incrementality.lift(root)
    tests = lift.get("tests") or []
    design = lift.get("design") or {}
    order = ["geo", "lift", "time_split"]
    blocked = []
    for kind in order:
        dz = design.get(kind) or {}
        if not dz:
            continue
        if not dz.get("ready", True):
            blocked.append({"kind": kind, "label": (dz.get("why") or {}).get("label") or kind, "needs": dz.get("needs_data") or dz.get("blocked") or ""})
            continue
        opts = [o for o in dz.get("options") or [] if isinstance(o, dict)]
        if not opts:
            blocked.append({"kind": kind, "label": (dz.get("why") or {}).get("label") or kind, "needs": "No test size reads a result on this data yet."})
            continue
        good = [o for o in opts if o.get("detects_half_of_meta")]
        pick = min(good, key=lambda o: (o.get("days") or 99, -(o.get("net_profit_effect") or 0))) if good else max(opts, key=lambda o: o.get("days") or 0)
        start = _next_monday(today)
        days = int(pick.get("days") or 21)
        end = start + timedelta(days=days - 1)
        groups = dz.get("groups") or {}
        return {"ready": True, "kind": kind, "label": (dz.get("why") or {}).get("label") or kind,
                "what": (dz.get("why") or {}).get("what") or "", "option": pick, "start": start.isoformat(), "end": end.isoformat(),
                "read_on": (end + timedelta(days=7)).isoformat(), "test_regions": groups.get("test") or [],
                "control_regions": groups.get("control") or [], "reads_well": bool(good), "blocked": blocked,
                "tests_run": len(tests),
                "steps": _steps(kind, groups), "note": "" if good else "No size of this test can tell a half-of-Meta effect from noise on "
                "this data; this is the longest option. Read it as a direction, not a verdict."}
    return {"ready": False, "blocked": blocked, "tests_run": len(tests),
            "note": "No holdout can run on the data connected now. The first item below is the cheapest to unlock."}


def _steps(kind: str, groups: dict) -> list[str]:
    if kind == "geo":
        return ["In Ads Manager, exclude the test regions from every prospecting and retargeting ad set (Locations > Exclude).",
                "Leave budgets as they are: the other regions take the spend.", "Do not change prices, offers or creatives in the test regions.",
                "On the read date, record the result on Incrementality & Lift: store orders in test vs control, before and during."]
    if kind == "lift":
        return ["In Ads Manager > Experiments, create a Conversion Lift test on the main prospecting campaign with the share shown.",
                "Keep the campaign's budget and creatives steady for the whole test.",
                "On the read date, paste Meta's lift result on Incrementality & Lift."]
    return ["Turn Meta off (or down to the share shown) on the off days listed, on whole days only.",
            "Keep email, offers and other channels the same on on and off days.",
            "On the read date, the engine compares store orders on on and off days."]


def save_holdout(root: Path, plan: dict, by: str = "owner") -> dict:
    from core.engine import incrementality
    if not plan.get("ready"):
        raise ValueError("No holdout can run yet. Unlock the data listed first.")
    body = {"kind": plan["kind"], "start": plan["start"], "end": plan["end"],
            "spend_saved": (plan.get("option") or {}).get("spend_saved")}
    if plan["kind"] == "geo":
        body.update({"test_regions": plan.get("test_regions") or [], "control_regions": plan.get("control_regions") or []})
    return incrementality.record_test(Path(root), body, by=by)


# ------------------------------------------------------------------ the screen's read, the brief, the daily tick

def state(root: Path, today: date | None = None, days: int = 7) -> dict:
    root = Path(root)
    out: dict = {"ok": True}
    for name, fn in (("budget", lambda: budget_moves(root, today, days=days)), ("fatigue", lambda: fatigue_dates(root, today)),
                     ("purchases", lambda: purchase_check(root, today)), ("holdout", lambda: holdout_plan(root, today))):
        try:
            out[name] = fn()
        except Exception as exc:  # one part without data never blanks the screen
            out[name] = {"error": str(exc)[:240]}
    d = _load(root)
    week = (today or date.today()).isocalendar()
    out["briefs"] = d["briefs"].get(f"{week[0]}-W{week[1]:02d}") or {}
    out["winning_elements"] = winning_elements(root)
    out["posted"] = d["posted"]
    return out


def publish_queue(root: Path, st: dict) -> None:
    items = []
    for f in (st.get("purchases") or {}).get("flags") or []:
        items.append({"id": f"purchases_{f['kind']}_{f['date']}", "title": "Meta's purchase count does not match the store",
                      "why": f["text"], "needs_yes": False, "facts": {"date": f["date"]},
                      "rubric": {"revenue": 6, "cost": 6, "brand": 2, "confidence": 7, "urgency": 8}})
    fat = st.get("fatigue") or {}
    if fat.get("tired_now"):
        items.append({"id": f"fatigue_{fat.get('as_of')}", "title": f"{fat['tired_now']} ads are tired now",
                      "why": "Their click rate is under 70% of its best. Brief replacements on This week's moves.",
                      "needs_yes": False, "facts": {"tired_now": fat["tired_now"], "soon": fat.get("soon")},
                      "rubric": {"revenue": 5, "cost": 5, "brand": 3, "confidence": 6, "urgency": 5}})
    desk_common.write_json(_dir(root) / "owner_queue.json", {"agent": "Weekly moves", "items": items})


def tick(root: Path, now: datetime | None = None) -> dict:
    """Once a day after 8 a.m.: budget move cards and the brief items. On Mondays, this week's briefs too."""
    root = Path(root)
    now = now or datetime.now()
    d = _load(root)
    day = now.date().isoformat()
    if now.hour < 8 or d.get("last_tick") == day:
        return {"ran": False}
    d["last_tick"] = day
    _save(root, d)
    st = state(root, now.date())
    publish_queue(root, st)
    moves = (st.get("budget") or {}).get("moves") or []
    if moves:
        post_budget_cards(root, moves, now.date())
    week = now.date().isocalendar()
    if now.weekday() == 0 and not d["briefs"].get(f"{week[0]}-W{week[1]:02d}") and st.get("winning_elements"):
        try:
            write_briefs(root, today=now.date())
        except ValueError:
            pass
    return {"ran": True, "moves": len(moves)}
