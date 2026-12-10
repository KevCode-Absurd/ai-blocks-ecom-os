"""Read-only Search Console and GA4 pulls for the SEO hub (core/engine/seo_launch.py pull_google).

Two ways to sign in, both read only, both kept in the brand's own .env (core.env_util.load_env):

  OAuth refresh token   GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN, made once with the scopes
                        webmasters.readonly and analytics.readonly (same pattern as core/crm/sources.py google_token).
  Service account       GSC_SERVICE_ACCOUNT_JSON and/or GA4_SERVICE_ACCOUNT_JSON: the path to the account's JSON key
                        file (absolute, or relative to the brand folder). The account's email is added as a user on
                        the Search Console property and the GA4 property. One file can serve both.

gsc_rows        Search Console searchAnalytics.query, dimensions query + page, up to 5000 rows, folded into one row
                per query in the shape seo_launch.import_gsc stores (query, clicks, impressions, ctr %, position), plus
                the page that earned most of the impressions.
ga4_ai_sessions GA4 Data API runReport by session source / medium / landing page: sessions, key events (conversions)
                and revenue. Rows whose source matches the AI assistants regex (seo_launch.AI_SOURCE_REGEX) are marked.
status          what is set up and what is missing, in plain words. Never returns a key, a token or a secret.

Every HTTP call goes through an injectable transport (method, url, headers, body) -> parsed JSON, so tests never
reach Google. Nothing here writes anywhere.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
from datetime import date
from pathlib import Path
from typing import Callable

import httpx

from core import env_util

Transport = Callable[[str, str, dict, object], dict]

TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = ("https://www.googleapis.com/auth/webmasters.readonly", "https://www.googleapis.com/auth/analytics.readonly")
GSC_API = "https://searchconsole.googleapis.com/webmasters/v3/sites/{site}/searchAnalytics/query"
GA4_API = "https://analyticsdata.googleapis.com/v1beta/properties/{pid}:runReport"
OAUTH_KEYS = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN")
SA_KEYS = {"gsc": "GSC_SERVICE_ACCOUNT_JSON", "ga4": "GA4_SERVICE_ACCOUNT_JSON"}
MAX_GSC_ROWS = 5000
# GA4 renamed "conversions" to "keyEvents" in 2024; older properties and API versions still answer the old names.
GA4_METRICS = (("sessions", "keyEvents", "purchaseRevenue"), ("sessions", "conversions", "totalRevenue"))

SETUP_STEPS: list[str] = [
    "In Google Cloud console, make a project (or pick one) and turn on two APIs: Google Search Console API and "
    "Google Analytics Data API.",
    "Simplest: make a service account (IAM & Admin > Service accounts > Create). Open it > Keys > Add key > JSON. Save "
    "the file in the brand's folder, not in a shared folder. In the brand's .env add "
    "GSC_SERVICE_ACCOUNT_JSON=<path to the file> (and GA4_SERVICE_ACCOUNT_JSON= if GA4 uses a different account).",
    "Or use OAuth: make an OAuth client (Desktop app), sign in once with the scopes webmasters.readonly and "
    "analytics.readonly, and add GOOGLE_CLIENT_ID=, GOOGLE_CLIENT_SECRET= and GOOGLE_REFRESH_TOKEN= to the brand's .env.",
    "Search Console > Settings > Users and permissions > Add user: the service account's email, permission Restricted. "
    "(Skip this for OAuth if you signed in with an owner account.)",
    "GA4 > Admin > Property access management > add the same email with the Viewer role.",
    "Type your Search Console property and GA4 property id below, save, and press Pull now.",
]


class GoogleError(RuntimeError):
    """A plain-language error from Google. Never carries a key or a token."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------------ HTTP

def _http(method: str, url: str, headers: dict, body) -> dict:
    with httpx.Client(timeout=60) as c:
        if isinstance(body, (bytes, str)):
            r = c.request(method, url, headers=headers, content=body)
        else:
            r = c.request(method, url, headers=headers, json=body)
    if r.status_code >= 400:
        msg = ""
        try:
            j = r.json()
            err = j.get("error") if isinstance(j, dict) else None
            if isinstance(err, dict):
                msg = str(err.get("message") or err.get("status") or "")
            elif err:
                msg = str(j.get("error_description") or err)
        except ValueError:
            msg = r.text[:200]
        raise GoogleError(f"Google answered {r.status_code}: {msg[:240]}", r.status_code)
    try:
        return r.json()
    except ValueError as e:
        raise GoogleError("Google sent an answer that was not JSON") from e


