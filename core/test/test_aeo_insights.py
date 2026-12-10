"""PRD 24: AEO insights (core/engine/aeo_insights.py): rivals, what the AIs say, changes, outreach tracker, campaigns,
shopping-agent readiness, the weekly rerun and its line in the morning brief.

Offline: a fictional brand, fake askers in place of ChatGPT, Gemini and Claude, and a fake fetcher for the store."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from core.act import mcp_runner
from core.console import desk_routes
from core.engine import aeo_insights, aeo_queries, desk_common
from core.test.test_seo_desk import _seed_example_brand


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)


def _asker(named_on: tuple[str, ...] = ("claude",), extra_site: str = ""):
    def ask(engine: str, query: str) -> dict:
        cites = [{"url": "https://homemag.example/best-tumblers-2026", "title": "Best tumblers 2026"}]
        if engine == "gemini":
            cites.append({"url": "https://www.reddit.com/r/BuyItForLife/comments/x1/best_tumbler/", "title": "thread"})
        if extra_site:
            cites.append({"url": f"https://{extra_site}/guide", "title": "guide"})
        named = engine in named_on
        text = ("1. UrbanSip Glide is trusted and popular.\n2. SteelPeak Ware is cheaper.\n"
                + ("3. Example Craft is known for handmade, well-reviewed tumblers but is expensive.\n" if named else "")
                + "Sources:\n" + "\n".join(c["url"] for c in cites))
        return {"status": "measured", "answer": text, "citations": cites, "model": engine}
    return ask


def _ran(tmp_path, asker=None) -> Path:
    root = _seed_example_brand(tmp_path / "a")
    aeo_queries.plan_value_queries(root, count=10)
    aeo_queries.start_run(root, asker=asker or _asker(), wait=True)
    return root


def test_rivals_rank_you_against_each_brand_by_picked_first_and_named(tmp_path):
    root = _ran(tmp_path)
    st = aeo_insights.insights_state(root)
    r = st["rivals"]
    assert r["answers"] == 30  # 10 neutral questions x 3 AIs; branded questions left out
    names = [b["name"] for b in r["brands"]]
    assert names[0] == "UrbanSip"  # named first in every answer
    me = next(b for b in r["brands"] if b["you"])
    assert me["named"] == 10 and me["first"] == 0 and me["by_engine"]["claude"]["named"] == 10
    assert me["by_engine"]["openai"]["named"] == 0
    assert r["rank"] == len(r["brands"]) or r["rank"] > 1
    # an untracked brand can be added and is then ranked
    aeo_insights.track_rival(root, "Glide Cups")
    assert "Glide Cups" in aeo_insights.insights_state(root)["extra_rivals"]


def test_what_the_ais_say_tags_praise_and_concern(tmp_path):
    root = _ran(tmp_path)
    v = aeo_insights.insights_state(root)["voice"]
    assert v["lines"] and all("Example Craft" in ln["text"] for ln in v["lines"])
    # "known for handmade, well-reviewed ... but is expensive": two praise words, one concern word
    assert v["lines"][0]["tone"] in ("praise", "concern")
    assert aeo_insights._tone("It is expensive and slow to ship.") == "concern"
    assert aeo_insights._tone("A trusted, popular choice.") == "praise"


def test_changes_compare_each_answer_with_the_run_before(tmp_path):
    root = _ran(tmp_path)
    assert aeo_insights.insights_state(root)["changes"]["compared"] == 0
    aeo_queries.start_run(root, asker=_asker(named_on=("openai",), extra_site="giftguide.example"), wait=True)
    ch = aeo_insights.insights_state(root)["changes"]
    assert ch["compared"] == 30
    assert len(ch["won"]) == 10 and {w["engine"] for w in ch["won"]} == {"openai"}
    assert len(ch["lost"]) == 10 and {w["engine"] for w in ch["lost"]} == {"claude"}
    assert any(s["site"] == "giftguide.example" for s in ch["sites_added"])
    assert "won 10" in ch["summary"]


def test_outreach_tracker_drafts_a_pitch_and_checks_it_on_the_next_run(tmp_path):
    root = _ran(tmp_path)
    res = aeo_insights.pitch_site(root, "homemag.example")
    assert res["outreach"]["subject"] and res["outreach"]["body"] and res["pitch"]["status"] == "drafted"
    assert "Questions this site shapes" in res["outreach"]["notes"]
    up = aeo_insights.update_pitch(root, "homemag.example", status="sent", contact="Editor", subject="New subject")
    assert up["pitch"]["status"] == "sent" and up["pitch"]["baseline"]["answers"] == 30
    assert up["outreach"]["status"] == "contacted" and up["outreach"]["subject"] == "New subject"
    with pytest.raises(ValueError):
        aeo_insights.update_pitch(root, "homemag.example", status="posted")
    with pytest.raises(ValueError):
        aeo_insights.update_pitch(root, "never-pitched.example", status="sent")
    # every AI names the brand on the next run: the pitch row shows the move
    aeo_queries.start_run(root, asker=_asker(named_on=("openai", "gemini", "claude")), wait=True)
    row = next(p for p in aeo_insights.insights_state(root)["pitches"] if p["site"] == "homemag.example")
    assert row["moved"] == 20 and row["now"] == {"answers": 30, "named": 30}
    # a pitched site no longer shows as a next move
    assert not any(m.get("go", {}).get("site") == "homemag.example" for m in aeo_insights.insights_state(root)["moves"])


def test_campaign_compares_its_questions_before_and_after_the_start(tmp_path):
    root = _ran(tmp_path)
    ids = [p["id"] for p in desk_common.read_json(root / "outputs" / "seo_desk" / "geo.json", {})["prompts"] if p.get("kind") != "branded"][:3]
    with pytest.raises(ValueError):
        aeo_insights.save_campaign(root, name="", query_ids=ids)
    with pytest.raises(ValueError):
        aeo_insights.save_campaign(root, name="Gift pages", query_ids=[])
    c = aeo_insights.save_campaign(root, name="Gift pages", query_ids=ids)["campaign"]
    aeo_queries.start_run(root, asker=_asker(named_on=("openai", "gemini", "claude")), wait=True)
    st = next(x for x in aeo_insights.insights_state(root)["campaigns"] if x["id"] == c["id"])["stats"]
    assert st["in"]["before"]["pct"] == 33 and st["in"]["after"]["pct"] == 100
    assert st["out"]["after"]["answers"] == 21
    aeo_insights.save_campaign(root, campaign_id=c["id"], delete=True)
    assert aeo_insights.insights_state(root)["campaigns"] == []


def _fake_store(pages: dict):
    def fetch(url, method="GET"):
        hit = pages.get(url)
        if hit is None:
            return {"status": 404, "headers": {}, "body": b""}
        return {"status": 200, "headers": {}, "body": hit.encode("utf-8")}
    return fetch


def test_shopping_agent_check_grades_product_facts_and_gives_the_fix(tmp_path):
    root = _seed_example_brand(tmp_path / "a")
    base = "https://example-brand.example"
    prod = {"@context": "https://schema.org", "@type": "Product", "name": "Tumbler", "image": "x.jpg", "sku": "T1",
            "brand": {"@type": "Brand", "name": "Example Craft"},
            "offers": {"@type": "Offer", "price": "1499", "priceCurrency": "INR", "availability": "https://schema.org/InStock"}}
    page = f'<html><script src="https://cdn.shopify.com/x.js"></script><script type="application/ld+json">{json.dumps(prod)}</script></html>'
    pages = {
        base + "/": "<html>home</html>",
        base + "/sitemap.xml": f"<sitemapindex><sitemap><loc>{base}/sitemap_products_1.xml</loc></sitemap></sitemapindex>",
        base + "/sitemap_products_1.xml": "<urlset>" + "".join(f"<url><loc>{base}/products/t{i}</loc></url>" for i in range(8)) + "</urlset>",
        **{f"{base}/products/t{i}": page for i in range(8)},
    }
    res = aeo_insights.agent_ready_check(root, fetcher=_fake_store(pages))
    f = {x["id"]: x["status"] for x in res["fields"]}
    assert f["product"] == f["price"] == f["availability"] == f["id"] == f["brand"] == "pass"
    assert f["returns"] == f["shipping"] == f["reviews"] == "fail"
    assert res["platform"] == "shopify" and len(res["pages"]) == 5 and 0 < res["score"] < 100
    fx = {x["id"]: x for x in res["fix"]}
    assert "hasMerchantReturnPolicy" in fx["product_jsonld"]["code"] and "{{ product" in fx["product_jsonld"]["code"]
    assert "llms_txt" in fx
    assert aeo_insights.insights_state(root)["agent_ready"]["score"] == res["score"]
    # A store whose pages build their facts in the browser: nothing in the HTML, a generic fix.
    js_page = '<html><script id="__NEXT_DATA__">{}</script><script src="/_next/app.js"></script></html>'
    pages2 = {**pages, **{f"{base}/products/t{i}": js_page for i in range(8)}}
    res2 = aeo_insights.agent_ready_check(root, fetcher=_fake_store(pages2))
    assert res2["platform"] == "nextjs" and res2["js_only"] == 5 and res2["score"] == 0
    assert "{{" not in res2["fix"][0]["code"] and "server" in res2["fix"][0]["where"]
    with pytest.raises(ValueError, match="product pages"):
        aeo_insights.agent_ready_check(root, fetcher=_fake_store({base + "/": "<html></html>"}))


def test_weekly_rerun_runs_once_on_its_day_skips_a_spent_ai_and_feeds_the_brief(tmp_path):
    root = _ran(tmp_path)
    monday = datetime(2026, 12, 14, 9, 0)
    assert not aeo_insights.weekly_due(root, monday)  # off by default
    aeo_insights.set_weekly(root, on=True, weekday="mon")
    assert not aeo_insights.weekly_due(root, datetime(2026, 12, 15, 9, 0))  # Tuesday
    assert not aeo_insights.weekly_due(root, datetime(2026, 12, 14, 5, 0))  # before 6 a.m.
    assert aeo_insights.weekly_due(root, monday)
    # Gemini failed every answer last time (a spent key): the weekly run leaves it out.
    job = aeo_queries.job_status(root)
    job["by_engine"]["gemini"]["errors"] = job["by_engine"]["gemini"]["total"]
    desk_common.write_json(aeo_queries._job_path(root), job)
    r = aeo_insights.run_weekly_if_due(root, monday, asker=_asker(named_on=("openai",)))
    assert r["ran"] and set(r["job"]["engines"]) == {"openai", "claude"}
    assert not aeo_insights.run_weekly_if_due(root, monday, asker=_asker())["ran"]  # once a day
    q = desk_common.read_json(root / "outputs" / "aeo" / "owner_queue.json", {})
    assert q["agent"] == "AEO board" and q["items"] and "won" in q["items"][0]["why"]
    events = aeo_insights.insights_state(root)["events"]
    assert any(e["kind"] == "weekly" for e in events) and any(e["kind"] == "run" for e in events)


def test_routes_are_registered(tmp_path):
    desk_routes.load()
    root = _ran(tmp_path)
    st = desk_routes.handle_get(root, "desk/seo/aeo/insights", {}, {"by": "owner"})
    assert st["ok"] and st["rivals"]["answers"] == 30 and st["weekly"]["on"] is False
    assert desk_routes.handle_post(root, "desk/seo/aeo/weekly", {"on": True, "weekday": "fri"}, {"by": "owner"})["weekly"]["weekday"] == "fri"
    assert desk_routes.handle_post(root, "desk/seo/aeo/pitch", {"site": "homemag.example"}, {"by": "owner"})["ok"]
    assert desk_routes.handle_post(root, "desk/seo/aeo/pitch/update", {"site": "homemag.example", "status": "won"}, {"by": "owner"})["pitch"]["status"] == "won"
    assert desk_routes.handle_post(root, "desk/seo/aeo/rival", {"name": "Glide Cups"}, {"by": "owner"})["extra_rivals"] == ["Glide Cups"]
