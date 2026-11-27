"""Tuning: the pack's knobs (agents/<agent>/tuning.yaml) merged with a brand's overrides (clients/<brand>/tuning.yaml).

    from core.engine.tuning import Tuning
    t = Tuning(ws.root)
    t.get("creative.library_min_spend")          # brand value if set and valid, else the pack default

A brand file holds plain values in the same nesting, e.g.
    creative:
      library_min_spend: 25000
Values outside the pack's min/max or choices are refused (`problems()` lists them and `get` falls back to the
default), so a brand can tune the agent but cannot loosen a [hard] rule from rules.md.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from core.engine.workspace import AGENT_DIR


def _flatten(d: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in (d or {}).items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and "value" in v:
            out[key] = v
        elif isinstance(v, dict):
            out.update(_flatten(v, key + "."))
        else:
            out[key] = v
    return out


class Tuning:
    def __init__(self, workspace_root: str | Path | None = None, agent_dir: Path = AGENT_DIR):
        p = agent_dir / "tuning.yaml"
        self.spec = _flatten(yaml.safe_load(p.read_text(encoding="utf-8"))) if p.exists() else {}
        self.brand, self.from_expert = {}, set()
        if workspace_root is not None:
            x = Path(workspace_root) / "tuning.expert.yaml"  # compiled from expert inputs (core/expert)
            if x.exists():
                self.brand = _flatten(yaml.safe_load(x.read_text(encoding="utf-8")) or {})
                self.from_expert = set(self.brand)
            b = Path(workspace_root) / "tuning.yaml"
            if b.exists():
                own = _flatten(yaml.safe_load(b.read_text(encoding="utf-8")) or {})
                self.from_expert -= set(own)
                self.brand.update(own)
        self._problems = [msg for k, v in self.brand.items() if (msg := self._check(k, v))]

    def _check(self, key: str, val) -> str | None:
        s = self.spec.get(key)
        if s is None:
            return f"{key}: not a knob this agent has (see tuning.yaml)"
        vals = val if isinstance(val, list) else [val]
        if "choices" in s and any(v not in s["choices"] for v in vals):
            return f"{key}: {val!r} is not one of {s['choices']}"
        for v in vals:
            if "min" in s and isinstance(v, (int, float)) and v < s["min"]:
                return f"{key}: {v} is below the allowed minimum {s['min']}"
            if "max" in s and isinstance(v, (int, float)) and v > s["max"]:
                return f"{key}: {v} is above the allowed maximum {s['max']}"
            if ("min" in s or "max" in s) and not isinstance(v, (int, float)):
                return f"{key}: {v!r} must be a number"
        return None

    def problems(self) -> list[str]:
        return list(self._problems)

    def get(self, key: str, default=None):
        s = self.spec.get(key)
        if key in self.brand and self._check(key, self.brand[key]) is None:
            return self.brand[key]
        if s is not None:
            return s["value"]
        return default

    def source(self, key: str) -> str:
        if key in self.brand and self._check(key, self.brand[key]) is None:
            return "expert input" if key in self.from_expert else "brand"
        return "pack default"

    def table(self) -> list[dict]:
        return [{"knob": k, "value": self.get(k), "set_by": self.source(k), "default": s["value"], "why": s.get("why", "")}
                for k, s in self.spec.items()]
