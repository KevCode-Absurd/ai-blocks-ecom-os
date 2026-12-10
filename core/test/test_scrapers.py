"""Scraper layer (PRD 21, T7): three providers, keys in headers only, capped runs with credits, and influencers that
are never made up. All HTTP is mocked; no test reaches Firecrawl, Apify or Claude."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from core.connect import scrapers
from core.engine import creative_desk

FC_KEY = "fc-test-key-123456"
AP_KEY = "apify-test-key-123456"


class FakeHttp:
    """Records every request; answers Firecrawl v2 and Apify like the real APIs do."""

    def __init__(self, *, remaining=1000, search_items=None, pages=None, apify=None):
        self.calls: list[tuple] = []
        self.remaining = remaining
        self.search_items = search_items or []
        self.pages = pages or {}
        self.apify = apify or {}

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, dict(headers or {}), body))
        if url.endswith("/v2/team/credit-usage"):
            return 200, json.dumps({"success": True, "data": {"remainingCredits": self.remaining}}).encode()
        if url.endswith("/v2/search"):
            self.remaining -= 2
            return 200, json.dumps({"success": True, "data": {"web": self.search_items}, "creditsUsed": 2}).encode()
        if url.endswith("/v2/scrape"):
            self.remaining -= 1
            pg = self.pages.get(body["url"])
            if pg is None:
                return 200, json.dumps({"success": True, "data": {"markdown": "", "metadata": {"statusCode": 404, "url": body["url"]}}}).encode()
            return 200, json.dumps({"success": True, "data": {"markdown": pg.get("markdown", ""), "metadata": {
                "title": pg.get("title", ""), "description": pg.get("description", ""), "statusCode": 200,
                "url": body["url"], "creditsUsed": 1}}}).encode()
        for actor, items in self.apify.items():
            if f"/acts/{actor}/" in url:
                return 200, json.dumps(items).encode()
        return 404, b"{}"

    def urls(self):
        return [c[1] for c in self.calls]


def _brand(tmp_path: Path, env: str = "") -> Path:
    root = tmp_path / "brand"
    root.mkdir(parents=True, exist_ok=True)
    if env:
        (root / ".env").write_text(env, encoding="utf-8")
    return root


@pytest.fixture
def board(monkeypatch):
    posted: list[dict] = []
    mod = types.ModuleType("core.orchestrator.board")
    mod.post_card = lambda root, **kw: posted.append(kw) or {"id": f"card_{len(posted)}"}
    monkeypatch.setitem(sys.modules, "core.orchestrator.board", mod)
    import core.orchestrator as orch
    monkeypatch.setattr(orch, "board", mod, raising=False)
    return posted


# ------------------------------------------------------------------ settings and status

def test_settings_default_to_firecrawl_and_validate(tmp_path):
    root = _brand(tmp_path)
    st = scrapers.settings(root)
    assert st["provider"] == "firecrawl" and st["max_pages_per_run"] == 20
    with pytest.raises(ValueError):
        scrapers.save_settings(root, provider="scrapingbee")
    with pytest.raises(ValueError):
        scrapers.save_settings(root, max_pages_per_run=0)
    with pytest.raises(ValueError):
        scrapers.save_settings(root, mcp_tool_prefix="rm -rf")
    out = scrapers.save_settings(root, provider="apify", max_pages_per_run=7, by="owner")
    assert out["provider"] == "apify" and out["settings"]["max_pages_per_run"] == 7
    assert out["ready"] is False and "APIFY_API_KEY" in out["why_not_ready"]


def test_status_never_returns_key_values(tmp_path):
    root = _brand(tmp_path, f"FIRECRAWL_API_KEY={FC_KEY}\nAPIFY_API_KEY={AP_KEY}\n")
    st = scrapers.status(root)
    assert st["ready"] is True and st["keys"] == {"firecrawl": True, "apify": True}
    blob = json.dumps(st)
    assert FC_KEY not in blob and AP_KEY not in blob


# ------------------------------------------------------------------ keys never in a URL

def test_guard_refuses_keys_in_urls():
    with pytest.raises(scrapers.KeyInUrlError):
        scrapers._guard_url(f"https://api.example.com/x?token={AP_KEY}", (AP_KEY,))
    with pytest.raises(scrapers.KeyInUrlError):
        scrapers._guard_url("https://api.example.com/x?api_key=abc", ())
    with pytest.raises(scrapers.KeyInUrlError):
        scrapers._guard_url(f"https://api.example.com/{FC_KEY}/x", (FC_KEY,))
    scrapers._guard_url("https://api.example.com/x?limit=5", (FC_KEY,))


def test_firecrawl_and_apify_send_keys_in_headers_only(tmp_path):
    http = FakeHttp(search_items=[{"url": "https://www.instagram.com/a_creator/", "title": "A", "description": "d"}],
                    pages={"https://example.com/p": {"markdown": "hello", "title": "T"}},
                    apify={scrapers.APIFY_IG_SEARCH: [], scrapers.APIFY_WEB: [{"url": "https://example.com/p", "text": "x"}]})
    fc = scrapers.FirecrawlProvider(FC_KEY, http)
    fc.search("q", 3)
    fc.scrape("https://example.com/p")
    fc.credits_left()
    ap = scrapers.ApifyProvider(AP_KEY, http)
    ap.search("q", 3)
    ap.scrape("https://example.com/p")
    for method, url, headers, body in http.calls:
        assert FC_KEY not in url and AP_KEY not in url and "token=" not in url and "key=" not in url
        assert headers["Authorization"] in (f"Bearer {FC_KEY}", f"Bearer {AP_KEY}")
        assert FC_KEY not in json.dumps(body or {}) and AP_KEY not in json.dumps(body or {})


def test_creative_desk_has_no_key_in_url_left():
    src = (Path(creative_desk.__file__)).read_text(encoding="utf-8")
    assert "?token=" not in src and "?key=" not in src
    from core.engine import coherence
    assert "?key=" not in Path(coherence.__file__).read_text(encoding="utf-8")


# ------------------------------------------------------------------ providers

def test_firecrawl_search_scrape_and_errors(tmp_path):
    http = FakeHttp(search_items=[{"url": "https://www.instagram.com/a/", "title": "A (@a)", "description": "12K Followers"},
                                  {"title": "no url"}],
                    pages={"https://www.instagram.com/a/": {"markdown": "# A", "title": "A (@a)", "description": "12K Followers, 10 Following, 300 Posts"}})
    fc = scrapers.FirecrawlProvider(FC_KEY, http)
    s = fc.search("site:instagram.com gold", 5)
    assert s["ok"] and len(s["results"]) == 1 and s["credits"] == 2
    p = fc.scrape("https://www.instagram.com/a/")
    assert p["ok"] and p["description"].startswith("12K") and p["credits"] == 1
    missing = fc.scrape("https://www.instagram.com/gone/")
    assert missing["ok"] is False and "404" in missing["error"]
    assert fc.credits_left() == 1000 - 2 - 1 - 1
    assert scrapers.FirecrawlProvider("", http).ready()[0] is False

    def broken(method, url, headers, body, timeout):
        return 401, json.dumps({"success": False, "error": "Unauthorized: invalid token"}).encode()
    bad = scrapers.FirecrawlProvider(FC_KEY, broken).search("q")
    assert bad["ok"] is False and "401" in bad["error"] and bad["results"] == []


def test_apify_profile_maps_only_returned_fields(tmp_path):
    http = FakeHttp(apify={scrapers.APIFY_IG_PROFILE: [{
        "username": "jewel_daily", "fullName": "Jewel Daily", "biography": "Gold jewellery styling",
        "followersCount": 40000, "postsCount": 210,
        "latestPosts": [{"url": "https://www.instagram.com/p/x/", "likesCount": 800, "commentsCount": 40},
                        {"url": "https://www.instagram.com/p/y/", "likesCount": 1000, "commentsCount": 60}]}]})
    ap = scrapers.ApifyProvider(AP_KEY, http)
    p = ap.scrape("https://www.instagram.com/jewel_daily/")
    assert p["ok"] and p["profile"]["followers"] == 40000 and "following" not in p["profile"]
    prof = scrapers.parse_profile_text("https://www.instagram.com/jewel_daily/", structured=p["profile"])
    assert prof["engagement_rate"] == round((840 + 1060) / 2 / 40000 * 100, 2)
    assert "recent posts" in prof["engagement_basis"]
    assert ap.search("q", platform="youtube")["ok"] is False


def test_mcp_provider_runs_claude_on_plan_without_api_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-not-for-child")
    seen = {}

    def runner(argv, **kw):
        seen["argv"], seen["env"] = argv, kw["env"]
        reply = {"final_url": "https://www.youtube.com/@goldtalk", "title": "Gold Talk - YouTube",
                 "description": "Jewellery reviews.", "markdown": "Gold Talk 52K subscribers 120 videos"}
        return types.SimpleNamespace(stdout=json.dumps({"result": "```json\n" + json.dumps(reply) + "\n```"}), stderr="")
    mp = scrapers.McpProvider(tmp_path, "mcp__firecrawl", runner=runner)
    page = mp.scrape("https://www.youtube.com/@goldtalk")
    assert page["ok"] and page["title"] == "Gold Talk - YouTube"
    assert "--allowedTools" in seen["argv"] and "mcp__firecrawl" in seen["argv"] and "-p" in seen["argv"]
    assert "ANTHROPIC_API_KEY" not in seen["env"]

    def failing(argv, **kw):
        return types.SimpleNamespace(stdout=json.dumps({"result": '{"error": "tool not available"}'}), stderr="")
    bad = scrapers.McpProvider(tmp_path, "mcp__firecrawl", runner=failing).search("q")
    assert bad["ok"] is False and "tool not available" in bad["error"]


# ------------------------------------------------------------------ parsing real pages only

def test_parse_profile_text_only_returns_found_fields():
    p = scrapers.parse_profile_text(
        "https://www.instagram.com/gold.rings/", "Gold Rings (@gold.rings) • Instagram photos and videos",
        "12.5K Followers, 340 Following, 520 Posts - See Instagram photos and videos from Gold Rings (@gold.rings)")
    assert p == {"platform": "instagram", "kind": "profile", "handle": "gold.rings", "followers": 12500,
                 "following": 340, "posts": 520, "name": "Gold Rings"}
    bare = scrapers.parse_profile_text("https://www.instagram.com/someone/", "", "")
    assert bare == {"platform": "instagram", "kind": "profile", "handle": "someone"}
    post = scrapers.parse_profile_text("https://www.instagram.com/p/ABC123/", "",
                                       '1,234 likes, 56 comments - stylist_ana on December 1, 2025: "Gold layering"')
    assert post["handle"] == "stylist_ana" and post["post_likes"] == 1234 and post["post_comments"] == 56
    yt = scrapers.parse_profile_text("https://www.youtube.com/@goldtalk", "Gold Talk - YouTube", "Reviews",
                                     "Gold Talk 1.2M subscribers 120 videos")
    assert yt["subscribers"] == 1200000 and yt["followers"] == 1200000 and yt["name"] == "Gold Talk"
    assert scrapers.parse_count("3 lakh") == 300000 and scrapers.parse_count("n/a") is None
    assert scrapers.classify_url("https://www.instagram.com/explore/")["kind"] == "other"


def test_run_caps_pages_and_logs_credits(tmp_path):
    root = _brand(tmp_path)
    http = FakeHttp(search_items=[], pages={"https://e.com/1": {"markdown": "x"}})
    run = scrapers.Run(root, scrapers.FirecrawlProvider(FC_KEY, http), purpose="test", max_pages=2)
    run.search("q", 5)
    run.scrape("https://e.com/1")
    with pytest.raises(scrapers.BudgetExceeded):
        run.scrape("https://e.com/1")
    rec = run.finish()
    assert rec["pages"] == 2 and rec["cap"] == 2 and rec["credits_used"] == 3
    assert rec["credits_basis"] == "account balance before and after" and rec["credits_left"] == 997
    assert scrapers.list_runs(root)[0]["credits_used"] == 3


# ------------------------------------------------------------------ influencers: never made up

def test_discover_without_scraper_invents_nothing(tmp_path, board):
    root = _brand(tmp_path)
    res = creative_desk.discover_creators(root, niche="fine jewellery", limit=10)
    assert res["creators"] == [] and res["status"] == "no_scraper" and res["ok"] is False
    st = creative_desk.get_influencers_state(root)
    assert st["creators"] == [] and st["scraper"]["ready"] is False and board == []
    assert not (root / "outputs" / "creative_desk" / "influencers.json").exists()


def test_discover_with_firecrawl_stores_real_fields_and_posts_outreach(tmp_path, board):
    root = _brand(tmp_path, f"FIRECRAWL_API_KEY={FC_KEY}\n")
    http = FakeHttp(
        search_items=[
            {"url": "https://www.instagram.com/gold.stylist/", "title": "Gold Stylist (@gold.stylist)",
             "description": "18K Followers, 300 Following, 410 Posts - See Instagram photos and videos from Gold Stylist (@gold.stylist)"},
            {"url": "https://www.instagram.com/p/XYZ/", "title": "post",
             "description": '900 likes, 31 comments - jewel.notes on November 2, 2026: "gold jewellery haul"'},
            {"url": "https://www.instagram.com/explore/tags/gold/", "title": "tag page", "description": ""},
            {"url": "https://blog.example.com/top-creators", "title": "list", "description": "not a profile"},
        ],
        pages={"https://www.instagram.com/jewel.notes/": {"title": "Jewel Notes (@jewel.notes)",
                                                         "description": "5,200 Followers, 80 Following, 95 Posts - See Instagram photos and videos from Jewel Notes (@jewel.notes)",
                                                         "markdown": "Fine jewellery and gold styling notes"}})
    res = creative_desk.discover_creators(root, niche="fine jewellery gold", platform="instagram", min_followers=1000,
                                          max_followers=50000, limit=5, http=http)
    assert res["ok"] and res["found"] == 2
    by = {c["handle"]: c for c in res["creators"]}
    gs, jn = by["@gold.stylist"], by["@jewel.notes"]
    assert gs["followers"] == 18000 and gs["source_url"] == "https://www.instagram.com/gold.stylist/" and gs["fetched_at"]
    assert jn["followers"] == 5200 and "profile page" in jn["parsed_from"]
    for c in res["creators"]:
        assert "engagement_rate" not in c   # never filled in without real post numbers
        assert set(c["fields_found"]) <= set(creative_desk._CREATOR_FIELDS)
    # credits: search 2 + both profile pages 1 each (no bio in either snippet); the first page fails (404 here) and
    # that is noted on the creator, while the follower count from the search snippet stays
    assert res["credits_used"] == 4 and res["pages_used"] == 3
    assert "404" in gs["page_read_error"]
    assert all(FC_KEY not in u for u in http.urls())
    st = creative_desk.get_influencers_state(root)
    assert {c["handle"] for c in st["creators"]} == {"@gold.stylist", "@jewel.notes"}
    assert st["runs"][0]["credits_used"] == 4
    # outreach ideas went to the board, de-duplicated per creator
    assert board and all(b["kind"] == "outreach" and b["agent"] == "influencer_scout" for b in board)
    assert all(b["dedupe_key"].startswith("outreach:instagram:@") for b in board)


def test_discover_nothing_found_says_so(tmp_path, board):
    root = _brand(tmp_path, f"FIRECRAWL_API_KEY={FC_KEY}\n")
    http = FakeHttp(search_items=[{"url": "https://blog.example.com/x", "title": "x", "description": "y"}])
    res = creative_desk.discover_creators(root, niche="gold", http=http)
    assert res["creators"] == [] and res["status"] == "nothing_found" and "Nothing found" in res["message"]
    assert board == []


def test_discover_respects_page_cap(tmp_path, board):
    root = _brand(tmp_path, f"FIRECRAWL_API_KEY={FC_KEY}\n")
    items = [{"url": f"https://www.instagram.com/creator{i}/", "title": f"C{i}", "description": ""} for i in range(10)]
    http = FakeHttp(search_items=items)
    res = creative_desk.discover_creators(root, niche="gold", limit=10, http=http, max_pages=3)
    assert res["pages_used"] == 3
    assert sum(1 for c in http.calls if c[1].endswith("/v2/scrape")) == 2


def test_invented_creators_from_old_files_are_not_shown(tmp_path):
    root = _brand(tmp_path)
    d = root / "outputs" / "creative_desk"
    d.mkdir(parents=True)
    (d / "influencers.json").write_text(json.dumps({"creators": [
        {"handle": "@gold.rituals", "followers": 54000, "source": "brand_brain_discovery"},
        {"handle": "@real.one", "source_url": "https://www.instagram.com/real.one/", "fetched_at": "2026-12-10T10:00:00"},
    ], "deals": [{"id": "dl_1", "handle": "@kept"}]}), encoding="utf-8")
    st = creative_desk.get_influencers_state(root)
    assert [c["handle"] for c in st["creators"]] == ["@real.one"]
    assert st["deals"][0]["handle"] == "@kept"   # the CRM is the owner's: unchanged


def test_analyse_one_link_saves_creator_with_page_fields(tmp_path, board):
    root = _brand(tmp_path, f"FIRECRAWL_API_KEY={FC_KEY}\n")
    from core.engine import brand_brain
    brand_brain.ensure_structure(root)
    http = FakeHttp(pages={"https://www.youtube.com/@goldtalk": {
        "title": "Gold Talk - YouTube", "description": "Honest jewellery reviews, quick and real.",
        "markdown": "Gold Talk 52K subscribers 120 videos"}})
    res = creative_desk.analyze_creator_and_script(root, "https://www.youtube.com/@goldtalk", http=http)
    an, cr = res["analysis"], res["creator"]
    assert an["source"] == "firecrawl" and an["platform"] == "youtube" and an["handle"] == "@goldtalk"
    assert cr["subscribers"] == 52000 and cr["source_url"] == "https://www.youtube.com/@goldtalk"
    assert an["credits_used"] == 1 and "Read https://www.youtube.com/@goldtalk" in an["page_note"]
    assert creative_desk.get_influencers_state(root)["creators"][0]["handle"] == "@goldtalk"
    # no scraper: the page is not read and the analysis says so; no creator is saved
    root2 = _brand(tmp_path / "two")
    brand_brain.ensure_structure(root2)
    res2 = creative_desk.analyze_creator_and_script(root2, "https://www.instagram.com/someone/")
    assert res2["creator"] is None and "no scraper is connected" in res2["analysis"]["page_note"]
    assert res2["analysis"]["style_profile"]["hook_speed"] == "Not enough read to judge"
    assert creative_desk.get_influencers_state(root2)["creators"] == []


def test_run_never_under_reports_when_the_balance_lags(tmp_path):
    root = _brand(tmp_path)

    class Lagging(FakeHttp):
        def __call__(self, method, url, headers, body, timeout):
            out = super().__call__(method, url, headers, body, timeout)
            self.remaining = 1000   # the balance endpoint has not caught up with the calls yet
            return out
    http = Lagging(pages={"https://e.com/1": {"markdown": "x"}})
    run = scrapers.Run(root, scrapers.FirecrawlProvider(FC_KEY, http), purpose="test", max_pages=5)
    run.search("q", 5)
    run.scrape("https://e.com/1")
    rec = run.finish()
    assert rec["credits_used"] == 3 and "reported per call" in rec["credits_basis"]


def test_discovery_query_uses_the_brand_market(tmp_path, board):
    root = _brand(tmp_path, f"FIRECRAWL_API_KEY={FC_KEY}\n")
    (root / "brand_brain.json").write_text(json.dumps({"identity": {"currency": "INR"}}), encoding="utf-8")
    http = FakeHttp()
    res = creative_desk.discover_creators(root, niche="gold rings", http=http)
    assert res["query"] == "site:instagram.com gold rings India creator"
    res2 = creative_desk.discover_creators(root, niche="gold rings", http=FakeHttp(), location="")
    assert res2["query"] == "site:instagram.com gold rings creator"
