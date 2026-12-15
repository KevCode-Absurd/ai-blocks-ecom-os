"""The Agent screen's data: the always-on loop (inbox, timers, runs, outbox), the conversation with the owner, the
agent's memory, and a timeline of what it has learned. Everything is read from clients/<brand>/ files; the only
writes are the owner's own: a question or note into the inbox, a timer, a cancel, the standing instructions, and the
sending switch. A pass of the loop runs in a separate process (python -m core.alwayson tick), so the console never
holds the worker and the lock still allows only one.

    GET  /api/agent                     everything below in one read
    POST /api/agent/say      {text, kind: question|note}
    POST /api/agent/run                 one pass now (background)
    POST /api/agent/timer    {kind, repeat?, at?, in_minutes?, note?}
    POST /api/agent/cancel   {ref: t3|e12|m7}
    POST /api/agent/memory   {instructions}
    POST /api/agent/send     {on}
    POST /api/agent/setup               init: memory folder + the pack's default timers
    POST /api/agent/feedback {kind, useful}  "useful" / "not useful" for one kind of finding (the interrupt gate learns)
    POST /api/agent/digest              send what the interrupt gate kept back, now
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path
from core.engine import currency as _cur

REPO = Path(__file__).resolve().parents[2]
KIND_LABEL = {"job:daily": "Daily run", "job:weekly_review": "Weekly review", "watch:approvals": "Approval watch",
              "watch:email": "Email replies", "question": "Question", "note": "Note", "approval": "Approved change"}


def _label(kind: str) -> str:
    return KIND_LABEL.get(kind) or kind.replace("job:", "").replace("_", " ").capitalize()


def _ready(root: Path) -> bool:
    return (Path(root) / "alwayson.db").exists()


def _tick_running(root: Path) -> bool:
    p = Path(root) / "outputs" / "alwayson" / "tick.pid"
    return p.exists() and time.time() - p.stat().st_mtime < 3 * 3600 and p.read_text().strip() != ""


def info(root: Path) -> dict:
    from core.alwayson import store, timers, worker
    from core.engine.workspace import AGENT_DIR
    root = Path(root)
    pack_has_it = (AGENT_DIR / "always_on.yaml").exists()
    if not _ready(root):
        return {"ready": False, "pack_has_it": pack_has_it, "pack": AGENT_DIR.name}
    con = store.connect(root)
    k = worker.knobs(root)
    q = lambda sql, a=(): [dict(r) for r in con.execute(sql, a).fetchall()]
    counts = {r["status"]: r["n"] for r in q("SELECT status, COUNT(*) n FROM events GROUP BY status")}
    ocounts = {r["status"]: r["n"] for r in q("SELECT status, COUNT(*) n FROM outbox GROUP BY status")}
    tm = [{**r, "label": _label(r["kind"])} for r in q("SELECT id, name, kind, note, repeat, at_time, due_at, status, last_fired "
                                                       "FROM timers WHERE status='pending' ORDER BY due_at")]
    runs = [{**r, "label": _label(r["kind"])} for r in q("SELECT id, kind, status, started_at, ended_at, ai, summary FROM runs "
                                                         "ORDER BY id DESC LIMIT 40")]
    # the conversation: what the owner said (question / note events) and what the agent said (outbox), in order
    said = [{"who": "owner", "kind": r["kind"], "at": r["created_at"], "text": json.loads(r["payload"]).get("text", ""),
             "status": r["status"], "id": f"e{r['id']}", "not_before": r["not_before"]}
            for r in con.execute("SELECT * FROM events WHERE kind IN ('question','note') ORDER BY id DESC LIMIT 60")]
    replies = [{"who": "agent", "at": r["created_at"], "text": r["text"], "status": r["status"], "channel": r["channel"],
                "id": f"m{r['id']}", "error": r["error"]} for r in con.execute("SELECT * FROM outbox ORDER BY id DESC LIMIT 60")]
    convo = sorted(said + replies, key=lambda x: x["at"])[-80:]
    nxt = timers.earliest(con)
    return {"ready": True, "pack_has_it": pack_has_it, "pack": AGENT_DIR.name, "now": store.iso(store.now()),
            "send": k["send"], "max_ai": k["max_ai"], "ai_today": store.ai_runs_today(con), "model": k["model"],
            "inbox": counts, "outbox": ocounts, "next_timer": store.iso(nxt) if nxt else None, "timers": tm, "runs": runs,
            "conversation": convo, "running": _tick_running(root),
            "last_tick": _json(root / "outputs" / "alwayson" / "last_tick.json"),
            "memory": memory_info(root), "learned": learned(root, runs), "proactive": proactive(root, con)}


STOPPED_AFTER_MIN = 45     # no tick for this long while the console is open (so the laptop is on): say so


def proactive(root: Path, con) -> dict:
    """What the agent does on its own: is it awake, what it is following up, what waits for the digest, what it
    proposed, and how useful the owner found each kind of finding."""
    from core.alwayson import __main__ as cli, gate, observer
    from core.alwayson import store
    last = con.execute("SELECT MAX(at) FROM heartbeat").fetchone()[0]
    age = (store.now() - store.parse(last)).total_seconds() / 60 if last else None
    props = []
    pj = Path(root) / "outputs" / "alwayson" / "proposals.jsonl"
    if pj.exists():
        for ln in pj.read_text(encoding="utf-8").splitlines()[-12:]:
            try:
                props.append(json.loads(ln))
            except ValueError:
                continue
    kinds = [r[0] for r in con.execute("SELECT DISTINCT kind FROM digest UNION SELECT DISTINCT kind FROM feedback")]
    return {"last_heartbeat": last, "minutes_since": round(age) if age is not None else None,
            "stopped": age is not None and age > STOPPED_AFTER_MIN,
            "never_ran": last is None, "awake_share_7d": cli.awake_share(con),
            "digest": [dict(r) for r in con.execute("SELECT kind, text, money, created_at FROM digest WHERE sent_at IS NULL "
                                                    "ORDER BY money DESC LIMIT 20")],
            "followups": [dict(r) for r in con.execute("SELECT name, due_at, note FROM timers WHERE status='pending' "
                                                       "AND name LIKE 'followup:%' ORDER BY due_at")],
            "tasks": observer.open_tasks(root, limit_chars=2500), "proposals": props[::-1],
            "usefulness": {k: round(gate.usefulness(con, k), 2) for k in kinds}}


def feedback(root: Path, kind: str, useful: bool, by: str) -> dict:
    from core.alwayson import gate, store
    if not re.fullmatch(r"[a-z_]+(:[a-z_+]+)?", kind or ""):
        raise ValueError("kind is like signal:roas_drop or observe:scheduled")
    con = store.connect(root)
    return {"kind": kind, "now_likely_useful": round(gate.record_feedback(con, kind, useful, f"by {by}"), 2)}


def digest_now(root: Path) -> dict:
    from core.alwayson import gate, store
    return gate.send_digest(store.connect(root), Path(root))


def _json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        return None


def memory_info(root: Path) -> dict:
    from core.alwayson import memory
    m = memory.folder(root)
    notes = []
    for p in sorted((m / "notes").glob("*.md"), key=lambda p: -p.stat().st_mtime)[:50]:
        t = p.read_text(encoding="utf-8")
        notes.append({"file": p.name, "title": (t.splitlines() or [""])[0].lstrip("# ").strip(), "text": t[:1200],
                      "at": time.strftime("%Y-%m-%d", time.localtime(p.stat().st_mtime))})
    rep = [x for x in (m / "reported.md").read_text(encoding="utf-8").splitlines() if x.startswith("- ")]
    prog = [p.name for p in (m / "progress").glob("*.md")]
    return {"instructions": (m / "instructions.md").read_text(encoding="utf-8"), "notes": notes,
            "reported": len(rep), "reported_recent": [x.split(" | ", 2)[-1] for x in rep[-8:]][::-1], "progress": prog}


def _end(period) -> str:
    """The last day of a period stored as [from, to], {"to": ...} or a plain date."""
    if isinstance(period, (list, tuple)) and period:
        period = period[-1]
    elif isinstance(period, dict):
        period = period.get("to")
    return str(period or "")[:10]


def learned(root: Path, runs: list[dict]) -> list[dict]:
    """One timeline of what the agent has learned, newest first: notes, calls scored against what happened, the
    owner's 'no's turned into drafted rule changes, and what the account's own history set (step size, kill line)."""
    root = Path(root)
    items: list[dict] = []
    for n in memory_info(root)["notes"][:20]:
        items.append({"at": n["at"], "kind": "note", "title": "Remembered: " + n["title"], "detail": ""})
    co = _json(root / "outputs" / "record-keeper" / "card_outcomes.json") or {}
    for t in (co.get("tickets") or [])[:40]:
        if t.get("verdict") in ("right", "wrong"):
            items.append({"at": str(t.get("day") or "")[:10], "kind": "scored",
                          "title": f"Past call {t.get('action', '')} on {t.get('entity_name') or t.get('ticket_id')}: {t['verdict']}",
                          "detail": f"Checked against what happened after; the playbook cards it cited are weighted {('up' if t['verdict'] == 'right' else 'down')}.",
                          "good": t["verdict"] == "right"})
    waiting = [t for t in (co.get("tickets") or []) if t.get("verdict") not in ("right", "wrong")]
    if waiting:
        items.append({"at": str(co.get("data_runs_to") or "")[:10], "kind": "pending",
                      "title": f"{len(waiting)} of its calls are waiting to be checked against what really happened",
                      "detail": "Each call is scored 7, 14 and 30 days after it was made (tests and creative calls at their readout). "
                                "A right call raises the weight of the playbook cards it cited; a wrong one lowers it."})
    dr = _json(root / "outputs" / "learn" / "drafts.json") or {}
    for d in (dr.get("drafts") or [])[:20]:
        items.append({"at": str(d.get("at") or d.get("day") or "")[:10], "kind": "draft",
                      "title": f"Your 'no' on {d.get('ticket_id')} became a drafted change",
                      "detail": f"{d.get('diff') or d.get('kind')}: \"{d.get('why', '')}\" ({d.get('status', 'open')})"})
    bs = _json(root / "outputs" / "decision-planner" / "budget_summary.json") or {}
    if bs.get("learned"):
        L = bs["learned"]
        items.append({"at": _end(bs.get("period")), "kind": "account",
                      "title": f"Scale step: +{L.get('step_pct')}% ({'learned from your account' if L.get('firm') else 'default; no step held ROAS yet'})",
                      "detail": L.get("why") or L.get("say") or ""})
    ks = _json(root / "outputs" / "decision-planner" / "kill_scale.json") or {}
    if ks.get("target_cpa"):
        items.append({"at": _end(ks.get("window")), "kind": "account",
                      "title": f"Kill line: an ad with no purchase is cut after {_cur.sym()}{ks.get('no_purchase_kill_spend') or 0:,.0f} spent "
                               f"(target CPA {_cur.sym()}{ks['target_cpa']:,.0f}, from your target ROAS)",
                      "detail": f"Over the last {ks.get('days', 90)} days, " + (ks.get("healthy") or "")})
    for r in runs[:15]:
        if r["status"] == "failed":
            items.append({"at": (r["started_at"] or "")[:10], "kind": "run", "title": f"{r['label']} failed", "detail": r.get("summary") or "",
                          "good": False})
    return sorted(items, key=lambda x: x["at"] or "", reverse=True)[:60]


# ------------------------------------------------------------------ the owner's actions
def run_now(root: Path) -> dict:
    root = Path(root)
    d = root / "outputs" / "alwayson"
    d.mkdir(parents=True, exist_ok=True)
    log = open(d / "tick.log", "a", encoding="utf-8")
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    p = subprocess.Popen([sys.executable, "-m", "core.alwayson", "tick", str(root)], cwd=REPO, stdout=log, stderr=log,
                         creationflags=flags)
    (d / "tick.pid").write_text(str(p.pid))
    threading_wait(p, d / "tick.pid")
    return {"started": True, "pid": p.pid}


def threading_wait(p, pidfile: Path) -> None:
    import threading

    def w():
        p.wait()
        try:
            pidfile.write_text("")
        except OSError:
            pass
    threading.Thread(target=w, daemon=True).start()


def say(root: Path, text: str, kind: str = "question") -> dict:
    from core.alwayson import store
    text = (text or "").strip()
    if kind not in ("question", "note") or not text:
        raise ValueError("write something, as a question or a note")
    con = store.connect(root)
    eid = store.add_event(con, "console", str(time.time_ns()), kind, {"text": text[:8000]})
    return {"event": eid, **run_now(root)}


def add_timer(root: Path, b: dict) -> dict:
    from core.alwayson import store, timers, worker
    from core.engine.tuning import Tuning
    kind = b.get("kind", "question")
    if worker.handler_for(kind) is None:
        raise ValueError(f"no handler for {kind}")
    when = store.now() + timedelta(minutes=float(b["in_minutes"])) if b.get("in_minutes") else None
    con = store.connect(root)
    tid = timers.add(con, kind, note=str(b.get("note", ""))[:500], when=when, repeat=b.get("repeat") or None,
                     at_time=b.get("at") or None, tz=Tuning(root).get("alwayson.timezone", "") or None)
    return {"timer": tid}


def cancel(root: Path, ref: str) -> dict:
    from core.alwayson import __main__ as cli
    if not re.fullmatch(r"[tem]\d+", ref or ""):
        raise ValueError("ref is t<id>, e<id> or m<id>")
    return {"cancelled": cli.cancel(Path(root), ref)}


def save_instructions(root: Path, text: str, by: str) -> dict:
    from core.alwayson import memory
    m = memory.folder(root)
    text = (text or "").strip()
    if len(text) > 20000:
        raise ValueError("keep standing instructions under 20,000 characters")
    (m / "instructions.md").write_text(text + "\n", encoding="utf-8")
    with (m / "progress" / "_instructions_log.md").open("a", encoding="utf-8") as f:
        f.write(f"- {time.strftime('%Y-%m-%d %H:%M')} instructions saved by {by} ({len(text)} chars)\n")
    return {"saved": True}


def set_send(root: Path, on: bool, by: str) -> dict:
    """The owner's sending switch, written to the brand's tuning.yaml the way `core.pack tune` does it."""
    import yaml
    from core.engine.tuning import Tuning
    root = Path(root)
    msg = Tuning(root)._check("alwayson.send", bool(on))
    if msg:
        raise ValueError(msg)
    p = root / "tuning.yaml"
    raw = p.read_text(encoding="utf-8") if p.exists() else ""
    data = yaml.safe_load(raw) or {}
    data.setdefault("alwayson", {})["send"] = bool(on)
    header = "".join(l for l in raw.splitlines(True) if l.startswith("#"))
    p.write_text(header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    from core.alwayson import memory
    with (memory.folder(root) / "progress" / "_instructions_log.md").open("a", encoding="utf-8") as f:
        f.write(f"- {time.strftime('%Y-%m-%d %H:%M')} sending turned {'on' if on else 'off'} by {by}\n")
    return {"send": bool(Tuning(root).get("alwayson.send", False))}


def setup(root: Path) -> dict:
    from core.alwayson import __main__ as cli
    return cli.init(Path(root))
