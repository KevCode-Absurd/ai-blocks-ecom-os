"""Console Sources screen (core/console/sources.py): the sources list on a small synthetic brand, the `claude mcp list`
parse and its cache (the subprocess is always a fake), URL redaction, .env slots by name only, and add-source validation
with the connections.yaml merge and its .bak copy. No network, no real claude CLI."""

from __future__ import annotations

import json
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

from core.act import mcp_runner
from core.connect import connections
from core.console import sources as src
from core.memory.warehouse import connect, init_schema

TODAY = date(2026, 11, 28)
SECRET = "sk_live_DO_NOT_LEAK_123456"

MCP_OUT = """Checking MCP server health...

claude.ai Gmail: https://gmail.mcp.claude.com/mcp - ✔ Connected
claude.ai Slack: https://mcp.slack.com/mcp - ! Needs authentication
claude.ai Google Drive: https://drivemcp.googleapis.com/mcp/v1 - ✔ Connected
claude.ai Meta MCP: https://mcp.facebook.com/ads - ✔ Connected
claude.ai Metabase: https://mcp.metabase.example/mcp - ! Needs authentication
my-crm: https://crm.example.com/mcp?api_key=%s (HTTP) - ✔ Connected
local-tool: node C:/tools/server.mjs --token %s - ✗ Failed to connect
""" % (SECRET, SECRET)

CONNECTIONS = """# How this brand's data gets in. Keys go in .env in this folder, never here.
meta:
  route: mcp
  account_id: act_1234567890
store:
  route: csv_drop
  mapping: inputs/store_mapping.yaml
  metabase:
    url: https://bi.example.com
    dashboard: 6
    cards:
      refunds: [1, 2]
# costs are kept in a sheet
costs:
  route: google_sheet
  google_sheet_id: 1AbCdEfGhIjKlMnOpQrStUvWxYz012345   # the cost sheet
schedule:
  daily_at: '00:45'
  lookback_days: 28
"""


def _brand(tmp_path, *, env: str = "", conn: str = CONNECTIONS, rules: bool = True):
    root = tmp_path / "clients" / "brand-x"
    (root / "inputs").mkdir(parents=True)
    (root / "meta").mkdir()
    con = connect(root / "warehouse.duckdb")
    init_schema(con)
    for i in range(5):
        d = TODAY - timedelta(days=1 + i)
        con.execute("INSERT INTO meta_daily_insights (date, level, entity_id, spend, purchases, purchase_value) VALUES (?, 'account', 'act', 1000, 2, 4000)", [d])
    con.close()
    (root / "connections.yaml").write_text(conn, encoding="utf-8")
    (root / "approvals.yaml").write_text("channel: email\nemail_to: owner.person@example.com\nemail_approvers: [boss@example.com]\n", encoding="utf-8")
    (root / ".env").write_text(env, encoding="utf-8")
    (root / "meta" / "insights_account_daily.csv").write_text("date_start\n2026-11-27\n", encoding="utf-8")
    (root / "inputs" / "sku_cogs.csv").write_text("sku,unit_cogs,valid_from\nA1,100,2026-11-01\n", encoding="utf-8")
    if rules:
        (root / "inputs" / "cost_index_rules.yaml").write_text(
            "as_of: 2026-11-25\nrules:\n  - {name: a, index: metal_x, share: 0.5}\nfetch:\n  metal_x: {symbol: XX=F}\n", encoding="utf-8")
        (root / "inputs" / "cost_index_weekly.csv").write_text("week,metal_x\n2026-11-20,10\n2026-11-27,11\n", encoding="utf-8")
    (root / "outputs" / "sync").mkdir(parents=True)
    (root / "outputs" / "sync" / "last_sync.json").write_text(json.dumps({
        "finished": "2026-11-28T00:50:00", "mode": "sync",
        "checks": {"meta_days_add_up": {"days": 5, "days_off_by_more_than_0_5pct": 0, "gap_pct": 0.0},
                   "meta_file_vs_warehouse": {"file": 1.0, "warehouse": 1.0}, "duplicate_rows": {},
                   "revenue": {"months_compared": 4, "months_within_1pct": 2}}}), encoding="utf-8")
    return root


