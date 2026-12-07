"""The built app's first code (PyInstaller runs this file; core/desktop/build.py).

1. Which code runs: when the exe sits in a pack folder (or under one), the pack's own core/ on disk, so every path the
   console reads (agents/, knowledge/, pack_versions/) is the pack's. Alone, the copy of core/ bundled next to the exe.
2. What child processes run: the console starts `python -m ...` jobs with sys.executable. With the pack's .venv (made
   by setup.cmd, same Python version) that is the venv's Python, so jobs get every package setup installed. Without
   one it stays this exe, which then acts as Python for `-m module`, `-c code`, `-` and `script.py`.
"""

import os
import runpy
import sys
from pathlib import Path


def _pack_root(start: Path):
    for d in (start, *start.parents):
        if (d / "core" / "console" / "serve.py").is_file() and (d / "pyproject.toml").is_file():
            return d
    return None


def _venv_python(pack: Path):
    """The pack's venv Python when it is the same Python version as this exe (packages built for it load here)."""
    cfg = pack / ".venv" / "pyvenv.cfg"
    try:
        ver = next((ln.split("=", 1)[1].strip() for ln in cfg.read_text(encoding="utf-8").splitlines()
                    if ln.split("=", 1)[0].strip() in ("version", "version_info")), "")
    except OSError:
        return None, None
    if ".".join(ver.split(".")[:2]) != f"{sys.version_info[0]}.{sys.version_info[1]}":
        return None, None
    scripts = pack / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    py = scripts / ("pythonw.exe" if os.name == "nt" else "python")
    if not py.exists():
        py = scripts / ("python.exe" if os.name == "nt" else "python3")
    site = pack / ".venv" / "Lib" / "site-packages"
    return (py if py.exists() else None), (site if site.is_dir() else None)


def setup() -> None:
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    exe = Path(sys.executable).resolve()
    pack = _pack_root(exe.parent)
    if pack is None:
        return   # the bundled core (next to the exe, already on sys.path) runs
    sys.path.insert(0, str(pack))
    py, site = _venv_python(pack)
    if site is not None:
        sys.path.append(str(site))   # last: the exe's own packages win; the venv's fill in what the exe left out
    if py is not None:
        os.environ["AIB_DESKTOP_EXE"] = str(exe)
        sys.executable = str(py)


def as_python(argv: list[str]) -> bool:
    """Run like `python ...` when the console started this exe as its Python. False: start the app."""
    args = list(argv[1:])
    while args and (args[0] in ("-I", "-B", "-u", "-E", "-s", "-S", "-O") or args[0] == "-X"):
        args = args[2:] if args[0] == "-X" else args[1:]
    if not args or args[0] in ("build",) or not (args[0] in ("-m", "-c", "-") or args[0].endswith(".py")):
        return False
    if args[0] == "-m":
        sys.argv = [args[1], *args[2:]]
        runpy.run_module(args[1], run_name="__main__", alter_sys=True)
    elif args[0] == "-c":
        sys.argv = ["-c", *args[2:]]
        exec(compile(args[1], "<string>", "exec"), {"__name__": "__main__"})
    elif args[0] == "-":
        sys.argv = ["-", *args[1:]]
        exec(compile(sys.stdin.read(), "<stdin>", "exec"), {"__name__": "__main__"})
    else:
        sys.argv = args
        runpy.run_path(args[0], run_name="__main__")
    return True


if __name__ == "__main__":
    setup()
    if not as_python(sys.argv):
        from core.desktop.app import main
        raise SystemExit(main(sys.argv[1:]))
