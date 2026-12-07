"""Derived warehouse tables: built once from what is already stored, so every analysis reads the warehouse
and nothing is pulled from Meta again.

    python -m core.memory.derived clients/<brand>

Builds (CREATE OR REPLACE, seconds; also run at the end of every sync by core/memory/models.build):
  main.budget_events    one row per daily-budget change in the activity log: entity, level, old, new, step %
  main.adset_audiences  one row per ad set: audience type and funnel stage (the data-analyst classifier), plus
                        lookalike seed and width, number of interests, age range, gender, Advantage+, placements,
                        retargeting window
  main.ad_elements      one row per ad: format, CTA button, the media asset behind it and every label the
                        creative tagger gave that asset (v1 fields, and v2 visual fields when present)

The adset daily rows the analyses need already live in main.meta_daily_insights (level = 'adset').
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pandas as pd

from core.memory import warehouse

MONEY = re.compile(r"([\d,]+(?:\.\d+)?)\s*[A-Z]{3}\s*Per day", re.I)


def _df(con, sql: str) -> pd.DataFrame | None:
    try:
        return con.execute(sql).df()
    except Exception:
        return None


def _replace(con, name: str, df: pd.DataFrame) -> int:
    con.register("_d", df)
    con.execute(f"CREATE OR REPLACE TABLE main.{name} AS SELECT * FROM _d")
    con.unregister("_d")
    return len(df)


def _amount(v) -> float | None:
    m = MONEY.search(str(v or ""))
    return float(m.group(1).replace(",", "")) if m else None


def budget_events(con) -> pd.DataFrame:
    e = _df(con, """SELECT event_time, event_type, object_id, object_name, campaign_id, actor_name, old_value, new_value
                    FROM main.meta_activity_log
                    WHERE event_type IN ('Campaign budget updated', 'Ad set budget updated')""")
    cols = ["event_time", "date", "level", "entity_id", "entity_name", "campaign_id", "old_budget", "new_budget", "step_pct", "actor"]
    if e is None or e.empty:
        return pd.DataFrame(columns=cols)
    e["old_budget"] = e.old_value.map(_amount)
    e["new_budget"] = e.new_value.map(_amount)
    e = e.dropna(subset=["old_budget", "new_budget"])
    e = e[(e.old_budget > 0) & (e.new_budget != e.old_budget)].copy()
    e["event_time"] = pd.to_datetime(e.event_time)
    e["date"] = e.event_time.dt.date
    e["level"] = e.event_type.map({"Campaign budget updated": "campaign", "Ad set budget updated": "adset"})
    e["entity_id"] = e.object_id.astype(str)
    e["step_pct"] = (100 * (e.new_budget / e.old_budget - 1)).round(1)
    e = e.rename(columns={"object_name": "entity_name", "actor_name": "actor"})
    return e[cols].sort_values("event_time").reset_index(drop=True)


def _classifier():
    from core.engine.workspace import AGENT_DIR
    p = AGENT_DIR / "skills" / "data-analyst" / "scripts" / "audience_analysis.py"
    spec = importlib.util.spec_from_file_location("_aud", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEEDS = [("purchase", r"purchase|buyer|customer|client list|klaviyo"), ("add_to_cart", r"add to cart|atc|checkout"),
         ("visitors", r"visitor|website|view content|\bwv\b"), ("engagers", r"engag|video|instagram|facebook|follow|saves?")]


def _seed(names: list[str]) -> str | None:
    if not names:
        return None
    found = {s for n in names for s, rx in SEEDS if re.search(rx, n, re.I)}
    return "mixed" if len(found) > 1 else (found.pop() if found else "other")


def _width(names: list[str]) -> str | None:
    """Width band of the lookalikes in one ad set; several slices from 1-2% up to 6-10% count as one stacked range."""
    lo = hi = None
    for n in names:
        m = re.search(r"(\d+)%(?:\s*to\s*(\d+)%)?", n)
        if m:
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            a = 0 if m.group(2) is None else a          # "2%" means 0-2%
            lo, hi = min(lo if lo is not None else a, a), max(hi or 0, b)
    if hi is None:
        return None
    if lo <= 2 and hi >= 6:
        return "stacked 0-10%"
    return "0-2%" if hi <= 2 else ("up to 5%" if hi <= 5 else "5-10%")


def adset_audiences(con) -> pd.DataFrame:
    a = _df(con, "SELECT * FROM raw.meta_adsets")
    if a is None or a.empty:
        return pd.DataFrame()
    A = _classifier()
    a = a.drop_duplicates("adset_id", keep="last").reset_index(drop=True)
    cls = pd.DataFrame([A.classify(r) for r in a.to_dict("records")])
    out = pd.DataFrame({"adset_id": a.adset_id.astype(str), "adset_name": a.get("adset_name"),
                        "campaign_id": a.campaign_id.astype(str), "campaign_name": a.get("campaign_name")})
    out = pd.concat([out, cls], axis=1)
    lals = a.get("lookalike_audiences", pd.Series([None] * len(a))).map(A.split_names)
    out["lal_seed"] = lals.map(_seed)
    out["lal_width"] = lals.map(_width)
    dt = a.get("detailed_targeting", pd.Series([None] * len(a))).fillna("")
    out["n_interests"] = dt.map(lambda s: len([x for x in str(s).split(";") if x.strip()]))
    out["interest_stack"] = out.n_interests.map(lambda n: "none" if n == 0 else ("single" if n == 1 else ("2-3" if n <= 3 else "4+")))
    num = lambda c: pd.to_numeric(a.get(c, pd.Series([None] * len(a))), errors="coerce")
    out["age_min"], out["age_max"] = num("age_min"), num("age_max")
    out["age_range"] = [f"{int(x) if x == x else 18}-{int(y) if y == y else 65}" for x, y in zip(out.age_min, out.age_max)]
    out["placements"] = a.get("placements_mode", pd.Series(["unknown"] * len(a))).fillna("unknown").str.replace("_", " ")
    ca = a.get("custom_audiences", pd.Series([""] * len(a))).fillna("")
    out["retarget_window_days"] = ca.map(lambda s: max([int(x) for x in re.findall(r"(\d+)\s*days?", str(s))] or [0]) or None)
    ex = a.get("excluded_custom_audiences", pd.Series([""] * len(a))).fillna("")
    out["excludes_buyers"] = ex.map(lambda s: bool(re.search(r"purchase|buyer|customer|client", str(s), re.I)))
    out["optimisation"] = a.get("optimization_goal")
    out["budget_level"] = a.get("budget_level")
    pset = a.get("product_set_id", pd.Series([None] * len(a)))
    out["catalogue"] = pset.notna() & (pset.astype(str).str.strip() != "")
    return out


def _tags(root: Path) -> dict[str, dict]:
    tags: dict[str, dict] = {}
    tdir = root / "creative_library" / "tags"
    for p in sorted(tdir.glob("*.json")) if tdir.exists() else []:
        try:
            tags[p.stem] = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    for p in sorted((root / "creative_library" / "tags_v2").glob("*.json")) if (root / "creative_library" / "tags_v2").exists() else []:
        try:
            tags.setdefault(p.stem, {}).update({f"v2_{k}": v for k, v in json.loads(p.read_text(encoding="utf-8")).items()
                                                if not k.startswith("_")})
        except (OSError, ValueError):
            continue
    return tags


def _assets_by_ad(root: Path) -> dict[str, list[str]]:
    """Asset stems per ad: the library manifest, plus media/ad_media.csv (ads whose media the nightly pull saved)."""
    files = [root / "creative_library" / "manifest.csv", root / "creative_library" / "media" / "ad_media.csv"]
    rows = [r for p in files if p.exists() for r in pd.read_csv(p, dtype=str).to_dict("records")]
    out: dict[str, list[str]] = {}
    for r in rows:
        stems = []
        for col in ("local_files", "poster_files"):
            v = r.get(col)
            if isinstance(v, str):
                stems += [Path(x).stem for x in v.split("|") if x and not Path(x).name.startswith("dpa_preview_")]
        if r.get("ad_id"):
            out.setdefault(str(r["ad_id"]), [])
            out[str(r["ad_id"])] += [x for x in stems if x not in out[str(r["ad_id"])]]
    return out


def ad_elements(con, root: Path) -> pd.DataFrame:
    c = _df(con, "SELECT ad_id, adset_id, campaign_id, format, cta, video_ids, video_lengths_s FROM main.meta_creatives")
    if c is None or c.empty:
        return pd.DataFrame()
    tags, man = _tags(root), _assets_by_ad(root)

    def asset(r):
        for s in man.get(str(r["ad_id"]), []):
            if s in tags:
                return s
        for x in re.split(r"[;,|\s]+", str(r.get("video_ids") or "")):
            if x in tags:
                return x
        return None

    c["ad_id"] = c.ad_id.astype(str)
    c["cta_button"] = c.cta.fillna("NONE").map(lambda s: s.split(",")[0].strip() or "NONE")
    c["asset_id"] = [asset(r) for r in c.to_dict("records")]
    fields = sorted({k for t in tags.values() for k in t if not k.startswith("_") and k not in ("summary", "transcript", "hook_note", "offer_note")})
    for f in fields:
        c[f"el_{f}"] = c.asset_id.map(lambda x, f=f: (tags[x].get(f) if isinstance(x, str) and x in tags else None))
        c[f"el_{f}"] = c[f"el_{f}"].map(lambda v: v if v is None or isinstance(v, (str, int, float, bool)) else json.dumps(v))
    return c.drop(columns=["cta", "video_ids"])


def build(root: str | Path, con=None) -> dict:
    root = Path(root).resolve()
    own = con is None
    con = con or warehouse.connect(root / "warehouse.duckdb")
    try:
        out = {"budget_events": _replace(con, "budget_events", budget_events(con))}
        aud = adset_audiences(con)
        if not aud.empty:
            out["adset_audiences"] = _replace(con, "adset_audiences", aud)
        el = ad_elements(con, root)
        if not el.empty:
            out["ad_elements"] = _replace(con, "ad_elements", el)
            out["ads_with_labels"] = int(el.asset_id.notna().sum())
        return out
    finally:
        if own:
            con.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(build(sys.argv[1]), indent=1))
