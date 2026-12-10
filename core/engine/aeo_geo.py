"""Make pages quotable (PRD 24): the methods a peer-reviewed study measured, applied to a D2C brand's own pages.

Source: Aggarwal et al., "GEO: Generative Engine Optimization", KDD 2024 (doi 10.1145/3637528.3671900). They rewrote
one of the five sources behind 10,000 questions and measured how much of the AI answer used it. What they found, and
what this module does with it:

  * Visibility is not just "named or not". Their main measure weights the words of each answer sentence that uses a
    source by how early the sentence comes (e^(-position / sentences)). `answer_share` applies the same measure to
    brand names: the share of an answer's position-weighted words that sit in sentences naming the brand.
  * What raised it (simulated engine, position-adjusted words): quotations +41%, statistics +31%, fluency +28%,
    citing sources +28%, technical terms +18%, easy words +14%, authoritative tone +10%. Keyword stuffing cut it 8%.
    On Perplexity: quotations about +21%, statistics up to +37% on how prominent the source felt.
  * The method should match the question: statistics for opinion questions, citing sources for factual ones,
    quotations for explanations. The best pair was fluency plus statistics.
  * Lower-ranked sources gained most (the fifth search result: citing sources +115%, quotations +100%, statistics
    +98%), and the top result lost. A small D2C store is usually that fifth source; this is its lever.

`page_check` reads one page (no JavaScript, as most AI readers do), measures the methods against one question, and
ranks what to add. `rewrite` asks the AI writer for a version that applies them, with the Brand Brain checking it:
numbers and quotes may only come from the page, the Brand Brain, the store's own order counts or quotes the owner
pastes; anything missing becomes an [ADD: ...] gap, never an invented figure. Nothing is published from here.

Brand wall: no client names.
"""

from __future__ import annotations

import html as _html
import math
import re
import urllib.parse
from pathlib import Path

from core.engine import aeo_insights, aeo_queries, desk_common, seo_desk

_now = desk_common.now_iso
_clean = desk_common.clean_text

PAPER = {"cite": "Aggarwal et al., GEO: Generative Engine Optimization, KDD 2024",
         "url": "https://doi.org/10.1145/3637528.3671900"}

# id, label, lift on the paper's position-adjusted measure (simulated engine), what to do
METHODS = {
    "statistics": ("Numbers", 31, "Swap vague claims for numbers: how many customers, what share came back, years "
                                  "selling, a rating and how many reviews, a measured size, weight or purity."),
    "quotations": ("Quotes", 41, "Quote real people: a customer review with a first name and city, a maker, a "
                                 "tester or an expert, in quotation marks with who said it."),
    "sources": ("Cited sources", 28, "Name where a fact comes from: the certificate and lab, the standard it meets, "
                                     "a press feature or an award, with a link."),
    "fluency": ("Easy to read", 28, "Short, clear sentences that answer the question in the first lines. "
                                    "Most sentences 8 to 25 words."),
    "stuffing": ("No keyword stuffing", -8, "Say the search phrase once or twice. Repeating it lowered visibility."),
}

# Which methods to lead with, by the question's type on the board. Statistics for opinion and comparison questions,
# cited sources for factual ones, quotations for explanations (the paper's per-category results).
_LEAD = {
    "best": ("statistics", "fluency", "quotations", "sources"),
    "vs": ("statistics", "sources", "fluency", "quotations"),
    "alternatives": ("statistics", "quotations", "fluency", "sources"),
    "persona": ("statistics", "quotations", "fluency", "sources"),
    "price": ("sources", "statistics", "fluency", "quotations"),
    "branded": ("sources", "quotations", "statistics", "fluency"),
    "howto": ("quotations", "fluency", "sources", "statistics"),
}
_KIND = {"best": "opinion", "vs": "comparison", "alternatives": "comparison", "persona": "opinion", "price": "factual",
         "branded": "factual", "howto": "explanation"}
_STOPWORDS = set("a an the for of to in on and or with by is are be what which who how best top good my your our me i "
                 "near vs versus under over than from at as it this that do does can should buy online".split())


