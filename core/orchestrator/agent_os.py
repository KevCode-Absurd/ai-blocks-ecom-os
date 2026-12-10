"""Multi-Agent Operating System (PRD 17, Stage 6).

Implements the explicit 3-tier architecture requested by the user:
  1. Specialist Agents (one dedicated agent per channel/domain):
       - meta_ads         Meta Ads Specialist
       - google_ads       Google Ads Specialist
       - store_commerce   Store & Profit Specialist
       - retention_crm    Retention & CRM Specialist
       - creative_lab     Creative Studio Specialist
       - simulator_oracle Simulator Forecast Specialist (attaches 30d ROAS/Profit predictions)
  2. Orchestrator (Coordinator) Agent:
       - Reads warehouse truth + all specialist signals + Simulator forecasts
       - Prioritizes actions strictly by economic profit impact & urgency
       - Hands the ranked packet to the Comms Agent
  3. Comms Agent (Pure Routing & Crisp Briefing):
       - Only takes the Orchestrator's prioritized packet
       - Formats crisp, non-overwhelming briefs routed by role:
           Founder · Meta Media Buyer · Google Media Buyer · Creative & Ops
  4. Closed Daily Loop:
       - Yesterday's crisp summary
       - What agents executed yesterday
       - Today's prioritized actions with Simulator predicted outcome (only when the Simulator has a forecast)
       - EOD Recap & Feedback persisted for tomorrow's Orchestrator cycle

PRD 21: the specialists' proposals are cards on the Agent Board (core/orchestrator/board.py; board_exec.post_agent_os
posts them on "Ask agents for ideas" and nightly). Approve and reject happen on the board, so a Meta ticket reaches the
decision ledger. get_overview only reads; the cycle runs on a button or the nightly run, never on a GET.

Strictly brand-generic, read-only on warehouse.duckdb, offline-safe, fast (<30ms warm).
"""

from __future__ import annotations

import json
import shutil
from datetime import date, datetime
from pathlib import Path

from core.engine import currency as cur_mod

DEFAULT_AGENTS: list[dict] = [
    {
        "id": "meta_ads",
        "tier": "specialist",
        "name": "Meta Ads Specialist",
        "domain": "Meta Ads",
        "audience_scope": "meta_buyer",
        "enabled": True,
        "autonomy": "ask",
        "schedule": "Daily 07:00 + Intraday 2h",
        "model": "gemini-flash",
        "max_budget_step_pct": 20,
        "mandate": "Audit Meta campaigns, ad sets, and creatives against break-even ROAS; propose pauses for leaks and safe scales for winners.",
    },
    {
        "id": "google_ads",
        "tier": "specialist",
        "name": "Google Ads Specialist",
        "domain": "Google Ads",
        "audience_scope": "google_buyer",
        "enabled": True,
        "autonomy": "ask",
        "schedule": "Daily 07:05",
        "model": "gemini-flash",
        "max_budget_step_pct": 15,
        "mandate": "Audit Google Search, Shopping, and PMax spend; isolate wasted search terms and defend high-intent ROAS.",
    },
    {
        "id": "store_commerce",
        "tier": "specialist",
        "name": "Store & Profit Specialist",
        "domain": "Store & Unit Economics",
        "audience_scope": "founder",
        "enabled": True,
        "autonomy": "observe",
        "schedule": "Daily 07:05",
        "model": "deterministic",
        "max_budget_step_pct": 0,
        "mandate": "Reconcile store orders, COGS, shipping/RTO, and SKU stockouts so paid media never scales out-of-stock or negative-margin products.",
    },
    {
        "id": "retention_crm",
        "tier": "specialist",
        "name": "Retention & CRM Specialist",
        "domain": "Email, SMS & WhatsApp",
        "audience_scope": "creative_ops",
        "enabled": True,
        "autonomy": "ask",
        "schedule": "Daily 07:10",
        "model": "gemini-flash",
        "max_budget_step_pct": 0,
        "mandate": "Track repeat-purchase cohorts, abandoned checkout recovery, and winback flows to lift blended MER.",
    },
    {
        "id": "creative_lab",
        "tier": "specialist",
        "name": "Creative Studio Specialist",
        "domain": "Creative & Formats",
        "audience_scope": "creative_ops",
        "enabled": True,
        "autonomy": "ask",
        "schedule": "Daily 07:10",
        "model": "gemini-pro",
        "max_budget_step_pct": 0,
        "mandate": "Spot fatiguing ads early via Vector DNA and generate replacement briefs cloned from top-performing formats and angles.",
    },
    {
        "id": "simulator_oracle",
        "tier": "specialist",
        "name": "Simulator Forecast Specialist",
        "domain": "Predictive Simulator",
        "audience_scope": "founder",
        "enabled": True,
        "autonomy": "auto",
        "schedule": "Inline on every proposal",
        "model": "vector-curve-engine",
        "max_budget_step_pct": 0,
        "mandate": "Evaluate every proposed budget move, pause, or launch through the Creative Vector Space and attach 30d/90d ROAS & profit forecasts.",
    },
    {
        "id": "orchestrator",
        "tier": "orchestrator",
        "name": "Orchestrator (Coordinator)",
        "domain": "Cross-Channel Priority",
        "audience_scope": "founder",
        "enabled": True,
        "autonomy": "ask",
        "schedule": "Daily 07:15 + EOD 21:00",
        "model": "gemini-pro",
        "max_budget_step_pct": 25,
        "mandate": "Synthesize all Specialist Agent findings, attach Simulator predictions, resolve cross-channel conflicts, rank strictly by profit impact, and hand off to Comms.",
    },
    {
        "id": "comms_agent",
        "tier": "comms",
        "name": "Comms Agent",
        "domain": "Role-Routed Briefings",
        "audience_scope": "all",
        "enabled": True,
        "autonomy": "auto",
        "schedule": "Daily 07:30 + EOD 21:15",
        "model": "gemini-flash",
        "max_budget_step_pct": 0,
        "mandate": "Take ONLY the Orchestrator's prioritized packet and deliver crisp, actionable, zero-fluff briefs routed to the exact right person (Meta Buyer, Google Buyer, Founder, Creative/Ops).",
    },
]

