"""Campaigns, ad sets, ads, creatives and their images and videos through the Meta connector: only what is new or
changed, each thing stored once.

The structure tables (meta/campaigns.csv, adsets.csv, ads.csv, creatives.csv) start from one full pull. After that the
nightly plan (core/connect/meta_mcp.py plan()) asks only for:

    structure      campaigns, ad sets and ads by id (ads_get_ad_entities object_ids): ids seen in the live list or in the
                   last RECENT_DAYS of daily rows that the tables do not hold yet, plus held ids the activity log shows
                   edited (targeting, budget, bid, goal, name, schedule, creative) since the last structure pull and
                   after the row's own updated_time. Never a "everything that spent" listing.
    creatives      creative ids of recent ads that creatives.csv does not hold. A creative never changes once made (an
                   edit makes a new id), so a held id is never asked again; a new ad on a held creative copies its row.
    media_images   image hashes and video ids of recent ads that creative_library/media/ holds no file or index row
    media_videos   for. The bytes are downloaded at ingest (Meta's links expire within days), saved once as
                   media/assets/<hash>.<ext>, <video_id>.mp4 and <video_id>_picture.<ext>, and indexed in
                   media/media_index.csv. Another ad on the same asset is only mapped (media/ad_media.csv).

Hashes and video ids are only known once the creatives are in, and creative ids once a new ad's structure is in, so
followup_items() (python -m core.connect.meta_mcp media-plan <brand>) also reads results saved to meta/incoming/ but
not folded in yet: the nightly task runs it after the plan calls, makes those calls too, and runs it again until it
lists nothing (at most three rounds).

Backfill (once per brand): the nightly asks only for recent ads, so a brand whose first pull was recent-only would lack
the creatives of its older ads. Until .sync_state.json says creatives_backfill_done, followup_items() also asks for the
creatives (and media) of every ad that ever spent (insights_ad_daily.csv, insights_ad_monthly.csv) and has no
creatives.csv row; the marker is set once an ingest leaves none of those to ask.

Ids Meta does not return are remembered in meta/.sync_state.json (structure_missing, creatives_missing,
media_missing) so they are not asked again; a download that fails is tried on at most MEDIA_TRIES nights.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

import pandas as pd

from core.connect.landing import read

RECENT_DAYS = 14
IDS_PER_CALL = {"structure": 200, "creatives": 50, "media_images": 50, "media_videos": 50}
MEDIA_TRIES = 3
JOB = "report_measure_or_look_up"
LEVELS = ("campaign", "adset", "ad")
FILES = {"campaign": ("campaigns.csv", "campaign_id"), "adset": ("adsets.csv", "adset_id"), "ad": ("ads.csv", "ad_id")}
# The 20 Nov full pull's structure fields, less amount_spent: an object_ids lookup reads settings, not spend, and the
# tables' window-spend column belongs to that pull's window (kept for held ids; see _spend_value for new ones).
STRUCT_FIELDS = {
    "campaign": ["id", "name", "objective", "status", "effective_status", "buying_type", "bid_strategy", "daily_budget",
                 "lifetime_budget", "spend_cap", "budget_remaining", "pacing_type", "attribution_setting", "promoted_object",
                 "smart_promotion_type", "special_ad_category_country", "created_time", "start_time", "stop_time",
                 "updated_time"],
    "adset": ["id", "name", "campaign_id", "campaign_name", "status", "effective_status", "optimization_goal",
              "billing_event", "bid_strategy", "bid_amount", "bid_constraints", "daily_budget", "lifetime_budget",
              "daily_min_spend_target", "daily_spend_cap", "budget_remaining", "pacing_type", "attribution_setting",
              "attribution_spec", "promoted_object", "destination_type", "is_dynamic_creative", "targeting",
              "frequency_control_specs", "created_time", "start_time", "end_time", "updated_time"],
    "ad": ["id", "name", "adset_id", "adset_name", "campaign_id", "campaign_name", "status", "effective_status",
           "creative_id", "objective", "attribution_setting", "conversion_domain", "bid_amount", "image_template_id",
           "created_time", "updated_time"],
}
CREATIVE_FIELDS = ["id", "name", "status", "object_type", "body", "title", "description", "display_link", "link_url",
                   "image_hash", "image_url", "video_id", "thumbnail_url", "call_to_action_type", "object_story_id",
                   "effective_object_story_id", "effective_instagram_media_id", "instagram_user_id",
                   "source_instagram_media_id", "product_set_id", "image_template_id", "child_attachments",
                   "advantage_plus_creative_enhancements", "object_story_spec", "asset_feed_spec", "url_tags"]
IMAGE_FIELDS = ["hash", "name", "status", "width", "height", "url", "download_url", "created_time"]
VIDEO_FIELDS = ["id", "title", "length", "picture", "download_hd_url", "status", "permalink_url"]
# Activity events that change what the structure tables hold. Status changes are left to live_status.
EDIT_WORDS = ("created", "targeting", "budget", "bid", "performance goal", "optimization", "name updated", "schedule",
              "ad updated", "creative")
MEDIA_INDEX_COLS = ["file", "asset_id", "kind", "source", "bytes", "sha256", "width", "height", "video_length_s",
                    "title_or_name", "n_selected_ads", "selected_ad_ids", "n_files_same_sha256"]
AD_MEDIA_COLS = ["ad_id", "creative_id", "image_hashes", "video_ids", "local_files", "mapped"]
THUMB_DIR = ("outputs", "report", "img")
FLOAT_COLS = {"n_adsets", "n_ads", "advantage_audience"}   # the full pull wrote these as floats ("4.0")
AD_COLS = ["ad_id", "ad_name", "adset_id", "campaign_id", "campaign_name"]
MB = 1024 * 1024
CAPS = {"image": 30 * MB, "video": 80 * MB, "video_picture": 30 * MB}
HOSTS = ("fbcdn.net", "facebook.com")


# ------------------------------------------------------------------ shared helpers

def _state(meta: Path) -> dict:
    p = meta / ".sync_state.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _save_state(meta: Path, st: dict) -> None:
    meta.mkdir(parents=True, exist_ok=True)
    (meta / ".sync_state.json").write_text(json.dumps(st, indent=2, sort_keys=True), encoding="utf-8")


def _result(raw: dict) -> dict:
    r = raw.get("result_raw")
    r = json.loads(r) if isinstance(r, str) else (r or {})
    return r if isinstance(r, dict) else {}


def _list(r: dict, key: str) -> list[dict]:
    v = r.get(key, [])
    v = json.loads(v) if isinstance(v, str) else v
    return [x for x in (v or []) if isinstance(x, dict)]


def lst(x) -> list:
    """Meta sometimes returns lists as {"0": .., "1": ..} dicts."""
    if x is None:
        return []
    if isinstance(x, dict) and x and all(str(k).isdigit() for k in x):
        return [x[k] for k in sorted(x, key=int)]
    if isinstance(x, list):
        return x
    return [x]


def num(v):
    if v is None or v == "":
        return None
    if isinstance(v, dict):
        if "values" in v:
            for w in v["values"]:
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
    return None if x in (None, {}, []) else json.dumps(x, ensure_ascii=False, sort_keys=True)


def _s(v, as_float: bool = False) -> str:
    """One CSV cell, written the way the full pull's pandas writer wrote it."""
    if v is None or (isinstance(v, float) and v != v):
        return ""
    if isinstance(v, bool):
        return str(v)
    if as_float and isinstance(v, (int, float)):
        return repr(float(v))
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def _ids(v) -> list[str]:
    return [x for x in re.split(r"[;,|\s]+", str(v or "")) if x and x not in ("None", "nan")]


