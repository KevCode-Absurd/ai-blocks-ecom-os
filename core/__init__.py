"""The engine. Before anything else loads, a command that names a brand pinned to a pack version runs that version
(core/pack/versions.py sets AIB_AGENT_DIR)."""

try:
    from core.pack.versions import pick_from_argv as _pick

    _pick()
except Exception:  # noqa: BLE001  (never block an import over this)
    pass
