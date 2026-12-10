"""PRD 21 T9: approval emails that actually come back. The reply loop (core/act/inbox.py) against a fake IMAP server:
nothing here logs in anywhere real or sends anything."""

from __future__ import annotations

import json
import re
import sys
import types
from email import message_from_bytes, policy
from email.message import EmailMessage

import pytest

from core.act import approvals, inbox, notify

SECRET = "reply-loop-secret"
OWNER = "owner@brand.test"
AUTH = "mx.brand.test; dkim=pass header.i=@brand.test; spf=pass; dmarc=pass header.from=brand.test"


def _ticket(tid: str, name: str = "Weak prospecting") -> dict:
    return {"ticket_id": tid, "action": "pause", "entity_name": name, "entity_id": tid.lower(), "why": "Below break-even.",
            "gp_at_stake_per_month": 12000, "evidence": {"roas_window": 1.2, "breakeven_roas": 3.0, "window_days": 7}}


@pytest.fixture
def brand(tmp_path):
    root = tmp_path / "brand-x"
    root.mkdir()
    (root / "approvals.yaml").write_text(
        "channel: email\nbrand_name: Brand X\nemail_to: owner@brand.test\nemail_approvers: [owner@brand.test]\n", encoding="utf-8")
    (root / ".env").write_text(f"APPROVAL_LINK_SECRET={SECRET}\nAGENT_EMAIL=agent@brand.test\nAGENT_EMAIL_APP_PASSWORD=x\n",
                               encoding="utf-8")
    tk = [_ticket("T-1"), _ticket("T-2", "Retargeting"), _ticket("T-3", "Lookalike")]
    (root / "outputs" / "act").mkdir(parents=True)
    (root / "outputs" / "act" / "tickets.json").write_text(json.dumps(tk), encoding="utf-8")
    return root, tk


def _batch(root, tk, env=None):
    env = env or {"APPROVAL_LINK_SECRET": SECRET, "AGENT_EMAIL": "agent@brand.test"}
    r = notify.send_batch(root, [(t, "ask") for t in tk], env, dry_run=True)
    msg = json.loads((root / "outputs/act/outbox" / f"batch_{r['batch']}.email.json").read_text(encoding="utf-8"))
    return r, msg


def _reply(subject: str, body: str, sender: str = OWNER, mid: str = "<r1@brand.test>", in_reply_to: str | None = None,
           auth: str | None = AUTH, quote: str = "") -> bytes:
    m = EmailMessage()
    m["Subject"], m["From"], m["To"], m["Message-ID"] = subject, sender, "agent@brand.test", mid
    if in_reply_to:
        m["In-Reply-To"] = in_reply_to
    if auth:
        m["Authentication-Results"] = auth
    m.set_content(body + "\n\nOn Wed, the agent wrote:\n> " + (quote or "3 changes for Brand X need your yes."))
    return bytes(m)


class FakeIMAP:
    """Enough of imaplib.IMAP4 for inbox.poll / inbox.check. Records what was asked, so a test can prove nothing was
    marked read and no body was fetched for mail that is not ours."""

    def __init__(self, msgs: list[bytes]):
        self.msgs = {str(i + 1).encode(): raw for i, raw in enumerate(msgs)}
        self.seen: set[bytes] = set()
        self.readonly = None
        self.stored: list = []
        self.fetched: list = []
        self.searches: list = []

    def select(self, box="INBOX", readonly=False):
        self.readonly = readonly
        return "OK", [str(len(self.msgs)).encode()]

    def search(self, charset, *crit):
        self.searches.append(crit)
        assert crit[0] == "UNSEEN" and crit[1] == "SINCE"
        return "OK", [b" ".join(i for i in self.msgs if i not in self.seen)]

    def fetch(self, i, what):
        self.fetched.append((i, what))
        assert "PEEK" in what            # looking never marks a message read
        raw = self.msgs[i]
        if "HEADER.FIELDS" in what:
            head = raw.split(b"\n\n", 1)[0].split(b"\r\n\r\n", 1)[0]
            return "OK", [(i + b" (BODY[HEADER] {1})", head + b"\r\n\r\n"), b")"]
        return "OK", [(i + b" (BODY[] {1})", raw), b")"]

    def store(self, i, op, flag):
        assert not self.readonly, "store on a read-only mailbox"
        self.stored.append(i)
        self.seen.add(i)

    def logout(self):
        pass


