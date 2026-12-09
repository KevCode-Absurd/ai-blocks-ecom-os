"""Stock and margin-aware ads: stop paying to sell what is sold out, and point spend at products that are on the shelf
and make money.

    from core.engine import stock
    stock.stock(brand_root)            GET /api/stock: cover per product, spend share per ad and ad set, proposals, sets
    stock.pull(brand_root)             POST /api/stock/pull: read the store's stock levels into inputs/stock.csv
    stock.propose(brand_root)          POST /api/stock/propose: save the proposals as tickets (dry run, never sent)
    stock.sets_csv(brand_root)         GET /api/stock/sets.csv: suggested product sets by margin band, for catalogue ads

The source (connections.yaml, optional; no block and no file = the feature is off and the screen says how to add it):
    stock:
      route: csv            # csv | csv_url | shopify_api | woocommerce_api | none
      file: inputs/stock.csv
      url: https://...      # csv_url only: a shared file that refreshes itself (a Google Sheet link or any https CSV),
                            # read again on each nightly sync (pull) into the file above
inputs/stock.csv columns: sku, on_hand, incoming, incoming_date, lead_time_days (only sku and on_hand are needed).
An uploaded or linked file may use any of the usual column names (ALIASES); map_columns() turns it into these.
Shopify (read_inventory + read_products) and WooCommerce (Read) readers land the same file; their HTTP layer is
injectable (transport=), so tests never touch a real store. Keys come from the brand's own .env only.

How each number is made (all from the brand's own data):
    sell rate      units sold (not cancelled, not returned) over the last stock.sell_rate_days days / those days
    days of cover  (on hand + incoming that lands within its lead time) / sell rate
    status         sold_out (nothing on hand), low (< stock.low_cover_days), slow (> stock.slow_cover_days, or stock and
                   no sales at all), else healthy. A SKU the ads sell but the stock file does not list is "not tracked".
    margin         (average selling price - unit cost) / price from inputs/sku_cogs.csv; else the product type's margin
                   from inputs/category_margins.csv. Bands high / mid / low are the brand's own thirds, not fixed cuts.
    which products an ad sells, first that works:
        1 inputs/ad_products.csv  (entity_id, sku or product_type), the owner's own map
        2 orders that came from the ad (utm_content = ad id, else utm_campaign = campaign id), 3 or more lines
        3 the ad's name, then its ad set's, then its campaign's (core/engine/products.py focus_from_name)
        4 otherwise a catalogue / mixed ad: the store's recent sales mix
    spend share    the ad's last stock.spend_days days of spend split over its products by those weights
Proposals are tickets with dry_run true and proposal_only true: they never reach the deployer or Meta.
"""

from __future__ import annotations

import base64
import io
import json
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

import pandas as pd

STATUSES = ("sold_out", "low", "healthy", "slow")
LABEL = {"sold_out": "Sold out", "low": "Running low", "healthy": "Healthy", "slow": "Slow or overstocked",
         "untracked": "Not tracked"}
DEFAULTS = {"low_cover_days": 14, "slow_cover_days": 120, "sell_rate_days": 28, "spend_days": 7, "pause_share": 0.8,
            "cut_share": 0.3}
MAX_STEP_PCT = 20          # rules.md R4: never more than a 20% budget step in one go
MIN_UTM_LINES = 3
COLUMNS = ["sku", "on_hand", "incoming", "incoming_date", "lead_time_days"]
WRITE_COLUMNS = COLUMNS + ["location", "name"]   # a store read keeps one row per SKU and place; read_stock adds them up
LIVE_ROUTES = ("csv_url", "shopify_api", "shopify_mcp", "woocommerce_api")
HISTORY_FILE = "inputs/stock_history.csv"
ALIASES = {"sku": ("sku", "variant_sku", "item_sku", "product_sku", "retailer_id", "code"),
           "on_hand": ("on_hand", "available", "stock", "qty", "quantity", "inventory", "stock_quantity", "inventory_quantity"),
           "incoming": ("incoming", "on_order", "inbound", "po_qty"),
           "incoming_date": ("incoming_date", "eta", "arrival_date", "expected_date"),
           "lead_time_days": ("lead_time_days", "lead_time", "lead_days")}
SHOPIFY_API_VERSION = "2026-10"
Transport = Callable[[str, str, dict, dict | None], object]   # (method, url, headers, json_body) -> parsed JSON

SHOPIFY_QUERY = """
query Stock($cursor: String) {
  productVariants(first: 250, after: $cursor) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id sku inventoryQuantity
      inventoryItem { tracked inventoryLevels(first: 20) { nodes { location { name }
        quantities(names: ["available", "incoming"]) { name quantity } } } }
    }
  }
}"""


# ------------------------------------------------------------------ the source

def knobs(root: Path | None) -> dict:
    from core.engine.tuning import Tuning
    t = Tuning(root)
    return {k: t.get(f"stock.{k}", v) for k, v in DEFAULTS.items()}


def source(root: Path) -> dict:
    """The stock block from connections.yaml, with route none when there is nothing to read."""
    from core.connect import connections
    root = Path(root)
    try:
        blk = dict(connections.load(root).get("stock") or {})
    except (ValueError, OSError):
        blk = {}
    f = str(blk.get("file") or "inputs/stock.csv")
    if not blk:
        live = _store_route(root)
        blk = {"route": live, "auto": True} if live else ({"route": "csv"} if (root / f).exists() else {"route": "none"})
    blk.setdefault("route", "csv")
    blk["file"] = f
    blk["path"] = root / f
    return blk


def _store_route(root: Path) -> str | None:
    """The brand's own store, when it can be read without any setup: a Shopify or WooCommerce key in .env, or a
    Shopify store read through the owner's signed-in Claude Shopify connector."""
    from core.connect import connections
    try:
        conn = connections.load(root)
    except (ValueError, OSError):
        return None
    env = connections.env(root)
    store = conn.get("store") or {}
    domain = str(store.get("domain") or "").strip()
    if not domain:
        return None
    if env.get("SHOPIFY_ACCESS_TOKEN") and ("shopify" in domain.lower() or str(store.get("route")) == "shopify_api"):
        return "shopify_api"
    if env.get("WOO_CONSUMER_KEY") and env.get("WOO_CONSUMER_SECRET"):
        return "woocommerce_api"
    from core.connect import shopify_mcp
    ok, _dom = shopify_mcp.can_pull(root, conn)
    return "shopify_mcp" if ok else None


def _pick(cols, names) -> str | None:
    low = {str(c).lower().strip(): c for c in cols}
    return next((low[n] for n in names if n in low), None)


def read_stock(path: Path) -> pd.DataFrame:
    """inputs/stock.csv (any of the usual column names) as sku, on_hand, incoming, incoming_date, lead_time_days."""
    from core.connect.sku_costs import key
    raw = pd.read_csv(path, dtype=str)
    out = pd.DataFrame(index=raw.index)
    for std, names in ALIASES.items():
        c = _pick(raw.columns, names)
        out[std] = raw[c] if c is not None else None
    if out.sku.isna().all():
        raise ValueError(f"{Path(path).name}: no sku column (columns seen: {list(raw.columns)})")
    if out.on_hand.isna().all():
        raise ValueError(f"{Path(path).name}: no on_hand column (columns seen: {list(raw.columns)})")
    out["sku"] = key(out.sku.fillna(""))
    out = out[out.sku.ne("") & out.sku.ne("NAN")]
    for c in ("on_hand", "incoming", "lead_time_days"):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    out["on_hand"] = out.on_hand.fillna(0)
    out["incoming"] = out.incoming.fillna(0)
    out["incoming_date"] = pd.to_datetime(out.incoming_date, errors="coerce")
    # one row per SKU: several locations add up; the earliest arrival wins
    g = out.groupby("sku", as_index=False).agg(on_hand=("on_hand", "sum"), incoming=("incoming", "sum"),
                                               incoming_date=("incoming_date", "min"), lead_time_days=("lead_time_days", "max"))
    return g


