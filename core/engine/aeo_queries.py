"""AEO query board (PRD 23): the questions worth money, what each AI answers, and the sites that control them.

Builds on the SEO desk's AEO / GEO engine (seo_desk.py): same buyer-question list, same runner and scorer, same
geo.json. This module adds four things the owner asked for on 10 Dec 2026:

  1. Value queries. Questions sorted into five stages of intent (has a problem, exploring, comparing, choosing where to
     buy, ready to buy) and scored 1 to 100 for how close each one is to money. A brand with a physical store gets
     city questions ("best jeweller in <city>", "<category> shop near <area>"); an online-only brand gets delivery,
     payment and "best online store" questions. 10, 30 (default) or 50 questions; every one can be edited.
  2. A background run. Each question goes to ChatGPT (OpenAI key), Gemini (Gemini key) and Claude (the owner's plan,
     never an API key) at the same time, with progress the screen can poll. Engines without a key stay "not run";
     nothing is made up. The answers are scored by seo_desk's one scoring path.
  3. Side by side. For each question, the three answers next to each other: were you named, at what rank, who was
     named instead, which pages the answer used.
  4. Sources to reach. Every page the three AIs cited, grouped by site, weighted by the money value of the questions
     it shows up in and by how many AIs use it. A site that controls many valuable questions where you are missing
     comes first, with the right move for its kind (forum, marketplace, local listing, video, publisher).

Brand wall: no client names here. Places, product nouns and site kinds live in core/templates/seo/aeo_value.json.
"""

from __future__ import annotations

import hashlib
import re
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from core import env_util
from core.engine import desk_common, seo_desk

RULES = desk_common.load_template_json("seo", "aeo_value.json")
STAGES: tuple[str, ...] = tuple(RULES["stages"])
STAGE_INFO: dict[str, dict] = RULES["stages"]
PLAN_COUNTS: tuple[int, ...] = (10, 30, 50)
DEFAULT_COUNT = 30
MAX_QUERIES = 50
ENGINES: tuple[str, ...] = ("openai", "gemini", "claude")
ENGINE_NAMES = {"openai": "ChatGPT", "gemini": "Gemini", "claude": "Claude"}
# How many answers each engine works on at once. Claude runs through the CLI on the owner's plan, one process each.
ENGINE_WORKERS = {"openai": 4, "gemini": 4, "claude": 3}
ANSWER_CHARS = 6000

_clean = desk_common.clean_text
_now = desk_common.now_iso
_JOBS: dict[str, threading.Thread] = {}
_JOB_LOCK = threading.Lock()


# ------------------------------------------------------------------ brand words

def _cat_parts(truth: dict) -> tuple[str, list[str]]:
    """'Accessories (fine jewellery: gold, gemstone, diamond)' -> ('fine jewellery', ['gold', 'gemstone', 'diamond'])."""
    raw = _clean(truth.get("category") or "")
    subs: list[str] = []
    m = re.search(r"\(([^)]+)\)", raw)
    if m:
        inner = m.group(1)
        head, _, rest = inner.partition(":")
        cat = head.strip()
        subs = [s.strip().lower() for s in re.split(r",|/| and ", rest) if s.strip()]
    else:
        cat = raw
    cat = seo_desk._strip_brand_tokens(cat, truth).lower().strip(" .")
    if not cat or len(cat) > 40:
        cat = seo_desk._generic_product_noun(truth)
    return cat, [s for s in subs if 2 < len(s) <= 24][:4]


_HEADS = {"jewellery", "jewelry", "clothing", "apparel", "skincare", "haircare", "footwear", "furniture", "cosmetics",
          "accessories", "wear", "decor", "bags", "makeup", "fragrance", "eyewear", "kitchenware", "homeware", "beauty"}


def _cat_head(cat: str) -> str:
    """The noun people type for the category: 'fine jewellery' -> 'jewellery', but 'child safety kit' stays whole."""
    words = cat.split()
    return words[-1] if words and words[-1] in _HEADS else cat


def _seller_noun(cat: str) -> str:
    low = cat.lower()
    for pattern, noun in RULES["seller_nouns"]:
        if re.search(pattern, low):
            return noun
    return f"{_cat_head(cat)} store"


def _kinds(truth: dict) -> list[str]:
    """Product nouns from the catalog and best sellers, most common first ('bracelet', 'earrings', 'pendant')."""
    names = " ".join(str(p.get("name") or "") for p in truth.get("catalog") or []).lower()
    best = " ".join(str(x) for x in truth.get("best_sellers") or []).lower()
    counts: dict[str, int] = {}
    for noun in RULES["product_nouns"]:  # a best seller counts five times a catalog name
        n = len(re.findall(rf"\b{re.escape(noun)}s?\b", names)) + 5 * len(re.findall(rf"\b{re.escape(noun)}s?\b", best))
        if n:
            counts[noun] = n
    # "earring" and "earrings" are one kind; keep the longer, more common spelling
    for a in list(counts):
        for b in list(counts):
            if a != b and a in counts and b in counts and (b == a + "s" or b == a.replace(" ", "")):
                counts[b] += counts.pop(a)
    kinds = sorted(counts, key=lambda k: -counts[k])
    hero = str(truth.get("hero_product") or "").lower()
    lead = next((k for k in kinds if re.search(rf"\b{re.escape(k)}", hero)), None)
    if lead:  # the hero product's kind leads: it is where the money is
        kinds = [lead] + [k for k in kinds if k != lead]
    if not kinds:  # no everyday product word in the catalog: the category itself is the product ("child safety kit")
        kinds = [_cat_parts(truth)[0]]
    return kinds[:4]


