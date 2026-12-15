"""The range a screen compares against: the previous period, the same period last year, or a custom range.

    compare_window(start, end, "previous")            -> the same number of days just before start
    compare_window(start, end, "year")                -> the same calendar dates one year back (29 Feb -> 28 Feb)
    compare_window(start, end, "custom", a, b)        -> a to b, as picked
    from_query(q, default_start, default_end)          -> a Spec from ?from=&to=&vs=&cmp_from=&cmp_to=

Used by the bottleneck analysis (core/engine/bottleneck.py) and the buying desk (core/console/buyer.py), so every
"A vs B" label in the console reads its B the same way.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

MODES = ("previous", "year", "custom")
LABELS = {"previous": "Previous period", "year": "Same period last year", "custom": "Custom"}


def _day(v: Any) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def previous_period(start: date, end: date) -> tuple[date, date]:
    """The same number of days, ending the day before start."""
    if start > end:
        raise ValueError("Pick a start day on or before the end day.")
    n = (end - start).days + 1
    return start - timedelta(days=n), start - timedelta(days=1)


def year_back(d: date) -> date:
    """The same calendar date one year earlier. 29 Feb becomes 28 Feb."""
    try:
        return d.replace(year=d.year - 1)
    except ValueError:            # 29 Feb in a year without one
        return d.replace(year=d.year - 1, day=28)


def same_period_last_year(start: date, end: date) -> tuple[date, date]:
    """The same calendar dates last year. Both ends move back one year, so a month stays a month
    (1 to 31 Mar stays 1 to 31 Mar) and a range ending 29 Feb ends 28 Feb."""
    if start > end:
        raise ValueError("Pick a start day on or before the end day.")
    return year_back(start), year_back(end)


def compare_window(start: date, end: date, mode: str = "previous",
                   cmp_from: Any = None, cmp_to: Any = None) -> tuple[date, date]:
    mode = mode if mode in MODES else "previous"
    if mode == "year":
        return same_period_last_year(start, end)
    if mode == "custom":
        a, b = _day(cmp_from), _day(cmp_to)
        if not a or not b:
            raise ValueError("Pick both days of the range to compare with.")
        if a > b:
            raise ValueError("Pick a compare start day on or before its end day.")
        return a, b
    return previous_period(start, end)


@dataclass(frozen=True)
class Spec:
    start: date
    end: date
    mode: str
    cmp_start: date
    cmp_end: date

    @property
    def yoy(self) -> bool:
        return self.mode == "year"

    def j(self) -> dict[str, Any]:
        return {"vs": self.mode, "vs_label": LABELS[self.mode], "from": self.start.isoformat(), "to": self.end.isoformat(),
                "cmp_from": self.cmp_start.isoformat(), "cmp_to": self.cmp_end.isoformat()}


def spec(start: Any, end: Any, mode: str = "previous", cmp_from: Any = None, cmp_to: Any = None) -> Spec:
    s, e = _day(start), _day(end)
    if not s or not e:
        raise ValueError("Give from and to as yyyy-mm-dd.")
    if s > e:
        raise ValueError("Pick a start day on or before the end day.")
    mode = mode if mode in MODES else "previous"
    a, b = compare_window(s, e, mode, cmp_from, cmp_to)
    return Spec(s, e, mode, a, b)


def from_query(q: dict | None) -> Spec | None:
    """A Spec when the request names its own range (?from=&to=), else None (the screen keeps its default window).
    ?vs= is previous (default), year or custom; custom also needs ?cmp_from=&cmp_to=."""
    q = q or {}
    if not q.get("from") or not q.get("to"):
        return None
    return spec(q.get("from"), q.get("to"), str(q.get("vs") or "previous"), q.get("cmp_from"), q.get("cmp_to"))
