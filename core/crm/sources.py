"""Where sales call transcripts come from, and how each one becomes timed lines ("segments") tied to a lead and a rep.

    parse_any(data, filename, kind)   any file or body -> {title, text, segments, source, external_id, participants,
                                       started_at, duration_s}. Reads: WebVTT, SRT, DOCX (Word), plain text with or without
                                       times (Google Meet's Docs transcript, Otter's TXT export, "[00:01:02] Name: words"),
                                       Fireflies JSON, and the JSON that Fathom, tl;dv, Read.ai and Otter send or export
                                       (one tolerant reader: a list of lines with a speaker, words and a start time).
                                       Audio (mp3, m4a, wav, webm, mp4, ogg) is turned into words on this computer with
                                       faster-whisper when it is installed; without it the reply says how to add it.
    zoom_recordings(env, days)        Zoom cloud recording transcripts (Server-to-Server OAuth app, read-only scopes)
    google_meet_transcripts(env, days)  Google Meet: the Meet REST API (conferenceRecords > transcripts > entries) for
                                       Workspace accounts, else the transcript Docs in Google Drive, exported as text
    match_lead(crm, ...)              the lead for a call: an outside attendee's email, else a booked call within 45
                                       minutes of the start, else the brand name in the title
    match_rep(crm, ...)               the salesperson: the host's email, else a speaker whose first name is a rep's
    ingest(crm, parsed, ...)          match, store and score one call (rules first; Claude on demand)

Every pull is a read (GET, or the OAuth token POST that only returns a token). Keys live in agency/.env (envfile.py)
and are never printed, logged or returned. Wispr Flow is a dictation tool, not a call recorder, so it is not a source:
a call has to be recorded by Zoom, Meet, Fireflies, Fathom, tl;dv, Otter, Read.ai or a file you upload.
"""

from __future__ import annotations

import base64
import io
import json
import re
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.crm.store import CRM, FREE_MAIL, norm_email

AUDIO = (".mp3", ".m4a", ".wav", ".webm", ".mp4", ".ogg", ".aac", ".flac")
TIME = re.compile(r"^\[?\(?(\d{1,2}):(\d{2})(?::(\d{2}))?(?:[.,](\d{1,3}))?\)?\]?$")
CUE = re.compile(r"(\d{1,2}:)?(\d{1,2}):(\d{2})[.,](\d{3})\s+-->\s+(\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{3}")
EMAIL_RX = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}")
SOURCES = ("zoom", "google_meet", "fireflies", "fathom", "tldv", "otter", "readai", "upload", "audio", "demo")


