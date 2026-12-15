"""People and access for the local owner console: who is asking, what their role lets them do, and the log.

<brand>/people.yaml (any brand; the file is optional):

    owner: owner@brand.com              # who "this computer" is when no key is given
    require_key_on_localhost: false     # true: even 127.0.0.1 needs a personal link (default true when the
                                        #   console is bound to anything other than 127.0.0.1)
    editor_can_pause: false             # true: editors may also Pause / Turn on ads
    money_visible_to: viewer            # who sees costs and profit: viewer (everyone, the default) | editor | guide | owner
    people:
      - {email: a@brand.com, role: editor, key_hash: "hmac-sha256:salt:...", added: 2026-11-28T10:00, added_by: owner}
      - {email: b@agency.com, role: editor, see_money: false}   # optional: this person only, either way
      - {email: c@agency.com, role: editor, modules: [today, manager, approvals]}   # optional: only these modules

Personal links are http://127.0.0.1:<port>/?k=<key>. The key is random, shown once, and only its HMAC-SHA256 is kept
(keyed with APPROVAL_LINK_SECRET from the brand's .env when it is set, else a random per-brand salt file,
<brand>/.people_salt). The console swaps ?k= for an HttpOnly cookie and redirects so the key leaves the address bar.

Who is asking:
  - a valid key (link, cookie or X-Console-Key header): that person and their role;
  - no people yet (no file, or an empty list): this computer is the owner, as before;
  - people exist, request from this computer, no key: still the owner, unless require_key_on_localhost is on AND at
    least one owner-role person has a link (so the owner is never locked out);
  - anyone else: nobody (every API call but GET /api/me answers 403).

Roles, each one including the ones above it: viewer < editor < guide < owner. POST_ROLES maps every POST route to the
role it needs; a POST that is not in the table is owner-only.

Modules (PRD 21 section 6): a person with a modules list may open only those modules (the owner always has all), and
<brand>/modules.yaml switches modules off for the whole brand (core/console/modules_routes.py). ROUTE_MODULES maps API
routes to modules; module_gate() is the check the server runs on every /api request: a route of a module the person
may not open, or that is off for the brand, answers 403.

Costs and profit: a person below money_visible_to (or with see_money: false) gets every /api JSON answer with the
money fields taken out (scrub(): COGS, unit costs, gross profit, profit after ads, POAS, margins, break-even, GP at
stake, metal prices and hedges); the screens that are mostly money answer 403 (MONEY_GET, money tables in Data) and
so do the POSTs that touch costs, goals or Profit to Meta (MONEY_POST). Ad spend, revenue, ROAS, orders, CPA, CPM and CTR
stay. This computer (no key) and every Owner always see everything. Every POST is written to
<brand>/outputs/console/access_log.jsonl with the person's email (masked wherever the console shows it). Keys are
never logged.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from datetime import datetime
from http.cookies import SimpleCookie
from pathlib import Path

import yaml

ROLES = ("viewer", "editor", "guide", "owner")
RANK = {r: i for i, r in enumerate(ROLES)}
LABEL = {"viewer": "Viewer", "editor": "Editor", "guide": "Agent guide", "owner": "Owner"}
CAN = {
    "viewer": "See every screen and the data; try what-ifs that save nothing.",
    "editor": "Also change goals, rules, costs, channels, sources and hedges; confirm, edit or add memories; approve the agent's proposed changes.",
    "guide": "Also give the agent instructions, notes and corrections, saved to its memory with your email on them.",
    "owner": "Everything, including people and links, the agent and sending switches, Pause / Turn on ads, and real ad changes.",
}
LOCAL = ("127.0.0.1", "::1", "::ffff:127.0.0.1")
SALT_FILE = ".people_salt"
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_lock = threading.Lock()

# Every POST route the console has, and the least role that may call it. Unknown routes: owner.
POST_ROLES: dict[str, tuple[str, str]] = {
    # owner controls
    "controls": ("owner", "Pause / Turn on an ad, ad set or campaign (editor too when people.yaml sets editor_can_pause)"),
    "agent/state": ("owner", "Turn the always-on agent on or off"),
    "agent/send": ("owner", "Turn the agent's sending on or off"),
    "agent/setup": ("owner", "Set up the always-on agent"),
    "cloud/backup": ("owner", "Push an immediate warehouse snapshot to Cloudflare R2 / S3 cloud backup"),
    "capi/switch": ("owner", "Turn Profit to Meta on or off (on only after every safety check passes; logged with who)"),
    "capi/test_send": ("owner", "Send one test profit event to Meta's Test events tab"),
    "capi/route": ("owner", "Choose how profit events reach Meta: this computer (batch) or the Cloudflare worker"),
    "capi/dry_run": ("editor", "Price the last 7 days of orders as profit events (nothing is sent)"),
    "settings/control_mode": ("owner", "How far the agent goes overall (real ad changes)"),
    "settings/autonomy": ("owner", "What the agent may do alone"),
    "settings/enhancement": ("owner", "Meta's creative extras for new launches"),
    "models/set": ("owner", "Pick the model and connection for one of the agent's jobs (Settings > Models)"),
    "models/load": ("editor", "Ask a provider which models its key can use (a free call; the list is saved)"),
    "brands/switch": ("owner", "Switch the brand this console shows (for everyone)"),
    "brands/create": ("owner", "Create a new isolated brand workspace and switch the console to it"),
    "setup/intake": ("owner", "Save setup interview answers and apply them to this brand's files"),
    "sources/env": ("owner", "Save secret API tokens to this brand's local .env file (write-only)"),
    "sources/upload": ("editor", "Upload a CSV data export or brand logo into this brand's folder"),
    "versions/promote": ("owner", "Make a rule version live"),
    "versions/rollback": ("owner", "Roll the rules back"),
    "people/add": ("owner", "Add a person and make their link"),
    "people/role": ("owner", "Change a person's role"),
    "people/remove": ("owner", "Remove a person (their link stops working)"),
    "people/new_link": ("owner", "Make a new link for a person (the old one stops working)"),
    "people/settings": ("owner", "require_key_on_localhost, editor_can_pause and money_visible_to (who sees costs and profit)"),
    "people/money": ("owner", "Let one person see costs and profit, or not, whatever their role"),
    # guide: instructions and notes to the agent
    "agent/say": ("guide", "Ask the agent, or give it a note (a note is saved to memory with your email)"),
    "agent/memory": ("guide", "Standing instructions (a guide's are saved as memory facts with their email)"),
    "agent/run": ("guide", "Ask the agent to run a pass now"),
    "agent/timer": ("guide", "Set a follow-up for the agent"),
    "agent/cancel": ("guide", "Cancel a pending message or timer"),
    "agent/feedback": ("guide", "Rate something the agent noticed as useful or not (tunes when it pings)"),
    "agent/digest": ("owner", "Send the agent's waiting digest to the owner now"),
    # editor: goals, rules, costs, channels, sources, hedges, memory, approvals
    "actions/decide": ("editor", "Approve or reject the agent's proposed change"),
    "manager/reject": ("editor", "Say no to an Ads Manager recommendation, with the reason (saved to the agent's memory)"),
    "manager/mode": ("owner", "Set what a click may do in Meta: read only, draft (staged, never published) or publish"),
    "goals/set": ("editor", "Set a goal"),
    "costs/sku": ("editor", "Change a product cost"),
    "costs/assumption": ("editor", "Change a cost assumption"),
    "costs/post_purchase": ("editor", "Switch a loss after the sale (RTO, returns, chargebacks) on or off, or change its numbers"),
    "settings/channel": ("editor", "Pick the channel the agent writes to"),
    "channels/test": ("editor", "Send a test message (only while sending is on)"),
    "approvals/test_email": ("editor", "Render the approval email to the outbox (sent only while sending is on)"),
    "sources/add": ("editor", "Save a source to connections.yaml (a preview without save is viewer)"),
    "sources/connectors/refresh": ("editor", "Re-read which Claude connectors exist"),
    "inputs/hedge": ("editor", "Record a hedge"),
    "stock/pull": ("editor", "Read the store's stock levels into inputs/stock.csv (read only on the store)"),
    "stock/propose": ("editor", "Save the stock-aware proposals as tickets (dry run, nothing sent to Meta)"),
    "pacing/propose": ("editor", "Save the pacing and sale-plan proposals as tickets (dry run, nothing sent to Meta)"),
    "pacing/playbook": ("editor", "Pick or drop a sale playbook template (inputs/sale_playbooks.yaml)"),
    "lift/test": ("editor", "Record a lift test (dates, regions, off days, Meta's result) in inputs/lift_tests.yaml"),
    "lift/factor": ("owner", "Confirm or turn off the incrementality factor (true ROAS = Meta ROAS x factor)"),
    "lift/design": ("viewer", "Re-run the lift test designer with other numbers (saves nothing)"),
    "prefs": ("viewer", "Save your own look and layout (theme, density, number style, rail and cards); changes no data"),
    "memory/confirm": ("editor", "Confirm a memory"),
    "memory/reject": ("editor", "Reject a memory"),
    "memory/retire": ("editor", "Retire a memory"),
    "memory/edit": ("editor", "Edit a memory"),
    "memory/add": ("editor", "Add a memory (a guide's carries their email as the source)"),
    "learn/draft": ("editor", "Accept or drop a rule draft from a rejection"),
    "versions/stage": ("editor", "Stage a rule version"),
    "versions/replay": ("editor", "Replay a rule version on past days"),
    "bench/track": ("editor", "Track a driver on the bench"),
    "bench/rule": ("editor", "Write a bench rule"),
    "bench/run": ("editor", "Run the bench (saves the result)"),
    "sim/run": ("editor", "Run the simulator and save the replay (write:false is viewer)"),
    "golden/run": ("editor", "Run the golden suite"),
    "evals/run": ("editor", "Run the saved evals"),
    "traces/dry_run": ("editor", "A dry-run daily run (nothing reaches Meta)"),
    "evals/gate/run": ("editor", "Run the release gate (unit tests, saved cases, 7 days of run checks)"),
    "evals/gate/ack": ("editor", "Accept one failed run check so the release gate skips it (with a reason)"),
    "traces/review": ("owner", "Ask Claude to review one run (a model's view, on the owner's plan; off unless act.review_runs)"),
    "lessons/refresh": ("editor", "Rebuild the lessons"),
    "ads/refresh": ("editor", "Read-only Meta pull, then the sync"),
    "refresh/meta": ("editor", "Read-only Meta pull, then the sync"),
    "today/live": ("editor", "Read today's numbers so far from Meta (read only, not stored)"),
    "ads/rebuild": ("editor", "Rebuild the local tables"),
    "ads/resync": ("editor", "Read-only resync of the catalogue, creatives and breakdowns, then the full build"),
    "controls/check": ("editor", "Read-only check that Claude reaches the Meta connector"),
    # viewer: what-ifs that save nothing
    "sim/whatif": ("viewer", "A what-if on one rule (saves nothing)"),
    "goals/test": ("viewer", "Test a goal (saves nothing)"),
    "curves/plan": ("viewer", "A budget plan on the curves (saves nothing)"),
}


# ------------------------------------------------------------------ people.yaml
def path(root: Path) -> Path:
    return Path(root) / "people.yaml"


def load(root: Path) -> dict:
    p = path(root)
    try:
        d = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, yaml.YAMLError):
        d = {}
    d = d if isinstance(d, dict) else {}
    ppl = [x for x in (d.get("people") if isinstance(d.get("people"), list) else []) if isinstance(x, dict) and x.get("email")]
    for x in ppl:
        x["email"] = str(x["email"]).strip().lower()
        x["role"] = str(x.get("role") or "viewer").strip().lower()
        if x["role"] not in RANK:
            x["role"] = "viewer"   # an unknown role gets the least, never more
        if "see_money" in x and not isinstance(x["see_money"], bool):
            x.pop("see_money")     # only a real true/false is an override
        if "modules" in x:
            x["modules"] = [str(m) for m in x["modules"] if m] if isinstance(x["modules"], list) else None
            if x["modules"] is None:
                x.pop("modules")   # anything but a list means every module
    d["people"] = ppl
    mv = str(d.get("money_visible_to") or "viewer").strip().lower()
    d["money_visible_to"] = mv if mv in RANK else "owner"   # a typo hides money, never shows it
    return d


def save(root: Path, d: dict) -> None:
    p = path(root)
    out = {"owner": d.get("owner") or None}
    for k in ("require_key_on_localhost", "editor_can_pause"):
        if k in d:
            out[k] = bool(d[k])
    if d.get("money_visible_to") in RANK:
        out["money_visible_to"] = d["money_visible_to"]
    out["people"] = [{k: x.get(k) for k in ("email", "role", "key_hash", "added", "added_by", "see_money", "modules") if x.get(k) is not None}
                     for x in d.get("people") or []]
    for k, v in d.items():          # keep anything else the owner wrote
        if k not in out:
            out[k] = v
    head = ("# People and access for this console (core/console/access.py). Keys are never stored here: key_hash is an\n"
            "# HMAC-SHA256 of the key. Roles: viewer < editor < guide < owner.\n")
    tmp = p.with_suffix(".yaml.tmp")
    tmp.write_text(head + yaml.safe_dump(out, sort_keys=False, allow_unicode=True), encoding="utf-8")
    tmp.replace(p)


def mask(email) -> str:
    s = str(email or "").strip()
    if "@" not in s:
        return s or ""
    user, dom = s.split("@", 1)
    return (user[:1] or "*") + "***@" + dom


# ------------------------------------------------------------------ keys
def _secret(root: Path, kind: str, create: bool = False) -> bytes | None:
    if kind == "env":
        from core.connect.connections import env
        s = env(root).get("APPROVAL_LINK_SECRET", "")
        return s.encode() if s else None
    f = Path(root) / SALT_FILE
    if f.exists():
        return f.read_text(encoding="utf-8").strip().encode() or None
    if not create:
        return None
    f.write_text(secrets.token_hex(32), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip().encode()


def hash_key(root: Path, key: str) -> str:
    """The stored form of a new key: hmac-sha256:<env|salt>:<hex>. Never the key itself."""
    from core.connect.connections import env
    kind = "env" if env(root).get("APPROVAL_LINK_SECRET") else "salt"
    sec = _secret(root, kind, create=True)
    return f"hmac-sha256:{kind}:" + hmac.new(sec, key.encode(), hashlib.sha256).hexdigest()


def _matches(root: Path, key: str, stored: str) -> bool:
    try:
        algo, kind, hexd = str(stored).split(":", 2)
    except ValueError:
        return False
    if algo != "hmac-sha256":
        return False
    sec = _secret(root, kind)
    if not sec:
        return False
    return hmac.compare_digest(hmac.new(sec, key.encode(), hashlib.sha256).hexdigest(), hexd)


def by_key(root: Path, key: str, d: dict | None = None) -> dict | None:
    if not key or len(key) > 200:
        return None
    d = d if d is not None else load(root)
    for x in d["people"]:
        if x.get("key_hash") and _matches(root, key, x["key_hash"]):
            return x
    return None


# ------------------------------------------------------------------ who is asking
def cookie_name(port: int) -> str:
    return f"aib_console_k_{int(port or 0)}"   # cookies ignore the port, so each console gets its own name


def key_from(headers, query: dict, port: int) -> tuple[str | None, str]:
    """(key, where it came from: link | header | cookie | '')."""
    if query.get("k"):
        return query["k"], "link"
    if headers.get("X-Console-Key"):
        return headers.get("X-Console-Key"), "header"
    c = SimpleCookie()
    try:
        c.load(headers.get("Cookie") or "")
    except Exception:
        return None, ""
    m = c.get(cookie_name(port))
    return (m.value, "cookie") if m and m.value else (None, "")


def require_key_on_localhost(d: dict, host: str) -> bool:
    v = d.get("require_key_on_localhost")
    return bool(v) if v is not None else host not in ("127.0.0.1", "localhost")


def identify(root: Path, client_ip: str, key: str | None, src: str, host: str = "127.0.0.1") -> dict:
    """{email, role, via, bad_key}. role None = nobody."""
    d = load(root)
    owner_email = str(d.get("owner") or "").strip() or "owner"
    if key:
        p = by_key(root, key, d)
        if p:
            return {"email": p["email"], "role": p["role"], "via": src, "bad_key": False}
        if src in ("link", "header"):
            return {"email": None, "role": None, "via": src, "bad_key": True}
        role = session_role(root, key) if src == "cookie" else None
        if role:   # signed in with the console password (the web link)
            return {"email": "password sign-in", "role": role, "via": "password", "bad_key": False}
        # a stale cookie (removed person, new link) is ignored: the rules below decide
    local = client_ip in LOCAL
    if not d["people"]:
        return {"email": owner_email, "role": "owner" if local else None, "via": "this computer" if local else "", "bad_key": False}
    owner_links = any(x["role"] == "owner" and x.get("key_hash") for x in d["people"])
    if local and not (require_key_on_localhost(d, host) and owner_links):
        return {"email": owner_email, "role": "owner", "via": "this computer", "bad_key": False}
    return {"email": None, "role": None, "via": "", "bad_key": False}


def needed(p: str, body: dict | None, d: dict | None = None) -> str:
    """The least role a POST to /api/<p> needs."""
    body = body if isinstance(body, dict) else {}
    if p in ("controls", "desk/levers/apply"):   # levers apply through controls: same rule
        return "editor" if (d or {}).get("editor_can_pause") else "owner"
    if p == "sim/run" and body.get("write") is False:
        return "viewer"
    if p == "sources/add" and not body.get("save"):
        return "viewer"
    if re.fullmatch(r"traces/[^/]+/review", str(p)):
        return POST_ROLES["traces/review"][0]
    if str(p).startswith("desk/"):   # the buyer's desk routes declare their own role (core/console/desk_routes.py)
        from core.console import desk_routes
        return desk_routes.post_role(p) or "owner"
    return POST_ROLES.get(p, ("owner", ""))[0]


def allowed(role: str | None, need: str) -> bool:
    return role in RANK and RANK[role] >= RANK[need]


def denied(need: str, who: dict) -> dict:
    have = LABEL.get(who.get("role") or "", "nobody")
    msg = (f"This needs the {LABEL[need]} role; you are signed in as {have}." if who.get("role")
           else "Open the console with your personal link (ask the owner for one).")
    return {"error": msg, "needs": need, "needs_label": LABEL[need], "role": who.get("role")}


def me(root: Path, who: dict) -> dict:
    from core.console import desk_routes
    desk_routes.load()
    d = load(root)
    role = who.get("role")
    routes = {k: needed(k, {"save": True}, d) for k in POST_ROLES}
    for dk in list(desk_routes.POST):
        routes[dk] = needed(dk, {"save": True}, d)
    return {"email": mask(who.get("email")) if who.get("email") else None, "role": role, "label": LABEL.get(role or "", None),
            "via": who.get("via"), "can": CAN.get(role or "", "Nothing yet: open the console with your personal link."),
            "roles": [{"role": r, "label": LABEL[r], "can": CAN[r]} for r in ROLES],
            "routes": routes,
            "editor_can_pause": bool(d.get("editor_can_pause")), "people": len(d["people"]),
            "see_money": sees_money(root, who, d), "money_visible_to": d["money_visible_to"]}


# ------------------------------------------------------------------ who sees costs and profit
MONEY_LABEL = {"viewer": "Everyone", "editor": "Editors and up", "guide": "Agent guides and owners", "owner": "Owners only"}

# Keys taken out of every /api JSON answer for a person who may not see money (at any depth). Ad metrics stay: spend,
# revenue, ROAS, orders, CPA and every cost_per_*, CPM, CPC, CTR, and the model's own cost_usd.
MONEY_KEY = re.compile(r"""^(?:
      .*cogs.*                                  # cogs, unit_cogs, share_of_cogs, cogs_source
    | .*profit.*                                # gross_profit, profit, profit_after_ads, profit_roas, net_profit_effect
    | gp | gp_.* | .*_gp | .*_gp_.*             # gp_rate, gp_at_stake, waiting_gp_at_stake, product_gp
    | .*poas.*                                  # poas, POAS_EXACT, campaign_retro_poas
    | .*margin(?!al).*                          # margin_tier, gross_margin_pct, margins (not marginal_roas)
    | .*break_?even.* | be | be_.*               # breakeven_roas, share_of_breakeven, ad_below_breakeven
    | cost | costs | unit_cost.* | .*_cost | .*_costs | cost_month | cost_index.* | cost_edit | landed_cost.*
    | .*hedge.*                                 # hedges, hedged, unhedged, has_hedge, hedged_vs_unhedged
    | gold | silver | metal_price.* | exposure
    | loss | losses | losses_off | .*_loss | .*_losses
)$""", re.X | re.I)
MONEY_KEEP = re.compile(r"^(?:cost_per_.*|cost_usd|.*_cost_usd)$", re.I)

# GET /api/<path> that are mostly money: 403 for such a person (and money tables in Data, checked apart).
MONEY_GET = {"costs": "Costs", "inputs": "Input costs", "profit": "Profit", "capi": "Profit to Meta",
             "capi/guide": "Profit to Meta", "goals": "Goals (they trade revenue against gross profit)",
             "goals/report": "The goals report", "versions/scorecard": "The rule scorecard"}
# POSTs that touch costs, hedges, goals or Profit to Meta: refused for such a person, whatever their role.
MONEY_POST = ("costs/", "inputs/hedge", "capi/", "goals/")
MONEY_TABLE = re.compile(r"cogs|cost|margin|poas|profit|hedge", re.I)


def is_money_key(k) -> bool:
    k = str(k)
    return bool(MONEY_KEY.match(k)) and not MONEY_KEEP.match(k)


def scrub(x):
    """A copy of an API answer with every money key taken out, at any depth. A dict at the top gets money_hidden."""
    def go(v):
        if isinstance(v, dict):
            return {k: go(w) for k, w in v.items() if not is_money_key(k)}
        if isinstance(v, (list, tuple)):   # a cost edit in a log or history is dropped whole: its words carry the numbers
            return [go(w) for w in v if not (isinstance(w, dict) and "cost_edit" in (w.get("kind"), w.get("event_type")))]
        return v
    out = go(x)
    if isinstance(out, dict):
        out["money_hidden"] = True
    return out


def _person_sees_money(x: dict, d: dict) -> bool:
    if x.get("role") == "owner":
        return True
    if isinstance(x.get("see_money"), bool):
        return x["see_money"]
    return allowed(x.get("role"), d.get("money_visible_to") or "viewer")


def sees_money(root: Path, who: dict, d: dict | None = None) -> bool:
    """This computer and every Owner: yes. Nobody: no. Else the person's own switch, then money_visible_to."""
    role = (who or {}).get("role")
    if role not in RANK:
        return False
    if role == "owner" or who.get("via") == "this computer":
        return True
    d = d if d is not None else load(root)
    x = next((p for p in d["people"] if p["email"] == str(who.get("email") or "").lower()), {})
    return _person_sees_money({**x, "role": role}, d)


