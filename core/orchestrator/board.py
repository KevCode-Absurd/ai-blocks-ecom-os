"""The Agent Board (PRD 21, section 1): one Kanban board per brand where every agent posts its proposals.

Cards move Proposed -> Approved -> Executing -> Done, or to Rejected. A move by a person (a drag in the console, a
reply by email) or by the orchestrator fires the orchestrator (core/orchestrator/board_exec.py on_move): an approved
card goes to its executor, a rejected one becomes memory for the agent that proposed it (core/orchestrator/feedback.py).

    STAGES, LEVELS
    post_card(root, *, agent, kind, title, why, module, payload, money_at_stake, confidence, dedupe_key, links, ticket_id)
    move_card(root, card_id, to, *, by, note="", edit=None)     fires board_exec.on_move
    comment(root, card_id, *, by, text)
    list_cards(root, stage=None) ; get_card(root, card_id)
    get_level(root) ; set_level(root, level, by)
    register_executor(kind, fn)            fn(root, card) -> {"ok": bool, "result": str, "links": [...]}
    tick(root) ; propose(root)             the orchestrator's pass and "ask every agent for ideas" (board_exec)

Storage (the brand folder): outputs/board/board.json holds the cards and the level; outputs/board/events.jsonl is the
append-only history of every post, move, comment, result and level change. Writes are atomic (a temp file, then a
rename) under a lock file, so the console and the always-on worker can both write.

Meta tickets (kind meta_action, a ticket_id) keep the decision ledger as the one source of truth: approving or
rejecting one runs core.console.api.decide FIRST (blocked tickets cannot be approved, a rejection needs a reason), and
only then does the card move. A decision made elsewhere (email, Slack) reaches the board through the hook in
core.act.approvals.record or the next tick, which mirrors the ledger.

Automation level (per brand, default assist): manual (only people move cards), assist (the orchestrator approves what
the autonomy dial already allows), auto (the orchestrator approves every card that passes the safety validators and the
autonomy limits; launches, placements and locations always ask). See board_exec.run_level.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from core.engine.currency import brand_currency, symbol

STAGES = ("proposed", "approved", "executing", "done", "rejected")
LEVELS = ("manual", "assist", "auto")
DEFAULT_LEVEL = "assist"
ORCH = "orchestrator"
AUTO_ACTOR = "autonomy:board"     # the ledger actor of the orchestrator's own approvals (not an owner label)
LEDGER = "ledger"                 # a move that mirrors a decision already in the decision ledger
EXECUTORS: dict[str, Callable] = {}

LEVEL_WORDS = {
    "manual": "Only a person moves cards. A drag to Approved starts the work.",
    "assist": "The orchestrator approves what your autonomy settings already allow. Everything else waits for you.",
    "auto": "The orchestrator approves every card that passes the safety checks and your limits. Launches, placements "
            "and locations always wait for you.",
}
KIND_LABEL = {
    "meta_action": "Meta change", "stock_visibility": "Stock hide or show", "creative_brief": "Creative brief",
    "coherence_fix": "Coherence fix", "outreach": "Influencer outreach", "retention_send": "Retention send",
    "seo_fix": "SEO fix", "lp_fix": "Landing page fix", "launch_blueprint": "Launch blueprint",
    "google_action": "Google Ads", "meta_insight": "Meta idea", "data_refresh": "Data refresh", "review": "Review",
    "budget_move": "Budget move",
}
# a person may make these moves; the orchestrator and the ledger mirror may make any move
HUMAN_MOVES = {
    "proposed": {"approved", "rejected"},
    "approved": {"proposed", "rejected"},
    "executing": {"done", "approved", "proposed"},
    "done": set(),
    "rejected": {"proposed"},
}
LEDGER_HUMAN_MOVES = {"proposed": {"approved", "rejected"}}   # a ledger decision cannot be taken back from the board
MAX_HISTORY = 200
MAX_COMMENTS = 100
LOCK_WAIT_S = 20.0
LOCK_STALE_S = 120.0

_LOCK = threading.RLock()
_TL = threading.local()


def register_executor(kind: str, fn: Callable) -> None:
    """fn(root, card) -> {"ok": bool, "result": str, "links": [...], "stage": "done" | "executing"}. A later
    registration for the same kind replaces the earlier one (a desk can bring its own executor)."""
    if not kind or not callable(fn):
        raise ValueError("register_executor needs a kind and a function")
    EXECUTORS[str(kind)] = fn


def board_dir(root) -> Path:
    return Path(root) / "outputs" / "board"


def board_path(root) -> Path:
    return board_dir(root) / "board.json"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def is_system(by: str) -> bool:
    b = str(by or "")
    return b == ORCH or b.startswith((ORCH + ":", LEDGER, AUTO_ACTOR)) or b == "nightly"


def is_ledger_card(card: dict) -> bool:
    """A Meta ticket: its approve and reject live in the decision ledger."""
    return bool(card.get("ticket_id")) and card.get("kind") == "meta_action"


# ------------------------------------------------------------------ storage

@contextmanager
def _locked(root):
    """One writer at a time: a thread lock in this process, a lock file across processes (console and worker)."""
    key = str(Path(root).resolve())
    with _LOCK:
        held = getattr(_TL, "held", None)
        if held is None:
            held = _TL.held = set()
        if key in held:
            yield
            return
        lock = board_dir(root) / "board.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        while True:
            try:
                fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                try:
                    if time.time() - lock.stat().st_mtime > LOCK_STALE_S:
                        lock.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                if time.monotonic() - t0 > LOCK_WAIT_S:
                    raise TimeoutError("the board is busy (another move is being saved); try again") from None
                time.sleep(0.05)
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)
            os.close(fd)
            try:
                lock.unlink(missing_ok=True)
            except OSError:
                pass


def _empty() -> dict:
    return {"version": 1, "level": DEFAULT_LEVEL, "level_by": None, "level_at": None, "cards": []}


def _load(root) -> dict:
    p = board_path(root)
    for f in (p, p.with_name("board.json.bak")):
        if not f.exists():
            continue
        try:
            st = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(st, dict) and isinstance(st.get("cards"), list):
            st.setdefault("level", DEFAULT_LEVEL)
            return st
    return _empty()


def _save(root, st: dict) -> None:
    p = board_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    st["updated_at"] = _now()
    tmp = p.with_name("board.json.tmp")
    tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    if p.exists():
        try:
            shutil.copy2(p, p.with_name("board.json.bak"))
        except OSError:
            pass
    for _ in range(40):          # Windows: a reader may hold the file for a moment
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(tmp, p)


def _event(root, ev: dict) -> None:
    p = board_dir(root) / "events.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": _now(), **ev}, ensure_ascii=False, default=str) + "\n")


def events(root, card_id: str | None = None, limit: int = 200) -> list[dict]:
    p = board_dir(root) / "events.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if card_id is None or e.get("card_id") == card_id:
            out.append(e)
    return out[-limit:]


def _find(st: dict, card_id: str) -> dict:
    for c in st["cards"]:
        if c.get("id") == card_id:
            return c
    raise ValueError(f"unknown card {card_id}")


def _hist(card: dict, entry: dict) -> None:
    h = card.setdefault("history", [])
    h.append({"at": _now(), **entry})
    del h[:-MAX_HISTORY]


def _entity(payload: dict | None) -> str:
    p = payload or {}
    return str(p.get("entity") or p.get("entity_name") or p.get("entity_id") or "")


# ------------------------------------------------------------------ the contract

def _explain(card: dict, own: dict | None, root=None) -> dict | None:
    try:
        from core.orchestrator import explain
        return explain.merge(explain.from_card(card, root), own)
    except Exception:
        return own


def post_card(root, *, agent: str, kind: str, title: str, why: str = "", module: str = "",
              payload: dict | None = None, money_at_stake: float | None = None, confidence: str | None = None,
              dedupe_key: str | None = None, links: list[dict] | None = None, ticket_id: str | None = None,
              explain: dict | None = None) -> dict:
    """Post one proposal. A card with the same dedupe_key is not posted twice: while it is still Proposed and the
    agent sends something new, it becomes the next version of the same card; otherwise the existing card comes back
    (with deduped: True). A ticket_id alone dedupes on ticket:<id>. `explain` (core/orchestrator/explain shape) is
    the agent's own full explanation; whatever it leaves out is filled from the card's facts, so every card says what
    is happening, why, the numbers, pros and cons, how sure, and what it should do for revenue, profit and time."""
    agent, kind, title = str(agent or "").strip(), str(kind or "").strip(), str(title or "").strip()
    if not agent or not kind or not title:
        raise ValueError("a card needs an agent, a kind and a title")
    if payload is not None and not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    if ticket_id and not dedupe_key:
        dedupe_key = f"ticket:{ticket_id}"
    try:
        money = None if money_at_stake is None else round(float(money_at_stake), 2)
    except (TypeError, ValueError):
        money = None
    payload = dict(payload or {})
    links = [dict(x) for x in (links or []) if isinstance(x, dict) and x.get("href")]
    try:      # what the owner already taught this agent (read before the card goes up)
        from core.orchestrator import feedback
        memory = feedback.notes_for(root, agent, _entity(payload), kind)
    except Exception:
        memory = None
    with _locked(root):
        st = _load(root)
        existing = next((c for c in st["cards"] if dedupe_key and c.get("dedupe_key") == dedupe_key), None)
        ex = _explain({"title": title, "why": why, "kind": kind, "payload": payload, "money_at_stake": money,
                       "confidence": confidence}, explain, root)
        if existing is not None:
            new = {"title": title, "why": str(why or ""), "payload": payload, "money_at_stake": money,
                   "confidence": confidence}
            old = {k: existing.get(k) for k in new}
            if existing["stage"] == "proposed" and new != old:
                versions = existing.setdefault("versions", [])
                versions.append({"v": existing.get("version", 1), "at": existing.get("updated_at"), **old})
                del versions[:-10]
                existing.update(new, version=int(existing.get("version", 1)) + 1, updated_at=_now(),
                                links=links or existing.get("links") or [], explain=ex)
                if memory is not None:
                    existing["memory"] = memory
                _hist(existing, {"type": "revised", "by": agent, "note": f"version {existing['version']}"})
                _save(root, st)
                _event(root, {"type": "revised", "card_id": existing["id"], "by": agent, "version": existing["version"]})
            return {**existing, "deduped": True}
        now = _now()
        card = {"id": f"C-{datetime.now():%Y%m%d}-{secrets.token_hex(3)}", "agent": agent, "kind": kind,
                "title": title[:300], "why": str(why or "")[:2000], "module": str(module or ""), "payload": payload,
                "money_at_stake": money, "confidence": confidence, "dedupe_key": dedupe_key, "links": links,
                "ticket_id": ticket_id, "stage": "proposed", "created_at": now, "updated_at": now, "version": 1,
                "history": [{"at": now, "type": "posted", "by": agent}], "comments": [], "explain": ex}
        if memory:
            card["memory"] = memory
        st["cards"].append(card)
        _save(root, st)
        _event(root, {"type": "posted", "card_id": card["id"], "by": agent, "kind": kind, "title": card["title"],
                      "agent": agent, "ticket_id": ticket_id})
    return dict(card)


def move_card(root, card_id: str, to: str, *, by: str, note: str = "", edit: dict | None = None,
              fire: bool = True) -> dict:
    """Move a card and fire the orchestrator (board_exec.on_move). A rejection needs a reason. A Meta ticket is
    approved or rejected in the decision ledger first (core.console.api.decide): if the ledger refuses (a blocked
    ticket, a missing reason, already decided the other way), the card does not move. `edit` ({"proposed_daily_budget":
    ...}) is what the person changed before approving; it goes to the ledger with the approval."""
    if to not in STAGES:
        raise ValueError(f"stage must be one of {STAGES}")
    by = str(by or "").strip() or "owner"
    note = str(note or "").strip()
    system = is_system(by)
    with _locked(root):
        st = _load(root)
        card = _find(st, card_id)
        frm = card["stage"]
        if frm == to:
            return dict(card)
        if not system:
            allowed = (LEDGER_HUMAN_MOVES if is_ledger_card(card) else HUMAN_MOVES).get(frm, set())
            if to not in allowed:
                raise ValueError(f"a card in {frm} cannot be moved to {to}"
                                 + (" (a Meta decision lives in the decision ledger)" if is_ledger_card(card) else ""))
        if to == "rejected" and not note and not by.startswith(LEDGER):
            raise ValueError("say why (one line): the agent learns from it")
        if to == "approved" and frm == "proposed" and (card.get("payload") or {}).get("blocked"):
            raise ValueError("this proposal is BLOCKED by a safety rule and cannot be approved")
        ledger = None
        # the ledger first, for a person or the orchestrator's own approval (autonomy:board); not for a mirror of the
        # ledger, and not for the orchestrator's housekeeping (an expired ticket is not an owner decision)
        housekeeping = by == ORCH or by.startswith(ORCH + ":")
        if is_ledger_card(card) and to in ("approved", "rejected") and frm == "proposed"                 and not by.startswith(LEDGER) and not housekeeping:
            ledger = _ledger_decide(root, card, to, by, note, edit)
        card["stage"] = to
        card["updated_at"] = _now()
        card.pop("error", None)
        if to == "approved":
            card["approved_by"], card["approved_at"] = by, card["updated_at"]
        if to == "done":
            card["done_at"] = card["updated_at"]
        if edit and isinstance(edit, dict) and to == "approved":
            card.setdefault("payload", {})["edit"] = edit
        if to == "rejected":
            card["rejection"] = {"reason": note, "by": by, "at": card["updated_at"], "status": "pending" if note else "none"}
        entry = {"type": "moved", "by": by, "from": frm, "to": to, "note": note[:500]}
        if edit:
            entry["edit"] = edit
        if ledger:
            entry["ledger"] = ledger.get("message")
        _hist(card, entry)
        _save(root, st)
        _event(root, {**entry, "card_id": card_id, "kind": card.get("kind"), "agent": card.get("agent"),
                      "action": (card.get("payload") or {}).get("action")})
        out = dict(card)
    if fire:
        from core.orchestrator import board_exec
        board_exec.on_move(root, card_id, frm, to, by=by, note=note)
        return get_card(root, card_id)
    return out


def _ledger_decide(root, card: dict, to: str, by: str, note: str, edit: dict | None) -> dict:
    """The Meta ticket's decision, in the decision ledger, before the card moves."""
    from core.console import api
    _TL.in_decide = True
    try:
        r = api.decide(root, str(card["ticket_id"]), to, by, note, edit if to == "approved" else None)
    finally:
        _TL.in_decide = False
    if not r.get("ok"):
        msg = str(r.get("message") or "")
        if f"already {to}" in msg:          # decided the same way elsewhere: the board catches up
            return r
        raise ValueError(msg or "the decision ledger refused this")
    return r


