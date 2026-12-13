"""Heavy store pulls and syncs in a short-lived child Python, so the memory they take goes back to Windows when they end.

The console server runs for days. A pull folds hundreds of thousands of order lines; done in the server, the server
keeps that memory after the pull. call() starts `python -m core.alwayson.sync_child` (sys.executable, no console
window), sends one job as a JSON line on stdin and reads JSON lines back on stdout until the child exits:

    {"event": "progress", "msg": ..., "stage": ...}   a step of the pull: the caller's progress callback runs
    {"event": "clear_caches"}                         the server drops its read caches now (autosync._clear_caches)
    {"event": "live_saved"}                           today's numbers were written (live_today's snapshot cache)
    {"event": "tier2", "kw": {...}}                   the server starts the background Tier-2 work (autosync.schedule_tier2)
    {"event": "stage", "stage": ...}                  a Tier-2 step
    {"event": "result", "result": ..., "trace": ...}  the job's return value (as JSON), and its trace steps
    {"event": "error", "type": ..., "message": ...}   the job raised: call() raises an error of the same name and text

The child's own output (prints, tracebacks) goes to the server's stderr, which is its log. Jobs:

    autosync_run           {root, mode, today, force_yesterday}   autosync._run (the caller holds the pull lock)
    sync                   {root, kw}                             core/connect/sync.py sync (the Refresh rebuild)
    tier2_heavy            {root, acct, today, include_creatives}  autosync._tier2_heavy
    downstream_after_live  {root, rebuild_warehouse}               live_today._downstream_work without the cache clears

AIB_SYNC_INPROCESS=1 runs the work in the calling process, as before. Under pytest that is the default; set
AIB_SYNC_INPROCESS=0 to use the child there too.
"""

from __future__ import annotations

import collections
import json
import os
import subprocess
import sys
import threading
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TIMEOUT_SEC = 3 * 3600    # a safety net only: a child running longer than any pull can is stopped


def use_child() -> bool:
    v = os.environ.get("AIB_SYNC_INPROCESS")
    if v in ("0", "1"):
        return v == "0"
    return not os.environ.get("PYTEST_CURRENT_TEST")


class ChildError(RuntimeError):
    """The job raised in the child. Named after the child's error, with its text, so a caller that shows
    f"{type(e).__name__}: {e}" shows what it showed when the work ran in-process."""


def _error(name: str, message: str) -> BaseException:
    cls = type(str(name or "ChildError"), (ChildError,), {})
    return cls(message)


def _trace_job() -> bool:
    try:
        from core import trace
        return bool(trace.current().active)
    except Exception:
        return False


def _merge_trace(got: dict | None) -> None:
    """The child's trace steps onto the caller's running trace, as if they had run here."""
    if not got:
        return
    try:
        from core import trace
        t = trace.current()
        if not t.active:
            return
        for s in got.get("steps") or []:
            t._add(s)
        if got.get("cost_usd"):
            t.cost(got["cost_usd"])
    except Exception:
        pass


