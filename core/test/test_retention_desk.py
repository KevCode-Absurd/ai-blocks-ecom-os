"""Retention Desk engine tests (PRD-08 sections 2 and 4.2).

Everything runs on a tiny fictional brand in tmp_path. No network: DNS uses a fake resolver and the platforms
connector is replaced by a fake module. Non-ASCII test characters are built with chr() so this file stays ASCII.
"""

from __future__ import annotations

import base64
import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from core.engine import brand_brain
from core.engine import retention_desk as rd

EM = chr(0x2014)
REPO = Path(__file__).resolve().parents[2]
REAL_KNOWLEDGE = REPO / "knowledge" / "retention"
NEEDED = ("flow_blueprints", "copy_frameworks", "email_recipes", "segments", "audit_checklist")
needs_knowledge = pytest.mark.skipif(
    not all((REAL_KNOWLEDGE / f"{n}.json").is_file() for n in NEEDED),
    reason="knowledge/retention/*.json is not built yet")

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
SECRET = "pk_fakesecret_1234567890abcdef"
RUPEE = chr(0x20B9)


# ------------------------------------------------------------------ fixtures

def _seed_brand(root: Path, *, offers: bool = True, reviews: bool = True) -> Path:
    """A fictional brand: Lumen Pantry, India market, three products, one real offer, two real reviews."""
    brand_brain.ensure_structure(root)
    (root / "brand_brain.json").write_text(json.dumps({
        "schema_version": "0.1",
        "identity": {"name": "Lumen Pantry", "store_domain": "lumen-pantry.example", "currency": "INR",
                     "market": "india_prepaid", "category": "food and pantry"},
        "creative": {"banned_claims": ["cures cravings"], "banned_words": ["superfood"]},
    }), encoding="utf-8")
    offer_lines = ("- **Standing offer:** Free shipping on orders over Rs 999.\n"
                   "- **Never allowed:** countdowns and fake scarcity; never discount to answer a price question.\n"
                   if offers else "- Discount codes: none used.\n")
    grounded = ('### Grounded In\n'
                '- "The cold brew is smooth and never bitter, even on day three." (Asha K, verified review)\n'
                '- "Granola that actually stays crunchy in milk." (Ravi M, verified review)\n\n'
                if reviews else "### Grounded In\n- Inferred from the founder brief, not yet grounded.\n\n")
    files = {
        "brand-guidelines.md": (
            "# Brand Guidelines: Lumen Pantry\n\n> Last updated: 2026-12-01\n\n"
            "## Brand Overview\n\n"
            "- **Brand Story**: Lumen Pantry makes small-batch pantry staples from farms we visit ourselves.\n"
            "- **Elevator Pitch**: Small-batch pantry staples with nothing hidden on the label.\n"
            "- **Website**: https://lumen-pantry.example\n"
            "- **Category**: Food and pantry\n"
            "- **Registered address**: 12 Market Road, Pune 411001, India\n\n"
            "## Brand Voice & Tone\n\n- **Personality**: Warm, plain, specific\n\n"
            "### Voice Do's\n- Name the farm and the batch\n\n"
            "### Voice Don'ts\n- Never use em dashes\n- superfood, guilt-free, detox\n\n"
            "## Visual Identity\n\n### Color Palette\n"
            "| Color | Hex | Role |\n|-------|-----|------|\n"
            "| Forest | #2F5D50 | Primary: buttons and CTA |\n"
            "| Clay | #C9733B | Secondary accent, highlights |\n"
            "| Cream | #FAF7F2 | Background |\n"
            "| Ink | #22262A | Body text |\n"
            "| Alert Red | #D0021B | Warnings and errors only |\n\n"
            "### Typography\n- **Headings**: Playfair Display, serif\n- **Body**: Lato, sans-serif\n\n"
            "## Unique Selling Propositions\n\n"
            "1. Every jar lists the farm and the batch date\n"
            "2. No added sugar in the cold brew\n\n"
            "## Brand Guardrails\n\n- **Never say**: cures cravings\n\n"
            "## Key Phrases & Taglines\n\n- \"Know where it grew\"\n"),
        "products-and-positioning.md": (
            "# Products & Positioning: Lumen Pantry\n\n> Last updated: 2026-12-01\n\n"
            "## Pricing Summary\n\n| Metric | Value |\n|--------|-------|\n| Hero product | Lumen Cold Brew Kit |\n\n"
            "## Product Catalog\n\n"
            "### Lumen Cold Brew Kit\n- **Price**: Rs 1,290\n"
            "- **URL**: https://lumen-pantry.example/products/cold-brew-kit\n"
            "- **What it is**: A glass brewer with two bags of single-farm coffee for overnight cold brew.\n"
            "- **Key features**: Glass brewer, steel filter, two coffee bags\n"
            "- **Core benefit**: Smooth cold coffee at home with no bitterness and no added sugar\n"
            "- **Positioning angle**: Lead with taste and the farm story\n\n"
            "### Lumen Spice Tin Set\n- **Price**: Rs 890\n"
            "- **URL**: https://lumen-pantry.example/products/spice-tin-set\n"
            "- **What it is**: Six small tins of whole spices from one cooperative.\n"
            "- **Core benefit**: Solves primary category use case for buyers\n\n"
            "### Lumen Oat Granola Jar\n- **Price**: Rs 450\n"
            "- **URL**: https://lumen-pantry.example/products/oat-granola\n"
            "- **What it is**: Slow-baked oat granola with jaggery and seeds.\n"
            "- **Core benefit**: A crunchy breakfast that keeps you full till lunch\n\n"
            "## Bundles & Offers\n\n" + offer_lines),
        "customer-avatars.md": (
            "# Customer Avatars: Lumen Pantry\n\n> Last updated: 2026-12-01\n\n"
            '## Avatar 1: "The Careful Cook"\n*Reads every label*\n\n' + grounded +
            "### Why They Buy This Product\n- **Primary pain point**: Store coffee tastes burnt and sweet\n\n"
            "### What Almost Stops Them\n| Objection | What overcomes it |\n|-----------|------------------|\n"
            '| "Is cold brew hard to make?" | Add water at night and pour in the morning, the filter does the rest |\n'),
    }
    for fname, content in files.items():
        brand_brain.write_file(root, fname, content, auto_strip_em_dash=True, log_change=False)
    img_dir = root / "brand_brain" / "assets" / "Lumen Cold Brew Kit"
    img_dir.mkdir(parents=True, exist_ok=True)
    (img_dir / "front.png").write_bytes(PNG)
    (root / "logo.png").write_bytes(PNG)
    return root


