"""The desktop app's rules, kept free of any window so they are tested headless.

- where the app keeps its own small files (settings.json, the single-copy lock, the window engine's profile);
- which brand opens: the one asked for, else the last one used, else the console's active brand, else none (first run);
- which port: the last one if it is still free (the window's saved look lives per address), else any free one;
- one copy only: a lock file the system frees when the process ends, plus a tiny local channel that tells the running
  copy to come forward (or to close, for the end-to-end test);
- which links leave the window for the normal browser;
- where the window goes: the saved place if it is still on a screen.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import sys
import threading
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_SIZE = (1440, 900)
MIN_SIZE = (900, 600)
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


# ------------------------------------------------------------------ places

def app_home() -> Path:
    """The app's own folder (never inside a brand folder). AIB_DESKTOP_HOME overrides it (tests, the smoke run). Apart
    from the AI Blocks Media Buyer app's folder, so the two apps never share settings or the one-copy lock."""
    env = os.environ.get("AIB_DESKTOP_HOME")
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "AIBlocks" / "D2C-OS"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "AIBlocks D2C OS"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "aiblocks-d2c-os"


def is_pack_root(d: Path) -> bool:
    return (d / "core" / "console" / "serve.py").is_file() and (d / "pyproject.toml").is_file()


def find_pack_root(start: Path) -> Path | None:
    """The pack (or repo) folder at or above `start`: the one with core/console/serve.py and pyproject.toml."""
    start = Path(start).resolve()
    for d in (start, *start.parents):
        if is_pack_root(d):
            return d
    return None


def repo_root() -> Path:
    """The folder the running core package belongs to (the pack when the app runs from it)."""
    return Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------ settings

