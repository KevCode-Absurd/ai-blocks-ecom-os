"""Approval cards in the channel the owner already uses: Slack, Microsoft Teams, WhatsApp, or email as the fallback.

One card per ticket, in plain English: the change, the reason, the money at stake, and the undo. Every channel gets
Approve and Reject (and Why where the channel allows a third button).

    channel config  clients/<brand>/approvals.yaml   (which channel, who may approve; see approvals.example.yaml)
    secrets         clients/<brand>/.env              SLACK_WEBHOOK_URL (plain messages), SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET, TEAMS_WEBHOOK_URL,
                                                       WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_APP_SECRET,
                                                       APPROVAL_LINK_SECRET, AGENT_EMAIL + AGENT_EMAIL_APP_PASSWORD (or SMTP_URL, IMAP_URL)

Email can go as one batch (`send_batch`): every change waiting on the owner in one email, numbered; the owner replies
YES to approve all, YES 1 3 for some, NO 2 because ... to reject. A single card by email is a batch of one. Every
approval email carries a reference token (`[AIB <batch>.<sig>]` in the subject, and `<aib.<batch>.<sig>@...>` as its
Message-ID), so a reply finds its batch even when the subject was edited. `core.act.inbox.poll` reads the replies from
the agent mailbox (IMAP) and moves the board cards; no public address is needed.

Links: only when the brand has a public address (APPROVAL_PUBLIC_URL in .env, e.g. a Cloudflare tunnel, or
link_base_url in approvals.yaml) does an email carry Approve / Reject links; otherwise it says "reply to approve".
Slack cards carry buttons only when Slack interactivity is set up (SLACK_SIGNING_SECRET plus a public address, or
slack_interactivity: true in approvals.yaml); otherwise the card says to reply to the approval email or use the app.

Until the owner connects a channel (and `send` is called with dry_run False) cards only go to
outputs/act/outbox/<ticket>.<channel>.json, so nothing is ever sent by accident. Every card or email made is logged
to outputs/act/outbox/sent_log.jsonl (ticket, channel, batch, sent or only written), for the per-card chips on the
Approval channels screen.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from pathlib import Path

from core.engine.currency import brand_currency, symbol, whole

CHANNELS = ("slack", "teams", "whatsapp", "email")
LINK_TTL_S = 72 * 3600


def _money(t: dict, stake, cur: str = "INR") -> str:
    """The money line in the goal's own terms: revenue first when the brand's goal puts revenue first."""
    rev = t.get("revenue_at_stake_per_month")
    if t.get("goal_first") in ("revenue", "orders") and rev:
        return f"About {whole(rev, cur)} of revenue a month" + (f" ({whole(stake, cur)} of gross profit)" if stake else "")
    return f"About {whole(stake, cur)} of gross profit a month at stake" if stake else ""



# ------------------------------------------------------------------ plain words for the owner (28 Nov: cards must read
# like a note from a media buyer, not a log: no rule codes, no field names, every number explained)

def _who(cell: str) -> str:
    """'25-34 male' -> 'Men 25–34'."""
    parts = str(cell).split()
    if len(parts) == 2 and parts[1] in ("male", "female", "unknown"):
        g = {"male": "Men", "female": "Women", "unknown": "Unknown gender"}[parts[1]]
        return f"{g} {parts[0].replace('-', '–')}"
    return str(cell)


def _pct(x) -> str:
    try:
        v = float(x) * 100
    except (TypeError, ValueError):
        return "?"
    return f"{v:.0f}%" if v >= 10 else f"{v:.1f}%".replace(".0%", "%")


def _per_one(x, cur: str = "INR") -> str:
    try:
        return f"{symbol(cur)}{float(x):.2f}"
    except (TypeError, ValueError):
        return "?"


HAPPENS = {
    "pause": "It stops spending as soon as you approve.",
    "restart": "It starts spending again with its old budget.",
    "scale": "The new budget starts from the next day.",
    "reduce": "The lower budget starts from the next day.",
    "launch_test": "The agent sets up a paused draft. Nothing spends until you switch it on in Ads Manager.",
    "duplicate_draft": "The agent makes a paused copy. Nothing spends until you switch it on.",
    "refresh_creative": "Nothing changes in your ads. The agent adds new ad briefs to your list for the team to make.",
    "exclude_placements": "Ads stop showing in those places from the next delivery.",
    "exclude_locations": "Ads stop showing in those areas from the next delivery.",
}
SURE = {"low": "Not sure yet: worth testing, not worth a big change.", "medium": "Fairly sure.", "high": "Sure: the numbers are clear."}


def plain(t: dict, cur: str = "INR") -> dict:
    """Title, reason, detail lines and 'what happens' in plain words. Falls back to the ticket's own text."""
    ev = t.get("evidence", {}) or {}
    a = t.get("action")
    cells = ev.get("cells") or []
    out = {"title": None, "why": None, "detail": [], "happens": HAPPENS.get(a, ""), "sure": SURE.get(str(t.get("confidence") or "").lower(), "")}
    if cells:
        spend = sum(float(c.get("spend_share") or 0) for c in cells)
        value = sum(float(c.get("value_share") or 0) for c in cells)
        who = ", ".join(_who(c["cell"]) for c in cells)
        if a == "launch_test":
            out["title"] = f"Test showing fewer ads to {len(cells)} groups that buy less"
            out["why"] = (f"{who} get {_pct(spend)} of your ad money but bring in only {_pct(value)} of the sales from ads. "
                          "A test shows whether cutting them back makes more money.")
        for c in cells:
            out["detail"].append(f"{_who(c['cell'])}: {_pct(c.get('spend_share'))} of spend, {_pct(c.get('value_share'))} of sales, "
                                 f"{_per_one(c.get('roas'), cur)} back for every {symbol(cur)}1")
        if t.get("test"):
            out["detail"].append("How the test works: the agent copies your main ad set for new customers without these groups, "
                                 "splits the budget 50/50 with the original for 21 days, then compares cost per order and store sales.")
    if a == "refresh_creative":
        n, top = ev.get("new_ads_per_month"), ev.get("top10_share")
        out["title"] = "Make new ads: a few ads carry the account"
        if n is not None and top is not None:
            out["why"] = (f"You launch about {float(n):.0f} new ads a month, yet your 10 best ads take {_pct(top)} of spend. "
                          "Fresh ads in the styles that work keep costs from creeping up.")
    if ev.get("roas_window") is not None and ev.get("breakeven_roas"):
        out["detail"].append(f"Last {ev.get('window_days', 7)} days: {_per_one(ev['roas_window'], cur)} back for every {symbol(cur)}1 spent. "
                             f"You need {_per_one(ev['breakeven_roas'], cur)} to break even.")
    if ev.get("spend") is not None:
        out["detail"].append(f"Spent {whole(ev['spend'], cur)} for {ev.get('purchases', 0):.0f} orders.")
    return out


