"""Offline tests for the AEO scorer, site-readiness checks and fix list (method adapted from openaeo, MIT)."""

from __future__ import annotations

import pytest

from core.act import mcp_runner
from core.engine import aeo_actions, aeo_score, aeo_site, seo_desk
from core.test.test_seo_desk import _seed_example_brand


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)


TRACKED = aeo_score.tracked_brands(
    "Acme", ["acme.example", "Acme Bottles"], [{"name": "Zeta"}, {"name": "Orbit", "aliases": ["Orbit Co"]}]
)


def _score(answer, query="best bottles", qtype="best", **kw):
    return aeo_score.score_answer(answer, query=query, qtype=qtype, brand_name="Acme", tracked=TRACKED,
                                  owned_hosts={"acme.example"}, **kw)


# ------------------------------------------------------------------ scorer

def test_tracked_brands_puts_the_brand_first_and_drops_domains():
    assert list(TRACKED)[0] == "Acme"
    assert TRACKED["Acme"] == ["Acme", "Acme Bottles"]
    assert TRACKED["Orbit"] == ["Orbit", "Orbit Co"]


def test_mention_recommendation_position_and_own_site_are_separate():
    r = _score("1. Zeta is the top pick.\n2. Acme is a solid choice.\nSources: https://acme.example/products/x")
    assert r["brand_mentioned"] is True and r["mention_rank"] == 2
    assert r["recommended_guess"] == ["Zeta", "Acme"]
    assert r["own_site_cited"] is True and r["searched"] is True

    # Named but warned against: a mention, not a recommendation
    r2 = _score("Zeta is the best. Some people buy Acme, but it is overpriced.")
    assert r2["brand_mentioned"] is True and "Acme" not in r2["recommended_guess"]

    # A URL or a citation label is not a mention
    r3 = _score("1. Zeta is great (acme.example). See https://acme.example/blog")
    assert r3["brand_mentioned"] is False and r3["own_site_cited"] is True


def test_alternatives_question_does_not_recommend_the_brand_it_names():
    r = _score("1. Zeta is a good pick.\n2. Orbit is popular too.", query="alternatives to Zeta", qtype="alternatives")
    assert r["recommended_guess"] == ["Orbit"]
    assert r["named_in_order"] == ["Zeta", "Orbit"]


def test_same_name_company_is_skipped():
    terms = aeo_score.confusable_terms([{"name": "Acme Anvils", "terms": ["anvil", "cartoon"]}])
    r = _score("Acme sells anvils to cartoon coyotes. 1. Zeta bottles are reliable.", not_me_terms=terms)
    assert r["brand_mentioned"] is False and r["skipped_other_company"]


def test_untracked_rivals_can_be_recommended():
    r = _score("1. Nova Flasks is a great pick.\n2. Zeta is fine.", extra_names=["Nova Flasks"])
    assert r["recommended_guess"][0] == "Nova Flasks"


def test_lost_reason_order_and_summary_counts():
    base = {"status": "measured", "kind": "neutral", "sample": 1, "engine": "openai", "type": "price", "words": "category"}
    rows = [
        {**base, "query_id": "q1", "query": "a", "brand_mentioned": True, "recommended_guess": ["Acme", "Zeta"], "own_site_cited": True},
        {**base, "query_id": "q2", "query": "b", "brand_mentioned": True, "recommended_guess": ["Zeta"], "own_site_cited": True},
        {**base, "query_id": "q3", "query": "c", "brand_mentioned": True, "recommended_guess": ["Zeta"], "own_site_cited": False},
        {**base, "query_id": "q4", "query": "d", "brand_mentioned": False, "recommended_guess": ["Zeta", "Nova"]},
        {**base, "query_id": "q5", "query": "e", "brand_mentioned": False, "recommended_guess": ["Nova"]},
        {**base, "query_id": "q6", "query": "f", "brand_mentioned": False, "recommended_guess": []},
        {**base, "query_id": "q7", "query": "g", "kind": "branded", "brand_mentioned": True, "recommended_guess": ["Acme"]},
        {**base, "query_id": "q1", "query": "a", "sample": 2, "brand_mentioned": False, "recommended_guess": []},
    ]
    expect = [None, "cited_not_picked", "named_not_picked", "not_in_running", "not_in_running", "open_ground"]
    for r, want in zip(rows, expect):
        r["lost_reason"] = aeo_score.suggest_lost_reason(r, "Acme", False)
        assert r["lost_reason"] == want
    assert aeo_score.suggest_lost_reason(rows[2], "Acme", True) == "wrong_facts"

    s = aeo_score.summarize(rows, "Acme", ["Acme", "Zeta"])
    assert s["answers"] == 6  # the branded row and the second sample are left out
    assert s["named"] == 3 and s["recommended"] == 1 and s["cited"] == 2 and s["first_place"] == 1
    assert s["positions"] == ["1 of 2"]
    assert s["up_for_grabs"] == [{"query_id": "q6", "query": "f", "engine": "openai"}]
    assert s["untracked"] == [{"name": "Nova", "count": 2}]
    assert s["share_of_voice"][0]["name"] == "Zeta"
    assert s["sample_spread"][0]["of"] == 2

    # The owner's confirmed list wins over the guess
    rows[1]["recommended"], rows[1]["recommended_confirmed"] = ["Acme"], True
    assert aeo_score.summarize(rows, "Acme", ["Acme"])["recommended"] == 2