def _mover(calls):
    def mv(root, cid, decision, by, note):
        calls.append((cid, decision, by, note))
        return {"moved": True, "via": "test"}
    return mv


# ------------------------------------------------------------------ the email: numbered, with a reference token
def test_approval_email_numbers_cards_and_carries_the_token(brand):
    root, tk = brand
    r, msg = _batch(root, tk)
    assert r["tickets"] == {"1": "T-1", "2": "T-2", "3": "T-3"}
    m = notify.BATCH_SUBJECT.search(msg["subject"])
    assert m and m.group(1) == r["batch"] and m.group(2) == notify.batch_token(SECRET, r["batch"])
    assert msg["message_id"] == f"<aib.{r['batch']}.{m.group(2)}@brand.test>"
    assert "1. Pause" in msg["body"] and "2. Pause “Retargeting”" in msg["body"] and "3. Pause “Lookalike”" in msg["body"]
    assert f"Ref AIB {r['batch']}.{m.group(2)}" in msg["body"]
    # no public address: no links (a link to this laptop opens nothing from a phone); the email says to reply
    assert "approve?t=" not in msg["body"] and "Reply to this email" in msg["body"] and "NO 2 because" in msg["body"]
    rec = json.loads((root / "outputs/act/outbox" / f"batch_{r['batch']}.json").read_text(encoding="utf-8"))
    assert rec["message_id"] == msg["message_id"] and rec["sent"] is False
    log = notify.read_sent_log(root)
    assert [(x["ticket_id"], x["channel"], x["sent"]) for x in log] == [("T-1", "email", False), ("T-2", "email", False),
                                                                         ("T-3", "email", False)]


def test_links_only_with_a_public_address(brand):
    root, tk = brand
    _, msg = _batch(root, tk[:1], {"APPROVAL_LINK_SECRET": SECRET, "APPROVAL_PUBLIC_URL": "https://tunnel.brand.test/"})
    links = re.findall(r"https://tunnel\.brand\.test/approve\?t=([A-Za-z0-9_\-]+)", msg["body"])
    assert len(links) == 2 and notify.read_link(SECRET, links[0]) == ("T-1", "approved")
    # a relative address (the 25 Nov emails said "/approve?t=...") is no address at all
    assert notify.public_url({"link_base_url": "/approve"}, {}) == ""
    c = notify.card(tk[0])
    assert "/approve?t=" not in notify.email(c, "", SECRET)["body"]
    assert "reply YES" in notify.email(c, "", SECRET)["body"]


def test_single_card_by_email_is_a_batch_of_one(brand):
    root, tk = brand
    r = notify.send(root, tk[0], "ask", {"APPROVAL_LINK_SECRET": SECRET}, dry_run=True)
    assert r == {"channel": "email", "sent": False, "outbox": True}
    msg = json.loads((root / "outputs/act/outbox/T-1.email.json").read_text(encoding="utf-8"))
    m = notify.BATCH_SUBJECT.search(msg["subject"])
    rec = json.loads((root / "outputs/act/outbox" / f"batch_{m.group(1)}.json").read_text(encoding="utf-8"))
    assert rec["tickets"] == {"1": "T-1"} and rec["single"] is True


def test_slack_buttons_only_with_interactivity(brand):
    c = notify.card(_ticket("T-9"))
    assert notify.slack_interactive({}, {"SLACK_SIGNING_SECRET": "s"}) is False                  # nowhere to tap to
    assert notify.slack_interactive({}, {"SLACK_SIGNING_SECRET": "s", "APPROVAL_PUBLIC_URL": "https://x.test"}) is True
    assert notify.slack_interactive({"slack_interactivity": True}, {}) is False                 # no signing secret
    ch, plain = notify.render(c, {"channel": "slack", "slack_channel_id": "C1"}, {"SLACK_SIGNING_SECRET": "s"})
    assert ch == "slack" and [b["type"] for b in plain["blocks"]] == ["section", "context"]
    assert "reply to the approval email" in plain["blocks"][1]["elements"][0]["text"]
    _, live = notify.render(c, {"channel": "slack", "slack_channel_id": "C1", "slack_interactivity": True}, {"SLACK_SIGNING_SECRET": "s"})
    assert [b["type"] for b in live["blocks"]] == ["section", "actions", "context"]


