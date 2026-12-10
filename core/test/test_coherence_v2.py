"""Coherence v2 (PRD 21, T8): model meaning check with quotes, baseline once, new ads only, no compute on read.

No real model or page is ever reached: the model is an injected caller, pages come from an injected http."""

from __future__ import annotations

import csv
import json
import sys
import types
from pathlib import Path

import pytest

from core.console import desk_routes
from core.engine import coherence

PAGE_HTML = """<html><head><title>Gold Chain | Example Store</title></head><body>
<h1>Classic Gold Chain</h1>
<p>Classic gold chain in 18K hallmarked gold. Price Rs 24,999. Free shipping across India. Lifetime exchange.</p>
<p>Handcrafted in our workshop. Rated 4.8 by customers. Cash on delivery available. Easy 15 day returns.</p>
<p>Pair it with our pendants. Each piece ships in a gift box with a certificate of authenticity.</p>
</body></html>"""

CREATIVE_COLS = ["ad_id", "ad_name", "campaign_name", "creative_id", "format", "headline", "primary_text", "description",
                 "destination_url", "carousel_card_urls", "thumbnail_url"]


def _brand(root: Path, rows: list[dict], spend: dict[str, float]) -> Path:
    (root / "meta").mkdir(parents=True, exist_ok=True)
    with (root / "meta" / "creatives.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CREATIVE_COLS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in CREATIVE_COLS})
    with (root / "meta" / "ads.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ad_id", "ad_name", "spend_2026_01_01_to_2026_12_01"])
        for r in rows:
            w.writerow([r["ad_id"], r.get("ad_name", ""), spend.get(r["ad_id"], 0)])
    return root


def _rows():
    return [
        {"ad_id": "a1", "ad_name": "Chain offer", "campaign_name": "TOF", "creative_id": "c1", "format": "single_image",
         "headline": "Flat Rs 2,000 off today", "primary_text": "Classic gold chain in 18K hallmarked gold.",
         "destination_url": "https://shop.example.com/products/classic-chain?utm_source=meta&utm_medium=ads",
         "thumbnail_url": "https://cdn.example.com/t1.jpg"},
        # same copy and page as a1 under another creative id: checked once, result reused
        {"ad_id": "a2", "ad_name": "Chain offer copy", "campaign_name": "TOF", "creative_id": "c2", "format": "single_image",
         "headline": "Flat Rs 2,000 off today", "primary_text": "Classic gold chain in 18K hallmarked gold.",
         "destination_url": "https://shop.example.com/products/classic-chain?utm_source=meta&utm_campaign=x"},
        # an old ad with no copy: skipped with a note, never sent to the model
        {"ad_id": "a3", "ad_name": "August video", "campaign_name": "TOF", "creative_id": "c3", "format": "video",
         "destination_url": "https://shop.example.com/products/classic-chain"},
        # never spent: not in the baseline
        {"ad_id": "a4", "ad_name": "Draft", "campaign_name": "TOF", "creative_id": "c4", "format": "single_image",
         "headline": "New pendants", "destination_url": "https://shop.example.com/products/classic-chain"},
    ]


def _http(calls: list):
    def http(method, url, headers, body, timeout):
        calls.append((method, url, dict(headers or {})))
        if url.startswith("https://shop.example.com/"):
            return 200, PAGE_HTML.encode("utf-8")
        return 404, b""
    return http


def _caller(issues: list[dict], log: list):
    def caller(system, prompt):
        log.append(prompt)
        assert "Writing style is never an issue" in system
        return json.dumps({"verdict": "mismatch" if issues else "aligned", "issues": issues, "note": "checked"})
    return caller


OFFER_ISSUE = {"kind": "offer", "severity": "high", "ad_quote": "Flat Rs 2,000 off today",
               "page_quote": "Price Rs 24,999", "explanation": "The ad promises Rs 2,000 off but the page shows no discount.",
               "fix": "Show the offer on the page or change the ad."}


@pytest.fixture(autouse=True)
def _no_board(monkeypatch):
    """A stand-in board so tests see what would be posted (Builder A owns the real one)."""
    posted: list[dict] = []
    mod = types.ModuleType("core.orchestrator.board")

    def post_card(root, **kw):
        posted.append(kw)
        return {"id": f"card_{len(posted)}", **kw}

    mod.post_card = post_card
    monkeypatch.setitem(sys.modules, "core.orchestrator.board", mod)
    import core.orchestrator as orch
    monkeypatch.setattr(orch, "board", mod, raising=False)
    return posted


