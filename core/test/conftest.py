"""Test-wide settings: no test ever calls a real model to write copy (core/engine/ai_writer.py).

Tests that cover AI writing inject writer= / checker= callables instead.

Also the brand wall helper `name_hits(text)`: which client names a text carries. The names are kept in ROT13, so
the tests that guard the wall never spell a client's name out (a search for the name finds nothing here); the
client folders on this machine (and the brand names in their brand_brain.json) are added at run time."""

import codecs
import functools
import json
import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("ECOMOS_AI_OFF", "1")
os.environ.setdefault("ECOMOS_PDF_OFF", "1")
os.environ.setdefault("AIB_DESKTOP_VARIANT", "os")   # desktop tests pin one app; test_desktop_town.py checks the choice itself   # no test starts a browser to print a PDF (core/engine/account_history.py)

REPO = Path(__file__).resolve().parents[2]

# client brand names, lowercased, in ROT13
CLIENT_NAMES = frozenset(codecs.decode(n, "rot13") for n in ("truan", "crnpu ohpxrg"))
# also banned in the setup bank, skills and lessons (test_intake.py): the owner's first name and a client's first
# word on its own
SETUP_NAMES = CLIENT_NAMES | {codecs.decode(n, "rot13") for n in ("xriva", "crnpu")}


@functools.lru_cache(maxsize=1)
def local_client_names() -> frozenset[str]:
    """Client folder names and brand names on this machine (lowercased, words joined by one space), example-brand
    aside."""
    out = set()
    clients = REPO / "clients"
    for d in sorted(clients.iterdir()) if clients.is_dir() else []:
        if not d.is_dir() or d.name == "example-brand":
            continue
        out.add(d.name)
        bb = d / "brand_brain.json"
        if bb.is_file():
            try:
                data = json.loads(bb.read_text(encoding="utf-8"))
            except ValueError:
                continue
            n = (data.get("identity") or data).get("name") if isinstance(data, dict) else None
            if isinstance(n, str):
                out.add(n)
    return frozenset(w for w in (" ".join(re.findall(r"[a-z0-9]+", n.lower())) for n in out) if len(w) > 2)


def name_hits(text: str, names: frozenset = CLIENT_NAMES) -> list[str]:
    """Client names in `text` (case aside), also inside a longer word such as a domain, and with the words joined
    by a hyphen, an underscore or nothing. Names come back in ROT13 so a failure does not print them either."""
    low = text.lower()
    hits = set()
    for n in names | local_client_names():
        if any(v in low for v in {n, n.replace(" ", "-"), n.replace(" ", "_"), n.replace(" ", "")}):
            hits.add(codecs.encode(n, "rot13"))
    return sorted(hits)


@pytest.fixture(autouse=True)
def _no_shared_coherence_summary():
    """A test that starts the console server turns on the shared cross-desk summary for the whole process
    (core/memory/read_scope.py SHARED_TTL). Each test ends with it off and empty, so no test sees another's copy."""
    yield
    import sys
    from core.memory.read_scope import SHARED_TTL
    SHARED_TTL.clear()
    coh = sys.modules.get("core.engine.coherence")
    if coh is not None:
        coh.clear_summary_memo()


@pytest.fixture(autouse=True)
def _no_shared_founder_base():
    """The founder engine keeps one shared per-order base for a few minutes (core/engine/founder.py _BASE). Each test
    ends with it empty, so no test reads another's."""
    yield
    import sys
    fe = sys.modules.get("core.engine.founder")
    if fe is not None:
        fe.clear_base()
