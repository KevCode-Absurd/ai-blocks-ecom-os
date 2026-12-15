"""The "Compare to" maths behind every "A vs B" dates label (core/engine/compare_range.py), the same maths in the
date picker (compareDays in core/console/ui/lib.js), and the two screens that use it: the bottleneck analysis and
the buying desk's Diagnose."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from core.engine import compare_range as C

D = date.fromisoformat
UI = Path(__file__).resolve().parents[1] / "console" / "ui"


# ------------------------------------------------------------------ previous period

@pytest.mark.parametrize("start,end,want", [
    ("2026-12-07", "2026-12-13", ("2026-11-30", "2026-12-06")),     # the label in the console: 7 Dec to 13 Dec vs 30 Nov to 6 Dec
    ("2026-12-14", "2026-12-14", ("2026-12-13", "2026-12-13")),     # one day: the day before
    ("2024-03-01", "2024-03-07", ("2024-02-23", "2024-02-29")),     # across a leap month end: 29 Feb is in it
    ("2023-03-01", "2023-03-07", ("2023-02-22", "2023-02-28")),     # the same days in a common year
    ("2026-01-01", "2026-01-31", ("2025-12-01", "2025-12-31")),     # 31 days back across the year end
    ("2026-03-01", "2026-03-31", ("2026-01-29", "2026-02-28")),     # a month is 31 days, not "last month"
])
def test_previous_period_is_the_same_number_of_days_just_before(start, end, want):
    a, b = C.previous_period(D(start), D(end))
    assert (a.isoformat(), b.isoformat()) == want
    assert (b - a) == (D(end) - D(start)) and (D(start) - b).days == 1


# ------------------------------------------------------------------ same period last year

@pytest.mark.parametrize("start,end,want", [
    ("2026-12-07", "2026-12-13", ("2025-12-07", "2025-12-13")),
    ("2027-01-01", "2027-01-31", ("2026-01-01", "2026-01-31")),     # a whole month stays a whole month
    ("2026-12-28", "2027-01-03", ("2025-12-28", "2026-01-03")),     # across the year end
    ("2025-03-01", "2025-03-31", ("2024-03-01", "2024-03-31")),     # month end to month end
    ("2024-02-29", "2024-02-29", ("2023-02-28", "2023-02-28")),     # leap day: 28 Feb the year before
    ("2024-02-29", "2024-03-06", ("2023-02-28", "2023-03-06")),     # a range starting on a leap day keeps 7 days
    ("2024-02-01", "2024-02-29", ("2023-02-01", "2023-02-28")),     # all of a leap February: all of the February before
    ("2025-02-01", "2025-02-28", ("2024-02-01", "2024-02-28")),     # February into a leap year: 29 Feb is not added
    ("2025-02-28", "2025-03-06", ("2024-02-28", "2024-03-06")),     # into a leap year the same dates hold one more day
    ("2028-02-29", "2028-03-01", ("2027-02-28", "2027-03-01")),
    ("2000-02-29", "2000-02-29", ("1999-02-28", "1999-02-28")),     # 2000 was a leap year (divisible by 400)
    ("2101-02-28", "2101-03-01", ("2100-02-28", "2100-03-01")),     # 2100 is not (divisible by 100)
    ("2026-04-30", "2026-05-31", ("2025-04-30", "2025-05-31")),     # 30- and 31-day month ends
])
def test_same_period_last_year_is_the_same_calendar_dates(start, end, want):
    a, b = C.same_period_last_year(D(start), D(end))
    assert (a.isoformat(), b.isoformat()) == want


def test_year_back_only_moves_leap_day():
    assert C.year_back(D("2024-02-29")) == D("2023-02-28")
    assert C.year_back(D("2024-02-28")) == D("2023-02-28")
    assert C.year_back(D("2024-03-01")) == D("2023-03-01")
    assert C.year_back(D("2025-12-31")) == D("2024-12-31")


# ------------------------------------------------------------------ custom and the request

def test_custom_takes_the_picked_days_and_checks_them():
    assert C.compare_window(D("2026-12-07"), D("2026-12-13"), "custom", "2026-10-01", "2026-10-31") == (D("2026-10-01"), D("2026-10-31"))
    with pytest.raises(ValueError, match="both days"):
        C.compare_window(D("2026-12-07"), D("2026-12-13"), "custom", "2026-10-01", None)
    with pytest.raises(ValueError, match="on or before"):
        C.compare_window(D("2026-12-07"), D("2026-12-13"), "custom", "2026-10-31", "2026-10-01")


def test_unknown_mode_falls_back_to_previous_period():
    assert C.compare_window(D("2026-12-07"), D("2026-12-13"), "nonsense") == (D("2026-11-30"), D("2026-12-06"))


def test_from_query_reads_the_picker():
    assert C.from_query({}) is None and C.from_query({"from": "2026-12-07"}) is None
    s = C.from_query({"from": "2026-12-07", "to": "2026-12-13"})
    assert s.mode == "previous" and (s.cmp_start, s.cmp_end) == (D("2026-11-30"), D("2026-12-06")) and not s.yoy
    y = C.from_query({"from": "2026-12-07", "to": "2026-12-13", "vs": "year"})
    assert y.yoy and y.j() == {"vs": "year", "vs_label": "Same period last year", "from": "2026-12-07", "to": "2026-12-13",
                               "cmp_from": "2025-12-07", "cmp_to": "2025-12-13"}
    c = C.from_query({"from": "2026-12-07", "to": "2026-12-13", "vs": "custom", "cmp_from": "2026-06-01", "cmp_to": "2026-06-07"})
    assert (c.cmp_start, c.cmp_end) == (D("2026-06-01"), D("2026-06-07"))
    with pytest.raises(ValueError):
        C.from_query({"from": "2026-12-13", "to": "2026-12-07"})
    with pytest.raises(ValueError):
        C.from_query({"from": "13 Dec", "to": "2026-12-07"})


# ------------------------------------------------------------------ the picker's own copy of the maths

def _js_block() -> str:
    src = (UI / "lib.js").read_text(encoding="utf-8")
    m = re.search(r"/\* compare-dates:start.*?\*/(.*?)/\* compare-dates:end \*/", src, re.S)
    assert m, "lib.js lost its compare-dates block"
    return m.group(1)


def test_the_picker_computes_the_same_days_as_the_server():
    node = shutil.which("node")
    assert node, "node is required to check the picker's dates"
    cases = []
    starts = [D("2023-12-25"), D("2024-02-20"), D("2024-02-29"), D("2025-02-27"), D("2026-12-07"), D("2099-12-30"), D("2100-02-27")]
    for s in starts:
        for n in (1, 2, 7, 14, 28, 31, 60, 366):
            e = date.fromordinal(s.toordinal() + n - 1)
            for vs in ("previous", "year"):
                cases.append([s.isoformat(), e.isoformat(), vs])
    cases.append(["2026-12-07", "2026-12-13", "custom", "2026-10-01", "2026-10-31"])
    cases.append(["2026-12-07", "2026-12-13", "custom", "2026-10-31", "2026-10-01"])   # backwards: incomplete
    script = _js_block() + "\nconst cases = JSON.parse(process.argv[1]);\n" \
        "process.stdout.write(JSON.stringify(cases.map((c) => compareDays(...c))));\n"
    out = subprocess.run([node, "-e", script, json.dumps(cases)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    for c, g in zip(cases, got):
        try:
            a, b = C.compare_window(D(c[0]), D(c[1]), c[2], *(c[3:] or [None, None]))
            want = {"from": a.isoformat(), "to": b.isoformat()}
        except ValueError:
            want = None
        assert g == want, c


# ------------------------------------------------------------------ the bottleneck analysis

def test_bottleneck_takes_picked_dates_and_compare(tmp_path):
    from core.test.test_bottleneck import END, NOW0, now_window, run, write_brand
    root = write_brand(tmp_path, lambda d, p: {"sessions": 1500} if now_window(d) else None)
    default = run(root)
    picked = run(root, rng=C.spec(NOW0, END))
    assert picked["compare"]["now"] == default["compare"]["now"] and picked["compare"]["before"] == default["compare"]["before"]
    assert picked["headline"]["net"] == default["headline"]["net"] and picked["compare"]["picked"] and picked["compare"]["vs"] == "previous"
    yoy = run(root, rng=C.spec(NOW0, END, "year"))
    assert yoy["compare"]["before"] == {"from": "2025-12-08", "to": "2025-12-14"} and yoy["compare"]["yoy"]
    assert yoy["empty"] is None and yoy["headline"]["net"]["pct"] < -0.15      # last year was the 2000-session normal
    custom = run(root, rng=C.spec(NOW0, END, "custom", "2026-11-01", "2026-11-14"))
    assert custom["compare"]["before"] == {"from": "2026-11-01", "to": "2026-11-14"} and custom["compare"]["vs"] == "custom"


def test_bottleneck_says_no_data_when_last_year_has_none(tmp_path):
    from core.test.test_bottleneck import END, NOW0, run, write_brand
    root = write_brand(tmp_path, days=60)                     # the store began 60 days ago
    res = run(root, rng=C.spec(NOW0, END, "year"))
    assert res["ready"] and res["empty"] == "before" and res["reason"] == "No data for that period."
    assert "tree" not in res and "headline" not in res          # no tree of zeros
    assert res["compare"]["before"] == {"from": "2025-12-08", "to": "2025-12-14"}
    assert res["data_from"] == "2026-10-16"
    old = run(root, rng=C.spec("2020-01-01", "2020-01-07"))
    assert old["empty"] == "now"


def test_bottleneck_route_reads_the_picker(tmp_path):
    from core.console import bottleneck_routes
    from core.engine import bottleneck as B
    from core.test.test_bottleneck import write_brand
    root = write_brand(tmp_path)
    B._CACHE.clear(); B._RESULT.clear()
    res = bottleneck_routes.get_bottleneck(root, {"from": "2026-12-01", "to": "2026-12-07", "vs": "year"}, {})
    assert res["compare"]["now"] == {"from": "2026-12-01", "to": "2026-12-07"}
    assert res["compare"]["before"] == {"from": "2025-12-01", "to": "2025-12-07"} and res["compare"]["vs"] == "year"


def test_tracked_fix_keeps_the_picked_dates(tmp_path):
    from core.engine import bottleneck as B
    from core.test.test_bottleneck import END, NOW0, TODAY, now_window, run, write_brand
    root = write_brand(tmp_path, lambda d, p: {"atc": 0.12} if now_window(d) else None, stockout=True)
    rng = C.spec(NOW0, END, "year")
    bn = run(root, rng=rng)["bottleneck"]
    out = B.track(root, bn["id"], bn["best"] or bn["hypotheses"][0]["id"], today=TODAY, rng=rng)
    assert out["fix"]["range"]["vs"] == "year" and out["fix"]["range"]["cmp_from"] == "2025-12-08"


# ------------------------------------------------------------------ the buying desk's Diagnose

def test_diagnose_compares_with_last_year_and_says_when_there_is_no_data(tmp_path):
    from core.console import buyer
    from core.test.test_console_controls import DAYS, _brand
    root = _brand(tmp_path)
    prev = buyer.report(root, DAYS[0], DAYS[-1], "diagnose", "campaign", "111")
    assert prev["vs"] == "previous" and str(prev["previous_from"]) == "2026-11-13" and str(prev["previous_to"]) == "2026-11-19"
    yoy = buyer.report(root, DAYS[0], DAYS[-1], "diagnose", "campaign", "111", vs="year")
    assert yoy["vs"] == "year" and str(yoy["previous_from"]) == "2025-11-20" and str(yoy["previous_to"]) == "2025-11-26"
    assert yoy["previous_empty"] and not yoy["previous"]       # nothing a year back: "No data for that period", not zeros
    same = buyer.report(root, DAYS[0], DAYS[-1], "diagnose", "campaign", "111", vs="custom", cmp_from=DAYS[0], cmp_to=DAYS[-1])
    assert not same["previous_empty"] and same["previous"]["spend"] == same["current"]["spend"] == 7000
    with pytest.raises(ValueError, match="both days"):
        buyer.report(root, DAYS[0], DAYS[-1], "diagnose", "campaign", "111", vs="custom")
