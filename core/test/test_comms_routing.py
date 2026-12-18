"""Comms routing: each open item to the right person, at the right time, with the right information, on the right
channel (core/alwayson/routing.py), using the Comms Agent's recipients from Agent Command. Synthetic data only;
nothing is sent and no model is called."""

from __future__ import annotations

import json

import yaml

from core.alwayson import routing
from core.orchestrator import agent_os

ITEMS = routing.EXAMPLE_ITEMS


def ids(rows):
    return [x["id"] for x in rows]


def box(r, role):
    return next(b for b in r.inboxes if b.person.role == role)


def routed(tmp_path, items=ITEMS):
    team, problems = routing.load_team(tmp_path)
    return routing.route(items, team, problems)


def set_recipients(root, recipients):
    (root / "config").mkdir(exist_ok=True)
    (root / "config" / "agents_os.json").write_text(json.dumps({"recipients": recipients}), encoding="utf-8")


def hide_money_from_others(root):
    (root / "people.yaml").write_text(yaml.safe_dump({"money_visible_to": "owner", "people": []}), encoding="utf-8")


# ------------------------------------------------------------------ the team comes from Agent Command
def test_default_recipients_are_the_agent_os_ones(tmp_path):
    team, problems = routing.load_team(tmp_path)
    assert [p.role for p in team] == [r["role"] for r in agent_os.DEFAULT_RECIPIENTS]
    assert problems == [] and all(p.channel == "in_app" for p in team)


def test_saved_recipients_and_channels_are_used(tmp_path):
    set_recipients(tmp_path, [{"name": "Asha", "role": "founder", "channel": "email"},
                              {"name": "Riya", "role": "meta_buyer", "channel": "WhatsApp"},
                              {"name": "Off", "role": "creative_ops", "channel": "slack", "enabled": False}])
    team, problems = routing.load_team(tmp_path)
    assert [(p.name, p.role, p.channel) for p in team] == [("Asha", "founder", "email"), ("Riya", "meta_buyer", "whatsapp")]
    assert problems == []


def test_unknown_role_and_missing_founder_are_named_never_guessed(tmp_path):
    set_recipients(tmp_path, [{"name": "Kabir", "role": "designer", "channel": "slack"},
                              {"name": "Riya", "role": "meta_buyer", "channel": "slack"}])
    team, problems = routing.load_team(tmp_path)
    assert [p.name for p in team] == ["Riya"]
    assert "Kabir: role 'designer'" in problems[0] and "no enabled founder" in problems[1]


# ------------------------------------------------------------------ right person
def test_area_from_desk_then_words():
    assert routing.area_of({"agent": "Media buyer", "title": "anything"}) == "meta"
    assert routing.area_of({"agent": "Performance analyst", "title": "x"}) == "meta"
    assert routing.area_of({"agent": "AEO board", "title": "x"}) == "seo"
    assert routing.area_of({"agent": "Always-on watch", "title": "Meta data is 4 days old"}) == "data"
    assert routing.area_of({"agent": "Always-on watch", "title": "Spend jumped on campaign Sale"}) == "meta"
    assert routing.area_of({"agent": "Always-on watch", "title": "PMax spend doubled"}) == "google"
    assert routing.area_of({"agent": "System", "title": "Hello"}) == routing.GENERAL
    assert routing.area_of({"agent": "Media buyer", "area": "creative", "title": "x"}) == "creative"   # a desk's own area wins


def test_each_role_gets_its_areas_and_the_founder_gets_everything(tmp_path):
    r = routed(tmp_path)
    founder = box(r, "founder")
    assert sorted(ids(founder.now + founder.brief)) == sorted(i["id"] for i in ITEMS)
    assert ids(box(r, "meta_buyer").now + box(r, "meta_buyer").brief) == ["ex-1", "ex-5"]          # meta, data
    assert ids(box(r, "creative_ops").now + box(r, "creative_ops").brief) == ["ex-2", "ex-4", "ex-6"]
    assert box(r, "google_buyer").now == box(r, "google_buyer").brief == []
    assert r.unassigned == []


