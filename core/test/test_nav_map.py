"""PRD-21 section 7 / T11: the navigation map in core/console/ui/hubs.js.

Runs hubs.js in Node with a stub window and checks: every lazily loaded screen resolves to a place and tab, every
#hash that was ever valid still opens something (old ids redirect, e.g. #actions -> #board), each leaf appears once,
the sidebar ORDER in lib.js only names places or real screens, and the module switches hide tabs and places."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parents[1] / "console" / "ui"

# Every id the navigation accepted before PRD-21 (hubs.js tabs, groups and ORDER in lib.js, Town links).
OLD_IDS = """access actions ads agency-matrix agent agent-os analysis approvals brain-mem brandbrain budget budget-group capi
coherence control-center costs creative-google creative-influencers creative-static creative-video crm-calls crm-coach
crm-contracts crm-learning crm-onboard crm-onboarding crm-pipeline crm-reps crm-sales crm-today data experiment-log
experiments founder founder-stock goals google-audit google-keywords google-overview gov-group history inputs launch
launch-group learn lessons lift log lp-builder lp-cro lp-speed manager memory meta-deep pacing plan playbooks profit
ret-email ret-flows ret-messages ret-overview rules seo-audit seo-content seo-geo settings setup shipping signals sources
stock today traces valuerules brand-structure people onboarding""".split()

# Screens outside the hubs (their own sidebar entry, no tabs).
OWN_SCREENS = {"brand-overview", "chat", "mix", "simulator", "oracle", "guide"}

SCRIPT = r"""
const fs = require("fs"), vm = require("vm");
const win = { SCREENS: [] };
const ctx = { window: win, document: { querySelector: () => null, head: { appendChild() {} } }, location: { hash: "" },
              requestAnimationFrame: () => 0, console };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
const H = win.AIB_HUBS;
const ids = JSON.parse(process.argv[3]);
const out = { resolve: {}, assets: {}, leaves: [], hubs: H.HUBS.map((h) => h.id), labels: {}, legacy: H.LEGACY };
for (const id of ids) { const r = H.resolve(id); out.resolve[id] = r ? [r.hub.id, r.leafTab.id] : null; }
for (const id of Object.keys(H.ASSETS)) { const r = H.resolve(id); out.assets[id] = r ? r.hub.id : null; }
for (const h of H.HUBS) { out.labels[h.id] = h.label; for (const t of h.tabs) for (const l of (t.children || [t])) out.leaves.push(l.id); }
// module switches: SEO off entirely, Google Ads keywords off
const catalog = out.leaves.map((id) => ({ id }));
H.setModules({ catalog, allowed: out.leaves.filter((id) => !id.startsWith("seo-") && id !== "google-keywords" && id !== "settings") });
out.mod = { seoHub: H.hubBlocked("seo-geo"), googleHub: H.hubBlocked("google-overview"), kw: H.isBlocked("google-keywords"),
            kwNext: H.firstOpen("google-keywords"), settings: H.isBlocked("settings"), settingsHub: H.hubBlocked("settings"),
            today: H.isBlocked("today") };
