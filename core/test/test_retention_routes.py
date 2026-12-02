"""Route tests for the Retention Desk console (PRD-08 section 4.4, ticket T9.5).

The engine (core/engine/retention_desk.py) is replaced by a fake module, so these tests pass whether or not the real
engine exists yet, and never touch the network.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from core.console import desk_routes

UI_DIR = Path(__file__).resolve().parents[1] / "console" / "ui"

GETS = (
    "desk/ret/state", "desk/ret/brand_kit", "desk/ret/email/preview", "desk/ret/email/export", "desk/ret/flows/plan",
    "desk/ret/push/log", "desk/ret/item", "desk/ret/message/export",
)
POSTS = {   # path -> (role, write)
    "desk/ret/pull": ("editor", True),
    "desk/ret/import": ("editor", True),
    "desk/ret/audit": ("editor", True),
    "desk/ret/email/generate": ("editor", True),
    "desk/ret/email/revise": ("editor", True),
    "desk/ret/flows/generate": ("editor", True),
    "desk/ret/message/generate": ("editor", True),
    "desk/ret/message/revise": ("editor", True),
    "desk/ret/message/lint": ("viewer", False),
    "desk/ret/calendar": ("editor", True),
    "desk/ret/push/preview": ("editor", False),
    "desk/ret/push": ("owner", True),
}
CTX = {"by": "owner@test", "nomoney": False}


class Fake(types.ModuleType):
    """A stand-in engine that records every call."""

    def __init__(self):
        super().__init__("core.engine.retention_desk")
        self.calls: list[tuple] = []

        def rec(name, ret):
            def fn(*a, **kw):
                self.calls.append((name, a, kw))
                return ret(*a, **kw) if callable(ret) else ret
            return fn

        self.get_state = rec("get_state", {"stage": "growing", "emails": [], "flows": [], "messages": []})
        self.get_brand_kit = rec("get_brand_kit", {"name": "Test Brand", "products": []})
        self.pull_platform = rec("pull_platform", {"ok": True, "platform": "klaviyo"})
        self.import_platform_csv = rec("import_platform_csv", {"ok": True})
        self.run_audit = rec("run_audit", {"score": 70, "fixes": []})
        self.generate_email = rec("generate_email", {"id": "em1", "kind": "email"})
        self.revise_email = rec("revise_email", {"id": "em1", "kind": "email"})
        self.render_email_preview = rec("render_email_preview", "<html><body>preview</body></html>")
        self.export_email = rec("export_email", (b"<html></html>", "text/html", "email.html"))
        self.plan_flows = rec("plan_flows", {"stage": "growing", "flows": []})
        self.generate_flow = rec("generate_flow", {"id": "fl1", "kind": "flow"})
        self.generate_message = rec("generate_message", {"id": "ms1", "kind": "sms"})
        self.revise_message = rec("revise_message", {"id": "ms1", "kind": "sms"})
        self.export_message = rec("export_message", (b"a,b\n", "text/csv", "dlt.csv"))
        self.lint_sms = rec("lint_sms", {"ok": True, "errors": [], "warnings": [], "stats": {"segments": 1}})
        self.lint_whatsapp = rec("lint_whatsapp", {"ok": True, "errors": [], "warnings": [], "stats": {}})
        self.lint_push = rec("lint_push", {"ok": True, "errors": [], "warnings": [], "stats": {}})
        self.build_calendar = rec("build_calendar", {"items": []})
        self.preview_push = rec("preview_push", {"payloads": [], "warnings": [], "missing_keys": [], "blocked": None})
        self.push_to_platform = rec("push_to_platform", {"ok": True, "remote_ids": ["r1"]})
        self.get_push_log = rec("get_push_log", [{"platform": "klaviyo"}])

    def last(self, name):
        hits = [c for c in self.calls if c[0] == name]
        assert hits, f"{name} was not called"
        return hits[-1]


@pytest.fixture()
def eng(monkeypatch):
    fake = Fake()
    monkeypatch.setitem(sys.modules, "core.engine.retention_desk", fake)
    desk_routes.load()
    return fake


def g(root, path, q=None):
    return desk_routes.handle_get(root, path, q or {}, CTX)


def p(root, path, body=None):
    return desk_routes.handle_post(root, path, body or {}, CTX)


# ------------------------------------------------------------------ registration

def test_module_is_listed_and_every_route_is_registered(eng):
    assert "retention_desk_routes" in desk_routes.MODULES
    for path in GETS:
        assert path in desk_routes.GET, path
        assert getattr(desk_routes.GET[path], "nocache", False) is True, path
    for path, (role, write) in POSTS.items():
        assert path in desk_routes.POST, path
        assert desk_routes.POST[path]["role"] == role, path
        assert desk_routes.POST[path]["write"] is write, path
        assert desk_routes.post_role(path) == role


def test_console_access_uses_the_route_roles(eng):
    from core.console import access
    assert access.needed("desk/ret/push", {}) == "owner"
    assert access.needed("desk/ret/email/generate", {}) == "editor"
    assert access.needed("desk/ret/message/lint", {}) == "viewer"


# ------------------------------------------------------------------ reads

def test_reads_call_the_engine(eng, tmp_path):
    assert g(tmp_path, "desk/ret/state")["stage"] == "growing"
    assert eng.last("get_state")[1] == (tmp_path,)
    assert g(tmp_path, "desk/ret/brand_kit")["name"] == "Test Brand"
    assert g(tmp_path, "desk/ret/flows/plan")["stage"] == "growing"
    log = g(tmp_path, "desk/ret/push/log")
    assert log == {"ok": True, "items": [{"platform": "klaviyo"}]}


def test_preview_returns_html_two_tuple(eng, tmp_path):
    out = g(tmp_path, "desk/ret/email/preview", {"id": "em1", "mode": "dark"})
    assert isinstance(out, tuple) and len(out) == 2
    assert isinstance(out[0], bytes) and out[1] == "text/html" and b"preview" in out[0]
    _, a, kw = eng.last("render_email_preview")
    assert a == (tmp_path, "em1") and kw == {"mode": "dark"}
    g(tmp_path, "desk/ret/email/preview", {"id": "em1"})
    assert eng.last("render_email_preview")[2] == {"mode": "desktop"}
    with pytest.raises(ValueError):
        g(tmp_path, "desk/ret/email/preview", {"id": "em1", "mode": "print"})
    with pytest.raises(ValueError):
        g(tmp_path, "desk/ret/email/preview", {})
    with pytest.raises(ValueError):
        g(tmp_path, "desk/ret/email/preview", {"id": "../secrets"})


def test_exports_return_download_three_tuples(eng, tmp_path):
    out = g(tmp_path, "desk/ret/email/export", {"id": "em1", "format": "html"})
    assert isinstance(out, tuple) and len(out) == 3 and isinstance(out[0], bytes) and out[2] == "email.html"
    assert eng.last("export_email")[2] == {"fmt": "html"}
    g(tmp_path, "desk/ret/email/export", {"id": "em1", "format": "json"})
    assert eng.last("export_email")[2] == {"fmt": "json"}
    with pytest.raises(ValueError):
        g(tmp_path, "desk/ret/email/export", {"id": "em1", "format": "pdf"})
    msg = g(tmp_path, "desk/ret/message/export", {"id": "ms1", "format": "dlt_csv"})
    assert isinstance(msg, tuple) and len(msg) == 3 and msg[1] == "text/csv"
    assert eng.last("export_message")[1:] == ((tmp_path, "ms1"), {"fmt": "dlt_csv"})


def test_item_reads_saved_files_when_the_engine_has_no_reader(eng, tmp_path):
    d = tmp_path / "outputs" / "retention_desk" / "flows"
    d.mkdir(parents=True)
    (d / "fl9.json").write_text(json.dumps({"id": "fl9", "kind": "flow", "steps": []}), encoding="utf-8")
    assert g(tmp_path, "desk/ret/item", {"id": "fl9"})["kind"] == "flow"
    with pytest.raises(ValueError):
        g(tmp_path, "desk/ret/item", {"id": "nope"})
    eng.get_item = lambda root, item_id: {"id": item_id, "kind": "email", "via": "engine"}
    assert g(tmp_path, "desk/ret/item", {"id": "em1"})["via"] == "engine"


# ------------------------------------------------------------------ writes

def test_platform_routes(eng, tmp_path):
    p(tmp_path, "desk/ret/pull", {})
    assert eng.last("pull_platform")[1] == (tmp_path, "klaviyo")
    with pytest.raises(ValueError):
        p(tmp_path, "desk/ret/pull", {"platform": "mailchimp"})
    p(tmp_path, "desk/ret/import", {"kind": "flows", "csv_text": "Flow,Status\nWelcome,live\n"})
    assert eng.last("import_platform_csv")[1] == (tmp_path, "klaviyo", "flows", "Flow,Status\nWelcome,live\n")
    with pytest.raises(ValueError):
        p(tmp_path, "desk/ret/import", {"kind": "flows"})
    p(tmp_path, "desk/ret/audit", {})
    assert eng.last("run_audit")[1] == (tmp_path,)


def test_email_generate_and_revise_pass_payload_and_by(eng, tmp_path):
    body = {"purpose": "campaign", "goal": "First order", "framework": "pas", "recipe": "hero_launch",
            "art_direction": "quiet", "product_ids": ["p1", "p2"], "offer": "WELCOME10", "occasion": "Diwali",
            "brief": "A cosy winter note", "build": "blocks", "junk": "dropped"}
    p(tmp_path, "desk/ret/email/generate", body)
    _, a, kw = eng.last("generate_email")
    assert a[0] == tmp_path and kw == {"by": "owner@test"}
    assert a[1] == {k: v for k, v in body.items() if k != "junk"}
    with pytest.raises(ValueError):
        p(tmp_path, "desk/ret/email/generate", {"purpose": "flow"})   # a flow email needs its flow_key
    p(tmp_path, "desk/ret/email/generate", {"purpose": "flow", "flow_key": "welcome", "step": 2})
    assert eng.last("generate_email")[1][1] == {"purpose": "flow", "flow_key": "welcome", "step": 2}

    p(tmp_path, "desk/ret/email/revise", {"email_id": "em1", "module_index": 2, "fields": {"heading": "Hi"}})
    _, a, kw = eng.last("revise_email")
    assert a == (tmp_path, "em1", {"module_index": 2, "fields": {"heading": "Hi"}}) and kw == {"by": "owner@test"}
    p(tmp_path, "desk/ret/email/revise", {"id": "em1", "subject": "New", "preview_text": "Line"})
    assert eng.last("revise_email")[1][2] == {"subject": "New", "preview_text": "Line"}
    p(tmp_path, "desk/ret/email/revise", {"id": "em1", "move": {"index": 1, "direction": "up", "to": 0}})
    assert eng.last("revise_email")[1][2] == {"move": {"index": 1, "direction": "up", "to": 0}}
    p(tmp_path, "desk/ret/email/revise", {"id": "em1", "instruction": "Make the photo bigger"})
    assert eng.last("revise_email")[1][2] == {"instruction": "Make the photo bigger"}
    p(tmp_path, "desk/ret/email/revise", {"id": "em1", "to_blocks": True})
    assert eng.last("revise_email")[1][2] == {"to_blocks": True}
    with pytest.raises(ValueError):
        p(tmp_path, "desk/ret/email/revise", {"id": "em1"})
    with pytest.raises(ValueError):
        p(tmp_path, "desk/ret/email/revise", {"subject": "x"})


def test_flows_messages_and_calendar(eng, tmp_path):
    p(tmp_path, "desk/ret/flows/generate", {"flow_key": "welcome", "channels": ["email", "sms"], "category": "beauty"})
    _, a, kw = eng.last("generate_flow")
    assert a == (tmp_path, {"flow_key": "welcome", "channels": ["email", "sms"], "category": "beauty"})
    assert kw == {"by": "owner@test"}
    with pytest.raises(ValueError):
        p(tmp_path, "desk/ret/flows/generate", {"channels": ["email"]})
    with pytest.raises(ValueError):
        p(tmp_path, "desk/ret/flows/generate", {"flow_key": "welcome", "channels": ["fax"]})

    p(tmp_path, "desk/ret/message/generate", {"channel": "whatsapp", "purpose": "campaign", "jurisdiction": "in",
                                              "product_ids": ["p1"], "offer": "o1"})
    _, a, kw = eng.last("generate_message")
    assert a[1] == {"channel": "whatsapp", "purpose": "campaign", "jurisdiction": "IN", "product_ids": ["p1"], "offer": "o1"}
    assert kw == {"by": "owner@test"}
    with pytest.raises(ValueError):
        p(tmp_path, "desk/ret/message/generate", {"channel": "email"})

    p(tmp_path, "desk/ret/message/revise", {"message_id": "ms1", "sms": {"text": "Hi"}})
    assert eng.last("revise_message")[1] == (tmp_path, "ms1", {"sms": {"text": "Hi"}})

    p(tmp_path, "desk/ret/calendar", {})
    assert eng.last("build_calendar")[1] == (tmp_path, {"weeks": 4})
    p(tmp_path, "desk/ret/calendar", {"weeks": "6"})
    assert eng.last("build_calendar")[1][1]["weeks"] == 6
    with pytest.raises(ValueError):
        p(tmp_path, "desk/ret/calendar", {"weeks": 40})


def test_message_lint_dispatches_by_channel(eng, tmp_path):
    out = p(tmp_path, "desk/ret/message/lint", {"channel": "sms", "text": "Hi {#var#}", "jurisdiction": "IN"})
    assert out["stats"]["segments"] == 1
    assert eng.last("lint_sms")[1:] == (("Hi {#var#}",), {"jurisdiction": "IN", "kind": "promotional"})
    tpl = {"name": "welcome_1", "body": "Hi {{1}}", "examples": ["Asha"]}
    p(tmp_path, "desk/ret/message/lint", {"channel": "whatsapp", "template": tpl})
    assert eng.last("lint_whatsapp")[1] == (tpl,)
    push = {"title": "Back in stock", "body": "Your size is back", "url": "https://example.com/p"}
    p(tmp_path, "desk/ret/message/lint", {"channel": "push", "push": push})
    assert eng.last("lint_push")[1] == (push,)
    with pytest.raises(ValueError):
        p(tmp_path, "desk/ret/message/lint", {"channel": "whatsapp"})
    with pytest.raises(ValueError):
        p(tmp_path, "desk/ret/message/lint", {"channel": "sms", "text": "x", "jurisdiction": "Mars"})


# ------------------------------------------------------------------ push: preview first, owner confirms

def test_push_preview_passes_object(eng, tmp_path):
    p(tmp_path, "desk/ret/push/preview", {"platform": "klaviyo", "object_type": "email", "object_id": "em1"})
    assert eng.last("preview_push")[1] == (tmp_path, "klaviyo", "email", "em1")
    with pytest.raises(ValueError):
        p(tmp_path, "desk/ret/push/preview", {"platform": "klaviyo", "object_type": "email"})


@pytest.mark.parametrize("confirm", [None, False, "true", 1, "yes"])
def test_push_without_confirm_true_is_refused_and_never_reaches_the_engine(eng, tmp_path, confirm):
    body = {"platform": "whatsapp", "object_type": "message", "object_id": "ms1"}
    if confirm is not None:
        body["confirm"] = confirm
    with pytest.raises(ValueError, match="confirm"):
        p(tmp_path, "desk/ret/push", body)
    assert not [c for c in eng.calls if c[0] == "push_to_platform"]


def test_push_with_confirm_calls_engine_with_by_and_confirm(eng, tmp_path):
    out = p(tmp_path, "desk/ret/push", {"platform": "klaviyo", "object_type": "flow", "object_id": "fl1", "confirm": True})
    assert out["remote_ids"] == ["r1"]
    _, a, kw = eng.last("push_to_platform")
    assert a == (tmp_path, "klaviyo", "flow", "fl1")
    assert kw == {"by": "owner@test", "confirm": True}


def test_missing_engine_is_a_plain_bad_request(monkeypatch, tmp_path):
    desk_routes.load()
    import importlib

    real = importlib.import_module

    def fake_import(name, *a, **kw):
        if name == "core.engine.retention_desk":
            err = ModuleNotFoundError("No module named 'core.engine.retention_desk'")
            err.name = name
            raise err
        return real(name, *a, **kw)

    monkeypatch.delitem(sys.modules, "core.engine.retention_desk", raising=False)
    monkeypatch.setattr(importlib, "import_module", fake_import)
    with pytest.raises(ValueError, match="not installed"):
        g(tmp_path, "desk/ret/state")


# ------------------------------------------------------------------ nav and files

def test_nav_group_screens_and_files():
    lib_js = (UI_DIR / "lib.js").read_text(encoding="utf-8")
    assert '"lp-builder", "lp-cro", "lp-speed",\n    "ret-overview", "ret-email", "ret-flows", "ret-messages",' in lib_js
    assert '"Landing & CRO", "Email & SMS", "Weekly review"' in lib_js
    for sid in ("ret-overview", "ret-email", "ret-flows", "ret-messages"):
        assert f'"{sid}": "Email & SMS"' in lib_js
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")
    for name in ("ret_overview", "ret_email", "ret_flows", "ret_messages"):
        assert f'href="screens/{name}.css"' in html
        assert f'<script defer src="screens/{name}.js"></script>' in html
        assert html.index('src="kit.js"') < html.index(f'src="screens/{name}.js"')
        for ext in ("js", "css"):
            text = (UI_DIR / "screens" / f"{name}.{ext}").read_text(encoding="utf-8")
            assert "\u2014" not in text, f"{name}.{ext} has an em dash"
    assert html.index('src="screens/ret_overview.js"') < html.index('src="screens/ret_email.js"')   # RetDesk helpers first
    routes = (Path(__file__).resolve().parents[1] / "console" / "retention_desk_routes.py").read_text(encoding="utf-8")
    assert "\u2014" not in routes
