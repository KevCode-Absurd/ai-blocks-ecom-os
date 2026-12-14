"""The orchestrator behind the Agent Board (PRD 21, section 1): what happens on every move, the executors, the sources
that post cards, and the pass that runs on a timer (tick) and the "ask every agent for ideas" button (propose).

    on_move(root, card_id, frm, to, by, note)   approved -> the card's executor; rejected -> feedback (memory)
    tick(root)       mirror the daily run's Meta tickets and the decision ledger, finish executing cards, sort waiting
                     rejections, then the automation level's approvals. Reads files and the warehouse only: no pull.
    propose(root)    every source posts its proposals (daily run tickets, Agent OS specialists, Plan Next blueprints,
                     catalogue stock hide and show), then tick
    run_level(root)  assist / auto approvals (manual: none)
    on_ledger_decision(root, ticket_id, decision, actor, why)   core.act.approvals.record's hook (email, Slack, console)

Executors, registered with board.register_executor (a desk may register its own for its kind):
    meta_action       the decision is already in the ledger (board.move_card runs api.decide first). The card goes to
                      Executing; the always-on worker's deployer (core.alwayson.worker watch:approvals -> core.act
                      deploy) makes the change under the validators and act.dry_run. tick moves it to Done when the
                      ledger has `executed` (or the dry-run plan is written). Nothing here calls Meta.
    stock_visibility  core.engine.catalog_stock.apply (its own ledger ticket; dry run writes the plan, nothing sent)
    creative_brief    a job record for Creative Studio (outputs/creative_studio/board_jobs.json)
    coherence_fix, outreach, retention_send, seo_fix, lp_fix, launch_blueprint, google_action, meta_insight,
    data_refresh, review (and any unknown kind)   a hand-over to the owning desk (outputs/board/handoffs/<desk>.jsonl)
                      with a link. The card stays in Executing ("handed to <desk>") until a person or the desk marks it
                      Done: a hand-over never claims the work was done.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import date, datetime
from pathlib import Path

from core.engine.currency import brand_currency
from core.orchestrator import board, feedback
from core.orchestrator.board import AUTO_ACTOR, LEDGER, ORCH

# kind -> (desk name, link, hand-over file)
DESKS = {
    "creative_brief": ("Creative Studio", "#creative-static", "creative_studio"),
    "coherence_fix": ("Coherence", "#coherence", "coherence"),
    "outreach": ("Influencers & UGC", "#creative-influencers", "influencers"),
    "retention_send": ("Retention", "#ret-overview", "retention"),
    "seo_fix": ("SEO & AEO", "#seo-audit", "seo"),
    "lp_fix": ("Landing Pages & CRO", "#lp-cro", "landing_pages"),
    "launch_blueprint": ("Launch Studio", "#launch", "launch"),
    "google_action": ("Google Ads", "#google-overview", "google_ads"),
    "meta_insight": ("Meta Ads", "#manager", "meta_ads"),
    "data_refresh": ("System & Connections", "#control-center", "system"),
    "review": ("the owner", "#board", "review"),
}
ALWAYS_ASK_KINDS = {"launch_blueprint"}       # a launch always waits for a person, at every level
STOCK_MAX_PER_DAY = 2


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ------------------------------------------------------------------ on every move

def on_move(root, card_id: str, frm: str, to: str, *, by: str, note: str = "") -> dict | None:
    if to == "approved":
        return execute(root, board.get_card(root, card_id), by=by)
    if to == "rejected":
        card = board.get_card(root, card_id)
        rej = dict(card.get("rejection") or {})
        if board.is_system(by) and not by.startswith(LEDGER):
            rej.update(status="none", system=True)          # expired or withdrawn by the orchestrator: nothing to learn
            board.update_card(root, card_id, rejection=rej)
            return rej
        if rej.get("status") != "pending":
            return rej
        if by.startswith(LEDGER):
            return rej                                      # decided by email or Slack: the next tick sorts it
        feedback.learn_soon(root, card_id, by)
        return rej
    return None


def _merge_links(a: list, b: list) -> list:
    out, seen = [], set()
    for x in (a or []) + (b or []):
        if isinstance(x, dict) and x.get("href") and x["href"] not in seen:
            seen.add(x["href"])
            out.append({"label": str(x.get("label") or x["href"]), "href": str(x["href"])})
    return out


def execute(root, card: dict, *, by: str = ORCH) -> dict:
    """Route an approved card to its executor: Executing, then Done with the result, or back to Approved with the
    error. An executor that hands work to a desk (or waits for the deployer) leaves the card in Executing."""
    cid = card["id"]
    fn = board.EXECUTORS.get(card.get("kind")) or board.EXECUTORS.get("handoff")
    name = getattr(fn, "__name__", "executor")
    board.move_card(root, cid, "executing", by=ORCH, note=f"routed to {name}", fire=False)
    try:
        res = fn(root, board.get_card(root, cid)) or {}
    except Exception as e:
        res = {"ok": False, "result": f"{type(e).__name__}: {str(e)[:300]}"}
    ok = bool(res.get("ok"))
    text = str(res.get("result") or ("done" if ok else "the executor gave no reason"))
    result = {"ok": ok, "text": text, "at": _now(), "executor": name}
    fields = {"result": result, "links": _merge_links(card.get("links") or [], res.get("links") or [])}
    if isinstance(res.get("payload"), dict):
        fields["payload"] = res["payload"]
    if not ok:
        fields["error"] = text
    board.update_card(root, cid, history={"type": "result", "ok": ok, "note": text[:300]}, **fields)
    stage = res.get("stage") or "done"
    if not ok:
        board.move_card(root, cid, "approved", by=ORCH, note=f"not done: {text[:200]}", fire=False)
        board.update_card(root, cid, error=text)
    elif stage == "done":
        board.move_card(root, cid, "done", by=ORCH, note=text[:200], fire=False)
    return board.get_card(root, cid)


# ------------------------------------------------------------------ executors

def meta_action(root, card: dict) -> dict:
    """Execute an approved Meta card immediately via controls.create when live & connected,
    or record the dry-run/queued status when dry_run is on."""
    root_p = Path(root)
    try:
        from core.act import mcp_runner
        from core.console import api, controls
        cfg = controls.config(root_p)
        dry, mode = bool(cfg["dry_run"]), cfg["mode"]
        can_live = not dry and mcp_runner.can_run(root_p)
    except Exception:
        dry, mode, can_live = True, "read", False

    if can_live:
        p = card.get("payload") or {}
        tid = str(card.get("ticket_id") or "")
        tk = (api._tickets(root_p) or {}).get(tid) or {}
        raw_act = str(tk.get("action") or p.get("action") or "").strip().lower()
        eid = str(tk.get("entity_id") or p.get("entity_id") or "").strip()
        lvl = str(tk.get("level") or p.get("level") or "campaign").strip().lower()
        if lvl == "ad_set":
            lvl = "adset"
        ctrl_act = "budget" if raw_act in BUDGET_ACTIONS else ("pause" if raw_act == "pause" else ("restart" if raw_act in ("restart", "activate", "unpause") else ""))
        if ctrl_act and eid and eid.isdigit():
            body: dict = {
                "level": lvl if lvl in ("campaign", "adset", "ad") else "campaign",
                "entity_id": eid,
                "action": ctrl_act,
                "why": str(card.get("why") or card.get("title") or "Approved on Board")[:240],
            }
            if ctrl_act == "budget":
                val = p.get("proposed_daily_budget") or p.get("budget_after") or tk.get("proposed_daily_budget")
                if val is not None:
                    body["value"] = float(val)
            if ctrl_act != "budget" or "value" in body:
                try:
                    t = controls.create(root_p, body, by=str(card.get("approved_by") or "owner"))
                    st = str(t.get("status") or "")
                    res_txt = str(t.get("result") or st)
                    if st == "blocked":
                        return {"ok": False, "result": res_txt, "links": [{"label": "Ads Manager", "href": "#manager"}]}
                    return {
                        "ok": True,
                        "stage": "done" if st == "done" else "executing",
                        "result": res_txt,
                        "payload": {**p, "control_ticket": t.get("ticket_id"), "control_status": st},
                        "links": [{"label": "Ads Manager", "href": "#manager"}],
                    }
                except Exception as exc:
                    return {"ok": False, "result": f"Meta action failed: {exc}", "links": [{"label": "Ads Manager", "href": "#manager"}]}

    txt = ("Approved in the decision ledger. The always-on agent's deployer makes this change at its next check "
           "(every 5 minutes), after the safety rules run again. ")
    if dry:
        txt += "Dry run is on (Ads Manager mode: read): the exact change is written out and nothing is sent to Meta."
    elif mode == "draft":
        txt += "Ads Manager mode is draft: the change is staged in Meta, not published."
    else:
        txt += "Ads Manager mode is publish: the change goes live in Meta."
    return {"ok": True, "stage": "executing", "result": txt, "links": [{"label": "Ads Manager", "href": "#manager"}]}


def stock_visibility(root, card: dict) -> dict:
    from core.engine import catalog_stock
    p = card.get("payload") or {}
    action = p.get("action")
    if action not in ("hide", "show"):
        return {"ok": False, "result": "the card does not say hide or show"}
    by = str(card.get("approved_by") or "owner")
    auto = by == AUTO_ACTOR
    t = catalog_stock.apply(Path(root), {"action": action, "retailer_ids": list(p.get("retailer_ids") or []),
                                         "why": card.get("title")}, by="autonomy" if auto else by, auto=auto)
    st = t.get("status")
    out = {"result": str(t.get("result") or st), "payload": {"stock_ticket": t.get("ticket_id"), "stock_status": st},
           "links": [{"label": "Catalog Stock", "href": "#stock"}]}
    if st == "dry_run":
        return {**out, "ok": True, "stage": "done"}
    if st == "running":
        return {**out, "ok": True, "stage": "executing"}
    if st == "done":
        return {**out, "ok": True, "stage": "done"}
    return {**out, "ok": False}


def _handoff_file(root, desk_id: str) -> Path:
    return Path(root) / "outputs" / "board" / "handoffs" / f"{desk_id}.jsonl"


def _handoff_record(card: dict) -> dict:
    return {"at": _now(), "card_id": card["id"], "kind": card.get("kind"), "agent": card.get("agent"),
            "title": card.get("title"), "why": card.get("why"), "payload": card.get("payload") or {},
            "approved_by": card.get("approved_by"), "status": "handed_over"}


def handoff(root, card: dict) -> dict:
    """Give the card to the desk that owns its kind. Never says the work is done."""
    desk, href, desk_id = DESKS.get(card.get("kind"), ("the owner", "#board", "review"))
    p = _handoff_file(root, desk_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(_handoff_record(card), ensure_ascii=False, default=str) + "\n")
    return {"ok": True, "stage": "executing",
            "result": f"Handed to {desk}. Not done yet: it is on that desk's list (outputs/board/handoffs/{desk_id}.jsonl). "
                      f"Move the card to Done when {desk} has finished it.",
            "links": [{"label": f"Open {desk}", "href": href}]}


def creative_brief(root, card: dict) -> dict:
    """A Creative Studio job record (outputs/creative_studio/board_jobs.json). The studio makes the creative; the
    card waits in Executing until it is made."""
    p = Path(root) / "outputs" / "creative_studio" / "board_jobs.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        jobs = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    except (OSError, ValueError):
        jobs = []
    if not isinstance(jobs, list):
        jobs = []
    if not any(j.get("card_id") == card["id"] for j in jobs if isinstance(j, dict)):
        jobs.append({"id": f"job-{card['id']}", **_handoff_record(card), "status": "queued"})
        p.write_text(json.dumps(jobs, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return {"ok": True, "stage": "executing",
            "result": "Handed to Creative Studio as a job (outputs/creative_studio/board_jobs.json). Not made yet: move "
                      "the card to Done when the creative is ready.",
            "links": [{"label": "Open Creative Studio", "href": "#creative-static"}]}


def budget_move(root, card: dict) -> dict:
    """A profit-based budget move (core/engine/weekly_moves.py): the yes runs the console's guarded budget change."""
    from core.engine import weekly_moves
    return weekly_moves.execute_budget_move(root, card)


