"""Turn a tap in Slack, WhatsApp, Teams or email into a signed `approved` or `rejected` event in the decision ledger.

Every handler checks the request really came from that platform (Slack signing secret, WhatsApp app secret, our own
signed link for Teams and email) and that the person is on the brand's approver list, then writes one ledger event
with the person and the channel. A ticket decided once cannot be decided again from a stale card.

    python -m core.act serve <brand> --port 8787     a small HTTP endpoint for all four (put it behind https)
    python -m core.act inbox <brand>                  read email replies (YES / YES 1 3 / NO 2) to batch emails
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from pathlib import Path
from urllib.parse import parse_qs

from core.act import notify
from core.engine.currency import brand_currency
from core.memory.episodic_ledger import append_event

SLACK_MAX_AGE_S = 300


def hashed(number: str) -> str:
    """Approver phone numbers are kept only as SHA-256 of their digits."""
    return hashlib.sha256("".join(ch for ch in str(number) if ch.isdigit()).encode()).hexdigest()


def decided(con, ticket_id: str) -> str | None:
    r = con.execute("SELECT event_type FROM decision_ledger WHERE ticket_id = ? AND event_type IN "
                    "('approved','rejected') ORDER BY seq DESC LIMIT 1", [ticket_id]).fetchone()
    return r[0] if r else None


def record(con, ticket_id: str, decision: str, actor: str, channel: str, why: str = "", *, edit: dict | None = None,
           root=None) -> dict:
    """One approved or rejected event (`edit`: what the owner changed before approving). Every decision from a person
    also becomes an owner-labelled eval case (core/eval/decision_cases.py); a case that cannot be saved never stops
    the decision."""
    prior = decided(con, ticket_id)
    if prior:
        return {"ok": False, "status": 409, "message": f"{ticket_id} was already {prior}."}
    payload = {"why": why, "channel": channel, "at_unix": int(time.time())}
    if edit:
        payload["edit"] = edit
    append_event(con, ticket_id=ticket_id, event_type=decision, actor=actor, payload=payload)
    out = {"ok": True, "status": 200, "message": f"{ticket_id} {decision}{' with your edit' if edit else ''} by {actor}."}
    try:
        from core.eval import decision_cases
        case = decision_cases.on_decision(con, ticket_id, decision, actor, channel, why, edit=edit, root=root)
        if case:
            out["eval_case"] = case["id"]
    except Exception:
        pass
    _board_hook(con, ticket_id, decision, actor, why, root)
    return out


def _board_hook(con, ticket_id: str, decision: str, actor: str, why: str, root=None) -> None:
    """PRD 21: the Agent Board follows the ledger. A card waiting on this ticket moves to the same decision (no
    warehouse access there: this connection is still open). Never stops the decision."""
    try:
        from pathlib import Path as _P
        from core.eval import decision_cases
        from core.orchestrator import board_exec
        r = _P(root) if root else decision_cases._root_of(con)
        if r is not None:
            board_exec.on_ledger_decision(r, ticket_id, decision, actor, why)
    except Exception:
        pass


def note_whatsapp_inbound(root, body: bytes) -> bool:
    """After a verified WhatsApp webhook: save when the owner last wrote, which opens Meta's 24-hour window for reply
    buttons (outside it the agent uses the approved template)."""
    from pathlib import Path
    try:
        data = json.loads(body)
        ts = max(int(m.get("timestamp") or 0) for e in data.get("entry", []) for ch in e.get("changes", [])
                 for m in (ch.get("value", {}).get("messages") or []))
    except (ValueError, TypeError):
        return False
    if not ts:
        return False
    p = Path(root) / "outputs" / "act" / "whatsapp_last_inbound.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"at_unix": ts}), encoding="utf-8")
    return True


def why_text(tickets: dict, ticket_id: str, cur: str = "INR") -> str:
    t = tickets.get(ticket_id)
    if not t:
        return f"{ticket_id} is not in the current run."
    c = notify.card(t, cur=cur)
    checks = [CHECK_WORDS.get(x["rule"]) or x["reason"] for x in (t.get("validator") or {}).get("checks", [])
              if x["status"] == "PASS"]
    lines = [f"*Why the agent suggests: {c['title']}*", c["why"]]
    if c.get("detail"):
        lines += ["", "*The numbers*", *[f"• {d}" for d in c["detail"]]]
    if c.get("money"):
        lines += ["", c["money"]]
    if c.get("happens"):
        lines += ["", f"*If you approve:* {c['happens']}"]
    lines += [f"*To undo:* {c['undo']}"]
    if c.get("sure"):
        lines += [f"*How sure:* {c['sure']}"]
    if checks:
        lines += ["", "*Safety checks it passed*", *[f"✓ {x}" for x in dict.fromkeys(checks)]]
    return "\n".join(lines)


# The agent's rule checks, said the way an owner or media buyer would say them (rules.md has the full rule text)
CHECK_WORDS = {
    "R2 owner approval": "Nothing goes live in Meta without your yes.",
    "R3 max daily spend": "Stays under your daily spend limit.",
    "R4 max scale step": "Raises budget by no more than the step you allow (20%).",
    "R5 kill floor": "Doesn't pause anything that is still earning above your floor.",
    "R6 signal gate": "Your tracking is good enough for this kind of change.",
    "R8 margin tier named": "Profit is worked out from your real product costs.",
    "R16 no simulated evidence": "Based on your real account data, not estimates.",
    "R10-13 Meta API payload": "The change is in a form Meta accepts.",
    "R21-22 compliance": "The ad text passes Meta's ad rules.",
    "R23 sale-only winners": "Not based on results that only happened during a sale.",
}


# ------------------------------------------------------------------ Slack

def slack_signature_ok(secret: str, headers: dict, body: bytes, now: float | None = None) -> bool:
    h = {k.lower(): v for k, v in headers.items()}
    ts, sig = h.get("x-slack-request-timestamp", ""), h.get("x-slack-signature", "")
    if not ts.isdigit() or abs((now or time.time()) - int(ts)) > SLACK_MAX_AGE_S:
        return False
    base = b"v0:" + ts.encode() + b":" + body
    good = "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return hmac.compare_digest(good, sig)


REJECT_REASONS = [
    ("numbers", "The numbers look wrong"),
    ("timing", "Bad timing (a sale, launch or stock issue is coming)"),
    ("strategy", "I don't agree with the approach"),
    ("done", "We already did this, or are doing it"),
    ("other", "Something else"),
]


def reason_modal(ticket_id: str, title: str, channel: str = "", ts: str = "") -> dict:
    """The Slack form that opens after Reject: why not? The answer goes to the agent's memory."""
    return {"type": "modal", "callback_id": "aib_reject_reason",
            "private_metadata": json.dumps({"t": ticket_id, "c": channel, "ts": ts}),
            "title": {"type": "plain_text", "text": "Why not?"},
            "submit": {"type": "plain_text", "text": "Save reason"},
            "close": {"type": "plain_text", "text": "Skip"},
            "blocks": [
                {"type": "section", "text": {"type": "mrkdwn", "text": f"You rejected *{title[:200]}*. Tell the agent why, so it "
                                                                         "learns what you want and suggests better next time."}},
                {"type": "input", "block_id": "kind", "label": {"type": "plain_text", "text": "Main reason"},
                 "element": {"type": "radio_buttons", "action_id": "v", "options": [
                     {"text": {"type": "plain_text", "text": label}, "value": key} for key, label in REJECT_REASONS]}},
                {"type": "input", "block_id": "note", "optional": True, "label": {"type": "plain_text", "text": "In your words"},
                 "element": {"type": "plain_text_input", "action_id": "v", "multiline": True,
                             "placeholder": {"type": "plain_text", "text": "e.g. Men 25-34 buy gifts in December, keep them for now"}}},
            ]}


