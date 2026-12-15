"""Loop 1: every "no" the owner gives, with its reason, becomes a drafted change the owner can accept in one click.

    python -m core.learn.rejections <brand_folder>            draft from new rejections (the daily run does this)
    python -m core.learn.rejections <brand_folder> --list     the open drafts

Reading the reason is deterministic (word patterns, no model): it decides what kind of change the reason asks for.

  too early, let it learn, just launched     a pause came before the campaign had time: launch grace +7 days
  short window, one bad week, give it time   the pause read too few days: pause window +7 days
  sale, festival, promo                      sale days distorted the read: hold days around a sale +2
  too fast, too much, slowly                 a raise was too big: scale step -5 points
  brand, awareness, feeds, top of funnel     the owner judges this campaign on more than its own ROAS: a brand rule
  stock, inventory, out of stock             not the ad's fault: a fact for the agent's context
  tracking, numbers wrong, not matching      the data was off: a correction, and the signal check is re-run
  anything else                              the reason itself, as a correction tied to that ticket

A setting change is checked first on the brand's past with the simulator (how it would have changed the goal's
points, revenue and gross profit over the last 12 months, the same way the Goals screen counts) and always stays
inside the pack's range. Nothing applies until the owner accepts: a setting is then written to the brand's
tuning.yaml (where the daily run reads it), a rule or fact is confirmed as an expert input and compiled into a card.
Drafts and decisions are logged in the decision ledger.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

import yaml
from core.engine import currency as _cur

OUT = "outputs/learn/drafts.json"
PATTERNS = [   # (id, regex, action kinds it applies to (None = any), what it becomes)
    ("too_early", r"too (early|soon)|let it learn|still learning|learning phase|just (launched|started)|new campaign|"
                  r"give it (a|some)? ?(more )?(days|time|week)", {"stop"}, ("threshold", "decisions.launch_grace_days", +7)),
    ("short_window", r"one bad (week|day)|short window|bad (few )?days|blip|temporary|will (recover|pick up)|"
                     r"more (data|days)", {"stop"}, ("threshold", "decisions.pause_window_days", +7)),
    ("sale", r"\bsale\b|festiv|diwali|promo|offer period|discount|black friday|launch week", None,
     ("threshold", "decisions.sale_hold_days", +2)),
    ("too_fast", r"too (fast|much|big|aggressive)|slow(ly)?|smaller step|gradual", {"scale"},
     ("threshold", "decisions.scale_step_pct", -5)),
    ("strategic", r"\bbrand\b|awareness|top of (the )?funnel|\btof\b|feeds|halo|assist|prospecting pool|"
                  r"keeps? (the )?(retarget|remarket)", None, ("rule", None, None)),
    ("stock", r"out of stock|stock|inventory|restock|sold out", None, ("fact", None, None)),
    ("data", r"tracking|pixel|capi|numbers? (are |is )?(wrong|off)|not matching|data (is )?(wrong|off|bad)|double count",
     None, ("correction", None, None)),
]
SIM_KNOBS = {"decisions.launch_grace_days": ("below_bar", "launch_days"),
             "decisions.pause_window_days": ("below_bar", "window_days"),
             "decisions.pause_share_of_account": ("below_bar", "share_of_account"),
             "decisions.no_purchase_cpa_multiple": ("no_purchase", "cpa_multiple")}


def _kind(action: str) -> str | None:
    from core.knowledge.card_outcomes import kind
    return kind(action or "")


def rejections(root: Path) -> list[dict]:
    """Each rejected ticket with the owner's reason and the ticket it rejected."""
    from core.memory.warehouse import connect
    con = connect(Path(root) / "warehouse.duckdb", read_only=True)
    try:
        rows = con.execute("""SELECT ticket_id, event_type, actor, CAST(payload AS VARCHAR), created_at FROM decision_ledger
                              WHERE event_type IN ('proposed', 'rejected') ORDER BY seq""").fetchall()
    finally:
        con.close()
    proposed, out = {}, []
    for tid, ev, actor, pl, at in rows:
        p = json.loads(pl or "{}")
        if ev == "proposed":
            proposed[tid] = p
        elif ev == "rejected":
            t = proposed.get(tid, {})
            out.append({"ticket_id": tid, "by": actor, "why": (p.get("why") or "").strip(), "at": str(at),
                        "action": str(t.get("action", "")), "entity": t.get("entity_name") or t.get("entity_id"),
                        "rule": t.get("rule") or (t.get("evidence") or {}).get("rule"), "ticket": t})
    return out


