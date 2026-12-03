"""A brand's own currency in the console (T11.1): the brand route returns it, the shared Python helper formats it, and
the UI's one formatter (lib.js UI.fmt) reads it the same way. INR brands keep lakh and crore exactly as before."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import date
from pathlib import Path

import duckdb
import pytest

from core.console import api, explain
from core.engine import pacing
from core.engine.currency import brand_currency, fmt_money, symbol

REPO = Path(__file__).resolve().parents[2]
UI = REPO / "core" / "console" / "ui"
NODE = shutil.which("node")


def _brand(tmp_path, *, brain: str | None = None, workspace: str | None = None, founder: str | None = None,
           warehouse: bool = False) -> Path:
    root = tmp_path / "brand-x"
    root.mkdir()
    if brain is not None:
        (root / "brand_brain.json").write_text(json.dumps({"identity": {"brand_name": "Brand X", "currency": brain}}),
                                               encoding="utf-8")
    if workspace is not None:
        (root / "workspace.yaml").write_text(f"name: Brand X\ncurrency: {workspace}\n", encoding="utf-8")
    if founder is not None:
        (root / "founder.yaml").write_text(f"founder_mode: false\ncurrency: {founder}\n", encoding="utf-8")
    if warehouse:
        con = duckdb.connect(str(root / "warehouse.duckdb"))
        con.execute("CREATE TABLE meta_daily_insights (date DATE, level VARCHAR, spend DOUBLE)")
        con.execute("INSERT INTO meta_daily_insights VALUES ('2026-11-01', 'account', 100), ('2026-11-30', 'account', 120)")
        con.execute("CREATE TABLE orders_enriched (order_date DATE, margin_mode VARCHAR)")
        con.execute("INSERT INTO orders_enriched VALUES ('2026-11-30', 'POAS_EXACT')")
        con.close()
    return root


# ------------------------------------------------------------------ the brand route

def test_brand_route_returns_the_brand_brains_currency_with_a_warehouse(tmp_path):
    root = _brand(tmp_path, brain="USD", workspace="INR", warehouse=True)
    b = api.brand(root)
    assert b["currency"] == "USD"                       # brand brain wins over workspace.yaml
    assert b["data_to"] == "2026-11-30" and "no_data" not in b


def test_brand_route_new_brand_without_warehouse(tmp_path):
    assert api.brand(_brand(tmp_path, brain="usd"))["currency"] == "USD"


def test_brand_route_inr_unchanged(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    assert api.brand(_brand(a, warehouse=True))["currency"] == "INR"            # nothing on file: INR, as before
    assert api.brand(_brand(b, brain="INR", warehouse=True))["currency"] == "INR"


def test_currency_order_brain_then_workspace_then_founder_then_inr(tmp_path):
    for i, (kw, want) in enumerate([({"brain": "GBP", "workspace": "USD", "founder": "EUR"}, "GBP"),
                                    ({"workspace": "USD", "founder": "EUR"}, "USD"),
                                    ({"founder": "EUR"}, "EUR"),
                                    ({}, "INR"),
                                    ({"brain": "", "workspace": "CAD"}, "CAD")]):
        d = tmp_path / str(i)
        d.mkdir()
        assert brand_currency(_brand(d, **kw)) == want, kw


# ------------------------------------------------------------------ the Python helper

def test_fmt_money_usd_reads_in_thousand_and_million():
    assert fmt_money(1234567.8, "USD") == "$1.2M"
    assert fmt_money(45200, "USD") == "$45,200"
    assert fmt_money(123456, "USD") == "$123K"
    assert fmt_money(3.4e9, "USD") == "$3.4B"
    assert fmt_money(1234567.8, "USD", compact=False) == "$1,234,568"
    assert fmt_money(-42000, "USD") == "−$42,000"
    assert fmt_money(1800, "USD", sign=True) == "+$1,800"
    assert fmt_money(500, "AED") == "AED 500"
    assert symbol("USD") == "$" and symbol("XYZ") == "XYZ "


def test_fmt_money_inr_keeps_lakh_and_crore():
    assert fmt_money(1234567.8, "INR") == "₹12.3L"
    assert fmt_money(45200, "INR") == "₹45,200"
    assert fmt_money(34_000_000, "INR") == "₹3.4Cr"
    assert fmt_money(1234567, "INR", compact=False) == "₹12,34,567"
    assert fmt_money(-180000, "INR", sign=True) == "−₹1.8L"
    assert fmt_money(None, "INR") == "–" and fmt_money("x", "USD") == "–"


def test_pacing_text_uses_the_brand_symbol():
    sp = {"state": "over", "days_left": 10, "run_rate_day": 1000, "need_day": 800, "projected": 40000, "target": 35000,
          "gap_pct": 0.14, "to_date": 20000}
    usd = pacing.proposals(sp, {}, "2026-11", date(2026, 11, 20), "$")[0]["why"]
    inr = pacing.proposals(sp, {}, "2026-11", date(2026, 11, 20))[0]["why"]
    assert "$40,000" in usd and "₹" not in usd
    assert "₹40,000" in inr


def test_explain_reads_dollar_amounts_and_asks_in_the_brands_currency(tmp_path):
    vals = [(n["value"], n["unit"]) for n in explain.numbers_in("Spent $1.2M for US$45,200 at 3.4x")]
    assert vals == [(1_200_000.0, "money"), (45_200.0, "money"), (3.4, "ratio")]
    assert explain._system(_brand(tmp_path, brain="USD")) != explain.SYSTEM   # noqa: SLF001
    assert "$7.6K" in explain._system(tmp_path / "brand-x")                    # noqa: SLF001
    d = tmp_path / "inr"
    d.mkdir()
    assert explain._system(_brand(d)) == explain.SYSTEM                       # noqa: SLF001


# ------------------------------------------------------------------ the UI formatter (lib.js), when node is installed

_JS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");
const a = src.indexOf('  const MINUS = "−";'), b = src.indexOf("  const dates = {");
if (a < 0 || b < a) throw new Error("formatter block not found in lib.js");
const fmt = new Function(src.slice(a, b) + "\nreturn fmt;")();
const vals = JSON.parse(process.argv[2]);
const out = {};
for (const cur of ["INR", "USD"]) {
  fmt.setMoney({ currency: cur, numbers: "indian" });
  out[cur] = { sym: fmt.sym(), inr: vals.map((v) => fmt.inr(v)), full: vals.map((v) => fmt.inrFull(v)),
    cur: ["Next ₹ earns", "₹1.2L a month", "₹1,23,456", "₹0", "the next rupee"].map(fmt.cur) };
}
console.log(JSON.stringify(out));
"""
VALS = [1234567.8, 45200, -42000, 123456, 34_000_000, 999, 0]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_ui_formatter_matches_the_python_helper():
    r = subprocess.run([NODE, "-e", _JS, str(UI / "lib.js"), json.dumps(VALS)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    for cur in ("INR", "USD"):
        assert out[cur]["inr"] == [fmt_money(v, cur) for v in VALS], cur
        assert out[cur]["full"] == [fmt_money(v, cur, compact=False) for v in VALS], cur
    assert out["USD"]["sym"] == "$" and out["USD"]["inr"][0] == "$1.2M"
    assert out["INR"]["inr"][:2] == ["₹12.3L", "₹45,200"]                   # INR exactly as before
    assert out["INR"]["cur"] == ["Next ₹ earns", "₹1.2L a month", "₹1,23,456", "₹0", "the next rupee"]
    assert out["USD"]["cur"] == ["Next $ earns", "$120K a month", "$123,456", "$0", "the next dollar"]


CHANGED_JS = ["lib.js", "kit.js", "screens/budget.js", "screens/simulator.js", "screens/costs.js", "screens/actions.js",
              "screens/lessons.js", "screens/launch.js", "screens/levers.js", "screens/profit.js", "screens/founder.js",
              "screens/today.js", "screens/coherence.js"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
@pytest.mark.parametrize("name", CHANGED_JS)
def test_changed_ui_files_compile(name):
    r = subprocess.run([NODE, "--check", str(UI / name)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_ui_has_one_money_formatter():
    """kit.js no longer patches its own copy of the formatter; budget and simulator use UI.fmt."""
    kit = (UI / "kit.js").read_text(encoding="utf-8")
    assert "Object.assign(fmt, base)" not in kit and "fmt.setMoney({ numbers: P.numbers })" in kit
    for name in ("budget.js", "simulator.js"):
        js = (UI / "screens" / name).read_text(encoding="utf-8")
        assert '"₹" + trim(' not in js and "UI.fmt.inr(v, { sign })" in js
