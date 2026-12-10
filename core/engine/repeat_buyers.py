"""Repeat buyers: collectors and gifters, with email and WhatsApp sequences and send approval (Retention Desk, 10 Dec).

Two segments from the store's own order data (the same sources the retention desk reads for replenishment: warehouse
main.orders_enriched first, else inputs/order_lines.csv, plus order tags from inputs/orders.csv):

    collectors   2 or more orders, or 2 or more pieces from the same product line (product_group, product_type,
                 collection or category). Their next message features new or matching pieces in that line and is timed
                 off their own gap between orders (the store's gap, else a default, when they have only one order).
    gifters      orders that look like gifts: a gift note or message, gift wrap, a gift tag, an is_gift flag, a ship-to
                 name or address that differs from the billing one, or 2 or more orders placed in the weeks before
                 known gifting occasions. Occasion dates come from core/templates/retention/gifting_occasions.json by
                 market, plus the brand's own sales calendar.

Two flows, each with an email sequence and a WhatsApp sequence:
    collector_next_piece   the next piece in the line they collect, at their usual time
    gifter_occasion        a thank-you after delivery, a reminder before the same date next year, and one before the
                           next big gifting occasion in the brand's market

Rules:
  - AI writes all copy (core/engine/ai_writer.write_checked); the Brand Brain only checks facts and voice. With no
    model reachable the channel says "needs the writer". There is no fixed template copy here.
  - Nothing is sent. "Ask to send" posts one Board card (kind retention_send, deduped per flow, segment, channel and
    day). "Push as draft" goes through retention_desk.push_to_platform with confirm=True: Klaviyo gets a draft flow
    (and a draft campaign for dated steps), WhatsApp gets templates submitted for Meta's review.
  - Customers are never shown in full: a short masked reference only, never an email address or phone number. Names
    and addresses are compared to spot gifts and never kept or returned.
  - Brand wall: no brand names in this file. No em dashes in any string.
"""

from __future__ import annotations

import csv
import hashlib
import re
import statistics
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from core.engine import brand_brain, desk_common
from core.engine import retention_desk as rd

REPEAT_FLOW_KEYS = ("collector_next_piece", "gifter_occasion")
SEGMENT_FOR = {"collector_next_piece": "collectors", "gifter_occasion": "gifters"}
REPEAT_DIR = "repeat_buyers"
OCCASIONS_TEMPLATE = ("retention", "gifting_occasions.json")
CHANNELS = ("email", "whatsapp")
ASK_CHANNELS = ("email", "whatsapp", "both")

COLLECTOR_LEAD_DAYS = 3          # message a few days before their usual time, not after it
DEFAULT_COLLECTOR_GAP = 60       # days, when neither the customer nor the store has a repeat gap to go on
MIN_GAP_DAYS = rd.MIN_GAP_DAYS   # a second order within 3 days is a split order, not a repeat
SAMPLE_SIZE = 8
WEAK_GIFT_ORDERS = 2             # orders in pre-occasion windows needed when there is no other gift signal

WA_OPT_IN_NOTE = ("WhatsApp needs opt-in: send these only to customers who agreed to get WhatsApp messages from the "
                  "brand, and give every marketing message a way to stop.")
WA_UTILITY_NOTE = ("Utility templates are for the customer's own order only. No promotion, no product push and no "
                   "shop link, or Meta moves them to marketing (and may reject them).")
NEEDS_WRITER = ("Needs the writer: AI writing was not reachable ({why}). Pick a model for \"Writing emails, pages and "
                "ads\" on the Models screen, then press Write with AI. No copy was made up in its place.")

_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
_PROMO_RE = re.compile(r"(?i)\b(shop|buy|order now|new arrivals?|collection|sale|offer|discount|deal|% off|code|"
                       r"limited|exclusive|browse|explore our|check out our|treat yourself)\b")
_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_PHONE_RE = re.compile(r"^\+?[\d\s().-]{7,}$")

# ------------------------------------------------------------------ the two flows

BLUEPRINTS: dict[str, dict] = {
    "collector_next_piece": {
        "name": "Collectors: the next piece",
        "segment": "collectors",
        "goal": "Bring collectors back for the next piece in the line they already buy, at the time they usually "
                "come back.",
        "trigger": {"type": "metric", "metric": "Placed Order"},
        "filters": ["Only people in the Collectors segment (2 or more orders, or 2 or more pieces from one line)"],
        "exit_conditions": ["Places an order"],
        "email": [
            {"step": 1, "key": "next_piece", "timing": "gap",
             "goal": "Show new arrivals or matching pieces in the line they collect, just before their usual time to "
                     "buy again."},
            {"step": 2, "key": "complete_the_set", "timing": "after", "days": 5,
             "condition": "Has not ordered since the last message",
             "goal": "Show how one matching piece goes with what they already own."},
        ],
        "whatsapp": [
            {"step": 1, "key": "next_piece", "timing": "gap", "extra_days": 1, "category": "MARKETING",
             "vars": ["first name", "the product line they collect"],
             "goal": "A short, friendly note that new or matching pieces in their line are in."},
            {"step": 2, "key": "last_look", "timing": "after", "days": 6, "category": "MARKETING",
             "condition": "Has not ordered and did not reply",
             "vars": ["first name"],
             "goal": "One last short nudge to see the pieces that match their line. No pressure."},
        ],
    },
    "gifter_occasion": {
        "name": "Gifters: the next occasion",
        "segment": "gifters",
        "goal": "Thank people who buy gifts, then help them plan the next gift before the date, not after it.",
        "trigger": {"type": "metric", "metric": "Placed Order"},
        "filters": ["Only orders that look like gifts (tag gift orders in the store, for example with a 'gift' tag, "
                    "so the platform can filter on it)"],
        "exit_conditions": [],
        "email": [
            {"step": 1, "key": "thank_you", "timing": "delivery",
             "goal": "Thank them once the gift should have arrived. No selling: a warm note, with at most one soft "
                     "button back to the store (email needs one clear button)."},
            {"step": 2, "key": "same_date", "timing": "anniversary",
             "goal": "Remind them the same date from last year is coming up, with time to plan."},
            {"step": 3, "key": "next_occasion", "timing": "occasion", "campaign": True,
             "goal": "Help them plan a gift for the next big occasion, before the rush."},
        ],
        "whatsapp": [
            {"step": 1, "key": "thank_you", "timing": "delivery", "category": "UTILITY", "vars": ["first name"],
             "goal": "A short thank-you about their order once it should have arrived. Utility: about the order "
                     "only, no promotion, no product, no link."},
            {"step": 2, "key": "same_date", "timing": "anniversary", "category": "MARKETING", "vars": ["first name"],
             "goal": "A gentle reminder that the date they bought a gift for last year is coming up."},
            {"step": 3, "key": "next_occasion", "timing": "occasion", "category": "MARKETING",
             "vars": ["first name", "the occasion name"],
             "goal": "A short note to plan the gift for the next big occasion in time."},
        ],
    },
}


