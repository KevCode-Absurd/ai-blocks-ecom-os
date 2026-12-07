"""Read the offer printed ON each sale-window ad creative (image or video), with Gemini: % off, flat off, gift, minimum
order, dates.

    python .../offer_scan.py clients/<brand> --dry-run          count what is cached, readable now, and still needs media
    python .../offer_scan.py clients/<brand> --plan             write the connector calls that fetch missing media links
    python .../offer_scan.py clients/<brand> [--limit 20]       read (paid: one Gemini call per ad, cached)

Why: ad copy often says only "Shop the festive edit" while the image says "UP TO 20% OFF + free silver coin above
35,000". The sales calendar (core/connect/calendar_draft.py) uses these readings, with the ad copy and the brand's
existing creative labels, as evidence for each event's discount and gift. The profit engine does not need them: it
uses the discount on each real order.

Which ads: every ad in a campaign whose name matches a calendar event family (sale, festival, countdown words, the
market's festivals and the brand's own names).

Where the media comes from, first that works:
    1. a file already downloaded for the creative library (creative_library/manifest.csv local, poster and DPA files)
    2. a fresh link from a saved connector answer in creative_library/media_links/:
         images_*.json  (ads_get_ad_images: hash -> url)      videos_*.json  (ads_get_ad_videos: id -> download_hd_url)
    3. the still image link in meta/creatives.csv (expires within days)
Ads with none of these are listed in creative_library/media_links/offer_media_plan.json (--plan): batched, read-only
connector calls by image hash and video id. Save each answer as returned into media_links/ and run again.

Videos up to MAX_INLINE_MB are sent whole; Gemini reads on-screen text and the voice-over. Results are cached one file
per ad in creative_library/offers/<ad_id>.json, so each ad is paid for once. The model only reads what is printed or
said; it never guesses a number that is not there.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[5]))
sys.path.insert(0, str(HERE.parent))

from core.connect.calendar_draft import families_for, family

MAX_INLINE_MB = 19.0
BATCH = 25  # ids per connector call
SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "offer_present": {"type": "BOOLEAN"},
        "offer_type": {"type": "STRING", "enum": ["none", "percent_off", "flat_off", "free_gift", "emi", "free_shipping",
                                                  "sale_event_no_number", "code", "bundle"]},
        "percent_off_max": {"type": "INTEGER", "nullable": True},
        "percent_off_min": {"type": "INTEGER", "nullable": True},
        "flat_off_amount": {"type": "NUMBER", "nullable": True},
        "min_order_value": {"type": "NUMBER", "nullable": True},
        "gift": {"type": "STRING", "nullable": True},
        "dates_text": {"type": "STRING", "nullable": True},
        "offer_text": {"type": "STRING"},
    },
    "required": ["offer_present", "offer_type", "offer_text"],
}
PROMPT = ("Read only the text printed on this ad image. Report the offer it states, exactly as printed: the largest and "
          "smallest percent off (\"up to 20%\" -> max 20; \"flat 12%\" -> min and max 12), any flat amount off, any minimum "
          "order value, any free gift (what it is), and any dates. Put the offer words verbatim in offer_text. If no offer "
          "is printed, set offer_present=false, offer_type='none' and offer_text=''. Never infer a number that is not printed.")
VIDEO_PROMPT = PROMPT.replace("Read only the text printed on this ad image.",
                              "Read only the text shown on screen in this ad video and what the voice-over says.")


def candidates(ws: Path) -> pd.DataFrame:
    c = pd.read_csv(ws / "meta" / "creatives.csv", dtype=str)
    fams = families_for(ws)
    c["family"] = c.campaign_name.map(lambda n: family(n, fams))
    return c[c.family.notna()]


def _ids(v) -> list[str]:
    return [x.strip() for x in str(v or "").replace(",", "|").split("|") if x.strip() and x.strip().lower() != "nan"]


def fresh_links(ws: Path) -> dict[str, str]:
    """image hash or video id -> current link, from connector answers saved in creative_library/media_links/ (newest wins).
    Accepts the tool's answer as returned, or wrapped as {"result_raw": ...}."""
    out: dict[str, str] = {}
    for p in sorted((ws / "creative_library" / "media_links").glob("*.json")):
        if p.name == "offer_media_plan.json":
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        d = d.get("result_raw", d) if isinstance(d, dict) else d
        d = json.loads(d) if isinstance(d, str) else d
        for im in d.get("ad_images", []) or []:
            if im.get("url"):
                out[str(im["hash"])] = im["url"]
        for v in d.get("ad_videos", []) or []:
            if v.get("download_hd_url") or v.get("source"):
                out[str(v["id"])] = v.get("download_hd_url") or v.get("source")
    return out


