"""The creative library for any brand, built only from files already on disk: which ads spent enough to learn from,
what each one cost and earned over its life, which local media files show it, and every text it ran.

    python -m core.connect.creative_library clients/<brand> [--min-spend 40000]

Reads (all optional except the ad-month file; nothing is fetched):
    meta/insights_ad_monthly.csv          ad x month results (the sums)          required
    meta/insights_ad_daily.csv            first and last spend day; 3-second plays when the pull has them
    meta/insights_ad_lifetime.csv         a true lifetime pull, when one exists: reach, frequency, cost per 3-second play
    meta/insights_ad_lifetime_by_asset.csv  per-asset cost per 3-second play, the fallback for 3-second plays
    meta/ads.csv, meta/creatives.csv      names, status, format, copy, video ids, image hashes, asset feed, carousel cards
    meta/insights_account_daily.csv       the account total, for the reconciliation
    creative_library/media/assets/*       downloaded media, named <video_id>.mp4, <image_hash>.<ext>, <video_id>_picture.*
    creative_library/media/ad_media.csv   ad -> files mapped by the media step (core/connect/meta_structure.py)
    creative_library/local_matches.csv    Meta asset id -> the stored file with the same footage (owner's own files)
Writes creative_library/
    ad_lifetime.csv      one row per ad with spend: lifetime metrics, first and last spend month and day
    ad_monthly.csv       month rows of the selected ads, with rates and month_index (0 = first month)
    manifest.csv         the selected ads (lifetime spend >= tuning creative.library_min_spend): ids, format, asset ids,
                         local files, media_status, assets_not_stored, video length, lifetime metrics and rates
    copy/meta_ad_copies.csv   every ad's texts: the base copy, each dynamic-creative variant and each carousel card
    copy/unique_copies.csv    each distinct text with the ads, spend and results behind it
    copy/ALL_COPIES.md        every distinct primary text, newest year first, best spenders first
    README.md            what was built, the threshold, media coverage and the spend reconciliation
    .built_by.json       the marker: a library without it (built by hand or by brand scripts) is never overwritten

Media this step cannot find is listed per ad (media_status, assets_not_stored), never downloaded here. Conversions are
Meta-attributed. Reach is not additive across months, so without a lifetime pull `reach` is the largest single month
(a floor) and frequency stays blank.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from core.engine import currency as _cur

MARKER = ".built_by.json"
BUILDER = "core.connect.creative_library"
OWNED = ("ad_lifetime.csv", "ad_monthly.csv", "manifest.csv", "copy/meta_ad_copies.csv", "copy/unique_copies.csv",
         "copy/ALL_COPIES.md", "README.md")
SUM = ["spend", "impressions", "clicks_all", "link_clicks", "landing_page_views", "website_landing_page_views", "add_to_cart",
       "initiate_checkout", "purchases", "purchase_value", "video_plays", "video_2s_continuous_plays", "thruplays",
       "video_p25", "video_p50", "video_p75", "video_p95", "video_p100"]
VIDEO_EXT = (".mp4", ".mov", ".webm", ".m4v")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif")
LIFE_COLS = ["ad_id", "ad_name", "adset_id", "adset_name", "campaign_id", "campaign_name", "objective", "created_time", "status",
             "effective_status", "attribution_setting", "creative_id", "format", "spend", "impressions", "reach", "frequency",
             "clicks_all", "link_clicks", "ctr_all_pct", "cpm", "cpc_all", "landing_page_views", "website_landing_page_views",
             "add_to_cart", "initiate_checkout", "purchases", "purchase_value", "video_plays", "cost_per_3s_play",
             "video_3s_plays_derived", "video_3s_source", "video_2s_continuous_plays", "thruplays", "video_p25", "video_p50",
             "video_p75", "video_p95", "video_p100", "video_avg_watch_time_s", "roas", "cpa", "first_spend_month",
             "last_spend_month", "n_spend_months", "first_spend_date", "last_spend_date"]
MAN_COLS = ["spend_rank", "ad_id", "ad_name", "campaign_id", "campaign_name", "adset_id", "adset_name", "objective", "created_time",
            "effective_status", "creative_id", "format_detail", "media_type", "asset_optimization_type", "ad_formats", "n_bodies",
            "n_titles", "video_ids", "image_hashes", "poster_image_hashes", "product_set_id", "product_set_name", "local_files",
            "poster_files", "dpa_preview_files", "assets_not_stored", "media_status", "video_length_s", "video_lengths_s",
            "first_spend_month", "last_spend_month", "n_spend_months", "spend", "share_of_account_spend", "impressions", "reach",
            "frequency", "clicks_all", "link_clicks", "landing_page_views", "add_to_cart", "initiate_checkout", "purchases",
            "purchase_value", "video_plays", "video_3s_plays_derived", "video_2s_continuous_plays", "thruplays", "video_p25",
            "video_p50", "video_p75", "video_p95", "video_p100", "video_avg_watch_time_s", "hook_rate_3s", "hook_rate_2s",
            "hook_rate_plays", "hold_rate_3s", "hold_rate_2s", "thruplay_rate", "p25_rate", "p50_rate", "p75_rate", "p100_rate",
            "ctr_all_pct", "link_ctr", "cpm", "cpc_all", "cpc_link", "lpv_rate", "atc_rate", "checkout_rate", "purchase_cvr_lpv",
            "aov", "cpa", "roas"]
COPY_COLS = ["ad_id", "ad_name", "campaign_id", "campaign_name", "created_time", "first_spend_date", "last_spend_date", "format",
             "variant", "body", "title", "description", "cta", "link", "url_tags", "lifetime_spend", "purchases", "purchase_value",
             "roas", "creative_id"]
UNIQ_COLS = ["text_type", "copy_hash", "text", "n_ads", "n_ads_with_spend", "total_spend", "purchases", "purchase_value",
             "spend_weighted_roas", "cpa", "first_seen", "last_seen", "first_seen_basis", "formats", "top_ads"]


# ------------------------------------------------------------------ small helpers

def _csv(p: Path) -> pd.DataFrame | None:
    if not p.exists() or not p.stat().st_size:
        return None
    return pd.read_csv(p, dtype=str, keep_default_na=False, na_values=[""])


def _num(df: pd.DataFrame, cols) -> pd.DataFrame:
    for c in cols:
        df[c] = pd.to_numeric(df[c], errors="coerce") if c in df else np.nan
    return df


def _div(a, b):
    a = pd.to_numeric(pd.Series(a), errors="coerce") if not isinstance(a, pd.Series) else a.astype(float)
    b = pd.to_numeric(pd.Series(b), errors="coerce") if not isinstance(b, pd.Series) else b.astype(float)
    return (a / b.where(b > 0)).replace([np.inf, -np.inf], np.nan)


def _ids(v) -> list[str]:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return []
    return [x for x in re.split(r"[,|;\s]+", str(v)) if x and x.lower() != "nan"]


def _json(v):
    if not isinstance(v, str) or not v.strip():
        return None
    try:
        return json.loads(v)
    except json.JSONDecodeError:
        return None


def _add(lst: list, v) -> None:
    v = str(v).strip() if v not in (None, "") else ""
    if v and v.lower() != "nan" and v not in lst:
        lst.append(v)


def norm_text(t: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", t or "")).strip().lower()


def text_hash(t: str) -> str:
    return hashlib.sha1(norm_text(t).encode("utf-8")).hexdigest()[:12]


def owned(lib: Path) -> bool:
    """True when this builder may write the library: it wrote it before (marker), or none of its files exist yet."""
    if (lib / MARKER).exists():
        return json.loads((lib / MARKER).read_text(encoding="utf-8")).get("builder") == BUILDER
    return not any((lib / f).exists() for f in OWNED)


def _min_spend(root: Path, given: float | None) -> float:
    if given is not None:
        return float(given)
    try:
        from core.engine.tuning import Tuning
        return float(Tuning(root).get("creative.library_min_spend"))
    except Exception:  # a broken tuning file must not stop the nightly sync: use the pack default
        return 40000.0


def _brand_name(root: Path) -> str:
    p = root / "workspace.yaml"
    if p.exists():
        m = re.search(r"^(?:brand_name|display_name|name):\s*['\"]?(.+?)['\"]?\s*$", p.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1)
    return root.name


# ------------------------------------------------------------------ lifetime


def lifetime(meta: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(ad_lifetime rows for every ad with spend, the cleaned ad-month rows)."""
    m = _csv(meta / "insights_ad_monthly.csv")
    if m is None or "ad_id" not in m:
        raise FileNotFoundError("meta/insights_ad_monthly.csv")
    m = _num(m, SUM + ["reach", "video_avg_watch_time_s"])
    m["w_watch"] = m.video_avg_watch_time_s.fillna(0) * m.video_plays.fillna(0)
    agg = {c: (c, lambda s: s.sum(min_count=1)) for c in SUM}
    agg.update(w_watch=("w_watch", "sum"), reach=("reach", "max"))
    life = m.groupby("ad_id").agg(**agg).reset_index()
    sp = m[m.spend.fillna(0) > 0]
    months = sp.groupby("ad_id").month.agg(first_spend_month="min", last_spend_month="max", n_spend_months="nunique")
    life = life.merge(months, on="ad_id", how="left")
    meta_cols = ["ad_name", "adset_id", "adset_name", "campaign_id", "campaign_name", "creative_id", "attribution_setting"]
    last = m.sort_values("month").groupby("ad_id")[[c for c in meta_cols if c in m]].last()
    life = life.merge(last, on="ad_id", how="left")

    # first and last spend day, and 3-second plays, from the daily file when there is one
    d = _csv(meta / "insights_ad_daily.csv")
    three = pd.Series(dtype=float)
    src = pd.Series(dtype=object)
    if d is not None and "ad_id" in d:
        d = _num(d, ["spend", "video_3s_plays"])
        dd = d[d.spend.fillna(0) > 0].groupby("ad_id").date_start.agg(first_spend_date="min", last_spend_date="max")
        life = life.merge(dd, on="ad_id", how="left")
        t = d.groupby("ad_id").video_3s_plays.sum(min_count=1)
        three = t[t.fillna(0) > 0]
        src = pd.Series("daily video_3s_plays", index=three.index)
    for c in ("first_spend_date", "last_spend_date"):
        if c not in life:
            life[c] = np.nan
    # a true lifetime pull wins for reach, frequency and 3-second plays
    lt = _csv(meta / "insights_ad_lifetime.csv")
    life["frequency"] = np.nan
    if lt is not None and "ad_id" in lt:
        lt = _num(lt, ["reach", "frequency", "spend", "cost_per_video_view", "cost_per_3s_play", "video_3s_plays"])
        lt = lt.drop_duplicates("ad_id").set_index("ad_id")
        life["reach"] = life.ad_id.map(lt.reach).fillna(life.reach)
        life["frequency"] = life.ad_id.map(lt.frequency)
        cpv = lt.cost_per_3s_play.fillna(lt.cost_per_video_view)
        direct = lt.video_3s_plays.where(lt.video_3s_plays > 0).fillna((lt.spend / cpv.where(cpv > 0)).round())
        direct = direct[direct.fillna(0) > 0].drop(three.index, errors="ignore")
        three = pd.concat([three, direct])
        src = pd.concat([src, pd.Series("lifetime pull", index=direct.index)])
    # fallback: Meta's cost per 3-second play per video asset (the asset breakdown splits an ad's spend across its videos)
    ab = _csv(meta / "insights_ad_lifetime_by_asset.csv")
    if ab is not None and {"asset_type", "cost_per_3s_play", "spend"} <= set(ab.columns):
        ab = _num(ab, ["spend", "cost_per_3s_play"])
        v = ab[(ab.asset_type == "video") & (ab.cost_per_3s_play > 0)]
        est = (v.spend / v.cost_per_3s_play).groupby(v.ad_id).sum().round()
        est = est[est > 0].drop(three.index, errors="ignore")
        three = pd.concat([three, est])
        src = pd.concat([src, pd.Series("spend / cost per 3-second play (asset breakdown)", index=est.index)])
    life["video_3s_plays_derived"] = life.ad_id.map(three)
    life["video_3s_source"] = life.ad_id.map(src)
    life["cost_per_3s_play"] = _div(life.spend, life.video_3s_plays_derived).round(4)
    life["video_avg_watch_time_s"] = _div(life.w_watch, life.video_plays).round(3)
    life["ctr_all_pct"] = (100 * _div(life.clicks_all, life.impressions)).round(4)
    life["cpm"] = (1000 * _div(life.spend, life.impressions)).round(2)
    life["cpc_all"] = _div(life.spend, life.clicks_all).round(2)
    life["roas"] = _div(life.purchase_value, life.spend).round(6)
    life["cpa"] = _div(life.spend, life.purchases).round(2)
    life = life[life.spend.fillna(0) > 0].drop(columns=["w_watch"])

    ads = _csv(meta / "ads.csv")
    if ads is not None and "ad_id" in ads:
        ads = ads.drop_duplicates("ad_id").set_index("ad_id")
        for c in ["ad_name", "adset_id", "adset_name", "campaign_id", "campaign_name", "objective", "created_time", "status",
                  "effective_status", "attribution_setting", "creative_id"]:
            if c in ads:
                life[c] = life.ad_id.map(ads[c]).fillna(life[c] if c in life else np.nan)
    cr = _csv(meta / "creatives.csv")
    if cr is not None and "format" in cr:
        life["format"] = life.ad_id.map(cr.drop_duplicates("ad_id").set_index("ad_id").format)
    for c in LIFE_COLS:
        if c not in life:
            life[c] = np.nan
    return life[LIFE_COLS].sort_values("spend", ascending=False).reset_index(drop=True), m


