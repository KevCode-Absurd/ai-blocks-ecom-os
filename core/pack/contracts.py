"""Contract checks for the pack's own files. Each returns a list of problems in plain words (empty = pass).

    python -m core.pack contracts [--agent d2c-meta-media-buyer]

Checked: agent.yaml, tuning.yaml (every default inside its own range, and the [hard] limits from rules.md
not loosened), data_contract.yaml, agency/brands.example.yaml (and agency/brands.yaml if present) and
manifest.json. Tests in core/test/test_phase0_contracts.py run the same checks.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from core.pack.agency import BRAND_ID
from core.pack.manifest import FORBIDDEN, SEMVER

REPO = Path(__file__).resolve().parents[2]
SKILLS = ["signal-qa", "data-analyst", "account-auditor", "creative-intel", "decision-planner",
          "experiment-manager", "deployer", "record-keeper", "simulator"]
MARGIN_TIERS = ("POAS_EXACT", "POAS_ESTIMATED", "ROAS_MER_FALLBACK")  # Law 4: the 3-tier margin cascade
IF_MISSING = {"block", "degrade", "fallback", "default", "simulate_for_demo"}
STORES = ("shopify", "woocommerce", "magento", "bigcommerce", "custom", "custom_rails", "unknown")
CURRENCIES = ("INR", "USD", "EUR", "GBP", "AED", "AUD", "CAD", "SGD")
# [hard] rules from rules.md that tuning.yaml ranges may never loosen.
HARD_LIMITS = {
    "decisions.max_scale_pct_48h": ("max", 20),       # R4: never more than 20% in 48 hours
    "decisions.kill_floor_cpa_multiple": ("min", 1.5),  # R5: never kill before 1.5x target CPA spent
}

AGENT_SCHEMA = {
    "type": "object",
    "required": ["id", "name", "version", "orchestrator", "skills", "never"],
    "properties": {
        "id": {"type": "string", "pattern": BRAND_ID.pattern},
        "name": {"type": "string", "minLength": 3},
        "version": {"type": "string", "pattern": SEMVER.pattern},
        "orchestrator": {
            "type": "object",
            "required": ["autonomy_levels_allowed", "default_autonomy_level", "rules", "validators"],
            "properties": {"autonomy_levels_allowed": {"type": "array", "items": {"enum": [1, 2]}, "minItems": 1}},
        },
        "skills": {"type": "array", "items": {"type": "object", "required": ["id", "purpose", "tools"],
                                              "properties": {"id": {"enum": SKILLS}, "tools": {"type": "array", "minItems": 1}}}},
        "never": {"type": "array", "minItems": 1, "items": {"type": "string"}},
    },
}

BRANDS_SCHEMA = {
    "type": "object",
    "required": ["version", "brands"],
    "properties": {
        "version": {"const": 1},
        "mode": {"enum": ["single_brand", "agency"]},
        "brands": {"type": "array", "items": {
            "type": "object", "required": ["id", "agent", "currency", "store_platform"],
            "properties": {"id": {"type": "string", "pattern": BRAND_ID.pattern}, "currency": {"enum": list(CURRENCIES)},
                           "store_platform": {"enum": list(STORES)}}}},
    },
}

MANIFEST_SCHEMA = {
    "type": "object",
    "required": ["schema", "agent", "version", "file_count", "pack_sha256", "files"],
    "properties": {
        "schema": {"const": "aib.pack.manifest/1"},
        "version": {"type": "string", "pattern": SEMVER.pattern},
        "pack_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "files": {"type": "object", "minProperties": 1, "additionalProperties": {"type": "string", "pattern": "^[0-9a-f]{64}$"}},
    },
}


def _schema(data, schema, label) -> list[str]:
    import jsonschema
    v = jsonschema.Draft202012Validator(schema)
    return [f"{label}: {'/'.join(map(str, e.absolute_path)) or '(top)'}: {e.message}" for e in v.iter_errors(data)]


def _yaml(p: Path):
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def check_agent(agent_dir: Path) -> list[str]:
    a = _yaml(agent_dir / "agent.yaml")
    out = _schema(a, AGENT_SCHEMA, "agent.yaml")
    if out:
        return out
    ids = [s["id"] for s in a["skills"]]
    if sorted(ids) != sorted(SKILLS):
        out.append(f"agent.yaml: skills must be exactly the 8 pack skills, got {ids}")
    for s in ids:
        if not (agent_dir / "skills" / s / "SKILL.md").exists():
            out.append(f"skills/{s}/SKILL.md is missing")
    o = a["orchestrator"]
    if o["default_autonomy_level"] not in o["autonomy_levels_allowed"]:
        out.append("agent.yaml: default_autonomy_level is not in autonomy_levels_allowed")
    for f in (o["rules"], o["validators"]):
        if not (agent_dir / f).exists():
            out.append(f"agent.yaml names {f}, which is missing")
    rules = (agent_dir / o["rules"]).read_text(encoding="utf-8") if (agent_dir / o["rules"]).exists() else ""
    if "[hard]" not in rules:
        out.append("rules.md has no [hard] rules")
    return out


def _knobs(d: dict, prefix: str = ""):
    for k, v in (d or {}).items():
        if isinstance(v, dict) and "value" in v:
            yield prefix + k, v
        elif isinstance(v, dict):
            yield from _knobs(v, prefix + k + ".")


def check_tuning(agent_dir: Path) -> list[str]:
    out = []
    knobs = dict(_knobs(_yaml(agent_dir / "tuning.yaml")))
    if not knobs:
        return ["tuning.yaml has no knobs"]
    for name, k in knobs.items():
        if not str(k.get("why", "")).strip():
            out.append(f"tuning.yaml {name}: needs a `why`")
        vals = k["value"] if isinstance(k["value"], list) else [k["value"]]
        if "choices" in k:
            bad = [v for v in vals if v not in k["choices"]]
            if bad:
                out.append(f"tuning.yaml {name}: default {bad} not in its choices")
        if "min" in k and "max" in k and k["min"] > k["max"]:
            out.append(f"tuning.yaml {name}: min is above max")
        for v in vals:
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                if "min" in k and v < k["min"] or "max" in k and v > k["max"]:
                    out.append(f"tuning.yaml {name}: default {v} is outside {k.get('min')}..{k.get('max')}")
        if "choices" not in k and "min" not in k and "max" not in k and not isinstance(k["value"], str):
            out.append(f"tuning.yaml {name}: needs a range (min/max) or choices")
    for name, (side, limit) in HARD_LIMITS.items():
        k = knobs.get(name)
        if k is None:
            out.append(f"tuning.yaml {name}: [hard] knob is missing")
        elif side == "max" and k.get("max", float("inf")) > limit or side == "min" and k.get("min", float("-inf")) < limit:
            out.append(f"tuning.yaml {name}: range loosens the [hard] {side} of {limit}")
    level = knobs.get("autonomy.level")
    if level and any(c not in (1, 2) for c in level.get("choices", [])):
        out.append("tuning.yaml autonomy.level: choices beyond 1 and 2 are not allowed")
    return out


def check_data_contract(agent_dir: Path) -> list[str]:
    out = []
    d = _yaml(agent_dir / "data_contract.yaml")
    if not isinstance(d, dict) or not isinstance(d.get("inputs"), dict) or not d["inputs"]:
        return ["data_contract.yaml: needs a non-empty `inputs` map"]
    for name, i in d["inputs"].items():
        for key in ("label", "needed_by", "if_missing"):
            if key not in i:
                out.append(f"data_contract.yaml {name}: missing `{key}`")
        tiers = i.get("tiers") or {}
        if "files" not in i and not tiers:
            out.append(f"data_contract.yaml {name}: needs `files` or margin `tiers`")
        if tiers and list(tiers) != list(MARGIN_TIERS):
            out.append(f"data_contract.yaml {name}: tiers must be {list(MARGIN_TIERS)} in that order")
        tier_files = [f for t in tiers.values() for f in (t or {}).get("files", [])]
        if i.get("if_missing") not in IF_MISSING:
            out.append(f"data_contract.yaml {name}: if_missing must be one of {sorted(IF_MISSING)}")
        for s in i.get("needed_by", []):
            if s not in SKILLS:
                out.append(f"data_contract.yaml {name}: needed_by names unknown skill {s}")
        for f in i.get("files", []) + i.get("optional_files", []) + tier_files:
            if Path(f).is_absolute() or ".." in Path(f).parts:
                out.append(f"data_contract.yaml {name}: {f} must be a path inside the brand folder")
        if i.get("if_missing") == "block" and "ask" not in i:
            out.append(f"data_contract.yaml {name}: a blocking input needs an `ask` for the owner")
    return out


def check_brands(p: Path) -> list[str]:
    d = _yaml(p)
    out = _schema(d, BRANDS_SCHEMA, p.name)
    ids = [b.get("id") for b in (d or {}).get("brands", [])]
    if len(ids) != len(set(ids)):
        out.append(f"{p.name}: brand ids must be unique")
    return out


def check_manifest(agent_dir: Path) -> list[str]:
    p = agent_dir / "manifest.json"
    if not p.exists():
        return ["manifest.json is missing; run: python -m core.pack manifest"]
    m = json.loads(p.read_text(encoding="utf-8"))
    out = _schema(m, MANIFEST_SCHEMA, "manifest.json")
    if out:
        return out
    if m["version"] != str(_yaml(agent_dir / "agent.yaml")["version"]):
        out.append("manifest.json version differs from agent.yaml")
    if m["file_count"] != len(m["files"]):
        out.append("manifest.json file_count differs from the file list")
    for f in m["files"]:
        if f.split("/")[0] in FORBIDDEN or re.search(r"(^|/)\.env$|\.duckdb$|_PRIVATE\.", f):
            out.append(f"manifest.json lists a private path: {f}")
    return out


def check_all(agent: str = "d2c-meta-media-buyer", repo: Path = REPO) -> list[str]:
    a = repo / "agents" / agent
    out = check_agent(a) + check_tuning(a) + check_data_contract(a) + check_manifest(a)
    for p in (repo / "agency" / "brands.example.yaml", repo / "agency" / "brands.yaml"):
        if p.exists():
            out += check_brands(p)
    return out


def cmd_contracts(a) -> int:
    problems = check_all(a.agent)
    for p in problems:
        print("FAIL", p)
    if not problems:
        print(f"contracts pass: agent.yaml, tuning.yaml, data_contract.yaml, brands, manifest.json ({a.agent})")
    return 1 if problems else 0
