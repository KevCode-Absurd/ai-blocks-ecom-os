"""The approval reply loop: read the owner's email replies from the agent mailbox (IMAP) and move the board cards.

Why: the approval emails' signed links pointed at this laptop, so not one pilot ticket got an answer.
A reply needs no public address. The worker calls `poll(root)` every 5 minutes:

    1. Log in to the agent mailbox (AGENT_EMAIL + AGENT_EMAIL_APP_PASSWORD from the brand's .env, IMAP over SSL to that
       address's provider; or IMAP_URL) and look only at UNSEEN mail of the last 14 days. Headers are read with
       BODY.PEEK, so nothing is marked read by looking.
    2. Keep only replies to our approval or brief emails: the signed reference token `AIB <batch>.<sig>` in the
       subject, the In-Reply-To / References (our Message-ID is <aib.<batch>.<sig>@...>) or the quoted text. The
       signature is checked against APPROVAL_LINK_SECRET, so a made-up token is refused.
    3. Keep only mail from a listed approver (approvals.yaml email_approvers, else link_approvers) whose domain passed
       DMARC or DKIM at the receiving server (approvals.sender_verified; email_allow_unverified_sender: true for tests).
    4. Read the reply: numbers + yes/no + reasons ("YES 1 3, no 2 because ..."). The communications agent's reader
       (core.alwayson.comms.read_reply: plain lines by rule, anything with words by the model) when it is there, and
       the strict rules parser (approvals.parse_reply) when it is not or it fails.
    5. Move each named card: core.orchestrator.board.move_card(root, card_id, "approved"|"rejected", by=<sender>,
       note=<reason>) (the board calls api.decide for Meta tickets). Before the board exists, api.decide records the
       decision in the ledger directly.
    6. Remember the Message-ID (outputs/act/inbox/processed.json), so a reply is used once, then mark it read. A short
       confirmation goes into the outbox (kind reply): the dispatcher sends it only while the owner's sending switch
       is on, and a copy is written to outputs/act/outbox/reply_<batch>_<n>.email.json either way.

    check(root)   a read-only login: EXAMINE the inbox (read-only), count unseen mail and replies waiting. Marks nothing.

Nothing here sends mail or flips any switch.
"""

from __future__ import annotations

import email
import hashlib
import hmac
import json
import re
import time
from datetime import datetime, timedelta
from email import policy
from email.utils import parseaddr
from pathlib import Path

from core.engine.currency import brand_currency

LOOKBACK_DAYS = 14
TTL_S = 72 * 3600          # the emails say "Replies work for 72 hours"
MAX_PER_POLL = 50
HEADERS = "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID FROM SUBJECT IN-REPLY-TO REFERENCES DATE)])"


# ------------------------------------------------------------------ state
def folder(root: Path) -> Path:
    return Path(root) / "outputs" / "act" / "inbox"


def _load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(p: Path, d) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def processed(root: Path) -> dict:
    """{message_id: {at, batch, sender, outcome, results}}"""
    d = _load(folder(root) / "processed.json", {})
    return d if isinstance(d, dict) else {}


def _remember(root: Path, mid: str, rec: dict) -> None:
    d = processed(root)
    d[mid] = {**rec, "at": datetime.now().isoformat(timespec="seconds")}
    if len(d) > 2000:                         # keep the newest 2,000
        d = dict(sorted(d.items(), key=lambda kv: str(kv[1].get("at", "")))[-2000:])
    _save(folder(root) / "processed.json", d)


def status(root: Path) -> dict:
    """The last poll and the last check, for the Approval channels screen."""
    return _load(folder(root) / "status.json", {}) or {}


def _status(root: Path, key: str, rec: dict) -> None:
    d = status(root)
    d[key] = {**rec, "at": datetime.now().isoformat(timespec="seconds")}
    _save(folder(root) / "status.json", d)


def answered(root: Path) -> dict:
    """{ticket_or_card_id: {decision, by, at, batch}} from every reply used so far."""
    out = {}
    for mid, r in processed(root).items():
        for x in r.get("results") or []:
            if x.get("card_id") and x.get("moved"):
                out[x["card_id"]] = {"decision": x.get("decision"), "by": r.get("sender"), "at": r.get("at"),
                                     "batch": r.get("batch")}
    return out


# ------------------------------------------------------------------ matching
def approvers(cfg: dict) -> list[str]:
    return [str(a).strip().lower() for a in (cfg.get("email_approvers") or cfg.get("link_approvers") or []) if a]


