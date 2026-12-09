"""Draft the brand's sales calendar from its own data, for the owner to confirm.

    python -m core.connect.calendar_draft clients/brand-01

Why: a creative or campaign that sold well during a sale or festival is not proof it will sell at full price. Every
insight and order day is tagged from this calendar (core/memory/models.py), and the agent may not recommend relaunching
a sale-window winner as an evergreen ad. A missing sale in the calendar is exactly how that mistake slips through.

Evidence used, all from the warehouse (no model):
  1. Meta campaigns whose names say sale, festival or countdown words: the days they actually spent (split into runs,
     because brands reuse a campaign the next year), their spend and their daily budgets.
  2. The store: average discount on orders in the window vs the 60 days before, and orders per day vs before.
  3. The owner's own tracker (inputs/business_tracker/sales_calendar.csv), when there is one.
Runs of the same event family that overlap or sit within GAP_DAYS of each other become one event.

Every row is written as status=draft. The owner confirms, corrects or rejects each one (the agent asks in batches of 5);
confirmed rows are never overwritten by a later draft.
"""

from __future__ import annotations

import re
import sys
from datetime import timedelta
from pathlib import Path

import duckdb
import pandas as pd

from core.memory.warehouse import open_db

GAP_DAYS = 7
# Event families: name -> pattern in campaign names (first match wins). Global ones apply to every brand; each market
# adds its own festivals; a brand adds its own names in inputs/calendar_rules.yaml, e.g.
#   events: [["Founders' week", "founders? week"], ["Monsoon sale", "monsoon"]]
GLOBAL_FAMILIES = [
    ("Black Friday / Cyber Monday", r"bfcm|black friday|cyber monday"),
    ("End of season sale (EOSS)", r"\beoss\b|end of season|season sale|clearance"),
    ("Valentine's Day", r"valentine"),
    ("Women's Day", r"women'?s day"),
    ("Mother's Day", r"mother'?s day"),
    ("Father's Day", r"father'?s day"),
    ("Christmas / holiday", r"christmas|xmas|holiday sale"),
    ("New Year", r"new year"),
    ("Payday sale", r"payday|pay day"),
    ("Anniversary sale", r"anniversary|birthday sale"),
    ("Singles' Day 11.11", r"singles'? day|11\.11"),
]
MARKET_FAMILIES = {
    "india": [
        ("Diwali / festive sale", r"diwali|dhant|dhanteras|festive|deepavali"),
        ("Karwa Chauth", r"karwa|karva"),
        ("Navratri / Dussehra", r"navratri|dussehra|durga"),
        ("Akshaya Tritiya", r"akshaya|akshay"),
        ("Pongal / Sankranti", r"pongal|sankranti|lohri"),
        ("Regional New Year", r"ugadi|vishu|gudi padwa|baisakhi|tamil new year|malayalam new year"),
        ("Raksha Bandhan", r"rakhi|raksha"),
        ("Holi", r"\bholi\b"),
        ("Eid", r"\beid\b"),
        ("Onam", r"\bonam\b"),
        ("Independence / Republic Day sale", r"independence day|republic day"),
    ],
    "us": [
        ("Memorial Day", r"memorial day"), ("Fourth of July", r"4th of july|fourth of july|july 4"),
        ("Labor Day", r"labor day"), ("Prime Day", r"prime day"), ("Halloween", r"halloween"),
        ("Easter", r"easter"), ("Back to school", r"back to school"), ("Thanksgiving", r"thanksgiving"),
    ],
    "uk": [
        ("Boxing Day", r"boxing day"), ("Easter", r"easter"), ("Bank holiday sale", r"bank holiday"),
        ("Halloween", r"halloween"), ("Back to school", r"back to school"),
    ],
    "gulf": [("Ramadan / Eid", r"ramadan|\beid\b"), ("White Friday", r"white friday"), ("National Day", r"national day")],
}
FLASH = ("Flash / deal", r"deal of the day|flash sale|\bsale\b|offer|discount|% off|countdown|hours to go|hours left|days to go|last \d+ days")
SALE_WORDS = r"sale|eoss|bfcm|deal|offer|discount|% off|countdown|hours to go|hours left|days to go|last \d+ days|black friday|clearance"
FAMILIES = [f for v in MARKET_FAMILIES.values() for f in v] + GLOBAL_FAMILIES + [FLASH]  # all markets (tests, no brand)


