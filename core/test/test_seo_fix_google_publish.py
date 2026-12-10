"""SEO hub: fix packs for failed launch checks, direct Search Console and GA4 pulls, and Content Studio drafts sent
to a Shopify store (unpublished, on the owner's click).

Offline: a fictional brand, a fake fetcher for the live store, fake transports for Google and Shopify, and a
throwaway RSA key made in the test."""

from __future__ import annotations

import json
import urllib.parse
from datetime import date
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from core.act import mcp_runner
from core.connect import google_search, store_write
from core.console import desk_routes
from core.engine import seo_desk, seo_launch
from core.test.test_seo_desk import _seed_example_brand

EM = chr(0x2014)  # the em dash, which must never appear
HOST = "www.example-brand.example"
BASE = f"https://{HOST}"


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)


def _fake_store(pages: dict):
    def fetch(url, method="GET"):
        hit = pages.get(url)
        if hit is None:
            return {"status": 404, "headers": {}, "body": b""}
        status, headers, body = hit
        return {"status": status, "headers": headers, "body": body.encode("utf-8") if isinstance(body, str) else body}
    return fetch


PNG16 = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (16).to_bytes(4, "big") + (16).to_bytes(4, "big") + b"\x08\x06"


def _store_pages(home: str, product: str, robots: str, *, two_hops: bool) -> dict:
    urls = "".join(f"<url><loc>{BASE}/products/p{i}</loc><lastmod>2024-12-17</lastmod></url>" for i in range(30))
    first = f"{BASE}/" if not two_hops else "https://example-brand.example/"
    return {
        "http://example-brand.example/": (301, {"location": first}, ""),
        "https://example-brand.example/": (301, {"location": f"{BASE}/"}, ""),
        f"http://{HOST}/": (301, {"location": f"{BASE}/"}, ""),
        f"{BASE}/": (200, {}, home),
        f"{BASE}/robots.txt": (200, {}, robots),
        f"{BASE}/sitemap.xml": (200, {}, f"<urlset>{urls}</urlset>"),
        "https://example-brand.example/products/insulated-tumbler": (301, {"location": f"{BASE}/products/insulated-tumbler"}, ""),
        f"{BASE}/products/insulated-tumbler": (200, {}, product),
        f"{BASE}/favicon.png": (200, {}, PNG16),
    }


def _all_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _all_strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _all_strings(v)


# ---------------------------------------------------------------- A. fix packs

