"""AEO insights (PRD 24): what the AEO Query Board's answers mean for a D2C brand, and what to do next.

Builds on aeo_queries.py (the value questions and the three-AI runs). Everything here is read from answers already
saved in geo.json; nothing is made up and no model is called, except the weekly rerun, which reuses aeo_queries'
runner.

  1. Rivals. For you and every rival, the share of answers that name the brand and the share that pick it first,
     per AI and per stage. "You rank 3 of 6 brands" is the headline.
  2. What the AIs say about you. Every sentence that names you, tagged praise / concern / neutral by plain word
     lists, next to the open wrong facts the SEO desk found.
  3. Changes since the last run. Per question and AI: won, lost, a rival newly named, sites newly cited or dropped.
     The weekly rerun writes the same diff into the 9 a.m. brief.
  4. Outreach tracker. A drafted pitch per site to reach (the SEO desk's grounded pitch), a status, and on every
     rerun a check of whether answers that cite the site now name you.
  5. Campaigns. Group questions you are working on; compare how often you are named on them before and after the
     start date, against the questions left alone.
  6. Shopping-agent readiness. AI shopping agents read product facts from structured data, not prose. Sample product
     pages are checked for Product, Offer, price, stock, return policy, shipping, reviews, GTIN or SKU, brand, plus
     llms.txt and an open product feed, with the exact JSON-LD to add.
  7. Next moves. The three to five actions worth the most money, from all of the above.

Brand wall: no client names. Word lists live in core/templates/seo/aeo_value.json under "insights".
"""

from __future__ import annotations

import json
import re
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

from core.engine import aeo_queries, desk_common, seo_desk

_now = desk_common.now_iso
_clean = desk_common.clean_text
RULES = aeo_queries.RULES.get("insights") or {}
ENGINES = aeo_queries.ENGINES
STAGES = aeo_queries.STAGES
PITCH_STATUSES = ("drafted", "sent", "replied", "won", "dropped")
_TO_OUTREACH = {"drafted": "reviewed", "sent": "contacted", "replied": "contacted", "won": "featured", "dropped": "dismissed"}
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MAX_EVENTS = 200


# ------------------------------------------------------------------ the tracker file

def _path(root: Path) -> Path:
    return seo_desk._desk_dir(root) / "aeo_tracker.json"


def load(root: Path) -> dict:
    d = desk_common.read_json(_path(root), {}) or {}
    d.setdefault("settings", {})
    d["settings"].setdefault("weekly", {"on": False, "weekday": "mon", "engines": list(ENGINES)})
    d["settings"].setdefault("extra_rivals", [])
    d.setdefault("campaigns", [])
    d.setdefault("pitches", {})
    d.setdefault("events", [])
    d.setdefault("agent_ready", {})
    return d


def save(root: Path, d: dict) -> dict:
    d["updated_at"] = _now()
    desk_common.write_json(_path(root), d)
    return d


def log_event(root: Path, kind: str, text: str, ref: str = "", d: dict | None = None) -> dict:
    own = d is None
    d = d if d is not None else load(root)
    d["events"] = [{"at": _now(), "kind": kind, "text": _clean(text)[:300], "ref": ref}, *d["events"]][:MAX_EVENTS]
    if own:
        save(root, d)
    return d


# ------------------------------------------------------------------ brand names in answers

def _name_pattern(name: str) -> re.Pattern | None:
    n = re.sub(r"\s*\([^)]*\)", "", str(name or "")).strip()
    if len(n) < 2:
        return None
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(n).replace(r"\ ", r"[\s-]?") + r"(?![A-Za-z0-9])", re.I)


def brand_list(truth: dict, extra: list[str] | None = None) -> list[dict]:
    """You first, then the Brand Brain's rivals, then rivals the owner chose to track. Each has the regexes that find it."""
    out: list[dict] = []
    seen: set[str] = set()

    def add(name: str, you: bool, aliases=()):
        key = re.sub(r"[^a-z0-9]", "", str(name).lower())
        if not key or key in seen:
            return
        pats = [p for p in (_name_pattern(x) for x in [name, *aliases]) if p]
        if pats:
            seen.add(key)
            out.append({"name": re.sub(r"\s*\([^)]*\)", "", str(name)).strip() or name, "you": you, "patterns": pats})

    add(truth.get("brand_name") or "", True, [a for a in truth.get("aliases") or [] if isinstance(a, str) and len(a) >= 4])
    for c in truth.get("competitors") or []:
        nm = str(c.get("name") or "")
        paren = re.findall(r"\(([^)]+)\)", nm)
        add(nm, False, [p for p in paren if len(p) >= 3])
    for nm in extra or []:
        add(nm, False)
    return out


def _first_pos(text: str, pats: list[re.Pattern]) -> int:
    best = -1
    for p in pats:
        m = p.search(text)
        if m and (best < 0 or m.start() < best):
            best = m.start()
    return best


def _measured(geo: dict, prompts: list[dict]) -> list[tuple[dict, str, dict]]:
    """(prompt, engine, newest measured result) for every non-branded question."""
    latest = aeo_queries._latest_results(geo)
    out = []
    for p in prompts:
        if p.get("kind") == "branded":
            continue
        for e in ENGINES:
            r = latest.get((p["id"], e))
            if r and r.get("status") == "measured" and r.get("answer"):
                out.append((p, e, r))
    return out


# ------------------------------------------------------------------ 1. rivals

_STOP = set((RULES.get("not_brands") or []))


