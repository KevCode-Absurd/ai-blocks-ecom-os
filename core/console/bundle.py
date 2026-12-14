"""One CSS and one JS bundle for the console shell (PRD-buyer-desk.md section 6, step 1), plus the small HTTP helpers
serve.py uses for speed (gzip, ETags, the API cache).

    b = Bundles(ui_dir)        # reads index.html; builds on first use
    b.index()                  # index.html rewritten to load /b/<hash>.css and /b/<hash>.js (bytes)
    b.asset("<hash>.js")       # (raw bytes, gzip bytes, content type) or None

The bundles follow index.html: every local <link rel="stylesheet" href> and every local <script defer src>, in the
order the page lists them, so a new screen is one more tag in index.html and nothing here changes. External links
(fonts), inline scripts and scripts without defer stay where they are. Each JS file runs inside its own try/catch: a
runtime error in one screen file is logged with the file's name (console.error, and an ErrorEvent that lib.js's
LOAD_ERRORS records) and the next file still runs. A file that cannot be wrapped safely stays a separate <script defer>
at its place in the order, so defer order is unchanged: a file node says does not compile (a syntax error would stop the
whole bundle), or a file with top-level const/let/class or "use strict" (a try block would change its scope). The same for
CSS with @import. The rewritten page also carries a guard: if the JS bundle fails to download or to parse before the page
is ready, it reloads once with ?nobundle=1 (the original index.html, one file per tag).

The team edits files while the console runs: at most once a second a request checks the mtimes of index.html and every
file it lists, and rebuilds when one changed. The last few builds stay servable, so a page loaded just before a rebuild
still gets its files.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path

LINK = re.compile(r"""<link\b[^>]*>""", re.I)
SCRIPT = re.compile(r"""<script\b([^>]*)>\s*</script>""", re.I)
ATTR = re.compile(r"""([\w-]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s>]+))?""")
CSS_URL = re.compile(r"""url\(\s*(['"]?)([^'")]+)\1\s*\)""", re.I)
TOP_DECL = re.compile(r"""^(?:const|let|class)\s|^(['"])use strict\1""", re.M)
COMPRESSIBLE = ("text/html", "text/css", "text/javascript", "application/json", "image/svg+xml", "text/plain")
KEEP_BUILDS = 4


def _attrs(tag: str) -> dict:
    inner = tag[tag.index(" "):] if " " in tag else ""
    inner = inner.rstrip(">").rstrip("/")
    return {m.group(1).lower(): (m.group(2) or "").strip("'\"") for m in ATTR.finditer(inner)}


def _local(href: str) -> bool:
    return bool(href) and not re.match(r"^(?:[a-z]+:)?//|^data:|^[a-z]+:", href, re.I)


def _path(href: str) -> str:
    """A tag's file under ui/: no query or fragment, no leading ./ or /."""
    p = href.split("#")[0].split("?")[0]
    while p.startswith(("./", "/")):
        p = p[1:] if p.startswith("/") else p[2:]
    return p


def gz(data: bytes, level: int = 6) -> bytes:
    return gzip.compress(data, compresslevel=level, mtime=0)


def accepts_gzip(headers) -> bool:
    ae = (headers.get("Accept-Encoding") or "").lower()
    return any(p.split(";")[0].strip() == "gzip" and "q=0" not in p.replace(" ", "") for p in ae.split(","))


def compressible(ctype: str, n: int) -> bool:
    return n >= 1024 and ctype.split(";")[0].strip() in COMPRESSIBLE


def etag(st) -> str:
    return f'"{st.st_mtime_ns:x}-{st.st_size:x}"'


# ---------------------------------------------------------------- JS syntax check (node, when it is installed)
_NODE_CHECK = r"""
const vm = require("vm"); let buf = "";
process.stdin.on("data", (d) => buf += d).on("end", () => {
  const out = {};
  for (const [name, src] of Object.entries(JSON.parse(buf))) {
    try { new vm.Script(src, { filename: name }); out[name] = null; } catch (e) { out[name] = String(e && e.message || e); }
  }
  process.stdout.write(JSON.stringify(out));
});
"""


class _Syntax:
    """Which JS files compile, by (name, mtime, size); one node process checks the changed files. No node: all pass."""

    def __init__(self):
        self.node = shutil.which("node")
        self.seen: dict[tuple, str | None] = {}

    def errors(self, files: dict[str, tuple[tuple, str]]) -> dict[str, str]:
        todo = {n: src for n, (k, src) in files.items() if (n, k) not in self.seen}
        if todo and self.node:
            try:
                r = subprocess.run([self.node, "-e", _NODE_CHECK], input=json.dumps(todo).encode("utf-8"),
                                   capture_output=True, timeout=20)
                res = json.loads(r.stdout or b"{}") if r.returncode == 0 else {}
            except (OSError, subprocess.SubprocessError, ValueError):
                res = {}
            for n in todo:
                if n in res:
                    self.seen[(n, files[n][0])] = res[n]
        return {n: self.seen.get((n, k)) for n, (k, _) in files.items() if self.seen.get((n, k))}


def _wrap_js(name: str, src: str) -> str:
    n = json.dumps(name)
    return (f"/* ---- {name} ---- */\ntry {{\n{src}\n}} catch (e) {{\n"
            f"  console.error({n} + \" failed to run:\", e);\n"
            f"  try {{ dispatchEvent(new ErrorEvent(\"error\", {{ message: String(e && e.message || e), filename: {n}, error: e }})); }}"
            f" catch (x) {{ /* old browser */ }}\n}}\n")


_CSS_COMMENT = re.compile(r"/\*[\s\S]*?\*/")
_CSS_SPACE = re.compile(r"[ \t]+")
_CSS_PUNCT = re.compile(r"\s*([{};])\s*")
_CSS_NL = re.compile(r"\n+")


def _css(name: str, src: str) -> str:
    base = name.rsplit("/", 1)[0] + "/" if "/" in name else ""

    def fix(m):
        u = m.group(2).strip()
        if not _local(u) or u.startswith("/") or u.startswith("#"):
            return m.group(0)
        return f'url("/{base}{u}")'
    src = re.sub(r"^﻿?@charset\s+[^;]+;", "", src)
    src = CSS_URL.sub(fix, src)
    src = _CSS_COMMENT.sub("", src)
    src = _CSS_SPACE.sub(" ", src)
    src = _CSS_PUNCT.sub(r"\1", src)
    src = _CSS_NL.sub("\n", src).strip()
    return f"/* {name} */\n{src}\n"


GUARD = """<script>
  // Bundle guard (core/console/bundle.py): if the one-file bundle cannot download or parse before the page is ready,
  // reload once with ?nobundle=1, where each file is its own tag and one bad file only breaks its own screen.
  (function () {
    var ready = false;
    document.addEventListener("DOMContentLoaded", function () { ready = true; });
    addEventListener("error", function (e) {
      var t = e.target, src = (t && t.tagName === "SCRIPT" && t.src) || e.filename || "";
      if (ready || src.indexOf("/b/") < 0) return;
      if (!(t && t.tagName === "SCRIPT") && !/syntax/i.test(String(e.message || ""))) return;
      var last = 0; try { last = +sessionStorage.getItem("aib-nobundle") || 0; } catch (x) {}
      if (Date.now() - last < 60000) return;
      try { sessionStorage.setItem("aib-nobundle", String(Date.now())); } catch (x) {}
      location.replace("/?nobundle=1" + location.hash);
    }, true);
  })();
</script>
"""


class Bundles:
    def __init__(self, ui: Path, check_every: float = 1.0, cache_dir: Path | None = None):
        self.ui = Path(ui)
        self.check_every = check_every
        self.cache_dir = Path(cache_dir) if cache_dir else None   # the last build on disk (the desktop app's start)
        self.lock = threading.Lock()
        self.syntax = _Syntax()
        self.assets: OrderedDict[str, tuple[bytes, bytes, str]] = OrderedDict()
        self.stamp: dict | None = None
        self.checked = 0.0
        self.html = b""
        self.html_gz = b""
        self.info: dict = {}

    # -------------------------------------------------------------- freshness
    def _stamp(self, names) -> dict:
        out = {}
        for n in ["index.html", *names]:
            try:
                st = (self.ui / n).stat()
                out[n] = (st.st_mtime_ns, st.st_size)
            except OSError:
                out[n] = None
        return out

    def fresh(self) -> None:
        """Rebuild when index.html or a file it lists changed (checked at most once per check_every seconds)."""
        now = time.monotonic()
        if self.stamp is not None and now - self.checked < self.check_every:
            return
        with self.lock:
            if self.stamp is not None and now - self.checked < self.check_every:
                return
            self.checked = now
            if self.stamp is None and self._load():
                return
            if self.stamp is None or self._stamp([n for n in self.stamp if n != "index.html"]) != self.stamp:
                self._build()
                self._save()

    # -------------------------------------------------------------- the last build on disk
    # A start with no file changed since the last one reads its build back (about 10 ms) instead of rebuilding it
    # (0.3 to 0.4 s: a node syntax check of every script, then gzip), which ran beside the server's slow imports.
    def _load(self) -> bool:
        d = self.cache_dir
        if d is None:
            return False
        t0 = time.perf_counter()
        try:
            meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            stamp = {n: tuple(v) if v is not None else None for n, v in meta["stamp"].items()}
            if meta.get("v") != 2 or self._stamp([n for n in stamp if n != "index.html"]) != stamp:
                return False
            assets = OrderedDict()
            for name, ctype in meta["assets"].items():
                data = (d / name).read_bytes()
                if hashlib.sha256(data).hexdigest()[:16] != name.split(".")[0]:
                    return False
                assets[name] = (data, (d / (name + ".gz")).read_bytes(), ctype)
            html, html_gz = (d / "index.html").read_bytes(), (d / "index.html.gz").read_bytes()
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return False
        self.assets, self.html, self.html_gz, self.stamp = assets, html, html_gz, stamp
        self.info = {**meta.get("info", {}), "ms": round((time.perf_counter() - t0) * 1000), "from_disk": True}
        return True

    def _save(self) -> None:
        d = self.cache_dir
        if d is None or not self.info.get("bundles"):
            return
        try:
            d.mkdir(parents=True, exist_ok=True)
            (d / "meta.json").unlink(missing_ok=True)   # written last: a half-written folder never loads
            live = {n: self.assets[n] for n in self.info["bundles"]}
            for name, (data, data_gz, _ctype) in live.items():
                (d / name).write_bytes(data)
                (d / (name + ".gz")).write_bytes(data_gz)
            (d / "index.html").write_bytes(self.html)
            (d / "index.html.gz").write_bytes(self.html_gz)
            for old in d.iterdir():   # earlier builds' files
                if old.name.split(".gz")[0] not in live and not old.name.startswith(("index.html", "meta.json")):
                    old.unlink(missing_ok=True)
            meta = {"v": 2, "stamp": self.stamp, "assets": {n: v[2] for n, v in live.items()},
                    "info": {k: v for k, v in self.info.items() if k != "ms"}}
            (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        except OSError:
            pass

    # -------------------------------------------------------------- build
    def _build(self) -> None:
        t0 = time.perf_counter()
        page = (self.ui / "index.html").read_text(encoding="utf-8")
        items = []   # (start, end, kind, name) for every local stylesheet link and defer script, in page order
        for m in LINK.finditer(page):
            a = _attrs(m.group(0))
            if a.get("rel", "").lower() == "stylesheet" and _local(a.get("href", "")) and "media" not in a:
                items.append((m.start(), m.end(), "css", _path(a["href"])))
        for m in SCRIPT.finditer(page):
            a = _attrs(m.group(0)[:m.group(0).index(">") + 1])
            if "defer" in a and "async" not in a and a.get("type", "text/javascript") in ("text/javascript", "") \
                    and _local(a.get("src", "")):
                items.append((m.start(), m.end(), "js", _path(a["src"])))
        items.sort()
        names = [i[3] for i in items]
        src: dict[str, str] = {}
        keys: dict[str, tuple] = {}
        for n in names:
            f = (self.ui / n).resolve()
            if self.ui.resolve() not in f.parents or not f.is_file():
                continue   # a missing file stays a plain tag: the browser reports it as before
            st = f.stat()
            keys[n] = (st.st_mtime_ns, st.st_size)
            src[n] = f.read_text(encoding="utf-8-sig")
        js = {i[3] for i in items if i[2] == "js"}
        bad = self.syntax.errors({n: (keys[n], src[n]) for n in src if n in js})
        alone = {}
        for _s, _e, kind, n in items:
            if n not in src:
                alone[n] = "missing"
            elif kind == "js" and n in bad:
                alone[n] = "does not compile: " + bad[n]
            elif kind == "js" and TOP_DECL.search(src[n]):
                alone[n] = "top-level const/let/class or use strict"
            elif kind == "css" and re.search(r"@import\b", src[n]):
                alone[n] = "@import"

        # Segments per kind, in order: runs of bundled files, broken by any file that must stay its own tag.
        out_tags: dict[int, str] = {}   # item index -> replacement html ("" removes the tag)
        built = []
        for kind in ("css", "js"):
            idx = [k for k, it in enumerate(items) if it[2] == kind]
            run: list[int] = []

            def flush(run=run, kind=kind):
                if not run:
                    return
                body = "".join((_css if kind == "css" else _wrap_js)(items[k][3], src[items[k][3]]) for k in run)
                data = body.encode("utf-8")
                h = hashlib.sha256(data).hexdigest()[:16]
                name = f"{h}.{kind}"
                ctype = "text/css" if kind == "css" else "text/javascript"
                if name not in self.assets:
                    self.assets[name] = (data, gz(data, level=9), ctype)
                self.assets.move_to_end(name)
                built.append(name)
                tag = (f'<link rel="stylesheet" href="/b/{name}">' if kind == "css"
                       else f'<script defer src="/b/{name}"></script>')
                out_tags[run[0]] = tag
                for k in run[1:]:
                    out_tags[k] = ""
                run.clear()
            for k in idx:
                if items[k][3] in alone:
                    flush()
                    continue   # keep its own tag untouched
                run.append(k)
            flush()

        # Keep the last few builds' files, so a page loaded just before a rebuild still gets them.
        live = set(built)
        olds = [n for n in self.assets if n not in live]
        for n in olds[:max(0, len(olds) - KEEP_BUILDS * 2)]:
            del self.assets[n]

        parts, pos = [], 0
        for k, (s, e, _kind, _n) in enumerate(items):
            new = out_tags.get(k, page[s:e])
            if new == "":   # a removed tag takes its own line with it
                ls = page.rfind("\n", 0, s) + 1
                if page[ls:s].strip() == "" and page[e:e + 1] == "\n" and ls >= pos:
                    s, e = ls, e + 1
            parts.append(page[pos:s])
            parts.append(new)
            pos = e
        parts.append(page[pos:])
        html = "".join(parts)
        first_js = html.find('<script defer src="/b/')
        if first_js >= 0:
            html = html[:first_js] + GUARD + html[first_js:]
        self.html = html.encode("utf-8")
        self.html_gz = gz(self.html, level=9)
        self.stamp = {"index.html": self._stamp([])["index.html"], **{n: keys.get(n) for n in names}}
        self.info = {"files": len(names), "bundles": built, "alone": alone, "bundled": len(names) - len(alone),
                     "bytes": sum(len(self.assets[b][0]) for b in built),
                     "gzip_bytes": sum(len(self.assets[b][1]) for b in built),
                     "ms": round((time.perf_counter() - t0) * 1000)}
        if alone:
            print(f"  bundle: kept as separate files: {alone}")

    # -------------------------------------------------------------- serving
    def index(self, gzip_ok: bool = False) -> bytes:
        return self.page()[1 if gzip_ok else 0]

    def page(self) -> tuple[bytes, bytes]:
        """(html, gzipped html) of the same build."""
        self.fresh()
        with self.lock:
            return self.html, self.html_gz

    def asset(self, name: str):
        self.fresh()
        with self.lock:
            return self.assets.get(name)


# ---------------------------------------------------------------- API cache
_GLOBAL_GEN = 0


def invalidate_all_caches() -> None:
    """Bump the global data generation and flush every in-memory screen/module cache (zero cross-brand leakage)."""
    global _GLOBAL_GEN
    _GLOBAL_GEN += 1
    import importlib
    for mod_name, attr in (
        ("core.console.founder_routes", "clear_cache"),
        ("core.console.insights", "clear_cache"),
        ("core.console.os_hub_routes", "clear_cache"),
        ("core.engine.coherence", "clear_summary_memo"),
    ):
        try:
            mod = importlib.import_module(mod_name)
            fn = getattr(mod, attr, None)
            if callable(fn):
                fn()
        except Exception:
            pass
    for mod_name, dict_name in (
        ("core.console.api", "_BENCH_CACHE"),
        ("core.console.goal_prefs", "_defaults_cache"),
        ("core.console.manager", "_cache"),
        ("core.console.launch", "_cache"),
        ("core.console.live_today", "_SNAP_CACHE"),
        ("core.console.copilot", "_DIGEST_CACHE"),
        ("core.console.copilot", "_EXPERIMENT_HUB_CACHE"),
        ("core.console.value_rules_routes", "_SCREEN_CACHE"),
        ("core.console.playbooks", "_LP_STATS_CACHE"),
        ("core.console.playbooks", "_STATS_CACHE"),
        ("core.console.sync_desk", "_FRESHNESS_CACHE"),
        ("core.engine.ad_analytics", "_CACHE"),
        ("core.engine.brand_brain", "_CACHE"),
    ):
        try:
            mod = importlib.import_module(mod_name)
            obj = getattr(mod, dict_name, None)
            if hasattr(obj, "clear"):
                obj.clear()
        except Exception:
            pass


def _nbytes(body) -> int:
    if isinstance(body, (bytes, bytearray, str)):
        return len(body)
    if isinstance(body, (tuple, list)):
        return sum(_nbytes(b) for b in body)
    return 0 if body is None else 64


class ApiCache:
    """Pure read GET answers in memory, keyed by the request and a version of the brand's data (see serve.py).
    At most `size` answers and `max_bytes` bytes; an answer for a data version that has moved on is not kept."""

    def __init__(self, size: int = 200, sig_every: float = 1.0, max_bytes: int = 64 * 1024 * 1024):
        self.size = size
        self.max_bytes = max_bytes
        self.nbytes = 0
        self._bytes: dict[tuple, int] = {}
        self.sig_every = sig_every
        self.lock = threading.Lock()
        self.data: OrderedDict[tuple, tuple[float, object]] = OrderedDict()
        self.gen = 0
        self._sig: dict[str, tuple[float, int, tuple]] = {}
        self.hits = self.misses = 0

    @staticmethod
    def _scan(d: Path, deep: bool = False, dirs: bool = True, skip=("access_log.jsonl",)) -> list:
        out = []
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.name in skip or e.name.endswith((".log", ".bak", ".tmp", ".lock", ".db", "-journal", ".db-wal", "-shm")):
                        continue
                    if not dirs and e.is_dir():   # e.g. the brand's memory/ folder: its sqlite files come and go
                        continue
                    st = e.stat()
                    out.append((e.name, st.st_mtime_ns, st.st_size))
                    if deep and e.is_dir():
                        out.extend((e.name + "/" + n, m, s) for n, m, s in ApiCache._scan(Path(e.path), True, dirs, skip))
        except OSError:
            pass
        return out

    def signature(self, root: Path) -> tuple:
        """The brand's data version: the warehouse files, the brand's own top-level files and inputs, the action ledger
        (outputs/act) and console state (outputs/console), and the desk's outputs. Recomputed at most once a second."""
        k = str(root)
        now = time.monotonic()
        ggen = _GLOBAL_GEN
        hit = self._sig.get(k)
        if hit and hit[1] == ggen and now - hit[0] < self.sig_every:
            return hit[2]
        root = Path(root)
        sig = (tuple(self._scan(root, dirs=False)), tuple(self._scan(root / "inputs", True)),
               tuple(self._scan(root / "setup")),
               tuple(self._scan(root / "outputs" / "act")), tuple(self._scan(root / "outputs" / "console")),
               tuple(self._scan(root / "outputs" / "desk", True)), tuple(self._scan(root / "outputs" / "live")),
               time.strftime("%Y-%m-%d"), ggen)
        sig = (hashlib.sha1(repr(sig).encode()).hexdigest(),)
        self._sig[k] = (now, ggen, sig)
        return sig

    def get(self, key: tuple, ttl: float | None = None):
        with self.lock:
            v = self.data.get(key)
            if v is None or (ttl is not None and time.monotonic() - v[0] > ttl):
                self.misses += 1
                return None
            self.data.move_to_end(key)
            self.hits += 1
            return v[1]

    def _drop(self, key: tuple) -> None:
        self.data.pop(key, None)
        self.nbytes -= self._bytes.pop(key, 0)

    def put(self, key: tuple, body, gen: int) -> None:
        n = _nbytes(body)
        with self.lock:
            if gen != self.gen:   # a write happened while this answer was being worked out
                return
            if n > self.max_bytes:
                return
            cur = self._sig.get(key[0]) if isinstance(key, tuple) and len(key) > 1 else None
            if cur is not None:   # serve.py keys are (brand, ..., data signature)
                if key[-1] != cur[2]:   # the brand's data changed while this was worked out: no request asks for it now
                    return
                for k in [k for k in self.data if len(k) > 1 and k[0] == key[0] and k[-1] != key[-1]]:
                    self._drop(k)
            self._drop(key)
            self.data[key] = (time.monotonic(), body)
            self._bytes[key] = n
            self.nbytes += n
            while self.data and (len(self.data) > self.size or self.nbytes > self.max_bytes):
                self._drop(next(iter(self.data)))

    def clear(self) -> None:
        with self.lock:
            self.gen += 1
            self.data.clear()
            self._bytes.clear()
            self.nbytes = 0
            self._sig.clear()