def in_ledger_decide() -> bool:
    return bool(getattr(_TL, "in_decide", False))


def comment(root, card_id: str, *, by: str, text: str) -> dict:
    """A comment on a card. It goes to the proposing agent as feedback (outputs/board/inbox/<agent>.jsonl), which it
    reads before it proposes again; a revised proposal comes back as a new version of the same card."""
    text = str(text or "").strip()
    if not text:
        raise ValueError("write a comment first")
    by = str(by or "").strip() or "owner"
    with _locked(root):
        st = _load(root)
        card = _find(st, card_id)
        c = {"at": _now(), "by": by, "text": text[:2000]}
        card.setdefault("comments", []).append(c)
        del card["comments"][:-MAX_COMMENTS]
        card["updated_at"] = c["at"]
        _hist(card, {"type": "comment", "by": by, "note": text[:200]})
        _save(root, st)
        _event(root, {"type": "comment", "card_id": card_id, "by": by, "text": text[:2000], "agent": card.get("agent")})
        out = dict(card)
    try:
        from core.orchestrator import feedback
        feedback.pass_comment(root, out, by, text)
    except Exception:
        pass
    return out


def list_cards(root, stage: str | None = None) -> list[dict]:
    if stage is not None and stage not in STAGES:
        raise ValueError(f"stage must be one of {STAGES}")
    cards = [c for c in _load(root)["cards"] if stage is None or c.get("stage") == stage]
    order = {s: i for i, s in enumerate(STAGES)}
    return sorted(cards, key=lambda c: (order.get(c.get("stage"), 9), -(abs(c.get("money_at_stake") or 0)),
                                        str(c.get("created_at") or "")), reverse=False)


