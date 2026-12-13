"""The console in its own window (core/desktop/PRD.md, "How it works").

Order, for speed: take the single-copy lock, start the console server in its own process (core/desktop/server_proc.py:
the heavy imports run there, on another core), then open the window at once on a still "Opening <brand>" page; the
window moves to the console as soon as the server answers. Closing the window stops the server and saves the brand,
the port and the window's place. AIB_DESKTOP_INPROCESS=1 runs the server in a thread of this process instead.

    python -m core.desktop [brand_folder] [--port N] [--debug] [--timing FILE] [--add-shortcut]

--timing FILE writes when each moment happened (ms after the process started): window shown, server ready, the
overview's data answered and drawn, then a few screen switches. core/desktop/smoke.py --measure reads it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

from core.desktop import APP_NAME, START_PATH, TOWN, state


def process_start() -> float:
    """When this process started (epoch seconds): the moment of the double-click, as near as the system knows."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes as w
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = w.HANDLE
            k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
            ft = [w.FILETIME() for _ in range(4)]
            if k.GetProcessTimes(k.GetCurrentProcess(), *[ctypes.byref(f) for f in ft]):
                return ((ft[0].dwHighDateTime << 32) | ft[0].dwLowDateTime) / 1e7 - 11644473600
        except Exception:
            pass
    return time.time()


T0 = process_start()


class Timing:
    def __init__(self, path: str | None):
        self.path = Path(path) if path else None
        self.marks: dict = {}
        self._lock = threading.Lock()

    def mark(self, name: str, at: float | None = None, **extra) -> None:
        if self.path is None:
            return
        with self._lock:
            self.marks[name] = round(((at if at is not None else time.time()) - T0) * 1000, 1)
            self.marks.update(extra)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.marks, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)


class Server:
    """The console server (core/console/serve.py make_server) in a background thread of this process."""

    def __init__(self, port: int, timing: Timing):
        self.port = port
        self.timing = timing
        self.httpd = None
        self.error: str | None = None
        self.ready = threading.Event()
        self.thread: threading.Thread | None = None
        self.on_switch = None   # fn(brand folder) after the brand menu switches brands (App remembers it)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def brand_root(self) -> Path | None:
        return self.httpd.brand_root() if self.httpd is not None else None

    def start(self, brand: Path) -> None:
        self.ready.clear()
        self.error = None
        self.thread = threading.Thread(target=self._run, args=(Path(brand),), name="console-server", daemon=True)
        self.thread.start()

    @staticmethod
    def _bundle(out: dict) -> None:
        """The page's two bundles (core/console/bundle.py), built while the slow imports run: the build is mostly a
        node syntax check (another process) and gzip, which both leave Python free."""
        try:
            from core.console import bundle as speed
            ui = Path(speed.__file__).with_name("ui")
            b = speed.Bundles(ui, cache_dir=bundle_cache_dir(ui))
            b.fresh()
            out["bundles"] = b
        except Exception:
            traceback.print_exc()

    def _run(self, brand: Path) -> None:
        try:
            pre: dict = {}
            tb = threading.Thread(target=self._bundle, args=(pre,), name="console-bundles", daemon=True)
            tb.start()
            from core.console.serve import make_server
            self.timing.mark("server_imported")
            tb.join(15)
            try:
                self.httpd = make_server(brand, self.port, host="127.0.0.1", bundles=pre.get("bundles"))
            except OSError:   # the port was taken between the check and the bind: any free one
                self.port = state.choose_port(None)
                self.httpd = make_server(brand, self.port, host="127.0.0.1", bundles=pre.get("bundles"))
            if self.on_switch is not None:
                self.httpd.on_brand_switch(self.on_switch)
            self.timing.mark("server_ready")
        except BaseException as e:
            traceback.print_exc()
            self.error = f"{type(e).__name__}: {e}"
            self.ready.set()
            return
        self.ready.set()
        threading.Thread(target=self._warm, name="console-warm", daemon=True).start()
        self.httpd.serve_forever(poll_interval=0.25)

    def _warm(self) -> None:
        """Warm the brand metadata at once, then quietly pre-warm the core buyer-desk screens on a single keep-alive
        connection after Overview has rendered, so switching screens hits the in-memory cache in milliseconds."""
        import http.client
        from datetime import date, timedelta
        try:
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
            hdrs = {"Accept-Encoding": "gzip"}
            c.request("GET", "/api/brand", headers=hdrs)
            r = c.getresponse()
            raw = r.read()
            if r.getheader("Content-Encoding") == "gzip":
                import gzip
                raw = gzip.decompress(raw)
            brand = json.loads(raw.decode("utf-8")) if r.status == 200 and raw else {}
            data_to = brand.get("data_to")
            if brand and not brand.get("no_data"):
                # Warm the exact first screen's endpoints (Overall Brand + Agent Overview + OS Structure) sequentially
                # so the page's own requests join in-flight without contending on DuckDB.
                today = date.today().isoformat()
                for path in (
                    f"/api/desk/brand/overview?from={today}&to={today}&pulse=later",
                    "/api/desk/brand/overview/pulse",
                    "/api/desk/agents/overview",
                    "/api/desk/os/structure?days=30",
                ):
                    c.request("GET", path, headers=hdrs)
                    c.getresponse().read()
            # Let first paint & user interaction settle uncontested before warming secondary tabs
            time.sleep(2.5)
            paths = ["/api/actions", "/api/ads"]
            if data_to and data_to != "None":
                try:
                    d_to = date.fromisoformat(str(data_to)[:10])
                    d_from = (d_to - timedelta(days=29)).isoformat()
                    d_to_s = d_to.isoformat()
                    paths = [
                        f"/api/manager?from={d_to_s}&to={d_to_s}&level=campaign&show=delivery",
                        "/api/actions",
                        f"/api/profit?from={d_to_s}&to={d_to_s}&days=all",
                        "/api/ads",
                        "/api/desk/analysis?scope=account",
                        "/api/desk/plan",
                        "/api/signals",
                        f"/api/today?from={d_from}&to={d_to_s}",
                    ]
                except ValueError:
                    pass
            for p in paths:
                if self.httpd is None:
                    break
                try:
                    c.request("GET", p, headers=hdrs)
                    c.getresponse().read()
                except Exception:
                    break
            c.close()
        except Exception:
            pass

    def stop(self) -> None:
        """Stop answering, let answers already being written finish (a second at most), then free the port."""
        if self.httpd is not None:
            self.httpd.handle_error = lambda *a: None   # the window is gone: broken connections are expected now
            self.httpd.shutdown()
            for t in threading.enumerate():
                if t.daemon and "process_request" in t.name:
                    t.join(1.0)
            self.httpd.server_close()
        if self.thread is not None:
            self.thread.join(5)



