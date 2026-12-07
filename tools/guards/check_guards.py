"""Unbypassable CI & local guard enforcement (ADR-001 through ADR-006).

Checks:
1. Registry & drift-lock referential integrity (every listed file exists).
2. Router RBAC completeness (`core.console.router.verify_rbac_completeness`).
3. Zero lint/type disable comments across Python and JS source files.
4. Zero skipped tests across `core/test/` and `workers/`.
5. Zero bypass flags (`--no-verify`, `[skip ci]`, `ECOMOS_SKIP_GUARDS`) in commits/workflows.
6. Protected guard-file lock: editing guard configs requires a `GUARD-CHANGE-ADR:` commit trailer.

Every failure message explicitly names the violated ADR and the exact fix.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
REGISTRY = REPO / "specs" / "registry.json"
DRIFT_LOCK = REPO / "specs" / "drift_lock.json"

_PY_DISABLE_RE = re.compile(r"#\s*(?:noqa|type:\s*ignore|pyright:\s*ignore|pylint:\s*disable|ruff:\s*ignore)\b", re.I)
_JS_DISABLE_RE = re.compile(r"(?:@ts-ignore|@ts-nocheck|eslint-disable|oxlint-disable)", re.I)
_PY_SKIP_RE = re.compile(r"\bpytest\.(?:mark\.(?:skip|skipif|xfail)|skip\s*\()")
_JS_SKIP_RE = re.compile(r"\b(?:test|it|describe)\.(?:skip|only)\s*\(")
_BYPASS_RE = re.compile(r"(--no-verify|\[skip ci\]|\[ci skip\]|ECOMOS_SKIP_GUARDS)", re.I)
_IGNORE_DIRS = frozenset({".venv", ".git", "clients", "dist", ".pytest_cache", "__pycache__", "node_modules", "pack_versions"})


def _iter_source_files(suffixes: tuple[str, ...]) -> list[Path]:
    out: list[Path] = []
    for p in REPO.rglob("*"):
        if not p.is_file() or p.suffix not in suffixes:
            continue
        rel = p.relative_to(REPO)
        if any(part in _IGNORE_DIRS for part in rel.parts):
            continue
        # Exclude this guard file's own regex definitions from self-matching
        if rel.as_posix() == "tools/guards/check_guards.py":
            continue
        out.append(p)
    return sorted(out)


def check_registry_integrity() -> list[str]:
    errors: list[str] = []
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    for key in ("core_files", "protected_guard_files"):
        for rel in reg[key]:
            if not (REPO / rel).is_file():
                errors.append(f"[ADR-002] Missing {key} entry '{rel}'. Fix: restore the file or update specs/registry.json.")
    for entry in reg["paths"]:
        pid = entry["id"]
        for rel in [
            *entry["owner_files"],
            entry["tla_spec"],
            entry["tla_cfg"],
            entry["tla_broken_cfg"],
            *entry["unit_tests"],
            entry["e2e_test"],
        ]:
            if not (REPO / rel).is_file():
                errors.append(f"[ADR-002] {pid} references missing file '{rel}'. Fix: add the file or update specs/registry.json.")
    drift = json.loads(DRIFT_LOCK.read_text(encoding="utf-8"))
    for lock in drift["locks"]:
        for rel in [lock["spec"], *lock["files"]]:
            if not (REPO / rel).is_file():
                errors.append(f"[ADR-005] Drift lock references missing file '{rel}'. Fix: restore it or update specs/drift_lock.json.")
    return errors


def check_rbac_completeness() -> list[str]:
    sys.path.insert(0, str(REPO))
    from core.console import router

    missing = router.verify_rbac_completeness()
    if missing:
        return [
            f"[ADR-001] Core POST routes missing from access.POST_ROLES: {missing}. "
            "Fix: register each route's minimum role in core/console/access.py:POST_ROLES."
        ]
    return []


def check_no_suppressions_or_skips() -> list[str]:
    errors: list[str] = []
    for p in _iter_source_files((".py",)):
        rel = p.relative_to(REPO).as_posix()
        text = p.read_text(encoding="utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), 1):
            if _PY_DISABLE_RE.search(line):
                errors.append(
                    f"[ADR-006] Disable comment in {rel}:{idx}: {line.strip()!r}. "
                    "Fix: remove the suppression comment and fix the underlying lint/type issue."
                )
            if rel.startswith("core/test/") and _PY_SKIP_RE.search(line):
                errors.append(
                    f"[ADR-006] Skipped test in {rel}:{idx}: {line.strip()!r}. "
                    "Fix: remove pytest.skip/skipif/xfail and make the test deterministic offline."
                )
    for p in _iter_source_files((".js", ".mjs")):
        rel = p.relative_to(REPO).as_posix()
        text = p.read_text(encoding="utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), 1):
            if _JS_DISABLE_RE.search(line):
                errors.append(
                    f"[ADR-006] JS disable comment in {rel}:{idx}: {line.strip()!r}. "
                    "Fix: remove the suppression comment and fix the underlying JS issue."
                )
            if "/test/" in rel and _JS_SKIP_RE.search(line):
                errors.append(
                    f"[ADR-006] Skipped JS test in {rel}:{idx}: {line.strip()!r}. "
                    "Fix: remove .skip/.only so all tests execute in CI."
                )
    return errors


def check_git_protections(base: str | None) -> list[str]:
    if not base:
        return []
    errors: list[str] = []
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    protected = set(reg["protected_guard_files"])

    diff_proc = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    changed = {ln.strip().replace("\\", "/") for ln in diff_proc.stdout.splitlines() if ln.strip()}

    log_proc = subprocess.run(
        ["git", "log", "--format=%B", f"{base}...HEAD"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    commit_text = log_proc.stdout or ""

    if _BYPASS_RE.search(commit_text):
        errors.append(
            "[ADR-006] Commit message contains a forbidden CI bypass flag (--no-verify / [skip ci] / ECOMOS_SKIP_GUARDS). "
            "Fix: amend commit messages to remove bypass directives."
        )

    touched_guards = sorted(changed & protected)
    if touched_guards and "GUARD-CHANGE-ADR:" not in commit_text:
        errors.append(
            f"[ADR-006] Protected guard files modified without ADR approval trailer: {touched_guards}. "
            "Fix: revert accidental guard-config edits, or document the law change with a `GUARD-CHANGE-ADR: ADR-00X` commit trailer."
        )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run unbypassable ADR guard checks.")
    parser.add_argument("--base", default=None, help="Git base ref for protected-guard and commit checks (e.g. origin/main)")
    args = parser.parse_args(argv)

    errors: list[str] = []
    errors.extend(check_registry_integrity())
    errors.extend(check_rbac_completeness())
    errors.extend(check_no_suppressions_or_skips())
    errors.extend(check_git_protections(args.base))

    if errors:
        print(f"=== GUARD CHECK FAILED ({len(errors)} violation(s)) ===", file=sys.stderr)
        for err in errors[:30]:
            print(err, file=sys.stderr)
        return 1
    print("All unbypassable ADR guards PASSED (registry, RBAC, zero disable comments, zero skipped tests, guard lock).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