@pytest.fixture()
def brand(tmp_path: Path) -> Path:
    return _seed_brand(tmp_path / "lumen")


def _desk(root: Path) -> Path:
    return root / "outputs" / "retention_desk"


def _all_output_text(root: Path) -> str:
    out = []
    for p in _desk(root).rglob("*"):
        if p.is_file():
            out.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(out)


def _warehouse(root: Path, *, monthly: list[tuple[str, int, float]] | None = None,
               lines: list[tuple] | None = None) -> None:
    import duckdb
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    if monthly is not None:
        con.execute("CREATE TABLE store_monthly_report (month VARCHAR, orders INTEGER, revenue DOUBLE)")
        con.executemany("INSERT INTO store_monthly_report VALUES (?, ?, ?)", monthly)
    if lines is not None:
        con.execute("CREATE TABLE orders_enriched (order_id VARCHAR, customer_key VARCHAR, order_date DATE, "
                    "product_name VARCHAR, sku VARCHAR, quantity INTEGER, price DOUBLE, net_revenue DOUBLE, "
                    "returned BOOLEAN)")
        con.executemany("INSERT INTO orders_enriched VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", lines)
    con.close()


def _months_back(n: int) -> list[str]:
    d = date.today().replace(day=1)
    out = []
    for _ in range(n):
        d = (d - timedelta(days=1)).replace(day=1)
        out.append(d.strftime("%Y-%m"))
    return out


# ------------------------------------------------------------------ knowledge

def test_missing_knowledge_gives_a_plain_error(brand: Path, tmp_path: Path, monkeypatch):
    empty = tmp_path / "no-knowledge"
    empty.mkdir()
    monkeypatch.setattr(rd, "KNOWLEDGE_DIR", empty)
    with pytest.raises(rd.RetentionKnowledgeMissing, match="flow_blueprints.json is missing"):
        rd.plan_flows(brand)
    state = rd.get_state(brand)   # the overview still loads and says what is missing
    assert "missing" in state["plan_error"] and state["knowledge"]["flow_blueprints"] is False


# ------------------------------------------------------------------ brand kit

@needs_knowledge
def test_brand_kit_reads_real_brand_truth_with_sources(brand: Path):
    kit = rd.get_brand_kit(brand)
    assert kit["name"] == "Lumen Pantry"
    assert kit["store_url"] == "https://lumen-pantry.example"
    assert kit["colors"]["primary"] == "#2F5D50" and kit["colors"]["secondary"] == "#C9733B"
    assert kit["colors"]["background"] == "#FAF7F2" and kit["colors"]["ink"] == "#22262A"
    assert "#D0021B" not in (kit["colors"]["primary"], kit["colors"]["secondary"])   # warnings-only red is skipped
    assert kit["fonts"]["heading"] == "Playfair Display" and "serif" in kit["fonts"]["heading_stack"]
    assert kit["fonts"]["body"] == "Lato" and "sans-serif" in kit["fonts"]["body_stack"]
    assert kit["logo"]["preview_url"] == "/api/brand/logo" and kit["logo"]["format"] == "png"
    titles = {p["title"]: p for p in kit["products"]}
    brew = titles["Lumen Cold Brew Kit"]
    assert brew["price"] == "Rs 1,290" and brew["url"].endswith("/products/cold-brew-kit")
    assert brew["image"] and brew["image"]["local_path"].endswith("front.png")
    assert brew["sources"]["price"].startswith("brand_brain/products-and-positioning.md")
    assert kit["hero_product_id"] == brew["id"]
    assert "Solves primary" not in titles["Lumen Spice Tin Set"]["benefit"]   # placeholder benefit is not used
    assert "Lead with" not in json.dumps(kit["products"])           # writer instructions never become copy
    assert [o["text"] for o in kit["offers"]] == ["Free shipping on orders over Rs 999."]
    assert {q["author"] for q in kit["proof"]} == {"Asha K", "Ravi M"}
    assert kit["address"] == "12 Market Road, Pune 411001, India"
    assert kit["jurisdiction"] == "IN"
    assert "superfood" in [w.lower() for w in kit["banned_words"]]
    for field in ("name", "store_url", "colors", "fonts", "logo", "offers", "proof", "address", "jurisdiction"):
        assert kit["sources"].get(field), field
    assert {o["key"] for o in kit["options"]["frameworks"]} and {o["key"] for o in kit["options"]["recipes"]}


@needs_knowledge
def test_missing_offers_and_reviews_stay_empty(tmp_path: Path):
    root = _seed_brand(tmp_path / "bare", offers=False, reviews=False)
    kit = rd.get_brand_kit(root)
    assert kit["offers"] == [] and kit["proof"] == []
    assert kit["sources"]["offers"] == "" and kit["sources"]["proof"] == ""
    email = rd.generate_email(root, {"purpose": "flow", "flow_key": "welcome", "step": 1})
    types = [m["type"] for m in email["modules"]]
    assert "offer" not in types and "proof" not in types
    assert any("reviews" in n for n in email["notes"])
    assert "verified review" not in email["html"]


# ------------------------------------------------------------------ email generation and HTML rules

@needs_knowledge
def test_generate_email_renders_bulletproof_brand_html(brand: Path):
    plain = rd.generate_email(brand, {"purpose": "flow", "flow_key": "welcome", "step": 1})
    assert "Free shipping on orders over Rs 999." not in plain["html"]                # never auto-picks an offer
    assert any("No offer added" in n for n in plain.get("notes") or [])
    offer_id = rd.get_brand_kit(brand)["offers"][0]["id"]
    email = rd.generate_email(brand, {"purpose": "flow", "flow_key": "welcome", "step": 1, "offer": offer_id})
    base = _desk(brand) / "emails"
    assert (base / f"{email['id']}.json").is_file() and (base / f"{email['id']}.html").is_file()
    types = [m["type"] for m in email["modules"]]
    assert types[0] == "header" and types[-1] == "footer" and "hero" in types
    html = email["html"]
    assert html.startswith("<!DOCTYPE html>")
    assert 'role="presentation"' in html and 'width="600"' in html
    assert 'name="color-scheme" content="light dark"' in html and "prefers-color-scheme:dark" in html
    assert re.search(r'<div style="display:none;[^"]*max-height:0', html)          # hidden preheader
    assert email["preview_text"] in html
    assert "{% unsubscribe %}" in html and "12 Market Road" in html
    assert 'data-cta="primary"' in html and "#2F5D50" in html                        # brand button color
    assert "Playfair Display" in html and "Lato" in html
    assert "Lumen Cold Brew Kit" in html
    for tag in re.findall(r"<img\b[^>]*>", html):
        assert re.search(r'alt="[^"]+"', tag) and re.search(r'width="\d+"', tag)
    assert "never bitter, even on day three" in html                                  # real review, verbatim
    assert "Free shipping on orders over Rs 999." in html                            # offer the owner picked
    assert "{% unsubscribe_url %}" in email["text_version"]
    assert email["lint"]["ok"], email["lint"]["errors"]
    assert email["lint"]["stats"]["bytes"] < rd.EMAIL_MAX_BYTES
    assert email["grounding"]["sources"]["offers"] and email["framework"] and email["recipe"]
    assert EM not in json.dumps(email, ensure_ascii=False)


