"""Ad spend from every channel that is not Meta, read only: Google Ads (API or CSV) and a generic CSV for TikTok,
Snapchat, affiliates, influencers or any other paid channel. "Organic" is not a source: core/engine/blended.py derives it
from the store's own orders. Meta's spend always comes from the Meta pull, never from here.

    python -m core.connect.ad_channels clients/<brand>            pull what is set up, print what landed
    python -m core.connect.ad_channels clients/<brand> --check    only say what is set up and what is missing

connections.yaml (optional section; a brand without it has Meta only):

    ad_channels:
      google_ads:
        route: api            # api = Google Ads API (GAQL, read only) | csv = rows in inputs/channel_spend.csv
        customer_id: "123-456-7890"
        api_version: v22      # optional; Google retires a version about a year after it ships
        history_days: 365     # first pull; after that only new days plus `lookback_days` again
        lookback_days: 30     # Google adds late conversions to recent days
      csv:
        file: inputs/channel_spend.csv   # any channel: date, channel, spend, clicks, conversions, conversion_value
      flag_move_pct: 25       # core/engine/blended.py: flag when the 7-day over-claim ratio moves this much vs 30 days

Keys, in the brand's own .env only (never in a file in git):
    GOOGLE_ADS_DEVELOPER_TOKEN                       Google Ads > Tools > API Center (Basic access is enough)
    GOOGLE_ADS_CLIENT_ID, GOOGLE_ADS_CLIENT_SECRET   an OAuth client (Desktop app) in Google Cloud
    GOOGLE_ADS_REFRESH_TOKEN                         made once with that client and the scope .../auth/adwords
    GOOGLE_ADS_LOGIN_CUSTOMER_ID                     optional: the manager account id, when access comes through one

Landing files (core/connect/landing.py), both one row per date x channel x campaign (campaign may be blank):
    inputs/channel_spend.csv              the owner's CSV, any channel (also a Google Ads export if there is no API)
    inputs/channel_spend_google_ads.csv   what the API pull wrote (re-fetched window replaced on each pull)
The sync's model build turns both into the warehouse table main.channel_spend (core/engine/blended.build_tables).

The HTTP layer is injectable (transport=), so tests run on recorded answers and never touch Google.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode

import pandas as pd

from core.connect import connections
from core.connect.landing import merge_rows, read

Transport = Callable[[str, str, dict, dict | None], dict]  # (method, url, headers, body) -> parsed JSON

SPEND_COLUMNS = ["date", "channel", "campaign_id", "campaign", "spend", "clicks", "conversions", "conversion_value", "source"]
CSV_FILE = "inputs/channel_spend.csv"
GOOGLE_FILE = "inputs/channel_spend_google_ads.csv"
STATE_FILE = "inputs/.channel_pull_state.json"
GOOGLE_API_VERSION = "v22"
GOOGLE_ENV = ("GOOGLE_ADS_DEVELOPER_TOKEN", "GOOGLE_ADS_CLIENT_ID", "GOOGLE_ADS_CLIENT_SECRET", "GOOGLE_ADS_REFRESH_TOKEN")
GOOGLE_ENV_OPTIONAL = ("GOOGLE_ADS_LOGIN_CUSTOMER_ID",)
TOKEN_URL = "https://oauth2.googleapis.com/token"

# Paid channels the console knows by name. Anything else in the CSV keeps its own slug and still counts as paid.
LABEL = {"meta": "Meta", "google_ads": "Google Ads", "tiktok": "TikTok", "snap": "Snapchat", "pinterest": "Pinterest",
         "affiliate": "Affiliates", "influencer": "Influencers", "other_paid": "Other paid",
         "email": "Email and SMS", "organic": "Organic and direct"}
ALIASES = {"google": "google_ads", "googleads": "google_ads", "google_ads": "google_ads", "adwords": "google_ads",
           "youtube": "google_ads", "pmax": "google_ads", "tiktok": "tiktok", "tik_tok": "tiktok", "tiktok_ads": "tiktok",
           "snap": "snap", "snapchat": "snap", "pinterest": "pinterest", "affiliate": "affiliate", "affiliates": "affiliate",
           "influencer": "influencer", "influencers": "influencer", "creator": "influencer", "creators": "influencer",
           "meta": "meta", "facebook": "meta", "instagram": "meta", "fb": "meta", "ig": "meta"}
PAID = {"meta", "google_ads", "tiktok", "snap", "pinterest", "affiliate", "influencer", "other_paid"}


def channel_id(name) -> str:
    """'Google Ads' -> google_ads, 'TikTok' -> tiktok, 'Amazon Ads' -> amazon_ads (kept as its own channel)."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    return ALIASES.get(slug, ALIASES.get(slug.replace("_", ""), slug))


