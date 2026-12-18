"""Keep Meta's activity log in English whatever language the connected Facebook login uses.

Meta writes some activity-log fields in the language of the person whose login the connector (or token) uses:
the display date ("16/12/2026 அன்று, 8:24 PM மணிக்கு" instead of "12/16/2026 at 8:24 PM") and the before/after
status words ("செயல்பாட்டில்" instead of "Active"). Neither the connector nor the API takes a language, so we
read the numbers out of the date and turn status codes back into English here, once, when the rows land.
"""

from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta

# run_status codes Meta sends next to the status words, learned from 13,000+ English rows of a live account.
RUN_STATUS = {1: "Active", 3: "Deleted", 7: "Inactive", 8: "Inactive", 9: "Pending Review", 15: "Inactive",
              17: "Pending Process", 18: "Update Required"}

_DATE = re.compile(r"(\d{1,4})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{2,4})")
_TIME = re.compile(r"(\d{1,2})\s*[:.]\s*(\d{2})")
_AM = re.compile(r"\b(am|a\.m\.)|முற்பகல்|காலை|पूर्वाह्न", re.I)
_PM = re.compile(r"\b(pm|p\.m\.)|பிற்பகல்|மாலை|இரவு|अपराह्न", re.I)


def is_english(text) -> bool:
    """True when the text has no letters outside Latin script (names with dashes or ₹ still count as English)."""
    return not any(ch.isalpha() and ord(ch) > 0x24F for ch in str(text or ""))


def parse_datetime(text, window: tuple[datetime, datetime] | None = None) -> datetime | None:
    """Meta's display date in any language -> datetime (account time zone), or None when it has no date in it.

    Day/month order differs by language (12/16/2026 in US English, 16/12/2026 in most others). When both readings
    are possible, the one inside `window` (the dates we asked for) wins; otherwise the English "at" form means
    month first and anything else means day first.
    """
    s = str(text or "").replace(" ", " ").replace("\xa0", " ")
    m = _DATE.search(s)
    if not m:
        return None
    a, b, c = (int(x) for x in m.groups())
    if a > 31:  # 2026-12-16
        y, mo, d = a, b, c
        cands = [(y, mo, d)]
    else:
        y = c + 2000 if c < 100 else c
        cands = [(y, a, b), (y, b, a)]  # month first, day first
    h = mi = 0
    t = _TIME.search(s, m.end())
    if t:
        h, mi = int(t.group(1)), int(t.group(2))
        rest = s[t.end():] + " " + s[:m.start()]
        if _PM.search(rest) and h < 12:
            h += 12
        elif _AM.search(rest) and h == 12:
            h = 0
    ok = []
    for y_, mo_, d_ in cands:
        try:
            ok.append(datetime(y_, mo_, d_, h, mi))
        except ValueError:
            pass
    ok = list(dict.fromkeys(ok))
    if len(ok) > 1 and window:
        inside = [x for x in ok if window[0] - timedelta(days=1) <= x <= window[1] + timedelta(days=1)]
        if len(inside) == 1:
            return inside[0]
    if len(ok) > 1:
        return ok[0] if re.search(r"\bat\b", s) else ok[1]
    return ok[0] if ok else None


def english_side(text, extra: dict, which: str) -> str:
    """The before/after value in English: a status word in another language becomes Meta's English label."""
    if is_english(text):
        return text
    kind = extra.get("type")
    codes = extra.get(kind) if isinstance(extra.get(kind), dict) else extra.get("run_status")
    code = codes.get(which) if isinstance(codes, dict) else None
    if isinstance(code, int) and code in RUN_STATUS:
        return RUN_STATUS[code]
    print(f"meta activity log: kept non-English {which} {text!r} (change {kind!r}, no known code)", file=sys.stderr)
    return text