def share_of_voice(geo: dict, prompts: list[dict], truth: dict, extra: list[str] | None = None) -> dict:
    brands = brand_list(truth, extra)
    from core.engine import aeo_geo  # the GEO paper's position-weighted share of the answer
    rows = {b["name"]: {"name": b["name"], "you": b["you"], "named": 0, "first": 0, "value_named": 0, "share_sum": 0.0,
                        "by_engine": {e: {"asked": 0, "named": 0, "first": 0} for e in ENGINES},
                        "by_stage": {s: {"asked": 0, "named": 0} for s in STAGES}} for b in brands}
    meas = _measured(geo, prompts)
    value_total = 0
    for p, e, r in meas:
        text = str(r.get("answer") or "")
        pos = {b["name"]: _first_pos(text, b["patterns"]) for b in brands}
        hits = {k: v for k, v in pos.items() if v >= 0}
        first = min(hits, key=hits.get) if hits else None
        share = aeo_geo.answer_share(text, brands) if hits else {}
        st = p.get("stage") if p.get("stage") in STAGES else "explore"
        value_total += p.get("value") or 0
        for b in brands:
            row = rows[b["name"]]
            row["by_engine"][e]["asked"] += 1
            row["by_stage"][st]["asked"] += 1
            row["share_sum"] += share.get(b["name"], 0.0)
            if b["name"] in hits:
                row["named"] += 1
                row["value_named"] += p.get("value") or 0
                row["by_engine"][e]["named"] += 1
                row["by_stage"][st]["named"] += 1
            if b["name"] == first:
                row["first"] += 1
                row["by_engine"][e]["first"] += 1
    n = len(meas)
    out = []
    for row in rows.values():
        row["named_pct"] = round(100 * row["named"] / n) if n else 0
        row["first_pct"] = round(100 * row["first"] / n) if n else 0
        row["value_pct"] = round(100 * row["value_named"] / value_total) if value_total else 0
        row["answer_share_pct"] = round(100 * row.pop("share_sum") / n, 1) if n else 0.0
        out.append(row)
    out.sort(key=lambda r: (-r["first"], -r["named"], r["name"]))
    you = next((i for i, r in enumerate(out) if r["you"]), None)
    # Other brands the answers keep naming that are not tracked yet: offered as "track this rival".
    tracked = {re.sub(r"[^a-z0-9]", "", b["name"].lower()) for b in brands}
    places = {c.lower() for c in aeo_queries._all_cities()} | {a.lower() for a in (RULES.get("not_brands") or [])}
    seen: dict[str, int] = {}
    for p, e, r in meas:
        for nm in set(r.get("competitors_mentioned") or []):
            key = re.sub(r"[^a-z0-9]", "", nm.lower())
            words = nm.lower().split()
            if not key or key in tracked or nm.lower() in places or nm.lower() in _STOP or (words and words[0] in _STOP):
                continue
            if any(key in t or t in key for t in tracked if len(t) >= 5):
                continue
            seen[nm] = seen.get(nm, 0) + 1
    disc = [{"name": k, "answers": v} for k, v in sorted(seen.items(), key=lambda kv: -kv[1]) if v >= 3][:12]
    return {"answers": n, "brands": out, "rank": (you + 1) if you is not None else None, "of": len(out), "discovered": disc}


def track_rival(root: Path, name: str, remove: bool = False) -> dict:
    name = _clean(name)[:60]
    if not name:
        raise ValueError("Give the rival's name.")
    d = load(root)
    cur = [x for x in d["settings"]["extra_rivals"] if x.lower() != name.lower()]
    if not remove:
        cur.append(name)
    d["settings"]["extra_rivals"] = cur[:20]
    log_event(root, "rival", f"{'Stopped tracking' if remove else 'Now tracking'} {name}", d=d)
    save(root, d)
    return {"ok": True, "extra_rivals": d["settings"]["extra_rivals"]}


# ------------------------------------------------------------------ 2. what the AIs say about you

def _sentences(text: str) -> list[str]:
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    t = re.sub(r"[*_#`>]+", "", t)
    parts = re.split(r"(?<=[.!?])\s+|\n+", t)
    return [p.strip(" -•\t") for p in parts if len(p.strip()) > 20]


def _tone(s: str) -> str:
    low = s.lower()
    bad = sum(1 for w in RULES.get("concern_words") or [] if w in low)
    good = sum(1 for w in RULES.get("praise_words") or [] if w in low)
    if bad > good:
        return "concern"
    if good:
        return "praise"
    return "neutral"


def perception(geo: dict, prompts: list[dict], truth: dict) -> dict:
    me = brand_list(truth)[:1]
    lines = []
    if me:
        for p, e, r in _measured(geo, prompts):
            for s in _sentences(str(r.get("answer") or "")):
                if _first_pos(s, me[0]["patterns"]) >= 0:
                    lines.append({"engine": e, "query": p["query"], "stage": p.get("stage"), "text": s[:360], "tone": _tone(s)})
    seen, uniq = set(), []
    for ln in lines:
        k = ln["text"].lower()[:120]
        if k not in seen:
            seen.add(k)
            uniq.append(ln)
    order = {"concern": 0, "praise": 1, "neutral": 2}
    uniq.sort(key=lambda x: order[x["tone"]])
    wrong = [w for w in geo.get("wrong_facts") or [] if w.get("status", "open") == "open"]
    return {"lines": uniq[:60], "praise": sum(1 for x in uniq if x["tone"] == "praise"),
            "concern": sum(1 for x in uniq if x["tone"] == "concern"), "neutral": sum(1 for x in uniq if x["tone"] == "neutral"),
            "wrong_facts": [{"id": w.get("id"), "engine": w.get("engine"), "claim": w.get("claim") or w.get("text") or w.get("evidence"),
                             "truth": w.get("truth") or w.get("expected"), "severity": w.get("severity"), "query": w.get("query")}
                            for w in wrong][:20]}


