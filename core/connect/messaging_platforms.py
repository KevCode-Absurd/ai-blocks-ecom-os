"""Messaging platforms for the Retention Desk (PRD-08 section 4.3): Klaviyo, WhatsApp Cloud API and OneSignal.

Drafts only. A push creates a Klaviyo template, a draft campaign or a draft flow, submits a WhatsApp template for
Meta's review, or creates a OneSignal template. Nothing here schedules or sends a message to a customer: there is no
call to Klaviyo's campaign-send-jobs, no WhatsApp /messages call and no OneSignal /notifications call.

Public functions:
    platform_status(root)                                   keys present (booleans only), settings, last pull
    build_payloads(platform, obj, brand_kit=None, *, settings=None)
                                                            PURE: the exact ordered HTTP calls a push would make
    preview(root, platform, obj, brand_kit=None)            build_payloads with this brand's settings and flow steps
    export_push_plan(root, platform, obj, brand_kit=None)   the same plan as a JSON file, for the connector route
    push(root, platform, obj, *, brand_kit=None, transport=None, sleep=None)
                                                            run those calls, thread ids, stop on the first error
    pull_klaviyo(root, *, transport=None, sleep=None, now=None)
                                                            read-only snapshot -> outputs/retention_desk/platform/
    save_klaviyo_snapshot(root, flows=..., campaigns=..., lists=..., segments=..., metrics=..., reports=...)
                                                            the snapshot writer the API and connector routes share
    import_klaviyo_csv(root, kind, csv_text)                Klaviyo flow or campaign CSV export -> same snapshot
    export_dlt_csv(messages), export_whatsapp_bsp_json(messages)
                                                            files for routes with no write API

Keys (brand .env only, read through core/env_util.py, never returned, logged or put in an error):
    KLAVIYO_PRIVATE_API_KEY, WHATSAPP_TOKEN, WHATSAPP_BUSINESS_ACCOUNT_ID, ONESIGNAL_APP_ID, ONESIGNAL_API_KEY
The WhatsApp account id and the OneSignal app id stay as the placeholders {WABA_ID} and {ONESIGNAL_APP_ID} in every
preview; push swaps them in only for the request it sends.

Settings: clients/<slug>/outputs/retention_desk/settings.json (shape in SETTINGS_DEFAULTS). Platform writes are off
when `platform_writes` (or `retention.platform_writes`) is false there or `retention.platform_writes` is false in
clients/<slug>/brand.yaml.

Official docs this module follows (checked 2 Dec 2026):
  Klaviyo, pinned revision 2026-07-15
    Create Template           https://developers.klaviyo.com/en/v2026-07-15/reference/create_template
    Create Campaign           https://developers.klaviyo.com/en/v2026-07-15/reference/create_campaign
    Campaigns API overview    https://developers.klaviyo.com/en/docs/campaigns_api_overview
    Assign Template           https://developers.klaviyo.com/en/v2026-07-15/reference/assign_template_to_campaign_message
    Create Flow, Flows API    https://developers.klaviyo.com/en/v2026-07-15/reference/flows_api_overview
                              https://developers.klaviyo.com/en/reference/create_flow
    Reporting API             https://developers.klaviyo.com/en/reference/query_flow_values
                              https://developers.klaviyo.com/en/reference/query_campaign_values
    Changelog                 https://developers.klaviyo.com/en/docs/changelog_
  Why 2026-07-15 and not 2026-10-15: 2026-10-15 replaced the Create Campaign body with the new omnichannel model
  (breaking). 2026-07-15 is the newest revision with the documented campaign shape used here, and Create Flow has been
  GA since 2025-01-15, so this revision can create draft flows.
  WhatsApp Cloud API message templates
    https://developers.facebook.com/docs/whatsapp/business-management-api/message-templates
    https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/components
  OneSignal templates
    https://documentation.onesignal.com/reference/create-template

Every network call goes through `transport(method, url, headers, json_body) -> (status, json)`; tests pass a fake one.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from core import env_util

log = logging.getLogger(__name__)

Transport = Callable[[str, str, dict, "dict | None"], "tuple[int, dict]"]

PLATFORMS = ("klaviyo", "whatsapp", "onesignal")
KEYS = {
    "klaviyo": ("KLAVIYO_PRIVATE_API_KEY",),
    "whatsapp": ("WHATSAPP_TOKEN", "WHATSAPP_BUSINESS_ACCOUNT_ID"),
    "onesignal": ("ONESIGNAL_APP_ID", "ONESIGNAL_API_KEY"),
}
ALL_KEYS = tuple(k for ks in KEYS.values() for k in ks)

KLAVIYO_BASE = "https://a.klaviyo.com"
KLAVIYO_REVISION = "2026-07-15"
KLAVIYO_FLOW_API = True          # Create Flow is GA from revision 2025-01-15, so the pinned revision supports it
KLAVIYO_UI = "https://www.klaviyo.com"
WHATSAPP_BASE = "https://graph.facebook.com"
WHATSAPP_GRAPH_VERSION = "v25.0"  # same default as core/act/notify.py; settings.whatsapp.graph_version overrides
WHATSAPP_MANAGER_URL = "https://business.facebook.com/wa/manage/message-templates/"
ONESIGNAL_BASE = "https://api.onesignal.com"
ONESIGNAL_DASHBOARD_URL = "https://dashboard.onesignal.com/"

RETENTION_DIR = Path("outputs") / "retention_desk"
SETTINGS_FILE = RETENTION_DIR / "settings.json"
PLATFORM_DIR = RETENTION_DIR / "platform"

SETTINGS_DEFAULTS = {
    "platform_writes": True,
    "klaviyo": {
        "default_list_ids": [],      # lists or segments a draft email campaign goes to
        "excluded_list_ids": [],
        "sms_list_ids": [],          # for draft SMS campaigns; falls back to default_list_ids
        "from_email": "",
        "from_label": "",
        "reply_to_email": "",
        "sms_sender": "",            # shown on the status card; Klaviyo sets the SMS sender per account
        "welcome_list_id": "",       # list that triggers a list-triggered flow (welcome)
        "metric_ids": {},            # metric name -> id, e.g. {"Started Checkout": "AbC123"}; filled from the pull
        "flow_api": KLAVIYO_FLOW_API,
        "sms_render_options": {"shorten_links": True, "add_org_prefix": True, "add_info_link": True,
                               "add_opt_out_language": True},
    },
    "whatsapp": {"graph_version": WHATSAPP_GRAPH_VERSION, "default_language": "en"},
    "onesignal": {"language": "en"},
}

REPORT_STATS = ["recipients", "open_rate", "click_rate", "conversion_rate", "conversion_value",
                "revenue_per_recipient", "unsubscribe_rate", "spam_complaint_rate"]
REPORT_WINDOWS = ("last_30_days", "last_90_days")
RATE_FIELDS = ("open_rate", "click_rate", "conversion_rate", "unsubscribe_rate", "spam_complaint_rate")
MAX_PAGES = 200
MAX_COUNT_LOOKUPS = 25
MAX_RETRIES = 5

WA_CATEGORIES = {"MARKETING", "UTILITY", "AUTHENTICATION"}
WA_BUTTON_TYPES = {"quick_reply": "QUICK_REPLY", "url": "URL", "phone_number": "PHONE_NUMBER", "phone": "PHONE_NUMBER",
                   "copy_code": "COPY_CODE"}


class PlatformError(RuntimeError):
    """A scrubbed error: its text never holds a key, a token or an auth header."""


# ------------------------------------------------------------------ small helpers

def _now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _read_json(path: Path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _atomic_write_json(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


_SECRETISH = re.compile(r"(key|token|secret|password|authorization)", re.I)


def _safe_settings(d):
    """Drop anything in settings whose name looks like a secret, so a key pasted there is never shown."""
    if isinstance(d, dict):
        return {k: _safe_settings(v) for k, v in d.items() if not _SECRETISH.search(str(k))}
    if isinstance(d, list):
        return [_safe_settings(x) for x in d]
    return d


def load_settings(root: Path) -> dict:
    raw = _read_json(Path(root) / SETTINGS_FILE, {})
    return _merge(SETTINGS_DEFAULTS, raw if isinstance(raw, dict) else {})


def writes_enabled(root: Path, settings: dict | None = None) -> bool:
    s = settings if settings is not None else load_settings(root)
    if s.get("platform_writes") is False or (s.get("retention") or {}).get("platform_writes") is False:
        return False
    p = Path(root) / "brand.yaml"
    if p.exists():
        try:
            import yaml
            data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            if ((data.get("retention") or {}) if isinstance(data, dict) else {}).get("platform_writes") is False:
                return False
        except Exception:
            return False
    return True


def _secrets(root: Path) -> list[str]:
    env = env_util.load_env(Path(root))
    return sorted({v for k in ALL_KEYS if len(v := (env.get(k) or "").strip()) >= 4}, key=len, reverse=True)


_AUTH_PATTERNS = [
    re.compile(r"(?i)authorization\s*[:=]?\s*(klaviyo-api-key|bearer|key|basic)?\s*[^\s,;\"'}]*"),
    re.compile(r"(?i)klaviyo-api-key\s+[^\s,;\"'}]+"),
    re.compile(r"(?i)bearer\s+[^\s,;\"'}]+"),
    re.compile(r"(?i)\b(pk_[A-Za-z0-9]{8,}|EAA[A-Za-z0-9]{16,}|os_v2_[A-Za-z0-9_]{8,})"),
    re.compile(r"(?i)(access_token|api_key|token)=[^&\s]+"),
]


def scrub(text, secrets: list[str] | tuple = ()) -> str:
    """Remove every known secret value and anything that looks like an auth header from `text`."""
    s = str(text if text is not None else "")
    for v in secrets:
        if v:
            s = s.replace(v, "[hidden]")
    for pat in _AUTH_PATTERNS:
        s = pat.sub("[hidden]", s)
    return s[:600]


def _scrub_obj(o, secrets, patterns: bool = True):
    """Scrub every string in a nested result. patterns=False only removes the brand's own key values (used for
    pulled data, so a flow named with a word like 'bearer' is not mangled)."""
    if isinstance(o, dict):
        return {k: _scrub_obj(v, secrets, patterns) for k, v in o.items() if str(k).lower() != "authorization"}
    if isinstance(o, list):
        return [_scrub_obj(x, secrets, patterns) for x in o]
    if isinstance(o, str):
        if patterns:
            return scrub(o, secrets)
        for v in secrets:
            o = o.replace(v, "[hidden]") if v else o
        return o
    return o


def _dig(data, path: str):
    cur = data
    for part in path.split("."):
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
        if cur is None:
            return None
    return cur


def _error_text(body) -> str:
    if isinstance(body, dict):
        errs = body.get("errors")
        if isinstance(errs, list) and errs:
            e = errs[0] if isinstance(errs[0], dict) else {"detail": str(errs[0])}
            return str(e.get("detail") or e.get("title") or e.get("code") or "error")
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("error_user_msg") or err.get("message") or err.get("type") or "error")
        if err:
            return str(err)
        if body.get("message"):
            return str(body["message"])
    return str(body)[:200] if body else "no details"


# ------------------------------------------------------------------ default transport

def _urllib_transport(method: str, url: str, headers: dict, json_body: dict | None) -> tuple[int, dict]:
    import urllib.error
    import urllib.request
    data = json.dumps(json_body).encode("utf-8") if json_body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            status, txt = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        status, txt = e.code, (e.read() or b"").decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise PlatformError(f"could not reach {url.split('?')[0]}: {getattr(e, 'reason', e)}") from None
    try:
        return status, (json.loads(txt) if txt.strip() else {})
    except ValueError:
        return status, {"text": txt[:200]}


def _headers(platform: str, env: dict) -> dict:
    if platform == "klaviyo":
        return {"Authorization": f"Klaviyo-API-Key {env.get('KLAVIYO_PRIVATE_API_KEY', '')}",
                "revision": KLAVIYO_REVISION, "accept": "application/vnd.api+json",
                "content-type": "application/vnd.api+json"}
    if platform == "whatsapp":
        return {"Authorization": f"Bearer {env.get('WHATSAPP_TOKEN', '')}", "Content-Type": "application/json"}
    if platform == "onesignal":
        return {"Authorization": f"Key {env.get('ONESIGNAL_API_KEY', '')}",
                "Content-Type": "application/json; charset=utf-8", "accept": "application/json"}
    raise ValueError(f"platform must be one of {', '.join(PLATFORMS)}")


def _request(transport, method, url, headers, body, *, secrets, sleep, retries=MAX_RETRIES) -> tuple[int, dict]:
    """One call with backoff on 429 and 5xx. Raises PlatformError (scrubbed) if the transport itself fails."""
    status, data = 0, {}
    for attempt in range(retries + 1):
        try:
            status, data = transport(method, url, headers, body)
        except PlatformError as e:
            raise PlatformError(scrub(str(e), secrets)) from None
        except Exception as e:
            raise PlatformError(scrub(f"{type(e).__name__}: {e}", secrets)) from None
        if (status == 429 or status in (500, 502, 503, 504)) and attempt < retries:
            wait = 2 ** attempt
            retry_after = (data or {}).get("retry_after") if isinstance(data, dict) else None
            if isinstance(retry_after, (int, float)) and retry_after > 0:
                wait = retry_after
            log.info("%s %s: HTTP %s, waiting %ss", method, scrub(url.split("?")[0], secrets), status, min(wait, 60))
            sleep(min(wait, 60))
            continue
        break
    return status, (data if isinstance(data, dict) else {"data": data})


# ------------------------------------------------------------------ status

def platform_status(root: Path) -> dict:
    """Per platform: which keys exist (booleans only), the saved settings and the last pull time. Never key values."""
    root = Path(root)
    settings = load_settings(root)
    flags = env_util.key_status(root, ALL_KEYS)
    out = {"platform_writes": writes_enabled(root, settings)}
    for p in PLATFORMS:
        snap = _read_json(root / PLATFORM_DIR / f"{p}_snapshot.json", {})
        has = {k: bool(flags.get(k)) for k in KEYS[p]}
        out[p] = {"has_key": has, "ready": all(has.values()), "settings": _safe_settings(settings.get(p) or {}),
                  "last_pull": (snap or {}).get("pulled_at"), "last_pull_source": (snap or {}).get("source")}
    out["klaviyo"]["revision"] = KLAVIYO_REVISION
    out["klaviyo"]["flow_api"] = bool(settings["klaviyo"].get("flow_api", KLAVIYO_FLOW_API))
    out["whatsapp"]["graph_version"] = settings["whatsapp"].get("graph_version") or WHATSAPP_GRAPH_VERSION
    return out


# ------------------------------------------------------------------ payloads (pure)

def _call(key: str, method: str, base: str, path: str, body: dict | None, save: dict | None = None,
          note: str = "") -> dict:
    return {"key": key, "method": method, "url": base + path, "path": path, "json": body,
            "save": save or {}, "note": note}


def _ref(name: str) -> str:
    return f"$ref:{name}"


def _klaviyo_template_call(email: dict, key: str, save_as: str, name: str | None = None) -> dict:
    body = {"data": {"type": "template", "attributes": {
        "name": (name or email.get("name") or email.get("subject") or "Email")[:255],
        "editor_type": "CODE", "html": email.get("html") or "", "text": email.get("text_version") or None}}}
    return _call(key, "POST", KLAVIYO_BASE, "/api/templates", body, {save_as: ["data.id"]},
                 "Saves the email as a code template. Nothing is sent.")


def _email_problems(email: dict, label: str = "This email") -> str | None:
    if not (email.get("html") or "").strip():
        return f"{label} has no HTML yet. Build it in the Email studio first."
    if not (email.get("subject") or "").strip():
        return f"{label} has no subject line."
    return None


def _klaviyo_email(email: dict, ks: dict, brand_kit: dict, warnings: list) -> tuple[list, str | None]:
    reason = _email_problems(email)
    if reason:
        return [], reason
    tpl = _klaviyo_template_call(email, "template", "template_id")
    if (email.get("purpose") or "campaign") == "flow":
        warnings.append("This email is a flow step, so only its template was added. Push the whole flow to place it "
                        "in a draft flow.")
        return [tpl], None
    included = list(email.get("audience_ids") or ks.get("default_list_ids") or [])
    if not included:
        return [], "No default list set for draft campaigns. Add a Klaviyo list id in the Retention settings."
    from_email = ks.get("from_email") or ""
    from_label = ks.get("from_label") or (brand_kit or {}).get("name") or ""
    if not from_email:
        warnings.append("No from email is set, so Klaviyo will use the account's default sender. Check it there.")
    content = {"subject": email.get("subject") or "", "preview_text": email.get("preview_text") or "",
               "from_email": from_email or None, "from_label": from_label or None}
    if ks.get("reply_to_email"):
        content["reply_to_email"] = ks["reply_to_email"]
    content = {k: v for k, v in content.items() if v is not None}
    audiences = {"included": included}
    if ks.get("excluded_list_ids"):
        audiences["excluded"] = list(ks["excluded_list_ids"])
    camp = {"data": {"type": "campaign", "attributes": {
        "name": (email.get("name") or email.get("subject") or "Draft campaign")[:255],
        "audiences": audiences,
        "campaign-messages": {"data": [{"type": "campaign-message", "attributes": {"definition": {
            "channel": "email", "label": (email.get("name") or "Email")[:255], "content": content}}}]}}}}
    warnings.append("No send time is set. The campaign stays a draft in Klaviyo until you schedule it there.")
    assign = {"data": {"type": "campaign-message", "id": _ref("campaign_message_id"),
                       "relationships": {"template": {"data": {"type": "template", "id": _ref("template_id")}}}}}
    return [tpl,
            _call("campaign", "POST", KLAVIYO_BASE, "/api/campaigns", camp,
                  {"campaign_id": ["data.id"],
                   "campaign_message_id": ["data.relationships.campaign-messages.data.0.id", "included.0.id"]},
                  "Creates a draft campaign. No send job is created."),
            _call("assign_template", "POST", KLAVIYO_BASE, "/api/campaign-message-assign-template", assign, {},
                  "Puts the template into the draft campaign's message.")], None


def _klaviyo_sms(msg: dict, ks: dict, warnings: list) -> tuple[list, str | None]:
    text = ((msg.get("sms") or {}).get("text") or "").strip()
    if not text:
        return [], "This SMS has no text yet."
    if (msg.get("purpose") or "campaign") == "flow":
        return [], "This SMS is a flow step. Push the whole flow instead."
    if str(msg.get("jurisdiction") or "").upper() == "IN":
        warnings.append("India needs DLT registered templates. Use the DLT export for your SMS provider too.")
    included = list(msg.get("audience_ids") or ks.get("sms_list_ids") or ks.get("default_list_ids") or [])
    if not included:
        return [], "No default list set for draft campaigns. Add a Klaviyo list id in the Retention settings."
    audiences = {"included": included}
    if ks.get("excluded_list_ids"):
        audiences["excluded"] = list(ks["excluded_list_ids"])
    camp = {"data": {"type": "campaign", "attributes": {
        "name": (msg.get("name") or f"SMS {msg.get('id') or ''}".strip())[:255],
        "audiences": audiences,
        "campaign-messages": {"data": [{"type": "campaign-message", "attributes": {"definition": {
            "channel": "sms", "label": (msg.get("name") or "SMS")[:255],
            "content": {"body": text},
            "render_options": dict(ks.get("sms_render_options") or SETTINGS_DEFAULTS["klaviyo"]["sms_render_options"]),
        }}}]}}}}
    warnings.append("No send time is set. The SMS campaign stays a draft in Klaviyo until you schedule it there.")
    return [_call("campaign", "POST", KLAVIYO_BASE, "/api/campaigns", camp,
                  {"campaign_id": ["data.id"],
                   "campaign_message_id": ["data.relationships.campaign-messages.data.0.id", "included.0.id"]},
                  "Creates a draft SMS campaign. No send job is created.")], None


def _delay_action(tid: str, hours: float, nxt: str | None) -> dict:
    hours = max(0.0, float(hours))
    if hours >= 24 and hours % 24 == 0:
        unit, value = "days", int(hours // 24)
    elif float(hours).is_integer():
        unit, value = "hours", int(hours)
    else:
        unit, value = "minutes", int(round(hours * 60))
    return {"temporary_id": tid, "type": "time-delay", "links": {"next": nxt},
            "data": {"unit": unit, "value": value, "secondary_value": 0, "timezone": "profile"}}


def _flow_trigger(flow: dict, ks: dict) -> tuple[dict | None, str]:
    trig = flow.get("trigger") or {}
    ttype = str(trig.get("type") or "").lower()
    if ttype == "list":
        lid = trig.get("list_id") or ks.get("welcome_list_id") or (ks.get("default_list_ids") or [None])[0]
        return ({"type": "list", "id": lid} if lid else None), "list"
    metric = trig.get("metric") or ""
    mid = trig.get("metric_id") or (ks.get("metric_ids") or {}).get(metric)
    return ({"type": "metric", "id": mid, "trigger_filter": None} if mid else None), f"metric '{metric}'"


def _klaviyo_flow(flow: dict, ks: dict, brand_kit: dict, warnings: list) -> tuple[list, str | None, dict | None]:
    steps = sorted(flow.get("steps") or [], key=lambda s: (s.get("index") is None, s.get("index") or 0))
    if not steps:
        return [], "This flow has no steps yet.", None
    calls, spec_steps = [], []
    from_email = ks.get("from_email") or ""
    from_label = ks.get("from_label") or (brand_kit or {}).get("name") or ""
    for i, st in enumerate(steps, 1):
        n = st.get("index") or i
        msg = st.get("message")
        if not isinstance(msg, dict):
            return [], f"Step {n} has no message yet. Generate the flow's messages first.", None
        ch = st.get("channel") or msg.get("kind")
        if ch == "email":
            reason = _email_problems(msg, f"Step {n}'s email")
            if reason:
                return [], reason, None
            calls.append(_klaviyo_template_call(msg, f"template_step_{n}", f"template_id_step_{n}",
                                                name=f"{flow.get('name') or flow.get('flow_key')}: step {n}"))
        elif ch == "sms":
            if not ((msg.get("sms") or {}).get("text") or "").strip():
                return [], f"Step {n}'s SMS has no text yet.", None
    trigger, trig_label = _flow_trigger(flow, ks)
    use_api = bool(ks.get("flow_api", KLAVIYO_FLOW_API))
    # Walk the steps into Klaviyo actions: an optional time delay before each send, linked in order.
    actions, cum, pending_next = [], 0.0, []
    for i, st in enumerate(steps, 1):
        n = st.get("index") or i
        msg, ch = st["message"], st.get("channel") or st["message"].get("kind")
        delay = float(st.get("delay_hours") or 0)
        if (st.get("delay_from") or "previous") == "trigger":
            delay = max(0.0, delay - cum)
        cum += delay
        spec = {"step": n, "channel": ch, "wait_hours_after_previous": delay, "goal": st.get("goal"),
                "condition": st.get("condition")}
        if st.get("condition"):
            warnings.append(f"Step {n} has a condition ({st['condition']}). Add it as a split in Klaviyo by hand.")
        if ch not in ("email", "sms"):
            warnings.append(f"Step {n} is a {ch} message. Klaviyo flows here carry email and SMS only, so push it "
                            f"to {'WhatsApp' if ch == 'whatsapp' else 'OneSignal'} separately.")
            spec["skipped_in_klaviyo"] = True
            spec_steps.append(spec)
            continue
        ids = []
        if delay > 0:
            ids.append(_delay_action(f"delay_{n}", delay, None))
        if ch == "email":
            spec.update({"template_ref": f"template_id_step_{n}", "subject": msg.get("subject"),
                         "preview_text": msg.get("preview_text")})
            message = {"name": f"Step {n}: {msg.get('name') or msg.get('subject') or 'Email'}"[:255],
                       "subject_line": msg.get("subject") or "", "preview_text": msg.get("preview_text") or "",
                       "from_email": from_email or None, "from_label": from_label or None,
                       "template_id": _ref(f"template_id_step_{n}"), "smart_sending_enabled": True}
            ids.append({"temporary_id": f"email_{n}", "type": "send-email", "links": {"next": None},
                        "data": {"message": {k: v for k, v in message.items() if v is not None}, "status": "draft"}})
        else:
            spec["text"] = (msg.get("sms") or {}).get("text")
            ids.append({"temporary_id": f"sms_{n}", "type": "send-sms", "links": {"next": None},
                        "data": {"message": {"name": f"Step {n}: SMS", "body": (msg.get("sms") or {}).get("text"),
                                             "smart_sending_enabled": True}, "status": "draft"}})
        for j in range(len(ids) - 1):
            ids[j]["links"]["next"] = ids[j + 1]["temporary_id"]
        for prev in pending_next:
            prev["links"]["next"] = ids[0]["temporary_id"]
        pending_next = [ids[-1]]
        actions.extend(ids)
        spec_steps.append(spec)
    if not from_email and any(a["type"] == "send-email" for a in actions):
        warnings.append("No from email is set, so Klaviyo will use the account's default sender. Check it there.")
    if flow.get("filters") or flow.get("exit_conditions"):
        warnings.append("Add these flow filters in Klaviyo by hand: "
                        + "; ".join([*map(str, flow.get("filters") or []), *map(str, flow.get("exit_conditions") or [])]))
    spec = {"flow_key": flow.get("flow_key"), "name": flow.get("name"), "trigger": flow.get("trigger"),
            "filters": flow.get("filters") or [], "exit_conditions": flow.get("exit_conditions") or [],
            "steps": spec_steps, "note": "Build this flow in Klaviyo. Each email step uses the template named in "
                                         "template_ref. Keep every message in draft until you have checked it."}
    if not actions:
        warnings.append("No step in this flow is email or SMS, so nothing goes to Klaviyo.")
        return calls, None, spec
    if not use_api:
        warnings.append("The Klaviyo API version this desk uses cannot create flows, so only the emails were added "
                        "as templates. Build the flow in Klaviyo with the flow spec file.")
        return calls, None, spec
    if not trigger:
        warnings.append(f"Klaviyo needs the id of the {trig_label} trigger, and it is not known yet. Pull Klaviyo "
                        "first or set it in the Retention settings. Only the emails were added as templates; build "
                        "the flow in Klaviyo with the flow spec file.")
        return calls, None, spec
    body = {"data": {"type": "flow", "attributes": {
        "name": (flow.get("name") or flow.get("flow_key") or "Draft flow")[:255],
        "definition": {"triggers": [trigger], "profile_filter": None,
                       "entry_action_id": actions[0]["temporary_id"], "actions": actions}}}}
    warnings.append("Klaviyo creates the flow and every message in draft. Nothing goes live until you turn it on "
                    "in Klaviyo.")
    calls.append(_call("flow", "POST", KLAVIYO_BASE, "/api/flows", body, {"flow_id": ["data.id"]},
                       "Creates the flow in draft with every message in draft."))
    return calls, None, None


_WA_VAR = re.compile(r"\{\{\s*(\d+)\s*\}\}")


def _wa_examples(examples, part: str) -> list:
    """Examples may be a list (body variables in order), a {"1": "...", "2": "..."} map, or
    {"header": [...], "body": [...] or {...}, "buttons": {...}}."""
    if isinstance(examples, dict) and part in examples:
        examples = examples[part]
    elif isinstance(examples, dict) and any(k in examples for k in ("header", "body", "buttons")):
        examples = []
    elif part != "body":
        examples = []
    if isinstance(examples, dict):
        return [examples.get(str(i)) or examples.get(i) for i in range(1, len(examples) + 1)]
    return list(examples or [])


def _wa_vars_ok(text: str, examples: list, where: str) -> str | None:
    nums = [int(x) for x in _WA_VAR.findall(text or "")]
    if not nums:
        return None
    if sorted(set(nums)) != list(range(1, max(nums) + 1)):
        return f"WhatsApp {where} variables must be numbered {{{{1}}}}, {{{{2}}}} and so on, in order."
    stripped = (text or "").strip()
    if where == "body" and (_WA_VAR.match(stripped) or re.search(r"\{\{\s*\d+\s*\}\}[.!?]?$", stripped)):
        return "WhatsApp does not allow a variable at the very start or end of the body. Add words around it."
    for i in range(1, max(nums) + 1):
        if len(examples) < i or not str(examples[i - 1] or "").strip():
            return f"WhatsApp needs an example for {{{{{i}}}}} in the {where}."
    return None


def _whatsapp(msg: dict, ws: dict, warnings: list) -> tuple[list, str | None]:
    wa = msg.get("whatsapp") or {}
    name = str(wa.get("name") or "").strip()
    if not re.fullmatch(r"[a-z0-9_]{1,512}", name or "-"):
        return [], "WhatsApp template names must be lowercase letters, numbers and underscores."
    category = str(wa.get("category") or "").upper()
    if category not in WA_CATEGORIES:
        return [], "WhatsApp template category must be marketing, utility or authentication."
    body = str(wa.get("body") or "").strip()
    if not body:
        return [], "This WhatsApp template has no body text."
    if len(body) > 1024:
        return [], "WhatsApp template body is over 1024 characters."
    examples = wa.get("examples") or {}
    reason = _wa_vars_ok(body, _wa_examples(examples, "body"), "body")
    if reason:
        return [], reason
    components = []
    header = wa.get("header")
    if isinstance(header, dict):
        htxt, hfmt = str(header.get("text") or ""), str(header.get("format") or "TEXT").upper()
    else:
        htxt, hfmt = str(header or ""), "TEXT"
    if hfmt != "TEXT" and (header or {}).get("format"):
        warnings.append("Media headers need an upload handle from Meta. Add the header image in WhatsApp Manager.")
    elif htxt.strip():
        if len(htxt) > 60:
            return [], "WhatsApp header is over 60 characters."
        hex_ = _wa_examples(examples, "header")
        if len(_WA_VAR.findall(htxt)) > 1:
            return [], "A WhatsApp header can hold one variable at most."
        reason = _wa_vars_ok(htxt, hex_, "header")
        if reason:
            return [], reason
        comp = {"type": "HEADER", "format": "TEXT", "text": htxt}
        if _WA_VAR.search(htxt):
            comp["example"] = {"header_text": [str(hex_[0])]}
        components.append(comp)
    bcomp = {"type": "BODY", "text": body}
    nb = len(set(_WA_VAR.findall(body)))
    if nb:
        bcomp["example"] = {"body_text": [[str(x) for x in _wa_examples(examples, "body")[:nb]]]}
    components.append(bcomp)
    footer = str(wa.get("footer") or "").strip()
    if footer:
        if len(footer) > 60:
            return [], "WhatsApp footer is over 60 characters."
        if _WA_VAR.search(footer):
            return [], "A WhatsApp footer cannot hold a variable."
        components.append({"type": "FOOTER", "text": footer})
    buttons = []
    for b in wa.get("buttons") or []:
        if not isinstance(b, dict):
            b = {"type": "QUICK_REPLY", "text": str(b)}
        btype = WA_BUTTON_TYPES.get(str(b.get("type") or "quick_reply").lower(), str(b.get("type") or "").upper())
        text = str(b.get("text") or "").strip()
        if not text or len(text) > 25:
            return [], "Each WhatsApp button needs a label of 1 to 25 characters."
        out = {"type": btype, "text": text}
        if btype == "URL":
            url = str(b.get("url") or "")
            if not url.startswith("https://"):
                return [], "WhatsApp URL buttons need an https link."
            out["url"] = url
            if _WA_VAR.search(url):
                ex = b.get("example")
                if not ex and isinstance(examples, dict):
                    ex = (examples.get("buttons") or {}).get(text)
                if not ex:
                    return [], f"WhatsApp needs an example for the variable in the '{text}' button link."
                out["example"] = ex if isinstance(ex, list) else [str(ex)]
        elif btype == "PHONE_NUMBER":
            if not b.get("phone_number"):
                return [], f"The '{text}' call button has no phone number."
            out["phone_number"] = str(b["phone_number"])
        elif btype == "COPY_CODE":
            out = {"type": "COPY_CODE", "example": str(b.get("example") or "")[:20]}
        buttons.append(out)
    if buttons:
        kinds = [b["type"] for b in buttons]
        if len(buttons) > 10 or kinds.count("URL") > 2 or kinds.count("PHONE_NUMBER") > 1 or kinds.count("COPY_CODE") > 1:
            return [], "Too many WhatsApp buttons: at most 10 in all, 2 links, 1 call and 1 copy code."
        qr = [i for i, k in enumerate(kinds) if k == "QUICK_REPLY"]
        if qr and qr != list(range(qr[0], qr[-1] + 1)):
            return [], "WhatsApp quick reply buttons must sit together, not split by other buttons."
        components.append({"type": "BUTTONS", "buttons": buttons})
    lang = wa.get("language") or ws.get("default_language") or "en"
    ver = ws.get("graph_version") or WHATSAPP_GRAPH_VERSION
    payload = {"name": name, "language": lang, "category": category, "parameter_format": "positional",
               "components": components}
    warnings.append("Meta reviews the template before it can be used. Nothing is sent to customers.")
    return [_call("whatsapp_template", "POST", WHATSAPP_BASE, f"/{ver}/{{WABA_ID}}/message_templates", payload,
                  {"whatsapp_template_id": ["id"], "whatsapp_status": ["status"]},
                  "Submits the template for Meta's review.")], None


def _onesignal(msg: dict, os_: dict, brand_kit: dict, warnings: list) -> tuple[list, str | None]:
    p = msg.get("push") or {}
    body = str(p.get("body") or "").strip()
    if not body:
        return [], "This push has no body text."
    title = str(p.get("title") or "").strip()
    url = str(p.get("url") or (brand_kit or {}).get("store_url") or "").strip()
    if url and not url.startswith("https://"):
        return [], "Push links must start with https://."
    if len(title) > 50:
        warnings.append("The push title is over 50 characters and may be cut off on phones.")
    if len(body) > 150:
        warnings.append("The push body is over 150 characters and may be cut off on phones.")
    if p.get("image"):
        warnings.append("Add the image to the template in OneSignal; the template call carries text and the link.")
    lang = os_.get("language") or "en"
    contents = {"en": body} if lang == "en" else {"en": body, lang: body}
    payload = {"app_id": "{ONESIGNAL_APP_ID}", "name": (msg.get("name") or title or f"Push {msg.get('id') or ''}")[:128],
               "contents": contents}
    if title:
        payload["headings"] = {"en": title} if lang == "en" else {"en": title, lang: title}
    if url:
        payload["url"] = url
    warnings.append("This creates a template only. No notification is sent.")
    return [_call("onesignal_template", "POST", ONESIGNAL_BASE, "/templates", payload,
                  {"onesignal_template_id": ["id"]}, "Creates a push template. No notification is sent.")], None


def build_payloads(platform: str, obj: dict, brand_kit: dict | None = None, *, settings: dict | None = None) -> dict:
    """PURE. The exact ordered calls a push would make, with no keys in them.

    Returns {platform, kind, calls:[{key, method, url, path, json, save, note}], warnings, blocked, flow_spec,
    payload_hash}. `$ref:<name>` in a path or body is an id taken from an earlier call's answer (the `save` map
    names where it is). {WABA_ID} and {ONESIGNAL_APP_ID} are filled in from .env at push time only.
    `settings` is the brand's retention settings (load_settings); defaults apply when it is None.
    """
    s = _merge(SETTINGS_DEFAULTS, settings or {})
    obj = obj or {}
    kind = obj.get("kind") or ""
    warnings: list[str] = []
    calls, blocked, spec = [], None, None
    if platform not in PLATFORMS:
        blocked = f"Unknown platform '{platform}'."
    elif platform == "klaviyo":
        ks = s["klaviyo"]
        if kind == "email":
            calls, blocked = _klaviyo_email(obj, ks, brand_kit or {}, warnings)
        elif kind == "sms":
            calls, blocked = _klaviyo_sms(obj, ks, warnings)
        elif kind == "flow":
            calls, blocked, spec = _klaviyo_flow(obj, ks, brand_kit or {}, warnings)
        else:
            blocked = f"Klaviyo takes emails, SMS and flows here, not {kind or 'this item'}."
    elif platform == "whatsapp":
        if kind != "whatsapp":
            blocked = "Only WhatsApp templates go to WhatsApp."
        else:
            calls, blocked = _whatsapp(obj, s["whatsapp"], warnings)
    else:
        if kind != "push":
            blocked = "Only push notifications go to OneSignal."
        else:
            calls, blocked = _onesignal(obj, s["onesignal"], brand_kit or {}, warnings)
    if blocked:
        calls = []
    digest = hashlib.sha256(json.dumps([{k: c[k] for k in ("method", "path", "json")} for c in calls],
                                       sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return {"platform": platform, "kind": kind, "object_id": obj.get("id"), "calls": calls, "warnings": warnings,
            "blocked": blocked, "flow_spec": spec, "payload_hash": digest}


# ------------------------------------------------------------------ flow steps from disk

def resolve_flow(root: Path, flow: dict) -> dict:
    """A copy of `flow` with each step's `message` filled from emails/<id>.json or messages/<id>.json."""
    out = copy.deepcopy(flow)
    base = Path(root) / RETENTION_DIR
    for st in out.get("steps") or []:
        if isinstance(st.get("message"), dict):
            continue
        ref = st.get("message_ref") or {}
        rid = str(ref.get("id") or "")
        if not rid or not re.fullmatch(r"[A-Za-z0-9_.-]+", rid):
            continue
        folder = "emails" if (ref.get("kind") or st.get("channel")) == "email" else "messages"
        msg = _read_json(base / folder / f"{rid}.json", None)
        if isinstance(msg, dict):
            st["message"] = msg
    return out


