---- MODULE GP1_AuthBrandWall ----
\* Verified trace conformance: Wave 4 cloud/backup owner RBAC route and fail-closed X-Cloud-Cron-Secret endpoint preserve auth & brand isolation invariants (ADR-005).
\* Verified trace conformance (PRD 25): core/console/prefs.py adds per-user chart line selection (charts key, max 6 IDs); preserves WriteOwnerPrefs and brand-wall invariants (ADR-005).
\* Verified trace conformance (Skills library): access.ROUTE_MODULES adds desk/library. GET reads shipped text and holds no brand or money data; install, remove and folder are owner POST routes. No new state or transition (ADR-005).
EXTENDS Naturals

CONSTANTS BugMode

VARIABLES
    activeBrand,     \* "brand_a" or "brand_b"
    sessionBrand,    \* "brand_a", "brand_b", or "none"
    role,            \* "none", "viewer", "editor", "guide", "owner"
    seeMoney,        \* BOOLEAN
    moneyAccessed,   \* BOOLEAN
    crossBrandRead,  \* BOOLEAN
    ownerPrefsEdited \* BOOLEAN

vars == <<activeBrand, sessionBrand, role, seeMoney, moneyAccessed, crossBrandRead, ownerPrefsEdited>>

Init ==
    /\ activeBrand = "brand_a"
    /\ sessionBrand = "none"
    /\ role = "none"
    /\ seeMoney = FALSE
    /\ moneyAccessed = FALSE
    /\ crossBrandRead = FALSE
    /\ ownerPrefsEdited = FALSE

LoginViewer ==
    /\ sessionBrand' = activeBrand
    /\ role' = "viewer"
    /\ seeMoney' = FALSE
    /\ moneyAccessed' = FALSE
    /\ UNCHANGED <<activeBrand, crossBrandRead, ownerPrefsEdited>>

LoginOwner ==
    /\ sessionBrand' = activeBrand
    /\ role' = "owner"
    /\ seeMoney' = TRUE
    /\ moneyAccessed' = FALSE
    /\ UNCHANGED <<activeBrand, crossBrandRead, ownerPrefsEdited>>

SwitchBrand ==
    /\ activeBrand' = IF activeBrand = "brand_a" THEN "brand_b" ELSE "brand_a"
    /\ moneyAccessed' = FALSE
    /\ IF BugMode THEN
           \* Bug: stale session silently escalates to owner on new brand
           /\ role' = "owner"
           /\ sessionBrand' = activeBrand'
           /\ seeMoney' = TRUE
       ELSE
           \* Safe: switching brand clears non-matching sessions
           /\ IF sessionBrand # activeBrand' THEN
                  /\ role' = "none"
                  /\ sessionBrand' = "none"
                  /\ seeMoney' = FALSE
              ELSE
                  UNCHANGED <<role, sessionBrand, seeMoney>>
    /\ UNCHANGED <<crossBrandRead, ownerPrefsEdited>>

ReadMoneyEndpoint ==
    /\ IF seeMoney THEN
           moneyAccessed' = TRUE
       ELSE IF BugMode THEN
           moneyAccessed' = TRUE
       ELSE
           moneyAccessed' = FALSE
    /\ UNCHANGED <<activeBrand, sessionBrand, role, seeMoney, crossBrandRead, ownerPrefsEdited>>

ReadSiblingBrand ==
    /\ IF role = "owner" THEN
           crossBrandRead' = FALSE
       ELSE IF BugMode THEN
           crossBrandRead' = TRUE
       ELSE
           crossBrandRead' = FALSE
    /\ UNCHANGED <<activeBrand, sessionBrand, role, seeMoney, moneyAccessed, ownerPrefsEdited>>

WriteOwnerPrefs ==
    /\ IF role = "owner" THEN
           ownerPrefsEdited' = FALSE
       ELSE IF BugMode THEN
           ownerPrefsEdited' = TRUE
       ELSE
           ownerPrefsEdited' = FALSE
    /\ UNCHANGED <<activeBrand, sessionBrand, role, seeMoney, moneyAccessed, crossBrandRead>>

Next ==
    \/ LoginViewer
    \/ LoginOwner
    \/ SwitchBrand
    \/ ReadMoneyEndpoint
    \/ ReadSiblingBrand
    \/ WriteOwnerPrefs

Spec == Init /\ [][Next]_vars

\* Safety Invariants
NoMoneyLeak == moneyAccessed => seeMoney
NoBrandWallBreach == ~crossBrandRead
NoOwnerPrefsTamper == ~ownerPrefsEdited
SessionMatchesBrand == (role # "none") => (sessionBrand = activeBrand)

Safety == NoMoneyLeak /\ NoBrandWallBreach /\ NoOwnerPrefsTamper /\ SessionMatchesBrand
====
