"""Canonical strict types and discriminated unions for all 8 Golden Paths (ADR-003).

Every Golden Path boundary uses explicit Pydantic v2 models with Literal-tagged
discriminated unions so invalid states are unrepresentable at type-check and runtime.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    """Base model forbidding extra unknown keys on domain boundaries."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------------------
# GP-1: Auth, RBAC, Money Privacy & Brand Wall
# ---------------------------------------------------------------------------

Role = Literal["viewer", "editor", "guide", "owner"]


class LocalOwnerIdentity(StrictModel):
    kind: Literal["local_owner"] = "local_owner"
    email: str = "owner"
    role: Literal["owner"] = "owner"
    via: Literal["localhost"] = "localhost"
    see_money: bool = True


class LinkedPersonIdentity(StrictModel):
    kind: Literal["linked_person"] = "linked_person"
    email: str
    role: Role
    via: Literal["cookie", "header", "link"]
    see_money: bool
    brand_id: str


class PasswordSessionIdentity(StrictModel):
    kind: Literal["password_session"] = "password_session"
    session_hash: str
    role: Role
    via: Literal["password"] = "password"
    see_money: bool
    brand_id: str


class AnonymousIdentity(StrictModel):
    kind: Literal["anonymous"] = "anonymous"
    role: Literal["none"] = "none"
    via: Literal["none"] = "none"
    see_money: Literal[False] = False


class RejectedKeyIdentity(StrictModel):
    kind: Literal["rejected"] = "rejected"
    reason: Literal["bad_key", "expired_session", "brand_mismatch", "rate_limited"]
    see_money: Literal[False] = False


AuthIdentity = Annotated[
    LocalOwnerIdentity
    | LinkedPersonIdentity
    | PasswordSessionIdentity
    | AnonymousIdentity
    | RejectedKeyIdentity,
    Field(discriminator="kind"),
]


# ---------------------------------------------------------------------------
# GP-2: Brand Setup, Onboarding & Data Sync
# ---------------------------------------------------------------------------


class SyncSettled(StrictModel):
    kind: Literal["settled"] = "settled"
    brand_id: str
    through_day: str
    rows_loaded: int = Field(ge=0)


class SyncPendingSettlement(StrictModel):
    kind: Literal["pending_settlement"] = "pending_settlement"
    brand_id: str
    yesterday: str
    reason: str


class SyncSkippedBusy(StrictModel):
    kind: Literal["skipped_busy"] = "skipped_busy"
    brand_id: str
    lock_holder: str


class SyncFailed(StrictModel):
    kind: Literal["failed"] = "failed"
    brand_id: str
    error: str


SyncOutcome = Annotated[
    SyncSettled | SyncPendingSettlement | SyncSkippedBusy | SyncFailed,
    Field(discriminator="kind"),
]


# ---------------------------------------------------------------------------
# GP-3: Core Decision Loop (Autonomy, Guardrails, Hash-Chained Ledger, Exec)
# ---------------------------------------------------------------------------


class AutonomyViewOnly(StrictModel):
    kind: Literal["view_only"] = "view_only"
    dry_run: Literal[True] = True
    allow_draft_writes: Literal[False] = False
    allow_live_writes: Literal[False] = False


class AutonomyDraftsPaused(StrictModel):
    kind: Literal["drafts_paused"] = "drafts_paused"
    dry_run: bool = False
    allow_draft_writes: Literal[True] = True
    allow_live_writes: Literal[False] = False


class AutonomyApproveEach(StrictModel):
    kind: Literal["approve_each"] = "approve_each"
    dry_run: bool = True
    allow_draft_writes: Literal[True] = True
    allow_live_writes: Literal[True] = True
    max_daily_budget: float = Field(gt=0)


AutonomyPolicy = Annotated[
    AutonomyViewOnly | AutonomyDraftsPaused | AutonomyApproveEach,
    Field(discriminator="kind"),
]


class TicketProposed(StrictModel):
    kind: Literal["proposed"] = "proposed"
    ticket_id: str
    action: str
    actor: str


class TicketValidated(StrictModel):
    kind: Literal["validated"] = "validated"
    ticket_id: str
    verdict: Literal["PASS", "WARN", "BLOCK"]
    checks_passed: int = Field(ge=0)


class TicketApproved(StrictModel):
    kind: Literal["approved"] = "approved"
    ticket_id: str
    approved_by: str
    why: str


class TicketRejected(StrictModel):
    kind: Literal["rejected"] = "rejected"
    ticket_id: str
    rejected_by: str
    why: str


class TicketDryRunExecuted(StrictModel):
    kind: Literal["dry_run"] = "dry_run"
    ticket_id: str
    artifact_path: str