def money_table(name: str, columns=()) -> bool:
    """A warehouse table or view that holds costs or profit: by its name, or any column scrub() would take out."""
    return bool(MONEY_TABLE.search(str(name or ""))) or any(is_money_key(c) for c in columns or ())


def money_denied(what: str = "This") -> dict:
    return {"error": f"{what} is hidden by the owner: costs and profit are private on this console.",
            "needs": "money", "needs_label": "Costs and profit", "money_hidden": True}


# ------------------------------------------------------------------ the log
def log_path(root: Path) -> Path:
    return Path(root) / "outputs" / "console" / "access_log.jsonl"


SAFE_FIELDS = ("ticket_id", "decision", "action", "level", "entity_id", "mode", "channel", "on", "kind", "id", "sku", "key",
               "name", "version", "input", "role")


def log_action(root: Path, who: dict, p: str, body: dict | None, status: int, need: str) -> None:
    body = body if isinstance(body, dict) else {}
    rec = {"at": datetime.now().isoformat(timespec="seconds"), "email": who.get("email"), "role": who.get("role"),
           "via": who.get("via"), "path": p, "needs": need, "status": int(status)}
    what = {k: body[k] for k in SAFE_FIELDS if k in body and isinstance(body[k], (str, int, float, bool)) and k != "k"}
    if p == "costs/assumption":
        what.pop("key", None); what["assumption"] = str(body.get("key", ""))[:80]
    if p.startswith("people/") and body.get("email"):
        what["person"] = mask(body.get("email"))
    if what:
        rec["what"] = {k: (str(v)[:120] if isinstance(v, str) else v) for k, v in what.items()}
    f = log_path(root)
    f.parent.mkdir(parents=True, exist_ok=True)
    with _lock, f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def read_log(root: Path, limit: int = 5000) -> list[dict]:
    f = log_path(root)
    if not f.is_file():
        return []
    out = []
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


