"""Break every video ad into its script: beats with timestamps, archetype, hook promise and timing.

    python gemini_script.py <workspace> [--model gemini-flash-latest] [--workers 6] [--force]

Reads creative_library/media/assets/*.mp4, sends each distinct video (by sha256) to Gemini once, and writes
creative_library/script_beats/<stem>.json for every file (duplicates get a copy). The model sees only the video,
never its results, so the labels cannot lean toward winners. Uses the same key handling as gemini_tag.py
(GEMINI_API_KEY or the nearest .env; never printed).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gemini_tag import VIDEO_EXT, Gemini, api_key  # noqa: E402

BEATS = ["hook", "problem_or_desire", "product_reveal", "product_detail", "try_on_or_styling", "social_proof",
         "credibility", "offer", "price", "urgency", "gift_moment", "story", "cta", "brand_signoff", "other"]
ARCHETYPES = ["product_showcase_montage", "sale_announcement", "brand_or_founder_story", "customer_testimonial",
              "creator_try_on", "gifting_story", "unboxing", "craft_behind_the_scenes", "educational_explainer",
              "collection_lookbook", "problem_solution", "other"]
PROMISES = ["curiosity", "discount_or_value", "beauty_aspiration", "gift_solution", "trust_or_quality",
            "new_launch_novelty", "identity_or_occasion", "none"]
ENDINGS = ["shop_cta", "offer_reminder", "brand_logo", "product_hero", "none"]

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "beats": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "start_s": {"type": "NUMBER"}, "end_s": {"type": "NUMBER"},
            "beat": {"type": "STRING", "enum": BEATS},
            "what": {"type": "STRING"}, "spoken": {"type": "STRING"}, "on_screen": {"type": "STRING"}},
            "required": ["start_s", "end_s", "beat", "what", "spoken", "on_screen"]}},
        "archetype": {"type": "STRING", "enum": ARCHETYPES},
        "hook_promise": {"type": "STRING", "enum": PROMISES},
        "first_line": {"type": "STRING"},
        "time_to_product_s": {"type": "NUMBER"},
        "time_to_offer_s": {"type": "NUMBER"},
        "time_to_cta_s": {"type": "NUMBER"},
        "time_to_brand_s": {"type": "NUMBER"},
        "n_products_featured": {"type": "INTEGER"},
        "spoken_words": {"type": "INTEGER"},
        "pacing": {"type": "STRING", "enum": ["slow", "medium", "fast"]},
        "ending": {"type": "STRING", "enum": ENDINGS},
        "duration_s": {"type": "NUMBER"},
    },
    "required": ["beats", "archetype", "hook_promise", "first_line", "time_to_product_s", "time_to_offer_s",
                 "time_to_cta_s", "time_to_brand_s", "n_products_featured", "spoken_words", "pacing", "ending",
                 "duration_s"],
}

PROMPT = (
    "You are mapping the script of one product video ad for a performance-marketing database. Watch and listen "
    "to the whole video. Split it into consecutive beats that cover it from 0 to the end, each with start and end "
    "seconds, one beat label from the closed list, a short note of what happens, the words spoken (empty if none) "
    "and the text on screen (empty if none). Beat meanings: hook = the opening that tries to stop the scroll; "
    "problem_or_desire = names a need, wish or pain; product_reveal = first clear view of the product; product_detail = "
    "close-ups, materials, features, sizes, how it works; try_on_or_styling = worn, used or installed by a person; "
    "social_proof = reviews, customer counts, testimonials; credibility = certification, tests, heritage, store, years, "
    "guarantees; offer = discount or "
    "deal; price = a price or EMI; urgency = deadline or limited stock; gift_moment = giving or receiving; story = "
    "narrative not covered above; cta = asks to shop, click, visit or DM; brand_signoff = logo or brand name end card. "
    "time_to_*_s = seconds until that first happens, or -1 if it never does. first_line = the first words a viewer "
    "hears or reads. Describe only what is in the video; do not guess results."
)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(ws_path: str, model: str, workers: int, force: bool) -> dict:
    ws = Path(ws_path).resolve()
    assets = ws / "creative_library/media/assets"
    out = ws / "creative_library/script_beats"
    out.mkdir(parents=True, exist_ok=True)
    vids = sorted(p for p in assets.glob("*") if p.suffix.lower() in VIDEO_EXT) if assets.exists() else []
    if not vids:
        return {"status": "NO_VIDEO", "looked_in": str(assets)}
    groups: dict[str, list[Path]] = {}
    for p in vids:
        groups.setdefault(sha(p), []).append(p)
    todo = [ps for ps in groups.values() if force or not all((out / f"{p.stem}.json").exists() for p in ps)]
    g = Gemini(api_key(ws), model)
    lock, done, failed = threading.Lock(), [0], []

    def work(ps: list[Path]):
        src = max(ps, key=lambda p: p.stat().st_size)
        t0 = time.time()
        up = None
        try:
            up = g.upload(src, "video/mp4")
            part = {"file_data": {"mime_type": "video/mp4", "file_uri": up["uri"]}}
            res, usage = g.label(part, PROMPT, SCHEMA)
            res["_model"], res["_source"], res["_duplicates"] = model, src.stem, [p.stem for p in ps]
            for p in ps:
                (out / f"{p.stem}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
            with lock:
                done[0] += 1
                with (out / "usage.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"asset": src.stem, "model": model, "in": usage.get("promptTokenCount"),
                                         "out": usage.get("candidatesTokenCount"), "secs": round(time.time() - t0)}) + "\n")
        except Exception as e:  # keep going; the failure list says what to retry
            with lock:
                failed.append({"asset": src.name, "error": str(e)[:200]})
        finally:
            if up:
                g.delete(up["name"])

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, todo))
    return {"status": "OK" if not failed else "PARTIAL", "distinct_videos": len(groups), "files": len(vids),
            "labelled_now": done[0], "skipped_existing": len(groups) - len(todo), "failed": failed, "out": str(out)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace")
    ap.add_argument("--model", default=None, help="default: tuning creative.gemini_model")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if a.model is None:
        sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
        from core.engine.tuning import Tuning
        a.model = Tuning(a.workspace).get("creative.gemini_model")
    print(json.dumps(run(a.workspace, a.model, a.workers, a.force), indent=2))