def test_fix_packs_for_a_shopify_store(tmp_path):
    root = _seed_example_brand(tmp_path / "a")
    bb = json.loads((root / "brand_brain.json").read_text(encoding="utf-8"))
    bb["identity"]["profiles"] = ["https://www.youtube.com/@examplecraft"]
    (root / "brand_brain.json").write_text(json.dumps(bb), encoding="utf-8")
    home = ('<html><head><script src="//cdn.shopify.com/s/files/theme.js"></script>'
            '<meta property="og:image" content="//cdn.shopify.com/s/files/share.png">'
            '<link rel="icon" href="/favicon.png">'
            '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Organization","name":"Example Craft"}</script>'
            '</head><body><form action="/search" method="get"><input name="q"></form>'
            '<a href="/products/insulated-tumbler">Tumbler</a><a href="/collections/all">All</a>'
            '<a href="https://instagram.com/examplecraft/">Instagram</a>'
            '<a href="https://www.facebook.com/sharer/sharer.php?u=x">Share</a></body></html>')
    product = '<html><head><meta name="robots" content="noindex"></head><body>Tumbler</body></html>'
    robots = "User-agent: *\nAllow: /\nUser-agent: OAI-SearchBot\nDisallow: /\n"
    st = seo_launch.run_checks(root, fetcher=_fake_store(_store_pages(home, product, robots, two_hops=True)))
    assert st["platform"] == "shopify"
    by = {c["id"]: c for c in st["checks"]}
    failing = [c for c in st["checks"] if c["status"] in ("warn", "fail")]
    assert len(failing) >= 8
    for c in st["checks"]:
        if c["status"] == "pass":
            assert "fix_pack" not in c
            continue
        fp = c["fix_pack"]
        assert fp["platform"] == "shopify" and fp["platform_label"] == "Shopify"
        assert fp["where"] and all(isinstance(w, str) and w for w in fp["where"])
        assert "Nothing was changed on your store" in fp["untouched"]
    assert by["canonical_host"]["status"] == "warn" and "Settings > Domains" in by["canonical_host"]["fix_pack"]["where"][0]
    assert by["canonical_tags"]["fix_pack"]["code"] == '<link rel="canonical" href="{{ canonical_url }}">'
    assert "theme.liquid" in " ".join(by["canonical_tags"]["fix_pack"]["where"])
    assert by["noindex"]["status"] == "fail" and by["noindex"]["fix_pack"]["find"] == "noindex"
    assert "Shopify builds /sitemap.xml" in by["sitemap_split"]["fix_pack"]["note"]
    assert by["sitemap_split"]["fix_pack"]["code"] == f"Sitemap: {BASE}/sitemap.xml"
    assert "cannot set it by hand" in by["lastmod"]["fix_pack"]["note"] and by["lastmod"]["fix_pack"]["code"] == ""

    ws = by["website_schema"]["fix_pack"]["code"]
    assert ws.startswith("{% if request.page_type == 'index' %}") and ws.rstrip().endswith("{% endif %}")
    ld = json.loads(ws.split("<script type=\"application/ld+json\">", 1)[1].split("</script>", 1)[0])
    assert ld["@type"] == "WebSite" and ld["name"] == "Example Craft" and ld["url"] == f"{BASE}/"
    assert "example-brand.example" in ld["alternateName"]
    assert ld["potentialAction"]["target"]["urlTemplate"] == f"{BASE}/search?q={{search_term_string}}"

    org = json.loads(by["org_schema"]["fix_pack"]["code"].split("<script type=\"application/ld+json\">", 1)[1].split("</script>", 1)[0])
    assert org["@type"] == "Organization" and org["name"] == "Example Craft"
    assert org["logo"] == "https://cdn.shopify.com/s/files/share.png"
    assert "https://www.instagram.com/examplecraft" in org["sameAs"]
    assert "https://www.youtube.com/@examplecraft" in org["sameAs"]
    assert not any("sharer" in s for s in org["sameAs"])

    fav = by["favicon"]["fix_pack"]["code"]
    for size in ("48x48", "192x192", "512x512"):
        assert f'sizes="{size}"' in fav
    assert "apple-touch-icon" in fav and "settings.favicon" in fav

    bots = by["search_bots"]["fix_pack"]["code"]
    assert "User-agent: OAI-SearchBot\nAllow: /\nDisallow: /admin" in bots and "Disallow: /cart" in bots
    assert bots.endswith(f"Sitemap: {BASE}/sitemap.xml")
    assert not any(EM in s for s in _all_strings(st["checks"]))


def test_fix_packs_for_a_nextjs_store(tmp_path):
    root = _seed_example_brand(tmp_path / "b")
    home = ('<html><head><link rel="canonical" href="https://www.example-brand.example/">'
            '<script src="/_next/static/chunks/main.js"></script></head><body>'
            '<div id="__next"><button onclick="go()">Shop</button></div>'
            '<script id="__NEXT_DATA__" type="application/json">{}</script></body></html>')
    product = '<html><head><link rel="canonical" href="https://www.example-brand.example/products/insulated-tumbler"></head></html>'
    robots = "User-agent: *\nAllow: /\nUser-agent: PerplexityBot\nDisallow: /\n"
    st = seo_launch.run_checks(root, fetcher=_fake_store(_store_pages(home, product, robots, two_hops=True)))
    assert st["platform"] == "nextjs"
    by = {c["id"]: c for c in st["checks"]}
    for c in st["checks"]:
        if c["status"] != "pass":
            assert c["fix_pack"]["platform"] == "nextjs" and c["fix_pack"]["where"]
    ch = by["canonical_host"]["fix_pack"]
    assert ch["lang"] == "js" and "async redirects()" in ch["code"] and "value: 'example-brand.example'" in ch["code"]
    ws = by["website_schema"]["fix_pack"]
    assert ws["lang"] == "tsx" and "dangerouslySetInnerHTML" in ws["code"] and "SearchAction" not in ws["code"]
    org = by["org_schema"]["fix_pack"]
    assert by["org_schema"]["status"] == "fail"
    assert seo_launch.LOGO_PLACEHOLDER in org["code"] and "REPLACE-WITH-YOUR-INSTAGRAM-URL" in org["code"]
    assert "REPLACE" in org["note"]
    assert "robots: { index: true" not in by["real_links"]["fix_pack"]["code"]
    assert "<Link href=" in by["real_links"]["fix_pack"]["code"]
    assert "generateSitemaps" in by["sitemap_split"]["fix_pack"]["code"]
    bots = by["search_bots"]["fix_pack"]["code"]
    assert "User-agent: PerplexityBot\nAllow: /" in bots and "Disallow: /cart" not in bots
    assert "app/robots.ts" in by["search_bots"]["fix_pack"]["where"][0]
    assert by["favicon"]["fix_pack"]["lang"] == "tsx" and "'512x512'" in by["favicon"]["fix_pack"]["code"]
    assert not any(EM in s for s in _all_strings(st["checks"]))