@needs_knowledge
def test_campaign_email_with_owner_offer_and_product_choice(brand: Path):
    kit = rd.get_brand_kit(brand)
    granola = next(p for p in kit["products"] if "Granola" in p["title"])
    email = rd.generate_email(brand, {"purpose": "campaign", "goal": "Breakfast week", "recipe": "promo_hero",
                                      "art_direction": "bold_color_block", "product_ids": [granola["id"]],
                                      "offer": {"text": "10 percent off granola this week", "code": "CRUNCH10"}})
    offer = next(m for m in email["modules"] if m["type"] == "offer")
    assert offer["source"] == "owner input" and offer["code"] == "CRUNCH10"
    assert email["grounding"]["product_ids"][0] == granola["id"]
    assert "CRUNCH10" in email["html"] and "Rs 450" in email["html"]
    with pytest.raises(ValueError, match="Unknown product id"):
        rd.generate_email(brand, {"purpose": "campaign", "product_ids": ["not-a-product"]})
    with pytest.raises(ValueError, match="Unknown email recipe"):
        rd.generate_email(brand, {"purpose": "campaign", "recipe": "nope"})


@needs_knowledge
def test_preview_modes_and_exports(brand: Path):
    email = rd.generate_email(brand, {"purpose": "campaign"})
    desktop = rd.render_email_preview(brand, email["id"])
    mobile = rd.render_email_preview(brand, email["id"], mode="mobile")
    dark = rd.render_email_preview(brand, email["id"], mode="dark")
    assert desktop == email["html"] and "max-width:390px" in mobile and "#121212" in dark.split("</head>")[0]
    with pytest.raises(ValueError):
        rd.render_email_preview(brand, email["id"], mode="print")
    body, ctype, name = rd.export_email(brand, email["id"], "html")
    assert body.decode("utf-8") == email["html"] and ctype.startswith("text/html") and name.endswith(".html")
    body, ctype, name = rd.export_email(brand, email["id"], "json")
    assert json.loads(body)["id"] == email["id"] and ctype == "application/json"
    assert rd.get_item(brand, email["id"])["id"] == email["id"]
    with pytest.raises(ValueError):
        rd.get_item(brand, "../escape")


@needs_knowledge
def test_revise_email_shapes_from_the_screen(brand: Path):
    email = rd.generate_email(brand, {"purpose": "campaign"})
    n = len(email["modules"])
    e2 = rd.revise_email(brand, email["id"], {"subject": "Fresh batch is in", "preview_text": "x" * 60})
    assert e2["subject"] == "Fresh batch is in" and "Fresh batch is in" in e2["html"]
    hero_i = next(i for i, m in enumerate(e2["modules"]) if m["type"] == "hero")
    e3 = rd.revise_email(brand, email["id"], {"module_index": hero_i, "fields": {"headline": "Brewed overnight"}})
    assert e3["modules"][hero_i]["headline"] == "Brewed overnight" and "Brewed overnight" in e3["html"]
    e4 = rd.revise_email(brand, email["id"], {"move": {"index": hero_i + 1, "direction": "up", "to": hero_i}})
    assert e4["modules"][hero_i]["type"] == e3["modules"][hero_i + 1]["type"]
    e5 = rd.revise_email(brand, email["id"], {"remove": {"index": hero_i}})
    assert len(e5["modules"]) == n - 1
    footer_i = len(e5["modules"]) - 1
    with pytest.raises(ValueError, match="footer"):
        rd.revise_email(brand, email["id"], {"remove": {"index": footer_i}})
    e6 = rd.revise_email(brand, email["id"], {"add": {"type": "faq", "index": 1}})
    assert e6["modules"][1]["type"] == "faq" and e6["modules"][1]["items"][0]["q"] == "Is cold brew hard to make?"
    assert e6["modules"][-1]["type"] == "footer"


# ------------------------------------------------------------------ email checks

def _base_email(**over) -> dict:
    email = {
        "id": "em_t", "kind": "email", "purpose": "campaign", "subject": "Fresh batch of cold brew",
        "preview_text": "Single-farm coffee, brewed overnight, ready when you wake up.",
        "modules": [
            {"type": "header", "brand_name": "Lumen Pantry", "logo_alt": "Lumen Pantry", "link": "https://x.example"},
            {"type": "hero", "headline": "Cold brew, made at home", "subhead": "Add water at night and pour at seven.",
             "image": {"url": "https://cdn.example/brew.jpg", "alt": "Cold brew kit", "format": "jpg"},
             "cta_label": "Shop the kit", "cta_url": "https://x.example/products/kit"},
            {"type": "text", "body": "The beans come from one farm in Coorg. We roast them in small batches and "
                                     "pack them the same week, so the bag you open tastes the way it should."},
            {"type": "footer", "brand_name": "Lumen Pantry", "store_url": "https://x.example",
             "address": "12 Market Road, Pune", "unsubscribe_tag": "{% unsubscribe %}"},
        ],
        "grounding": {"offers": [{"text": "Free shipping on orders over Rs 999."}],
                      "proof": [{"quote": "Smooth and never bitter."}]},
    }
    email.update(over)
    return email


def _rules(res: dict, level: str = "errors") -> set[str]:
    return {x["rule"] for x in res[level]}


def test_lint_email_passes_a_clean_email():
    res = rd.lint_email(_base_email())
    assert res["ok"], res["errors"]
    assert {"bytes", "subject_chars", "preview_chars", "images", "links", "words"} <= set(res["stats"])


