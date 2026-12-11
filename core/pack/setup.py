"""First-run setup for a fresh pack: who is setting up (one brand, or an agency with many), the first brand, and the
checklist that says what is done and what to do next.

    python -m core.pack setup                       asks a few questions, then makes the brand folder
    python -m core.pack setup --who agency --agency-name "North Media" --brand-name "Lumen Skin" --store shopify --currency INR --account act_123 --yes
    ... --market global_prepaid                      the market sets which losses after the sale count (RTO, chargebacks)
    python -m core.pack add-brand                   an agency adds its next brand (same questions, minus "who are you")
    python -m core.pack next [<brand>]              the setup checklist for a brand: done, next, and the command to run

The console shows the same checklist on its Setup screen (GET /api/setup) and lists an agency's brands in the top bar
(GET /api/brands, POST /api/brands/switch). Nothing here talks to Meta or the store: it only writes files inside
agency/ and clients/<brand>/, and it never writes a key (it makes .env with empty slots for the owner to fill).
"""

from __future__ import annotations

import re
import sys
from argparse import Namespace
from datetime import date
from pathlib import Path

import yaml

from core.pack.agency import Agency, BrandWallError, check_brand_id
from core.pack.contracts import CURRENCIES, STORES

REPO = Path(__file__).resolve().parents[2]
WHO = {"owner": "I run my own brand", "agency": "I run ads for several brands (agency or freelancer)"}
ORDERS = {"key": "a read-only key from my store (Shopify, WooCommerce, or my own site's orders API)",
          "connector": "a connector in my Claude (Shopify, Metabase or another MCP)",
          "metabase": "my Metabase or BI tool (a key, or the browser I am signed in to)",
          "export": "I will drop an orders export"}
ACCOUNT = re.compile(r"^(act_)?\d{5,20}$")
MARKETS = {"india_cod_heavy": "India, most orders cash on delivery",
           "india_prepaid": "India, most orders prepaid (some cash on delivery)",
           "global_prepaid": "US or elsewhere, prepaid by card (chargebacks, little or no COD)"}
ENV_SLOTS = ("# Keys for this brand only. Git ignores this file. Never paste these into chat or code.\n"
             "# Read-only Meta token (ads_read). How to make one: docs/PERMISSIONS.md, section 2.\n"
             "META_ACCESS_TOKEN=\n"
             "# Optional: Shopify Admin API read token (read_orders, read_products), if you are not dropping CSV exports.\n"
             "SHOPIFY_ACCESS_TOKEN=\n"
             "# Optional: WooCommerce REST key with Read permission.\n"
             "WOO_CONSUMER_KEY=\nWOO_CONSUMER_SECRET=\n"
             "# Optional: your own site's orders API, read-only key (store.custom_api in connections.yaml).\n"
             "STORE_API_KEY=\n"
             "# Optional: your Metabase, read-only (an API key, or a read-only user). Option 3 in CONNECT_DATA.md.\n"
             "METABASE_API_KEY=\nMETABASE_USERNAME=\nMETABASE_PASSWORD=\n"
             "# Optional: shipping aggregator read-only credentials (e.g. Shiprocket API user or Delhivery token).\n"
             "SHIPROCKET_EMAIL=\nSHIPROCKET_PASSWORD=\nDELHIVERY_API_TOKEN=\n"
             "# Optional: labels every ad's creative (shot type, hook, offer). A few cents per hundred ads.\n"
             "GEMINI_API_KEY=\n")


