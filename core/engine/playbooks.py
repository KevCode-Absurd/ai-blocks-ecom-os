"""Sale playbooks: for each sale coming up, a dated plan from warm-up to cool-down, with budget steps learned from the
brand's own past sales where it has them.

    from core.engine import playbooks
    playbooks.playbooks(brand_root, today, hist, calendar)     part of GET /api/pacing
    playbooks.pick(brand_root, template_id, on)                POST /api/pacing/playbook {template, on}

Which sales get a playbook (within pacing.playbook_horizon_days):
    1 your calendar      rows of inputs/sales_calendar.csv that have not ended (rejected rows skipped)
    2 expected           a sale your calendar shows in past years, at its next expected date (festival sales follow the
                         festival's own date, the rest move one year on). Labelled: add it to the calendar to confirm.
    3 picked templates   generic templates the brand picked (inputs/sale_playbooks.yaml: picked: [diwali, bfcm]); every
                         template is listed so the owner can pick one.

Phases, relative to the sale's first day (S) and last day (E):
    warm-up      S-7 .. S-1     launch   S .. S+1      peak   S+2 .. E-2
    last chance  E-1 .. E       cool-down E+1 .. E+5
Budget multiplier per phase = median over the brand's past sales of the same kind of (average daily spend in the phase /
average daily spend in the 4 weeks before the warm-up). With no past sale of that kind it uses the pack default and says
"default". Everything here is a proposal; nothing changes a budget.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yaml

PHASES = ("warm_up", "launch", "peak", "last_chance", "cool_down")
PHASE_LABEL = {"warm_up": "Pre-sale warm-up", "launch": "Launch", "peak": "Peak", "last_chance": "Last chance",
               "cool_down": "Cool-down"}
DEFAULT_MULT = {"warm_up": 1.2, "launch": 1.8, "peak": 1.4, "last_chance": 1.8, "cool_down": 0.8}
WARM, COOL = 7, 5

# Public festival dates (main day). Check your local calendar: regional dates can differ by a day.
FESTIVAL_DAYS = {
    "diwali": {2023: "2023-11-12", 2024: "2024-11-01", 2025: "2025-10-20", 2026: "2026-11-08", 2027: "2027-10-29", 2028: "2028-10-17"},
    "dhanteras": {2023: "2023-11-10", 2024: "2024-10-29", 2025: "2025-10-18", 2026: "2026-11-06", 2027: "2027-10-27", 2028: "2028-10-15"},
    "akshaya_tritiya": {2023: "2023-04-22", 2024: "2024-05-10", 2025: "2025-04-30", 2026: "2026-04-19", 2027: "2027-05-09", 2028: "2028-04-27"},
}


def _thanksgiving(y: int) -> date:
    d = date(y, 11, 1)
    first_thu = d + timedelta(days=(3 - d.weekday()) % 7)
    return first_thu + timedelta(days=21)


def _festival(key: str, before: int, after: int):
    def f(y: int):
        d = FESTIVAL_DAYS[key].get(y)
        if not d:
            return None
        day = date.fromisoformat(d)
        return day - timedelta(days=before), day + timedelta(days=after)
    return f


# Generic templates (the brand picks). Each: id, name, the words that find it in a calendar, default window by year.
TEMPLATES = [
    {"id": "diwali", "name": "Diwali / festive sale", "pattern": r"diwali|deepavali|festive", "festival": "diwali",
     "window": _festival("diwali", 16, 1), "what": "The biggest gifting and buying window of the year in India."},
    {"id": "dhanteras", "name": "Dhanteras", "pattern": r"dhant|dhanteras", "festival": "dhanteras",
     "window": _festival("dhanteras", 3, 0), "what": "The day to buy gold, silver and things for the home."},
    {"id": "wedding_season", "name": "Wedding season", "pattern": r"wedding|shaadi|bridal",
     "window": lambda y: (date(y, 11, 20), date(y, 12, 15)), "what": "Winter wedding dates: gifting and bridal buying."},
    {"id": "bfcm", "name": "Black Friday / Cyber Monday", "pattern": r"bfcm|black friday|cyber monday",
     "window": lambda y: (_thanksgiving(y) + timedelta(days=1), _thanksgiving(y) + timedelta(days=4)),
     "what": "Friday after US Thanksgiving to the Monday after."},
    {"id": "eoss", "name": "End-of-season sale", "pattern": r"\beoss\b|end of season|season sale|clearance",
     "window": lambda y: (date(y, 7, 1), date(y, 7, 15)), "what": "Clear the season's stock before the new range."},
    {"id": "valentines", "name": "Valentine's Day", "pattern": r"valentine",
     "window": lambda y: (date(y, 2, 5), date(y, 2, 14)), "what": "Gifting for partners; orders must arrive by the 14th."},
    {"id": "akshaya_tritiya", "name": "Akshaya Tritiya", "pattern": r"akshaya|akshay", "festival": "akshaya_tritiya",
     "window": _festival("akshaya_tritiya", 10, 0), "what": "An auspicious day to buy gold."},
]
TPL = {t["id"]: t for t in TEMPLATES}


def family(name: str) -> str:
    return re.sub(r"\s*\(?\d{4}\)?\s*$", "", str(name)).strip()


def template_of(name: str) -> dict | None:
    n = str(name).lower()
    return next((t for t in TEMPLATES if re.search(t["pattern"], n)), None)


def picked(root: Path) -> dict:
    p = Path(root) / "inputs" / "sale_playbooks.yaml"
    d = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
    return {"picked": [x for x in (d.get("picked") or []) if x in TPL], "dates": d.get("dates") or {}}


def pick(root: Path, template_id: str, on: bool, by: str = "owner") -> dict:
    """Turn one generic template on or off for this brand (inputs/sale_playbooks.yaml)."""
    if template_id not in TPL:
        raise ValueError(f"unknown template {template_id!r}: use one of {', '.join(TPL)}")
    p = Path(root) / "inputs" / "sale_playbooks.yaml"
    d = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
    cur = [x for x in (d.get("picked") or []) if x in TPL]
    cur = sorted(set(cur) | {template_id}) if on else [x for x in cur if x != template_id]
    d["picked"] = cur
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# Sale playbook templates this brand uses (the Pacing screen). Dates can be set per template:\n"
                 "#   dates: {wedding_season: {start: 2026-11-20, end: 2026-12-15}}\n"
                 + yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    return {"picked": cur, "file": "inputs/sale_playbooks.yaml", "by": by}


# ------------------------------------------------------------------ learning from past sales

def _events(cal: pd.DataFrame | None) -> pd.DataFrame:
    if cal is None or cal.empty:
        return pd.DataFrame(columns=["event_name", "start", "end", "family", "status", "is_sale", "discount_pct", "gift"])
    c = cal.copy()
    if "status" in c:
        c = c[c.status.astype(str).str.lower() != "rejected"]
    c["start"] = pd.to_datetime(c.start_date, errors="coerce").dt.date
    c["end"] = pd.to_datetime(c.end_date, errors="coerce").dt.date
    c = c.dropna(subset=["start", "end"])
    c["family"] = c.event_name.map(family)
    c["status"] = c.get("status", "confirmed")
    c["is_sale"] = c.get("is_sale", True)
    c["is_sale"] = c.is_sale.astype(str).str.lower().isin(["true", "1", "yes"])
    c["discount_pct"] = pd.to_numeric(c.get("discount_pct"), errors="coerce")
    c["gift"] = c.get("gift_min_order").notna() if "gift_min_order" in c else False
    return c


def _phase_days(s: date, e: date) -> dict[str, tuple[date, date]]:
    n = (e - s).days + 1
    out = {"warm_up": (s - timedelta(days=WARM), s - timedelta(days=1)),
           "launch": (s, min(e, s + timedelta(days=1))),
           "last_chance": (max(s, e - timedelta(days=1)), e),
           "cool_down": (e + timedelta(days=1), e + timedelta(days=COOL))}
    if n > 4:
        out["peak"] = (s + timedelta(days=2), e - timedelta(days=2))
    return out


def learn(hist: pd.DataFrame, past: pd.DataFrame) -> dict:
    """Budget multipliers per phase from the brand's past sales of one kind."""
    ratios: dict[str, list[float]] = {p: [] for p in PHASES}
    roas: dict[str, list[float]] = {p: [] for p in PHASES}
    used = []
    for e in past.itertuples():
        b0, b1 = pd.Timestamp(e.start) - pd.Timedelta(days=WARM + 28), pd.Timestamp(e.start) - pd.Timedelta(days=WARM + 1)
        base = hist.spend[(hist.index >= b0) & (hist.index <= b1)]
        if len(base) < 14 or base.mean() <= 0:
            continue
        got = False
        for ph, (a, b) in _phase_days(e.start, e.end).items():
            x = hist[(hist.index >= pd.Timestamp(a)) & (hist.index <= pd.Timestamp(b))]
            if len(x) and x.spend.sum() > 0:
                ratios[ph].append(float(x.spend.mean() / base.mean()))
                roas[ph].append(float(x.revenue.sum() / x.spend.sum()))
                got = True
        if got:
            used.append(e.event_name)
    out = {}
    for ph in PHASES:
        if ratios[ph]:
            out[ph] = {"mult": round(float(pd.Series(ratios[ph]).median()), 2), "from": "learned", "n": len(ratios[ph]),
                       "store_roas": round(float(pd.Series(roas[ph]).median()), 2)}
        else:
            src = "peak" if ph == "peak" and ratios["launch"] else None
            out[ph] = ({"mult": round(float(pd.Series(ratios["launch"]).median()), 2), "from": "learned (launch days)", "n": 0}
                       if src else {"mult": DEFAULT_MULT[ph], "from": "default", "n": 0})
    return {"phases": out, "past_sales": used}


