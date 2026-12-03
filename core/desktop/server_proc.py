"""The console server in its own process, for the desktop app (core/desktop/app.py ProcServer).

    python -m core.desktop.server_proc <brand_folder> [--port N]

Why its own process: the window engine (WebView2 through .NET) and the console server shared one Python, so the
server's threads waited on the window's. A cold first screen took about 1.5 s inside the app against 0.75 s for the
same server alone. Its own process also starts the server's slow imports (pandas, duckdb) on another core at once.

Talking to the app: one JSON line per event on stdout, each with "t" (epoch seconds):
    {"event": "imported"}               the server's imports are done
    {"event": "ready", "port": N}       it answers on 127.0.0.1:N (another free port if N was taken)
    {"event": "brand", "root": "..."}   the console's brand menu switched brands
    {"event": "error", "error": "..."}  it could not start
    {"event": "stopped"}                it has let go of the port
Everything the server prints goes to stderr (the app sends it to server.log). It stops when stdin says "quit" or
closes, so a server never outlives its app, even when the app is killed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.desktop.server_proc", description=__doc__.split("\n")[0])
    ap.add_argument("brand_folder")
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args(argv)
    chan = sys.stdout
    sys.stdout = sys.stderr   # the server's own prints must not mix with the messages
    lock = threading.Lock()

    def say(**m) -> None:
        with lock:
            try:
                chan.write(json.dumps({**m, "t": time.time()}) + "\n")
                chan.flush()
            except (OSError, ValueError):   # the app has gone
                pass

    from core.desktop.app import Server, quiet_children  # noqa: PLC0415  (light: no window engine, no pandas)
    from core.desktop import state  # noqa: PLC0415
    quiet_children()
    brand = Path(a.brand_folder).resolve()
    try:
        pre: dict = {}
        tb = threading.Thread(target=Server._bundle, args=(pre,), name="console-bundles", daemon=True)  # noqa: SLF001
        tb.start()
        from core.console.serve import make_server  # noqa: PLC0415  (pandas, duckdb: the slow imports)
        say(event="imported")
        tb.join(15)
        try:
            httpd = make_server(brand, a.port or state.choose_port(None), host="127.0.0.1", bundles=pre.get("bundles"))
        except OSError:   # the port was taken between the app's check and the bind: any free one
            httpd = make_server(brand, state.choose_port(None), host="127.0.0.1", bundles=pre.get("bundles"))
        httpd.on_brand_switch(lambda root: say(event="brand", root=str(root)))
    except BaseException as e:  # noqa: BLE001
        traceback.print_exc()
        say(event="error", error=f"{type(e).__name__}: {e}")
        sys.stderr.flush()
        os._exit(1)

    def watch_stdin() -> None:
        try:
            for line in sys.stdin:
                if line.strip() == "quit":
                    break
        except (OSError, ValueError):
            pass
        httpd.handle_error = lambda *x: None   # the window is gone: broken connections are expected now
        httpd.shutdown()

    threading.Thread(target=watch_stdin, name="app-pipe", daemon=True).start()
    say(event="ready", port=httpd.server_address[1])
    httpd.serve_forever(poll_interval=0.25)
    for t in threading.enumerate():   # answers already being written get a second to finish
        if t.daemon and "process_request" in t.name:
            t.join(1.0)
    httpd.server_close()
    say(event="stopped")
    for f in (sys.stdout, sys.stderr):
        try:
            f.flush()
        except Exception:  # noqa: BLE001
            pass
    os._exit(0)   # daemon threads (a job's reader, the founder prewarm) must not hold the process open


if __name__ == "__main__":
    raise SystemExit(main())
