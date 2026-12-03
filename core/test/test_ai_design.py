"""AI designs pages and emails; the Brand Brain checks facts, safety and brand basics (core/engine/ai_design.py).
Every brand, product and number below is made up. No network and no model: writers and checkers are injected."""

from __future__ import annotations

import json
from pathlib import Path

from core.engine import ai_design

FACTS = {"brand": "Kettle Co", "products": [{"name": "Field Kettle", "price": "Rs 1,499",
                                             "url": "https://kettle.example/products/field"}],
         "reviews": [{"index": 0, "quote": "Boils fast on a camp stove.", "author": "A. R."}]}
IMG = [{"url": "https://cdn.kettle.example/field.jpg", "what": "Field Kettle on a stove"},
       {"url": "https://cdn.kettle.example/logo.png", "what": "logo"}]
LINKS = ["https://kettle.example", "https://kettle.example/products/field"]
STYLE = {"guide": "", "theme": {}, "colours": {"primary": "#1E4B49"}, "fonts": ["Inter"],
         "logo_url": "https://cdn.kettle.example/logo.png"}
SCHEMA = '{"title": "...", "html": "...", "css": "...", "fonts": ["..."]}'

DESIGN = {
    "title": "Field Kettle",
    "fonts": ["https://fonts.googleapis.com/css2?family=Inter", "https://evil.example/x.css"],
    "css": ".split{display:grid;grid-template-columns:2fr 1fr;color:#1e4b49;font-family:Inter}"
           "@media(min-width:800px){.split{gap:40px}} .x{background:url(https://evil.example/t.png)}",
    "html": ('<section data-section="hero" class="split"><img src="https://cdn.kettle.example/logo.png" alt="Kettle Co">'
             '<h1>Tea on the trail</h1><p>The Field Kettle costs Rs 1,499.</p>'
             '<p>Over 50,000 hikers own one.</p>'
             '<a href="https://kettle.example/products/field" onclick="steal()">Buy</a>'
             '<a href="https://other.example/">Elsewhere</a>'
             '<img src="https://evil.example/pixel.gif" alt="">'
             '<script>alert(1)</script><iframe src="https://evil.example"></iframe></section>'
             '<section data-section="proof"><blockquote>Boils fast on a camp stove.</blockquote></section>'),
}


def _writer(*replies):
    calls = []

    def w(system, prompt):
        calls.append(prompt)
        return json.dumps(replies[min(len(calls) - 1, len(replies) - 1)])
    w.calls = calls
    return w


def _clean_checker(system, prompt):
    return '{"issues": []}'


def test_design_is_used_as_given_and_unsafe_parts_are_stripped(tmp_path):
    w = _writer(DESIGN, DESIGN)
    r = ai_design.design_checked(tmp_path, medium="web", job="landing page", brief="sell the kettle", facts=FACTS,
                                 style=STYLE, images=IMG, links=LINKS, schema=SCHEMA, writer=w, checker=_clean_checker)
    assert r["ok"] and r["sections"] == ["hero", "proof"]
    h = r["html"]
    assert 'class="split"' in h and "grid-template-columns:2fr 1fr" in r["css"]      # the AI's own layout
    assert "<script" not in h and "<iframe" not in h and "onclick" not in h
    assert "evil.example" not in h and "evil.example" not in r["css"]
    assert r["fonts"] == ["https://fonts.googleapis.com/css2?family=Inter"]
    assert 'href="#"' in h and "Elsewhere" in h                                       # foreign link neutralised
    assert "Rs 1,499" in h and "Boils fast on a camp stove." in h
    # the invented number survived the repair (same reply twice), so its line is taken out with a note
    assert "50,000" not in h and any("50,000" in n for n in r["notes"])
    assert len(w.calls) == 2 and r["removed"]
    assert r["design_warnings"] == []


def test_prompt_carries_guide_existing_page_images_and_links(tmp_path):
    w = _writer(DESIGN)
    style = dict(STYLE, guide="Never white text on peach.")
    ai_design.design_checked(tmp_path, medium="web", job="landing page", brief="sell", facts=FACTS, style=style,
                             existing="Most used colours: #1E4B49 (12)", images=IMG, links=LINKS, schema=SCHEMA,
                             writer=w, checker=_clean_checker, model_review=False)
    p = w.calls[0]
    for bit in ("Never white text on peach.", "Most used colours: #1E4B49", "cdn.kettle.example/field.jpg",
                "kettle.example/products/field", "full creative control" if False else "SCHEMA"):
        assert bit in p


def test_brand_basics_go_to_repair_then_stay_as_warnings(tmp_path):
    bare = {"title": "t", "html": "<section data-section='a'><h2>Tea</h2></section>", "css": ".a{color:#000}"}
    r = ai_design.design_checked(tmp_path, medium="web", job="page", brief="b", facts=FACTS, style=STYLE, images=IMG,
                                 links=LINKS, schema=SCHEMA, writer=_writer(bare, bare), checker=_clean_checker,
                                 model_review=False)
    joined = " ".join(r["design_warnings"])
    for bit in ("logo", "brand colours", "brand fonts", "@media", "h1"):
        assert bit in joined
    assert "Tea" in r["html"]                       # design points never delete content