def call(job: str, args: dict, *, on_event=None, timeout: float | None = None):
    """Run one job in a child process and return its result. on_event(ev) gets every event but result and error."""
    fe = sys.modules.get("core.engine.founder")
    if fe is not None:   # a sync rewrites the founder report's inputs: let go of its shared per-order base (~2 GB on a
        fe.clear_base()  # large store) now, so it never sits beside the child's own peak. Built reports stay cached.
    env = {**os.environ, "AIB_SYNC_INPROCESS": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    p = subprocess.Popen(
        [sys.executable, "-m", "core.alwayson.sync_child"], cwd=str(REPO), env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", bufsize=1,
        creationflags=0x08000000 if sys.platform == "win32" else 0)   # CREATE_NO_WINDOW
    tail: collections.deque = collections.deque(maxlen=40)

    def drain() -> None:
        for line in p.stderr:
            tail.append(line.rstrip())
            try:
                if sys.stderr is not None:
                    sys.stderr.write(line)
                    sys.stderr.flush()
            except Exception:
                pass

    th = threading.Thread(target=drain, name=f"sync-child-log-{job}", daemon=True)
    th.start()
    timed_out = threading.Event()

    def stop() -> None:
        timed_out.set()
        try:
            p.kill()
        except OSError:
            pass

    timer = threading.Timer(timeout or float(os.environ.get("AIB_SYNC_CHILD_TIMEOUT") or TIMEOUT_SEC), stop)
    timer.daemon = True
    timer.start()
    done: dict | None = None
    try:
        p.stdin.write(json.dumps({"job": job, "args": args, "trace": _trace_job()}) + "\n")
        p.stdin.close()
        for line in p.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                ev = None
            if not isinstance(ev, dict) or "event" not in ev:
                tail.append(line.rstrip())
                continue
            if ev["event"] in ("result", "error"):
                done = ev
            elif on_event is not None:
                try:
                    on_event(ev)
                except Exception:
                    traceback.print_exc()
        code = p.wait()
    except BaseException:
        stop()
        raise
    finally:
        timer.cancel()
        th.join(5)
    if done is not None and done["event"] == "result":
        _merge_trace(done.get("trace"))
        return done.get("result")
    if done is not None:
        _merge_trace(done.get("trace"))
        raise _error(done.get("type"), str(done.get("message") or ""))
    if timed_out.is_set():
        raise TimeoutError(f"the {job} child ran over its time limit and was stopped")
    last = " | ".join(x for x in list(tail)[-3:] if x)
    raise ChildError(f"the {job} child stopped without an answer (exit code {code}){': ' + last[:300] if last else ''}")


# ------------------------------------------------------------------ the child side
_OUT = None
_OUT_LOCK = threading.Lock()


def emit(ev: dict) -> None:
    with _OUT_LOCK:
        try:
            _OUT.write(json.dumps(ev, default=str) + "\n")
            _OUT.flush()
        except Exception:
            pass   # the caller went away: the work still finishes


def _job_autosync_run(a: dict):
    from datetime import date
    from core.alwayson import autosync
    from core.console import live_today
    autosync._clear_caches = lambda root: emit({"event": "clear_caches"})

    def tier2(root, **kw):
        emit({"event": "tier2", "kw": {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in kw.items()}})
        return {"from": "caller"}

    autosync.schedule_tier2 = tier2
    save = live_today.save

    def saved(*x, **k):
        save(*x, **k)
        emit({"event": "live_saved"})

    live_today.save = saved
    today = date.fromisoformat(a["today"]) if a.get("today") else None
    return autosync._run(Path(a["root"]), a["mode"], today=today, runner=None,
                         force_yesterday=bool(a.get("force_yesterday")),
                         include_live_status=bool(a.get("include_live_status", True)),
                         progress=lambda msg, stage=None: emit({"event": "progress", "msg": msg, "stage": stage}))


def sync(root, **kw) -> dict:
    """core/connect/sync.py sync(root, **kw), in a child process unless use_child() says in-process."""
    if not use_child():
        from core.connect.sync import sync as run_sync
        return run_sync(root, **kw)
    return call("sync", {"root": str(root), "kw": {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in kw.items()}})


def _job_sync(a: dict):
    from datetime import date
    from core.connect.sync import sync as run_sync
    kw = dict(a.get("kw") or {})
    if kw.get("today"):
        kw["today"] = date.fromisoformat(kw["today"])
    return run_sync(Path(a["root"]), **kw)


def _job_tier2_heavy(a: dict):
    from datetime import date
    from core.alwayson import autosync
    autosync._clear_caches = lambda root: emit({"event": "clear_caches"})
    autosync._tier2_heavy(Path(a["root"]), a.get("acct") or "", date.fromisoformat(a["today"]),
                          bool(a.get("include_creatives")), lambda stage: emit({"event": "stage", "stage": stage}))
    return None


def _job_downstream_after_live(a: dict):
    from core.console import live_today
    live_today._downstream_work(Path(a["root"]), rebuild_warehouse=bool(a.get("rebuild_warehouse")), clear=False)
    return None


JOBS = {"autosync_run": _job_autosync_run, "sync": _job_sync, "tier2_heavy": _job_tier2_heavy,
        "downstream_after_live": _job_downstream_after_live}


def main() -> int:
    global _OUT
    _OUT = sys.stdout
    sys.stdout = sys.stderr   # prints from the work go to the log, never into the event stream
    req = json.loads(sys.stdin.readline() or "{}")
    tr = None
    token = None
    if req.get("trace"):
        try:
            from core import trace
            root = Path((req.get("args") or {}).get("root") or ".")
            tr = trace.Trace(root, f"sync_child:{req.get('job')}")
            token = trace._current.set(tr)
        except Exception:
            tr = None

    def steps() -> dict | None:
        return {"steps": tr.rec["steps"], "cost_usd": tr.rec["cost_usd"]} if tr is not None else None

    try:
        fn = JOBS.get(str(req.get("job")))
        if fn is None:
            raise ValueError(f"unknown sync job {req.get('job')!r}")
        res = fn(req.get("args") or {})
    except BaseException as e:
        traceback.print_exc()
        emit({"event": "error", "type": type(e).__name__, "message": str(e), "trace": steps()})
        return 1
    finally:
        if token is not None:
            try:
                from core import trace
                trace._current.reset(token)
            except Exception:
                pass
    emit({"event": "result", "result": res, "trace": steps()})
    return 0


if __name__ == "__main__":
    os.environ.setdefault("AIB_SYNC_INPROCESS", "1")
    sys.exit(main())