# ------------------------------------------------------------------ the paper's visibility measure, for brand names

def answer_share(text: str, brands: list[dict]) -> dict[str, float]:
    """Per brand: position-weighted words of the sentences naming it, over the answer's words (0 to 1). A sentence
    naming several brands is split equally among them, as the paper splits a sentence citing several sources."""
    sents = aeo_insights._sentences(text or "")
    if not sents:
        return {}
    n = len(sents)
    total = sum(len(s.split()) for s in sents) or 1
    out = {b["name"]: 0.0 for b in brands}
    for i, s in enumerate(sents):
        names = [b["name"] for b in brands if any(p.search(s) for p in b["patterns"])]
        if not names:
            continue
        w = len(s.split()) * math.exp(-i / n) / len(names)
        for nm in names:
            out[nm] += w
    return {k: v / total for k, v in out.items()}


# ------------------------------------------------------------------ reading a page

def page_text(html: str) -> dict:
    """Visible words of a page as a no-JavaScript reader sees them, plus its outbound links."""
    h = re.sub(r"(?is)<(script|style|noscript|svg|template)\b.*?</\1>", " ", html or "")
    main = re.search(r"(?is)<main\b.*?</main>", h)
    body = main.group(0) if main else h
    body = re.sub(r"(?is)<(nav|header|footer)\b.*?</\1>", " ", body)
    links = re.findall(r'(?is)<a\b[^>]*href=["\'](https?://[^"\'#]+)', body)
    title = re.search(r"(?is)<title[^>]*>(.*?)</title>", h)
    text = re.sub(r"(?s)<[^>]+>", " ", re.sub(r"(?i)<(br|/p|/li|/h\d|/div|/tr)\b[^>]*>", "\n", body))
    text = _html.unescape(text)
    text = "\n".join(re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in text.split("\n"))
    text = re.sub(r"\n{2,}", "\n", text).strip()
    return {"text": text, "links": links, "title": _html.unescape(title.group(1).strip()) if title else ""}


_NUM = re.compile(r"(?i)(?:₹|rs\.?|inr|\$|£|€)\s?\d[\d,.]*|\b\d[\d,.]*\s?(?:%|percent|k\b|lakh|crore|million|customers|"
                  r"orders|reviews|ratings|stars?|years?|months|days|hours|grams?|g\b|kg|mm|cm|ml|carat|ct\b|kt\b|k gold|"
                  r"pieces|cities|countries|times|x\b)|\b\d\.\d\s?(?:/|out of)\s?5\b|\b(?:19|20)\d\d\b")
_QUOTE = re.compile(r"[\"“]([^\"”\n]{25,400})[\"”]")
_CITE = re.compile(r"(?i)\b(according to|certified by|certificate|certification|hallmark(?:ed)?|bis\b|igi\b|gia\b|"
                   r"sgl\b|tested by|lab[- ]tested|laboratory|iso \d|as seen in|featured in|award|source:|study|report by|"
                   r"dermatologist|clinically|fssai|fda\b|ce mark|ul listed)")