# ------------------------------------------------------------------ people management (owner only)
def link(port: int, key: str, host: str = "127.0.0.1") -> str:
    return f"http://{host if host not in ('0.0.0.0', '', '::') else '127.0.0.1'}:{port}/?k={key}"


def people(root: Path) -> dict:
    d = load(root)
    return {"owner": d.get("owner"), "require_key_on_localhost": d.get("require_key_on_localhost"),
            "editor_can_pause": bool(d.get("editor_can_pause")),
            "money_visible_to": d["money_visible_to"], "money_label": MONEY_LABEL[d["money_visible_to"]],
            "people": [{"email": x["email"], "role": x["role"], "label": LABEL[x["role"]], "has_link": bool(x.get("key_hash")),
                        "added": x.get("added"), "added_by": x.get("added_by"), "see_money_override": x.get("see_money"),
                        "sees_money": _person_sees_money(x, d),
                        "modules": None if x["role"] == "owner" else x.get("modules")} for x in d["people"]],
            "roles": [{"role": r, "label": LABEL[r], "can": CAN[r]} for r in ROLES],
            "matrix": [{"route": k, "role": needed(k, {"save": True}, d), "what": v[1]} for k, v in POST_ROLES.items()],
            "file": f"clients/{Path(root).name}/people.yaml", "exists": path(root).exists()}


