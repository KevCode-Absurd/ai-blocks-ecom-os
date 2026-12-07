"""Map changed files to affected Golden Paths for fast, exact CI execution (ADR-002).

- Touching no Golden Path or core files -> fast mode (guards + lint only, runs in seconds).
- Touching specific GP-k owner files -> selective mode (runs only GP-k tests, E2E, TLC, fuzz).
- Touching core shared files or guard files -> full mode (runs all 8 paths + full suite).
"""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
REGISTRY = REPO / "specs" / "registry.json"


@dataclass(frozen=True)
class RunPlan:
    mode: str  # "fast" | "selective" | "full"
    changed: list[str]
    affected_paths: list[str]
    unit_tests: list[str]
    e2e_tests: list[str]
    fuzz_markers: list[str]
    tla_paths: list[str]


def git_changed_files(base: str | None, *, working: bool = False) -> list[str]:
    if working:
        proc = subprocess.run(["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True, check=False)
        files: set[str] = set()
        for line in proc.stdout.splitlines():
            if len(line) >= 4:
                files.add(line[3:].split(" -> ")[-1].strip().strip('"').replace("\\", "/"))
        return sorted(files)
    ref = base or "HEAD~1"
    proc = subprocess.run(["git", "diff", "--name-only", f"{ref}...HEAD"], cwd=REPO, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        proc = subprocess.run(["git", "diff", "--name-only", "HEAD"], cwd=REPO, capture_output=True, text=True, check=False)
    return sorted({ln.strip().replace("\\", "/") for ln in proc.stdout.splitlines() if ln.strip()})


def plan_for_files(changed: list[str]) -> RunPlan:
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    core_files = set(reg["core_files"]) | set(reg["protected_guard_files"])
    all_paths = reg["paths"]

    if any(f in core_files for f in changed):
        return RunPlan(
            mode="full",
            changed=changed,
            affected_paths=[p["id"] for p in all_paths],
            unit_tests=["core/test"],
            e2e_tests=[p["e2e_test"] for p in all_paths],
            fuzz_markers=[p["fuzz_marker"] for p in all_paths],
            tla_paths=[p["id"] for p in all_paths],
        )

    matched_ids: list[str] = []
    unit_tests: list[str] = []
    e2e_tests: list[str] = []
    fuzz_markers: list[str] = []

    for entry in all_paths:
        owners = set(entry["owner_files"])
        specs = {entry["tla_spec"], entry["tla_cfg"], entry["tla_broken_cfg"]}
        tests = set(entry["unit_tests"]) | {entry["e2e_test"]}
        if any(f in owners or f in specs or f in tests for f in changed):
            matched_ids.append(entry["id"])
            for ut in entry["unit_tests"]:
                if ut not in unit_tests:
                    unit_tests.append(ut)
            e2e_tests.append(entry["e2e_test"])
            fuzz_markers.append(entry["fuzz_marker"])

    if not matched_ids:
        return RunPlan(
            mode="fast",
            changed=changed,
            affected_paths=[],
            unit_tests=[],
            e2e_tests=[],
            fuzz_markers=[],
            tla_paths=[],
        )

    return RunPlan(
        mode="selective",
        changed=changed,
        affected_paths=matched_ids,
        unit_tests=unit_tests,
        e2e_tests=e2e_tests,
        fuzz_markers=fuzz_markers,
        tla_paths=matched_ids,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compute affected Golden Paths from changed files.")
    parser.add_argument("--base", default=None, help="Git base ref (e.g. origin/main)")
    parser.add_argument("--working", action="store_true", help="Inspect uncommitted changes")
    parser.add_argument("--files", nargs="*", help="Explicit file list instead of git diff")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    args = parser.parse_args(argv)

    changed = args.files if args.files is not None else git_changed_files(args.base, working=args.working)
    plan = plan_for_files(changed)
    payload = {
        "mode": plan.mode,
        "changed": plan.changed,
        "affected_paths": plan.affected_paths,
        "unit_tests": plan.unit_tests,
        "e2e_tests": plan.e2e_tests,
        "fuzz_markers": plan.fuzz_markers,
        "tla_paths": plan.tla_paths,
    }
    if args.as_json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"mode={plan.mode} affected={','.join(plan.affected_paths) or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
