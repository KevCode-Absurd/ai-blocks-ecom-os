"""Breakdown files through the Meta connector (no token): who saw the ads, on what device, where, in which placement,
and which copy or media inside a dynamic ad did the work.

The token route (core/connect/meta_pull.py) asks Meta for these files whole. The connector route asks for them a
month at a time, like ad x day (core/connect/meta_mcp.py), and fills the same files with the same headers, so the
warehouse (core/connect/dlt_sources.py) loads them unchanged:

    bd_{account,campaign}_{age_gender,device,region}   insights_{account,campaign}_monthly_by_<bd>.csv
    bd_{account,campaign}_{age_gender,device}_daily     insights_{account,campaign}_daily_by_<bd>.csv (last 92 days, by day)
    bd_ad_age_gender                                    insights_ad_monthly_by_age_gender.csv (+ lifetime, below)
    bd_ad_placement                                     -> insights_ad_lifetime_by_placement.csv
    bd_ad_asset (body, title, image, video; one call    -> insights_ad_lifetime_by_asset.csv
                 per asset type)

Account and campaign x month x placement are not asked: they are summed from campaign x placement x day, which the
plan already fetches (placement_monthly below; reach stays blank there, as reach does not add up across days).

A lifetime file is one bucket for the whole history, which a nightly top-up cannot refresh. So ad-level breakdowns are
asked per month and kept, per ad x month, in meta/breakdowns/ad_monthly_by_<bd>.csv; the lifetime files are their sums
over the months Meta keeps. Only lifetime files this module wrote (or that do not exist yet) are rewritten: a brand
whose lifetime files came from another pull keeps them, and its ad-level placement and asset calls are not planned.

Backfill: one call per month from the first campaign day, then each night one call for the previous and the current
month (Meta adds late purchases; reach and frequency are only returned for about the last 13 months). A month counts
as done when its rows add up to the spend the daily files hold for it (account, campaign or ad level) within 1%.
A month that comes back short twice is accepted as it is (a deleted campaign or ad that the search no longer lists)
and is not asked again. Asset breakdowns only cover the ads that have assets, so an asset month is done once landed.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from core.connect.landing import read
from core.connect.meta_pull import DAILY_BD, DAILY_BD_DAYS, HEADERS

TOLERANCE = 0.01
SHORT_TRIES = 2                 # a month still short after this many answers is accepted as it is
BD = {"age_gender": ["age", "gender"], "device": ["device_platform"], "region": ["region"],
      "placement": ["publisher_platform", "platform_position"]}
ASSET_BREAKDOWNS = {"body_asset": "body", "title_asset": "title", "image_asset": "image", "video_asset": "video"}
BASE_FIELDS = ["amount_spent", "impressions", "reach", "frequency", "link_click", "omni_landing_page_view", "omni_add_to_cart",
               "omni_initiated_checkout", "omni_purchase", "omni_purchase_values", "3_second_video_plays",
               "video_thruplay_watched_actions"]
AD_IDS = ["id", "name", "campaign_id", "adset_id", "attribution_setting"]
AD_VIDEO = ["video_play_actions", "cost_per_video_view", "video_continuous_2_sec_watched_actions"]
AD_FIELDS = [f for f in BASE_FIELDS if f != "3_second_video_plays"] + AD_VIDEO + AD_IDS   # 3s plays: no ad level
ASSET_FIELDS = ["id", "name", "adset_id", "campaign_id", "amount_spent", "impressions", "link_click", "omni_landing_page_view",
                "omni_add_to_cart", "omni_initiated_checkout", "omni_purchase", "omni_purchase_values", "attribution_setting"]
# One plan item per landing file. ref: the daily file whose month spend the rows must add up to.
ITEMS: dict[str, dict] = {}
for _lvl, _ref in (("account", "insights_account_daily.csv"), ("campaign", "insights_campaign_daily.csv")):
    for _bd in ("age_gender", "device", "region"):
        ITEMS[f"bd_{_lvl}_{_bd}"] = {
            "level": "ad_account" if _lvl == "account" else "campaign", "bd": _bd, "breakdowns": BD[_bd],
            "fields": BASE_FIELDS + ([] if _lvl == "account" else ["id", "name", "attribution_setting"]),
            "file": f"insights_{_lvl}_monthly_by_{_bd}.csv", "ref": _ref}
# By day (PRD 25): age x gender and device for the last DAILY_BD_DAYS days, so a 14-day look-back reads exact days.
for _lvl, _ref in (("account", "insights_account_daily.csv"), ("campaign", "insights_campaign_daily.csv")):
    for _bd in DAILY_BD:
        ITEMS[f"bd_{_lvl}_{_bd}_daily"] = {
            "level": "ad_account" if _lvl == "account" else "campaign", "bd": _bd, "breakdowns": BD[_bd], "daily": True,
            "fields": BASE_FIELDS + ([] if _lvl == "account" else ["id", "name", "attribution_setting"]),
            "file": f"insights_{_lvl}_daily_by_{_bd}.csv", "ref": _ref}
ITEMS["bd_ad_age_gender"] = {"level": "ad", "bd": "age_gender", "breakdowns": BD["age_gender"], "fields": AD_FIELDS,
                             "file": "insights_ad_monthly_by_age_gender.csv", "ref": "insights_ad_daily.csv",
                             "monthly": "ad_monthly_by_age_gender.csv", "lifetime": "insights_ad_lifetime_by_age_gender.csv"}
ITEMS["bd_ad_placement"] = {"level": "ad", "bd": "placement", "breakdowns": BD["placement"],
                            "fields": [f for f in AD_FIELDS if f not in ("reach", "frequency")], "file": None,
                            "ref": "insights_ad_daily.csv", "monthly": "ad_monthly_by_placement.csv",
                            "lifetime": "insights_ad_lifetime_by_placement.csv"}
ITEMS["bd_ad_asset"] = {"level": "ad", "bd": "asset", "breakdowns": None, "fields": ASSET_FIELDS, "file": None, "ref": None,
                        "monthly": "ad_monthly_by_asset.csv", "lifetime": "insights_ad_lifetime_by_asset.csv"}
# The lifetime asset file as the first connector pull wrote it (text matched back to creatives.csv where exact).
ASSET_COLS = ["ad_id", "ad_name", "adset_id", "campaign_id", "asset_type", "asset_id", "asset_text", "asset_hash", "spend",
              "impressions", "link_clicks", "landing_page_views", "add_to_cart", "purchases", "purchase_value",
              "cost_per_3s_play", "roas", "text_match", "inferred_text", "inferred_hash", "media_ref",
              "n_variants_in_creative", "source_file"]
SUMS = ["spend", "impressions", "link_clicks", "landing_page_views", "add_to_cart", "initiate_checkout", "purchases",
        "purchase_value", "thruplays", "video_plays", "video_2s_continuous_plays", "video_3s_plays_derived"]
AD_KEY = ["ad_id", "ad_name", "adset_id", "campaign_id"]
MONTHLY_COLS = {bd: ["month", "date_start", "date_stop", *AD_KEY, *cols, *SUMS, "attribution_setting"]
                for bd, cols in (("age_gender", BD["age_gender"]), ("placement", BD["placement"]),
                                 ("asset", ["asset_type", "asset_id"]))}
OWNED = "bd_lifetime_owned"


def _mcp():
    from core.connect import meta_mcp
    return meta_mcp


def _dir(meta: Path) -> Path:
    return Path(meta) / "breakdowns"


def _key(item: str) -> list[str]:
    spec = ITEMS[item]
    if spec["bd"] == "asset":
        return ["month", "ad_id", "asset_type", "asset_id"]
    ids = {"ad_account": [], "campaign": ["campaign_id"], "ad": ["ad_id"]}[spec["level"]]
    return ["date_start" if spec.get("daily") else "month", *ids, *BD[spec["bd"]]]


# ------------------------------------------------------------------ what is held

def lifetime_owned(meta: Path, item: str) -> bool:
    """True when this module may write the item's lifetime file: none exists yet, or it wrote it before."""
    f = ITEMS[item].get("lifetime")
    if not f:
        return False
    return not (Path(meta) / f).exists() or f in (_mcp()._sync_state(meta).get(OWNED) or [])