# ------------------------------------------------------------------ credentials

def _env(root: Path) -> dict:
    return env_util.load_env(Path(root))


def _sa_path(root: Path, raw: str) -> Path:
    p = Path(str(raw).strip().strip('"').strip("'"))
    return p if p.is_absolute() else Path(root) / p


def _read_sa(root: Path, raw: str) -> tuple[dict | None, str]:
    """(key dict, problem). The dict holds the private key: it never leaves this module."""
    p = _sa_path(root, raw)
    if not p.is_file():
        return None, f"the service account file was not found at {p.name}"
    try:
        info = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, f"{p.name} is not a valid JSON key file"
    if not isinstance(info, dict) or not info.get("client_email") or not info.get("private_key"):
        return None, f"{p.name} has no client_email or private_key (download a JSON key, not a P12)"
    return info, ""


def _sa_for(root: Path, env: dict, product: str) -> tuple[dict | None, str]:
    """The service account for 'gsc' or 'ga4': its own variable first, then the other one."""
    own, other = SA_KEYS[product], SA_KEYS["ga4" if product == "gsc" else "gsc"]
    for key in (own, other):
        if env.get(key):
            return _read_sa(root, env[key])
    return None, ""


def _oauth_ready(env: dict) -> bool:
    return all(env.get(k) for k in OAUTH_KEYS)


def _token_oauth(env: dict, transport: Transport) -> str:
    body = urllib.parse.urlencode({"client_id": env["GOOGLE_CLIENT_ID"], "client_secret": env["GOOGLE_CLIENT_SECRET"],
                                   "refresh_token": env["GOOGLE_REFRESH_TOKEN"], "grant_type": "refresh_token"})
    try:
        j = transport("POST", TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"}, body)
    except GoogleError as e:
        raise GoogleError("Google did not give a token for the refresh token. Make a new refresh token with the "
                          "webmasters.readonly and analytics.readonly scopes.", e.status) from None
    if not isinstance(j, dict) or not j.get("access_token"):
        raise GoogleError("Google did not give a token for the refresh token.")
    return j["access_token"]


def _token_sa(info: dict, transport: Transport) -> str:
    import jwt  # PyJWT, signs with cryptography

    now = int(time.time())
    aud = info.get("token_uri") or TOKEN_URL
    claims = {"iss": info["client_email"], "scope": " ".join(SCOPES), "aud": aud, "iat": now, "exp": now + 3600}
    headers = {"kid": info["private_key_id"]} if info.get("private_key_id") else None
    try:
        assertion = jwt.encode(claims, info["private_key"], algorithm="RS256", headers=headers)
    except Exception:
        raise GoogleError("The service account's private key could not sign a request. Download a new JSON key.") from None
    body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
    try:
        j = transport("POST", aud, {"Content-Type": "application/x-www-form-urlencoded"}, body)
    except GoogleError as e:
        raise GoogleError("Google did not give a token for the service account. Check the key is still active and "
                          "the two APIs are turned on in its Cloud project.", e.status) from None
    if not isinstance(j, dict) or not j.get("access_token"):
        raise GoogleError("Google did not give a token for the service account.")
    return j["access_token"]


def access_token(root: Path, product: str, transport: Transport | None = None) -> tuple[str, str]:
    """(token, who) for product 'gsc' or 'ga4'. who is the service account email or 'OAuth'; never a secret."""
    transport = transport or _http
    env = _env(root)
    if _oauth_ready(env):
        return _token_oauth(env, transport), "OAuth"
    info, problem = _sa_for(root, env, product)
    if info:
        return _token_sa(info, transport), info["client_email"]
    raise ValueError(problem.capitalize() + "." if problem else
                     "Google is not connected. Add a service account file or an OAuth refresh token to the brand's .env.")


# ------------------------------------------------------------------ status

def status(root: Path) -> dict:
    """What is set up and what is missing, in plain words. Names of settings only, never their values."""
    root = Path(root)
    env = _env(root)
    oauth = _oauth_ready(env)
    oauth_partial = [k for k in OAUTH_KEYS if not env.get(k)] if any(env.get(k) for k in OAUTH_KEYS) else []
    parts: dict[str, dict] = {}
    missing: list[str] = []
    for product, label in (("gsc", "Search Console"), ("ga4", "GA4")):
        if oauth:
            parts[product] = {"ready": True, "method": "oauth", "account": ""}
            continue
        info, problem = _sa_for(root, env, product)
        if info:
            parts[product] = {"ready": True, "method": "service_account", "account": str(info.get("client_email") or "")}
        else:
            parts[product] = {"ready": False, "method": "", "account": ""}
            if problem:
                missing.append(f"{label}: {problem}.")
    if oauth_partial and not oauth:
        missing.append("OAuth is half set up: add " + ", ".join(oauth_partial) + " to the brand's .env.")
    ready = parts["gsc"]["ready"] or parts["ga4"]["ready"]
    if not ready and not missing:
        missing.append("No Google sign-in in the brand's .env yet. Add a service account file "
                       "(GSC_SERVICE_ACCOUNT_JSON) or an OAuth refresh token (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, "
                       "GOOGLE_REFRESH_TOKEN).")
    if oauth:
        say = "Google is connected with an OAuth refresh token (read only)."
    elif ready:
        accts = sorted({p["account"] for p in parts.values() if p["account"]})
        say = ("Google is connected with a service account (read only): " + ", ".join(accts) +
               ". Add that email as a user on your Search Console property and GA4 property.")
    else:
        say = "Google is not connected yet. Follow the steps below."
    return {"ready": ready, "method": "oauth" if oauth else ("service_account" if ready else ""),
            "gsc": parts["gsc"], "ga4": parts["ga4"], "missing": missing, "say": say, "steps": SETUP_STEPS,
            "env_names": list(OAUTH_KEYS) + list(SA_KEYS.values())}


# ------------------------------------------------------------------ Search Console

def _iso(d) -> str:
    return d.isoformat() if isinstance(d, date) else str(d or "")[:10]


def normalize_gsc_property(raw: str) -> str:
    """'sc-domain:example.com' or a URL-prefix property 'https://www.example.com/'. '' clears it."""
    s = str(raw or "").strip()
    if not s:
        return ""
    if s.lower().startswith("sc-domain:"):
        host = s.split(":", 1)[1].strip().lower().strip("/")
        if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host):
            raise ValueError("A Domain property looks like sc-domain:example.com")
        return f"sc-domain:{host}"
    if re.match(r"^https?://[^/\s]+", s, re.I):
        sp = urllib.parse.urlsplit(s)
        return f"{sp.scheme.lower()}://{sp.netloc.lower()}{sp.path or '/'}" + ("" if (sp.path or "/").endswith("/") else "/")
    raise ValueError("Use the property name exactly as Search Console shows it: sc-domain:example.com or "
                     "https://www.example.com/")


