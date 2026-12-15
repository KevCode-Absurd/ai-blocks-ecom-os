"""Launch defaults: the preset every new object gets, the brand's own placement review, and the read-back check.

    preset   agents/d2c-meta-media-buyer/launch_defaults.yaml, overridden by clients/<brand>/launch_defaults.yaml
    review   placements whose ROAS was under half of break-even, with their numbers (exclude, or test if they are big)
    drift    after a launch, compare what Meta has live with the preset and report anything Meta switched on itself
"""

from __future__ import annotations

from pathlib import Path

import yaml
from core.engine.paths import AGENT_DIR  # the brand's pack version (core/pack/versions.py)
from core.engine import currency as _cur

AGENT = AGENT_DIR


def _merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in (b or {}).items():
        out[k] = _merge(a[k], v) if isinstance(v, dict) and isinstance(a.get(k), dict) else v
    return out


def load(root: Path | None = None) -> dict:
    base = yaml.safe_load((AGENT / "launch_defaults.yaml").read_text(encoding="utf-8"))
    p = Path(root) / "launch_defaults.yaml" if root else None
    return _merge(base, yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p and p.exists() else base


def excluded(preset: dict) -> set[tuple[str, str]]:
    return {tuple(x.split(":", 1)) for x in preset["placements"]["excluded"]}


def adset_fields(preset: dict, targeting: dict | None = None) -> dict:
    """Targeting for a new or edited ad set. Keeps every other audience control in `targeting` (a targeting write
    replaces the whole spec)."""
    pl, au = preset["placements"], preset["audience"]
    t = dict(targeting or {})
    if not pl["advantage_plus_placements"]:
        ex = excluded(preset)
        t["publisher_platforms"] = [p for p in pl["publisher_platforms"] if (p, "*") not in ex]
        t["facebook_positions"] = [x for x in pl["facebook_positions"] if ("facebook", x) not in ex]
        t["instagram_positions"] = [x for x in pl["instagram_positions"] if ("instagram", x) not in ex]
    t["targeting_automation"] = {**(t.get("targeting_automation") or {}), "advantage_audience": int(au["advantage_audience"])}
    out = {"targeting": t, "product_extensions": bool(au["product_extensions"]),
           "targeting_automation": {"advantage_audience": int(au["advantage_audience"])}}
    if not au["advantage_audience"]:
        out["advantage_audience_off_reason"] = au["off_reason"]
    return out


def ad_fields(preset: dict) -> dict:
    ce = preset["creative_enhancements"]
    on = set(ce.get("turned_on") or [])
    return {"url_tags": preset["utms"]["url_tags"],
            "advantage_plus_creative_defaults": ce["defaults"],
            "advantage_plus_creative_opt_out_features": [f for f in ce["opt_out"] if f not in on],
            "advantage_plus_creative_features": sorted(on)}


def enhancement_payload(preset: dict) -> dict:
    """The fields the Meta connector takes to switch extras off on an existing ad (sent alone, per its rules)."""
    f = ad_fields(preset)
    p = {"advantage_plus_creative_defaults": f["advantage_plus_creative_defaults"],
         "advantage_plus_creative_opt_out_features": f["advantage_plus_creative_opt_out_features"]}
    if f["advantage_plus_creative_features"]:
        p["advantage_plus_creative_features"] = f["advantage_plus_creative_features"]
    return p


def _split(v) -> list[str]:
    if v is None or (isinstance(v, float) and v != v):
        return []
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v]
    return [x.strip() for x in str(v).split(",") if x.strip()]