def test_parse_verdict_keeps_only_quoted_issues_and_drops_house_style():
    ad = "Headline: Flat Rs 2,000 off today\nPrimary text: Classic gold chain — 18K gold."
    page = "Classic Gold Chain. Price Rs 24,999. Free shipping."
    text = "```json\n" + json.dumps({"verdict": "mismatch", "issues": [
        OFFER_ISSUE,
        {"kind": "price", "severity": "high", "ad_quote": "Rs 1,999 only", "page_quote": "Price Rs 24,999",
         "explanation": "Made-up quote.", "fix": "x"},
        {"kind": "other", "severity": "low", "ad_quote": "Classic gold chain", "page_quote": "Classic Gold Chain",
         "explanation": "The ad uses an em dash, against house style.", "fix": "Remove the dash."},
        {"kind": "vibes", "severity": "low", "ad_quote": "Flat", "page_quote": "Price", "explanation": "x", "fix": "x"},
    ]}) + "\n```"
    res = coherence.parse_verdict(text, ad, page)
    assert res["ok"] and res["verdict"] == "mismatch"
    assert [i["kind"] for i in res["issues"]] == ["offer"]
    assert res["dropped"] == {"unquoted": 1, "style": 1, "malformed": 1}
    # a mismatch with nothing verifiable left is not reported as aligned
    only_bad = json.dumps({"verdict": "mismatch", "issues": [OFFER_ISSUE | {"ad_quote": "not in the ad"}]})
    res2 = coherence.parse_verdict(only_bad, ad, page)
    assert res2["issues"] == [] and res2["verdict"] == "cannot_tell"
    assert coherence.parse_verdict("no json here", ad, page)["ok"] is False
    assert coherence.parse_verdict('{"verdict": "great"}', ad, page)["ok"] is False


def test_baseline_checks_spent_ads_once_skips_no_copy_and_posts_cards(tmp_path, _no_board):
    root = _brand(tmp_path / "brand", _rows(), {"a1": 5000, "a2": 300, "a3": 900})
    calls, prompts = [], []
    res = coherence.run_check(root, scope="baseline", caller=_caller([OFFER_ISSUE], prompts), http=_http(calls))
    assert res["ok"] is True
    # a1 checked by the model; a2 has the same content hash: reused, no second model call; a3 skipped; a4 never spent
    assert res["model_calls"] == 1 and res["reused"] == 1 and res["skipped"] == 1
    assert len(prompts) == 1 and "products/classic-chain" in prompts[0] and "single product page" in prompts[0]
    assert "<data" in prompts[0]
    # the landing page was read once, without tracking parameters
    page_gets = [c for c in calls if c[1].startswith("https://shop.example.com/")]
    assert len(page_gets) == 1 and "utm_" not in page_gets[0][1]

    st = json.loads((root / "outputs" / "coherence" / "state.json").read_text(encoding="utf-8"))
    assert st["version"] == 2 and st["baseline"]["status"] == "done"
    assert st["units"]["c3"]["result"] == "skipped" and "no ad copy" in st["units"]["c3"]["note"].lower()
    assert "c4" not in st["units"]
    assert len(st["flags"]) == 1
    f = st["flags"][0]
    assert f["ad_quote"] == "Flat Rs 2,000 off today" and f["page_quote"] == "Price Rs 24,999"
    assert set(f["ad_ids"]) == {"a1", "a2"} and f["thumbnail_url"] == "https://cdn.example.com/t1.jpg"
    assert f["page_type"] == "product" and f["status"] == "open"
    # the real mismatch went to the board as a coherence fix
    assert len(_no_board) == 1 and _no_board[0]["kind"] == "coherence_fix" and _no_board[0]["agent"] == "coherence"
    assert f["board_card_id"] == "card_1"

    # a second baseline run has nothing left to do: no model call, no new card
    prompts.clear()
    again = coherence.run_check(root, scope="auto", caller=_caller([OFFER_ISSUE], prompts), http=_http([]))
    assert again["model_calls"] == 0 and prompts == [] and len(_no_board) == 1


