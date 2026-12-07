# ADR-006: Unbypassable Linting, Zero Skips & Protected Guard Files

**Status:** Accepted (Enforced by ast-grep & CI)

## Law
Prose instructions are suggestions; linters, type checkers, and CI are physical laws. No human or AI agent may bypass them.

1. **Zero Disable Comments:** `# noqa`, `# type: ignore`, `# pyright: ignore`, `# pylint: disable`, `// @ts-ignore`, `// @ts-nocheck`, `eslint-disable`, and `oxlint-disable` are forbidden anywhere in source code.
2. **Zero Skipped Tests:** `@pytest.mark.skip`, `@pytest.mark.skipif`, `@pytest.mark.xfail`, `pytest.skip(...)`, `.skip(`, and `.only(` are forbidden.
3. **Zero Bypass Flags:** Commit messages or workflows containing `--no-verify`, `[skip ci]`, or `ECOMOS_SKIP_GUARDS` fail CI.
4. **Protected Guard Files:** Guard configs (`pyproject.toml`, `pyrightconfig.json`, `oxlint.json`, `sgconfig.yml`, `tools/guards/*`, `specs/registry.json`, `specs/drift_lock.json`, `.github/workflows/*`) are protected paths. Editing them without an explicit `GUARD-CHANGE-ADR:` trailer fails CI.
5. **Actionable Errors:** Every guard failure message MUST name the exact violation and the exact fix.

## Enforcement
- `ast-grep scan --config sgconfig.yml --error`
- `python tools/guards/check_guards.py`
- `.github/workflows/ci.yml`
