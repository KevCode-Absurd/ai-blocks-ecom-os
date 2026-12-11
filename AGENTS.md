# AGENTS.md — AI Blocks D2C OS

One lean operational map for every coding agent and contributor.
Machine-checkable rules live in code (`pyproject.toml`, `pyrightconfig.json`, `oxlint.json`, `sgconfig.yml`, `tools/guards/`), not in prose.

## What Done Looks Like

A change is done only when every command below exits `0`:

```bash
python tools/guards/check_guards.py              # Registry, RBAC, zero disable comments, zero skips, guard lock
ast-grep scan --config sgconfig.yml --error core specs tools workers
ruff check core specs tools                      # Zero Python lint violations
pyright                                          # Zero strict type errors on canonical core/specs/tools
python specs/verify_specs.py                     # All 8 TLA+ specs PASS + all 8 broken configs FAIL TLC
python specs/check_drift.py --working            # No modeled Golden Path code changed without spec update
pytest core/test/e2e core/test/fuzz -q           # All 8 seeded-DB E2E + boundary fuzz tests pass
```

For fast selective verification on a branch:

```bash
python tools/affected_paths.py --base origin/main --json
```

## Golden Path Registry (`specs/registry.json`)

| ID | Golden Path | Formal Spec | Seeded E2E Test |
|---|---|---|---|
| **GP-1** | Auth, RBAC, Money Privacy & Brand Wall | `specs/tla/GP1_AuthBrandWall.tla` | `core/test/e2e/test_gp1_auth_e2e.py` |
| **GP-2** | Brand Setup, Onboarding & Data Sync | `specs/tla/GP2_OnboardingSync.tla` | `core/test/e2e/test_gp2_onboarding_sync_e2e.py` |
| **GP-3** | Core Decision Loop, Guardrails & Hash-Chained Ledger | `specs/tla/GP3_DecisionLedger.tla` | `core/test/e2e/test_gp3_decision_loop_e2e.py` |
| **GP-4** | Always-On Multi-Agent OS, Control Plane & Memory | `specs/tla/GP4_AlwaysOnMemory.tla` | `core/test/e2e/test_gp4_alwayson_control_e2e.py` |
| **GP-5** | Meta Ads Desk, Launch Studio, Simulator & Profit CAPI | `specs/tla/GP5_LaunchCapiSim.tla` | `core/test/e2e/test_gp5_launch_capi_sim_e2e.py` |
| **GP-6** | Brand Brain, Coherence, Grounding & RAG/Evals | `specs/tla/GP6_BrandBrainClaim.tla` | `core/test/e2e/test_gp6_brand_brain_e2e.py` |
| **GP-7** | Growth Desks (Google, Creative, SEO, Landing, Retention) | `specs/tla/GP7_GrowthDraftSafety.tla` | `core/test/e2e/test_gp7_growth_desks_e2e.py` |
| **GP-8** | Founder Money, Stock/Reorder, Shipping, CRM & Desktop | `specs/tla/GP8_FounderInventory.tla` | `core/test/e2e/test_gp8_founder_inventory_e2e.py` |

Full owner-file lists and unit-test mappings live in [`specs/registry.json`](specs/registry.json).
Modeled code-to-spec locks live in [`specs/drift_lock.json`](specs/drift_lock.json).

## Core ADRs (`docs/adr/`)

- [`ADR-001`](docs/adr/ADR-001-one-canonical-owner.md) — One canonical path & one owner per concept
- [`ADR-002`](docs/adr/ADR-002-golden-path-registry.md) — Golden Path registry & proof-gated changes
- [`ADR-003`](docs/adr/ADR-003-strict-typing-and-unions.md) — Strict typing, discriminated unions & low-branch simplicity
- [`ADR-004`](docs/adr/ADR-004-safety-state-machines.md) — Safety-first state machines & input boundaries
- [`ADR-005`](docs/adr/ADR-005-formal-specs-and-drift-lock.md) — Formal specs, negative proofs, DB trace validation & drift lock
- [`ADR-006`](docs/adr/ADR-006-unbypassable-guards.md) — Unbypassable linting, zero skips & protected guard files

## Non-Machine Operational Boundaries

- **Brand data stays local:** Every brand workspace lives in `clients/<brand>/` (gitignored except `clients/example-brand/`). Never copy facts or files across brands.
- **No Anthropic API key:** Model calls run through `core/models.complete` on the owner's Claude plan (`claude -p`). Never print secret values from `.env`.
- **Plain English UI & docs:** Grade 8–9 reading level, zero em dashes, every number computed by code/SQL.
- **Windows Desktop & Cloudflare Web App:** Local web console `python -m core.console`, Windows app `python -m core.desktop`, Cloudflare container `deploy/cloudflare/Dockerfile` (`/healthz` probe).
