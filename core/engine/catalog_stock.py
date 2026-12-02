"""No Meta money on products that are out of stock: catalogue ads that still show sold-out products, and single-product
ads that still send people to a sold-out page. Found every day, the money at stake shown, switched off in the catalogue
with one click (or by itself at night, only when the owner turns that on), and switched back on when stock returns.

    from core.engine import catalog_stock
    catalog_stock.report(root)                  GET /api/desk/catalog-stock: the Stock screen's "Sold out but still advertised"
    catalog_stock.apply(root, {action, ...})    POST /api/desk/catalog-stock/apply: hide (or show again) in the catalogue
    catalog_stock.levers_for(root, campaign_id) the Levers row for a live catalogue campaign (core/console/levers.py)
    catalog_stock.refresh_pages(root)           read the product pages that need it (cached per url per day)
    catalog_stock.nightly(root)                 the sync's step: shared stock file / store stock, page checks, auto mode

What it reads (nothing here calls Meta; core/connect/meta_catalog.py plans and lands the reads):
    meta/product_delivery_daily.csv   ad x catalogue product x day: spend of the live catalogue campaigns, last 7 days
    meta/catalog_products.csv         the catalogue rows of those products (retailer_id, url, availability, visibility)
    outputs/act/catalog_hidden.jsonl  every product WE hid or showed again (only these are ever shown again)
    outputs/stock/page_checks.json    product page verdicts, one per url per day

Is a product sold out? The first source that knows, and the screen says which one decided:
    1 store    the brand's own stock (core/engine/stock.py: inputs/stock.csv from a file, a shared link, Shopify or
               WooCommerce), matched on the catalogue's retailer_id: nothing on hand = sold out
    2 page     the product page itself (https only, short timeout): schema.org JSON-LD offers.availability, then
               og:availability / product:availability, then itemprop availability, then a disabled "Sold out" button.
               Every offer sold out = sold out; any offer in stock = in stock. Only pages of products with delivery
               (or that we hid) are read, each at most once a day.
    3 meta     Meta's own availability in the catalogue (what the feed says)
To hide: sold out by the store or the page, while Meta still shows it (visibility not hidden) and still says in stock.
To show again: only products we hid, once the store or the page says they are in stock again.
Single-product ads: an ad (outside the catalogue campaigns) that spent in the last 7 days and whose link goes to a page
that reads sold out, plus core/engine/stock.py's own pause proposals (its ad -> product map) when a stock source is set.
Money at stake: the last 7 days' spend on those products (catalogue) or ads, and that a day.

Changes. Hide and show are ads_catalog_update_product, visibility hidden | published, 25 products per call, through
core/act/mcp_runner (whitelisted: catalog_id and exactly {retailer_id, visibility} per item). One ticket per press
(outputs/act/controls.jsonl, the decision ledger), run like the owner controls (core/console/controls.py): read mode =
dry run (the plan is written, nothing is sent); publish = a background Claude session under controls' _LIVE lock, then
the products are read back (ads_catalog_list_products) to confirm. A SOURCE_MAY_OVERWRITE warning (the feed may undo it
on its next sync) is shown on the ticket, never hidden. Draft mode cannot stage a catalogue change, so it asks for Publish.
Automatic mode is the autonomy dial's catalog_visibility (core/act/autonomy.py, default ask = OFF): when the owner sets
it to auto, the nightly sync makes the hides and the show-agains itself, one ticket each, at most 2 a day.
"""

from __future__ import annotations

import base64
import binascii
import html as htmllib
import json
import re
import secrets
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

import pandas as pd

from core.connect import meta_catalog
from core.connect.landing import read

WINDOW_DAYS = meta_catalog.DELIVERY_DAYS
BATCH = 25
MAX_PAGES = 150                  # product pages read a day, at most
PAGE_BYTES = 1_500_000
PAGE_TIMEOUT = 8
MAX_UPLOAD = 10 * 1024 * 1024
ACTION = "catalog_visibility"    # the autonomy dial's action
SOURCE_LABEL = {"store": "your stock", "page": "product page", "meta": "Meta's catalogue"}
META_SOLD = {"out of stock", "discontinued", "sold out", "soldout"}
SOLD_TOKENS = {"outofstock", "soldout", "discontinued", "oos"}
IN_TOKENS = {"instock", "limitedavailability", "onlineonly", "instoreonly", "preorder", "presale", "backorder",
             "madetoorder", "available", "availablefororder"}
RUNNING: dict[str, threading.Thread] = {}
PageFetch = Callable[[str], str]


def _ro(root: Path):
    p = Path(root) / "warehouse.duckdb"
    if not p.exists():
        return None
    from core.console import api  # noqa: PLC0415
    return api._ro(root)  # noqa: SLF001


def _f(v) -> float:
    try:
        x = float(v)
        return 0.0 if x != x else x
    except (TypeError, ValueError):
        return 0.0


def _key(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "").strip().upper())


# ------------------------------------------------------------------ the product page

