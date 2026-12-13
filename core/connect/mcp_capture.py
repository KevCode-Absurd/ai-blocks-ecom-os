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
from typing import Any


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


def _extract_json_objects(raw_text: str) -> list[Any]:
    """Extract one or more JSON objects/arrays from raw text or markdown code fences."""
    txt = str(raw_text or "").strip()
    if not txt:
        return []
    out: list[Any] = []
    # First try fenced ```json ... ``` blocks if present
    import re
    fences = re.findall(r"```(?:json)?\s*([\s\S]*?)```", txt, flags=re.I)
    chunks = fences if fences else [txt]
    dec = json.JSONDecoder()
    for ch in chunks:
        s = ch.strip()
        pos = 0
        n = len(s)
        while pos < n:
            while pos < n and s[pos] not in "{[":
                pos += 1
            if pos >= n:
                break
            try:
                obj, end = dec.raw_decode(s, pos)
                out.append(obj)
                pos = end
            except ValueError:
                pos += 1
    return out


def _classify_entities(ents: list[dict]) -> str:
    """Infer whether a list of Meta insight entity rows is account_daily, campaign_daily, or ad_daily."""
    sample = next((e for e in ents if isinstance(e, dict)), {})
    keys = set(sample.keys())
    if "ad_id" in keys or ("adset_id" in keys and "id" in keys):
        return "ad_daily"
    if "campaign_id" in keys or "campaign_name" in keys or "objective" in keys or ("id" in keys and "name" in keys):
        return "campaign_daily"
    return "account_daily"


def build_paste_prompt(brand_root: Path, *, today=None, include_ad_daily: bool = False) -> dict:
    """Build the smallest possible Claude Meta MCP prompt covering ONLY missing days through today."""
    from datetime import date as _date
    from core.connect import connections, meta_mcp

    root = Path(brand_root).resolve()
    day = today or _date.today()
    conn = connections.load(root)
    acct = str((conn.get("meta") or {}).get("account_id") or "").strip()
    if not acct:
        raise ValueError("No meta.account_id set in connections.yaml")
    wplan = meta_mcp.window_plan(
        root,
        acct,
        day,
        yesterday=True,
        ad_rows="today" if include_ad_daily else "none",
        max_days=None,  # include full gap (e.g. Dec 10-13)
        include_structure=False,
        include_live_status=False,
    )
    items = wplan["items"]
    win = items[0]["window"] if items else [str(day), str(day)]
    calls_md = "\n".join(
        f"{idx}. Call `ads_get_ad_entities` with exact args: `{json.dumps(it['args'], ensure_ascii=False)}`"
        for idx, it in enumerate(items, start=1)
    )
    prompt = (
        f"Run ONLY these {len(items)} read-only Meta Ads MCP calls (no commentary, no summary, no extra tools):\n"
        f"{calls_md}\n\n"
        'Return ONLY one raw JSON object: {"account_daily": <exact tool 1 result>, "campaign_daily": <exact tool 2 result>}.'
    )
    return {
        "ok": True,
        "account_id": acct,
        "window": win,
        "calls": len(items),
        "items": [{"item": it["item"], "window": it["window"]} for it in items],
        "prompt": prompt,
    }


