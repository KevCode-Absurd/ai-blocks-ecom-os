"""Memory screen for the owner's console: what the agent remembers, what waits for the owner, and what it will read.

    overview(root, **q)            GET  /api/memory: counts, candidates with evidence, active facts (filter, page), episodes
    search(root, q, ...)           GET  /api/memory/search?q=: facts (any status) and episodes that match the words
    fact_history(root, fact_id)    GET  /api/memory/fact/<id>/history: the supersede chain, oldest first
    preview(root, entity, situation)  GET /api/memory/preview: the exact working_memory() text the agent gets
    write(root, action, body)      POST /api/memory/confirm|reject|retire|edit|add

Every read and write goes through core/memory/agent_memory.py; nothing here repeats its logic. Each write runs inside
one connection as: import_mirror (the owner's edits in memory/facts.md win), the action, write_mirror (facts.md and
episodes.md follow the database), commit. The source of every console write is the owner: `by` is "owner (console)",
so a new fact or edit has source "owner" (active at once) and source_by "owner (console)".

GET never creates memory/memory.db: a brand with no memory yet gets empty lists and the backfill command. The preview
does not count as the agent using a fact: use_count and last_used are put back after working_memory() runs.
"""

from __future__ import annotations

import re
import threading
from datetime import date
from pathlib import Path

from core.memory import agent_memory as am

BY = "owner (console)"
FACT_LIMIT = 100
EPISODE_LIMIT = 30
CANDIDATE_LIMIT = 50
EVIDENCE_SHOWN = 8
ACTIONS = ("confirm", "reject", "retire", "edit", "add")

KIND_LABEL = {"preference": "Preference", "constraint": "Rule", "pattern": "Pattern", "number": "Number"}
SOURCE_LABEL = {"owner": "You said", "guide": "Agent guide", "meta_change": "Meta change", "data": "Data showed",
                "brand_brain": "Brand brain", "run": "Agent guessed", "reflect": "Nightly review"}
EPISODE_LABEL = {"change": "Change", "proposal": "Proposal", "decision": "Decision", "anomaly": "Anomaly", "sale": "Sale"}

_lock = threading.Lock()


# ------------------------------------------------------------------ small helpers
def _exists(root: Path) -> bool:
    return am.db_path(root).exists()


def _src_group(source: str) -> str:
    s = str(source or "")
    return "guide" if s.startswith("guide:") else s


def _src_label(source: str) -> str:
    s = str(source or "")
    if s.startswith("guide:"):
        return f"Agent guide ({s.split(':', 1)[1]})"
    return SOURCE_LABEL.get(s, s.replace("_", " ").capitalize())


def _names(root: Path) -> dict[str, dict]:
    """entity id -> {level, name} from the warehouse (read only). Empty when it is missing or busy."""
    w = None
    try:
        w = am._warehouse(root)  # noqa: SLF001
        if w is None or "meta_daily_insights" not in am._tables(w):  # noqa: SLF001
            return {}
        rows = w.execute("SELECT entity_id, any_value(level), any_value(entity_name) FROM meta_daily_insights "
                         "WHERE entity_name IS NOT NULL GROUP BY entity_id").fetchall()
        return {str(r[0]): {"level": r[1], "name": r[2]} for r in rows}
    except Exception:  # noqa: BLE001  (busy during a sync: ids only)
        return {}
    finally:
        if w is not None:
            w.close()


def _subject(subject: str, names: dict) -> dict:
    s = str(subject or "account")
    if s in am.ACCOUNT_SUBJECTS:
        return {"id": s, "label": {"account": "The account", "brand": "The brand", "owner": "You (the owner)"}[s],
                "group": "account"}
    n = names.get(s) or {}
    lv = {"adset": "Ad set", "campaign": "Campaign", "ad": "Ad"}.get(str(n.get("level") or ""), "Entity")
    return {"id": s, "label": f"{lv} {n['name']}" if n.get("name") else f"{lv} {s}", "group": "entity"}


