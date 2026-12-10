"""Sources for the owner's console: every place the agent's data comes from, how it gets here, and how to add one.

    sources(root)                    GET /api/sources: the sources list, the flow map, Claude connectors, the admin block
    connectors(root)                 GET /api/sources/connectors: the cached `claude mcp list` (plus "checking" while it runs)
    refresh_connectors(root)         POST /api/sources/connectors/refresh: run `claude mcp list` in a background thread
    add_source(root, body)           POST /api/sources/add {kind, route, fields, save?}: what the owner must give, then save

One entry per source the brand uses or could use: Meta ads, store orders, store daily totals, product costs, market
prices (inputs/cost_index_rules.yaml), shipping (optional: inputs/shipments.csv) and the messaging channels. Freshness comes from the Data screen's pipeline
(core/console/explore.py) and the warehouse, opened read_only. Each entry says where it lands (core/connect/sync.py,
dlt_sources.py), which tables hold it, which checks look at it (outputs/sync/last_sync.json) and which screens use it.

Safety:
  - .env values never leave the server: slots are reported as set or not set, by name.
  - `claude mcp list` prints each server's URL or command, and those can hold keys. Only claude.ai connectors keep
    their host (nothing else); every other server keeps its name and status only. The cache holds the parsed list only.
  - Email addresses are masked (k***@gmail.com).
  - add_source writes only connections.yaml, after a .bak copy, and only the one section it changes; every other
    section is kept as written, comments included.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse

import yaml

from core.console import explore as ex
from core.engine.stock import ADD_ROUTES as STOCK_ROUTES

REPO = Path(__file__).resolve().parents[2]
CACHE = Path("outputs") / "console" / "claude_connectors.json"
SCHEDULED_TASKS = Path.home() / ".claude" / "scheduled-tasks"   # Claude's scheduled tasks (the nightly run)
MCP_TIMEOUT = 180

ROUTE_LABEL = {"connector": "Claude connector", "api_key": "API key", "browser": "Browser", "file": "File",
               "public_feed": "Public feed", "none": "Not set"}
STATUS_LABEL = {"ok": "Working", "stale": "Behind", "missing": "Missing", "needs_sign_in": "Needs sign-in", "unused": "Not used"}
SCREENS = {
    "meta_ads": ["today", "ads", "profit", "budget", "simulator", "signals", "lessons"],
    "store_orders": ["today", "profit", "costs", "goals"],
    "store_daily": ["today", "profit", "data"],
    "product_costs": ["costs", "profit"],
    "market_prices": ["costs", "profit"],
    "shipping": ["shipping", "costs", "actions"],
    "stock": ["stock", "pacing", "actions"],
    "ad_channel": ["mix"],
    "google_ads": ["google-overview", "google-keywords", "google-audit", "brand-overview", "mix"],
    "web_analytics": ["data", "mix", "google-overview", "brand-overview"],
    "channel": ["agent", "actions"],
    "playbook_cards": ["creative-static", "creative-video", "lp-cro", "google-keywords", "seo-geo", "ret-email", "experiment-log", "chat"],
    "brand_corpus": ["brandbrain", "creative-static", "creative-video", "creative-google", "lp-cro"],
    "site_snapshots": ["lp-cro", "lp-builder", "coherence"],
    "experiment_log": ["experiment-log", "coherence", "chat"],
    "messaging": ["ret-overview", "ret-email", "ret-flows", "ret-messages", "chat"],
    "knowledge": ["chat"],
}
SCREEN_LABEL = {"today": "Today", "ads": "Ads", "profit": "Profit", "budget": "Budget", "simulator": "Simulator",
                "signals": "Signals", "lessons": "Lessons", "costs": "Costs", "goals": "Goals", "data": "Data",
                "agent": "Agent", "actions": "Actions", "shipping": "Shipping", "mix": "Channels mix",
                "stock": "Stock", "pacing": "Pacing",
                "brand-overview": "Overall Brand",
                "google-overview": "Google Overview",
                "google-keywords": "Keywords & Negatives",
                "google-audit": "Feed & Bidding",
                "creative-google": "Google Ad Copy",
                "creative-static": "Static Studio",
                "creative-video": "Video Studio",
                "lp-cro": "CRO Studio",
                "lp-builder": "LP Builder",
                "seo-geo": "AEO / GEO",
                "brandbrain": "Brand Brain",
                "coherence": "Coherence",
                "experiment-log": "Experiment Log",
                "ret-overview": "Retention",
                "ret-email": "Email studio",
                "ret-flows": "Flows",
                "ret-messages": "SMS, WhatsApp & push",
                "chat": "Atlas AI"}
WHY = {
    "meta_ads": "What you spend on Meta and what it brings back, day by day. Every call the agent makes starts here.",
    "store_orders": "What each order sold and for how much. It turns Meta's numbers into real profit.",
    "store_daily": "Your store's own total for each day. The agent checks Meta and the orders against it.",
    "product_costs": "What each product costs you to make or buy. Without it, profit is only a guess.",
    "market_prices": "The market price your costs follow. Old orders are costed at the price of their own day.",
    "stock": "Optional. What is on the shelf: stock on hand and on the way, per SKU. The agent stops paying to sell products "
             "that are sold out and moves the money to products in stock that make money (the Stock screen).",
    "shipping": "Optional. Where orders come back (RTO), get returned or charged back: by state, pincode or ZIP area, "
                "courier and campaign. It makes the profit sent to Meta region-aware and drives the Shipping screen.",
    "google_ads": "Optional. What you spend on Google Ads each day, so MER and CAC count all your ads, not only Meta's.",
    "channel_csv": "Optional. Spend on TikTok, Snapchat, affiliates, influencers or any other channel, from a CSV you keep.",
    "web_analytics": "Optional. Your site's visits, checkouts and purchases by traffic source, state, device and phone type "
                     "(Google Analytics 4, read only). It checks Meta's purchase count and feeds the location and device rules.",
    "email": "Where the agent sends you changes to approve, and where you reply yes or no.",
    "slack": "A Slack channel for the agent's messages and Approve or Reject buttons.",
    "whatsapp": "WhatsApp messages to your phone, with Approve or Reject buttons.",
    "teams": "A Teams channel for the agent's messages.",
    "playbook_cards": "Checked advice cards for ads, creative, landing pages, Google Ads, SEO and email. The agent picks the "
                      "ones that fit your brand's size and market and names the card behind each tip.",
    "brand_corpus": "Your own words and proof: Brand Brain files, past ads, scripts and buyer quotes. New copy is built "
                    "from these and checked against a list of banned and robotic phrases before you see it.",
    "site_snapshots": "Optional. A saved copy of your live store pages. Page changes start from what your site really "
                      "shows, one small step at a time, and you see the before and after first.",
    "messaging": "Optional. Klaviyo (email and SMS), WhatsApp Business and OneSignal (push). The Retention desk reads "
                 "your flows and results, and pushes emails, flows and templates you approve as drafts. It never sends "
                 "to customers.",
    "experiment_log": "Optional. Every test across Meta, Google, creative, pages and SEO, with its result. Each result "
                      "shapes the next test the agent suggests.",
}
CHANNEL_IDS = ("email", "slack", "whatsapp")
METABASE_KEYS = (("METABASE_API_KEY",), ("METABASE_SESSION",), ("METABASE_USERNAME", "METABASE_PASSWORD"))

_lock = threading.Lock()
REFRESH: dict[str, dict] = {}            # brand folder -> {"state": "checking" | "idle", "started", "thread"}


# ------------------------------------------------------------------ small helpers

def _yaml(p: Path) -> dict:
    d = ex._yaml(p)
    return d if isinstance(d, dict) else {}


def _env_names(root: Path) -> set[str]:
    """Names of the .env slots that hold a value (the brand's .env, then the install's). Values are never kept."""
    from core.pack import setup
    root = Path(root)
    names = set(re.findall(r"(?m)^([A-Z][A-Z0-9_]*)=", setup.ENV_SLOTS))
    for c in ex.CHANNELS.values():
        names |= {k for k, _ in c["need"] + c.get("or", []) + c["approve"]}
    out = set()
    for f in (root / ".env", root.parent.parent / ".env"):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in re.finditer(r"(?m)^[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*=[ \t]*(\S.*)?$", text):
            if m.group(2) and m.group(2).strip().strip("'\"") and (m.group(1) in names or m.group(1).isupper()):
                out.add(m.group(1))
    return out


def mask_email(s) -> str:
    s = str(s or "").strip()
    if "@" not in s:
        return "***" if s else ""
    user, dom = s.split("@", 1)
    return (user[:1] or "*") + "***@" + dom


def _connect(root: Path):
    try:
        return ex._connect(root)
    except Exception:
        return None


def _count(con, table: str | None):
    if con is None or not table:
        return None
    s, n = table.split(".", 1)
    return ex._max(con, f"SELECT count(*) FROM {ex._qi(s)}.{ex._qi(n)}")


def _fresh_of(p: dict | None) -> dict:
    p = p or {}
    return {"newest": p.get("newest"), "label": p.get("label") if p.get("newest") else "nothing yet",
            "stale": bool(p.get("stale")), "days_old": p.get("days_old"), "stale_after_days": p.get("stale_after_days")}


def _rel(root: Path, *parts) -> dict:
    p = Path(root).joinpath(*parts)
    return {"path": "/".join(parts), "exists": p.exists()}


def _sheet_url(sheet_id: str) -> str:
    return f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit"


def _ads_manager(act: str) -> str | None:
    digits = re.sub(r"\D", "", str(act or ""))
    return f"https://adsmanager.facebook.com/adsmanager/manage/campaigns?act={digits}" if digits else None


def _safe_base(url) -> str | None:
    """scheme://host[:port][/path] of an https URL, with no user, password, query or fragment."""
    try:
        u = urlparse(str(url or ""))
    except ValueError:
        return None
    if u.scheme not in ("https", "http") or not u.hostname:
        return None
    return f"{u.scheme}://{u.hostname}{':' + str(u.port) if u.port else ''}{u.path.rstrip('/')}"


# ------------------------------------------------------------------ Claude connectors (`claude mcp list`)

LINE = re.compile(r"^(?P<name>.+?):\s+(?P<target>.*?)\s+-\s+(?P<status>[^\w\s]*\s*.+)$")


def _status_word(s: str) -> str:
    t = s.lower()
    if "connected" in t and "not" not in t and "fail" not in t:
        return "connected"
    if "auth" in t or "sign" in t:
        return "needs_auth"
    if "fail" in t or "error" in t or "✗" in s:
        return "failed"
    return "unknown"