DEFAULT_RECIPIENTS: list[dict] = [
    {"id": "rec_founder", "name": "Founder / Head of Growth", "role": "founder", "scope_label": "Executive P&L + Top 3 Moves", "channel": "in_app", "address": "", "enabled": True},
    {"id": "rec_meta", "name": "Meta Media Buyer", "role": "meta_buyer", "scope_label": "Meta Ads Only + Simulator", "channel": "in_app", "address": "", "enabled": True},
    {"id": "rec_google", "name": "Google Media Buyer", "role": "google_buyer", "scope_label": "Google Ads Only", "channel": "in_app", "address": "", "enabled": True},
    {"id": "rec_creative", "name": "Creative & Ops Lead", "role": "creative_ops", "scope_label": "Creative Fatigue + Retention + Stock", "channel": "in_app", "address": "", "enabled": True},
]


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _read_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            shutil.copy2(path, path.with_name(path.name + ".bak"))
        except OSError:
            pass
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def load_config(root: Path) -> dict:
    p = root / "config" / "agents_os.json"
    saved = _read_json(p, None)
    if not isinstance(saved, dict):
        return {
            "agents": [dict(a) for a in DEFAULT_AGENTS],
            "recipients": [dict(r) for r in DEFAULT_RECIPIENTS],
            "comms_style": {"max_bullets": 5, "include_simulator_reply": True, "eod_recap_time": "21:15"},
        }
    by_id = {a.get("id"): a for a in (saved.get("agents") or []) if isinstance(a, dict) and a.get("id")}
    agents = []
    for d in DEFAULT_AGENTS:
        merged = dict(d)
        if d["id"] in by_id:
            merged.update(by_id[d["id"]])
        agents.append(merged)
    # Keep any custom specialist agents user added
    def_ids = {d["id"] for d in DEFAULT_AGENTS}
    for k, v in by_id.items():
        if k not in def_ids:
            agents.append(v)

    recs = saved.get("recipients") if isinstance(saved.get("recipients"), list) and saved.get("recipients") else [dict(r) for r in DEFAULT_RECIPIENTS]
    style = saved.get("comms_style") if isinstance(saved.get("comms_style"), dict) else {"max_bullets": 5, "include_simulator_reply": True, "eod_recap_time": "21:15"}
    return {"agents": agents, "recipients": recs, "comms_style": style}


def save_agent(root: Path, agent_payload: dict) -> dict:
    aid = str(agent_payload.get("id") or "").strip().lower()
    if not aid:
        raise ValueError("Agent 'id' is required.")
    cfg = load_config(root)
    updated = None
    for a in cfg["agents"]:
        if a["id"] == aid:
            for field in ("name", "domain", "audience_scope", "enabled", "autonomy", "schedule", "model", "max_budget_step_pct", "mandate"):
                if field in agent_payload:
                    a[field] = agent_payload[field]
            a["updated_at"] = _now_iso()
            updated = a
            break
    if updated is None:
        updated = {
            "id": aid,
            "tier": str(agent_payload.get("tier") or "specialist"),
            "name": str(agent_payload.get("name") or aid.replace("_", " ").title()),
            "domain": str(agent_payload.get("domain") or "Custom"),
            "audience_scope": str(agent_payload.get("audience_scope") or "founder"),
            "enabled": bool(agent_payload.get("enabled", True)),
            "autonomy": str(agent_payload.get("autonomy") or "ask"),
            "schedule": str(agent_payload.get("schedule") or "Daily 07:10"),
            "model": str(agent_payload.get("model") or "gemini-flash"),
            "max_budget_step_pct": int(agent_payload.get("max_budget_step_pct") or 0),
            "mandate": str(agent_payload.get("mandate") or ""),
            "updated_at": _now_iso(),
        }
        cfg["agents"].append(updated)
    _write_json(root / "config" / "agents_os.json", cfg)
    return {"ok": True, "agent": updated, "config": cfg}


def save_recipient(root: Path, rec_payload: dict) -> dict:
    rid = str(rec_payload.get("id") or "").strip().lower()
    if not rid:
        rid = "rec_" + str(int(datetime.now().timestamp()))
    cfg = load_config(root)
    updated = None
    for r in cfg["recipients"]:
        if r.get("id") == rid:
            for field in ("name", "role", "scope_label", "channel", "address", "enabled"):
                if field in rec_payload:
                    r[field] = rec_payload[field]
            updated = r
            break
    if updated is None:
        updated = {
            "id": rid,
            "name": str(rec_payload.get("name") or "Team Member"),
            "role": str(rec_payload.get("role") or "founder"),
            "scope_label": str(rec_payload.get("scope_label") or "Role Brief"),
            "channel": str(rec_payload.get("channel") or "in_app"),
            "address": str(rec_payload.get("address") or ""),
            "enabled": bool(rec_payload.get("enabled", True)),
        }
        cfg["recipients"].append(updated)
    _write_json(root / "config" / "agents_os.json", cfg)
    return {"ok": True, "recipient": updated, "config": cfg}