def test_lint_email_subject_and_preview_rules():
    assert "subject_length" in _rules(rd.lint_email(_base_email(subject="x" * 95)))
    warn = rd.lint_email(_base_email(subject="A subject line that runs a little past fifty characters"))
    assert warn["ok"] and "subject_length" in _rules(warn, "warnings")
    assert "preview_missing" in _rules(rd.lint_email(_base_email(preview_text="")))
    assert "preview_length" in _rules(rd.lint_email(_base_email(preview_text="Too short")), "warnings")


def test_lint_email_html_link_and_image_rules():
    email = _base_email()
    email["modules"][1]["image"] = {"url": "https://cdn.example/a.jpg", "alt": "", "format": "jpg"}
    html = re.sub(r'\salt="[^"]*"', "", rd._render_html(email))  # noqa: SLF001
    assert "alt_text" in _rules(rd.lint_email({**email, "html": html}))
    email = _base_email()
    email["modules"][1]["cta_url"] = "http://x.example/products/kit"
    assert "link_http" in _rules(rd.lint_email(email))
    email = _base_email()
    email["modules"][1]["image"] = {"url": "https://cdn.example/a.webp", "alt": "Kit", "format": "webp"}
    assert "image_webp" in _rules(rd.lint_email(email), "warnings")
    big = _base_email()
    big["html"] = rd._render_html(big).replace("</body>", "<!--" + "x" * 110_000 + "--></body>")  # noqa: SLF001
    assert "html_size" in _rules(rd.lint_email(big))
    nocta = _base_email()
    nocta["modules"][1]["cta_label"] = ""
    assert "cta_missing" in _rules(rd.lint_email(nocta))


def test_lint_email_blocks_em_dashes_and_untraced_offers_or_reviews():
    email = _base_email(subject=f"Cold brew {EM} made at home")
    assert "em_dash" in _rules(rd.lint_email(email))
    offer = _base_email()
    offer["modules"].insert(2, {"type": "offer", "headline": "50 percent off everything", "source": "brand_brain"})
    assert "offer_source" in _rules(rd.lint_email(offer))
    real = _base_email()
    real["modules"].insert(2, {"type": "offer", "headline": "Free shipping on orders over Rs 999.",
                               "source": "brand_brain/products-and-positioning.md"})
    assert "offer_source" not in _rules(rd.lint_email(real))
    review = _base_email()
    review["modules"].insert(2, {"type": "proof", "items": [{"quote": "Best coffee on earth", "author": "A"}],
                                 "source": "brand_brain/customer-avatars.md"})
    assert "proof_source" in _rules(rd.lint_email(review))
    nofooter = _base_email()
    nofooter["modules"][-1]["unsubscribe_tag"] = "Unsubscribe here"
    assert "unsubscribe" in _rules(rd.lint_email(nofooter))
    noaddr = _base_email()
    noaddr["modules"][-1]["address"] = ""
    assert "address" in _rules(rd.lint_email(noaddr))


def test_lint_email_copy_quality_and_spam_words():
    email = _base_email(subject="Act now, click here")
    assert "spam_words" in _rules(rd.lint_email(email), "warnings")
    slop = _base_email()
    slop["modules"][2]["body"] = "Imagine a morning that changes everything. Discover the game-changer."
    res = rd.lint_email(slop)
    assert any(r.startswith("copy_") for r in _rules(res) | _rules(res, "warnings"))


# ------------------------------------------------------------------ SMS

def test_sms_gsm7_segments():
    assert rd.lint_sms("Lumen Pantry: " + "a" * 146, "global")["stats"]["segments"] == 1     # 160 units
    two = rd.lint_sms("Lumen Pantry: " + "a" * 147, "global")["stats"]
    assert two["segments"] == 2 and two["encoding"] == "GSM-7"
    ext = rd.sms_stats("[" * 80)          # extension characters count twice
    assert ext["units"] == 160 and ext["segments"] == 1
    assert rd.sms_stats("[" * 81)["segments"] == 2


def test_sms_unicode_segments():
    smile = chr(0x1F600)
    one = rd.sms_stats("a" * 68 + smile)   # an emoji is two UTF-16 units
    assert one["encoding"].startswith("Unicode") and one["units"] == 70 and one["segments"] == 1
    assert rd.sms_stats("a" * 69 + smile)["segments"] == 2
    res = rd.lint_sms("Lumen Pantry: hello " + RUPEE + "99 Reply STOP to opt out", "US")
    assert "unicode" in _rules(res, "warnings")


def test_sms_rules_by_market():
    us = rd.lint_sms("Lumen Pantry: fresh batch is in https://x.example/b", "US", brand_name="Lumen Pantry")
    assert "opt_out" in _rules(us)
    ok = rd.lint_sms("Lumen Pantry: fresh batch is in https://x.example/b Reply STOP to opt out", "US",
                     brand_name="Lumen Pantry")
    assert ok["ok"], ok["errors"]
    assert "brand_name" in _rules(rd.lint_sms("Fresh batch is in. Reply STOP to opt out", "US", brand_name="Lumen Pantry"))
    assert "link_http" in _rules(rd.lint_sms("Lumen Pantry: see http://x.example Reply STOP", "US"))
    long = rd.lint_sms("Lumen Pantry: " + "word " * 100 + "Reply STOP", "US")
    assert "segments" in _rules(long)
    assert any("quiet" in w["rule"] for w in ok["warnings"])


def test_sms_india_dlt_format():
    good = {"text": "Lumen Pantry: Hi {#var#}, your cold brew kit is waiting {#var#}", "header": "123456"}
    res = rd.lint_sms(good, "IN", "promotional", brand_name="Lumen Pantry")
    assert res["ok"], res["errors"]
    assert res["stats"]["dlt_variables"] == 2
    bad = rd.lint_sms({"text": "Lumen Pantry: Hi {{ first_name }}, your kit is waiting", "header": "123456"}, "IN")
    assert "dlt_variables" in _rules(bad)
    assert "dlt_header" in _rules(rd.lint_sms({"text": "Lumen Pantry: Hi {#var#}", "header": "LUMENP"}, "IN",
                                              "promotional"))
    assert rd.lint_sms({"text": "Lumen Pantry: order {#var#} shipped", "header": "LUMENP"}, "IN", "service")["ok"]
    assert "dlt_header" in _rules(rd.lint_sms("Lumen Pantry: Hi {#var#}", "IN"))


# ------------------------------------------------------------------ WhatsApp and push