def find_ref(msg, secret: str) -> str | None:
    """The batch id a reply belongs to, when it carries our signed token (subject, In-Reply-To / References, or the
    quoted text of our email). None when it carries none, or only a forged one."""
    from core.act import notify
    cands = []
    m = notify.BATCH_SUBJECT.search(str(msg.get("Subject", "")))
    if m:
        cands.append(m.groups())
    for h in ("In-Reply-To", "References"):
        cands += notify.BATCH_MSGID.findall(str(msg.get(h, "") or ""))
    if not cands:
        try:
            part = msg.get_body(preferencelist=("plain",)) if hasattr(msg, "get_body") else None
            text = part.get_content() if part is not None else ""
        except Exception:
            text = ""
        cands += notify.BATCH_REF.findall(text or "")
    for batch_id, tok in cands:
        if secret and hmac.compare_digest(notify.batch_token(secret, batch_id), tok):
            return batch_id
    return None


def _mid(msg, raw: bytes) -> str:
    mid = str(msg.get("Message-ID", "") or "").strip()
    return mid or "sha1:" + hashlib.sha1(raw).hexdigest()


# ------------------------------------------------------------------ reading the reply
def read(root: Path, text: str, numbered: dict, titles: dict, reader=None) -> dict:
    """{'decisions': {n: 'approved'|'rejected'}, 'reasons': {n: str}, 'question': str, 'read_by': ...} or {'error'}.
    reader: None = the communications agent's reader (rules first, the model for words), 'rules' = the strict rules
    parser only, or a callable(root, text, numbered, titles) for tests."""
    from core.act import approvals
    n = len(numbered)
    if reader == "rules":
        r = approvals.parse_reply(text, n)
        return {**r, "reasons": _rule_reasons(text, r.get("decisions") or {}), "question": "", "read_by": "rules"} \
            if "error" not in r else r
    try:
        if callable(reader):
            return reader(root, text, numbered, titles)
        from core.alwayson import comms
        return comms.read_reply(root, text, numbered, titles)
    except Exception as e:     # the model path failed outright: the strict rules decide, or nothing is recorded
        r = approvals.parse_reply(text, n)
        if "error" in r:
            return {"error": r["error"] + f" (the reader failed: {type(e).__name__})"}
        return {**r, "reasons": _rule_reasons(text, r["decisions"]), "question": "", "read_by": "rules"}


def _rule_reasons(text: str, decisions: dict) -> dict:
    """'NO 2 because it is our best seller' -> {2: 'it is our best seller'}: the words after because / as / since on a
    line that names the numbers. Only for rejected numbers."""
    from core.act import approvals
    out = {}
    for line in approvals.split_clauses(text).splitlines():
        m = re.match(r"\s*(no|n|reject(?:ed)?)\b([\d\s,and]*)\b(?:because|as|since|-|:)\s*(.+)$", line, re.I)
        if not m:
            continue
        nums = [int(x) for x in re.findall(r"\d+", m.group(2))] or [k for k, v in decisions.items() if v == "rejected"]
        for k in nums:
            if decisions.get(k) == "rejected":
                out[k] = m.group(3).strip()[:500]
    return out


def _reply_text(msg) -> str:
    from core.act import approvals
    try:
        return approvals.reply_text(msg)
    except Exception:
        return ""


# ------------------------------------------------------------------ moving the cards
NO_REASON = "No reason given in the email reply"


def move(root: Path, card_id: str, decision: str, by: str, note: str) -> dict:
    """Move one board card. A numbered item is a board card id or a Meta ticket id; a ticket's card is found by its
    ticket_id. The board (core.orchestrator.board, imported lazily) decides a Meta ticket in the ledger first
    (api.decide). With no board card, api.decide records the decision and the ledger hook moves any card."""
    note = note or ("" if decision == "approved" else NO_REASON)     # the board wants a reason for a no
    try:
        from core.orchestrator import board
    except ImportError:
        board = None
    if board is not None and hasattr(board, "move_card"):
        cid = None
        try:
            hit = board.find_card(root, ticket_id=card_id) if hasattr(board, "find_card") else None
            cid = (hit or {}).get("id")
            if not cid:
                board.get_card(root, card_id)
                cid = card_id
        except (ValueError, KeyError, OSError):
            cid = None                 # not on the board: the ledger below
        if cid:
            try:
                r = board.move_card(root, cid, decision, by=by, note=note)
                return {"moved": (r or {}).get("stage") == decision, "via": "board", "board_card": cid}
            except ValueError as e:
                return {"moved": False, "via": "board", "board_card": cid, "message": str(e)[:300]}
    try:
        from core.console import api
        r = api.decide(root, card_id, decision, by, note)
        return {"moved": bool(r.get("ok")), "via": "ledger", **({} if r.get("ok") else {"message": r.get("message")})}
    except ValueError as e:
        return {"moved": False, "via": "ledger", "message": str(e)[:300]}
    except Exception as e:
        return {"moved": False, "via": "ledger", "message": f"{type(e).__name__}: {str(e)[:200]}"}


