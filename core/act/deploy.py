"""Write actions: turn a ticket into the exact Meta change, pass every gate, make it, read it back, keep the undo.

Operations: pause, restart, budget, bid_strategy, duplicate_draft, enhancements_off, placements.

Two ways to make the change, the same plan for both:
  connector  the Meta Ads connector (ads_update_entity, ads_activate_entity, ads_duplicate_entity). The plan's calls
             go to outputs/act/mcp_queue.json; the AI runs them and `python -m core.act receipt` records the result.
  token      a Marketing API token with ads_management in clients/<brand>/.env (META_WRITE_TOKEN), never the
             Conversions API token.

Gates, all in code, in this order:
  1. validators.py on the ticket (hard rules, compliance, sale-only winners, spend cap, kill floor, signal QA)
  2. the autonomy route: view only, drafts paused, ask the owner, or the owner's standing approval within limits
  3. an `approved` event for this ticket in the ledger (R2): from the owner, or from the actor `autonomy` when the
     owner's standing approval covers it (kind `auto_approved`)
  4. act.dry_run false in the brand's tuning (true by default: the plan is written, nothing is sent)
Exactly once: a ticket with an `executed` row is never written again; an API write logs a `note` of kind `intent`
first, and an intent with no `executed` after it (a crash mid-write) is read back from Meta before anything is sent.
A connector create whose reply was lost leaves the same open intent (record_unconfirmed), and no route repeats it.
After the write: `executed` with the before-state, then a read-back from Meta -> an `outcome` event with kind
`verified` or `readback_mismatch`.
Undo replays the before-state as its own approved write.
"""

from __future__ import annotations

import json
import sys
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from core.act import autonomy, launch_defaults
from core.memory.episodic_ledger import append_event
from core.engine.paths import AGENT_DIR  # the brand's pack version (core/pack/versions.py)

REPO = Path(__file__).resolve().parents[2]
BID_API = {"highest volume": "LOWEST_COST_WITHOUT_CAP", "lowest cost": "LOWEST_COST_WITHOUT_CAP",
           "cost per result goal": "COST_CAP", "cost cap": "COST_CAP", "bid cap": "LOWEST_COST_WITH_BID_CAP",
           "roas goal": "LOWEST_COST_WITH_MIN_ROAS"}
ENTITY = {"campaign": "campaign", "adset": "ad_set", "ad_set": "ad_set", "ad": "ad"}
OPS = {"pause": "pause", "kill": "pause", "restart": "restart", "unpause": "restart", "scale": "budget",
       "reduce": "budget", "reallocate_in": "budget", "reallocate_out": "budget", "bid_strategy": "bid_strategy",
       "cost_cap": "bid_strategy", "bid_cap": "bid_strategy", "duplicate": "duplicate_draft",
       "duplicate_draft": "duplicate_draft", "launch_test": "duplicate_draft", "enhancements_off": "enhancements_off",
       "exclude_placements": "placements", "restore_targeting": "restore_targeting",
       "budget": "budget", "placements": "placements", "launch": "duplicate_draft"}


# Every placement Meta offers, by platform (Advantage+ placements = all of them). Excluding one from an ad set on
# Advantage+ placements writes this list minus the excluded ones as manual placements.
ALL_POSITIONS = {
    "facebook": ["feed", "profile_feed", "marketplace", "video_feeds", "right_hand_column", "story", "facebook_reels",
                 "facebook_reels_overlay", "instream_video", "search", "notification"],
    "instagram": ["stream", "profile_feed", "explore", "explore_home", "story", "reels", "profile_reels", "ig_search"],
    "audience_network": ["classic", "rewarded_video"],
    "messenger": ["messenger_home", "story", "sponsored_messages"],
    "threads": ["threads_stream"],
}
PLACEMENT_KEYS = {"publisher_platforms", "device_platforms", *(f"{k}_positions" for k in ALL_POSITIONS)}


