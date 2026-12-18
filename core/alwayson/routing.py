"""Who hears about what: each open item to the right person, at the right time, with the right information, on the
right channel. This module only DECIDES. It sends nothing and makes no model call: outbox.py still delivers to the
owner only, and opening that up is a separate, reviewed change.

Inputs, both already in the product:
  items       comms.collect(): every open item for the morning brief, scored P0 to P4, P0 first.
  recipients  the Comms Agent's recipients on Agent Command (core/orchestrator/agent_os.py, config/agents_os.json):
              name, role, channel, address, enabled. The same list the role briefs use, so a person is set up once.

  right person   each item gets an area (meta, google, creative, stock, retention, profit, seo, data). A role owns
                 some areas (ROLE_AREAS). The founder gets every item: the whole picture.
  right time     a P0 goes "now" to the role that owns its area. A P0 no enabled role owns goes "now" to the
                 founder, so every P0 reaches someone at once. Everything else waits for that person's daily brief.
  right info     the console's money rule (core/console/access.py): the founder always sees costs and profit;
                 anyone else sees them only if the brand lets every viewer see money (money_visible_to: viewer, the
                 default). Otherwise access.scrub takes costs, profit and margins out. Ad spend and ROAS stay.
  right channel  the recipient's channel.

    python -m core.alwayson.routing clients/<brand>             # preview this brand's open items
    python -m core.alwayson.routing clients/<brand> --example   # made-up items, to see the split
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

GENERAL = "general"
AREAS = ("meta", "google", "creative", "stock", "retention", "profit", "seo", "data")
FOUNDER = "founder"

# What each Comms Agent role owns (agent_os.DEFAULT_RECIPIENTS scope labels: "Meta Ads Only", "Google Ads Only",
# "Creative Fatigue + Retention + Stock"). The founder owns nothing alone: they see everything in their brief.
ROLE_AREAS: dict[str, tuple[str, ...]] = {
    "meta_buyer": ("meta", "data"),
    "google_buyer": ("google",),
    "creative_ops": ("creative", "retention", "stock"),
}

# The desk that raised an item says the most about its area (comms.collect and the owner_queue.json desks).
AGENT_AREA = {"media buyer": "meta", "performance analyst": "meta", "weekly moves": "meta", "google": "google",
              "aeo": "seo", "seo": "seo", "creative": "creative", "retention": "retention", "inventory": "stock",
              "stock": "stock", "founder": "profit", "finance": "profit"}
# Otherwise words in the title and the why, checked in this order (the first area that matches wins).
AREA_WORDS = (
    ("data", ("days old", "not come in", "sync", "failed", "token", "tracking", "pixel", "conversions pending")),
    ("google", ("google", "pmax", "performance max", "search term", "keyword", "shopping campaign")),
    ("stock", ("out of stock", "stock", "inventory", "restock", "reorder", "sku", "shipping", "courier", "rto")),
    ("creative", ("creative", "fatigue", "tired", "hook", "thumbnail", "video", "headline", "ugc")),
    ("retention", ("repeat", "retention", "win-back", "win back", "churn", "cohort", "subscriber")),
    ("profit", ("margin", "profit", "cogs", "discount", "refund", "break-even", "breakeven", "cash")),
    ("seo", ("seo", "aeo", "organic")),
    ("meta", ("ad set", "adset", "campaign", "roas", "cpa", "budget", "spend", "meta", "audience", " ad ")),
)
# Card parts written as sentences around money (notify.card): dropped whole for a person who may not see money.
CARD_MONEY_TEXT = ("money", "explain")


@dataclass(frozen=True)
class Person:
    name: str
    role: str
    channel: str
    sees_money: bool

    @property
    def owns(self) -> tuple[str, ...]:
        return ROLE_AREAS.get(self.role, ())


@dataclass
class Inbox:
    person: Person
    now: list[dict] = field(default_factory=list)
    brief: list[dict] = field(default_factory=list)


@dataclass
class Routed:
    inboxes: list[Inbox]
    unassigned: list[dict]
    problems: list[str]


# ------------------------------------------------------------------ the team
def team_from(recipients: object, others_see_money: bool) -> tuple[list[Person], list[str]]:
    """Enabled recipients as people. A recipient with an unknown role is left out and named, never guessed."""
    team: list[Person] = []
    problems: list[str] = []
    for r in recipients if isinstance(recipients, list) else []:
        if not isinstance(r, dict) or r.get("enabled", True) is False:
            continue
        name = str(r.get("name") or r.get("id") or "").strip() or "A recipient"
        role = str(r.get("role") or "").strip().lower()
        if role != FOUNDER and role not in ROLE_AREAS:
            problems.append(f"{name}: role '{role}' is not one of {FOUNDER}, {', '.join(ROLE_AREAS)}, so they were left out")
            continue
        team.append(Person(name=name, role=role, channel=str(r.get("channel") or "in_app").strip().lower(),
                           sees_money=role == FOUNDER or others_see_money))
    if not any(p.role == FOUNDER for p in team):
        problems.append("no enabled founder: P0 items no role owns, and the full picture, reach nobody")
    return team, problems


def load_team(root: Path) -> tuple[list[Person], list[str]]:
    """This brand's Comms Agent recipients (Agent Command), and anything wrong with them."""
    from core.console import access
    from core.orchestrator import agent_os
    root = Path(root)
    others = access.allowed("viewer", access.load(root)["money_visible_to"])
    return team_from(agent_os.load_config(root).get("recipients"), others)


