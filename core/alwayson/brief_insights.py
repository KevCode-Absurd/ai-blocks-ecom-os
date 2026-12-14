"""The morning brief's performance read: yesterday, the last 7 days, the campaigns behind them, and the 5-10 changes
worth making today (owner, 10 Dec: "yesterday, last 7 days, which campaigns contributed, how the numbers are trending,
and the top things we can do today that they can approve").

    performance(root, y)       -> {"days": [...7 daily rows...], "week": {...}, "prev_week": {...}, "campaigns": [...]}
    actions(root, y, be)       -> ranked list of changes, each with the facts its text may use
    as_items(acts, brand)      -> the communications agent's item shape (core/alwayson/comms.py)
    post_to_board(root, acts)  -> one Board card per change (kind meta_insight); yesterday's that no longer apply go

Everything here is arithmetic on the warehouse (main.meta_daily_insights and the campaign-by-placement table). No
pull, no model. Rules, on the 7 days that end yesterday:

    losing ad set      spent >= max(5% of the account, 2,000) and ROAS < 0.8 x break-even  -> cut its budget or pause
    ad not pulling     an ad takes >= 30% of its ad set's spend (>= 1,500) at ROAS < 0.8 x break-even while another
                       ad in the same ad set beats break-even                               -> pause that ad
    placement drain    a placement in a campaign spent >= max(5% of the account, 1,500) at ROAS < 0.5 x break-even
                                                                                            -> exclude it there
    winner             an ad set at ROAS >= 1.25 x break-even with >= 5 purchases, above break-even yesterday too
                                                                                            -> raise its budget 15-20%
    fading campaign    a campaign's ROAS fell >= 30% on the week before at a similar spend   -> refresh its creative

Money at stake is profit after ads a month: spend - sales / break-even, over 7 days, times 30/7.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from core.engine.currency import brand_currency, whole

MAX_ACTIONS = 10
BOARD_PREFIX = "brief:"


def _f(x) -> float:
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def _roas(value, spend):
    return (_f(value) / _f(spend)) if _f(spend) > 0 else None


def _wh(root: Path):
    from core.memory.warehouse import open_db
    p = Path(root) / "warehouse.duckdb"
    return open_db(str(p), read_only=True) if p.exists() else None


def _window(y: date):
    return (y - timedelta(days=6)).isoformat(), y.isoformat(), (y - timedelta(days=13)).isoformat(), \
        (y - timedelta(days=7)).isoformat()


# ------------------------------------------------------------------ performance
def performance(root: Path, y: date) -> dict:
    """Daily account rows for the 7 days to yesterday, the two weeks' totals and the campaigns (by 7-day spend)."""
    w = _wh(root)
    if w is None:
        return {"days": [], "week": {}, "prev_week": {}, "campaigns": []}
    a, z, pa, pz = _window(y)
    try:
        rows = w.execute("SELECT date, SUM(spend), SUM(purchase_value), SUM(purchases), SUM(link_clicks), "
                         "SUM(add_to_cart) FROM main.meta_daily_insights WHERE level = 'account' AND date BETWEEN ? AND ? "
                         "GROUP BY date ORDER BY date", [pa, z]).fetchall()
        by_day = {str(r[0])[:10]: {"spend": _f(r[1]), "value": _f(r[2]), "purchases": _f(r[3]), "clicks": _f(r[4]),
                                   "add_to_cart": _f(r[5])} for r in rows}
        days = []
        for i in range(7):
            d = (y - timedelta(days=6 - i)).isoformat()
            r = by_day.get(d, {"spend": 0.0, "value": 0.0, "purchases": 0.0, "clicks": 0.0, "add_to_cart": 0.0})
            days.append({"day": d, **r, "roas": _roas(r["value"], r["spend"])})

        def total(frm, to):
            t = {k: sum(v[k] for d, v in by_day.items() if frm <= d <= to) for k in ("spend", "value", "purchases",
                                                                                     "clicks", "add_to_cart")}
            t["roas"] = _roas(t["value"], t["spend"])
            return t
        week, prev = total(a, z), total(pa, pz)
        cr = w.execute(
            "SELECT campaign_id, arg_max(entity_name, date), "
            "SUM(CASE WHEN date BETWEEN ? AND ? THEN spend END), SUM(CASE WHEN date BETWEEN ? AND ? THEN purchase_value END), "
            "SUM(CASE WHEN date BETWEEN ? AND ? THEN purchases END), "
            "SUM(CASE WHEN date BETWEEN ? AND ? THEN spend END), SUM(CASE WHEN date BETWEEN ? AND ? THEN purchase_value END), "
            "SUM(CASE WHEN date = ? THEN spend END), SUM(CASE WHEN date = ? THEN purchase_value END) "
            "FROM main.meta_daily_insights WHERE level = 'campaign' AND date BETWEEN ? AND ? GROUP BY campaign_id",
            [a, z, a, z, a, z, pa, pz, pa, pz, z, z, pa, z]).fetchall()
    finally:
        w.close()
    camps = []
    for c in cr:
        sp, val, pur, psp, pval, ysp, yval = (_f(x) for x in c[2:9])
        if sp <= 0 and psp <= 0:
            continue
        camps.append({"campaign_id": str(c[0]), "name": str(c[1] or c[0]), "spend": sp, "value": val, "purchases": pur,
                      "roas": _roas(val, sp), "share": (sp / week["spend"]) if week["spend"] else None,
                      "prev_spend": psp, "prev_roas": _roas(pval, psp), "y_spend": ysp, "y_roas": _roas(yval, ysp)})
    camps.sort(key=lambda c: -c["spend"])
    return {"days": days, "week": week, "prev_week": prev, "campaigns": camps}