def preview(root: Path, platform: str, obj: dict, brand_kit: dict | None = None) -> dict:
    """build_payloads with this brand's settings, metric ids from the last pull and flow steps read from disk.
    Adds which keys are missing and whether platform writes are off (as `blocked`)."""
    root = Path(root)
    settings = _settings_with_metrics(root)
    if (obj or {}).get("kind") == "flow":
        obj = resolve_flow(root, obj)
    res = build_payloads(platform, obj, brand_kit, settings=settings)
    flags = env_util.key_status(root, KEYS.get(platform, ()))
    res["missing_keys"] = [k for k, v in flags.items() if not v]
    if not res["blocked"] and not writes_enabled(root, settings):
        res["blocked"] = "Platform writes are off for this brand (retention.platform_writes)."
    if not res["blocked"] and res["missing_keys"]:
        res["blocked"] = f"{', '.join(res['missing_keys'])} is not in this brand's .env."
    return res


def export_push_plan(root: Path, platform: str, obj: dict, brand_kit: dict | None = None) -> tuple[bytes, str, str]:
    """The push plan as a JSON file, for the Klaviyo connector route when there is no key in .env
    (runtime/klaviyo_via_mcp.md). Same calls as push would make. `blocked` here never mentions missing keys."""
    root = Path(root)
    settings = _settings_with_metrics(root)
    if (obj or {}).get("kind") == "flow":
        obj = resolve_flow(root, obj)
    res = build_payloads(platform, obj, brand_kit, settings=settings)
    if not res["blocked"] and not writes_enabled(root, settings):
        res["blocked"] = "Platform writes are off for this brand (retention.platform_writes)."
    res["route"] = "connector"
    res["rules"] = ("Drafts only. Show the owner every call and wait for a clear yes. Never send, schedule or turn "
                    "anything live.")
    fid = re.sub(r"[^A-Za-z0-9_.-]", "_", str((obj or {}).get("id") or (obj or {}).get("flow_key") or "item"))
    return (json.dumps(res, indent=2, ensure_ascii=False).encode("utf-8"), "application/json",
            f"{platform}_push_plan_{fid}.json")


