"""The heavy pulls run in a short-lived child process (core/alwayson/sync_child.py) and give the same answer, files and
progress messages as in-process; the child's errors reach the caller by name and text; landing.merge_rows writes the
same bytes with its chunked merge. Synthetic brand, no network, no model."""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest

from core.alwayson import autosync, sync_child
from core.connect import landing
from core.connect.sync import sync as full_sync
from core.test.test_phase1_pipeline import tiny_brand

TODAY = date(2026, 10, 22)
TIME_KEYS = {"started", "finished", "seconds", "timings", "checked_at", "at", "last_checked", "last_pulled", "next_due",
             "built_at", "took_s", "pdf", "html"}   # times, and report paths that name each test's own folder


def _strip(x):
    if isinstance(x, dict):
        return {k: _strip(v) for k, v in x.items() if k not in TIME_KEYS}
    if isinstance(x, list):
        return [_strip(v) for v in x]
    return x


def _brand(base):
    root = tiny_brand(base / "brand")
    (root / "connections.yaml").write_text("meta:\n  route: mcp\n  account_id: ''\nstore:\n  route: csv_drop\n",
                                           encoding="utf-8")
    full_sync(root, no_fetch=True)
    return root


def _quick(root, monkeypatch, inprocess: str):
    monkeypatch.setenv("AIB_SYNC_INPROCESS", inprocess)
    msgs = []
    r = autosync.run(root, "quick", today=TODAY, progress=lambda m, s=None: msgs.append([m, s]))
    files = {f: json.loads((root / "outputs" / "sync" / f).read_text(encoding="utf-8")) for f in ("autosync.json", "settle.json")}
    return json.loads(json.dumps(r, default=str)), msgs, files


def test_quick_pull_in_the_child_matches_in_process(tmp_path, monkeypatch):
    a, b = _brand(tmp_path / "a"), _brand(tmp_path / "b")
    ra, ma, fa = _quick(a, monkeypatch, "1")
    rb, mb, fb = _quick(b, monkeypatch, "0")
    assert _strip(ra) == _strip(rb)
    assert ma == mb and ma[-1][1] == "done"
    assert _strip(fa) == _strip(fb)
    assert not (b / "outputs" / "sync" / ".pull.lock").exists()   # the caller still takes and drops the lock


def test_rebuild_sync_in_the_child_matches_in_process(tmp_path, monkeypatch):
    import duckdb
    out = []
    for name, flag in (("a", "1"), ("b", "0")):
        root = tiny_brand(tmp_path / name / "brand")
        monkeypatch.setenv("AIB_SYNC_INPROCESS", flag)
        s = json.loads(json.dumps(sync_child.sync(root, no_fetch=True), default=str))
        con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
        try:
            n = con.execute("SELECT count(*), sum(spend) FROM main.meta_daily_insights").fetchone()
        finally:
            con.close()
        out.append((_strip(s), n))
    assert out[0] == out[1] and out[0][1][0] > 0


def test_downstream_after_live_in_the_child_writes_the_same_files(tmp_path, monkeypatch):
    from core.console import live_today
    got = []
    for name, flag in (("a", "1"), ("b", "0")):
        root = _brand(tmp_path / name)
        monkeypatch.setenv("AIB_SYNC_INPROCESS", flag)
        live_today._sync_downstream_after_live(root, rebuild_warehouse=True)
        got.append(_strip(json.loads((root / "outputs" / "sync" / "last_verify.json").read_text(encoding="utf-8"))))
    assert got[0] == got[1]


def test_child_error_keeps_its_name_and_text(monkeypatch):
    monkeypatch.setenv("AIB_SYNC_INPROCESS", "0")
    with pytest.raises(sync_child.ChildError) as e:
        sync_child.call("no_such_job", {})
    assert type(e.value).__name__ == "ValueError" and "unknown sync job 'no_such_job'" in str(e.value)


def test_use_child_switch(monkeypatch):
    monkeypatch.setenv("AIB_SYNC_INPROCESS", "1")
    assert sync_child.use_child() is False
    monkeypatch.setenv("AIB_SYNC_INPROCESS", "0")
    assert sync_child.use_child() is True
    monkeypatch.delenv("AIB_SYNC_INPROCESS")
    assert sync_child.use_child() is False   # under pytest: in-process unless asked


def test_merge_rows_chunked_writes_the_same_bytes_as_the_whole_file_merge(tmp_path, monkeypatch):
    old = pd.DataFrame({"order_id": [str(i % 23) for i in range(60)], "line_id": [str(i) for i in range(60)],
                        "order_ts": [f"2026-10-{1 + i % 20:02d} 10:00" for i in range(60)],
                        "product_name": ['say "hi", ok', "two\r\nlines", "lf\nonly", "", "a,b", "plain"] * 10})
    new = old.sample(15, random_state=1).assign(product_name="changed")
    new = pd.concat([new, pd.DataFrame({"order_id": ["99"], "line_id": ["1"], "order_ts": ["2026-10-05 11:00"],
                                        "product_name": ["new,\"row\""], "extra": ["x"]})])
    for window in (None, ("2026-10-03", "2026-10-06 99")):
        a, b = tmp_path / "a.csv", tmp_path / "b.csv"
        old.iloc[::-1].to_csv(a, index=False)
        old.iloc[::-1].to_csv(b, index=False)
        monkeypatch.setattr(landing, "CHUNK_ROWS", 7)
        sa = landing.merge_rows(a, new.copy(), ["order_id", "line_id"], window, "order_ts" if window else None)
        sb = landing._merge_in_memory(b, landing._clean(new.copy()),
                                      ["order_id", "line_id"], window, "order_ts" if window else None)
        assert sa == sb and a.read_bytes() == b.read_bytes()


def test_merge_rows_empty_pull_into_a_file_with_rows_still_stops(tmp_path):
    p = tmp_path / "x.csv"
    pd.DataFrame({"date": ["2026-10-01"], "v": ["1"]}).to_csv(p, index=False)
    before = p.read_bytes()
    with pytest.raises(TypeError):
        landing.merge_rows(p, pd.DataFrame(columns=["date", "v"]), ["date"], ("2026-10-01", "2026-10-01"), "date")
    assert p.read_bytes() == before


def test_a_sync_lets_go_of_the_founder_base(monkeypatch):
    from core.engine import founder as fe
    fe._BASE[("x",)] = {"rows": []}
    monkeypatch.setattr(sync_child.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(OSError("no child here")))
    try:
        sync_child.call("sync", {})
    except Exception:
        pass
    assert not fe._BASE
