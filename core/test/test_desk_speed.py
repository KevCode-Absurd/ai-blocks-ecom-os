"""Console speed (PRD-buyer-desk.md section 6; core/console/bundle.py and serve.py), on tmp brands and tmp UI folders.

Bundles follow index.html's tags in order, rebuild when a file changes, keep a broken file out of the bundle, and a
runtime error in one wrapped file does not stop the next. HTTP/1.1 keep-alive with Content-Length everywhere, HEAD,
gzip, immutable bundles, ?nobundle=1, ETag/304, and the API cache (hit, miss, POST clears it, data change, scrub per
person, errors never cached). Never touches a real brand."""

from __future__ import annotations

import gzip
import http.client
import json
import os
import shutil
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from core.console import api
from core.console import bundle as speed

NODE = shutil.which("node")


def _ui(tmp_path: Path, files: dict[str, str], extra_tags: str = "") -> Path:
    ui = tmp_path / "ui"
    (ui / "screens").mkdir(parents=True)
    tags = []
    for n, src in files.items():
        (ui / n).write_text(src, encoding="utf-8")
        if n.endswith(".css"):
            tags.append(f'<link rel="stylesheet" href="{n}">')
        else:
            tags.append(f'<script defer src="{n}"></script>')
    (ui / "index.html").write_text(
        "<!doctype html>\n<html><head>\n<script>var inline = 1;</script>\n"
        '<link rel="stylesheet" href="https://fonts.example/x.css">\n' + "\n".join(tags) + extra_tags +
        "\n</head><body><div id=view></div></body></html>\n", encoding="utf-8")
    return ui


# ------------------------------------------------------------------ the bundler
def test_bundle_follows_index_order_and_rewrites_the_page(tmp_path):
    ui = _ui(tmp_path, {"app.css": "a{color:red}", "screens/x.css": ".x{background:url(img/p.svg)}",
                        "lib.js": "(()=>{window.ORDER=['lib'];})();", "kit.js": "(()=>{ORDER.push('kit');})();",
                        "screens/one.js": "(()=>{ORDER.push('one');})();"})
    b = speed.Bundles(ui)
    html = b.index().decode()
    assert len(b.info["bundles"]) == 2 and not b.info["alone"]
    css, js = b.info["bundles"]
    assert f'<link rel="stylesheet" href="/b/{css}">' in html and f'<script defer src="/b/{js}"></script>' in html
    assert "app.css" not in html and "lib.js" not in html and "screens/one.js" not in html
    assert "var inline = 1" in html and "https://fonts.example/x.css" in html   # inline scripts and external links stay
    assert html.index("Bundle guard") < html.index(f"/b/{js}")
    raw, gz, ctype = b.asset(js)
    text = raw.decode()
    assert ctype == "text/javascript" and gzip.decompress(gz) == raw
    assert text.index("lib.js") < text.index("kit.js") < text.index("screens/one.js")
    css_text = b.asset(css)[0].decode()
    assert css_text.index("app.css") < css_text.index("screens/x.css")
    assert 'url("/screens/img/p.svg")' in css_text   # relative urls still point at the file's own folder


def test_bundle_build_is_read_back_from_disk_until_a_file_changes(tmp_path):
    """The desktop app's start: the last build comes back from disk; a changed or damaged file means a fresh build."""
    ui = _ui(tmp_path, {"app.css": "a{color:red}", "lib.js": "(()=>{window.A=1;})();"})
    cache = tmp_path / "cache"
    first = speed.Bundles(ui, cache_dir=cache)
    html = first.index()
    assert not first.info.get("from_disk") and (cache / "meta.json").is_file()

    again = speed.Bundles(ui, cache_dir=cache)
    assert again.index() == html and again.info.get("from_disk") is True
    assert again.info["bundles"] == first.info["bundles"]
    for name in first.info["bundles"]:
        assert again.asset(name) == first.asset(name)

    time.sleep(0.02)
    (ui / "lib.js").write_text("(()=>{window.A=2;})();", encoding="utf-8")
    changed = speed.Bundles(ui, cache_dir=cache)
    assert changed.index() != html and not changed.info.get("from_disk")
    assert "window.A=2" in changed.asset(changed.info["bundles"][-1])[0].decode()
    back = speed.Bundles(ui, cache_dir=cache)
    assert back.index() == changed.index() and back.info.get("from_disk") is True

    js = changed.info["bundles"][-1]
    (cache / js).write_bytes(b"tampered")   # a damaged copy is never served
    fixed = speed.Bundles(ui, cache_dir=cache)
    assert fixed.index() == changed.index() and not fixed.info.get("from_disk")
    assert fixed.asset(js)[0] == changed.asset(js)[0]