def _fact(r, names: dict, replaced: dict | None = None) -> dict:
    d = dict(r)
    flags = am._loads(d.get("flags"), {})  # noqa: SLF001
    return {"id": d["id"], "statement": d["statement"], "kind": d["kind"], "kind_label": KIND_LABEL.get(d["kind"], d["kind"]),
            "status": d["status"], "source": d["source"], "source_group": _src_group(d["source"]),
            "source_label": _src_label(d["source"]), "source_by": d.get("source_by"),
            "subject": _subject(d["subject"], names), "since": d["valid_from"], "until": d.get("valid_to"),
            "superseded_by": d.get("superseded_by"), "value": am._loads(d.get("value"), None),  # noqa: SLF001
            "evidence": am._loads(d.get("evidence"), []), "confidence": d.get("confidence"),  # noqa: SLF001
            "use_count": d.get("use_count") or 0, "last_used": d.get("last_used"),
            "contradicted": flags.get("contradicted"), "conflicts_with": flags.get("conflicts_with"),
            "edited_from": flags.get("edited_from"), "flags": flags,
            "replaced": (replaced or {}).get(d["id"], 0)}


def _outcome(o: dict) -> dict:
    """{1|3|7: {status, roas_before, roas_after, roas_change_pct, spend_*, purchases_*, promo_days, tone}}."""
    out = {}
    for h in am.HORIZONS:
        x = o.get(str(h))
        if not isinstance(x, dict):
            out[str(h)] = {"status": "not due yet"}
            continue
        c = x.get("roas_change_pct")
        tone = None if c is None or x.get("status") != "done" else ("pos" if c > 0 else "neg" if c < 0 else None)
        out[str(h)] = {**{k: x.get(k) for k in ("status", "roas_before", "roas_after", "roas_change_pct", "spend_before",
                                                 "spend_after", "purchases_before", "purchases_after", "promo_days")},
                       "tone": tone}
    return out


def _episode(r, names: dict) -> dict:
    d = dict(r)
    ents = [e for e in str(d.get("entities") or "").split() if e]
    return {"id": d["id"], "date": d["date"], "at": d.get("at"), "kind": d["kind"],
            "kind_label": EPISODE_LABEL.get(d["kind"], d["kind"]), "action": d.get("action"), "what": d["what"],
            "who": d.get("who"), "actor_type": d.get("actor_type"), "why": d.get("why"), "source": d["source"],
            "change_pct": d.get("change_pct"), "campaign_id": d.get("campaign_id"),
            "entities": [_subject(e, names) for e in ents[:6]], "entities_more": max(0, len(ents) - 6),
            "outcome": _outcome(am._loads(d.get("outcome"), {})),  # noqa: SLF001
            "outcome_text": am.outcome_text(am._loads(d.get("outcome"), {}))}  # noqa: SLF001


REF = re.compile(r"^([FE])(\d+)$")


def _evidence(con, refs: list, names: dict) -> list[dict]:
    """Each evidence ref, read: E<id> is an episode, F<id> a fact; anything else (a ticket, a table) is shown as written."""
    out = []
    for ref in refs[:EVIDENCE_SHOWN]:
        m = REF.match(str(ref))
        if m and m.group(1) == "E":
            r = con.execute("SELECT * FROM episodes WHERE id=?", (int(m.group(2)),)).fetchone()
            if r:
                e = _episode(r, names)
                out.append({"ref": ref, "type": "episode", "date": e["date"], "text": e["what"], "outcome": e["outcome"]})
                continue
        if m and m.group(1) == "F":
            r = con.execute("SELECT id, statement, status, valid_from FROM facts WHERE id=?", (int(m.group(2)),)).fetchone()
            if r:
                out.append({"ref": ref, "type": "fact", "date": r["valid_from"], "text": r["statement"], "status": r["status"]})
                continue
        out.append({"ref": str(ref), "type": "ref", "text": str(ref)})
    return out


def _int(v, default: int, lo: int = 0, hi: int = 1000) -> int:
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def _empty(root: Path) -> dict:
    return {"exists": False, "counts": {k: 0 for k in ("facts_active", "candidates", "facts_superseded_total", "episodes",
                                                     "episodes_with_outcomes", "promoted_patterns", "retired", "rejected")},
            "candidates": [], "facts": {"rows": [], "total": 0, "offset": 0, "limit": FACT_LIMIT},
            "filters": {"kinds": [], "sources": []}, "episodes": {"rows": [], "total": 0, "offset": 0, "limit": EPISODE_LIMIT},
            "last_reflect": None, "mirror": {"facts_md": False},
            "hint": f"No memory yet. Seed it from what the brand has: python -m core.memory.agent_memory {_rel(root)} backfill"}


