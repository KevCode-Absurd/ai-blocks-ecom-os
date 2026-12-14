"""Skills library (core/console/skills_library.py, core/library): the catalog matches its files, and install only ever
touches what it put there. Claude's folder is a temp folder in every test."""

import io
import json
import re
import zipfile

import pytest

from core.console import desk_routes
from core.console import skills_library as sl

OWNER = {"by": "Owner", "role": "owner"}


@pytest.fixture
def claude(tmp_path, monkeypatch):
    d = tmp_path / "claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(d))
    return d


def by(kind):
    return [x for x in sl.catalog()["items"] if x["type"] == kind]


def test_every_item_has_its_file_shelf_and_picture():
    cat = sl.catalog()
    ui = sl.LIB.parents[0] / "console" / "ui" / "library"
    ids = [x["id"] for x in cat["items"]]
    assert len(ids) == len(set(ids))
    js = (ui.parent / "screens" / "library.js").read_text(encoding="utf-8")
    drawn = set(re.findall(r"^ {4}([a-z]+): \(", js[js.index("const DRAW"): js.index("function picture")], re.M))
    for it in cat["items"]:
        assert sl._main_file(it).is_file(), it["id"]
        assert it["cat"] in cat["cats"] and it["title"] and it["what"] and it["need"] and it["get"], it["id"]
        t = it["thumb"]
        assert (ui / f"agent-{it['id']}.webp").is_file() if t == "agent" else (ui / f"{t[3:]}.webp").is_file() if t.startswith("ex:") else t in drawn, (it["id"], t)
    assert sorted(c for g in cat["groups"] for c in g["cats"]) == sorted(cat["cats"])
    assert all(i in ids for i in cat["start"])


def test_files_are_listed_and_steps_exist():
    ids = {k: {x["id"] for x in by(k)} for k in ("skill", "prompt", "agent", "workflow")}
    assert {p.parent.name for p in sl.LIB.glob("skills/*/SKILL.md")} == ids["skill"]
    assert {p.stem for p in sl.LIB.glob("prompts/*.txt")} == ids["prompt"]
    assert {p.stem for p in sl.LIB.glob("agents/*.md")} == ids["agent"]
    assert {p.parent.name for p in sl.LIB.glob("workflows/*/SKILL.md")} == ids["workflow"]
    for w in by("workflow"):
        text = sl._main_file(w).read_text(encoding="utf-8")
        for s in w["steps"]:
            assert s["id"] in ids[s["type"]] and f"steps/{s['id']}.md" in text
        assert "clear yes" in text, w["id"]
    for a in by("agent"):
        assert set(a["skills"]) <= ids["skill"], a["id"]


def test_plain_text_and_nothing_private():
    for f in [*sl.LIB.rglob("*.md"), *sl.LIB.rglob("*.txt"), sl.LIB / "catalog.json"]:
        t = f.read_text(encoding="utf-8")
        assert "\u2014" not in t, f
        assert not re.search(r"tools/quality|ask-knowledge|[A-Z]:\\\\?Users", t, re.I), f


def test_front_matter_reads_as_a_skill():
    for it in [*by("skill"), *by("workflow"), *by("agent")]:
        fm = sl.front_matter(sl._main_file(it).read_text(encoding="utf-8"))
        assert fm["name"] == it["id"] and fm.get("description"), it["id"]


@pytest.mark.parametrize("kind", ["skill", "workflow", "agent", "prompt"])
def test_install_then_remove_leaves_nothing(claude, kind):
    it = by(kind)[0]
    assert sl.status(it) == ""
    d = sl.library_install(None, {"id": it["id"]}, OWNER)
    assert d["installed"] == "yes" and sl.status(it) == "yes"
    target, _ = sl._target(it)
    assert target.exists() and str(target).startswith(str(claude))
    if kind == "agent":
        home = sl.home() / "agents" / it["id"] / "skills"
        assert {p.name for p in home.iterdir()} == set(it["skills"])
        assert home.as_posix() in target.read_text(encoding="utf-8") and "{SKILLS_DIR}" not in target.read_text(encoding="utf-8")
    if kind == "workflow":
        assert len(list((target / "steps").glob("*.md"))) == len({s["id"] for s in it["steps"]})
    sl.library_install(None, {"id": it["id"]}, OWNER)   # again is fine: it replaces its own copy
    sl.library_remove(None, {"id": it["id"]}, OWNER)
    assert not target.exists() and sl.status(it) == ""


def test_a_skill_the_person_already_had_is_never_touched(claude):
    it = by("skill")[0]
    mine = claude / "skills" / it["id"] / "SKILL.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("my own", encoding="utf-8")
    assert sl.status(it) == "other"
    for act in (sl.library_install, sl.library_remove):
        with pytest.raises(ValueError):
            act(None, {"id": it["id"]}, OWNER)
    assert mine.read_text(encoding="utf-8") == "my own"


def test_unknown_or_path_ids_are_refused(claude):
    for bad in ("", "../../etc", "own-nothing"):
        with pytest.raises(ValueError):
            sl.library_file(None, {"id": bad}, OWNER)


def test_zip_opens_and_holds_the_skill(claude):
    it = by("workflow")[0]
    data, ctype, name = sl.library_zip(None, {"id": it["id"]}, {"role": "viewer"})
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert ctype == "application/zip" and name == f"{it['id']}.zip" and f"{it['id']}/SKILL.md" in names


def test_own_folder_is_read_in_place(claude, tmp_path):
    src = tmp_path / "bought" / "pack" / "podcast-ad"
    (src / "refs").mkdir(parents=True)
    (src / "SKILL.md").write_text("---\nname: Podcast Ad\ndescription: >\n  Writes a podcast style video ad. Use it for UGC.\n---\nbody", encoding="utf-8")
    (src / "refs" / "a.txt").write_text("ref", encoding="utf-8")
    with pytest.raises(ValueError):
        sl.library_folder(None, {"path": str(tmp_path / "nope")}, OWNER)
    assert sl.library_folder(None, {"path": str(tmp_path / "bought")}, OWNER)["found"] == 1
    it = sl.own_items()[0]
    assert it["id"] == "own-podcast-ad" and it["cat"] == "video-ads" and it["what"] == "Writes a podcast style video ad."
    sl.library_install(None, {"id": it["id"]}, OWNER)
    assert (claude / "skills" / "podcast-ad" / "refs" / "a.txt").is_file()
    (sl.home() / "library_notes.json").write_text(json.dumps([{"name": "podcast-ad", "title": "Podcast ad", "cat": "video-ads", "what": "Plain words."}]), encoding="utf-8")
    assert sl.own_items()[0]["title"] == "Podcast ad"
    assert sl.library(None, {}, OWNER)["folders"] and not sl.library(None, {}, {"role": "viewer"})["folders"]
    sl.library_folder(None, {"path": str(tmp_path / "bought"), "on": False}, OWNER)
    assert sl.own_items() == [] and (src / "SKILL.md").is_file()


def test_only_the_owner_can_write():
    for name in ("install", "remove", "folder"):
        assert desk_routes.post_role(f"desk/library/{name}") == "owner"