def test_platform_detection_falls_back_to_generic():
    assert seo_launch.detect_platform('<script src="https://cdn.shopify.com/x.js">') == "shopify"
    assert seo_launch.detect_platform('<script src="/_next/static/a.js">') == "nextjs"
    assert seo_launch.detect_platform("<html><body>plain</body></html>") == "generic"
    pack = seo_launch.fix_pack({"id": "canonical_tags", "status": "warn"}, {"platform": "generic", "host": HOST},
                               {"brand_name": "Example Craft"})
    assert pack["code"] == f'<link rel="canonical" href="{BASE}/the-page-path">'
    assert seo_launch.fix_pack({"id": "favicon", "status": "pass"}, {}, {}) is None


# ---------------------------------------------------------------- B. Google: credentials and pulls

def _env(root: Path, **kv) -> None:
    (root / ".env").write_text("".join(f"{k}={v}\n" for k, v in kv.items()), encoding="utf-8")


class FakeGoogle:
    """Answers the token URL, Search Console and GA4 like Google would."""

    def __init__(self, gsc_rows=None, ga4_rows=None, ga4_fail_first=False, ga4_status=0):
        self.calls: list[tuple] = []
        self.gsc_rows = gsc_rows or []
        self.ga4_rows = ga4_rows or []
        self.ga4_fail_first = ga4_fail_first
        self.ga4_status = ga4_status

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        if url == google_search.TOKEN_URL:
            return {"access_token": "ya29.test-access", "expires_in": 3600}
        assert headers.get("Authorization") == "Bearer ya29.test-access"
        if "searchAnalytics/query" in url:
            return {"rows": self.gsc_rows}
        if ":runReport" in url:
            if self.ga4_status:
                raise google_search.GoogleError("Google answered 403: no access", self.ga4_status)
            if self.ga4_fail_first and body["metrics"][1]["name"] == "keyEvents":
                raise google_search.GoogleError("Google answered 400: Field keyEvents is not a valid metric", 400)
            return {"rows": self.ga4_rows}
        raise AssertionError(f"unexpected call {url}")


GSC_ROWS = [
    {"keys": ["example craft tumbler", f"{BASE}/"], "clicks": 30, "impressions": 200, "ctr": 0.15, "position": 1.0},
    {"keys": ["example craft tumbler", f"{BASE}/products/insulated-tumbler"], "clicks": 10, "impressions": 100, "ctr": 0.1, "position": 2.5},
    {"keys": ["best insulated tumbler india", f"{BASE}/collections/tumblers"], "clicks": 5, "impressions": 1200, "ctr": 0.004, "position": 18},
    {"keys": ["how to keep coffee hot all day", f"{BASE}/blogs/news/hot"], "clicks": 3, "impressions": 900, "ctr": 0.003, "position": 14.5},
]
GA4_ROWS = [
    {"dimensionValues": [{"value": "chatgpt.com"}, {"value": "referral"}, {"value": "/products/insulated-tumbler"}],
     "metricValues": [{"value": "40"}, {"value": "3"}, {"value": "4500.5"}]},
    {"dimensionValues": [{"value": "perplexity.ai"}, {"value": "referral"}, {"value": "/"}],
     "metricValues": [{"value": "10"}, {"value": "1"}, {"value": "1200"}]},
    {"dimensionValues": [{"value": "google"}, {"value": "organic"}, {"value": "/"}],
     "metricValues": [{"value": "950"}, {"value": "20"}, {"value": "30000"}]},
]