def test_check_new_only_checks_given_creatives_even_unspent(tmp_path, _no_board):
    root = _brand(tmp_path / "brand", _rows(), {"a1": 5000})
    prompts = []
    res = coherence.check_new(root, ["c4"], background=False, caller=_caller([], prompts), http=_http([]))
    assert res["ok"] and res["model_calls"] == 1 and res["flags"] == 0
    st = json.loads((root / "outputs" / "coherence" / "state.json").read_text(encoding="utf-8"))
    assert list(st["units"]) == ["c4"] and st["units"]["c4"]["result"] == "aligned"
    assert st["baseline"]["status"] == "not_started"   # a new-ads check does not count as the baseline
    # creative rows passed straight from the sync (not yet in creatives.csv) work too
    extra = [{"ad_id": "a9", "creative_id": "c9", "ad_name": "Fresh", "headline": "Classic gold chain",
              "destination_url": "https://shop.example.com/products/classic-chain"}]
    res2 = coherence.check_new(root, ["c9"], creatives=extra, background=False, caller=_caller([], prompts),
                               http=_http([]))
    assert res2["model_calls"] == 1
    assert coherence.check_new(root, [], background=False)["checked"] == 0


def test_state_read_never_runs_a_check(tmp_path, monkeypatch):
    root = _brand(tmp_path / "brand", _rows(), {"a1": 5000})
    monkeypatch.setattr(coherence, "run_check", lambda *a, **k: pytest.fail("a read ran a check"))
    monkeypatch.setattr(coherence, "check_unit", lambda *a, **k: pytest.fail("a read called the model"))
    monkeypatch.setattr(coherence, "fetch_page", lambda *a, **k: pytest.fail("a read fetched a page"))
    st = desk_routes.handle_get(root, "desk/coherence/state", {}, {"by": "owner"})
    assert st["baseline"]["status"] == "not_started" and st["baseline"]["total"] == 1
    assert st["baseline"]["pending_model_checks"] == 1
    assert not (root / "outputs" / "coherence" / "state.json").exists()
    summ = coherence.cross_desk_summary(root)
    assert summ["coherence"]["audited"] is False and summ["coherence"]["baseline_status"] == "not_started"


def test_old_flags_are_superseded_not_deleted(tmp_path):
    root = _brand(tmp_path / "brand", _rows(), {"a1": 5000})
    d = root / "outputs" / "coherence"
    d.mkdir(parents=True)
    old = {"overall_score": 61, "updated_at": "2026-12-02T12:00:00", "pairs": [{"pair_id": "p1"}],
           "mismatches": [{"id": "mm_1", "dimension": "brand_voice_continuity", "severity": "critical",
                           "title": "Em dash in ad", "status": "open"},
                          {"id": "mm_2", "dimension": "message_scent", "severity": "high", "title": "x",
                           "status": "resolved"}]}
    (d / "state.json").write_text(json.dumps(old), encoding="utf-8")
    view = coherence.get_coherence_state(root)
    assert view["legacy"]["superseded"] is False and len(view["legacy"]["flags"]) == 2
    coherence.run_check(root, scope="baseline", caller=_caller([], []), http=_http([]))
    st = json.loads((d / "state.json").read_text(encoding="utf-8"))
    leg = st["legacy"]
    assert leg["superseded"] is True and leg["superseded_at"]
    assert {f["id"]: f["status"] for f in leg["flags"]} == {"mm_1": "superseded", "mm_2": "resolved"}
    assert json.loads((d / "v1_archive.json").read_text(encoding="utf-8")) == old   # whole old file kept


def test_resolve_and_dismiss_need_reason_and_stay_dismissed(tmp_path):
    root = _brand(tmp_path / "brand", _rows(), {"a1": 5000})
    coherence.run_check(root, scope="baseline", caller=_caller([OFFER_ISSUE], []), http=_http([]), post_cards=False)
    fid = coherence.get_coherence_state(root)["flags"][0]["id"]
    with pytest.raises(ValueError):
        desk_routes.handle_post(root, "desk/coherence/dismiss", {"flag_id": fid, "reason": ""}, {"by": "owner"})
    out = desk_routes.handle_post(root, "desk/coherence/dismiss", {"flag_id": fid, "reason": "The offer ran on the cart page"},
                                  {"by": "owner"})
    assert out["flag"]["status"] == "dismissed" and out["flag"]["dismiss_reason"].startswith("The offer")
    # the same copy and page checked again (new creative id) does not reopen it
    extra = [{"ad_id": "a8", "creative_id": "c8", "headline": "Flat Rs 2,000 off today",
              "primary_text": "Classic gold chain in 18K hallmarked gold.",
              "destination_url": "https://shop.example.com/products/classic-chain"}]
    coherence.check_new(root, ["c8"], creatives=extra, background=False, caller=_caller([OFFER_ISSUE], []), http=_http([]))
    flags = coherence.get_coherence_state(root)["flags"]
    assert len(flags) == 1 and flags[0]["status"] == "dismissed"
    with pytest.raises(ValueError):
        coherence.resolve_flag(root, "cf_missing")
    summ = coherence.cross_desk_summary(root)["coherence"]
    assert summ["open_mismatches"] == 0 and summ["dismissed_count"] == 1