# ------------------------------------------------------------------ actions
def _conf(purchases: float) -> int:
    return 8 if purchases >= 30 else 7 if purchases >= 15 else 6 if purchases >= 6 else 4


def _loss_month(spend, value, be) -> float:
    """Profit after ads lost a month (positive = losing) at the 7-day rate."""
    return max(0.0, (_f(spend) - _f(value) / be) * 30 / 7)


def actions(root: Path, y: date, be: float | None, *, open_entities: set | None = None) -> list[dict]:
    """The ranked changes (see the module docstring). `open_entities`: ids the media buyer already has a ticket for."""
    if not be or be <= 0:
        return []
    w = _wh(root)
    if w is None:
        return []
    cur = brand_currency(root)
    a, z, pa, pz = _window(y)
    skip = set(open_entities or ())
    try:
        acct = _f(w.execute("SELECT SUM(spend) FROM main.meta_daily_insights WHERE level = 'account' AND date BETWEEN ? "
                            "AND ?", [a, z]).fetchone()[0])
        if acct <= 0:
            return []
        q = ("SELECT {key}, arg_max(entity_name, date), any_value(campaign_id), any_value(adset_id), SUM(spend), "
             "SUM(purchase_value), SUM(purchases), SUM(CASE WHEN date = ? THEN spend END), "
             "SUM(CASE WHEN date = ? THEN purchase_value END) FROM main.meta_daily_insights WHERE level = ? "
             "AND date BETWEEN ? AND ? GROUP BY {key}")
        adsets = w.execute(q.format(key="adset_id"), [z, z, "adset", a, z]).fetchall()
        ads = w.execute(q.format(key="ad_id"), [z, z, "ad", a, z]).fetchall()
        camp_names = dict(w.execute("SELECT campaign_id, arg_max(entity_name, date) FROM main.meta_daily_insights "
                                    "WHERE level = 'campaign' AND date >= ? GROUP BY campaign_id", [pa]).fetchall())
        adset_names = {str(r[0]): str(r[1]) for r in adsets}
        try:
            plc = w.execute(
                "SELECT campaign_id, arg_max(campaign_name, date_start), publisher_platform, platform_position, "
                "SUM(spend), SUM(purchase_value), SUM(purchases) FROM raw.meta_campaign_daily_by_placement "
                "WHERE date_start BETWEEN ? AND ? GROUP BY 1, 3, 4", [a, z]).fetchall()
        except Exception:
            plc = []
        cw = w.execute(
            "SELECT campaign_id, SUM(CASE WHEN date BETWEEN ? AND ? THEN spend END), "
            "SUM(CASE WHEN date BETWEEN ? AND ? THEN purchase_value END), SUM(CASE WHEN date BETWEEN ? AND ? THEN spend END), "
            "SUM(CASE WHEN date BETWEEN ? AND ? THEN purchase_value END), SUM(CASE WHEN date BETWEEN ? AND ? THEN purchases END) "
            "FROM main.meta_daily_insights WHERE level = 'campaign' AND date BETWEEN ? AND ? GROUP BY campaign_id",
            [a, z, a, z, pa, pz, pa, pz, a, z, pa, z]).fetchall()
        try:
            sale = dict(w.execute(
                "SELECT CASE WHEN date >= ? THEN 'week' ELSE 'prev' END, COUNT(DISTINCT date) FROM main.meta_daily_insights "
                "WHERE level = 'account' AND date BETWEEN ? AND ? AND is_promo_day GROUP BY 1", [a, pa, z]).fetchall())
        except Exception:
            sale = {}
    finally:
        w.close()
    cn = lambda cid: str(camp_names.get(cid) or cid)
    # only what is still running: an ad set, ad or campaign that spent nothing yesterday gets no change (a paused
    # account is the always-on watch's to raise, not a list of budget cuts)
    live_sets = {str(r[0]) for r in adsets if _f(r[7]) > 0}
    live_camps = {str(r[2]) for r in adsets if _f(r[7]) > 0}
    out: list[dict] = []

    def add(kind, level, eid, name, title, do, why, money, conf, facts):
        if str(eid) in skip:
            return
        out.append({"id": f"{BOARD_PREFIX}{kind}:{eid}", "kind": kind, "level": level, "entity_id": str(eid),
                    "entity_name": name, "title": title, "do": do, "why": why, "money_per_month": round(money),
                    "confidence": conf, "losing": kind in ("losing_adset", "ad_not_pulling", "placement_drain"),
                    "facts": {k: ((round(v) if abs(v) >= 100 else round(v, 2)) if isinstance(v, float) else v)
                              for k, v in facts.items()}})

    # losing ad sets and winners
    for r in adsets:
        sid, name, cid = str(r[0]), str(r[1] or r[0]), str(r[2])
        sp, val, pur, ysp, yval = _f(r[4]), _f(r[5]), _f(r[6]), _f(r[7]), _f(r[8])
        ro = _roas(val, sp)
        if ro is None or sid not in live_sets:
            continue
        base = {"ad_set": name, "campaign": cn(cid), "spend_7_days": sp, "sales_7_days": val, "purchases_7_days": pur,
                "roas_7_days": ro, "break_even_roas": be, "share_of_account_spend_pct": sp / acct * 100}
        if sp >= max(0.05 * acct, 2000) and ro < 0.8 * be:
            m = _loss_month(sp, val, be)
            add("losing_adset", "adset", sid, name, f"Cut the budget of ad set \"{name}\": ROAS {ro:.2f} against break-even {be:.2f}",
                "Cut its daily budget by 30%, or pause it if it stays under break-even for 3 more days.",
                f"It took {sp / acct * 100:.0f}% of the account's spend in the last 7 days and lost money at that ROAS.",
                m, _conf(pur), {**base, "profit_after_ads_lost_per_month": m})
        elif ro >= 1.25 * be and pur >= 5 and (_roas(yval, ysp) or 0) >= be:
            gain = 0.2 * sp * (0.8 * ro / be - 1) * 30 / 7
            if gain > 0:
                add("winner", "adset", sid, name, f"Give ad set \"{name}\" 20% more budget: ROAS {ro:.2f}, break-even {be:.2f}",
                    "Raise its daily budget by 15-20% today; check again in 3 days.",
                    f"It has been above break-even all week ({pur:.0f} purchases) and was above it yesterday too.",
                    gain, _conf(pur) - 1, {**base, "roas_yesterday": _roas(yval, ysp), "spend_yesterday": ysp,
                                           "extra_profit_per_month_if_it_holds_at_80pct": gain})
    # ads not pulling their weight inside an ad set
    by_set: dict[str, list] = {}
    for r in ads:
        by_set.setdefault(str(r[3]), []).append(r)
    for sid, rs in by_set.items():
        set_sp = sum(_f(r[4]) for r in rs)
        good = [r for r in rs if (_roas(r[5], r[4]) or 0) >= be and _f(r[4]) > 0]
        for r in rs:
            sp, val, pur = _f(r[4]), _f(r[5]), _f(r[6])
            ro = _roas(val, sp)
            if ro is None or _f(r[7]) <= 0 or set_sp <= 0 or sp < 1500 or sp / set_sp < 0.30 or ro >= 0.8 * be or not good:
                continue
            best = max(good, key=lambda g: _f(g[5]) / _f(g[4]))
            m = _loss_month(sp, val, be)
            nm = str(r[1] or r[0])
            add("ad_not_pulling", "ad", r[0], nm, f"Pause ad \"{nm}\": it takes {sp / set_sp * 100:.0f}% of its ad set's spend at ROAS {ro:.2f}",
                f"Pause it so ad set \"{adset_names.get(sid, sid)}\" spends on ads that work, like \"{best[1]}\".",
                f"Its ad set has an ad at ROAS {_f(best[5]) / _f(best[4]):.2f}; this one is under break-even ({be:.2f}).",
                m, _conf(pur), {"ad": nm, "ad_set": adset_names.get(sid, sid), "campaign": cn(str(r[2])),
                                "spend_7_days": sp, "sales_7_days": val, "purchases_7_days": pur, "roas_7_days": ro,
                                "share_of_ad_set_spend_pct": sp / set_sp * 100, "break_even_roas": be,
                                "better_ad_in_same_ad_set": str(best[1]), "better_ad_roas": _f(best[5]) / _f(best[4]),
                                "profit_after_ads_lost_per_month": m})
    # placements draining money
    for r in plc:
        cid, cname, pub, pos = str(r[0]), str(r[1] or r[0]), str(r[2] or ""), str(r[3] or "")
        sp, val, pur = _f(r[4]), _f(r[5]), _f(r[6])
        ro = _roas(val, sp)
        if ro is None or cid not in live_camps or sp < max(0.05 * acct, 1500) or ro >= 0.5 * be:
            continue
        where = f"{pub.replace('_', ' ').title()} {pos.replace('_', ' ')}".strip()
        m = _loss_month(sp, val, be)
        add("placement_drain", "campaign", f"{cid}:{pub}:{pos}", f"{cname} · {where}",
            f"Exclude {where} in \"{cname}\": {sp / acct * 100:.0f}% of spend at ROAS {ro:.2f}",
            f"Remove {where} from the ad sets of this campaign (Advantage+ placements off for it).",
            f"It spent {whole(sp, cur)} in 7 days at under half of break-even ({be:.2f}).",
            m, _conf(pur), {"campaign": cname, "placement": where, "spend_7_days": sp, "sales_7_days": val,
                            "purchases_7_days": pur, "roas_7_days": ro, "break_even_roas": be,
                            "share_of_account_spend_pct": sp / acct * 100, "profit_after_ads_lost_per_month": m})
    # campaigns fading on the week before
    for r in cw:
        cid = str(r[0])
        sp, val, psp, pval, pur = _f(r[1]), _f(r[2]), _f(r[3]), _f(r[4]), _f(r[5])
        ro, pro = _roas(val, sp), _roas(pval, psp)
        if ro is None or pro is None or cid not in live_camps or sp < 3000 or psp < 3000 or not (0.6 <= sp / psp <= 1.6) or ro > 0.7 * pro:
            continue
        m = max(0.0, (pval / be - psp) - (val / be - sp)) * 30 / 7
        s_prev, s_now = int(sale.get("prev", 0)), int(sale.get("week", 0))
        sale_note = (f" The week before had {s_prev} sale day{'s' if s_prev != 1 else ''} and this week {s_now}, so part "
                     "of the drop is the sale ending.") if s_prev > s_now else ""
        add("fading_campaign", "campaign", cid, cn(cid),
            f"\"{cn(cid)}\" is fading: ROAS {ro:.2f} this week, {pro:.2f} the week before",
            "Refresh its creative: brief 2-3 new ads on its best angle and check frequency.",
            f"Same spend ({whole(sp, cur)} against {whole(psp, cur)}), {(1 - ro / pro) * 100:.0f}% less return.{sale_note}",
            m, _conf(pur) - (2 if sale_note else 0), {"sale_days_week_before": s_prev, "sale_days_this_week": s_now,"campaign": cn(cid), "spend_7_days": sp, "sales_7_days": val, "roas_7_days": ro,
                            "spend_week_before": psp, "sales_week_before": pval, "roas_week_before": pro,
                            "roas_drop_pct": (1 - ro / pro) * 100, "break_even_roas": be,
                            "profit_after_ads_change_per_month": -m})
    out.sort(key=lambda x: (-x["money_per_month"], -x["confidence"]))
    return out[:MAX_ACTIONS]


