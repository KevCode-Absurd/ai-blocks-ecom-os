# ADR-005: Formal Specs, Negative Proofs, DB Trace Validation & Drift Lock

**Status:** Accepted (Enforced by TLC & CI)

## Law
1. Every Golden Path (`GP-1`..`GP-8`) has a formal TLA+ state machine (`specs/tla/GP*.tla`) verified exhaustively by TLC (`specs/verify_specs.py`).
2. Every spec ships a **broken config** (`*_broken.cfg`) that **must fail TLC** — proving the specification actually catches invariant violations rather than passing vacuously.
3. Every E2E test records real DuckDB, SQLite, and JSONL writes through `specs/trace_validator.py` and checks them against its path's invariants.
4. **Drift Lock (`specs/drift_lock.json` + `specs/check_drift.py`):** Modifying any modeled owner file without updating its paired `.tla` spec fails CI.

## Enforcement
- `python specs/verify_specs.py` (16 TLC runs: 8 PASS, 8 BROKEN-CAUGHT).
- `python specs/check_drift.py --base origin/main` in CI.