H.setModules(null);   // missing endpoint: everything shows
out.mod.afterNull = H.isBlocked("seo-geo");
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def nav(tmp_path_factory):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = tmp_path_factory.mktemp("nav") / "nav.js"
    script.write_text(SCRIPT, encoding="utf-8")
    ids = sorted(set(OLD_IDS) | {"board", "modules", "ad-analytics", "signals-group", "stock-group", "manager-group", "crm",
                                 "brand-setup", "add-brand", "control-plane"})
    res = subprocess.run([node, str(script), str(UI / "hubs.js"), json.dumps(ids)], capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_every_asset_screen_has_a_place(nav):
    missing = [k for k, v in nav["assets"].items() if not v]
    assert not missing, f"lazy screens with no tab: {missing}"


def test_every_old_hash_still_opens_something(nav):
    dead = [i for i in OLD_IDS if not nav["resolve"].get(i)]
    assert not dead, f"old #hashes that no longer open: {dead}"


def test_redirects(nav):
    r = nav["resolve"]
    assert r["actions"] == ["board", "board"]           # Town and old bookmarks use #actions
    assert r["agent-os"] == ["board", "agent-os"]
    assert r["approvals"][0] == "board" and r["agent"][0] == "board"
    assert r["ads"] == ["today", "ads"] and r["analysis"] == ["today", "analysis"]
    assert r["meta-deep"] == ["today", "analysis"]
    assert r["costs"][0] == "profit" and r["founder-stock"][0] == "profit" and r["stock"][0] == "profit"
    assert r["brand-structure"] == ["today", "brand-structure"]
    assert r["people"] == ["settings", "people"] and r["onboarding"] == ["settings", "onboarding"]
    assert r["add-brand"] == ["settings", "onboarding"] and r["modules"] == ["settings", "modules"]
    assert r["control-center"] == ["settings", "control-center"] and r["sources"][0] == "settings"
    assert r["crm-sales"] == ["agency-matrix", "crm-today"] and r["crm"] == ["agency-matrix", "crm-today"]
    assert r["memory"][0] == "brandbrain" and r["learn"][0] == "brandbrain"
    assert r["google-overview"] == ["google-overview", "google-overview"]


def test_places_and_labels(nav):
    assert nav["hubs"][0] == "board"
    lab = nav["labels"]
    assert lab["board"] == "Board" and lab["profit"] == "Profit & Costs" and lab["agency-matrix"] == "Agency"
    assert lab["google-overview"] == "Google Ads"
    assert len(nav["leaves"]) == len(set(nav["leaves"])), "a screen sits in two tabs"


def test_lib_order_names_only_places_or_own_screens(nav):
    lib = (UI / "lib.js").read_text(encoding="utf-8")
    a = lib.index("const ORDER = [")
    body = lib[a: lib.index("];", a)]
    import re
    order = re.findall(r'"([a-z0-9-]+)"', body)
    assert "board" in order and "actions" not in order and "agent-os" not in order
    bad = [i for i in order if i not in nav["hubs"] and i not in OWN_SCREENS]
    assert not bad, f"ORDER entries that are tabs, not places: {bad}"


def test_module_switches(nav):
    m = nav["mod"]
    assert m["seoHub"] is True and m["googleHub"] is False and m["kw"] is True
    assert m["kwNext"] == "google-overview"
    assert m["settings"] is False and m["settingsHub"] is False   # never lock the owner out of the switches
    assert m["today"] is False and m["afterNull"] is False


def test_no_caveat_badges_in_nav():
    js = (UI / "hubs.js").read_text(encoding="utf-8")
    for word in ("not yet proven", "Unproven", "experimental", "beta"):
        assert word.lower() not in js.lower(), word
    assert "\u2014" not in js


def test_no_pull_on_open():
    lib = (UI / "lib.js").read_text(encoding="utf-8")
    assert "maybeRefreshPage" not in lib and "openAddBrandModal" not in lib
    assert "MANUAL_PULL_GAP_MS = 15 * 60e3" in lib
    hover = lib[lib.index("const prefetchFor"): lib.index("}[id] || [];")]
    for heavy in ("/api/desk/sim2/space", "/api/desk/agents/overview", "/api/desk/os/agency-matrix"):
        assert heavy not in hover, heavy
    fs = (UI / "screens" / "founder_stock.js").read_text(encoding="utf-8")
    assert "autoRead" not in fs
    bo = (UI / "screens" / "brand_overview.js").read_text(encoding="utf-8")
    assert "/api/desk/agents/overview" not in bo and "quickApprove" not in bo and "#actions" not in bo
    seo = (UI / "screens" / "seo_audit.js").read_text(encoding="utf-8")
    assert 'reloadState(fresh = false)' in seo


def test_every_screen_with_its_own_when_rule_is_known_before_it_loads():
    """10 Dec: a tab whose screen sets when() vanished only after its first visit (CRM tabs, Founder P&L). hubs.js
    TAB_WHEN must name every such screen with the same rule, so lib.js's tabOff hides it from the start."""
    import re
    hubs = (UI / "hubs.js").read_text(encoding="utf-8")
    table = hubs.split("const TAB_WHEN = {", 1)[1].split("};", 1)[0]
    rules = {"agency": "AGENCY_ONLY", "founder_mode": "FOUNDER_ONLY"}
    for f in sorted((UI / "screens").glob("*.js")):
        src = f.read_text(encoding="utf-8")
        for m in re.finditer(r'id:\s*"([^"]+)"[^{}]*?when:\s*\(s\)\s*=>([^\n]+)', src):
            sid, rule = m.group(1), m.group(2)
            want = next((v for k, v in rules.items() if k in rule), None)
            assert want, f"{f.name}: new when() rule for {sid}; add it to TAB_WHEN"
            assert re.search(rf'"?{re.escape(sid)}"?:\s*{want}', table), f"{sid} missing from TAB_WHEN as {want}"
    lib = (UI / "lib.js").read_text(encoding="utf-8")
    assert "AIB_HUBS.whenFor(id)" in lib