def save_reject_reason(root, ticket: dict | None, ticket_id: str, kind: str, note: str, who: str) -> dict:
    """Keep the owner's reason: one dated episode (what was rejected and why) and, when they wrote something, one
    owner fact the agent reads before suggesting something similar again."""
    from datetime import date
    from core.memory import agent_memory as mem
    label = dict(REJECT_REASONS).get(kind, "No reason picked")
    title = notify.card(ticket, cur=brand_currency(root))["title"] if ticket else ticket_id
    why = label + (f": {note.strip()}" if note and note.strip() else "")
    out = {"label": label, "why": why}
    mem.record_episode(root, key=f"reject-reason:{ticket_id}", date=date.today(), kind="decision",
                       what=f"Owner rejected: {title}", why=why, source="owner", who=who, actor_type="owner",
                       action=(ticket or {}).get("action"), entities=[(ticket or {}).get("entity_id") or ""])
    if note and note.strip():
        f = mem.remember_fact(root, f"When the agent suggested \"{title}\", the owner said no: {note.strip()}",
                              source="owner", kind="preference", subject=(ticket or {}).get("entity_id") or "account", by=who)
        out["fact"] = f.get("id")
    return out


def handle_slack(con, body: bytes, headers: dict, secret: str, approvers: list[str], tickets: dict,
                 now: float | None = None, root=None) -> dict:
    if not slack_signature_ok(secret, headers, body, now):
        return {"ok": False, "status": 401, "message": "bad Slack signature"}
    payload = json.loads(parse_qs(body.decode())["payload"][0])
    user = payload.get("user", {}).get("id", "")
    if payload.get("type") == "view_submission" and (payload.get("view") or {}).get("callback_id") == "aib_reject_reason":
        if user not in approvers:
            return {"ok": False, "status": 403, "message": "You are not on this brand's approver list."}
        v = payload["view"]
        meta = json.loads(v.get("private_metadata") or "{}")
        vals = (v.get("state") or {}).get("values") or {}
        kind = ((vals.get("kind") or {}).get("v") or {}).get("selected_option") or {}
        note = ((vals.get("note") or {}).get("v") or {}).get("value") or ""
        tid = meta.get("t", "")
        saved = save_reject_reason(root, tickets.get(tid), tid, kind.get("value", ""), note, f"slack:{user}") if root else {}
        reply = (f"Thanks <@{user}>. Noted why you said no: _{saved.get('why', '')}_\n"
                 "The agent keeps this in its memory and checks it before suggesting something similar again.")
        return {"ok": True, "status": 200, "message": "", "thread_reply": {"channel": meta.get("c"), "thread_ts": meta.get("ts"), "text": reply}}
    act = (payload.get("actions") or [{}])[0]
    ticket_id, aid = act.get("value", ""), act.get("action_id", "")
    if aid == "aib_why":   # Slack ignores a button's HTTP reply body: the answer goes back through response_url,
        txt = why_text(tickets, ticket_id, brand_currency(root) if root else "INR")   # only to the person who tapped, and the card stays as it is
        return {"ok": True, "status": 200, "message": txt, "response_url": payload.get("response_url", ""),
                "slack_reply": {"response_type": "ephemeral", "replace_original": False, "text": txt}}
    if user not in approvers:
        return {"ok": False, "status": 403, "message": "You are not on this brand's approver list."}
    decision = {"aib_approve": "approved", "aib_reject": "rejected"}.get(aid)
    if not decision:
        return {"ok": False, "status": 400, "message": "unknown button"}
    r = record(con, ticket_id, decision, f"slack:{user}", "slack", root=root)
    if r["ok"] and ticket_id in tickets:      # what the serve step posts to response_url: the card, buttons gone
        r["slack_reply"] = notify.slack_after(notify.card(tickets[ticket_id], cur=brand_currency(root) if root else "INR"), decision, user,
                                              dry_run=_dry_run(root), action=tickets[ticket_id].get("action"))
        r["response_url"] = payload.get("response_url", "")
        if decision == "rejected" and payload.get("trigger_id"):   # ask why, in a small form
            msg = payload.get("container") or {}
            r["open_modal"] = {"trigger_id": payload["trigger_id"],
                               "view": reason_modal(ticket_id, notify.card(tickets[ticket_id])["title"],
                                                    msg.get("channel_id") or (payload.get("channel") or {}).get("id", ""),
                                                    msg.get("message_ts", ""))}
    return r


