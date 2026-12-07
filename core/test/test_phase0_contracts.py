"""Phase 0 exit gate: contracts hold, the brand wall holds, and `init` makes a clean isolated workspace."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

import pytest
import yaml

import core.pack.__main__ as cli
from core.pack import contracts, manifest
from core.pack.agency import Agency, BrandScope, BrandWallError

REPO = Path(__file__).resolve().parents[2]
AGENT = "d2c-meta-media-buyer"
AGENT_DIR = REPO / "agents" / AGENT


# ------------------------------------------------------------------ contracts

def _agent_copy(tmp_path: Path, *files: str) -> Path:
    """Only the pack files a check reads (copying the whole pack made each test slower for nothing)."""
    a = tmp_path / AGENT
    a.mkdir()
    for f in files:
        shutil.copy2(AGENT_DIR / f, a / f)
    return a


def test_all_pack_contracts_pass():
    assert contracts.check_all(AGENT) == []


def test_tuning_cannot_loosen_a_hard_rule(tmp_path):
    a = _agent_copy(tmp_path, "tuning.yaml")
    t = yaml.safe_load((a / "tuning.yaml").read_text(encoding="utf-8"))
    t["decisions"]["max_scale_pct_48h"]["max"] = 35        # rules.md R4 says 20
    t["decisions"]["kill_floor_cpa_multiple"]["min"] = 1.0  # rules.md R5 says 1.5
    t["autonomy"]["level"]["choices"] = [1, 2, 3]
    (a / "tuning.yaml").write_text(yaml.safe_dump(t), encoding="utf-8")
    problems = " | ".join(contracts.check_tuning(a))
    assert "max_scale_pct_48h" in problems and "kill_floor_cpa_multiple" in problems and "autonomy.level" in problems


def test_tuning_default_outside_its_range_is_caught(tmp_path):
    a = _agent_copy(tmp_path, "tuning.yaml")
    t = yaml.safe_load((a / "tuning.yaml").read_text(encoding="utf-8"))
    t["creative"]["library_min_spend"]["value"] = 1
    (a / "tuning.yaml").write_text(yaml.safe_dump(t), encoding="utf-8")
    assert any("library_min_spend" in p for p in contracts.check_tuning(a))


def test_data_contract_requires_all_three_margin_tiers():
    d = yaml.safe_load((AGENT_DIR / "data_contract.yaml").read_text(encoding="utf-8"))
    assert list(d["inputs"]["cogs"]["tiers"]) == ["POAS_EXACT", "POAS_ESTIMATED", "ROAS_MER_FALLBACK"]


def test_data_contract_refuses_paths_outside_the_brand(tmp_path):
    a = _agent_copy(tmp_path, "data_contract.yaml")
    d = yaml.safe_load((a / "data_contract.yaml").read_text(encoding="utf-8"))
    d["inputs"]["meta_daily"]["files"] = ["../brand-01/meta/insights_campaign_daily.csv"]
    (a / "data_contract.yaml").write_text(yaml.safe_dump(d), encoding="utf-8")
    assert any("inside the brand folder" in p for p in contracts.check_data_contract(a))


def test_brand_list_rejects_bad_ids_and_duplicates(tmp_path):
    p = tmp_path / "brands.yaml"
    p.write_text(yaml.safe_dump({"version": 1, "brands": [
        {"id": "Brand A", "agent": AGENT, "currency": "INR", "store_platform": "shopify"},
        {"id": "b2", "agent": AGENT, "currency": "INR", "store_platform": "shopify"},
        {"id": "b2", "agent": AGENT, "currency": "XXX", "store_platform": "shopify"}]}), encoding="utf-8")
    problems = " | ".join(contracts.check_brands(p))
    assert "does not match" in problems and "unique" in problems and "XXX" in problems


# ------------------------------------------------------------------ manifest

def _mini_repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    ag = r / "agents" / AGENT
    ag.mkdir(parents=True)
    for f in ("agent.yaml", "rules.md", "validators.py", "tuning.yaml"):   # a few real pack files, not all of them
        shutil.copy2(AGENT_DIR / f, ag / f)
    (r / "core").mkdir(parents=True)
    (r / "core" / "engine.py").write_text("x = 1\n", encoding="utf-8")
    (r / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    return r


def test_manifest_is_deterministic_and_matches_agent_version():
    a, b = manifest.build(AGENT), manifest.build(AGENT)
    assert a == b
    assert a["version"] == yaml.safe_load((AGENT_DIR / "agent.yaml").read_text(encoding="utf-8"))["version"]
    assert "agents/d2c-meta-media-buyer/manifest.json" not in a["files"]


def test_manifest_never_lists_private_files(tmp_path):
    r = _mini_repo(tmp_path)
    ag = r / "agents" / AGENT
    (ag / ".env").write_text("META_ACCESS_TOKEN=secret\n", encoding="utf-8")
    (ag / "notes_PRIVATE.md").write_text("private\n", encoding="utf-8")
    (r / "core" / "cache.duckdb").write_bytes(b"\0")
    (r / "clients" / "brand-01").mkdir(parents=True)
    (r / "clients" / "brand-01" / "x.csv").write_text("a\n", encoding="utf-8")
    files = manifest.build(AGENT, r)["files"]
    assert not [f for f in files if f.endswith((".env", ".duckdb")) or "_PRIVATE." in f or f.startswith("clients/")]
    assert f"agents/{AGENT}/.env" not in files


def test_manifest_spots_a_changed_file_and_ignores_line_endings(tmp_path):
    r = _mini_repo(tmp_path)
    manifest.write(AGENT, r)
    d = manifest.diff(AGENT, r)
    assert d["added"] == d["removed"] == d["changed"] == []
    eng = r / "core" / "engine.py"
    eng.write_bytes(b"x = 1\r\n")                      # same text, Windows line endings
    assert manifest.diff(AGENT, r)["changed"] == []
    eng.write_text("x = 2\n", encoding="utf-8")        # real change
    assert manifest.diff(AGENT, r)["changed"] == ["core/engine.py"]


# ------------------------------------------------------------------ brand wall

def test_brand_scope_stays_inside_its_own_folder(tmp_path):
    clients = tmp_path / "clients"
    for b in ("brand-01", "brand-02"):
        (clients / b).mkdir(parents=True)
    s = BrandScope(clients, "brand-02")
    assert s.path("inputs/order_lines.csv") == (clients / "brand-02" / "inputs" / "order_lines.csv").resolve()
    assert s.warehouse.name == "warehouse.duckdb" and s.warehouse.parent == s.root
    with pytest.raises(BrandWallError, match="brand-01's data"):
        s.path("../brand-01/warehouse.duckdb")
    with pytest.raises(BrandWallError, match="outside its folder"):
        s.path("../../.env")
    with pytest.raises(BrandWallError):
        s.path(str(clients / "brand-01" / "warehouse.duckdb"))
    with pytest.raises(BrandWallError, match="brand-01's data"):
        s.check(clients / "brand-01" / "inputs")
    with pytest.raises(BrandWallError):
        BrandScope(clients, "../brand-01")


# ------------------------------------------------------------------ init + switcher (the exit gate)

def _tree_hash(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


def _init(brand, currency="INR", store="custom"):
    return cli.cmd_init(argparse.Namespace(brand=brand, agent=AGENT, currency=currency, store=store))


@pytest.fixture
def fake_repo(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "REPO", tmp_path)
    monkeypatch.setattr(cli, "CLIENTS", tmp_path / "clients")
    return tmp_path


def test_init_brand_02_is_clean_and_leaves_brand_01_untouched(fake_repo):
    assert _init("brand-01", store="custom_rails") == 0
    b1 = fake_repo / "clients" / "brand-01"
    (b1 / "inputs" / "order_lines.csv").write_text("order_id,price\n1,22875\n", encoding="utf-8")
    (b1 / "warehouse.duckdb").write_bytes(b"brand-01 warehouse")
    (b1 / ".env").write_text("META_ACCESS_TOKEN=brand-01-token\n", encoding="utf-8")
    before = _tree_hash(b1)

    assert _init("brand-02", store="shopify") == 0

    assert _tree_hash(b1) == before
    b2 = fake_repo / "clients" / "brand-02"
    for d in ("inputs", "meta", "creative_library", "knowledge", "outputs", "brand_brain"):
        assert (b2 / d).is_dir()
    ws = yaml.safe_load((b2 / "workspace.yaml").read_text(encoding="utf-8"))
    assert ws == {**ws, "brand": "brand-02", "agent": AGENT, "currency": "INR", "store_platform": "shopify"}
    assert not (b2 / ".env").exists() and not (b2 / "warehouse.duckdb").exists()
    assert not (b2 / "inputs" / "order_lines.csv").exists()
    # nothing of brand-01 was copied in
    assert "22875" not in "".join(p.read_text(encoding="utf-8", errors="ignore") for p in b2.rglob("*") if p.is_file())
    # nothing written outside clients/ and agency/
    assert sorted(p.name for p in fake_repo.iterdir()) == ["agency", "clients"]

    ag = Agency(fake_repo)
    assert ag.ids() == ["brand-01", "brand-02"] and ag.load()["mode"] == "agency"
    assert ag.active() == "brand-01"            # adding a brand never switches you silently
    assert contracts.check_brands(ag.file) == []


def test_init_twice_changes_nothing(fake_repo):
    assert _init("brand-02") == 0
    b2 = fake_repo / "clients" / "brand-02"
    (b2 / "brand_brain" / "01_identity.md").write_text("owner wrote this\n", encoding="utf-8")
    before = _tree_hash(fake_repo)
    assert _init("brand-02") == 0
    assert _tree_hash(fake_repo) == before


def test_init_refuses_bad_brand_store_and_currency(fake_repo):
    assert _init("Brand 02") == 1
    assert _init("../brand-01") == 1
    assert _init("brand-02", store="etsy-ish") == 1
    assert _init("brand-02", currency="RUPEES") == 1
    assert not (fake_repo / "clients").exists()


def test_switcher_moves_the_scope_and_refuses_unknown_brands(fake_repo):
    _init("brand-01")
    _init("brand-02")
    ag = Agency(fake_repo)
    assert ag.scope().root.name == "brand-01"
    ag.switch("brand-02")
    s = ag.scope()
    assert s.root.name == "brand-02"
    with pytest.raises(BrandWallError, match="brand-01's data"):
        s.path("../brand-01/warehouse.duckdb")
    with pytest.raises(BrandWallError, match="not in agency/brands.yaml"):
        ag.switch("brand-03")
    assert ag.active() == "brand-02"


def test_git_ignores_brand_data_and_private_files():
    ignore = (REPO / ".gitignore").read_text(encoding="utf-8")
    for rule in ("/clients/*", ".env", "/agency/brands.yaml", "/agency/active_brand", "/pack_versions/*", "*_PRIVATE.*", "*.duckdb"):
        assert rule in ignore.splitlines(), rule
    assert (REPO / "agency" / "brands.example.yaml").exists()
    assert (REPO / "pack_versions" / "README.md").exists()


def test_the_pack_names_no_client_brand():
    """The pack ships to every brand: no client's name may appear in agents/<agent>/ or core/ (tests aside)."""
    names = set()
    for bb in (REPO / "clients").glob("*/brand_brain.json"):
        data = json.loads(bb.read_text(encoding="utf-8"))
        n = (data.get("identity") or data).get("name")
        if n and len(n) > 2:
            names.add(n.split()[0].lower())
    if not names:
        return
    hits = []
    for root in (AGENT_DIR, REPO / "core"):
        for p in root.rglob("*"):
            if p.is_file() and p.suffix in {".py", ".md", ".yaml", ".json", ".csv", ".txt"} and "__pycache__" not in p.parts \
                    and "test" not in p.parts:
                text = p.read_text(encoding="utf-8", errors="ignore").lower()
                hits += [f"{p.relative_to(REPO).as_posix()}: {n}" for n in names if n in text]
    assert hits == []


