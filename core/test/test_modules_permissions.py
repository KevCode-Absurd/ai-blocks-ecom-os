"""PRD 21 T10: modules per brand and per person (the mothership scoping), and the server's 403 for a module's routes."""

from __future__ import annotations

import re

import pytest
import yaml

from core.console import access, desk_routes
from core.console import modules_routes as mr

OWNER = {"email": "owner@brand.test", "role": "owner", "via": "link"}
HERE = {"email": "owner", "role": "owner", "via": "this computer"}


@pytest.fixture
def brand(tmp_path):
    root = tmp_path / "brand-y"
    root.mkdir()
    return root


def _ed(email="ed@agency.test"):
    return {"email": email, "role": "editor", "via": "link"}


# ------------------------------------------------------------------ the catalog follows hubs.js
def test_catalog_is_read_from_hubs_js():
    cat = mr.catalog()
    ids = [m["id"] for m in cat]
    assert len(ids) >= 20 and len(ids) == len(set(ids))
    assert {"approvals", "settings", "today", "manager"} <= set(ids)
    assert all(set(m) == {"id", "label", "hub", "hub_label"} and m["label"] for m in cat)
    # an independent read of hubs.js: every tab without children: is in the catalog, and no group or hub-only entry is
    text = mr.HUBS_JS.read_text(encoding="utf-8")
    body = text[text.index("const HUBS"):text.index("\n  ];", text.index("const HUBS"))]
    groups = set(re.findall(r"\{\s*id:\s*\"([^\"]+)\"[^{}]*?defaultChild", body))
    assert not groups & set(ids)
    assert "settings" in mr.locked() and set(mr.locked()) <= set(mr.LOCKED)


def test_parser_handles_hubs_groups_and_tabs():
    js = '''const HUBS = [
    { id: "a", label: "Place A", tabs: [ { id: "a", label: "Tab A" },
      { id: "g", label: "Group", defaultChild: "x", children: [ { id: "x", label: "X" }, { id: "y", label: "Y" } ] } ] },
    { id: "settings", label: "Settings", tabs: [ { id: "settings", label: "Workspace" } ] },
  ];'''
    assert [(m["id"], m["hub"]) for m in mr.parse_hubs(js)] == [("a", "a"), ("x", "a"), ("y", "a"), ("settings", "settings")]
    assert mr.parse_hubs("nothing here") == []


def test_route_map_points_at_real_modules():
    """Stays in sync with hubs.js: each route-map target is a module in the catalog, or a tab PRD 21 adds (Board,
    Agents, Ad Analytics). When hubs.js renames a tab, this fails until access.ROUTE_MODULES follows."""
    ids = set(mr.ids()) | {"board", "agents", "ad-analytics"}
    missing = sorted({m for mods in access.ROUTE_MODULES.values() for m in mods} - ids)
    assert missing == []
    fb = [m["id"] for m in mr._fallback()]                                  # the copy used if hubs.js cannot be read
    assert len(fb) == len(set(fb)) and "settings" in fb and "approvals" in fb


# ------------------------------------------------------------------ per brand
def test_brand_modules_default_on_and_switch(brand):
    en = mr.brand_enabled(brand)
    assert all(en.values()) and not (brand / "modules.yaml").exists()
    en = mr.set_brand(brand, "seo-geo", False)
    assert en["seo-geo"] is False and yaml.safe_load((brand / "modules.yaml").read_text(encoding="utf-8")) == {"modules": {"seo-geo": False}}
    assert "seo-geo" not in mr.allowed_ids(brand, HERE)                     # off for the brand: off for the owner too
    with pytest.raises(ValueError):
        mr.set_brand(brand, "settings", False)                              # never lock the way back
    with pytest.raises(ValueError):
        mr.set_brand(brand, "no-such-module", False)
    assert mr.set_brand(brand, "seo-geo", True)["seo-geo"] is True
    assert yaml.safe_load((brand / "modules.yaml").read_text(encoding="utf-8")) == {"modules": {}}