def test_google_refresh_token_path_reads_search_console(tmp_path):
    root = _seed_example_brand(tmp_path / "a")
    _env(root, GOOGLE_CLIENT_ID="cid-123.apps", GOOGLE_CLIENT_SECRET="very-secret-value", GOOGLE_REFRESH_TOKEN="1//refresh-secret")
    st = google_search.status(root)
    assert st["ready"] and st["method"] == "oauth" and st["gsc"]["ready"] and st["ga4"]["ready"]
    blob = json.dumps(st)
    assert "very-secret-value" not in blob and "1//refresh-secret" not in blob and "cid-123" not in blob

    fake = FakeGoogle(gsc_rows=GSC_ROWS)
    rows = google_search.gsc_rows(root, "sc-domain:Example-Brand.example", date(2026, 11, 1), date(2026, 11, 28), transport=fake)
    token_call = fake.calls[0]
    form = dict(urllib.parse.parse_qsl(token_call[3]))
    assert form["grant_type"] == "refresh_token" and form["refresh_token"] == "1//refresh-secret"
    gsc_call = fake.calls[1]
    assert "/sites/sc-domain%3Aexample-brand.example/searchAnalytics/query" in gsc_call[1]
    assert gsc_call[3]["dimensions"] == ["query", "page"] and gsc_call[3]["rowLimit"] == 5000
    assert gsc_call[3]["startDate"] == "2026-11-01" and gsc_call[3]["endDate"] == "2026-11-28"
    by = {r["query"]: r for r in rows}
    t = by["example craft tumbler"]
    assert t["clicks"] == 40 and t["impressions"] == 300 and t["pages"] == 2 and t["page"] == f"{BASE}/"
    assert t["position"] == 1.5 and t["ctr"] == 13.33
    assert set(t) >= {"query", "clicks", "impressions", "ctr", "position"}
    assert rows[0]["query"] == "best insulated tumbler india"


def test_google_service_account_path_signs_a_jwt_and_reads_ga4(tmp_path):
    root = _seed_example_brand(tmp_path / "a")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    (root / "sa.json").write_text(json.dumps({
        "type": "service_account", "client_email": "seo-reader@example-project.iam.gserviceaccount.com",
        "private_key_id": "kid1", "private_key": pem, "token_uri": google_search.TOKEN_URL,
    }), encoding="utf-8")
    _env(root, GA4_SERVICE_ACCOUNT_JSON="sa.json")
    st = google_search.status(root)
    assert st["ready"] and st["method"] == "service_account"
    assert st["ga4"]["account"] == "seo-reader@example-project.iam.gserviceaccount.com"
    assert st["gsc"]["ready"]  # one file serves both
    assert "PRIVATE KEY" not in json.dumps(st)

    fake = FakeGoogle(ga4_rows=GA4_ROWS, ga4_fail_first=True)
    rep = google_search.ga4_ai_sessions(root, "properties/123456789", "2026-11-01", "2026-11-28", transport=fake)
    form = dict(urllib.parse.parse_qsl(fake.calls[0][3]))
    assert form["grant_type"] == "urn:ietf:params:oauth:grant-type:jwt-bearer"
    claims = jwt.decode(form["assertion"], key.public_key(), algorithms=["RS256"], audience=google_search.TOKEN_URL)
    assert claims["iss"] == "seo-reader@example-project.iam.gserviceaccount.com"
    assert "webmasters.readonly" in claims["scope"] and "analytics.readonly" in claims["scope"]
    assert claims["exp"] - claims["iat"] == 3600
    assert fake.calls[1][1].endswith("/properties/123456789:runReport")
    assert [d["name"] for d in fake.calls[1][3]["dimensions"]] == ["sessionSource", "sessionMedium", "landingPage"]
    assert rep["metrics"] == ["sessions", "conversions", "totalRevenue"]  # fell back to the old names after a 400
    assert [r["ai"] for r in rep["rows"]] == [True, True, False]
    sm = rep["summary"]
    assert sm["sessions"] == 1000 and sm["ai_sessions"] == 50 and sm["ai_conversions"] == 4 and sm["ai_revenue"] == 5700.5
    assert sm["ai_share"] == 5.0 and sm["by_source"][0]["source"] == "chatgpt.com"
    assert sm["top_pages"][0] == {"landing_page": "/products/insulated-tumbler", "sessions": 40}


