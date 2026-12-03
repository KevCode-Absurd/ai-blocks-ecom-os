"""The outbox: a run never sends. Its message becomes one row; the dispatcher delivers due rows to the OWNER only,
in the channel clients/<brand>/approvals.yaml names (Slack, WhatsApp, Teams or email). There is no recipient
argument anywhere, so the agent cannot message a customer, a supplier or anyone else.

Sending is off until the owner turns it on (tuning alwayson.send, default false): each message is written to
outputs/alwayson/outbox/<id>.json and marked held. Retries after 10 s, 1 min, 10 min and 1 h; the fifth failure
marks the row dead and writes outputs/alwayson/dead.md for the console. The same text inside a week is not sent
again (memory/reported.md). An empty message or the single word SILENT writes no row.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from core.alwayson import memory, store

BACKOFF = [timedelta(seconds=10), timedelta(minutes=1), timedelta(minutes=10), timedelta(hours=1)]


def queue(con, root: Path, key: str, text: str, session: str = "owner") -> int | None:
    text = (text or "").strip()
    if not text or text.upper() == "SILENT" or memory.already_reported(root, text):
        return None
    cur = con.execute("INSERT OR IGNORE INTO outbox(idempotency_key, session, text, next_at, created_at) VALUES (?,?,?,?,?)",
                      (key, session, text, store.iso(store.now()), store.iso(store.now())))
    return cur.lastrowid if cur.rowcount else None


def _owner_message(cfg: dict, env: dict, text: str) -> tuple[str, str, dict, dict]:
    """(channel, url, body, headers) for one plain-text message to the owner's channel."""
    ch = cfg.get("channel") or "file"
    if ch == "slack" and env.get("SLACK_WEBHOOK_URL") and not env.get("SLACK_BOT_TOKEN"):   # an incoming webhook only
        return ch, env["SLACK_WEBHOOK_URL"], {"text": text}, {}
    if ch == "slack":
        return ch, "https://slack.com/api/chat.postMessage", {"channel": cfg.get("slack_channel_id"), "text": text}, \
            {"Authorization": f"Bearer {env.get('SLACK_BOT_TOKEN', '')}"}
    if ch == "teams":
        return ch, env.get("TEAMS_WEBHOOK_URL", ""), {"text": text}, {}
    if ch == "whatsapp":
        ver = cfg.get("graph_version", "v25.0")
        return ch, f"https://graph.facebook.com/{ver}/{env.get('WHATSAPP_PHONE_NUMBER_ID', '')}/messages", \
            {"messaging_product": "whatsapp", "to": env.get("WHATSAPP_OWNER_NUMBER"), "type": "text",
             "text": {"body": text[:4000]}}, {"Authorization": f"Bearer {env.get('WHATSAPP_TOKEN', '')}"}
    return ch, "", {"subject": "Your media buyer", "text": text}, {}


def dispatch(con, root: Path, *, send: bool, cfg: dict | None = None, env: dict | None = None, post=None,
             smtp=None) -> dict:
    out_dir = Path(root) / "outputs" / "alwayson" / "outbox"
    out_dir.mkdir(parents=True, exist_ok=True)
    n = {"sent": 0, "held": 0, "failed": 0, "dead": 0}
    due = con.execute("SELECT * FROM outbox WHERE status IN ('pending','failed') AND next_at <= ? ORDER BY id",
                      (store.iso(store.now()),)).fetchall()
    if not due:      # most ticks: nothing to send, so skip loading the senders (core.act.refresh pulls in pandas)
        return n
    from core.act import notify, refresh  # noqa: PLC0415
    cfg = cfg if cfg is not None else notify.load_config(root)
    env = env if env is not None else refresh.env(root)
    post = post or notify._post  # noqa: SLF001
    for r in due:
        ch, url, body, headers = _owner_message(cfg, env, r["text"])
        (out_dir / f"{r['id']}.json").write_text(json.dumps({"channel": ch, "text": r["text"]}, ensure_ascii=False,
                                                            indent=2), encoding="utf-8")
        if not send or ch == "file":
            con.execute("UPDATE outbox SET status='held', channel=? WHERE id=?", (ch, r["id"]))
            memory.mark_reported(root, r["text"])
            n["held"] += 1
            continue
        try:
            if ch == "email":
                (smtp or notify._smtp)(env, cfg, {"subject": body["subject"], "body": body["text"]})  # noqa: SLF001
            else:
                res = post(url, body, headers)
                if isinstance(res, dict) and res.get("ok") is False:
                    raise RuntimeError(str(res.get("error") or res))
            con.execute("UPDATE outbox SET status='sent', sent_at=?, channel=? WHERE id=?",
                        (store.iso(store.now()), ch, r["id"]))
            memory.mark_reported(root, r["text"])
            n["sent"] += 1
        except Exception as e:  # noqa: BLE001
            a = r["attempts"] + 1
            if a > len(BACKOFF):
                con.execute("UPDATE outbox SET status='dead', attempts=?, error=? WHERE id=?", (a, str(e)[:500], r["id"]))
                with (Path(root) / "outputs" / "alwayson" / "dead.md").open("a", encoding="utf-8") as f:
                    f.write(f"- outbox {r['id']} ({ch}) could not be delivered after {a} tries: {str(e)[:200]}\n")
                n["dead"] += 1
            else:
                con.execute("UPDATE outbox SET status='failed', attempts=?, error=?, next_at=? WHERE id=?",
                            (a, str(e)[:500], store.iso(store.now() + BACKOFF[a - 1]), r["id"]))
                n["failed"] += 1
    return n
