"""Skills library (#library): e-commerce skills, prompts, agents and workflows a team can read, download and install.

What ships lives in core/library (catalog.json, skills/, prompts/, agents/, workflows/; made for this app, see its README).
A person can also add folders of their own skills from this computer. Those files stay where they are: the app keeps only
the folder paths and an index in ~/.claude/ai-blocks/, and copies a skill when someone installs it. Nothing from those
folders goes into the pack, the app build or Git.

    GET  /api/desk/library                 {groups, cats, items, start, folders, claude}; each item has `installed`
    GET  /api/desk/library/file?id=        {id, text}: the skill, prompt, agent or workflow file itself
    GET  /api/desk/library/zip?id=         a .zip with the item's folder, to upload to Claude on the web or share
    POST /api/desk/library/install {id}    owner: copy it into this computer's Claude folder
    POST /api/desk/library/remove  {id}    owner: take it out again (only a copy this library installed)
    POST /api/desk/library/folder {path, on}   owner: add or drop a folder of your own skills, then read it

Where an item goes (CLAUDE_CONFIG_DIR, else ~/.claude): a skill or workflow to skills/<id>/, an agent to agents/<id>.md
with its skills in ai-blocks/agents/<id>/skills/, a prompt to commands/<id>.md.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import threading
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from core.console.desk_routes import get, post

LIB = Path(__file__).resolve().parents[1] / "library"
MARK = ".ai-blocks-library.json"
MAX_SKILL_MB = 80
SKIP_DIRS = {"node_modules", ".git", "__MACOSX", ".venv", "dist"}
SLUG = re.compile(r"[^a-z0-9-]+")
_lock = threading.RLock()
_cache: dict = {"mtime": None, "catalog": None}

# Words in a skill's name or description that say which shelf it belongs on, most specific first.
GUESS = (
    ("video-editing", ("caption", "edit footage", "cut raw", "video edit", "montage")),
    ("video-ads", ("video", "ugc", "podcast", "storyboard", "animation", "reel")),
    ("photo-shoots", ("photo", "shoot", "lookbook")),
    ("email-sms", ("email", "klaviyo", "sms", "whatsapp")),
    ("google-ads", ("google ads", "pmax", "shopping ads")),
    ("landing-pages", ("landing page", "advertorial", "product page", "pdp", "listicle")),
    ("cro", ("cro", "conversion rate", "a/b test", "heatmap")),
    ("store", ("shopify", "liquid", "theme")),
    ("seo-ai", ("seo", "keyword", "search console")),
    ("image-ads", ("static", "image ad", "carousel", "banner")),
    ("copy-hooks", ("hook", "headline", "copy", "script")),
    ("brand-brain", ("brand",)),
    ("meta-ads", ("meta ads", "facebook", "campaign", "ad account")),
    ("profit-reports", ("report", "profit", "cohort", "roas")),
)


def claude_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def home() -> Path:
    return claude_dir() / "ai-blocks"


def catalog() -> dict:
    f = LIB / "catalog.json"
    m = f.stat().st_mtime_ns
    with _lock:
        if _cache["mtime"] != m:
            _cache.update(mtime=m, catalog=json.loads(f.read_text(encoding="utf-8")))
        return _cache["catalog"]


def _read_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


# ---------------------------------------------------------------- your own folders
def front_matter(text: str) -> dict:
    m = re.match(r"\ufeff?---\s*\n(.*?)\n---", text, re.S)
    out: dict[str, str] = {}
    key = None
    for ln in (m.group(1).splitlines() if m else []):
        a = re.match(r"^([A-Za-z_-]+):\s*(.*)$", ln)
        if a:
            key = a.group(1).lower()
            out[key] = a.group(2).strip(" >|\"'")
        elif key and ln.startswith((" ", "\t")):
            out[key] = (out[key] + " " + ln.strip()).strip()
    return out


def _find(folder: Path) -> list[Path]:
    found = []
    for base, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        if "SKILL.md" in files:
            found.append(Path(base))
            dirs[:] = []   # a skill's own folder holds its files, not more skills
    return found


def scan(folders: list[str]) -> list[dict]:
    """Every skill in these folders, once each: [{name, path, desc}]."""
    seen: dict[str, dict] = {}
    for raw in folders:
        folder = Path(raw)
        if not folder.is_dir():
            continue
        for d in sorted(_find(folder), key=lambda p: (len(p.parts), str(p))):
            fm = front_matter((d / "SKILL.md").read_text(encoding="utf-8", errors="replace"))
            name = SLUG.sub("-", (fm.get("name") or d.name).lower()).strip("-")
            if name and name not in seen:
                seen[name] = {"name": name, "path": str(d), "desc": fm.get("description", "")[:600]}
    return list(seen.values())


def _guess_cat(text: str) -> str:
    low = text.lower()
    return next((c for c, words in GUESS if any(w in low for w in words)), "creative-strategy")


def _first_sentence(text: str, n: int = 220) -> str:
    t = re.sub(r"\s+", " ", text).strip(" -").replace("\u2014", ", ").replace(" ,", ",")
    cut = re.split(r"(?<=[.!?])\s", t)[0]
    return cut if len(cut) <= n else cut[:n].rsplit(" ", 1)[0] + "."


def own_items() -> list[dict]:
    """The person's own skills as library items. Notes (library_notes.json, written on this computer) give a skill a
    clear title and description; without one the skill's own first sentence is used."""
    st = _read_json(home() / "library.json", {})
    notes = {n["name"]: n for n in _read_json(home() / "library_notes.json", []) if isinstance(n, dict) and n.get("name")}
    cats = catalog()["cats"]
    out = []
    for s in st.get("index") or []:
        n = notes.get(s["name"], {})
        if n.get("hide") or n.get("dup_of"):
            continue
        cat = n.get("cat") if n.get("cat") in cats else _guess_cat(s["name"] + " " + s["desc"])
        out.append({
            "id": "own-" + s["name"], "type": "prompt" if n.get("type") == "prompt" else "skill", "cat": cat, "own": True,
            "title": n.get("title") or s["name"].replace("-", " ").capitalize(), "what": n.get("what") or _first_sentence(s["desc"]) or "A skill from your own folder.",
            "need": n.get("need") or [], "get": n.get("get") or [], "ask": n.get("ask") or "", "who": n.get("who") or cats[cat]["who"],
            "tools": n.get("tools") or [], "rules": n.get("type") == "reference", "thumb": n.get("thumb") or "", "call": s["name"],
            "missing": not (Path(s["path"]) / "SKILL.md").is_file(),
        })
    return out