def classify(why: str, action: str) -> tuple[str, tuple]:
    k = _kind(action)
    w = why.lower()
    for pid, rx, kinds, becomes in PATTERNS:
        if (kinds is None or k in kinds) and re.search(rx, w):
            return pid, becomes
    return "other", ("correction", None, None)


def _sim_check(root: Path, knob: str, value) -> dict | None:
    """What the changed setting would have done over the last 12 months, against today's settings, in goal points."""
    if knob not in SIM_KNOBS:
        return None
    from datetime import timedelta

    from core.sim import goals
    from core.sim.run import Sim
    sim = Sim(root)
    sp = goals.Space(sim)
    goal = goals.load(root)
    cur = goals._current(sim)
    new = json.loads(json.dumps(cur))
    grp, key = SIM_KNOBS[knob]
    new[grp][key] = value
    p = sim.panel
    b = len(p.dates) - 1
    a = p.idx(p.dates[-1] - timedelta(days=365))
    o0, o1 = goals._fixed_outcome(sp, goal, cur, a, b), goals._fixed_outcome(sp, goal, new, a, b)
    d = lambda k: round(o1[k] - o0[k])
    return {"period": [str(p.dates[a].date()), str(p.dates[b].date())], "goal": goal["label"],
            "goal_points": None if o1["score"] is None or o0["score"] is None else round(o1["score"] - o0["score"], 2),
            "revenue": d("revenue"), "gross_profit": d("gross_profit"), "pauses": [o0["pauses"], o1["pauses"]],
            "say": f"Over the last 12 months this would have changed revenue by {_cur.sym()}{d('revenue'):+,} and gross profit by "
                   f"{_cur.sym()}{d('gross_profit'):+,} ({o0['pauses']} -> {o1['pauses']} pauses), counted the way the goal counts."}


def _load(root: Path) -> dict:
    p = Path(root) / OUT
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"drafts": []}


def _save(root: Path, doc: dict) -> None:
    p = Path(root) / OUT
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, indent=1, ensure_ascii=False, default=str), encoding="utf-8")


def draft(root: Path) -> dict:
    """Draft a change for every rejection not drafted yet. Returns the new drafts."""
    from core import expert
    from core.engine.tuning import Tuning
    root = Path(root)
    doc = _load(root)
    done = {d["ticket_id"] for d in doc["drafts"]}
    t = Tuning(root)
    new = []
    for r in rejections(root):
        if r["ticket_id"] in done or not r["why"]:
            continue
        pid, (kind, knob, step) = classify(r["why"], r["action"])
        ctx = f"Ticket {r['ticket_id']} ({r['action']} '{r['entity']}') rejected on {r['at'][:10]}: \"{r['why']}\""
        d = {"ticket_id": r["ticket_id"], "pattern": pid, "kind": kind, "why": r["why"], "context": ctx,
             "status": "draft", "drafted_at": datetime.now().isoformat(timespec="seconds")}
        if kind == "threshold":
            spec = t.spec.get(knob, {})
            cur = t.get(knob)
            val = cur + step
            val = max(spec.get("min", val), min(spec.get("max", val), val))
            if val == cur:
                kind, d["kind"] = "correction", "correction"
                d["note"] = f"{knob} is already at the edge of its range ({cur}); kept as a correction instead"
            else:
                val = type(cur)(val) if isinstance(cur, (int, float)) else val
                d.update(knob=knob, current=cur, proposed=val, range=[spec.get("min"), spec.get("max")],
                         diff=f"{knob}: {cur} -> {val} (allowed {spec.get('min')}..{spec.get('max')})")
                try:
                    d["replay"] = _sim_check(root, knob, val)
                except Exception as e:
                    d["replay"] = {"error": str(e)[:200]}
        structured = ({"knob": d.get("knob"), "value": d.get("proposed"), "why": r["why"]} if kind == "threshold" else
                      {"title": r["why"][:90], "claim": r["why"], "body": ctx, "skill": "decision-planner", "hard": False,
                       "topic": "owner rejections"} if kind == "rule" else
                      {"claim": r["why"], "context": ctx, "ticket_id": r["ticket_id"]})
        e = expert.add(root, kind, f"{r['why']}\n\n{ctx}", by=r["by"] or "owner", structured=structured,
                       source=f"rejection {r['ticket_id']}", auto=False)
        d["expert_id"] = e["id"]
        doc["drafts"].append(d)
        new.append(d)
    if new:
        _save(root, doc)
        _ledger(root, "agent", {"kind": "drafts_from_rejections", "count": len(new),
                                "tickets": [d["ticket_id"] for d in new]})
    return {"new": new, "open": [d for d in doc["drafts"] if d["status"] == "draft"]}


