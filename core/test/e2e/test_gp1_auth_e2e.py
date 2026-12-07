"""GP-1 Seeded E2E: Auth, RBAC, Money Privacy & Multi-Brand Isolation."""

from __future__ import annotations

from http.server import ThreadingHTTPServer
from pathlib import Path

from core.console import access, os_hub_routes, prefs
from core.test.e2e.conftest import http_json
from specs.trace_validator import WriteTraceRecorder, check_gp1_auth_trace


def test_gp1_auth_money_privacy_and_brand_wall_e2e(
    live_console: tuple[ThreadingHTTPServer, Path],
) -> None:
    srv, root = live_console
    rec = WriteTraceRecorder("GP-1", root)

    # 1. Readiness probe works unauthenticated
    code, health = http_json(srv, "GET", "/healthz")
    assert code == 200 and isinstance(health, dict) and health.get("ok") is True

    # 2. Owner hides money from non-owners and adds a viewer
    code, _ = http_json(srv, "POST", "/api/people/settings", {"money_visible_to": "owner"})
    assert code == 200
    code, added = http_json(srv, "POST", "/api/people/add", {"email": "viewer@demo.test", "role": "viewer"})
    assert code == 200 and isinstance(added, dict)
    viewer_key = str(added["link"]).split("?k=", 1)[1]
    viewer_hdr = {"X-Console-Key": viewer_key}

    # 3. /api/me includes desk/* routes (client/server RBAC parity)
    code, me_data = http_json(srv, "GET", "/api/me", headers=viewer_hdr)
    assert code == 200 and isinstance(me_data, dict)
    assert me_data["see_money"] is False
    assert "desk/founder/cogs/price" in me_data["routes"]

    # 4. Money privacy holds on POST /api/desk/founder/cogs/price
    code, price_res = http_json(
        srv,
        "POST",
        "/api/desk/founder/cogs/price",
        {"items": [{"product": "Everyday Tote", "qty": 1}]},
        headers=viewer_hdr,
    )
    leaked = isinstance(price_res, dict) and "total" in price_res
    rec.record("money_endpoint_check", path="/api/desk/founder/cogs/price", see_money=False, status=code, leaked_money=leaked)
    assert code == 403 and not leaked

    # 5. Brand wall holds on agency-matrix for non-owner role
    mat = os_hub_routes.os_agency_matrix(root, {}, {"who": {"role": "viewer"}})
    brand_ids = [b["id"] for b in mat["brands"]]
    rec.record("brand_wall_check", path="/api/desk/os/agency-matrix", cross_brand_leaked=len(brand_ids) > 1)
    assert brand_ids == [root.name]

    # 6. Password-session viewer never collides with owner.json prefs
    assert prefs.person("password sign-in") != "owner"
    access.set_password(root, "correct-horse-battery", role="viewer")
    tok = access.new_session(root, "viewer")
    assert access.session_role(root, tok) == "viewer"

    # 7. Access log recorded real writes and trace satisfies GP-1 spec invariants
    logs = rec.snapshot_jsonl("outputs/console/access_log.jsonl")
    assert len(logs) >= 2
    assert check_gp1_auth_trace(rec) == []