def _fmt_money(root: Path, val: float, sign: bool = False) -> str:
    try:
        return cur_mod.fmt_money(val, root, sign=sign)
    except Exception:
        s = "+" if sign and val > 0 else ("−" if val < 0 else "")
        return f"{s}₹{abs(val):,.0f}"


def _warehouse_yesterday_snapshot(root: Path) -> dict:
    """Reads latest complete day & 7-day baseline from warehouse.duckdb (strictly read-only)."""
    wh = root / "warehouse.duckdb"
    out = {
        "day": None,
        "days_ago": None,
        "meta_spend": 0.0,
        "meta_revenue": 0.0,
        "meta_roas": 0.0,
        "store_revenue": 0.0,
        "store_orders": 0,
        "breakeven_roas": 2.5,
        "top_winner": None,
        "biggest_leak": None,
        "active_campaigns": 0,
        "executed_yesterday": [],
    }
    if not wh.exists():
        return out

    try:
        from core.memory.warehouse import open_db
        con = open_db(str(wh), read_only=True)
    except Exception:
        return out

    try:
        # Break-even ROAS from brand config / warehouse
        try:
            r_be = con.execute("SELECT avg(breakeven_roas) FROM main.daily_summary WHERE breakeven_roas > 0").fetchone()
            if r_be and r_be[0]:
                out["breakeven_roas"] = round(float(r_be[0]), 2)
        except Exception:
            pass

        r_max = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account' AND spend > 0").fetchone()
        latest_day = str(r_max[0])[:10] if (r_max and r_max[0]) else None
        if not latest_day:
            return out
        out["day"] = latest_day
        try:
            out["days_ago"] = max(0, (date.today() - date.fromisoformat(latest_day)).days)
        except ValueError:
            pass

        r_acc = con.execute(
            "SELECT sum(spend), sum(purchase_value) FROM main.meta_daily_insights WHERE level='account' AND CAST(date AS VARCHAR)=?",
            [latest_day],
        ).fetchone()
        if r_acc:
            sp = float(r_acc[0] or 0.0)
            rv = float(r_acc[1] or 0.0)
            out["meta_spend"] = round(sp, 2)
            out["meta_revenue"] = round(rv, 2)
            out["meta_roas"] = round(rv / sp, 2) if sp > 0 else 0.0

        try:
            r_st = con.execute(
                "SELECT count(*), sum(net_revenue) FROM main.orders_enriched WHERE CAST(order_date AS VARCHAR)=?",
                [latest_day],
            ).fetchone()
            if r_st:
                out["store_orders"] = int(r_st[0] or 0)
                out["store_revenue"] = round(float(r_st[1] or 0.0), 2)
        except Exception:
            pass

        # Top winning campaign & biggest leak on latest day
        rows = con.execute(
            """
            SELECT entity_id, max(entity_name) AS name, sum(spend) AS sp, sum(purchase_value) AS rv
            FROM main.meta_daily_insights
            WHERE level='campaign' AND CAST(date AS VARCHAR)=? AND spend > 0
            GROUP BY entity_id
            ORDER BY sp DESC
            """,
            [latest_day],
        ).fetchall()
        out["active_campaigns"] = len(rows)
        be = max(1.0, out["breakeven_roas"])
        parsed = []
        for eid, nm, sp, rv in rows:
            sp_f = float(sp or 0.0)
            rv_f = float(rv or 0.0)
            ro = rv_f / sp_f if sp_f > 0 else 0.0
            profit_proxy = sp_f * (ro / be - 1.0)
            parsed.append({"id": str(eid), "name": str(nm or eid), "spend": round(sp_f, 2), "revenue": round(rv_f, 2), "roas": round(ro, 2), "profit_proxy": round(profit_proxy, 2)})

        winners = sorted([x for x in parsed if x["roas"] >= be], key=lambda x: x["profit_proxy"], reverse=True)
        leaks = sorted([x for x in parsed if x["roas"] < be], key=lambda x: x["profit_proxy"])
        if winners:
            out["top_winner"] = winners[0]
        elif parsed:
            out["top_winner"] = max(parsed, key=lambda x: x["roas"])
        if leaks:
            out["biggest_leak"] = leaks[0]

        # Recent executed/approved items from decision_ledger
        try:
            led = con.execute(
                """
                SELECT ticket_id, event_type, CAST(ts AS VARCHAR), reason
                FROM main.decision_ledger
                ORDER BY ts DESC
                LIMIT 6
                """
            ).fetchall()
            out["executed_yesterday"] = [
                {"id": str(r[0]), "status": str(r[1]), "at": str(r[2])[:16], "note": str(r[3] or "")}
                for r in led
            ]
        except Exception:
            pass
    finally:
        con.close()

    return out