def parse_mcp_list(text: str) -> list[dict]:
    """Lines like `claude.ai Gmail: https://... - ✔ Connected` -> name, status, claude.ai or not, host (claude.ai only).
    The target (a URL or a command, either of which may hold a key) is dropped for every other server."""
    out = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.lower().startswith("checking") or " - " not in line or ":" not in line:
            continue
        m = LINE.match(line)
        if not m:
            continue
        name, target = m.group("name").strip(), m.group("target").strip()
        cai = name.startswith("claude.ai ")
        host = None
        if cai:
            try:
                host = urlparse(target.split()[0]).hostname if target else None
            except (ValueError, IndexError):
                host = None
        out.append({"name": name[len("claude.ai "):].strip() if cai else name, "claude_ai": cai, "host": host,
                    "status": _status_word(m.group("status")),
                    "kind": "claude.ai" if cai else ("remote" if target.lower().startswith(("http://", "https://")) else "local")})
    return out


# which connector each source would use: a match on the connector's name
CONNECTOR_USE = [
    ("meta", re.compile(r"\bmeta\b", re.I), "Meta ads"),
    ("sheets", re.compile(r"google (sheets|drive)", re.I), "Product costs"),
    ("slack", re.compile(r"\bslack\b", re.I), "Slack messages"),
    ("gmail", re.compile(r"\bgmail\b", re.I), "Email"),
    ("metabase", re.compile(r"\bmetabase\b", re.I), "Store daily totals"),
    ("shopify", re.compile(r"\bshopify\b", re.I), "Store orders"),
]


def _uses(root: Path) -> dict[str, bool]:
    cn = _yaml(Path(root) / "connections.yaml")
    meta, store, costs = cn.get("meta") or {}, cn.get("store") or {}, cn.get("costs") or {}
    chans = _channel_cfg(root)
    mb = store.get("metabase") or {}
    return {"meta": str(meta.get("route") or "mcp") == "mcp",
            "sheets": costs.get("route") == "google_sheet",
            "slack": "slack" in chans["used"], "gmail": "email" in chans["used"],
            "metabase": bool(mb) and (str(mb.get("via") or store.get("access") or "") == "connector"),
            "shopify": str(store.get("access") or "") == "connector"}


def _could(root: Path) -> dict[str, bool]:
    store = (_yaml(Path(root) / "connections.yaml").get("store") or {})
    return {"metabase": bool(store.get("metabase")), "shopify": str(store.get("route")) == "shopify_api"}


def _read_cache(root: Path) -> dict | None:
    d = ex._json(Path(root) / CACHE)
    return d if isinstance(d, dict) else None


def connectors(root: Path, auto: bool = False) -> dict:
    """The cached connector list for this brand, each marked used or not. auto starts a check when there is no cache."""
    from core.act import mcp_runner
    root = Path(root)
    cache = _read_cache(root)
    st = REFRESH.get(str(root.resolve()), {})
    has_cli = bool(mcp_runner.find_claude())
    if auto and cache is None and has_cli and st.get("state") != "checking":
        refresh_connectors(root)
        st = REFRESH.get(str(root.resolve()), {})
    uses, could = _uses(root), _could(root)
    items = []
    for c in (cache or {}).get("connectors", []):
        role = next((r for r, rx, _ in CONNECTOR_USE if rx.search(c.get("name", ""))), None)
        for_ = next((w for r, _, w in CONNECTOR_USE if r == role), None)
        items.append({"name": c.get("name"), "status": c.get("status"), "claude_ai": bool(c.get("claude_ai")),
                      "host": c.get("host") if c.get("claude_ai") else None, "kind": c.get("kind"),
                      "used": bool(role and uses.get(role)), "could_use": bool(role and could.get(role) and not uses.get(role)),
                      "for": for_ if role else None})
    items.sort(key=lambda x: (not x["used"], not x["could_use"], not x["claude_ai"], x["name"].lower()))
    checking = st.get("state") == "checking"
    if not has_cli:
        msg = "The claude app is not on this computer, so connectors cannot be checked here. Install Claude Code, then press Refresh."
    elif checking:
        msg = "Checking your connectors. This takes up to a minute."
    elif cache is None:
        msg = "Not checked yet. Press Refresh."
    elif cache.get("error"):
        msg = cache["error"]
    else:
        msg = None
    return {"checking": checking, "cli": has_cli, "checked_at": (cache or {}).get("checked_at"), "message": msg,
            "error": (cache or {}).get("error"), "connectors": items,
            "used_missing": [n for n in _used_roles_missing(uses, items)]}


def _used_roles_missing(uses: dict, items: list[dict]) -> list[str]:
    """Connectors this brand relies on that the list does not show (not added in claude.ai yet)."""
    out = []
    for role, rx, word in CONNECTOR_USE:
        if uses.get(role) and items and not any(rx.search(i["name"] or "") for i in items):
            out.append(word)
    return out