def _email(b: dict) -> str:
    e = str((b or {}).get("email") or "").strip().lower()
    if not EMAIL.match(e) or len(e) > 200:
        raise ValueError("give a valid email")
    return e


def _role(b: dict) -> str:
    r = str((b or {}).get("role") or "").strip().lower()
    if r not in RANK:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    return r


def _keep_owner(d: dict, host: str) -> None:
    """With require_key_on_localhost on, the last owner-role link may not go: the owner is never locked out."""
    if d.get("require_key_on_localhost") and not any(x["role"] == "owner" and x.get("key_hash") for x in d["people"]):
        raise ValueError("require_key_on_localhost is on: keep at least one Owner with a link, or turn that off first")


def manage(root: Path, action: str, b: dict, by: str, port: int, host: str = "127.0.0.1") -> dict:
    """POST people/<action>. add {email, role} and new_link {email} return the link once; it is never shown again."""
    b = b or {}
    with _lock:
        d = load(root)
        if action == "settings":
            for k in ("require_key_on_localhost", "editor_can_pause"):
                if k in b:
                    d[k] = bool(b[k])
            if "money_visible_to" in b:
                mv = str(b.get("money_visible_to") or "").strip().lower()
                if mv not in RANK:
                    raise ValueError(f"money_visible_to must be one of {', '.join(ROLES)}")
                d["money_visible_to"] = mv
            _keep_owner(d, host)
            save(root, d)
            return people(root)
        e = _email(b)
        hit = next((x for x in d["people"] if x["email"] == e), None)
        out: dict = {}
        if action == "add":
            if hit:
                raise ValueError(f"{mask(e)} is already here; change their role or make a new link")
            key = secrets.token_urlsafe(24)
            entry = {"email": e, "role": _role(b), "key_hash": hash_key(root, key),
                     "added": datetime.now().isoformat(timespec="minutes"), "added_by": by}
            mods = _modules(b.get("modules")) if "modules" in b else None
            if mods is not None and entry["role"] != "owner":
                entry["modules"] = mods
            d["people"].append(entry)
            if not d.get("owner") and by and "@" in str(by):
                d["owner"] = by
            out = {"link": link(port, key, host), "shown_once": True}
        elif hit is None:
            raise ValueError(f"no one with the email {mask(e)}")
        elif action == "role":
            hit["role"] = _role(b)
        elif action == "money":   # {email, see_money: true | false | null (follow the setting)}
            v = b.get("see_money")
            if v is None:
                hit.pop("see_money", None)
            elif isinstance(v, bool):
                hit["see_money"] = v
            else:
                raise ValueError("see_money is true, false or null")
        elif action == "remove":
            d["people"] = [x for x in d["people"] if x["email"] != e]
        elif action == "new_link":
            key = secrets.token_urlsafe(24)
            hit["key_hash"] = hash_key(root, key)
            out = {"link": link(port, key, host), "shown_once": True}
        else:
            raise ValueError("action is add, role, remove, new_link, money or settings")
        _keep_owner(d, host)
        save(root, d)
    return {**people(root), **out, "email": e, "done": action}


