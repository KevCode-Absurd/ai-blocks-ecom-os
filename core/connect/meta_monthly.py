"""Monthly Meta files rolled up from the daily ones, for brands that only ever synced through the connector.

The token route (core/connect/meta_pull.py) asks Meta for month rows directly. The connector route (meta_mcp.py) only
asks for days, so a brand that started on the connector has no meta/insights_{campaign,adset,ad}_monthly.csv, and the
history jobs (data-analyst, account-auditor, creative-intel) stop with "BLOCKED: meta_insights_monthly".

    rollup(meta_dir)    writes the three monthly files from insights_campaign_daily.csv and insights_ad_daily.csv, and
                        (meta_breakdowns.placement_monthly) the account and campaign x month x placement files

It only writes files it owns: a brand whose monthly files came from Meta (no marker in .sync_state.json) is left alone.
Sums are exact for spend, clicks, purchases and value. Reach is not additive across days, so month reach and frequency
stay blank rather than overstated; ratios (CTR, CPM, ROAS) are recomputed from the summed parts.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from core.connect.meta_pull import HEADERS

MARK = "monthly_from_daily"
SUM = ["spend", "impressions", "link_clicks", "landing_page_views", "add_to_cart", "initiate_checkout", "purchases",
       "purchase_value", "video_3s_plays", "video_plays", "thruplays"]
FILES = {"campaign": "insights_campaign_monthly.csv", "adset": "insights_adset_monthly.csv", "ad": "insights_ad_monthly.csv"}


def _state(meta: Path) -> dict:
    p = meta / ".sync_state.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def owned(meta: Path) -> bool:
    """True when this module may (re)write the monthly files: none exist yet, or it wrote them before."""
    if _state(meta).get(MARK):
        return True
    return not any((meta / f).exists() for f in FILES.values())


def _csv(p: Path) -> pd.DataFrame | None:
    return pd.read_csv(p, dtype=str) if p.exists() and p.stat().st_size else None


def _roll(daily: pd.DataFrame, keys: list[str], first: dict[str, str]) -> pd.DataFrame:
    d = daily.copy()
    for c in SUM:
        d[c] = pd.to_numeric(d[c], errors="coerce") if c in d else pd.NA
    agg = {c: (c, lambda s: s.sum(min_count=1)) for c in SUM}
    agg.update({"date_start": ("date_start", "min"), "date_stop": ("date_stop", "max")})
    agg.update({k: (v, "last") for k, v in first.items() if v in d})
    m = d.sort_values("date_start").groupby(["month", *keys], dropna=False).agg(**agg).reset_index()
    sp, im, lc, pu, pv = (m[c].astype(float) for c in ("spend", "impressions", "link_clicks", "purchases", "purchase_value"))
    m["link_ctr_pct"] = (100 * lc / im).where(im > 0).round(6)
    m["cpm"] = (1000 * sp / im).where(im > 0).round(2)
    m["cost_per_link_click"] = (sp / lc).where(lc > 0).round(2)
    m["purchase_roas"] = (pv / sp).where(sp > 0).round(6)
    m["website_purchases"], m["website_purchase_value"] = m.purchases, m.purchase_value
    m["results"], m["result_value"] = m.purchases, m.purchase_value
    m["result_type"] = "actions:offsite_conversion.fb_pixel_purchase"
    return m


def _names(meta: Path, file: str, key: str, cols: list[str]) -> pd.DataFrame | None:
    s = _csv(meta / file)
    return None if s is None else s[[key, *[c for c in cols if c in s]]].drop_duplicates(key)


def rollup(meta: Path) -> dict:
    meta = Path(meta)
    from core.connect.meta_breakdowns import placement_monthly
    placement = placement_monthly(meta)   # account and campaign x month x placement, from campaign x placement x day
    if not owned(meta):
        return {"skipped": "monthly files came from Meta", "placement": placement}
    out: dict = {"placement": placement} if placement else {}
    camp = _csv(meta / "insights_campaign_daily.csv")
    if camp is not None and not camp.empty:
        m = _roll(camp, ["campaign_id"], {"campaign_name": "campaign_name", "objective": "objective",
                                          "attribution_setting": "attribution_setting"})
        m.reindex(columns=HEADERS[FILES["campaign"]]).sort_values(["month", "campaign_id"]).to_csv(meta / FILES["campaign"], index=False)
        out["campaign"] = len(m)
    ad = _csv(meta / "insights_ad_daily.csv")
    if ad is not None and not ad.empty:
        ads = _names(meta, "ads.csv", "ad_id", ["campaign_name", "adset_name", "creative_id"])
        if ads is not None:
            ad = ad.drop(columns=[c for c in ("campaign_name", "adset_name", "creative_id") if c in ad]).merge(ads, on="ad_id", how="left")
        a = _roll(ad, ["ad_id"], {"campaign_id": "campaign_id", "campaign_name": "campaign_name", "adset_id": "adset_id",
                                  "adset_name": "adset_name", "ad_name": "ad_name", "creative_id": "creative_id",
                                  "attribution_setting": "attribution_setting"})
        a.reindex(columns=HEADERS[FILES["ad"]]).sort_values(["month", "ad_id"]).to_csv(meta / FILES["ad"], index=False)
        out["ad"] = len(a)
        s = _roll(ad, ["adset_id"], {"campaign_id": "campaign_id", "campaign_name": "campaign_name", "adset_name": "adset_name",
                                     "attribution_setting": "attribution_setting"})
        s.reindex(columns=HEADERS[FILES["adset"]]).sort_values(["month", "adset_id"]).to_csv(meta / FILES["adset"], index=False)
        out["adset"] = len(s)
    if set(out) & set(FILES):
        st = _state(meta)
        st[MARK] = True
        (meta / ".sync_state.json").write_text(json.dumps(st, indent=2), encoding="utf-8")
    return out