def card(t: dict, route_reason: str = "", cur: str = "INR") -> dict:
    """The channel-neutral card for one ticket, its money in the brand's currency (core/engine/currency.brand_currency)."""
    ev = t.get("evidence", {}) or {}
    act = str(t.get("action", "")).replace("_", " ")
    name = t.get("entity_name") or t.get("entity_id") or ""
    change = {
        "pause": f"Pause “{name}”",
        "restart": f"Switch “{name}” back on",
        "scale": f"Raise “{name}” from {whole(t.get('current_daily_budget'), cur)} to {whole(t.get('proposed_daily_budget'), cur)} a day",
        "reduce": f"Lower “{name}” from {whole(t.get('current_daily_budget'), cur)} to {whole(t.get('proposed_daily_budget'), cur)} a day",
        "bid_strategy": f"{t.get('bid_change_text') or 'Change the bid strategy'} on “{name}”",
        "duplicate_draft": f"Copy “{name}” as a paused draft",
        "launch_test": f"Set up a test from “{name}” as a paused draft",
        "exclude_placements": f"Stop showing “{name}” on {', '.join(t.get('placements') or [])}",
        "exclude_locations": t.get("change_text") or f"Exclude {name} in Meta location targeting",
        "enhancements_off": f"Switch off Meta's automatic extras on “{name}”",
    }.get(t.get("action"), f"{act.capitalize()}: “{name}”")
    stake = t.get("gp_at_stake_per_month")
    undo = t.get("undo_text") or {
        "pause": "Undo switches it back on with the same budget.",
        "scale": "Undo puts the budget back.", "reduce": "Undo puts the budget back.",
        "bid_strategy": "Undo puts the previous bid strategy and cap back.",
        "launch_test": "Delete the paused draft. Nothing else was changed.",
        "duplicate_draft": "Delete the paused copy. Nothing else was changed.",
        "refresh_creative": "Nothing to undo: no ads change, the briefs can be dropped.",
        "restart": "Undo pauses it again.",
    }.get(t.get("action"), "Undo puts everything back the way it was before.")
    facts = []
    if ev.get("roas_window") is not None and ev.get("breakeven_roas"):
        facts.append(f"{ev.get('window_days', 7)}-day ROAS {float(ev['roas_window']):.2f} against break-even {float(ev['breakeven_roas']):.2f}")
    if ev.get("spend") is not None:
        facts.append(f"spend {whole(ev['spend'], cur)}, {ev.get('purchases', 0):.0f} purchases")
    if t.get("days_overdue"):
        facts.append(f"{t['days_overdue']} days overdue under your rules")
    if t.get("sim_note"):
        facts.append(t["sim_note"])
    pl = plain(t, cur)
    c = {
        "ticket_id": t.get("ticket_id"),
        "title": pl["title"] or change,
        "why": pl["why"] or t.get("why", ""),
        "facts": facts,
        "detail": pl["detail"] or facts,
        "happens": pl["happens"],
        "sure": pl["sure"],
        "money": _money(t, stake, cur),
        "margin_tier": ev.get("margin_mode"),
        "undo": undo,
        "override": "You can override this rule; your reason is kept." if t.get("override_allowed") else "",
        "route": route_reason,
    }
    try:   # PRD 21: the full explanation (context, numbers, pros and cons, how sure, outcomes) on every channel
        from core.orchestrator import explain
        c["explain"] = explain.from_ticket(t, c, route_reason, cur)
    except Exception:
        pass
    return c