def _best_seller_kinds(truth: dict) -> set[str]:
    blob = " ".join(str(x) for x in truth.get("best_sellers") or []).lower()
    return {k for k in _kinds(truth) if re.search(rf"\b{re.escape(k)}", blob)}


def _plural(k: str) -> str:
    if k.endswith(("s", "wear")) or k in ("jewellery", "jewelry", "coffee", "tea", "granola", "chocolate", "cookware"):
        return k
    return seo_desk._plural(k)


def _has_any(truth: dict, words: tuple[str, ...]) -> bool:
    blob = " ".join([
        " ".join(str(x) for x in truth.get("usps") or []), " ".join(str(x) for x in truth.get("offers") or []),
        " ".join(str(x) for x in truth.get("key_phrases") or []), str(truth.get("story") or ""),
        str(truth.get("elevator_pitch") or ""),
    ]).lower()
    return any(w in blob for w in words)


# ------------------------------------------------------------------ online or online + stores

def _brain_text(root: Path) -> str:
    folder = Path(root) / "brand_brain"
    parts: list[str] = []
    if folder.is_dir():
        for p in sorted(folder.glob("*.md"))[:40]:
            if "competitor" in p.name.lower():  # rivals' stores are not the brand's stores
                continue
            try:
                parts.append(p.read_text(encoding="utf-8", errors="replace")[:40000])
            except OSError:
                continue
    return "\n".join(parts)


def _all_cities() -> dict[str, str]:
    out: dict[str, str] = {}
    for country, cities in RULES["cities"].items():
        for c in cities:
            out[c] = country
    return out


def detect_presence(root: Path, truth: dict | None = None, text: str | None = None) -> dict:
    """Online only, or online plus physical stores, read from the Brand Brain. Cities and a street or area are picked up
    only when they sit next to a store word ('flagship store on X Road, City'). The owner can change all of it."""
    truth = truth if truth is not None else seo_desk._brand_truth(root)
    text = text if text is not None else (_brain_text(root) + "\n" + str(truth.get("story") or ""))
    country = seo_desk._country_name(truth) or ""
    cities = _all_cities()
    found: dict[str, int] = {}
    areas: list[str] = []
    evidence: list[str] = []
    store_rx = re.compile("|".join(re.escape(w) for w in RULES["store_words"]), re.I)
    area_rx = re.compile(r"\b((?:[A-Z][a-z]+ ){1,3}(?:" + "|".join(RULES["area_suffixes"]) + r"))\b")
    for m in store_rx.finditer(text):
        window = text[max(0, m.start() - 60): m.end() + 90]
        hit = False
        for city in cities:
            if re.search(rf"\b{re.escape(city)}\b", window):
                found[city] = found.get(city, 0) + 1
                hit = True
        for am in area_rx.finditer(window):
            a = am.group(1).strip()
            if a not in areas and not any(a.startswith(c) for c in cities):
                areas.append(a)
        if hit and len(evidence) < 3:
            line = re.sub(r"\s+", " ", window).strip(" |#*-")
            if line not in evidence:
                evidence.append(line[:160])
    # A city in another country counts only when it sits next to a store word twice (a note about one customer abroad
    # is not a store there).
    found = {c: n for c, n in found.items() if not country or cities.get(c) == country or n >= 2}
    ranked = sorted(found, key=lambda c: -found[c])
    # "Bangalore" and "Bengaluru", "Gurgaon" and "Gurugram": keep the first spelling seen
    same = [{"Bangalore", "Bengaluru"}, {"Gurgaon", "Gurugram"}, {"Mysore", "Mysuru"}, {"Delhi", "New Delhi"},
            {"Trichy", "Tiruchirappalli"}]
    kept: list[str] = []
    for c in ranked:
        if not any(c in grp and any(k in grp for k in kept) for grp in same):
            kept.append(c)
    if not country and kept:
        country = cities.get(kept[0], "")
    return {
        "mode": "omnichannel" if kept else "online",
        "cities": kept[:4],
        "areas": areas[:2],
        "country": country,
        "evidence": evidence,
        "auto": True,
    }


def get_presence(root: Path, truth: dict | None = None, geo: dict | None = None) -> dict:
    geo = geo if geo is not None else seo_desk._load_geo_state(root)
    saved = ((geo.get("settings") or {}).get("presence") or {})
    if saved and not saved.get("auto"):
        return {**saved, "auto": False}
    return detect_presence(root, truth)


def save_presence(root: Path, *, mode: str, cities=None, areas=None, country: str = "") -> dict:
    """The owner's own answer: online only, or online plus stores in these cities. Replaces the automatic guess."""
    mode = str(mode or "").strip().lower()
    if mode not in ("online", "omnichannel"):
        raise ValueError("mode must be online or omnichannel")

    def _list(v) -> list[str]:
        if isinstance(v, str):
            v = re.split(r"[,\n]", v)
        return [_clean(x)[:40] for x in (v or []) if _clean(x)][:6]

    geo = seo_desk._load_geo_state(root)
    pres = {"mode": mode, "cities": _list(cities) if mode == "omnichannel" else [], "areas": _list(areas)[:3] if mode == "omnichannel" else [],
            "country": _clean(country)[:30], "evidence": [], "auto": False, "saved_at": _now()}
    if mode == "omnichannel" and not pres["cities"]:
        raise ValueError("Add at least one city with a store")
    geo.setdefault("settings", {})["presence"] = pres
    seo_desk._save_geo_state(root, geo)
    return {"ok": True, "presence": pres}


def reset_presence(root: Path) -> dict:
    geo = seo_desk._load_geo_state(root)
    (geo.setdefault("settings", {})).pop("presence", None)
    seo_desk._save_geo_state(root, geo)
    return {"ok": True, "presence": detect_presence(root)}


# ------------------------------------------------------------------ stage and value

