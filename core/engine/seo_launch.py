"""SEO launch and watch for a D2C store (PRD 23).

The parts of a new-domain SEO playbook that matter to an online store, as checks the owner can run and a weekly
read of Search Console:

  Launch checks (live, read only): one canonical host reached in one hop; no stray noindex on the home, product and
  collection templates; canonical tags that match the sitemap; a sitemap index split by template with honest lastmod
  dates; WebSite and Organization structured data with sameAs profiles; a favicon search can show; real <a href> links
  to products and collections in the raw HTML; search bots allowed in robots.txt. The technical audit on the next tab
  goes deeper on AI bots, llms.txt and product schema; these checks do not repeat it.

  Set-up steps only the owner can do (ticked by hand): Search Console as a Domain property, Bing Webmaster Tools import,
  IndexNow, Cloudflare's AI crawler settings, a GA4 "AI assistants" channel, the Generative AI report.

  Watch (from a Search Console queries export): brand vs non-brand, question queries, and queries on page 2 and 3
  (positions 11 to 30) that one better page could lift. The regexes to paste into Search Console and GA4 are built
  from the brand's own names.

  Pages to build: the commercial pages a D2C store needs ("<product> for <occasion>", "<rival> alternative",
  "<brand> vs <rival>", "<product> under <price>", and a store page per city when the brand has shops), each with the
  question it answers, then the guides that support it.

  Community: the forum threads the AIs already cite (from the AEO board), and the rules that keep posts from being
  removed.

Fix packs: every warn or fail check carries a ready-to-paste fix for the store's platform (Shopify, Next.js or any
site): where to paste it and the code. They are suggestions only; nothing is sent to the store.

Google: pull_google reads Search Console and GA4 directly (core/connect/google_search.py, read only) into the same
gsc rows a CSV import fills, plus a GA4 block of AI-assistant sessions. The CSV import still works.

Nothing here writes to the store or posts anywhere. Brand wall: no client names.
"""

from __future__ import annotations

import csv
import io
import json
import re
import struct
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from core.engine import aeo_queries, aeo_site, desk_common, seo_desk

_now = desk_common.now_iso
_clean = desk_common.clean_text
MAX_BODY = 3_000_000

MANUAL_STEPS: list[dict] = [
    {"id": "gsc_domain", "group": "Search Console", "title": "Add the site to Search Console as a Domain property",
     "how": "Search Console > Add property > Domain. Add the TXT record at your DNS host, verify, and leave it there. "
            "A Domain property covers www and non-www, http and https in one place."},
    {"id": "gsc_sitemaps", "group": "Search Console", "title": "Submit every child sitemap, not only the index",
     "how": "Sitemaps > add each child (products, collections, pages, blogs). Indexing > Pages then shows one template "
            "at 90% indexed and another at 20%, instead of one blended number."},
    {"id": "request_home", "group": "Search Console", "title": "Request indexing for the home page, then the top pages",
     "how": "URL Inspection > the home page > Request indexing. Then your best collection and best product pages. "
            "There is a daily limit, and asking again does not make it faster."},
    {"id": "live_test", "group": "Search Console", "title": "Look at what Google renders for a product page",
     "how": "URL Inspection > Test live URL > View tested page. If the price, the add-to-cart text or the links to other "
            "products are missing there, they are missing for the crawler too."},
    {"id": "bing_import", "group": "Bing", "title": "Import the site into Bing Webmaster Tools from Search Console",
     "how": "Bing Webmaster Tools > Import from Google Search Console. It takes a minute. Its AI Performance report shows "
            "when Copilot and Bing's AI answers cite your pages."},
    {"id": "indexnow", "group": "Bing", "title": "Set up IndexNow so new products reach Bing the same day",
     "how": "Shopify: Bing's IndexNow app, or a sitemap ping from your feed app. Own build: host /<key>.txt with the key "
            "inside and POST changed URLs to api.indexnow.org/indexnow. Google is not part of IndexNow."},
    {"id": "cloudflare_ai", "group": "Crawlers", "title": "If you use Cloudflare, check its AI crawler settings",
     "how": "Security > Bots > AI crawlers. Blocking 'Training' can also block Googlebot and Bingbot. Allow the search "
            "bots (OAI-SearchBot, PerplexityBot, Claude-SearchBot, Googlebot, Bingbot)."},
    {"id": "ga4_ai", "group": "Analytics", "title": "Make an 'AI assistants' channel in GA4",
     "how": "Admin > Data display > Channel groups > copy the default group > add a channel 'AI assistants' where Source "
            "matches the regex below, and move it above Referral so it is checked first."},
    {"id": "gen_ai_report", "group": "Analytics", "title": "Check the Generative AI report in Search Console every month",
     "how": "Performance > Generative AI (AI Overviews and AI Mode). If it is not there yet, the site has not had enough "
            "AI impressions. Look again next month."},
    {"id": "brand_split", "group": "Analytics", "title": "Save the brand and non-brand filters in Search Console",
     "how": "Performance > Search results > Query > Custom (regex) > paste the brand regex below. 'Matches' is brand, "
            "'Doesn't match' is non-brand. Screenshot both lines every week."},
]

COMMUNITY_RULES: list[str] = [
    "Search Reddit for the problem your product solves, not your product. Sort by top of the past year and note which "
    "communities the threads with real comment counts live in. A small community where people ask your exact question "
    "beats a giant general one.",
    "Read each community's sidebar, wiki and pinned posts before every post. Rules change.",
    "Most of what you post should not be about your product. Many communities use a 9 to 1 rule.",
    "Say it is your brand in the first line whenever you mention it. Quora and Stack Exchange require it.",
    "Lead with the answer, the numbers or the demo. 'I made X, here is the link' is what gets removed.",
    "Do not paste the same post into several communities on the same day.",
    "Answer every comment in the first hour.",
    "Leave the link out. A useful answer that names the brand makes people search for it, and branded searches are "
    "what a store's domain needs most.",
    "Never post fake reviews or ask friends to upvote. Both get accounts banned and break consumer law in many countries.",
]

WATCH_METRICS: list[str] = [
    "Brand vs non-brand impressions and clicks, every week.",
    "Indexed vs submitted, per child sitemap.",
    "How many queries sit in positions 11 to 30, and how many move into the top 10.",
    "Clicks in the Generative AI report.",
    "Sessions in the GA4 'AI assistants' channel.",
    "Which pages Bing's AI Performance report says are cited.",
    "Orders from organic and AI traffic. Traffic without orders is just a nicer chart.",
]

AI_SOURCE_REGEX = ".*(chatgpt|openai|perplexity|copilot|gemini|claude).*"
QUESTION_REGEX = r"^(who|what|why|how|when|where|which|is|are|can|does|do|should)\b"


# ------------------------------------------------------------------ state

def _path(root: Path) -> Path:
    return seo_desk._desk_dir(root) / "launch.json"


def _load(root: Path) -> dict:
    data = desk_common.read_json(_path(root), {}) or {}
    data.setdefault("checks", [])
    data.setdefault("manual", {})
    data.setdefault("gsc", {})
    return data


def _save(root: Path, data: dict) -> None:
    data["updated_at"] = _now()
    desk_common.write_json(_path(root), data)


# ------------------------------------------------------------------ fetch (no redirects followed, so hops can be counted)

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib signature
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def http_fetch(url: str, *, method: str = "GET", timeout: int = 15) -> dict:
    req = urllib.request.Request(url, method=method, headers={"User-Agent": aeo_site.BROWSER_UA, "Accept": "*/*"})
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            body = resp.read(MAX_BODY) if method == "GET" else b""
            return {"status": resp.status, "headers": {k.lower(): v for k, v in resp.headers.items()}, "body": body, "url": url}
    except urllib.error.HTTPError as e:
        hdrs = {k.lower(): v for k, v in (e.headers or {}).items()}
        try:
            body = e.read(MAX_BODY) if method == "GET" else b""
        except Exception:
            body = b""
        return {"status": e.code, "headers": hdrs, "body": body, "url": url}
    except Exception as e:
        return {"status": 0, "headers": {}, "body": b"", "url": url, "error": str(e)[:160]}


