"""The desktop app's rules without a window (core/desktop): port, single copy, brand order, links, window place,
version, icon, shortcut, the exe's start-up shim, the build's file rules, and the server starting and stopping.
The end-to-end run (a real window) is skipped unless AIB_DESKTOP_E2E=1 and AIB_DESKTOP_E2E_BRAND name a brand folder."""

from __future__ import annotations

import http.client
import json
import os
import socket
import struct
import sys
import threading
import time
from pathlib import Path

import pytest

from core.desktop import entry, state
from core.desktop.icon import write_ico


def _brand(root: Path, name: str = "brand-x", label: str | None = None) -> Path:
    b = root / "clients" / name
    (b / "memory").mkdir(parents=True)
    (b / "workspace.yaml").write_text(f"brand: {name}\nagent: d2c-meta-media-buyer\n", encoding="utf-8")
    if label:
        (b / "brand_brain.json").write_text(json.dumps({"identity": {"name": label}}), encoding="utf-8")
    return b


# ------------------------------------------------------------------ port

def test_choose_port_keeps_the_last_free_port_else_any_free_one():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    free = s.getsockname()[1]
    s.close()
    assert state.choose_port(free) == free
    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    busy.listen(1)
    try:
        taken = busy.getsockname()[1]
        assert not state.port_free(taken)
        got = state.choose_port(taken)
        assert got != taken and 1024 < got < 65536
    finally:
        busy.close()
    assert state.choose_port(8767) != 8767          # never the console's own default
    assert state.choose_port(80) != 80              # never a privileged port
    assert state.choose_port(None) > 1024


# ------------------------------------------------------------------ one copy only

def test_single_instance_lock_focus_quit_and_release(tmp_path):
    first, second = state.Instance(tmp_path), state.Instance(tmp_path)
    assert first.acquire()
    assert not second.acquire()                      # the lock is held: a second copy must hand over
    calls = []
    first.listen(lambda: calls.append("focus"), lambda: calls.append("quit"), console_port=5555)
    info = state.Instance.read(tmp_path)
    assert info["pid"] == os.getpid() and info["console_port"] == 5555 and len(info["token"]) == 32
    assert state.Instance.send(tmp_path, "focus")
    assert state.Instance.send(tmp_path, "quit")
    assert calls == ["focus", "quit"]
    # a caller without the token is refused
    with socket.create_connection(("127.0.0.1", info["channel"]), timeout=2) as c:
        c.sendall(b"focus 0000\n")
        assert c.recv(16).strip() == b"no"
    assert calls == ["focus", "quit"]
    assert not state.Instance.send(tmp_path, "jump")
    first.release()
    assert not (tmp_path / "instance.json").exists()
    assert not state.Instance.send(tmp_path, "focus")   # nobody listens any more
    assert second.acquire()                              # the next copy may start
    second.release()


# ------------------------------------------------------------------ brand

def test_brand_choice_order(tmp_path):
    repo = tmp_path
    a, b = _brand(repo, "brand-a"), _brand(repo, "brand-b")
    other = _brand(tmp_path / "elsewhere", "brand-z")
    # 1. what was asked for: a folder, or a brand id under clients/
    assert state.choose_brand(str(other), {}, repo) == (other.resolve(), "asked for")
    assert state.choose_brand("brand-b", {}, repo) == (b.resolve(), "asked for")
    with pytest.raises(ValueError):
        state.choose_brand("brand-missing", {}, repo)
    # 2. the last one used, when it is still a brand folder
    assert state.choose_brand(None, {"brand": str(other)}, repo) == (other.resolve(), "last used")
    # 3. else the console's active brand (agency/active_brand), else the first brand in agency/brands.yaml
    (repo / "agency").mkdir()
    (repo / "agency" / "brands.yaml").write_text("brands:\n- id: brand-a\n- id: brand-b\n", encoding="utf-8")
    gone = {"brand": str(tmp_path / "deleted-brand")}
    assert state.choose_brand(None, gone, repo) == (a.resolve(), "active brand")
    (repo / "agency" / "active_brand").write_text("brand-b\n", encoding="utf-8")
    assert state.choose_brand(None, gone, repo) == (b.resolve(), "active brand")
    # 4. nothing: the first-run page asks for a folder
    assert state.choose_brand(None, {}, tmp_path / "empty") == (None, "none yet")