# ------------------------------------------------------------------ one message
def handle(root: Path, raw: bytes, cfg: dict, env: dict, *, now: float | None = None, reader=None, mover=None,
           con=None) -> dict:
    """Use one raw reply. {'outcome': 'recorded'|'already'|'not_ours'|'refused'|'unreadable'|'expired', ...}.
    Every outcome but not_ours is remembered by Message-ID, so the same mail is never used (or refused) twice."""
    root = Path(root)
    msg = email.message_from_bytes(raw, policy=policy.default)
    mid = _mid(msg, raw)
    if mid in processed(root):
        return {"outcome": "already", "message_id": mid}
    secret = env.get("APPROVAL_LINK_SECRET", "")
    batch_id = find_ref(msg, secret)
    if not batch_id:
        return {"outcome": "not_ours", "message_id": mid}
    sender = parseaddr(str(msg.get("From", "")))[1].strip().lower()

    def done(outcome: str, message: str, **extra) -> dict:
        rec = {"outcome": outcome, "batch": batch_id, "sender": sender, "message": message, **extra}
        _remember(root, mid, rec)
        return {**rec, "message_id": mid}

    if sender not in approvers(cfg):
        return done("refused", f"{sender or 'The sender'} is not on this brand's approver list.")
    from core.act import approvals
    ok, why = approvals.sender_verified(msg, sender)
    if ok is False or (ok is None and not cfg.get("email_allow_unverified_sender")):
        return done("refused", f"Could not confirm the reply came from {sender}: {why}.")
    bp = root / "outputs" / "act" / "outbox" / f"batch_{batch_id}.json"
    batch = _load(bp, None)
    if not isinstance(batch, dict) or not batch.get("tickets"):
        return done("refused", f"Approval email {batch_id} is not known for this brand.")
    ttl = float(cfg.get("email_reply_ttl_hours") or TTL_S / 3600) * 3600
    if (now or time.time()) - float(batch.get("created_unix") or 0) > ttl:
        return done("expired", "This approval email is older than 72 hours. The changes are still on the Board; "
                               "answer the next email or use the app.")
    numbered = {str(k): v for k, v in batch["tickets"].items()}
    titles = _titles(root, numbered)
    parsed = read(root, _reply_text(msg), numbered, titles, reader)
    if "error" in parsed:
        rec = done("unreadable", parsed["error"])
        _confirm(root, batch_id, mid, sender, "I could not use your reply: " + parsed["error"], con)
        return rec
    results = []
    by = f"email:{sender}"
    for k, decision in sorted((int(a), b) for a, b in (parsed.get("decisions") or {}).items()):
        cid = numbered.get(str(k))
        if not cid or decision not in ("approved", "rejected"):
            continue
        reason = str((parsed.get("reasons") or {}).get(k) or (parsed.get("reasons") or {}).get(str(k)) or "")
        r = (mover or move)(root, cid, decision, by, reason)
        results.append({"n": k, "card_id": cid, "decision": decision, "reason": reason, "title": titles.get(cid, cid), **r})
        try:
            from core.alwayson import comms
            comms.log_decision(root, cid, decision, reason, by)
        except Exception:
            pass
    named = {x["n"] for x in results}
    waiting = [numbered[k] for k in sorted(numbered, key=int) if int(k) not in named]
    lines = [f"{x['n']}. {x['title']}: {x['decision']}" + (f" (your reason is kept: {x['reason']})" if x["reason"] else "")
             + ("" if x.get("moved") else f" - not changed: {x.get('message') or 'it was already decided'}") for x in results]
    text = ("Got your reply. Recorded:\n" + "\n".join(lines) if lines else "Got your reply, but it named no change.") + \
        (f"\nStill waiting for you: {len(waiting)}." if waiting else "")
    rec = done("recorded", text, results=results, still_waiting=waiting, read_by=parsed.get("read_by"),
               question=str(parsed.get("question") or "")[:500])
    _confirm(root, batch_id, mid, sender, text, con, question=rec.get("question") or "")
    return rec