def _wa(**over) -> dict:
    t = {"name": "cart_reminder_1", "category": "MARKETING", "language": "en",
         "header": {"format": "TEXT", "text": "Lumen Pantry"},
         "body": "Hi {{1}}, your {{2}} is still in your cart. Tap below to finish your order.",
         "footer": "Reply STOP to opt out", "examples": {"body": ["Asha", "cold brew kit"]},
         "buttons": [{"type": "URL", "text": "Finish order", "url": "https://x.example/cart"},
                     {"type": "QUICK_REPLY", "text": "Stop promotions"}]}
    t.update(over)
    return t


def test_whatsapp_valid_template_passes():
    res = rd.lint_whatsapp(_wa())
    assert res["ok"], res["errors"]
    assert res["stats"]["variables"] == 2
    assert rd.lint_whatsapp(_wa(examples=["Asha", "cold brew kit"]))["ok"]     # list form of examples


def test_whatsapp_variable_rules():
    assert "variable_order" in _rules(rd.lint_whatsapp(_wa(body="Hi {{2}}, your {{1}} is waiting for you today.")))
    assert "variable_numbers" in _rules(rd.lint_whatsapp(_wa(body="Hi {{1}}, your {{3}} is waiting for you today.")))
    assert "examples" in _rules(rd.lint_whatsapp(_wa(examples={"body": ["Asha"]})))
    assert "variable_edge" in _rules(rd.lint_whatsapp(_wa(body="{{1}}, your {{2}} is still in your cart today.")))
    assert "footer_variable" in _rules(rd.lint_whatsapp(_wa(footer="Bye {{1}}")))
    assert "body_length" in _rules(rd.lint_whatsapp(_wa(body="Hi {{1}} and {{2}} " + "x" * 1030)))


def test_whatsapp_name_category_and_button_rules():
    assert "name" in _rules(rd.lint_whatsapp(_wa(name="Cart Reminder")))
    assert "category" in _rules(rd.lint_whatsapp(_wa(category="PROMO")))
    three_links = [{"type": "URL", "text": f"Link {i}", "url": "https://x.example"} for i in range(3)]
    assert "buttons" in _rules(rd.lint_whatsapp(_wa(buttons=three_links)))
    assert "button_label" in _rules(rd.lint_whatsapp(_wa(buttons=[{"type": "QUICK_REPLY", "text": "y" * 26}])))
    assert "button_url" in _rules(rd.lint_whatsapp(_wa(buttons=[{"type": "URL", "text": "Go", "url": "http://x"}])))


def test_push_rules():
    ok = rd.lint_push({"title": "Fresh batch", "body": "Cold brew is back.", "url": "https://x.example"})
    assert ok["ok"]
    assert "title_length" in _rules(rd.lint_push({"title": "t" * 51, "body": "b", "url": "https://x.example"}))
    assert "body_length" in _rules(rd.lint_push({"title": "t", "body": "b" * 151, "url": "https://x.example"}))
    assert "url_https" in _rules(rd.lint_push({"title": "t", "body": "b", "url": "http://x.example"}))
    assert "image_https" in _rules(rd.lint_push({"title": "t", "body": "b", "url": "https://x", "image": "http://i"}))


@needs_knowledge
def test_generate_messages_are_grounded_and_pass_their_checks(brand: Path):
    sms = rd.generate_message(brand, {"channel": "sms", "purpose": "flow", "flow_key": "abandoned_cart",
                                      "step": 1, "header": "123456"})
    assert sms["jurisdiction"] == "IN"                      # from the brand's market
    assert sms["sms"]["text"].startswith("Lumen Pantry:") and "{#var#}" in sms["sms"]["text"]
    assert sms["lint"]["ok"], sms["lint"]["errors"]
    us = rd.generate_message(brand, {"channel": "sms", "purpose": "campaign", "jurisdiction": "US"})
    assert "STOP" in us["sms"]["text"] and us["lint"]["ok"], us["lint"]["errors"]
    wa = rd.generate_message(brand, {"channel": "whatsapp", "purpose": "flow", "flow_key": "abandoned_checkout"})
    assert re.fullmatch(r"[a-z0-9_]+", wa["whatsapp"]["name"]) and wa["lint"]["ok"], wa["lint"]["errors"]
    assert wa["whatsapp"]["examples"]["body"]
    push = rd.generate_message(brand, {"channel": "push", "purpose": "campaign"})
    assert len(push["push"]["title"]) <= 50 and len(push["push"]["body"]) <= 150 and push["lint"]["ok"]
    assert push["push"]["url"].startswith("https://lumen-pantry.example")
    saved = rd.revise_message(brand, sms["id"], {"sms": {"text": "Lumen Pantry: Hi {{ name }}"}})
    assert "dlt_variables" in _rules(saved["lint"])
    body, ctype, name = rd.export_message(brand, sms["id"], "json")
    assert json.loads(body)["id"] == sms["id"]
    assert EM not in _all_output_text(brand)


# ------------------------------------------------------------------ stage sizing and plan

def test_stage_thresholds_from_orders_and_revenue():
    assert rd._stage_from({"monthly_orders": 120, "monthly_revenue": None, "months": [], "source": "x"}, "INR")[0] \
        == "starting"  # noqa: SLF001
    assert rd._stage_from({"monthly_orders": 300, "months": [], "source": "x"}, "USD")[0] == "growing"  # noqa: SLF001
    assert rd._stage_from({"monthly_orders": 3000, "months": [], "source": "x"}, "USD")[0] == "established"  # noqa: SLF001
    high_price = {"monthly_orders": 200, "monthly_revenue": 7_000_000, "months": [], "source": "x"}
    assert rd._stage_from(high_price, "INR")[0] == "growing"  # noqa: SLF001
    stage, basis = rd._stage_from({"monthly_orders": None, "monthly_revenue": None}, "INR")  # noqa: SLF001
    assert stage == "starting" and "No order data" in basis


