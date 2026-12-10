"""PRD 23: the AEO query board (core/engine/aeo_queries.py) and SEO launch and watch (core/engine/seo_launch.py).

Offline: a fictional brand, a fake asker in place of ChatGPT, Gemini and Claude, and a fake fetcher in place of the
live store."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.act import mcp_runner
from core.console import desk_routes
from core.engine import aeo_queries, brand_brain, seo_desk, seo_launch
from core.test.test_seo_desk import _seed_example_brand


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)


def _with_store(root: Path) -> Path:
    brand_brain.write_file(root, "brain.md", (
        "# Example Craft Brain\n\n> Last updated: 2026-12-01\n\n## About This Brand\n\n"
        "Practical insulated drinkware studio. It sells online across India and from one flagship store on "
        "Linking Road, Mumbai, with tastings on weekends.\n\nOne customer once wrote to us from Dallas.\n"
    ), auto_strip_em_dash=True, log_change=False)
    return root


# ---------------------------------------------------------------- where the brand sells

def test_presence_reads_store_cities_and_skips_a_one_off_foreign_city(tmp_path):
    online = _seed_example_brand(tmp_path / "a")
    assert aeo_queries.detect_presence(online)["mode"] == "online"
    shop = _with_store(_seed_example_brand(tmp_path / "b"))
    p = aeo_queries.detect_presence(shop)
    assert p["mode"] == "omnichannel"
    assert p["cities"] == ["Mumbai"] and "Linking Road" in p["areas"] and p["country"] == "India"
    assert any("flagship store" in e for e in p["evidence"])
    # the owner's answer replaces the guess, and reset brings the guess back
    aeo_queries.save_presence(online, mode="omnichannel", cities="Pune, Goa", areas="", country="India")
    assert aeo_queries.get_presence(online)["cities"] == ["Pune", "Goa"]
    with pytest.raises(ValueError):
        aeo_queries.save_presence(online, mode="omnichannel", cities="")
    assert aeo_queries.reset_presence(online)["presence"]["mode"] == "online"


# ---------------------------------------------------------------- stage and value

def test_stage_words_and_value_order():
    assert aeo_queries.classify_stage("buy insulated tumbler online with cash on delivery") == "buy"
    assert aeo_queries.classify_stage("where to buy tumblers in Mumbai") == "choose"
    assert aeo_queries.classify_stage("SteelPeak vs UrbanSip") == "compare"
    assert aeo_queries.classify_stage("best tumblers for office") == "explore"
    assert aeo_queries.classify_stage("how to stop my coffee going cold") == "problem"
    ctx = {"mode": "omnichannel", "cities": ["Mumbai"], "areas": [], "rivals": ["UrbanSip"], "best_kinds": ["tumbler"]}
    v = {s: aeo_queries.score_query("tumblers", s, ctx)[0] for s in aeo_queries.STAGES}
    assert v["buy"] > v["choose"] > v["compare"] > v["explore"] > v["problem"]
    local, why = aeo_queries.score_query("where to buy tumblers in Mumbai", "choose", ctx)
    assert local > v["choose"] and any("store" in w for w in why)
    online_near, why2 = aeo_queries.score_query("tumbler shop near me", "buy", {**ctx, "mode": "online"})
    assert online_near < v["buy"] and any("online only" in w for w in why2)
    assert all(1 <= aeo_queries.score_query("x", s, ctx)[0] <= 100 for s in aeo_queries.STAGES)


# ---------------------------------------------------------------- the list

def test_plan_spreads_questions_over_five_stages_and_never_names_the_brand(tmp_path):
    root = _with_store(_seed_example_brand(tmp_path / "b"))
    st = aeo_queries.plan_value_queries(root, count=30)
    neutral = [q for q in st["queries"] if q["kind"] != "branded"]
    assert len(neutral) == 30 == st["neutral_count"]
    assert {q["stage"] for q in neutral} == set(aeo_queries.STAGES)
    assert not any("example craft" in q["query"].lower() for q in neutral)
    assert any(q["local"] and "Mumbai" in q["query"] for q in neutral)
    assert all(1 <= q["value"] <= 100 and q["value_why"] for q in neutral)
    assert sum(1 for q in st["queries"] if q["kind"] == "branded") == 5  # fits under the cap, facts check only
    # 50 questions leave no room for branded ones; 10 is honoured too
    assert aeo_queries.plan_value_queries(root, count=50)["neutral_count"] <= 50
    small = aeo_queries.plan_value_queries(root, count=10)
    assert small["neutral_count"] == 10 and small["plan_count"] == 10


def test_edits_keep_ids_and_survive_a_rebuild(tmp_path):
    root = _seed_example_brand(tmp_path / "a")
    st = aeo_queries.plan_value_queries(root, count=10)
    st = aeo_queries.edit_query(root, action="add", query="best leakproof tumbler for a laptop bag")
    mine = next(q for q in st["queries"] if q["query"] == "best leakproof tumbler for a laptop bag")
    assert mine["custom"] and mine["stage"] == "explore"
    with pytest.raises(ValueError):
        aeo_queries.edit_query(root, action="add", query="best leakproof tumbler for a laptop bag")
    st = aeo_queries.edit_query(root, action="stage", query_id=mine["id"], stage="buy")
    assert next(q for q in st["queries"] if q["id"] == mine["id"])["stage"] == "buy"
    other = next(q for q in st["queries"] if not q["custom"] and q["kind"] != "branded")
    st = aeo_queries.edit_query(root, action="edit", query_id=other["id"], query="tumbler that fits a car cup holder")
    edited = next(q for q in st["queries"] if q["id"] == other["id"])
    assert edited["query"] == "tumbler that fits a car cup holder" and edited["custom"]
    st = aeo_queries.edit_query(root, action="toggle", query_id=edited["id"])
    assert next(q for q in st["queries"] if q["id"] == edited["id"])["enabled"] is False
    st = aeo_queries.plan_value_queries(root, count=10)  # a rebuild keeps both of the owner's questions
    ids = {q["id"] for q in st["queries"]}
    assert mine["id"] in ids and other["id"] in ids
    assert st["neutral_count"] == 10
    st = aeo_queries.edit_query(root, action="delete", query_id=mine["id"])
    assert mine["id"] not in {q["id"] for q in st["queries"]}


# ---------------------------------------------------------------- run, side by side, sources

def _fake_asker(engine: str, query: str) -> dict:
    """Gemini and Claude both cite a forum thread and a magazine; only Claude names the brand, and only on price
    questions. ChatGPT cites a rival's own site."""
    cites = {
        "openai": [{"url": "https://urbansip.example/blog/best-tumblers", "title": "UrbanSip blog"}],
        "gemini": [{"url": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc", "title": "homemag.example"},
                   {"url": "https://www.reddit.com/r/BuyItForLife/comments/x1/best_tumbler/", "title": "reddit thread"}],
        "claude": [{"url": "https://homemag.example/best-tumblers-2026?utm_source=x", "title": "Best tumblers 2026"},
                   {"url": "https://example-brand.example/products/insulated-tumbler", "title": "Example tumbler"}],
    }[engine]
    named = engine == "claude" and ("under" in query or "price" in query)
    text = ("1. UrbanSip Glide\n2. SteelPeak Flask" + ("\n3. Example Craft Insulated Tumbler" if named else "")
            + "\nSources:\n" + "\n".join(c["url"] for c in cites if "vertexaisearch" not in c["url"]))
    return {"status": "measured", "answer": text, "citations": cites, "model": engine}


def test_run_fills_the_side_by_side_grid_and_ranks_sites_by_value(tmp_path):
    root = _seed_example_brand(tmp_path / "a")
    aeo_queries.plan_value_queries(root, count=10)
    job = aeo_queries.start_run(root, asker=_fake_asker, wait=True)
    assert job["state"] == "done" and job["done"] == job["total"] == 15 * 3  # 10 neutral + 5 branded, three AIs
    st = aeo_queries.board_state(root)
    row = next(r for r in st["grid"] if r["kind"] != "branded")
    assert set(row["cells"]) == {"openai", "gemini", "claude"}
    assert row["cells"]["gemini"]["sources"][0]["site"] == "homemag.example"  # Gemini's redirect resolved by title
    assert set(st["per_engine"]) == {"openai", "gemini", "claude"}
    sites = {s["site"]: s for s in st["sources"]["sites"]}
    assert sites["homemag.example"]["engines"] == ["claude", "gemini"]
    assert sites["reddit.com"]["kind"] == "forum" and "thread" in sites["reddit.com"]["action"]
    assert sites["urbansip.example"]["kind"] == "competitor" and not sites["urbansip.example"]["reachable"]
    assert sites["example-brand.example"]["kind"] == "own" and not sites["example-brand.example"]["reachable"]
    order = [s["site"] for s in st["sources"]["sites"]]
    assert order.index("homemag.example") < order.index("urbansip.example")
    assert sites["homemag.example"]["score"] > sites["reddit.com"]["score"] * 0.5
    assert st["sources"]["threads"] and "reddit.com" in st["sources"]["threads"][0]["url"]


def test_run_refuses_when_no_ai_can_answer(tmp_path, monkeypatch):
    root = _seed_example_brand(tmp_path / "a")
    aeo_queries.plan_value_queries(root, count=10)
    monkeypatch.setattr(aeo_queries.env_util, "load_env", lambda r: {})
    with pytest.raises(ValueError, match="None of the chosen AIs"):
        aeo_queries.start_run(root)
    ready = aeo_queries.engine_ready(root)
    assert not any(v["ready"] for v in ready.values()) and all(v["missing"] for v in ready.values())


def test_routes_are_registered(tmp_path):
    desk_routes.load()
    root = _seed_example_brand(tmp_path / "a")
    st = desk_routes.handle_post(root, "desk/seo/aeo/plan", {"count": 10}, {"by": "owner"})
    assert st["neutral_count"] == 10
    st = desk_routes.handle_get(root, "desk/seo/aeo/board", {}, {"by": "owner"})
    assert [s["id"] for s in st["stages"]] == list(aeo_queries.STAGES)
    assert desk_routes.handle_get(root, "desk/seo/aeo/job", {}, {"by": "owner"})["ok"]
    ls = desk_routes.handle_get(root, "desk/seo/launch/state", {}, {"by": "owner"})
    assert ls["checks"] == [] and len(ls["manual"]) == len(seo_launch.MANUAL_STEPS) and ls["pages"]


# ---------------------------------------------------------------- SEO launch checks on a fake store

def _fake_store(pages: dict):
    def fetch(url, method="GET"):
        hit = pages.get(url)
        if hit is None:
            return {"status": 404, "headers": {}, "body": b""}
        status, headers, body = hit
        return {"status": status, "headers": headers, "body": body.encode("utf-8") if isinstance(body, str) else body}
    return fetch


def test_launch_checks_grade_a_store_with_common_new_site_mistakes(tmp_path):
    root = _seed_example_brand(tmp_path / "a")
    home = ('<html><head><link rel="canonical" href="https://www.example-brand.example/">'
            '<link rel="icon" href="/favicon.png">'
            '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Organization","name":"Example Craft",'
            '"logo":"https://www.example-brand.example/logo.png"}</script></head><body>'
            '<a href="/products/insulated-tumbler">Tumbler</a><a href="/collections/all">All</a></body></html>')
    product = '<html><head><meta name="robots" content="noindex,follow"></head><body>Tumbler</body></html>'
    png16 = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (16).to_bytes(4, "big") + (16).to_bytes(4, "big") + b"\x08\x06"
    urls = "".join(f"<url><loc>https://www.example-brand.example/products/p{i}</loc><lastmod>2024-12-17</lastmod></url>" for i in range(30))
    fetch = _fake_store({
        "http://example-brand.example/": (301, {"location": "https://example-brand.example/"}, ""),
        "https://example-brand.example/": (301, {"location": "https://www.example-brand.example/"}, ""),
        "http://www.example-brand.example/": (301, {"location": "https://www.example-brand.example/"}, ""),
        "https://www.example-brand.example/": (200, {}, home),
        "https://www.example-brand.example/robots.txt": (200, {}, "User-agent: *\nAllow: /\nUser-agent: OAI-SearchBot\nDisallow: /\n"),
        "https://www.example-brand.example/sitemap.xml": (200, {}, f"<urlset>{urls}</urlset>"),
        "https://example-brand.example/products/insulated-tumbler": (301, {"location": "https://www.example-brand.example/products/insulated-tumbler"}, ""),
        "https://www.example-brand.example/products/insulated-tumbler": (200, {}, product),
        "https://www.example-brand.example/favicon.png": (200, {}, png16),
    })
    st = seo_launch.run_checks(root, fetcher=fetch)
    by = {c["id"]: c for c in st["checks"]}
    assert by["canonical_host"]["status"] == "warn" and "2 redirects" in by["canonical_host"]["detail"]
    assert by["noindex"]["status"] == "fail" and "Product" in by["noindex"]["detail"]
    assert by["sitemap_split"]["status"] == "warn" and "NOT listed" in by["sitemap_split"]["detail"]
    assert by["lastmod"]["status"] == "warn"
    assert by["website_schema"]["status"] == "warn"
    assert by["org_schema"]["status"] == "warn" and "0 sameAs" in by["org_schema"]["detail"]
    assert by["favicon"]["status"] == "warn" and "16" in by["favicon"]["detail"]
    assert by["search_bots"]["status"] == "fail" and "OAI-SearchBot" in by["search_bots"]["detail"]
    assert st["check_counts"]["fail"] >= 2 and st["ran_at"]
    st = seo_launch.set_manual(root, "gsc_domain", True)
    assert st["manual_done"] == 1
    with pytest.raises(ValueError):
        seo_launch.set_manual(root, "nope", True)


def test_search_console_watch_splits_brand_questions_and_page_two(tmp_path):
    root = _seed_example_brand(tmp_path / "a")
    rx = seo_launch.brand_regex(seo_desk._brand_truth(root))
    assert rx.split("|")[0] == "example craft" and "exampe craft" not in rx and "examplecraft" in rx
    csv_text = ("Top queries,Clicks,Impressions,CTR,Position\n"
                "example craft tumbler,40,300,13.3%,1.2\n"
                "examplecraft,22,90,24%,1\n"
                "how to keep coffee hot all day,3,900,0.3%,14.5\n"
                "best insulated tumbler india,5,1200,0.4%,18\n"
                "leakproof tumbler,9,400,2.2%,7\n")
    st = seo_launch.import_gsc(root, csv_text, period="28 days")
    w = st["watch"]
    assert w["has_data"] and w["brand"]["queries"] == 2 and w["non_brand"]["queries"] == 3
    assert [r["query"] for r in w["striking"]] == ["best insulated tumbler india", "how to keep coffee hot all day"]
    assert [r["query"] for r in w["questions"]] == ["how to keep coffee hot all day"]
    assert w["top10_non_brand"] == 1
    with pytest.raises(ValueError):
        seo_launch.import_gsc(root, "a,b\n1,2\n")


def test_page_plan_has_rival_price_and_city_pages(tmp_path):
    root = _with_store(_seed_example_brand(tmp_path / "b"))
    aeo_queries.plan_value_queries(root, count=30)
    pages = seo_launch.get_state(root)["pages"]
    kinds = {p["kind"] for p in pages}
    assert {"store", "alternative", "vs", "trust"} <= kinds
    store = next(p for p in pages if p["kind"] == "store")
    assert "Mumbai" in store["title"] and "LocalBusiness" in store["schema"]
    assert any("UrbanSip" in p["title"] for p in pages)
    assert json.dumps(pages).count("—") == 0
