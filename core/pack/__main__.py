"""One command line for the agent pack.

    python -m core.pack setup                                           first run: one brand or an agency, the first brand, the checklist
    python -m core.pack add-brand                                       an agency adds its next brand
    python -m core.pack intake <brand> next|answer|infer|apply|status   the setup interview (agents/<agent>/setup/questions.yaml)
    python -m core.pack next [<brand>]                                  the setup checklist: what is done, the next command
    python -m core.pack init  <brand> [--agent d2c-meta-media-buyer] [--currency INR] [--store shopify]
                                                                        make clients/<brand>/ ready to fill and add it to agency/brands.yaml
    python -m core.pack brands                                          list the brands this install runs (* = active)
    python -m core.pack switch <brand>                                  make <brand> the active brand
    python -m core.pack sync <brand> [--plan] [--no-fetch] [--full]   fetch what is new, load the warehouse, check, report
    python -m core.pack costs <brand> <file> [--as-of D] [--activate]   match a SKU cost sheet to sold products
    python -m core.pack history <brand> [--ai] [--no-pdf]              the account history report (HTML + PDF) for a new buyer
    python -m core.pack contracts                                       check agent.yaml, tuning.yaml, data_contract.yaml, brands, manifest
    python -m core.pack manifest [--check]                              write, or check, agents/<agent>/manifest.json (SHA-256 per file)
    python -m core.pack pull  <brand> --account act_<id> [--since YYYY-MM-DD] [--refresh] [--dry-run]  read-only Meta pull into meta/
    python -m core.pack doctor <brand>                                  what data is there, which knobs are tuned, what blocks a run
    python -m core.pack run   <brand> [--job history_review]            run a job end to end (scripts, cards, context packs, dashboard data)
    python -m core.pack tune  <brand> [knob value]                      list every knob, or set one for this brand (range-checked)
    python -m core.pack fork  <new-agent-id> [--from d2c-meta-media-buyer] [--name "My Media Buyer"]
                                                                        copy the agent to agents/<new-agent-id>/ to change freely
    python -m core.pack export <agent-id> [--out dist/]                 zip the agent (no client data, no keys) to share or list
    python -m core.pack versions | upgrade | stage | replay-eval | promote | rollback   versioned packs (core/pack/versions.py)

A brand workspace says which agent it uses in clients/<brand>/workspace.yaml (agent: <id>). Brand data, keys and
outputs never leave clients/<brand>/, which git ignores. The pack itself (agents/<agent>/ + core/) holds no brand data,
so installed pack versions (pack_versions/<version>/) can be swapped or rolled back without touching any brand.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

import yaml

from core.pack.contracts import CURRENCIES, STORES

REPO = Path(__file__).resolve().parents[2]
AGENTS = REPO / "agents"
CLIENTS = REPO / "clients"
SKIP = {"__pycache__", ".pytest_cache"}


def agent_of(brand: str) -> str:
    p = CLIENTS / brand / "workspace.yaml"
    if p.exists():
        return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("agent", "d2c-meta-media-buyer")
    return "d2c-meta-media-buyer"


def env_for(brand: str) -> dict:
    from core.pack.versions import resolve  # the brand's pinned pack version, if any
    return {**os.environ, "AIB_AGENT": agent_of(brand), "AIB_AGENT_DIR": str(resolve(CLIENTS / brand)),
            "PYTHONIOENCODING": "utf-8"}


def py(args: list[str], brand: str) -> int:
    return subprocess.call([sys.executable, *args], cwd=REPO, env=env_for(brand))


# ------------------------------------------------------------------ init

def cmd_init(a, repo: Path | None = None) -> int:
    from core.pack.agency import Agency, BrandWallError, check_brand_id
    target_repo = Path(repo).resolve() if repo is not None else REPO
    clients_dir = target_repo / "clients"
    agent = (target_repo / "agents" / a.agent) if (target_repo / "agents" / a.agent / "agent.yaml").exists() else (AGENTS / a.agent)
    if not (agent / "agent.yaml").exists():
        print(f"no agent at {agent}")
        return 1
    try:
        check_brand_id(a.brand)
    except BrandWallError as e:
        print("refused:", e)
        return 1
    if a.store not in STORES:
        print(f"refused: --store must be one of {', '.join(STORES)}")
        return 1
    if a.currency not in CURRENCIES:
        print(f"refused: --currency must be one of {', '.join(CURRENCIES)}")
        return 1
    ws = clients_dir / a.brand
    for d in ("inputs", "meta", "creative_library/media/assets", "creative_library/copy", "knowledge", "outputs"):
        (ws / d).mkdir(parents=True, exist_ok=True)
    if not (ws / "brand_brain").exists():
        shutil.copytree(agent / "templates" / "brand_brain", ws / "brand_brain")
    tdir = agent / "templates"
    for f in tdir.glob("*.csv"):
        dest = ws / "inputs" / "_templates" / f.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            shutil.copy2(f, dest)
    if not (ws / "workspace.yaml").exists():
        (ws / "workspace.yaml").write_text(yaml.safe_dump({"agent": a.agent, "brand": a.brand, "created": str(date.today()),
                                                           "currency": a.currency, "store_platform": a.store}, sort_keys=False), encoding="utf-8")
    if not (ws / "tuning.yaml").exists():
        (ws / "tuning.yaml").write_text(
            "# Brand overrides for agents/" + a.agent + "/tuning.yaml. Copy a knob here with its new value, e.g.\n"
            "# creative:\n#   library_min_spend: 25000\n# Run `python -m core.pack tune " + a.brand + "` to list every knob.\n", encoding="utf-8")
    env = ws / ".env.example"
    if not env.exists():
        env.write_text("# Copy to .env (git ignores it). Never commit real keys.\nGEMINI_API_KEY=\n", encoding="utf-8")
    ag = Agency(target_repo)
    added = ag.register(a.brand, currency=a.currency, store=a.store, agent=a.agent)
    print(("added to" if added else "already in") + f" agency/brands.yaml; active brand: {ag.active()}")
    print(f"ready: {ws.relative_to(target_repo)}\n"
          f"next:\n  1. connect Meta (read-only) and pull history into {ws.relative_to(target_repo)}/meta/ (see agents/{a.agent}/data_contract.yaml)\n"
          f"  2. fill brand_brain/ (start with 01_identity.md, 09_economics.md) and inputs/ from inputs/_templates/\n"
          f"  3. python -m core.pack doctor {a.brand}\n  4. python -m core.pack run {a.brand}")
    return 0


# ------------------------------------------------------------------ doctor

def cmd_doctor(a) -> int:
    ws = CLIENTS / a.brand
    if not ws.exists():
        print(f"no workspace at {ws}; run: python -m core.pack init {a.brand}")
        return 1
    print(f"brand {a.brand}  agent {agent_of(a.brand)}")
    rc = py(["-m", "core.orchestrator.readiness", str(ws)], a.brand)
    code = ("import json,sys; sys.path.insert(0,'.'); from core.engine.tuning import Tuning; t=Tuning(sys.argv[1]); "
            "[print('tuned    ', r['knob'], '=', r['value']) for r in t.table() if r['set_by']=='brand']; "
            "[print('REFUSED  ', p) for p in t.problems()]; sys.exit(1 if t.problems() else 0)")
    rc2 = py(["-c", code, str(ws)], a.brand)
    bb = ws / "brand_brain"
    filled = [p.name for p in sorted(bb.glob("[0-9]*.md")) if "[observed]" in p.read_text(encoding="utf-8") or "[owner]" in p.read_text(encoding="utf-8")]
    print(f"brand brain: {len(filled)} of {len(list(bb.glob('[0-9]*.md')))} files have sourced facts")
    import re  # noqa: PLC0415
    has_key = bool(os.environ.get("GEMINI_API_KEY")) or any(
        (d / ".env").exists() and re.search(r"(?m)^[ \t]*GEMINI_API_KEY[ \t]*=[ \t]*\S+", (d / ".env").read_text(encoding="utf-8", errors="ignore"))
        for d in [ws.resolve(), *ws.resolve().parents])  # same lookup as gemini_tag.py; an empty slot is not a key; never printed
    print("gemini key: " + ("found" if has_key else "missing (creative labels and script maps will be skipped)"))
    return rc or rc2


# ------------------------------------------------------------------ run

def cmd_run(a) -> int:
    ws = CLIENTS / a.brand
    return py(["-m", "core.orchestrator.run", str(ws), "--job", a.job], a.brand)


# ------------------------------------------------------------------ tune

def cmd_tune(a) -> int:
    ws = CLIENTS / a.brand
    os.environ["AIB_AGENT"] = agent_of(a.brand)
    sys.path.insert(0, str(REPO))
    from core.engine.tuning import Tuning
    t = Tuning(ws)
    if not a.knob:
        for r in t.table():
            mark = "*" if r["set_by"] == "brand" else " "
            print(f"{mark} {r['knob']:<45} {json.dumps(r['value']):<28} {r['why']}")
        print("\n* = set for this brand. Set one: python -m core.pack tune", a.brand, "<knob> <value>")
        return 0
    val = yaml.safe_load(a.value)
    msg = t._check(a.knob, val)
    if msg:
        print("refused:", msg)
        return 1
    p = ws / "tuning.yaml"
    data = (yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else None) or {}
    node = data
    *path, last = a.knob.split(".")
    for k in path:
        node = node.setdefault(k, {})
    node[last] = val
    header = "".join(l for l in (p.read_text(encoding="utf-8").splitlines(True) if p.exists() else []) if l.startswith("#"))
    p.write_text(header + yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    print(f"set {a.knob} = {val!r} for {a.brand}")
    return 0


# ------------------------------------------------------------------ fork

def cmd_fork(a) -> int:
    src, dst = AGENTS / a.source, AGENTS / a.new_id
    if dst.exists():
        print(f"{dst} already exists")
        return 1
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*SKIP))
    meta = yaml.safe_load((dst / "agent.yaml").read_text(encoding="utf-8"))
    meta.update({"id": a.new_id, "name": a.name or meta.get("name"), "version": "0.1.0",
                 "forked_from": {"id": a.source, "version": yaml.safe_load((src / "agent.yaml").read_text(encoding="utf-8")).get("version")}})
    (dst / "agent.yaml").write_text(yaml.safe_dump(meta, sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"forked {a.source} -> agents/{a.new_id}\n"
          f"change anything inside it: rules.md, tuning.yaml (defaults and ranges), jobs.yaml, skills/*/SKILL.md, scripts, taxonomy.json.\n"
          f"point a brand at it: set `agent: {a.new_id}` in clients/<brand>/workspace.yaml")
    return 0


# ------------------------------------------------------------------ export

def cmd_export(a) -> int:
    src = AGENTS / a.agent_id
    meta = yaml.safe_load((src / "agent.yaml").read_text(encoding="utf-8"))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    z = out / f"{a.agent_id}-{meta.get('version', '0')}.zip"
    banned = (".env", ".duckdb", ".pyc")
    files = []
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for base in (src, REPO / "core"):
            for p in base.rglob("*"):
                if p.is_file() and not (set(p.parts) & SKIP) and not p.name.endswith(banned) and "clients" not in p.parts:
                    arc = p.relative_to(REPO)
                    zf.write(p, arc)
                    files.append(str(arc))
        manifest = {"agent": meta.get("id"), "name": meta.get("name"), "version": meta.get("version"),
                    "forked_from": meta.get("forked_from"), "built": str(date.today()), "files": len(files),
                    "install": ["unzip into an empty folder", "pip install -e .[dev]", "python -m core.pack init <brand> --agent " + a.agent_id,
                                "python -m core.pack doctor <brand>", "python -m core.pack run <brand>"]}
        zf.writestr("PACK.json", json.dumps(manifest, indent=2))
        zf.write(REPO / "pyproject.toml", "pyproject.toml")
    print(f"{z}  ({len(files)} files, no client data, no keys)")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["pull"]:  # flags pass straight through to the read-only puller
        from core.connect.meta_pull import main as pull
        rest = argv[1:]
        return pull([str(CLIENTS / rest[0]), *rest[1:]] if rest and not rest[0].startswith("-") else rest)
    ap = argparse.ArgumentParser(prog="python -m core.pack")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init")
    p.add_argument("brand")
    p.add_argument("--agent", default="d2c-meta-media-buyer")
    p.add_argument("--currency", default="INR")
    p.add_argument("--store", default="unknown", help="shopify, woocommerce, magento, custom, ...")
    p.set_defaults(fn=cmd_init)
    from core.pack.setup import add_parsers as add_setup
    add_setup(sub)
    from core.pack.intake import add_parsers as add_intake
    add_intake(sub)
    from core.pack.agency import cmd_brands, cmd_switch
    from core.pack.contracts import cmd_contracts
    from core.pack.manifest import cmd_manifest
    p = sub.add_parser("contracts")
    p.add_argument("--agent", default="d2c-meta-media-buyer")
    p.set_defaults(fn=cmd_contracts)
    p = sub.add_parser("brands")
    p.set_defaults(fn=cmd_brands)
    p = sub.add_parser("switch")
    p.add_argument("brand")
    p.set_defaults(fn=cmd_switch)
    from core.connect.sync import cmd_sync
    p = sub.add_parser("sync")
    p.add_argument("brand")
    p.add_argument("--plan", action="store_true", help="only write the Meta connector plan (what to fetch)")
    p.add_argument("--no-fetch", action="store_true", help="reload the warehouse from the landing files only")
    p.add_argument("--full", action="store_true", help="reload every row, not just new or changed ones")
    p.set_defaults(fn=cmd_sync)
    from core.connect.sku_costs import add_parser as add_costs
    add_costs(sub)
    from core.engine.cost_index import add_parser as add_cost_index
    add_cost_index(sub)
    from core.engine.account_history import add_parser as add_history
    add_history(sub)
    p = sub.add_parser("manifest")
    p.add_argument("--agent", default="d2c-meta-media-buyer")
    p.add_argument("--check", action="store_true")
    p.set_defaults(fn=cmd_manifest)
    p = sub.add_parser("doctor")
    p.add_argument("brand")
    p.set_defaults(fn=cmd_doctor)
    p = sub.add_parser("run")
    p.add_argument("brand")
    p.add_argument("--job", default="history_review")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("tune")
    p.add_argument("brand")
    p.add_argument("knob", nargs="?")
    p.add_argument("value", nargs="?")
    p.set_defaults(fn=cmd_tune)
    p = sub.add_parser("fork")
    p.add_argument("new_id")
    p.add_argument("--from", dest="source", default="d2c-meta-media-buyer")
    p.add_argument("--name")
    p.set_defaults(fn=cmd_fork)
    from core.pack.versions import add_parser as add_versions
    add_versions(sub)
    p = sub.add_parser("export")
    p.add_argument("agent_id")
    p.add_argument("--out", default="dist")
    p.set_defaults(fn=cmd_export)
    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except ValueError as e:          # a refusal (bad version, held replay, missing reason): say it plainly
        print(f"refused: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