def _terms(question: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", question.lower()) if w not in _STOPWORDS and len(w) > 2]


def measure(text: str, links: list[str], question: str, own_host: str = "") -> dict:
    words = re.findall(r"\b[\w'’-]+\b", text)
    n = len(words) or 1
    sents = [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if len(s.split()) >= 4]
    lens = [len(s.split()) for s in sents] or [0]
    nums = _NUM.findall(text)
    quotes = _QUOTE.findall(text)
    out_links = [u for u in links if own_host and own_host not in urllib.parse.urlsplit(u).netloc.lower()
                 and not re.search(r"(facebook|instagram|twitter|x\.com|youtube|pinterest|linkedin|whatsapp|wa\.me|"
                                   r"google\.com/maps|shopify\.com|apple\.com|play\.google)", u)]
    cites = _CITE.findall(text)
    low = [w.lower() for w in words]
    reps = {t: low.count(t) for t in _terms(question)}
    top_t, top_c = max(reps.items(), key=lambda kv: kv[1]) if reps else ("", 0)
    return {"words": len(words), "numbers": len(nums), "numbers_per_100": round(100 * len(nums) / n, 1),
            "number_examples": [_clean(x) for x in nums[:6]], "quotes": len(quotes),
            "quote_examples": [_clean(q)[:120] for q in quotes[:3]], "cited": len(out_links) + len(cites),
            "cite_examples": list(dict.fromkeys([c if isinstance(c, str) else c[0] for c in cites]))[:4] + out_links[:2],
            "avg_sentence": round(sum(lens) / len(lens), 1), "long_sentences": sum(1 for x in lens if x > 30),
            "sentences": len(sents), "top_term": top_t, "top_term_pct": round(100 * top_c / n, 1)}


def _grade(m: dict) -> dict[str, dict]:
    g = {}
    s = "pass" if m["numbers_per_100"] >= 1.5 and m["numbers"] >= 3 else "warn" if m["numbers"] else "fail"
    g["statistics"] = {"status": s, "found": f"{m['numbers']} numbers ({m['numbers_per_100']} per 100 words)"
                       + (f": {', '.join(m['number_examples'][:4])}" if m["number_examples"] else "")}
    s = "pass" if m["quotes"] >= 2 else "warn" if m["quotes"] else "fail"
    g["quotations"] = {"status": s, "found": f"{m['quotes']} quotes" + (f", e.g. \"{m['quote_examples'][0][:80]}\"" if m["quote_examples"] else "")}
    s = "pass" if m["cited"] >= 2 else "warn" if m["cited"] else "fail"
    g["sources"] = {"status": s, "found": f"{m['cited']} sources named or linked" + (f": {', '.join(map(str, m['cite_examples'][:3]))}" if m["cite_examples"] else "")}
    long_share = m["long_sentences"] / (m["sentences"] or 1)
    s = "pass" if 8 <= m["avg_sentence"] <= 22 and long_share <= 0.15 else "warn" if m["avg_sentence"] <= 30 else "fail"
    g["fluency"] = {"status": s, "found": f"Sentences average {m['avg_sentence']} words; {m['long_sentences']} over 30 words"}
    if not m["sentences"]:
        g["fluency"] = {"status": "fail", "found": "No full sentences a reader without JavaScript can see"}
    s = "fail" if m["top_term_pct"] > 4 else "warn" if m["top_term_pct"] > 2.5 else "pass"
    g["stuffing"] = {"status": s, "found": f"Most repeated search word: \"{m['top_term']}\" at {m['top_term_pct']}% of words" if m["top_term_pct"] else "No search words repeated"}
    return g


def _question(root: Path, query_id: str = "") -> dict:
    geo = seo_desk._load_geo_state(root)
    prompts = [p for p in geo.get("prompts") or [] if p.get("enabled", True) not in (False, "False")]
    if query_id:
        p = next((p for p in prompts if p.get("id") == query_id), None)
        if not p:
            raise ValueError("That question is not on the board any more.")
        return p
    if not prompts:
        raise ValueError("Pick your questions on the AEO Query Board first.")
    return max(prompts, key=lambda p: float(p.get("value") or 0))


def _store_host(truth: dict) -> str:
    return urllib.parse.urlsplit((truth.get("store_url") or "").strip()).netloc.lower().removeprefix("www.")


def page_check(root: Path, url: str, query_id: str = "", fetcher=None) -> dict:
    from core.engine import seo_launch
    root = Path(root)
    url = (url or "").strip()
    if not re.match(r"^https?://", url):
        raise ValueError("Give the full page address, starting with https://")
    truth = seo_desk._brand_truth(root)
    host = _store_host(truth)
    q = _question(root, query_id)
    fetch = fetcher or seo_launch.http_fetch
    r = fetch(url, method="GET")
    if int(r.get("status") or 0) != 200:
        raise ValueError(f"The page answered {r.get('status') or 'nothing'}. Check the address.")
    html = seo_launch._text(r)
    pt = page_text(html)
    m = measure(pt["text"], pt["links"], q.get("query") or "", host)
    g = _grade(m)
    order = list(_LEAD.get(q.get("type") or "", ("statistics", "quotations", "sources", "fluency"))) + ["stuffing"]
    methods = [{"id": k, "label": METHODS[k][0], "lift": METHODS[k][1], "do": METHODS[k][2], "lead": i < 2 and k != "stuffing",
                **g[k]} for i, k in enumerate(order)]
    w = {"pass": 1.0, "warn": 0.5, "fail": 0.0}
    weights = [3, 2, 1.5, 1, 1.5]
    score = round(100 * sum(w[x["status"]] * wt for x, wt in zip(methods, weights)) / sum(weights))
    thin = m["words"] < 150
    js = thin and ("__NEXT_DATA__" in html or 'id="root"' in html or 'id="__nuxt"' in html)
    res = {"url": url, "title": pt["title"], "checked_at": _now(), "query_id": q.get("id"), "query": q.get("query"),
           "query_type": q.get("type_label") or q.get("type"), "question_kind": _KIND.get(q.get("type") or "", "general"),
           "score": score, "methods": methods, "measure": m, "thin": thin, "js_only": js,
           "excerpt": pt["text"][:1500], "paper": PAPER,
           "note": ("Most of this page's words only appear after JavaScript runs, so many AI readers see almost nothing. "
                    "Render the text on the server first; the methods below matter after that.") if js else
                   ("Under 150 words that a reader without JavaScript can see. AI answers have little here to quote.") if thin else ""}
    d = aeo_insights.load(root)
    pages = [p for p in d.get("geo_pages") or [] if not (p["url"] == url and p.get("query_id") == res["query_id"])]
    d["geo_pages"] = ([{k: v for k, v in res.items() if k != "excerpt"} | {"excerpt": res["excerpt"][:600]}] + pages)[:20]
    aeo_insights.log_event(root, "geo", f"Quotable check: {score} of 100 on {url} for \"{q.get('query')}\"", d=d)
    aeo_insights.save(root, d)
    return {"ok": True, **res}


# ------------------------------------------------------------------ the rewrite

def store_numbers(root: Path) -> list[str]:
    """True, publishable counts from the store's own orders, rounded down. Shown to the owner as such."""
    try:
        from core.engine import repeat_buyers
        rows, _ = repeat_buyers._load_orders(Path(root))
    except Exception:
        return []
    if not rows:
        return []
    orders = {r["order_id"] for r in rows}
    per: dict[str, set] = {}
    for r in rows:
        per.setdefault(r["cust"], set()).add(r["order_id"])
    custs = len(per)
    again = sum(1 for v in per.values() if len(v) >= 2)
    first = min(r["day"] for r in rows)
    last = max(r["day"] for r in rows)

    def floor_nice(x: int) -> str:
        if x < 100:
            return str(x)
        mag = 10 ** (len(str(x)) - 2)
        return f"{(x // mag) * mag:,}+"
    out = [f"{floor_nice(len(orders))} orders delivered since {first.year} (store orders, rounded down)",
           f"{floor_nice(custs)} customers (store orders, rounded down)"]
    if custs >= 50:
        out.append(f"{round(100 * again / custs)}% of customers came back for another order (store orders, {first.year} to {last.year})")
    return out


REWRITE_SCHEMA = """{"answer_first": "2 to 3 sentences that answer the question directly, as an AI answer could quote them", "sections": [{"heading": "short heading", "text": "the rewritten copy for this part of the page"}], "faq": [{"q": "a question shoppers ask", "a": "a 1 to 3 sentence answer"}], "numbers_used": [{"text": "the number as written", "from": "which fact it comes from"}], "quotes_used": [{"text": "the quote", "who": "who said it", "from": "page, owner or Brand Brain"}], "sources_named": ["certificate, standard, lab, press or award named"], "gaps": ["[ADD: what the owner should supply]"]}"""


def rewrite(root: Path, url: str, query_id: str = "", owner_quotes: str = "", *, fetcher=None, writer=None,
            checker=None) -> dict:
    from core.engine import ai_writer
    root = Path(root)
    chk = page_check(root, url, query_id, fetcher=fetcher)
    truth = seo_desk._brand_truth(root)
    lead = [m for m in chk["methods"] if m["id"] != "stuffing"]
    plan = [f"{m['label']} ({'+' if m['lift'] > 0 else ''}{m['lift']}% in the study): {m['do']} Now: {m['found']}." for m in lead
            if m["status"] != "pass"] or ["The page already uses the measured methods; tighten the answer at the top."]
    quotes = [q.strip() for q in re.split(r"\n{1,}", owner_quotes or "") if len(q.strip()) > 15][:8]
    facts = {"question": chk["query"], "question_kind": chk["question_kind"], "page_title": chk["title"],
             "page_text": chk["excerpt"], "brand": truth.get("brand_name"), "category": truth.get("category"),
             "usps": truth.get("usps"), "story": truth.get("story"), "best_sellers": truth.get("best_sellers"),
             "price_range": truth.get("price_range"), "policies": truth.get("policy_texts"),
             "store_numbers": store_numbers(root), "owner_quotes": quotes,
             "quotes_on_page": chk["measure"]["quote_examples"], "numbers_on_page": chk["measure"]["number_examples"]}
    brief = ("Rewrite this page so AI answers to the question quote it. Apply, in this order: " + " | ".join(plan) +
             " Rules: every number must come from page_text, numbers_on_page, store_numbers, usps, story, price_range or "
             "policies, written as given. Every quote must come from owner_quotes or quotes_on_page, word for word, "
             "with who said it. Name a certificate, lab, standard, press feature or award only if the facts name it. "
             "When a method needs a fact you do not have, write a gap like [ADD: average rating and number of reviews] "
             "and list it in gaps. Never invent a figure, a quote, a review or a source. Say the search phrase at most "
             "twice. Short sentences. Open with the direct answer.")
    res = ai_writer.write_checked(root, job="aeo_quotable_page", brief=brief, facts=facts, voice=truth.get("voice") or {},
                                  schema=REWRITE_SCHEMA, banned_claims=truth.get("banned_claims") or (),
                                  writer=writer, checker=checker)
    data = (res.get("data") or {}) if res.get("ok") else {}
    allowed = " ".join([chk["excerpt"], " ".join(quotes), str(facts["usps"]), str(facts["story"]),
                        " ".join(facts["store_numbers"]), str(facts["price_range"]), str(facts["policies"])]).lower()
    flagged = []
    for qd in data.get("quotes_used") or []:
        t = re.sub(r"\s+", " ", str(qd.get("text") or "")).strip(" \"“”").lower()
        if t and t[:40] not in re.sub(r"\s+", " ", allowed):
            flagged.append(f"Quote not found in your page or pasted quotes: \"{t[:80]}\". Remove it or paste its source.")
    out = {"ok": True, "url": url, "query": chk["query"], "check": {k: chk[k] for k in ("score", "methods", "note")},
           "written": bool(data), "draft": data, "open_issues": (res.get("open_issues") or []) + flagged,
           "note": "" if data else "No writer reached (the AI is off or not signed in). The checklist above still applies.",
           "at": _now()}
    d = aeo_insights.load(root)
    d.setdefault("geo_drafts", {})[f"{url}|{chk['query_id']}"] = out
    d["geo_drafts"] = dict(list(d["geo_drafts"].items())[-10:])
    aeo_insights.log_event(root, "geo", f"Quotable rewrite drafted for {url}", d=d)
    aeo_insights.save(root, d)
    return out


def state(root: Path) -> dict:
    d = aeo_insights.load(Path(root))
    truth = seo_desk._brand_truth(Path(root))
    pages = [p["url"] for p in (d.get("agent_ready") or {}).get("pages") or []]
    store = (truth.get("store_url") or "").rstrip("/")
    return {"pages": d.get("geo_pages") or [], "drafts": d.get("geo_drafts") or {}, "paper": PAPER,
            "suggested_urls": ([store + "/"] if store else []) + pages[:5],
            "methods": [{"id": k, "label": v[0], "lift": v[1], "do": v[2]} for k, v in METHODS.items()]}