def _follow(fetch, url: str, max_hops: int = 6) -> dict:
    hops: list[dict] = []
    cur = url
    for _ in range(max_hops):
        r = fetch(cur, method="GET")
        st = int(r.get("status") or 0)
        if st in (301, 302, 303, 307, 308) and r.get("headers", {}).get("location"):
            nxt = urllib.parse.urljoin(cur, r["headers"]["location"])
            hops.append({"from": cur, "to": nxt, "status": st})
            cur = nxt
            continue
        return {"start": url, "final": cur, "status": st, "hops": hops, "error": r.get("error", ""), "resp": r}
    return {"start": url, "final": cur, "status": 0, "hops": hops, "error": "Too many redirects", "resp": {}}


def _text(r: dict) -> str:
    return (r.get("body") or b"").decode("utf-8", errors="replace")


# ------------------------------------------------------------------ HTML bits

def _meta_robots(html: str) -> str:
    m = re.search(r'<meta[^>]+name=["\'](?:robots|googlebot)["\'][^>]*>', html, re.I)
    if not m:
        return ""
    c = re.search(r'content=["\']([^"\']*)', m.group(0), re.I)
    return (c.group(1) if c else "").lower()


def _canonical(html: str) -> str:
    for m in re.finditer(r"<link[^>]+>", html, re.I):
        tag = m.group(0)
        if re.search(r'rel=["\']canonical["\']', tag, re.I):
            h = re.search(r'href=["\']([^"\']+)', tag, re.I)
            return h.group(1).strip() if h else ""
    return ""


def _json_ld(html: str) -> list[dict]:
    out: list[dict] = []
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.I | re.S):
        try:
            data = json.loads(m.group(1).strip())
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                out.append(node)
                for v in node.values():
                    if isinstance(v, (list, dict)):
                        stack.extend(v if isinstance(v, list) else [v])
            elif isinstance(node, list):
                stack.extend(node)
    return out


def _types(node: dict) -> set[str]:
    t = node.get("@type")
    return {str(x) for x in (t if isinstance(t, list) else [t]) if x}


def _anchors(html: str, host: str) -> list[str]:
    out = []
    for m in re.finditer(r"<a\s[^>]*href=[\"']([^\"'#]+)", html, re.I):
        href = m.group(1).strip()
        if href.startswith(("mailto:", "tel:", "javascript:")):
            continue
        u = urllib.parse.urlsplit(urllib.parse.urljoin(f"https://{host}/", href))
        if desk_common.normalize_host(u.netloc) == desk_common.normalize_host(host):
            out.append(u.path or "/")
    return out


def _icon_size(raw: bytes) -> int:
    """Largest side of a PNG or ICO, 0 if unknown."""
    if raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) >= 24:
        w, h = struct.unpack(">II", raw[16:24])
        return max(w, h)
    if raw[:4] == b"\x00\x00\x01\x00" and len(raw) >= 6:
        n = struct.unpack("<H", raw[4:6])[0]
        best = 0
        for i in range(min(n, 16)):
            off = 6 + 16 * i
            if len(raw) < off + 2:
                break
            w = raw[off] or 256
            best = max(best, w)
        return best
    if b"<svg" in raw[:400]:
        return 512
    return 0


# ------------------------------------------------------------------ sitemaps

def _xml_locs(xml: str) -> tuple[str, list[tuple[str, str]]]:
    """('index' | 'urlset' | '', [(loc, lastmod)])."""
    kind = "index" if re.search(r"<sitemapindex", xml, re.I) else ("urlset" if re.search(r"<urlset", xml, re.I) else "")
    items = []
    for m in re.finditer(r"<(?:url|sitemap)>(.*?)</(?:url|sitemap)>", xml, re.I | re.S):
        block = m.group(1)
        loc = re.search(r"<loc>\s*([^<]+?)\s*</loc>", block, re.I)
        lm = re.search(r"<lastmod>\s*([^<]+?)\s*</lastmod>", block, re.I)
        if loc:
            items.append((_html_unescape(loc.group(1)), (lm.group(1) if lm else "")[:10]))
    return kind, items


def _html_unescape(s: str) -> str:
    return s.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")


def _template_of(url: str) -> str:
    low = url.lower()
    for key, words in (("products", ("product",)), ("collections", ("collection", "category")),
                       ("blogs", ("blog", "article", "post")), ("pages", ("page",))):
        if any(w in low for w in words):
            return key
    return "other"


# ------------------------------------------------------------------ the checks

def _check(cid: str, group: str, title: str, status: str, detail: str, fix: str = "", evidence=None) -> dict:
    return {"id": cid, "group": group, "title": title, "status": status, "detail": detail, "fix": fix,
            "evidence": evidence or []}


