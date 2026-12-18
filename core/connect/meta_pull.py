"""Pull a brand's Meta ad account history into clients/<brand>/meta/, READ-ONLY.

    python -m core.connect.meta_pull <brand_folder> --account act_<id> [--since YYYY-MM-DD] [--until YYYY-MM-DD]
                                     [--refresh] [--dry-run] [--async] [--only step1,step2]

What it does
  1. Reads the token from env META_ACCESS_TOKEN or <brand_folder>/.env (never printed, never written to disk).
  2. Checks the token's permissions (GET /me/permissions and GET /debug_token) and REFUSES to run when the token holds
     any write scope (ads_management, business_management, pages_manage_*, ...). It also refuses when it cannot tell.
  3. Pulls structure, creatives, monthly/daily/breakdown insights, the activity log, audiences and pixel health into
     the CSV files named in agents/d2c-meta-media-buyer/data_contract.yaml, with the same headers as the pilot pull.
  4. Saves every Graph API response (token redacted) under meta/raw/<step>/ for audit, and writes meta/README.md.

Safety
  * Every request goes through GraphClient._send, which only allows GET to graph.facebook.com. The one exception is
    `--async`: then a POST to /act_<id>/insights is allowed, because that is how Meta starts an async insights report
    (it reads data and changes nothing in the account). Without --async the puller is GET-only.
  * The `method` query parameter (Graph's way to tunnel a POST through a GET) is refused.
  * The HTTP layer is injectable (`transport=`), so tests run against a mock and never touch the network.

Resumable: meta/.pull_state.json records each finished step for this account and window. A rerun skips finished
steps unless --refresh. A file that exists but was not written by this puller (e.g. a hand pull) is never overwritten
without --refresh.
"""

from __future__ import annotations

import argparse
import calendar
import csv
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Iterator, Protocol

from core.connect import meta_locale

API_VERSION = "v25.0"  # pinned; Meta supports each version for about two years. Bump deliberately, then rerun the tests.
GRAPH_HOST = "graph.facebook.com"
BASE_URL = f"https://{GRAPH_HOST}/{API_VERSION}"
INSIGHTS_RETENTION_MONTHS = 37  # Meta keeps insights for 37 months
BREAKDOWN_REACH_MONTHS = 13  # with breakdowns, reach/frequency only come back for about the last 13 months
PAGE_LIMIT = 500

# ----------------------------------------------------------------------------------------------- permissions

WRITE_SCOPES = {
    "ads_management", "business_management", "catalog_management", "pages_manage_ads", "pages_manage_metadata",
    "pages_manage_posts", "pages_manage_engagement", "pages_manage_cta", "pages_manage_instant_articles",
    "pages_messaging", "page_events", "instagram_content_publish", "instagram_manage_comments",
    "instagram_manage_messages", "whatsapp_business_management", "whatsapp_business_messaging", "publish_video",
    "publish_to_groups", "commerce_account_manage_orders", "manage_pages", "publish_pages", "publish_actions",
}
READ_ONLY_EXCEPTIONS = {"instagram_manage_insights"}  # named "manage" but only reads insights


def is_write_scope(p: str) -> bool:
    if p in READ_ONLY_EXCEPTIONS:
        return False
    return (p in WRITE_SCOPES or p.startswith(("pages_manage_", "publish_", "instagram_manage_", "commerce_account_manage"))
            or p.endswith("_management"))


REFUSAL_HELP = (
    "This puller only runs with a READ-ONLY token. Make one like this (full steps in docs/PERMISSIONS.md):\n"
    "  1. Meta Business Settings > Users > System users > Add: role Employee (not Admin).\n"
    "  2. Assign assets > Ad accounts > your account > 'View performance' only (plus your Pixel/dataset, view only).\n"
    "  3. Generate new token > pick your app > tick ONLY ads_read (add read_insights only if asked). Nothing else.\n"
    "  4. Put it in <brand>/.env as META_ACCESS_TOKEN=... (git ignores .env). Never paste it into chat or code.\n"
    "Then run this command again."
)


class ReadOnlyRefusal(RuntimeError):
    """The token can write, or we could not prove it cannot. The puller stops before any data call."""


# ----------------------------------------------------------------------------------------------- HTTP layer

@dataclass
class Response:
    status: int
    headers: dict
    body: dict


class Transport(Protocol):
    def __call__(self, method: str, url: str, params: dict, headers: dict) -> Response: ...


def urllib_transport(method: str, url: str, params: dict, headers: dict) -> Response:
    """Default transport (stdlib only). GET puts params in the query; the async-insights POST sends them as a form."""
    data = None
    if method == "GET":
        url = url + ("?" + urllib.parse.urlencode(params) if params else "")
    else:
        data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw, status, hdrs = r.read(), r.status, dict(r.headers)
    except urllib.error.HTTPError as e:
        raw, status, hdrs = e.read(), e.code, dict(e.headers or {})
    try:
        body = json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        body = {"error": {"message": "non-JSON response", "code": -1, "is_transient": True}}
    return Response(status, {k.lower(): v for k, v in hdrs.items()}, body)


class GraphError(RuntimeError):
    def __init__(self, err: dict, status: int):
        self.err, self.status = err or {}, status
        self.code, self.subcode = self.err.get("code"), self.err.get("error_subcode")
        super().__init__(f"Graph API error {self.code}/{self.subcode} (HTTP {status}): {self.err.get('message')}")


class DataTooLarge(GraphError):
    """Meta asked us to reduce the amount of data; the caller splits the request."""


class FieldError(GraphError):
    """A requested field is unknown in this API version; the caller drops optional fields and retries."""


RATE_LIMIT_CODES = {4, 17, 32, 613} | set(range(80000, 80015))
TOKEN_RE = re.compile(r"((?:access_token|input_token|appsecret_proof)=)[^&\"'\s]+")
SECRET_KEYS = {"access_token", "input_token", "appsecret_proof"}


def redact(x):
    if isinstance(x, dict):
        return {k: ("[REDACTED]" if k in SECRET_KEYS else redact(v)) for k, v in x.items()}
    if isinstance(x, list):
        return [redact(v) for v in x]
    if isinstance(x, str):
        return TOKEN_RE.sub(r"\1[REDACTED]", x)
    return x


class GraphClient:
    """All Graph traffic goes through _send. Read-only guard, backoff on rate limits, raw audit copies."""

    def __init__(self, token: str, transport: Transport | None = None, sleep: Callable[[float], None] = time.sleep,
                 raw_dir: Path | None = None, allow_async_post: bool = False, log: Callable[[str], None] = print,
                 max_retries: int = 6):
        self._token = token
        self.transport = transport or urllib_transport
        self.sleep = sleep
        self.raw_dir = raw_dir
        self.allow_async_post = allow_async_post
        self.log = log
        self.max_retries = max_retries
        self.step = "_misc"
        self.calls = 0
        self.usage_log: list[dict] = []
        self._seq: dict[str, int] = {}

    # -- guard
    def _check(self, method: str, url: str, params: dict) -> None:
        u = urllib.parse.urlparse(url)
        if u.scheme != "https" or u.netloc != GRAPH_HOST:
            raise PermissionError(f"refused: only https://{GRAPH_HOST} is allowed, not {u.scheme}://{u.netloc}")
        if any(k.lower() == "method" for k in params):
            raise PermissionError("refused: the 'method' parameter can turn a GET into a write")
        if method == "GET":
            return
        if method == "POST" and self.allow_async_post and re.fullmatch(rf"/{re.escape(API_VERSION)}/act_\d+/insights", u.path):
            return
        raise PermissionError(f"refused: {method} {u.path} (this puller is read-only)")

    # -- raw audit copy
    def _save_raw(self, method, url, params, resp: Response) -> None:
        if self.raw_dir is None:
            return
        d = self.raw_dir / self.step
        d.mkdir(parents=True, exist_ok=True)
        n = self._seq.get(self.step, 0) + 1
        self._seq[self.step] = n
        usage = {k: resp.headers.get(k) for k in ("x-business-use-case-usage", "x-ad-account-usage", "x-app-usage",
                                                   "x-fb-ads-insights-throttle") if resp.headers.get(k)}
        rec = {"method": method, "path": urllib.parse.urlparse(url).path, "params": redact(params), "status": resp.status,
               "usage_headers": usage, "body": redact(resp.body)}
        (d / f"{n:04d}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")

    # -- rate limits
    def _usage_wait(self, headers: dict) -> float:
        pct, regain = 0.0, 0.0
        for k in ("x-business-use-case-usage", "x-ad-account-usage", "x-app-usage", "x-fb-ads-insights-throttle"):
            v = headers.get(k)
            if not v:
                continue
            try:
                j = json.loads(v)
            except ValueError:
                continue
            items = []
            if k == "x-business-use-case-usage":
                for lst in j.values():
                    items += lst if isinstance(lst, list) else []
            else:
                items = [j]
            for it in items:
                for f in ("call_count", "total_cputime", "total_time", "acc_id_util_pct", "app_id_util_pct"):
                    try:
                        pct = max(pct, float(it.get(f) or 0))
                    except (TypeError, ValueError):
                        pass
                try:
                    regain = max(regain, float(it.get("estimated_time_to_regain_access") or 0))
                except (TypeError, ValueError):
                    pass
        if pct or regain:
            self.usage_log.append({"step": self.step, "max_pct": pct, "regain_min": regain})
        if regain > 0:
            return regain * 60
        if pct >= 95:
            return 300
        if pct >= 85:
            return 60
        if pct >= 75:
            return 10
        return 0

    def _send(self, method: str, url: str, params: dict) -> dict:
        self._check(method, url, params)
        headers = {"Authorization": f"Bearer {self._token}", "User-Agent": "aib-meta-pull/1"}
        attempt = 0
        while True:
            self.calls += 1
            resp = self.transport(method, url, dict(params), headers)
            self._save_raw(method, url, params, resp)
            wait = self._usage_wait(resp.headers)
            err = resp.body.get("error") if isinstance(resp.body, dict) else None
            if not err and resp.status < 400:
                if wait:
                    self.log(f"  rate-limit headers say slow down; waiting {wait:.0f}s")
                    self.sleep(wait)
                return resp.body
            err = err or {"message": f"HTTP {resp.status}", "code": -1}
            code, msg = err.get("code"), str(err.get("message", ""))
            if "reduce the amount of data" in msg.lower() or err.get("error_subcode") == 1504018:
                raise DataTooLarge(err, resp.status)
            if code == 100 and re.search(r"field|param", msg, re.I) and not re.search(r"37 months|time_range|date", msg, re.I):
                raise FieldError(err, resp.status)
            limited = code in RATE_LIMIT_CODES or err.get("error_subcode") in (2446079, 1487742)
            transient = err.get("is_transient") or code in (1, 2, -1) or resp.status >= 500
            if (limited or transient) and attempt < self.max_retries:
                attempt += 1
                backoff = max(wait, min(30 * 2 ** attempt, 900) if limited else min(5 * 2 ** attempt, 120))
                self.log(f"  {'rate limited' if limited else 'transient error'} ({code}); retry {attempt} in {backoff:.0f}s")
                self.sleep(backoff)
                continue
            if code in (1, 2) and attempt >= self.max_retries:
                raise DataTooLarge(err, resp.status)  # repeated unknown errors on big reads: let the caller split
            raise GraphError(err, resp.status)

    # -- public
    def get(self, path: str, params: dict | None = None) -> dict:
        return self._send("GET", f"{BASE_URL}/{path.lstrip('/')}", params or {})

    def post_async_insights(self, act: str, params: dict) -> dict:
        return self._send("POST", f"{BASE_URL}/{act}/insights", params)

    def paged(self, path: str, params: dict | None = None) -> Iterator[dict]:
        p = {"limit": PAGE_LIMIT, **(params or {})}
        url = f"{BASE_URL}/{path.lstrip('/')}"
        while True:
            body = self._send("GET", url, p)
            yield from body.get("data", []) or []
            nxt = (body.get("paging") or {}).get("next")
            if not nxt:
                return
            u = urllib.parse.urlparse(nxt)
            q = dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
            for k in SECRET_KEYS:
                q.pop(k, None)  # the token travels in the Authorization header only
            url, p = f"{u.scheme}://{u.netloc}{u.path}", q