def get_card(root, card_id: str) -> dict:
    return dict(_find(_load(root), card_id))


def find_card(root, *, dedupe_key: str | None = None, ticket_id: str | None = None) -> dict | None:
    for c in _load(root)["cards"]:
        if (dedupe_key and c.get("dedupe_key") == dedupe_key) or (ticket_id and c.get("ticket_id") == ticket_id):
            return dict(c)
    return None


def get_level(root) -> str:
    lv = _load(root).get("level")
    return lv if lv in LEVELS else DEFAULT_LEVEL


def set_level(root, level: str, by: str) -> dict:
    if level not in LEVELS:
        raise ValueError(f"level must be one of {LEVELS}")
    with _locked(root):
        st = _load(root)
        old = st.get("level") or DEFAULT_LEVEL
        st.update(level=level, level_by=str(by or "owner"), level_at=_now())
        _save(root, st)
        _event(root, {"type": "level", "by": by, "from": old, "to": level})
    return {"ok": True, "level": level, "from": old, "by": by, "says": LEVEL_WORDS[level]}


# ------------------------------------------------------------------ helpers the orchestrator uses

def update_card(root, card_id: str, *, by: str = ORCH, history: dict | None = None, **fields) -> dict:
    """Set fields on a card (result, error, rejection, payload keys...) without moving it."""
    with _locked(root):
        st = _load(root)
        card = _find(st, card_id)
        for k, v in fields.items():
            if k in ("id", "stage", "history"):
                continue
            if k == "payload" and isinstance(v, dict):
                card.setdefault("payload", {}).update(v)
            else:
                card[k] = v
        card["updated_at"] = _now()
        if history:
            _hist(card, {"by": by, **history})
            _event(root, {**history, "by": by, "card_id": card_id})
        _save(root, st)
        return dict(card)