def _month_spend(df: pd.DataFrame | None, since: str, until: str) -> pd.Series:
    if df is None or df.empty or "spend" not in df.columns:
        return pd.Series(dtype=float)
    df = df[(df.date_start >= since) & (df.date_start <= until)] if "date_start" in df.columns else df
    month = df["month"] if "month" in df.columns else df.date_start.str[:7]
    return pd.to_numeric(df.spend, errors="coerce").fillna(0).groupby(month).sum()


def _landed(meta: Path, item: str) -> pd.DataFrame | None:
    spec = ITEMS[item]
    return read(Path(meta) / spec["file"]) if spec["file"] else read(_dir(meta) / spec["monthly"])


def short_months(meta: Path, item: str, months: list[str], since: str, until: str) -> list[str]:
    """Months whose landed rows add up to less (or more) than the daily file's spend for that month."""
    spec = ITEMS[item]
    if not spec["ref"]:
        return []
    ref = _month_spend(read(Path(meta) / spec["ref"]), since, until)
    got = _month_spend(_landed(meta, item), since, until)
    return [m for m in months if ref.get(m, 0) > 0 and abs(got.get(m, 0) - ref[m]) > ref[m] * TOLERANCE]


def done_months(meta: Path, item: str, months: list[str], since: str, until: str) -> set[str]:
    st = _mcp()._sync_state(meta)
    if not ITEMS[item]["ref"]:
        return set(months) & set((st.get("backfill") or {}).get(item, []))
    accepted = set(((st.get("bd_short") or {}).get(item) or {}).get("accepted", []))
    short = set(short_months(meta, item, months, since, until))
    return {m for m in months if m not in short or m in accepted}