def exclude_placements(targeting: dict, drop: list[str]) -> dict:
    """targeting with the given placements removed ("audience_network:*" a whole platform, "facebook:right_hand_column"
    one position). Every other key is carried over unchanged. An ad set on Advantage+ placements starts from all of them."""
    tgt = json.loads(json.dumps(targeting or {}))
    gone = {tuple(x.split(":", 1)) if ":" in x else (x, "*") for x in drop}
    plats = list(tgt.get("publisher_platforms") or ALL_POSITIONS)
    for plat in plats:
        k = f"{plat}_positions"
        if plat in ALL_POSITIONS and not tgt.get(k):
            tgt[k] = list(ALL_POSITIONS[plat])
    keep = []
    for plat in plats:
        k = f"{plat}_positions"
        if (plat, "*") in gone:
            tgt.pop(k, None)
            continue
        if tgt.get(k):
            tgt[k] = [x for x in tgt[k] if (plat, x) not in gone]
            if not tgt[k]:
                tgt.pop(k)
                continue
        keep.append(plat)
    if not keep:
        raise ValueError("that would remove every placement; keep at least one")
    tgt["publisher_platforms"] = keep
    return tgt


def minor(rupees) -> int:
    return int(round(float(rupees) * 100))


def api_bid(label) -> str | None:
    if label is None:
        return None
    s = str(label)
    return s if s.isupper() else BID_API.get(s.strip().lower(), s)


@dataclass
class Plan:
    ticket_id: str
    op: str
    entity_type: str
    entity_id: str
    account_id: str
    before: dict
    after: dict
    mcp: list = field(default_factory=list)
    api: list = field(default_factory=list)
    readback: dict = field(default_factory=dict)   # field -> expected value after the write
    note: str = ""


def build(ticket: dict, live: dict, account_id: str, preset: dict | None = None) -> Plan:
    """`live` is the entity as Meta has it now (status, daily_budget in rupees, bid_strategy, bid_amount, targeting)."""
    op = OPS.get(str(ticket.get("action")))
    if not op:
        raise ValueError(f"no write for action {ticket.get('action')!r}")
    et = ENTITY[str(ticket.get("level", "campaign"))]
    eid = str(ticket["entity_id"])
    acct = str(account_id).removeprefix("act_")
    base = {"ad_account_id": acct, "entity_id": eid, "entity_type": et}
    p = Plan(ticket.get("ticket_id", ""), op, et, eid, acct, before={}, after={})

    if op == "pause":
        p.before, p.after = {"status": live.get("status")}, {"status": "PAUSED"}
        p.mcp = [{"tool": "ads_update_entity", "args": {**base, "fields": json.dumps({"status": "PAUSED"})}}]
        p.api = [{"method": "POST", "path": eid, "data": {"status": "PAUSED"}}]
        p.readback = {"status": "PAUSED"}
    elif op == "restart":
        p.before, p.after = {"status": live.get("status")}, {"status": "ACTIVE"}
        p.mcp = [{"tool": "ads_activate_entity", "args": dict(base)}]
        p.api = [{"method": "POST", "path": eid, "data": {"status": "ACTIVE"}}]
        p.readback = {"status": "ACTIVE"}
        p.note = "Parents must be on for delivery."
    elif op == "budget":
        new = ticket.get("proposed_daily_budget")
        if new is None or live.get("daily_budget") in (None, ""):
            raise ValueError("budget change needs the live daily budget and the proposed one")
        p.before, p.after = {"daily_budget": float(live["daily_budget"])}, {"daily_budget": float(new)}
        p.mcp = [{"tool": "ads_update_entity", "args": {**base, "fields": json.dumps({"daily_budget": minor(new)})}}]
        p.api = [{"method": "POST", "path": eid, "data": {"daily_budget": minor(new)}}]
        p.readback = {"daily_budget": float(new)}
    elif op == "bid_strategy":
        strat = api_bid(ticket.get("proposed_bid_strategy"))
        amt = ticket.get("proposed_bid_amount")
        p.before = {"bid_strategy": api_bid(live.get("bid_strategy")), "bid_amount": live.get("bid_amount")}
        p.after = {"bid_strategy": strat, "bid_amount": amt}
        targets = [(eid, et)] if et == "ad_set" else [(str(a), "ad_set") for a in ticket.get("adset_ids") or []]
        if et == "campaign":
            f = {"bid_strategy": strat}
            p.mcp.append({"tool": "ads_update_entity", "args": {**base, "fields": json.dumps(f)}})
            p.api.append({"method": "POST", "path": eid, "data": f})
        for aid, _ in targets:
            f = {"bid_strategy": strat} if et == "ad_set" else {}
            if amt is not None and strat != "LOWEST_COST_WITHOUT_CAP":
                f["bid_amount"] = minor(amt)
            if f:
                p.mcp.append({"tool": "ads_update_entity", "args": {**base, "entity_id": aid, "entity_type": "ad_set",
                                                                     "fields": json.dumps(f)}})
                p.api.append({"method": "POST", "path": aid, "data": f})
        p.readback = {"bid_strategy": strat}
        p.note = "A bid change can restart learning; the ticket's rollback trigger is watched daily."
    elif op == "duplicate_draft":
        p.after = {"copy_status": "PAUSED"}
        p.mcp = [{"tool": "ads_duplicate_entity", "args": {"ad_account_id": acct, "entity_type": et,
                                                           "copy_requests": [{"entity_id": eid}]}}]
        edge = {"campaign": "copies", "ad_set": "copies", "ad": "copies"}[et]
        p.api = [{"method": "POST", "path": f"{eid}/{edge}",
                  "data": {"status_option": "PAUSED", **({"deep_copy": "true"} if et != "ad" else {})}}]
        p.note = "The copy starts paused. Switching it on is its own ticket."
    elif op == "enhancements_off":
        if et != "ad":
            raise ValueError("creative extras are switched off per ad")
        pay = launch_defaults.enhancement_payload(preset or launch_defaults.load())
        p.before = {"enhancements_on": live.get("enhancements_on") or []}
        p.after = {"enhancements_on": []}
        p.mcp = [{"tool": "ads_update_entity", "args": {**base, "fields": json.dumps(pay)}}]
        p.note = ("Connector only: Meta makes a new creative for the ad, which goes back to review and may restart "
                  "learning. The ad keeps delivering until the new one passes.")
        p.readback = {"enhancements_on": []}
    elif op == "placements":
        if et != "ad_set":
            raise ValueError("placements are set per ad set")
        p.before = {"targeting": json.loads(json.dumps(live.get("targeting") or {}))}
        tgt = exclude_placements(live.get("targeting") or {}, list(ticket.get("placements") or []))
        p.after = {"targeting": tgt}
        p.mcp = [{"tool": "ads_update_entity", "args": {**base, "fields": json.dumps({"targeting": tgt})}}]
        p.api = [{"method": "POST", "path": eid, "data": {"targeting": json.dumps(tgt)}}]
        p.note = "A targeting write replaces the whole spec; every other audience control is carried over unchanged."
    elif op == "restore_targeting":
        tgt = ticket.get("targeting") or {}
        p.before, p.after = {"targeting": live.get("targeting")}, {"targeting": tgt}
        p.mcp = [{"tool": "ads_update_entity", "args": {**base, "fields": json.dumps({"targeting": tgt})}}]
        p.api = [{"method": "POST", "path": eid, "data": {"targeting": json.dumps(tgt)}}]
    return p