# ------------------------------------------------------------------ media


class Media:
    """Where each Meta asset lives on disk, from the file names, the media step's ad map and the owner's local matches."""

    def __init__(self, lib: Path):
        self.lib = lib
        a = lib / "media" / "assets"
        self.files = sorted(p for p in a.iterdir() if p.is_file()) if a.exists() else []
        self.by_stem: dict[str, list[str]] = collections.defaultdict(list)
        for p in self.files:
            stem = p.name.split(".")[0]
            self.by_stem[stem].append(f"media/assets/{p.name}")
        self.canon: dict[str, str] = {}
        lm = _csv(lib / "local_matches.csv")
        if lm is not None and "meta_asset_id" in lm:
            for r in lm.to_dict("records"):
                c = str(r.get("canonical_asset_id") or "")
                if c and c != "nan" and c != r["meta_asset_id"]:
                    self.canon[str(r["meta_asset_id"])] = c
        self.lengths: dict[str, float] = {}
        for src in (lm, _csv(lib / "media" / "media_index.csv")):
            if src is None:
                continue
            idc, lc = ("meta_asset_id", "meta_length_s") if "meta_asset_id" in src else ("asset_id", "video_length_s")
            if idc in src and lc in src:
                for i, v in zip(src[idc], pd.to_numeric(src[lc], errors="coerce")):
                    if v == v and v > 0:
                        self.lengths.setdefault(str(i), float(v))
        self.ad_files: dict[str, list[str]] = {}
        am = _csv(lib / "media" / "ad_media.csv")
        if am is not None and "ad_id" in am and "local_files" in am:
            for r in am.to_dict("records"):
                fs = [f for f in str(r.get("local_files") or "").split("|") if f and f != "nan" and (lib / f).exists()]
                if fs:
                    self.ad_files[str(r["ad_id"])] = fs

    def _pick(self, stem: str, exts: tuple) -> str:
        for f in self.by_stem.get(stem, []):
            if f.lower().endswith(exts):
                return f
        return ""

    def video(self, vid: str) -> str:
        return self._pick(vid, VIDEO_EXT) or (self._pick(self.canon[vid], VIDEO_EXT) if vid in self.canon else "")

    def image(self, h: str) -> str:
        return self._pick(h, IMAGE_EXT) or (self._pick(self.canon[h], IMAGE_EXT) if h in self.canon else "")

    def poster(self, vid: str) -> str:
        return self._pick(f"{vid}_picture", IMAGE_EXT)

    def dpa(self, ad_id: str) -> list[str]:
        return sorted(f for s, fs in self.by_stem.items() if s.startswith(f"dpa_preview_{ad_id}_") for f in fs)