class TicketLiveExecuted(StrictModel):
    kind: Literal["executed"] = "executed"
    ticket_id: str
    approved_by: str
    rollback_snapshot_hash: str


class TicketRolledBack(StrictModel):
    kind: Literal["rolled_back"] = "rolled_back"
    ticket_id: str
    undo_ticket_id: str
    actor: str


TicketState = Annotated[
    TicketProposed
    | TicketValidated
    | TicketApproved
    | TicketRejected
    | TicketDryRunExecuted
    | TicketLiveExecuted
    | TicketRolledBack,
    Field(discriminator="kind"),
]


# ---------------------------------------------------------------------------
# GP-4: Always-On, Control Plane & Model Calls
# ---------------------------------------------------------------------------


class ModelCallOk(StrictModel):
    kind: Literal["ok"] = "ok"
    provider: str
    model: str
    text: str
    cost_usd: float = Field(ge=0.0)


class ModelCallFallback(StrictModel):
    kind: Literal["fallback"] = "fallback"
    reason: Literal["ai_off", "unreachable", "budget_cap"]
    text: str


class ModelCallDeferred(StrictModel):
    kind: Literal["deferred"] = "deferred"
    reason: Literal["daily_ai_cap", "usd_budget_cap", "plan_limit"]
    retry_after_sec: int = Field(ge=0)


class ModelCallError(StrictModel):
    kind: Literal["error"] = "error"
    provider: str
    message: str


ModelCallResult = Annotated[
    ModelCallOk | ModelCallFallback | ModelCallDeferred | ModelCallError,
    Field(discriminator="kind"),
]


# ---------------------------------------------------------------------------
# GP-5: Meta Ads Launch & CAPI Gates
# ---------------------------------------------------------------------------


class CapiSwitchOff(StrictModel):
    kind: Literal["off"] = "off"
    route: Literal["batch", "worker"] = "batch"


class CapiSwitchOn(StrictModel):
    kind: Literal["on"] = "on"
    route: Literal["batch", "worker"]
    watermark_day: str
    gates_verified_at: str


CapiSwitchState = Annotated[
    CapiSwitchOff | CapiSwitchOn,
    Field(discriminator="kind"),
]


# ---------------------------------------------------------------------------
# GP-6: Brand Brain & Claim Verification
# ---------------------------------------------------------------------------


class ClaimVerified(StrictModel):
    kind: Literal["verified"] = "verified"
    text: str
    repaired: bool = False


class ClaimFlagged(StrictModel):
    kind: Literal["flagged"] = "flagged"
    text: str
    open_issues: tuple[str, ...]


class ClaimDropped(StrictModel):
    kind: Literal["dropped"] = "dropped"
    reasons: tuple[str, ...]


ClaimVerdict = Annotated[
    ClaimVerified | ClaimFlagged | ClaimDropped,
    Field(discriminator="kind"),
]


# ---------------------------------------------------------------------------
# GP-7: Growth Desks Draft-Only Push Lifecycle
# ---------------------------------------------------------------------------


class DraftPreviewBlocked(StrictModel):
    kind: Literal["blocked"] = "blocked"
    platform: Literal["klaviyo", "whatsapp", "onesignal", "meta_draft"]
    reasons: tuple[str, ...]


class DraftPreviewReady(StrictModel):
    kind: Literal["ready"] = "ready"
    platform: Literal["klaviyo", "whatsapp", "onesignal", "meta_draft"]
    payload_hash: str


class DraftPushed(StrictModel):
    kind: Literal["pushed_draft"] = "pushed_draft"
    platform: Literal["klaviyo", "whatsapp", "onesignal", "meta_draft"]
    payload_hash: str
    remote_draft_id: str


DraftPushState = Annotated[
    DraftPreviewBlocked | DraftPreviewReady | DraftPushed,
    Field(discriminator="kind"),
]


# ---------------------------------------------------------------------------
# GP-8: Founder Reconciliation & Inventory Guard
# ---------------------------------------------------------------------------


class BalanceSheetReconciled(StrictModel):
    kind: Literal["reconciled"] = "reconciled"
    assets: float
    liabilities: float
    equity: float
    delta: float = Field(ge=-0.05, le=0.05)


class BalanceSheetDrift(StrictModel):
    kind: Literal["drift"] = "drift"
    assets: float
    liabilities: float
    equity: float
    delta: float


BalanceSheetCheck = Annotated[
    BalanceSheetReconciled | BalanceSheetDrift,
    Field(discriminator="kind"),
]


# ---------------------------------------------------------------------------
# Unified Error Result Helper
# ---------------------------------------------------------------------------


class GuardRejection(StrictModel):
    kind: Literal["guard_rejection"] = "guard_rejection"
    code: str
    message: str
    fix: str
