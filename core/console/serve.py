"""The owner's console on this computer: http://127.0.0.1:8767 (binds to 127.0.0.1 only).

    python -m core.console clients/brand-01 [--port 8767]

Static UI in core/console/ui/ (index.html, app.css, lib.js, screens/*.js, fonts in core/sim/static/). Every number
comes from core/console/api.py, the simulator (core/sim) and the budget curves (core/sim/curves.py). Nothing here
talks to Meta or sends a message: approvals land in the decision ledger and dry run stays on.

API (JSON):
  GET  /api/brands   POST /api/brands/switch {brand}   (an agency's brands; switching changes the active brand)
  GET  /api/setup    (the setup checklist: each step done or not, and the next command)
  GET  /api/brand    GET /api/impact  (money levers in rupees a month, the agent's record, decisions)
  GET  /api/today?from=&to=
  GET  /api/profit?from=&to=&days=all|sale|nonsale
  GET  /api/costs?q=            POST /api/costs/sku {sku, unit_cost, from?, why?}   POST /api/costs/assumption {key, value, from?, why?}
  GET  /api/actions             POST /api/actions/decide {ticket_id, decision: approved|rejected, why}
  GET  /api/settings            POST /api/settings/control_mode {mode, why}   POST /api/settings/autonomy {action, mode, why}
                                POST /api/settings/channel {channel, email_to?}   POST /api/settings/enhancement {name, on}
  GET  /api/sim/info  GET /api/sim/now[?fresh=1]   POST /api/sim/run {test_from, test_to?, money?, efficiency?, scenarios?, write?}
  POST /api/sim/whatif {rule, knobs, test_from, test_to?, money?}
  GET  /api/goals   GET /api/goals/report?format=html|md (download)   POST /api/goals/test {goal, test_from?, test_to?}
                                POST /api/goals/set {goal, why}
  GET  /api/learn   GET /api/versions/scorecard?version=   POST /api/learn/draft {ticket_id, accept, why}
                    POST /api/versions/stage|replay|promote|rollback {version?, why?, last_n?, force?}   POST /api/golden/run
  GET  /api/agent    (always-on loop, conversation, memory, what it learned)   POST /api/agent/say|run|timer|cancel|memory|send|setup
  GET  /api/lessons   (kill or scale, budget steps, audiences, creative elements)   POST /api/lessons/refresh
  GET  /api/grade[?run=]  (blind sheet: answers A and B)   POST /api/grade {run, qid, A: {G1..G6}, B: {G1..G6}, note?}
  GET  /api/bench   POST /api/bench/run {preset | outcome, drivers, level, months?}
                    POST /api/bench/track {same + track: [driver], on?}   POST /api/bench/rule {same + driver, text}
  GET  /api/curves?from=&to=    POST /api/curves/plan {budget_change, from?, to?, keep?: [campaign_id], pause?: [campaign_id]}
"""

from __future__ import annotations

import json
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from core.console import api
from core.pack import setup

UI = Path(__file__).with_name("ui")
FONTS = Path(__file__).resolve().parents[1] / "sim" / "static"
TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml",
         ".woff2": "font/woff2", ".txt": "text/plain", ".json": "application/json"}