def assets_of(row: dict) -> tuple[list[str], list[str], list[str], dict]:
    """(video ids, image hashes, poster hashes, asset feed spec) of one creatives.csv row."""
    vids, imgs, thumbs = [], [], []
    for v in _ids(row.get("video_ids")):
        _add(vids, v)
    afs = _json(row.get("asset_feed_spec_json")) or {}
    for v in afs.get("videos") or []:
        _add(vids, v.get("video_id"))
        _add(thumbs, v.get("thumbnail_hash"))
    for c in _json(row.get("child_attachments_json")) or []:
        _add(vids, c.get("video_id"))
        _add(imgs, c.get("image_hash"))
    for i in afs.get("images") or []:
        _add(imgs, i.get("hash"))
    for h in _ids(row.get("image_hash")):       # a video ad's image hash is its poster
        _add(thumbs if vids else imgs, h) if h not in imgs + thumbs else None
    return vids, imgs, thumbs, afs


def media_type(row: dict, vids: list, imgs: list, afs: dict) -> str:
    fmt = str(row.get("format") or "")
    if str(row.get("product_set_id") or "") not in ("", "nan") or fmt in ("catalog_dpa", "catalogue_dpa"):
        return "catalogue_dpa"
    if fmt == "carousel" or _json(row.get("child_attachments_json")) or any("CAROUSEL" in x for x in afs.get("ad_formats") or []):
        return "carousel"
    if vids:
        return "video"
    if imgs:
        return "image"
    return "existing_post" if str(row.get("effective_object_story_id") or "") not in ("", "nan") else "unknown"