@pytest.fixture(autouse=True)
def _no_real_cli(monkeypatch, tmp_path):
    """No test ever runs the real claude CLI or reads the real scheduled tasks."""
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)
    monkeypatch.setattr(src, "SCHEDULED_TASKS", tmp_path / "no-tasks")
    src.REFRESH.clear()


def _fake_cli(monkeypatch, out: str = MCP_OUT, exc: Exception | None = None):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if exc:
            raise exc
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: "C:/fake/claude.exe")
    monkeypatch.setattr(src.subprocess, "run", run)
    return calls


# ------------------------------------------------------------------ the sources list

def test_sources_list_on_a_tmp_brand(tmp_path):
    root = _brand(tmp_path, env="META_ACCESS_TOKEN=\nAPPROVAL_LINK_SECRET=abc\n")
    d = src.sources(root, today=TODAY, conns={"connectors": []})
    s = {e["id"]: e for e in d["sources"]}
    assert {"meta_ads", "store_orders", "store_daily", "product_costs", "market_prices", "channel_email",
            "channel_slack", "channel_whatsapp"} <= set(s)
    m = s["meta_ads"]
    assert m["status"] == "ok" and m["newest"] == "2026-11-27" and m["rows"] == 5 and m["route"] == "connector"
    assert m["link"]["url"] == "https://adsmanager.facebook.com/adsmanager/manage/campaigns?act=1234567890"
    assert m["tables"][0] == "main.meta_daily_insights" and {"id": "ads", "label": "Ads"} in m["screens"]
    assert all(c["ok"] for c in m["checks"]) and m["why"]
    assert [f["status"] for f in m["flow"]][:2] == ["ok", "ok"] and len(m["flow"]) == 6
    assert s["store_orders"]["status"] == "missing" and s["store_orders"]["route"] == "file"
    assert s["store_orders"]["checks"][0]["ok"] is False                          # 2 of 4 months match
    assert s["store_daily"]["route"] == "browser"                                   # a Metabase block and no key
    assert s["store_daily"]["link"]["url"] == "https://bi.example.com/dashboard/6"
    pc = s["product_costs"]
    assert pc["route"] == "connector" and pc["link"]["url"] == "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345/edit"
    mp = s["market_prices"]
    assert mp["used"] and mp["route"] == "public_feed" and mp["newest"] == "2026-11-27" and mp["rows"] == 2
    assert mp["link"]["url"] == "https://finance.yahoo.com/quote/XX=F" and mp["tables"] == []
    assert s["channel_email"]["used"] and s["channel_email"]["status"] == "needs_sign_in"
    assert s["channel_slack"]["status"] == "unused" and all(f["status"] == "unused" for f in s["channel_slack"]["flow"])
    assert d["counts"]["ok"] >= 1 and d["add"]["kinds"]


def test_sources_marks_a_connector_needing_sign_in(tmp_path):
    root = _brand(tmp_path)
    con = connect(root / "warehouse.duckdb")
    con.execute("DELETE FROM meta_daily_insights")
    con.close()
    conns = {"connectors": src.parse_mcp_list(MCP_OUT.replace("Meta MCP: https://mcp.facebook.com/ads - ✔ Connected",
                                                               "Meta MCP: https://mcp.facebook.com/ads - ! Needs authentication"))}
    s = {e["id"]: e for e in src.sources(root, today=TODAY, conns=conns)["sources"]}
    assert s["meta_ads"]["status"] == "needs_sign_in" and s["meta_ads"]["flow"][1]["status"] == "bad"
    assert s["channel_email"]["route"] == "connector" and s["channel_email"]["status"] == "ok"   # Gmail is connected


def test_a_brand_with_no_warehouse_and_no_price_rules(tmp_path):
    root = _brand(tmp_path, rules=False)
    (root / "warehouse.duckdb").unlink()
    s = {e["id"]: e for e in src.sources(root, today=TODAY, conns={"connectors": []})["sources"]}
    assert s["meta_ads"]["status"] == "missing" and s["meta_ads"]["rows"] is None
    assert s["market_prices"]["status"] == "unused" and s["market_prices"]["link"] is None


# ------------------------------------------------------------------ Claude connectors

