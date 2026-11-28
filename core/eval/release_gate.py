"""The release gate: a pack version may be promoted or bundled only when all three pass.

    1. unit tests       `pytest -q` (run now as a subprocess, or a recorded result for the same code)
    2. saved eval cases every case in <brand>/evals/cases.jsonl passes (core/eval/cases.py, run now)
    3. run checks       no failed run check on the last 7 days of traces (core/eval/run_checks.py), except failures
                        the owner acknowledged

    python -m core.eval.release_gate <brand> [--run-tests] [--by NAME]

check(root, tests="recorded"|"run") returns {passed, parts, version, ...} and stores it in
<brand>/outputs/evals/gate.jsonl (one line per gate, with the pack version hash). versions.promote calls it, and
core.pack.bundle refuses to build without a pass unless --force-gate (the override is recorded).
A recorded unit-test result counts only for the same code: a fingerprint of every .py, .yaml and .md file under core/
and agents/ (path, size, modified time), and for 7 days at most.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TESTS_FILE = REPO / "pack_versions" / "_release_gate" / "unit_tests.json"
GATE_LOG = Path("outputs") / "evals" / "gate.jsonl"
DAYS = 7
TESTS_MAX_AGE = timedelta(days=7)
STATE: dict = {"state": "idle", "started": None, "finished": None, "message": None}
_lock = threading.Lock()


def fingerprint() -> str:
    h = hashlib.sha256()
    for top in ("core", "agents"):
        for p in sorted((REPO / top).rglob("*")):
            if p.suffix in (".py", ".yaml", ".yml", ".md") and p.is_file() and "__pycache__" not in p.parts:
                try:
                    st = p.stat()
                except OSError:
                    continue
                h.update(f"{p.relative_to(REPO).as_posix()}|{st.st_size}|{int(st.st_mtime)}\n".encode())
    return h.hexdigest()[:16]


def run_tests(runner=None, timeout: int = 1800) -> dict:
    """pytest -q over the repo's tests, as a subprocess. `runner` is injectable for tests."""
    t0 = time.monotonic()
    fp = fingerprint()
    if runner is None and os.environ.get("PYTEST_CURRENT_TEST"):     # never pytest inside pytest (it would recurse)
        return {"passed": False, "exit": None, "counts": {}, "tail": "not run: already inside a test run", "how": "run now",
                "at": datetime.now().isoformat(timespec="seconds"), "code": fp}
    try:
        # -q comes from pyproject's addopts (a second -q would hide the "N passed" line)
        p = (runner or subprocess.run)([sys.executable, "-m", "pytest", "-p", "no:cacheprovider"], cwd=str(REPO),
                                       capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
                                       stdin=subprocess.DEVNULL,
                                       env={k: v for k, v in os.environ.items() if k not in ("AIB_AGENT_DIR", "AIB_AGENT")})
        # the tests test the working copy: a brand's pinned pack version (AIB_AGENT_DIR) must not leak into them
        tail = (p.stdout or p.stderr or "")[-1500:]
        m = re.findall(r"(\d+) (passed|failed|error|errors|skipped)", tail)
        counts = {k.rstrip("s") if k.startswith("error") else k: int(n) for n, k in m}
        res = {"passed": p.returncode == 0, "exit": p.returncode, "counts": counts, "tail": tail[-600:]}
    except subprocess.TimeoutExpired:
        res = {"passed": False, "exit": None, "counts": {}, "tail": f"pytest took longer than {timeout}s"}
    except OSError as e:
        res = {"passed": False, "exit": None, "counts": {}, "tail": f"could not start pytest: {e}"}
    res.update(at=datetime.now().isoformat(timespec="seconds"), seconds=round(time.monotonic() - t0, 1), code=fp, how="run now")
    try:
        TESTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        TESTS_FILE.write_text(json.dumps(res, indent=1), encoding="utf-8")
    except OSError:
        pass
    return res


def recorded_tests() -> dict:
    try:
        r = json.loads(TESTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"passed": False, "how": "recorded", "why": "no recorded unit-test result: run the gate with the tests"}
    fp = fingerprint()
    try:
        age = datetime.now() - datetime.fromisoformat(r["at"])
    except (KeyError, ValueError, TypeError):
        age = TESTS_MAX_AGE * 2
    if r.get("code") != fp:
        return {**r, "passed": False, "how": "recorded", "why": "the code changed since the tests last ran: run them again"}
    if age > TESTS_MAX_AGE:
        return {**r, "passed": False, "how": "recorded", "why": "the recorded test run is more than 7 days old"}
    return {**r, "how": "recorded", "why": "recorded run for this exact code" if r.get("passed") else "the recorded run failed"}