def _dry_run(root) -> bool:
    try:
        from core.engine.tuning import Tuning
        return bool(Tuning(root).get("act.dry_run", True)) if root else True
    except Exception:
        return True


# ------------------------------------------------------------------ WhatsApp

def whatsapp_signature_ok(app_secret: str, headers: dict, body: bytes) -> bool:
    sig = {k.lower(): v for k, v in headers.items()}.get("x-hub-signature-256", "")
    good = "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(good, sig)


def handle_whatsapp(con, body: bytes, headers: dict, app_secret: str, approver_hashes: list[str], tickets: dict, root=None) -> dict:
    if not whatsapp_signature_ok(app_secret, headers, body):
        return {"ok": False, "status": 401, "message": "bad WhatsApp signature"}
    data = json.loads(body)
    out = []
    for e in data.get("entry", []):
        for ch in e.get("changes", []):
            for m in ch.get("value", {}).get("messages", []) or []:
                reply = (m.get("interactive", {}).get("button_reply", {}).get("id")
                         or m.get("button", {}).get("payload", ""))           # template quick reply
                if ":" not in reply:
                    continue
                verb, ticket_id = reply.split(":", 1)
                if verb == "why":
                    out.append({"ok": True, "status": 200, "message": why_text(tickets, ticket_id, brand_currency(root) if root else "INR")})
                    continue
                if hashed(m.get("from", "")) not in approver_hashes:
                    out.append({"ok": False, "status": 403, "message": "number not on the approver list"})
                    continue
                decision = {"approve": "approved", "reject": "rejected"}.get(verb)
                if decision:
                    out.append(record(con, ticket_id, decision, f"whatsapp:{hashed(m['from'])[:10]}", "whatsapp"))
    return out[0] if len(out) == 1 else {"ok": True, "status": 200, "results": out}


