"""Readiness check: what data does this brand have, what runs at what strength, what must we ask for?

Reads the agent's data_contract.yaml, looks in the brand workspace, and returns one status
per input (present / simulated / default / fallback / missing) plus the owner questions for
everything missing. The orchestrator runs this before every job and writes
outputs/data_requests.md, so the agent asks the owner for data in plain words instead of
guessing or silently using weaker numbers.

Usage:
    python -m core.orchestrator.readiness clients/brand-01
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

from core.engine.workspace import AGENT_DIR, Workspace


def load_contract(agent_dir: Path = AGENT_DIR) -> dict:
    return yaml.safe_load((agent_dir / "data_contract.yaml").read_text(encoding="utf-8"))


def _exists(ws: Workspace, rel: str) -> bool:
    p = ws.root / rel
    return p.is_dir() and any(p.iterdir()) if rel.endswith("/") else p.exists()


def check(ws: Workspace, contract: dict | None = None) -> dict:
    contract = contract or load_contract()
    results = {}
    for key, spec in contract["inputs"].items():
        r = {"label": spec["label"], "needed_by": spec.get("needed_by", []), "unlocks": spec.get("unlocks", [])}
        if "tiers" in spec:  # cogs: walk down the cascade
            for tier, t in spec["tiers"].items():
                if not t["files"] or all(_exists(ws, f) for f in t["files"]):
                    r["status"] = "present" if tier == "POAS_EXACT" else "fallback"
                    r["tier"] = tier
                    break
        else:
            files = spec.get("files", [])
            present = [f for f in files if _exists(ws, f)]
            if files and len(present) == len(files):
                r["status"] = "present"
            elif spec.get("if_missing") == "simulate_for_demo" and _exists(ws, "inputs/simulated/" + Path(files[0]).name):
                r["status"] = "simulated"
            elif spec.get("if_missing") == "default":
                r["status"] = "default"
            elif present:
                r["status"] = "partial"
                r["missing_files"] = [f for f in files if f not in present]
            else:
                r["status"] = "missing"
        if key == "targets" and r["status"] == "present":
            side = ws.root / "brand_brain.assumptions.json"
            if side.exists():
                assumed = json.loads(side.read_text(encoding="utf-8")).get("assumed", {})
                if any(k.startswith(("guardrails", "economics.target")) for k in assumed):
                    r["status"] = "default"
                    r["assumed"] = assumed
                    spec = {**spec, "degrade_note": "Targets were inferred from the brand's own data and plan; tickets use them, but the owner must confirm."}
        r["effect"] = {
            "present": "full strength",
            "fallback": spec.get("degrade_note", ""),
            "simulated": spec.get("degrade_note", ""),
            "default": spec.get("degrade_note", ""),
            "partial": spec.get("degrade_note", "some files missing"),
            "missing": "BLOCKS the job" if spec.get("if_missing") == "block" else spec.get("degrade_note", ""),
        }[r["status"]]
        if r["status"] != "present" and "ask" in spec:
            r["ask"] = spec["ask"]
        results[key] = r
    blocked = [k for k, r in results.items() if r["status"] == "missing" and contract["inputs"][k].get("if_missing") == "block"]
    return {"ready": not blocked, "blocked_by": blocked, "inputs": results}


def requests_markdown(report: dict, brand: str) -> str:
    asks = [(k, r) for k, r in report["inputs"].items() if "ask" in r]
    out = [f"# Data requests for {brand}", ""]
    if report["blocked_by"]:
        out += [f"**Blocked until we have:** {', '.join(report['blocked_by'])}.", ""]
    if not asks:
        return "\n".join(out + ["Nothing to ask: every input is present."])
    out += ["Ask the owner these, most valuable first. Until then the agent runs as described under 'Now'.", ""]
    order = {"missing": 0, "simulated": 1, "fallback": 2, "default": 3, "partial": 4}
    for i, (k, r) in enumerate(sorted(asks, key=lambda kv: order.get(kv[1]["status"], 9)), 1):
        a = r["ask"]
        out.append(f"## {i}. {a['question']}")
        out.append(f"- **Why:** {a.get('why', '')}")
        if r.get("unlocks"):
            out.append(f"- **Unlocks:** {', '.join(r['unlocks'])}")
        out.append(f"- **Now:** {r['status']}. {r['effect']}")
        how = a.get("how")
        if isinstance(how, dict):
            out.append("- **How to get it:**")
            for platform, text in how.items():
                text = str(text).strip()
                out.append(f"  - {platform}: " + (f"\n\n```sql\n{text}\n```\n" if "\n" in text else text))
        elif how:
            out.append(f"- **How to get it:** {how}")
        if a.get("template"):
            out.append(f"- **Template:** `{a['template']}`")
        out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    ws = Workspace(argv[0])
    rep = check(ws)
    (ws.outputs / "readiness.json").write_text(json.dumps(rep, indent=2), encoding="utf-8")
    md = requests_markdown(rep, ws.root.name)
    (ws.outputs / "data_requests.md").write_text(md, encoding="utf-8")
    for k, r in rep["inputs"].items():
        print(f"{r['status']:>9}  {k}")
    print("READY" if rep["ready"] else f"BLOCKED by {rep['blocked_by']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