def _settings_with_metrics(root: Path) -> dict:
    settings = load_settings(root)
    snap = _read_json(Path(root) / PLATFORM_DIR / "klaviyo_snapshot.json", {})
    by_name = ((snap or {}).get("metrics") or {}).get("by_name") or {}
    if by_name:
        settings["klaviyo"]["metric_ids"] = {**by_name, **(settings["klaviyo"].get("metric_ids") or {})}
    return settings


# ------------------------------------------------------------------ push

def _fill(o, saved: dict, secret_fill: dict):
    if isinstance(o, dict):
        return {k: _fill(v, saved, secret_fill) for k, v in o.items()}
    if isinstance(o, list):
        return [_fill(x, saved, secret_fill) for x in o]
    if isinstance(o, str):
        if o.startswith("$ref:"):
            name = o[5:]
            if name not in saved:
                raise KeyError(name)
            return saved[name]
        for ph, val in secret_fill.items():
            o = o.replace(ph, val)
    return o


def _links(platform: str, saved: dict) -> dict:
    links = {}
    if platform == "klaviyo":
        if saved.get("campaign_id"):
            links["campaign"] = f"{KLAVIYO_UI}/campaign/{quote(str(saved['campaign_id']))}/wizard"
        if saved.get("flow_id"):
            links["flow"] = f"{KLAVIYO_UI}/flow/{quote(str(saved['flow_id']))}/edit"
        for k, v in saved.items():
            if k.startswith("template_id"):
                links[k.replace("template_id", "template")] = f"{KLAVIYO_UI}/template/{quote(str(v))}/edit"
    elif platform == "whatsapp" and saved.get("whatsapp_template_id"):
        links["whatsapp_manager"] = WHATSAPP_MANAGER_URL
    elif platform == "onesignal" and saved.get("onesignal_template_id"):
        links["onesignal_dashboard"] = ONESIGNAL_DASHBOARD_URL
    return links


