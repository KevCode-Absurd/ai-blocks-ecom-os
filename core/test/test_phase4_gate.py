"""Phase 4 exit gate: retrieval hard-filters on brand scale, cash and team before ranking; the Meta docs sync reads
version windows and deprecations and flags rules whose policy article changed; the compliance checker catches policy
breaks, false offers and deprecated or expired API use; the card compiler enforces the source contract."""

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from core.governance import compliance_check as cc
from core.knowledge import card_compiler as comp
from core.knowledge import meta_docs_sync as mds
from core.knowledge.card_retriever import Retriever

LONG = ("Watch cost per purchase for three full days before acting, because Meta reports late conversions back onto the "
        "click day and the first read is always low. Compare against the account's own seven day median, not a benchmark "
        "from another brand, and act only when the gap holds after the late conversions settle. ") * 2


def card(i, **kw):
    c = {"id": f"MB-EO-{i:04d}", "title": kw.pop("title", "Judge new ads after three days"), "claim": "Wait three days.",
         "body": LONG, "skill": "decision-planner", "topic": "kill_and_pause", "card_type": "rule",
         "applies_when": {"spend_tier": ["any"], "conversion_volume": ["any"], "aov_tier": ["any"], "market": ["any"]},
         "platform_era": "evergreen", "authority_tier": 3, "source": {"kind": "drive_library", "title": "t"}}
    c.update(kw)
    return c


BRAIN = {"identity": {"spend_tier": "10l_to_50l", "conversion_volume": "under_50", "aov_tier": "over_10k", "market": "india_prepaid",
                      "cash_position": "tight", "team_capacity": "solo"}}


# ---- retrieval -------------------------------------------------------------------------------------------------
def test_hard_filter_runs_before_ranking():
    big = card(1, applies_when={"spend_tier": ["over_2cr"], "conversion_volume": ["any"], "aov_tier": ["any"], "market": ["any"]})
    cash = card(2, preconditions={"cash": ["strong"]})
    team = card(3, preconditions={"team": ["full"]})
    fits = card(4)
    r = Retriever([big, cash, team, fits], BRAIN)
    assert {c["id"] for c in r.cards} == {"MB-EO-0004"}
    why = dict(r.rejected)
    assert "spend_tier" in why["MB-EO-0001"] and "cash" in why["MB-EO-0002"] and "team" in why["MB-EO-0003"]
    assert [c["id"] for c in r.search("when to judge new ads cost per purchase", k=3)] == ["MB-EO-0004"]


def test_platform_docs_outrank_practitioners_and_changed_pages_drop():
    pr = card(1)
    t1 = card(2, authority_tier=1, source={"kind": "platform_doc", "title": "Meta"}, checked="2026-11-25")
    r = Retriever([pr, t1], {})
    assert r.search("judge new ads cost per purchase", k=2)[0]["id"] == "MB-EO-0002"
    stale = dict(t1, needs_review=True)
    assert Retriever([stale], {})._weight(stale, None) < Retriever([t1], {})._weight(t1, None)


# ---- meta docs sync --------------------------------------------------------------------------------------------
def versions_html(v24_expiry: str) -> str:
    row = lambda v, r, e: f"<tr><td><p><a>{v}</a></p></td><td><p>{r}</p></td><td><p>{e}</p></td></tr>"
    return ("<html><body><h2>Graph API</h2><table><tbody>" + row("v26.0", "July 29, 2026", "TBD") + row("v25.0", "February 18, 2026", "July 29, 2028")
            + row("v24.0", "October 8, 2025", "February 18, 2028") + "</tbody></table><h2>Marketing API</h2><table><tbody>"
            + row("v25.0", "February 18, 2026", "TBD") + row("v24.0", "October 8, 2025", v24_expiry) + "</tbody></table>"
            "<script>var x='<p>v99.0</p>';</script></body></html>")


CHANGELOG = ("<html><body><h3>Poll ads</h3><h4>Poll ad creation deprecated</h4><p>Applies to v26.0+.</p><p>Poll components are no "
             "longer supported. The</p><code>poll_spec</code><p>field is removed.</p><p>POST /act_{ad-account-id}/ads</p>"
             "<h4>New reporting metric</h4><p>Applies to v26.0+.</p><p>A new metric is available.</p></body></html>")