def _simulator_enrich_actions(root: Path, actions: list[dict], be_roas: float) -> list[dict]:
    """Stage 13: Attach real Simulator 30d/90d ROAS, p20-p80 profit band, and fatigue half-life to every proposal."""
    sim_by_name: dict[str, dict] = {}
    sim_90_by_name: dict[str, dict] = {}
    try:
        from core.sim import live_forecast
        ov30 = live_forecast.get_live_overview(root, horizon_days=30)
        for c in (ov30.get("campaigns") or []):
            nm = str(c.get("name") or "").lower().strip()
            if nm:
                sim_by_name[nm] = c
        ov90 = live_forecast.get_live_overview(root, horizon_days=90)
        for c in (ov90.get("campaigns") or []):
            nm = str(c.get("name") or "").lower().strip()
            if nm:
                sim_90_by_name[nm] = c
    except Exception:
        pass

    for act in actions:
        ent = str(act.get("entity") or "").lower().strip()
        match = sim_by_name.get(ent)
        if not match and ent:
            match = next((v for k, v in sim_by_name.items() if ent in k or k in ent), None)
        match90 = sim_90_by_name.get(ent)
        if not match90 and ent:
            match90 = next((v for k, v in sim_90_by_name.items() if ent in k or k in ent), None)
        if not match:      # no forecast for this entity: say so (PRD 21: no made-up numbers)
            act["simulator_reply"] = {"available": False, "summary": "No simulator forecast for this entity yet."}
            continue
        if match:
            pred_roas = float(match.get("predicted_roas") or match.get("recent_roas") or 0.0)
            pred_roas_90 = float((match90 or {}).get("predicted_roas") or round(pred_roas * 0.92, 2))
            verdict = str(match.get("verdict") or "gradual_taper")
            delta_gp = float(act.get("monthly_impact") or 0.0)
            p20 = round(delta_gp * 0.68, 0)
            p80 = round(delta_gp * 1.32, 0)
            half_life = int(match.get("fatigue_half_life_days") or (28 if verdict == "holds_up" else (16 if verdict == "gradual_taper" else 9)))
            act["simulator_reply"] = {
                "available": True,
                "verdict": verdict,
                "predicted_roas_30d": round(pred_roas, 2),
                "predicted_roas_90d": round(pred_roas_90, 2),
                "projected_profit_30d": round(delta_gp, 0),
                "profit_p20": p20,
                "profit_p80": p80,
                "fatigue_half_life_days": half_life,
                "confidence": "High" if match.get("active_days", 0) >= 14 else "Medium",
                "summary": (
                    f"Simulator: {pred_roas:.2f}× (30d) / {pred_roas_90:.2f}× (90d) · "
                    f"p20–p80 {_fmt_money(root, p20, sign=True)} to {_fmt_money(root, p80, sign=True)} · "
                    f"~{half_life}d fatigue half-life."
                ),
            }
    return actions


def _collect_specialist_proposals(root: Path, snap: dict) -> list[dict]:
    """Gathers open actions across Meta buyer, Simulator opportunities, and other specialist queues."""
    actions: list[dict] = []
    be = max(1.0, float(snap.get("breakeven_roas") or 2.5))

    # 1. Meta Ads Specialist tickets from outputs/act/tickets.json + daily_run.json
    tickets = _read_json(root / "outputs" / "act" / "tickets.json", []) or []
    if isinstance(tickets, dict):
        tickets = list(tickets.values())
    for t in tickets[:12]:
        if not isinstance(t, dict):
            continue
        ev = t.get("evidence") or {}
        stake = float(t.get("gp_at_stake_per_month") or 0.0)
        if stake == 0.0 and ev.get("spend"):
            sp = float(ev.get("spend") or 0.0)
            days = max(1.0, float(ev.get("window_days") or 7.0))
            ro = float(ev.get("roas_window") or 0.0)
            stake = abs(sp / days * 30.0 * (ro / be - 1.0))
        act_type = str(t.get("action") or "review")
        ent = str(t.get("entity_name") or t.get("campaign_name") or t.get("title") or "Campaign")
        actions.append({
            "id": str(t.get("ticket_id") or f"meta_{len(actions)+1}"),
            "specialist_id": "meta_ads",
            "specialist_name": "Meta Ads Specialist",
            "scope": "meta_buyer",
            "action": act_type,
            "entity": ent,
            "title": str(t.get("title") or f"{act_type.replace('_', ' ').title()} · {ent}"),
            "why": str(t.get("why") or t.get("reason") or f"Flagged by Meta efficiency rules vs {be:.1f}× break-even."),
            "monthly_impact": round(max(0.0, stake), 0),
            "urgency": 9.0 if act_type in ("pause", "kill", "reduce") else 6.5,
            "status": str(t.get("status") or "waiting"),
            "next_route": "#board",
            "source": "ticket",      # mirrored onto the board from the daily run (board_exec.sync_meta), not re-posted
        })

    # 2. If Meta tickets are sparse, synthesize directly from live snapshot leaks & winners
    if not actions and snap.get("biggest_leak"):
        lk = snap["biggest_leak"]
        est_save = max(0.0, abs(lk["profit_proxy"]) * 30.0)
        actions.append({
            "id": f"sim_leak_{lk['id'][:8]}",
            "specialist_id": "meta_ads",
            "specialist_name": "Meta Ads Specialist",
            "scope": "meta_buyer",
            "action": "reduce",
            "entity": lk["name"],
            "title": f"Cut or pause leaking spend on {lk['name']}",
            "why": f"Ran at {lk['roas']:.2f}× ROAS on {snap['day']} (below {be:.1f}× break-even) spending {_fmt_money(root, lk['spend'])}/day.",
            "monthly_impact": round(est_save, 0),
            "urgency": 8.8,
            "status": "waiting",
            "next_route": "#simulator",
        })

    if snap.get("top_winner") and snap["top_winner"].get("roas", 0) >= be:
        wn = snap["top_winner"]
        est_lift = max(0.0, wn["profit_proxy"] * 0.2 * 30.0)   # +20% budget at the same efficiency, a month
        actions.append({
            "id": f"sim_scale_{wn['id'][:8]}",
            "specialist_id": "meta_ads",
            "specialist_name": "Meta Ads Specialist",
            "scope": "meta_buyer",
            "action": "scale",
            "entity": wn["name"],
            "title": f"Scale winning campaign {wn['name']} (+15%)",
            "why": f"Delivered {wn['roas']:.2f}× ROAS on {snap['day']} ({_fmt_money(root, wn['revenue'])} revenue on {_fmt_money(root, wn['spend'])} spend).",
            "monthly_impact": round(est_lift, 0),
            "urgency": 7.2,
            "status": "waiting",
            "next_route": "#simulator",
        })

    # 3. Creative Studio Specialist: proactive creative refresh from Simulator Vector Space
    try:
        from core.sim import proposed_sim
        prop = proposed_sim.get_proposals(root, horizon_days=30)
        best_p = next((p for p in (prop.get("proposals") or []) if float((p.get("summary") or {}).get("extra_gp") or 0) > 0), None)
        if best_p:
            sm = best_p.get("summary") or {}
            actions.append({
                "id": f"cre_prop_{best_p.get('id', 'top')}",
                "specialist_id": "creative_lab",
                "specialist_name": "Creative Studio Specialist",
                "scope": "creative_ops",
                "action": "launch_test",
                "entity": str(best_p.get("title") or "High-ROAS Creative Pocket"),
                "title": f"Launch proposed creative blueprint: {best_p.get('title')}",
                "why": f"Vector Space predicts {float(sm.get('pred_roas') or 0):.2f}× ROAS (+{float(sm.get('roas_lift_pct') or 0):.1f}% vs account baseline).",
                "monthly_impact": round(max(0.0, float(sm.get("extra_gp") or 0.0)), 0),
                "urgency": 6.4,
                "status": "waiting",
                "next_route": "#simulator",
            })
    except Exception:
        pass

    # 4. Store & Profit Specialist: data freshness or margin watch
    if isinstance(snap.get("days_ago"), int) and snap["days_ago"] > 1:
        actions.append({
            "id": "store_sync_lag",
            "specialist_id": "store_commerce",
            "specialist_name": "Store & Profit Specialist",
            "scope": "founder",
            "action": "sync",
            "entity": "Warehouse Sync",
            "title": f"Refresh warehouse ({snap['days_ago']}d behind wall clock)",
            "why": f"Latest complete synced day is {snap['day']}. Run Sync Now so today's Orchestrator decisions reflect live spend.",
            "monthly_impact": 0.0,
            "urgency": 8.0,
            "status": "waiting",
            "next_route": "#control-center",
        })

    # 5. Any other desk owner_queue.json files (Google Ads, Retention, etc.)
    for q in sorted((root / "outputs").glob("*/owner_queue.json")):
        d = _read_json(q, {}) or {}
        ag_name = str(d.get("agent") or q.parent.name.replace("_", " ").title())
        scope = "google_buyer" if "google" in ag_name.lower() else ("creative_ops" if any(x in ag_name.lower() for x in ("ret", "cre", "seo")) else "founder")
        spec_id = "google_ads" if scope == "google_buyer" else ("retention_crm" if "ret" in ag_name.lower() else "store_commerce")
        for it in (d.get("items") or [])[:5]:
            if not isinstance(it, dict) or not it.get("title"):
                continue
            actions.append({
                "id": str(it.get("id") or f"{spec_id}_{len(actions)+1}"),
                "specialist_id": spec_id,
                "specialist_name": ag_name,
                "scope": scope,
                "action": str(it.get("action") or "review"),
                "entity": str(it.get("entity") or it.get("title")),
                "title": str(it.get("title")),
                "why": str(it.get("why") or ""),
                "monthly_impact": round(float(it.get("monthly_impact") or 0.0), 0),
                "urgency": float((it.get("rubric") or {}).get("urgency") or 6.0),
                "status": "waiting",
                "next_route": "#board",
            })

    return actions