def market_of(brand_root: Path) -> str:
    """india | us | uk | gulf | global, from connections.yaml calendar.market, else the Brand Brain market."""
    import json
    import yaml
    c = Path(brand_root) / "connections.yaml"
    m = ((yaml.safe_load(c.read_text(encoding="utf-8")) or {}).get("calendar") or {}).get("market") if c.exists() else None
    if not m:
        b = Path(brand_root) / "brand_brain.json"
        bb = json.loads(b.read_text(encoding="utf-8")) if b.exists() else {}
        m = str((bb.get("identity") or bb).get("market") or "global")
    m = m.lower()
    return "india" if m.startswith("india") else next((k for k in MARKET_FAMILIES if m.startswith(k)), "global")


def rules_for(brand_root: Path) -> dict:
    """The owner's calendar answers as rules, applied on every draft (inputs/calendar_rules.yaml):

        events: [["Founders' week", "founders? week"]]      # the brand's own sale names (pattern in campaign names)
        sale_named_campaigns_are_sales: true                 # "when a campaign says sale, it was a sale": confirm those
        typical_discount_pct: [10, 15]                       # used when the ads do not state a number
        gifts:                                               # gift with purchase during these events
          - {events: ["Diwali / festive sale"], min_order: 35000, cost: 1000, what: free silver coin}
        absorb_overlapping: ["Flash / deal"]                 # a deal inside another event is part of that event
    """
    import yaml
    p = Path(brand_root) / "inputs" / "calendar_rules.yaml"
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def families_for(brand_root: Path) -> list[tuple[str, str]]:
    """Brand's own event names first, then its market's festivals, then the global list, then flash sales."""
    own = [tuple(x) for x in (rules_for(brand_root).get("events") or [])]
    return own + MARKET_FAMILIES.get(market_of(brand_root), []) + GLOBAL_FAMILIES + [FLASH]  # specific before general


OFFER_PCT = re.compile(r"(?:flat|up ?to|extra|get|save)?\s*(\d{1,2})\s?%\s?(?:off|discount|flat)?", re.I)
OFFER_WORDS = re.compile(r"\bsale\b|% ?off|\bdiscount|\boffer\b|free (?:gift|coin|shipping)|\bcoin\b|use code|coupon", re.I)


def creative_offers(ws: Path) -> dict[str, dict]:
    """What each ad's creative itself says about the offer, by ad id: the offer scan of the images
    (creative_library/offers/, written by creative-intel/scripts/offer_scan.py) plus the creative library's own labels
    (offer_type / offer_note). Readings only; nothing is guessed here."""
    ws = Path(ws)
    out: dict[str, dict] = {}
    import json
    for p in (ws / "creative_library" / "offers").glob("*.json"):
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("offer_present"):
            out[d["ad_id"]] = d
    man, tags = ws / "creative_library" / "manifest.csv", ws / "creative_library" / "tags"
    if man.exists() and tags.exists():
        tag = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in tags.glob("*.json")}
        for r in pd.read_csv(man, dtype=str).itertuples():
            for f in f"{r.local_files}|{r.poster_files}".split("|"):
                t = tag.get(Path(str(f).strip()).stem)
                if t and t.get("offer_type") not in (None, "none") and r.ad_id not in out:
                    note = t.get("offer_note") or ""
                    pct = [int(m) for m in OFFER_PCT.findall(note) if 5 <= int(m) <= 80]
                    out[r.ad_id] = {"ad_id": r.ad_id, "source": "creative_label", "offer_type": t["offer_type"],
                                    "offer_text": note, "percent_off_max": max(pct) if pct else None}
    return out


def creative_evidence(con, names: list[str], offers: dict[str, dict]) -> dict:
    """Offers printed on the creatives of the event's ads: how many show one, the largest % off, gifts, minimum order."""
    try:
        ads = con.execute("SELECT ad_id, campaign_name FROM raw.meta_creatives").df()
    except duckdb.Error:
        return {}
    ids = set(ads[ads.campaign_name.isin(names)].ad_id)
    seen = [offers[a] for a in ids if a in offers]
    if not seen:
        return {"creatives_read": 0}
    pcts = [int(o["percent_off_max"]) for o in seen if o.get("percent_off_max")]
    gifts = sorted({str(o["gift"]) for o in seen if o.get("gift")})
    mins = sorted({int(o["min_order_value"]) for o in seen if o.get("min_order_value")})
    return {"creatives_with_offer": len(seen), "pct_max": max(pcts) if pcts else None,
            "pct_common": pd.Series(pcts).mode().iloc[0] if pcts else None, "gifts": gifts[:3], "min_orders": mins[:3],
            "example": next((o.get("offer_text") for o in seen if o.get("offer_text")), "")[:120]}