def push(root: Path, platform: str, obj: dict, *, brand_kit: dict | None = None, transport: Transport | None = None,
         sleep: Callable[[float], None] | None = None) -> dict:
    """Run the calls from build_payloads in order. Stops at the first error. Never sends or schedules to customers.

    Returns {ok, platform, kind, object_id, blocked, remote_ids, links, calls:[{key, method, path, status, ok,
    remote_id, error}], warnings, payload_hash, flow_spec_file, pushed_at}. No key, token or auth header is in it.
    The engine (push_to_platform) asks for confirm and writes push_log.jsonl.
    """
    root = Path(root)
    transport = transport or _urllib_transport
    sleep = sleep or time.sleep
    pre = preview(root, platform, obj, brand_kit)
    secrets = _secrets(root)
    result = {"ok": False, "platform": platform, "kind": pre["kind"], "object_id": pre.get("object_id"),
              "blocked": pre["blocked"], "remote_ids": {}, "links": {}, "calls": [], "warnings": pre["warnings"],
              "payload_hash": pre["payload_hash"], "flow_spec_file": None, "pushed_at": _now_iso()}
    if pre["blocked"]:
        return _scrub_obj(result, secrets)
    env = env_util.load_env(root)
    headers = _headers(platform, env)
    secret_fill = {"{WABA_ID}": env.get("WHATSAPP_BUSINESS_ACCOUNT_ID", ""),
                   "{ONESIGNAL_APP_ID}": env.get("ONESIGNAL_APP_ID", "")}
    saved: dict = {}
    for c in pre["calls"]:
        rec = {"key": c["key"], "method": c["method"], "path": c["path"], "status": None, "ok": False,
               "remote_id": None, "error": None}
        result["calls"].append(rec)
        try:
            url = _fill(c["url"], saved, secret_fill)
            body = _fill(c["json"], saved, secret_fill)
        except KeyError as e:
            rec["error"] = f"An earlier answer did not include {e.args[0]}, so this call was not made."
            break
        try:
            status, data = _request(transport, c["method"], url, headers, body, secrets=secrets, sleep=sleep, retries=2)
        except PlatformError as e:
            rec["error"] = scrub(str(e), secrets)
            break
        rec["status"] = status
        if status >= 400:
            rec["error"] = scrub(f"HTTP {status}: {_error_text(data)}", secrets)
            break
        rec["ok"] = True
        for name, paths in (c.get("save") or {}).items():
            for p in paths:
                v = _dig(data, p)
                if v is not None:
                    saved[name] = v
                    break
        first = next(iter(c.get("save") or {}), None)
        rec["remote_id"] = saved.get(first) if first else None
        log.info("%s %s %s -> %s", platform, c["method"], c["path"], status)
    result["ok"] = bool(result["calls"]) and all(r["ok"] for r in result["calls"]) and \
        len(result["calls"]) == len(pre["calls"])
    result["remote_ids"] = dict(saved)
    result["links"] = _links(platform, saved)
    if pre.get("flow_spec"):
        spec = copy.deepcopy(pre["flow_spec"])
        for st in spec.get("steps") or []:
            if st.get("template_ref") in saved:
                st["template_id"] = saved[st["template_ref"]]
        fid = re.sub(r"[^A-Za-z0-9_.-]", "_", str(obj.get("id") or obj.get("flow_key") or "flow"))
        path = root / PLATFORM_DIR / f"klaviyo_flow_spec_{fid}.json"
        _atomic_write_json(path, spec)
        result["flow_spec_file"] = str(path.relative_to(root)).replace("\\", "/")
    return _scrub_obj(result, secrets)


