"""PRD 24: make pages quotable (core/engine/aeo_geo.py), from the KDD 2024 GEO study: the position-weighted share of
the answer, the page check ranked by question type, and a rewrite that may only use real numbers and quotes.

Offline: a fictional brand, a fake fetcher and a fake writer."""

from __future__ import annotations

import json
import re

import pytest

from core.act import mcp_runner
from core.console import desk_routes
from core.engine import aeo_geo, aeo_insights
from core.test.test_aeo_insights import _fake_store, _ran


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)


def _brands(*names):
    return [{"name": n, "patterns": [re.compile(re.escape(n), re.I)]} for n in names]


def test_answer_share_weights_early_sentences_and_splits_shared_ones():
    text = ("Alpha Cups is the best pick for most commuters this year. "
            "Many people also like the cheaper Beta Ware bottle a lot. "
            "Both Alpha Cups and Beta Ware are sold online with free delivery.")
    s = aeo_geo.answer_share(text, _brands("Alpha Cups", "Beta Ware", "Gamma"))
    assert s["Gamma"] == 0
    assert s["Alpha Cups"] > s["Beta Ware"] > 0          # first sentence counts more than the second
    assert 0 < sum(s.values()) < 1
    flipped = aeo_geo.answer_share("Beta Ware is the best pick for most commuters this year. "
                                   "Many people also like the pricier Alpha Cups tumbler a lot.", _brands("Alpha Cups", "Beta Ware"))
    assert flipped["Beta Ware"] > flipped["Alpha Cups"]


def test_rivals_carry_the_share_of_answer(tmp_path):
    root = _ran(tmp_path)
    brands = aeo_insights.insights_state(root)["rivals"]["brands"]
    lead = brands[0]
    me = next(b for b in brands if b["you"])
    assert lead["answer_share_pct"] > me["answer_share_pct"] > 0


THIN = "<html><body><div id='root'></div><script id='__NEXT_DATA__'>{}</script></body></html>"
RICH = ("<html><head><title>Steel tumbler</title></head><body><nav>Home Shop</nav><main>"
        "<h1>Steel tumbler</h1><p>Keeps coffee hot for 12 hours and cold for 24 hours. Rated 4.7/5 by 1,200 reviews.</p>"
        "<p>Made from 18/8 steel, lab-tested by an independent laboratory, certified by the food safety board.</p>"
        "<p>\"I take it on a two hour commute and my tea is still hot at the office.\" Asha, Pune.</p>"
        "<p>\"The lid never leaked once in my bag over six months of daily use.\" Ravi, Delhi.</p>"
        "<p>Free returns within 30 days. Ships in 2 days across 400 cities.</p>"
        "<a href='https://standards.example/report'>Test report</a></main><footer>2026</footer></body></html>")


def test_page_check_ranks_methods_by_question_type_and_scores(tmp_path):
    root = _ran(tmp_path)
    base = "https://example-brand.example"
    fetch = _fake_store({base + "/thin": THIN, base + "/rich": RICH})
    qs = aeo_insights.seo_desk._load_geo_state(root)["prompts"]
    best = next((p for p in qs if p.get("type") in ("best", "persona", "vs", "alternatives")), qs[0])
    thin = aeo_geo.page_check(root, base + "/thin", best["id"], fetcher=fetch)
    assert thin["js_only"] and thin["thin"] and thin["score"] < 30 and "JavaScript" in thin["note"]
    if best.get("type") in ("best", "persona", "vs", "alternatives"):
        assert thin["methods"][0]["id"] == "statistics" and thin["methods"][0]["lead"]
    rich = aeo_geo.page_check(root, base + "/rich", best["id"], fetcher=fetch)
    st = {m["id"]: m["status"] for m in rich["methods"]}
    assert st["statistics"] == "pass" and st["quotations"] == "pass" and st["sources"] == "pass"
    assert rich["score"] >= 80 and rich["title"] == "Steel tumbler"
    assert "Home Shop" not in rich["excerpt"]  # navigation is not page text
    saved = aeo_insights.insights_state(root)["geo"]["pages"]
    assert {p["url"] for p in saved} == {base + "/thin", base + "/rich"}
    with pytest.raises(ValueError):
        aeo_geo.page_check(root, "not a url", fetcher=fetch)


def test_keyword_stuffing_is_flagged():
    m = aeo_geo.measure("tumbler tumbler best tumbler for tumbler lovers, the tumbler tumbler is a tumbler.", [], "best tumbler", "")
    assert aeo_geo._grade(m)["stuffing"]["status"] == "fail"


def test_rewrite_uses_only_real_quotes_and_flags_invented_ones(tmp_path):
    root = _ran(tmp_path)
    base = "https://example-brand.example"
    fetch = _fake_store({base + "/thin": THIN})
    off = aeo_geo.rewrite(root, base + "/thin", fetcher=fetch)
    assert not off["written"] and off["note"]
    draft = {"answer_first": "Example Craft tumblers keep drinks hot on long commutes.", "sections": [{"heading": "Why", "text": "Handmade. [ADD: hours hot]"}],
             "faq": [], "numbers_used": [], "sources_named": [], "gaps": ["[ADD: hours hot]"],
             "quotes_used": [{"text": "Best tumbler I have ever owned, full stop.", "who": "Made Up", "from": "page"},
                             {"text": "Survived my daily train ride for a year", "who": "Meera, Pune", "from": "owner"}]}
    res = aeo_geo.rewrite(root, base + "/thin", owner_quotes="\"Survived my daily train ride for a year\" - Meera, Pune",
                          fetcher=fetch, writer=lambda *a, **k: json.dumps(draft), checker=lambda *a, **k: json.dumps({"issues": []}))
    assert res["written"] and res["draft"]["gaps"] == ["[ADD: hours hot]"]
    flagged = [i for i in res["open_issues"] if isinstance(i, str) and "Quote not found" in i]
    assert len(flagged) == 1 and "best tumbler" in flagged[0].lower()


def test_geo_routes_are_registered():
    desk_routes.load()
    assert "desk/seo/aeo/geo/check" in desk_routes.POST and "desk/seo/aeo/geo/rewrite" in desk_routes.POST