def _rel(root: Path) -> str:
    p = Path(root)
    return f"{p.parent.name}/{p.name}" if p.parent.name else p.name


# ------------------------------------------------------------------ reads
def overview(root: Path, kind: str = "", source: str = "", subject: str = "", offset=0, limit=FACT_LIMIT,
             eps_offset=0, eps_limit=EPISODE_LIMIT, episode_kind: str = "", counts: str = "", **_) -> dict:
    """GET /api/memory. Facts are the active ones (valid now), newest first; filters by kind, source group, subject
    ('account', 'entity' or an id). Episodes newest first, optionally one kind. counts=1: the counts only (the badge)."""
    root = Path(root)
    if not _exists(root):
        return _empty(root)
    if counts:
        con = am.connect(root)
        try:
            return {"exists": True, "counts": am.counts(con)}
        finally:
            con.close()
    off, lim = _int(offset, 0, 0, 10 ** 7), _int(limit, FACT_LIMIT, 1, 500)
    eoff, elim = _int(eps_offset, 0, 0, 10 ** 7), _int(eps_limit, EPISODE_LIMIT, 1, 200)
    names = _names(root)
    con = am.connect(root)
    try:
        tally = am.counts(con)
        for st in ("retired", "rejected"):
            tally[st] = con.execute("SELECT COUNT(*) FROM facts WHERE status=?", (st,)).fetchone()[0]
        replaced = {r[0]: r[1] for r in con.execute("SELECT superseded_by, COUNT(*) FROM facts WHERE superseded_by IS NOT NULL "
                                                     "GROUP BY superseded_by").fetchall()}
        cands = con.execute("SELECT * FROM facts WHERE status='candidate' ORDER BY created_at DESC, id DESC LIMIT ?",
                            (CANDIDATE_LIMIT,)).fetchall()
        cand_out = []
        for r in cands:
            f = _fact(r, names, replaced)
            f["evidence_read"] = _evidence(con, f["evidence"], names)
            f["evidence_more"] = max(0, len(f["evidence"]) - EVIDENCE_SHOWN)
            if f["conflicts_with"]:
                o = con.execute("SELECT * FROM facts WHERE id=?", (f["conflicts_with"],)).fetchone()
                f["conflict"] = _fact(o, names) if o else None
            cand_out.append(f)

        where, args = ["status='active'", "valid_to IS NULL"], []
        if kind:
            if kind not in am.KINDS:
                raise ValueError(f"kind must be one of {am.KINDS}")
            where.append("kind=?")
            args.append(kind)
        if source:
            if source == "guide":
                where.append("source LIKE 'guide:%'")
            else:
                where.append("source=?")
                args.append(source)
        if subject == "account":
            where.append(f"subject IN ({','.join('?' * len(am.ACCOUNT_SUBJECTS))})")
            args += list(am.ACCOUNT_SUBJECTS)
        elif subject == "entity":
            where.append(f"subject NOT IN ({','.join('?' * len(am.ACCOUNT_SUBJECTS))})")
            args += list(am.ACCOUNT_SUBJECTS)
        elif subject:
            where.append("subject=?")
            args.append(subject)
        w = " AND ".join(where)
        total = con.execute(f"SELECT COUNT(*) FROM facts WHERE {w}", args).fetchone()[0]  # noqa: S608  (fixed clauses)
        rows = con.execute(f"SELECT * FROM facts WHERE {w} ORDER BY valid_from DESC, id DESC LIMIT ? OFFSET ?",  # noqa: S608
                           (*args, lim, off)).fetchall()
        kinds = [{"id": k, "label": KIND_LABEL.get(k, k), "n": n} for k, n in con.execute(
            "SELECT kind, COUNT(*) FROM facts WHERE status='active' AND valid_to IS NULL GROUP BY kind ORDER BY 2 DESC").fetchall()]
        srcs: dict[str, int] = {}
        for s, n in con.execute("SELECT source, COUNT(*) FROM facts WHERE status='active' AND valid_to IS NULL GROUP BY source"):
            srcs[_src_group(s)] = srcs.get(_src_group(s), 0) + n
        sources = [{"id": s, "label": SOURCE_LABEL.get(s, s), "n": n} for s, n in sorted(srcs.items(), key=lambda x: -x[1])]

        ew, eargs = "", []
        if episode_kind:
            ew, eargs = "WHERE kind=?", [episode_kind]
        etotal = con.execute(f"SELECT COUNT(*) FROM episodes {ew}", eargs).fetchone()[0]  # noqa: S608
        eps = con.execute(f"SELECT * FROM episodes {ew} ORDER BY date DESC, at DESC, id DESC LIMIT ? OFFSET ?",  # noqa: S608
                          (*eargs, elim, eoff)).fetchall()
        ekinds = [{"id": k, "label": EPISODE_LABEL.get(k, k), "n": n}
                  for k, n in con.execute("SELECT kind, COUNT(*) FROM episodes GROUP BY kind ORDER BY 2 DESC").fetchall()]
        last = am._kv(con, "last_reflect")  # noqa: SLF001
    finally:
        con.close()
    fm = root / "memory" / "facts.md"
    return {"exists": True, "today": date.today().isoformat(), "counts": tally, "last_reflect": last,
            "candidates": cand_out,
            "facts": {"rows": [_fact(r, names, replaced) for r in rows], "total": total, "offset": off, "limit": lim},
            "filters": {"kinds": kinds, "sources": sources},
            "episodes": {"rows": [_episode(r, names) for r in eps], "total": etotal, "offset": eoff, "limit": elim,
                         "kinds": ekinds},
            "mirror": {"facts_md": fm.exists(), "path": "memory/facts.md"}}