def local_media(ws: Path) -> dict[str, list[Path]]:
    """ad_id -> files already downloaded for the creative library (videos first, then images)."""
    p = ws / "creative_library" / "manifest.csv"
    if not p.exists():
        return {}
    m = pd.read_csv(p, dtype=str)
    out = {}
    for r in m.itertuples():
        files = [ws / "creative_library" / f for col in ("local_files", "poster_files", "dpa_preview_files")
                 for f in _ids(getattr(r, col, ""))]
        files = [f for f in files if f.exists()]
        if files:
            out[str(r.ad_id)] = sorted(files, key=lambda f: 0 if f.suffix.lower() in (".mp4", ".mov", ".webm") else 1)
    return out


def media_for(row, local: dict[str, list[Path]], links: dict[str, str]) -> tuple[str, str] | None:
    """(kind, where): kind 'file' or 'url'. Videos win over stills: the offer is often only in the video."""
    if str(row.ad_id) in local:
        return "file", str(local[str(row.ad_id)][0])
    for vid in _ids(getattr(row, "video_ids", "")):
        if vid in links:
            return "url", links[vid]
    for h in _ids(getattr(row, "image_hash", "")):
        if h in links:
            return "url", links[h]
    u = getattr(row, "image_url", None)
    return ("url", u) if isinstance(u, str) and u.startswith("http") else None


def media_plan(ws: Path, todo: pd.DataFrame, local, links, account_id: str | None = None) -> dict:
    """Read-only connector calls that would fetch links for every ad that has no media yet."""
    need_img, need_vid, no_ids = set(), set(), 0
    for r in todo.itertuples():
        if media_for(r, local, links):
            continue
        vids, hashes = _ids(getattr(r, "video_ids", "")), _ids(getattr(r, "image_hash", ""))
        need_vid.update(vids)
        if not vids:
            need_img.update(hashes)
        no_ids += not (vids or hashes)
    calls = []
    for i, k in enumerate(range(0, len(need_vid), BATCH), 1):
        calls.append({"tool": "ads_get_ad_videos", "args": {"video_ids": sorted(need_vid)[k:k + BATCH]},
                      "save_as": f"videos_{date.today()}_{i:03d}.json"})
    for i, k in enumerate(range(0, len(need_img), BATCH), 1):
        args = {"hashes": sorted(need_img)[k:k + BATCH], **({"ad_account_id": account_id} if account_id else {})}
        calls.append({"tool": "ads_get_ad_images", "args": args, "save_as": f"images_{date.today()}_{i:03d}.json"})
    return {"made": str(date.today()), "read_only": True, "videos": len(need_vid), "images": len(need_img),
            "ads_with_no_media_ids": no_ids, "note": "dynamic and catalogue ads without hashes or video ids need their "
            "creative's asset feed or a preview; they are counted, not planned", "calls": calls,
            "save_to": "creative_library/media_links/ (each answer as returned, file name from save_as)"}


def _part(kind: str, where: str) -> tuple[dict, str]:
    if kind == "file":
        data = Path(where).read_bytes()
        mime = mimetypes.guess_type(where)[0] or "application/octet-stream"
    else:
        import httpx
        r = httpx.get(where, timeout=120, follow_redirects=True)
        r.raise_for_status()
        data, mime = r.content, r.headers.get("content-type", "image/jpeg").split(";")[0]
    if len(data) > MAX_INLINE_MB * 1e6:
        raise ValueError(f"media is {len(data) / 1e6:.0f} MB, above the {MAX_INLINE_MB} MB inline limit")
    return {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}}, mime


