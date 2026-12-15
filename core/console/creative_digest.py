"""The creative-intel pipeline's findings in two compact forms: a dict for AI prompts (Creative Studio's analysis and
campaign ideas) and a markdown section for the Creative Visuals playbook.

    digest(root)     each library ad (creative_library/manifest.csv) with Gemini's labels (tags/, tags_v2/, script_beats/)
                     and its results, the regression's trait tests, funnel split and fatigue, the deep pass's readings and
                     the element cells. {} when the pipeline has not run for the brand yet.
    markdown(root)   the same as a playbook section, every number copied from those files.

Numbers are read, never computed by a model. Labels are Gemini's, made without seeing results.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from core.engine import currency as _cur

HOW_TO_READ = ("ROAS and purchases are Meta-attributed. Labels are Gemini's, made without seeing results. A trait with "
               "discovery_fdr10 false is a lead to test, not a finding; small samples give wide 90% ranges.")


def _rows(p: Path) -> list[dict]:
    if not p.exists() or not p.stat().st_size:
        return []
    with p.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _json(p: Path) -> dict:
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _f(v) -> float | None:
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _r(v, nd: int = 0):
    x = _f(v)
    return None if x is None else (round(x) if nd == 0 else round(x, nd))


def digest(root: Path, max_ads: int = 15) -> dict:
    root = Path(root)
    lib, ci = root / "creative_library", root / "outputs" / "creative-intel"
    out: dict = {}
    ads = []
    for r in _rows(lib / "manifest.csv")[:max_ads]:
        stems = [Path(f).stem for col in ("local_files", "poster_files") for f in (r.get(col) or "").split("|") if f]

        def lab(d: str) -> dict:
            for s in stems:
                v = _json(lib / d / f"{s}.json")
                if v:
                    return v
            return {}

        t1, t2, sb = lab("tags"), lab("tags_v2"), lab("script_beats")
        row = {"ad": r.get("ad_name"), "ad_id": r.get("ad_id"), "media": r.get("media_type"), "media_status": r.get("media_status"),
               "spend": _r(r.get("spend")), "purchases": _r(r.get("purchases")), "cpa": _r(r.get("cpa")), "roas": _r(r.get("roas"), 2),
               "hook_rate_3s": _r(r.get("hook_rate_3s"), 3), "hold_rate_3s": _r(r.get("hold_rate_3s"), 3),
               "link_ctr": _r(r.get("link_ctr"), 4), "length_s": _r(r.get("video_length_s")),
               "months": f"{r.get('first_spend_month')} to {r.get('last_spend_month')}"}
        row.update({k: t1.get(k) for k in ("hook_type", "hook_note", "angle", "talent", "production", "proof_type", "offer_type", "tone",
                                           "summary") if t1.get(k) not in (None, "")})
        row.update({f"v2_{k}": t2.get(k) for k in ("shot_type", "shoot_style", "setting", "text_overlay_type") if t2.get(k) not in (None, "")})
        if sb:
            row.update({"script_archetype": sb.get("archetype"), "hook_promise": sb.get("hook_promise"), "first_line": sb.get("first_line"),
                        "time_to_product_s": sb.get("time_to_product_s"), "time_to_cta_s": sb.get("time_to_cta_s"),
                        "beats": " > ".join(dict.fromkeys(b.get("beat") for b in sb.get("beats") or [] if isinstance(b, dict)))})
        ads.append(row)
    if ads:
        out["library_ads"] = ads
    reg = _json(ci / "creative_regression.json")
    if reg:
        keep = ("trait", "value", "ads", "spend", "roas", "roas_rest", "roas_ratio", "ci90_lo", "ci90_hi", "discovery_fdr10", "hook_rate")
        fd = reg.get("funnel_decomposition") or {}
        out["regression"] = {"ads": reg.get("ads"), "spend_covered": reg.get("spend_covered"), "status": reg.get("status"),
                             "funnel": fd.get("reading") or fd.get("status"), "funnel_shares": fd.get("share_of_cpa_variation"),
                             "traits_better": [{k: t.get(k) for k in keep} for t in (reg.get("top_traits_better") or [])[:6]],
                             "traits_worse": [{k: t.get(k) for k in keep} for t in (reg.get("top_traits_worse") or [])[:6]],
                             "fatigue": reg.get("fatigue"), "not_run": reg.get("skipped_parts") or {}}
    deep = _json(ci / "deep" / "deep_summary.json")
    if deep:
        out["deep"] = {k: deep.get(k) for k in ("hooks", "script_template", "length", "best_by_segment", "best_by_placement")
                       if deep.get(k) not in (None, {}, [])}
    cells = _json(ci / "element_winners.json")
    if cells:
        out["cells"] = {"status": cells.get("status", "OK"), "better": (cells.get("better") or [])[:5],
                        "worse": (cells.get("worse") or [])[:5],
                        "cta": (cells.get("cta_buttons") or {}).get("reading") if isinstance(cells.get("cta_buttons"), dict) else None}
    if out:
        out["how_to_read"] = HOW_TO_READ
    return out


def _inr(v) -> str:
    x = _f(v)
    return "—" if x is None else f"{_cur.sym()}{x:,.0f}"


def _pct(v) -> str:
    x = _f(v)
    return "—" if x is None else f"{100 * x:.0f}%"


def markdown(root: Path) -> str:
    """'What Gemini saw in the ads' for the Creative Visuals playbook; '' when the pipeline has not run."""
    d = digest(root)
    ads = d.get("library_ads") or []
    if not ads:
        return ""
    L = ["## What Gemini Saw in the Library Ads (creative-intel, refreshed nightly)",
         "",
         f"> {HOW_TO_READ} The library is every ad over the spend floor (tuning `creative.library_min_spend`).",
         "",
         "| Ad | Spend | Purchases | CPA | ROAS | Hook (3s) | Hold | Length | Gemini: hook / angle / style | Script | Product at | First line |",
         "|---|---:|---:|---:|---:|---:|---:|---:|---|---|---:|---|"]
    for a in ads:
        style = " / ".join(str(a.get(k)) for k in ("hook_type", "angle", "v2_shoot_style") if a.get(k))
        tp = a.get("time_to_product_s")
        L.append(f"| {a.get('ad')} | {_inr(a.get('spend'))} | {a.get('purchases') if a.get('purchases') is not None else '—'} | "
                 f"{_inr(a.get('cpa'))} | {a.get('roas') if a.get('roas') is not None else '—'}× | {_pct(a.get('hook_rate_3s'))} | "
                 f"{_pct(a.get('hold_rate_3s'))} | {str(a.get('length_s')) + 's' if a.get('length_s') else '—'} | {style or '—'} | "
                 f"{a.get('script_archetype') or '—'} | {(str(tp) + 's') if tp not in (None, -1) else '—'} | "
                 f"{str(a.get('first_line') or '').replace('|', '/')[:70] or '—'} |")
    reg = d.get("regression") or {}
    if reg:
        L += ["", "### Trait tests (ads over the floor; spend-weighted ROAS vs the rest, 90% range)", ""]
        rows = (reg.get("traits_better") or []) + (reg.get("traits_worse") or [])
        if rows:
            for t in rows:
                tag = "firm" if t.get("discovery_fdr10") else "lead to test"
                L.append(f"- {t.get('trait')} = {t.get('value')}: {t.get('ads')} ads, {_inr(t.get('spend'))}, ROAS {t.get('roas')}× vs "
                         f"{t.get('roas_rest')}× ({t.get('ci90_lo')}–{t.get('ci90_hi')}), {tag}")
        else:
            L.append("- No trait has enough ads on both sides yet.")
        if reg.get("funnel"):
            L.append(f"- Why CPA differs between ads: {reg['funnel']}")
        fat = reg.get("fatigue") or []
        if len(fat) > 1:
            L.append("- Fatigue (click rate and ROAS vs launch month): " + "; ".join(
                f"month {x.get('months_since_launch')}: CTR {x.get('ctr_index')}×, ROAS {x.get('roas_index')}× ({x.get('ads')} ads)" for x in fat))
        for k, why in (reg.get("not_run") or {}).items():
            L.append(f"- Not run yet, {k}: {why}")
    return "\n".join(L) + "\n"