def search(root: Path, q: str = "", kind: str = "", source: str = "", limit=60, **_) -> dict:
    """GET /api/memory/search?q=: facts of any status (the status says which are still true) and episodes."""
    root = Path(root)
    q = (q or "").strip()
    if not q or not _exists(root):
        return {"q": q, "facts": [], "episodes": []}
    lim = _int(limit, 60, 1, 200)
    names = _names(root)
    con = am.connect(root)
    try:
        hits = am.search(root, q, limit=lim, con=con)
        replaced = {r[0]: r[1] for r in con.execute("SELECT superseded_by, COUNT(*) FROM facts WHERE superseded_by IS NOT NULL "
                                                     "GROUP BY superseded_by").fetchall()}
    finally:
        con.close()
    facts = [_fact(h, names, replaced) | {"score": h["score"]} for h in hits if h["type"] == "fact"]
    if kind:
        facts = [f for f in facts if f["kind"] == kind]
    if source:
        facts = [f for f in facts if f["source_group"] == source]
    eps = [_episode(h, names) | {"score": h["score"]} for h in hits if h["type"] == "episode"]
    return {"q": q, "facts": facts, "episodes": eps}


def fact_history(root: Path, fact_id) -> dict:
    """GET /api/memory/fact/<id>/history: every version of this fact, oldest first, and which one is true now."""
    root = Path(root)
    fid = int(fact_id)
    if not _exists(root):
        raise ValueError(f"no fact {fid}")
    names = _names(root)
    con = am.connect(root)
    try:
        if con.execute("SELECT 1 FROM facts WHERE id=?", (fid,)).fetchone() is None:
            raise ValueError(f"no fact {fid}")
        chain = am.history(root, fid, con=con)
    finally:
        con.close()
    rows = [_fact(r, names) for r in chain]
    for r in rows:
        f = r["flags"]
        r["why"] = f.get("why")
        r["changed_by"] = next((f[k] for k in ("retired_by", "rejected_by", "active_by") if f.get(k)), None)
        r["merged_into"] = f.get("merged_into")
    current = next((r["id"] for r in reversed(rows) if r["status"] in ("active", "candidate")), None)
    return {"id": fid, "chain": rows, "current": current}