def tick(root, by: str = ORCH) -> dict:
    from core.orchestrator import board_exec
    return board_exec.tick(root, by=by)


def propose(root, by: str = ORCH) -> dict:
    from core.orchestrator import board_exec
    return board_exec.propose(root, by=by)


def view(root, *, money: bool = True) -> dict:
    """GET desk/board: the cards and the level, read only (no pull, no orchestrator run)."""
    st = _load(root)
    cards = [c if c.get("explain") else {**c, "explain": _explain(c, None, root)} for c in list_cards(root)]  # older cards
    if not money:
        sym = symbol(brand_currency(root))
        cards = [{**c, "money_at_stake": None, "explain": _no_money(c.get("explain"), sym),
                  "payload": {k: v for k, v in (c.get("payload") or {}).items() if k not in MONEY_KEYS}} for c in cards]
    counts = {s: sum(1 for c in cards if c.get("stage") == s) for s in STAGES}
    agents: dict[str, int] = {}
    modules: dict[str, int] = {}
    for c in cards:
        agents[c["agent"]] = agents.get(c["agent"], 0) + 1
        if c.get("module"):
            modules[c["module"]] = modules.get(c["module"], 0) + 1
    names = {}
    try:
        from core.orchestrator import agent_os
        names = {a["id"]: a.get("name") for a in agent_os.load_config(Path(root))["agents"]}
    except Exception:
        pass
    mode = None
    try:
        from core.console import controls
        cfg = controls.config(Path(root))
        mode = {"mode": cfg["mode"], "dry_run": cfg["dry_run"]}
    except Exception:
        pass
    return {"level": get_level(root), "levels": [{"id": lv, "says": LEVEL_WORDS[lv]} for lv in LEVELS],
            "level_by": st.get("level_by"), "level_at": st.get("level_at"), "stages": list(STAGES),
            "cards": cards, "counts": counts,
            "agents": [{"id": a, "name": names.get(a) or a.replace("_", " ").title(), "cards": n} for a, n in sorted(agents.items())],
            "modules": [{"id": m, "cards": n} for m, n in sorted(modules.items())],
            "kinds": KIND_LABEL, "updated_at": st.get("updated_at"), "last_tick": st.get("last_tick"),
            "last_propose": st.get("last_propose"), "mode": mode, "exists": board_path(root).exists()}