# ------------------------------------------------------------------ to the comms agent and the Board
ON_YES = ("It goes on the Meta Ads desk's list on the Board. The change is not made in Meta automatically yet: it is "
          "made in Ads Manager, then the card is marked done.")


def as_items(acts: list[dict], brand: str) -> list[dict]:
    from core.alwayson import comms
    items = []
    for x in acts:
        m = comms.money_score(x["money_per_month"])
        saves = x["losing"] or x["kind"] == "fading_campaign"
        r = {"revenue": 0.0 if saves else m, "cost": m if saves else 0.0, "brand": 2.0,
             "confidence": float(x["confidence"]), "urgency": 7.0 if x["losing"] else 4.0}
        items.append({"id": x["id"], "agent": "Performance analyst", "kind": "change", "needs_yes": True,
                      "you_do_it": False, "on_board": True, "title": x["title"], "rubric": r,
                      "card": {"title": x["title"], "why": x["why"], "happens": ON_YES},
                      "facts": {"brand": brand, "change": x["title"], "what_to_do": x["do"], "why": x["why"],
                                "what_happens_on_a_yes": ON_YES,
                                "money_at_stake_per_month": x["money_per_month"], **x["facts"]}})
    return items


def post_to_board(root: Path, acts: list[dict]) -> dict:
    """One card per change (kind meta_insight: approving hands it to the Meta Ads desk; nothing is sent to Meta by
    this). Yesterday's brief cards that are still waiting and no longer apply are taken off."""
    from core.orchestrator import board
    posted = 0
    for x in acts:
        board.post_card(root, agent="Performance analyst", kind="meta_insight", title=x["title"],
                        why=f"{x['why']} What to do: {x['do']}", module="meta_ads",
                        payload={"action": x["kind"], "level": x["level"], "entity_id": x["entity_id"],
                                 "entity_name": x["entity_name"], "what_to_do": x["do"], **x["facts"],
                                 "money_unit": "a month"},
                        money_at_stake=x["money_per_month"] or None, confidence=str(x["confidence"]),
                        dedupe_key=x["id"], links=[{"label": "Ads Manager", "href": "#manager"}])
        posted += 1
    keep = {x["id"] for x in acts}
    removed = 0
    with board._locked(root):
        st = board._load(root)
        before = len(st["cards"])
        st["cards"] = [c for c in st["cards"] if not (str(c.get("dedupe_key") or "").startswith(BOARD_PREFIX)
                                                      and c.get("stage") == "proposed" and c.get("dedupe_key") not in keep)]
        removed = before - len(st["cards"])
        if removed:
            board._save(root, st)
    return {"posted": posted, "removed": removed}
