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
from core.engine.paths import AGENT_DIR

REPO = Path(__file__).resolve().parents[2]
OUTSIDE_KINDS = {"question", "note"}          # what the inbox endpoint and `say` may add; jobs come from timers only


def _root(b: str) -> Path:
    p = Path(b)
    return (p if p.exists() else REPO / "clients" / b).resolve()


def _tz(root: Path) -> str | None:
    from core.engine.tuning import Tuning
    return Tuning(root).get("alwayson.timezone", "") or None


# ------------------------------------------------------------------ one worker per brand
class Lock:
    """An OS file lock on clients/<brand>/alwayson.lock: a second serve or tick on the same brand stops at once."""

    def __init__(self, root: Path):
        self.f = open(Path(root) / "alwayson.lock", "a+")

    def acquire(self) -> bool:
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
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
    from core.alwayson import notifications
    notifications.ensure(root)          # the morning brief on, unless the owner already chose
    con = store.connect(root)
    from core.act import notify
    channel = notify.load_config(root).get("channel")
    made = []
    from core.connect import connections
    daily_at = (connections.load(Path(root)).get("schedule") or {}).get("daily_at")  # the brand's own sync time
    for t in spec.get("timers", []):
        if t.get("only_if_channel") and t["only_if_channel"] != channel:
            continue
        if t["name"] == "daily_run" and daily_at:
            t = {**t, "at": str(daily_at)}
        if t["name"] == "morning_brief":   # the owner's own time (Settings > Notifications)
            from core.alwayson import notifications
            t = {**t, "at": notifications.load(root)["brief"]["at"]}
        timers.add(con, t["kind"], name=t["name"], note=t.get("note", ""), repeat=t["repeat"], at_time=t.get("at"),
                   tz=_tz(root))
        made.append(t["name"])
        if t["name"] == "daily_run":      # the nightly memory pass, just before the daily run (scripts only, no AI)
            timers.add(con, "job:memory_reflect", name="memory_reflect", repeat=t["repeat"],
                       at_time=_before(str(t.get("at") or "07:00"), REFLECT_LEAD_MIN), tz=_tz(root),
                       note="Memory reflect: fill episode outcomes now due, merge duplicate facts, retire stale "
                            "candidates, promote repeated patterns to candidates, rewrite memory/facts.md.")
            made.append("memory_reflect")
    return {"memory": str(Path(root) / "memory"), "timers": made}


REFLECT_LEAD_MIN = 15   # memory_reflect runs this many minutes before daily_run


def _before(hhmm: str, minutes: int) -> str:
    h, m = (int(x) for x in hhmm.split(":")[:2])
    t = (h * 60 + m - minutes) % (24 * 60)
    return f"{t // 60:02d}:{t % 60:02d}"


def _ensure_brief_timer(con, root: Path) -> None:
    """A brand set up before the morning brief existed has no morning_brief timer, so its daily notes wait for a brief
    that never comes (a pilot brand, 8-10 Dec). While the brief is on, add the timer once. Never stops the tick."""
    try:
        from core.alwayson import notifications
        pol = notifications.load(root)["brief"]
        if not pol["on"] or con.execute("SELECT 1 FROM timers WHERE name='morning_brief'").fetchone():
            return
        timers.add(con, "job:brief", name="morning_brief", repeat="daily", at_time=pol["at"], tz=_tz(root),
                   note="The one morning message: notes, asks and what changed. Time from notifications.yaml.")
    except Exception:
        pass