def test_collection_page_is_labelled_and_no_model_means_no_flags(tmp_path, monkeypatch):
    rows = [{"ad_id": "b1", "creative_id": "d1", "headline": "Gold chains from Rs 9,999",
             "destination_url": "https://shop.example.com/collections/chains"}]
    root = _brand(tmp_path / "brand", rows, {"b1": 100})
    listing = "<html><body><h1>Chains</h1>" + "".join(
        f"<p>Chain {i} Rs {9999 + i * 1000}</p>" for i in range(12)) + "<p>" + "Gold chains for every day. " * 10 + "</p></body></html>"
    prompts = []

    def http(method, url, headers, body, timeout):
        return 200, listing.encode()
    coherence.run_check(root, scope="baseline", caller=_caller([], prompts), http=http)
    assert "collection page listing many products" in prompts[0]
    # no Claude CLI and no Gemini key: nothing is checked and the screen says why
    root2 = _brand(tmp_path / "b2", rows, {"b1": 100})
    monkeypatch.setattr(coherence, "engine_status", lambda r: {"ready": False, "why_not_ready": "nothing", "engine": "", "model": ""})
    res = coherence.run_check(root2, scope="baseline", http=http)
    assert res["ok"] is False and "No model" in res["message"]
    assert coherence.get_coherence_state(root2)["flags"] == []


def test_gemini_key_goes_in_a_header(tmp_path):
    root = tmp_path / "brand"
    root.mkdir()
    (root / ".env").write_text("GEMINI_API_KEY=gem-secret-123456\n", encoding="utf-8")
    seen = []

    def http(method, url, headers, body, timeout):
        seen.append((url, headers))
        return 200, json.dumps({"candidates": [{"content": {"parts": [{"text": '{"verdict":"aligned","issues":[]}'}]}}]}).encode()
    text, err = coherence._call_gemini(root, "gemini-flash-latest", "sys", "prompt", http=http)
    assert err is None and "aligned" in text
    url, headers = seen[0]
    assert "gem-secret" not in url and "key=" not in url and headers["x-goog-api-key"] == "gem-secret-123456"


def test_claude_on_plan_gets_json_schema_and_no_api_key(tmp_path, monkeypatch):
    root = tmp_path / "brand"
    root.mkdir()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-pass")
    seen = {}

    def runner(argv, **kw):
        seen["argv"], seen["env"] = argv, kw.get("env") or {}
        return types.SimpleNamespace(stdout=json.dumps({"result": "", "structured_output": {"verdict": "aligned", "issues": []}}),
                                     stderr="", returncode=0)
    from core.act import mcp_runner
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: "claude")
    text, err = coherence._call_claude(root, "claude-sonnet-5-5", "sys", "prompt", runner=runner)
    assert err is None and json.loads(text)["verdict"] == "aligned"
    assert "--json-schema" in seen["argv"] and "claude-sonnet-5-5" in seen["argv"]
    assert "ANTHROPIC_API_KEY" not in seen["env"]


def test_routes_registered_and_check_route_validates(tmp_path):
    root = _brand(tmp_path / "brand", _rows(), {"a1": 5000})
    desk_routes.load()
    for p in ("desk/coherence/check", "desk/coherence/run", "desk/coherence/resolve", "desk/coherence/dismiss",
              "desk/coherence/settings", "desk/coherence/event", "desk/scrapers/save"):
        assert p in desk_routes.POST, p
    assert "desk/coherence/pair" not in desk_routes.POST   # the word-match pair checker is gone
    assert getattr(desk_routes.GET["desk/coherence/state"], "nocache", False) is True
    with pytest.raises(ValueError):
        desk_routes.handle_post(root, "desk/coherence/check", {"scope": "nightly"}, {"by": "owner"})
    with pytest.raises(ValueError):
        desk_routes.handle_post(root, "desk/coherence/check", {"scope": "new"}, {"by": "owner"})
    with pytest.raises(ValueError):
        desk_routes.handle_post(root, "desk/coherence/settings", {"engine": "gpt"}, {"by": "owner"})