def _modules(v) -> list[str] | None:
    """A modules list from a request: None (every module) or known module ids, in order, no repeats."""
    if v is None:
        return None
    if not isinstance(v, list):
        raise ValueError("modules is a list of module ids, or null for every module")
    from core.console import modules_routes
    known = set(modules_routes.ids())
    bad = [str(m) for m in v if str(m) not in known]
    if bad:
        raise ValueError(f"no module called {', '.join(bad[:3])}")
    return list(dict.fromkeys(str(m) for m in v))


def set_modules(root: Path, email: str, modules: list[str] | None) -> dict:
    """The modules one person may open (None: every module). The owner role always has everything."""
    e = _email({"email": email})
    mods = _modules(modules)
    with _lock:
        d = load(root)
        hit = next((x for x in d["people"] if x["email"] == e), None)
        if hit is None:
            raise ValueError(f"no one with the email {mask(e)}")
        if hit["role"] == "owner" and mods is not None:
            raise ValueError("an Owner always has every module")
        if mods is None:
            hit.pop("modules", None)
        else:
            hit["modules"] = mods
        save(root, d)
    return {"person": e, "modules": mods}


# ------------------------------------------------------------------ modules: which routes belong to which module
# API path (after /api/) or path prefix -> the module ids (hubs.js tab ids) it serves. A route serving several modules
# is open when any of them is open. Routes not listed here (me, people, prefs, settings, brands, status, overview,
# brief, sync, verify, explain, desk/modules, ...) belong to no module and are never refused for this reason.
# Ids that are not in the current catalog are ignored, so a renamed tab never locks anyone out.
_CRM = ("crm-today", "crm-pipeline", "crm-calls", "crm-reps", "crm-learning", "crm-contracts", "crm-onboarding", "access")
ROUTE_MODULES: dict[str, tuple[str, ...]] = {
    "actions": ("board",), "approvals": ("approvals",), "desk/approvals": ("approvals",),
    "desk/board": ("board",), "today": ("today",), "manager": ("manager",),
    # shared by the whole shell (the live sync poll, the agent switch, the ask box): never refused for a module
    "today/live": (), "agent/state": (), "agent/say": (),
    "desk/launch": ("launch",), "desk/plan": ("plan",), "desk/playbooks": ("playbooks",),
    "pacing": ("pacing",), "curves": ("budget",), "goals": ("goals",), "desk/goal": ("goals",),
    "desk/analysis": ("analysis", "ads", "ad-analytics"), "desk/ad-analytics": ("ads", "ad-analytics", "analysis"),
    "desk/value-rules": ("valuerules",), "capi": ("capi",), "signals": ("signals",), "compliance": ("signals",),
    "desk/history": ("history",),
    "desk/google": ("google-overview", "google-keywords", "google-audit", "creative-google"),
    "desk/creative": ("creative-static", "creative-video", "creative-influencers", "creative-google"),
    "desk/studio": ("creative-static", "creative-video", "creative-influencers", "creative-google"),
    "desk/seo": ("seo-geo", "seo-audit", "seo-content", "seo-aeo-board", "seo-launch"), "desk/moves": ("weekly-moves",), "desk/lp": ("lp-builder", "lp-cro", "lp-speed"),
    "desk/library": ("library", "library-mine"),
    "desk/bottleneck": ("bottleneck",),
    "desk/ret": ("ret-overview", "ret-email", "ret-flows", "ret-messages"),
    "profit": ("profit",), "desk/founder": ("founder",), "costs": ("costs",), "inputs": ("inputs",),
    "shipping": ("shipping",), "stock": ("stock",), "desk/catalog-stock": ("stock",), "desk/reorder": ("founder-stock",),
    "desk/brand-brain": ("brandbrain",), "desk/brandbrain": ("brandbrain",), "desk/knowledge": ("brandbrain",),
    "desk/coherence": ("coherence",), "memory": ("memory",), "lessons": ("lessons",),
    "learn": ("learn",), "versions": ("learn",), "golden": ("learn",), "bench": ("learn",),
    "desk/experiment-log": ("experiment-log",), "desk/experiments": ("experiments",), "lift": ("lift",),
    "desk/control": ("control-center",), "sources": ("sources",), "data": ("data",), "rules": ("rules",),
    "log": ("log",), "traces": ("traces",), "trace": ("traces",), "evals": ("traces",),
    "desk/agents": ("agent-os", "agents"), "agent": ("agent", "agents"), "desk/crm": _CRM,
}