def manifest(life: pd.DataFrame, cr: pd.DataFrame | None, media: Media, min_spend: float, account_spend: float) -> pd.DataFrame:
    crd = {} if cr is None else {str(r["ad_id"]): r for r in cr.drop_duplicates("ad_id").to_dict("records")}
    rows = []
    for d in life[life.spend >= min_spend].to_dict("records"):
        k = crd.get(str(d["ad_id"]), {})
        vids, imgs, thumbs, afs = assets_of(k)
        files, missing = [], []
        for aid, f in [(v, media.video(v)) for v in vids] + [(h, media.image(h)) for h in imgs]:
            if not f:
                missing.append(aid)
            elif f not in files:
                files.append(f)
        for f in media.ad_files.get(str(d["ad_id"]), []):     # the media step's own mapping, when it found more
            if f not in files and not Path(f).stem.endswith("_picture"):
                files.append(f)
        posters = list(dict.fromkeys([media.image(h) for h in thumbs if media.image(h)] + [media.poster(v) for v in vids if media.poster(v)]))
        mt = media_type(k, vids, imgs, afs)
        dpa = media.dpa(str(d["ad_id"])) if mt == "catalogue_dpa" else []
        has_video = any(f.lower().endswith(VIDEO_EXT) for f in files)
        if mt == "catalogue_dpa":
            status = "dpa_preview_images" if dpa else "none"
        elif vids:
            status = "video_downloaded" if has_video else ("poster_only" if posters else "none")
        elif imgs:
            status = "images_downloaded" if not missing else ("partial" if files else "none")
        else:
            status = "images_downloaded" if files else "none"
        lens = []
        for x in _ids(k.get("video_lengths_s")):
            try:
                lens.append(float(x))
            except ValueError:
                pass
        if not lens:
            lens = [media.lengths[v] for v in vids if v in media.lengths]
        im, sp = d["impressions"], d["spend"]
        v3, v2 = d["video_3s_plays_derived"], d["video_2s_continuous_plays"]
        r = dict(d)
        r.update(format_detail=k.get("format", d.get("format")), media_type=mt, asset_optimization_type=afs.get("optimization_type") or k.get("asset_optimization_type", ""),
                 ad_formats="|".join(afs.get("ad_formats") or []) or k.get("ad_formats", ""),
                 n_bodies=len(afs.get("bodies") or []) or (1 if str(k.get("primary_text") or "") not in ("", "nan") else 0),
                 n_titles=len(afs.get("titles") or []) or (1 if str(k.get("headline") or "") not in ("", "nan") else 0),
                 video_ids="|".join(vids), image_hashes="|".join(imgs), poster_image_hashes="|".join(thumbs),
                 product_set_id=k.get("product_set_id", ""), product_set_name="", local_files="|".join(files),
                 poster_files="|".join(posters), dpa_preview_files="|".join(dpa), assets_not_stored="|".join(missing), media_status=status,
                 video_length_s=max(lens) if lens else np.nan, video_lengths_s="|".join(f"{x:g}" for x in lens))
        sd = lambda a, b: (a / b) if (a == a and b == b and b) else np.nan
        r.update(hook_rate_3s=sd(v3, im), hook_rate_2s=sd(v2, im), hook_rate_plays=sd(d["video_plays"], im),
                 hold_rate_3s=sd(d["thruplays"], v3), hold_rate_2s=sd(d["thruplays"], v2), thruplay_rate=sd(d["thruplays"], im),
                 p25_rate=sd(d["video_p25"], d["video_plays"]), p50_rate=sd(d["video_p50"], d["video_plays"]),
                 p75_rate=sd(d["video_p75"], d["video_plays"]), p100_rate=sd(d["video_p100"], d["video_plays"]), link_ctr=sd(d["link_clicks"], im), cpc_link=sd(sp, d["link_clicks"]),
                 lpv_rate=sd(d["landing_page_views"], d["link_clicks"]), atc_rate=sd(d["add_to_cart"], d["landing_page_views"]),
                 checkout_rate=sd(d["initiate_checkout"], d["add_to_cart"]), purchase_cvr_lpv=sd(d["purchases"], d["landing_page_views"]),
                 aov=sd(d["purchase_value"], d["purchases"]), share_of_account_spend=sd(sp, account_spend), spend_rank=len(rows) + 1)
        rows.append(r)
    return pd.DataFrame(rows, columns=MAN_COLS)