def _orders_cmd(ws: Path, b: str) -> str:
    conn = yaml.safe_load((ws / "connections.yaml").read_text(encoding="utf-8")) if (ws / "connections.yaml").exists() else {}
    store = (conn or {}).get("store") or {}
    route, access = store.get("route", "csv_drop"), store.get("access", "export")
    if route == "shopify_api":
        return f"put SHOPIFY_ACCESS_TOKEN (read_orders) in clients/{b}/.env and the shop domain in connections.yaml, then sync"
    if route == "woocommerce_api":
        return f"put WOO_CONSUMER_KEY and WOO_CONSUMER_SECRET (Read) in clients/{b}/.env, then sync"
    if route == "custom_api":
        return (f"put your orders API's read-only key in clients/{b}/.env as STORE_API_KEY and its address under "
                f"store.custom_api.url in connections.yaml, then sync")
    if store.get("metabase") or access == "metabase":
        return (f"add a read-only Metabase user (METABASE_USERNAME, METABASE_PASSWORD) or METABASE_API_KEY to clients/{b}/.env, "
                f"check it with python -m core.connect.metabase clients/{b} --check, then sync")
    if access == "connector":
        return f"add your store's connector in Claude (Settings > Connectors), then in Claude Code: /onboard {b}"
    return f"drop your order export in clients/{b}/inputs/drop/ (docs/DATA_CONTRACT.md)"


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:40].strip("-")
    return s if len(s) >= 2 else ""


def profile_path(repo: Path = REPO) -> Path:
    return repo / "agency" / "profile.yaml"


def load_profile(repo: Path = REPO) -> dict:
    p = profile_path(repo)
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


# ------------------------------------------------------------------ questions

def _ask(q: str, default: str = "", choices: list[str] | None = None, check=None) -> str:
    hint = f" [{default}]" if default else ""
    while True:
        try:
            v = input(f"{q}{hint}: ").strip() or default
        except EOFError:
            v = default
        if choices and v not in choices:
            print("  pick one of: " + ", ".join(choices))
            continue
        err = check(v) if check else None
        if err:
            print("  " + err)
            continue
        return v


def ask_missing(a: Namespace, adding: bool) -> Namespace:
    """Fill whatever the flags left out by asking. With --yes, use the defaults and never ask."""
    interactive = not a.yes and sys.stdin.isatty()
    prof = load_profile()
    if not adding and not a.who:
        if interactive:
            print("\nWho is setting this up?\n  1  " + WHO["owner"] + "\n  2  " + WHO["agency"])
            a.who = {"1": "owner", "2": "agency"}[_ask("Type 1 or 2", "1", ["1", "2"])]
        else:
            a.who = "owner"
    a.who = a.who or prof.get("who") or "owner"
    if a.who == "agency" and not a.agency_name and not prof.get("name"):
        a.agency_name = _ask("Your agency's name", "My agency") if interactive else "My agency"
    if not a.brand_name:
        if not interactive:
            raise SystemExit("refused: give --brand-name (the brand's name, e.g. \"Lumen Skin\")")
        first = "Which brand do you want to set up first?" if a.who == "agency" and not adding else "Brand name"
        a.brand_name = _ask(first, check=lambda v: None if slug(v) else "use at least two letters or digits")
    a.brand_id = a.brand_id or slug(a.brand_name)
    if interactive and not a.store:
        a.store = _ask("Store platform (" + ", ".join(STORES) + ")", "shopify", list(STORES))
    if interactive and not getattr(a, "orders", None):
        print("How can the agent read your orders? (CONNECT_DATA.md, 'Your store', has the steps for each)")
        for k, v in ORDERS.items():
            print(f"  {k:<10} {v}")
        a.orders = _ask("Orders", "key" if a.store in ("shopify", "woocommerce") else "export", list(ORDERS))
    if interactive and not a.currency:
        a.currency = _ask("Currency (" + ", ".join(CURRENCIES) + ")", "INR", list(CURRENCIES))
    if interactive and not getattr(a, "market", None):
        print("Where do you sell? It sets which losses after the sale count: COD orders that come back (India) or chargebacks (US).")
        for k, v in MARKETS.items():
            print(f"  {k:<16} {v}")
        a.market = _ask("Market", "india_prepaid" if (a.currency or "INR") == "INR" else "global_prepaid", list(MARKETS))
    if interactive and getattr(a, "cod", None) is None and getattr(a, "market", None) == "india_prepaid":
        a.cod = _ask("Do you take cash on delivery at all? (yes or no)", "yes", ["yes", "no"])
    if interactive and a.account is None:
        a.account = _ask("Meta ad account id (act_..., in Ads Manager's URL; Enter to add later)", "",
                         check=lambda v: None if not v or ACCOUNT.match(v) else "it looks like act_1234567890")
    a.store, a.currency = a.store or "shopify", a.currency or "INR"
    a.market = getattr(a, "market", None) or ("india_prepaid" if a.currency == "INR" else "global_prepaid")
    a.orders = getattr(a, "orders", None) or ("key" if a.store in ("shopify", "woocommerce") else "export")
    return a