def _chunks(xs: list, n: int) -> list[list]:
    return [xs[i:i + n] for i in range(0, len(xs), n)]


def _upsert(path: Path, rows: list[dict], key: str, default_cols: list[str], float_cols=FLOAT_COLS) -> dict:
    """Rows replace the held row with the same id in place; new ids are appended. Old rows are never dropped and the
    file's own column order is kept."""
    old = read(path)
    cols = list(old.columns) if old is not None else list(default_cols)
    fresh = {}
    for r in rows:
        k = str(r.get(key) or "")
        if k:
            fresh[k] = {c: (r[c] if isinstance(r.get(c), str) else _s(r.get(c), c in float_cols)) for c in cols}
    if not fresh:
        return {"added": 0, "changed": 0, "total": 0 if old is None else len(old)}
    out, changed = [], 0
    for rec in (old.to_dict("records") if old is not None else []):
        k = str(rec.get(key))
        if k in fresh:
            new = fresh.pop(k)
            changed += any(str(rec.get(c, "")) != new[c] for c in cols)
            out.append(new)
        else:
            out.append(rec)
    added = len(fresh)
    out += list(fresh.values())
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    pd.DataFrame(out, columns=cols).to_csv(tmp, index=False)
    tmp.replace(path)
    return {"added": added, "changed": changed, "total": len(out)}


def _incoming(root: Path, item: str) -> list[tuple[Path, dict]]:
    inc = Path(root) / "meta" / "incoming"
    out = []
    for f in sorted(inc.glob("*.json")) if inc.exists() else []:
        if f.name.startswith("reconcile_"):
            continue
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (raw.get("plan_item") or f.stem.rsplit("_p", 1)[0]) == item:
            out.append((f, raw))
    return out


def _next_part(root: Path, item: str) -> int:
    parts = [0]
    for f, _ in _incoming(root, item):
        m = re.search(r"_p(\d+)", f.stem)
        if m:
            parts.append(int(m.group(1)))
    return max(parts) + 1


def _local_minute(v) -> str:
    """'2026-11-18T16:04:50+0530' -> '2026-11-18 16:04' (the account's own clock, as the activity log writes it)."""
    s = str(v or "")
    return s[:16].replace("T", " ") if len(s) >= 16 else ""


# ------------------------------------------------------------------ what is held, what is recent

def _held(meta: Path) -> dict[str, dict[str, dict]]:
    out = {}
    for lvl, (f, key) in FILES.items():
        df = read(meta / f)
        out[lvl] = {} if df is None or df.empty else {str(r[key]): r for r in df.to_dict("records")}
    return out


def _live(root: Path) -> dict[str, list[dict]]:
    """What live_status holds: the saved file plus any live_status results not folded in yet."""
    out = {"campaign": [], "adset": [], "ad": []}
    p = Path(root) / "outputs" / "console" / "live_status.json"
    try:
        j = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        j = {}
    for lvl, k in (("campaign", "campaigns"), ("adset", "adsets"), ("ad", "ads")):
        out[lvl] += [x for x in j.get(k) or [] if isinstance(x, dict)]
    for _, raw in _incoming(root, "live_status"):
        lvl = (raw.get("input") or {}).get("level")
        if lvl in out:
            out[lvl] += _list(_result(raw), "ad_entities")
    return out


def _recent_rows(meta: Path, file: str, today: date) -> pd.DataFrame | None:
    df = read(meta / file)
    if df is None or df.empty or "date_start" not in df.columns:
        return None
    df = df[df.date_start >= str(today - timedelta(days=RECENT_DAYS))]
    if "spend" in df.columns:
        df = df[pd.to_numeric(df.spend, errors="coerce").fillna(0) > 0]
    return df


def recent_ads(root: Path, today: date | None = None) -> set[str]:
    """Ads switched on now, or that spent in the last RECENT_DAYS."""
    today = today or date.today()
    ids = {str(a.get("id")) for a in _live(root)["ad"] if a.get("id")}
    d = _recent_rows(Path(root) / "meta", "insights_ad_daily.csv", today)
    if d is not None and "ad_id" in d.columns:
        ids |= {x for x in d.ad_id if x}
    return ids


BACKFILL_MARK = "creatives_backfill_done"


def spent_ads(root: Path) -> set[str]:
    """Every ad with any spend in the day or month files."""
    meta = Path(root) / "meta"
    ids = set()
    for f in ("insights_ad_daily.csv", "insights_ad_monthly.csv"):
        d = read(meta / f)
        if d is not None and not d.empty and {"ad_id", "spend"} <= set(d.columns):
            ids |= set(d[pd.to_numeric(d.spend, errors="coerce").fillna(0) > 0].ad_id)
    return {i for i in ids if i}


def backfill_ads(root: Path) -> set[str]:
    """Ads that ever spent and have no creatives.csv row yet (their creative id known, not reported missing)."""
    meta = Path(root) / "meta"
    cre = _held_creatives(meta)
    have = set(cre.ad_id) if cre is not None and "ad_id" in cre.columns else set()
    gone = set((_state(meta).get("creatives_missing") or {}))
    by_ad = _creative_of_ad(root)
    return {a for a in spent_ads(root) - have if by_ad.get(a) and by_ad[a] not in gone}


def _backfill_on(root: Path, backfill: bool | None) -> bool:
    return (not _state(Path(root) / "meta").get(BACKFILL_MARK)) if backfill is None else backfill


def _activity(meta: Path) -> pd.DataFrame | None:
    a = read(meta / "activity_log.csv")
    return None if a is None or a.empty or "datetime_ist" not in a.columns else a


def _event_level(event_type: str) -> str | None:
    e = str(event_type or "").lower()
    if e.startswith("campaign"):
        return "campaign"
    if e.startswith("ad set"):
        return "adset"
    if e.startswith("ad "):
        return "ad"
    return None


def structure_stamp(meta: Path, held: dict | None = None) -> str:
    """Activity events after this minute are new to the structure tables. Saved by the last structure ingest; before
    the first, the newest updated_time the tables hold (the moment of the full pull)."""
    st = _state(meta).get("structure_pulled_at")
    if st:
        return st
    held = held if held is not None else _held(meta)
    times = [_local_minute(r.get("updated_time")) for lvl in held.values() for r in lvl.values()]
    return max([t for t in times if t] or [""])


