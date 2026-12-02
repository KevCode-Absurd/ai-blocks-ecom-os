"""Retention Desk platform connectors (core/connect/messaging_platforms.py). Fake transports only: no network."""

from __future__ import annotations

import copy
import csv
import io
import json
import logging
from urllib.parse import urlsplit

import pytest

from core.connect import messaging_platforms as mp

KLAVIYO_KEY = "pk_testklaviyo0123456789abcdef"
WA_TOKEN = "EAAtestwhatsapptoken0123456789"
WABA_ID = "998877665544"
OS_APP_ID = "1b2c3d4e-0000-4000-8000-abcdefabcdef"
OS_KEY = "os_v2_app_testonesignalkey012345"
SECRETS = (KLAVIYO_KEY, WA_TOKEN, WABA_ID, OS_APP_ID, OS_KEY)


# ------------------------------------------------------------------ fixtures

def _brand(tmp_path, keys=True, settings=None, brand_yaml=None):
    root = tmp_path / "test-brand"
    (root / "outputs" / "retention_desk").mkdir(parents=True)
    if keys:
        (root / ".env").write_text(
            f"KLAVIYO_PRIVATE_API_KEY={KLAVIYO_KEY}\nWHATSAPP_TOKEN={WA_TOKEN}\n"
            f"WHATSAPP_BUSINESS_ACCOUNT_ID={WABA_ID}\nONESIGNAL_APP_ID={OS_APP_ID}\nONESIGNAL_API_KEY=\"{OS_KEY}\"\n",
            encoding="utf-8")
    s = {"klaviyo": {"default_list_ids": ["LIST1"], "from_email": "hello@example.com", "from_label": "Test Brand",
                     "metric_ids": {"Started Checkout": "MET_SC"}}}
    if settings is not None:
        s = settings
    (root / "outputs" / "retention_desk" / "settings.json").write_text(json.dumps(s), encoding="utf-8")
    if brand_yaml:
        (root / "brand.yaml").write_text(brand_yaml, encoding="utf-8")
    return root


def _email(**kw):
    e = {"id": "em1", "kind": "email", "name": "Spring note", "purpose": "campaign", "subject": "New in this week",
         "preview_text": "Three picks we think you will like", "html": "<html><body><p>Hi</p></body></html>",
         "text_version": "Hi", "modules": []}
    e.update(kw)
    return e


def _wa(**kw):
    w = {"name": "back_in_stock", "category": "marketing", "language": "en", "header": "Back in stock",
         "body": "Hi {{1}}, your pick is back. Use code {{2}} today.", "footer": "Reply STOP to opt out",
         "buttons": [{"type": "url", "text": "Shop now", "url": "https://example.com/shop"},
                     {"type": "quick_reply", "text": "Stop promos"}],
         "examples": {"body": ["Asha", "SAVE10"]}}
    w.update(kw)
    return {"id": "wa1", "kind": "whatsapp", "purpose": "campaign", "whatsapp": w}


def _push(**kw):
    p = {"title": "Back in stock", "body": "Your saved pick is here again.", "url": "https://example.com/p/1"}
    p.update(kw)
    return {"id": "pu1", "kind": "push", "purpose": "campaign", "push": p}


def _flow(with_messages=True, trigger=None):
    steps = [
        {"index": 1, "delay_hours": 1, "delay_from": "trigger", "channel": "email", "goal": "remind",
         "condition": None, "message_ref": {"kind": "email", "id": "fe1"}},
        {"index": 2, "delay_hours": 24, "delay_from": "previous", "channel": "sms", "goal": "nudge",
         "condition": None, "message_ref": {"kind": "sms", "id": "fs2"}},
        {"index": 3, "delay_hours": 48, "delay_from": "trigger", "channel": "email", "goal": "last call",
         "condition": "has not placed order", "message_ref": {"kind": "email", "id": "fe3"}},
        {"index": 4, "delay_hours": 0, "delay_from": "previous", "channel": "whatsapp", "goal": "ping",
         "condition": None, "message_ref": {"kind": "whatsapp", "id": "fw4"}},
    ]
    if with_messages:
        steps[0]["message"] = _email(id="fe1", purpose="flow", name="Checkout 1", subject="You left this")
        steps[1]["message"] = {"id": "fs2", "kind": "sms", "purpose": "flow", "sms": {"text": "Test Brand: still there?"}}
        steps[2]["message"] = _email(id="fe3", purpose="flow", name="Checkout 3", subject="Last call")
        steps[3]["message"] = {**_wa(), "id": "fw4"}
    return {"id": "fl1", "kind": "flow", "flow_key": "abandoned_checkout", "name": "Abandoned checkout",
            "trigger": trigger or {"type": "metric", "metric": "Started Checkout"},
            "filters": ["Placed Order zero times since starting this flow"], "exit_conditions": ["Placed Order"],
            "stage": "growing", "steps": steps}


class Fake:
    """Records every call. `routes` maps (METHOD, path) to a list of (status, json) answers used in turn."""

    def __init__(self, routes=None, default=(200, {})):
        self.routes = {k: list(v) for k, v in (routes or {}).items()}
        self.default = default
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "body": copy.deepcopy(body)})
        path = urlsplit(url).path
        for key in ((method, url), (method, path)):
            if key in self.routes and self.routes[key]:
                ans = self.routes[key]
                return ans.pop(0) if len(ans) > 1 else ans[0]
        return self.default


def _no_leak(*things):
    for t in things:
        text = t if isinstance(t, str) else json.dumps(t, default=str)
        for s in SECRETS:
            assert s not in text, "a key value leaked"
        assert "authorization" not in text.lower(), "an auth header leaked"