def route_modules(p: str) -> tuple[str, ...]:
    """The modules an API path belongs to (longest prefix match), or () for a route of no module."""
    p = str(p or "").strip("/")
    if p.startswith("api/"):
        p = p[4:]
    while p:
        if p in ROUTE_MODULES:
            return ROUTE_MODULES[p]
        if "/" not in p:
            return ()
        p = p.rsplit("/", 1)[0]
    return ()


def module_gate(root: Path, who: dict, p: str, d: dict | None = None) -> dict | None:
    """None when the person may use this route; else the 403 answer. The server calls this for every /api/<p>
    request after the role check: a module that is off for the brand, or not on the person's list, is refused."""
    mods = route_modules(p)
    if not mods:
        return None
    try:
        from core.console import modules_routes as mr
        known = set(mr.ids())
        mods = tuple(m for m in mods if m in known)
        if not mods:
            return None
        ok = set(mr.allowed_ids(root, who or {}, d))
    except Exception:
        return None               # a broken modules file never locks the console
    if any(m in ok for m in mods):
        return None
    name = next((x["label"] for x in mr.catalog() if x["id"] == mods[0]), mods[0])
    off = not mr.brand_enabled(root).get(mods[0], True)
    msg = (f"{name} is switched off for this brand (Settings > Modules)." if off else
           f"You do not have {name}. Ask the owner to add it to your modules.")
    return {"error": msg, "needs": "module", "needs_label": name, "module": mods[0], "role": (who or {}).get("role")}


