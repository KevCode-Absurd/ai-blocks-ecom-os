"""PRD 22 T5-T6: the Oracle's "Early signals" tab (core/console/ui/screens/oracle.js).

Static checks (node --check, the tab is registered, the request carries the four params, nothing pulls or refreshes on
open) plus a render in Node with a tiny stand-in for UI, K and the DOM, fed a fixture shaped exactly like the PRD's
API contract: the headline sentence appears, one request per control change, and a too-few-ads answer hides the blocks
that have no data."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "console" / "ui"
ORACLE = UI / "screens" / "oracle.js"
NODE = shutil.which("node")

HEADLINE = ("In the first 3 days of a video ad, watch cost per add to cart, click-through rate and video starts per view. "
            "Together they explain 31% of which ads earn a higher ROAS over the next 28 days.")

FIXTURE = {
    "ok": True,
    "params": {"segment": "video", "target": "roas", "window": 3, "horizon": 28, "campaign_ids": []},
    "options": {
        "segments": [{"id": "all", "label": "All ads", "ads": 612, "enough": True},
                     {"id": "video", "label": "Video ads", "ads": 412, "enough": True},
                     {"id": "catalog", "label": "Catalog (DPA) ads", "ads": 12, "enough": False}],
        "targets": [{"id": "roas", "label": "ROAS", "note": "ROAS in the days after."},
                    {"id": "poas", "label": "POAS", "note": "Ranks ads like ROAS with one margin."}],
        "windows": [3, 5, 7], "horizons": [14, 28]},
    "data": {"first_day": "2023-11-01", "last_day": "2026-12-09", "ads_seen": 1214, "ads_used": 412,
             "breakeven_roas": 5.8, "min_early_spend": 300, "min_outcome_spend": 1000,
             "excluded": {"too_little_early_spend": 300, "too_little_outcome_spend": 250,
                          "outcome_window_not_complete": 40, "other_segment": 212, "other_campaign": 0}},
    "headline": {"text": HEADLINE, "features": ["cost_per_atc", "ctr", "hook_rate"], "controls": [],
                 "set": ["cost_per_atc", "ctr", "hook_rate"], "cv_r2": 0.31, "strength": "moderate"},
    "watch": [{"feature": "cost_per_atc", "label": "Cost per add to cart", "better": "lower", "unit": "inr",
               "good_below": 420, "bad_above": 1100, "good_above": None, "bad_below": None,
               "line": "Cost per add to cart under ₹420 in the first 3 days: 61% of these ads beat break-even later, against 18% above ₹1,100.",
               "quartiles": [{"q": 1, "lo": 90, "hi": 420, "ads": 103, "median_outcome_roas": 6.4, "beat_be_share": 0.61},
                             {"q": 2, "lo": 420, "hi": 700, "ads": 103, "median_outcome_roas": 5.1, "beat_be_share": 0.42},
                             {"q": 3, "lo": 700, "hi": 1100, "ads": 103, "median_outcome_roas": 4.0, "beat_be_share": 0.3},
                             {"q": 4, "lo": 1100, "hi": 4200, "ads": 103, "median_outcome_roas": 2.2, "beat_be_share": 0.18}]},
              {"feature": "ctr", "label": "Click-through rate", "better": "higher", "unit": "pct",
               "good_below": None, "bad_above": None, "good_above": 0.016, "bad_below": 0.008,
               "line": "Click-through rate above 1.6% in the first 3 days: 52% of these ads beat break-even later, against 21% at 0.8% or less.",
               "quartiles": [{"q": 1, "lo": 0.002, "hi": 0.008, "ads": 103, "median_outcome_roas": 3.1, "beat_be_share": 0.21},
                             {"q": 2, "lo": 0.008, "hi": 0.012, "ads": 103, "median_outcome_roas": 4.2, "beat_be_share": 0.3},
                             {"q": 3, "lo": None, "hi": None, "ads": 0, "median_outcome_roas": None, "beat_be_share": None},
                             {"q": 4, "lo": 0.016, "hi": 0.041, "ads": 103, "median_outcome_roas": 6.2, "beat_be_share": 0.52}]}],
    "singles": [{"feature": "cost_per_atc", "label": "Cost per add to cart", "better": "lower", "unit": "inr",
                 "r2": 0.19, "cv_r2": 0.17, "spearman": -0.44, "p": 0.0001, "n": 398, "coef": -0.52, "control": False},
                {"feature": "sale_share", "label": "Share of early days that were sale days", "better": "higher", "unit": "pct",
                 "r2": 0.02, "cv_r2": 0.01, "spearman": 0.1, "p": 0.2, "n": 412, "coef": 0.1, "control": True}],
    "combos": {"1": [{"features": ["cost_per_atc"], "cv_r2": 0.17, "r2": 0.19, "adj_r2": 0.188, "n": 398, "max_vif": 1.0,
                      "terms": [{"feature": "cost_per_atc", "std_coef": -0.44, "p": 0.0001}]}],
               "2": [], "3": [{"features": ["cost_per_atc", "ctr", "hook_rate"], "cv_r2": 0.31, "r2": 0.34, "adj_r2": 0.33,
                               "n": 390, "max_vif": 1.6,
                               "terms": [{"feature": "cost_per_atc", "std_coef": -0.4, "p": 0.0001},
                                         {"feature": "ctr", "std_coef": 0.2, "p": 0.003},
                                         {"feature": "hook_rate", "std_coef": 0.15, "p": 0.03}]}]},
    "scatter": {"feature": "cost_per_atc", "label": "Cost per add to cart", "unit": "inr",
                "points": [{"ad_id": "123", "ad_name": "Test ad one", "x": 380.0, "y": 5.2, "spend": 12000, "beat_be": False},
                           {"ad_id": "124", "ad_name": "Test ad two", "x": 120.0, "y": 9.1, "spend": 30000, "beat_be": True}]},
    "compare": [{"segment": "all", "label": "All ads", "ads": 612, "best_single": "ctr", "best_single_cv_r2": 0.12,
                 "best_set": ["ctr", "cpm"], "best_set_cv_r2": 0.2},
                {"segment": "video", "label": "Video ads", "ads": 412, "best_single": "cost_per_atc", "best_single_cv_r2": 0.17,
                 "best_set": ["cost_per_atc", "ctr", "hook_rate"], "best_set_cv_r2": 0.31}],
    "how": "Plain explanation of method, for the (i) popups.",
    "computed_at": "2026-12-10T16:00:00", "seconds": 1.2, "cached": True,
}

TOO_FEW = {**FIXTURE,
           "params": {**FIXTURE["params"], "segment": "catalog"},
           "headline": {"text": "Only 12 catalog ads qualify; at least 25 are needed.", "features": [], "cv_r2": None, "strength": "none"},
           "singles": [], "combos": {"1": [], "2": [], "3": []}, "watch": [], "scatter": None}

# A stand-in for lib.js (UI), kit.js (K) and the few DOM calls oracle.js makes, so the tab can be drawn in Node.
HARNESS = r"""
const fs = require("fs"), vm = require("vm");
const [src, fixturesJson] = process.argv.slice(-2);
const fixtures = JSON.parse(fixturesJson);
class N {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.on = {}; this.dataset = {}; this.value = "";
    this.style = { setProperty() {} }; this.classList = { add() {}, remove() {}, toggle() {}, contains: () => false }; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "value") this.value = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  hasAttribute(k) { return k in this.attrs; }
  addEventListener(t, f) { (this.on[t] = this.on[t] || []).push(f); }
  append(...k) { for (const c of k.flat(Infinity)) if (c !== null && c !== undefined && c !== false && c !== "") this.children.push(typeof c === "object" ? c : String(c)); }
  replaceChildren(...k) { this.children = []; this.append(...k); }
  get childNodes() { return this.children; } get firstChild() { return this.children[0]; } get lastChild() { return this.children[this.children.length - 1]; }
  get textContent() { return this.children.map((c) => (typeof c === "string" ? c : c.textContent)).join(" "); }
  set textContent(v) { this.children = [String(v)]; }
  get clientWidth() { return 0; }
  fire(t) { for (const f of this.on[t] || []) f({ preventDefault() {}, key: "Enter", clientX: 0, clientY: 0 }); }
  find(fn, out = []) { if (fn(this)) out.push(this); for (const c of this.children) if (typeof c === "object") c.find(fn, out); return out; }
}
function h(tag, attrs, ...kids) {
  const el = new N(tag.replace(/^svg:/, ""));
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.setAttribute("class", Array.isArray(v) ? v.filter(Boolean).join(" ") : v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids);
  return el;
}
const fmt = { inr: (v) => "₹" + Math.round(v), inrFull: (v) => "₹" + Math.round(v), pct: (v) => (v * 100).toFixed(1) + "%",
  num: (v) => String(Math.round(v)), sym: () => "₹", cur: (t) => t, unit: () => "rupee", date: (d) => String(d), roas: (v) => (+v).toFixed(1) + "×" };