@needs_knowledge
def test_plan_flows_sizes_to_the_brand_and_marks_status(brand: Path):
    m = _months_back(4)
    _warehouse(brand, monthly=[(m[0], 900, 1_500_000.0), (m[1], 800, 1_400_000.0), (m[2], 700, 1_200_000.0),
                               (date.today().strftime("%Y-%m"), 5, 900.0)])
    snap = _desk(brand) / "platform" / "klaviyo_snapshot.json"
    snap.parent.mkdir(parents=True)
    snap.write_text(json.dumps({"pulled_at": "2026-12-01T09:00:00", "source": "api",
                                "flows": [{"id": "F1", "name": "Welcome Series", "status": "live"},
                                          {"id": "F2", "name": "Browse Abandonment", "status": "draft"}]}),
                    encoding="utf-8")
    rd.generate_flow(brand, {"flow_key": "abandoned_checkout", "channels": ["email"]})
    plan = rd.plan_flows(brand)
    assert plan["stage"] == "growing" and "800 orders a month" in plan["stage_basis"]
    by = {f["key"]: f for f in plan["flows"]}
    assert by["welcome"]["status"] == "live" and by["browse_abandon"]["status"] == "draft"
    assert by["abandoned_checkout"]["status"] == "draft" and by["abandoned_checkout"]["where"] == "here"
    assert by["post_purchase_education"]["status"] == "missing"
    in_stage = [f["key"] for f in plan["flows"] if f["in_stage"]]
    assert {"welcome", "abandoned_checkout", "post_purchase_education", "abandoned_cart"} <= set(in_stage)
    assert by["vip"]["in_stage"] is False
    assert plan["coverage"]["live"] == 1 and by["welcome"]["steps"] and by["welcome"]["build_order"]
    assert plan["thresholds"]["orders_a_month"] == [300, 3000]


@needs_knowledge
def test_replenishment_days_come_from_repeat_orders(brand: Path):
    start = date(2026, 1, 5)
    lines = []
    for c in range(6):
        for k in range(3):
            d = start + timedelta(days=c + 45 * k)
            lines.append((f"o{c}{k}", f"cust{c}", d, "Lumen Oat Granola Jar", "GR1", 1, 450.0, 450.0, False))
    _warehouse(brand, lines=lines)
    plan = rd.plan_flows(brand)
    assert plan["replenishment_days"] == 45 and plan["replenishment_source"] == "orders"
    flow = rd.generate_flow(brand, {"flow_key": "replenishment", "channels": ["email"]})
    assert flow["steps"][0]["delay_hours"] == (45 - 5) * 24
    win = rd.generate_flow(brand, {"flow_key": "winback", "channels": ["email"]})
    assert win["steps"][0]["delay_hours"] == 45 * 2 * 24


@needs_knowledge
def test_replenishment_falls_back_to_the_blueprint_without_data(brand: Path):
    plan = rd.plan_flows(brand)
    assert plan["replenishment_source"] == "blueprint default" and plan["stage"] == "starting"


# ------------------------------------------------------------------ flows

@needs_knowledge
@pytest.mark.parametrize("stage", ["starting", "growing", "established"])
def test_generate_every_flow_for_each_stage(brand: Path, stage: str):
    bp = rd._blueprints()  # noqa: SLF001
    keys = rd._stage_flow_keys(bp, stage)  # noqa: SLF001
    assert {"starting": 3, "growing": 7, "established": 10}[stage] == len(keys)
    for key in keys:
        flow = rd.generate_flow(brand, {"flow_key": key})
        assert flow["kind"] == "flow" and flow["flow_key"] == key and flow["steps"]
        assert (_desk(brand) / "flows" / f"{flow['id']}.json").is_file()
        for st in flow["steps"]:
            ref = st["message_ref"]
            folder = "emails" if ref["kind"] == "email" else "messages"
            saved = json.loads((_desk(brand) / folder / f"{ref['id']}.json").read_text(encoding="utf-8"))
            assert saved["flow_id"] == flow["id"] and saved["kind"] == ref["kind"] == st["channel"]
            assert saved["flow_key"] == key
        assert not any(st["framework"] == "last_chance" for st in flow["steps"])    # no offer, no deadline step
        if (bp["flows"][key].get("trigger") or {}).get("type") == "segment":
            assert flow["trigger_segment"]["key"] == bp["flows"][key]["trigger"]["segment"]
    assert EM not in _all_output_text(brand)


@needs_knowledge
def test_flow_channels_filter_and_bad_keys(brand: Path):
    flow = rd.generate_flow(brand, {"flow_key": "welcome", "channels": ["email"]})
    assert {s["channel"] for s in flow["steps"]} == {"email"}
    assert any("not one of the chosen channels" in n for n in flow["notes"])
    with pytest.raises(ValueError):
        rd.generate_flow(brand, {"flow_key": "nope"})
    with pytest.raises(ValueError):
        rd.generate_flow(brand, {"flow_key": "welcome", "channels": ["fax"]})


# ------------------------------------------------------------------ calendar

@needs_knowledge
def test_calendar_never_exceeds_segment_caps(brand: Path):
    cal = rd.build_calendar(brand, {"weeks": 6, "start": "2027-01-04", "sends_per_week": 7,
                                    "segments": ["engaged_30", "semi_engaged_31_90", "at_risk_91_180",
                                                 "unengaged_120"],
                                    "occasions": [{"name": "Harvest week", "date": "2027-01-20"}]})
    caps = cal["segment_caps"]
    assert caps["unengaged_120"]["sends"] == 0
    for seg in cal["segments"]:
        days = sorted(date.fromisoformat(c["date"]) for c in cal["campaigns"] if seg in c["segments"])
        for i, d in enumerate(days):
            window = [x for x in days[: i + 1] if (d - x).days < caps[seg]["per_days"]]
            assert len(window) <= caps[seg]["sends"], seg
    assert not any("unengaged_120" in c["segments"] for c in cal["campaigns"])
    assert any(c["occasion"] == "Harvest week" for c in cal["campaigns"])
    assert cal["items"] and all({"date", "name", "channel", "segment"} <= set(i) for i in cal["items"])
    assert all(isinstance(c, str) for c in cal["caps"])
    assert (_desk(brand) / "calendar.json").is_file()
    with pytest.raises(ValueError):
        rd.build_calendar(brand, {"weeks": 13})


# ------------------------------------------------------------------ audit

def _resolver(records: dict):
    calls = []

    def resolve(name: str, rtype: str) -> list[str]:
        calls.append((name, rtype))
        return records.get((name, rtype), [])
    resolve.calls = calls
    return resolve


def _snapshot(root: Path, flows: list[dict]) -> None:
    p = _desk(root) / "platform" / "klaviyo_snapshot.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({
        "pulled_at": "2026-12-01T09:00:00", "source": "api", "flows": flows, "campaigns": [], "lists": [],
        "segments": [{"name": "Engaged 30 days"}], "metrics": {"placed_order_id": "M1"},
        "reports": {"campaigns": {"last_30_days": [{"recipients": 1000, "spam_complaint_rate": 0.0005}]}},
        "email_attributed_revenue": {"value": 50000.0, "window": "last_30_days", "source": "api"},
    }), encoding="utf-8")


