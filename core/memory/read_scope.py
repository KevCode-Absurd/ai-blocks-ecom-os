"""One shared read-only warehouse handle per console GET, for every module (no duckdb import here: it stays cheap).

Opening warehouse.duckdb costs 50-80 ms on a big brand, but DuckDB reuses a database that is already open in this
process. core/console/api.py's read_scope sets REQ.anchors = {} around one GET; the first `ro(path)` of a warehouse in
that GET also opens an anchor connection, and every later `ro(path)` opens in well under a millisecond. Each caller
still gets its own connection, and the anchors close when the GET ends, so a sync or the daily run can write.
Outside a GET (scripts, tests, jobs) `ro(path)` is a plain read-only connect.
"""

from __future__ import annotations

import threading
from pathlib import Path

REQ = threading.local()
# Seconds a shared answer may be reused across GETs, per kind. 0 (off) outside the console server, which turns them on
# (core/console/serve.py make_server). Kept here because this module is already loaded when the server starts.
SHARED_TTL: dict[str, float] = {}


def ro(path: str | Path):
    """A read-only connection to the warehouse at `path`, cheap after the first one inside a console GET."""
    from core.memory.warehouse import connect
    path = Path(path)
    anchors = getattr(REQ, "anchors", None)
    if anchors is not None:
        key = str(path.resolve())
        if key not in anchors:
            anchors[key] = connect(path, read_only=True)
    return connect(path, read_only=True)
