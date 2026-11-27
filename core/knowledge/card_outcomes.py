"""Which Playbook Cards led to good calls: every ticket's cited cards, scored against what happened next.

    python -m core.knowledge.card_outcomes clients/brand-01

For each ticket in the decision ledger (its `cards` list plus any card id in its text):
1. Find what it acts on: a campaign, an ad set or ad (mapped to its campaign), or the whole account. Tests,
   creative batches and audience slices are scored at their readout, not here.
2. Score it three times, at 7, 14 and 30 days after the ticket (each once the daily data covers that window):
   scale or raise   right if the entity made gross profit after ad costs in the window (POAS above 1);
   pause, cut, kill right if it kept losing money (so stopping it would have saved money), wrong if it made money.
   At level 1 nothing was executed, so this scores the call's direction against what actually happened.
3. Append one `outcome` event per ticket and horizon to the hash-chained ledger (never twice), and count the
   owner's `approved` / `rejected` events for the same ticket. A card's record uses each ticket's longest scored
   horizon, so a 7-day read counts until the 30-day one replaces it.
4. Write outputs/record-keeper/card_outcomes.json: per card, tickets cited, scored, right, wrong, waiting, owner
   approvals and rejections. The card retriever reads it and weights each card by its record on this brand.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import timedelta
from pathlib import Path

import pandas as pd

from core.engine.tuning import Tuning
from core.engine.workspace import Workspace
from core.memory import warehouse
from core.memory.episodic_ledger import append_event

CARD_ID = re.compile(r"\bMB-[A-Z]{2}-\d{4}\b")
SCALE = ("scale", "raise", "increase", "budget_up")
STOP = ("pause", "kill", "cut", "decrease", "budget_down", "turn_off", "switch_off")
OUT = "outputs/record-keeper/card_outcomes.json"
HORIZONS = (7, 14, 30)


def load_outcomes(root: str | Path) -> dict:
    """Each card's record on this brand: scored ticket outcomes, plus every confirmed owner correction that says
    the card was wrong here (counted as a wrong call, so the retriever ranks it lower at once)."""
    p = Path(root) / OUT
    cards: dict = {}
    if p.exists():
        try:
            cards = json.loads(p.read_text(encoding="utf-8")).get("cards", {})
        except json.JSONDecodeError:
            cards = {}
    try:
        from core.expert import state  # noqa: PLC0415 - optional layer; avoids an import cycle

        for e in state(Path(root)):
            if e["status"] == "confirmed" and e["type"] == "correction":
                for cid in (e.get("structured") or {}).get("contradicts") or []:
                    c = cards.setdefault(cid, {"cited": 0, "scored": 0, "right": 0, "wrong": 0})
                    c["wrong"] = c.get("wrong", 0) + 1
                    c["owner_contradicted"] = c.get("owner_contradicted", 0) + 1
    except (OSError, json.JSONDecodeError, KeyError):
        pass
    return cards


def ledger_rows(ws: Workspace) -> pd.DataFrame:
    con = warehouse.connect(ws.root / "warehouse.duckdb")
    try:
        warehouse.init_schema(con)
        return con.execute("SELECT seq, ticket_id, event_type, actor, payload, created_at FROM decision_ledger ORDER BY seq").df()
    finally:
        con.close()


def tickets(rows: pd.DataFrame) -> dict[str, dict]:
    """Latest proposed version of each ticket, with its cards and the day it was proposed."""
    out = {}
    for r in rows[rows.event_type == "proposed"].itertuples():
        p = json.loads(r.payload)
        cards = set(p.get("cards") or []) | set(CARD_ID.findall(json.dumps(p, ensure_ascii=False)))
        out[r.ticket_id] = {"ticket_id": r.ticket_id, "action": str(p.get("action", "")), "level": p.get("level"),
                            "entity_id": str(p.get("entity_id", "")), "entity_name": p.get("entity_name"),
                            "cards": sorted(cards), "day": pd.Timestamp(r.created_at).normalize()}
    return out


def campaigns_for(ws: Workspace, t: dict, daily_ids: set[str]) -> list[str] | None:
    if t.get("level") == "account" or t["entity_id"] in ("account", ""):
        return sorted(daily_ids) if t.get("level") == "account" else None
    e = re.sub(r"\D", "", t["entity_id"])
    if not e:
        return None
    if e in daily_ids:
        return [e]
    for f in ("meta/adsets.csv", "meta/ads.csv"):
        d = ws.csv(f)
        if d is not None:
            idcol = "adset_id" if "adsets" in f else "ad_id"
            col = idcol if idcol in d else "id"
            hit = d[d[col].astype(str) == e]
            if len(hit) and "campaign_id" in hit:
                return [str(hit.campaign_id.iloc[0])]
    return None


def kind(action: str) -> str | None:
    a = action.lower()
    if any(w in a for w in SCALE):
        return "scale"
    if any(w in a for w in STOP):
        return "stop"
    return None


def daily_gp(ws: Workspace) -> pd.DataFrame:
    d = ws.csv("meta/insights_campaign_daily.csv")
    d["day"] = pd.to_datetime(d.date_start)
    d["campaign_id"] = d.campaign_id.astype(str)
    rm = ws.csv("outputs/data-analyst/retro_monthly.csv")
    gp = dict(zip(rm.month, rm.gp_ratio_used)) if rm is not None and "gp_ratio_used" in rm else {}
    fallback = sum(gp.values()) / len(gp) if gp else 0.5
    d["gp"] = d.purchase_value * d.month.map(gp).fillna(fallback) - d.spend
    return d


def _score(d: pd.DataFrame, camps: list[str], k: str, day: pd.Timestamp, h: int, last_day: pd.Timestamp) -> dict:
    start, end = day + timedelta(days=1), day + timedelta(days=h)
    if last_day < end:
        return {"verdict": None, "status": f"waiting: data runs to {last_day.date()}, the {h}-day window ends {end.date()}"}
    w = d[d.campaign_id.isin(camps) & (d.day >= start) & (d.day <= end)]
    gp, spend, rev = float(w.gp.sum()), float(w.spend.sum()), float(w.purchase_value.sum())
    right = gp > 0 if k == "scale" else gp < 0
    return {"verdict": "right" if right else "wrong", "status": "scored", "horizon_days": h,
            "window": [str(start.date()), str(end.date())], "gp_after": round(gp), "spend_after": round(spend),
            "revenue_after": round(rev)}


def run(path: str | Path) -> dict:
    ws = Workspace(path)
    rows = ledger_rows(ws)
    tk = tickets(rows)
    d = daily_gp(ws)
    last_day = d.day.max()
    ids = set(d.campaign_id)
    W = int(Tuning(ws.root).get("decisions.replay_window_days"))
    prior: dict[tuple[str, int], dict] = {}
    for r in rows[rows.event_type == "outcome"].itertuples():
        pl = json.loads(r.payload)
        prior[(r.ticket_id, int(pl.get("horizon_days") or W))] = pl      # older events: the one replay window
    owner = rows[rows.event_type.isin(["approved", "rejected"])]
    owner_v = {r.ticket_id: r.event_type for r in owner.itertuples()}
    executed = set(rows[rows.event_type == "executed"].ticket_id)

    results, new_events = [], []
    for t in tk.values():
        k = kind(t["action"])
        camps = campaigns_for(ws, t, ids) if k else None
        row = {**t, "day": str(t["day"].date()), "kind": k, "horizons": {}}
        if not k:
            row.update(verdict=None, status="not scored here (test, creative or slice: scored at readout)")
        elif not camps:
            row.update(verdict=None, status="not measurable (entity not found in the daily data)")
        else:
            for h in HORIZONS:
                res = prior.get((t["ticket_id"], h))
                if res is None:
                    res = _score(d, camps, k, t["day"], h, last_day)
                    if res["verdict"]:
                        res.update(executed=t["ticket_id"] in executed,
                                   basis="executed" if t["ticket_id"] in executed else "shadow: direction of the call vs what happened")
                        new_events.append((t, res))
                row["horizons"][str(h)] = res
            scored = [row["horizons"][str(h)] for h in HORIZONS if row["horizons"][str(h)].get("verdict")]
            last = scored[-1] if scored else None
            row.update(verdict=last["verdict"] if last else None,
                       status=f"scored at {last['horizon_days']} days" if last else row["horizons"][str(HORIZONS[0])]["status"],
                       gp_after=last.get("gp_after") if last else None)
        results.append(row)

    if new_events:
        con = warehouse.connect(ws.root / "warehouse.duckdb")
        try:
            for t, res in new_events:
                append_event(con, ticket_id=t["ticket_id"], event_type="outcome", actor="card_outcomes.py",
                             skill="record-keeper", payload={**res, "cards": t["cards"]})
        finally:
            con.close()

    cards: dict[str, dict] = {}
    for r in results:
        for c in r["cards"]:
            s_ = cards.setdefault(c, {"cited": 0, "scored": 0, "right": 0, "wrong": 0, "waiting": 0,
                                      "owner_approved": 0, "owner_rejected": 0, "tickets": [],
                                      "by_horizon": {str(h): {"right": 0, "wrong": 0} for h in HORIZONS}})
            s_["cited"] += 1
            s_["tickets"].append(r["ticket_id"])
            if r.get("verdict"):
                s_["scored"] += 1
                s_[r["verdict"]] += 1
            elif str(r.get("status", "")).startswith("waiting"):
                s_["waiting"] += 1
            for h, res in (r.get("horizons") or {}).items():
                if res.get("verdict"):
                    s_["by_horizon"][h][res["verdict"]] += 1
            v = owner_v.get(r["ticket_id"])
            if v:
                s_["owner_" + v] += 1
    actions: dict[str, dict] = {}                 # the record of each kind of call, for the owner and Loop 1
    for r in results:
        if not r.get("kind"):
            continue
        a_ = actions.setdefault(r["kind"], {str(h): {"right": 0, "wrong": 0, "gp_after": 0} for h in HORIZONS})
        for h, res in (r.get("horizons") or {}).items():
            if res.get("verdict"):
                a_[h][res["verdict"]] += 1
                a_[h]["gp_after"] += res.get("gp_after") or 0
    out = {"data_runs_to": str(last_day.date()), "horizons": list(HORIZONS), "tickets": results, "cards": cards,
           "by_action": actions,
           "how": "Each call is scored at 7, 14 and 30 days: scale calls are right when the entity made gross profit after "
                  "ads in the window; pause or cut calls are right when it kept losing money. A card's record uses each "
                  "ticket's longest scored window. Owner approvals and rejections are counted separately. The retriever "
                  "weights cards by (right + 1) / (right + wrong + 2) + 0.5."}
    p = ws.root / OUT
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return {"tickets": len(results), "scored_now": len(new_events), "cards_tracked": len(cards),
            "cards_with_a_score": sum(1 for c in cards.values() if c["scored"]), "data_runs_to": out["data_runs_to"]}


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2))