class _Running:
    """ProcServer.httpd while its process answers: App only asks whether a server is up."""


class RemoteServer(Server):
    """Connects the Desktop App directly to a 24/7 Cloud Console URL instead of spawning local Python/DuckDB."""

    def __init__(self, cloud_url: str, timing: Timing):
        super().__init__(0, timing)
        clean = cloud_url.strip().rstrip("/")
        if not clean.startswith(("http://", "https://")):
            raise ValueError(f"cloud URL must start with http:// or https://, got {cloud_url!r}")
        self._base_url = clean

    @property
    def url(self) -> str:
        return self._base_url

    def brand_root(self) -> Path | None:
        return None

    def start(self, brand: Path | None) -> None:
        self.ready.clear()
        self.error = None
        self.thread = threading.Thread(target=self._probe, name="cloud-server-probe", daemon=True)
        self.thread.start()

    def _probe(self) -> None:
        import urllib.request

        health = f"{self._base_url}/healthz"
        last_err = "The cloud console did not answer."
        for attempt in range(6):
            if attempt:
                time.sleep(min(2.0, 0.4 * attempt))
            try:
                req = urllib.request.Request(health, headers={"User-Agent": "AIBlocks-D2C-OS-Desktop/1.0"})
                with urllib.request.urlopen(req, timeout=12) as resp:
                    if 200 <= resp.status < 400:
                        self.httpd = _Running()
                        self.timing.mark("server_ready")
                        self.ready.set()
                        return
                    last_err = f"Cloud console returned HTTP {resp.status} at {health}"
            except Exception as exc:
                last_err = f"Could not reach cloud console at {self._base_url}: {exc}"
        self.error = last_err
        self.ready.set()

    def stop(self) -> None:
        self.httpd = None


