"""The Value rules screen's data and its one owner action (core/engine/value_rules.py makes the proposals).

    GET  /api/desk/value-rules                 proposals per ad set, each one's latest action, the readout once applied
    POST /api/desk/value-rules/refresh         (owner) recompute from the warehouse (no Meta call)
    POST /api/desk/value-rules/apply           (owner) {adset_id, step, rule_set_id?}
    GET  /api/desk/value-rules/plan?basis=&days=   the account rule set, rules per live campaign, past campaigns
                                               (core/engine/value_rules_plan.py); basis poas|roas|aov, days 7-730
    POST /api/desk/value-rules/plan/new        {basis, days, name, source: similar|account|picked, campaign_ids}
    POST /api/desk/value-rules/plan/attach     (owner) {campaign_id, rule_set_id, basis, days, which: campaign|account}
                                               attaches one rule set to every ad set of the campaign that can take
                                               it, each through the same approved step as Attach on one ad set

What the Meta connector can and cannot do (checked read-only, 1 Dec 2026): it has no tool that creates a value rule set
(Marketing API POST /act_<id>/value_rule_set), and ads_create_ad_set's value_rules_spec only applies to a NEW ad set.
ads_update_entity takes Ads API field names for an existing ad set, and the Marketing API attaches a rule set to an
existing ad set with {value_rule_set_id, value_rules_applied: true} and detaches it with {value_rules_applied: false}.
So one click works in two halves:
  step sheet     the exact Ads Manager setup sheet (rules in order, criteria, Increase or Decrease, percent), a link to
                 the ad set, and the Marketing API body. The owner makes the rule set in Ads Manager and copies its ID.
  step attach    {rule_set_id}: an approved ticket VR-... in the decision ledger, then the connector call
                 ads_update_entity {value_rule_set_id, value_rules_applied: true} on the ad set. In Meta's draft mode
                 this is STAGED (is_draft true): nothing changes in delivery yet, and the screen says so.
  step publish   the owner's confirm: ads_activate_entity {publish_as_active: false} on the ad set publishes the staged
                 edit as it is (its on/off status never changes). Refused with Draft permission (publish in Ads Manager).
  step rollback  ads_update_entity {value_rules_applied: false}, staged the same way, then publish.
Every step goes the console's existing way (core/console/controls.py): the Ads Manager permission (read = dry run,
nothing sent; draft = staged only; publish = live after the owner's confirm), the approval in the hash-chained ledger,
the connector queue (core/act/deploy.py), one whitelisted call per Claude session (core/act/mcp_runner.py), the receipt
and a read-back of the ad set's status. Meta's reads do not return an ad set's value rule fields through the connector,
so the read-back checks the ad set is still in the state it was, and the screen says to confirm the rules in Ads Manager.
Log: outputs/value_rules/actions.jsonl (newest line per ticket wins) and the warehouse table value_rules.actions.
"""

from __future__ import annotations

import json
import secrets
import threading
from datetime import datetime
from pathlib import Path

from core.console.desk_routes import get, post

RUNNING: dict[str, threading.Thread] = {}
_LOG = threading.Lock()
_CACHE_LOCK = threading.Lock()
_SCREEN_CACHE: dict[str, tuple[tuple, dict]] = {}
STEPS = ("sheet", "attach", "publish", "rollback")
LIVE_STATES = {"staged": "Staged in Meta's draft: not live yet", "applied": "Live", "rolled_back": "Switched off",
               "rollback_staged": "Switch-off staged: not live yet"}


_NAMES = ("adset_name", "campaign_name", "name", "segment", "label_meta", "site")


def _in_brand_money(x, key: str = ""):
    """Sentences saved in proposals.json before the brand's currency was known ("the true return per rupee moves")
    read in the brand's money. Names and segment values are left as Meta has them. INR comes back unchanged."""
    from core.engine import currency
    if isinstance(x, dict):
        return {k: _in_brand_money(v, k) for k, v in x.items()}
    if isinstance(x, list):
        return [_in_brand_money(v, key) for v in x]
    if isinstance(x, str) and key not in _NAMES:
        return currency.words(x)
    return x


def _proposals(root: Path) -> dict:
    p = Path(root) / "outputs" / "value_rules" / "proposals.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        return {}


