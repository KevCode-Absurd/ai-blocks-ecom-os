"""Meta through the Meta Ads connector (MCP), no token: plan what to fetch, then fold what came back into meta/.

A connector call can only be made by the AI (Claude, ChatGPT, ...) the owner connected it to, not by this Python.
So the incremental sync is two halves around the AI:

    python -m core.pack sync <brand> --plan        writes outputs/sync/meta_mcp_plan.json: the exact read-only calls,
                                                   with dates, that bring meta/ up to yesterday
    (the AI makes those calls and saves each result, as returned, to meta/incoming/<item>[_pN].json as
     {"plan_item": ..., "input": {...}, "result_raw": "<result text>"})
    python -m core.pack sync <brand>               folds meta/incoming/ into the landing files, then loads the warehouse

Ad x day and campaign x placement x day start with a one-time BACKFILL: one call per calendar month, as far back as
the campaign days go (Meta keeps 37 months). A month result is large, so the AI app saves it to a file and it is copied
from there (core/connect/mcp_capture.py --from-file). A month counts as done only when its ads (or placements) add up
to the campaigns' own spend on every day; the plan asks again for any month that did not. After the backfill the
nightly plan asks only for the last AD_LOOKBACK_DAYS, one call each. So the history is pulled once, never again.

Only new days are asked for, plus the last LOOKBACK_DAYS again, because Meta keeps adding late purchases to recent
days (a sale clicked on day 1 and bought on day 6 lands back on day 1). Meta credits a purchase up to 7 days after the
click, so a day older than that does not change: LOOKBACK_DAYS is 7 (it was 28 until 30 Nov 2026). Days that do not
add up are fetched again on their own (campaign_daily_repair, reconcile repull windows). The token route
(core/connect/meta_pull.py) uses the same plan and the same lookback, so both routes keep the warehouse identical.

Structure, creatives and media (core/connect/meta_structure.py): only what is new or changed, each thing stored once.
Their ids are only known after the first calls come back, so after the plan's calls the nightly task runs

    python -m core.connect.meta_mcp media-plan <brand>     writes outputs/sync/meta_mcp_media_plan.json (and adds its
                                                           calls to meta_mcp_plan.json): the creatives and images and
                                                           videos the saved results make known

makes those calls too, saves them to meta/incoming/ the same way, and runs it again until it lists nothing. It also
lists structure calls for ads the saved results make known (a new brand's ads land before their creatives), and, once
per brand, creatives for every ad that ever spent and has no creatives.csv row yet (meta_structure.py backfill).

Breakdowns (age x gender, device, region, ad placement, dynamic-creative assets; core/connect/meta_breakdowns.py): the
same month-at-a-time backfill, then the previous and the current month each night, into the token route's files.
"""

from __future__ import annotations

import json
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from core.connect import meta_breakdowns, meta_catalog, meta_locale, meta_structure
from core.connect.landing import merge_rows, read

LOOKBACK_DAYS = 7          # Meta's attribution window: 7 days after the click (was 28)
FIRST_PULL_DAYS = 84       # a brand with no days yet starts this far back
INSIGHT_FIELDS = ["amount_spent", "impressions", "reach", "frequency", "link_click", "omni_landing_page_view", "omni_add_to_cart",
                  "omni_initiated_checkout", "omni_purchase", "omni_purchase_values", "3_second_video_plays",
                  "video_thruplay_watched_actions"]
# 3-second plays exist at account and campaign level only. At ad level the connector gives the cost per 3-second play
# (cost_per_video_view), so an ad's 3-second plays are spend / that cost (as the breakdowns do, meta_breakdowns.py); the
# token route reads the exact count (meta_api_runner). Ad Analytics' hook rate (3-second plays / impressions) and hold rate
# (ThruPlays / 3-second plays) need them in every ad day (PRD 21 T6).
# How far each play got: plays that reached 25%, 50%, 75% and 100% of the video (Meta's video_pNN_watched_actions,
# ad level, confirmed in the connector's field context 10 Dec 2026). Early signals judge "% viewed" from them (PRD 22).
VIDEO_DEPTH_FIELDS = ["video_p25_watched_actions", "video_p50_watched_actions", "video_p75_watched_actions",
                      "video_p100_watched_actions"]
VIDEO_DEPTH_COLS = ["video_p25", "video_p50", "video_p75", "video_p100"]
FIELDS_BY_LEVEL = {
    "ad_account": INSIGHT_FIELDS,
    "campaign": INSIGHT_FIELDS + ["id", "name", "attribution_setting", "objective"],
    "ad": [f for f in INSIGHT_FIELDS if f != "3_second_video_plays"] + ["video_play_actions", "video_avg_time_watched_actions",
                                                                         *VIDEO_DEPTH_FIELDS, "cost_per_video_view",
                                                                         "id", "name", "campaign_id", "adset_id", "attribution_setting"],
}
PLACEMENT_FIELDS = ["amount_spent", "impressions", "link_click", "omni_landing_page_view", "omni_add_to_cart",
                    "omni_initiated_checkout", "omni_purchase", "omni_purchase_values", "video_thruplay_watched_actions",
                    "id", "name", "attribution_setting"]
PLACEMENT_BREAKDOWNS = ["publisher_platform", "platform_position"]
RETENTION_MONTHS = 37
# Rows per search call. The connector cuts a longer answer short WITHOUT a next page (26 Nov 2026: a month of 24
# campaigns x placements stopped at about 5,000 rows); 20,000 brought the same month back whole. The month check
# below catches any cut that is still left.
SEARCH_LIMIT = 20000
FIELD_MAP = {"amount_spent": "spend", "link_click": "link_clicks", "omni_landing_page_view": "landing_page_views",
             "omni_add_to_cart": "add_to_cart", "omni_initiated_checkout": "initiate_checkout", "omni_purchase": "purchases",
             "omni_purchase_values": "purchase_value", "3_second_video_plays": "video_3s_plays",
             "video_thruplay_watched_actions": "thruplays", "video_play_actions": "video_plays",
             "video_avg_time_watched_actions": "video_avg_watch_time_s", **dict(zip(VIDEO_DEPTH_FIELDS, VIDEO_DEPTH_COLS))}
AD_EXTRA_METRICS = ["video_play_actions", "video_avg_time_watched_actions", *VIDEO_DEPTH_FIELDS]
# The ad-day file's columns past DAILY_COLS. A field Meta did not send stays blank (never 0): an older file without the
# depth columns reads as "not pulled", not as "nobody watched".
AD_DAILY_EXTRA = ["video_plays", "video_avg_watch_time_s", *VIDEO_DEPTH_COLS]
DAILY_COLS = ["date_start", "date_stop", "month", "spend", "impressions", "reach", "frequency", "link_clicks", "landing_page_views",
              "add_to_cart", "initiate_checkout", "purchases", "purchase_value", "roas", "cost_per_purchase", "video_3s_plays",
              "thruplays"]
# What each plan item fills: landing file, key, the id/name columns the level adds.
ITEMS = {
    "account_daily": {"file": "insights_account_daily.csv", "key": ["date_start"], "level": "ad_account", "extra": []},
    "campaign_daily": {"file": "insights_campaign_daily.csv", "key": ["date_start", "campaign_id"], "level": "campaign",
                       "extra": ["campaign_id", "campaign_name", "attribution_setting", "objective"]},
    "ad_daily": {"file": "insights_ad_daily.csv", "key": ["date_start", "ad_id"], "level": "ad",
                 "extra": ["campaign_id", "adset_id", "ad_id", "ad_name", "attribution_setting"]},
    "placement_daily": {"file": "insights_campaign_daily_by_placement.csv",
                        "key": ["date_start", "campaign_id", "publisher_platform", "platform_position"], "level": "campaign",
                        "extra": ["campaign_id", "campaign_name", "publisher_platform", "platform_position", "attribution_setting"]},
    "activity_log": {"file": "activity_log.csv", "key": ["*"], "level": None, "extra": []},
    # Meta's three ad rankings exist only for recent days (a past month comes back UNKNOWN), so one snapshot of the
    # last 7 days is kept each day; the history builds up from the first sync that asks for it.
    "ad_rankings": {"file": "ad_rankings.csv", "key": ["snapshot_date", "ad_id"], "level": "ad", "extra": []},
}
RANKING_FIELDS = ["id", "name", "amount_spent", "impressions", "quality_ranking", "engagement_rate_ranking",
                  "conversion_rate_ranking"]
