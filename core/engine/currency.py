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

import contextlib
import contextvars
import json
import os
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


# ------------------------------------------------------------------ the brand being answered for
# Sentence builders deep in the desks write money without a brand root in reach ("on ₹1.2L", "₹56 a day an arm").
# The console sets the brand's currency for each request (use(...)), the pack scripts set it once for the brand they
# run on (set_default(...)), and those builders ask active(). INR keeps the exact text it always had; any other
# currency reads in its own symbol and thousand/million units through fmt_money.

ENV = "AIB_BRAND_CURRENCY"   # set by core/orchestrator/run.py for each pack script it starts
_ACTIVE: contextvars.ContextVar[str | None] = contextvars.ContextVar("brand_currency", default=None)
_PROCESS = [code(os.environ.get(ENV)) if os.environ.get(ENV) else DEFAULT]


def active() -> str:
    """The currency of the brand this request (or this process) answers for; INR when nobody said."""
    return _ACTIVE.get() or _PROCESS[0]


def is_inr(cur=None) -> bool:
    return code(cur if cur is not None else active()) == "INR"


def set_default(cur) -> str:
    """This process answers for one brand (a pack script, a console with one brand): its currency, for every thread."""
    _PROCESS[0] = code(cur)
    return _PROCESS[0]


@contextlib.contextmanager
def use(cur):
    """Answer in `cur` inside the block (one console request; a warm-up for one brand)."""
    tok = _ACTIVE.set(code(cur))
    try:
        yield code(cur)
    finally:
        _ACTIVE.reset(tok)


_ROOT_CACHE: dict[str, tuple[tuple, str]] = {}


def _stamp(root: Path) -> tuple:
    out = []
    for f in ("brand_brain.json", "workspace.yaml", "founder.yaml"):
        try:
            out.append((root / f).stat().st_mtime_ns)
        except OSError:
            out.append(None)
    return tuple(out)


def of_root(root) -> str:
    """brand_currency(root), remembered until one of its three files changes (every console request asks)."""
    root = Path(root)
    k, st = str(root), _stamp(root)
    hit = _ROOT_CACHE.get(k)
    if hit and hit[0] == st:
        return hit[1]
    c = brand_currency(root)
    _ROOT_CACHE[k] = (st, c)
    return c


def sym(cur=None) -> str:
    """The active brand's symbol ("₹", "$")."""
    return symbol(cur if cur is not None else active())


def unit_word(cur=None) -> str:
    """One unit of the active brand's money in words ("rupee", "dollar")."""
    return word(cur if cur is not None else active())


def money(v, cur=None, *, sign: bool = False, compact: bool = True) -> str:
    """fmt_money in the active brand's currency."""
    return fmt_money(v, cur if cur is not None else active(), sign=sign, compact=compact)


_RUPEE_AMOUNT = None


def _rupee_amount():
    global _RUPEE_AMOUNT
    if _RUPEE_AMOUNT is None:
        import re
        _RUPEE_AMOUNT = re.compile(r"(?P<neg>[−-])?₹\s?(?P<neg2>[−-])?(?P<n>\d+(?:,\d{2,3})*(?:\.\d+)?)"
                                   r"(?:\s?(?P<u>lakhs?|crores?|Cr\b|L\b|k\b|K\b))?")
    return _RUPEE_AMOUNT


def words(text: str, cur=None) -> str:
    """A sentence written for rupees, in the active brand's money ("per rupee" -> "per dollar"). An amount like ₹1.4L,
    ₹3 Cr, ₹5k or ₹16,990 is read back to its value and written with fmt_money ($140K, $30M, $5,000, $16,990), so text
    saved before the brand's currency was known still reads right. INR text comes back unchanged."""
    c = code(cur if cur is not None else active())
    if c == "INR" or not text:
        return text
    import re
    mult = {"l": 1e5, "lakh": 1e5, "lakhs": 1e5, "cr": 1e7, "crore": 1e7, "crores": 1e7, "k": 1e3}

    def amount(m) -> str:
        v = float(m["n"].replace(",", "")) * mult.get((m["u"] or "").lower(), 1)
        return fmt_money(-v if (m["neg"] or m["neg2"]) else v, c)

    out = _rupee_amount().sub(amount, text)
    w = word(c)
    out = re.sub(r"\brupees\b", w + "s", out)
    out = re.sub(r"\brupee\b", w, out)
    out = re.sub(r"\bRupees\b", w.capitalize() + "s", out)
    out = re.sub(r"\bRupee\b", w.capitalize(), out)
    return out.replace("₹", symbol(c))
