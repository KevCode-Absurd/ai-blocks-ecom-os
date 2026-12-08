"""AI Blocks D2C Town: which desktop app runs (core/desktop/__init__.py), its UI folder, and the /town/ route
(core/console/serve.py)."""

from __future__ import annotations

import http.client
import sys
from pathlib import Path

from core.test.test_desk_speed import _get, _server, brand  # noqa: F401  (brand is a fixture)

UI = Path(__file__).resolve().parents[1] / "console" / "ui_town"


def test_town_is_the_default_app_and_os_runs_when_asked(monkeypatch):
    import core.desktop as d
    monkeypatch.delenv("AIB_DESKTOP_VARIANT", raising=False)
    monkeypatch.delenv("AIB_DESKTOP_EXE", raising=False)
    monkeypatch.setattr(sys, "argv", ["app"])
    assert d._variant() == "town"
    monkeypatch.setattr(sys, "argv", ["app", "--os"])
    assert d._variant() == "os"
    monkeypatch.setattr(sys, "argv", ["build", "--variant", "os"])
    assert d._variant() == "os"
    monkeypatch.setattr(sys, "argv", ["app"])
    monkeypatch.setenv("AIB_DESKTOP_EXE", "C:/x/AIBlocks-D2C-OS/AI Blocks D2C OS.exe")
    assert d._variant() == "os"   # the old app keeps its look
    monkeypatch.setenv("AIB_DESKTOP_EXE", "C:/x/AIBlocks-D2C-Town/AI Blocks D2C Town.exe")
    assert d._variant() == "town"
    monkeypatch.setenv("AIB_DESKTOP_VARIANT", "os")
    assert d._variant() == "os"


def test_town_ui_ships_its_shell_roads_and_art():
    html = (UI / "index.html").read_text(encoding="utf-8")
    for name in ("town.css", "town.js", "roads.js"):
        assert name in html and (UI / name).is_file()
    assert 'AIB_NAV_FIRST = ["town"]' in html
    assert (UI / "art" / "day-1536.webp").is_file() and (UI / "art" / "night-1536.webp").is_file()


def test_town_look_is_served_under_town(brand, monkeypatch):  # noqa: F811
    srv = _server(brand, monkeypatch)
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
        r, body = _get(c, "/town")
        assert r.status in (301, 302) and r.getheader("Location").endswith("/town/")
        r, body = _get(c, "/town/")
        assert r.status == 200 and b"town.js" in body and r.getheader("Cache-Control") == "no-store"
        r, body = _get(c, "/town/town.js")                  # the town's own file: ETag, then 304
        tag = r.getheader("ETag")
        assert r.status == 200 and tag and r.getheader("Cache-Control") == "no-cache"
        r, body = _get(c, "/town/town.js", {"If-None-Match": tag})
        assert r.status == 304
        r, body = _get(c, "/town/lib.js")                   # every other file is the console's own
        assert r.status == 200 and len(body) > 1000
        r, body = _get(c, "/town/sw.js")                    # no service worker for the town
        assert r.status == 404
        c.close()
    finally:
        srv.shutdown()
