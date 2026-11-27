"""Andromeda-era structure: few broad campaigns, lots of different creative.

Consolidation check
  - ad sets that cannot leave learning: under ~50 purchases a week each (campaign purchases over the last 7 days
    split across its live ad sets; Meta's learning phase wants about 50 optimisation events a week per ad set)
  - too many live sales campaigns splitting the same broad audience: proposes merging the learning-limited ones
Creative diversity check
  - live ads counted by format and by angle (the creative-intel labels)
  - near-duplicates: live ads sharing the same image, video or opening line. Meta's retrieval groups look-alike ads,
    so they compete with each other instead of reaching new people
  - gaps: formats and angles with no live ad, ranked by how they did for this brand before -> creative briefs
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd

LEARNING_EVENTS_WEEK = 50
NOT_ANGLES = {"catalog_dpa", "retargeting", "prospecting"}   # delivery types, not creative angles


def angle_columns(lab: pd.DataFrame) -> list[str]:
    """The brand's own angle labels: every yes/no column in creative-intel's label file (its taxonomy differs per brand)."""
    out = []
    for c in lab.columns:
        if c in NOT_ANGLES or c in ("ad_id", "months_live"):
            continue
        vals = set(lab[c].dropna().astype(str).str.lower().unique())
        if vals and vals <= {"true", "false", "1", "0", "1.0", "0.0"}:
            out.append(c)
    return out


def consolidation(con, today: date, max_broad_campaigns: int = 3) -> dict:
    until = today - timedelta(days=1)
    live = con.execute("""
        SELECT c.campaign_id, c.campaign_name, c.objective,
               (SELECT count(*) FROM raw.meta_adsets a WHERE a.campaign_id = c.campaign_id AND a.effective_status='ACTIVE') n_adsets
        FROM raw.meta_campaigns c WHERE c.effective_status = 'ACTIVE'""").df()
    wk = con.execute("SELECT entity_id campaign_id, sum(purchases) p7, sum(spend) s7 FROM main.meta_daily_insights "
                     "WHERE level='campaign' AND date > ? AND date <= ? GROUP BY 1",
                     [str(until - timedelta(days=7)), str(until)]).df()
    live = live.merge(wk, on="campaign_id", how="left").fillna({"p7": 0, "s7": 0})
    live["per_adset_week"] = live.p7 / live.n_adsets.clip(lower=1)
    live["learning_limited"] = live.per_adset_week < LEARNING_EVENTS_WEEK
    idle = live[live.s7 <= 0]
    sales = live[live.objective.astype(str).str.upper().str.contains("SALES|CONVERSION|PRODUCT_CATALOG", regex=True)
                 & (live.s7 > 0)]
    limited = sales[sales.learning_limited]
    findings = []
    if len(sales) > max_broad_campaigns and len(limited) >= 2:
        findings.append({
            "check": "consolidate", "severity": "high",
            "campaigns": limited.campaign_name.tolist(),
            "why": (f"{len(sales)} live sales campaigns; {len(limited)} get under {LEARNING_EVENTS_WEEK} purchases a week per "
                    f"ad set, so they never leave learning. Merge the learning-limited ones into {max_broad_campaigns} or "
                    "fewer broad campaigns (one per real difference: prospecting, catalogue retargeting, sale) and let "
                    "creative do the targeting.")})
    if len(idle):
        findings.append({"check": "on_but_idle", "severity": "low", "campaigns": idle.campaign_name.tolist(),
                         "why": f"{len(idle)} campaign(s) are switched on but spent nothing in 7 days; switch them off "
                                "so the account shows what is really running."})
    for r in live[(live.n_adsets > 1) & (live.s7 > 0)].itertuples():
        if r.learning_limited:
            findings.append({"check": "too_many_adsets", "severity": "medium", "campaigns": [r.campaign_name],
                             "why": f"{r.n_adsets} live ad sets share {r.p7:.0f} purchases a week ({r.per_adset_week:.0f} each). "
                                    "Fewer ad sets would each learn faster."})
    return {"live_campaigns": int(len(live)), "live_sales_campaigns": int(len(sales)),
            "learning_limited": int(live.learning_limited.sum()),
            "table": live[["campaign_name", "n_adsets", "p7", "s7", "per_adset_week", "learning_limited"]].round(1).to_dict("records"),
            "findings": findings}


def diversity(con, root: Path, min_live_formats: int = 3, min_live_angles: int = 4) -> dict:
    live = con.execute("""
        SELECT a.ad_id, a.ad_name, m.format, m.image_url, m.video_ids, m.primary_text
        FROM raw.meta_ads a LEFT JOIN main.meta_creatives m USING (ad_id)
        WHERE a.effective_status = 'ACTIVE'""").df()
    labels_p = Path(root) / "outputs" / "creative-intel" / "creative_ads.csv"
    angles_hist = pd.DataFrame()
    if labels_p.exists():
        lab = pd.read_csv(labels_p, dtype={"ad_id": str})
        cols = angle_columns(lab)
        live = live.merge(lab[["ad_id", *cols]], on="ad_id", how="left")
        if "gp_r" in lab.columns or "purchase_value" in lab.columns:
            val = "purchase_value"
            rows = []
            for c in cols:
                on = lab[lab[c].astype(str).str.lower().isin(["true", "1", "1.0"])]
                if on.spend.sum() > 0:
                    rows.append({"angle": c, "spend": on.spend.sum(), "roas": on[val].sum() / on.spend.sum(), "ads": len(on)})
            angles_hist = pd.DataFrame(rows)
    else:
        cols = []
    fmt = live.format.fillna("unknown").value_counts().to_dict()
    ang = {c: int(live[c].astype(str).str.lower().isin(["true", "1", "1.0"]).sum()) for c in cols if c in live}
    dup_groups = []
    for key in ("image_url", "video_ids", "primary_text"):
        k = live[key].astype(str).str.strip().str[:80]
        k = k[(k != "") & (k.str.lower() != "nan") & (k.str.lower() != "none")]
        for v, idx in k.groupby(k).groups.items():
            if len(idx) > 1:
                dup_groups.append({"shared": key, "ads": live.loc[idx, "ad_name"].tolist()})
    findings = []
    if len(fmt) < min_live_formats:
        findings.append({"check": "formats", "severity": "medium",
                         "why": f"live ads use {len(fmt)} format(s) ({', '.join(fmt)}); aim for at least {min_live_formats} "
                                "(image, video, carousel, catalogue)."})
    live_angles = [a for a, n in ang.items() if n > 0]
    gaps = []
    if cols:
        hist = angles_hist.sort_values("roas", ascending=False) if not angles_hist.empty else pd.DataFrame(columns=["angle"])
        gaps = [{"angle": r.angle, "past_roas": round(r.roas, 2), "past_spend": round(r.spend), "past_ads": int(r.ads)}
                for r in hist.itertuples() if r.angle not in live_angles]
        if len(live_angles) < min_live_angles:
            findings.append({"check": "angles", "severity": "high",
                             "why": f"live ads cover {len(live_angles)} angle(s) ({', '.join(live_angles) or 'none labelled'}); "
                                    f"aim for {min_live_angles}+. Best unused angles by past ROAS: "
                                    + ", ".join(f"{g['angle']} ({g['past_roas']})" for g in gaps[:4])})
    if dup_groups:
        findings.append({"check": "near_duplicates", "severity": "medium",
                         "why": f"{len(dup_groups)} group(s) of live ads share the same image, video or opening line; Meta "
                                "treats them as one ad, so they compete instead of reaching new people. Keep the best of "
                                "each group and replace the rest with a new angle."})
    return {"live_ads": int(len(live)), "formats": fmt, "angles_live": ang, "near_duplicates": dup_groups[:20],
            "angle_gaps": gaps, "findings": findings}
