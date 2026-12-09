"""AI Blocks D2C Town: which desktop app runs (core/desktop/__init__.py), its UI folder, and the /town/ route
(core/console/serve.py)."""

from __future__ import annotations

import http.client
import sys
from pathlib import Path

import pytest

from core.test.test_desk_speed import _get, _server, make_brand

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


@pytest.fixture
def town_brand(tmp_path, monkeypatch):
    return make_brand(tmp_path, monkeypatch)


def test_town_look_is_served_under_town(town_brand, monkeypatch):
    srv = _server(town_brand, monkeypatch)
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


def test_town_chat_plays_once_and_streams_to_the_tape():
    """The chat remembers today's lines (a return visit plays only new ones), every line streams to the top tape,
    the Town frame hides the status bar and the who-pill, and the tour button can be hidden for good."""
    ui = Path(__file__).resolve().parents[1] / "console"
    town = (ui / "ui_town" / "town.js").read_text(encoding="utf-8")
    assert 'HEARD_KEY = "aib-town-heard"' in town and "playRound(fresh)" in town and "if (!isHeard(beat)) logLine(beat)" in town
    assert 'new CustomEvent("aib:tape"' in town and "bram:sync@" in town
    lib = (ui / "ui" / "lib.js").read_text(encoding="utf-8")
    assert 'addEventListener("aib:tape"' in lib and 'id: "tape-marquee"' in lib and "paintTapeFeed();" in lib
    css = (ui / "ui_town" / "town.css").read_text(encoding="utf-8")
    assert ':root[data-look="town"] .status, :root[data-look="town"] #who { display:none !important; }' in css
    tour = (ui / "ui" / "tour.js").read_text(encoding="utf-8")
    assert "tour-launch-x" in tour and tour.index("if (!forced && seen()) return;") < tour.index("addLauncher();\n", tour.index("function init"))