# ------------------------------------------------------------------ an agent guide's words become memory facts
def guide_note(root: Path, text: str, email: str, subject: str = "account", kind: str | None = None) -> dict:
    """One guide instruction or note as an active memory fact: source guide:<email>, source_by <email>."""
    from core.console import memory_screen
    return memory_screen.write(root, "add", {"statement": text, "kind": kind or "", "subject": subject},
                               by=email, source=f"guide:{email}")


def guide_post(root: Path, p: str, b: dict, who: dict) -> dict | None:
    """A guide's agent/say note, agent/memory and memory/add go to memory with their email. None: use the normal route."""
    if who.get("role") != "guide":
        return None
    email = who["email"]
    if p == "memory/add":
        return guide_note(root, str(b.get("statement") or ""), email, str(b.get("subject") or "account"), b.get("kind") or None)
    if p == "agent/memory":     # a guide never overwrites the owner's standing instructions; each line is a fact
        text = str(b.get("instructions") or "").strip()
        if not text:
            raise ValueError("write the instruction first")
        if len(text) > 20000:
            raise ValueError("keep instructions under 20,000 characters")
        lines = [re.sub(r"^\s*(?:[-*]|\d+[.)])\s+", "", ln).strip() for ln in text.splitlines()]
        lines = [ln for ln in lines if ln and not ln.startswith("#")][:50]
        facts = [guide_note(root, ln, email) for ln in lines]
        _instructions_log(root, f"{len(facts)} instruction(s) from {mask(email)} (agent guide) saved to memory")
        return {"saved": True, "as": "memory facts", "facts": [f.get("id") for f in facts]}
    if p == "agent/say" and str(b.get("kind") or "question") == "note":
        text = str(b.get("text") or "").strip()
        if not text:
            raise ValueError("write something, as a question or a note")
        fact = guide_note(root, text[:2000], email)
        from core.console import agent
        r = agent.say(root, text, "note")
        return {**r, "fact": fact.get("id")}
    return None


def _instructions_log(root: Path, line: str) -> None:
    try:
        from core.alwayson import memory
        f = memory.folder(root) / "progress" / "_instructions_log.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("a", encoding="utf-8") as fh:
            fh.write(f"- {time.strftime('%Y-%m-%d %H:%M')} {line}\n")
    except Exception:
        pass


# ------------------------------------------------------------------ the web link: tunnels, a password, sessions
# When the console is opened from the internet through a tunnel (Cloudflare Tunnel, ngrok) or a reverse proxy, the
# tunnel connects from this computer, so the peer address is 127.0.0.1. Such a request carries the proxy's headers or a
# public Host name; client_ip() then answers "remote:..." so it is never taken for this computer. A remote person signs
# in with the brand's console password (one password, one role, set on this computer) or with a personal link.
#
#   python -m core.console.access password <brand folder> [--role owner|editor|guide|viewer]   (asks twice, hides input)
#   python -m core.console.access password <brand folder> --off                                (turns password sign-in off)
#
# <brand>/.console_password.json keeps only a PBKDF2-SHA256 hash (310,000 rounds, random salt) and the role.
# <brand>/.console_sessions.json keeps only SHA-256 hashes of session tokens, each with its role and an expiry (30 days).
# Setting or turning off the password ends every session. Sign-in tries: 8 per 10 minutes per address.

FORWARD_HEADERS = ("Cf-Connecting-Ip", "Cf-Ray", "X-Forwarded-For", "X-Real-Ip", "Forwarded", "Ngrok-Trace-Id")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "")
PW_FILE, SESS_FILE = ".console_password.json", ".console_sessions.json"
SESSION_DAYS = 30
PW_ROUNDS = 310_000
_tries: dict[str, list[float]] = {}


def client_ip(headers, peer: str, host_header: str | None) -> str:
    """The address that is asking. Anything that came through a tunnel or proxy, or asked for a public host name, is
    remote, even though the tunnel itself connects from 127.0.0.1."""
    for h in FORWARD_HEADERS:
        v = headers.get(h)
        if v:
            return "remote:" + str(v).split(",")[0].strip()[:64]
    hh = str(host_header or "").rsplit(":", 1)[0].strip("[]").lower() if not str(host_header or "").startswith("[") \
        else str(host_header).split("]")[0].strip("[").lower()
    if hh not in LOCAL_HOSTS:
        return "remote:host:" + hh[:100]
    return peer


def is_https(headers) -> bool:
    return str(headers.get("X-Forwarded-Proto") or "").lower() == "https" or "https" in str(headers.get("Cf-Visitor") or "")


def _pw_hash(password: str, salt: bytes, rounds: int = PW_ROUNDS) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds).hex()


def password_info(root: Path) -> dict:
    p = Path(root) / PW_FILE
    try:
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        d = {}
    return {"set": bool(d.get("hash")), "role": d.get("role"), "set_at": d.get("set_at")}