def label(cid: str) -> str:
    return LABEL.get(cid, cid.replace("_", " ").capitalize())


# ------------------------------------------------------------------ which channel brought an order

_META_SRC = re.compile(r"^(facebook|fb|instagram|ig|meta|an|audience_network|messenger|threads|facebook\.com|m\.facebook\.com|l\.facebook\.com|"
                       r"lm\.facebook\.com|instagram\.com|l\.instagram\.com)$")
_PAID_MED = re.compile(r"(cpc|ppc|paid|cpm|cpv|cpa|display|ads?\b|paidsocial|paid_social|paid-social|retarget|remarketing|shopping|pmax)")


def classify(utm_source="", utm_medium="", click_id="", referrer_host="", source_type="") -> str:
    """One order's channel from what the store kept of its visit. Paid wins only on a clear sign (a paid UTM or an ad
    click id); a plain facebook.com referrer is social, not an ad. Returns a paid channel id, or email, organic, unknown."""
    s = str(utm_source or "").strip().lower()
    m = str(utm_medium or "").strip().lower()
    ref = str(referrer_host or "").strip().lower()
    cid = str(click_id or "").strip().lower()
    st = str(source_type or "").strip().lower()
    if cid == "fbclid" and not s:
        return "meta"
    if cid in ("gclid", "gbraid", "wbraid") and not s:
        return "google_ads"
    if cid == "ttclid" and not s:
        return "tiktok"
    if cid == "sccid" and not s:
        return "snap"
    if s:
        if m in ("email", "sms", "newsletter", "klaviyo", "whatsapp", "push") or s in ("klaviyo", "email", "sms", "newsletter", "omnisend"):
            return "email"
        if "affiliate" in m or s in ("affiliate", "cuelinks", "admitad", "impact", "awin"):
            return "affiliate"
        if "influencer" in m or "creator" in m or s in ("influencer", "creator"):
            return "influencer"
        paid = bool(_PAID_MED.search(m)) or cid in ("fbclid", "gclid", "gbraid", "wbraid", "ttclid", "sccid")
        if _META_SRC.match(s):
            return "meta" if paid or not m else "organic"
        if s in ("google", "youtube", "adwords", "google_ads", "googleads"):
            return "google_ads" if paid else "organic"
        if s in ("tiktok", "tiktok_ads"):
            return "tiktok" if paid or not m else "organic"
        if s in ("snapchat", "snap"):
            return "snap" if paid or not m else "organic"
        if s == "pinterest":
            return "pinterest" if paid else "organic"
        return "other_paid" if paid else "organic"
    if st in ("organic", "referral", "typein", "direct", "admin", "mobile_app") or ref:
        return "organic"
    return "unknown"


# ------------------------------------------------------------------ the CSV route

