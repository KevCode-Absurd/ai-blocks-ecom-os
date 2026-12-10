"""PRD 25: one-click setup. Every connection is short steps; saving writes only that flow's keys; nothing comes back."""

import json
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

from core.console import setup_flows as sf


def _brand(tmp_path: Path) -> Path:
    root = tmp_path / "clients" / "b"
    root.mkdir(parents=True)
    (root / ".env").write_text("OTHER_KEY=keep\n", encoding="utf-8")
    return root


def test_every_flow_is_short_steps_with_a_field_and_a_check():
    ids = [f["id"] for f in sf.FLOWS]
    assert len(ids) == len(set(ids)) and {"meta", "shopify", "google", "klaviyo", "whatsapp", "gemini"} <= set(ids)
    for f in sf.FLOWS:
        assert f["steps"] and any(s.get("field") for s in f["steps"]), f["id"]
        assert f["id"] in sf.CHECKS or f["id"] == "google", f["id"]
        for s in f["steps"]:
            assert len(s["title"].split()) <= 6, (f["id"], s["title"])
            assert len(s.get("text", "").split()) <= 14, (f["id"], s["text"])
            assert "—" not in s["title"] + s.get("text", "")
        need = {x["field"]["key"] for x in f["steps"] if x.get("field") and not x["field"]["optional"]}
        assert set(f["keys"]) <= need | {"GSC_SERVICE_ACCOUNT_JSON"}, f["id"]


def test_list_says_connected_or_not_and_never_a_value(tmp_path):
    root = _brand(tmp_path)
    (root / ".env").write_text("GEMINI_API_KEY=secret-value-123\n", encoding="utf-8")
    out = sf.get_list(root, {}, {})
    by = {f["id"]: f for f in out["flows"]}
    assert by["gemini"]["status"] == "connected" and by["openai"]["status"] == "off"
    assert "secret-value-123" not in json.dumps(out)
    flow = sf.get_flow(root, {"id": "gemini"}, {})
    assert flow["filled"] == {"GEMINI_API_KEY": True} and "secret-value-123" not in json.dumps(flow)


def test_save_writes_only_this_flows_keys_keeps_the_rest_and_checks(tmp_path):
    root = _brand(tmp_path)
    calls = []
    res = sf.save(root, "klaviyo", {"KLAVIYO_PRIVATE_API_KEY": "pk_test", "META_ACCESS_TOKEN": "sneaky"})
    env = (root / ".env").read_text(encoding="utf-8")
    assert "KLAVIYO_PRIVATE_API_KEY=pk_test" in env and "OTHER_KEY=keep" in env and "sneaky" not in env
    assert res["saved"] == ["KLAVIYO_PRIVATE_API_KEY"] and "pk_test" not in json.dumps(res)
    r = sf.verify(root, "klaviyo", checks={"klaviyo": lambda e: (calls.append(e["KLAVIYO_PRIVATE_API_KEY"]) or True, "ok")})
    assert r["ok"] and calls == ["pk_test"] and r["status"] == "connected"
    r = sf.verify(root, "klaviyo", checks={"klaviyo": lambda e: (False, "Klaviyo said no")})
    assert not r["ok"] and r["status"] == "broken" and r["check"]["detail"] == "Klaviyo said no"


def test_missing_fields_are_named_and_one_line_only(tmp_path):
    root = _brand(tmp_path)
    r = sf.verify(root, "meta")
    assert not r["ok"] and "Access token" in r["detail"]
    try:
        sf.save(root, "slack", {"SLACK_WEBHOOK_URL": "https://hooks.slack.com/a\nEVIL=1"})
        raise AssertionError("a value with a new line must be refused")
    except ValueError:
        pass
    assert "EVIL" not in (root / ".env").read_text(encoding="utf-8")