def test_brand_label_and_title(tmp_path):
    assert state.brand_label(_brand(tmp_path, "brand-q", label="Lumen Skin")) == "Lumen Skin"
    plain = _brand(tmp_path, "brand-r")
    assert state.brand_label(plain) == "brand-r"
    assert state.title(plain) == "AI Blocks D2C OS \u00b7 brand-r"
    assert state.title(None).endswith("choose a brand")


def test_settings_round_trip(tmp_path):
    assert state.load_settings(tmp_path) == {}
    state.save_settings(tmp_path / "home", {"brand": "x", "window": {"width": 1000}})
    assert state.load_settings(tmp_path / "home") == {"brand": "x", "window": {"width": 1000}}
    (tmp_path / "home" / "settings.json").write_text("not json", encoding="utf-8")
    assert state.load_settings(tmp_path / "home") == {}


def test_app_home_override(monkeypatch, tmp_path):
    monkeypatch.setenv("AIB_DESKTOP_HOME", str(tmp_path))
    assert state.app_home() == tmp_path
    monkeypatch.delenv("AIB_DESKTOP_HOME")
    assert "D2C-OS" in str(state.app_home()) or "D2C OS" in str(state.app_home()) or "d2c-os" in str(state.app_home())


# ------------------------------------------------------------------ links

@pytest.mark.parametrize(("url", "external"), [
    ("https://www.facebook.com/adsmanager", True),
    ("http://127.0.0.1:9999/", True),                 # another port is another site
    ("http://localhost:61234/x", True),               # another host name too
    ("mailto:owner@example.com", True),
    ("http://127.0.0.1:61234/guide#tiles", False),
    ("/api/data/csv?name=x", False),
    ("#actions", False),
    ("blob:http://127.0.0.1:61234/abc", False),
    ("data:text/plain,hi", False),
    ("javascript:void(0)", False),
    ("", False),
])
def test_external_link_rule(url, external):
    assert state.is_external(url, "http://127.0.0.1:61234") is external


def test_own_pages():
    assert state.is_own("http://127.0.0.1:61234/guide", "http://127.0.0.1:61234")
    assert not state.is_own("/guide", "http://127.0.0.1:61234")      # only full addresses the window reports
    assert not state.is_own("https://example.com", "http://127.0.0.1:61234")


# ------------------------------------------------------------------ window place

def test_window_place_saved_clamped_or_centred():
    screens = [(0, 0, 1920, 1080)]
    assert state.window_place(None, screens) == {"width": 1440, "height": 900, "x": None, "y": None, "maximized": False}
    p = state.window_place({"width": 1200, "height": 700, "x": 100, "y": 50, "maximized": True}, screens)
    assert p == {"width": 1200, "height": 700, "x": 100, "y": 50, "maximized": True}
    off = state.window_place({"width": 1200, "height": 700, "x": 2500, "y": 50}, screens)   # its monitor is gone
    assert off["x"] is None and off["y"] is None
    tiny = state.window_place({"width": 10, "height": 10, "x": 0, "y": 0}, screens)
    assert (tiny["width"], tiny["height"]) == state.MIN_SIZE
    huge = state.window_place({"width": 9000, "height": 9000}, screens)
    assert (huge["width"], huge["height"]) == (1920, 1080)
    two = [(0, 0, 1920, 1080), (-1280, 0, 1280, 1024)]
    assert state.window_place({"width": 1000, "height": 700, "x": -1200, "y": 100}, two)["x"] == -1200
    assert state.window_place({"width": "bad", "x": "1"}, screens)["width"] == 1440


# ------------------------------------------------------------------ version and icon

def test_app_version_from_installed_packs_else_agent_yaml(tmp_path):
    assert state.app_version(tmp_path) == "0.0.0"
    ag = tmp_path / "agents" / "d2c-meta-media-buyer"
    ag.mkdir(parents=True)
    (ag / "agent.yaml").write_text("id: x\nversion: 0.4.2\n", encoding="utf-8")
    assert state.app_version(tmp_path) == "0.4.2"
    for v in ("1.2.0", "1.10.0", "1.9.3", "notes"):
        (tmp_path / "pack_versions" / "d2c-meta-media-buyer" / v).mkdir(parents=True)
    assert state.app_version(tmp_path) == "1.10.0"