# ------------------------------------------------------------------ payload shapes (pure)

def test_pinned_revision_and_flow_support():
    assert mp.KLAVIYO_REVISION == "2026-07-15"
    assert mp.KLAVIYO_FLOW_API is True
    assert mp.WHATSAPP_GRAPH_VERSION.startswith("v")


def test_klaviyo_email_campaign_payloads():
    s = {"klaviyo": {"default_list_ids": ["LIST1"], "excluded_list_ids": ["SUP"], "from_email": "hi@example.com",
                     "from_label": "Test Brand", "reply_to_email": "care@example.com"}}
    obj = _email()
    before = copy.deepcopy(obj)
    r = mp.build_payloads("klaviyo", obj, {"name": "Test Brand"}, settings=s)
    assert obj == before, "build_payloads must not change its input"
    assert r["blocked"] is None
    assert [c["key"] for c in r["calls"]] == ["template", "campaign", "assign_template"]
    tpl, camp, assign = r["calls"]
    assert (tpl["method"], tpl["path"]) == ("POST", "/api/templates")
    assert tpl["json"]["data"]["type"] == "template"
    a = tpl["json"]["data"]["attributes"]
    assert a["editor_type"] == "CODE" and a["html"].startswith("<html>") and a["text"] == "Hi"
    assert camp["path"] == "/api/campaigns" and camp["url"] == "https://a.klaviyo.com/api/campaigns"
    ca = camp["json"]["data"]["attributes"]
    assert ca["audiences"] == {"included": ["LIST1"], "excluded": ["SUP"]}
    assert "send_strategy" not in ca and "send_options" not in ca
    d = ca["campaign-messages"]["data"][0]
    assert d["type"] == "campaign-message"
    assert d["attributes"]["definition"]["channel"] == "email"
    assert d["attributes"]["definition"]["content"] == {
        "subject": "New in this week", "preview_text": "Three picks we think you will like",
        "from_email": "hi@example.com", "from_label": "Test Brand", "reply_to_email": "care@example.com"}
    assert assign["path"] == "/api/campaign-message-assign-template"
    assert assign["json"]["data"]["id"] == "$ref:campaign_message_id"
    assert assign["json"]["data"]["relationships"]["template"]["data"] == {"type": "template", "id": "$ref:template_id"}
    assert any("draft" in w for w in r["warnings"])
    assert r["payload_hash"] == mp.build_payloads("klaviyo", obj, {"name": "Test Brand"}, settings=s)["payload_hash"]
    assert not any("send" in c["path"] for c in r["calls"])


def test_klaviyo_flow_email_is_template_only():
    r = mp.build_payloads("klaviyo", _email(purpose="flow"), settings={"klaviyo": {"default_list_ids": ["L"]}})
    assert [c["key"] for c in r["calls"]] == ["template"]
    assert any("flow step" in w for w in r["warnings"])


def test_klaviyo_sms_campaign_payload():
    msg = {"id": "s1", "kind": "sms", "purpose": "campaign", "jurisdiction": "US", "name": "Restock SMS",
           "sms": {"text": "Test Brand: it is back. Reply STOP to opt out."}}
    r = mp.build_payloads("klaviyo", msg, settings={"klaviyo": {"default_list_ids": ["L"], "sms_list_ids": ["SMSL"]}})
    assert r["blocked"] is None and len(r["calls"]) == 1
    a = r["calls"][0]["json"]["data"]["attributes"]
    assert a["audiences"]["included"] == ["SMSL"]
    d = a["campaign-messages"]["data"][0]["attributes"]["definition"]
    assert d["channel"] == "sms" and d["content"] == {"body": "Test Brand: it is back. Reply STOP to opt out."}
    assert set(d["render_options"]) == {"shorten_links", "add_org_prefix", "add_info_link", "add_opt_out_language"}


@pytest.mark.parametrize("platform,obj,settings,needle", [
    ("klaviyo", _email(), {"klaviyo": {"default_list_ids": []}}, "no default list set for draft campaigns"),
    ("klaviyo", _email(html=""), {"klaviyo": {"default_list_ids": ["L"]}}, "no html"),
    ("klaviyo", _email(subject=""), {"klaviyo": {"default_list_ids": ["L"]}}, "no subject"),
    ("klaviyo", _wa(), None, "klaviyo takes emails"),
    ("klaviyo", {"id": "s", "kind": "sms", "sms": {"text": ""}}, {"klaviyo": {"default_list_ids": ["L"]}}, "no text"),
    ("whatsapp", _wa(examples={"body": ["Asha"]}), None, "whatsapp needs an example for {{2}}"),
    ("whatsapp", _wa(body="{{1}} is back for you"), None, "start or end"),
    ("whatsapp", _wa(name="Back In Stock"), None, "lowercase"),
    ("whatsapp", _wa(category="promo"), None, "category"),
    ("whatsapp", _wa(footer="x" * 61), None, "footer is over 60"),
    ("whatsapp", _wa(buttons=[{"type": "url", "text": "A", "url": "https://a.com"},
                             {"type": "url", "text": "B", "url": "https://b.com"},
                             {"type": "url", "text": "C", "url": "https://c.com"}]), None, "too many"),
    ("whatsapp", _email(), None, "only whatsapp"),
    ("onesignal", _push(body=""), None, "no body"),
    ("onesignal", _push(url="http://example.com"), None, "https"),
    ("onesignal", _wa(), None, "only push"),
    ("nowhere", _email(), None, "unknown platform"),
])
def test_blocked_reasons(platform, obj, settings, needle):
    r = mp.build_payloads(platform, obj, settings=settings)
    assert r["blocked"] and needle in r["blocked"].lower(), r["blocked"]
    assert r["calls"] == []