def undo_ticket(executed: dict) -> dict:
    """A ticket that puts the before-state back."""
    op, before = executed["op"], executed["before"]
    t = {"ticket_id": f"{executed['ticket_id']}-UNDO", "level": executed["entity_type"], "entity_id": executed["entity_id"],
         "entity_name": executed.get("entity_name"), "undo_of": executed["ticket_id"]}
    if op == "pause":
        return {**t, "action": "restart" if before.get("status") == "ACTIVE" else "noop"}
    if op == "restart":
        return {**t, "action": "pause"}
    if op == "budget":
        return {**t, "action": "reduce", "current_daily_budget": executed["after"]["daily_budget"],
                "proposed_daily_budget": before["daily_budget"]}
    if op == "bid_strategy":
        return {**t, "action": "bid_strategy", "proposed_bid_strategy": before.get("bid_strategy"),
                "proposed_bid_amount": before.get("bid_amount"),
                "adset_ids": executed.get("adset_ids")}
    if op == "placements":
        return {**t, "action": "restore_targeting", "targeting": before.get("targeting")}
    if op == "duplicate_draft":
        return {**t, "action": "noop", "note": "the copy was created paused; delete it in Ads Manager if unwanted"}
    return {**t, "action": "noop"}


# ------------------------------------------------------------------ gates

def _validators():
    sys.path.insert(0, str(AGENT_DIR))
    import validators
    return validators


