"""The setup interview (core/pack/intake.py): questions branch on the market and the earlier answers, answers are
validated, apply fills only what is missing and never rewrites a file with the owner's comments. Synthetic brands only."""

from __future__ import annotations

import re

import pytest
import yaml

from core.pack import intake as I
from core.test.conftest import SETUP_NAMES, name_hits


def _ids(ws, section=None):
    return {q["id"] for q in I.status(ws)["open"] if section is None or q["section"] == section}


def _answer_all(ws, given):
    r = I.record(ws, given)
    assert not r["refused"], r["refused"]


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "clients" / "lumen-test"
    d.mkdir(parents=True)
    return d


def test_the_bank_is_valid_and_brand_neutral():
    b = I.bank()
    ids = [q["id"] for q in b["questions"]]
    assert len(ids) == len(set(ids))
    sections = {s["id"] for s in b["sections"]}
    assert all(q["section"] in sections for q in b["questions"])
    text = "\n".join(p.read_text(encoding="utf-8") for p in I.SETUP_DIR.glob("*.yaml")).lower()
    assert name_hits(text, SETUP_NAMES) == []
    # every recipe the plan can name exists
    rec = I.recipes()
    for key in ("meta.connector", "meta.token", "store.connector", "store.export", "shipping.signed_in_browser",
                "ga4.signed_in_browser", "platform.read_billing_page", "gateway.report", "costs.google_sheet"):
        assert key in rec


def test_an_indian_cod_store_is_asked_about_cod_rto_and_courier_tax(ws):
    _answer_all(ws, {"country": "IN", "who": "owner", "brand_name": "Lumen", "currency": "INR", "store_platform": "shopify"})
    assert "cod_offered" in _ids(ws)
    _answer_all(ws, {"cod_offered": "yes", "ships_with": "delhivery", "shipping_access": "export", "tax_registered": "yes"})
    open_ = _ids(ws)
    for q in ("cod_share_pct", "prepaid_discount", "cod_extra_fee", "rto_rate_guess_pct", "cod_remittance_fee",
              "shipping_bills_include_tax", "claims_input_credit", "platform_billing"):
        assert q in open_, q
    v = {q["id"]: q for q in I.status(ws)["open"]}
    assert "GST" in v["claims_input_credit"]["ask"]
    assert v["tax_rate_pct"]["default"] is None          # India's rate depends on the product: never guessed
    assert "razorpay" in v["gateways"]["choices"]


def test_a_us_store_never_hears_about_cod_or_rto(ws):
    _answer_all(ws, {"country": "US", "who": "owner", "brand_name": "Lumen", "currency": "USD", "store_platform": "woocommerce",
                     "ships_with": "shipstation", "shipping_access": "api_user"})
    st = I.status(ws)
    open_ = {q["id"] for q in st["open"]}
    for q in ("cod_offered", "cod_share_pct", "prepaid_discount", "rto_rate_guess_pct", "cod_remittance_fee",
              "tax_registered", "claims_input_credit", "platform_billing", "shipping_bills_include_tax"):
        assert q not in open_, q
    v = {q["id"]: q for q in st["open"]}
    assert v["prices_include_tax"]["default"] == "no"
    assert "sales tax" in v["tax_rate_pct"]["ask"]
    assert "stripe" in v["gateways"]["choices"]
    assert I.losses_market(I.values(ws)) == "global_prepaid"


def test_a_self_shipping_store_skips_courier_questions(ws):
    _answer_all(ws, {"country": "GB", "ships_with": "self_ship"})
    open_ = _ids(ws)
    assert not open_ & {"shipping_access", "weight_disputes", "shipping_bills_include_tax"}


def test_answers_are_checked(ws):
    r = I.record(ws, {"country": "IN", "cod_share_pct": "140", "goal": "be_famous", "start_date": "last week",
                      "nope": 1, "test_orders": "maybe"})
    assert r["saved"] == ["country"]
    assert set(r["refused"]) == {"cod_share_pct", "goal", "start_date", "nope", "test_orders"}
    r = I.record(ws, {"prepaid_discount": "₹299", "gateways": "razorpay; Cashfree", "stock_batches": "2026-08-14|100|57300|no"})
    assert not r["refused"]
    v = I.values(ws)
    assert v["prepaid_discount"] == 299 and v["gateways"] == ["razorpay", "cashfree"]
    assert v["stock_batches"] == [{"date": "2026-08-14", "units": "100", "amount": "57300", "includes_tax": "no"}]