# ------------------------------------------------------------------ the work

def make_brand(a: Namespace, repo: Path = REPO) -> dict:
    """Make clients/<brand>/ the same way `core.pack init` does, then fill in what setup knows."""
    from core.pack.__main__ import cmd_init
    check_brand_id(a.brand_id)
    if a.store not in STORES:
        raise BrandWallError(f"--store must be one of {', '.join(STORES)}")
    if a.currency not in CURRENCIES:
        raise BrandWallError(f"--currency must be one of {', '.join(CURRENCIES)}")
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):   # init's own hints are for the bare command; setup prints the checklist instead
        rc = cmd_init(Namespace(brand=a.brand_id, agent=a.agent, currency=a.currency, store=a.store), repo=repo)
    if rc:
        print(buf.getvalue())
        raise SystemExit(rc)
    ws = repo / "clients" / a.brand_id
    ag = Agency(repo)
    data = ag.load()
    for b in data["brands"]:
        if b["id"] == a.brand_id:
            b["label"] = a.brand_name
    if any(b["id"] == "example-brand" for b in data["brands"]) and a.brand_id != "example-brand":
        data["brands"] = [b for b in data["brands"] if b["id"] != "example-brand"]  # the blank demo makes way for a real brand
    if a.who == "agency":
        data["mode"] = "agency"                        # an agency is an agency even with one brand on the list so far
    ag.save(data)
    ag.switch(a.brand_id)
    wsy = ws / "workspace.yaml"
    w = yaml.safe_load(wsy.read_text(encoding="utf-8")) or {}
    w["name"] = a.brand_name
    if a.website:
        w["website"] = a.website
    wsy.write_text(yaml.safe_dump(w, sort_keys=False, allow_unicode=True), encoding="utf-8")
    conn = ws / "connections.yaml"
    if not conn.exists():
        acct = (a.account or "").strip()
        if acct and not acct.startswith("act_"):
            acct = "act_" + acct
        conn.write_text("# How this brand's data gets in. Keys go in .env in this folder, never here.\n" + yaml.safe_dump({
            "meta": {"route": "api", "account_id": acct},
            "store": {"route": {"shopify": "shopify_api", "woocommerce": "woocommerce_api"}.get(a.store, "csv_drop")
                      if getattr(a, "orders", "export") == "key" else "csv_drop",
                      "platform": a.store, "domain": a.website or "", "access": getattr(a, "orders", "export")},
            "costs": {"route": "csv"},
            "schedule": {"daily_at": "07:00", "lookback_days": 28}}, sort_keys=False), encoding="utf-8")
    env = ws / ".env"
    if not env.exists():
        env.write_text(ENV_SLOTS, encoding="utf-8")
    set_losses(ws, getattr(a, "market", None), getattr(a, "cod", None), a.currency)
    prof = load_profile(repo)
    prof.update({"who": a.who, "set_up": prof.get("set_up") or str(date.today())})
    if a.who == "agency":
        prof["name"] = a.agency_name or prof.get("name") or "My agency"
    profile_path(repo).parent.mkdir(parents=True, exist_ok=True)
    profile_path(repo).write_text("# Who runs this install. Git ignores it.\n" + yaml.safe_dump(prof, sort_keys=False, allow_unicode=True),
                                  encoding="utf-8")
    return {"brand": a.brand_id, "folder": ws}


