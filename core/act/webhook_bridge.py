"""Interactive 1-tap Slack & WhatsApp approval webhook bridge mounted directly on the main Console / Web App.

Delegates cryptographic verification, approver allowlists, decision-ledger writes, and Board card sync
directly to ``core.act.approvals`` (GP-3 canonical owner) so zero approval logic is duplicated.

Routes mounted by ``core/console/serve.py``:
  - ``POST /hooks/approvals/<brand>/slack``      Slack Block Kit Approve / Reject / Why buttons + modal submissions
  - ``GET  /hooks/approvals/<brand>/whatsapp``   Meta WhatsApp Cloud API webhook verification challenge
  - ``POST /hooks/approvals/<brand>/whatsapp``   WhatsApp interactive quick-reply buttons (approve/reject/why)
"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.request
from pathlib import Path
from typing import Any

import yaml

from core import env_util
from core.act import approvals
from core.memory.warehouse import open_db

_BRAND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_HOOK_RE = re.compile(r"^/hooks/approvals/([a-z0-9][a-z0-9_-]{0,63})/(slack|whatsapp)/?$")


def match_hook_path(path: str) -> tuple[str, str] | None:
    """Return `(brand_id, channel)` if `path` matches an interactive approval webhook, else None."""
    m = _HOOK_RE.fullmatch(str(path or "").strip())
    if not m:
        return None
    return m.group(1), m.group(2)


def _resolve_brand_root(clients_dir: Path, brand_id: str) -> Path | None:
    if not _BRAND_RE.fullmatch(brand_id):
        return None
    base = Path(clients_dir).resolve()
    cand = (base / brand_id).resolve()
    if base not in cand.parents or not cand.is_dir():
        return None
    return cand


def _approvals_cfg(brand_root: Path) -> dict[str, Any]:
    p = brand_root / "approvals.yaml"
    if not p.is_file():
        return {}
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _load_open_tickets(brand_root: Path) -> dict[str, dict[str, Any]]:
    """Collect open approval tickets from `outputs/act/outbox` and `outputs/board/board.json`."""
    tickets: dict[str, dict[str, Any]] = {}
    outbox = brand_root / "outputs" / "act" / "outbox"
    if outbox.is_dir():
        for p in sorted(outbox.glob("*.json")):
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(doc, dict) and doc.get("ticket_id"):
                tickets[str(doc["ticket_id"])] = doc
    board_p = brand_root / "outputs" / "board" / "board.json"
    if board_p.is_file():
        try:
            bdoc = json.loads(board_p.read_text(encoding="utf-8"))
            for c in bdoc.get("cards") or []:
                tid = str(c.get("ticket_id") or c.get("id") or "")
                if tid and tid not in tickets:
                    tickets[tid] = c
        except (OSError, ValueError):
            pass
    return tickets


def _brand_env(brand_root: Path) -> dict[str, str]:
    merged: dict[str, str] = {}
    env_file = Path(brand_root) / ".env"
    if env_file.is_file():
        merged.update(env_util.parse_env_file(env_file))
    for k in (
        "SLACK_SIGNING_SECRET",
        "SLACK_BOT_TOKEN",
        "WHATSAPP_APP_SECRET",
        "WHATSAPP_VERIFY_TOKEN",
        "WHATSAPP_TOKEN",
        "WHATSAPP_PHONE_NUMBER_ID",
    ):
        if k not in merged and os.environ.get(k):
            merged[k] = str(os.environ[k]).strip()
    return merged


def _post_json_bg(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None) -> None:
    def _go() -> None:
        try:
            hdrs = {"Content-Type": "application/json; charset=utf-8"}
            if headers:
                hdrs.update(headers)
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers=hdrs,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10):
                pass
        except Exception:
            pass

    threading.Thread(target=_go, daemon=True).start()


def handle_whatsapp_verify(clients_dir: Path, brand_id: str, query: dict[str, Any]) -> tuple[int, bytes, str]:
    """Answer Meta WhatsApp webhook subscription verification (`hub.challenge`)."""
    root = _resolve_brand_root(clients_dir, brand_id)
    if root is None:
        return 404, b'{"error":"unknown brand"}', "application/json"
    env = _brand_env(root)
    expected = str(env.get("WHATSAPP_VERIFY_TOKEN") or "").strip()
    mode = str(query.get("hub.mode") or "")
    token = str(query.get("hub.verify_token") or "")
    challenge = str(query.get("hub.challenge") or "")
    if not expected or mode != "subscribe" or token != expected:
        return 403, b"forbidden", "text/plain"
    return 200, challenge.encode("utf-8"), "text/plain"


def handle_slack_webhook(
    clients_dir: Path,
    brand_id: str,
    body: bytes,
    headers: dict[str, str],
) -> tuple[int, bytes, str]:
    """Verify Slack Block Kit button tap, record decision in ledger + Board, and update Slack card."""
    root = _resolve_brand_root(clients_dir, brand_id)
    if root is None:
        return 404, b'{"error":"unknown brand"}', "application/json"
    env = _brand_env(root)
    secret = str(env.get("SLACK_SIGNING_SECRET") or "").strip()
    if not secret:
        return 403, b'{"error":"SLACK_SIGNING_SECRET not configured for this brand"}', "application/json"
    cfg = _approvals_cfg(root)
    slack_cfg = cfg.get("slack") if isinstance(cfg.get("slack"), dict) else {}
    approvers = [str(x) for x in (slack_cfg.get("approvers") or cfg.get("approvers") or []) if x]
    tickets = _load_open_tickets(root)

    con = open_db(root / "warehouse.duckdb", read_only=False)
    try:
        res = approvals.handle_slack(con, body, headers, secret, approvers, tickets, root=root)
    finally:
        con.close()

    # Asynchronous Slack card update & optional rejection modal (keeps HTTP response under Slack's 3s SLA)
    bot_tok = str(env.get("SLACK_BOT_TOKEN") or "").strip()
    if res.get("response_url") and res.get("slack_reply"):
        _post_json_bg(str(res["response_url"]), res["slack_reply"])
    if bot_tok and res.get("open_modal"):
        _post_json_bg(
            "https://slack.com/api/views.open",
            res["open_modal"],
            headers={"Authorization": f"Bearer {bot_tok}"},
        )
    if bot_tok and res.get("thread_reply"):
        _post_json_bg(
            "https://slack.com/api/chat.postMessage",
            res["thread_reply"],
            headers={"Authorization": f"Bearer {bot_tok}"},
        )

    status = int(res.get("status") or (200 if res.get("ok") else 400))
    reply = {"ok": bool(res.get("ok")), "message": str(res.get("message") or "")}
    return status, json.dumps(reply).encode("utf-8"), "application/json"


def handle_whatsapp_webhook(
    clients_dir: Path,
    brand_id: str,
    body: bytes,
    headers: dict[str, str],
) -> tuple[int, bytes, str]:
    """Verify WhatsApp interactive button tap, record decision in ledger + Board, and note 24h window."""
    root = _resolve_brand_root(clients_dir, brand_id)
    if root is None:
        return 404, b'{"error":"unknown brand"}', "application/json"
    env = _brand_env(root)
    app_secret = str(env.get("WHATSAPP_APP_SECRET") or "").strip()
    if not app_secret:
        return 403, b'{"error":"WHATSAPP_APP_SECRET not configured for this brand"}', "application/json"
    cfg = _approvals_cfg(root)
    wa_cfg = cfg.get("whatsapp") if isinstance(cfg.get("whatsapp"), dict) else {}
    raw_approvers = wa_cfg.get("approver_hashes") or wa_cfg.get("approvers") or []
    approver_hashes = [
        str(x) if re.fullmatch(r"[0-9a-f]{64}", str(x).lower()) else approvals.hashed(str(x))
        for x in raw_approvers
        if x
    ]
    tickets = _load_open_tickets(root)

    con = open_db(root / "warehouse.duckdb", read_only=False)
    try:
        res = approvals.handle_whatsapp(con, body, headers, app_secret, approver_hashes, tickets, root)
    finally:
        con.close()

    if res.get("status") != 401:
        approvals.note_whatsapp_inbound(root, body)

    status = int(res.get("status") or (200 if res.get("ok") else 400))
    return status, json.dumps(res).encode("utf-8"), "application/json"


def webhook_urls(brand_root: Path, public_origin: str | None = None) -> dict[str, Any]:
    """Return copy-ready Slack & WhatsApp 1-tap approval webhook URLs and readiness flags."""
    origin = str(public_origin or os.environ.get("AIB_PUBLIC_ORIGIN") or "").strip().rstrip("/")
    bid = Path(brand_root).name
    env = _brand_env(Path(brand_root))
    return {
        "brand": bid,
        "public_origin": origin,
        "slack_url": f"{origin}/hooks/approvals/{bid}/slack" if origin else f"/hooks/approvals/{bid}/slack",
        "whatsapp_url": f"{origin}/hooks/approvals/{bid}/whatsapp" if origin else f"/hooks/approvals/{bid}/whatsapp",
        "slack_ready": bool(env.get("SLACK_SIGNING_SECRET")),
        "whatsapp_ready": bool(env.get("WHATSAPP_APP_SECRET") and env.get("WHATSAPP_VERIFY_TOKEN")),
    }
