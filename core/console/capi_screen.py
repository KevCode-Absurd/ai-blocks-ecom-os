"""The Profit to Meta screen (ui/screens/capi.js): the master switch, what would be sent, the gates, the logs.

    GET  /api/capi          status, keys (names only), gates, sample payloads with their value breakdown, totals per
                            day (value that would be sent vs revenue), tiers, route steps, sent log, errors, switch log
    GET  /api/capi/guide    docs/agent-pack/PROFIT_TO_META.md as text (the screen shows it in a drawer)
    POST /api/capi/dry_run  (editor) the gate dry run on the last 7 days; saves outputs/capi/gate_dry_run.json
    POST /api/capi/test_send {code?}  (owner) one test event with test_event_code (Events Manager > Test events)
    POST /api/capi/switch   {on}      (owner) the master switch; on only when every gate passes; logged with who
    POST /api/capi/route    {route}   (owner) batch | worker
Nothing here sends a live event: only the tick does, and only while capi.send is true (core/capi/send.py).
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from core.capi import send

REPO = Path(__file__).resolve().parents[2]
GUIDE = REPO / "docs" / "agent-pack" / "PROFIT_TO_META.md"
SAMPLE = 6
LOSS_WORDS = {"cod_rto": ("expected_rto", "Failed COD orders (expected)"),
              "returns": ("expected_returns", "Returns (expected)"),
              "chargebacks": ("expected_chargeback", "Chargebacks (expected)"),
              "refunds_no_return": ("expected_refund_kept", "Refunds, item kept (expected)")}


def _short(ud: dict) -> dict:
    """Hashes cut for the screen (they are already SHA-256; nothing raw is ever here)."""
    return {k: ([f"{str(v[0])[:12]}…"] if isinstance(v, list) and v else v) for k, v in (ud or {}).items()}


def breakdown(row: dict, cfg: dict) -> dict:
    o, p = row["order"], row["profit"]
    tax = float(cfg.get("tax_pct") or 0)
    net = p["revenue"] / (1 + tax)
    ship_in = float(o.get("shipping_charged") or 0) / (1 + tax)
    parts = [{"label": "Price paid", "v": p["revenue"]}]
    if tax:
        parts.append({"label": "Tax in the price", "v": -round(p["revenue"] - net, 2)})
    parts.append({"label": "Product cost", "v": -round(net - p["product_gp"], 2), "basis": p["margin_tier"]})
    if ship_in:
        parts.append({"label": "Shipping the customer paid", "v": round(ship_in, 2)})
    parts += [{"label": "Shipping and packing", "v": -p["shipping_packaging"]},
              {"label": "Payment fee", "v": -p["gateway_fee"]}]
    for loss in cfg.get("losses") or []:
        k, label = LOSS_WORDS.get(loss, (None, None))
        if k:
            parts.append({"label": label, "v": -float(p.get(k) or 0), "loss": loss})
    ev = row["events"][0] if row["events"] else None
    return {"order_id": p["order_id"], "at": o["created_at"][:10], "payment": o.get("payment"), "tier": p["margin_tier"],
            "parts": parts, "gross_profit": p["gross_profit"], "value": ev["custom_data"]["value"] if ev else None,
            "events": [e["event_name"] for e in row["events"]], "skipped": row["skipped"],
            "payload": ({**ev, "user_data": _short(ev["user_data"])} if ev else None)}


def _agent_on(root: Path) -> bool | None:
    if not (root / "alwayson.db").exists():
        return None
    try:
        from core.alwayson import store  # noqa: PLC0415
        con = store.connect(root)
        try:
            return store.is_on(con)
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return None


def info(root) -> dict:
    root = Path(root)
    s, k = send.settings(root), send.keys(root)
    f = send.folder(root)
    out = {"send": s["send"], "route": s["route"], "keys": k, "env_names": {"dataset": send.ENV_DATASET, "token": send.ENV_TOKEN,
           "test_code": send.ENV_TEST}, "gates": send.gates(root), "agent_on": _agent_on(root), "state": send.state(root),
           "sent": send._tail(f / "sent.jsonl", 50), "errors": send._tail(f / "errors.jsonl", 20),  # noqa: SLF001
           "switch_log": send._tail(f / "switch_log.jsonl", 10),  # noqa: SLF001
           "gate_dry_run": send._read_json(f / "gate_dry_run.json"), "test_send": send._read_json(f / "test_send.json"),  # noqa: SLF001
           "worker_config": (root / "capi" / "worker_config.json").exists(), "has_orders": (root / "inputs" / "order_lines.csv").exists(),
           "guide": "docs/agent-pack/PROFIT_TO_META.md", "events": list(send.OUR_EVENTS), "max_batch": send.MAX_BATCH}
    if not out["has_orders"]:
        out.update(currency=None, losses=[], samples=[], days=[], tiers={}, totals=None)
        return out
    d = send.dry_run(root, send.GATE_DAYS)
    cfg, rows = d["cfg"], d["rows"]
    rows.sort(key=lambda r: (r["order"]["created_at"], r["order"]["order_id"]))
    from core.engine import post_purchase as pp  # noqa: PLC0415
    out["currency"] = cfg.get("currency")
    out["losses"] = [{"id": x, "label": pp.BY_ID[x]["label"]} for x in cfg.get("losses") or [] if x in pp.BY_ID]
    out["losses_off"] = [pp.BY_ID[x["id"]]["label"] for x in pp.LOSSES if x["id"] not in (cfg.get("losses") or [])]
    out["samples"] = [breakdown(r, cfg) for r in rows[-SAMPLE:][::-1]]
    by = defaultdict(lambda: {"revenue": 0.0, "value": 0.0, "orders": 0, "new": 0, "skipped": 0})
    tiers = defaultdict(int)
    for r in rows:
        day = by[r["order"]["created_at"][:10]]
        day["orders"] += 1
        day["revenue"] += r["profit"]["revenue"]
        tiers[r["profit"]["margin_tier"]] += 1
        if r["skipped"]:
            day["skipped"] += 1
        for e in r["events"]:
            if e["event_name"] == send.capi.EVENT_GP:
                day["value"] += e["custom_data"]["value"]
            else:
                day["new"] += 1
    out["days"] = [{"day": k2, **{a: round(b, 2) if isinstance(b, float) else b for a, b in v.items()}} for k2, v in sorted(by.items())]
    out["tiers"] = {t: tiers.get(t, 0) for t in send.capi.TIERS}
    rev = sum(x["revenue"] for x in out["days"])
    val = sum(x["value"] for x in out["days"])
    out["totals"] = {"orders": len(rows), "revenue": round(rev, 2), "value": round(val, 2), "share": round(val / rev, 4) if rev else None,
                     "negative": sum(r["profit"]["gross_profit"] < 0 for r in rows)}
    return out


def guide() -> dict:
    return {"path": "docs/agent-pack/PROFIT_TO_META.md",
            "markdown": GUIDE.read_text(encoding="utf-8") if GUIDE.exists() else "The guide is missing from this pack."}


def get(root, p: str, q: dict) -> dict | None:
    if p == "capi":
        return info(root)
    if p == "capi/guide":
        return guide()
    return None


def post(root, p: str, b: dict, by: str) -> dict:
    root = Path(root)
    if p == "capi/dry_run":
        return send.run_gate_dry_run(root, send.GATE_DAYS, by=by)
    if p == "capi/test_send":
        return send.test_send(root, by, code=str(b.get("code") or "") or None)
    if p == "capi/switch":
        return send.set_switch(root, bool(b.get("on")), by)
    if p == "capi/route":
        return send.set_route(root, str(b.get("route") or ""), by)
    raise ValueError("not a Profit to Meta route")