def _log_path(root: Path) -> Path:
    return Path(root) / "outputs" / "value_rules" / "actions.jsonl"


def actions(root: Path) -> list[dict]:
    """Every value-rules action, the newest state per ticket, oldest first."""
    p = _log_path(root)
    if not p.exists():
        return []
    latest: dict = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            t = json.loads(line)
        except ValueError:
            continue
        latest.pop(t.get("ticket_id"), None)
        latest[t.get("ticket_id")] = t
    return list(latest.values())


def _append(root: Path, t: dict) -> None:
    p = _log_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _LOG, p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(t, ensure_ascii=False, default=str) + "\n")
    try:   # the warehouse copy (the engine reads it to carry status into value_rules.proposals); the file is the record
        from core.console import api
        from core.engine import value_rules as vr
        con = api._rw(root)
        try:
            vr.ensure_tables(con)
            con.execute("INSERT INTO value_rules.actions VALUES (?,?,?,?,?,?,?,?,?,?)",
                        [datetime.now(), Path(root).name, t.get("adset_id"), t.get("step"), t.get("ticket_id"), t.get("status"),
                         t.get("rule_set_id"), t.get("mode"), t.get("result"), json.dumps(t, default=str)])
        finally:
            con.close()
    except Exception:
        pass


def state_by_adset(root: Path) -> dict:
    """adset_id -> {status, rule_set_id, applied_at, ticket_id, ...}: what the latest live step left behind."""
    out: dict = {}
    for t in actions(root):
        aid = str(t.get("adset_id"))
        cur = out.setdefault(aid, {"status": None, "history": []})
        cur["history"].append({k: t.get(k) for k in ("ticket_id", "step", "status", "result", "at", "finished", "rule_set_id")})
        st = t.get("status")
        if st in ("running", "failed", "dry_run", "waiting_for_agent", "not_sent") and t.get("step") != "sheet":
            cur["last_attempt"] = {k: t.get(k) for k in ("ticket_id", "step", "status", "result")}
            continue
        if t.get("step") == "sheet":
            cur.setdefault("status", None)
            cur["status"] = cur["status"] or "sheet_made"
            cur["sheet_at"] = t.get("at")
            continue
        cur.update(status=st, ticket_id=t.get("ticket_id"), rule_set_id=t.get("rule_set_id") or cur.get("rule_set_id"),
                   step=t.get("step"))
        if st == "applied":
            cur["applied_at"] = t.get("finished") or t.get("at")
        if st == "rolled_back":
            cur["rolled_back_at"] = t.get("finished") or t.get("at")
    return out


# ------------------------------------------------------------------ reads

def _vr_sig(root: Path) -> tuple:
    root = Path(root)
    files = [
        root / "outputs" / "value_rules" / "proposals.json",
        root / "outputs" / "value_rules" / "actions.jsonl",
        root / "outputs" / "act" / "mode.json",
        root / "tuning.yaml",
        root / "warehouse.duckdb",
    ]
    out = []
    for p in files:
        try:
            st = p.stat()
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((0, 0))
    return tuple(out)


def _clear_cache() -> None:
    with _CACHE_LOCK:
        _SCREEN_CACHE.clear()


@get("desk/value-rules")
def screen(root: Path, q: dict, ctx: dict) -> dict:
    from core.console import controls
    from core.engine import value_rules as vr
    root = Path(root)
    key = str(root.resolve())
    sig = _vr_sig(root)
    with _CACHE_LOCK:
        hit = _SCREEN_CACHE.get(key)
        if hit and hit[0] == sig:
            return hit[1]
    from core.engine import currency
    d = _proposals(root)
    if not d:
        return {"status": "NOT_RUN", "reason": "No proposals yet. Press Recompute (it reads the warehouse only)."}
    if not currency.is_inr():
        d = _in_brand_money(d)
    cfg = controls.config(root)
    states = state_by_adset(root)
    for a in d.get("adsets") or []:
        s = states.get(a["adset_id"]) or {}
        a["action"] = {k: v for k, v in s.items() if k != "history"}
        a["history"] = (s.get("history") or [])[-6:]
        if s.get("status") in ("applied", "rolled_back") and s.get("applied_at"):
            try:
                a["readout"] = vr.readout(root, a["adset_id"], s["applied_at"], be=d.get("breakeven_roas"))
            except Exception as e:
                a["readout"] = {"error": str(e)[:200]}
    d["mode"] = cfg.get("mode")
    d["route"] = cfg.get("route")
    d["connector"] = {
        "creates_rule_sets": False, "attaches_to_existing_ad_set": "ads_update_entity value_rule_set_id + value_rules_applied",
        "say": ("Meta's connector cannot create a value rule set, so you make it once in Ads Manager from the sheet, "
                "then paste its ID here. Attaching it to the ad set, publishing and switching it off are one click each, "
                "through your approval.")}
    d["mode_say"] = {"read": "Read only: buttons write the exact change to a file. Nothing reaches Meta.",
                     "draft": "Draft: Attach stages the rule set in Meta's draft. You publish it in Ads Manager.",
                     "publish": "Publish: Attach stages it in Meta's draft; Publish makes it live."}.get(cfg.get("mode"))
    with _CACHE_LOCK:
        _SCREEN_CACHE[key] = (sig, d)
    return d