def read_csv_spend(root: Path, rel: str = CSV_FILE) -> tuple[pd.DataFrame, list[str]]:
    """The owner's channel CSV, checked: (rows in SPEND_COLUMNS, problems in plain words). Meta rows are left out
    (Meta's spend comes from Meta), and so are rows with no date or no spend."""
    p = Path(root) / rel
    if not p.exists():
        return pd.DataFrame(columns=SPEND_COLUMNS), []
    raw = pd.read_csv(p, dtype=str, keep_default_na=False)
    raw.columns = [re.sub(r"[^a-z0-9]+", "_", c.strip().lower()).strip("_") for c in raw.columns]
    raw = raw.rename(columns={"day": "date", "cost": "spend", "amount_spent": "spend", "conv_value": "conversion_value",
                              "conversions_value": "conversion_value", "revenue": "conversion_value", "campaign_name": "campaign"})
    problems = []
    need = {"date", "channel", "spend"} - set(raw.columns)
    if need:
        return pd.DataFrame(columns=SPEND_COLUMNS), [f"{rel} needs the columns date, channel, spend (missing {', '.join(sorted(need))})"]
    df = pd.DataFrame({"date": pd.to_datetime(raw["date"], errors="coerce").dt.strftime("%Y-%m-%d"),
                       "channel": raw["channel"].map(channel_id),
                       "campaign_id": raw.get("campaign_id", ""), "campaign": raw.get("campaign", ""),
                       "source": "csv"})
    for c in ("spend", "clicks", "conversions", "conversion_value"):
        col = raw[c] if c in raw.columns else pd.Series("0", index=raw.index)
        df[c] = pd.to_numeric(col.astype(str).str.replace(r"[,₹$€£\s]", "", regex=True).replace("", "0"), errors="coerce")
    bad_date = df.date.isna()
    bad_spend = df.spend.isna() | (df.spend < 0)
    meta = df.channel.eq("meta")
    blank = df.channel.eq("")
    if bad_date.any():
        problems.append(f"{int(bad_date.sum())} row(s) have a date the agent cannot read (use 2026-11-28)")
    if bad_spend.any():
        problems.append(f"{int(bad_spend.sum())} row(s) have no spend or a negative one")
    if meta.any():
        problems.append(f"{int(meta.sum())} Meta row(s) left out: Meta's spend comes from Meta itself")
    if blank.any():
        problems.append(f"{int(blank.sum())} row(s) have no channel")
    df = df[~(bad_date | bad_spend | meta | blank)].fillna({"clicks": 0, "conversions": 0, "conversion_value": 0})
    dup = df.duplicated(["date", "channel", "campaign_id", "campaign"], keep=False)
    if dup.any():  # two rows for the same day and channel: add them up rather than guess
        problems.append(f"{int(dup.sum())} rows repeat a day and channel; they are added together")
    df = (df.groupby(["date", "channel", "campaign_id", "campaign", "source"], as_index=False)
          [["spend", "clicks", "conversions", "conversion_value"]].sum())
    return df[SPEND_COLUMNS], problems


# ------------------------------------------------------------------ the Google Ads API route (GAQL, read only)

GAQL = ("SELECT segments.date, campaign.id, campaign.name, metrics.cost_micros, metrics.clicks, metrics.conversions, "
        "metrics.conversions_value FROM campaign WHERE segments.date BETWEEN '{since}' AND '{until}' AND metrics.cost_micros > 0")


def _http(method: str, url: str, headers: dict, body: dict | None) -> dict:
    import httpx
    form = headers.get("Content-Type", "").startswith("application/x-www-form-urlencoded")
    for attempt in range(4):
        with httpx.Client(timeout=60) as c:
            r = c.request(method, url, headers=headers, content=urlencode(body or {}) if form else None,
                          json=None if form else body)
        if r.status_code in (429, 500, 503) and attempt < 3:
            time.sleep(2 ** attempt)
            continue
        if r.status_code >= 400:
            try:
                err = r.json().get("error") or {}
                msg = err.get("message") if isinstance(err, dict) else str(err)
            except ValueError:
                msg = r.text[:200]
            raise RuntimeError(f"HTTP {r.status_code} from {url.split('?')[0]}: {msg}")
        return r.json()
    raise RuntimeError("no answer after retries")


def access_token(keys: dict, transport: Transport) -> str:
    r = transport("POST", TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"},
                  {"client_id": keys["GOOGLE_ADS_CLIENT_ID"], "client_secret": keys["GOOGLE_ADS_CLIENT_SECRET"],
                   "refresh_token": keys["GOOGLE_ADS_REFRESH_TOKEN"], "grant_type": "refresh_token"})
    tok = r.get("access_token")
    if not tok:
        raise RuntimeError(f"Google refused the refresh token: {r.get('error_description') or r.get('error') or 'no access token'}")
    return tok