def test_whatsapp_payload():
    r = mp.build_payloads("whatsapp", _wa(header="Hi {{1}}", examples={"header": ["Asha"], "body": ["Asha", "SAVE10"]}))
    assert r["blocked"] is None
    c = r["calls"][0]
    assert c["method"] == "POST" and c["path"] == f"/{mp.WHATSAPP_GRAPH_VERSION}/{{WABA_ID}}/message_templates"
    j = c["json"]
    assert (j["name"], j["language"], j["category"], j["parameter_format"]) == ("back_in_stock", "en", "MARKETING",
                                                                              "positional")
    types = [x["type"] for x in j["components"]]
    assert types == ["HEADER", "BODY", "FOOTER", "BUTTONS"]
    assert j["components"][0] == {"type": "HEADER", "format": "TEXT", "text": "Hi {{1}}",
                                  "example": {"header_text": ["Asha"]}}
    assert j["components"][1]["example"] == {"body_text": [["Asha", "SAVE10"]]}
    assert j["components"][3]["buttons"] == [{"type": "URL", "text": "Shop now", "url": "https://example.com/shop"},
                                             {"type": "QUICK_REPLY", "text": "Stop promos"}]
    v = mp.build_payloads("whatsapp", _wa(), settings={"whatsapp": {"graph_version": "v27.0"}})
    assert v["calls"][0]["path"].startswith("/v27.0/")


def test_whatsapp_examples_as_numbered_map():
    r = mp.build_payloads("whatsapp", _wa(examples={"1": "Asha", "2": "SAVE10"}))
    assert r["blocked"] is None
    assert r["calls"][0]["json"]["components"][1]["example"] == {"body_text": [["Asha", "SAVE10"]]}


def test_onesignal_payload():
    r = mp.build_payloads("onesignal", _push(), {"store_url": "https://example.com"})
    assert r["blocked"] is None
    c = r["calls"][0]
    assert c["url"] == "https://api.onesignal.com/templates"
    assert c["json"] == {"app_id": "{ONESIGNAL_APP_ID}", "name": "Back in stock",
                         "contents": {"en": "Your saved pick is here again."}, "headings": {"en": "Back in stock"},
                         "url": "https://example.com/p/1"}
    assert "notifications" not in c["url"]


def test_flow_payload_with_flow_api():
    s = {"klaviyo": {"from_email": "hi@example.com", "metric_ids": {"Started Checkout": "MET_SC"}}}
    flow = _flow()
    r = mp.build_payloads("klaviyo", flow, {"name": "Test Brand"}, settings=s)
    assert r["blocked"] is None and r["flow_spec"] is None
    assert [c["key"] for c in r["calls"]] == ["template_step_1", "template_step_3", "flow"]
    f = r["calls"][-1]
    assert f["path"] == "/api/flows"
    d = f["json"]["data"]["attributes"]["definition"]
    assert d["triggers"] == [{"type": "metric", "id": "MET_SC", "trigger_filter": None}]
    acts = {a["temporary_id"]: a for a in d["actions"]}
    assert d["entry_action_id"] == "delay_1"
    # chain: delay 1h -> email 1 -> delay 24h (1 day) -> sms 2 -> delay 23h (48 from trigger) -> email 3 -> end
    order, cur = [], d["entry_action_id"]
    while cur:
        order.append(cur)
        cur = acts[cur]["links"]["next"]
    assert order == ["delay_1", "email_1", "delay_2", "sms_2", "delay_3", "email_3"]
    assert acts["delay_1"]["data"]["unit"] == "hours" and acts["delay_1"]["data"]["value"] == 1
    assert acts["delay_2"]["data"] == {"unit": "days", "value": 1, "secondary_value": 0, "timezone": "profile"}
    assert acts["delay_3"]["data"]["value"] == 23
    assert acts["email_1"]["data"]["message"]["template_id"] == "$ref:template_id_step_1"
    assert acts["email_1"]["data"]["message"]["subject_line"] == "You left this"
    assert all(a["data"]["status"] == "draft" for a in d["actions"] if a["type"].startswith("send-"))
    assert acts["sms_2"]["data"]["message"]["body"] == "Test Brand: still there?"
    joined = " ".join(r["warnings"])
    assert "Step 3 has a condition" in joined and "Step 4 is a whatsapp message" in joined
    assert "flow filters" in joined


def test_flow_payload_without_flow_api():
    s = {"klaviyo": {"flow_api": False, "metric_ids": {"Started Checkout": "MET_SC"}}}
    r = mp.build_payloads("klaviyo", _flow(), settings=s)
    assert r["blocked"] is None
    assert [c["key"] for c in r["calls"]] == ["template_step_1", "template_step_3"]
    assert any("cannot create flows" in w and "flow spec file" in w for w in r["warnings"])
    spec = r["flow_spec"]
    assert [st["step"] for st in spec["steps"]] == [1, 2, 3, 4]
    assert spec["steps"][0]["template_ref"] == "template_id_step_1"
    assert spec["steps"][3]["skipped_in_klaviyo"] is True


def test_flow_payload_without_trigger_id_falls_back():
    r = mp.build_payloads("klaviyo", _flow(), settings={"klaviyo": {"metric_ids": {}}})
    assert r["blocked"] is None and r["flow_spec"] is not None
    assert [c["key"] for c in r["calls"]] == ["template_step_1", "template_step_3"]
    assert any("Started Checkout" in w and "Pull Klaviyo" in w for w in r["warnings"])


