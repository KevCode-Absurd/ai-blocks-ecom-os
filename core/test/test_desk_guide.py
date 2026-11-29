"""The reference guide (core/console/guide.py + guide.md): it renders, every anchor is unique and well named, and every
"Learn more" link in the console's screens (/guide#x in ui/**/*.js, and the term anchors in kit.js) lands on a section."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from core.console import desk_routes, guide

UI = Path(guide.__file__).with_name("ui")


def _ui_links() -> dict[str, set[str]]:
    """anchor -> files that link to it"""
    found: dict[str, set[str]] = {}
    for f in UI.rglob("*.js"):
        s = f.read_text(encoding="utf-8")
        ids = set(re.findall(r"/guide#([A-Za-z0-9_-]+)", s))                          # a plain link
        ids |= set(re.findall(r"""\[\[([A-Za-z0-9_-]+)\]\]\s*["'`]""", s))               # a tip text ending in [[x]]
        ids |= set(re.findall(r"""\bmore:\s*["']([A-Za-z0-9_-]+)["']""", s))            # {more: "x"}
        if f.name == "kit.js":
            m = re.search(r"const TERM_GUIDE = \{(.*?)\};", s, re.S)
            assert m, "kit.js lost its TERM_GUIDE map"
            ids |= set(re.findall(r""":\s*"([a-z0-9-]+)\"""", m.group(1)))
        for i in ids:
            found.setdefault(i, set()).add(f.name)
    return found


def test_page_renders_with_contents_search_and_sections():
    html = guide.html_page()
    assert html.startswith("<!doctype html>")
    assert 'id="g-q"' in html and 'class="g-toc"' in html            # search box and contents list
    assert "aib-theme" in html                                          # the console's theme key
    assert "--violet" in html                                           # the console's tokens are inlined
    assert "{{" not in html                                             # the confidence rule was filled in
    for a in guide.anchors():
        assert f'id="{a}"' in html, a
    assert html.count('class="g-link"') == len(guide.anchors()) - 1    # a copy-link icon on every section (not the h1)


def test_registered_as_the_guide_page():
    assert desk_routes.PAGES.get("/guide") is guide.guide_page
    assert guide.guide_page(Path(".")) == guide.html_page()


def test_anchors_unique_and_lowercase_hyphen():
    a = guide.anchors()
    assert len(a) == len(set(a))
    assert len(a) > 100
    bad = [x for x in a if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", x)]
    assert not bad
    with pytest.raises(ValueError):
        guide.render("## One {#x}\n\n### Two {#x}\n")


def test_every_console_link_resolves_to_an_anchor():
    have = set(guide.anchors())
    missing = {a: sorted(fs) for a, fs in _ui_links().items() if a not in have}
    assert not missing, f"guide.md has no section for: {missing}"


def test_links_inside_the_guide_resolve():
    have = set(guide.anchors())
    inner = set(re.findall(r"\]\(#([a-z0-9-]+)\)", guide.GUIDE.read_text(encoding="utf-8")))
    assert inner and inner <= have, inner - have


def test_guide_covers_the_ticket():
    a = set(guide.anchors())
    need = {"goal", "priorities", "floors", "revenue", "store-sales", "revenue-from-ads", "ad-spend", "gross-profit",
            "profit-after-ads", "orders", "roas", "poas", "cpa", "aov", "ctr", "cpm", "frequency", "break-even-roas",
            "attribution", "over-credit", "live-campaigns", "not-delivering", "non-sales-campaigns", "placements",
            "age-gender", "regions-devices", "audiences", "funnel-stage", "structure", "cbo-abo", "budget-pacing",
            "budget-step", "learning-phase", "creatives", "creative-elements", "copy", "sale-vs-non-sale", "confidence",
            "effect-per-week", "levers", "lever-budget", "lever-pause", "lever-restart", "lever-exclude-placement",
            "lever-shift-budget", "lever-test", "lever-decisions", "confirm-sheet", "read-back", "lever-log",
            "your-click", "plan-next", "creative-brief", "client-brief", "experiments", "ledger", "launch",
            "create-paused", "explain-ai", "gemini-key"}
    screens = {"profit", "costs", "inputs", "shipping", "stock", "pacing", "budget", "signals", "lift", "lessons", "rules",
               "agent", "approvals", "actions", "data", "sources", "channels", "models", "traces", "learning", "setup",
               "settings", "people"}
    assert need <= a, need - a
    assert {f"screen-{s}" for s in screens} <= a


def test_markdown_subset():
    g = guide.render("""# Title {#t}

Intro **bold** and `code`.

## Group {#g}

### Item {#i}

A line with [a link](#g), *italic* and <script>alert(1)</script>.

- one
- two **b**

1. first
2. second

| Name | Value |
|---|---|
| ROAS | 2.5 |
""")
    b = g["body"]
    assert g["title"] == "Title" and g["anchors"] == ["t", "g", "i"]
    assert "<strong>bold</strong>" in g["intro"] and "<code>code</code>" in g["intro"]
    assert '<a href="#g">a link</a>' in b and "<em>italic</em>" in b
    assert "<script>" not in b and "&lt;script&gt;" in b
    assert "<ul><li>one</li><li>two <strong>b</strong></li></ul>" in b
    assert "<ol><li>first</li><li>second</li></ol>" in b
    assert "<th>Name</th>" in b and "<td>2.5</td>" in b and "---" not in b
    assert b.count("<section") == b.count("</section>") == 2
    assert g["toc"] == [{"id": "g", "text": "Group", "children": [{"id": "i", "text": "Item"}]}]


def test_unsafe_links_are_dropped():
    assert "href" not in guide.inline("[x](javascript:alert(1))")
    assert 'target="_blank"' in guide.inline("[x](https://example.com)")


def test_confidence_rule_is_filled():
    s = guide.source()
    assert "{{confidence_rule}}" not in s
    assert "Strong" in s and "Likely" in s and "Early" in s