# ------------------------------------------------------------------ pull (read only)

def _num(v) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[,\s$€£₹]", "", str(v))
    pct = s.endswith("%")
    s = s.rstrip("%")
    try:
        x = float(s)
    except ValueError:
        return None
    return x / 100 if pct else x


def _rate(v) -> float | None:
    x = _num(v)
    if x is None:
        return None
    return x / 100 if x > 1 else x


def _aggregate(rows: list[dict], key: str, names: dict) -> list[dict]:
    """Roll message-level report rows up to one row per flow or campaign (rates weighted by recipients)."""
    agg: dict = {}
    for r in rows:
        k = r.get(key)
        a = agg.setdefault(k, {key: k, "name": names.get(k) or r.get("name"), "channels": set(), "recipients": 0.0,
                               "revenue": 0.0, "_w": {f: 0.0 for f in RATE_FIELDS}, "_wn": {f: 0.0 for f in RATE_FIELDS}})
        if r.get("channel"):
            a["channels"].add(r["channel"])
        rec = float(r.get("recipients") or 0)
        a["recipients"] += rec
        a["revenue"] += float(r.get("revenue") or 0)
        for f in RATE_FIELDS:
            if r.get(f) is not None:
                w = rec if rec > 0 else 1.0
                a["_w"][f] += float(r[f]) * w
                a["_wn"][f] += w
    out = []
    for a in agg.values():
        row = {key: a[key], "name": a["name"], "channels": sorted(a["channels"]), "recipients": round(a["recipients"]),
               "revenue": round(a["revenue"], 2)}
        for f in RATE_FIELDS:
            row[f] = round(a["_w"][f] / a["_wn"][f], 6) if a["_wn"][f] else None
        row["revenue_per_recipient"] = round(a["revenue"] / a["recipients"], 4) if a["recipients"] else None
        out.append(row)
    return sorted(out, key=lambda x: -x["revenue"])


