"""The Approvals screen's API: how one-tap approvals reach the owner, and what each pending change would look like.

    GET  /api/approvals                        the channel in use, who may approve, which .env names are filled in
                                               (names only, never values), a preview of every pending ticket per
                                               channel, the outbox, the decision history, the setup checklists
    GET  /api/approvals/outbox?name=<file>     one outbox file (only a name the outbox lists)
    POST /api/approvals/test_email {}          while sending is off: render the approval email to the outbox and
                                               return it (nothing leaves this computer). With sending on: one test
                                               email to the owner (notify.send_test).
    POST /api/desk/approvals/imap_check {}     a read-only login to the agent mailbox (core.act.inbox.check): counts
                                               unseen mail and replies waiting; marks nothing read, sends nothing.

The reply loop (core/act/inbox.py) reads the owner's replies from the agent mailbox; no public address is needed.
Each pending card carries chips: how often it went out per channel (sent, or only written to the outbox) and whether
it was answered.

Previews are signed with a preview key, so a link copied from this screen never approves anything.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

from core.engine.currency import brand_currency

PREVIEW_SECRET = "preview-only"
PREVIEW_BASE = "https://your-approvals-address"
LABEL = {"email": "Email", "slack": "Slack", "whatsapp": "WhatsApp", "teams": "Teams"}
OUTBOX_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,120}\.json$")

# Every .env name a channel can use: (name, what it is, needed for)
ENV = {
    "email": [("AGENT_EMAIL", "The agent's own mailbox address", "send"),
              ("AGENT_EMAIL_APP_PASSWORD", "An app password for that mailbox", "send"),
              ("SMTP_URL", "Instead of the two above: smtps://user%40host:password@smtp.host:465", "send (other)"),
              ("IMAP_URL", "For reading replies when SMTP_URL is used: imaps://user%40host:password@imap.host:993", "replies (other)"),
              ("APPROVAL_LINK_SECRET", "Any long random text; signs the batch subject and the links", "approve"),
              ("APPROVAL_PUBLIC_URL", "Optional: a public https address (e.g. a Cloudflare tunnel) for Approve links", "links (optional)")],
    "slack": [("SLACK_BOT_TOKEN", "Bot User OAuth Token (starts xoxb-)", "send"),
              ("SLACK_SIGNING_SECRET", "The app's Signing Secret, so a button tap can be trusted", "approve"),
              ("SLACK_WEBHOOK_URL", "Optional: an incoming webhook for plain messages", "plain messages")],
    "whatsapp": [("WHATSAPP_TOKEN", "A permanent Cloud API access token (system user)", "send"),
                 ("WHATSAPP_PHONE_NUMBER_ID", "The phone number ID the messages come from", "send"),
                 ("WHATSAPP_OWNER_NUMBER", "Your number with country code, digits only", "send"),
                 ("WHATSAPP_APP_SECRET", "The app secret, so a button tap can be trusted", "approve"),
                 ("WHATSAPP_VERIFY_TOKEN", "Any text you choose; Meta sends it back when you save the webhook", "approve")],
    "teams": [("TEAMS_WEBHOOK_URL", "The Workflows webhook URL for the Teams channel", "send"),
              ("APPROVAL_LINK_SECRET", "Any long random text; signs the Approve and Reject links", "approve")],
}


def _env(root: Path) -> dict:
    from core.act import refresh
    return refresh.env(root)


def _switches(root: Path) -> dict:
    from core.engine.tuning import Tuning
    t = Tuning(root)
    return {"send": bool(t.get("alwayson.send", False)), "dry_run": bool(t.get("act.dry_run", True))}


def _mask(x: str) -> str:
    from core.console.access import mask
    return mask(x)


def _actor(a: str) -> str:
    a = str(a or "")
    if ":" in a:
        ch, who = a.split(":", 1)
        return f"{ch}:{_mask(who)}" if "@" in who else a
    return _mask(a) if "@" in a else a


def _tickets(root: Path) -> dict:
    for p in (root / "outputs" / "act" / "tickets.json", root / "outputs" / "decision-planner" / "tickets.json"):
        if p.exists():
            try:
                tk = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                continue
            tk = tk.get("tickets", tk) if isinstance(tk, dict) else tk
            return {t["ticket_id"]: t for t in tk if isinstance(t, dict) and t.get("ticket_id")}
    return {}


def _run(root: Path) -> dict:
    try:
        return json.loads((root / "outputs" / "act" / "daily_run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _ledger(root: Path) -> list[tuple]:
    p = root / "warehouse.duckdb"
    if not p.exists():
        return []
    from core.memory.warehouse import connect
    try:
        con = connect(p, read_only=True)
    except Exception:
        return []
    try:
        return con.execute("SELECT seq, ticket_id, event_type, actor, CAST(payload AS VARCHAR), created_at FROM decision_ledger "
                           "WHERE event_type IN ('approved', 'rejected') ORDER BY seq DESC LIMIT 400").fetchall()
    except Exception:
        return []
    finally:
        con.close()


def pending(root: Path, decided: set[str] | None = None) -> list[tuple[dict, str]]:
    """(ticket, route reason) for every ticket of the last daily run that waits on the owner and is not decided."""
    root = Path(root)
    if decided is None:
        decided = {r[1] for r in _ledger(root)}
    tk = _tickets(root)
    return [(tk[r["ticket_id"]], r.get("why", "")) for r in _run(root).get("tickets", [])
            if r.get("route") == "ask_owner" and r.get("ticket_id") in tk and r["ticket_id"] not in decided]


def previews(c: dict, cfg: dict, env: dict | None = None) -> dict:
    """Exactly what each channel would carry for one card (signed with the preview key). Email links only appear when
    the brand has a public address, as in the real email; Slack buttons only when interactivity is set up."""
    from core.act import notify
    env = env or {}
    pub = notify.public_url(cfg, env)
    return {"email": notify.email(c, pub, PREVIEW_SECRET),
            "slack": notify.slack(c, cfg.get("slack_channel_id") or "<slack_channel_id>", buttons=notify.slack_interactive(cfg, env)),
            "whatsapp": notify.whatsapp(c, "<WHATSAPP_OWNER_NUMBER>"),
            "whatsapp_template": notify.whatsapp_template(c, "<WHATSAPP_OWNER_NUMBER>", cfg.get("whatsapp_template", notify.WA_TEMPLATE),
                                                          cfg.get("whatsapp_template_lang", "en")),
            "teams": notify.teams(c, pub or PREVIEW_BASE, PREVIEW_SECRET)}


def batch_preview(root: Path, items: list[tuple[dict, str]], cfg: dict, env: dict | None = None) -> dict | None:
    from core.act import notify
    if not items:
        return None
    cur = brand_currency(root)
    cards = [notify.card(t, why, cur) for t, why in items]
    msg = notify.email_batch(cards, cfg.get("brand_name") or root.name, "00000000", PREVIEW_SECRET, notify.public_url(cfg, env or {}))
    return {**msg, "to": _mask(cfg.get("email_to") or "") or None, "numbers": {str(i): c["ticket_id"] for i, c in enumerate(cards, 1)}}


def outbox(root: Path, limit: int = 80) -> list[dict]:
    d = root / "outputs" / "act" / "outbox"
    if not d.exists():
        return []
    files = sorted((f for f in d.glob("*.json") if f.is_file()), key=lambda f: f.stat().st_mtime, reverse=True)[:limit]
    out = []
    for f in files:
        parts = f.name[:-5].split(".")
        ch = parts[-1] if len(parts) > 1 and parts[-1] in LABEL else None
        kind = ("test email" if f.name.startswith("test_") else "batch record" if f.name.startswith("batch_") and not ch
                else "batch email" if f.name.startswith("batch_") else "reply confirmation" if f.name.startswith("reply_")
                else "card")
        out.append({"name": f.name, "kind": kind, "channel": ch, "ticket_id": parts[0] if kind == "card" else None,
                    "at": datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds"), "bytes": f.stat().st_size})
    return out


def outbox_file(root: Path, name: str) -> dict | None:
    if not OUTBOX_NAME.match(name or ""):
        raise ValueError("not an outbox file name")
    f = Path(root) / "outputs" / "act" / "outbox" / name
    if name not in {x["name"] for x in outbox(Path(root), limit=100000)} or not f.is_file():
        return None
    try:
        body = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        body = {"text": f.read_text(encoding="utf-8", errors="replace")[:20000]}
    if isinstance(body, dict) and body.get("to"):
        body = {**body, "to": _mask(str(body["to"]))}
    return {"name": name, "content": body}


def history(root: Path, rows: list[tuple], tickets: dict) -> list[dict]:
    from core.eval import cases
    have = {c.get("id") for c in cases.load_cases(root)}
    out = []
    for seq, tid, et, actor, pay, at in rows:
        if str(tid).startswith(("SIM", "AUTONOMY")):
            continue
        try:
            p = json.loads(pay or "{}") or {}
        except ValueError:
            p = {}
        if p.get("source") == "owner_control":
            continue
        t = tickets.get(tid) or {}
        ch = p.get("channel") or (str(actor).split(":", 1)[0] if ":" in str(actor) else "console")
        out.append({"seq": int(seq), "ticket_id": tid, "decision": et, "call": "edited" if p.get("edit") else et,
                    "by": _actor(actor), "channel": ch, "why": p.get("why") or "", "at": str(at)[:16].replace("T", " "),
                    "title": t.get("entity_name") or tid, "action": t.get("action"),
                    "eval_case": f"owner:{tid}:{seq}" in have})
        if len(out) >= 60:
            break
    return out


def _step(text: str, done=None, code: str | None = None, link: str | None = None) -> dict:
    return {"text": text, "done": done, **({"code": code} if code else {}), **({"link": link} if link else {})}


def checklists(root: Path, cfg: dict, env: dict, sw: dict, inbox_status: dict | None = None) -> dict:
    from core.act import notify
    inbox_status = inbox_status or {}
    s = lambda k: bool(env.get(k))
    brand = root.name
    mail = s("AGENT_EMAIL") and s("AGENT_EMAIL_APP_PASSWORD") or s("SMTP_URL")
    return {
        "email": [
            _step("Make a mailbox just for the agent. A new Gmail account is fine.", s("AGENT_EMAIL") or s("SMTP_URL")),
            _step("Turn on 2-Step Verification for that account, then make an app password (Google account, Security, App passwords). "
                  "Copy the 16 letters.", mail, link="https://myaccount.google.com/apppasswords"),
            _step("Add these to the brand's .env file. Not Gmail? Use SMTP_URL (and IMAP_URL for replies) instead.", mail,
                  code="AGENT_EMAIL=\nAGENT_EMAIL_APP_PASSWORD=\nAPPROVAL_LINK_SECRET="),
            _step("Add APPROVAL_LINK_SECRET: any long random text. It signs each email so a reply proves you saw it.", s("APPROVAL_LINK_SECRET"),
                  code='python -c "import secrets; print(secrets.token_urlsafe(32))"'),
            _step("In approvals.yaml set channel: email, email_to (your address) and email_approvers (who may reply YES).",
                  cfg.get("channel") == "email" and bool(cfg.get("email_to")) and bool(cfg.get("email_approvers"))),
            _step("Press Check the mailbox on this screen: it logs in read-only and counts replies waiting. It sends nothing "
                  "and marks nothing read.", (inbox_status.get("check") or {}).get("ok")),
            _step("Press Send a test email on this screen and read what it would say.", None),
            _step("When you are ready, turn sending on from the Agent screen. Then reply to the daily email in your own words: "
                  "YES 1 3, NO 2 because ... The agent reads replies every 5 minutes and moves the cards on the Board.", sw["send"]),
        ],
        "slack": [
            _step("Make a Slack app for your workspace: Create New App, From scratch.", None, link="https://api.slack.com/apps"),
            _step("OAuth & Permissions: add the bot scope chat:write, then Install to Workspace. Copy the Bot User OAuth Token "
                  "(it starts xoxb-) into SLACK_BOT_TOKEN.", s("SLACK_BOT_TOKEN")),
            _step("Basic Information: copy the Signing Secret into SLACK_SIGNING_SECRET.", s("SLACK_SIGNING_SECRET"),
                  code="SLACK_BOT_TOKEN=\nSLACK_SIGNING_SECRET="),
            _step("Interactivity & Shortcuts: turn it on and set the Request URL to your approvals address plus /slack "
                  "(see the Your address tab).", None, code="https://<your approvals address>/slack"),
            _step("In Slack, invite the app to the channel you read (/invite @your-app). Copy the channel ID (channel details, "
                  "at the bottom) into approvals.yaml as slack_channel_id.", bool(cfg.get("slack_channel_id"))),
            _step("Copy each approver's member ID (their profile, More, Copy member ID) into approvals.yaml as slack_approvers.",
                  bool(cfg.get("slack_approvers"))),
            _step("Set channel: slack in approvals.yaml.", cfg.get("channel") == "slack"),
        ],
        "whatsapp": [
            _step("In Meta for Developers, make a Business app and add the WhatsApp product. Add and verify the number the "
                  "agent sends from.", None, link="https://developers.facebook.com/apps"),
            _step("Business settings, System users: make a system user, give it the app, and generate a permanent token with "
                  "whatsapp_business_messaging. Put it in WHATSAPP_TOKEN.", s("WHATSAPP_TOKEN")),
            _step("WhatsApp, API Setup: copy the Phone number ID into WHATSAPP_PHONE_NUMBER_ID.", s("WHATSAPP_PHONE_NUMBER_ID")),
            _step("App settings, Basic: copy the App secret into WHATSAPP_APP_SECRET. Pick any text for WHATSAPP_VERIFY_TOKEN.",
                  s("WHATSAPP_APP_SECRET") and s("WHATSAPP_VERIFY_TOKEN"),
                  code="WHATSAPP_TOKEN=\nWHATSAPP_PHONE_NUMBER_ID=\nWHATSAPP_APP_SECRET=\nWHATSAPP_VERIFY_TOKEN=\nWHATSAPP_OWNER_NUMBER="),
            _step("WhatsApp, Configuration: set the callback URL to your approvals address plus /whatsapp, the verify token "
                  "to WHATSAPP_VERIFY_TOKEN, and subscribe to messages.", None, code="https://<your approvals address>/whatsapp"),
            _step("WhatsApp Manager, Message templates: make a Utility template named aib_approval, English, with the body "
                  "\"Your media buyer asks: {{1}}. Why: {{2}}. {{3}}. Ticket {{4}}.\" and two quick-reply buttons, Approve and "
                  "Reject. Wait for Meta to approve it. It is used when you have not written to the number in 24 hours.", None),
            _step("Put your own number in WHATSAPP_OWNER_NUMBER, and its hash in approvals.yaml whatsapp_approver_hashes.",
                  s("WHATSAPP_OWNER_NUMBER") and bool(cfg.get("whatsapp_approver_hashes")),
                  code="python -c \"from core.act.approvals import hashed; print(hashed('<your number>'))\""),
            _step("Set channel: whatsapp in approvals.yaml.", cfg.get("channel") == "whatsapp"),
        ],
        "teams": [
            _step("In the Teams channel: More options, Workflows, \"Post to a channel when a webhook request is received\". "
                  "Copy the URL into TEAMS_WEBHOOK_URL.", s("TEAMS_WEBHOOK_URL"), code="TEAMS_WEBHOOK_URL=\nAPPROVAL_LINK_SECRET="),
            _step("Add APPROVAL_LINK_SECRET (any long random text). It signs the Approve and Reject links.", s("APPROVAL_LINK_SECRET")),
            _step("In approvals.yaml set link_base_url (your approvals address) and link_approvers (who may approve).",
                  bool(cfg.get("link_base_url")) and bool(cfg.get("link_approvers"))),
            _step("Set channel: teams in approvals.yaml.", cfg.get("channel") == "teams"),
        ],
        "expose": [
            _step("You do not need this for email: replies to the approval email work with no address at all. The agent "
                  "reads its own mailbox every 5 minutes.", True),
            _step("Optional, for Approve links in emails and buttons in Slack, WhatsApp and Teams: a public https address "
                  "that reaches the approvals endpoint (port 8787 on the computer that runs the agent), for example a "
                  "Cloudflare tunnel. A named tunnel on your own domain keeps the same address.", None,
                  code="cloudflared tunnel --url http://127.0.0.1:8787", link="https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/"),
            _step("Put that address in .env as APPROVAL_PUBLIC_URL (or approvals.yaml link_base_url), in Slack's Request URL "
                  "(+ /slack) and in WhatsApp's callback URL (+ /whatsapp). Without it, emails say \"reply to approve\" and "
                  "Slack cards carry no buttons.", bool(notify.public_url(cfg, env))),
        ],
    }


def chips(root: Path, ids: list[str], decided: dict[str, str]) -> dict:
    """Per card: how often it went out by each channel, how many of those really left (sent) rather than only being
    written to the outbox, and whether it was answered (and how). {ticket_id: {channels: {email: {n, sent}}, answer}}.
    From outputs/act/outbox: batch records (every numbered email, including the morning brief's), the per-ticket card
    files and sent_log.jsonl; answers from the decision ledger and the reply loop (core/act/inbox.py)."""
    from core.act import inbox, notify
    want = set(ids)
    seen: dict[tuple, dict] = {}            # (ticket, channel) -> {message key: really sent}

    def bump(t, ch, sent, key):
        k = seen.setdefault((t, ch), {})
        k[key] = k.get(key, False) or bool(sent)

    d = root / "outputs" / "act" / "outbox"
    singles, files = set(), set()
    for f in d.glob("*.json") if d.exists() else []:
        if f.name.startswith("batch_") and not f.name.endswith(".email.json"):
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for t in (rec.get("tickets") or {}).values():
                if t in want:
                    bump(t, "email", rec.get("sent"), "batch:" + str(rec.get("batch_id")))
                    if rec.get("single"):
                        singles.add(t)
            continue
        parts = f.name[:-5].split(".")
        if len(parts) == 2 and parts[0] in want and parts[1] in LABEL:
            files.add((parts[0], parts[1]))
    logged = set()
    for i, r in enumerate(notify.read_sent_log(root)):
        t, ch = r.get("ticket_id"), r.get("channel")
        if t in want and ch in LABEL:
            if r.get("batch"):
                bump(t, ch, r.get("sent"), "batch:" + str(r["batch"]))
            else:
                bump(t, ch, r.get("sent"), f"log:{i}")
                logged.add((t, ch))
    for t, ch in files:                    # a card file from before the log, or an email that was not a batch
        if (t, ch) not in logged and not (ch == "email" and t in singles):
            bump(t, ch, False, "file")
    replied = inbox.answered(root)
    out = {}
    for t in ids:
        chans = {ch: {"n": len(k), "sent": sum(1 for v in k.values() if v)} for (tt, ch), k in seen.items() if tt == t}
        ans = None
        if t in replied:
            ans = {"decision": replied[t]["decision"], "via": "email reply", "at": replied[t].get("at")}
        elif t in decided:
            ans = {"decision": decided[t], "via": "decided"}
        out[t] = {"channels": chans, "answer": ans}
    return out


def overview(root) -> dict:
    from core.act import inbox, notify
    from core.eval import decision_cases
    root = Path(root)
    cfg = notify.load_config(root)
    env = _env(root)
    sw = _switches(root)
    rows = _ledger(root)
    tk = _tickets(root)
    items = pending(root, {r[1] for r in rows})
    ist = inbox.status(root)
    ch = cfg.get("channel") if cfg.get("channel") in LABEL else None
    env_rows = [{"channel": c, "name": n, "what": w, "for": f, "set": bool(env.get(n))} for c, keys in ENV.items() for n, w, f in keys]
    ready = {c: all(r["set"] for r in env_rows if r["channel"] == c and r["for"] in ("send", "approve"))
             or (c == "email" and bool(env.get("SMTP_URL")) and bool(env.get("APPROVAL_LINK_SECRET"))) for c in ENV}
    cur = brand_currency(root)
    cards = []
    for t, why in items:
        c = notify.card(t, why, cur)
        cards.append({"ticket_id": c["ticket_id"], "title": c["title"], "why": c["why"], "route_why": why, "money": c["money"],
                      "previews": previews(c, cfg, env)})
    decided = {}
    for r in reversed(rows):            # newest last, so the latest call wins
        decided[r[1]] = r[2]
    hist = history(root, rows, tk)
    chip_ids = list(dict.fromkeys([c["ticket_id"] for c in cards] + [h["ticket_id"] for h in hist[:20]]))
    chip = chips(root, chip_ids, decided)
    for c in cards:
        c["chips"] = chip.get(c["ticket_id"])
    for h in hist:
        h["chips"] = chip.get(h["ticket_id"])
    done = inbox.processed(root)
    return {
        "brand": root.name, "config_file": (root / "approvals.yaml").exists(), "channel": ch,
        "channel_label": LABEL.get(ch, "None"), "send": sw["send"], "dry_run": sw["dry_run"],
        "env_file": f"clients/{root.name}/.env", "env_exists": (root / ".env").exists(), "env": env_rows, "ready": ready,
        "approvers": {"email": [_mask(x) for x in cfg.get("email_approvers") or []],
                      "link": [_mask(x) for x in cfg.get("link_approvers") or []],
                      "slack": [str(x) for x in cfg.get("slack_approvers") or []],
                      "whatsapp": len(cfg.get("whatsapp_approver_hashes") or []),
                      "email_to": _mask(cfg.get("email_to") or "") or None,
                      "unverified_sender_ok": bool(cfg.get("email_allow_unverified_sender"))},
        "link_base_url": bool(cfg.get("link_base_url")), "batch": bool(cfg.get("email_batch", True)),
        "public_url": bool(notify.public_url(cfg, env)), "slack_buttons": notify.slack_interactive(cfg, env),
        "replies": {"mailbox_set": bool(notify.mail_settings(env).get("imap")), "approvers": len(cfg.get("email_approvers") or cfg.get("link_approvers") or []),
                    "secret_set": bool(env.get("APPROVAL_LINK_SECRET")), "last_poll": ist.get("poll"), "last_check": ist.get("check"),
                    "used": sum(1 for r in done.values() if r.get("outcome") == "recorded"),
                    "refused": sum(1 for r in done.values() if r.get("outcome") in ("refused", "expired", "unreadable"))},
        "pending": cards, "batch_preview": batch_preview(root, items, cfg, env),
        "whatsapp_window_open": notify.whatsapp_window_open(root),
        "outbox": outbox(root), "history": hist, "eval": decision_cases.counts(root),
        "checklists": checklists(root, cfg, env, sw, ist),
        "endpoint": {"paths": {"slack": "/slack", "whatsapp": "/whatsapp", "links": "/approve"}},
        "preview_note": "Previews are signed with a preview key: links copied from here never approve anything.",
    }


def test_email(root, by: str = "owner", smtp=None) -> dict:
    """While sending is off: the email the owner would get now (every pending change, numbered; or a plain test when
    nothing waits), written to the outbox and returned. With sending on: one real test email (notify.send_test)."""
    from core.act import notify
    root = Path(root)
    cfg = notify.load_config(root)
    sw = _switches(root)
    if sw["send"]:
        r = notify.send_test(root, "email", _env(root), send=True, smtp=smtp)
        return {**{k: v for k, v in r.items() if k != "response"}, "rendered": False}
    items = pending(root)
    brand = cfg.get("brand_name") or root.name
    if items:
        msg = batch_preview(root, items, cfg)
        msg = {"subject": msg["subject"], "body": msg["body"]}
    else:
        msg = {"subject": f"Test from your media buyer ({brand})",
               "body": f"Test from your media buyer for {brand}. Nothing is waiting on you right now, so this is the plain test. "
                       "When changes wait, the daily email lists them, numbered: reply YES, YES 1 3 or NO 2."}
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = root / "outputs" / "act" / "outbox"
    out.mkdir(parents=True, exist_ok=True)
    name = f"test_{stamp}.email.json"
    rec = {**msg, "to": cfg.get("email_to"), "from": _env(root).get("AGENT_EMAIL") and "the agent mailbox" or None,
           "test": True, "sent": False, "by": by, "at_unix": int(time.time()), "pending": len(items)}
    (out / name).write_text(json.dumps(rec, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"sent": False, "rendered": True, "outbox": name, "pending": len(items),
            "email": {**msg, "to": _mask(cfg.get("email_to") or "") or None},
            "why": "Sending is off for this brand (alwayson.send), so the email was written to the outbox only. Nothing was sent."}


def imap_check(root) -> dict:
    """The Check the mailbox button: a read-only login (EXAMINE, BODY.PEEK). Sends nothing, marks nothing read."""
    from core.act import inbox
    return inbox.check(Path(root))


try:   # registered as a desk route (core/console/desk_routes.py); modules_routes imports this module so it loads
    from core.console.desk_routes import post as _desk_post

    @_desk_post("desk/approvals/imap_check", role="editor")
    def _imap_check_route(root, body, ctx):
        return imap_check(root)
except ImportError:      # pragma: no cover
    pass


def get(root, p: str, q: dict):
    if p == "approvals":
        return overview(root)
    if p == "approvals/outbox":
        return outbox_file(Path(root), q.get("name", ""))
    return None


def post(root, p: str, b: dict, by: str) -> dict:
    if p == "approvals/test_email":
        return test_email(root, by)
    raise ValueError(f"unknown route {p}")