def set_password(root: Path, password: str | None, role: str = "owner") -> dict:
    """Set (or with None turn off) the console password. Every session ends either way."""
    root = Path(root)
    if role not in RANK:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    p = root / PW_FILE
    if password is None:
        p.unlink(missing_ok=True)
    else:
        if len(password) < 10:
            raise ValueError("use at least 10 characters")
        salt = secrets.token_bytes(16)
        p.write_text(json.dumps({"hash": _pw_hash(password, salt), "salt": salt.hex(), "rounds": PW_ROUNDS, "role": role,
                                 "set_at": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
    (root / SESS_FILE).unlink(missing_ok=True)
    return password_info(root)


def check_password(root: Path, password: str) -> str | None:
    """The role the password signs in as, or None."""
    p = Path(root) / PW_FILE
    try:
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        return None
    if not d.get("hash") or not isinstance(password, str) or not password:
        return None
    got = _pw_hash(password, bytes.fromhex(d["salt"]), int(d.get("rounds") or PW_ROUNDS))
    if not hmac.compare_digest(got, d["hash"]):
        return None
    return d.get("role") or "owner"


def may_try(ip: str, now: float | None = None, limit: int = 8, window: float = 600) -> bool:
    """Rate limit for sign-in tries, per address (in memory: a restart forgets)."""
    now = now or time.time()
    with _lock:
        xs = [t for t in _tries.get(ip, []) if now - t < window]
        if len(xs) >= limit:
            _tries[ip] = xs
            return False
        xs.append(now)
        _tries[ip] = xs
        return True


def _sessions(root: Path) -> dict:
    p = Path(root) / SESS_FILE
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        return {}


def _save_sessions(root: Path, d: dict) -> None:
    from core.common import write_json_atomic
    write_json_atomic(Path(root) / SESS_FILE, d)


def new_session(root: Path, role: str) -> str:
    token = secrets.token_urlsafe(32)
    with _lock:
        d = {k: v for k, v in _sessions(root).items() if v.get("expires", 0) > time.time()}
        d[hashlib.sha256(token.encode()).hexdigest()] = {"role": role, "created": int(time.time()),
                                                         "expires": int(time.time() + SESSION_DAYS * 86400)}
        _save_sessions(root, d)
    return token


def session_role(root: Path, token: str | None) -> str | None:
    if not token:
        return None
    with _lock:
        s = _sessions(root).get(hashlib.sha256(token.encode()).hexdigest())
        if not s or s.get("expires", 0) < time.time() or not password_info(root)["set"]:
            return None
        return s.get("role")


def end_session(root: Path, token: str | None) -> None:
    if not token:
        return
    with _lock:
        d = _sessions(root)
        if d.pop(hashlib.sha256(token.encode()).hexdigest(), None) is not None:
            _save_sessions(root, d)


LOGIN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sign in · AI Blocks D2C OS</title><meta name="robots" content="noindex,nofollow">
<style>
:root{color-scheme:light dark;--bg:#fafafa;--fg:#111;--muted:#6b6b6b;--line:#dedede;--panel:#fff}
@media (prefers-color-scheme:dark){:root{--bg:#0b0c0e;--fg:#f2f3f5;--muted:#9aa0a8;--line:#24272c;--panel:#131519}}
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
form{width:min(360px,calc(100vw - 32px));display:grid;gap:14px;padding:28px;background:var(--panel);border:1px solid var(--line);border-radius:12px}
h1{margin:0;font-size:18px;font-weight:600}p{margin:0;color:var(--muted);font-size:13px}
label{display:grid;gap:6px;font-size:13px;color:var(--muted)}
input{font:inherit;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:transparent;color:var(--fg)}
input:focus-visible,button:focus-visible{outline:2px solid var(--fg);outline-offset:2px}
button{font:inherit;font-weight:600;padding:10px 12px;border:0;border-radius:8px;background:var(--fg);color:var(--bg);cursor:pointer}
button[disabled]{opacity:.6;cursor:default}.err{color:#d98a92;min-height:20px}
</style></head><body>
<form id="f"><h1>AI Blocks D2C OS</h1><p>Sign in with the console password.</p>
<label>Password<input id="pw" type="password" autocomplete="current-password" required autofocus></label>
<button id="b" type="submit">Sign in</button><p class="err" id="e" role="alert"></p></form>
<script>
document.getElementById("f").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const b = document.getElementById("b"), e = document.getElementById("e");
  b.disabled = true; e.textContent = "";
  try {
    const r = await fetch("/login", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({password: document.getElementById("pw").value})});
    const j = await r.json().catch(() => ({}));
    if (r.ok) { location.replace("/"); return; }
    e.textContent = j.error || "That did not work. Try again.";
  } catch (x) { e.textContent = "The console did not answer. Is the computer on?"; }
  b.disabled = false;
});
</script></body></html>"""


def main(argv: list[str] | None = None) -> int:
    import argparse
    import getpass
    ap = argparse.ArgumentParser(prog="python -m core.console.access", description="The console's web password.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pw = sub.add_parser("password", help="set, show or turn off the console password for a brand")
    pw.add_argument("brand", help="the brand folder, e.g. clients/brand-01")
    pw.add_argument("--role", default="owner", choices=ROLES)
    pw.add_argument("--off", action="store_true", help="turn password sign-in off (ends every session)")
    pw.add_argument("--status", action="store_true", help="only say whether a password is set")
    a = ap.parse_args(argv)
    root = Path(a.brand)
    if not root.is_dir():
        print(f"no folder {root}")
        return 2
    if a.status:
        print(json.dumps(password_info(root)))
        return 0
    if a.off:
        set_password(root, None)
        print("Password sign-in is off; every session has ended.")
        return 0
    p1 = getpass.getpass("New console password (10+ characters): ")
    p2 = getpass.getpass("Same again: ")
    if p1 != p2:
        print("They did not match; nothing changed.")
        return 1
    try:
        info = set_password(root, p1, a.role)
    except ValueError as e:
        print(f"Not set: {e}")
        return 1
    print(f"Set. It signs in as {LABEL[info['role']]}. Every older session has ended.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