screen.nocache = True   # this module caches on its own mtimes; writes clear immediately


# ------------------------------------------------------------------ writes (owner only)

@post("desk/value-rules/refresh", role="owner", write=True)
def refresh(root: Path, body: dict, ctx: dict) -> dict:
    from core.engine import value_rules as vr
    _clear_cache()
    res = vr.summary(vr.run(root))
    _clear_cache()
    return res


@post("desk/value-rules/apply", role="owner", write=True)
def apply_route(root: Path, body: dict, ctx: dict) -> dict:
    _clear_cache()
    res = apply(root, body, by=(ctx or {}).get("by") or "owner")
    _clear_cache()
    return res


def apply(root: Path, body: dict, by: str = "owner", runner=None, cfg: dict | None = None, wait: bool = False,
          rules: list | None = None) -> dict:
    """One step of the owner's apply flow. runner (tests): an object with run_call and read_status, like
    core.act.mcp_runner; with it the live part runs at once in this thread, so tests never start Claude or reach Meta."""
    from core.console import controls
    from core.engine import value_rules as vr
    root = Path(root)
    step = str(body.get("step") or "")
    aid = str(body.get("adset_id") or "").strip()
    if step not in STEPS or not aid.isdigit():
        raise ValueError(f"give a numeric adset_id and a step: {', '.join(STEPS)}")
    d = _proposals(root)
    item = next((a for a in d.get("adsets") or [] if a["adset_id"] == aid), None)
    if item is None:
        raise ValueError("no proposal for that ad set; press Recompute first")
    if rules is not None:   # a campaign or account rule set from the plan (the server computed it, never the body)
        item = {**item, "rules": rules}
    cfg = cfg or controls.config(root)
    acct = str(cfg.get("account_id") or d.get("account_id") or "").removeprefix("act_")
    st = state_by_adset(root).get(aid) or {}
    now = datetime.now().isoformat(timespec="seconds")
    if step == "sheet":
        if not item.get("rules"):
            raise ValueError("this ad set has no proposed rules")
        sh = item.get("sheet") or vr.sheet(item, acct)
        t = {"ticket_id": f"VS-{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}", "at": now, "by": by, "step": "sheet",
             "adset_id": aid, "adset_name": item.get("adset_name"), "status": "sheet_made", "mode": cfg.get("mode"),
             "result": "Setup sheet made. Nothing was sent to Meta.", "rules": item["rules"]}
        _append(root, t)
        return {**t, "sheet": sh}
    if step == "attach":
        rs = str(body.get("rule_set_id") or "").strip()
        if not (rs.isdigit() and 5 <= len(rs) <= 30):
            raise ValueError("rule_set_id: the rule set's number from Ads Manager (digits only)")
        if not item.get("eligible"):
            raise ValueError("this ad set cannot take value rules: " + "; ".join(item.get("reasons") or []))
        if st.get("status") in ("staged", "applied") and st.get("rule_set_id") == rs:
            raise ValueError(f"rule set {rs} is already {LIVE_STATES[st['status']].lower()} on this ad set")
        fields = {"value_rule_set_id": rs, "value_rules_applied": True}
        verb, op = f"attach value rule set {rs} to", "value_rules_attach"
        before = {"value_rule_set_id": st.get("rule_set_id") if st.get("status") == "applied" else None}
    elif step == "rollback":
        if st.get("status") not in ("applied", "staged"):
            raise ValueError("there is no value rule set on this ad set from here to switch off")
        fields = {"value_rules_applied": False}
        rs = st.get("rule_set_id")
        verb, op = "switch off the value rules on", "value_rules_detach"
        before = {"value_rule_set_id": rs, "value_rules_applied": True}
    else:   # publish
        if st.get("status") not in ("staged", "rollback_staged"):
            raise ValueError("nothing is staged on this ad set to publish")
        if cfg.get("mode") != "publish":
            raise ValueError("Draft permission: publish the staged change in Ads Manager (Review and publish). "
                             "Switch the Ads Manager permission to Publish to do it from here.")
        fields, rs = None, st.get("rule_set_id")
        verb, op = "publish the staged value-rules change on", "value_rules_publish"
        before = {"staged_ticket": st.get("ticket_id")}
    tid = f"VR-{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
    base = {"ad_account_id": acct, "entity_id": aid, "entity_type": "ad_set"}
    call = ({"tool": "ads_update_entity", "args": {**base, "fields": json.dumps(fields)}} if fields is not None
            else {"tool": "ads_activate_entity", "args": {**base, "publish_as_active": False}})
    if acct.isdigit():
        from core.act import mcp_runner
        mcp_runner.check_allowed(call["tool"], call["args"])   # the whitelist, before anything is written
    plan = {"ticket_id": tid, "op": op, "entity_type": "ad_set", "entity_id": aid, "account_id": acct, "before": before,
            "after": fields or {"published": True}, "mcp": [call],
            "api": [{"method": "POST", "path": aid, "data": fields or {"status_option": "publish_staged"}}],
            "readback": {}, "note": vr.WARNING}
    t = {"ticket_id": tid, "at": now, "by": by, "step": step, "adset_id": aid, "adset_name": item.get("adset_name"),
         "campaign_id": item.get("campaign_id"), "rule_set_id": rs, "mode": cfg.get("mode"), "route": cfg.get("route"),
         "calls": [call], "before": before, "rules": item.get("rules") if step == "attach" else None,
         "why": str(body.get("why") or "")[:300]}
    from core.act import deploy
    from core.console import api
    from core.memory.episodic_ledger import append_event
    con = api._rw(root)
    try:
        append_event(con, ticket_id=tid, event_type="approved", actor=by,
                     payload={"why": t["why"] or f"Owner chose to {verb} {item.get('adset_name')} on the Value rules screen",
                              "channel": "console", "source": "value_rules", "action": op, "level": "adset", "entity_id": aid,
                              "entity_name": item.get("adset_name"), "rule_set_id": rs, "before": before,
                              "rules": [{k: r.get(k) for k in ("order", "name", "criteria", "adj")} for r in item.get("rules") or []]
                              if step == "attach" else None})
        prepared = {"status": "ready", "plan": plan}
        if cfg.get("mode") == "read" or cfg.get("dry_run"):
            r = deploy.execute(con, root, prepared, dry_run=True, actor=by, entity_name=item.get("adset_name"))
            t.update(status="dry_run", result=f"dry run: would {verb} {item.get('adset_name')}. Nothing was sent "
                                              f"({r.get('why')}).")
        elif cfg.get("route") != "mcp":
            t.update(status="not_sent", result="not sent: the token route is not wired for owner changes yet.")
        elif not acct.isdigit():
            t.update(status="failed", result="not sent: no Meta ad account id in connections.yaml")
        else:
            r = deploy.execute(con, root, prepared, dry_run=False, executor=None, actor=by, entity_name=item.get("adset_name"))
            if not r.get("queued"):
                t.update(status="failed", result=f"not queued: {r.get('why')}")
            else:
                from core.act import mcp_runner
                if runner is not None or mcp_runner.can_run(root):
                    who = "Direct MCP" if (runner is None and mcp_runner.uses_direct_mcp(root)) else "Claude"
                    t.update(status="running", result=f"running: {who} is about to {verb} {item.get('adset_name')} in Meta")
                else:
                    t.update(status="waiting_for_agent", result=f"waiting for the agent: {call['tool']} on ad set {aid}")
        append_event(con, ticket_id=tid, event_type="note", actor="value_rules",
                     payload={"kind": "value_rules", "status": t["status"], "result": t["result"], "step": step,
                              "adset_id": aid, "rule_set_id": rs})
    finally:
        con.close()
    _append(root, t)
    if t["status"] == "running":
        if runner is not None or wait:
            return _finish(root, dict(t), runner)
        th = threading.Thread(target=_finish, args=(root, dict(t), runner), daemon=True)
        RUNNING[tid] = th
        th.start()
    return t