_LD = re.compile(r"<script[^>]*type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.S | re.I)
_META_TAG = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR = re.compile(r"""([a-zA-Z:_-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_ITEMPROP = re.compile(r"<[^>]*\bitemprop\s*=\s*[\"']availability[\"'][^>]*>", re.I)
_BUTTON = re.compile(r"<button\b([^>]*)>(.{0,400}?)</button>", re.I | re.S)
_INPUT = re.compile(r"<input\b([^>]*)>", re.I)
_SOLD_WORDS = re.compile(r"\b(sold\s*out|out\s*of\s*stock|currently\s+unavailable)\b", re.I)


def _token(v) -> str:
    return re.sub(r"[^a-z]", "", str(v or "").strip().lower().rsplit("/", 1)[-1])


def _verdict(tokens: list[str]) -> str | None:
    t = [x for x in tokens if x in SOLD_TOKENS or x in IN_TOKENS]
    if not t:
        return None
    return "in_stock" if any(x in IN_TOKENS for x in t) else "sold_out"


def _ld_tokens(obj, out: list[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() == "availability":
                for x in (v if isinstance(v, list) else [v]):
                    out.append(_token(x))
            else:
                _ld_tokens(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _ld_tokens(v, out)


def parse_page(html: str) -> dict:
    """{"verdict": "in_stock" | "sold_out" | None, "how": "json-ld" | "og" | "microdata" | "button" | None}."""
    s = html or ""
    toks: list[str] = []
    for block in _LD.findall(s):
        try:
            _ld_tokens(json.loads(htmllib.unescape(block.strip()) if block.strip().startswith("&") else block.strip()), toks)
        except ValueError:
            continue
    v = _verdict(toks)
    if v:
        return {"verdict": v, "how": "json-ld"}
    og = []
    for tag in _META_TAG.findall(s):
        a = {m.group(1).lower(): (m.group(2) if m.group(2) is not None else m.group(3)) for m in _ATTR.finditer(tag)}
        if (a.get("property") or a.get("name") or "").lower() in ("og:availability", "product:availability", "og:product:availability"):
            og.append(_token(a.get("content")))
    v = _verdict(og)
    if v:
        return {"verdict": v, "how": "og"}
    md = []
    for tag in _ITEMPROP.findall(s):
        a = {m.group(1).lower(): (m.group(2) if m.group(2) is not None else m.group(3)) for m in _ATTR.finditer(tag)}
        md.append(_token(a.get("href") or a.get("content")))
    v = _verdict(md)
    if v:
        return {"verdict": v, "how": "microdata"}
    for attrs, inner in _BUTTON.findall(s) + [(a, "") for a in _INPUT.findall(s)]:   # a disabled buy button: Sold out
        if re.search(r"\bdisabled\b", attrs, re.I) and (_SOLD_WORDS.search(re.sub(r"<[^>]+>", " ", inner)) or _SOLD_WORDS.search(attrs)):
            return {"verdict": "sold_out", "how": "button"}
    return {"verdict": None, "how": None}


def safe_url(url: str) -> bool:
    from urllib.parse import urlparse  # noqa: PLC0415
    u = str(url or "").strip()
    try:
        p = urlparse(u)
    except ValueError:
        return False
    h = (p.hostname or "").lower()
    return (p.scheme == "https" and bool(h) and "." in h and ":" not in h and not re.fullmatch(r"[\d.]+", h)
            and h != "localhost" and not h.endswith((".local", ".internal")) and "@" not in p.netloc and len(u) <= 2000)


def default_fetch(url: str) -> str:
    """GET a product page: https only (redirects too), PAGE_TIMEOUT seconds, at most PAGE_BYTES."""
    import urllib.request  # noqa: PLC0415
    if not safe_url(url):
        raise ValueError("not an https page")

    class _Https(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not safe_url(newurl):
                raise ValueError("the page redirected away from https")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (stock check)", "Accept": "text/html,*/*"})
    with urllib.request.build_opener(_Https).open(req, timeout=PAGE_TIMEOUT) as r:   # noqa: S310  (https only)
        return r.read(PAGE_BYTES).decode("utf-8", errors="replace")


def _cache_path(root: Path) -> Path:
    return Path(root) / "outputs" / "stock" / "page_checks.json"


def page_cache(root: Path) -> dict:
    p = _cache_path(root)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, ValueError):
        return {}


def check_pages(root: Path, urls: list[str], fetch: PageFetch | None = None, today: date | None = None,
                limit: int = MAX_PAGES) -> dict:
    """Read each page not read today (https only), parse it, cache the verdict per url per day."""
    today = today or date.today()
    fetch = fetch or default_fetch
    cache = page_cache(root)
    read_now = errors = 0
    for u in dict.fromkeys(x for x in urls if x):
        if (cache.get(u) or {}).get("day") == str(today):
            continue
        if read_now >= limit:
            break
        if not safe_url(u):
            cache[u] = {"day": str(today), "verdict": None, "how": None, "error": "not an https page"}
            continue
        read_now += 1
        try:
            cache[u] = {"day": str(today), **parse_page(fetch(u)), "error": None}
        except Exception as e:  # noqa: BLE001  (a page that does not answer decides nothing)
            errors += 1
            old = cache.get(u) or {}
            cache[u] = {"day": str(today), "verdict": None, "how": None, "error": f"{type(e).__name__}"[:80],
                        "last_verdict": old.get("verdict") or old.get("last_verdict")}
    if len(cache) > 5000:   # keep the newest days only
        cache = dict(sorted(cache.items(), key=lambda kv: (kv[1] or {}).get("day") or "")[-5000:])
    p = _cache_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(cache, indent=1), encoding="utf-8")
    tmp.replace(p)
    return {"read": read_now, "errors": errors, "cached": len(cache)}


# ------------------------------------------------------------------ stock truth

def store_stock(root: Path) -> tuple[dict[str, float] | None, str | None]:
    """retailer key -> units on hand from the brand's stock source (core/engine/stock.py), and the source's name."""
    from core.engine import stock  # noqa: PLC0415
    src = stock.source(root)
    if src["route"] == "none" or not src["path"].exists():
        return None, None
    try:
        df = stock.read_stock(src["path"])
    except (ValueError, OSError):
        return None, None
    label = {"csv": "your stock file", "csv_url": "your shared stock file", "shopify_api": "Shopify stock",
             "shopify_mcp": "Shopify stock",
             "woocommerce_api": "WooCommerce stock"}.get(src["route"], "your stock")
    return {str(k): float(v) for k, v in zip(df.sku, df.on_hand)}, label


def decide(rid: str, store: dict | None, store_label: str | None, page: dict | None, meta_avail: str) -> dict:
    """The verdict for one product: the first source that knows (store, then page, then Meta)."""
    k = _key(rid)
    if store is not None and k and k in store:
        return {"verdict": "sold_out" if store[k] <= 0 else "in_stock", "source": "store",
                "source_label": store_label or SOURCE_LABEL["store"], "on_hand": store[k]}
    if page and page.get("verdict"):
        return {"verdict": page["verdict"], "source": "page", "source_label": SOURCE_LABEL["page"], "how": page.get("how")}
    a = meta_catalog.norm_availability(meta_avail)
    if a:
        return {"verdict": "sold_out" if a in META_SOLD else "in_stock", "source": "meta", "source_label": SOURCE_LABEL["meta"]}
    return {"verdict": "unknown", "source": None, "source_label": "not known"}


# ------------------------------------------------------------------ the brand's catalogue data

def _window(root: Path, today: date | None) -> tuple[pd.DataFrame, str | None, str | None]:
    d = meta_catalog.delivery(root)
    if d is None or d.empty:
        return pd.DataFrame(columns=meta_catalog.DELIVERY_COLS), None, None
    hi = str(today - timedelta(days=1)) if today else max(d.date_start)
    lo = str(date.fromisoformat(hi[:10]) - timedelta(days=WINDOW_DAYS - 1))
    d = d[(d.date_start >= lo) & (d.date_start <= hi)].copy()
    d["spend_n"] = pd.to_numeric(d.spend, errors="coerce").fillna(0.0)
    return d, lo, hi


def _products_frame(root: Path, today: date | None = None) -> tuple[list[dict], dict]:
    """One row per product that had delivery in the window or that we hid: catalogue row, spend, campaigns."""
    root = Path(root)
    d, lo, hi = _window(root, today)
    held = meta_catalog.products(root)
    by_pid: dict[str, dict] = {}
    by_rid: dict[str, dict] = {}
    if held is not None and not held.empty:
        for r in held.to_dict("records"):
            by_pid[str(r.get("product_id"))] = r
            by_rid.setdefault(str(r.get("retailer_id")), r)
    camps = meta_catalog.catalog_campaigns(root)
    rows: dict[str, dict] = {}
    if len(d):
        for pid, g in d.groupby("product_id"):
            p = by_pid.get(str(pid), {})
            byc = g.groupby("campaign_id").spend_n.sum()
            cid0 = str(byc.idxmax()) if len(byc) else ""
            rid = str(p.get("retailer_id") or "")
            rows[rid or f"pid:{pid}"] = {
                "product_id": str(pid), "retailer_id": rid, "catalog_id": str(p.get("catalog_id") or camps.get(cid0) or ""),
                "name": p.get("name") or next((x for x in g.product_label if x), "") or str(pid), "url": p.get("url") or "",
                "meta_availability": p.get("availability") or "", "visibility": p.get("visibility") or "",
                "spend_7d": round(float(g.spend_n.sum()), 2), "by_campaign": {str(k): round(float(v), 2) for k, v in byc.items()},
                "ads": int(g.ad_id.nunique()), "known": bool(p)}
    hid = meta_catalog.hidden_by_us(root)
    for rid, h in hid.items():
        if rid in rows:
            rows[rid]["hidden_by_us"] = h
            continue
        p = by_rid.get(rid, {})
        rows[rid] = {"product_id": str(p.get("product_id") or ""), "retailer_id": rid,
                     "catalog_id": str(p.get("catalog_id") or h.get("catalog_id") or ""),
                     "name": p.get("name") or h.get("name") or rid, "url": p.get("url") or h.get("url") or "",
                     "meta_availability": p.get("availability") or "", "visibility": p.get("visibility") or "hidden",
                     "spend_7d": 0.0, "by_campaign": {}, "ads": 0, "known": bool(p), "hidden_by_us": h}
    return list(rows.values()), {"from": lo, "to": hi, "campaigns": camps}


def _ad_destinations(root: Path, today: date | None, skip_campaigns: set[str]) -> list[dict]:
    """Single-product ads: live ads outside the catalogue campaigns that spent in the window, with their link."""
    from core.connect import meta_structure  # noqa: PLC0415
    meta = Path(root) / "meta"
    daily = read(meta / "insights_ad_daily.csv")
    cre = read(meta / "creatives.csv")
    if daily is None or daily.empty or cre is None or cre.empty or "link_url" not in cre.columns or "ad_id" not in cre.columns:
        return []
    hi = str(today - timedelta(days=1)) if today else max(daily.date_start)
    lo = str(date.fromisoformat(hi[:10]) - timedelta(days=WINDOW_DAYS - 1))
    w = daily[(daily.date_start >= lo) & (daily.date_start <= hi)].copy()
    w["spend_n"] = pd.to_numeric(w.spend, errors="coerce").fillna(0.0)
    w = w[w.spend_n > 0]
    if w.empty:
        return []
    live = {str(a.get("id")) for a in meta_structure._live(root)["ad"] if a.get("id")}  # noqa: SLF001
    links = {str(a): str(u) for a, u in zip(cre.ad_id, cre.link_url) if str(u).startswith("https://")}
    out = []
    for ad, g in w.groupby("ad_id"):
        ad = str(ad)
        cid = str(g.campaign_id.iloc[-1]) if "campaign_id" in g.columns else ""
        if cid in skip_campaigns or ad not in links or (live and ad not in live):
            continue
        out.append({"ad_id": ad, "ad_name": str(g.ad_name.iloc[-1]) if "ad_name" in g.columns else ad, "campaign_id": cid,
                    "spend_7d": round(float(g.spend_n.sum()), 2), "url": links[ad]})
    return sorted(out, key=lambda x: -x["spend_7d"])


def pages_wanted(root: Path, today: date | None = None) -> list[str]:
    """Pages worth reading: products with delivery (or that we hid) the store stock does not cover, and live ads' links."""
    store, _ = store_stock(root)
    rows, info = _products_frame(root, today)
    urls = [r["url"] for r in sorted(rows, key=lambda r: -r["spend_7d"])
            if r["url"] and not (store is not None and _key(r["retailer_id"]) in store)]
    urls += [a["url"] for a in _ad_destinations(root, today, set(info["campaigns"]))]
    return list(dict.fromkeys(urls))


def refresh_pages(root: Path, fetch: PageFetch | None = None, today: date | None = None, limit: int = MAX_PAGES) -> dict:
    return check_pages(root, pages_wanted(root, today), fetch=fetch, today=today, limit=limit)


# ------------------------------------------------------------------ the report

def auto_on(root: Path) -> bool:
    con = _ro(root)
    if con is None:
        return False
    try:
        from core.act import autonomy  # noqa: PLC0415
        return autonomy.current(con)["actions"].get(ACTION, {}).get("mode") == "auto"
    except Exception:  # noqa: BLE001  (no ledger yet: off)
        return False
    finally:
        con.close()


def _connect_options(root: Path) -> dict:
    from core.connect import connections  # noqa: PLC0415
    from core.engine import stock  # noqa: PLC0415
    env = set(connections.env(Path(root)))
    keys = {"shopify_api": ["SHOPIFY_ACCESS_TOKEN"], "woocommerce_api": ["WOO_CONSUMER_KEY", "WOO_CONSUMER_SECRET"]}
    return {"upload": {"types": [".csv", ".xlsx"], "needs": "a SKU column and a stock column (any of the usual names)",
                       "columns": {k: list(v) for k, v in stock.ALIASES.items() if k in ("sku", "on_hand")}},
            "link": {"hint": "A Google Sheet shared as anyone with the link, or any https CSV. Read again every night."},
            "store": [{"route": r, "label": lbl, "keys": [{"name": k, "set": k in env} for k in keys[r]],
                       "env_file": f"clients/{Path(root).name}/.env"} for r, lbl in (("shopify_api", "Shopify"),
                                                                                      ("woocommerce_api", "WooCommerce"))]}


def _stock_ads(root: Path) -> list[dict]:
    """core/engine/stock.py's own pause proposals (its ad -> product map), when a stock source is set."""
    try:
        from core.engine import stock  # noqa: PLC0415
        d = stock.stock(root)
    except Exception:  # noqa: BLE001
        return []
    if not d.get("configured"):
        return []
    out = []
    for t in d.get("proposals") or []:
        if t.get("action") == "pause" and t.get("level") == "ad":
            ev = t.get("evidence") or {}
            out.append({"ad_id": str(t["entity_id"]), "ad_name": t.get("entity_name") or t["entity_id"],
                        "spend_7d": float(ev.get("spend") or 0) * float(ev.get("share_sold_out") or 0),
                        "url": "", "source": "store", "source_label": "your stock",
                        "why": f"{float(ev.get('share_sold_out') or 0):.0%} of its spend sells sold-out products "
                               f"({ev.get('how_products_found') or 'its products'})"})
    return out


def report(root: Path, today: date | None = None) -> dict:
    """What the Stock screen's "Sold out but still advertised" block shows. Reads files only (no network)."""
    from core.console import controls  # noqa: PLC0415
    root = Path(root)
    store, store_label = store_stock(root)
    pages = page_cache(root)
    rows, info = _products_frame(root, today)
    hide, restore, checked = [], [], {"store": 0, "page": 0, "meta": 0, "unknown": 0}
    for r in rows:
        v = decide(r["retailer_id"], store, store_label, pages.get(r["url"]) if r["url"] else None, r["meta_availability"])
        r.update(v)
        checked[v["source"] or "unknown"] += 1
        meta_sold = meta_catalog.norm_availability(r["meta_availability"]) in META_SOLD
        ours = r.get("hidden_by_us")
        if ours:
            if v["verdict"] == "in_stock" and v["source"] in ("store", "page"):
                restore.append({**_pub(r), "hidden_at": ours.get("at"), "hidden_ticket": ours.get("ticket_id")})
            continue
        if (v["verdict"] == "sold_out" and v["source"] in ("store", "page") and r["retailer_id"] and r["catalog_id"]
                and r["visibility"] != "hidden" and not meta_sold):
            hide.append(_pub(r))
    hide.sort(key=lambda x: -x["spend_7d"])
    ads = []
    for a in _ad_destinations(root, today, set(info["campaigns"])):
        pg = pages.get(a["url"]) or {}
        if pg.get("verdict") == "sold_out":
            ads.append({**a, "source": "page", "source_label": SOURCE_LABEL["page"], "why": "its link goes to a page that reads sold out"})
    seen = {a["ad_id"] for a in ads}
    ads += [a for a in _stock_ads(root) if a["ad_id"] not in seen]
    ads.sort(key=lambda x: -x["spend_7d"])
    week = round(sum(x["spend_7d"] for x in hide), 0)
    ads_week = round(sum(x["spend_7d"] for x in ads), 0)
    cfg = controls.config(root)
    out = {"as_of": str(today or date.today()), "window": {"from": info["from"], "to": info["to"], "days": WINDOW_DAYS},
           "catalogue_campaigns": len(info["campaigns"]), "has_catalogue": bool(info["campaigns"]) or bool(rows),
           "stock": {"connected": store is not None, "label": store_label},
           "hide": hide, "restore": restore, "ads": ads[:50],
           "count": len(hide), "spend_week": week, "spend_day": round(week / WINDOW_DAYS, 0),
           "ads_count": len(ads), "ads_spend_week": ads_week, "ads_spend_day": round(ads_week / WINDOW_DAYS, 0),
           "checked": checked, "pages_read": sum(1 for v in pages.values() if (v or {}).get("verdict")),
           "auto": {"on": auto_on(root), "label": "Do this every night by itself"},
           "mode": {"mode": cfg["mode"], "dry_run": cfg["dry_run"]},
           "connect": None if store is not None else _connect_options(root),
           "note": None if store is not None else
           "No stock source is connected: each verdict comes from the product page or Meta's catalogue. Connect your stock to make it exact."}
    return out


def _pub(r: dict) -> dict:
    return {k: r.get(k) for k in ("retailer_id", "product_id", "catalog_id", "name", "url", "spend_7d", "by_campaign", "ads",
                                  "source", "source_label", "meta_availability", "visibility", "on_hand", "how")}


# ------------------------------------------------------------------ the lever

def levers_for(root: Path, campaign_id: str, make_id: Callable | None = None) -> list[dict]:
    """The Levers rows for one live catalogue campaign: hide its sold-out products; show ours again when back."""
    cid = str(campaign_id)
    if not enabled(root):
        return []
    rep = report(root)
    is_cat = cid in meta_catalog.catalog_campaigns(root) or any(cid in (x.get("by_campaign") or {}) for x in rep["hide"])
    if not is_cat:
        return []
    out = []
    auto = rep["auto"]
    mid = make_id or (lambda *a: "lv_cat_" + "_".join(map(str, a))[-40:])
    hide = [x for x in rep["hide"] if cid in (x.get("by_campaign") or {})]
    if hide:
        spend = round(sum(x["by_campaign"][cid] for x in hide), 0)
        n = len(hide)
        names = ", ".join(x["name"] for x in hide[:3]) + (f" and {n - 3} more" if n > 3 else "")
        srcs = {x["source"] for x in hide}
        out.append({"id": mid(cid, "catalog_hide", "catalog", hide[0]["catalog_id"]), "kind": "catalog_hide", "level": "catalog",
                    "target_id": hide[0]["catalog_id"], "target_name": f"{n} sold-out product{'s' if n != 1 else ''}",
                    "current": "shown", "proposed": "hidden", "editable": {"type": "none"}, "effect_week_inr": None,
                    "spend_week_inr": spend, "confidence": "strong" if srcs == {"store"} else "likely",
                    "why": f"{names}: sold out ({', '.join(sorted(SOURCE_LABEL[s] for s in srcs))}), still shown by this "
                           f"campaign. ₹{spend:,.0f} in {WINDOW_DAYS} days.",
                    "rule": "catalog_stock", "default_on": True,
                    "verb": f"Hide {n} sold-out product{'s' if n != 1 else ''} in the catalogue (₹{spend:,.0f}/week of spend)",
                    "retailer_ids": [x["retailer_id"] for x in hide], "auto": auto})
    back = [x for x in rep["restore"] if x.get("catalog_id")]
    if back:
        n = len(back)
        out.append({"id": mid(cid, "catalog_show", "catalog", back[0]["catalog_id"]), "kind": "catalog_show", "level": "catalog",
                    "target_id": back[0]["catalog_id"], "target_name": f"{n} product{'s' if n != 1 else ''} back in stock",
                    "current": "hidden", "proposed": "shown", "editable": {"type": "none"}, "effect_week_inr": None,
                    "spend_week_inr": None, "confidence": "strong" if {x["source"] for x in back} == {"store"} else "likely",
                    "why": ", ".join(x["name"] for x in back[:3]) + (f" and {n - 3} more" if n > 3 else "")
                           + ": we hid them when sold out; in stock again.",
                    "rule": "catalog_stock", "default_on": True,
                    "verb": f"Show {n} product{'s' if n != 1 else ''} again: back in stock",
                    "retailer_ids": [x["retailer_id"] for x in back], "auto": auto})
    return out


# ------------------------------------------------------------------ hide and show

def _log_hidden(root: Path, rows: list[dict]) -> None:
    p = Path(root).joinpath(*meta_catalog.HIDDEN_LOG)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def batches(items: list[dict], visibility: str) -> list[dict]:
    """One ads_catalog_update_product call per catalogue and 25 products."""
    by: dict[str, list[str]] = {}
    for x in items:
        by.setdefault(str(x["catalog_id"]), [])
        if x["retailer_id"] not in by[str(x["catalog_id"])]:
            by[str(x["catalog_id"])].append(str(x["retailer_id"]))
    out = []
    for cat, rids in by.items():
        for i in range(0, len(rids), BATCH):
            out.append({"tool": "ads_catalog_update_product",
                        "args": {"catalog_id": cat, "items": [{"retailer_id": r, "visibility": visibility} for r in rids[i:i + BATCH]]}})
    return out


def apply(root: Path, body: dict, by: str = "owner", runner=None, wait: bool = False, auto: bool = False,
          today: date | None = None) -> dict:
    """Hide the sold-out products (action hide) or show ours again (action show): one ticket, every call whitelisted."""
    from core.act import mcp_runner  # noqa: PLC0415
    from core.console import api, controls  # noqa: PLC0415
    from core.memory.episodic_ledger import append_event  # noqa: PLC0415
    root = Path(root)
    body = body or {}
    action = str(body.get("action") or "")
    if action not in ("hide", "show"):
        raise ValueError("action: hide or show")
    rep = report(root, today)
    pool = rep["hide"] if action == "hide" else rep["restore"]
    cid = str(body.get("campaign_id") or "").strip()
    if cid:
        pool = [x for x in pool if action == "show" or cid in (x.get("by_campaign") or {})]
    want = body.get("retailer_ids")
    if want:
        if not isinstance(want, list) or not all(isinstance(x, str) for x in want):
            raise ValueError("retailer_ids: a list of the products' ids")
        known = {x["retailer_id"] for x in pool}
        gone = [x for x in want if x not in known]
        if gone:
            raise ValueError(f"{len(gone)} of those products are no longer on the list (reload): {', '.join(gone[:3])}")
        pool = [x for x in pool if x["retailer_id"] in set(want)]
    if not pool:
        raise ValueError("Nothing to hide: no sold-out product is still shown." if action == "hide"
                         else "Nothing to show again: none of the products we hid is back in stock.")
    cfg = controls.config(root)
    if cfg["mode"] == "draft":
        raise ValueError("Draft permission: a catalogue change cannot be staged as a draft, it is live at once, so it needs "
                         "Publish (Ads Manager, top right).")
    vis = "hidden" if action == "hide" else "published"
    calls = batches(pool, vis)
    n = len(pool)
    spend = round(sum(x["spend_7d"] for x in pool), 0)
    word = "Hide" if action == "hide" else "Show again"
    tid = f"CS-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
    t = {"ticket_id": tid, "at": datetime.now().isoformat(timespec="seconds"), "by": "autonomy" if auto else by,
         "source": "catalog_stock", "action": f"catalog_{action}", "level": "catalog",
         "entity_id": calls[0]["args"]["catalog_id"], "entity_name": f"{n} product{'s' if n != 1 else ''} in the catalogue",
         "products": [{k: x.get(k) for k in ("retailer_id", "catalog_id", "name", "url", "spend_7d", "source")} for x in pool],
         "spend_week": spend, "batches": calls, "mode": cfg["mode"], "auto": auto, "campaign_id": cid or None,
         "why": str(body.get("why") or (f"{n} sold out, ₹{spend:,.0f} of spend in {WINDOW_DAYS} days" if action == "hide"
                                        else f"{n} back in stock"))[:300]}
    con = api._rw(root)  # noqa: SLF001
    try:
        payload = {"why": t["why"], "channel": "nightly" if auto else "console", "source": "catalog_stock",
                   "action": ACTION if auto else f"catalog_{action}", "op": f"catalog_{action}", "products": n,
                   "retailer_ids": [x["retailer_id"] for x in pool][:200]}
        if auto:
            payload["kind"] = "auto_approved"
        append_event(con, ticket_id=tid, event_type="approved", actor="autonomy" if auto else by, payload=payload)
        run = runner or mcp_runner
        if cfg["dry_run"]:
            d = root / "outputs" / "act" / "dry_run"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{tid}.json").write_text(json.dumps({"ticket": t, "calls": calls, "sent": False}, indent=2, ensure_ascii=False),
                                           encoding="utf-8")
            t.update(status="dry_run", dry_run=True,
                     result=f"dry run: would {word.lower()} {n} product{'s' if n != 1 else ''} in the catalogue "
                            f"({len(calls)} call{'s' if len(calls) != 1 else ''})")
        elif cfg["route"] != "mcp":
            t.update(status="not_sent", dry_run=False, result=f"not sent: catalogue changes go through the Meta connector. "
                                                              f"Would {word.lower()} {n} products.")
        elif run.find_claude():
            t.update(status="running", dry_run=False, result=f"running: Claude is about to {word.lower()} {n} products in the catalogue")
        else:
            t.update(status="not_sent", dry_run=False, result="not sent: Claude is not on this computer, so nothing was changed")
        append_event(con, ticket_id=tid, event_type="note", actor="catalog_stock",
                     payload={"kind": "catalog_stock", "status": t["status"], "result": t["result"], "calls": len(calls)})
    finally:
        con.close()
    controls._append(root, t)  # noqa: SLF001
    if t["status"] == "running":
        if wait:
            return _finish(root, dict(t), runner)
        th = threading.Thread(target=_finish, args=(root, dict(t), runner), daemon=True)
        RUNNING[tid] = th
        th.start()
    return t


def _visibility_of(resp) -> dict[str, str]:
    from core.act import mcp_runner  # noqa: PLC0415
    out = {}
    for p in meta_catalog.product_rows({"result_raw": mcp_runner.as_json(resp) if not isinstance(resp, dict) else resp}):
        out[str(p.get("retailer_id"))] = str(p.get("visibility") or "").lower()
    return out


def _finish(root: Path, t: dict, runner=None) -> dict:
    from core.console import controls  # noqa: PLC0415
    with controls._LIVE:  # noqa: SLF001  (live changes one at a time, like the owner controls)
        return _finish_one(root, t, runner)


def _finish_one(root: Path, t: dict, runner=None) -> dict:
    """Each batch through `claude -p` (one allowed tool), then read the products back. Never raises."""
    from core.act import mcp_runner  # noqa: PLC0415
    from core.console import api, controls  # noqa: PLC0415
    from core.memory.episodic_ledger import append_event  # noqa: PLC0415
    run = runner or mcp_runner
    root = Path(root)
    model = mcp_runner.model_for(root)
    vis = "hidden" if t["action"] == "catalog_hide" else "published"
    names = {x["retailer_id"]: x for x in t.get("products") or []}
    steps, sent, warn = [], [], []
    err = None
    for c in t.get("batches") or []:
        try:
            r = run.run_call(c["tool"], c["args"], cwd=root, model=model)
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        steps.append({k: r.get(k) for k in ("ok", "tool", "error", "seconds", "cost_usd")} | {"response": str(r.get("response"))[:1500]})
        if not r.get("ok"):
            err = f"{c['tool']} failed: {r.get('error')}"
            break
        if "SOURCE_MAY_OVERWRITE" in json.dumps(r.get("response"), default=str):
            warn.append(c["args"]["catalog_id"])
        rids = [i["retailer_id"] for i in c["args"]["items"]]
        sent += [(c["args"]["catalog_id"], x) for x in rids]
        _log_hidden(root, [{"at": datetime.now().isoformat(timespec="seconds"), "retailer_id": x, "catalog_id": c["args"]["catalog_id"],
                            "visibility": vis, "ticket_id": t["ticket_id"], "by": t.get("by"),
                            "name": (names.get(x) or {}).get("name"), "url": (names.get(x) or {}).get("url")} for x in rids])
    seen: dict[str, str] = {}
    by_cat: dict[str, list[str]] = {}
    for cat, x in sent:
        by_cat.setdefault(cat, []).append(x)
    rb_ok = True
    for cat, rids in by_cat.items():
        for i in range(0, len(rids), meta_catalog.RETAILER_IDS_PER_CALL):
            args = {"entity_id": cat, "fields": ["retailer_id", "visibility"],
                    "filter": json.dumps(meta_catalog.retailer_filter(rids[i:i + meta_catalog.RETAILER_IDS_PER_CALL])), "limit": 100}
            try:
                r = run.run_call("ads_catalog_list_products", args, cwd=root, model=model)
            except Exception as e:  # noqa: BLE001
                r = {"ok": False, "error": str(e)}
            steps.append({k: r.get(k) for k in ("ok", "tool", "error", "seconds")} | {"read_back": True})
            if r.get("ok"):
                seen.update(_visibility_of(r.get("response")))
            else:
                rb_ok = False
    done = [x for _, x in sent]
    confirmed = [x for x in done if seen.get(x) == vis]
    off = [x for x in done if x in seen and seen[x] != vis]
    _note_visibility(root, {x: seen[x] for x in done if x in seen})
    word = "Hid" if vis == "hidden" else "Showed again"
    parts = []
    if done:
        parts.append(f"{word} {len(done)} product{'s' if len(done) != 1 else ''} in the catalogue")
        parts.append(f"(checked: {len(confirmed)} of {len(done)})" if seen else f"(not checked{'' if rb_ok else ': the read-back failed'})")
    if off:
        parts.append(f"but Meta still shows {len(off)} as {', '.join(sorted({seen[x] for x in off}))}: {', '.join(off[:3])}")
    if warn:
        parts.append("Meta warns your product feed may undo this on its next sync (SOURCE_MAY_OVERWRITE): set availability "
                     "in the feed or the store too")
    if err:
        parts.append(("stopped: " if done else "not made: ") + err[:200])
    t.update(status="failed" if err and not done else "done", result=" ".join(parts) or "nothing was sent",
             receipt={"steps": steps}, confirmed=confirmed, warning="SOURCE_MAY_OVERWRITE" if warn else None,
             finished=datetime.now().isoformat(timespec="seconds"))
    try:
        con = api._rw(root)  # noqa: SLF001
        try:
            append_event(con, ticket_id=t["ticket_id"], event_type="note", actor="catalog_stock",
                         payload={"kind": "catalog_stock", "status": t["status"], "result": t["result"], "sent": len(done),
                                  "confirmed": len(confirmed), "warning": t["warning"]})
        finally:
            con.close()
    except Exception:  # noqa: BLE001  (the ticket line below still records it)
        pass
    controls._append(root, t)  # noqa: SLF001
    RUNNING.pop(t["ticket_id"], None)
    return t


def _note_visibility(root: Path, vis: dict[str, str]) -> None:
    """What the read-back saw goes into catalog_products.csv at once, so the list is right before the next sync."""
    if not vis:
        return
    from core.connect import meta_structure  # noqa: PLC0415
    held = meta_catalog.products(root)
    if held is None or held.empty:
        return
    rows = []
    for r in held.to_dict("records"):
        if str(r.get("retailer_id")) in vis:
            rows.append({**r, "visibility": vis[str(r["retailer_id"])]})
    if rows:
        meta_structure._upsert(Path(root) / "meta" / meta_catalog.PRODUCTS_FILE, rows, "product_id",  # noqa: SLF001
                               meta_catalog.PRODUCT_COLS, float_cols=set())


def wait(ticket_id: str, timeout: float | None = None) -> None:
    th = RUNNING.get(ticket_id)
    if th:
        th.join(timeout)


# ------------------------------------------------------------------ automatic mode and the nightly step

def set_auto(root: Path, on: bool, by: str = "owner") -> dict:
    from core.console import api  # noqa: PLC0415
    api.set_autonomy(root, ACTION, "auto" if on else "ask", by,
                     "Owner turned on: hide sold-out products in the catalogue and show them again, every night" if on
                     else "Owner turned off the nightly catalogue hide and show")
    return {"on": bool(on), "label": "Do this every night by itself"}


def _auto_left(root: Path) -> int:
    from core.act import autonomy  # noqa: PLC0415
    from core.console import api  # noqa: PLC0415
    con = api._rw(root)  # noqa: SLF001
    try:
        lim = autonomy.current(con)["actions"].get(ACTION, {}).get("limits") or autonomy.DEFAULT_LIMITS[ACTION]
        used = autonomy._auto_count_today(con, ACTION, str(date.today()))  # noqa: SLF001
    finally:
        con.close()
    return max(0, int(lim.get("max_per_day", 0)) - int(used))


def auto_run(root: Path, runner=None, today: date | None = None) -> dict:
    """With the dial on auto: hide what is sold out and show ours again, one ticket each (waits for the result)."""
    if not auto_on(root):
        return {"auto": False}
    from core.console import controls  # noqa: PLC0415
    if controls.config(root)["mode"] == "draft":
        return {"auto": True, "skipped": "draft permission: catalogue changes need Publish"}
    out: dict = {"auto": True, "tickets": []}
    for action in ("hide", "show"):
        if _auto_left(root) <= 0:
            out["limit"] = "the daily automatic limit is used up"
            break
        try:
            t = apply(root, {"action": action}, by="autonomy", runner=runner, wait=True, auto=True, today=today)
            out["tickets"].append({k: t.get(k) for k in ("ticket_id", "status", "result")})
        except ValueError as e:
            out[action] = str(e)
    return out


def enabled(root: Path) -> bool:
    """The nightly page checks run for brands with catalogue delivery held or products we hid."""
    root = Path(root)
    return (root / "meta" / meta_catalog.DELIVERY_FILE).exists() or root.joinpath(*meta_catalog.HIDDEN_LOG).exists()


def nightly(root: Path, page_fetch: PageFetch | None = None, stock_fetch=None, runner=None) -> dict:
    """The sync's step: read a shared stock file or the store's stock, check the pages that need it, then auto mode."""
    from core.engine import stock  # noqa: PLC0415
    root = Path(root)
    out: dict = {}
    if stock.source(root)["route"] in stock.LIVE_ROUTES:
        try:
            r = stock.pull(root, fetch=stock_fetch)
            out["stock"] = {k: r.get(k) for k in ("pulled", "route", "skus")}
        except Exception as e:  # noqa: BLE001  (a stock source that fails keeps the last file)
            out["stock"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    if enabled(root):
        out["pages"] = refresh_pages(root, fetch=page_fetch)
        out["auto"] = auto_run(root, runner=runner)
    return out


# ------------------------------------------------------------------ connecting stock from the block

def _write_stock_block(root: Path, block: dict) -> str | None:
    from core.console import sources  # noqa: PLC0415
    bak = sources.write_section(Path(root) / "connections.yaml", "stock", block)
    return bak.name if bak else None


def _summary(root: Path, df: pd.DataFrame, used: dict) -> dict:
    on = pd.to_numeric(df.on_hand, errors="coerce").fillna(0)
    return {"skus": int(df.sku.nunique()), "sold_out": int((on <= 0).sum()), "columns": used, "file": "inputs/stock.csv"}


def upload(root: Path, body: dict) -> dict:
    """A stock file the owner picked (CSV or Excel, any column names): saved as inputs/stock.csv, stock route csv."""
    from core.engine import stock  # noqa: PLC0415
    body = body or {}
    name = str(body.get("name") or "stock.csv")[:200]
    data = str(body.get("data") or "")
    if "," in data[:100] and data.startswith("data:"):
        data = data.split(",", 1)[1]
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("the file did not come through: pick it again") from None
    if len(raw) > MAX_UPLOAD:
        raise ValueError("the file is over 10 MB")
    df, used = stock.map_columns(stock.table_from_bytes(raw, name))
    bak = stock.save_stock(root, df, "inputs/stock.csv")
    _write_stock_block(root, {"route": "csv", "file": "inputs/stock.csv"})
    return {"saved": True, "route": "csv", "backup": bak, **_summary(root, df, used)}


def link(root: Path, body: dict, fetch=None) -> dict:
    """A shared file that refreshes itself (Google Sheet or any https CSV): read once now, then every night."""
    from core.engine import stock  # noqa: PLC0415
    url = stock.sheet_csv_url(str((body or {}).get("url") or ""))
    data = (fetch or stock.fetch_url)(url)
    df, used = stock.map_columns(stock.table_from_bytes(data, url.split("?")[0]))
    bak = stock.save_stock(root, df, "inputs/stock.csv")
    _write_stock_block(root, {"route": "csv_url", "url": url, "file": "inputs/stock.csv"})
    return {"saved": True, "route": "csv_url", "url": url, "backup": bak, **_summary(root, df, used)}


def store(root: Path, body: dict) -> dict:
    """Connect Shopify or WooCommerce stock: the shop's address goes in connections.yaml, the keys only in .env."""
    from core.console import sources  # noqa: PLC0415
    body = body or {}
    route = str(body.get("route") or "")
    if route not in ("shopify_api", "woocommerce_api"):
        raise ValueError("route: shopify_api or woocommerce_api")
    extra = set(body) - {"route", "domain"}
    if extra:
        raise ValueError("Only the shop's address goes here. Keys go in this brand's .env file, never in the page.")
    r = sources.add_source(root, {"kind": "stock", "route": route, "fields": {"domain": str(body.get("domain") or "")}})
    return {"saved": r.get("saved"), "route": route, "env": r.get("env"), "steps": r.get("steps"),
            "env_file": f"clients/{Path(root).name}/.env"}