def ad_monthly(m: pd.DataFrame, ads: pd.Series) -> pd.DataFrame:
    x = m[m.ad_id.isin(set(ads))].drop(columns=["w_watch"], errors="ignore").sort_values(["ad_id", "month"]).copy()
    im = x.impressions
    x["hook_rate_2s"] = _div(x.video_2s_continuous_plays, im)
    x["hook_rate_plays"] = _div(x.video_plays, im)
    x["hold_rate_2s"] = _div(x.thruplays, x.video_2s_continuous_plays)
    for p in ("p25", "p50", "p75", "p100"):   # share of plays that reached that part of the video's length
        x[f"{p}_rate"] = _div(x[f"video_{p}"], x.video_plays)
    x["link_ctr_calc"] = _div(x.link_clicks, im)
    x["cpm_calc"] = (1000 * _div(x.spend, im)).round(2)
    x["cpc_link"] = _div(x.spend, x.link_clicks).round(2)
    x["lpv_rate"] = _div(x.landing_page_views, x.link_clicks)
    x["atc_rate"] = _div(x.add_to_cart, x.landing_page_views)
    x["cpa"] = _div(x.spend, x.purchases).round(2)
    x["roas"] = _div(x.purchase_value, x.spend).round(4)
    x["month_index"] = x.groupby("ad_id").cumcount()
    return x


# ------------------------------------------------------------------ copy


def copies(life: pd.DataFrame, cr: pd.DataFrame | None) -> pd.DataFrame:
    if cr is None:
        return pd.DataFrame(columns=COPY_COLS)
    L = life.set_index("ad_id")
    rows = []
    for k in cr.drop_duplicates("ad_id").to_dict("records"):
        aid = str(k["ad_id"])
        d = L.loc[aid] if aid in L.index else None
        val = lambda c, dflt="": (d[c] if d is not None and d[c] == d[c] else dflt)
        afs = _json(k.get("asset_feed_spec_json")) or {}
        split = lambda v: [x.strip() for x in str(v).split("|||")] if str(v or "") not in ("", "nan") else []
        bodies = [b.get("text", "") for b in afs.get("bodies") or []] or split(k.get("primary_text"))
        titles = [b.get("text", "") for b in afs.get("titles") or []] or split(k.get("headline"))
        descs = [b.get("text", "") for b in afs.get("descriptions") or []] or split(k.get("description"))
        common = {"ad_id": aid, "ad_name": k.get("ad_name") or val("ad_name"), "campaign_id": k.get("campaign_id") or val("campaign_id"),
                  "campaign_name": k.get("campaign_name") or val("campaign_name"), "created_time": val("created_time"),
                  "first_spend_date": val("first_spend_date"), "last_spend_date": val("last_spend_date"), "format": k.get("format", ""),
                  "url_tags": k.get("url_tags") if str(k.get("url_tags") or "") != "nan" else "", "creative_id": k.get("creative_id", ""),
                  "lifetime_spend": round(float(val("spend", 0)), 2), "purchases": float(val("purchases", 0)),
                  "purchase_value": round(float(val("purchase_value", 0)), 2),
                  "roas": round(float(val("roas")), 4) if val("roas") != "" else ""}
        first = lambda xs: xs[0] if xs else ""
        rows.append({**common, "variant": "base", "body": first(bodies), "title": first(titles), "description": first(descs),
                     "cta": k.get("cta") if str(k.get("cta") or "") != "nan" else "",
                     "link": k.get("destination_url") if str(k.get("destination_url") or "") != "nan" else ""})
        for kind, xs in (("body", bodies), ("title", titles), ("description", descs)):
            for i, t in enumerate(xs[1:], 2):
                rows.append({**common, "variant": f"afs_{kind}_{i}", "body": "", "title": "", "description": "", "cta": "", "link": "",
                             kind: t})
        for i, c in enumerate(_json(k.get("child_attachments_json")) or [], 1):
            rows.append({**common, "variant": f"card_{i}", "body": "", "title": c.get("name", ""),
                         "description": (c.get("description") or "").strip(), "cta": c.get("call_to_action_type", ""), "link": c.get("link", "")})
    out = pd.DataFrame(rows, columns=COPY_COLS)
    out["_base"] = out.variant != "base"
    return out.sort_values(["lifetime_spend", "ad_id", "_base", "variant"], ascending=[False, True, True, True]).drop(columns="_base")


