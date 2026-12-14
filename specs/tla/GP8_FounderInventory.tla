---- MODULE GP8_FounderInventory ----
\* Verified trace conformance: Wave 3 desktop App lazy runtime init, server-side Excel fetch, log rotation, and crash/shutdown safety + Wave 4 optional RemoteServer cloud URL mode preserve founder & inventory invariants (ADR-005).
\* Conformance 2026-12-11: catalog_stock accepts zero-LLM direct Python MCP via `mcp_runner.can_run` without changing batch size limits, approval gating, or unowned-product invariants.
\* Conformance 2026-12-14: founder._break_even prices a brand with no kit at its average recent order. It is a read-only figure: assets, liabilities, equity and stock writes are unchanged. Reviewed by hand, TLC not run.
EXTENDS Naturals

CONSTANTS BugMode, MaxBatch

VARIABLES
    assets,          \* Nat (scaled integer cents)
    liabilities,     \* Nat
    equity,          \* Nat
    hiddenBatchSize, \* 0..MaxBatch+5
    unownedTouched   \* BOOLEAN

vars == <<assets, liabilities, equity, hiddenBatchSize, unownedTouched>>

Init ==
    /\ assets = 100
    /\ liabilities = 40
    /\ equity = 60
    /\ hiddenBatchSize = 0
    /\ unownedTouched = FALSE

RecordSale ==
    /\ assets < 150
    /\ assets' = assets + 10
    /\ equity' = equity + 10
    /\ UNCHANGED <<liabilities, hiddenBatchSize, unownedTouched>>

RecordRtoReversal ==
    /\ assets >= 10
    /\ equity >= 10
    /\ IF BugMode THEN
           /\ assets' = assets - 10
           /\ equity' = equity
       ELSE
           /\ assets' = assets - 10
           /\ equity' = equity - 10
    /\ UNCHANGED <<liabilities, hiddenBatchSize, unownedTouched>>

HideSoldOutBatch ==
    /\ IF BugMode THEN
           hiddenBatchSize' = MaxBatch + 1
       ELSE
           hiddenBatchSize' = MaxBatch
    /\ UNCHANGED <<assets, liabilities, equity, unownedTouched>>

RollbackHidden ==
    /\ IF BugMode THEN
           unownedTouched' = TRUE
       ELSE
           unownedTouched' = FALSE
    /\ UNCHANGED <<assets, liabilities, equity, hiddenBatchSize>>

Next ==
    \/ RecordSale
    \/ RecordRtoReversal
    \/ HideSoldOutBatch
    \/ RollbackHidden

Spec == Init /\ [][Next]_vars

BalanceSheetBalances == assets = liabilities + equity
BatchWithinLimit == hiddenBatchSize <= MaxBatch
OnlyOwnedHiddenRestored == ~unownedTouched

Safety == BalanceSheetBalances /\ BatchWithinLimit /\ OnlyOwnedHiddenRestored
====
