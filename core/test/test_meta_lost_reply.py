"""A Meta call whose reply was lost (core/act/mcp_runner.run_call): reads and absolute writes are sent again through the
Graph API; a create or copy is looked for first and never blindly repeated. The fake Meta below can make the object and
still lose the reply, so these tests count objects, not messages. Nothing leaves the machine."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
import pytest

from core.act import deploy, mcp_runner, meta_graph_exec
from core.connect import mcp_client
from core.console import controls, launch
from core.memory.warehouse import connect
from core.test.test_console_controls import _brand
from core.test.test_console_controls import no_real_claude as no_real_claude

CAMPAIGN = ("ads_create_campaign", {"ad_account_id": "999", "campaign_name": "Test sale", "objective": "OUTCOME_SALES", "buying_type": "AUCTION"})
AD_SET = ("ads_create_ad_set", {"ad_account_id": "999", "campaign_id": "70", "ad_set_name": "Broad", "billing_event": "IMPRESSIONS",
                                "optimization_goal": "OFFSITE_CONVERSIONS", "targeting": "{}"})
AD = ("ads_create_ad", {"ad_account_id": "999", "ad_set_id": "80", "ad_name": "Video 1", "creative": '{"creative_id": "60"}'})
CREATIVE = ("ads_create_creative", {"ad_account_id": "999", "page_id": "5", "name": "Video 1", "link_url": "https://shop.example",
                                    "call_to_action_type": "SHOP_NOW", "image_hash": "abcdef123456", "message": "Hello"})
COPY = ("ads_duplicate_entity", {"ad_account_id": "999", "entity_type": "ad", "copy_requests": [{"entity_id": "311"}]})
PAUSE = ("ads_update_entity", {"ad_account_id": "999", "entity_id": "70", "entity_type": "campaign", "fields": '{"status": "PAUSED"}'})
READ = ("ads_get_ad_entities", {"ad_account_id": "999", "level": "campaign", "object_ids": ["70"], "fields": ["id", "status"]})
TIMEOUT = "ReadTimeout: the read operation timed out"
EDGE = {"ads_create_campaign": "act_999/campaigns", "ads_create_ad_set": "70/adsets", "ads_create_ad": "80/ads",
        "ads_create_creative": "act_999/adcreatives", "ads_duplicate_entity": "80/ads"}


class Meta:
    """One ad account behind both routes. mcp_makes / graph_makes: the object is really made before the reply is lost."""

    def __init__(self):
        self.live: dict[str, list[dict]] = {}
        self.drafts: list[dict] | None = []          # None: the draft cannot be read
        self.mcp_makes = self.graph_makes = self.graph_loses = self.lists_fail = False
        self.mcp_error = TIMEOUT
        self.mcp_calls: list[str] = []
        self.posts: list[str] = []
        self.gets: list[str] = []
        self.n = 1000

    def make(self, edge: str, name: str = "", source: str = "", age_s: float = 0) -> str:
        self.n += 1
        at = (datetime.now(timezone.utc) - timedelta(seconds=age_s)).strftime("%Y-%m-%dT%H:%M:%S+0000")
        row = {"id": str(self.n), "name": name, "status": "PAUSED", "created_time": at, **({"source_ad_id": source} if source else {})}
        if edge.endswith("adcreatives"):             # Meta gives a creative no created_time
            del row["created_time"]
        self.live.setdefault(edge, []).append(row)
        return row["id"]

    def mcp(self, root, server, tool, args, **kw):
        if args.get("object_state") == "draft":
            ok = self.drafts is not None
            return {"ok": ok, "response": {"ad_drafts": self.drafts} if ok else None, "error": None if ok else TIMEOUT}
        self.mcp_calls.append(tool)
        if self.mcp_makes:
            name = next((args[k] for k in ("campaign_name", "ad_set_name", "ad_name", "name") if k in args), "Video 1 - Copy")
            self.make(EDGE[tool], name, "311" if tool == COPY[0] else "")
        return {"ok": False, "tool": tool, "args": args, "response": None, "error": self.mcp_error, "seconds": 12.0, "via": "direct_mcp"}

    def graph(self, req: httpx.Request) -> httpx.Response:
        path = re.sub(r"^/v[\d.]+/", "", req.url.path)
        if req.method == "POST":
            self.posts.append(path)
            body = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
            made = None
            if path.startswith("act_") or path.endswith("/copies"):
                edge = {"act_999/adsets": "70/adsets", "act_999/ads": "80/ads", "311/copies": "80/ads"}.get(path, path)
                if self.graph_makes or not self.graph_loses:
                    made = self.make(edge, body.get("name", "Video 1 - Copy"), "311" if path.endswith("/copies") else "")
            if self.graph_loses:
                raise httpx.ReadTimeout("timed out", request=req)
            return httpx.Response(200, json={"copied_ad_id": made} if path.endswith("/copies") else {"id": made} if made else {"success": True})
        self.gets.append(path)
        if path == "311":
            return httpx.Response(200, json={"adset_id": "80"})
        if path == "70":
            return httpx.Response(200, json={"id": "70", "status": "ACTIVE"})
        if self.lists_fail:
            return httpx.Response(400, json={"error": {"message": "no permission", "code": 200}})
        return httpx.Response(200, json={"data": self.live.get(path, [])})

    def count(self, tool: str) -> int:
        return len(self.live.get(EDGE[tool], []))


@pytest.fixture
def meta(monkeypatch):
    m = Meta()
    real = httpx.Client
    monkeypatch.setattr(meta_graph_exec.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(m.graph)))
    monkeypatch.setattr(meta_graph_exec, "get_oauth_token", lambda root: "FAKE_TEST_TOKEN")
    monkeypatch.setattr(meta_graph_exec, "CHECK_WAITS", (0.0, 0.0))
    monkeypatch.setattr(mcp_client, "is_ready", lambda root, server: server == "meta")
    monkeypatch.setattr(mcp_client, "call_tool", m.mcp)
    meta_graph_exec.reset_mcp_circuit()
    yield m
    meta_graph_exec.reset_mcp_circuit()


# ------------------------------------------------------------------ what may be sent again

def test_a_read_that_timed_out_is_read_again(meta, tmp_path):
    r = mcp_runner.run_call(*READ, cwd=tmp_path)
    assert r["ok"] and r["via"] == "graph_api" and r["tries"] == 2 and meta.gets == ["70"] and meta.posts == []


def test_a_status_change_that_timed_out_is_sent_again(meta, tmp_path):
    r = mcp_runner.run_call(*PAUSE, cwd=tmp_path)
    assert r["ok"] and r["via"] == "graph_api" and r["tries"] == 2
    assert meta.posts == ["70"] and meta.gets == []        # the same absolute value: no check needed first


# ------------------------------------------------------------------ a create or copy

@pytest.mark.parametrize("call", [CAMPAIGN, AD_SET, AD, COPY], ids=lambda c: c[0])
def test_a_create_that_went_through_is_found_not_repeated(meta, tmp_path, call):
    meta.mcp_makes = True
    r = mcp_runner.run_call(*call, cwd=tmp_path)
    assert r["ok"] and r["recovered"] and r["lost_reply"] == TIMEOUT
    made = meta.live[EDGE[call[0]]][0]["id"]
    got = mcp_runner.copy_id(r["response"], "311") if call is COPY else launch._new_id(r["response"], launch.NEW_ID_KEYS[call[0]])
    assert got == made and meta.count(call[0]) == 1 and meta.posts == []


@pytest.mark.parametrize("call", [CAMPAIGN, AD_SET, AD, COPY, CREATIVE], ids=lambda c: c[0])
def test_a_create_that_is_clearly_not_there_gets_one_more_try(meta, tmp_path, call):
    r = mcp_runner.run_call(*call, cwd=tmp_path)
    assert r["ok"] and r["via"] == "graph_api" and r["tries"] == 2
    assert meta.count(call[0]) == 1 and len(meta.posts) == 1


def _unknown(meta, r, call, objects):
    assert r["ok"] is False and r["unknown"] is True and r["response"] is None
    assert "may or may not have been made" in r["error"] and "Check Ads Manager" in r["error"]
    assert meta.posts == [] and meta.count(call[0]) == objects


@pytest.mark.parametrize("call", [CAMPAIGN, AD_SET, AD, COPY], ids=lambda c: c[0])
def test_drafts_that_cannot_be_read_mean_unknown(meta, tmp_path, call):
    meta.drafts = None
    _unknown(meta, mcp_runner.run_call(*call, cwd=tmp_path), call, 0)


@pytest.mark.parametrize("call", [CAMPAIGN, AD_SET, AD, COPY], ids=lambda c: c[0])
def test_a_create_staged_in_the_draft_is_not_repeated(meta, tmp_path, call):
    """In Meta's draft mode the new object is only in the draft, which the live lists do not show."""
    name = next((call[1][k] for k in ("campaign_name", "ad_set_name", "ad_name") if k in call[1]), "any name")
    meta.drafts = [{"ad_object_id": "1", "values": {"name": {"new": name}}}]
    _unknown(meta, mcp_runner.run_call(*call, cwd=tmp_path), call, 0)