def load_settings(home: Path) -> dict:
    try:
        d = json.loads((Path(home) / "settings.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(home: Path, data: dict) -> None:
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    tmp = home / f"settings.json.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, home / "settings.json")


# ------------------------------------------------------------------ brand

def is_brand(folder: Path | str | None) -> bool:
    return bool(folder) and Path(folder).is_dir() and (Path(folder) / "workspace.yaml").is_file()


def choose_brand(arg: str | None, settings: dict, repo: Path | None) -> tuple[Path | None, str]:
    """(brand folder or None, why). Order: the folder or brand id asked for, the last one used, the console's active
    brand (agency/active_brand, else the only or first brand), else None: the first-run page asks for one."""
    if arg:
        p = Path(arg)
        if not p.is_dir() and repo is not None and (Path(repo) / "clients" / arg).is_dir():
            p = Path(repo) / "clients" / arg
        if not p.is_dir():
            raise ValueError(f"no brand folder at {arg}")
        return p.resolve(), "asked for"
    last = settings.get("brand")
    if is_brand(last):
        return Path(last).resolve(), "last used"
    if repo is not None:
        from core.pack.agency import Agency
        ag = Agency(Path(repo))
        try:
            b = ag.active() or (ag.ids() or [None])[0]
        except Exception:
            b = None
        if b and (ag.clients / b).is_dir():
            return (ag.clients / b).resolve(), "active brand"
    return None, "none yet"


def brand_label(folder: Path | None) -> str:
    """The brand's name for the window title: the brand brain's name, else the folder name. Reads one small file."""
    if folder is None:
        return "choose a brand"
    try:
        ident = json.loads((Path(folder) / "brand_brain.json").read_text(encoding="utf-8")).get("identity") or {}
        name = ident.get("brand_name") or ident.get("name")
        if name:
            return str(name)
    except (OSError, ValueError, AttributeError):
        pass
    return Path(folder).name


def title(folder: Path | None) -> str:
    from core.desktop import APP_NAME
    return f"{APP_NAME} · {brand_label(folder)}"


# ------------------------------------------------------------------ port

def port_free(port: int, host: str = "127.0.0.1") -> bool:
    """True when nothing listens on host:port. Exclusive on Windows, where SO_REUSEADDR would let two servers share."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        elif os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, int(port)))
        return True
    except OSError:
        return False
    finally:
        s.close()


def choose_port(preferred: int | None = None, host: str = "127.0.0.1") -> int:
    """The last port when it is a normal one and still free (the window's saved look and sign-in live per address),
    else a free port the system picks. Never a privileged port, never the console's own 8767 default."""
    if preferred and 1024 < int(preferred) < 65536 and int(preferred) != 8767 and port_free(int(preferred), host):
        return int(preferred)
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((host, 0))
        return s.getsockname()[1]
    finally:
        s.close()


# ------------------------------------------------------------------ one copy only

class Instance:
    """One running copy per user. The first copy holds an OS lock on instance.lock (freed when the process ends, so a
    crash leaves nothing stale) and listens on a random local port for one-line commands carrying a secret token:
    'focus <token>' brings its window forward, 'quit <token>' closes it. A second copy finds the lock taken, reads
    instance.json for the port and token, sends 'focus' and exits."""

    def __init__(self, home: Path):
        self.home = Path(home)
        self.lock_path = self.home / "instance.lock"
        self.info_path = self.home / "instance.json"
        self._fh = None
        self._sock: socket.socket | None = None
        self.token = secrets.token_hex(16)
        self.info: dict = {}

    def acquire(self) -> bool:
        """True: this is the first copy (keep the object alive). False: another copy holds the lock."""
        self.home.mkdir(parents=True, exist_ok=True)
        fh = open(self.lock_path, "a+b")
        try:
            fh.seek(0)
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def listen(self, on_focus, on_quit=None, **info) -> int:
        """Start the command channel; write instance.json (pid, channel port, token and any extra facts)."""
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        s.listen(4)
        self._sock = s

        def loop():
            while True:
                try:
                    c, _ = s.accept()
                except OSError:
                    return
                with c:
                    try:
                        c.settimeout(2)
                        line = c.recv(256).decode("utf-8", "replace").strip()
                        cmd, _, tok = line.partition(" ")
                        if not secrets.compare_digest(tok, self.token):
                            c.sendall(b"no\n")
                            continue
                        if cmd == "focus":
                            if on_focus() is False:
                                c.sendall(b"no\n")
                                continue
                        elif cmd == "quit" and on_quit is not None:
                            on_quit()
                        else:
                            c.sendall(b"no\n")
                            continue
                        c.sendall(b"ok\n")
                    except Exception:
                        pass

        threading.Thread(target=loop, name="desktop-channel", daemon=True).start()
        self.update(pid=os.getpid(), channel=s.getsockname()[1], token=self.token, **info)
        return s.getsockname()[1]

    def update(self, **info) -> None:
        self.info.update(info)
        tmp = self.home / f"instance.json.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(self.info), encoding="utf-8")
        os.replace(tmp, self.info_path)

    @staticmethod
    def read(home: Path) -> dict:
        try:
            return json.loads((Path(home) / "instance.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    @staticmethod
    def send(home: Path, cmd: str, timeout: float = 2.0) -> bool:
        """Send 'focus' or 'quit' to the running copy. True when it answered ok."""
        info = Instance.read(home)
        if not info.get("channel") or not info.get("token"):
            return False
        if cmd == "focus" and sys.platform == "win32" and info.get("pid"):
            try:   # let the running copy take the foreground (Windows only lets the active app hand it over)
                import ctypes
                ctypes.windll.user32.AllowSetForegroundWindow(int(info["pid"]))
            except Exception:
                pass
        try:
            with socket.create_connection(("127.0.0.1", int(info["channel"])), timeout=timeout) as c:
                c.sendall(f"{cmd} {info['token']}\n".encode())
                c.settimeout(timeout)
                return c.recv(16).strip() == b"ok"
        except OSError:
            return False

    def release(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._fh is not None:
            try:
                self.info_path.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                self._fh.seek(0)
                if sys.platform == "win32":
                    import msvcrt
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self._fh.close()
            self._fh = None


# ------------------------------------------------------------------ links

OPEN_OUTSIDE = ("http", "https", "mailto")


def is_external(url: str, origin: str) -> bool:
    """True when a link should open in the normal browser: http(s) to any other address than the console's own, or
    mailto. Relative links, the console's own pages, #anchors, blob: and data: (in-page downloads) stay in the window."""
    u = urlparse(str(url or "").strip())
    if not u.scheme:
        return False
    if u.scheme == "mailto":
        return True
    if u.scheme not in ("http", "https"):
        return False
    o = urlparse(origin)
    return (u.scheme, (u.hostname or "").lower(), u.port or (443 if u.scheme == "https" else 80)) != \
           (o.scheme, (o.hostname or "").lower(), o.port or (443 if o.scheme == "https" else 80))


def is_own(url: str, origin: str) -> bool:
    u = urlparse(str(url or ""))
    return u.scheme in ("http", "https") and not is_external(url, origin)


# ------------------------------------------------------------------ window place

def window_place(saved: dict | None, screens: list[tuple[int, int, int, int]]) -> dict:
    """{width, height, x, y, maximized} for the new window. The saved size (never below MIN_SIZE, never above the
    biggest screen) and place when at least 120 x 80 pixels of its top band are still on a screen (a monitor may have
    been unplugged); else centred (x, y None)."""
    saved = saved or {}
    big_w = max([w for _, _, w, _ in screens] or [DEFAULT_SIZE[0]])
    big_h = max([h for _, _, _, h in screens] or [DEFAULT_SIZE[1]])

    def num(k, default):
        try:
            return int(saved.get(k, default))
        except (TypeError, ValueError):
            return default

    w = max(MIN_SIZE[0], min(num("width", DEFAULT_SIZE[0]), big_w))
    h = max(MIN_SIZE[1], min(num("height", DEFAULT_SIZE[1]), big_h))
    x, y = saved.get("x"), saved.get("y")
    out = {"width": w, "height": h, "x": None, "y": None, "maximized": bool(saved.get("maximized"))}
    if isinstance(x, int) and isinstance(y, int):
        for sx, sy, sw, sh in screens:
            vis_w = min(x + w, sx + sw) - max(x, sx)
            if vis_w >= 120 and sy <= y <= sy + sh - 80:
                out["x"], out["y"] = x, y
                break
    return out


# ------------------------------------------------------------------ version

def app_version(repo: Path, agent: str = "d2c-meta-media-buyer") -> str:
    """The pack version: the newest installed one in pack_versions/<agent>/, else agents/<agent>/agent.yaml, else 0.0.0."""
    repo = Path(repo)
    vs = [p.name for p in (repo / "pack_versions" / agent).glob("*") if p.is_dir() and SEMVER.match(p.name)]
    if vs:
        return max(vs, key=lambda v: tuple(int(x) for x in v.split(".")))
    try:
        import yaml
        v = str((yaml.safe_load((repo / "agents" / agent / "agent.yaml").read_text(encoding="utf-8")) or {}).get("version") or "")
        if SEMVER.match(v):
            return v
    except (OSError, ValueError):
        pass
    return "0.0.0"