def _text(c: dict) -> str:
    """The card a person reads: what is happening, why, the numbers behind it, pros and cons, how sure we are, what it
    should do for revenue, profit and time, what happens if nothing is done, and the undo (core/orchestrator/explain)."""
    if c.get("explain"):
        from core.orchestrator import explain
        body = "\n".join(explain.text_lines(c["explain"], md=True))
        return body + (f"\n{c['override']}" if c.get("override") else "")
    lines = [f"*{c['title']}*", c["why"]]
    if c.get("money"):
        lines.append(c["money"])
    if c.get("happens"):
        lines.append(f"*If you approve:* {c['happens']}")
    if c.get("sure"):
        lines.append(f"*How sure:* {c['sure']}")
    if c.get("override"):
        lines.append(c["override"])
    return "\n".join(x for x in lines if x)


# ------------------------------------------------------------------ signed links (Teams, email)

def sign_link(secret: str, ticket_id: str, decision: str, now: float | None = None) -> str:
    exp = int((now or time.time()) + LINK_TTL_S)
    body = f"{ticket_id}|{decision}|{exp}"
    mac = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()[:32]
    return base64.urlsafe_b64encode(f"{body}|{mac}".encode()).decode().rstrip("=")


def read_link(secret: str, token: str, now: float | None = None) -> tuple[str, str] | None:
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
        ticket_id, decision, exp, mac = raw.split("|")
    except Exception:
        return None
    good = hmac.new(secret.encode(), f"{ticket_id}|{decision}|{exp}".encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(good, mac) or int(exp) < (now or time.time()) or decision not in ("approved", "rejected"):
        return None
    return ticket_id, decision


# ------------------------------------------------------------------ renderers

def slack(c: dict, channel_id: str, buttons: bool = True) -> dict:
    """chat.postMessage body: the card as Block Kit. Section (the card), actions (Approve with a confirm step, Reject,
    Why), context (ticket id and the undo). A tap posts to https://<endpoint>/slack (approvals.handle_slack).
    buttons=False (Slack interactivity not set up): no buttons, since a tap would go nowhere; the card says how to
    answer instead (reply to the approval email, or the app's Board)."""
    if not buttons:
        return {"channel": channel_id, "text": f"Approve? {c['title']}"[:150], "unfurl_links": False, "blocks": [
            {"type": "section", "text": {"type": "mrkdwn", "text": _text(c)[:2900]}},
            {"type": "context", "elements": [{"type": "mrkdwn", "text": (
                "To answer: reply to the approval email (YES, NO because ...) or open the Board in the app. "
                f"Undo any time: {c['undo']} · ref {c['ticket_id']}")[:300]}]},
        ]}
    btn = lambda label, aid, style=None: {**{"type": "button", "text": {"type": "plain_text", "text": label},
                                            "action_id": aid, "value": c["ticket_id"]}, **({"style": style} if style else {})}
    approve = {**btn("Approve", "aib_approve", "primary"), "confirm": {
        "title": {"type": "plain_text", "text": "Approve this change?"},
        "text": {"type": "mrkdwn", "text": (c["title"] + (f"\n{c['money']}" if c.get("money") else ""))[:300]},
        "confirm": {"type": "plain_text", "text": "Approve"}, "deny": {"type": "plain_text", "text": "Not yet"}}}
    return {"channel": channel_id, "text": f"Approve? {c['title']}"[:150], "unfurl_links": False, "blocks": [
        {"type": "section", "text": {"type": "mrkdwn", "text": _text(c)[:2900]}},
        {"type": "actions", "block_id": f"aib:{c['ticket_id']}"[:255],
         "elements": [approve, btn("Reject", "aib_reject", "danger"), btn("Why", "aib_why")]},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": f"Undo any time: {c['undo']} · Tap Why for the numbers · ref {c['ticket_id']}"[:300]}]},
    ]}


AFTER_YES = {
    "launch_test": "The agent will set up the test as a paused draft. Switch it on in Ads Manager when you are ready.",
    "refresh_creative": "The new ad briefs go on your to-make list.",
    "pause": "The agent pauses it.", "restart": "The agent switches it back on.",
    "scale": "The agent raises the budget.", "reduce": "The agent lowers the budget.",
}


def slack_after(c: dict, decision: str, who: str, dry_run: bool = True, action: str | None = None) -> dict:
    """The reply to a button tap (sent to the tap's response_url): the card again, buttons gone, and in plain words
    what the decision means now."""
    if decision == "approved":
        head = f"✅ *Approved by <@{who}>.*"
        nxt = ("Practice mode is on, so nothing changes in Meta: the agent records your yes and shows the exact change "
               "it would make on the Actions screen." if dry_run else AFTER_YES.get(action or "", "The agent makes the change and checks it took."))
    elif decision == "rejected":
        head = f"✋ *Rejected by <@{who}>.*"
        nxt = "Nothing changes. A short form asks why, so the agent learns what you want."
    else:
        head, nxt = f"*{decision.capitalize()}* by <@{who}>.", ""
    return {"replace_original": True, "text": f"{decision.capitalize()}: {c['title']}"[:150], "blocks": [
        {"type": "section", "text": {"type": "mrkdwn", "text": _text(c)[:2900]}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"{head} {nxt}"[:2900]}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": f"ref {c['ticket_id']}"[:300]}]},
    ]}


def teams(c: dict, link_base: str, secret: str, now: float | None = None) -> dict:
    url = lambda d: f"{link_base.rstrip('/')}/approve?t={sign_link(secret, c['ticket_id'], d, now)}"
    body = [{"type": "TextBlock", "text": c["title"], "weight": "Bolder", "wrap": True},
            {"type": "TextBlock", "text": c["why"], "wrap": True}]
    body += [{"type": "TextBlock", "text": f"• {f}", "wrap": True, "spacing": "None"} for f in c["facts"]]
    body += [{"type": "TextBlock", "text": x, "wrap": True, "isSubtle": True} for x in (c["money"], f"Undo: {c['undo']}") if x]
    return {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": {
        "type": "AdaptiveCard", "$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "version": "1.4",
        "body": body, "actions": [{"type": "Action.OpenUrl", "title": "Approve", "url": url("approved")},
                                  {"type": "Action.OpenUrl", "title": "Reject", "url": url("rejected")}]}}]}


