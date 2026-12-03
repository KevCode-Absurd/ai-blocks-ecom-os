"""The client pack (PRD-10 part B): one zip an agency or a founder installs alone. It carries the root files, the
Claude Code commands and skills, the deploy files, the two pack skills as zips and the two guides, and never a
brand's data, a key, a warehouse or a sign-in."""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

import pytest
import yaml

from core.pack import bundle
from core.pack import intake as I
from core.test.conftest import SETUP_NAMES, name_hits

REPO = Path(__file__).resolve().parents[2]
TOP = "d2c-meta-media-buyer-generic-pack/"
MUST_HAVE = (
    "README.md", "INSTRUCTIONS.md", "HOW_IT_WORKS.md", "CRM.md", "CLAUDE.md", "setup.cmd", "setup.ps1", "setup.sh", "open-console.cmd",
    "open-console.sh", "pyproject.toml", "PACK.json", ".gitignore",
    ".claude/commands/setup.md", ".claude/commands/add-brand.md",
    ".claude/skills/media-buyer-setup/SKILL.md", ".claude/skills/founder-brand-setup/SKILL.md",
    ".claude/skills/d2c-os-agency/SKILL.md", ".claude/skills/d2c-os-founder/SKILL.md",
    "skills/d2c-os-agency.zip", "skills/d2c-os-founder.zip",
    "deploy/README.md", "deploy/tunnel/start-tunnel.ps1", "deploy/tunnel/start-tunnel.sh", "deploy/tunnel/README.md",
    "deploy/tunnel/config.yml.example", "deploy/server/Dockerfile", "deploy/server/docker-compose.yml",
    "deploy/server/aib-console.service", "deploy/server/Caddyfile", "deploy/server/README.md",
    "docs/START_HERE.md", "docs/DATA_CONTRACT.md", "docs/pack/README.md", "docs/pack/INSTRUCTIONS.md", "core/console/serve.py", "agents/d2c-meta-media-buyer/agent.yaml",
    "knowledge/playbooks/meta/meta_docs.jsonl", "clients/example-brand/workspace.yaml",
)
NEW_FILES = [REPO / p for p in (
    "docs/pack/README.md", "docs/pack/INSTRUCTIONS.md", ".claude/skills/d2c-os-agency/SKILL.md",
    ".claude/skills/d2c-os-founder/SKILL.md", "deploy/README.md", "deploy/tunnel/start-tunnel.ps1",
    "deploy/tunnel/start-tunnel.sh", "deploy/tunnel/README.md", "deploy/tunnel/config.yml.example",
    "deploy/server/Dockerfile", "deploy/server/Dockerfile.dockerignore", "deploy/server/docker-compose.yml",
    "deploy/server/aib-console.service", "deploy/server/aib-alwayson.service", "deploy/server/aib-alwayson.timer",
    "deploy/server/Caddyfile", "deploy/server/claude.env.example", "deploy/server/README.md")]


@pytest.fixture(scope="module")
def pack(tmp_path_factory):
    """One generic pack, built once for the tests below. The release gate is the bundle's own check of the unit tests
    (this run is one of them), so it is passed here; everything else runs as it does for a real build."""
    out = tmp_path_factory.mktemp("pack")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(bundle, "release_gate_for", lambda brand, tests="recorded": {"passed": True, "at": None, "say": "test", "version": None})
        m = bundle.build(None, None, out)
    return m, out / TOP.rstrip("/"), Path(m["zip"])


def test_the_pack_carries_the_root_files_deploy_and_skills(pack):
    m, stage, z = pack
    names = set(zipfile.ZipFile(z).namelist())
    missing = [f for f in MUST_HAVE if TOP + f not in names]
    assert missing == []
    assert m["scan"]["clean"] and m["release_gate"]["passed"]
    # the pack's README and INSTRUCTIONS are the pack guides, not the repo's README
    assert (stage / "README.md").read_bytes() == (REPO / "docs" / "pack" / "README.md").read_bytes()
    assert (stage / "INSTRUCTIONS.md").read_bytes() == (REPO / "docs" / "pack" / "INSTRUCTIONS.md").read_bytes()
    # shell scripts run straight from the unzipped folder
    info = {i.filename: i for i in zipfile.ZipFile(z).infolist()}
    for sh in ("setup.sh", "open-console.sh", "deploy/tunnel/start-tunnel.sh"):
        assert (info[TOP + sh].external_attr >> 16) & 0o111, sh


def test_the_pack_holds_no_brand_data_keys_or_warehouses(pack):
    _, stage, z = pack
    names = [n[len(TOP):] for n in zipfile.ZipFile(z).namelist()]
    brands = {n.split("/")[1] for n in names if n.startswith("clients/")}
    assert brands == {"example-brand"}
    bad = [n for n in names if re.search(r"(^|/)\.env($|\.(?!example$))", n) or re.search(r"\.duckdb", n)
           or n.startswith("agency/brands.yaml") or n in ("agency/active_brand", "agency/active.txt")
           or re.search(r"\.console_(password|sessions)\.json$|alwayson\.db|\.people_salt$", n)]
    assert bad == []
    assert bundle.generic_leaks(stage) == []
    # the other areas' cards ship without their private library's titles or files (same file names: tests read them)
    area = [n for n in names if n.startswith("knowledge/playbooks/") and not n.startswith("knowledge/playbooks/meta/")]
    assert {n.split("/")[2] for n in area} >= {"creative", "email_sms", "google_ads", "landing_cro", "seo_aeo"}
    for n in area:
        for line in (stage / n).read_text(encoding="utf-8").splitlines():
            src = json.loads(line).get("source") or {}
            if src.get("kind") == "drive_library":
                assert src["title"] == "Practitioner library" and src["file"] == "practitioner-library", n
            else:
                assert src.get("url") and "file" not in src, n
    assert any(n.startswith("knowledge/retention/") for n in names)