def test_lists_that_cannot_be_read_mean_unknown(meta, tmp_path):
    meta.lists_fail = True
    _unknown(meta, mcp_runner.run_call(*CAMPAIGN, cwd=tmp_path), CAMPAIGN, 0)


def test_an_older_object_with_the_same_name_is_not_taken_for_the_new_one(meta, tmp_path):
    meta.make("act_999/campaigns", "Test sale", age_s=3600)
    _unknown(meta, mcp_runner.run_call(*CAMPAIGN, cwd=tmp_path), CAMPAIGN, 1)


def test_two_fresh_matches_mean_unknown(meta, tmp_path):
    meta.make("80/ads", "Video 1 - Copy", source="311")
    meta.mcp_makes = True
    _unknown(meta, mcp_runner.run_call(*COPY, cwd=tmp_path), COPY, 2)


def test_a_fresh_ad_that_does_not_name_its_source_means_unknown(meta, tmp_path):
    meta.make("80/ads", "Something new")
    _unknown(meta, mcp_runner.run_call(*COPY, cwd=tmp_path), COPY, 1)


def test_a_creative_in_the_library_is_not_made_twice(meta, tmp_path):
    meta.mcp_makes = True
    _unknown(meta, mcp_runner.run_call(*CREATIVE, cwd=tmp_path), CREATIVE, 1)