def _totals(reports: dict) -> dict:
    out = {}
    windows = {w for part in reports.values() for w in part}
    for w in sorted(windows):
        flows = sum(r["revenue"] for r in reports.get("flows", {}).get(w, []))
        camps = sum(r["revenue"] for r in reports.get("campaigns", {}).get(w, []))
        def by_ch(rows, ch):
            return sum(r["revenue"] for r in rows if ch in (r.get("channels") or []) and len(r.get("channels") or []) == 1)
        allrows = reports.get("flows", {}).get(w, []) + reports.get("campaigns", {}).get(w, [])
        out[w] = {"flow_revenue": round(flows, 2), "campaign_revenue": round(camps, 2),
                  "attributed_revenue": round(flows + camps, 2),
                  "email_only_revenue": round(by_ch(allrows, "email"), 2),
                  "sms_only_revenue": round(by_ch(allrows, "sms"), 2)}
    return out


def _headline(totals: dict, source: str) -> dict:
    for w in ("last_30_days", "last_90_days", "csv_export"):
        if w in totals:
            return {"value": totals[w]["attributed_revenue"], "window": w, "source": source,
                    "note": "Revenue Klaviyo credits to its flows and campaigns (Placed Order as the conversion). "
                            "Compare it with the store's own revenue for the same dates."}
    return {"value": None, "window": None, "source": source, "note": "No report data yet."}


def _pager(transport, url, headers, *, secrets, sleep, method="GET", body=None) -> list[dict]:
    rows, pages = [], 0
    while url and pages < MAX_PAGES:
        status, data = _request(transport, method, url, headers, body, secrets=secrets, sleep=sleep)
        if status >= 400:
            raise PlatformError(scrub(f"Klaviyo said HTTP {status} for {url.split('?')[0]}: {_error_text(data)}", secrets))
        d = data.get("data")
        if isinstance(d, list):
            rows += d
        elif isinstance(d, dict):
            rows.append(d)
        url = (data.get("links") or {}).get("next")
        pages += 1
    return rows


def _mcp_list(resp) -> list:
    if isinstance(resp, list):
        return resp
    if isinstance(resp, dict):
        for k in ("data", "items", "flows", "campaigns", "lists", "segments", "metrics"):
            if isinstance(resp.get(k), list):
                return resp[k]
    return []


def pull_klaviyo_mcp(root: Path, *, now: datetime | None = None, invoker=None) -> dict:
    """Read-only Klaviyo snapshot through direct zero-LLM Klaviyo MCP (`https://mcp.klaviyo.com/mcp?read-only=true`)."""
    from core.connect import mcp_client

    root = Path(root)
    gaps: list[str] = []

    def _call(tool_name: str, args: dict | None = None) -> list:
        res = mcp_client.call_tool(root, "klaviyo", tool_name, args or {}, invoker=invoker)
        if not res.get("ok"):
            gaps.append(f"{tool_name}: {res.get('error') or 'failed'}")
            return []
        return _mcp_list(res.get("response"))

    flows = _call("klaviyo_get_flows")
    campaigns_email = _call("klaviyo_get_campaigns", {"channel": "email"})
    campaigns_sms = _call("klaviyo_get_campaigns", {"channel": "sms"})
    lists = [_norm_group(g) for g in _call("klaviyo_get_lists")]
    segments = [_norm_group(g) for g in _call("klaviyo_get_segments")]
    metrics = _call("klaviyo_get_metrics")
    snap = save_klaviyo_snapshot(
        root,
        flows=flows,
        campaigns={"email": campaigns_email, "sms": campaigns_sms},
        lists=lists,
        segments=segments,
        metrics=metrics,
        reports={"flows": {}, "campaigns": {}},
        source="direct_mcp",
        gaps=gaps,
        now=now,
    )
    snap["via"] = "direct_mcp"
    return snap