def approvals(con, ticket_id: str) -> set[str]:
    """Event types for the ticket; a standing-approval `approved` shows as `auto_approved`."""
    rows = con.execute("SELECT event_type, actor FROM decision_ledger WHERE ticket_id = ?", [ticket_id]).fetchall()
    return {"auto_approved" if (e == "approved" and a == "autonomy") else e for e, a in rows}


def prepare(con, root: Path, ticket: dict, live: dict, account_id: str, *, brain: dict, today: str,
            signal_status: str | None = None, preset: dict | None = None, dry_run: bool = False) -> dict:
    """Run the gates. Writes `validated` (and `approved` by `autonomy` when the owner's standing approval covers it).
    Budget numbers are worked out again from the warehouse and the live read (core/act/spend_facts.py), never taken
    from the ticket; when they cannot be checked, a live change (dry_run False, the default) is blocked."""
    plan = build(ticket, live, account_id, preset)
    t = {**ticket, "payload": {"op": plan.op, "body": plan.after}}
    facts = None
    if ticket.get("proposed_daily_budget") is not None:
        from core.act import spend_facts
        facts = spend_facts.recompute(root, ticket, con=con, current=(live or {}).get("daily_budget"))
    v = _validators().run_all(t, brain, signal_status=signal_status, approved={ticket.get("ticket_id")},
                              brand_root=root, today=today, facts=facts, for_write=not dry_run)
    tid = ticket.get("ticket_id")
    append_event(con, ticket_id=tid, event_type="validated", actor="validators",
                 payload={"verdict": v["verdict"], "blocks": [c for c in v["checks"] if c["status"] == "BLOCK"]})
    if v["verdict"] == "BLOCK":
        return {"status": "blocked", "why": "; ".join(c["reason"] for c in v["checks"] if c["status"] == "BLOCK"),
                "validator": v, "plan": asdict(plan)}
    r = autonomy.route(con, ticket, today)
    seen = approvals(con, tid)
    if "rejected" in seen:
        return {"status": "rejected", "why": "the owner rejected it", "validator": v, "plan": asdict(plan)}
    if r.decision == "write_now" and "approved" not in seen:
        append_event(con, ticket_id=tid, event_type="approved", actor="autonomy",
                     payload={"kind": "auto_approved", "action": r.action, "standing_approval": r.reason})
        seen.add("auto_approved")
    status = {"view_only": "view_only", "blocked": "blocked", "draft_only": "draft_only"}.get(r.decision)
    if status is None:
        status = "ready" if seen & {"approved", "auto_approved"} else "waiting_for_owner"
    if status == "draft_only" and plan.op not in ("duplicate_draft",):
        status = "view_only"
    return {"status": status, "why": r.reason, "route": r.decision, "validator": v, "plan": asdict(plan)}


# ------------------------------------------------------------------ execute

class ApiExecutor:
    """Marketing API with an ads_management token. `http(method, url, data)` is injectable for tests."""

    def __init__(self, token: str, version: str = "v25.0", http=None):
        self.token, self.version, self.http = token, version, http or _http

    def run(self, plan: dict) -> list[dict]:
        out = []
        for c in plan["api"]:
            out.append(self.http(c["method"], f"https://graph.facebook.com/{self.version}/{c['path']}",
                                 {**c["data"], "access_token": self.token}))
        return out

    def read(self, entity_id: str, fields: list[str]) -> dict:
        return self.http("GET", f"https://graph.facebook.com/{self.version}/{entity_id}",
                         {"fields": ",".join(fields), "access_token": self.token})


def _http(method: str, url: str, data: dict) -> dict:
    import urllib.parse
    import urllib.request
    body = urllib.parse.urlencode({k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in data.items()})
    req = urllib.request.Request(url + ("?" + body if method == "GET" else ""), data=None if method == "GET" else body.encode(),
                                 method=method)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode() or "{}")


def normalise_live(d: dict) -> dict:
    """Meta returns budgets in minor units and bid strategies as API names; compare like with like."""
    out = dict(d)
    if out.get("daily_budget") not in (None, ""):
        v = float(out["daily_budget"])
        out["daily_budget"] = v / 100 if out.pop("_minor_units", True) else v
    if out.get("bid_strategy"):
        out["bid_strategy"] = api_bid(out["bid_strategy"])
    return out


