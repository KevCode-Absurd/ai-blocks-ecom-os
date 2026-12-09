"""Memory and thread caps on DuckDB connections (core/memory/warehouse.py), and the caches that must not grow."""

from __future__ import annotations

import duckdb
import pytest

from core.memory import warehouse as W


def _settings(con) -> tuple[str, int]:
    return con.execute("SELECT current_setting('memory_limit'), current_setting('threads')").fetchone()


def _db(tmp_path):
    p = tmp_path / "warehouse.duckdb"
    con = duckdb.connect(str(p))
    con.execute("CREATE TABLE t AS SELECT range AS a FROM range(1000)")
    con.close()
    return p


def test_caps_read_write_and_read_only(tmp_path):
    p = _db(tmp_path)
    rw = W.connect(p)
    lim, th = _settings(rw)
    assert th == W.THREADS and lim.startswith(("1.8", "1.9"))   # 2GB shown in GiB
    rw.close()
    ro = W.open_db(p, read_only=True)
    lim, th = _settings(ro)
    assert th == W.THREADS and lim.startswith(("953", "0.9"))
    tmp = ro.execute("SELECT current_setting('temp_directory')").fetchone()[0]
    assert "aib-duckdb" in tmp
    assert ro.execute("SELECT count(*) FROM t").fetchone()[0] == 1000
    ro.close()


def test_read_only_and_read_write_in_one_process_work_as_before(tmp_path):
    p = _db(tmp_path)
    # two readers share one database
    a, b = W.open_db(p, read_only=True), W.connect(p, read_only=True)
    assert a.execute("SELECT sum(a) FROM t").fetchone() == b.execute("SELECT sum(a) FROM t").fetchone()
    # a writer next to readers is refused by DuckDB, as with duckdb.connect itself
    with pytest.raises(duckdb.ConnectionException):
        W.open_db(p)
    a.close()
    b.close()
    # with a writer open, connect(read_only=True) still falls back to a writable connection
    w = W.open_db(p)
    r = W.connect(p, read_only=True)
    assert r.execute("SELECT count(*) FROM t").fetchone()[0] == 1000
    with pytest.raises(duckdb.ConnectionException):
        W.open_db(p, read_only=True)
    r.close()
    w.close()


def test_in_memory_and_config_pass_through(tmp_path):
    con = W.open_db()
    assert _settings(con)[1] == W.THREADS
    con.close()
    p = _db(tmp_path)
    con = W.open_db(p, read_only=True, config={"enable_external_access": False})
    assert con.execute("SELECT count(*) FROM t").fetchone()[0] == 1000
    con.close()


def test_api_cache_bytes_and_old_signatures():
    from core.console.bundle import ApiCache
    c = ApiCache(size=100, max_bytes=10)
    c.put(("a",), b"12345", c.gen)
    c.put(("b",), b"12345", c.gen)
    c.put(("c",), b"123", c.gen)            # over 10 bytes: the oldest goes
    assert c.get(("a",)) is None and c.get(("b",)) == b"12345" and c.nbytes == 8
    c.put(("big",), b"x" * 11, c.gen)       # bigger than the whole cache: not kept
    assert c.get(("big",)) is None
    c = ApiCache()
    c._sig["brand"] = (0.0, 0, ("s1",))
    c.put(("brand", "today", ("s1",)), (b"{}", None), c.gen)
    c._sig["brand"] = (0.0, 0, ("s2",))
    c.put(("brand", "stock", ("s1",)), (b"{}", None), c.gen)   # worked out on the old data: not kept
    assert c.get(("brand", "stock", ("s1",))) is None
    c.put(("brand", "stock", ("s2",)), (b"{}", None), c.gen)   # the new data: the old answers go
    assert c.get(("brand", "today", ("s1",))) is None and c.get(("brand", "stock", ("s2",))) == (b"{}", None)
    assert c.nbytes == 2


def test_embedder_keeps_a_matrix_with_the_same_lookups(tmp_path):
    import json

    from core.knowledge.embed import Embedder
    d = {"k1": [0.1, 0.2, 0.3], "k2": [1.0, 0.0, 0.5], "odd": [1, 2]}
    f = tmp_path / "emb.json"
    f.write_text(json.dumps(d), encoding="utf-8")
    e = Embedder(cache=f, key=None)
    assert dict(e.cache.items()) == d and len(e.cache) == 3 and "k1" in e.cache and "nope" not in e.cache
    assert e.cache["k2"] == [1.0, 0.0, 0.5]
    e.cache["k3"] = [0.0, 0.0, 1.0]
    assert Embedder(cache=f, key=None).cache.get("k3") is None   # new entries stay with this embedder