def ad_copy_evidence(con, names: list[str]) -> dict:
    """What the event's own ads said: how many mention an offer, and the % off they state (most common first)."""
    try:
        df = con.execute("SELECT campaign_name, primary_text, headline, description FROM raw.meta_creatives").df()
    except duckdb.Error:
        return {}
    df = df[df.campaign_name.isin(names)]
    if df.empty:
        return {"ads": 0}
    text = (df.primary_text.fillna("") + " " + df.headline.fillna("") + " " + df.description.fillna(""))
    pcts = [int(m) for t in text for m in OFFER_PCT.findall(t) if 5 <= int(m) <= 80]
    counts = pd.Series(pcts).value_counts() if pcts else pd.Series(dtype=int)
    return {"ads": len(df), "offer_ads": int(text.str.contains(OFFER_WORDS).sum()),
            "pct_stated": [int(x) for x in counts.index[:3]], "gift_stated": bool(text.str.contains(r"free (?:gift|coin)|\bcoin\b", case=False).any())}


def family(name: str, families: list[tuple[str, str]] | None = None) -> str | None:
    s = str(name).lower()
    for fam, rx in families or FAMILIES:
        if re.search(rx, s):
            return fam
    return None


def campaign_runs(con, families: list[tuple[str, str]] | None = None) -> pd.DataFrame:
    df = con.execute("""
        SELECT d.campaign_id, n.campaign_name, d.date, d.spend
        FROM meta_daily_insights d
        JOIN (SELECT campaign_id, any_value(campaign_name) campaign_name FROM raw.meta_campaign_daily GROUP BY 1) n USING (campaign_id)
        WHERE d.level = 'campaign' AND d.spend > 0""").df()
    if df.empty:
        return df
    df["family"] = df.campaign_name.map(lambda n: family(n, families))
    df = df[df.family.notna()].sort_values(["campaign_id", "date"])
    df["date"] = pd.to_datetime(df.date)
    df["run"] = (df.groupby("campaign_id").date.diff() > pd.Timedelta(days=GAP_DAYS)).groupby(df.campaign_id).cumsum()
    runs = df.groupby(["campaign_id", "campaign_name", "family", "run"]).agg(start=("date", "min"), end=("date", "max"),
                                                                            spend=("spend", "sum")).reset_index()
    runs["is_sale_name"] = runs.campaign_name.str.lower().str.contains(SALE_WORDS, regex=True)
    return runs


def cluster(runs: pd.DataFrame) -> list[dict]:
    events = []
    for fam, g in runs.sort_values("start").groupby("family"):
        cur = None
        for r in g.itertuples():
            if cur and r.start <= cur["end"] + timedelta(days=GAP_DAYS):
                cur["end"] = max(cur["end"], r.end)
                cur["spend"] += r.spend
                cur["campaigns"].append(r.campaign_name)
                cur["sale_named"] |= bool(r.is_sale_name)
            else:
                if cur:
                    events.append(cur)
                cur = {"family": fam, "start": r.start, "end": r.end, "spend": float(r.spend), "campaigns": [r.campaign_name],
                       "sale_named": bool(r.is_sale_name)}
        if cur:
            events.append(cur)
    return events


def store_evidence(con, start, end) -> dict:
    q = """SELECT count(DISTINCT order_id) AS orders, sum(discount) AS disc, sum(price + discount) AS gross
           FROM orders_enriched WHERE order_date BETWEEN ? AND ?"""
    s, e = start.date(), end.date()
    days = (e - s).days + 1
    win = con.execute(q, [s, e]).fetchone()
    base = con.execute(q, [s - timedelta(days=60), s - timedelta(days=1)]).fetchone()
    out = {"days": days}
    if win[2]:
        out["discount_pct"] = round(100 * float(win[1] or 0) / float(win[2]), 1)
        out["orders_per_day"] = round(win[0] / days, 1)
    if base[2]:
        out["base_discount_pct"] = round(100 * float(base[1] or 0) / float(base[2]), 1)
        out["base_orders_per_day"] = round(base[0] / 60, 1)
    return out