def test_icon_is_a_valid_ico_with_png_images(tmp_path):
    p = write_ico(tmp_path / "app.ico")
    data = p.read_bytes()
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind, count) == (0, 1, 7)
    for i in range(count):
        w, h, _c, _r, planes, bpp, size, off = struct.unpack("<BBBBHHII", data[6 + 16 * i:22 + 16 * i])
        assert planes == 1 and bpp == 32 and data[off:off + 8] == b"\x89PNG\r\n\x1a\n" and off + size <= len(data)


# ------------------------------------------------------------------ shortcut

def test_start_menu_shortcut_only_when_asked_and_values_through_env(tmp_path, monkeypatch):
    from core.desktop import shortcut
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    seen = {}

    def runner(cmd, env=None, **k):
        seen["cmd"], seen["env"] = cmd, env
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(shortcut.sys, "platform", "win32")
    r = shortcut.add(tmp_path, tmp_path / "home", runner=runner)
    assert r["ok"] and r["path"].endswith("AI Blocks D2C OS.lnk")
    assert "Start Menu" in seen["env"]["AIB_LNK"] and seen["env"]["AIB_ARGS"] == "-m core.desktop --os"   # Town is the default app; the OS shortcut asks for --os
    assert seen["env"]["AIB_CWD"] == str(tmp_path) and Path(seen["env"]["AIB_ICON"]).is_file()
    assert str(tmp_path) not in " ".join(seen["cmd"])          # nothing from outside goes into the command text
    monkeypatch.setattr(shortcut.sys, "platform", "linux")
    assert not shortcut.add(tmp_path, tmp_path / "home", runner=runner)["ok"]


# ------------------------------------------------------------------ the exe's start-up shim

def test_entry_finds_the_pack_and_a_matching_venv(tmp_path):
    pack = tmp_path / "pack"
    (pack / "core" / "console").mkdir(parents=True)
    (pack / "core" / "console" / "serve.py").write_text("", encoding="utf-8")
    (pack / "pyproject.toml").write_text("", encoding="utf-8")
    assert entry._pack_root(pack / "app" / "deeper") == pack
    assert entry._pack_root(tmp_path / "nowhere") is None
    assert entry._venv_python(pack) == (None, None)
    v = pack / ".venv"
    scripts_dir = v / ("Scripts" if os.name == "nt" else "bin")
    py_name = "python.exe" if os.name == "nt" else "python"
    scripts_dir.mkdir(parents=True)
    (v / "Lib" / "site-packages").mkdir(parents=True)
    (scripts_dir / py_name).write_bytes(b"")
    (v / "pyvenv.cfg").write_text("home = x\nversion = 2.7.18\n", encoding="utf-8")
    assert entry._venv_python(pack) == (None, None)            # another Python: its packages would not load
    (v / "pyvenv.cfg").write_text(f"home = x\nversion = {sys.version_info[0]}.{sys.version_info[1]}.0\n", encoding="utf-8")
    py, site = entry._venv_python(pack)
    assert site == v / "Lib" / "site-packages" and py is not None and py.parent == scripts_dir


