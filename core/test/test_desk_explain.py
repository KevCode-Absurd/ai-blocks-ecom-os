"""Explain with AI and the creative tagging gate (core/console/explain.py), on the small synthetic brand from
test_desk_insights.py. Claude and Gemini are never called: a fake runner stands in for claude -p and fake labellers for
Gemini. Nothing here touches the safe test brand or the live brand."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import trace
from core.console import desk_routes, explain, insights
from core.test.test_desk_insights import _brand


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    insights.clear_cache()
    monkeypatch.setattr(trace, "budget_gate", lambda root, what: None)
    explain.JOB.update(state="idle", failed=[])
    yield
    insights.clear_cache()


class Runner:
    """claude -p stand-in: answers in turn, records each call's argv and environment."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append({"argv": argv, "env": kw.get("env") or {}})
        text = self.answers.pop(0) if self.answers else "Nothing to add."
        out = {"result": text, "is_error": False, "total_cost_usd": 0.01,
               "usage": {"input_tokens": 3, "cache_read_input_tokens": 2000, "output_tokens": 150}}
        return SimpleNamespace(stdout=json.dumps(out), stderr="", returncode=0)


# ------------------------------------------------------------------ the number check

def test_numbers_in_reads_rupees_lakh_k_ratios_and_percents():
    got = {n["raw"]: (n["value"], n["unit"]) for n in explain.numbers_in("₹1.2L, ₹42k, 2.4×, 3x, 38%, ₹1,20,000 and 7 days")}
    assert got["₹1.2L"] == (120000.0, "money") and got["₹42k"] == (42000.0, "money")
    assert got["2.4×"] == (2.4, "ratio") and got["3x"] == (3.0, "ratio") and got["38%"] == (38.0, "pct")
    assert got["₹1,20,000"] == (120000.0, "money") and got["7"] == (7.0, "plain")


def test_verify_keeps_rounded_numbers_and_drops_made_up_ones():
    facts = {"totals": {"spend": 296388, "roas": 2.53}, "window": {"from": "2026-10-30", "to": "2026-11-28"},
             "section": {"findings": [{"text": "Instagram feed: 4.04× ROAS on 20% of spend", "share_spend": 0.196, "effect_week_inr": 7550}]}}
    v = explain.verify("You spent ₹2.96L at 2.5× ROAS over 30 days. Instagram feed earns 4.04× on 20% of spend. "
                       "Cutting reels saves about ₹7.6k a week. Reels made ₹9.9L more than last month. ROAS rose 41%.", facts)
    assert len(v["kept"]) == 3 and [d["bad"] for d in v["dropped"]] == [["₹9.9L"], ["41%"]]
    assert explain.verify("Since 28 Nov it holds.", facts)["dropped"] == []          # a date the facts hold is not a number
    assert explain.verify("Since 12 Mar it holds.", facts)["dropped"]                # one they do not hold is


def test_verify_strips_markdown_and_list_marks():
    assert explain.sentences("- **Good:** it works.\n- Bad: it does not.") == ["Good: it works.", "Bad: it does not."]


# ------------------------------------------------------------------ explain

