"""Agent memory (core/memory/agent_memory.py): add / supersede / noop / retire, candidates against owner facts, the
working-memory order and budget, backfill idempotency, outcomes, pattern promotion, the markdown round-trip, FTS
search, and no embeddings key. Synthetic brands with tiny DuckDB fixtures only."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest

from core.memory import agent_memory as am
from core.memory import warehouse
from core.memory.episodic_ledger import append_event

D0 = date(2026, 10, 1)
CAMP, CAMP2 = "1000000001", "1000000002"


def _daily(con, eid, days, spend, roas, level="campaign"):
    for i, d in enumerate(days):
        s, r = spend(i, d), roas(i, d)
        con.execute("INSERT INTO meta_daily_insights (date, level, entity_id, entity_name, campaign_id, attribution_setting, "
                    "spend, purchases, purchase_value) VALUES (?, ?, ?, ?, ?, '7d_click', ?, ?, ?)",
                    [d, level, eid, f"Test campaign {eid[-1]}", eid, s, round(s * r / 1000, 2), s * r])


def _act(con, key, ts, et, oid, name, old, new, actor="Pat Buyer", change="composite_data"):
    con.execute("INSERT INTO meta_activity_log VALUES (?, ?, ?, NULL, ?, 'Power Editor', ?, ?, NULL, ?, ?, ?, NULL)",
                [key, ts, et, actor, oid, name, change, old, new])


@pytest.fixture
def brand(tmp_path, monkeypatch):
    """A brand with 60 days of campaign data and four budget raises over 20% that each cut ROAS for 3 days."""
    monkeypatch.setattr("core.knowledge.embed.api_key", lambda *a, **k: None)
    # The ledger stamps events with the real clock; pin it so the test reads the same on any day (it broke on 2 Dec
    # 2026, when the owner's rejection landed after the fixed today=2026-12-01 used below).
    import core.memory.episodic_ledger as _ledger

    class _FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 20, 10, 0, tzinfo=tz)

    monkeypatch.setattr(_ledger, "datetime", _FixedClock)
    root = tmp_path / "brand-x"
    root.mkdir()
    con = warehouse.connect(root / "warehouse.duckdb")
    warehouse.init_schema(con)
    days = [D0 + timedelta(days=i) for i in range(60)]
    raises = [D0 + timedelta(days=d) for d in (10, 20, 30, 40)]
    dip = {r + timedelta(days=k) for r in raises for k in (1, 2, 3)}
    _daily(con, CAMP, days, lambda i, d: 1000.0, lambda i, d: 2.0 if d in dip else 4.0)
    _daily(con, CAMP2, days, lambda i, d: 500.0, lambda i, d: 3.0)
    _act(con, "a0", datetime(2026, 9, 30, 10, 0), "Campaign created", CAMP, "Prospecting", None, "1000.0 XYZ Per day")
    b = 1000
    for n, r in enumerate(raises):
        _act(con, f"b{n}", datetime(r.year, r.month, r.day, 11, 0), "Campaign budget updated", CAMP, "Prospecting",
             f"{b}.0 XYZ Per day", f"{int(b * 1.3)}.0 XYZ Per day")
        b = int(b * 1.3)
    _act(con, "s1", datetime(2026, 10, 15, 9, 0), "Campaign status updated", CAMP2, "Retargeting", "Active", "Pending Process",
         change="run_status")
    _act(con, "s2", datetime(2026, 10, 15, 9, 0), "Campaign status updated", CAMP2, "Retargeting", "Pending Process", "Inactive",
         change="run_status")
    append_event(con, ticket_id="T-1", event_type="proposed", actor="agent",
                 payload={"action": "scale", "entity_id": CAMP2, "entity_name": "Retargeting", "level": "campaign",
                          "current_daily_budget": 500, "proposed_daily_budget": 600, "why": "ROAS above target for 14 days"})
    append_event(con, ticket_id="T-1", event_type="rejected", actor="owner", payload={"why": "too fast before the sale"})
    con.close()
    return root


def test_add_then_supersede_keeps_history(tmp_path):
    a = am.remember_fact(tmp_path, "Break-even ROAS is 3.5", source="owner", kind="number", valid_from="2026-10-01")
    b = am.remember_fact(tmp_path, "Break-even ROAS is 3.8", source="owner", kind="number", valid_from="2026-11-01")
    assert a["decision"] == "add" and b["decision"] == "supersede" and b["old"] == a["id"]
    h = am.history(tmp_path, b["id"])
    assert [x["id"] for x in h] == [a["id"], b["id"]]
    assert h[0]["valid_to"] == "2026-11-01" and h[0]["superseded_by"] == b["id"] and h[0]["status"] == "superseded"
    assert am.history(tmp_path, a["id"]) == h
    # a metric slot: same value = noop, a new value supersedes
    s1 = am.remember_fact(tmp_path, "Daily budget is 900", source="meta_change", subject="77", kind="number",
                          value={"metric": "daily_budget", "value": 900})
    assert am.remember_fact(tmp_path, "Budget per day: 900", source="meta_change", subject="77", kind="number",
                            value={"metric": "daily_budget", "value": 900})["decision"] == "noop"
    s2 = am.remember_fact(tmp_path, "Daily budget is 1200", source="meta_change", subject="77", kind="number",
                          value={"metric": "daily_budget", "value": 1200})
    assert s2["decision"] == "supersede" and s2["old"] == s1["id"]


def test_noop_on_duplicate_and_retire_and_source_required(tmp_path):
    a = am.remember_fact(tmp_path, "The owner never raises budgets on Fridays.", source="owner", kind="constraint")
    b = am.remember_fact(tmp_path, "the owner never raises budgets on fridays", source="owner", kind="constraint")
    assert b == {"decision": "noop", "id": a["id"], "old": None}
    k1 = am.remember_fact(tmp_path, "Something keyed", source="owner", key="note:x.md")
    assert am.remember_fact(tmp_path, "Something keyed, edited", source="owner", key="note:x.md")["decision"] == "noop"
    assert k1["decision"] == "add"
    r = am.remember_fact(tmp_path, "No longer: the owner never raises budgets on Fridays", source="owner", kind="constraint")
    assert r["decision"] == "retire" and r["id"] == a["id"]
    with pytest.raises(ValueError):
        am.remember_fact(tmp_path, "unsourced", source="")


def test_candidate_versus_owner_fact(tmp_path):
    own = am.remember_fact(tmp_path, "Raise budgets by at most 20% at a time", source="owner", kind="constraint")
    run = am.remember_fact(tmp_path, "Raise budgets by at most 30% at a time", source="run", kind="constraint")
    con = am.connect(tmp_path)
    o, c = (con.execute("SELECT * FROM facts WHERE id=?", (i,)).fetchone() for i in (own["id"], run["id"]))
    assert run["decision"] == "add" and o["status"] == "active" and o["valid_to"] is None
    assert c["status"] == "candidate" and json.loads(c["flags"])["conflicts_with"] == own["id"]
    con.close()
    # the run cannot make itself active; the owner confirms it
    assert am.remember_fact(tmp_path, "COD orders are 40% of orders", source="run", status="active",
                            kind="number")["decision"] == "add"
    cid = am.search(tmp_path, "COD orders")[0]["id"]
    con = am.connect(tmp_path)
    assert con.execute("SELECT status FROM facts WHERE id=?", (cid,)).fetchone()[0] == "candidate"
    con.close()
    assert am.confirm(tmp_path, cid)["status"] == "active"
    # an owner statement replaces a run's candidate on the same point
    x = am.remember_fact(tmp_path, "Stock of the hero ring runs out every December", source="run", kind="constraint")
    y = am.remember_fact(tmp_path, "Stock of the hero ring runs out every January", source="owner", kind="constraint")
    assert y["decision"] == "supersede" and y["old"] == x["id"]
    with pytest.raises(ValueError):
        am.reject(tmp_path, y["id"])          # only candidates are rejected


def test_working_memory_order_budget_and_validity(tmp_path, monkeypatch):
    monkeypatch.setattr("core.knowledge.embed.api_key", lambda *a, **k: None)
    am.remember_fact(tmp_path, "Old target ROAS is 3", source="owner", kind="number", valid_from="2026-01-01",
                     value={"metric": "target_roas", "value": 3})
    am.remember_fact(tmp_path, "Target ROAS is 4", source="owner", kind="number", valid_from="2026-06-01",
                     value={"metric": "target_roas", "value": 4})
    am.remember_fact(tmp_path, "This campaign feeds retargeting; judge it on the whole account", source="owner",
                     subject=CAMP, kind="preference", valid_from="2026-03-01")
    am.remember_fact(tmp_path, "A future rule", source="owner", kind="constraint", valid_from="2027-01-01")
    am.record_episode(tmp_path, key="e1", date="2026-05-01", what="Pat raised the budget of 'Prospecting' by 30%",
                      source="meta_change", entities=[CAMP], action="budget_up", situation="budget raise prospecting",
                      outcome={"3": {"status": "done", "spend_before": 1000, "spend_after": 1300, "purchases_before": 12,
                                     "purchases_after": 9, "roas_before": 4.0, "roas_after": 2.5, "roas_change_pct": -37.5}})
    wm = am.working_memory(tmp_path, entities=[CAMP], situation="raise budget on prospecting", today="2026-07-01",
                           cards=False)
    core, facts, eps = (wm.index(h) for h in ("## Core memory", "## Facts valid today", "## Similar past episodes"))
    assert core < facts < eps
    assert wm.index("feeds retargeting") < wm.index("Target ROAS is 4")          # the entity first, then the account
    assert "Target ROAS is 4" in wm and "until 2026-06-01: Old target ROAS is 3" in wm   # history shown, not as a fact
    assert "- [F1 " not in wm and "A future rule" not in wm                     # superseded and not-yet-valid left out
    assert "ROAS 4.00 -> 2.50 (-38%)" in wm and "| owner | since" in wm and "| meta_change | 2026-05-01" in wm
    short = am.working_memory(tmp_path, entities=[CAMP], situation="raise budget", today="2026-07-01", cards=False,
                              budget_chars=len(wm.split("## Facts")[0]) + 150)
    assert len(short) <= len(wm.split("## Facts")[0]) + 150 and "## Core memory" in short
    assert "## Similar past episodes" not in short
    con = am.connect(tmp_path)
    assert con.execute("SELECT MAX(use_count) FROM facts").fetchone()[0] >= 1
    con.close()


def test_backfill_is_idempotent_and_computes_outcomes(brand):
    r1 = am.backfill(brand)
    r2 = am.backfill(brand)
    assert r1["episodes_added"] >= 7 and r2["episodes_added"] == 0 and r2["facts_added"] == 0
    assert r1["episodes"] == r2["episodes"] and r1["facts_active"] == r2["facts_active"]
    con = am.connect(brand)
    rows = con.execute("SELECT * FROM episodes WHERE action='budget_up' ORDER BY date").fetchall()
    assert len(rows) == 4 and all(abs(r["change_pct"] - 30) < 0.2 for r in rows)
    o = json.loads(rows[0]["outcome"])
    assert o["3"]["roas_before"] == 4.0 and o["3"]["roas_after"] == 2.0 and o["3"]["roas_change_pct"] == -50.0
    assert o["7"]["spend_before"] == 1000.0 and o["1"]["roas_after"] == 2.0
    pause = con.execute("SELECT * FROM episodes WHERE action='pause'").fetchall()
    assert len(pause) == 1 and pause[0]["who"] == "Pat Buyer" and pause[0]["date"] == "2026-10-15"   # Pending Process folded
    led = con.execute("SELECT * FROM episodes WHERE key='ledger:T-1'").fetchone()
    assert "rejected by owner" in led["what"] and led["why"] == "too fast before the sale" and led["change_pct"] == 20.0
    # budget facts form one chain per campaign; only the last is valid
    cur = con.execute("SELECT * FROM facts WHERE subject=? AND status='active'", (CAMP,)).fetchall()
    assert len(cur) == 1 and json.loads(cur[0]["value"])["value"] == 2856
    assert len(am.history(brand, cur[0]["id"])) == 5
    cand = con.execute("SELECT * FROM facts WHERE status='candidate'").fetchall()
    assert any("too fast before the sale" in c["statement"] for c in cand)     # a rejection reason waits as a candidate
    con.close()


def test_outcomes_wait_until_due(tmp_path):
    con = warehouse.connect(tmp_path / "warehouse.duckdb")
    warehouse.init_schema(con)
    days = [D0 + timedelta(days=i) for i in range(12)]
    _daily(con, CAMP, days, lambda i, d: 100.0 * (2 if i > 10 else 1), lambda i, d: 3.0)
    con.close()
    am.record_episode(tmp_path, key="x", date=D0 + timedelta(days=9), what="raise", source="meta_change",
                      outcome_level="campaign", outcome_ids=[CAMP])
    mem = am.connect(tmp_path)
    w = am._warehouse(tmp_path)
    n = am.fill_outcomes(mem, am.Daily(w))
    w.close()
    o = json.loads(mem.execute("SELECT outcome FROM episodes").fetchone()[0])
    assert n == 1 and set(o) == {"1"} and o["1"]["spend_before"] == 100.0 and o["1"]["spend_after"] == 100.0
    mem.close()


def test_reflect_promotes_pattern_and_mirror_round_trip(brand):
    am.backfill(brand)
    r = am.reflect(brand, today="2026-12-01")
    pats = [p for p in r["patterns"] if p["pattern"] == "pattern:budget_raise_over_20:drop"]
    assert pats and pats[0]["hits"] == 4 and pats[0]["of"] == 4
    con = am.connect(brand)
    f = con.execute("SELECT * FROM facts WHERE id=?", (pats[0]["id"],)).fetchone()
    assert f["status"] == "candidate" and f["source"] == "reflect" and "4 of 4" in f["statement"]
    con.close()
    assert am.reflect(brand, today="2026-12-01")["patterns"][0]["decision"] == "noop"     # no second copy
    md = brand / "memory" / "facts.md"
    text = md.read_text(encoding="utf-8")
    assert "## Active" in text and "## Candidates" in text and (brand / "memory" / "episodes.md").exists()
    # the owner edits a fact, confirms the pattern, deletes a rejection candidate and adds a line
    con = am.connect(brand)
    goal = con.execute("SELECT id, statement FROM facts WHERE subject=? AND status='active'", (CAMP,)).fetchone()
    rej = con.execute("SELECT id FROM facts WHERE status='candidate' AND statement LIKE '%too fast%'").fetchone()[0]
    con.close()
    lines = []
    for ln in text.splitlines():
        if ln.startswith(f"- [F{goal['id']}] "):
            ln = f"- [F{goal['id']}] Campaign Prospecting daily budget is 4000 | owner"
        if f"[F{pats[0]['id']}]" in ln:
            ln = ln.replace("- [ ] ", "- [x] ")
        if f"[F{rej}]" in ln:
            continue
        lines.append(ln)
        if ln == "## Active":
            lines += ["", "- Never pause a campaign on its launch day"]
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    r = am.reflect(brand, today="2026-12-02")
    assert r["owner_edits"]["imported"] and r["owner_edits"]["edited"] == 1 and r["owner_edits"]["added"] == 1
    assert r["owner_edits"]["confirmed"] == 1 and r["owner_edits"]["rejected"] == 1
    con = am.connect(brand)
    now = con.execute("SELECT * FROM facts WHERE subject=? AND status='active'", (CAMP,)).fetchone()
    assert "4000" in now["statement"] and now["source"] == "owner"                   # the owner's edit wins
    assert con.execute("SELECT status FROM facts WHERE id=?", (pats[0]["id"],)).fetchone()[0] == "active"
    assert con.execute("SELECT status FROM facts WHERE id=?", (rej,)).fetchone()[0] == "rejected"
    con.close()
    assert "4000" in md.read_text(encoding="utf-8")
    assert am.reflect(brand, today="2026-12-02")["owner_edits"] == {"imported": False}   # no edit since the mirror
    # the data now disagrees with the owner's 4000: flagged, not changed
    assert r["contradicted"] >= 1


def test_reflect_merges_and_expires(tmp_path):
    con = am.connect(tmp_path)
    for i in (1, 2):
        con.execute("INSERT INTO facts(statement, norm, subject, kind, valid_from, status, source, created_at, updated_at) "
                    "VALUES ('Owner wants weekly reports on Monday', 'x', 'account', 'preference', '2026-01-01', 'active', "
                    "'owner', '2026-01-01', '2026-01-01')")
    con.commit()
    con.close()
    am.remember_fact(tmp_path, "Weekends sell less than weekdays", source="run", kind="pattern")
    con = am.connect(tmp_path)
    con.execute("UPDATE facts SET created_at='2026-01-01T00:00:00' WHERE status='candidate'")
    con.commit()
    con.close()
    r = am.reflect(tmp_path, today="2026-03-01")
    assert r["merged"] == 1 and r["candidates_retired"] == 1


def test_fts_search_and_no_embeddings_key(brand, monkeypatch):
    am.backfill(brand)
    hits = am.search(brand, "budget prospecting")
    assert hits and {h["type"] for h in hits} == {"fact", "episode"}
    assert am.search(brand, "zebra unicorn") == [] and am.search(brand, "") == []
    assert am._embedder(brand, None) is None                     # no key: FTS alone
    wm = am.working_memory(brand, entities=[CAMP2], situation="scale retargeting budget", today="2026-12-01")
    assert "too fast before the sale" in wm and "## Similar past episodes" in wm


def test_worker_question_uses_working_memory(tmp_path, monkeypatch):
    monkeypatch.setattr("core.knowledge.embed.api_key", lambda *a, **k: None)
    from core.alwayson import worker
    am.remember_fact(tmp_path, "Owner prefers small daily raises", source="owner")
    t = worker.working_memory(tmp_path, f"Should we raise {CAMP}?")
    assert "## Core memory" in t and "Owner prefers small daily raises" in t
    worker.h_note(tmp_path, [{"payload": json.dumps({"text": f"Campaign {CAMP} is the brand's evergreen prospecting"})}], {})
    con = am.connect(tmp_path)
    r = con.execute("SELECT * FROM facts WHERE subject=?", (CAMP,)).fetchone()
    assert r["status"] == "active" and r["source"] == "owner" and any((tmp_path / "memory" / "notes").glob("*.md"))
    con.close()


def test_keyed_noop_stays_noop_and_slots_do_not_mix(tmp_path):
    kw = dict(source="meta_change", subject="77", kind="number")
    am.remember_fact(tmp_path, "Budget is 100", value={"metric": "daily_budget", "value": 100}, key="k1", valid_from="2026-01-01", **kw)
    assert am.remember_fact(tmp_path, "Budget is 100", value={"metric": "daily_budget", "value": 100}, key="k2",
                            valid_from="2026-01-02", **kw)["decision"] == "noop"
    am.remember_fact(tmp_path, "Budget is 200", value={"metric": "daily_budget", "value": 200}, key="k3", valid_from="2026-02-01", **kw)
    assert am.remember_fact(tmp_path, "Budget is 100", value={"metric": "daily_budget", "value": 100}, key="k2",
                            valid_from="2026-01-02", **kw)["decision"] == "noop"          # a rerun adds nothing
    a = am.remember_fact(tmp_path, "Raises were followed by lower ROAS in 5 of 8 cases", source="reflect", kind="pattern",
                         value={"metric": "pattern:raise:drop", "value": [5, 8]})
    b = am.remember_fact(tmp_path, "Cuts were followed by lower ROAS in 5 of 8 cases", source="reflect", kind="pattern",
                         value={"metric": "pattern:cut:drop", "value": [5, 8]})
    assert a["decision"] == b["decision"] == "add"


def test_init_adds_reflect_before_daily_run():
    from core.alwayson import __main__ as cli
    assert cli._before("07:00", 15) == "06:45" and cli._before("00:05", 15) == "23:50"


def test_memory_bench_build_and_score(brand):
    from core.eval import memory_bench as mb
    am.backfill(brand)
    am.reflect(brand, today="2026-12-01")
    r = mb.build(brand, today="2026-12-01")
    doc = json.loads(open(r["path"], encoding="utf-8").read())
    qs = doc["questions"]
    types = {q["type"] for q in qs}
    assert {"current_value", "superseded_value", "episode_outcome", "not_in_memory"} <= types
    assert sum(q["type"] == "not_in_memory" for q in qs) == 5
    cur = next(q for q in qs if q["type"] == "current_value" and q["entities"] == [CAMP])
    assert cur["expected"]["value"] == 2856 and "2,856" in cur["context_b"] and "2,856" not in cur["context_a"]
    ans = []
    for q in qs:
        e = q["expected"]
        ans.append({"id": q["id"], "arm": "B", "answer": "I don't know" if e["answer_type"] == "unknown" else f"{e['value']:,}"})
        ans.append({"id": q["id"], "arm": "A", "answer": "I don't know" if e["answer_type"] != "unknown" else "It was 4.2"})
    p = brand / "outputs" / "memory_bench" / "answers.json"
    p.write_text(json.dumps({"answers": ans}), encoding="utf-8")
    s = mb.score(p)
    assert s["arms"]["B"]["accuracy"] == 1.0 and s["arms"]["B"]["false_memories"] == 0
    assert s["arms"]["A"]["correct"] == 0 and s["arms"]["A"]["false_memories"] == 5 and s["b_beats_a"]


def test_aliases_match_shorthand_to_spelled_out():
    from core.memory.agent_memory import concepts
    assert {"cod", "rto"} <= concepts("What share of cash-on-delivery orders come back undelivered?")
    assert {"cod", "rto"} <= concepts("COD return-to-origin rate, % is 20")
    assert "be_roas" in concepts("our break-even ROAS") and not concepts("the weather today")


def test_fts_query_expands_shorthand():
    from core.memory.agent_memory import _fts_query
    q = _fts_query("RTO")
    assert '"rto"' in q and '"return to origin"' in q