def _open_rotating_log(path: Path, max_bytes: int = 1_000_000):
    """Open a log file in append mode, rotating to .1 if it exceeds max_bytes so desktop/server logs stay bounded."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.exists() and path.stat().st_size > max_bytes:
            bak = path.with_suffix(path.suffix + ".1")
            if bak.exists():
                bak.unlink()
            path.replace(bak)
    except OSError:
        pass
    f = open(path, "a", encoding="utf-8", buffering=1)
    try:
        from datetime import datetime
        f.write(f"\n--- session {datetime.now().isoformat(timespec='seconds')} ---\n")
    except OSError:
        pass
    return f


class ProcServer(Server):
    """The console server in its own process (core/desktop/server_proc.py), the default. The window engine and the
    server no longer share one Python: a cold first screen's reads ran about twice as slow when they did. Same
    interface as Server; set AIB_DESKTOP_INPROCESS=1 for the old in-thread server."""

    def __init__(self, port: int, timing: Timing, log_dir: Path | None = None):
        super().__init__(port, timing)
        self.proc = None
        self.log_dir = log_dir
        self._root: Path | None = None
        self.on_ready = None
        self.on_crash = None

    def brand_root(self) -> Path | None:
        return self._root if self.httpd is not None else None

    def start(self, brand: Path) -> None:
        import subprocess
        self.ready.clear()
        self.error = None
        self._root = Path(brand).resolve()
        log = subprocess.DEVNULL
        if self.log_dir is not None:
            try:
                log = _open_rotating_log(self.log_dir / "server.log")
            except OSError:
                log = subprocess.DEVNULL
        # the server warms what this app's first screen asks for (founder_routes.prewarm), so it is told which app
        # it serves: --os on this command line does not reach it
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "AIB_DESKTOP_VARIANT": "town" if TOWN else "os"}
        try:
            self.proc = subprocess.Popen(
                [sys.executable, "-m", "core.desktop.server_proc", str(self._root), "--port", str(self.port)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, cwd=str(state.repo_root()), env=env,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=0x08000000 if sys.platform == "win32" else 0)   # CREATE_NO_WINDOW
        except OSError as e:
            self.error = f"The console server could not start: {e}"
            self.ready.set()
            return
        finally:
            if log is not subprocess.DEVNULL:
                log.close()   # the child has its own handle
        self.thread = threading.Thread(target=self._read, args=(self.proc,), name="console-server-pipe", daemon=True)
        self.thread.start()

    def _read(self, proc) -> None:
        try:
            for line in proc.stdout:
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                ev = m.get("event")
                if ev == "imported":
                    self.timing.mark("server_imported", at=m.get("t"))
                elif ev == "ready":
                    self.port = int(m["port"])
                    self.httpd = _Running()
                    self.timing.mark("server_ready", at=m.get("t"))
                    self.ready.set()
                    if self.on_ready is not None:
                        try:
                            self.on_ready(self.port)
                        except Exception:
                            traceback.print_exc()
                    threading.Thread(target=self._warm, name="console-warm", daemon=True).start()
                elif ev == "brand" and m.get("root"):
                    self._root = Path(m["root"])
                    if self.on_switch is not None:
                        try:
                            self.on_switch(self._root)
                        except Exception:
                            traceback.print_exc()
                elif ev == "error":
                    self.error = m.get("error") or "The console server stopped."
        except (OSError, ValueError):
            pass
        if proc is self.proc:   # the process has ended (stopped, crashed or killed)
            was_ready = self.ready.is_set()
            self.httpd = None
            msg = self.error or f"The console server stopped unexpectedly (exit {proc.poll()}). See server.log."
            if not was_ready:
                self.error = msg
                self.ready.set()
            elif self.on_crash is not None:
                try:
                    self.on_crash(msg)
                except Exception:
                    traceback.print_exc()

    def stop(self) -> None:
        """Ask the server to stop (it lets answers being written finish), wait for it to free the port, else end it."""
        import subprocess
        p, self.proc = self.proc, None
        self.httpd = None
        if p is None:
            return
        try:
            p.stdin.write("quit\n")
            p.stdin.flush()
            p.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(2)
        if self.thread is not None:
            self.thread.join(2)

def dark_mode() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def _esc(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>{title}</title><style>
:root{{color-scheme:light dark;--bg:#fff;--fg:#0b0b0c;--mute:#6b6b70;--line:#e4e4e7}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0b0b0c;--fg:#f4f4f5;--mute:#a1a1aa;--line:#27272a}}}}
html,body{{margin:0;height:100%;background:var(--bg);color:var(--fg);font:14px/1.5 "Segoe UI",system-ui,sans-serif}}
main{{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;padding:24px;box-sizing:border-box;text-align:center}}
h1{{font-size:18px;font-weight:600;margin:0}} p{{margin:0;color:var(--mute);max-width:440px}}
.bar{{width:160px;height:2px;background:var(--line);overflow:hidden;border-radius:2px}}
.bar i{{display:block;width:40%;height:100%;background:var(--fg);animation:m 1.1s ease-in-out infinite}}
@keyframes m{{0%{{transform:translateX(-100%)}}100%{{transform:translateX(250%)}}}}
button{{font:inherit;font-weight:600;padding:8px 16px;border-radius:8px;border:1px solid var(--fg);background:var(--fg);color:var(--bg);cursor:pointer}}
button.line{{background:transparent;color:var(--fg)}} code{{font:12px ui-monospace,Consolas,monospace}} #err{{color:#dc2626}}
</style></head><body><main>{body}</main><script>{script}</script></body></html>"""


def loading_page(label: str) -> str:
    return PAGE.format(title=_esc(APP_NAME), script="", body=f"<h1>Opening {_esc(label)}</h1><div class='bar'><i></i></div>")


def first_run_page() -> str:
    body = ("<h1>Choose your brand</h1><p>Pick the brand's folder: <code>clients/&lt;brand&gt;</code> inside the pack. "
            "No brand yet? Double-click <b>setup.cmd</b> in the pack folder first, then open this app again.</p>"
            "<button id='pick'>Choose the brand folder</button><p id='err'></p>")
    script = ("document.getElementById('pick').onclick=async()=>{const e=document.getElementById('err');e.textContent='';"
              "const r=await window.pywebview.api.pick_brand();if(r&&r.error)e.textContent=r.error;};")
    return PAGE.format(title=_esc(APP_NAME), body=body, script=script)


def error_page(msg: str) -> str:
    body = (f"<h1>The console could not start</h1><p id='err'>{_esc(msg)}</p>"
            "<button id='again'>Try again</button><button id='pick' class='line'>Choose another brand folder</button>")
    script = ("document.getElementById('again').onclick=()=>window.pywebview.api.retry();"
              "document.getElementById('pick').onclick=async()=>{const r=await window.pywebview.api.pick_brand();"
              "if(r&&r.error)document.getElementById('err').textContent=r.error;};")
    return PAGE.format(title=_esc(APP_NAME), body=body, script=script)


# Links: another site opens in the normal browser; a console page meant for a new tab (the guide) opens in a single
# reusable secondary window. Downloads (attachment answers, blob: links) stay with the window engine, which asks where to save.
LINKS_JS = r"""(function(){if(window.__aibDesk)return;window.__aibDesk=1;
document.addEventListener('click',function(e){var a=e.target&&e.target.closest?e.target.closest('a[href]'):null;
if(!a||a.hasAttribute('download'))return;var u;try{u=new URL(a.getAttribute('href'),location.href)}catch(x){return}
var web=u.protocol==='http:'||u.protocol==='https:';
if((web&&u.origin!==location.origin)||u.protocol==='mailto:'){e.preventDefault();window.pywebview.api.open_external(u.href);return}
if(web&&a.target&&a.target!=='_self'&&a.target!=='_top'&&a.target!=='_parent'){e.preventDefault();window.pywebview.api.open_window(u.href)}},true);})();"""

