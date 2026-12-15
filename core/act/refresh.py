"""The daily run: sync what is new, rerun the rules, route every ticket, and report.

    1. sync          new days plus the short look-back window (core/connect/sync.py); history is never re-fetched
    2. rules         baseline pause/hold/scale tickets (decision-planner), bid ladder, placement review
    3. checks        structure and creative diversity, early read on launches in their first 14 days; shipping (optional:
                     where orders fail by region, courier and campaign; location tickets for the owner's yes)
    4. reconcile     Mondays (last full week) and the first days of a month (last full month), or whenever unchecked
    5. route         each ticket: validators -> autonomy dial -> card to the owner's channel, or a standing-approval
                     write (dry run by default; the connector route queues the calls for the AI)
Writes outputs/act/daily_run.json and daily_run.md. Costs no AI tokens on the token route; on the connector route
the AI only runs the queued read and write calls.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from core.act import autonomy, bid_ladder, deploy, early_read, launch_defaults, notify, reconcile, structure
from core.engine.currency import brand_currency
from core.engine.workspace import AGENT_DIR  # the brand's pack version (core/pack/versions.py)
from core.engine import currency as _cur

REPO = Path(__file__).resolve().parents[2]
DP = AGENT_DIR / "skills" / "decision-planner" / "scripts"


def settings(root: Path) -> dict:
    from core.engine.tuning import Tuning
    t = Tuning(root)
    return {"dry_run": bool(t.get("act.dry_run", True)), "route": t.get("act.route", "connector")}


def env(root: Path) -> dict:
    p = Path(root) / ".env"
    out = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def live_entity(con, level: str, entity_id: str) -> dict:
    if level in ("adset", "ad_set"):
        r = con.execute("SELECT status, try_cast(daily_budget AS DOUBLE), bid_strategy, try_cast(bid_amount AS DOUBLE), "
                        "targeting_json FROM raw.meta_adsets WHERE adset_id = ?", [str(entity_id)]).fetchone()
        if not r:
            return {}
        tj = json.loads(r[4]) if r[4] else {}
        return {"status": r[0], "daily_budget": r[1], "bid_strategy": r[2], "bid_amount": r[3], "targeting": tj}
    if level == "ad":
        r = con.execute("SELECT status FROM raw.meta_ads WHERE ad_id = ?", [str(entity_id)]).fetchone()
        return {"status": r[0]} if r else {}
    r = con.execute("SELECT status, try_cast(daily_budget AS DOUBLE), bid_strategy FROM raw.meta_campaigns "
                    "WHERE campaign_id = ?", [str(entity_id)]).fetchone()
    return {"status": r[0], "daily_budget": r[1], "bid_strategy": r[2]} if r else {}


def _breakeven(root: Path, brain: dict) -> float | None:
    sys.path.insert(0, str(DP))
    import pause_rules
    return pause_rules.breakeven_for(root, brain)


def run(root: Path, today: date | None = None, do_sync: bool = True, send: bool = False) -> dict:
    """The daily run, traced (core/trace.py: outputs/traces/): its steps, each ticket's rule checks, routes, outcome."""
    from core import trace
    with trace.run(root, "daily_run", {"day": str(today or date.today()), "sync": do_sync, "send": send}) as t, \
            _cur.use(brand_currency(root)):   # every line it writes, in the brand's money
        r = _run(root, today, do_sync, send)
        tp = Path(root) / "outputs" / "act" / "tickets.json"
        try:
            tk = json.loads(tp.read_text(encoding="utf-8")) if tp.exists() else []
        except (OSError, ValueError):
            tk = []
        trace.from_daily(t, r, tk if isinstance(tk, list) else [])
        return r