def whatsapp(c: dict, to_number: str) -> dict:
    """Interactive reply buttons. Meta allows this only inside 24 hours of the owner's last message; outside it the
    sender falls back to the approved template `aib_approval` with the same two quick replies."""
    txt = _text(c).replace("*", "")
    return {"messaging_product": "whatsapp", "to": to_number, "type": "interactive", "interactive": {
        "type": "button", "body": {"text": txt[:1024]},
        "action": {"buttons": [{"type": "reply", "reply": {"id": f"approve:{c['ticket_id']}", "title": "Approve"}},
                               {"type": "reply", "reply": {"id": f"reject:{c['ticket_id']}", "title": "Reject"}},
                               {"type": "reply", "reply": {"id": f"why:{c['ticket_id']}", "title": "Why"}}]}}}


WA_WINDOW_S = 24 * 3600
WA_TEMPLATE = "aib_approval"


def _wa_param(s: str, n: int) -> str:
    """Template text parameters may not hold new lines, tabs or more than four spaces in a row."""
    s = re.sub(r"[\r\n\t]+", " · ", str(s or ""))
    return re.sub(r" {4,}", "   ", s).strip()[:n] or "-"


def whatsapp_template(c: dict, to_number: str, name: str = WA_TEMPLATE, lang: str = "en") -> dict:
    """The approved-template message for outside the 24-hour window. The template (made once in WhatsApp Manager,
    category Utility) has a body with four variables and two quick-reply buttons, Approve and Reject:
        "Your media buyer asks: {{1}}. Why: {{2}}. {{3}}. Ticket {{4}}."
    Each quick reply carries approve:<ticket> or reject:<ticket> as its payload, so a tap reads the same as a button."""
    tid = c["ticket_id"]
    return {"messaging_product": "whatsapp", "to": to_number, "type": "template", "template": {
        "name": name, "language": {"code": lang}, "components": [
            {"type": "body", "parameters": [{"type": "text", "text": _wa_param(c["title"], 200)},
                                            {"type": "text", "text": _wa_param(c["why"], 300)},
                                            {"type": "text", "text": _wa_param(c.get("money") or "No money figure", 120)},
                                            {"type": "text", "text": _wa_param(tid, 40)}]},
            {"type": "button", "sub_type": "quick_reply", "index": "0", "parameters": [{"type": "payload", "payload": f"approve:{tid}"}]},
            {"type": "button", "sub_type": "quick_reply", "index": "1", "parameters": [{"type": "payload", "payload": f"reject:{tid}"}]},
        ]}}


def whatsapp_window_open(root, now: float | None = None) -> bool:
    """True when the owner wrote to the agent's number in the last 24 hours (approvals.note_whatsapp_inbound saves it)."""
    p = Path(root) / "outputs" / "act" / "whatsapp_last_inbound.json"
    try:
        last = float(json.loads(p.read_text(encoding="utf-8")).get("at_unix") or 0)
    except (OSError, ValueError, AttributeError):
        return False
    return (now or time.time()) - last < WA_WINDOW_S


def whatsapp_pick(c: dict, to_number: str, window_open: bool, cfg: dict | None = None) -> dict:
    """Reply buttons inside the 24-hour window; the approved template outside it (Meta refuses free-form there)."""
    cfg = cfg or {}
    if window_open:
        return whatsapp(c, to_number)
    return whatsapp_template(c, to_number, cfg.get("whatsapp_template", WA_TEMPLATE), cfg.get("whatsapp_template_lang", "en"))