def test_flow_list_trigger_uses_welcome_list():
    r = mp.build_payloads("klaviyo", _flow(trigger={"type": "list", "metric": "Subscribed to List"}),
                          settings={"klaviyo": {"welcome_list_id": "WEL"}})
    d = r["calls"][-1]["json"]["data"]["attributes"]["definition"]
    assert d["triggers"] == [{"type": "list", "id": "WEL"}]


def test_flow_without_messages_is_blocked():
    r = mp.build_payloads("klaviyo", _flow(with_messages=False), settings={})
    assert r["blocked"] == "Step 1 has no message yet. Generate the flow's messages first."


# ------------------------------------------------------------------ push

def _klaviyo_routes():
    return {
        ("POST", "/api/templates"): [(201, {"data": {"type": "template", "id": "TPL1"}}),
                                     (201, {"data": {"type": "template", "id": "TPL2"}})],
        ("POST", "/api/campaigns"): [(201, {"data": {"type": "campaign", "id": "CMP1", "relationships": {
            "campaign-messages": {"data": [{"type": "campaign-message", "id": "MSG1"}]}}}})],
        ("POST", "/api/campaign-message-assign-template"): [(200, {"data": {"type": "campaign-message", "id": "MSG1"}})],
        ("POST", "/api/flows"): [(201, {"data": {"type": "flow", "id": "FLW1"}})],
    }


def test_push_email_to_draft_campaign_threads_ids(tmp_path):
    root = _brand(tmp_path)
    fake = Fake(_klaviyo_routes())
    r = mp.push(root, "klaviyo", _email(), brand_kit={"name": "Test Brand"}, transport=fake, sleep=lambda s: None)
    assert r["ok"] is True, r
    assert [c["url"] for c in fake.calls] == ["https://a.klaviyo.com/api/templates", "https://a.klaviyo.com/api/campaigns",
                                              "https://a.klaviyo.com/api/campaign-message-assign-template"]
    h = fake.calls[0]["headers"]
    assert h["revision"] == mp.KLAVIYO_REVISION and h["Authorization"] == f"Klaviyo-API-Key {KLAVIYO_KEY}"
    assign = fake.calls[2]["body"]["data"]
    assert assign["id"] == "MSG1" and assign["relationships"]["template"]["data"]["id"] == "TPL1"
    assert r["remote_ids"] == {"template_id": "TPL1", "campaign_id": "CMP1", "campaign_message_id": "MSG1"}
    assert r["links"]["campaign"].endswith("/campaign/CMP1/wizard")
    assert r["links"]["template"].endswith("/template/TPL1/edit")
    assert [c["status"] for c in r["calls"]] == [201, 201, 200]
    assert [c["remote_id"] for c in r["calls"]] == ["TPL1", "CMP1", None]
    assert len(r["payload_hash"]) == 64
    _no_leak(r)


def test_push_flow_with_flow_api_resolves_steps_from_disk(tmp_path):
    root = _brand(tmp_path)
    base = root / "outputs" / "retention_desk"
    (base / "emails").mkdir()
    (base / "messages").mkdir()
    full = _flow()
    for st in full["steps"]:
        m = st["message"]
        folder = "emails" if m["kind"] == "email" else "messages"
        (base / folder / f"{m['id']}.json").write_text(json.dumps(m), encoding="utf-8")
    fake = Fake(_klaviyo_routes())
    r = mp.push(root, "klaviyo", _flow(with_messages=False), transport=fake, sleep=lambda s: None)
    assert r["ok"] is True, r
    assert [urlsplit(c["url"]).path for c in fake.calls] == ["/api/templates", "/api/templates", "/api/flows"]
    acts = {a["temporary_id"]: a for a in fake.calls[2]["body"]["data"]["attributes"]["definition"]["actions"]}
    assert acts["email_1"]["data"]["message"]["template_id"] == "TPL1"
    assert acts["email_3"]["data"]["message"]["template_id"] == "TPL2"
    assert r["remote_ids"]["flow_id"] == "FLW1"
    assert r["links"]["flow"].endswith("/flow/FLW1/edit")
    assert r["flow_spec_file"] is None
    _no_leak(r)


def test_push_flow_without_flow_api_writes_spec(tmp_path):
    root = _brand(tmp_path, settings={"klaviyo": {"flow_api": False, "metric_ids": {"Started Checkout": "M"}}})
    fake = Fake(_klaviyo_routes())
    r = mp.push(root, "klaviyo", _flow(), transport=fake, sleep=lambda s: None)
    assert r["ok"] is True
    assert [urlsplit(c["url"]).path for c in fake.calls] == ["/api/templates", "/api/templates"]
    assert r["flow_spec_file"] == "outputs/retention_desk/platform/klaviyo_flow_spec_fl1.json"
    spec = json.loads((root / r["flow_spec_file"]).read_text(encoding="utf-8"))
    assert spec["steps"][0]["template_id"] == "TPL1" and spec["steps"][2]["template_id"] == "TPL2"
    assert any("cannot create flows" in w for w in r["warnings"])


def test_push_metric_id_from_last_pull(tmp_path):
    root = _brand(tmp_path, settings={"klaviyo": {}})
    snap = {"metrics": {"by_name": {"Started Checkout": "FROM_PULL"}}}
    (root / "outputs" / "retention_desk" / "platform").mkdir()
    (root / "outputs" / "retention_desk" / "platform" / "klaviyo_snapshot.json").write_text(json.dumps(snap))
    pre = mp.preview(root, "klaviyo", _flow())
    trig = pre["calls"][-1]["json"]["data"]["attributes"]["definition"]["triggers"][0]
    assert trig["id"] == "FROM_PULL"