def test_entry_acts_as_python_for_child_jobs(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", list(sys.argv))
    assert not entry.as_python(["app.exe"])
    assert not entry.as_python(["app.exe", "C:/brands/brand-x", "--timing", "t.json"])
    assert not entry.as_python(["app.exe", "build"])
    assert entry.as_python(["app.exe", "-I", "-X", "utf8", "-c", "print('ran', 6 * 7)"])
    assert "ran 42" in capsys.readouterr().out
    script = tmp_path / "job.py"
    script.write_text("import sys\nprint('job', sys.argv[1:])\n", encoding="utf-8")
    assert entry.as_python(["app.exe", str(script), "a", "b"])
    assert "job ['a', 'b']" in capsys.readouterr().out
    (tmp_path / "aib_job_mod.py").write_text("import sys\nprint('module', sys.argv[1:])\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    assert entry.as_python(["app.exe", "-B", "-m", "aib_job_mod", "x"])
    assert "module ['x']" in capsys.readouterr().out


def test_smoke_sandbox_cannot_reach_meta(tmp_path):
    """The smoke run's brand copy has no ad account id (no live Meta read can start), no .env, and links the warehouse."""
    from core.desktop import smoke
    src = _brand(tmp_path, "brand-s")
    (src / "connections.yaml").write_text("meta:\n  route: mcp\n  account_id: act_123\nstore:\n  route: csv\n", encoding="utf-8")
    (src / ".env").write_text("META_ACCESS_TOKEN=x\n", encoding="utf-8")
    (src / "warehouse.duckdb").write_bytes(b"db")
    (src / "media").mkdir()
    (src / "media" / "big.mp4").write_bytes(b"0" * 2000)
    out = smoke.sandbox_brand(src, tmp_path / "copy", big=1000)
    import yaml
    conn = yaml.safe_load((out / "connections.yaml").read_text(encoding="utf-8"))
    assert "account_id" not in conn["meta"] and conn["meta"]["route"] == "mcp" and conn["store"]["route"] == "csv"
    assert not (out / ".env").exists() and not (out / "media" / "big.mp4").exists()
    assert (out / "warehouse.duckdb").read_bytes() == b"db" and (out / "workspace.yaml").exists()
    assert "account_id" in (src / "connections.yaml").read_text(encoding="utf-8")   # the brand itself is untouched


# ------------------------------------------------------------------ build rules (no PyInstaller run)

def test_build_stages_core_without_tests_caches_or_secrets(tmp_path, monkeypatch):
    from core.desktop import build
    fake = tmp_path / "repo"
    for rel in ("core/console/serve.py", "core/console/ui/index.html", "core/test/test_x.py", "core/console/__pycache__/a.pyc",
                "core/console/.env", "core/x/warehouse.duckdb", "core/x/run.log", "core/x/ok.md"):
        (fake / rel).parent.mkdir(parents=True, exist_ok=True)
        (fake / rel).write_text("x", encoding="utf-8")
    monkeypatch.setattr(build, "REPO", fake)
    got = build.stage_core(tmp_path / "out" / "core")
    assert sorted(got) == ["console/serve.py", "console/ui/index.html", "x/ok.md"]


def test_build_check_finds_missing_and_forbidden_files(tmp_path):
    from core.desktop import build
    f = tmp_path / "AIBlocks-D2C-OS"
    good = [f"{build.APP_NAME}.exe", "app/core/console/serve.py", "app/core/console/ui/index.html",
            "app/core/console/guide.md", "app/core/desktop/app.py", "app/core/sim/static/inter.woff2", "app/python311.dll"]
    for rel in good:
        (f / rel).parent.mkdir(parents=True, exist_ok=True)
        (f / rel).write_bytes(b"x")
    init = f / "app/core/__init__.py"
    init.write_text("x = 1\n", encoding="utf-8")   # a core that would let console windows pop up: refused
    assert any("console windows" in m for m in build.check(f)["missing"])
    init.write_text("from core.quiet import quiet_children as _quiet\n", encoding="utf-8")
    good.append("app/core/__init__.py")
    c = build.check(f)
    assert c["missing"] == [] and c["forbidden"] == [] and c["files"] == len(good)
    for rel in ("app/clients/brand-01/inputs/a.csv", "app/.env", "app/core/x/warehouse.duckdb"):
        (f / rel).parent.mkdir(parents=True, exist_ok=True)
        (f / rel).write_bytes(b"x")
    (f / "app/core/console/guide.md").unlink()
    c = build.check(f)
    assert "app/core/console/guide.md" in c["missing"]
    assert set(c["forbidden"]) >= {"app/clients/brand-01/inputs/a.csv", "app/.env", "app/core/x/warehouse.duckdb"}


def test_spec_keeps_core_out_of_the_archive():
    from core.desktop import build
    assert 'a.pure = [x for x in a.pure if not (x[0] == "core"' in build.SPEC
    assert "contents_directory" in build.SPEC and "console=False" in build.SPEC
    assert "claude_agent_sdk" in build.EXCLUDES and "dlt" in build.EXCLUDES


# ------------------------------------------------------------------ server start and stop (no window)

def test_server_starts_in_a_thread_answers_and_stops(tmp_path, monkeypatch):
    monkeypatch.setattr("core.knowledge.embed.api_key", lambda *a, **k: None)
    from core.desktop.app import Server, Timing
    brand = _brand(tmp_path)
    t = Timing(str(tmp_path / "timing.json"))
    srv = Server(state.choose_port(None), t)
    srv.start(brand)
    assert srv.ready.wait(60) and srv.error is None
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=20)
    c.request("GET", "/api/me")
    r = c.getresponse()
    body = json.loads(r.read())
    c.close()
    assert r.status == 200 and body.get("role") == "owner"
    assert srv.brand_root() == brand.resolve()
    srv.stop()
    assert not srv.thread.is_alive()
    deadline = time.time() + 5
    while not state.port_free(srv.port) and time.time() < deadline:
        time.sleep(0.05)
    assert state.port_free(srv.port)
    marks = json.loads((tmp_path / "timing.json").read_text(encoding="utf-8"))
    assert marks["server_imported"] <= marks["server_ready"]



def test_server_runs_in_its_own_process_answers_and_stops(tmp_path):
    """The default (ProcServer): the server in a child process reports its moments, answers, follows the app's quit,
    and frees the port; server prints go to server.log, not into the message pipe."""
    from core.desktop.app import ProcServer, Timing
    brand = _brand(tmp_path)
    t = Timing(str(tmp_path / "timing.json"))
    srv = ProcServer(state.choose_port(None), t, log_dir=tmp_path / "home")
    srv.start(brand)
    try:
        assert srv.ready.wait(90) and srv.error is None, srv.error
        assert srv.proc.pid != os.getpid() and srv.httpd is not None
        c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=20)
        c.request("GET", "/api/me")
        r = c.getresponse()
        body = json.loads(r.read())
        c.close()
        assert r.status == 200 and body.get("role") == "owner"
        assert srv.brand_root() == brand.resolve()
    finally:
        proc = srv.proc
        srv.stop()
    assert proc.poll() is not None and srv.httpd is None and srv.brand_root() is None
    deadline = time.time() + 5
    while not state.port_free(srv.port) and time.time() < deadline:
        time.sleep(0.05)
    assert state.port_free(srv.port)
    marks = json.loads((tmp_path / "timing.json").read_text(encoding="utf-8"))
    assert marks["server_imported"] <= marks["server_ready"]
    assert "Console for" in (tmp_path / "home" / "server.log").read_text(encoding="utf-8")