def pull_klaviyo(root: Path, *, transport: Transport | None = None, sleep: Callable[[float], None] | None = None,
                 now: datetime | None = None) -> dict:
    """Read-only Klaviyo snapshot: flows, campaigns, lists, segments, metrics (Placed Order id) and the flow and
    campaign values reports for the last 30 and 90 days. Uses direct zero-LLM Klaviyo MCP automatically when signed in
    without a private API key. Writes outputs/retention_desk/platform/klaviyo_snapshot.json atomically."""
    root = Path(root)
    key = env_util.get_key(root, "KLAVIYO_PRIVATE_API_KEY")
    if not key:
        from core.connect import mcp_client

        if transport is None and mcp_client.is_ready(root, "klaviyo"):
            return pull_klaviyo_mcp(root, now=now)
        raise PlatformError("KLAVIYO_PRIVATE_API_KEY is not in this brand's .env. Connect Klaviyo MCP in "
                            "Settings > Connections, add the key, or import a Klaviyo CSV export.")
    transport = transport or _urllib_transport
    sleep = sleep or time.sleep
    secrets = _secrets(root)
    headers = _headers("klaviyo", {"KLAVIYO_PRIVATE_API_KEY": key})
    del key
    B = KLAVIYO_BASE + "/api"
    gaps: list[str] = []

    def get_all(url):
        return _pager(transport, url, headers, secrets=secrets, sleep=sleep)

    flows = get_all(f"{B}/flows?fields[flow]=name,status,archived,trigger_type,created,updated&page[size]=50")
    campaigns: dict = {}
    for ch in ("email", "sms"):
        url = (f"{B}/campaigns?filter=equals(messages.channel,'{ch}')"
               "&fields[campaign]=name,status,archived,send_time,scheduled_at,created_at,updated_at&sort=-created_at")
        try:
            campaigns[ch] = get_all(url)
        except PlatformError as e:
            gaps.append(f"{ch} campaigns: {e}")
            campaigns[ch] = []

    def groups(kind):
        rows = [_norm_group(g) for g in get_all(f"{B}/{kind}s?fields[{kind}]=name,created,updated")]
        for i, item in enumerate(rows):
            if item["profile_count"] is None and i < MAX_COUNT_LOOKUPS and item["id"]:
                st, d = _request(transport, "GET",
                                 f"{B}/{kind}s/{quote(str(item['id']))}?additional-fields[{kind}]=profile_count",
                                 headers, None, secrets=secrets, sleep=sleep)
                if st < 400:
                    item["profile_count"] = ((d.get("data") or {}).get("attributes") or {}).get("profile_count")
        if len(rows) > MAX_COUNT_LOOKUPS:
            gaps.append(f"Profile counts read for the first {MAX_COUNT_LOOKUPS} {kind}s only, to stay inside "
                        "Klaviyo's rate limit.")
        return rows

    lists, segments = groups("list"), groups("segment")
    metrics = get_all(f"{B}/metrics?fields[metric]=name,integration")
    placed = _metric_ids(metrics).get("Placed Order")
    reports: dict = {"flows": {}, "campaigns": {}}
    if placed:
        for kind, rtype in (("flows", "flow-values-report"), ("campaigns", "campaign-values-report")):
            for w in REPORT_WINDOWS:
                body = {"data": {"type": rtype, "attributes": {"statistics": REPORT_STATS, "timeframe": {"key": w},
                                                               "conversion_metric_id": placed}}}
                try:
                    res = _pager(transport, f"{B}/{rtype}s", headers, secrets=secrets, sleep=sleep, method="POST",
                                 body=body)
                except PlatformError as e:
                    gaps.append(f"{kind} report {w}: {e}")
                    continue
                reports[kind][w] = [r for d in res for r in ((d.get("attributes") or {}).get("results") or [])]
    return save_klaviyo_snapshot(root, flows=flows, campaigns=campaigns, lists=lists, segments=segments,
                                 metrics=metrics, reports=reports, source="api", gaps=gaps, now=now)


def _attrs(r: dict) -> dict:
    """A JSON:API resource ({id, attributes}) or an already flat dict, as one flat dict."""
    r = r or {}
    return {**r, **(r.get("attributes") or {})} if isinstance(r.get("attributes"), dict) else dict(r)


def _norm_flow(r: dict) -> dict:
    a = _attrs(r)
    return {k: a.get(k) for k in ("id", "name", "status", "archived", "trigger_type", "created", "updated")}


def _norm_campaign(r: dict, channel: str | None = None) -> dict:
    a = _attrs(r)
    out = {"id": a.get("id"), "name": a.get("name"), "channel": channel or a.get("channel")}
    out.update({k: a.get(k) for k in ("status", "archived", "send_time", "scheduled_at", "created_at", "updated_at")})
    return out


def _norm_group(r: dict) -> dict:
    a = _attrs(r)
    return {k: a.get(k) for k in ("id", "name", "created", "updated", "profile_count")}


def _metric_ids(metrics: list) -> dict:
    by_name: dict = {}
    for m in metrics or []:
        a = _attrs(m)
        if a.get("name") and a["name"] not in by_name:
            by_name[a["name"]] = a.get("id")
    return by_name


def save_klaviyo_snapshot(root: Path, *, flows: list, campaigns, lists: list, segments: list, metrics: list,
                          reports: dict, source: str = "mcp", gaps: list | None = None,
                          now: datetime | None = None) -> dict:
    """Build and atomically write outputs/retention_desk/platform/klaviyo_snapshot.json from Klaviyo results.

    Used by pull_klaviyo (source "api") and by the Klaviyo connector route (source "mcp", see
    agents/d2c-meta-media-buyer/runtime/klaviyo_via_mcp.md), so both routes write the same file.
      flows, lists, segments, metrics: lists of Klaviyo resources ({id, attributes}) or flat dicts.
      campaigns: {"email": [...], "sms": [...]} or a list whose items carry `channel`.
      reports: {"flows": {"last_30_days": [results], "last_90_days": [...]}, "campaigns": {...}} where each result
               is a Klaviyo values-report result ({groupings: {flow_id or campaign_id, send_channel}, statistics}).
    Returns the same summary as pull_klaviyo."""
    root = Path(root)
    gaps = list(gaps or [])
    flows_n = [_norm_flow(f) for f in flows or []]
    if isinstance(campaigns, dict):
        camps_n = [_norm_campaign(c, ch) for ch, rows in campaigns.items() for c in rows or []]
    else:
        camps_n = [_norm_campaign(c) for c in campaigns or []]
    by_name = _metric_ids(metrics)
    placed = by_name.get("Placed Order")
    if not placed:
        gaps.append("No 'Placed Order' metric in Klaviyo, so revenue reports were skipped. Connect the store to "
                    "Klaviyo first.")
    names = {"flows": {f["id"]: f["name"] for f in flows_n}, "campaigns": {c["id"]: c["name"] for c in camps_n}}
    agg: dict = {"flows": {}, "campaigns": {}}
    for kind, idkey in (("flows", "flow_id"), ("campaigns", "campaign_id")):
        for w, results in ((reports or {}).get(kind) or {}).items():
            rows = []
            for r in results or []:
                g, s = r.get("groupings") or {}, r.get("statistics") or {}
                rows.append({idkey: g.get(idkey), "channel": g.get("send_channel"),
                             "recipients": _num(s.get("recipients")) or 0,
                             "revenue": _num(s.get("conversion_value")) or 0,
                             **{f: _num(s.get(f)) for f in RATE_FIELDS}})
            agg[kind][w] = _aggregate(rows, idkey, names[kind])
    totals = _totals(agg)
    snap = {"platform": "klaviyo", "source": source, "revision": KLAVIYO_REVISION, "pulled_at": _now_iso(now),
            "flows": flows_n, "campaigns": camps_n,
            "lists": [_norm_group(g) for g in lists or []], "segments": [_norm_group(g) for g in segments or []],
            "metrics": {"placed_order_id": placed, "count": len(metrics or []), "by_name": by_name},
            "reports": agg, "totals": totals, "email_attributed_revenue": _headline(totals, source), "gaps": gaps}
    snap = _scrub_obj(snap, _secrets(root), patterns=False)
    _atomic_write_json(root / PLATFORM_DIR / "klaviyo_snapshot.json", snap)
    return _summary(snap)


