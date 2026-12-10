"""One-click setup (PRD 25): every connection the console can use, as short steps the person walks through one at a
time (Back / Next), then a check that it really works.

    GET  /api/desk/setup/list            every connection: name, group, connected or not, last check (names only)
    GET  /api/desk/setup/flow?id=        one connection's steps (one line each) and which of its fields are filled
    POST /api/desk/setup/save            (owner) {id, values: {FIELD: value}} -> saves, then checks; never echoes a value
    POST /api/desk/setup/verify          (owner) {id} -> checks again with what is saved

Where a value goes (field "store"):
    env            the brand's .env (control_plane_routes._write_env_updates, with its .bak and audit line)
    sa_file        a pasted Google service-account JSON key: written to clients/<brand>/secrets/<name>.json, and the
                   .env name points at that file (google_search reads a path)
    gsc_property   the Search Console property (seo_launch.set_google_settings)
    ga4_property   the GA4 property id (seo_launch.set_google_settings)

A check calls the service with the brand's own key where that is cheap and changes nothing (a read); where a check
would send something (Slack, Teams), it only checks the shape. Last results: outputs/console/setup_checks.json
(ok, short detail, time; no values). Steps are brand-generic.
"""

from __future__ import annotations

import json
import re
import secrets
import smtplib
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post

GRAPH = "https://graph.facebook.com/v24.0"


def _f(key, label, *, secret=True, placeholder="", store="env", optional=False, kind="text"):
    return {"key": key, "label": label, "secret": secret, "placeholder": placeholder, "store": store,
            "optional": optional, "kind": kind}


def _s(title, text="", *, link=None, field=None):
    out = {"title": title, "text": text}
    if link:
        out["link"] = {"label": link[0], "url": link[1]}
    if field:
        out["field"] = field
    return out


