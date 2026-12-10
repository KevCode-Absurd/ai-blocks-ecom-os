"""No console windows from a windowless process (Windows).

The desktop app, its console server, the sync child and the scheduled console all run under pythonw: no console of
their own. A console program they start (claude -p, node, git, powershell, python) then gets a NEW console, and on
Windows 11 that new console opens as a Windows Terminal window titled with the program's name. On an owner's laptop
that is a black "claude" window popping up on every refresh.

core/__init__.py calls quiet_children() when the package first loads, so every process that imports core gets this,
whatever started it; no entry point has to remember. A process started from a terminal keeps sharing its console,
as a command line run should. Stdlib only: it runs before anything else in core loads.
"""

from __future__ import annotations

import subprocess
import sys

CREATE_NO_WINDOW = 0x08000000
_OWN_CONSOLE = 0x00000008 | 0x00000010   # DETACHED_PROCESS, CREATE_NEW_CONSOLE: the caller asked for a console


def has_console() -> bool:
    """True when this process has a console window (started from a terminal). Not Windows: True."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        return bool(ctypes.windll.kernel32.GetConsoleWindow())
    except Exception:
        return True


def quiet_children() -> bool:
    """Start every child of a windowless process without a console window. True when this call applied it."""
    if sys.platform != "win32" or getattr(subprocess.Popen, "_aib_quiet", False) or has_console():
        return False
    orig = subprocess.Popen.__init__

    def init(self, *a, **k):
        flags = k.get("creationflags", 0) or 0
        if not flags & _OWN_CONSOLE:
            k["creationflags"] = flags | CREATE_NO_WINDOW
        orig(self, *a, **k)

    subprocess.Popen.__init__ = init
    subprocess.Popen._aib_quiet = True
    return True


def is_quiet() -> bool:
    """True when children of this process start without a console window (or there is a console to share)."""
    return sys.platform != "win32" or bool(getattr(subprocess.Popen, "_aib_quiet", False)) or has_console()