def create_brand_from_ui(repo: Path, body: dict) -> dict:
    """Create a new isolated brand workspace directly from the console UI.

    Only `brand_name` is required; every data source (Meta, Store, COGS, Shipping, Logo, Economics) is
    optional and modular so any brand can connect whatever sources it has now and add/change more anytime.
    """
    from core.console import sources as src_mod
    repo = Path(repo).resolve()
    body = body if isinstance(body, dict) else {}
    brand_name = str(body.get("brand_name") or "").strip()
    if not brand_name:
        raise ValueError("Give the brand's name (at least 2 letters or digits).")
    brand_id = str(body.get("brand_id") or "").strip().lower() or slug(brand_name)
    check_brand_id(brand_id)
    if (repo / "clients" / brand_id).exists():
        raise ValueError(f"A brand with id {brand_id!r} already exists. Pick another name or brand id.")

    currency = str(body.get("currency") or "INR").strip().upper()
    if currency not in CURRENCIES:
        raise ValueError(f"currency must be one of {', '.join(CURRENCIES)}")
    store_platform = str(body.get("store_platform") or "shopify").strip().lower()
    if store_platform not in STORES:
        store_platform = "other"
    market = str(body.get("market") or ("india_prepaid" if currency == "INR" else "global_prepaid")).strip()
    if market not in MARKETS:
        market = "india_prepaid" if currency == "INR" else "global_prepaid"
    cod = body.get("cod")
    website = str(body.get("website") or "").strip()
    acct = str(body.get("meta_account_id") or "").strip()
    if acct and not ACCOUNT.match(acct):
        raise ValueError("Meta ad account id should look like act_1234567890 (or just the digits).")
    if acct and not acct.startswith("act_"):
        acct = "act_" + acct
    meta_route = str(body.get("meta_route") or "mcp").strip().lower()
    if meta_route not in ("mcp", "api"):
        meta_route = "mcp"

    store_route = str(body.get("store_route") or "csv_drop").strip().lower()
    orders_mode = "key" if store_route in ("shopify_api", "woocommerce_api", "custom_api") else (
        "metabase" if store_route == "metabase" else "export"
    )
    ns = Namespace(
        who="agency",
        agency_name=load_profile(repo).get("name") or "My Brands",
        brand_name=brand_name,
        brand_id=brand_id,
        store=store_platform,
        orders=orders_mode,
        currency=currency,
        account=acct,
        website=website,
        market=market,
        cod=cod,
        agent="d2c-meta-media-buyer",
        yes=True,
    )
    res = make_brand(ns, repo=repo)
    ws = Path(res["folder"])

    # Configure Meta route & account cleanly in connections.yaml
    src_mod.write_section(ws / "connections.yaml", "meta", {"route": meta_route, "account_id": acct})

    # Optional Store configuration
    store_domain = re.sub(r"^https?://", "", str(body.get("store_domain") or "").strip().lower()).split("/")[0]
    store_api_url = str(body.get("store_api_url") or "").strip()
    if store_route in ("shopify_mcp", "mcp"):
        src_mod.write_section(
            ws / "connections.yaml",
            "store",
            {"platform": "shopify", "route": "mcp", "domain": store_domain, "access": "mcp"},
        )
    elif store_route == "shopify_api" and store_domain:
        src_mod.add_source(ws, {"kind": "store", "route": "shopify", "fields": {"domain": store_domain}, "save": True})
    elif store_route == "woocommerce_api" and store_domain:
        src_mod.add_source(ws, {"kind": "store", "route": "woocommerce", "fields": {"domain": store_domain}, "save": True})
    elif store_route == "custom_api" and store_api_url:
        src_mod.add_source(ws, {"kind": "store", "route": "custom", "fields": {"url": store_api_url}, "save": True})
    elif store_route == "metabase" and store_api_url:
        src_mod.add_source(ws, {"kind": "store", "route": "metabase", "fields": {"url": store_api_url}, "save": True})

    # Optional COGS configuration
    costs_route = str(body.get("costs_route") or "").strip().lower()
    cogs_sheet = str(body.get("cogs_sheet") or "").strip()
    if costs_route == "google_sheet" and cogs_sheet:
        src_mod.add_source(ws, {"kind": "costs", "route": "google_sheet", "fields": {"sheet": cogs_sheet}, "save": True})
    elif costs_route == "store":
        src_mod.add_source(ws, {"kind": "costs", "route": "store", "fields": {}, "save": True})

    # Optional Shipping configuration (Shiprocket, Delhivery, ShipStation, AfterShip, Shopify, CSV)
    ship_prov = str(body.get("shipping_provider") or "").strip().lower()
    ship_via = str(body.get("shipping_via") or "api_key").strip().lower()
    if ship_prov in ("shiprocket", "delhivery", "shipstation", "aftership", "shopify"):
        src_mod.add_source(ws, {"kind": "shipping", "route": ship_prov, "fields": {"via": ship_via}, "save": True})
    elif ship_prov in ("csv", "store"):
        src_mod.add_source(ws, {"kind": "shipping", "route": ship_prov, "fields": {}, "save": True})

    # Optional secrets -> clients/<brand>/.env (write-only, never echoed)
    secrets_in = body.get("secrets")
    saved_keys: list[str] = []
    if isinstance(secrets_in, dict) and any(str(v or "").strip() for v in secrets_in.values()):
        env_res = src_mod.save_env(ws, secrets_in)
        saved_keys = env_res.get("saved") or []

    # Optional brand logo upload
    if body.get("logo_b64") and body.get("logo_ext"):
        src_mod.upload_file(ws, {"target": "brand_logo", "filename": f"logo.{body['logo_ext']}", "content_b64": body["logo_b64"]})

    # Optional quick economics starter (so break-even ROAS works even before full COGS CSV arrives)
    avg_margin = body.get("avg_margin_pct")
    if avg_margin not in (None, ""):
        try:
            mpct = float(avg_margin)
            if 5 <= mpct <= 95:
                cm_p = ws / "inputs" / "category_margins.csv"
                cm_p.write_text(f"product_group,gross_margin_pct,basis\nAll Products,{mpct:g},owner estimate during brand setup\n", encoding="utf-8")
                econ = ws / "brand_brain" / "09_economics.md"
                econ.parent.mkdir(parents=True, exist_ok=True)
                be_est = round(100.0 / mpct, 2)
                econ.write_text(
                    f"# Economics — {brand_name}\n\n"
                    f"- [owner] Estimated average gross margin: **{mpct:g}%** (approximate break-even ROAS: **{be_est}×** before shipping/RTO adjustments).\n"
                    f"- [owner] Market / payment profile: `{market}` (`{currency}`).\n"
                    f"- Refine exact SKU costs anytime in **Sources** (Google Sheet / CSV) or **Costs**.\n",
                    encoding="utf-8",
                )
        except (TypeError, ValueError):
            pass

    return {"ok": True, "brand": brand_id, "name": brand_name, "saved_keys": saved_keys}


