"""Phase 7: the agent acts. Autonomy dial, approval channels, write actions with read-back and undo, launch defaults,
bid-strategy ladder, structure and creative-diversity checks, early-read model, reconciliation and the daily run.

    python -m core.act <command> <brand> ...     (see core/act/__main__.py)

Nothing here writes to Meta unless every gate passes: the ticket's validators, an owner approval (or an owner-set
standing approval for that action type) in the decision ledger, control mode "approve", and act.dry_run false.
"""