def _word_hit(low: str, words) -> bool:
    """Whole words only: 'top' must not match inside 'stop'."""
    return any(re.search(rf"\b{re.escape(w.strip())}\b", low) for w in words if w.strip())


def classify_stage(query: str) -> str:
    """The stage of a question the owner typed. Money words win over comparison words, which win over 'best'."""
    low = f" {str(query or '').lower()} "
    if _word_hit(low, ("where to buy", "where can i buy", "safe to buy", "place to buy", "store to buy", "website to buy",
                       "site to buy", "shop to buy")):
        return "choose"  # picking the seller, even though the words say "buy"
    if _word_hit(low, RULES["buy_words"]):
        return "buy"
    if _word_hit(low, RULES["choose_words"]):
        return "choose"
    if _word_hit(low, RULES["compare_words"]):
        return "compare"
    if _word_hit(low, RULES["explore_words"]):
        return "explore"
    return "problem"


def score_query(query: str, stage: str, ctx: dict) -> tuple[int, list[str]]:
    """1 to 100: the stage sets the base (ready to buy 100, has a problem 20), then a few plain reasons move it.
    This ranks questions by how close they are to a sale; it is not a search volume."""
    stage = stage if stage in STAGE_INFO else classify_stage(query)
    low = f" {str(query or '').lower()} "
    base = float(STAGE_INFO[stage]["weight"])
    why = [f"{STAGE_INFO[stage]['label']} ({STAGE_INFO[stage]['funnel'].lower()} of funnel)"]
    mult = 1.0
    store_cities = [c.lower() for c in ctx.get("cities") or []]
    if any(f" {c}" in low for c in store_cities) or any(a.lower() in low for a in ctx.get("areas") or []):
        mult *= 1.2 if stage in ("choose", "buy") else 1.1
        why.append("names a city where you have a store")
    elif " near me" in low or " near " in low:
        if ctx.get("mode") == "omnichannel":
            mult *= 1.15
            why.append("a near-me search and you have a store")
        else:
            mult *= 0.7
            why.append("a near-me search but you sell online only")
    if re.search(r"\bunder\b|\bprice\b|\bemi\b|cash on delivery|\bcost\b", low):
        mult *= 1.1
        why.append("names a price or a way to pay")
    if any(r.lower() in low for r in ctx.get("rivals") or []):
        mult *= 1.1
        why.append("names a rival, so the shopper is already buying")
    if any(f" {k}" in low for k in ctx.get("best_kinds") or []):
        mult *= 1.1
        why.append("about a product that sells best for you")
    if _word_hit(low, RULES["high_ticket_words"]):
        mult *= 1.1
        why.append("a high-ticket occasion")
    value = max(1, min(100, round(base * mult)))
    return value, why


def _value_ctx(truth: dict, presence: dict) -> dict:
    return {
        "mode": presence.get("mode"),
        "cities": presence.get("cities") or [],
        "areas": presence.get("areas") or [],
        "rivals": [c["name"] for c in truth.get("competitors") or [] if c.get("name")],
        "best_kinds": sorted(_best_seller_kinds(truth)),
    }


# ------------------------------------------------------------------ candidate questions