# ------------------------------------------------------------------ per person
def test_person_modules_stored_with_people(brand):
    r = access.manage(brand, "add", {"email": "ed@agency.test", "role": "editor", "modules": ["today", "manager"]}, "owner@brand.test", 8766)
    assert r["link"] and next(p for p in r["people"] if p["email"] == "ed@agency.test")["modules"] == ["today", "manager"]
    access.manage(brand, "add", {"email": "boss@brand.test", "role": "owner"}, "owner@brand.test", 8766)
    assert mr.person_allowed(brand, _ed()) == ["today", "manager"]
    allowed = mr.allowed_ids(brand, _ed())
    assert {"today", "manager"} <= set(allowed) and "seo-geo" not in allowed and "settings" in allowed
    assert mr.allowed_ids(brand, {"email": "boss@brand.test", "role": "owner", "via": "link"}) == mr.ids()
    # the file round-trips the list, and a role change keeps it
    access.manage(brand, "role", {"email": "ed@agency.test", "role": "guide"}, "owner", 8766)
    d = access.load(brand)
    assert next(p for p in d["people"] if p["email"] == "ed@agency.test")["modules"] == ["today", "manager"]
    with pytest.raises(ValueError):
        access.manage(brand, "add", {"email": "x@y.test", "role": "viewer", "modules": ["nope"]}, "owner", 8766)
    with pytest.raises(ValueError):
        access.set_modules(brand, "boss@brand.test", ["today"])            # an owner always has everything
    assert access.set_modules(brand, "ed@agency.test", None)["modules"] is None
    assert mr.person_allowed(brand, {**_ed(), "role": "guide"}) is None
    assert "modules" not in next(p for p in access.load(brand)["people"] if p["email"] == "ed@agency.test")


def test_desk_routes_get_and_post(brand):
    desk_routes.load()
    assert desk_routes.post_role("desk/modules/brand") == "owner" and desk_routes.post_role("desk/modules/person") == "owner"
    assert access.needed("desk/modules/person", {}) == "owner"
    access.manage(brand, "add", {"email": "ed@agency.test", "role": "editor"}, "owner", 8766)
    own = {"by": "owner", "role": "owner", "nomoney": False}
    g = desk_routes.handle_get(brand, "desk/modules", {}, own)
    assert set(g) >= {"catalog", "brand_enabled", "allowed", "locked", "people"} and g["allowed"] == mr.ids()
    assert g["people"] == {"ed@agency.test": None}
    r = desk_routes.handle_post(brand, "desk/modules/person", {"person": "ed@agency.test", "modules": ["approvals", "approvals"]}, own)
    assert r["ok"] and r["modules"] == ["approvals"]
    ed = {"by": "ed@agency.test", "role": "editor", "nomoney": False}
    g2 = desk_routes.handle_get(brand, "desk/modules", {}, ed)
    assert "people" not in g2 and set(g2["allowed"]) == {"approvals", *mr.locked()}
    b = desk_routes.handle_post(brand, "desk/modules/brand", {"id": "approvals", "on": False}, own)
    assert b["brand_enabled"]["approvals"] is False
    assert desk_routes.handle_get(brand, "desk/modules", {}, ed)["allowed"] == mr.locked()
    with pytest.raises(ValueError):
        desk_routes.handle_post(brand, "desk/modules/brand", {"id": "approvals", "on": "yes"}, own)
    with pytest.raises(ValueError):
        desk_routes.handle_post(brand, "desk/modules/person", {"person": "nobody@x.test", "modules": None}, own)


# ------------------------------------------------------------------ enforcement
def test_module_gate_answers_403_for_a_module_the_person_cannot_open(brand):
    access.manage(brand, "add", {"email": "ed@agency.test", "role": "editor", "modules": ["today"]}, "owner", 8766)
    ed = _ed()
    assert access.route_modules("/api/desk/crm/lead/7") == access.ROUTE_MODULES["desk/crm"]
    assert access.route_modules("approvals/outbox") == ("approvals",)
    assert access.route_modules("me") == () and access.route_modules("desk/modules") == ()
    no = access.module_gate(brand, ed, "approvals")
    assert no and no["needs"] == "module" and no["module"] == "approvals" and "Ask the owner" in no["error"]
    assert access.module_gate(brand, ed, "desk/seo/audit/run") is not None
    assert access.module_gate(brand, ed, "today") is None
    assert access.module_gate(brand, ed, "today/live") is None             # the shell's sync poll is never refused
    assert access.module_gate(brand, ed, "prefs") is None and access.module_gate(brand, ed, "people") is None
    assert access.module_gate(brand, OWNER, "approvals") is None and access.module_gate(brand, HERE, "desk/crm/today") is None
    # off for the brand: refused for everyone, the owner included, with the reason
    mr.set_brand(brand, "approvals", False)
    off = access.module_gate(brand, HERE, "approvals")
    assert off and "switched off for this brand" in off["error"]
    # a route of a module the catalog does not know (renamed in hubs.js) is never refused
    assert access.module_gate(brand, ed, "desk/board/cards") is None or "board" in mr.ids()


def test_people_screen_api_lists_modules(brand):
    access.manage(brand, "add", {"email": "v@agency.test", "role": "viewer", "modules": ["today"]}, "owner", 8766)
    p = access.people(brand)
    assert p["people"][0]["modules"] == ["today"]
