"""Structure, creatives and media through the Meta connector (core/connect/meta_structure.py, wired into
core/connect/meta_mcp.py): only new or edited objects and new assets are asked for, each is stored once, and a second
plan right after an ingest of the same data asks for nothing. Synthetic brand in tmp_path; the downloader is a fake,
so nothing here touches the network or Meta."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from core.connect import meta_mcp, meta_structure as ms
from core.connect.meta_pull import HEADERS, structure_headers

TODAY = date(2026, 12, 1)
ACCT = "act_111"
SPEND = "spend_2023_10_20_to_2026_11_19"
PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 50
JPG = b"\xff\xd8\xff" + b"j" * 40
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"v" * 60
OLD_UPDATED = "2026-11-10T10:00:00+0530"


def _csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([{c: r.get(c, "") for c in cols} for r in rows], columns=cols).to_csv(path, index=False)


def _brand(tmp_path: Path) -> Path:
    root = tmp_path / "brand"
    meta = root / "meta"
    h = structure_headers(date(2023, 10, 20), date(2026, 11, 19))
    _csv(meta / "campaigns.csv", h["campaigns.csv"], [
        {"campaign_id": "10", "campaign_name": "C10", "objective": "OUTCOME_SALES", "status": "ACTIVE", "budget_level": "CBO (campaign budget)",
         "daily_budget": "3000.0", "updated_time": OLD_UPDATED, SPEND: "1500.5", "n_adsets": "1.0", "n_ads": "1.0"},
        {"campaign_id": "11", "campaign_name": "C11 old", "objective": "OUTCOME_SALES", "status": "PAUSED", "updated_time": OLD_UPDATED,
         SPEND: "99.0"}])
    _csv(meta / "adsets.csv", h["adsets.csv"], [
        {"adset_id": "20", "adset_name": "S20", "campaign_id": "10", "campaign_name": "C10", "optimization_goal": "OFFSITE_CONVERSIONS",
         "is_dynamic_creative": "False", "age_min": "18", "updated_time": OLD_UPDATED, SPEND: "1500.5", "n_ads": "1.0",
         "budget_level": "CBO (campaign budget)", "objective": "OUTCOME_SALES"},
        {"adset_id": "21", "adset_name": "S21 old", "campaign_id": "11", "updated_time": OLD_UPDATED, SPEND: "99.0"}])
    _csv(meta / "ads.csv", h["ads.csv"], [
        {"ad_id": "30", "ad_name": "A30", "adset_id": "20", "campaign_id": "10", "campaign_name": "C10", "creative_id": "900",
         "status": "ACTIVE", "updated_time": OLD_UPDATED, SPEND: "1500.5"},
        {"ad_id": "31", "ad_name": "A31 old", "adset_id": "21", "campaign_id": "11", "creative_id": "901", "updated_time": OLD_UPDATED,
         SPEND: "99.0"}])
    _csv(meta / "creatives.csv", HEADERS["creatives.csv"], [
        {"ad_id": "30", "ad_name": "A30", "adset_id": "20", "campaign_id": "10", "campaign_name": "C10", "creative_id": "900",
         "creative_found": "True", "format": "single_image", "image_hash": "h900", "primary_text": "Old copy", "n_images": "1"},
        {"ad_id": "31", "ad_name": "A31 old", "adset_id": "21", "campaign_id": "11", "creative_id": "901", "creative_found": "True",
         "format": "single_image", "image_hash": "h901"}])
    daily = ["date_start", "date_stop", "month", "campaign_id", "adset_id", "ad_id", "ad_name", "spend"]
    _csv(meta / "insights_ad_daily.csv", daily, [
        {"date_start": "2026-11-28", "campaign_id": "10", "adset_id": "20", "ad_id": "30", "spend": "100"},
        {"date_start": "2026-11-29", "campaign_id": "12", "adset_id": "22", "ad_id": "32", "ad_name": "A32 new", "spend": "250"},
        {"date_start": "2026-10-01", "campaign_id": "11", "adset_id": "21", "ad_id": "39", "spend": "5"}])    # old: not recent
    acts = HEADERS["activity_log.csv"]
    _csv(meta / "activity_log.csv", acts, [
        {"datetime_ist": "2026-11-25 09:00", "event_type": "Ad set targeting updated", "object_id": "20"},   # edit: fetch 20
        {"datetime_ist": "2026-11-25 09:05", "event_type": "Ad status updated", "object_id": "30"},          # status: no
        {"datetime_ist": "2026-11-05 09:00", "event_type": "Campaign budget updated", "object_id": "10"},    # before the row
        {"datetime_ist": "2026-11-26 10:00", "event_type": "Campaign created", "object_id": "12"}])
    lib = root / "creative_library" / "media"
    (lib / "assets").mkdir(parents=True)
    (lib / "assets" / "h900.png").write_bytes(PNG)
    _csv(lib / "media_index.csv", ms.MEDIA_INDEX_COLS, [
        {"file": "media/assets/h900.png", "asset_id": "h900", "kind": "image", "sha256": "x", "bytes": "58"},
        {"file": "media/assets/h901.png", "asset_id": "h901", "kind": "image", "sha256": "y"}])
    (meta / ".sync_state.json").write_text(json.dumps({"structure_pulled_at": "2026-11-20 00:00"}), encoding="utf-8")
    return root


def _items(root: Path, names=("structure", "creatives", "media_images", "media_videos")) -> list[dict]:
    return [i for i in meta_mcp.plan(root, ACCT, today=TODAY)["items"] if i["item"] in names]


def _save(root: Path, item: dict, result: dict) -> None:
    inc = root / "meta" / "incoming"
    inc.mkdir(parents=True, exist_ok=True)
    (inc / f"{item['item']}_p{item['part']}.json").write_text(
        json.dumps({"plan_item": item["item"], "input": item["args"], "result_raw": json.dumps(result)}), encoding="utf-8")


def _entities(rows: list[dict]) -> dict:
    return {"ad_entities": json.dumps(rows)}


NEW_AD = {"id": "32", "name": "A32 new", "adset_id": "22", "adset_name": "S22", "campaign_id": "12", "campaign_name": "C12",
          "status": "ACTIVE", "effective_status": "ACTIVE", "creative_id": "902", "objective": "OUTCOME_SALES",
          "created_time": "2026-11-26T10:00:00+0530", "updated_time": "2026-11-26T10:00:00+0530"}
NEW_SET = {"id": "22", "name": "S22", "campaign_id": "12", "campaign_name": "C12", "status": "ACTIVE", "effective_status": "ACTIVE",
           "optimization_goal": "OFFSITE_CONVERSIONS", "is_dynamic_creative": False,
           "promoted_object": {"pixel_id": "77", "custom_event_type": "PURCHASE"},
           "targeting": {"age_min": 25, "age_max": 54, "genders": [2], "geo_locations": {"countries": ["IN"]},
                         "targeting_automation": {"advantage_audience": 1}},
           "created_time": "2026-11-26T10:00:00+0530", "updated_time": "2026-11-26T10:00:00+0530"}
EDITED_SET = {"id": "20", "name": "S20 renamed", "campaign_id": "10", "campaign_name": "C10", "status": "ACTIVE",
              "effective_status": "ACTIVE", "optimization_goal": "OFFSITE_CONVERSIONS", "is_dynamic_creative": False,
              "targeting": {"age_min": 30, "geo_locations": {"countries": ["IN"]}},
              "created_time": "2026-01-01T10:00:00+0530", "updated_time": "2026-11-25T09:00:30+0530"}
NEW_CAMP = {"id": "12", "name": "C12", "objective": "OUTCOME_SALES", "status": "ACTIVE", "effective_status": "ACTIVE",
            "daily_budget": {"value": "5000", "unit": "INR"}, "created_time": "2026-11-26T09:59:00+0530",
            "updated_time": "2026-11-26T10:00:00+0530"}


def _structure_round(root: Path) -> None:
    for it in _items(root, ("structure",)):
        lvl = it["args"]["level"]
        rows = {"campaign": [NEW_CAMP], "adset": [NEW_SET, EDITED_SET], "ad": [NEW_AD]}[lvl]
        _save(root, it, _entities([r for r in rows if r["id"] in it["args"]["object_ids"]]))


# ------------------------------------------------------------------ plan

def test_plan_asks_structure_only_for_new_and_edited_ids(tmp_path):
    root = _brand(tmp_path)
    items = _items(root, ("structure",))
    by = {i["args"]["level"]: i for i in items}
    assert by["ad"]["args"]["object_ids"] == ["32"]                   # new in the daily rows; 39 is too old to count
    assert by["adset"]["args"]["object_ids"] == ["20", "22"]          # 20 edited (targeting), 22 the new ad's parent
    assert by["campaign"]["args"]["object_ids"] == ["12"]             # 10's budget edit is older than its row; 11 untouched
    for i in items:
        assert i["tool"] == "ads_get_ad_entities" and i["why"] and "amount_spent" not in i["args"]["fields"]
        assert "targeting" in ms.STRUCT_FIELDS["adset"] and "filtering" not in i["args"]
    assert "edited" in by["adset"]["why"] and "new" in by["adset"]["why"]
    plan = meta_mcp.plan(root, ACCT, today=TODAY)
    assert plan["lookback_days"] == 7 and meta_mcp.LOOKBACK_DAYS == 7
    assert all(i.get("why") for i in plan["items"])


def test_ingest_upserts_structure_keeps_old_rows_and_column_order(tmp_path):
    root = _brand(tmp_path)
    meta = root / "meta"
    cols_before = {f: list(pd.read_csv(meta / f, nrows=0).columns) for f in ("campaigns.csv", "adsets.csv", "ads.csv")}
    _structure_round(root)
    st = meta_mcp.ingest(root, download=lambda u, c: b"", today=TODAY)["structure"]
    assert st["ad"]["added"] == 1 and st["adset"]["added"] == 1 and st["adset"]["changed"] == 1 and st["campaign"]["added"] == 1
    for f, cols in cols_before.items():
        assert list(pd.read_csv(meta / f, nrows=0).columns) == cols
    ads = pd.read_csv(meta / "ads.csv", dtype=str, keep_default_na=False).set_index("ad_id")
    assert list(ads.index) == ["30", "31", "32"] and ads.loc["32", "creative_id"] == "902"
    assert ads.loc["32", SPEND] == "0.0" and ads.loc["30", SPEND] == "1500.5"     # created after the window; held kept
    sets_ = pd.read_csv(meta / "adsets.csv", dtype=str, keep_default_na=False).set_index("adset_id")
    assert sets_.loc["20", "adset_name"] == "S20 renamed" and sets_.loc["20", "age_min"] == "30"
    assert sets_.loc["20", SPEND] == "1500.5" and sets_.loc["21", "adset_name"] == "S21 old"
    assert sets_.loc["22", "genders"] == "female" and sets_.loc["22", "geo_countries"] == "IN"
    assert sets_.loc["22", "advantage_audience"] == "1.0" and sets_.loc["22", "conversion_event"] == "PURCHASE"
    assert sets_.loc["22", "n_ads"] == "1.0" and sets_.loc["22", "budget_level"] == "CBO (campaign budget)"
    camps = pd.read_csv(meta / "campaigns.csv", dtype=str, keep_default_na=False).set_index("campaign_id")
    assert camps.loc["12", "daily_budget"] == "5000.0" and camps.loc["12", "n_adsets"] == "1.0" and camps.loc["12", "n_ads"] == "1.0"
    assert camps.loc["11", SPEND] == "99.0"
    state = json.loads((meta / ".sync_state.json").read_text(encoding="utf-8"))
    assert state["structure_pulled_at"] == "2026-11-26 10:00"
    assert not list((meta / "incoming").glob("*.json"))
    # the same data again: no structure call (the creative of the new ad is new, so that one is asked)
    assert _items(root, ("structure",)) == []


def test_ids_meta_does_not_return_are_not_asked_again(tmp_path):
    root = _brand(tmp_path)
    for it in _items(root, ("structure",)):
        _save(root, it, _entities([]))
    st = meta_mcp.ingest(root, today=TODAY)["structure"]
    assert st["not_returned"] == 4
    assert _items(root, ("structure",)) == []


def test_creatives_only_for_new_creative_ids_and_a_held_creative_is_copied(tmp_path):
    root = _brand(tmp_path)
    _structure_round(root)
    meta_mcp.ingest(root, today=TODAY)
    cre_items = _items(root, ("creatives",))
    assert [i["args"]["creative_ids"] for i in cre_items] == [["902"]] and cre_items[0]["tool"] == "ads_get_creatives"
    assert "object_story_spec" in cre_items[0]["args"]["fields"] and cre_items[0]["why"]
    _save(root, cre_items[0], {"ad_creatives": [{
        "id": "902", "name": "New creative", "status": "ACTIVE", "object_type": "VIDEO", "call_to_action_type": "SHOP_NOW",
        "object_story_spec": {"page_id": "5", "video_data": {"video_id": "v902", "message": "New copy", "title": "Headline",
                                                             "call_to_action": {"type": "SHOP_NOW", "value": {"link": "https://shop.example/x"}}}}}]})
    out = meta_mcp.ingest(root, today=TODAY)["creatives"]
    assert out["creatives"] == 1 and out["rows_added"] == 1
    cre = pd.read_csv(root / "meta" / "creatives.csv", dtype=str, keep_default_na=False).set_index("ad_id")
    assert cre.loc["32", "format"] == "video" and cre.loc["32", "primary_text"] == "New copy"
    assert cre.loc["32", "video_ids"] == "v902" and cre.loc["32", "destination_url"] == "https://shop.example/x"
    assert cre.loc["30", "primary_text"] == "Old copy" and ["ad_id", *cre.columns] == HEADERS["creatives.csv"]
    assert _items(root, ("creatives",)) == []
    # a new ad on a creative already held: its row is copied, nothing is asked
    ads = pd.read_csv(root / "meta" / "ads.csv", dtype=str, keep_default_na=False)
    extra = ads[ads.ad_id == "30"].assign(ad_id="33", ad_name="A33 dup")
    pd.concat([ads, extra]).to_csv(root / "meta" / "ads.csv", index=False)
    assert ms.sync_creative_rows(root, {}) == 1
    cre = pd.read_csv(root / "meta" / "creatives.csv", dtype=str, keep_default_na=False).set_index("ad_id")
    assert cre.loc["33", "creative_id"] == "900" and cre.loc["33", "primary_text"] == "Old copy" and cre.loc["33", "ad_name"] == "A33 dup"


# ------------------------------------------------------------------ the second hop and media

def test_media_plan_reads_creatives_saved_but_not_folded_in(tmp_path):
    root = _brand(tmp_path)
    _structure_round(root)
    meta_mcp.ingest(root, today=TODAY)
    cre_item = _items(root, ("creatives",))[0]
    (root / "outputs" / "sync").mkdir(parents=True, exist_ok=True)
    (root / "outputs" / "sync" / "meta_mcp_plan.json").write_text(json.dumps({"items": [cre_item]}), encoding="utf-8")
    _save(root, cre_item, {"ad_creatives": [{"id": "902", "object_type": "SHARE", "image_hash": "h902",
                                             "asset_feed_spec": {"images": [{"hash": "h900"}], "videos": [{"video_id": "v902"}]}}]})
    out = meta_mcp.media_plan(root, ACCT, today=TODAY)
    got = {i["item"]: i for i in out["items"]}
    assert set(got) == {"media_images", "media_videos"}                      # no creatives call: 902 is already saved
    assert got["media_images"]["args"]["hashes"] == ["h902"]                 # h900 is held: never fetched again
    assert got["media_images"]["tool"] == "ads_get_ad_images" and "download_url" in got["media_images"]["args"]["fields"]
    assert got["media_videos"]["args"]["video_ids"] == ["v902"] and "download_hd_url" in got["media_videos"]["args"]["fields"]
    assert got["media_images"]["args"]["ad_account_id"] == "111" and all(i["why"] for i in out["items"])
    saved = json.loads((root / "outputs" / "sync" / "meta_mcp_media_plan.json").read_text(encoding="utf-8"))
    assert len(saved["items"]) == 2
    main = json.loads((root / "outputs" / "sync" / "meta_mcp_plan.json").read_text(encoding="utf-8"))
    assert [i["item"] for i in main["items"]] == ["creatives", "media_images", "media_videos"]
    # the CLI writes the same file
    assert meta_mcp.main(["media-plan", str(root), "--account-id", ACCT]) == 0


def test_downloader_only_takes_meta_https_links_under_the_cap(monkeypatch):
    calls = []
    fake = lambda u, cap: calls.append(u) or b"x" * 10
    for bad in ("http://scontent.xx.fbcdn.net/a.jpg", "https://evilfbcdn.net/a.jpg", "https://fbcdn.net.evil.com/a.jpg",
                "https://example.com/a.jpg", "file:///c:/a.jpg"):
        with pytest.raises(ValueError):
            ms.fetch(fake, bad, "image")
        with pytest.raises(ValueError):
            ms.urllib_download(bad, 100)
    assert calls == []
    assert ms.fetch(fake, "https://scontent-ord5-1.xx.fbcdn.net/v/a.jpg", "image") == b"x" * 10
    assert ms.host_ok("https://video.xx.fbcdn.net/v.mp4") and ms.host_ok("https://www.facebook.com/x")
    monkeypatch.setitem(ms.CAPS, "image", 5)
    with pytest.raises(ValueError, match="cap"):
        ms.fetch(fake, "https://scontent.xx.fbcdn.net/a.jpg", "image")


def _media_round(root: Path, download) -> dict:
    _structure_round(root)
    meta_mcp.ingest(root, today=TODAY)
    _save(root, _items(root, ("creatives",))[0],
          {"ad_creatives": [{"id": "902", "object_type": "VIDEO", "image_hash": "h902",
                             "object_story_spec": {"video_data": {"video_id": "v902", "message": "m"}}}]})
    for it in meta_mcp.media_plan(root, ACCT, today=TODAY)["items"]:
        if it["item"] == "media_images":
            _save(root, it, {"ad_images": [{"hash": "h902", "name": "new.png", "width": 1080, "height": 1080,
                                            "url": "https://scontent.xx.fbcdn.net/u.png",
                                            "download_url": "https://scontent.xx.fbcdn.net/d.png"}]})
        else:
            _save(root, it, {"ad_videos": [{"id": "v902", "title": "Clip", "length": 12.5,
                                            "picture": "https://scontent.xx.fbcdn.net/p.jpg",
                                            "download_hd_url": "https://video.xx.fbcdn.net/v.mp4"}]})
    return meta_mcp.ingest(root, download=download, today=TODAY)


def test_media_is_downloaded_once_indexed_mapped_and_thumbnailed(tmp_path):
    root = _brand(tmp_path)
    got = []

    def fake(url, cap):
        got.append(url)
        return {"d.png": PNG, "p.jpg": JPG, "v.mp4": MP4}[url.rsplit("/", 1)[1]]
    st = _media_round(root, fake)
    assert sorted(u.rsplit("/", 1)[1] for u in got) == ["d.png", "p.jpg", "v.mp4"]       # the original, not url
    m = st["creatives"] if "media" not in st else st["media"]
    assert m["images_saved"] == 1 and m["videos_saved"] == 1 and m["pictures_saved"] == 1
    assets = root / "creative_library" / "media" / "assets"
    assert (assets / "h902.png").read_bytes() == PNG and (assets / "v902.mp4").read_bytes() == MP4
    assert (assets / "v902_picture.jpg").read_bytes() == JPG
    idx = pd.read_csv(root / "creative_library" / "media" / "media_index.csv", dtype=str, keep_default_na=False)
    assert list(idx.columns) == ms.MEDIA_INDEX_COLS and len(idx) == 5
    new = idx[idx.asset_id.isin(["h902", "v902"])].set_index("file")
    assert new.loc["media/assets/v902.mp4", "video_length_s"] == "12.5" and new.loc["media/assets/h902.png", "width"] == "1080"
    assert len(new.loc["media/assets/h902.png", "sha256"]) == 64
    am = pd.read_csv(root / "creative_library" / "media" / "ad_media.csv", dtype=str, keep_default_na=False).set_index("ad_id")
    assert set(am.loc["32", "local_files"].split("|")) == {"media/assets/h902.png", "media/assets/v902.mp4",
                                                           "media/assets/v902_picture.jpg"}
    assert am.loc["30", "local_files"] == "media/assets/h900.png"             # a held asset is only mapped
    thumbs = root / "outputs" / "report" / "img"
    assert (thumbs / "32.jpg").read_bytes() == JPG and (thumbs / "30.png").read_bytes() == PNG
    cre = pd.read_csv(root / "meta" / "creatives.csv", dtype=str, keep_default_na=False).set_index("ad_id")
    assert cre.loc["32", "video_lengths_s"] == "12.5"
    # the same data again: nothing new to ask, nothing downloaded again
    assert _items(root) == []
    assert meta_mcp.media_plan(root, ACCT, today=TODAY)["items"] == []
    # the console finds the new ad's media through ad_media.csv (it is not in the manifest)
    from core.console import explain
    files, man = explain._asset_files(root), explain._manifest(root)
    assert explain._media_for({"ad_id": "32"}, man, files) == ["h902", "v902"]
    assert explain._thumb_file(root, "32")[0] == "launch"


def test_a_failed_download_is_retried_a_few_nights_then_left(tmp_path):
    root = _brand(tmp_path)

    def boom(url, cap):
        raise OSError("link expired")
    st = _media_round(root, boom)["media"]
    assert st["failed"] == 2 and st["images_saved"] == 0
    state = json.loads((root / "meta" / ".sync_state.json").read_text(encoding="utf-8"))
    assert state["media_failed"]["h902"]["tries"] == 1 and "expired" in state["media_failed"]["h902"]["error"]
    assert {i["item"] for i in _items(root)} == {"media_images", "media_videos"}        # tried again tomorrow
    state["media_failed"] = {k: {"tries": ms.MEDIA_TRIES} for k in ("h902", "v902")}
    (root / "meta" / ".sync_state.json").write_text(json.dumps(state), encoding="utf-8")
    assert _items(root) == []


# ------------------------------------------------------------------ tagging asks Gemini once per asset

def test_tagging_never_labels_an_asset_twice(tmp_path, monkeypatch):
    from core import trace
    from core.console import explain, insights
    from core.test.test_desk_insights import _brand as desk_brand
    insights.clear_cache()
    monkeypatch.setattr(trace, "budget_gate", lambda root, what: None)
    explain.JOB.update(state="idle", failed=[])
    root = desk_brand(tmp_path)
    lib = root / "creative_library"
    (lib / "media" / "assets").mkdir(parents=True)
    (lib / "media" / "assets" / "abc123.jpg").write_bytes(JPG)
    # mapped by the nightly pull (ad_media.csv), not by the manifest
    (lib / "media" / "ad_media.csv").write_text("ad_id,creative_id,image_hashes,video_ids,local_files,mapped\n"
                                               "302,9,abc123,,media/assets/abc123.jpg,2026-12-01\n", encoding="utf-8")
    for d in ("tags", "tags_v2"):
        (lib / d).mkdir()
        (lib / d / "abc123.json").write_text(json.dumps({"angle": "craft_quality"}), encoding="utf-8")
    monkeypatch.setattr(insights, "gemini_key_present", lambda r=None: True)
    st = explain.status(root)
    assert st["taggable_ads"] == 1 and st["est_cost_usd"] == 0           # labelled already: costs nothing
    asked = []
    out = explain.run(root, 5, background=False, key="k", label_v1=lambda p: asked.append(p) or ({}, {}),
                      label_v2=lambda p: asked.append(p) or {}, rebuild=lambda r: {"ok": True, "rows": 1, "labelled": 1})
    assert out["state"] == "done" and asked == []
    insights.clear_cache()
