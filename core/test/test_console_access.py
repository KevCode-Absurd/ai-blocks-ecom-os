"""People and access for the local console (core/console/access.py + the gate in core/console/serve.py), on tmp brands.

The role matrix for every POST route, GET for every role, no people.yaml = this computer is the owner (as before),
?k= becomes an HttpOnly cookie and leaves the address bar, a bad key gets 403, the key is only ever stored as an HMAC
and never appears in a log, and an agent guide's instruction lands as a memory fact with their email as source_by.
Never touches a real brand."""

from __future__ import annotations

import http.client
import json
import re
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from core.console import access
from core.console import memory_screen as ms

ROLES = ("viewer", "editor", "guide", "owner")
SERVE = Path(__file__).resolve().parents[1] / "console" / "serve.py"


@pytest.fixture
def brand(tmp_path, monkeypatch):
    monkeypatch.setattr("core.knowledge.embed.api_key", lambda *a, **k: None)
    root = tmp_path / "clients" / "brand-x"
    (root / "memory").mkdir(parents=True)
    return root


def _server(root, monkeypatch, stub=True, host="127.0.0.1"):
    from core.console import serve as sv
    got = {}

    class Srv(ThreadingHTTPServer):
        def __init__(self, addr, handler):
            super().__init__(("127.0.0.1", 0), handler)
            got["srv"], got["H"] = self, handler

        def serve_forever(self, *a, **k):
            threading.Thread(target=super().serve_forever, daemon=True).start()

    monkeypatch.setattr(sv, "ThreadingHTTPServer", Srv)
    sv.serve(root, 0, host=host)
    if stub:   # the routes themselves are tested elsewhere; here only who may reach them
        monkeypatch.setattr(got["H"], "_do_post", lambda self: self._send(200, {"ok": True, "by": self._by}))
    return got["srv"]