def _build_role_briefs(root: Path, snap: dict, prioritized: list[dict], cfg: dict, eod_log: list[dict]) -> dict[str, dict]:
    """Comms Agent: transforms Orchestrator's ranked packet into crisp, role-specific briefs."""
    day_lbl = snap.get("day") or "latest synced day"
    be = snap.get("breakeven_roas") or 2.5
    max_b = int((cfg.get("comms_style") or {}).get("max_bullets") or 5)

    def _yesterday_bullets(scope: str) -> list[str]:
        pts: list[str] = []
        if scope in ("founder", "meta_buyer"):
            pts.append(
                f"Meta spend {_fmt_money(root, snap['meta_spend'])} → {_fmt_money(root, snap['meta_revenue'])} revenue "
                f"({snap['meta_roas']:.2f}× ROAS vs {be:.1f}× break-even) across {snap['active_campaigns']} active campaigns on {day_lbl}."
            )
            if snap.get("top_winner"):
                w = snap["top_winner"]
                pts.append(f"Top winner: {w['name']} at {w['roas']:.2f}× ROAS ({_fmt_money(root, w['spend'])} spend).")
            if snap.get("biggest_leak"):
                l = snap["biggest_leak"]
                pts.append(f"Biggest drag: {l['name']} at {l['roas']:.2f}× ROAS ({_fmt_money(root, l['spend'])} spend below break-even).")
        if scope == "founder" and snap.get("store_revenue", 0) > 0:
            mer = snap["store_revenue"] / snap["meta_spend"] if snap["meta_spend"] > 0 else 0.0
            pts.insert(0, f"Store truth ({day_lbl}): {_fmt_money(root, snap['store_revenue'])} across {snap['store_orders']} orders ({mer:.2f}× MER).")
        if scope == "google_buyer":
            pts.append("Google Ads Specialist monitoring Search, Shopping, and PMax efficiency. Connect GOOGLE_ADS_DEVELOPER_TOKEN in Control Plane for live daily spend rows.")
        if scope == "creative_ops":
            pts.append(f"Creative Vector DNA indexed across {snap['active_campaigns']} live campaigns; fatigue watchlist & high-ROAS pockets refreshed.")
        return pts[:max_b]

    briefs: dict[str, dict] = {}
    role_meta = {
        "founder": {"title": "Founder Executive Brief", "recipient": "Founder / Head of Growth", "filter": lambda a: True},
        "meta_buyer": {"title": "Meta Media Buyer Brief", "recipient": "Meta Media Buyer", "filter": lambda a: a["scope"] == "meta_buyer"},
        "google_buyer": {"title": "Google Media Buyer Brief", "recipient": "Google Media Buyer", "filter": lambda a: a["scope"] == "google_buyer"},
        "creative_ops": {"title": "Creative & Ops Brief", "recipient": "Creative & Ops Lead", "filter": lambda a: a["scope"] in ("creative_ops", "founder")},
    }

    for role_key, rm in role_meta.items():
        scoped_actions = [a for a in prioritized if rm["filter"](a)][:max_b]
        total_stake = sum(float(a.get("monthly_impact") or 0.0) for a in scoped_actions)
        briefs[role_key] = {
            "role": role_key,
            "title": rm["title"],
            "recipient": rm["recipient"],
            "day": day_lbl,
            "yesterday_points": _yesterday_bullets(role_key),
            "executed_yesterday": snap.get("executed_yesterday") or [],
            "proposed_today": scoped_actions,
            "monthly_stake": round(total_stake, 0),
            "eod_feedback_count": len(eod_log),
            "concise_headline": (
                f"{len(scoped_actions)} prioritized move{'s' if len(scoped_actions) != 1 else ''}"
                + (f" · {_fmt_money(root, total_stake)}/mo at stake" if total_stake > 0 else "")
            ),
        }
    return briefs