def test_design_guide_check_flags_go_back_to_the_designer(tmp_path):
    seen = []

    def checker(system, prompt):
        seen.append(system)
        if "design guide" in system.lower():
            return '{"issues": [{"rule": "Never white text on peach", "where": ".cta", "why": "white on #F2A07B"}]}'
        return '{"issues": []}'
    w = _writer(DESIGN, DESIGN)
    r = ai_design.design_checked(tmp_path, medium="web", job="page", brief="b", facts=FACTS,
                                 style=dict(STYLE, guide="Never white text on peach."), images=IMG, links=LINKS,
                                 schema=SCHEMA, writer=w, checker=checker)
    assert "Never white text on peach" in w.calls[1]
    assert "design_check" in r["checked_by"]


def test_email_gets_the_fixed_footer_and_preview_and_email_rules(tmp_path):
    doc = ('<!DOCTYPE html><html><head><title>Hi</title></head><body><table role="presentation"><tr><td>'
           '<div style="display:flex"><img src="https://cdn.kettle.example/field.jpg"></div>'
           '<a href="{{ organization.url }}">Shop</a></td></tr></table></body></html>')
    d = {"subject": "Tea on the trail", "preview_text": "A kettle for camp", "html": doc}
    r = ai_design.design_checked(tmp_path, medium="email", job="email", brief="b", facts=FACTS, style=STYLE,
                                 images=IMG, links=LINKS, schema=SCHEMA, writer=_writer(d, d), checker=_clean_checker,
                                 model_review=False)
    assert '{{ organization.url }}' in r["html"]                       # merge-tag links are fine in email
    joined = " ".join(r["design_warnings"])
    assert "flex" in joined and "alt text" in joined
    out = ai_design.finish_email(r["html"], footer_html="<p>{% unsubscribe %} Address</p>",
                                 preview_text="A kettle for camp")
    assert out.count("{% unsubscribe %}") == 1 and out.index("A kettle for camp") < out.index("Shop")
    assert out.lstrip().lower().startswith("<!doctype")


def test_no_model_returns_not_ok(tmp_path):
    r = ai_design.design_checked(tmp_path, medium="web", job="p", brief="b", facts=FACTS, style=STYLE, images=IMG,
                                 links=LINKS, schema=SCHEMA)
    assert r["ok"] is False and r["error"]


def test_brand_style_and_digests(tmp_path):
    bb = tmp_path / "brand_brain"
    bb.mkdir()
    (bb / "07_design.md").write_text("| CTA | Deep Teal | #1E4B49 |\n- Headlines: Inter Display SemiBold / Bold\n",
                                     encoding="utf-8")
    (tmp_path / "brand_theme.json").write_text(json.dumps({"ink": "#1e4b49", "heading_font": "Georgia"}),
                                               encoding="utf-8")
    st = ai_design.brand_style(tmp_path, palette={"primary": "#F2A07B"}, fonts={"body": "Inter, sans-serif"})
    assert "#1E4B49" in st["colours"].values() and "#F2A07B" in st["colours"].values()
    assert "Inter" in st["fonts"] and "Georgia" in st["fonts"]
    page = ('<html><head><style>:root{--color-primary:#123456}body{font-family:"Lora",serif;color:#123456}</style>'
            '</head><body><header class="top"><h1>Rival words here</h1></header><script>x()</script></body></html>')
    with_text = ai_design.page_digest(page, "https://rival.example")
    no_text = ai_design.page_digest(page, "https://rival.example", keep_text=False)
    assert "#123456" in with_text and "Lora" in with_text and "Rival words here" in with_text and "x()" not in with_text
    assert "Rival words" not in no_text and "[3 words]" in no_text and 'class="top"' in no_text
    # with AI off and no snapshot, nothing is fetched
    assert ai_design.existing_page(tmp_path, "https://kettle.example")["digest"] == ""
    snap = tmp_path / "outputs" / "landing_desk" / "site_snapshots" / "snap_1"
    snap.mkdir(parents=True)
    (snap / "raw_homepage.html").write_text(page, encoding="utf-8")
    ex = ai_design.existing_page(tmp_path, "https://kettle.example")
    assert "Lora" in ex["digest"] and ex["source"].startswith("site snapshot")


def test_web_document_wraps_body_css_and_fonts():
    doc = ai_design.web_document("T", "<section>x</section>", ".a{}", ["https://fonts.googleapis.com/css2?family=Inter"])
    assert doc.startswith("<!DOCTYPE html>") and "viewport" in doc and "family=Inter" in doc and "<section>x" in doc


ROOT = Path(__file__).resolve().parents[2]


def test_no_em_dash_in_the_design_module():
    assert chr(0x2014) not in (ROOT / "core" / "engine" / "ai_design.py").read_text(encoding="utf-8")


