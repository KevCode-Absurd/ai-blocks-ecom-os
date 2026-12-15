"""The owner's console on this computer: http://127.0.0.1:8767 (binds to 127.0.0.1 only).

    python -m core.console clients/brand-01 [--port 8767]

Static UI in core/console/ui/ (index.html, app.css, lib.js, screens/*.js, fonts in core/sim/static/). Every number
comes from core/console/api.py, the simulator (core/sim) and the budget curves (core/sim/curves.py). Nothing here
talks to Meta or sends a message: approvals land in the decision ledger and dry run stays on.

API (JSON):
  GET  /api/brands   POST /api/brands/switch {brand}   (an agency's brands; switching changes the active brand)
  GET  /api/setup    (the setup checklist: each step done or not, and the next command)
  GET  /api/brand    GET /api/impact  (money levers in rupees a month, the agent's record, decisions)
  GET  /api/today?from=&to=
  GET  /api/profit?from=&to=&days=all|sale|nonsale
  GET  /api/costs?q=            POST /api/costs/sku {sku, unit_cost, from?, why?}   POST /api/costs/assumption {key, value, from?, why?}
                                POST /api/costs/post_purchase {loss, on} | {loss, values, from?, why?} | {defaults: market}
  GET  /api/capi   GET /api/capi/guide   POST /api/capi/dry_run | capi/test_send {code?} | capi/switch {on} | capi/route {route}
                                (Profit to Meta, core/console/capi_screen.py; the switch is off by default and owner-only)
  GET  /api/shipping   (where orders fail after the sale; empty state without shipping data)
                    GET /api/shipping/cod_off.csv   (the store proposal: pincodes to switch COD off on, a download)
  GET  /api/actions             POST /api/actions/decide {ticket_id, decision: approved|rejected, why}
  GET  /api/manager?from&to&level[&parent][&show=all]   GET /api/manager/breakdown?from&to&level&by[&ids]
                    POST /api/manager/reject {level, id, verdict, label, kind, note}   POST /api/manager/mode {mode}
  GET  /api/models              POST /api/models/set {task, provider, model, connection}   POST /api/models/load {provider}
  GET  /api/settings            POST /api/settings/control_mode {mode, why}   POST /api/settings/autonomy {action, mode, why}
                                POST /api/settings/channel {channel, email_to?}   POST /api/settings/enhancement {name, on}
  GET  /api/sim/info  GET /api/sim/now[?fresh=1]   POST /api/sim/run {test_from, test_to?, money?, efficiency?, scenarios?, write?}
  POST /api/sim/whatif {rule, knobs, test_from, test_to?, money?}
  GET  /api/goals   GET /api/goals/report?format=html|md (download)   POST /api/goals/test {goal, test_from?, test_to?}
                                POST /api/goals/set {goal, why}
  GET  /api/learn   GET /api/versions/scorecard?version=   POST /api/learn/draft {ticket_id, accept, why}
                    POST /api/versions/stage|replay|promote|rollback {version?, why?, last_n?, force?}   POST /api/golden/run
  GET  /api/agent    (always-on loop, conversation, memory, what it learned)   POST /api/agent/say|run|timer|cancel|memory|send|setup|feedback|digest
  GET  /api/agent/state   POST /api/agent/state {on}   (the always-on agent's switch; off = the tick skips work)
  GET  /api/ads   GET /api/controls   POST /api/controls {level, entity_id, action: pause|restart}   GET|POST /api/ads/refresh
                    POST /api/controls/check   (read-only: does a headless Claude reach the Meta connector?)
                    POST /api/refresh/meta   (Claude reads the sync plan from Meta, read-only; then the sync)   POST /api/ads/rebuild
  GET  /api/lessons   (kill or scale, budget steps, audiences, creative elements)   POST /api/lessons/refresh
  GET  /api/data   (every warehouse table and view: rows, newest date; the pipeline strip)   (core/console/explore.py)
  GET  /api/data/table?name=schema.table&col=&q=&sort=&desc=   (first 200 rows; only a name the warehouse lists)
  GET  /api/data/csv?name=...   (the same rows as a download)   GET /api/rules   (the rules now, this brand's numbers)
  GET  /api/channels   POST /api/channels/test {channel}   (sent only while the brand's sending switch is on)
  GET  /api/mix   (Channels mix: blended MER and CAC, spend by channel, Meta claimed vs store orders, over-claim flag, setup)
  GET  /api/stock   GET /api/stock/sets.csv   POST /api/stock/pull | stock/propose   (core/engine/stock.py; proposals dry run)
  GET  /api/pacing   POST /api/pacing/propose | pacing/playbook {template, on}   (core/engine/pacing.py, playbooks.py)
  GET  /api/inputs   (input costs: trends, daily GP swing, media-buyer signal, exposure, hedges, options)
                    POST /api/inputs/hedge {input, kind, quantity, locked_rate, start, end, note?}   (inputs/hedges.yaml, keeps a .bak)
  GET  /api/sources   (every source: route, status, last good day, rows, landing file, tables, screens; connectors; admin)
                    GET /api/sources/connectors   POST /api/sources/connectors/refresh   (claude mcp list, in the background)
                    POST /api/sources/add {kind, route, fields, save?}   (what to give; then merges connections.yaml, keeps a .bak)
  GET  /api/memory?kind=&source=&subject=&offset=&limit=&eps_offset=&episode_kind=   (counts, candidates with evidence,
                    facts the agent knows, things that happened)   GET /api/memory/search?q=   GET /api/memory/fact/<id>/history
                    GET /api/memory/preview?entity=&situation=   (the exact working memory a run reads; core/console/memory_screen.py)
                    POST /api/memory/confirm|reject|retire {id, why?}   POST /api/memory/edit {id, statement}
                    POST /api/memory/add {statement, kind?, subject?}   (all through core/memory/agent_memory.py; facts.md follows)
  GET  /api/traces?kind=&status=&day=&q=&offset=&limit=   GET /api/trace/<id>   GET /api/history?kind=&who=&q=&from=&to=&offset=&limit=
                    GET  /api/evals   POST /api/evals/run {seed?}   POST /api/traces/dry_run   (core/console/traces_screen.py)
  GET  /api/bench   POST /api/bench/run {preset | outcome, drivers, level, months?}
                    POST /api/bench/track {same + track: [driver], on?}   POST /api/bench/rule {same + driver, text}
  GET  /api/me   (who is asking: masked email, role, what the role can do)   GET /api/people (owner)
  GET  /api/prefs   POST /api/prefs {prefs} | {reset: true}   (this person's look and layout; core/console/prefs.py)
                    POST /api/people/add|role|remove|new_link|settings (owner; core/console/access.py)
                    Every request checks the role first (403 names the role needed); every POST goes to
                    outputs/console/access_log.jsonl with the person's email. ?k=<key> becomes an HttpOnly cookie.
                    Who sees costs and profit (people.yaml money_visible_to, a person's see_money): for anyone else every
                    JSON answer goes through access.scrub(), access.MONEY_GET and money tables in Data answer 403, money
                    columns leave Data tables and CSVs, and access.MONEY_POST is refused.
  GET  /api/curves?from=&to=    POST /api/curves/plan {budget_change, from?, to?, keep?: [campaign_id], pause?: [campaign_id]}
  GET  /api/lift?share=&days=&holdout=   POST /api/lift/design {share, days, holdout} (saves nothing)
                    POST /api/lift/test {id?, kind, start, end, test_regions?, control_regions?, off_days?, spend_saved?, meta_result?}
                    POST /api/lift/factor {value, why, source?} | {off: true}   (core/engine/incrementality.py)
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from duckdb import ConnectionException, IOException

from core.console import access, api, router
from core.engine import currency
from core.console import bundle as speed
from core.pack import setup

UI = Path(__file__).with_name("ui")
# AI Blocks D2C Town (core/desktop, --town): the same console under /town/, in the town look. ui_town/ holds the town
# shell (index.html, town.css, town.js, its art); every other file it asks for (lib.js, kit.js, screens/*) is the
# console's own from ui/, so both looks run the same screens on the same data.
TOWN_UI = Path(__file__).with_name("ui_town")
FONTS = Path(__file__).resolve().parents[1] / "sim" / "static"
TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml",
         ".woff2": "font/woff2", ".txt": "text/plain", ".json": "application/json", ".png": "image/png",
         ".webmanifest": "application/manifest+json", ".webp": "image/webp", ".jpg": "image/jpeg"}
# The installable app (PWA): the phone's browser reads the manifest and its icons before anyone signs in, so they are
# served without a sign-in (no brand data in them). sw.js, the service worker, is scoped to the whole site.
PWA_PUBLIC = {"/manifest.webmanifest", "/icon-192.png", "/icon-512.png", "/icon-maskable-512.png", "/apple-touch-icon.png"}
# Speed (PRD-buyer-desk.md section 6; core/console/bundle.py): HTTP/1.1 keep-alive, gzip, one CSS and one JS bundle at
# /b/<hash>.css|js (index.html rewritten; ?nobundle=1 serves the original), ETag/304 on other files, and an in-memory
# cache of these pure read GETs (X-Cache: hit|miss). A desk GET opts out with `fn.nocache = True` or "live" in its path.
CACHED_GET = {
    "today", "profit", "manager", "manager/breakdown", "manager/workbench", "actions", "brand",
    "ads", "impact", "rules", "signals", "knowledge", "compliance", "mix", "stock", "pacing",
    "lessons", "lift", "curves",
    "capi", "data", "inputs", "shipping", "costs", "sources", "models", "setup", "setup/intake", "goals", "bench", "learn",
}
# Reads that load large tables into pandas. At most two work at once (the app's warm-up asks for many screens together),
# so their memory peaks don't stack; one that has waited 20 s goes ahead anyway, so a slow read never blocks the rest.
HEAVY_GET = {"stock", "shipping", "lift", "mix", "capi", "data"}
_HEAVY = threading.BoundedSemaphore(2)
SHORT_CACHED_GET = {"approvals", "brands", "memory", "traces/overview"}   # short TTL so background worker updates stay fresh while rapid nav is instant
CACHE_TTL = {"core": 600.0, "desk": 120.0, "short": 12.0}   # a backstop only: the key already carries the data version


def _embed_origins() -> list[str]:
    """Parse comma- or whitespace-separated origins from `AIB_EMBED_ORIGINS` into normalized `scheme://host[:port]`."""
    raw = (os.environ.get("AIB_EMBED_ORIGINS") or "").strip()
    if not raw:
        return []
    out: list[str] = []
    for part in raw.replace(",", " ").split():
        parsed = urlparse(part.strip())
        if parsed.scheme in ("http", "https") and parsed.netloc:
            norm = f"{parsed.scheme}://{parsed.netloc}"
            if norm not in out:
                out.append(norm)
    return out


def _frame_ancestors_csp() -> str:
    origins = _embed_origins()
    return "frame-ancestors 'self'" + ((" " + " ".join(origins)) if origins else "")


def _warehouse_busy(error: BaseException) -> bool:
    message = str(error).lower()
    return any(
        phrase in message
        for phrase in (
            "being used by another process",
            "conflicting lock",
            "could not set lock",
            "different configuration than existing connections",
        )
    )


def serve(root: Path, port: int = 8767, owner: str = "owner", host: str = "127.0.0.1",
          bundles: speed.Bundles | None = None) -> None:
    make_server(root, port, owner, host, bundles).serve_forever()


def _pull_on_open(R, delay: float = 8.0) -> threading.Thread | None:
    """Headless/fallback open-time pull: waits until UI boot settles, skips demo brands or any already-running
    UI/scheduler sync, and triggers one fast Tier-1 yesterday+today delta pull if stale. Never under pytest."""
    if os.environ.get("ECOMOS_AI_OFF") == "1" or os.environ.get("PYTEST_CURRENT_TEST"):
        return None

    def go():
        time.sleep(delay)
        try:
            from core.alwayson import autosync
            from core.console import controls, live_today, sync_desk
            root = R()
            if sync_desk._is_demo_brand(root):
                return
            if controls.config(root)["route"] not in ("mcp", "api", "token"):
                return
            if autosync.running(root) or live_today.brand_state(root).get("state") == "running":
                return
            if autosync.on_open_due(root):
                controls.refresh(root)
        except Exception:
            traceback.print_exc()

    th = threading.Thread(target=go, daemon=True, name="pull-on-open")
    th.start()
    return th


def make_server(root: Path, port: int = 8767, owner: str = "owner", host: str = "127.0.0.1",
                bundles: speed.Bundles | None = None) -> ThreadingHTTPServer:
    """The console's server, bound and ready; the caller runs serve_forever() (the desktop app does it in a thread,
    and passes bundles it built while the slow imports ran)."""
    lock = threading.Lock()
    state: dict = {"root": Path(root).resolve(), "on_switch": None}

    def R() -> Path:  # the brand folder being shown; an agency switches it from the top bar
        return state["root"]

    currency.set_default(currency.of_root(state["root"]))   # threads with no request of their own write in its money

    if not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            from core.console import scheduler as _scheduler
            _scheduler.start_daemon(R, interval_sec=15)
        except Exception:
            pass
    _pull_on_open(R)

    def sim():
        if "sim" not in state:
            from core.sim.run import Sim
            state["sim"] = Sim(R())
        return state["sim"]

    def switch(brand: str) -> dict:
        from core.pack.agency import Agency
        ag = Agency(R().parents[1])
        ag.switch(brand)                     # refuses an unknown brand or a missing folder
        new_root = (R().parent / brand).resolve()
        with lock:
            state["root"] = new_root
            state.pop("sim", None)
        currency.set_default(currency.of_root(new_root))   # threads with no request of their own: the new brand's money
        cache.clear()
        try:
            speed.invalidate_all_caches()
        except Exception:
            pass
        if state["on_switch"] is not None:   # the desktop app remembers the brand now, so a crash never reopens the old one
            try:
                state["on_switch"](new_root)
            except Exception:
                traceback.print_exc()
        return setup.brands(R())

    cache = speed.ApiCache()
    try:
        if bundles is None:
            cache_dir = None
            if not os.environ.get("PYTEST_CURRENT_TEST"):
                import tempfile
                cache_dir = Path(tempfile.gettempdir()) / "aiblocks-console-bundle-cache"
            bundles = speed.Bundles(UI, cache_dir=cache_dir)
        bundles.fresh()
        print(f"  bundles: {bundles.info.get('files')} files in {len(bundles.info.get('bundles', []))} bundles, "
              f"{bundles.info.get('gzip_bytes', 0) // 1024} KB gzipped ({bundles.info.get('ms')} ms)")
    except Exception:
        traceback.print_exc()
        bundles = None

    inflight: dict[tuple, threading.Event] = {}   # a cacheable read being worked out now -> set when its answer is in
    inflight_lock = threading.Lock()

    def cacheable(p: str) -> str | None:
        """'core', 'short', or 'desk' for a pure read GET whose answer may be cached, else None."""
        if p in CACHED_GET:
            return "core"
        if p in SHORT_CACHED_GET:
            return "short"
        if p.startswith("desk/"):
            from core.console import desk_routes
            desk_routes.load()
            fn = desk_routes.GET.get(p)
            if fn is not None and not getattr(fn, "nocache", False) and not getattr(fn, "live", False):
                if "live" not in p or getattr(fn, "cacheable", False):
                    return "short" if getattr(fn, "short", False) else "desk"
        return None

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"   # keep-alive: every answer carries its Content-Length
        timeout = 75                    # an idle kept-alive connection closes after this many seconds
        _head = False                   # a HEAD request: headers only
        _ckey = None                    # this GET's API cache key while it is a miss
        _xcache = None
        _t0 = 0.0

        def handle_one_request(self):
            """Every answer is written in the shown brand's currency (core/engine/currency.active)."""
            try:
                cur = currency.of_root(R())
            except Exception:
                cur = currency.DEFAULT
            with currency.use(cur):
                return super().handle_one_request()

        def _write(self, data: bytes):
            if not self._head:
                self.wfile.write(data)

        def _send(self, code, body, ctype="application/json", cache_control="no-store", gz_body=None, headers=()):
            data = None
            if code == 200 and self._ckey is not None and not isinstance(body, bytes):   # cached as compact JSON + pre-gzipped bytes
                data = json.dumps(body, ensure_ascii=False, separators=(",", ":"), default=str).encode()
                gz_cached = speed.gz(data) if speed.compressible(ctype, len(data)) else None
                cache.put(self._ckey, (data, gz_cached), self._cgen)
                if gz_body is None and not getattr(self, "_nomoney", False):
                    gz_body = gz_cached
            self._ckey = None
            if getattr(self, "_nomoney", False) and not isinstance(body, bytes):   # costs and profit hidden by the owner
                body, data, gz_body = access.scrub(body), None, None
            if data is None:
                data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, separators=(",", ":"), default=str).encode()
            enc = None
            if (gz_body is not None or speed.compressible(ctype, len(data))) and speed.accepts_gzip(self.headers):
                data, enc = (gz_body if gz_body is not None else speed.gz(data)), "gzip"
            self._code = code
            self.send_response(code)
            is_text = ctype.startswith("text/") or ctype in ("application/json", "application/javascript", "image/svg+xml")
            self.send_header("Content-Type", f"{ctype}; charset=utf-8" if is_text else ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-Brand-Id", R().name)
            if ctype == "text/html":
                self.send_header("Content-Security-Policy", _frame_ancestors_csp())
            if enc:
                self.send_header("Content-Encoding", enc)
            if enc or gz_body is not None or speed.compressible(ctype, len(data)):
                self.send_header("Vary", "Accept-Encoding")
            if self._xcache:
                self.send_header("X-Cache", self._xcache)
            if self._t0:   # the server's own time for this answer (the browser shows it under Timing)
                self.send_header("Server-Timing", f"app;dur={(time.perf_counter() - self._t0) * 1000:.1f}"
                                                  + (f', cache;desc="{self._xcache}"' if self._xcache else ""))
            for k, v in [*headers, *getattr(self, "_extra", [])]:
                self.send_header(k, v)
            self.end_headers()
            self._write(data)

        # ---- people and access (core/console/access.py): who is asking, and may they?
        def _who(self, q: dict) -> dict:
            key, src = access.key_from(self.headers, q, self.server.server_address[1])
            self._ip = access.client_ip(self.headers, self.client_address[0], self.headers.get("Host"))   # a tunnel is remote
            self._key = key
            who = access.identify(R(), self._ip, key, src, host)
            self._extra = []
            self._nomoney = False
            if key and not who["bad_key"] and src == "link":
                self._extra = [("Set-Cookie", self._cookie(key, 31536000))]
            self._by = owner if who.get("via") == "this computer" else (who.get("email") or owner)
            self._role = who.get("role")   # the CRM shows a rep only their own calls (core/console/crm_routes.py)
            return who

        def _cookie(self, value: str, max_age: int) -> str:
            https = access.is_https(self.headers)
            embed = bool(_embed_origins()) and https
            samesite = "None" if embed else "Strict"
            sec = "; Secure" if https else ""
            return f"{access.cookie_name(self.server.server_address[1])}={value}; HttpOnly; SameSite={samesite}; Path=/; Max-Age={max_age}{sec}"

        def _redirect(self, where: str):
            self._code = 302
            self.send_response(302)
            self.send_header("Location", where)
            for k, v in getattr(self, "_extra", []):
                self.send_header(k, v)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        # ---- the agency CRM's public pages (core/crm/public.py): one document or one access checklist per link token,
        # and the Calendly and Meta lead webhooks. They answer before the sign-in gate and reach nothing else; no brand
        # id header, no trace on an error, and nothing a client typed is logged.
        def _public_reply(self, code: int, body: bytes, ctype: str, headers):
            self._code = code
            self.send_response(code)
            self.send_header("Content-Type", f"{ctype}; charset=utf-8" if ctype.startswith("text/") or ctype == "application/json" else ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self._write(body)

        def _public_ip(self) -> str:
            return access.client_ip(self.headers, self.client_address[0], self.headers.get("Host"))

        def _public_get(self, u, q: dict):
            from core.crm import public
            try:
                r = public.handle_get(R().parents[1], u.path, q, self._public_ip())
            except Exception:
                r = (500, b"Something went wrong. Try again in a minute.", "text/plain", public.HEADERS)
            self._public_reply(*r)

        def _public_post(self, n: int):
            from core.crm import public
            if n > public.MAX_BODY:
                self.close_connection = True
                return self._public_reply(413, b"That is too large to send.", "text/plain", public.HEADERS)
            raw = self.rfile.read(n) if n else b""
            u = urlparse(self.path)
            origin = self.headers.get("Origin")
            if origin and origin != "null" and not u.path.startswith("/p/hook/") and urlparse(origin).netloc != (self.headers.get("Host") or ""):
                return self._public_reply(403, b"A page from another site may not post here.", "text/plain", public.HEADERS)
            try:
                r = public.handle_post(R().parents[1], u.path, raw, self.headers, self._public_ip())
            except Exception:
                r = (500, b"Something went wrong. Try again in a minute.", "text/plain", public.HEADERS)
            return self._public_reply(*r)

        def _gate_get(self, u, q: dict):
            """None: answered here (healthz, bad key 403, ?k= redirect, nobody, GET /api/me, sign-in/out). Else who."""
            if u.path == "/healthz":
                self._send(200, {"ok": True, "brand": R().name})
                return None
            if u.path == "/oauth/mcp/callback":
                from core.connect import mcp_client
                code, body, ctype = mcp_client.handle_web_oauth_callback(q)
                self._public_reply(code, body, ctype, (("Cache-Control", "no-store"),))
                return None
            if u.path == "/oauth/mcp-client.json":
                from core.connect import mcp_client
                code, body, ctype = mcp_client.handle_client_metadata_request(self.headers)
                self._public_reply(code, body, ctype, (("Cache-Control", "public, max-age=300"),))
                return None
            if u.path.startswith("/hooks/approvals/"):
                from core.act import webhook_bridge
                hit = webhook_bridge.match_hook_path(u.path)
                if hit and hit[1] == "whatsapp":
                    code, body, ctype = webhook_bridge.handle_whatsapp_verify(R().parent, hit[0], q)
                    self._public_reply(code, body, ctype, (("Cache-Control", "no-store"),))
                    return None
                self._public_reply(404, b'{"error":"not found"}', "application/json", (("Cache-Control", "no-store"),))
                return None
            if u.path.startswith("/p/"):
                self._public_get(u, q)
                return None
            who = self._who(q)
            if u.path == "/logout":   # the web link's sign-out: end this session, clear the cookie
                access.end_session(R(), self._key)
                self._extra = [("Set-Cookie", self._cookie("", 0))]
                self._redirect("/login")
                return None
            if u.path in PWA_PUBLIC and not who["bad_key"]:
                self._static(u.path)
                return None
            if not u.path.startswith("/api/") and not who["bad_key"]:
                if who["role"] is None and access.password_info(R())["set"]:   # not signed in on the web link: sign-in page only
                    if u.path == "/login":
                        login_html = access.LOGIN_PAGE.replace("AI Blocks D2C OS", "AI Blocks D2C Town")
                        self._send(200, login_html.encode("utf-8"), "text/html")
                    else:
                        self._redirect("/login")
                    return None
                if u.path == "/login":
                    self._redirect("/")
                    return None
            if who["bad_key"]:
                return self._send(403, {"error": "This link is not valid any more. Ask the owner for a new one.", "needs": "viewer"})
            if "k" in q and not u.path.startswith("/api/"):   # the key leaves the address bar: cookie, then redirect
                rest = "&".join(f"{k}={x}" for k, v in parse_qs(u.query).items() if k != "k" for x in v)
                self._code = 302
                self.send_response(302)
                self.send_header("Location", (u.path or "/") + (f"?{rest}" if rest else ""))
                for k, v in self._extra:
                    self.send_header(k, v)
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return None
            if u.path == "/api/me":
                return self._send(200, access.me(R(), who))
            if u.path.startswith("/api/") and not access.allowed(who["role"], "viewer"):
                return self._send(403, access.denied("viewer", who))
            if u.path == "/api/people" and not access.allowed(who["role"], "owner"):
                return self._send(403, access.denied("owner", who))
            if u.path.startswith("/api/"):
                gate = access.module_gate(R(), who, u.path)   # module off for the brand, or not on this person's list
                if gate:
                    return self._send(403, gate)
            if u.path.startswith("/api/"):
                self._nomoney = not access.sees_money(R(), who)
                if self._nomoney and u.path[5:] in access.MONEY_GET:
                    return self._send(403, access.money_denied(access.MONEY_GET[u.path[5:]]))
            return who

        def _data_nomoney(self, p: str, q: dict):
            """The Data screen for a person who may not see money: no cost tables, no money columns, no money filters."""
            from core.console import explore
            if p == "data":
                d = explore.catalog(R())
                d["tables"] = [t for t in d["tables"] if not access.money_table(t["id"])]
                for x in d.get("schemas") or []:
                    x["tables"] = sum(t["schema"] == x["schema"] for t in d["tables"])
                d["schemas"] = [x for x in d.get("schemas") or [] if x["tables"]]
                return self._send(200, d)
            name = q.get("name", "")
            if access.money_table(name) or any(access.is_money_key(q.get(k) or "") for k in ("col", "sort")):
                return self._send(403, access.money_denied("This table"))
            if p == "data/table":
                t = explore.table(R(), name, q.get("col"), q.get("q"), q.get("sort"), q.get("desc", ""), q.get("limit", 200))
                keep = [i for i, c in enumerate(t["columns"]) if not access.is_money_key(c["name"])]
                t["columns"] = [t["columns"][i] for i in keep]
                t["rows"] = [[r[i] for i in keep] for r in t["rows"]]
                return self._send(200, t)
            import csv
            import io
            body, ctype, fname = explore.table_csv(R(), name, q.get("col"), q.get("q"), q.get("sort"), q.get("desc", ""))
            rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
            keep = [i for i, c in enumerate(rows[0] if rows else []) if not access.is_money_key(c)]
            buf = io.StringIO()
            csv.writer(buf).writerows([[r[i] for i in keep if i < len(r)] for r in rows])
            return self._download(buf.getvalue().encode("utf-8-sig"), ctype, fname)

        def _download(self, data: bytes, ctype: str, fname: str):
            self.send_response(200)
            is_text = ctype.startswith("text/") or ctype in ("application/json", "application/javascript")
            self.send_header("Content-Type", f"{ctype}; charset=utf-8" if is_text else ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("X-Brand-Id", R().name)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self._write(data)

        def _static(self, path: str, q: dict | None = None):
            rel = path.lstrip("/") or "index.html"
            if rel == "town":   # the town's files are relative to /town/
                return self._redirect("/town/")
            if rel.startswith("town/"):   # the town look: its own file when ui_town/ has it, else the console's
                sub = rel[5:] or "index.html"
                f = (TOWN_UI / sub).resolve()
                if TOWN_UI.resolve() in f.parents and f.is_file() and f.suffix in TYPES:
                    if sub == "index.html":
                        return self._send(200, f.read_bytes(), "text/html", "no-store", headers=[("Pragma", "no-cache")])
                    tag = speed.etag(f.stat())
                    if tag in [t.strip() for t in (self.headers.get("If-None-Match") or "").split(",")]:
                        self._code = 304
                        self.send_response(304)
                        self.send_header("ETag", tag)
                        self.send_header("Cache-Control", "no-cache")
                        self.end_headers()
                        return None
                    return self._send(200, f.read_bytes(), TYPES[f.suffix], "no-cache", headers=[("ETag", tag)])
                if sub in ("index.html", "sw.js") or sub.startswith("b/"):
                    return self._send(404, {"error": "not found"})
                rel = sub
            if rel == "favicon.ico":   # browsers ask for /favicon.ico even with <link rel="icon">; answer fast from memory
                fav = FONTS / "favicon.svg"
                if fav.is_file():
                    return self._send(200, fav.read_bytes(), "image/svg+xml", "public, max-age=86400")
                return self._send(204, b"", "image/x-icon", "public, max-age=86400")
            if bundles is not None and rel == "index.html" and not (q or {}).get("nobundle"):   # the shell, two bundles
                try:
                    html, html_gz = bundles.page()
                    return self._send(200, html, "text/html", "no-store", gz_body=html_gz, headers=[("Pragma", "no-cache")])
                except Exception:
                    traceback.print_exc()
            if bundles is not None and rel.startswith("b/"):   # /b/<hash>.css|js: content-named, cached for a year
                a = bundles.asset(rel[2:])
                if a is None:
                    return self._send(404, {"error": "not found"})
                return self._send(200, a[0], a[2], "private, max-age=31536000, immutable", gz_body=a[1])
            base = FONTS if rel.startswith("static/") else UI
            rel = rel[7:] if rel.startswith("static/") else rel
            f = (base / rel).resolve()
            if base.resolve() not in f.parents or not f.is_file() or f.suffix not in TYPES:   # no way out of the folder
                return self._send(404, {"error": "not found"})
            if rel == "index.html":   # ?nobundle=1: the original page, never cached
                return self._send(200, f.read_bytes(), TYPES[f.suffix], "no-store", headers=[("Pragma", "no-cache")])
            tag = speed.etag(f.stat())   # a file outside the bundles: the browser asks again, 304 when unchanged
            if tag in [t.strip() for t in (self.headers.get("If-None-Match") or "").split(",")]:
                self._code = 304
                self.send_response(304)
                self.send_header("ETag", tag)
                self.send_header("Cache-Control", "no-cache")
                for k, v in getattr(self, "_extra", []):
                    self.send_header(k, v)
                self.end_headers()
                return None
            if rel == "sw.js":   # the service worker: always checked for a new copy, allowed to control the whole site
                return self._send(200, f.read_bytes(), "application/javascript", "no-cache",
                                  headers=[("ETag", tag), ("Service-Worker-Allowed", "/")])
            return self._send(200, f.read_bytes(), TYPES[f.suffix], "no-cache", headers=[("ETag", tag)])

        def do_HEAD(self):
            self._head = True
            try:
                self.do_GET()
            finally:
                self._head = False

        def do_GET(self):
            self._ckey, self._xcache, self._t0 = None, None, time.perf_counter()
            u = urlparse(self.path)
            q = {k: v[-1] for k, v in parse_qs(u.query).items()}
            if self._gate_get(u, q) is None:
                return
            q.pop("k", None)
            self._mine = None
            try:
                with api.read_scope():   # the warehouse opens once for this answer, however many reads it makes
                    return self._get(u, q)
            finally:
                if self._mine is not None:   # this request worked out a shared read: let the ones waiting on it go
                    with inflight_lock:
                        inflight.pop(self._mine[0], None)
                    self._mine[1].set()

        def _get(self, u, q: dict):
            try:
                if u.path == "/api/people":
                    return self._send(200, access.people(R()))
                if not u.path.startswith("/api/"):
                    if u.path.rstrip("/") == "/guide":   # the reference guide (core/console/guide.py via desk_routes)
                        from core.console import desk_routes
                        page = desk_routes.handle_page(R(), "/guide")
                        if page is not None:
                            return self._send(200, page.encode("utf-8"), "text/html")
                    return self._static(u.path, q)
                p = u.path[5:]
                kind = cacheable(p)
                if kind:   # a pure read: answer from memory when the brand's data has not changed since
                    key = (str(R()), p, tuple(sorted(q.items())), self._nomoney, self._by if kind == "desk" else "",
                           cache.signature(R()))
                    hit = cache.get(key, CACHE_TTL[kind])
                    self._xcache = "miss" if hit is None else "hit"
                    if hit is None:   # the same read already being worked out (a prefetch, the app's warm-up): wait for it
                        with inflight_lock:
                            ev = inflight.get(key)
                            if ev is None:
                                self._mine = (key, threading.Event())
                                inflight[key] = self._mine[1]
                        if ev is not None and ev.wait(60):
                            hit = cache.get(key, CACHE_TTL[kind])
                            self._xcache = "shared" if hit is not None else "miss"
                    if hit is not None:   # scrub stays per person: a person who may not see money gets it scrubbed
                        raw_hit, gz_hit = hit if isinstance(hit, tuple) else (hit, None)
                        return self._send(200, json.loads(raw_hit) if self._nomoney else raw_hit,
                                          gz_body=None if self._nomoney else gz_hit)
                    self._ckey, self._cgen = key, cache.gen
                if self._nomoney and p in ("data", "data/table", "data/csv"):
                    return self._data_nomoney(p, q)
                rctx = router.RouteContext(
                    root_fn=R,
                    sim_fn=sim,
                    switch_fn=switch,
                    lock=lock,
                    by=self._by,
                    role=getattr(self, "_role", None),
                    nomoney=self._nomoney,
                )
                held = p in HEAVY_GET and _HEAVY.acquire(timeout=20)
                try:
                    res = router.dispatch_get(rctx, p, q)
                finally:
                    if held:
                        _HEAVY.release()
                if isinstance(res, router.DownloadReply):
                    return self._download(res.body, res.ctype, res.filename)
                if isinstance(res, router.RawReply):
                    return self._send(res.status, res.body, res.ctype)
                return self._send(200, res)
            except PermissionError as e:
                return self._send(403, {"error": str(e)})
            except (ValueError, KeyError) as e:
                return self._send(400, {"error": str(e)})
            except BaseException as e:
                if not (R() / "warehouse.duckdb").exists():   # a new brand: data screens wait for the first sync
                    return self._send(409, {"error": f"No data yet. Run the first sync: python -m core.pack sync {R().name}", "no_data": True})
                if isinstance(e, KeyboardInterrupt):
                    raise
                if isinstance(e, (IOException, ConnectionException)) and _warehouse_busy(e):
                    return self._send(503, {"code": "warehouse_busy", "error": "The reporting database is temporarily in use."})
                traceback.print_exc()
                if isinstance(e, IOException):
                    return self._send(500, {"error": "The console couldn't read the report data."})
                return self._send(500, {"error": f"{type(e).__name__}: {e}"})

        def do_POST(self):
            """The role check, people/*, a guide's words to memory, then the routes below; every POST is logged."""
            self._ckey, self._xcache, self._t0 = None, None, time.perf_counter()
            if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():   # unread body: never reuse this
                self.close_connection = True
            n = int(self.headers.get("Content-Length") or 0)
            if self.path.startswith("/p/"):   # a prospect's signing or access page, or a webhook: core/crm/public.py
                return self._public_post(n)
            if self.path.startswith("/hooks/approvals/"):   # signed 1-tap Slack & WhatsApp approval webhooks
                from core.act import webhook_bridge
                u_hook = urlparse(self.path)
                hit = webhook_bridge.match_hook_path(u_hook.path)
                if not hit:
                    return self._public_reply(404, b'{"error":"not found"}', "application/json", (("Cache-Control", "no-store"),))
                raw_hook = self.rfile.read(n) if n else b""
                hdr_map = {k: v for k, v in self.headers.items()}
                if hit[1] == "slack":
                    code, body, ctype = webhook_bridge.handle_slack_webhook(R().parent, hit[0], raw_hook, hdr_map)
                else:
                    code, body, ctype = webhook_bridge.handle_whatsapp_webhook(R().parent, hit[0], raw_hook, hdr_map)
                return self._public_reply(code, body, ctype, (("Cache-Control", "no-store"),))
            self._raw = self.rfile.read(n) if n else b""
            u = urlparse(self.path)
            q = {k: v[-1] for k, v in parse_qs(u.query).items()}
            p = u.path[5:] if u.path.startswith("/api/") else u.path
            who = self._who(q)
            try:
                body = json.loads(self._raw or b"{}")
            except ValueError:
                body = {}
            body = body if isinstance(body, dict) else {}
            need = access.needed(p, body, access.load(R()))
            self._nomoney = not access.sees_money(R(), who)
            self._code = 500
            try:
                origin = self.headers.get("Origin")
                if origin and (origin == "null" or urlparse(origin).netloc != (self.headers.get("Host") or "")):   # another site posting here
                    return self._send(403, {"error": "A page from another site may not change this console.", "needs": need})
                if u.path == "/api/cloud/cron":   # scheduled cloud trigger (Cloudflare Cron / external scheduler); fails closed
                    from dataclasses import asdict
                    from core.cloud import r2_sync, runtime as cloud_runtime

                    provided = self.headers.get("X-Cloud-Cron-Secret") or ""
                    if not cloud_runtime.verify_cron_secret(provided):
                        return self._send(403, {"error": "Invalid or unconfigured cloud cron secret."})
                    mode_raw = str(body.get("mode") or q.get("mode") or "refresh").strip().lower()
                    if mode_raw not in ("refresh", "nightly", "tick"):
                        return self._send(400, {"error": "mode must be refresh, nightly, or tick"})
                    brand_ids = body.get("brands") if isinstance(body.get("brands"), list) else None
                    res = cloud_runtime.run_cron_pass(
                        R().parent,
                        mode=mode_raw,
                        cfg=r2_sync.SnapshotConfig.from_env(),
                        brand_ids=[str(x) for x in brand_ids] if brand_ids else None,
                    )
                    return self._send(200 if res.ok else 500, asdict(res))
                if u.path == "/login":   # the web link's sign-in: the console password, a few tries per address
                    if not access.password_info(R())["set"]:
                        return self._send(403, {"error": "No console password is set. On the computer that runs the console: "
                                                         "python -m core.console.access password <brand folder>"})
                    if not access.may_try(self._ip):
                        return self._send(429, {"error": "Too many tries. Wait 10 minutes and try again."})
                    role = access.check_password(R(), str(body.get("password") or ""))
                    if not role:
                        return self._send(401, {"error": "That password is not right."})
                    self._extra = [("Set-Cookie", self._cookie(access.new_session(R(), role), access.SESSION_DAYS * 86400))]
                    return self._send(200, {"ok": True, "role": role})
                if who["bad_key"]:
                    return self._send(403, {"error": "This link is not valid any more. Ask the owner for a new one.", "needs": need})
                if not access.allowed(who["role"], need):
                    return self._send(403, access.denied(need, who))
                gate = access.module_gate(R(), who, p)
                if gate:
                    return self._send(403, gate)
                if self._nomoney and p.startswith(access.MONEY_POST):   # costs, hedges, Profit to Meta
                    return self._send(403, access.money_denied("This change"))
                if p.startswith("people/"):
                    return self._send(200, access.manage(R(), p.split("/", 1)[1], body, self._by, self.server.server_address[1], host))
                r = access.guide_post(R(), p, body, who)
                if r is not None:
                    return self._send(200, r)
                return self._do_post()
            except PermissionError as e:
                return self._send(403, {"error": str(e)})
            except (ValueError, KeyError, TypeError) as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:
                traceback.print_exc()
                return self._send(500, {"error": f"{type(e).__name__}: {e}"})
            finally:
                is_preview = p == "sources/add" and not body.get("save")
                if not is_preview and p not in (
                    "prefs", "/login", "today/live", "desk/explain", "desk/launch/check",
                    "desk/founder/cogs/price", "desk/ret/message/lint", "desk/ret/push/preview",
                    "desk/meta-ops/sweep", "desk/meta-ops/creative-read/stress-test",
                    "desk/meta-ops/diagnose", "desk/meta-ops/draft/plan", "desk/meta-ops/adapt",
                ):   # a write may change any cached read: start afresh (these change none)
                    cache.clear()
                    coh = sys.modules.get("core.engine.coherence")
                    if coh is not None:
                        coh.clear_summary_memo()
                try:
                    access.log_action(R(), who, p, body, getattr(self, "_code", 500), need)
                except Exception:
                    traceback.print_exc()

        def _do_post(self):
            try:
                raw_body = json.loads(self._raw or b"{}")
                b = raw_body if isinstance(raw_body, dict) else {}
                p = urlparse(self.path).path[5:]
                rctx = router.RouteContext(
                    root_fn=R,
                    sim_fn=sim,
                    switch_fn=switch,
                    lock=lock,
                    by=self._by,
                    role=getattr(self, "_role", None),
                    nomoney=self._nomoney,
                )
                res = router.dispatch_post(rctx, p, b)
                if isinstance(res, router.DownloadReply):
                    return self._download(res.body, res.ctype, res.filename)
                if isinstance(res, router.RawReply):
                    return self._send(res.status, res.body, res.ctype)
                return self._send(200, res)
            except PermissionError as e:
                return self._send(403, {"error": str(e)})
            except (ValueError, KeyError, TypeError) as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:
                traceback.print_exc()
                return self._send(500, {"error": f"{type(e).__name__}: {e}"})

        def log_message(self, *a):
            pass

    print(f"Console for {R().name}: http://{host}:{port}  (Ctrl+C to stop)")
    if host not in ("127.0.0.1", "localhost") and not access.load(R())["people"]:
        print("  Bound beyond this computer with no people.yaml: only this computer can use it. Add people for links.")
    httpd = ThreadingHTTPServer((host, port), H)
    httpd.brand_root = R   # the brand being shown (the brand menu may switch it); the desktop app remembers it
    httpd.on_brand_switch = lambda fn: state.update(on_switch=fn)   # fn(new brand folder) after each switch

    def preload():   # load desk routes & coherence immediately; defer heavy secondary warmups until after first paint
        try:
            from core.console import desk_routes
            desk_routes.load()
            from core.engine import coherence
            with api.read_scope():   # built now, while the window opens: the first screen (Overall Brand) waits on it
                api.brand(R())
                coherence.cross_desk_summary(R())
            time.sleep(3.5)
            try:   # here, not in a thread of its own: the vector store below waits for it, so the two peaks never add up
                from core.console import founder_routes
                founder_routes.prewarm(R(), wait=True)
            except Exception:
                pass
            if (R() / "outputs" / "sim_v2").is_dir():   # warm cached vector store in background so #simulator opens fast
                from core.sim import vector_store
                vector_store.build_vector_store(R(), allow_api=False)
        except Exception:
            traceback.print_exc()
    from core.memory.read_scope import SHARED_TTL
    SHARED_TTL["coherence_summary"] = 10.0   # the first screen and the header badges share one cross-desk summary
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        threading.Thread(target=preload, name="console-desk-preload", daemon=True).start()
    return httpd


def main(argv=None, bundles: speed.Bundles | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m core.console")
    ap.add_argument("brand_folder", nargs="?", help="clients/<brand>; leave out to open the active brand")
    ap.add_argument("--port", type=int, default=8767)
    ap.add_argument("--host", default="127.0.0.1", help="127.0.0.1 (default). Anything else needs personal links, even here")
    a = ap.parse_args(argv)
    folder = a.brand_folder
    if not folder:
        from core.pack.agency import Agency
        ag = Agency()
        b = ag.active() or (ag.ids() or [None])[0]
        if not b and (Path(__file__).resolve().parents[2] / "clients" / "example-brand" / "warehouse.duckdb").exists():
            b = "example-brand"
        if not b:
            print("no brand yet: run  python -m core.pack setup")
            return 1
        folder = str(ag.clients / b)
    serve(Path(folder), a.port, host=a.host, bundles=bundles)
    return 0