def test_skip_items_are_ignored(tmp_path):
    r = routed(tmp_path, [{"id": "notice-1", "kind": "skip", "digest_id": 1}])
    assert all(b.now == b.brief == [] for b in r.inboxes) and r.unassigned == []


def test_without_a_founder_an_unowned_item_is_listed_never_dropped(tmp_path):
    set_recipients(tmp_path, [{"name": "Riya", "role": "meta_buyer", "channel": "slack"}])
    r = routed(tmp_path)
    assert ids(r.unassigned) == ["ex-2", "ex-3", "ex-4", "ex-6"]


# ------------------------------------------------------------------ right time
def test_p0_goes_now_to_its_owner_and_unowned_p0_to_the_founder(tmp_path):
    r = routed(tmp_path)
    assert ids(box(r, "meta_buyer").now) == ["ex-1"] and ids(box(r, "meta_buyer").brief) == ["ex-5"]
    assert ids(box(r, "creative_ops").now) == ["ex-2"]
    assert ids(box(r, "founder").now) == ["ex-3"]                       # profit: no role owns it
    assert ids(box(r, "founder").brief) == ["ex-1", "ex-2", "ex-4", "ex-5", "ex-6"]


def test_p0_reaches_the_founder_now_when_its_owner_is_switched_off(tmp_path):
    set_recipients(tmp_path, [{"name": "Asha", "role": "founder", "channel": "email"},
                              {"name": "Meera", "role": "creative_ops", "channel": "email", "enabled": False}])
    r = routed(tmp_path)
    assert "ex-2" in ids(box(r, "founder").now)


def test_order_follows_comms_priority(tmp_path):
    set_recipients(tmp_path, [{"name": "Asha", "role": "founder", "channel": "email"}])
    founder = routed(tmp_path).inboxes[0]
    assert ids(founder.now) + ids(founder.brief) == ["ex-1", "ex-2", "ex-3", "ex-4", "ex-5", "ex-6"]


# ------------------------------------------------------------------ right information
def test_money_follows_the_console_default_everyone_sees_it(tmp_path):
    r = routed(tmp_path)                                                # no people.yaml: money_visible_to viewer
    assert all(b.person.sees_money for b in r.inboxes)
    assert box(r, "meta_buyer").now[0]["facts"]["profit_at_stake"] == 2100


def test_money_hidden_from_everyone_but_the_founder_when_the_brand_says_so(tmp_path):
    hide_money_from_others(tmp_path)
    r = routed(tmp_path)
    assert [b.person.sees_money for b in r.inboxes] == [True, False, False, False]
    buyer = box(r, "meta_buyer").now[0]
    assert "profit_at_stake" not in buyer["facts"] and buyer["facts"]["spend_3d"] == 4200     # spend stays, as in the console
    assert "money" not in buyer["card"] and buyer["card"]["why"] == "No purchase since Monday" and "rubric" not in buyer
    ops = box(r, "creative_ops").now[0]
    assert "gross_margin_pct" not in ops["facts"] and ops["facts"]["units_left"] == 12
    founder = box(r, "founder").brief[0]
    assert founder["facts"]["profit_at_stake"] == 2100 and founder["card"]["money"]
    assert ITEMS[0]["facts"]["profit_at_stake"] == 2100                 # the original is never changed


# ------------------------------------------------------------------ preview
def test_preview_sends_nothing_and_writes_nothing(tmp_path, capsys):
    hide_money_from_others(tmp_path)
    before = sorted(p.name for p in tmp_path.iterdir())
    assert routing.main([str(tmp_path), "--example"]) == 0
    out = capsys.readouterr().out
    assert "Meta Media Buyer (meta_buyer) on in_app" in out and "Right now:" in out
    assert "Costs, profit and margins hidden." in out and "nothing was sent" in out
    assert routing.main([str(tmp_path), "--example", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [p["role"] for p in data["people"]] == ["founder", "meta_buyer", "google_buyer", "creative_ops"]
    assert data["unassigned"] == [] and data["problems"] == []
    assert sorted(p.name for p in tmp_path.iterdir()) == before
