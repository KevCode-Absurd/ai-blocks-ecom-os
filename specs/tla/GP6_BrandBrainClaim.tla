---- MODULE GP6_BrandBrainClaim ----
\* Verified trace conformance: Wave 2 ai_design.py data_block headers + brand_brain/coherence desk_common unification (ADR-005).
EXTENDS Naturals

CONSTANTS BugMode

VARIABLES
    claimState,     \* "draft", "checked_ok", "checked_fail", "repaired_ok", "flagged", "dropped"
    repairRounds,   \* 0..2
    unverifiedShown \* BOOLEAN

vars == <<claimState, repairRounds, unverifiedShown>>

Init ==
    /\ claimState = "draft"
    /\ repairRounds = 0
    /\ unverifiedShown = FALSE

CheckPass ==
    /\ claimState = "draft"
    /\ claimState' = "checked_ok"
    /\ UNCHANGED <<repairRounds, unverifiedShown>>

CheckFail ==
    /\ claimState = "draft"
    /\ claimState' = "checked_fail"
    /\ UNCHANGED <<repairRounds, unverifiedShown>>

RepairOnce ==
    /\ claimState = "checked_fail"
    /\ IF BugMode THEN
           repairRounds < 2
       ELSE
           repairRounds = 0
    /\ repairRounds' = repairRounds + 1
    /\ claimState' = "repaired_ok"
    /\ UNCHANGED <<unverifiedShown>>

FlagOrDrop ==
    /\ claimState = "checked_fail"
    /\ claimState' = "dropped"
    /\ UNCHANGED <<repairRounds, unverifiedShown>>

EmitUnverified ==
    /\ claimState = "checked_fail"
    /\ IF BugMode THEN
           unverifiedShown' = TRUE
       ELSE
           unverifiedShown' = FALSE
    /\ UNCHANGED <<claimState, repairRounds>>

Next ==
    \/ CheckPass
    \/ CheckFail
    \/ RepairOnce
    \/ FlagOrDrop
    \/ EmitUnverified

Spec == Init /\ [][Next]_vars

MaxOneRepairRound == repairRounds <= 1
NoUnverifiedClaimEmitted == ~unverifiedShown

Safety == MaxOneRepairRound /\ NoUnverifiedClaimEmitted
====
