"""Build a downloadable agent pack: everything a business needs to run its own Meta media-buying agent from day one.

    python -m core.pack.bundle --generic                       # any business: code, agent, playbook, docs, a blank brand
    python -m core.pack.bundle brand-01                         # one business: the above plus its workspace, report and memory
    python -m core.pack.bundle brand-01 --with-media --out dist/
    python -m core.pack.bundle --generic --with-app            # also the Windows app (python -m core.desktop build first)

What goes in (same layout as this repo, so every command works unchanged after unzipping):
  README.md, INSTRUCTIONS.md              the pack's own README (docs/pack/README.md) and the step-by-step setup for the
                                          three ways to run it (docs/pack/INSTRUCTIONS.md)
  CLAUDE.md, setup.*, open-console.*      the Claude Code guide, one-click setup and the console launchers
  .claude/commands/, .claude/skills/      the slash commands and the setup skills, for Claude Code
  skills/                                 the two pack skills (d2c-os-agency, d2c-os-founder) as zips to add to Claude
  deploy/                                 the Cloudflare Tunnel scripts and the server files (Docker, systemd, Caddy)
  docs/                                   start here, setup, permissions, data contract, how it works, memory, the
                                          owner interview, operating rhythm, improving it, and (brand packs) HANDOFF.md
  core/                                   the engine: maths, memory, retrieval, orchestrator, runtime, expert layer, evals
  agents/<agent>/                         the agent: rules, skills, scripts, prompts, tuning, jobs, data contract
  knowledge/                              the playbook cards for every area, cleaned (see below), and the retention
                                          reference files
  clients/<brand>/                        brand packs: the brand's workspace (brand brain, inputs, Meta history, every
                                          analysis output, the branded report, the decision ledger, expert log);
                                          generic packs: a blank example brand made by `core.pack init`
  pyproject.toml, .gitignore, PACK.json   install file, what stays private, and a manifest with a hash of every file

What never goes in: keys and .env files, agent transcripts, internal evals,
simulated or test-value files, superseded brand files, raw source spreadsheets, and the private list of where library
cards came from. Practitioner cards ship (the repo owner cleared this on 25 Nov 2026; every source is public
reference, none licensed); their source fields are removed. Pass --no-practitioner-cards to leave them out. The
other areas' cards ship the same way: library sources lose their title and file, platform documents keep their link.

A generic pack is the client pack: it never holds a real brand. The only brand folder is the blank example brand,
and the build stops if any other clients/<brand>, agency/brands.yaml, a .env, a warehouse, or a console password or
session file is in it.

Before the zip is written, every text file is scanned for keys, local paths and names that must not ship. A hit stops
the build and names the file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
AGENTS = REPO / "agents"
CLIENTS = REPO / "clients"
LIB = REPO / "knowledge" / "playbooks" / "meta"
PLAYBOOKS = REPO / "knowledge" / "playbooks"
DOCS = REPO / "docs"
PACK_DOCS = DOCS / "pack"   # the pack's README.md and INSTRUCTIONS.md, copied to the pack's top folder

# Top-level files and folders every pack carries, as they are in this repo.
ROOT_FILES = ("CLAUDE.md", "setup.cmd", "setup.ps1", "setup.sh", "open-console.cmd", "open-console.sh")
ROOT_TREES = (".claude/commands", ".claude/skills", "deploy")
PACK_SKILLS = "pack"   # core.pack.intake export_skills kind: the two pack skills, zipped into skills/
EXAMPLE_BRAND = "example-brand"
# Never in a generic (client) pack, wherever they sit: brand secrets, warehouses, console sign-ins, the agency's list,
# and the agency CRM's data (agency/crm/: prospects' contact details, call transcripts, signed contracts, link tokens).
# The CRM's code (core/crm/) ships.
GENERIC_NEVER = (re.compile(r"(^|/)\.env($|\.(?!example$))"), re.compile(r"\.duckdb($|\.)"), re.compile(r"(^|/)alwayson\.(db|lock)"),
                 re.compile(r"(^|/)\.console_(password|sessions)\.json$"), re.compile(r"(^|/)\.people_salt$"),
                 re.compile(r"^agency/(brands\.yaml|active_brand|active\.txt)$"), re.compile(r"^agency/crm(/|$)"),
                 re.compile(r"\.sqlite3?($|-)"))

SKIP_DIRS = {"__pycache__", ".pytest_cache", ".git", "node_modules", ".venv", "dist"}
SKIP_SUFFIX = (".pyc", ".duckdb.wal", ".wal", ".sqlite-journal")
# Inside a brand workspace: relative paths (prefix match, forward slashes) that never ship.
BRAND_SKIP = ("metabase/", "outputs/agent/runs/", "creative_library/scripts/", "meta/scripts/", "meta/raw_breakdowns/", "notes.md", "backtrack_test.py", "inputs/simulated/", "inputs/source/", "brand_brain/archive/",
              "outputs/agent/outbox/", "meta_monthly.csv", "meta_campaigns_", "sales_by_type_monthly.csv",
              "out_campaign_poas_test.csv", "out_monthly_gp_test.csv", "gp_assumptions_test.csv", "category_margins_test.csv")
BRAND_SKIP_NAMES = ("transcript.jsonl", "tool_calls.json")
BRAND_SKIP_PATTERNS = (re.compile(r"(^|/)\.env($|\.)(?!example)"), re.compile(r"_test[._]"), re.compile(r"\.xlsx$"))
MEDIA = ("creative_library/media/", "meta/raw/", "creative_library/raw/")

# Must never appear in a shipped text file. Names of the person building the pack are added at run time.
SECRET_PATTERNS = [
    ("Google API key", re.compile(r"AIza[0-9A-Za-z_\-]{30,}")),
    ("Anthropic or OpenAI key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_\-]{20,}")),
    ("Meta access token", re.compile(r"\bEAA[A-Za-z0-9]{40,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("key assignment", re.compile(r"(?im)^\s*(GEMINI_API_KEY|META_ACCESS_TOKEN|ANTHROPIC_API_KEY|OPENAI_API_KEY)\s*=\s*\S{8,}")),
    ("local Windows path", re.compile(r"[A-Za-z]:\\\\?Users\\\\?[A-Za-z]")),
    ("local home path", re.compile(r"/(?:Users|home)/[a-z][a-z0-9_-]+/", re.I)),
    ("paid source name", re.compile("e" + r"com[\s_-]?os\b|e" + "comos", re.I)),  # split so this file never matches itself
]
# This app's own code still carries an old short name as a prefix: an environment switch, a backup folder, CSS and
# theme-section class names, a page variable, export file names, the area card file names, and the page reader's
# user agent. Those code names are taken out before the paid-source check, so it still stops the name in prose and the
# private library's folder ("...-sources"), but not in identifiers.
CODE_PREFIX = re.compile(r"(?i)(?<![a-z0-9])e" + r"comos(?:[-_](?!sources)(?=[\w{$])| page reader\b)")
TEXT_SUFFIX = {".py", ".md", ".yaml", ".yml", ".json", ".jsonl", ".csv", ".txt", ".toml", ".html", ".css", ".js", ".mjs", ".example", ""}


def h(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def copy_tree(src: Path, dst: Path, keep=lambda rel: True) -> list[str]:
    out = []
    for p in sorted(src.rglob("*")):
        if not p.is_file() or set(p.relative_to(src).parts) & SKIP_DIRS or p.name.endswith(SKIP_SUFFIX):
            continue
        rel = p.relative_to(src).as_posix()
        if not keep(rel):
            continue
        t = dst / rel
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, t)
        out.append(rel)
    return out


# ------------------------------------------------------------------ cards

def clean_card(c: dict, practitioner: bool) -> dict:
    c = dict(c)
    src = dict(c.get("source") or {})
    if practitioner:
        c["source"] = {"kind": "practitioner_library"}
    elif src.get("kind") == "founder":
        c["source"] = {"kind": "founder", "title": "Pack author's rules"}
    else:
        src.pop("file", None)
        c["source"] = src
    c.pop("_file", None)
    return c


def build_cards(dst: Path, with_practitioner: bool) -> dict:
    sys.path.insert(0, str(REPO))
    from core.knowledge.card_retriever import card_text  # noqa: PLC0415
    from core.knowledge.embed import Embedder  # noqa: PLC0415

    dst.mkdir(parents=True, exist_ok=True)
    kept, stats = [], {}
    for f in sorted(LIB.glob("*.jsonl")):
        prac = f.stem == "practitioner"
        if prac and not with_practitioner:
            stats[f.stem] = "left out (--no-practitioner-cards)"
            continue
        rows = [clean_card(json.loads(line), prac) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]
        (dst / f.name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        kept += rows
        stats[f.stem] = len(rows)
    cache = LIB / ".embeddings.json"
    if cache.exists():  # only the vectors of cards that ship, so a brand with a Gemini key does not pay to embed them again
        allv = json.loads(cache.read_text(encoding="utf-8"))
        keys = {Embedder._k(card_text(c), "RETRIEVAL_DOCUMENT") for c in kept}
        (dst / ".embeddings.json").write_text(json.dumps({k: v for k, v in allv.items() if k in keys}), encoding="utf-8")
        stats["embeddings"] = len(keys & set(allv))
    return stats


LIBRARY_SOURCE = {"kind": "drive_library", "title": "Practitioner library", "file": "practitioner-library"}


def clean_area_card(c: dict) -> dict:
    """A card from another area, ready to ship. A private library source keeps only its kind and tier (the title and
    file become a neutral "Practitioner library", so the card still meets the card schema and the pack's own tests);
    any other source loses its local file and keeps its link."""
    c = dict(c)
    c.pop("_file", None)
    src = dict(c.get("source") or {})
    if src.get("kind") in ("drive_library", "practitioner_library"):
        src = {**LIBRARY_SOURCE, **({"tier": src["tier"]} if "tier" in src else {})}
    elif "file" in src:
        if src.get("url"):
            src.pop("file")
        else:
            src["file"] = LIBRARY_SOURCE["file"]
    c["source"] = src
    return c


def build_area_cards(knowledge_dst: Path, with_practitioner: bool) -> dict:
    """The other areas' cards (creative, Google, landing and CRO, SEO, email and SMS) and the retention reference
    files, under the same file names (the retriever and the tests read them by name). Library sources are cleaned
    (clean_area_card); --no-practitioner-cards leaves those cards out."""
    stats = {}
    for area in sorted(p for p in PLAYBOOKS.iterdir() if p.is_dir() and p.name != "meta"):
        stats[area.name] = 0
        for f in sorted(area.glob("*.jsonl")):
            rows = []
            for line in f.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                c = json.loads(line)
                if (c.get("source") or {}).get("kind") in ("drive_library", "practitioner_library") and not with_practitioner:
                    continue
                rows.append(clean_area_card(c))
            out = knowledge_dst / "playbooks" / area.name / f.name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
            stats[area.name] += len(rows)
    for sub in sorted(p for p in (REPO / "knowledge").iterdir() if p.is_dir() and p.name != "playbooks"):
        stats[sub.name] = len(copy_tree(sub, knowledge_dst / sub.name))
    return stats


def pack_root_files(stage: Path) -> list[str]:
    """README.md and INSTRUCTIONS.md (from docs/pack/), CLAUDE.md, the setup and console scripts, .claude/commands,
    .claude/skills and deploy/, at the same places as in this repo. Fails loudly if one is missing."""
    out = []
    for src, dst in ((PACK_DOCS / "README.md", "README.md"), (PACK_DOCS / "INSTRUCTIONS.md", "INSTRUCTIONS.md"),
                     (PACK_DOCS / "HOW_IT_WORKS.md", "HOW_IT_WORKS.md"), (PACK_DOCS / "CRM.md", "CRM.md"),
                     *((REPO / f, f) for f in ROOT_FILES)):
        if not src.is_file():
            raise SystemExit(f"pack NOT built: {src.relative_to(REPO).as_posix()} is missing")
        (stage / dst).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, stage / dst)
        out.append(dst)
    for t in ROOT_TREES:
        if not (REPO / t).is_dir():
            raise SystemExit(f"pack NOT built: {t}/ is missing")
        out += [f"{t}/{r}" for r in copy_tree(REPO / t, stage / t)]
    return out


def pack_skills(stage: Path) -> list[str]:
    """The two pack skills as zips in skills/, each with SKILL.md and its references (core.pack.intake)."""
    sys.path.insert(0, str(REPO))
    from core.pack.intake import export_skills  # noqa: PLC0415
    return [f"skills/{z.name}" for z in export_skills(stage / "skills", PACK_SKILLS)]


def generic_leaks(stage: Path) -> list[str]:
    """What must never be in a generic (client) pack: any brand folder but the blank example, or a secret-bearing
    file anywhere (the Windows app's bundled runtime under app/ is left to its own build check)."""
    bad = []
    clients = stage / "clients"
    if clients.is_dir():
        bad += [f"clients/{p.name}" for p in clients.iterdir() if p.name != EXAMPLE_BRAND]
    for p in stage.rglob("*"):
        rel = p.relative_to(stage).as_posix()
        if rel.startswith("app/") and not rel.startswith("app/core/"):
            continue
        if p.is_file() and any(rx.search(rel) for rx in GENERIC_NEVER):
            bad.append(rel)
    return sorted(set(bad))


# ------------------------------------------------------------------ brand workspace

def keep_brand(rel: str, with_media: bool) -> bool:
    if rel.startswith("evals/"):  # keep the owner's regression cases and preferences; leave bench runs behind
        return rel.count("/") == 1 and rel.endswith(".jsonl")
    if any(rel.startswith(s) for s in BRAND_SKIP) or rel.split("/")[-1] in BRAND_SKIP_NAMES:
        return False
    if any(p.search(rel) for p in BRAND_SKIP_PATTERNS):
        return False
    if not with_media and any(rel.startswith(m) for m in MEDIA):
        return False
    return True


def example_brand(stage: Path, agent: str) -> list[str]:
    """A blank brand made the same way a new business starts: `core.pack init`."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    subprocess.run([sys.executable, "-m", "core.pack", "init", "example-brand", "--agent", agent], cwd=stage, env=env,
                   check=True, capture_output=True, text=True, encoding="utf-8")
    for f in ("brands.yaml", "active_brand", "active.txt"):   # init lists the example as a brand; the client's setup makes its own list
        (stage / "agency" / f).unlink(missing_ok=True)
    return [p.relative_to(stage / "clients" / "example-brand").as_posix() for p in (stage / "clients" / "example-brand").rglob("*") if p.is_file()]


CHAINED = ("expert/inputs.jsonl", "outputs/agent/runs/")  # hash-chained logs: never rewritten, so they are scanned as they are


def scrub_brand(ws: Path, brand: str) -> int:
    """Take local paths out of the brand's text outputs (context packs, summaries): the repo root becomes '.', the
    brand folder 'clients/<brand>/', home and Python become ~ and <python>. Hash-chained logs are left untouched."""
    sys.path.insert(0, str(REPO))
    from core.runtime.action_log import scrub  # noqa: PLC0415

    roots = {(CLIENTS / brand).resolve().as_posix(): f"clients/{brand}/", REPO.resolve().as_posix(): "./"}
    n = 0
    for p in ws.rglob("*"):
        rel = p.relative_to(ws).as_posix()
        if not p.is_file() or p.suffix.lower() not in TEXT_SUFFIX or any(rel.startswith(c) for c in CHAINED) or p.stat().st_size > 60_000_000:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        new = scrub(text, roots)
        if new != text:
            p.write_text(new, encoding="utf-8")
            n += 1
    return n


# ------------------------------------------------------------------ docs

def data_contract_md(agent_dir: Path) -> str:
    dc = yaml.safe_load((agent_dir / "data_contract.yaml").read_text(encoding="utf-8"))
    lines = ["# Data contract: what the agent reads, and what happens without it", "",
             "Every input lives in your brand folder (`clients/<brand>/`). The agent checks this list before every run "
             "(`python -m core.pack doctor <brand>`). Missing data never stops a run: the agent falls back, says so on every "
             "number it touches, and writes the question to ask you in `outputs/data_requests.md`.", "",
             "| Input | Files | Comes from | Used by | If missing |", "|---|---|---|---|---|"]
    for key, v in (dc.get("inputs") or {}).items():
        files = ", ".join(f"`{f}`" for f in v.get("files", []))
        opt = v.get("optional_files")
        if opt:
            files += " (optional: " + ", ".join(f"`{f}`" for f in opt) + ")"
        miss = {"block": "the run stops and asks", "degrade": "runs with less", "fallback": "uses a lower tier"}.get(v.get("if_missing"), v.get("if_missing", ""))
        note = v.get("degrade_note") or v.get("fallback_note") or ""
        lines.append(f"| **{v.get('label', key)}** | {files} | {v.get('source', '')} | {', '.join(v.get('needed_by', []))} | {miss}{(': ' + note) if note else ''} |")
    lines += ["", "## How to ask for each one", ""]
    for key, v in (dc.get("inputs") or {}).items():
        a = v.get("ask") or {}
        if a:
            lines += [f"### {v.get('label', key)}", f"- **Ask:** {a.get('question', '')}", f"- **Why:** {a.get('why', '')}",
                      f"- **How:** {a.get('how', '')}", ""]
    lines += ["## Templates", "", "Blank CSVs with the exact columns are in `clients/<brand>/inputs/_templates/` after "
              "`python -m core.pack init <brand>`, and in `agents/<agent>/templates/`.", "",
              "## Product costs (COGS)", "", "Until you add `inputs/sku_cogs.csv`, profit uses your category margins "
              "(`inputs/category_margins.csv`). Add the SKU sheet and rerun the weekly job: every profit number, ticket and "
              "the report update on their own."]
    return "\n".join(lines) + "\n"


def handoff_md(brand: str | None, stage: Path) -> str:
    today = date.today().strftime("%d %B %Y")
    if not brand:
        return (f"# Handoff\n\nBuilt {today}. This is a blank pack: no brand data. Follow `docs/START_HERE.md` to make your brand "
                "folder, connect Meta read-only (`docs/PERMISSIONS.md`), add your store data (`docs/DATA_CONTRACT.md`), run the "
                "first history review, then do the owner interview (`docs/EXPERT_INTERVIEW.md`).\n")
    ws = stage / "clients" / brand
    th = ws / "brand_theme.json"
    display = (json.loads(th.read_text(encoding="utf-8")).get("name") if th.exists() else None) or brand
    rd = json.loads((ws / "outputs" / "readiness.json").read_text(encoding="utf-8")) if (ws / "outputs" / "readiness.json").exists() else {}
    live = json.loads((ws / "outputs" / "account-auditor" / "live_state.json").read_text(encoding="utf-8")) if (ws / "outputs" / "account-auditor" / "live_state.json").exists() else {}
    src_runs = CLIENTS / brand / "outputs" / "agent" / "runs"  # run logs stay with the operator; read status from the source
    runs = sorted(src_runs.glob("*/audit.json")) if src_runs.exists() else []
    last = json.loads(runs[-1].read_text(encoding="utf-8")) if runs else {}
    dr = (ws / "outputs" / "data_requests.md").read_text(encoding="utf-8") if (ws / "outputs" / "data_requests.md").exists() else ""
    oq = (ws / "brand_brain" / "13_open_questions.md").read_text(encoding="utf-8") if (ws / "brand_brain" / "13_open_questions.md").exists() else ""
    items = rd.get("inputs") or rd.get("items") or {}
    if isinstance(items, dict):
        status = [f"- {k}: {v.get('status') if isinstance(v, dict) else v}" for k, v in items.items()]
    else:
        status = [f"- {i.get('input', i.get('key'))}: {i.get('status')}" for i in items if isinstance(i, dict)]
    return "\n".join([
        f"# Handoff: {display}", "", f"Built {today}. Everything the next person needs to keep this agent running for this business.", "",
        "## Where things stand", "",
        f"- Last agent run: `{last.get('run_id', 'none yet')}` ({last.get('engine', '')}, {last.get('model', '')}), status **{last.get('status', 'unknown')}**.",
        f"- Live in the ad account at the last export ({live.get('export_covers_to', '?')}): {live.get('live_campaigns', '?')} campaigns, "
        f"{live.get('total_daily_budget', '?')} a day in set budgets.",
        "- Autonomy: level 1 (shadow). The agent proposes; nothing in Meta changes without you.",
        "- Open the full analysis: `clients/" + brand + "/outputs/report/index.html`. This week's plan: `clients/" + brand + "/outputs/agent/brief.md`.",
        "", "## Data status", "", *(status or ["- run `python -m core.pack doctor " + brand + "`"]), "",
        "## Data the agent is still asking for", "", dr.strip() or "Nothing outstanding.", "",
        "## Open questions for the owner", "", oq.split("\n", 2)[-1].strip() if oq else "None recorded.", "",
        "## Your first week", "",
        "1. Read the report and this week's plan. Approve or reject each proposal (`docs/OPERATING.md`).",
        "2. Do the owner interview (`python -m core.expert interview " + brand + "`), then confirm and compile the answers.",
        "3. Add the SKU cost sheet when ready (`inputs/sku_cogs.csv`) and rerun.",
        "4. Pull fresh Meta data weekly (`docs/PERMISSIONS.md`, read-only token) and run the weekly job.",
        "", "## What never to do", "",
        "- Never give the agent a Meta token with write access until you have reviewed at least four weeks of its proposals.",
        "- Never paste keys into chat, code or this folder outside `.env`.",
        "- Never edit the decision ledger or the expert log by hand: both are hash-chained, and `verify` will flag it.", ""])


# ------------------------------------------------------------------ scan

def scan(stage: Path, names: list[str], brand_dir: str | None) -> list[str]:
    hits = []
    name_res = [re.compile(rf"\b{re.escape(n)}\b", re.I) for n in names if n]
    for p in stage.rglob("*"):
        if not p.is_file() or (p.suffix.lower() not in TEXT_SUFFIX and p.name != ".env.example") or p.stat().st_size > 60_000_000:
            continue
        rel = p.relative_to(stage).as_posix()
        if rel.startswith("app/") and not rel.startswith("app/core/"):
            continue   # the Windows app's bundled Python runtime and libraries; its core/ copy is scanned like core/
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        # Embedded images are base64 noise: random letters there can look like a token. Text around them is still scanned.
        text = re.sub(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=]+", "data:", text)
        text = CODE_PREFIX.sub("", text)
        for label, rx in SECRET_PATTERNS:
            if rx.search(text):
                hits.append(f"{rel}: {label}")
        # A brand's own exports may name the people who work on its account (Meta's activity log); nothing else may.
        in_brand_data = brand_dir and rel.startswith(f"clients/{brand_dir}/")
        if not in_brand_data:
            for rx in name_res:
                if rx.search(text):
                    hits.append(f"{rel}: personal name '{rx.pattern[2:-2]}'")
    return hits


# ------------------------------------------------------------------ main

def build(brand: str | None, agent: str | None, out: Path, with_practitioner: bool = True, with_media: bool = False,
          names: list[str] | None = None, zip_it: bool = True, force_gate: bool = False, gate_tests="recorded",
          with_app: Path | None = None) -> dict:
    gate = release_gate_for(brand, gate_tests)
    if not gate["passed"] and not force_gate:
        raise SystemExit("pack NOT built: the release gate did not pass. " + gate["say"]
                         + " Run python -m core.eval.release_gate <brand> --run-tests, or pass --force-gate (recorded).")
    if brand:
        wsy = CLIENTS / brand / "workspace.yaml"
        agent = agent or ((yaml.safe_load(wsy.read_text(encoding="utf-8")) or {}).get("agent") if wsy.exists() else None)
    agent = agent or "d2c-meta-media-buyer"
    meta = yaml.safe_load((AGENTS / agent / "agent.yaml").read_text(encoding="utf-8"))
    label = f"{agent}-{brand}" if brand else f"{agent}-generic"
    stage = out / f"{label}-pack"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    files: dict[str, list[str]] = {}
    files["core"] = copy_tree(REPO / "core", stage / "core")
    files["agent"] = copy_tree(AGENTS / agent, stage / "agents" / agent, keep=lambda rel: not rel.startswith("expert/inputs"))
    cards = build_cards(stage / "knowledge" / "playbooks" / "meta", with_practitioner)
    cards["areas"] = build_area_cards(stage / "knowledge", with_practitioner)
    for f in ("pyproject.toml",):
        shutil.copy2(REPO / f, stage / f)
    # the Profit CAPI worker (Phase 6), the multi-brand list template and the pack-versions folder note
    files["worker"] = copy_tree(REPO / "workers" / "profit-capi-worker", stage / "workers" / "profit-capi-worker")
    for f in ("agency/README.md", "agency/brands.example.yaml", "pack_versions/README.md"):
        if (REPO / f).exists():
            (stage / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / f, stage / f)
    if brand:
        files["brand"] = copy_tree(CLIENTS / brand, stage / "clients" / brand, keep=lambda rel: keep_brand(rel, with_media))
        scrub_brand(stage / "clients" / brand, brand)
        wh = stage / "clients" / brand / "warehouse.duckdb"
        if wh.exists():  # a readable copy of the decision ledger next to the database that holds it
            import duckdb  # noqa: PLC0415
            con = duckdb.connect(str(wh), read_only=True)
            try:
                cols = [c[0] for c in con.execute("SELECT * FROM decision_ledger LIMIT 0").description]
                rows = con.execute("SELECT * FROM decision_ledger ORDER BY seq").fetchall()
                (stage / "clients" / brand / "outputs" / "decision_ledger.jsonl").write_text(
                    "".join(json.dumps(dict(zip(cols, r)), default=str, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
            except duckdb.Error:
                pass
            finally:
                con.close()
    else:
        files["brand"] = example_brand(stage, agent)
    # Docs: the hand-written guides, plus the generated data contract and handoff.
    (stage / "docs").mkdir(exist_ok=True)
    files["root"] = pack_root_files(stage)   # README, INSTRUCTIONS, CLAUDE.md, setup and console scripts, .claude/, deploy/
    files["skills"] = pack_skills(stage)      # the agency and founder skills, zipped, to add to Claude
    if with_app:   # the Windows app (core/desktop/build.py): "AI Blocks D2C OS.exe" and its app/ folder at the root
        with zipfile.ZipFile(with_app) as zf:
            top = "AIBlocks-D2C-OS/"
            files["app"] = []
            for n in zf.namelist():
                if n.startswith(top) and not n.endswith("/"):
                    t = stage / n[len(top):]
                    t.parent.mkdir(parents=True, exist_ok=True)
                    t.write_bytes(zf.read(n))
                    files["app"].append(n[len(top):])
    for p in sorted(DOCS.glob("*.md")):
        shutil.copy2(p, stage / "docs" / p.name)   # docs/README.md is the guides index; it stays in docs/
    copy_tree(PACK_DOCS, stage / "docs" / "pack")   # the sources of README.md and INSTRUCTIONS.md, so a pack can build a pack
    (stage / "docs" / "DATA_CONTRACT.md").write_text(data_contract_md(AGENTS / agent), encoding="utf-8")
    (stage / "docs" / "HANDOFF.md").write_text(handoff_md(brand, stage), encoding="utf-8")
    (stage / ".gitignore").write_text(
        "# Brand data, keys and outputs never go to git.\n.env\n.env.*\n!.env.example\n/clients/*\n!/clients/example-brand/\n"
        "*.duckdb\n*.duckdb.wal\nalwayson.db*\nalwayson.lock\n/agency/brands.yaml\n/agency/active_brand\n/pack_versions/*\n"
        "!/pack_versions/README.md\n*_PRIVATE.*\n__pycache__/\n.venv/\ndist/\nnode_modules/\n"
        "/deploy/server/claude.env\n/deploy/tunnel/config.yml\n/deploy/tunnel/console.log\n/backups/\n"
        ".console_password.json\n.console_sessions.json\n.people_salt\n", encoding="utf-8")
    if not brand:   # the client pack: only the blank example brand, and nothing that holds a secret or brand data
        leaks = generic_leaks(stage)
        if leaks:
            raise SystemExit("pack NOT built: a generic pack must hold no brand data, keys or sign-ins:\n  " + "\n  ".join(leaks[:50]))
    hits = scan(stage, names or [], brand)
    manifest = {"pack": label, "agent": agent, "agent_name": meta.get("name"), "agent_version": meta.get("version"), "brand": brand,
                "built": str(date.today()), "cards": cards, "media_included": with_media,
                "app_included": Path(with_app).name if with_app else None, "practitioner_cards_included": with_practitioner,
                "left_out": {"always": ["keys and .env", "agent transcripts", "internal evals",
                                        "simulated and test-value files", "superseded brand files", "raw source spreadsheets",
                                        "private card source list"],
                             "unless_flagged": ["ad images and videos, raw Meta responses (--with-media)", "practitioner cards are left out only with --no-practitioner-cards"]},
                "install": ["unzip into an empty folder", "read INSTRUCTIONS.md: pick the Cloudflare Tunnel web app, your own server, or the Windows desktop app",
                            "Windows: double-click setup.cmd. Mac or Linux: bash setup.sh. Claude Code: /setup, or add a skill from skills/ and say 'set me up'",
                            "or by hand: python -m venv .venv, activate it, pip install -e .[dev,agent], python -m core.pack setup",
                            "then read docs/START_HERE.md"],
                "scan": {"clean": not hits, "hits": hits},
                "release_gate": {"passed": gate["passed"], "at": gate.get("at"), "say": gate.get("say"),
                                 "forced": bool(force_gate and not gate["passed"]), "version_hash": gate.get("version")}}
    allf = sorted(p for p in stage.rglob("*") if p.is_file())
    manifest["files"] = len(allf)
    manifest["bytes"] = sum(p.stat().st_size for p in allf)
    manifest["sha256"] = {p.relative_to(stage).as_posix(): h(p) for p in allf}
    (stage / "PACK.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")
    if hits:
        raise SystemExit("pack NOT built: the safety scan found things that must not ship:\n  " + "\n  ".join(hits[:50]))
    if zip_it:
        z = out / f"{label}-pack.zip"
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(stage.rglob("*")):
                if p.is_file():
                    zi = zipfile.ZipInfo.from_file(p, Path(stage.name) / p.relative_to(stage))
                    if p.suffix == ".sh":
                        zi.external_attr = (0o100755 << 16)   # setup.sh and open-console.sh run straight from the unzipped folder
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    with open(p, "rb") as fh:
                        zf.writestr(zi, fh.read())
        manifest["zip"] = str(z)
        manifest["zip_bytes"] = z.stat().st_size
    return manifest


def release_gate_for(brand: str | None, tests="recorded") -> dict:
    """The release gate (core/eval/release_gate.py) for a brand pack; a generic pack has no brand runs or cases, so
    only its unit tests count."""
    from core.eval import release_gate  # noqa: PLC0415
    if brand:
        return release_gate.check(CLIENTS / brand, tests=tests, by="bundle")
    ut = release_gate.run_tests() if tests == "run" else release_gate.recorded_tests()
    ok = bool(ut.get("passed"))
    return {"passed": ok, "at": ut.get("at"), "version": None, "parts": {"unit_tests": ut},
            "say": "Gate passed: unit tests pass (generic pack: no brand cases or runs)." if ok
                   else f"Gate not passed: unit tests ({ut.get('why') or 'failed'})"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("brand", nargs="?", help="brand folder under clients/ (leave out with --generic)")
    ap.add_argument("--generic", action="store_true", help="no brand data: a blank example brand")
    ap.add_argument("--agent", help="agent id (default: the brand's, else d2c-meta-media-buyer)")
    ap.add_argument("--out", default=str(REPO / "dist"))
    ap.add_argument("--no-practitioner-cards", action="store_true", help="leave the practitioner cards out")
    ap.add_argument("--with-media", action="store_true", help="include ad images and videos and raw Meta responses (large)")
    ap.add_argument("--forbid-name", action="append", default=[], help="a name that must not appear outside the brand's own data (repeatable)")
    ap.add_argument("--no-zip", action="store_true")
    ap.add_argument("--with-app", nargs="?", const="auto", help="include the Windows app: its zip, or the newest "
                    "dist/AIBlocks-D2C-OS-*-win64.zip (build it with python -m core.desktop build)")
    ap.add_argument("--force-gate", action="store_true", help="build although the release gate did not pass (recorded in PACK.json)")
    ap.add_argument("--run-tests", action="store_true", help="run the unit tests for the gate now (else the recorded result)")
    a = ap.parse_args(argv)
    if bool(a.brand) == a.generic:
        ap.error("give a brand folder or --generic, not both")
    app = None
    if a.with_app:
        app = Path(a.with_app) if a.with_app != "auto" else max(
            (REPO / "dist").glob("AIBlocks-D2C-OS-*-win64.zip"), key=lambda p: p.stat().st_mtime, default=None)
        if app is None or not app.is_file():
            ap.error("no app zip: run python -m core.desktop build first, or give its path")
    names = a.forbid_name or [n for n in (os.environ.get("AIB_FORBID_NAMES", "").split(",")) if n]
    m = build(None if a.generic else a.brand, a.agent, Path(a.out), not a.no_practitioner_cards, a.with_media, names, not a.no_zip,
              force_gate=a.force_gate, gate_tests="run" if a.run_tests else "recorded", with_app=app)
    print(json.dumps({k: m[k] for k in ("pack", "files", "bytes", "cards", "scan", "release_gate") if k in m} | {"zip": m.get("zip"), "zip_bytes": m.get("zip_bytes")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