def preview(root: Path, entity: str = "", situation: str = "", budget=6000, today: str | None = None, **_) -> dict:
    """GET /api/memory/preview?entity=&situation=: working_memory() for these ids and words, exactly as a run gets it."""
    root = Path(root)
    ents = [e for e in re.split(r"[\s,]+", entity or "") if e]
    situation = (situation or "").strip()
    bud = _int(budget, 6000, 500, 40000)
    if not _exists(root):
        return {"text": "", "chars": 0, "budget": bud, "entities": ents, "situation": situation, "sections": [],
                "hint": _empty(root)["hint"]}
    con = am.connect(root)
    try:   # a preview is not the agent reading: keep each fact's use count and last-used day as they were
        before = {r["id"]: (r["use_count"], r["last_used"]) for r in con.execute("SELECT id, use_count, last_used FROM facts")}
    finally:
        con.close()
    try:
        text = am.working_memory(root, entities=ents, situation=situation, today=today, budget_chars=bud)
    finally:
        con = am.connect(root)
        try:
            for fid, uc, lu in con.execute("SELECT id, use_count, last_used FROM facts").fetchall():
                if fid in before and before[fid][0] + 1 == uc:
                    con.execute("UPDATE facts SET use_count=?, last_used=? WHERE id=?", (before[fid][0], before[fid][1], fid))
            con.commit()
        finally:
            con.close()
    sections = [ln[3:].split(" (")[0].split(";")[0] for ln in text.splitlines() if ln.startswith("## ")]
    return {"text": text, "chars": len(text), "budget": bud, "entities": ents, "situation": situation, "sections": sections}


# ------------------------------------------------------------------ writes
def write(root: Path, action: str, body: dict, by: str = BY, source: str = "owner") -> dict:
    """POST /api/memory/<action>. confirm / reject / retire take {id, why?}; edit takes {id, statement}; add takes
    {statement, kind?, subject?}. Owner edits in facts.md are applied first, and the mirror is rewritten after.
    source: "owner", or "guide:<email>" for an agent guide (core/console/access.py)."""
    root = Path(root)
    if action not in ACTIONS:
        raise ValueError(f"action must be one of {ACTIONS}")
    body = body or {}
    by = by if by and by != "owner" else BY
    why = str(body.get("why") or "").strip()[:600]
    td = date.today().isoformat()
    with _lock:
        con = am.connect(root)
        try:
            owner_edits = am.import_mirror(con, root, td)
            if action == "add":
                stmt = str(body.get("statement") or "").strip()
                if not stmt:
                    raise ValueError("write the fact first")
                kind = str(body.get("kind") or "").strip() or am._guess_kind(stmt)  # noqa: SLF001
                subject = str(body.get("subject") or "").strip() or "account"
                r = am.remember_fact(root, stmt, source=source or "owner", by=by, subject=subject, kind=kind, valid_from=td, con=con)
                fid = r["id"]
            else:
                if body.get("id") in (None, ""):
                    raise ValueError("which fact? send its id")
                fid = int(str(body["id"]).lstrip("Ff"))
                if action == "confirm":
                    am.confirm(root, fid, by=by, con=con)
                    r = {"decision": "confirm", "id": fid}
                elif action == "reject":
                    am.reject(root, fid, by=by, why=why, con=con)
                    r = {"decision": "reject", "id": fid}
                elif action == "retire":
                    am.retire(root, fid, by=by, why=why, con=con)
                    r = {"decision": "retire", "id": fid}
                else:
                    stmt = str(body.get("statement") or "").strip()
                    if not stmt:
                        raise ValueError("an edit needs the new words")
                    r = am.edit(root, fid, statement=stmt, by=by, con=con)
                    fid = r["id"]
            mirror = am.write_mirror(con, root, td)
            con.commit()
            row = con.execute("SELECT * FROM facts WHERE id=?", (fid,)).fetchone()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
    return {"ok": True, "action": action, **r, "fact": _fact(row, {}) if row else None,
            "owner_edits": owner_edits, "mirror": mirror}


def get(root: Path, path: str, q: dict) -> dict | None:
    """Route GET memory[/...] (serve.py passes the part after /api/). None for a path this screen does not have."""
    if path == "memory":
        return overview(root, **q)
    if path == "memory/search":
        return search(root, **q)
    if path == "memory/preview":
        return preview(root, **q)
    m = re.fullmatch(r"memory/fact/(\d+)/history", path)
    return fact_history(root, m.group(1)) if m else None