def _run(root: Path, today: date | None = None, do_sync: bool = True, send: bool = False) -> dict:
    from core.engine.workspace import Workspace
    from core.memory.warehouse import connect, init_schema
    root = Path(root).resolve()
    today = today or date.today()
    cfg = settings(root)
    report: dict = {"brand": root.name, "day": str(today), "started": datetime.now().isoformat(timespec="seconds"),
                    "dry_run": cfg["dry_run"], "steps": {}}
    from core import trace
    laps = trace.Laps(report)       # each phase's real start and duration, for the trace (report["timing"])
    if do_sync:
        try:
            from core.connect.sync import sync
            s = sync(root, today=today)
            report["steps"]["sync"] = {"ok": True, "loaded": sum(s.get("loaded", {}).values())}
        except Exception as e:
            report["steps"]["sync"] = {"ok": False, "error": str(e)[:300]}
        laps.lap("sync")
    r = subprocess.run([sys.executable, str(DP / "build_tickets.py"), str(root)], capture_output=True, text=True,
                       encoding="utf-8", cwd=REPO)
    report["steps"]["rules"] = {"ok": r.returncode == 0, "tail": (r.stdout or r.stderr)[-300:]}
    laps.lap("rules")
    ws = Workspace(root)
    brain = ws.brain()
    be = _breakeven(root, brain) or 0
    margin_mode = ws.provenance().margin_mode
    tp = root / "outputs" / "decision-planner" / "tickets.json"
    tickets = json.loads(tp.read_text(encoding="utf-8")) if tp.exists() else []
    tickets = tickets.get("tickets", tickets) if isinstance(tickets, dict) else tickets
    con = connect(root / "warehouse.duckdb")
    init_schema(con)
    try:
        cal = None
        cp = root / "inputs" / "sales_calendar.csv"
        if cp.exists():
            import pandas as pd
            cal = pd.read_csv(cp)
        ladder = bid_ladder.tickets(con, be, today, margin_mode, cal, cur=brand_currency(root)) if be else []
        sys.path.insert(0, str(AGENT_DIR))
        import validators
        signal = (json.loads((root / "outputs/signal-qa/signal.json").read_text(encoding="utf-8"))
                  if (root / "outputs/signal-qa/signal.json").exists() else {}).get("status")
        for i, t in enumerate(ladder, start=1):
            t["ticket_id"] = f"T-{today}-B{i:02d}"
            t["validator"] = validators.run_all(t, brain, signal_status=signal, brand_root=root, today=str(today))
        tickets = tickets + ladder
        laps.lap("ladder")
        preset = launch_defaults.load(root)
        report["steps"]["placements"] = launch_defaults.placement_review(con, preset, be) if be else []
        laps.lap("placements")
        report["steps"]["structure"] = {"consolidation": structure.consolidation(con, today),
                                        "diversity": structure.diversity(con, root)}
        laps.lap("structure")
        df = early_read.launches(con, be) if be else None
        if df is not None and not df.empty:
            info = early_read.train(df)
            report["steps"]["early_read"] = {k: v for k, v in info.items() if not k.startswith("_")}
            report["steps"]["early_read"]["live"] = early_read.score_live(con, df, info, today)
            tickets += early_read_tickets(con, report["steps"]["early_read"], tickets, today, margin_mode, be, brain,
                                          signal, root)
        laps.lap("early_read")
        try:    # shipping data (optional): the digest, the store's COD-off list, location tickets (always the owner's yes)
            from core.engine import shipping
            sh = shipping.for_daily_run(root, today, be or None)
            if sh:
                for t in sh.get("tickets") or []:
                    t["validator"] = validators.run_all(t, brain, signal_status=signal, brand_root=root, today=str(today))
                tickets += sh.get("tickets") or []
                report["shipping"] = {k: v for k, v in sh.items() if k != "tickets"}
                report["shipping"]["tickets"] = [t["ticket_id"] for t in sh.get("tickets") or []]
        except Exception as ex:
            report["shipping_error"] = str(ex)[:200]
        laps.lap("shipping")
        state_p = root / "outputs" / "sync" / "reconcile.json"
        done = set(json.loads(state_p.read_text(encoding="utf-8")).get("windows", {})) if state_p.exists() else set()
        acct = str((_conn(root).get("meta") or {}).get("account_id", ""))
        report["steps"]["reconcile_due"] = [i["item"] for i in reconcile.plan_items(acct, today, done)]
        if report["steps"]["reconcile_due"]:
            q = root / "outputs" / "sync" / "reconcile_plan.json"
            q.write_text(json.dumps({"read_only": True, "items": reconcile.plan_items(acct, today, done),
                                     "save_results_to": "meta/incoming/"}, indent=2), encoding="utf-8")
        laps.lap("reconcile_due")
        routed = []
        e = env(root)
        ncfg = notify.load_config(root)
        batch_email = ncfg.get("channel") == "email" and ncfg.get("email_batch", True)
        waiting: list = []
        from core.sim import agent as sim_agent
        sim_now = sim_agent.load_now(root)      # the simulator's last answer (python -m core.sim agent <brand> now)
        for t in tickets:
            note = sim_agent.ticket_note(sim_now, t)
            if note:
                t["sim_note"] = note
        for t in tickets:
            if (t.get("validator") or {}).get("verdict") == "BLOCK":
                routed.append({"ticket_id": t["ticket_id"], "status": "blocked",
                               "why": "; ".join(c["reason"] for c in t["validator"]["checks"] if c["status"] == "BLOCK")[:300]})
                continue
            rt = autonomy.route(con, t, str(today))
            entry = {"ticket_id": t["ticket_id"], "action": t.get("action"), "entity": t.get("entity_name"),
                     "route": rt.decision, "why": rt.reason}
            if rt.decision == "ask_owner" and batch_email:
                waiting.append((t, rt.reason))
                entry["card"] = {"channel": "email", "batched": True}
            elif rt.decision in ("ask_owner", "view_only"):
                entry["card"] = notify.send(root, t, rt.reason, e, dry_run=not send)
            elif rt.decision in ("write_now", "draft_only") and t.get("action") in deploy.OPS:
                try:
                    prep = deploy.prepare(con, root, t, live_entity(con, t.get("level", "campaign"), t["entity_id"]),
                                          acct, brain=brain, today=str(today), signal_status=signal, preset=preset,
                                          dry_run=bool(cfg["dry_run"]))
                    entry["deploy"] = deploy.execute(con, root, prep, dry_run=bool(cfg["dry_run"]),
                                                     entity_name=t.get("entity_name"))
                    entry["card"] = notify.send(root, {**t, "why": "Done under your standing approval. " + t.get("why", "")},
                                                rt.reason, e, dry_run=not send)
                except ValueError as ex:
                    entry["deploy"] = {"done": False, "why": str(ex)}
            routed.append(entry)
        report["tickets"] = routed
        if waiting:
            report["approval_email"] = notify.send_batch(root, waiting, e, dry_run=not send)
        report["autonomy"] = autonomy.current(con)
        laps.lap("route")
    finally:
        con.close()
    try:    # what the agent optimises for, and the drivers the owner asked it to watch (core/sim)
        from core.sim import bench, goals
        g = goals.load(root)
        report["goal"] = {"label": g["label"], "weights": g["weights"], "adopted": g["adopted"]}
        report["tracked_drivers"] = bench.watch(root)
    except Exception as ex:
        report["tracked_drivers_error"] = str(ex)[:200]
    laps.lap("goal")
    try:    # learning loops: calls scored at 7/14/30 days (card weights), and owner rejections drafted as changes
        from core.knowledge import card_outcomes
        from core.learn import rejections
        co = card_outcomes.run(root)
        dr = rejections.draft(root)
        report["learning"] = {"scored_now": co["scored_now"], "cards_with_a_score": co["cards_with_a_score"],
                              "new_drafts": [{k: d.get(k) for k in ("ticket_id", "kind", "diff", "why")} for d in dr["new"]],
                              "open_drafts": len(dr["open"])}
    except Exception as ex:
        report["learning_error"] = str(ex)[:200]
    laps.lap("learning")
    try:    # blindspots: what a rupee-only read misses (buyers vs prices, line break-evens, untested lift, stale numbers)
        sys.path.insert(0, str(AGENT_DIR / "skills" / "account-auditor" / "scripts"))
        import blindspots
        bs = blindspots.run(root)
        report["blindspots"] = {"flags": bs["flags"], "say": bs["say"][:8]}
    except Exception as ex:
        report["blindspots_error"] = str(ex)[:200]
    laps.lap("blindspots")
    try:    # Meta value rules: proposals per ad set refreshed after each sync (applying one is the owner's click)
        from core.engine import value_rules
        vr = value_rules.summary(value_rules.run(root))   # as of the last day the warehouse holds
        report["value_rules"] = {k: vr.get(k) for k in ("status", "counts", "rules", "reason")}
    except Exception as ex:
        report["value_rules_error"] = str(ex)[:200]
    laps.lap("value_rules")
    try:    # Meta's quality, engagement and conversion rankings, newest snapshot (meta/ad_rankings.csv)
        from core.sim import bench
        rk = bench.rankings(root)
        if rk.get("status") == "OK":
            report["rankings"] = {"snapshot": rk["snapshot"], "say": rk["say"], "flags": rk["flags"][:10]}
    except Exception as ex:
        report["rankings_error"] = str(ex)[:200]
    laps.lap("rankings")
    out = root / "outputs" / "act"
    out.mkdir(parents=True, exist_ok=True)
    (out / "tickets.json").write_text(json.dumps(tickets, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    (out / "daily_run.json").write_text(json.dumps(report, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    (out / "daily_run.md").write_text(summary_md(report), encoding="utf-8")
    laps.lap("write")
    return report


def early_read_tickets(con, er: dict, existing: list, today: date, margin_mode: str, be: float, brain: dict,
                       signal, root: Path) -> list[dict]:
    """A launch the proven early-read model calls a loser gets a pause ticket before day 14. It always asks the owner:
    the automatic pause limit only covers the baseline rules."""
    sys.path.insert(0, str(AGENT_DIR))
    import validators
    have = {str(t.get("entity_id")) for t in existing}
    out = []
    for i, x in enumerate([x for x in er.get("live", []) if x["acts_on_it"]], start=1):
        if str(x["campaign_id"]) in have:
            continue
        r = con.execute("SELECT sum(spend), sum(purchases), sum(purchase_value) FROM main.meta_daily_insights "
                        "WHERE level='campaign' AND entity_id = ?", [str(x["campaign_id"])]).fetchone()
        recent = con.execute("SELECT coalesce(sum(spend), 0) FROM main.meta_daily_insights WHERE level='campaign' AND entity_id = ? "
                             "AND date > (SELECT max(date) - INTERVAL 3 DAY FROM main.meta_daily_insights)",
                             [str(x["campaign_id"])]).fetchone()[0]
        if float(recent or 0) <= 0:   # spent nothing in the last 3 days: already off in practice, so pausing it saves nothing
            continue
        a = con.execute("SELECT sum(spend)/greatest(sum(purchases),1) FROM main.meta_daily_insights WHERE level='account' "
                        "AND date > ?", [str(today - timedelta(days=90))]).fetchone()[0]
        live = live_entity(con, "campaign", x["campaign_id"])
        t = {"ticket_id": f"T-{today}-E{i:02d}", "level": "campaign", "entity_id": str(x["campaign_id"]),
             "entity_name": x["name"], "action": "pause", "rule": "early_read", "override_allowed": True,
             "current_daily_budget": live.get("daily_budget"), "proposed_daily_budget": 0,
             "evidence": {"margin_mode": margin_mode, "provenance": {"meta": "real"}, "spend": float(r[0] or 0),
                          "purchases": float(r[1] or 0), "target_cpa": float(a or 0),
                          "roas_window": round((r[2] or 0) / r[0], 2) if r[0] else 0, "window_days": x["age_days"],
                          "breakeven_roas": be, "p_breakeven_by_day14": x["p_breakeven_by_day14"]},
             "why": (f"Day {x['age_days']} of 14: the early-read model gives it a {x['p_breakeven_by_day14']:.0%} chance of "
                     f"reaching break-even by day 14. The model {er['why']}."),
             "rollback_trigger": "If you keep it running, the baseline rule judges it again at day 14.",
             "confidence": "medium"}
        t["validator"] = validators.run_all(t, brain, signal_status=signal, brand_root=root, today=str(today))
        out.append(t)
    return out


def _conn(root: Path) -> dict:
    from core.connect import connections
    return connections.load(root)


def summary_md(r: dict) -> str:
    s = r["steps"]
    L = [f"# Daily run, {r['brand']}, {r['day']}", "",
         f"Mode: control {r.get('autonomy', {}).get('control_mode')}, " + ("dry run (nothing sent to Meta)" if r["dry_run"] else "live"), ""]
    if "sync" in s:
        L.append(f"- Sync: {'ok' if s['sync']['ok'] else 'FAILED: ' + s['sync'].get('error', '')}")
    L.append(f"- Rules: {'ok' if s['rules']['ok'] else 'FAILED'}")
    if r.get("goal"):
        g = r["goal"]
        L.append(f"- Goal: {g['label']} (" + ", ".join(f"{k.replace('_', ' ')} {v:.0%}" for k, v in g["weights"].items())
                 + ("" if g["adopted"] else "; pack default") + ")")
    moved = [x for x in r.get("tracked_drivers") or [] if x.get("say")]
    if moved:
        L += ["", "## Tracked drivers (last 7 days vs the 12 weeks before)", ""] + [f"- {x['say']}" for x in moved]
    lr = r.get("learning") or {}
    if lr.get("open_drafts") or lr.get("scored_now"):
        L += ["", "## What the agent learned", ""]
        if lr.get("scored_now"):
            L.append(f"- {lr['scored_now']} past call(s) scored against what happened (7, 14 or 30 days on).")
        for d in lr.get("new_drafts", []):
            L.append(f"- Your 'no' on {d['ticket_id']} (\"{d['why']}\") is drafted as {d.get('diff') or 'a ' + d['kind']}.")
        if lr.get("open_drafts"):
            L.append(f"- {lr['open_drafts']} drafted change(s) wait for you on the console's Learning screen.")
    sh = r.get("shipping") or {}
    if sh.get("say"):
        L += ["", "## Where orders fail after the sale (shipping data)", ""] + [f"- {x}" for x in sh["say"]]
        if sh.get("capi"):
            L.append(f"- Profit sent to Meta: {sh['capi']}")
    bs = r.get("blindspots") or {}
    if bs.get("say"):
        L += ["", "## Blindspots (what the rupee numbers do not show)", ""] + [f"- {x}" for x in bs["say"]]
    rk = r.get("rankings")
    if rk and rk.get("flags"):
        L += ["", f"## Meta rankings below average (7 days to {rk['snapshot']})", "", rk["say"], ""]
        L += [f"- “{f['ad']}”: {', '.join(f'{k} {v}' for k, v in f['bands'].items())}; {_cur.sym()}{f['spend_7d']:,.0f} spent, "
              f"{f['orders_7d']} Meta sale(s). Look at: {f['fix']}." for f in rk["flags"][:6]]
    L += ["", "## Tickets", ""]
    for t in r.get("tickets", []):
        L.append(f"- {t['ticket_id']} {t.get('action', '')} “{t.get('entity', '')}”: **{t.get('route', t.get('status'))}**. {t['why']}")
    pl = s.get("placements") or []
    if pl:
        L += ["", "## Placements under half of break-even", ""]
        L += [f"- {p['placement']}: ROAS {p['roas']} on {_cur.sym()}{p['spend']:,} ({p['share_of_spend']:.0%} of spend) -> {p['proposal']}"
              + (" (already excluded in launch defaults)" if p["already_excluded"] else "") for p in pl]
    st = s.get("structure") or {}
    for part in ("consolidation", "diversity"):
        for f in (st.get(part) or {}).get("findings", []):
            L.append(f"- [{f['severity']}] {part}: {f['why']}")
    er = s.get("early_read")
    if er:
        L += ["", "## Early read", "", f"- {er.get('why')}"]
        if er.get("accuracy") is not None:
            L.append(f"- Held-out accuracy {er['accuracy']}, called-loser precision {er.get('loser_precision')}, "
                     f"{er.get('n_test')} launches tested")
        L += [f"- {x['name']}: day {x['age_days']}, {x['p_breakeven_by_day14']:.0%} chance of break-even by day 14 ({x['call']})"
              for x in er.get("live", [])]
    if s.get("reconcile_due"):
        L += ["", f"Reconciliation due: {', '.join(s['reconcile_due'])} (outputs/sync/reconcile_plan.json)"]
    return "\n".join(L) + "\n"