# ------------------------------------------------------------------ which sales are coming

def _expected(ev: pd.DataFrame, today: date, horizon: int) -> list[dict]:
    """The next date of each sale the brand ran before, when the calendar does not already have it."""
    out = []
    sales = ev[ev.is_sale & ev.status.astype(str).str.lower().eq("confirmed")]
    for fam, g in sales.groupby("family"):
        if (ev[(ev.family == fam)].end >= today).any():
            continue
        last = g.sort_values("start").iloc[-1]
        n = max(1, int(pd.Series([(r.end - r.start).days for r in g.itertuples()]).median()) + 1)
        t = template_of(fam)
        nxt = None
        if t and t.get("festival"):
            offs = []
            for r in g.itertuples():
                d = FESTIVAL_DAYS[t["festival"]].get(r.start.year)
                if d:
                    offs.append((r.start - date.fromisoformat(d)).days)
            off = int(pd.Series(offs).median()) if offs else -7
            for y in (today.year, today.year + 1):
                d = FESTIVAL_DAYS[t["festival"]].get(y)
                if d and y > last.start.year:
                    s = date.fromisoformat(d) + timedelta(days=off)
                    if s + timedelta(days=n - 1) >= today:
                        nxt = s
                        break
        else:
            s = last.start
            while s + timedelta(days=n - 1) < today or s <= last.start:
                try:
                    s = s.replace(year=s.year + 1)
                except ValueError:
                    s = s + timedelta(days=365)
            nxt = s
        if nxt and (nxt - today).days <= horizon:
            out.append({"name": f"{fam} {nxt.year}", "family": fam, "start": nxt, "end": nxt + timedelta(days=n - 1),
                        "source": "expected", "source_label": "Expected from your past sales: add it to the calendar to confirm",
                        "template": t["id"] if t else None})
    return out


