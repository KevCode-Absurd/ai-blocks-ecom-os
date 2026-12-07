"""CI drift lock: blocks changes to modeled Golden Path code without spec update (ADR-005).

Reads `specs/drift_lock.json` and compares changed files from `git diff --name-only <base>...HEAD`
(or staged/working tree when `--working` is set). Every error names the exact spec to update.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DRIFT_LOCK = REPO / "specs" / "drift_lock.json"


def changed_files(base: str | None, *, working: bool = False) -> set[str]:
    if working:
        cmd = ["git", "status", "--porcelain"]
        proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, check=False)
        out: set[str] = set()
        for line in proc.stdout.splitlines():
            if len(line) >= 4:
                path_part = line[3:].split(" -> ")[-1].strip().strip('"')
                out.add(path_part.replace("\\", "/"))
        return out

    ref = base or "HEAD~1"
    cmd = ["git", "diff", "--name-only", f"{ref}...HEAD"]
    proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        proc = subprocess.run(["git", "diff", "--name-only", "HEAD"], cwd=REPO, capture_output=True, text=True, check=False)
    return {ln.strip().replace("\\", "/") for ln in proc.stdout.splitlines() if ln.strip()}


def check_drift(touched: set[str]) -> list[str]:
    lock_cfg = json.loads(DRIFT_LOCK.read_text(encoding="utf-8"))
    errors: list[str] = []
    for entry in lock_cfg["locks"]:
        pid = str(entry["path_id"])
        spec = str(entry["spec"])
        modeled = [str(f) for f in entry["files"]]
        hit_code = [f for f in modeled if f in touched]
        if hit_code and spec not in touched:
            errors.append(
                f"[DRIFT LOCK {pid}] Modeled code changed without updating its formal spec:\n"
                f"  Changed files: {', '.join(hit_code)}\n"
                f"  Required spec: {spec}\n"
                f"  Fix: Review and update {spec} to match the new state transition/invariant, "
                f"then run `python specs/verify_specs.py --paths {pid}`."
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify TLA+ spec drift lock against git diff.")
    parser.add_argument("--base", default=None, help="Git base ref (e.g. origin/main)")
    parser.add_argument("--working", action="store_true", help="Inspect uncommitted working tree changes")
    args = parser.parse_args(argv)
    touched = changed_files(args.base, working=args.working)
    errs = check_drift(touched)
    if errs:
        for e in errs:
            print(e, file=sys.stderr)
        return 1
    print(f"Drift lock OK ({len(touched)} touched files checked against specs/drift_lock.json).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
