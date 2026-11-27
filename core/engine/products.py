"""A brand's products in two levels, for any D2C category: product_group (broad) and product_type (narrow).

    jewellery:  Gold / Earrings      apparel: Women / Dresses      beauty: Skincare / Serums      food: Snacks / Bars

Margins are set per (product_group, product_type), with '*' for "any" (inputs/category_margins.csv). Older brand files
call the first level `metal`; normalize() renames it, so every reader sees product_group.

focus_from_name() reads which product a campaign or ad sells from its name, using the brand's own product types plus
its synonyms in inputs/product_aliases.yaml, e.g.
    Earrings: [stud, hoop, jhumki]
    Dresses: [maxi, midi]
Nothing about one category is written into the pack.
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import yaml

LEGACY = {"metal": "product_group", "material": "product_group"}


def normalize(df: pd.DataFrame | None) -> pd.DataFrame | None:
    if df is None:
        return None
    ren = {old: new for old, new in LEGACY.items() if old in df.columns and new not in df.columns}
    return df.rename(columns=ren) if ren else df


def catalog(ws_root: Path) -> list[tuple[str, str]]:
    """(product_group, product_type) pairs the brand sells, from its margin table, else its category sales."""
    ws_root = Path(ws_root)
    for rel in ("inputs/category_margins.csv", "inputs/sales_by_category_monthly.csv"):
        p = ws_root / rel
        if p.exists():
            df = normalize(pd.read_csv(p, dtype=str))
            if {"product_group", "product_type"} <= set(df.columns):
                pairs = {(g, t) for g, t in zip(df.product_group, df.product_type) if t and t != "*"}
                if pairs:
                    return sorted(pairs)
    return []


def aliases(ws_root: Path) -> dict[str, list[str]]:
    p = Path(ws_root) / "inputs" / "product_aliases.yaml"
    data = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
    return {str(k): [str(v) for v in (vals or [])] for k, vals in data.items()}


def _stem(word: str) -> str:
    w = word.lower().strip()
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def matchers(ws_root: Path) -> list[tuple[re.Pattern, str, str, int]]:
    """(pattern, product_group, product_type, specificity) for every product type and its synonyms."""
    al = aliases(ws_root)
    out = []
    for group, ptype in catalog(ws_root):
        words = [ptype.split(" - ")[0], *al.get(ptype, [])]
        for w in words:
            s = _stem(w)
            if s:
                out.append((re.compile(rf"\b{re.escape(s)}", re.I), group, ptype, len(s) + (5 if " - " in ptype else 0)))
    for ptype, words in al.items():  # synonyms for a type without a margin row of its own
        if not any(t == ptype for _, t in catalog(ws_root)):
            for w in words:
                out.append((re.compile(rf"\b{re.escape(_stem(w))}", re.I), "*", ptype, len(w)))
    return sorted(out, key=lambda m: -m[3])


def focus_from_name(name: str, ms: list[tuple[re.Pattern, str, str, int]]) -> tuple[str, str] | None:
    """(product_group, product_type) a campaign or ad name points to, or None for mixed / catalogue."""
    text = str(name)
    hits = {(g, t) for rx, g, t, _ in ms if rx.search(text)}
    # "Bracelet - LGD" shares its word with "Bracelets": a variant counts only when the name also says the variant,
    # and then it wins over the plain type
    said = {(g, t) for g, t in hits if " - " in t and re.search(rf"\b{re.escape(t.split(' - ', 1)[1])}\b", text, re.I)}
    shadow = {rx.pattern for rx, g, t, _ in ms if (g, t) in said}           # words a named variant already explains
    plain = {(g, t) for rx, g, t, _ in ms if " - " not in t and rx.search(text) and rx.pattern not in shadow}
    hits = said | plain
    if len({t for _, t in hits}) != 1:  # none, or several different products: treat as mixed
        return None
    return next(iter(hits)) if len(hits) == 1 else ("*", next(iter(hits))[1])
