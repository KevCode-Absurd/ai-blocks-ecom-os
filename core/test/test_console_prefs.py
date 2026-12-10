"""Console kit and per-person preferences (core/console/prefs.py, ui/kit.js)."""

from __future__ import annotations

import json
from pathlib import Path

from core.console import access, prefs

UI = Path(prefs.__file__).with_name("ui")


def test_prefs_save_merge_clean_and_reset(tmp_path):
    root = tmp_path / "brand"
    root.mkdir()
    assert prefs.get(root, "owner")["prefs"] == {}
    d = prefs.save(root, "owner", {"prefs": {"theme": "dark", "density": "compact", "bogus": 1, "numbers": "roman"}})
    assert d["prefs"] == {"theme": "dark", "density": "compact"}          # unknown keys and values are dropped
    d = prefs.save(root, "owner", {"prefs": {"layout": {"today": {"order": ["chart", "x y", "waiting"], "hidden": ["agent"]}},
                                             "rail": {"pinned": ["profit"], "hidden": ["stock"], "order": []}}})
    assert d["prefs"]["theme"] == "dark"                                   # earlier keys stay
    assert d["prefs"]["layout"]["today"] == {"order": ["chart", "waiting"], "hidden": ["agent"]}
    assert d["prefs"]["rail"]["pinned"] == ["profit"]
    f = root / "outputs" / "console" / "prefs" / "owner.json"
    assert json.loads(f.read_text(encoding="utf-8"))["density"] == "compact"
    assert prefs.save(root, "owner", {"reset": True})["prefs"] == {} and not f.exists()


def test_each_person_has_their_own_file_without_their_email_in_the_name(tmp_path):
    prefs.save(tmp_path, "ana@brand.test", {"prefs": {"terms": "expert"}})
    assert prefs.get(tmp_path, "ana@brand.test")["prefs"] == {"terms": "expert"}
    assert prefs.get(tmp_path, "owner")["prefs"] == {}
    names = [p.name for p in (tmp_path / "outputs" / "console" / "prefs").iterdir()]
    assert len(names) == 1 and "ana" not in names[0] and names[0].startswith("p-")


def test_route_is_open_to_viewers_and_wired():
    from core.console import router
    assert access.POST_ROLES["prefs"][0] == "viewer"
    assert "prefs" in router.GET_ROUTES and "prefs" in router.POST_ROUTES


def test_kit_loads_before_the_screens_and_hooks_the_rail():
    html = (UI / "index.html").read_text(encoding="utf-8")
    assert html.index('src="kit.js"') < html.index('src="screens/today.js"')
    assert html.index('src="lib.js"') < html.index('src="kit.js"')
    assert 'href="kit.css"' in html and 'href="screens/today.css"' in html
    lib = (UI / "lib.js").read_text(encoding="utf-8")
    assert "window.K.rail(rail)" in lib
    kit = (UI / "kit.js").read_text(encoding="utf-8")
    for name in ("takeaway", "kpi", "help", "term", "details", "layout", "emptyState", "appearance",
                 "openMetricEditor", "metricStrip",
                 "vbars", "stacked", "waterfall", "donut", "bullet", "calendar", "scatter"):
        assert name in kit, name
    for screen, key in (("today", "overview"), ("profit", "profit")):   # the rebuilt Overview saves its cards under a new key
        js = (UI / "screens" / f"{screen}.js").read_text(encoding="utf-8")
        assert "K.takeaway(" in js and f'K.layout(el, "{key}"' in js


def test_today_headline_metrics_are_saved_in_order_and_cleaned(tmp_path):
    root = tmp_path / "brand"
    root.mkdir()
    d = prefs.save(root, "owner", {"prefs": {"metrics": {"today": ["revenue", "poas", "bad id!", "revenue", "pa"], "Bad Screen": ["x"]}}})
    assert d["prefs"]["metrics"] == {"today": ["revenue", "poas", "pa"]}      # order kept, duplicates and odd ids dropped
    d = prefs.save(root, "owner", {"prefs": {"metrics": {"today": [f"m{i}" for i in range(16)]}}})
    assert len(d["prefs"]["metrics"]["today"]) == 12                          # never more than 12 kept
    js = (UI / "screens" / "today.js").read_text(encoding="utf-8")
    assert '_revenue"' in js.split("const DEFAULT")[1].split("\n")[0]           # revenue is a default headline number
    assert "/api/today/live" in js and "Edit metrics" in js and "K.metricStrip" in js


def test_chart_lines_are_saved_per_chart_and_capped(tmp_path):
    root = tmp_path / "brand"
    root.mkdir()
    d = prefs.save(root, "owner", {"prefs": {"charts": {"today-trend": ["spend", "revenue", "Bad!", "spend"], "Bad Chart": ["x"]}}})
    assert d["prefs"]["charts"] == {"today-trend": ["spend", "revenue"]}
    d = prefs.save(root, "owner", {"prefs": {"charts": {"today-trend": [f"l{i}" for i in range(9)]}}})
    assert len(d["prefs"]["charts"]["today-trend"]) == 6
    kit = (UI / "kit.js").read_text(encoding="utf-8")
    assert "function chart(" in kit and '"Edit chart"' in kit and "charts: {}" in kit