RANKING_COLS = ["snapshot_date", "since", "ad_id", "ad_name", "spend", "impressions", "quality_ranking",
                "engagement_rate_ranking", "conversion_rate_ranking"]
BACKFILL_ITEMS = ("ad_daily", "placement_daily")
ITEMS["campaign_daily_repair"] = ITEMS["campaign_daily"]  # same file, its own window
# Windows the reconciliation queued again (core/act/reconcile.py): same files, their own windows.
ITEMS["account_daily_repull"] = ITEMS["account_daily"]
ITEMS["campaign_daily_repull"] = ITEMS["campaign_daily"]
# Account, campaign and campaign repair days land before ad and placement days, so a month is never checked (and marked
# done) against campaign days that a repair or repull in the same run is about to raise.
INGEST_FIRST = ("account_daily", "campaign_daily", "campaign_daily_repair", "account_daily_repull", "campaign_daily_repull")
# What is switched on right now, at every level (the structure CSVs are a snapshot from the last full pull, so a campaign
# launched since then, or one paused since, would be wrong without this). Written to outputs/console/live_status.json,
# which the desk's live-campaign list prefers over the structure tables (core/console/insights.py campaign_sets).
ITEMS["live_status"] = {"file": None, "key": [], "level": None, "extra": []}
# New or edited campaigns, ad sets and ads by id; creatives of new ads; their new images and videos (meta_structure.py).
for _name in ("structure", "creatives", "media_images", "media_videos"):
    ITEMS[_name] = {"file": None, "key": [], "level": None, "extra": []}
# Catalogue ads and stock (core/connect/meta_catalog.py): delivery per product for live catalogue campaigns, the catalogue
# rows of those products and of the ones we hid, and a weekly snapshot.
for _name in meta_catalog.ITEMS:
    ITEMS[_name] = {"file": None, "key": [], "level": None, "extra": []}
# Breakdown files, a month at a time (core/connect/meta_breakdowns.py).
for _name in meta_breakdowns.ITEMS:
    ITEMS[_name] = {"file": None, "key": [], "level": None, "extra": []}
FOLLOWUP_ITEMS = ("creatives", "media_images", "media_videos", "catalog_lookup")
LIVE_FIELDS = {"campaign": ["id", "name", "status", "effective_status", "daily_budget", "lifetime_budget", "objective", "amount_spent"],
               "adset": ["id", "name", "status", "effective_status", "daily_budget", "campaign_id", "amount_spent"],
               "ad": ["id", "name", "status", "effective_status", "campaign_id", "adset_id", "creative_id", "amount_spent"]}


LIVE_EFFECTIVE_STATUSES = ("ACTIVE", "IN_PROCESS", "WITH_ISSUES")


def live_status_items(account_id: str) -> list[dict]:
    """Three read-only calls: every ACTIVE (or just-enabled IN_PROCESS / WITH_ISSUES) campaign, ad set and ad,
    with its spend over the last 7 days."""
    out = []
    for i, lvl in enumerate(("campaign", "adset", "ad"), start=1):
        args = {"ad_account_id": account_id.removeprefix("act_"), "level": lvl, "date_preset": "last_7d",
                "fields": LIVE_FIELDS[lvl], "filtering": [{"field": "effective_status", "operator": "IN", "value": list(LIVE_EFFECTIVE_STATUSES)}],
                "object_state": "live", "limit": 1000, "include_additional_context": False,
                "reporting_purpose": ["entity_lookup"], "advertiser_job": "report_measure_or_look_up"}
        out.append({"item": "live_status", "part": i, "tool": "ads_get_ad_entities", "args": args, "window": ["last_7d", "now"],
                    "why": f"which {lvl}s are switched on right now (the structure snapshot can be days old)"})
    return out


def ingest_live_status(brand_root: Path, raws: list[dict]) -> dict:
    """Write outputs/console/live_status.json from the three live_status results (newest pull wins as a whole)."""
    lv = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}
    out = {"as_of": datetime.now().astimezone().isoformat(timespec="seconds"), "source": "meta_live",
           "campaigns": [], "adsets": [], "ads": []}
    for raw in raws:
        level = (raw.get("input") or {}).get("level")
        if level not in lv:
            continue
        for e in _entities(raw):
            eff = str(e.get("effective_status") or "").upper()
            st = str(e.get("status") or "").upper()
            if eff not in LIVE_EFFECTIVE_STATUSES:   # still excludes PAUSED / CAMPAIGN_PAUSED / ADSET_PAUSED / ARCHIVED
                continue
            if st and st != "ACTIVE":
                continue
            row = {k: e.get(k) for k in LIVE_FIELDS[level] if k != "amount_spent"}
            row["spend_7d"] = _num(e.get("amount_spent"))
            for k in ("daily_budget", "lifetime_budget"):
                if k in row:
                    row[k] = _num(row[k])
            out[lv[level]].append(row)
    f = Path(brand_root) / "outputs" / "console" / "live_status.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(out, indent=1), encoding="utf-8")
    return {"campaigns": len(out["campaigns"]), "adsets": len(out["adsets"]), "ads": len(out["ads"])}


# ------------------------------------------------------------------ plan

def _sync_state(meta: Path) -> dict:
    p = meta / ".sync_state.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _save_sync_state(meta: Path, state: dict) -> None:
    (meta / ".sync_state.json").write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


def short_campaign_days(meta: Path, before: str, tolerance: float = 0.005) -> list[str]:
    acc, camp = read(meta / ITEMS["account_daily"]["file"]), read(meta / ITEMS["campaign_daily"]["file"])
    if acc is None or camp is None:
        return []
    a = pd.to_numeric(acc.set_index("date_start").spend, errors="coerce")
    c = pd.to_numeric(camp.spend, errors="coerce").groupby(camp.date_start).sum()
    days = [d for d, v in a.items() if v and v > 0 and d < before and c.get(d, 0) < v * (1 - tolerance)]
    return sorted(days)


def last_day(meta: Path, file: str, col: str = "date_start") -> date | None:
    df = read(meta / file)
    if df is None or df.empty or col not in df.columns:
        return None
    return date.fromisoformat(df[col].max()[:10])


# The connector returns at most about this many real ad-days per call and pads the rest of an ad x day answer with zeros
# (measured 25 Nov 2026: 3 ads x 31 days came back whole, 10 ads x 31 days did not). Ad-level calls are packed under it.
AD_ROWS_PER_CALL = 90
# Ads re-read only the last week: purchases land within the 7-day click window, like campaign and account days. A week keeps the daily top-up to about a dozen ads per call.
AD_LOOKBACK_DAYS = 7


def ad_batches(meta: Path, since: date, until: date, budget: int = AD_ROWS_PER_CALL) -> list[dict]:
    """Ads that may have spent in the window, packed into calls of at most `budget` ad-days (upper bound from each ad's
    monthly spend), plus single-ad calls for ads a previous ingest asked to fetch again."""
    m = read(meta / "insights_ad_monthly.csv")
    est: dict[str, int] = {}
    if m is not None and not m.empty:
        m = m[pd.to_numeric(m.spend, errors="coerce") > 0]
        for ad, months in m.groupby("ad_id").month:
            days = 0
            for mo in set(months):
                first = date.fromisoformat(mo + "-01")
                last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
                lo, hi = max(first, since), min(last, until)
                days += max((hi - lo).days + 1, 0)
            if days:
                est[ad] = days
    batches, cur, used = [], [], 0
    for ad, n in sorted(est.items(), key=lambda kv: -kv[1]):
        if n > budget:  # one ad, window cut into chunks
            s = since
            while s <= until:
                e = min(s + timedelta(days=budget - 1), until)
                batches.append({"ads": [ad], "since": s, "until": e})
                s = e + timedelta(days=1)
            continue
        if used + n > budget and cur:
            batches.append({"ads": cur, "since": since, "until": until})
            cur, used = [], 0
        cur.append(ad)
        used += n
    if cur:
        batches.append({"ads": cur, "since": since, "until": until})
    for ad, (s, e) in (_sync_state(meta).get("ad_daily_retry") or {}).items():
        batches.append({"ads": [ad], "since": date.fromisoformat(s), "until": date.fromisoformat(e), "retry": True})
    return batches


