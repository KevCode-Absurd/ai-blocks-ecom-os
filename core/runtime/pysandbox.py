"""Read-only Python for the agent: pandas over the brand's own exports, nothing else.

The agent often needs a number no script wrote (orders in a date range, a cohort's repeat rate, spend on one ad
set). Plain Opus gets that by running Python on the raw data; the agent could only read finished analysis. This
gives it the same reach without giving it a shell:

- a separate Python process (the project's own interpreter, isolated mode: no current folder on the path, no user
  site, no PYTHON* settings), with an environment that holds no keys;
- an audit hook installed before the agent's code runs refuses: writing, deleting or renaming any file; reading
  anything outside the brand's data folders (inputs/, meta/, outputs/, creative_library/, brand_brain/) and the
  Python install; superseded or simulated files; subprocesses; network; and the libraries that read or write files
  in native code where the hook cannot see (duckdb, pyarrow, sqlite3);
- the warehouse stays behind query_warehouse.

It is a guard for a cooperating model, not a jail for hostile code: the PreToolUse guard and the ledger still
apply. The only cap is a wall-clock timeout so a runaway loop cannot hang a job.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

DATA_DIRS = ("inputs", "meta", "outputs", "creative_library", "brand_brain")
# Superseded, simulated or test-value files: kept on disk for history, never used for an answer.
from core.memory.safe_query import ORDER_ROW_PATHS, PRIVATE_PATHS, order_rows_allowed  # noqa: E402

# Superseded, simulated or test-value files, plus everything behind the privacy wall: never read here.
SUPERSEDED = ("/brand_brain/archive/", "/inputs/simulated/", "_test.", "_test_", "/.env", ".dev.vars", "credentials") + PRIVATE_PATHS
TIMEOUT_S = 600
KEEP_ENV = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "HOME", "LANG", "TZ")

PRELUDE = r'''
import os as _os, sys as _sys
_norm = lambda p: _os.path.normcase(_os.path.realpath(p)).replace("\\", "/")
_ALLOW = [_norm(p) + "/" for p in __ALLOW__]
_SYS = [_norm(p) + "/" for p in {_sys.prefix, _sys.base_prefix, _sys.exec_prefix} if p]
_DENY = __DENY__
_BLOCK_MODS = ("duckdb", "pyarrow", "sqlite3", "_sqlite3", "requests", "urllib3", "httpx", "socket")
_WRITE = _os.O_WRONLY | _os.O_RDWR | _os.O_CREAT | _os.O_APPEND | _os.O_TRUNC
_MUTATE = {"os.remove", "os.rename", "os.replace", "os.rmdir", "os.mkdir", "os.chmod", "os.truncate", "os.symlink",
           "os.link", "os.utime", "shutil.rmtree", "shutil.copyfile", "shutil.copytree", "shutil.move", "shutil.chown"}

def _readable(p):
    rp = _norm(p)
    if any(rp.startswith(s) for s in _SYS):
        return True
    if any(d in rp.lower() for d in _DENY):
        return False
    return any(rp.startswith(a) or rp + "/" == a for a in _ALLOW)

def _hook(event, args):
    if event == "open":
        path, mode, flags = args
        if isinstance(path, int):
            return
        if (mode and any(c in str(mode) for c in "wax+")) or (flags or 0) & _WRITE:
            raise PermissionError("read-only: this Python cannot write files")
        if not _readable(path):
            raise PermissionError(f"not readable here (only the brand's data folders, and never superseded files): {path}")
    elif event in _MUTATE:
        raise PermissionError("read-only: this Python cannot change files")
    elif event.startswith("subprocess.") or event in ("os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile",
                                                      "os.fork", "os.kill"):
        raise PermissionError("no subprocesses here")
    elif event in ("socket.connect", "socket.bind", "socket.getaddrinfo", "socket.sendto", "sqlite3.connect"):
        raise PermissionError("no network or databases here; use query_warehouse for the warehouse")
    elif event == "import" and args and str(args[0]).split(".")[0] in _BLOCK_MODS:
        raise ImportError(f"{args[0]} is not available in read-only Python (network, or file access the guard cannot see); use query_warehouse for the warehouse")

_sys.addaudithook(_hook)
del _hook
_os.chdir(__ROOT__)
'''


def prelude(root: Path) -> str:
    allow = [str((root / d).resolve()) for d in DATA_DIRS]
    deny = SUPERSEDED + (() if order_rows_allowed(root) else ORDER_ROW_PATHS)  # the owner's privacy switch
    return (PRELUDE.replace("__ALLOW__", repr(allow)).replace("__DENY__", repr(deny))
            .replace("__ROOT__", repr(str(root.resolve()))))


def run_python(root: Path, code: str, timeout: int = TIMEOUT_S) -> dict:
    """Run `code` read-only against the brand folder `root`. Returns stdout, stderr and the exit code, in full."""
    env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "MPLBACKEND": "Agg"})
    try:
        p = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-"], input=prelude(root) + "\n" + code, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=env, cwd=str(root.resolve()), timeout=timeout)
        return {"exit_code": p.returncode, "stdout": p.stdout, "stderr": p.stderr}
    except subprocess.TimeoutExpired as e:
        return {"exit_code": None, "stdout": e.stdout or "", "stderr": f"stopped after {timeout}s (runaway guard)"}
