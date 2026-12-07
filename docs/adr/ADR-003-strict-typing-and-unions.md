# ADR-003: Strict Typing, Discriminated Unions & Low-Branch Simplicity

**Status:** Accepted (Enforced by Pyright, Ruff & Oxlint)

## Law
1. Golden Path domain states and boundary results use **Pydantic v2 `StrictModel`** and `Literal`-tagged **Discriminated Unions** in `core/types.py` so invalid states are unrepresentable.
2. New and refactored core modules (`core/types.py`, `core/common.py`, `core/http_client.py`, `core/console/router.py`, `specs/*.py`, `tools/*.py`) must pass **Pyright strict** (`0 errors`) and **Ruff** (`0 errors`).
3. Frontend JavaScript (`core/console/ui/**/*.js`, `workers/**/*.js`) must pass **`node --check`** and **`oxlint`**.
4. Avoid giant branching monoliths: route tables replace nested `if`/`elif` dispatch chains; helper functions stay small and single-purpose.

## Enforcement
- `pyrightconfig.json` enforces strict type checking on canonical core, specs, and tooling modules.
- `pyproject.toml` `[tool.ruff]` enforces static lint rules with zero `per-file-ignores`.
- `oxlint.json` enforces JS correctness rules.