@needs_knowledge
def test_audit_scores_dns_api_data_and_manual_checks(brand: Path):
    _snapshot(brand, [{"id": "F1", "name": "Welcome Series", "status": "live"}])
    res = rd.run_audit(brand, dns_resolver=_resolver({
        ("lumen-pantry.example", "TXT"): ["v=spf1 include:_spf.klaviyo.com ~all"],
        ("_dmarc.lumen-pantry.example", "TXT"): ["v=DMARC1; p=none; rua=mailto:d@lumen-pantry.example"],
        ("kl._domainkey.lumen-pantry.example", "TXT"): ["v=DKIM1; k=rsa; p=MIGf"],
    }))
    by = {c["key"]: c for c in res["checks"]}
    dns = [c for c in res["checks"] if c["check"] == "dns"]
    assert dns and all(c["status"] == "pass" for c in dns)
    assert by["welcome_flow_live"]["status"] == "pass"
    assert by["abandoned_checkout_live"]["status"] == "fail"
    assert by["spam_rate_under_limit"]["status"] == "pass"
    manual = [c for c in res["checks"] if c["check"] == "manual"]
    assert manual and all(c["status"] == "unknown" and c["evidence"] for c in manual)
    assert 0 < res["score"] <= 100 and res["checked"] < res["total"]
    statuses = [f["status"] for f in res["fixes"]]
    assert statuses == sorted(statuses, key=lambda s: 0 if s == "fail" else 1)   # failures rank first
    assert all({"label", "fix", "area", "cards"} <= set(f) for f in res["fixes"])
    saved = json.loads((_desk(brand) / "audit.json").read_text(encoding="utf-8"))
    assert {"score", "ran_at", "fixes"} <= set(saved)


@needs_knowledge
def test_audit_dns_failure_is_unknown_not_fail(brand: Path, monkeypatch):
    def boom(name, rtype):
        raise OSError("no network")
    res = rd.run_audit(brand, dns_resolver=boom)
    assert all(c["status"] == "unknown" for c in res["checks"] if c["check"] == "dns")

    def no_net(*a, **k):
        raise OSError("blocked in tests")
    monkeypatch.setattr(rd.urllib.request, "urlopen", no_net)   # the default DoH resolver degrades too
    res = rd.run_audit(brand)
    assert all(c["status"] == "unknown" for c in res["checks"] if c["check"] == "dns")


# ------------------------------------------------------------------ platforms: thin engine side, guard rails

class FakePlatforms:
    def __init__(self, writes: bool = True, fail: str | None = None):
        self.writes, self.fail, self.pushed = writes, fail, []

    def writes_enabled(self, root, settings=None):
        return self.writes

    def platform_status(self, root):
        return {"platform_writes": self.writes,
                "klaviyo": {"has_key": {"KLAVIYO_PRIVATE_API_KEY": True}, "ready": True, "last_pull": None},
                "whatsapp": {"has_key": {"WHATSAPP_TOKEN": False, "WHATSAPP_BUSINESS_ACCOUNT_ID": False}},
                "onesignal": {"has_key": {"ONESIGNAL_APP_ID": False, "ONESIGNAL_API_KEY": False}}}

    def preview(self, root, platform, obj, brand_kit=None):
        return {"platform": platform, "kind": obj.get("kind"), "object_id": obj.get("id"), "warnings": [],
                "calls": [{"key": "template", "method": "POST", "path": "/api/templates/",
                           "url": "https://a.klaviyo.example/api/templates/", "json": {"data": {"type": "template"}}}],
                "blocked": None if self.writes else "Platform writes are off for this brand.",
                "flow_spec": None, "payload_hash": "hash123", "missing_keys": []}

    def push(self, root, platform, obj, *, brand_kit=None, transport=None, sleep=None):
        self.pushed.append(obj["id"])
        if self.fail:
            raise RuntimeError(self.fail)
        return {"ok": True, "platform": platform, "kind": obj.get("kind"), "object_id": obj["id"], "blocked": None,
                "remote_ids": {"template_id": "T1"}, "links": {"template": "https://www.klaviyo.example/t/T1"},
                "calls": [{"key": "template", "ok": True, "error": None}], "warnings": [],
                "payload_hash": "hash123", "flow_spec_file": None, "pushed_at": "2026-12-02T10:00:00"}

    def pull_klaviyo(self, root, *, transport=None, sleep=None, now=None):
        _snapshot(Path(root), [{"id": "F1", "name": "Welcome", "status": "live"}])
        return {"platform": "klaviyo", "flows": 1, "live_flows": 1, "transport_used": transport is not None}

    def import_klaviyo_csv(self, root, kind, csv_text):
        if kind not in ("flows", "campaigns"):
            raise ValueError("kind must be flows or campaigns")
        return {"platform": "klaviyo", "source": "csv", "kind": kind, "rows": csv_text.count("\n")}


@needs_knowledge
def test_push_needs_confirm_and_respects_platform_writes(brand: Path, monkeypatch):
    (brand / ".env").write_text(f"KLAVIYO_PRIVATE_API_KEY={SECRET}\n", encoding="utf-8")
    fake = FakePlatforms(writes=True)
    monkeypatch.setattr(rd, "_platforms", lambda: fake)
    email = rd.generate_email(brand, {"purpose": "campaign"})
    with pytest.raises(ValueError, match="confirm"):
        rd.push_to_platform(brand, "klaviyo", "email", email["id"], by="owner", confirm=False)
    assert fake.pushed == [] and rd.get_push_log(brand) == []

    pre = rd.preview_push(brand, "klaviyo", "email", email["id"])
    assert pre["payloads"] == [{"key": "template", "method": "POST", "path": "/api/templates/",
                                "body": {"data": {"type": "template"}}}]
    assert pre["missing_keys"] == [] and not pre["blocked"]

    fake.writes = False
    off = rd.push_to_platform(brand, "klaviyo", "email", email["id"], by="owner", confirm=True)
    assert off["blocked"] and not off["ok"] and fake.pushed == []

    fake.writes = True
    res = rd.push_to_platform(brand, "klaviyo", "email", email["id"], by="owner-test", confirm=True)
    assert res["ok"] and res["remote_ids"] == {"template_id": "T1"} and res["links"]["template"]
    log = rd.get_push_log(brand)
    assert len(log) == 2 and log[0]["ok"] is True and log[1]["blocked"]          # newest first
    assert {"at", "by", "platform", "object_type", "object_id", "payload_hash", "remote_ids"} <= set(log[0])
    assert log[0]["by"] == "owner-test" and log[0]["payload_hash"] == "hash123"