def mismatches(expected: dict, live_after: dict) -> list[str]:
    bad = []
    for k, want in expected.items():
        got = live_after.get(k)
        if k == "status":
            got = got or live_after.get("configured_status")
        if k == "daily_budget" and got is not None:
            ok = abs(float(got) - float(want)) < 0.5
        elif k == "enhancements_on":
            ok = not [f for f in (got or []) if f not in (want or [])]
        else:
            ok = got == want
        if not ok:
            bad.append(f"{k}: expected {want!r}, Meta shows {got!r}")
    return bad


def executed_at(con, ticket_id: str) -> str | None:
    """When the ticket's change was made (its first `executed` row), or None if it never was."""
    r = con.execute("SELECT created_at FROM decision_ledger WHERE ticket_id = ? AND event_type = 'executed' "
                    "ORDER BY seq LIMIT 1", [ticket_id]).fetchone()
    return f"{str(r[0])[:16]} UTC" if r else None


def open_intent(con, ticket_id: str) -> dict | None:
    """The last write intent with no `executed` after it: a write that started and was never confirmed (a crash)."""
    rows = con.execute("SELECT event_type, CAST(payload AS VARCHAR) FROM decision_ledger WHERE ticket_id = ? "
                       "AND event_type IN ('note', 'executed') ORDER BY seq", [ticket_id]).fetchall()
    pending = None
    for ev, pl in rows:
        if ev == "executed":
            pending = None
            continue
        p = json.loads(pl or "{}")
        if p.get("kind") == "intent":
            pending = p
    return pending


CREATE_OPS = {"duplicate_draft", "launch_new"}   # these make a new object, so a second write can make a second one
CHECK_COPY = "a copy was started earlier and never confirmed; check Ads Manager for it before trying again"


def record_unconfirmed(con, ticket_id: str, *, op: str, entity_id: str, tool: str, why: str, actor: str) -> None:
    """A create sent through the connector got no answer and Meta could not say whether it was made: leave an open
    intent, the same mark a crash mid-write leaves, so execute() refuses to make it a second time."""
    append_event(con, ticket_id=ticket_id, event_type="note", actor=actor,
                 payload={"kind": "intent", "intent_id": uuid.uuid4().hex[:12], "op": op, "entity_id": entity_id,
                          "route": "connector", "unconfirmed": tool, "why": why[:400]})


def _read_fields(expected: dict) -> list[str]:
    return sorted({*expected, "configured_status"} - {"enhancements_on"})


def _reconcile(con, plan: dict, executor, rec: dict, actor: str, intent: dict) -> dict | None:
    """After a crash mid-write: read the entity back. If Meta already shows the change, record it once (route
    `reconciled`) and verify; return None when the write still has to be made."""
    expected = plan["readback"] or plan["after"]
    live = normalise_live(executor.read(plan["entity_id"], _read_fields(expected)))
    if not expected or mismatches(expected, live):
        return None
    append_event(con, ticket_id=plan["ticket_id"], event_type="executed", actor=actor,
                 payload={**rec, "route": "reconciled", "intent_id": intent.get("intent_id"), "receipt": {}})
    return {**verify(con, plan, live), "reconciled": True}


