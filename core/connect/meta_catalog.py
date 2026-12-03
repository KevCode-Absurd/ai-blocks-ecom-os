"""Catalogue ads and stock through the Meta connector: which catalogue products the live catalogue campaigns paid to
show, and what the catalogue says about those products. Only what is needed, never the whole catalogue every night.

The nightly plan (core/connect/meta_mcp.py plan()) adds, each with its `why`:

    catalog_delivery   ads_get_ad_entities, level ad, breakdowns ["product_id"], the last 7 days to yesterday, filtered
                       to the live catalogue campaigns (campaigns.csv product_catalog_id, or an ad set's promoted_object).
                       One call a day; none when the held file already reaches yesterday, or when no catalogue campaign
                       is live. Lands in meta/product_delivery_daily.csv (key date_start, ad_id, product_id).
    catalog_products   ads_catalog_list_products by retailer_id (filter {"or": [{"retailer_id": {"eq": ...}}]}): the
                       products WE hid (outputs/act/catalog_hidden.jsonl), so the screen sees when they are back.
    catalog_snapshot   the whole catalogue, at most once every SNAPSHOT_DAYS (or when none is held): the map from Meta's
                       product id to retailer_id, name, url and availability.
and the follow-up hop (python -m core.connect.meta_mcp media-plan <brand>) adds

    catalog_lookup     the products the delivery result (saved in meta/incoming/, or the held file) shows were shown,
                       that catalog_products.csv has not read today: by retailer_id when the snapshot knows it, else
                       one call by product id (at most MAX_ID_LOOKUPS a night; more than that asks for the snapshot).
Every catalogue row lands in meta/catalog_products.csv (key product_id) with fetched_at, so a product read today is
never asked again today. Paging: ads_catalog_list_products answers page_info.after_cursor; pass it as cursor.

The breakdown's product_id comes back as "<id>" or "<id>, <name>": the leading digits are Meta's product id.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from core.connect import meta_structure
from core.connect.landing import read

JOB = "report_measure_or_look_up"
DELIVERY_FILE = "product_delivery_daily.csv"
PRODUCTS_FILE = "catalog_products.csv"
DELIVERY_DAYS = 7
SNAPSHOT_DAYS = 7
MAX_ID_LOOKUPS = 20
RETAILER_IDS_PER_CALL = 50
SEARCH_LIMIT = 20000
DELIVERY_FIELDS = ["id", "name", "campaign_id", "adset_id", "amount_spent", "impressions", "link_click", "omni_purchase",
                   "omni_purchase_values"]
PRODUCT_FIELDS = ["product_id", "retailer_id", "name", "url", "availability", "visibility", "price", "product_type",
                  "product_group_id"]
DELIVERY_COLS = ["date_start", "ad_id", "ad_name", "adset_id", "campaign_id", "product_id", "product_label", "spend",
                 "impressions", "link_clicks", "purchases", "purchase_value"]
DELIVERY_KEY = ["date_start", "ad_id", "product_id"]
PRODUCT_COLS = ["product_id", "retailer_id", "catalog_id", "name", "url", "availability", "visibility", "price",
                "product_type", "product_group_id", "fetched_at", "from_snapshot"]
ITEMS = ("catalog_delivery", "catalog_products", "catalog_lookup", "catalog_snapshot")
HIDDEN_LOG = ("outputs", "act", "catalog_hidden.jsonl")


# ------------------------------------------------------------------ state and what is held

def _meta(root: Path) -> Path:
    return Path(root) / "meta"


# A few text columns of campaigns.csv / adsets.csv, kept while each file is unchanged: adsets.csv runs to many MB and
# catalog_campaigns() runs on every Stock screen read. path, columns -> ((change time, size), frame).
_COLS: dict = {}


def _columns(path: Path, cols: tuple[str, ...]) -> pd.DataFrame | None:
    """Those of `cols` the file has, as text like landing.read; None when the file is missing. Shared: do not change it."""
    try:
        st = path.stat()
    except OSError:
        return None
    key, sig = (str(path), cols), (st.st_mtime_ns, st.st_size)
    hit = _COLS.get(key)
    if hit is None or hit[0] != sig:
        hit = (sig, pd.read_csv(path, dtype=str, keep_default_na=False, low_memory=False, usecols=lambda c: c in cols))
        _COLS[key] = hit
    return hit[1]


def _state(root: Path) -> dict:
    return meta_structure._state(_meta(root)).get("catalog") or {}  # noqa: SLF001


def _save_state(root: Path, cat: dict) -> None:
    st = meta_structure._state(_meta(root))  # noqa: SLF001
    st["catalog"] = cat
    meta_structure._save_state(_meta(root), st)  # noqa: SLF001


def norm_availability(v) -> str:
    """'IN_STOCK', 'in stock', 'https://schema.org/InStock' -> 'in stock'."""
    s = str(v or "").strip().lower().rsplit("/", 1)[-1].replace("_", " ")
    s = re.sub(r"(?<=[a-z])(?=stock|order)", " ", s)        # instock -> in stock, outofstock -> outof stock
    s = s.replace("outof", "out of").replace("  ", " ").strip()
    return s


def product_id_of(v) -> tuple[str, str]:
    """The breakdown value "<id>, <name>" (or "<id>") -> (id, name)."""
    s = str(v or "").strip()
    m = re.match(r"^(\d{3,})\s*(?:[,|-]\s*(.*))?$", s, re.S)
    if m:
        return m.group(1), (m.group(2) or "").strip()
    return "", s


def catalog_campaigns(root: Path) -> dict[str, str]:
    """Live campaign id -> its catalogue id (campaigns.csv product_catalog_id, else an ad set's promoted_object)."""
    root = Path(root)
    live = meta_structure._live(root)  # noqa: SLF001
    ids = {str(c.get("id")) for c in live["campaign"] if c.get("id")}
    if not ids:
        return {}
    out: dict[str, str] = {}
    camp = _columns(_meta(root) / "campaigns.csv", ("campaign_id", "product_catalog_id", "promoted_object"))
    if camp is not None and "campaign_id" in camp.columns:
        camp = camp.loc[camp["campaign_id"].isin(ids)]   # live campaigns only
        for r in camp.to_dict("records"):
            cid = str(r.get("campaign_id"))
            cat = str(r.get("product_catalog_id") or "").strip()
            if not cat:
                try:
                    cat = str((json.loads(r.get("promoted_object") or "{}") or {}).get("product_catalog_id") or "")
                except (TypeError, ValueError):
                    cat = ""
            if cid in ids and cat.isdigit():
                out[cid] = cat
    sets = _columns(_meta(root) / "adsets.csv", ("campaign_id", "promoted_object"))
    if sets is not None and {"campaign_id", "promoted_object"} <= set(sets.columns):
        sets = sets.loc[sets["campaign_id"].isin(ids), ["campaign_id", "promoted_object"]]   # a large file: live only
        for r in sets.to_dict("records"):
            cid = str(r.get("campaign_id"))
            if cid in ids and cid not in out:
                try:
                    po = json.loads(r.get("promoted_object") or "{}") or {}
                except (TypeError, ValueError):
                    po = {}
                cat = str(po.get("product_catalog_id") or "")
                if cat.isdigit():
                    out[cid] = cat
    return out


def hidden_by_us(root: Path) -> dict[str, dict]:
    """retailer_id -> the last row of outputs/act/catalog_hidden.jsonl, for products whose newest state is hidden."""
    p = Path(root).joinpath(*HIDDEN_LOG)
    last: dict[str, dict] = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("retailer_id"):
                last[str(r["retailer_id"])] = r
    return {k: v for k, v in last.items() if v.get("visibility") == "hidden"}


def products(root: Path) -> pd.DataFrame | None:
    return read(_meta(root) / PRODUCTS_FILE)


def delivery(root: Path) -> pd.DataFrame | None:
    return read(_meta(root) / DELIVERY_FILE)


def _incoming_inputs(root: Path, items: tuple[str, ...]) -> list[dict]:
    out = []
    for it in items:
        out += [(raw.get("input") or {}) for _, raw in meta_structure._incoming(root, it)]  # noqa: SLF001
    return out


# ------------------------------------------------------------------ plan

def _list_args(entity_id: str, flt: dict | None = None, limit: int = 100) -> dict:
    a = {"entity_id": str(entity_id), "fields": PRODUCT_FIELDS, "limit": limit}
    if flt:
        a["filter"] = json.dumps(flt)
    return a


def retailer_filter(ids: list[str]) -> dict:
    return {"or": [{"retailer_id": {"eq": str(r)}} for r in ids]}


def _asked(root: Path) -> tuple[set[str], set[str], set[str]]:
    """(retailer ids, product ids, catalogue ids) already asked in results saved to meta/incoming/."""
    rids, pids, cats = set(), set(), set()
    for a in _incoming_inputs(root, ("catalog_products", "catalog_lookup")):
        try:
            f = json.loads(a.get("filter") or "{}") if isinstance(a.get("filter"), str) else (a.get("filter") or {})
        except ValueError:
            f = {}
        found = [x.get("retailer_id", {}).get("eq") for x in (f.get("or") or []) if isinstance(x, dict)]
        if isinstance(f.get("retailer_id"), dict):
            found.append(f["retailer_id"].get("eq"))
        got = {str(x) for x in found if x}
        rids |= got
        if not got and a.get("entity_id"):
            pids.add(str(a["entity_id"]))
    for a in _incoming_inputs(root, ("catalog_snapshot",)):
        if a.get("entity_id"):
            cats.add(str(a["entity_id"]))
    return rids, pids, cats


def _fresh(root: Path, today: date) -> tuple[set[str], set[str]]:
    """(product ids, retailer ids) read from the catalogue today."""
    p = products(root)
    if p is None or p.empty:
        return set(), set()
    t = p[p.fetched_at.astype(str).str[:10] == str(today)]
    return set(t.product_id.astype(str)), set(t.retailer_id.astype(str))


def _snapshot_due(root: Path, catalog_id: str, today: date) -> bool:
    last = (_state(root).get("snapshot") or {}).get(catalog_id)
    if not last:
        return True
    try:
        return (today - date.fromisoformat(last)).days >= SNAPSHOT_DAYS
    except ValueError:
        return True


def plan_items(root: Path, account_id: str, today: date | None = None) -> list[dict]:
    """The nightly read-only calls for catalogue stock: delivery by product, our hidden products, the weekly snapshot."""
    root = Path(root)
    today = today or date.today()
    until = today - timedelta(days=1)
    since = until - timedelta(days=DELIVERY_DAYS - 1)
    camps = catalog_campaigns(root)
    items: list[dict] = []
    if camps and _state(root).get("delivery_until") != str(until):
        args = {"ad_account_id": str(account_id).removeprefix("act_"), "level": "ad", "time_increment": "1",
                "time_range": json.dumps({"since": str(since), "until": str(until)}), "fields": DELIVERY_FIELDS,
                "breakdowns": ["product_id"],
                "filtering": [{"field": "campaign.id", "operator": "IN", "value": sorted(camps)},
                              {"field": "amount_spent", "operator": "GREATER_THAN", "value": ["0"]}],
                "object_state": "live", "limit": SEARCH_LIMIT, "include_additional_context": False,
                "reporting_purpose": ["metric_lookup"], "advertiser_job": JOB}
        items.append({"item": "catalog_delivery", "tool": "ads_get_ad_entities", "args": args, "window": [str(since), str(until)],
                      "why": f"which catalogue products {len(camps)} live catalogue campaign(s) paid to show in the last "
                             f"{DELIVERY_DAYS} days (one call a day)"})
    cats = sorted(set(camps.values()))
    _, fresh_rids = _fresh(root, today)
    asked_r, _, asked_c = _asked(root)
    snap = [c for c in cats if _snapshot_due(root, c, today) and c not in asked_c]
    for i, c in enumerate(snap, start=1):
        items.append({"item": "catalog_snapshot", "part": i, "tool": "ads_catalog_list_products", "args": _list_args(c),
                      "window": [str(today), str(today)],
                      "why": "the whole catalogue, at most once a week: Meta product id to retailer id, name, page and "
                             "availability (follow page_info.after_cursor as cursor; save each page)"})
    hid = hidden_by_us(root)
    by_cat: dict[str, list[str]] = {}
    for rid, r in sorted(hid.items()):
        cat = str(r.get("catalog_id") or "")
        if cat.isdigit() and cat not in snap and rid not in fresh_rids and rid not in asked_r:
            by_cat.setdefault(cat, []).append(rid)
    part = meta_structure._next_part(root, "catalog_products")  # noqa: SLF001
    for cat, rids in by_cat.items():
        for chunk in meta_structure._chunks(rids, RETAILER_IDS_PER_CALL):  # noqa: SLF001
            items.append({"item": "catalog_products", "part": part, "tool": "ads_catalog_list_products",
                          "args": _list_args(cat, retailer_filter(chunk)), "window": [str(today), str(today)],
                          "why": f"{len(chunk)} product(s) we hid in the catalogue: are they back in stock?"})
            part += 1
    return items


def _delivered_ids(root: Path, today: date) -> dict[str, str]:
    """product id -> campaign id, from delivery results saved but not folded in yet, else the held file's window."""
    out: dict[str, str] = {}
    inc = meta_structure._incoming(root, "catalog_delivery")  # noqa: SLF001
    if inc:
        for _, raw in inc:
            for r in delivery_rows(raw):
                if r["product_id"]:
                    out.setdefault(r["product_id"], r["campaign_id"])
        return out
    d = delivery(root)
    if d is None or d.empty:
        return out
    lo = str(today - timedelta(days=DELIVERY_DAYS))
    d = d[d.date_start >= lo]
    for pid, cid in zip(d.product_id.astype(str), d.campaign_id.astype(str)):
        if pid:
            out.setdefault(pid, cid)
    return out


def followup_items(root: Path, account_id: str, today: date | None = None) -> list[dict]:
    """Catalogue rows for the products the delivery shows were shown, not read today and not asked yet."""
    root = Path(root)
    today = today or date.today()
    shown = _delivered_ids(root, today)
    if not shown:
        return []
    camps = catalog_campaigns(root)
    cats_all = set(camps.values())
    fresh_p, fresh_r = _fresh(root, today)
    asked_r, asked_p, asked_c = _asked(root)
    known = {}
    p = products(root)
    if p is not None and not p.empty:
        known = {str(a): (str(b), str(c)) for a, b, c in zip(p.product_id, p.retailer_id, p.catalog_id)}
    want_r: dict[str, list[str]] = {}
    want_p: list[tuple[str, str]] = []
    for pid, cid in sorted(shown.items()):
        cat = camps.get(cid) or (known.get(pid, ("", ""))[1]) or (next(iter(cats_all)) if len(cats_all) == 1 else "")
        if not cat or pid in fresh_p or pid in asked_p or cat in asked_c:
            continue
        rid = known.get(pid, ("", ""))[0]
        if rid:
            if rid not in fresh_r and rid not in asked_r:
                want_r.setdefault(cat, []).append(rid)
        else:
            want_p.append((pid, cat))
    items: list[dict] = []
    part = meta_structure._next_part(root, "catalog_lookup")  # noqa: SLF001
    for cat, rids in want_r.items():
        for chunk in meta_structure._chunks(sorted(set(rids)), RETAILER_IDS_PER_CALL):  # noqa: SLF001
            items.append({"item": "catalog_lookup", "part": part, "tool": "ads_catalog_list_products",
                          "args": _list_args(cat, retailer_filter(chunk)), "window": [str(today), str(today)],
                          "why": f"{len(chunk)} catalogue product(s) the ads showed this week: availability and page now"})
            part += 1
    if len(want_p) > MAX_ID_LOOKUPS:
        for cat in sorted({c for _, c in want_p} - asked_c):
            items.append({"item": "catalog_snapshot", "part": part, "tool": "ads_catalog_list_products", "args": _list_args(cat),
                          "window": [str(today), str(today)],
                          "why": f"{len(want_p)} shown products are new since the last catalogue snapshot: read it whole "
                                 "once (follow page_info.after_cursor as cursor)"})
            part += 1
    else:
        for pid, _cat in want_p:
            items.append({"item": "catalog_lookup", "part": part, "tool": "ads_catalog_list_products",
                          "args": _list_args(pid, None, 1), "window": [str(today), str(today)],
                          "why": "one product the ads showed this week that the catalogue snapshot does not know yet"})
            part += 1
    return items


# ------------------------------------------------------------------ ingest

def _num(v):
    from core.connect.meta_mcp import _num as n  # noqa: PLC0415
    return n(v)


def _fmt(v):
    from core.connect.meta_mcp import _fmt as f  # noqa: PLC0415
    return f(v)


def delivery_rows(raw: dict) -> list[dict]:
    from core.connect.meta_mcp import _entities  # noqa: PLC0415
    out = []
    for e in _entities(raw):
        pid, label = product_id_of(e.get("product_id"))
        out.append({"date_start": str(e.get("date_start") or "")[:10], "ad_id": str(e.get("id") or e.get("ad_id") or ""),
                    "ad_name": e.get("name") or "", "adset_id": str(e.get("adset_id") or ""),
                    "campaign_id": str(e.get("campaign_id") or ""), "product_id": pid, "product_label": label,
                    "spend": _fmt(_num(e.get("amount_spent"))), "impressions": _fmt(_num(e.get("impressions"))),
                    "link_clicks": _fmt(_num(e.get("link_click"))), "purchases": _fmt(_num(e.get("omni_purchase"))),
                    "purchase_value": _fmt(_num(e.get("omni_purchase_values")))})
    return out


def product_rows(raw: dict) -> list[dict]:
    """Every product dict in a list-products result, wherever the connector put the list."""
    r = meta_structure._result(raw)  # noqa: SLF001
    found: list[dict] = []

    def walk(x):
        if isinstance(x, str) and x.strip()[:1] in "[{":
            try:
                x = json.loads(x)
            except ValueError:
                return
        if isinstance(x, dict):
            if "retailer_id" in x and (x.get("product_id") or x.get("id")):
                found.append(x)
                return
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(r)
    return found


def _has_next(raw: dict) -> bool:
    r = meta_structure._result(raw)  # noqa: SLF001
    pi = r.get("page_info") or r.get("paging") or {}
    if isinstance(pi, str):
        try:
            pi = json.loads(pi)
        except ValueError:
            pi = {}
    if not isinstance(pi, dict):
        return False
    if "has_next_page" in pi:
        return bool(pi["has_next_page"])
    return bool(pi.get("next") or pi.get("after_cursor") and pi.get("has_more"))


def ingest(root: Path, groups: dict[str, list[dict]], today: date | None = None) -> dict:
    """Fold the catalogue results of one night into meta/product_delivery_daily.csv and meta/catalog_products.csv."""
    root = Path(root)
    today = today or date.today()
    meta = _meta(root)
    stats: dict = {}
    cat = _state(root)
    dl = groups.get("catalog_delivery") or []
    if dl:
        rows, windows, camps = [], [], set()
        for raw in dl:
            inp = raw.get("input") or {}
            win = inp.get("time_range")
            win = json.loads(win) if isinstance(win, str) else (win or {})
            if win.get("since"):
                windows.append((win["since"], win["until"]))
            for f in inp.get("filtering") or []:
                if isinstance(f, dict) and f.get("field") == "campaign.id":
                    camps |= {str(x) for x in f.get("value") or []}
            rows += [r for r in delivery_rows(raw) if r["product_id"] and r["ad_id"]]
        new = pd.DataFrame(rows, columns=DELIVERY_COLS).drop_duplicates(DELIVERY_KEY, keep="last")
        new = new[(pd.to_numeric(new.spend, errors="coerce").fillna(0) > 0) |
                  (pd.to_numeric(new.impressions, errors="coerce").fillna(0) > 0)]
        old = delivery(root)
        if old is not None and not old.empty and windows:
            lo, hi = min(w[0] for w in windows), max(w[1] for w in windows)
            drop = (old.date_start >= lo) & (old.date_start <= hi) & (old.campaign_id.isin(camps) if camps else True)
            old = old[~drop]
        out = pd.concat([old, new], ignore_index=True) if old is not None and not old.empty else new
        out = out.drop_duplicates(DELIVERY_KEY, keep="last").sort_values(DELIVERY_KEY, kind="stable")
        meta.mkdir(parents=True, exist_ok=True)
        tmp = meta / (DELIVERY_FILE + ".tmp")
        out[DELIVERY_COLS].to_csv(tmp, index=False)
        tmp.replace(meta / DELIVERY_FILE)
        if windows:
            cat["delivery_until"] = max(w[1] for w in windows)
        stats["catalog_delivery"] = {"rows": int(len(new)), "products": int(new.product_id.nunique()), "total": int(len(out))}
    prod_rows: list[dict] = []
    now = datetime.combine(today, datetime.now().time()).isoformat(timespec="seconds")
    snap_done: dict[str, bool] = {}
    for item in ("catalog_snapshot", "catalog_products", "catalog_lookup"):
        for raw in groups.get(item) or []:
            inp = raw.get("input") or {}
            ent = str(inp.get("entity_id") or "")
            for p in product_rows(raw):
                pid = str(p.get("product_id") or p.get("id") or "")
                prod_rows.append({"product_id": pid, "retailer_id": str(p.get("retailer_id") or ""),
                                  "catalog_id": ent if item != "catalog_lookup" or "filter" in inp else "",
                                  "name": p.get("name") or "", "url": p.get("url") or "",
                                  "availability": norm_availability(p.get("availability")),
                                  "visibility": str(p.get("visibility") or "").lower(),
                                  "price": str(p.get("price") or ""), "product_type": p.get("product_type") or "",
                                  "product_group_id": str((p.get("product_group") or {}).get("id") if isinstance(p.get("product_group"), dict)
                                                          else p.get("product_group_id") or ""),
                                  "fetched_at": now, "from_snapshot": "1" if item == "catalog_snapshot" else ""})
            if item == "catalog_snapshot" and ent:
                snap_done[ent] = snap_done.get(ent, False) or not _has_next(raw)
    if prod_rows:
        held = products(root)
        old_cat = {} if held is None or held.empty else dict(zip(held.product_id.astype(str), held.catalog_id.astype(str)))
        for r in prod_rows:
            if not r["catalog_id"]:
                r["catalog_id"] = old_cat.get(r["product_id"], "")
        stats["catalog_products"] = meta_structure._upsert(meta / PRODUCTS_FILE, prod_rows, "product_id", PRODUCT_COLS,  # noqa: SLF001
                                                           float_cols=set())
    for c, done in snap_done.items():
        if done:
            cat.setdefault("snapshot", {})[c] = str(today)
    if dl or prod_rows or snap_done:
        _save_state(root, cat)
    return stats