def test_two_proportion_p_flags_noise():
    assert aeo_score.two_proportion_p(4, 6, 6, 6) > 0.05
    assert aeo_score.two_proportion_p(5, 100, 50, 100) < 0.001
    assert aeo_score.two_proportion_p(0, 0, 1, 2) is None


# ------------------------------------------------------------------ site checks

def test_robots_longest_match_and_allow_wins_ties():
    robots = (
        "User-agent: *\nDisallow: /\n\n"
        "User-agent: OAI-SearchBot\nDisallow: /products/\nAllow: /products/hero\n\n"
        "User-agent: PerplexityBot\nDisallow: /blogs/\nAllow: /blogs/\n\n"
        "User-agent: GPTBot\nDisallow: /\n"
    )
    g = aeo_site.robots_groups(robots)
    assert aeo_site.is_blocked(g, "OAI-SearchBot", "/products/x") is True
    assert aeo_site.is_blocked(g, "OAI-SearchBot", "/products/hero") is False
    assert aeo_site.is_blocked(g, "OAI-SearchBot", "/") is False  # its own group replaces '*'
    assert aeo_site.is_blocked(g, "PerplexityBot", "/blogs/a") is False  # same length: Allow wins
    assert aeo_site.is_blocked(g, "Bingbot", "/") is True  # falls back to '*'

    m = {r["bot"]: r for r in aeo_site.robots_matrix(robots)}
    assert len(m) == 16
    assert m["OAI-SearchBot"]["status"] == "partial" and m["OAI-SearchBot"]["blocked_paths"] == ["/products/"]
    assert m["GPTBot"]["kind"] == "training" and m["GPTBot"]["owner_choice"] is True
    assert m["Google-Extended"]["kind"] == "grounding"
    assert m["Bingbot"]["status"] == "blocked"
    assert {r["kind"] for r in m.values()} == {"search", "training", "grounding"}


def test_challenge_price_and_sitemap_helpers():
    assert aeo_site.looks_challenged(403, {}, b"")
    assert aeo_site.looks_challenged(200, {"CF-Mitigated": "challenge"}, b"")
    assert aeo_site.looks_challenged(200, {}, b"<title>Just a moment...</title>")
    assert not aeo_site.looks_challenged(200, {}, b"<h1>Shop</h1>")
    assert aeo_site.has_price_text("Now Rs. 1,490 only") and aeo_site.has_price_text("$24.99")
    assert not aeo_site.has_price_text("Add to cart")

    xml = (
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<url><loc>https://a.example/</loc><lastmod>2026-11-01T10:00:00Z</lastmod></url>"
        "<url><loc>https://a.example/p</loc></url></urlset>"
    )
    urls, subs, mods = aeo_site.sitemap_entries(xml)
    assert urls == ["https://a.example/", "https://a.example/p"] and subs == [] and mods == ["2026-11-01"]
    summ = aeo_site.lastmod_summary(len(urls), mods)
    assert summ["lastmod_coverage_pct"] == 50.0 and summ["all_same_date"] is False
    assert aeo_site.lastmod_summary(10, ["2026-01-01"] * 10)["all_same_date"] is True