def test_bundle_rebuilds_when_a_file_changes(tmp_path):
    ui = _ui(tmp_path, {"lib.js": "(()=>{window.A=1;})();"})
    b = speed.Bundles(ui, check_every=0)
    first = b.info if b.index() else None
    old = list(first["bundles"])
    time.sleep(0.02)
    (ui / "lib.js").write_text("(()=>{window.A=2;})();", encoding="utf-8")
    html = b.index().decode()
    assert b.info["bundles"] != old and f"/b/{b.info['bundles'][-1]}" in html
    assert b.asset(old[-1]) is not None   # a page loaded just before the rebuild still gets its file
    (ui / "screens" / "two.js").write_text("(()=>{})();", encoding="utf-8")   # a new tag in index.html is picked up
    (ui / "index.html").write_text((ui / "index.html").read_text().replace(
        "</head>", '<script defer src="screens/two.js"></script>\n</head>'), encoding="utf-8")
    b.index()
    assert b.info["files"] == 2 and "screens/two.js" in b.asset(b.info["bundles"][-1])[0].decode()


def test_unsafe_files_stay_separate_tags_in_order(tmp_path):
    ui = _ui(tmp_path, {"lib.js": "(()=>{})();", "screens/glob.js": "const SHARED = 1;\n",
                        "screens/after.js": "(()=>{})();", "screens/imp.css": "@import url(x.css);"})
    b = speed.Bundles(ui)
    html = b.index().decode()
    assert set(b.info["alone"]) == {"screens/glob.js", "screens/imp.css"}
    assert len(b.info["bundles"]) == 2   # no CSS bundle (its one file stays alone), two JS runs
    i_lib, i_glob, i_after = (html.index(f"/b/{b.info['bundles'][0]}"), html.index('src="screens/glob.js"'),
                              html.index(f"/b/{b.info['bundles'][1]}"))
    assert i_lib < i_glob < i_after   # bundle, the separate file, the next bundle: defer order unchanged


def test_syntax_error_file_is_left_out_of_the_bundle(tmp_path):
    ui = _ui(tmp_path, {"lib.js": "(()=>{})();", "screens/bad.js": "(()=>{ let x = {; })();", "screens/ok.js": "(()=>{})();"})
    b = speed.Bundles(ui)
    html = b.index().decode()
    assert "does not compile" in b.info["alone"]["screens/bad.js"]
    assert '<script defer src="screens/bad.js"></script>' in html and len(b.info["bundles"]) == 2


def test_runtime_error_in_one_file_does_not_stop_the_next(tmp_path):
    ui = _ui(tmp_path, {"lib.js": "(()=>{ globalThis.RAN = ['lib']; addEventListener('error', (e) => RAN.push('err:' + e.filename)); })();",
                        "screens/boom.js": "(()=>{ throw new Error('boom'); })();",
                        "screens/next.js": "(()=>{ RAN.push('next'); })();"})
    b = speed.Bundles(ui)
    b.index()
    js = b.asset(b.info["bundles"][-1])[0].decode()
    shim = ("const T = new EventTarget(); globalThis.addEventListener = T.addEventListener.bind(T);"
            "globalThis.dispatchEvent = T.dispatchEvent.bind(T); globalThis.console.error = () => {};"
            "globalThis.ErrorEvent = class extends Event { constructor(t, o) { super(t); Object.assign(this, o); } };\n")
    out = subprocess.run([NODE, "-e", shim + js + "\nprocess.stdout.write(JSON.stringify(RAN));"],
                         capture_output=True, timeout=30, text=True)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == ["lib", "err:screens/boom.js", "next"]


