"""Read the brand's look from brand_brain/07_design.md and save it as brand_theme.json, so every page the agent
makes for this brand (the analysis report, the dashboard) is in the brand's own colours and type.

    python agents/d2c-meta-media-buyer/skills/record-keeper/scripts/brand_theme.py clients/brand-01

07_design.md is filled at onboarding from the brand's site CSS, ads and brand book. This script reads its colour
table (role words decide which colour does which job) and its "Headings:" / "Body" type lines. The owner can edit
brand_theme.json by hand; set "locked": true in it and this script will never overwrite it.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

HEX = re.compile(r"#[0-9A-Fa-f]{6}\b")
DEFAULT = {"accent": "#C8A14B", "ink": "#2B2B2B", "deep": "#5A2A3A", "paper": "#F7F1E6", "page": "#FCFCFA",
           "heading_font": "Georgia", "body_font": "Helvetica Neue", "name": ""}
# Role words in the colour table's first column -> theme slot. First match wins, in this order.
ROLES = [("page", ("page background", "backgrounds", "background")),
         ("ink", ("text", "body", "footer", "charcoal")),
         ("deep", ("review", "secondary", "highlight", "chip", "best seller", "dark")),
         ("accent", ("accent", "button", "logo", "primary", "brand"))]


def _shade(hex_: str, f: float) -> str:
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    if f < 0:
        r, g, b = (round(c * (1 + f)) for c in (r, g, b))
    else:
        r, g, b = (round(c + (255 - c) * f) for c in (r, g, b))
    return f"#{r:02X}{g:02X}{b:02X}"


def _lum(hex_: str) -> float:
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def parse(design_md: str) -> dict:
    theme: dict = {}
    sources: dict = {}
    for line in design_md.splitlines():
        if not line.startswith("|") or "---" in line:
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        hexes = HEX.findall(line)
        if not hexes or not cells:
            continue
        role = cells[0].lower()
        for slot, words in ROLES:
            if slot not in theme and any(w in role for w in words):
                if slot == "page" and len(hexes) > 1:  # "Cream, off-white | #F8E9CF, #FAFAFA": tint for panels, lightest for page
                    lightest = max(hexes, key=_lum)
                    theme["page"] = lightest
                    theme["paper"] = min(hexes, key=_lum)
                else:
                    theme[slot] = hexes[0]
                sources[slot] = cells[0]
                break
    m = re.search(r"Headings?:\s*\*\*([^*]+)\*\*", design_md)
    if m:
        theme["heading_font"] = m.group(1).strip()
    m = re.search(r"Body[^:\n]*:\s*\*\*([^*]+)\*\*", design_md)
    if m:
        theme["body_font"] = m.group(1).strip()
    theme["found_from"] = sources
    return theme


def build(root: Path) -> dict:
    root = Path(root)
    out = root / "brand_theme.json"
    if out.exists():
        cur = json.loads(out.read_text(encoding="utf-8"))
        if cur.get("locked"):
            return cur
    design = root / "brand_brain" / "07_design.md"
    found = parse(design.read_text(encoding="utf-8")) if design.exists() else {}
    theme = {**DEFAULT, **{k: v for k, v in found.items() if v}}
    ws = root / "workspace.yaml"
    meta = (yaml.safe_load(ws.read_text(encoding="utf-8")) or {}) if ws.exists() else {}
    bj = root / "brand_brain.json"
    brain = json.loads(bj.read_text(encoding="utf-8")) if bj.exists() else {}
    theme["name"] = (brain.get("identity") or {}).get("name") or brain.get("name") or meta.get("display_name") or meta.get("brand") or root.name
    if "paper" not in found:
        theme["paper"] = _shade(theme["accent"], 0.85)
    # Derived colours that stay readable: a darker accent for text and "wins" bars, a light tint for panels.
    theme["accent_text"] = theme["accent"]
    f = -0.1
    while contrast(theme["accent_text"], theme["page"]) < 4.5 and f > -0.9:
        theme["accent_text"] = _shade(theme["accent"], f)
        f -= 0.1
    f = 0.45
    theme["muted"] = _shade(theme["ink"], f)
    while contrast(theme["muted"], theme["page"]) < 4.5 and f > 0:
        f -= 0.05
        theme["muted"] = _shade(theme["ink"], max(f, 0))
    theme["line"] = _shade(theme["ink"], 0.82)
    theme["source"] = "brand_brain/07_design.md" if found else "default (07_design.md has no colour table yet)"
    theme["locked"] = False
    out.write_text(json.dumps(theme, indent=1, ensure_ascii=False), encoding="utf-8")
    return theme


if __name__ == "__main__":
    t = build(Path(sys.argv[1]))
    print(json.dumps({k: v for k, v in t.items() if k != "found_from"}, ensure_ascii=False))
