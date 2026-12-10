"""A windowless process (pythonw, as the desktop app, its server and the sync child run) starts console programs
without a console window once it imports core: no "claude" Windows Terminal windows on an owner's laptop.
Windows only; real processes, no network."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import core
from core import quiet

REPO = Path(core.__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="console windows are a Windows matter")

PROBE = r"""
import json, subprocess, sys
out = sys.argv[1]
import core   # the only thing an entry point does: import the package
r = subprocess.run([sys.executable.replace("pythonw.exe", "python.exe"), "-c",
                    "import ctypes; print(ctypes.windll.kernel32.GetConsoleWindow())"],
                   capture_output=True, text=True, timeout=60)
open(out, "w").write(json.dumps({"quiet": bool(getattr(subprocess.Popen, "_aib_quiet", False)),
                                 "child_window": r.stdout.strip(), "err": r.stderr[-500:]}))
"""


def _pythonw() -> Path:
    p = Path(sys.executable).with_name("pythonw.exe")
    if not p.exists():
        pytest.skip("no pythonw.exe beside this Python")
    return p


def test_windowless_process_starts_children_without_a_console_window(tmp_path):
    out = tmp_path / "probe.json"
    subprocess.run([str(_pythonw()), "-c", PROBE, str(out)], cwd=str(REPO), timeout=120,
                   creationflags=quiet.CREATE_NO_WINDOW | 0x00000008)   # DETACHED: no console, as the app has
    got = json.loads(out.read_text())
    assert got["quiet"], got
    assert got["child_window"] == "0", f"a console child of a windowless process got a window: {got}"


def test_core_init_applies_it():
    """The package itself applies it, so no entry point (app, server, sync child, scheduled task) can forget."""
    src = (REPO / "core" / "__init__.py").read_text(encoding="utf-8")
    assert "from core.quiet import quiet_children" in src


def test_caller_asked_console_is_kept():
    """A caller that asks for its own console (CREATE_NEW_CONSOLE) still gets one: only the default is changed."""
    seen = {}

    class Fake:
        _aib_quiet = False

        def __init__(self, *a, **k):
            seen.update(k)

    real = subprocess.Popen
    try:
        subprocess.Popen = Fake
        orig_has = quiet.has_console
        quiet.has_console = lambda: False
        assert quiet.quiet_children()
        Fake(["x"], creationflags=0x00000010)
        assert seen["creationflags"] == 0x00000010
        Fake(["x"])
        assert seen["creationflags"] == quiet.CREATE_NO_WINDOW
    finally:
        subprocess.Popen = real
        quiet.has_console = orig_has
