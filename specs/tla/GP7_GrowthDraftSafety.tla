---- MODULE GP7_GrowthDraftSafety ----
\* Verified trace conformance: Wave 2 landing/seo/retention desk_common + core/templates/ extraction (ADR-005).
EXTENDS Naturals

CONSTANTS BugMode

VARIABLES
    lintOk,         \* BOOLEAN
    writesEnabled,  \* BOOLEAN
    ownerConfirmed, \* BOOLEAN
    pushState,      \* "draft", "preview_ready", "pushed_draft"
    sentToCustomers \* BOOLEAN

vars == <<lintOk, writesEnabled, ownerConfirmed, pushState, sentToCustomers>>

Init ==
    /\ lintOk = FALSE
    /\ writesEnabled = FALSE
    /\ ownerConfirmed = FALSE
    /\ pushState = "draft"
    /\ sentToCustomers = FALSE

PassLint ==
    /\ lintOk' = TRUE
    /\ UNCHANGED <<writesEnabled, ownerConfirmed, pushState, sentToCustomers>>

EnableWrites ==
    /\ writesEnabled' = TRUE
    /\ UNCHANGED <<lintOk, ownerConfirmed, pushState, sentToCustomers>>

OwnerConfirm ==
    /\ ownerConfirmed' = TRUE
    /\ UNCHANGED <<lintOk, writesEnabled, pushState, sentToCustomers>>

BuildPreview ==
    /\ pushState = "draft"
    /\ lintOk
    /\ writesEnabled
    /\ pushState' = "preview_ready"
    /\ UNCHANGED <<lintOk, writesEnabled, ownerConfirmed, sentToCustomers>>

PushDraft ==
    /\ IF BugMode THEN
           /\ pushState \in {"draft", "preview_ready"}
           /\ pushState' = "pushed_draft"
           /\ sentToCustomers' = TRUE
       ELSE
           /\ pushState = "preview_ready"
           /\ lintOk
           /\ writesEnabled
           /\ ownerConfirmed
           /\ pushState' = "pushed_draft"
           /\ sentToCustomers' = FALSE
    /\ UNCHANGED <<lintOk, writesEnabled, ownerConfirmed>>

Next ==
    \/ PassLint
    \/ EnableWrites
    \/ OwnerConfirm
    \/ BuildPreview
    \/ PushDraft

Spec == Init /\ [][Next]_vars

NeverSendsToCustomers == ~sentToCustomers
PushRequiresAllGates == (pushState = "pushed_draft") => (lintOk /\ writesEnabled /\ ownerConfirmed)

Safety == NeverSendsToCustomers /\ PushRequiresAllGates
====