def test_api_cache_lru_and_generation():
    c = speed.ApiCache(size=2)
    c.put(("a",), b"1", c.gen)
    c.put(("b",), b"2", c.gen)
    assert c.get(("a",)) == b"1"
    c.put(("c",), b"3", c.gen)   # b is the least recently used
    assert c.get(("b",)) is None and c.get(("a",)) == b"1" and c.get(("c",)) == b"3"
    gen = c.gen
    c.clear()
    c.put(("d",), b"4", gen)    # worked out before a write: not kept
    assert c.get(("d",)) is None
    assert c.get(("a",)) is None


# ------------------------------------------------------------------ the server
@pytest.fixture
def brand(tmp_path, monkeypatch):
    return make_brand(tmp_path, monkeypatch)


def make_brand(tmp_path, monkeypatch):
    """A tiny brand folder with the console's data calls stubbed (shared with other server tests)."""
    monkeypatch.setattr("core.knowledge.embed.api_key", lambda *a, **k: None)
    root = tmp_path / "clients" / "brand-x"
    (root / "memory").mkdir(parents=True)
    CALLS["today"] = 0

    def today(r, a=None, b=None):
        CALLS["today"] += 1
        return {"rows": [{"date": "2026-11-01", "spend": 100.0, "gross_profit": 40.0}] * 60, "n": CALLS["today"]}

    def actions(r):
        raise ValueError("bad actions")
    monkeypatch.setattr(api, "today", today)
    monkeypatch.setattr(api, "brand", lambda r: {"id": "brand-x", "name": "X"})
    monkeypatch.setattr(api, "actions", actions)
    return root


CALLS = {"today": 0}


def _server(root, monkeypatch):
    from core.console import serve as sv
    got = {}

    class Srv(ThreadingHTTPServer):
        def __init__(self, addr, handler):
            super().__init__(("127.0.0.1", 0), handler)
            got["srv"], got["H"] = self, handler

        def serve_forever(self, *a, **k):
            threading.Thread(target=super().serve_forever, daemon=True).start()

    monkeypatch.setattr(sv, "ThreadingHTTPServer", Srv)
    sv.serve(root, 0)
    monkeypatch.setattr(got["H"], "_do_post", lambda self: self._send(200, {"ok": True}))
    return got["srv"]


def _get(c, path, headers=None, method="GET"):
    c.request(method, path, headers=headers or {})
    r = c.getresponse()
    return r, r.read()


