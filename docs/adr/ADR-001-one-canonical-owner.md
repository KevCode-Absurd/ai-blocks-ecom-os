# ADR-001: One Canonical Path & One Owner Per Concept

**Status:** Accepted (Enforced in code & CI)

## Law
Every concept in AI Blocks D2C OS has **one canonical owner module** and **one canonical path**. Duplicate helpers, shadow configuration files, and parallel v1/v2 routes are forbidden.

| Concept | Canonical Owner |
|---|---|
| Core domain types & discriminated unions | `core/types.py` |
| Atomic JSON/YAML/CSV I/O, CSV formula escaping, email masking, safe math eval | `core/common.py` |
| SSRF-safe HTTP & URL/href validation | `core/http_client.py` |
| Console HTTP route dispatch | `core/console/router.py` + `core/console/desk_routes.py` |
| Auth, RBAC, money privacy & access logging | `core/console/access.py` |
| Multi-brand isolation & Brand Wall | `core/pack/agency.py` |
| Warehouse DuckDB connections & schema | `core/memory/warehouse.py` |
| Brand tuning & guardrails | `<brand>/tuning.yaml` (`core/engine/tuning.py`) |
| Hash-chained decision ledger | `core/memory/episodic_ledger.py` |
| Model calls (Claude plan / providers) | `core/models.py` |
| Untrusted prompt `<data>` defusal | `core/runtime/data_block.py` |

## Enforcement
- `tools/guards/sg_rules/adr_rules.yml` blocks duplicate raw `eval()`/`engine="python"` and unguarded patterns.
- `core/console/router.py:verify_rbac_completeness()` proves every core POST route is mapped in `access.POST_ROLES`.
- New helpers must extend the canonical owner rather than copying `_read_json`, `_write_json`, or currency/masking helpers.