def _finish(root: Path, t: dict, runner=None) -> dict:
    """Run the one queued call through a headless Claude, read the ad set back, record the receipt. Never raises."""
    from core.console import controls
    with controls._LIVE:
        return _finish_one(root, t, runner)


def _finish_one(root: Path, t: dict, runner=None) -> dict:
    from core.act import deploy, mcp_runner
    from core.console import api
    from core.memory.episodic_ledger import append_event
    run = runner or mcp_runner
    root = Path(root)
    call = t["calls"][0]
    acct, aid, step = call["args"]["ad_account_id"], t["adset_id"], t["step"]
    model = mcp_runner.model_for(root)
    steps = []
    try:
        r = run.run_call(call["tool"], call["args"], cwd=root, model=model)
        steps.append({k: r.get(k) for k in ("ok", "tool", "error", "seconds", "cost_usd")} | {"response": str(r.get("response"))[:2000]})
        if not r.get("ok"):
            raise RuntimeError(f"{call['tool']} failed: {r.get('error')}")
        staged = mcp_runner.find_key(r.get("response"), "is_draft")
        errs = mcp_runner.find_key(r.get("response"), "active_errors")
        rb = run.read_status(acct, "adset", aid, cwd=root, model=model)
        live = rb.get("live") or {}
        receipt = {"steps": steps, "readback": {k: rb.get(k) for k in ("ok", "live", "error", "seconds")}, "is_draft": staged,
                   "active_errors": errs}
        if step == "publish":
            status = "rolled_back" if (t.get("before") or {}).get("staged_ticket") and _staged_step(root, aid) == "rollback" else "applied"
            say = ("Published: the value rules are live on" if status == "applied" else "Published: the value rules are off on")
        elif staged is True:
            status = "staged" if step == "attach" else "rollback_staged"
            say = ("Staged in Meta's draft (not live yet): value rule set " + str(t.get("rule_set_id")) + " on"
                   if step == "attach" else "Staged in Meta's draft (not live yet): value rules switched off on")
        else:
            status = "applied" if step == "attach" else "rolled_back"
            say = ("Meta applied it at once (no draft mode on this account): value rules live on" if step == "attach"
                   else "Meta applied it at once: value rules off on")
        if errs:
            say += f". Meta flagged: {str(errs)[:200]}"
        con = api._rw(root)
        try:
            deploy.record_receipt(con, root, t["ticket_id"], receipt, {"status": live.get("status")})
            t.update(status=status, receipt=receipt,
                     result=f"{say} {t.get('adset_name')} (ad set {live.get('effective_status') or live.get('status') or 'not read back'}). "
                            "Meta's reads do not show value rules through the connector: check the ad set in Ads Manager.")
            append_event(con, ticket_id=t["ticket_id"], event_type="note", actor="value_rules",
                         payload={"kind": "value_rules", "status": status, "result": t["result"], "readback": live,
                                  "is_draft": staged})
        finally:
            con.close()
    except Exception as e:
        q = root / "outputs" / "act" / "mcp_queue.json"
        try:
            if q.exists():
                items = json.loads(q.read_text(encoding="utf-8"))
                q.write_text(json.dumps([i for i in items if i.get("ticket_id") != t["ticket_id"]], indent=2), encoding="utf-8")
        except (OSError, ValueError):
            pass
        t.update(status="failed", result=f"not made: {str(e)[:300]}", receipt={"steps": steps})
    t["finished"] = datetime.now().isoformat(timespec="seconds")
    _append(root, t)
    RUNNING.pop(t["ticket_id"], None)
    return t