# Each flow: id, name, group, line (what it unlocks, a few words), keys that must be set, steps, auto (keys made for
# the person). Order inside a group is the order on Settings > Connections.
FLOWS: list[dict] = [
    {"id": "meta", "name": "Meta Ads", "group": "Ads", "line": "Read and change your Meta ads",
     "keys": ["META_ACCESS_TOKEN", "META_AD_ACCOUNT_ID"],
     "steps": [
         _s("Open System users", "In Meta Business settings, open Users, then System users.",
            link=("Open Business settings", "https://business.facebook.com/settings/system-users")),
         _s("Add a system user", "Click Add. Pick Admin. Name it anything."),
         _s("Give it your ad account", "Assign assets: your ad account, with full control."),
         _s("Make a token", "Generate new token. Tick ads_read and ads_management. Never expires."),
         _s("Paste the token", field=_f("META_ACCESS_TOKEN", "Access token", placeholder="EAA...")),
         _s("Paste the ad account ID", "Ads Manager shows it in the address bar after act=.",
            field=_f("META_AD_ACCOUNT_ID", "Ad account ID", secret=False, placeholder="act_1234567890")),
     ]},
    {"id": "capi", "name": "Conversions API", "group": "Ads", "line": "Send store orders to Meta",
     "keys": ["META_DATASET_ID", "META_CAPI_TOKEN"],
     "steps": [
         _s("Open Events Manager", "Pick your dataset (pixel), then Settings.",
            link=("Open Events Manager", "https://business.facebook.com/events_manager2")),
         _s("Copy the dataset ID", "It sits under the dataset name.",
            field=_f("META_DATASET_ID", "Dataset ID", secret=False, placeholder="1234567890")),
         _s("Make an access token", "Settings, Conversions API, Generate access token."),
         _s("Paste the token", field=_f("META_CAPI_TOKEN", "Conversions API token", placeholder="EAA...")),
         _s("Test code (optional)", "Events Manager, Test events. Leave empty to skip.",
            field=_f("META_TEST_EVENT_CODE", "Test event code", secret=False, placeholder="TEST1234", optional=True)),
     ]},
    {"id": "google_ads", "name": "Google Ads", "group": "Ads", "line": "Read Search and Shopping campaigns",
     "keys": ["GOOGLE_ADS_DEVELOPER_TOKEN", "GOOGLE_ADS_CUSTOMER_ID"],
     "steps": [
         _s("Open API Center", "In your Google Ads manager account: Tools, API Center.",
            link=("Open Google Ads", "https://ads.google.com/aw/apicenter")),
         _s("Paste the developer token", field=_f("GOOGLE_ADS_DEVELOPER_TOKEN", "Developer token")),
         _s("Paste the customer ID", "Top right of Google Ads, 10 digits.",
            field=_f("GOOGLE_ADS_CUSTOMER_ID", "Customer ID", secret=False, placeholder="123-456-7890")),
     ]},
    {"id": "shopify", "name": "Shopify", "group": "Store", "line": "Orders, stock and store drafts",
     "keys": ["SHOPIFY_STORE_DOMAIN", "SHOPIFY_ACCESS_TOKEN"],
     "steps": [
         _s("Paste your store address", field=_f("SHOPIFY_STORE_DOMAIN", "Store address", secret=False,
                                                 placeholder="your-store.myshopify.com")),
         _s("Open Develop apps", "Shopify admin: Settings, Apps, Develop apps, Create an app.",
            link=("Open Shopify admin", "https://admin.shopify.com/")),
         _s("Pick the access", "Admin API: read_orders, read_products, read_inventory, write_content."),
         _s("Install the app", "Click Install, then Reveal token once."),
         _s("Paste the token", field=_f("SHOPIFY_ACCESS_TOKEN", "Admin API token", placeholder="shpat_...")),
     ]},
    {"id": "metabase", "name": "Metabase", "group": "Store", "line": "Orders from your own database",
     "keys": ["METABASE_URL", "METABASE_API_KEY"],
     "steps": [
         _s("Paste the Metabase address", field=_f("METABASE_URL", "Metabase address", secret=False,
                                                   placeholder="https://metabase.yourstore.com")),
         _s("Make an API key", "Metabase: Admin settings, Authentication, API keys, Create."),
         _s("Paste the key", field=_f("METABASE_API_KEY", "API key", placeholder="mb_...")),
     ]},
    {"id": "shiprocket", "name": "Shiprocket", "group": "Store", "line": "Shipments and returns",
     "keys": ["SHIPROCKET_EMAIL", "SHIPROCKET_PASSWORD"],
     "steps": [
         _s("Make an API user", "Shiprocket: Settings, API, Configure, Create an API user.",
            link=("Open Shiprocket", "https://app.shiprocket.in/sellers/settings/additional-settings/api-users")),
         _s("Paste its email", field=_f("SHIPROCKET_EMAIL", "API user email", secret=False, placeholder="api@yourstore.com")),
         _s("Paste its password", field=_f("SHIPROCKET_PASSWORD", "API user password")),
     ]},
    {"id": "google", "name": "Search Console and GA4", "group": "Search", "line": "Google clicks and AI visits",
     "keys": ["GSC_SERVICE_ACCOUNT_JSON"],
     "steps": [
         _s("Open Google Cloud", "Make a project, or pick one.",
            link=("Open Google Cloud", "https://console.cloud.google.com/projectcreate")),
         _s("Turn on two APIs", "Search Console API and Google Analytics Data API.",
            link=("Open API library", "https://console.cloud.google.com/apis/library")),
         _s("Make a service account", "IAM, Service accounts, Create. No roles needed.",
            link=("Open service accounts", "https://console.cloud.google.com/iam-admin/serviceaccounts")),
         _s("Download a JSON key", "Keys, Add key, JSON. Open the file in Notepad."),
         _s("Paste the whole file", field=_f("GSC_SERVICE_ACCOUNT_JSON", "JSON key", store="sa_file", kind="json",
                                             placeholder='{"type": "service_account", ...}')),
         _s("Add it to Search Console", "Settings, Users, Add user: the account's email, Restricted.",
            link=("Open Search Console", "https://search.google.com/search-console/users")),
         _s("Paste your site", field=_f("gsc_property", "Search Console property", secret=False, store="gsc_property",
                                        placeholder="https://www.yourstore.com/ or sc-domain:yourstore.com")),
         _s("Add it to GA4", "Admin, Property access, Add: the same email, Viewer.",
            link=("Open GA4 admin", "https://analytics.google.com/analytics/web/#/admin")),
         _s("Paste the GA4 property ID", "Admin, Property details. Numbers only.",
            field=_f("ga4_property", "GA4 property ID", secret=False, store="ga4_property", placeholder="123456789",
                     optional=True)),
     ]},
    {"id": "klaviyo", "name": "Klaviyo", "group": "Messages", "line": "Email flows and lists",
     "keys": ["KLAVIYO_PRIVATE_API_KEY"],
     "steps": [
         _s("Open API keys", "Klaviyo: Settings, Account, API keys, Create private key.",
            link=("Open Klaviyo", "https://www.klaviyo.com/settings/account/api-keys")),
         _s("Pick full access", "Lists, Profiles, Flows and Templates: full access."),
         _s("Paste the key", field=_f("KLAVIYO_PRIVATE_API_KEY", "Private API key", placeholder="pk_...")),
     ]},
    {"id": "whatsapp", "name": "WhatsApp", "group": "Messages", "line": "Briefs, approvals and buyer messages",
     "keys": ["WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_OWNER_NUMBER"],
     "steps": [
         _s("Open your Meta app", "Meta for Developers: your app, WhatsApp, API setup.",
            link=("Open Meta for Developers", "https://developers.facebook.com/apps/")),
         _s("Paste the phone number ID", field=_f("WHATSAPP_PHONE_NUMBER_ID", "Phone number ID", secret=False,
                                                  placeholder="1234567890")),
         _s("Paste the business account ID", field=_f("WHATSAPP_BUSINESS_ACCOUNT_ID", "WhatsApp business account ID",
                                                      secret=False, placeholder="1234567890", optional=True)),
         _s("Make a permanent token", "Business settings, System users, Generate token: whatsapp_business_messaging."),
         _s("Paste the token", field=_f("WHATSAPP_TOKEN", "Access token", placeholder="EAA...")),
         _s("Your own number", "With country code, digits only.",
            field=_f("WHATSAPP_OWNER_NUMBER", "Your number", secret=False, placeholder="919800000000")),
     ], "auto": ["APPROVAL_LINK_SECRET"]},
    {"id": "email", "name": "Email", "group": "Messages", "line": "Morning brief and approvals by email",
     "keys": ["AGENT_EMAIL", "AGENT_EMAIL_APP_PASSWORD"],
     "steps": [
         _s("Make a mailbox", "A new Gmail just for the agent is fine.",
            link=("Make a Gmail", "https://accounts.google.com/signup")),
         _s("Paste its address", field=_f("AGENT_EMAIL", "Agent email", secret=False, placeholder="agent@gmail.com")),
         _s("Make an app password", "Google account: turn on 2-step sign-in, then App passwords.",
            link=("Open App passwords", "https://myaccount.google.com/apppasswords")),
         _s("Paste the app password", field=_f("AGENT_EMAIL_APP_PASSWORD", "App password", placeholder="abcd efgh ijkl mnop")),
     ], "auto": ["APPROVAL_LINK_SECRET"]},
    {"id": "slack", "name": "Slack", "group": "Messages", "line": "Alerts in a Slack channel",
     "keys": ["SLACK_WEBHOOK_URL"],
     "steps": [
         _s("Make a Slack app", "From scratch, in your workspace.", link=("Open Slack apps", "https://api.slack.com/apps")),
         _s("Turn on Incoming Webhooks", "Add new webhook, pick the channel."),
         _s("Paste the webhook", field=_f("SLACK_WEBHOOK_URL", "Webhook URL", placeholder="https://hooks.slack.com/services/...")),
     ]},
    {"id": "teams", "name": "Teams", "group": "Messages", "line": "Alerts in a Teams channel",
     "keys": ["TEAMS_WEBHOOK_URL"],
     "steps": [
         _s("Add a webhook", "In the channel: Workflows, Post to a channel when a webhook request is received."),
         _s("Paste the webhook", field=_f("TEAMS_WEBHOOK_URL", "Webhook URL", placeholder="https://...")),
     ], "auto": ["APPROVAL_LINK_SECRET"]},
    {"id": "gemini", "name": "Gemini", "group": "AI", "line": "AI search checks and video reads",
     "keys": ["GEMINI_API_KEY"],
     "steps": [
         _s("Open AI Studio", "Get API key, Create API key.", link=("Open AI Studio", "https://aistudio.google.com/apikey")),
         _s("Paste the key", field=_f("GEMINI_API_KEY", "API key", placeholder="AIza...")),
     ]},
    {"id": "openai", "name": "OpenAI", "group": "AI", "line": "Ad images and ChatGPT answers",
     "keys": ["OPENAI_API_KEY"],
     "steps": [
         _s("Open API keys", "Create new secret key.", link=("Open OpenAI keys", "https://platform.openai.com/api-keys")),
         _s("Paste the key", field=_f("OPENAI_API_KEY", "API key", placeholder="sk-...")),
     ]},
    {"id": "pagespeed", "name": "PageSpeed", "group": "Search", "line": "Page speed scores",
     "keys": ["PAGESPEED_API_KEY"],
     "steps": [
         _s("Make a key", "Google Cloud: APIs, Credentials, Create API key.",
            link=("Open Credentials", "https://console.cloud.google.com/apis/credentials")),
         _s("Paste the key", field=_f("PAGESPEED_API_KEY", "API key", placeholder="AIza...")),
     ]},
    {"id": "firecrawl", "name": "Firecrawl", "group": "Search", "line": "Reads rival and store pages",
     "keys": ["FIRECRAWL_API_KEY"],
     "steps": [
         _s("Copy your key", "Firecrawl dashboard, API keys.", link=("Open Firecrawl", "https://www.firecrawl.dev/app/api-keys")),
         _s("Paste the key", field=_f("FIRECRAWL_API_KEY", "API key", placeholder="fc-...")),
     ]},
    {"id": "clarity", "name": "Microsoft Clarity", "group": "Search", "line": "Heatmaps and rage clicks",
     "keys": ["CLARITY_API_TOKEN"],
     "steps": [
         _s("Make a token", "Clarity project: Settings, Data export, Generate new API token.",
            link=("Open Clarity", "https://clarity.microsoft.com/")),
         _s("Paste the token", field=_f("CLARITY_API_TOKEN", "API token")),
     ]},
]
BY_ID = {f["id"]: f for f in FLOWS}


