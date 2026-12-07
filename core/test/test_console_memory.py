"""Console Memory screen (core/console/memory_screen.py) on a tmp brand whose memory.db is built through agent_memory's
own API: the overview (counts, candidates with evidence, filters, pages, episodes with outcomes), search, the history
chain, the working-memory preview (and that it does not count as use), every owner write going through agent_memory
with the facts.md mirror rewritten and the owner's facts.md edits applied first, and the HTTP routes in serve.py.
Never touches a real brand."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from datetime import date
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from core.console import memory_screen as ms
from core.memory import agent_memory as am

DONE = lambda pct: {"status": "done", "roas_before": 4.0, "roas_after": round(4.0 * (1 + pct / 100), 2),
                    "roas_change_pct": pct, "spend_before": 1000.0, "spend_after": 1300.0,
                    "purchases_before": 10.0, "purchases_after": 9.0, "promo_days": 0}


@pytest.fixture
def brand(tmp_path, monkeypatch):
    monkeypatch.setattr("core.knowledge.embed.api_key", lambda *a, **k: None)
    root = tmp_path / "clients" / "brand-x"
    (root / "memory").mkdir(parents=True)
    (root / "memory" / "instructions.md").write_text("# Standing instructions\n\nAsk before any raise over 20%.\n", encoding="utf-8")
    ids = {}
    ids["roas_old"] = am.remember_fact(root, "Break-even ROAS is 3.5", source="owner", kind="number",
                                       value={"metric": "target_roas", "value": 3.5}, valid_from="2026-10-01")["id"]
    ids["roas"] = am.remember_fact(root, "Break-even ROAS is 3.8", source="owner", kind="number",
                                   value={"metric": "target_roas", "value": 3.8}, valid_from="2026-11-01")["id"]
    ids["friday"] = am.remember_fact(root, "Never raise a budget on a Friday", source="owner", kind="constraint",
                                     valid_from="2026-11-02")["id"]
    ids["budget"] = am.remember_fact(root, "Campaign 'Prospecting' (111) daily budget is XYZ 1,300", source="meta_change",
                                     subject="111", kind="number", value={"metric": "daily_budget", "value": 1300},
                                     valid_from="2026-11-10", by="Pat Buyer")["id"]
    e1 = am.record_episode(root, key="t:1", date="2026-11-10", what="Pat Buyer raised the daily budget of campaign "
                           "'Prospecting' from XYZ 1,000 to XYZ 1,300 (+30%)", source="meta_change", entities=["111"],
                           level="campaign", campaign_id="111", action="budget_up", change_pct=30.0, who="Pat Buyer",
                           situation="budget up big raise over 20% budget campaign Prospecting",
                           outcome={"1": DONE(-12.0), "3": DONE(-20.0), "7": DONE(5.0)})["id"]
    e2 = am.record_episode(root, key="t:2", date="2026-11-12", what="The agent proposed pause on 'Retargeting'; rejected by owner",
                           source="ledger", kind="proposal", entities=["222"], why="too fast before the sale",
                           situation="pause campaign Retargeting rejected")["id"]
    ids["e1"], ids["e2"] = e1, e2
    ids["cand"] = am.remember_fact(root, "In this account, budget raises over 20% were followed by ROAS that fell",
                                   source="reflect", kind="pattern", value={"metric": "pattern:test:drop", "value": [3, 4]},
                                   evidence=[f"E{e1}", "ticket:T-9"], valid_from="2026-11-20", confidence=0.75)["id"]
    con = am.connect(root)
    am.write_mirror(con, root, "2026-11-20")      # the mirror exists, as after a nightly reflect
    con.commit()
    con.close()
    return root, ids


def _fact(root, fid):
    con = am.connect(root)
    try:
        return dict(con.execute("SELECT * FROM facts WHERE id=?", (fid,)).fetchone())
    finally:
        con.close()


def test_overview_counts_candidates_facts_and_episodes(brand):
    root, ids = brand
    d = ms.overview(root)
    assert d["exists"] and d["counts"]["facts_active"] == 3 and d["counts"]["candidates"] == 1
    assert d["counts"]["facts_superseded_total"] == 1 and d["counts"]["episodes"] == 2 and d["counts"]["episodes_with_outcomes"] == 1
    c = d["candidates"][0]
    assert c["id"] == ids["cand"] and c["source_label"] == "Nightly review" and c["kind_label"] == "Pattern"
    ev = {x["ref"]: x for x in c["evidence_read"]}
    assert ev[f"E{ids['e1']}"]["type"] == "episode" and ev[f"E{ids['e1']}"]["outcome"]["3"]["tone"] == "neg"
    assert ev["ticket:T-9"]["type"] == "ref"
    rows = {f["id"]: f for f in d["facts"]["rows"]}
    assert set(rows) == {ids["roas"], ids["friday"], ids["budget"]}           # active only: no candidate, no old version
    assert rows[ids["roas"]]["replaced"] == 1 and rows[ids["roas"]]["since"] == "2026-11-01"
    assert rows[ids["budget"]]["subject"]["group"] == "entity" and rows[ids["budget"]]["source_label"] == "Meta change"
    assert rows[ids["friday"]]["subject"]["label"] == "The account" and rows[ids["friday"]]["kind_label"] == "Rule"
    assert {k["id"] for k in d["filters"]["kinds"]} == {"number", "constraint"}
    assert {s["id"] for s in d["filters"]["sources"]} == {"owner", "meta_change"}
    e = d["episodes"]["rows"]
    assert [x["id"] for x in e] == [ids["e2"], ids["e1"]]                      # newest first
    o = e[1]["outcome"]
    assert (o["1"]["tone"], o["3"]["tone"], o["7"]["tone"]) == ("neg", "neg", "pos")
    assert e[0]["outcome"]["1"]["status"] == "not due yet" and e[0]["why"] == "too fast before the sale"
    assert ms.overview(root, counts="1") == {"exists": True, "counts": am.counts(am.connect(root))}


def test_overview_filters_and_pages(brand):
    root, ids = brand
    assert [f["id"] for f in ms.overview(root, kind="constraint")["facts"]["rows"]] == [ids["friday"]]
    assert [f["id"] for f in ms.overview(root, source="meta_change")["facts"]["rows"]] == [ids["budget"]]
    assert [f["id"] for f in ms.overview(root, subject="entity")["facts"]["rows"]] == [ids["budget"]]
    assert {f["id"] for f in ms.overview(root, subject="account")["facts"]["rows"]} == {ids["roas"], ids["friday"]}
    p1, p2 = ms.overview(root, limit=2), ms.overview(root, limit=2, offset=2)
    assert p1["facts"]["total"] == 3 and len(p1["facts"]["rows"]) == 2 and len(p2["facts"]["rows"]) == 1
    assert len(ms.overview(root, eps_limit=1)["episodes"]["rows"]) == 1
    assert [x["id"] for x in ms.overview(root, episode_kind="proposal")["episodes"]["rows"]] == [ids["e2"]]
    with pytest.raises(ValueError):
        ms.overview(root, kind="nonsense")


def test_no_memory_yet_creates_nothing(tmp_path):
    root = tmp_path / "clients" / "new-brand"
    root.mkdir(parents=True)
    d = ms.overview(root)
    assert d["exists"] is False and "backfill" in d["hint"] and d["counts"]["facts_active"] == 0
    assert ms.search(root, "budget") == {"q": "budget", "facts": [], "episodes": []}
    assert ms.preview(root, situation="raise budget")["text"] == ""
    assert not am.db_path(root).exists()


def test_search_and_history(brand):
    root, ids = brand
    r = ms.search(root, "break-even ROAS")
    assert {f["id"] for f in r["facts"]} >= {ids["roas"], ids["roas_old"]}    # old versions too, with their status
    assert {f["id"]: f["status"] for f in r["facts"]}[ids["roas_old"]] == "superseded"
    assert [e["id"] for e in ms.search(root, "Retargeting")["episodes"]] == [ids["e2"]]
    assert ms.search(root, "ROAS", kind="constraint")["facts"] == []
    h = ms.fact_history(root, ids["roas_old"])
    assert [x["id"] for x in h["chain"]] == [ids["roas_old"], ids["roas"]] and h["current"] == ids["roas"]
    assert h["chain"][0]["until"] == "2026-11-01"
    with pytest.raises(ValueError):
        ms.fact_history(root, 9999)


def test_preview_is_working_memory_and_not_a_use(brand):
    root, ids = brand
    before = _fact(root, ids["budget"])
    r = ms.preview(root, entity="111", situation="raise budget 25% on Prospecting")
    want = am.working_memory(root, entities=["111"], situation="raise budget 25% on Prospecting")
    assert r["text"] == want and r["entities"] == ["111"] and r["chars"] == len(want)
    assert "Ask before any raise over 20%." in r["text"] and f"[F{ids['budget']} | meta_change" in r["text"]
    assert f"[E{ids['e1']} |" in r["text"] and r["sections"][0].startswith("Core memory")
    # working_memory() above was a real read (+1); the preview itself left the count alone
    assert _fact(root, ids["budget"])["use_count"] == before["use_count"] + 1
    ms.preview(root, entity="111", situation="raise budget 25% on Prospecting")
    assert _fact(root, ids["budget"])["use_count"] == before["use_count"] + 1


def test_confirm_and_reject_go_through_agent_memory_and_mirror(brand):
    root, ids = brand
    r = ms.write(root, "confirm", {"id": ids["cand"]})
    f = _fact(root, ids["cand"])
    assert r["ok"] and f["status"] == "active" and json.loads(f["flags"])["active_by"] == ms.BY
    md = (root / "memory" / "facts.md").read_text(encoding="utf-8")
    assert f"- [F{ids['cand']}]" in md and f"- [ ] [F{ids['cand']}]" not in md   # the mirror follows
    with pytest.raises(ValueError):
        ms.write(root, "confirm", {"id": ids["cand"]})                          # not a candidate any more
    c2 = am.remember_fact(root, "Diamond prospecting needs 3 days before a read", source="run", kind="pattern")["id"]
    ms.write(root, "reject", {"id": c2, "why": "not true for us"})
    f = _fact(root, c2)
    assert f["status"] == "rejected" and json.loads(f["flags"]) == {"rejected_by": ms.BY, "why": "not true for us"}
    assert f"[F{c2}]" not in (root / "memory" / "facts.md").read_text(encoding="utf-8")


def test_retire_edit_add(brand):
    root, ids = brand
    ms.write(root, "retire", {"id": ids["friday"], "why": "we sell on Fridays now"})
    f = _fact(root, ids["friday"])
    assert f["status"] == "retired" and f["valid_to"] == date.today().isoformat()
    r = ms.write(root, "edit", {"id": f"F{ids['roas']}", "statement": "Break-even ROAS is 4.1"})
    new, old = _fact(root, r["id"]), _fact(root, ids["roas"])
    assert old["status"] == "superseded" and old["superseded_by"] == r["id"]
    assert new["source"] == "owner" and new["source_by"] == ms.BY and json.loads(new["value"])["value"] == 4.1
    assert [x["id"] for x in ms.fact_history(root, ids["roas_old"])["chain"]] == [ids["roas_old"], ids["roas"], r["id"]]
    a = ms.write(root, "add", {"statement": "Never run a sale without asking me first", "kind": "constraint"})
    f = _fact(root, a["id"])
    assert a["decision"] == "add" and f["status"] == "active" and f["source"] == "owner" and f["source_by"] == ms.BY
    assert f["subject"] == "account"
    s = ms.write(root, "add", {"statement": "Keep campaign 111 on manual bids", "subject": "111"})
    assert _fact(root, s["id"])["subject"] == "111" and _fact(root, s["id"])["kind"] in am.KINDS
    md = (root / "memory" / "facts.md").read_text(encoding="utf-8")
    assert "Never run a sale without asking me first" in md and "Break-even ROAS is 4.1" in md
    for bad in (("edit", {"id": ids["roas"], "statement": "x"}),        # superseded: edit the current one
                ("edit", {"id": r["id"], "statement": ""}), ("add", {"statement": " "}), ("retire", {}),
                ("delete", {"id": 1})):
        with pytest.raises(ValueError):
            ms.write(root, *bad)


def test_owner_edit_in_facts_md_wins_before_a_console_write(brand):
    root, ids = brand
    p = root / "memory" / "facts.md"
    text = p.read_text(encoding="utf-8").replace("Never raise a budget on a Friday", "Never raise a budget on a Friday or Saturday")
    p.write_text(text, encoding="utf-8")
    r = ms.write(root, "confirm", {"id": ids["cand"]})
    assert r["owner_edits"]["imported"] and r["owner_edits"]["edited"] == 1
    assert _fact(root, ids["friday"])["status"] == "superseded"
    active = [f["statement"] for f in ms.overview(root)["facts"]["rows"]]
    assert "Never raise a budget on a Friday or Saturday" in active


def test_http_routes(brand, monkeypatch):
    root, ids = brand
    from core.console import serve as sv

    captured = {}

    class Srv(ThreadingHTTPServer):
        def __init__(self, addr, handler):
            super().__init__(("127.0.0.1", 0), handler)
            captured["srv"] = self

        def serve_forever(self, *a, **k):
            threading.Thread(target=super().serve_forever, daemon=True).start()

    monkeypatch.setattr(sv, "ThreadingHTTPServer", Srv)
    sv.serve(root, 0)
    srv = captured["srv"]
    base = f"http://127.0.0.1:{srv.server_address[1]}/api/"

    def call(path, body=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="GET" if body is None else "POST")
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    try:
        s, d = call("memory?kind=number")
        assert s == 200 and {f["kind"] for f in d["facts"]["rows"]} == {"number"}
        assert call("memory/search?q=Retargeting")[1]["episodes"][0]["id"] == ids["e2"]
        assert [x["id"] for x in call(f"memory/fact/{ids['roas']}/history")[1]["chain"]] == [ids["roas_old"], ids["roas"]]
        s, d = call("memory/preview?entity=111&situation=raise%20budget")
        assert s == 200 and d["text"].startswith("## Core memory")
        assert call("memory/nothing")[0] == 404
        assert call("memory/fact/9999/history")[0] == 400
        s, d = call("memory/confirm", {"id": ids["cand"]})
        assert s == 200 and d["fact"]["status"] == "active"
        assert call("memory/confirm", {"id": ids["cand"]})[0] == 400
        assert call("memory/wipe", {"id": ids["cand"]})[0] == 400
    finally:
        srv.shutdown()
        srv.server_close()


def test_screen_is_on_the_rail_and_loaded():
    ui = Path(ms.__file__).with_name("ui")
    lib = (ui / "lib.js").read_text(encoding="utf-8")
    order = lib[lib.index("const ORDER = ["):].split("]", 1)[0]
    assert '"memory", "learn"' in order
    html = (ui / "index.html").read_text(encoding="utf-8")
    assert 'href="screens/memory.css"' in html and 'src="screens/memory.js"' in html
    js = (ui / "screens" / "memory.js").read_text(encoding="utf-8")
    for words in ("Facts the agent knows", "Things that happened", "Waiting for you", "What the agent will read"):
        assert words in js
    assert "innerHTML" not in js