def scan_one(g, row, out_dir: Path, local, links) -> dict:
    src = media_for(row, local, links)
    if not src:
        return {"ad_id": row.ad_id, "skipped": "no media yet (see --plan)"}
    try:
        part, mime = _part(*src)
        video = mime.startswith("video/")
        res, usage = g.label(part, VIDEO_PROMPT if video else PROMPT, SCHEMA)
        rec = {"ad_id": row.ad_id, "campaign_name": row.campaign_name, "family": row.family,
               "source": "video" if video else "image", "media_from": src[0], **res,
               "_model": g.model, "_tokens_in": usage.get("promptTokenCount"), "_tokens_out": usage.get("candidatesTokenCount")}
    except Exception as e:
        return {"ad_id": row.ad_id, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    (out_dir / f"{row.ad_id}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def status(ws_path: str) -> tuple[pd.DataFrame, dict, dict, dict]:
    ws = Path(ws_path).resolve()
    out_dir = ws / "creative_library" / "offers"
    out_dir.mkdir(parents=True, exist_ok=True)
    allc = candidates(ws)
    done = {p.stem for p in out_dir.glob("*.json")}
    todo = allc[~allc.ad_id.isin(done)]
    local, links = local_media(ws), fresh_links(ws)
    ready = todo[[bool(media_for(r, local, links)) for r in todo.itertuples()]]
    counts = {"sale_window_ads": len(allc), "cached": len(done & set(allc.ad_id)), "to_read": len(todo),
              "readable_now": len(ready), "need_media": len(todo) - len(ready),
              "readable_now_by_format": ready.format.value_counts().to_dict() if "format" in ready else {}}
    return todo, local, links, counts


def run(ws_path: str, limit: int | None = None, workers: int = 6, model: str | None = None) -> dict:
    from gemini_tag import Gemini, api_key  # paid client, only loaded for a real run
    from core.engine.tuning import Tuning
    ws = Path(ws_path).resolve()
    todo, local, links, counts = status(ws_path)
    if limit:
        todo = todo.head(limit)
    g = Gemini(api_key(ws), model or Tuning(ws).get("creative.gemini_model") or "gemini-flash-latest")
    out_dir = ws / "creative_library" / "offers"
    with ThreadPoolExecutor(workers) as ex:
        recs = list(ex.map(lambda r: scan_one(g, r, out_dir, local, links), todo.itertuples()))
    return {**counts, "scanned": sum(1 for r in recs if "offer_present" in r),
            "with_offer": sum(1 for r in recs if r.get("offer_present")),
            "videos_read": sum(1 for r in recs if r.get("source") == "video"),
            "skipped_no_media": sum(1 for r in recs if "skipped" in r), "errors": [r for r in recs if "error" in r][:5]}


def _account(ws: Path) -> str | None:
    cy = ws / "connections.yaml"
    if not cy.exists():
        return None
    import yaml
    return str(((yaml.safe_load(cy.read_text(encoding="utf-8")) or {}).get("meta") or {}).get("account_id") or "") or None


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--model")
    ap.add_argument("--plan", action="store_true", help="write the connector calls for missing media and stop")
    ap.add_argument("--dry-run", action="store_true", help="count only; no paid calls")
    ap.add_argument("--account", help="ad account id for image calls (default: connections.yaml)")
    a = ap.parse_args()
    if not (a.plan or a.dry_run):
        print(json.dumps(run(a.workspace, a.limit, a.workers, a.model), indent=2, default=str))
        raise SystemExit(0)
    todo, local, links, counts = status(a.workspace)
    out = counts
    if a.plan:
        ws = Path(a.workspace).resolve()
        plan = media_plan(ws, todo, local, links, a.account or _account(ws))
        p = ws / "creative_library" / "media_links" / "offer_media_plan.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(plan, indent=1), encoding="utf-8")
        out = {**counts, "plan": str(p), **{k: plan[k] for k in ("videos", "images", "ads_with_no_media_ids")},
               "plan_calls": len(plan["calls"])}
    print(json.dumps(out, indent=2, default=str))