# ---------------------------------------------------------------- items
def _item(item_id: str) -> dict:
    it = next((x for x in [*catalog()["items"], *own_items()] if x["id"] == item_id), None)
    if not it:
        raise ValueError("That item is not in the library any more.")
    return it


def _own_path(it: dict) -> Path:
    st = _read_json(home() / "library.json", {})
    s = next((x for x in st.get("index") or [] if x["name"] == it["call"]), None)
    p = Path(s["path"]) if s else None
    if not p or not (p / "SKILL.md").is_file():
        raise ValueError("The file is not in your folder any more. Read the folder again in My skills.")
    return p


def _main_file(it: dict) -> Path:
    if it.get("own"):
        return _own_path(it) / "SKILL.md"
    return {"skill": LIB / "skills" / it["id"] / "SKILL.md", "workflow": LIB / "workflows" / it["id"] / "SKILL.md",
            "agent": LIB / "agents" / f"{it['id']}.md", "prompt": LIB / "prompts" / f"{it['id']}.txt"}[it["type"]]


def _shipped(kind: str, item_id: str) -> Path:
    return LIB / "skills" / item_id / "SKILL.md" if kind == "skill" else LIB / "prompts" / f"{item_id}.txt"


def files_of(it: dict, skills_dir: str) -> dict[str, bytes]:
    """The files an item is made of, by relative path. An agent carries its skills; a workflow carries its steps."""
    if it.get("own"):
        base = _own_path(it)
        files = {f.relative_to(base).as_posix(): f for f in sorted(base.rglob("*")) if f.is_file() and not set(f.relative_to(base).parts) & SKIP_DIRS}
        if sum(f.stat().st_size for f in files.values()) > MAX_SKILL_MB * 1024 * 1024:
            raise ValueError(f"This skill is larger than {MAX_SKILL_MB} MB. Copy it by hand from your folder.")
        return {k: f.read_bytes() for k, f in files.items()}
    text = _main_file(it).read_text(encoding="utf-8")
    if it["type"] == "agent":
        out = {f"{it['id']}.md": text.replace("{SKILLS_DIR}", skills_dir).encode("utf-8")}
        out.update({f"skills/{s}/SKILL.md": _shipped("skill", s).read_bytes() for s in it["skills"]})
        return out
    if it["type"] == "workflow":
        return {"SKILL.md": text.encode("utf-8"), **{f"steps/{s['id']}.md": _shipped(s["type"], s["id"]).read_bytes() for s in it["steps"]}}
    if it["type"] == "prompt":
        return {f"{it['id']}.md": text.encode("utf-8")}
    return {"SKILL.md": text.encode("utf-8")}


