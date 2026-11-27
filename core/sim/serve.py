"""The scenario picker on this computer: http://127.0.0.1:8766. Python does every calculation; the page only
shows the result. Binds to 127.0.0.1, so nothing is reachable from outside this computer."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from core.sim.run import Sim, learn_now, write

PAGE = Path(__file__).with_name("page.html")
STATIC = Path(__file__).with_name("static")
TYPES = {".woff2": "font/woff2", ".svg": "image/svg+xml", ".txt": "text/plain"}


def serve(root: Path, port: int = 8766) -> None:
    sim = Sim(root)
    lock = threading.Lock()

    class H(BaseHTTPRequestHandler):
        def _send(self, code: int, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            if self.path in ("/", "/index.html"):
                return self._send(200, PAGE.read_bytes(), "text/html")
            if self.path.startswith("/static/"):
                f = STATIC / Path(self.path[8:]).name          # file name only: no way out of the folder
                if f.is_file() and f.suffix in TYPES:
                    return self._send(200, f.read_bytes(), TYPES[f.suffix])
                return self._send(404, {"error": "not found"})
            if self.path == "/api/info":
                return self._send(200, sim.info())
            if self.path.startswith("/api/agent/now"):
                from core.sim import agent  # noqa: PLC0415
                with lock:
                    return self._send(200, agent.now(sim, cache="fresh=1" not in self.path))
            if self.path == "/api/learned":
                p = sim.root / "outputs" / "sim" / "learned_rules.json"
                return self._send(200, json.loads(p.read_text(encoding="utf-8")) if p.exists() else {})
            return self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            q = json.loads(self.rfile.read(n) or b"{}")
            try:
                with lock:
                    if self.path == "/api/run":
                        r = sim.run(q["test_from"], q.get("test_to") or None, q.get("money"), q.get("efficiency"),
                                    q.get("scenarios"), q.get("policy_rules"))
                        write(sim.root, r)
                        return self._send(200, r)
                    if self.path == "/api/agent/whatif":
                        from core.sim import agent  # noqa: PLC0415
                        return self._send(200, agent.whatif(sim, q["rule"], q.get("knobs") or {}, q["test_from"],
                                                            q.get("test_to"), q.get("money")))
                    if self.path == "/api/learn":
                        return self._send(200, learn_now(sim, int(q.get("months", 12))))
            except (ValueError, KeyError, TypeError) as e:
                return self._send(400, {"error": str(e)})
            return self._send(404, {"error": "not found"})

        def log_message(self, *a):
            pass

    print(f"Simulator for {sim.root.name}: http://127.0.0.1:{port}  (Ctrl+C to stop)")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
