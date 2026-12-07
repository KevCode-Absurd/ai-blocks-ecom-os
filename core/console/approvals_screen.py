"""The Approvals screen's API: how one-tap approvals reach the owner, and what each pending change would look like.

    GET  /api/approvals                        the channel in use, who may approve, which .env names are filled in
                                               (names only, never values), a preview of every pending ticket per
                                               channel, the outbox, the decision history, the setup checklists
    GET  /api/approvals/outbox?name=<file>     one outbox file (only a name the outbox lists)
    POST /api/approvals/test_email {}          while sending is off: render the approval email to the outbox and
                                               return it (nothing leaves this computer). With sending on: one test
                                               email to the owner (notify.send_test).

Previews are signed with a preview key, so a link copied from this screen never approves anything.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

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
              ("APPROVAL_LINK_SECRET", "Any long random text; signs the batch subject and the links", "approve")],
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


def previews(c: dict, cfg: dict) -> dict:
    """Exactly what each channel would carry for one card (signed with the preview key)."""
    from core.act import notify
    base = cfg.get("link_base_url") or PREVIEW_BASE
    return {"email": notify.email(c, base, PREVIEW_SECRET),
            "slack": notify.slack(c, cfg.get("slack_channel_id") or "<slack_channel_id>"),
            "whatsapp": notify.whatsapp(c, "<WHATSAPP_OWNER_NUMBER>"),
            "whatsapp_template": notify.whatsapp_template(c, "<WHATSAPP_OWNER_NUMBER>", cfg.get("whatsapp_template", notify.WA_TEMPLATE),
                                                          cfg.get("whatsapp_template_lang", "en")),
            "teams": notify.teams(c, base, PREVIEW_SECRET)}


def batch_preview(root: Path, items: list[tuple[dict, str]], cfg: dict) -> dict | None:
    from core.act import notify
    if not items:
        return None
    cards = [notify.card(t, why) for t, why in items]
    msg = notify.email_batch(cards, cfg.get("brand_name") or root.name, "00000000", PREVIEW_SECRET, cfg.get("link_base_url", ""))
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
                else "batch email" if f.name.startswith("batch_") else "card")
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


def checklists(root: Path, cfg: dict, env: dict, sw: dict) -> dict:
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
            _step("Check the mailbox logs in. This sends nothing.", None, code=f"python -m core.act mail-check {brand}"),
            _step("Press Send a test email on this screen and read what it would say.", None),
            _step("When you are ready, turn sending on from the Agent screen. Then reply YES, YES 1 3 or NO 2 to the daily email.", sw["send"]),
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
            _step("Email replies need nothing here: the agent reads its own mailbox. Buttons and links need an https address "
                  "that reaches this computer.", None),
            _step("Start the approvals endpoint. It listens on this computer only.", None, code=f"python -m core.act serve {brand} --port 8787"),
            _step("Put https in front with a Cloudflare tunnel. The quick one prints a https://….trycloudflare.com address; "
                  "for an address that never changes, make a named tunnel on your own domain.", None,
                  code="cloudflared tunnel --url http://127.0.0.1:8787", link="https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/"),
            _step("Put that address in approvals.yaml as link_base_url, in Slack's Request URL (+ /slack) and in WhatsApp's "
                  "callback URL (+ /whatsapp).", bool(cfg.get("link_base_url"))),
            _step("Keep both running (for example a task that starts at sign-in). While they are off, taps wait and fail.", None),
        ],
    }


def overview(root) -> dict:
    from core.act import notify
    from core.eval import decision_cases
    root = Path(root)
    cfg = notify.load_config(root)
    env = _env(root)
    sw = _switches(root)
    rows = _ledger(root)
    tk = _tickets(root)
    items = pending(root, {r[1] for r in rows})
    ch = cfg.get("channel") if cfg.get("channel") in LABEL else None
    env_rows = [{"channel": c, "name": n, "what": w, "for": f, "set": bool(env.get(n))} for c, keys in ENV.items() for n, w, f in keys]
    ready = {c: all(r["set"] for r in env_rows if r["channel"] == c and r["for"] in ("send", "approve"))
             or (c == "email" and bool(env.get("SMTP_URL")) and bool(env.get("APPROVAL_LINK_SECRET"))) for c in ENV}
    cards = []
    for t, why in items:
        c = notify.card(t, why)
        cards.append({"ticket_id": c["ticket_id"], "title": c["title"], "why": c["why"], "route_why": why, "money": c["money"],
                      "previews": previews(c, cfg)})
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
        "pending": cards, "batch_preview": batch_preview(root, items, cfg),
        "whatsapp_window_open": notify.whatsapp_window_open(root),
        "outbox": outbox(root), "history": history(root, rows, tk), "eval": decision_cases.counts(root),
        "checklists": checklists(root, cfg, env, sw),
        "endpoint": {"command": f"python -m core.act serve {root.name} --port 8787",
                     "paths": {"slack": "/slack", "whatsapp": "/whatsapp", "links": "/approve"}},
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