def _run_list(claude: str) -> str:
    r = subprocess.run([claude, "mcp", "list"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=MCP_TIMEOUT, cwd=str(REPO))
    return (r.stdout or "") + "\n" + (r.stderr or "")


def refresh_connectors(root: Path, wait: bool = False) -> dict:
    """Start `claude mcp list` in a background thread; the parsed list goes to outputs/console/claude_connectors.json."""
    from core.act import mcp_runner
    root = Path(root)
    key = str(root.resolve())
    claude = mcp_runner.find_claude()
    if not claude:
        return {**connectors(root), "started": False}
    with _lock:
        if REFRESH.get(key, {}).get("state") == "checking":
            return {**connectors(root), "started": False}
        REFRESH[key] = {"state": "checking", "started": datetime.now().isoformat(timespec="seconds")}

    def job():
        out: dict = {"checked_at": None, "connectors": [], "error": None}
        try:
            items = parse_mcp_list(_run_list(claude))
            out["connectors"] = items
            if not items:
                out["error"] = "claude mcp list returned no servers."
        except subprocess.TimeoutExpired:
            out["error"] = f"claude mcp list took longer than {MCP_TIMEOUT} seconds. Try again."
        except Exception as e:
            out["error"] = f"Could not run claude mcp list ({type(e).__name__})."
        out["checked_at"] = datetime.now().isoformat(timespec="seconds")
        old = _read_cache(root)
        if out["error"] and old and old.get("connectors"):   # keep the last good list, say why it is old
            out["connectors"], out["last_good"] = old["connectors"], old.get("checked_at")
        p = root / CACHE
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        with _lock:
            REFRESH[key] = {"state": "idle", "finished": out["checked_at"]}

    th = threading.Thread(target=job, daemon=True)
    REFRESH[key]["thread"] = th
    th.start()
    if wait:
        th.join()
    return {**connectors(root), "started": True}


def _connector_state(conns: dict, role: str) -> str | None:
    """'connected', 'needs_auth', 'failed', 'absent' for the connector a source would use; None when not checked."""
    items = conns.get("connectors") or []
    if not items:
        return None
    rx = next(r for k, r, _ in CONNECTOR_USE if k == role)
    hits = [i for i in items if rx.search(i.get("name") or "")]
    if not hits:
        return "absent"
    return "connected" if any(i["status"] == "connected" for i in hits) else hits[0]["status"]


# ------------------------------------------------------------------ channels config

def _channel_cfg(root: Path) -> dict:
    from core.act import notify
    root = Path(root)
    appr = notify.load_config(root) or {}
    blk = _yaml(root / "connections.yaml").get("channels") or {}
    used = []
    if appr.get("channel"):
        used.append(appr["channel"])
    if isinstance(blk, dict):
        used += [k for k, v in blk.items() if k not in used and (v is True or (isinstance(v, dict) and v.get("on", True)))]
    return {"approvals": appr, "block": blk if isinstance(blk, dict) else {}, "used": used}


# ------------------------------------------------------------------ the sources list

def _status(used: bool, newest, stale: bool, signin: bool) -> str:
    if not used:
        return "unused"
    if newest is None:
        return "needs_sign_in" if signin else "missing"
    if stale:
        return "needs_sign_in" if signin else "stale"
    return "ok"


def _checks(last: dict, kind: str) -> list[dict]:
    c = last.get("checks") or {}
    out = []
    if kind == "meta_ads":
        a = c.get("meta_days_add_up")
        if isinstance(a, dict):
            off = (a.get("days_off_by_more_than_0_5pct") or 0) - (a.get("explained") or 0)
            out.append({"name": "Campaign days add up to the account", "ok": off <= 0,
                        "detail": f"{a.get('days', 0)} days, gap {a.get('gap_pct', 0)}%" + (f", {off} days unexplained" if off > 0 else "")})
        f = c.get("meta_file_vs_warehouse")
        if isinstance(f, dict):
            out.append({"name": "Files match the warehouse", "ok": f.get("file") == f.get("warehouse"), "detail": None})
    if kind in ("store_orders", "store_daily"):
        r = c.get("revenue")
        if isinstance(r, dict) and r.get("months_compared"):
            n, ok_n = r.get("months_compared") or 0, r.get("months_within_1pct") or 0
            out.append({"name": "Revenue matches your own report", "ok": n - ok_n <= 1,
                        "detail": f"{ok_n} of {n} months within 1%"})
    if kind in ("product_costs", "market_prices"):
        g = c.get("gold_check") or c.get("price_check")
        if isinstance(g, dict) and g:
            bad = [k for k, v in g.items() if isinstance(v, dict) and v.get("ok") is False]
            out.append({"name": "The sheet's price matches the market price", "ok": not bad,
                        "detail": ("off: " + ", ".join(bad)) if bad else f"{len(g)} prices checked"})
        if kind == "product_costs" and c.get("margin_mode"):
            out.append({"name": "Exact cost for each product", "ok": c["margin_mode"] == "POAS_EXACT",
                        "detail": "exact" if c["margin_mode"] == "POAS_EXACT" else "estimated from category margins"})
    dup = c.get("duplicate_rows")
    if kind in ("meta_ads", "store_orders") and isinstance(dup, dict):
        out.append({"name": "No duplicate rows", "ok": not dup, "detail": None if not dup else ", ".join(dup)})
    return out


def _flow(e: dict) -> list[dict]:
    """Six steps for the flow map, each with its own status: ok, bad, unused."""
    if e["status"] == "unused":
        return [{"step": s, "status": "unused"} for s in ("source", "route", "landing", "warehouse", "checks", "screens")]
    good = e["status"] == "ok"
    signin_bad = e["status"] == "needs_sign_in"
    land = e["landing"]
    land_ok = bool(land) and all(x["exists"] for x in land)
    wh = "unused" if not e["tables"] else ("ok" if (e["rows"] or 0) > 0 else "bad")
    chk = "unused" if not e["checks"] else ("ok" if all(c["ok"] for c in e["checks"]) else "bad")
    return [{"step": "source", "status": "ok" if good else "bad"},
            {"step": "route", "status": "bad" if signin_bad else "ok"},
            {"step": "landing", "status": ("ok" if land_ok else "bad") if land else "unused"},
            {"step": "warehouse", "status": wh},
            {"step": "checks", "status": chk},
            {"step": "screens", "status": "ok" if good else "bad"}]


def _entry(sid: str, kind: str, name: str, used: bool, route: str, route_detail: str, fresh: dict, rows, landing, tables,
           signin: bool, link=None, notes=None, env=None, connector=None, checks=None, why_key=None,
           screens: list[str] | None = None) -> dict:
    st = _status(used, fresh.get("newest"), fresh.get("stale"), signin)
    screen_ids = screens if screens is not None else SCREENS.get(sid, SCREENS[kind if kind != "channel" else "channel"])
    e = {"id": sid, "kind": kind, "name": name, "used": used, "route": route,
         "route_label": ROUTE_LABEL.get(route, route), "route_detail": route_detail,
         "status": st, "status_label": STATUS_LABEL[st], **fresh, "rows": rows,
         "landing": landing or [], "tables": tables or [],
         "screens": [{"id": s, "label": SCREEN_LABEL[s]} for s in screen_ids],
         "link": link, "why": WHY[why_key or kind], "notes": [n for n in (notes or []) if n],
         "env": env or [], "connector": connector, "checks": checks or []}
    e["flow"] = _flow(e)
    return e


def sources(root: Path, today=None, conns: dict | None = None) -> dict:
    root = Path(root)
    today = ex._today(today)
    cn = _yaml(root / "connections.yaml")
    meta, store, costs = cn.get("meta") or {}, cn.get("store") or {}, cn.get("costs") or {}
    prices_blk = cn.get("prices") or {}
    last = ex._json(root / "outputs" / "sync" / "last_sync.json") or {}
    env = _env_names(root)
    conns = conns if conns is not None else connectors(root)
    con = _connect(root)
    try:
        pipe = {}
        if con is not None:
            try:
                pipe = {p["id"]: p for p in ex.pipeline(root, con, today)}
            except Exception:
                pipe = {}
        out = []

        # ---- Meta ads
        m_route = str(meta.get("route") or "mcp")
        st = _connector_state(conns, "meta")
        if m_route == "api":
            route, detail = "api_key", "Read straight from Meta's API with a read-only token (ads_read) in .env: no AI, free to run"
            signin = "META_ACCESS_TOKEN" not in env
            senv = [{"name": "META_ACCESS_TOKEN", "set": not signin}]
            conn_name = None
        else:
            route, detail = "connector", "Meta Ads connector in Claude, read only, in the nightly Claude run"
            signin = st in ("needs_auth", "failed", "absent")
            senv, conn_name = [], "Meta MCP"
        f = _fresh_of(pipe.get("meta_insights"))
        rows = _count(con, "main.meta_daily_insights")
        out.append(_entry("meta_ads", "meta_ads", "Meta ads", True, route, detail, f, rows,
                          [_rel(root, "meta", "insights_account_daily.csv"), _rel(root, "meta", "insights_campaign_daily.csv")],
                          ["main.meta_daily_insights", "main.meta_activity_log"], signin,
                          link=({"url": _ads_manager(meta.get("account_id")), "label": "Ads Manager"} if _ads_manager(meta.get("account_id")) else None),
                          notes=[None if meta.get("account_id") else "Add the ad account id (act_...) to connections.yaml.",
                                 "The Meta connector in Claude needs sign-in." if route == "connector" and st == "needs_auth" else None,
                                 "Connectors not checked yet: press Refresh under Claude connectors." if route == "connector" and st is None else None],
                          env=senv, connector=conn_name, checks=_checks(last, "meta_ads")))

        # ---- Store orders
        s_route = str(store.get("route") or "csv_drop")
        if s_route == "shopify_api":
            route, detail, keys = "api_key", "Shopify read-only app token in .env", ["SHOPIFY_ACCESS_TOKEN"]
        elif s_route == "woocommerce_api":
            route, detail, keys = "api_key", "WooCommerce read-only key in .env", ["WOO_CONSUMER_KEY", "WOO_CONSUMER_SECRET"]
        elif s_route == "custom_api":
            ck = (store.get("custom_api") or {}).get("key_env", "STORE_API_KEY")
            route, detail, keys = "api_key", "Your store's own orders API, read-only key in .env", [ck] if ck else []
        elif s_route == "metabase":
            route, detail, keys = "api_key", "Daily totals from your store's Metabase", []
        else:
            src = ((last.get("fetch") or {}).get("store") or {}).get("source")
            route, detail, keys = "file", "An orders export you drop in inputs/drop/" + (f" (last: {src})" if src else ""), []
        senv = [{"name": k, "set": k in env} for k in keys]
        signin = bool(keys) and not all(k in env for k in keys)
        f = _fresh_of(pipe.get("store_orders"))
        shop = store.get("domain")
        out.append(_entry("store_orders", "store_orders", "Store orders", True, route, detail, f,
                          _count(con, "main.orders_enriched"),
                          [_rel(root, "inputs", "order_lines.csv")] + ([_rel(root, "inputs", "store_mapping.yaml")] if route == "file" else []),
                          ["main.orders_enriched", "raw.store_order_lines"], signin,
                          link=({"url": f"https://{shop}/admin", "label": "Store admin"} if shop and re.match(r"^[a-z0-9.-]+$", str(shop)) else None),
                          env=senv, checks=_checks(last, "store_orders"),
                          notes=["Days after the last export come from the store's daily totals." if route == "file" and store.get("metabase") else None]))

        # ---- Store daily totals
        mb = store.get("metabase") or {}
        mb_url = _safe_base(mb.get("url")) if mb else None
        if mb:
            key_ok = any(all(k in env for k in ks) for ks in METABASE_KEYS)
            via = str(mb.get("via") or store.get("access") or "")
            if via == "connector":
                mst = _connector_state(conns, "metabase")
                route, detail, signin = "connector", "Metabase connector in Claude", mst in ("needs_auth", "failed", "absent")
            elif key_ok:
                route, detail, signin = "api_key", "Read directly from Metabase with the sign-in in .env, every night and on Refresh (no browser)", False
            else:
                route, detail, signin = "browser", ("No Metabase sign-in in .env yet, so the nightly Claude run reads it in your signed-in browser. "
                                                "Add a read-only user (METABASE_USERNAME, METABASE_PASSWORD) or METABASE_API_KEY to read it directly."), False
            senv = [{"name": k, "set": k in env} for ks in METABASE_KEYS for k in ks]
            landing = [_rel(root, "inputs", "store_daily.csv")]
            tables = ["safe.orders_daily", "raw.store_daily_report"]
        else:
            route, detail, signin, senv = "file", "Added up from store orders on each sync", False, []
            landing, tables = [], ["safe.orders_daily"]
        f = _fresh_of(pipe.get("store_daily"))
        out.append(_entry("store_daily", "store_daily", "Store daily totals", True, route, detail, f,
                          _count(con, "safe.orders_daily"), landing, tables, signin,
                          link=({"url": mb_url + (f"/dashboard/{int(mb['dashboard'])}" if str(mb.get("dashboard", "")).isdigit() else ""),
                                 "label": "Metabase"} if mb_url else None),
                          env=senv, connector="Metabase" if route == "connector" else None, checks=_checks(last, "store_daily"),
                          notes=["No Metabase key on this computer, so the nightly Claude run needs you signed in to Metabase in its browser."
                                 if route == "browser" else None]))

        # ---- Product costs
        c_route = str(costs.get("route") or "csv")
        sheet = str(costs.get("google_sheet_id") or "")
        cost_notes = []
        if c_route == "google_sheet" and sheet:
            gst = _connector_state(conns, "sheets")
            route, detail = "connector", "Google Sheet, read each night through the Google Drive or Sheets connector in Claude"
            signin = gst in ("needs_auth", "failed", "absent")
            conn_name = "Google Sheets"
            landing = [_rel(root, "inputs", "cogs_sheet_export.csv"), _rel(root, "inputs", "sku_cogs.csv")]
            if gst == "needs_auth":
                cost_notes.append("The Google connector in Claude needs sign-in.")
        elif c_route == "crm_api":
            crm = costs.get("crm") or {}
            if crm.get("mcp"):
                route, detail, conn_name, signin = "connector", f"{crm['mcp']} connector in Claude", crm["mcp"], False
            else:
                route, detail, conn_name = "api_key", f"{_safe_base(crm.get('base_url')) or 'An API'} with a key in .env", None
                signin = bool(crm.get("env")) and crm.get("env") not in env
            landing = [_rel(root, "inputs", "sku_cogs.csv")]
            cost_notes.append("The sync reads inputs/sku_cogs.csv; the nightly Claude run fills it from this source.")
        elif c_route == "store":
            route, detail, conn_name, signin = "api_key", "The cost field in your store", None, False
            landing = [_rel(root, "inputs", "sku_cogs.csv")]
        else:
            route, detail, conn_name, signin = "file", "A cost sheet saved as inputs/sku_cogs.csv", None, False
            landing = [_rel(root, "inputs", "sku_cogs.csv")]
        f = _fresh_of(pipe.get("cogs"))
        if f["newest"] is None and (root / "inputs" / "category_margins.csv").exists():
            cost_notes.append("No cost per product yet: profit uses margins by category.")
        out.append(_entry("product_costs", "product_costs", "Product costs", True, route, detail, f,
                          _count(con, "main.sku_cogs_master"), landing, ["main.sku_cogs_master", "raw.cost_sku_cogs"], signin,
                          link=({"url": _sheet_url(sheet), "label": "Google Sheet"} if re.match(r"^[A-Za-z0-9_-]{20,}$", sheet) else None),
                          connector=conn_name, checks=_checks(last, "product_costs"), notes=cost_notes))

        # ---- Market prices
        rules = _yaml(root / "inputs" / "cost_index_rules.yaml")
        feeds = {k: v for k, v in (rules.get("fetch") or {}).items() if isinstance(v, dict) and v.get("symbol")}
        extra = prices_blk.get("feeds") or {}
        syms = [v["symbol"] for v in feeds.values()] + [v.get("symbol") for v in extra.values() if isinstance(v, dict) and v.get("symbol")]
        used = bool(syms) or bool(rules.get("rules"))
        p = pipe.get("gold")
        f = _fresh_of({**p, "label": p.get("label")} if p else None)
        overrides = [f"{k}: {v['override'].get('value')} from {v['override'].get('from') or 'today'}"
                     for k, v in extra.items() if isinstance(v, dict) and isinstance(v.get("override"), dict)]
        out.append(_entry("market_prices", "market_prices", "Market prices", used, "public_feed" if syms else ("file" if used else "none"),
                          (f"Public market prices ({', '.join(dict.fromkeys(syms))}), added each night" if syms else
                           "A price file you keep in inputs/cost_index_weekly.csv" if used else "Not set: only for costs that follow a market price"),
                          f if used else _fresh_of(None), (p or {}).get("rows"),
                          [_rel(root, "inputs", "cost_index_weekly.csv"), _rel(root, "inputs", "cost_index_rules.yaml")] if used else [],
                          [], False,
                          link=({"url": f"https://finance.yahoo.com/quote/{syms[0]}", "label": "Price feed"} if syms and re.match(r"^[A-Za-z0-9=^.\-]{1,20}$", syms[0]) else None),
                          checks=_checks(last, "market_prices"),
                          notes=(["Read from the price file each sync; it is not a warehouse table."] if used else [])
                          + [f"Your own price: {o}" for o in overrides]))

        # ---- Shipping (optional)
        out.append(_shipping_entry(root, cn, env, con))

        # ---- Web analytics (optional; GA4 via the signed-in browser, core/connect/ga4_ingest.py)
        try:
            from core.connect import ga4_ingest
            out.append(ga4_ingest.sources_entry(root, con))
        except Exception:
            pass

        # ---- Stock (optional; core/engine/stock.py)
        out.append(_stock_entry(root, env))

        # ---- Knowledge and test sources (Phase 8): playbook cards, brand proof, store page copies, test log
        try:
            out += _knowledge_entries(root)
        except Exception:
            pass

        # ---- Other ad channels (optional): Google Ads and the channel CSV (core/console/sources_channels.py)
        from core.console import sources_channels
        out += sources_channels.entries(root, cn, con)

        # ---- Channels
        ch = ex.channels(root)
        cfg = _channel_cfg(root)
        last_sent = _outbox(root)
        for c in ch["channels"]:
            cid = c["id"]
            used = cid in cfg["used"]
            if cid not in CHANNEL_IDS and not used and not c["connected"]:
                continue
            role = {"email": "gmail", "slack": "slack"}.get(cid)
            cst = _connector_state(conns, role) if role else None
            if c["connected"]:
                route, detail, signin = "api_key", "Keys in .env", False
            elif cst == "connected":
                route, detail, signin = "connector", f"{'Gmail' if cid == 'email' else 'Slack'} connector in Claude", False
            else:
                route, detail, signin = "api_key", "Keys in .env (not added yet)", True
            sent = last_sent.get(cid) or {}
            newest = (sent.get("sent") or "")[:10] or None
            fresh = {"newest": newest, "label": ("last sent " + newest) if newest else ("set up" if not signin else "not set up"),
                     "stale": False, "days_old": None, "stale_after_days": None}
            st_word = _status(used, "x" if not signin else None, False, signin)
            e = _entry(f"channel_{cid}", "channel", c["label"], used, route, detail, fresh,
                       sent.get("count"), [_rel(root, "outputs", "alwayson", "outbox")] if used else [], [], signin,
                       env=[{"name": k["name"], "set": k["set"]} for k in c["keys"] + c["or"]],
                       connector=("Gmail" if cid == "email" else "Slack") if route == "connector" else None,
                       notes=[f"{sent['held']} messages held while sending is off." if sent.get("held") else None,
                              None if ch.get("send") else "Sending is off for this brand, so nothing leaves this computer."] if used else [],
                       why_key=cid)
            if used and route == "connector":
                e["notes"].append(f"Messages go out through the {e['connector']} connector in the nightly Claude run. "
                                  "Send test on Settings needs the keys in .env.")
            e["status"], e["status_label"] = st_word, STATUS_LABEL[st_word]
            e["flow"] = _flow(e)
            out.append(e)
    finally:
        if con is not None:
            con.close()
    counts = {k: sum(e["status"] == k for e in out) for k in STATUS_LABEL}
    return {"brand": root.name, "today": today.isoformat(), "warehouse": (root / "warehouse.duckdb").exists(),
            "last_sync": {"finished": last.get("finished"), "mode": last.get("mode")}, "counts": counts,
            "sources": out, "connectors": conns, "admin": admin(root), "add": ADD_SPEC}


def _outbox(root: Path) -> dict[str, dict]:
    con = ex._ro_sqlite(root)
    if con is None:
        return {}
    out: dict[str, dict] = {}
    try:
        for r in con.execute("SELECT channel, status, count(*) n, max(coalesce(sent_at, created_at)) last FROM outbox GROUP BY 1, 2"):
            d = out.setdefault(r["channel"] or "email", {"count": 0, "held": 0, "sent": None})
            d["count"] += r["n"]
            if r["status"] == "sent":
                d["sent"] = r["last"]
            if r["status"] == "held":
                d["held"] += r["n"]
    except Exception:
        return {}
    finally:
        con.close()
    return out


# ------------------------------------------------------------------ the admin block

def _front(text: str) -> dict:
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return {}
    try:
        d = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:   # a description with a colon in it: read the lines as key: rest
        d = dict(re.findall(r"(?m)^([A-Za-z_][\w-]*):[ \t]*(.*)$", m.group(1)))
    return d if isinstance(d, dict) else {}


def _nightly(root: Path) -> list[dict]:
    """Claude scheduled tasks whose instructions name this brand's folder (clients/<brand>)."""
    out = []
    base = Path(SCHEDULED_TASKS)
    if not base.is_dir():
        return out
    needle = re.compile(rf"clients[/\\]{re.escape(Path(root).name)}\b")
    for d in sorted(base.iterdir()):
        f = d / "SKILL.md"
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if needle.search(text):
            fm = _front(text)
            out.append({"name": str(fm.get("name") or d.name), "what": str(fm.get("description") or "")[:240]})
    return out


def _timers(root: Path) -> list[dict]:
    con = ex._ro_sqlite(root)
    if con is None:
        return []
    try:
        rows = con.execute("SELECT name, kind, repeat, at_time, due_at, last_fired, status FROM timers ORDER BY due_at").fetchall()
    except Exception:
        return []
    finally:
        con.close()
    return [{"name": r["name"], "what": ex.TICK_LABEL.get(r["kind"], r["kind"]), "repeat": r["repeat"], "at": r["at_time"],
             "next": r["due_at"], "last": r["last_fired"]} for r in rows if r["status"] == "pending"]


def admin(root: Path) -> dict:
    from core.pack import setup
    root = Path(root)
    env = _env_names(root)
    slots = [{"name": n, "set": n in env, "group": "Setup"} for n in re.findall(r"(?m)^([A-Z][A-Z0-9_]*)=", setup.ENV_SLOTS)]
    seen = {s["name"] for s in slots}
    for cid, c in ex.CHANNELS.items():
        for k, _ in c["need"] + c.get("or", []) + c["approve"]:
            if k not in seen:
                slots.append({"name": k, "set": k in env, "group": c["label"]})
                seen.add(k)
    cfg = _channel_cfg(root)
    appr = cfg["approvals"]
    rec = []
    if appr.get("email_to"):
        rec.append({"channel": "Email", "role": "Owner", "to": mask_email(appr["email_to"])})
    for a in appr.get("email_approvers") or []:
        rec.append({"channel": "Email", "role": "Can approve", "to": mask_email(a)})
    for cid, v in cfg["block"].items():
        if isinstance(v, dict) and v.get("to"):
            rec.append({"channel": cid.capitalize(), "role": "Channel", "to": mask_email(v["to"]) if "@" in str(v["to"]) else str(v["to"])[:40]})
    seen_r, uniq = set(), []
    for r in rec:
        k = (r["channel"], r["to"], r["role"])
        if k not in seen_r:
            seen_r.add(k)
            uniq.append(r)
    cn = _yaml(root / "connections.yaml")
    sch = cn.get("schedule") or {}
    tick = ex._json(root / "outputs" / "alwayson" / "last_tick.json") or {}
    people = []
    pf = _yaml(root / "people.yaml")
    for p in (pf.get("people") if isinstance(pf.get("people"), list) else []) or []:
        if isinstance(p, dict):
            people.append({"name": str(p.get("name") or "")[:80], "role": str(p.get("role") or "")[:40],
                           "email": mask_email(p.get("email")) if p.get("email") else "",
                           "access": str(p.get("access") or ("personal link" if p.get("key_hash") else ""))[:40]})
    return {"env_file": f"clients/{root.name}/.env", "env_exists": (root / ".env").exists(), "env": slots,
            "recipients": uniq, "channel": appr.get("channel"),
            "schedule": {"daily_run": sch.get("daily_at"), "lookback_days": sch.get("lookback_days"),
                         "nightly": _nightly(root), "timers": _timers(root), "last_tick": tick.get("at"),
                         "wake": "Every 5 minutes" if (root / "run_tick.cmd").exists() else None},
            "people": people, "people_file": (root / "people.yaml").exists()}


def _shipping_entry(root: Path, cn: dict, env: set[str], con) -> dict:
    """Shipping data: optional. A CSV drop, a courier aggregator (export, key or connector) or the store's addresses."""
    from core.connect.connections import SHIPPING_PROVIDERS
    blk = cn.get("shipping") or {}
    f = root / "inputs" / "shipments.csv"
    used = bool(blk) or f.exists()
    route_kind = str(blk.get("route") or ("csv" if f.exists() else ""))
    prov = str(blk.get("provider") or "")
    via = str(blk.get("via") or "export")
    keys: list[str] = []
    conn_name = None
    if route_kind == "aggregator" and via == "api_key":
        keys = list(blk.get("env") or SHIPPING_PROVIDERS.get(prov, ()))
        route, detail = "api_key", f"{prov.title() or 'Courier'} key in .env; the nightly Claude run saves inputs/shipments.csv"
    elif route_kind == "aggregator" and via == "mcp":
        conn_name = blk.get("mcp") or prov.title()
        route, detail = "connector", f"{conn_name} connector in Claude; the nightly Claude run saves inputs/shipments.csv"
    elif route_kind == "aggregator":
        route, detail = "file", f"A {prov.title() or 'courier'} shipments export saved as inputs/shipments.csv"
    elif route_kind == "store":
        route, detail = "file", "The store's own order addresses and fulfillments, saved as inputs/shipments.csv"
    elif used:
        route, detail = "file", "A shipments file you keep in inputs/shipments.csv"
    else:
        route, detail = "none", "Not set: optional, for where orders fail after the sale"
    rows = _count(con, "main.shipments") if used else None
    newest = None
    if con is not None and used:
        try:
            v = con.execute("SELECT max(coalesce(status_date, ship_date)) FROM main.shipments").fetchone()[0]
            newest = str(v)[:10] if v else None
        except Exception:
            newest = None
    if used and newest is None and f.exists():
        newest = date.fromtimestamp(f.stat().st_mtime).isoformat()
    fresh = {"newest": newest, "label": ("up to " + newest) if newest else "nothing yet", "stale": False, "days_old": None,
             "stale_after_days": None}
    signin = bool(keys) and not all(k in env for k in keys)
    return _entry("shipping", "shipping", "Shipping", used, route, detail, fresh, rows,
                  [_rel(root, "inputs", "shipments.csv")] if used else [],
                  ["main.shipments", "raw.store_shipments", "safe.shipping_by_state"] if used else [], signin,
                  env=[{"name": k, "set": k in env} for k in keys], connector=conn_name,
                  notes=(["Only order_id and status are required; pincode or ZIP, state, courier and payment mode make the "
                          "breakdowns. Names, phones and street addresses in the file are dropped before it lands."]
                         if used else ["Optional. Add it from Add a source, Shipping, or drop inputs/shipments.csv."]))


# ------------------------------------------------------------------ knowledge and test sources (Phase 8)

PLAYBOOK_DOMAIN_LABEL = {"meta": "Meta ads", "creative": "Creative and copy", "landing_cro": "Landing pages and CRO",
                         "google_ads": "Google Ads", "seo_aeo": "SEO and AI answers",
                         "email_sms": "Email, SMS and WhatsApp"}


def _mtime_day(paths) -> str | None:
    """Newest modified date (YYYY-MM-DD) of the files that exist, or None."""
    best = None
    for p in paths:
        try:
            if p.is_file():
                t = p.stat().st_mtime
                best = t if best is None or t > best else best
        except OSError:
            continue
    return datetime.fromtimestamp(best).date().isoformat() if best is not None else None


def _fresh_day(newest: str | None, label: str, stale_after: int | None = None) -> dict:
    if not newest:
        return {"newest": None, "label": "nothing yet", "stale": False, "days_old": None, "stale_after_days": stale_after}
    try:
        old = (date.today() - date.fromisoformat(str(newest)[:10])).days
    except ValueError:
        old = None
    stale = bool(stale_after is not None and old is not None and old > stale_after)
    return {"newest": str(newest)[:10], "label": f"{label} {str(newest)[:10]}", "stale": stale, "days_old": old,
            "stale_after_days": stale_after}


def _knowledge_entries(root: Path) -> list[dict]:
    """Sources-screen nodes for what grounds the agent's advice and copy: the playbook card libraries (per domain,
    with counts), the brand proof files, the saved store page copies and the cross-desk test log. Read only."""
    from core.engine import coherence
    from core.knowledge import card_retriever, desk_rag
    root = Path(root)
    out: list[dict] = []

    # ---- Playbook cards, one count per domain
    lib = desk_rag.library_summary(root)
    files: list[Path] = []
    for d in card_retriever.DOMAIN_DIRS.values():
        files += sorted(Path(d).glob("*.jsonl")) if Path(d).is_dir() else []
    counts = lib.get("domains") or {}
    total = int(lib.get("total_cards") or 0)
    fit = int(lib.get("fit_brand") or 0)
    domains = [{"id": k, "label": PLAYBOOK_DOMAIN_LABEL.get(k, k), "cards": int(counts.get(k) or 0)}
               for k in card_retriever.DOMAIN_DIRS]
    landing = []
    for f in files:
        try:
            rel = f.resolve().relative_to(REPO).as_posix()
        except ValueError:
            rel = f.name
        landing.append({"path": rel, "exists": True})
    e = _entry("playbook_cards", "knowledge", "Playbook cards", True, "file",
               "Checked card files in knowledge/playbooks, one folder per area", _fresh_day(_mtime_day(files), "updated"),
               total, landing, [], False, why_key="playbook_cards", screens=SCREENS["playbook_cards"],
               checks=[{"name": "Cards fit this brand", "ok": fit > 0,
                        "detail": f"{fit} of {total} cards fit this brand's size and market"}],
               notes=[f"{d['label']}: {d['cards']} cards" for d in domains])
    e["domains"] = domains
    out.append(e)

    # ---- Brand proof for copy (the grounding corpus)
    g = coherence.grounding_signal(root)
    corpus = [("brand_brain", n) for n in ("brain.md", "brand-guidelines.md", "products-and-positioning.md",
                                          "customer-avatars.md", "winning-ads.md", "reference_scripts.json")]
    corpus += [("playbooks", n) for n in ("ad_copy_repo.json", "ad_copy.md", "creative_analysis.json", "website_context.json")]
    present = [root / a / b for a, b in corpus if (root / a / b).is_file()]
    tags = root / "creative_library" / "tags_v2"
    tag_files = sorted(tags.glob("*.json")) if tags.is_dir() else []
    checks = []
    if g.get("lint_checked"):
        checks.append({"name": "Saved copy passes the copy check", "ok": (g.get("lint_pass_rate_pct") or 0) >= 80,
                       "detail": f"{g.get('lint_passed', 0)} of {g.get('lint_checked', 0)} pieces passed"})
    out.append(_entry("brand_corpus", "knowledge", "Brand proof for copy", True, "file",
                      f"Brand Brain and past ad files in this brand's folder, {g.get('readiness_pct', 0)}% ready",
                      _fresh_day(_mtime_day([*present, *tag_files[-50:]]), "updated"), len(present) + len(tag_files),
                      [_rel(root, a, b) for a, b in corpus] + ([_rel(root, "creative_library", "tags_v2")] if tags.is_dir() else []),
                      [], False, why_key="brand_corpus", screens=SCREENS["brand_corpus"], checks=checks,
                      notes=[f"{g.get('brand_brain_files', 0)} Brand Brain files, {g.get('ad_copy_samples', 0)} past ad copy "
                             f"samples, {g.get('reference_scripts', 0)} scripts, {g.get('meta_winners', 0)} past winners.",
                             g.get("next_step") if (g.get("readiness_pct") or 0) < 70 else None]))

    # ---- Saved store page copies (site snapshots)
    x = coherence.experiment_log_signal(root)
    sc = coherence.site_cro_signal(root, landing_tests=x.get("landing_tests"))
    used = int(sc.get("snapshots_count") or 0) > 0
    snap_day = str(sc.get("latest_crawled_at") or "")[:10] or None
    url = _safe_base(sc.get("latest_store_url")) if used else None
    out.append(_entry("site_snapshots", "knowledge", "Store page copies", used, "browser" if used else "none",
                      (f"Saved from your live store, {sc.get('pages_captured', 0)} pages in the latest copy" if used
                       else "Not set: optional, save a copy of your store on the CRO Studio screen"),
                      _fresh_day(snap_day, "saved", coherence.SNAPSHOT_FRESH_DAYS) if used else _fresh_day(None, ""),
                      sc.get("snapshots_count") if used else None,
                      [_rel(root, "outputs", "landing_desk", "site_snapshots")] if used else [], [], False,
                      link={"url": url, "label": "Live store"} if url else None,
                      why_key="site_snapshots", screens=SCREENS["site_snapshots"],
                      checks=([{"name": f"Page copy is less than {coherence.SNAPSHOT_FRESH_DAYS} days old",
                                "ok": (sc.get("latest_age_days") or 0) <= coherence.SNAPSHOT_FRESH_DAYS,
                                "detail": f"{sc.get('latest_age_days')} days old"}] if used else []),
                      notes=[f"Change plan: {sc.get('ladder_stage_label')}." if used else None,
                             sc.get("next_step") if used else None]))

    # ---- Cross-desk test log
    store = root / "outputs" / "desk" / "recursive_experiments.json"
    used = store.is_file()
    out.append(_entry("experiment_log", "knowledge", "Test log", used, "file" if used else "none",
                      ("Tests you log on the Experiment Log screen, kept in this brand's folder" if used
                       else "Not set: optional, log your first test on the Experiment Log screen"),
                      _fresh_day(_mtime_day([store]), "updated") if used else _fresh_day(None, ""),
                      x.get("total") if used else None,
                      [_rel(root, "outputs", "desk", "recursive_experiments.json")] if used else [], [], False,
                      why_key="experiment_log", screens=SCREENS["experiment_log"],
                      checks=([{"name": "No test left running too long", "ok": not x.get("stale_running"),
                                "detail": f"{x.get('running', 0)} running, {x.get('stale_running', 0)} over "
                                          f"{coherence.STALE_RUNNING_DAYS} days"}] if used else []),
                      notes=[f"{x.get('won', 0)} won, {x.get('lost', 0)} lost, {x.get('inconclusive', 0)} unclear."
                             if used else None,
                             x.get("next_step") if used else None]))

    # ---- Email, SMS, WhatsApp and push platforms (Retention desk)
    out.append(_messaging_entry(root))
    return out


def _messaging_entry(root: Path) -> dict:
    """Klaviyo, WhatsApp Business and OneSignal for the Retention desk: which keys exist (never their values) and
    when Klaviyo was last read. Read only."""
    env = _env_names(root)
    has = {
        "Klaviyo": "KLAVIYO_PRIVATE_API_KEY" in env,
        "WhatsApp Business": {"WHATSAPP_TOKEN", "WHATSAPP_BUSINESS_ACCOUNT_ID"} <= env,
        "OneSignal": {"ONESIGNAL_APP_ID", "ONESIGNAL_API_KEY"} <= env,
    }
    snap = root / "outputs" / "retention_desk" / "platform" / "klaviyo_snapshot.json"
    pulled = snap.is_file()
    used = pulled or any(has.values())
    route = "api_key" if any(has.values()) else ("file" if pulled else "none")
    connected = [k for k, v in has.items() if v]
    detail = (("Keys set for " + ", ".join(connected)) if connected else
              ("Klaviyo results imported from a file" if pulled else
               "Not set: optional, add a Klaviyo private key to this brand's .env, or use the Klaviyo connector"))
    checks = [{"name": f"{k} key set", "ok": v, "detail": "set" if v else "not set"} for k, v in has.items()]
    return _entry("messaging", "knowledge", "Email, SMS & WhatsApp", used, route, detail,
                  _fresh_day(_mtime_day([snap]), "read") if pulled else _fresh_day(None, ""), None,
                  [_rel(root, "outputs", "retention_desk")] if used else [], [], False,
                  why_key="messaging", screens=SCREENS["messaging"], checks=checks if used else [],
                  env=[{"name": n, "set": n in env} for n in ("KLAVIYO_PRIVATE_API_KEY", "WHATSAPP_TOKEN",
                                                              "WHATSAPP_BUSINESS_ACCOUNT_ID", "ONESIGNAL_APP_ID",
                                                              "ONESIGNAL_API_KEY")],
                  notes=["Pushes create drafts or submit templates for review only. Nothing is sent to customers."])


def _stock_entry(root: Path, env: set[str]) -> dict:
    """Stock levels: optional. A file the owner keeps, or the store's own stock (read only)."""
    from core.engine import stock
    si = stock.source_info(root, env)
    fresh = {"newest": si["newest"], "label": ("updated " + si["newest"]) if si["newest"] else "nothing yet", "stale": False,
             "days_old": None, "stale_after_days": None}
    return _entry("stock", "stock", "Stock", si["used"], si["route"], si["detail"], fresh, si["rows"],
                  [_rel(root, *si["file"].split("/"))] if si["used"] else [], [], si["signin"], env=si["env"], notes=si["notes"])


# ------------------------------------------------------------------ add a source

def _f(name, label, required=True, hint="", placeholder="", choices=None):
    out = {"name": name, "label": label, "required": required, "hint": hint, "placeholder": placeholder}
    if choices:
        out["choices"] = choices
    return out


ADD_SPEC = {"kinds": [
    {"id": "meta", "label": "Meta ads", "routes": [
        {"id": "mcp", "label": "Meta connector in Claude (no token, uses your Claude plan)",
         "fields": [_f("account_id", "Ad account id", placeholder="act_1234567890")]},
        {"id": "api", "label": "Meta API with a read-only token (no AI, free to run)",
         "fields": [_f("account_id", "Ad account id", placeholder="act_1234567890")]}]},
    {"id": "store", "label": "Store orders", "routes": [
        {"id": "shopify", "label": "Shopify", "fields": [_f("domain", "Shop address", placeholder="yourshop.myshopify.com")]},
        {"id": "woocommerce", "label": "WooCommerce", "fields": [_f("domain", "Shop address", placeholder="shop.example.com")]},
        {"id": "custom", "label": "Own site or any orders API", "fields": [
            _f("url", "Orders address", placeholder="https://shop.example.com/api/orders", hint="Any address that answers orders as JSON"),
            _f("list", "Where the orders sit in the answer", False, "Blank if the answer is the list itself", "orders"),
            _f("key_env", "Name of the key in .env", False, "Blank for STORE_API_KEY", "STORE_API_KEY")]},
        {"id": "metabase", "label": "Metabase", "fields": [_f("url", "Metabase address", placeholder="https://metabase.example.com"),
                                                            _f("dashboard", "Dashboard number", False, placeholder="6"),
                                                            _f("date_param", "Date filter id", False, placeholder="a82b2b5d")]},
        {"id": "export", "label": "Drop an export", "fields": [_f("mapping", "Column map", False, placeholder="inputs/store_mapping.yaml")]}]},
    {"id": "costs", "label": "Product costs (COGS)", "routes": [
        {"id": "google_sheet", "label": "Google Sheet", "fields": [_f("sheet", "Sheet link or id", placeholder="https://docs.google.com/spreadsheets/d/...")]},
        {"id": "csv", "label": "CSV file", "fields": [_f("path", "File in inputs/", False, placeholder="inputs/sku_cogs.csv")]},
        {"id": "crm_api", "label": "Your CRM or ERP", "fields": [
            _f("mcp", "Connector name in Claude", False, "Use this or the two below", "for example Zoho"),
            _f("base_url", "API address", False, placeholder="https://api.example.com"),
            _f("env_slot", "Name of the key in .env", False, placeholder="CRM_API_KEY")]},
        {"id": "store", "label": "Cost field in my store", "fields": []}]},
    {"id": "shipping", "label": "Shipping & RTO", "routes": [
        {"id": "shiprocket", "label": "Shiprocket", "fields": [_f("via", "Connection method", False, "API user pulls automatically; Export uses CSV upload", "api_key", choices=[("api_key", "Shiprocket API user (automatic)"), ("export", "CSV export upload"), ("mcp", "Claude connector")])]},
        {"id": "delhivery", "label": "Delhivery", "fields": [_f("via", "Connection method", False, "API token or CSV export upload", "api_key", choices=[("api_key", "API token"), ("export", "CSV export upload"), ("mcp", "Claude connector")])]},
        {"id": "shipstation", "label": "ShipStation", "fields": [_f("via", "Connection method", False, "API key or CSV export upload", "api_key", choices=[("api_key", "API key"), ("export", "CSV export upload"), ("mcp", "Claude connector")])]},
        {"id": "aftership", "label": "AfterShip", "fields": [_f("via", "Connection method", False, "API key or CSV export upload", "api_key", choices=[("api_key", "API key"), ("export", "CSV export upload"), ("mcp", "Claude connector")])]},
        {"id": "shopify", "label": "Shopify fulfillments", "fields": [_f("via", "Connection method", False, "Uses your Shopify token or CSV export", "api_key", choices=[("api_key", "Shopify API"), ("export", "CSV export upload")])]},
        {"id": "csv", "label": "Any courier CSV", "fields": [_f("path", "File in inputs/", False, placeholder="inputs/shipments.csv")]},
        {"id": "store", "label": "My store's order addresses", "fields": []}]},
    {"id": "stock", "label": "Inventory / Stock", "routes": STOCK_ROUTES},
    {"id": "prices", "label": "Market price", "routes": [
        {"id": "public_feed", "label": "Public price feed", "fields": [
            _f("symbol", "Feed symbol", placeholder="GC=F"), _f("index", "Short name", False, placeholder="gold_inr_10g"),
            _f("override", "Your own price (optional)", False, placeholder="114500"), _f("from", "Your price from", False, placeholder="2026-11-28")]}]},
    {"id": "channels", "label": "Messages", "routes": [
        {"id": "email", "label": "Email", "fields": [_f("to", "Your email address", placeholder="you@example.com")]},
        {"id": "slack", "label": "Slack", "fields": [_f("channel", "Channel", False, placeholder="#ads-agent")]},
        {"id": "whatsapp", "label": "WhatsApp", "fields": []}]},
]}
_ROUTES = {k["id"]: {r["id"]: r for r in k["routes"]} for k in ADD_SPEC["kinds"]}

EMAIL = re.compile(r"^[^@\s]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
HOST = re.compile(r"^(?=.{4,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
SLOT = re.compile(r"^[A-Z][A-Z0-9_]{2,60}$")


def _clean_url(v: str, field: str) -> str:
    try:
        u = urlparse(v)
    except ValueError as e:
        raise ValueError(f"{field}: not a web address") from e
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise ValueError(f"{field}: use a plain https address with no key, password or ? part in it")
    return _safe_base(v)


def _inputs_path(v: str, field: str, suffixes: tuple) -> str:
    v = v.replace("\\", "/").strip()
    if not v.startswith("inputs/") or ".." in v.split("/") or not v.endswith(suffixes) or not re.match(r"^[A-Za-z0-9_./-]+$", v):
        raise ValueError(f"{field}: give a file under inputs/ ending in {' or '.join(suffixes)}")
    return v


def _plan(root: Path, kind: str, route: str, fields: dict, env: set[str]) -> dict:
    """Validate the fields; return what to write (section, merge) and what the owner must give."""
    g = {k: str(v).strip() for k, v in (fields or {}).items() if v is not None and str(v).strip() != ""}
    connector, slots, files, steps, write, missing = None, [], [], [], {}, []
    if kind == "costs":
        if route == "google_sheet":
            sheet = g.get("sheet", "")
            m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]{20,})", sheet) or re.match(r"^([A-Za-z0-9_-]{20,100})$", sheet)
            if sheet and not m:
                raise ValueError("sheet: paste the sheet's link or its id (the long part after /d/)")
            if not sheet:
                missing.append("sheet")
            connector = "Google Drive (or Google Sheets)"
            steps.append("Columns: sku, unit_cogs, valid_from (one row per product and date its cost starts).")
            steps.append("Private sheet: turn on the Google Drive connector in claude.ai, Settings > Connectors. "
                         "Or share the sheet as anyone with the link can view, so the sync reads it on its own.")
            files.append("inputs/cogs_sheet_export.csv")
            write = {"costs": {"route": "google_sheet", "google_sheet_id": m.group(1) if m else ""}}
        elif route == "csv":
            path = _inputs_path(g.get("path", "inputs/sku_cogs.csv"), "path", (".csv",))
            files.append(path)
            steps.append(f"Save the sheet as {path} with columns sku, unit_cogs, valid_from.")
            write = {"costs": {"route": "csv", **({"file": path} if path != "inputs/sku_cogs.csv" else {})}}
        elif route == "crm_api":
            if g.get("mcp"):
                if not re.match(r"^[\w .()-]{2,60}$", g["mcp"]):
                    raise ValueError("mcp: a connector name, letters and spaces only")
                connector = g["mcp"]
                steps.append(f"Turn on the {g['mcp']} connector in claude.ai, Settings > Connectors, and sign in once.")
                write = {"costs": {"route": "crm_api", "crm": {"mcp": g["mcp"]}}}
            elif g.get("base_url") or g.get("env_slot"):
                if not g.get("base_url"):
                    missing.append("base_url")
                if not g.get("env_slot"):
                    missing.append("env_slot")
                base = _clean_url(g["base_url"], "base_url") if g.get("base_url") else None
                if g.get("env_slot") and not SLOT.match(g["env_slot"]):
                    raise ValueError("env_slot: capital letters, digits and _ only, for example CRM_API_KEY")
                if g.get("env_slot"):
                    slots.append(g["env_slot"])
                    steps.append(f"Put {g['env_slot']}= with a read-only key in clients/{Path(root).name}/.env.")
                write = {"costs": {"route": "crm_api", "crm": {"base_url": base, "env": g.get("env_slot")}}}
            else:
                missing.append("mcp")
            steps.append("The nightly Claude run saves the costs to inputs/sku_cogs.csv, and the sync loads them.")
            files.append("inputs/sku_cogs.csv")
        else:  # store
            steps.append("Fill in the cost field for each product in your store.")
            steps.append("The store's key (Store orders) must be able to read products.")
            files.append("inputs/sku_cogs.csv")
            write = {"costs": {"route": "store"}}
    elif kind == "prices":
        sym = g.get("symbol", "")
        if not sym:
            missing.append("symbol")
        elif not re.match(r"^[A-Za-z0-9=^.\-]{1,20}$", sym):
            raise ValueError("symbol: a feed symbol such as GC=F or USDINR=X")
        idx = g.get("index") or re.sub(r"[^a-z0-9]+", "_", sym.lower()).strip("_")
        if idx and not re.match(r"^[a-z][a-z0-9_]{1,40}$", idx):
            raise ValueError("index: small letters, digits and _ only, starting with a letter")
        feed = {"symbol": sym}
        if g.get("override"):
            try:
                v = float(g["override"].replace(",", ""))
            except ValueError as e:
                raise ValueError("override: a number, for example 114500") from e
            if not v > 0:
                raise ValueError("override: must be more than 0")
            frm = g.get("from") or date.today().isoformat()
            try:
                date.fromisoformat(frm)
            except ValueError as e:
                raise ValueError("from: a date like 2026-11-28") from e
            feed["override"] = {"value": v, "from": frm, "by": "owner"}
        steps.append("No key needed: the price comes from a public feed each night.")
        steps.append("Say which costs follow this price in inputs/cost_index_rules.yaml (share of each cost that moves).")
        files += ["inputs/cost_index_rules.yaml", "inputs/cost_index_weekly.csv"]
        write = {"prices": {"route": "public_feed", "feeds": {idx: feed}}} if sym else {}
    elif kind == "channels":
        c = ex.CHANNELS[route]
        slots += [k for k, _ in c["need"]]
        if route == "email":
            to = g.get("to", "")
            if not to:
                missing.append("to")
            elif not EMAIL.match(to):
                raise ValueError("to: an email address like you@example.com")
            connector = "Gmail (instead of the keys)"
            write = {"channels": {"email": {"on": True, **({"to": to} if to else {})}}}
        elif route == "slack":
            chan = g.get("channel", "")
            if chan and not re.match(r"^#?[\w-]{1,80}$", chan):
                raise ValueError("channel: a channel name like #ads-agent or its id")
            connector = "Slack (instead of the webhook)"
            write = {"channels": {"slack": {"on": True, **({"channel": chan} if chan else {})}}}
        else:
            write = {"channels": {"whatsapp": {"on": True}}}
        steps += c["steps"]
    elif kind == "store":
        if route in ("shopify", "woocommerce"):
            dom = g.get("domain", "").lower()
            dom = re.sub(r"^https?://", "", dom).split("/")[0]
            if not dom:
                missing.append("domain")
            elif not HOST.match(dom):
                raise ValueError("domain: the shop's address, for example yourshop.myshopify.com")
            if route == "shopify":
                slots.append("SHOPIFY_ACCESS_TOKEN")
                steps.append("Shopify: Settings > Apps > Develop apps > Create an app with read_orders and read_products only. Copy the Admin API token.")
            else:
                slots += ["WOO_CONSUMER_KEY", "WOO_CONSUMER_SECRET"]
                steps.append("WooCommerce: Settings > Advanced > REST API > Add key, permission Read.")
            write = {"store": {"route": f"{route}_api", "domain": dom}} if dom else {}
        elif route == "custom":
            url = g.get("url", "")
            base = _clean_url(url, "url") if url else None
            if not url:
                missing.append("url")
            slot = g.get("key_env") or "STORE_API_KEY"
            if not re.match(r"^[A-Z][A-Z0-9_]{2,60}$", slot):
                raise ValueError("key_env: a name like STORE_API_KEY (capital letters, digits and _)")
            slots.append(slot)
            lst = g.get("list", "orders")
            if lst and not re.match(r"^[A-Za-z0-9_.]{1,80}$", lst):
                raise ValueError("list: a field name like orders or data.orders")
            steps.append("Ask whoever runs the site for a read-only key to the orders address, and put it in .env.")
            steps.append("If the order fields have other names, map them under store.custom_api.fields "
                         "(id, created_at, total, status, payment_method, line_items) in connections.yaml.")
            write = {"store": {"route": "custom_api", "custom_api": {"url": base, "list": lst, "key_env": slot}}} if base else {}
        elif route == "metabase":
            url = g.get("url", "")
            base = _clean_url(url, "url") if url else None
            if not url:
                missing.append("url")
            mb = {"url": base} if base else {}
            if g.get("dashboard"):
                if not g["dashboard"].isdigit():
                    raise ValueError("dashboard: the number in the dashboard's address")
                mb["dashboard"] = int(g["dashboard"])
            if g.get("date_param"):
                if not re.match(r"^[A-Za-z0-9_-]{4,40}$", g["date_param"]):
                    raise ValueError("date_param: the date filter's id, letters and digits")
                mb["date_param"] = g["date_param"]
            slots += ["METABASE_API_KEY", "METABASE_USERNAME", "METABASE_PASSWORD"]
            steps.append("Ask your Metabase admin for a read-only user (or an API key) and put it in .env: the app then reads "
                         "Metabase directly, with no browser. Check it with: python -m core.connect.metabase clients/<brand> --check")
            steps.append("List the saved questions for daily sales, orders by payment, refunds and SKUs sold under store.metabase.cards (CONNECT_DATA.md, option 3).")
            write = {"store": {"metabase": mb}} if base else {}
        else:  # export
            mp = _inputs_path(g.get("mapping", "inputs/store_mapping.yaml"), "mapping", (".yaml", ".yml"))
            files += ["inputs/drop/", mp]
            steps.append("Download your orders export and drop it in inputs/drop/.")
            steps.append(f"Describe its columns once in {mp} (start from preset: shopify_orders_export).")
            write = {"store": {"route": "csv_drop", "mapping": mp}}
    elif kind == "shipping":
        from core.connect.connections import SHIPPING_PROVIDERS
        files.append("inputs/shipments.csv")
        steps.append("Columns: order_id and status (delivered, rto, returned, chargeback, in_transit, lost) are needed; "
                     "ship_date, pincode or zip, city, state, country, courier, payment_mode, status_date and shipping_cost help.")
        if route == "csv":
            path = _inputs_path(g.get("path", "inputs/shipments.csv"), "path", (".csv",))
            if path != "inputs/shipments.csv":
                raise ValueError("path: the sync reads inputs/shipments.csv; save the file under that name")
            steps.append("Save the file as inputs/shipments.csv. The next sync loads it.")
            write = {"shipping": {"route": "csv"}}
        elif route == "store":
            steps.append("The nightly Claude run (or your Metabase question) saves each order's state, city, pincode or ZIP "
                         "and delivery status to inputs/shipments.csv. Never names, phones or street addresses.")
            write = {"shipping": {"route": "store"}}
        else:
            via = g.get("via", "export").lower()
            if via not in ("export", "api_key", "mcp"):
                raise ValueError("via: export, api_key or mcp")
            if route == "shopify" and via == "mcp":
                raise ValueError("via: export or api_key for Shopify fulfillments")
            blk = {"route": "aggregator", "provider": route, "via": via}
            if via == "api_key":
                slots += list(SHIPPING_PROVIDERS[route])
                blk["env"] = list(SHIPPING_PROVIDERS[route])
                steps.append(f"Put {', '.join(s + '=' for s in SHIPPING_PROVIDERS[route])} in clients/{Path(root).name}/.env "
                             "(a read-only or API user). The nightly Claude run pulls the last 60 days into inputs/shipments.csv.")
            elif via == "mcp":
                connector = route.title()
                blk["mcp"] = route.title()
                steps.append(f"Turn on a {route.title()} connector in claude.ai, Settings > Connectors. The nightly Claude run "
                             "saves the shipments to inputs/shipments.csv.")
            else:
                steps.append(f"Download the {route.title()} shipments report (last 60 days or more) and save it as "
                             "inputs/shipments.csv. Its own column names are fine: the sync maps them.")
            write = {"shipping": blk}
    elif kind == "stock":
        from core.engine import stock
        sp = stock.plan_source(root, route, fields)
        slots += sp["slots"]
        files += sp["files"]
        steps += sp["steps"]
        write = sp["write"]
    elif kind == "meta":
        from core.pack import setup
        acct = g.get("account_id", "")
        if not acct:
            missing.append("account_id")
        elif not setup.ACCOUNT.match(acct):
            raise ValueError("account_id: it looks like act_1234567890 (in Ads Manager's address)")
        acct = acct if not acct or acct.startswith("act_") else "act_" + acct
        if route == "mcp":
            connector = "Meta Ads (Meta MCP)"
            steps.append("Turn on the Meta Ads connector in claude.ai, Settings > Connectors, and sign in with read access.")
            steps.append("Each pull runs a short Claude session on your plan: no key to manage, but it uses your Claude "
                         "limits (about $1 to $3 a day of API-equivalent use per brand).")
        else:
            slots.append("META_ACCESS_TOKEN")
            steps.append("Make a read-only token (ads_read only) in Meta Business settings, System users (CONNECT_DATA.md).")
            steps.append("Pulls go straight to Meta's API with no AI model: free to run and faster. A token that can change "
                         "the account is refused. Changing ads (pause, turn on) keeps its own setting.")
        write = {"meta": {"route": route, "account_id": acct}} if acct else {}
    return {"connector": connector, "env": [{"name": s, "set": s in env} for s in dict.fromkeys(slots)],
            "files": [{"path": f, "exists": (Path(root) / f).exists()} for f in dict.fromkeys(files)],
            "steps": steps, "write": write, "missing": missing}


def _merge(a: dict, b: dict) -> dict:
    out = dict(a or {})
    for k, v in b.items():
        out[k] = _merge(out.get(k) if isinstance(out.get(k), dict) else {}, v) if isinstance(v, dict) else v
    return out


def _blocks(text: str) -> list[tuple[str | None, str]]:
    """Split a YAML file into top-level blocks: (key or None for comments and blank lines before any key, text)."""
    out: list[list] = [[None, ""]]
    for line in text.splitlines(keepends=True):
        m = re.match(r"^([A-Za-z_][\w-]*)\s*:", line)
        if m:
            out.append([m.group(1), line])
        else:
            out[-1][1] += line
    return [(k, t) for k, t in out]


def write_section(path: Path, section: str, value: dict) -> Path | None:
    """Replace one top-level section of a YAML file, keeping every other section as written. Returns the .bak path."""
    path = Path(path)
    text = path.read_text(encoding="utf-8") if path.exists() else "# How this brand's data gets in. Keys go in .env in this folder, never here.\n"
    before = yaml.safe_load(text) or {}
    if not isinstance(before, dict):
        raise ValueError("connections.yaml is not a mapping; fix it by hand first")
    bak = None
    if path.exists():
        bak = path.with_name(path.name + ".bak")
        shutil.copy2(path, bak)
    dumped = yaml.safe_dump({section: value}, sort_keys=False, allow_unicode=True, default_flow_style=False)
    parts, done = [], False
    for k, t in _blocks(text):
        if k == section and not done:
            m = re.search(r"\n((?:[ \t]*\n|#[^\n]*\n)+)$", t)   # blank lines and comments that open the next section
            parts.append(dumped + (m.group(1) if m else ""))
            done = True
        elif k == section:
            continue  # a duplicate key: drop it, the merged value holds both
        else:
            parts.append(t)
    if not done:
        sep = "" if text.endswith("\n") or not text else "\n"
        parts.append(sep + dumped)
    new = "".join(parts)
    expect = {**before, section: value}
    if (yaml.safe_load(new) or {}) != expect:   # never write something that reads back differently: dump it whole
        head = "".join(t for k, t in _blocks(text) if k is None)
        new = head + yaml.safe_dump(expect, sort_keys=False, allow_unicode=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(new, encoding="utf-8")
    tmp.replace(path)
    return bak


def add_source(root: Path, body: dict) -> dict:
    """What the owner must give for this kind and route; when the fields are complete (and save is not false), the entry
    is merged into connections.yaml after a .bak copy."""
    root = Path(root)
    if not isinstance(body, dict):
        raise ValueError("send {kind, route, fields}")
    kind, route = str(body.get("kind") or ""), str(body.get("route") or "")
    if kind not in _ROUTES:
        raise ValueError(f"unknown kind {kind!r}: use one of {', '.join(_ROUTES)}")
    if route not in _ROUTES[kind]:
        raise ValueError(f"unknown route {route!r} for {kind}: use one of {', '.join(_ROUTES[kind])}")
    fields = body.get("fields") or {}
    if not isinstance(fields, dict):
        raise ValueError("fields must be an object")
    known = {f["name"] for f in _ROUTES[kind][route]["fields"]}
    extra = sorted(set(fields) - known)
    if extra:
        raise ValueError(f"unknown field(s) {', '.join(extra)} for {kind} {route}")
    if any(not isinstance(v, (str, int, float)) or len(str(v)) > 500 for v in fields.values() if v is not None):
        raise ValueError("each field is one short line of text")
    p = _plan(root, kind, route, fields, _env_names(root))
    complete = not p["missing"] and bool(p["write"])
    out = {"kind": kind, "route": route, "label": f"{next(k['label'] for k in ADD_SPEC['kinds'] if k['id'] == kind)}: {_ROUTES[kind][route]['label']}",
           "connector": p["connector"], "env": p["env"], "files": p["files"], "steps": p["steps"], "missing": p["missing"],
           "complete": complete, "saved": False, "backup": None, "file": f"clients/{root.name}/connections.yaml"}
    if complete and body.get("save", True) is not False:
        cpath = root / "connections.yaml"
        cur = _yaml(cpath)
        (section, val), = p["write"].items()
        merged = _merge(cur.get(section) if isinstance(cur.get(section), dict) else {}, val)
        if section == "store" and "route" not in merged:
            merged = {"route": "csv_drop", **merged}
        bak = write_section(cpath, section, merged)
        out.update(saved=True, backup=(f"clients/{root.name}/{bak.name}" if bak else None), section=section)
        secrets_in = body.get("secrets")
        if isinstance(secrets_in, dict) and any(str(v or "").strip() for v in secrets_in.values()):
            env_res = save_env(root, secrets_in)
            out["saved_keys"] = env_res["saved"]
            env_now = _env_names(root)
            out["env"] = [{"name": k["name"], "set": k["name"] in env_now} for k in out["env"]]
    return out


def _allowed_env_slots() -> set[str]:
    from core.connect.connections import SHIPPING_PROVIDERS
    from core.pack import setup
    slots = set(re.findall(r"(?m)^([A-Z][A-Z0-9_]*)=", setup.ENV_SLOTS))
    for ks in SHIPPING_PROVIDERS.values():
        slots.update(ks)
    for c in ex.CHANNELS.values():
        slots |= {k for k, _ in c["need"] + c.get("or", []) + c["approve"]}
    slots |= {
        "OPENAI_API_KEY", "GEMINI_API_KEY",  # Claude runs on the owner's plan, so no Anthropic key slot
        "META_CAPI_TOKEN", "META_PIXEL_ID", "GOOGLE_ADS_DEVELOPER_TOKEN",
        "GOOGLE_ADS_CLIENT_ID", "GOOGLE_ADS_CLIENT_SECRET", "GOOGLE_ADS_REFRESH_TOKEN",
        "METABASE_SESSION", "CRM_API_KEY", "STOCK_API_KEY",
    }
    return slots


def save_env(root: Path, body: dict) -> dict:
    """Write-only local secret saver -> clients/<brand>/.env. Never returns secret values."""
    root = Path(root)
    raw = body.get("secrets") if isinstance(body, dict) and isinstance(body.get("secrets"), dict) else body
    if not isinstance(raw, dict):
        raise ValueError("send {secrets: {KEY: value}}")
    allowed = _allowed_env_slots()
    updates: dict[str, str] = {}
    for k, v in raw.items():
        key = str(k or "").strip()
        if not key:
            continue
        if not SLOT.match(key) or (key not in allowed and not key.endswith(("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_EMAIL"))):
            raise ValueError(f"unsupported .env key {key!r}")
        val = str(v or "").strip()
        if not val:
            continue
        if any(ch in val for ch in ("\r", "\n", "\x00")):
            raise ValueError(f"{key}: value must be a single line")
        if len(val) > 4000:
            raise ValueError(f"{key}: value is too long")
        updates[key] = val
    if not updates:
        raise ValueError("nothing to save: give at least one non-empty key")
    env_p = root / ".env"
    if env_p.exists():
        shutil.copy2(env_p, env_p.with_name(".env.bak"))
        lines = env_p.read_text(encoding="utf-8", errors="ignore").splitlines()
    else:
        from core.pack import setup
        lines = setup.ENV_SLOTS.splitlines()
    seen: set[str] = set()
    new_lines: list[str] = []
    for line in lines:
        m = re.match(r"^[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*=", line)
        if m and m.group(1) in updates:
            k = m.group(1)
            new_lines.append(f"{k}={updates[k]}")
            seen.add(k)
        else:
            new_lines.append(line)
    for k, v in updates.items():
        if k not in seen:
            new_lines.append(f"{k}={v}")
    tmp = env_p.with_name(".env.tmp")
    tmp.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    tmp.replace(env_p)
    return {"ok": True, "saved": sorted(updates), "env": admin(root)["env"]}


def upload_file(root: Path, body: dict) -> dict:
    """Save an uploaded CSV (COGS, shipments, orders, stock, channel spend) or brand logo inside clients/<brand>/."""
    import base64
    import io
    import pandas as pd

    root = Path(root)
    if not isinstance(body, dict):
        raise ValueError("send {target, filename, content_text | content_b64}")
    target = str(body.get("target") or "").strip().lower()
    fname = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(str(body.get("filename") or "upload.csv")).name).strip("._") or "upload.csv"

    if target == "brand_logo":
        b64 = str(body.get("content_b64") or "").strip()
        if not b64:
            raise ValueError("brand_logo requires content_b64")
        if "," in b64 and b64.lower().startswith("data:"):
            b64 = b64.split(",", 1)[1]
        raw = base64.b64decode(b64, validate=True)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("logo file must be under 2 MB")
        ext = Path(fname).suffix.lower().lstrip(".")
        if ext not in ("svg", "png", "webp", "jpg", "jpeg"):
            raise ValueError("logo must be .svg, .png, .webp, or .jpg")
        for old in ("logo.svg", "logo.png", "logo.webp", "logo.jpg", "logo.jpeg"):
            p_old = root / old
            if p_old.exists():
                p_old.unlink()
        dest = root / f"logo.{ext}"
        dest.write_bytes(raw)
        return {"ok": True, "target": target, "path": f"logo.{ext}", "bytes": len(raw)}

    text = body.get("content_text")
    if text is None and body.get("content_b64"):
        b64 = str(body["content_b64"]).strip()
        if "," in b64 and b64.lower().startswith("data:"):
            b64 = b64.split(",", 1)[1]
        text = base64.b64decode(b64, validate=True).decode("utf-8", errors="replace")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("uploaded file is empty")
    if len(text.encode("utf-8")) > 25 * 1024 * 1024:
        raise ValueError("uploaded CSV must be under 25 MB")

    inputs = root / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    if target == "shipments_csv":
        from core.engine import shipping
        df = pd.read_csv(io.StringIO(text), dtype=str)
        cleaned = shipping.clean(df)
        dest = inputs / "shipments.csv"
        cleaned.to_csv(dest, index=False)
        return {"ok": True, "target": target, "path": "inputs/shipments.csv", "rows": int(len(cleaned)),
                "note": "PII stripped and statuses normalised automatically."}
    if target == "cogs_csv":
        from core.connect import sku_costs
        df = pd.read_csv(io.StringIO(text), dtype=str)
        low = {}
        for c in df.columns:
            norm = re.sub(r"[^a-z0-9]+", "_", c.lower().strip()).strip("_")
            low[c.lower().strip()] = c
            low[norm] = c
        sku_c = next((low[w] for w in sku_costs.SKU_COLS if w in low), None)
        cost_c = next((low[w] for w in sku_costs.COST_COLS if w in low), None)
        if not sku_c or not cost_c:
            raise ValueError(f"COGS CSV needs a SKU column ({', '.join(sku_costs.SKU_COLS[:3])}) and a cost column ({', '.join(sku_costs.COST_COLS[:3])}). Found: {list(df.columns)}")
        out_df = pd.DataFrame({
            "sku": df[sku_c].astype(str).str.strip(),
            "unit_cogs": pd.to_numeric(df[cost_c], errors="coerce"),
            "valid_from": df[low["valid_from"]] if "valid_from" in low else date.today().isoformat(),
        })
        for opt in ("product_title", "product_group", "product_type"):
            if opt in low:
                out_df[opt] = df[low[opt]]
        out_df = out_df.dropna(subset=["unit_cogs"])
        out_df = out_df[out_df["sku"].ne("")]
        dest = inputs / "sku_cogs.csv"
        out_df.to_csv(dest, index=False)
        return {"ok": True, "target": target, "path": "inputs/sku_cogs.csv", "rows": int(len(out_df))}
    if target == "orders_csv":
        drop = inputs / "drop"
        drop.mkdir(parents=True, exist_ok=True)
        if not fname.lower().endswith(".csv"):
            fname += ".csv"
        dest = drop / fname
        dest.write_text(text, encoding="utf-8")
        return {"ok": True, "target": target, "path": f"inputs/drop/{fname}", "bytes": len(text.encode("utf-8"))}
    if target == "stock_csv":
        dest = inputs / "stock.csv"
        dest.write_text(text, encoding="utf-8")
        return {"ok": True, "target": target, "path": "inputs/stock.csv", "bytes": len(text.encode("utf-8"))}
    if target == "channel_spend_csv":
        dest = inputs / "channel_spend.csv"
        dest.write_text(text, encoding="utf-8")
        return {"ok": True, "target": target, "path": "inputs/channel_spend.csv", "bytes": len(text.encode("utf-8"))}
    if target == "custom_csv":
        cust = inputs / "custom"
        cust.mkdir(parents=True, exist_ok=True)
        if not fname.lower().endswith(".csv"):
            fname += ".csv"
        dest = cust / fname
        dest.write_text(text, encoding="utf-8")
        return {"ok": True, "target": target, "path": f"inputs/custom/{fname}", "bytes": len(text.encode("utf-8"))}
    raise ValueError("target must be cogs_csv, shipments_csv, orders_csv, stock_csv, channel_spend_csv, custom_csv, or brand_logo")