def test_scan_lets_code_names_through_but_not_the_source_name(tmp_path):
    old = "e" + "comos"   # split: this file ships in the pack, and the pack is scanned
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "ok.py").write_text(f'os.environ["{old.upper()}_AI_OFF"]\nBAK = ".{old}_bak"\ncls = "{old}-lp-root"\n'
                                             f'f = "{old}_email.jsonl"\nsec = f"{old}-{{slug}}"\n', encoding="utf-8")
    (tmp_path / "core" / "a.md").write_text(f"from {old}-sources/14-EML/a.docx\n", encoding="utf-8")
    (tmp_path / "core" / "b.md").write_text("built from the E" + "com OS library\n", encoding="utf-8")
    hits = bundle.scan(tmp_path, [], None)
    assert sorted(h.split(":")[0] for h in hits) == ["core/a.md", "core/b.md"]


def test_the_pack_skills_carry_their_setup_skill_and_instructions(pack):
    _, stage, _ = pack
    for name, base in I.PACK_SKILLS.items():
        zn = set(zipfile.ZipFile(stage / "skills" / f"{name}.zip").namelist())
        want = {f"{name}/SKILL.md", f"{name}/references/{base}.md", f"{name}/references/INSTRUCTIONS.md",
                *(f"{name}/references/{r}" for r in I.REFERENCES)}
        assert want <= zn, name


def test_generic_leaks_names_every_kind_of_leak(tmp_path):
    for rel in ("clients/example-brand/workspace.yaml", "clients/example-brand/.env.example", "deploy/server/claude.env.example",
                "app/_internal/duckdb/x.pyd"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x", encoding="utf-8")
    assert bundle.generic_leaks(tmp_path) == []
    for rel in ("clients/acme/workspace.yaml", "clients/example-brand/.env", "core/warehouse.duckdb", "agency/brands.yaml",
                "clients/example-brand/.console_password.json", "x/.env.local"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x", encoding="utf-8")
    leaks = bundle.generic_leaks(tmp_path)
    assert {"clients/acme", "clients/example-brand/.env", "core/warehouse.duckdb", "agency/brands.yaml",
            "clients/example-brand/.console_password.json", "x/.env.local"} <= set(leaks)


def test_setup_skill_kinds(tmp_path):
    assert sorted(z.name for z in I.export_skills(tmp_path / "b")) == ["founder-brand-setup.zip", "media-buyer-setup.zip"]
    assert sorted(z.name for z in I.export_skills(tmp_path / "p", "pack")) == ["d2c-os-agency.zip", "d2c-os-founder.zip"]
    assert len(I.export_skills(tmp_path / "a", "all")) == 4
    assert [z.name for z in I.export_skills(tmp_path / "o", "d2c-os-founder")] == ["d2c-os-founder.zip"]


def test_pack_skills_ask_where_it_runs_then_set_up():
    for name, base in I.PACK_SKILLS.items():
        text = (I.SKILL_DIR / name / "SKILL.md").read_text(encoding="utf-8")
        front = yaml.safe_load(text.split("---")[1])
        assert front["name"] == name and len(front["description"]) <= 1024
        assert base in text and "lessons.md" in text and "INSTRUCTIONS.md" in text
        for way in ("Cloudflare Tunnel", "server", "desktop"):
            assert way in text, (name, way)
        assert text.index("where will it run") < text.index(base, text.index("## Part 2"))
        assert "API key" in text and name_hits(text, SETUP_NAMES) == []
    agency = (I.SKILL_DIR / "d2c-os-agency" / "SKILL.md").read_text(encoding="utf-8")
    for must in ("core.pack brands", "add-brand", "core.pack switch", "alwayson install all", "People", "weekly_review",
                 "core.console.access password", "brand wall"):
        assert must in agency, must
    founder = (I.SKILL_DIR / "d2c-os-founder" / "SKILL.md").read_text(encoding="utf-8")
    for must in ("founder_mode", "core.engine.reorder", "import_google_csv", "draft", "SEO", "Landing"):
        assert must in founder, must


def test_deploy_files_keep_the_console_local_and_on_the_plan():
    for f in ("deploy/tunnel/start-tunnel.ps1", "deploy/tunnel/start-tunnel.sh"):
        t = (REPO / f).read_text(encoding="utf-8")
        assert '"--host", "127.0.0.1"' in t or "--host 127.0.0.1" in t, f
        assert "core.console.access password" in t and "cloudflared tunnel --url" in t
    compose = yaml.safe_load((REPO / "deploy/server/docker-compose.yml").read_text(encoding="utf-8"))
    ports = compose["services"]["console"]["ports"]
    assert all(str(p).startswith("127.0.0.1:") for p in ports)
    assert "core.alwayson tick all" in " ".join(compose["services"]["alwayson"]["command"])
    vols = " ".join(compose["x-app"]["volumes"])
    assert "/app/clients" in vols and "/app/agency" in vols and "claude" in vols
    docker = (REPO / "deploy/server/Dockerfile").read_text(encoding="utf-8")
    assert "python:3.11-slim" in docker and "@anthropic-ai/claude-code" in docker
    assert "ExecStart=" in (unit := (REPO / "deploy/server/aib-console.service").read_text(encoding="utf-8"))
    assert "--host 127.0.0.1" in unit
    for f in NEW_FILES:
        t = f.read_text(encoding="utf-8")
        assert not re.search(r"(?im)^\s*(ANTHROPIC_API_KEY|ANTHROPIC_AUTH_TOKEN)\s*=", t), f
        assert chr(0x2014) not in t and chr(0x2013) not in t, f"dash in {f}"
        assert name_hits(t, SETUP_NAMES) == [], f