def test_message_flows_make_the_approval_link_secret(tmp_path):
    root = _brand(tmp_path)
    sf.save(root, "teams", {"TEAMS_WEBHOOK_URL": "https://example.webhook.office.com/x"})
    env = (root / ".env").read_text(encoding="utf-8")
    assert "APPROVAL_LINK_SECRET=" in env and len(env.split("APPROVAL_LINK_SECRET=")[1].split()[0]) >= 32


def test_google_json_key_goes_to_a_file_and_bad_json_is_refused(tmp_path):
    root = _brand(tmp_path)
    try:
        sf.save(root, "google", {"GSC_SERVICE_ACCOUNT_JSON": "{not json"})
        raise AssertionError("bad JSON must be refused")
    except ValueError as e:
        assert "whole JSON" in str(e)
    key = {"type": "service_account", "client_email": "x@y.iam.gserviceaccount.com", "private_key": "-----BEGIN-----"}
    sf.save(root, "google", {"GSC_SERVICE_ACCOUNT_JSON": json.dumps(key), "gsc_property": "https://www.shop.com/"})
    assert json.loads((root / "secrets" / "google-service-account.json").read_text(encoding="utf-8"))["client_email"]
    assert "GSC_SERVICE_ACCOUNT_JSON=secrets/google-service-account.json" in (root / ".env").read_text(encoding="utf-8")
    assert sf.state(root, sf.BY_ID["google"])["filled"]["gsc_property"] is True


def test_routes_are_registered_and_saving_is_owner_only():
    from core.console import desk_routes
    assert "setup_flows" in desk_routes.MODULES
    assert getattr(sf.post_save, "nocache", None) is None


def test_daily_age_gender_and_device_replace_prorated_months_when_they_cover_the_window():
    from core.engine import value_rules_plan as vp
    con = duckdb.connect()
    con.execute("CREATE SCHEMA raw")
    con.execute("""CREATE TABLE raw.meta_campaign_daily_by_device AS SELECT * FROM (VALUES
        ('2026-12-01', 'c1', 'mobile_app', '100', '1000', '2', '600'),
        ('2026-12-05', 'c1', 'desktop', '50', '400', '0', '0')) t(date_start, campaign_id, device_platform, spend, impressions, purchases, purchase_value)""")
    rows = pd.DataFrame([{"level": "campaign", "entity_id": "c1", "campaign_id": "c1", "dimension": "device", "segment": "MOBILE",
                          "month": "2026-11", "w": 0.4, "window": "monthly", "spend": 999.0, "impressions": 1.0, "purchases": 0.0,
                          "value": 0.0}])
    out = vp._daily_people(con, rows, date(2026, 12, 1), date(2026, 12, 9))
    dev = out[out.dimension == "device"]
    assert set(dev.window) == {"daily"} and dev.spend.sum() == 150 and 999.0 not in set(dev.spend)
    later = vp._daily_people(con, rows, date(2026, 11, 20), date(2026, 12, 9))      # daily file starts after the window
    assert set(later[later.dimension == "device"].window) == {"monthly"}


def test_learn_more_lands_on_a_real_guide_section():
    import re
    ui = Path(__file__).resolve().parents[1] / "console" / "ui"
    hubs = (ui / "hubs.js").read_text(encoding="utf-8")
    guide = (ui.parent / "guide.md").read_text(encoding="utf-8")
    anchors = set(re.findall(r"\{#([a-z0-9-]+)\}", guide))
    block = hubs[hubs.index("const GUIDE_AT = {"): hubs.index("const guideAt")]
    named = set(re.findall(r':\s*"([a-z0-9-]+)"', block))
    named |= {"screen-" + x for x in re.findall(r'"([a-z-]+)"', block.split("for (const id of [")[1].split("])")[0])}
    hub_guides = set(re.findall(r'^\s+guide: "([a-z0-9-]+)"', hubs, re.M))
    missing = sorted((named | hub_guides) - anchors)
    assert not missing, f"guide sections that do not exist: {missing}"
    assert '"Learn more"' in hubs and '"How this works"' not in hubs
    assert '{ id: "creative-google", label: "Ad Copy"' in hubs   # a Google buyer's job sits in Google Ads