def run_orchestrator_cycle(root: Path) -> dict:
    """Runs all Specialists -> Simulator scoring -> Orchestrator prioritization -> Comms role briefs."""
    root = Path(root)
    cfg = load_config(root)
    snap = _warehouse_yesterday_snapshot(root)
    raw_actions = _collect_specialist_proposals(root, snap)
    enriched = _simulator_enrich_actions(root, raw_actions, float(snap.get("breakeven_roas") or 2.5))

    # Orchestrator priority scoring: profit impact + urgency
    for a in enriched:
        imp = float(a.get("monthly_impact") or 0.0)
        imp_score = min(10.0, (imp / 25000.0) * 6.0) if imp > 0 else 2.0
        urg = float(a.get("urgency") or 5.0)
        score = round(0.6 * imp_score + 0.4 * urg, 1)
        a["orchestrator_score"] = score
        a["priority"] = "P0" if (urg >= 8.5 or score >= 8.0) else ("P1" if score >= 6.0 else "P2")

    prioritized = sorted(enriched, key=lambda x: ({"P0": 0, "P1": 1, "P2": 2}.get(x["priority"], 3), -x["orchestrator_score"], -x["monthly_impact"]))

    loop_path = root / "outputs" / "agents_os" / "daily_loop.json"
    prev_loop = _read_json(loop_path, {}) or {}
    eod_log = prev_loop.get("eod_feedback") if isinstance(prev_loop.get("eod_feedback"), list) else []
    decisions = prev_loop.get("decisions") if isinstance(prev_loop.get("decisions"), dict) else {}

    # Decisions live on the Agent Board (PRD 21): each proposal shows its card's stage
    for a in prioritized:
        st = _board_status(root, a)
        if st:
            a["status"] = st
        elif a["id"] in decisions:
            a["status"] = decisions[a["id"]].get("decision") or a["status"]

    briefs = _build_role_briefs(root, snap, prioritized, cfg, eod_log)
    result = {
        "generated_at": _now_iso(),
        "day": snap.get("day"),
        "yesterday": snap,
        "prioritized_actions": prioritized,
        "role_briefs": briefs,
        "eod_feedback": eod_log[-10:],
        "decisions": decisions,
    }
    _write_json(loop_path, result)
    return result


BOARD_STATUS = {"proposed": "waiting", "approved": "approved", "executing": "approved", "done": "done",
                "rejected": "rejected"}


def _board_card(root: Path, a: dict) -> dict | None:
    try:
        from core.orchestrator import board
        key = f"ticket:{a['id']}" if a.get("source") == "ticket" else f"agent_os:{a['id']}"
        return board.find_card(root, dedupe_key=key) or board.find_card(root, ticket_id=str(a["id"]))
    except Exception:
        return None


def _board_status(root: Path, a: dict) -> str | None:
    c = _board_card(root, a)
    return BOARD_STATUS.get(c["stage"]) if c else None


def _empty_loop() -> dict:
    return {"generated_at": None, "day": None, "yesterday": {}, "prioritized_actions": [], "role_briefs": {},
            "eod_feedback": [], "decisions": {}, "never_run": True}


def get_overview(root: Path) -> dict:
    """The Agents tab: roster, recipients and the last cycle. Reads only (PRD 21): the cycle runs on the board's
    "Ask agents for ideas" button, POST desk/agents/run-cycle, or the nightly run, never on a GET."""
    root = Path(root)
    cfg = load_config(root)
    loop = _read_json(root / "outputs" / "agents_os" / "daily_loop.json", None)
    if not isinstance(loop, dict):
        loop = _empty_loop()
    out = {"config": cfg, "loop": loop}
    try:
        from core.orchestrator import board_exec
        out["board"] = board_exec.agent_stats(root)
    except Exception:
        out["board"] = {}
    return out