DEFAULT_EXECUTORS = {**{k: handoff for k in DESKS}, "handoff": handoff, "creative_brief": creative_brief,
                     "meta_action": meta_action, "stock_visibility": stock_visibility, "budget_move": budget_move}
for _k, _fn in DEFAULT_EXECUTORS.items():      # a desk that registered its own executor first keeps it
    board.EXECUTORS.setdefault(_k, _fn)


# ------------------------------------------------------------------ the decision ledger

def _ro(root):
    from core.console import api
    return api._ro(Path(root))


def _ledger(root, tids: list[str]) -> dict:
    """{ticket_id: {"decision", "actor", "why", "executed", "outcome", "queued"}} from the decision ledger."""
    tids = sorted({str(t) for t in tids if t})
    if not tids or not (Path(root) / "warehouse.duckdb").exists():
        return {}
    out: dict = {}
    con = _ro(root)
    try:
        ph = ",".join(["?"] * len(tids))
        rows = con.execute(f"SELECT ticket_id, event_type, actor, CAST(payload AS VARCHAR) FROM decision_ledger "
                           f"WHERE ticket_id IN ({ph}) ORDER BY seq", tids).fetchall()
    finally:
        con.close()
    for tid, ev, actor, pl in rows:
        try:
            pl = json.loads(pl) if pl else {}
        except ValueError:
            pl = {}
        d = out.setdefault(str(tid), {})
        if ev in ("approved", "rejected") and "decision" not in d:
            d.update(decision=ev, actor=str(actor), why=str((pl or {}).get("why") or ""))
        elif ev == "executed":
            d["executed"] = pl
        elif ev == "outcome":
            d["outcome"] = pl
        elif ev == "note" and (pl or {}).get("kind") == "queued":
            d["queued"] = True
    return out