def test_server_process_ends_when_the_app_is_gone(tmp_path):
    """The app killed without a goodbye: its end of the pipe closes, and the server stops instead of living on."""
    from core.desktop.app import ProcServer, Timing
    srv = ProcServer(state.choose_port(None), Timing(None), log_dir=tmp_path / "home")
    srv.start(_brand(tmp_path))
    assert srv.ready.wait(90) and srv.error is None, srv.error
    proc = srv.proc
    proc.stdin.close()                       # what the system does when the app's process dies
    proc.wait(15)
    assert proc.poll() == 0


def test_server_process_reports_a_start_failure(tmp_path, monkeypatch):
    """No Python to start the server with: the window shows the error page instead of waiting two minutes."""
    from core.desktop.app import ProcServer, Timing
    monkeypatch.setattr(sys, "executable", str(tmp_path / "missing-python.exe"))
    srv = ProcServer(state.choose_port(None), Timing(None), log_dir=tmp_path / "home")
    srv.start(_brand(tmp_path))
    assert srv.ready.is_set() and "could not start" in srv.error and srv.httpd is None
    srv.stop()

def test_make_server_keeps_main_behaviour(tmp_path, monkeypatch):
    """serve() is make_server() + serve_forever(); make_server takes prebuilt bundles and names the brand shown."""
    monkeypatch.setattr("core.knowledge.embed.api_key", lambda *a, **k: None)
    from core.console import bundle as speed
    from core.console import serve as sv
    brand = _brand(tmp_path)
    pre = speed.Bundles(sv.UI)
    httpd = sv.make_server(brand, 0, bundles=pre)
    try:
        assert httpd.brand_root() == brand.resolve()
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=20)
        c.request("GET", "/")
        r = c.getresponse()
        html = r.read()
        assert r.status == 200 and b"/b/" in html     # the prebuilt bundles serve the page
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_timing_writes_marks_only_when_asked(tmp_path):
    from core.desktop.app import Timing
    Timing(None).mark("x")                              # no file, no error
    t = Timing(str(tmp_path / "t.json"))
    t.mark("a", extra=1)
    d = json.loads((tmp_path / "t.json").read_text(encoding="utf-8"))
    assert d["extra"] == 1 and isinstance(d["a"], float)