def help_answer(text: str) -> dict:
    blob = f"Title: about personal attributes <sep> {text}, URL: https://www.facebook.com/business/help/2557868957763449"
    return {"help_articles": json.dumps({"metadata": {"hc_articles": blob}})}


@pytest.fixture
def docs(tmp_path, monkeypatch):
    pages = tmp_path / "pages_in"
    pages.mkdir()
    (pages / "graph_changelog.html").write_text("<p>index</p>", encoding="utf-8")
    (pages / "marketing_out_of_cycle.html").write_text("<p>none</p>", encoding="utf-8")
    for v in ("26.0", "25.0", "24.0"):
        (pages / f"changelog_v{v}.html").write_text(CHANGELOG if v == "26.0" else "<p>x</p>", encoding="utf-8")
    out = tmp_path / "meta"
    (out / "help" / "incoming").mkdir(parents=True)
    monkeypatch.setattr(mds, "pinned_version", lambda: "v24.0")
    return pages, out, tmp_path / "cards.jsonl"


@pytest.mark.parametrize("expiry,status", [("October 6, 2026", "BLOCK"), ("January 10, 2027", "WARN"), ("February 18, 2028", "OK")])
def test_pinned_version_status(docs, expiry, status):
    pages, out, cards = docs
    (pages / "api_versions.html").write_text(versions_html(expiry), encoding="utf-8")
    r = mds.run(pages, date(2026, 11, 25), out, cards)
    assert r["pin"]["status"] == status and r["pin"]["newest"] == "v25.0"
    v = json.loads((out / "api_versions.json").read_text(encoding="utf-8"))
    assert [x["version"] for x in v["graph"]] == ["v26.0", "v25.0", "v24.0"] and len(v["marketing"]) == 2


def test_deprecations_and_policy_change_review(docs):
    pages, out, cards = docs
    (pages / "api_versions.html").write_text(versions_html("October 6, 2026"), encoding="utf-8")
    inc = out / "help" / "incoming" / "personal_attributes.json"
    inc.write_text(json.dumps(help_answer("we don't allow ads that assert personal attributes")), encoding="utf-8")
    r = mds.run(pages, date(2026, 11, 25), out, cards)
    deps = json.loads((out / "deprecations.json").read_text(encoding="utf-8"))
    assert len(deps) == 1 and deps[0]["names"] == ["poll_spec"] and deps[0]["endpoints"] == ["POST /act_{ad-account-id}/ads"]
    assert r["rules_needing_review"] == []                       # first sight: rules were written from this text
    inc.write_text(json.dumps(help_answer("we don't allow ads that assert personal attributes, including names")), encoding="utf-8")
    r = mds.run(pages, date(2026, 11, 26), out, cards)
    assert r["rules_needing_review"] == ["PA-1"] and len(r["articles_changed"]) == 1
    tier1 = [json.loads(x) for x in cards.read_text(encoding="utf-8").splitlines()]
    pa = next(c for c in tier1 if c["source"]["url"].endswith("2557868957763449"))
    assert pa["needs_review"] and pa["authority_tier"] == 1
    assert any(c["id"] == "MB-MD-0001" and "BLOCK" in c["claim"] for c in tier1)
    mds.mark_reviewed("PA-1")
    assert mds.run(pages, date(2026, 11, 26), out, cards)["rules_needing_review"] == []


# ---- compliance ------------------------------------------------------------------------------------------------
BRAND = {"identity": {"store_domain": "shop.example"},
         "creative": {"banned_claims": ["Lifetime buyback (not in the policy)", "Cheapest, lowest price"],
                      "must_use": ["Name the metal: '18K BIS hallmarked gold'", "one-year workmanship warranty", "'up to 15% off'"]}}
CAL = pd.DataFrame({"event_name": ["Diwali"], "start_date": ["2026-10-20"], "end_date": ["2026-11-10"], "discount_pct": [15.0],
                    "status": ["confirmed"], "gift_min_order": [35000.0]})
URL = "https://shop.example/rings"