def test_next_asks_one_section_at_a_time(ws):
    n = I.next_questions(ws)
    assert n["section"] == "basics" and all(q["section"] == "basics" for q in n["questions"])
    assert "agency_name" not in {q["id"] for q in n["questions"]}   # only after "agency"
    _answer_all(ws, {"who": "agency"})
    assert "agency_name" in {q["id"] for q in I.next_questions(ws)["questions"]}


def test_apply_writes_a_new_brand_and_its_plan(ws):
    _answer_all(ws, {"who": "owner", "brand_name": "Lumen", "country": "IN", "currency": "INR", "store_platform": "shopify",
                     "orders_access": "connector", "founder_mode": "yes", "cod_offered": "yes", "cod_share_pct": "70",
                     "prepaid_discount": "100", "prepaid_discount_scope": "all_prepaid_orders", "tax_registered": "yes",
                     "tax_rate_pct": "18", "prices_include_tax": "yes", "claims_input_credit": "yes", "gateways": "cashfree",
                     "gateway_fee_pct": "1.9", "ships_with": "shiprocket", "shipping_access": "signed_in_browser",
                     "shipping_bills_include_tax": "yes", "platform_billing": "read_billing_page", "ga4": "yes",
                     "ga4_access": "signed_in_browser", "meta_access": "connector", "meta_account": "123456789",
                     "monthly_costs": "Email|99|software|yes", "test_orders": "yes", "test_order_numbers": "#1001;#1002",
                     "cogs_source": "google_sheet", "cogs_sheet": "https://docs.google.com/spreadsheets/d/AbCdEfGhIjKlMnOpQrStUvWxYz012345/edit"})
    r = I.apply(ws)
    assert r["losses_market"] == "india_cod_heavy" and not r["merge_by_hand"]
    f = yaml.safe_load((ws / "founder.yaml").read_text(encoding="utf-8"))
    assert f["founder_mode"] is True and f["gst"]["rate"] == 0.18 and f["gst"]["shipping_rates_include_gst"] is True
    assert f["pricing"]["prepaid_discount_per_order"] == 100 and f["payment_gateway"] == {"name": "cashfree", "fee_pct": 0.019}
    assert f["exclude"]["order_names"] == ["#1001", "#1002"]
    assert f["opex_items"][0] == {"name": "Email", "amount": 99, "category": "software", "gst_included": True}
    c = yaml.safe_load((ws / "connections.yaml").read_text(encoding="utf-8"))
    assert c["meta"] == {"route": "mcp", "account_id": "act_123456789"}
    assert c["shipping"]["provider"] == "shiprocket" and c["shipping"]["via"] == "browser"
    assert c["costs"]["google_sheet_id"] == "AbCdEfGhIjKlMnOpQrStUvWxYz012345"
    assert (ws / "inputs" / "cost_assumptions.csv").exists()
    plan = (ws / "setup" / "plan.md").read_text(encoding="utf-8")
    assert "Shiprocket:" in plan and "other panels:" not in plan
    assert [s["key"] for s in I.plan(ws)["sources"]][:3] == ["meta.connector", "store.connector", "costs.google_sheet"]
    assert "ga4.signed_in_browser" in r["sources"] and "platform.read_billing_page" in r["sources"]


def test_apply_never_rewrites_a_file_with_the_owners_notes(ws):
    note = "# owner note: keep this\nfounder_mode: true\ngst:\n  rate: 0.03   # jewellery rate (owner)\n"
    (ws / "founder.yaml").write_text(note, encoding="utf-8")
    _answer_all(ws, {"country": "IN", "founder_mode": "yes", "tax_rate_pct": "18", "gateway_fee_pct": "2"})
    r = I.apply(ws)
    assert (ws / "founder.yaml").read_text(encoding="utf-8") == note            # untouched
    assert any("gst.rate kept 0.03" in k for k in r["kept"])                     # the owner's rate wins
    prop = r["merge_by_hand"][0]
    assert prop["file"] == "founder.yaml" and "founder:payment_gateway.fee_pct" in prop["fill"]
    assert (ws / prop["proposed"]).exists()
    assert "Merge by hand" in (ws / "setup" / "plan.md").read_text(encoding="utf-8")


