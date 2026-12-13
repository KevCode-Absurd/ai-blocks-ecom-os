"""Build the Windows app: a PyInstaller one-folder build, zipped.

    python -m core.desktop build [--version X.Y.Z] [--keep] [--variant os]

Output: dist/AIBlocks-D2C-OS-<version>-win64.zip holding AIBlocks-D2C-OS/AI Blocks D2C OS.exe and its
app/ folder (Python, the window engine's .NET parts, pandas, duckdb, and a clean copy of core/ as source files). The
version is the pack version (core/desktop/state.py app_version). Work files go to dist/.desktop-build/ (git ignores
dist/). Needs: pip install -e ".[desktop]".

What goes in: core/ without tests, caches, logs, databases or .env files. What never goes in: clients/, agency/,
pack_versions/, any .env, key, warehouse or brand file. The build checks the result and stops if one slipped in.
The bundled core/ is not in the exe's archive but beside it, so the app can run the pack's own core/ instead when it
sits in a pack folder (core/desktop/entry.py).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from core.desktop import APP_NAME, TOWN, state
from core.desktop.icon import write_ico

REPO = state.repo_root()
DIST = REPO / "dist"
WORK = DIST / ".desktop-build"
FOLDER = "AIBlocks-D2C-Town" if TOWN else "AIBlocks-D2C-OS"   # the default is AI Blocks D2C Town; --variant os: D2C OS
CONTENTS = "app"

SKIP_DIRS = {"__pycache__", ".pytest_cache", "test", "tests"}
SKIP_FILE = re.compile(r"(\.pyc$|\.pyo$|\.log$|\.duckdb|\.wal$|\.sqlite|\.db$|(^|[\\/])\.env($|\.)|_PRIVATE\.)", re.I)
# Packages the console never imports in its own process (agent runs, model routing, the pipeline run as child
# processes through the pack's .venv), and tools that are not needed at run time.
EXCLUDES = ["tkinter", "_tkinter", "matplotlib", "IPython", "jupyter", "notebook", "pytest", "_pytest", "scipy", "torch",
            "sklearn", "langchain", "langchain_core", "langchain_anthropic", "langchain_openai", "langchain_deepseek",
            "langchain_google_genai", "langgraph", "langsmith", "deepagents", "claude_agent_sdk", "anthropic", "openai",
            "tiktoken", "google.genai", "google.generativeai", "dlt", "PyInstaller", "setuptools", "pip", "hypothesis"]
FORBIDDEN = re.compile(r"(^|/)(clients|agency|pack_versions)/|(^|/)\.env($|\.)|\.duckdb|warehouse|(^|/)brand_brain", re.I)


def stage_core(dst: Path) -> list[str]:
    """A clean copy of core/ (source files, the console's ui/, fonts, guide.md)."""
    if dst.exists():
        shutil.rmtree(dst)
    out = []
    src = REPO / "core"
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src)
        if not p.is_file() or set(rel.parts) & SKIP_DIRS or SKIP_FILE.search(rel.as_posix()):
            continue
        t = dst / rel
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, t)
        out.append(rel.as_posix())
    return out


def stage_agents(dst: Path) -> list[str]:
    """A clean copy of agents/ (launch_defaults.yaml, pause_rules.py, signal_check.py, agent.yaml), with zero brand files."""
    if dst.exists():
        shutil.rmtree(dst)
    out = []
    src = REPO / "agents"
    if not src.is_dir():
        return out
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src)
        if not p.is_file() or set(rel.parts) & SKIP_DIRS or SKIP_FILE.search(rel.as_posix()):
            continue
        t = dst / rel
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, t)
        out.append(rel.as_posix())
    # The two setup skills (ads only, and a founder's own brand) live in .claude/skills for Claude Code; the app
    # carries copies next to the interview's questions and lessons, at setup/skills/<name>/SKILL.md.
    setup = dst / "d2c-meta-media-buyer" / "setup"
    for name in ("media-buyer-setup", "founder-brand-setup"):
        skill = REPO / ".claude" / "skills" / name / "SKILL.md"
        if skill.is_file() and setup.is_dir():
            (setup / "skills" / name).mkdir(parents=True, exist_ok=True)
            shutil.copy2(skill, setup / "skills" / name / "SKILL.md")
            out.append(f"d2c-meta-media-buyer/setup/skills/{name}/SKILL.md")
    return out


def version_file(path: Path, version: str) -> Path:
    v = tuple(int(x) for x in version.split(".")) + (0,)
    path.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={v}, prodvers={v}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [StringStruct('CompanyName', 'AI Blocks'),
    StringStruct('FileDescription', '{APP_NAME}'), StringStruct('FileVersion', '{version}'),
    StringStruct('ProductName', '{APP_NAME}'), StringStruct('ProductVersion', '{version}'),
    StringStruct('OriginalFilename', '{APP_NAME}.exe')])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)
""", encoding="utf-8")
    return path


SPEC = """# Made by core/desktop/build.py; rebuilt on every build.
import sys
from PyInstaller.utils.hooks import collect_all, collect_submodules
SRC = {src!r}
sys.path.insert(0, SRC)
hidden = [m for m in collect_submodules("core") if ".test" not in m]
extra_datas = [({core!r}, "core"), ({agents!r}, "agents")]
extra_bins = []
for _pkg in ("mcp", "httpx2", "httpx_sse", "sse_starlette"):
    try:
        hidden += collect_submodules(_pkg)
    except Exception:
        pass