def test_a_flag_follows_its_words_when_line_numbers_shift(tmp_path):
    first = {"title": "t", "css": "@media(min-width:1px){} .a{color:#1e4b49;font-family:Inter}",
             "html": '<img src="https://cdn.kettle.example/logo.png" alt="Kettle Co"><h1>Tea</h1>'
                     "<p>It weighs 300 grams.</p><p>Ships the same week.</p>"}
    second = dict(first, html='<img src="https://cdn.kettle.example/logo.png" alt="Kettle Co"><h1>Tea</h1>'
                              "<p>Made for camp stoves.</p><p>It weighs 300 grams.</p><p>Ships the same week.</p>")
    facts = dict(FACTS, weight="300 grams")

    def checker(system, prompt):
        if "design guide" in system.lower():
            return '{"issues": []}'
        # names the wrong line on purpose; the quote is what counts
        return '{"issues": [{"field": "page.t2", "kind": "claim", "quote": "Ships the same week", "why": "no shipping facts"}]}'
    r = ai_design.design_checked(tmp_path, medium="web", job="p", brief="b", facts=facts, style=STYLE, images=IMG,
                                 links=LINKS, schema=SCHEMA, writer=_writer(first, second), checker=checker)
    assert "300 grams" in r["html"] and "Made for camp stoves." in r["html"]
    assert "Ships the same week" not in r["html"]
    assert len(r["notes"]) == 1 and "Ships the same week" in r["notes"][0]


def test_image_allowlist_keeps_the_query_and_guidelines_give_design_only(tmp_path):
    ok = "/api/desk/brandbrain/asset?path=ring.png"
    s = ai_design.sanitize(f'<img src="{ok}" alt="a"><img src="/api/desk/brandbrain/asset?path=secret.png" alt="b">',
                           images=[{"url": ok}], links=[])
    assert "ring.png" in s["html"] and "secret.png" not in s["html"]
    bb = tmp_path / "brand_brain"
    bb.mkdir()
    (bb / "brand-guidelines.md").write_text(
        "# Brand\n## Tagline\nShine every day, always.\n## Colours\n- Teal #1E4B49\n## Voice and tone\nWarm, never pushy.\n"
        "## Typography\n- Headings: Lora\n## Elevator pitch\nWe are the best jeweller.\n", encoding="utf-8")
    st = ai_design.brand_style(tmp_path)
    assert "#1E4B49" in st["guide"] and "Lora" in st["guide"]
    for copy_line in ("Shine every day", "Warm, never pushy", "best jeweller"):
        assert copy_line not in st["guide"]


def test_design_guide_check_can_use_its_own_checker(tmp_path):
    seen = {"copy": 0, "design": 0}

    def copy_checker(system, prompt):
        seen["copy"] += 1
        return '{"issues": []}'

    def design_checker(system, prompt):
        seen["design"] += 1
        return '{"issues": []}'
    ai_design.design_checked(tmp_path, medium="web", job="p", brief="b", facts=FACTS, style=dict(STYLE, guide="Never X."),
                             images=IMG, links=LINKS, schema=SCHEMA, writer=_writer(DESIGN, DESIGN),
                             checker=copy_checker, design_checker=design_checker)
    assert seen == {"copy": 1, "design": 1}


def test_fact_check_and_design_guide_check_run_side_by_side(tmp_path):
    import threading
    both = threading.Barrier(2, timeout=5)      # each check waits for the other: run one after the other, both fail

    def checker(system, prompt):
        both.wait()
        return '{"issues": []}'
    r = ai_design.design_checked(tmp_path, medium="web", job="p", brief="b", facts=FACTS,
                                 style=dict(STYLE, guide="Never white text on peach."), images=IMG, links=LINKS,
                                 schema=SCHEMA, writer=_writer(DESIGN, DESIGN), checker=checker)
    assert r["checked_by"] == ["rules", "brand_check", "design_check"]


def test_repair_can_send_only_edits_and_skips_the_existing_page(tmp_path):
    edit = {"edits": [{"field": "html", "find": "<p>Over 50,000 hikers own one.</p>",
                       "replace": "<p>Made for camp stoves.</p>"},
                      {"field": "html", "find": "words that are not there", "replace": "x"},
                      {"field": "title", "find": "", "replace": "Field Kettle for camp"}]}
    w = _writer(DESIGN, edit)
    r = ai_design.design_checked(tmp_path, medium="web", job="p", brief="b", facts=FACTS, style=STYLE, images=IMG,
                                 links=LINKS, schema=SCHEMA, existing="Most used colours: #ABCDEF (9)", writer=w,
                                 checker=_clean_checker)
    assert "Made for camp stoves." in r["html"] and "50,000" not in r["html"] and r["notes"] == []
    assert r["data"]["title"] == "Field Kettle for camp" and "<script" not in r["html"]
    assert "#ABCDEF" in w.calls[0] and "#ABCDEF" not in w.calls[1] and '"edits"' in w.calls[1]
    # a reply with no usable edit leaves the first design (and its flagged line goes)
    assert ai_design.apply_repair(DESIGN, {"edits": [{"field": "html", "find": "", "replace": ""}]}) is None
    assert ai_design.apply_repair(DESIGN, {"edits": [{"field": "html", "find": "nowhere", "replace": "x"}]}) is None
    assert ai_design.apply_repair(DESIGN, "not json") is None
