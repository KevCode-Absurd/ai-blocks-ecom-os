import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "offer_scan", ROOT / "agents/d2c-meta-media-buyer/skills/creative-intel/scripts/offer_scan.py")
os_ = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(os_)


def test_media_comes_from_disk_then_fresh_video_then_image_links(tmp_path):
    lib = tmp_path / "creative_library"
    (lib / "media" / "assets").mkdir(parents=True)
    (lib / "media" / "assets" / "v1.mp4").write_bytes(b"x")
    pd.DataFrame({"ad_id": ["A"], "local_files": ["media/assets/v1.mp4"]}).to_csv(lib / "manifest.csv", index=False)
    (lib / "media_links").mkdir()
    (lib / "media_links" / "videos_x.json").write_text(json.dumps(
        {"result_raw": json.dumps({"ad_videos": [{"id": "V2", "download_hd_url": "https://v/2"}, {"id": "V3"}]})}), encoding="utf-8")
    (lib / "media_links" / "images_x.json").write_text(json.dumps({"ad_images": [{"hash": "H1", "url": "https://i/1"}]}),
                                                       encoding="utf-8")
    local, links = os_.local_media(tmp_path), os_.fresh_links(tmp_path)
    row = lambda **k: SimpleNamespace(**{"ad_id": "Z", "video_ids": "", "image_hash": "", "image_url": None, **k})
    assert os_.media_for(row(ad_id="A"), local, links)[0] == "file"
    assert os_.media_for(row(video_ids="V2", image_hash="H1"), local, links) == ("url", "https://v/2")   # video wins
    assert os_.media_for(row(video_ids="V3", image_hash="H1"), local, links) == ("url", "https://i/1")   # no download link
    assert os_.media_for(row(video_ids="V9"), local, links) is None

    todo = pd.DataFrame({"ad_id": ["A", "B", "C", "D"], "video_ids": ["", "V9|V8", "", ""], "image_hash": ["", "", "H7", ""],
                         "image_url": [None] * 4})
    plan = os_.media_plan(tmp_path, todo, local, links, "act_1")
    assert plan["videos"] == 2 and plan["images"] == 1 and plan["ads_with_no_media_ids"] == 1 and plan["read_only"]
    assert {c["tool"] for c in plan["calls"]} == {"ads_get_ad_videos", "ads_get_ad_images"}
    assert next(c for c in plan["calls"] if c["tool"] == "ads_get_ad_images")["args"]["ad_account_id"] == "act_1"