def check(root, tests: str = "recorded", by: str = "owner", record: bool = True, runner=None, for_version: str | None = None) -> dict:
    """tests: "run" (pytest now), "recorded" (the last run for this code), or a dict (a result already in hand)."""
    from core.eval import cases, run_checks  # noqa: PLC0415
    root = Path(root)
    if isinstance(tests, dict):
        ut = {**tests, "how": tests.get("how", "given")}
    elif tests == "run":
        ut = run_tests(runner)
    else:
        ut = recorded_tests()
    parts = {"unit_tests": {"passed": bool(ut.get("passed")), **{k: ut.get(k) for k in ("how", "why", "at", "counts", "exit", "seconds", "tail")
                                                                 if ut.get(k) is not None}}}
    try:
        n_cases = len(cases.load_cases(root))
        if n_cases:
            r = cases.run(root, by=by)
            failing = [x["id"] for x in r["results"] if not x["pass"]]
            parts["eval_cases"] = {"passed": not failing, "cases": r["cases"], "pass": r["passed"], "failing": failing[:20],
                                   "rate": r["rate"]}
        else:
            parts["eval_cases"] = {"passed": True, "cases": 0, "why": "no saved cases yet (seed them from the ledger on the Evals tab)"}
    except Exception as e:  # noqa: BLE001
        parts["eval_cases"] = {"passed": False, "why": f"the cases could not run: {type(e).__name__}: {str(e)[:200]}"}
    try:
        f = run_checks.failures(root, DAYS)
        parts["run_checks"] = {"passed": not f["open"], "days": DAYS, "runs": f["runs"], "checks": f["checks"],
                               "open_failures": f["open"][:20], "acknowledged": len(f["acknowledged"])}
    except Exception as e:  # noqa: BLE001
        parts["run_checks"] = {"passed": False, "why": f"the run checks could not be read: {type(e).__name__}: {str(e)[:200]}"}
    try:
        ver = cases.version(root)
    except Exception:  # noqa: BLE001
        ver = {}
    passed = all(p.get("passed") for p in parts.values())
    res = {"at": datetime.now().isoformat(timespec="seconds"), "brand": root.name, "by": by, "passed": passed,
           "version": ver.get("hash"), "pack": ver.get("pack"), "for_version": for_version, "parts": parts,
           "say": "Gate passed: unit tests, saved cases and run checks all pass." if passed else
                  "Gate not passed: " + "; ".join(f"{k.replace('_', ' ')}" + (f" ({v.get('why')})" if v.get("why") else "")
                                                  for k, v in parts.items() if not v.get("passed"))}
    if record:
        try:
            p = root / GATE_LOG
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(res, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass
    return res


def history(root, limit: int = 20) -> list[dict]:
    p = Path(root) / GATE_LOG
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out[-limit:][::-1]


def summary(root) -> dict:
    """GET evals/gate: the newest gate, the recent ones, the unit-test record, and a background run's state."""
    from core.eval import run_checks  # noqa: PLC0415
    h = history(root)
    try:
        f = run_checks.failures(root, DAYS)
    except Exception:  # noqa: BLE001
        f = {"open": [], "acknowledged": []}
    rt = recorded_tests()
    return {"last": h[0] if h else None, "history": [{k: x.get(k) for k in ("at", "passed", "by", "version", "for_version", "say")} for x in h],
            "unit_tests": {k: rt.get(k) for k in ("passed", "at", "counts", "why", "seconds")},
            "run_checks_now": {"open": f["open"][:20], "acknowledged": len(f["acknowledged"]), "days": DAYS},
            "why": {k: v for k, v in run_checks.WHY.items()}, "what": dict(run_checks.WHAT), "state": dict(STATE),
            "parts_why": {"unit_tests": "The code's own tests: a change that breaks them must not reach a brand.",
                          "eval_cases": "Past days with known right answers and the owner's own decisions: the rules must still get them right.",
                          "run_checks": "The last 7 days of real runs: costs as metered, no duplicates, numbers from the data, errors handled, budget and safety switches held."}}


def start(root, tests: str = "run", by: str = "owner", wait: bool = False, runner=None) -> dict:
    """POST evals/gate/run: the gate in a background thread (the tests take minutes)."""
    with _lock:
        if STATE["state"] == "running":
            return dict(STATE)
        STATE.update(state="running", started=datetime.now().isoformat(timespec="seconds"), finished=None,
                     message="Running the unit tests, the saved cases and the run checks…" if tests == "run" else "Checking…")

    def job():
        try:
            r = check(root, tests=tests, by=by, runner=runner)
            STATE.update(state="done", message=r["say"], passed=r["passed"])
        except Exception as e:  # noqa: BLE001
            STATE.update(state="failed", message=f"{type(e).__name__}: {str(e)[:200]}")
        STATE["finished"] = datetime.now().isoformat(timespec="seconds")

    th = threading.Thread(target=job, daemon=True)
    th.start()
    if wait:
        th.join()
    return dict(STATE)


def main(argv=None) -> int:
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(prog="python -m core.eval.release_gate", description=__doc__.split("\n")[0])
    ap.add_argument("brand")
    ap.add_argument("--run-tests", action="store_true", help="run pytest now (else use the recorded result)")
    ap.add_argument("--by", default="owner")
    a = ap.parse_args(argv)
    root = Path(a.brand) if Path(a.brand).is_dir() else REPO / "clients" / a.brand
    r = check(root, tests="run" if a.run_tests else "recorded", by=a.by)
    print(json.dumps(r, indent=1, ensure_ascii=False, default=str))
    return 0 if r["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