# ------------------------------------------------------------------ plan

def windows(meta: Path, item: str, today: date) -> list[tuple[date, date, str]]:
    """Backfill months not done yet (one call each), then the previous and the current month together."""
    mm = _mcp()
    start = mm.backfill_start(meta, today)
    until = today - timedelta(days=1)
    if start is None or start > until:
        return []
    if ITEMS[item].get("daily"):
        start = max(start, until - timedelta(days=DAILY_BD_DAYS - 1))
    first = until.replace(day=1)
    recent = max((first - timedelta(days=1)).replace(day=1), start)
    old = [(s, e) for s, e in mm._month_windows(start, until) if s < recent]
    done = done_months(meta, item, [str(s)[:7] for s, _ in old], str(start), str(until))
    out = [(s, e, f"backfill {str(s)[:7]}: one call for the month") for s, e in old if str(s)[:7] not in done]
    out.append((recent, until, f"the previous and the current month ({str(recent)[:7]} to {str(until)[:7]}): Meta adds "
                               "late purchases"))
    return out


def call_args(account_id: str, item: str, since: date, until: date, breakdowns: list[str]) -> dict:
    spec = ITEMS[item]
    fields = spec["fields"] + (["cost_per_video_view"] if breakdowns == ["video_asset"] else [])
    args = {"ad_account_id": account_id.removeprefix("act_"), "level": spec["level"],
            "time_increment": "1" if spec.get("daily") else "monthly",
            "time_range": json.dumps({"since": str(since), "until": str(until)}), "breakdowns": breakdowns,
            "fields": fields, "object_state": "live", "limit": _mcp().SEARCH_LIMIT, "include_additional_context": False,
            "reporting_purpose": ["metric_lookup"], "advertiser_job": "report_measure_or_look_up"}
    if spec["level"] != "ad_account":       # account level takes no filter; below it, only what spent comes back
        args["filtering"] = [{"field": "amount_spent", "operator": "GREATER_THAN", "value": ["0"]}]
    return args


def plan_items(brand_root: Path, account_id: str, today: date | None = None) -> list[dict]:
    today = today or date.today()
    meta = Path(brand_root) / "meta"
    out = []
    for item, spec in ITEMS.items():
        if spec["bd"] in ("placement", "asset") and not lifetime_owned(meta, item):
            continue                       # lifetime file from another pull: kept, not rebuilt
        part = 1
        for s, e, why in windows(meta, item, today):
            for bds in ([[b] for b in ASSET_BREAKDOWNS] if spec["bd"] == "asset" else [spec["breakdowns"]]):
                label = f"{spec['level']} x {'day' if spec.get('daily') else 'month'} x {'/'.join(bds)}"
                out.append({"item": item, "part": part, "tool": "ads_get_ad_entities",
                            "args": call_args(account_id, item, s, e, bds), "window": [str(s), str(e)],
                            "backfill": why.startswith("backfill"), "why": f"{label}: {why}"})
                part += 1
    return out


# ------------------------------------------------------------------ rows