def test_parse_mcp_list_and_redaction():
    items = src.parse_mcp_list(MCP_OUT)
    by = {i["name"]: i for i in items}
    assert by["Gmail"] == {"name": "Gmail", "claude_ai": True, "host": "gmail.mcp.claude.com", "status": "connected", "kind": "claude.ai"}
    assert by["Slack"]["status"] == "needs_auth" and by["Metabase"]["status"] == "needs_auth"
    assert by["my-crm"]["claude_ai"] is False and by["my-crm"]["host"] is None and by["my-crm"]["kind"] == "remote"
    assert by["local-tool"]["status"] == "failed" and by["local-tool"]["kind"] == "local"
    dumped = json.dumps(items)
    assert SECRET not in dumped and "crm.example.com" not in dumped and "server.mjs" not in dumped and "https://" not in dumped


def test_refresh_runs_in_a_thread_caches_and_maps_use(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    calls = _fake_cli(monkeypatch)
    r = src.refresh_connectors(root, wait=True)
    assert r["started"] and calls == [["C:/fake/claude.exe", "mcp", "list"]]
    cache = json.loads((root / "outputs" / "console" / "claude_connectors.json").read_text(encoding="utf-8"))
    assert cache["checked_at"] and len(cache["connectors"]) == 7 and SECRET not in json.dumps(cache)
    c = src.connectors(root)
    assert c["checking"] is False and c["cli"] is True and c["message"] is None
    by = {i["name"]: i for i in c["connectors"]}
    assert by["Meta MCP"]["used"] and by["Google Drive"]["used"] and by["Gmail"]["used"]
    assert not by["Slack"]["used"] and by["Metabase"]["could_use"] and not by["Metabase"]["used"]
    assert by["Gmail"]["host"] == "gmail.mcp.claude.com" and by["my-crm"]["host"] is None
    assert c["connectors"][0]["used"]                                               # used ones first
    assert SECRET not in json.dumps(src.sources(root, today=TODAY))


def test_get_shows_checking_while_a_refresh_runs(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    import threading
    gate = threading.Event()
    _fake_cli(monkeypatch)
    real = src._run_list
    monkeypatch.setattr(src, "_run_list", lambda c: (gate.wait(5), real(c))[1])
    r = src.refresh_connectors(root)
    assert r["checking"] is True and "Checking" in r["message"]
    assert src.refresh_connectors(root)["started"] is False                         # one at a time
    th = src.REFRESH[str(root.resolve())]["thread"]
    gate.set()
    th.join(5)
    assert src.connectors(root)["checking"] is False and src.connectors(root)["connectors"]


def test_refresh_keeps_the_last_good_list_on_a_timeout(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    _fake_cli(monkeypatch)
    src.refresh_connectors(root, wait=True)
    _fake_cli(monkeypatch, exc=subprocess.TimeoutExpired("claude", 180))
    src.refresh_connectors(root, wait=True)
    c = src.connectors(root)
    assert "longer than" in c["message"] and len(c["connectors"]) == 7


def test_missing_cli_gives_a_clear_message(tmp_path):
    root = _brand(tmp_path)
    r = src.refresh_connectors(root)
    assert r["started"] is False and r["cli"] is False and "not on this computer" in r["message"]
    assert src.connectors(root, auto=True)["checking"] is False


# ------------------------------------------------------------------ admin

def test_admin_reports_env_slots_by_name_only_and_masks_addresses(tmp_path, monkeypatch):
    root = _brand(tmp_path, env=f"META_ACCESS_TOKEN={SECRET}\nSLACK_WEBHOOK_URL=https://hooks.slack.com/{SECRET}\n# GEMINI_API_KEY={SECRET}\nSHOPIFY_ACCESS_TOKEN=\n")
    (root / "people.yaml").write_text("people:\n  - {name: Asha, role: owner, email: asha.rao@example.com}\n", encoding="utf-8")
    tasks = tmp_path / "tasks"
    (tasks / "nightly").mkdir(parents=True)
    (tasks / "nightly" / "SKILL.md").write_text("---\nname: nightly\ndescription: 12:01 am: pulls the data\n---\nWork in clients/brand-x only.\n", encoding="utf-8")
    (tasks / "other").mkdir()
    (tasks / "other" / "SKILL.md").write_text("---\nname: other\n---\nclients/brand-xyz\n", encoding="utf-8")
    monkeypatch.setattr(src, "SCHEDULED_TASKS", tasks)
    a = src.admin(root)
    env = {k["name"]: k["set"] for k in a["env"]}
    assert env["META_ACCESS_TOKEN"] is True and env["SLACK_WEBHOOK_URL"] is True
    assert env["GEMINI_API_KEY"] is False and env["SHOPIFY_ACCESS_TOKEN"] is False   # a comment and an empty slot
    assert set(a["env"][0]) == {"name", "set", "group"}
    whole = json.dumps(src.sources(root, today=TODAY, conns={"connectors": []}))
    assert SECRET not in whole and "hooks.slack.com" not in whole
    assert {"channel": "Email", "role": "Owner", "to": "o***@example.com"} in a["recipients"]
    assert "owner.person" not in whole and "boss@" not in whole and "asha.rao" not in whole
    assert a["people"] == [{"name": "Asha", "role": "owner", "email": "a***@example.com", "access": ""}]
    assert a["schedule"]["daily_run"] == "00:45" and a["schedule"]["nightly"] == [{"name": "nightly", "what": "12:01 am: pulls the data"}]


def test_mask_email():
    assert src.mask_email("owner@gmail.com") == "o***@gmail.com"
    assert src.mask_email("") == "" and src.mask_email("not-an-address") == "***"


# ------------------------------------------------------------------ add a source

def test_add_rejects_unknown_kinds_routes_and_fields(tmp_path):
    root = _brand(tmp_path)
    for body, word in [({"kind": "ftp", "route": "x"}, "unknown kind"), ({"kind": "costs", "route": "ftp"}, "unknown route"),
                       ({"kind": "costs", "route": "csv", "fields": {"evil": "1"}}, "unknown field"),
                       ({"kind": "costs", "route": "google_sheet", "fields": {"sheet": "not a sheet"}}, "sheet"),
                       ({"kind": "costs", "route": "csv", "fields": {"path": "../../etc/passwd.csv"}}, "inputs/"),
                       ({"kind": "costs", "route": "crm_api", "fields": {"base_url": f"https://api.x.com/?key={SECRET}", "env_slot": "CRM_KEY"}}, "plain https"),
                       ({"kind": "costs", "route": "crm_api", "fields": {"base_url": "https://u:p@api.x.com", "env_slot": "CRM_KEY"}}, "plain https"),
                       ({"kind": "costs", "route": "crm_api", "fields": {"base_url": "https://api.x.com", "env_slot": "lower"}}, "env_slot"),
                       ({"kind": "prices", "route": "public_feed", "fields": {"symbol": "GC=F; rm -rf"}}, "symbol"),
                       ({"kind": "prices", "route": "public_feed", "fields": {"symbol": "GC=F", "override": "-3"}}, "override"),
                       ({"kind": "channels", "route": "email", "fields": {"to": "nope"}}, "email address"),
                       ({"kind": "store", "route": "shopify", "fields": {"domain": "bad domain!"}}, "domain"),
                       ({"kind": "store", "route": "metabase", "fields": {"url": "http://bi.example.com"}}, "plain https"),
                       ({"kind": "meta", "route": "mcp", "fields": {"account_id": "12"}}, "act_")]:
        with pytest.raises(ValueError, match=word):
            src.add_source(root, body)
    assert (root / "connections.yaml").read_text(encoding="utf-8") == CONNECTIONS
    assert not (root / "connections.yaml.bak").exists()


def test_add_returns_the_checklist_without_saving_until_complete(tmp_path):
    root = _brand(tmp_path, env="SHOPIFY_ACCESS_TOKEN=x\n")
    r = src.add_source(root, {"kind": "store", "route": "shopify", "fields": {}})
    assert r["complete"] is False and r["missing"] == ["domain"] and r["saved"] is False
    assert r["env"] == [{"name": "SHOPIFY_ACCESS_TOKEN", "set": True}]
    r = src.add_source(root, {"kind": "costs", "route": "google_sheet", "fields": {"sheet": "https://docs.google.com/spreadsheets/d/1ZyXwVuTsRqPoNmLkJiHgFeDcBa98765/edit#gid=0"}, "save": False})
    assert r["complete"] and not r["saved"] and "Google Drive" in r["connector"]
    r = src.add_source(root, {"kind": "channels", "route": "slack", "fields": {}, "save": False})
    assert r["complete"] and [k["name"] for k in r["env"]] == ["SLACK_WEBHOOK_URL"]
    assert (root / "connections.yaml").read_text(encoding="utf-8") == CONNECTIONS


def test_add_merges_one_section_and_keeps_a_backup(tmp_path):
    root = _brand(tmp_path)
    r = src.add_source(root, {"kind": "costs", "route": "google_sheet", "fields": {"sheet": "https://docs.google.com/spreadsheets/d/1ZyXwVuTsRqPoNmLkJiHgFeDcBa98765/edit"}})
    assert r["saved"] and r["backup"] == "clients/brand-x/connections.yaml.bak" and r["section"] == "costs"
    assert (root / "connections.yaml.bak").read_text(encoding="utf-8") == CONNECTIONS
    text = (root / "connections.yaml").read_text(encoding="utf-8")
    d = yaml.safe_load(text)
    assert d["costs"] == {"route": "google_sheet", "google_sheet_id": "1ZyXwVuTsRqPoNmLkJiHgFeDcBa98765"}
    assert d["meta"] == {"route": "mcp", "account_id": "act_1234567890"} and d["schedule"]["daily_at"] == "00:45"
    assert d["store"]["metabase"]["cards"] == {"refunds": [1, 2]}
    assert text.startswith("# How this brand's data gets in.") and "# costs are kept in a sheet" in text   # other comments kept
    connections.load(root)                                                          # the sync still reads it

    src.add_source(root, {"kind": "store", "route": "metabase", "fields": {"url": "https://bi2.example.com/", "dashboard": "9"}})
    d = yaml.safe_load((root / "connections.yaml").read_text(encoding="utf-8"))
    assert d["store"]["metabase"] == {"url": "https://bi2.example.com", "dashboard": 9, "cards": {"refunds": [1, 2]}}
    assert d["store"]["route"] == "csv_drop" and d["costs"]["google_sheet_id"] == "1ZyXwVuTsRqPoNmLkJiHgFeDcBa98765"

    src.add_source(root, {"kind": "prices", "route": "public_feed", "fields": {"symbol": "SI=F", "index": "metal_y", "override": "1,200", "from": "2026-11-28"}})
    src.add_source(root, {"kind": "channels", "route": "email", "fields": {"to": "me@example.com"}})
    src.add_source(root, {"kind": "costs", "route": "crm_api", "fields": {"base_url": "https://api.crm.example.com/v1", "env_slot": "CRM_API_KEY"}})
    d = yaml.safe_load((root / "connections.yaml").read_text(encoding="utf-8"))
    assert d["prices"]["feeds"]["metal_y"] == {"symbol": "SI=F", "override": {"value": 1200.0, "from": "2026-11-28", "by": "owner"}}
    assert d["channels"]["email"] == {"on": True, "to": "me@example.com"}
    assert d["costs"]["route"] == "crm_api" and d["costs"]["crm"] == {"base_url": "https://api.crm.example.com/v1", "env": "CRM_API_KEY"}
    assert connections.load(root)["costs"]["route"] == "crm_api"
    s = {e["id"]: e for e in src.sources(root, today=TODAY, conns={"connectors": []})["sources"]}
    assert s["product_costs"]["route"] == "api_key" and s["product_costs"]["status"] == "needs_sign_in"   # CRM_API_KEY not set
    assert any("1200" in n for n in s["market_prices"]["notes"])


def test_add_writes_a_new_connections_file_when_there_is_none(tmp_path):
    root = _brand(tmp_path)
    (root / "connections.yaml").unlink()
    r = src.add_source(root, {"kind": "meta", "route": "api", "fields": {"account_id": "1234567890"}})
    assert r["saved"] and r["backup"] is None and [k["name"] for k in r["env"]] == ["META_ACCESS_TOKEN"]
    d = yaml.safe_load((root / "connections.yaml").read_text(encoding="utf-8"))
    assert d == {"meta": {"route": "api", "account_id": "act_1234567890"}}


def test_write_section_falls_back_to_a_whole_dump_when_text_would_differ(tmp_path):
    p = Path(tmp_path) / "c.yaml"
    p.write_text("# head\na: {x: 1}\nb:\n  y: 2\n", encoding="utf-8")
    src.write_section(p, "a", {"x": 3})
    assert yaml.safe_load(p.read_text(encoding="utf-8")) == {"a": {"x": 3}, "b": {"y": 2}}
    assert (Path(tmp_path) / "c.yaml.bak").exists()


def test_google_ads_and_ga4_screen_mappings(tmp_path):
    root = _brand(tmp_path)
    (root / "inputs" / "channel_spend.csv").write_text(
        "date,channel,spend,clicks,conversions,conversion_value\n2026-11-27,tiktok,100,10,1,300\n",
        encoding="utf-8",
    )
    (root / "inputs" / "ga4").mkdir(parents=True, exist_ok=True)
    (root / "inputs" / "ga4" / "traffic_daily.csv").write_text(
        "date,channel,sessions,purchases,revenue\n2026-11-27,Organic Search,120,3,900\n",
        encoding="utf-8",
    )
    s = {e["id"]: e for e in src.sources(root, today=TODAY, conns={"connectors": []})["sources"]}
    assert [x["id"] for x in s["google_ads"]["screens"]] == [
        "google-overview", "google-keywords", "google-audit", "brand-overview", "mix",
    ]
    assert [x["id"] for x in s["web_analytics"]["screens"]] == [
        "data", "mix", "google-overview", "brand-overview",
    ]
    assert s["channel_csv"]["screens"] == [{"id": "mix", "label": "Channels mix"}]
    for sid in ("brand-overview", "google-overview", "google-keywords", "google-audit", "creative-google"):
        assert sid in src.SCREEN_LABEL


def test_knowledge_and_test_sources(tmp_path):
    """Phase 8 lanes: playbook card libraries per area, brand proof files, store page copies and the test log."""
    from core.engine import experiment_log
    from core.knowledge import desk_rag

    root = _brand(tmp_path)
    s = {e["id"]: e for e in src.sources(root, today=TODAY, conns={"connectors": []})["sources"]}
    for sid in ("playbook_cards", "brand_corpus", "site_snapshots", "experiment_log"):
        assert sid in s and s[sid]["kind"] == "knowledge" and s[sid]["why"]
        assert all(sc["id"] in src.SCREEN_LABEL for sc in s[sid]["screens"])

    pc = s["playbook_cards"]
    lib = desk_rag.library_summary(root)
    assert pc["status"] == "ok" and pc["rows"] == lib["total_cards"]
    by_dom = {d["id"]: d["cards"] for d in pc["domains"]}
    assert set(by_dom) == {"meta", "creative", "landing_cro", "google_ads", "seo_aeo", "email_sms"}
    for dom in ("creative", "landing_cro", "google_ads", "seo_aeo", "email_sms"):
        assert by_dom[dom] == lib["domains"][dom] and by_dom[dom] > 0
    assert any(p["path"].startswith("knowledge/playbooks/creative/") for p in pc["landing"])
    assert {"id": "experiment-log", "label": "Experiment Log"} in pc["screens"]

    assert s["brand_corpus"]["status"] == "missing"            # no Brand Brain or past ads in this tmp brand
    assert s["site_snapshots"]["status"] == "unused" and s["site_snapshots"]["link"] is None
    assert s["experiment_log"]["status"] == "unused" and s["experiment_log"]["rows"] is None

    snap = root / "outputs" / "landing_desk" / "site_snapshots" / "snap_1"
    snap.mkdir(parents=True)
    (snap / "manifest.json").write_text(json.dumps({
        "snapshot_id": "snap_1", "store_url": "https://shop.example.com/?ref=x", "crawled_at": "2026-11-20T08:00:00",
        "pages_count": 2, "pages": [{"page_key": "homepage"}, {"page_key": "pdp"}]}), encoding="utf-8")
    experiment_log.create_experiment(root, {"title": "Hero headline", "hypothesis": "Benefit-first headline wins",
                                            "desk": "creative_static", "mutation_axis": "headline", "status": "running"})
    s = {e["id"]: e for e in src.sources(root, today=TODAY, conns={"connectors": []})["sources"]}
    ss = s["site_snapshots"]
    assert ss["used"] and ss["rows"] == 1 and ss["newest"] == "2026-11-20"
    assert ss["link"] == {"url": "https://shop.example.com", "label": "Live store"}
    assert ss["checks"] and ss["notes"]
    xl = s["experiment_log"]
    assert xl["used"] and xl["status"] == "ok" and xl["rows"] == 1
    assert xl["checks"][0]["ok"] is True
    assert "\u2014" not in json.dumps([s[k] for k in ("playbook_cards", "brand_corpus", "site_snapshots", "experiment_log")],
                                       ensure_ascii=False)