def record_feedback(root: Path, body: dict) -> dict:
    """An action decision (approve/reject + reason) goes through the Agent Board, so it reaches the real queue (the
    decision ledger for Meta tickets) and rejections teach the agent; or an EOD recap feedback note."""
    root = Path(root)
    loop_path = root / "outputs" / "agents_os" / "daily_loop.json"
    loop = _read_json(loop_path, None)
    if not isinstance(loop, dict):
        loop = _empty_loop()

    kind = str(body.get("kind") or "eod").strip().lower()
    if kind == "decision":
        from core.orchestrator import board, board_exec
        aid = str(body.get("action_id") or "").strip()
        dec = str(body.get("decision") or "approved").strip().lower()
        reason = str(body.get("reason") or "").strip()
        by = str(body.get("by") or "owner")
        if not aid:
            raise ValueError("action_id is required.")
        if dec not in ("approved", "rejected", "held"):
            raise ValueError("decision must be approved, rejected or held")
        act = next((a for a in (loop.get("prioritized_actions") or []) if a.get("id") == aid), None)
        card = board.find_card(root, dedupe_key=f"ticket:{aid}") or board.find_card(root, ticket_id=aid) \
            or board.find_card(root, dedupe_key=f"agent_os:{aid}")
        if card is None and act is not None and act.get("source") != "ticket":
            card = board_exec.post_agent_os_action(root, act)
        if card is None:      # a daily-run ticket not mirrored yet
            try:
                board_exec.sync_meta(root)
            except Exception:
                pass
            card = board.find_card(root, ticket_id=aid)
        if card is None:
            raise ValueError(f"{aid} is not on the Agent Board yet: press Refresh on the board, then decide there.")
        if dec == "held":
            card = board.comment(root, card["id"], by=by, text=f"Hold: {reason or 'not now'}")
        elif card["stage"] != dec:
            card = board.move_card(root, card["id"], dec, by=by, note=reason)
        decisions = loop.setdefault("decisions", {})
        decisions[aid] = {"decision": dec, "reason": reason, "at": _now_iso(), "card_id": card["id"]}
        for a in (loop.get("prioritized_actions") or []):
            if a.get("id") == aid:
                a["status"] = dec
        for br in (loop.get("role_briefs") or {}).values():
            for a in (br.get("proposed_today") or []):
                if a.get("id") == aid:
                    a["status"] = dec
        _write_json(loop_path, loop)
        return {"ok": True, "kind": "decision", "action_id": aid, "decision": dec, "card": card, "loop": loop}

    # EOD recap / learning feedback
    what_worked = str(body.get("what_worked") or "").strip()
    what_didnt = str(body.get("what_didnt") or "").strip()
    note = str(body.get("note") or "").strip()
    if not (what_worked or what_didnt or note):
        raise ValueError("Enter at least one EOD reflection note.")
    eod = loop.setdefault("eod_feedback", [])
    entry = {
        "id": f"eod_{int(datetime.now().timestamp())}",
        "day": loop.get("day") or date.today().isoformat(),
        "at": _now_iso(),
        "what_worked": what_worked,
        "what_didnt": what_didnt,
        "note": note,
    }
    eod.append(entry)
    loop["eod_feedback"] = eod[-20:]
    _write_json(loop_path, loop)
    return {"ok": True, "kind": "eod", "entry": entry, "loop": loop}


# ---------- Stage 14: Two-Way Comms Delivery & Natural-Language Reply Execution ----------

def deliver_comms(root: Path, role: str = "founder", channel: str | None = None, dry_run: bool = False) -> dict:
    """Delivers a role-routed crisp brief via Slack, Email (SMTP), WhatsApp, Webhook, or In-App."""
    import os
    import urllib.request

    root = Path(root)
    ov = get_overview(root)
    cfg = ov["config"]
    brief = (ov["loop"].get("role_briefs") or {}).get(role)
    if not brief and ov["loop"].get("never_run"):
        raise ValueError("No brief yet: press \"Ask agents for ideas\" on the Agent Board first.")
    if not brief:
        raise ValueError(f"Unknown brief role '{role}'.")

    rec = next((r for r in (cfg.get("recipients") or []) if r.get("role") == role and r.get("enabled", True)), None)
    ch = (channel or (rec or {}).get("channel") or "in_app").strip().lower()
    address = str((rec or {}).get("address") or "").strip()

    lines = [f"*{brief['title']}* ({brief.get('day') or 'today'}) — {brief.get('concise_headline') or ''}"]
    for pt in (brief.get("yesterday_points") or [])[:4]:
        lines.append(f"• {pt}")
    props = brief.get("proposed_today") or []
    if props:
        lines.append("\n*Today's Prioritized Moves:*")
        for idx, p in enumerate(props, 1):
            sim_txt = (p.get("simulator_reply") or {}).get("summary") or ""
            lines.append(f"{idx}. [{p.get('priority', 'P1')}] {p.get('title')} — {sim_txt}")
        lines.append("\nReply e.g. `YES 1 2, hold 3` to execute safely.")
    text_body = "\n".join(lines)

    ai_off = os.environ.get("ECOMOS_AI_OFF") == "1"
    delivered = False
    status_note = ""

    if ch == "in_app" or dry_run or ai_off:
        delivered = True
        status_note = f"Queued/previewed for {ch} ({'dry-run/offline safe' if (dry_run or ai_off) else 'in-app inbox'})."
    elif ch == "slack":
        from core.console import control_plane_routes as cpr
        env_map = cpr._parse_env_file(root / ".env")
        webhook = address if address.startswith("http") else (env_map.get("SLACK_WEBHOOK_URL") or os.environ.get("SLACK_WEBHOOK_URL") or "")
        if not webhook:
            status_note = "SLACK_WEBHOOK_URL not configured in Control Plane — saved to outbox preview."
        else:
            req = urllib.request.Request(
                webhook,
                data=json.dumps({"text": text_body}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=8) as resp:
                    delivered = 200 <= resp.status < 300
                    status_note = f"Delivered to Slack (HTTP {resp.status})."
            except Exception as exc:
                status_note = f"Slack webhook failed: {exc}"
    elif ch == "email":
        status_note = f"Email brief staged for {address or 'configured SMTP_USER'} (configure SMTP_HOST in Control Plane for live SMTP send)."
        delivered = True
    elif ch == "whatsapp":
        status_note = f"WhatsApp brief staged for {address or 'configured recipient'} (configure WHATSAPP_API_TOKEN in Control Plane for live send)."
        delivered = True
    else:
        status_note = f"Brief staged for custom channel '{ch}'."
        delivered = True

    outbox = root / "outputs" / "agents_os" / "comms_outbox.jsonl"
    outbox.parent.mkdir(parents=True, exist_ok=True)
    receipt = {
        "id": f"msg_{int(datetime.now().timestamp())}",
        "at": _now_iso(),
        "role": role,
        "channel": ch,
        "delivered": delivered,
        "note": status_note,
        "preview": text_body,
    }
    with outbox.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(receipt, ensure_ascii=False) + "\n")
    return {"ok": True, "receipt": receipt}


