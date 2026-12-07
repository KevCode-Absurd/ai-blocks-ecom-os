"""The owner's yes or no on each proposal, recorded in the hash-chained decision ledger.

    python -m core.pack.decide list    <brand>                       this run's proposals and what you decided
    python -m core.pack.decide approve <brand> T-2026-11-24-005 --why "Offer is 15% off, 27 Nov to 1 Dec"
    python -m core.pack.decide reject  <brand> T-2026-11-24-006 --why "We will not exclude men; gifting buyers"
    python -m core.pack.decide verify  <brand>                       check the ledger's chain

Approving a proposal does not change the ad account. At autonomy level 1 you make the change yourself in Ads Manager;
at level 2 the deployer may make exactly that change, and only if the ticket also passed its safety checks. Your reason
is kept with the decision: the record-keeper reads it, and a rejection with a reason becomes a lesson the agent sees
next run. A blocked proposal cannot be approved here; clear what blocks it first.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from core.memory.episodic_ledger import append_event, verify_chain
from core.memory.warehouse import connect, init_schema

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def ws_path(brand: str) -> Path:
    p = Path(brand)
    return p if (p / "workspace.yaml").exists() or p.is_absolute() else REPO / "clients" / brand


def tickets(ws: Path) -> list[dict]:
    p = ws / "outputs" / "agent" / "agent_tickets.json"
    tk = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    tk = tk.get("tickets", []) if isinstance(tk, dict) else tk
    runs = sorted({str(t.get("ticket_id", ""))[:12] for t in tk if t.get("ticket_id")})
    return [t for t in tk if runs and str(t.get("ticket_id", "")).startswith(runs[-1])]


def verdict(t: dict) -> str:
    v = t.get("validator")
    return (v or {}).get("verdict") if isinstance(v, dict) else (t.get("verdict") or "?")


def decisions(con) -> dict[str, dict]:
    rows = con.execute("SELECT ticket_id, event_type, CAST(payload AS VARCHAR), created_at FROM decision_ledger "
                       "WHERE event_type IN ('approved','rejected') ORDER BY seq").fetchall()
    return {r[0]: {"decision": r[1], "why": json.loads(r[2]).get("why"), "at": str(r[3])[:16]} for r in rows}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["list", "approve", "reject", "verify"])
    ap.add_argument("brand")
    ap.add_argument("ticket", nargs="?")
    ap.add_argument("--why", default="")
    ap.add_argument("--by", default="owner")
    a = ap.parse_args(argv)
    ws = ws_path(a.brand)
    con = connect(ws / "warehouse.duckdb")
    init_schema(con)  # a brand that has not run yet still gets a ledger
    try:
        if a.cmd == "verify":
            bad = verify_chain(con)
            n = con.execute("SELECT count(*) FROM decision_ledger").fetchone()[0]
            print(f"{n} ledger events; " + ("chain intact" if not bad else f"BROKEN at rows {bad}"))
            return 1 if bad else 0
        done = decisions(con)
        tk = tickets(ws)
        if a.cmd == "list":
            for t in tk:
                d = done.get(t["ticket_id"])
                print(f"{t['ticket_id']}  [{verdict(t)}]  {t.get('entity_name') or t.get('action')}"
                      + (f"\n    you {d['decision']} it {d['at']}: {d['why'] or ''}" if d else "\n    waiting for your decision"))
            return 0
        if not a.ticket:
            ap.error("name the ticket")
        t = next((x for x in tk if x.get("ticket_id") == a.ticket), None)
        if t is None:
            print(f"{a.ticket} is not in this run's proposals (python -m core.pack.decide list {a.brand})")
            return 1
        if a.cmd == "approve" and verdict(t) != "PASS":
            why = (t.get("validator") or {}).get("blocked_by") if isinstance(t.get("validator"), dict) else t.get("blocked_by")
            print(f"{a.ticket} did not pass its safety checks ({why or verdict(t)}); it cannot be approved until that clears.")
            return 1
        if a.ticket in done:
            print(f"already {done[a.ticket]['decision']} on {done[a.ticket]['at']}; a decision is final. Ask the agent for a new proposal instead.")
            return 1
        event = "approved" if a.cmd == "approve" else "rejected"
        h = append_event(con, ticket_id=a.ticket, event_type=event, actor=a.by,
                         payload={"why": a.why, "action": t.get("action"), "entity": t.get("entity_name")})
        print(f"{event}: {a.ticket} (ledger row {h[:12]})")
        return 0
    finally:
        con.close()


if __name__ == "__main__":
    raise SystemExit(main())