def email(c: dict, link_base: str, secret: str, now: float | None = None) -> dict:
    """One card as an email. With a public address: Approve and Reject links. Without one (a link to this laptop
    would never open from a phone): the email says to reply YES or NO instead."""
    body = _text(c).replace("*", "")
    if _absolute(link_base):
        url = lambda d: f"{link_base.rstrip('/')}/approve?t={sign_link(secret, c['ticket_id'], d, now)}"
        body += f"\n\nApprove: {url('approved')}\nReject: {url('rejected')}\nLinks work once and expire in 72 hours."
    else:
        body += "\n\nTo approve, reply YES. To say no, reply NO and why (for example: NO because a sale starts Friday)."
    return {"subject": f"Approve? {c['title']}", "body": body}


def _absolute(url: str) -> bool:
    return str(url or "").strip().lower().startswith(("https://", "http://"))


def public_url(cfg: dict, env: dict) -> str:
    """The brand's public approvals address, or "" when there is none. APPROVAL_PUBLIC_URL in .env (a Cloudflare tunnel,
    for example) wins; link_base_url in approvals.yaml is the same thing written there. Only an absolute http(s)
    address counts: a relative /approve link (the 25 Nov emails) opens nothing."""
    for v in (env.get("APPROVAL_PUBLIC_URL"), (cfg or {}).get("approval_public_url"), (cfg or {}).get("link_base_url")):
        if _absolute(v):
            return str(v).strip().rstrip("/")
    return ""


def slack_interactive(cfg: dict, env: dict) -> bool:
    """Slack buttons work only when Slack can reach the approvals endpoint: the signing secret is set and either a
    public address exists or approvals.yaml says slack_interactivity: true (the owner set the Request URL)."""
    if not env.get("SLACK_SIGNING_SECRET"):
        return False
    flag = (cfg or {}).get("slack_interactivity")
    if flag is not None:
        return bool(flag)
    return bool(public_url(cfg, env))


# ------------------------------------------------------------------ send

def load_config(root: Path) -> dict:
    p = Path(root) / "approvals.yaml"
    if not p.exists():
        return {"channel": None}
    import yaml
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {"channel": None}


def render(c: dict, cfg: dict, env: dict, now: float | None = None, wa_window: bool = True) -> tuple[str, dict]:
    ch = cfg.get("channel") or "email"
    secret = env.get("APPROVAL_LINK_SECRET", "")
    base = public_url(cfg, env)
    if ch == "slack":
        return ch, slack(c, cfg.get("slack_channel_id", ""), buttons=slack_interactive(cfg, env))
    if ch == "teams":
        return ch, teams(c, base, secret, now)
    if ch == "whatsapp":
        return ch, whatsapp_pick(c, env.get("WHATSAPP_OWNER_NUMBER", ""), wa_window, cfg)
    return "email", email(c, base, secret, now)


def send(root: Path, t: dict, route_reason: str, env: dict, *, dry_run: bool = True, post=None) -> dict:
    """Render the ticket's card for the brand's channel. Dry run (default) writes it to the outbox only. By email the
    card goes as a numbered batch of one (reference token in the subject and Message-ID), so a plain reply works."""
    cfg = load_config(root)
    c = card(t, route_reason, brand_currency(root))
    if not dry_run and cfg.get("channel"):     # going out for real: the communications agent's human version
        from core.orchestrator import explain
        explain.humanize(root, [c])
    ch, msg = render(c, cfg, env, wa_window=whatsapp_window_open(root))
    out = Path(root) / "outputs" / "act" / "outbox"
    out.mkdir(parents=True, exist_ok=True)
    batch_id = None
    if ch == "email":
        secret = env.get("APPROVAL_LINK_SECRET") or ("dry-run" if dry_run or not cfg.get("channel") else "")
        if not secret:
            raise ValueError("APPROVAL_LINK_SECRET is missing from .env")
        batch_id, msg = _register_batch(root, [c], cfg, env, secret, now=None, single=True)
    (out / f"{c['ticket_id']}.{ch}.json").write_text(json.dumps(msg, indent=2, ensure_ascii=False), encoding="utf-8")
    if dry_run or not cfg.get("channel"):
        log_sent(root, [c["ticket_id"]], ch, batch_id, sent=False)
        return {"channel": ch, "sent": False, "outbox": True}
    post = post or _post
    if ch == "slack":
        r = post("https://slack.com/api/chat.postMessage", msg, {"Authorization": f"Bearer {env['SLACK_BOT_TOKEN']}"})
    elif ch == "teams":
        r = post(env["TEAMS_WEBHOOK_URL"], msg, {})
    elif ch == "whatsapp":
        ver = cfg.get("graph_version", "v25.0")
        r = post(f"https://graph.facebook.com/{ver}/{env['WHATSAPP_PHONE_NUMBER_ID']}/messages", msg,
                 {"Authorization": f"Bearer {env['WHATSAPP_TOKEN']}"})
    else:
        r = _smtp(env, cfg, msg)
    log_sent(root, [c["ticket_id"]], ch, batch_id, sent=True)
    if batch_id:
        _mark_batch_sent(root, batch_id)
    return {"channel": ch, "sent": True, "response": r}