def upcoming(root: Path, cal: pd.DataFrame | None, today: date, horizon: int) -> list[dict]:
    ev = _events(cal)
    out = []
    for r in ev[(ev.end >= today) & (ev.start <= today + timedelta(days=horizon))].itertuples():
        t = template_of(r.event_name)
        out.append({"name": r.event_name, "family": r.family, "start": r.start, "end": r.end, "source": "calendar",
                    "source_label": "Your calendar" + ("" if str(r.status).lower() == "confirmed" else " (draft)"),
                    "template": t["id"] if t else None, "discount_pct": None if pd.isna(r.discount_pct) else float(r.discount_pct)})
    out += _expected(ev, today, horizon)
    pk = picked(root)
    for tid in pk["picked"]:
        t = TPL[tid]
        if any(x.get("template") == tid for x in out):
            continue
        dd = pk["dates"].get(tid) or {}
        win = None
        if dd.get("start") and dd.get("end"):
            win = (pd.Timestamp(dd["start"]).date(), pd.Timestamp(dd["end"]).date())
        else:
            for y in (today.year, today.year + 1):
                w = t["window"](y)
                if w and w[1] >= today:
                    win = w
                    break
        if win and (win[0] - today).days <= horizon:
            out.append({"name": f"{t['name']} {win[0].year}", "family": t["name"], "start": win[0], "end": win[1],
                        "source": "template", "source_label": "Template you picked (default dates; set your own in inputs/sale_playbooks.yaml)",
                        "template": tid})
    return sorted(out, key=lambda x: x["start"])