def _staged_step(root: Path, aid: str) -> str | None:
    """The step (attach or rollback) whose change is waiting in Meta's draft on this ad set."""
    for t in reversed(actions(root)):
        if str(t.get("adset_id")) == aid and t.get("status") in ("staged", "rollback_staged"):
            return t.get("step")
    return None


def wait(ticket_id: str, timeout: float | None = None) -> None:
    th = RUNNING.get(ticket_id)
    if th:
        th.join(timeout)


# ------------------------------------------------------------------ the plan: account, live campaigns, past, new

def _basis_days(d: dict) -> tuple:
    from core.engine import value_rules_plan as vp
    b = str((d or {}).get("basis") or "").lower() or None
    return (b if b in vp.BASES else None), vp.window_days((d or {}).get("days"))


@get("desk/value-rules/plan")
def plan_screen(root: Path, q: dict, ctx: dict) -> dict:
    from core.engine import value_rules_plan as vp
    b, days = _basis_days(q)
    return vp.cached(root, b, days)


plan_screen.nocache = True


@post("desk/value-rules/plan/new", role="editor")
def plan_new(root: Path, body: dict, ctx: dict) -> dict:
    from core.engine import value_rules_plan as vp
    b, days = _basis_days(body)
    src = str(body.get("source") or "similar")
    if src not in ("similar", "account", "picked"):
        raise ValueError("source: similar, account or picked")
    ids = [str(x) for x in (body.get("campaign_ids") or []) if str(x).isdigit()][:20]
    return vp.new_campaign_cached(root, b, days, name=str(body.get("name") or "")[:120], source=src, campaign_ids=ids)