def test_google_status_says_what_is_missing(tmp_path):
    root = _seed_example_brand(tmp_path / "a")
    st = google_search.status(root)
    assert not st["ready"] and st["method"] == ""
    assert "not connected" in st["say"].lower() and st["missing"] and st["steps"]
    _env(root, GOOGLE_CLIENT_ID="x", GSC_SERVICE_ACCOUNT_JSON="missing.json")
    st = google_search.status(root)
    assert not st["ready"]
    text = " ".join(st["missing"])
    assert "missing.json" in text and "GOOGLE_CLIENT_SECRET" in text and "GOOGLE_REFRESH_TOKEN" in text
    with pytest.raises(ValueError):
        google_search.access_token(root, "gsc", transport=FakeGoogle())
    with pytest.raises(ValueError):
        google_search.normalize_ga4_property("G-ABC123")
    with pytest.raises(ValueError):
        google_search.normalize_gsc_property("example.com")
    assert google_search.normalize_gsc_property("https://www.example.com") == "https://www.example.com/"


def test_pull_google_fills_gsc_rows_and_get_state_still_works(tmp_path):
    root = _seed_example_brand(tmp_path / "a")
    with pytest.raises(ValueError):
        seo_launch.pull_google(root, transport=FakeGoogle())  # no properties yet
    st = seo_launch.set_google_settings(root, gsc_property="sc-domain:example-brand.example", ga4_property="123456789")
    assert st["google"]["gsc_property"] == "sc-domain:example-brand.example" and not st["google"]["can_pull"]
    with pytest.raises(ValueError):
        seo_launch.pull_google(root, transport=FakeGoogle())  # no sign-in yet
    _env(root, GOOGLE_CLIENT_ID="cid", GOOGLE_CLIENT_SECRET="sec", GOOGLE_REFRESH_TOKEN="ref")
    assert seo_launch.get_state(root)["google"]["can_pull"]

    fake = FakeGoogle(gsc_rows=GSC_ROWS, ga4_rows=GA4_ROWS)
    st = seo_launch.pull_google(root, transport=fake, start=date(2026, 11, 1), end=date(2026, 11, 28))
    w = st["watch"]
    assert w["has_data"] and w["source"] == "google" and w["period"] == "2026-11-01 to 2026-11-28"
    assert w["brand"]["queries"] == 1 and w["non_brand"]["queries"] == 2
    assert [r["query"] for r in w["striking"]] == ["best insulated tumbler india", "how to keep coffee hot all day"]
    assert [r["query"] for r in w["questions"]] == ["how to keep coffee hot all day"]
    assert st["ga4"]["has_data"] and st["ga4"]["summary"]["ai_sessions"] == 50
    assert all(r["ai"] for r in st["ga4"]["ai_rows"])
    lp = st["google"]["last_pull"]
    assert lp["errors"] == {} and lp["gsc_rows"] == 3 and lp["ga4_rows"] == 3
    saved = json.loads((root / "outputs" / "seo_desk" / "launch.json").read_text(encoding="utf-8"))
    assert saved["gsc"]["rows"][0]["query"] == "best insulated tumbler india"
    blob = json.dumps(saved)
    assert '"cid"' not in blob and '"sec"' not in blob and '"ref"' not in blob and "ya29" not in blob

    # GA4 refused: Search Console still lands, the GA4 block keeps its last data and the reason is plain
    st = seo_launch.pull_google(root, transport=FakeGoogle(gsc_rows=GSC_ROWS[:1], ga4_status=403),
                                start=date(2026, 11, 2), end=date(2026, 11, 29))
    assert "Add" in st["google"]["last_pull"]["errors"]["ga4"]
    assert st["watch"]["queries"] == 1 and st["ga4"]["summary"]["ai_sessions"] == 50

    # the CSV import still works and replaces the pulled rows
    st = seo_launch.import_gsc(root, "Top queries,Clicks,Impressions,CTR,Position\nleakproof tumbler,9,400,2.2%,7\n", "28 days")
    assert st["watch"]["source"] == "csv" and st["watch"]["queries"] == 1

    desk_routes.load()
    st = desk_routes.handle_post(root, "desk/seo/launch/google_settings", {"ga4_property": ""}, {"by": "owner"})
    assert st["google"]["ga4_property"] == "" and st["google"]["gsc_property"] == "sc-domain:example-brand.example"
    assert desk_routes.handle_get(root, "desk/seo/launch/google", {}, {"by": "owner"})["ready"]
    assert desk_routes.post_role("desk/seo/launch/google_pull") == "editor"