def _month_windows(since: date, until: date) -> list[tuple[date, date]]:
    out, s = [], since.replace(day=1)
    while s <= until:
        e = (s + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        out.append((max(s, since), min(e, until)))
        s = e + timedelta(days=1)
    return out


def backfill_start(meta: Path, today: date) -> date | None:
    """First day the backfill reaches: the first campaign day we hold, but no further back than Meta keeps."""
    camp = read(meta / ITEMS["campaign_daily"]["file"])
    if camp is None or camp.empty:
        return None
    lo = date.fromisoformat(camp.date_start.min()[:10])
    m = today.year * 12 + today.month - 1 - RETENTION_MONTHS + 1
    return max(lo, date(m // 12, m % 12 + 1, 1))


def backfill_todo(meta: Path, item: str, today: date) -> list[tuple[date, date]]:
    """Months of `item` still to fetch: every month from backfill_start to yesterday not yet marked done."""
    start = backfill_start(meta, today)
    if start is None:
        return []
    done = set((_sync_state(meta).get("backfill") or {}).get(item, []))
    return [(s, e) for s, e in _month_windows(start, today - timedelta(days=1)) if str(s)[:7] not in done]


def backfill_status(meta: Path, today: date | None = None) -> dict:
    today = today or date.today()
    start = backfill_start(meta, today)
    months = _month_windows(start, today - timedelta(days=1)) if start else []
    out = {}
    for item in BACKFILL_ITEMS:
        todo = backfill_todo(meta, item, today)
        out[item] = {"months": len(months), "done": len(months) - len(todo), "todo": [str(s)[:7] for s, _ in todo]}
    return out


def mark_complete_months(meta: Path, item: str, months: set[str], today: date | None = None,
                         tolerance: float = 0.005) -> list[str]:
    """A month is done when, in the landing file, its ads (or placements) add up to the campaigns' own spend on every
    day of it (to yesterday for the current month). Checked on the landed file, so split months and retries count."""
    st = _sync_state(meta)
    done = set((st.get("backfill") or {}).get(item, []))
    new = [m for m in _complete(meta, item, months, today, tolerance) if m not in done]
    st.setdefault("backfill", {})[item] = sorted(done | set(new))
    _save_sync_state(meta, st)
    return new


def _complete(meta: Path, item: str, months: set[str], today: date | None = None, tolerance: float = 0.005) -> list[str]:
    """Months of `months` whose ads (or placements) add up to the campaigns' own spend on every day held."""
    yday = str((today or date.today()) - timedelta(days=1))
    camp, got = read(meta / ITEMS["campaign_daily"]["file"]), read(meta / ITEMS[item]["file"])
    if camp is None or got is None:
        return []
    c = pd.to_numeric(camp.spend, errors="coerce").fillna(0).groupby(camp.date_start).sum()
    g = pd.to_numeric(got.spend, errors="coerce").fillna(0).groupby(got.date_start).sum()
    ok_days = set(_sync_state(meta).get("accepted_short_ad_days", {})) if item == "ad_daily" else set()
    out = []
    for m in sorted(months):
        first = date.fromisoformat(m + "-01")
        last = min(str((first + timedelta(days=32)).replace(day=1) - timedelta(days=1)), yday)
        days = [d for d in c.index if m <= d[:7] <= m and d <= last]
        if days and all(c[d] <= 0 or d in ok_days or g.get(d, 0) >= c[d] * (1 - tolerance) for d in days):
            out.append(m)
    return out


def recheck_done_months(meta: Path, months: set[str], today: date | None = None) -> dict[str, list[str]]:
    """After campaign days went up (a repair or repull), un-mark backfill months that no longer add up, so the next
    plan asks for their ads and placements again. Returns item -> months un-marked."""
    st = _sync_state(meta)
    out = {}
    for item in BACKFILL_ITEMS:
        done = set((st.get("backfill") or {}).get(item, []))
        tol = 0.01 if item == "ad_daily" else 0.005   # the tolerances ingest_ad_daily / ingest_placement_daily use
        bad = sorted((done & months) - set(_complete(meta, item, done & months, today, tol)))
        if bad:
            st["backfill"][item] = sorted(done - set(bad))
            out[item] = bad
    if out:
        _save_sync_state(meta, st)
    return out


def _window_months(since: str, until: str) -> set[str]:
    return {str(s)[:7] for s, _ in _month_windows(date.fromisoformat(since), date.fromisoformat(until))}


def _filtered_call(account_id: str, level: str, since: date, until: date, fields: list[str], breakdowns=None) -> dict:
    args = {"ad_account_id": account_id.removeprefix("act_"), "level": level, "time_increment": "1",
            "time_range": json.dumps({"since": str(since), "until": str(until)}), "fields": fields,
            "filtering": [{"field": "amount_spent", "operator": "GREATER_THAN", "value": ["0"]}],
            "object_state": "live", "limit": SEARCH_LIMIT, "include_additional_context": False,
            "reporting_purpose": ["metric_lookup"], "advertiser_job": "report_measure_or_look_up"}
    if breakdowns:
        args["breakdowns"] = breakdowns
    return args


def plan(brand_root: Path, account_id: str, today: date | None = None, include_ad_daily: bool = True) -> dict:
    """The read-only calls that bring meta/ up to yesterday. Every call is listed with its exact arguments."""
    today = today or date.today()
    until = today - timedelta(days=1)
    meta = Path(brand_root) / "meta"
    items = []
    for name in ("account_daily", "campaign_daily"):
        spec = ITEMS[name]
        last = last_day(meta, spec["file"])
        since = (last - timedelta(days=LOOKBACK_DAYS - 1)) if last else until - timedelta(days=FIRST_PULL_DAYS)
        if since > until:
            continue
        args = {"ad_account_id": account_id.removeprefix("act_"), "level": spec["level"], "time_increment": "1",
                "time_range": json.dumps({"since": str(since), "until": str(until)}),
                "fields": FIELDS_BY_LEVEL[spec["level"]],
                "object_state": "live", "limit": 10000, "include_additional_context": False,
                "reporting_purpose": ["metric_lookup"], "advertiser_job": "report_measure_or_look_up"}
        if spec["level"] != "ad_account":
            args["filtering"] = [{"field": "amount_spent", "operator": "GREATER_THAN", "value": ["0"]}]
        items.append({"item": name, "tool": "ads_get_ad_entities", "args": args, "window": [str(since), str(until)],
                      "why": (f"new days since {last} plus the last {LOOKBACK_DAYS} days again (Meta adds late purchases)"
                              if last else "first pull")})
    if include_ad_daily:
        # Ads and placements are searched by spend over the window (every ad or placement that spent comes back, with
        # every day), not listed by id. Checked 26 Nov 2026: a month of 108 ads x 31 days came back complete.
        specs = {"ad_daily": ("ad", FIELDS_BY_LEVEL["ad"], None),
                 "placement_daily": ("campaign", PLACEMENT_FIELDS, PLACEMENT_BREAKDOWNS)}
        for name, (lvl, fields, bd) in specs.items():
            todo = backfill_todo(meta, name, today)
            last = last_day(meta, ITEMS[name]["file"])
            if todo:
                windows = [(s, e, f"backfill {str(s)[:7]}: one call for the whole month (large: the AI app saves it to a "
                                  "file; copy it with mcp_capture --from-file)") for s, e in todo]
            elif last:
                s = last - timedelta(days=AD_LOOKBACK_DAYS - 1)
                windows = [(s, until, f"new days since {last} plus the last {AD_LOOKBACK_DAYS} again")] if s <= until else []
            else:
                windows = []
            for i, (s, e, why) in enumerate(windows, start=1):
                items.append({"item": name, "part": i, "tool": "ads_get_ad_entities",
                              "args": _filtered_call(account_id, lvl, s, e, fields, bd), "window": [str(s), str(e)],
                              "backfill": bool(todo), "why": why})
        # Ads a previous ingest found short on some day: fetch each alone by id.
        n = sum(1 for i in items if i["item"] == "ad_daily")
        for j, (ad, (s, e)) in enumerate(sorted((_sync_state(meta).get("ad_daily_retry") or {}).items()), start=n + 1):
            args = {"ad_account_id": account_id.removeprefix("act_"), "level": "ad", "time_increment": "1",
                    "time_range": json.dumps({"since": s, "until": e}), "fields": FIELDS_BY_LEVEL["ad"], "object_ids": [ad],
                    "object_state": "live", "include_additional_context": False, "reporting_purpose": ["metric_lookup"],
                    "advertiser_job": "report_measure_or_look_up"}
            items.append({"item": "ad_daily", "part": j, "tool": "ads_get_ad_entities", "args": args, "window": [s, e],
                          "why": "one ad again: it came back short last time"})
    # Breakdowns (age x gender, device, region, ad placement, assets): month backfill, then the last two months.
    items.extend(meta_breakdowns.plan_items(brand_root, account_id, today))
    # Older days whose campaigns do not add up to the account (a short page in an earlier pull): fetch them again.
    accepted = set(_sync_state(meta).get("accepted_short_days", {}))
    gaps = [d for d in short_campaign_days(meta, before=str(until - timedelta(days=LOOKBACK_DAYS))) if d not in accepted]
    if gaps:
        lo, hi = min(gaps), max(gaps)
        args = {"ad_account_id": account_id.removeprefix("act_"), "level": "campaign", "time_increment": "1",
                "time_range": json.dumps({"since": lo, "until": hi}), "fields": FIELDS_BY_LEVEL["campaign"],
                "filtering": [{"field": "amount_spent", "operator": "GREATER_THAN", "value": ["0"]}],
                "object_state": "live", "limit": 10000, "include_additional_context": False,
                "reporting_purpose": ["metric_lookup"], "advertiser_job": "report_measure_or_look_up"}
        items.append({"item": "campaign_daily_repair", "tool": "ads_get_ad_entities", "args": args, "window": [lo, hi],
                      "why": f"{len(gaps)} older day(s) where campaigns add up to less than the account: {', '.join(gaps[:8])}"})
    # Windows the weekly or monthly reconciliation found out of line with Meta's own totals (core/act/reconcile.py).
    for w in _sync_state(meta).get("repull_windows", []):
        for name in ("account_daily", "campaign_daily"):
            lvl = ITEMS[name]["level"]
            args = {"ad_account_id": account_id.removeprefix("act_"), "level": lvl, "time_increment": "1",
                    "time_range": json.dumps({"since": w["since"], "until": w["until"]}), "fields": FIELDS_BY_LEVEL[lvl],
                    "object_state": "live", "limit": 10000, "include_additional_context": False,
                    "reporting_purpose": ["metric_lookup"], "advertiser_job": "report_measure_or_look_up"}
            if lvl != "ad_account":
                args["filtering"] = [{"field": "amount_spent", "operator": "GREATER_THAN", "value": ["0"]}]
            items.append({"item": f"{name}_repull", "tool": "ads_get_ad_entities", "args": args,
                          "window": [w["since"], w["until"]], "why": f"{w.get('why', 'reconciliation')}: totals did not match Meta"})
    rk = read(meta / ITEMS["ad_rankings"]["file"])
    if rk is None or rk.empty or str(until) not in set(rk.snapshot_date):
        s7 = until - timedelta(days=6)
        args = {"ad_account_id": account_id.removeprefix("act_"), "level": "ad",
                "time_range": json.dumps({"since": str(s7), "until": str(until)}), "fields": RANKING_FIELDS,
                "filtering": [{"field": "amount_spent", "operator": "GREATER_THAN", "value": ["0"]}],
                "sort": "amount_spent_descending", "object_state": "live", "limit": 1000,
                "include_additional_context": False, "reporting_purpose": ["metric_lookup"],
                "advertiser_job": "report_measure_or_look_up"}
        items.append({"item": "ad_rankings", "tool": "ads_get_ad_entities", "args": args, "window": [str(s7), str(until)],
                      "why": "today's snapshot of Meta's quality, engagement and conversion rankings (Meta keeps no history)"})
    items.extend(live_status_items(account_id))
    # Structure, creatives and media: only new or edited objects and new assets (each item says why; none when nothing is new).
    items.extend(meta_structure.structure_items(brand_root, account_id, today))
    items.extend(meta_structure.followup_items(brand_root, account_id, today))
    # Catalogue stock: delivery by product (once a day), our hidden products, the weekly snapshot; the shown products'
    # rows come in the media-plan hop once the delivery result is saved (here only when no delivery call is due).
    cat_items = meta_catalog.plan_items(brand_root, account_id, today)
    items.extend(cat_items)
    if not any(i["item"] == "catalog_delivery" for i in cat_items):
        items.extend(meta_catalog.followup_items(brand_root, account_id, today))
    act = read(meta / ITEMS["activity_log"]["file"])
    start = (pd.to_datetime(act.datetime_ist).max() - timedelta(days=1)) if act is not None and not act.empty else datetime(today.year - 3, 1, 1)
    items.append({"item": "activity_log", "tool": "ads_account_get_activity_logs",
                  "args": {"ad_account_id": account_id.removeprefix("act_"), "start_time": start.strftime("%Y-%m-%dT%H:%M:00+05:30"),
                           "limit": 1000, "advertiser_job": "report_measure_or_look_up"},
                  "window": [start.strftime("%Y-%m-%d"), str(today)], "why": "changes since the last one we hold (1 day overlap)"})
    return {"account_id": account_id, "made": str(today), "lookback_days": LOOKBACK_DAYS, "read_only": True, "items": items,
            "save_results_to": "meta/incoming/",
            "rules": ["Call only the tools listed here; every one is read-only.",
                      "After these calls, run `python -m core.connect.meta_mcp media-plan <brand folder>` and make the calls "
                      "it lists the same way (new creatives, images and videos); run it again until it lists none.",
                      "Follow pagination.next_cursor (ads_catalog_list_products: page_info.after_cursor, sent as cursor) until "
                      "it is gone, resending every other argument unchanged; save each page as <item>_p1.json, <item>_p2.json, ...",
                      "Save each result exactly as returned: {\"plan_item\": item, \"input\": args, \"result_raw\": <result text>}. "
                      "Copy the saved tool output file; never retype numbers."]}


# ------------------------------------------------------------------ the short window (hands-free pulls)

def _window_args(account_id: str, level: str, since: date, until: date, fields: list[str], breakdowns=None,
                 limit: int = 10000) -> dict:
    args = {"ad_account_id": account_id.removeprefix("act_"), "level": level, "time_increment": "1",
            "time_range": json.dumps({"since": str(since), "until": str(until)}), "fields": fields,
            "object_state": "live", "limit": limit, "include_additional_context": False,
            "reporting_purpose": ["metric_lookup"], "advertiser_job": "report_measure_or_look_up"}
    if level not in ("ad_account", "campaign") or breakdowns:
        args["filtering"] = [{"field": "amount_spent", "operator": "GREATER_THAN", "value": ["0"]}]
    if breakdowns:
        args["breakdowns"] = breakdowns
    return args


def window_plan(brand_root: Path, account_id: str, today: date | None = None, *, yesterday: bool = True,
                recheck_days: int = 0, extras: tuple[str, ...] = (), ad_rows: str = "yesterday",
                max_days: int | None = None, include_structure: bool = True,
                include_live_status: bool = True) -> dict:
    """The read-only calls of a hands-free pull: only the days that move, never the history again.

    `max_days` (e.g. 2 for Tier-1 quick refresh) strictly caps the lookback to [yesterday, today] so Refresh stays fast
    (historical gaps are filled on explicit Resync). `include_structure=False` skips non-numeric structure diffs during
    Tier-1 numeric KPI pulls."""
    today = today or date.today()
    y = today - timedelta(days=1)
    meta = Path(brand_root) / "meta"
    items: list[dict] = []

    def start(last: date | None, recheck: int = 0) -> date:
        lo = (last + timedelta(days=1)) if last else y - timedelta(days=FIRST_PULL_DAYS)
        if yesterday:
            lo = min(lo, y)
        if recheck:
            lo = min(lo, y - timedelta(days=recheck - 1))
        if max_days is not None and max_days >= 1:
            floor = today - timedelta(days=max_days - 1)
            lo = max(lo, floor)
        return min(lo, today)

    for name in ("account_daily", "campaign_daily"):
        spec = ITEMS[name]
        lo = start(last_day(meta, spec["file"]), recheck_days)
        items.append({"item": name, "tool": "ads_get_ad_entities", "today_split": True,
                      "args": _window_args(account_id, spec["level"], lo, today, FIELDS_BY_LEVEL[spec["level"]]),
                      "window": [str(lo), str(today)],
                      "why": ("today so far" if lo == today else f"{lo} to yesterday (not final yet) and today so far")})
    specs = {"ad_daily": ("ad", FIELDS_BY_LEVEL["ad"], None), "placement_daily": ("campaign", PLACEMENT_FIELDS, PLACEMENT_BREAKDOWNS)}
    if ad_rows == "today":
        items.append({"item": "ad_daily", "part": 1, "tool": "ads_get_ad_entities", "today_split": True,
                      "args": _window_args(account_id, "ad", today, today, FIELDS_BY_LEVEL["ad"], limit=SEARCH_LIMIT),
                      "window": [str(today), str(today)], "why": "today's ad rows so far (kept apart from the day tables)"})
    for name, (lvl, fields, bd) in (specs.items() if ad_rows == "yesterday" else ()):
        last = last_day(meta, ITEMS[name]["file"])
        if last is None or backfill_todo(meta, name, today):
            continue                       # the month backfill is its own job, never a hands-free pull
        lo = start(last)
        if lo > y:
            continue
        items.append({"item": name, "part": 1, "tool": "ads_get_ad_entities",
                      "args": _window_args(account_id, lvl, lo, y, fields, bd, limit=SEARCH_LIMIT), "window": [str(lo), str(y)],
                      "why": f"{lo} to yesterday"})
    if "repair" in extras:
        full = plan(brand_root, account_id, today=today, include_ad_daily=True)
        items.extend(i for i in full["items"] if i["item"] in ("campaign_daily_repair", "account_daily_repull", "campaign_daily_repull")
                     or (i["item"] == "ad_daily" and i["args"].get("object_ids")))
    if "rankings" in extras:
        rk = read(meta / ITEMS["ad_rankings"]["file"])
        if rk is None or rk.empty or str(y) not in set(rk.snapshot_date):
            s7 = y - timedelta(days=6)
            args = {"ad_account_id": account_id.removeprefix("act_"), "level": "ad",
                    "time_range": json.dumps({"since": str(s7), "until": str(y)}), "fields": RANKING_FIELDS,
                    "filtering": [{"field": "amount_spent", "operator": "GREATER_THAN", "value": ["0"]}],
                    "sort": "amount_spent_descending", "object_state": "live", "limit": 1000,
                    "include_additional_context": False, "reporting_purpose": ["metric_lookup"],
                    "advertiser_job": "report_measure_or_look_up"}
            items.append({"item": "ad_rankings", "tool": "ads_get_ad_entities", "args": args, "window": [str(s7), str(y)],
                          "why": "the day's snapshot of Meta's rankings (Meta keeps no history)"})
    if "breakdowns" in extras:
        items.extend(i for i in meta_breakdowns.plan_items(brand_root, account_id, today) if not i.get("backfill"))
    if include_live_status:
        items.extend(live_status_items(account_id))
    if include_structure:
        items.extend(meta_structure.structure_items(brand_root, account_id, today))
        # Creatives and media of ads already known but not held yet ride in this same call: one model call per pull on
        # the connector route. Ads this call makes known get theirs in the next pull (the token route asks at once).
        items.extend(drop_known_creatives(brand_root, meta_structure.followup_items(brand_root, account_id, today, backfill=False)))
    if "catalog" in extras:
        cat_items = meta_catalog.plan_items(brand_root, account_id, today)
        items.extend(cat_items)
        if not any(i["item"] == "catalog_delivery" for i in cat_items):
            items.extend(meta_catalog.followup_items(brand_root, account_id, today))
    if "activity" in extras:
        act = read(meta / ITEMS["activity_log"]["file"])
        st = (pd.to_datetime(act.datetime_ist).max() - timedelta(hours=1)) if act is not None and not act.empty \
            else datetime(today.year - 3, 1, 1)
        items.append({"item": "activity_log", "tool": "ads_account_get_activity_logs",
                      "args": {"ad_account_id": account_id.removeprefix("act_"), "start_time": st.strftime("%Y-%m-%dT%H:%M:00+05:30"),
                               "limit": 1000, "advertiser_job": "report_measure_or_look_up"},
                      "window": [st.strftime("%Y-%m-%d"), str(today)], "why": "changes since the last one we hold"})
    return {"account_id": account_id, "made": str(today), "read_only": True, "items": items, "save_results_to": "meta/incoming/",
            "kind": "window", "yesterday": yesterday, "recheck_days": recheck_days, "extras": list(extras)}


def split_today(text: str, today: date) -> tuple[list[dict], list[dict], dict | None]:
    """(today's entities, the other days' entities, the parsed result) of one day-rows result."""
    try:
        r = json.loads(text)
    except ValueError:
        return [], [], None
    if not isinstance(r, dict):
        return [], [], None
    ents = _entities({"result_raw": r})
    t = str(today)
    return [e for e in ents if str(e.get("date_start"))[:10] == t], [e for e in ents if str(e.get("date_start"))[:10] != t], r


# ------------------------------------------------------------------ ingest

def _num(v):
    if v is None or v == "":
        return None
    if isinstance(v, dict):
        if "values" in v:
            for w in v["values"]:
                if "default" in (w.get("attribution_windows") or ["default"]):
                    return _num(w.get("value"))
            return None
        return _num(v.get("value"))
    if isinstance(v, list):
        return _num(v[0]) if v else None
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return None


def _fmt(v):
    if v is None:
        return ""
    return str(int(v)) if float(v).is_integer() else repr(round(float(v), 6))


def _entities(raw: dict) -> list[dict]:
    r = raw["result_raw"]
    r = json.loads(r) if isinstance(r, str) else r
    e = r.get("ad_entities", [])
    return json.loads(e) if isinstance(e, str) else (e or [])


def _said_empty(raw: dict) -> bool:
    """Meta answered, with an empty list (no delivery), rather than an error or a reply we could not read."""
    try:
        r = raw["result_raw"]
        r = json.loads(r) if isinstance(r, str) else r
        return isinstance(r, dict) and "ad_entities" in r and not r.get("error") and _entities(raw) == []
    except Exception:
        return False


def _days(since: str, until: str) -> list[str]:
    a, b = date.fromisoformat(str(since)[:10]), date.fromisoformat(str(until)[:10])
    return [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


def video_3s_from_cost(spend, cost_per_3s) -> float | None:
    """An ad's 3-second plays from its spend and Meta's cost per 3-second play (the connector has no ad-level count)."""
    sp, c = _num(spend), _num(cost_per_3s)
    return float(round(sp / c)) if sp and c and c > 0 else None


def insight_rows(item: str, raw: dict) -> list[dict]:
    spec, out = ITEMS[item], []
    for e in _entities(raw):
        row = {"date_start": e.get("date_start"), "date_stop": e.get("date_stop", e.get("date_start")),
               "month": str(e.get("date_start"))[:7]}
        for f in INSIGHT_FIELDS + (AD_EXTRA_METRICS if spec["level"] == "ad" else []):
            row[FIELD_MAP.get(f, f)] = _num(e.get(f))
        if spec["level"] == "ad" and row.get("video_3s_plays") is None:
            row["video_3s_plays"] = video_3s_from_cost(row.get("spend"), e.get("cost_per_video_view"))
        spend, purch, value = row.get("spend") or 0, row.get("purchases") or 0, row.get("purchase_value") or 0
        row["roas"] = value / spend if spend else None
        row["cost_per_purchase"] = spend / purch if purch else None
        for k in DAILY_COLS + (AD_DAILY_EXTRA if spec["level"] == "ad" else []):
            row[k] = row[k] if k in ("date_start", "date_stop", "month") else _fmt(row.get(k))
        for b in PLACEMENT_BREAKDOWNS:
            if b in e:
                row[b] = e.get(b) or ""
        level = spec["level"]
        if level == "campaign":
            row |= {"campaign_id": e.get("id"), "campaign_name": e.get("name"), "objective": e.get("objective", "")}
        elif level == "ad":
            row |= {"campaign_id": e.get("campaign_id", ""), "adset_id": e.get("adset_id", ""), "ad_id": e.get("id"), "ad_name": e.get("name")}
        if level != "ad_account":
            a = e.get("attribution_setting")
            row["attribution_setting"] = a if isinstance(a, str) else ""
        out.append(row)
    return out


def ranking_rows(raw: dict) -> list[dict]:
    """One row per ad in a rankings snapshot, dated by the last day of the 7 days it covers."""
    tr = raw["input"]["time_range"]
    tr = json.loads(tr) if isinstance(tr, str) else tr
    out = []
    for e in _entities(raw):
        out.append({"snapshot_date": tr["until"], "since": tr["since"], "ad_id": e.get("id"), "ad_name": e.get("name"),
                    "spend": _fmt(_num(e.get("amount_spent"))), "impressions": _fmt(_num(e.get("impressions"))),
                    **{k: e.get(k) or "UNKNOWN" for k in RANKING_COLS[-3:]}})
    return out


def activity_rows(raw: dict) -> list[dict]:
    r = raw["result_raw"]
    r = json.loads(r) if isinstance(r, str) else r
    ev = r.get("result", "[]")
    ev = json.loads(ev) if isinstance(ev, str) else ev
    out = []
    try:  # the dates we asked for: picks day/month order when Meta writes the date in another language
        lo = datetime.fromisoformat(str(raw["input"]["start_time"])).replace(tzinfo=None)
        window = (lo, datetime.now())
    except (KeyError, TypeError, ValueError):
        window = None
    for x in ev:
        try:
            e = json.loads(x.get("extra_data") or "{}")
        except (TypeError, ValueError):
            e = {}
        e = e if isinstance(e, dict) else {"value": e}
        when = meta_locale.parse_datetime(x.get("datetime"), window)

        def side(v, which):
            if isinstance(v, dict):
                if v.get("type") == "payment_amount":
                    amt = v.get(which)
                    return f"{None if amt is None else amt / 100.0} {v.get('currency', '')} {v.get('additional_value') or ''}".strip()
                return json.dumps(v, ensure_ascii=False)
            if isinstance(v, list):
                return json.dumps(v, ensure_ascii=False)
            return "" if v is None else str(v)

        if when is None:
            print(f"meta activity log: skipped an entry with no readable date {x.get('datetime')!r}", file=sys.stderr)
            continue
        out.append({"datetime_ist": when.strftime("%Y-%m-%d %H:%M"), "event_type": x.get("event_type"),
                    "actor_id": x.get("actor_id"), "actor_name": x.get("actor_name"), "application_name": x.get("application_name"),
                    "object_id": x.get("object_id"), "object_name": x.get("object_name"),
                    "campaign_id": "" if e.get("campaign_id") is None else str(e.get("campaign_id")), "change_type": e.get("type"),
                    "old_value": meta_locale.english_side(side(e.get("old_value"), "old_value"), e, "old_value"),
                    "new_value": meta_locale.english_side(side(e.get("new_value"), "new_value"), e, "new_value"),
                    "extra_data": x.get("extra_data")})
    return out


def _ad_short_days(meta: Path, days: set[str], tolerance: float) -> dict[tuple[str, str], float]:
    """(campaign_id, day) -> missing spend, for campaign-days whose landed ads add up to less than the campaign."""
    camp, ad = read(meta / ITEMS["campaign_daily"]["file"]), read(meta / ITEMS["ad_daily"]["file"])
    if camp is None:
        return {}
    camp = camp[camp.date_start.isin(days)]
    c = pd.to_numeric(camp.spend, errors="coerce").fillna(0).groupby([camp.campaign_id, camp.date_start]).sum()
    a = pd.Series(dtype=float)
    if ad is not None and not ad.empty:
        ad = ad[ad.date_start.isin(days)]
        a = pd.to_numeric(ad.spend, errors="coerce").fillna(0).groupby([ad.campaign_id, ad.date_start]).sum()
    return {k: v - a.get(k, 0) for k, v in c.items() if v > 0 and a.get(k, 0) < v * (1 - tolerance)}


def ingest_ad_daily(meta: Path, raws: list[dict], tolerance: float = 0.01) -> dict:
    """Land every ad-day with delivery, then check each campaign-day against the campaign's own spend.

    Zero rows never land: an ad x day search pads each ad with every day of the window, and an id call can pad with
    zeros, so a zero is not evidence. A campaign-day still short after this ingest is handled in two steps: ads of that
    campaign that showed no spend that day are queued to be fetched alone (ad_daily_retry); when a fetch-alone result
    leaves the day still short, the gap is spend in an ad the connector no longer lists (deleted), recorded in
    .sync_state.json accepted_short_ad_days so the backfill can finish.
    """
    rows, windows, retry_windows = [], [], []
    for raw in raws:
        win = raw["input"]["time_range"]
        win = json.loads(win) if isinstance(win, str) else win
        (retry_windows if raw["input"].get("object_ids") else windows).append((win["since"], win["until"]))
        for r in insight_rows("ad_daily", raw):
            r["_alone"] = bool(raw["input"].get("object_ids"))
            rows.append(r)
    if not rows:
        return {"added": 0, "changed": 0, "dropped": 0, "landed_rows": 0}
    ad = pd.DataFrame(rows).drop_duplicates(["date_start", "ad_id"], keep="last")
    ad["spend_n"] = pd.to_numeric(ad.spend, errors="coerce").fillna(0)
    keep = ad[(ad.spend_n > 0) | (pd.to_numeric(ad.impressions, errors="coerce").fillna(0) > 0)]
    out = keep.drop(columns=["spend_n", "_alone"])
    stats = merge_rows(meta / ITEMS["ad_daily"]["file"], out, ITEMS["ad_daily"]["key"]) if len(out) else \
        {"added": 0, "changed": 0, "dropped": 0}
    days = set(ad.date_start)
    short = _ad_short_days(meta, days, tolerance)
    st = _sync_state(meta)
    prev = st.get("ad_daily_retry") or {}
    accepted = st.setdefault("accepted_short_ad_days", {})
    alone_ads = set(ad[ad._alone].ad_id)
    # Fetched alone and still short: the rest of that campaign-day sits in an ad the connector cannot list.
    for (cid, d), gap in short.items():
        if any(s_ <= d <= u_ for s_, u_ in retry_windows) and set(ad[(ad.campaign_id == cid) & (ad.date_start == d)].ad_id) & alone_ads:
            accepted[d] = "ads still short after fetching each alone: spend in a deleted or archived ad"
    retry = {}
    zero = ad[(ad.spend_n <= 0) & ~ad._alone]
    for (cid, d) in short:
        if d in accepted:
            continue
        for ad_id in zero[(zero.campaign_id == cid) & (zero.date_start == d)].ad_id:
            lo, hi = retry.get(ad_id, [d, d])
            retry[ad_id] = [min(lo, d), max(hi, d)]
    st["ad_daily_retry"] = {**{k: v for k, v in prev.items() if k not in alone_ads}, **retry}
    _save_sync_state(meta, st)
    months = mark_complete_months(meta, "ad_daily", set().union(*[_window_months(a_, b_) for a_, b_ in windows + retry_windows]))
    still = sorted({d for (_, d) in short if d not in accepted})
    return {"backfill_months_done": months, **stats, "landed_rows": len(out), "short_campaign_days": len(still),
            "ads_to_fetch_alone": len(retry), "accepted_short_days": sorted(d for d in accepted if d in days),
            "first_short_days": still[:5]}


def ingest_placement_daily(meta: Path, raws: list[dict], tolerance: float = 0.005) -> dict:
    """Each window merges on its own; a month is marked done when its placements add up to the campaigns every day."""
    camp = read(meta / ITEMS["campaign_daily"]["file"])
    c = pd.to_numeric(camp.spend, errors="coerce").fillna(0).groupby(camp.date_start).sum() if camp is not None else pd.Series(dtype=float)
    stats = {"added": 0, "changed": 0, "dropped": 0, "short_days": [], "backfill_months_done": []}
    spec, touched = ITEMS["placement_daily"], set()
    for raw in raws:
        win = raw["input"]["time_range"]
        win = json.loads(win) if isinstance(win, str) else win
        df = pd.DataFrame(insight_rows("placement_daily", raw))
        if df.empty:
            df = pd.DataFrame(columns=DAILY_COLS + spec["extra"])
        df = df.drop_duplicates(spec["key"], keep="last")
        p = pd.to_numeric(df.spend, errors="coerce").fillna(0).groupby(df.date_start).sum()
        short = {d for d, v in c.items() if win["since"] <= d <= win["until"] and v > 0 and p.get(d, 0) < v * (1 - tolerance)}
        # an empty reply (nothing delivered) keeps what the file holds and lets the rest of the sync go on
        r = merge_rows(meta / spec["file"], df, spec["key"], window=(win["since"], win["until"]), window_col="date_start") \
            if len(df) else {"added": 0, "changed": 0, "dropped": 0}
        for k in ("added", "changed", "dropped"):
            stats[k] += r[k]
        stats["short_days"] += sorted(short)
        touched = touched | _window_months(win["since"], win["until"])
    stats["backfill_months_done"] = mark_complete_months(meta, "placement_daily", touched)
    return stats


RAW_KEEP = "latest"   # processed results go to meta/raw/mcp_sync/latest/, emptied first: one copy, no pile-up


def ingest(brand_root: Path, download=None, today: date | None = None, archive: str = RAW_KEEP) -> dict:
    """Fold every result in meta/incoming/ into the landing files. Processed files move to meta/raw/mcp_sync/latest/
    (emptied first, so the copies never pile up; archive="stamp" keeps the old meta/raw/mcp_sync/<stamp>/ folders).
    The stats say which landing files changed and over which days (`touched`), for the warehouse's window load.

    Structure, creatives and media go first, in that order (a creative row needs its ad, an image its creative), and
    before this run's activity log (the structure stamp is the newest event the plan could see). `download(url, cap)`
    fetches media bytes (tests pass a fake; the default is meta_structure.urllib_download)."""
    meta = Path(brand_root) / "meta"
    inc = meta / "incoming"
    # reconcile_*.json belong to `python -m core.act reconcile`, which reads and keeps them.
    files = sorted(f for f in inc.glob("*.json") if not f.name.startswith("reconcile_")) if inc.exists() else []
    if not files:
        return {}
    groups: dict[str, list[dict]] = {}
    for f in files:
        raw = json.loads(f.read_text(encoding="utf-8"))
        item = raw.get("plan_item") or f.stem.rsplit("_p", 1)[0]
        if item not in ITEMS:
            raise ValueError(f"{f.name}: unknown plan item {item!r}")
        groups.setdefault(item, []).append(raw)
    groups_seen = {k: list(v) for k, v in groups.items()}
    stats = {}
    if "structure" in groups:
        stats["structure"] = meta_structure.ingest_structure(brand_root, groups.pop("structure"), today)
    if "creatives" in groups:
        held = held_creative_ids(brand_root)
        cr = groups.pop("creatives")
        stats["creatives"] = meta_structure.ingest_creatives(brand_root, cr, today)
        # creative ids this ingest stored for the first time: the coherence check runs on these only (autosync)
        stats["new_creative_ids"] = sorted(returned_creative_ids(cr) - held)
    if "media_images" in groups or "media_videos" in groups:
        stats["media"] = meta_structure.ingest_media(brand_root, groups.pop("media_images", []), groups.pop("media_videos", []),
                                                     download=download, today=today)
    cat = {k: groups.pop(k) for k in meta_catalog.ITEMS if k in groups}
    if cat:
        stats.update(meta_catalog.ingest(brand_root, cat, today))
    bd = {k: groups.pop(k) for k in meta_breakdowns.ITEMS if k in groups}

    def order(kv):
        k = kv[0]
        return (0, INGEST_FIRST.index(k)) if k in INGEST_FIRST else (1, list(ITEMS).index(k))

    for item, raws in sorted(groups.items(), key=order):
        spec = ITEMS[item]
        if item == "live_status":
            stats[item] = ingest_live_status(brand_root, raws)
            continue
        if item == "activity_log":
            rows = [r for raw in raws for r in activity_rows(raw)]
            if not rows:
                stats[item] = {"added": 0, "changed": 0, "dropped": 0}
                continue
            df = pd.DataFrame(rows).drop_duplicates()
            old = read(meta / spec["file"])
            if old is not None:  # whole-row key: append only rows we do not hold yet
                df = df.fillna("").astype(str).replace({"None": "", "nan": ""})  # pandas 3 keeps None as NaN
                seen = set(old.fillna("").astype(str).replace({"None": "", "nan": ""}).agg("\x1f".join, axis=1))
                df = df[~df[old.columns].agg("\x1f".join, axis=1).isin(seen)]
                stats[item] = {"added": len(df), "changed": 0, "dropped": 0, "total": len(old) + len(df)}
                if len(df):
                    out = pd.concat([old, df[old.columns]]).sort_values("datetime_ist", ascending=False)
                    out.to_csv(meta / spec["file"], index=False)
            else:
                df.to_csv(meta / spec["file"], index=False)
                stats[item] = {"added": len(df), "changed": 0, "dropped": 0, "total": len(df)}
            continue
        if item == "ad_rankings":
            rows = [r for raw in raws for r in ranking_rows(raw)]
            df = pd.DataFrame(rows, columns=RANKING_COLS)
            stats[item] = merge_rows(meta / spec["file"], df, spec["key"]) if len(df) else \
                {"added": 0, "changed": 0, "dropped": 0, "empty_reply": True}
            continue
        if item == "ad_daily":  # ads come in batches with their own windows, and the connector can pad with zeros
            stats[item] = ingest_ad_daily(meta, raws)
            continue
        if item == "placement_daily":
            stats[item] = ingest_placement_daily(meta, raws)
            continue
        rows = [r for raw in raws for r in insight_rows(item, raw)]
        win = json.loads(raws[0]["input"]["time_range"]) if isinstance(raws[0]["input"].get("time_range"), str) \
            else raws[0]["input"]["time_range"]
        df = pd.DataFrame(rows)
        if df.empty:
            # Meta sends no rows for days nothing delivered (every campaign paused). An empty pull must never empty
            # a window, and must not stop the rest of the sync either (10 Dec: a brand paused every campaign, the
            # empty reply failed every warehouse update, and the store orders stopped landing with it).
            # The account's own days are a real 0 when Meta answered with an empty list: write them as 0 so the day
            # can settle. Other levels keep what they hold.
            closed = [d for d in _days(win["since"], win["until"]) if d < str(today or date.today())]
            if item == "account_daily" and closed and all(_said_empty(r) for r in raws):
                df = pd.DataFrame([{**{c: "0" for c in DAILY_COLS}, "date_start": d, "date_stop": d, "month": d[:7],
                                    "roas": "", "cost_per_purchase": "", "frequency": ""} for d in closed])
            else:
                stats[item] = {"added": 0, "changed": 0, "dropped": 0, "empty_reply": True}
                continue
        stats[item] = merge_rows(meta / spec["file"], df, spec["key"], window=(win["since"], win["until"]), window_col="date_start")
        if item == "campaign_daily_repair":
            # Fetched again and still short: the missing spend sits in a campaign the connector no longer lists
            # (deleted). Record it so the plan stops asking, and so the report can say why.
            still = [d for d in short_campaign_days(meta, before="9999") if win["since"] <= d <= win["until"]]
            if still:
                st = _sync_state(meta)
                st.setdefault("accepted_short_days", {}).update(
                    {d: "campaigns still short after a re-fetch: spend in a deleted or archived campaign" for d in still})
                _save_sync_state(meta, st)
            stats[item]["still_short_days"] = still
        if item in ("campaign_daily_repair", "campaign_daily_repull"):
            # Campaign days just went up: a month marked done against the lower days may no longer add up.
            stats[item]["months_reopened"] = recheck_done_months(meta, _window_months(win["since"], win["until"]), today)
    if bd:   # after the daily files: a breakdown month is checked against their spend
        stats.update(meta_breakdowns.ingest(brand_root, bd, today))
    stats["touched"] = _touched(groups_seen)
    done = meta / "raw" / "mcp_sync" / (datetime.now().strftime("%Y%m%d-%H%M%S") if archive == "stamp" else RAW_KEEP)
    if archive != "stamp" and done.exists():
        shutil.rmtree(done, ignore_errors=True)
    done.mkdir(parents=True, exist_ok=True)
    for f in files:
        shutil.move(str(f), done / f.name)
    return stats


def _touched(groups: dict[str, list[dict]]) -> dict:
    """{landing file: [first day, last day]} of the day files this ingest folded, and the other files it changed."""
    out: dict = {}
    for item, raws in groups.items():
        f = (ITEMS.get(item) or {}).get("file")
        if not f:
            out.setdefault("_other", [])
            out["_other"].append(item)
            continue
        if item in ("activity_log", "ad_rankings"):
            out[f] = None                  # small whole-file loads
            continue
        for raw in raws:
            tr = (raw.get("input") or {}).get("time_range")
            try:
                w = json.loads(tr) if isinstance(tr, str) else (tr or {})
            except ValueError:
                w = {}
            if not w.get("since"):
                out[f] = None
                continue
            if f in out and out[f] is None:
                continue
            lo, hi = out.get(f) or [w["since"], w["until"]]
            out[f] = [min(lo, w["since"]), max(hi, w["until"])]
    return out


# ------------------------------------------------------------------ creatives: only ids never seen

def held_creative_ids(brand_root: Path) -> set[str]:
    """Creative ids already held: the landing file (meta/creatives.csv) and the warehouse (main.meta_creatives, read-only;
    skipped when the warehouse is busy or missing)."""
    root = Path(brand_root)
    ids: set[str] = set()
    cre = read(root / "meta" / "creatives.csv")
    if cre is not None and "creative_id" in cre.columns:
        ids |= {str(x) for x in cre.creative_id if str(x) not in ("", "None", "nan")}
    wh = root / "warehouse.duckdb"
    if wh.exists():
        try:
            from core.memory.read_scope import ro
            con = ro(wh)
            try:
                ids |= {str(r[0]) for r in con.execute("SELECT DISTINCT CAST(creative_id AS VARCHAR) FROM main.meta_creatives "
                                                       "WHERE creative_id IS NOT NULL").fetchall()}
            finally:
                con.close()
        except Exception:
            pass
    return ids - {"", "None", "nan"}


def returned_creative_ids(raws: list[dict]) -> set[str]:
    out: set[str] = set()
    for raw in raws:
        try:
            r = raw.get("result_raw")
            r = json.loads(r) if isinstance(r, str) else (r or {})
            cs = r.get("ad_creatives") or []
            cs = json.loads(cs) if isinstance(cs, str) else cs
        except (ValueError, AttributeError):
            continue
        out |= {str(c.get("id")) for c in cs if isinstance(c, dict) and c.get("id")}
    return out


def drop_known_creatives(brand_root: Path, items: list[dict]) -> list[dict]:
    """Creative calls ask only for creative ids the warehouse and landing files have never seen. Existing creatives just
    get their numbers updated by the day rows; their copy, thumbnail and video ids are never fetched again."""
    if not any(i.get("item") == "creatives" for i in items):
        return items
    held = held_creative_ids(brand_root)
    out = []
    for it in items:
        if it.get("item") == "creatives":
            ids = [c for c in (it.get("args") or {}).get("creative_ids") or [] if str(c) not in held]
            if not ids:
                continue
            if len(ids) != len(it["args"]["creative_ids"]):
                it = {**it, "args": {**it["args"], "creative_ids": ids}, "why": f"{len(ids)} new creative(s) not held yet"}
        out.append(it)
    return out


# ------------------------------------------------------------------ the second hop

def media_plan(brand_root: Path, account_id: str, today: date | None = None, backfill: bool | None = None) -> dict:
    """The ads, creatives, images and videos that the results saved to meta/incoming/ so far make known (not yet asked).

    Structure calls come first: on a new brand the ads are only known from the live list and day rows saved this run,
    and a creative can only be asked once its ad is in. `backfill` (default: once per brand, until it is done) also
    asks for the creatives and media of every ad that ever spent and has no creatives.csv row.

    Written to outputs/sync/meta_mcp_media_plan.json, and its calls are added to meta_mcp_plan.json so
    core/connect/mcp_capture.py can save their results like any plan call."""
    root = Path(brand_root)
    today = today or date.today()
    items = (meta_structure.structure_items(root, account_id, today)
             + drop_known_creatives(root, meta_structure.followup_items(root, account_id, today, backfill=backfill))
             + meta_catalog.followup_items(root, account_id, today))
    out = {"account_id": account_id, "made": str(today), "read_only": True, "items": items,
           "save_results_to": "meta/incoming/",
           "rules": ["Call only the tools listed here; every one is read-only.",
                     "Save each result exactly as returned: {\"plan_item\": item, \"input\": args, \"result_raw\": <result text>} "
                     "as meta/incoming/<item>_p<part>.json. Copy the saved tool output file; never retype anything.",
                     "Then run this command again: images and videos are known only once their creatives are saved. Stop "
                     "when it lists no items (at most three rounds)."]}
    sync_dir = root / "outputs" / "sync"
    sync_dir.mkdir(parents=True, exist_ok=True)
    (sync_dir / "meta_mcp_media_plan.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    main = sync_dir / "meta_mcp_plan.json"
    if items and main.exists():
        plan_ = json.loads(main.read_text(encoding="utf-8"))
        new = {(i["item"], i.get("part")) for i in items}      # the same part asked again replaces the older ask
        plan_["items"] = [i for i in plan_.get("items", []) if (i["item"], i.get("part")) not in new] + items
        main.write_text(json.dumps(plan_, indent=2), encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys
    ap = argparse.ArgumentParser(prog="python -m core.connect.meta_mcp")
    sub = ap.add_subparsers(dest="cmd", required=True)
    mp = sub.add_parser("media-plan", help="creatives, images and videos the saved results make known")
    mp.add_argument("brand_folder")
    mp.add_argument("--account-id", help="defaults to meta.account_id in the brand's connections.yaml")
    mp.add_argument("--backfill", action="store_true", help="also creatives and media of every ad that ever spent "
                    "(on by default until the brand's one-time backfill is done)")
    a = ap.parse_args(argv)
    root = Path(a.brand_folder)
    acct = a.account_id
    if not acct:
        from core.connect import connections
        acct = (connections.load(root).get("meta") or {}).get("account_id")
    if not acct:
        print("set meta.account_id in connections.yaml first (or pass --account-id)", file=sys.stderr)
        return 2
    out = media_plan(root, str(acct), backfill=True if a.backfill else None)
    print(json.dumps({"file": str(root / "outputs" / "sync" / "meta_mcp_media_plan.json"),
                      "items": [{"item": i["item"], "part": i["part"], "tool": i["tool"], "why": i["why"]} for i in out["items"]]},
                     indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
