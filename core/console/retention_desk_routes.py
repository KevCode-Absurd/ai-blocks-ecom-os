"""Console desk routes for the Retention Desk: email, SMS, WhatsApp and push (PRD-08 section 4.4).

Routes (all under /api/desk/ret/):
  GET  state                       get_state(root)
  GET  brand_kit                   get_brand_kit(root)
  POST pull          editor write  pull_platform(root, platform)              read-only snapshot
  POST import        editor write  import_platform_csv(root, platform, kind, csv_text)
  POST audit         editor write  run_audit(root)
  POST email/generate editor write generate_email(root, payload, by=)
  POST email/revise  editor write  revise_email(root, email_id, payload, by=)
  GET  email/preview?id=&mode=     render_email_preview(root, email_id, mode)  HTML for the iframe
  GET  email/export?id=&format=    export_email(root, email_id, fmt)           download
  GET  flows/plan                  plan_flows(root)
  POST flows/generate editor write generate_flow(root, payload, by=)
  POST message/generate editor write generate_message(root, payload, by=)
  POST message/lint  viewer        lint_sms / lint_whatsapp / lint_push        changes nothing
  POST calendar      editor write  build_calendar(root, payload)
  POST push/preview  editor        preview_push(root, platform, object_type, object_id)
  POST push          owner write   push_to_platform(..., by=, confirm=True)  drafts only; refused without confirm
  GET  push/log                    get_push_log(root)
  GET  item?id=                    any saved email, flow or message

Two extra routes the screens need (not in the PRD 4.4 list):
  GET  message/export?id=&format=dlt_csv|bsp_json   export_message(root, message_id, fmt)
  POST message/revise editor write                  revise_message(root, message_id, payload, by=)

Repeat buyers (10 Dec, core/engine/repeat_buyers.py): collectors and gifters, email + WhatsApp sequences:
  GET  repeat                          get_flows(root)               segments (masked) and both flows
  POST repeat/write    editor write    write_flow(root, payload, by=)  AI writes, Brand Brain checks; drafts only
  POST repeat/ask      editor write    ask_to_send(root, payload, by=) one Board approval card; sends nothing
  POST repeat/push/preview editor      preview_drafts(root, payload)   what a draft push would create
  POST repeat/push     owner write     push_drafts(..., confirm=True)  drafts and template reviews only

The engine is imported when a route first runs, not at import time, so the console starts without loading it.
Nothing here sends or schedules a message to customers, and no key value
is ever returned.
"""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post

ENGINE = "core.engine.retention_desk"
PLATFORMS = ("klaviyo", "whatsapp", "onesignal")
CHANNELS = ("sms", "whatsapp", "push")
PREVIEW_MODES = ("desktop", "mobile", "dark")
EMAIL_FORMATS = ("html", "json")
MESSAGE_FORMATS = ("dlt_csv", "bsp_json", "json")
OBJECT_TYPES = ("email", "flow", "message", "sms", "whatsapp", "push")
JURISDICTIONS = ("global", "US", "IN", "UK", "EU")
SMS_KINDS = ("promotional", "transactional")
MAX_CSV = 5_000_000
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}$")

EMAIL_KEYS = ("purpose", "goal", "brief", "build", "framework", "recipe", "art_direction", "product_ids", "offer",
              "occasion", "flow_key", "step")
REVISE_KEYS = ("module_index", "fields", "subject", "preview_text", "move", "remove", "add", "instruction", "to_blocks")
FLOW_KEYS = ("flow_key", "channels", "category")
MESSAGE_KEYS = ("channel", "purpose", "flow_key", "product_ids", "offer", "jurisdiction", "step")


def _eng():
    """The retention engine, imported on first use (so a missing engine never breaks the rest of the console)."""
    try:
        return importlib.import_module(ENGINE)
    except ModuleNotFoundError as e:
        if e.name == ENGINE:
            raise ValueError("The retention engine is not installed yet (core/engine/retention_desk.py).") from None
        raise


def _by(ctx: dict | None) -> str:
    return str((ctx or {}).get("by") or "owner")


def _id(raw, field: str = "id") -> str:
    s = str(raw or "").strip()
    if not s:
        raise ValueError(f"Missing field: {field}")
    if ".." in s or not _ID.match(s):
        raise ValueError(f"{field} is not a valid id")
    return s


def _choice(raw, allowed: tuple[str, ...], field: str, default: str | None = None) -> str:
    s = str(raw if raw is not None else "").strip()
    if not s and default is not None:
        return default
    for a in allowed:   # case-insensitive match, returned in the allowed spelling
        if s.lower() == a.lower():
            return a
    raise ValueError(f"{field} must be one of: {', '.join(allowed)}")