# ------------------------------------------------------------------ Teams and email (signed one-time links)

def handle_link(
    con,
    token: str,
    secret: str,
    who: str,
    channel: str,
    now: float | None = None,
    allowed_approvers: set[str] | None = None,
    root: Path | None = None,
) -> dict:
    """`who` is the signed-in approver the link page asks for (Teams: the Microsoft account; email: the address the
    card went to). The link alone is not enough twice: once the ticket is decided, every later tap is refused."""
    got = notify.read_link(secret, token, now)
    if not got:
        return {"ok": False, "status": 401, "message": "This link is not valid or has expired."}
    if allowed_approvers is not None and who not in allowed_approvers:
        return {"ok": False, "status": 403, "message": "approver not on the allowed approver list"}
    ticket_id, decision = got
    return record(con, ticket_id, decision, f"{channel}:{who}", channel, root=root)


# ------------------------------------------------------------------ email batch replies (YES / YES 1 3 / NO 2)

BATCH_TTL_S = 72 * 3600
_VERBS = {"yes": "approved", "y": "approved", "approve": "approved", "approved": "approved", "ok": "approved",
          "no": "rejected", "n": "rejected", "reject": "rejected", "rejected": "rejected"}
_QUOTE = re.compile(r"^(>|on .+wrote:\s*$|-{2,}\s*original message|from:\s|sent from my )", re.I)