def test_push_whatsapp(tmp_path):
    root = _brand(tmp_path)
    fake = Fake({("POST", f"/{mp.WHATSAPP_GRAPH_VERSION}/{WABA_ID}/message_templates"):
                 [(200, {"id": "WAT1", "status": "PENDING", "category": "MARKETING"})]})
    r = mp.push(root, "whatsapp", _wa(), transport=fake, sleep=lambda s: None)
    assert r["ok"] is True, r
    assert fake.calls[0]["url"] == f"https://graph.facebook.com/{mp.WHATSAPP_GRAPH_VERSION}/{WABA_ID}/message_templates"
    assert fake.calls[0]["headers"]["Authorization"] == f"Bearer {WA_TOKEN}"
    assert r["remote_ids"] == {"whatsapp_template_id": "WAT1", "whatsapp_status": "PENDING"}
    assert r["calls"][0]["path"].endswith("/{WABA_ID}/message_templates")
    assert "/messages" not in fake.calls[0]["url"].replace("message_templates", "")
    _no_leak(r)


def test_push_onesignal(tmp_path):
    root = _brand(tmp_path)
    fake = Fake({("POST", "/templates"): [(200, {"id": "OST1", "name": "Back in stock"})]})
    r = mp.push(root, "onesignal", _push(), transport=fake, sleep=lambda s: None)
    assert r["ok"] is True
    assert fake.calls[0]["body"]["app_id"] == OS_APP_ID
    assert fake.calls[0]["headers"]["Authorization"] == f"Key {OS_KEY}"
    assert r["remote_ids"] == {"onesignal_template_id": "OST1"}
    _no_leak(r)


def test_push_stops_on_first_error_and_scrubs(tmp_path):
    root = _brand(tmp_path)
    routes = _klaviyo_routes()
    routes[("POST", "/api/campaigns")] = [(400, {"errors": [{"detail": f"bad audience; header was Authorization: "
                                                                     f"Klaviyo-API-Key {KLAVIYO_KEY}"}]})]
    fake = Fake(routes)
    r = mp.push(root, "klaviyo", _email(), transport=fake, sleep=lambda s: None)
    assert r["ok"] is False
    assert len(fake.calls) == 2, "assign-template must not run after the campaign failed"
    assert [c["ok"] for c in r["calls"]] == [True, False]
    assert r["calls"][1]["status"] == 400 and "bad audience" in r["calls"][1]["error"]
    assert r["remote_ids"] == {"template_id": "TPL1"}
    _no_leak(r)


def test_push_transport_exception_is_scrubbed(tmp_path):
    root = _brand(tmp_path)

    def boom(method, url, headers, body):
        raise ConnectionError(f"failed with headers {headers}")

    r = mp.push(root, "klaviyo", _email(), transport=boom, sleep=lambda s: None)
    assert r["ok"] is False and r["calls"][0]["error"]
    _no_leak(r)


def test_push_refused_when_blocked_writes_off_or_keys_missing(tmp_path):
    fake = Fake(_klaviyo_routes())
    root = _brand(tmp_path / "a", settings={"klaviyo": {"default_list_ids": []}})
    r = mp.push(root, "klaviyo", _email(), transport=fake)
    assert r["ok"] is False and "no default list" in r["blocked"].lower()
    root = _brand(tmp_path / "b", settings={"platform_writes": False, "klaviyo": {"default_list_ids": ["L"]}})
    assert "writes are off" in mp.push(root, "klaviyo", _email(), transport=fake)["blocked"]
    root = _brand(tmp_path / "c", brand_yaml="retention:\n  platform_writes: false\n")
    assert "writes are off" in mp.push(root, "klaviyo", _email(), transport=fake)["blocked"]
    root = _brand(tmp_path / "d", keys=False)
    r = mp.push(root, "whatsapp", _wa(), transport=fake)
    assert "WHATSAPP_TOKEN" in r["blocked"] and "WHATSAPP_BUSINESS_ACCOUNT_ID" in r["blocked"]
    assert fake.calls == []


# ------------------------------------------------------------------ pull