def _summary(snap: dict) -> dict:
    flows = snap.get("flows") or []
    return {"platform": "klaviyo", "source": snap.get("source"), "pulled_at": snap.get("pulled_at"),
            "flows": len(flows), "live_flows": sum(1 for f in flows if str(f.get("status") or "").lower() == "live"),
            "campaigns": len(snap.get("campaigns") or []), "lists": len(snap.get("lists") or []),
            "segments": len(snap.get("segments") or []),
            "placed_order_metric": bool((snap.get("metrics") or {}).get("placed_order_id")),
            "totals": snap.get("totals") or {}, "email_attributed_revenue": snap.get("email_attributed_revenue"),
            "gaps": snap.get("gaps") or [], "file": str(PLATFORM_DIR / "klaviyo_snapshot.json").replace("\\", "/")}


# ------------------------------------------------------------------ CSV import (no key)

_CSV_ALIASES = {
    "name": ("flow name", "campaign name", "flow", "campaign", "name", "message name"),
    "id": ("flow id", "campaign id", "id"),
    "status": ("status", "flow status", "campaign status"),
    "trigger_type": ("trigger", "trigger type", "flow trigger"),
    "channel": ("channel", "send channel", "message channel", "campaign channel", "campaign type"),
    "send_time": ("send time", "send date", "sent at", "scheduled time"),
    "recipients": ("recipients", "total recipients", "successful deliveries", "delivered"),
    "open_rate": ("open rate", "unique open rate", "opens rate"),
    "click_rate": ("click rate", "unique click rate", "clicks rate"),
    "conversion_rate": ("conversion rate", "placed order rate", "placed order conversion rate", "order rate"),
    "revenue": ("revenue", "placed order value", "placed order revenue", "conversion value", "total revenue"),
    "revenue_per_recipient": ("revenue per recipient", "rpr"),
    "unsubscribe_rate": ("unsubscribe rate", "unsub rate"),
    "spam_complaint_rate": ("spam complaint rate", "spam complaints rate", "spam rate"),
}


def _norm_head(h: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_()\-]", " ", str(h or "").strip().lower())).strip()


def import_klaviyo_csv(root: Path, kind: str, csv_text: str) -> dict:
    """Parse a Klaviyo flow or campaign CSV export into the snapshot (window `csv_export`). Keeps the rest of an
    existing snapshot. Use this when there is no private key."""
    kind = {"flow": "flows", "flows": "flows", "campaign": "campaigns", "campaigns": "campaigns"}.get(str(kind).lower())
    if not kind:
        raise ValueError("kind must be 'flows' or 'campaigns'")
    text = (csv_text or "").lstrip("﻿")
    reader = csv.DictReader(io.StringIO(text))
    heads = {_norm_head(h): h for h in (reader.fieldnames or [])}
    col = {}
    for field, names in _CSV_ALIASES.items():
        for n in names:
            if n in heads:
                col[field] = heads[n]
                break
    if "name" not in col:
        raise ValueError("This does not look like a Klaviyo flow or campaign export: no name column.")
    idkey = "flow_id" if kind == "flows" else "campaign_id"
    rows, items = [], {}
    for r in reader:
        get = lambda f: (r.get(col[f]) if f in col else None)
        name = (get("name") or "").strip()
        if not name:
            continue
        ident = (get("id") or "").strip() or name
        ch = (get("channel") or "").strip().lower() or "email"
        ch = "sms" if "sms" in ch or "text" in ch else ("push" if "push" in ch else "email")
        rec = _num(get("recipients")) or 0
        rev = _num(get("revenue")) or 0
        rows.append({idkey: ident, "name": name, "channel": ch, "recipients": rec, "revenue": rev,
                     **{f: _rate(get(f)) for f in RATE_FIELDS}})
        if kind == "flows":
            items.setdefault(ident, {"id": ident, "name": name, "status": (get("status") or "").strip().lower() or None,
                                     "trigger_type": (get("trigger_type") or "").strip() or None,
                                     "created": None, "updated": None})
        else:
            items.setdefault(ident, {"id": ident, "name": name, "channel": ch,
                                     "status": (get("status") or "").strip() or None,
                                     "send_time": (get("send_time") or "").strip() or None})
    agg = _aggregate(rows, idkey, {k: v["name"] for k, v in items.items()})
    path = Path(root) / PLATFORM_DIR / "klaviyo_snapshot.json"
    snap = _read_json(path, {}) or {}
    snap.setdefault("platform", "klaviyo")
    snap.setdefault("reports", {"flows": {}, "campaigns": {}})
    snap["reports"].setdefault(kind, {})
    snap["reports"][kind]["csv_export"] = agg
    snap["reports"].setdefault("flows" if kind == "campaigns" else "campaigns", {})
    if snap.get("source") != "api" or not snap.get(kind):
        snap[kind] = list(items.values())
    snap["source"] = snap.get("source") if snap.get("source") == "api" else "csv"
    snap["pulled_at"] = _now_iso()
    snap.setdefault("csv_imports", {})[kind] = {"rows": len(rows), "imported_at": snap["pulled_at"]}
    for k in ("flows", "campaigns", "lists", "segments"):
        snap.setdefault(k, [])
    snap.setdefault("metrics", {})
    snap.setdefault("gaps", [])
    snap["totals"] = _totals(snap["reports"])
    snap["email_attributed_revenue"] = _headline(snap["totals"], snap["source"])
    _atomic_write_json(path, snap)
    out = _summary(snap)
    out["imported"] = {"kind": kind, "rows": len(rows), "items": len(items)}
    return out


# ------------------------------------------------------------------ exports with no write path

_VAR_ANY = re.compile(r"\{\{\s*[^{}]+?\s*\}\}|\{#\s*var\s*#\}|\{\s*[A-Za-z_][A-Za-z0-9_]*\s*\}")


def _dlt_content(text: str) -> tuple[str, int]:
    out = _VAR_ANY.sub("{#var#}", text or "")
    return out, out.count("{#var#}")


def export_dlt_csv(messages: list[dict]) -> tuple[bytes, str, str]:
    """India DLT template registration rows for SMS messages: header (sender id), template type, content with
    {#var#} in place of every variable. Paste them into your DLT portal; this registers nothing."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["template_name", "header", "template_type", "content_type", "category", "template_content",
                "variable_count", "notes"])
    for m in messages or []:
        if (m or {}).get("kind") != "sms":
            continue
        sms = m.get("sms") or {}
        content, nvars = _dlt_content(sms.get("text") or "")
        purpose = str(sms.get("template_type") or m.get("dlt_template_type") or "").strip()
        if not purpose:
            purpose = "Transactional" if (m.get("purpose") in ("transactional", "otp")) else (
                "Service Implicit" if m.get("purpose") == "flow" and m.get("flow_key") in (
                    "abandoned_checkout", "abandoned_cart", "post_purchase_education", "review_request")
                else "Promotional")
        header = str(sms.get("dlt_header") or sms.get("header") or "").strip()
        notes = []
        if not header:
            notes.append("add your registered 6-character header")
        if len(content) > 2000:
            notes.append("over 2000 characters")
        name = re.sub(r"[^a-z0-9_]+", "_", str(m.get("name") or m.get("id") or "template").lower()).strip("_")
        w.writerow([name[:30], header, purpose, "Text", sms.get("dlt_category") or "", content, nvars,
                    "; ".join(notes)])
    return buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", "dlt_sms_templates.csv"


def export_whatsapp_bsp_json(messages: list[dict]) -> tuple[bytes, str, str]:
    """Generic JSON for WhatsApp BSPs such as Interakt or WATI: each template's plain fields plus Meta-shaped
    components, so it can be pasted or uploaded where those tools ask for a template."""
    items = []
    for m in messages or []:
        if (m or {}).get("kind") != "whatsapp":
            continue
        wa = m.get("whatsapp") or {}
        built = build_payloads("whatsapp", m)
        comps = built["calls"][0]["json"]["components"] if built["calls"] else None
        body = str(wa.get("body") or "")
        header = wa.get("header")
        items.append({"name": wa.get("name"), "category": str(wa.get("category") or "").upper(),
                      "language": wa.get("language") or "en",
                      "header": header if isinstance(header, (dict, type(None))) else {"format": "TEXT", "text": header},
                      "body": body, "footer": wa.get("footer"), "buttons": wa.get("buttons") or [],
                      "variables": sorted({int(x) for x in _WA_VAR.findall(body)}),
                      "examples": wa.get("examples") or {}, "components": comps,
                      "problem": built["blocked"]})
    doc = {"format": "whatsapp-templates", "version": 1, "templates": items,
           "note": "Templates only. Submit them for review in your WhatsApp provider; nothing here sends a message."}
    return (json.dumps(doc, indent=2, ensure_ascii=False).encode("utf-8"), "application/json",
            "whatsapp_templates.json")