def reply_text(msg) -> str:
    """The new text of a reply: the plain-text part, cut where the quoted email starts."""
    part = msg.get_body(preferencelist=("plain",)) if hasattr(msg, "get_body") else None
    text = part.get_content() if part is not None else (msg.get_payload(decode=True) or b"").decode("utf-8", "replace")
    keep = []
    for line in text.splitlines():
        if _QUOTE.match(line.strip()):
            break
        keep.append(line)
    return "\n".join(keep)


_NEXT_VERB = re.compile(r"(?:[,;/.]\s*|(?<=\d)\s+)(?=(?:yes|no|y|n|approve|approved|reject|rejected|ok)\b\s*(?:\d|all\b|$))",
                        re.I | re.M)


def split_clauses(text: str) -> str:
    """'YES 1 3, NO 2 because ...' -> one command per line, so a NO on the same line as a YES is never read as part
    of the YES (10 Dec: 'YES 1 3, NO 2' used to approve all three)."""
    return _NEXT_VERB.sub("\n", text or "")


def parse_reply(text: str, n: int) -> dict:
    """{'decisions': {1: 'approved', ...}} or {'error': ...}. Lines like YES, YES ALL, YES 1 3, YES 1,3, NO 2, NO;
    several on one line ('YES 1 3, NO 2') are split first."""
    got: dict[int, str] = {}
    for raw in split_clauses(text).splitlines():
        words = re.findall(r"[a-z]+|\d+", raw.lower())
        if not words:
            continue
        if words[0] not in _VERBS:
            if got:
                break          # the command lines are over; the rest is a note or a signature
            continue
        verb = _VERBS[words[0]]
        nums = [int(w) for w in words[1:] if w.isdigit()]
        rest = [w for w in words[1:] if not w.isdigit() and w not in ("all", "and", "to", "please", "everything")]
        if rest and not nums:
            return {"error": f"I could not read “{raw.strip()}”. Reply YES, YES 1 3 or NO 2."}
        targets = nums or list(range(1, n + 1))
        for k in targets:
            if not 1 <= k <= n:
                return {"error": f"There is no change number {k}; this email had {n}."}
            if got.get(k, verb) != verb:
                return {"error": f"Change {k} was both approved and rejected; nothing was recorded."}
            got[k] = verb
    if not got:
        return {"error": "No YES or NO found at the top of the reply; nothing was recorded."}
    return {"decisions": got}


def sender_verified(msg, addr: str) -> tuple[bool | None, str]:
    """True when the receiving mail server says the sender's domain passed DMARC or DKIM; False when it failed;
    None when there is no Authentication-Results header (for example a reply sent from the same mailbox)."""
    dom = addr.rsplit("@", 1)[-1].lower()
    heads = [str(h).lower() for h in (msg.get_all("Authentication-Results") or [])]
    if not heads:
        return None, "no Authentication-Results header"
    blob = " ".join(heads)
    if "dmarc=pass" in blob or re.search(rf"dkim=pass[^;]*header\.(i=@|d=){re.escape(dom)}", blob):
        return True, "dmarc or dkim pass"
    return False, "the sender's domain did not pass DMARC or DKIM"