# ------------------------------------------------------------------ small helpers

def _dir(root: Path) -> Path:
    return rd._desk(Path(root)) / REPEAT_DIR


def _check_key(flow_key: str) -> str:
    k = str(flow_key or "").strip()
    if k not in REPEAT_FLOW_KEYS:
        raise ValueError(f"Unknown repeat buyer flow '{k}'. Pick one of: {', '.join(REPEAT_FLOW_KEYS)}.")
    return k


def mask_customer(raw) -> str:
    """A short reference the owner can show on screen. Never a full email address or phone number."""
    s = str(raw or "").strip()
    if not s:
        return "Customer"
    if _EMAIL_RE.fullmatch(s) or "@" in s:
        local, _, dom = s.partition("@")
        tld = dom.rsplit(".", 1)[-1] if "." in dom else ""
        return f"{local[:1]}***@***.{tld}" if tld else f"{local[:1]}***@***"
    if _PHONE_RE.match(s) and sum(ch.isdigit() for ch in s) >= 7:
        return "phone ending " + "".join(ch for ch in s if ch.isdigit())[-2:]
    tail = re.sub(r"[^A-Za-z0-9]", "", s)[-4:]
    if len(s) <= 6 or not tail:
        return "Customer #" + hashlib.sha256(s.encode("utf-8")).hexdigest()[:4]
    return f"Customer ...{tail}"


def _truthy(v) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "yes", "y", "t")


def _norm(v) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", str(v or "").lower())).strip()


def _day(v) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _fmt(d: date | None) -> str:
    return d.isoformat() if d else ""


def _nice(d: date | None) -> str:
    return f"{d.day} {d.strftime('%b %Y')}" if d else ""


# ------------------------------------------------------------------ occasions