# ------------------------------------------------------------------ store readers (read only)

def _http(method: str, url: str, headers: dict, body: dict | None):
    import httpx
    with httpx.Client(timeout=60) as c:
        r = c.request(method, url, headers=headers, json=body)
        r.raise_for_status()
        return r.json()


def shopify_stock(domain: str, token: str, transport: Transport | None = None) -> list[dict]:
    """Every variant's SKU with available and incoming units (summed over locations)."""
    transport = transport or _http
    url = f"https://{domain}/admin/api/{SHOPIFY_API_VERSION}/graphql.json"
    headers = {"X-Shopify-Access-Token": token, "Content-Type": "application/json"}
    rows, cursor = [], None
    while True:
        data = transport("POST", url, headers, {"query": SHOPIFY_QUERY, "variables": {"cursor": cursor}})
        if data.get("errors"):
            raise RuntimeError(f"Shopify refused the stock query: {data['errors']}")
        page = data["data"]["productVariants"]
        for v in page["nodes"]:
            item = v.get("inventoryItem") or {}
            sku = str(v.get("sku") or "").strip() or (
                str(v.get("id") or "").rsplit("/", 1)[-1] if str(v.get("id") or "").rsplit("/", 1)[-1].isdigit() else "")
            if not sku or item.get("tracked") is False:
                continue
            levels = ((item.get("inventoryLevels") or {}).get("nodes")) or []
            for lv in levels:
                avail = inc = 0.0
                for q in lv.get("quantities") or []:
                    if q.get("name") == "available":
                        avail += float(q.get("quantity") or 0)
                    elif q.get("name") == "incoming":
                        inc += float(q.get("quantity") or 0)
                rows.append({"sku": sku, "on_hand": avail, "incoming": inc, "incoming_date": "", "lead_time_days": "",
                             "location": str(((lv.get("location") or {}).get("name")) or "")})
            if not levels:
                rows.append({"sku": sku, "on_hand": float(v.get("inventoryQuantity") or 0), "incoming": 0.0,
                             "incoming_date": "", "lead_time_days": "", "location": ""})
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    return rows


def woo_stock(site: str, key: str, secret: str, transport: Transport | None = None) -> list[dict]:
    """Every product's (and variation's) SKU with stock_quantity, for products that manage stock."""
    transport = transport or _http
    auth = {"Authorization": "Basic " + base64.b64encode(f"{key}:{secret}".encode()).decode()}   # header, never the URL
    base = f"https://{site.removeprefix('https://').rstrip('/')}/wp-json/wc/v3/products"
    fields = "_fields=id,sku,type,manage_stock,stock_quantity,stock_status"
    rows, page = [], 1

    def add(p: dict):
        if p.get("sku") and (p.get("manage_stock") or p.get("stock_quantity") is not None):
            q = p.get("stock_quantity")
            q = float(q) if q is not None else (0.0 if p.get("stock_status") == "outofstock" else None)
            if q is not None:
                rows.append({"sku": p["sku"], "on_hand": q, "incoming": 0, "incoming_date": "", "lead_time_days": ""})

    while True:
        batch = transport("GET", f"{base}?per_page=100&page={page}&{fields}", auth, None) or []
        for p in batch:
            if p.get("type") == "variable":
                vp = 1
                while True:
                    vs = transport("GET", f"{base}/{p['id']}/variations?per_page=100&page={vp}&{fields}", auth, None) or []
                    for v in vs:
                        add(v)
                    if len(vs) < 100:
                        break
                    vp += 1
            else:
                add(p)
        if len(batch) < 100:
            break
        page += 1
    return rows


# ------------------------------------------------------------------ a stock file from an upload or a shared link

MAX_STOCK_BYTES = 20 * 1024 * 1024
Fetch = Callable[[str], bytes]


def sheet_csv_url(url: str) -> str:
    """An https link to a CSV. A Google Sheet's own link (.../spreadsheets/d/<id>/edit#gid=N) becomes its CSV export."""
    import re
    from urllib.parse import urlparse
    u = str(url or "").strip()
    pu = urlparse(u)
    if pu.scheme != "https" or not pu.hostname or "@" in pu.netloc or len(u) > 2000 or any(c.isspace() for c in u):
        raise ValueError("url: give an https link (a Google Sheet shared as anyone with the link, or a CSV file)")
    host = pu.hostname.lower()
    if host == "localhost" or host.endswith((".local", ".internal")) or re.fullmatch(r"[\d.]+", host) or ":" in host or "." not in host:
        raise ValueError("url: give the file's public web address, not a local or numeric one")
    m = re.match(r"^/spreadsheets/d/([A-Za-z0-9_-]{20,})", pu.path) if host == "docs.google.com" else None
    if m and "/export" not in pu.path and "output=csv" not in pu.query:
        gid = re.search(r"gid=(\d+)", pu.fragment + "&" + pu.query)
        return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv" + (f"&gid={gid.group(1)}" if gid else "")
    return u