SHORTCUT_JS = r"""(function(){if(document.getElementById('aib-sc'))return;var b=document.createElement('div');b.id='aib-sc';
b.setAttribute('role','status');b.style.cssText='position:fixed;left:50%;bottom:16px;transform:translateX(-50%);z-index:99999;'+
'display:flex;gap:10px;align-items:center;padding:10px 12px 10px 16px;border-radius:10px;font:13px "Segoe UI",system-ui,sans-serif;'+
'background:#0b0b0c;color:#f4f4f5;box-shadow:0 8px 24px rgba(0,0,0,.25)';
b.innerHTML='<span>Add @APP@ to the Start menu?</span>';
function btn(t,main,f){var x=document.createElement('button');x.textContent=t;x.style.cssText='font:inherit;font-weight:600;cursor:pointer;'+
'padding:5px 12px;border-radius:7px;border:1px solid #f4f4f5;'+(main?'background:#f4f4f5;color:#0b0b0c':'background:transparent;color:#f4f4f5');
x.onclick=f;b.appendChild(x)}
btn('Add',1,async function(){var r=await window.pywebview.api.add_shortcut();b.firstChild.textContent=r&&r.ok?'Added to the Start menu.':'Could not add it: '+((r&&r.error)||'');
setTimeout(function(){b.remove()},2500);while(b.children.length>1)b.lastChild.remove()});
btn('Not now',0,function(){window.pywebview.api.dismiss_shortcut();b.remove()});document.body.appendChild(b)})();""".replace("@APP@", APP_NAME)

# --timing: the overview's data and drawing, then screen switches, timed by the console's own progress bar (lib.js
# show(): #progress turns "done" when a screen has rendered).
TIMING_JS = r"""(function(){if(window.__aibTiming)return;window.__aibTiming=1;var T=performance.timeOrigin;
function now(){return T+performance.now()}
function done(id){var p=document.getElementById('progress');var pg=document.querySelector('.page[data-screen="'+id+'"]:not(.next)');
return !!(p&&/\bdone\b/.test(p.className)&&pg)}
function until(f,cb,lim){var t=now();(function tick(){if(f())return requestAnimationFrame(function(){requestAnimationFrame(function(){cb(now())})});
if(now()-t>(lim||60000))return cb(null);requestAnimationFrame(tick)})()}
function api(cb){if(window.pywebview&&window.pywebview.api&&window.pywebview.api.timing)cb();else window.addEventListener('pywebviewready',cb,{once:true})}
function first(){var pg=document.querySelector('.page[data-screen]:not(.next)');return pg?pg.dataset.screen:''}
until(function(){var f=first();return !!f&&done(f)},function(t){   // whichever screen the console opened on
 var ov=performance.getEntriesByType('resource').filter(function(e){return /\/api\/desk\/(brand\/)?overview/.test(e.name)})[0];
 var out={page_start:T,overview_rendered:t,overview_api:ov?T+ov.responseEnd:null,first_screen:document.querySelector('.page')&&document.querySelector('.page').dataset.screen};
 var seq=['today','actions','manager','agent','profit','brand-overview'],sw={};
 function next(i){if(i>=seq.length){out.switches=sw;
  var pu=performance.getEntriesByType('resource').filter(function(e){return /\/api\/desk\/brand\/overview\/pulse/.test(e.name)})[0];
  out.pulse_api=pu?T+pu.responseEnd:null;out.res=performance.getEntriesByType('resource').map(function(e){var u=new URL(e.name);
  return [u.pathname+u.search.slice(0,40),Math.round(e.startTime),Math.round(e.responseEnd)]});api(function(){window.pywebview.api.timing(out)});return}
  var id=seq[i],t0=now();location.hash='#'+id;until(function(){return done(id)},function(t1){sw[id]=t1?Math.round(t1-t0):null;setTimeout(function(){next(i+1)},300)},20000)}
 setTimeout(function(){next(0)},4000);   // switches once the first screen's follow-up reads have settled
});})();"""


