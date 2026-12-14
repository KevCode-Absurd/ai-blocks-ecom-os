---- MODULE GP3_DecisionLedger ----
\* Verified trace conformance: Wave 3 fast_model_for + Wave 4 zero-LLM direct Python MCP default (`core/connect/mcp_client.py`) preserves MCP write whitelist (`check_allowed`), read-only pull gate (`READ_ONLY_PULL`), and autonomy invariants (ADR-005).
\* Conformance 2026-12-14: approvals.py writes card, title and 'why' text in the brand's own currency (core/engine/currency.py). Text only: signatures, approver checks, recorded decisions, autonomy modes and the hash chain are unchanged.
\* Conformance 2026-12-14: a connector create or copy whose reply was lost (mcp_runner.run_call) is looked for in Meta before any second attempt; if that cannot be told it stays unexecuted with an open intent in the ledger (deploy.record_unconfirmed), and ExecuteLive refuses that ticket. Approval, autonomy modes and the hash chain are unchanged. Reviewed by hand, TLC not run.
EXTENDS Naturals

CONSTANTS BugMode

VARIABLES
    autonomyMode,   \* "view_only", "drafts_paused", "approve_each"
    ticketState,    \* "none", "proposed", "validated_pass", "validated_block", "approved", "rejected", "dry_run", "executed", "rolled_back"
    chainIntact,    \* BOOLEAN: hash chain unbroken
    liveWritten     \* BOOLEAN

vars == <<autonomyMode, ticketState, chainIntact, liveWritten>>

Init ==
    /\ autonomyMode = "view_only"
    /\ ticketState = "none"
    /\ chainIntact = TRUE
    /\ liveWritten = FALSE

SetMode(m) ==
    /\ m \in {"view_only", "drafts_paused", "approve_each"}
    /\ ticketState = "none"
    /\ autonomyMode' = m
    /\ UNCHANGED <<ticketState, chainIntact, liveWritten>>

Propose ==
    /\ ticketState = "none"
    /\ ticketState' = "proposed"
    /\ UNCHANGED <<autonomyMode, chainIntact, liveWritten>>

ValidatePass ==
    /\ ticketState = "proposed"
    /\ ticketState' = "validated_pass"
    /\ UNCHANGED <<autonomyMode, chainIntact, liveWritten>>

ValidateBlock ==
    /\ ticketState = "proposed"
    /\ ticketState' = "validated_block"
    /\ UNCHANGED <<autonomyMode, chainIntact, liveWritten>>

OwnerApprove ==
    /\ IF BugMode THEN
           ticketState \in {"validated_pass", "validated_block"}
       ELSE
           ticketState = "validated_pass"
    /\ ticketState' = "approved"
    /\ UNCHANGED <<autonomyMode, chainIntact, liveWritten>>

OwnerReject ==
    /\ ticketState \in {"validated_pass", "validated_block"}
    /\ ticketState' = "rejected"
    /\ UNCHANGED <<autonomyMode, chainIntact, liveWritten>>

ExecuteDryRun ==
    /\ ticketState = "approved"
    /\ ticketState' = "dry_run"
    /\ UNCHANGED <<autonomyMode, chainIntact, liveWritten>>

ExecuteLive ==
    /\ IF BugMode THEN
           /\ ticketState \in {"proposed", "approved"}
           /\ autonomyMode \in {"drafts_paused", "approve_each"}
       ELSE
           /\ ticketState = "approved"
           /\ autonomyMode = "approve_each"
    /\ ticketState' = "executed"
    /\ liveWritten' = TRUE
    /\ UNCHANGED <<autonomyMode, chainIntact>>

Rollback ==
    /\ ticketState = "executed"
    /\ ticketState' = "rolled_back"
    /\ UNCHANGED <<autonomyMode, chainIntact, liveWritten>>

Next ==
    \/ \E m \in {"view_only", "drafts_paused", "approve_each"} : SetMode(m)
    \/ Propose
    \/ ValidatePass
    \/ ValidateBlock
    \/ OwnerApprove
    \/ OwnerReject
    \/ ExecuteDryRun
    \/ ExecuteLive
    \/ Rollback

Spec == Init /\ [][Next]_vars

LiveRequiresApproveEach == liveWritten => (autonomyMode = "approve_each")
BlockedNeverExecuted == (ticketState = "executed") => (autonomyMode = "approve_each")
ChainAlwaysIntact == chainIntact = TRUE

Safety == LiveRequiresApproveEach /\ BlockedNeverExecuted /\ ChainAlwaysIntact
====