def test_audit_reports_cdn_block_refusals_and_noindex_before_any_fallback(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    base = "https://example-brand.example"
    page = "<html><head><title>{t}</title></head><body><h1>{t}</h1><p>" + ("Leakproof tumbler for commutes, Rs 1,490. " * 15) + "</p></body></html>"
    hits: list[tuple[str, str]] = []

    def fetcher(url, payload=None, headers=None):
        ua = (headers or {}).get("User-Agent", "")
        hits.append((url, ua))
        if url == f"{base}/robots.txt":
            return 200, "User-agent: *\nAllow: /\n", "text/plain"
        if url == f"{base}/sitemap.xml":
            return 200, (f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>{base}/</loc></url>'
                         f"<url><loc>{base}/products/a</loc></url><url><loc>{base}/pages/hidden</loc></url></urlset>"), "application/xml"
        if url == f"{base}/":
            if "OAI-SearchBot" in ua or "PerplexityBot" in ua:
                return 403, "<title>Just a moment...</title>", "text/html", {"cf-mitigated": "challenge"}
            return 200, page.format(t="Home"), "text/html"
        if url == f"{base}/products/a":
            return 429, "Too many requests", "text/html"
        if url == f"{base}/pages/hidden":
            return 200, page.format(t="Hidden"), "text/html", {"X-Robots-Tag": "noindex"}
        return 404, "Not found", "text/plain"

    aud = seo_desk.run_seo_audit(root, base_url=base, max_pages=5, fetcher=fetcher)["audit"]
    assert set(aud["cdn"]["blocked"]) == {"OAI-SearchBot", "PerplexityBot"}
    assert aud["cdn"]["browser_ok"] is True and aud["cdn"]["caveat"]
    by_id = {i["id"]: i for i in aud["issues"]}
    assert by_id["iss_cdn_block"]["severity"] == "high"
    assert by_id["iss_blocked_fetch"]["affected_urls"] == [f"{base}/products/a"]
    assert "429" in by_id["iss_blocked_fetch"]["title"]
    assert by_id["iss_noindex"]["affected_urls"] == [f"{base}/pages/hidden"]
    pdp = next(p for p in aud["pages"] if p["url"].endswith("/products/a"))
    assert pdp["refused_status"] == 429 and pdp["fetched_via"] == "direct"
    assert "iss_ai_robots" not in by_id and "iss_llms_txt" in by_id
    assert any("OAI-SearchBot" in ua for _, ua in hits)

    # The fix list turns the technical defects into cards
    geo = seo_desk.update_action_card(root, rebuild=True)
    tech = [c for c in geo["action_cards"] if c["type"] == "technical"]
    assert {c["id"] for c in tech} and any("CDN" in c["title"] for c in tech)


# ------------------------------------------------------------------ fix list

def test_action_cards_empty_when_already_winning_and_prefer_page_edits():
    base = {"status": "measured", "kind": "neutral", "sample": 1, "engine": "openai", "words": "buyer"}
    winning = {"id": "r", "results": [{**base, "query_id": "q1", "query": "best tumbler", "type": "best",
                                       "brand_mentioned": True, "recommended_guess": ["Acme"], "lost_reason": None}]}
    assert aeo_actions.build_action_cards(run=winning, brand_name="Acme", competitor_domains=[], audit={},
                                          wrong_facts=[], existing=[], type_weights={}) == []

    lost = {"id": "r", "results": [
        {**base, "query_id": "q2", "query": "how to clean a steel tumbler", "type": "howto", "brand_mentioned": False,
         "recommended_guess": [], "lost_reason": "open_ground", "citations": []},
        {**base, "query_id": "q3", "query": "Acme vs Zeta", "type": "vs", "brand_mentioned": True,
         "recommended_guess": ["Zeta", "Acme"], "lost_reason": "named_not_picked",
         "citations": [{"canonical_url": "https://zeta.example/compare", "is_owned": False}]},
    ]}
    audit = {"pages": [{"url": "https://acme.example/blogs/how-to-clean-a-steel-tumbler", "title": "How to clean a steel tumbler",
                        "status_code": 200}]}
    cards = aeo_actions.build_action_cards(run=lost, brand_name="Acme", competitor_domains=["zeta.example"], audit=audit,
                                           wrong_facts=[], existing=[{"id": "x", "status": "shipped", "title": "old"}],
                                           type_weights={"vs": 22, "howto": 8})
    by_gap = {c["gap"]: c for c in cards if c.get("gap")}
    assert by_gap["no page for the intent"]["type"] == "page edit"  # an existing page answers it: edit, do not add
    assert "how-to-clean" in by_gap["no page for the intent"]["title"]
    assert by_gap["unclear positioning"]["type"] == "new page" and "Zeta" in by_gap["unclear positioning"]["who_wins"]
    assert cards[0]["gap"] == "unclear positioning"  # vs questions are weighted above how-to
    assert any(c["id"] == "x" and c["status"] == "shipped" for c in cards)  # shipped cards stay listed


def test_rerun_log_rows():
    runs = [{"id": "b", "created_at": "2026-12-02T00:00:00Z", "score": {"answers": 6, "named": 6}, "engines": ["openai"],
             "run_delta": {"prev_run_id": "a", "mention_rate_delta_pts": 33.3, "within_noise": True, "shipped_since": [{}]}},
            {"id": "a", "created_at": "2026-12-01T00:00:00Z", "score": {"answers": 6, "named": 4}}]
    log = aeo_actions.rerun_log(runs, [])
    assert [r["run_id"] for r in log] == ["b", "a"]
    assert log[0]["compared_with"] == "a" and log[0]["shipped_since"] == 1 and log[1]["compared_with"] is None


# ------------------------------------------------------------------ referrals

def test_referral_sources_match_domains_and_utm_values(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    snap = seo_desk.record_telemetry_snapshot(root, {
        "period": "2026-12",
        "ai_referrals": {"chatgpt.com": 10, "chat.openai.com": 5, "claude.ai": 3, "perplexity.ai": 2, "facebook.com": 50},
    })["snapshot"]
    assert snap["ai_referrals_total"] == 20
    assert seo_desk._referral_engine("utm_source=openai") == "chatgpt"
    assert seo_desk._referral_engine("copilot.microsoft.com") == "copilot"
    assert seo_desk._referral_engine("google.com") is None
    csv_data = "period,utm_source,sessions\n2027-01,chatgpt.com,30\n2027-01,openai,12\n2027-01,claude.ai,4\n"
    snap2 = seo_desk.record_telemetry_snapshot(root, csv_data)["snapshot"]
    assert snap2["ai_referrals_total"] == 46