def test_smtp_sends_the_token_as_message_id(brand):
    sent = []

    class S:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def login(self, *a): pass
        def send_message(self, m): sent.append(m)
    import smtplib
    real = smtplib.SMTP_SSL
    smtplib.SMTP_SSL = S
    try:
        notify._smtp({"AGENT_EMAIL": "agent@brand.test", "AGENT_EMAIL_APP_PASSWORD": "x"}, {"email_to": OWNER},
                     {"subject": "[AIB 0a1b2c3d.0123456789] Brand X · Tue: sales …", "body": "brief"})
    finally:
        smtplib.SMTP_SSL = real
    assert sent[0]["Message-ID"] == "<aib.0a1b2c3d.0123456789@brand.test>"    # the morning brief carries it too


# ------------------------------------------------------------------ the reply parser
def test_one_line_reply_with_yes_and_no_is_split():
    assert approvals.parse_reply("YES 1 3, NO 2", 3)["decisions"] == {1: "approved", 3: "approved", 2: "rejected"}
    assert approvals.parse_reply("yes 1 3 no 2", 3)["decisions"] == {1: "approved", 3: "approved", 2: "rejected"}
    assert approvals.parse_reply("YES 1 3. No rush on the rest", 3)["decisions"] == {1: "approved", 3: "approved"}
    r = inbox.read(None, "YES 1, no 2 because a sale starts Friday", {"1": "T-1", "2": "T-2"}, {}, reader="rules")
    assert r["decisions"] == {1: "approved", 2: "rejected"} and r["reasons"] == {2: "a sale starts Friday"}


def test_model_reader_failure_falls_back_to_rules():
    def broken(*a):
        raise RuntimeError("model down")
    r = inbox.read(None, "YES 1\nNO 2", {"1": "a", "2": "b"}, {}, reader=broken)
    assert r["decisions"] == {1: "approved", 2: "rejected"} and r["read_by"] == "rules"
    assert "error" in inbox.read(None, "looks good to me", {"1": "a"}, {}, reader=broken)


# ------------------------------------------------------------------ the loop
def test_poll_moves_cards_once_and_confirms(brand):
    from core.alwayson import store
    root, tk = brand
    r, msg = _batch(root, tk)
    raw = _reply("Re: " + msg["subject"], "YES 1 3\nNO 2 because it is our best seller this week")
    stranger = _reply("Re: " + msg["subject"], "YES", sender="evil@other.test", mid="<x@other.test>")
    unrelated = _reply("Lunch?", "are you free", mid="<lunch@brand.test>")
    imap = FakeIMAP([raw, stranger, unrelated])
    calls = []
    con = store.connect(root)
    out = inbox.poll(root, imap=imap, reader="rules", mover=_mover(calls), con=con)
    assert out["ok"] and out["unseen"] == 3 and out["recorded"] == 1
    assert calls == [("T-1", "approved", f"email:{OWNER}", ""), ("T-2", "rejected", f"email:{OWNER}", "it is our best seller this week"),
                     ("T-3", "approved", f"email:{OWNER}", "")]
    assert imap.readonly is False and imap.stored == [b"1"]                     # only the used reply is marked read
    assert b"3" not in imap.stored          # an approver's other mail: peeked for a quoted token, left unread
    assert not any(i == b"2" and "BODY.PEEK[]" in w for i, w in imap.fetched)   # a stranger: never read past the headers
    # the confirmation: a file in the outbox and a reply row the dispatcher sends only while sending is on
    conf = [f for f in (root / "outputs/act/outbox").glob("reply_*.email.json")]
    assert len(conf) == 1
    body = json.loads(conf[0].read_text(encoding="utf-8"))["body"]
    assert body.startswith("Got your reply. Recorded:") and "2. Pause “Retargeting”: rejected" in body
    rows = con.execute("SELECT kind, status, text FROM outbox").fetchall()
    assert len(rows) == 1 and rows[0]["kind"] == "reply" and rows[0]["status"] == "pending"
    # idempotent: the same reply again (still unread, say another client unmarked it) moves nothing
    imap.seen.clear()
    calls.clear()
    again = inbox.poll(root, imap=imap, reader="rules", mover=_mover(calls), con=con)
    assert calls == [] and again["recorded"] == 0
    con.close()
    done = inbox.processed(root)
    assert done["<r1@brand.test>"]["outcome"] == "recorded"
    assert "<x@other.test>" not in done and "<lunch@brand.test>" not in done      # left alone, still unread
    assert set(inbox.answered(root)) == {"T-1", "T-2", "T-3"}