def _titles(root: Path, numbered: dict) -> dict:
    from core.act import notify
    tk = _load(Path(root) / "outputs" / "act" / "tickets.json", [])
    tk = tk.get("tickets", tk) if isinstance(tk, dict) else tk
    by_id = {t.get("ticket_id"): t for t in (tk if isinstance(tk, list) else []) if isinstance(t, dict)}
    cur, out = brand_currency(root), {}
    for cid in numbered.values():
        if cid in by_id:
            try:
                out[cid] = notify.card(by_id[cid], cur=cur)["title"]
            except Exception:
                out[cid] = cid
    return out


def _confirm(root: Path, batch_id: str, mid: str, sender: str, text: str, con=None, question: str = "") -> None:
    """The short confirmation: always a file in the outbox; a row in the always-on outbox (kind reply) when the agent's
    store is there, which the dispatcher sends only while the owner's sending switch is on. Never sent from here."""
    key = "reply:" + hashlib.sha1(mid.encode()).hexdigest()[:16]
    out = Path(root) / "outputs" / "act" / "outbox"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"reply_{batch_id}_{key[6:14]}.email.json").write_text(json.dumps(
        {"subject": f"Re: your reply ({batch_id})", "body": text, "in_reply_to": mid, "about": sender, "sent": False,
         "kind": "reply confirmation", "at_unix": int(time.time())}, indent=2, ensure_ascii=False), encoding="utf-8")
    own = con is None and (Path(root) / "alwayson.db").exists()
    try:
        if own:
            from core.alwayson import store
            con = store.connect(root)
        if con is not None:
            from core.alwayson import outbox, store
            outbox.queue(con, root, key, text, kind="reply", dedupe=False)
            if question:
                store.add_event(con, "email", key, "question", {"text": question})
    except Exception:
        pass
    finally:
        if own and con is not None:
            try:
                con.close()
            except Exception:
                pass


# ------------------------------------------------------------------ the mailbox
def _connect(env: dict, imap=None):
    if imap is not None:
        return imap
    import imaplib
    from core.act import notify
    m = notify.mail_settings(env)
    if not m.get("imap"):
        raise LookupError("no agent mailbox: add AGENT_EMAIL and AGENT_EMAIL_APP_PASSWORD (or IMAP_URL) to the brand's .env")
    host, port, user, pw = m["imap"]
    c = imaplib.IMAP4_SSL(host, port, timeout=30)
    c.login(user, pw)
    return c


def _since(now: float | None = None) -> str:
    return (datetime.fromtimestamp(now or time.time()) - timedelta(days=LOOKBACK_DAYS)).strftime("%d-%b-%Y")


def _ids(c, now: float | None = None) -> list:
    typ, data = c.search(None, "UNSEEN", "SINCE", _since(now))
    return (data[0].split() if data and data[0] else []) if typ == "OK" else []


def _fetch(c, i, what: str) -> bytes:
    typ, data = c.fetch(i, what)
    return next((d[1] for d in (data or []) if isinstance(d, tuple) and len(d) > 1), b"") if typ == "OK" else b""


def _logout(c) -> None:
    try:
        c.logout()
    except Exception:
        pass


def _head_matches(head: bytes, cfg: dict, env: dict, done: dict) -> tuple[bool, str]:
    """From the headers alone: is this a reply from an approver to one of our emails, not used yet?"""
    from core.act import notify
    h = email.message_from_bytes(head, policy=policy.default)
    mid = str(h.get("Message-ID", "") or "").strip()
    if mid and mid in done:
        return False, "already"
    sender = parseaddr(str(h.get("From", "")))[1].strip().lower()
    if sender not in approvers(cfg):
        return False, "not an approver"
    blob = " ".join(str(h.get(k, "") or "") for k in ("Subject", "In-Reply-To", "References"))
    if notify.BATCH_SUBJECT.search(blob) or notify.BATCH_MSGID.search(blob):
        return True, "ours"
    return True, "maybe"     # an approver's mail without the token in the headers: the quoted text may carry it