def _candidates(truth: dict, presence: dict) -> dict[str, list[tuple[str, str, str]]]:
    """(question, template id, question type) per stage. Neutral: no question names the brand."""
    year = datetime.now().year
    cat, subs = _cat_parts(truth)
    head = _cat_head(cat)
    seller = _seller_noun(cat)
    kinds = _kinds(truth)
    kp = [_plural(k) for k in kinds]
    country = presence.get("country") or seo_desk._country_name(truth)
    inc = f" in {country}" if country else ""
    online = f" online{inc}" if country else " online"
    bands = seo_desk._price_bands(truth)
    if len(bands) > 1 and (seo_desk._parse_price_number(bands[1]) or 0) > 4 * (seo_desk._parse_price_number(bands[0]) or 1):
        bands = bands[:1]  # "under the most expensive piece" is not a question anyone asks
    occ = [o for o in seo_desk._occasions(truth) if o not in ("everyday",)][:3] or ["gifting"]
    pains = [p for p in seo_desk._pains(truth) if len(p) <= 80][:2]
    rivals = [c["name"] for c in truth.get("competitors") or [] if c.get("name")][:4]
    cities = presence.get("cities") or [] if presence.get("mode") == "omnichannel" else []
    areas = presence.get("areas") or [] if presence.get("mode") == "omnichannel" else []
    custom = _has_any(truth, ("custom", "bespoke", "made to order", "personalised", "personalized"))
    emi = _has_any(truth, ("emi", "instalment", "installment", "pay later"))
    cod = bool(truth.get("cod_allowed"))
    sub_cats = [f"{s} {head}" for s in subs if head not in s][:3]

    c: dict[str, list[tuple[str, str, str]]] = {s: [] for s in STAGES}
    # Has a problem
    c["problem"] += [(f"{p}. what are my options?", "pain", "howto") for p in pains]
    c["problem"] += [(f"how to choose {kp[0]} for {o}", "choose_for", "howto") for o in occ[:2]]
    c["problem"] += [(f"how to tell if {kp[0]} are good quality before buying online", "quality", "howto"),
                     (f"what {head} makes a good gift under {bands[0]}" if bands else f"what {head} makes a good gift", "gift", "howto"),
                     (f"how to care for {kp[0]} so they last", "care", "howto")]
    c["problem"] += [(f"is {s} {head} good for daily wear", "daily", "howto") for s in subs[:1]]
    # Exploring options
    c["explore"] += [(f"best {kp[0]}{inc}", "best_kind", "best"), (f"top {cat} brands{inc}", "top_brands", "best")]
    c["explore"] += [(f"best {k} brands {year}", "best_kind_year", "best") for k in kinds[1:3]]
    c["explore"] += [(f"best {sc} brands{inc}", "best_sub", "best") for sc in sub_cats[:2]]
    c["explore"] += [(f"best {kp[0]} for {o}", "best_for_occ", "persona") for o in occ[:2]]
    for city in cities[:2]:
        c["explore"] += [(f"best {seller} in {city}", "local_best", "best")]
        c["explore"] += [(f"best {sc} {seller.split()[-1] if ' ' in seller else 'shops'} in {city}", "local_sub", "best")
                         for sc in sub_cats[:1]]
        c["explore"] += [(f"top {cat} brands in {city}", "local_top", "best")]
    # Comparing
    c["compare"] += [(f"alternatives to {r}", "alt", "alternatives") for r in rivals[:3]]
    c["compare"] += [(f"{a} vs {b}", "vs", "vs") for i, a in enumerate(rivals[:3]) for b in rivals[i + 1:3]]
    c["compare"] += [(f"is {r} worth it or is there something better", "worth", "vs") for r in rivals[:2]]
    c["compare"] += [(f"brands like {r} with better designs", "like", "alternatives") for r in rivals[:1]]
    c["compare"] += [(f"online {cat} brands vs local {seller}s, which is better", "online_vs_local", "vs")]
    if len(subs) >= 2:
        c["compare"] += [(f"{subs[0]} vs {subs[1]} {head}, which is better value", "sub_vs", "vs")]
    # Choosing where to buy
    c["choose"] += [(f"best online store to buy {kp[0]}{inc}", "best_online_store", "persona"),
                    (f"most trusted website for {cat}{inc}", "trusted_site", "persona"),
                    (f"is it safe to buy {head} online{inc}", "safe_online", "persona"),
                    (f"{cat} brands with the best reviews{inc}", "best_reviews", "persona")]
    for city in cities[:2]:
        c["choose"] += [(f"most trusted {seller} in {city}", "local_trusted", "persona"),
                        (f"where to buy {kp[0]} in {city}", "local_where", "persona"),
                        (f"{head} showroom in {city} with modern designs", "local_showroom", "persona")]
        if custom:
            c["choose"] += [(f"custom {head} makers in {city}", "local_custom", "persona")]
    # Ready to buy
    c["buy"] += [(f"best {kp[0]} under {b}", "under", "price") for b in bands[:2]]
    c["buy"] += [(f"{kp[0]} price{inc}", "price", "price"),
                 (f"buy {kp[0]}{online} with free shipping and easy returns", "buy_online", "price")]
    c["buy"] += [(f"buy {kp[1]}{online}", "buy_kind2", "price") for _ in [0] if len(kp) > 1]
    if cod:
        c["buy"] += [(f"buy {kp[0]} online with cash on delivery", "cod", "price")]
    if emi:
        c["buy"] += [(f"{cat} on EMI{inc}", "emi", "price")]
    if custom:
        c["buy"] += [(f"order custom made {kp[0]}{online}", "custom_buy", "price")]
    for city in cities[:2]:
        c["buy"] += [(f"buy {kp[0]} in {city} today", "local_buy", "price"),
                     (f"{seller} in {city} open today", "local_open", "price")]
    for area in areas[:1]:
        c["buy"] += [(f"{seller} near {area}", "local_area", "price")]
    if presence.get("mode") == "omnichannel":
        c["buy"] += [(f"{seller} near me", "near_me", "price")]
    return c


def _branded(truth: dict, presence: dict) -> list[str]:
    """Five questions that name the brand. They feed the wrong-facts check only, never the rates."""
    brand = truth.get("brand_name") or ""
    cat, _ = _cat_parts(truth)
    seller = _seller_noun(cat)
    kp = _plural(_kinds(truth)[0])
    rivals = [c["name"] for c in truth.get("competitors") or [] if c.get("name")]
    city = (presence.get("cities") or [""])[0] if presence.get("mode") == "omnichannel" else ""
    return [
        f"what is {brand} and what do they sell",
        f"is {brand} a trusted {seller}" + (f" in {city}" if city else ""),
        f"how much do {brand} {kp} cost",
        f"what is {brand}'s return and delivery policy",
        f"{brand} vs {rivals[0]}" if rivals else f"{brand} reviews",
    ]


def _pick(cands: list[dict], n: int) -> list[dict]:
    """Highest value first, one per template before a second from the same template, so the set stays varied."""
    by_tpl: dict[str, list[dict]] = {}
    for q in sorted(cands, key=lambda x: -x["value"]):
        by_tpl.setdefault(q["template"], []).append(q)
    order = sorted(by_tpl, key=lambda t: -by_tpl[t][0]["value"])
    out: list[dict] = []
    while len(out) < n and any(by_tpl[t] for t in order):
        for t in order:
            if by_tpl[t] and len(out) < n:
                out.append(by_tpl[t].pop(0))
    return out


def _stage_quota(n: int) -> dict[str, int]:
    raw = {s: STAGE_INFO[s]["share"] * n for s in STAGES}
    q = {s: max(1, int(raw[s])) for s in STAGES}
    for s in sorted(STAGES, key=lambda s: -(raw[s] - int(raw[s]))):
        if sum(q.values()) >= n:
            break
        q[s] += 1
    while sum(q.values()) > n:
        s = max(q, key=lambda k: q[k])
        q[s] -= 1
    return q