def _pull_routes(placed=True):
    B = "https://a.klaviyo.com/api"
    flows1 = {"data": [{"id": "F1", "attributes": {"name": "Welcome", "status": "live", "trigger_type": "Added to List",
                                                    "created": "2026-01-01T00:00:00Z", "updated": "2026-02-01T00:00:00Z"}}],
              "links": {"next": f"{B}/flows?page[cursor]=abc"}}
    flows2 = {"data": [{"id": "F2", "attributes": {"name": "Checkout", "status": "draft", "trigger_type": "Metric"}}],
              "links": {"next": None}}
    metrics = {"data": [{"id": "M0", "attributes": {"name": "Opened Email"}},
                        *([{"id": "MPO", "attributes": {"name": "Placed Order"}}] if placed else [])]}
    flow_rep = {"data": {"type": "flow-values-report", "attributes": {"results": [
        {"groupings": {"flow_id": "F1", "send_channel": "email", "flow_message_id": "a"},
         "statistics": {"recipients": 100, "open_rate": 0.5, "click_rate": 0.1, "conversion_rate": 0.02,
                        "conversion_value": 1000, "revenue_per_recipient": 10, "unsubscribe_rate": 0.001,
                        "spam_complaint_rate": 0.0}},
        {"groupings": {"flow_id": "F1", "send_channel": "email", "flow_message_id": "b"},
         "statistics": {"recipients": 300, "open_rate": 0.3, "click_rate": 0.05, "conversion_rate": 0.01,
                        "conversion_value": 500, "unsubscribe_rate": 0.002, "spam_complaint_rate": 0.0001}}]}}}
    camp_rep = {"data": {"type": "campaign-values-report", "attributes": {"results": [
        {"groupings": {"campaign_id": "C1", "send_channel": "email"},
         "statistics": {"recipients": 1000, "open_rate": 0.4, "click_rate": 0.02, "conversion_rate": 0.005,
                        "conversion_value": 2500}}]}}}
    return {
        ("GET", f"{B}/flows?fields[flow]=name,status,archived,trigger_type,created,updated&page[size]=50"):
            [(429, {"errors": [{"detail": "slow down"}]}), (200, flows1)],
        ("GET", f"{B}/flows?page[cursor]=abc"): [(200, flows2)],
        ("GET", "/api/campaigns"): [(200, {"data": [{"id": "C1", "attributes": {
            "name": "Spring", "status": "Sent", "send_time": "2026-11-01T10:00:00Z"}}]}),
                                    (200, {"data": []})],
        ("GET", "/api/lists"): [(200, {"data": [{"id": "L1", "attributes": {"name": "Newsletter"}}]})],
        ("GET", "/api/lists/L1"): [(200, {"data": {"id": "L1", "attributes": {"profile_count": 5400}}})],
        ("GET", "/api/segments"): [(200, {"data": [{"id": "S1", "attributes": {"name": "Engaged 90"}}]})],
        ("GET", "/api/segments/S1"): [(200, {"data": {"id": "S1", "attributes": {"profile_count": 2100}}})],
        ("GET", "/api/metrics"): [(200, metrics)],
        ("POST", "/api/flow-values-reports"): [(429, {}), (200, flow_rep)] + [(200, flow_rep)],
        ("POST", "/api/campaign-values-reports"): [(200, camp_rep)],
    }


def test_pull_klaviyo_pages_retries_and_writes_snapshot(tmp_path):
    root = _brand(tmp_path)
    slept = []
    fake = Fake(_pull_routes())
    s = mp.pull_klaviyo(root, transport=fake, sleep=slept.append)
    assert slept == [1, 1], "one backoff for the 429 on flows, one on the flow report"
    assert all(c["method"] == "GET" or "values-reports" in c["url"] for c in fake.calls), "read-only calls only"
    snap = json.loads((root / "outputs/retention_desk/platform/klaviyo_snapshot.json").read_text(encoding="utf-8"))
    assert [f["id"] for f in snap["flows"]] == ["F1", "F2"]
    assert snap["flows"][0]["trigger_type"] == "Added to List"
    assert snap["campaigns"][0] == {"id": "C1", "name": "Spring", "channel": "email", "status": "Sent",
                                    "archived": None, "send_time": "2026-11-01T10:00:00Z", "scheduled_at": None,
                                    "created_at": None, "updated_at": None}
    assert snap["lists"][0]["profile_count"] == 5400 and snap["segments"][0]["profile_count"] == 2100
    assert snap["metrics"]["placed_order_id"] == "MPO"
    rep = fake.calls[[i for i, c in enumerate(fake.calls) if "flow-values" in c["url"]][0]]["body"]
    assert rep["data"]["attributes"]["conversion_metric_id"] == "MPO"
    assert rep["data"]["attributes"]["timeframe"] == {"key": "last_30_days"}
    f30 = snap["reports"]["flows"]["last_30_days"][0]
    assert f30["flow_id"] == "F1" and f30["name"] == "Welcome" and f30["recipients"] == 400 and f30["revenue"] == 1500
    assert f30["open_rate"] == pytest.approx(0.35)        # weighted by recipients
    assert f30["revenue_per_recipient"] == pytest.approx(3.75)
    assert snap["totals"]["last_30_days"] == {"flow_revenue": 1500, "campaign_revenue": 2500,
                                               "attributed_revenue": 4000, "email_only_revenue": 4000,
                                               "sms_only_revenue": 0}
    assert snap["email_attributed_revenue"]["value"] == 4000
    assert snap["email_attributed_revenue"]["window"] == "last_30_days"
    assert s["flows"] == 2 and s["live_flows"] == 1 and s["placed_order_metric"] is True
    assert mp.platform_status(root)["klaviyo"]["last_pull"] == snap["pulled_at"]
    _no_leak(s, snap)


def test_pull_without_placed_order_notes_gap(tmp_path):
    root = _brand(tmp_path)
    s = mp.pull_klaviyo(root, transport=Fake(_pull_routes(placed=False)), sleep=lambda x: None)
    assert s["placed_order_metric"] is False
    assert any("Placed Order" in g for g in s["gaps"])
    assert s["email_attributed_revenue"]["value"] is None


def test_pull_without_key_and_failures_are_scrubbed(tmp_path):
    with pytest.raises(mp.PlatformError) as e:
        mp.pull_klaviyo(_brand(tmp_path / "a", keys=False), transport=Fake())
    assert "KLAVIYO_PRIVATE_API_KEY is not in" in str(e.value)
    root = _brand(tmp_path / "b")

    def boom(method, url, headers, body):
        raise RuntimeError(f"socket closed; sent {headers}")

    with pytest.raises(mp.PlatformError) as e:
        mp.pull_klaviyo(root, transport=boom, sleep=lambda x: None)
    assert e.value.__cause__ is None and e.value.__suppress_context__
    _no_leak(str(e.value), repr(e.value))
    fake = Fake({("GET", "/api/flows"): [(401, {"errors": [{"detail": f"bad key {KLAVIYO_KEY}"}]})]})
    with pytest.raises(mp.PlatformError) as e:
        mp.pull_klaviyo(root, transport=fake, sleep=lambda x: None)
    assert "401" in str(e.value)
    _no_leak(str(e.value))