const calls = [], takeaways = [], cards = [];
const storeMap = { "aib-oracle-tab": "early" };
const UI = { h, s: (t, a, ...k) => h("svg:" + t, a, ...k), fmt,
  tip: { show() {}, hide() {}, rows: (hd, rows) => [hd, ...rows.map((r) => r.value + " " + (r.name || ""))].join(" | "), text: (a, b) => [a, b].join(" ") },
  charts: { ticks: (lo, hi) => [lo, hi], segmented(el, opts, val, onChange) {
    const box = h("div", { class: "seg" }, opts.map((o) => { const b = h("button", { "aria-pressed": String(o.value === val) }, o.label); b.addEventListener("click", () => onChange(o.value)); return b; }));
    el.replaceChildren(box); return { set() {}, get: () => val }; } },
  dates: { add: (d) => d }, api: () => Promise.reject(new Error("use ctx.api")) };
const K = { pageInfo() {}, help: () => h("i", { class: "k-help" }), tip: (el) => el, toast() {},
  skeleton: (el) => el.replaceChildren(h("div", { class: "sk" })),
  // PRD 26: the views sit in the path title; the stub lists them as buttons so the test can see them
  views(opts, val, onChange) { const el = h("div", { class: "k-views-mark" }, opts.map((o) => { const b = h("button", { "aria-pressed": String(o.value === val) }, o.label); b.addEventListener("click", () => onChange(o.value)); return b; })); return { set() {}, get: () => val, el }; },
  emptyState(el, o) { const n = h("div", { class: "k-empty" }, h("h3", null, o.title || ""), o.hint ? h("p", null, o.hint) : null); if (el) el.replaceChildren(n); return n; },
  takeaway(o) { takeaways.push({ status: o.status, say: o.say, headline: o.headline ? o.headline.text : null, numbers: o.numbers.map((n) => [n.label, n.value]) });
    return h("div", { class: "k-take" }, o.numbers.map((n) => h("div", null, n.label, " ", n.value)), o.status); },
  card(o) { cards.push(o.id); const b = h("div", { class: "k-body" });
    const el = h("section", { class: "card", dataset: { card: o.id || "", span: String(o.span || 12) } }, o.title ? h("h2", null, o.title) : null, b);
    if (typeof o.body === "function") o.body(b); else if (o.body) b.append(o.body); return el; } };