def _metrics(e: dict) -> dict:
    mm = _mcp()
    n = mm._num
    m = {"spend": n(e.get("amount_spent")), "impressions": n(e.get("impressions")), "reach": n(e.get("reach")),
         "frequency": n(e.get("frequency")), "link_clicks": n(e.get("link_click")),
         "landing_page_views": n(e.get("omni_landing_page_view")), "add_to_cart": n(e.get("omni_add_to_cart")),
         "initiate_checkout": n(e.get("omni_initiated_checkout")), "purchases": n(e.get("omni_purchase")),
         "purchase_value": n(e.get("omni_purchase_values")), "video_3s_plays": n(e.get("3_second_video_plays")),
         "thruplays": n(e.get("video_thruplay_watched_actions")), "video_plays": n(e.get("video_play_actions")),
         "video_2s_continuous_plays": n(e.get("video_continuous_2_sec_watched_actions")),
         "cost_per_3s_play": n(e.get("cost_per_video_view"))}
    sp, pu, pv = m["spend"], m["purchases"], m["purchase_value"]
    m["roas"] = pv / sp if sp and pv is not None else None
    m["cost_per_purchase"] = sp / pu if pu and sp is not None else None
    cpv = m["cost_per_3s_play"]
    m["video_3s_plays_derived"] = round(sp / cpv) if sp and cpv else None
    return m


def _delivered(m: dict) -> bool:
    return bool(m.get("spend") or m.get("impressions") or m.get("purchases") or m.get("purchase_value"))


def rows(item: str, raw: dict) -> list[dict]:
    """One landing row per delivered entity x month x breakdown value (padding rows never land)."""
    spec = ITEMS[item]
    bds = (raw.get("input") or {}).get("breakdowns") or spec["breakdowns"] or []
    out = []
    for e in _mcp()._entities(raw):
        m = _metrics(e)
        if not _delivered(m):
            continue
        r = {"date_start": e.get("date_start"), "date_stop": e.get("date_stop", e.get("date_start")),
             "month": str(e.get("date_start"))[:7], **m}
        a = e.get("attribution_setting")
        r["attribution_setting"] = a if isinstance(a, str) else ""
        if spec["level"] == "campaign":
            r |= {"campaign_id": e.get("id"), "campaign_name": e.get("name")}
        elif spec["level"] == "ad":
            r |= {"ad_id": e.get("id"), "ad_name": e.get("name"), "adset_id": e.get("adset_id", ""),
                  "campaign_id": e.get("campaign_id", "")}
        if spec["bd"] == "asset":
            b = bds[0]
            v = e.get(b)
            r |= {"asset_type": ASSET_BREAKDOWNS.get(b, b), "asset_id": "" if v in (None, "null") else str(v)}
        else:
            r |= {c: e.get(c) or "" for c in BD[spec["bd"]]}
        out.append(r)
    return out


