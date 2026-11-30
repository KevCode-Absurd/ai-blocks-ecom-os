"""How one brand's data gets in: clients/<brand>/connections.yaml, plus its own clients/<brand>/.env for keys.

    meta:
      route: mcp            # mcp = the Meta Ads connector in the owner's AI (no token), api = a read-only token
      account_id: act_123
    store:
      route: csv_drop       # csv_drop | shopify_api | woocommerce_api | custom_api | metabase
      mapping: inputs/store_mapping.yaml   # how this store's export maps to standard order lines (csv_drop)
      domain: ""            # shop.myshopify.com or the WooCommerce site (api routes)
      custom_api:           # custom_api: the brand's own orders API (own site, ERP, order hub), read only, GET over HTTPS
        url: https://shop.example.com/api/orders
        key_env: STORE_API_KEY          # the key's slot in .env, sent as "Authorization: Bearer <key>" (key_header, key_prefix)
        list: orders                    # where the list of orders sits in the answer ("" = the answer is the list)
        since_param: updated_after      # optional: only orders changed since the last pull
        page_param: page                # or next: <path to the next page's address>
        fields: {id: id, created: created_at, total: total, status: status, lines: line_items}   # map other names here
      metabase: {...}       # metabase route, or a csv_drop's later days: daily totals from the store's Metabase (metabase.py)
      revenue_truth: inputs/store_monthly.csv
      revenue_basis: ""     # what that report counts, in the owner's words (GST, returns, cancellations)
    costs:
      route: csv            # csv | google_sheet | crm_api | store (crm_api, store: the nightly AI run fills inputs/sku_cogs.csv)
      google_sheet_id: ""
    schedule:
      daily_at: "06:00"     # local time of the daily sync
      lookback_days: 28
    shipping:               # optional: where orders fail after the sale (core/engine/shipping.py)
      route: csv            # csv (inputs/shipments.csv) | aggregator | store (the store's own order addresses)
      provider: ""          # aggregator: shiprocket | delhivery | shipstation | aftership | shopify
      via: export           # aggregator: export (a file you drop) | api_key (slots in .env) | mcp (a Claude connector)
      env: []               # api_key: the .env slot names, never the values
      mcp: ""               # mcp: the connector's name in Claude
    stock:                  # optional: what is on the shelf, so ads stop selling sold-out products (core/engine/stock.py)
      route: csv            # csv (inputs/stock.csv) | csv_url (a shared file, url: https://...) | shopify_api | woocommerce_api | none
      file: inputs/stock.csv
      domain: ""            # api routes: the shop's address (defaults to store.domain)
    ad_channels:            # optional: ad spend outside Meta, read only (core/connect/ad_channels.py)
      google_ads: {route: api, customer_id: "123-456-7890"}   # api (keys in .env) | csv (rows in the channel CSV)
      csv: {file: inputs/channel_spend.csv}                   # TikTok, Snap, affiliates, influencers, any channel
    (Named ad_channels, not channels: `channels` already holds the message channels, email, Slack and WhatsApp.)

Keys are read from the brand's own .env only (never the repo's, never another brand's), so an agency install cannot
send Brand A's token on Brand B's sync.
"""

from __future__ import annotations

from pathlib import Path

import yaml

DEFAULTS = {
    "meta": {"route": "mcp", "account_id": ""},
    "store": {"route": "csv_drop", "mapping": "inputs/store_mapping.yaml", "domain": "",
              "revenue_truth": "inputs/store_monthly.csv", "revenue_basis": ""},
    "costs": {"route": "csv", "google_sheet_id": ""},
    "schedule": {"daily_at": "06:00", "lookback_days": 28},
}
ROUTES = {"meta": {"mcp", "api"}, "store": {"csv_drop", "shopify_api", "woocommerce_api", "custom_api", "metabase"}, "costs": {"csv", "google_sheet", "crm_api", "store"}}
# Optional sections: checked only when the brand has them (never added to a new connections.yaml by default).
OPTIONAL_ROUTES = {"shipping": {"csv", "aggregator", "store"},
                   "stock": {"csv", "csv_url", "shopify_api", "woocommerce_api", "none"}}   # stock: core/engine/stock.py
SHIPPING_PROVIDERS = {"shiprocket": ("SHIPROCKET_EMAIL", "SHIPROCKET_PASSWORD"), "delhivery": ("DELHIVERY_API_TOKEN",),
                      "shipstation": ("SHIPSTATION_API_KEY", "SHIPSTATION_API_SECRET"), "aftership": ("AFTERSHIP_API_KEY",),
                      "shopify": ("SHOPIFY_ACCESS_TOKEN",)}


def load(brand_root: Path) -> dict:
    p = Path(brand_root) / "connections.yaml"
    data = (yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else None) or {}
    out = {k: {**v, **(data.get(k) or {})} for k, v in DEFAULTS.items()}
    for k, allowed in ROUTES.items():
        if out[k]["route"] not in allowed:
            raise ValueError(f"connections.yaml {k}.route must be one of {sorted(allowed)}")
    for k, allowed in OPTIONAL_ROUTES.items():
        if isinstance(data.get(k), dict):
            out[k] = dict(data[k])
            if out[k].get("route", "csv") not in allowed:
                raise ValueError(f"connections.yaml {k}.route must be one of {sorted(allowed)}")
    if isinstance(data.get("ad_channels"), dict):   # optional: ad spend outside Meta (core/connect/ad_channels.py)
        out["ad_channels"] = dict(data["ad_channels"])
    return out


def write_default(brand_root: Path, account_id: str = "", store_route: str = "csv_drop") -> Path:
    p = Path(brand_root) / "connections.yaml"
    if p.exists():
        return p
    data = {k: dict(v) for k, v in DEFAULTS.items()}
    data["meta"]["account_id"] = account_id
    data["store"]["route"] = store_route
    p.write_text("# How this brand's data gets in. Keys go in .env in this folder, never here.\n"
                 + yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return p


def env(brand_root: Path) -> dict[str, str]:
    """The brand's own .env as a dict. Values are never printed."""
    p = Path(brand_root) / ".env"
    out: dict[str, str] = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                v = v.strip().strip('"').strip("'")
                if v:
                    out[k.strip()] = v
    return out