# ------------------------------------------------------------------ CSV import

FLOW_CSV = """Flow Name,Flow ID,Status,Trigger,Message Channel,Recipients,Open Rate,Click Rate,Placed Order Rate,Revenue,Unsubscribe Rate,Spam Complaints Rate
Welcome Series,F1,Live,Added to List,Email,"1,000",45.0%,3.0%,2.0%,"$1,200.50",0.30%,0.01%
Welcome Series,F1,Live,Added to List,SMS,200,,8%,4%,300,1%,0%
Abandoned Checkout,F2,Draft,Started Checkout,Email,500,50%,6%,5%,900,0.2%,0%
"""

CAMPAIGN_CSV = """Campaign Name,Campaign ID,Send Time,Campaign Channel,Total Recipients,Open Rate,Click Rate,Placed Order Rate,Revenue
Spring drop,C1,2026-11-01 10:00,Email,4000,0.38,0.02,0.004,2500
"""


def test_import_klaviyo_csv(tmp_path):
    root = _brand(tmp_path, keys=False)
    s = mp.import_klaviyo_csv(root, "flows", FLOW_CSV)
    assert s["imported"] == {"kind": "flows", "rows": 3, "items": 2}
    snap = json.loads((root / "outputs/retention_desk/platform/klaviyo_snapshot.json").read_text(encoding="utf-8"))
    rows = {r["flow_id"]: r for r in snap["reports"]["flows"]["csv_export"]}
    assert rows["F1"]["recipients"] == 1200 and rows["F1"]["revenue"] == pytest.approx(1500.5)
    assert rows["F1"]["channels"] == ["email", "sms"]
    assert rows["F1"]["open_rate"] == pytest.approx(0.45)   # the SMS row has no open rate
    assert rows["F2"]["click_rate"] == pytest.approx(0.06)
    assert {f["id"]: f["status"] for f in snap["flows"]} == {"F1": "live", "F2": "draft"}
    s2 = mp.import_klaviyo_csv(root, "campaigns", CAMPAIGN_CSV)
    assert s2["source"] == "csv"
    snap = json.loads((root / "outputs/retention_desk/platform/klaviyo_snapshot.json").read_text(encoding="utf-8"))
    assert snap["campaigns"][0]["send_time"] == "2026-11-01 10:00"
    assert snap["reports"]["campaigns"]["csv_export"][0]["open_rate"] == pytest.approx(0.38)
    assert snap["totals"]["csv_export"]["attributed_revenue"] == pytest.approx(4900.5)
    assert snap["email_attributed_revenue"] == {**snap["email_attributed_revenue"], "value": pytest.approx(4900.5),
                                                "window": "csv_export"}
    assert len(snap["flows"]) == 2, "importing campaigns keeps the flows"
    with pytest.raises(ValueError):
        mp.import_klaviyo_csv(root, "lists", FLOW_CSV)
    with pytest.raises(ValueError):
        mp.import_klaviyo_csv(root, "flows", "a,b\n1,2\n")


# ------------------------------------------------------------------ exports

def test_export_dlt_csv():
    msgs = [{"id": "s1", "kind": "sms", "name": "Restock India", "purpose": "campaign", "jurisdiction": "IN",
             "sms": {"text": "Hi {{1}}, {first_name} your pick is back. Code {#var#}. -TSTBRD", "dlt_header": "TSTBRD"}},
            {"id": "s2", "kind": "sms", "purpose": "flow", "flow_key": "abandoned_checkout",
             "sms": {"text": "Your cart is waiting {{1}}"}},
            _wa()]
    data, ctype, fname = mp.export_dlt_csv(msgs)
    assert ctype.startswith("text/csv") and fname.endswith(".csv")
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert len(rows) == 2
    assert rows[0]["template_content"] == "Hi {#var#}, {#var#} your pick is back. Code {#var#}. -TSTBRD"
    assert rows[0]["variable_count"] == "3" and rows[0]["header"] == "TSTBRD"
    assert rows[0]["template_type"] == "Promotional"
    assert rows[1]["template_type"] == "Service Implicit" and "header" in rows[1]["notes"]


def test_export_whatsapp_bsp_json():
    data, ctype, fname = mp.export_whatsapp_bsp_json([_wa(), _wa(examples={}), _push()])
    assert ctype == "application/json" and fname == "whatsapp_templates.json"
    doc = json.loads(data)
    assert len(doc["templates"]) == 2
    t = doc["templates"][0]
    assert t["name"] == "back_in_stock" and t["category"] == "MARKETING" and t["variables"] == [1, 2]
    assert t["header"] == {"format": "TEXT", "text": "Back in stock"}
    assert [c["type"] for c in t["components"]] == ["HEADER", "BODY", "FOOTER", "BUTTONS"]
    assert t["problem"] is None
    assert "example for {{1}}" in doc["templates"][1]["problem"]


# ------------------------------------------------------------------ status

