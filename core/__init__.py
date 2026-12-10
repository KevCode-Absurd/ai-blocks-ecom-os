"""The engine. Before anything else loads, a command that names a brand pinned to a pack version runs that version
(core/pack/versions.py sets AIB_AGENT_DIR)."""

import os as _os

# numpy's maths library (OpenBLAS) reserves a buffer per CPU core when numpy is first imported: ~590 MB of memory on
# a 16-core laptop, in every Python process. Two threads reserve ~120 MB and the app's sums are small enough not to
# notice. Set before anything imports numpy; child processes inherit it. An explicit setting still wins.
_os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")

# A windowless process (pythonw: the desktop app, its server, the sync child, scheduled tasks) starts its console
# children (claude -p, node, git) without a console window, or each opens a Windows Terminal window (core/quiet.py).
try:
    from core.quiet import quiet_children as _quiet

    _quiet()
except Exception:
    pass

try:
    from core.pack.versions import pick_from_argv as _pick

    _pick()
except Exception:
    pass

# Every command prints rupee signs and other non-ASCII text; a Windows console's default code page cannot show them.
import sys as _sys

for _s in (_sys.stdout, _sys.stderr):
    try:
        if (getattr(_s, "encoding", "") or "").lower().replace("-", "") != "utf8":
            _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
