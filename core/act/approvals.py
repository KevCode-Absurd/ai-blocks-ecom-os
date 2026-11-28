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
from urllib.parse import parse_qs

from core.act import notify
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
        from core.eval import decision_cases  # noqa: PLC0415
        case = decision_cases.on_decision(con, ticket_id, decision, actor, channel, why, edit=edit, root=root)
        if case:
            out["eval_case"] = case["id"]
    except Exception:  # noqa: BLE001  (the ledger event is the decision; the eval case is a copy for the evals)
        pass
    return out


def note_whatsapp_inbound(root, body: bytes) -> bool:
    """After a verified WhatsApp webhook: save when the owner last wrote, which opens Meta's 24-hour window for reply
    buttons (outside it the agent uses the approved template)."""
    from pathlib import Path  # noqa: PLC0415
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


def why_text(tickets: dict, ticket_id: str) -> str:
    t = tickets.get(ticket_id)
    if not t:
        return f"{ticket_id} is not in the current run."
    c = notify.card(t)
    checks = [f"{x['rule']}: {x['reason']}" for x in (t.get("validator") or {}).get("checks", []) if x["status"] != "SKIP"]
    return "\n".join([c["title"], c["why"], *c["facts"], c["money"], "Checks passed:", *checks])


# ------------------------------------------------------------------ Slack

def slack_signature_ok(secret: str, headers: dict, body: bytes, now: float | None = None) -> bool:
    h = {k.lower(): v for k, v in headers.items()}
    ts, sig = h.get("x-slack-request-timestamp", ""), h.get("x-slack-signature", "")
    if not ts.isdigit() or abs((now or time.time()) - int(ts)) > SLACK_MAX_AGE_S:
        return False
    base = b"v0:" + ts.encode() + b":" + body
    good = "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return hmac.compare_digest(good, sig)


def handle_slack(con, body: bytes, headers: dict, secret: str, approvers: list[str], tickets: dict,
                 now: float | None = None) -> dict:
    if not slack_signature_ok(secret, headers, body, now):
        return {"ok": False, "status": 401, "message": "bad Slack signature"}
    payload = json.loads(parse_qs(body.decode())["payload"][0])
    user = payload.get("user", {}).get("id", "")
    act = (payload.get("actions") or [{}])[0]
    ticket_id, aid = act.get("value", ""), act.get("action_id", "")
    if aid == "aib_why":
        return {"ok": True, "status": 200, "message": why_text(tickets, ticket_id)}
    if user not in approvers:
        return {"ok": False, "status": 403, "message": "You are not on this brand's approver list."}
    decision = {"aib_approve": "approved", "aib_reject": "rejected"}.get(aid)
    if not decision:
        return {"ok": False, "status": 400, "message": "unknown button"}
    r = record(con, ticket_id, decision, f"slack:{user}", "slack")
    if r["ok"] and ticket_id in tickets:      # what the serve step posts to response_url: the card, buttons gone
        r["slack_reply"] = notify.slack_after(notify.card(tickets[ticket_id]), decision, user)
        r["response_url"] = payload.get("response_url", "")
    return r


# ------------------------------------------------------------------ WhatsApp

def whatsapp_signature_ok(app_secret: str, headers: dict, body: bytes) -> bool:
    sig = {k.lower(): v for k, v in headers.items()}.get("x-hub-signature-256", "")
    good = "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(good, sig)


def handle_whatsapp(con, body: bytes, headers: dict, app_secret: str, approver_hashes: list[str], tickets: dict) -> dict:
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
                    out.append({"ok": True, "status": 200, "message": why_text(tickets, ticket_id)})
                    continue
                if hashed(m.get("from", "")) not in approver_hashes:
                    out.append({"ok": False, "status": 403, "message": "number not on the approver list"})
                    continue
                decision = {"approve": "approved", "reject": "rejected"}.get(verb)
                if decision:
                    out.append(record(con, ticket_id, decision, f"whatsapp:{hashed(m['from'])[:10]}", "whatsapp"))
    return out[0] if len(out) == 1 else {"ok": True, "status": 200, "results": out}


# ------------------------------------------------------------------ Teams and email (signed one-time links)

def handle_link(con, token: str, secret: str, who: str, channel: str, now: float | None = None) -> dict:
    """`who` is the signed-in approver the link page asks for (Teams: the Microsoft account; email: the address the
    card went to). The link alone is not enough twice: once the ticket is decided, every later tap is refused."""
    got = notify.read_link(secret, token, now)
    if not got:
        return {"ok": False, "status": 401, "message": "This link is not valid or has expired."}
    ticket_id, decision = got
    return record(con, ticket_id, decision, f"{channel}:{who}", channel)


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


def parse_reply(text: str, n: int) -> dict:
    """{'decisions': {1: 'approved', ...}} or {'error': ...}. Lines like YES, YES ALL, YES 1 3, YES 1,3, NO 2, NO."""
    got: dict[int, str] = {}
    for raw in text.splitlines():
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
    import email  # noqa: PLC0415
    from email import policy  # noqa: PLC0415
    from email.utils import parseaddr  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415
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
    parsed = parse_reply(reply_text(msg), len(batch["tickets"]))
    if "error" in parsed:
        return {"ok": False, "status": 400, "message": parsed["error"]}
    results = []
    for k, decision in sorted(parsed["decisions"].items()):
        tid = batch["tickets"][str(k)]
        r = record(con, tid, decision, f"email:{sender}", "email", why=f"reply to batch {batch['batch_id']}")
        results.append({"n": k, "ticket_id": tid, "decision": decision, **r})
    waiting = [batch["tickets"][k] for k in batch["tickets"] if int(k) not in parsed["decisions"]]
    summary = "; ".join(f"{r['n']} {r['decision']}" + ("" if r["ok"] else " (already decided)") for r in results)
    return {"ok": True, "status": 200, "batch": batch["batch_id"], "results": results, "still_waiting": waiting,
            "message": f"Recorded: {summary}." + (f" Still waiting: {len(waiting)}." if waiting else "")}


def poll_imap(con, root, env: dict, cfg: dict, imap=None) -> list[dict]:
    """Read unread replies to approval emails from the agent's mailbox (IMAP_URL=imaps://user:app-password@host:993),
    record them, and mark them read. `imap` is for tests."""
    from urllib.parse import unquote, urlparse  # noqa: PLC0415
    secret = env.get("APPROVAL_LINK_SECRET", "")
    if imap is None:
        import imaplib  # noqa: PLC0415
        from core.act.notify import mail_settings  # noqa: PLC0415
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
    except Exception:  # noqa: BLE001
        pass
    return out