def budgets(con, names: list[str]) -> str:
    try:
        df = con.execute("SELECT campaign_name, daily_budget FROM raw.meta_campaigns").df()
    except duckdb.Error:
        return ""
    df = df[df.campaign_name.isin(names) & df.daily_budget.notna()]
    vals = pd.to_numeric(df.daily_budget, errors="coerce").dropna()
    return f"daily budgets {int(vals.min()):,}-{int(vals.max()):,}" if len(vals) else ""


def draft(brand_root: Path) -> pd.DataFrame:
    brand_root = Path(brand_root)
    con = open_db(str(brand_root / "warehouse.duckdb"), read_only=True)
    try:
        fams = families_for(brand_root)
        rules = rules_for(brand_root)
        events = cluster(campaign_runs(con, fams))
        # A deal that sits inside another event is part of it (owner rule), e.g. a "deal of the day" inside a festival sale.
        absorb = set(rules.get("absorb_overlapping") or [])
        for ev in [e for e in events if e["family"] in absorb]:
            host = next((h for h in events if h is not ev and h["family"] not in absorb
                         and ev["start"] >= h["start"] - timedelta(days=1) and ev["end"] <= h["end"] + timedelta(days=1)), None)
            if host:
                host["campaigns"] += ev["campaigns"]
                host["spend"] += ev["spend"]
                host["sale_named"] |= ev["sale_named"]
                ev["absorbed_into"] = host["family"]
        events = [e for e in events if not e.get("absorbed_into")]
        typical = rules.get("typical_discount_pct")
        offers = creative_offers(brand_root)
        rows = []
        for ev in events:
            st = store_evidence(con, ev["start"], ev["end"])
            uplift = st.get("discount_pct", 0) - st.get("base_discount_pct", st.get("discount_pct", 0))
            names = sorted(set(ev["campaigns"]))
            ads = ad_copy_evidence(con, names)
            cre = creative_evidence(con, names, offers)
            is_sale = ev["sale_named"] or uplift >= 3 or bool(ads.get("pct_stated")) or bool(cre.get("creatives_with_offer"))
            # What the creatives print first ("up to X%"), then the ad copy, then the owner's typical range, then the store.
            if cre.get("pct_common"):
                disc, disc_src = float(cre["pct_common"]), f"creatives (most often printed; up to {cre['pct_max']}%)"
            elif ads.get("pct_stated"):
                disc, disc_src = float(ads["pct_stated"][0]), "ad copy"
            elif is_sale and typical:
                disc, disc_src = float(sum(typical) / len(typical)), "owner typical"
            else:
                disc, disc_src = st.get("discount_pct"), "store orders"
            gift = next((g for g in rules.get("gifts") or [] if ev["family"] in (g.get("events") or [])), None)
            if cre.get("gifts") and cre.get("min_orders"):
                # The creative prints this event's own gift and threshold: that wins over the general rule. The cost stays
                # the owner's figure for that gift type if there is one, else it is left for the owner to give.
                gift = {"what": "; ".join(cre["gifts"]), "min_order": min(cre["min_orders"]),
                        "cost": gift.get("cost") if gift else None, "from": "creatives"}
            auto = bool(rules.get("sale_named_campaigns_are_sales")) and ev["sale_named"]
            evidence = (f"{len(names)} campaign(s), Meta spend {ev['spend']:,.0f}; "
                        + (f"order discount {st['discount_pct']}% vs {st.get('base_discount_pct', '?')}% in the 60 days before; "
                           f"orders/day {st['orders_per_day']} vs {st.get('base_orders_per_day', '?')}; " if "discount_pct" in st else "")
                        + (f"ads: {ads['offer_ads']} of {ads['ads']} mention an offer"
                           + (f", stating {', '.join(str(p) + '%' for p in ads['pct_stated'])}" if ads.get("pct_stated") else "")
                           + ("; ads mention a free gift" if ads.get("gift_stated") else "") + "; " if ads.get("ads") else "")
                        + (f"creatives: {cre['creatives_with_offer']} show an offer"
                           + (f", up to {cre['pct_max']}% (most often {cre['pct_common']}%)" if cre.get("pct_max") else "")
                           + (f", gift: {', '.join(cre['gifts'])}" if cre.get("gifts") else "")
                           + (f", minimum order {', '.join(f'{m:,}' for m in cre['min_orders'])}" if cre.get("min_orders") else "")
                           + (f" (e.g. \"{cre['example']}\")" if cre.get("example") else "") + "; "
                           if cre.get("creatives_with_offer") else "")
                        + budgets(con, names))
            notes = [f"discount from {disc_src}"]
            if gift:
                notes.append(f"{'creatives' if gift.get('from') == 'creatives' else 'owner rule'}: {gift.get('what', 'gift')} "
                             f"(cost {('about ' + str(gift.get('cost'))) if gift.get('cost') else 'unknown: ask the owner'}) "
                             f"on orders above {gift.get('min_order')}")
            notes.append("campaigns: " + " | ".join(names[:6]) + (f" | +{len(names) - 6} more" if len(names) > 6 else ""))
            rows.append({"event_name": f"{ev['family']} {ev['start'].year}", "start_date": ev["start"].date(),
                         "end_date": ev["end"].date(), "event_type": "sale" if is_sale else "festival",
                         "discount_pct": disc, "is_sale": is_sale, "status": "confirmed" if auto else "draft",
                         "source": "meta_campaign_names+ads+store_orders" + ("+owner_rule" if auto else ""),
                         "evidence": evidence.strip("; "), "notes": "; ".join(notes),
                         "gift_min_order": gift.get("min_order") if gift else None, "gift_cost": gift.get("cost") if gift else None})
        tracker = brand_root / "inputs" / "business_tracker" / "sales_calendar.csv"
        if tracker.exists():
            t = pd.read_csv(tracker)
            for r in t.itertuples():
                s, e = pd.to_datetime(r.start).date(), pd.to_datetime(r.end).date()
                fam = family(r.event, fams) or str(r.event)
                twin = [x for x in rows if (x["event_name"].startswith(fam) or family(x["event_name"], fams) == fam)
                        and x["start_date"] <= e + timedelta(days=GAP_DAYS) and s <= x["end_date"] + timedelta(days=GAP_DAYS)]
                note = f"owner tracker: {r.event} {s} to {e} ({r.type})" + (f", {r.notes}" if isinstance(r.notes, str) else "")
                if twin:
                    twin[0]["evidence"] += f"; {note}"
                elif s <= pd.Timestamp.today().date():
                    st = store_evidence(con, pd.Timestamp(s), pd.Timestamp(e))
                    rows.append({"event_name": f"{r.event} {s.year}", "start_date": s, "end_date": e,
                                 "event_type": "sale" if re.search(SALE_WORDS, str(r.event).lower()) else "festival",
                                 "discount_pct": st.get("discount_pct"), "is_sale": bool(re.search(SALE_WORDS, str(r.event).lower())),
                                 "status": "draft", "source": "owner_tracker", "evidence": note, "notes": ""})
    finally:
        con.close()
    if not rows:  # a new brand with no sale or festival found yet: an empty draft, not a crash
        return pd.DataFrame(columns=["event_name", "start_date", "end_date", "event_type", "discount_pct", "is_sale",
                                     "status", "source", "evidence", "notes"])
    out = pd.DataFrame(rows).sort_values("start_date")
    return out.drop_duplicates(["event_name", "start_date"])


def write(brand_root: Path) -> dict:
    """Write inputs/sales_calendar.csv. Rows the owner already confirmed or rejected are kept as they are."""
    brand_root = Path(brand_root)
    new = draft(brand_root)
    path = brand_root / "inputs" / "sales_calendar.csv"
    kept = 0
    if path.exists():
        old = pd.read_csv(path, dtype=str, keep_default_na=False)
        decided = old[old.status.isin(["confirmed", "rejected"])]
        kept = len(decided)
        key = set(zip(decided.event_name, decided.start_date))
        new = new[[(n, str(s)) not in key for n, s in zip(new.event_name, new.start_date)]]
        new = pd.concat([decided, new.astype(str)], ignore_index=True)
    new.to_csv(path, index=False)
    return {"rows": len(new), "kept_owner_decisions": kept, "file": "inputs/sales_calendar.csv"}


if __name__ == "__main__":
    import json
    print(json.dumps(write(Path(sys.argv[1])), indent=2))
