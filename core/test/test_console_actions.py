"""Owner actions beyond pause and turn on, through the Meta connector: budget, placements (one ad set, or every live
ad set of a campaign or the account), and launching a copy of an ad. A fake `claude -p` stands in for Meta."""

from __future__ import annotations

import json
import subprocess

import pytest

from core.act import deploy, mcp_runner
from core.console import controls
from core.test.test_console_controls import _brand, _live, no_real_claude as no_real_claude

TARGETING = {"age_min": 18, "geo_locations": {"countries": ["IN"]}, "targeting_automation": {"advantage_audience": 1}}


class Meta:
    """A fake `claude -p` for each allowed tool, keeping a tiny ad account in memory. draft: writes come back staged."""

    def __init__(self, draft=True):
        self.draft, self.calls = draft, []
        self.ents = {"111": {"status": "ACTIVE", "daily_budget": "500000"}, "211": {"status": "ACTIVE", "targeting": dict(TARGETING)},
                     "311": {"status": "ACTIVE"}}
        self.staged: dict = {}

    def __call__(self, argv, **kw):
        tool = argv[argv.index("--allowedTools") + 1].removeprefix(mcp_runner.PREFIX)
        args = json.loads(argv[2].split("these arguments:\n", 1)[1].split("\n", 1)[0])
        self.calls.append((tool, args))
        if tool == "ads_get_ad_entities":
            eid = args["object_ids"][0]
            resp = {"data": [{"id": eid, "effective_status": self.ents[eid]["status"], **self.ents[eid]}]}
        elif tool == "ads_update_entity":
            f = json.loads(args["fields"])
            (self.staged.setdefault(args["entity_id"], {}) if self.draft else self.ents[args["entity_id"]]).update(f)
            resp = {"success": True, "is_draft": self.draft}
        elif tool == "ads_activate_entity":
            eid = args["entity_id"]
            self.ents.setdefault(eid, {}).update(self.staged.pop(eid, {}))
            if args.get("publish_as_active", True):
                self.ents[eid]["status"] = "ACTIVE"
            resp = {"result": {"id": eid, "status": self.ents[eid]["status"]}}
        elif tool == "ads_duplicate_entity":
            src = args["copy_requests"][0]["entity_id"]
            self.ents["399"] = {"status": "PAUSED"}
            resp = {"copies": [{"source_entity_id": src, "entity_id": "399", "request_index": 0}]}
        else:
            raise AssertionError(tool)
        env = {"type": "result", "is_error": False, "result": json.dumps({"ok": True, "tool": tool, "response": resp}),
               "permission_denials": [], "total_cost_usd": 0.01}
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(env), stderr="")


def _done(root, t):
    controls.wait(t["ticket_id"], 30)
    return next(x for x in controls.controls(root, 200) if x["ticket_id"] == t["ticket_id"])


