"""Sentences the console and the pack write speak the brand's own money (core/engine/currency).

A made-up US brand (core/demo, currency USD) and the same brand set to INR are built, synced and run through the
pack's history job. The USD brand's answers and brand_brain/12_learnings.md carry no rupee sign, lakh or crore amount
or the word "rupee"; the INR brand still reads exactly the Indian way (₹, lakh, "per rupee")."""

from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import duckdb
import pytest
import yaml

from core.console import serve as console_serve
from core.demo import generate
from core.engine import currency

REPO = Path(__file__).resolve().parents[2]
TODAY = date(2026, 12, 10)

GETS = ["/api/curves", "/api/desk/analysis", "/api/desk/launch/defaults", "/api/desk/plan", "/api/desk/plan/brief",
        "/api/desk/playbooks", "/api/desk/studio/state", "/api/desk/experiments", "/api/lessons", "/api/rules",
        "/api/agent", "/api/desk/brand-brain/grounding", "/api/desk/control/flow"]
PER_CAMPAIGN = ["/api/desk/brief?id={}", "/api/desk/levers?id={}", "/api/desk/analysis?id={}"]

RUPEE = re.compile(r"₹|\brupees?\b|\blakhs?\b|\bcrores?\b|\d(?:\.\d+)?\s?(?:L|Cr)\b", re.I)


def _env() -> dict:
    """Subprocesses run this checkout's code, not another install of the pack."""
    return {**os.environ, "PYTHONPATH": str(REPO) + os.pathsep + os.environ.get("PYTHONPATH", ""),
            "PYTHONIOENCODING": "utf-8"}