def drift(preset: dict, adset: dict, ad_enhancements_on: list[str] | None = None, url_tags: str | None = None) -> list[dict]:
    """What is live but not in the preset. `adset` is a row like raw.meta_adsets (or the connector's read-back)."""
    out = []
    ex = excluded(preset)
    if not preset["placements"]["advantage_plus_placements"]:
        mode = str(adset.get("placements_mode") or "")
        if mode.startswith("advantage_plus") or not _split(adset.get("publisher_platforms")):
            out.append({"setting": "placements", "live": "Advantage+ placements (all placements)",
                        "preset": "manual placements", "fix": "set the preset's placements"})
        for plat in _split(adset.get("publisher_platforms")):
            if (plat, "*") in ex:
                out.append({"setting": "placements", "live": plat, "preset": "excluded", "fix": f"remove {plat}"})
        for plat in ("facebook", "instagram"):
            for pos in _split(adset.get(f"{plat}_positions")):
                if (plat, pos) in ex:
                    out.append({"setting": "placements", "live": f"{plat}:{pos}", "preset": "excluded",
                                "fix": f"remove {plat} {pos}"})
    aa = adset.get("advantage_audience")
    if aa is not None and str(aa) not in ("", "nan") and int(float(aa)) != int(preset["audience"]["advantage_audience"]):
        out.append({"setting": "advantage_audience", "live": int(float(aa)),
                    "preset": int(preset["audience"]["advantage_audience"]), "fix": "set as the preset says"})
    allowed = set(preset["creative_enhancements"].get("turned_on") or [])
    for f in ad_enhancements_on or []:
        if f not in allowed:
            out.append({"setting": "creative_enhancement", "live": f"{f} on", "preset": "off", "fix": f"opt out of {f}"})
    if url_tags is not None:
        need = {"utm_source", "utm_medium", "utm_campaign", "utm_content", "ad_id"}
        have = {kv.split("=", 1)[0] for kv in str(url_tags).split("&") if "=" in kv}
        if need - have:
            out.append({"setting": "utms", "live": url_tags or "(none)", "preset": preset["utms"]["url_tags"],
                        "fix": f"add {sorted(need - have)}"})
    return out


def placement_review(con, preset: dict, breakeven_roas: float, until_month: str | None = None) -> list[dict]:
    """Placements to exclude or test, from the brand's own last N months (campaign x placement, Meta-attributed)."""
    pr = preset["placement_review"]
    months = int(pr["window_months"])
    end = until_month or con.execute("SELECT max(month) FROM raw.meta_campaign_monthly_by_placement").fetchone()[0]
    rows = con.execute(f"""
        WITH m AS (SELECT publisher_platform p, platform_position pos, try_cast(spend AS DOUBLE) s,
                          try_cast(purchase_value AS DOUBLE) v, try_cast(purchases AS DOUBLE) n
                   FROM raw.meta_campaign_monthly_by_placement
                   WHERE month > strftime(CAST(? || '-01' AS DATE) - INTERVAL {months} MONTH, '%Y-%m') AND month <= ?)
        SELECT p, pos, sum(s), sum(v), sum(n), sum(s) / (SELECT sum(s) FROM m) FROM m GROUP BY ALL ORDER BY 3 DESC
    """, [end, end]).fetchall()
    out = []
    for p, pos, s, v, n, share in rows:
        if not s or s < pr["min_spend"] or p == "unknown":
            continue
        roas = (v or 0) / s
        if roas >= pr["exclude_below_breakeven_share"] * breakeven_roas:
            continue
        big = share > pr["test_instead_above_spend_share"]
        out.append({"placement": f"{p}:{pos}", "spend": round(s), "purchases": round(n or 0), "roas": round(roas, 2),
                    "share_of_spend": round(share, 3), "already_excluded": (p, pos) in excluded(preset) or (p, "*") in excluded(preset),
                    "proposal": "test" if big else "exclude",
                    "why": (f"ROAS {roas:.2f} on {_cur.sym()}{s:,.0f} over {months} months, under half of break-even {breakeven_roas:.2f}. "
                            + ("It carries a large share of spend and Meta's placement numbers miss assisted sales, so "
                               "run a 2-week test (same ad set with and without it) before cutting."
                               if big else "Exclude it from new launches; it is a toggle in the launch defaults."))})
    return out
