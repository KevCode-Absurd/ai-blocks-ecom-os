"""First-run setup: one brand or an agency, the brand folder it makes, and the checklist it reads back."""

from argparse import Namespace

import pytest
import yaml

import core.pack.__main__ as cli
from core.pack import setup
from core.pack.agency import Agency, BrandWallError


def ns(**kw):
    base = dict(who="owner", agency_name=None, brand_name="Lumen Skin", brand_id=None, store="shopify", currency="INR",
                account="1234567890", website="https://lumen.example", agent="d2c-meta-media-buyer", yes=True)
    base.update(kw)
    a = Namespace(**base)
    a.brand_id = a.brand_id or setup.slug(a.brand_name)
    return a


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "clients").mkdir()
    monkeypatch.setattr(cli, "REPO", tmp_path)
    monkeypatch.setattr(cli, "CLIENTS", tmp_path / "clients")
    return tmp_path


def test_slug():
    assert setup.slug("Lumen Skin & Co.") == "lumen-skin-co"
    assert setup.slug("!") == ""


def test_owner_setup_makes_one_private_brand(repo):
    r = setup.make_brand(ns(), repo=repo)
    ws = repo / "clients" / "lumen-skin"
    assert r["brand"] == "lumen-skin" and ws.is_dir()
    assert Agency(repo).active() == "lumen-skin"
    assert Agency(repo).load()["mode"] == "single_brand"
    conn = yaml.safe_load((ws / "connections.yaml").read_text(encoding="utf-8"))
    assert conn["meta"]["account_id"] == "act_1234567890"
    env = (ws / ".env").read_text(encoding="utf-8")
    assert "META_ACCESS_TOKEN=\n" in env          # an empty slot, never a value
    assert yaml.safe_load((ws / "workspace.yaml").read_text(encoding="utf-8"))["name"] == "Lumen Skin"


def test_agency_stays_an_agency_and_drops_the_demo_brand(repo):
    (repo / "clients" / "example-brand").mkdir()
    Agency(repo).register("example-brand", currency="INR", store="shopify", agent="d2c-meta-media-buyer")
    setup.make_brand(ns(who="agency", agency_name="North Media"), repo=repo)
    ag = Agency(repo)
    assert ag.load()["mode"] == "agency"           # one brand so far, still an agency
    assert ag.ids() == ["lumen-skin"]
    setup.make_brand(ns(who="agency", brand_name="Oak Coffee", account=None), repo=repo)
    assert ag.ids() == ["lumen-skin", "oak-coffee"] and ag.active() == "oak-coffee"
    b = setup.brands(repo / "clients" / "oak-coffee")
    assert b["who"] == "agency" and b["agency"] == "North Media" and b["current"] == "oak-coffee"
    assert [x["label"] for x in b["brands"]] == ["Lumen Skin", "Oak Coffee"]


def test_checklist_reads_progress_from_files(repo):
    setup.make_brand(ns(), repo=repo)
    ws = repo / "clients" / "lumen-skin"
    c = setup.checklist(ws)
    assert c["done"] == 1 and c["next"]["id"] == "meta_access" and not c["ready"]
    (ws / ".env").write_text("META_ACCESS_TOKEN=abc123\n", encoding="utf-8")
    (ws / "meta" / "campaigns.csv").write_text("id\n1\n", encoding="utf-8")
    c = setup.checklist(ws)
    assert c["done"] == 3 and c["next"]["id"] == "orders"
    assert "abc123" not in str(c)                  # the checklist never carries a key


def test_bad_inputs_are_refused(repo):
    with pytest.raises(BrandWallError):
        setup.make_brand(ns(store="etsy-ish"), repo=repo)
    with pytest.raises(BrandWallError):
        setup.make_brand(ns(brand_id="../escape"), repo=repo)