def on_ledger_decision(root, ticket_id: str, decision: str, actor: str, why: str = "") -> None:
    """A decision written to the ledger outside the board (email, Slack, WhatsApp, the old Actions route): the card
    follows. No warehouse access here (the caller holds the write connection)."""
    if board.in_ledger_decide() or decision not in ("approved", "rejected"):
        return
    if not board.board_path(root).exists():
        return
    c = board.find_card(root, ticket_id=str(ticket_id))
    if not c or c.get("stage") != "proposed":
        return
    board.move_card(root, c["id"], decision, by=f"{LEDGER}:{actor}", note=why or "")


# ------------------------------------------------------------------ sources

def _money(root, v) -> str:
    try:
        from core.engine import currency
        return currency.fmt_money(float(v or 0), currency.brand_currency(root))
    except (TypeError, ValueError):
        return "unknown"


META_KEYS = ("action", "level", "entity", "facts", "undo", "route", "route_why", "budget_now", "budget_after",
             "roas_window", "breakeven_roas", "spend", "purchases", "checks", "sim_note", "days_overdue",
             "override_allowed", "revenue_at_stake", "money", "goal_points")
BUDGET_ACTIONS = {"budget", "scale", "reduce", "reallocate_in", "reallocate_out"}


def meta_card(it: dict) -> dict:
    """post_card's arguments for one daily-run ticket (core.console.api.actions item)."""
    tid = str(it["ticket_id"])
    payload = {k: it.get(k) for k in META_KEYS if it.get(k) not in (None, "", [])}
    st = str(it.get("status") or "").lower()
    payload["blocked"] = st in ("blocked", "block") or str(it.get("route") or "").lower() == "blocked"
    payload["editable_budget"] = it.get("action") in BUDGET_ACTIONS and bool(it.get("budget_now"))
    payload["money_unit"] = "a month"
    gp = it.get("gp_at_stake")
    return {"agent": "meta_ads", "kind": "meta_action", "title": str(it.get("title") or f"{it.get('action')} {it.get('entity')}"),
            "why": str(it.get("why") or it.get("route_why") or ""), "module": "meta_ads", "payload": payload,
            "money_at_stake": gp if gp else None, "confidence": it.get("confidence"), "dedupe_key": f"ticket:{tid}",
            "ticket_id": tid, "links": [{"label": "Ads Manager", "href": "#manager"}]}


