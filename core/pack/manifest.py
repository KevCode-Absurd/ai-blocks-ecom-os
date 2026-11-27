"""manifest.json: the pack's version and a SHA-256 for every file in it.

    python -m core.pack manifest [--agent d2c-meta-media-buyer]          write agents/<agent>/manifest.json
    python -m core.pack manifest --check                                 exit 1 if any pack file differs from it

The pack is agents/<agent>/ plus the shared engine core/ and pyproject.toml. Brand data (clients/),
installed versions (pack_versions/), keys and warehouses are never part of it, and the build refuses
to list one. Text files are hashed with LF line endings so the same pack hashes the same on Windows,
Mac and Linux. The manifest has no timestamp, so building it twice gives the same bytes.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?$")
SKIP_DIRS = {"__pycache__", ".pytest_cache", "node_modules", ".venv"}
SKIP_SUFFIX = (".pyc", ".duckdb", ".duckdb.wal")
FORBIDDEN = ("clients", "pack_versions", "agency")
TEXT_SUFFIX = {".py", ".md", ".yaml", ".yml", ".json", ".csv", ".txt", ".toml", ".jsonl", ".ts", ".js", ".html", ".css"}


def pack_roots(agent: str, repo: Path = REPO) -> list[Path]:
    return [repo / "agents" / agent, repo / "core", repo / "pyproject.toml"]


def is_private(rel: Path) -> bool:
    name = rel.name
    return (rel.parts[0] in FORBIDDEN or name == ".env" or (name.startswith(".env.") and name != ".env.example")
            or "_PRIVATE." in name or name.endswith(SKIP_SUFFIX))


def pack_files(agent: str, repo: Path = REPO) -> list[Path]:
    out = []
    for root in pack_roots(agent, repo):
        items = [root] if root.is_file() else sorted(root.rglob("*"))
        for p in items:
            if not p.is_file() or set(p.relative_to(repo).parts) & SKIP_DIRS:
                continue
            rel = p.relative_to(repo)
            if rel.name == "manifest.json" and rel.parent == Path("agents") / agent:
                continue
            if is_private(rel):
                continue
            out.append(p)
    return sorted(out, key=lambda p: p.relative_to(repo).as_posix())


def file_hash(p: Path) -> str:
    data = p.read_bytes()
    if p.suffix.lower() in TEXT_SUFFIX and b"\0" not in data:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def build(agent: str = "d2c-meta-media-buyer", repo: Path = REPO) -> dict:
    meta = yaml.safe_load((repo / "agents" / agent / "agent.yaml").read_text(encoding="utf-8"))
    version = str(meta.get("version", ""))
    if not SEMVER.match(version):
        raise ValueError(f"agent.yaml version {version!r} is not SemVer (MAJOR.MINOR.PATCH)")
    files = {p.relative_to(repo).as_posix(): file_hash(p) for p in pack_files(agent, repo)}
    pack_sha = hashlib.sha256("".join(f"{k}\t{v}\n" for k, v in files.items()).encode()).hexdigest()
    return {
        "schema": "aib.pack.manifest/1",
        "agent": meta.get("id", agent),
        "name": meta.get("name"),
        "version": version,
        "file_count": len(files),
        "pack_sha256": pack_sha,
        "never_included": ["clients/", "pack_versions/", "agency/", ".env", "*.duckdb", "*_PRIVATE.*"],
        "files": files,
    }


def path_for(agent: str, repo: Path = REPO) -> Path:
    return repo / "agents" / agent / "manifest.json"


def write(agent: str = "d2c-meta-media-buyer", repo: Path = REPO) -> Path:
    p = path_for(agent, repo)
    p.write_text(json.dumps(build(agent, repo), indent=2) + "\n", encoding="utf-8", newline="\n")
    return p


def diff(agent: str = "d2c-meta-media-buyer", repo: Path = REPO) -> dict:
    """What changed since manifest.json was written: added, removed and changed files."""
    old = json.loads(path_for(agent, repo).read_text(encoding="utf-8"))
    new = build(agent, repo)
    a, b = old["files"], new["files"]
    return {"version": (old["version"], new["version"]),
            "added": sorted(set(b) - set(a)), "removed": sorted(set(a) - set(b)),
            "changed": sorted(k for k in set(a) & set(b) if a[k] != b[k])}


def cmd_manifest(a) -> int:
    if a.check:
        if not path_for(a.agent).exists():
            print(f"no manifest at {path_for(a.agent).relative_to(REPO)}; run: python -m core.pack manifest")
            return 1
        d = diff(a.agent)
        n = len(d["added"]) + len(d["removed"]) + len(d["changed"])
        if not n:
            print(f"manifest matches: {a.agent} {d['version'][1]}")
            return 0
        for k in ("added", "removed", "changed"):
            for f in d[k]:
                print(f"{k:<8} {f}")
        print(f"\n{n} file(s) differ from manifest.json")
        return 1
    p = write(a.agent)
    m = json.loads(p.read_text(encoding="utf-8"))
    print(f"wrote {p.relative_to(REPO).as_posix()}: {m['agent']} {m['version']}, {m['file_count']} files, pack {m['pack_sha256'][:12]}")
    return 0
