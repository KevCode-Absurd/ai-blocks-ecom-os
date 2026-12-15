"""Modules per brand and per person (PRD 21 section 6, the mothership scoping).

A module is one screen of the console: a tab (or a tab inside a group) in core/console/ui/hubs.js. The catalog is read
from hubs.js itself, so it never drifts from the navigation; FALLBACK below is used only if hubs.js cannot be read.

    clients/<brand>/modules.yaml   which modules this brand uses. Every module is on unless it is listed false:
                                       modules: {seo-geo: false, crm-today: false}
                                   Workspace Settings, Modules and People are always on, so nobody can switch off the
                                   way back.
    people.yaml, per person        modules: [today, manager, approvals]   the modules that person may open.
                                   No list: every module. The owner (and this computer) always has everything.

    GET  /api/desk/modules                      {catalog:[{id,label,hub,hub_label}], brand_enabled:{id:bool},
                                                 allowed:[ids this person may open, on for this brand], locked:[ids]}
                                                 an owner also gets people:{email: [ids] | null}
    POST /api/desk/modules/brand  {id, on}      owner: switch one module on or off for this brand
    POST /api/desk/modules/person {person, modules}   owner: the modules one person may open (null: all of them)

The server refuses (403) a route that belongs to a module the person may not open or that is off for the brand:
access.module_gate(root, who, path) with the route->module map access.ROUTE_MODULES.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

import yaml

from core.console.desk_routes import get, post

HUBS_JS = Path(__file__).resolve().parent / "ui" / "hubs.js"
# Never off for a brand and open to every person: where modules are switched back on, and each person's own view of
# their role. Ids missing from the catalog are skipped; with none of them there, the first Settings tab is locked.
LOCKED = ("settings", "modules", "people")
_lock = threading.Lock()
_cache: dict = {"mtime": None, "catalog": None}

# A copy of the leaf tabs in hubs.js (10 Dec 2026, after the PRD 21 navigation pass), used only when hubs.js cannot be
# read or parsed. test_modules_permissions checks the route map against the live catalog.
FALLBACK = [
    ("board", "Board", [("board", "Board"), ("agent-os", "Agents"), ("agent", "Always-on"), ("approvals", "Approval channels")]),
    ("today", "Meta Ads", [("today", "Overview"), ("weekly-moves", "This week's moves"), ("manager", "Campaigns"), ("brand-structure", "Funnel Spend"), ("ads", "Creatives"), ("analysis", "Breakdowns"), ("pacing", "Pacing"), ("budget", "Budget Curves"), ("goals", "Goals & Floors"), ("signals", "Signals & Tracking"), ("capi", "Profit CAPI"), ("valuerules", "Value Rules"), ("history", "Account History")]),
    ("launch", "Launch Studio", [("launch", "Launch Studio"), ("plan", "Plan Next"), ("playbooks", "Playbooks")]),
    ("google-overview", "Google Ads", [("google-overview", "Overview"), ("google-keywords", "Keywords & Negatives"), ("google-audit", "Feed & Bidding Audit"), ("creative-google", "Ad Copy")]),
    ("creative-static", "Creative Studio", [("creative-static", "Static Ads"), ("creative-video", "Video Ads"), ("creative-influencers", "Influencers & UGC")]),
    ("seo-geo", "SEO & AEO", [("seo-geo", "AEO / GEO (AI Search)"), ("seo-research", "Keywords & Competitors"), ("seo-aeo-board", "AEO Query Board"), ("seo-audit", "Technical Audit"), ("seo-launch", "SEO Launch & Watch"), ("seo-content", "Content Studio")]),
    ("lp-builder", "Landing Pages & CRO", [("lp-builder", "Page Builder & Cloner"), ("lp-cro", "CRO & Heatmaps"), ("lp-speed", "Site Speed")]),
    ("ret-overview", "Retention", [("ret-overview", "Overview & Calendar"), ("ret-email", "Email Studio"), ("ret-flows", "Automated Flows"), ("ret-messages", "SMS, WhatsApp & Push")]),
    ("profit", "Profit & Costs", [("profit", "Campaign Profit"), ("founder", "Founder P&L"), ("costs", "Unit Costs"), ("inputs", "Input Costs"), ("shipping", "Shipping & RTO"), ("stock", "Catalog Stock"), ("founder-stock", "Reorder Planner")]),
    ("brandbrain", "Brand Brain", [("brandbrain", "Brand files"), ("coherence", "Coherence"), ("memory", "Brand Memory"), ("lessons", "Performance Lessons"), ("learn", "Evals")]),
    ("experiment-log", "Experiments & Lift", [("experiment-log", "Experiment Log"), ("experiments", "Ad Tests"), ("lift", "Incrementality & Lift")]),
    ("agency-matrix", "Agency", [("agency-matrix", "Brand Portfolio"), ("crm-today", "Sales Today"), ("crm-pipeline", "Pipeline"), ("crm-calls", "Sales Calls"), ("crm-reps", "Rep Coaching"), ("crm-learning", "Sales Learning"), ("crm-contracts", "Contracts"), ("crm-onboarding", "Client Onboarding"), ("access", "Access Checklist")]),
    ("bottleneck", "Bottleneck", [("bottleneck", "Bottleneck analysis")]),
    ("library", "Skills library", [("library", "Library"), ("library-mine", "My skills")]),
    ("settings", "Settings", [("settings", "Workspace"), ("setup", "Brand details"), ("onboarding", "Add a brand"), ("people", "People & permissions"), ("modules", "Modules"), ("connections", "Connections"), ("control-center", "System & Connections"), ("sources", "Sources"), ("data", "Warehouse Data"), ("rules", "Safety Rules"), ("log", "Activity Log"), ("traces", "AI Traces")]),
]

_PAIR = re.compile(r"\{\s*id:\s*\"([^\"]+)\"\s*,\s*label:\s*\"([^\"]*)\"")


def parse_hubs(text: str) -> list[dict]:
    """The leaf tabs of the HUBS array in hubs.js: [{id, label, hub, hub_label}]. A hub is an object with tabs:, a
    group is one with children: (not a module itself); everything else is a tab, i.e. a module."""
    a = text.find("const HUBS")
    if a < 0:
        return []
    b = text.find("\n  ];", a)
    body = text[a:b if b > 0 else len(text)]
    marks = list(_PAIR.finditer(body))
    out, seen, hub = [], set(), None
    for i, m in enumerate(marks):
        tail = body[m.end(): marks[i + 1].start() if i + 1 < len(marks) else len(body)]
        if re.search(r"\btabs\s*:", tail):
            hub = (m.group(1), m.group(2))
        elif re.search(r"\bchildren\s*:", tail):
            continue
        elif hub and m.group(1) not in seen:
            seen.add(m.group(1))
            out.append({"id": m.group(1), "label": m.group(2), "hub": hub[0], "hub_label": hub[1]})
    return out


def _fallback() -> list[dict]:
    return [{"id": t, "label": tl, "hub": h, "hub_label": hl} for h, hl, tabs in FALLBACK for t, tl in tabs]


def catalog() -> list[dict]:
    """Every module, in navigation order (cached until hubs.js changes)."""
    try:
        mt = HUBS_JS.stat().st_mtime
    except OSError:
        return _fallback()
    with _lock:
        if _cache["mtime"] == mt and _cache["catalog"]:
            return _cache["catalog"]
        try:
            cat = parse_hubs(HUBS_JS.read_text(encoding="utf-8"))
        except OSError:
            cat = []
        cat = cat if len(cat) >= 5 else _fallback()
        _cache.update(mtime=mt, catalog=cat)
        return cat


def ids() -> list[str]:
    return [m["id"] for m in catalog()]


def locked() -> list[str]:
    cat = catalog()
    got = [m["id"] for m in cat if m["id"] in LOCKED]
    return got or [m["id"] for m in cat if m["hub"] == "settings"][:1]


# ------------------------------------------------------------------ per brand
def brand_path(root: Path) -> Path:
    return Path(root) / "modules.yaml"


def _brand_raw(root: Path) -> dict:
    p = brand_path(root)
    try:
        d = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, yaml.YAMLError):
        d = {}
    m = (d or {}).get("modules") if isinstance(d, dict) else None
    return {str(k): v for k, v in m.items()} if isinstance(m, dict) else {}


def brand_enabled(root: Path) -> dict[str, bool]:
    """{module id: on?} for every module. On unless modules.yaml says false; Settings is always on."""
    raw = _brand_raw(root)
    lk = set(locked())
    return {i: True if i in lk else raw.get(i) is not False for i in ids()}


def set_brand(root: Path, mid: str, on: bool) -> dict[str, bool]:
    if mid not in ids():
        raise ValueError(f"no module called {mid}")
    if mid in locked() and not on:
        raise ValueError(f"{mid} stays on: it is where modules are switched back on, or a person's own view")
    with _lock:
        raw = _brand_raw(root)
        if on:
            raw.pop(mid, None)               # on is the default: keep the file to what is off
        else:
            raw[mid] = False
        head = ("# Modules this brand uses (core/console/modules_routes.py). Every module is on unless listed false here.\n"
                "# Settings > Modules changes this file.\n")
        p = brand_path(root)
        tmp = p.with_suffix(".yaml.tmp")
        tmp.write_text(head + yaml.safe_dump({"modules": raw}, sort_keys=True, allow_unicode=True), encoding="utf-8")
        tmp.replace(p)
    return brand_enabled(root)


# ------------------------------------------------------------------ per person
def person_allowed(root: Path, who: dict, d: dict | None = None) -> list[str] | None:
    """The modules this person may open by their own list, or None for every module (the owner, this computer, a
    password sign-in, or a person with no list)."""
    from core.console import access
    who = who or {}
    if who.get("role") == "owner" or who.get("via") == "this computer":
        return None
    d = d if d is not None else access.load(root)
    email = str(who.get("email") or "").strip().lower()
    x = next((p for p in d["people"] if p["email"] == email), None)
    if not x or x.get("role") == "owner":
        return None
    mods = x.get("modules")
    return [str(m) for m in mods] if isinstance(mods, list) else None


def allowed_ids(root: Path, who: dict, d: dict | None = None) -> list[str]:
    """What this person may open now: on for the brand and on their list. The locked tabs (Workspace settings,
    Modules, People) stay open to everyone, so the console always has a way back; roles still decide what they may
    change there."""
    on = brand_enabled(root)
    mine = person_allowed(root, who, d)
    lk = set(locked())
    return [i for i in ids() if on.get(i, True) and (mine is None or i in mine or i in lk)]


def _who(ctx: dict) -> dict:
    ctx = ctx or {}
    return {"email": ctx.get("by"), "role": ctx.get("role"), "via": ctx.get("via")}


@get("desk/modules")
def modules(root, q, ctx):
    from core.console import access
    d = access.load(root)
    who = _who(ctx)
    out = {"catalog": catalog(), "brand_enabled": brand_enabled(root), "allowed": allowed_ids(root, who, d),
           "locked": locked(), "file": f"clients/{Path(root).name}/modules.yaml"}
    if who.get("role") == "owner":
        out["people"] = {p["email"]: (p.get("modules") if isinstance(p.get("modules"), list) else None) for p in d["people"]}
    return out


@post("desk/modules/brand", role="owner", write=True)
def modules_brand(root, body, ctx):
    mid = str((body or {}).get("id") or "").strip()
    on = (body or {}).get("on")
    if not isinstance(on, bool):
        raise ValueError("on is true or false")
    en = set_brand(root, mid, on)
    return {"ok": True, "id": mid, "on": en.get(mid), "brand_enabled": en, "allowed": allowed_ids(root, _who(ctx))}


@post("desk/modules/person", role="owner", write=True)
def modules_person(root, body, ctx):
    from core.console import access
    body = body or {}
    mods = body.get("modules")
    if mods is not None and not isinstance(mods, list):
        raise ValueError("modules is a list of module ids, or null for every module")
    if mods is not None:
        known = set(ids())
        bad = [m for m in mods if str(m) not in known]
        if bad:
            raise ValueError(f"no module called {', '.join(map(str, bad[:3]))}")
        mods = list(dict.fromkeys(str(m) for m in mods))
    r = access.set_modules(root, str(body.get("person") or body.get("email") or ""), mods)
    return {"ok": True, **r}


# The Approval channels screen's mailbox check is a desk route too (desk/approvals/imap_check): importing the screen
# registers it. The lead may add "approvals_screen" to desk_routes.MODULES instead; a second import changes nothing.
try:
    import importlib

    importlib.import_module("core.console.approvals_screen")
except Exception:      # pragma: no cover
    pass