# ----------------------------------------------------------------------------------------------- token

def load_token(brand: Path) -> tuple[str | None, str]:
    """Returns (token, where). The token is never printed or logged."""
    if os.environ.get("META_ACCESS_TOKEN"):
        return os.environ["META_ACCESS_TOKEN"].strip(), "env META_ACCESS_TOKEN"
    env = brand / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("META_ACCESS_TOKEN="):
                v = line.split("=", 1)[1].strip().strip('"').strip("'")
                if v:
                    return v, f"{env.name} in the brand folder"
    return None, "not found"


def check_token(client: GraphClient, token: str) -> dict:
    """Fail closed: any write scope, no ads_read, or no way to read the scopes -> ReadOnlyRefusal."""
    client.step = "_token_check"
    granted, info, errors = set(), {}, []
    try:
        for p in client.paged("me/permissions"):
            if p.get("status") == "granted":
                granted.add(p.get("permission"))
    except GraphError as e:
        errors.append(str(e))
    try:
        d = client.get("debug_token", {"input_token": token}).get("data", {}) or {}
        if d.get("is_valid") is False:
            raise ReadOnlyRefusal("The token is not valid (expired or revoked). Make a new read-only token.\n" + REFUSAL_HELP)
        granted |= set(d.get("scopes") or [])
        info = {"type": d.get("type"), "expires_at": d.get("expires_at"), "data_access_expires_at": d.get("data_access_expires_at")}
    except GraphError as e:
        errors.append(str(e))
    if not granted:
        raise ReadOnlyRefusal("Could not read this token's permissions, so the puller will not run (it fails closed).\n"
                              + "; ".join(errors) + "\n" + REFUSAL_HELP)
    writes = sorted(p for p in granted if is_write_scope(p))
    if writes:
        raise ReadOnlyRefusal(f"REFUSED: this token can change your Meta account ({', '.join(writes)}). "
                              "The agent pack only needs to read.\n" + REFUSAL_HELP)
    if "ads_read" not in granted:
        raise ReadOnlyRefusal("REFUSED: the token has no ads_read permission, so it cannot read the ad account.\n" + REFUSAL_HELP)
    exp = info.get("expires_at")
    info["expires"] = "never" if exp in (0, None) else datetime.fromtimestamp(int(exp), timezone.utc).strftime("%Y-%m-%d")
    info["scopes"] = sorted(granted)
    return info


# ----------------------------------------------------------------------------------------------- headers (data contract)

ID_CAMPAIGN = ["campaign_id", "campaign_name"]
BD_METRICS = ["spend", "impressions", "reach", "frequency", "link_clicks", "landing_page_views", "add_to_cart",
              "initiate_checkout", "purchases", "purchase_value", "roas", "cost_per_purchase", "video_3s_plays", "thruplays"]
MONTHLY_TAIL = ["spend", "impressions", "reach", "frequency", "clicks_all", "link_clicks", "outbound_clicks", "ctr_all_pct",
                "link_ctr_pct", "cpm", "cpc_all", "cost_per_link_click", "landing_page_views", "add_to_cart",
                "initiate_checkout", "purchases", "purchase_value", "website_purchases", "website_purchase_value",
                "purchase_roas", "results", "result_value"]
VIDEO_TAIL = ["thruplays", "video_p25", "video_p50", "video_p75", "video_p95", "video_p100", "video_avg_watch_time_s", "result_type"]
LIFETIME_TAIL = ["spend", "impressions", "link_clicks", "landing_page_views", "add_to_cart", "initiate_checkout", "purchases",
                 "purchase_value", "thruplays", "video_plays", "cost_per_3s_play", "video_3s_plays_derived", "roas",
                 "video_2s_continuous_plays"]
BREAKDOWNS = {"age_gender": (["age", "gender"], ["age", "gender"]),
              "placement": (["publisher_platform", "platform_position"], ["publisher_platform", "platform_position"]),
              "device": (["device_platform"], ["device_platform"]),
              "region": (["region"], ["region"])}

# Ad days also keep how far the plays got (25/50/75/100% of the video); blank when Meta sent none, never 0.
AD_DAY_DEPTH = ["video_p25", "video_p50", "video_p75", "video_p100"]
AD_DAY_DEPTH_FIELDS = ["video_p25_watched_actions", "video_p50_watched_actions", "video_p75_watched_actions",
                       "video_p100_watched_actions"]

HEADERS: dict[str, list[str]] = {
    "insights_campaign_monthly.csv": ["month", "date_start", "date_stop", *ID_CAMPAIGN, "objective", "attribution_setting",
                                      *MONTHLY_TAIL, "video_3s_plays", "video_plays", *VIDEO_TAIL],
    "insights_adset_monthly.csv": ["month", "date_start", "date_stop", *ID_CAMPAIGN, "adset_id", "adset_name", "attribution_setting",
                                   *MONTHLY_TAIL, "video_3s_plays", "video_plays", *VIDEO_TAIL],
    "insights_ad_monthly.csv": ["month", "date_start", "date_stop", *ID_CAMPAIGN, "adset_id", "adset_name", "ad_id", "ad_name",
                                "creative_id", "attribution_setting", *MONTHLY_TAIL, "video_plays", "video_2s_continuous_plays",
                                *VIDEO_TAIL],
    "insights_account_daily.csv": ["date_start", "date_stop", "month", *BD_METRICS],
    "insights_campaign_daily.csv": ["date_start", "date_stop", "month", *ID_CAMPAIGN, *BD_METRICS, "attribution_setting", "objective"],
    # Ad x day and campaign x placement x day: what the simulator replays below campaign level (the connector route
    # fills the same files, core/connect/meta_mcp.py).
    "insights_ad_daily.csv": ["date_start", "date_stop", "month", "campaign_id", "adset_id", "adset_name", "ad_id", "ad_name",
                              *BD_METRICS, "video_plays", "video_avg_watch_time_s", *AD_DAY_DEPTH,
                              "attribution_setting"],
    "insights_campaign_daily_by_placement.csv": ["date_start", "date_stop", "month", *ID_CAMPAIGN, "publisher_platform",
                                                 "platform_position", *BD_METRICS, "attribution_setting"],
    "insights_ad_monthly_by_age_gender.csv": ["date_start", "date_stop", "month", "campaign_id", "adset_id", "ad_id", "ad_name",
                                              "age", "gender", *BD_METRICS, "attribution_setting"],
    "insights_ad_lifetime_by_age_gender.csv": ["ad_id", "ad_name", "adset_id", "campaign_id", "age", "gender", *LIFETIME_TAIL],
    "insights_ad_lifetime_by_placement.csv": ["ad_id", "ad_name", "adset_id", "campaign_id", "publisher_platform",
                                              "platform_position", *LIFETIME_TAIL],
    "activity_log.csv": ["datetime_ist", "event_type", "actor_id", "actor_name", "application_name", "object_id", "object_name",
                         "campaign_id", "change_type", "old_value", "new_value", "extra_data"],
    "audiences.csv": ["audience_id", "name", "subtype", "delivery_status", "approx_size_lower", "approx_size_upper",
                      "retention_days", "time_created", "rule_summary", "adsets_including_n",
                      "adsets_including_lifetime_spend_inr", "adsets_including_active_n", "adsets_including",
                      "adsets_excluding_n", "adsets_excluding"],
    "creatives.csv": ["ad_id", "ad_name", "adset_id", "campaign_id", "campaign_name", "creative_id", "creative_name",
                      "creative_found", "object_type", "format", "asset_optimization_type", "ad_formats", "placement_customized",
                      "n_primary_texts", "primary_text", "n_headlines", "headline", "description", "cta", "destination_url",
                      "carousel_card_urls", "display_link", "url_tags", "n_images", "n_videos", "n_carousel_cards", "video_ids",
                      "video_lengths_s", "thumbnail_url", "image_url", "image_hash", "product_set_id", "image_template_id",
                      "advantage_plus_creative_enhancements", "advantage_plus_creative_on", "page_id", "instagram_user_id",
                      "effective_object_story_id", "effective_instagram_media_id", "source_instagram_media_id",
                      "creative_status", "child_attachments_json", "asset_feed_spec_json"],
}
for _bd, (_cols, _) in BREAKDOWNS.items():
    HEADERS[f"insights_account_monthly_by_{_bd}.csv"] = ["date_start", "date_stop", "month", *_cols, *BD_METRICS]
    HEADERS[f"insights_campaign_monthly_by_{_bd}.csv"] = ["date_start", "date_stop", "month", *ID_CAMPAIGN, *_cols, *BD_METRICS,
                                                         "attribution_setting"]
# Age, gender and device by DAY (PRD 25): short look-backs (14 or 30 days) read exact days instead of prorated months.
# Kept for the last DAILY_BD_DAYS days only (rows grow with every day x campaign x segment).
DAILY_BD = ("age_gender", "device")
DAILY_BD_DAYS = 92
for _bd in DAILY_BD:
    HEADERS[f"insights_account_daily_by_{_bd}.csv"] = HEADERS[f"insights_account_monthly_by_{_bd}.csv"]
    HEADERS[f"insights_campaign_daily_by_{_bd}.csv"] = HEADERS[f"insights_campaign_monthly_by_{_bd}.csv"]

TARGETING_COLS = ["age_min", "age_max", "age_range_suggestion", "genders", "geo_countries", "geo_regions", "geo_cities",
                  "geo_other", "geo_location_types", "excluded_geo", "advantage_audience", "targeting_automation",
                  "custom_audiences", "n_custom_audiences", "lookalike_audiences", "excluded_custom_audiences",
                  "detailed_targeting", "detailed_exclusions", "targeting_relaxation_types", "locales", "placements_mode",
                  "publisher_platforms", "facebook_positions", "instagram_positions", "messenger_positions",
                  "audience_network_positions", "threads_positions", "device_platforms", "effective_publisher_platforms",
                  "effective_facebook_positions", "effective_instagram_positions", "effective_device_platforms", "targeting_json"]


def spend_col(since: date, until: date) -> str:
    return f"spend_{since:%Y_%m_%d}_to_{until:%Y_%m_%d}"


def structure_headers(since: date, until: date) -> dict[str, list[str]]:
    s = spend_col(since, until)
    return {
        "campaigns.csv": ["campaign_id", "campaign_name", "objective", "status", "effective_status", "buying_type",
                          "smart_promotion_type", "budget_level", "daily_budget", "lifetime_budget", "spend_cap",
                          "budget_remaining", "bid_strategy", "pacing_type", "attribution_setting", "product_catalog_id",
                          "promoted_object", "special_ad_category_country", "created_time", "start_time", "stop_time",
                          "updated_time", s, "n_adsets", "adset_optimization_goals", "adset_conversion_events",
                          "adset_attribution_settings", "n_ads"],
        "adsets.csv": ["adset_id", "adset_name", "campaign_id", "campaign_name", "status", "effective_status",
                       "optimization_goal", "billing_event", "bid_strategy", "bid_amount", "bid_constraints", "daily_budget",
                       "lifetime_budget", "daily_min_spend_target", "daily_spend_cap", "budget_remaining", "pacing_type",
                       "attribution_setting", "attribution_spec", "conversion_event", "pixel_id", "pixel_rule",
                       "product_set_id", "promoted_object", "destination_type", "is_dynamic_creative",
                       "frequency_control_specs", "created_time", "start_time", "end_time", "updated_time", s,
                       *TARGETING_COLS, "n_ads", "budget_level", "objective"],
        "ads.csv": ["ad_id", "ad_name", "adset_id", "adset_name", "campaign_id", "campaign_name", "status", "effective_status",
                    "creative_id", "objective", "attribution_setting", "conversion_domain", "bid_amount", "image_template_id",
                    "created_time", "updated_time", s],
    }


