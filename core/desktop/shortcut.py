"""A Start menu shortcut for this user (Windows, no admin). Only made when the person asks: the first-run bar's Add
button or `python -m core.desktop --add-shortcut`."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from core.desktop import APP_NAME, TOWN


def start_menu_dir() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def target(repo: Path, home: Path) -> dict:
    """What the shortcut starts: the built exe itself, or (from source) pythonw -m core.desktop in the pack folder."""
    if getattr(sys, "frozen", False):
        exe = Path(os.environ.get("AIB_DESKTOP_EXE") or sys.executable).resolve()   # entry.py may point sys.executable at the venv
        return {"target": str(exe), "args": "", "cwd": str(exe.parent), "icon": str(exe)}
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe")
    from core.desktop.icon import cached_ico
    ico = cached_ico(Path(home) / "app.ico")
    return {"target": str(pyw if pyw.exists() else py), "args": "-m core.desktop" + ("" if TOWN else " --os"), "cwd": str(repo), "icon": str(ico)}


PS = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:AIB_LNK);$s.TargetPath=$env:AIB_TARGET;"
      "$s.Arguments=$env:AIB_ARGS;$s.WorkingDirectory=$env:AIB_CWD;$s.IconLocation=$env:AIB_ICON;"
      "$s.Description=$env:AIB_DESC;$s.Save()")


def add(repo: Path, home: Path, runner=subprocess.run) -> dict:
    """Make (or replace) the shortcut. Values go to PowerShell through the environment, never into the command text."""
    if sys.platform != "win32":
        return {"ok": False, "error": "The Start menu shortcut is for Windows."}
    t = target(repo, home)
    lnk = start_menu_dir() / f"{APP_NAME}.lnk"
    lnk.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "AIB_LNK": str(lnk), "AIB_TARGET": t["target"], "AIB_ARGS": t["args"], "AIB_CWD": t["cwd"],
           "AIB_ICON": t["icon"], "AIB_DESC": "Your whole D2C brand in one app"}
    r = runner(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS], env=env, capture_output=True, text=True,
               timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        return {"ok": False, "error": (r.stderr or r.stdout or "PowerShell failed").strip()[:300]}
    return {"ok": True, "path": str(lnk)}