def new_structure_ids(root: Path, today: date | None = None) -> dict[str, list[str]]:
    """level -> ids seen recently (live list, daily rows, created events) that the tables do not hold."""
    today = today or date.today()
    meta = Path(root) / "meta"
    held, live = _held(meta), _live(root)
    seen = {lvl: set() for lvl in LEVELS}
    for lvl in LEVELS:
        for x in live[lvl]:
            seen[lvl].add(str(x.get("id") or ""))
            if lvl in ("adset", "ad"):
                seen["campaign"].add(str(x.get("campaign_id") or ""))
            if lvl == "ad":
                seen["adset"].add(str(x.get("adset_id") or ""))
    d = _recent_rows(meta, "insights_ad_daily.csv", today)
    if d is not None:
        for lvl, col in (("ad", "ad_id"), ("adset", "adset_id"), ("campaign", "campaign_id")):
            if col in d.columns:
                seen[lvl] |= set(d[col])
    c = _recent_rows(meta, "insights_campaign_daily.csv", today)
    if c is not None and "campaign_id" in c.columns:
        seen["campaign"] |= set(c.campaign_id)
    a = _activity(meta)
    if a is not None:
        stamp = structure_stamp(meta, held)
        for r in a[a.datetime_ist > stamp].to_dict("records"):
            lvl = _event_level(r.get("event_type"))
            if lvl and "created" in str(r.get("event_type")).lower():
                seen[lvl].add(str(r.get("object_id") or ""))
    gone = set((_state(meta).get("structure_missing") or {}))
    return {lvl: sorted(i for i in seen[lvl] if i and i.isdigit() and i not in held[lvl] and i not in gone) for lvl in LEVELS}


def edited_structure_ids(root: Path) -> dict[str, list[str]]:
    """level -> held ids with an edit event after the last structure pull and after the row's own updated_time."""
    meta = Path(root) / "meta"
    held = _held(meta)
    out = {lvl: set() for lvl in LEVELS}
    a = _activity(meta)
    if a is None:
        return {lvl: [] for lvl in LEVELS}
    stamp = structure_stamp(meta, held)
    for r in a[a.datetime_ist > stamp].to_dict("records"):
        ev = str(r.get("event_type") or "").lower()
        lvl, oid = _event_level(ev), str(r.get("object_id") or "")
        if not lvl or oid not in held[lvl] or not any(w in ev for w in EDIT_WORDS):
            continue
        if str(r.get("datetime_ist")) <= _local_minute(held[lvl][oid].get("updated_time")):
            continue                     # the held row was read after this edit
        out[lvl].add(oid)
    return {lvl: sorted(v) for lvl, v in out.items()}


# ------------------------------------------------------------------ plan items

def structure_items(root: Path, account_id: str, today: date | None = None) -> list[dict]:
    today = today or date.today()
    meta = Path(root) / "meta"
    new, edited = new_structure_ids(root, today), edited_structure_ids(root)
    stamp = structure_stamp(meta)
    out, part = [], _next_part(root, "structure")
    asked = {lvl: set() for lvl in LEVELS}      # saved to meta/incoming/ already (the media-plan hop asks again)
    for _, raw in _incoming(root, "structure"):
        inp = raw.get("input") or {}
        if inp.get("level") in asked:
            asked[inp["level"]] |= {str(i) for i in inp.get("object_ids") or []}
    for lvl in LEVELS:
        ids = sorted((set(new[lvl]) | set(edited[lvl])) - asked[lvl])
        for chunk in _chunks(ids, IDS_PER_CALL["structure"]):
            n_new = sum(1 for i in chunk if i in new[lvl])
            why = ", ".join(x for x in (f"{n_new} new {lvl}(s) seen in the live list or recent days" if n_new else "",
                                        f"{len(chunk) - n_new} {lvl}(s) edited since {stamp or 'the full pull'}"
                                        if len(chunk) - n_new else "") if x)
            args = {"ad_account_id": account_id.removeprefix("act_"), "level": lvl, "object_ids": chunk,
                    "fields": STRUCT_FIELDS[lvl], "include_additional_context": False,
                    "reporting_purpose": ["entity_lookup"], "advertiser_job": JOB}
            out.append({"item": "structure", "part": part, "tool": "ads_get_ad_entities", "args": args,
                        "window": [stamp[:10] or str(today), str(today)], "why": why + " (settings, targeting, creative id)"})
            part += 1
    return out


def _incoming_ads(root: Path) -> dict[str, dict]:
    out = {}
    for _, raw in _incoming(root, "structure"):
        if (raw.get("input") or {}).get("level") == "ad":
            for e in _list(_result(raw), "ad_entities"):
                out[str(e.get("id"))] = e
    return out


def _creative_of_ad(root: Path) -> dict[str, str]:
    meta = Path(root) / "meta"
    m = {k: str(r.get("creative_id") or "") for k, r in _held(meta)["ad"].items()}
    for a in _live(root)["ad"]:
        if a.get("creative_id"):
            m[str(a["id"])] = str(a["creative_id"])
    for k, e in _incoming_ads(root).items():
        if e.get("creative_id"):
            m[k] = str(e["creative_id"])
    return {k: v for k, v in m.items() if v and v not in ("None", "nan")}


def _held_creatives(meta: Path) -> pd.DataFrame | None:
    return read(meta / "creatives.csv")


def creative_items(root: Path, account_id: str, today: date | None = None, backfill: bool = False) -> list[dict]:
    meta = Path(root) / "meta"
    cre = _held_creatives(meta)
    held = set(cre.creative_id) if cre is not None and "creative_id" in cre.columns else set()
    held |= set((_state(meta).get("creatives_missing") or {}))
    for _, raw in _incoming(root, "creatives"):
        held |= {str(i) for i in (raw.get("input") or {}).get("creative_ids") or []}
    by_ad = _creative_of_ad(root)
    ads = recent_ads(root, today) | (backfill_ads(root) if backfill else set())
    want = sorted({by_ad[a] for a in ads if a in by_ad} - held)
    out, part = [], _next_part(root, "creatives")
    whose = "recent ads and every ad that ever spent (one-time backfill)" if backfill else "recent ads"
    for chunk in _chunks(want, IDS_PER_CALL["creatives"]):
        out.append({"item": "creatives", "part": part, "tool": "ads_get_creatives",
                    "args": {"creative_ids": chunk, "fields": CREATIVE_FIELDS, "advertiser_job": JOB},
                    "window": [str(today or date.today())] * 2,
                    "why": f"{len(chunk)} new creative(s) behind {whose} (copy, format, image and video ids)"})
        part += 1
    return out


def creative_assets(c: dict) -> tuple[list[str], list[str]]:
    """(image hashes, video ids) a creative shows. Catalogue creatives show feed products: none."""
    oss = c.get("object_story_spec") or {}
    if isinstance(oss, str):
        try:
            oss = json.loads(oss)
        except ValueError:
            oss = {}
    afs = c.get("asset_feed_spec") or {}
    ld, vd, pd_ = oss.get("link_data") or {}, oss.get("video_data") or {}, oss.get("photo_data") or {}
    if oss.get("template_data") or c.get("product_set_id"):
        return [], []
    children = lst(c.get("child_attachments")) or lst(ld.get("child_attachments"))
    hashes = [c.get("image_hash"), ld.get("image_hash"), pd_.get("image_hash")]
    hashes += [i.get("hash") for i in lst(afs.get("images")) if isinstance(i, dict)]
    hashes += [ch.get("image_hash") for ch in children if isinstance(ch, dict)]
    vids = [c.get("video_id"), vd.get("video_id")] + [v.get("video_id") for v in lst(afs.get("videos")) if isinstance(v, dict)]
    vids += [ch.get("video_id") for ch in children if isinstance(ch, dict)]
    h = list(dict.fromkeys(str(x) for x in hashes if x))
    v = list(dict.fromkeys(str(x) for x in vids if x))
    return h, v


