"""A brand's currency and how its money reads, the same way the console's UI.fmt does it (core/console/ui/lib.js).

    brand_currency(root)               # "USD": brand_brain.json identity.currency, workspace.yaml, founder.yaml, else "INR"
    symbol("USD")                      # "$"   (an unknown code reads "XYZ ")
    fmt_money(1234567.8, "USD")        # "$1.2M"
    fmt_money(1234567.8, "INR")        # "₹12.3L"
    fmt_money(45200, "USD")            # "$45,200"   (in full under 100,000, like ₹ under 1 lakh)
    fmt_money(1234567, "INR", compact=False)   # "₹12,34,567"  (tables and edit fields)

INR keeps lakh and crore (₹1.2L, ₹3.4Cr, lakh grouping). Every other currency uses thousand, million and billion
($120K, $1.2M, $3.4B) with comma grouping. Amounts are never converted: they stay in the account's own currency.
A loss uses the real minus sign (U+2212); sign=True adds + to a gain.
"""

from __future__ import annotations

import json
from pathlib import Path

DEFAULT = "INR"
SYMBOLS = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£", "AUD": "A$", "CAD": "C$", "SGD": "S$", "AED": "AED ",
           "JPY": "¥"}
MINUS = "−"
WORDS = {"INR": "rupee", "USD": "dollar", "EUR": "euro", "GBP": "pound", "AUD": "dollar", "CAD": "dollar",
         "SGD": "dollar", "AED": "dirham", "JPY": "yen"}


def code(cur) -> str:
    """A clean three-letter code ("usd " -> "USD"); empty or odd input -> INR."""
    c = str(cur or "").strip().upper()
    return c if len(c) == 3 and c.isalpha() else DEFAULT


def symbol(cur) -> str:
    c = code(cur)
    return SYMBOLS.get(c, c + " ")


def word(cur) -> str:
    """One unit in words: "rupee", "dollar"; an unknown code stays the code."""
    c = code(cur)
    return WORDS.get(c, c)


def whole(v, cur=DEFAULT) -> str:
    """A whole amount in full ("$1,234"), the way Board cards, approvals and briefs write money."""
    try:
        return f"{symbol(cur)}{float(v):,.0f}"
    except (TypeError, ValueError):
        return "unknown"


def _read_yaml(p: Path) -> dict:
    if not p.is_file():
        return {}
    try:
        import yaml
        d = yaml.safe_load(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def brand_currency(root, identity: dict | None = None) -> str:
    """The brand's currency code. Order: brand_brain.json identity.currency (or the identity passed in), then
    workspace.yaml currency, then founder.yaml currency, then INR."""
    root = Path(root)
    ident = identity
    if ident is None:
        try:
            b = json.loads((root / "brand_brain.json").read_text(encoding="utf-8"))
            ident = (b.get("identity") or {}) if isinstance(b, dict) else {}
        except (OSError, ValueError):
            ident = {}
    for c in ((ident or {}).get("currency"), _read_yaml(root / "workspace.yaml").get("currency"),
              _read_yaml(root / "founder.yaml").get("currency")):
        if isinstance(c, str) and c.strip():
            return code(c)
    return DEFAULT


def _trim(x: float) -> str:
    """12.34 -> "12.3", 12.0 -> "12", 123.4 -> "123" (the same rounding as lib.js)."""
    if x >= 100:
        return str(int(round(x)))
    t = f"{x:.1f}"
    return t[:-2] if t.endswith(".0") else t


def _group_indian(n: int) -> str:
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts) + "," + tail


def fmt_money(v, cur=DEFAULT, *, sign: bool = False, compact: bool = True) -> str:
    """Money in the brand's currency and number style. None or not a number -> "–"."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "–"
    if v != v or v in (float("inf"), float("-inf")):
        return "–"
    c = code(cur)
    sym = symbol(c)
    a = abs(v)
    whole = int(round(a))
    s = MINUS if v < 0 and whole else ("+" if sign and v > 0 and whole else "")
    if c == "INR":
        if not compact or whole < 100_000:
            return s + sym + _group_indian(whole)
        if a < 1e7:
            return s + sym + _trim(a / 1e5) + "L"
        return s + sym + _trim(a / 1e7) + "Cr"
    if not compact or whole < 100_000:
        return s + sym + f"{whole:,}"
    if a < 1e6:
        return s + sym + _trim(a / 1e3) + "K"
    if a < 1e9:
        return s + sym + _trim(a / 1e6) + "M"
    return s + sym + _trim(a / 1e9) + "B"
