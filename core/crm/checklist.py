"""What the app can reach for one brand, and what is missing. Read-only, from the real state on disk.

    access_checklist(clients/<brand>) -> {brand, items: [{id, group, title, status, detail, fix, optional}], done, total, next}

It reads connections.yaml, which keys exist in the brand's .env (names only, never a value), the warehouse's newest day,
founder.yaml, the Brand Brain, the always-on agent's last wake, the console password (set or not) and whether Claude
Code is on this computer. Status is ok, missing or stale; optional items never block "ready".

Founder installs open on it as their first screen; agencies see it per client on the Onboarding screen. The same
steps as `python -m core.pack next` sit behind it (core/pack/setup.py checklist), so the commands match.
"""

from __future__ import annotations

import time
from datetime import date
from pathlib import Path

import yaml

from core.pack.setup import _env_has, _sourced, checklist as setup_steps  # noqa: PLC2701


def _yaml(p: Path) -> dict:
    try:
        return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
    except (OSError, yaml.YAMLError):
        return {}


def _newest_meta_day(ws: Path) -> str | None:
    wh = ws / "warehouse.duckdb"
    if not wh.exists():
        return None
    try:
        import duckdb  # noqa: PLC0415
        con = duckdb.connect(str(wh), read_only=True)
        try:
            v = con.execute("SELECT max(date) FROM main.meta_daily_insights").fetchone()[0]
        finally:
            con.close()
        return str(v)[:10] if v else None
    except Exception:  # noqa: BLE001  (busy or not built yet: the file's own date stands in)
        return date.fromtimestamp(wh.stat().st_mtime).isoformat()