def execute(con, root: Path, prepared: dict, *, dry_run: bool, executor: ApiExecutor | None = None,
            actor: str = "deployer", entity_name: str | None = None) -> dict:
    """Make the change, exactly once. With no executor the connector route is used: the calls are queued for the AI
    to run. A ticket that already has an `executed` row is never written again. An API write logs an intent first;
    if an intent has no `executed` after it (the app stopped mid-write), Meta is read back before anything is sent."""
    plan = prepared["plan"]
    if prepared["status"] not in ("ready", "draft_only"):
        return {"done": False, "why": f"not ready: {prepared['status']} ({prepared.get('why', '')})"}
    if prepared["status"] == "ready" and not approvals(con, plan["ticket_id"]) & {"approved", "auto_approved"}:
        return {"done": False, "why": "no approval in the ledger (R2)"}
    out_dir = Path(root) / "outputs" / "act"
    out_dir.mkdir(parents=True, exist_ok=True)
    if dry_run:
        (out_dir / "dry_run").mkdir(exist_ok=True)
        (out_dir / "dry_run" / f"{plan['ticket_id']}.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
        return {"done": False, "dry_run": True, "why": "act.dry_run is on: the exact change is written, nothing sent"}
    when = executed_at(con, plan["ticket_id"])
    if when:
        return {"done": False, "already": True, "why": f"already made {when}"}
    rec = {"op": plan["op"], "ticket_id": plan["ticket_id"], "entity_type": plan["entity_type"],
           "entity_id": plan["entity_id"], "entity_name": entity_name, "before": plan["before"], "after": plan["after"]}
    if executor is None:
        if plan["op"] in CREATE_OPS and open_intent(con, plan["ticket_id"]) is not None:
            return {"done": False, "why": CHECK_COPY if plan["op"] == "duplicate_draft" else
                    "this launch was started earlier and never confirmed; check Ads Manager for it before trying again"}
        q = out_dir / "mcp_queue.json"
        items = json.loads(q.read_text(encoding="utf-8")) if q.exists() else []
        items = [i for i in items if i["ticket_id"] != plan["ticket_id"]] + [
            {"ticket_id": plan["ticket_id"], "calls": plan["mcp"], "readback": plan["readback"], "record": rec}]
        q.write_text(json.dumps(items, indent=2), encoding="utf-8")
        append_event(con, ticket_id=plan["ticket_id"], event_type="note", actor=actor,
                     payload={"kind": "queued", "route": "connector", "calls": len(plan["mcp"])})
        return {"done": False, "queued": True, "why": "queued for the Meta connector; record the receipt after"}
    if not plan["api"]:
        return {"done": False, "why": "this change is connector-only"}
    pending = open_intent(con, plan["ticket_id"])
    if pending is not None:
        done = _reconcile(con, plan, executor, rec, actor, pending)
        if done is not None:
            return done
        if plan["op"] == "duplicate_draft":   # a copy cannot be read back, so a second write could make a second copy
            return {"done": False, "why": CHECK_COPY}
    intent_id = uuid.uuid4().hex[:12]
    append_event(con, ticket_id=plan["ticket_id"], event_type="note", actor=actor,
                 payload={"kind": "intent", "intent_id": intent_id, "op": plan["op"], "entity_id": plan["entity_id"],
                          "before": plan["before"], "after": plan["after"]})
    receipt = executor.run(plan)
    append_event(con, ticket_id=plan["ticket_id"], event_type="executed", actor=actor,
                 payload={**rec, "route": "api", "intent_id": intent_id, "receipt": receipt})
    live_after = normalise_live(executor.read(plan["entity_id"], _read_fields(plan["readback"])))
    return verify(con, plan, live_after)


def record_receipt(con, root: Path, ticket_id: str, receipt: dict, live_after: dict) -> dict:
    """After the AI ran a queued connector write: log it, then check the read-back."""
    q = Path(root) / "outputs" / "act" / "mcp_queue.json"
    items = json.loads(q.read_text(encoding="utf-8")) if q.exists() else []
    item = next((i for i in items if i["ticket_id"] == ticket_id), None)
    if item is None:
        return {"done": False, "why": f"{ticket_id} is not in the connector queue"}
    when = executed_at(con, ticket_id)
    if when:   # recorded before (a second receipt for the same write): never a second `executed` row
        q.write_text(json.dumps([i for i in items if i["ticket_id"] != ticket_id], indent=2), encoding="utf-8")
        return {"done": False, "already": True, "why": f"already made {when}"}
    append_event(con, ticket_id=ticket_id, event_type="executed", actor="deployer",
                 payload={**item["record"], "route": "connector", "receipt": receipt})
    q.write_text(json.dumps([i for i in items if i["ticket_id"] != ticket_id], indent=2), encoding="utf-8")
    return verify(con, {"ticket_id": ticket_id, "readback": item["readback"]}, normalise_live(live_after))


def verify(con, plan: dict, live_after: dict) -> dict:
    bad = mismatches(plan["readback"], live_after)
    append_event(con, ticket_id=plan["ticket_id"], event_type="outcome", actor="deployer",
                 payload={"kind": "readback_mismatch" if bad else "verified", "mismatches": bad,
                          "live": {k: live_after.get(k) for k in plan["readback"]}})
    return {"done": True, "verified": not bad, "mismatches": bad}


def executed_record(con, ticket_id: str) -> dict | None:
    r = con.execute("SELECT CAST(payload AS VARCHAR) FROM decision_ledger WHERE ticket_id = ? AND event_type = 'executed' "
                    "ORDER BY seq DESC LIMIT 1", [ticket_id]).fetchone()
    return json.loads(r[0]) if r else None