def _row_assets(r: dict) -> tuple[list[str], list[str]]:
    """The same from a creatives.csv row."""
    if str(r.get("format") or "") == "catalog_dpa":
        return [], []
    c = {"image_hash": r.get("image_hash") or None, "video_id": None}
    for col, k in (("child_attachments_json", "child_attachments"), ("asset_feed_spec_json", "asset_feed_spec")):
        try:
            c[k] = json.loads(r.get(col)) if r.get(col) else None
        except ValueError:
            c[k] = None
    h, v = creative_assets(c)
    v = list(dict.fromkeys(v + _ids(r.get("video_ids"))))
    return h, v


def _assets_dir(root: Path) -> Path:
    return Path(root) / "creative_library" / "media" / "assets"


def held_media(root: Path) -> set[str]:
    """Asset ids saved once already: a file in media/assets (hash, video id, or its picture) or a media_index row."""
    d = _assets_dir(root)
    ids = set()
    for p in d.iterdir() if d.is_dir() else []:
        ids.add(p.stem.removesuffix("_picture"))
    idx = read(Path(root) / "creative_library" / "media" / "media_index.csv")
    if idx is not None and "asset_id" in idx.columns:
        ids |= set(idx.asset_id)
    return ids


def _ad_assets(root: Path, ads: set[str]) -> dict[str, tuple[str, list[str], list[str]]]:
    """ad -> (creative id, hashes, video ids), from creatives.csv and any creatives results not folded in yet."""
    meta = Path(root) / "meta"
    out = {}
    cre = _held_creatives(meta)
    if cre is not None and "ad_id" in cre.columns:
        for r in cre[cre.ad_id.isin(ads)].to_dict("records"):
            out[str(r["ad_id"])] = (str(r.get("creative_id") or ""), *_row_assets(r))
    pending = {}
    for _, raw in _incoming(root, "creatives"):
        for c in _list(_result(raw), "ad_creatives"):
            pending[str(c.get("id"))] = c
    if pending:
        by_ad = _creative_of_ad(root)
        for a in ads:
            cid = by_ad.get(a)
            if cid in pending:
                out[a] = (cid, *creative_assets(pending[cid]))
    return out


def media_items(root: Path, account_id: str, today: date | None = None, backfill: bool = False) -> list[dict]:
    meta = Path(root) / "meta"
    st = _state(meta)
    skip = held_media(root) | set(st.get("media_missing") or {})
    skip |= {k for k, v in (st.get("media_failed") or {}).items() if int((v or {}).get("tries", 0)) >= MEDIA_TRIES}
    for item, key in (("media_images", "hashes"), ("media_videos", "video_ids")):
        for _, raw in _incoming(root, item):
            skip |= {str(x) for x in (raw.get("input") or {}).get(key) or []}
    hashes, vids = set(), set()
    ads = recent_ads(root, today) | (spent_ads(root) if backfill else set())
    for _, h, v in _ad_assets(root, ads).values():
        hashes |= set(h)
        vids |= set(v)
    out = []
    acct = account_id.removeprefix("act_")
    for item, ids, key, fields, what in (("media_images", sorted(hashes - skip), "hashes", IMAGE_FIELDS, "image"),
                                         ("media_videos", sorted(vids - skip), "video_ids", VIDEO_FIELDS, "video")):
        part = _next_part(root, item)
        for chunk in _chunks(ids, IDS_PER_CALL[item]):
            out.append({"item": item, "part": part, "tool": "ads_get_ad_images" if what == "image" else "ads_get_ad_videos",
                        "args": {"ad_account_id": acct, key: chunk, "fields": fields, "advertiser_job": JOB},
                        "window": [str(today or date.today())] * 2,
                        "why": f"{len(chunk)} new {what}(s) of recent ads not saved on this computer (downloaded at ingest)"})
            part += 1
    return out


def followup_items(root: Path, account_id: str, today: date | None = None, backfill: bool | None = None) -> list[dict]:
    """Creatives and media that the results saved so far make known (the second and third hop of one nightly run).
    backfill None: on until the brand's one-time creative backfill is done (BACKFILL_MARK)."""
    on = _backfill_on(root, backfill)
    return creative_items(root, account_id, today, on) + media_items(root, account_id, today, on)


# ------------------------------------------------------------------ row builders (the full pull's shapes)

def targeting_summary(t) -> dict:
    t = t or {}
    geo = t.get("geo_locations") or {}
    xgeo = t.get("excluded_geo_locations") or {}
    ta = t.get("targeting_automation") or {}
    ca = lst(t.get("custom_audiences"))
    xca = lst(t.get("excluded_custom_audiences"))

    def aud(a):
        lal = "|LAL" if (a.get("lookalike_type") not in (None, "None") or a.get("is_lookalike_container")) else ""
        return f"{a.get('name')} [{a.get('id')}|{a.get('subtype')}{lal}]"
    lal = [a for a in ca if (a.get("subtype") == "LOOKALIKE" or a.get("lookalike_type") not in (None, "None")
                             or "lookalike" in str(a.get("name", "")).lower())]
    flex = [f"{k}:{it.get('name') if isinstance(it, dict) else it}"
            for fs in lst(t.get("flexible_spec")) for k, v in (fs or {}).items() for it in lst(v)]
    excl = [f"{k}:{it.get('name') if isinstance(it, dict) else it}" for k, v in (t.get("exclusions") or {}).items() for it in lst(v)]
    g = lst(t.get("genders"))
    gender = "all" if not g else ",".join({1: "male", 2: "female"}.get(int(x), str(x)) for x in g)
    pp = lst(t.get("publisher_platforms"))
    j = lambda k: ",".join(map(str, lst(t.get(k)))) or None
    return {
        "age_min": t.get("age_min"), "age_max": t.get("age_max"), "age_range_suggestion": js(t.get("age_range")),
        "genders": gender,
        "geo_countries": ",".join(map(str, lst(geo.get("countries")))) or None,
        "geo_regions": "; ".join(f"{x.get('name')}" for x in lst(geo.get("regions"))) or None,
        "geo_cities": "; ".join(f"{x.get('name')}" for x in lst(geo.get("cities"))) or None,
        "geo_other": js({k: v for k, v in geo.items() if k not in ("countries", "regions", "cities", "location_types")}),
        "geo_location_types": ",".join(lst(geo.get("location_types"))) or None,
        "excluded_geo": js(xgeo),
        "advantage_audience": (ta.get("advantage_audience") if ta else None),
        "targeting_automation": js(ta),
        "custom_audiences": "; ".join(aud(a) for a in ca) or None,
        "n_custom_audiences": len(ca),
        "lookalike_audiences": "; ".join(a.get("name", "") for a in lal) or None,
        "excluded_custom_audiences": "; ".join(aud(a) for a in xca) or None,
        "detailed_targeting": "; ".join(flex) or None,
        "detailed_exclusions": "; ".join(excl) or None,
        "targeting_relaxation_types": js(t.get("targeting_relaxation_types")),
        "locales": js(t.get("locales")),
        "placements_mode": "manual" if pp else "advantage_plus_placements",
        "publisher_platforms": ",".join(pp) or None,
        **{k: j(k) for k in ("facebook_positions", "instagram_positions", "messenger_positions", "audience_network_positions",
                             "threads_positions", "device_platforms", "effective_publisher_platforms",
                             "effective_facebook_positions", "effective_instagram_positions", "effective_device_platforms")},
        "targeting_json": js(t),
    }