def _record(query: str, stage: str, qtype: str, ctx: dict, truth: dict, *, custom: bool, template: str = "",
            enabled: bool = True, pid: str | None = None, created_at: str | None = None) -> dict:
    auto = seo_desk._classify_prompt(query, truth)
    kind = "branded" if auto["kind"] == "branded" else "neutral"
    qt = "branded" if kind == "branded" else (qtype if qtype in seo_desk.QUESTION_TYPES else auto["type"])
    words = "" if kind == "branded" else (auto.get("words") or "category")
    rec = seo_desk._prompt_record(query, kind, qt, words, custom=custom, enabled=enabled, pid=pid, created_at=created_at)
    value, why = score_query(query, stage, ctx)
    local = any(c.lower() in query.lower() for c in ctx.get("cities") or []) or " near " in f" {query.lower()} "
    rec.update({"stage": stage, "stage_label": STAGE_INFO[stage]["label"], "funnel": STAGE_INFO[stage]["funnel"],
                "value": value, "value_why": why, "local": bool(local), "template": template})
    return rec


def plan_value_queries(root: Path, count: int = DEFAULT_COUNT, *, keep_custom: bool = True) -> dict:
    """Write `count` questions (10, 30 or 50) across the five stages, highest value first inside each stage. Questions
    the owner typed or edited are kept and count toward the total. Up to 5 branded questions are added only when they
    fit under the cap; they feed the wrong-facts check and never the rates."""
    root = Path(root)
    count = max(5, min(MAX_QUERIES, int(count or DEFAULT_COUNT)))
    truth = seo_desk._brand_truth(root)
    geo = seo_desk._load_geo_state(root)
    presence = get_presence(root, truth, geo)
    ctx = _value_ctx(truth, presence)
    patterns = seo_desk._alias_patterns(truth)

    kept = [p for p in geo.get("prompts") or [] if keep_custom and p.get("custom")]
    kept = [_ensure_stage(p, ctx, truth) for p in kept]
    seen = {p["query"].lower() for p in kept}
    kept_neutral = [p for p in kept if p.get("kind") != "branded"]
    room = max(0, count - len(kept_neutral))
    quota = _stage_quota(count)
    for p in kept_neutral:  # the owner's questions fill their own stage first
        st = p.get("stage") if quota.get(p.get("stage"), 0) > 0 else max(quota, key=lambda k: quota[k])
        quota[st] = max(0, quota[st] - 1)
    now = _now()
    picked: list[dict] = []
    spare: list[dict] = []
    for stage, items in _candidates(truth, presence).items():
        cands = []
        for q, tpl, qtype in items:
            qc = _clean(q)
            if not qc or qc.lower() in seen or any(p.search(qc) for p in patterns):
                continue
            seen.add(qc.lower())
            cands.append(_record(qc, stage, qtype, ctx, truth, custom=False, template=tpl, created_at=now))
        take = _pick(cands, quota.get(stage, 0))
        picked += take
        spare += [c for c in cands if c not in take]
    short = room - len(picked)
    if short > 0:  # a thin stage (no rivals listed, say) is filled from the best of the rest
        picked += sorted(spare, key=lambda x: -x["value"])[:short]
    neutral = kept + picked[:max(0, room)]
    branded: list[dict] = []
    if len(neutral) + 5 <= MAX_QUERIES:
        for q in _branded(truth, presence):
            qc = _clean(q)
            if qc.lower() not in seen:
                seen.add(qc.lower())
                branded.append(_record(qc, "choose", "branded", ctx, truth, custom=False, template="branded", created_at=now))
    prompts = (neutral + branded)[:MAX_QUERIES + 5]
    geo["prompts"] = prompts
    geo.setdefault("settings", {})["plan_count"] = count
    seo_desk._save_geo_state(root, geo)
    return board_state(root)


def _ensure_stage(p: dict, ctx: dict, truth: dict) -> dict:
    """Older questions (from the first AEO planner) get a stage and a value without changing their id or text."""
    if p.get("stage") in STAGE_INFO and p.get("value"):
        return p
    stage = p.get("stage") if p.get("stage") in STAGE_INFO else classify_stage(p.get("query") or "")
    value, why = score_query(p.get("query") or "", stage, ctx)
    out = dict(p)
    out.update({"stage": stage, "stage_label": STAGE_INFO[stage]["label"], "funnel": STAGE_INFO[stage]["funnel"],
                "value": value, "value_why": why,
                "local": any(c.lower() in str(p.get("query") or "").lower() for c in ctx.get("cities") or [])})
    return out


def edit_query(root: Path, *, action: str, query_id: str = "", query: str = "", stage: str = "", enabled=None) -> dict:
    """add / edit / delete / toggle / stage. An edited question keeps its id, so its old answers still line up."""
    root = Path(root)
    truth = seo_desk._brand_truth(root)
    geo = seo_desk._load_geo_state(root)
    ctx = _value_ctx(truth, get_presence(root, truth, geo))
    prompts = [_ensure_stage(p, ctx, truth) for p in geo.get("prompts") or []]
    act = str(action or "").strip().lower()
    stage = stage if stage in STAGE_INFO else ""
    idx = next((i for i, p in enumerate(prompts) if p.get("id") == query_id), -1)
    if act in ("edit", "delete", "toggle", "stage") and idx < 0:
        raise ValueError("That question is not in the list any more")
    if act == "add":
        q = _clean(query)
        if not q:
            raise ValueError("Type a question first")
        if any(p["query"].lower() == q.lower() for p in prompts):
            raise ValueError("That question is already in the list")
        if sum(1 for p in prompts if p.get("kind") != "branded") >= MAX_QUERIES:
            raise ValueError(f"The list holds {MAX_QUERIES} questions. Delete one first.")
        prompts.append(_record(q, stage or classify_stage(q), "", ctx, truth, custom=True, template="owner",
                               pid=f"q_own_{hashlib.sha1(q.lower().encode('utf-8')).hexdigest()[:8]}"))
    elif act == "edit":
        q = _clean(query)
        if not q:
            raise ValueError("A question cannot be empty")
        old = prompts[idx]
        prompts[idx] = _record(q, stage or (old.get("stage") if q.lower() == old["query"].lower() else classify_stage(q)), "",
                               ctx, truth, custom=True, template="owner", enabled=old.get("enabled", True), pid=old["id"],
                               created_at=old.get("created_at"))
    elif act == "stage":
        if not stage:
            raise ValueError("Pick a stage")
        old = prompts[idx]
        prompts[idx] = _record(old["query"], stage, old.get("type") or "", ctx, truth, custom=True,
                               template=old.get("template") or "owner", enabled=old.get("enabled", True), pid=old["id"],
                               created_at=old.get("created_at"))
    elif act == "toggle":
        prompts[idx]["enabled"] = (not prompts[idx].get("enabled", True)) if enabled is None else bool(enabled)
    elif act == "delete":
        prompts.pop(idx)
    else:
        raise ValueError(f"Unknown action '{action}'")
    geo["prompts"] = prompts
    seo_desk._save_geo_state(root, geo)
    return board_state(root)