def unique_copies(rows: pd.DataFrame) -> list[dict]:
    U: dict = {}
    for r in rows.to_dict("records"):
        for tt in ("body", "title", "description"):
            t = r[tt]
            if not isinstance(t, str) or not norm_text(t):
                continue
            u = U.setdefault((tt, text_hash(t)), {"text_type": tt, "copy_hash": text_hash(t), "text": t, "ad_rows": {}})
            u["ad_rows"][r["ad_id"]] = r
    for u in U.values():
        ar = list(u["ad_rows"].values())
        u["n_ads"], u["n_ads_with_spend"] = len(ar), sum(1 for r in ar if r["lifetime_spend"] > 0)
        u["total_spend"] = round(sum(r["lifetime_spend"] for r in ar), 2)
        u["purchases"] = sum(r["purchases"] for r in ar)
        u["purchase_value"] = round(sum(r["purchase_value"] for r in ar), 2)
        u["spend_weighted_roas"] = round(u["purchase_value"] / u["total_spend"], 4) if u["total_spend"] else ""
        u["cpa"] = round(u["total_spend"] / u["purchases"], 2) if u["purchases"] else ""
        fs = [str(r["first_spend_date"]) for r in ar if str(r["first_spend_date"] or "") not in ("", "nan")]
        ls = [str(r["last_spend_date"]) for r in ar if str(r["last_spend_date"] or "") not in ("", "nan")]
        ct = [str(r["created_time"])[:10] for r in ar if str(r["created_time"] or "") not in ("", "nan")]
        u["first_seen"] = min(fs) if fs else (min(ct) if ct else "")
        u["last_seen"] = max(ls) if ls else (max(ct) if ct else "")
        u["first_seen_basis"] = "spend" if fs else "created_time (no spend in the data window)"
        top = sorted(ar, key=lambda r: -r["lifetime_spend"])[:3]
        u["top_ads"] = " | ".join(f"{r['ad_name']} ({r['ad_id']})" for r in top)
        u["formats"] = "|".join(sorted({str(r["format"]) for r in ar if str(r["format"] or "") not in ("", "nan")}))
    return sorted(U.values(), key=lambda u: (u["text_type"], -u["total_spend"]))


def all_copies_md(brand: str, U: list[dict], rows: pd.DataFrame, window: str) -> str:
    bod = [u for u in U if u["text_type"] == "body"]
    heads = collections.defaultdict(set)
    for r in rows.to_dict("records"):
        if isinstance(r["title"], str) and r["title"].strip() and not r["variant"].startswith("card_"):
            heads[r["ad_id"]].add(r["title"].strip())
    inr = lambda x: f"{_cur.sym()}{x:,.0f}"
    out = [f"# {brand}: every Meta ad primary text", "",
           f"Built by `python -m core.connect.creative_library` on {datetime.now():%Y-%m-%d} from `meta_ad_copies.csv`.",
           "Each block is one distinct primary text (Unicode NFKC, lower case, spaces collapsed). Grouped by the year it first "
           "had spend, best spenders first.",
           f"Spend, purchases and ROAS are lifetime ({window}, Meta-attributed) and are the full spend of every ad that carried "
           "the text, so an ad with several text variants counts toward each one.", "",
           f"Distinct primary texts: {len(bod)} (with spend: {sum(1 for u in bod if u['total_spend'] > 0)}). Distinct headlines: "
           f"{sum(1 for u in U if u['text_type'] == 'title')}. Distinct descriptions: {sum(1 for u in U if u['text_type'] == 'description')}.", ""]
    byy = collections.defaultdict(list)
    for u in bod:
        byy[u["first_seen"][:4] if u["total_spend"] > 0 and u["first_seen"] else "no-spend"].append(u)
    for y in sorted([k for k in byy if k != "no-spend"], reverse=True) + (["no-spend"] if "no-spend" in byy else []):
        us = sorted(byy[y], key=lambda u: -u["total_spend"])
        out += [f"## {y if y != 'no-spend' else 'No spend in the data window'}", "",
                f"{len(us)} texts, {inr(sum(u['total_spend'] for u in us))} spend.", ""]
        for n, u in enumerate(us, 1):
            hs = sorted({h for aid in u["ad_rows"] for h in heads.get(aid, set())})[:4]
            roas = f"{u['spend_weighted_roas']:.2f}" if u["spend_weighted_roas"] != "" else "n/a"
            out.append(f"### {y}-{n:03d} · {inr(u['total_spend'])} · ROAS {roas} · {int(u['purchases'])} purchases · "
                       f"{u['n_ads']} ads · {u['first_seen']} to {u['last_seen']}")
            out.append(f"`{u['copy_hash']}` · formats: {u['formats'] or 'n/a'} · top ads: {u['top_ads']}")
            if hs:
                out.append("Headlines: " + " / ".join(hs))
            out.append("")
            out += ["> " + ln if ln.strip() else ">" for ln in u["text"].strip().split("\n")]
            out.append("")
    return "\n".join(out)


# ------------------------------------------------------------------ reconciliation and README