# ------------------------------------------------------------------ the playbook

def _past_for(ev: pd.DataFrame, sale: dict, today: date) -> pd.DataFrame:
    past = ev[(ev.end < today) & ev.is_sale]
    t = TPL.get(sale.get("template") or "")
    if t:
        m = past[past.event_name.str.lower().str.contains(t["pattern"], regex=True, na=False)]
    else:
        m = past[past.family == sale["family"]]
    return m


def steps(sale: dict, mult: dict, base_day: float, typical: dict) -> list[dict]:
    s, e = sale["start"], sale["end"]
    ph = _phase_days(s, e)

    def money(p):
        return round(base_day * mult[p]["mult"]) if base_day else None

    def tag(p):
        m = mult[p]
        return f"x{m['mult']:.2f} ({'your past sales' if m['from'].startswith('learned') else 'default'})"

    offer = (f"{typical['discount']:.0f}% off" if typical.get("discount") else "the offer depth") + (
        ", and the gift with purchase you ran before" if typical.get("gift") else "")
    out = [
        {"date": s - timedelta(days=21), "phase": "prep", "kind": "offer", "text": f"Decide the offer: {offer}, the codes, the minimum order and the end time."},
        {"date": s - timedelta(days=14), "phase": "prep", "kind": "creative",
         "text": "Brief the sale creatives: launch, product, reviews and countdown (48 hours and 24 hours left). Fresh hooks, not last year's."},
        {"date": s - timedelta(days=10), "phase": "prep", "kind": "check",
         "text": "Build the sale product set from products in stock with healthy margin (the Stock screen). Drop sold-out and low-cover products."},
        {"date": ph["warm_up"][0], "phase": "warm_up", "kind": "budget", "mult": mult["warm_up"]["mult"], "daily_spend": money("warm_up"),
         "text": f"Warm-up: launch the pre-sale and teaser ads now so they leave learning before launch. Budget {tag('warm_up')}."},
        {"date": s - timedelta(days=3), "phase": "warm_up", "kind": "check",
         "text": "Check the site: prices, codes, stock of the hero products, checkout and delivery dates."},
        {"date": s, "phase": "launch", "kind": "budget", "mult": mult["launch"]["mult"], "daily_spend": money("launch"),
         "text": f"Launch: switch on the offer creatives, raise budgets in 20% steps to {tag('launch')}."},
    ]
    if "peak" in ph:
        out.append({"date": ph["peak"][0], "phase": "peak", "kind": "budget", "mult": mult["peak"]["mult"], "daily_spend": money("peak"),
                    "text": f"Peak: hold budgets near {tag('peak')}; move money to the ad sets with the best profit, no other edits."})
    out += [
        {"date": ph["last_chance"][0], "phase": "last_chance", "kind": "budget", "mult": mult["last_chance"]["mult"],
         "daily_spend": money("last_chance"), "text": f"Last chance: countdown creatives (48 and 24 hours left), budget {tag('last_chance')}."},
        {"date": e, "phase": "last_chance", "kind": "creative", "text": "Sale ends tonight: switch the sale ads off at the end time; turn the evergreen ads back on."},
        {"date": ph["cool_down"][0], "phase": "cool_down", "kind": "budget", "mult": mult["cool_down"]["mult"], "daily_spend": money("cool_down"),
         "text": f"Cool-down: budgets back toward normal, {tag('cool_down')} for {COOL} days. Bid caps go back to the cost cap."},
        {"date": e + timedelta(days=7), "phase": "cool_down", "kind": "check",
         "text": "Review: spend and profit against this plan. Sale-window winners stay sale-only; do not relaunch them as evergreen ads."},
    ]
    for x in out:
        x["date"] = str(x["date"])
    return sorted(out, key=lambda x: x["date"])