def _fields(flow: dict) -> list[dict]:
    return [s["field"] for s in flow["steps"] if s.get("field")]


def _env(root: Path) -> dict:
    from core import env_util
    return env_util.load_env(Path(root))


def _google_props(root: Path) -> dict:
    try:
        from core.engine import seo_launch
        return dict((seo_launch._load(Path(root)) or {}).get("google") or {})
    except Exception:
        return {}


def _filled(root: Path, flow: dict, env: dict | None = None) -> dict:
    env = _env(root) if env is None else env
    g = _google_props(root) if flow["id"] == "google" else {}
    out = {}
    for f in _fields(flow):
        if f["store"] == "gsc_property":
            out[f["key"]] = bool(g.get("gsc_property"))
        elif f["store"] == "ga4_property":
            out[f["key"]] = bool(g.get("ga4_property"))
        else:
            out[f["key"]] = bool(env.get(f["key"]))
    return out


CHECKS_FILE = ("outputs", "console", "setup_checks.json")


def _checks_path(root: Path) -> Path:
    return Path(root).joinpath(*CHECKS_FILE)


def _load_checks(root: Path) -> dict:
    try:
        return json.loads(_checks_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_check(root: Path, fid: str, res: dict) -> None:
    data = _load_checks(root)
    data[fid] = {"ok": bool(res.get("ok")), "detail": str(res.get("detail") or "")[:200],
                 "at": datetime.now().isoformat(timespec="seconds")}
    p = _checks_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1), encoding="utf-8")