def test_pages_escape_the_brand_name():
    from core.desktop.app import loading_page
    assert "<b>" not in loading_page("<b>Evil</b>") and "&lt;b&gt;Evil" in loading_page("<b>Evil</b>")


def test_open_window_reuses_single_guide_window(monkeypatch):
    import types
    from core.desktop import app as desktop_app

    class _Event:
        def __init__(self):
            self.fns = []

        def __iadd__(self, fn):
            self.fns.append(fn)
            return self

        def fire(self):
            for fn in list(self.fns):
                fn()

    class _FakeWin:
        def __init__(self, title, url):
            self.title = title
            self.url = url
            self.events = types.SimpleNamespace(loaded=_Event(), closed=_Event())
            self.js_calls = []
            self.loaded_urls = []
            self.focused = 0
            self.on_top = False

        def get_current_url(self):
            return self.url

        def run_js(self, code):
            self.js_calls.append(code)

        def load_url(self, url):
            self.url = url
            self.loaded_urls.append(url)

        def restore(self):
            self.focused += 1

        def show(self):
            pass

    created = []
    fake_webview = types.SimpleNamespace(windows=[])

    def _create_window(title, url, **kwargs):
        w = _FakeWin(title, url)
        created.append(w)
        fake_webview.windows.append(w)
        return w

    fake_webview.create_window = _create_window
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    args = types.SimpleNamespace(timing=None, port=None, cloud_url=None, brand_folder=None, debug=False)
    a = desktop_app.App(args)
    a.server = types.SimpleNamespace(url="http://127.0.0.1:61234")
    api = desktop_app.Api(a)

    # First click opens one Guide window
    assert api.open_window("http://127.0.0.1:61234/guide#overview") is True
    assert len(created) == 1

    # Second click (same or different section) reuses the exact same Guide window
    assert api.open_window("http://127.0.0.1:61234/guide#poas") is True
    assert len(created) == 1
    assert created[0].focused >= 1
    assert any("#poas" in js for js in created[0].js_calls)

    # Third click (same anchor again) still keeps a single Guide window
    assert api.open_window("http://127.0.0.1:61234/guide#poas") is True
    assert len(created) == 1

    # After user closes the Guide window, the next click opens a fresh single window
    fake_webview.windows.remove(created[0])
    created[0].events.closed.fire()
    assert api.open_window("http://127.0.0.1:61234/guide#tiles") is True
    assert len(created) == 2


# ------------------------------------------------------------------ end to end (a real window; opt in)

def test_end_to_end_app(tmp_path):
    if not (os.environ.get("AIB_DESKTOP_E2E") and os.environ.get("AIB_DESKTOP_E2E_BRAND")):
        return
    from core.desktop import smoke
    brand = smoke.sandbox_brand(Path(os.environ["AIB_DESKTOP_E2E_BRAND"]), tmp_path / "brand")
    exe = os.environ.get("AIB_DESKTOP_E2E_EXE")
    cmd = [exe] if exe else [sys.executable, "-m", "core.desktop"]
    r = smoke.run_once(cmd, brand, tmp_path / "home", measure=False, cwd=state.repo_root())
    log = (tmp_path / "home" / "smoke.log").read_text(encoding="utf-8", errors="replace")[-1500:]
    assert r["ok"], (r["checks"], r.get("exit_code"), r.get("killed"), log)


def test_pack_scan_skips_the_app_runtime_but_not_its_core(tmp_path):
    from core.pack import bundle
    for rel in ("app/lib/notes.txt", "app/core/console/x.py", "core/y.py"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("built on /" + "home/someone/ here", encoding="utf-8")  # split: this file ships in the pack too
    hits = bundle.scan(tmp_path, [], None)
    assert sorted(h.split(":")[0] for h in hits) == ["app/core/console/x.py", "core/y.py"]