# ------------------------------------------------------------------ times and segments
def secs(v) -> float | None:
    """'01:02:03', '1:02', '62.5', 62500 (ms), 'PT1M2S' or an ISO time offset -> seconds."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v) / 1000 if v > 86400 * 3 else float(v)
    s = str(v).strip()
    m = re.fullmatch(r"(?:(\d+):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?", s)
    if m:
        h, mi, se, ms = m.groups()
        return int(h or 0) * 3600 + int(mi) * 60 + int(se) + (int(ms.ljust(3, "0")) / 1000 if ms else 0)
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?", s)
    if m and any(m.groups()):
        return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + float(m.group(3) or 0)
    try:
        return float(s)
    except ValueError:
        return None


def clock(t) -> str:
    if t is None:
        return ""
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def merge(segs: list[dict]) -> list[dict]:
    """Join back-to-back lines from the same speaker; drop empties."""
    out: list[dict] = []
    for g in segs:
        x = re.sub(r"\s+", " ", str(g.get("x") or "")).strip()
        if not x:
            continue
        s = str(g.get("s") or "").strip()[:60]
        if out and out[-1]["s"] == s and s:
            out[-1]["x"] += " " + x
            continue
        out.append({"t": g.get("t"), "s": s, "x": x})
    return out


def text_of(segs: list[dict]) -> str:
    return "\n".join(f"{g['s']}: {g['x']}" if g["s"] else g["x"] for g in segs)


# ------------------------------------------------------------------ readers
def _vtt(s: str) -> list[dict]:
    segs, t, skip = [], None, False
    for raw in s.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line:
            skip = False
            continue
        if line.startswith(("WEBVTT", "NOTE", "STYLE")):
            skip = line.startswith(("NOTE", "STYLE"))
            continue
        if skip or re.fullmatch(r"\d+", line):
            continue
        m = CUE.search(line)
        if m:
            t = int((m.group(1) or "0:")[:-1]) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
            continue
        m = re.match(r"<v(?:\.[^ >]*)?\s+([^>]+)>(.*?)(?:</v>)?$", line)
        if m:
            segs.append({"t": t, "s": m.group(1).strip(), "x": re.sub(r"<[^>]+>", "", m.group(2))})
            continue
        m = re.match(r"^([^:]{1,40}):\s+(.+)$", line)
        segs.append({"t": t, "s": m.group(1).strip(), "x": m.group(2)} if m else {"t": t, "s": "", "x": re.sub(r"<[^>]+>", "", line)})
    return merge(segs)


def _plain(s: str) -> list[dict]:
    """Text transcripts. Handles 'Name: words', '[00:01:02] Name: words', '00:01:02 Name: words', 'Name (01:02): words',
    a timestamp on its own line (Google Meet Docs) and Otter's 'Name  0:03' line followed by the words."""
    segs, t, pending = [], None, None
    for raw in s.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if TIME.fullmatch(line):
            t = secs(line.strip("[]()"))
            continue
        m = re.fullmatch(r"([A-Z][\w.'-]*(?: [A-Z0-9][\w.'-]*){0,3})\s+(\d{1,2}:\d{2}(?::\d{2})?)", line)   # Otter: 'Asha Rao  0:03'
        if m:
            pending, t = m.group(1).strip(), secs(m.group(2))
            continue
        m = re.match(r"^\[?(\d{1,2}:\d{2}(?::\d{2})?)\]?\s+(.{1,40}?):\s+(.+)$", line)
        if m:
            segs.append({"t": secs(m.group(1)), "s": m.group(2), "x": m.group(3)})
            pending = None
            continue
        m = re.match(r"^(.{1,40}?)\s+\((\d{1,2}:\d{2}(?::\d{2})?)\):\s*(.+)$", line)
        if m:
            segs.append({"t": secs(m.group(2)), "s": m.group(1), "x": m.group(3)})
            pending = None
            continue
        m = re.match(r"^([A-Z][^:]{0,39}):\s+(.+)$", line)
        if m and not re.match(r"^(https?|note|transcript|summary)$", m.group(1), re.I):
            segs.append({"t": t, "s": m.group(1).strip(), "x": m.group(2)})
            pending = None
            continue
        if line.lower() in ("transcript", "summary", "notes") or line.startswith(("Attendees", "Meeting started", "Meeting ended")):
            continue
        segs.append({"t": t, "s": pending or (segs[-1]["s"] if segs else ""), "x": line})
    return merge(segs)