# ----------------------------------------------------------------------------------------------- Graph fields

ALL_STATUSES = ["ACTIVE", "PAUSED", "ARCHIVED", "DELETED", "IN_PROCESS", "WITH_ISSUES", "CAMPAIGN_PAUSED", "ADSET_PAUSED",
                "PENDING_REVIEW", "DISAPPROVED", "PREAPPROVED", "PENDING_BILLING_INFO"]
CAMPAIGN_FIELDS = ["id", "name", "objective", "status", "effective_status", "buying_type", "smart_promotion_type", "daily_budget",
                   "lifetime_budget", "spend_cap", "budget_remaining", "bid_strategy", "pacing_type", "promoted_object",
                   "special_ad_category_country", "created_time", "start_time", "stop_time", "updated_time"]
ADSET_FIELDS = ["id", "name", "campaign_id", "campaign{name,objective}", "status", "effective_status", "optimization_goal",
                "billing_event", "bid_strategy", "bid_amount", "bid_constraints", "daily_budget", "lifetime_budget",
                "daily_min_spend_target", "daily_spend_cap", "budget_remaining", "pacing_type", "attribution_spec",
                "promoted_object", "destination_type", "is_dynamic_creative", "frequency_control_specs", "created_time",
                "start_time", "end_time", "updated_time", "targeting"]
AD_FIELDS = ["id", "name", "adset_id", "adset{name}", "campaign_id", "campaign{name,objective}", "status", "effective_status",
             "creative{id}", "conversion_domain", "bid_amount", "created_time", "updated_time"]
CREATIVE_FIELDS = ["id", "name", "status", "object_type", "body", "title", "link_url", "call_to_action_type", "image_url",
                   "image_hash", "thumbnail_url", "video_id", "url_tags", "product_set_id", "effective_object_story_id",
                   "object_story_spec", "asset_feed_spec", "instagram_user_id", "effective_instagram_media_id",
                   "source_instagram_media_id", "degrees_of_freedom_spec"]
CREATIVE_OPTIONAL = {"instagram_user_id", "effective_instagram_media_id", "source_instagram_media_id", "degrees_of_freedom_spec",
                     "product_set_id", "url_tags"}
AUDIENCE_FIELDS = ["id", "name", "subtype", "delivery_status", "approximate_count_lower_bound", "approximate_count_upper_bound",
                   "retention_days", "time_created", "rule", "lookalike_spec"]
AUDIENCE_OPTIONAL = {"approximate_count_lower_bound", "approximate_count_upper_bound", "lookalike_spec", "rule", "retention_days"}
ACTIVITY_FIELDS = ["event_time", "event_type", "translated_event_type", "actor_id", "actor_name", "application_id",
                   "application_name", "object_id", "object_name", "object_type", "extra_data", "date_time_in_timezone"]

FULL_METRICS = ["spend", "impressions", "reach", "frequency", "clicks", "inline_link_clicks", "outbound_clicks", "ctr", "website_ctr",
                "cpm", "cpc", "cost_per_inline_link_click", "actions", "action_values", "purchase_roas", "cost_per_action_type",
                "video_play_actions", "video_continuous_2_sec_watched_actions", "video_thruplay_watched_actions",
                "video_p25_watched_actions", "video_p50_watched_actions", "video_p75_watched_actions",
                "video_p95_watched_actions", "video_p100_watched_actions", "video_avg_time_watched_actions",
                "attribution_setting", "results", "result_values"]
LIGHT_METRICS = ["spend", "impressions", "inline_link_clicks", "actions", "action_values", "cost_per_action_type",
                 "video_thruplay_watched_actions", "video_play_actions", "video_continuous_2_sec_watched_actions"]
INSIGHT_OPTIONAL = {"results", "result_values", "attribution_setting", "website_ctr", "purchase_roas",
                    "video_continuous_2_sec_watched_actions", "video_avg_time_watched_actions", "objective"}
LEVEL_IDS = {"account": [], "campaign": ["campaign_id", "campaign_name", "objective"],
             "adset": ["campaign_id", "campaign_name", "adset_id", "adset_name"],
             "ad": ["campaign_id", "campaign_name", "adset_id", "adset_name", "ad_id", "ad_name"]}

ZERO_DECIMAL = {"CLP", "COP", "CRC", "HUF", "ISK", "IDR", "JPY", "KRW", "PYG", "TWD", "VND"}  # Meta currency offset 1


# ----------------------------------------------------------------------------------------------- small helpers