for _stt_pkg in ("faster_whisper", "ctranslate2", "av", "onnxruntime", "tokenizers", "huggingface_hub"):
    try:
        _d, _b, _h = collect_all(_stt_pkg)
        extra_datas += _d
        extra_bins += _b
        hidden += _h
    except Exception:
        pass
a = Analysis([{entry!r}], pathex=[SRC], hiddenimports=hidden + ["webview.platforms.winforms", "webview.platforms.edgechromium", "openpyxl", "et_xmlfile", "pydantic", "anyio"],
             excludes={excludes!r}, datas=extra_datas, binaries=extra_bins, noarchive=False)
# core/ ships as source files beside the exe (datas above), not in its archive: entry.py can then prefer the pack's copy
a.pure = [x for x in a.pure if not (x[0] == "core" or x[0].startswith("core."))]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name={name!r}, icon={icon!r}, version={ver!r}, console=False,
          contents_directory={contents!r}, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name={folder!r}, upx=False)
"""


def check(folder: Path) -> dict:
    """The built folder has the exe, the console's files and core, and nothing that must not ship."""
    files = [p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()]
    core = f"{CONTENTS}/core"
    agents = f"{CONTENTS}/agents"
    need = [f"{APP_NAME}.exe", f"{core}/console/serve.py", f"{core}/console/ui/index.html", f"{core}/console/guide.md",
            f"{core}/desktop/app.py", f"{core}/sim/static"] + ([f"{core}/console/ui_town/index.html"] if TOWN else [])
    missing = [n for n in need if not any(f == n or f.startswith(n + "/") for f in files)]
    bad = [f for f in files if FORBIDDEN.search(f) and not f.startswith(f"{core}/") and not f.startswith(f"{agents}/")]
    bad += [f for f in files if (f.startswith(f"{core}/") or f.startswith(f"{agents}/")) and SKIP_FILE.search(f) and not f.endswith(".pyc")]
    # The app runs windowless: without core/quiet.py applied at import, every claude -p / node child would pop up a
    # console window on the owner's laptop (core/test/test_quiet.py).
    init = folder / core / "__init__.py"
    if not init.is_file() or "from core.quiet import quiet_children" not in init.read_text(encoding="utf-8"):
        missing.append(f"{core}/__init__.py hiding child console windows (core/quiet.py)")
    return {"files": len(files), "bytes": sum((folder / f).stat().st_size for f in files), "missing": missing, "forbidden": bad}


def zip_folder(folder: Path, z: Path) -> Path:
    if z.exists():
        z.unlink()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in sorted(folder.rglob("*")):
            if p.is_file():
                zf.write(p, Path(FOLDER) / p.relative_to(folder))
    return z


def build(version: str | None = None, keep: bool = False, runner=subprocess.run) -> dict:
    t0 = time.time()
    version = version or state.app_version(REPO)
    WORK.mkdir(parents=True, exist_ok=True)
    src = WORK / "src"
    staged = stage_core(src / "core")
    staged_agents = stage_agents(src / "agents")
    import compileall
    import py_compile
    compileall.compile_dir(str(src / "core"), quiet=1, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    ico = write_ico(WORK / "app.ico")
    ver = version_file(WORK / "version.txt", version)
    spec = WORK / "app.spec"
    spec.write_text(SPEC.format(src=str(src), entry=str(src / "core" / "desktop" / "entry.py"), excludes=EXCLUDES,
                                core=str(src / "core"), agents=str(src / "agents"), name=APP_NAME, icon=str(ico),
                                ver=str(ver), contents=CONTENTS, folder=FOLDER), encoding="utf-8")
    out = WORK / "dist"
    r = runner([sys.executable, "-m", "PyInstaller", str(spec), "--noconfirm", "--clean", "--log-level", "WARN",
                "--distpath", str(out), "--workpath", str(WORK / "work")], cwd=str(WORK))
    if getattr(r, "returncode", 1) != 0:
        raise SystemExit("PyInstaller failed (see its output above)")
    folder = out / FOLDER
    c = check(folder)
    if c["missing"] or c["forbidden"]:
        raise SystemExit(f"build NOT zipped: missing {c['missing']}, must not ship {c['forbidden'][:20]}")
    z = zip_folder(folder, DIST / f"{FOLDER}-{version}-win64.zip")
    if not keep:
        shutil.rmtree(WORK / "work", ignore_errors=True)
    return {"version": version, "zip": str(z), "zip_bytes": z.stat().st_size, "folder": str(folder), "core_files": len(staged),
            "seconds": round(time.time() - t0, 1), **c}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.desktop build", description=__doc__.split("\n")[0])
    ap.add_argument("--version", help="X.Y.Z (default: the pack version)")
    ap.add_argument("--keep", action="store_true", help="keep PyInstaller's work folder")
    ap.add_argument("--variant", choices=["os", "town"], default="town",
                    help="town (default): AI Blocks D2C Town; os: AI Blocks D2C OS (read when core.desktop loads, from this flag)")
    a = ap.parse_args(argv)
    if a.version and not state.SEMVER.match(a.version):
        ap.error("--version must look like 1.5.0")
    if sys.platform != "win32":
        print("note: this builds for the computer it runs on; the zip name says win64 only on Windows")
    print(json.dumps(build(a.version, a.keep), indent=1))
    return 0