def handle_email_reply(con, root, raw: bytes, cfg: dict, secret: str, now: float | None = None) -> dict:
    import email
    from email import policy
    from email.utils import parseaddr
    from pathlib import Path
    msg = email.message_from_bytes(raw, policy=policy.default)
    m = notify.BATCH_SUBJECT.search(str(msg.get("Subject", "")))
    if not m or not hmac.compare_digest(notify.batch_token(secret, m.group(1)), m.group(2)):
        return {"ok": False, "status": 401, "message": "Not a reply to one of our approval emails."}
    bp = Path(root) / "outputs" / "act" / "outbox" / f"batch_{m.group(1)}.json"
    if not bp.exists():
        return {"ok": False, "status": 404, "message": f"Batch {m.group(1)} is not known here."}
    batch = json.loads(bp.read_text(encoding="utf-8"))
    if (now or time.time()) - batch["created_unix"] > BATCH_TTL_S:
        return {"ok": False, "status": 410, "message": "This approval email is older than 72 hours; wait for the next one."}
    sender = parseaddr(str(msg.get("From", "")))[1].lower()
    approvers = [a.lower() for a in (cfg.get("email_approvers") or cfg.get("link_approvers") or [])]
    if sender not in approvers:
        return {"ok": False, "status": 403, "message": f"{sender or 'The sender'} is not on this brand's approver list."}
    ok, why = sender_verified(msg, sender)
    if ok is False or (ok is None and not cfg.get("email_allow_unverified_sender")):
        return {"ok": False, "status": 401, "message": f"Could not confirm the reply came from {sender}: {why}."}
    # the communications agent reads the reply: plain YES 1 3 by rule, anything with words or reasons by the model
    from core.alwayson import comms
    tickets = {}
    try:
        full = json.loads((Path(root) / "outputs" / "act" / "tickets.json").read_text(encoding="utf-8"))
        tickets = {t.get("ticket_id"): t for t in (full if isinstance(full, list) else full.values()) if isinstance(t, dict)}
    except (OSError, ValueError):
        pass
    cur = brand_currency(root)
    titles = {tid: notify.card(tickets[tid], cur=cur)["title"] for tid in batch["tickets"].values() if tid in tickets}
    parsed = comms.read_reply(root, reply_text(msg), batch["tickets"], titles)
    if "error" in parsed:
        return {"ok": False, "status": 400, "message": parsed["error"]}
    results = []
    who = f"email:{sender}"
    for k, decision in sorted(parsed["decisions"].items()):
        tid = batch["tickets"][str(k)]
        reason = (parsed.get("reasons") or {}).get(k, "")
        r = record(con, tid, decision, who, "email", why=reason or f"reply to batch {batch['batch_id']}")
        if decision == "rejected" and r.get("ok"):
            try:      # the reason goes to memory, so the agents do not suggest the same thing the same way again
                save_reject_reason(root, tickets.get(tid), tid, "other" if reason else "", reason, who)
            except Exception:
                pass
        comms.log_decision(root, tid, decision, reason, who)
        results.append({"n": k, "ticket_id": tid, "decision": decision, "reason": reason, "title": titles.get(tid, tid), **r})
    waiting = [batch["tickets"][k] for k in batch["tickets"] if int(k) not in parsed["decisions"]]
    lines = [f"{r['n']}. {r['title']}: {r['decision']}" + (f" (your reason is kept: {r['reason']})" if r["reason"] else "")
             + ("" if r["ok"] else " - it was already decided, so nothing changed") for r in results]
    return {"ok": True, "status": 200, "batch": batch["batch_id"], "results": results, "still_waiting": waiting,
            "question": parsed.get("question", ""), "read_by": parsed.get("read_by"),
            "message": "Recorded:\n" + "\n".join(lines) + (f"\nStill waiting for you: {len(waiting)}." if waiting else "")}


def poll_imap(con, root, env: dict, cfg: dict, imap=None) -> list[dict]:
    """Read unread replies to approval emails from the agent's mailbox (IMAP_URL=imaps://user:app-password@host:993),
    record them, and mark them read. `imap` is for tests."""
    secret = env.get("APPROVAL_LINK_SECRET", "")
    if imap is None:
        import imaplib
        from core.act.notify import mail_settings
        host, port, user, pw = mail_settings(env)["imap"]
        imap = imaplib.IMAP4_SSL(host, port)
        imap.login(user, pw)
    imap.select("INBOX")
    _, ids = imap.search(None, "UNSEEN", "SUBJECT", '"[AIB "')
    out = []
    for i in (ids[0].split() if ids and ids[0] else []):
        _, data = imap.fetch(i, "(RFC822)")
        raw = next((d[1] for d in data if isinstance(d, tuple)), b"")
        r = handle_email_reply(con, root, raw, cfg, secret)
        out.append(r)
        imap.store(i, "+FLAGS", r"\Seen")
    try:
        imap.logout()
    except Exception:
        pass
    return out