def run_checks(root: Path, fetcher=None) -> dict:
    """Read the live store and grade each launch check pass / warn / fail. Read only: nothing is changed."""
    root = Path(root)
    fetch = fetcher or http_fetch
    truth = seo_desk._brand_truth(root)
    store = truth.get("store_url") or ""
    if not store:
        raise ValueError("No store address in the Brand Brain. Add the store domain first.")
    sp = urllib.parse.urlsplit(store)
    host = sp.netloc.lower()
    apex = host[4:] if host.startswith("www.") else host
    checks: list[dict] = []

    # 1. one canonical host, one hop
    variants = [f"http://{apex}/", f"http://www.{apex}/", f"https://{apex}/", f"https://www.{apex}/"]
    chains = [_follow(fetch, v) for v in variants]
    finals = {urllib.parse.urlsplit(c["final"]).netloc.lower() for c in chains if c["status"] == 200}
    worst = max((len(c["hops"]) for c in chains), default=0)
    ev = [f"{c['start']} -> " + (" -> ".join(h["to"] for h in c["hops"]) or "(no redirect)") + f" [{c['status'] or c['error']}]" for c in chains]
    main = chains[2] if chains[2]["status"] == 200 else next((c for c in chains if c["status"] == 200), chains[0])
    canon_host = urllib.parse.urlsplit(main["final"]).netloc.lower() if main["status"] == 200 else host
    if len(finals) > 1:
        checks.append(_check("canonical_host", "Address", "One main address for the store", "fail",
                             f"The store answers on {len(finals)} addresses: {', '.join(sorted(finals))}.",
                             "Pick www or non-www and 301 every other version to it.", ev))
    elif worst > 1:
        checks.append(_check("canonical_host", "Address", "One main address for the store", "warn",
                             f"Every version reaches {canon_host}, but one takes {worst} redirects.",
                             "Point every version straight at the final https address in one 301.", ev))
    elif not finals:
        checks.append(_check("canonical_host", "Address", "One main address for the store", "fail",
                             "The store did not answer with a 200 on any version.", "Check the domain and hosting.", ev))
    else:
        checks.append(_check("canonical_host", "Address", "One main address for the store", "pass",
                             f"Every version reaches https://{canon_host} in one hop or less.", "", ev))

    home_r = main.get("resp") or {}
    home = _text(home_r)
    base = f"https://{canon_host}"

    # robots.txt and sitemaps
    rob = fetch(f"{base}/robots.txt", method="GET")
    robots = _text(rob) if int(rob.get("status") or 0) == 200 else ""
    sm_urls = [m.strip() for m in re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots)]
    sm_root = sm_urls[0] if sm_urls else f"{base}/sitemap.xml"
    smr = fetch(sm_root, method="GET")
    sm_kind, sm_items = _xml_locs(_text(smr)) if int(smr.get("status") or 0) == 200 else ("", [])
    children: list[dict] = []
    all_urls: list[tuple[str, str]] = []
    if sm_kind == "index":
        for loc, _ in sm_items[:8]:
            cr = fetch(loc, method="GET")
            ck, citems = _xml_locs(_text(cr)) if int(cr.get("status") or 0) == 200 else ("", [])
            children.append({"url": loc, "template": _template_of(loc), "urls": len(citems), "status": cr.get("status")})
            all_urls += citems
    elif sm_kind == "urlset":
        all_urls = sm_items

    # 2. sitemap split by template
    if not sm_kind:
        checks.append(_check("sitemap_split", "Sitemaps", "A sitemap index split by page type", "fail",
                             f"No sitemap found at {sm_root}.", "Publish /sitemap.xml and list it in robots.txt on a Sitemap: line."))
    else:
        temps = {c["template"] for c in children}
        listed = "listed in robots.txt" if sm_urls else "NOT listed in robots.txt"
        if sm_kind == "index" and len(temps - {"other"}) >= 2:
            checks.append(_check("sitemap_split", "Sitemaps", "A sitemap index split by page type", "pass" if sm_urls else "warn",
                                 f"Index with {len(children)} child sitemaps ({', '.join(sorted(temps))}); {listed}.",
                                 "" if sm_urls else "Add 'Sitemap: <index url>' to robots.txt.",
                                 [f"{c['url']}: {c['urls']} URLs" for c in children]))
        else:
            mix = {}
            for u, _ in all_urls:
                mix[_template_of(u)] = mix.get(_template_of(u), 0) + 1
            checks.append(_check("sitemap_split", "Sitemaps", "A sitemap index split by page type", "warn",
                                 f"One sitemap holds {len(all_urls)} URLs ({', '.join(f'{v} {k}' for k, v in mix.items()).replace('other', 'with no type in the address')}); {listed}.",
                                 "Split it into one sitemap per type (products, collections, pages, blog) under one index, so Search Console shows indexing per type."))

    # 3. honest lastmod
    dates = [d for _, d in all_urls if d]
    if dates:
        top = max(set(dates), key=dates.count)
        share = dates.count(top) / len(dates)
        if share >= 0.8 and len(dates) >= 20:
            checks.append(_check("lastmod", "Sitemaps", "lastmod dates change only when a page changes", "warn",
                                 f"{round(share * 100)}% of {len(dates)} URLs carry the same date ({top}).",
                                 "Stamp lastmod only when a page really changes. Google ignores dates it cannot trust."))
        else:
            checks.append(_check("lastmod", "Sitemaps", "lastmod dates change only when a page changes", "pass",
                                 f"{len(set(dates))} different dates across {len(dates)} URLs."))
    elif sm_kind:
        checks.append(_check("lastmod", "Sitemaps", "lastmod dates change only when a page changes", "warn",
                             "The sitemap has no lastmod dates.", "Add lastmod and set it only when the page changes."))

    # sample pages: a product and a collection
    product_url = next((p.get("url") for p in truth.get("catalog") or [] if p.get("url")), "")
    if not product_url:
        product_url = next((u for u, _ in all_urls if _template_of(u) == "products"), "")
    coll_url = next((u for u, _ in all_urls if _template_of(u) == "collections" and not u.rstrip("/").endswith("collections")), "")
    pages = [("Home", base + "/", home_r)]
    for label, u in (("Product", product_url), ("Collection", coll_url)):
        if u:
            pr = _follow(fetch, u)
            pages.append((label, pr["final"], pr.get("resp") or {}))

    # 4. no stray noindex
    blocked = []
    for label, u, r in pages:
        xr = str((r.get("headers") or {}).get("x-robots-tag") or "").lower()
        mr = _meta_robots(_text(r))
        if "noindex" in xr or "noindex" in mr:
            blocked.append(f"{label} ({u}): " + ("X-Robots-Tag " + xr if "noindex" in xr else "meta robots " + mr))
    checks.append(_check("noindex", "Indexing", "No leftover noindex on key templates", "fail" if blocked else "pass",
                         ("Blocked from Google: " + "; ".join(blocked)) if blocked else f"Home, product and collection pages can be indexed ({len(pages)} checked).",
                         "Remove the noindex (often left from a staging site)." if blocked else "",
                         [f"{label}: {u}" for label, u, _ in pages]))

    # 5. canonical tags match the address and the sitemap
    sitemap_set = {u.rstrip("/") for u, _ in all_urls}
    problems, ev = [], []
    for label, u, r in pages:
        c = _canonical(_text(r))
        ev.append(f"{label}: {c or '(none)'}")
        if not c:
            problems.append(f"{label} has no canonical tag")
            continue
        cu = urllib.parse.urlsplit(c)
        if cu.scheme != "https" or desk_common.normalize_host(cu.netloc) != desk_common.normalize_host(canon_host) or cu.netloc.lower() != canon_host:
            problems.append(f"{label} canonical points at {cu.scheme}://{cu.netloc}, not https://{canon_host}")
        elif cu.query:
            problems.append(f"{label} canonical carries parameters")
        elif label != "Home" and sitemap_set and c.rstrip("/") not in sitemap_set:
            problems.append(f"{label} canonical is not the URL in the sitemap")
    checks.append(_check("canonical_tags", "Indexing", "Canonical tag = page address = sitemap URL", "warn" if problems else "pass",
                         "; ".join(problems) if problems else "Self-referencing https canonicals that match the sitemap.",
                         "Make the canonical, the sitemap URL and your internal links the exact same string." if problems else "", ev))

    # 6. WebSite and Organization structured data
    nodes = _json_ld(home)
    site = next((n for n in nodes if "WebSite" in _types(n)), None)
    org = next((n for n in nodes if _types(n) & {"Organization", "Corporation", "OnlineStore", "Store", "JewelryStore", "ClothingStore", "LocalBusiness"}), None)
    same_as = (org or {}).get("sameAs") or []
    same_as = same_as if isinstance(same_as, list) else [same_as]
    s_status = "pass" if site and site.get("name") else "warn"
    checks.append(_check("website_schema", "Brand", "WebSite markup with the brand name", s_status,
                         (f"WebSite name '{site.get('name')}'" + (f", alternateName '{site.get('alternateName')}'" if site.get("alternateName") else ", no alternateName"))
                         if site else "No WebSite structured data on the home page.",
                         "" if s_status == "pass" and site.get("alternateName") else
                         "Add WebSite JSON-LD on the home page with name and alternateName. Google uses it for the site name it shows."))
    o_status = "pass" if org and org.get("logo") and len(same_as) >= 2 else ("warn" if org else "fail")
    checks.append(_check("org_schema", "Brand", "Organization markup with logo and profiles (sameAs)", o_status,
                         (f"{'/'.join(sorted(_types(org)))} with " + ("a logo" if org.get("logo") else "no logo") + f" and {len(same_as)} sameAs profiles.")
                         if org else "No Organization structured data on the home page.",
                         "" if o_status == "pass" else "Add Organization JSON-LD with your logo and sameAs links to every profile you own (Instagram, Facebook, YouTube, LinkedIn, marketplace stores).",
                         [str(x) for x in same_as[:8]]))

    # 7. favicon
    icons = re.findall(r"<link[^>]+rel=[\"'][^\"']*icon[^\"']*[\"'][^>]*>", home, re.I)
    best, ev = 0, []
    for tag in icons[:6]:
        sz = re.search(r'sizes=["\'](\d+)x(\d+)', tag, re.I)
        href = re.search(r'href=["\']([^"\']+)', tag, re.I)
        if sz:
            best = max(best, int(sz.group(1)))
        elif href:
            ir = fetch(urllib.parse.urljoin(base + "/", href.group(1)), method="GET")
            if int(ir.get("status") or 0) == 200:
                best = max(best, _icon_size(ir.get("body") or b""))
        if href:
            ev.append(href.group(1)[:120])
    if not icons:
        ir = fetch(base + "/favicon.ico", method="GET")
        best = _icon_size(ir.get("body") or b"") if int(ir.get("status") or 0) == 200 else 0
        ev.append("/favicon.ico")
    checks.append(_check("favicon", "Brand", "A favicon of 48 px or larger", "pass" if best >= 48 else "warn",
                         f"Largest icon found: {best or 'unknown'} px.",
                         "" if best >= 48 else "Add a square PNG icon of at least 48 x 48 (192 x 192 is safe) with a <link rel=\"icon\" sizes=...>.", ev))

    # 8. real links in the raw HTML
    links = _anchors(home, canon_host)
    shop_links = [p for p in links if re.search(r"/(products?|collections?|shop|category|[a-z0-9-]+-\d{2}k|[a-z-]{12,})", p)]
    l_status = "pass" if len(set(links)) >= 15 else ("warn" if links else "fail")
    checks.append(_check("real_links", "Indexing", "Real <a href> links to products and collections in the raw HTML", l_status,
                         f"{len(set(links))} internal links in the raw home page HTML, {len(set(shop_links))} to shop pages.",
                         "" if l_status == "pass" else "Render menu and product links as <a href> in the HTML. Crawlers do not click buttons or run onclick handlers.",
                         sorted(set(links))[:10]))

    # 9. search bots allowed
    bots = ("Googlebot", "Bingbot", "OAI-SearchBot", "PerplexityBot", "Claude-SearchBot")
    groups = aeo_site.robots_groups(robots) if robots else {}
    blocked_bots = [b for b in bots if groups and aeo_site.is_blocked(groups, b, "/")]
    checks.append(_check("search_bots", "Crawlers", "Search bots can crawl the store", "fail" if blocked_bots else "pass",
                         ("robots.txt blocks: " + ", ".join(blocked_bots)) if blocked_bots else ("robots.txt lets Google, Bing and the AI search bots in." if robots else "No robots.txt (everything is allowed)."),
                         "Allow these bots. Blocking GPTBot (training) is fine; blocking OAI-SearchBot hides you from ChatGPT search." if blocked_bots else ""))

    # what the fix packs need to know about the store (platform, share image, search page, profiles, blocked bots)
    facts = {"platform": detect_platform(home), "og_image": _og_image(home, base), "has_search": _has_search(home),
             "socials": _profile_links(home, same_as), "host": canon_host, "sitemap_root": sm_root,
             "sitemap_listed": bool(sm_urls), "blocked_bots": blocked_bots, "robots_found": bool(robots)}
    data = _load(root)
    data.update({"checks": checks, "ran_at": _now(), "host": canon_host, "site": facts,
                 "sitemap": {"root": sm_root, "kind": sm_kind, "children": children, "urls": len(all_urls)}})
    _save(root, data)
    return get_state(root)