def sync_meta(root) -> dict:
    """Mirror the daily run's tickets (core/console/api.actions) and their decisions from the ledger."""
    from core.console import api
    root = Path(root)
    run_p = root / "outputs" / "act" / "daily_run.json"
    if not run_p.exists():
        return {"posted": 0, "why": "no daily run yet"}
    items = api.actions(root)["items"]
    try:
        run = json.loads(run_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        run = {}
    try:      # the full tickets, so each card carries the media buyer's whole explanation (core/orchestrator/explain)
        full = json.loads((root / "outputs" / "act" / "tickets.json").read_text(encoding="utf-8"))
        full = {str(t.get("ticket_id")): t for t in (full if isinstance(full, list) else full.values()) if isinstance(t, dict)}
    except (OSError, ValueError, AttributeError):
        full = {}
    routes = {str(t.get("ticket_id")): t.get("why") or "" for t in run.get("tickets") or [] if isinstance(t, dict)}
    deploy = {str(t.get("ticket_id")): t.get("deploy") or {} for t in run.get("tickets") or [] if isinstance(t, dict)}
    cur = brand_currency(root)
    live = {str(i["ticket_id"]) for i in items}
    stale = [c for c in board.list_cards(root, "proposed") if board.is_ledger_card(c) and c["ticket_id"] not in live]
    led = _ledger(root, list(live) + [c["ticket_id"] for c in stale])
    posted = moved = 0
    for it in items:
        tid = str(it["ticket_id"])
        kw = meta_card(it)
        if tid in full:
            try:
                from core.orchestrator import explain
                kw["explain"] = explain.from_ticket(full[tid], None, routes.get(tid, ""), cur)
            except Exception:
                pass
        c = board.post_card(root, **kw)
        posted += 0 if c.get("deduped") else 1
        if c["stage"] != "proposed":
            continue
        st = str(it.get("status") or "")
        d = led.get(tid) or {}
        if d.get("decision") in ("approved", "rejected"):
            board.move_card(root, c["id"], d["decision"], by=f"{LEDGER}:{d.get('actor')}", note=d.get("why", ""))
            moved += 1
        elif st in ("write_now", "draft_only"):
            dp = deploy.get(tid) or {}
            txt = ("Saved as a paused draft under your standing approval." if st == "draft_only"
                   else "Made under your standing approval.")
            if dp.get("dry_run"):
                txt += " Dry run: the exact change was written out, nothing was sent to Meta."
            elif dp.get("queued"):
                txt += " Queued for the Meta connector."
            board.update_card(root, c["id"], result={"ok": True, "text": txt, "at": _now(), "executor": "daily run"})
            board.move_card(root, c["id"], "done", by=LEDGER, note=txt, fire=False)
            moved += 1
    for c in stale:
        d = led.get(c["ticket_id"]) or {}
        if d.get("decision") in ("approved", "rejected"):
            board.move_card(root, c["id"], d["decision"], by=f"{LEDGER}:{d.get('actor')}", note=d.get("why", ""))
        else:
            board.move_card(root, c["id"], "rejected", by=ORCH,
                            note="Expired: a newer daily run replaced this proposal, so it can no longer be approved.")
        moved += 1
    return {"posted": posted, "moved": moved, "tickets": len(items)}


def sync_executing(root) -> dict:
    """Finish cards that wait on something outside the board: the deployer (ledger `executed`, or the dry-run plan),
    a catalogue stock ticket."""
    root = Path(root)
    cards = board.list_cards(root, "executing")
    metas = [c for c in cards if board.is_ledger_card(c)]
    led = _ledger(root, [c["ticket_id"] for c in metas]) if metas else {}
    done = 0
    for c in metas:
        d = led.get(c["ticket_id"]) or {}
        dry = root / "outputs" / "act" / "dry_run" / f"{c['ticket_id']}.json"
        txt = None
        if d.get("executed"):
            oc = (d.get("outcome") or {}).get("kind")
            txt = "Made in Meta" + (" and checked: Meta shows the change." if oc == "verified" else
                                    " but the read-back did not match: check it in Ads Manager." if oc == "readback_mismatch"
                                    else ".")
        elif dry.exists() and dry.stat().st_mtime >= _ts(c.get("approved_at")):
            txt = (f"Dry run: the exact change is written to outputs/act/dry_run/{c['ticket_id']}.json; nothing was sent "
                   "to Meta.")
        elif d.get("queued") and "Queued" not in str((c.get("result") or {}).get("text")):
            board.update_card(root, c["id"], result={**(c.get("result") or {}), "text": "Queued for the Meta connector: "
                                                    "the next Claude run makes it and reads it back."},
                              history={"type": "note", "note": "queued for the Meta connector"})
        if txt:
            board.update_card(root, c["id"], result={"ok": True, "text": txt, "at": _now(), "executor": "deployer"})
            board.move_card(root, c["id"], "done", by=ORCH, note=txt, fire=False)
            done += 1
    stock = [c for c in cards if c.get("kind") == "stock_visibility" and (c.get("payload") or {}).get("stock_ticket")]
    if stock:
        try:
            from core.console import controls
            latest = {t.get("ticket_id"): t for t in controls.controls(root, 500)}
        except Exception:
            latest = {}
        for c in stock:
            t = latest.get(c["payload"]["stock_ticket"]) or {}
            if t.get("status") == "done":
                board.update_card(root, c["id"], result={"ok": True, "text": str(t.get("result") or "done"), "at": _now(),
                                                         "executor": "catalog_stock"})
                board.move_card(root, c["id"], "done", by=ORCH, note=str(t.get("result") or "")[:200], fire=False)
                done += 1
            elif t.get("status") in ("failed", "not_sent"):
                board.move_card(root, c["id"], "approved", by=ORCH, note=f"not done: {t.get('result')}", fire=False)
                board.update_card(root, c["id"], error=str(t.get("result") or "failed"))
    return {"done": done}


def _ts(iso) -> float:
    try:
        return datetime.fromisoformat(str(iso)).timestamp() - 1
    except (TypeError, ValueError):
        return 0.0


def _agent_os_kind(a: dict) -> str:
    spec = a.get("specialist_id")
    if spec == "creative_lab":
        return "creative_brief"
    if spec == "store_commerce" and a.get("action") == "sync":
        return "data_refresh"
    if spec == "meta_ads":
        return "meta_insight"
    if spec == "google_ads":
        return "google_action"
    if spec == "retention_crm":
        return "retention_send"
    return "review"


def post_agent_os_action(root, a: dict) -> dict:
    sim = a.get("simulator_reply") or {}
    payload = {"action": a.get("action"), "entity": a.get("entity"), "priority": a.get("priority"),
               "orchestrator_score": a.get("orchestrator_score"), "scope": a.get("scope"), "money_unit": "a month"}
    if sim.get("available"):
        payload["simulator"] = sim.get("summary")
    return board.post_card(root, agent=str(a.get("specialist_id") or "orchestrator"), kind=_agent_os_kind(a),
                           title=str(a.get("title") or a.get("entity") or "Proposal"), why=str(a.get("why") or ""),
                           module="agent_os", payload=payload,
                           money_at_stake=a.get("monthly_impact") or None, confidence=sim.get("confidence"),
                           dedupe_key=f"agent_os:{a.get('id')}",
                           links=[{"label": "Open", "href": a.get("next_route")}] if a.get("next_route") else None)


def post_agent_os(root) -> dict:
    """The Agent OS specialists' cycle; their proposals become cards (daily-run tickets are mirrored by sync_meta)."""
    from core.orchestrator import agent_os
    loop = agent_os.run_orchestrator_cycle(Path(root))
    n = 0
    for a in loop.get("prioritized_actions") or []:
        if a.get("source") == "ticket":
            continue
        n += 0 if post_agent_os_action(root, a).get("deduped") else 1
    return {"posted": n, "ranked": len(loop.get("prioritized_actions") or [])}


def post_plan_next(root) -> dict:
    from core.console import plan_next
    return plan_next.post_grounded(Path(root))


def post_stock(root) -> dict:
    """Catalogue products that are sold out but still advertised (hide), and ours back in stock (show)."""
    from core.engine import catalog_stock
    root = Path(root)
    if not catalog_stock.enabled(root):
        return {"posted": 0, "why": "no catalogue delivery file"}
    rep = catalog_stock.report(root)
    n = 0
    for action, rows in (("hide", rep.get("hide") or []), ("show", [x for x in rep.get("restore") or [] if x.get("catalog_id")])):
        if not rows:
            continue
        ids = sorted(str(x["retailer_id"]) for x in rows)
        k = len(ids)
        names = ", ".join(str(x.get("name") or x["retailer_id"]) for x in rows[:3]) + (f" and {k - 3} more" if k > 3 else "")
        srcs = sorted({str(x.get("source_label") or x.get("source") or "") for x in rows} - {""})
        spend = round(sum(float(x.get("spend_7d") or 0) for x in rows), 0)
        if action == "hide":
            title = f"Hide {k} sold-out product{'s' if k != 1 else ''} in the catalogue"
            why = (f"{names}: sold out ({', '.join(srcs) or 'source unknown'}), still shown by catalogue ads. "
                   f"{_money(root, spend)} spent on them in the last 7 days.")
        else:
            title = f"Show {k} product{'s' if k != 1 else ''} again: back in stock"
            why = f"{names}: we hid them when they sold out; in stock again ({', '.join(srcs) or 'source unknown'})."
        c = board.post_card(root, agent="store_commerce", kind="stock_visibility", title=title, why=why,
                            module="catalog_stock",
                            payload={"action": action, "retailer_ids": ids, "money_unit": "7 days of spend",
                                     "products": [{k_: x.get(k_) for k_ in ("retailer_id", "name", "url", "spend_7d", "source")}
                                                  for x in rows[:20]]},
                            money_at_stake=spend if action == "hide" and spend else None,
                            confidence="high" if all(x.get("source") == "store" for x in rows) else "medium",
                            dedupe_key=f"stock:{action}:" + hashlib.sha1(",".join(ids).encode()).hexdigest()[:12],
                            links=[{"label": "Catalog Stock", "href": "#stock"}])
        n += 0 if c.get("deduped") else 1
    return {"posted": n}


SOURCES = (("meta_daily_run", sync_meta), ("agent_os", post_agent_os), ("plan_next", post_plan_next),
           ("catalog_stock", post_stock))


# ------------------------------------------------------------------ the automation level

def _board_auto_today(cards: list[dict], match) -> int:
    today = date.today().isoformat()
    return sum(1 for c in cards if c.get("approved_by") == AUTO_ACTOR and str(c.get("approved_at") or "")[:10] == today
               and match(c))


def _auto_ok(card: dict, level: str, ctx: dict) -> tuple[bool, str]:
    from core.act import autonomy
    kind = card.get("kind")
    if kind == "meta_action":
        if ctx.get("error"):
            return False, f"the autonomy settings could not be read ({ctx['error']})"
        t = ctx["tickets"].get(card.get("ticket_id"))
        p = card.get("payload") or {}
        if not t:
            return False, "the ticket is not in today's run"
        if p.get("blocked") or (t.get("validator") or {}).get("verdict") == "BLOCK" or any(
                str(x.get("status")).upper() == "FAIL" for x in p.get("checks") or []):
            return False, "a safety check failed"
        action = autonomy.action_type(t)
        if action is None:
            return False, "not an account change the autonomy dial knows"
        cur = ctx["autonomy"]
        if cur["control_mode"] != "approve":
            return False, f"control mode is {cur['control_mode'].replace('_', ' ')}: live changes are yours"
        dial = cur["actions"].get(action) or {"mode": "ask", "limits": autonomy.DEFAULT_LIMITS[action]}
        if dial["mode"] == "never":
            return False, f"you set '{action}' to never"
        if autonomy.DEFAULT_LIMITS[action].get("max_per_day") == 0:
            return False, f"'{action}' always asks (launches, placements and locations wait for you)"
        if level == "assist" and dial["mode"] != "auto":
            return False, f"your autonomy setting for '{action}' is ask"
        lim = dict(dial["limits"] if dial["mode"] == "auto" else autonomy.DEFAULT_LIMITS[action])
        for k, ceiling in autonomy.HARD_CEILING.get(action, {}).items():
            lim[k] = min(float(lim.get(k, ceiling)), ceiling)
        used = autonomy._auto_count_today(ctx["con"], action, ctx["today"]) + ctx["count"](action)
        if used >= lim.get("max_per_day", 0):
            return False, f"already {used} automatic '{action}' changes today (limit {lim.get('max_per_day', 0)})"
        ok, why = autonomy.within_limits(ctx["con"], t, action, lim, ctx["today"])
        return ok, why
    if kind == "stock_visibility":
        if ctx.get("error"):
            return False, f"the autonomy settings could not be read ({ctx['error']})"
        dial = ctx["autonomy"]["actions"].get("catalog_visibility") or {"mode": "ask"}
        if dial["mode"] == "never":
            return False, "you set catalogue hide and show to never"
        if level == "assist" and dial["mode"] != "auto":
            return False, "your autonomy setting for catalogue hide and show is ask"
        if ctx["count"]("catalog_visibility") >= STOCK_MAX_PER_DAY:
            return False, f"already {STOCK_MAX_PER_DAY} automatic stock changes today"
        return True, "sold-out products, within the daily limit"
    if level == "assist":
        return False, "no autonomy setting covers this kind of card: it waits for you"
    if kind in ALWAYS_ASK_KINDS:
        return False, "launches always wait for you"
    return True, "auto level: a hand-over to its desk (nothing is sent or spent by the board)"


def run_level(root) -> dict:
    """The orchestrator's approvals at the brand's level. Every approval goes through board.move_card, so a Meta
    ticket is approved in the decision ledger (actor autonomy:board) and its executor runs."""
    from core.act import autonomy
    root = Path(root)
    level = board.get_level(root)
    if level == "manual":
        return {"level": level, "approved": []}
    allc = board.list_cards(root)
    cards = [c for c in allc if c["stage"] == "proposed"]
    if not cards:
        return {"level": level, "approved": []}
    counts: dict[str, int] = {}

    def action_of(c):
        if c.get("kind") == "stock_visibility":
            return "catalog_visibility"
        return autonomy.TICKET_ACTION.get(str((c.get("payload") or {}).get("action") or "").lower())

    def count(action):
        return _board_auto_today(allc, lambda c: action_of(c) == action) + counts.get(action, 0)

    ctx: dict = {"today": date.today().isoformat(), "count": count, "tickets": {}}
    con = None
    if any(c.get("kind") in ("meta_action", "stock_visibility") for c in cards):
        try:
            from core.console import api
            ctx["tickets"] = api._tickets(root)
            con = _ro(root)
            ctx["con"] = con
            ctx["autonomy"] = autonomy.current(con)
        except Exception as e:
            ctx["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    go, wait = [], []
    try:
        for c in cards:
            try:
                ok, why = _auto_ok(c, level, ctx)
            except Exception as e:
                ok, why = False, f"{type(e).__name__}: {str(e)[:120]}"
            if ok:
                a = action_of(c)
                if a:
                    counts[a] = counts.get(a, 0) + 1
                go.append((c, why))
            else:
                wait.append((c, why))
    finally:
        if con is not None:
            con.close()
    approved = []
    for c, why in go:
        try:
            board.move_card(root, c["id"], "approved", by=AUTO_ACTOR, note=f"{level} level: {why}")
            approved.append(c["id"])
        except (ValueError, TimeoutError) as e:
            board.update_card(root, c["id"], auto_wait=str(e)[:300])
    for c, why in wait:
        if c.get("auto_wait") != why:
            board.update_card(root, c["id"], auto_wait=why)
    return {"level": level, "approved": approved, "waiting": len(wait)}


# ------------------------------------------------------------------ tick and propose

def _step(out: dict, name: str, fn, *a, **kw):
    t0 = time.perf_counter()
    try:
        r = fn(*a, **kw)
        out[name] = {"ok": True, **(r if isinstance(r, dict) else {"n": r}), "ms": round((time.perf_counter() - t0) * 1000)}
    except Exception as e:
        out[name] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}",
                     "ms": round((time.perf_counter() - t0) * 1000)}


