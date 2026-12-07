"""The console on a web link (a Cloudflare tunnel or any proxy): tunnelled requests are never 'this computer', the
sign-in page is all a stranger sees, the console password signs in, tries are limited, and nothing secret is kept."""

from __future__ import annotations

import json

from core.console import access
from core.test.test_console_access import _call, _server, brand as brand

CF = {"Host": "console.example.com", "Cf-Connecting-Ip": "203.0.113.7", "Cf-Ray": "abc", "X-Forwarded-Proto": "https"}
PW = "correct horse battery"


def _cookie(headers: dict) -> str:
    c = headers.get("Set-Cookie") or headers.get("set-cookie") or ""
    return c.split(";", 1)[0]


def test_a_tunnelled_request_is_not_this_computer(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    s, d, _ = _call(srv, "GET", "/api/me")
    assert s == 200 and d["role"] == "owner"                      # this computer, no tunnel
    s, d, _ = _call(srv, "GET", "/api/ads", headers=CF)
    assert s == 403                                               # same socket, but through the tunnel: nobody
    s, d, _ = _call(srv, "POST", "/api/controls", {"level": "ad", "entity_id": "1", "action": "pause"}, headers=CF)
    assert s == 403
    s, d, _ = _call(srv, "GET", "/api/me", headers={"Host": "console.example.com"})   # a public host name alone
    assert d["role"] is None


def test_strangers_see_only_the_sign_in_page(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    access.set_password(brand, PW)
    s, _, h = _call(srv, "GET", "/", headers=CF)
    assert s == 302 and h["Location"] == "/login"
    s, page, _ = _call(srv, "GET", "/screens/ads.js", headers=CF)
    assert s == 302
    s, page, _ = _call(srv, "GET", "/login", headers=CF)
    assert s == 200 and "Sign in with the console password" in page


def test_password_signs_in_and_the_session_works_then_sign_out_ends_it(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    s, d, _ = _call(srv, "POST", "/login", {"password": PW}, headers=CF)
    assert s == 403 and "No console password" in d["error"]
    access.set_password(brand, PW)
    raw = (brand / access.PW_FILE).read_text(encoding="utf-8")
    assert PW not in raw and "hash" in json.loads(raw)
    s, d, _ = _call(srv, "POST", "/login", {"password": "wrong one!!"}, headers=CF)
    assert s == 401
    s, d, h = _call(srv, "POST", "/login", {"password": PW}, headers=CF)
    assert s == 200 and d["role"] == "owner"
    set_cookie = h.get("Set-Cookie") or ""
    assert "HttpOnly" in set_cookie and "Secure" in set_cookie and "SameSite=Strict" in set_cookie
    ck = {**CF, "Cookie": _cookie(h)}
    token = _cookie(h).split("=", 1)[1]
    assert token not in (brand / access.SESS_FILE).read_text(encoding="utf-8")   # only its hash is kept
    s, d, _ = _call(srv, "GET", "/api/me", headers=ck)
    assert s == 200 and d["role"] == "owner"
    s, d, _ = _call(srv, "POST", "/api/controls", {"level": "ad", "entity_id": "1", "action": "pause"}, headers=ck)
    assert s == 200
    s, _, h = _call(srv, "GET", "/logout", headers=ck)
    assert s == 302 and h["Location"] == "/login"
    s, d, _ = _call(srv, "GET", "/api/me", headers=ck)
    assert d["role"] is None


def test_a_new_password_ends_old_sessions_and_tries_are_limited(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    access.set_password(brand, PW, role="viewer")
    s, d, h = _call(srv, "POST", "/login", {"password": PW}, headers=CF)
    ck = {**CF, "Cookie": _cookie(h)}
    assert _call(srv, "GET", "/api/me", headers=ck)[1]["role"] == "viewer"
    s, d, _ = _call(srv, "POST", "/api/controls", {"level": "ad", "entity_id": "1", "action": "pause"}, headers=ck)
    assert s == 403                                                # the viewer password cannot change ads
    access.set_password(brand, "another password 2")
    assert _call(srv, "GET", "/api/me", headers=ck)[1]["role"] is None
    other = {**CF, "Cf-Connecting-Ip": "198.51.100.9"}
    codes = [_call(srv, "POST", "/login", {"password": "nope nope nope"}, headers=other)[0] for _ in range(9)]
    assert codes[:8] == [401] * 8 and codes[8] == 429
    assert _call(srv, "POST", "/login", {"password": "another password 2"}, headers=other)[0] == 429


def test_short_passwords_are_refused():
    import pytest
    with pytest.raises(ValueError, match="10 characters"):
        access.set_password(__import__("pathlib").Path("."), "short")
