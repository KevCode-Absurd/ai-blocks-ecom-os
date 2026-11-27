"""python -m core.alwayson <command> <brand> ...  (see core/alwayson/__init__.py)."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

from core.alwayson import memory, outbox, store, timers, worker
from core.engine.workspace import AGENT_DIR

REPO = Path(__file__).resolve().parents[2]
OUTSIDE_KINDS = {"question", "note"}          # what the inbox endpoint and `say` may add; jobs come from timers only


def _root(b: str) -> Path:
    p = Path(b)
    return (p if p.exists() else REPO / "clients" / b).resolve()


def _tz(root: Path) -> str | None:
    from core.engine.tuning import Tuning  # noqa: PLC0415
    return Tuning(root).get("alwayson.timezone", "") or None


# ------------------------------------------------------------------ one worker per brand
class Lock:
    """An OS file lock on clients/<brand>/alwayson.lock: a second serve or tick on the same brand stops at once."""

    def __init__(self, root: Path):
        self.f = open(Path(root) / "alwayson.lock", "a+")  # noqa: SIM115

    def acquire(self) -> bool:
        try:
            if os.name == "nt":
                import msvcrt  # noqa: PLC0415
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl  # noqa: PLC0415
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False


# ------------------------------------------------------------------ the pass
def init(root: Path) -> dict:
    f = AGENT_DIR / "always_on.yaml"
    if not f.exists():
        raise SystemExit(f"the pack this brand is pinned to ({AGENT_DIR.name}) has no always-on layer yet; "
                         "stage and promote a pack version that has it (python -m core.pack stage | replay-eval | promote)")
    spec = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    memory.folder(root)
    con = store.connect(root)
    from core.act import notify  # noqa: PLC0415
    channel = notify.load_config(root).get("channel")
    made = []
    for t in spec.get("timers", []):
        if t.get("only_if_channel") and t["only_if_channel"] != channel:
            continue
        timers.add(con, t["kind"], name=t["name"], note=t.get("note", ""), repeat=t["repeat"], at_time=t.get("at"),
                   tz=_tz(root))
        made.append(t["name"])
    return {"memory": str(Path(root) / "memory"), "timers": made}


def tick(root: Path, con=None, k: dict | None = None, wait: bool = False, max_runs: int = 50) -> dict:
    con = con or store.connect(root)
    k = k or worker.knobs(root)
    fired = timers.fire_due(con)
    runs = []
    while len(runs) < max_runs and (r := worker.run_one(con, root, k, wait=wait)):
        runs.append(r)
    sent = outbox.dispatch(con, root, send=k["send"])
    out = {"at": store.iso(store.now()), "timers_fired": len(fired), "runs": runs, "outbox": sent}
    d = Path(root) / "outputs" / "alwayson"
    d.mkdir(parents=True, exist_ok=True)
    (d / "last_tick.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


def status(root: Path) -> dict:
    con = store.connect(root)
    c = lambda sql: [dict(r) for r in con.execute(sql).fetchall()]  # noqa: E731
    nxt = timers.earliest(con)
    return {"events": c("SELECT status, COUNT(*) n FROM events GROUP BY status"),
            "outbox": c("SELECT status, COUNT(*) n FROM outbox GROUP BY status"),
            "next_timer": store.iso(nxt) if nxt else None,
            "timers": c("SELECT id, name, kind, repeat, at_time, due_at, status FROM timers ORDER BY due_at"),
            "last_runs": c("SELECT id, kind, status, started_at, ai, substr(summary,1,120) summary FROM runs ORDER BY id DESC LIMIT 8"),
            "ai_runs_today": store.ai_runs_today(con)}


def waiting(root: Path) -> list[dict]:
    con = store.connect(root)
    w = [{"id": f"t{r['id']}", "what": f"timer {r['name'] or r['kind']} ({r['repeat'] or 'once'})", "when": r["due_at"]}
         for r in con.execute("SELECT * FROM timers WHERE status='pending' ORDER BY due_at")]
    w += [{"id": f"e{r['id']}", "what": f"{r['kind']} deferred", "when": r["not_before"]}
          for r in con.execute("SELECT * FROM events WHERE status='pending' AND not_before IS NOT NULL")]
    w += [{"id": f"m{r['id']}", "what": f"message {r['status']}: {r['text'][:60]}", "when": r["next_at"]}
          for r in con.execute("SELECT * FROM outbox WHERE status IN ('pending','failed','dead')")]
    return w


def cancel(root: Path, ref: str) -> bool:
    con = store.connect(root)
    m = re.fullmatch(r"([tem])(\d+)", ref)
    if not m:
        return False
    table, col = {"t": ("timers", "status"), "e": ("events", "status"), "m": ("outbox", "status")}[m.group(1)]
    return con.execute(f"UPDATE {table} SET {col}='cancelled' WHERE id=?", (int(m.group(2)),)).rowcount == 1  # noqa: S608


# ------------------------------------------------------------------ serve
def serve(root: Path, port: int) -> None:
    from core.act import refresh  # noqa: PLC0415
    lock = Lock(root)
    if not lock.acquire():
        raise SystemExit(f"another always-on worker already runs for {root.name}")
    con = store.connect(root)
    print(f"recovered {store.recover(con)} claimed event(s)")
    token = refresh.env(root).get("ALWAYSON_TOKEN", "")
    wake = threading.Event()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def do_POST(self):  # noqa: N802
            if self.path != "/events" or not token or self.headers.get("Authorization") != f"Bearer {token}":
                self.send_response(404 if not token else 401)
                self.end_headers()
                return
            try:
                b = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 64_000)) or b"{}")
                kind = b.get("kind", "question")
                if kind not in OUTSIDE_KINDS or not str(b.get("text", "")).strip():
                    raise ValueError("kind must be question or note, with text")
                c = store.connect(root)
                eid = store.add_event(c, str(b.get("source", "http"))[:40], str(b.get("id") or time.time_ns()), kind,
                                      {"text": str(b["text"])[:8000]}, str(b.get("session", "owner"))[:80])
                c.close()
                wake.set()
                self.send_response(202)
                self.end_headers()
                self.wfile.write(json.dumps({"event": eid, "duplicate": eid is None}).encode())
            except Exception as e:  # noqa: BLE001
                self.send_response(400)
                self.end_headers()
                self.wfile.write(str(e)[:200].encode())

    if token:
        srv = ThreadingHTTPServer(("127.0.0.1", port), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        print(f"inbox on 127.0.0.1:{port}/events (put https in front to reach it from outside)")
    else:
        print("no ALWAYSON_TOKEN in the brand's .env: the inbox endpoint is off (timers and `say` still work)")
    k = worker.knobs(root)
    while True:
        r = tick(root, con, k, wait=True)
        if r["runs"] or r["timers_fired"]:
            print(json.dumps({"at": r["at"], "runs": [x["kind"] + ":" + x["status"] for x in r["runs"]], "outbox": r["outbox"]}))
        nxt = timers.earliest(con)
        sleep = 30.0 if not nxt else max(1.0, min(30.0, (nxt - store.now()).total_seconds()))
        wake.wait(sleep)
        wake.clear()


def install_hint(root: Path, every: int) -> str:
    py = sys.executable
    cmd = f'"{py}" -m core.alwayson tick ' + ("all" if root.name == "all" else f'"{root}"')
    if os.name == "nt":
        return (f'schtasks /Create /TN "AIBlocks always-on {root.name}" /SC MINUTE /MO {every} '
                f'/TR "cmd /c cd /d \\"{REPO}\\" && {cmd.replace(chr(34), chr(92) + chr(34))}" /F')
    log = REPO / "agency" if root.name == "all" else root / "outputs" / "alwayson"
    return f"*/{every} * * * * cd '{REPO}' && {cmd} >> '{log}/tick.log' 2>&1"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.alwayson")
    ap.add_argument("cmd", choices=["init", "tick", "serve", "status", "waiting", "cancel", "say", "remember", "timer", "install"])
    ap.add_argument("brand")
    ap.add_argument("rest", nargs="*")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--repeat")
    ap.add_argument("--at")
    ap.add_argument("--in", dest="in_")
    ap.add_argument("--note", default="")
    ap.add_argument("--name")
    ap.add_argument("--every", type=int, default=5)
    a = ap.parse_args(argv)
    if a.brand == "all":   # an agency: one scheduled task wakes every brand in turn, each behind its own brand wall and lock
        from core.pack.agency import Agency  # noqa: PLC0415
        ids = [b for b in Agency(REPO).ids() if (REPO / "clients" / b).is_dir()]
        if a.cmd == "install":
            print(install_hint(REPO / "clients" / "all", a.every))
            return 0
        if a.cmd not in ("init", "tick", "status"):
            ap.error("'all' works with init, tick, status and install")
        rc = 0
        for b in ids:
            print(f"--- {b}")
            try:
                rc |= main([a.cmd, b, "--every", str(a.every)])
            except SystemExit as e:  # one brand's problem never stops the others
                print(f"{b}: {e}")
                rc = 1
        return rc
    root = _root(a.brand)
    p = lambda x: print(json.dumps(x, indent=2, default=str, ensure_ascii=False))  # noqa: E731
    if a.cmd == "init":
        p(init(root))
    elif a.cmd == "tick":
        lock = Lock(root)
        if not lock.acquire():
            print("another always-on worker holds this brand; nothing to do")
            return 0
        con = store.connect(root)
        store.recover(con)
        p(tick(root, con))
    elif a.cmd == "serve":
        serve(root, a.port)
    elif a.cmd == "status":
        p(status(root))
    elif a.cmd == "waiting":
        p(waiting(root))
    elif a.cmd == "cancel":
        p({"cancelled": cancel(root, a.rest[0])})
    elif a.cmd in ("say", "remember"):
        text = " ".join(a.rest).strip()
        if not text:
            ap.error("give the text")
        con = store.connect(root)
        p({"event": store.add_event(con, "cli", str(time.time_ns()), "question" if a.cmd == "say" else "note", {"text": text})})
    elif a.cmd == "timer":
        con = store.connect(root)
        kind = a.rest[0]
        if worker.handler_for(kind) is None:
            ap.error(f"no handler for {kind}")
        when = None
        if a.in_:
            n, u = int(a.in_[:-1]), a.in_[-1]
            when = store.now() + {"m": timedelta(minutes=n), "h": timedelta(hours=n), "d": timedelta(days=n)}[u]
        p({"timer": timers.add(con, kind, name=a.name, note=a.note, when=when, repeat=a.repeat, at_time=a.at, tz=_tz(root))})
    elif a.cmd == "install":
        print(install_hint(root, a.every))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