# ---------------------------------------------------------------- C. drafts sent to the store

def _shopify_brand(tmp_path) -> Path:
    root = _seed_example_brand(tmp_path / "shop")
    (root / "connections.yaml").write_text("store:\n  route: shopify_api\n  domain: example-shop.myshopify.com\n", encoding="utf-8")
    _env(root, SHOPIFY_ACCESS_TOKEN="shpat_test_token")
    return root


class FakeShopify:
    def __init__(self, denied: str = ""):
        self.calls: list[dict] = []
        self.denied = denied

    def __call__(self, method, url, headers, body):
        assert url == "https://example-shop.myshopify.com/admin/api/2026-10/graphql.json"
        assert headers["X-Shopify-Access-Token"] == "shpat_test_token"
        self.calls.append(body)
        q = body["query"]
        if self.denied == "http":
            raise RuntimeError("HTTP 403 from example-shop.myshopify.com: [API] This action requires merchant approval for write_content scope.")
        if self.denied == "graphql" and "Create" in q:
            return {"errors": [{"message": "Access denied for pageCreate field. Required access: `write_content` access scope.",
                                "extensions": {"code": "ACCESS_DENIED"}}]}
        if "blogs(" in q:
            return {"data": {"blogs": {"nodes": [{"id": "gid://shopify/Blog/7", "handle": "news", "title": "News"},
                                                 {"id": "gid://shopify/Blog/8", "handle": "guides", "title": "Guides"}]}}}
        if "pageCreate" in q:
            p = body["variables"]["page"]
            return {"data": {"pageCreate": {"page": {"id": "gid://shopify/Page/123", "title": p["title"], "handle": p.get("handle"),
                                                     "isPublished": p["isPublished"]}, "userErrors": []}}}
        if "articleCreate" in q:
            a = body["variables"]["article"]
            return {"data": {"articleCreate": {"article": {"id": "gid://shopify/Article/456", "title": a["title"], "handle": a.get("handle"),
                                                           "isPublished": a["isPublished"], "blog": {"id": a["blogId"]}}, "userErrors": []}}}
        raise AssertionError(q)