def _via(root: Path, fid: str) -> str:
    """A connection that works without a key: Claude's own connector (connections.yaml route mcp)."""
    try:
        from core.connect import connections
        conn = connections.load(Path(root))
    except Exception:
        return ""
    meta = str((conn.get("meta") or {}).get("route") or "")
    store = str((conn.get("store") or {}).get("route") or "")
    if fid == "meta" and meta == "mcp":
        return "Through Claude's Meta connector"
    if fid == "shopify" and "shopify" in store and "mcp" in store:
        return "Through Claude's Shopify connector"
    if fid == "metabase" and "metabase" in store:
        return "Through Metabase"
    return ""


def state(root: Path, flow: dict, env: dict | None = None, checks: dict | None = None) -> dict:
    filled = _filled(root, flow, env)
    need = [f["key"] for f in _fields(flow) if not f["optional"]]
    done = all(filled.get(k) for k in need)
    some = any(filled.values())
    chk = (checks if checks is not None else _load_checks(root)).get(flow["id"])
    status = "connected" if done and (not chk or chk.get("ok")) else ("broken" if done else ("partial" if some else "off"))
    via = _via(root, flow["id"]) if status in ("off", "partial") else ""
    return {"id": flow["id"], "name": flow["name"], "group": flow["group"], "line": flow["line"],
            "status": "connected" if via else status, "via": via, "check": chk, "filled": filled}