@post("desk/value-rules/plan/attach", role="owner", write=True)
def plan_attach(root: Path, body: dict, ctx: dict) -> dict:
    """One rule set (made in Ads Manager from the plan's sheet) onto every ad set of a live campaign that can take
    it. Each ad set goes through apply(step attach): the approval in the ledger, the permission, the connector."""
    from core.engine import value_rules as vr
    from core.engine import value_rules_plan as vp
    root = Path(root)
    cid = str(body.get("campaign_id") or "").strip()
    rs = str(body.get("rule_set_id") or "").strip()
    if not cid.isdigit():
        raise ValueError("campaign_id: a live campaign's number")
    if not (rs.isdigit() and 5 <= len(rs) <= 30):
        raise ValueError("rule_set_id: the rule set's number from Ads Manager (digits only)")
    b, days = _basis_days(body)
    p = vp.cached(root, b, days)
    camp = next((c for c in p.get("live") or [] if c["campaign_id"] == cid), None)
    if camp is None:
        raise ValueError("that campaign is not live (or not in this plan); refresh the page")
    which = str(body.get("which") or "campaign")
    rules = (p.get("account") or {}).get("rules") if which == "account" else camp.get("rules")
    if not rules:
        raise ValueError("no rules to attach for that choice")
    targets = [a for a in camp.get("adsets") or [] if a.get("eligible")]
    if not targets:
        raise ValueError("no ad set of this campaign can take value rules: " +
                         "; ".join(sorted({r for a in camp.get("adsets") or [] for r in a.get("reasons") or []})))
    _clear_cache()
    known = {a["adset_id"] for a in _proposals(root).get("adsets") or []}
    if any(a["adset_id"] not in known for a in targets):
        vr.run(root)   # the ad set proposals file lists every live ad set; refresh it once when one is missing
    out = []
    by = (ctx or {}).get("by") or "owner"
    why = (f"Owner attached the {'account' if which == 'account' else 'campaign'} value rule set {rs} to "
           f"{camp.get('campaign_name')} on the Value rules screen ({vp.BASES[p['basis']]['short']}, "
           f"{('last ' + str(p['window']['days']) + ' days') if (p.get('window') or {}).get('days') else 'all history'})")
    for a in targets:
        try:
            t = apply(root, {"adset_id": a["adset_id"], "step": "attach", "rule_set_id": rs, "why": why}, by=by,
                      rules=rules)
            out.append({"adset_id": a["adset_id"], "adset_name": a.get("adset_name"), "status": t.get("status"),
                        "result": t.get("result"), "ticket_id": t.get("ticket_id")})
        except ValueError as e:
            out.append({"adset_id": a["adset_id"], "adset_name": a.get("adset_name"), "status": "skipped", "result": str(e)})
    _clear_cache()
    return {"ok": any(x["status"] not in ("skipped", "failed") for x in out), "campaign_id": cid, "rule_set_id": rs,
            "which": which, "adsets": out}