def reconcile(meta: Path, life: pd.DataFrame, m: pd.DataFrame) -> dict:
    acc = _csv(meta / "insights_account_daily.csv")
    lo, hi = (m.date_start.min(), m.date_stop.max()) if "date_stop" in m else (m.month.min(), m.month.max())
    res = {"ad_lifetime_spend": round(float(life.spend.sum()), 2), "ad_month_spend": round(float(m.spend.sum()), 2),
           "ads_with_spend": int(len(life)), "window": [str(lo), str(hi)]}
    if acc is not None and "spend" in acc:
        acc = _num(acc, ["spend"])
        res["account_daily_spend_all"] = round(float(acc.spend.sum()), 2)
        inwin = acc[(acc.date_start >= str(lo)) & (acc.date_start <= str(hi))]
        res["account_daily_spend_same_window"] = round(float(inwin.spend.sum()), 2)
        res["gap_same_window"] = round(res["ad_lifetime_spend"] - res["account_daily_spend_same_window"], 2)
        res["gap_pct"] = round(100 * res["gap_same_window"] / res["account_daily_spend_same_window"], 4) if res["account_daily_spend_same_window"] else None
        am = inwin.assign(month=inwin.date_start.str[:7]).groupby("month").spend.sum()
        mm = m.groupby("month").spend.sum()
        res["by_month"] = [{"month": k, "account": round(float(am.get(k, 0)), 2), "ads": round(float(mm.get(k, 0)), 2),
                            "gap": round(float(mm.get(k, 0) - am.get(k, 0)), 2)} for k in sorted(set(am.index) | set(mm.index))]
        extra = acc[acc.date_start > str(hi)]
        if len(extra):
            res["account_days_after_ad_data"] = {"days": int(len(extra)), "spend": round(float(extra.spend.sum()), 2)}
    return res