@route_get("desk/setup/list")
def get_list(root: Path, q: dict, ctx: dict) -> dict:
    env, checks = _env(root), _load_checks(root)
    return {"ok": True, "flows": [state(root, f, env, checks) for f in FLOWS]}


get_list.nocache = True


def _flow(fid: str) -> dict:
    f = BY_ID.get(str(fid or "").strip())
    if not f:
        raise ValueError("Unknown connection.")
    return f


@route_get("desk/setup/flow")
def get_flow(root: Path, q: dict, ctx: dict) -> dict:
    f = _flow(q.get("id"))
    return {"ok": True, **state(root, f), "steps": f["steps"]}


get_flow.nocache = True


def _one_line_json(raw: str) -> dict:
    try:
        info = json.loads(raw)
    except ValueError as e:
        raise ValueError("That is not the whole JSON file. Paste everything from { to }.") from e
    if not isinstance(info, dict) or not info.get("client_email") or not info.get("private_key"):
        raise ValueError("That file has no client_email or private_key. Download a JSON key, not P12.")
    return info


def save(root: Path, fid: str, values: dict) -> dict:
    """Save what the person pasted (only this flow's fields; blanks keep the saved value), then check it."""
    from core.console import control_plane_routes as cp
    root = Path(root)
    flow = _flow(fid)
    fields = {f["key"]: f for f in _fields(flow)}
    env_updates: dict[str, str] = {}
    google: dict[str, str] = {}
    for k, v in (values or {}).items():
        f = fields.get(k)
        if not f:
            continue
        v = str(v if v is not None else "").strip()
        if not v:
            continue
        if f["store"] == "sa_file":
            info = _one_line_json(v)
            p = root / "secrets" / "google-service-account.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(info, indent=1), encoding="utf-8")
            env_updates[k] = "secrets/google-service-account.json"
        elif f["store"] in ("gsc_property", "ga4_property"):
            google[f["store"]] = v
        else:
            if "\n" in v or "\r" in v:
                raise ValueError(f"{f['label']} must be one line.")
            env_updates[k] = v
    if flow.get("auto"):
        env = _env(root)
        for k in flow["auto"]:
            if not env.get(k):
                env_updates[k] = secrets.token_urlsafe(32)
    if env_updates:
        cp._write_env_updates(root / ".env", env_updates)
        try:
            from core.console import os_hub_routes
            os_hub_routes.record_audit(root, actor="owner", kind="env_save", target=", ".join(sorted(env_updates)),
                                       summary=f"Set up {flow['name']}", before={}, after={k: True for k in env_updates},
                                       rollback=None)
        except Exception:
            pass
    if google:
        from core.engine import seo_launch
        seo_launch.set_google_settings(root, gsc_property=google.get("gsc_property"), ga4_property=google.get("ga4_property"))
    res = verify(root, fid)
    return {**res, "saved": sorted(list(env_updates) + list(google))}


# ------------------------------------------------------------------ checks (reads only)