# ------------------------------------------------------------------ the run (background)

def _job_path(root: Path) -> Path:
    return seo_desk._desk_dir(root) / "aeo_job.json"


def engine_ready(root: Path) -> dict:
    """Which AI can answer right now, and why not when it cannot. Never reads a key value into the result."""
    env = env_util.load_env(root)
    return {
        "openai": {"ready": bool((env.get("OPENAI_API_KEY") or "").strip()), "how": "OpenAI API key",
                   "missing": "Add OPENAI_API_KEY to the brand's .env, or paste ChatGPT answers on the AEO / GEO tab."},
        "gemini": {"ready": bool((env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY") or "").strip()), "how": "Gemini API key",
                   "missing": "Add GEMINI_API_KEY to the brand's .env."},
        "claude": {"ready": seo_desk._claude_plan_ready(), "how": "your Claude plan (no API key)",
                   "missing": "Install Claude Code and sign in to your Claude plan."},
    }


def _ask_live(root: Path, env: dict, engine: str, query: str) -> dict:
    if engine == "openai":
        key = (env.get("OPENAI_API_KEY") or "").strip()
        return seo_desk._query_openai_web(key, query) if key else {"status": "unmeasured", "error": "No OpenAI key"}
    if engine == "gemini":
        key = (env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY") or "").strip()
        return seo_desk._query_gemini_search(key, query) if key else {"status": "unmeasured", "error": "No Gemini key"}
    if engine == "claude":
        if not seo_desk._claude_plan_ready():
            return {"status": "unmeasured", "error": "Claude CLI not found"}
        return seo_desk._query_claude_plan(root, query)
    return {"status": "unmeasured", "error": f"No adapter for {engine}"}


def job_status(root: Path) -> dict:
    job = desk_common.read_json(_job_path(root), {}) or {}
    alive = bool(_JOBS.get(str(Path(root).resolve())) and _JOBS[str(Path(root).resolve())].is_alive())
    if job.get("state") == "running" and not alive:
        job["state"] = "stopped"
        job["message"] = "The run stopped when the app closed. Start it again; answers already saved are kept."
    return job


def start_run(root: Path, *, engines=None, query_ids=None, asker=None, wait: bool = False) -> dict:
    """Ask every enabled question on each engine, in the background. Engines that cannot run are skipped up front and
    reported. `asker(engine, query) -> dict` replaces the live calls in tests; `wait` runs it in this thread."""
    root = Path(root)
    key = str(root.resolve())
    with _JOB_LOCK:
        if _JOBS.get(key) and _JOBS[key].is_alive():
            raise ValueError("A run is already going. Wait for it to finish.")
        geo = seo_desk._load_geo_state(root)
        prompts = [p for p in geo.get("prompts") or [] if p.get("enabled", True)]
        if query_ids:
            ids = set(query_ids)
            prompts = [p for p in prompts if p.get("id") in ids]
        if not prompts:
            raise ValueError("No questions to run. Build the list first.")
        want = [e for e in (engines or ENGINES) if e in ENGINES] or list(ENGINES)
        ready = engine_ready(root) if asker is None else {e: {"ready": True} for e in ENGINES}
        live = [e for e in want if ready[e]["ready"]]
        skipped = [e for e in want if e not in live]
        if not live:
            raise ValueError("None of the chosen AIs can run here. " + " ".join(ready[e]["missing"] for e in want))
        job = {"id": desk_common.new_id("aeo"), "state": "running", "started_at": _now(), "engines": live, "skipped": skipped,
               "skipped_why": {e: ready[e].get("missing", "") for e in skipped},
               "total": len(prompts) * len(live), "done": 0,
               "by_engine": {e: {"done": 0, "total": len(prompts), "errors": 0} for e in live}, "message": ""}
        desk_common.write_json(_job_path(root), job)
        t = threading.Thread(target=_run_job, args=(root, job, prompts, live, asker), daemon=True, name="aeo-run")
        _JOBS[key] = t
        if wait:
            t.run()
            return job_status(root)
        t.start()
    return job


def _run_job(root: Path, job: dict, prompts: list[dict], engines: list[str], asker) -> None:
    lock = threading.Lock()
    answers: dict[tuple[str, str], dict] = {}
    env = env_util.load_env(root)

    def one(engine: str, prompt: dict) -> None:
        try:
            res = asker(engine, prompt["query"]) if asker else _ask_live(root, env, engine, prompt["query"])
        except Exception as exc:  # one bad answer never stops the run
            res = {"status": "error", "error": str(exc)[:200]}
        with lock:
            answers[(prompt["id"], engine)] = res if isinstance(res, dict) else {"status": "measured", "answer": str(res)}
            job["done"] += 1
            job["by_engine"][engine]["done"] += 1
            if (res or {}).get("status") in ("error", "unmeasured"):
                job["by_engine"][engine]["errors"] += 1
                if not job["by_engine"][engine].get("first_error"):
                    job["by_engine"][engine]["first_error"] = str((res or {}).get("error") or "")[:240]
            desk_common.write_json(_job_path(root), job)

    try:
        pools = [ThreadPoolExecutor(max_workers=ENGINE_WORKERS.get(e, 2), thread_name_prefix=f"aeo-{e}") for e in engines]
        futs = [pool.submit(one, e, p) for pool, e in zip(pools, engines) for p in prompts]
        for f in futs:
            f.result()
        for pool in pools:
            pool.shutdown(wait=True)

        def cached(engine: str, query: str, prompt: dict) -> dict:
            return answers.get((prompt["id"], engine)) or {"status": "unmeasured", "error": "Not asked"}

        res = seo_desk.run_geo_visibility(root, engines=tuple(engines), query_ids=[p["id"] for p in prompts],
                                          max_calls=len(prompts) * len(engines) + 1, budget_usd=0, runner=cached)
        job.update({"state": "done", "finished_at": _now(), "run_id": res["run"]["id"],
                    "message": f"{job['done']} answers saved."})
        try:  # the changes since the last run go to the morning brief and the board's log
            from core.engine import aeo_insights
            aeo_insights.log_event(root, "run", f"Run finished: {job['done']} answers on {', '.join(ENGINE_NAMES[e] for e in engines)}", res["run"]["id"])
            aeo_insights.publish_queue(root)
        except Exception:
            pass
    except Exception as exc:
        job.update({"state": "error", "finished_at": _now(), "message": f"The run failed: {str(exc)[:200]}"})
    desk_common.write_json(_job_path(root), job)


# ------------------------------------------------------------------ side by side and sources

def _latest_results(geo: dict) -> dict[tuple[str, str], dict]:
    """The newest answer per (question, engine) across runs, so a partial rerun still fills the grid."""
    out: dict[tuple[str, str], dict] = {}
    for run in geo.get("runs") or []:  # newest first
        for r in run.get("results") or []:
            k = (r.get("query_id"), r.get("engine"))
            cur = out.get(k)
            if cur is None or (cur.get("status") != "measured" and r.get("status") == "measured"):
                out[k] = {**r, "run_id": run.get("id"), "run_at": run.get("created_at")}
    return out


def _site_of(c: dict) -> str:
    """Gemini cites through a Google redirect; its title carries the real site."""
    dom = str(c.get("domain") or "").lower()
    if "vertexaisearch" in dom or "grounding-api-redirect" in str(c.get("url") or ""):
        t = str(c.get("title") or "").strip().lower()
        return desk_common.normalize_host(t) if re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", t) else ""
    return dom


def _site_kind(site: str, url: str, truth: dict) -> str:
    for comp in truth.get("competitors") or []:
        cd = str(comp.get("domain") or "")
        slug = re.sub(r"[^a-z0-9]", "", str(comp.get("name") or "").lower())
        if (cd and (site == cd or site.endswith("." + cd))) or (len(slug) >= 5 and slug in site.replace("-", "").replace(".", "")):
            return "competitor"
    full = f"{site}{urllib.parse.urlsplit(url or '').path}"
    for kind, spec in RULES["source_kinds"].items():
        if any(h in full for h in spec["hosts"]):
            return kind
    return "publisher"


def _kind_label(kind: str) -> str:
    if kind in RULES["source_kinds"]:
        return RULES["source_kinds"][kind]["label"]
    return {"publisher": "Publisher or blog", "competitor": "Rival's site", "own": "Your site"}.get(kind, kind)


def _kind_action(kind: str) -> str:
    if kind in RULES["source_kinds"]:
        return RULES["source_kinds"][kind]["action"]
    return {"publisher": RULES["publisher_action"], "competitor": RULES["competitor_action"],
            "own": RULES["own_action"]}.get(kind, RULES["publisher_action"])


def compare_grid(geo: dict, prompts: list[dict]) -> list[dict]:
    latest = _latest_results(geo)
    rows = []
    for p in prompts:
        cells = {}
        for e in ENGINES:
            r = latest.get((p["id"], e))
            if not r:
                continue
            cells[e] = {
                "status": r.get("status"), "error": r.get("error") or "",
                "answer": str(r.get("answer") or "")[:ANSWER_CHARS],
                "named": r.get("brand_mentioned"), "rank": r.get("mention_rank"),
                "named_in_order": (r.get("named_in_order") or [])[:6],
                "rivals": (r.get("competitors_mentioned") or [])[:6],
                "own_cited": bool(r.get("own_site_cited")),
                "sources": [{"site": _site_of(c) or c.get("domain"), "url": c.get("url"), "title": c.get("title")}
                            for c in (r.get("citations") or [])[:12]],
                "at": r.get("collected_at") or r.get("run_at"),
            }
        rows.append({"id": p["id"], "query": p["query"], "stage": p.get("stage"), "value": p.get("value"),
                     "kind": p.get("kind"), "cells": cells})
    return rows


def source_table(geo: dict, prompts: list[dict], truth: dict) -> dict:
    """Sites the AIs cite, ranked by the money value of the questions where they show up and you do not. A site used by
    two or three AIs counts more than one used by a single AI."""
    latest = _latest_results(geo)
    by_id = {p["id"]: p for p in prompts if p.get("kind") != "branded"}
    sites: dict[str, dict] = {}
    for (qid, engine), r in latest.items():
        p = by_id.get(qid)
        if not p or r.get("status") != "measured":
            continue
        named = bool(r.get("brand_mentioned"))
        for c in r.get("citations") or []:
            site = _site_of(c)
            if not site:
                continue
            s = sites.setdefault(site, {"site": site, "queries": {}, "engines": set(), "urls": {}, "own": bool(c.get("is_owned")),
                                        "rivals": {}, "stages": {st: 0 for st in STAGES}})
            s["engines"].add(engine)
            url = c.get("canonical_url") or c.get("url") or ""
            if url and "grounding-api-redirect" not in url:
                s["urls"][url] = c.get("title") or ""
            q = s["queries"].setdefault(qid, {"id": qid, "query": p["query"], "stage": p.get("stage"), "value": p.get("value") or 0,
                                              "engines": set(), "you_named": False})
            q["engines"].add(engine)
            q["you_named"] = q["you_named"] or named
            for rv in r.get("competitors_mentioned") or []:
                s["rivals"][rv] = s["rivals"].get(rv, 0) + 1
    rows = []
    for s in sites.values():
        kind = "own" if s["own"] else _site_kind(s["site"], next(iter(s["urls"]), ""), truth)
        qs = list(s["queries"].values())
        for q in qs:
            s["stages"][q["stage"] if q["stage"] in STAGES else "explore"] += 1
        missing = [q for q in qs if not q["you_named"]]
        reach = sum(q["value"] * (1 + 0.5 * (len(q["engines"]) - 1)) * (1.0 if not q["you_named"] else 0.3) for q in qs)
        rows.append({
            "site": s["site"], "kind": kind, "kind_label": _kind_label(kind), "action": _kind_action(kind),
            "score": round(reach), "query_count": len(qs), "missing_count": len(missing),
            "value_total": sum(q["value"] for q in qs), "value_missing": sum(q["value"] for q in missing),
            "engines": sorted(s["engines"]), "stages": s["stages"],
            "rivals": [k for k, _ in sorted(s["rivals"].items(), key=lambda kv: -kv[1])[:5]],
            "urls": [{"url": u, "title": t} for u, t in list(s["urls"].items())[:6]],
            "queries": sorted(({"id": q["id"], "query": q["query"], "stage": q["stage"], "value": q["value"],
                                "engines": sorted(q["engines"]), "you_named": q["you_named"]} for q in qs),
                              key=lambda q: -q["value"])[:12],
            "reachable": kind not in ("own", "competitor", "reference"),
        })
    rows.sort(key=lambda r: (not r["reachable"], -r["score"]))
    threads = [u for r in rows if r["kind"] == "forum" for u in r["urls"]][:15]
    # Top 60 overall, plus the best 15 of every kind so each filter has rows to show.
    keep = rows[:60]
    seen = {r["site"] for r in keep}
    for k in {r["kind"] for r in rows}:
        for r in [r for r in rows if r["kind"] == k][:15]:
            if r["site"] not in seen:
                keep.append(r); seen.add(r["site"])
    kinds = {r["kind"] for r in rows}
    return {"sites": keep, "site_count": len(rows), "shown_top": min(60, len(rows)), "threads": threads,
            "by_kind": {k: sum(1 for r in rows if r["kind"] == k) for k in kinds},
            "kind_labels": {k: _kind_label(k) for k in kinds}}


# ------------------------------------------------------------------ the screen's one read

def board_state(root: Path) -> dict:
    root = Path(root)
    truth = seo_desk._brand_truth(root)
    geo = seo_desk._load_geo_state(root)
    presence = get_presence(root, truth, geo)
    ctx = _value_ctx(truth, presence)
    prompts = [_ensure_stage(p, ctx, truth) for p in geo.get("prompts") or []]
    neutral = [p for p in prompts if p.get("kind") != "branded"]
    grid = compare_grid(geo, prompts)
    asked = [r for r in grid if r["cells"] and r["kind"] != "branded"]
    per_engine = {}
    for e in ENGINES:
        cells = [r["cells"][e] for r in asked if e in r["cells"] and r["cells"][e]["status"] == "measured"]
        if cells:
            named = [c for c in cells if c["named"]]
            vals = [r["value"] or 0 for r in asked if e in r["cells"] and r["cells"][e]["status"] == "measured"]
            vnamed = [r["value"] or 0 for r in asked if e in r["cells"] and r["cells"][e]["status"] == "measured" and r["cells"][e]["named"]]
            per_engine[e] = {"asked": len(cells), "named": len(named), "named_pct": round(100 * len(named) / len(cells)),
                             "value_share": round(100 * sum(vnamed) / sum(vals)) if sum(vals) else 0}
    by_stage = {}
    for s in STAGES:
        rows = [r for r in asked if r["stage"] == s]
        cells = [c for r in rows for c in r["cells"].values() if c["status"] == "measured"]
        by_stage[s] = {"questions": sum(1 for p in neutral if p.get("stage") == s),
                       "answers": len(cells), "named": sum(1 for c in cells if c["named"])}
    return {
        "ok": True,
        "brand": truth.get("brand_name"),
        "presence": presence,
        "stages": [{"id": s, **STAGE_INFO[s]} for s in STAGES],
        "plan_counts": list(PLAN_COUNTS),
        "plan_count": int(((geo.get("settings") or {}).get("plan_count")) or DEFAULT_COUNT),
        "max_queries": MAX_QUERIES,
        "queries": prompts,
        "neutral_count": len(neutral),
        "engines": [{"id": e, "name": ENGINE_NAMES[e], **v} for e, v in engine_ready(root).items()],
        "job": job_status(root),
        "grid": grid,
        "per_engine": per_engine,
        "by_stage": by_stage,
        "sources": source_table(geo, prompts, truth),
        "last_run_at": ((geo.get("runs") or [{}])[0] or {}).get("created_at"),
    }