def tick(root, *, by: str = ORCH, sync: bool = True) -> dict:
    """The orchestrator's pass: mirror the ledger, finish what waits outside the board, sort waiting rejections, then
    the level's approvals. No pull, no model call except the rejection sort (Claude Haiku, on the owner's plan)."""
    root = Path(root)
    out: dict = {"at": _now(), "by": by}
    if sync:
        _step(out, "meta", sync_meta, root)
    _step(out, "executing", sync_executing, root)
    _step(out, "learned", feedback.process_pending, root)
    _step(out, "level", run_level, root)
    board.stamp(root, last_tick={"at": out["at"], "by": by,
                                 "errors": [k for k, v in out.items() if isinstance(v, dict) and v.get("ok") is False]})
    return out


def propose(root, *, by: str = ORCH) -> dict:
    """Ask every agent for fresh ideas: each source posts its cards (de-duplicated), then the orchestrator's pass."""
    root = Path(root)
    out: dict = {"at": _now(), "by": by, "sources": {}}
    for name, fn in SOURCES:
        _step(out["sources"], name, fn, root)
    out["tick"] = tick(root, by=by, sync=False)
    _step(out, "explained", write_explanations, root)
    posted = sum(int(v.get("posted") or 0) for v in out["sources"].values() if isinstance(v, dict))
    out["posted"] = posted
    board.stamp(root, last_propose={"at": out["at"], "by": by, "posted": posted,
                                    "errors": [k for k, v in out["sources"].items() if not v.get("ok")]})
    return out