const win = { UI, K, SCREENS: [] };
const ctx = { window: win, console, requestAnimationFrame: () => 0, localStorage: { getItem: (k) => storeMap[k] ?? null, setItem: (k, v) => { storeMap[k] = v; } } };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(src, "utf8"), ctx);
const scr = win.SCREENS.find((x) => x.id === "oracle");
const tick = () => new Promise((r) => setTimeout(r, 0));
(async () => {
  const out = {};
  let answer = fixtures.full;
  const api = (path, o) => { calls.push({ path, o: o || null }); return Promise.resolve(JSON.parse(JSON.stringify(answer))); };
  const root = new N("div");
  await scr.render(root, { api });
  await tick(); await tick();
  out.text = root.textContent;
  out.calls = calls.slice();
  out.takeaways = takeaways.slice();
  out.cards = cards.slice();
  out.tabs = root.find((n) => n.tag === "button").map((b) => b.textContent);
  // one control change -> one request, remembered in the store
  const seg = root.find((n) => n.tag === "select" && n.attrs["aria-label"] === "Segment")[0];
  out.disabled = seg.find((n) => n.tag === "option" && "disabled" in n.attrs).map((n) => n.attrs.value);
  seg.value = "all"; answer = { ...fixtures.full, params: { ...fixtures.full.params, segment: "all" } };
  seg.fire("change"); await tick(); await tick();
  out.afterSeg = calls.slice(out.calls.length);
  out.stored = storeMap["aib-oracle-early"];
  // clicking a compare row switches the segment
  const before = calls.length;
  const row = root.find((n) => n.tag === "tr" && /or-es-cr/.test(n.attrs.class || "") && n.attrs["aria-current"] !== "true")[0];
  answer = fixtures.full; row.fire("click"); await tick(); await tick();
  out.afterRow = calls.slice(before);
  // a segment with too few ads
  cards.length = 0; answer = fixtures.few;
  const r2 = new N("div");
  await scr.render(r2, { api });
  await tick(); await tick();
  out.fewText = r2.textContent;
  out.fewCards = cards.slice();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


def _src() -> str:
    return ORACLE.read_text(encoding="utf-8")


def _early_block() -> str:
    src = _src()
    a = src.index("TAB 5: EARLY SIGNALS")
    b = src.index("TAB 6: HOW IT WORKS")
    return src[a:b]


def test_oracle_js_parses():
    assert NODE is not None, "node is required to check oracle.js"
    r = subprocess.run([NODE, "--check", str(ORACLE)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_tab_is_registered_and_mounted():
    src = _src()
    tabs = src[src.index("const TABS = ["): src.index("];", src.index("const TABS = ["))]
    assert '{ value: "early", label: "Early signals" }' in tabs
    assert tabs.index('"early"') < tabs.index('"how"')
    assert 'else if (S.tab === "early") mountEarly(STAGE, gen);' in src


def test_requests_the_contract_route_with_its_params():
    block = _early_block()
    assert "/api/desk/oracle/early-signals?" in block
    for p in ("segment=", "&target=", "&window=", "&horizon="):
        assert p in block, p


def test_nothing_pulls_or_refreshes_on_open():
    block = _early_block()
    for bad in ("fresh: true", "fresh=1", "/refresh", "/sync", "/pull", 'method: "POST"', "maybeRefreshPage", "setInterval"):
        assert bad not in block, bad


def test_no_caveat_lines_and_house_style():
    block = _early_block()
    assert "—" not in block                        # no em dashes
    assert "callout(" not in block and "note(" not in block.replace('note("No ads to plot.")', "")
    css = (UI / "screens" / "oracle.css").read_bytes()
    assert b"\r\n" not in css and b"\r\n" not in ORACLE.read_bytes()
    assert b".or-es-ctl" in css and b".or-es-q " in css


def test_renders_the_contract_fixture():
    assert NODE is not None, "node is required to render oracle.js"
    r = subprocess.run([NODE, "-e", HARNESS, str(ORACLE), json.dumps({"full": FIXTURE, "few": TOO_FEW})],
                       capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    # the tab is in the tab row and opened from the stored choice
    assert "Early signals" in out["tabs"]
    # one request on open, read only, with every param
    assert len(out["calls"]) == 1, out["calls"]
    call = out["calls"][0]
    assert call["path"].startswith("/api/desk/oracle/early-signals?") and not (call["o"] or {}).get("method")
    assert not (call["o"] or {}).get("fresh")
    for p in ("segment=all", "target=roas", "window=3", "horizon=28"):
        assert p in call["path"], call["path"]
    # the headline sentence, the blocks, the metric header
    assert HEADLINE not in out["text"] and "Together they explain 31%" in out["text"]   # the long sentence sits behind an (i)
    for id_ in ("or-es-head", "or-es-watch", "or-es-combos", "or-es-singles", "or-es-scatter", "or-es-cmp"):
        assert id_ in out["cards"], id_
    tk = out["takeaways"][-1]
    assert tk["status"] == "Moderate link" and tk["say"] == HEADLINE
    assert ["Explains", "31%"] in tk["numbers"] and ["Ads used", "412"] in tk["numbers"]
    assert "Watch these in the first 3 days" in out["text"] and "explains" in out["text"]
    assert "lower is better" in out["text"] and "61%" in out["text"]
    assert "higher is better" in out["text"] and "52% of these ads beat break-even later" in out["text"]
    assert "clear" in out["text"] and "control" in out["text"]
    # segments without enough ads can't be picked
    assert out["disabled"] == ["catalog"]
    # one control change -> exactly one request, remembered
    assert len(out["afterSeg"]) == 1 and "segment=all" in out["afterSeg"][0]["path"]
    assert json.loads(out["stored"])["segment"] in ("all", "video")
    # clicking a compare row switches the segment
    assert len(out["afterRow"]) == 1 and re.search(r"segment=(all|video)", out["afterRow"][0]["path"])
    # too few ads: the sentence in a calm empty state, the blocks without data hidden, compare kept
    assert "Only 12 catalog ads qualify; at least 25 are needed." in out["fewText"]
    assert "or-es-none" in out["fewCards"] and "or-es-cmp" in out["fewCards"]
    for id_ in ("or-es-head", "or-es-watch", "or-es-combos", "or-es-singles", "or-es-scatter"):
        assert id_ not in out["fewCards"], id_


# ------------------------------------------------------------------------------------------- the Basic view

BASIC_HEAD = ("In their first 3 days, video ads with a higher click-through rate (+0.31) and a lower cost per add to cart "
              "(-0.28) tend to earn a higher ROAS over the next 28 days. Video ads with 2 or more red flags: 22% ended "
              "above the typical ad later, against 63% with none.")
_Q = [{"q": 1, "lo": 0.002, "hi": 0.008, "ads": 50, "good_share": 0.24, "median_outcome": 3.1, "median_roas": 3.1, "beat_be_share": 0.2},
      {"q": 2, "lo": 0.008, "hi": 0.012, "ads": 50, "good_share": 0.45, "median_outcome": 4.2, "median_roas": 4.2, "beat_be_share": 0.3},
      {"q": 3, "lo": 0.012, "hi": 0.016, "ads": 50, "good_share": 0.6, "median_outcome": 5.0, "median_roas": 5.0, "beat_be_share": 0.4},
      {"q": 4, "lo": 0.016, "hi": 0.041, "ads": 50, "good_share": 0.71, "median_outcome": 6.2, "median_roas": 6.2, "beat_be_share": 0.5}]
BASIC = {
    "enough": True, "units": 200,
    "target": {"label": "ROAS", "unit": "x", "typical": 4.6, "good": "ended above the typical one"},
    "headline": {"text": BASIC_HEAD, "strength": "moderate", "features": ["ctr", "cost_per_atc"]},
    "correlations": [
        {"feature": "ctr", "label": "Click-through rate", "stage": "ad", "stage_label": "Before the click", "unit": "pct",
         "rho": 0.31, "p": 0.0001, "n": 200, "better": "higher", "link": "moderate", "surprise": None,
         "line": "Those with a higher click-through rate tend to earn a higher ROAS later (moderate link, +0.31).",
         "bad_edge": 0.008, "bad_side": "below", "quartiles": _Q},
        {"feature": "cpm", "label": "Cost per 1,000 views", "stage": "ad", "stage_label": "Before the click", "unit": "inr",
         "rho": 0.22, "p": 0.002, "n": 200, "better": "higher", "link": "weak",
         "surprise": "Pricier views often mean a warmer audience.", "line": "Those with a higher CPM ...",
         "bad_edge": 90, "bad_side": "below", "quartiles": _Q},
        {"feature": "frequency", "label": "Times each person saw it", "stage": "ad", "stage_label": "Before the click", "unit": "x",
         "rho": 0.03, "p": 0.6, "n": 200, "better": "higher", "link": "none", "surprise": None, "line": "No clear link.",
         "bad_edge": 1.1, "bad_side": "below", "quartiles": _Q}],
    "flags": {"rule": [{"feature": "ctr", "label": "Click-through rate", "unit": "pct", "better": "higher", "side": "below",
                        "cut": 0.008, "rho": 0.31, "text": "Click-through rate 0.80% or less"},
                       {"feature": "cost_per_atc", "label": "Cost per add to cart", "unit": "inr", "better": "lower", "side": "above",
                        "cut": 1100, "rho": -0.28, "text": "Cost per add to cart above ₹1,100"}],
              "buckets": [{"flags": 0, "plus": False, "ads": 110, "good_share": 0.63, "median_roas": 5.2, "beat_be_share": 0.4},
                          {"flags": 1, "plus": False, "ads": 60, "good_share": 0.41, "median_roas": 3.9, "beat_be_share": 0.2},
                          {"flags": 2, "plus": False, "ads": 30, "good_share": 0.22, "median_roas": 2.1, "beat_be_share": 0.1}],
              "line": "Video ads with 2 or more red flags: 22% ended above the typical ad later, against 63% with none.",
              "check": {"train": 140, "test": 60, "gap": 0.35, "held": True, "from": "2026-06-01", "to": "2026-11-01",
                        "rule": ["ctr", "cost_per_atc"], "buckets": [],
                        "line": "Checked on the newest 60 ads, with the rule built only on the older 140: 2 or more red flags: 25% ended above the typical ad later, against 60% with none."}},
    "new": {"rows": [{"id": "9", "name": "Fresh hook test", "campaign": "TOF prospecting", "format": "video", "first_day": "2026-12-08",
                      "day": 2, "of": 3, "spend": 4100, "values": [{"feature": "ctr", "value": 0.006, "flag": True},
                                                                    {"feature": "cost_per_atc", "value": 1400, "flag": True}],
                      "flags": 2, "checked": 2, "status": "likely_below", "past_good_share": 0.22, "past_units": 30}],
            "total": 1, "since": "2026-11-30", "last_day": "2026-12-09"},
    "dots": {"units": [{"id": "1", "name": "A", "roas": 5.0, "spend": 9000, "good": True, "beat_be": False},
                       {"id": "2", "name": "B", "roas": 1.0, "spend": 3000, "good": False, "beat_be": False}],
             "x": {"ctr": [0.02, 0.005], "cpm": [120, 60], "frequency": [1.1, 1.3]}},
    "compare": {"features": ["ctr", "cpm"], "labels": {"ctr": "Click-through rate", "cpm": "Cost per 1,000 views"},
                "rows": [{"segment": "all", "label": "All ads", "units": 400, "rho": {"ctr": 0.2, "cpm": 0.1}, "link": {"ctr": "weak", "cpm": "none"}},
                         {"segment": "video", "label": "Video ads", "units": 200, "rho": {"ctr": 0.31, "cpm": 0.22}, "link": {"ctr": "moderate", "cpm": "weak"}}]},
    "how": "Plain explanation of the Basic view.",
}
FULL_BASIC = {**FIXTURE, "basic": BASIC, "params": {**FIXTURE["params"], "level": "ad"},
              "options": {**FIXTURE["options"], "levels": [{"id": "ad", "label": "Ads"}, {"id": "adset", "label": "Ad sets"},
                                                           {"id": "campaign", "label": "Campaigns"}]}}

BASIC_BODY = r"""
(async () => {
  const out = {};
  const answer = fixtures.full;
  const api = (path, o) => { calls.push({ path, o: o || null }); return Promise.resolve(JSON.parse(JSON.stringify(answer))); };
  const root = new N("div");
  await scr.render(root, { api });
  await tick(); await tick();
  out.text = root.textContent;
  out.calls = calls.slice();
  out.cards = cards.slice();
  out.takeaways = takeaways.slice();
  // clicking a format column header opens that segment (one request)
  let before = calls.length;
  const gh = root.find((n) => n.tag === "button" && /or-es-gh/.test(n.attrs.class || "") && n.attrs["aria-current"] !== "true")[0];
  gh.fire("click"); await tick(); await tick();
  out.afterGrid = calls.slice(before);
  // Basic -> Advanced uses the answer already here: no request
  before = calls.length; cards.length = 0;
  const adv = root.find((n) => n.tag === "button" && n.textContent.trim() === "Advanced")[0];
  adv.fire("click"); await tick(); await tick();
  out.afterMode = calls.slice(before);
  out.advCards = cards.slice();
  out.stored = storeMap["aib-oracle-early"];
  // changing who is judged asks again with the level
  before = calls.length;
  const lv = root.find((n) => n.tag === "select" && n.attrs["aria-label"] === "Judge")[0];
  lv.value = "campaign"; lv.fire("change"); await tick(); await tick();
  out.afterLevel = calls.slice(before);
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


def test_renders_the_basic_view():
    assert NODE is not None, "node is required to render oracle.js"
    harness = HARNESS[:HARNESS.index("(async () => {")] + BASIC_BODY
    r = subprocess.run([NODE, "-e", harness, str(ORACLE), json.dumps({"full": FULL_BASIC})],
                       capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert len(out["calls"]) == 1 and "level=ad" in out["calls"][0]["path"]
    for id_ in ("or-es-links", "or-es-flags", "or-es-quarters", "or-es-dots", "or-es-new", "or-es-grid"):
        assert id_ in out["cards"], id_
    for id_ in ("or-es-combos", "or-es-singles"):          # the fitted view stays under Advanced
        assert id_ not in out["cards"], id_
    t = out["text"]
    assert out["takeaways"][-1]["headline"] is None and out["takeaways"][-1]["say"] == BASIC_HEAD   # long: behind the (i)
    assert "Higher is better" in t and "No clear link" in t and "+0.31" in t and "why?" in t
    assert "Click-through rate 0.80% or less" in t and "Cost per add to cart above ₹1,100" in t
    assert "63%" in t and "2 red flags" in t and "Held on newer ads." in t
    assert "Fresh hook test" in t and "2 of 3" in t and "Likely below typical" in t and "TOF prospecting" in t
    tk = out["takeaways"][-1]
    assert ["Ads used", "200"] in tk["numbers"] or ["Ads used", "412"] in tk["numbers"]
    assert ["Red flags on newer ads", "Held"] in tk["numbers"] and ["Typical ROAS later", "4.60×"] in tk["numbers"]
    assert len(out["afterGrid"]) == 1 and "segment=all" in out["afterGrid"][0]["path"]
    assert out["afterMode"] == [] and "or-es-combos" in out["advCards"]
    assert json.loads(out["stored"])["mode"] == "advanced"
    assert len(out["afterLevel"]) == 1 and "level=campaign" in out["afterLevel"][0]["path"]


# ------------------------------------------------------------------------------- how far plays got (% viewed)

DEPTH_FEATS = [{"id": "p25_rate", "label": "Watched 25% of video"}, {"id": "p50_rate", "label": "Watched 50% of video"},
               {"id": "p75_rate", "label": "Watched 75% of video"}]
DEPTH_BODY = r"""
(async () => {
  const out = {};
  const api = (path, o) => { calls.push({ path, o: o || null }); return Promise.resolve(JSON.parse(JSON.stringify(fixtures.full))); };
  const root = new N("div");
  await scr.render(root, { api });
  await tick(); await tick();
  out.basic = root.textContent;
  const adv = root.find((n) => n.tag === "button" && n.textContent.trim() === "Advanced")[0];
  adv.fire("click"); await tick(); await tick();
  out.advanced = root.textContent;
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


def _depth_run(answer: dict) -> dict:
    harness = HARNESS[:HARNESS.index("(async () => {")] + DEPTH_BODY
    r = subprocess.run([NODE, "-e", harness, str(ORACLE), json.dumps({"full": answer})],
                       capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_video_depth_not_pulled_says_so_instead_of_zero():
    assert NODE is not None, "node is required to render oracle.js"
    ans = {**FULL_BASIC, "data": {**FULL_BASIC["data"], "video_depth": {
        "pulled": False, "since": None, "features": DEPTH_FEATS, "units_with_data": 0, "applies": True}}}
    out = _depth_run(ans)
    for view in ("basic", "advanced"):
        t = out[view]
        assert "Watched 25% of video" in t and "Watched 75% of video" in t, view
        assert "Not pulled yet" in t, view
    # outside the video segment nothing is said about it
    other = {**ans, "data": {**ans["data"], "video_depth": {**ans["data"]["video_depth"], "applies": False}}}
    out = _depth_run(other)
    assert "Not pulled yet" not in out["basic"] and "Watched 25% of video" not in out["advanced"]


def test_video_depth_row_and_the_low_completion_flag():
    assert NODE is not None, "node is required to render oracle.js"
    row = {"feature": "p75_rate", "label": "Watched 75% of video", "stage": "video", "stage_label": "Video", "unit": "pct",
           "rho": 0.27, "p": 0.001, "n": 180, "better": "higher", "link": "moderate", "surprise": None,
           "line": "Those with more plays watched to 75% tend to earn a higher ROAS later (moderate link, +0.27).",
           "bad_edge": 0.08, "bad_side": "below", "quartiles": _Q}
    fixed = {"feature": "p75_rate", "label": "Watched 75% of video", "unit": "pct", "better": "higher", "side": "below",
             "cut": 0.08, "rho": 0.27, "fixed": True, "text": "Watched 75% of video 8.0% or less (bottom quarter, always checked)"}
    basic = {**BASIC, "correlations": [*BASIC["correlations"], row],
             "flags": {**BASIC["flags"], "rule": [*BASIC["flags"]["rule"], fixed]}}
    ans = {**FULL_BASIC, "basic": basic, "data": {**FULL_BASIC["data"], "video_depth": {
        "pulled": True, "since": "2026-12-01", "features": DEPTH_FEATS, "units_with_data": 180, "applies": True}}}
    out = _depth_run(ans)
    t = out["basic"]
    assert "Watched 75% of video" in t and "+0.27" in t
    assert "Watched 75% of video 8.0% or less (bottom quarter, always checked)" in t
    assert "Too few yet" in t and "Watched 25% of video" in t        # pulled, but not enough ads with it yet
    assert "Not pulled yet" not in t
    assert "\u2014" not in t                    # no em dashes