def _text(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    fmt = _mcp()._fmt
    df = df.reindex(columns=cols)
    for c in cols:
        df[c] = [x if isinstance(x, str) else ("" if x is None or (isinstance(x, float) and x != x) else fmt(x)) for x in df[c]]
    return df


def _replace(path: Path, new: pd.DataFrame, key: list[str], lo: str, hi: str, cols: list[str],
             types: set[str] | None = None) -> dict:
    """Rows of the window [lo, hi] (and, for assets, of the asset types asked) are replaced by what came back."""
    old = read(path)
    new = _text(new, cols)
    if old is None or old.empty:
        out, dropped, changed = new, 0, 0
    else:
        old = old.reindex(columns=list(dict.fromkeys([*old.columns, *cols]))).fillna("")
        win = (old.date_start >= lo) & (old.date_start <= hi)
        if types is not None:
            win &= old.asset_type.isin(types)
        k_old = old[win][key].agg("\x1f".join, axis=1) if win.any() else pd.Series(dtype=str)
        k_new = set(new[key].agg("\x1f".join, axis=1)) if len(new) else set()
        dropped = int((~k_old.isin(k_new)).sum())
        changed = int(k_old.isin(k_new).sum())
        out = pd.concat([old[~win], new.reindex(columns=old.columns).fillna("")], ignore_index=True)
    out = out.drop_duplicates(key, keep="last").sort_values([c for c in ("month", *key) if c in out.columns], kind="stable")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    out.to_csv(tmp, index=False)
    tmp.replace(path)
    return {"rows": len(new), "replaced": changed, "dropped": dropped, "total": len(out)}


# ------------------------------------------------------------------ ingest

def ingest(brand_root: Path, groups: dict[str, list[dict]], today: date | None = None) -> dict:
    """Fold breakdown results into the landing files; mark months done; rebuild the lifetime files this module owns."""
    mm = _mcp()
    meta = Path(brand_root) / "meta"
    stats = {}
    for item, raws in groups.items():
        spec = ITEMS[item]
        by_win: dict[tuple[str, str], list[dict]] = {}
        for raw in raws:
            tr = raw["input"]["time_range"]
            tr = json.loads(tr) if isinstance(tr, str) else tr
            by_win.setdefault((tr["since"], tr["until"]), []).append(raw)
        st_item = {"rows": 0, "months_done": [], "short_months": []}
        months = set()
        for (lo, hi), rs in sorted(by_win.items()):
            df = pd.DataFrame([r for raw in rs for r in rows(item, raw)])
            types = None
            if spec["bd"] == "asset":
                types = {ASSET_BREAKDOWNS.get(((raw.get("input") or {}).get("breakdowns") or ["?"])[0], "?") for raw in rs}
            if spec["file"]:
                cols = HEADERS[spec["file"]]
                r = _replace(meta / spec["file"], df, _key(item), lo, hi, cols)
                st_item["rows"] += r["rows"]
            if spec.get("monthly"):
                cols = MONTHLY_COLS[spec["bd"]]
                r = _replace(_dir(meta) / spec["monthly"], df, _key(item), lo, hi, cols, types)
                if not spec["file"]:
                    st_item["rows"] += r["rows"]
            months |= mm._window_months(lo, hi)
        st = mm._sync_state(meta)
        start = mm.backfill_start(meta, today or date.today())
        lo_all = str(start) if start else "0000"
        hi_all = str((today or date.today()) - timedelta(days=1))
        if spec["ref"]:
            short = set(short_months(meta, item, sorted(months), lo_all, hi_all))
            sh = st.setdefault("bd_short", {}).setdefault(item, {"tries": {}, "accepted": []})
            recent = str(((date.fromisoformat(hi_all).replace(day=1)) - timedelta(days=1)).replace(day=1))[:7]
            for m in sorted(months):
                if m >= recent:            # asked again every night anyway: only backfill months are ever accepted
                    continue
                if m in short:
                    sh["tries"][m] = int(sh["tries"].get(m, 0)) + 1
                    if sh["tries"][m] >= SHORT_TRIES and m not in sh["accepted"]:
                        sh["accepted"].append(m)
                else:
                    sh["tries"].pop(m, None)
            st_item["short_months"] = sorted(short)
            st_item["months_done"] = sorted(months - short)
        else:
            done = set((st.setdefault("backfill", {})).get(item, [])) | months
            st["backfill"][item] = sorted(done)
            st_item["months_done"] = sorted(months)
        mm._save_sync_state(meta, st)
        stats[item] = st_item
    for item in ITEMS:
        if ITEMS[item].get("lifetime") and (item in groups) and lifetime_owned(meta, item):
            stats.setdefault(item, {})["lifetime_rows"] = build_lifetime(meta, item, today)
    return stats


# ------------------------------------------------------------------ lifetime

def build_lifetime(meta: Path, item: str, today: date | None = None) -> int:
    """The item's lifetime file: its ad x month rows summed over the months Meta keeps."""
    mm = _mcp()
    spec = ITEMS[item]
    m = read(_dir(meta) / spec["monthly"])
    if m is None or m.empty:
        return 0
    start = mm.backfill_start(meta, today or date.today())
    if start is not None:
        m = m[m.month >= str(start)[:7]]
    cols = ["asset_type", "asset_id"] if spec["bd"] == "asset" else BD[spec["bd"]]
    d = m.copy()
    for c in SUMS:
        d[c] = pd.to_numeric(d[c], errors="coerce") if c in d.columns else float("nan")
    g = d.sort_values("month").groupby(["ad_id", *cols], dropna=False)
    agg = g[SUMS].sum(min_count=1).reset_index()
    names = g[["ad_name", "adset_id", "campaign_id"]].last().reset_index()
    out = agg.merge(names, on=["ad_id", *cols])
    sp, pv, d3 = out.spend, out.purchase_value, out.video_3s_plays_derived
    out["roas"] = (pv.fillna(0) / sp).where(sp > 0).round(4)
    out["cost_per_3s_play"] = (sp / d3).where(d3 > 0).round(2)
    if spec["bd"] == "asset":
        out = resolve_assets(meta, out)
        out["source_file"] = f"breakdowns/{spec['monthly']}"
        header = ASSET_COLS
    else:
        header = HEADERS[spec["lifetime"]]
    out = out.sort_values(["ad_id", *cols], kind="stable")
    _text(out, header).to_csv(Path(meta) / spec["lifetime"], index=False)
    st = mm._sync_state(meta)
    st[OWNED] = sorted(set(st.get(OWNED) or []) | {spec["lifetime"]})
    mm._save_sync_state(meta, st)
    return len(out)


def _norm(t) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(t or ""))).strip().lower()