def _no_money(ex: dict | None, sym: str = "₹") -> dict | None:
    """The explanation for someone who may not see money: no amounts in any common currency or the brand's own
    (`sym`, e.g. "AED "), no revenue or profit outcomes."""
    if not ex:
        return ex
    import re
    cur = re.compile(r"(?:₹|[A-Z]{0,2}\$|€|£|¥|" + re.escape(sym.strip()) + r")\s?[\d,]+")
    out = {**ex, "outcomes": {**(ex.get("outcomes") or {}), "revenue": "", "profit": ""}}
    for k in ("evidence", "steps", "pros", "cons"):
        out[k] = [x for x in ex.get(k) or [] if not cur.search(str(x))]
    for k in ("headline", "summary", "why", "if_nothing", "touches", "undo"):
        out[k] = cur.sub("an amount", str(ex.get(k) or ""))
    c = dict(ex.get("confidence") or {})
    c["why"] = cur.sub("an amount", str(c.get("why") or ""))
    out["confidence"] = c
    return out


MONEY_KEYS = {"budget_now", "budget_after", "spend", "revenue_at_stake", "money", "gp_at_stake", "daily_budget",
              "weekly_upside", "spend_week", "spend_7d", "edit"}


def stamp(root, **fields) -> None:
    """Board-level fields (last_tick, last_propose)."""
    with _locked(root):
        st = _load(root)
        st.update(fields)
        _save(root, st)