def campaign_row(c: dict) -> dict:
    po = c.get("promoted_object") or {}
    db, lb = num(c.get("daily_budget")), num(c.get("lifetime_budget"))
    return {"campaign_id": str(c["id"]), "campaign_name": c.get("name"), "objective": c.get("objective"),
            "status": c.get("status"), "effective_status": c.get("effective_status"), "buying_type": c.get("buying_type"),
            "smart_promotion_type": c.get("smart_promotion_type"),
            "budget_level": "CBO (campaign budget)" if (db or lb) else "ABO (ad set budget)",
            "daily_budget": db, "lifetime_budget": lb, "spend_cap": num(c.get("spend_cap")),
            "budget_remaining": num(c.get("budget_remaining")), "bid_strategy": c.get("bid_strategy"),
            "pacing_type": js(c.get("pacing_type")), "attribution_setting": c.get("attribution_setting"),
            "product_catalog_id": po.get("product_catalog_id"), "promoted_object": js(po),
            "special_ad_category_country": js(c.get("special_ad_category_country")),
            "created_time": c.get("created_time"), "start_time": c.get("start_time"), "stop_time": c.get("stop_time"),
            "updated_time": c.get("updated_time")}


def adset_row(a: dict) -> dict:
    po = a.get("promoted_object") or {}
    r = {"adset_id": str(a["id"]), "adset_name": a.get("name"), "campaign_id": a.get("campaign_id"),
         "campaign_name": a.get("campaign_name"), "status": a.get("status"), "effective_status": a.get("effective_status"),
         "optimization_goal": a.get("optimization_goal"), "billing_event": a.get("billing_event"),
         "bid_strategy": a.get("bid_strategy"), "bid_amount": num(a.get("bid_amount")), "bid_constraints": js(a.get("bid_constraints")),
         "daily_budget": num(a.get("daily_budget")), "lifetime_budget": num(a.get("lifetime_budget")),
         "daily_min_spend_target": num(a.get("daily_min_spend_target")), "daily_spend_cap": num(a.get("daily_spend_cap")),
         "budget_remaining": num(a.get("budget_remaining")), "pacing_type": js(a.get("pacing_type")),
         "attribution_setting": a.get("attribution_setting"), "attribution_spec": js(a.get("attribution_spec")),
         "conversion_event": po.get("custom_event_type"), "pixel_id": po.get("pixel_id"), "pixel_rule": po.get("pixel_rule"),
         "product_set_id": po.get("product_set_id"), "promoted_object": js(po),
         "destination_type": a.get("destination_type"), "is_dynamic_creative": a.get("is_dynamic_creative"),
         "frequency_control_specs": js(a.get("frequency_control_specs")),
         "created_time": a.get("created_time"), "start_time": a.get("start_time"), "end_time": a.get("end_time"),
         "updated_time": a.get("updated_time")}
    r.update(targeting_summary(a.get("targeting")))
    return r


def ad_row(a: dict) -> dict:
    return {"ad_id": str(a["id"]), "ad_name": a.get("name"), "adset_id": a.get("adset_id"), "adset_name": a.get("adset_name"),
            "campaign_id": a.get("campaign_id"), "campaign_name": a.get("campaign_name"), "status": a.get("status"),
            "effective_status": a.get("effective_status"), "creative_id": a.get("creative_id"), "objective": a.get("objective"),
            "attribution_setting": a.get("attribution_setting"), "conversion_domain": a.get("conversion_domain"),
            "bid_amount": num(a.get("bid_amount")), "image_template_id": a.get("image_template_id"),
            "created_time": a.get("created_time"), "updated_time": a.get("updated_time")}


ROW = {"campaign": campaign_row, "adset": adset_row, "ad": ad_row}
SEP = " ||| "


def _uniq(xs):
    out = []
    for x in xs:
        if x not in (None, "") and x not in out:
            out.append(x)
    return out


