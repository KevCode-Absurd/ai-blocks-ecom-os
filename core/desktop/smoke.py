"""End to end: start the app (the built exe or `python -m core.desktop`) for a brand folder, wait for its server, GET
the overview, confirm the page's HTML loads, close the app through its channel, and confirm the port is free.

    python -m core.desktop.smoke <brand_folder> [--exe "dist/.../AI Blocks D2C OS.exe"] [--measure] [--runs 3]

--measure also waits for the window's own timings (core/desktop/app.py --timing) and reads the memory of the app's
process tree (the app plus its WebView2 processes). Each run gets a fresh app folder unless --home is given (a second
run on the same --home is a warm start: the window engine's profile already exists). Prints one JSON result per run.
Opens a real window: run it on a desktop session, not in CI.

The app runs on a sandbox copy of the brand (sandbox_brand): small files copied, the warehouse hard-linked (the console
only reads it here), large media left out, and the Meta ad account id removed from connections.yaml. Without an
account id the Overview's "today so far" cannot start a Meta read, so a smoke run never reaches Meta. --no-sandbox
opens the brand folder itself.
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from core.desktop import state


def _get(port: int, path: str, timeout: float = 30) -> tuple[int, bytes]:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.request("GET", path)
        r = c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


def sandbox_brand(src: Path, dst: Path, big: int = 20_000_000) -> Path:
    """A throwaway copy of a brand folder that cannot reach Meta (see the module note). Returns dst."""
    import yaml
    src, dst = Path(src).resolve(), Path(dst)
    for p in src.rglob("*"):
        if not p.is_file() or ".env" in p.name:
            continue
        t = dst / p.relative_to(src)
        t.parent.mkdir(parents=True, exist_ok=True)
        size = p.stat().st_size
        if p.suffix == ".duckdb":
            try:
                os.link(p, t)
            except OSError:
                shutil.copy2(p, t)
        elif size <= big:
            shutil.copy2(p, t)
    conn = dst / "connections.yaml"
    if conn.exists():
        d = yaml.safe_load(conn.read_text(encoding="utf-8")) or {}
        for k in ("meta", "capi"):
            if isinstance(d.get(k), dict):
                d[k].pop("account_id", None)
        conn.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    return dst


def tree_memory(pid: int) -> dict:
    """Working set of the process and of every process under it (WebView2 runs as child processes), in MB."""
    if sys.platform != "win32":
        return {}
    ps = ("$p=Get-CimInstance Win32_Process|Select-Object ProcessId,ParentProcessId,WorkingSetSize,PrivatePageCount,Name;"
          f"$ids=@({int(pid)});$i=0;while($i -lt $ids.Count){{$c=$p|Where-Object{{$_.ParentProcessId -eq $ids[$i]}};"
          "foreach($x in $c){$ids+=$x.ProcessId};$i++};"
          "$f=Get-CimInstance Win32_PerfFormattedData_PerfProc_Process|Where-Object{$ids -contains $_.IDProcess};"
          "$p|Where-Object{$ids -contains $_.ProcessId}|ForEach-Object{$q=$_.ProcessId;"
          "$_|Add-Member -NotePropertyName PrivateWS -NotePropertyValue (($f|Where-Object{$_.IDProcess -eq $q}|"
          "Select-Object -First 1).WorkingSetPrivate) -PassThru}|ConvertTo-Json -Compress")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                       timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        rows = json.loads(r.stdout or "[]")
    except ValueError:
        return {"error": (r.stderr or "")[:200]}
    rows = rows if isinstance(rows, list) else [rows]
    mb = lambda b: round(float(b or 0) / 1048576, 1)
    own = [x for x in rows if x.get("ProcessId") == pid]
    return {"app_mb": mb(own[0]["WorkingSetSize"]) if own else None,
            "private_by_process": sorted([(x.get("Name"), mb(int(x.get("PrivateWS") or 0))) for x in rows], key=lambda t: -t[1]),
            "tree_mb": mb(sum(x.get("WorkingSetSize") or 0 for x in rows)),
            "tree_private_mb": mb(sum(x.get("PrivatePageCount") or 0 for x in rows)),
            "tree_private_ws_mb": mb(sum(int(x.get("PrivateWS") or 0) for x in rows)),   # Task Manager's "Memory"
            "processes": len(rows), "by_name": {n: mb(sum(x.get("WorkingSetSize") or 0 for x in rows if x.get("Name") == n))
                                                for n in sorted({x.get("Name") for x in rows})}}


def run_once(cmd: list[str], brand: Path, home: Path, measure: bool = False, timeout: float = 120, cwd: Path | None = None) -> dict:
    home.mkdir(parents=True, exist_ok=True)
    timing = home / "timing.json"
    timing.unlink(missing_ok=True)
    env = {**os.environ, "AIB_DESKTOP_HOME": str(home), "PYTHONIOENCODING": "utf-8"}
    log = open(home / "smoke.log", "w", encoding="utf-8")
    started = time.time()
    p = subprocess.Popen([*cmd, str(brand), "--timing", str(timing)], env=env, cwd=str(cwd) if cwd else None,
                         stdout=log, stderr=subprocess.STDOUT)
    out: dict = {"cmd": cmd[0] if len(cmd) == 1 else " ".join(cmd[-2:]), "pid": p.pid, "checks": {}}
    try:
        port = None
        while time.time() - started < timeout:
            if p.poll() is not None:
                raise RuntimeError(f"the app exited early ({p.returncode}); see {home / 'smoke.log'}")
            port = state.Instance.read(home).get("console_port")
            if port:
                try:
                    if _get(port, "/api/me", 5)[0] == 200:
                        break
                except OSError:
                    pass
            time.sleep(0.1)
        else:
            raise RuntimeError("the server did not answer in time")
        out["port"] = port
        out["server_answered_s"] = round(time.time() - started, 2)
        st, body = _get(port, "/api/brand")
        b = json.loads(body)
        to = b.get("data_to") or str(dt.date.today())
        frm = str(dt.date.fromisoformat(to) - dt.timedelta(days=29))
        st, body = _get(port, f"/api/desk/overview?from={frm}&to={to}", 60)
        ov = json.loads(body) if st == 200 else {}
        out["checks"]["overview_api"] = st == 200 and "campaigns" in ov
        st, body = _get(port, "/")
        out["checks"]["html"] = st == 200 and b"<html" in body[:4000].lower()
        if measure:
            while time.time() - started < timeout:
                t = json.loads(timing.read_text(encoding="utf-8")) if timing.exists() else {}
                if "timing_done" in t:
                    break
                time.sleep(0.25)
            out["timing"] = json.loads(timing.read_text(encoding="utf-8")) if timing.exists() else {}
            out["memory"] = tree_memory(p.pid)
        out["checks"]["quit_sent"] = state.Instance.send(home, "quit")
        p.wait(30)
        out["exit_code"] = p.returncode
        time.sleep(0.2)
        out["checks"]["port_free"] = state.port_free(port)
        out["checks"]["exited_cleanly"] = p.returncode == 0
    finally:
        if p.poll() is None:
            p.kill()
            out["killed"] = True
        log.close()
    out["ok"] = all(out["checks"].values()) and not out.get("killed")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.desktop.smoke", description=__doc__.split("\n")[0])
    ap.add_argument("brand_folder")
    ap.add_argument("--exe", help="the built app (default: python -m core.desktop from this folder)")
    ap.add_argument("--home", help="the app's folder for this run (default: a fresh temporary one per run)")
    ap.add_argument("--measure", action="store_true", help="also collect the window's timings and the memory")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--no-sandbox", action="store_true", help="open the brand folder itself (it may read Meta live)")
    a = ap.parse_args(argv)
    cmd = [str(Path(a.exe).resolve())] if a.exe else [sys.executable, "-m", "core.desktop"]
    brand = Path(a.brand_folder).resolve()
    scratch = None
    if not a.no_sandbox:
        scratch = Path(tempfile.mkdtemp(prefix="aib-desktop-brand-"))
        brand = sandbox_brand(brand, scratch / brand.name)
    ok = True
    try:
        ok = _runs(a, cmd, brand)
    finally:
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
    return 0 if ok else 1


def _runs(a, cmd: list[str], brand: Path) -> bool:
    ok = True
    for i in range(a.runs):
        home = Path(a.home) if a.home else Path(tempfile.mkdtemp(prefix="aib-desktop-"))
        r = run_once(cmd, brand, home, a.measure, cwd=state.repo_root())
        r["run"] = i + 1
        print(json.dumps(r), flush=True)
        ok = ok and r["ok"]
    return ok


if __name__ == "__main__":
    raise SystemExit(main())