# Older docs that still name a client, until the docs clean-up rewrites them. Take a line out once its file is
# clean, and never add one: a new file that names a client fails.
DOCS_STILL_NAMING_A_CLIENT: set[str] = set()
WALL_ROOTS = ("agents", "core", "knowledge", "docs", ".claude", "workers")
WALL_SUFFIX = {".py", ".md", ".yaml", ".yml", ".json", ".jsonl", ".csv", ".txt", ".toml", ".js", ".html", ".css",
               ".cmd", ".sh", ".ps1"}
WALL_SKIP = {"__pycache__", "node_modules", ".pytest_cache", ".wrangler"}


def test_no_client_name_in_code_tests_docs_or_knowledge():
    """No client brand in what the repo ships or keeps: core/ (tests too), agents/, knowledge/, docs/, .claude/,
    workers/ and the root files. Works without client folders (hashed names) and also checks the ones on this
    machine."""
    from core.test.conftest import name_hits

    files = [p for p in REPO.iterdir() if p.is_file() and p.suffix in WALL_SUFFIX]
    for r in WALL_ROOTS:
        files += [p for p in (REPO / r).rglob("*") if p.is_file() and p.suffix in WALL_SUFFIX
                  and not WALL_SKIP & set(p.parts) and p.name != ".embeddings.json"]
    hits = []
    for p in files:
        rel = p.relative_to(REPO).as_posix()
        if rel in DOCS_STILL_NAMING_A_CLIENT:
            continue
        found = name_hits(p.read_text(encoding="utf-8", errors="ignore"))
        if found:
            hits.append(f"{rel}: {', '.join(found)}")
    assert hits == []