# ------------------------------------------------------------------ the sent log (per-card chips on the screen)

def sent_log_path(root: Path) -> Path:
    return Path(root) / "outputs" / "act" / "outbox" / "sent_log.jsonl"


def log_sent(root: Path, ticket_ids: list[str], channel: str, batch_id: str | None, *, sent: bool) -> None:
    """One line per card made: which ticket, which channel, which batch, and whether it really left (sent) or was only
    written to the outbox. Never stops a send."""
    try:
        p = sent_log_path(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            for tid in ticket_ids:
                f.write(json.dumps({"at_unix": int(time.time()), "ticket_id": tid, "channel": channel,
                                    "batch": batch_id, "sent": bool(sent)}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def read_sent_log(root: Path) -> list[dict]:
    p = sent_log_path(root)
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _post(url: str, body: dict, headers: dict) -> dict:
    import urllib.request
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=20) as r:
        txt = r.read().decode() or "{}"
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        return {"text": txt[:200]}


def owner_text(cfg: dict, env: dict, channel: str, text: str) -> tuple[str, dict, dict]:
    """(url, body, headers) for one plain-text message to the owner on Slack, WhatsApp or Teams. Slack goes through the
    incoming webhook (SLACK_WEBHOOK_URL) when there is one, else chat.postMessage with the bot token. Email is _smtp."""
    if channel == "slack":
        if env.get("SLACK_WEBHOOK_URL"):
            return env["SLACK_WEBHOOK_URL"], {"text": text}, {}
        return "https://slack.com/api/chat.postMessage", {"channel": cfg.get("slack_channel_id"), "text": text}, \
            {"Authorization": f"Bearer {env.get('SLACK_BOT_TOKEN', '')}"}
    if channel == "whatsapp":
        ver = cfg.get("graph_version", "v25.0")
        return f"https://graph.facebook.com/{ver}/{env.get('WHATSAPP_PHONE_NUMBER_ID', '')}/messages", \
            {"messaging_product": "whatsapp", "to": env.get("WHATSAPP_OWNER_NUMBER"), "type": "text",
             "text": {"body": text[:4000]}}, {"Authorization": f"Bearer {env.get('WHATSAPP_TOKEN', '')}"}
    if channel == "teams":
        return env.get("TEAMS_WEBHOOK_URL", ""), {"text": text}, {}
    raise ValueError(f"no plain-text sender for {channel}")


def send_test(root: Path, channel: str, env: dict, *, send: bool, post=None, smtp=None) -> dict:
    """One test message to the owner on `channel`, from the console's Settings. Guarded by the same switch as every
    other message (tuning alwayson.send): while it is off nothing leaves this computer."""
    if not send:
        return {"sent": False, "channel": channel, "why": "Sending is off for this brand (alwayson.send). Nothing was sent."}
    if channel not in CHANNELS:
        raise ValueError(f"channel must be one of {', '.join(CHANNELS)}")
    cfg = load_config(root)
    brand = cfg.get("brand_name") or Path(root).name
    text = (f"Test from your media buyer for {brand}. If you can read this, {channel.capitalize()} works. "
            "Nothing else was sent.")
    if channel == "email":
        if not cfg.get("email_to"):
            return {"sent": False, "channel": channel, "why": "No owner address in approvals.yaml (email_to)."}
        r = (smtp or _smtp)(env, cfg, {"subject": f"Test from your media buyer ({brand})", "body": text})
    else:
        url, body, headers = owner_text(cfg, env, channel, text)
        if not url:
            return {"sent": False, "channel": channel, "why": "The channel's address is missing from .env."}
        r = (post or _post)(url, body, headers)
        if isinstance(r, dict) and r.get("ok") is False:
            return {"sent": False, "channel": channel, "why": str(r.get("error") or "the channel said no")[:200]}
    return {"sent": True, "channel": channel, "response": r}


def mail_settings(env: dict) -> dict:
    """The agent mailbox, from either form in .env:
        AGENT_EMAIL=agent@gmail.com + AGENT_EMAIL_APP_PASSWORD=abcd efgh ijkl mnop   (Gmail servers filled in)
        SMTP_URL=smtps://user%40host:pw@smtp.host:465 + IMAP_URL=imaps://user%40host:pw@imap.host:993
    Spaces in an app password are dropped (Gmail shows it in groups of four)."""
    from urllib.parse import unquote, urlparse
    out = {}
    user, pw = env.get("AGENT_EMAIL", "").strip(), env.get("AGENT_EMAIL_APP_PASSWORD", "").replace(" ", "")
    if user and pw:
        host = user.rsplit("@", 1)[-1].lower()
        smtp, imap = (("smtp.gmail.com", "imap.gmail.com") if host in ("gmail.com", "googlemail.com") else
                      (env.get("AGENT_SMTP_HOST", "smtp." + host), env.get("AGENT_IMAP_HOST", "imap." + host)))
        out = {"smtp": (smtp, 465, user, pw), "imap": (imap, 993, user, pw)}
    for key, name, port in (("SMTP_URL", "smtp", 465), ("IMAP_URL", "imap", 993)):
        if env.get(key):
            u = urlparse(env[key])
            plain = u.scheme.lower() in ("smtp", "imap")       # smtp://host:587 : plain, then STARTTLS when offered
            out[name] = (u.hostname, u.port or (587 if plain and name == "smtp" else port), unquote(u.username or ""),
                         unquote(u.password or "").replace(" ", ""))
            out[name + "_plain"] = plain
    return out


def mail_check(env: dict) -> dict:
    """Log in to the agent mailbox (send and read) without sending anything. Never prints the password."""
    import imaplib
    import smtplib
    m = mail_settings(env)
    out = {"agent_mailbox": (m.get("smtp") or (None, None, None))[2], "approval_secret_set": bool(env.get("APPROVAL_LINK_SECRET"))}
    if not m:
        return {**out, "ok": False, "fix": "add AGENT_EMAIL and AGENT_EMAIL_APP_PASSWORD to clients/<brand>/.env"}
    for name, fn in (("send", lambda h, pt, u, pw: smtplib.SMTP_SSL(h, pt, timeout=20).login(u, pw)),
                     ("read", lambda h, pt, u, pw: imaplib.IMAP4_SSL(h, pt).login(u, pw))):
        try:
            fn(*m["smtp" if name == "send" else "imap"])
            out[name] = "ok"
        except Exception as e:
            out[name] = f"failed: {type(e).__name__}: {str(e)[:160]}"
    out["ok"] = out.get("send") == "ok" and out.get("read") == "ok" and out["approval_secret_set"]
    return out


def _smtp(env: dict, cfg: dict, msg: dict) -> dict:
    import smtplib
    from email.message import EmailMessage
    ms = mail_settings(env)
    host, port, user, pw = ms["smtp"]
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = msg["subject"], cfg.get("email_from") or user or "agent@localhost", cfg["email_to"]
    mid = msg.get("message_id") or message_id_for_subject(msg.get("subject", ""), user or cfg.get("email_from") or "")
    if mid:                  # the reference token rides in the Message-ID too: a reply's In-Reply-To carries it back
        m["Message-ID"] = mid
    m.set_content(msg["body"])
    if msg.get("html"):              # the morning brief: the same words, laid out (core/alwayson/brief.py)
        m.add_alternative(msg["html"], subtype="html")
    if ms.get("smtp_plain"):
        # smtp://host:port : a plain connection, upgraded with STARTTLS when the server offers it. A server on this
        # computer (a local relay, or the capture server in the tests) may take mail with no login.
        with smtplib.SMTP(host, port, timeout=20) as s:
            s.ehlo()
            if s.has_extn("starttls"):
                s.starttls()
                s.ehlo()
            elif user and host not in ("127.0.0.1", "localhost", "::1"):
                raise ValueError("this mail server offers no STARTTLS; the password would go in clear. Use smtps://")
            if user:
                s.login(user, pw)
            s.send_message(m)
        return {"ok": True}
    with smtplib.SMTP_SSL(host, port, timeout=20) as s:
        s.login(user, pw)
        s.send_message(m)
    return {"ok": True}


# ------------------------------------------------------------------ email batches: one email, reply YES to approve all

BATCH_SUBJECT = re.compile(r"\[AIB ([0-9a-f]{8})\.([0-9a-f]{10})\]")
# the same token as a Message-ID (<aib.<batch>.<sig>@domain>) and as the "Ref AIB <batch>.<sig>" line in the body
BATCH_MSGID = re.compile(r"<aib\.([0-9a-f]{8})\.([0-9a-f]{10})@[^>\s]+>", re.I)
BATCH_REF = re.compile(r"\bAIB ([0-9a-f]{8})\.([0-9a-f]{10})\b")


def batch_token(secret: str, batch_id: str) -> str:
    return hmac.new(secret.encode(), f"batch|{batch_id}".encode(), hashlib.sha256).hexdigest()[:10]


def message_id_for(batch_id: str, token: str, sender: str = "") -> str:
    dom = (str(sender).rsplit("@", 1)[-1] if "@" in str(sender) else "") or "aiblocks.local"
    return f"<aib.{batch_id}.{token}@{re.sub(r'[^A-Za-z0-9.-]', '', dom) or 'aiblocks.local'}>"


def message_id_for_subject(subject: str, sender: str = "") -> str | None:
    """The Message-ID an approval email (or the morning brief that carries the batch tag) goes out with."""
    m = BATCH_SUBJECT.search(str(subject or ""))
    return message_id_for(m.group(1), m.group(2), sender) if m else None


def email_batch(cards: list[dict], brand: str, batch_id: str, secret: str, link_base: str = "",
                now: float | None = None) -> dict:
    """One email for every change waiting on the owner, numbered. The subject carries the batch id and a signature
    only the agent can make, so a reply proves the person saw this email. Replies, in plain words: YES (all),
    YES 1 3, NO 2 because ..., NO (none). Links only when link_base is a public address."""
    n = len(cards)
    tok = batch_token(secret, batch_id)
    subject = f"[AIB {batch_id}.{tok}] {n} change{'s' if n != 1 else ''} to approve for {brand}"
    head = [f"{n} change{'s' if n != 1 else ''} for {brand} need your yes.", "",
            "Reply to this email in your own words, for example:",
            f"  YES          approve all {n}" if n > 1 else "  YES          approve it",
            "  YES 1 3      approve only those numbers",
            "  NO 2 because a sale starts Friday    reject those numbers, and why (NO on its own rejects all)",
            "Anything you do not name stays waiting. Replies work for 72 hours.", ""]
    links = _absolute(link_base)
    body = []
    for i, c in enumerate(cards, 1):
        body.append(f"{i}. {c['title']}")
        if c.get("explain"):
            from core.orchestrator import explain
            body += [f"   {x}" if x else "" for x in explain.text_lines(c["explain"], headline=False)]
        else:
            body += [f"   {x}" for x in [c["why"], *[f"• {f}" for f in c["facts"]], c["money"], f"Undo: {c['undo']}"] if x]
        if links:
            url = lambda d: f"{link_base.rstrip('/')}/approve?t={sign_link(secret, c['ticket_id'], d, now)}"
            body.append(f"   Approve: {url('approved')}   Reject: {url('rejected')}")
        body.append(f"   Ticket {c['ticket_id']}")
        body.append("")
    body.append(f"Ref AIB {batch_id}.{tok}")
    return {"subject": subject, "body": "\n".join(head + body)}


def _register_batch(root: Path, cards: list[dict], cfg: dict, env: dict, secret: str, now: float | None = None,
                    single: bool = False) -> tuple[str, dict]:
    """Number the cards, write the batch record (numbers -> tickets) and the email to the outbox. (batch id, email)."""
    import secrets as _s
    batch_id = _s.token_hex(4)
    msg = email_batch(cards, cfg.get("brand_name") or Path(root).name, batch_id, secret, public_url(cfg, env), now)
    sender = env.get("AGENT_EMAIL") or cfg.get("email_from") or ""
    msg["message_id"] = message_id_for(batch_id, batch_token(secret, batch_id), sender)
    rec = {"batch_id": batch_id, "created_unix": int(now or time.time()), "to": cfg.get("email_to"),
           "tickets": {str(i): c["ticket_id"] for i, c in enumerate(cards, 1)}, "subject": msg["subject"],
           "message_id": msg["message_id"], "sent": False, **({"single": True} if single else {})}
    out = Path(root) / "outputs" / "act" / "outbox"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"batch_{batch_id}.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False), encoding="utf-8")
    if not single:
        (out / f"batch_{batch_id}.email.json").write_text(json.dumps(msg, indent=2, ensure_ascii=False), encoding="utf-8")
    return batch_id, msg


def _mark_batch_sent(root: Path, batch_id: str) -> None:
    p = Path(root) / "outputs" / "act" / "outbox" / f"batch_{batch_id}.json"
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
        rec["sent"], rec["sent_unix"] = True, int(time.time())
        p.write_text(json.dumps(rec, indent=2, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError):
        pass


def send_batch(root: Path, items: list[tuple[dict, str]], env: dict, *, dry_run: bool = True, now: float | None = None,
               smtp=None) -> dict:
    """items: (ticket, route reason) for every ticket waiting on the owner. Writes the batch (numbers -> tickets) and
    the email to the outbox; sends it only when dry_run is False and the brand's channel is email."""
    if not items:
        return {"sent": False, "batch": None, "why": "nothing waiting"}
    cfg = load_config(root)
    secret = env.get("APPROVAL_LINK_SECRET") or ("dry-run" if dry_run else "")
    if not secret:
        raise ValueError("APPROVAL_LINK_SECRET is missing from .env")
    cur = brand_currency(root)
    cards = [card(t, why, cur) for t, why in items]
    if not dry_run and cfg.get("channel") == "email":   # going out for real: the communications agent's human version
        from core.orchestrator import explain
        explain.humanize(root, cards)
    batch_id, msg = _register_batch(root, cards, cfg, env, secret, now)
    tickets = {str(i): c["ticket_id"] for i, c in enumerate(cards, 1)}
    if dry_run or cfg.get("channel") != "email":
        log_sent(root, list(tickets.values()), "email", batch_id, sent=False)
        return {"sent": False, "batch": batch_id, "outbox": True, "tickets": tickets}
    r = (smtp or _smtp)(env, cfg, msg)
    log_sent(root, list(tickets.values()), "email", batch_id, sent=True)
    _mark_batch_sent(root, batch_id)
    return {"sent": True, "batch": batch_id, "tickets": tickets, "response": r}
