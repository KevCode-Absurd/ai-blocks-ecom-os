"""Offline tests for the Site Mirror & 3-Stage CRO Evolution Ladder (PRD-07 section 3.3, ticket T8.5).

Every fetch goes through a fake fetcher, so no test touches the network.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

import pytest

from core.console import desk_routes
from core.engine import landing_desk
from core.test.test_landing_desk import _collect_em_dashes, _seed_example_brand

STORE = "https://demo-store.example.com/"

HOME_HTML = """<!doctype html><html><head><title>Demo Store | Home</title>
<meta name="description" content="Demo store home">
<style>
:root{--color-accent:#E4572E;--color-bg:#FFFDF9;--color-text:#1A1A1A;
--font-heading:'Playfair Display',serif;--font-body:Inter,sans-serif}
.btn{border-radius:6px;background:#E4572E}
</style>
<script>window.stolen = document.cookie;</script>
<script src="https://cdn.tracker.example/t.js"></script>
</head>
<body>
<div class="announcement-bar">Free shipping over Rs 999 today only</div>
<header><nav><a href="/collections/all">Shop all</a><a href="/pages/about">About us</a></nav></header>
<main>
<section class="hero"><h1>Old Hero Headline</h1><p>Our old subheading text</p>
<a class="btn" href="/products/tumbler" onclick="steal()">Shop now</a></section>
<section class="featured-products"><a href="/products/a"><img src="a.jpg"></a>
<a href="/products/b"><img src="b.jpg"></a></section>
<section class="reviews"><h2>Reviews</h2><p>Loved it, five stars</p></section>
</main>
<footer><a href="/policies/refund-policy">Refund policy</a>
<a href="https://other-site.example.org/products/x">Partner</a></footer>
<img src=x onerror="alert(1)">
<a href="javascript:alert(2)">bad link</a>
<iframe src="https://evil.example.net/frame"></iframe>
<meta http-equiv="refresh" content="0;url=https://evil.example.net">
</body></html>"""

PDP_HTML = """<html><head><title>Tumbler PDP</title></head><body>
<section class="product-form"><h1>Tumbler</h1><span class="price">Rs 1,490</span>
<form action="/cart/add"><button name="add">Add to cart</button></form></section>
<script>alert('pdp')</script></body></html>"""


def _make_fetcher(calls: list[str]):
    def fetcher(url, **kwargs):
        calls.append(url)
        if url.rstrip("/") == STORE.rstrip("/"):
            return (200, HOME_HTML, "text/html; charset=utf-8")
        if "/products/" in url or "/collections/" in url or "/pages/" in url or "/policies/" in url:
            return (200, PDP_HTML, "text/html")
        return (404, "", "text/plain")
    return fetcher


@pytest.fixture()
def brand(tmp_path):
    return _seed_example_brand(tmp_path / "example-brand")


@pytest.fixture()
def snap(brand):
    calls: list[str] = []
    res = landing_desk.crawl_site_snapshot(brand, STORE, max_pages=5, fetcher=_make_fetcher(calls))
    res["_calls"] = calls
    return res


def _snap_dir(root: Path, sid: str) -> Path:
    return root / "outputs" / "landing_desk" / "site_snapshots" / sid


# ------------------------------------------------------------------ Crawl

def test_crawl_writes_snapshot_tokens_and_anatomy_offline(brand, snap):
    sid = snap["snapshot_id"]
    sdir = _snap_dir(brand, sid)
    assert sdir.is_dir()
    manifest = json.loads((sdir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["snapshot_id"] == sid
    assert manifest["domain"] == "demo-store.example.com"

    # Homepage first, then same-origin pages only; the off-site partner link is never fetched
    assert manifest["page_keys"][0] == "homepage"
    assert 2 <= manifest["pages_count"] <= 5
    assert all("other-site.example.org" not in u for u in snap["_calls"])
    assert all(u.startswith("https://demo-store.example.com/") for u in snap["_calls"])

    # Design tokens come from the live CSS
    tok = manifest["design_tokens"]
    assert tok["accent_colors"][0] == "#E4572E"
    assert tok["backgrounds"][0] == "#FFFDF9"
    assert tok["text_colors"][0] == "#1A1A1A"
    assert "Playfair Display" in tok["heading_font"]
    assert tok["button_radius"] == "6px"
    assert any(l["label"] == "Shop all" for l in tok["header_links"])

    # Section anatomy, in page order, with selector hints the preview can target
    home = manifest["pages"][0]
    kinds = [b["block_type"] for b in home["anatomy"]]
    assert kinds[0] == "announcement"
    assert "hero" in kinds and "reviews" in kinds and "footer" in kinds
    hero = next(b for b in home["anatomy"] if b["block_type"] == "hero")
    assert hero["heading"] == "Old Hero Headline"
    assert hero["dom_selector_hint"].startswith('[data-aib-sec="sec_')
    assert "start_offset" not in hero  # internal offsets never persisted

    # Each captured page is stored sanitized: markers in, scripts and handlers out
    for page in manifest["pages"]:
        raw = (sdir / page["html_file"]).read_text(encoding="utf-8")
        low = raw.lower()
        assert "<script" not in low
        assert "onerror" not in low and "onclick" not in low
        assert "javascript:" not in low
        assert "<iframe" not in low
        assert 'http-equiv="refresh"' not in low
        assert "content-security-policy" in low and "script-src 'none'" in low
        assert '<base href="https://demo-store.example.com/">' in raw
    home_raw = (sdir / home["html_file"]).read_text(encoding="utf-8")
    assert f'data-aib-sec="{hero["id"]}"' in home_raw

    # Brand grounding can find the latest snapshot summary
    latest = json.loads((brand / "outputs" / "landing_desk" / "site_snapshots" / "latest.json").read_text(encoding="utf-8"))
    assert latest["snapshot_id"] == sid
    assert "Old Hero Headline" in latest["headlines"]

    listed = landing_desk.list_site_snapshots(brand)
    assert [s["snapshot_id"] for s in listed] == [sid]


def test_crawl_rejects_private_hosts_and_failed_home(brand):
    with pytest.raises(ValueError):
        landing_desk.crawl_site_snapshot(brand, "http://127.0.0.1/", fetcher=lambda u: (200, HOME_HTML, "text/html"))
    with pytest.raises(ValueError):
        landing_desk.crawl_site_snapshot(brand, "http://localhost:8767/", fetcher=lambda u: (200, HOME_HTML, "text/html"))
    with pytest.raises(ValueError):
        landing_desk.crawl_site_snapshot(brand, STORE, fetcher=lambda u: (500, "", "text/plain"))


# ------------------------------------------------------------------ Ladder

def test_ladder_stage_sizes_gating_and_plain_grounded_copy(brand, snap):
    sid = snap["snapshot_id"]
    lad = landing_desk.build_cro_evolution_ladder(brand, sid, "homepage")
    s1, s2, s3 = lad["stage_1_quick_wins"], lad["stage_2_section_additions"], lad["stage_3_structural_tests"]
    assert 1 <= len(s1) <= 5
    assert 2 <= len(s2) <= 3
    assert len(s3) == 2
    assert all(t["stage"] == 1 for t in s1)
    assert all(t["stage"] == 2 for t in s2)
    assert all(t["stage"] == 3 and t["gated_after_stages"] == [1, 2] for t in s3)
    assert len(lad["tweaks"]) == len(s1) + len(s2) + len(s3)
    assert len({t["id"] for t in lad["tweaks"]}) == len(lad["tweaks"])

    # Saved next to the snapshot, and readable without rebuilding
    assert (_snap_dir(brand, sid) / "evolution_homepage.json").is_file()
    assert landing_desk.load_cro_evolution_ladder(brand, sid, "homepage")["snapshot_id"] == sid

    # The hero promise is never the site's own words fed back (announcement bar, old H1)
    hero_tw = next(t for t in s1 if t["id"] == "s1_hero_promise")
    assert hero_tw["new_copy"]
    assert "Free shipping over Rs 999" not in hero_tw["new_copy"]
    assert "Old Hero Headline" not in hero_tw["new_copy"]
    assert "Example Insulated Tumbler" in hero_tw["new_copy"]

    # Targets point at the real captured sections
    hero_blk = next(b for b in lad["anatomy"] if b["block_type"] == "hero")
    assert hero_tw["target_selector"] == hero_blk["dom_selector_hint"]

    # Plain words in what the owner reads: no internal labels, no em dashes
    owner_text = ("stage_label", "title", "current_reality", "proposed_change", "rationale", "expected_metric", "effort")
    blob = json.dumps([[t.get(k) for k in owner_text] for t in lad["tweaks"]])
    for internal in ("CRO Must-Have", "TRACE framework", "CRO Brain Section", "Brand Brain USPs", "ATC button", "AOV"):
        assert internal not in blob
    assert _collect_em_dashes(lad) == []

    # Real verified quotes from the brand files carry quote marks; the fixture has them
    pill = next(t for t in s1 if t["id"] == "s1_social_proof_pill")
    assert "Survived an hour subway bag toss" in pill["new_copy"]


def test_ladder_without_reviews_shows_no_stars_or_fake_quotes(brand, snap):
    av = brand / "brand_brain" / "customer-avatars.md"
    av.write_text("# Customer Avatars: Example Craft\n\n> Last updated: 2026-12-01\n\nNo reviews yet.\n", encoding="utf-8")
    lad = landing_desk.build_cro_evolution_ladder(brand, snap["snapshot_id"], "homepage")
    pill = next(t for t in lad["tweaks"] if t["id"] == "s1_social_proof_pill")
    assert "&#9733;" not in pill["html_patch"]
    assert not pill["new_copy"].startswith('"')
    quotes = next(t for t in lad["tweaks"] if t["id"] == "s2_customer_quote_bar")
    assert "quotes" not in quotes["title"].lower()
    assert "Standard" not in quotes["html_patch"]
    # No reviews on file: a marked gap for the owner, never brand promises dressed up as quote cards
    assert "[Add:" in quotes["html_patch"] and "From Example Craft" not in quotes["html_patch"]
    risk = next(t for t in lad["tweaks"] if t["id"] == "s1_risk_reversal")
    assert "Backed by" not in risk["new_copy"] and "support" not in risk["new_copy"].lower()


def test_ladder_unknown_page_and_missing_snapshot(brand, snap):
    with pytest.raises(ValueError):
        landing_desk.build_cro_evolution_ladder(brand, snap["snapshot_id"], "nope_page")
    with pytest.raises(ValueError):
        landing_desk.build_cro_evolution_ladder(brand, "snap_does_not_exist", "homepage")


# ------------------------------------------------------------------ Before / After preview

def test_preview_before_is_capture_and_after_applies_only_chosen_tweaks(brand, snap):
    sid = snap["snapshot_id"]
    landing_desk.build_cro_evolution_ladder(brand, sid, "homepage")

    before = landing_desk.render_snapshot_preview(brand, sid, "homepage", []).decode("utf-8")
    assert "Old Hero Headline" in before
    assert "aib-cro-patch" not in before
    assert "<script" not in before.lower()
    assert "script-src 'none'" in before

    chosen = ["s1_hero_promise", "s1_risk_reversal", "s2_objection_faq"]
    after = landing_desk.render_snapshot_preview(brand, sid, "homepage", chosen).decode("utf-8")
    low = after.lower()
    assert "<script" not in low and "onerror" not in low and "onclick" not in low
    assert "script-src 'none'" in after
    style = re.search(r'<style id="aib-cro-patch" data-aib-applied="([^"]+)">', after)
    assert style and style.group(1).split(",") == chosen

    # Hero H1 rewritten in place to the grounded line
    assert "Old Hero Headline" not in after
    lad = landing_desk.load_cro_evolution_ladder(brand, sid, "homepage")
    hero_copy = next(t for t in lad["tweaks"] if t["id"] == "s1_hero_promise")["new_copy"]
    assert re.search(r"<h1[^>]*>" + re.escape(hero_copy.replace("&", "&amp;")) + "</h1>", after)
    assert 'data-aib-patch="s1_risk_reversal"' in after
    assert 'data-aib-patch="s2_objection_faq"' in after
    # Tweaks that were not picked stay out
    assert 'data-aib-patch="s1_mobile_sticky_bar"' not in after
    assert 'data-aib-patch="s2_comparison_strip"' not in after
    # The rest of the captured page is untouched
    assert "Loved it, five stars" in after


def test_preview_css_cannot_escape_style_block(brand, snap):
    sid = snap["snapshot_id"]
    mf_path = _snap_dir(brand, sid) / "manifest.json"
    mf = json.loads(mf_path.read_text(encoding="utf-8"))
    mf["design_tokens"]["body_font"] = "Inter</style><script>alert(1)</script>"
    mf["design_tokens"]["button_radius"] = "4px;}</style><img src=x onerror=alert(1)>"
    mf_path.write_text(json.dumps(mf), encoding="utf-8")
    landing_desk.build_cro_evolution_ladder(brand, sid, "homepage")
    after = landing_desk.render_snapshot_preview(
        brand, sid, "homepage", ["s1_cta_contrast", "s2_comparison_strip", "s1_mobile_sticky_bar"]
    ).decode("utf-8")
    style_body = re.search(r'<style id="aib-cro-patch"[^>]*>(.*?)</style>', after, re.S).group(1)
    assert "<" not in style_body
    # The poisoned radius cannot close its rule early either
    assert "}" not in style_body.split("--aib-site-radius:")[1].split(";")[0]
    assert "<script" not in after.lower()
    assert "onerror=alert(1)" not in after.lower()


# ------------------------------------------------------------------ Shopify Liquid export

def _schema_json(liquid: str) -> dict:
    m = re.search(r"\{%\s*schema\s*%\}(.*?)\{%\s*endschema\s*%\}", liquid, re.S)
    assert m, "missing {% schema %} block"
    return json.loads(m.group(1))


def test_liquid_export_has_valid_schema_and_real_copy(brand, snap):
    sid = snap["snapshot_id"]
    landing_desk.build_cro_evolution_ladder(brand, sid, "homepage")
    chosen = ["s1_hero_promise", "s1_risk_reversal", "s1_mobile_sticky_bar", "s2_comparison_strip"]
    data, ctype, fname = landing_desk.export_snapshot_liquid_patch(brand, sid, "homepage", chosen)
    assert ctype == "application/zip"
    assert fname.endswith("-cro-patch.zip")
    zf = zipfile.ZipFile(io.BytesIO(data))
    assert set(zf.namelist()) == {"README.md", "sections/aib-cro-section.liquid", "assets/aib-cro-patch.css", "evolution_plan.json"}

    liquid = zf.read("sections/aib-cro-section.liquid").decode("utf-8")
    assert liquid.count("{% schema %}") == 1 and liquid.count("{% endschema %}") == 1
    schema = _schema_json(liquid)
    assert schema["name"] and len(schema["name"]) <= 25
    assert schema["presets"] and schema["presets"][0]["name"]
    ids = [s["id"] for s in schema["settings"]]
    assert len(ids) == len(set(ids))
    for st in schema["settings"]:
        assert st["type"] in ("text", "textarea", "checkbox", "color")
        if st["type"] in ("text", "textarea"):
            assert str(st["default"]).strip()
        if st["type"] == "color":
            assert re.fullmatch(r"#[0-9A-Fa-f]{6}", st["default"])
    for blk in schema["blocks"]:
        assert blk["type"] and blk["name"]

    # Defaults are the words for the page, never the instruction around them
    lad = landing_desk.load_cro_evolution_ladder(brand, sid, "homepage")
    by_id = {t["id"]: t for t in lad["tweaks"]}
    defaults = {s["id"]: s.get("default") for s in schema["settings"]}
    assert defaults["kicker_text"] == by_id["s1_hero_promise"]["new_copy"]
    assert defaults["risk_reversal"] == by_id["s1_risk_reversal"]["new_copy"]
    assert defaults["enable_sticky"] is True
    assert "Change the main headline" not in liquid and "Add one short line" not in liquid
    # Shopify already gives the wrapper this id; repeating it inside would duplicate it
    assert 'id="shopify-section-' not in liquid
    assert "\u2014" not in liquid

    css = zf.read("assets/aib-cro-patch.css").decode("utf-8")
    assert "--aib-site-accent: #E4572E;" in css
    assert "s1_hero_promise" in css and "s2_comparison_strip" in css
    plan = json.loads(zf.read("evolution_plan.json").decode("utf-8"))
    assert plan["selected_tweak_ids"] == chosen

    # Every per-tweak snippet in the ladder is a valid section too
    for tw in lad["tweaks"]:
        sch = _schema_json(tw["shopify_liquid_snippet"])
        assert sch["name"] and len(sch["name"]) <= 25
        assert 'id="shopify-section-' not in tw["shopify_liquid_snippet"]


def test_liquid_export_rejects_unknown_tweaks(brand, snap):
    landing_desk.build_cro_evolution_ladder(brand, snap["snapshot_id"], "homepage")
    with pytest.raises(ValueError):
        landing_desk.export_snapshot_liquid_patch(brand, snap["snapshot_id"], "homepage", ["not_a_tweak"])


def test_step3_locked_server_side_until_step1_and_step2_picked(brand, snap):
    sid = snap["snapshot_id"]
    lad = landing_desk.build_cro_evolution_ladder(brand, sid, "homepage")
    by_stage = {s: [t["id"] for t in lad["tweaks"] if int(t.get("stage") or 0) == s] for s in (1, 2, 3)}
    assert by_stage[1] and by_stage[2] and by_stage[3]
    s3 = by_stage[3][:1]
    with pytest.raises(ValueError):
        landing_desk.render_snapshot_preview(brand, sid, "homepage", s3)
    with pytest.raises(ValueError):
        landing_desk.export_snapshot_liquid_patch(brand, sid, "homepage", by_stage[1][:1] + s3)
    ok = by_stage[1][:1] + by_stage[2][:1] + s3
    assert landing_desk.render_snapshot_preview(brand, sid, "homepage", ok)
    assert landing_desk.export_snapshot_liquid_patch(brand, sid, "homepage", ok)


# ------------------------------------------------------------------ Path safety

@pytest.mark.parametrize("bad_id", [
    "../outside",
    "..\\outside",
    "..",
    ".",
    "a/b",
    "snap/../../x",
    "C:\\Windows",
    "/etc/passwd",
    "snap_ok\x00",
    "%2e%2e",
    " ../x",
])
def test_snapshot_id_traversal_rejected(brand, snap, bad_id):
    for fn in (
        lambda: landing_desk.build_cro_evolution_ladder(brand, bad_id, "homepage"),
        lambda: landing_desk.render_snapshot_preview(brand, bad_id, "homepage", []),
        lambda: landing_desk.export_snapshot_liquid_patch(brand, bad_id, "homepage", []),
        lambda: landing_desk.load_cro_evolution_ladder(brand, bad_id, "homepage"),
    ):
        with pytest.raises(ValueError):
            fn()


@pytest.mark.parametrize("bad_key", ["../../manifest", "..\\x", "a/b", "home page"])
def test_page_key_traversal_rejected(brand, snap, bad_key):
    sid = snap["snapshot_id"]
    with pytest.raises(ValueError):
        landing_desk.render_snapshot_preview(brand, sid, bad_key, ["s1_hero_promise"])
    with pytest.raises(ValueError):
        landing_desk.export_snapshot_liquid_patch(brand, sid, bad_key, [])
    with pytest.raises(ValueError):
        landing_desk.load_cro_evolution_ladder(brand, sid, bad_key)


def test_manifest_html_file_cannot_point_outside(brand, snap):
    sid = snap["snapshot_id"]
    secret = brand / "secret.html"
    secret.write_text("<html>SECRET</html>", encoding="utf-8")
    mf_path = _snap_dir(brand, sid) / "manifest.json"
    mf = json.loads(mf_path.read_text(encoding="utf-8"))
    mf["pages"][0]["html_file"] = "../../../../secret.html"
    mf_path.write_text(json.dumps(mf), encoding="utf-8")
    with pytest.raises(ValueError):
        landing_desk.render_snapshot_preview(brand, sid, "homepage", [])


# ------------------------------------------------------------------ Routes

def test_cro_evolution_routes_roundtrip(brand, monkeypatch):
    desk_routes.load()
    real_call = landing_desk._call_fetcher
    calls: list[str] = []
    fake = _make_fetcher(calls)
    monkeypatch.setattr(landing_desk, "_call_fetcher", lambda fetcher, url, *a, **k: real_call(fake, url, *a, **k))
    ctx = {"by": "owner"}

    for gp in ("desk/lp/cro/snapshots", "desk/lp/cro/ladder", "desk/lp/cro/snapshot/preview", "desk/lp/cro/snapshot/export"):
        assert gp in desk_routes.GET
        assert getattr(desk_routes.GET[gp], "nocache", False) is True
    for pp in ("desk/lp/cro/snapshot/crawl", "desk/lp/cro/ladder"):
        assert desk_routes.post_role(pp) == "editor"
        assert desk_routes.POST[pp]["write"] is True

    assert desk_routes.handle_get(brand, "desk/lp/cro/snapshots", {}, ctx)["snapshots"] == []

    crawled = desk_routes.handle_post(brand, "desk/lp/cro/snapshot/crawl", {"store_url": STORE, "max_pages": 3}, ctx)
    assert crawled["ok"] is True
    sid = crawled["snapshot"]["snapshot_id"]
    assert crawled["snapshot"]["pages"][0]["page_key"] == "homepage"
    assert "anatomy" not in crawled["snapshot"]["pages"][0]
    assert "snapshot_dir" not in crawled["snapshot"]
    assert calls and all("demo-store.example.com" in u for u in calls)

    listed = desk_routes.handle_get(brand, "desk/lp/cro/snapshots", {}, ctx)["snapshots"]
    assert [s["snapshot_id"] for s in listed] == [sid]

    assert desk_routes.handle_get(brand, "desk/lp/cro/ladder", {"snapshot_id": sid}, ctx)["ladder"] is None
    built = desk_routes.handle_post(brand, "desk/lp/cro/ladder", {"snapshot_id": sid, "page_key": "homepage"}, ctx)
    assert len(built["ladder"]["stage_1_quick_wins"]) <= 5
    got = desk_routes.handle_get(brand, "desk/lp/cro/ladder", {"snapshot_id": sid, "page_key": "homepage"}, ctx)
    assert got["ladder"]["snapshot_id"] == sid

    before = desk_routes.handle_get(brand, "desk/lp/cro/snapshot/preview", {"snapshot_id": sid, "page_key": "homepage"}, ctx)
    assert isinstance(before, tuple) and len(before) == 2 and before[1] == "text/html"
    assert b"Old Hero Headline" in before[0]
    after = desk_routes.handle_get(
        brand, "desk/lp/cro/snapshot/preview",
        {"snapshot_id": sid, "page_key": "homepage", "tweaks": "s1_hero_promise,s1_mobile_sticky_bar"}, ctx)
    assert b"Old Hero Headline" not in after[0]
    assert b'data-aib-patch="s1_mobile_sticky_bar"' in after[0]
    assert b"<script" not in after[0].lower()

    exp = desk_routes.handle_get(
        brand, "desk/lp/cro/snapshot/export",
        {"snapshot_id": sid, "page_key": "homepage", "tweaks": "s1_hero_promise,s2_objection_faq"}, ctx)
    assert isinstance(exp, tuple) and len(exp) == 3 and exp[1] == "application/zip"
    assert "sections/aib-cro-section.liquid" in zipfile.ZipFile(io.BytesIO(exp[0])).namelist()

    with pytest.raises(ValueError):
        desk_routes.handle_get(brand, "desk/lp/cro/snapshot/preview", {"snapshot_id": "../../x"}, ctx)
    with pytest.raises(ValueError):
        desk_routes.handle_get(brand, "desk/lp/cro/snapshot/preview", {}, ctx)
    with pytest.raises(ValueError):
        desk_routes.handle_post(brand, "desk/lp/cro/snapshot/crawl", {"store_url": STORE, "max_pages": "lots"}, ctx)


def test_builder_clone_route_faithful_mirror_mode(brand, monkeypatch):
    desk_routes.load()
    real_call = landing_desk._call_fetcher
    fake = _make_fetcher([])
    monkeypatch.setattr(landing_desk, "_call_fetcher", lambda fetcher, url, *a, **k: real_call(fake, url, *a, **k))
    ctx = {"by": "owner"}

    res = desk_routes.handle_post(brand, "desk/lp/builder/clone", {"source_url": STORE, "mode": "faithful_mirror"}, ctx)
    page = res["page"]
    assert page["clone_mode"] == "faithful_mirror"
    assert page["cloned_tokens"]["accent_colors"][0] == "#E4572E"
    assert page["extracted_anatomy"]

    html_doc = landing_desk.render_page_html(brand, page["id"]).decode("utf-8")
    assert "--primary: #E4572E" in html_doc
    assert "--btn-radius: 6px" in html_doc
    # Structure and look are mirrored; the source site's own words are not
    assert "Old Hero Headline" not in html_doc
    assert "Example Insulated Tumbler" in html_doc
    assert "\u2014" not in html_doc

    std = desk_routes.handle_post(brand, "desk/lp/builder/clone", {"source_url": STORE}, ctx)
    assert std["page"]["clone_mode"] == "standard"
    with pytest.raises(ValueError):
        desk_routes.handle_post(brand, "desk/lp/builder/clone", {"source_url": STORE, "mode": "steal_everything"}, ctx)


def test_comparison_never_invents_competitor_text(brand, snap):
    lad = landing_desk.build_cro_evolution_ladder(brand, snap["snapshot_id"], "homepage")
    cmp_t = next(t for t in lad["tweaks"] if t["id"] == "s2_comparison_strip")
    blob = json.dumps(cmp_t)
    for made_up in ("Unverified baseline", "Limited post-purchase", "Standard generic", "Standard Alternatives"):
        assert made_up not in blob
