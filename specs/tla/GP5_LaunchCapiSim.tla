\* Conformance 2026-12-08: launch._budget handles empty raw.meta_campaigns without changing adsMode or publish invariants.
---- MODULE GP5_LaunchCapiSim ----
EXTENDS Naturals

CONSTANTS BugMode

VARIABLES
    adsMode,           \* "read", "draft", "publish"
    campaignActivated, \* BOOLEAN
    capiGatesPassed,   \* 0..4
    capiSendOn,        \* BOOLEAN
    purchaseUntouched  \* BOOLEAN

vars == <<adsMode, campaignActivated, capiGatesPassed, capiSendOn, purchaseUntouched>>

Init ==
    /\ adsMode = "read"
    /\ campaignActivated = FALSE
    /\ capiGatesPassed = 0
    /\ capiSendOn = FALSE
    /\ purchaseUntouched = TRUE

SetAdsMode(m) ==
    /\ m \in {"read", "draft", "publish"}
    /\ ~campaignActivated
    /\ adsMode' = m
    /\ UNCHANGED <<campaignActivated, capiGatesPassed, capiSendOn, purchaseUntouched>>

PublishCampaign ==
    /\ IF BugMode THEN
           adsMode \in {"draft", "publish"}
       ELSE
           adsMode = "publish"
    /\ campaignActivated' = TRUE
    /\ UNCHANGED <<adsMode, capiGatesPassed, capiSendOn, purchaseUntouched>>

PassCapiGate ==
    /\ capiGatesPassed < 4
    /\ capiGatesPassed' = capiGatesPassed + 1
    /\ UNCHANGED <<adsMode, campaignActivated, capiSendOn, purchaseUntouched>>

EnableCapiSend ==
    /\ IF BugMode THEN
           capiGatesPassed >= 1
       ELSE
           capiGatesPassed = 4
    /\ capiSendOn' = TRUE
    /\ UNCHANGED <<adsMode, campaignActivated, capiGatesPassed, purchaseUntouched>>

Next ==
    \/ \E m \in {"read", "draft", "publish"} : SetAdsMode(m)
    \/ PublishCampaign
    \/ PassCapiGate
    \/ EnableCapiSend

Spec == Init /\ [][Next]_vars

PublishRequiresPublishMode == campaignActivated => (adsMode = "publish")
CapiRequiresAllFourGates == capiSendOn => (capiGatesPassed = 4)
PurchaseEventUntouched == purchaseUntouched = TRUE

Safety == PublishRequiresPublishMode /\ CapiRequiresAllFourGates /\ PurchaseEventUntouched
====