def months_back(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def month_start(d: date) -> date:
    return d.replace(day=1)


def month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def month_chunks(since: date, until: date, n_months: int) -> list[tuple[date, date]]:
    out, s = [], since
    while s <= until:
        e = min(month_end(months_back(month_start(s), -(n_months - 1))), until)
        out.append((s, e))
        s = e + timedelta(days=1)
    return out


def split_range(s: date, e: date, daily: bool) -> list[tuple[date, date]] | None:
    """Halve a range: on month boundaries for monthly data, on days for daily data. None if it cannot shrink."""
    months = month_chunks(s, e, 1)
    if len(months) > 1:
        mid = months[len(months) // 2 - 1][1]
        return [(s, mid), (mid + timedelta(days=1), e)]
    if daily and e > s:
        mid = s + timedelta(days=(e - s).days // 2)
        return [(s, mid), (mid + timedelta(days=1), e)]
    return None


def lst(x) -> list:
    if x is None:
        return []
    if isinstance(x, dict) and x and all(str(k).isdigit() for k in x):
        return [x[k] for k in sorted(x, key=int)]
    return x if isinstance(x, list) else [x]


def num(v):
    if v is None or v == "":
        return None
    if isinstance(v, dict):
        if "values" in v:
            for w in v["values"] or []:
                if "default" in (w.get("attribution_windows") or ["default"]):
                    return num(w.get("value"))
            return None
        return num(v.get("value"))
    if isinstance(v, list):
        return num(v[0]) if v else None
    try:
        return float(str(v).strip().rstrip("%").replace(",", ""))
    except ValueError:
        return None


def js(x):
    return None if x in (None, {}, [], "") else json.dumps(x, ensure_ascii=False, sort_keys=True)


def action(row: dict, key: str, types: list[str]):
    """Value of the first matching action_type in row[key]. Blank if the list is absent, 0 if present without the type."""
    if key not in row:
        return None
    items = {a.get("action_type"): a.get("value") for a in lst(row.get(key)) if isinstance(a, dict)}
    for t in types:
        if t in items:
            return num(items[t])
    return 0.0


def div(a, b):
    return round(a / b, 4) if a is not None and b else None


def fmt(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, float):
        if v != v:
            return ""
        return str(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(round(v, 6))
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    return str(v)


def write_csv(path: Path, header: list[str], rows: Iterable[dict]) -> int:
    tmp = path.with_suffix(path.suffix + ".tmp")
    n = 0
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow([fmt(r.get(c)) for c in header])
            n += 1
    os.replace(tmp, path)
    return n


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def fnum(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


# ----------------------------------------------------------------------------------------------- metric mapping

def metrics(r: dict) -> dict:
    """One Graph insights row -> every metric column the contract files use (each file picks its own)."""
    m = {
        "spend": num(r.get("spend")), "impressions": num(r.get("impressions")), "reach": num(r.get("reach")),
        "frequency": num(r.get("frequency")), "clicks_all": num(r.get("clicks")),
        "link_clicks": (action(r, "actions", ["link_click"]) if "actions" in r else None) or num(r.get("inline_link_clicks"))
        or (0.0 if "actions" in r else None),
        "outbound_clicks": action(r, "outbound_clicks", ["outbound_click"]),
        "ctr_all_pct": num(r.get("ctr")), "link_ctr_pct": action(r, "website_ctr", ["link_click"]),
        "cpm": num(r.get("cpm")), "cpc_all": num(r.get("cpc")), "cost_per_link_click": num(r.get("cost_per_inline_link_click")),
        "landing_page_views": action(r, "actions", ["landing_page_view", "omni_landing_page_view"]),
        "add_to_cart": action(r, "actions", ["omni_add_to_cart", "add_to_cart", "offsite_conversion.fb_pixel_add_to_cart"]),
        "initiate_checkout": action(r, "actions", ["omni_initiated_checkout", "initiate_checkout",
                                                   "offsite_conversion.fb_pixel_initiate_checkout"]),
        "purchases": action(r, "actions", ["omni_purchase", "purchase", "offsite_conversion.fb_pixel_purchase"]),
        "purchase_value": action(r, "action_values", ["omni_purchase", "purchase", "offsite_conversion.fb_pixel_purchase"]),
        "website_purchases": action(r, "actions", ["offsite_conversion.fb_pixel_purchase"]),
        "website_purchase_value": action(r, "action_values", ["offsite_conversion.fb_pixel_purchase"]),
        "purchase_roas": action(r, "purchase_roas", ["omni_purchase", "purchase"]),
        "video_3s_plays": action(r, "actions", ["video_view"]),
        "video_plays": action(r, "video_play_actions", ["video_view"]),
        "video_2s_continuous_plays": action(r, "video_continuous_2_sec_watched_actions", ["video_view"]),
        "thruplays": action(r, "video_thruplay_watched_actions", ["video_view"]),
        "video_avg_watch_time_s": action(r, "video_avg_time_watched_actions", ["video_view"]),
        "cost_per_3s_play": action(r, "cost_per_action_type", ["video_view"]) or None,
        "attribution_setting": r.get("attribution_setting"),
    }
    for p in (25, 50, 75, 95, 100):
        m[f"video_p{p}"] = action(r, f"video_p{p}_watched_actions", ["video_view"])
    res = lst(r.get("results"))
    if res:
        m["results"] = num(res[0])
        m["result_type"] = res[0].get("indicator") if isinstance(res[0], dict) else None
    rv = lst(r.get("result_values"))
    if rv:
        m["result_value"] = num(rv[0])
    m["roas"] = div(m["purchase_value"], m["spend"])
    m["cost_per_purchase"] = div(m["spend"], m["purchases"])
    if m["video_3s_plays"] is not None and "actions" in r and m["video_3s_plays"]:
        m["video_3s_plays_derived"] = m["video_3s_plays"]
    elif m["cost_per_3s_play"]:
        m["video_3s_plays_derived"] = round(m["spend"] / m["cost_per_3s_play"]) if m["spend"] else None
    return m


def has_delivery(m: dict) -> bool:
    return bool(m.get("spend") or m.get("impressions") or m.get("purchases") or m.get("purchase_value"))


# ----------------------------------------------------------------------------------------------- the puller

@dataclass
class Step:
    name: str
    output: str  # file under meta/ (or raw/_entities.json for objects)
    what: str
    endpoint: str
    detail: str
    run: Callable[[], int] = field(repr=False, default=None)


class MetaPuller:
    def __init__(self, brand: Path, account: str, since: date | None = None, until: date | None = None,
                 refresh: bool = False, use_async: bool = False, transport: Transport | None = None,
                 sleep: Callable[[float], None] = time.sleep, log: Callable[[str], None] = print,
                 token: str | None = None, today: date | None = None, only: list[str] | None = None):
        if not re.fullmatch(r"act_\d+", account or ""):
            raise ValueError("--account must look like act_1234567890")
        self.brand = Path(brand).resolve()
        self.meta = self.brand / "meta"
        self.raw = self.meta / "raw"
        self.account = account
        self.log = log
        self.refresh = refresh
        self.use_async = use_async
        self.only = set(only or [])
        today = today or datetime.now(timezone.utc).date()
        limit = months_back(today, INSIGHTS_RETENTION_MONTHS)
        self.until = until or (today - timedelta(days=1))
        self.since = since or limit
        if self.since < limit:
            log(f"note: Meta keeps insights for {INSIGHTS_RETENTION_MONTHS} months; moving --since from {self.since} to {limit}")
            self.since = limit
        if self.since > self.until:
            raise ValueError(f"--since {self.since} is after --until {self.until}")
        self.today = today
        self._transport, self._sleep, self._token = transport, sleep, token
        self.client: GraphClient | None = None
        self.notes: list[str] = []
        self.acct: dict = {}
        self.state: dict = {}
        self.steps = self._plan()

    # ------------------------------------------------------------------ plan

    def _plan(self) -> list[Step]:
        win = f"{self.since} to {self.until}"
        ins = f"GET /{self.account}/insights" + (" (async: POST report run, then GET results)" if self.use_async else "")
        S = []

        def add(name, output, what, endpoint, detail, fn):
            S.append(Step(name, output, what, endpoint, detail, fn))

        add("objects", "raw/_entities.json", "campaigns, ad sets and ads (all statuses)",
            f"GET /{self.account}/campaigns, /adsets, /ads", f"fields: campaigns {len(CAMPAIGN_FIELDS)}, ad sets {len(ADSET_FIELDS)} "
            f"(incl. targeting), ads {len(AD_FIELDS)}; effective_status = all", self._step_objects)
        lvl = {"campaign": 12, "adset": 6, "ad": 3}
        for level in ("campaign", "adset", "ad"):
            add(f"insights_{level}_monthly", f"insights_{level}_monthly.csv", f"{level} x month", ins,
                f"level={level}, time_increment=monthly, {win}, fields: {', '.join(FULL_METRICS)}; "
                f"use_unified_attribution_setting=true (each ad set's own window)",
                lambda level=level: self._step_monthly(level, lvl[level]))
        add("insights_campaign_daily", "insights_campaign_daily.csv", "campaign x day", ins,
            f"level=campaign, time_increment=1, {win}", lambda: self._step_daily("campaign"))
        add("insights_account_daily", "insights_account_daily.csv", "account x day", ins,
            f"level=account, time_increment=1, {win}", lambda: self._step_daily("account"))
        add("insights_ad_daily", "insights_ad_daily.csv", "ad x day", ins,
            f"level=ad, time_increment=1, {win}, in one-month chunks", lambda: self._step_daily("ad"))
        add("insights_campaign_daily_by_placement", "insights_campaign_daily_by_placement.csv", "campaign x placement x day", ins,
            f"level=campaign, breakdowns=publisher_platform,platform_position, time_increment=1, {win}",
            self._step_daily_placement)
        for bd, (cols, api_bd) in BREAKDOWNS.items():
            for level, months in (("account", 12), ("campaign", 6)):
                add(f"insights_{level}_monthly_by_{bd}", f"insights_{level}_monthly_by_{bd}.csv", f"{level} x month x {bd}", ins,
                    f"level={level}, breakdowns={','.join(api_bd)}, monthly, {win}; reach/frequency from a second query over "
                    f"the last {BREAKDOWN_REACH_MONTHS} months only",
                    lambda level=level, bd=bd, months=months: self._step_breakdown(level, bd, months))
        for bd in DAILY_BD:
            for level in ("account", "campaign"):
                add(f"insights_{level}_daily_by_{bd}", f"insights_{level}_daily_by_{bd}.csv", f"{level} x day x {bd}", ins,
                    f"level={level}, breakdowns={','.join(BREAKDOWNS[bd][1])}, time_increment=1, last {DAILY_BD_DAYS} days",
                    lambda level=level, bd=bd: self._step_daily_breakdown(level, bd))
        add("ad_rankings", "ad_rankings.csv", "Meta's three ad rankings, last 7 days (one snapshot a day)", ins,
            "level=ad, fields: quality_ranking, engagement_rate_ranking, conversion_rate_ranking; Meta keeps no history, "
            "so each run adds one dated snapshot", self._step_ad_rankings)
        add("insights_ad_monthly_by_age_gender", "insights_ad_monthly_by_age_gender.csv", "ad x month x age x gender", ins,
            f"level=ad, breakdowns=age,gender, monthly, {win}, no reach", self._step_ad_monthly_age_gender)
        for bd in ("age_gender", "placement"):
            add(f"insights_ad_lifetime_by_{bd}", f"insights_ad_lifetime_by_{bd}.csv", f"ad x {bd}, whole window", ins,
                f"level=ad, breakdowns={','.join(BREAKDOWNS[bd][1])}, time_increment=all_days, {win}, ads with spend in "
                "chunks of 100 ids", lambda bd=bd: self._step_ad_lifetime(bd))
        add("creatives", "creatives.csv", "one row per ad: copy, format, media", f"GET /{self.account}/adcreatives, /advideos",
            f"fields: {', '.join(CREATIVE_FIELDS)}; video length by id", self._step_creatives)
        add("structure", "campaigns.csv", "campaigns.csv, adsets.csv, ads.csv with window spend", "(no call; built from objects "
            "and monthly insights)", f"spend column {spend_col(self.since, self.until)}", self._step_structure)
        add("activity_log", "activity_log.csv", "every change event Meta returns (about 2 years)",
            f"GET /{self.account}/activities", f"fields: {', '.join(ACTIVITY_FIELDS)}; since {self.since} in 90-day windows",
            self._step_activity)
        add("audiences", "audiences.csv", "custom and lookalike audiences, with ad set usage", f"GET /{self.account}/customaudiences",
            f"fields: {', '.join(AUDIENCE_FIELDS)}", self._step_audiences)
        add("signal", "signal.json", "pixel/dataset health (best effort)", "GET /<pixel_id>, /<pixel_id>/stats, /dataset_quality",
            "pixel from ad sets' promoted_object; last 27 days; event match quality", self._step_signal)
        if self.only:
            S = [s for s in S if s.name in self.only]
        return S

    def plan_text(self) -> str:
        tok, where = (self._token, "given") if self._token else load_token(self.brand)
        L = ["Meta pull plan (dry run: nothing is called)",
             f"  account      {self.account}",
             f"  folder       {self.meta}",
             f"  API          {BASE_URL} (GET only{'; async insights POST allowed' if self.use_async else ''})",
             f"  window       {self.since} to {self.until} (Meta keeps {INSIGHTS_RETENTION_MONTHS} months of insights)",
             "  attribution  each ad set's own setting (use_unified_attribution_setting=true); omni and website purchases",
             f"  token        {'found (' + where + ')' if tok else 'NOT FOUND: set META_ACCESS_TOKEN in the brand .env'}",
             "  first call   GET /me/permissions and /debug_token: refuse if any write scope, require ads_read",
             f"  raw copies   {self.raw}/<step>/NNNN.json (token redacted)", "", "steps:"]
        state = self.state = self._load_state()
        for s in self.steps:
            done = ("done, skip" if self._is_done(s, state) else
                    "exists, not written by this puller: kept unless --refresh" if self._foreign(s) and not self.refresh else "pull")
            L.append(f"  - {s.name:<38} -> {s.output:<44} [{done}]\n      {s.endpoint}\n      {s.detail}")
        return "\n".join(L)

    # ------------------------------------------------------------------ state

    def _state_path(self) -> Path:
        return self.meta / ".pull_state.json"

    def _load_state(self) -> dict:
        p = self._state_path()
        st = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        key = {"account": self.account, "since": str(self.since), "until": str(self.until), "api_version": API_VERSION}
        written = st.get("written", []) if st.get("account") == self.account else []
        if {k: st.get(k) for k in key} != key:  # new window or version: every step runs again
            st = {**key, "steps": {}}
        st["written"] = written  # files this puller wrote for this account, kept across windows
        return st

    def _save_state(self) -> None:
        self.meta.mkdir(parents=True, exist_ok=True)
        self._state_path().write_text(json.dumps(self.state, indent=1), encoding="utf-8")

    def _is_done(self, s: Step, state: dict) -> bool:
        return (not self.refresh) and s.name in state.get("steps", {}) and (self.meta / s.output).exists()

    def _foreign(self, s: Step) -> list[str]:
        """Files this step would write that exist but were not written by this puller."""
        mine = set(self.state.get("written", []))
        return [o for o in self._outputs(s) if (self.meta / o).exists() and o not in mine]

    @staticmethod
    def _outputs(s: Step) -> list[str]:
        return [s.output] if s.name != "structure" else ["campaigns.csv", "adsets.csv", "ads.csv"]

    # ------------------------------------------------------------------ run

    def run(self) -> dict:
        token = self._token or load_token(self.brand)[0]
        if not token:
            raise ReadOnlyRefusal("No token found. Put META_ACCESS_TOKEN=... in " + str(self.brand / ".env") + "\n" + REFUSAL_HELP)
        self.meta.mkdir(parents=True, exist_ok=True)
        self.client = GraphClient(token, self._transport, self._sleep, self.raw, self.use_async, self.log)
        info = check_token(self.client, token)  # raises before any account data is read
        self.log(f"token is read-only: scopes {', '.join(info['scopes'])}; expires {info['expires']}")
        self.state = self._load_state()
        self.state["token_check"] = {"scopes": info["scopes"], "type": info.get("type"), "expires": info["expires"]}
        self.client.step = "_account"
        self.acct = self.client.get(self.account, {"fields": "id,name,currency,timezone_name,timezone_offset_hours_utc,account_status"})
        self.state["account_info"] = {k: self.acct.get(k) for k in ("name", "currency", "timezone_name", "timezone_offset_hours_utc")}
        self._save_state()
        summary = {}
        for s in self.steps:
            if self._is_done(s, self.state):
                self.log(f"[{s.name}] already complete, skipping (use --refresh to pull again)")
                summary[s.name] = "skipped"
                continue
            foreign = self._foreign(s)
            if foreign and not self.refresh:
                self.log(f"[{s.name}] {', '.join(foreign)} exists and was not written by this puller; left as is (use --refresh)")
                summary[s.name] = "kept existing"
                continue
            self.log(f"[{s.name}] {s.what}")
            self.client.step = s.name
            shutil.rmtree(self.raw / s.name, ignore_errors=True)
            self.client._seq[s.name] = 0
            try:
                n = s.run()
            except GraphError as e:
                self.notes.append(f"{s.name}: failed: {e}")
                self.log(f"[{s.name}] FAILED: {e}")
                summary[s.name] = "failed"
                continue
            files = self._outputs(s)
            self.state["steps"][s.name] = {"done_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rows": n, "files": files}
            self.state["written"] = sorted(set(self.state.get("written", [])) | set(files))
            self._save_state()
            self.log(f"[{s.name}] {n} rows")
            summary[s.name] = n
        self.state["notes"] = sorted(set(self.state.get("notes", []) + self.notes))
        self._save_state()
        self._write_readme()
        self.log(f"done: {self.client.calls} Graph calls; see {self.meta / 'README.md'}")
        return summary

    # ------------------------------------------------------------------ insights core

    def _money_div(self) -> float:
        return 1.0 if str(self.acct.get("currency", "")).upper() in ZERO_DECIMAL else 100.0

    def _minor(self, v):
        x = num(v)
        return None if x is None else round(x / self._money_div(), 2)

    def _insights_once(self, params: dict) -> list[dict]:
        if not self.use_async:
            return list(self.client.paged(f"{self.account}/insights", params))
        run = self.client.post_async_insights(self.account, params)
        rid = run.get("report_run_id") or run.get("id")
        if not rid:
            raise GraphError({"message": f"no report_run_id in {run}", "code": -2}, 200)
        waited, delay = 0.0, 2.0
        while True:
            st = self.client.get(str(rid), {"fields": "async_status,async_percent_completion"})
            status = st.get("async_status")
            if status == "Job Completed":
                break
            if status in ("Job Failed", "Job Skipped"):
                raise DataTooLarge({"message": f"async report {status}", "code": 1}, 200)
            if waited > 1800:
                raise GraphError({"message": "async report did not finish in 30 minutes", "code": -3}, 200)
            self.client.sleep(delay)
            waited += delay
            delay = min(delay * 1.5, 30)
        return list(self.client.paged(f"{rid}/insights"))

    def _insights(self, level: str, fields: list[str], since: date, until: date, increment: str,
                  breakdowns: list[str] | None = None, filtering: list | None = None, chunk_months: int = 12) -> list[dict]:
        """Chunked, self-splitting, field-tolerant insights read."""
        fields = [f for f in dict.fromkeys(LEVEL_IDS[level] + fields)]
        out: list[dict] = []
        daily = increment == "1"
        queue = month_chunks(since, until, chunk_months) if increment != "all_days" else [(since, until)]
        nudged = 0
        while queue:
            s, e = queue.pop(0)
            p = {"level": level, "fields": ",".join(fields), "time_range": json.dumps({"since": str(s), "until": str(e)}),
                 "time_increment": increment, "use_unified_attribution_setting": "true"}
            if breakdowns:
                p["breakdowns"] = ",".join(breakdowns)
            if filtering:
                p["filtering"] = json.dumps(filtering)
            try:
                out += self._insights_once(p)
            except FieldError as err:
                drop = [f for f in fields if f in INSIGHT_OPTIONAL and f in str(err.err.get("message"))] or \
                       [f for f in fields if f in INSIGHT_OPTIONAL]
                if not drop:
                    raise
                fields = [f for f in fields if f not in drop]
                self.notes.append(f"{self.client.step}: Meta refused {', '.join(drop)}; pulled without")
                queue.insert(0, (s, e))
            except DataTooLarge:
                parts = None if increment == "all_days" else split_range(s, e, daily)  # a lifetime bucket must not be cut
                if not parts:
                    raise
                self.log(f"  Meta asked for less data; splitting {s}..{e}")
                queue[0:0] = parts
            except GraphError as err:
                # The first day of the 37-month window can fall just outside Meta's limit in the account's time zone.
                if s == since and nudged < 3 and re.search(r"37 month|too far|past|start date|time_range", str(err), re.I):
                    nudged += 1
                    since = s = s + timedelta(days=1)
                    self.notes.append(f"{self.client.step}: Meta refused the first day; started at {s}")
                    queue.insert(0, (s, e))
                    continue
                raise
        return out

    def _ads_map(self) -> dict:
        ents = self._entities()
        return {a["id"]: a for a in ents.get("ads", [])}

    # ------------------------------------------------------------------ steps

    def _entities(self) -> dict:
        p = self.raw / "_entities.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"campaigns": [], "adsets": [], "ads": []}

    def _step_objects(self) -> int:
        status = json.dumps(ALL_STATUSES)
        ents = {}
        for edge, flds in (("campaigns", CAMPAIGN_FIELDS), ("adsets", ADSET_FIELDS), ("ads", AD_FIELDS)):
            rows = list(self.client.paged(f"{self.account}/{edge}", {"fields": ",".join(flds), "effective_status": status}))
            seen, uniq = set(), []
            for r in rows:
                if r.get("id") not in seen:
                    seen.add(r.get("id"))
                    uniq.append(r)
            ents[edge] = uniq
            self.log(f"  {edge}: {len(uniq)}")
        self.raw.mkdir(parents=True, exist_ok=True)
        (self.raw / "_entities.json").write_text(json.dumps(redact(ents), ensure_ascii=False), encoding="utf-8")
        return sum(len(v) for v in ents.values())

    def _row_base(self, r: dict) -> dict:
        return {"month": str(r.get("date_start", ""))[:7], "date_start": r.get("date_start"), "date_stop": r.get("date_stop")}

    def _step_monthly(self, level: str, chunk: int) -> int:
        rows = self._insights(level, FULL_METRICS + (["objective"] if level == "campaign" else []), self.since, self.until,
                              "monthly", chunk_months=chunk)
        ads = self._ads_map() if level == "ad" else {}
        out, seen = [], set()
        key = {"campaign": "campaign_id", "adset": "adset_id", "ad": "ad_id"}[level]
        for r in rows:
            m = metrics(r)
            if not has_delivery(m):
                continue
            k = (r.get(key), r.get("date_start"))
            if k in seen:
                continue
            seen.add(k)
            row = {**self._row_base(r), **{c: r.get(c) for c in LEVEL_IDS[level]}, **m}
            if level == "ad":
                row["creative_id"] = ((ads.get(r.get("ad_id")) or {}).get("creative") or {}).get("id")
            out.append(row)
        out.sort(key=lambda x: (x["month"], str(x.get(key))))
        return write_csv(self.meta / f"insights_{level}_monthly.csv", HEADERS[f"insights_{level}_monthly.csv"], out)

    def _step_daily(self, level: str) -> int:
        f = ["spend", "impressions", "reach", "frequency", "inline_link_clicks", "actions", "action_values",
             "video_thruplay_watched_actions"] + (["attribution_setting", "objective"] if level == "campaign" else []) \
            + (["attribution_setting", "video_play_actions", "video_avg_time_watched_actions", *AD_DAY_DEPTH_FIELDS]
               if level == "ad" else [])
        rows = self._insights(level, f, self.since, self.until, "1", chunk_months=1 if level in ("campaign", "ad") else 6)
        out = []
        for r in rows:
            m = metrics(r)
            if has_delivery(m):
                out.append({**self._row_base(r), **{c: r.get(c) for c in LEVEL_IDS[level]}, **m})
        out.sort(key=lambda x: (x["date_start"], str(x.get("campaign_id", ""))))
        name = f"insights_{level}_daily.csv"
        return write_csv(self.meta / name, HEADERS[name], out)

    def _step_daily_placement(self) -> int:
        cols, api_bd = BREAKDOWNS["placement"]
        rows = self._insights("campaign", LIGHT_METRICS + ["attribution_setting"], self.since, self.until, "1", api_bd,
                              chunk_months=1)
        out = [{**self._row_base(r), **{c: r.get(c) for c in LEVEL_IDS["campaign"]}, **{c: r.get(c) for c in cols}, **m}
               for r in rows if has_delivery(m := metrics(r))]
        out.sort(key=lambda x: (x["date_start"], str(x.get("campaign_id", "")), *[str(x.get(c)) for c in cols]))
        name = "insights_campaign_daily_by_placement.csv"
        return write_csv(self.meta / name, HEADERS[name], out)

    def _step_daily_breakdown(self, level: str, bd: str) -> int:
        cols, api_bd = BREAKDOWNS[bd]
        extra = ["attribution_setting"] if level == "campaign" else []
        since = max(self.since, self.until - timedelta(days=DAILY_BD_DAYS - 1))
        rows = self._insights(level, LIGHT_METRICS + extra, since, self.until, "1", api_bd, chunk_months=1)
        out = [{**self._row_base(r), **{c: r.get(c) for c in LEVEL_IDS[level]}, **{c: r.get(c) for c in cols}, **m}
               for r in rows if has_delivery(m := metrics(r))]
        out.sort(key=lambda x: (x["date_start"], str(x.get("campaign_id", "")), *[str(x.get(c)) for c in cols]))
        name = f"insights_{level}_daily_by_{bd}.csv"
        return write_csv(self.meta / name, HEADERS[name], out)

    def _step_breakdown(self, level: str, bd: str, chunk: int) -> int:
        cols, api_bd = BREAKDOWNS[bd]
        extra = ["attribution_setting"] if level == "campaign" else []
        rows = self._insights(level, LIGHT_METRICS + extra, self.since, self.until, "monthly", api_bd, chunk_months=chunk)
        rs = max(self.since, month_start(months_back(self.until, BREAKDOWN_REACH_MONTHS - 1)))
        reach = {}
        try:
            for r in self._insights(level, ["reach", "frequency"], rs, self.until, "monthly", api_bd, chunk_months=chunk):
                reach[self._bd_key(r, level, cols)] = (num(r.get("reach")), num(r.get("frequency")))
        except GraphError as e:
            self.notes.append(f"{self.client.step}: reach supplement failed ({e}); reach left blank")
        out = []
        for r in rows:
            m = metrics(r)
            if not has_delivery(m):
                continue
            m["reach"], m["frequency"] = reach.get(self._bd_key(r, level, cols), (None, None))
            out.append({**self._row_base(r), **{c: r.get(c) for c in LEVEL_IDS[level]}, **{c: r.get(c) for c in cols}, **m})
        out.sort(key=lambda x: (x["month"], str(x.get("campaign_id", "")), *[str(x.get(c)) for c in cols]))
        name = f"insights_{level}_monthly_by_{bd}.csv"
        return write_csv(self.meta / name, HEADERS[name], out)

    @staticmethod
    def _bd_key(r, level, cols):
        return (r.get("date_start"), r.get("campaign_id") if level == "campaign" else None, *[r.get(c) for c in cols])

    def _step_ad_monthly_age_gender(self) -> int:
        rows = self._insights("ad", LIGHT_METRICS + ["attribution_setting"], self.since, self.until, "monthly", ["age", "gender"],
                              chunk_months=2)
        out = []
        for r in rows:
            m = metrics(r)
            m["reach"] = m["frequency"] = None  # breakdown reach is not returned past ~13 months; left out on purpose
            if has_delivery(m):
                out.append({**self._row_base(r), **{c: r.get(c) for c in LEVEL_IDS["ad"]}, "age": r.get("age"),
                            "gender": r.get("gender"), **m})
        out.sort(key=lambda x: (x["month"], str(x.get("ad_id")), str(x.get("age")), str(x.get("gender"))))
        name = "insights_ad_monthly_by_age_gender.csv"
        return write_csv(self.meta / name, HEADERS[name], out)

    def _step_ad_rankings(self) -> int:
        """Today's snapshot of the rankings for the 7 days to `until`, folded into meta/ad_rankings.csv by date."""
        from core.connect.landing import merge_rows
        from core.connect.meta_mcp import RANKING_COLS
        s7 = self.until - timedelta(days=6)
        rows = self._insights("ad", ["spend", "impressions", "quality_ranking", "engagement_rate_ranking",
                                     "conversion_rate_ranking"], s7, self.until, "all_days")   # ads with delivery only
        out = [{"snapshot_date": str(self.until), "since": str(s7), "ad_id": r.get("ad_id"), "ad_name": r.get("ad_name"),
                "spend": fmt(num(r.get("spend"))), "impressions": fmt(num(r.get("impressions"))),
                **{k: r.get(k) or "UNKNOWN" for k in RANKING_COLS[-3:]}} for r in rows]
        import pandas as pd
        merge_rows(self.meta / "ad_rankings.csv", pd.DataFrame(out, columns=RANKING_COLS), ["snapshot_date", "ad_id"])
        return len(out)

    def _spent_ad_ids(self) -> list[str]:
        spend: dict[str, float] = {}
        for r in read_csv(self.meta / "insights_ad_monthly.csv"):
            spend[r["ad_id"]] = spend.get(r["ad_id"], 0) + fnum(r.get("spend"))
        return [a for a, s in sorted(spend.items(), key=lambda kv: -kv[1]) if s > 0]

    def _step_ad_lifetime(self, bd: str) -> int:
        cols, api_bd = BREAKDOWNS[bd]
        ids = self._spent_ad_ids()
        if not ids:
            self.notes.append(f"insights_ad_lifetime_by_{bd}: no ads with spend in insights_ad_monthly.csv; file is empty")
        rows, queue = [], [ids[i:i + 100] for i in range(0, len(ids), 100)]
        while queue:
            chunk = queue.pop(0)
            flt = [{"field": "ad.id", "operator": "IN", "value": chunk}]
            try:
                rows += self._insights("ad", LIGHT_METRICS, self.since, self.until, "all_days", api_bd, flt)
            except DataTooLarge:
                if len(chunk) == 1:
                    raise
                queue[0:0] = [chunk[:len(chunk) // 2], chunk[len(chunk) // 2:]]
        out = []
        for r in rows:
            m = metrics(r)
            if has_delivery(m):
                out.append({**{c: r.get(c) for c in ("ad_id", "ad_name", "adset_id", "campaign_id")},
                            **{c: r.get(c) for c in cols}, **m})
        out.sort(key=lambda x: (str(x.get("ad_id")), *[str(x.get(c)) for c in cols]))
        name = f"insights_ad_lifetime_by_{bd}.csv"
        return write_csv(self.meta / name, HEADERS[name], out)

    # ---- creatives

    def _paged_tolerant(self, path: str, fields: list[str], optional: set[str], extra: dict | None = None) -> list[dict]:
        while True:
            try:
                return list(self.client.paged(path, {"fields": ",".join(fields), **(extra or {})}))
            except FieldError as err:
                drop = [f for f in fields if f in optional and f in str(err.err.get("message"))] or [f for f in fields if f in optional]
                if not drop:
                    raise
                self.notes.append(f"{self.client.step}: Meta refused {', '.join(drop)}; pulled without")
                fields = [f for f in fields if f not in drop]
                optional = optional - set(drop)

    def _by_ids(self, ids: list[str], fields: str) -> tuple[dict, list[str]]:
        found, missing = {}, []
        for i in range(0, len(ids), 50):
            chunk = ids[i:i + 50]
            try:
                body = self.client.get("", {"ids": ",".join(chunk), "fields": fields})
                found.update({k: v for k, v in body.items() if isinstance(v, dict)})
                missing += [x for x in chunk if x not in body]
            except GraphError:
                for x in chunk:  # one bad id fails the whole batch; fall back one by one
                    try:
                        found[x] = self.client.get(x, {"fields": fields})
                    except GraphError:
                        missing.append(x)
        return found, missing

    def _step_creatives(self) -> int:
        ents = self._entities()
        cre = {c["id"]: c for c in self._paged_tolerant(f"{self.account}/adcreatives", CREATIVE_FIELDS, set(CREATIVE_OPTIONAL))}
        want = {((a.get("creative") or {}).get("id")) for a in ents["ads"]} - {None} - set(cre)
        if want:
            got, _ = self._by_ids(sorted(want), ",".join(f for f in CREATIVE_FIELDS if f not in CREATIVE_OPTIONAL))
            cre.update(got)
        vids = set()
        for c in cre.values():
            vids |= set(self._creative_parts(c)["vids"])
        vid_len = {v["id"]: v.get("length") for v in self._paged_tolerant(f"{self.account}/advideos", ["id", "length"], set())}
        need = sorted(vids - set(vid_len))
        unresolved = []
        if need:
            got, unresolved = self._by_ids(need, "id,length")
            vid_len.update({k: v.get("length") for k, v in got.items()})
        self.raw.mkdir(parents=True, exist_ok=True)
        (self.raw / "_unresolved_video_ids.json").write_text(json.dumps({"unresolved_video_ids": unresolved}), encoding="utf-8")
        dyn = {s["id"]: s.get("is_dynamic_creative") for s in ents["adsets"]}
        rows = [self._creative_row(a, cre.get((a.get("creative") or {}).get("id")) or {}, vid_len, dyn) for a in ents["ads"]]
        return write_csv(self.meta / "creatives.csv", HEADERS["creatives.csv"], rows)

    @staticmethod
    def _uniq(xs):
        out = []
        for x in xs:
            if x not in (None, "") and x not in out:
                out.append(x)
        return out

    def _creative_parts(self, c: dict) -> dict:
        U = self._uniq
        oss = c.get("object_story_spec") or {}
        afs = c.get("asset_feed_spec") or {}
        ld, vd, td = oss.get("link_data") or {}, oss.get("video_data") or {}, oss.get("template_data") or {}
        children = lst(ld.get("child_attachments")) or lst(c.get("child_attachments"))
        ch = [x for x in children if isinstance(x, dict)]
        return {
            "oss": oss, "afs": afs, "ld": ld, "vd": vd, "td": td, "children": children,
            "bodies": U([ld.get("message"), vd.get("message"), td.get("message"), c.get("body")] + [b.get("text") for b in lst(afs.get("bodies"))]),
            "titles": U([ld.get("name"), vd.get("title"), td.get("name"), c.get("title")] + [b.get("text") for b in lst(afs.get("titles"))]),
            "descs": U([ld.get("description"), vd.get("link_description"), td.get("description")] + [b.get("text") for b in lst(afs.get("descriptions"))]),
            "ctas": U([(ld.get("call_to_action") or {}).get("type"), (vd.get("call_to_action") or {}).get("type"),
                       (td.get("call_to_action") or {}).get("type"), c.get("call_to_action_type")]
                      + lst(afs.get("call_to_action_types")) + [x.get("call_to_action_type") for x in ch]),
            "urls": U([ld.get("link"), ((vd.get("call_to_action") or {}).get("value") or {}).get("link"), td.get("link"),
                       ((ld.get("call_to_action") or {}).get("value") or {}).get("link"), c.get("link_url")]
                      + [u.get("website_url") for u in lst(afs.get("link_urls"))]),
            "child_urls": U([x.get("link") for x in ch]),
            "vids": U([str(x) for x in [vd.get("video_id"), c.get("video_id")] + [v.get("video_id") for v in lst(afs.get("videos"))]
                       + [x.get("video_id") for x in ch] if x]),
        }

    def _creative_row(self, ad: dict, c: dict, vid_len: dict, dyn: dict) -> dict:
        P = self._creative_parts(c)
        afs, ld, td, oss = P["afs"], P["ld"], P["td"], P["oss"]
        n_img = len(lst(afs.get("images"))) + (1 if (ld.get("image_hash") or c.get("image_hash")) and not P["children"] else 0)
        fmts = lst(afs.get("ad_formats"))
        opt = afs.get("optimization_type")
        feats = ((c.get("degrees_of_freedom_spec") or {}).get("creative_features_spec") or {})
        enh = sorted(k for k, v in feats.items() if isinstance(v, dict) and v.get("enroll_status") == "OPT_IN")
        if td or c.get("product_set_id"):
            f = "catalog_dpa"
        elif dyn.get(ad.get("adset_id")) is True:
            f = "dynamic_creative"
        elif P["children"] or any("CAROUSEL" in str(x) for x in fmts):
            f = "carousel"
        elif opt == "DEGREES_OF_FREEDOM" and len(lst(afs.get("images"))) + len(lst(afs.get("videos"))) > 1:
            f = "flexible"
        elif P["vids"] or c.get("object_type") == "VIDEO":
            f = "video"
        elif n_img or c.get("image_url"):
            f = "single_image"
        else:
            f = "unknown"
        SEP = " ||| "
        camp = ad.get("campaign") or {}
        return {
            "ad_id": ad.get("id"), "ad_name": ad.get("name"), "adset_id": ad.get("adset_id"), "campaign_id": ad.get("campaign_id"),
            "campaign_name": camp.get("name"), "creative_id": (ad.get("creative") or {}).get("id"), "creative_name": c.get("name"),
            "creative_found": bool(c), "object_type": c.get("object_type"), "format": f, "asset_optimization_type": opt,
            "ad_formats": ",".join(map(str, fmts)) or None, "placement_customized": opt == "PLACEMENT",
            "n_primary_texts": len(P["bodies"]), "primary_text": SEP.join(P["bodies"]) or None,
            "n_headlines": len(P["titles"]), "headline": SEP.join(P["titles"]) or None,
            "description": SEP.join(P["descs"]) or None, "cta": ",".join(map(str, P["ctas"])) or None,
            "destination_url": SEP.join(P["urls"]) or None, "carousel_card_urls": SEP.join(P["child_urls"]) or None,
            "display_link": ld.get("caption") or td.get("caption"), "url_tags": c.get("url_tags"),
            "n_images": n_img, "n_videos": len(P["vids"]), "n_carousel_cards": len(P["children"]),
            "video_ids": ",".join(P["vids"]) or None,
            "video_lengths_s": ",".join("" if vid_len.get(v) is None else str(vid_len.get(v)) for v in P["vids"]) or None,
            "thumbnail_url": c.get("thumbnail_url"), "image_url": c.get("image_url") or P["vd"].get("image_url"),
            "image_hash": c.get("image_hash") or ld.get("image_hash"), "product_set_id": c.get("product_set_id"),
            "image_template_id": None, "advantage_plus_creative_enhancements": ",".join(enh) or None,
            "advantage_plus_creative_on": "standard_enhancements" in enh or opt == "DEGREES_OF_FREEDOM",
            "page_id": oss.get("page_id"), "instagram_user_id": c.get("instagram_user_id") or oss.get("instagram_user_id"),
            "effective_object_story_id": c.get("effective_object_story_id"),
            "effective_instagram_media_id": c.get("effective_instagram_media_id"),
            "source_instagram_media_id": c.get("source_instagram_media_id"), "creative_status": c.get("status"),
            "child_attachments_json": js(P["children"]), "asset_feed_spec_json": js(afs),
        }

    # ---- structure

    def _spend_by(self, file: str, key: str) -> dict:
        out: dict[str, float] = {}
        for r in read_csv(self.meta / file):
            out[r[key]] = out.get(r[key], 0.0) + fnum(r.get("spend"))
        return out

    def _attr_by(self, file: str, key: str) -> dict:
        out: dict[str, str] = {}
        for r in read_csv(self.meta / file):  # rows are month-sorted, so the latest month wins
            if r.get("attribution_setting"):
                out[r[key]] = r["attribution_setting"]
        return out

    @staticmethod
    def attribution_label(spec) -> str | None:
        parts = {}
        for s in lst(spec):
            t, d = s.get("event_type"), s.get("window_days")
            parts[{"VIEW_THROUGH": "view", "CLICK_THROUGH": "click", "ENGAGED_VIDEO_VIEW": "ev"}.get(t, str(t).lower())] = d
        order = [k for k in ("view", "click", "ev") if k in parts] + [k for k in parts if k not in ("view", "click", "ev")]
        return "_".join(f"{parts[k]}d_{k}" for k in order) or None

    def _targeting(self, t: dict | None) -> dict:
        t = t or {}
        geo, xgeo, ta = t.get("geo_locations") or {}, t.get("excluded_geo_locations") or {}, t.get("targeting_automation") or {}
        ca, xca = lst(t.get("custom_audiences")), lst(t.get("excluded_custom_audiences"))

        def aud(a):
            return f"{a.get('name')} [{a.get('id')}]"
        flex = [f"{k}:{it.get('name') if isinstance(it, dict) else it}" for fs in lst(t.get("flexible_spec"))
                for k, v in (fs or {}).items() for it in lst(v)]
        excl = [f"{k}:{it.get('name') if isinstance(it, dict) else it}" for k, v in (t.get("exclusions") or {}).items() for it in lst(v)]
        g = lst(t.get("genders"))
        pp = lst(t.get("publisher_platforms"))
        J = lambda k: ",".join(map(str, lst(t.get(k)))) or None
        return {
            "age_min": t.get("age_min"), "age_max": t.get("age_max"), "age_range_suggestion": js(t.get("age_range")),
            "genders": "all" if not g else ",".join({1: "male", 2: "female"}.get(int(x), str(x)) for x in g),
            "geo_countries": ",".join(map(str, lst(geo.get("countries")))) or None,
            "geo_regions": "; ".join(str(x.get("name")) for x in lst(geo.get("regions"))) or None,
            "geo_cities": "; ".join(str(x.get("name")) for x in lst(geo.get("cities"))) or None,
            "geo_other": js({k: v for k, v in geo.items() if k not in ("countries", "regions", "cities", "location_types")}),
            "geo_location_types": ",".join(lst(geo.get("location_types"))) or None, "excluded_geo": js(xgeo),
            "advantage_audience": ta.get("advantage_audience"), "targeting_automation": js(ta),
            "custom_audiences": "; ".join(aud(a) for a in ca) or None, "n_custom_audiences": len(ca),
            "lookalike_audiences": "; ".join(str(a.get("name")) for a in ca if "lookalike" in str(a.get("name", "")).lower()
                                             or a.get("subtype") == "LOOKALIKE") or None,
            "excluded_custom_audiences": "; ".join(aud(a) for a in xca) or None,
            "detailed_targeting": "; ".join(flex) or None, "detailed_exclusions": "; ".join(excl) or None,
            "targeting_relaxation_types": js(t.get("targeting_relaxation_types")), "locales": js(t.get("locales")),
            "placements_mode": "manual" if pp else "advantage_plus_placements", "publisher_platforms": ",".join(pp) or None,
            "facebook_positions": J("facebook_positions"), "instagram_positions": J("instagram_positions"),
            "messenger_positions": J("messenger_positions"), "audience_network_positions": J("audience_network_positions"),
            "threads_positions": J("threads_positions"), "device_platforms": J("device_platforms"),
            "effective_publisher_platforms": J("effective_publisher_platforms"),
            "effective_facebook_positions": J("effective_facebook_positions"),
            "effective_instagram_positions": J("effective_instagram_positions"),
            "effective_device_platforms": J("effective_device_platforms"), "targeting_json": js(t),
        }

    def _step_structure(self) -> int:
        ents = self._entities()
        H = structure_headers(self.since, self.until)
        sc = spend_col(self.since, self.until)
        sp_c = self._spend_by("insights_campaign_monthly.csv", "campaign_id")
        sp_s = self._spend_by("insights_adset_monthly.csv", "adset_id")
        sp_a = self._spend_by("insights_ad_monthly.csv", "ad_id")
        at_s = self._attr_by("insights_adset_monthly.csv", "adset_id")
        at_a = self._attr_by("insights_ad_monthly.csv", "ad_id")
        M = self._minor
        camps = {}
        for c in ents["campaigns"]:
            po = c.get("promoted_object") or {}
            db, lb = M(c.get("daily_budget")), M(c.get("lifetime_budget"))
            camps[c["id"]] = {
                "campaign_id": c["id"], "campaign_name": c.get("name"), "objective": c.get("objective"), "status": c.get("status"),
                "effective_status": c.get("effective_status"), "buying_type": c.get("buying_type"),
                "smart_promotion_type": c.get("smart_promotion_type"),
                "budget_level": "CBO (campaign budget)" if (db or lb) else "ABO (ad set budget)", "daily_budget": db,
                "lifetime_budget": lb, "spend_cap": M(c.get("spend_cap")), "budget_remaining": M(c.get("budget_remaining")),
                "bid_strategy": c.get("bid_strategy"), "pacing_type": js(c.get("pacing_type")),
                "product_catalog_id": po.get("product_catalog_id"), "promoted_object": js(po),
                "special_ad_category_country": js(c.get("special_ad_category_country")), "created_time": c.get("created_time"),
                "start_time": c.get("start_time"), "stop_time": c.get("stop_time"), "updated_time": c.get("updated_time"),
                sc: round(sp_c.get(c["id"], 0.0), 2)}
        ads_per = {}
        for a in ents["ads"]:
            ads_per.setdefault(a.get("adset_id"), []).append(a)
        adsets, by_camp = [], {}
        for s in ents["adsets"]:
            po = s.get("promoted_object") or {}
            camp = s.get("campaign") or {}
            ccamp = camps.get(s.get("campaign_id"), {})
            row = {
                "adset_id": s["id"], "adset_name": s.get("name"), "campaign_id": s.get("campaign_id"), "campaign_name": camp.get("name"),
                "status": s.get("status"), "effective_status": s.get("effective_status"), "optimization_goal": s.get("optimization_goal"),
                "billing_event": s.get("billing_event"), "bid_strategy": s.get("bid_strategy"), "bid_amount": M(s.get("bid_amount")),
                "bid_constraints": js(s.get("bid_constraints")), "daily_budget": M(s.get("daily_budget")),
                "lifetime_budget": M(s.get("lifetime_budget")), "daily_min_spend_target": M(s.get("daily_min_spend_target")),
                "daily_spend_cap": M(s.get("daily_spend_cap")), "budget_remaining": M(s.get("budget_remaining")),
                "pacing_type": js(s.get("pacing_type")),
                "attribution_setting": at_s.get(s["id"]) or self.attribution_label(s.get("attribution_spec")),
                "attribution_spec": js(s.get("attribution_spec")), "conversion_event": po.get("custom_event_type"),
                "pixel_id": po.get("pixel_id"), "pixel_rule": po.get("pixel_rule"), "product_set_id": po.get("product_set_id"),
                "promoted_object": js(po), "destination_type": s.get("destination_type"), "is_dynamic_creative": s.get("is_dynamic_creative"),
                "frequency_control_specs": js(s.get("frequency_control_specs")), "created_time": s.get("created_time"),
                "start_time": s.get("start_time"), "end_time": s.get("end_time"), "updated_time": s.get("updated_time"),
                sc: round(sp_s.get(s["id"], 0.0), 2), **self._targeting(s.get("targeting")),
                "n_ads": len(ads_per.get(s["id"], [])), "budget_level": ccamp.get("budget_level"),
                "objective": ccamp.get("objective") or camp.get("objective")}
            adsets.append(row)
            by_camp.setdefault(s.get("campaign_id"), []).append(row)
        adset_attr = {r["adset_id"]: r["attribution_setting"] for r in adsets}
        ads = []
        for a in ents["ads"]:
            camp = a.get("campaign") or {}
            ads.append({
                "ad_id": a["id"], "ad_name": a.get("name"), "adset_id": a.get("adset_id"), "adset_name": (a.get("adset") or {}).get("name"),
                "campaign_id": a.get("campaign_id"), "campaign_name": camp.get("name"), "status": a.get("status"),
                "effective_status": a.get("effective_status"), "creative_id": (a.get("creative") or {}).get("id"),
                "objective": camp.get("objective"), "attribution_setting": at_a.get(a["id"]) or adset_attr.get(a.get("adset_id")),
                "conversion_domain": a.get("conversion_domain"), "bid_amount": M(a.get("bid_amount")), "image_template_id": None,
                "created_time": a.get("created_time"), "updated_time": a.get("updated_time"), sc: round(sp_a.get(a["id"], 0.0), 2)})
        ads_by_camp = {}
        for a in ads:
            ads_by_camp[a["campaign_id"]] = ads_by_camp.get(a["campaign_id"], 0) + 1
        J = lambda rows, k: ",".join(sorted({str(r[k]) for r in rows if r.get(k) not in (None, "")}))
        for cid, c in camps.items():
            rows = by_camp.get(cid, [])
            settings = {r["attribution_setting"] for r in rows if r.get("attribution_setting")}
            c.update({"attribution_setting": settings.pop() if len(settings) == 1 else ("multiple" if settings else None),
                      "n_adsets": len(rows), "adset_optimization_goals": J(rows, "optimization_goal"),
                      "adset_conversion_events": J(rows, "conversion_event"), "adset_attribution_settings": J(rows, "attribution_setting"),
                      "n_ads": ads_by_camp.get(cid, 0)})
        n = write_csv(self.meta / "campaigns.csv", H["campaigns.csv"], camps.values())
        n += write_csv(self.meta / "adsets.csv", H["adsets.csv"], adsets)
        n += write_csv(self.meta / "ads.csv", H["ads.csv"], ads)
        return n

    # ---- activity log

    def _local_time(self, ev: dict) -> str | None:
        t = ev.get("event_time")
        if t:
            try:
                dt = datetime.strptime(t, "%Y-%m-%dT%H:%M:%S%z")
                try:
                    from zoneinfo import ZoneInfo
                    dt = dt.astimezone(ZoneInfo(self.acct.get("timezone_name") or "UTC"))
                except Exception:  # no tz database: use the fixed offset Meta reports
                    dt = dt.astimezone(timezone(timedelta(hours=float(self.acct.get("timezone_offset_hours_utc") or 0))))
                return dt.strftime("%Y-%m-%d %H:%M")
            except ValueError:
                pass
        s = ev.get("date_time_in_timezone")
        dt = meta_locale.parse_datetime(s)  # any language: Meta writes it in the token owner's language
        return dt.strftime("%Y-%m-%d %H:%M") if dt else (s or None)

    def _side(self, v, which):
        if isinstance(v, dict):
            if v.get("type") == "payment_amount":
                amt = v.get(which)
                amt = None if amt is None else num(amt) / self._money_div()
                return f"{amt} {v.get('currency', '')} {v.get('additional_value') or ''}".strip()
            return json.dumps(v, ensure_ascii=False)
        if isinstance(v, list):
            return json.dumps(v, ensure_ascii=False)
        return v

    def _step_activity(self) -> int:
        events, s = [], self.since
        end = self.today
        while s <= end:
            e = min(s + timedelta(days=89), end)
            events += list(self.client.paged(f"{self.account}/activities", {
                "fields": ",".join(ACTIVITY_FIELDS), "since": str(s), "until": str(e + timedelta(days=1))}))
            s = e + timedelta(days=1)
        rows, seen = [], set()
        for x in events:
            raw = x.get("extra_data")
            try:
                ex = json.loads(raw) if isinstance(raw, str) else (raw or {})
            except ValueError:
                ex = {}
            if not isinstance(ex, dict):
                ex = {"value": ex}
            r = {"datetime_ist": self._local_time(x), "event_type": x.get("translated_event_type") or x.get("event_type"),
                 "actor_id": x.get("actor_id"), "actor_name": x.get("actor_name"), "application_name": x.get("application_name"),
                 "object_id": x.get("object_id"), "object_name": x.get("object_name"), "campaign_id": ex.get("campaign_id"),
                 "change_type": ex.get("type"),
                 "old_value": meta_locale.english_side(self._side(ex.get("old_value"), "old_value"), ex, "old_value"),
                 "new_value": meta_locale.english_side(self._side(ex.get("new_value"), "new_value"), ex, "new_value"),
                 "extra_data": raw if isinstance(raw, str) else js(raw)}
            k = json.dumps(r, sort_keys=True, default=str)
            if k not in seen:
                seen.add(k)
                rows.append(r)
        rows.sort(key=lambda r: str(r["datetime_ist"]), reverse=True)
        return write_csv(self.meta / "activity_log.csv", HEADERS["activity_log.csv"], rows)

    # ---- audiences

    def _step_audiences(self) -> int:
        auds = self._paged_tolerant(f"{self.account}/customaudiences", AUDIENCE_FIELDS, set(AUDIENCE_OPTIONAL))
        ents = self._entities()
        spend = self._spend_by("insights_adset_monthly.csv", "adset_id")
        inc, exc = {}, {}
        for s in ents["adsets"]:
            t = s.get("targeting") or {}
            for a in lst(t.get("custom_audiences")):
                inc.setdefault(str(a.get("id")), []).append(s)
            for a in lst(t.get("excluded_custom_audiences")):
                exc.setdefault(str(a.get("id")), []).append(s)
        rows = []
        for a in auds:
            aid = str(a.get("id"))
            ds = a.get("delivery_status")
            lal = a.get("lookalike_spec") or {}
            if lal:
                origin = "; ".join(str(o.get("name") or o.get("id")) for o in lst(lal.get("origin")))
                rule = f"lookalike of {origin or '?'}; ratio {lal.get('ratio')}; country {lal.get('country')}"
            else:
                rule = a.get("rule")
                rule = (rule if isinstance(rule, str) else js(rule)) or None
                rule = rule[:1000] if rule else None
            tc = a.get("time_created")
            i_s, e_s = inc.get(aid, []), exc.get(aid, [])
            rows.append({
                "audience_id": aid, "name": a.get("name"), "subtype": a.get("subtype"),
                "delivery_status": (ds.get("description") or ds.get("code")) if isinstance(ds, dict) else ds,
                "approx_size_lower": a.get("approximate_count_lower_bound"), "approx_size_upper": a.get("approximate_count_upper_bound"),
                "retention_days": a.get("retention_days"),
                "time_created": datetime.fromtimestamp(int(tc), timezone.utc).strftime("%Y-%m-%d") if str(tc or "").isdigit() else tc,
                "rule_summary": rule, "adsets_including_n": len(i_s),
                "adsets_including_lifetime_spend_inr": round(sum(spend.get(s["id"], 0.0) for s in i_s), 2),
                "adsets_including_active_n": sum(1 for s in i_s if s.get("effective_status") == "ACTIVE"),
                "adsets_including": ";".join(s["id"] for s in i_s) or None, "adsets_excluding_n": len(e_s),
                "adsets_excluding": ";".join(s["id"] for s in e_s) or None})
        if self.acct.get("currency") and self.acct.get("currency") != "INR":
            self.notes.append("audiences.csv: column adsets_including_lifetime_spend_inr keeps the contract name but is in "
                              f"{self.acct.get('currency')}")
        return write_csv(self.meta / "audiences.csv", HEADERS["audiences.csv"], rows)

    # ---- signal (best effort)

    def _step_signal(self) -> int:
        ents = self._entities()
        counts: dict[str, int] = {}
        for s in ents["adsets"]:
            pid = (s.get("promoted_object") or {}).get("pixel_id")
            if pid:
                counts[str(pid)] = counts.get(str(pid), 0) + 1
        out = {"pulled_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "errors": [],
               "window_note": "pixel stats cover the last 27 days only (Meta's limit for this data)"}
        if not counts:
            out["errors"].append("no pixel_id found in ad set promoted objects")
        else:
            pid = max(counts, key=counts.get)
            out["dataset_id"] = pid
            end = datetime.now(timezone.utc)
            start = end - timedelta(days=27)
            calls = {
                "details": (pid, {"fields": "id,name,creation_time,last_fired_time,is_unavailable,enable_automatic_matching,"
                                            "automatic_matching_fields,first_party_cookie_status,data_use_setting"}),
                "event_stats": (f"{pid}/stats", {"aggregation": "event", "start_time": int(start.timestamp()), "end_time": int(end.timestamp())}),
                "event_source_stats": (f"{pid}/stats", {"aggregation": "event_source", "start_time": int(start.timestamp()),
                                                       "end_time": int(end.timestamp())}),
                "quality": ("dataset_quality", {"dataset_id": pid, "fields": "web{event_name,event_match_quality{composite_score}}"}),
            }
            for k, (path, params) in calls.items():
                try:
                    out[k] = self.client.get(path, params)
                except GraphError as e:
                    out["errors"].append(f"{k}: {e}")
            tot: dict[str, dict] = {"by_event": {}, "by_source": {}}
            for k, dest in (("event_stats", "by_event"), ("event_source_stats", "by_source")):
                for bucket in (out.get(k) or {}).get("data", []) or []:
                    for d in bucket.get("data", []) or []:
                        tot[dest][str(d.get("value"))] = tot[dest].get(str(d.get("value")), 0) + int(num(d.get("count")) or 0)
            out["summary_27d_totals"] = tot
            emq = {}
            for ev in ((out.get("quality") or {}).get("web") or []):
                score = num((ev.get("event_match_quality") or {}).get("composite_score"))
                if ev.get("event_name") and score is not None:
                    emq[f"web:{ev['event_name']}"] = {"emq": score}
            out["summary_emq"] = emq
        (self.meta / "signal.json").write_text(json.dumps(redact(out), ensure_ascii=False, indent=1), encoding="utf-8")
        if out["errors"]:
            self.notes.append("signal.json: partial (" + "; ".join(out["errors"])[:300] + ")")
        return len(out.get("summary_emq", {}))

    # ------------------------------------------------------------------ README

    def _write_readme(self) -> None:
        m = self.meta
        info = self.state.get("account_info", {})
        cur = info.get("currency") or ""
        L = [f"# Meta ad account history: {info.get('name') or self.account} (private; keep this folder out of git)", "",
             f"Account {self.account}, currency {cur}, time zone {info.get('timezone_name')}. Pulled "
             f"{self.today} by `core/connect/meta_pull.py` against Graph API {API_VERSION} with a read-only token "
             f"(scopes: {', '.join(self.state.get('token_check', {}).get('scopes', []))}; expires "
             f"{self.state.get('token_check', {}).get('expires')}). Only read calls were made"
             f"{' (plus async insights report runs, which read data and change nothing)' if self.use_async else ''}. "
             "Nothing was created, changed or paused.", "", "## Period", "",
             f"- Insights: **{self.since} to {self.until}**. Meta keeps {INSIGHTS_RETENTION_MONTHS} months of insights, so "
             "spend before the start date cannot be read even if the account is older.",
             f"- {self.since:%b %Y} and {self.until:%b %Y} may be part months."]
        act = read_csv(m / "activity_log.csv")
        if act:
            ts = sorted(r["datetime_ist"] for r in act if r.get("datetime_ist"))
            L.append(f"- Activity log: **{ts[0]} to {ts[-1]}** (account time; the column is named `datetime_ist` to match the "
                     "contract). Meta keeps about two years of change history.")
        L += ["", "## Files and row counts", "", "| File | Rows |", "|---|---|"]
        for f in sorted(p.name for p in m.glob("*.csv")):
            L.append(f"| {f} | {len(read_csv(m / f)):,} |")
        if (m / "signal.json").exists():
            try:
                sig = json.loads((m / "signal.json").read_text(encoding="utf-8"))
                L.append(f"| signal.json | pixel {sig.get('dataset_id')}, match quality for {len(sig.get('summary_emq') or {})} "
                         f"events, {len(sig.get('errors') or [])} errors |")
            except ValueError:
                pass
        L += ["", "Rows with zero spend, zero impressions and zero purchases are dropped (they stay in raw/). "
              "Every Graph response is in `raw/<step>/NNNN.json` with the token redacted.", "", "## Reconciliation", ""]
        camp = self._sum_by_month(m / "insights_campaign_monthly.csv")
        acct = self._sum_by_month(m / "insights_account_daily.csv")
        if camp and acct:
            tc, ta = sum(camp.values()), sum(acct.values())
            L.append(f"- Spend, account daily summed: **{ta:,.2f} {cur}**; campaign monthly summed: {tc:,.2f} "
                     f"(ratio {tc / ta if ta else 0:.4f}).")
            bad = [(k, camp.get(k, 0), acct.get(k, 0)) for k in sorted(set(camp) | set(acct))
                   if abs(camp.get(k, 0) - acct.get(k, 0)) > max(1.0, 0.005 * acct.get(k, 0))]
            L.append("- Every month agrees within 0.5%." if not bad else
                     "- Months that differ by more than 0.5% (campaign vs account; deleted campaigns are a common cause): "
                     + "; ".join(f"{k} {c:,.0f} vs {a:,.0f}" for k, c, a in bad[:24]))
            for f in ("insights_adset_monthly.csv", "insights_ad_monthly.csv", "insights_account_monthly_by_age_gender.csv"):
                s = sum(self._sum_by_month(m / f).values())
                if s:
                    L.append(f"- {f}: {s:,.2f} ({s / ta:.4f} of account).")
        else:
            L.append("- Not enough files to reconcile yet.")
        L += ["", "## Attribution", "",
              "Conversion columns use each ad set's own attribution setting (`use_unified_attribution_setting=true`, the "
              "API's `default`). `purchases` / `purchase_value` are Meta \"omni\" purchases (all connected sources); "
              "`website_purchases` / `website_purchase_value` are pixel + Conversions API only."]
        cnt: dict[str, int] = {}
        for r in read_csv(m / "adsets.csv"):
            k = r.get("attribution_setting") or "(not set)"
            cnt[k] = cnt.get(k, 0) + 1
        if cnt:
            L.append("- Ad sets by setting: " + ", ".join(f"`{k}` {v}" for k, v in sorted(cnt.items(), key=lambda kv: -kv[1])))
        sp: dict[str, float] = {}
        for r in read_csv(m / "insights_campaign_daily.csv"):
            k = r.get("attribution_setting") or "(not set)"
            sp[k] = sp.get(k, 0) + fnum(r.get("spend"))
        tot = sum(sp.values())
        if tot:
            L.append("- Spend by setting (campaign daily): " + ", ".join(f"`{k}` {v / tot:.0%}" for k, v in sorted(sp.items(), key=lambda kv: -kv[1])))
        L += ["", "## Known gaps", "",
              f"1. Reach and frequency in monthly breakdown files cover only the last {BREAKDOWN_REACH_MONTHS} months; earlier "
              "rows are blank. Ad-level breakdown files have no reach.",
              "2. Deleted objects are usually not listed by Meta, so campaign/ad totals can sit slightly below account totals.",
              "3. Region breakdowns come back without conversions; use them for delivery and cost only.",
              "4. Breakdown conversions are modelled by Meta and do not add up exactly to account totals.",
              "5. Budgets in campaigns.csv / adsets.csv are current values; use the activity log for history.",
              "6. `image_template_id` is not read through the Graph API here and is blank.",
              "7. Not produced by this puller: `insights_ad_lifetime_by_asset.csv`, `asset_breakdown_reconciliation.csv` "
              "and `benchmarks.json` (see agents/d2c-meta-media-buyer/runtime/meta_pull_via_connector.md)."]
        notes = self.state.get("notes", [])
        if notes:
            L += ["", "## Notes from this pull", ""] + [f"- {n}" for n in notes]
        u = [x for x in (self.client.usage_log if self.client else []) if x["max_pct"] >= 75 or x["regain_min"]]
        if u:
            L.append(f"- Rate limits: slowed down {len(u)} times (peak usage {max(x['max_pct'] for x in u):.0f}%).")
        (m / "README.md").write_text("\n".join(L) + "\n", encoding="utf-8")

    @staticmethod
    def _sum_by_month(p: Path) -> dict:
        out: dict[str, float] = {}
        for r in read_csv(p):
            k = r.get("month") or str(r.get("date_start", ""))[:7]
            out[k] = out.get(k, 0.0) + fnum(r.get("spend"))
        return out


# ----------------------------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None, transport: Transport | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.connect.meta_pull",
                                 description="Pull a Meta ad account's history into <brand_folder>/meta/, read-only.")
    ap.add_argument("brand_folder")
    ap.add_argument("--account", required=True, help="act_<id> (Ads Manager > account dropdown)")
    ap.add_argument("--since", type=date.fromisoformat, help=f"first day (default: {INSIGHTS_RETENTION_MONTHS} months ago, Meta's limit)")
    ap.add_argument("--until", type=date.fromisoformat, help="last day (default: yesterday)")
    ap.add_argument("--refresh", action="store_true", help="pull every step again, even finished ones")
    ap.add_argument("--dry-run", action="store_true", help="print the plan; call nothing")
    ap.add_argument("--async", dest="use_async", action="store_true",
                    help="use Meta's async insights reports (one POST per report to /act_<id>/insights; reads only)")
    ap.add_argument("--only", help="comma list of step names (see --dry-run)")
    a = ap.parse_args(argv)
    brand = Path(a.brand_folder)
    if not brand.exists():
        print(f"no brand folder at {brand}")
        return 1
    try:
        p = MetaPuller(brand, a.account, a.since, a.until, refresh=a.refresh, use_async=a.use_async, transport=transport,
                       only=[s.strip() for s in a.only.split(",")] if a.only else None)
    except ValueError as e:
        print(f"error: {e}")
        return 2
    if a.dry_run:
        print(p.plan_text())
        return 0
    try:
        summary = p.run()
    except ReadOnlyRefusal as e:
        print(str(e))
        return 3
    failed = [k for k, v in summary.items() if v == "failed"]
    if failed:
        print("some steps failed (rerun to resume): " + ", ".join(failed))
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