def test_platform_status(tmp_path):
    root = _brand(tmp_path, settings={"platform_writes": True,
                                      "klaviyo": {"default_list_ids": ["L1"], "from_email": "hi@example.com",
                                                  "from_label": "Test Brand", "sms_sender": "+15550001111",
                                                  "api_key": "should-never-show"}})
    s = mp.platform_status(root)
    assert s["klaviyo"]["has_key"] == {"KLAVIYO_PRIVATE_API_KEY": True}
    assert s["whatsapp"]["has_key"] == {"WHATSAPP_TOKEN": True, "WHATSAPP_BUSINESS_ACCOUNT_ID": True}
    assert s["onesignal"]["has_key"] == {"ONESIGNAL_APP_ID": True, "ONESIGNAL_API_KEY": True}
    assert s["klaviyo"]["settings"]["default_list_ids"] == ["L1"]
    assert s["klaviyo"]["settings"]["sms_sender"] == "+15550001111"
    assert "api_key" not in s["klaviyo"]["settings"]
    assert s["klaviyo"]["last_pull"] is None and s["klaviyo"]["revision"] == mp.KLAVIYO_REVISION
    assert s["platform_writes"] is True
    _no_leak(s)
    empty = mp.platform_status(_brand(tmp_path / "none", keys=False))
    assert empty["klaviyo"]["ready"] is False and empty["onesignal"]["has_key"]["ONESIGNAL_API_KEY"] is False


# ------------------------------------------------------------------ nothing leaks, anywhere

def test_no_key_or_auth_header_in_any_output_log_or_error(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    root = _brand(tmp_path)
    outs = []

    def echo(method, url, headers, body):
        # A hostile server that echoes the request back, auth header included.
        return 400, {"errors": [{"detail": f"echo {url} {headers} {json.dumps(body)}"}]}

    for platform, obj in (("klaviyo", _email()), ("klaviyo", _flow()), ("whatsapp", _wa()), ("onesignal", _push())):
        outs.append(mp.preview(root, platform, obj))
        outs.append(mp.push(root, platform, obj, transport=echo, sleep=lambda s: None))
        outs.append(mp.push(root, platform, obj, transport=Fake(_klaviyo_routes(), default=(200, {"id": "X"})),
                            sleep=lambda s: None))
        outs.append(mp.build_payloads(platform, obj))
    outs.append(mp.platform_status(root))
    errors = []
    for transport in (echo, Fake(_pull_routes())):
        try:
            outs.append(mp.pull_klaviyo(root, transport=transport, sleep=lambda s: None))
        except mp.PlatformError as e:
            errors += [str(e), repr(e)]
    assert errors, "the echo pull should have failed"
    outs.append(mp.import_klaviyo_csv(root, "flows", FLOW_CSV))
    outs.append(mp.export_dlt_csv([{"kind": "sms", "sms": {"text": "hi"}}])[0].decode("utf-8-sig"))
    outs.append(mp.export_whatsapp_bsp_json([_wa()])[0].decode("utf-8"))
    for platform, obj in (("klaviyo", _email()), ("whatsapp", _wa()), ("onesignal", _push())):
        outs.append(mp.export_push_plan(root, platform, obj)[0].decode("utf-8"))
    for p in (root / "outputs").rglob("*.json"):
        outs.append(p.read_text(encoding="utf-8"))
    _no_leak(*outs, *errors, caplog.text)
    assert any(c.get("error") for o in outs if isinstance(o, dict) for c in o.get("calls", []) if isinstance(c, dict)
               and "status" in c), "the echo pushes should have recorded scrubbed errors"


def test_connector_route_snapshot_and_push_plan(tmp_path):
    """runtime/klaviyo_via_mcp.md: no key in .env, results from the Klaviyo connector, same snapshot file."""
    root = _brand(tmp_path, keys=False)
    s = mp.save_klaviyo_snapshot(
        root,
        flows=[{"id": "F1", "name": "Welcome", "status": "live", "trigger_type": "Added to List"}],
        campaigns=[{"id": "C1", "name": "Spring", "channel": "sms", "status": "Sent"}],
        lists=[{"id": "L1", "attributes": {"name": "Newsletter", "profile_count": 10}}], segments=[],
        metrics=[{"id": "MPO", "name": "Placed Order"}],
        reports={"flows": {"last_90_days": [{"groupings": {"flow_id": "F1", "send_channel": "email"},
                                             "statistics": {"recipients": 10, "conversion_value": "120.5"}}]},
                 "campaigns": {"last_90_days": [{"groupings": {"campaign_id": "C1", "send_channel": "sms"},
                                                 "statistics": {"recipients": 5, "conversion_value": 30}}]}})
    snap = json.loads((root / "outputs/retention_desk/platform/klaviyo_snapshot.json").read_text(encoding="utf-8"))
    assert snap["source"] == "mcp" and snap["campaigns"][0]["channel"] == "sms"
    assert snap["lists"][0] == {"id": "L1", "name": "Newsletter", "created": None, "updated": None, "profile_count": 10}
    assert snap["totals"]["last_90_days"]["sms_only_revenue"] == 30
    assert s["email_attributed_revenue"]["value"] == pytest.approx(150.5)
    assert s["email_attributed_revenue"]["window"] == "last_90_days"
    data, ctype, fname = mp.export_push_plan(root, "klaviyo", _email())
    plan = json.loads(data)
    assert ctype == "application/json" and fname == "klaviyo_push_plan_em1.json"
    assert plan["blocked"] is None and [c["key"] for c in plan["calls"]] == ["template", "campaign", "assign_template"]
    assert mp.preview(root, "klaviyo", _email())["blocked"].startswith("KLAVIYO_PRIVATE_API_KEY")
    off = _brand(tmp_path / "off", keys=False, settings={"platform_writes": False})
    assert "writes are off" in json.loads(mp.export_push_plan(off, "onesignal", _push())[0])["blocked"]


def test_scrub_removes_keys_and_auth_text():
    t = mp.scrub(f"Authorization: Bearer {WA_TOKEN} and Klaviyo-API-Key {KLAVIYO_KEY} and key {OS_KEY}", [OS_KEY])
    _no_leak(t)