def creative_row(ad: dict, c: dict, vid_len: dict, dynamic: bool) -> dict:
    """One creatives.csv row: the ad's ids plus its creative's copy, format and media ids."""
    oss = c.get("object_story_spec") or {}
    afs = c.get("asset_feed_spec") or {}
    ld, vd, td = oss.get("link_data") or {}, oss.get("video_data") or {}, oss.get("template_data") or {}
    children = lst(c.get("child_attachments")) or lst(ld.get("child_attachments"))
    cta = lambda d: (d.get("call_to_action") or {})
    bodies = _uniq([ld.get("message"), vd.get("message"), td.get("message"), c.get("body")] + [b.get("text") for b in lst(afs.get("bodies"))])
    titles = _uniq([ld.get("name"), vd.get("title"), td.get("name"), c.get("title")] + [b.get("text") for b in lst(afs.get("titles"))])
    descs = _uniq([ld.get("description"), ld.get("link_description"), vd.get("link_description"), td.get("description"),
                   td.get("link_description"), c.get("description")] + [b.get("text") for b in lst(afs.get("descriptions"))])
    ctas = _uniq([cta(ld).get("type"), cta(vd).get("type"), cta(td).get("type"), c.get("call_to_action_type")]
                 + lst(afs.get("call_to_action_types")) + [ch.get("call_to_action_type") for ch in children if isinstance(ch, dict)])
    urls = _uniq([ld.get("link"), (cta(vd).get("value") or {}).get("link"), td.get("link"), (cta(ld).get("value") or {}).get("link"),
                  c.get("link_url")] + [u.get("website_url") for u in lst(afs.get("link_urls"))])
    child_urls = _uniq([ch.get("link") for ch in children if isinstance(ch, dict)])
    vids = _uniq([str(x) for x in [vd.get("video_id"), c.get("video_id")] + [v.get("video_id") for v in lst(afs.get("videos"))]
                  + [ch.get("video_id") for ch in children if isinstance(ch, dict)] if x])
    n_img = len(lst(afs.get("images"))) + (1 if (ld.get("image_hash") or c.get("image_hash")) and not children else 0)
    fmts = lst(afs.get("ad_formats"))
    opt = afs.get("optimization_type")
    enh = [e.get("feature") for e in lst(c.get("advantage_plus_creative_enhancements")) if isinstance(e, dict)]
    if td or c.get("product_set_id"):
        fmt = "catalog_dpa"
    elif dynamic:
        fmt = "dynamic_creative"
    elif children or any("CAROUSEL" in str(f) for f in fmts):
        fmt = "carousel"
    elif opt == "DEGREES_OF_FREEDOM" and (len(lst(afs.get("images"))) + len(lst(afs.get("videos")))) > 1:
        fmt = "flexible"
    elif vids or c.get("object_type") == "VIDEO":
        fmt = "video"
    elif n_img or c.get("image_url"):
        fmt = "single_image"
    else:
        fmt = "unknown"
    return {**{k: ad.get(k) for k in AD_COLS}, "creative_id": ad.get("creative_id"), "creative_name": c.get("name"),
            "creative_found": bool(c), "object_type": c.get("object_type"), "format": fmt,
            "asset_optimization_type": opt, "ad_formats": ",".join(map(str, fmts)) or None,
            "placement_customized": opt == "PLACEMENT",
            "n_primary_texts": len(bodies), "primary_text": SEP.join(bodies) or None,
            "n_headlines": len(titles), "headline": SEP.join(titles) or None,
            "description": SEP.join(descs) or None, "cta": ",".join(ctas) or None,
            "destination_url": SEP.join(urls) or None, "carousel_card_urls": SEP.join(child_urls) or None,
            "display_link": c.get("display_link") or ld.get("caption") or td.get("caption"),
            "url_tags": c.get("url_tags"),
            "n_images": n_img, "n_videos": len(vids), "n_carousel_cards": len(children),
            "video_ids": ",".join(vids) or None,
            "video_lengths_s": ",".join("" if vid_len.get(v) in (None, "") else str(vid_len.get(v)) for v in vids) or None,
            "thumbnail_url": c.get("thumbnail_url"), "image_url": c.get("image_url") or vd.get("image_url"),
            "image_hash": c.get("image_hash") or ld.get("image_hash"),
            "product_set_id": c.get("product_set_id"), "image_template_id": c.get("image_template_id"),
            "advantage_plus_creative_enhancements": ",".join(e for e in enh if e) or None,
            "advantage_plus_creative_on": "advantage_plus_creative" in enh or opt == "DEGREES_OF_FREEDOM",
            "page_id": oss.get("page_id"), "instagram_user_id": c.get("instagram_user_id") or oss.get("instagram_user_id"),
            "effective_object_story_id": c.get("effective_object_story_id"),
            "effective_instagram_media_id": c.get("effective_instagram_media_id"),
            "source_instagram_media_id": c.get("source_instagram_media_id"),
            "creative_status": c.get("status"),
            "child_attachments_json": js(children), "asset_feed_spec_json": js(afs)}


# ------------------------------------------------------------------ ingest: structure