def google_rows(results: list[dict]) -> list[dict]:
    out = []
    for x in results:
        m, c = x.get("metrics") or {}, x.get("campaign") or {}
        out.append({"date": (x.get("segments") or {}).get("date"), "channel": "google_ads",
                    "campaign_id": str(c.get("id") or ""), "campaign": c.get("name") or "",
                    "spend": round(float(m.get("costMicros") or 0) / 1e6, 2), "clicks": float(m.get("clicks") or 0),
                    "conversions": float(m.get("conversions") or 0), "conversion_value": float(m.get("conversionsValue") or 0),
                    "source": "google_ads_api"})
    return out


def pull_google_ads(root: Path, customer_id: str, keys: dict, since: date, until: date, transport: Transport | None = None,
                    version: str = GOOGLE_API_VERSION) -> dict:
    """Campaign x day spend, clicks and conversions for [since, until] through GAQL `search` (paged by nextPageToken).
    The re-fetched window replaces what the file held for those days."""
    transport = transport or _http
    cust = re.sub(r"\D", "", str(customer_id))
    if not cust:
        raise ValueError("ad_channels.google_ads.customer_id is not set in connections.yaml")
    headers = {"Authorization": f"Bearer {access_token(keys, transport)}", "developer-token": keys["GOOGLE_ADS_DEVELOPER_TOKEN"],
               "Content-Type": "application/json"}
    if keys.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID"):
        headers["login-customer-id"] = re.sub(r"\D", "", keys["GOOGLE_ADS_LOGIN_CUSTOMER_ID"])
    url = f"https://googleads.googleapis.com/{version}/customers/{cust}/googleAds:search"
    rows, token, pages = [], None, 0
    while True:
        body = {"query": GAQL.format(since=since, until=until)}
        if token:
            body["pageToken"] = token
        r = transport("POST", url, headers, body)
        rows += google_rows(r.get("results") or [])
        token, pages = r.get("nextPageToken"), pages + 1
        if not token or pages >= 500:
            break
    path = Path(root) / GOOGLE_FILE
    df = pd.DataFrame(rows, columns=SPEND_COLUMNS)
    if df.empty and not path.exists():
        stats = {"added": 0, "changed": 0, "dropped": 0, "total": 0}
    else:
        stats = merge_rows(path, df.astype(str), ["date", "channel", "campaign_id"], window=(str(since), str(until)), window_col="date")
    return {"window": [str(since), str(until)], "pages": pages, "rows": len(rows),
            "spend": round(float(df.spend.sum()) if not df.empty else 0.0, 2), **stats}


# ------------------------------------------------------------------ config, status, fetch

def config(root: Path) -> dict:
    """The brand's ad_channels block (empty when it has none), checked."""
    blk = connections.load(root).get("ad_channels") or {}
    g = blk.get("google_ads")
    if isinstance(g, dict) and g.get("route", "api") not in ("api", "csv", "mcp"):
        raise ValueError("connections.yaml ad_channels.google_ads.route must be api, mcp, or csv")
    return blk if isinstance(blk, dict) else {}


def _state(root: Path) -> tuple[Path, dict]:
    p = Path(root) / STATE_FILE
    return p, (json.loads(p.read_text(encoding="utf-8")) if p.exists() else {})


def google_window(root: Path, cfg: dict, today: date) -> tuple[date, date]:
    _, st = _state(root)
    until = today - timedelta(days=1)
    last = st.get("google_ads_until")
    if last:
        since = date.fromisoformat(last) - timedelta(days=int(cfg.get("lookback_days", 30)))
    else:
        since = until - timedelta(days=int(cfg.get("history_days", 365)) - 1)
    return min(since, until), until


