"""Shared seeded-DB brand fixture and live HTTP helper for Golden Path E2E tests."""

from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from datetime import date, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from core.console import serve as console_serve
from core.memory.episodic_ledger import append_event
from core.memory.warehouse import connect as wh_connect
from core.memory.warehouse import init_schema


def seed_brand_workspace(root: Path, brand_name: str = "Demo Seed Brand") -> Path:
    """Create a complete deterministic seeded DuckDB brand workspace for E2E tests."""
    root.mkdir(parents=True, exist_ok=True)
    for sub in ("brand_brain", "inputs", "memory", "outputs/act", "outputs/console", "outputs/launch/uploads"):
        (root / sub).mkdir(parents=True, exist_ok=True)

    (root / "workspace.yaml").write_text(
        yaml.safe_dump({"name": brand_name, "currency": "INR", "gross_margin": 0.55}, sort_keys=False),
        encoding="utf-8",
    )
    (root / "connections.yaml").write_text(
        yaml.safe_dump({"meta": {"route": "api", "account_id": "act_123456789"}}, sort_keys=False),
        encoding="utf-8",
    )
    (root / "tuning.yaml").write_text(
        yaml.safe_dump({"act": {"dry_run": True}}, sort_keys=False),
        encoding="utf-8",
    )
    (root / "founder.yaml").write_text(
        yaml.safe_dump({"enabled": True, "currency": "INR", "tax": {"gst_rate": 0.12, "prices_include_gst": True}}, sort_keys=False),
        encoding="utf-8",
    )
    (root / "brand_brain" / "brain.md").write_text(
        f"# {brand_name}\n\nHero product: Everyday Tote at Rs 1490 [owner].\n",
        encoding="utf-8",
    )
    (root / "inputs" / "sku_recipe.csv").write_text(
        "product,component,qty,unit_cost,valid_from\nEveryday Tote,Canvas Shell,1,420,2026-01-01\nEveryday Tote,Box Packaging,1,45,2026-01-01\n",
        encoding="utf-8",
    )

    wh = root / "warehouse.duckdb"
    con = wh_connect(wh)
    try:
        init_schema(con)
        today = date(2026, 11, 15)
        for delta in range(14):
            d = today - timedelta(days=delta)
            con.execute(
                """
                INSERT INTO main.meta_daily_insights
                  (date, level, entity_id, entity_name, campaign_id, spend, impressions, link_clicks, purchases, purchase_value)
                VALUES (?, 'account', 'act_123456789', ?, 'camp_1', 10000.0, 45000, 900, 18, 28000.0)
                """,
                [d, brand_name],
            )
            con.execute(
                """
                INSERT INTO main.orders_enriched
                  (order_id, line_id, customer_key, order_ts, order_date, sku, product_name, quantity, price, net_revenue, unit_cogs, gross_profit, margin_mode, status)
                VALUES (?, '1', ?, ?, ?, 'SKU-TOTE-1', 'Everyday Tote', 1, 1490.0, 1330.0, 465.0, 865.0, 'POAS_EXACT', 'delivered')
                """,
                [f"ORD-{delta:04d}", f"cust_{delta:04d}", f"{d.isoformat()} 10:00:00", d],
            )
        append_event(
            con,
            ticket_id="T-SEED-001",
            event_type="proposed",
            skill="decision-planner",
            actor="seed",
            autonomy_level=1,
            payload={"action": "pause_ad", "entity_id": "1001"},
        )
    finally:
        con.close()
    return root


@pytest.fixture
def seeded_brand(tmp_path: Path) -> Path:
    clients = tmp_path / "clients"
    brand_a = seed_brand_workspace(clients / "seed-alpha", "Seed Alpha")
    seed_brand_workspace(clients / "seed-beta", "Seed Beta")
    return brand_a


@pytest.fixture
def live_console(seeded_brand: Path) -> Iterator[tuple[ThreadingHTTPServer, Path]]:
    srv = console_serve.make_server(seeded_brand, port=0, host="127.0.0.1")
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        yield srv, seeded_brand
    finally:
        srv.shutdown()
        srv.server_close()


def http_json(
    srv: ThreadingHTTPServer,
    method: str,
    path: str,
    body: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, object]:
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
    raw = None if body is None else json.dumps(body).encode("utf-8")
    hdrs = {"Content-Type": "application/json", **(headers or {})}
    conn.request(method, path, body=raw, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    try:
        parsed: object = json.loads(data) if data else None
    except ValueError:
        parsed = data.decode("utf-8", errors="replace")
    return resp.status, parsed