def text_hash(t) -> str:
    """sha1 of the normalised text, first 12 characters (the creative library's copy_hash)."""
    return hashlib.sha1(_norm(t).encode("utf-8")).hexdigest()[:12]


def _variants(r: dict | None) -> tuple[dict[str, list[tuple[str, str]]], dict[str, int]]:
    """asset type -> distinct (key, value) the ad's current creative holds, and the raw entry count per type."""
    out = {k: [] for k in ("body", "title", "description", "video", "image")}
    raw = {k: 0 for k in out}
    if not r:
        return out, raw

    def add(t, key, val):
        if key:
            raw[t] += 1
            if key not in [k for k, _ in out[t]]:
                out[t].append((key, val))
    try:
        afs = json.loads(r.get("asset_feed_spec_json") or "{}") or {}
    except ValueError:
        afs = {}
    for t, k in (("body", "bodies"), ("title", "titles"), ("description", "descriptions")):
        for b in afs.get(k) or []:
            add(t, _norm(b.get("text")), b.get("text"))
    for v in afs.get("videos") or []:
        add("video", v.get("video_id"), v.get("video_id"))
    for i in afs.get("images") or []:
        add("image", i.get("hash"), i.get("hash"))
    for t, col in (("body", "primary_text"), ("title", "headline"), ("description", "description")):
        if not out[t] and r.get(col):
            add(t, _norm(r[col]), r[col])
    for t, col in (("video", "video_ids"), ("image", "image_hash")):
        if not out[t] and r.get(col):
            for v in str(r[col]).split(","):
                add(t, v.strip(), v.strip())
    return out, raw


def resolve_assets(meta: Path, df: pd.DataFrame) -> pd.DataFrame:
    """Meta returns asset ids only. Match each back to its text or media where that is exact (creatives.csv):
    single_variant_ad (the creative has one variant of that type), elimination (all but one id already known),
    propagated (the id was matched in another ad); else unresolved. inferred_text pairs ids in ascending order with
    the feed's list order where ids, entries and texts are one to one (never overwrites asset_text)."""
    cre = read(Path(meta) / "creatives.csv")
    cr = {r["ad_id"]: r for r in cre.to_dict("records")} if cre is not None and "ad_id" in cre.columns else {}
    V, RAW = {}, {}
    for ad in set(df.ad_id):
        V[ad], RAW[ad] = _variants(cr.get(ad))
    ids_by: dict[tuple[str, str], set[str]] = {}
    for ad, at, aid in zip(df.ad_id, df.asset_type, df.asset_id):
        if aid:
            ids_by.setdefault((ad, at), set()).add(aid)
    resolved, origin, conflicts = {}, {}, set()

    def assign(at, aid, key, val, how, ad):
        k = (at, aid)
        if k in resolved and resolved[k][0] != key:
            conflicts.add(k)
            return False
        if k not in resolved:
            resolved[k] = (key, val, how)
        origin.setdefault(k, set()).add(ad)
        return True

    for (ad, at), ids in ids_by.items():
        vs = V[ad][at]
        if len(vs) == 1 and len(ids) <= RAW[ad][at]:
            for aid in ids:
                assign(at, aid, vs[0][0], vs[0][1], "single_variant_ad", ad)
    changed = True
    while changed:
        changed = False
        for (ad, at), ids in ids_by.items():
            vs = V[ad][at]
            if len(vs) < 2 or len(ids) != len(vs) or RAW[ad][at] != len(vs):
                continue
            open_ids = [i for i in ids if (at, i) not in resolved]
            used = {resolved[(at, i)][0] for i in ids if (at, i) in resolved}
            open_vs = [v for v in vs if v[0] not in used]
            if len(open_ids) == 1 and len(open_vs) == 1 and (at, open_ids[0]) not in resolved:
                assign(at, open_ids[0], open_vs[0][0], open_vs[0][1], "elimination", ad)
                changed = True
    for k in conflicts:
        resolved.pop(k, None)
    inferred = {}
    for (ad, at), ids in ids_by.items():
        vs = V[ad][at]
        if at in ("body", "title", "description") and len(vs) >= 2 and len(ids) == len(vs) == RAW[ad][at]:
            for aid, (_, val) in zip(sorted(ids, key=lambda x: int(x) if x.isdigit() else 0), vs):
                inferred[(ad, at, aid)] = val
    out = df.copy()
    rec = []
    for ad, at, aid in zip(out.ad_id, out.asset_type, out.asset_id):
        key, val, how = resolved.get((at, aid), ("", "", "conflict" if (at, aid) in conflicts else "unresolved"))
        if how in ("single_variant_ad", "elimination") and ad not in origin.get((at, aid), set()):
            how = "propagated"
        is_text = at in ("body", "title", "description")
        iv = inferred.get((ad, at, aid), "")
        rec.append({"asset_text": val if is_text and key else "", "asset_hash": text_hash(val) if is_text and key else "",
                    "media_ref": val if not is_text and key else "", "text_match": how, "inferred_text": iv,
                    "inferred_hash": text_hash(iv) if iv else "", "n_variants_in_creative": len(V[ad][at])})
    return pd.concat([out.reset_index(drop=True), pd.DataFrame(rec)], axis=1)