def readme(brand: str, min_spend: float, life: pd.DataFrame, man: pd.DataFrame, rec: dict, mrows: int, crows: pd.DataFrame,
           U: list[dict], media: Media, three: pd.Series) -> str:
    inr = lambda x: f"{_cur.sym()}{x:,.0f}"
    tot = float(life.spend.sum()) or 1.0
    sel = float(man.spend.sum())
    L = [f"# {brand}: Meta creative library", "",
         f"Built by `python -m core.connect.creative_library` on {datetime.now():%Y-%m-%d %H:%M}, from files already on disk "
         "(`../meta/*.csv`, `media/`). Nothing was fetched from Meta and nothing in the ad account was changed. Rebuilt on every "
         "sync; do not edit these files by hand (`.built_by.json` marks them as generated).", "",
         "## Threshold", "",
         f"An ad enters the library at **{inr(min_spend)}** lifetime spend (tuning `creative.library_min_spend`, about 2x target CPA). "
         f"**{len(man)} of {len(life)} ads with spend are selected**, carrying {inr(sel)}, which is {100 * sel / tot:.1f}% of all ad spend.", "",
         "## Reconciliation", "",
         f"Data window: {rec['window'][0]} to {rec['window'][1]}.", "",
         "| Source | Spend (INR) | Gap vs account, same days |", "|---|---|---|"]
    if "account_daily_spend_same_window" in rec:
        L.append(f"| Account daily (`../meta/insights_account_daily.csv`), same days | {rec['account_daily_spend_same_window']:,.2f} | — |")
    L.append(f"| Sum of ad lifetime rows (`ad_lifetime.csv`, {rec['ads_with_spend']} ads) | {rec['ad_lifetime_spend']:,.2f} | "
             f"{rec.get('gap_same_window', 'n/a')} ({rec.get('gap_pct', 'n/a')}%) |")
    L.append(f"| Sum of ad-month rows (`../meta/insights_ad_monthly.csv`) | {rec['ad_month_spend']:,.2f} | |")
    if rec.get("by_month"):
        L += ["", "| Month | Account | Ads | Gap |", "|---|---|---|---|"]
        L += [f"| {r['month']} | {r['account']:,.2f} | {r['ads']:,.2f} | {r['gap']:,.2f} |" for r in rec["by_month"]]
    if rec.get("account_days_after_ad_data"):
        x = rec["account_days_after_ad_data"]
        L += ["", f"The account file has {x['days']} more day(s) after the last ad day ({inr(x['spend'])}); the next ad pull fills them."]
    st = man.media_status.value_counts().to_dict() if len(man) else {}
    L += ["", "## Files", "", "| File | Rows | What it is |", "|---|---|---|",
          f"| `ad_lifetime.csv` | {len(life)} | One row per ad with spend, sorted by spend: lifetime sums from the ad-month rows, first and last spend month and day. |",
          f"| `ad_monthly.csv` | {mrows} | Month rows of the selected ads with rates and `month_index` (0 = first month), for fatigue curves. |",
          f"| `manifest.csv` | {len(man)} | One row per selected ad: ids, format, asset ids, local files, `media_status`, `assets_not_stored`, video length, lifetime metrics and rates. |",
          f"| `copy/meta_ad_copies.csv` | {len(crows)} | Every ad's texts: {int((crows.variant == 'base').sum())} base rows, "
          f"{int(crows.variant.str.startswith('afs_').sum())} dynamic-creative variants, {int(crows.variant.str.startswith('card_').sum())} carousel cards. Sum spend over `variant == base` only. |",
          f"| `copy/unique_copies.csv` | {len(U)} | Distinct texts: {sum(1 for u in U if u['text_type'] == 'body')} primary texts, "
          f"{sum(1 for u in U if u['text_type'] == 'title')} headlines, {sum(1 for u in U if u['text_type'] == 'description')} descriptions. "
          "An ad's whole spend counts toward each text it carried. |",
          "| `copy/ALL_COPIES.md` | — | Every distinct primary text with its spend, ROAS and headlines. |",
          f"| `media/assets/` | {len(media.files)} files | Downloaded media (the media step and the owner's own files). |", "",
          "## Media coverage of the selected ads", "", "| media_status | Ads |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in st.items()]
    miss = man[man.assets_not_stored.astype(str).str.len() > 0] if len(man) else man
    if len(miss):
        L += ["", f"{len(miss)} selected ads have assets with no stored file (listed in `assets_not_stored`). This step never downloads; "
              "the media step of the sync (`core/connect/meta_structure.py`, read-only) fetches missing images and video thumbnails, "
              "and full videos come from the owner's own files (`local_matches.csv`)."]
    if len(man):
        g = man.groupby("media_type").agg(ads=("ad_id", "size"), spend=("spend", "sum"), value=("purchase_value", "sum"))
        L += ["", "| media_type | Ads | Spend | ROAS |", "|---|---|---|---|"]
        L += [f"| {k} | {int(r.ads)} | {inr(r.spend)} | {(r.value / r.spend if r.spend else 0):.2f} |" for k, r in g.sort_values("spend", ascending=False).iterrows()]
    L += ["", "## Column notes", "",
          "- Conversions are Meta-attributed with each ad set's own attribution window, not store orders.",
          "- `reach`: the largest single month unless `../meta/insights_ad_lifetime.csv` exists (reach does not add across months); "
          "`frequency` is blank without that lifetime pull.",
          f"- 3-second plays (`video_3s_plays_derived`, source in `video_3s_source`): {int(three.notna().sum())} ads have them. "
          "Meta does not return 3-second plays per ad; the daily pull's count wins, then a lifetime pull, then spend / Meta's cost per "
          "3-second play from the asset breakdown (rounding error about ±2%).",
          "- `hook_rate_3s` = 3-second plays / impressions; `hold_rate_3s` = ThruPlays / 3-second plays; `link_ctr` = link clicks / "
          "impressions; `lpv_rate` = landing page views / link clicks; `atc_rate` = add to cart / landing page views.",
          "- Video metrics on non-video ads (Advantage+ animation, carousel video cards) exist but are not a hook of a real video ad.", ""]
    return "\n".join(L)


# ------------------------------------------------------------------ build


def _write(df: pd.DataFrame, p: Path) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    df = df.copy()
    for c in df.columns:
        if pd.api.types.is_float_dtype(df[c]):
            df[c] = df[c].round(6)      # sums of float money pick up 1e-12 tails; six places keeps every rate exact enough
    df.to_csv(p, index=False, encoding="utf-8")


def build(root: str | Path, min_spend: float | None = None) -> dict:
    root = Path(root).resolve()
    meta, lib = root / "meta", root / "creative_library"
    if not owned(lib):
        return {"status": "REFUSED", "reason": f"{lib} has library files this builder did not write (no {MARKER}); left as it is"}
    try:
        life, m = lifetime(meta)
    except FileNotFoundError as e:
        return {"status": "BLOCKED", "reason": f"needs {e.args[0]} (Meta ad x month results)"}
    if life.empty:
        return {"status": "SKIPPED", "reason": "no ad has spend yet"}
    floor = _min_spend(root, min_spend)
    cr = _csv(meta / "creatives.csv")
    media = Media(lib)
    rec = reconcile(meta, life, m)
    acct = rec.get("account_daily_spend_same_window") or float(life.spend.sum())
    man = manifest(life, cr, media, floor, acct)
    mon = ad_monthly(m, man.ad_id)
    crows = copies(life, cr)
    U = unique_copies(crows)
    brand = _brand_name(root)
    lib.mkdir(parents=True, exist_ok=True)
    _write(life, lib / "ad_lifetime.csv")
    _write(mon, lib / "ad_monthly.csv")
    _write(man, lib / "manifest.csv")
    _write(crows, lib / "copy" / "meta_ad_copies.csv")
    _write(pd.DataFrame([{k: u[k] for k in UNIQ_COLS} for u in U], columns=UNIQ_COLS), lib / "copy" / "unique_copies.csv")
    (lib / "copy" / "ALL_COPIES.md").write_text(all_copies_md(brand, U, crows, " to ".join(rec["window"])), encoding="utf-8")
    (lib / "README.md").write_text(readme(brand, floor, life, man, rec, len(mon), crows, U, media, life.video_3s_plays_derived),
                                   encoding="utf-8")
    stats = {"status": "OK", "min_spend": floor, "ads_with_spend": int(len(life)), "ads_selected": int(len(man)),
             "selected_spend": round(float(man.spend.sum()), 2),
             "selected_spend_share": round(float(man.spend.sum() / life.spend.sum()), 4) if life.spend.sum() else 0,
             "media_status": man.media_status.value_counts().to_dict(),
             "ads_missing_some_media": int((man.assets_not_stored.astype(str).str.len() > 0).sum()),
             "ads_with_3s_plays": int(life.video_3s_plays_derived.notna().sum()), "copy_rows": int(len(crows)),
             "distinct_texts": {t: sum(1 for u in U if u["text_type"] == t) for t in ("body", "title", "description")},
             "reconciliation": {k: v for k, v in rec.items() if k != "by_month"}}
    (lib / MARKER).write_text(json.dumps({"builder": BUILDER, "built": datetime.now().isoformat(timespec="seconds"),
                                          "files": list(OWNED), "stats": stats}, indent=1, default=str), encoding="utf-8")
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build creative_library/ (lifetime, monthly, manifest, copy) from local files")
    ap.add_argument("workspace")
    ap.add_argument("--min-spend", type=float, default=None, help="default: tuning creative.library_min_spend")
    a = ap.parse_args(argv)
    r = build(a.workspace, a.min_spend)
    print(json.dumps(r, indent=2, default=str, ensure_ascii=False))
    return 0     # BLOCKED, SKIPPED and REFUSED are answers, not failures: the status says which


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    raise SystemExit(main())