def set_losses(ws: Path, market: str | None, cod: str | None = None, currency: str = "INR") -> dict:
    """The market's losses after the sale (core/engine/post_purchase.py) into inputs/cost_assumptions.csv, and the
    market into workspace.yaml. A brand that already has switch rows keeps them (setup never overwrites the owner)."""
    import csv
    from core.engine import post_purchase as pp
    from core.engine.workspace import AGENT_DIR
    if not market:
        return {}
    if market not in MARKETS:
        raise ValueError(f"--market must be one of {', '.join(MARKETS)}")
    ws = Path(ws)
    wsy = ws / "workspace.yaml"
    w = (yaml.safe_load(wsy.read_text(encoding="utf-8")) or {}) if wsy.exists() else {}
    if w.get("market") != market:
        w["market"] = market
        wsy.write_text(yaml.safe_dump(w, sort_keys=False, allow_unicode=True), encoding="utf-8")
    p = ws / "inputs" / "cost_assumptions.csv"
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():   # start from the pack's template, then the market decides the losses
        tpl = AGENT_DIR / "templates" / "cost_assumptions.csv"
        p.write_text(tpl.read_text(encoding="utf-8"), encoding="utf-8")
    with open(p, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    have = {r["key"]: r.get("value") for r in rows}
    if pp.has_switches(have):
        return {"kept": True}
    share = None if cod is None else (0.0 if str(cod).lower() in ("no", "n", "0", "false") else None)
    add = pp.rows_for(market, share, have, currency)
    fields = list(rows[0].keys()) if rows else ["key", "value", "unit", "basis"]
    for f_ in ("unit", "basis"):
        if f_ not in fields:
            fields.append(f_)
    with open(p, "w", encoding="utf-8", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        wr.writeheader()
        wr.writerows(rows + add)
    return {"added": [r["key"] for r in add]}


# ------------------------------------------------------------------ the checklist

def _env_has(ws: Path, key: str) -> bool:
    """Is a value set for key in the brand's .env (or the install's root .env)? Reads presence only, never the value out."""
    for f in (ws / ".env", ws.parents[1] / ".env"):
        if f.exists() and re.search(rf"(?m)^[ \t]*{key}[ \t]*=[ \t]*\S+", f.read_text(encoding="utf-8", errors="ignore")):
            return True
    return False


def _has_loss_switches(ws: Path) -> bool:
    from core.engine import post_purchase as pp
    return pp.has_switches(pp.for_brand(ws))


def _sourced(p: Path) -> bool:
    if not p.exists():
        return False
    t = p.read_text(encoding="utf-8", errors="ignore")
    return "[owner]" in t or "[observed]" in t


def checklist(ws: Path) -> dict:
    """Every setup step for one brand: done or not, what it gives you, and the exact next command. Read-only."""
    ws = Path(ws).resolve()
    b = ws.name
    conn = (yaml.safe_load((ws / "connections.yaml").read_text(encoding="utf-8")) or {}) if (ws / "connections.yaml").exists() else {}
    meta = conn.get("meta") or {}
    route = meta.get("route", "api")
    acct = meta.get("account_id") or "act_<your ad account id>"
    inputs = ws / "inputs"
    has_orders = any((inputs / f).exists() for f in ("order_lines.csv", "store_monthly.csv")) or any((inputs / "drop").glob("*.csv"))
    has_costs = (inputs / "sku_cogs.csv").exists() or (inputs / "category_margins.csv").exists()
    meta_files = [p for p in (ws / "meta").glob("*.csv")] if (ws / "meta").exists() else []
    st = lambda done: "done" if done else "todo"
    steps = [
        {"id": "folder", "title": "Brand folder", "gives": "a private home for this brand's data",
         "status": st((ws / "workspace.yaml").exists()), "cmd": "python -m core.pack setup"},
        {"id": "meta_access", "title": "Meta, read-only", "gives": "the agent can read the ad account",
         "status": st(route == "mcp" or _env_has(ws, "META_ACCESS_TOKEN")),
         "cmd": f"put META_ACCESS_TOKEN in clients/{b}/.env (docs/PERMISSIONS.md, section 2)",
         "note": "or use Claude's Meta Ads connector: set meta.route: mcp in connections.yaml"},
        {"id": "meta_history", "title": "Ad history pulled", "gives": "every campaign, ad set and ad, by day",
         "status": st(len(meta_files) > 0), "cmd": f"python -m core.pack pull {b} --account {acct}"},
        {"id": "orders", "title": "Store orders", "gives": "real sales, not just what Meta claims",
         "status": st(has_orders), "cmd": _orders_cmd(ws, b),
         "note": "other ways in: a store key, a Claude connector, your Metabase, or an export (CONNECT_DATA.md, 'Your store')"},
        {"id": "costs", "title": "Product costs", "gives": "profit after ads, not just ROAS",
         "status": st(has_costs), "cmd": f"python -m core.pack costs {b} costs.csv --activate"},
        {"id": "warehouse", "title": "First sync", "gives": "one warehouse every screen reads",
         "status": st((ws / "warehouse.duckdb").exists()), "cmd": f"python -m core.pack sync {b}"},
        {"id": "economics", "title": "Margins and targets", "gives": "the break-even and target ROAS",
         "status": st(_sourced(ws / "brand_brain" / "09_economics.md")),
         "cmd": f"in Claude Code: /onboard {b}  (or fill clients/{b}/brand_brain/09_economics.md)"},
        {"id": "review", "title": "First history review", "gives": "what made money, what wasted it, this week's plan",
         "status": st((ws / "outputs" / "agent" / "brief.md").exists()),
         "cmd": f"python -m core.runtime.run clients/{b} --job history_review --engine subscription --model claude-opus-5-5"},
        {"id": "alwayson", "title": "Always-on agent", "gives": "it syncs every morning and tells you when to act",
         "status": st((ws / "alwayson.db").exists() and (ws / "memory").exists()), "cmd": f"python -m core.alwayson init {b}"},
        {"id": "schedule", "title": "Wakes on its own", "gives": "runs with no terminal open",
         "status": st((ws / "outputs" / "alwayson" / "last_tick.json").exists()),
         "cmd": f"python -m core.alwayson install {b} --every 15  (5, 15, 30 or 60 min; prints one command for you to run)"},
        {"id": "history", "title": "Account history report", "gives": "a PDF of what the ad accounts have done so far, for whoever takes them on",
         "status": st((ws / "outputs" / "account_history" / "report.html").exists()), "optional": True,
         "cmd": f"python -m core.pack history {b}  (built on the first sync with Meta data; console: Meta Ads > Account history)"},
        {"id": "losses", "title": "Losses after the sale", "gives": "RTO, returns or chargebacks counted the way your market has them",
         "status": st(_has_loss_switches(ws)), "optional": True,
         "cmd": f"python -m core.pack losses {b} --market <india_cod_heavy|india_prepaid|global_prepaid>  (or the console, Costs > Per order)"},
        {"id": "shipping", "title": "Shipping data", "gives": "where orders fail, by state, pincode or ZIP, courier and campaign",
         "status": st((inputs / "shipments.csv").exists()), "optional": True,
         "cmd": f"save clients/{b}/inputs/shipments.csv (order_id, status; CONNECT_DATA.md) or add it in the console, Sources > Add a source > Shipping"},
        {"id": "approvals", "title": "Approvals channel", "gives": "yes or no from email, Slack or WhatsApp",
         "status": st((ws / "approvals.yaml").exists()), "optional": True,
         "cmd": f"copy agents/d2c-meta-media-buyer/templates/approvals.example.yaml to clients/{b}/approvals.yaml"},
    ]
    need = [s for s in steps if not s.get("optional")]
    done = sum(s["status"] == "done" for s in need)
    nxt = next((s for s in steps if s["status"] != "done"), None)
    w = (yaml.safe_load((ws / "workspace.yaml").read_text(encoding="utf-8")) or {}) if (ws / "workspace.yaml").exists() else {}
    return {"brand": b, "name": w.get("name") or b, "done": done, "total": len(need), "steps": steps,
            "next": nxt and {"id": nxt["id"], "title": nxt["title"], "cmd": nxt["cmd"]},
            "ready": all(s["status"] == "done" for s in need)}


def brands(ws: Path) -> dict:
    """The agency's brand list for the console's top bar, with the brand being shown."""
    ws = Path(ws).resolve()
    repo = ws.parents[1]
    ag = Agency(repo)
    prof = load_profile(repo)
    from core.console.founder_routes import founder_on
    rows = []
    for b in ag.brands():
        f = ag.clients / b["id"]
        if not f.is_dir():
            continue
        c = checklist(f)
        rows.append({"id": b["id"], "label": b.get("label") or b["id"], "currency": b.get("currency"),
                     "setup": f"{c['done']}/{c['total']}", "ready": c["ready"], "founder_mode": founder_on(f)})
    mode = ag.load().get("mode", "single_brand")
    return {"who": prof.get("who") or ("agency" if mode == "agency" else "owner"), "agency": prof.get("name"),
            "mode": mode, "current": ws.name, "brands": rows}


# ------------------------------------------------------------------ CLI

def print_checklist(c: dict) -> None:
    print(f"\n{c['name']} ({c['brand']}): {c['done']} of {c['total']} setup steps done\n")
    for s in c["steps"]:
        mark = "[x]" if s["status"] == "done" else "[ ]"
        opt = "  (optional)" if s.get("optional") else ""
        print(f"  {mark} {s['title']:<22} {s['gives']}{opt}")
    if c["next"]:
        print(f"\nNext: {c['next']['title']}\n  {c['next']['cmd']}")
    else:
        print("\nAll set. Open the console:  python -m core.console")


def cmd_setup(a, adding: bool = False) -> int:
    ag = Agency()
    if adding and load_profile().get("who") != "agency" and len(ag.ids()) >= 1 and not a.yes:
        print("note: this install was set up for one brand; adding a second makes it an agency install.")
    a = ask_missing(a, adding)
    try:
        r = make_brand(a)
    except (BrandWallError, ValueError) as e:
        print("refused:", e)
        return 1
    c = checklist(r["folder"])
    print_checklist(c)
    others = [b for b in Agency().ids() if b != r["brand"]]
    if others:
        print(f"\nThis install now runs {len(others) + 1} brands. Switch with: python -m core.pack switch <brand>")
    print("\nIn Claude Code, type /setup to be walked through the rest, or open the console: python -m core.console")
    return 0


def cmd_next(a) -> int:
    ag = Agency()
    b = a.brand or ag.active()
    if not b:
        print("no brand yet: run  python -m core.pack setup")
        return 1
    if not (ag.clients / b).is_dir():
        print(f"no folder clients/{b}/: run  python -m core.pack setup")
        return 1
    print_checklist(checklist(ag.clients / b))
    return 0


def add_parsers(sub) -> None:
    for name, adding in (("setup", False), ("add-brand", True)):
        p = sub.add_parser(name)
        if not adding:
            p.add_argument("--who", choices=list(WHO))
        p.add_argument("--agency-name")
        p.add_argument("--brand-name")
        p.add_argument("--brand-id", help="short id, e.g. lumen-skin (made from the name if left out)")
        p.add_argument("--store")
        p.add_argument("--orders", choices=list(ORDERS), help="how the agent reads orders: key, connector, metabase, export")
        p.add_argument("--currency")
        p.add_argument("--account", help="Meta ad account id, act_...")
        p.add_argument("--website")
        p.add_argument("--market", choices=list(MARKETS), help="sets the losses after the sale: COD RTO (India) or chargebacks (US)")
        p.add_argument("--cod", choices=["yes", "no"], help="india_prepaid: does the store take any cash on delivery?")
        p.add_argument("--agent", default="d2c-meta-media-buyer")
        p.add_argument("--yes", action="store_true", help="never ask; use the flags and defaults")
        p.set_defaults(fn=(lambda a, adding=adding: cmd_setup(a if not adding else _with_who(a), adding)))
    p = sub.add_parser("next")
    p.add_argument("brand", nargs="?")
    p.set_defaults(fn=cmd_next)
    p = sub.add_parser("losses", help="set a brand's losses after the sale from its market (keeps switches already set)")
    p.add_argument("brand")
    p.add_argument("--market", choices=list(MARKETS), required=True)
    p.add_argument("--cod", choices=["yes", "no"])
    p.set_defaults(fn=cmd_losses)


def cmd_losses(a) -> int:
    ag = Agency()
    ws = ag.clients / a.brand
    if not ws.is_dir():
        print(f"no folder clients/{a.brand}/: run  python -m core.pack setup")
        return 1
    w = (yaml.safe_load((ws / "workspace.yaml").read_text(encoding="utf-8")) or {}) if (ws / "workspace.yaml").exists() else {}
    r = set_losses(ws, a.market, a.cod, w.get("currency") or "INR")
    from core.engine import post_purchase as pp
    print(("Kept the switches already set. " if r.get("kept") else "") + pp.words(pp.for_brand(ws)))
    return 0


def _with_who(a):
    a.who = "agency" if Agency().ids() else (load_profile().get("who") or "owner")
    return a