def occasions_template() -> dict:
    return desk_common.load_template_json(*OCCASIONS_TEMPLATE)


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month = (h + el - 7 * m + 114) // 31
    day = ((h + el - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _occasion_date(occ: dict, year: int, by_key: dict) -> date | None:
    rule = occ.get("rule") or {}
    t = rule.get("type")
    try:
        if t == "fixed":
            return date(year, int(rule["month"]), int(rule["day"]))
        if t == "nth_weekday":
            first = date(year, int(rule["month"]), 1)
            wd = _WEEKDAYS[str(rule.get("weekday") or "sunday").lower()]
            d = first + timedelta(days=(wd - first.weekday()) % 7)
            return d + timedelta(weeks=int(rule.get("n") or 1) - 1)
        if t == "easter":
            return _easter(year) + timedelta(days=int(rule.get("offset_days") or 0))
        if t == "dated":
            return next((d for d in (_day(x) for x in rule.get("dates") or []) if d and d.year == year), None)
        if t == "relative":
            base = by_key.get(str(rule.get("to") or ""))
            bd = _occasion_date(base, year, by_key) if base else None
            return bd + timedelta(days=int(rule.get("offset_days") or 0)) if bd else None
    except (KeyError, ValueError, TypeError):
        return None
    return None


def market_occasions(root: Path, market: str, start: date, end: date) -> list[dict]:
    """Every gifting occasion between start and end for this market, plus the brand's own festival dates."""
    tpl = occasions_template()
    markets = tpl.get("markets") or {}
    m = markets.get(market) or markets.get("global") or {}
    occs = [o for o in m.get("occasions") or [] if isinstance(o, dict)]
    by_key = {o.get("key"): o for o in occs}
    out: list[dict] = []
    for year in range(start.year, end.year + 1):
        for o in occs:
            d = _occasion_date(o, year, by_key)
            if d and start <= d <= end:
                out.append({"key": o.get("key"), "name": o.get("name"), "date": d,
                            "lead_days": int(o.get("lead_days") or 14), "check_yearly": bool(o.get("check_yearly")),
                            "source": f"core/templates/retention/gifting_occasions.json ({market})"})
    try:
        for ev in rd._occasions(root, start, end):
            if str(ev.get("type") or "").lower() not in ("festival", "other"):
                continue
            d = _day(ev.get("date"))
            name = rd._clean(ev.get("name"))
            if d and name and not any(x["date"] == d and _norm(x["name"]) == _norm(name) for x in out):
                out.append({"key": re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_"), "name": name, "date": d,
                            "lead_days": 14, "check_yearly": False, "source": ev.get("source") or "sales calendar"})
    except Exception:
        pass
    return sorted(out, key=lambda x: x["date"])


def _market(kit: dict) -> str:
    j = str(kit.get("jurisdiction") or "global")
    return j if j in (occasions_template().get("markets") or {}) else "global"


# ------------------------------------------------------------------ order data

_OPTIONAL = ("product_group", "product_type", "collection", "category", "gift_note", "gift_message", "gift_wrap",
             "is_gift", "note", "order_note", "tags", "shipping_name", "billing_name", "shipping_address",
             "billing_address", "shipping_postal", "billing_postal", "ship_to_key", "bill_to_key")


def _line_of(r: dict) -> str:
    for k in ("product_group", "collection", "product_type", "category"):
        v = rd._clean(r.get(k) or "")
        if v:
            return v
    return ""


def _order_tags(root: Path) -> dict[str, str]:
    """Order-level tags from inputs/orders.csv (order id or name -> tags), when the store export has them."""
    path = Path(root) / "inputs" / "orders.csv"
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    try:
        with path.open(encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                tags = str(r.get("tags") or "").strip()
                if not tags:
                    continue
                for k in ("order_id", "order_name", "name"):
                    v = str(r.get(k) or "").strip().lstrip("#")
                    if v:
                        out[v] = tags
    except (OSError, csv.Error):
        return {}
    return out


def _warehouse_rows(root: Path) -> list[dict] | None:
    con = rd._duck(root)
    if con is None:
        return None
    try:
        if not rd._has_table(con, "main", "orders_enriched"):
            return None
        cols = {str(r[0]) for r in con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema='main' "
            "AND table_name='orders_enriched'").fetchall()}
        if not {"customer_key", "order_date"} <= cols:
            return None
        extra = [c for c in _OPTIONAL if c in cols]   # names come from a fixed list, never from data
        sel = ["customer_key", "order_date",
               "order_id" if "order_id" in cols else "NULL AS order_id",
               "coalesce(nullif(product_name, ''), sku)" if "sku" in cols else "product_name",
               "quantity" if "quantity" in cols else "1 AS quantity",
               "coalesce(returned, false)" if "returned" in cols else "false", *extra]
        rows = con.execute(f"SELECT {', '.join(sel)} FROM main.orders_enriched WHERE customer_key IS NOT NULL "
                           "AND customer_key <> ''").fetchall()
    except Exception:
        return None
    finally:
        try:
            con.close()
        except Exception:
            pass
    keys = ["cust", "day", "order_id", "product", "qty", "returned", *extra]
    return [dict(zip(keys, r)) for r in rows]


def _csv_rows(root: Path) -> list[dict] | None:
    path = Path(root) / "inputs" / "order_lines.csv"
    if not path.is_file():
        return None
    out: list[dict] = []
    try:
        with path.open(encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                row = {"cust": str(r.get("customer_id") or r.get("customer_key") or "").strip(),
                       "day": str(r.get("order_ts") or r.get("order_date") or "")[:10],
                       "order_id": str(r.get("order_id") or "").strip(),
                       "product": str(r.get("product_name") or r.get("sku") or "").strip(),
                       "qty": r.get("quantity") or 1, "returned": _truthy(r.get("returned"))}
                for k in _OPTIONAL:
                    if r.get(k) not in (None, ""):
                        row[k] = r.get(k)
                out.append(row)
    except (OSError, csv.Error):
        return None
    return out


def _gift_signals(r: dict) -> list[str]:
    """Why one order line looks like a gift. Names and addresses are compared here and never kept."""
    sig: list[str] = []
    if rd._clean(r.get("gift_note") or r.get("gift_message") or ""):
        sig.append("gift note")
    note = f"{r.get('note') or ''} {r.get('order_note') or ''}".lower()
    if re.search(r"\bgift", note) and "gift note" not in sig:
        sig.append("gift note")
    if _truthy(r.get("gift_wrap")):
        sig.append("gift wrap")
    if _truthy(r.get("is_gift")):
        sig.append("marked as a gift")
    tags = [t.strip().lower() for t in re.split(r"[,|;]", str(r.get("tags") or "")) if t.strip()]
    if any("gift" in t for t in tags):
        sig.append("gift tag")
    for a, b, label in (("shipping_name", "billing_name", "sent to a different name"),
                        ("shipping_address", "billing_address", "sent to a different address"),
                        ("shipping_postal", "billing_postal", "sent to a different address"),
                        ("ship_to_key", "bill_to_key", "sent to a different address")):
        x, y = _norm(r.get(a)), _norm(r.get(b))
        if x and y and x != y and label not in sig:
            sig.append(label)
    return sig


def _load_orders(root: Path) -> tuple[list[dict], str]:
    rows = _warehouse_rows(root)
    source = "warehouse orders_enriched"
    if not rows:
        rows = _csv_rows(root)
        source = "inputs/order_lines.csv"
    if not rows:
        return [], ""
    tags = _order_tags(root)
    clean: list[dict] = []
    for r in rows:
        if not str(r.get("cust") or "").strip() or r.get("returned") in (True, "true", "True", 1):
            continue
        d = _day(r.get("day"))
        if not d:
            continue
        oid = str(r.get("order_id") or "").strip().lstrip("#") or f"{r['cust']}|{d.isoformat()}"
        if not r.get("tags") and oid in tags:
            r = {**r, "tags": tags[oid]}
        try:
            qty = max(1, int(float(r.get("qty") or 1)))
        except (TypeError, ValueError):
            qty = 1
        clean.append({"cust": str(r["cust"]).strip(), "day": d, "order_id": oid,
                      "product": rd._clean(r.get("product") or ""), "line": _line_of(r), "qty": qty,
                      "signals": _gift_signals(r)})
    if tags and source == "warehouse orders_enriched":
        source += " + inputs/orders.csv tags"
    return clean, source


# ------------------------------------------------------------------ segments

def _store_gap(root: Path) -> tuple[int, str]:
    g = rd._order_gap(root)
    if g.get("order_gap_source") == "orders" and g.get("order_gap_days"):
        return int(g["order_gap_days"]), f"the store's usual gap ({g['basis']})"
    return DEFAULT_COLLECTOR_GAP, f"a {DEFAULT_COLLECTOR_GAP} day default (not enough repeat orders to measure one)"


def segments(root: Path, *, today: date | None = None) -> dict:
    """Counts, rules and masked samples for collectors and gifters. Never returns a full customer id or contact."""
    root = Path(root)
    today = today or date.today()
    kit = rd.get_brand_kit(root)
    market = _market(kit)
    tpl = occasions_template()
    rows, source = _load_orders(root)
    custs: dict[str, dict] = {}
    for r in rows:
        c = custs.setdefault(r["cust"], {"orders": {}, "lines": Counter(), "products": Counter(), "gift": {}})
        c["orders"].setdefault(r["order_id"], r["day"])
        if r["line"]:
            c["lines"][r["line"]] += r["qty"]
        if r["product"]:
            c["products"][r["product"]] += r["qty"]
        if r["signals"]:
            g = c["gift"].setdefault(r["order_id"], {"day": r["day"], "signals": []})
            g["signals"] = list(dict.fromkeys([*g["signals"], *r["signals"]]))
    has_lines = any(r["line"] for r in rows)
    first_day = min((r["day"] for r in rows), default=today)
    window = int(tpl.get("gift_window_days") or 21)
    past_occ = market_occasions(root, market, first_day, today + timedelta(days=window)) if rows else []
    store_gap, store_gap_basis = _store_gap(root) if rows else (DEFAULT_COLLECTOR_GAP, "")
    delivery = int(((tpl.get("markets") or {}).get(market) or {}).get("delivery_days") or 5)
    ann_lead = int(tpl.get("anniversary_lead_days") or 21)

    collectors: list[dict] = []
    gifters: list[dict] = []
    collector_ids: set[str] = set()
    gifter_ids: set[str] = set()
    for cid, c in custs.items():
        days = sorted(set(c["orders"].values()))
        n_orders = len(c["orders"])
        top_line, top_qty = (c["lines"].most_common(1)[0] if c["lines"] else ("", 0))
        top_prod, top_pq = (c["products"].most_common(1)[0] if c["products"] else ("", 0))
        why: list[str] = []
        if n_orders >= 2:
            why.append(f"{n_orders} orders")
        if top_line and top_qty >= 2:
            why.append(f"{top_qty} pieces from {top_line}")
        if why:
            gaps = [(b - a).days for a, b in zip(days, days[1:]) if (b - a).days >= MIN_GAP_DAYS]
            if gaps:
                own, gap_src = int(statistics.median(gaps)), "their own gap between orders"
            else:
                own, gap_src = store_gap, store_gap_basis or "a default gap"
            due = days[-1] + timedelta(days=max(7, own - COLLECTOR_LEAD_DAYS))
            collector_ids.add(cid)
            collectors.append({"ref": mask_customer(cid), "why": ", ".join(why), "orders": n_orders,
                               "line": top_line or top_prod, "line_is_product": not top_line,
                               "pieces_in_line": top_qty or top_pq, "last_order": _fmt(days[-1]),
                               "own_gap_days": own, "gap_source": gap_src, "next_message_on": _fmt(due),
                               "status": "due now" if due <= today else "upcoming", "_due": due})
        # gifters
        strong = {oid: g for oid, g in c["gift"].items()}
        weak: list[tuple[date, str]] = []
        for oid, d in c["orders"].items():
            if oid in strong:
                continue
            occ = next((o for o in past_occ if 0 <= (o["date"] - d).days <= window), None)
            if occ:
                weak.append((d, f"ordered {(occ['date'] - d).days} days before {occ['name']} {occ['date'].year}"))
        if strong or len(weak) >= WEAK_GIFT_ORDERS:
            if strong:
                last_oid = max(strong, key=lambda k: strong[k]["day"])
                last_day = strong[last_oid]["day"]
                sig = list(dict.fromkeys(s for g in strong.values() for s in g["signals"]))
                gwhy = f"{len(strong)} gift order{'s' if len(strong) > 1 else ''}: {', '.join(sig)}"
            else:
                last_day = max(d for d, _ in weak)
                sig = ["ordered before gifting occasions"]
                gwhy = "; ".join(w for _, w in sorted(weak)[-2:])
            nxt = last_day.replace(year=last_day.year + 1) if not (last_day.month == 2 and last_day.day == 29) \
                else date(last_day.year + 1, 2, 28)
            while nxt - timedelta(days=ann_lead) < today and nxt.year < today.year + 2:
                nxt = nxt.replace(year=nxt.year + 1) if not (nxt.month == 2 and nxt.day == 29) else date(nxt.year + 1, 2, 28)
            thank = last_day + timedelta(days=delivery)
            gifter_ids.add(cid)
            gifters.append({"ref": mask_customer(cid), "why": gwhy, "signals": sig, "gift_orders": len(strong) or len(weak),
                            "last_gift_order": _fmt(last_day),
                            "thank_you_on": _fmt(thank) if thank >= today else "",
                            "same_date_reminder_on": _fmt(nxt - timedelta(days=ann_lead)), "_last": last_day})
    collectors.sort(key=lambda x: (x["_due"], x["ref"]))
    gifters.sort(key=lambda x: (x["_last"], x["ref"]), reverse=True)
    gaps_all = [x["own_gap_days"] for x in collectors if x["gap_source"] == "their own gap between orders"]
    line_counts = Counter(x["line"] for x in collectors if x["line"] and not x["line_is_product"])
    sig_counts = Counter(s for g in gifters for s in g["signals"])
    upcoming = market_occasions(root, market, today, today + timedelta(days=400))
    nxt_occ = next((o for o in upcoming if o["date"] - timedelta(days=o["lead_days"]) >= today), None)
    in_both = len(collector_ids & gifter_ids)
    notes: list[str] = []
    if not rows:
        notes.append("No order lines with customer ids were found (warehouse orders_enriched or "
                     "inputs/order_lines.csv), so both segments are empty.")
    if rows and not has_lines:
        notes.append("The order data has no product line (product_group, product_type, collection or category), so "
                     "collectors are found by order count and their most bought product.")
    gift_cols = any(r["signals"] for r in rows)
    if rows and not gift_cols:
        notes.append("The order data has no gift note, gift wrap, gift tag or ship-to versus billing fields, so "
                     "gifters are found only by orders placed in the weeks before gifting occasions. Tag gift orders "
                     "in the store to find more of them.")
    if any(o.get("check_yearly") for o in upcoming[:6]):
        notes.append("Some festival dates move each year with the lunar calendar. Check them against a local "
                     "calendar, or add the brand's own dates to the sales calendar.")
    mnote = ((tpl.get("markets") or {}).get(market) or {}).get("note")
    if mnote:
        notes.append(str(mnote))

    def strip(xs):
        return [{k: v for k, v in x.items() if not k.startswith("_")} for x in xs]

    return rd._clean_obj({
        "source": source, "today": _fmt(today), "market": market,
        "market_label": ((tpl.get("markets") or {}).get(market) or {}).get("label") or market,
        "customers": len(custs), "in_both": in_both,
        "neither": max(0, len(custs) - len(collectors) - len(gifters) + in_both),
        "collectors": {
            "key": "collectors", "name": "Collectors", "count": len(collectors),
            "rule": "2 or more orders, or 2 or more pieces from the same product line.",
            "median_gap_days": int(statistics.median(gaps_all)) if gaps_all else (store_gap if collectors else None),
            "median_gap_basis": (f"median of {len(gaps_all)} collectors' own gaps between orders" if gaps_all else
                                 (store_gap_basis if collectors else "")),
            "due_now": sum(1 for x in collectors if x["status"] == "due now"),
            "top_lines": [{"line": k, "customers": v} for k, v in line_counts.most_common(5)],
            "samples": strip(collectors[:SAMPLE_SIZE]),
        },
        "gifters": {
            "key": "gifters", "name": "Gifters", "count": len(gifters),
            "rule": ("An order with a gift note, gift wrap, gift tag or gift flag, or sent to a different name or "
                     f"address than the billing one; or {WEAK_GIFT_ORDERS} or more orders placed in the {window} "
                     "days before gifting occasions."),
            "signals_seen": [{"signal": k, "customers": v} for k, v in sig_counts.most_common()],
            "delivery_days": delivery, "anniversary_lead_days": ann_lead,
            "next_occasion": ({"name": nxt_occ["name"], "date": _fmt(nxt_occ["date"]),
                               "remind_on": _fmt(nxt_occ["date"] - timedelta(days=nxt_occ["lead_days"])),
                               "lead_days": nxt_occ["lead_days"], "source": nxt_occ["source"],
                               "check_yearly": nxt_occ["check_yearly"]} if nxt_occ else None),
            "upcoming_occasions": [{"name": o["name"], "date": _fmt(o["date"]), "check_yearly": o["check_yearly"]}
                                   for o in upcoming[:6]],
            "samples": strip(gifters[:SAMPLE_SIZE]),
        },
        "notes": notes,
    })


# ------------------------------------------------------------------ timing per step

def _timings(flow_key: str, seg: dict) -> dict[tuple[str, int], dict]:
    """(channel, step) -> {delay_hours, delay_from, text, date?} from the segment numbers."""
    bp = BLUEPRINTS[flow_key]
    out: dict[tuple[str, int], dict] = {}
    if flow_key == "collector_next_piece":
        c = seg.get("collectors") or {}
        gap = int(c.get("median_gap_days") or DEFAULT_COLLECTOR_GAP)
        first = max(7, gap - COLLECTOR_LEAD_DAYS)
        for ch in CHANNELS:
            for st in bp[ch]:
                if st["timing"] == "gap":
                    days = first + int(st.get("extra_days") or 0)
                    out[(ch, st["step"])] = {"delay_hours": days * 24.0, "delay_from": "trigger",
                                             "text": f"{days} days after their last order: the segment's usual gap "
                                                     f"of {gap} days, minus {COLLECTOR_LEAD_DAYS}"
                                                     + (f", plus {st['extra_days']} day after the email"
                                                        if st.get("extra_days") else "")
                                                     + ". Each collector's own date is in the segment list."}
                else:
                    out[(ch, st["step"])] = {"delay_hours": float(st["days"]) * 24, "delay_from": "previous",
                                             "text": f"{st['days']} days after the last message"
                                                     + (f", only if: {st['condition'].lower()}" if st.get("condition") else "")}
        return out
    g = seg.get("gifters") or {}
    delivery = int(g.get("delivery_days") or 5)
    lead = int(g.get("anniversary_lead_days") or 21)
    occ = g.get("next_occasion") or {}
    for ch in CHANNELS:
        for st in bp[ch]:
            if st["timing"] == "delivery":
                out[(ch, st["step"])] = {"delay_hours": delivery * 24.0, "delay_from": "trigger",
                                         "text": f"{delivery} days after the gift order, when it should have "
                                                 "arrived (use a delivered event instead if the platform has one)"}
            elif st["timing"] == "anniversary":
                days = 365 - lead
                out[(ch, st["step"])] = {"delay_hours": days * 24.0, "delay_from": "trigger",
                                         "text": f"{days} days after the gift order: {lead} days before the same "
                                                 "date next year"}
            else:
                out[(ch, st["step"])] = {"delay_hours": None, "delay_from": "date", "date": occ.get("remind_on") or "",
                                         "text": (f"On {occ.get('remind_on')}, {occ.get('lead_days')} days before "
                                                  f"{occ.get('name')} ({occ.get('date')}), sent to the whole Gifters "
                                                  "segment as one dated message" if occ else
                                                  "No upcoming occasion was found for this market")}
    return out


# ------------------------------------------------------------------ AI writing (AI writes, Brand Brain checks)

def _segment_facts(flow_key: str, seg: dict, kit: dict) -> tuple[dict, list[dict]]:
    products = list(kit.get("products") or [])
    if flow_key == "collector_next_piece":
        c = seg.get("collectors") or {}
        lines = [x["line"] for x in c.get("top_lines") or []]
        line = lines[0] if lines else ""
        toks = rd._toks(line) if line else set()
        match = [p for p in products if toks and toks & rd._toks(f"{p.get('title') or ''} {p.get('what_it_is') or ''}")]
        facts = {"segment": "Collectors: customers who came back for more, or bought several pieces from one line",
                 "main_product_line": line, "other_lines_they_collect": lines[1:4],
                 "pieces_in_that_line_on_the_store": [p.get("title") for p in (match or products)[:6]],
                 "new_arrivals_known": "no: say 'new and matching pieces' only in general words, never name a piece "
                                       "as new unless FACTS says so"}
        return facts, (match or products)
    g = seg.get("gifters") or {}
    occ = g.get("next_occasion") or {}
    facts = {"segment": "Gifters: customers whose orders look like gifts for someone else",
             "next_occasion": occ.get("name") or "", "next_occasion_date": occ.get("date") or "",
             "reminder_weeks_before_same_date": "three weeks"}
    return facts, products


_EMAIL_SCHEMA = ('{"emails": [{"step": 1, "subject": "under 60 characters", "preview_text": "40 to 110 characters", '
                 '"heading": "a short heading", "body": "2 to 4 short paragraphs split by a blank line", '
                 '"cta_label": "button text under 25 characters, or empty for no button"}], '
                 '"why": "one line on the idea behind the sequence"}')
_WA_SCHEMA = ('{"messages": [{"step": 1, "body": "the message, under 450 characters, using only the numbered '
              'variables listed for that step", "button": "button text under 25 characters, or empty"}], '
              '"why": "one line"}')


def _brief(flow_key: str, channel: str, kit: dict, timings: dict) -> str:
    bp = BLUEPRINTS[flow_key]
    lines = [f"Write the {'email' if channel == 'email' else 'WhatsApp template'} sequence for the "
             f"'{bp['name']}' flow for {kit.get('name') or 'the brand'}.",
             f"Goal: {bp['goal']}",
             "Write one item per step below, in order, each with its step number. Each step has its own job; do not "
             "repeat the same opening or the same line across steps."]
    for st in bp[channel]:
        t = timings.get((channel, st["step"])) or {}
        bits = [f"Step {st['step']} ({t.get('text') or ''}): {st['goal']}"]
        if channel == "whatsapp":
            vs = st.get("vars") or ["first name"]
            bits.append(f"Category {st['category']}. Variables: " +
                        ", ".join(f"{{{{{i}}}}} = {v}" for i, v in enumerate(vs, 1)) +
                        ". Start with a greeting that uses {{1}}. Never end the message with a variable.")
            if st["category"] == "UTILITY":
                bits.append("This is a utility template: talk only about their order. No product, no shop, no "
                            "offer, no link and no button.")
        if st.get("condition"):
            bits.append(f"Only sent if: {st['condition']}.")
        lines.append(" ".join(bits))
    if channel == "email":
        lines.append("Plain, warm, short. A greeting with {{ first_name|default:'there' }} is allowed. The logo "
                     "header and the legal footer are added for you.")
    else:
        lines.append("WhatsApp rules: short, personal, no link in the text (a button carries it), no capitals for "
                     "shouting, no more than one emoji. The opt-out line is added for marketing steps.")
    return "\n".join(lines)


def _write(root: Path, flow_key: str, channel: str, kit: dict, seg: dict, timings: dict, *, writer=None,
           checker=None) -> dict:
    from core.engine import ai_writer
    extra, products = _segment_facts(flow_key, seg, kit)
    f = rd._facts(kit, products[0] if products else None, {"goal": BLUEPRINTS[flow_key]["goal"]})
    facts = {**rd._ai_facts(kit, products, None, f), **extra}
    res = ai_writer.write_checked(
        root, job=f"{channel} sequence", brief=_brief(flow_key, channel, kit, timings), facts=facts,
        voice=rd._ai_voice(kit), schema=_EMAIL_SCHEMA if channel == "email" else _WA_SCHEMA, offer_ok=False,
        banned_words=kit.get("banned_words") or [], banned_claims=kit.get("banned_claims") or [],
        writer=writer, checker=checker, max_tokens=4000 if channel == "email" else 2000)
    if not res["ok"]:
        return {"ok": False, "error": res.get("error") or "no reply"}
    data = res["data"] or {}
    notes = ai_writer.drop_open(data, res["open_issues"])
    items = data.get("emails" if channel == "email" else "messages")
    items = [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []
    by_step: dict[int, dict] = {}
    for i, it in enumerate(items, 1):
        try:
            n = int(it.get("step") or i)
        except (TypeError, ValueError):
            n = i
        by_step.setdefault(n, it)
    need = ("subject", "body") if channel == "email" else ("body",)
    missing = [st["step"] for st in BLUEPRINTS[flow_key][channel]
               if any(not rd._clean((by_step.get(st["step"]) or {}).get(k) or "") for k in need)]
    if missing:
        return {"ok": False, "error": "the AI draft left step " + ", ".join(map(str, missing)) +
                                      " empty after the Brand Brain check", "notes": notes}
    return {"ok": True, "steps": by_step, "notes": notes, "products": products,
            "meta": {"copy_source": "ai", "model": res.get("model") or "", "idea": rd._clean(data.get("why") or ""),
                     "checked_by": res.get("checked_by") or [], "issues_found": res.get("issues_found", 0),
                     "issues_fixed": res.get("issues_fixed", 0), "lines_removed": len(notes)}}


# ------------------------------------------------------------------ building the saved objects

def _email_obj(root: Path, kit: dict, grounding: dict, flow_key: str, st: dict, copy: dict, products: list[dict],
               flow_id: str | None, by: str) -> dict:
    f = rd._facts(kit, products[0] if products else None, {})
    base = rd._angle_copy("", f)
    frame = rd._modules_for([], kit, base, f, products, None, [], None, "")
    mods = [m for m in frame if m.get("type") == "header"]
    mods.append({"type": "text", "heading": rd._polish(copy.get("heading") or "", grounding),
                 "body": "\n\n".join(rd._polish(p, grounding) for p in str(copy.get("body") or "").split("\n\n")
                                     if p.strip())})
    if flow_key == "collector_next_piece" and len(products) >= 2:
        grid = [m for m in rd._modules_for(["product_grid"], kit, base, f, products, None, [], None, "")
                if m.get("type") == "product_grid"]
        for g in grid:
            g["heading"] = "Pieces that go with yours"
        mods.extend(grid)
    label = rd._clean(copy.get("cta_label") or "")[:25]
    url = (products[0].get("url") if products and flow_key == "collector_next_piece" else "") or kit.get("store_url") or ""
    if label and url:
        mods.append({"type": "cta", "label": rd._polish(label, grounding), "url": url, "style": "primary", "note": ""})
    mods.extend(m for m in frame if m.get("type") == "footer")
    now = rd._now_iso()
    email = {"id": rd._new_id("em"), "kind": "email",
             "name": f"{kit.get('name') or ''} {BLUEPRINTS[flow_key]['name']} step {st['step']}".strip(),
             "purpose": "campaign" if st.get("campaign") else "flow", "flow_key": flow_key, "step": st["step"],
             "goal": st["goal"], "occasion": "", "subject": rd._polish(copy.get("subject") or "", grounding)[:90],
             "preview_text": rd._polish(copy.get("preview_text") or "", grounding)[:110],
             "framework": "", "recipe": "", "art_direction": "", "modules": mods, "design": rd._design(kit, ""),
             "html": "", "text_version": "", "lint": {},
             "grounding": {"brand_name": kit.get("name") or "", "product_ids": [p["id"] for p in products[:5]],
                           "banned_words": kit.get("banned_words") or [],
                           "banned_claims": kit.get("banned_claims") or []},
             "cards": [], "notes": [], "copy_source": "ai", "design_source": "blocks", "designed_html": "",
             "flow_id": flow_id, "segment": SEGMENT_FOR[flow_key], "repeat_buyers": True,
             "created_at": now, "updated_at": now, "by": by}
    email = rd._finish_email(root, email, grounding, cards=False)
    rd._save_email(root, email)
    return email


def _wa_obj(root: Path, kit: dict, grounding: dict, flow_key: str, st: dict, copy: dict, seg: dict, by: str) -> dict:
    brand = kit.get("name") or ""
    body = rd._polish(str(copy.get("body") or ""), grounding)
    if "{{1}}" not in body:
        body = f"Hi {{{{1}}}}, {rd._lower_first(body)}"
    allowed = len(st.get("vars") or ["first name"])
    used = sorted({int(x) for x in rd._WA_VAR_RE.findall(body)})
    notes: list[str] = []
    if any(n > allowed for n in used):
        body = re.sub(r"\{\{\s*(\d+)\s*\}\}", lambda m: m.group(0) if int(m.group(1)) <= allowed else "", body)
        body = re.sub(r"\s{2,}", " ", body).strip()
        notes.append("A variable this step does not have was taken out.")
    used = sorted({int(x) for x in rd._WA_VAR_RE.findall(body)})
    examples = ["Alex"]
    if allowed >= 2 and 2 in used:
        if flow_key == "collector_next_piece":
            tl = (seg.get("collectors") or {}).get("top_lines") or []
            examples.append(tl[0]["line"] if tl else "your favourite line")
        else:
            examples.append(((seg.get("gifters") or {}).get("next_occasion") or {}).get("name") or "the next occasion")
    utility = st["category"] == "UTILITY"
    buttons: list[dict] = []
    link = kit.get("store_url") or ""
    label = rd._clean(copy.get("button") or "")[:25]
    if not utility:
        if label and link.startswith("https://"):
            buttons.append({"type": "URL", "text": label, "url": link})
        buttons.append({"type": "QUICK_REPLY", "text": "Stop promotions"})
    name = re.sub(r"[^a-z0-9_]+", "_", f"{rd._slug(brand, 'brand')}_{flow_key}_{st['step']}".lower()).strip("_")[:60]
    wa = {"name": name, "category": st["category"], "language": "en",
          "header": {"format": "TEXT", "text": brand[:60]} if brand else None,
          "body": brand_brain.strip_em_dashes(body), "footer": "" if utility else "Reply STOP to opt out",
          "buttons": buttons, "examples": {"body": examples[:max(used) if used else 1]}}
    lint = rd.lint_whatsapp(wa)
    lint = rd._copy_lint_messages(lint, rd._WA_VAR_RE.sub("", body), grounding)
    if utility:
        m = _PROMO_RE.search(body)
        if m or buttons:
            lint.setdefault("errors", []).append({
                "rule": "utility_promo",
                "message": f"Utility templates cannot promote (found \"{m.group(0) if m else 'a button'}\"). Keep it "
                           "about the order, or make this step a marketing template."})
            lint["ok"] = False
    now = rd._now_iso()
    msg = {"id": rd._new_id("msg"), "kind": "whatsapp",
           "name": f"{brand} {BLUEPRINTS[flow_key]['name']} WhatsApp step {st['step']}".strip(),
           "purpose": "flow", "flow_key": flow_key, "step": st["step"],
           "jurisdiction": kit.get("jurisdiction") or "global", "framework": "", "angle": "", "product_ids": [],
           "offer": None, "whatsapp": wa, "lint": lint, "cards": [],
           "notes": notes + [WA_OPT_IN_NOTE] + ([WA_UTILITY_NOTE] if utility else []) +
                    ["The example values are only shown to Meta's reviewers."],
           "copy_source": "ai", "segment": SEGMENT_FOR[flow_key], "repeat_buyers": True,
           "grounding": {"brand_name": brand, "banned_words": kit.get("banned_words") or [],
                         "banned_claims": kit.get("banned_claims") or []},
           "created_at": now, "updated_at": now, "by": by}
    msg = rd._clean_obj(msg)
    rd._write_json(rd._desk(root) / "messages" / f"{msg['id']}.json", msg)
    return msg


def _blank_channel(flow_key: str, channel: str, timings: dict) -> dict:
    steps = []
    for st in BLUEPRINTS[flow_key][channel]:
        t = timings.get((channel, st["step"])) or {}
        steps.append({"step": st["step"], "key": st["key"], "goal": st["goal"], "timing": t.get("text") or "",
                      "send_on": t.get("date") or "", "condition": st.get("condition") or "",
                      **({"category": st["category"], "variables": st.get("vars") or ["first name"]}
                         if channel == "whatsapp" else {"campaign": bool(st.get("campaign"))})})
    return {"state": "not_written", "error": "", "steps": steps, "notes": []}


def _draft_path(root: Path, flow_key: str) -> Path:
    return _dir(root) / f"{flow_key}.json"


def _load_draft(root: Path, flow_key: str) -> dict | None:
    d = rd._read_json(_draft_path(root, flow_key), None)
    return d if isinstance(d, dict) else None


def _rules(flow_key: str) -> list[str]:
    out = [WA_OPT_IN_NOTE]
    if any(s["category"] == "UTILITY" for s in BLUEPRINTS[flow_key]["whatsapp"]):
        out.append(WA_UTILITY_NOTE)
    out.append("Marketing templates carry a 'Stop promotions' button and an opt-out footer.")
    return out


def get_flows(root: Path, *, today: date | None = None) -> dict:
    """The two segments and both flows: the saved draft when written, else the plan with its timing."""
    root = Path(root)
    seg = segments(root, today=today)
    flows = []
    for k in REPEAT_FLOW_KEYS:
        bp = BLUEPRINTS[k]
        tm = _timings(k, seg)
        saved = _load_draft(root, k)
        sname = bp["segment"]
        flows.append(saved or {
            "flow_key": k, "name": bp["name"], "segment": sname, "goal": bp["goal"],
            "segment_size": (seg.get(sname) or {}).get("count") or 0, "trigger": bp["trigger"],
            "filters": bp["filters"], "exit_conditions": bp["exit_conditions"],
            "email": _blank_channel(k, "email", tm), "whatsapp": {**_blank_channel(k, "whatsapp", tm)},
            "whatsapp_rules": _rules(k), "written_at": None})
    return rd._clean_obj({"segments": seg, "flows": flows, "flow_keys": list(REPEAT_FLOW_KEYS),
                          "nothing_sent": "Nothing on this screen sends a message. Ask to send posts an approval "
                                          "card; Push as draft makes drafts and templates for review only."})


def write_flow(root: Path, payload: dict, by: str = "owner", *, writer=None, checker=None,
               today: date | None = None) -> dict:
    """AI writes the email and WhatsApp sequences for one flow; the Brand Brain checks them. Saves drafts only."""
    root = Path(root)
    payload = dict(payload or {})
    flow_key = _check_key(payload.get("flow_key"))
    chans = [str(c).lower() for c in (payload.get("channels") or CHANNELS)]
    if not chans or any(c not in CHANNELS for c in chans):
        raise ValueError("channels may be email and whatsapp")
    bp = BLUEPRINTS[flow_key]
    seg = segments(root, today=today)
    tm = _timings(flow_key, seg)
    kit = rd.get_brand_kit(root)
    grounding = rd._grounding(root, kit)
    old = _load_draft(root, flow_key) or {}
    draft = {"flow_key": flow_key, "name": bp["name"], "segment": bp["segment"], "goal": bp["goal"],
             "segment_size": (seg.get(bp["segment"]) or {}).get("count") or 0, "trigger": bp["trigger"],
             "filters": bp["filters"], "exit_conditions": bp["exit_conditions"],
             "email": old.get("email") or _blank_channel(flow_key, "email", tm),
             "whatsapp": old.get("whatsapp") or _blank_channel(flow_key, "whatsapp", tm),
             "whatsapp_rules": _rules(flow_key), "written_at": rd._now_iso(), "by": str(by or "owner")}
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {c: pool.submit(_write, root, flow_key, c, kit, seg, tm, writer=writer, checker=checker) for c in chans}
    for ch in chans:
        res = jobs[ch].result()
        blank = _blank_channel(flow_key, ch, tm)
        if not res.get("ok"):
            blank.update(state="needs_writer", error=NEEDS_WRITER.format(why=res.get("error") or "no reply"),
                         notes=list(res.get("notes") or []))
            draft[ch] = blank
            continue
        steps = blank["steps"]
        if ch == "email":
            flow_id = rd._new_id("fl")
            flow_steps, campaign_ids, cum = [], [], 0.0
            for s, st in zip(steps, bp["email"]):
                em = _email_obj(root, kit, grounding, flow_key, st, res["steps"][st["step"]], res["products"],
                                None if st.get("campaign") else flow_id, str(by or "owner"))
                s.update(email_id=em["id"], subject=em["subject"], preview_text=em["preview_text"],
                         heading=(next((m for m in em["modules"] if m.get("type") == "text"), {}) or {}).get("heading", ""),
                         body=(next((m for m in em["modules"] if m.get("type") == "text"), {}) or {}).get("body", ""),
                         cta_label=(next((m for m in em["modules"] if m.get("type") == "cta"), {}) or {}).get("label", ""),
                         errors=[x.get("message") for x in (em.get("lint") or {}).get("errors") or []],
                         warnings=[x.get("message") for x in (em.get("lint") or {}).get("warnings") or []])
                if st.get("campaign"):
                    campaign_ids.append(em["id"])
                    continue
                t = tm[("email", st["step"])]
                cum = max(cum, t["delay_hours"]) if t["delay_from"] == "trigger" else cum + t["delay_hours"]
                flow_steps.append({"index": st["step"], "delay_hours": t["delay_hours"], "delay_from": t["delay_from"],
                                   "hours_from_trigger": cum, "channel": "email", "goal": st["goal"],
                                   "condition": st.get("condition"), "message_ref": {"kind": "email", "id": em["id"]}})
            now = rd._now_iso()
            flow = rd._clean_obj({
                "id": flow_id, "kind": "flow", "flow_key": flow_key, "name": bp["name"], "trigger": bp["trigger"],
                "trigger_segment": None, "filters": bp["filters"], "exit_conditions": bp["exit_conditions"],
                "goal": bp["goal"], "channels": ["email"], "steps": flow_steps, "segment": bp["segment"],
                "repeat_buyers": True, "cards": [],
                "notes": [t["text"] for (c, _n), t in tm.items() if c == "email"] +
                         (["The dated occasion email is saved as its own draft campaign for the Gifters segment."]
                          if campaign_ids else []),
                "created_at": now, "updated_at": now, "by": str(by or "owner")})
            rd._write_json(rd._desk(root) / "flows" / f"{flow_id}.json", flow)
            blank.update(flow_id=flow_id, campaign_email_ids=campaign_ids)
        else:
            for s, st in zip(steps, bp["whatsapp"]):
                msg = _wa_obj(root, kit, grounding, flow_key, st, res["steps"][st["step"]], seg, str(by or "owner"))
                wa = msg["whatsapp"]
                s.update(message_id=msg["id"], name=wa["name"], body=wa["body"], footer=wa.get("footer") or "",
                         buttons=[b.get("text") for b in wa.get("buttons") or []],
                         examples=(wa.get("examples") or {}).get("body") or [],
                         errors=[e.get("message") for e in (msg.get("lint") or {}).get("errors") or []],
                         warnings=[w.get("message") for w in (msg.get("lint") or {}).get("warnings") or []])
        blank.update(state="written", error="", notes=list(res.get("notes") or []), written_by=res["meta"])
        draft[ch] = blank
    draft = rd._clean_obj(draft)
    rd._write_json(_draft_path(root, flow_key), draft)
    return draft


# ------------------------------------------------------------------ approval and drafts (nothing is sent)

def _written(root: Path, flow_key: str, channel: str) -> tuple[dict, list[str]]:
    d = _load_draft(root, flow_key)
    chans = list(CHANNELS) if channel == "both" else [channel]
    if not d:
        raise ValueError("Write the messages first (Write with AI), then ask to send.")
    ready = [c for c in chans if (d.get(c) or {}).get("state") == "written"]
    if not ready:
        raise ValueError("The " + " and ".join("WhatsApp" if c == "whatsapp" else c for c in chans) +
                         " messages are not written yet. Press Write with AI first.")
    return d, ready


def ask_to_send(root: Path, payload: dict, by: str = "owner", *, today: date | None = None) -> dict:
    """Post one approval card on the Board (kind retention_send). Sends nothing. Deduped per flow, segment, channel
    and day, so pressing it twice gives back the same card."""
    root = Path(root)
    payload = dict(payload or {})
    flow_key = _check_key(payload.get("flow_key"))
    channel = str(payload.get("channel") or "both").lower()
    if channel not in ASK_CHANNELS:
        raise ValueError("channel must be email, whatsapp or both")
    d, ready = _written(root, flow_key, channel)
    today = today or date.today()
    seg_name = d.get("segment") or SEGMENT_FOR[flow_key]
    size = int(d.get("segment_size") or 0)
    msgs = []
    for ch in ready:
        for s in (d.get(ch) or {}).get("steps") or []:
            item = {"channel": ch, "step": s.get("step"), "timing": s.get("timing"), "goal": s.get("goal")}
            if ch == "email":
                item.update(subject=s.get("subject"), preview_text=s.get("preview_text"), body=s.get("body"),
                            email_id=s.get("email_id"))
            else:
                item.update(category=s.get("category"), template=s.get("name"), body=s.get("body"),
                            message_id=s.get("message_id"))
            msgs.append(item)
    chan_words = " and ".join("WhatsApp" if c == "whatsapp" else "email" for c in ready)
    from core.orchestrator import board
    card = board.post_card(
        root, agent="retention_crm", kind="retention_send",
        title=f"Send '{d.get('name')}' to {size} {seg_name} by {chan_words}",
        why=(f"{size} customers are in the {seg_name} segment. {BLUEPRINTS[flow_key]['goal']} The messages were "
             "written by AI and checked against the Brand Brain. Approving hands this to the retention desk; nothing "
             "is sent to customers until someone turns the flow on in the platform."
             + (" WhatsApp goes only to customers who opted in." if "whatsapp" in ready else "")),
        module="retention",
        payload={"flow_key": flow_key, "segment": seg_name, "segment_size": size, "channel": channel,
                 "channels": ready, "messages": msgs, "flow_id": (d.get("email") or {}).get("flow_id"),
                 "campaign_email_ids": (d.get("email") or {}).get("campaign_email_ids") or [],
                 "whatsapp_rules": d.get("whatsapp_rules") or [], "asked_by": str(by or "owner"),
                 "asked_on": today.isoformat(), "sends_anything": False},
        dedupe_key=f"retention_send:{flow_key}:{seg_name}:{channel}:{today.isoformat()}",
        links=[{"label": "Open Flows", "href": "#ret-flows"}])
    out = {"ok": True, "card_id": card.get("id"), "deduped": bool(card.get("deduped")), "stage": card.get("stage"),
           "segment_size": size, "channels": ready, "sent": False,
           "message": ("This was already on the Board today." if card.get("deduped") else
                       "Approval card posted on the Board.") + " Nothing was sent."}
    d.setdefault("cards", [])
    if card.get("id") and card["id"] not in d["cards"]:
        d["cards"].append(card["id"])
        rd._write_json(_draft_path(root, flow_key), rd._clean_obj(d))
    return out


def _push_targets(d: dict, channel: str) -> list[tuple[str, str, str]]:
    """(platform, object_type, object_id) for every draft this channel pushes."""
    out: list[tuple[str, str, str]] = []
    if channel == "email":
        e = d.get("email") or {}
        if e.get("flow_id"):
            out.append(("klaviyo", "flow", e["flow_id"]))
        out += [("klaviyo", "email", i) for i in e.get("campaign_email_ids") or []]
    else:
        out += [("whatsapp", "whatsapp", s["message_id"]) for s in (d.get("whatsapp") or {}).get("steps") or []
                if s.get("message_id")]
    return out


def preview_drafts(root: Path, payload: dict) -> dict:
    """What Push as draft would create, per object, through retention_desk.preview_push. Changes nothing."""
    root = Path(root)
    flow_key = _check_key((payload or {}).get("flow_key"))
    channel = str((payload or {}).get("channel") or "").lower()
    if channel not in CHANNELS:
        raise ValueError("channel must be email or whatsapp")
    d, _ = _written(root, flow_key, channel)
    items = [{"platform": p, "object_type": t, "object_id": i, **rd.preview_push(root, p, t, i)}
             for p, t, i in _push_targets(d, channel)]
    return {"flow_key": flow_key, "channel": channel, "items": items, "sends_anything": False}


def push_drafts(root: Path, payload: dict, by: str = "owner", *, confirm: bool = False, transport=None) -> dict:
    """Push every draft of one channel through retention_desk.push_to_platform (confirm=True). Drafts and template
    reviews only: nothing reaches a customer."""
    if confirm is not True:
        raise ValueError("Not pushed. Look at the preview first, then confirm. This creates drafts only; nothing is "
                         "sent to customers.")
    root = Path(root)
    flow_key = _check_key((payload or {}).get("flow_key"))
    channel = str((payload or {}).get("channel") or "").lower()
    if channel not in CHANNELS:
        raise ValueError("channel must be email or whatsapp")
    d, _ = _written(root, flow_key, channel)
    results = []
    for p, t, i in _push_targets(d, channel):
        try:
            r = rd.push_to_platform(root, p, t, i, by=by, confirm=True, transport=transport)
        except ValueError as e:
            r = {"ok": False, "error": str(e)}
        results.append({"platform": p, "object_type": t, "object_id": i, "ok": bool(r.get("ok")),
                        "blocked": r.get("blocked"), "error": r.get("error"), "remote_ids": r.get("remote_ids") or {}})
    return {"flow_key": flow_key, "channel": channel, "results": results, "sent": False,
            "message": "Drafts and template reviews only. Nothing was sent to customers."}


__all__ = ["REPEAT_FLOW_KEYS", "BLUEPRINTS", "segments", "get_flows", "write_flow", "ask_to_send", "preview_drafts",
           "push_drafts", "mask_customer", "market_occasions"]