def fetch(root: Path, conn: dict | None = None, today: date | None = None, transport: Transport | None = None) -> dict:
    """The sync's step: pull Google Ads when its keys are set, check the channel CSV. Never raises for a missing key;
    the result says what is missing."""
    root = Path(root)
    today = today or date.today()
    blk = (conn or connections.load(root)).get("ad_channels") or {}
    out: dict = {}
    g = blk.get("google_ads")
    from core.connect import mcp_client

    mcp_google_ready = mcp_client.is_ready(root, "google_ads")
    if mcp_google_ready and (not isinstance(g, dict) or g.get("route") in ("mcp", None) or not all(connections.env(root).get(k) for k in GOOGLE_ENV)):
        g_cfg = g if isinstance(g, dict) else {}
        since, until = google_window(root, g_cfg, today)
        try:
            res = mcp_client.pull_google_ads_mcp(
                root,
                since=str(since),
                until=str(until),
                customer_id=str(g_cfg.get("customer_id") or "") or None,
            )
            if res.get("ok"):
                p, st = _state(root)
                st["google_ads_until"] = str(until)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(st, indent=2), encoding="utf-8")
            out["google_ads"] = res
        except Exception as e:
            out["google_ads"] = {"error": str(e)[:300]}
    elif isinstance(g, dict) and g.get("route", "api") == "api":
        keys = connections.env(root)
        missing = [k for k in GOOGLE_ENV if not keys.get(k)]
        if missing:
            out["google_ads"] = {"skipped": f"not in this brand's .env yet: {', '.join(missing)}"}
        elif not g.get("customer_id"):
            out["google_ads"] = {"skipped": "set ad_channels.google_ads.customer_id in connections.yaml"}
        else:
            since, until = google_window(root, g, today)
            try:
                res = pull_google_ads(root, g["customer_id"], keys, since, until, transport, g.get("api_version") or GOOGLE_API_VERSION)
                p, st = _state(root)
                st["google_ads_until"] = str(until)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(st, indent=2), encoding="utf-8")
                out["google_ads"] = res
            except Exception as e:
                out["google_ads"] = {"error": str(e)[:300]}
    rel = (blk.get("csv") or {}).get("file") if isinstance(blk.get("csv"), dict) else None
    df, problems = read_csv_spend(root, rel or CSV_FILE)
    if not df.empty or problems or (root / (rel or CSV_FILE)).exists():
        out["csv"] = {"file": rel or CSV_FILE, "rows": len(df), "channels": sorted(df.channel.unique().tolist()),
                      "newest": df.date.max() if not df.empty else None, "problems": problems}
    return out


def spend_rows(root: Path) -> pd.DataFrame:
    """Every non-Meta spend row from the landing files: the API file wins over the CSV for a day and channel it has."""
    root = Path(root)
    blk = {}
    try:
        blk = connections.load(root).get("ad_channels") or {}
    except Exception:
        blk = {}
    rel = (blk.get("csv") or {}).get("file") if isinstance(blk.get("csv"), dict) else None
    csv, _ = read_csv_spend(root, rel or CSV_FILE)
    api = read(root / GOOGLE_FILE)
    if api is not None and not api.empty:
        for c in ("spend", "clicks", "conversions", "conversion_value"):
            api[c] = pd.to_numeric(api[c], errors="coerce").fillna(0)
        have = set(zip(api.date, api.channel))
        csv = csv[[(d, c) not in have for d, c in zip(csv.date, csv.channel)]]
        csv = pd.concat([csv, api[SPEND_COLUMNS]], ignore_index=True)
    return csv.reset_index(drop=True)


# ------------------------------------------------------------------ setup checklists (Channels mix screen, Sources)

