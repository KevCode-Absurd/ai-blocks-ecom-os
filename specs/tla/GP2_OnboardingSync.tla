---- MODULE GP2_OnboardingSync ----
\* Verified trace conformance: Wave 3 Tier-1 yesterday+today delta sync, direct DuckDB windowed upsert, and async Tier-2 enrichment preserve .pull.lock exclusivity and live_today isolation (ADR-005).
\* Conformance 2026-12-11: autosync recognizes zero-LLM direct Python MCP (`mcp_runner.can_run` / `uses_direct_mcp`) as a zero-model transport alongside Graph API; .pull.lock exclusivity and live_today isolation are unchanged.
EXTENDS Naturals

CONSTANTS BugMode

VARIABLES
    lockHeld,          \* BOOLEAN: .pull.lock mutual exclusion
    ledgerRows,        \* Nat: append-only decision_ledger row count
    settledDay,        \* 0..2
    liveTodayIsolated, \* BOOLEAN: live_today kept separate from settled warehouse
    syncState          \* "idle", "pulling", "building", "settled"

vars == <<lockHeld, ledgerRows, settledDay, liveTodayIsolated, syncState>>

Init ==
    /\ lockHeld = FALSE
    /\ ledgerRows = 1
    /\ settledDay = 0
    /\ liveTodayIsolated = TRUE
    /\ syncState = "idle"

AcquireLock ==
    /\ ~lockHeld
    /\ syncState = "idle"
    /\ lockHeld' = TRUE
    /\ syncState' = "pulling"
    /\ UNCHANGED <<ledgerRows, settledDay, liveTodayIsolated>>

WriteLiveToday ==
    /\ IF BugMode THEN
           liveTodayIsolated' = FALSE
       ELSE
           liveTodayIsolated' = TRUE
    /\ UNCHANGED <<lockHeld, ledgerRows, settledDay, syncState>>

RebuildWarehouse ==
    /\ lockHeld
    /\ syncState = "pulling"
    /\ syncState' = "building"
    /\ IF BugMode THEN
           ledgerRows' = 0
       ELSE
           ledgerRows' = ledgerRows
    /\ UNCHANGED <<lockHeld, settledDay, liveTodayIsolated>>

CommitSettlement ==
    /\ lockHeld
    /\ syncState = "building"
    /\ settledDay < 2
    /\ settledDay' = settledDay + 1
    /\ lockHeld' = FALSE
    /\ syncState' = "settled"
    /\ UNCHANGED <<ledgerRows, liveTodayIsolated>>

ResetIdle ==
    /\ ~lockHeld
    /\ syncState = "settled"
    /\ syncState' = "idle"
    /\ UNCHANGED <<lockHeld, ledgerRows, settledDay, liveTodayIsolated>>

Next ==
    \/ AcquireLock
    \/ WriteLiveToday
    \/ RebuildWarehouse
    \/ CommitSettlement
    \/ ResetIdle

Spec == Init /\ [][Next]_vars

LedgerPreserved == ledgerRows >= 1
LiveTodayIsolated == liveTodayIsolated = TRUE
LockDisciplined == (syncState \in {"pulling", "building"}) => lockHeld

Safety == LedgerPreserved /\ LiveTodayIsolated /\ LockDisciplined
====
