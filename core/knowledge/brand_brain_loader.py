"""Load the Brand Brain pieces a skill needs, per agents/<agent>/brand_brain_map.yaml.

    from core.knowledge.brand_brain_loader import load_for_skill
    parts = load_for_skill(ws.root, "creative-intel")   # [{"ref", "level", "status", "text"}]

A ref is "file.md" (whole file), "file.md#Heading" (every "## " section whose heading starts with
that text, down to the next "## "), or "dir/" (a listing of the files in it, not their contents).
Missing files or sections come back with status "missing" so the skill says so and asks the
owner question from 13_open_questions.md instead of guessing.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from core.engine.workspace import AGENT_DIR


def load_map(agent_dir: Path = AGENT_DIR) -> dict:
    p = agent_dir / "brand_brain_map.yaml"
    return yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}


def section(text: str, heading: str) -> str | None:
    """All '## ' sections whose heading starts with `heading`, each down to the next '## '."""
    parts = re.split(r"(?m)^(?=## )", text)
    hits = [p for p in parts if p.startswith("## ") and p[3:].strip().startswith(heading)]
    return "\n\n".join(h.rstrip() for h in hits) if hits else None


def resolve(root: Path, ref: str) -> tuple[str, str]:
    bb = root / "brand_brain"
    if ref == "brand_brain.json":
        p = root / "brand_brain.json"
        return ("present", p.read_text(encoding="utf-8")) if p.exists() else ("missing", "")
    if ref.endswith("/"):
        d = bb / ref
        if not d.exists():
            return "missing", ""
        return "present", "Files (open only if needed): " + ", ".join(sorted(f.name for f in d.iterdir()))
    name, _, head = ref.partition("#")
    p = bb / name.strip()
    if not p.exists():
        return "missing", ""
    text = p.read_text(encoding="utf-8")
    if not head:
        return "present", text
    s = section(text, head.strip())
    return ("present", s) if s else ("missing", "")


def load_for_skill(root: str | Path, skill: str, include_optional: bool = False) -> list[dict]:
    root = Path(root)
    m = load_map()
    if not m:
        return []
    spec = (m.get("skills") or {}).get(skill, {})
    refs = [(r, "always") for r in m.get("always", [])] + [(r, "must") for r in spec.get("must", [])]
    if include_optional:
        refs += [(r, "optional") for r in spec.get("optional", [])]
    out, seen = [], set()
    for ref, level in refs:
        ref = str(ref).split("  #")[0].strip()
        if ref in seen:
            continue
        seen.add(ref)
        status, text = resolve(root, ref)
        out.append({"ref": ref, "level": level, "status": status, "text": text})
    return out


def optional_refs(skill: str) -> list[str]:
    spec = (load_map().get("skills") or {}).get(skill, {})
    return [str(r).split("  #")[0].strip() for r in spec.get("optional", [])]