@needs_knowledge
def test_push_errors_never_show_key_values(brand: Path, monkeypatch):
    (brand / ".env").write_text(f"KLAVIYO_PRIVATE_API_KEY={SECRET}\n", encoding="utf-8")
    fake = FakePlatforms(fail=f"401 for Authorization: Klaviyo-API-Key {SECRET}")
    monkeypatch.setattr(rd, "_platforms", lambda: fake)
    msg = rd.generate_message(brand, {"channel": "push", "purpose": "campaign"})
    with pytest.raises(ValueError) as exc:
        rd.push_to_platform(brand, "onesignal", "message", msg["id"], by="owner", confirm=True)
    assert SECRET not in str(exc.value)
    state = rd.get_state(brand)
    assert state["connections"]["klaviyo"]["has_key"] is True
    everything = json.dumps(state) + json.dumps(rd.get_push_log(brand)) + _all_output_text(brand) + \
        json.dumps(rd.preview_push(brand, "onesignal", "push", msg["id"])) + json.dumps(rd.get_brand_kit(brand))
    assert SECRET not in everything
    with pytest.raises(ValueError, match="not a sms"):
        rd.preview_push(brand, "klaviyo", "sms", msg["id"])


@needs_knowledge
def test_flow_preview_blocks_when_a_step_has_problems(brand: Path, monkeypatch):
    fake = FakePlatforms()
    monkeypatch.setattr(rd, "_platforms", lambda: fake)
    flow = rd.generate_flow(brand, {"flow_key": "welcome", "channels": ["email"]})
    assert not rd.preview_push(brand, "klaviyo", "flow", flow["id"])["blocked"]
    ref = flow["steps"][0]["message_ref"]
    rd.revise_email(brand, ref["id"], {"subject": "y" * 95})
    pre = rd.preview_push(brand, "klaviyo", "flow", flow["id"])
    assert pre["blocked"] and "Step 1" in pre["blocked"]


def test_pull_and_csv_import_go_through_the_connector(tmp_path: Path, monkeypatch):
    fake = FakePlatforms()
    monkeypatch.setattr(rd, "_platforms", lambda: fake)
    root = tmp_path / "b"
    root.mkdir()
    res = rd.pull_platform(root, "klaviyo", transport=lambda *a: (200, {}))
    assert res["flows"] == 1 and res["transport_used"] is True
    assert rd.import_platform_csv(root, "klaviyo", "flows", "Flow Name,Status\nWelcome,live\n")["kind"] == "flows"
    with pytest.raises(ValueError):
        rd.import_platform_csv(root, "klaviyo", "lists", "a\n")
    with pytest.raises(ValueError):
        rd.pull_platform(root, "mailchimp")


# ------------------------------------------------------------------ state

@needs_knowledge
def test_get_state_has_the_keys_the_screens_read(brand: Path, monkeypatch):
    monkeypatch.setattr(rd, "_platforms", lambda: FakePlatforms())
    _snapshot(brand, [{"id": "F1", "name": "Welcome Series", "status": "live"}])
    rd.generate_email(brand, {"purpose": "campaign"})
    rd.generate_message(brand, {"channel": "sms", "purpose": "campaign"})
    rd.run_audit(brand, dns_resolver=_resolver({}))
    rd.build_calendar(brand, {"weeks": 2, "start": "2027-01-04"})
    st = rd.get_state(brand)
    assert set(st["connections"]) >= {"klaviyo", "whatsapp", "onesignal"}
    assert st["connections"]["klaviyo"]["summary"]["live_flows"] == 1
    assert st["stage"] == "starting" and st["stage_basis"]
    assert st["audit"]["score"] is not None and st["audit"]["fixes"]
    assert {"value", "benchmark", "card"} <= set(st["email_share"])
    assert st["emails"] and st["messages"][0]["kind"] == "sms"
    assert st["calendar"]["items"] and st["options"]["recipes"]
    assert any(f["key"] == "welcome" and f["status"] == "live" for f in st["flow_coverage"])


# ------------------------------------------------------------------ house rules

@needs_knowledge
def test_no_em_dashes_in_any_output(brand: Path):
    rd.generate_email(brand, {"purpose": "flow", "flow_key": "post_purchase_education", "step": 1})
    rd.generate_flow(brand, {"flow_key": "abandoned_checkout"})
    rd.build_calendar(brand, {"weeks": 2, "start": "2027-01-04"})
    rd.run_audit(brand, dns_resolver=_resolver({}))
    assert EM not in _all_output_text(brand)
    assert EM not in json.dumps(rd.get_brand_kit(brand), ensure_ascii=False)


def test_my_files_hold_no_real_brand_names():
    tokens = set()
    for bb in (REPO / "clients").glob("*/brand_brain.json"):
        if bb.parent.name == "example-brand":
            continue
        try:
            ident = json.loads(bb.read_text(encoding="utf-8")).get("identity") or {}
        except ValueError:
            continue
        for v in (ident.get("name"), ident.get("store_domain"), bb.parent.name):
            v = str(v or "").strip().lower()
            if len(v) >= 4:
                tokens.add(v)
                tokens.add(v.split(".")[0])
    mine = [REPO / "core" / "engine" / "retention_desk.py", Path(__file__)]
    for path in mine:
        text = path.read_text(encoding="utf-8").lower()
        for t in tokens:
            if len(t) >= 4:
                assert t not in text, f"{path.name} mentions a real brand"
        assert EM not in path.read_text(encoding="utf-8")


def test_auto_picked_offer_skips_payment_terms_and_headline_skips_search_titles():
    kit = {"offers": [{"id": "offer-1", "text": "20% down payment, then 2 to 6 monthly instalments.", "source": "x"},
                      {"id": "offer-2", "text": "Free gift wrap on your first order.", "source": "x"}],
           "key_phrases": ["Buy Personalized Handmade Jewellery", "Made by hand, worn every day"]}
    assert [o["id"] for o in rd._auto_offers(kit)] == ["offer-2"]  # noqa: SLF001
    assert rd._headline_phrase(kit) == "Made by hand, worn every day"  # noqa: SLF001
    assert rd._auto_offers({"offers": kit["offers"][:1]}) == []  # noqa: SLF001
    assert rd._headline_phrase({"key_phrases": ["Shop the sale"]}) == ""  # noqa: SLF001
