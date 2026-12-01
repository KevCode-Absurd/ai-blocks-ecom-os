"""Speak-to-Launch Studio backend: Google Drive import, Gemini creative vision scan, aspect-ratio placement routing,
copy bank + winning-ad copy generator, campaign auto-planning, live Meta publishing (via Claude subscription + Meta MCP),
and autonomy guardrails.

    POST /api/desk/launch/drive_import   {url} -> downloads creatives (folder/file) or text (Google Doc) into local uploads
    POST /api/desk/launch/scan           {uploads: [...]} -> Gemini vision/media scan + aspect ratio + placement routing
    POST /api/desk/launch/ideate         {prompt, scans, copy_bank, ad_count?} -> copy variants + full campaign auto-plan
    POST /api/desk/launch/publish        {campaign_id, adset_ids?, ad_ids?, ticket_id?} -> activates draft/paused launch live
    GET  /api/desk/launch/autonomy       current launch autonomy level & spend guardrails
    POST /api/desk/launch/autonomy       {level, max_daily_budget, require_enhancements_off, require_placement_guard}
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import shutil
import struct
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path

from core.console import api, controls, launch
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post

IMG_EXTS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".gif", ".bmp", ".avif", ".heic", ".heif", ".tif", ".tiff"}
VID_EXTS = {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".mpeg", ".mpg", ".3gp", ".3g2", ".wmv", ".flv", ".ogv", ".ts"}
MEDIA_EXTS = IMG_EXTS | VID_EXTS
GEMINI_INLINE_MIMES = {
    "image/jpeg", "image/png", "image/webp", "image/gif", "image/heic", "image/heif",
    "video/mp4", "video/quicktime", "video/webm", "video/mpeg", "video/3gpp",
    "video/x-flv", "video/x-ms-wmv", "video/avi", "video/x-msvideo",
}

REELS_STORIES_POS = ["instagram:reels", "instagram:story", "facebook:facebook_reels", "facebook:story"]
FEED_POS = ["instagram:stream", "facebook:feed", "instagram:explore", "instagram:explore_home",
            "instagram:profile_feed", "facebook:profile_feed", "facebook:marketplace", "facebook:video_feeds"]

GEMINI_MODELS = ("gemini-flash-latest", "gemini-3-flash-preview", "gemini-3.1-flash-lite", "gemini-flash-lite-latest")
GEMINI_ANALYSIS_MODELS = ("gemini-4-hydrogen", "gemini-4-neon", "gemini-flash-latest", "gemini-3-flash-preview")
AUTONOMY_LEVELS = ("draft_only", "human_review", "autonomous_guardrailed")

DRIVE_FOLDER_RE = re.compile(r"drive\.google\.com/drive/(?:u/\d+/)?folders/([A-Za-z0-9_-]{10,})")
DRIVE_FILE_RE = re.compile(r"drive\.google\.com/file/d/([A-Za-z0-9_-]{10,})")
DRIVE_OPEN_RE = re.compile(r"drive\.google\.com/(?:open|uc)\?[^#]*\bid=([A-Za-z0-9_-]{10,})")
GDOC_RE = re.compile(r"docs\.google\.com/document/d/([A-Za-z0-9_-]{10,})")


# ------------------------------------------------------------------ Gemini key & lightweight REST helper

def _gemini_key(root: Path) -> str | None:
    try:
        from core.connect import connections  # noqa: PLC0415
        k = connections.env(root).get("GEMINI_API_KEY")
        if k:
            return k
    except Exception:  # noqa: BLE001
        pass
    try:
        from core.knowledge.embed import api_key  # noqa: PLC0415
        k = api_key(root)
        if k:
            return k
    except Exception:  # noqa: BLE001
        pass
    return os.environ.get("GEMINI_API_KEY") or None


def _gemini_json(
    key: str,
    parts: list[dict],
    *,
    timeout: int = 45,
    max_tokens: int = 2400,
    models: tuple[str, ...] | list[str] | None = None,
    return_meta: bool = False,
    thinking_budget: int | None = 512,
) -> dict | None:
    """Call Gemini REST API directly (zero SDK needed — works inside PyInstaller .exe). Returns parsed JSON dict."""
    if not key:
        return None
    for model in (models or GEMINI_MODELS):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(key)}"
        ml = str(model or "").lower()
        use_tb = thinking_budget is not None and any(k in ml for k in ("gemini-4", "gemini-3", "2.5"))
        attempts = [True, False] if use_tb else [False]
        for with_tb in attempts:
            gc = {"temperature": 0.25, "responseMimeType": "application/json", "maxOutputTokens": max_tokens}
            if with_tb:
                gc["thinkingConfig"] = {"thinkingBudget": int(thinking_budget)}
            payload = json.dumps({"contents": [{"parts": parts}], "generationConfig": gc}).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    raw = json.loads(r.read().decode("utf-8", "replace"))
                cands = raw.get("candidates") or []
                if not cands:
                    break
                cparts = (cands[0].get("content") or {}).get("parts") or []
                non_thought = [p.get("text", "") for p in cparts if not p.get("thought")]
                txt = "".join(non_thought or [p.get("text", "") for p in cparts]).strip()
                txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt).strip()
                parsed = json.loads(txt)
                if return_meta:
                    return {"data": parsed, "model": model, "usage": raw.get("usageMetadata") or {}}
                return parsed
            except urllib.error.HTTPError as e:
                if with_tb and e.code == 400:
                    continue
                break
            except Exception:  # noqa: BLE001
                break
    return None


def _gemini_text(
    key: str,
    parts: list[dict],
    *,
    timeout: int = 35,
    max_tokens: int = 600,
    models: tuple[str, ...] | list[str] | None = None,
) -> str | None:
    """Call Gemini REST API for plain-text output (e.g. voice brief transcription)."""
    if not key:
        return None
    payload = json.dumps({
        "contents": [{"parts": parts}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": max_tokens},
    }).encode("utf-8")
    for model in (models or GEMINI_MODELS):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(key)}"
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = json.loads(r.read().decode("utf-8", "replace"))
            cands = raw.get("candidates") or []
            if not cands:
                continue
            cparts = (cands[0].get("content") or {}).get("parts") or []
            non_thought = [p.get("text", "") for p in cparts if not p.get("thought")]
            txt = "".join(non_thought or [p.get("text", "") for p in cparts]).strip()
            if txt:
                return txt
        except Exception:  # noqa: BLE001
            continue
    return None


def transcribe_audio(root: Path, body: dict) -> dict:
    """Transcribe a spoken media-buyer brief (base64 webm/ogg/mp4/wav) via Gemini Flash multimodal audio."""
    root = Path(root)
    b64 = str((body or {}).get("audio_base64") or "").strip()
    if "," in b64 and b64.startswith("data:"):
        b64 = b64.split(",", 1)[1]
    if not b64 or len(b64) < 64:
        raise ValueError("No audio was captured. Check your microphone and try speaking again.")
    if len(b64) > 14 * 1024 * 1024:
        raise ValueError("Voice note is too long (keep under ~90 seconds).")
    mime = str((body or {}).get("mime_type") or "audio/webm").split(";")[0].strip().lower()
    if mime not in ("audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav", "audio/x-wav", "audio/aac"):
        mime = "audio/webm"
    key = _gemini_key(root)
    if not key:
        raise ValueError("GEMINI_API_KEY is required for voice transcription. Add it in .env or type your note directly.")
    prompt = (
        "Transcribe this media buyer's voice brief verbatim into clean, concise English. "
        "Preserve performance-marketing terms accurately: BFCM, Black Friday, Cyber Monday, ROAS, POAS, "
        "Gross Profit per Order, ABO, CBO, TOF, MOF, BOF, Reels, Stories, Feeds, Broad, Lookalike, Retargeting, "
        "Advantage+, age ranges (e.g. 18-24, 25-54), and budgets in INR/rupees. "
        "Return ONLY the clean transcript text with no preamble or quotes."
    )
    txt = _gemini_text(key, [{"text": prompt}, {"inline_data": {"mime_type": mime, "data": b64}}], timeout=40)
    if not txt:
        raise ValueError("Could not transcribe audio right now. Please try speaking again or type your note.")
    return {"ok": True, "text": txt.strip()}


# ------------------------------------------------------------------ pure-Python dimension & aspect ratio inspector

def _image_dims(data: bytes) -> tuple[int | None, int | None]:
    """Read (width, height) from PNG, JPEG, GIF, or WEBP headers without external libraries."""
    if len(data) < 24:
        return None, None
    # PNG
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    # GIF
    if data[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", data[6:10])
        return int(w), int(h)
    # WEBP
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8X" and len(data) >= 30:
            w = 1 + int.from_bytes(data[24:27], "little")
            h = 1 + int.from_bytes(data[27:30], "little")
            return w, h
        if chunk == b"VP8 " and len(data) >= 30:
            w, h = struct.unpack("<HH", data[26:30])
            return w & 0x3FFF, h & 0x3FFF
        if chunk == b"VP8L" and len(data) >= 25:
            b0, b1, b2, b3 = data[21:25]
            w = 1 + (((b1 & 0x3F) << 8) | b0)
            h = 1 + (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
            return w, h
    # JPEG
    if data[:2] == b"\xff\xd8":
        i = 2
        n = len(data)
        while i + 9 < n:
            if data[i] != 0xFF:
                i += 1
                continue
            while i < n and data[i] == 0xFF:
                i += 1
            if i >= n:
                break
            marker = data[i]
            i += 1
            if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                continue
            if i + 2 > n:
                break
            seg_len = struct.unpack(">H", data[i:i + 2])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 7 <= n:
                    h, w = struct.unpack(">HH", data[i + 3:i + 7])
                    return int(w), int(h)
                break
            i += max(2, seg_len)
    return None, None


def _mp4_dims(data: bytes) -> tuple[int | None, int | None]:
    """Scan MP4/MOV tkhd box for video track display width & height (16.16 fixed-point)."""
    idx = 0
    best = (None, None)
    while True:
        pos = data.find(b"tkhd", idx)
        if pos == -1 or pos < 4:
            break
        idx = pos + 4
        if pos + 88 > len(data):
            continue
        ver = data[pos + 4]
        off = pos + (92 if ver == 1 else 80)
        if off + 8 <= len(data):
            w_raw, h_raw = struct.unpack(">II", data[off:off + 8])
            w, h = w_raw >> 16, h_raw >> 16
            if 100 <= w <= 8192 and 100 <= h <= 8192:
                best = (int(w), int(h))
                break
    return best


def inspect_media(path: Path) -> dict:
    """Return local metadata: kind, size, width, height, aspect ('9:16'|'4:5'|'1:1'|'16:9'), placement_family."""
    ext = path.suffix.lower()
    kind = "video" if ext in VID_EXTS else "image"
    size = path.stat().st_size if path.exists() else 0
    w = h = None
    try:
        head = path.read_bytes()[:262144] if kind == "video" else path.read_bytes()
        w, h = _mp4_dims(head) if kind == "video" else _image_dims(head)
        if kind == "video" and w is None and size <= 25 * 1024 * 1024:
            w, h = _mp4_dims(path.read_bytes())
    except OSError:
        pass

    aspect = "9:16" if kind == "video" else "1:1"
    if w and h and h > 0:
        r = w / h
        if r <= 0.68:
            aspect = "9:16"
        elif r <= 0.88:
            aspect = "4:5"
        elif r <= 1.18:
            aspect = "1:1"
        else:
            aspect = "16:9"

    if aspect == "9:16":
        fam = "reels_stories"
        positions = list(REELS_STORIES_POS)
        format_note = "9:16 vertical — routed to Instagram & Facebook Reels + Stories. Add a 4:5 or 1:1 version to unlock Feed placements cleanly."
    elif aspect in ("4:5", "1:1"):
        fam = "feeds"
        positions = list(FEED_POS)
        format_note = f"{aspect} {'portrait' if aspect == '4:5' else 'square'} — routed to Instagram & Facebook Feeds + Explore. Add a 9:16 cut for full-screen Reels & Stories."
    else:
        fam = "feeds_landscape"
        positions = ["facebook:feed", "instagram:stream", "facebook:video_feeds", "facebook:marketplace"]
        format_note = "16:9 landscape — routed to Feeds & Video feeds. Consider 4:5 or 9:16 mobile cuts for higher thumb-stop."

    return {
        "upload": path.name,
        "kind": kind,
        "size": size,
        "width": w,
        "height": h,
        "aspect": aspect,
        "placement_family": fam,
        "recommended_positions": positions,
        "format_note": format_note,
        "url": f"/api/desk/launch/upload?name={urllib.parse.quote(path.name)}",
    }


# ------------------------------------------------------------------ Google Drive link importer

def parse_drive_url(url: str) -> tuple[str | None, str | None]:
    """Return (kind, id) where kind is 'folder' | 'file' | 'doc'."""
    u = str(url or "").strip()
    if m := GDOC_RE.search(u):
        return "doc", m.group(1)
    if m := DRIVE_FOLDER_RE.search(u):
        return "folder", m.group(1)
    if m := DRIVE_FILE_RE.search(u):
        return "file", m.group(1)
    if m := DRIVE_OPEN_RE.search(u):
        return "file", m.group(1)
    return None, None


def _safe_upload_name(orig: str, ext_hint: str = "") -> str:
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(orig).stem).strip("_")[:42] or "creative"
    ext = Path(orig).suffix.lower() or ext_hint.lower()
    if ext == ".jpeg":
        ext = ".jpg"
    if ext not in MEDIA_EXTS:
        ext = ".jpg"
    return f"drv_{datetime.now().strftime('%m%d%H%M')}_{secrets.token_hex(2)}_{stem}{ext}"


def _run_gdrive(args: list[str], timeout: int = 90) -> tuple[bool, str]:
    bin_ = shutil.which("gdrive")
    if not bin_:
        return False, "gdrive CLI not installed"
    try:
        p = subprocess.run([bin_, *args], capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        return (p.returncode == 0), (p.stdout if p.returncode == 0 else (p.stderr or p.stdout))
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def _download_public_file(file_id: str, dst_dir: Path, name_hint: str = "") -> Path | None:
    url = f"https://drive.google.com/uc?export=download&id={urllib.parse.quote(file_id)}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype:
                html = r.read().decode("utf-8", "replace")
                m = re.search(r'confirm=([0-9A-Za-z_-]+)', html)
                if not m:
                    return None
                url2 = f"https://drive.google.com/uc?export=download&confirm={m.group(1)}&id={urllib.parse.quote(file_id)}"
                with urllib.request.urlopen(urllib.request.Request(url2, headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r2:
                    ctype = (r2.headers.get("Content-Type") or "").lower()
                    if "text/html" in ctype:
                        return None
                    raw = r2.read()
                    cd = r2.headers.get("Content-Disposition") or ""
            else:
                raw = r.read()
                cd = r.headers.get("Content-Disposition") or ""
        if not raw or len(raw) > 120 * 1024 * 1024:
            return None
        fn = name_hint
        if m := re.search(r'filename="?([^";]+)"?', cd):
            fn = m.group(1)
        ext = Path(fn).suffix.lower() or (mimetypes.guess_extension(ctype.split(";")[0].strip()) or "")
        if ext == ".jpe":
            ext = ".jpg"
        if ext not in MEDIA_EXTS:
            return None
        out = dst_dir / _safe_upload_name(fn or f"drive_{file_id[:8]}", ext)
        out.write_bytes(raw)
        return out
    except Exception:  # noqa: BLE001
        return None


def _download_public_doc_text(doc_id: str) -> str | None:
    url = f"https://docs.google.com/document/d/{urllib.parse.quote(doc_id)}/export?format=txt"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            if "text/plain" not in ctype:
                return None
            return r.read().decode("utf-8", "replace").strip()
    except Exception:  # noqa: BLE001
        return None


def drive_import(root: Path, body: dict) -> dict:
    """Import creatives from a Google Drive folder/file link or ad copy text from a Google Doc link."""
    url = str((body or {}).get("url") or "").strip()
    kind, item_id = parse_drive_url(url)
    if not kind or not item_id:
        raise ValueError("Paste a Google Drive folder link, file link, or Google Doc link.")

    up_dir = Path(root) / "outputs" / "launch" / "uploads"
    up_dir.mkdir(parents=True, exist_ok=True)
    imported: list[dict] = []
    copy_text = ""
    warnings: list[str] = []

    if kind == "doc":
        tmp_md = up_dir / f"doc_{item_id[:10]}.md"
        ok, _ = _run_gdrive(["readonly", "export", item_id, str(tmp_md), "--format", "md"])
        if ok and tmp_md.exists() and tmp_md.stat().st_size > 10:
            copy_text = tmp_md.read_text(encoding="utf-8", errors="replace").strip()
            tmp_md.unlink(missing_ok=True)
        else:
            copy_text = _download_public_doc_text(item_id) or ""
        if not copy_text:
            raise ValueError("Could not read that Google Doc. Share it with your connected Google account or set link sharing to 'Anyone with the link can view'.")
        return {"kind": "doc", "source_url": url, "files": [], "copy_text": copy_text, "warnings": warnings}

    if kind == "file":
        ok, meta_out = _run_gdrive(["readonly", "info", item_id, "--json"])
        fname = f"drive_{item_id[:8]}"
        if ok:
            try:
                info = json.loads(meta_out)
                fname = info.get("name") or fname
            except ValueError:
                pass
        tmp_dst = up_dir / _safe_upload_name(fname)
        ok_dl, dl_err = _run_gdrive(["readonly", "download", item_id, "--out", str(tmp_dst)])
        if ok_dl and tmp_dst.exists() and tmp_dst.stat().st_size > 0:
            imported.append({**inspect_media(tmp_dst), "original_name": fname})
        else:
            if tmp_dst.exists():
                tmp_dst.unlink(missing_ok=True)
            pub = _download_public_file(item_id, up_dir, fname)
            if pub:
                imported.append({**inspect_media(pub), "original_name": fname})
            else:
                raise ValueError(f"Could not download file from Drive ({dl_err[:120]}). Check that the link is shared or accessible.")
        return {"kind": "file", "source_url": url, "files": imported, "copy_text": "", "warnings": warnings}

    # Folder import
    entries: list[dict] = []
    ok, ls_out = _run_gdrive(["readonly", "ls", item_id, "--max", "30", "--json"])
    if ok and ls_out.strip():
        try:
            parsed = json.loads(ls_out)
            entries = parsed if isinstance(parsed, list) else (parsed.get("files") or parsed.get("items") or [])
        except ValueError:
            entries = []

    # Fallback: parse public Google Drive folder HTML for embedded file IDs + names
    if not entries:
        try:
            folder_url = f"https://drive.google.com/drive/folders/{urllib.parse.quote(item_id)}"
            with urllib.request.urlopen(urllib.request.Request(folder_url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
                html = r.read().decode("utf-8", "replace")
            seen_ids = set()
            for m in re.finditer(r'\["([A-Za-z0-9_-]{20,50})",\s*\["' + re.escape(item_id) + r'"\],\s*"([^"]+\.(?:jpg|jpeg|jfif|png|webp|gif|bmp|avif|heic|heif|tif|tiff|mp4|m4v|mov|webm|mkv|avi|mpeg|mpg|3gp|3g2|wmv|flv|ogv|ts))"', html, re.I):
                fid, fn = m.group(1), m.group(2)
                if fid not in seen_ids:
                    seen_ids.add(fid)
                    entries.append({"id": fid, "name": fn})
        except Exception:  # noqa: BLE001
            pass

    if not entries:
        raise ValueError("No readable images/videos found in that Drive folder. Make sure the folder is shared with your Google account or 'Anyone with the link'.")

    for it in entries[:20]:
        fid = str(it.get("id") or "")
        fn = str(it.get("name") or "")
        mime = str(it.get("mimeType") or "").lower()
        ext = Path(fn).suffix.lower()
        if "google-apps.document" in mime:
            tmp_md = up_dir / f"doc_{fid[:10]}.md"
            ok_d, _ = _run_gdrive(["readonly", "export", fid, str(tmp_md), "--format", "md"])
            if ok_d and tmp_md.exists():
                copy_text = (copy_text + "\n\n" + tmp_md.read_text(encoding="utf-8", errors="replace").strip()).strip()
                tmp_md.unlink(missing_ok=True)
            continue
        if ext not in MEDIA_EXTS and not (mime.startswith("image/") or mime.startswith("video/")):
            continue
        dst = up_dir / _safe_upload_name(fn or f"drive_{fid[:8]}", mimetypes.guess_extension(mime) or "")
        ok_dl, _ = _run_gdrive(["readonly", "download", fid, "--out", str(dst)])
        if ok_dl and dst.exists() and dst.stat().st_size > 0:
            imported.append({**inspect_media(dst), "original_name": fn or dst.name})
        else:
            if dst.exists():
                dst.unlink(missing_ok=True)
            pub = _download_public_file(fid, up_dir, fn)
            if pub:
                imported.append({**inspect_media(pub), "original_name": fn or pub.name})
            else:
                warnings.append(f"Skipped {fn or fid}: could not download")

    if not imported and not copy_text:
        raise ValueError("Found items in the Drive folder, but none could be downloaded as images/videos.")
    return {"kind": "folder", "source_url": url, "files": imported, "copy_text": copy_text, "warnings": warnings}


# ------------------------------------------------------------------ Gemini creative vision scan

def _scan_cache_path(root: Path) -> Path:
    p = Path(root) / "outputs" / "launch" / "scan_cache.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _load_scan_cache(root: Path) -> dict:
    p = _scan_cache_path(root)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return {}


def _save_scan_cache(root: Path, cache: dict) -> None:
    p = _scan_cache_path(root)
    # Keep last 120 scans bounded
    if len(cache) > 120:
        keys = list(cache.keys())[-120:]
        cache = {k: cache[k] for k in keys}
    p.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()[:24]


def scan_creatives(root: Path, body: dict) -> dict:
    """Scan 1..N uploaded creatives via local dimension detection + Gemini Vision (cached by SHA-256)."""
    root = Path(root)
    uploads = (body or {}).get("uploads") or []
    if isinstance(uploads, str):
        uploads = [uploads]
    if not uploads:
        raise ValueError("Select or upload at least one creative to scan.")
    up_dir = root / "outputs" / "launch" / "uploads"
    key = _gemini_key(root)
    cache = _load_scan_cache(root)
    dirty = False
    results = []

    for name in uploads[:24]:
        nm = str(name or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,140}", nm) or ".." in nm:
            continue
        p = up_dir / nm
        if not p.is_file():
            continue
        meta = inspect_media(p)
        sha = "v2:" + _file_sha256(p)
        cached = cache.get(sha)
        if cached:
            results.append({**meta, **cached, "upload": nm, "url": meta["url"], "cached": True})
            continue

        ai_tags = None
        mime = launch._upload_mime(nm) or mimetypes.guess_type(nm)[0] or ("video/mp4" if meta["kind"] == "video" else "image/jpeg")  # noqa: SLF001
        if key and mime in GEMINI_INLINE_MIMES and p.stat().st_size <= 15 * 1024 * 1024:
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            prompt = (
                "Analyze this D2C Meta ad creative concisely. Return ONLY JSON with keys: "
                "product (2-5 words), category (1-3 words), angle (one of: self_reward, gift, craft_quality, "
                "design_uniqueness, everyday_wear, festive_tradition, price_deal, trust_proof, newness_launch, status_luxury), "
                "hook (one of: product_closeup, model_wearing, hand_try_on, unboxing, text_question, offer_first, "
                "testimonial_review, founder_or_maker, lifestyle_scene, festival_moment, gifting_moment), "
                "shot_type (model_shot, product_only_packshot, close_up_detail, hands_or_try_on, lifestyle_scene, flat_lay, text_or_graphic_card), "
                "talent (model, hands_only, creator_ugc, founder_or_staff, none), "
                "has_human_face (boolean: true if a clear human/model/founder face is visible in frame), "
                "visual_archetype (one of: model_face_portrait, founder_talking_head, ugc_creator, hands_try_on, "
                "product_macro_studio, review_social_proof, price_drop_offer, lifestyle_gifting, catalogue_grid, explainer_graphic), "
                "body_area (one of: neck_chest, ears, wrist_hand, fingers, not_worn), "
                "offer_visible (short string of any discount/sale text on creative, or null), "
                "recommended_stage (TOF, MOF, or BOF), recommended_audience (broad, retargeting, or lookalike), "
                "visual_summary (1 crisp sentence, max 18 words), suggested_hook_line (1 punchy ad opener, max 14 words)."
            )
            ai_tags = _gemini_json(key, [{"text": prompt}, {"inline_data": {"mime_type": mime, "data": b64}}])

        if not isinstance(ai_tags, dict):
            # Deterministic fallback when offline or file >15 MB
            ai_tags = {
                "product": Path(nm).stem.replace("_", " ").strip()[:40] or "Featured product",
                "category": "D2C product",
                "angle": "craft_quality",
                "hook": "model_wearing" if meta["kind"] == "video" else "product_closeup",
                "shot_type": "model_shot" if meta["kind"] == "video" else "product_only_packshot",
                "talent": "model" if meta["kind"] == "video" else "none",
                "has_human_face": bool(meta["kind"] == "video"),
                "visual_archetype": "model_face_portrait" if meta["kind"] == "video" else "product_macro_studio",
                "body_area": "not_worn",
                "offer_visible": None,
                "recommended_stage": "TOF",
                "recommended_audience": "broad",
                "visual_summary": f"{meta['aspect']} {meta['kind']} asset ready for {meta['placement_family'].replace('_', ' ')}.",
                "suggested_hook_line": "Handcrafted pieces made to stand out every day.",
                "ai": False,
            }
        else:
            ai_tags["ai"] = True

        cache[sha] = ai_tags
        dirty = True
        results.append({**meta, **ai_tags, "upload": nm, "url": meta["url"], "cached": False})

    if dirty:
        _save_scan_cache(root, cache)

    aspects = sorted({r["aspect"] for r in results})
    has_9_16 = "9:16" in aspects
    has_feed = any(a in ("1:1", "4:5") for a in aspects)
    routing = {
        "aspects": aspects,
        "split_by_aspect": has_9_16 and has_feed,
        "has_reels_9_16": has_9_16,
        "has_feed_1_1_or_4_5": has_feed,
        "guidance": (
            "Mixed 9:16 + Feed formats detected: Launch Studio will route 9:16 creatives to Reels & Stories and 1:1/4:5 creatives to Feeds."
            if (has_9_16 and has_feed) else
            "9:16 vertical creatives detected: Placements locked to Reels & Stories so ads fill full screen with no awkward Feed cropping."
            if has_9_16 else
            "Feed creatives (1:1 / 4:5) detected: Placements routed to Instagram & Facebook Feeds + Explore."
        ),
    }
    return {"scans": results, "routing": routing, "gemini_configured": bool(key)}


# ------------------------------------------------------------------ Intelligent Carousel Detection & Auto-Ordering

_UPLOAD_PREFIX_RE = re.compile(r"^(?:\d{8}-\d{6}-[0-9a-f]{4}-|drv_\d{8}_[0-9a-f]{4}_)", re.I)
_SEQ_NAMED_RE = re.compile(r"(?:slide|card|frame|part|step|carousel|panel|page|countdown|day|img|pic|shot|v|p)[_\-\s#]*0*(\d{1,2})(?!\d)", re.I)
_SEQ_LEAD_RE = re.compile(r"^0*(\d{1,2})(?:[_\-\s.]|$)")
_SEQ_TRAIL_RE = re.compile(r"(?:[_\-\s#(])0*(\d{1,2})\)?$")
_CAROUSEL_CUE_RE = re.compile(r"\b(?:carousel|slide|slides|card|cards|swipe|step|steps|part|panel|catalog|catalogue|countdown|collection)\b", re.I)


def _clean_orig_stem(name: str) -> str:
    base = _UPLOAD_PREFIX_RE.sub("", Path(str(name or "")).name)
    return Path(base).stem


def _extract_seq_num(name: str) -> tuple[int | None, bool]:
    """Return (sequence_number, explicit_keyword) from an uploaded filename stem."""
    stem = _clean_orig_stem(name)
    if m := _SEQ_NAMED_RE.search(stem):
        return int(m.group(1)), True
    if m := _SEQ_LEAD_RE.search(stem):
        return int(m.group(1)), False
    if m := _SEQ_TRAIL_RE.search(stem):
        return int(m.group(1)), False
    return None, False


def _role_priority(sc: dict) -> int:
    """Deterministic thumb-stop ordering when no explicit sequence exists:
    0 = Hook / Model face / Intro -> 1 = Product / Lifestyle -> 2 = Detail / Proof -> 3 = Offer / Price / CTA."""
    arch = str(sc.get("visual_archetype") or "").lower()
    hook = str(sc.get("hook") or "").lower()
    offer = sc.get("offer_visible")
    if arch in ("price_drop_offer", "explainer_graphic") or hook == "offer_first" or (offer and "face" not in arch and not sc.get("has_human_face")):
        return 3
    if arch in ("review_social_proof",) or hook == "testimonial_review":
        return 2
    if sc.get("has_human_face") or arch in ("model_face_portrait", "founder_talking_head", "ugc_creator") or hook in ("model_wearing", "founder_or_maker", "text_question"):
        return 0
    return 1


def _default_role_label(idx: int, total: int, sc: dict) -> str:
    if idx == 0:
        return "Hook / Cover"
    if idx == total - 1 and total >= 3:
        return "Offer / CTA" if sc.get("offer_visible") or _role_priority(sc) == 3 else "Final Spotlight"
    arch = str(sc.get("visual_archetype") or "").lower()
    if arch == "review_social_proof":
        return "Social Proof"
    if arch == "hands_try_on":
        return "Try-On View"
    if arch == "product_macro_studio":
        return "Close-Up Detail"
    return f"Card {idx + 1}"


def _clean_card_headline(sc: dict, fallback_idx: int) -> str:
    prod = str(sc.get("product") or "").strip()
    if prod and prod.lower() not in ("featured product", "d2c product", "file"):
        hl = prod[:38].strip()
    else:
        stem = re.sub(r"[_-]+", " ", _clean_orig_stem(sc.get("upload") or "")).strip()
        hl = stem.title()[:38].strip() if stem else f"Featured Pick #{fallback_idx}"
    return hl[:40]


def _clean_card_subheadline(sc: dict, trust_line: str) -> str:
    offer = str(sc.get("offer_visible") or "").strip()
    if offer:
        return offer[:30]
    cat = str(sc.get("category") or "").strip()
    if cat and cat.lower() not in ("d2c product", "product", "unknown"):
        return f"{cat[:20]} · Shop now"[:30]
    return (trust_line or "Handcrafted · Shop now")[:30]


def organize_creatives(root: Path, body: dict) -> dict:
    """Quick intelligence check on uploaded / Drive-imported creatives:
    1) Detects whether the batch fits a Carousel Ad vs Individual Ads.
    2) Checks for an explicit/visual sequence order (or suggests highest-converting order).
    3) Generates 1 tailored Headline + 1 Sub-headline + auto-matched site Landing URL per card.
    """
    from core.console import playbooks  # noqa: PLC0415

    root = Path(root)
    body = body or {}
    uploads = list(body.get("uploads") or [])
    orig_names = body.get("names") if isinstance(body.get("names"), dict) else {}
    note = str(body.get("note") or "").strip()
    force_fmt = str(body.get("force_format") or "").strip().lower()
    drive_url = str(body.get("drive_url") or "").strip()
    extra_copy = ""

    if drive_url and not uploads:
        di = drive_import(root, {"url": drive_url})
        for f in di.get("files") or []:
            if f.get("upload"):
                uploads.append(f["upload"])
                if f.get("original_name"):
                    orig_names[f["upload"]] = f["original_name"]
        extra_copy = str(di.get("copy_text") or "")

    uploads = list(dict.fromkeys([str(u) for u in uploads if u]))
    if not uploads:
        raise ValueError("Upload or import at least one creative to organize.")

    scanned = scan_creatives(root, {"uploads": uploads})
    scans = scanned.get("scans") or []
    if not scans:
        raise ValueError("No readable uploaded creatives found.")

    site = playbooks._read_json(playbooks._dir(root) / "website_context.json", {}) or {}  # noqa: SLF001
    trust_line = (site.get("trust_signals") or ["Free insured delivery"])[0][:30]
    note_l = note.lower()

    # Deterministic sequence & carousel heuristics
    seq_info: list[tuple[int, int | None, bool, str]] = []
    carousel_name_hits = 0
    for idx, sc in enumerate(scans):
        nm = str(orig_names.get(sc["upload"]) or sc["upload"])
        num, explicit_kw = _extract_seq_num(nm)
        if _CAROUSEL_CUE_RE.search(_clean_orig_stem(nm)):
            carousel_name_hits += 1
        seq_info.append((idx, num, explicit_kw, nm))

    numbered = [(idx, num, kw) for idx, num, kw, _ in seq_info if num is not None]
    distinct_nums = {num for _, num, _ in numbered}
    has_file_sequence = len(numbered) >= 2 and len(distinct_nums) >= 2

    feed_count = sum(1 for s in scans if s.get("aspect") in ("1:1", "4:5"))
    aspects_set = {s.get("aspect") for s in scans}
    n_total = len(scans)

    # Heuristic format choice
    if force_fmt in ("carousel", "individual"):
        rec_fmt = force_fmt
        conf = "high"
        fmt_reason = f"Set to {'Carousel Ad' if rec_fmt == 'carousel' else 'Individual Ads'} per your selection."
    elif n_total < 2:
        rec_fmt = "individual"
        conf = "high"
        fmt_reason = "Single creative — runs as an Individual Ad (drop 2+ creatives to unlock Carousel)."
    elif re.search(r"\b(?:carousel|swipe|multi.?card)\b", note_l):
        rec_fmt = "carousel"
        conf = "high"
        fmt_reason = f"Carousel requested in brief — organizing {min(n_total, 10)} cards in sequence with 1 headline + sub-headline per card."
    elif re.search(r"\b(?:separate ads?|individual ads?|not a carousel|single image ads?)\b", note_l):
        rec_fmt = "individual"
        conf = "high"
        fmt_reason = "Individual Ads requested in brief."
    elif n_total <= 10 and (carousel_name_hits >= 2 or (has_file_sequence and feed_count >= 2) or (feed_count == n_total and len(aspects_set) == 1 and n_total >= 3)):
        rec_fmt = "carousel"
        conf = "high" if (carousel_name_hits >= 2 or has_file_sequence) else "medium"
        fmt_reason = (
            f"Detected {n_total} sequenced/carousel feed creatives ({', '.join(sorted(aspects_set))}) — "
            f"auto-grouped as a {n_total}-card Carousel with 1 tailored headline & sub-headline per card."
        )
    else:
        rec_fmt = "individual"
        conf = "medium"
        fmt_reason = (
            f"{n_total} mixed creatives ({', '.join(sorted(aspects_set))}) — defaulted to Individual Ads so each format routes cleanly "
            f"(switch to Carousel anytime with 1 click)."
        )

    # Try fast Gemini call to refine format detection, narrative ordering, and per-card headlines/sub-headlines
    key = _gemini_key(root)
    ai_org = None
    if key and n_total >= 2:
        compact = [
            {
                "upload": sc["upload"],
                "original_name": orig_names.get(sc["upload"]) or _clean_orig_stem(sc["upload"]),
                "detected_seq_num": seq_info[i][1],
                "kind": sc.get("kind"),
                "aspect": sc.get("aspect"),
                "product": sc.get("product"),
                "category": sc.get("category"),
                "visual_archetype": sc.get("visual_archetype"),
                "has_human_face": sc.get("has_human_face"),
                "hook": sc.get("hook"),
                "offer_visible": sc.get("offer_visible"),
                "visual_summary": sc.get("visual_summary"),
            }
            for i, sc in enumerate(scans[:12])
        ]
        prompt = (
            "You are a senior Meta Ads creative strategist. Given these uploaded ad creatives, decide:\n"
            "1) Whether they work best as a 'carousel' (2-10 cohesive/sequenced cards) or 'individual' separate ads.\n"
            "2) Whether there is a DEFINED order (numbered filenames like 1,2,3 or visual story like Countdown/Step/Intro->Details->Offer). "
            "If yes, preserve that exact defined order! Otherwise arrange them in the highest-converting swipe order "
            "(strongest thumb-stop hook / model face first -> product showcase / detail cards -> social proof -> offer/CTA last).\n"
            "3) For EVERY creative, write 1 punchy card headline (<= 38 chars) and 1 concise sub-headline/description (<= 28 chars) tailored specifically to that creative.\n"
            "Return ONLY valid JSON with keys:\n"
            "- recommended_format: 'carousel' | 'individual'\n"
            "- confidence: 'high' | 'medium' | 'low'\n"
            "- format_reason: 1 concise sentence (<= 22 words)\n"
            "- has_defined_order: boolean\n"
            "- order_reason: 1 concise sentence explaining the sequence (<= 22 words)\n"
            "- ordered_items: array containing EVERY upload exactly once in the recommended order: "
            "[{upload, role (2-3 words e.g. 'Hook / Cover', 'Product Spotlight', 'Close-Up Detail', 'Offer / CTA'), headline (<= 38 chars), subheadline (<= 28 chars)}]"
        )
        blob = json.dumps({"buyer_note": note or None, "force_format": force_fmt or None, "creatives": compact}, ensure_ascii=False)
        ai_org = _gemini_json(key, [{"text": prompt + "\n\nDATA:\n" + blob}], timeout=22, max_tokens=1600)

    by_upload = {sc["upload"]: sc for sc in scans}
    ordered_items: list[dict] = []
    ai_used = False
    has_defined_order = has_file_sequence
    order_reason = ""

    if isinstance(ai_org, dict) and isinstance(ai_org.get("ordered_items"), list) and ai_org["ordered_items"]:
        ai_used = True
        if force_fmt not in ("carousel", "individual"):
            af = str(ai_org.get("recommended_format") or "").lower()
            if af in ("carousel", "individual") and not (af == "carousel" and n_total < 2):
                rec_fmt = af
            if ai_org.get("confidence") in ("high", "medium", "low"):
                conf = str(ai_org["confidence"])
            if str(ai_org.get("format_reason") or "").strip():
                fmt_reason = str(ai_org["format_reason"]).strip()[:180]
        has_defined_order = bool(ai_org.get("has_defined_order")) or has_file_sequence
        order_reason = str(ai_org.get("order_reason") or "").strip()[:180]
        seen = set()
        for it in ai_org["ordered_items"]:
            if not isinstance(it, dict):
                continue
            up = str(it.get("upload") or "").strip()
            if up in by_upload and up not in seen:
                seen.add(up)
                sc = by_upload[up]
                ordered_items.append({
                    "upload": up,
                    "role": str(it.get("role") or "")[:32],
                    "headline": str(it.get("headline") or _clean_card_headline(sc, len(ordered_items) + 1)).strip()[:40],
                    "subheadline": str(it.get("subheadline") or _clean_card_subheadline(sc, trust_line)).strip()[:30],
                })
        # Append any creatives Gemini omitted
        for sc in scans:
            if sc["upload"] not in seen:
                ordered_items.append({
                    "upload": sc["upload"],
                    "role": f"Card {len(ordered_items) + 1}",
                    "headline": _clean_card_headline(sc, len(ordered_items) + 1),
                    "subheadline": _clean_card_subheadline(sc, trust_line),
                })
    else:
        # Deterministic ordering
        if has_file_sequence:
            ranked = sorted(range(n_total), key=lambda i: (0 if seq_info[i][1] is not None else 1, seq_info[i][1] if seq_info[i][1] is not None else 999, i))
            nums_sorted = [seq_info[i][1] for i in ranked if seq_info[i][1] is not None]
            order_reason = f"Auto-ordered by detected file sequence ({' → '.join(str(x) for x in nums_sorted[:6])})."
        else:
            ranked = sorted(range(n_total), key=lambda i: (_role_priority(scans[i]), i))
            order_reason = (
                "Suggested high-converting order: strongest hook / hero first → product details → offer/CTA last. Drag cards to adjust."
                if n_total >= 2 else "Single creative ready to launch."
            )
        for pos, i in enumerate(ranked):
            sc = scans[i]
            ordered_items.append({
                "upload": sc["upload"],
                "role": _default_role_label(pos, n_total, sc),
                "headline": _clean_card_headline(sc, pos + 1),
                "subheadline": _clean_card_subheadline(sc, trust_line),
            })

    # Enrich each ordered item with media metadata + auto-matched site page URL + UTMs
    final_items = []
    for pos, it in enumerate(ordered_items, 1):
        sc = by_upload[it["upload"]]
        q = f"{sc.get('product', '')} {sc.get('category', '')} {it['headline']} {sc.get('visual_summary', '')} {orig_names.get(it['upload'], it['upload'])} {note}"
        url_info = playbooks.resolve_destination_url(root, q)
        final_items.append({
            "position": pos,
            "upload": it["upload"],
            "original_name": orig_names.get(it["upload"]) or _clean_orig_stem(it["upload"]),
            "kind": sc.get("kind"),
            "aspect": sc.get("aspect"),
            "url": sc.get("url"),
            "role": it["role"] or _default_role_label(pos - 1, len(ordered_items), sc),
            "headline": it["headline"],
            "subheadline": it["subheadline"],
            "link_url": url_info["final_url"],
            "base_url": url_info["base_url"],
            "url_page_title": url_info["page_title"],
            "url_source": url_info["source"],
            "url_reason": url_info["reason"],
            "product": sc.get("product"),
            "visual_archetype": sc.get("visual_archetype"),
            "visual_summary": sc.get("visual_summary"),
        })

    return {
        "ok": True,
        "recommended_format": rec_fmt,
        "confidence": conf,
        "format_reason": fmt_reason,
        "has_defined_order": has_defined_order,
        "order_reason": order_reason or "Ready — drag cards anytime to customize order.",
        "items": final_items,
        "copy_text": extra_copy,
        "ai": ai_used,
    }


# ------------------------------------------------------------------ Copy Bank + Campaign Auto-Ideation

def _top_winning_copies(root: Path, limit: int = 5) -> list[dict]:
    """Pull top-performing historical ad copy snippets from warehouse (compact, <400 tokens)."""
    try:
        con = api._ro(root)  # noqa: SLF001
        try:
            df = con.execute("""
                SELECT c.ad_id, c.primary_text, c.headline,
                       SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                       SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                       SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purchases
                FROM main.meta_creatives c
                JOIN main.meta_daily_insights m ON m.entity_id = c.ad_id AND m.level = 'ad'
                WHERE c.primary_text IS NOT NULL AND length(trim(c.primary_text)) >= 20
                GROUP BY c.ad_id, c.primary_text, c.headline
                HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= 5000
                ORDER BY (SUM(TRY_CAST(m.purchase_value AS DOUBLE)) / NULLIF(SUM(TRY_CAST(m.spend AS DOUBLE)), 0)) DESC
                LIMIT ?
            """, [limit]).df()
        finally:
            con.close()
        out = []
        for r in df.to_dict("records"):
            sp = float(r.get("spend") or 0)
            rv = float(r.get("rev") or 0)
            out.append({
                "roas": round(rv / sp, 2) if sp > 0 else 0.0,
                "spend": int(round(sp)),
                "headline": str(r.get("headline") or "")[:80],
                "body": str(r.get("primary_text") or "")[:240],
            })
        return out
    except Exception:  # noqa: BLE001
        return []


def _infer_stage_and_audience(prompt: str, scans: list[dict], d: dict) -> tuple[str, str]:
    p = (prompt or "").lower()
    if any(w in p for w in ("retarget", "bof", "cart", "visitor", "engager", "warm")):
        return "BOF", "retargeting"
    if any(w in p for w in ("lookalike", "lal", "mof", "similar")):
        return "MOF", "lookalike"
    if scans:
        st = str(scans[0].get("recommended_stage") or "TOF").upper()
        au = str(scans[0].get("recommended_audience") or "broad").lower()
        if st in ("TOF", "MOF", "BOF") and au in ("broad", "retargeting", "lookalike"):
            return st, au
    return str((d.get("campaign") or {}).get("stage") or "TOF"), str((d.get("adset") or {}).get("preset") or "broad")


def _extract_budget(prompt: str, default_budget: int) -> int:
    m = re.search(r"(?:₹|rs\.?|inr|budget(?:\s+of)?|\bat)\s*([0-9][0-9,]{2,6})(k)?", prompt or "", re.I)
    if m:
        val = int(m.group(1).replace(",", ""))
        if m.group(2):
            val *= 1000
        if 100 <= val <= 500000:
            return val
    return int(default_budget or 5000)


def ideate(root: Path, body: dict) -> dict:
    """Turn spoken/typed prompt + scanned creatives + optional Copy Bank into a complete, ready-to-review campaign draft."""
    root = Path(root)
    prompt = str((body or {}).get("prompt") or "").strip()
    scans = list((body or {}).get("scans") or [])
    copy_bank = str((body or {}).get("copy_bank") or "").strip()
    d = launch.defaults(root)
    winners = _top_winning_copies(root, limit=5)

    stage, aud_preset = _infer_stage_and_audience(prompt, scans, d)
    budget = _extract_budget(prompt, int((d.get("campaign") or {}).get("daily_budget") or 5000))

    # Build aspect-aware ad sets (separate 9:16 Reels/Stories vs 1:1/4:5 Feeds when mixed!)
    losing = {x["placement"] for x in (d.get("data") or {}).get("placements_losing") or [] if x.get("proposal") == "exclude"}
    reels_scans = [i for i, s in enumerate(scans) if s.get("aspect") == "9:16"]
    feed_scans = [i for i, s in enumerate(scans) if s.get("aspect") != "9:16"]

    def _clean_pos(pos_list: list[str]) -> list[str]:
        kept = [p for p in pos_list if p not in losing]
        return kept or list(pos_list)

    base_adset = dict(d.get("adset") or {})
    base_adset["preset"] = aud_preset
    if aud_preset == "retargeting":
        ret = (d.get("audiences") or {}).get("retargeting") or []
        base_adset["include"] = [x["id"] for x in ret[:2]]
        base_adset["exclusions"] = list((d.get("adset") or {}).get("exclusions") or [])
    elif aud_preset == "lookalike":
        lal = (d.get("audiences") or {}).get("lookalike") or []
        base_adset["include"] = [x["id"] for x in lal[:2]]

    adsets = []
    if reels_scans and feed_scans:
        adsets.append({
            **base_adset,
            "name": f"{aud_preset.title()} - Reels & Stories (9:16)",
            "placements": "manual",
            "positions": _clean_pos(REELS_STORIES_POS),
            "aspect_group": "9:16",
            "creative_indexes": reels_scans,
        })
        adsets.append({
            **base_adset,
            "name": f"{aud_preset.title()} - Feeds & Explore (1:1 / 4:5)",
            "placements": "manual",
            "positions": _clean_pos(FEED_POS),
            "aspect_group": "feed",
            "creative_indexes": feed_scans,
        })
    elif reels_scans:
        adsets.append({
            **base_adset,
            "name": f"{aud_preset.title()} - Reels & Stories (9:16)",
            "placements": "manual",
            "positions": _clean_pos(REELS_STORIES_POS),
            "aspect_group": "9:16",
            "creative_indexes": reels_scans,
        })
    elif feed_scans:
        adsets.append({
            **base_adset,
            "name": f"{aud_preset.title()} - Feeds & Explore",
            "placements": "manual",
            "positions": _clean_pos(FEED_POS),
            "aspect_group": "feed",
            "creative_indexes": feed_scans,
        })
    else:
        adsets.append({
            **base_adset,
            "name": f"{aud_preset.title()} - Winners",
            "placements": "manual",
            "positions": _clean_pos(base_adset.get("positions") or FEED_POS),
        })

    # Generate tailored copy variants & campaign title via Gemini Flash (compact tokens)
    key = _gemini_key(root)
    ai_plan = None
    if key:
        compact_scans = [
            {k: s.get(k) for k in ("upload", "kind", "aspect", "product", "angle", "hook", "visual_summary") if s.get(k)}
            for s in scans[:6]
        ]
        sys_prompt = (
            "You are a senior D2C Meta media buyer. Return ONLY valid JSON with keys:\n"
            "- campaign_short_name: concise 2-5 word campaign name (no prefix/date, e.g. 'Festive Diamond Rings')\n"
            "- stage: 'TOF' | 'MOF' | 'BOF'\n"
            "- audience_rationale: 1 short sentence why this audience fits\n"
            "- copy_variants: array of 3 objects, each with {label, primary_text (<=180 chars), headline (<=40 chars), description (<=30 chars), angle, based_on}\n"
            "Rules: Use the user's Copy Bank tone/phrases when provided; match the scanned creative and mirror patterns from top winning ads. Keep it crisp, high-converting, zero fluff."
        )
        user_ctx = json.dumps({
            "user_brief": prompt or "Launch new high-converting sales campaign",
            "creatives": compact_scans,
            "copy_bank": copy_bank[:2500] if copy_bank else None,
            "top_winning_ads": winners[:4],
            "brand_defaults": {"stage": stage, "audience": aud_preset, "daily_budget": budget},
        }, ensure_ascii=False)
        ai_plan = _gemini_json(key, [{"text": sys_prompt + "\n\nContext:\n" + user_ctx}])

    if isinstance(ai_plan, dict) and isinstance(ai_plan.get("copy_variants"), list) and ai_plan["copy_variants"]:
        short_name = str(ai_plan.get("campaign_short_name") or "").strip()[:50] or "New Creative Launch"
        if str(ai_plan.get("stage") or "").upper() in ("TOF", "MOF", "BOF"):
            stage = str(ai_plan["stage"]).upper()
        variants = []
        for idx, v in enumerate(ai_plan["copy_variants"][:5], 1):
            if not isinstance(v, dict):
                continue
            variants.append({
                "id": f"v{idx}",
                "label": str(v.get("label") or f"Variant {idx}")[:36],
                "primary_text": str(v.get("primary_text") or "").strip()[:600],
                "headline": str(v.get("headline") or "").strip()[:80],
                "description": str(v.get("description") or "").strip()[:60],
                "angle": str(v.get("angle") or "")[:30],
                "based_on": str(v.get("based_on") or "Creative + account winners")[:90],
                "selected": idx <= 3,
            })
        aud_why = str(ai_plan.get("audience_rationale") or (d.get("why") or {}).get("audience") or "")
        ai_used = True
    else:
        # Clean deterministic fallback grounded in scans + copy bank + winners
        prod = (scans[0].get("product") if scans else None) or (prompt[:36] if prompt else "New Collection")
        short_name = re.sub(r"[^A-Za-z0-9 &/-]+", "", prod).strip()[:45] or "New Collection"
        bank_lines = [ln.strip() for ln in copy_bank.splitlines() if len(ln.strip()) >= 20]
        w0 = winners[0] if winners else {}
        variants = [
            {
                "id": "v1",
                "label": "Hook + Craft (Top Winner Style)",
                "primary_text": (bank_lines[0][:180] if bank_lines else f"Meet {short_name} — handcrafted to shine from everyday moments to celebrations. Shop direct today."),
                "headline": f"Shop {short_name}"[:40],
                "description": "Free insured delivery",
                "angle": (scans[0].get("angle") if scans else "craft_quality"),
                "based_on": "Copy bank + top winning ROAS pattern" if bank_lines else f"Top winning ad ({w0.get('roas', 3.5)}x ROAS)" if w0 else "Account winners",
                "selected": True,
            },
            {
                "id": "v2",
                "label": "Direct Benefit + Social Proof",
                "primary_text": (bank_lines[1][:180] if len(bank_lines) > 1 else f"Loved by thousands of buyers: discover {short_name} crafted in fine detail with transparent pricing."),
                "headline": "Handcrafted Fine Jewellery"[:40],
                "description": "Certified purity",
                "angle": "trust_proof",
                "based_on": "Copy bank variant" if len(bank_lines) > 1 else "Account proof pattern",
                "selected": True,
            },
            {
                "id": "v3",
                "label": "Question Hook (High CTR)",
                "primary_text": (bank_lines[2][:180] if len(bank_lines) > 2 else f"Looking for a timeless piece you'll wear on repeat? Explore {short_name} before this drop sells out."),
                "headline": "Explore the New Drop"[:40],
                "description": "Limited pieces",
                "angle": "text_question",
                "based_on": "Copy bank variant" if len(bank_lines) > 2 else "Question hooks lead CTR in your data",
                "selected": True,
            },
        ]
        aud_why = str((d.get("why") or {}).get("audience") or "Matched to creative funnel fit and account ROAS.")
        ai_used = False

    # Construct ready-to-apply ads list mapped to scanned uploads + generated copy variants
    selected_vars = [v for v in variants if v.get("selected")] or variants[:1]
    primary_list = [v["primary_text"] for v in selected_vars if v.get("primary_text")][:5]
    headline_list = [v["headline"] for v in selected_vars if v.get("headline")][:5]
    desc_list = [v["description"] for v in selected_vars if v.get("description")][:5]

    ads = []
    for idx, s in enumerate(scans):
        adset_idxs = [ai for ai, aset in enumerate(adsets) if idx in (aset.get("creative_indexes") or [])] or [0]
        ads.append({
            "source": "upload",
            "upload": s["upload"],
            "name": f"{short_name} - {s.get('aspect', 'ad')} #{idx + 1}"[:80],
            "aspect": s.get("aspect"),
            "kind": s.get("kind"),
            "primary_text": primary_list[0] if primary_list else "",
            "headline": headline_list[0] if headline_list else "",
            "description": desc_list[0] if desc_list else "",
            "primary_texts": primary_list,
            "headlines": headline_list,
            "descriptions": desc_list,
            "cta": (d.get("ad") or {}).get("cta") or "SHOP_NOW",
            "link_url": (d.get("ad") or {}).get("link_url") or "",
            "adset_indexes": adset_idxs,
        })

    from core.act import launch_defaults  # noqa: PLC0415
    preset = launch_defaults.load(root)
    enh_off = list(preset.get("creative_enhancements", {}).get("opt_out") or [])

    draft = {
        "campaign": {
            **(d.get("campaign") or {}),
            "name": short_name,
            "stage": stage,
            "daily_budget": budget,
            "date": date.today().strftime("%d/%m"),
        },
        "adsets": adsets,
        "ads": ads,
        "setup": {"optimization_goal": (d.get("setup") or {}).get("optimization_goal") or "VALUE"},
        "studio": {
            "prompt": prompt,
            "copy_variants": variants,
            "enhancements_locked_off": True,
        },
    }
    return {
        "draft": draft,
        "copy_variants": variants,
        "audience_rationale": aud_why,
        "enhancements_off": enh_off,
        "winning_copies_used": len(winners),
        "ai": ai_used,
        "full_name": launch.campaign_name(draft, d.get("naming") or {}),
    }


# ------------------------------------------------------------------ Live Publish & Autonomy Guardrails

def autonomy_path(root: Path) -> Path:
    p = Path(root) / "outputs" / "act" / "autonomy.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def get_autonomy(root: Path) -> dict:
    p = autonomy_path(root)
    default = {
        "level": "human_review",
        "max_daily_budget": 10000,
        "require_enhancements_off": True,
        "require_placement_guard": True,
        "mode": controls.config(root).get("mode", "publish"),
        "updated_at": None,
    }
    if p.exists():
        try:
            saved = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                default.update({k: saved[k] for k in ("level", "max_daily_budget", "require_enhancements_off", "require_placement_guard", "updated_at") if k in saved})
        except (OSError, ValueError):
            pass
    default["mode"] = controls.config(root).get("mode", "publish")
    return default


def set_autonomy(root: Path, body: dict, by: str = "owner") -> dict:
    cur = get_autonomy(root)
    lvl = str((body or {}).get("level") or cur["level"])
    if lvl not in AUTONOMY_LEVELS:
        raise ValueError(f"level must be one of {', '.join(AUTONOMY_LEVELS)}")
    cap = (body or {}).get("max_daily_budget", cur["max_daily_budget"])
    try:
        cap = max(500, min(500000, int(cap)))
    except (TypeError, ValueError):
        raise ValueError("max_daily_budget must be a whole number") from None
    out = {
        "level": lvl,
        "max_daily_budget": cap,
        "require_enhancements_off": bool((body or {}).get("require_enhancements_off", cur["require_enhancements_off"])),
        "require_placement_guard": bool((body or {}).get("require_placement_guard", cur["require_placement_guard"])),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "by": by,
    }
    autonomy_path(root).write_text(json.dumps(out, indent=2), encoding="utf-8")
    out["mode"] = controls.config(root).get("mode", "publish")
    return out


def publish_campaign(root: Path, body: dict, by: str = "owner", runner=None) -> dict:
    """Explicitly publish/activate a created campaign (and optional child ad sets/ads) in Meta via Claude CLI + Meta MCP."""
    from core.act import mcp_runner  # noqa: PLC0415
    from core.memory.episodic_ledger import append_event  # noqa: PLC0415
    root = Path(root)
    cfg = controls.config(root)
    if cfg.get("dry_run"):
        raise ValueError("Mode is Read-only. Switch to Publish mode in Ads Manager or Settings to publish live.")
    acct = str(cfg.get("account_id") or "").removeprefix("act_")
    if not acct:
        raise ValueError("No Meta ad account configured in connections.yaml.")
    cid = str((body or {}).get("campaign_id") or "").strip()
    if not cid.isdigit():
        raise ValueError("campaign_id must be a numeric Meta campaign id.")

    run = runner or mcp_runner
    if runner is None and not mcp_runner.find_claude():
        raise ValueError("Claude CLI was not found on this computer.")

    model = mcp_runner.model_for(root)
    args = {"ad_account_id": acct, "entity_type": "campaign", "entity_id": cid, "publish_as_active": True}
    r = run.run_call("ads_activate_entity", args, cwd=root, model=model) if runner is None else run.run_call("ads_activate_entity", args, cwd=root)

    tid = str((body or {}).get("ticket_id") or f"PUB-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}")
    status = "published" if r.get("ok") else "failed"
    msg = f"Published campaign {cid} live in Meta via Claude." if r.get("ok") else f"Publish stopped: {r.get('error')}"
    try:
        con = api._rw(root)  # noqa: SLF001
        try:
            append_event(con, ticket_id=tid, event_type="note", actor=by,
                         payload={"kind": "launch_publish", "status": status, "campaign_id": cid, "result": msg})
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        pass

    return {
        "ok": bool(r.get("ok")),
        "status": status,
        "campaign_id": cid,
        "ticket_id": tid,
        "result": msg,
        "error": r.get("error"),
        "ads_manager": launch.ads_manager_link(acct, cid),
    }


# ------------------------------------------------------------------ Autonomous Playbook-Driven Launch (v4.1)

def _parse_buyer_directives(note: str) -> dict:
    """Extract structured campaign overrides spoken or typed by the media buyer (e.g. BFCM, ABO/CBO, 5% budget, existing vs new campaign, exclude 18-24, GP/order)."""
    p = (note or "").strip()
    pl = p.lower()
    out: dict = {
        "budget_level": None, "budget_pct": None, "launch_mode": None, "optimization_goal": None,
        "age_min": None, "age_max": None, "gender": None,
        "optimize_for": None, "occasion": None, "placement_hint": None, "applied": [],
    }
    if not p:
        return out

    # Budget level: ABO vs CBO
    if re.search(r"\babo\b|ad\s*set\s*budget", pl):
        out["budget_level"] = "ABO"
        out["applied"].append("ABO (ad set budget)")
    elif re.search(r"\bcbo\b|campaign\s*budget", pl):
        out["budget_level"] = "CBO"
        out["applied"].append("CBO (campaign budget)")

    # Percentage budget directive (e.g., "budget of 5%", "start with 5%", "10% of daily spend")
    if m := re.search(r"(?:budget(?:\s+of)?|start\s+with|allocate|spend)\s*(\d+(?:\.\d+)?)\s*%|(\d+(?:\.\d+)?)\s*%\s*(?:of\s+)?(?:daily\s+)?(?:budget|spend)", pl):
        pct = float(m.group(1) or m.group(2))
        if 1.0 <= pct <= 100.0:
            out["budget_pct"] = pct
            out["applied"].append(f"Budget: {pct:g}% of active daily spend")

    # Launch mode: existing campaign vs new campaign
    if re.search(r"add\s+(?:to|into)\s+(?:an?\s+)?existing|inside\s+(?:an?\s+)?existing|existing\s+campaign|same\s+campaign", pl):
        out["launch_mode"] = "existing_campaign"
        out["applied"].append("Add to existing campaign")
    elif re.search(r"new\s+campaign|separate\s+campaign|fresh\s+campaign", pl):
        out["launch_mode"] = "new_campaign"
        out["applied"].append("New campaign")

    # Meta Conversion Goal override: Maximise value vs Maximise number of conversions
    if re.search(r"maximi[sz]e\s+(?:the\s+)?value|value\s+optimi[sz]ation|highest\s+value|\bvalue\s+goal\b", pl):
        out["optimization_goal"] = "VALUE"
        out["applied"].append("Maximise value of conversions (VALUE)")
    elif re.search(r"maximi[sz]e\s+(?:the\s+)?(?:number\s+of\s+)?conversions?|max\s+conversions?|purchase\s+volume", pl):
        out["optimization_goal"] = "OFFSITE_CONVERSIONS"
        out["applied"].append("Maximise number of conversions")

    # Objective override from spoken/typed note
    if re.search(r"gross\s*profit\s*(?:per|/)\s*order|\bgp\s*(?:per|/)\s*order\b|profit\s*per\s*order|higher\s*aov", pl):
        out["optimize_for"] = "gp_per_order"
        out["applied"].append("Gross profit / order")
    elif re.search(r"profit\s*margin|\bpoas\b|net\s*profit", pl):
        out["optimize_for"] = "poas"
        out["applied"].append("Profit margin (POAS)")

    # Age exclusions / explicit ranges
    if re.search(r"exclud\w*\s*18\s*(?:-|to|–)\s*24", pl):
        out["age_min"] = 25
        out["applied"].append("Exclude 18–24 (min age 25)")
    elif m := re.search(r"(?:ages?|target|women|men|people)?\s*\b(2[0-9]|3[0-9]|4[0-9])\s*(?:-|to|–)\s*(3[0-9]|4[0-9]|5[0-9]|6[0-5])\b", pl):
        lo, hi = int(m.group(1)), int(m.group(2))
        if 18 <= lo < hi <= 65:
            out["age_min"], out["age_max"] = lo, hi
            out["applied"].append(f"Ages {lo}–{hi}")

    # Gender
    if re.search(r"\bwomen\s*only\b|\bfemale\s*only\b|\btarget\s*women\b", pl):
        out["gender"] = "women"
        out["applied"].append("Women only")
    elif re.search(r"\bmen\s*only\b|\bmale\s*only\b|\btarget\s*men\b", pl):
        out["gender"] = "men"
        out["applied"].append("Men only")
    elif re.search(r"\ball\s*genders?\b|\bboth\s*genders?\b|\bmen\s*and\s*women\b", pl):
        out["gender"] = "all"
        out["applied"].append("All genders")

    # Placement hints
    if re.search(r"exclud\w*\s*(?:ig\s*|instagram\s*)?reels", pl):
        out["placement_hint"] = "exclude_reels"
        out["applied"].append("Exclude Reels")
    elif re.search(r"\breels\s*only\b", pl):
        out["placement_hint"] = "reels_only"
        out["applied"].append("Reels only")
    elif re.search(r"\bfeeds?\s*only\b", pl):
        out["placement_hint"] = "feeds_only"
        out["applied"].append("Feeds only")

    # Occasion / seasonal campaign theme
    for pat, label in (
        (r"\bbfcm\b|black\s*friday|cyber\s*monday", "BFCM"),
        (r"\bdiwali\b|\bdhanteras\b", "Diwali / Dhanteras"),
        (r"\bwedding\b|\bbridal\b", "Wedding / Bridal"),
        (r"\bgift(?:ing|s)?\b", "Gifting"),
        (r"\bvalentine", "Valentine's"),
        (r"\bmother'?s?\s*day\b", "Mother's Day"),
        (r"\bprice\s*drop\b|\bflash\s*sale\b", "Price Drop / Sale"),
        (r"\bfestive\b", "Festive"),
    ):
        if re.search(pat, pl):
            out["occasion"] = label
            out["applied"].append(f"Theme: {label}")
            break
    return out


def autonomous_plan(root: Path, body: dict) -> dict:
    """Drop creative(s) or paste a Drive link + optional spoken/typed buyer context -> Gemini Vision scan
    (with visual archetype & face detection) + all 10 Living Playbooks + Archetype-aware RAG (winners + flops to avoid)
    -> complete autonomous campaign tree ready for 1-click publish."""
    from core.act import launch_defaults  # noqa: PLC0415
    from core.console import playbooks  # noqa: PLC0415
    root = Path(root)
    body = body or {}
    uploads = list(body.get("uploads") or [])
    drive_url = str(body.get("drive_url") or "").strip()
    note = str(body.get("note") or "").strip()
    sample_copy = str(body.get("sample_copy") or "").strip()[:3000]
    destination_url = str(body.get("destination_url") or "").strip()
    creative_urls = body.get("creative_urls") if isinstance(body.get("creative_urls"), dict) else {}
    req_ad_format = str(body.get("ad_format") or "auto").strip().lower()
    if req_ad_format not in ("auto", "carousel", "individual"):
        req_ad_format = "auto"
    raw_card_specs = body.get("card_specs") if isinstance(body.get("card_specs"), list) else []
    card_spec_by_up = {
        str(x.get("upload") or "").strip(): x
        for x in raw_card_specs
        if isinstance(x, dict) and str(x.get("upload") or "").strip()
    }
    emoji_style = str(body.get("emoji_style") or "tasteful").lower()
    if emoji_style not in ("tasteful", "rich", "none"):
        emoji_style = "tasteful"
    sample_mode = "reimagine" if str(body.get("sample_mode") or "preserve").lower() == "reimagine" else "preserve"
    n_primary = max(1, min(5, int(body.get("n_primary") or 5)))
    n_headlines = max(1, min(5, int(body.get("n_headlines") or 5)))
    req_opt = str(body.get("optimize_for") or "roas").lower()
    optimize_for = req_opt if req_opt in ("roas", "poas", "gp_per_order") else "roas"

    # Parse any explicit directives the media buyer spoke or typed
    directives = _parse_buyer_directives(note)
    if directives.get("optimize_for") and req_opt == "roas":
        optimize_for = directives["optimize_for"]

    drive_info = None
    extra_copy = ""
    if drive_url:
        drive_info = drive_import(root, {"url": drive_url})
        uploads.extend([f["upload"] for f in (drive_info.get("files") or []) if f.get("upload")])
        extra_copy = str(drive_info.get("copy_text") or "")

    # Deduplicate while preserving order
    uploads = list(dict.fromkeys([str(u) for u in uploads if u]))
    if not uploads:
        raise ValueError("Drop at least one creative or paste a Google Drive folder/file link.")

    # 1. Gemini Vision scan on every dropped/imported creative (including visual_archetype & has_human_face)
    scanned = scan_creatives(root, {"uploads": uploads})
    scans = scanned.get("scans") or []
    routing = scanned.get("routing") or {}

    # 1b. Carousel vs Individual detection & card order/copy intelligence
    org_meta = None
    if len(scans) >= 2 and (req_ad_format == "auto" or (req_ad_format == "carousel" and not card_spec_by_up)):
        try:
            org_meta = organize_creatives(root, {
                "uploads": uploads,
                "note": note,
                "force_format": req_ad_format if req_ad_format in ("carousel", "individual") else "",
            })
        except Exception:  # noqa: BLE001
            org_meta = None

    resolved_ad_format = req_ad_format if req_ad_format in ("carousel", "individual") else (
        (org_meta or {}).get("recommended_format") or "individual"
    )
    if resolved_ad_format == "carousel" and len(scans) < 2:
        resolved_ad_format = "individual"

    # If user did not pre-arrange cards via card_specs and organize_creatives returned an order, apply that order!
    if org_meta and not card_spec_by_up:
        org_order = [it["upload"] for it in (org_meta.get("items") or []) if it.get("upload")]
        if org_order:
            scan_map = {s["upload"]: s for s in scans}
            scans = [scan_map[u] for u in org_order if u in scan_map] + [s for s in scans if s["upload"] not in set(org_order)]
        for it in (org_meta.get("items") or []):
            if it.get("upload"):
                card_spec_by_up[it["upload"]] = it

    # 2. Extract visual archetype hints from the scanned creatives for archetype-aware RAG
    lead_scan = scans[0] if scans else {}
    archetype_hints = {
        "face_visible": lead_scan.get("has_human_face"),
        "talent": lead_scan.get("talent"),
        "shot_type": lead_scan.get("shot_type"),
        "hook": lead_scan.get("hook"),
        "angle": lead_scan.get("angle"),
        "visual_archetype": lead_scan.get("visual_archetype"),
    }
    query_parts = [note, directives.get("occasion") or ""] + [
        f"{s.get('product','')} {s.get('category','')} {s.get('visual_archetype','')} {s.get('talent','')} "
        f"{s.get('angle','')} {s.get('hook','')} {s.get('visual_summary','')}"
        for s in scans[:6]
    ]
    primary_fmt = "carousel" if resolved_ad_format == "carousel" else ("video" if any(s.get("kind") == "video" for s in scans) else "single_image")
    pb = playbooks.compact_context_for_launch(
        root, " ".join(query_parts), fmt=primary_fmt, k_rag=6, archetype_hints=archetype_hints,
    )
    rag_copies = pb.get("similar_copies") or []
    avoid_patterns = pb.get("avoid_patterns") or []
    site = pb.get("website") or {}
    books = pb.get("playbooks") or {}

    # 3. Determine optimal campaign architecture from all 11 Playbooks + spoken buyer directives + optional studio_context
    studio_ctx = body.get("studio_context") if isinstance(body.get("studio_context"), dict) else None
    evn = playbooks.existing_vs_new_summary(root)
    d = launch.defaults(root)
    stage, aud_preset = _infer_stage_and_audience(note, scans, d)
    if studio_ctx and str(studio_ctx.get("audience_preset") or "").lower() in ("broad", "retargeting", "lookalike"):
        aud_preset = str(studio_ctx["audience_preset"]).lower()
    if studio_ctx and str(studio_ctx.get("stage") or "").upper() in ("TOF", "MOF", "BOF"):
        stage = str(studio_ctx["stage"]).upper()

    base_budget = int((d.get("campaign") or {}).get("daily_budget") or 5000)
    active_daily_total = sum(int(c.get("daily_spend") or 0) for c in (evn.get("running_campaigns") or []))
    if directives.get("budget_pct") and active_daily_total > 0:
        pct_val = max(500, int(round(active_daily_total * (directives["budget_pct"] / 100.0) / 100) * 100))
        budget = pct_val
    else:
        bud_mult = 0.8 if optimize_for == "poas" else 1.0
        studio_bud = int(studio_ctx.get("daily_budget") or 0) if studio_ctx else 0
        budget = _extract_budget(note, studio_bud or int(round(base_budget * bud_mult / 500) * 500))
    budget_level = (
        directives.get("budget_level")
        or (str(studio_ctx.get("budget_level") or "").upper() if studio_ctx and str(studio_ctx.get("budget_level") or "").upper() in ("CBO", "ABO") else None)
        or str((d.get("campaign") or {}).get("budget_level") or "CBO")
    )

    # Playbook #11: Existing Running Campaign vs New Campaign recommendation
    running = evn.get("running_campaigns") or []
    occ_l = str(directives.get("occasion") or "").lower()
    matched_camp = None
    if running:
        if occ_l:
            matched_camp = next((c for c in running if occ_l.split("/")[0].strip() in c["name"].lower()), None)
        if not matched_camp:
            matched_camp = max(running, key=lambda c: (c.get("roas_7d") or 0, c.get("daily_spend") or 0))
    rec_mode = directives.get("launch_mode") or (
        str(studio_ctx.get("launch_mode")) if studio_ctx and studio_ctx.get("launch_mode") in ("existing_campaign", "new_campaign") else None
    ) or evn.get("default_mode") or "new_campaign"
    ex_starve = evn.get("existing_starvation_pct")
    if rec_mode == "existing_campaign" and matched_camp:
        place_reason = (
            f"Recommended adding into running campaign '{matched_camp['name']}' "
            f"(₹{matched_camp['daily_spend']:,}/day, {matched_camp['roas_7d']}× 7d ROAS)."
        )
    else:
        rec_mode = "new_campaign"
        place_reason = (
            f"Recommended launching a NEW campaign: in the last 24m, {ex_starve:.0f}% of ads added into existing campaigns "
            f"starved under ₹1,000 (median spend ₹{evn.get('existing_median_spend', 0):,} vs ₹{evn.get('new_median_spend', 0):,} in new campaigns)."
            if ex_starve is not None else
            "Recommended launching a NEW campaign for clean learning and guaranteed spend delivery."
        )
    placement_rec = {
        "mode": rec_mode,
        "target_campaign_id": matched_camp["campaign_id"] if (rec_mode == "existing_campaign" and matched_camp) else None,
        "target_campaign_name": matched_camp["name"] if (rec_mode == "existing_campaign" and matched_camp) else None,
        "reason": place_reason,
        "existing_starvation_pct": ex_starve,
        "existing_sustained_scale_pct": evn.get("existing_sustained_scale_pct"),
        "running_campaigns": running[:6],
    }
    losing = {x["placement"] for x in (d.get("data") or {}).get("placements_losing") or [] if x.get("proposal") == "exclude"}

    def _clean_pos(pos_list: list[str]) -> list[str]:
        kept = [p for p in pos_list if p not in losing]
        if directives.get("placement_hint") == "exclude_reels":
            kept = [p for p in kept if "reel" not in p]
        elif directives.get("placement_hint") == "reels_only":
            kept = [p for p in REELS_STORIES_POS if "reel" in p]
        elif directives.get("placement_hint") == "feeds_only":
            kept = [p for p in FEED_POS if p not in losing]
        return kept or list(pos_list)

    base_adset = dict(d.get("adset") or {})
    base_adset["preset"] = aud_preset
    if directives.get("age_min") is not None:
        base_adset["age_min"] = directives["age_min"]
    if directives.get("age_max") is not None:
        base_adset["age_max"] = directives["age_max"]
    if directives.get("gender"):
        base_adset["gender"] = directives["gender"]

    if aud_preset == "retargeting":
        ret = (d.get("audiences") or {}).get("retargeting") or []
        base_adset["include"] = [x["id"] for x in ret[:2]]
    elif aud_preset == "lookalike":
        lal = (d.get("audiences") or {}).get("lookalike") or []
        base_adset["include"] = [x["id"] for x in lal[:2]]

    # Smart grouping: Carousel keeps all cards together in one Feeds & Explore ad set; Individual groups by aspect & media type
    groups: list[dict] = []
    if resolved_ad_format == "carousel" and len(scans) >= 2:
        car_pos = _clean_pos(FEED_POS)
        grp = {
            **base_adset,
            "name": f"{aud_preset.title()} - Feeds & Explore (Carousel · {min(len(scans), 10)} cards)",
            "placements": "manual",
            "positions": car_pos,
            "aspect_group": "feed",
            "creative_indexes": list(range(len(scans))),
            "playbook_why": (
                f"{min(len(scans), 10)}-card Carousel routed to Feeds & Explore ({len(car_pos)} placements, losers excluded) "
                f"with card order locked (Meta auto-reorder OFF), targeting {base_adset.get('gender','women')} "
                f"{base_adset.get('age_min',25)}–{base_adset.get('age_max',65)} with {len(base_adset.get('exclusions') or [])} buyer exclusions."
            ),
        }
        if budget_level == "ABO":
            grp["daily_budget"] = max(500, int(round(budget / 100) * 100))
        groups.append(grp)
    else:
        buckets: dict[str, list[int]] = {}
        for idx, sc in enumerate(scans):
            aspect = sc.get("aspect") or "1:1"
            kind = sc.get("kind") or "image"
            bkey = f"reels_{kind}" if aspect == "9:16" else f"feeds_{kind}"
            buckets.setdefault(bkey, []).append(idx)

        if len(buckets) > 3:
            buckets = {
                "reels_all": [i for i, s in enumerate(scans) if s.get("aspect") == "9:16"],
                "feeds_all": [i for i, s in enumerate(scans) if s.get("aspect") != "9:16"],
            }
            buckets = {k: v for k, v in buckets.items() if v}

        per_as_budget = max(500, int(round(budget / max(1, len(buckets)) / 100) * 100))
        for bkey, idxs in buckets.items():
            is_reels = bkey.startswith("reels")
            is_catalog_batch = (bkey == "feeds_image" and len(idxs) >= 3)
            fmt_tag = "Catalog / Multi-Image" if is_catalog_batch else ("Video" if bkey.endswith("video") else "Static" if bkey.endswith("image") else "Mixed")
            pos = _clean_pos(REELS_STORIES_POS if is_reels else FEED_POS)
            grp = {
                **base_adset,
                "name": f"{aud_preset.title()} - {'Reels & Stories 9:16' if is_reels else 'Feeds & Explore'} ({fmt_tag})",
                "placements": "manual",
                "positions": pos,
                "aspect_group": "9:16" if is_reels else "feed",
                "creative_indexes": idxs,
                "playbook_why": (
                    f"{len(idxs)} catalog/multi-image feed creatives grouped together into dedicated Feeds & Explore "
                    f"placements ({len(pos)} placements, losers excluded) targeting {base_adset.get('gender','women')} "
                    f"{base_adset.get('age_min',25)}–{base_adset.get('age_max',65)} with {len(base_adset.get('exclusions') or [])} buyer exclusions."
                    if is_catalog_batch else
                    f"{'9:16 vertical' if is_reels else '4:5/1:1 feed'} {fmt_tag.lower()} creatives grouped into dedicated "
                    f"{'Reels & Stories' if is_reels else 'Feeds & Explore'} placements ({len(pos)} placements, losers excluded) "
                    f"targeting {base_adset.get('gender','women')} {base_adset.get('age_min',25)}–{base_adset.get('age_max',65)} "
                    f"with {len(base_adset.get('exclusions') or [])} buyer exclusions."
                ),
            }
            if budget_level == "ABO":
                grp["daily_budget"] = per_as_budget
            groups.append(grp)

    # 4. Generate on-brand ad copies grounded in ALL 10 Playbooks + Archetype RAG + Avoid Flops + Spoken Buyer Brief
    key = _gemini_key(root)
    ai_out = None
    opt_label = {
        "roas": "Maximize ROAS (revenue return per ad rupee)",
        "poas": "Maximize Profit Margin / POAS (net contribution profit after COGS & ad spend)",
        "gp_per_order": "Maximize Gross Profit per Order (emphasize higher-ticket / high-margin pieces, craftsmanship, gifting & bundles over cheap discounting)",
    }[optimize_for]
    if key:
        compact_scans = [
            {k: s.get(k) for k in (
                "upload", "kind", "aspect", "product", "category", "visual_archetype",
                "has_human_face", "talent", "shot_type", "body_area", "angle", "hook", "offer_visible", "visual_summary"
            ) if s.get(k) is not None}
            for s in scans[:12]
        ]
        rag_examples = [
            {
                "source": x.get("source"), "roas": x.get("roas"), "talent": x.get("talent"),
                "face_visible": x.get("face_visible"), "archetype_match": x.get("archetype_match"),
                "headline": x.get("headline", ""), "primary_text": str(x.get("primary_text") or "")[:360],
            }
            for x in rag_copies[:6]
        ]
        emoji_rule = {
            "tasteful": "Add tasteful, on-brand emojis (2–4 per primary text, 0–1 on headlines, e.g. ✨ 💛 🎁 ✅) to boost scannability without looking spammy.",
            "rich": "Use expressive, engaging emojis throughout hooks, trust bullets, and CTAs (4–7 per primary text, 1 per headline) to stop the scroll.",
            "none": "Use ZERO emojis anywhere in primary_texts, headlines, or descriptions.",
        }[emoji_style]
        sample_rule = (
            "6. SAMPLE COPY PROVIDED (HIGHEST COPY PRIORITY): Treat `sample_copy` as the anchor! "
            + (
                "Variant #1 MUST be a polished, scannable version of the exact sample copy with the requested emoji style; Variants #2..N MUST be distinct high-converting variations of that sample copy (different hooks, bullet cadence, urgency/proof emphasis) while keeping its core offer & message intact."
                if sample_mode == "preserve" else
                "Use the sample copy's core offer and product theme, then reimagine all variants using the brand's Ad Copy Playbook & top-ROAS winning structures with the requested emoji style."
            )
            if sample_copy else
            f"6. EMOJI STYLE: {emoji_rule}"
        )
        prompt = (
            f"You are an autonomous senior D2C Meta media buyer executing strictly from the brand's 11 Playbooks. Today's date is {date.today().isoformat()}.\n"
            f"PRIMARY BUSINESS OBJECTIVE: {opt_label}.\n"
            f"Generate EXACTLY {n_primary} primary_texts and {n_headlines} headlines (and {min(3, n_headlines)} descriptions).\n"
            "Return ONLY valid JSON with keys:\n"
            "- campaign_short_name: crisp 2-5 word campaign name (reflect buyer's spoken context / active promo like BFCM if relevant, NEVER include a past year or prefix/date)\n"
            "- stage: 'TOF' | 'MOF' | 'BOF'\n"
            "- primary_texts: array of objects [{label, text (on-brand structure, line breaks, trust bullets, active offers when relevant), angle, inspired_by}]\n"
            "- headlines: array of strings (<= 40 chars each, punchy, on-brand)\n"
            "- descriptions: array of strings (<= 30 chars each)\n"
            "- strategy_summary: 1 crisp sentence explaining why this structure, audience, visual-archetype copy pairing & objective give the highest chance of winning.\n"
            "STRICT RULES:\n"
            "1. HONOR THE BUYER'S SPOKEN/TYPED BRIEF ABOVE ALL (e.g. if they say BFCM, make every hook & offer angle authentically BFCM).\n"
            "2. MATCH THE CREATIVE'S VISUAL ARCHETYPE (e.g. model face portrait vs founder video vs product macro) using the Creative Visuals Playbook & archetype-matched RAG winners.\n"
            "3. EXPLICITLY AVOID the hooks/patterns listed in `avoid_past_flops`.\n"
            "4. Mirror the exact voice, formatting, trust signals, and structure of the Ad Copy Playbook & RAG examples.\n"
            "5. Never fabricate discount percentages not present in Live Promos, RAG examples, sample copy, or buyer brief.\n"
            f"{sample_rule}\n"
            f"EMOJI INSTRUCTION: {emoji_rule}"
        )
        ctx_blob = json.dumps({
            "objective": opt_label,
            "buyer_spoken_or_typed_brief": note or None,
            "sample_copy": sample_copy or None,
            "emoji_style": emoji_style,
            "sample_mode": sample_mode,
            "parsed_buyer_directives": directives["applied"],
            "creative_studio_campaign_brief": studio_ctx,
            "existing_vs_new_decision": {"mode": placement_rec["mode"], "reason": placement_rec["reason"]},
            "creatives": compact_scans,
            "playbooks": {
                "ad_copy": books.get("ad_copy", "")[:1800],
                "creative_archetypes": books.get("creative_archetypes", "")[:1200],
                "campaign_structure_and_margins": books.get("campaign_structure", "")[:900],
                "existing_vs_new_campaign": books.get("launch_placement", "")[:800],
                "demographics": books.get("demographics", "")[:700],
                "learnings_winners_vs_flops": books.get("learnings", "")[:900],
                "live_promos": books.get("live_context", "")[:900],
            },
            "archetype_matched_winning_copies_rag": rag_examples,
            "avoid_past_flops": avoid_patterns[:4],
            "extra_drive_doc": extra_copy[:1000] if extra_copy else None,
        }, ensure_ascii=False)
        ai_out = _gemini_json(key, [{"text": prompt + "\n\nCONTEXT:\n" + ctx_blob}], timeout=55, max_tokens=3200)

    if isinstance(ai_out, dict) and isinstance(ai_out.get("primary_texts"), list) and ai_out["primary_texts"]:
        short_name = str(ai_out.get("campaign_short_name") or "").strip()[:50] or (scans[0].get("product") or "Autonomous Launch")
        if str(ai_out.get("stage") or "").upper() in ("TOF", "MOF", "BOF"):
            stage = str(ai_out["stage"]).upper()
        primary_items = []
        for idx, it in enumerate(ai_out["primary_texts"][:n_primary], 1):
            txt = str(it.get("text") if isinstance(it, dict) else it).strip()[:800]
            if not txt:
                continue
            primary_items.append({
                "id": f"p{idx}",
                "label": str(it.get("label") if isinstance(it, dict) else f"Copy {idx}")[:40],
                "text": txt,
                "angle": str(it.get("angle") if isinstance(it, dict) else "")[:30],
                "inspired_by": str(it.get("inspired_by") if isinstance(it, dict) else "10 Playbooks + Archetype RAG")[:80],
                "selected": True,
            })
        def _hl_str(x) -> str:
            if isinstance(x, dict):
                return str(x.get("text") or x.get("headline") or "").strip()[:60]
            return str(x or "").strip()[:60]

        headlines = [_hl_str(x) for x in (ai_out.get("headlines") or []) if _hl_str(x)][:n_headlines]
        descriptions = [_hl_str(x)[:45] for x in (ai_out.get("descriptions") or []) if _hl_str(x)][:3]
        strat_summary = str(ai_out.get("strategy_summary") or "")
        ai_used = True
    else:
        prod = str(scans[0].get("product") or "Featured Collection").strip()[:40]
        occ = f"{directives['occasion']} " if directives.get("occasion") else ""
        short_name = re.sub(r"[^A-Za-z0-9 &/-]+", "", f"{occ}{prod}").strip()[:45] or "New Launch"
        trust_line = (site.get("trust_signals") or ["Certified quality · Easy returns"])[0][:90]
        offer_line = (site.get("offers") or [""])[0][:80]
        primary_items = []
        if sample_copy:
            em_l = "" if emoji_style == "none" else ("✨ " if emoji_style == "tasteful" else "✨💛 ")
            em_r = "" if emoji_style == "none" else (" ✨" if emoji_style == "tasteful" else " 🛍️✨")
            em_ok = "" if emoji_style == "none" else "✅ "
            base_s = sample_copy.strip()
            sample_vars = [
                ("Sample Copy (Polished)", f"{em_l}{base_s}{em_r}"),
                ("Hook-First Variation", f"{em_l}Don't miss this: {base_s}\n\n{em_ok}{trust_line}{em_r}"),
                ("Short & Punchy Variation", f"{em_l}{base_s[:180].rstrip('.')}.{em_r}\n{em_ok}{trust_line}"),
                ("Benefit + Proof Variation", f"{em_l}{offer_line + ' — ' if offer_line else ''}{base_s}\n\n{em_ok}Shop direct today.{em_r}"),
                ("Urgency + CTA Variation", f"{em_l}Ready to upgrade? {base_s}\n\n{em_ok}Limited pieces available.{em_r}"),
            ]
            for idx, (lbl, txt) in enumerate(sample_vars[:n_primary], 1):
                primary_items.append({"id": f"p{idx}", "label": lbl, "text": txt[:750], "angle": scans[0].get("angle") or "sample_variant", "inspired_by": f"Pasted sample copy ({emoji_style} emojis)", "selected": True})
        else:
            for idx, ex in enumerate(rag_copies[:n_primary], 1):
                pt = str(ex.get("primary_text") or "").strip()[:320]
                primary_items.append({
                    "id": f"p{idx}",
                    "label": f"Winner Pattern #{idx}" + (f" ({ex.get('roas')}×)" if ex.get("roas") else " (Brand Doc)"),
                    "text": pt,
                    "angle": scans[0].get("angle") or "craft_quality",
                    "inspired_by": f"RAG match ({ex.get('source')})" + (f" · {ex.get('roas')}× ROAS" if ex.get("roas") else ""),
                    "selected": True,
                })
        while len(primary_items) < n_primary:
            k_i = len(primary_items) + 1
            txt = f"{offer_line + ' — ' if offer_line else ''}Discover {short_name}. {trust_line}."
            primary_items.append({"id": f"p{k_i}", "label": f"Playbook Variant {k_i}", "text": txt, "angle": "craft_quality", "inspired_by": "Brand Playbook", "selected": True})
        rag_hls = [str(x.get("headline") or "").strip()[:40] for x in rag_copies if str(x.get("headline") or "").strip()]
        headlines = list(dict.fromkeys(rag_hls + [f"Shop {short_name}"[:40], "Handcrafted Fine Detail", "Explore New Arrivals", "Limited Edition Picks", "Shop Direct Today"]))[:n_headlines]
        descriptions = ["Free insured delivery", "Easy returns & exchange", "Certified authenticity"][:min(3, n_headlines)]
        strat_summary = f"Autonomous {stage} {budget_level} structure optimizing for {optimize_for.replace('_', ' ').upper()} across {len(groups)} format-matched ad set(s)."
        ai_used = False

    p_list = [x["text"] for x in primary_items if x.get("selected")][:5]
    h_list = headlines[:5] or [f"Shop {short_name}"[:40]]
    d_list = descriptions[:5] or ["Shop now"]

    ads = []
    trust_short = (site.get("trust_signals") or ["Free insured delivery"])[0][:30]
    cta_default = (d.get("ad") or {}).get("cta") or "SHOP_NOW"
    fallback_site_url = (d.get("ad") or {}).get("link_url") or (site.get("url") or "")

    def _resolve_card(idx: int, sc: dict) -> dict:
        spec = card_spec_by_up.get(sc["upload"]) or {}
        ov_u = str(spec.get("link_url") or creative_urls.get(sc["upload"]) or "").strip() or destination_url
        url_q = f"{sc.get('product', '')} {sc.get('category', '')} {spec.get('headline', '')} {sc.get('visual_summary', '')} {sc.get('upload', '')} {note}"
        url_info = playbooks.resolve_destination_url(root, url_q, override_url=ov_u or None)
        c_hl = str(spec.get("headline") or "").strip()[:40] or _clean_card_headline(sc, idx + 1)
        c_sub = str(spec.get("subheadline") or spec.get("description") or "").strip()[:30] or _clean_card_subheadline(sc, trust_short)
        return {
            "position": idx + 1,
            "upload": sc["upload"],
            "kind": sc.get("kind"),
            "aspect": sc.get("aspect"),
            "url": sc.get("url"),
            "role": str(spec.get("role") or _default_role_label(idx, len(scans), sc))[:32],
            "headline": c_hl,
            "description": c_sub,
            "link_url": url_info["final_url"] or fallback_site_url,
            "base_url": url_info["base_url"],
            "utm_params": url_info["utm_params"],
            "url_page_title": url_info["page_title"],
            "url_source": url_info["source"],
            "url_reason": url_info["reason"],
            "scan": {k: sc.get(k) for k in ("product", "visual_archetype", "has_human_face", "talent", "angle", "hook", "shot_type", "visual_summary", "ai")},
        }

    if resolved_ad_format == "carousel" and len(scans) >= 2:
        cards = [_resolve_card(i, sc) for i, sc in enumerate(scans[:10])]
        ads.append({
            "source": "upload",
            "format": "carousel",
            "upload": cards[0]["upload"],
            "name": f"{short_name} - Carousel ({len(cards)} cards)"[:80],
            "aspect": cards[0].get("aspect") or "1:1",
            "kind": cards[0].get("kind") or "image",
            "url": cards[0].get("url"),
            "scan": cards[0].get("scan"),
            "primary_text": p_list[0] if p_list else "",
            "headline": cards[0]["headline"],
            "description": cards[0]["description"],
            "primary_texts": p_list,
            "headlines": [c["headline"] for c in cards],
            "descriptions": [c["description"] for c in cards],
            "cta": cta_default,
            "link_url": cards[0]["link_url"],
            "base_url": cards[0]["base_url"],
            "url_page_title": cards[0]["url_page_title"],
            "url_source": cards[0]["url_source"],
            "url_reason": cards[0]["url_reason"],
            "cards": cards,
            "multi_share_optimized": False,
            "adset_indexes": [0],
        })
        # If more than 10 creatives were dropped, keep cards 11+ as individual ads so nothing is lost
        for idx, sc in enumerate(scans[10:], 10):
            cd = _resolve_card(idx, sc)
            ads.append({
                "source": "upload",
                "format": "individual",
                "upload": sc["upload"],
                "name": f"{short_name} - {sc.get('aspect', 'ad')} #{idx + 1}"[:80],
                "aspect": sc.get("aspect"),
                "kind": sc.get("kind"),
                "url": sc.get("url"),
                "scan": cd["scan"],
                "primary_text": p_list[0] if p_list else "",
                "headline": cd["headline"],
                "description": cd["description"],
                "primary_texts": p_list,
                "headlines": h_list,
                "descriptions": d_list,
                "cta": cta_default,
                "link_url": cd["link_url"],
                "base_url": cd["base_url"],
                "utm_params": cd["utm_params"],
                "url_page_title": cd["url_page_title"],
                "url_source": cd["url_source"],
                "url_reason": cd["url_reason"],
                "adset_indexes": [0],
            })
    else:
        for idx, sc in enumerate(scans):
            adset_idxs = [gi for gi, g in enumerate(groups) if idx in (g.get("creative_indexes") or [])] or [0]
            cd = _resolve_card(idx, sc)
            ads.append({
                "source": "upload",
                "format": "individual",
                "upload": sc["upload"],
                "name": f"{short_name} - {sc.get('aspect', 'ad')} #{idx + 1}"[:80],
                "aspect": sc.get("aspect"),
                "kind": sc.get("kind"),
                "url": sc.get("url"),
                "scan": cd["scan"],
                "primary_text": p_list[0] if p_list else "",
                "headline": h_list[0] if h_list else cd["headline"],
                "description": d_list[0] if d_list else cd["description"],
                "primary_texts": p_list,
                "headlines": h_list,
                "descriptions": d_list,
                "cta": cta_default,
                "link_url": cd["link_url"],
                "base_url": cd["base_url"],
                "utm_params": cd["utm_params"],
                "url_page_title": cd["url_page_title"],
                "url_source": cd["url_source"],
                "url_reason": cd["url_reason"],
                "adset_indexes": adset_idxs,
            })

    preset = launch_defaults.load(root)
    enh_off = list(preset.get("creative_enhancements", {}).get("opt_out") or [])
    # Playbook #12: Data-backed Conversion Goal (VALUE vs OFFSITE_CONVERSIONS) matched to format × audience × stage
    opt_rec = playbooks.recommend_optimization_goal(
        root, audience=aud_preset, fmt=primary_fmt, stage=stage, optimize_for=optimize_for,
    )
    req_goal = str(body.get("optimization_goal") or "").upper()
    opt_goal = (
        directives.get("optimization_goal")
        or (req_goal if req_goal in ("VALUE", "OFFSITE_CONVERSIONS") else None)
        or (str(studio_ctx.get("optimization_goal") or "").upper() if studio_ctx and str(studio_ctx.get("optimization_goal") or "").upper() in ("VALUE", "OFFSITE_CONVERSIONS") else None)
        or opt_rec["goal"]
    )
    opt_rec["goal"] = opt_goal
    opt_rec["label"] = "Maximise value of conversions" if opt_goal == "VALUE" else "Maximise number of conversions"
    draft = {
        "campaign": {
            **(d.get("campaign") or {}),
            "name": short_name,
            "stage": stage,
            "budget_level": budget_level,
            "daily_budget": budget,
            "date": date.today().strftime("%d/%m"),
            "launch_mode": placement_rec["mode"],
            "target_campaign_id": placement_rec["target_campaign_id"],
            "target_campaign_name": placement_rec["target_campaign_name"],
        },
        "adsets": groups,
        "ads": ads,
        "setup": {"optimization_goal": opt_goal},
        "autonomous": {
            "optimize_for": optimize_for,
            "optimization_goal": opt_goal,
            "n_primary": n_primary,
            "n_headlines": n_headlines,
            "buyer_brief": note,
            "directives_applied": directives["applied"],
            "studio_campaign_id": studio_ctx.get("id") if studio_ctx else None,
        },
    }
    full_name = launch.campaign_name(draft, d.get("naming") or {})
    arch_lbl = str(lead_scan.get("visual_archetype") or lead_scan.get("shot_type") or "creative").replace("_", " ").title()
    return {
        "draft": draft,
        "full_name": full_name,
        "ad_format": resolved_ad_format,
        "carousel_meta": {
            "recommended_format": (org_meta or {}).get("recommended_format") or resolved_ad_format,
            "format_reason": (org_meta or {}).get("format_reason") or "",
            "has_defined_order": bool((org_meta or {}).get("has_defined_order")),
            "order_reason": (org_meta or {}).get("order_reason") or "",
        },
        "scans": scans,
        "routing": routing,
        "primary_texts": primary_items,
        "headlines": h_list,
        "descriptions": d_list,
        "enhancements_off": enh_off,
        "directives_applied": directives["applied"],
        "placement_recommendation": placement_rec,
        "optimization_recommendation": opt_rec,
        "site_pages": [{"title": p.get("title"), "url": p.get("url")} for p in (site.get("pages") or [])[:40]],
        "utm_template": str(site.get("utm_template") or playbooks.DEFAULT_UTM_TEMPLATE),
        "avoid_patterns": avoid_patterns[:4],
        "rag_matches": [
            {
                "source": x.get("source"), "roas": x.get("roas"), "spend": x.get("spend"),
                "headline": x.get("headline", ""), "archetype_match": x.get("archetype_match") or [],
                "excerpt": str(x.get("primary_text") or "")[:140], "similarity": x.get("similarity"),
            }
            for x in rag_copies[:5]
        ],
        "rationale": {
            "summary": strat_summary,
            "launch_placement": placement_rec["reason"],
            "optimization_goal": opt_rec["reason"],
            "visual_archetype": f"{arch_lbl} ({'Face visible' if lead_scan.get('has_human_face') else 'Product / no face'} · talent: {str(lead_scan.get('talent') or 'none').replace('_', ' ')})",
            "budget": f"₹{budget:,}/day {budget_level} ({opt_label.split('(')[0].strip()})",
            "demographics": f"{str(base_adset.get('gender','women')).title()} {base_adset.get('age_min',25)}–{base_adset.get('age_max',65)} · Advantage+ Audience OFF",
            "grouping": routing.get("guidance") or f"{len(scans)} creative(s) organized into {len(groups)} ad set(s).",
            "audiences": f"{aud_preset.title()} · {len(base_adset.get('exclusions') or [])} buyer exclusions locked",
            "placements": f"Manual placements only · {len(enh_off)} Meta Advantage+ creative enhancements & translations locked OFF.",
            "buyer_brief": note or "None provided (pure playbook defaults)",
            "live_promos": (site.get("offers") or ["Evergreen brand positioning"])[0],
        },
        "ai": ai_used,
        "baseline_roas": (d.get("data") or {}).get("account", {}).get("roas"),
    }


def launch_history(root: Path, limit: int = 20) -> dict:
    """Previous launches from outputs/launch/launches.jsonl enriched with live post-launch ROAS vs account baseline."""
    root = Path(root)
    baseline_roas = None
    camp_stats: dict[str, dict] = {}
    try:
        con = api._ro(root)  # noqa: SLF001
        try:
            r = con.execute("""
                SELECT SUM(TRY_CAST(spend AS DOUBLE)) s, SUM(TRY_CAST(purchase_value AS DOUBLE)) v
                FROM main.meta_daily_insights
                WHERE level='account' AND date >= (SELECT max(date) - INTERVAL 30 DAY FROM main.meta_daily_insights WHERE level='account')
            """).fetchone()
            if r and r[0] and float(r[0]) > 0:
                baseline_roas = round(float(r[1] or 0) / float(r[0]), 2)
            df = con.execute("""
                SELECT CAST(entity_id AS VARCHAR) cid, any_value(entity_name) nm,
                       SUM(TRY_CAST(spend AS DOUBLE)) spend,
                       SUM(TRY_CAST(purchase_value AS DOUBLE)) rev,
                       SUM(TRY_CAST(purchases AS DOUBLE)) purch
                FROM main.meta_daily_insights
                WHERE level='campaign'
                GROUP BY 1
            """).df()
            for row in df.to_dict("records"):
                sp = float(row.get("spend") or 0)
                rv = float(row.get("rev") or 0)
                camp_stats[str(row["cid"])] = {
                    "spend": round(sp, 0), "revenue": round(rv, 0), "purchases": round(float(row.get("purch") or 0), 0),
                    "roas": round(rv / sp, 2) if sp > 0 else None,
                }
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        pass

    p = root / "outputs" / "launch" / "launches.jsonl"
    by_tid: dict[str, dict] = {}
    if p.exists():
        for ln in p.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            tid = rec.get("ticket_id") or secrets.token_hex(4)
            cur = by_tid.get(tid, {})
            cur.update({k: v for k, v in rec.items() if v is not None})
            by_tid[tid] = cur

    items = []
    for rec in list(by_tid.values())[::-1][:limit]:
        cid = str(rec.get("campaign_id") or "")
        st = camp_stats.get(cid) if cid else None
        roas = st.get("roas") if st else None
        delta = round(roas - baseline_roas, 2) if (roas is not None and baseline_roas is not None) else None
        items.append({
            "ticket_id": rec.get("ticket_id"),
            "at": rec.get("at"),
            "campaign_name": rec.get("campaign_name") or "Untitled launch",
            "campaign_id": cid or None,
            "status": rec.get("status"),
            "spend": st.get("spend") if st else None,
            "purchases": st.get("purchases") if st else None,
            "roas": roas,
            "baseline_roas": baseline_roas,
            "delta_vs_baseline": delta,
            "beat_baseline": (delta >= 0) if delta is not None else None,
        })
    return {"baseline_roas": baseline_roas, "items": items}


# ------------------------------------------------------------------ routes

@route_post("desk/launch/drive_import", role="owner")
def _r_drive_import(root, body, ctx):
    return drive_import(root, body)


@route_post("desk/launch/scan", role="owner")
def _r_scan(root, body, ctx):
    return scan_creatives(root, body)


@route_post("desk/launch/ideate", role="owner")
def _r_ideate(root, body, ctx):
    return ideate(root, body)


def generate_copy_from_sample(root: Path, body: dict) -> dict:
    """Fast standalone endpoint to turn a pasted sample copy into N variations + headlines with chosen emoji style."""
    from core.console import playbooks  # noqa: PLC0415
    root = Path(root)
    body = body or {}
    sample = str(body.get("sample_copy") or "").strip()[:3000]
    if not sample:
        raise ValueError("Paste a sample ad copy first.")
    n_primary = max(1, min(5, int(body.get("n_primary") or 5)))
    n_headlines = max(1, min(5, int(body.get("n_headlines") or 5)))
    emoji_style = str(body.get("emoji_style") or "tasteful").lower()
    if emoji_style not in ("tasteful", "rich", "none"):
        emoji_style = "tasteful"
    sample_mode = "reimagine" if str(body.get("sample_mode") or "preserve").lower() == "reimagine" else "preserve"
    note = str(body.get("note") or "").strip()

    pb = playbooks.compact_context_for_launch(root, f"{sample[:240]} {note}", k_rag=4)
    site = pb.get("website") or {}
    books = pb.get("playbooks") or {}
    key = _gemini_key(root)
    ai_out = None
    emoji_rule = {
        "tasteful": "Add tasteful, on-brand emojis (2–4 per primary text, 0–1 on headlines, e.g. ✨ 💛 🎁 ✅).",
        "rich": "Use expressive, scroll-stopping emojis across hooks, bullets & CTAs (4–7 per primary text, 1 per headline).",
        "none": "Use ZERO emojis anywhere.",
    }[emoji_style]
    if key:
        prompt = (
            f"You are a senior D2C Meta direct-response copywriter. Generate EXACTLY {n_primary} primary_texts and {n_headlines} headlines from the pasted sample copy.\n"
            "Return ONLY valid JSON: {\"primary_texts\": [{\"label\", \"text\", \"angle\", \"inspired_by\"}], \"headlines\": [...]}.\n"
            + (
                "Variant #1 must polish the exact sample copy with clean line breaks and the requested emojis; Variants #2..N must be distinct high-converting variations keeping the sample's core offer & message.\n"
                if sample_mode == "preserve" else
                "Reimagine the sample copy's offer & product across diverse winning angles from the brand's Ad Copy Playbook.\n"
            )
            + f"EMOJI RULE: {emoji_rule}\nHeadlines <= 40 chars each. Never fabricate unapproved discounts."
        )
        ctx_blob = json.dumps({
            "sample_copy": sample, "note": note or None,
            "ad_copy_playbook": books.get("ad_copy", "")[:1400],
            "live_promos": books.get("live_context", "")[:600],
        }, ensure_ascii=False)
        ai_out = _gemini_json(key, [{"text": prompt + "\n\nCONTEXT:\n" + ctx_blob}], timeout=45, max_tokens=2600)

    if isinstance(ai_out, dict) and isinstance(ai_out.get("primary_texts"), list) and ai_out["primary_texts"]:
        items = []
        for idx, it in enumerate(ai_out["primary_texts"][:n_primary], 1):
            txt = str(it.get("text") if isinstance(it, dict) else it).strip()[:800]
            if not txt:
                continue
            items.append({
                "id": f"p{idx}",
                "label": str(it.get("label") if isinstance(it, dict) else f"Variation {idx}")[:40],
                "text": txt,
                "angle": str(it.get("angle") if isinstance(it, dict) else "sample_variant")[:30],
                "inspired_by": str(it.get("inspired_by") if isinstance(it, dict) else f"Sample copy · {emoji_style} emojis")[:80],
                "selected": True,
            })
        def _hl_s(x) -> str:
            if isinstance(x, dict):
                return str(x.get("text") or x.get("headline") or "").strip()[:60]
            return str(x or "").strip()[:60]
        hls = [_hl_s(x) for x in (ai_out.get("headlines") or []) if _hl_s(x)][:n_headlines]
        return {"ok": True, "ai": True, "primary_texts": items, "headlines": hls}

    trust_line = (site.get("trust_signals") or ["Certified quality · Easy returns"])[0][:90]
    em_l = "" if emoji_style == "none" else ("✨ " if emoji_style == "tasteful" else "✨💛 ")
    em_r = "" if emoji_style == "none" else (" ✨" if emoji_style == "tasteful" else " 🛍️✨")
    em_ok = "" if emoji_style == "none" else "✅ "
    raw_vars = [
        ("Sample Copy (Polished)", f"{em_l}{sample}{em_r}"),
        ("Hook-First Variation", f"{em_l}Discover why buyers love this: {sample}\n\n{em_ok}{trust_line}{em_r}"),
        ("Short & Punchy", f"{em_l}{sample[:180].rstrip('.')}.{em_r}\n{em_ok}{trust_line}"),
        ("Social Proof Variation", f"{em_l}{sample}\n\n{em_ok}{trust_line} · Shop direct today.{em_r}"),
        ("Direct Offer Variation", f"{em_l}Limited-time pick — {sample}{em_r}"),
    ]
    items = [{"id": f"p{i}", "label": lbl, "text": txt[:750], "angle": "sample_variant", "inspired_by": f"Sample copy · {emoji_style} emojis", "selected": True}
             for i, (lbl, txt) in enumerate(raw_vars[:n_primary], 1)]
    hl_em = "" if emoji_style == "none" else " ✨"
    hls = [f"Shop Now{hl_em}", f"Handcrafted Fine Detail{hl_em}", f"Limited-Time Offer{hl_em}", f"Certified Purity{hl_em}", f"Explore the Collection{hl_em}"][:n_headlines]
    return {"ok": True, "ai": False, "primary_texts": items, "headlines": hls}


@route_post("desk/launch/organize", role="owner")
def _r_organize(root, body, ctx):
    return organize_creatives(root, body)


@route_post("desk/launch/autonomous", role="owner")
def _r_autonomous(root, body, ctx):
    return autonomous_plan(root, body)


@route_post("desk/launch/copy_variants", role="owner")
def _r_copy_variants(root, body, ctx):
    return generate_copy_from_sample(root, body)


@route_post("desk/launch/transcribe", role="owner")
def _r_transcribe(root, body, ctx):
    return transcribe_audio(root, body)


@route_get("desk/launch/history")
def _r_history(root, q, ctx):
    return launch_history(root)


_r_history.nocache = True


@route_post("desk/launch/publish", role="owner", write=True)
def _r_publish(root, body, ctx):
    return publish_campaign(root, body, by=ctx["by"])


@route_get("desk/launch/autonomy")
def _r_autonomy_get(root, q, ctx):
    return get_autonomy(root)


_r_autonomy_get.nocache = True


@route_post("desk/launch/autonomy", role="owner")
def _r_autonomy_set(root, body, ctx):
    return set_autonomy(root, body, by=ctx["by"])
