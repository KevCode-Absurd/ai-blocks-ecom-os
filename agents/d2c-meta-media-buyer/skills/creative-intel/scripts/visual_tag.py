"""Label the visual elements of every ad asset (taxonomy.json `v2_fields`): shot type (model shot, packshot, flat lay,
close-up, try-on, lifestyle...), shoot style (editorial, professional, UGC, creator, studio, AI), who is in it, the
setting, background, lighting, styling, where the product sits on the body, product scale, colour mood, text overlay.

    python agents/d2c-meta-media-buyer/skills/creative-intel/scripts/visual_tag.py clients/<brand> [--engine auto|gemini|claude]
           [--limit 20] [--force] [--workers 4] [--agree 20]

Engines (the model sees only the media, never spend or results, so labels cannot follow the winners):
  gemini  GEMINI_API_KEY from the environment, clients/<brand>/.env or the nearest .env above it; images inline, videos uploaded whole
  claude  Claude on the owner's plan through the Agent SDK (never an API key); images as they are, videos as six
          keyframes cut with ffmpeg
  auto    gemini when a key is there, else claude
Writes creative_library/tags_v2/<asset>.json (skipped when present unless --force) and tags_v2/usage.jsonl.
--agree N labels N assets with both engines into tags_v2_agree/ and writes the per-field agreement, so a field
the two engines disagree on (under 70%) is flagged as unreliable before anyone reads patterns from it.
core.memory.derived loads these labels into main.ad_elements as el_v2_* columns.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[5]))
import gemini_tag as G

TAX = json.loads((HERE.parents[1] / "taxonomy.json").read_text(encoding="utf-8"))
FIELDS = TAX["v2_fields"]
PLAN_LIMIT = re.compile(r"hit your .{0,20}limit|usage limit reached|limit .{0,10}resets", re.I)


class PlanLimit(RuntimeError):
    pass


def gemini_key(ws: Path) -> str | None:
    if os.environ.get("GEMINI_API_KEY"):
        return os.environ["GEMINI_API_KEY"].strip()
    for d in [ws, *ws.parents]:                       # the brand's .env first, then any .env above it
        env = d / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("GEMINI_API_KEY=") and line.split("=", 1)[1].strip():
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def schema() -> dict:
    props = {}
    for k, f in FIELDS.items():
        props[k] = {"type": "STRING", "enum": f["values"]} if f["type"] == "enum" else {"type": "BOOLEAN"}
    return {"type": "OBJECT", "properties": props, "required": list(FIELDS)}


def prompt(kind: str) -> str:
    lines = []
    for k, f in FIELDS.items():
        vals = f" one of: {', '.join(f['values'])}" if f["type"] == "enum" else " true or false"
        lines.append(f"- {k}:{vals}." + (f" {f['desc']}" if f.get("desc") else ""))
    media = ("These are six keyframes from one video ad, in order." if kind == "video" else "This is one image ad.")
    return (f"{media} Label what is visible, for a performance-marketing database. Do not guess how the ad performed. "
            f"{TAX.get('v2_note', '')}\nFields (use the listed values exactly):\n" + "\n".join(lines)
            + "\n\nReply with one JSON object holding exactly these fields and nothing else.")


def valid(tags: dict) -> dict:
    """Keep only listed values; anything else becomes null rather than a new category."""
    out = {}
    for k, f in FIELDS.items():
        v = tags.get(k)
        if f["type"] == "enum":
            v = str(v) if v is not None else None
            out[k] = v if v in f["values"] else None
        else:
            out[k] = v if isinstance(v, bool) else None
    return out


def keyframes(video: Path, n: int = 6) -> list[Path]:
    ff = shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError("videos need ffmpeg on PATH for keyframes")
    d = Path(tempfile.mkdtemp(prefix="vt_"))
    probe = shutil.which("ffprobe")
    dur = 15.0
    if probe:
        r = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                           capture_output=True, text=True)
        try:
            dur = float(r.stdout.strip())
        except ValueError:
            pass
    out = []
    for i in range(n):
        t = min(dur * (i + 0.5) / n, max(dur - 0.1, 0))
        f = d / f"f{i}.jpg"
        subprocess.run([ff, "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                        "-vf", "scale=640:-2,format=yuvj420p", str(f)], check=True)
        out.append(f)
    return out


# ---------------------------------------------------------------- engines
class GeminiEngine:
    name = "gemini"

    def __init__(self, key: str, model: str):
        self.g = G.Gemini(key, model)
        self.model = model

    def label(self, path: Path) -> dict:
        import base64
        import mimetypes
        path = G.as_supported(path)
        ext = path.suffix.lower()
        kind = "video" if ext in G.VIDEO_EXT else "image"
        mime = mimetypes.guess_type(path.name)[0] or ("video/mp4" if kind == "video" else "image/jpeg")
        up = None
        if kind == "video" or path.stat().st_size > 15_000_000:
            up = self.g.upload(path, mime)
            part = {"file_data": {"mime_type": mime, "file_uri": up["uri"]}}
        else:
            part = {"inline_data": {"mime_type": mime, "data": base64.b64encode(path.read_bytes()).decode()}}
        try:
            text = prompt(kind).replace("These are six keyframes from one video ad, in order.", "This is one video ad.")
            tags, usage = self.g.label(part, text, schema())
        finally:
            if up:
                self.g.delete(up["name"])
        return {**valid(tags), "_usage": usage or {}}     # tokens go to usage.jsonl, not the label file


class ClaudeEngine:
    name = "claude"

    def __init__(self, model: str = "claude-sonnet-5-5"):
        self.model = model

    async def _ask(self, files: list[Path], kind: str) -> str:
        from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query
        opts = ClaudeAgentOptions(model=self.model, allowed_tools=["Read"], tools=["Read"], setting_sources=[],
                                  permission_mode="dontAsk", cwd=str(files[0].parent), add_dirs=[str(f.parent) for f in files],
                                  system_prompt="You label ad creatives. Read the image files you are given, then output JSON only.")
        text = "Read these files first: " + ", ".join(str(f) for f in files) + "\n\n" + prompt(kind)
        texts, result = [], None
        async for m in query(prompt=text, options=opts):
            if isinstance(m, AssistantMessage):
                texts += [b.text for b in m.content if isinstance(b, TextBlock)]
            elif isinstance(m, ResultMessage):
                result = m.result
        return result or "\n".join(texts)

    def label(self, path: Path) -> dict:
        from core.runtime.subscription import subscription_env
        path = G.as_supported(path)
        kind = "video" if path.suffix.lower() in G.VIDEO_EXT else "image"
        files = keyframes(path) if kind == "video" else [path]
        removed = subscription_env()
        try:
            out = asyncio.run(self._ask(files, kind))
        finally:
            os.environ.update(removed)
            if kind == "video":
                shutil.rmtree(files[0].parent, ignore_errors=True)
        if PLAN_LIMIT.search(out or ""):
            raise PlanLimit(out[:200])
        m = re.search(r"\{.*\}", out or "", re.S)
        if not m:
            raise RuntimeError(f"no JSON in reply: {(out or '')[:120]}")
        return valid(json.loads(m.group(0)))


def engine(ws: Path, which: str, model: str | None):
    key = gemini_key(ws)
    if which == "gemini" or (which == "auto" and key):
        if not key:
            raise SystemExit(f"no GEMINI_API_KEY in the environment or {ws / '.env'}; add it there or use --engine claude")
        from core.engine.tuning import Tuning
        return GeminiEngine(key, model or Tuning(ws).get("creative.gemini_model"))
    return ClaudeEngine(model or "claude-sonnet-5-5")


def assets(ws: Path) -> list[Path]:
    a = ws / "creative_library/media/assets"
    return sorted(p for p in a.glob("*") if p.suffix.lower() in G.VIDEO_EXT | G.IMAGE_EXT
                  and not p.name.endswith(".avif.png")) if a.exists() else []


def run(ws_path: str, which: str = "auto", model: str | None = None, limit: int | None = None, force: bool = False,
        workers: int = 4, out_dir: str = "tags_v2", only: list[str] | None = None) -> dict:
    ws = Path(ws_path).resolve()
    files = assets(ws)
    if only:
        files = [p for p in files if p.stem in set(only)]
    if not files:
        return {"status": "NO_MEDIA"}
    eng = engine(ws, which, model)
    out = ws / "creative_library" / out_dir
    out.mkdir(parents=True, exist_ok=True)
    todo = [p for p in files if force or not (out / f"{p.stem}.json").exists()]
    skipped = len(files) - len(todo)
    if limit is not None:
        todo = todo[:limit]
    lock, done, failed, stop = threading.Lock(), [0], [], threading.Event()

    def work(p: Path):
        if stop.is_set():
            return
        t0 = time.time()
        try:
            tags = eng.label(p)
            usage = tags.pop("_usage", None) or {}
            tags.update({"_asset": p.stem, "_engine": eng.name, "_model": getattr(eng, "model", None)})
            (out / f"{p.stem}.json").write_text(json.dumps(tags, indent=1, ensure_ascii=False), encoding="utf-8")
            with lock:
                done[0] += 1
                with (out / "usage.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"asset": p.stem, "engine": eng.name, "model": getattr(eng, "model", None),
                                         "in": usage.get("promptTokenCount"), "out": usage.get("candidatesTokenCount"),
                                         "secs": round(time.time() - t0)}) + "\n")
        except PlanLimit:
            stop.set()
        except Exception as e:
            if PLAN_LIMIT.search(str(e)):             # the SDK reports the plan limit as an error result
                stop.set()
                return
            with lock:
                failed.append({"asset": p.name, "error": str(e)[:200]})

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, todo))
    status = "PLAN_LIMIT" if stop.is_set() else ("OK" if not failed else "PARTIAL")
    return {"status": status, "engine": eng.name, "tagged": done[0], "skipped_existing": skipped, "failed": failed,
            "left": len(todo) - done[0] - len(failed), "total_assets": len(files), "out": str(out)}


def agreement(ws_path: str, n: int, workers: int = 4) -> dict:
    """Label n assets (spread across images and videos) with both engines and compare field by field."""
    ws = Path(ws_path).resolve()
    files = assets(ws)
    vids = [p for p in files if p.suffix.lower() in G.VIDEO_EXT]
    imgs = [p for p in files if p not in vids]
    pick = (imgs[:: max(1, len(imgs) // max(1, n - n // 3))][: n - n // 3] + vids[:: max(1, len(vids) // max(1, n // 3))][: n // 3])
    names = [p.stem for p in pick]
    a = run(ws_path, "gemini", out_dir="tags_v2_agree/gemini", only=names, workers=workers)
    b = run(ws_path, "claude", out_dir="tags_v2_agree/claude", only=names, workers=workers)
    base = ws / "creative_library/tags_v2_agree"
    per = {k: [0, 0] for k in FIELDS}
    for s in names:
        try:
            x = json.loads((base / "gemini" / f"{s}.json").read_text(encoding="utf-8"))
            y = json.loads((base / "claude" / f"{s}.json").read_text(encoding="utf-8"))
        except OSError:
            continue
        for k in FIELDS:
            per[k][1] += 1
            per[k][0] += x.get(k) == y.get(k)
    res = {"assets": len(names), "runs": {"gemini": a, "claude": b},
           "agreement": {k: round(v[0] / v[1], 2) if v[1] else None for k, v in per.items()},
           "unreliable": [k for k, v in per.items() if v[1] and v[0] / v[1] < 0.7]}
    (base / "agreement.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    return res


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace")
    ap.add_argument("--engine", choices=["auto", "gemini", "claude"], default="auto")
    ap.add_argument("--model")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--agree", type=int, help="label N assets with both engines and report agreement per field")
    a = ap.parse_args()
    r = agreement(a.workspace, a.agree, a.workers) if a.agree else run(a.workspace, a.engine, a.model, a.limit, a.force, a.workers)
    print(json.dumps(r, indent=1, ensure_ascii=False))
    raise SystemExit(3 if r.get("status") == "PLAN_LIMIT" else 0)