def normalize_ga4_property(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    m = re.fullmatch(r"(?:properties/)?(\d{5,15})", s)
    if not m:
        raise ValueError("The GA4 property id is a number like 123456789 (GA4 > Admin > Property details). "
                         "It is not the G- measurement id.")
    return m.group(1)


def _denied(e: GoogleError, what: str, who: str) -> GoogleError:
    if e.status in (401, 403):
        user = who if who and who != "OAuth" else "the Google account you signed in with"
        return GoogleError(f"Google said no to {what}. Add {user} as a user on it, and check the name is right.", e.status)
    if e.status == 404:
        return GoogleError(f"Google could not find {what}. Check the name is exactly as Google shows it.", e.status)
    return e


def gsc_rows(root: Path, site_url: str, start, end, transport: Transport | None = None) -> list[dict]:
    """Search Console queries for the dates, one row per query, in the shape import_gsc stores."""
    transport = transport or _http
    site = normalize_gsc_property(site_url)
    if not site:
        raise ValueError("Add your Search Console property first")
    token, who = access_token(root, "gsc", transport)
    url = GSC_API.format(site=urllib.parse.quote(site, safe=""))
    body = {"startDate": _iso(start), "endDate": _iso(end), "dimensions": ["query", "page"],
            "rowLimit": MAX_GSC_ROWS, "startRow": 0, "type": "web"}
    try:
        j = transport("POST", url, {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, body)
    except GoogleError as e:
        raise _denied(e, f"the Search Console property {site}", who) from None
    by: dict[str, dict] = {}
    for r in (j or {}).get("rows") or []:
        keys = r.get("keys") or []
        q = str(keys[0] if keys else "").strip()
        if not q:
            continue
        page = str(keys[1] if len(keys) > 1 else "")
        imp = int(r.get("impressions") or 0)
        clk = int(r.get("clicks") or 0)
        pos = float(r.get("position") or 0)
        cur = by.setdefault(q, {"query": q, "clicks": 0, "impressions": 0, "_pos": 0.0, "page": page, "_top": -1, "pages": 0})
        cur["clicks"] += clk
        cur["impressions"] += imp
        cur["_pos"] += pos * max(imp, 1)
        cur["_w"] = cur.get("_w", 0) + max(imp, 1)
        cur["pages"] += 1
        if imp > cur["_top"]:
            cur["page"], cur["_top"] = page, imp
    out = []
    for cur in by.values():
        w = cur.pop("_w", 1) or 1
        cur["position"] = round(cur.pop("_pos") / w, 1)
        cur.pop("_top", None)
        cur["ctr"] = round(100.0 * cur["clicks"] / cur["impressions"], 2) if cur["impressions"] else 0.0
        out.append({k: cur[k] for k in ("query", "clicks", "impressions", "ctr", "position", "page", "pages")})
    out.sort(key=lambda r: (-r["impressions"], -r["clicks"]))
    return out[:MAX_GSC_ROWS]


# ------------------------------------------------------------------ GA4

def _ai_regex():
    from core.engine.seo_launch import AI_SOURCE_REGEX  # one regex for the GA4 channel and these rows
    return re.compile(AI_SOURCE_REGEX, re.I)


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def ga4_ai_sessions(root: Path, property_id: str, start, end, transport: Transport | None = None) -> dict:
    """Sessions, key events and revenue by source / medium / landing page; AI-assistant sources marked."""
    transport = transport or _http
    pid = normalize_ga4_property(property_id)
    if not pid:
        raise ValueError("Add your GA4 property id first")
    token, who = access_token(root, "ga4", transport)
    url = GA4_API.format(pid=pid)
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    j, used = None, GA4_METRICS[0]
    for metrics in GA4_METRICS:
        body = {"dateRanges": [{"startDate": _iso(start), "endDate": _iso(end)}],
                "dimensions": [{"name": "sessionSource"}, {"name": "sessionMedium"}, {"name": "landingPage"}],
                "metrics": [{"name": m} for m in metrics], "limit": 10000,
                "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}]}
        try:
            j, used = transport("POST", url, headers, body), metrics
            break
        except GoogleError as e:
            if e.status == 400 and metrics is GA4_METRICS[0]:
                continue  # an older property: try the old metric names
            raise _denied(e, f"the GA4 property {pid}", who) from None
    ai_re = _ai_regex()
    rows: list[dict] = []
    for r in (j or {}).get("rows") or []:
        dv = [str(x.get("value") or "") for x in r.get("dimensionValues") or []] + ["", "", ""]
        mv = [_num(x.get("value")) for x in r.get("metricValues") or []] + [0.0, 0.0, 0.0]
        src = dv[0]
        rows.append({"source": src, "medium": dv[1], "landing_page": dv[2], "sessions": int(mv[0]),
                     "conversions": round(mv[1], 2), "revenue": round(mv[2], 2), "ai": bool(ai_re.search(src))})
    ai_rows = [r for r in rows if r["ai"]]
    total = sum(r["sessions"] for r in rows)
    by_src: dict[str, dict] = {}
    for r in ai_rows:
        s = by_src.setdefault(r["source"], {"source": r["source"], "sessions": 0, "conversions": 0.0, "revenue": 0.0})
        s["sessions"] += r["sessions"]
        s["conversions"] = round(s["conversions"] + r["conversions"], 2)
        s["revenue"] = round(s["revenue"] + r["revenue"], 2)
    pages: dict[str, int] = {}
    for r in ai_rows:
        pages[r["landing_page"]] = pages.get(r["landing_page"], 0) + r["sessions"]
    ai_sessions = sum(r["sessions"] for r in ai_rows)
    summary = {
        "sessions": total,
        "ai_sessions": ai_sessions,
        "ai_conversions": round(sum(r["conversions"] for r in ai_rows), 2),
        "ai_revenue": round(sum(r["revenue"] for r in ai_rows), 2),
        "ai_share": round(100.0 * ai_sessions / total, 2) if total else 0.0,
        "by_source": sorted(by_src.values(), key=lambda s: -s["sessions"]),
        "top_pages": [{"landing_page": p, "sessions": n} for p, n in sorted(pages.items(), key=lambda x: -x[1])[:15]],
    }
    return {"property": pid, "period": f"{_iso(start)} to {_iso(end)}", "metrics": list(used),
            "rows": rows, "ai_rows": ai_rows, "summary": summary}