def serve(root: Path, port: int = 8767, owner: str = "owner") -> None:
    lock = threading.Lock()
    state: dict = {"root": Path(root).resolve()}

    def R() -> Path:  # the brand folder being shown; an agency switches it from the top bar
        return state["root"]

    def sim():
        if "sim" not in state:
            from core.sim.run import Sim  # noqa: PLC0415
            state["sim"] = Sim(R())
        return state["sim"]

    def switch(brand: str) -> dict:
        from core.pack.agency import Agency  # noqa: PLC0415
        ag = Agency(R().parents[1])
        ag.switch(brand)                     # refuses an unknown brand or a missing folder
        with lock:
            state["root"] = (R().parent / brand).resolve()
            state.pop("sim", None)
        return setup.brands(R())

    class H(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _download(self, data: bytes, ctype: str, fname: str):
            self.send_response(200)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _static(self, path: str):
            rel = path.lstrip("/") or "index.html"
            base = FONTS if rel.startswith("static/") else UI
            rel = rel[7:] if rel.startswith("static/") else rel
            f = (base / rel).resolve()
            if base.resolve() not in f.parents or not f.is_file() or f.suffix not in TYPES:   # no way out of the folder
                return self._send(404, {"error": "not found"})
            return self._send(200, f.read_bytes(), TYPES[f.suffix])

        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            q = {k: v[-1] for k, v in parse_qs(u.query).items()}
            try:
                if not u.path.startswith("/api/"):
                    return self._static(u.path)
                p = u.path[5:]
                if p == "brand":
                    return self._send(200, api.brand(R()))
                if p == "brands":
                    return self._send(200, setup.brands(R()))
                if p == "setup":
                    return self._send(200, setup.checklist(R()))
                if p == "today":
                    return self._send(200, api.today(R(), q.get("from"), q.get("to")))
                if p == "profit":
                    return self._send(200, api.profit(R(), q.get("from"), q.get("to"), q.get("days", "all")))
                if p == "costs":
                    return self._send(200, api.costs(R(), q.get("q", "")))
                if p == "actions":
                    return self._send(200, api.actions(R()))
                if p == "settings":
                    return self._send(200, api.settings(R()))
                if p == "impact":
                    with lock:
                        return self._send(200, api.impact(R(), sim()))
                if p == "goals":
                    with lock:
                        return self._send(200, api.goals_info(R(), sim()))
                if p == "bench":
                    return self._send(200, api.bench_info(R()))
                if p == "learn":
                    return self._send(200, api.learn_info(R()))
                if p == "agent":
                    from core.console import agent  # noqa: PLC0415
                    return self._send(200, agent.info(R()))
                if p == "lessons":
                    from core.console import lessons  # noqa: PLC0415
                    with lock:
                        return self._send(200, lessons.lessons(R()))
                if p == "grade":
                    return self._send(200, api.grade_sheet(R(), q.get("run")))
                if p == "versions/scorecard":
                    body, ctype, fname = api.versions_scorecard(R(), q.get("version", ""))
                    return self._download(body, ctype, fname)
                if p == "goals/report":
                    body, ctype, fname = api.goals_report(R(), q.get("format", "html"))
                    return self._download(body, ctype, fname)
                if p == "sim/info":
                    return self._send(200, sim().info())
                if p == "sim/now":
                    from core.sim import agent  # noqa: PLC0415
                    with lock:
                        return self._send(200, agent.now(sim(), cache=q.get("fresh") != "1"))
                if p == "curves":
                    from core.sim import curves  # noqa: PLC0415
                    with lock:
                        return self._send(200, curves.curves(sim(), q.get("from"), q.get("to")))
                if p in ("signals", "knowledge", "compliance", "log"):   # tracking, Meta facts, ad checks, the agent's log
                    from core.console import signals  # noqa: PLC0415
                    return self._send(200, getattr(signals, p)(R(), **q))
                return self._send(404, {"error": "not found"})
            except (ValueError, KeyError) as e:
                return self._send(400, {"error": str(e)})
            except BaseException as e:  # noqa: BLE001  (SystemExit from a script must not drop the connection)
                if not (R() / "warehouse.duckdb").exists():   # a new brand: data screens wait for the first sync
                    return self._send(409, {"error": f"No data yet. Run the first sync: python -m core.pack sync {R().name}", "no_data": True})
                if isinstance(e, KeyboardInterrupt):
                    raise
                traceback.print_exc()
                return self._send(500, {"error": f"{type(e).__name__}: {e}"})

        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            try:
                b = json.loads(self.rfile.read(n) or b"{}")
                p = urlparse(self.path).path[5:]
                by = owner
                if p == "brands/switch":
                    return self._send(200, switch(b["brand"]))
                if p == "costs/sku":
                    return self._send(200, api.edit_sku_cost(R(), b["sku"], float(b["unit_cost"]), by, b.get("from"), b.get("why", "")))
                if p == "costs/assumption":
                    return self._send(200, api.edit_assumption(R(), b["key"], float(b["value"]), by, b.get("from"), b.get("why", "")))
                if p == "actions/decide":
                    r = api.decide(R(), b["ticket_id"], b["decision"], by, b.get("why", ""))
                    return self._send(r.get("status", 200), r)
                if p == "settings/control_mode":
                    return self._send(200, api.set_control_mode(R(), b["mode"], by, b.get("why", "")))
                if p == "settings/autonomy":
                    return self._send(200, api.set_autonomy(R(), b["action"], b["mode"], by, b.get("why", "")))
                if p == "settings/channel":
                    return self._send(200, api.set_channel(R(), b["channel"], b.get("email_to"), by))
                if p == "grade":
                    return self._send(200, api.grade_save(R(), b, by))
                if p == "learn/draft":
                    return self._send(200, api.learn_draft(R(), b, by))
                if p.startswith("versions/"):
                    return self._send(200, api.versions_action(R(), p.split("/", 1)[1], b, by))
                if p.startswith("agent/"):
                    from core.console import agent  # noqa: PLC0415
                    act = p.split("/", 1)[1]
                    if act == "say":
                        return self._send(200, agent.say(R(), b.get("text", ""), b.get("kind", "question")))
                    if act == "run":
                        return self._send(200, agent.run_now(R()))
                    if act == "timer":
                        return self._send(200, agent.add_timer(R(), b))
                    if act == "cancel":
                        return self._send(200, agent.cancel(R(), b.get("ref", "")))
                    if act == "memory":
                        return self._send(200, agent.save_instructions(R(), b.get("instructions", ""), by))
                    if act == "send":
                        return self._send(200, agent.set_send(R(), bool(b.get("on")), by))
                    if act == "setup":
                        return self._send(200, agent.setup(R()))
                if p == "lessons/refresh":
                    from core.console import lessons  # noqa: PLC0415
                    with lock:
                        return self._send(200, lessons.refresh(R()))
                if p == "golden/run":
                    with lock:
                        return self._send(200, api.golden_run(R()))
                if p == "settings/enhancement":
                    return self._send(200, api.set_enhancement(R(), b["name"], bool(b["on"]), by))
                with lock:
                    if p == "sim/run":
                        from core.sim.run import write  # noqa: PLC0415
                        r = sim().run(b["test_from"], b.get("test_to") or None, b.get("money"), b.get("efficiency"),
                                      b.get("scenarios"), b.get("policy_rules"))
                        if b.get("write", True):     # false: a quick read (the Simulator header) that must not replace the owner's last replay
                            write(R(), r)
                        return self._send(200, r)
                    if p == "sim/whatif":
                        from core.sim import agent  # noqa: PLC0415
                        return self._send(200, agent.whatif(sim(), b["rule"], b.get("knobs") or {}, b["test_from"],
                                                            b.get("test_to"), b.get("money")))
                    if p == "bench/run":
                        return self._send(200, api.bench_run(R(), b))
                    if p == "bench/track":
                        return self._send(200, api.bench_track(R(), b, by))
                    if p == "bench/rule":
                        return self._send(200, api.bench_rule(R(), b, by))
                    if p == "goals/test":
                        return self._send(200, api.goals_test(R(), sim(), b))
                    if p == "goals/set":
                        return self._send(200, api.goals_set(R(), sim(), b, by))
                    if p == "curves/plan":
                        from core.sim import curves  # noqa: PLC0415
                        return self._send(200, curves.plan(sim(), float(b.get("budget_change", 0)), b.get("from"), b.get("to"),
                                                           keep=b.get("keep"), pause=b.get("pause")))
                return self._send(404, {"error": "not found"})
            except (ValueError, KeyError, TypeError) as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                return self._send(500, {"error": f"{type(e).__name__}: {e}"})

        def log_message(self, *a):
            pass

    print(f"Console for {R().name}: http://127.0.0.1:{port}  (Ctrl+C to stop)")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


def main(argv=None) -> int:
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(prog="python -m core.console")
    ap.add_argument("brand_folder", nargs="?", help="clients/<brand>; leave out to open the active brand")
    ap.add_argument("--port", type=int, default=8767)
    a = ap.parse_args(argv)
    folder = a.brand_folder
    if not folder:
        from core.pack.agency import Agency  # noqa: PLC0415
        ag = Agency()
        b = ag.active() or (ag.ids() or [None])[0]
        if not b:
            print("no brand yet: run  python -m core.pack setup")
            return 1
        folder = str(ag.clients / b)
    serve(Path(folder), a.port)
    return 0