def _build(tmp: Path, cur: str) -> Path:
    root = tmp / "clients" / "sample-card-co"
    generate.write_example(root)
    spec_p = root / "demo_spec.yaml"
    spec = yaml.safe_load(spec_p.read_text(encoding="utf-8"))
    spec["brand"]["currency"] = cur
    spec_p.write_text(yaml.safe_dump(spec, sort_keys=False, allow_unicode=True), encoding="utf-8")
    generate.build(root, today=TODAY, sync=False)
    sync = ("import sys; from pathlib import Path; from core.engine import currency; from core.connect.sync import sync; "
            "r = Path(sys.argv[1]); currency.set_default(currency.brand_currency(r)); sync(r, no_fetch=True)")
    r = subprocess.run([sys.executable, "-c", sync, str(root)], cwd=REPO, env=_env(), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr[-2000:]
    r = subprocess.run([sys.executable, "-m", "core.orchestrator.run", str(root), "--job", "history_review"], cwd=REPO,
                       env=_env(), capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr[-2000:]
    return root


def _answers(root: Path) -> dict:
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    cids = [x[0] for x in con.execute("SELECT campaign_id FROM raw.meta_campaign_daily GROUP BY 1 "
                                      "ORDER BY SUM(TRY_CAST(spend AS DOUBLE)) DESC").fetchall()]
    con.close()
    paths = GETS + [p.format(c) for c in cids[:2] for p in PER_CAMPAIGN]
    srv = console_serve.make_server(root, port=0, host="127.0.0.1")
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    out = {}
    try:
        for p in paths + ["POST /api/curves/plan"]:
            method, path = ("POST", p[5:]) if p.startswith("POST ") else ("GET", p)
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=300)
            conn.request(method, path, body=b"{}" if method == "POST" else None,
                         headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            body = resp.read()
            conn.close()
            assert resp.status == 200, (path, body[:300])
            out[p] = json.loads(body)
    finally:
        srv.shutdown()
        srv.server_close()
    out["brand_brain/12_learnings.md"] = (root / "brand_brain" / "12_learnings.md").read_text(encoding="utf-8")
    return out


@pytest.fixture(scope="module")
def brands(tmp_path_factory):
    """{"USD": answers, "INR": answers} for the same made-up brand in two currencies (built side by side)."""
    dirs = {c: tmp_path_factory.mktemp(f"brand_{c.lower()}") for c in ("USD", "INR")}
    with ThreadPoolExecutor(2) as ex:
        roots = dict(zip(dirs, ex.map(lambda c: _build(dirs[c], c), dirs)))
    try:
        yield {c: _answers(r) for c, r in roots.items()}
    finally:
        currency.set_default(currency.DEFAULT)   # make_server set this process's brand: leave it as other tests expect


def _strings(x, path=""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from _strings(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from _strings(v, f"{path}[{i}]")
    elif isinstance(x, str):
        yield path, x


# ------------------------------------------------------------------ a USD brand

def test_usd_brand_answers_carry_no_rupee_or_lakh(brands):
    bad = [(ep, p, m.group(0), s[max(0, m.start() - 40):m.end() + 40])
           for ep, ans in brands["USD"].items() for p, s in _strings(ans) for m in [RUPEE.search(s)] if m]
    assert not bad, "\n".join(map(str, bad[:20]))


def test_usd_brand_speaks_dollars(brands):
    a = brands["USD"]
    assert any(c["why"].startswith("The next dollar still earns") for c in a["/api/curves"]["campaigns"]
               if c.get("why", "").startswith("The next"))
    assert a["/api/desk/experiments"]["metric_label"] == "POAS (gross profit per dollar of ads)"
    assert "Ranks by $ impact" in json.dumps(a["/api/desk/control/flow"], ensure_ascii=False)
    assert "Profit per dollar of ads (POAS)" in a["brand_brain/12_learnings.md"]
    assert re.search(r"\$\d", a["brand_brain/12_learnings.md"])
    lessons = json.dumps(a["/api/lessons"], ensure_ascii=False)
    assert re.search(r"units, \$[\d,.]+K? spend", lessons), lessons[:500]


# ------------------------------------------------------------------ an INR brand reads as it always did

def test_inr_brand_still_reads_in_rupees_and_lakh(brands):
    a = brands["INR"]
    assert any(c["why"].startswith("The next rupee still earns") for c in a["/api/curves"]["campaigns"]
               if c.get("why", "").startswith("The next"))
    assert a["/api/desk/experiments"]["metric_label"] == "POAS (gross profit per rupee of ads)"
    assert "Ranks by ₹ impact" in json.dumps(a["/api/desk/control/flow"], ensure_ascii=False)
    learn = a["brand_brain/12_learnings.md"]
    assert "Profit per rupee of ads (POAS)" in learn and re.search(r"₹\d+(?:\.\d)?L\b", learn)
    assert re.search(r"units, ₹\d+\.\dL spend", json.dumps(a["/api/lessons"], ensure_ascii=False))
    assert re.search(r"on ₹\d[\d,.]*k?\b", json.dumps(a["/api/desk/levers?id={}".format(
        next(k for k in a if k.startswith("/api/desk/levers?id=")).split("=", 1)[1])], ensure_ascii=False))


def test_both_brands_say_the_same_thing_in_their_own_money(brands):
    """Same data, same sentences: only the money words differ."""
    usd = brands["USD"]["/api/desk/experiments"]["suggested"]
    inr = brands["INR"]["/api/desk/experiments"]["suggested"]
    assert [x["hypothesis"].replace("dollar", "rupee") for x in usd] == [x["hypothesis"] for x in inr]


@pytest.mark.parametrize("fn, v, old", [
    ("curves", 150000, "₹1.5L"), ("curves", 20000, "₹20K"), ("curves", 850, "₹850"),
    ("insights", 124000, "₹1.24L"), ("insights", 45700, "₹45.7k"), ("insights", -901, "-₹901"),
    ("launch", 4_600_000, "₹46L"), ("launch", 16990, "₹16,990"),
    ("goal_prefs", 250000, "₹2.5L"), ("goal_prefs", 3000, "₹3k"),
    ("cells", 20000, "₹0.2L spend"),
    ("brief", 1234567, "₹12,34,567"), ("brief", -500, "−₹500"),
    ("bias", 37_600_000, "₹3.76 crore"), ("bias", 880_000, "₹8.8 lakh"),
])
def test_inr_formatters_unchanged(fn, v, old):
    """Every formatter that learned another currency still writes INR exactly as before (the default brand)."""
    from core.alwayson import brief
    from core.console import goal_prefs, insights, launch
    from core.engine import cells
    from core.expert import bias_auditor
    from core.sim import curves
    f = {"curves": curves.rupees, "insights": insights._inr, "launch": launch._money, "goal_prefs": goal_prefs._inr,
         "brief": brief.inr, "bias": bias_auditor.lakh,
         "cells": lambda x: cells.say({"a": "x", "index": 1, "ci90_lo": 1, "ci90_hi": 1, "units": 1, "spend": x,
                                       "roas": 2}, ["a"]).split("units, ")[1].split(", ROAS")[0]}[fn]
    with currency.use("INR"):
        assert f(v) == old
    with currency.use("USD"):
        assert "₹" not in f(v) and "$" in f(v)


def test_learnings_seed_names_no_other_brands_margins(brands):
    for cur in ("USD", "INR"):
        learn = brands[cur]["brand_brain/12_learnings.md"]
        line = next(x for x in learn.splitlines() if "Margin basis:" in x)
        assert not re.search(r"chain|bracelet|\d+%", line, re.I), line


def test_learnings_seed_money_unchanged_for_inr():
    sys.path.insert(0, str(REPO / "agents" / "d2c-meta-media-buyer" / "skills" / "record-keeper" / "scripts"))
    import learnings_seed
    assert [learnings_seed.rs(x) for x in (9614, 880000, 37_600_000, -232)] == ["₹9,614", "₹8.8L", "₹3.76 Cr", "-₹232"]
    with currency.use("USD"):
        assert [learnings_seed.rs(x) for x in (9614, 880000)] == ["$9,614", "$880K"]


def test_words_reads_old_rupee_text_in_the_brands_money():
    t = "CBO 3.4× on ₹1.4L vs ABO 1.9× on ₹16,990; ≥₹5k spend, −₹232, ₹3.76 Cr; profit per rupee of ads"
    assert currency.words(t, "INR") == t
    assert currency.words(t, "USD") == ("CBO 3.4× on $140K vs ABO 1.9× on $16,990; ≥$5,000 spend, −$232, $37.6M; "
                                        "profit per dollar of ads")


def test_console_answers_in_the_shown_brands_currency(tmp_path):
    """The console sets the brand's currency for each request, and a brand switch changes it."""
    for c in ("USD", "INR"):
        d = tmp_path / c
        d.mkdir()
        (d / "workspace.yaml").write_text(f"name: B\ncurrency: {c}\n", encoding="utf-8")
        assert currency.of_root(d) == c
    (tmp_path / "USD" / "workspace.yaml").write_text("name: B\ncurrency: GBP\n", encoding="utf-8")
    os.utime(tmp_path / "USD" / "workspace.yaml", ns=(1, 1))   # a changed file is read again
    assert currency.of_root(tmp_path / "USD") == "GBP"
