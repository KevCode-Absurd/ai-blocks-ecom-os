"""How one brand's data gets in: clients/<brand>/connections.yaml, plus its own clients/<brand>/.env for keys.

    meta:
      route: mcp            # mcp = the Meta Ads connector in the owner's AI (no token), api = a read-only token
      account_id: act_123
    store:
      route: csv_drop       # csv_drop | shopify_api | woocommerce_api
      mapping: inputs/store_mapping.yaml   # how this store's export maps to standard order lines (csv_drop)
      domain: ""            # shop.myshopify.com or the WooCommerce site (api routes)
      revenue_truth: inputs/store_monthly.csv
      revenue_basis: ""     # what that report counts, in the owner's words (GST, returns, cancellations)
    costs:
      route: csv            # csv | google_sheet | crm_api | store (crm_api, store: the nightly AI run fills inputs/sku_cogs.csv)
      google_sheet_id: ""
    schedule:
      daily_at: "06:00"     # local time of the daily sync
      lookback_days: 28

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
ROUTES = {"meta": {"mcp", "api"}, "store": {"csv_drop", "shopify_api", "woocommerce_api"}, "costs": {"csv", "google_sheet", "crm_api", "store"}}


def load(brand_root: Path) -> dict:
    p = Path(brand_root) / "connections.yaml"
    data = (yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else None) or {}
    out = {k: {**v, **(data.get(k) or {})} for k, v in DEFAULTS.items()}
    for k, allowed in ROUTES.items():
        if out[k]["route"] not in allowed:
            raise ValueError(f"connections.yaml {k}.route must be one of {sorted(allowed)}")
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