RULES = [
    {"id": "wider_kill", "text": "Wider kill line during the sale: judge sale ads on 48 hours, not 24, and pause only when ROAS stays "
                                 "under 0.8x break-even for two days. Sale traffic converts late."},
    {"id": "learning", "text": "Learning phase: launch sale ad sets in the warm-up so they leave learning before the launch. "
                               "Budget changes stay at 20% a step; no edits to creatives or audiences on peak days."},
    {"id": "bid_cap", "text": "A bid cap only for the sale window (the bid ladder's sale rung); back to the cost cap when it ends."},
    {"id": "sale_only", "text": "A creative that won during the sale is a sale winner, not proof it works at full price: keep it sale-only."},
    {"id": "stock", "text": "No budget behind products that are sold out or will sell out before the sale ends (the Stock screen)."},
]


def playbooks(root: Path, today: date, hist: pd.DataFrame, cal: pd.DataFrame | None, horizon: int = 120) -> dict:
    ev = _events(cal)
    t = pd.Timestamp(today)
    base = hist.spend[(hist.index >= t - pd.Timedelta(days=28)) & (hist.index < t)] if len(hist) else pd.Series(dtype=float)
    base_day = float(base.mean()) if len(base) else 0.0
    items, tickets = [], []
    for i, sale in enumerate(upcoming(root, cal, today, horizon), start=1):
        past = _past_for(ev, sale, today)
        lr = learn(hist, past) if len(hist) else {"phases": {p: {"mult": DEFAULT_MULT[p], "from": "default", "n": 0} for p in PHASES}, "past_sales": []}
        typical = {"discount": float(past.discount_pct.median()) if len(past) and past.discount_pct.notna().any() else sale.get("discount_pct"),
                   "gift": bool(past.gift.any()) if len(past) else False}
        st = steps(sale, lr["phases"], base_day, typical)
        learned = any(v["from"].startswith("learned") for v in lr["phases"].values())
        pid = f"PB{i:02d}"
        item = {"id": pid, "name": sale["name"], "start": str(sale["start"]), "end": str(sale["end"]),
                "days_to_start": (sale["start"] - today).days, "source": sale["source"], "source_label": sale["source_label"],
                "template": sale.get("template"), "learned": learned, "past_sales": lr["past_sales"],
                "learned_label": (f"Budget steps learned from {len(lr['past_sales'])} of your past sales: " + ", ".join(lr["past_sales"][-4:]))
                if learned else "No past sale of this kind in your data: budget steps are the pack defaults, not your own.",
                "base_daily_spend": round(base_day), "phases": [{"id": p, "label": PHASE_LABEL[p], **lr["phases"][p]} for p in PHASES],
                "steps": st, "rules": RULES, "typical_offer": typical}
        items.append(item)
        sched = [{"date": x["date"], "phase": x["phase"], "multiplier": x["mult"], "daily_spend": x.get("daily_spend")}
                 for x in st if x["kind"] == "budget"]
        tickets.append({"ticket_id": f"T-{today}-S{i:02d}", "level": "account", "entity_id": pid, "entity_name": f"Sale plan: {sale['name']}",
                        "action": "sale_budget_plan", "rule": "sale_playbook", "proposal_only": True, "dry_run": True,
                        "override_allowed": True, "confidence": "medium" if learned else "low", "schedule": sched,
                        "why": f"{sale['name']} starts {sale['start']}. Budget steps from warm-up to cool-down "
                               + ("learned from your past sales." if learned else "at the pack defaults (no past sale of this kind)."),
                        "rollback_trigger": "ROAS under break-even for two days in the sale: back to the normal budget.",
                        "undo_text": "Keep the normal budgets."})
    pk = picked(root)
    tpls = []
    for tp in TEMPLATES:
        nxt = None
        for y in (today.year, today.year + 1):
            w = tp["window"](y)
            if w and w[1] >= today:
                nxt = w
                break
        tpls.append({"id": tp["id"], "name": tp["name"], "what": tp["what"], "picked": tp["id"] in pk["picked"],
                     "next_start": str(nxt[0]) if nxt else None, "next_end": str(nxt[1]) if nxt else None,
                     "in_your_calendar": bool(len(ev) and ev.event_name.str.lower().str.contains(tp["pattern"], regex=True, na=False).any())})
    return {"playbooks": items, "templates": tpls, "phase_defaults": DEFAULT_MULT, "tickets": tickets,
            "horizon_days": horizon}