def verdict(ad, day=date(2026, 11, 1), **kw):
    return cc.check({"landing_url": URL, **ad}, BRAND, CAL, today=day, **kw)


@pytest.mark.parametrize("text,rule", [
    ("Are you over 50 and tired of heavy rings?", "policy PA-1"),
    ("Our tea cures diabetes in weeks", "policy HW-1"),
    ("Best f*cking rings in town", "policy PR-1"),
    ("Lose 10 kg in 30 days with our belt", "policy HW-4"),
    ("Only for Hindus: festive collection", "policy DP-1"),
])
def test_policy_blocks(text, rule):
    r = verdict({"primary_text": text})
    assert r["verdict"] == "BLOCK" and rule in [f["check"] for f in r["findings"] if f["status"] == "BLOCK"]


def test_clean_ad_and_soft_warnings():
    assert verdict({"primary_text": "Light 18K BIS hallmarked gold rings, made in our workshop.", "headline": "Everyday gold"})["verdict"] == "PASS"
    r = verdict({"primary_text": "Comment YES below and tag a friend who loves rings"})
    assert r["verdict"] == "WARN" and any(f["check"] == "policy EB-1" for f in r["findings"])
    assert verdict({"primary_text": "Diabetes symptom relief tips"})["verdict"] == "PASS"     # symptom management is allowed


def test_offers_are_checked_against_the_calendar():
    assert verdict({"primary_text": "Up to 15% off this Diwali"})["verdict"] == "PASS"
    r = verdict({"primary_text": "Flat 25% off this Diwali"})
    assert r["verdict"] == "BLOCK" and any(f["check"] == "brand offer depth" and "up to 15%" in f["rewrite"] for f in r["findings"])
    r = verdict({"primary_text": "Up to 15% off"}, day=date(2026, 12, 5))
    assert any(f["check"] == "brand offer is live" for f in r["findings"])
    r = verdict({"primary_text": "Free silver coin with your ring"})
    assert any(f["check"] == "brand free-gift condition" and "35,000" in f["rewrite"] for f in r["findings"])
    assert verdict({"primary_text": "100% natural gemstones"})["verdict"] == "PASS"          # a % that is not an offer
    r = verdict({"primary_text": "Lifetime buyback on every ring, the cheapest in India"})
    assert sum(f["check"] == "brand banned claim" for f in r["findings"]) == 2


def test_landing_and_payload(tmp_path, monkeypatch):
    assert verdict({"primary_text": "Rings", "landing_url": "http://other.example/x"})["verdict"] == "BLOCK"
    r = verdict({"primary_text": "Up to 15% off", "landing_text": "New rings, 10% off"})
    assert any(f["check"] == "landing offer match" for f in r["findings"])
    (tmp_path / "api_versions.json").write_text(json.dumps({"pin": {"status": "BLOCK", "reason": "v24.0 expired", "newest": "v25.0"}}))
    (tmp_path / "deprecations.json").write_text(json.dumps([{"names": ["poll_spec"]}]))
    monkeypatch.setattr(cc, "META_DOCS", tmp_path)
    pl = {"op": "create_ad", "body": {"status": "ACTIVE", "poll_spec": {}, "creative": {"url_tags": "utm_source=a&utm_medium=b&utm_campaign=c&utm_content=d"}}}
    found = {f["check"]: f["status"] for f in verdict({"primary_text": "Rings", "payload": pl})["findings"]}
    assert found["api version"] == "BLOCK" and found["api deprecated name"] == "WARN" and found["control mode"] == "BLOCK"
    camp = {"op": "create_campaign", "body": {"status": "PAUSED"}}
    assert any(f["check"] == "api special ad categories" for f in verdict({"primary_text": "x", "payload": camp})["findings"])


