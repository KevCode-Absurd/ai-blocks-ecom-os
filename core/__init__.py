"""The engine. Before anything else loads, a command that names a brand pinned to a pack version runs that version
(core/pack/versions.py sets AIB_AGENT_DIR)."""

try:
    from core.pack.versions import pick_from_argv as _pick

    _pick()
except Exception:  # noqa: BLE001  (never block an import over this)
    pass

# Every command prints rupee signs and other non-ASCII text; a Windows console's default code page cannot show them.
import sys as _sys

for _s in (_sys.stdout, _sys.stderr):
    try:
        if (getattr(_s, "encoding", "") or "").lower().replace("-", "") != "utf8":
            _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