def test_infer_reads_what_a_brand_already_has(ws):
    (ws / "workspace.yaml").write_text("currency: USD\nmarket: global_prepaid\nstore_platform: shopify\n", encoding="utf-8")
    (ws / "connections.yaml").write_text("meta:\n  route: api\n  account_id: act_42424242\n", encoding="utf-8")
    I.record(ws, {"meta_access": "connector"})
    r = I.infer(ws)
    v = I.values(ws)
    assert v["meta_access"] == "connector" and "meta_access" in r["kept"]       # an owner answer is never replaced
    assert v["currency"] == "USD" and v["meta_account"] == "act_42424242" and v["store_platform"] == "shopify"
    assert I.load_answers(ws)["currency"]["by"] == "inferred"


def test_prompts_get_todays_prices_from_the_interview(ws):
    from core.console.creative_studio import current_prices
    assert current_prices(ws) == ""
    (ws / "brand_brain").mkdir()
    (ws / "brand_brain" / "02_products.md").write_text("| Part | Qty |\n|---|---|\n| Clip | 4 |\n| Hero kit | ₹1,499 |\n", encoding="utf-8")
    assert current_prices(ws) == "| Hero kit | ₹1,499 |"
    I.record(ws, {"price_list": "Hero kit|₹1,299|2026-11-01"})
    assert current_prices(ws) == "- Hero kit: ₹1,299 (since 2026-11-01)"


FOUNDER_ONLY = {"stock_batches", "monthly_costs", "one_off_costs", "loans", "start_date"}


def test_two_setup_skills_ads_only_and_founder(ws):
    for name, mode in I.SKILLS.items():
        text = (I.SKILL_DIR / name / "SKILL.md").read_text(encoding="utf-8")
        front = yaml.safe_load(text.split("---")[1])
        assert front["name"] == name and len(front["description"]) <= 1024
        assert mode in text                                   # each skill sets founder mode its own way
        assert "setup/lessons.md" in text and "references/lessons.md" in text
        assert name_hits(text, SETUP_NAMES) == []
    # each points to the other for the case it does not cover
    assert "founder-brand-setup" in (I.SKILL_DIR / "media-buyer-setup" / "SKILL.md").read_text(encoding="utf-8")
    assert "media-buyer-setup" in (I.SKILL_DIR / "founder-brand-setup" / "SKILL.md").read_text(encoding="utf-8")
    # the mode each skill records decides whether the whole-business questions come
    _answer_all(ws, {"who": "agency", "country": "IN", "founder_mode": "no"})
    assert not FOUNDER_ONLY & _ids(ws)
    _answer_all(ws, {"who": "owner", "founder_mode": "yes"})
    assert FOUNDER_ONLY <= _ids(ws)


def test_the_lessons_are_shared_tagged_and_brand_neutral():
    text = (I.SETUP_DIR / "lessons.md").read_text(encoding="utf-8")
    lessons = re.findall(r"^- \*\*(.+?) \[(both|founder)\]\.\*\*", text, re.M)
    assert len(lessons) >= 20 and {t for _, t in lessons} == {"both", "founder"}
    bullets = [line for line in text.splitlines() if line.startswith("- **") and not line.startswith("- **[")]
    assert len(bullets) == len(lessons)                       # every lesson carries a tag
    assert name_hits(text, SETUP_NAMES) == [] and not re.search(r"shiprocket|razorpay", text.lower())


def test_setup_skill_zips_carry_the_bank_and_lessons(tmp_path):
    import zipfile
    zs = I.export_skills(tmp_path)
    assert sorted(z.name for z in zs) == ["founder-brand-setup.zip", "media-buyer-setup.zip"]
    for z in zs:
        name = z.stem
        names = set(zipfile.ZipFile(z).namelist())
        assert {f"{name}/SKILL.md", *(f"{name}/references/{n}" for n in I.REFERENCES)} <= names
    assert [z.name for z in I.export_skills(tmp_path, "founder-brand-setup")] == ["founder-brand-setup.zip"]
    with pytest.raises(ValueError):
        I.export_skill(tmp_path, "nope")


def test_setup_intake_console_routes(ws):
    import json
    import threading
    from urllib.request import Request, urlopen
    from core.console.serve import make_server

    srv = make_server(ws, port=0, host="127.0.0.1")
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    th.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urlopen(f"{base}/api/setup/intake") as r:
            d = json.loads(r.read())
        assert "status" in d and "next" in d and len(d["next"]["questions"]) > 0

        req = Request(
            f"{base}/api/setup/intake",
            data=json.dumps({"answers": {"brand_name": "Lumen Lab", "country": "IN", "founder_mode": "yes"}}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req) as r:
            d2 = json.loads(r.read())
        assert "brand_name" in d2["recorded"]["saved"]
        assert d2["answers"]["country"] == "IN"
    finally:
        srv.shutdown()
        srv.server_close()
