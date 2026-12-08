"""The console as a desktop app (core/desktop/PRD.md).

    python -m core.desktop [brand_folder]        open AI Blocks D2C Town in its own window (pywebview, Edge WebView2)
    python -m core.desktop --os [brand]          the same console as AI Blocks D2C OS (the black and white look, /)
    python -m core.desktop --add-shortcut         add the app to the Start menu (Windows, no admin)
    python -m core.desktop build                  the Town app: dist/AIBlocks-D2C-Town-<version>-win64.zip
    python -m core.desktop build --variant os     the OS app: dist/AIBlocks-D2C-OS-<version>-win64.zip
    python -m core.desktop.smoke [--exe PATH]     end to end: start, overview answers, page loads, close, port free

core/desktop/state.py holds the rules (port, single copy, brand order, links, window place) without a window, so the
tests run headless; app.py is the window; build.py makes the exe; entry.py is the exe's first code.
Install the window and the builder with: pip install -e ".[desktop]"

Two apps share this code. AI Blocks D2C OS opens the console at /. AI Blocks D2C Town opens the same server at
/town/ (core/console/ui_town/: the town shell over the same screens and data). Which one runs: AIB_DESKTOP_VARIANT
(town|os), else the exe's own name ("... Town.exe" or "... D2C OS.exe"), else --os on the command line; Town is the
default. Each keeps
its own settings, one-copy lock, window place, icon colour and Start menu entry.
"""

import os
import sys
from pathlib import Path


def _variant() -> str:
    """D2C Town is the default app. D2C OS runs when asked: AIB_DESKTOP_VARIANT=os, a built exe of that name
    ("AI Blocks D2C OS.exe"), or --os / --variant os on the command line."""
    v = (os.environ.get("AIB_DESKTOP_VARIANT") or "").strip().lower()
    if v in ("town", "os"):
        return v
    exe = os.environ.get("AIB_DESKTOP_EXE") or (sys.executable if getattr(sys, "frozen", False) else "")
    if exe:
        stem = Path(exe).stem.lower()
        if "town" in stem:
            return "town"
        if "d2c os" in stem or "d2c-os" in stem:
            return "os"
    args = sys.argv[1:]
    if "--os" in args or "--variant=os" in args or any(a == "--variant" and b == "os" for a, b in zip(args, args[1:])):
        return "os"
    return "town"


VARIANT = _variant()
TOWN = VARIANT == "town"
APP_NAME = "AI Blocks D2C Town" if TOWN else "AI Blocks D2C OS"
START_PATH = "/town/" if TOWN else "/"