def write_explanations(root, limit: int = 12) -> dict:
    """The communications agent rewrites the newest proposed cards that only have the rules version of their
    explanation, in a human voice (one model call, numbers checked in code; core/orchestrator/explain.write)."""
    from core.orchestrator import explain
    todo = [c for c in board.list_cards(root, "proposed")
            if (c.get("explain") or {}).get("written_by", "rules") in ("rules", "")][:limit]
    if not todo:
        return {"written": 0}
    items = [{"id": c["id"], "draft": c.get("explain") or explain.from_card(c, Path(root)),
              "facts": {"title": c.get("title"), "why": c.get("why"), "agent": c.get("agent"), "kind": c.get("kind"),
                        "money_at_stake": c.get("money_at_stake"), "confidence": c.get("confidence"),
                        "payload": {k: v for k, v in (c.get("payload") or {}).items() if isinstance(v, (int, float, str, list))}}}
             for c in todo]
    got = explain.write(Path(root), items)
    n = 0
    for c in todo:
        ex = got.get(c["id"])
        if ex and ex.get("written_by") not in ("rules", "", None):
            board.update_card(root, c["id"], by=ORCH, explain=ex)
            n += 1
    return {"written": n, "tried": len(todo)}


def agent_stats(root) -> dict:
    """Per agent: cards by stage and how many rules it was taught (the Agents tab)."""
    out: dict = {}
    try:
        cards = board.list_cards(root)
    except Exception:
        cards = []
    for c in cards:
        s = out.setdefault(c["agent"], {st: 0 for st in board.STAGES})
        s[c["stage"]] = s.get(c["stage"], 0) + 1
    for a in list(out) + [p.stem for p in (Path(root) / "memory" / "agents").glob("*.md")]:
        s = out.setdefault(a, {st: 0 for st in board.STAGES})
        s["rules"] = len(feedback.rules_for(root, a))
        s["cases"] = len(feedback.cases_for(root, a))
    return out