class Api:
    """What the pages in the window may ask the app for (pywebview's js_api). Attributes stay private: pywebview
    exposes every public one to the page."""

    def __init__(self, app: "App"):
        self._app = app

    def open_external(self, url: str) -> bool:
        if state.is_external(url, self._app.server.url) and str(url).split(":", 1)[0].lower() in state.OPEN_OUTSIDE:
            webbrowser.open(str(url))
            return True
        return False

    def open_window(self, url: str) -> bool:
        if not state.is_own(url, self._app.server.url):
            return self.open_external(url)
        import urllib.parse
        import webview

        target_url = str(url)
        parsed = urllib.parse.urlsplit(target_url)
        is_guide = parsed.path.rstrip("/") == "/guide"
        key = "guide" if is_guide else (parsed.path.rstrip("/") or "secondary")
        title = f"{APP_NAME} · Guide" if is_guide else APP_NAME

        with self._app._child_lock:
            existing = self._app._child_windows.get(key)
            if existing is not None and existing not in getattr(webview, "windows", ()):
                self._app._child_windows.pop(key, None)
                existing = None

            if existing is not None:
                try:
                    cur = existing.get_current_url() or ""
                except Exception:
                    cur = ""
                cur_p = urllib.parse.urlsplit(cur)
                same_doc = (
                    cur_p.scheme == parsed.scheme
                    and cur_p.netloc == parsed.netloc
                    and cur_p.path.rstrip("/") == parsed.path.rstrip("/")
                )
                navigated = False
                if same_doc and parsed.fragment:
                    try:
                        frag_js = json.dumps("#" + parsed.fragment)
                        existing.run_js(
                            f"if(location.hash==={frag_js}){{window.dispatchEvent(new HashChangeEvent('hashchange'))}}"
                            f"else{{location.hash={frag_js}}}"
                        )
                        navigated = True
                    except Exception:
                        navigated = False
                if not navigated:
                    try:
                        existing.load_url(target_url)
                    except Exception:
                        self._app._child_windows.pop(key, None)
                        existing = None
                if existing is not None:
                    self._app._focus_child_window(existing)
                    return True

            w = webview.create_window(
                title, target_url,
                width=1100, height=820, js_api=self, background_color=self._app.bg,
                text_select=True, zoomable=True,
            )
            if w is None:
                return False
            self._app._child_windows[key] = w

            def _on_child_closed():
                with self._app._child_lock:
                    if self._app._child_windows.get(key) is w:
                        self._app._child_windows.pop(key, None)

            w.events.closed += _on_child_closed
            w.events.loaded += lambda: w.run_js(LINKS_JS)
            return True

    def pick_brand(self):
        import webview
        got = self._app.window.create_file_dialog(webview.FileDialog.FOLDER)
        if not got:
            return {"cancelled": True}
        folder = Path(got[0] if isinstance(got, (list, tuple)) else got)
        if not state.is_brand(folder):
            return {"error": f"{folder.name} is not a brand folder (it has no workspace.yaml). Pick clients/<brand> "
                             "inside the pack, or run setup.cmd first."}
        self._app.open_brand(folder)
        return {"ok": True}

    def retry(self):
        self._app.open_brand(self._app.brand)
        return {"ok": True}

    def add_shortcut(self):
        from core.desktop import shortcut
        r = shortcut.add(state.repo_root(), self._app.home)
        self._app.settings["shortcut_offered"] = True
        return r

    def dismiss_shortcut(self):
        self._app.settings["shortcut_offered"] = True
        return True

    def save_excel(self, scope: str = "all", from_day: str = "", to_day: str = "", founder_period: str = "all"):
        """Fetch the formatted Excel workbook from server_proc (keeping pandas/duckdb out of the GUI process) and save
        it via the native Windows Save dialog."""
        import http.client
        import re as _re
        import urllib.parse
        import webview

        root = self._app.server.brand_root() or self._app.brand
        if root is None:
            return {"error": "No brand is open."}
        params = {k: v.strip() for k, v in (
            ("scope", scope or "all"),
            ("from", from_day or ""),
            ("to", to_day or ""),
            ("founder_period", founder_period or "all"),
        ) if v and v.strip()}
        try:
            c = http.client.HTTPConnection("127.0.0.1", self._app.server.port, timeout=120)
            try:
                c.request("GET", "/api/export/excel?" + urllib.parse.urlencode(params))
                r = c.getresponse()
                data = r.read()
                if r.status != 200:
                    return {"error": f"Export failed (HTTP {r.status})."}
                cd = r.getheader("Content-Disposition") or ""
                m = _re.search(r'filename="?([^";]+)"?', cd)
                fname = m.group(1) if m else f"{root.name}-export.xlsx"
            finally:
                c.close()
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

        dl_dir = Path.home() / "Downloads"
        if not dl_dir.is_dir():
            dl_dir = Path.home()
        got = self._app.window.create_file_dialog(
            webview.FileDialog.SAVE,
            directory=str(dl_dir),
            save_filename=fname,
            file_types=("Excel Workbook (*.xlsx)",),
        )
        if not got:
            return {"cancelled": True}
        out = Path(got[0] if isinstance(got, (list, tuple)) else got)
        if out.suffix.lower() != ".xlsx":
            out = out.with_suffix(".xlsx")
        out.write_bytes(data)
        return {"ok": True, "path": str(out), "filename": out.name}

    def open_file(self, path: str) -> bool:
        """Open a saved local export file (.xlsx, .csv, .md, .html, .pdf) inside allowed export directories."""
        from core.common import confine_path
        p = Path(str(path or ""))
        if not p.is_file() or p.suffix.lower() not in (".xlsx", ".csv", ".md", ".html", ".pdf"):
            return False
        root = self._app.server.brand_root() or self._app.brand
        allowed_roots = [Path.home() / "Downloads"]
        if root is not None:
            allowed_roots.append(Path(root) / "outputs")
        permitted = False
        for base in allowed_roots:
            try:
                confine_path(base, p)
                permitted = True
                break
            except ValueError:
                continue
        if not permitted:
            return False
        if sys.platform == "win32":
            os.startfile(str(p))
            return True
        return False

    def timing(self, data: dict):
        """The page's own clock (epoch ms) turned into ms after the process started."""
        ms = lambda v: round(float(v) - T0 * 1000, 1) if v else None
        self._app.timing.mark("timing_done", page_start=ms(data.get("page_start")), overview_api=ms(data.get("overview_api")),
                              pulse_api=ms(data.get("pulse_api")),
                              overview_rendered=ms(data.get("overview_rendered")), first_screen=data.get("first_screen"),
                              switch_ms=data.get("switches") or {}, resources=data.get("res") or [])
        return True


def _win32_window_handles(pid: int) -> list[int]:
    """Top-level Win32 window handles owned by `pid` that are visible or minimized (excludes hidden/zombie handles)."""
    if sys.platform != "win32" or not pid:
        return []
    try:
        import ctypes
        from ctypes import wintypes as wt
        u32 = ctypes.windll.user32
        found: list[int] = []
        cb_type = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def cb(hwnd, _lp):
            wpid = wt.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
            if wpid.value == pid and (u32.IsWindowVisible(hwnd) or u32.IsIconic(hwnd)):
                if u32.GetWindowTextLengthW(hwnd) > 0:
                    found.append(int(hwnd))
            return True

        u32.EnumWindows(cb_type(cb), 0)
        return found
    except Exception:
        return []