# ------------------------------------------------------------------ the items
def area_of(item: dict) -> str:
    """The item's own area if a desk set one, then the desk's, then words in it; general when nothing fits."""
    own = str(item.get("area") or "").strip().lower()
    if own in AREAS:
        return own
    agent = str(item.get("agent") or "").lower()
    for key, area in AGENT_AREA.items():
        if key in agent:
            return area
    card = item.get("card") or {}
    text = f" {item.get('title') or ''} {card.get('why') or ''} ".lower()
    for area, words in AREA_WORDS:
        if any(w in text for w in words):
            return area
    return GENERAL


def for_reader(item: dict, sees_money: bool) -> dict:
    """The item as this person may read it. Without money: costs, profit and margins taken out (access.scrub)."""
    if sees_money:
        return dict(item)
    from core.console import access
    out = dict(item)
    out["facts"] = access.scrub(item.get("facts") or {})
    out["card"] = access.scrub({k: v for k, v in (item.get("card") or {}).items() if k not in CARD_MONEY_TEXT})
    out.pop("rubric", None)   # its cost axis is a money judgement
    return out


def route(items: list[dict], team: list[Person], problems: list[str] | None = None) -> Routed:
    """Split the open items by person. Items keep comms.collect's order (P0 first)."""
    inboxes = [Inbox(p) for p in team]
    unassigned: list[dict] = []
    for it in items:
        if it.get("kind") == "skip":
            continue
        area = area_of(it)
        urgent = it.get("priority") == "P0"
        owned = any(area in b.person.owns for b in inboxes)
        reached = False
        for box in inboxes:
            p = box.person
            if area in p.owns:
                where = box.now if urgent else box.brief
            elif p.role == FOUNDER:
                where = box.now if urgent and not owned else box.brief
            else:
                continue
            where.append({**for_reader(it, p.sees_money), "area": area})
            reached = True
        if not reached:
            unassigned.append({**it, "area": area})
    return Routed(inboxes=inboxes, unassigned=unassigned, problems=list(problems or []))