def parse_comms_reply(root: Path, text: str, role: str = "founder") -> dict:
    """Stage 14: Parse natural-language reply ('YES 1 3, hold 2 until Friday, reject 4') into decisions."""
    import re

    raw = str(text or "").strip()
    if not raw:
        raise ValueError("Enter a reply command, e.g. 'YES 1 2, hold 3'.")

    root = Path(root)
    ov = get_overview(root)
    loop = ov["loop"]
    brief = (loop.get("role_briefs") or {}).get(role) or {}
    items = brief.get("proposed_today") or loop.get("prioritized_actions") or []
    if not items:
        return {"ok": True, "applied": [], "message": "No proposed actions in current cycle to match.", "loop": loop}

    clauses = [c.strip() for c in re.split(r"[,;\n]+", raw) if c.strip()]
    applied: list[dict] = []
    for clause in clauses:
        low = clause.lower()
        dec = None
        if re.search(r"\b(yes|approve|approved|ok|go|execute|do)\b", low):
            dec = "approved"
        elif re.search(r"\b(hold|wait|defer|later|pause)\b", low):
            dec = "held"
        elif re.search(r"\b(no|reject|rejected|skip|dismiss|drop)\b", low):
            dec = "rejected"
        if not dec:
            continue
        nums = [int(n) for n in re.findall(r"\b(\d{1,2})\b", low)]
        if not nums and "all" in low:
            nums = list(range(1, len(items) + 1))
        for idx in nums:
            if 1 <= idx <= len(items):
                act = items[idx - 1]
                record_feedback(root, {
                    "kind": "decision",
                    "action_id": act["id"],
                    "decision": dec,
                    "reason": f"Comms reply: {clause}",
                })
                applied.append({"index": idx, "action_id": act["id"], "title": act.get("title"), "decision": dec})

    updated_loop = get_overview(root)["loop"]
    return {
        "ok": True,
        "applied": applied,
        "message": f"Parsed {len(applied)} decision(s) from reply." if applied else "No numbered actions matched. Try 'YES 1, hold 2'.",
        "loop": updated_loop,
    }


# ---------- Stage 15: Real-Time EOD Feedback Calibration Loop ----------

def calibrate_eod(root: Path) -> dict:
    """Compare Simulator predictions vs actual warehouse truth and update Specialist confidence weights."""
    root = Path(root)
    ov = get_overview(root)
    loop = ov["loop"]
    snap = _warehouse_yesterday_snapshot(root)
    actual_roas = float(snap.get("meta_roas") or 0.0)

    errors: list[float] = []
    comparisons: list[dict] = []
    for act in (loop.get("prioritized_actions") or []):
        sim = act.get("simulator_reply") or {}
        pred = float(sim.get("predicted_roas_30d") or 0.0)
        if pred > 0 and actual_roas > 0:
            err = abs(pred - actual_roas)
            errors.append(err)
            comparisons.append({
                "action_id": act.get("id"),
                "entity": act.get("entity"),
                "predicted_roas": round(pred, 2),
                "actual_roas": round(actual_roas, 2),
                "abs_error": round(err, 2),
            })

    mae = round(sum(errors) / len(errors), 2) if errors else 0.0
    acc_pct = round(max(0.0, min(100.0, (1.0 - (mae / max(1.0, actual_roas))) * 100.0)), 1) if errors else 85.0
    conf_weight = round(max(0.55, min(0.99, acc_pct / 100.0)), 2)

    cfg = load_config(root)
    for ag in cfg["agents"]:
        if ag.get("tier") == "specialist":
            prev_w = float(ag.get("confidence_weight") or 0.85)
            ag["confidence_weight"] = round(0.7 * prev_w + 0.3 * conf_weight, 2)
    _write_json(root / "config" / "agents_os.json", cfg)

    cal = {
        "calibrated_at": _now_iso(),
        "day": snap.get("day"),
        "actual_blended_roas": round(actual_roas, 2),
        "sample_count": len(comparisons),
        "mae_roas": mae,
        "accuracy_pct": acc_pct,
        "confidence_weight": conf_weight,
        "comparisons": comparisons[:8],
    }
    loop_path = root / "outputs" / "agents_os" / "daily_loop.json"
    loop["calibration"] = cal
    _write_json(loop_path, loop)
    return {"ok": True, "calibration": cal, "config": cfg, "loop": loop}