def _target(it: dict) -> tuple[Path, Path]:
    """(the file or folder Claude reads, the marker that says this library put it there)"""
    c = claude_dir()
    name = it.get("call") or it["id"]
    if it["type"] == "agent":
        return c / "agents" / f"{name}.md", home() / "agents" / name / MARK
    if it["type"] == "prompt" and not it.get("own"):
        return c / "commands" / f"{name}.md", home() / "commands" / f"{name}{MARK}"
    return c / "skills" / name, c / "skills" / name / MARK


def status(it: dict) -> str:
    """'yes' this library installed it, 'other' a different copy with the same name is there, '' not installed"""
    t, mark = _target(it)
    return "" if not t.exists() else "yes" if mark.is_file() else "other"


def install(it: dict) -> dict:
    t, mark = _target(it)
    if status(it) == "other":
        raise ValueError("You already have one with this name in your Claude folder, so nothing was changed.")
    agent_home = home() / "agents" / (it.get("call") or it["id"])
    files = files_of(it, (agent_home / "skills").as_posix())
    with _lock:
        if it["type"] == "agent":
            shutil.rmtree(agent_home, ignore_errors=True)
            for rel, data in files.items():
                p = t if rel == t.name else agent_home / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
        elif t.suffix == ".md":
            t.parent.mkdir(parents=True, exist_ok=True)
            t.write_bytes(next(iter(files.values())))
        else:
            shutil.rmtree(t, ignore_errors=True)
            for rel, data in files.items():
                p = t / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
        _write_json(mark, {"id": it["id"], "installed_at": datetime.now(UTC).isoformat(timespec="seconds")})
    return {"ok": True, "id": it["id"], "installed": "yes", "where": str(t)}


def remove(it: dict) -> dict:
    t, mark = _target(it)
    if status(it) != "yes":
        raise ValueError("This library did not install that one, so it was left alone.")
    with _lock:
        if t.is_dir():
            shutil.rmtree(t)
        else:
            t.unlink()
            mark.unlink(missing_ok=True)
        if it["type"] == "agent":
            shutil.rmtree(home() / "agents" / (it.get("call") or it["id"]), ignore_errors=True)
    return {"ok": True, "id": it["id"], "installed": ""}


# ---------------------------------------------------------------- routes
@get("desk/library")
def library(root, q, ctx):
    cat = catalog()
    st = _read_json(home() / "library.json", {})
    owner = (ctx or {}).get("role") == "owner"
    items = [*own_items(), *cat["items"]]
    return {"groups": cat["groups"], "cats": cat["cats"], "start": cat["start"], "example": cat["example"],
            "can_install": owner,
            "items": [{**x, "installed": status(x)} for x in items],
            "folders": [{"path": f, "found": Path(f).is_dir()} for f in st.get("folders") or []] if owner else [],
            "read_at": st.get("read_at"), "claude": str(claude_dir()) if owner else ""}


library.nocache = True


@get("desk/library/file")
def library_file(root, q, ctx):
    it = _item(str(q.get("id") or ""))
    text = _main_file(it).read_text(encoding="utf-8", errors="replace")
    return {"id": it["id"], "text": text.replace("{SKILLS_DIR}", "skills")}


library_file.nocache = True


@get("desk/library/zip")
def library_zip(root, q, ctx):
    it = _item(str(q.get("id") or ""))
    name = it.get("call") or it["id"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, data in files_of(it, "skills").items():
            z.writestr(f"{name}/{rel}", data)
    return buf.getvalue(), "application/zip", f"{name}.zip"


library_zip.nocache = True


@post("desk/library/install", role="owner", write=True)
def library_install(root, body, ctx):
    return install(_item(str(body.get("id") or "")))


@post("desk/library/remove", role="owner", write=True)
def library_remove(root, body, ctx):
    return remove(_item(str(body.get("id") or "")))


@post("desk/library/folder", role="owner", write=True)
def library_folder(root, body, ctx):
    f = home() / "library.json"
    st = _read_json(f, {})
    folders = [x for x in st.get("folders") or []]
    raw = str(body.get("path") or "").strip().strip('"')
    if raw:
        p = Path(raw).expanduser()
        if body.get("on", True) and not p.is_dir():
            raise ValueError("That folder is not on this computer.")
        folders = [x for x in folders if Path(x) != p]
        if body.get("on", True):
            folders.append(str(p))
    index = scan(folders)
    _write_json(f, {"folders": folders, "index": index, "read_at": datetime.now(UTC).isoformat(timespec="seconds")})
    return {"ok": True, "folders": folders, "found": len(index)}