def ingest_pasted_meta(brand_root: Path, raw_text: str, *, today=None) -> dict:
    """Parse Meta Ads MCP JSON pasted from Claude, save past days to meta/incoming/, save today to live_today,
    fold into warehouse.duckdb, and clear console caches. Zero LLM calls."""
    from datetime import date as _date, timedelta
    from core.alwayson import autosync
    from core.connect import connections, meta_mcp, sync as S
    from core.console import live_today

    root = Path(brand_root).resolve()
    day = today or _date.today()
    y = day - timedelta(days=1)
    acct = str((connections.load(root).get("meta") or {}).get("account_id") or "").strip()
    acct_num = acct.removeprefix("act_")
    objs = _extract_json_objects(raw_text)
    if not objs:
        raise ValueError("No valid JSON found. Paste the raw JSON response returned by Claude's Meta Ads connector.")

    # Normalize into [(item_name, payload_dict)]
    buckets: list[tuple[str, dict]] = []

    def _collect(obj: Any, hint: str | None = None) -> None:
        if isinstance(obj, list):
            if obj and all(isinstance(x, dict) for x in obj):
                if any("date_start" in x or "amount_spent" in x or "spend" in x for x in obj):
                    buckets.append((hint or _classify_entities(obj), {"ad_entities": obj}))
                else:
                    for x in obj:
                        _collect(x, hint)
            return
        if not isinstance(obj, dict):
            return
        # Combined wrapper: {"account_daily": {...}, "campaign_daily": {...}}
        named = [k for k in ("account_daily", "campaign_daily", "ad_daily") if k in obj]
        if named:
            for k in named:
                _collect(obj[k], hint=k)
            return
        if "ad_entities" in obj:
            ents = obj["ad_entities"]
            if isinstance(ents, str):
                try:
                    ents = json.loads(ents)
                except ValueError:
                    ents = []
            if isinstance(ents, list):
                buckets.append((hint or _classify_entities(ents), {**obj, "ad_entities": ents}))
            return
        if "data" in obj and isinstance(obj["data"], list):
            _collect(obj["data"], hint=hint)

    for o in objs:
        _collect(o)

    if not buckets:
        raise ValueError("JSON parsed, but no Meta insight rows (`ad_entities`) were found.")

    today_ents: dict[str, list] = {}
    past_saved = 0
    all_past_dates: set[str] = set()
    got_items: set[str] = set()
    level_for = {"account_daily": "ad_account", "campaign_daily": "campaign", "ad_daily": "ad"}

    for idx, (item_name, payload) in enumerate(buckets, start=1):
        t_ents, rest, parsed = meta_mcp.split_today(json.dumps(payload, ensure_ascii=False), day)
        if parsed is None:
            continue
        got_items.add(item_name)
        today_ents.setdefault(item_name, []).extend(t_ents)
        if rest:
            dates = sorted({str(e.get("date_start") or "")[:10] for e in rest if e.get("date_start")})
            lo = dates[0] if dates else str(y)
            hi = dates[-1] if dates else str(y)
            all_past_dates.update(dates)
            args = {
                "ad_account_id": acct_num,
                "level": level_for.get(item_name, "ad_account"),
                "time_increment": "1",
                "time_range": json.dumps({"since": lo, "until": hi}),
            }
            out = root / "meta" / "incoming" / f"{item_name}_paste{idx}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(
                json.dumps(
                    {"plan_item": item_name, "input": args, "result_raw": json.dumps({**parsed, "ad_entities": rest}, ensure_ascii=False)},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            past_saved += 1

    today_saved = False
    if "account_daily" in got_items or "campaign_daily" in got_items:
        meta_tot = live_today.meta_totals(json.dumps({"ad_entities": today_ents.get("account_daily") or []}))
        camp_tot = live_today.campaign_totals(json.dumps({"ad_entities": today_ents.get("campaign_daily") or []}))
        if meta_tot or camp_tot:
            live_today.save(
                root,
                day,
                meta=live_today.reconcile_snapshot_meta(meta_tot, camp_tot),
                campaigns=camp_tot,
                meta_source="Pasted from Claude Meta MCP",
                cost_usd=0.0,
            )
            today_saved = True

    touched: dict = {}
    if past_saved:
        stats = meta_mcp.ingest(root, today=day) or {}
        touched = stats.pop("touched", {}) or {}
        if touched:
            try:
                S.fold_window(root, touched, store_landed=False, structure=False)
            except Exception:
                S.sync(root, today=day, no_fetch=True)

    autosync._clear_caches(root)
    settle = None
    try:
        settle = autosync.settle(root, day=y)
    except Exception:
        settle = None

    return {
        "ok": True,
        "items": sorted(got_items),
        "past_files_saved": past_saved,
        "past_days": sorted(all_past_dates),
        "today_saved": today_saved,
        "touched": sorted(k for k in touched if k != "_other"),
        "meta_latest": (settle or {}).get("meta_to"),
    }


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