def test_publish_refuses_without_confirm_and_makes_an_unpublished_page_once(tmp_path):
    root = _shopify_brand(tmp_path)
    assert seo_desk.get_content_state(root)["store_publish"]["ready"] is True
    asset = seo_desk.generate_content_asset(root, "comparison", competitor="SteelPeak Ware", use_ai=False)["asset"]
    fake = FakeShopify()
    for bad in (False, None, "yes", 1):
        with pytest.raises(ValueError):
            seo_desk.publish_content_draft(root, asset["id"], confirm=bad, kind="page", transport=fake)
    assert fake.calls == []
    desk_routes.load()
    with pytest.raises(ValueError):  # the route only takes a real true
        desk_routes.handle_post(root, "desk/seo/content/publish", {"asset_id": asset["id"], "kind": "page", "confirm": "true"}, {"by": "owner"})
    assert fake.calls == []

    res = seo_desk.publish_content_draft(root, asset["id"], confirm=True, kind="page", transport=fake)
    assert res["ok"] and not res["already"]
    page = fake.calls[0]["variables"]["page"]
    assert page["isPublished"] is False and page["title"] == asset["title"] and page["handle"]
    assert {m["key"] for m in page["metafields"]} == {"title_tag", "description_tag"}
    assert "application/ld+json" in page["body"] and EM not in page["body"]
    d = res["draft"]
    assert d["id"] == "gid://shopify/Page/123" and d["published"] is False and d["created_at"]
    assert d["admin_url"] == "https://admin.shopify.com/store/example-shop/pages/123"
    saved = next(a for a in seo_desk.get_content_state(root)["assets"] if a["id"] == asset["id"])
    assert saved["shopify_draft"]["id"] == "gid://shopify/Page/123"
    assert "shpat_test_token" not in json.dumps(saved)

    again = seo_desk.publish_content_draft(root, asset["id"], confirm=True, kind="article", transport=fake)
    assert again["already"] and again["draft"]["id"] == "gid://shopify/Page/123" and len(fake.calls) == 1


def test_publish_article_goes_to_a_blog_as_a_hidden_draft(tmp_path):
    root = _shopify_brand(tmp_path)
    asset = seo_desk.generate_content_asset(root, "blog_post", topic="How to keep coffee hot all day", use_ai=False)["asset"]
    fake = FakeShopify()
    res = seo_desk.publish_content_draft(root, asset["id"], confirm=True, kind="article", transport=fake)
    assert "blogs(" in fake.calls[0]["query"]
    art = fake.calls[1]["variables"]["article"]
    assert art["blogId"] == "gid://shopify/Blog/7" and art["isPublished"] is False and art["author"]["name"] == "Example Craft"
    assert res["draft"]["admin_url"] == "https://admin.shopify.com/store/example-shop/articles/456"
    assert res["draft"]["blog"] == "News"
    d = store_write.create_draft(root, "article", "Guide", "<p>x</p>", blog_handle="guides", transport=fake)
    assert fake.calls[-1]["variables"]["article"]["blogId"] == "gid://shopify/Blog/8" and d["blog"] == "Guides"


def test_publish_gives_the_scope_message_on_access_denied(tmp_path):
    root = _shopify_brand(tmp_path)
    asset = seo_desk.generate_content_asset(root, "comparison", competitor="SteelPeak Ware", use_ai=False)["asset"]
    for mode in ("graphql", "http"):
        with pytest.raises(ValueError) as e:
            seo_desk.publish_content_draft(root, asset["id"], confirm=True, kind="page", transport=FakeShopify(denied=mode))
        assert "write_content" in str(e.value) and "Nothing was sent" in str(e.value)
    saved = next(a for a in seo_desk.get_content_state(root)["assets"] if a["id"] == asset["id"])
    assert "shopify_draft" not in saved


def test_non_shopify_store_cannot_send_drafts(tmp_path):
    root = _seed_example_brand(tmp_path / "plain")
    sp = seo_desk.get_content_state(root)["store_publish"]
    assert sp["ready"] is False and "not set up" in sp["reason"] and "connections.yaml" not in sp["reason"]
    bb = json.loads((root / "brand_brain.json").read_text(encoding="utf-8"))
    bb["identity"]["store_platform"] = "woocommerce"
    (root / "brand_brain.json").write_text(json.dumps(bb), encoding="utf-8")
    sp = store_write.publish_status(root)
    assert sp["ready"] is False and "not Shopify" in sp["reason"]
    asset = seo_desk.generate_content_asset(root, "comparison", competitor="SteelPeak Ware", use_ai=False)["asset"]
    with pytest.raises(ValueError):
        seo_desk.publish_content_draft(root, asset["id"], confirm=True, kind="page", transport=FakeShopify())
    # a Shopify domain without a token says which setting to add
    (root / "connections.yaml").write_text("store:\n  route: shopify_api\n  domain: example-shop.myshopify.com\n", encoding="utf-8")
    sp = store_write.publish_status(root)
    assert sp["ready"] is False and "SHOPIFY_ACCESS_TOKEN" in sp["reason"]
