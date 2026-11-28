"""python -m core.capi config|dry-run|gates|send <brand> — see core/capi/__init__.py and core/capi/send.py."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import core.capi as capi


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.capi")
    ap.add_argument("cmd", choices=["config", "dry-run", "gates", "send"])
    ap.add_argument("brand")
    ap.add_argument("--days", type=int, default=7)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    root = Path(a.brand)
    if a.cmd in ("gates", "send"):   # the switch's checklist, or one batch pass (nothing is sent while capi.send is false)
        from core.capi import send  # noqa: PLC0415
        if a.cmd == "gates":
            send.run_gate_dry_run(root, a.days, by="cli")
            print(json.dumps({**send.settings(root), **send.gates(root)}, indent=1, ensure_ascii=False))
        else:
            print(json.dumps(send.run(root), indent=1, ensure_ascii=False))
        return 0
    out = root / "capi"
    out.mkdir(parents=True, exist_ok=True)
    cfg = capi.build_config(root)
    if a.cmd == "config":
        (out / "worker_config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"wrote {out / 'worker_config.json'}: {len(cfg['sku_costs'])} SKU costs"
              f" (priced for {cfg['costs_priced_for'] or 'the cost sheet date'}), {len(cfg['category_margins'])} category margins,"
              f" default margin {cfg['default_margin']}")
        return 0
    orders = capi.orders_from_lines(root, a.days)
    # a dry run prices orders as if they had just been paid, so the 7-day age limit does not hide them
    rows = []
    for o in orders:
        from datetime import datetime  # noqa: PLC0415
        r = capi.build_events(o, cfg, now=datetime.fromisoformat(o["created_at"]).timestamp())
        rows.append({"order_id": o["order_id"], "skipped": r["skipped"], "events": [e["event_name"] for e in r["events"]],
                     **{k: r["profit"][k] for k in ("revenue", "gross_profit", "margin_tier")}, "payload": r["events"]})
    with open(out / "dry_run.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tiers = Counter(r["margin_tier"] for r in rows)
    rev, gp = sum(r["revenue"] for r in rows), sum(r["gross_profit"] for r in rows)
    print(json.dumps({"orders": len(rows), "events": sum(len(r["events"]) for r in rows),
                      "new_customer_events": sum("AIB_GrossProfit_NewCustomer" in r["events"] for r in rows),
                      "skipped": dict(Counter(r["skipped"] for r in rows if r["skipped"])), "tiers": dict(tiers),
                      "revenue": round(rev), "gross_profit": round(gp), "gp_share": round(gp / rev, 3) if rev else None,
                      "negative_gp_orders": sum(r["gross_profit"] < 0 for r in rows), "file": str(out / "dry_run.jsonl")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