def poll(root, *, imap=None, now: float | None = None, mark_seen: bool = True, reader=None, mover=None, con=None) -> dict:
    """Read new replies once and move the cards. The worker's 5-minute tick calls this. Never sends mail.
    {ok, unseen, looked_at, recorded, refused, results:[...], why?}"""
    from core.act import notify, refresh
    root = Path(root)
    env = refresh.env(root)
    cfg = notify.load_config(root)
    out = {"ok": True, "unseen": 0, "looked_at": 0, "recorded": 0, "refused": 0, "results": []}
    if not approvers(cfg):
        out.update(ok=False, why="No approvers in approvals.yaml (email_approvers): no reply can count.")
        _status(root, "poll", {k: v for k, v in out.items() if k != "results"})
        return out
    if not env.get("APPROVAL_LINK_SECRET"):
        out.update(ok=False, why="APPROVAL_LINK_SECRET is missing from .env: replies cannot be checked.")
        _status(root, "poll", {k: v for k, v in out.items() if k != "results"})
        return out
    try:
        c = _connect(env, imap)
    except LookupError as e:
        out.update(ok=False, why=str(e))
        _status(root, "poll", {k: v for k, v in out.items() if k != "results"})
        return out
    except Exception as e:
        out.update(ok=False, why=f"Could not log in to the agent mailbox: {type(e).__name__}: {str(e)[:160]}")
        _status(root, "poll", {k: v for k, v in out.items() if k != "results"})
        return out
    try:
        c.select("INBOX", readonly=not mark_seen)
        ids = _ids(c, now)
        out["unseen"] = len(ids)
        done = processed(root)
        for i in ids[-MAX_PER_POLL:]:
            keep, _why = _head_matches(_fetch(c, i, HEADERS), cfg, env, done)
            if not keep:
                continue
            raw = _fetch(c, i, "(BODY.PEEK[])")
            if not raw:
                continue
            out["looked_at"] += 1
            r = handle(root, raw, cfg, env, now=now, reader=reader, mover=mover, con=con)
            if r["outcome"] == "not_ours":
                continue                       # an approver's ordinary mail: left unread, untouched
            out["results"].append({k: v for k, v in r.items() if k != "sender"} | {"sender": _mask(r.get("sender"))})
            out["recorded"] += r["outcome"] == "recorded"
            out["refused"] += r["outcome"] in ("refused", "expired", "unreadable")
            if mark_seen and r["outcome"] != "already":
                try:
                    c.store(i, "+FLAGS", r"\Seen")
                except Exception:
                    pass
    except Exception as e:
        out.update(ok=False, why=f"Reading the mailbox failed: {type(e).__name__}: {str(e)[:160]}")
    finally:
        if imap is None:
            _logout(c)
    _status(root, "poll", {k: v for k, v in out.items() if k != "results"})
    return out


def check(root, *, imap=None, now: float | None = None) -> dict:
    """A read-only look at the agent mailbox for the screen's Check button: log in, EXAMINE the inbox (read-only, so
    nothing can be marked read), count unseen mail and the replies to our emails that wait. Headers by BODY.PEEK."""
    from core.act import notify, refresh
    root = Path(root)
    env = refresh.env(root)
    cfg = notify.load_config(root)
    m = notify.mail_settings(env)
    user = (m.get("imap") or (None, None, None, None))[2]
    out = {"ok": False, "mailbox": _mask(user) if user else None, "host": (m.get("imap") or (None,))[0],
           "secret_set": bool(env.get("APPROVAL_LINK_SECRET")), "approvers": len(approvers(cfg))}
    try:
        c = _connect(env, imap)
    except LookupError as e:
        out["why"] = str(e)
        _status(root, "check", out)
        return out
    except Exception as e:
        out["why"] = f"Could not log in: {type(e).__name__}: {str(e)[:160]}"
        _status(root, "check", out)
        return out
    try:
        c.select("INBOX", readonly=True)
        ids = _ids(c, now)
        done = processed(root)
        waiting = 0
        for i in ids[-MAX_PER_POLL:]:
            keep, why = _head_matches(_fetch(c, i, HEADERS), cfg, env, done)
            waiting += keep and why == "ours"
        out.update(ok=True, unseen=len(ids), replies_waiting=waiting, lookback_days=LOOKBACK_DAYS)
    except Exception as e:
        out["why"] = f"Reading the mailbox failed: {type(e).__name__}: {str(e)[:160]}"
    finally:
        if imap is None:
            _logout(c)
    _status(root, "check", out)
    return out


def _mask(x) -> str:
    s = str(x or "")
    if "@" not in s:
        return s
    u, d = s.split("@", 1)
    return (u[:1] or "*") + "***@" + d