def access_checklist(ws: Path, mode: str | None = None, today: date | None = None) -> dict:
    ws = Path(ws).resolve()
    b = ws.name
    today = today or date.today()
    conn = _yaml(ws / "connections.yaml")
    env = lambda k: _env_has(ws, k)  # noqa: E731  (presence only)
    items: list[dict] = []

    def add(id_, group, title, ok, detail, fix="", optional=False, stale=False, screen=None):
        items.append({"id": id_, "group": group, "title": title, "optional": optional, "detail": detail, "fix": fix, "screen": screen,
                      "status": "ok" if ok and not stale else ("stale" if ok and stale else "missing")})

    # ---- access
    meta = conn.get("meta") or {}
    acct = meta.get("account_id") or ""
    route = meta.get("route") or "api"
    meta_ok = bool(acct) and (route == "mcp" or env("META_ACCESS_TOKEN"))
    add("meta", "Access", "Meta ads", meta_ok,
        (f"{acct} through Claude's Meta connector" if route == "mcp" else f"{acct} with a read-only token") if meta_ok else
        ("No ad account id yet" if not acct else "No read-only token in .env, and the connector route is off"),
        f"put META_ACCESS_TOKEN in clients/{b}/.env, or set meta.route: mcp in connections.yaml", screen="sources")
    store = conn.get("store") or {}
    sroute = store.get("route") or "csv_drop"
    inputs = ws / "inputs"
    files = any((inputs / f).exists() for f in ("order_lines.csv", "store_monthly.csv")) or any((inputs / "drop").glob("*.csv"))
    key_ok = {"shopify_api": env("SHOPIFY_ACCESS_TOKEN"), "woocommerce_api": env("WOO_CONSUMER_KEY") and env("WOO_CONSUMER_SECRET"),
              "custom_api": env("STORE_API_KEY")}.get(sroute)
    mb_ok = env("METABASE_API_KEY") or (env("METABASE_USERNAME") and env("METABASE_PASSWORD"))
    orders_ok = bool(key_ok) or files or (store.get("access") == "metabase" and mb_ok) or store.get("access") == "connector"
    add("orders", "Access", "Store orders", orders_ok,
        {"shopify_api": "Shopify, read-only token", "woocommerce_api": "WooCommerce, read-only key", "custom_api": "Your orders API"}.get(sroute, "An orders export")
        + ("" if orders_ok else ": not in yet"),
        f"add the store's read-only key to clients/{b}/.env, or drop an orders export in clients/{b}/inputs/drop/", screen="sources")
    costs = conn.get("costs") or {}
    waiting = sorted(p.name for p in (inputs / "onboarding").glob("costs_*")) if (inputs / "onboarding").is_dir() else []
    costs_ok = (inputs / "sku_cogs.csv").exists() or (inputs / "category_margins.csv").exists() or \
        (costs.get("route") == "google_sheet" and bool(costs.get("google_sheet_id")))
    add("costs", "Access", "Product costs", costs_ok,
        "Cost per product is in" if costs_ok else (f"A cost sheet arrived: {waiting[-1]}" if waiting else "No cost sheet yet"),
        f"python -m core.pack costs {b} inputs/onboarding/{waiting[-1]} --activate" if waiting and not costs_ok
        else f"python -m core.pack costs {b} costs.csv --activate", screen="costs")
    gads = ((conn.get("ad_channels") or {}).get("google_ads") or {})
    g_ok = bool(gads.get("customer_id")) and (gads.get("route") == "csv" or env("GOOGLE_ADS_DEVELOPER_TOKEN"))
    add("google_ads", "Access", "Google Ads", g_ok,
        f"Customer {gads.get('customer_id')}" + ("" if g_ok else ": the API keys are not in .env yet") if gads.get("customer_id") else "Not set up",
        "see core/connect/ad_channels.py for the four Google Ads keys", optional=True, screen="sources")
    wa = conn.get("web_analytics") or {}
    add("ga4", "Access", "Google Analytics 4", bool(wa.get("property_id")) or (inputs / "ga4" / "traffic_daily.csv").exists(),
        f"Property {wa.get('property_id')}" if wa.get("property_id") else "Not set up", f"python -m core.connect.ga4_ingest {b} --browser-js",
        optional=True, screen="sources")
    add("klaviyo", "Access", "Klaviyo", env("KLAVIYO_PRIVATE_API_KEY"), "Read-only key in .env" if env("KLAVIYO_PRIVATE_API_KEY") else "Not set up",
        f"put KLAVIYO_PRIVATE_API_KEY (read-only) in clients/{b}/.env", optional=True, screen="ret-overview")
    courier = env("SHIPROCKET_EMAIL") or env("DELHIVERY_API_TOKEN") or (inputs / "shipments.csv").exists()
    add("courier", "Access", "Courier", courier, "Shipments can be read" if courier else "Not set up",
        f"save clients/{b}/inputs/shipments.csv, or put the courier's read-only key in .env", optional=True, screen="shipping")

    # ---- data
    newest = _newest_meta_day(ws)
    age = (today - date.fromisoformat(newest)).days if newest else None
    add("warehouse", "Data", "Data is fresh", newest is not None,
        f"Newest Meta day: {newest} ({age} day{'s' if age != 1 else ''} ago)" if newest else "No sync yet",
        f"python -m core.pack sync {b}", stale=bool(age is not None and age > 2), screen="data")
    bb = ws / "brand_brain"
    sourced = [p for p in sorted(bb.glob("[0-9]*.md")) if _sourced(p)] if bb.is_dir() else []
    total_bb = len(list(bb.glob("[0-9]*.md"))) if bb.is_dir() else 0
    add("brand_brain", "Data", "Brand Brain", len(sourced) >= 2 and _sourced(bb / "09_economics.md"),
        f"{len(sourced)} of {total_bb} files have sourced facts" + ("" if _sourced(bb / "09_economics.md") else "; margins missing"),
        f"in Claude Code: /onboard {b}", screen="brandbrain")
    from core.pack import intake as pack_intake  # noqa: PLC0415
    try:
        st = pack_intake.status(ws)
        answered = len(st.get("answered") or [])
        asked = answered + len(st.get("open") or [])
    except Exception:  # noqa: BLE001
        answered, asked = 0, 0
    add("interview", "Data", "Setup answers", bool(asked) and answered >= asked * 0.6,
        f"{answered} of {asked} questions answered" if asked else "Not started", f"python -m core.pack intake {b} next", optional=True, screen="setup")

    # ---- running
    from core.act.mcp_runner import find_claude  # noqa: PLC0415
    add("claude", "Running", "Claude Code", bool(find_claude()), "Found on this computer" if find_claude() else "Not found on this computer",
        "install Claude Code and sign in to your Claude plan (no API key)")
    tick = ws / "outputs" / "alwayson" / "last_tick.json"
    t_age = (time.time() - tick.stat().st_mtime) / 3600 if tick.exists() else None
    add("alwayson", "Running", "Always-on agent", (ws / "alwayson.db").exists(),
        ("Last woke " + (f"{t_age:.0f} hours ago" if t_age is not None and t_age >= 1 else "within the hour") if t_age is not None
         else "Set up, not scheduled yet") if (ws / "alwayson.db").exists() else "Not set up",
        f"python -m core.alwayson init {b}", stale=bool(t_age is not None and t_age > 26), screen="agent")
    from core.console.access import password_info  # noqa: PLC0415
    pw = password_info(ws)["set"]
    add("password", "Running", "Console password", pw, "Set" if pw else "Not set: needed before the web link",
        f"python -m core.console.access password clients/{b}", optional=True, screen="people")
    from core.console.founder_routes import founder_on  # noqa: PLC0415
    if mode == "founder" or (ws / "founder.yaml").exists():
        add("founder", "Running", "Founder money view", founder_on(ws), "On" if founder_on(ws) else "Off: founder.yaml is missing or off",
            f"in Claude Code: /setup (founder questions), or write clients/{b}/founder.yaml", optional=mode != "founder", screen="founder")

    need = [i for i in items if not i["optional"]]
    done = sum(i["status"] == "ok" for i in need)
    nxt = next((i for i in need if i["status"] != "ok"), None) or next((i for i in items if i["status"] != "ok"), None)
    w = _yaml(ws / "workspace.yaml")
    steps = setup_steps(ws)
    return {"brand": b, "name": w.get("name") or b, "items": items, "done": done, "total": len(need),
            "ready": all(i["status"] == "ok" for i in need), "next": nxt, "setup_next": steps.get("next")}