def fetch_url(url: str, timeout: int = 30) -> bytes:
    """GET an https file, at most MAX_STOCK_BYTES. Redirects must stay on https."""
    import urllib.request

    class _Https(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not str(newurl).lower().startswith("https://"):
                raise ValueError("the link redirected away from https")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    req = urllib.request.Request(sheet_csv_url(url), headers={"User-Agent": "stock-reader/1.0", "Accept": "text/csv,*/*"})
    with urllib.request.build_opener(_Https).open(req, timeout=timeout) as r:
        data = r.read(MAX_STOCK_BYTES + 1)
    if len(data) > MAX_STOCK_BYTES:
        raise ValueError("the stock file is over 20 MB")
    return data


def table_from_bytes(data: bytes, name: str = "") -> pd.DataFrame:
    """A CSV (comma, semicolon or tab) or an Excel sheet, every cell as text."""
    if not data:
        raise ValueError("the file is empty")
    if name.lower().endswith((".xlsx", ".xlsm", ".xls")) or data[:2] == b"PK":
        try:
            return pd.read_excel(io.BytesIO(data), dtype=str)
        except Exception as e:
            raise ValueError(f"could not read that Excel file: {type(e).__name__}") from None
    text = None
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None or "<html" in text[:500].lower():
        raise ValueError("that is not a CSV file (a web page came back: is the sheet shared as anyone with the link?)")
    head = text.split("\n", 1)[0]
    sep = max((",", ";", "\t"), key=head.count)
    return pd.read_csv(io.StringIO(text), dtype=str, sep=sep)


def map_columns(raw: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Any of the usual column names -> sku, on_hand, incoming, incoming_date, lead_time_days; and which column was used."""
    import re
    raw = raw.rename(columns=lambda c: re.sub(r"[\s.-]+", "_", str(c).strip().lower()))   # "Variant SKU" -> variant_sku
    used = {std: _pick(raw.columns, names) for std, names in ALIASES.items()}
    if used["sku"] is None:
        raise ValueError(f"no SKU column: name one sku (or variant_sku, retailer_id, code). Columns seen: {list(raw.columns)[:12]}")
    if used["on_hand"] is None:
        raise ValueError("no stock column: name one on_hand (or available, stock, qty, quantity, inventory). "
                         f"Columns seen: {list(raw.columns)[:12]}")
    out = pd.DataFrame({std: (raw[c] if c is not None else "") for std, c in used.items()})[COLUMNS]
    out = out[out.sku.fillna("").astype(str).str.strip().ne("")]
    if out.empty:
        raise ValueError("no rows with a SKU")
    return out, {k: (str(v) if v is not None else None) for k, v in used.items()}


def save_stock(root: Path, df: pd.DataFrame, file: str = "inputs/stock.csv") -> str | None:
    """Write the stock file (the old one kept as .bak); returns the backup's name."""
    p = Path(root) / file
    p.parent.mkdir(parents=True, exist_ok=True)
    bak = None
    if p.exists():
        bak = p.with_name(p.name + ".bak")
        shutil.copy2(p, bak)
    tmp = p.with_name(p.name + ".tmp")
    df[[c for c in WRITE_COLUMNS if c in df.columns]].to_csv(tmp, index=False)
    tmp.replace(p)
    read_stock(p)   # it must read back
    return bak.name if bak else None


def pull(root: Path, transport: Transport | None = None, fetch: Fetch | None = None, mcp_run=None) -> dict:
    """Read the store's stock (or the shared stock file) into inputs/stock.csv (the old file is kept as a .bak).
    Read only on the store."""
    from core.connect import connections
    root = Path(root)
    src = source(root)
    route = src["route"]
    if route == "csv_url":
        url = str(src.get("url") or "")
        df, used = map_columns(table_from_bytes((fetch or fetch_url)(url), url.split("?")[0]))
        bak = save_stock(root, df, src["file"])
        log_history(root, df)
        return {"pulled": True, "route": route, "skus": int(df.sku.nunique()), "file": src["file"], "backup": bak,
                "columns": used, "at": datetime.now().isoformat(timespec="seconds")}
    if route in ("none", "csv"):
        return {"pulled": False, "route": route,
                "why": "The stock source is a file you keep; nothing to pull." if route == "csv" else "No stock source yet."}
    env = connections.env(root)
    store = (connections.load(root).get("store") or {})
    domain = str(src.get("domain") or store.get("domain") or "").strip()
    if not domain:
        raise ValueError("stock: set the shop's address (stock.domain or store.domain in connections.yaml)")
    extra: dict = {}
    if route == "shopify_mcp":
        from core.connect import shopify_mcp
        r = (mcp_run or shopify_mcp.pull_stock)(root, domain)
        if not r.get("ok"):
            raise RuntimeError(f"Could not read stock through the Shopify connector: {r.get('error')}")
        rows = r["rows"]
        extra = {"complete": r.get("complete", True), "seconds": r.get("seconds")}
    elif route == "shopify_api":
        tok = env.get("SHOPIFY_ACCESS_TOKEN")
        if not tok:
            raise ValueError("Put SHOPIFY_ACCESS_TOKEN (read_inventory and read_products) in this brand's .env")
        rows = shopify_stock(domain, tok, transport)
    else:
        k, s = env.get("WOO_CONSUMER_KEY"), env.get("WOO_CONSUMER_SECRET")
        if not (k and s):
            raise ValueError("Put WOO_CONSUMER_KEY and WOO_CONSUMER_SECRET (permission Read) in this brand's .env")
        rows = woo_stock(domain, k, s, transport)
    if not rows:
        return {"pulled": False, "route": route, "skus": 0,
                "why": "The store answered but has no tracked stock (no product has 'Track quantity' on), so the stock "
                       "file was left as it was."}
    p = src["path"]
    p.parent.mkdir(parents=True, exist_ok=True)
    bak = None
    if p.exists():
        bak = p.with_name(p.name + ".bak")
        shutil.copy2(p, bak)
    df = pd.DataFrame(rows)
    for c in WRITE_COLUMNS:
        if c not in df.columns:
            df[c] = ""
    cols = COLUMNS + [c for c in ("location", "name") if df[c].astype(str).str.strip().ne("").any()]
    df[cols].to_csv(p, index=False)
    log_history(root, df)
    return {"pulled": True, "route": route, "skus": int(df["sku"].nunique()) if len(df) else 0, "rows": len(rows),
            "file": src["file"], "backup": bak.name if bak else None, "at": datetime.now().isoformat(timespec="seconds"),
            **extra}


def log_history(root: Path, df: pd.DataFrame, day: date | None = None) -> None:
    """inputs/stock_history.csv (date, sku, on_hand): today's count per SKU, replaced if read twice in a day. The
    reorder forecast reads it to leave sold-out days out of the sales rate."""
    if df is None or not len(df):
        return
    d = (day or date.today()).isoformat()
    today = (df.assign(on_hand=pd.to_numeric(df["on_hand"], errors="coerce").fillna(0))
             .groupby("sku", as_index=False)["on_hand"].sum())
    today.insert(0, "date", d)
    p = Path(root) / HISTORY_FILE
    old = None
    if p.is_file():
        try:
            old = pd.read_csv(p, dtype=str)
            old = old[old["date"].astype(str) != d]
        except (ValueError, OSError, KeyError):
            old = None
    out = pd.concat([old, today], ignore_index=True) if old is not None and len(old) else today
    p.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(p, index=False)


# ------------------------------------------------------------------ the Sources screen (core/console/sources.py calls these)

ADD_ROUTES = [
    {"id": "csv", "label": "CSV file", "fields": [{"name": "path", "label": "File in inputs/", "required": False, "hint": "",
                                                  "placeholder": "inputs/stock.csv"}]},
    {"id": "csv_url", "label": "Shared file (link)", "fields": [{"name": "url", "label": "Link to the file", "required": True,
                                                                 "hint": "A Google Sheet shared as anyone with the link, or any https CSV",
                                                                 "placeholder": "https://docs.google.com/spreadsheets/d/..."}]},
    {"id": "shopify_api", "label": "Shopify", "fields": [{"name": "domain", "label": "Shop address", "required": False,
                                                          "hint": "Leave empty to use the store's", "placeholder": "yourshop.myshopify.com"}]},
    {"id": "woocommerce_api", "label": "WooCommerce", "fields": [{"name": "domain", "label": "Shop address", "required": False,
                                                                  "hint": "Leave empty to use the store's", "placeholder": "shop.example.com"}]},
]


def source_info(root: Path, env_names: set[str]) -> dict:
    """What the Sources screen shows for stock: used, route, detail, file, newest day, keys."""
    src = source(Path(root))
    route, f = src["route"], src["path"]
    used = route != "none"
    keys = {"shopify_api": ["SHOPIFY_ACCESS_TOKEN"], "woocommerce_api": ["WOO_CONSUMER_KEY", "WOO_CONSUMER_SECRET"]}.get(route, [])
    detail = {"csv": f"A stock file you keep in {src['file']}",
              "shopify_mcp": f"Shopify stock levels per location, read through your signed-in Claude Shopify connector "
                             f"(read only) each night and from the Stock screens, saved to {src['file']}",
              "csv_url": "A shared stock file (link), read again on each nightly sync into " + src["file"],
              "shopify_api": f"Shopify stock levels (read only), saved to {src['file']} from the Stock screen",
              "woocommerce_api": f"WooCommerce stock levels (read only), saved to {src['file']} from the Stock screen",
              "none": "Not set: optional, so ads stop selling products that are sold out"}[route]
    newest = date.fromtimestamp(f.stat().st_mtime).isoformat() if used and f.exists() else None
    rows = None
    if newest:
        try:
            rows = int(len(read_stock(f)))
        except (ValueError, OSError):
            rows = None
    return {"used": used, "route": {"csv": "file", "csv_url": "link", "shopify_api": "api_key", "shopify_mcp": "connector",
                                    "woocommerce_api": "api_key"}.get(route, "none"),
            "detail": detail, "file": src["file"], "newest": newest, "rows": rows,
            "env": [{"name": k, "set": k in env_names} for k in keys], "signin": bool(keys) and not all(k in env_names for k in keys),
            "notes": (["Only sku and on_hand are needed; incoming, incoming_date and lead_time_days make the cover better."]
                      if used else ["Optional. Add it from Add a source, Stock, or save inputs/stock.csv (template: templates/stock.csv)."])}


def plan_source(root: Path, route: str, fields: dict) -> dict:
    """Sources > Add a source > Stock: what to write in connections.yaml and what the owner must do."""
    import re
    g = {k: str(v).strip() for k, v in (fields or {}).items() if v is not None and str(v).strip()}
    steps, slots, files = [], [], []
    if route == "csv":
        path = g.get("path", "inputs/stock.csv").replace("\\", "/")
        if not path.startswith("inputs/") or ".." in path.split("/") or not path.endswith(".csv") or not re.match(r"^[A-Za-z0-9_./-]+$", path):
            raise ValueError("path: give a file under inputs/ ending in .csv")
        files.append(path)
        steps.append(f"Save {path} with columns sku and on_hand (incoming, incoming_date, lead_time_days help). "
                     "Update it as often as you can; the Stock screen reads the newest file.")
        write = {"stock": {"route": "csv", "file": path}}
    elif route == "csv_url":
        if not g.get("url"):
            raise ValueError("url: the link to the stock file")
        url = sheet_csv_url(g["url"])
        steps.append("The file needs a SKU column and a stock column (any of the usual names). It is read again on each "
                     "nightly sync; press Pull stock now on the Stock screen to read it at once.")
        files.append("inputs/stock.csv")
        write = {"stock": {"route": "csv_url", "url": url, "file": "inputs/stock.csv"}}
    else:
        dom = re.sub(r"^https?://", "", g.get("domain", "").lower()).split("/")[0]
        if dom and not re.match(r"^(?=.{4,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$", dom):
            raise ValueError("domain: the shop's address, for example yourshop.myshopify.com")
        if route == "shopify_api":
            slots.append("SHOPIFY_ACCESS_TOKEN")
            steps.append("Shopify: the app's Admin API token needs read_inventory and read_products (read only).")
        else:
            slots += ["WOO_CONSUMER_KEY", "WOO_CONSUMER_SECRET"]
            steps.append("WooCommerce: Settings > Advanced > REST API > Add key, permission Read.")
        steps.append("Then press Pull stock now on the Stock screen; it saves inputs/stock.csv.")
        files.append("inputs/stock.csv")
        write = {"stock": {"route": route, "file": "inputs/stock.csv", **({"domain": dom} if dom else {})}}
    return {"connector": None, "slots": slots, "files": files, "steps": steps, "write": write, "missing": []}


# ------------------------------------------------------------------ the brand's data

def _ro(root: Path):
    p = Path(root) / "warehouse.duckdb"
    if not p.exists():
        return None
    from core.memory.read_scope import ro
    return ro(p)


def _q(con, sql: str, args=None) -> pd.DataFrame | None:
    try:
        return con.execute(sql, args or []).df()
    except Exception:
        return None


LINE_COLS = ["order_date", "sku", "product_name", "product_group", "product_type", "quantity", "price", "returned",
             "status", "utm_campaign", "utm_content"]
LINE_CHUNK = 200_000   # order lines read at a time, so a large store never holds its raw text all at once
TEXT_COLS = ("order_date", "sku", "product_name", "product_group", "product_type", "status", "utm_campaign",
             "utm_content", "metal", "material")


def _shared(s: pd.Series) -> pd.Series:
    """The same text column with one string object per distinct value (a big store repeats a few hundred names over
    a million lines)."""
    codes, uniq = pd.factorize(s)
    return pd.Series(pd.api.extensions.take(uniq, codes, allow_fill=True), index=s.index, dtype=s.dtype)


def _slim(df: pd.DataFrame) -> pd.DataFrame:
    """One chunk of raw lines: text shared, cancelled lines dropped (the same test load_lines makes)."""
    for c in TEXT_COLS:
        if c in df and pd.api.types.is_string_dtype(df[c].dtype):
            df[c] = _shared(df[c])
    if "status" in df:
        df = df[~df.status.fillna("").astype(str).str.lower().str.contains("cancel|refund|fail", regex=True, na=False)]
    return df


def _line_chunks(root: Path, con):
    """(chunks, raw row count) of the order line columns load_lines uses, from the warehouse, else the CSV."""
    from core.engine.products import LEGACY
    want = {*LINE_COLS, *LEGACY}

    def pick(have: list[str]) -> list[str]:
        return [c for c in have if c in want or (c == "order_ts" and "order_date" not in have)]
    if con is not None:
        try:
            have = [r[0] for r in con.execute("DESCRIBE main.orders_enriched").fetchall()]
            cols = pick(have)
            res = con.execute("SELECT " + ", ".join(f'"{c}"' for c in cols) + " FROM main.orders_enriched")
            out, n = [], 0
            while True:
                ch = res.fetch_df_chunk(LINE_CHUNK // 2048)
                if ch.empty:
                    break
                n += len(ch)
                out.append(_slim(ch))
            return out, n
        except Exception:
            pass
    p = Path(root) / "inputs" / "order_lines.csv"
    if not p.exists():
        return [], 0
    head = list(pd.read_csv(p, dtype=str, nrows=0).columns)
    out, n = [], 0
    for ch in pd.read_csv(p, dtype=str, usecols=pick(head), chunksize=LINE_CHUNK):
        n += len(ch)
        out.append(_slim(ch))
    return out, n


def load_lines(root: Path, con) -> pd.DataFrame:
    """Order lines: order_date, sku (keyed), product_name, product_group, product_type, quantity, price, returned,
    status, utm_campaign, utm_content. Only these columns are read, in chunks, with repeated text shared."""
    from core.connect.sku_costs import key
    from core.engine.products import normalize
    chunks, n = _line_chunks(root, con)
    if not n:
        return pd.DataFrame(columns=LINE_COLS)
    df = pd.concat(chunks, ignore_index=True) if len(chunks) > 1 else chunks[0]
    del chunks
    df = normalize(df)
    if "order_date" not in df:
        df["order_date"] = pd.to_datetime(df.order_ts, errors="coerce", utc=True).dt.tz_localize(None)
    df["order_date"] = pd.to_datetime(df.order_date, errors="coerce").dt.normalize()
    for c in ("product_name", "product_group", "product_type", "status", "utm_campaign", "utm_content"):
        if c not in df:
            df[c] = ""
        df[c] = df[c].fillna("").astype(str)
    codes, uniq = pd.factorize(df.sku.fillna(""))   # key each distinct SKU once
    df["sku"] = pd.Series(key(pd.Series(uniq)).array.take(codes, allow_fill=True), index=df.index)
    df["quantity"] = pd.to_numeric(df.quantity, errors="coerce").fillna(1)
    df["price"] = pd.to_numeric(df.price, errors="coerce").fillna(0)
    df["returned"] = df.get("returned", False)
    if df.returned.dtype != bool:   # plain True/False already passes the text test unchanged
        df["returned"] = df.returned.astype(str).str.lower().isin(["true", "1", "yes"])
    return df.loc[df.sku.ne(""), [c for c in LINE_COLS if c in df]]


def unit_costs(root: Path, today: date) -> dict[str, float]:
    """Latest unit cost per SKU on or before today, from inputs/sku_cogs.csv."""
    from core.connect.sku_costs import key
    p = Path(root) / "inputs" / "sku_cogs.csv"
    if not p.exists():
        return {}
    c = pd.read_csv(p, dtype=str)
    if "sku" not in c or "unit_cogs" not in c:
        return {}
    c["sku"] = key(c.sku)
    c["unit_cogs"] = pd.to_numeric(c.unit_cogs, errors="coerce")
    c["vf"] = pd.to_datetime(c.get("valid_from"), errors="coerce").fillna(pd.Timestamp("2000-01-01"))
    c = c[c.vf <= pd.Timestamp(today)].dropna(subset=["unit_cogs"]).sort_values("vf")
    return dict(zip(c.sku, c.unit_cogs.astype(float)))


def type_margins(root: Path) -> dict[tuple[str, str], float]:
    from core.engine.products import normalize
    p = Path(root) / "inputs" / "category_margins.csv"
    if not p.exists():
        return {}
    m = normalize(pd.read_csv(p, dtype=str))
    m["gross_margin_pct"] = pd.to_numeric(m.gross_margin_pct, errors="coerce")
    return {(str(g), str(t)): float(v) / 100 for g, t, v in zip(m.product_group, m.product_type, m.gross_margin_pct) if pd.notna(v)}


def _type_margin(tm: dict, group: str, ptype: str) -> float | None:
    for k in ((group, ptype), ("*", ptype), (group, "*")):
        if k in tm:
            return tm[k]
    return None


# ------------------------------------------------------------------ cover, status, margin

def sell_rates(lines: pd.DataFrame, today: date, days: int) -> pd.DataFrame:
    """Per SKU: units and revenue in the window, daily rate, average price, its product and the last day it sold."""
    t = pd.Timestamp(today)
    win = lines[(lines.order_date >= t - pd.Timedelta(days=days)) & (lines.order_date < t) & ~lines.returned]
    info = lines.sort_values("order_date").groupby("sku").agg(product_name=("product_name", "last"),
                                                              product_group=("product_group", "last"),
                                                              product_type=("product_type", "last"),
                                                              last_sold=("order_date", "max"),
                                                              all_units=("quantity", "sum"), all_value=("price", "sum"))
    w = win.groupby("sku").agg(units=("quantity", "sum"), revenue=("price", "sum"))
    out = info.join(w).fillna({"units": 0.0, "revenue": 0.0})
    out["rate_per_day"] = out.units / days
    out["avg_price"] = (out.all_value / out.all_units.where(out.all_units > 0)).round(2)
    return out.drop(columns=["all_units", "all_value"])


def cover(stock_df: pd.DataFrame, rates: pd.DataFrame, today: date, k: dict, costs: dict | None = None,
          tmarg: dict | None = None) -> pd.DataFrame:
    """One row per SKU in the stock file or sold recently: cover, status, margin and band."""
    costs, tmarg = costs or {}, tmarg or {}
    t = pd.Timestamp(today)
    s = stock_df.set_index("sku")
    df = s.join(rates, how="outer")
    df["tracked"] = df.index.isin(s.index)
    for c in ("on_hand", "incoming"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["units"] = df.units.fillna(0)
    df["revenue"] = df.revenue.fillna(0)
    df["rate_per_day"] = df.rate_per_day.fillna(0)
    lead = pd.to_numeric(df.lead_time_days, errors="coerce")
    # when incoming stock lands: its date, else today + its lead time, else unknown (shown, not counted).
    # It counts toward cover only when it lands within the low-cover line: stock that comes later cannot stop a stock-out.
    eta = pd.to_datetime(df.incoming_date, errors="coerce")
    eta = eta.where(eta.notna(), t + pd.to_timedelta(lead, unit="D"))
    lands = (df.incoming.fillna(0) > 0) & eta.notna() & (eta <= t + pd.Timedelta(days=float(k["low_cover_days"])))
    df["incoming_date"] = eta
    df["incoming_counted"] = df.incoming.where(lands, 0).fillna(0)
    avail = df.on_hand.fillna(0) + df.incoming_counted
    df["cover_days"] = (avail / df.rate_per_day.where(df.rate_per_day > 0)).round(1)

    def st(r) -> str:
        if not r.tracked:
            return "untracked"
        if (r.on_hand or 0) <= 0:
            return "sold_out"
        if r.rate_per_day <= 0:
            return "slow"
        if r.cover_days < k["low_cover_days"]:
            return "low"
        if r.cover_days > k["slow_cover_days"]:
            return "slow"
        return "healthy"

    df["status"] = [st(r) for r in df.itertuples()]
    df["back_on"] = [str(e.date()) if (r == "sold_out" and pd.notna(e) and inc > 0) else None
                     for r, e, inc in zip(df.status, eta, df.incoming.fillna(0))]
    df["unit_cost"] = [costs.get(x) for x in df.index]
    mg = []
    for r in df.itertuples():
        m = None
        if pd.notna(r.unit_cost) and pd.notna(r.avg_price) and r.avg_price > 0:
            m, how = 1 - r.unit_cost / r.avg_price, "sku"
        else:
            tm = _type_margin(tmarg, str(r.product_group), str(r.product_type))
            m, how = (tm, "type") if tm is not None else (None, None)
        mg.append((None if m is None else round(m, 4), how))
    df["margin"] = [m for m, _ in mg]
    df["margin_from"] = [h for _, h in mg]
    known = df.margin.dropna()
    lo, hi = (known.quantile(1 / 3), known.quantile(2 / 3)) if len(known) >= 3 else (None, None)
    df["band"] = [None if pd.isna(m) else ("mid" if lo is None else "high" if m >= hi else "low" if m < lo else "mid")
                  for m in df.margin]
    df["breakeven_roas"] = [round(1 / m, 2) if m and m > 0 else None for m in df.margin]
    df["stock_value"] = (df.on_hand.fillna(0).clip(lower=0) * pd.to_numeric(df.unit_cost, errors="coerce")).round(0)
    df.index.name = "sku"
    return df.reset_index()


# ------------------------------------------------------------------ ads -> products

def load_ads(con, today: date, days: int) -> pd.DataFrame:
    """Ad-level spend over the window with ad, ad set and campaign names and the ads' status."""
    if con is None:
        return pd.DataFrame(columns=["ad_id", "ad_name", "adset_id", "adset_name", "campaign_id", "campaign_name", "spend",
                                     "purchase_value", "status"])
    frm, to = str(today - timedelta(days=days)), str(today - timedelta(days=1))
    m = _q(con, """SELECT entity_id ad_id, any_value(entity_name) ad_name, any_value(adset_id) adset_id,
                          any_value(campaign_id) campaign_id, CAST(sum(spend) AS DOUBLE) spend,
                          CAST(sum(purchase_value) AS DOUBLE) purchase_value
                   FROM main.meta_daily_insights WHERE level = 'ad' AND date BETWEEN ? AND ? GROUP BY entity_id""", [frm, to])
    if m is None or m.empty:
        return pd.DataFrame(columns=["ad_id", "ad_name", "adset_id", "adset_name", "campaign_id", "campaign_name", "spend",
                                     "purchase_value", "status"])
    m = m[m.spend > 0]
    names = _q(con, "SELECT ad_id, ad_name, adset_id, adset_name, campaign_id, campaign_name, effective_status status FROM raw.meta_ads")
    for c in ("ad_id", "adset_id", "campaign_id"):
        m[c] = m[c].astype(str)
    if names is not None and not names.empty:
        names = names.astype({"ad_id": str}).drop_duplicates("ad_id")
        m = m.merge(names[["ad_id", "adset_name", "campaign_name", "status"]], on="ad_id", how="left")
        m["ad_name"] = m.ad_name.fillna(m.ad_id)
    else:
        m["adset_name"], m["campaign_name"], m["status"] = "", "", ""
    for c in ("adset_name", "campaign_name", "status", "ad_name"):
        m[c] = m[c].fillna("").astype(str)
    return m


def own_map(root: Path) -> pd.DataFrame | None:
    p = Path(root) / "inputs" / "ad_products.csv"
    if not p.exists():
        return None
    from core.connect.sku_costs import key
    m = pd.read_csv(p, dtype=str).fillna("")
    if "entity_id" not in m:
        return None
    m["entity_id"] = m.entity_id.astype(str).str.strip()
    m["sku"] = key(m["sku"]) if "sku" in m else ""
    if "product_type" not in m:
        m["product_type"] = ""
    return m


def ad_weights(ads: pd.DataFrame, lines: pd.DataFrame, rates: pd.DataFrame, ms, mapping: pd.DataFrame | None,
               today: date) -> dict[str, tuple[dict[str, float], str]]:
    """ad_id -> ({sku: weight summing to 1}, how it was found)."""
    from core.engine.products import focus_from_name
    t = pd.Timestamp(today)
    recent = lines[(lines.order_date >= t - pd.Timedelta(days=90)) & (lines.order_date < t)]
    mix = recent.groupby("sku").price.sum()
    if mix.sum() <= 0:
        mix = rates.revenue if len(rates) else pd.Series(dtype=float)
    by_type = recent.groupby(["product_group", "product_type", "sku"]).price.sum()
    by_content = recent[recent.utm_content.ne("")].groupby(["utm_content", "sku"]).price.sum()
    by_camp = recent[recent.utm_campaign.ne("")].groupby(["utm_campaign", "sku"]).price.sum()
    n_content = recent[recent.utm_content.ne("")].groupby("utm_content").size()
    n_camp = recent[recent.utm_campaign.ne("")].groupby("utm_campaign").size()
    all_types = rates.reset_index()[["sku", "product_group", "product_type"]] if len(rates) else pd.DataFrame(columns=["sku", "product_group", "product_type"])

    def norm(s: pd.Series) -> dict[str, float]:
        s = s[s > 0]
        return {} if s.sum() <= 0 else (s / s.sum()).to_dict()

    def of_type(g: str, ptype: str) -> dict[str, float]:
        sel = by_type[[(gg == g or g == "*") and tt == ptype for gg, tt, _ in by_type.index]] if len(by_type) else by_type
        w = norm(sel.groupby(level=2).sum()) if len(sel) else {}
        if not w:   # the type sold nothing lately: share evenly over its known SKUs
            skus = all_types[(all_types.product_type == ptype) & ((all_types.product_group == g) | (g == "*"))].sku
            w = {s: 1 / len(skus) for s in skus} if len(skus) else {}
        return w

    out = {}
    for a in ads.itertuples():
        w, how = {}, ""
        if mapping is not None:
            rows = mapping[mapping.entity_id.isin([a.ad_id, a.adset_id, a.campaign_id])]
            skus = [s for s in rows.sku if s]
            types = [x for x in rows.product_type if x]
            if skus:
                w, how = {s: 1 / len(skus) for s in skus}, "your map"
            elif types:
                parts = [of_type("*", x) for x in types]
                w = {}
                for p in parts:
                    for s, v in p.items():
                        w[s] = w.get(s, 0) + v / len(parts)
                how = "your map: " + ", ".join(types)
        if not w and n_content.get(a.ad_id, 0) >= MIN_UTM_LINES:
            w, how = norm(by_content.loc[a.ad_id]), "orders from this ad"
        if not w and n_camp.get(a.campaign_id, 0) >= MIN_UTM_LINES:
            w, how = norm(by_camp.loc[a.campaign_id]), "orders from its campaign"
        if not w:
            for name, where in ((a.ad_name, "ad"), (a.adset_name, "ad set"), (a.campaign_name, "campaign")):
                f = focus_from_name(name, ms) if name else None
                if f:
                    w = of_type(*f)
                    if w:
                        how = f"{where} name: {f[1]}"
                        break
        if not w:
            w, how = norm(mix), "catalogue or mixed: your sales mix"
        out[a.ad_id] = (w, how)
    return out


def exposure(ads: pd.DataFrame, weights: dict, cov: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per ad and per ad set: spend and the share of it going to each stock status."""
    st = dict(zip(cov.sku, cov.status))
    band = dict(zip(cov.sku, cov.band))
    marg = dict(zip(cov.sku, cov.margin))
    no_incoming = {s for s, inc in zip(cov.sku, cov.incoming_counted.fillna(0)) if not inc}
    rows = []
    for a in ads.itertuples():
        w, how = weights.get(a.ad_id, ({}, ""))
        sh = {k: 0.0 for k in (*STATUSES, "untracked")}
        mw = mws = 0.0
        low_dry = 0.0
        top = sorted(w.items(), key=lambda x: -x[1])
        for s, v in w.items():
            k = st.get(s, "untracked")
            sh[k] += v
            if k == "low" and s in no_incoming:
                low_dry += v
            if marg.get(s) is not None and pd.notna(marg.get(s)):
                mw += v * marg[s]
                mws += v
        rows.append({"ad_id": a.ad_id, "ad_name": a.ad_name, "adset_id": a.adset_id, "adset_name": a.adset_name,
                     "campaign_id": a.campaign_id, "campaign_name": a.campaign_name, "status": a.status,
                     "spend": float(a.spend), "purchase_value": float(a.purchase_value or 0), "how": how,
                     "products": len(w), "top": [{"sku": s, "share": round(v, 3), "status": st.get(s, "untracked"),
                                                  "band": band.get(s)} for s, v in top[:5]],
                     **{f"share_{k}": round(v, 4) for k, v in sh.items()}, "share_low_dry": round(low_dry, 4),
                     "margin": round(mw / mws, 4) if mws else None})
    ad = pd.DataFrame(rows)
    if ad.empty:
        return ad, ad
    shares = [c for c in ad.columns if c.startswith("share_")]
    for c in shares:
        ad[f"sp_{c}"] = ad[c] * ad.spend
    ad["sp_margin"] = ad.margin.fillna(0) * ad.spend
    ad["sp_margin_w"] = ad.margin.notna() * ad.spend
    g = ad.groupby("adset_id").agg(adset_name=("adset_name", "first"), campaign_id=("campaign_id", "first"),
                                   campaign_name=("campaign_name", "first"), spend=("spend", "sum"),
                                   purchase_value=("purchase_value", "sum"), ads=("ad_id", "count"),
                                   **{f"sp_{c}": (f"sp_{c}", "sum") for c in shares},
                                   sp_margin=("sp_margin", "sum"), sp_margin_w=("sp_margin_w", "sum"))
    for c in shares:
        g[c] = (g[f"sp_{c}"] / g.spend.where(g.spend > 0)).round(4)
    g["margin"] = (g.sp_margin / g.sp_margin_w.where(g.sp_margin_w > 0)).round(4)
    g = g.drop(columns=[c for c in g.columns if c.startswith("sp_")]).reset_index()
    ad = ad.drop(columns=[c for c in ad.columns if c.startswith("sp_")])
    return ad.sort_values("spend", ascending=False), g.sort_values("spend", ascending=False)


# ------------------------------------------------------------------ proposals and product sets

def _adset_budgets(con) -> dict[str, float]:
    if con is None:
        return {}
    b = _q(con, "SELECT adset_id, try_cast(daily_budget AS DOUBLE) b FROM raw.meta_adsets")
    return {} if b is None else {str(i): float(v) for i, v in zip(b.adset_id, b.b) if pd.notna(v) and v}


def proposals(ad: pd.DataFrame, sets: pd.DataFrame, cov: pd.DataFrame, k: dict, today: date, days: int,
              breakeven: float | None = None, budgets: dict | None = None, sym: str = "₹") -> list[dict]:
    """Tickets, all proposals (dry run): pause sold-out ads, cut ad sets selling what is running out, move that money to
    in-stock, healthy-margin ad sets, push slow stock at break-even. sym: the brand's currency symbol."""
    budgets = budgets or {}
    out: list[dict] = []
    base = {"rule": "stock_aware", "proposal_only": True, "dry_run": True, "override_allowed": True, "confidence": "medium"}
    paused_ads: set[str] = set()
    if ad.empty:
        return out
    for r in ad.itertuples():
        if r.share_sold_out >= k["pause_share"] and str(r.status).upper() in ("ACTIVE", "", "NAN"):
            paused_ads.add(r.ad_id)
            out.append({**base, "level": "ad", "entity_id": r.ad_id, "entity_name": r.ad_name, "action": "pause",
                        "why": f"{r.share_sold_out:.0%} of this ad's spend sells products that are sold out "
                               f"({r.how}). It spent {sym}{r.spend:,.0f} in {days} days on things nobody can buy.",
                        "evidence": {"spend": round(r.spend), "window_days": days, "share_sold_out": r.share_sold_out,
                                     "how_products_found": r.how, "top_products": r.top},
                        "spend_at_stake_per_day": round(r.spend * r.share_sold_out / days),
                        "rollback_trigger": "Turn it back on when the products are back in stock (the Stock screen shows the date).",
                        "undo_text": "Turn the ad back on."})
    freed = 0.0
    for r in sets.itertuples():
        left = ad[(ad.adset_id == r.adset_id) & ~ad.ad_id.isin(paused_ads)]
        if left.empty:
            continue
        left_spend = left.spend.sum()
        risk = float(((left.share_sold_out + left.share_low_dry) * left.spend).sum() / left_spend) if left_spend else 0
        if risk < k["cut_share"]:
            continue
        cut = min(MAX_STEP_PCT, max(5, round(risk * 100 / 5) * 5))
        now = budgets.get(str(r.adset_id))
        per_day = (now if now else left_spend / days)
        freed += per_day * cut / 100
        out.append({**base, "level": "adset", "entity_id": r.adset_id, "entity_name": r.adset_name, "action": "reduce",
                    "cut_pct": -cut, "current_daily_budget": round(now) if now else None,
                    "proposed_daily_budget": round(now * (1 - cut / 100)) if now else None,
                    "why": f"{risk:.0%} of what is left in this ad set sells products that are sold out or will run out "
                           f"before new stock lands. Cut its budget {cut}% (never more than {MAX_STEP_PCT}% in one step).",
                    "evidence": {"spend": round(left_spend), "window_days": days, "share_at_risk": round(risk, 3),
                                 "share_sold_out": r.share_sold_out, "share_low": r.share_low},
                    "rollback_trigger": "Put the budget back when the products' cover is above the low line again.",
                    "undo_text": "Set the budget back to what it was."})
    if freed > 0:
        roas = (sets.purchase_value / sets.spend.where(sets.spend > 0))
        good = sets[(sets.share_healthy + sets.share_slow >= 0.7) & (sets.share_sold_out < 0.1)
                    & (roas >= (breakeven or 0))].copy()
        med = cov.margin.dropna().median() if cov.margin.notna().any() else None
        if med is not None:
            good = good[good.margin.isna() | (good.margin >= med)]
        good = good.head(3)
        if len(good):
            per = freed / len(good)
            for r in good.itertuples():
                now = budgets.get(str(r.adset_id)) or r.spend / days
                pct = min(MAX_STEP_PCT, round(100 * per / now)) if now else MAX_STEP_PCT
                out.append({**base, "level": "adset", "entity_id": r.adset_id, "entity_name": r.adset_name,
                            "action": "reallocate_in", "cut_pct": pct,
                            "current_daily_budget": round(budgets[str(r.adset_id)]) if budgets.get(str(r.adset_id)) else None,
                            "proposed_daily_budget": round(budgets[str(r.adset_id)] * (1 + pct / 100)) if budgets.get(str(r.adset_id)) else None,
                            "why": f"Move part of the {sym}{freed:,.0f} a day freed above here: "
                                   f"{r.share_healthy + r.share_slow:.0%} of this ad set's spend sells products in stock"
                                   + (f", at a {r.margin:.0%} margin" if pd.notna(r.margin) else "")
                                   + (f", ROAS {r.purchase_value / r.spend:.2f} over {days} days" if r.spend else "") + ".",
                            "evidence": {"spend": round(r.spend), "window_days": days, "share_in_stock": round(r.share_healthy + r.share_slow, 3),
                                         "margin": r.margin, "breakeven_roas": breakeven},
                            "rollback_trigger": "7-day ROAS under break-even: set the budget back.",
                            "undo_text": "Set the budget back to what it was."})
    slow = cov[(cov.status == "slow") & (cov.on_hand.fillna(0) > 0)].sort_values("stock_value", ascending=False, na_position="last")
    if len(slow):
        top = slow.head(25)
        val = float(slow.stock_value.fillna(0).sum())
        bes = top.breakeven_roas.dropna()
        out.append({**base, "level": "account", "entity_id": "slow_stock", "entity_name": "Slow stock product set",
                    "action": "slow_stock_push",
                    "why": f"{len(slow)} products have more than {k['slow_cover_days']} days of cover"
                           + (f" ({sym}{val:,.0f} at cost)" if val else "")
                           + ". Put them in one catalogue product set and run it with a ROAS goal at their break-even"
                           + (f" (about {bes.median():.2f})" if len(bes) else "")
                           + ": every sale clears stock without losing money on the ad.",
                    "evidence": {"skus": top.sku.tolist(), "stock_value_at_cost": round(val), "breakeven_roas_median":
                                 round(float(bes.median()), 2) if len(bes) else None},
                    "rollback_trigger": "ROAS under break-even for 7 days, or the products' cover drops below the slow line.",
                    "undo_text": "Turn the product set's ads off."})
    for i, t in enumerate(out, start=1):
        t["ticket_id"] = f"T-{today}-K{i:02d}"
    return out


def product_sets(cov: pd.DataFrame) -> list[dict]:
    """In-stock products by margin band (the brand's own thirds), and the slow stock, as catalogue product sets."""
    live = cov[cov.tracked & cov.status.isin(["healthy", "low", "slow"])]
    out = []
    for band, name in (("high", "High margin, in stock"), ("mid", "Mid margin, in stock"), ("low", "Low margin, in stock")):
        x = live[live.band == band]
        if len(x):
            out.append({"id": band, "name": name, "skus": x.sku.tolist(), "count": int(len(x)),
                        "margin_from": round(float(x.margin.min()), 4), "margin_to": round(float(x.margin.max()), 4),
                        "note": "Exclude it from scaling while cover is low." if (x.status == "low").any() else ""})
    s = live[live.status == "slow"]
    if len(s):
        out.append({"id": "slow", "name": "Slow stock, push at break-even", "skus": s.sku.tolist(), "count": int(len(s)),
                    "margin_from": round(float(s.margin.min()), 4) if s.margin.notna().any() else None,
                    "margin_to": round(float(s.margin.max()), 4) if s.margin.notna().any() else None, "note": ""})
    return out


def sets_frame(cov: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for st in product_sets(cov):
        for s in st["skus"]:
            r = cov[cov.sku == s].iloc[0]
            rows.append({"product_set": st["name"], "retailer_id": s, "product_name": r.product_name, "product_type": r.product_type,
                         "margin_pct": None if pd.isna(r.margin) else round(100 * r.margin, 1), "margin_band": r.band,
                         "stock_status": LABEL[r.status], "days_of_cover": r.cover_days, "on_hand": r.on_hand})
    return pd.DataFrame(rows, columns=["product_set", "retailer_id", "product_name", "product_type", "margin_pct",
                                       "margin_band", "stock_status", "days_of_cover", "on_hand"])


# ------------------------------------------------------------------ the screen

def _empty(src: dict, why: str = "") -> dict:
    return {"configured": False, "route": src["route"], "file": src["file"],
            "empty": {"title": "No stock source yet",
                      "say": why or "Add your stock levels and the agent stops paying to sell products that are sold out, "
                                    "and moves the money to products on the shelf that make money.",
                      "how": ["Keep a file: inputs/stock.csv with sku and on_hand (incoming, incoming_date and "
                              "lead_time_days help). A template is in the pack: templates/stock.csv.",
                              "Or read it from your store: Shopify (read_inventory) or WooCommerce (Read), from Sources."],
                      "link": "#sources"}}


def _frame(root: Path, today: date | None = None) -> dict:
    from core.engine.products import matchers
    root = Path(root)
    src = source(root)
    if src["route"] == "none":
        return {"empty": _empty(src)}
    if not src["path"].exists():
        return {"empty": _empty(src, f"The stock source is set ({src['route']}) but {src['file']} is not there yet."
                                     + (" Pull it from the Stock screen." if src["route"] != "csv" else ""))}
    k = knobs(root)
    con = _ro(root)
    try:
        lines = load_lines(root, con)
        last = lines.order_date.max() if len(lines) else None
        if today is None:
            mx = _q(con, "SELECT max(date) d FROM main.meta_daily_insights") if con is not None else None
            d = mx.d.iloc[0] if mx is not None and len(mx) and pd.notna(mx.d.iloc[0]) else last
            today = (pd.Timestamp(d) + pd.Timedelta(days=1)).date() if d is not None and pd.notna(d) else date.today()
        st = read_stock(src["path"])
        rates = sell_rates(lines, today, int(k["sell_rate_days"]))
        cov = cover(st, rates, today, k, unit_costs(root, today), type_margins(root))
        ads = load_ads(con, today, int(k["spend_days"]))
        ms = matchers(root)
        w = ad_weights(ads, lines, rates, ms, own_map(root), today)
        ad, sets = exposure(ads, w, cov)
        budgets = _adset_budgets(con)
    finally:
        if con is not None:
            con.close()
    from core.console.api import breakeven
    be = breakeven(root)
    from core.engine.currency import brand_currency, symbol
    tk = proposals(ad, sets, cov, k, today, int(k["spend_days"]), be, budgets, symbol(brand_currency(root)))
    return {"src": src, "k": k, "today": today, "cov": cov, "ad": ad, "sets": sets, "tickets": tk, "be": be,
            "stock_mtime": datetime.fromtimestamp(src["path"].stat().st_mtime).isoformat(timespec="minutes")}


def _rec(df: pd.DataFrame, cols: list[str]) -> list[dict]:
    if df is None or df.empty:
        return []
    x = df[[c for c in cols if c in df.columns]].copy()
    for c in x.columns:
        if pd.api.types.is_datetime64_any_dtype(x[c]):
            x[c] = x[c].dt.strftime("%Y-%m-%d")
    x = x.astype(object).where(pd.notna(x), None)
    return x.to_dict("records")


def _n(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def stock(root: Path, today: date | None = None) -> dict:
    f = _frame(root, today)
    if "empty" in f:
        return f["empty"]
    cov, ad, sets, k = f["cov"], f["ad"], f["sets"], f["k"]
    tracked = cov[cov.tracked]
    counts = {s: int((tracked.status == s).sum()) for s in STATUSES}
    spend = float(ad.spend.sum()) if len(ad) else 0.0
    by_status = {s: round(float((ad[f"share_{s}"] * ad.spend).sum()), 0) if len(ad) else 0 for s in (*STATUSES, "untracked")}
    sold_share = by_status["sold_out"] / spend if spend else 0
    from core.engine.currency import brand_currency, symbol
    sym = symbol(brand_currency(root))
    take = (f"{sym}{by_status['sold_out']:,.0f} of the last {k['spend_days']} days' ad spend ({sold_share:.0%}) went to products that are "
            f"sold out" if spend else "No ad spend in the window") + (
        f"; {_n(counts['low'], 'product is', 'products are')} running low and {_n(counts['slow'], 'is', 'are')} slow."
        if len(tracked) else ".")
    order = {"sold_out": 0, "low": 1, "slow": 2, "healthy": 3, "untracked": 4}
    prods = cov.assign(o=cov.status.map(order), s=-cov.revenue).sort_values(["o", "s"])
    return {"configured": True, "route": f["src"]["route"], "file": f["src"]["file"], "as_of": str(f["today"]),
            "data_to": str(f["today"] - timedelta(days=1)),
            "stock_updated": f["stock_mtime"], "knobs": k, "labels": LABEL, "breakeven_roas": f["be"],
            "takeaway": take, "counts": counts, "skus_tracked": int(len(tracked)), "spend": round(spend),
            "spend_by_status": by_status,
            "products": _rec(prods.head(400), ["sku", "product_name", "product_group", "product_type", "on_hand", "incoming",
                                               "incoming_date", "incoming_counted", "rate_per_day", "units", "cover_days",
                                               "status", "back_on", "margin", "margin_from", "band", "breakeven_roas",
                                               "stock_value", "tracked", "last_sold"]),
            "adsets": _rec(sets, ["adset_id", "adset_name", "campaign_name", "spend", "ads", "share_sold_out", "share_low",
                                  "share_healthy", "share_slow", "share_untracked", "margin"]),
            "ads": _rec(ad.head(200), ["ad_id", "ad_name", "adset_name", "campaign_name", "status", "spend", "how", "products",
                                       "share_sold_out", "share_low", "share_healthy", "share_slow", "share_untracked",
                                       "margin", "top"]),
            "proposals": f["tickets"], "sets": product_sets(cov), "dry_run": True,
            "method": "Days of cover = stock on hand (plus incoming that lands in time) / units sold a day over the last "
                      f"{k['sell_rate_days']} days. Low under {k['low_cover_days']} days, slow over {k['slow_cover_days']}. "
                      "An ad's products come from your map, its orders, its name, or the sales mix."}


def sets_csv(root: Path, today: date | None = None) -> tuple[bytes, str, str]:
    f = _frame(root, today)
    if "empty" in f:
        raise ValueError("No stock source yet: add one on the Sources screen.")
    from core.common import render_safe_csv
    df = sets_frame(f["cov"])
    csv_text = render_safe_csv(list(df.columns), df.values.tolist())
    return csv_text.encode("utf-8"), "text/csv", f"product_sets_{f['today']}.csv"


def propose(root: Path, today: date | None = None) -> dict:
    """Save the proposals as tickets in outputs/stock/tickets.json. Dry run: nothing is sent to Meta."""
    f = _frame(root, today)
    if "empty" in f:
        raise ValueError("No stock source yet: add one on the Sources screen.")
    out = Path(root) / "outputs" / "stock"
    out.mkdir(parents=True, exist_ok=True)
    p = out / "tickets.json"
    p.write_text(json.dumps(f["tickets"], indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    return {"saved": len(f["tickets"]), "file": f"outputs/stock/{p.name}", "dry_run": True}