def test_strangers_forgeries_and_unverified_senders_are_refused(brand):
    root, tk = brand
    _, msg = _batch(root, tk)
    cfg = notify.load_config(root)
    env = {"APPROVAL_LINK_SECRET": SECRET}
    calls = []
    mv = _mover(calls)
    s = inbox.handle(root, _reply("Re: " + msg["subject"], "YES", sender="evil@other.test", mid="<e1@x>"), cfg, env, reader="rules", mover=mv)
    assert s["outcome"] == "refused" and "approver list" in s["message"]
    forged = re.sub(r"\.([0-9a-f]{10})\]", ".0000000000]", msg["subject"])
    f = inbox.handle(root, _reply("Re: " + forged, "YES", mid="<e2@x>"), cfg, env, reader="rules", mover=mv)
    assert f["outcome"] == "not_ours" and "<e2@x>" not in inbox.processed(root)
    u = inbox.handle(root, _reply("Re: " + msg["subject"], "YES", mid="<e3@x>", auth=None), cfg, env, reader="rules", mover=mv)
    assert u["outcome"] == "refused" and "Could not confirm" in u["message"]
    old = inbox.handle(root, _reply("Re: " + msg["subject"], "YES", mid="<e4@x>"), cfg, env, reader="rules", mover=mv,
                       now=__import__("time").time() + 80 * 3600)
    assert old["outcome"] == "expired"
    bad = inbox.handle(root, _reply("Re: " + msg["subject"], "YES 7", mid="<e5@x>"), cfg, env, reader="rules", mover=mv)
    assert bad["outcome"] == "unreadable" and "no change number 7" in bad["message"]
    assert calls == []


def test_reply_with_an_edited_subject_is_found_by_in_reply_to_or_the_quote(brand):
    root, tk = brand
    _, msg = _batch(root, tk)
    cfg, env = notify.load_config(root), {"APPROVAL_LINK_SECRET": SECRET}
    calls = []
    a = inbox.handle(root, _reply("ok", "YES 2", mid="<a1@x>", in_reply_to=msg["message_id"]), cfg, env, reader="rules",
                     mover=_mover(calls))
    assert a["outcome"] == "recorded" and calls == [("T-2", "approved", f"email:{OWNER}", "")]
    ref = re.search(r"Ref AIB \S+", msg["body"]).group(0)
    b = inbox.handle(root, _reply("thoughts", "NO 3 because too soon", mid="<a2@x>", quote=ref), cfg, env, reader="rules",
                     mover=_mover(calls))
    assert b["outcome"] == "recorded" and calls[-1] == ("T-3", "rejected", f"email:{OWNER}", "too soon")


def test_check_is_read_only(brand):
    root, tk = brand
    _, msg = _batch(root, tk)
    imap = FakeIMAP([_reply("Re: " + msg["subject"], "YES"), _reply("hello", "x", mid="<h@x>")])
    r = inbox.check(root, imap=imap)
    assert r["ok"] and r["unseen"] == 2 and r["replies_waiting"] == 1
    assert imap.readonly is True and imap.stored == [] and all("HEADER.FIELDS" in w for _, w in imap.fetched)
    assert inbox.status(root)["check"]["replies_waiting"] == 1
    assert inbox.processed(root) == {}                                       # a check uses nothing