def _get(url: str, headers: dict | None = None, timeout: float = 10.0) -> tuple[int, dict | str]:
    req = urllib.request.Request(url, headers={"User-Agent": "aib-console", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            code = r.status
    except urllib.error.HTTPError as e:
        body, code = e.read().decode("utf-8", "replace"), e.code
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return 0, str(getattr(e, "reason", e))
    try:
        return code, json.loads(body)
    except ValueError:
        return code, body[:200]


def _err(body) -> str:
    if isinstance(body, dict):
        e = body.get("error") or body.get("errors") or body.get("message") or body
        if isinstance(e, dict):
            return str(e.get("message") or e.get("detail") or e)[:160]
        if isinstance(e, list) and e:
            return str(e[0].get("detail") if isinstance(e[0], dict) else e[0])[:160]
        return str(e)[:160]
    return str(body)[:160]


def _check_meta(env):
    acct = env["META_AD_ACCOUNT_ID"].strip()
    acct = acct if acct.startswith("act_") else "act_" + acct
    code, body = _get(f"{GRAPH}/{acct}?fields=name,currency", {"Authorization": f"Bearer {env['META_ACCESS_TOKEN']}"})
    if code == 200 and isinstance(body, dict):
        return True, f"{body.get('name') or acct} ({body.get('currency') or ''})".strip()
    return False, _err(body) or "Meta did not answer."


def _check_capi(env):
    code, body = _get(f"{GRAPH}/{env['META_DATASET_ID'].strip()}?fields=name", {"Authorization": f"Bearer {env['META_CAPI_TOKEN']}"})
    if code == 200 and isinstance(body, dict):
        return True, f"Dataset {body.get('name') or env['META_DATASET_ID']}"
    return False, _err(body)


def _check_shopify(env):
    from core.connect.store_api import SHOPIFY_API_VERSION
    dom = re.sub(r"^https?://", "", env["SHOPIFY_STORE_DOMAIN"].strip()).strip("/")
    code, body = _get(f"https://{dom}/admin/api/{SHOPIFY_API_VERSION}/shop.json", {"X-Shopify-Access-Token": env["SHOPIFY_ACCESS_TOKEN"]})
    if code == 200 and isinstance(body, dict):
        return True, (body.get("shop") or {}).get("name") or dom
    return False, _err(body) or f"Shopify answered {code}."


def _check_metabase(env):
    base = env["METABASE_URL"].rstrip("/")
    code, body = _get(f"{base}/api/user/current", {"x-api-key": env["METABASE_API_KEY"]})
    if code == 200:
        return True, "Metabase answered."
    return False, _err(body) or f"Metabase answered {code}."


def _check_shiprocket(env):
    data = json.dumps({"email": env["SHIPROCKET_EMAIL"], "password": env["SHIPROCKET_PASSWORD"]}).encode()
    req = urllib.request.Request("https://apiv2.shiprocket.in/v1/external/auth/login", data=data,
                                 headers={"Content-Type": "application/json", "User-Agent": "aib-console"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            ok = r.status == 200 and json.loads(r.read() or b"{}").get("token")
            return bool(ok), "Signed in." if ok else "No token came back."
    except urllib.error.HTTPError as e:
        return False, f"Shiprocket said no ({e.code})."
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        return False, str(e)[:160]


def _check_google(root):
    from core.connect import google_search
    st = google_search.status(root)
    if not st.get("ready"):
        return False, (st.get("missing") or ["Not connected."])[0]
    try:
        google_search.access_token(root, "gsc")
    except Exception as e:
        return False, str(e)[:160]
    g = _google_props(root)
    if not g.get("gsc_property"):
        return False, "Signed in. Add your Search Console property."
    acct = (st.get("gsc") or {}).get("account") or ""
    return True, f"Signed in as {acct}." if acct else "Signed in."


def _check_klaviyo(env):
    code, body = _get("https://a.klaviyo.com/api/lists?page[size]=1",
                      {"Authorization": f"Klaviyo-API-Key {env['KLAVIYO_PRIVATE_API_KEY']}", "revision": "2024-10-15",
                       "accept": "application/json"})
    return (True, "Klaviyo answered.") if code == 200 else (False, _err(body) or f"Klaviyo answered {code}.")


def _check_whatsapp(env):
    code, body = _get(f"{GRAPH}/{env['WHATSAPP_PHONE_NUMBER_ID'].strip()}?fields=display_phone_number",
                      {"Authorization": f"Bearer {env['WHATSAPP_TOKEN']}"})
    if code == 200 and isinstance(body, dict):
        return True, f"Sends from {body.get('display_phone_number') or 'your number'}."
    return False, _err(body)


def _check_email(env):
    host = env.get("AGENT_SMTP_HOST") or "smtp.gmail.com"
    try:
        with smtplib.SMTP_SSL(host, 465, timeout=10, context=ssl.create_default_context()) as s:
            s.login(env["AGENT_EMAIL"], env["AGENT_EMAIL_APP_PASSWORD"].replace(" ", ""))
        return True, f"Signed in to {env['AGENT_EMAIL']}."
    except smtplib.SMTPAuthenticationError:
        return False, "The mailbox said no. Check the app password."
    except (OSError, smtplib.SMTPException) as e:
        return False, str(e)[:160]


def _shape(prefixes):
    def fn(key):
        def check(env):
            v = env.get(key, "")
            return (True, "Looks right. Send a test from Channels.") if v.startswith(prefixes) else (False, "That address does not look right.")
        return check
    return fn


def _check_gemini(env):
    code, body = _get("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", {"x-goog-api-key": env["GEMINI_API_KEY"]})
    return (True, "Gemini answered.") if code == 200 else (False, _err(body) or f"Gemini answered {code}.")


def _check_openai(env):
    code, body = _get("https://api.openai.com/v1/models", {"Authorization": f"Bearer {env['OPENAI_API_KEY']}"})
    return (True, "OpenAI answered.") if code == 200 else (False, _err(body) or f"OpenAI answered {code}.")


def _check_pagespeed(env):
    code, body = _get("https://www.googleapis.com/pagespeedonline/v5/runPagespeed?url=https%3A%2F%2Fexample.com&category=performance",
                      {"x-goog-api-key": env["PAGESPEED_API_KEY"]}, timeout=40)
    return (True, "PageSpeed answered.") if code == 200 else (False, _err(body) or f"PageSpeed answered {code}.")


def _check_firecrawl(env):
    code, body = _get("https://api.firecrawl.dev/v1/team/credit-usage", {"Authorization": f"Bearer {env['FIRECRAWL_API_KEY']}"})
    return (True, "Firecrawl answered.") if code == 200 else (False, _err(body) or f"Firecrawl answered {code}.")


def _present(env):
    return True, "Saved."


CHECKS = {
    "meta": _check_meta, "capi": _check_capi, "shopify": _check_shopify, "metabase": _check_metabase,
    "shiprocket": _check_shiprocket, "klaviyo": _check_klaviyo, "whatsapp": _check_whatsapp, "email": _check_email,
    "slack": _shape(("https://hooks.slack.com/",))("SLACK_WEBHOOK_URL"), "teams": _shape(("https://",))("TEAMS_WEBHOOK_URL"),
    "gemini": _check_gemini, "openai": _check_openai, "pagespeed": _check_pagespeed, "firecrawl": _check_firecrawl,
    "google_ads": _present, "clarity": _present,
}


def verify(root: Path, fid: str, checks: dict | None = None) -> dict:
    root = Path(root)
    flow = _flow(fid)
    st = state(root, flow)
    missing = [f["label"] for f in _fields(flow) if not f["optional"] and not st["filled"].get(f["key"])]
    t0 = time.perf_counter()
    if missing:
        res = {"ok": False, "detail": "Still needed: " + ", ".join(missing) + "."}
    else:
        try:
            if fid == "google":
                ok, detail = _check_google(root)
            else:
                ok, detail = (checks or CHECKS).get(fid, _present)(_env(root))
        except Exception as e:  # a check must never break the screen
            ok, detail = False, str(e)[:160]
        res = {"ok": bool(ok), "detail": detail}
        _save_check(root, fid, res)
    res["ms"] = round((time.perf_counter() - t0) * 1000)
    return {**res, **state(root, flow)}


@route_post("desk/setup/save", role="owner", write=True)
def post_save(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return save(root, str(body.get("id") or ""), body.get("values") or {})


@route_post("desk/setup/verify", role="owner", write=True)
def post_verify(root: Path, body: dict, ctx: dict) -> dict:
    return verify(root, str((body or {}).get("id") or ""))