def set_manual(root: Path, step_id: str, done: bool) -> dict:
    if step_id not in {s["id"] for s in MANUAL_STEPS}:
        raise ValueError("Unknown step")
    data = _load(root)
    if done:
        data["manual"][step_id] = _now()
    else:
        data["manual"].pop(step_id, None)
    _save(root, data)
    return get_state(root)


# ------------------------------------------------------------------ fix packs: a ready-to-paste fix for each failed check

PLATFORM_LABEL = {"shopify": "Shopify", "nextjs": "Next.js", "generic": "your site"}
SEARCH_BOTS = ("Googlebot", "Bingbot", "OAI-SearchBot", "PerplexityBot", "Claude-SearchBot")
# Bots with their own group in robots.txt skip the "User-agent: *" rules, so on Shopify each group repeats these.
SHOPIFY_PRIVATE = ("/admin", "/cart", "/orders", "/checkouts/", "/checkout", "/account", "/search")
_PROFILE_HOSTS = ("instagram.com", "facebook.com", "youtube.com", "linkedin.com", "x.com", "twitter.com", "pinterest.com",
                  "tiktok.com", "threads.net", "threads.com", "wikipedia.org", "wikidata.org", "crunchbase.com")
_NOT_PROFILE = re.compile(r"^/?(sharer|share|intent|dialog|plugins|hashtag|search|explore|watch|embed|p/|reel/|status/|"
                          r"login|signup|help|privacy|policies|terms)", re.I)
LOGO_PLACEHOLDER = "REPLACE-WITH-YOUR-LOGO-URL (a square PNG, 112 x 112 px or larger)"
PROFILE_PLACEHOLDERS = ["REPLACE-WITH-YOUR-INSTAGRAM-URL", "REPLACE-WITH-YOUR-FACEBOOK-URL", "REPLACE-WITH-YOUR-YOUTUBE-URL"]
UNTOUCHED = "Nothing was changed on your store. Paste this yourself, then run the checks again."
RICH_TEST = "Test the home page in Google's Rich Results Test (search.google.com/test/rich-results)."


def detect_platform(html: str) -> str:
    """shopify | nextjs | generic, from the raw home page HTML."""
    text = html or ""
    if "cdn.shopify.com" in text or "Shopify.theme" in text:
        return "shopify"
    if "__NEXT_DATA__" in text or "/_next/" in text:
        return "nextjs"
    return "generic"


def _og_image(html: str, base: str) -> str:
    for m in re.finditer(r"<meta[^>]+>", html or "", re.I):
        tag = m.group(0)
        if re.search(r'(?:property|name)=["\']og:image(?::secure_url)?["\']', tag, re.I):
            c = re.search(r'content=["\']([^"\']+)', tag, re.I)
            if c:
                u = _html_unescape(c.group(1).strip())
                u = "https:" + u if u.startswith("//") else u
                return urllib.parse.urljoin(base + "/", u)
    return ""


def _has_search(html: str) -> bool:
    return bool(re.search(r'action=["\'][^"\']*/search\b', html or "", re.I))


def _profile_url(url: str) -> str:
    """The clean profile address if url is a social or reference profile, else ''."""
    try:
        sp = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return ""
    if sp.scheme not in ("http", "https"):
        return ""
    host = sp.netloc.lower()
    for pre in ("www.", "m.", "en."):
        host = host[len(pre):] if host.startswith(pre) else host
    if not any(host == h or host.endswith("." + h) for h in _PROFILE_HOSTS):
        return ""
    path = sp.path.rstrip("/")
    if not path.strip("/") or _NOT_PROFILE.search(path.lstrip("/")):
        return ""
    keep_www = host.count(".") == 1 and host not in ("x.com", "threads.net", "threads.com")
    return f"https://{'www.' if keep_www else ''}{host}{path}"


def _dedupe(items) -> list[str]:
    seen, out = set(), []
    for x in items:
        if x and x.lower() not in seen:
            seen.add(x.lower())
            out.append(x)
    return out


def _profile_links(html: str, same_as) -> list[str]:
    found = [_profile_url(h) for h in re.findall(r'href=["\']([^"\']+)', html or "", re.I)]
    found += [_profile_url(x) for x in (same_as or [])]
    return _dedupe(found)[:10]


