# ADR-002: Golden Path Registry & Proof-Gated Changes

**Status:** Accepted (Enforced in CI)

## Law
Every flow that must never break (`GP-1` through `GP-8`) is registered in **`specs/registry.json`** with its entry points, mutated state, owner files, TLA+ spec, unit tests, seeded-DB E2E test, and fuzz marker.

1. A change touching a Golden Path may merge **only** when that path's TLA+ spec, broken-config negative proof, unit tests, seeded-DB E2E test, and boundary fuzz tests all pass.
2. A change touching shared core files (`core_files` or `protected_guard_files`) triggers the **full** verification run across all 8 paths.
3. A change touching no Golden Path or core files stays fast (lint + guard checks only, via `tools/affected_paths.py`).

## Enforcement
- `tools/affected_paths.py` maps `git diff` to exact required tests and TLA+ checks.
- `.github/workflows/ci.yml` executes the computed plan automatically on every push and pull request.