def test_explain_runs_once_then_comes_from_the_cache(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    f = explain.build_facts(root, "101", "section", "placements")
    good = f["section"]["findings"][0]["text"] if f["section"]["findings"] else f["section"]["takeaway"]
    run = Runner(good + " Keep going.")
    r = explain.explain(root, "101", "section", "placements", runner=run)
    assert r["text"] and not r["cached"] and r["model"] == "claude-sonnet-5-5" and r["dropped"] == 0
    assert r["tokens_in"] == 2003 and r["tokens_out"] == 150                       # cache reads count as input
    argv = run.calls[0]["argv"]
    assert "--tools" in argv and argv[argv.index("--tools") + 1] == "" and "--strict-mcp-config" in argv
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk" and argv[argv.index("--model") + 1] == "claude-sonnet-5-5"
    assert "ANTHROPIC_API_KEY" not in run.calls[0]["env"]                         # the owner's plan, never a key
    again = explain.explain(root, "101", "section", "placements", runner=run)
    assert again["cached"] and again["text"] == r["text"] and len(run.calls) == 1
    cache = json.loads((root / "outputs" / "desk" / "explain_cache.json").read_text(encoding="utf-8"))
    assert len(cache) == 1
    explain.explain(root, "101", "section", "placements", fresh=True, runner=run)
    assert len(run.calls) == 2


def test_explain_retries_once_with_a_stricter_prompt_when_numbers_are_made_up(tmp_path):
    root = _brand(tmp_path)
    f = explain.build_facts(root, "account", "account")
    real = f"Spend was {insights._inr(f['totals']['spend'])}."
    run = Runner("It made ₹99.9L. ROAS hit 77×. Sales rose 333%.", real + " Hold the budget.")
    r = explain.explain(root, "account", "account", runner=run)
    assert len(run.calls) == 2 and r["retried"] and r["dropped"] == 0 and r["text"].startswith("Spend was")
    sys2 = run.calls[1]["argv"][run.calls[1]["argv"].index("--system-prompt") + 1]
    assert "not in FACTS" in sys2 and "₹99.9L" in sys2


def test_explain_shows_nothing_when_every_sentence_is_made_up(tmp_path):
    root = _brand(tmp_path)
    r = explain.explain(root, "account", "account", runner=Runner("It made ₹99.9L.", "It made ₹88.8L."))
    assert r["text"] == "" and r["error"] and not (root / "outputs" / "desk" / "explain_cache.json").exists()


def test_facts_for_a_section_a_brief_and_bad_input(tmp_path):
    root = _brand(tmp_path)
    s = explain.build_facts(root, "101", "section", "placements")
    assert s["section"]["id"] == "placements" and "sections" not in s and s["totals"]
    b = explain.build_facts(root, "101", "brief")
    assert b["brief_lines"] and len(b["sections"]) == 8
    assert explain.build_facts(root, "101", "account")["scope"] == "account"
    w = explain.build_facts(root, "101", "section", "copy", "2026-06-01", "2026-06-30")
    assert w["window"] == {"from": "2026-06-01", "to": "2026-06-30"}
    with pytest.raises(ValueError):
        explain.build_facts(root, "101", "section", "nope")
    with pytest.raises(ValueError):
        explain.build_facts(root, "101", "essay")
    assert len(json.dumps(explain.build_facts(root, "account", "account"), ensure_ascii=False)) < 14000


def test_routes_and_roles():
    desk_routes.load()
    assert desk_routes.POST["desk/explain"]["role"] == "editor"
    assert desk_routes.POST["desk/creative_tags/run"] == {"fn": explain._route_run, "role": "owner", "write": True}
    assert getattr(desk_routes.GET["desk/creative_tags/progress"], "nocache", False)
    for p in ("desk/creative_tags/status", "desk/analysis/scopes", "desk/analysis/examples", "desk/creative/thumb"):
        assert p in desk_routes.GET


# ------------------------------------------------------------------ creative tagging

def _library(root: Path, ad: str = "302") -> None:
    lib = root / "creative_library"
    (lib / "media" / "assets").mkdir(parents=True)
    (lib / "media" / "assets" / "abc123.jpg").write_bytes(b"\xff\xd8\xff fake jpeg")
    (lib / "manifest.csv").write_text(f"ad_id,local_files,poster_files,dpa_preview_files\n{ad},media/assets/abc123.jpg,,\n", encoding="utf-8")


def test_status_says_why_ads_are_untagged(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    monkeypatch.setattr(insights, "gemini_key_present", lambda r=None: False)
    st = explain.status(root)
    assert st["key_present"] is False and st["needs"] == "key" and "GEMINI_API_KEY" in st["needs_line"]
    assert st["spending_ads"] >= 2 and st["untagged_spending_ads"] == st["spending_ads"] and st["untagged_spend_share"] == 1.0
    monkeypatch.setattr(insights, "gemini_key_present", lambda r=None: True)
    st = explain.status(root)
    assert st["needs"] == "media" and st["taggable_ads"] == 0 and st["no_media_ads"] == st["untagged_spending_ads"]
    _library(root)
    st = explain.status(root)
    assert st["needs"] is None and st["taggable_ads"] == 1 and st["est_cost_usd"] >= 0


def test_status_never_returns_the_key(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    (root / ".env").write_text("GEMINI_API_KEY=secret-value-123\n", encoding="utf-8")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    st = explain.status(root)
    assert st["key_present"] is True and "secret-value-123" not in json.dumps(st)


def test_run_tags_only_untagged_ads_with_media_and_rebuilds(tmp_path):
    root = _brand(tmp_path)
    _library(root)
    seen, rebuilt = [], []
    v1 = lambda p: (seen.append(("v1", p.name)) or {"angle": "craft_quality", "hook_type": "product_closeup"},
                    {"promptTokenCount": 2000, "candidatesTokenCount": 400})
    v2 = lambda p: seen.append(("v2", p.name)) or {"shot_type": "flat_lay"}
    out = explain.run(root, 5, background=False, key="k", label_v1=v1, label_v2=v2,
                      rebuild=lambda r: rebuilt.append(r) or {"ok": True, "rows": 2, "labelled": 1})
    assert out["state"] == "done" and out["ads"] == 1 and out["assets_done"] == 1 and not out["failed"]
    assert seen == [("v1", "abc123.jpg"), ("v2", "abc123.jpg")] and rebuilt == [root]
    t1 = json.loads((root / "creative_library" / "tags" / "abc123.json").read_text(encoding="utf-8"))
    t2 = json.loads((root / "creative_library" / "tags_v2" / "abc123.json").read_text(encoding="utf-8"))
    assert t1["angle"] == "craft_quality" and t2["shot_type"] == "flat_lay" and t2["_asset"] == "abc123"
    assert explain.progress()["message"].startswith("Tagged 1 of 1")
    with pytest.raises(ValueError):
        explain.run(root, 0, key="k", label_v1=v1, label_v2=v2)
    with pytest.raises(ValueError):
        explain.run(root, 41, key="k", label_v1=v1, label_v2=v2)


def test_run_rebuilds_ad_elements_for_real(tmp_path):
    root = _brand(tmp_path)
    _library(root)
    explain.run(root, 5, background=False, key="k",
                label_v1=lambda p: ({"angle": "craft_quality", "hook_type": "product_closeup"}, {}),
                label_v2=lambda p: {"shot_type": "flat_lay"})
    assert explain.progress()["rebuilt"]["ok"], explain.progress()
    from core.console import api
    con = api._ro(root)
    try:
        row = con.execute("SELECT el_angle, el_v2_shot_type FROM main.ad_elements WHERE ad_id = '302'").fetchone()
    finally:
        con.close()
    assert row == ("craft_quality", "flat_lay")


def test_a_failed_label_is_listed_and_the_rest_go_on(tmp_path):
    root = _brand(tmp_path)
    _library(root)

    def boom(p):
        raise RuntimeError("quota")
    out = explain.run(root, 5, background=False, key="k", label_v1=boom, label_v2=lambda p: {},
                      rebuild=lambda r: {"ok": True})
    assert out["state"] == "done" and out["failed"][0]["error"].startswith("RuntimeError: quota")


def test_run_without_media_or_key_says_what_it_needs(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    monkeypatch.setattr(explain, "gemini_key", lambda r: None)
    with pytest.raises(ValueError, match="Gemini key"):
        explain.run(root, 5)
    monkeypatch.setattr(explain, "gemini_key", lambda r: "k")
    with pytest.raises(ValueError, match="saved on this computer"):
        explain.run(root, 5, key="k", label_v1=lambda p: ({}, {}), label_v2=lambda p: {})


# ------------------------------------------------------------------ the screen's helpers

def test_scopes_examples_and_thumbs(tmp_path):
    root = _brand(tmp_path)
    sc = desk_routes.handle_get(root, "desk/analysis/scopes", {}, {})
    assert {x["id"] for x in sc["items"]} >= {"101", "102"} and sc["items"][0]["last"] == sc["as_of"]
    assert [x["id"] for x in desk_routes.handle_get(root, "desk/analysis/scopes", {"q": "rings"}, {})["items"]] in ([], ["101"])
    _library(root, ad="301")
    img = root / "outputs" / "report" / "img"
    img.mkdir(parents=True)
    (img / "302.jpg").write_bytes(b"\xff\xd8\xff report")
    ex = desk_routes.handle_get(root, "desk/analysis/examples", {"scope": "101", "early": "1"}, {})
    thumbs = [t for v in ex["items"].values() for t in v]
    assert all(t["thumb"].startswith("/api/desk/") for t in thumbs)
    b, typ, name = desk_routes.handle_get(root, "desk/creative/thumb", {"id": "301"}, {})
    assert typ == "image/jpeg" and b.startswith(b"\xff\xd8")
    with pytest.raises(ValueError):
        desk_routes.handle_get(root, "desk/creative/thumb", {"id": "../x"}, {})


def test_status_on_the_test_brand_reads_only():
    if not Path("C:/aib/brand-test/warehouse.duckdb").exists():
        return
    st = explain.status(Path("C:/aib/brand-test"))
    assert st["spending_ads"] > 0 and 0 <= st["untagged_spend_share"] <= 1
    assert set(st) >= {"key_present", "tagged_ads", "untagged_spending_ads", "untagged_spend_share", "est_cost_usd"}
    assert os.environ.get("GEMINI_API_KEY", "x") not in json.dumps(st) or not os.environ.get("GEMINI_API_KEY")