@pytest.mark.parametrize("error", ["TimeoutError: ", "MCPError: Server returned an error response", "ReadError: ", "HTTPStatusError: 503"])
def test_every_kind_of_lost_reply_is_checked_first(meta, tmp_path, error):
    meta.mcp_makes, meta.mcp_error = True, error
    r = mcp_runner.run_call(*CAMPAIGN, cwd=tmp_path)
    assert r["ok"] and r["recovered"] and meta.posts == []


def test_a_create_meta_refused_is_a_plain_failure(meta, tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_client, "call_tool", lambda *a, **k: {
        "ok": False, "response": {"error_message": "budget under the minimum of 500"}, "error": "budget under the minimum of 500", "seconds": 1})
    r = mcp_runner.run_call(*CAMPAIGN, cwd=tmp_path)
    assert r["ok"] is False and "unknown" not in r and meta.gets == [] and meta.posts == []


# ------------------------------------------------------------------ the Graph API loses the reply too

@pytest.mark.parametrize("makes", [True, False])
def test_a_graph_create_that_timed_out_is_never_sent_again(meta, tmp_path, makes):
    meta_graph_exec.mark_mcp_unhealthy()                    # the connector is cooling down: straight to the Graph API
    meta.graph_loses, meta.graph_makes = True, makes
    r = mcp_runner.run_call(*CAMPAIGN, cwd=tmp_path)
    assert meta.mcp_calls == [] and len(meta.posts) == 1 and meta.count(CAMPAIGN[0]) == int(makes)
    assert (r["ok"] and r["recovered"]) if makes else (r["unknown"] and "not shown up yet" in r["error"])