# ------------------------------------------------------------------ 3. changes since the last run

def _history(geo: dict) -> dict[tuple[str, str], list[dict]]:
    """Measured answers per (question, AI), newest first, one per run."""
    out: dict[tuple[str, str], list[dict]] = {}
    for run in geo.get("runs") or []:
        for r in run.get("results") or []:
            if r.get("status") != "measured":
                continue
            k = (r.get("query_id"), r.get("engine"))
            lst = out.setdefault(k, [])
            if not lst or lst[-1].get("_run") != run.get("id"):
                lst.append({**r, "_run": run.get("id"), "_at": r.get("collected_at") or run.get("created_at")})
    return out


def _sites(r: dict) -> set[str]:
    return {s for s in (aeo_queries._site_of(c) for c in r.get("citations") or []) if s}


def changes(geo: dict, prompts: list[dict], truth: dict) -> dict:
    hist = _history(geo)
    brands = brand_list(truth)
    rivals = [b for b in brands if not b["you"]]
    by_id = {p["id"]: p for p in prompts if p.get("kind") != "branded"}
    won, lost, new_rivals = [], [], []
    now_sites: dict[str, int] = {}
    then_sites: dict[str, int] = {}
    prev_at = None
    compared = 0
    for (qid, e), lst in hist.items():
        p = by_id.get(qid)
        if not p or len(lst) < 2:
            continue
        cur, prev = lst[0], lst[1]
        compared += 1
        prev_at = max(prev_at or "", str(prev.get("_at") or ""))
        row = {"id": qid, "query": p["query"], "engine": e, "stage": p.get("stage"), "value": p.get("value") or 0}
        if cur.get("brand_mentioned") and not prev.get("brand_mentioned"):
            won.append(row)
        elif prev.get("brand_mentioned") and not cur.get("brand_mentioned"):
            lost.append(row)
        ct, pt = str(cur.get("answer") or ""), str(prev.get("answer") or "")
        fresh = [b["name"] for b in rivals if _first_pos(ct, b["patterns"]) >= 0 and _first_pos(pt, b["patterns"]) < 0]
        if fresh:
            new_rivals.append({**row, "names": fresh})
        for s in _sites(cur):
            now_sites[s] = now_sites.get(s, 0) + 1
        for s in _sites(prev):
            then_sites[s] = then_sites.get(s, 0) + 1
    added = sorted((s for s in now_sites if s not in then_sites), key=lambda s: -now_sites[s])[:12]
    dropped = sorted((s for s in then_sites if s not in now_sites), key=lambda s: -then_sites[s])[:12]
    for lst in (won, lost, new_rivals):
        lst.sort(key=lambda x: -x["value"])
    if not compared:
        summary = "One run so far. The next run shows what changed."
    else:
        bits = [f"won {len(won)}", f"lost {len(lost)}"]
        if new_rivals:
            bits.append(f"a rival newly named in {len(new_rivals)}")
        summary = f"Since the run before: {', '.join(bits)} of {compared} answers compared."
    return {"compared": compared, "since": prev_at or None, "won": won[:25], "lost": lost[:25], "new_rivals": new_rivals[:25],
            "sites_added": [{"site": s, "answers": now_sites[s]} for s in added],
            "sites_dropped": [{"site": s, "answers": then_sites[s]} for s in dropped], "summary": summary}


# ------------------------------------------------------------------ 4. outreach tracker

def _best_url(site_row: dict) -> str:
    urls = [u.get("url") for u in site_row.get("urls") or [] if u.get("url")]
    return urls[0] if urls else f"https://{site_row['site']}/"


def _site_named(geo: dict, prompts: list[dict], site: str) -> dict:
    """Of the newest answers that cite `site`, how many name you."""
    asked = named = 0
    for p, e, r in _measured(geo, prompts):
        if site in _sites(r):
            asked += 1
            named += 1 if r.get("brand_mentioned") else 0
    return {"answers": asked, "named": named}


def pitch_site(root: Path, site: str, url: str = "") -> dict:
    root = Path(root)
    site = desk_common.normalize_host(site)
    if not site:
        raise ValueError("Pick a site.")
    truth = seo_desk._brand_truth(root)
    geo = seo_desk._load_geo_state(root)
    prompts = geo.get("prompts") or []
    row = next((s for s in aeo_queries.source_table(geo, prompts, truth)["sites"] if s["site"] == site), None)
    target = url or (_best_url(row) if row else f"https://{site}/")
    res = seo_desk.upsert_outreach_draft(root, target, prepare_pitch=True)
    rec = res["outreach"]
    if row and row.get("queries"):
        # Ground the pitch in the questions this site controls, not a generic line.
        qs = [q["query"] for q in row["queries"] if not q.get("you_named")][:3] or [row["queries"][0]["query"]]
        if not rec.get("user_edited"):
            rec = seo_desk.upsert_outreach_draft(root, target, prepare_pitch=False, patch={"notes": "Questions this site shapes: " + "; ".join(qs)})["outreach"]
    d = load(root)
    cur = d["pitches"].get(site) or {}
    d["pitches"][site] = {**cur, "site": site, "url": target, "outreach_id": rec.get("id"), "status": cur.get("status") or "drafted",
                          "drafted_at": cur.get("drafted_at") or _now(), "baseline": cur.get("baseline") or _site_named(geo, prompts, site)}
    log_event(root, "pitch", f"Drafted a pitch for {site}", site, d=d)
    save(root, d)
    return {"ok": True, "pitch": d["pitches"][site], "outreach": rec}