def test_budget_change_updates_then_publishes_the_staged_edit_without_turning_anything_on(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    meta = Meta(draft=True)
    _live(monkeypatch, meta)
    t = controls.create(root, {"level": "campaign", "entity_id": "111", "action": "budget", "value": "6000"})
    done = _done(root, t)
    assert done["status"] == "done" and "6,000 a day" in done["result"] and "checked" in done["result"]
    tools = [c[0] for c in meta.calls]
    assert tools == ["ads_update_entity", "ads_activate_entity", "ads_get_ad_entities"]
    assert json.loads(meta.calls[0][1]["fields"]) == {"daily_budget": 600000}
    assert meta.calls[1][1]["publish_as_active"] is False


def test_budget_without_draft_mode_is_not_published_again(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    meta = Meta(draft=False)
    _live(monkeypatch, meta)
    done = _done(root, controls.create(root, {"level": "campaign", "entity_id": "111", "action": "budget", "value": 5500}))
    assert done["status"] == "done" and [c[0] for c in meta.calls] == ["ads_update_entity", "ads_get_ad_entities"]


def test_budget_typos_and_wrong_levels_are_refused(tmp_path):
    root = _brand(tmp_path)
    for body, msg in (({"level": "campaign", "entity_id": "111", "action": "budget", "value": "50000"}, "3x"),
                      ({"level": "campaign", "entity_id": "111", "action": "budget", "value": "abc"}, "number"),
                      ({"level": "ad", "entity_id": "311", "action": "budget", "value": "100"}, "campaign or an ad set"),
                      ({"level": "adset", "entity_id": "211", "action": "budget", "value": "100"}, "no daily budget")):
        with pytest.raises(ValueError, match=msg):
            controls.create(root, body)


def test_dry_run_says_exactly_what_would_change(tmp_path):
    root = _brand(tmp_path)
    t = controls.create(root, {"level": "campaign", "entity_id": "111", "action": "budget", "value": "6000"})
    assert t["status"] == "dry_run" and t["result"] == "dry run: would change the daily budget of Gold rings - TOF to 6,000 a day (now 5,000)"


def test_placements_read_live_targeting_and_change_only_placement_keys(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    meta = Meta(draft=True)
    _live(monkeypatch, meta)
    done = _done(root, controls.create(root, {"level": "adset", "entity_id": "211", "action": "placements",
                                              "exclude": ["audience_network:*", "facebook:right_hand_column"]}))
    assert done["status"] == "done", done["result"]
    tools = [c[0] for c in meta.calls]
    assert tools == ["ads_get_ad_entities", "ads_update_entity", "ads_activate_entity", "ads_get_ad_entities"]
    tgt = json.loads(meta.calls[1][1]["fields"])["targeting"]
    assert "audience_network" not in tgt["publisher_platforms"] and "right_hand_column" not in tgt["facebook_positions"]
    assert {k: tgt[k] for k in TARGETING} == TARGETING   # every other control carried over
    assert meta.ents["211"]["status"] == "ACTIVE"


def test_placements_across_a_campaign_make_one_ticket_per_live_ad_set(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    out = controls.create(root, {"level": "campaign", "entity_id": "111", "action": "placements", "exclude": "audience_network:*"})
    assert out["status"] == "fanned_out" and out["count"] == 1 and out["tickets"][0]["status"] == "dry_run"
    with pytest.raises(ValueError, match="placements like"):
        controls.create(root, {"level": "account", "action": "placements", "exclude": ["tiktok:*"]})


def test_launch_copies_the_ad_then_switches_the_copy_on(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    meta = Meta(draft=False)
    _live(monkeypatch, meta)
    done = _done(root, controls.create(root, {"level": "ad", "entity_id": "311", "action": "launch"}))
    assert done["status"] == "done" and "new ad 399" in done["result"]
    assert [c[0] for c in meta.calls] == ["ads_duplicate_entity", "ads_activate_entity", "ads_get_ad_entities"]
    assert meta.calls[1][1] == {"ad_account_id": "9", "entity_id": "399", "entity_type": "ad", "publish_as_active": True}
    assert meta.ents["311"]["status"] == "ACTIVE" and meta.ents["399"]["status"] == "ACTIVE"


def test_the_whitelist_allows_only_these_writes():
    ok = [("ads_update_entity", {"ad_account_id": "9", "entity_id": "1", "entity_type": "campaign", "fields": json.dumps({"daily_budget": 100})}),
          ("ads_update_entity", {"ad_account_id": "9", "entity_id": "1", "entity_type": "ad_set", "fields": json.dumps({"targeting": {}})}),
          ("ads_activate_entity", {"ad_account_id": "9", "entity_id": "1", "entity_type": "ad", "publish_as_active": False}),
          ("ads_duplicate_entity", {"ad_account_id": "9", "entity_type": "ad", "copy_requests": [{"entity_id": "1"}]})]
    for tool, args in ok:
        mcp_runner.check_allowed(tool, args)
    bad = [("ads_update_entity", {"ad_account_id": "9", "entity_id": "1", "entity_type": "ad", "fields": json.dumps({"daily_budget": 100})}),
           ("ads_update_entity", {"ad_account_id": "9", "entity_id": "1", "entity_type": "campaign", "fields": json.dumps({"targeting": {}})}),
           ("ads_update_entity", {"ad_account_id": "9", "entity_id": "1", "entity_type": "campaign", "fields": json.dumps({"daily_budget": 1.5})}),
           ("ads_update_entity", {"ad_account_id": "9", "entity_id": "1", "entity_type": "campaign", "fields": json.dumps({"status": "DELETED"})}),
           ("ads_activate_entity", {"ad_account_id": "9", "entity_id": "1", "entity_type": "ad", "publish_as_active": "yes"}),
           ("ads_duplicate_entity", {"ad_account_id": "9", "entity_type": "ad", "copy_requests": [{"entity_id": "1", "copy_count": 5}]}),
           ("ads_duplicate_entity", {"ad_account_id": "9", "entity_type": "campaign", "copy_requests": [{"entity_id": "1"}]}),
           ("ads_duplicate_entity", {"ad_account_id": "9", "entity_type": "ad", "copy_requests": [{"entity_id": "1"}, {"entity_id": "2"}]}),
           ("ads_create_ad", {"ad_account_id": "9"})]
    for tool, args in bad:
        with pytest.raises(mcp_runner.Refused):
            mcp_runner.check_allowed(tool, args)


def test_exclude_placements_keeps_one_and_refuses_removing_all():
    t = deploy.exclude_placements({"publisher_platforms": ["facebook"], "facebook_positions": ["feed", "story"]}, ["facebook:story"])
    assert t["publisher_platforms"] == ["facebook"] and t["facebook_positions"] == ["feed"]
    with pytest.raises(ValueError, match="every placement"):
        deploy.exclude_placements({"publisher_platforms": ["facebook"], "facebook_positions": ["feed"]}, ["facebook:*"])