def _brand_profiles(root: Path) -> list[str]:
    """Profile addresses written anywhere in the Brand Brain (brand_brain.json and its notes)."""
    from core.engine import brand_brain
    texts = []
    try:
        texts.append((Path(root) / "brand_brain.json").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        pass
    for name in ("brand-guidelines.md", "brain.md", "README.md"):
        try:
            texts.append(brand_brain._read_text(root, name))
        except Exception:
            continue
    urls = re.findall(r"https?://[^\s\"'<>()\[\]|,]+", "\n".join(texts))
    return _dedupe(_profile_url(u.rstrip(".;:")) for u in urls)[:10]


def _ld(obj: dict) -> str:
    return '<script type="application/ld+json">\n' + json.dumps(obj, indent=2, ensure_ascii=False) + "\n</script>"


def _ld_for(platform: str, obj: dict) -> tuple[str, str]:
    """(code, language) for a home-page JSON-LD block on this platform."""
    if platform == "shopify":
        return "{% if request.page_type == 'index' %}\n" + _ld(obj) + "\n{% endif %}", "liquid"
    if platform == "nextjs":
        return ("const jsonLd = " + json.dumps(obj, indent=2, ensure_ascii=False) + ";\n\n"
                "// Inside the JSX the home page returns:\n"
                '<script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }} />'), "tsx"
    return _ld(obj), "html"


def _ld_where(platform: str, kind: str) -> list[str]:
    if platform == "shopify":
        return ["Shopify admin > Online Store > Themes > on the live theme, open the ... menu > Edit code.",
                f'Open layout/theme.liquid and search it for "{kind}". If the theme already has a {kind} block, change '
                "that one instead of adding a second.",
                "Otherwise paste this just above </head> and save.", RICH_TEST]
    if platform == "nextjs":
        return ["Open app/page.tsx (App Router) or pages/index.tsx (Pages Router).",
                "Put the const above the component and the <script> line inside the JSX it returns.",
                "Deploy.", RICH_TEST]
    return ["Open the template or page builder that makes your home page.",
            "Paste this inside <head>. If you cannot reach <head>, the page body works too.", "Publish.", RICH_TEST]


def _alt_names(truth: dict, host: str) -> list[str]:
    name = str(truth.get("brand_name") or "").strip()
    alts = [a for a in (truth.get("aliases") or []) if "." not in str(a) and str(a).strip().lower() != name.lower()]
    apex = host[4:] if host.startswith("www.") else host
    return _dedupe([str(a).strip() for a in alts] + ([apex] if apex else []))[:3]


def _robots_lines(platform: str, bots, base: str) -> str:
    out = []
    for b in bots:
        out.append(f"User-agent: {b}")
        out.append("Allow: /")
        if platform == "shopify":
            out += [f"Disallow: {p}" for p in SHOPIFY_PRIVATE]
        out.append("")
    out.append(f"Sitemap: {base}/sitemap.xml")
    return "\n".join(out)


def fix_pack(check: dict, facts: dict, truth: dict, profiles: list[str] | None = None) -> dict | None:
    """Ready-to-paste fix for one warn / fail check: {platform, platform_label, where, code, lang, find, note,
    untouched}. It only suggests: nothing is sent to the store."""
    if check.get("status") not in ("warn", "fail"):
        return None
    cid = check.get("id")
    p = facts.get("platform") or "generic"
    host = facts.get("host") or urllib.parse.urlsplit(truth.get("store_url") or "").netloc.lower()
    base = f"https://{host}" if host else (truth.get("store_url") or "https://example.com")
    apex = host[4:] if host.startswith("www.") else host
    other = apex if host.startswith("www.") else f"www.{apex}"
    brand = truth.get("brand_name") or "Your brand"
    where: list[str] = []
    code, lang, find, note = "", "text", "", ""

    if cid == "canonical_host":
        if p == "shopify":
            where = ["Shopify admin > Settings > Domains.", f"Set {host} as the primary domain.",
                     "Turn on 'Redirect all traffic to this domain'. Shopify then sends every other version there in one hop.",
                     "If Cloudflare sits in front of Shopify, remove extra redirect rules that add a second hop."]
            note = "Shopify makes the redirects itself. There is no code to paste."
        elif p == "nextjs":
            code = ("// next.config.js (or next.config.mjs): one 301 from the other host to the main one\n"
                    "module.exports = {\n  async redirects() {\n    return [\n      {\n        source: '/:path*',\n"
                    f"        has: [{{ type: 'host', value: '{other}' }}],\n        destination: '{base}/:path*',\n"
                    "        permanent: true,\n      },\n    ]\n  },\n}")
            lang = "js"
            where = [f"On Vercel: Project > Settings > Domains, set {other} to redirect to {host}. That alone is enough.",
                     "Other hosts: merge this into next.config.js and deploy.",
                     "Also check that http goes straight to https on the final host (most hosts do this for you)."]
        else:
            code = (f"# nginx: every other version goes to https://{host} in one 301\n"
                    f"server {{\n    listen 80;\n    server_name {apex} www.{apex};\n    return 301 https://{host}$request_uri;\n}}\n"
                    f"server {{\n    listen 443 ssl;\n    server_name {other};\n    # keep the ssl_certificate lines from your main server block\n"
                    f"    return 301 https://{host}$request_uri;\n}}")
            lang = "nginx"
            where = [f"Send every version (http, https, www and non-www) to https://{host} in one 301.",
                     "On nginx, add these blocks. On Cloudflare, one Redirect Rule does the same (Rules > Redirect Rules).",
                     "Ask whoever runs your hosting if you do not manage the server."]
    elif cid == "sitemap_split":
        listed = facts.get("sitemap_listed")
        if p == "shopify":
            note = ("Shopify builds /sitemap.xml for you, already split into products, collections, pages and blogs. "
                    "You cannot edit it, add to it or split it another way.")
            if not listed:
                code, lang = f"Sitemap: {base}/sitemap.xml", "text"
                where = ["Online Store > Themes > Edit code > templates/robots.txt.liquid.",
                         "If that file exists and has no Sitemap line, add this line at the end and save.",
                         "If the file does not exist, Shopify's own robots.txt already lists the sitemap. Run the checks again later."]
            else:
                where = [f"Submit {base}/sitemap.xml and each child sitemap in Search Console > Sitemaps. Nothing else to do on Shopify."]
        elif p == "nextjs":
            code = ("// app/sitemap.ts: one sitemap per page type\nimport type { MetadataRoute } from 'next'\n\n"
                    "export async function generateSitemaps() {\n"
                    "  return [{ id: 'products' }, { id: 'collections' }, { id: 'pages' }, { id: 'blog' }]\n}\n\n"
                    "export default async function sitemap({ id }: { id: string }): Promise<MetadataRoute.Sitemap> {\n"
                    "  const items = await getUrls(id) // your own data: [{ path, updatedAt }]\n"
                    f"  return items.map((it) => ({{ url: `{base}${{it.path}}`, lastModified: it.updatedAt }}))\n}}")
            lang = "tsx"
            where = ["Add app/sitemap.ts (or replace the one you have) with this. Write getUrls with your own data.",
                     "Next.js serves each part at /sitemap/<id>.xml. It does not write an index file, so list each part on "
                     "its own Sitemap: line in robots.txt (app/robots.ts).",
                     "Submit each part in Search Console > Sitemaps."]
        else:
            code = ('<?xml version="1.0" encoding="UTF-8"?>\n<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                    + "".join(f"  <sitemap><loc>{base}/sitemap-{t}.xml</loc></sitemap>\n" for t in ("products", "collections", "pages", "blog"))
                    + "</sitemapindex>")
            lang = "xml"
            where = ["Make one sitemap file per page type (products, collections, pages, blog).",
                     "Save this index as /sitemap.xml so it points at them.",
                     f"Add 'Sitemap: {base}/sitemap.xml' to robots.txt and submit it in Search Console > Sitemaps."]
    elif cid == "lastmod":
        if p == "shopify":
            note = ("Nothing to paste. Shopify sets each lastmod to the time the item was last saved, and you cannot set "
                    "it by hand.")
            where = ["When most dates match, an app or a bulk edit re-saved everything on one day.",
                     "Avoid bulk re-saves that change nothing (some inventory and SEO apps do this every night).",
                     "The dates spread out again as you edit real products."]
        elif p == "nextjs":
            code = ("// in app/sitemap.ts: the date the record really changed, never the build time\n"
                    f"return items.map((it) => ({{ url: `{base}${{it.path}}`, lastModified: it.updatedAt }}))")
            lang = "tsx"
            where = ["In your sitemap code, set lastModified from each record's own updated date.",
                     "Remove new Date() or the build time if it is used for every URL.", "Deploy."]
        else:
            code = f"<url>\n  <loc>{base}/products/example</loc>\n  <lastmod>2026-11-28</lastmod>\n</url>"
            lang = "xml"
            where = ["Set each URL's lastmod to the day that page last changed in a way a shopper would notice.",
                     "Do not stamp every URL with today's date when the sitemap is rebuilt."]
    elif cid == "noindex":
        find = "noindex"
        if p == "shopify":
            where = ["If the store is live, open Online Store > Preferences and turn off the store password.",
                     "Online Store > Themes > Edit code. Search the theme for noindex (theme.liquid, snippets/meta-tags.liquid) "
                     "and delete the line that adds it to product or collection pages.",
                     "Check SEO apps for a 'hide from search' setting on those pages.",
                     "A page with the metafield seo.hidden set to 1 is hidden from search: delete that metafield.",
                     "Run the checks again."]
        elif p == "nextjs":
            code = "// app/layout.tsx (or the page's generateMetadata)\nexport const metadata = {\n  robots: { index: true, follow: true },\n}"
            lang = "tsx"
            where = ["Search the project for noindex and for 'index: false' in metadata or generateMetadata, and remove it "
                     "from product and collection pages.",
                     "Check next.config.js headers() and middleware for an X-Robots-Tag header.", "Deploy, then run the checks again."]
        else:
            where = ["Search your templates for noindex and remove it from the home, product and collection pages.",
                     "Ask your host to remove any X-Robots-Tag: noindex header (often left from a staging site).",
                     "Run the checks again."]
    elif cid == "canonical_tags":
        if p == "shopify":
            code, lang = '<link rel="canonical" href="{{ canonical_url }}">', "liquid"
            where = ["Online Store > Themes > Edit code > layout/theme.liquid.",
                     "Look inside <head> for a canonical line. Most themes have this exact line: keep one, delete any other.",
                     "If an app or snippet adds a second canonical, turn that off.",
                     "Link to products as /products/<handle> in menus, so links, canonicals and the sitemap match."]
        elif p == "nextjs":
            code = (f"// app/layout.tsx\nexport const metadata = {{\n  metadataBase: new URL('{base}'),\n"
                    "  alternates: { canonical: './' },\n}\n\n// app/products/[handle]/page.tsx\n"
                    "export async function generateMetadata({ params }) {\n"
                    "  return { alternates: { canonical: `/products/${params.handle}` } }\n}")
            lang = "tsx"
            where = ["Set metadataBase once in app/layout.tsx.",
                     "Give each dynamic page its own canonical path in generateMetadata.",
                     "Use the same path in the sitemap and in your links.", "Deploy."]
        else:
            code, lang = f'<link rel="canonical" href="{base}/the-page-path">', "html"
            where = ["Put one canonical tag in the <head> of every page, pointing at that page's own https address.",
                     "No tracking parameters in it, and the same string as the sitemap URL."]
    elif cid == "website_schema":
        obj = {"@context": "https://schema.org", "@type": "WebSite", "name": brand}
        alts = _alt_names(truth, host)
        if alts:
            obj["alternateName"] = alts
        obj["url"] = base + "/"
        if facts.get("has_search") or p == "shopify":
            obj["potentialAction"] = {"@type": "SearchAction",
                                      "target": {"@type": "EntryPoint", "urlTemplate": base + "/search?q={search_term_string}"},
                                      "query-input": "required name=search_term_string"}
        code, lang = _ld_for(p, obj)
        where = _ld_where(p, "WebSite")
        note = "Google uses name and alternateName for the site name it shows above your results."
    elif cid == "org_schema":
        same = _dedupe(list(facts.get("socials") or []) + list(profiles or []))[:10]
        logo = facts.get("og_image") or ""
        obj = {"@context": "https://schema.org", "@type": "Organization", "name": brand, "url": base + "/",
               "logo": logo or LOGO_PLACEHOLDER}
        pitch = str(truth.get("elevator_pitch") or "").strip()
        if pitch:
            obj["description"] = pitch[:240]
        obj["sameAs"] = same or PROFILE_PLACEHOLDERS
        code, lang = _ld_for(p, obj)
        where = _ld_where(p, "Organization")
        bits = []
        if not logo:
            bits.append("Replace the logo value (it says REPLACE) with your logo's address.")
        else:
            bits.append("The logo is your home page's share image (og:image). Swap in a square logo if that image is a banner.")
        if not same:
            bits.append("No profile links were found on the store or in the Brand Brain: replace each REPLACE line with "
                        "a profile you own, and delete the rest.")
        else:
            bits.append("Profiles come from links on your store and the Brand Brain. Add any that are missing.")
        note = " ".join(bits)
    elif cid == "favicon":
        if p == "shopify":
            code = "\n".join([
                '<link rel="icon" type="image/png" sizes="48x48" href="{{ settings.favicon | image_url: width: 48, height: 48 }}">',
                '<link rel="icon" type="image/png" sizes="192x192" href="{{ settings.favicon | image_url: width: 192, height: 192 }}">',
                '<link rel="icon" type="image/png" sizes="512x512" href="{{ settings.favicon | image_url: width: 512, height: 512 }}">',
                '<link rel="apple-touch-icon" sizes="180x180" href="{{ settings.favicon | image_url: width: 180, height: 180 }}">'])
            lang = "liquid"
            where = ["Online Store > Themes > Customize > Theme settings > Logo > Favicon: upload a square PNG of 512 x 512.",
                     "If the check still finds a small icon, open Edit code > layout/theme.liquid, find the favicon <link> "
                     "line and replace it with these four lines.",
                     "Most themes call the setting settings.favicon. If yours names it differently, use that name."]
        elif p == "nextjs":
            code = ("// app/layout.tsx\nexport const metadata = {\n  icons: {\n    icon: [\n"
                    "      { url: '/favicon-48x48.png', sizes: '48x48', type: 'image/png' },\n"
                    "      { url: '/favicon-192x192.png', sizes: '192x192', type: 'image/png' },\n"
                    "      { url: '/favicon-512x512.png', sizes: '512x512', type: 'image/png' },\n"
                    "    ],\n    apple: [{ url: '/apple-touch-icon.png', sizes: '180x180' }],\n  },\n}")
            lang = "tsx"
            where = ["Make square PNGs at 48, 192 and 512 px and a 180 px apple-touch-icon, and put them in public/.",
                     "Add this to app/layout.tsx. (Or drop icon.png and apple-icon.png into app/ and Next.js writes the tags.)",
                     "Deploy."]
        else:
            code = "\n".join([
                '<link rel="icon" type="image/png" sizes="48x48" href="/favicon-48x48.png">',
                '<link rel="icon" type="image/png" sizes="192x192" href="/favicon-192x192.png">',
                '<link rel="icon" type="image/png" sizes="512x512" href="/favicon-512x512.png">',
                '<link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png">'])
            lang = "html"
            where = ["Make square PNGs at 48, 192 and 512 px and a 180 px apple-touch-icon, and upload them to the site's root.",
                     "Paste these lines in the <head> of every page, in place of the old favicon line."]
        note = "Google shows a favicon only if it is square and at least 48 x 48 px."
    elif cid == "real_links":
        if p == "shopify":
            code = ('<nav>\n  {%- for link in linklists.main-menu.links -%}\n    <a href="{{ link.url }}">{{ link.title }}</a>\n'
                    "  {%- endfor -%}\n</nav>")
            lang = "liquid"
            where = ["Online Store > Navigation: put your main collections and best products in the Main menu and the Footer menu.",
                     "Most themes print menu items as real links. If your menu opens only by a button or script (some mega "
                     "menus), pick a theme setting that prints links, or ask your theme developer to use a loop like this.",
                     "Run the checks again."]
        elif p == "nextjs":
            code = ("import Link from 'next/link'\n\n<nav>\n  <Link href=\"/collections/best-sellers\">Best sellers</Link>\n"
                    "  <Link href=\"/products/your-hero-product\">Our best product</Link>\n</nav>")
            lang = "tsx"
            where = ["Use <Link href> for menus, product cards and filters. Avoid onClick with router.push for navigation.",
                     "Render the menu on the server, so the links are in the HTML before any script runs.", "Deploy."]
        else:
            code = ('<nav>\n  <a href="/collections/best-sellers">Best sellers</a>\n'
                    '  <a href="/products/your-hero-product">Our best product</a>\n</nav>')
            lang = "html"
            where = ["Print menus, product cards and category links as <a href> in the HTML.",
                     "Crawlers do not click buttons or run onclick handlers."]
    elif cid == "search_bots":
        blocked = list(facts.get("blocked_bots") or []) or list(SEARCH_BOTS)
        code = _robots_lines(p, blocked, base)
        lang = "text"
        if p == "shopify":
            where = ["Online Store > Themes > Edit code > templates/robots.txt.liquid "
                     "(if it is missing: Add a new template > robots.txt).",
                     "Delete any lines in it that block " + ", ".join(blocked) + ".",
                     "Paste these lines at the end of the file, below Shopify's default rules, and save.",
                     "Open your-store/robots.txt to see the result."]
            note = "A bot with its own group skips the 'User-agent: *' rules, so each group repeats Shopify's private paths."
        elif p == "nextjs":
            where = ["Open app/robots.ts (or public/robots.txt).",
                     "Remove the rules that block " + ", ".join(blocked) + ", and add these groups.", "Deploy."]
        else:
            where = ["Open robots.txt at the root of the site.",
                     "Remove the rules that block " + ", ".join(blocked) + ", and add these lines.",
                     "Blocking GPTBot (training) is fine. Blocking OAI-SearchBot hides you from ChatGPT search."]
    else:
        return None
    return {"platform": p, "platform_label": PLATFORM_LABEL.get(p, p), "where": where, "code": code, "lang": lang,
            "find": find, "note": note, "untouched": UNTOUCHED}


def _with_fix_packs(root: Path, data: dict, truth: dict) -> list[dict]:
    checks = data.get("checks") or []
    if not any(c.get("status") in ("warn", "fail") for c in checks):
        return checks
    facts = dict(data.get("site") or {})
    if not facts.get("host"):
        facts["host"] = data.get("host") or urllib.parse.urlsplit(truth.get("store_url") or "").netloc.lower()
    profiles = _brand_profiles(root)
    return [{**c, "fix_pack": fix_pack(c, facts, truth, profiles)} if c.get("status") in ("warn", "fail") else c
            for c in checks]


# ------------------------------------------------------------------ Search Console and GA4, pulled directly (read only)

def set_google_settings(root: Path, gsc_property=None, ga4_property=None) -> dict:
    """Save the Search Console property and the GA4 property id. None leaves a value as it is; '' clears it."""
    from core.connect import google_search
    data = _load(root)
    g = data.setdefault("google", {})
    if gsc_property is not None:
        g["gsc_property"] = google_search.normalize_gsc_property(gsc_property)
    if ga4_property is not None:
        g["ga4_property"] = google_search.normalize_ga4_property(ga4_property)
    g["saved_at"] = _now()
    _save(root, data)
    return get_state(root)


def google_window(today: date | None = None) -> tuple[date, date]:
    """The last 28 days that Search Console has finished counting (it runs about 2 days behind)."""
    end = (today or date.today()) - timedelta(days=2)
    return end - timedelta(days=27), end


def pull_google(root: Path, transport=None, start=None, end=None) -> dict:
    """Fill launch.json from Search Console (gsc rows, the same shape a CSV import stores) and GA4 (the AI
    assistants block). Read only. A part that fails keeps its last data and says why."""
    from core.connect import google_search
    root = Path(root)
    data = _load(root)
    g = data.setdefault("google", {})
    gsc_prop, ga4_prop = g.get("gsc_property") or "", g.get("ga4_property") or ""
    if not gsc_prop and not ga4_prop:
        raise ValueError("Add your Search Console property or GA4 property id first, then pull.")
    st = google_search.status(root)
    if not st["ready"]:
        raise ValueError(" ".join(st["missing"]) or st["say"])
    if start is None or end is None:
        start, end = google_window()
    period = f"{start} to {end}"
    errors: dict[str, str] = {}
    counts: dict[str, int] = {}
    if gsc_prop:
        try:
            rows = google_search.gsc_rows(root, gsc_prop, start, end, transport=transport)
            counts["gsc_rows"] = len(rows)
            if rows:
                data["gsc"] = {"rows": rows[:5000], "period": period, "imported_at": _now(), "source": "google",
                               "property": gsc_prop}
            else:
                errors["gsc"] = f"Search Console sent no queries for {period}. A new property can take a few days to fill."
        except (google_search.GoogleError, ValueError) as e:
            errors["gsc"] = str(e)
        except Exception:
            errors["gsc"] = "Could not reach Google. Check the internet connection and try again."
    if ga4_prop:
        try:
            rep = google_search.ga4_ai_sessions(root, ga4_prop, start, end, transport=transport)
            counts["ga4_rows"] = len(rep["rows"])
            data["ga4"] = {"property": rep["property"], "period": rep["period"], "metrics": rep["metrics"],
                           "summary": rep["summary"], "ai_rows": rep["ai_rows"][:100], "rows_total": len(rep["rows"]),
                           "pulled_at": _now()}
        except (google_search.GoogleError, ValueError) as e:
            errors["ga4"] = str(e)
        except Exception:
            errors["ga4"] = "Could not reach Google. Check the internet connection and try again."
    g["last_pull"] = {"at": _now(), "period": period, "errors": errors, **counts}
    _save(root, data)
    return get_state(root)


def _google_state(root: Path, data: dict) -> dict:
    from core.connect import google_search
    g = data.get("google") or {}
    st = google_search.status(root)
    return {**st, "gsc_property": g.get("gsc_property") or "", "ga4_property": g.get("ga4_property") or "",
            "last_pull": g.get("last_pull") or {},
            "can_pull": bool(st["ready"] and (g.get("gsc_property") or g.get("ga4_property")))}


def _ga4_state(data: dict) -> dict:
    ga = data.get("ga4") or {}
    if not ga:
        return {"has_data": False}
    return {"has_data": True, "property": ga.get("property"), "period": ga.get("period"), "pulled_at": ga.get("pulled_at"),
            "summary": ga.get("summary") or {}, "ai_rows": (ga.get("ai_rows") or [])[:30], "rows_total": ga.get("rows_total", 0)}


# ------------------------------------------------------------------ Search Console

def _num(v) -> float:
    s = str(v or "").replace(",", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def import_gsc(root: Path, csv_text: str, period: str = "") -> dict:
    """A Search Console Performance > Queries export (Top queries, Clicks, Impressions, CTR, Position)."""
    text = str(csv_text or "").lstrip("﻿").strip()
    if not text:
        raise ValueError("Paste the Queries.csv from a Search Console export")
    reader = csv.DictReader(io.StringIO(text))
    cols = {c.lower().strip(): c for c in reader.fieldnames or []}
    qcol = next((cols[c] for c in cols if c in ("top queries", "query", "queries", "search query")), None)
    if not qcol:
        raise ValueError("Could not find a query column. Use the Queries.csv file from the Search Console export.")
    rows = []
    for r in reader:
        q = _clean(r.get(qcol) or "")
        if not q:
            continue
        rows.append({"query": q, "clicks": int(_num(r.get(cols.get("clicks", ""), 0))),
                     "impressions": int(_num(r.get(cols.get("impressions", ""), 0))),
                     "ctr": round(_num(r.get(cols.get("ctr", ""), 0)), 2), "position": round(_num(r.get(cols.get("position", ""), 0)), 1)})
    if not rows:
        raise ValueError("The file had no query rows")
    data = _load(root)
    data["gsc"] = {"rows": rows[:5000], "period": _clean(period)[:40], "imported_at": _now()}
    _save(root, data)
    return get_state(root)


def brand_regex(truth: dict) -> str:
    """The brand's names and the common ways people mistype them, for Search Console's Custom (regex) filter."""
    names: list[str] = []
    for a in [truth.get("brand_name") or ""] + list(truth.get("aliases") or []):
        a = str(a).lower().strip()
        a = re.sub(r"\.(com|in|co|net|org|store|shop|co\.uk|io)$", "", a)
        if len(a) >= 3 and a not in names:
            names.append(a)
    out: list[str] = []
    for i, n in enumerate(names):
        for v in (n, n.replace(" ", ""), n.replace(" ", "-")):
            if v not in out:
                out.append(v)
        core = n.replace(" ", "")
        if i == 0 and 5 <= len(core) <= 14:  # typos only for the brand name itself  # one letter dropped, and one doubled, inside the word
            for i in range(1, len(core) - 1):
                v = core[:i] + core[i + 1:]
                if v not in out and len(out) < 14:
                    out.append(v)
    return "|".join(re.escape(x).replace("\\ ", " ").replace("\\-", "-") for x in out[:16])


def _watch(truth: dict, gsc: dict) -> dict:
    rows = gsc.get("rows") or []
    brx = brand_regex(truth)
    if not rows:
        return {"has_data": False, "brand_regex": brx, "question_regex": QUESTION_REGEX, "ai_regex": AI_SOURCE_REGEX}
    brand_re = re.compile(brx, re.I) if brx else None
    q_re = re.compile(QUESTION_REGEX, re.I)
    brand = [r for r in rows if brand_re and brand_re.search(r["query"])]
    non = [r for r in rows if not (brand_re and brand_re.search(r["query"]))]

    def tot(rs, k):
        return sum(r[k] for r in rs)

    questions = sorted([r for r in non if q_re.search(r["query"])], key=lambda r: -r["impressions"])[:40]
    striking = sorted([r for r in non if 11 <= r["position"] <= 30], key=lambda r: -r["impressions"])[:40]
    top10 = sum(1 for r in non if 0 < r["position"] <= 10)
    return {
        "has_data": True, "period": gsc.get("period"), "imported_at": gsc.get("imported_at"), "queries": len(rows),
        "source": gsc.get("source") or "csv",
        "brand": {"queries": len(brand), "clicks": tot(brand, "clicks"), "impressions": tot(brand, "impressions")},
        "non_brand": {"queries": len(non), "clicks": tot(non, "clicks"), "impressions": tot(non, "impressions")},
        "questions": questions, "striking": striking, "top10_non_brand": top10,
        "brand_regex": brx, "question_regex": QUESTION_REGEX, "ai_regex": AI_SOURCE_REGEX,
    }


# ------------------------------------------------------------------ pages to build

def _slug(s: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", s.lower())).strip("-")[:60]


def page_plan(root: Path, truth: dict, presence: dict, board_queries: list[dict], gsc_rows: list[dict]) -> list[dict]:
    """The commercial pages a D2C store needs, from the Brand Brain and the AEO questions, each tied to the
    questions it should win."""
    cat, _subs = aeo_queries._cat_parts(truth)
    head = aeo_queries._cat_head(cat)
    seller = aeo_queries._seller_noun(cat)
    kinds = aeo_queries._kinds(truth)
    kp = [aeo_queries._plural(k) for k in kinds]
    occ = [o for o in seo_desk._occasions(truth) if o != "everyday"][:3]
    rivals = [c["name"] for c in truth.get("competitors") or [] if c.get("name")][:3]
    bands = seo_desk._price_bands(truth)[:1]
    brand = truth.get("brand_name") or "Your brand"
    country = presence.get("country") or seo_desk._country_name(truth)
    pages: list[dict] = []

    def add(kind, title, query, url, why, content_type, schema):
        pages.append({"kind": kind, "title": title, "target": query, "url_hint": url, "why": why,
                      "content_type": content_type, "schema": schema, "supporting": []})

    if presence.get("mode") == "omnichannel":
        for city in (presence.get("cities") or [])[:3]:
            add("store", f"{brand} {seller} in {city}: store address, hours and what to see",
                f"best {seller} in {city}", f"/pages/{_slug(seller + ' ' + city)}",
                "City questions are the closest to a sale for a brand with a shop, and AI answers for them lean on local pages.",
                "collection_copy_faq", "LocalBusiness (address, geo, openingHours, telephone) + FAQPage")
    for o in occ[:2]:
        add("for_who", f"{kp[0].capitalize()} for {o}", f"best {kp[0]} for {o}", f"/collections/{_slug(kinds[0] + ' for ' + o)}",
            "'[product] for [occasion]' pages win the exploring and choosing questions.", "buying_guide", "CollectionPage + ItemList + FAQPage")
    for b in bands:
        add("price", f"{kp[0].capitalize()} under {b}", f"best {kp[0]} under {b}", f"/collections/{_slug(kinds[0] + ' under ' + re.sub(r'[^0-9]', '', b))}",
            "Price questions are ready-to-buy questions.", "collection_copy_faq", "CollectionPage + ItemList with Offer prices")
    for r in rivals:
        add("alternative", f"The best {r} alternative for {head}", f"alternatives to {r}", f"/pages/{_slug(r + ' alternative')}",
            "Shoppers who name a rival are already buying. Say plainly where you differ.", "alternatives", "Article + FAQPage")
    for r in rivals[:2]:
        add("vs", f"{brand} vs {r}", f"{brand.lower()} vs {r.lower()}", f"/pages/{_slug(brand + ' vs ' + r)}",
            "Comparison pages are what AI answers quote for 'X vs Y' questions.", "comparison", "Article + FAQPage")
    add("trust", f"Is it safe to buy {head} online{(' in ' + country) if country else ''}? How we certify, ship and take returns",
        f"is it safe to buy {head} online", "/pages/buying-guide-trust",
        "Choosing questions turn on trust: certification, returns, delivery, payment.", "blog_post", "Article + FAQPage")

    # supporting questions: AEO problem/explore questions and Search Console questions, by shared words
    q_re = re.compile(QUESTION_REGEX, re.I)
    support = [q["query"] for q in board_queries if q.get("stage") in ("problem", "explore") and q.get("kind") != "branded"]
    support += [r["query"] for r in gsc_rows if q_re.search(r["query"])][:60]
    for q in support:
        words = set(re.findall(r"[a-z]{4,}", q.lower()))
        best, score = None, 0
        for p in pages:
            pw = set(re.findall(r"[a-z]{4,}", (p["target"] + " " + p["title"]).lower()))
            s = len(words & pw)
            if s > score:
                best, score = p, s
        if best and score >= 1 and len(best["supporting"]) < 6 and q not in best["supporting"]:
            best["supporting"].append(q)
    return pages


# ------------------------------------------------------------------ the screen's one read

def get_state(root: Path) -> dict:
    root = Path(root)
    truth = seo_desk._brand_truth(root)
    data = _load(root)
    geo = seo_desk._load_geo_state(root)
    presence = aeo_queries.get_presence(root, truth, geo)
    ctx = aeo_queries._value_ctx(truth, presence)
    queries = [aeo_queries._ensure_stage(p, ctx, truth) for p in geo.get("prompts") or []]
    sources = aeo_queries.source_table(geo, queries, truth)
    manual = [{**s, "done": bool(data["manual"].get(s["id"])), "done_at": data["manual"].get(s["id"])} for s in MANUAL_STEPS]
    checks = _with_fix_packs(root, data, truth)
    counts = {k: sum(1 for c in checks if c["status"] == k) for k in ("pass", "warn", "fail")}
    gsc_rows = (data.get("gsc") or {}).get("rows") or []
    return {
        "ok": True,
        "brand": truth.get("brand_name"),
        "store_url": truth.get("store_url"),
        "presence": presence,
        "checks": checks,
        "check_counts": counts,
        "ran_at": data.get("ran_at"),
        "sitemap": data.get("sitemap") or {},
        "manual": manual,
        "manual_done": sum(1 for m in manual if m["done"]),
        "watch": _watch(truth, data.get("gsc") or {}),
        "pages": page_plan(root, truth, presence, queries, gsc_rows),
        "community": {"threads": sources.get("threads") or [], "rules": COMMUNITY_RULES,
                      "has_run": bool(sources.get("site_count")),
                      "forums": [s for s in sources.get("sites") or [] if s["kind"] in ("forum", "video")][:10]},
        "metrics": WATCH_METRICS,
        "platform": (data.get("site") or {}).get("platform") or "",
        "google": _google_state(root, data),
        "ga4": _ga4_state(data),
    }