def test_keep_alive_gzip_head_and_bundles(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
        r, body = _get(c, "/", {"Accept-Encoding": "gzip"})
        assert r.version == 11 and r.status == 200 and r.getheader("Content-Encoding") == "gzip"
        assert r.getheader("Cache-Control") == "no-store" and int(r.getheader("Content-Length")) == len(body)
        html = gzip.decompress(body).decode()
        js = html.split('<script defer src="/b/')[1].split('"')[0]
        r, body = _get(c, "/b/" + js, {"Accept-Encoding": "gzip"})   # same connection: keep-alive
        assert r.status == 200 and r.getheader("Cache-Control") == "private, max-age=31536000, immutable"
        assert b"lib.js" in gzip.decompress(body)
        r, body = _get(c, "/b/" + js)                                 # no gzip asked: plain bytes
        assert r.getheader("Content-Encoding") is None and body.startswith(b"/* ---- lib.js")
        r, body = _get(c, "/b/" + js, method="HEAD")
        assert r.status == 200 and body == b"" and int(r.getheader("Content-Length")) > 1000
        r, body = _get(c, "/b/0000000000000000.js")
        assert r.status == 404 and int(r.getheader("Content-Length")) == len(body)
        r, body = _get(c, "/?nobundle=1")
        assert b'<script defer src="lib.js"></script>' in body and b"/b/" not in body
        r, body = _get(c, "/kit.css")                                 # outside the bundle: ETag, then 304
        tag = r.getheader("ETag")
        assert r.status == 200 and tag and r.getheader("Cache-Control") == "no-cache"
        r, body = _get(c, "/kit.css", {"If-None-Match": tag})
        assert r.status == 304 and body == b""
        r, body = _get(c, "/nope/../../serve.py")
        assert r.status == 404
        c.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_cache_hit_miss_clear_and_errors(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
        q = "/api/today?from=2026-11-01&to=2026-11-07"
        r, b1 = _get(c, q, {"Accept-Encoding": "gzip"})
        assert r.getheader("X-Cache") == "miss" and r.getheader("Content-Encoding") == "gzip"
        assert "app;dur=" in r.getheader("Server-Timing")
        r, b2 = _get(c, q, {"Accept-Encoding": "gzip"})
        assert r.getheader("X-Cache") == "hit" and gzip.decompress(b2) == gzip.decompress(b1)
        assert CALLS["today"] == 1
        r, _ = _get(c, q.replace("11-07", "11-08"))              # another query: its own entry
        assert r.getheader("X-Cache") == "miss" and CALLS["today"] == 2
        c.request("POST", "/api/prefs", body=b"{}", headers={"Content-Type": "application/json"})
        c.getresponse().read()
        r, _ = _get(c, q)                                           # prefs is not a data write
        assert r.getheader("X-Cache") == "hit"
        c.request("POST", "/api/actions/decide", body=b"{}", headers={"Content-Type": "application/json"})
        c.getresponse().read()
        r, b3 = _get(c, q)                                          # any other POST: start afresh
        assert r.getheader("X-Cache") == "miss" and json.loads(b3)["n"] == 3
        time.sleep(1.1)                                             # the data version moves: miss
        (brand / "warehouse.duckdb").write_bytes(b"x")
        r, _ = _get(c, q)
        assert r.getheader("X-Cache") == "miss" and CALLS["today"] == 4
        r, b = _get(c, "/api/actions")                              # errors are never cached
        assert r.status == 400 and r.getheader("X-Cache") == "miss"
        r, _ = _get(c, "/api/actions")
        assert r.status == 400 and r.getheader("X-Cache") == "miss"
        r, _ = _get(c, "/api/me")                                   # not cacheable: no header
        assert r.getheader("X-Cache") is None
        c.close()
    finally:
        srv.shutdown()
        srv.server_close()



def test_same_read_in_flight_is_worked_out_once(brand, monkeypatch):
    """Two identical reads at once (the app's warm-up and the page, a hover prefetch and the click): the second waits
    for the first's answer instead of working it out again."""
    from core.console import api
    gate, started = threading.Event(), threading.Event()

    def slow_today(r, a=None, b=None):
        CALLS["today"] += 1
        started.set()
        gate.wait(10)
        return {"rows": [], "n": CALLS["today"]}
    monkeypatch.setattr(api, "today", slow_today)
    srv = _server(brand, monkeypatch)
    try:
        port, q, out = srv.server_address[1], "/api/today?from=2026-11-01&to=2026-11-02", {}

        def ask(name):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
            r, body = _get(c, q)
            out[name] = (r.getheader("X-Cache"), json.loads(body)["n"])
            c.close()
        a = threading.Thread(target=ask, args=("a",)); a.start()
        assert started.wait(10)
        b = threading.Thread(target=ask, args=("b",)); b.start()
        time.sleep(0.3)                                             # b is waiting on a's answer
        gate.set(); a.join(10); b.join(10)
        assert CALLS["today"] == 1 and out["a"] == ("miss", 1) and out["b"] == ("shared", 1)
    finally:
        srv.shutdown()
        srv.server_close()

def test_cache_keeps_scrub_per_person(brand, monkeypatch):
    """The cache holds the answer before scrub; a person who may not see money still gets it scrubbed."""
    srv = _server(brand, monkeypatch)
    from core.console import access
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
        q = "/api/today?from=2026-11-01&to=2026-11-07"
        _get(c, q)
        monkeypatch.setattr(access, "sees_money", lambda *a, **k: False)
        r, body = _get(c, q)
        d = json.loads(body)
        assert d.get("money_hidden") is True and "gross_profit" not in d["rows"][0]
        monkeypatch.setattr(access, "sees_money", lambda *a, **k: True)
        r, body = _get(c, q)
        assert r.getheader("X-Cache") == "hit" and "gross_profit" in json.loads(body)["rows"][0]
        c.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_real_index_bundles_every_listed_file():
    """The console's own index.html: every local stylesheet and defer script lands in a bundle or stays its own tag."""
    ui = Path(speed.__file__).with_name("ui")
    b = speed.Bundles(ui)
    html = b.index().decode()
    assert b.info["files"] >= 40 and html.count('src="/b/') >= 1 and html.count('href="/b/') >= 1
    assert b.info["bundled"] + len(b.info["alone"]) == b.info["files"]
    assert os.environ.get("CI") or b.info["gzip_bytes"] < b.info["bytes"] / 2


def test_pwa_files_and_sign_in(brand, monkeypatch):
    """The installable app: the manifest, the service worker and the icons, with the right types and headers. The
    manifest and icons answer before sign-in (a phone reads them first); the page and the service worker do not."""
    ui = Path(speed.__file__).with_name("ui")
    assert (ui / "manifest.webmanifest").is_file() and (ui / "sw.js").is_file()
    srv = _server(brand, monkeypatch)
    from core.console import access
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
        r, body = _get(c, "/manifest.webmanifest")
        assert r.status == 200 and r.getheader("Content-Type").startswith("application/manifest+json")
        icons = [i["src"] for i in json.loads(body)["icons"]]
        r, body = _get(c, "/sw.js")
        assert r.status == 200 and r.getheader("Content-Type").startswith("application/javascript")
        assert r.getheader("Cache-Control") == "no-cache" and r.getheader("Service-Worker-Allowed") == "/"
        for src in icons:
            r, body = _get(c, src)
            assert r.status == 200 and r.getheader("Content-Type") == "image/png" and body[:4] == b"\x89PNG"
        monkeypatch.setattr(access, "password_info", lambda *a, **k: {"set": True})
        monkeypatch.setattr(access, "identify", lambda *a, **k: {"email": None, "role": None, "via": "", "bad_key": False})
        r, _ = _get(c, "/")
        assert r.status == 302 and r.getheader("Location") == "/login"
        r, _ = _get(c, "/sw.js")
        assert r.status == 302
        r, _ = _get(c, "/manifest.webmanifest")
        assert r.status == 200
        r, body = _get(c, icons[0])
        assert r.status == 200 and body[:4] == b"\x89PNG"
        c.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_read_scope_opens_the_warehouse_once_and_lets_go(tmp_path):
    """Inside one GET every read gets its own connection to an already open database; after it, the file is free."""
    import duckdb
    db = tmp_path / "warehouse.duckdb"
    con = duckdb.connect(str(db))
    con.execute("CREATE TABLE t AS SELECT 1 AS x UNION ALL SELECT 2")
    con.close()
    with api.read_scope():
        a = api._ro(tmp_path)
        b = api._ro(tmp_path)
        pending = a.execute("SELECT x FROM t ORDER BY x")
        assert b.execute("SELECT count(*) FROM t").fetchone()[0] == 2   # b's query leaves a's result alone
        assert pending.fetchall() == [(1,), (2,)]
        a.close()
        assert b.execute("SELECT max(x) FROM t").fetchone()[0] == 2     # one caller closing does not close the others
        b.close()
        with api.read_scope():   # nested: the outer scope still owns the anchor
            api._ro(tmp_path).close()
        assert api._REQ.anchors
        w = api._rw(tmp_path)
        w.execute("INSERT INTO t VALUES (3)")
        w.close()
    assert api._REQ.anchors is None
    w = duckdb.connect(str(db))      # the scope has ended: the file opens for writing
    assert w.execute("SELECT count(*) FROM t").fetchone()[0] == 3
    w.close()