def _str_list(raw, field: str) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        raw = [x for x in raw.split(",")]
    if not isinstance(raw, list):
        raise ValueError(f"{field} must be a list")
    return [str(x).strip() for x in raw if str(x).strip()][:50]


def _pick(body: dict, keys: tuple[str, ...]) -> dict:
    return {k: body[k] for k in keys if k in body and body[k] is not None}


def _platform(body: dict, default: str | None = None) -> str:
    return _choice(body.get("platform"), PLATFORMS, "platform", default)


def _html(x) -> bytes:
    return x if isinstance(x, (bytes, bytearray)) else str(x or "").encode("utf-8")


# ------------------------------------------------------------------ overview reads

@route_get("desk/ret/state")
def get_ret_state(root: Path, q: dict, ctx: dict) -> dict:
    return _eng().get_state(root)


get_ret_state.nocache = True


@route_get("desk/ret/brand_kit")
def get_ret_brand_kit(root: Path, q: dict, ctx: dict) -> dict:
    return _eng().get_brand_kit(root)


get_ret_brand_kit.nocache = True


# ------------------------------------------------------------------ platforms: read-only pull, CSV import, audit

@route_post("desk/ret/pull", role="editor", write=True)
def post_ret_pull(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return _eng().pull_platform(root, _platform(body, "klaviyo"))


@route_post("desk/ret/import", role="editor", write=True)
def post_ret_import(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    platform = _platform(body, "klaviyo")
    kind = str(body.get("kind") or "").strip().lower()
    if not kind:
        raise ValueError("Missing field: kind (for example flows, campaigns, lists or segments)")
    if not re.fullmatch(r"[a-z_]{2,40}", kind):
        raise ValueError("kind is not valid")
    csv_text = body.get("csv_text") if "csv_text" in body else body.get("csv")
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("Missing field: csv_text (paste the CSV export or pick the file)")
    if len(csv_text) > MAX_CSV:
        raise ValueError("That CSV is too big (over 5 MB). Export a shorter date range.")
    return _eng().import_platform_csv(root, platform, kind, csv_text)


@route_post("desk/ret/audit", role="editor", write=True)
def post_ret_audit(root: Path, body: dict, ctx: dict) -> dict:
    return _eng().run_audit(root)


# ------------------------------------------------------------------ Email studio

@route_post("desk/ret/email/generate", role="editor", write=True)
def post_ret_email_generate(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    payload = _pick(body, EMAIL_KEYS)
    payload["purpose"] = _choice(payload.get("purpose"), ("campaign", "flow"), "purpose", "campaign")
    if "product_ids" in payload:
        payload["product_ids"] = _str_list(payload["product_ids"], "product_ids")
    if payload["purpose"] == "flow" and not str(payload.get("flow_key") or "").strip():
        raise ValueError("Pick the flow this email belongs to (flow_key).")
    return _eng().generate_email(root, payload, by=_by(ctx))


@route_post("desk/ret/email/revise", role="editor", write=True)
def post_ret_email_revise(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    email_id = _id(body.get("email_id") or body.get("id"), "email_id")
    payload = _pick(body, REVISE_KEYS)
    if not payload:
        raise ValueError("Nothing to change: send module_index and fields, subject, preview_text, move, remove, add, "
                         "instruction or to_blocks.")
    if "fields" in payload and not isinstance(payload["fields"], dict):
        raise ValueError("fields must be an object")
    if "fields" in payload and "module_index" not in payload:
        raise ValueError("Missing field: module_index")
    return _eng().revise_email(root, email_id, payload, by=_by(ctx))


@route_get("desk/ret/email/preview")
def get_ret_email_preview(root: Path, q: dict, ctx: dict) -> tuple[bytes, str]:
    q = q or {}
    email_id = _id(q.get("id") or q.get("email_id"), "id")
    mode = _choice(q.get("mode"), PREVIEW_MODES, "mode", "desktop")
    return _html(_eng().render_email_preview(root, email_id, mode=mode)), "text/html"


get_ret_email_preview.nocache = True


@route_get("desk/ret/email/export")
def get_ret_email_export(root: Path, q: dict, ctx: dict) -> tuple[bytes, str, str]:
    q = q or {}
    email_id = _id(q.get("id") or q.get("email_id"), "id")
    fmt = _choice(q.get("format") or q.get("fmt"), EMAIL_FORMATS, "format", "html")
    return _eng().export_email(root, email_id, fmt=fmt)


get_ret_email_export.nocache = True


# ------------------------------------------------------------------ Flows

@route_get("desk/ret/flows/plan")
def get_ret_flows_plan(root: Path, q: dict, ctx: dict) -> dict:
    return _eng().plan_flows(root)


get_ret_flows_plan.nocache = True


@route_post("desk/ret/flows/generate", role="editor", write=True)
def post_ret_flows_generate(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    payload = _pick(body, FLOW_KEYS)
    if not str(payload.get("flow_key") or "").strip():
        raise ValueError("Missing field: flow_key")
    if "channels" in payload:
        chans = _str_list(payload["channels"], "channels")
        bad = [c for c in chans if c not in ("email",) + CHANNELS]
        if bad:
            raise ValueError("channels may be email, sms, whatsapp or push")
        payload["channels"] = chans
    return _eng().generate_flow(root, payload, by=_by(ctx))


# ------------------------------------------------------------------ SMS, WhatsApp and push

@route_post("desk/ret/message/generate", role="editor", write=True)
def post_ret_message_generate(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    payload = _pick(body, MESSAGE_KEYS)
    payload["channel"] = _choice(payload.get("channel"), CHANNELS, "channel")
    if "jurisdiction" in payload:
        payload["jurisdiction"] = _choice(payload["jurisdiction"], JURISDICTIONS, "jurisdiction", "global")
    if "product_ids" in payload:
        payload["product_ids"] = _str_list(payload["product_ids"], "product_ids")
    return _eng().generate_message(root, payload, by=_by(ctx))


@route_post("desk/ret/message/lint", role="viewer")
def post_ret_message_lint(root: Path, body: dict, ctx: dict) -> dict:
    """Live counters and checks while the owner types. Changes nothing."""
    body = body or {}
    channel = _choice(body.get("channel"), CHANNELS, "channel")
    eng = _eng()
    if channel == "sms":
        text = body.get("text")
        if text is None and isinstance(body.get("sms"), dict):
            text = body["sms"].get("text")
        return eng.lint_sms(str(text or ""),
                            jurisdiction=_choice(body.get("jurisdiction"), JURISDICTIONS, "jurisdiction", "global"),
                            kind=_choice(body.get("kind"), SMS_KINDS, "kind", "promotional"))
    if channel == "whatsapp":
        template = body.get("template") if "template" in body else body.get("whatsapp")
        if not isinstance(template, dict):
            raise ValueError("Missing field: template (the WhatsApp template as an object)")
        return eng.lint_whatsapp(template)
    push = body.get("push")
    if not isinstance(push, dict):
        raise ValueError("Missing field: push (title, body, url, image)")
    return eng.lint_push(push)


@route_post("desk/ret/message/revise", role="editor", write=True)
def post_ret_message_revise(root: Path, body: dict, ctx: dict) -> dict:
    """Save the owner's edits to a message."""
    body = body or {}
    message_id = _id(body.get("message_id") or body.get("id"), "message_id")
    payload = {k: body[k] for k in ("sms", "whatsapp", "push", "jurisdiction") if isinstance(body.get(k), (dict, str))}
    if not payload:
        raise ValueError("Nothing to change: send sms, whatsapp or push.")
    return _eng().revise_message(root, message_id, payload, by=_by(ctx))


@route_get("desk/ret/message/export")
def get_ret_message_export(root: Path, q: dict, ctx: dict) -> tuple[bytes, str, str]:
    """India DLT template CSV or WhatsApp BSP JSON."""
    q = q or {}
    message_id = _id(q.get("id") or q.get("message_id"), "id")
    fmt = _choice(q.get("format") or q.get("fmt"), MESSAGE_FORMATS, "format", "json")
    return _eng().export_message(root, message_id, fmt=fmt)


get_ret_message_export.nocache = True


# ------------------------------------------------------------------ calendar

@route_post("desk/ret/calendar", role="editor", write=True)
def post_ret_calendar(root: Path, body: dict, ctx: dict) -> dict:
    payload = dict(body or {})
    if "weeks" in payload:
        try:
            weeks = int(payload["weeks"])
        except (TypeError, ValueError):
            raise ValueError("weeks must be a whole number") from None
        if not 1 <= weeks <= 12:
            raise ValueError("weeks must be between 1 and 12")
        payload["weeks"] = weeks
    else:
        payload["weeks"] = 4
    return _eng().build_calendar(root, payload)


# ------------------------------------------------------------------ push: drafts only, preview first, owner confirms

def _push_args(body: dict) -> tuple[str, str, str]:
    platform = _platform(body)
    object_type = _choice(body.get("object_type") or body.get("type"), OBJECT_TYPES, "object_type")
    object_id = _id(body.get("object_id") or body.get("id"), "object_id")
    return platform, object_type, object_id


@route_post("desk/ret/push/preview", role="editor")
def post_ret_push_preview(root: Path, body: dict, ctx: dict) -> dict:
    platform, object_type, object_id = _push_args(body or {})
    return _eng().preview_push(root, platform, object_type, object_id)


@route_post("desk/ret/push", role="owner", write=True)
def post_ret_push(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    platform, object_type, object_id = _push_args(body)
    if body.get("confirm") is not True:
        raise ValueError("Not pushed. Look at the preview first, then confirm (confirm: true). "
                         "This only creates a draft or submits a template for review; nothing is sent to customers.")
    return _eng().push_to_platform(root, platform, object_type, object_id, by=_by(ctx), confirm=True)


@route_get("desk/ret/push/log")
def get_ret_push_log(root: Path, q: dict, ctx: dict) -> dict:
    items = _eng().get_push_log(root)
    return {"ok": True, "items": list(items or [])}


get_ret_push_log.nocache = True


# ------------------------------------------------------------------ repeat buyers: collectors and gifters

REPEAT_ENGINE = "core.engine.repeat_buyers"
REPEAT_FLOWS = ("collector_next_piece", "gifter_occasion")
REPEAT_CHANNELS = ("email", "whatsapp")


def _repeat():
    try:
        return importlib.import_module(REPEAT_ENGINE)
    except ModuleNotFoundError as e:
        if e.name == REPEAT_ENGINE:
            raise ValueError("The repeat buyers engine is not installed yet (core/engine/repeat_buyers.py).") from None
        raise


def _repeat_payload(body: dict, *, channels: tuple[str, ...] | None = None) -> dict:
    flow_key = _choice((body or {}).get("flow_key"), REPEAT_FLOWS, "flow_key")
    out: dict = {"flow_key": flow_key}
    if channels is not None:
        out["channel"] = _choice((body or {}).get("channel"), channels, "channel",
                                 "both" if "both" in channels else None)
    return out


@route_get("desk/ret/repeat")
def get_ret_repeat(root: Path, q: dict, ctx: dict) -> dict:
    return _repeat().get_flows(root)


get_ret_repeat.nocache = True


@route_post("desk/ret/repeat/write", role="editor", write=True)
def post_ret_repeat_write(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    payload = _repeat_payload(body)
    if "channels" in body:
        chans = _str_list(body["channels"], "channels")
        if not chans or any(c not in REPEAT_CHANNELS for c in chans):
            raise ValueError("channels may be email and whatsapp")
        payload["channels"] = chans
    return _repeat().write_flow(root, payload, by=_by(ctx))


@route_post("desk/ret/repeat/ask", role="editor", write=True)
def post_ret_repeat_ask(root: Path, body: dict, ctx: dict) -> dict:
    """Posts one approval card on the Board. Sends nothing."""
    return _repeat().ask_to_send(root, _repeat_payload(body or {}, channels=("email", "whatsapp", "both")), by=_by(ctx))


@route_post("desk/ret/repeat/push/preview", role="editor")
def post_ret_repeat_push_preview(root: Path, body: dict, ctx: dict) -> dict:
    return _repeat().preview_drafts(root, _repeat_payload(body or {}, channels=REPEAT_CHANNELS))


@route_post("desk/ret/repeat/push", role="owner", write=True)
def post_ret_repeat_push(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    payload = _repeat_payload(body, channels=REPEAT_CHANNELS)
    if body.get("confirm") is not True:
        raise ValueError("Not pushed. Look at the preview first, then confirm (confirm: true). "
                         "This only creates drafts or submits templates for review; nothing is sent to customers.")
    return _repeat().push_drafts(root, payload, by=_by(ctx), confirm=True)


# ------------------------------------------------------------------ any saved email, flow or message

_ITEM_DIRS = ("emails", "flows", "messages")


@route_get("desk/ret/item")
def get_ret_item(root: Path, q: dict, ctx: dict) -> dict:
    q = q or {}
    item_id = _id(q.get("id"), "id")
    eng = _eng()
    fn = getattr(eng, "get_item", None)   # PRD 4.2 has no reader for one saved object; use the engine's if it has one
    if callable(fn):
        return fn(root, item_id)
    base = Path(root) / "outputs" / "retention_desk"
    for sub in _ITEM_DIRS:
        p = base / sub / f"{item_id}.json"
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                raise ValueError("That saved item could not be read.") from None
    raise ValueError("No saved email, flow or message has that id.")


get_ret_item.nocache = True