def _terminate_pid(pid: int) -> None:
    """Terminate a stale windowless zombie copy cleanly on Windows without opening a console."""
    if sys.platform != "win32" or not pid or int(pid) == os.getpid():
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x0001, False, int(pid))   # PROCESS_TERMINATE
        if h:
            try:
                k32.TerminateProcess(h, 0)
            finally:
                k32.CloseHandle(h)
    except Exception:
        pass


def _force_exit(code: int = 0) -> None:
    """Exit cleanly on Windows even if WinForms / WebView2 .NET threads hang during teardown."""
    for f in (sys.stdout, sys.stderr):
        try:
            f.flush()
        except Exception:
            pass
    if sys.platform == "win32":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = ctypes.c_void_p
            k.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            k.TerminateProcess(k.GetCurrentProcess(), code)
        except Exception:
            pass
    os._exit(code)


class App:
    def __init__(self, args):
        self.args = args
        self.home = state.app_home()
        self.timing = Timing(args.timing or os.environ.get("AIB_DESKTOP_TIMING"))
        self.settings: dict = {}
        self.brand: Path | None = None
        self.window = None
        self._closed = False
        self._child_windows: dict[str, object] = {}
        self._child_lock = threading.Lock()
        self.place: dict = {}
        self.bg = "#FFFFFF"
        self.icon: str | None = None
        self.server: Server | None = None

    def _init_runtime(self) -> None:
        """Load settings, icon, theme, and server only AFTER the single-instance lock succeeds (fast second-click focus)."""
        self.settings = state.load_settings(self.home)
        self.bg = "#0B0B0C" if dark_mode() else "#FFFFFF"
        self.icon = window_icon(self.home)
        cloud_url = (
            getattr(self.args, "cloud_url", None)
            or os.environ.get("AIB_CLOUD_URL")
            or self.settings.get("cloud_url")
            or ""
        ).strip()
        if cloud_url:
            self.server = RemoteServer(cloud_url, self.timing)
            return
        port = state.choose_port(self.args.port or self.settings.get("port"))
        self.server = (Server(port, self.timing) if os.environ.get("AIB_DESKTOP_INPROCESS")
                       else ProcServer(port, self.timing, log_dir=self.home))
        self.server.on_switch = self.remember_brand

    def remember_brand(self, root: Path) -> None:
        """The brand menu switched brands: save it now (a crash or a forced close would otherwise reopen the old one)."""
        if self.settings.get("brand") != str(root):
            self.settings["brand"] = str(root)
            state.save_settings(self.home, self.settings)

    # ---- brand and server
    def open_brand(self, folder: Path | None) -> None:
        """Start (or restart) the server for a brand and move the window to it when it answers."""
        if folder is None:
            return
        self.brand = Path(folder).resolve()
        if self.server.httpd is not None or getattr(self.server, "proc", None) is not None:   # up, or still starting
            self.server.stop()
            self.server.httpd = None
        if self.window is not None:
            self.window.load_html(loading_page(state.brand_label(self.brand)))
            self.window.set_title(state.title(self.brand))
        self.server.start(self.brand)
        threading.Thread(target=self._go, name="desktop-go", daemon=True).start()

    def _go(self) -> None:
        self.server.ready.wait(120)
        if self.window is None:
            return
        if self.server.error or self.server.httpd is None:
            self.window.load_html(error_page(self.server.error or "The console did not answer."))
            return
        self.window.load_url(self.server.url + START_PATH)

    # ---- window events
    def on_loaded(self) -> None:
        w = self.window
        try:
            url = w.get_current_url() or ""
        except Exception:
            url = ""
        if not state.is_own(url, self.server.url):
            return
        self.timing.mark("console_loaded")
        w.run_js(LINKS_JS)
        if self.timing.path is not None:
            w.run_js(TIMING_JS)
        root = self.server.brand_root()
        if root is not None and root != self.brand:   # the console's brand menu switched brands
            self.brand = root
        w.set_title(state.title(self.brand))
        if sys.platform == "win32" and not self.settings.get("shortcut_offered") and not getattr(self, "_offered", False):
            self._offered = True
            w.run_js(SHORTCUT_JS)

    def on_moved(self, x, y) -> None:
        if not self.place.get("maximized"):
            self.place.update(x=int(x), y=int(y))

    def on_resized(self, width, height) -> None:
        if not self.place.get("maximized"):
            self.place.update(width=int(width), height=int(height))

    def _focus_child_window(self, w) -> None:
        """Bring an existing secondary window (e.g. Guide) back to the foreground."""
        if w is None:
            return
        try:
            w.restore()
            w.show()
            w.on_top = True
            w.on_top = False
        except Exception:
            pass
        if sys.platform == "win32":
            try:
                import ctypes
                u32 = ctypes.windll.user32
                hwnd = 0
                native_handle = getattr(getattr(w, "gui", None), "Handle", None)
                if native_handle is not None:
                    try:
                        hwnd = int(native_handle.ToInt64())
                    except Exception:
                        hwnd = int(native_handle)
                if not hwnd and getattr(w, "title", None):
                    hwnd = int(u32.FindWindowW(None, str(w.title)) or 0)
                if hwnd:
                    if u32.IsIconic(hwnd):
                        u32.ShowWindow(hwnd, 9)   # SW_RESTORE
                    u32.SetForegroundWindow(hwnd)
            except Exception:
                pass

    def focus(self) -> bool:
        w = self.window
        if w is None or self._closed:
            return False
        handles = _win32_window_handles(os.getpid())
        if sys.platform == "win32" and not handles:
            return False
        try:
            w.restore()
            w.show()
            w.on_top = True
            w.on_top = False
            if sys.platform == "win32":
                import ctypes
                u32 = ctypes.windll.user32
                for hwnd in handles:
                    if u32.IsIconic(hwnd):
                        u32.ShowWindow(hwnd, 9)   # SW_RESTORE
                    u32.SetForegroundWindow(hwnd)
            try:
                w.run_js("window.dispatchEvent(new Event('aib:window-focus'))")
            except Exception:
                pass
            return True
        except Exception:
            traceback.print_exc()
            return False

    def quit(self) -> None:
        w = self.window
        if w is not None:
            w.events.shown.wait(20)   # a close asked for while the window is still being made waits for it
            w.destroy()

    # ---- run
    def run(self) -> int:
        inst = state.Instance(self.home)
        if not inst.acquire():   # another copy runs: bring it forward; recover automatically if it's a windowless zombie
            for _ in range(15):
                if state.Instance.send(self.home, "focus"):
                    return 0
                time.sleep(0.1)
            old = state.Instance.read(self.home)
            old_pid = int(old.get("pid") or 0)
            if old_pid and sys.platform == "win32" and not _win32_window_handles(old_pid):
                _terminate_pid(old_pid)
                for _ in range(20):
                    time.sleep(0.1)
                    if inst.acquire():
                        break
                else:
                    print(f"{APP_NAME} is already running.")
                    return 0
            else:
                print(f"{APP_NAME} is already running.")
                return 0
        try:
            return self._run(inst)
        finally:
            inst.release()

    def _run(self, inst: state.Instance) -> int:
        from core.desktop import splash
        self._init_runtime()
        assert self.server is not None
        if isinstance(self.server, ProcServer):
            self.server.on_ready = lambda p: inst.update(console_port=p)

            def _on_server_crash(msg: str) -> None:
                if not self._closed and self.window is not None:
                    self.window.load_html(error_page(msg))

            self.server.on_crash = _on_server_crash
        if isinstance(self.server, RemoteServer):
            self.brand = None
            why = "cloud"
        else:
            brand, why = state.choose_brand(self.args.brand_folder, self.settings, state.repo_root())
            self.brand = brand.resolve() if brand is not None else None
        place = state.window_place(self.settings.get("window"), splash.screens())
        self.place = dict(place)
        # 0. the server's own process first: its slow imports run on another core while both windows open
        is_remote = isinstance(self.server, RemoteServer)
        own_process = isinstance(self.server, ProcServer)
        if own_process and self.brand is not None:
            self.server.start(self.brand)
        elif is_remote:
            self.server.start(None)
        # 1. a plain window at once (the real one needs .NET and WebView2: about half a second)
        label = "Cloud Console" if is_remote else state.brand_label(self.brand)
        sp = splash.Splash(state.title(self.brand), f"Opening {label}" if (self.brand or is_remote) else "Opening",
                           place, bg=self.bg, fg="#A1A1AA" if self.bg != "#FFFFFF" else "#6B6B70",
                           icon=self.icon).open()
        self.timing.mark("splash_shown")
        # 2. the in-thread server (AIB_DESKTOP_INPROCESS): its slow imports overlap with the real window loading
        if not own_process and not is_remote and self.brand is not None:
            self.server.start(self.brand)
        import webview
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        html = loading_page(label) if (self.brand or is_remote) else first_run_page()
        self.window = w = webview.create_window(
            state.title(self.brand), html=html, js_api=Api(self), width=place["width"], height=place["height"],
            x=place["x"], y=place["y"], min_size=state.MIN_SIZE, maximized=place["maximized"], background_color=self.bg,
            text_select=True, zoomable=True)
        def shown():
            self.timing.mark("window_shown")
            sp.close()

        def on_closed():
            """WinForms / WebView2 can hang after FormClosed; save state and arm a fallback watchdog that gives
            server.stop() (5s max) time to finish cleanly before hard-exiting."""
            self._closed = True
            self.window = None
            with self._child_lock:
                children = list(self._child_windows.values())
                self._child_windows.clear()
            for cw in children:
                try:
                    cw.destroy()
                except Exception:
                    pass
            try:
                root = self.server.brand_root() or self.brand
                self.settings.update(window=self.place, port=self.server.port)
                if root is not None:
                    self.settings["brand"] = str(root)
                state.save_settings(self.home, self.settings)
            except Exception:
                pass

            def _watchdog():
                time.sleep(6.5)
                try:
                    self.server.stop()
                except Exception:
                    pass
                inst.release()
                _force_exit(0)

            threading.Thread(target=_watchdog, name="desktop-close-watchdog", daemon=True).start()

        w.events.shown += shown
        w.events.closed += on_closed
        w.events.loaded += self.on_loaded
        w.events.moved += self.on_moved
        w.events.resized += self.on_resized
        w.events.maximized += lambda: self.place.update(maximized=True)
        w.events.restored += lambda: self.place.update(maximized=False)
        inst.listen(self.focus, self.quit, console_port=self.server.port, brand=str(self.brand or ""), why=why)

        def _enable_local_mic_permission():
            """Auto-allow microphone in Edge WebView2 for local loopback origins so voice input works seamlessly."""
            if sys.platform != "win32":
                return
            try:
                from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind, CoreWebView2PermissionState
                gui_win = getattr(w, "gui", None)
                browser = getattr(gui_win, "browser", None) if gui_win else None
                wv = getattr(browser, "webview", None) if browser else None
                core_wv = getattr(wv, "CoreWebView2", None) if wv else None
                if core_wv is None or getattr(self, "_mic_hooked", False):
                    return

                def _on_perm(_sender, args):
                    try:
                        uri = str(getattr(args, "Uri", "") or "").lower()
                        kind = getattr(args, "PermissionKind", None)
                        if kind == CoreWebView2PermissionKind.Microphone and (
                            uri.startswith("http://127.0.0.1") or uri.startswith("http://localhost") or uri.startswith("https://")
                        ):
                            args.State = CoreWebView2PermissionState.Allow
                    except Exception:
                        pass

                core_wv.PermissionRequested += _on_perm
                self._mic_hooked = True
            except Exception:
                pass

        def started():
            _enable_local_mic_permission()
            if self.brand is not None or is_remote:
                threading.Thread(target=self._go, name="desktop-go", daemon=True).start()
            inst.update(console_port=self.server.port)

        w.events.loaded += _enable_local_mic_permission

        self.home.mkdir(parents=True, exist_ok=True)
        webview.start(started, gui="edgechromium" if sys.platform == "win32" else None, debug=bool(self.args.debug),
                      private_mode=False, storage_path=str(self.home / "webview"), icon=self.icon)
        # the window is closed: stop the server, remember the brand, the port and the window's place
        self.window = None
        try:   # a safety net: if anything below hangs, name the threads in the log and end the process anyway
            import faulthandler
            faulthandler.dump_traceback_later(15, exit=True, file=sys.stderr)
        except Exception:
            pass
        root = self.server.brand_root() or self.brand
        self.server.stop()
        self.timing.mark("closed")
        self.settings.update(window=self.place, port=self.server.port)
        if root is not None:
            self.settings["brand"] = str(root)
        state.save_settings(self.home, self.settings)
        return 0