GOOGLE_STEPS = [
    "In Google Ads, open Tools > API Center and copy the developer token (Basic access is enough; Explorer access works for your own account).",
    "In Google Cloud, make an OAuth client of type Desktop app and turn on the Google Ads API for that project.",
    "Make a refresh token once with that client and the scope https://www.googleapis.com/auth/adwords (Google's own "
    "generate_user_credentials example does it). Sign in with a Google user that can read the ad account.",
    "Put GOOGLE_ADS_DEVELOPER_TOKEN, GOOGLE_ADS_CLIENT_ID, GOOGLE_ADS_CLIENT_SECRET and GOOGLE_ADS_REFRESH_TOKEN in the brand's .env "
    "(and GOOGLE_ADS_LOGIN_CUSTOMER_ID if you reach the account through a manager account).",
    "In connections.yaml add ad_channels: google_ads: {route: api, customer_id: \"123-456-7890\"}.",
    "Run the sync. It reads spend, clicks and conversions per campaign and day. It never changes anything in Google Ads.",
]
GOOGLE_CSV_STEPS = [
    "In Google Ads, open Campaigns, pick the dates, segment by Day, and download the report as CSV.",
    "Keep the columns Day, Cost, Clicks, Conversions and Conv. value, and add a column channel with google_ads on every row.",
    "Save it as inputs/channel_spend.csv (or add the rows to it). Each sync reads the newest version.",
]
CSV_STEPS = [
    "Make inputs/channel_spend.csv with the columns date, channel, spend, clicks, conversions, conversion_value.",
    "One row per day and channel: tiktok, snap, affiliate, influencer, or any other name. Clicks and conversions can be 0.",
    "For an influencer or affiliate paid once, put the fee on the day the post went live.",
    "Do not add Meta rows: Meta's spend comes from Meta itself.",
]


def setup(root: Path) -> list[dict]:
    """One entry per non-Meta spend source: whether it is set up, what is done and what is left."""
    root = Path(root)
    try:
        blk = config(root)
    except Exception as e:
        blk, err = {}, str(e)
    else:
        err = None
    keys = connections.env(root)
    spend = spend_rows(root)
    out = []
    g = blk.get("google_ads") if isinstance(blk.get("google_ads"), dict) else None
    g_rows = spend[spend.channel.eq("google_ads")] if not spend.empty else spend
    g_route = (g or {}).get("route", "api") if g else None
    if g_route == "csv":
        steps = [{"text": s, "done": not g_rows.empty} for s in GOOGLE_CSV_STEPS]
    else:
        env_ok = {k: bool(keys.get(k)) for k in GOOGLE_ENV}
        steps = [{"text": GOOGLE_STEPS[0], "done": env_ok["GOOGLE_ADS_DEVELOPER_TOKEN"]},
                 {"text": GOOGLE_STEPS[1], "done": env_ok["GOOGLE_ADS_CLIENT_ID"] and env_ok["GOOGLE_ADS_CLIENT_SECRET"]},
                 {"text": GOOGLE_STEPS[2], "done": env_ok["GOOGLE_ADS_REFRESH_TOKEN"]},
                 {"text": GOOGLE_STEPS[3], "done": all(env_ok.values())},
                 {"text": GOOGLE_STEPS[4], "done": bool(g and g.get("customer_id"))},
                 {"text": GOOGLE_STEPS[5], "done": not g_rows.empty}]
    out.append({"id": "google_ads", "label": "Google Ads", "kind": "spend",
                "route": g_route or "not set", "connected": not g_rows.empty,
                "configured": g is not None, "rows": len(g_rows), "newest": g_rows.date.max() if not g_rows.empty else None,
                "env": [{"name": k, "set": bool(keys.get(k))} for k in (GOOGLE_ENV + GOOGLE_ENV_OPTIONAL)] if g_route != "csv" else [],
                "steps": steps, "alt_steps": GOOGLE_CSV_STEPS if g_route != "csv" else [], "error": err})
    other = spend[~spend.channel.eq("google_ads")] if not spend.empty else spend
    rel = (blk.get("csv") or {}).get("file") if isinstance(blk.get("csv"), dict) else None
    _, problems = read_csv_spend(root, rel or CSV_FILE)
    out.append({"id": "channel_csv", "label": "Other channels (CSV)", "kind": "spend", "route": "csv",
                "connected": not other.empty, "configured": (root / (rel or CSV_FILE)).exists(),
                "rows": len(other), "newest": other.date.max() if not other.empty else None,
                "channels": sorted(other.channel.unique().tolist()) if not other.empty else [],
                "file": rel or CSV_FILE, "env": [], "problems": problems,
                "steps": [{"text": s, "done": i == 0 and (root / (rel or CSV_FILE)).exists() or (i > 0 and not other.empty)}
                          for i, s in enumerate(CSV_STEPS)]})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.connect.ad_channels")
    ap.add_argument("brand_folder")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.brand_folder)
    print(json.dumps(setup(root) if a.check else fetch(root), indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