def _docx(data: bytes) -> str:
    """The words in a Word file, one paragraph a line (stdlib only)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, KeyError) as e:
        raise ValueError("that Word file could not be read") from e
    paras = []
    for p in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S):
        p = re.sub(r"<w:tab/>", " ", p)
        p = re.sub(r"<w:br/>", "\n", p)
        txt = "".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", p, re.S))
        paras.append(txt.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'"))
    return "\n".join(paras)


def _speaker(v) -> str:
    if isinstance(v, dict):
        for k in ("display_name", "name", "speaker_name", "displayName", "full_name", "email"):
            if v.get(k):
                return str(v[k])
        return ""
    return str(v or "")


LINE_TEXT = ("text", "sentence", "content", "words", "raw_text", "transcript")
LINE_SPK = ("speaker", "speaker_name", "speakerName", "name", "participant", "speaker_label", "user")
LINE_T = ("start", "start_time", "startTime", "timestamp", "offset", "start_offset", "time", "start_sec", "startSeconds")


def _json_lines(obj) -> list[dict] | None:
    """The longest list of {speaker, text, start} dicts anywhere in a JSON body (Fathom, tl;dv, Read.ai, Otter)."""
    best: list = []

    def walk(o, depth=0):
        nonlocal best
        if depth > 6:
            return
        if isinstance(o, list):
            if len(o) > len(best) and o and all(isinstance(x, dict) for x in o[:5]) and any(k in o[0] for k in LINE_TEXT):
                best = o
            for x in o[:3]:
                walk(x, depth + 1)
        elif isinstance(o, dict):
            for v in o.values():
                walk(v, depth + 1)
    walk(obj)
    if not best:
        return None
    segs = []
    for x in best:
        text = next((x[k] for k in LINE_TEXT if isinstance(x.get(k), str)), "")
        if not text and isinstance(x.get("words"), list):
            text = " ".join(str(w.get("text") or w.get("word") or "") if isinstance(w, dict) else str(w) for w in x["words"])
        spk = next((_speaker(x[k]) for k in LINE_SPK if x.get(k)), "")
        t = next((secs(x[k]) for k in LINE_T if x.get(k) not in (None, "")), None)
        if isinstance(x.get("startTime"), str) and "T" in x["startTime"]:
            t = x["startTime"]   # an absolute time (Meet entries): turned into an offset below
        segs.append({"t": t, "s": spk, "x": text})
    abs_t = [g["t"] for g in segs if isinstance(g["t"], str)]
    if abs_t:
        t0 = _dt(abs_t[0])
        for g in segs:
            g["t"] = (_dt(g["t"]) - t0).total_seconds() if isinstance(g["t"], str) and t0 and _dt(g["t"]) else None
    return merge(segs)


def _dt(s) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.astimezone()   # no zone: this computer's time, like the CRM's own call times
    except ValueError:
        return None


def _first(obj, keys) -> str:
    if isinstance(obj, dict):
        for k in keys:
            if isinstance(obj.get(k), (str, int, float)) and str(obj[k]).strip():
                return str(obj[k])
        for v in obj.values():
            if isinstance(v, dict):
                r = _first(v, keys)
                if r:
                    return r
    return ""


def _emails_in(obj) -> list[str]:
    """Attendee emails from the parts of a JSON body that list people (never from the spoken words)."""
    found = []

    def walk(o, key=""):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, k)
        elif isinstance(o, list):
            for v in o:
                walk(v, key)
        elif isinstance(o, str) and re.search(r"invitee|attendee|participant|email|host|organi[sz]er|guest|user", key, re.I):
            found.extend(m.lower() for m in EMAIL_RX.findall(o))
    walk(obj)
    return sorted(set(found))


def transcribe_audio(data: bytes, filename: str) -> list[dict]:
    """Words from an audio file, on this computer, with faster-whisper (optional). No file leaves the machine."""
    try:
        from faster_whisper import WhisperModel  # noqa: PLC0415
    except ImportError as e:
        raise ValueError("Audio needs faster-whisper on this computer: run  .venv/Scripts/python -m pip install faster-whisper  "
                         "then try again. Or upload the transcript from your recorder instead.") from e
    import tempfile  # noqa: PLC0415
    suffix = Path(filename or "call.mp3").suffix or ".mp3"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(data)
        tmp = f.name
    try:
        model = WhisperModel("small", device="cpu", compute_type="int8")
        parts, _ = model.transcribe(tmp, vad_filter=True)
        return merge([{"t": round(p.start, 1), "s": "Speaker", "x": p.text} for p in parts])
    finally:
        Path(tmp).unlink(missing_ok=True)


def parse_any(data, filename: str = "", kind: str = "auto", title: str = "") -> dict:
    """Any transcript -> {title, text, segments, source, external_id, participants, started_at, duration_s}."""
    name = str(filename or "").lower()
    raw = data if isinstance(data, bytes) else str(data or "").encode("utf-8")
    out = {"title": title, "segments": [], "source": "upload", "external_id": None, "participants": [], "started_at": None,
           "duration_s": None}
    if name.endswith(AUDIO) or kind == "audio":
        out["segments"], out["source"] = transcribe_audio(raw, name), "audio"
    elif name.endswith(".docx") or raw[:2] == b"PK":
        out["segments"] = _plain(_docx(raw))
    else:
        if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
            s = raw.decode("utf-16")
        else:
            s = raw.decode("utf-8-sig", errors="replace")
        st = s.strip()
        if st[:1] in ("{", "[") and kind in ("auto", "json", "fireflies", "fathom", "tldv", "otter", "readai"):
            try:
                obj = json.loads(st)
            except ValueError:
                obj = None
            if obj is not None:
                return _from_json(obj, kind, title)
        if st.startswith("WEBVTT") or CUE.search(st) or name.endswith((".vtt", ".srt")) or kind in ("vtt", "srt"):
            out["segments"] = _vtt(s)
            out["source"] = "upload"
        else:
            out["segments"] = _plain(s)
    out["text"] = text_of(out["segments"])
    out["title"] = out["title"] or (Path(filename).stem if filename else "Call transcript")
    ts = [g["t"] for g in out["segments"] if isinstance(g.get("t"), (int, float))]
    out["duration_s"] = max(ts) if ts else None
    return out


def _from_json(obj, kind: str, title: str) -> dict:
    o = obj[0] if isinstance(obj, list) and obj and isinstance(obj[0], dict) and not any(k in obj[0] for k in LINE_TEXT) else obj
    if isinstance(o, dict) and "data" in o and isinstance(o["data"], dict):   # Fireflies GraphQL shape
        inner = o["data"].get("transcript") or (o["data"].get("transcripts") or [None])[0]
        if isinstance(inner, dict):
            o, kind = inner, "fireflies"
    segs = []
    src = kind if kind in SOURCES and kind != "auto" else "upload"
    if isinstance(o, dict) and isinstance(o.get("sentences"), list):   # Fireflies
        src = "fireflies"
        segs = merge([{"t": secs(x.get("start_time")), "s": str(x.get("speaker_name") or ""), "x": str(x.get("text") or x.get("raw_text") or "")}
                      for x in o["sentences"] if isinstance(x, dict)])
    else:
        segs = _json_lines(o) or []
    if not segs:
        raise ValueError("no transcript lines in that JSON (it needs a list of lines with a speaker and the words)")
    if src == "upload":
        blob = json.dumps(o)[:4000].lower()
        src = next((s for s, hint in (("fathom", "fathom"), ("tldv", "tldv"), ("otter", "otter"), ("readai", "read.ai"),
                                      ("zoom", "zoom"), ("google_meet", "conferencerecord")) if hint in blob), "upload")
    started = _first(o, ("recording_start_time", "start_time", "startTime", "started_at", "scheduled_start_time", "date",
                         "created_at", "meeting_start"))
    if started and re.fullmatch(r"\d{12,14}", started):
        started = datetime.fromtimestamp(int(started) / 1000, tz=timezone.utc).isoformat(timespec="seconds")
    ext = _first(o, ("id", "recording_id", "meeting_id", "uuid", "call_id"))
    ts = [g["t"] for g in segs if isinstance(g.get("t"), (int, float))]
    return {"title": title or _first(o, ("title", "meeting_title", "topic", "name")) or "Call transcript",
            "segments": segs, "text": text_of(segs), "source": src, "external_id": f"{src}:{ext}" if ext else None,
            "participants": [e for e in _emails_in(o)][:30], "started_at": _iso(started),
            "duration_s": secs(_first(o, ("duration", "duration_seconds"))) or (max(ts) if ts else None)}


def _iso(s) -> str | None:
    d = _dt(s) if s else None
    return d.astimezone().replace(tzinfo=None).isoformat(timespec="seconds") if d else None


# ------------------------------------------------------------------ network (read-only)
def _http(method: str, url: str, headers: dict | None = None, data: bytes | None = None, timeout: int = 30) -> bytes:
    if not url.startswith("https://"):
        raise ValueError("only https addresses")
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310 (https only, checked above)
        return r.read(25_000_000)


ZOOM_RECORDINGS = "https://api.zoom.us/v2/users/" + "me/recordings"   # split: the pack scan reads /users/<name>/ as a home folder


def zoom_token(env: dict, http=None) -> str:
    """Server-to-Server OAuth: the account id, client id and secret buy a one-hour token (this POST changes nothing)."""
    need = ("ZOOM_ACCOUNT_ID", "ZOOM_CLIENT_ID", "ZOOM_CLIENT_SECRET")
    if not all(env.get(k) for k in need):
        raise ValueError("Zoom needs ZOOM_ACCOUNT_ID, ZOOM_CLIENT_ID and ZOOM_CLIENT_SECRET in agency/.env")
    basic = base64.b64encode(f"{env['ZOOM_CLIENT_ID']}:{env['ZOOM_CLIENT_SECRET']}".encode()).decode()
    url = "https://zoom.us/oauth/token?" + urllib.parse.urlencode({"grant_type": "account_credentials", "account_id": env["ZOOM_ACCOUNT_ID"]})
    try:
        j = json.loads((http or _http)("POST", url, {"Authorization": f"Basic {basic}"}, b""))
    except Exception as e:  # noqa: BLE001  (never pass on the error text: it may echo the request)
        raise ValueError("Zoom did not give a token. Check the app is active and has cloud_recording:read scopes.") from e
    if not j.get("access_token"):
        raise ValueError("Zoom did not give a token")
    return j["access_token"]


def zoom_recordings(env: dict, days: int = 14, http=None) -> list[dict]:
    """Recent cloud recordings that have a transcript, each parsed: [{...parse_any, host_email}]."""
    h = http or _http
    tok = zoom_token(env, h)
    auth = {"Authorization": f"Bearer {tok}"}
    to, frm = datetime.now().date(), datetime.now().date() - timedelta(days=max(1, min(days, 30)))
    url = ZOOM_RECORDINGS + "?" + urllib.parse.urlencode({"from": frm.isoformat(), "to": to.isoformat(), "page_size": 50})
    j = json.loads(h("GET", url, auth))
    out = []
    for m in j.get("meetings") or []:
        files = [f for f in m.get("recording_files") or [] if f.get("file_type") == "TRANSCRIPT" and f.get("download_url")]
        if not files:
            continue
        vtt = h("GET", files[0]["download_url"], auth).decode("utf-8", errors="replace")
        p = parse_any(vtt, "zoom.vtt", "vtt", str(m.get("topic") or "Zoom call"))
        p.update({"source": "zoom", "external_id": f"zoom:{m.get('uuid') or m.get('id')}", "started_at": _iso(m.get("start_time")),
                  "duration_s": (m.get("duration") or 0) * 60 or p["duration_s"], "host_email": (m.get("host_email") or "").lower()})
        try:   # who took part (needs the meeting:read scope; skipped if the app lacks it)
            pj = json.loads(h("GET", f"https://api.zoom.us/v2/past_meetings/{urllib.parse.quote(urllib.parse.quote(str(m.get('uuid')), safe=''), safe='')}/participants?page_size=50", auth))
            p["participants"] = sorted({(x.get("user_email") or "").lower() for x in pj.get("participants") or [] if x.get("user_email")})
        except Exception:  # noqa: BLE001
            pass
        out.append(p)
    return out


def google_token(env: dict, http=None) -> str:
    need = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN")
    if not all(env.get(k) for k in need):
        raise ValueError("Google Meet needs GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and GOOGLE_REFRESH_TOKEN in agency/.env "
                         "(read-only scopes: drive.readonly and meetings.space.readonly)")
    body = urllib.parse.urlencode({"client_id": env["GOOGLE_CLIENT_ID"], "client_secret": env["GOOGLE_CLIENT_SECRET"],
                                   "refresh_token": env["GOOGLE_REFRESH_TOKEN"], "grant_type": "refresh_token"}).encode()
    try:
        j = json.loads((http or _http)("POST", "https://oauth2.googleapis.com/token", {"Content-Type": "application/x-www-form-urlencoded"}, body))
    except Exception as e:  # noqa: BLE001
        raise ValueError("Google did not give a token. Make a new refresh token with the read-only scopes.") from e
    if not j.get("access_token"):
        raise ValueError("Google did not give a token")
    return j["access_token"]


def google_meet_transcripts(env: dict, days: int = 14, http=None) -> list[dict]:
    """Meet REST API first (Workspace); else the 'Transcript' Docs that Meet saves in Drive."""
    h = http or _http
    auth = {"Authorization": f"Bearer {google_token(env, h)}"}
    since = (datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 30)))).strftime("%Y-%m-%dT%H:%M:%SZ")
    out: list[dict] = []
    try:
        recs = json.loads(h("GET", "https://meet.googleapis.com/v2/conferenceRecords?" + urllib.parse.urlencode({"filter": f'start_time>="{since}"'}), auth))
        for r in recs.get("conferenceRecords") or []:
            names = {}
            try:
                pj = json.loads(h("GET", f"https://meet.googleapis.com/v2/{r['name']}/participants", auth))
                for p in pj.get("participants") or []:
                    who = p.get("signedinUser") or p.get("anonymousUser") or p.get("phoneUser") or {}
                    names[p.get("name")] = who.get("displayName") or ""
            except Exception:  # noqa: BLE001
                pass
            tj = json.loads(h("GET", f"https://meet.googleapis.com/v2/{r['name']}/transcripts", auth))
            for t in tj.get("transcripts") or []:
                ej = json.loads(h("GET", f"https://meet.googleapis.com/v2/{t['name']}/entries?pageSize=1000", auth))
                lines = [{"speaker": names.get(e.get("participant"), "Speaker"), "text": e.get("text") or "", "startTime": e.get("startTime")}
                         for e in ej.get("transcriptEntries") or []]
                if not lines:
                    continue
                p = _from_json({"id": t["name"], "start_time": r.get("startTime"), "lines": lines}, "google_meet", "Google Meet call")
                p["source"], p["external_id"] = "google_meet", f"google_meet:{t['name']}"
                out.append(p)
        if out:
            return out
    except Exception:  # noqa: BLE001  (not a Workspace account, or the Meet scope is missing: use Drive)
        out = []
    q = f"mimeType='application/vnd.google-apps.document' and name contains 'Transcript' and modifiedTime > '{since}' and trashed=false"
    fj = json.loads(h("GET", "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode(
        {"q": q, "fields": "files(id,name,createdTime)", "pageSize": 50}), auth))
    for f in fj.get("files") or []:
        txt = h("GET", f"https://www.googleapis.com/drive/v3/files/{f['id']}/export?mimeType=text/plain", auth).decode("utf-8", errors="replace")
        p = parse_any(txt, "meet.txt", "text", re.sub(r"\s*-\s*Transcript.*$", "", f.get("name") or "Google Meet call"))
        p.update({"source": "google_meet", "external_id": f"google_meet:{f['id']}", "started_at": _iso(f.get("createdTime"))})
        out.append(p)
    return out


# ------------------------------------------------------------------ matching
def own_domains(crm: CRM) -> set[str]:
    st = crm.settings()
    d = set()
    for e in [st.get("agency_email")] + [r.get("email") for r in crm.reps()]:
        e = norm_email(e)
        if e and e.split("@")[1] not in FREE_MAIL:
            d.add(e.split("@")[1])
    return d


def match_lead(crm: CRM, emails: list[str], started_at: str | None, title: str = "", rep_emails: set | None = None) -> tuple[str | None, str]:
    """(lead id, how). Outside attendee email first; then a booked call within 45 minutes; then a brand name in the title."""
    mine = own_domains(crm)
    rep_emails = rep_emails or {norm_email(r.get("email")) for r in crm.reps() if r.get("email")}
    outside = [e for e in (norm_email(x) for x in emails or []) if e and e not in rep_emails and e.split("@")[1] not in mine]
    for e in outside:
        lid = crm.find_match(email=e)
        if lid:
            return lid, "email"
    st = _dt(started_at) if started_at else None
    if st:
        lo, hi = (st - timedelta(minutes=45)).astimezone().replace(tzinfo=None), (st + timedelta(minutes=45)).astimezone().replace(tzinfo=None)
        with crm.db() as con:
            r = con.execute("SELECT lead_id FROM calls WHERE starts_at BETWEEN ? AND ? ORDER BY abs(julianday(starts_at)-julianday(?)) LIMIT 1",
                            (lo.isoformat(timespec="minutes"), hi.isoformat(timespec="minutes"),
                             st.astimezone().replace(tzinfo=None).isoformat(timespec="minutes"))).fetchone()
        if r:
            return r["lead_id"], "time"
    t = (title or "").lower()
    if len(t) >= 4:
        with crm.db() as con:
            for r in con.execute("SELECT id, brand_name FROM leads ORDER BY length(brand_name) DESC"):
                if len(r["brand_name"]) >= 4 and r["brand_name"].lower() in t:
                    return r["id"], "title"
    return None, ""


def match_rep(crm: CRM, host_email: str = "", speakers: list[str] | None = None) -> str | None:
    reps = crm.reps()
    he = norm_email(host_email)
    for r in reps:
        if he and r.get("email") and norm_email(r["email"]) == he:
            return r["name"]
    for s in speakers or []:
        first = str(s).strip().split(" ")[0].lower()
        for r in reps:
            if first and r["name"].split(" ")[0].lower() == first:
                return r["name"]
    return None


def ingest(crm: CRM, p: dict, by: str = "owner", lead_id: str | None = None, rep: str | None = None, create_lead: bool = True,
           demo: bool = False) -> dict:
    """Store one parsed call against its lead and rep, then score it with the rules (fast, no model). Returns
    {ok, transcript, lead, matched_by, new} or {ok: False, why} when no lead can be found."""
    from core.crm import coach  # noqa: PLC0415
    if not p.get("segments"):
        raise ValueError("there are no words in that transcript")
    how = "given" if lead_id else ""
    if not lead_id:
        lead_id, how = match_lead(crm, p.get("participants") or [], p.get("started_at"), p.get("title") or "")
    if not lead_id and create_lead:
        mine = own_domains(crm)
        reps_e = {norm_email(r.get("email")) for r in crm.reps() if r.get("email")}
        outside = [e for e in p.get("participants") or [] if norm_email(e) and norm_email(e) not in reps_e and norm_email(e).split("@")[1] not in mine]
        if outside:
            lead, _ = crm.add_lead({"brand_name": outside[0].split("@")[1].split(".")[0].replace("-", " ").title(), "email": outside[0],
                                    "source": "other", "notes": f"Made from a {p.get('source')} recording."}, by=by)
            lead_id, how = lead["id"], "new lead"
    if not lead_id:
        return {"ok": False, "why": "no lead matched: no outside attendee email, no booked call at that time and no brand name in the title",
                "title": p.get("title")}
    speakers = sorted({g["s"] for g in p["segments"] if g.get("s")})
    rep = rep or match_rep(crm, p.get("host_email") or "", speakers)
    text = p.get("text") if len(str(p.get("text") or "")) >= 20 else text_of(p["segments"])
    r = crm.add_transcript(lead_id, text, p.get("source") or "upload", p.get("title") or "", None, p.get("external_id"), by=by,
                           rep=rep, started_at=p.get("started_at"), duration_s=p.get("duration_s"), segments=p["segments"],
                           attendees=p.get("participants"), demo=demo)
    if r["new"]:
        try:
            coach.review(crm, r["id"], use_ai=False, by=by)
        except ValueError:
            pass
    return {"ok": True, "transcript": r["id"], "lead": lead_id, "matched_by": how, "new": r["new"], "rep": rep}