def _log_to_file(home: Path) -> None:
    """A windowed exe has no console: print() and tracebacks go to rotating desktop.log in the app's folder."""
    if sys.stdout is None or sys.stderr is None:
        f = _open_rotating_log(home / "desktop.log")
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f


def bundle_cache_dir(ui: Path) -> Path:
    """The console's built page bundles, kept between starts (core/console/bundle.py Bundles._load): one folder per
    copy of the app's ui/ folder, so a source checkout and an installed exe never read each other's build."""
    import hashlib
    base = Path(os.environ.get("AIB_BUNDLE_CACHE") or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "AIBlocks" / "bundle-cache")
    return base / hashlib.sha1(str(Path(ui).resolve()).lower().encode("utf-8")).hexdigest()[:12]


def window_icon(home: Path) -> str | None:
    """Windows: the window library takes the window's icon from sys.executable, which is pythonw from source and, in the
    built exe, the pack's python (entry.py points sys.executable there for child jobs). Both would show Python's icon
    on the window and the taskbar, so hand it the app's own .ico. From source the process also gets its own taskbar
    id so it groups apart from Python; the built exe keeps the default id so it stays under its pinned shortcut."""
    if sys.platform != "win32":
        return None
    try:
        if not getattr(sys, "frozen", False):
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AIBlocks.D2CTown.Dev" if TOWN else "AIBlocks.D2COS.Dev")
        from core.desktop.icon import cached_ico
        shared = Path(os.environ.get("LOCALAPPDATA") or home) / "AIBlocks" / "icon-cache"   # one per user, any app folder
        try:
            shared.mkdir(parents=True, exist_ok=True)
        except OSError:
            shared = home
        return str(cached_ico(shared))   # drawn once per icon design, not on every start (it took 1.6 s)
    except Exception:
        traceback.print_exc()
        return None


