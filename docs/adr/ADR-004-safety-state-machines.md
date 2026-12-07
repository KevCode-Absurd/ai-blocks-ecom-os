# ADR-004: Safety-First State Machines & Input Boundaries

**Status:** Accepted (Enforced by TLA+ Specs, E2E & Fuzz Suite)

## Law
1. **Brand Wall & Money Privacy:** Non-owners never read sibling brand workspaces (`BrandScope`), and `nomoney` users never receive cost/COGS/margin/profit fields on any route (including `desk/*` POSTs).
2. **Guarded Execution:** External ad mutations require `mode == "publish"` (never `"read"` or `"draft"`), passing validators (BLOCKed tickets cannot be approved), owner approval, and append-only hash-chained ledger entries.
3. **Draft-Only Outbound:** Retention, email, SMS, WhatsApp, push, and launch integrations stage drafts/templates only; never send directly to customers.
4. **Input Boundary Defenses:**
   - Every untrusted prompt input passes through `core.runtime.data_block.data_block()` (escaping `</data>`).
   - Every outbound URL passes `core.http_client.validate_public_url()` (blocking loopback, private, link-local, metadata IPs).
   - Every HTML link uses `validate_href_scheme()`; every CSV export uses `safe_csv_cell()`; every caller-supplied path uses `confine_path()`; every dynamic expression uses `safe_eval_arithmetic()`.
   - Numeric inputs reject `NaN`, `Infinity`, and Python `bool` disguised as `int`.

## Enforcement
- Proven by `core/test/fuzz/test_boundaries_fuzz.py`, `core/test/e2e/test_gp*_e2e.py`, and `specs/tla/GP*.tla`.