def update_pitch(root: Path, site: str, *, status: str = "", contact: str = "", email: str = "", subject=None, body=None,
                 note: str = "") -> dict:
    root = Path(root)
    site = desk_common.normalize_host(site)
    d = load(root)
    p = d["pitches"].get(site)
    if not p:
        raise ValueError("Draft a pitch for this site first.")
    patch: dict = {}
    if status:
        if status not in PITCH_STATUSES:
            raise ValueError(f"Status must be one of: {', '.join(PITCH_STATUSES)}")
        p["status"] = status
        p[f"{status}_at"] = _now()
        patch["status"] = _TO_OUTREACH[status]
        if status == "sent":
            geo = seo_desk._load_geo_state(root)
            p["baseline"] = _site_named(geo, geo.get("prompts") or [], site)
    if contact:
        patch["contact_name"] = contact
    if email:
        patch["contact_email"] = email
    if subject is not None:
        patch["subject"] = subject
    if body is not None:
        patch["body"] = body
    if note:
        patch["notes"] = note
    rec = None
    if patch:
        rec = seo_desk.upsert_outreach_draft(root, p["url"], prepare_pitch=False, patch=patch)["outreach"]
    if status:
        log_event(root, "pitch", f"{site}: marked {status}", site, d=d)
    save(root, d)
    return {"ok": True, "pitch": p, "outreach": rec}


def pitch_rows(root: Path, geo: dict, prompts: list[dict], d: dict | None = None) -> list[dict]:
    d = d or load(root)
    out_by_id = {o.get("id"): o for o in geo.get("outreach") or []}
    rows = []
    for site, p in d["pitches"].items():
        now = _site_named(geo, prompts, site)
        base = p.get("baseline") or {"answers": 0, "named": 0}
        rec = out_by_id.get(p.get("outreach_id")) or {}
        moved = None
        if p.get("status") in ("sent", "replied", "won") and now["answers"]:
            moved = now["named"] - base.get("named", 0)
        rows.append({**p, "now": now, "moved": moved, "subject": rec.get("subject", ""), "body": rec.get("body", ""),
                     "contact_name": rec.get("contact_name", ""), "contact_email": rec.get("contact_email", ""),
                     "notes": rec.get("notes", "")})
    order = {s: i for i, s in enumerate(PITCH_STATUSES)}
    rows.sort(key=lambda r: (order.get(r.get("status"), 9), r.get("site")))
    return rows


# ------------------------------------------------------------------ 5. campaigns

def save_campaign(root: Path, *, name: str = "", query_ids=None, note: str = "", campaign_id: str = "",
                  delete: bool = False, start: str = "") -> dict:
    root = Path(root)
    d = load(root)
    if delete:
        d["campaigns"] = [c for c in d["campaigns"] if c.get("id") != campaign_id]
        save(root, d)
        return {"ok": True, "campaigns": d["campaigns"]}
    ids = [str(x) for x in (query_ids or []) if x]
    c = next((c for c in d["campaigns"] if c.get("id") == campaign_id), None) if campaign_id else None
    if c is None:
        if not _clean(name):
            raise ValueError("Name the campaign.")
        if not ids:
            raise ValueError("Pick at least one question for the campaign.")
        runs = seo_desk._load_geo_state(root).get("runs") or []
        # Runs newer than this one count as "after"; the start date is only the fallback once that run is pruned.
        c = {"id": desk_common.new_id("cmp"), "created_at": _now(), "start": start or _now(),
             "base_run": (runs[0] or {}).get("id") if runs and not start else ""}
        d["campaigns"].insert(0, c)
        log_event(root, "campaign", f"Started campaign '{_clean(name)}' on {len(ids)} questions", c["id"], d=d)
    if name:
        c["name"] = _clean(name)[:80]
    if ids:
        c["query_ids"] = ids[:50]
    if note:
        c["note"] = _clean(note)[:400]
    if start:
        c["start"] = start
    save(root, d)
    return {"ok": True, "campaign": c}


def campaign_stats(geo: dict, prompts: list[dict], c: dict) -> dict:
    hist = _history(geo)
    ids = set(c.get("query_ids") or [])
    neutral = {p["id"] for p in prompts if p.get("kind") != "branded"}
    start = str(c.get("start") or "")
    order = {r.get("id"): i for i, r in enumerate(geo.get("runs") or [])}  # 0 = newest
    base = order.get(c.get("base_run")) if c.get("base_run") else None

    def is_after(r: dict) -> bool:
        if base is not None and r.get("_run") in order:
            return order[r["_run"]] < base
        return str(r.get("_at") or "") > start

    def rate(group: set[str], after: bool) -> dict:
        n = k = 0
        for (qid, e), lst in hist.items():
            if qid not in group:
                continue
            pick = next((r for r in lst if is_after(r) == after), None)
            if pick:
                n += 1
                k += 1 if pick.get("brand_mentioned") else 0
        return {"answers": n, "named": k, "pct": round(100 * k / n) if n else None}

    others = neutral - ids
    return {"in": {"before": rate(ids, False), "after": rate(ids, True)},
            "out": {"before": rate(others, False), "after": rate(others, True)}}