def quiet_children() -> bool:
    """Windows: a window app has no console, so each console program it starts would open a console window of its
    own. core/__init__.py already applies this to every process that imports core (core/quiet.py); kept for callers."""
    from core.quiet import quiet_children as q
    return q()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.desktop", description=f"{APP_NAME}: the console in its own window")
    ap.add_argument("brand_folder", nargs="?", help="a brand folder or brand id; leave out for the last one used")
    ap.add_argument("--port", type=int, help="the local port (default: the last one, else any free one)")
    ap.add_argument("--cloud-url", help="optional 24/7 cloud console URL (e.g. https://os.example.com); skips local server")
    ap.add_argument("--debug", action="store_true", help="the window engine's developer tools")
    ap.add_argument("--timing", help="write timings (ms after start) to this JSON file")
    ap.add_argument("--add-shortcut", action="store_true", help="add the app to the Start menu (Windows) and exit")
    ap.add_argument("--town", action="store_true", help="AI Blocks D2C Town, the default: the town look (read when core.desktop loads)")
    ap.add_argument("--os", action="store_true", help="AI Blocks D2C OS: the black and white look (read when core.desktop loads)")
    a = ap.parse_args(argv)
    home = state.app_home()
    _log_to_file(home)
    quiet_children()
    if a.add_shortcut:
        from core.desktop import shortcut
        r = shortcut.add(state.repo_root(), home)
        s = state.load_settings(home)
        s["shortcut_offered"] = True
        state.save_settings(home, s)
        print(r.get("path") or r.get("error"))
        return 0 if r.get("ok") else 1
    code = App(a).run()
    # The window and server are closed and the settings saved. Leave now: daemon threads must not hang shutdown.
    _force_exit(code)