# ---- card compiler ---------------------------------------------------------------------------------------------
def test_source_headers_follow_the_contract(tmp_path):
    d = tmp_path / "10-MCR-paid-social-creative"
    d.mkdir()
    (d / "MCR_2026-03-14_a_hooks.md").write_text("---\nurl: https://www.youtube.com/watch?v=x\nrights: public_reference\n"
                                                 "why: hook rate thresholds by placement\nmodules: [MCR, MEA]\ntier: 1\n---\nbody", encoding="utf-8")
    (d / "MCR_nodate_b_ideas.md").write_text("Header.\nurl:\nrights: public_reference\nwhy: x\n", encoding="utf-8")
    (d / "inline.md").write_text("intro\nHeader. url: https://blog.example/p rights: owned why: thresholds modules: [MKT]\n", encoding="utf-8")
    p = tmp_path / "01-PRD-product-research"
    p.mkdir()
    (p / "PRD_2025-01-01_c_dropshipping-winners.md").write_text("---\nurl: https://x.example\nrights: public_reference\nwhy: y\nmode: new_product\n---\n", encoding="utf-8")
    s = {Path(x.path).name: x for x in comp.register(tmp_path)}
    a = s["MCR_2026-03-14_a_hooks.md"]
    assert a.tier_cap == 3 and any("platform primary" in r for r in a.reasons) and a.header["modules"] == ["MCR", "MEA"]
    assert any("url empty" in r for r in s["MCR_nodate_b_ideas.md"].reasons)
    assert any("retired module code" in r for r in s["inline.md"].reasons) and s["inline.md"].header["rights"] == "owned"
    assert s["PRD_2025-01-01_c_dropshipping-winners.md"].status == "skip"


def test_cards_must_be_original_and_sized(tmp_path):
    src = tmp_path / "MCR_2026-01-01_a_t.md"
    text = "---\nurl: https://www.youtube.com/watch?v=y\nrights: licensed\nwhy: w\ntier: 3\n---\n" + LONG
    src.write_text(text, encoding="utf-8")
    ok = card(1, body=("Give a new ad seventy two hours before any verdict: Meta back-fills late purchases onto the click "
                       "day so early cost per purchase reads high. Judge it against this account's trailing week, never an "
                       "outside benchmark, and only when the gap survives once those late purchases land. ") * 2,
              source={"kind": "drive_library", "title": "t", "file": str(src)})
    copy = card(2, source={"kind": "drive_library", "title": "t", "file": str(src)})
    short = card(3, body="Too short to be a card.", source={"kind": "drive_library", "title": "t"})
    quote = dict(ok, id="MB-EO-0004", source={**ok["source"], "quote": "late conversions"})
    inflated = dict(ok, id="MB-EO-0005", authority_tier=1)
    f = tmp_path / "cards.jsonl"
    f.write_text("".join(json.dumps(c) + "\n" for c in (ok, copy, short, quote, inflated)), encoding="utf-8")
    rows = {r["id"]: r for r in comp.check(f, None, date(2026, 11, 25))["rows"]}
    assert rows["MB-EO-0001"]["status"] in ("OK", "WARN")
    assert any("copies" in e for e in rows["MB-EO-0002"]["errors"])
    assert any("words" in e for e in rows["MB-EO-0003"]["errors"])
    assert any("quotes" in e for e in rows["MB-EO-0004"]["errors"])
    assert any("authority 1" in e for e in rows["MB-EO-0005"]["errors"])


def test_validators_stop_a_ticket_on_a_compliance_block():
    import importlib.util
    spec = importlib.util.spec_from_file_location("validators", Path(__file__).resolve().parents[2] / "agents/d2c-meta-media-buyer/validators.py")
    v = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v)
    brain = {**BRAND, "guardrails": {"max_daily_spend": 50000}}
    bad = {"ticket_id": "T1", "action": "launch_test", "ad": {"primary_text": "Are you over 50? Flat 40% off", "landing_url": URL}}
    r = v.run_all(bad, brain, "PASS", calendar=CAL)
    c = next(x for x in r["checks"] if x["rule"] == "R21-22 compliance")
    assert r["verdict"] == "BLOCK" and c["status"] == "BLOCK" and "PA-1" in c["reason"]
    good = {"ticket_id": "T2", "action": "launch_test", "ad": {"primary_text": "18K BIS hallmarked gold rings", "landing_url": URL}}
    assert next(x for x in v.run_all(good, brain, "PASS", calendar=CAL)["checks"] if x["rule"] == "R21-22 compliance")["status"] == "PASS"