def _call(srv, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
    data = None if body is None else json.dumps(body).encode()
    h = {"Content-Type": "application/json", **(headers or {})}
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = raw.decode(errors="replace")
    out = (r.status, payload, dict(r.getheaders()))
    c.close()
    return out


@pytest.mark.parametrize(("detail", "status"), [
    ("The process cannot access the file because it is being used by another process", 503),
    ("Could not set lock on file: Conflicting lock is held", 503),
    ("Permission denied", 500),
])
def test_report_io_errors_do_not_expose_host_paths(brand, monkeypatch, detail, status):
    from duckdb import IOException

    warehouse = brand / "warehouse.duckdb"
    warehouse.touch()

    def unavailable(*args):
        raise IOException(f'IO Error: Cannot open file "{warehouse}": {detail} (PID 12345)')

    monkeypatch.setattr("core.console.api.today", unavailable)
    srv = _server(brand, monkeypatch)
    try:
        code, payload, _ = _call(srv, "GET", "/api/today")
        assert code == status
        assert "warehouse.duckdb" not in payload["error"] and "12345" not in payload["error"]
        assert payload.get("code") == ("warehouse_busy" if status == 503 else None)
    finally:
        srv.shutdown()
        srv.server_close()


def _people(root, srv, roles=ROLES, **flags):
    """Add one person per role through the owner's own route; returns {role: key}."""
    if flags:
        d = access.load(root)
        d.update(flags)
        access.save(root, d)
    keys = {}
    for r in roles:
        s, d, _ = _call(srv, "POST", "/api/people/add", {"email": f"{r}.person@brand.test", "role": r})
        assert s == 200, d
        keys[r] = d["link"].split("?k=", 1)[1]
    return keys


def _post_routes() -> set[str]:
    """Every POST route serve.py dispatches, read from its source."""
    src = SERVE.read_text(encoding="utf-8")
    post = src[src.index("def _do_post"):src.index("def log_message")]
    routes = set(re.findall(r'p == "([^"]+)"', post))
    for grp in re.findall(r"p in \(([^)]*)\)", post):
        routes |= set(re.findall(r'"([^"]+)"', grp))
    routes |= {f"agent/{a}" for a in re.findall(r'act == "([^"]+)"', post)}
    routes |= {f"memory/{a}" for a in ms.ACTIONS}
    routes |= {f"versions/{a}" for a in ("stage", "replay", "promote", "rollback")}
    routes |= {f"people/{a}" for a in ("add", "role", "remove", "new_link", "settings")}
    return routes


# ------------------------------------------------------------------ the table
def test_every_post_route_is_in_the_table():
    missing = _post_routes() - set(access.POST_ROLES)
    assert not missing, f"map these POST routes in access.POST_ROLES: {sorted(missing)}"
    assert access.needed("something/new", {}) == "owner"          # unknown: owner only
    assert access.needed("controls", {}) == "owner"
    assert access.needed("controls", {}, {"editor_can_pause": True}) == "editor"
    assert access.needed("sim/run", {"write": False}) == "viewer" and access.needed("sim/run", {}) == "editor"
    assert access.needed("sources/add", {"save": False}) == "viewer" and access.needed("sources/add", {"save": True}) == "editor"


def test_role_matrix_every_post_route(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    try:
        keys = _people(brand, srv)
        for route in sorted(_post_routes()):
            need = access.needed(route, {})
            for role in ROLES:
                s, d, _ = _call(srv, "POST", "/api/" + route, {}, {"X-Console-Key": keys[role]})
                if access.RANK[role] >= access.RANK[need]:
                    assert s != 403, (route, role, d)
                else:
                    assert s == 403, (route, role, s)
                    assert d["needs"] == need and access.LABEL[need] in d["error"], d
        s, d, _ = _call(srv, "POST", "/api/no/such/route", {}, {"X-Console-Key": keys["editor"]})
        assert s == 403 and d["needs"] == "owner"
        s, d, _ = _call(srv, "POST", "/api/no/such/route", {}, {"X-Console-Key": keys["owner"]})
        assert s == 200            # the stub: an owner reaches the dispatch (the real one answers 404)
    finally:
        srv.shutdown()


def test_editor_can_pause_flag(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    try:
        keys = _people(brand, srv, ("editor", "owner"))
        hdr = {"X-Console-Key": keys["editor"]}
        assert _call(srv, "POST", "/api/controls", {}, hdr)[0] == 403
        assert _call(srv, "POST", "/api/people/settings", {"editor_can_pause": True}, {"X-Console-Key": keys["owner"]})[0] == 200
        s, d, _ = _call(srv, "POST", "/api/controls", {}, hdr)
        assert s == 200 and d["by"] == "editor.person@brand.test"
        assert _call(srv, "POST", "/api/agent/state", {"on": False}, hdr)[0] == 403     # still owner-only
    finally:
        srv.shutdown()


def test_get_for_every_role_and_nobody(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    try:
        keys = _people(brand, srv)
        for role in ROLES:
            hdr = {"X-Console-Key": keys[role]}
            for path in ("/api/rules", "/api/memory", "/api/history", "/api/sources"):
                assert _call(srv, "GET", path, None, hdr)[0] != 403, (role, path)
            s, d, _ = _call(srv, "GET", "/api/me", None, hdr)
            assert s == 200 and d["role"] == role and d["email"] == f"{role[0]}***@brand.test" and d["can"] == access.CAN[role]
            s, d, _ = _call(srv, "GET", "/api/people", None, hdr)
            assert (s == 200) == (role == "owner")
            if role != "owner":
                assert d["needs"] == "owner"
        # this computer, no key: still the owner (require_key_on_localhost is off by default on 127.0.0.1)
        s, d, _ = _call(srv, "GET", "/api/me")
        assert d["role"] == "owner" and d["via"] == "this computer"
        # require_key_on_localhost on, and an owner has a link: no key = nobody
        assert _call(srv, "POST", "/api/people/settings", {"require_key_on_localhost": True}, {"X-Console-Key": keys["owner"]})[0] == 200
        s, d, _ = _call(srv, "GET", "/api/me")
        assert s == 200 and d["role"] is None
        s, d, _ = _call(srv, "GET", "/api/rules")
        assert s == 403 and "personal link" in d["error"]
        assert _call(srv, "POST", "/api/goals/set", {})[0] == 403
        assert _call(srv, "GET", "/")[0] == 200          # the page itself loads, and says to open a link
        # the last owner link may not go while the switch is on: the owner is never locked out
        s, d, _ = _call(srv, "POST", "/api/people/remove", {"email": "owner.person@brand.test"}, {"X-Console-Key": keys["owner"]})
        assert s == 400 and "Owner" in d["error"]
    finally:
        srv.shutdown()


# ------------------------------------------------------------------ before people.yaml
def test_no_people_file_is_todays_behaviour(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    try:
        assert not (brand / "people.yaml").exists()
        s, d, _ = _call(srv, "GET", "/api/me")
        assert s == 200 and d["role"] == "owner" and d["people"] == 0
        for route in ("controls", "agent/state", "settings/control_mode", "goals/set", "no/such"):
            s, d, _ = _call(srv, "POST", "/api/" + route, {})
            assert s == 200 and d["by"] == "owner", route       # the same "owner" the routes always got
        assert _call(srv, "GET", "/api/people")[0] == 200
        (brand / "people.yaml").write_text("owner: me@brand.test\npeople: []\n", encoding="utf-8")   # an empty list: the same
        s, d, _ = _call(srv, "POST", "/api/controls", {})
        assert s == 200 and d["by"] == "owner"
        log = access.read_log(brand)
        assert log and all(x["role"] == "owner" for x in log)
        assert log[-1]["email"] == "me@brand.test"
    finally:
        srv.shutdown()
    # never more than before: off this computer with no people is nobody; a non-127 bind needs keys by default
    assert access.identify(brand, "10.0.0.5", None, "")["role"] is None
    assert access.identify(brand, "127.0.0.1", None, "")["role"] == "owner"
    d = {"people": []}
    assert access.require_key_on_localhost(d, "0.0.0.0") is True and access.require_key_on_localhost(d, "127.0.0.1") is False


def test_non_local_bind_defaults_to_keys_but_never_locks_the_owner_out(brand):
    access.save(brand, {"owner": "me@brand.test", "people": [{"email": "v@brand.test", "role": "viewer",
                                                             "key_hash": access.hash_key(brand, "vkey")}]})
    # bound to 0.0.0.0, but no owner has a link yet: this computer stays the owner
    assert access.identify(brand, "127.0.0.1", None, "", host="0.0.0.0")["role"] == "owner"
    d = access.load(brand)
    d["people"].append({"email": "o@brand.test", "role": "owner", "key_hash": access.hash_key(brand, "okey")})
    access.save(brand, d)
    assert access.identify(brand, "127.0.0.1", None, "", host="0.0.0.0")["role"] is None
    assert access.identify(brand, "127.0.0.1", "okey", "header", host="0.0.0.0")["role"] == "owner"
    assert access.identify(brand, "127.0.0.1", None, "", host="127.0.0.1")["role"] == "owner"


# ------------------------------------------------------------------ links and cookies
def test_link_sets_cookie_and_redirects_bad_key_403(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    try:
        key = _people(brand, srv, ("editor",))["editor"]
        s, _, h = _call(srv, "GET", f"/?k={key}")
        assert s == 302 and h["Location"] == "/"
        ck = h["Set-Cookie"]
        name = access.cookie_name(srv.server_address[1])
        assert ck.startswith(f"{name}={key}") and "HttpOnly" in ck and "SameSite=Strict" in ck
        s, d, _ = _call(srv, "GET", "/api/me", None, {"Cookie": f"{name}={key}"})
        assert d["role"] == "editor" and d["via"] == "cookie"
        s, d, _ = _call(srv, "POST", "/api/goals/set", {}, {"Cookie": f"{name}={key}"})
        assert s == 200 and d["by"] == "editor.person@brand.test"
        s, _, h = _call(srv, "GET", f"/index.html?k={key}&x=1")
        assert s == 302 and h["Location"] == "/index.html?x=1"
        # a bad key in the link or header: 403, never the owner
        assert _call(srv, "GET", "/?k=not-a-key")[0] == 403
        assert _call(srv, "GET", "/api/me?k=not-a-key")[0] == 403
        assert _call(srv, "POST", "/api/goals/set", {}, {"X-Console-Key": "not-a-key"})[0] == 403
        # a new link: the old key stops working
        s, d, _ = _call(srv, "POST", "/api/people/new_link", {"email": "editor.person@brand.test"})
        assert s == 200 and d["shown_once"]
        assert _call(srv, "GET", f"/api/me?k={key}")[0] == 403
        assert _call(srv, "GET", f"/api/me?k={d['link'].split('?k=')[1]}")[1]["role"] == "editor"
        # another site may not post here
        s, d, _ = _call(srv, "POST", "/api/goals/set", {}, {"Origin": "http://evil.example"})
        assert s == 403 and "another site" in d["error"]
    finally:
        srv.shutdown()


def test_key_is_never_stored_or_logged(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    try:
        keys = _people(brand, srv)
        for role, k in keys.items():
            _call(srv, "POST", "/api/goals/set", {"k": k}, {"X-Console-Key": k})
            _call(srv, "GET", f"/?k={k}")
            _call(srv, "GET", f"/api/rules?k={k}")
        _call(srv, "POST", "/api/goals/set", {}, {"X-Console-Key": "wrong-key-123"})
    finally:
        srv.shutdown()
        srv.server_close()
    text = (brand / "people.yaml").read_text(encoding="utf-8")
    pf = yaml.safe_load(text)
    assert all(p["key_hash"].startswith("hmac-sha256:salt:") for p in pf["people"])
    assert (brand / access.SALT_FILE).exists()
    every = "".join(f.read_text(encoding="utf-8", errors="ignore") for f in brand.rglob("*") if f.is_file())
    for k in keys.values():
        assert k not in every, "a key reached a file"
    log = access.read_log(brand)
    assert log and "wrong-key-123" not in json.dumps(log)
    assert {x["email"] for x in log} >= {f"{r}.person@brand.test" for r in ROLES}
    # the history shows each action as a person action, with the email masked
    from core.console import traces_screen
    h = traces_screen.history(brand, kind="person action", limit=500)
    assert h["total"] == len(log) and all("***@" in x["actor"] or x["actor"] in ("owner", "nobody") for x in h["items"])
    assert not any("person@brand.test" in json.dumps(x) for x in h["items"])


def test_env_secret_keys_the_hash(brand):
    (brand / ".env").write_text("APPROVAL_LINK_SECRET=s3cret-for-test\n", encoding="utf-8")
    h = access.hash_key(brand, "abc")
    assert h.startswith("hmac-sha256:env:") and "abc" not in h and not (brand / access.SALT_FILE).exists()
    access.save(brand, {"people": [{"email": "a@b.test", "role": "viewer", "key_hash": h}]})
    assert access.by_key(brand, "abc")["email"] == "a@b.test"
    assert access.by_key(brand, "abd") is None
    (brand / ".env").write_text("APPROVAL_LINK_SECRET=another\n", encoding="utf-8")
    assert access.by_key(brand, "abc") is None          # a changed secret retires the old links


# ------------------------------------------------------------------ an agent guide's words go to memory
def test_guide_instruction_becomes_a_fact_with_their_email(brand, monkeypatch):
    from core.console import agent
    from core.memory import agent_memory as am
    said = []
    monkeypatch.setattr(agent, "say", lambda root, text, kind="question": said.append((text, kind)) or {"event": 1})
    srv = _server(brand, monkeypatch, stub=False)
    try:
        keys = _people(brand, srv, ("guide", "editor"))
        g = {"X-Console-Key": keys["guide"]}
        s, d, _ = _call(srv, "POST", "/api/memory/add", {"statement": "Never raise a budget on a Friday"}, g)
        assert s == 200, d
        s, d, _ = _call(srv, "POST", "/api/agent/memory", {"instructions": "# Mine\n- Keep prospecting above 60% of spend\n- Ask before any raise over 20%"}, g)
        assert s == 200 and d["as"] == "memory facts" and len(d["facts"]) == 2, d
        s, d, _ = _call(srv, "POST", "/api/agent/say", {"text": "Diwali sale starts on the 20th", "kind": "note"}, g)
        assert s == 200 and said == [("Diwali sale starts on the 20th", "note")]
        # an editor's memory add is the owner kind of fact, with their email as who
        s, d, _ = _call(srv, "POST", "/api/memory/add", {"statement": "Gold rings are the hero product"}, {"X-Console-Key": keys["editor"]})
        assert s == 200, d
    finally:
        srv.shutdown()
    con = am.connect(brand)
    rows = {r["statement"]: r for r in con.execute("SELECT * FROM facts")}
    con.close()
    for stmt in ("Never raise a budget on a Friday", "Keep prospecting above 60% of spend", "Ask before any raise over 20%",
                 "Diwali sale starts on the 20th"):
        r = rows[stmt]
        assert r["source_by"] == "guide.person@brand.test" and r["source"] == "guide:guide.person@brand.test" and r["status"] == "active"
    assert rows["Gold rings are the hero product"]["source"] == "owner"
    assert rows["Gold rings are the hero product"]["source_by"] == "editor.person@brand.test"
    assert not (brand / "memory" / "instructions.md").exists() or "prospecting" not in (brand / "memory" / "instructions.md").read_text(encoding="utf-8")
    from core.console import traces_screen
    facts = traces_screen.history(brand, kind="fact", limit=100)["items"]
    assert any(x["actor"] == "g***@brand.test" and "Friday" in x["title"] for x in facts)


def test_people_routes_and_file_format(brand, monkeypatch):
    srv = _server(brand, monkeypatch)
    try:
        s, d, _ = _call(srv, "POST", "/api/people/add", {"email": "Ana@Brand.test", "role": "viewer"})
        assert s == 200 and d["link"].startswith("http://127.0.0.1:") and "?k=" in d["link"]
        assert _call(srv, "POST", "/api/people/add", {"email": "ana@brand.test", "role": "editor"})[0] == 400   # already here
        assert _call(srv, "POST", "/api/people/add", {"email": "nope", "role": "editor"})[0] == 400
        assert _call(srv, "POST", "/api/people/add", {"email": "b@brand.test", "role": "boss"})[0] == 400
        s, d, _ = _call(srv, "POST", "/api/people/role", {"email": "ana@brand.test", "role": "guide"})
        assert s == 200 and d["people"][0]["role"] == "guide" and "link" not in d
        s, d, _ = _call(srv, "GET", "/api/people")
        assert s == 200 and d["people"][0]["has_link"] and "key_hash" not in json.dumps(d)
        assert {m["route"] for m in d["matrix"]} == set(access.POST_ROLES)
        s, d, _ = _call(srv, "POST", "/api/people/remove", {"email": "ana@brand.test"})
        assert s == 200 and d["people"] == []
    finally:
        srv.shutdown()
    pf = yaml.safe_load((brand / "people.yaml").read_text(encoding="utf-8"))
    assert pf["people"] == [] and "owner" in pf
    # sources.admin still reads the file
    from core.console import sources
    access.save(brand, {"owner": "me@brand.test", "people": [{"email": "x@brand.test", "role": "editor", "key_hash": "hmac-sha256:salt:00"}]})
    monkeypatch.setattr(sources, "_nightly", lambda r: None, raising=False)
    adm = sources.admin(brand)
    assert adm["people_file"] and adm["people"][0]["email"] == "x***@brand.test" and adm["people"][0]["role"] == "editor"
    assert adm["people"][0]["access"] == "personal link"
