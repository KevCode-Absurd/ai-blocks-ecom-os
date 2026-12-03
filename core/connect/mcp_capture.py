"""Copy Meta connector results into meta/incoming/ exactly as the connector returned them (never retyped).

    python -m core.connect.mcp_capture <brand_folder> --item account_daily --from-file <saved tool output>
    python -m core.connect.mcp_capture <brand_folder> --item account_daily --from-transcript <session.jsonl> --match <text>

A large connector result is saved by the AI app to a file: copy that file. A small one lives only in the session
transcript (a .jsonl file): this finds the newest tool result in it that contains --match and copies that. Either way
the input arguments come from the sync plan (outputs/sync/meta_mcp_plan.json), so the file records the exact call.

    python -m core.connect.mcp_capture <brand_folder> --auto <folder of saved tool outputs> [--newer-than <unix time>]

--auto is for the backfill, where dozens of month results are saved to files: each file is matched to its plan item by
what it holds (placement columns or not, and the first and last day), then copied. A month too big for one page (the
connector does not take its own next-page cursor back) is fetched again in parts, e.g. two half months: each part is
saved on its own with the window it really asked for. A result that still has a next page is reported, not saved.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


# The top-level keys a Meta connector answer carries: entities, logs, media, creatives, and the catalogue tools'
# products, product sets, catalogues and feeds (core/connect/meta_catalog.py), which hold no ad_entities.
RESULT_KEYS = {"ad_entities", "result", "ad_images", "ad_videos", "ad_creatives", "help_articles", "products", "product_sets",
               "catalogs", "product_feeds", "catalog_id", "page_info"}


def _is_connector_result(t: str) -> bool:
    """Only a Meta connector's own JSON answer counts (not a shell output that happens to quote it)."""
    try:
        d = json.loads(t)
    except ValueError:
        return False
    return isinstance(d, dict) and bool(RESULT_KEYS & set(d))


def from_transcript(path: Path, match: str) -> str:
    found = None
    with open(path, encoding="utf-8") as f:
        for line in f:
            if match not in line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):   # a bare string or number line is not an event
                continue
            msg = rec.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            for part in content if isinstance(content, list) else []:
                if part.get("type") != "tool_result":
                    continue
                body = part.get("content")
                texts = [b.get("text", "") for b in body] if isinstance(body, list) else [body or ""]
                for t in texts:
                    if match in t and _is_connector_result(t):
                        found = t
    if found is None:
        raise SystemExit(f"no tool result containing {match!r} in {path}")
    return found


def capture(brand: Path, item: str, text: str, part: int = 1, extra_args: dict | None = None, suffix: str = "") -> Path:
    plan = json.loads((brand / "outputs" / "sync" / "meta_mcp_plan.json").read_text(encoding="utf-8"))
    same = [i for i in plan["items"] if i["item"] == item]
    if not same:
        raise SystemExit(f"{item} is not in the current sync plan")
    # Several calls of one item (ad batches) are told apart by their part number.
    spec = next((i for i in same if i.get("part") == part), same[0])
    json.loads(text)  # must be the connector's JSON, untouched
    out = brand / "meta" / "incoming" / f"{item}_p{part}{suffix}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    args = {**spec["args"], **(extra_args or {})}  # a follow-up call (e.g. a campaign batch) records its own filter
    out.write_text(json.dumps({"plan_item": item, "input": args, "result_raw": text}, ensure_ascii=False), encoding="utf-8")
    return out


def _match(plan: dict, text: str) -> tuple[dict | None, dict]:
    d = json.loads(text)
    rows = d.get("ad_entities")
    rows = json.loads(rows) if isinstance(rows, str) else (rows or [])
    info = {"rows": len(rows), "next_cursor": bool((d.get("pagination") or {}).get("next_cursor"))}
    if not rows:
        return None, info
    lo, hi = min(r["date_start"] for r in rows), max(r["date_start"] for r in rows)
    is_pl = "publisher_platform" in rows[0]
    level = "campaign" if is_pl else ("ad" if "adset_id" in rows[0] and "campaign_id" in rows[0] else None)
    info |= {"first": lo, "last": hi}
    for it in plan["items"]:
        if it["item"] not in ("ad_daily", "placement_daily") or it["args"].get("object_ids"):
            continue
        if (it["item"] == "placement_daily") != is_pl or it["args"]["level"] != level:
            continue
        s_, e_ = it["window"]
        if s_ <= lo and hi <= e_ and lo[:7] == s_[:7]:
            return it, info
    return None, info


def auto(brand: Path, folder: Path, newer_than: float = 0) -> list[dict]:
    plan = json.loads((brand / "outputs" / "sync" / "meta_mcp_plan.json").read_text(encoding="utf-8"))
    out = []
    for f in sorted(folder.glob("*ads_get_ad_entities*.txt"), key=lambda x: x.stat().st_mtime):
        if f.stat().st_mtime <= newer_than:
            continue
        text = f.read_text(encoding="utf-8")
        it, info = _match(plan, text)
        rec = {"file": f.name, **info}
        if it and not info["next_cursor"]:
            whole = (info["first"], info["last"]) == tuple(it["window"])
            extra = None if whole else {"time_range": json.dumps({"since": info["first"], "until": info["last"]})}
            rec["saved"] = capture(brand, it["item"], text, it["part"], extra,
                                   "" if whole else "_" + info["first"].replace("-", "")).name
        elif it:
            rec["skipped"] = "has a next page: fetch the window again in smaller parts"
        out.append(rec)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.connect.mcp_capture")
    ap.add_argument("brand_folder")
    ap.add_argument("--item")
    ap.add_argument("--newer-than", type=float, default=0)
    ap.add_argument("--part", type=int, default=1)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--auto", help="folder of saved tool outputs (backfill)")
    g.add_argument("--from-file")
    g.add_argument("--from-transcript")
    ap.add_argument("--extra-args", help="JSON of arguments this call added to the plan's, e.g. a campaign filter")
    ap.add_argument("--match", help="text that only the wanted tool result contains (with --from-transcript)")
    a = ap.parse_args(argv)
    if a.auto:
        for r in auto(Path(a.brand_folder), Path(a.auto), a.newer_than):
            print(json.dumps(r))
        return 0
    if not a.item:
        ap.error("--item is needed unless --auto")
    text = Path(a.from_file).read_text(encoding="utf-8") if a.from_file else from_transcript(Path(a.from_transcript), a.match)
    out = capture(Path(a.brand_folder), a.item, text, a.part, json.loads(a.extra_args) if a.extra_args else None)
    print(f"saved {out} ({len(text):,} characters, copied as returned)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