def decide(root: Path, ticket_id: str, accept: bool, by: str, why: str = "") -> dict:
    """The owner accepts or declines a draft. Accepting a setting writes it to the brand's tuning.yaml."""
    from core import expert
    from core.engine.tuning import Tuning
    root = Path(root)
    doc = _load(root)
    d = next((x for x in doc["drafts"] if x["ticket_id"] == ticket_id and x["status"] == "draft"), None)
    if d is None:
        raise ValueError(f"no open draft for {ticket_id}")
    if accept:
        if d["kind"] == "threshold":
            msg = Tuning(root)._check(d["knob"], d["proposed"])
            if msg:
                raise ValueError(msg)
            _set_knob(root, d["knob"], d["proposed"], f"owner accepted the draft from rejection {ticket_id}: {d['why']}")
        expert.set_status(root, d["expert_id"], "confirmed", why=why or "accepted from a rejection draft", by=by)
        if d["kind"] != "threshold":
            expert.compile_all(root)
    else:
        expert.set_status(root, d["expert_id"], "rejected", why=why or "declined", by=by)
    d.update(status="accepted" if accept else "declined", decided_by=by, decided_at=datetime.now().isoformat(timespec="seconds"),
             decided_why=why)
    _save(root, doc)
    _ledger(root, by, {"kind": "draft_accepted" if accept else "draft_declined", "ticket": ticket_id,
                       "change": d.get("diff") or d["kind"], "why": why})
    return d


def _set_knob(root: Path, knob: str, value, note: str) -> None:
    p = Path(root) / "tuning.yaml"
    data = (yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else None) or {}
    node = data
    *path, last = knob.split(".")
    for k in path:
        node = node.setdefault(k, {})
    node[last] = value
    header = "".join(ln for ln in (p.read_text(encoding="utf-8").splitlines(True) if p.exists() else []) if ln.startswith("#"))
    header += f"# {datetime.now():%Y-%m-%d} {knob} = {value}: {note[:160]}\n"
    p.write_text(header + yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _ledger(root: Path, by: str, payload: dict) -> None:
    from core.memory.episodic_ledger import append_event
    from core.memory.warehouse import connect
    con = connect(Path(root) / "warehouse.duckdb")
    try:
        append_event(con, ticket_id="LEARN", event_type="note", actor=by, payload=payload)
    finally:
        con.close()


if __name__ == "__main__":
    root = Path(sys.argv[1])
    if "--list" in sys.argv:
        print(json.dumps(_load(root)["drafts"], indent=1, ensure_ascii=False))
    else:
        r = draft(root)
        print(f"{len(r['new'])} new draft(s); {len(r['open'])} open")
        for d in r["new"]:
            print(f"- {d['ticket_id']} [{d['pattern']}] {d.get('diff') or d['kind']}: {d['why']}")