def test_poll_without_a_mailbox_says_why(tmp_path):
    (tmp_path / "approvals.yaml").write_text("channel: email\nemail_approvers: [o@x.test]\n", encoding="utf-8")
    (tmp_path / ".env").write_text("APPROVAL_LINK_SECRET=k\n", encoding="utf-8")
    r = inbox.poll(tmp_path)
    assert r["ok"] is False and "AGENT_EMAIL" in r["why"]
    (tmp_path / "approvals.yaml").write_text("channel: email\n", encoding="utf-8")
    assert "approvers" in inbox.poll(tmp_path)["why"]


def test_move_uses_the_board_card_for_a_ticket(brand, monkeypatch):
    root, _ = brand
    moved = []
    fake = types.ModuleType("core.orchestrator.board")
    fake.find_card = lambda r, ticket_id=None, dedupe_key=None: {"id": "c-42"} if ticket_id == "T-1" else None
    def get_card(r, cid):
        raise ValueError(f"unknown card {cid}")
    fake.get_card = get_card
    def move_card(r, cid, to, by, note="", **k):
        if to == "rejected" and not note:
            raise ValueError("say why")
        moved.append((cid, to, by, note))
        return {"id": cid, "stage": to}
    fake.move_card = move_card
    import core.orchestrator as orch
    monkeypatch.setitem(sys.modules, "core.orchestrator.board", fake)
    monkeypatch.setattr(orch, "board", fake, raising=False)
    r = inbox.move(root, "T-1", "rejected", f"email:{OWNER}", "")
    assert r == {"moved": True, "via": "board", "board_card": "c-42"}
    assert moved == [("c-42", "rejected", f"email:{OWNER}", inbox.NO_REASON)]     # a bare NO still moves the card
    # a number that is not on the board goes to the ledger (api.decide), whose hook moves any card later
    from core.console import api
    monkeypatch.setattr(api, "decide", lambda root, tid, d, by, why="", edit=None: {"ok": True, "message": "ok"})
    assert inbox.move(root, "T-77", "approved", "email:x", "") == {"moved": True, "via": "ledger"}


# ------------------------------------------------------------------ the screen
def test_approval_channels_screen_shows_replies_and_chips(brand, monkeypatch):
    from core.console import approvals_screen as scr
    root, tk = brand
    (root / "outputs/act/daily_run.json").write_text(json.dumps({"tickets": [
        {"ticket_id": t["ticket_id"], "route": "ask_owner", "why": "ask"} for t in tk]}), encoding="utf-8")
    _, msg = _batch(root, tk)
    _batch(root, tk[:1])
    inbox.handle(root, _reply("Re: " + msg["subject"], "NO 2 because stock is low"), notify.load_config(root),
                 {"APPROVAL_LINK_SECRET": SECRET}, reader="rules", mover=_mover([]))
    d = scr.overview(root)
    by = {p["ticket_id"]: p["chips"] for p in d["pending"]}
    assert by["T-1"]["channels"]["email"] == {"n": 2, "sent": 0} and by["T-1"]["answer"] is None
    assert by["T-2"]["channels"]["email"]["n"] == 1 and by["T-2"]["answer"]["decision"] == "rejected"
    assert d["replies"]["mailbox_set"] and d["replies"]["secret_set"] and d["replies"]["used"] == 1
    assert d["public_url"] is False and d["slack_buttons"] is False
    blob = json.dumps(d, ensure_ascii=False)
    assert "core.act serve" not in blob and SECRET not in blob and "agent@brand.test" not in blob
    assert "command" not in d["endpoint"]
    assert any(x["kind"] == "reply confirmation" for x in d["outbox"])
    # the screen's read-only mailbox check is a desk route
    from core.console import desk_routes
    desk_routes.load()
    assert desk_routes.post_role("desk/approvals/imap_check") == "editor"
    monkeypatch.setattr(inbox, "check", lambda root, imap=None, now=None: {"ok": True, "unseen": 0, "replies_waiting": 0})
    assert desk_routes.handle_post(root, "desk/approvals/imap_check", {}, {"by": "owner", "role": "owner"})["ok"]
