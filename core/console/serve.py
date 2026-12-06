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

from core.console import access, api
from core.console import bundle as speed
from core.pack import setup

UI = Path(__file__).with_name("ui")
FONTS = Path(__file__).resolve().parents[1] / "sim" / "static"
TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml",
         ".woff2": "font/woff2", ".txt": "text/plain", ".json": "application/json", ".png": "image/png",
         ".webmanifest": "application/manifest+json"}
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
SHORT_CACHED_GET = {"approvals", "memory", "traces/overview"}   # short TTL so background worker updates stay fresh while rapid nav is instant
CACHE_TTL = {"core": 600.0, "desk": 120.0, "short": 12.0}   # a backstop only: the key already carries the data version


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


def _pull_on_open(R, delay: float = 3.0) -> threading.Thread | None:
    """The app opened: when the last pull is older than notifications.yaml refresh.on_open_if_older_min (default 60),
    start one quick pull (today, and yesterday until it is final) in the background a few seconds after start, so the
    first screen paints from the warehouse at once and never waits for it. Never under the test suite."""
    if os.environ.get("ECOMOS_AI_OFF") == "1" or os.environ.get("PYTEST_CURRENT_TEST"):
        return None

    def go():
        time.sleep(delay)
        try:
            from core.alwayson import autosync  # noqa: PLC0415
            from core.console import controls  # noqa: PLC0415
            root = R()
            if controls.config(root)["route"] not in ("mcp", "api", "token"):
                return
            if autosync.on_open_due(root):
                controls.refresh(root)
        except Exception:  # noqa: BLE001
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

    if not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            from core.console import scheduler as _scheduler  # noqa: PLC0415
            _scheduler.start_daemon(R, interval_sec=15)
        except Exception:  # noqa: BLE001
            pass
    _pull_on_open(R)

    def sim():
        if "sim" not in state:
            from core.sim.run import Sim  # noqa: PLC0415
            state["sim"] = Sim(R())
        return state["sim"]

    def switch(brand: str) -> dict:
        from core.pack.agency import Agency  # noqa: PLC0415
        ag = Agency(R().parents[1])
        ag.switch(brand)                     # refuses an unknown brand or a missing folder
        new_root = (R().parent / brand).resolve()
        with lock:
            state["root"] = new_root
            state.pop("sim", None)
        cache.clear()
        if state["on_switch"] is not None:   # the desktop app remembers the brand now, so a crash never reopens the old one
            try:
                state["on_switch"](new_root)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        return setup.brands(R())

    cache = speed.ApiCache()
    try:
        if bundles is None:
            cache_dir = None
            if not os.environ.get("PYTEST_CURRENT_TEST"):
                import tempfile  # noqa: PLC0415
                cache_dir = Path(tempfile.gettempdir()) / "aiblocks-console-bundle-cache"
            bundles = speed.Bundles(UI, cache_dir=cache_dir)
        bundles.fresh()
        print(f"  bundles: {bundles.info.get('files')} files in {len(bundles.info.get('bundles', []))} bundles, "
              f"{bundles.info.get('gzip_bytes', 0) // 1024} KB gzipped ({bundles.info.get('ms')} ms)")
    except Exception:  # noqa: BLE001  (a bundling fault must not stop the console: it serves the files one by one)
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
            from core.console import desk_routes  # noqa: PLC0415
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
            sec = "; Secure" if access.is_https(self.headers) else ""
            return f"{access.cookie_name(self.server.server_address[1])}={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}{sec}"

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
            from core.crm import public  # noqa: PLC0415
            try:
                r = public.handle_get(R().parents[1], u.path, q, self._public_ip())
            except Exception:  # noqa: BLE001
                r = (500, b"Something went wrong. Try again in a minute.", "text/plain", public.HEADERS)
            self._public_reply(*r)

        def _public_post(self, n: int):
            from core.crm import public  # noqa: PLC0415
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
            except Exception:  # noqa: BLE001  (never echo an error here: the body may hold a key the client pasted)
                r = (500, b"Something went wrong. Try again in a minute.", "text/plain", public.HEADERS)
            return self._public_reply(*r)

        def _gate_get(self, u, q: dict):
            """None: answered here (bad key 403, the ?k= redirect, nobody, GET /api/me, sign-in and sign-out). Else who."""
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
                        self._send(200, access.LOGIN_PAGE.encode("utf-8"), "text/html")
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
                self._nomoney = not access.sees_money(R(), who)
                if self._nomoney and u.path[5:] in access.MONEY_GET:
                    return self._send(403, access.money_denied(access.MONEY_GET[u.path[5:]]))
            return who

        def _data_nomoney(self, p: str, q: dict):
            """The Data screen for a person who may not see money: no cost tables, no money columns, no money filters."""
            from core.console import explore  # noqa: PLC0415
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
            import csv  # noqa: PLC0415
            import io  # noqa: PLC0415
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
            if rel == "favicon.ico":   # browsers ask for /favicon.ico even with <link rel="icon">; answer fast from memory
                fav = FONTS / "favicon.svg"
                if fav.is_file():
                    return self._send(200, fav.read_bytes(), "image/svg+xml", "public, max-age=86400")
                return self._send(204, b"", "image/x-icon", "public, max-age=86400")
            if bundles is not None and rel == "index.html" and not (q or {}).get("nobundle"):   # the shell, two bundles
                try:
                    html, html_gz = bundles.page()
                    return self._send(200, html, "text/html", "no-store", gz_body=html_gz, headers=[("Pragma", "no-cache")])
                except Exception:  # noqa: BLE001  (fall back to the page with one tag per file)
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

        def do_HEAD(self):  # noqa: N802
            self._head = True
            try:
                self.do_GET()
            finally:
                self._head = False

        def do_GET(self):  # noqa: N802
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
                        from core.console import desk_routes  # noqa: PLC0415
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
                if p.startswith("desk/"):   # the buyer's desk (PRD-buyer-desk.md): core/console/desk_routes.py
                    from core.console import desk_routes  # noqa: PLC0415
                    r = desk_routes.handle_get(R(), p, q, {"by": self._by, "nomoney": self._nomoney, "role": getattr(self, "_role", None)})
                    if isinstance(r, tuple):
                        if len(r) == 2:
                            return self._send(200, r[0], r[1])
                        return self._download(*r)
                    return self._send(200, r)
                if self._nomoney and p in ("data", "data/table", "data/csv"):
                    return self._data_nomoney(p, q)
                if p == "prefs":   # this person's look and layout (core/console/prefs.py)
                    from core.console import prefs  # noqa: PLC0415
                    return self._send(200, prefs.get(R(), self._by))
                if p == "brand":
                    return self._send(200, api.brand(R()))
                if p == "brand/logo":
                    loc = api.local_brand_logo(R())
                    if loc is None:
                        return self._send(404, {"error": "no local brand logo"})
                    return self._send(200, loc[0], loc[1])
                if p == "brands":
                    return self._send(200, setup.brands(R()))
                if p == "setup":
                    return self._send(200, setup.checklist(R()))
                if p == "setup/intake":
                    from core.pack import intake  # noqa: PLC0415
                    sec = (q.get("section") or "").strip() or None
                    st_i = intake.status(R())
                    nxt_i = intake.next_questions(R(), section=sec)
                    return self._send(200, {"status": st_i, "next": nxt_i, "answers": intake.values(R())})
                if p == "today":
                    return self._send(200, api.today(R(), q.get("from"), q.get("to")))
                if p == "profit":
                    return self._send(200, api.profit(R(), q.get("from"), q.get("to"), q.get("days", "all")))
                if p == "costs":
                    return self._send(200, api.costs(R(), q.get("q", "")))
                if p == "shipping":
                    return self._send(200, api.shipping(R()))
                if p in ("capi", "capi/guide"):   # Profit to Meta screen (core/console/capi_screen.py)
                    from core.console import capi_screen  # noqa: PLC0415
                    return self._send(200, capi_screen.get(R(), p, q))
                if p == "shipping/cod_off.csv":
                    body, ctype, fname = api.shipping_cod_csv(R())
                    return self._download(body, ctype, fname)
                if p == "actions":
                    return self._send(200, api.actions(R()))
                if p == "manager/workbench":
                    from core.console import buyer  # noqa: PLC0415
                    return self._send(200, buyer.report(R(), q.get("from"), q.get("to"), q.get("view", "review"),
                                                        q.get("level", "account"), q.get("id"), not self._nomoney))
                if p in ("manager", "manager/breakdown"):   # Ads Manager (core/console/manager.py), read-only
                    from core.console import manager  # noqa: PLC0415
                    frm, to = q.get("from") or "", q.get("to") or ""
                    if not (len(frm) == 10 and len(to) == 10):
                        raise ValueError("give from and to as yyyy-mm-dd")
                    if p == "manager":
                        return self._send(200, manager.rows(R(), frm, to, q.get("level") or "campaign", q.get("parent") or None,
                                                            show=q.get("show") or "delivery", include_profit=not self._nomoney))
                    return self._send(200, manager.breakdown(R(), frm, to, q.get("level") or "account", q.get("by") or "",
                                                             [x for x in (q.get("ids") or "").split(",") if x]))
                if p == "settings":
                    return self._send(200, api.settings(R()))
                if p == "models":   # Settings > Models (core/models.py): which model does each job; key set or not, never its value
                    from core import models  # noqa: PLC0415
                    return self._send(200, models.info(R()))
                if p == "impact":
                    with lock:
                        return self._send(200, api.impact(R(), sim()))
                if p == "goals":
                    with lock:
                        return self._send(200, api.goals_info(R(), sim()))
                if p == "bench":
                    return self._send(200, api.bench_info(R()))
                if p == "learn":
                    return self._send(200, api.learn_info(R()))
                if p == "today/live":   # today so far, read-only snapshot (core/console/live_today.py)
                    from core.console import live_today  # noqa: PLC0415
                    return self._send(200, live_today.snapshot(R()))
                if p in ("ads", "controls", "ads/refresh", "agent/state"):   # owner controls (core/console/controls.py)
                    from core.console import controls  # noqa: PLC0415
                    fn = {"ads": controls.ads, "controls": controls.controls, "ads/refresh": controls.refresh_status,
                          "agent/state": controls.agent_state}[p]
                    return self._send(200, fn(R()))
                if p == "agent":
                    from core.console import agent  # noqa: PLC0415
                    return self._send(200, agent.info(R()))
                if p == "lessons":
                    from core.console import lessons  # noqa: PLC0415
                    with lock:
                        return self._send(200, lessons.lessons(R()))
                if p in ("data", "data/table", "rules", "channels"):   # Data, Rules, Settings channels (core/console/explore.py)
                    from core.console import explore  # noqa: PLC0415
                    if p == "data":
                        return self._send(200, explore.catalog(R()))
                    if p == "data/table":
                        return self._send(200, explore.table(R(), q.get("name", ""), q.get("col"), q.get("q"), q.get("sort"),
                                                             q.get("desc", ""), q.get("limit", 200)))
                    return self._send(200, explore.rules(R()) if p == "rules" else explore.channels(R()))
                if p in ("sources", "sources/connectors"):   # Sources screen (core/console/sources.py)
                    from core.console import sources  # noqa: PLC0415
                    if p == "sources":
                        return self._send(200, sources.sources(R(), conns=sources.connectors(R(), auto=True)))
                    return self._send(200, sources.connectors(R()))
                if p in ("approvals", "approvals/outbox"):   # Approvals screen (core/console/approvals_screen.py)
                    from core.console import approvals_screen  # noqa: PLC0415
                    r = approvals_screen.get(R(), p, q)
                    return self._send(200, r) if r is not None else self._send(404, {"error": "not found"})
                if p == "lift":   # Lift screen: how many sales Meta really causes (core/engine/incrementality.py)
                    from core.engine import incrementality  # noqa: PLC0415
                    return self._send(200, incrementality.lift(R(), **q))
                if p == "mix":   # Channels mix screen: blended MER, spend by channel, Meta claimed vs store (core/console/mix_screen.py)
                    from core.console import mix_screen  # noqa: PLC0415
                    return self._send(200, mix_screen.mix(R()))
                if p in ("stock", "stock/sets.csv"):   # Stock screen: cover, spend on sold-out products (core/engine/stock.py)
                    from core.engine import stock  # noqa: PLC0415
                    if p == "stock":
                        return self._send(200, stock.stock(R()))
                    body, ctype, fname = stock.sets_csv(R())
                    return self._download(body, ctype, fname)
                if p == "pacing":   # Pacing screen: month pace and sale playbooks (core/engine/pacing.py, playbooks.py)
                    from core.engine import pacing  # noqa: PLC0415
                    return self._send(200, pacing.pacing(R()))
                if p == "inputs":   # Input costs screen: trends, GP swing, signal, exposure, hedges (core/engine/input_costs.py)
                    from core.engine import input_costs  # noqa: PLC0415
                    return self._send(200, input_costs.inputs(R()))
                if p in ("traces", "history", "evals", "traces/overview", "evals/gate") or p.startswith("trace/"):   # Traces screen (core/console/traces_screen.py)
                    from core.console import traces_screen  # noqa: PLC0415
                    r = traces_screen.get(R(), p, q)
                    return self._send(200, r) if r is not None else self._send(404, {"error": "not found"})
                if p == "memory" or p.startswith("memory/"):   # Memory screen (core/console/memory_screen.py)
                    from core.console import memory_screen  # noqa: PLC0415
                    r = memory_screen.get(R(), p, q)
                    return self._send(200, r) if r is not None else self._send(404, {"error": "not found"})
                if p == "data/csv":
                    from core.console import explore  # noqa: PLC0415
                    body, ctype, fname = explore.table_csv(R(), q.get("name", ""), q.get("col"), q.get("q"), q.get("sort"), q.get("desc", ""))
                    return self._download(body, ctype, fname)
                if p == "versions/scorecard":
                    body, ctype, fname = api.versions_scorecard(R(), q.get("version", ""))
                    return self._download(body, ctype, fname)
                if p == "goals/report":
                    body, ctype, fname = api.goals_report(R(), q.get("format", "html"))
                    return self._download(body, ctype, fname)
                if p == "export/excel":
                    from core.console import excel_export  # noqa: PLC0415
                    body, ctype, fname = excel_export.build_workbook(
                        R(),
                        from_day=q.get("from") or None,
                        to_day=q.get("to") or None,
                        scope=q.get("scope") or "all",
                        nomoney=self._nomoney,
                        founder_period=q.get("founder_period") or "auto",
                    )
                    return self._download(body, ctype, fname)
                if p == "sim/info":
                    return self._send(200, sim().info())
                if p == "sim/now":
                    from core.sim import agent  # noqa: PLC0415
                    with lock:
                        return self._send(200, agent.now(sim(), cache=q.get("fresh") != "1"))
                if p == "curves":
                    from core.sim import curves  # noqa: PLC0415
                    with lock:
                        return self._send(200, curves.curves(sim(), q.get("from"), q.get("to")))
                if p in ("signals", "knowledge", "compliance", "log"):   # tracking, Meta facts, ad checks, the agent's log
                    from core.console import signals  # noqa: PLC0415
                    return self._send(200, getattr(signals, p)(R(), **q))
                return self._send(404, {"error": "not found"})
            except (ValueError, KeyError) as e:
                return self._send(400, {"error": str(e)})
            except BaseException as e:  # noqa: BLE001  (SystemExit from a script must not drop the connection)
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

        def do_POST(self):  # noqa: N802
            """The role check, people/*, a guide's words to memory, then the routes below; every POST is logged."""
            self._ckey, self._xcache, self._t0 = None, None, time.perf_counter()
            if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():   # unread body: never reuse this
                self.close_connection = True
            n = int(self.headers.get("Content-Length") or 0)
            if self.path.startswith("/p/"):   # a prospect's signing or access page, or a webhook: core/crm/public.py
                return self._public_post(n)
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
                if origin and urlparse(origin).netloc != (self.headers.get("Host") or ""):   # another site posting here
                    return self._send(403, {"error": "A page from another site may not change this console.", "needs": need})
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
                if self._nomoney and p.startswith(access.MONEY_POST):   # costs, hedges, Profit to Meta
                    return self._send(403, access.money_denied("This change"))
                if p.startswith("people/"):
                    return self._send(200, access.manage(R(), p.split("/", 1)[1], body, self._by, self.server.server_address[1], host))
                r = access.guide_post(R(), p, body, who)
                if r is not None:
                    return self._send(200, r)
                return self._do_post()
            except (ValueError, KeyError, TypeError) as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                return self._send(500, {"error": f"{type(e).__name__}: {e}"})
            finally:
                is_preview = p == "sources/add" and not body.get("save")
                if not is_preview and p not in ("prefs", "/login", "today/live", "desk/explain", "desk/launch/check", "desk/founder/cogs/price", "desk/ret/message/lint", "desk/ret/push/preview"):   # a write may change any cached read: start afresh (these change none)
                    cache.clear()
                    coh = sys.modules.get("core.engine.coherence")
                    if coh is not None:
                        coh.clear_summary_memo()
                try:
                    access.log_action(R(), who, p, body, getattr(self, "_code", 500), need)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()

        def _do_post(self):
            try:
                b = json.loads(self._raw or b"{}")
                p = urlparse(self.path).path[5:]
                by = self._by
                if p.startswith("desk/"):   # the buyer's desk: core/console/desk_routes.py
                    from core.console import desk_routes  # noqa: PLC0415
                    return self._send(200, desk_routes.handle_post(R(), p, b if isinstance(b, dict) else {},
                                                                   {"by": by, "nomoney": self._nomoney, "role": getattr(self, "_role", None)}, lock))
                if p in ("controls", "controls/check", "ads/refresh", "refresh/meta", "ads/rebuild", "ads/resync", "agent/state"):   # owner controls
                    from core.console import controls  # noqa: PLC0415
                    if p == "controls/check":   # read-only connector check through a headless Claude
                        return self._send(200, controls.check(R()))
                    if p == "controls":
                        with lock:
                            return self._send(200, controls.create(R(), b, by))
                    if p in ("ads/refresh", "refresh/meta"):   # read-only Meta pull (mcp + claude CLI), then the sync
                        return self._send(200, controls.refresh(R()))
                    if p == "ads/rebuild":                     # the local rebuild only
                        return self._send(200, controls.refresh(R(), local=True))
                    if p == "ads/resync":                      # "Resync catalog & creatives" (read only)
                        return self._send(200, controls.resync(R()))
                    return self._send(200, controls.set_agent_state(R(), bool(b.get("on")), by))
                if p == "today/live":   # read today's numbers so far from Meta (read only, not stored in the warehouse)
                    from core.console import live_today  # noqa: PLC0415
                    return self._send(200, live_today.refresh(R()))
                if p == "prefs":   # save this person's look and layout (theme, density, rail, cards)
                    from core.console import prefs  # noqa: PLC0415
                    return self._send(200, prefs.save(R(), by, b))
                if p == "brands/switch":
                    return self._send(200, switch(b["brand"]))
                if p == "brands/create":
                    with lock:
                        created = setup.create_brand_from_ui(R().parents[1], b)
                    switched = switch(created["brand"])
                    return self._send(200, {**created, "brands": switched})
                if p == "setup/intake":
                    from core.pack import intake  # noqa: PLC0415
                    out: dict = {}
                    if b.get("infer"):
                        out["inferred"] = intake.infer(R())
                    if isinstance(b.get("answers"), dict) and b["answers"]:
                        out["recorded"] = intake.record(R(), b["answers"], by=by)
                    if b.get("apply"):
                        out["applied"] = intake.apply(R())
                    sec = (b.get("section") or "").strip() or None
                    out["status"] = intake.status(R())
                    out["next"] = intake.next_questions(R(), section=sec)
                    out["answers"] = intake.values(R())
                    return self._send(200, out)
                if p == "costs/sku":
                    return self._send(200, api.edit_sku_cost(R(), b["sku"], float(b["unit_cost"]), by, b.get("from"), b.get("why", "")))
                if p == "costs/assumption":
                    return self._send(200, api.edit_assumption(R(), b["key"], float(b["value"]), by, b.get("from"), b.get("why", "")))
                if p == "costs/post_purchase":
                    return self._send(200, api.edit_post_purchase(R(), b, by))
                if p in ("manager/reject", "manager/mode"):   # Ads Manager: the owner's no, and the permission level
                    from core.console import manager  # noqa: PLC0415
                    if p == "manager/reject":
                        return self._send(200, manager.reject(R(), b, by))
                    return self._send(200, manager.set_mode(R(), str(b.get("mode") or ""), by))
                if p == "actions/decide":
                    r = api.decide(R(), b["ticket_id"], b["decision"], by, b.get("why", ""), b.get("edit"))
                    return self._send(r.get("status", 200), r)
                if p == "settings/control_mode":
                    return self._send(200, api.set_control_mode(R(), b["mode"], by, b.get("why", "")))
                if p == "settings/autonomy":
                    return self._send(200, api.set_autonomy(R(), b["action"], b["mode"], by, b.get("why", "")))
                if p == "settings/channel":
                    return self._send(200, api.set_channel(R(), b["channel"], b.get("email_to"), by))
                if p == "models/set":
                    from core import models  # noqa: PLC0415
                    return self._send(200, models.set_task(R(), str(b.get("task", "")), str(b.get("provider", "")),
                                                           str(b.get("model", "")), str(b.get("connection", "api")), by))
                if p == "models/load":
                    from core import models  # noqa: PLC0415
                    return self._send(200, models.load_models(R(), str(b.get("provider", ""))))
                if p == "channels/test":
                    from core.console import explore  # noqa: PLC0415
                    return self._send(200, explore.channel_test(R(), str(b.get("channel", ""))))
                if p in ("sources/add", "sources/env", "sources/upload", "sources/connectors/refresh"):
                    from core.console import sources  # noqa: PLC0415
                    if p == "sources/add":
                        return self._send(200, sources.add_source(R(), b))
                    if p == "sources/env":
                        return self._send(200, sources.save_env(R(), b))
                    if p == "sources/upload":
                        return self._send(200, sources.upload_file(R(), b))
                    return self._send(200, sources.refresh_connectors(R()))
                if p in ("capi/dry_run", "capi/test_send", "capi/switch", "capi/route"):   # Profit to Meta (capi_screen.py)
                    from core.console import capi_screen  # noqa: PLC0415
                    return self._send(200, capi_screen.post(R(), p, b, by))
                if p == "approvals/test_email":   # Approvals screen: render (sending off) or send one test email
                    from core.console import approvals_screen  # noqa: PLC0415
                    return self._send(200, approvals_screen.post(R(), p, b, by))
                if p in ("lift/design", "lift/test", "lift/factor"):   # Lift screen (inputs/lift_tests.yaml keeps a .bak)
                    from core.engine import incrementality as inc  # noqa: PLC0415
                    if p == "lift/design":   # the test designer with other numbers: saves nothing
                        return self._send(200, inc.lift(R(), b.get("share"), b.get("days"), b.get("holdout"))["design"])
                    if p == "lift/test":
                        return self._send(200, inc.record_test(R(), b, by))
                    return self._send(200, inc.set_factor(R(), b, by))
                if p in ("stock/pull", "stock/propose"):   # Stock screen: read the store's stock; save proposals (dry run)
                    from core.engine import stock  # noqa: PLC0415
                    return self._send(200, stock.pull(R()) if p == "stock/pull" else stock.propose(R()))
                if p in ("pacing/propose", "pacing/playbook"):   # Pacing screen: save proposals (dry run); pick a template
                    from core.engine import pacing, playbooks  # noqa: PLC0415
                    if p == "pacing/propose":
                        return self._send(200, pacing.propose(R()))
                    return self._send(200, playbooks.pick(R(), str(b.get("template", "")), bool(b.get("on", True)), by))
                if p == "inputs/hedge":   # record one hedge in inputs/hedges.yaml (keeps a .bak)
                    from core.engine import input_costs  # noqa: PLC0415
                    return self._send(200, input_costs.record_hedge(R(), b, by))
                if p in ("evals/run", "traces/dry_run", "evals/gate/run", "evals/gate/ack") or (
                        p.startswith("traces/") and p.endswith("/review")):   # Traces screen: evals, dry run, gate, review
                    from core.console import traces_screen  # noqa: PLC0415
                    return self._send(200, traces_screen.post(R(), p, b, by))
                if p.startswith("memory/"):   # confirm, reject, retire, edit, add: the owner's word on a memory
                    from core.console import memory_screen  # noqa: PLC0415
                    return self._send(200, memory_screen.write(R(), p.split("/", 1)[1], b, by))
                if p == "learn/draft":
                    return self._send(200, api.learn_draft(R(), b, by))
                if p.startswith("versions/"):
                    return self._send(200, api.versions_action(R(), p.split("/", 1)[1], b, by))
                if p.startswith("agent/"):
                    from core.console import agent  # noqa: PLC0415
                    act = p.split("/", 1)[1]
                    if act == "say":
                        return self._send(200, agent.say(R(), b.get("text", ""), b.get("kind", "question")))
                    if act == "run":
                        return self._send(200, agent.run_now(R()))
                    if act == "timer":
                        return self._send(200, agent.add_timer(R(), b))
                    if act == "cancel":
                        return self._send(200, agent.cancel(R(), b.get("ref", "")))
                    if act == "memory":
                        return self._send(200, agent.save_instructions(R(), b.get("instructions", ""), by))
                    if act == "send":
                        return self._send(200, agent.set_send(R(), bool(b.get("on")), by))
                    if act == "setup":
                        return self._send(200, agent.setup(R()))
                    if act == "feedback":
                        return self._send(200, agent.feedback(R(), b.get("kind", ""), bool(b.get("useful")), by))
                    if act == "digest":
                        return self._send(200, agent.digest_now(R()))
                if p == "lessons/refresh":
                    from core.console import lessons  # noqa: PLC0415
                    with lock:
                        return self._send(200, lessons.refresh(R()))
                if p == "golden/run":
                    with lock:
                        return self._send(200, api.golden_run(R()))
                if p == "settings/enhancement":
                    return self._send(200, api.set_enhancement(R(), b["name"], bool(b["on"]), by))
                with lock:
                    if p == "sim/run":
                        from core.sim.run import write  # noqa: PLC0415
                        r = sim().run(b["test_from"], b.get("test_to") or None, b.get("money"), b.get("efficiency"),
                                      b.get("scenarios"), b.get("policy_rules"))
                        if b.get("write", True):     # false: a quick read (the Simulator header) that must not replace the owner's last replay
                            write(R(), r)
                        return self._send(200, r)
                    if p == "sim/whatif":
                        from core.sim import agent  # noqa: PLC0415
                        return self._send(200, agent.whatif(sim(), b["rule"], b.get("knobs") or {}, b["test_from"],
                                                            b.get("test_to"), b.get("money")))
                    if p == "bench/run":
                        return self._send(200, api.bench_run(R(), b))
                    if p == "bench/track":
                        return self._send(200, api.bench_track(R(), b, by))
                    if p == "bench/rule":
                        return self._send(200, api.bench_rule(R(), b, by))
                    if p == "goals/test":
                        return self._send(200, api.goals_test(R(), sim(), b))
                    if p == "goals/set":
                        return self._send(200, api.goals_set(R(), sim(), b, by))
                    if p == "curves/plan":
                        from core.sim import curves  # noqa: PLC0415
                        return self._send(200, curves.plan(sim(), float(b.get("budget_change", 0)), b.get("from"), b.get("to"),
                                                           keep=b.get("keep"), pause=b.get("pause")))
                return self._send(404, {"error": "not found"})
            except (ValueError, KeyError, TypeError) as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:  # noqa: BLE001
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

    def preload():   # the desk modules (about 0.5 to 1 s of imports) load now, not when the first desk screen asks
        try:
            from core.console import desk_routes  # noqa: PLC0415
            desk_routes.load()
            from core.engine import coherence  # noqa: PLC0415
            with api.read_scope():   # built now, while the window opens: the first screen (Overall Brand) waits on it
                coherence.cross_desk_summary(R())
            if (R() / "outputs" / "sim_v2").is_dir():   # warm cached vector store in background so #simulator opens instantly
                from core.sim import vector_store  # noqa: PLC0415
                vector_store.build_vector_store(R(), allow_api=False)
        except Exception:  # noqa: BLE001  (the first desk request loads them again and reports the error)
            traceback.print_exc()
    from core.memory.read_scope import SHARED_TTL  # noqa: PLC0415  (already loaded by api)
    SHARED_TTL["coherence_summary"] = 10.0   # the first screen and the header badges share one cross-desk summary
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        threading.Thread(target=preload, name="console-desk-preload", daemon=True).start()
        try:   # today's founder report, built while the page loads (shared with the first screen that asks)
            from core.console import founder_routes  # noqa: PLC0415
            founder_routes.prewarm(R())
        except Exception:  # noqa: BLE001
            pass
    return httpd


def main(argv=None, bundles: speed.Bundles | None = None) -> int:
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(prog="python -m core.console")
    ap.add_argument("brand_folder", nargs="?", help="clients/<brand>; leave out to open the active brand")
    ap.add_argument("--port", type=int, default=8767)
    ap.add_argument("--host", default="127.0.0.1", help="127.0.0.1 (default). Anything else needs personal links, even here")
    a = ap.parse_args(argv)
    folder = a.brand_folder
    if not folder:
        from core.pack.agency import Agency  # noqa: PLC0415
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