def tick(root: Path, con=None, k: dict | None = None, wait: bool = False, max_runs: int = 50) -> dict:
    con = con or store.connect(root)
    d = Path(root) / "outputs" / "alwayson"
    d.mkdir(parents=True, exist_ok=True)
    if not store.is_on(con):   # the owner switched the agent off (console Agent screen): no timers, no runs, no sending
        out = {"at": store.iso(store.now()), "skipped": "the agent is off", "timers_fired": 0, "runs": [], "outbox": {}}
        (d / "last_tick.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
        return out
    k = k or worker.knobs(root)
    away = heartbeat(con, root)
    _ensure_brief_timer(con, root)
    fired = timers.fire_due(con)
    runs = []
    while len(runs) < max_runs and (r := worker.run_one(con, root, k, wait=wait)):
        runs.append(r)
    sent = outbox.dispatch(con, root, send=k["send"])
    from core.capi import send as capi_send
    out = {"at": store.iso(store.now()), "timers_fired": len(fired), "runs": runs, "outbox": sent,
           "capi": capi_send.on_tick(root), **({"away": away} if away else {})}
    (d / "last_tick.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


AWAY = timedelta(hours=6)            # a gap this long gets one "while you were away" catch-up
DAILY_LATE = timedelta(hours=26)     # no daily run for this long (the 07:00 run fell in a sleep): run it now


def heartbeat(con, root: Path, at=None) -> dict | None:
    """Note this tick. After a long gap (laptop asleep or off), queue one catch-up and, if the daily run was missed,
    the daily run itself; timers older than 12 hours are skipped, so without this a missed morning stays missed."""
    t = at or store.now()
    last = con.execute("SELECT MAX(at) FROM heartbeat").fetchone()[0]
    con.execute("INSERT OR IGNORE INTO heartbeat(at) VALUES (?)", (store.iso(t),))
    con.execute("DELETE FROM heartbeat WHERE at < ?", (store.iso(t - timedelta(days=8)),))
    if not last or t - store.parse(last) < AWAY:
        return None
    gap = t - store.parse(last)
    away = f"{gap.days} day(s) {gap.seconds // 3600} h" if gap.days else f"{gap.seconds // 3600} h"
    store.add_event(con, "wake", f"catchup:{store.iso(t)[:13]}", "job:catchup", {"away": away, "since": last})
    daily = con.execute("SELECT MAX(started_at) FROM runs WHERE kind='job:daily' AND status='done'").fetchone()[0]
    has_daily = con.execute("SELECT 1 FROM timers WHERE kind='job:daily' AND status='pending'").fetchone()
    if has_daily and (not daily or t - store.parse(daily) > DAILY_LATE):
        store.add_event(con, "wake", f"daily-late:{store.iso(t)[:10]}", "job:daily", {"why": "missed while away"})
    return {"gap": away, "since": last}


def awake_share(con, days: int = 7, every_min: int = 15) -> float | None:
    """Share of the last `days` the agent was awake: ticks seen / ticks expected at the install interval."""
    since = store.iso(store.now() - timedelta(days=days))
    n = con.execute("SELECT COUNT(*) FROM heartbeat WHERE at >= ?", (since,)).fetchone()[0]
    first = con.execute("SELECT MIN(at) FROM heartbeat").fetchone()[0]
    if not first:
        return None
    span = min(timedelta(days=days), store.now() - store.parse(first))
    expected = max(1, span.total_seconds() / 60 / every_min)
    return round(min(1.0, n / expected), 2)


def status(root: Path) -> dict:
    con = store.connect(root)
    c = lambda sql: [dict(r) for r in con.execute(sql).fetchall()]
    nxt = timers.earliest(con)
    return {"events": c("SELECT status, COUNT(*) n FROM events GROUP BY status"),
            "outbox": c("SELECT status, COUNT(*) n FROM outbox GROUP BY status"),
            "next_timer": store.iso(nxt) if nxt else None,
            "timers": c("SELECT id, name, kind, repeat, at_time, due_at, status FROM timers ORDER BY due_at"),
            "last_runs": c("SELECT id, kind, status, started_at, ai, substr(summary,1,120) summary FROM runs ORDER BY id DESC LIMIT 8"),
            "ai_runs_today": store.ai_runs_today(con),
            "last_tick": con.execute("SELECT MAX(at) FROM heartbeat").fetchone()[0],
            "awake_share_7d": awake_share(con),
            "digest_waiting": con.execute("SELECT COUNT(*) FROM digest WHERE sent_at IS NULL").fetchone()[0],
            "followups": c("SELECT name, due_at, substr(note,1,120) note FROM timers WHERE status='pending' "
                           "AND name LIKE 'followup:%' ORDER BY due_at")}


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
    return con.execute(f"UPDATE {table} SET {col}='cancelled' WHERE id=?", (int(m.group(2)),)).rowcount == 1


# ------------------------------------------------------------------ serve
def serve(root: Path, port: int) -> None:
    from core.act import refresh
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

        def do_POST(self):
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
            except Exception as e:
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


EVERY_CHOICES = (5, 15, 30, 60)   # minutes between checks; setup offers these, 15 is the default


def _launchers(root: Path) -> tuple[Path, Path]:
    """Write run_tick.cmd and run_tick_hidden.vbs for Windows. Task Scheduler runs the .vbs through wscript, which starts
    the .cmd with its window hidden: no black box every few minutes. Writes two small files and installs nothing."""
    agency = root.name == "all"
    home = REPO / "agency" if agency else root
    log = home / "tick.log" if agency else root / "outputs" / "alwayson" / "tick.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    py = Path(sys.executable).resolve()
    try:
        py_s = str(py.relative_to(REPO))   # relative to the install, so the folder can move
    except ValueError:
        py_s = str(py)
    target = "all" if agency else str(root.relative_to(REPO)) if root.is_relative_to(REPO) else str(root)
    cmd = home / "run_tick.cmd"
    cmd.write_text(
        "@echo off\n"
        "rem Wakes the always-on agent. Task Scheduler runs this through run_tick_hidden.vbs, so no window opens.\n"
        "rem The agent's own timers decide what runs (daily sync, Monday review, approvals).\n"
        f'cd /d "{REPO}"\n'
        "set PYTHONIOENCODING=utf-8\n"
        f'"{py_s}" -m core.alwayson tick "{target}" >> "{log}" 2>&1\n', encoding="utf-8")
    vbs = home / "run_tick_hidden.vbs"
    vbs.write_text(
        "' Runs run_tick.cmd with its window hidden (0), and waits for it to finish.\n"
        "Set fso = CreateObject(\"Scripting.FileSystemObject\")\n"
        "here = fso.GetParentFolderName(WScript.ScriptFullName)\n"
        "CreateObject(\"WScript.Shell\").Run \"\"\"\" & here & \"\\run_tick.cmd\"\"\", 0, True\n", encoding="utf-8")
    return cmd, vbs


def _install_ps1(root: Path, vbs: Path, every: int) -> Path:
    """install_always_on.ps1: registers the task so the agent is awake whenever this laptop is: at log-on, then every
    `every` minutes; it runs on battery, keeps going when the charger is pulled, catches up as soon as the laptop wakes
    (StartWhenAvailable) and never starts twice at once. It does not wake a sleeping laptop."""
    name = f"AIBlocks D2C OS always-on {root.name}"
    ps1 = vbs.parent / "install_always_on.ps1"
    lines = [
        "# Registers the always-on agent with Windows Task Scheduler for the current user (no admin needed).",
        f"# Remove it again with: Unregister-ScheduledTask -TaskName '{name}' -Confirm:$false",
        f"$action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '\"{vbs}\"'",
        "$logon = New-ScheduledTaskTrigger -AtLogOn -User \"$env:USERDOMAIN\\$env:USERNAME\"",
        f"$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes {every})",
        "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable "
        "-MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3)",
        f"Register-ScheduledTask -TaskName '{name}' -Action $action -Trigger @($logon, $repeat) -Settings $settings "
        "-Description 'AI Blocks D2C OS: wakes the always-on agent (timers, watchers, approvals, digest).' -Force | Out-Null",
        f"Write-Output 'Registered: {name} (at log-on and every {every} minutes)'",
    ]
    ps1.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ps1


def install_hint(root: Path, every: int) -> str:
    """The one command the owner runs to keep the agent awake whenever this computer is on. On Windows it writes the
    hidden launcher and install_always_on.ps1 next to the brand and prints how to run it. Installs nothing itself."""
    if os.name == "nt":
        _, vbs = _launchers(root)
        ps1 = _install_ps1(root, vbs, every)
        return f'powershell -NoProfile -ExecutionPolicy Bypass -File "{ps1}"'
    cmd = f'"{sys.executable}" -m core.alwayson tick ' + ("all" if root.name == "all" else f'"{root}"')
    log = REPO / "agency" if root.name == "all" else root / "outputs" / "alwayson"
    step = "0 * * * *" if every == 60 else f"*/{every} * * * *"
    return f"{step} cd '{REPO}' && {cmd} >> '{log}/tick.log' 2>&1   (and @reboot the same line, for after a restart)"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.alwayson")
    ap.add_argument("cmd", choices=["init", "tick", "serve", "status", "waiting", "cancel", "say", "remember", "timer", "install",
                                    "feedback", "digest", "brief", "autosync"])
    ap.add_argument("brand")
    ap.add_argument("rest", nargs="*")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--repeat")
    ap.add_argument("--at")
    ap.add_argument("--in", dest="in_")
    ap.add_argument("--note", default="")
    ap.add_argument("--name")
    ap.add_argument("--every", type=int, default=15, choices=EVERY_CHOICES, help="minutes between checks (install)")
    ap.add_argument("--preview", action="store_true", help="brief: write and print it, send nothing")
    a = ap.parse_args(argv)
    if a.brand == "all":   # an agency: one scheduled task wakes every brand in turn, each behind its own brand wall and lock
        from core.pack.agency import Agency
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
    p = lambda x: print(json.dumps(x, indent=2, default=str, ensure_ascii=False))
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
    elif a.cmd == "feedback":   # feedback <brand> <kind> useful|not [note]: how readily this kind of finding pings next time
        from core.alwayson import gate
        if len(a.rest) < 2 or a.rest[1] not in ("useful", "not"):
            ap.error("feedback <brand> <kind> useful|not [note]")
        con = store.connect(root)
        p({"kind": a.rest[0], "now_likely_useful": round(gate.record_feedback(con, a.rest[0], a.rest[1] == "useful",
                                                                               " ".join(a.rest[2:])), 2)})
    elif a.cmd == "digest":     # send what is waiting now (it also goes out on its own at the digest timer)
        from core.alwayson import gate
        p(gate.send_digest(store.connect(root), root))
    elif a.cmd == "brief":      # brief <brand> [--preview]: the morning brief now (preview: written, not queued)
        from core.alwayson import brief
        con = store.connect(root)
        if a.preview:            # number the changes as the real brief would, without registering a batch
            from core.alwayson import comms
            its = comms.collect(root, con)
            asks = [i["id"] for i in its if i.get("needs_yes") and i.get("kind") == "change"]
            b_ = brief.build(root, con, items=its, batch={"tickets": {str(n): t for n, t in enumerate(asks, 1)}})
            d = root / "outputs" / "alwayson" / "brief"
            d.mkdir(parents=True, exist_ok=True)
            (d / "preview.html").write_text(b_["html"], encoding="utf-8")
            print(b_["text"])
            print()
            print(f"(html: {d / 'preview.html'})")
        else:
            p(brief.queue(con, root, send=worker.knobs(root)["send"]))
    elif a.cmd == "autosync":   # autosync <brand> quick|nightly|settle: pull now, read-only, no click
        from core.alwayson import autosync
        how = (a.rest or ["quick"])[0]
        if how not in ("quick", "nightly", "settle"):
            ap.error("autosync takes quick, nightly or settle")
        p(getattr(autosync, how)(root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
