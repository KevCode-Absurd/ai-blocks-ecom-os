"""Tag every downloaded ad asset (video or image) with the creative taxonomy, using Gemini.

    python agents/d2c-meta-media-buyer/skills/creative-intel/scripts/gemini_tag.py clients/brand-01 [--model gemini-flash-latest] [--limit 5] [--force] [--workers 6]

Reads   <ws>/creative_library/media/assets/*   (one file per video id or image hash)
Writes  <ws>/creative_library/tags/<asset>.json  (one per asset; skipped if present unless --force)
        <ws>/creative_library/tags/usage.jsonl    (tokens and seconds per call)

The model only LABELS what it sees, against the closed lists in ../taxonomy.json. It never sees
spend or results, so the labels cannot be biased by which ads won. All counting and regression
happens in creative_regression.py. The key is read from GEMINI_API_KEY or the nearest .env up the
tree, sent as a header, and never printed.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import httpx

HERE = Path(__file__).resolve()
TAXONOMY = json.loads((HERE.parents[1] / "taxonomy.json").read_text(encoding="utf-8"))
API = "https://generativelanguage.googleapis.com"
VIDEO_EXT = {".mp4", ".mov", ".webm", ".m4v"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}  # avif is converted to png with ffmpeg first


def api_key(start: Path) -> str:
    if os.environ.get("GEMINI_API_KEY"):
        return os.environ["GEMINI_API_KEY"].strip()
    for d in [start, *start.parents]:
        env = d / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("GEMINI_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    sys.exit("no GEMINI_API_KEY in the environment or any .env above the workspace")


def categories(ws: Path) -> list[str]:
    for rel in ("inputs/sales_by_category_monthly.csv", "inputs/category_margins.csv"):
        p = ws / rel
        if p.exists():
            df = pd.read_csv(p)
            col = next((c for c in ("category", "product_type") if c in df), None)
            if col:
                vals = sorted({str(v).strip().lower() for v in df[col].dropna() if str(v).strip() not in ("*", "")})
                if vals:
                    return vals + ["mixed", "none"]
    return ["mixed", "none", "other"]


def schema(cats: list[str]) -> dict:
    props, req = {}, []
    for name, f in TAXONOMY["fields"].items():
        t = f["type"]
        if t == "enum":
            props[name] = {"type": "STRING", "enum": f["values"]}
        elif t == "enum_dynamic":
            props[name] = {"type": "STRING", "enum": cats}
        elif t == "bool":
            props[name] = {"type": "BOOLEAN"}
        elif t in ("number",):
            props[name] = {"type": "NUMBER"}
        elif t == "int_1_5":
            props[name] = {"type": "INTEGER"}
        else:
            props[name] = {"type": "STRING"}
        req.append(name)
    return {"type": "OBJECT", "properties": props, "required": req}


def brand_context(ws: Path, limit: int = 2500) -> str:
    parts = []
    for rel in ("brand_brain/01_identity.md", "brand_brain/04_voice.md", "brand_brain/07_design.md"):
        p = ws / rel
        if p.exists():
            parts.append(p.read_text(encoding="utf-8")[: limit // 3])
    return "\n\n".join(parts) or "(no brand brain files yet: score brand_fit 3 unless clearly off-brand)"


def prompt(kind: str, brand: str) -> str:
    lines = [f"- {k}: {v.get('desc', '')}" for k, v in TAXONOMY["fields"].items() if v.get("desc")]
    return (
        f"You are labelling one {kind} ad creative for a performance-marketing database. Describe only what is "
        "visible or audible. Do not guess results. Use the closed lists exactly. For a static image, the 'first 3 "
        "seconds' means the whole image, motion_in_first_second=false, cuts_per_10s=0, length_bucket='static', "
        "transcript=''.\nField notes:\n" + "\n".join(lines) + "\n\nBrand context for brand_fit_score:\n" + brand
    )


class Gemini:
    def __init__(self, key: str, model: str):
        self.h = {"x-goog-api-key": key}
        self.model = model

    def upload(self, path: Path, mime: str) -> dict:
        size = path.stat().st_size
        r = httpx.post(f"{API}/upload/v1beta/files", headers={**self.h, "X-Goog-Upload-Protocol": "resumable",
                          "X-Goog-Upload-Command": "start", "X-Goog-Upload-Header-Content-Length": str(size),
                          "X-Goog-Upload-Header-Content-Type": mime, "Content-Type": "application/json"},
                          json={"file": {"display_name": path.name}}, timeout=60)
        r.raise_for_status()
        url = r.headers["x-goog-upload-url"]
        r = httpx.post(url, headers={**self.h, "X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize",
                          "Content-Length": str(size)}, content=path.read_bytes(), timeout=600)
        r.raise_for_status()
        f = r.json()["file"]
        for _ in range(60):
            if f.get("state") == "ACTIVE":
                return f
            if f.get("state") == "FAILED":
                raise RuntimeError(f"Gemini could not process {path.name}")
            time.sleep(3)
            f = httpx.get(f"{API}/v1beta/{f['name']}", headers=self.h, timeout=30).json()
        raise TimeoutError(f"{path.name} still processing")

    def delete(self, name: str) -> None:
        try:
            httpx.delete(f"{API}/v1beta/{name}", headers=self.h, timeout=30)
        except httpx.HTTPError:
            pass

    def label(self, media_part: dict, text: str, resp_schema: dict) -> tuple[dict, dict]:
        body = {"contents": [{"parts": [media_part, {"text": text}]}],
                "generationConfig": {"responseMimeType": "application/json", "responseSchema": resp_schema, "temperature": 0.2}}
        for attempt in range(4):
            r = httpx.post(f"{API}/v1beta/models/{self.model}:generateContent", headers=self.h, json=body, timeout=300)
            if r.status_code in (429, 500, 503):
                time.sleep(10 * (attempt + 1))
                continue
            r.raise_for_status()
            j = r.json()
            txt = j["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(txt), j.get("usageMetadata", {})
        r.raise_for_status()
        return {}, {}


def as_supported(path: Path) -> Path:
    """Gemini takes png/jpeg/webp/heic; convert anything else (avif) to png beside the cache."""
    if path.suffix.lower() != ".avif":
        return path
    dest = path.with_suffix(".avif.png")
    if not dest.exists():
        ff = shutil.which("ffmpeg")
        if not ff:
            raise RuntimeError("avif needs ffmpeg on PATH to convert")
        subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(path), str(dest)], check=True)
    return dest


def tag_one(g: Gemini, path: Path, resp_schema: dict, brand: str) -> tuple[dict, dict]:
    stem = path.stem
    path = as_supported(path)
    ext = path.suffix.lower()
    mime = mimetypes.guess_type(path.name)[0] or ("video/mp4" if ext in VIDEO_EXT else "image/jpeg")
    kind = "video" if ext in VIDEO_EXT else "image"
    uploaded = None
    if kind == "video" or path.stat().st_size > 15_000_000:
        uploaded = g.upload(path, mime)
        part = {"file_data": {"mime_type": mime, "file_uri": uploaded["uri"]}}
    else:
        part = {"inline_data": {"mime_type": mime, "data": base64.b64encode(path.read_bytes()).decode()}}
    try:
        tags, usage = g.label(part, prompt(kind, brand), resp_schema)
    finally:
        if uploaded:
            g.delete(uploaded["name"])
    tags["_asset"], tags["_kind"], tags["_bytes"] = stem, kind, path.stat().st_size
    return tags, usage


def run(ws_path: str, model: str, limit: int | None, force: bool, workers: int = 6) -> dict:
    ws = Path(ws_path).resolve()
    assets = ws / "creative_library/media/assets"
    out = ws / "creative_library/tags"
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in assets.glob("*") if p.suffix.lower() in VIDEO_EXT | IMAGE_EXT and not p.name.endswith(".avif.png")) if assets.exists() else []
    if not files:
        return {"status": "NO_MEDIA", "looked_in": str(assets)}
    g = Gemini(api_key(ws), model)
    resp_schema, brand = schema(categories(ws)), brand_context(ws)
    todo = [p for p in files if force or not (out / f"{p.stem}.json").exists()]
    skipped = len(files) - len(todo)
    if limit is not None:
        todo = todo[:limit]
    lock = threading.Lock()
    done, failed = 0, []

    def work(p: Path):
        nonlocal done
        t0 = time.time()
        try:
            tags, usage = tag_one(g, p, resp_schema, brand)
            tags["_model"] = model
            (out / f"{p.stem}.json").write_text(json.dumps(tags, indent=1, ensure_ascii=False), encoding="utf-8")
            with lock:
                done += 1
                with (out / "usage.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"asset": p.stem, "model": model, "in": usage.get("promptTokenCount"),
                                         "out": usage.get("candidatesTokenCount"), "secs": round(time.time() - t0)}) + "\n")
        except Exception as e:  # keep going; the failure list says what to retry
            with lock:
                failed.append({"asset": p.name, "error": str(e)[:200]})

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, todo))
    return {"status": "OK" if not failed else "PARTIAL", "tagged": done, "skipped_existing": skipped,
            "failed": failed, "total_assets": len(files), "out": str(out)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace")
    ap.add_argument("--model", default=None, help="default: tuning creative.gemini_model")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    if a.model is None:
        sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
        from core.engine.tuning import Tuning
        a.model = Tuning(a.workspace).get("creative.gemini_model")
    print(json.dumps(run(a.workspace, a.model, a.limit, a.force, a.workers), indent=2))