# ------------------------------------------------------------------ 6. shopping-agent readiness

AGENT_FIELDS = (
    ("product", "Product markup", "A Product node, so agents know this page sells one thing."),
    ("price", "Price and currency", "offers.price and offers.priceCurrency."),
    ("availability", "In stock or not", "offers.availability (InStock / OutOfStock)."),
    ("id", "SKU or GTIN", "sku, gtin, gtin13 or mpn, so an agent can match the item across sites."),
    ("brand", "Brand", "brand.name set to your brand."),
    ("images", "Images", "image with at least one full-size photo URL."),
    ("returns", "Return policy", "offers.hasMerchantReturnPolicy (or on the Organization): days and how."),
    ("shipping", "Shipping", "offers.shippingDetails: cost and delivery time to your country."),
    ("reviews", "Ratings", "aggregateRating with ratingValue and reviewCount, when you have reviews."),
    ("description", "Plain description", "description with material, size and care, not only a slogan."),
)


def _product_urls(fetch, base: str, limit: int) -> list[str]:
    from core.engine import seo_launch
    r = fetch(base + "/sitemap.xml", method="GET")
    kind, items = seo_launch._xml_locs(seo_launch._text(r))
    urls: list[str] = []
    if kind == "index":
        prod_maps = [u for u, _ in items if "product" in u.lower()]
        for k in (prod_maps or [u for u, _ in items])[:3]:
            _, its = seo_launch._xml_locs(seo_launch._text(fetch(k, method="GET")))
            # A sitemap named for products lists product pages whatever their address looks like.
            urls += [u for u, _ in its] if k in prod_maps else [u for u, _ in its if "/products/" in u or "product" in u.lower()]
            if len(urls) >= limit * 4:
                break
    else:
        urls = [u for u, _ in items if "/products/" in u or "product" in u.lower()]
    if not urls:
        return []
    step = max(1, len(urls) // limit)
    return urls[::step][:limit]


def _grade_product(nodes: list[dict], brand: str) -> dict:
    prod = next((n for n in nodes if "Product" in {str(t) for t in (n.get("@type") if isinstance(n.get("@type"), list) else [n.get("@type")])}), None)
    if not prod:
        return {k: False for k, _, _ in AGENT_FIELDS}
    offers = prod.get("offers") or {}
    offers = offers[0] if isinstance(offers, list) and offers else offers
    if isinstance(offers, dict) and isinstance(offers.get("offers"), list) and offers["offers"]:
        offers = {**offers, **offers["offers"][0]}
    offers = offers if isinstance(offers, dict) else {}
    org_returns = any(n.get("hasMerchantReturnPolicy") for n in nodes if n is not prod)
    b = prod.get("brand")
    bname = b.get("name") if isinstance(b, dict) else b
    desc = str(prod.get("description") or "")
    return {
        "product": True,
        "price": bool((offers.get("price") or offers.get("lowPrice")) and offers.get("priceCurrency")),
        "availability": bool(offers.get("availability")),
        "id": bool(prod.get("sku") or prod.get("gtin") or prod.get("gtin13") or prod.get("gtin12") or prod.get("mpn")),
        "brand": bool(bname),
        "images": bool(prod.get("image")),
        "returns": bool(offers.get("hasMerchantReturnPolicy") or prod.get("hasMerchantReturnPolicy") or org_returns),
        "shipping": bool(offers.get("shippingDetails")),
        "reviews": bool(prod.get("aggregateRating")),
        "description": len(desc) >= 120,
    }


def agent_ready_check(root: Path, fetcher=None, sample: int = 5) -> dict:
    """Read sample product pages and grade the facts a shopping agent needs. Read only."""
    from core.engine import seo_launch
    root = Path(root)
    fetch = fetcher or seo_launch.http_fetch
    truth = seo_desk._brand_truth(root)
    store = (truth.get("store_url") or "").rstrip("/")
    if not store:
        raise ValueError("No store address in the Brand Brain. Add the store domain first.")
    base = seo_launch._follow(fetch, store + "/")["final"].rstrip("/")
    urls = _product_urls(fetch, base, sample)
    if not urls:
        raise ValueError("Could not find product pages in the store's sitemap. Check that /sitemap.xml lists them.")
    pages = []
    platform = ""
    for u in urls:
        r = fetch(u, method="GET")
        html = seo_launch._text(r) if int(r.get("status") or 0) == 200 else ""
        platform = platform or _platform(html)
        pages.append({"url": u, "status": int(r.get("status") or 0), "fields": _grade_product(seo_launch._json_ld(html), truth.get("brand_name") or ""),
                      "js_only": bool(html) and "ld+json" not in html and ("__NEXT_DATA__" in html or "id=\"root\"" in html or "id=\"__nuxt\"" in html)})
    llms = fetch(base + "/llms.txt", method="GET")
    feed = fetch(base + "/products.json?limit=1", method="GET")
    fields = []
    for key, label, need in AGENT_FIELDS:
        have = sum(1 for p in pages if p["fields"].get(key))
        fields.append({"id": key, "label": label, "need": need, "pages": have, "of": len(pages),
                       "status": "pass" if pages and have == len(pages) else ("warn" if have else "fail")})
    extras = [
        {"id": "llms", "label": "llms.txt", "need": "A short plain-text map of your store for AI readers at /llms.txt.",
         "status": "pass" if int(llms.get("status") or 0) == 200 and len(llms.get("body") or b"") > 40 else "warn"},
        {"id": "feed", "label": "Open product feed", "need": "A public product list agents can read (on Shopify, /products.json).",
         "status": "pass" if int(feed.get("status") or 0) == 200 and b"products" in (feed.get("body") or b"")[:200] else "warn"},
    ]
    ok = sum(1 for f in fields if f["status"] == "pass") + sum(1 for x in extras if x["status"] == "pass")
    res = {"checked_at": _now(), "base": base, "pages": pages, "fields": fields, "extras": extras,
           "score": round(100 * ok / (len(fields) + len(extras))), "platform": platform or "other",
           "js_only": sum(1 for p in pages if p.get("js_only")),
           "fix": agent_fix_pack(truth, base, fields, extras, platform or "other")}
    d = load(root)
    d["agent_ready"] = res
    log_event(root, "agent", f"Shopping-agent check: {res['score']} of 100 on {len(pages)} product pages", d=d)
    save(root, d)
    return {"ok": True, **res}


def _platform(html: str) -> str:
    if "cdn.shopify.com" in html or "Shopify.theme" in html:
        return "shopify"
    if "__NEXT_DATA__" in html or "/_next/" in html:
        return "nextjs"
    if "woocommerce" in html.lower():
        return "woocommerce"
    if "Magento" in html or "mage/" in html:
        return "magento"
    return ""


def _days_from_policy(truth: dict) -> int | None:
    for t in truth.get("policy_texts") or []:
        s = str(t if isinstance(t, str) else (t.get("text") if isinstance(t, dict) else ""))
        m = re.search(r"(\d{1,2})[\s-]*days?\b[^.]{0,40}(return|exchange|refund)|(return|exchange|refund)[^.]{0,40}?(\d{1,2})[\s-]*days?", s, re.I)
        if m:
            return int(m.group(1) or m.group(4))
    return None


_SHOPIFY_VALUES = {
    "name": "{{ product.title | escape }}", "description": "{{ product.description | strip_html | escape | truncate: 600 }}",
    "image": "{{ product.featured_image | image_url: width: 1200 }}", "sku": "{{ product.selected_or_first_available_variant.sku }}",
    "gtin13": "{{ product.selected_or_first_available_variant.barcode }}",
    "price": "{{ product.selected_or_first_available_variant.price | divided_by: 100.0 }}", "currency": "{{ cart.currency.iso_code }}",
    "availability": "{% if product.available %}https://schema.org/InStock{% else %}https://schema.org/OutOfStock{% endif %}",
    "url": "{{ shop.url }}{{ product.url }}",
}
_GENERIC_VALUES = {
    "name": "<product name>", "description": "<material, size, care, in plain words>", "image": "<full-size image URL>",
    "sku": "<SKU>", "gtin13": "<barcode, if you have one>", "price": "<price, digits only>", "currency": "<ISO currency>",
    "availability": "https://schema.org/InStock", "url": "<product URL>",
}
_WHERE = {
    "shopify": "Shopify: Online Store > Themes > Edit code > sections/main-product.liquid (or snippets/product-schema). Replace the existing Product JSON-LD block.",
    "nextjs": "Your product pages are built with Next.js and the raw HTML has no product markup, so agents that do not run JavaScript see no facts. "
              "Render this in the product page's server-side <head> (generateMetadata or a server component), filled from the same product data the page uses.",
    "woocommerce": "WooCommerce: your SEO plugin's Product schema settings (Yoast / Rank Math), or the theme's single-product template.",
    "magento": "Magento: the product view layout (catalog_product_view.xml) or your schema extension's settings.",
    "other": "Put this in the <head> of every product page, in the HTML the server sends (not added later by JavaScript), filled per product.",
}


def agent_fix_pack(truth: dict, base: str, fields: list[dict], extras: list[dict], platform: str = "shopify") -> list[dict]:
    """Exact snippets for what failed, written for the store's platform."""
    v = _SHOPIFY_VALUES if platform == "shopify" else _GENERIC_VALUES
    missing = {f["id"] for f in fields if f["status"] != "pass"} | {x["id"] for x in extras if x["status"] != "pass"}
    out = []
    country = "IN" if str(truth.get("currency") or "").upper() == "INR" else ""
    cur = str(truth.get("currency") or "USD").upper()
    if missing & {"returns", "shipping", "price", "availability", "id", "brand", "product"}:
        days = _days_from_policy(truth)
        offer = {"@type": "Offer", "price": v["price"], "priceCurrency": v["currency"] if platform == "shopify" else cur,
                 "availability": v["availability"], "url": v["url"]}
        if "returns" in missing:
            offer["hasMerchantReturnPolicy"] = {
                "@type": "MerchantReturnPolicy", "applicableCountry": country or "<country code>",
                "returnPolicyCategory": "https://schema.org/MerchantReturnFiniteReturnWindow" if days else "https://schema.org/MerchantReturnNotPermitted",
                **({"merchantReturnDays": days} if days else {}),
                "returnMethod": "https://schema.org/ReturnByMail", "returnFees": "https://schema.org/FreeReturn"}
        if "shipping" in missing:
            offer["shippingDetails"] = {
                "@type": "OfferShippingDetails",
                "shippingRate": {"@type": "MonetaryAmount", "value": "0", "currency": cur},
                "shippingDestination": {"@type": "DefinedRegion", "addressCountry": country or "<country code>"},
                "deliveryTime": {"@type": "ShippingDeliveryTime",
                                 "handlingTime": {"@type": "QuantitativeValue", "minValue": 1, "maxValue": 3, "unitCode": "DAY"},
                                 "transitTime": {"@type": "QuantitativeValue", "minValue": 2, "maxValue": 5, "unitCode": "DAY"}}}
        prod = {"@context": "https://schema.org", "@type": "Product", "name": v["name"], "description": v["description"],
                "image": v["image"], "sku": v["sku"], "gtin13": v["gtin13"],
                "brand": {"@type": "Brand", "name": truth.get("brand_name") or "<brand>"}, "offers": offer}
        out.append({"id": "product_jsonld", "title": "Product markup with price, stock, returns and shipping",
                    "where": _WHERE.get(platform, _WHERE["other"]) + " Check the numbers in the return and shipping parts against your real policy before saving.",
                    "code": '<script type="application/ld+json">\n' + json.dumps(prod, indent=2, ensure_ascii=False) + "\n</script>"})
    if "llms" in missing:
        lines = [f"# {truth.get('brand_name') or 'Brand'}", "", f"> {_clean(truth.get('elevator_pitch') or '')[:400]}", "",
                 "## Shop", f"- [All products]({base}/collections/all)", f"- [Best sellers]({base}/collections/best-sellers)", "",
                 "## Policies", f"- [Shipping]({base}/policies/shipping-policy)", f"- [Returns]({base}/policies/refund-policy)",
                 f"- [Contact]({base}/pages/contact)"]
        out.append({"id": "llms_txt", "title": "llms.txt", "where": ("Shopify cannot serve a root file directly: add a URL redirect from /llms.txt "
                    "to a page or file that holds this text (Online Store > Navigation > URL redirects), or host it on your CDN.") if platform == "shopify"
                    else "Save this as llms.txt at the root of the site (for Next.js, in the public/ folder). Fix the links to match your real pages.",
                    "code": "\n".join(lines)})
    return out


# ------------------------------------------------------------------ 7. weekly rerun and the brief

def set_weekly(root: Path, *, on: bool, weekday: str = "mon", engines=None) -> dict:
    d = load(root)
    wd = weekday if weekday in WEEKDAYS else "mon"
    eng = [e for e in (engines or ENGINES) if e in ENGINES] or list(ENGINES)
    d["settings"]["weekly"] = {"on": bool(on), "weekday": wd, "engines": eng}
    log_event(root, "weekly", f"Weekly rerun {'on, every ' + wd.title() if on else 'off'}", d=d)
    save(root, d)
    return {"ok": True, "weekly": d["settings"]["weekly"]}


def weekly_due(root: Path, now: datetime | None = None) -> bool:
    d = load(root)
    w = d["settings"]["weekly"]
    if not w.get("on"):
        return False
    now = now or datetime.now()
    if WEEKDAYS[now.weekday()] != w.get("weekday", "mon") or now.hour < 6:
        return False
    last = str(d.get("last_auto_run_at") or "")
    return not last.startswith(now.strftime("%Y-%m-%d")) and (not last or last < (now - timedelta(days=5)).isoformat())


def run_weekly_if_due(root: Path, now: datetime | None = None, asker=None) -> dict:
    """Called by the always-on tick. Skips AIs that failed every answer last time (a spent key) so a run is not wasted."""
    root = Path(root)
    if not weekly_due(root, now):
        return {"ok": True, "ran": False}
    d = load(root)
    job = aeo_queries.job_status(root)
    if job.get("state") == "running":
        return {"ok": True, "ran": False, "why": "A run is already going."}
    bad = {e for e, v in (job.get("by_engine") or {}).items() if v.get("total") and v.get("errors", 0) >= v["total"]}
    engines = [e for e in d["settings"]["weekly"]["engines"] if e not in bad]
    d["last_auto_run_at"] = (now or datetime.now()).isoformat(timespec="seconds")
    save(root, d)
    try:
        j = aeo_queries.start_run(root, engines=engines or None, asker=asker, wait=asker is not None)
    except ValueError as exc:
        log_event(root, "weekly", f"Weekly rerun could not start: {exc}")
        return {"ok": False, "ran": False, "why": str(exc)}
    log_event(root, "weekly", f"Weekly rerun started on {', '.join(aeo_queries.ENGINE_NAMES[e] for e in j.get('engines') or [])}")
    return {"ok": True, "ran": True, "job": j}


def brief_lines(root: Path) -> list[str]:
    """Two to four plain lines for the morning brief, only when a run finished in the last 36 hours."""
    root = Path(root)
    geo = seo_desk._load_geo_state(root)
    runs = geo.get("runs") or []
    if not runs:
        return []
    try:
        at = datetime.fromisoformat(str(runs[0].get("created_at"))[:19])
    except ValueError:
        return []
    if datetime.now() - at > timedelta(hours=36):
        return []
    truth = seo_desk._brand_truth(root)
    prompts = geo.get("prompts") or []
    ch = changes(geo, prompts, truth)
    sov = share_of_voice(geo, prompts, truth, load(root)["settings"]["extra_rivals"])
    you = next((b for b in sov["brands"] if b["you"]), None)
    lines = []
    if you and sov["answers"]:
        lines.append(f"AI answers: named in {you['named_pct']}%, picked first in {you['first_pct']}%. You rank {sov['rank']} of {sov['of']} brands.")
    if ch["compared"]:
        lines.append(ch["summary"])
        if ch["lost"]:
            top = ch["lost"][0]
            lines.append(f"Biggest loss: \"{top['query']}\" on {aeo_queries.ENGINE_NAMES[top['engine']]}.")
        if ch["sites_added"]:
            lines.append("Newly cited sites: " + ", ".join(s["site"] for s in ch["sites_added"][:3]) + ".")
    return lines


def publish_queue(root: Path) -> dict:
    """Leave the run's changes for the morning brief (core/alwayson/comms.py reads outputs/<desk>/owner_queue.json).
    The file is rewritten each time, and empty once the run is more than 36 hours old, so nothing repeats for days."""
    root = Path(root)
    lines = brief_lines(root)
    geo = seo_desk._load_geo_state(root)
    run_id = ((geo.get("runs") or [{}])[0] or {}).get("id") or "none"
    items = []
    if lines:
        items.append({"id": f"aeo_{run_id}", "title": "What AI assistants said about you this week", "why": " ".join(lines),
                      "needs_yes": False, "facts": {"lines": lines},
                      "rubric": {"revenue": 5, "cost": 2, "brand": 7, "confidence": 7, "urgency": 3}})
    desk_common.write_json(desk_common.desk_dir(root, "aeo") / "owner_queue.json", {"agent": "AEO board", "items": items})
    return {"ok": True, "items": items}


def tick(root: Path) -> dict:
    """The always-on watcher calls this every 15 minutes: start the weekly rerun when due, refresh the brief item."""
    out = run_weekly_if_due(root)
    publish_queue(root)
    return out


# ------------------------------------------------------------------ next moves and the screen's one read

def next_moves(sources: dict, ch: dict, perc: dict, agent: dict, sov: dict, pitches: list[dict]) -> list[dict]:
    moves = []
    pitched = {p["site"] for p in pitches}
    for s in [s for s in sources.get("sites") or [] if s.get("reachable") and s["site"] not in pitched][:2]:
        if s.get("value_missing"):
            moves.append({"kind": "reach", "value": s["value_missing"], "title": f"Get onto {s['site']}",
                          "why": f"Cited in {s['query_count']} answers; you are missing from {s['missing_count']}. {s['kind_label']}.",
                          "go": {"tab": "sites", "site": s["site"]}})
    for w in (perc.get("wrong_facts") or [])[:1]:
        moves.append({"kind": "fact", "value": 80, "title": "Correct a wrong fact an AI repeats",
                      "why": _clean(str(w.get("claim") or ""))[:160], "go": {"tab": "voice"}})
    for row in (ch.get("lost") or [])[:1]:
        moves.append({"kind": "lost", "value": row["value"], "title": f"Win back \"{row['query']}\"",
                      "why": f"{aeo_queries.ENGINE_NAMES[row['engine']]} named you last run and not this one.", "go": {"tab": "changes"}})
    fails = [f for f in (agent.get("fields") or []) if f["status"] == "fail"]
    if fails:
        moves.append({"kind": "agent", "value": 70, "title": "Give shopping agents your product facts",
                      "why": "Missing on product pages: " + ", ".join(f["label"].lower() for f in fails[:4]) + ".", "go": {"tab": "agents"}})
    you = next((b for b in sov.get("brands") or [] if b["you"]), None)
    lead = (sov.get("brands") or [None])[0]
    if you and lead and not lead["you"] and lead["first"] > you["first"]:
        moves.append({"kind": "rival", "value": 60, "title": f"Close the gap on {lead['name']}",
                      "why": f"Picked first in {lead['first_pct']}% of answers vs your {you['first_pct']}%. Read where it wins.", "go": {"tab": "rivals"}})
    moves.sort(key=lambda m: -m["value"])
    return moves[:5]


def insights_state(root: Path) -> dict:
    root = Path(root)
    truth = seo_desk._brand_truth(root)
    geo = seo_desk._load_geo_state(root)
    d = load(root)
    prompts = geo.get("prompts") or []
    sources = aeo_queries.source_table(geo, prompts, truth)
    sov = share_of_voice(geo, prompts, truth, d["settings"]["extra_rivals"])
    perc = perception(geo, prompts, truth)
    ch = changes(geo, prompts, truth)
    pitches = pitch_rows(root, geo, prompts, d)
    campaigns = [{**c, "stats": campaign_stats(geo, prompts, c)} for c in d["campaigns"]]
    from core.engine import aeo_geo
    geo_state = aeo_geo.state(root)
    moves = next_moves(sources, ch, perc, d.get("agent_ready") or {}, sov, pitches)
    weak = next((p for p in geo_state["pages"] if p.get("score", 100) < 50), None)
    if weak:
        lead = next((m for m in weak.get("methods") or [] if m.get("lead") and m.get("status") != "pass"), None)
        moves.append({"kind": "geo", "value": 65, "title": "Make a page quotable",
                      "why": f"{weak['url']} scores {weak['score']} of 100 for \"{weak.get('query')}\"."
                             + (f" Add {lead['label'].lower()} (+{lead['lift']}% in a KDD 2024 study)." if lead else ""),
                      "go": {"tab": "quotable"}})
        moves = sorted(moves, key=lambda m: -m["value"])[:5]
    return {"ok": True, "rivals": sov, "voice": perc, "changes": ch, "pitches": pitches, "pitch_statuses": list(PITCH_STATUSES),
            "campaigns": campaigns, "agent_ready": d.get("agent_ready") or {}, "weekly": d["settings"]["weekly"],
            "extra_rivals": d["settings"]["extra_rivals"], "events": d["events"][:40],
            "moves": moves, "geo": geo_state}
