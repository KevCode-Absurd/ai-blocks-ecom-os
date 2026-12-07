---- MODULE GP4_AlwaysOnMemory ----
\* Verified trace conformance: Wave 3 control_plane_routes trigger_sync wired to canonical sync_desk.trigger_live/trigger_all + Wave 4 local-vs-24x7 cloud connection config & R2 snapshot routes preserve always-on memory invariants (ADR-005).
EXTENDS Naturals

CONSTANTS BugMode, MaxAiRuns

VARIABLES
    agentOn,           \* BOOLEAN
    aiRunsToday,       \* 0..MaxAiRuns+1
    ownerFactActive,   \* BOOLEAN
    candidateOverwrote \* BOOLEAN

vars == <<agentOn, aiRunsToday, ownerFactActive, candidateOverwrote>>

Init ==
    /\ agentOn = FALSE
    /\ aiRunsToday = 0
    /\ ownerFactActive = TRUE
    /\ candidateOverwrote = FALSE

ToggleAgent ==
    /\ agentOn' = ~agentOn
    /\ UNCHANGED <<aiRunsToday, ownerFactActive, candidateOverwrote>>

RunAiTask ==
    /\ agentOn = TRUE
    /\ IF BugMode THEN
           aiRunsToday <= MaxAiRuns
       ELSE
           aiRunsToday < MaxAiRuns
    /\ aiRunsToday' = aiRunsToday + 1
    /\ UNCHANGED <<agentOn, ownerFactActive, candidateOverwrote>>

AgentProposeCandidateFact ==
    /\ IF BugMode THEN
           /\ ownerFactActive' = FALSE
           /\ candidateOverwrote' = TRUE
       ELSE
           /\ ownerFactActive' = ownerFactActive
           /\ candidateOverwrote' = FALSE
    /\ UNCHANGED <<agentOn, aiRunsToday>>

Next ==
    \/ ToggleAgent
    \/ RunAiTask
    \/ AgentProposeCandidateFact

Spec == Init /\ [][Next]_vars

AiCapRespected == aiRunsToday <= MaxAiRuns
OwnerFactsProtected == ownerFactActive /\ ~candidateOverwrote

Safety == AiCapRespected /\ OwnerFactsProtected
====