def test_both_routes_lost_stops_after_two(meta, tmp_path):
    meta.graph_loses = True
    r = mcp_runner.run_call(*CAMPAIGN, cwd=tmp_path)
    assert r["unknown"] and len(meta.mcp_calls) == 1 and len(meta.posts) == 1


@pytest.mark.parametrize("error,maybe", [
    ("Meta Graph API network error: ReadTimeout: timed out", True), ("Meta Graph API HTTP 502: ", True),
    ("Meta Graph API error: An unknown error occurred (code 1)", True),
    ("Meta Graph API network error: ConnectError: refused", False),         # it never left this computer
    ("Meta Graph API error: The budget must be at least 500 (code 100/1885272)", False)])
def test_which_graph_errors_leave_a_create_open(error, maybe):
    assert meta_graph_exec.create_may_exist({"ok": False, "response": None, "via": "graph_api", "error": error}) is maybe


# ------------------------------------------------------------------ what the owner sees, and the exactly-once ledger

def _live_brand(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    cfg = {**controls.config(root), "dry_run": False, "route": "mcp", "mode": "publish", "account_id": "999"}
    monkeypatch.setattr(controls, "config", lambda r: dict(cfg))
    return root


def _intent(root, tid):
    con = connect(root / "warehouse.duckdb", read_only=True)
    try:
        return deploy.open_intent(con, tid)
    finally:
        con.close()


def test_an_unconfirmed_copy_is_reported_logged_and_never_remade(meta, tmp_path, monkeypatch):
    root = _live_brand(tmp_path, monkeypatch)
    meta.drafts = None
    t = controls.create(root, {"level": "ad", "entity_id": "311", "action": "launch"})
    controls.wait(t["ticket_id"], 30)
    done = next(x for x in controls.controls(root, 50) if x["ticket_id"] == t["ticket_id"])
    assert done["status"] == "failed" and done["result"].startswith("not confirmed: ") and "Check Ads Manager" in done["result"]
    assert meta.mcp_calls == ["ads_duplicate_entity"] and meta.posts == []         # nothing was switched on either
    it = _intent(root, t["ticket_id"])
    assert it["unconfirmed"] == "ads_duplicate_entity" and it["op"] == "duplicate_draft"
    con = connect(root / "warehouse.duckdb")
    try:
        plan = deploy.asdict(deploy.build({"ticket_id": t["ticket_id"], "level": "ad", "entity_id": "311", "action": "launch"}, {}, "999"))
        again = deploy.execute(con, root, {"status": "ready", "plan": plan}, dry_run=False)
    finally:
        con.close()
    assert again == {"done": False, "why": deploy.CHECK_COPY}
    assert json.loads((root / "outputs/act/mcp_queue.json").read_text(encoding="utf-8")) == []


def test_a_launch_stops_at_an_unconfirmed_create(meta, tmp_path, monkeypatch):
    root = _live_brand(tmp_path, monkeypatch)
    meta.drafts = None
    calls = [{"ref": "campaign", "tool": CAMPAIGN[0], "args": CAMPAIGN[1], "status_after": "PAUSED"},
             {"ref": "ad_set:1", "tool": AD_SET[0], "args": {**AD_SET[1], "campaign_id": "{{campaign_id}}"}, "status_after": "PAUSED"}]
    q = root / "outputs" / "act" / "mcp_queue.json"
    q.parent.mkdir(parents=True, exist_ok=True)
    q.write_text(json.dumps([{"ticket_id": "LA-20261214-120000-ab12", "calls": calls}]), encoding="utf-8")
    st = launch._run_live_one(root, "LA-20261214-120000-ab12", calls, "999", name="Test sale")
    assert st["status"] == "failed" and st["unconfirmed"] == "ads_create_campaign" and st["result"].startswith("Not confirmed: ")
    assert meta.mcp_calls == ["ads_create_campaign"] and meta.posts == [] and "ledger_error" not in st
    assert _intent(root, "LA-20261214-120000-ab12")["op"] == "launch_new" and json.loads(q.read_text(encoding="utf-8")) == []