def _headers(today: date) -> dict[str, list[str]]:
    from core.connect.meta_pull import structure_headers
    m = today.year * 12 + today.month - 1 - 36
    return structure_headers(date(m // 12, m % 12 + 1, 1), today - timedelta(days=1))


def _spend_col(cols: list[str]) -> str | None:
    return next((c for c in cols if re.fullmatch(r"spend_\d{4}_\d{2}_\d{2}_to_\d{4}_\d{2}_\d{2}", c)), None)


def _spend_value(col: str | None, created) -> str:
    """A new object's window spend: 0 when it was created after the window ended, else unknown (blank)."""
    if not col:
        return ""
    end = col.rsplit("_to_", 1)[1].replace("_", "-")
    return "0.0" if str(created or "")[:10] > end else ""


def _rollups(meta: Path, campaigns: set[str], adsets: set[str]) -> None:
    """The campaign and ad-set summary columns, again for the rows a structure ingest touched."""
    ads, sets_, camps = read(meta / "ads.csv"), read(meta / "adsets.csv"), read(meta / "campaigns.csv")
    if sets_ is not None and adsets:
        n_ads = ads.groupby("adset_id").size().to_dict() if ads is not None else {}
        cinfo = {r["campaign_id"]: r for r in camps.to_dict("records")} if camps is not None else {}
        rows = []
        for r in sets_[sets_.adset_id.isin(adsets)].to_dict("records"):
            c = cinfo.get(r.get("campaign_id")) or {}
            rows.append({**r, "n_ads": _s(n_ads.get(r["adset_id"]), True) if r["adset_id"] in n_ads else "",
                         "budget_level": c.get("budget_level", r.get("budget_level", "")),
                         "objective": c.get("objective", r.get("objective", ""))})
        _upsert(meta / "adsets.csv", rows, "adset_id", list(sets_.columns))
        sets_ = read(meta / "adsets.csv")
    if camps is not None and campaigns:
        rows = []
        for r in camps[camps.campaign_id.isin(campaigns)].to_dict("records"):
            s = sets_[sets_.campaign_id == r["campaign_id"]] if sets_ is not None else pd.DataFrame()
            j = lambda col: ",".join(sorted({x for x in s[col] if x})) if len(s) and col in s.columns else ""
            n = int((ads.campaign_id == r["campaign_id"]).sum()) if ads is not None else 0
            rows.append({**r, "n_adsets": _s(float(len(s)), True) if len(s) else "", "adset_optimization_goals": j("optimization_goal"),
                         "adset_conversion_events": j("conversion_event"), "adset_attribution_settings": j("attribution_setting"),
                         "n_ads": _s(float(n), True) if n else ""})
        _upsert(meta / "campaigns.csv", rows, "campaign_id", list(camps.columns))


def ingest_structure(root: Path, raws: list[dict], today: date | None = None) -> dict:
    """Fold structure results into campaigns.csv, adsets.csv and ads.csv (by id), then the summary columns. Must run
    before this run's activity log is folded in: the structure stamp moves to the newest event the plan could see."""
    today = today or date.today()
    meta = Path(root) / "meta"
    heads = _headers(today)
    got = {lvl: {} for lvl in LEVELS}
    asked = {lvl: set() for lvl in LEVELS}
    for raw in raws:
        lvl = (raw.get("input") or {}).get("level")
        if lvl not in got:
            continue
        asked[lvl] |= {str(i) for i in (raw.get("input") or {}).get("object_ids") or []}
        for e in _list(_result(raw), "ad_entities"):
            if e.get("id"):
                got[lvl][str(e["id"])] = e
    held = _held(meta)
    stats, touched = {}, {lvl: set() for lvl in LEVELS}
    for lvl in LEVELS:
        f, key = FILES[lvl]
        old = read(meta / f)
        cols = list(old.columns) if old is not None else heads[f]
        sc = _spend_col(cols)
        rows = []
        for i, e in got[lvl].items():
            r = ROW[lvl](e)
            if sc:
                r[sc] = held[lvl][i].get(sc, "") if i in held[lvl] else _spend_value(sc, e.get("created_time"))
            for c, v in (held[lvl].get(i) or {}).items():   # columns the lookup does not carry (summaries) stay
                r.setdefault(c, v)
            rows.append(r)
            touched[lvl].add(i)
        stats[lvl] = _upsert(meta / f, rows, key, cols) if rows else {"added": 0, "changed": 0}
    now = _held(meta)
    ads = {k: r for k, r in now["ad"].items() if k in touched["ad"]}
    sets_ = now["adset"]
    adsets = touched["adset"] | {str(r.get("adset_id")) for r in ads.values()}
    camps = touched["campaign"] | {str(r.get("campaign_id")) for r in ads.values()} | \
        {str(sets_[s].get("campaign_id")) for s in touched["adset"] if s in sets_}
    _rollups(meta, camps, adsets)
    st = _state(meta)
    missing = st.setdefault("structure_missing", {})
    for lvl in LEVELS:
        for i in asked[lvl] - set(got[lvl]):
            missing[i] = f"{lvl} not returned on {today}"
    a = _activity(meta)
    st["structure_pulled_at"] = max([structure_stamp(meta), str(a.datetime_ist.max()) if a is not None else ""])
    _save_state(meta, st)
    stats["creatives_copied"] = sync_creative_rows(root, {})
    stats["not_returned"] = sum(len(asked[lvl] - set(got[lvl])) for lvl in LEVELS)
    return stats


# ------------------------------------------------------------------ ingest: creatives

def _video_lengths(root: Path) -> dict[str, str]:
    idx = read(Path(root) / "creative_library" / "media" / "media_index.csv")
    if idx is None or "video_length_s" not in idx.columns:
        return {}
    return {r["asset_id"]: r["video_length_s"] for r in idx.to_dict("records") if r.get("video_length_s")}


def sync_creative_rows(root: Path, new: dict[str, dict]) -> int:
    """creatives.csv rows for ads that have none (or whose creative changed): from a creative just fetched, or copied
    from another ad's row on the same creative. Returns rows written."""
    meta = Path(root) / "meta"
    ads = read(meta / "ads.csv")
    if ads is None or ads.empty:
        return 0
    cre = _held_creatives(meta)
    have = {r["ad_id"]: r for r in cre.to_dict("records")} if cre is not None else {}
    donor = {}
    for r in have.values():
        donor.setdefault(str(r.get("creative_id")), r)
    sets_ = read(meta / "adsets.csv")
    dyn = {r["adset_id"]: str(r.get("is_dynamic_creative")) == "True" for r in sets_.to_dict("records")} if sets_ is not None else {}
    vlen = _video_lengths(root)
    from core.connect.meta_pull import HEADERS
    cols = list(cre.columns) if cre is not None else HEADERS["creatives.csv"]
    rows = []
    for ad in ads.to_dict("records"):
        cid = str(ad.get("creative_id") or "")
        if not cid or (ad["ad_id"] in have and str(have[ad["ad_id"]].get("creative_id")) == cid):
            continue
        if cid in new:
            rows.append(creative_row(ad, new[cid], vlen, dyn.get(ad.get("adset_id"), False)))
        elif cid in donor:
            rows.append({**donor[cid], **{k: ad.get(k) or "" for k in AD_COLS}, "creative_id": cid})
    if not rows:
        return 0
    r = _upsert(meta / "creatives.csv", rows, "ad_id", cols)
    return r["added"] + r["changed"]


def ingest_creatives(root: Path, raws: list[dict], today: date | None = None) -> dict:
    today = today or date.today()
    meta = Path(root) / "meta"
    got, asked = {}, set()
    for raw in raws:
        asked |= {str(i) for i in (raw.get("input") or {}).get("creative_ids") or []}
        for c in _list(_result(raw), "ad_creatives"):
            if c.get("id"):
                got[str(c["id"])] = c
    before = read(meta / "creatives.csv")
    n0 = 0 if before is None else len(before)
    sync_creative_rows(root, got)
    after = read(meta / "creatives.csv")
    st = _state(meta)
    miss = st.setdefault("creatives_missing", {})
    for i in asked - set(got):
        miss[i] = f"not returned on {today}"
    _save_state(meta, st)
    if not backfill_ads(root):        # every ad that ever spent has its creative row (or Meta no longer has it)
        st = _state(meta)
        st[BACKFILL_MARK] = True
        _save_state(meta, st)
    mapped = map_ad_media(root, today)
    return {"creatives": len(got), "rows_added": (0 if after is None else len(after)) - n0,
            "not_returned": len(asked - set(got)), **mapped}


# ------------------------------------------------------------------ ingest: media

def host_ok(url: str) -> bool:
    try:
        p = urllib.parse.urlparse(str(url))
    except ValueError:
        return False
    h = (p.hostname or "").lower()
    return p.scheme == "https" and any(h == s or h.endswith("." + s) for s in HOSTS)


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not host_ok(newurl):
            raise urllib.error.URLError(f"redirect to a host that is not Meta's: {urllib.parse.urlparse(newurl).hostname}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urllib_download(url: str, cap: int) -> bytes:
    """The bytes behind one of Meta's media links: https, Meta's own hosts only (redirects too), at most `cap` bytes."""
    if not host_ok(url):
        raise ValueError("not a Meta media link")
    opener = urllib.request.build_opener(_SafeRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": "media-library/1.0"})
    with opener.open(req, timeout=120) as resp:
        n = resp.headers.get("Content-Length")
        if n and n.isdigit() and int(n) > cap:
            raise ValueError(f"file is {int(n) // MB} MB, over the {cap // MB} MB cap")
        buf = bytearray()
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            buf += chunk
            if len(buf) > cap:
                raise ValueError(f"file is over the {cap // MB} MB cap")
    return bytes(buf)


def fetch(download: Callable[[str, int], bytes], url: str, kind: str) -> bytes:
    """Whatever downloader is used, the host and size rules hold."""
    if not host_ok(url):
        raise ValueError("not a Meta media link")
    cap = CAPS[kind]
    b = download(url, cap)
    if len(b) > cap:
        raise ValueError(f"file is over the {cap // MB} MB cap")
    if not b:
        raise ValueError("empty file")
    return b


def sniff(b: bytes, fallback: str) -> str:
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if b[:3] == b"\xff\xd8\xff":
        return "jpg"
    if b[:4] == b"GIF8":
        return "gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "webp"
    if b[4:8] == b"ftyp":
        return "avif" if b[8:12] in (b"avif", b"avis") else "mp4"
    return fallback


def _append_index(root: Path, rows: list[dict]) -> None:
    if not rows:
        return
    p = Path(root) / "creative_library" / "media" / "media_index.csv"
    old = read(p)
    cols = list(old.columns) if old is not None else MEDIA_INDEX_COLS
    shas = list(old.sha256) if old is not None and "sha256" in old.columns else []
    for r in rows:
        shas.append(r["sha256"])
        r["n_files_same_sha256"] = shas.count(r["sha256"])
    p.parent.mkdir(parents=True, exist_ok=True)
    new_file = not p.exists()
    with p.open("a", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        if new_file:
            w.writeheader()
        for r in rows:
            w.writerow({c: _s(r.get(c)) for c in cols})


def _save(root: Path, name: str, b: bytes) -> tuple[str, str]:
    d = _assets_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(b)
    return f"media/assets/{name}", hashlib.sha256(b).hexdigest()


def ingest_media(root: Path, images: list[dict], videos: list[dict], download=None, today: date | None = None) -> dict:
    """Download each new image and video once, right away (Meta's links expire), index it, then map ads to it."""
    today = today or date.today()
    download = download or urllib_download
    meta = Path(root) / "meta"
    held = held_media(root)
    st = _state(meta)
    missing, failed = st.setdefault("media_missing", {}), st.setdefault("media_failed", {})
    index, out = [], {"images_saved": 0, "videos_saved": 0, "pictures_saved": 0, "failed": 0, "not_returned": 0}

    def fail(aid, err):
        f = failed.setdefault(aid, {"tries": 0})
        f["tries"] = int(f.get("tries", 0)) + 1
        f["error"] = str(err)[:160]
        out["failed"] += 1

    for kind, raws, key, lkey in (("image", images, "hashes", "ad_images"), ("video", videos, "video_ids", "ad_videos")):
        asked, got = set(), {}
        for raw in raws:
            asked |= {str(i) for i in (raw.get("input") or {}).get(key) or []}
            r = _result(raw)
            for x in _list(r, lkey):
                aid = str(x.get("hash") if kind == "image" else x.get("id") or "")
                if aid:
                    got[aid] = x
            for u in r.get("unresolved_video_ids") or []:
                missing[str(u)] = f"video not resolved on {today}"
        for aid in sorted(asked - set(got)):
            missing.setdefault(aid, f"{kind} not returned on {today}")
            out["not_returned"] += 1
        for aid, x in sorted(got.items()):
            if aid in held:
                continue
            if kind == "image":
                url, src = (x.get("download_url"), "ads_get_ad_images download_url (original)") if x.get("download_url") \
                    else (x.get("url"), "ads_get_ad_images url")
                if not url:
                    missing[aid] = f"image has no link on {today}"
                    continue
                try:
                    b = fetch(download, url, "image")
                except Exception as e:
                    fail(aid, e)
                    continue
                file, sha = _save(root, f"{aid}.{sniff(b, 'jpg')}", b)
                index.append({"file": file, "asset_id": aid, "kind": "image", "source": src, "bytes": len(b), "sha256": sha,
                              "width": x.get("width"), "height": x.get("height"), "title_or_name": x.get("name")})
                out["images_saved"] += 1
                failed.pop(aid, None)
                continue
            saved_any, err = False, None
            if x.get("picture"):
                try:
                    b = fetch(download, x["picture"], "video_picture")
                    file, sha = _save(root, f"{aid}_picture.{sniff(b, 'jpg')}", b)
                    index.append({"file": file, "asset_id": aid, "kind": "video_picture",
                                  "source": "ads_get_ad_videos picture (small thumbnail)", "bytes": len(b), "sha256": sha,
                                  "title_or_name": x.get("title")})
                    out["pictures_saved"] += 1
                    saved_any = True
                except Exception as e:
                    err = e
            if x.get("download_hd_url"):
                try:
                    b = fetch(download, x["download_hd_url"], "video")
                    file, sha = _save(root, f"{aid}.mp4", b)
                    index.append({"file": file, "asset_id": aid, "kind": "video", "source": "ads_get_ad_videos download_hd_url",
                                  "bytes": len(b), "sha256": sha, "video_length_s": x.get("length"),
                                  "title_or_name": x.get("title")})
                    out["videos_saved"] += 1
                    saved_any = True
                except Exception as e:
                    err = e
            if saved_any:
                failed.pop(aid, None)
            elif err is not None:
                fail(aid, err)
            else:
                missing[aid] = f"video has no picture or download link on {today}"
    _append_index(root, index)
    _save_state(meta, st)
    _fill_video_lengths(root, {x["asset_id"]: x.get("video_length_s") for x in index if x.get("video_length_s")})
    out.update(map_ad_media(root, today))
    return out


def _fill_video_lengths(root: Path, lengths: dict) -> None:
    """creatives.csv video_lengths_s for rows whose videos were just measured (blank ones only)."""
    if not lengths:
        return
    meta = Path(root) / "meta"
    cre = _held_creatives(meta)
    if cre is None or "video_lengths_s" not in cre.columns:
        return
    rows = []
    for r in cre.to_dict("records"):
        v = _ids(r.get("video_ids"))
        if v and any(x in lengths for x in v) and not str(r.get("video_lengths_s") or "").replace(",", ""):
            rows.append({**r, "video_lengths_s": ",".join(_s(lengths.get(x)) for x in v)})
    if rows:
        _upsert(meta / "creatives.csv", rows, "ad_id", list(cre.columns))


def _asset_files(root: Path) -> dict[str, Path]:
    d = _assets_dir(root)
    return {p.name: p for p in d.iterdir()} if d.is_dir() else {}


def map_ad_media(root: Path, today: date | None = None) -> dict:
    """media/ad_media.csv: recent ads (and ads mapped before) -> the saved files of their images and videos, plus one
    thumbnail per ad in outputs/report/img/<ad_id>.<ext> when it has none. Nothing is fetched here."""
    root = Path(root)
    p = root / "creative_library" / "media" / "ad_media.csv"
    old = read(p)
    ads = recent_ads(root, today) | (set(old.ad_id) if old is not None else set())
    files = _asset_files(root)
    by_stem: dict[str, list[str]] = {}
    for name in files:
        by_stem.setdefault(Path(name).stem, []).append(name)
    rows, thumbs = [], 0
    tdir = Path(root, *THUMB_DIR)
    for ad, (cid, hashes, vids) in sorted(_ad_assets(root, ads).items()):
        local = []
        for h in hashes:
            local += [f"media/assets/{n}" for n in sorted(by_stem.get(h, []))]
        for v in vids:
            local += [f"media/assets/{n}" for n in sorted(by_stem.get(v, []) + by_stem.get(v + "_picture", []))]
        if not local:
            continue
        rows.append({"ad_id": ad, "creative_id": cid, "image_hashes": "|".join(hashes), "video_ids": "|".join(vids),
                     "local_files": "|".join(local), "mapped": str(today or date.today())})
        if not any((tdir / f"{ad}{e}").is_file() for e in (".jpg", ".jpeg", ".png", ".webp")):
            pics = [x for x in local if Path(x).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")]
            pics.sort(key=lambda x: "_picture" not in x)          # a video's own picture first
            if pics:
                src = root / "creative_library" / pics[0]
                tdir.mkdir(parents=True, exist_ok=True)
                ext = src.suffix.lower()
                shutil.copyfile(src, tdir / f"{ad}{'.jpg' if ext == '.jpeg' else ext}")
                thumbs += 1
    if old is not None:                      # rows that did not change keep their first mapped date
        was = {r["ad_id"]: r for r in old.to_dict("records")}
        rows = [r for r in rows if r["ad_id"] not in was or
                any(str(was[r["ad_id"]].get(c, "")) != str(r[c]) for c in AD_MEDIA_COLS if c != "mapped")]
    if rows:
        _upsert(p, rows, "ad_id", AD_MEDIA_COLS)
    return {"ads_mapped": len(rows), "thumbnails_written": thumbs}