# ------------------------------------------------------------------ placement months from days

PL_MARK = "placement_monthly_from_daily"
PL_FILES = {"account": "insights_account_monthly_by_placement.csv", "campaign": "insights_campaign_monthly_by_placement.csv"}
PL_SUM = ["spend", "impressions", "link_clicks", "landing_page_views", "add_to_cart", "initiate_checkout", "purchases",
          "purchase_value", "video_3s_plays", "thruplays"]


def placement_monthly(meta: Path) -> dict:
    """Account and campaign x month x placement summed from campaign x placement x day (connector brands only: a
    brand whose monthly placement files came from Meta keeps them). Reach and frequency stay blank."""
    meta = Path(meta)
    st = _mcp()._sync_state(meta)
    if not st.get(PL_MARK) and any((meta / f).exists() for f in PL_FILES.values()):
        return {"skipped": "monthly placement files came from Meta"}
    d = read(meta / "insights_campaign_daily_by_placement.csv")
    if d is None or d.empty:
        return {}
    for c in PL_SUM:
        d[c] = pd.to_numeric(d[c], errors="coerce") if c in d.columns else float("nan")
    d = d[(d.spend.fillna(0) > 0) | (d.impressions.fillna(0) > 0) | (d.purchases.fillna(0) > 0)]
    if d.empty:
        return {}
    first, last = d.date_start.min(), d.date_start.max()
    out = {}
    for lvl, f in PL_FILES.items():
        keys = ["month", *(["campaign_id"] if lvl == "campaign" else []), *BD["placement"]]
        g = d.sort_values("date_start").groupby(keys, dropna=False)
        m = g[PL_SUM].sum(min_count=1).reset_index()
        if lvl == "campaign":
            m = m.merge(g[["campaign_name", "attribution_setting"]].last().reset_index(), on=keys)
        m["date_start"] = [max(f"{x}-01", first) for x in m.month]
        m["date_stop"] = [min(str((date.fromisoformat(f"{x}-01") + timedelta(days=32)).replace(day=1) - timedelta(days=1)),
                              last) for x in m.month]
        sp, pu, pv = m.spend, m.purchases, m.purchase_value
        m["roas"] = (pv.fillna(0) / sp).where(sp > 0).round(6)
        m["cost_per_purchase"] = (sp / pu).where(pu > 0).round(2)
        _text(m.sort_values(keys, kind="stable"), HEADERS[f]).to_csv(meta / f, index=False)
        out[lvl] = len(m)
    st = _mcp()._sync_state(meta)
    st[PL_MARK] = True
    _mcp()._save_sync_state(meta, st)
    return out