# ------------------------------------------------------------------ preview
def text_for(box: Inbox) -> str:
    """What this person would get, in plain words. Nothing here is sent."""
    p = box.person
    lines = [f"{p.name} ({p.role}) on {p.channel}"]
    for label, rows in (("Right now", box.now), ("In the daily brief", box.brief)):
        if rows:
            lines.append(f"  {label}:")
            lines += [f"    [{it.get('priority', 'P4')}] {it.get('title', '')} ({it['area']}"
                      f"{', needs a yes' if it.get('needs_yes') else ''})" for it in rows]
    if not box.now and not box.brief:
        lines.append("  Nothing today.")
    if not p.sees_money:
        lines.append("  Costs, profit and margins hidden.")
    return "\n".join(lines)


def as_json(r: Routed) -> dict:
    return {"people": [{"name": b.person.name, "role": b.person.role, "channel": b.person.channel,
                        "sees_money": b.person.sees_money, "now": b.now, "brief": b.brief} for b in r.inboxes],
            "unassigned": r.unassigned, "problems": r.problems}


# Made up, for --example and the tests: one item per kind of desk, in comms.collect order (P0 first).
EXAMPLE_ITEMS = [
    {"id": "ex-1", "agent": "Media buyer", "kind": "change", "needs_yes": True, "priority": "P0", "score": 8.9,
     "title": "Pause ad set Broad 25-34: 3 days of spend and no sale",
     "card": {"title": "Pause ad set Broad 25-34", "why": "No purchase since Monday", "money": "Profit at stake 2,100"},
     "facts": {"spend_3d": 4200, "purchases": 0, "profit_at_stake": 2100}},
    {"id": "ex-2", "agent": "Inventory desk", "kind": "notice", "needs_yes": False, "priority": "P0", "score": 8.6,
     "title": "Red tote runs out of stock in 4 days at this pace",
     "card": {"why": "12 left, selling 3 a day"}, "facts": {"units_left": 12, "per_day": 3, "gross_margin_pct": 52}},
    {"id": "ex-3", "agent": "Founder desk", "kind": "notice", "needs_yes": False, "priority": "P0", "score": 8.5,
     "title": "Refunds doubled this week on the gift box", "card": {"why": "9 refunds against 4 last week"},
     "facts": {"refunds": 9, "refunds_last_week": 4}},
    {"id": "ex-4", "agent": "Creative desk", "kind": "suggestion", "needs_yes": False, "priority": "P2", "score": 5.6,
     "title": "The gift-box video is tired: clicks down 40% in a week",
     "card": {"why": "The same people have seen it 6 times"}, "facts": {"frequency": 6.1, "ctr_change_pct": -40}},
    {"id": "ex-5", "agent": "System", "kind": "notice", "needs_yes": False, "priority": "P2", "score": 5.0,
     "title": "Meta data is 3 days old: the sync failed", "card": {"why": "The token expired"}, "facts": {"days_old": 3}},
    {"id": "ex-6", "agent": "Retention desk", "kind": "suggestion", "needs_yes": True, "priority": "P3", "score": 4.1,
     "title": "Send a win-back message to 230 customers who have not bought in 90 days",
     "card": {"why": "They bought twice before"}, "facts": {"customers": 230}},
]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.alwayson.routing",
                                 description="Preview who would get which item, and when. Sends nothing.")
    ap.add_argument("brand", help="the brand folder, e.g. clients/example-brand")
    ap.add_argument("--example", action="store_true", help="made-up items instead of this brand's open items")
    ap.add_argument("--json", action="store_true", help="print JSON instead of text")
    a = ap.parse_args(argv)
    root = Path(a.brand)
    team, problems = load_team(root)
    if a.example:
        items = EXAMPLE_ITEMS
    else:
        from core.alwayson import comms, store
        items = comms.collect(root, store.connect(root))
    r = route(items, team, problems)
    if a.json:
        print(json.dumps(as_json(r), indent=2, default=str))
        return 0
    print("\n\n".join(text_for(b) for b in r.inboxes))
    if r.unassigned:
        print("\nNobody gets: " + "; ".join(str(i.get("title")) for i in r.unassigned))
    for x in r.problems:
        print(f"Recipients: {x}")
    print("\nPreview only: nothing was sent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
