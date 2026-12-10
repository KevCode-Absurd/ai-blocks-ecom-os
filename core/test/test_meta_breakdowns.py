"""Breakdown files through the Meta connector (core/connect/meta_breakdowns.py), and three fixes to the connector sync
(core/connect/meta_mcp.py, meta_structure.py, mcp_capture.py): campaign repairs land before ad and placement backfills,
the media-plan hop asks for the structure of new ads, catalogue results are accepted by the transcript capture, and a
one-time creative backfill covers every ad that ever spent.

Synthetic brand: campaigns 1 and 2 (ads a1, a2) spend 50 a day each from 20 Aug to 1 Nov 2026; today is 2 Nov, so
August and September are backfill months and October-November the nightly window. Nothing touches the network.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd

from core.connect import landing, meta_breakdowns as mb, meta_mcp, meta_structure as ms
from core.connect.mcp_capture import _is_connector_result
from core.connect.meta_pull import HEADERS, structure_headers

TODAY = date(2026, 11, 2)
ACCT = "act_1"
DAYS = pd.date_range("2026-08-20", "2026-11-01").strftime("%Y-%m-%d")


def _brand(tmp_path: Path) -> Path:
    root = tmp_path / "brand-bd"
    meta = root / "meta"
    meta.mkdir(parents=True)
    base = pd.DataFrame({"date_start": DAYS, "date_stop": DAYS, "month": [d[:7] for d in DAYS]})
    base.assign(spend=100.0, impressions=1000).to_csv(meta / "insights_account_daily.csv", index=False)
    pd.concat([base.assign(campaign_id=c, campaign_name=f"C{c}", spend=50.0) for c in ("1", "2")]).to_csv(
        meta / "insights_campaign_daily.csv", index=False)
    pd.concat([base.assign(campaign_id=c, adset_id=f"s{c}", ad_id=f"a{c}", ad_name=f"A{c}", spend=50.0)
               for c in ("1", "2")]).to_csv(meta / "insights_ad_daily.csv", index=False)
    return root


def _win(since: str, until: str) -> list[tuple[str, str, str]]:
    """Monthly buckets of a window, as the connector returns them for time_increment=monthly."""
    out = []
    for s, e in meta_mcp._month_windows(date.fromisoformat(since), date.fromisoformat(until)):
        out.append((str(s), str(e), str(s)[:7]))
    return out


def _spend(month: str) -> float:
    return float(sum(1 for d in DAYS if d.startswith(month)) * 50)   # one campaign's (or ad's) month


def _save(root: Path, item: str, part: int, since: str, until: str, ents: list[dict], breakdowns: list[str]) -> None:
    inc = root / "meta" / "incoming"
    inc.mkdir(exist_ok=True)
    args = {"time_range": json.dumps({"since": since, "until": until}), "breakdowns": breakdowns, "time_increment": "monthly"}
    (inc / f"{item}_p{part}.json").write_text(json.dumps({"plan_item": item, "input": args,
                                                          "result_raw": json.dumps({"ad_entities": json.dumps(ents)})}))


def _money(v) -> dict:
    return {"value": str(v), "unit": "INR"}


def _answers(root: Path, plan: dict, short: set[str] = frozenset()) -> None:
    """Answer every breakdown call of the plan with rows that add up to the daily files (minus `short` months)."""
    for it in plan["items"]:
        if not it["item"].startswith("bd_"):
            continue
        spec, bds = mb.ITEMS[it["item"]], it["args"]["breakdowns"]
        ents = []
        for s, e, m in _win(*it["window"]):
            if m in short:
                continue
            for c in ("1", "2"):
                if spec["level"] == "ad_account" and c == "2":
                    continue
                total = _spend(m) * (2 if spec["level"] == "ad_account" else 1)
                for v, share in (("a", 0.6), ("b", 0.4)):
                    row = {"date_start": s, "date_stop": e, "amount_spent": _money(round(total * share, 2)),
                           "impressions": "100", "omni_purchase": "1", "omni_purchase_values": _money(300),
                           "cost_per_video_view": _money(2) if spec["level"] == "ad" else None,
                           "video_play_actions": "10", "attribution_setting": "1d_view_7d_click"}
                    if spec["level"] == "campaign":
                        row |= {"id": c, "name": f"C{c}"}
                    elif spec["level"] == "ad":
                        row |= {"id": f"a{c}", "name": f"A{c}", "campaign_id": c, "adset_id": f"s{c}"}
                    for b in bds:
                        row[b] = f"{b}-{v}" if spec["bd"] != "asset" else f"9{c}{ord(v)}"
                    ents.append(row)
            # the connector pads with zero rows; they never land
            ents.append({"date_start": s, "date_stop": e, "amount_spent": _money(0), "impressions": "0",
                         **{b: "null" for b in bds}})
        _save(root, it["item"], it["part"], *it["window"], ents, bds)


def _bd_items(plan: dict) -> list[dict]:
    return [i for i in plan["items"] if i["item"].startswith("bd_")]


# ------------------------------------------------------------------ plan

def test_first_plan_backfills_each_month_then_asks_the_last_two_months_together(tmp_path):
    root = _brand(tmp_path)
    items = _bd_items(meta_mcp.plan(root, ACCT, today=TODAY))
    by = {}
    for i in items:
        by.setdefault(i["item"], []).append(i)
    assert set(by) == set(mb.ITEMS)                       # no lifetime file yet: placement and asset are planned too
    wins = [tuple(i["window"]) for i in by["bd_account_region"]]
    assert wins == [("2026-08-20", "2026-08-31"), ("2026-09-01", "2026-09-30"), ("2026-10-01", "2026-11-01")]
    assert [i["backfill"] for i in by["bd_account_region"]] == [True, True, False]
    a = by["bd_account_age_gender"][0]["args"]
    assert a["level"] == "ad_account" and "filtering" not in a and a["time_increment"] == "monthly"
    assert a["breakdowns"] == ["age", "gender"] and "reach" in a["fields"]
    c = by["bd_campaign_device"][0]["args"]
    assert c["filtering"][0]["field"] == "amount_spent" and {"id", "name", "attribution_setting"} <= set(c["fields"])
    assert "3_second_video_plays" not in by["bd_ad_age_gender"][0]["args"]["fields"]       # no ad-level 3s plays
    assets = [i["args"]["breakdowns"] for i in by["bd_ad_asset"]]
    assert len(assets) == 12 and assets[:4] == [["body_asset"], ["title_asset"], ["image_asset"], ["video_asset"]]
    assert "cost_per_video_view" in by["bd_ad_asset"][3]["args"]["fields"]
    assert "cost_per_video_view" not in by["bd_ad_asset"][0]["args"]["fields"]


def test_ingest_lands_the_token_route_files_and_months_that_add_up_are_not_asked_again(tmp_path):
    root = _brand(tmp_path)
    _answers(root, meta_mcp.plan(root, ACCT, today=TODAY))
    s = meta_mcp.ingest(root, today=TODAY)
    meta = root / "meta"
    for item, spec in mb.ITEMS.items():
        assert s[item]["months_done"] == ["2026-08", "2026-09", "2026-10", "2026-11"], item
        if spec["file"]:
            df = landing.read(meta / spec["file"])
            assert list(df.columns) == HEADERS[spec["file"]]                  # same header as the token route
            assert "null" not in set(df[mb.BD[spec["bd"]][0]])                # padding rows never land
    ag = landing.read(meta / "insights_campaign_monthly_by_age_gender.csv")
    sep = ag[ag.month == "2026-09"]
    assert pd.to_numeric(sep.spend).sum() == 2 * _spend("2026-09") and len(sep) == 4
    assert sep.date_start.min() == "2026-09-01" and sep.date_stop.max() == "2026-09-30"
    aug = landing.read(meta / "insights_account_monthly_by_device.csv")
    assert set(aug[aug.month == "2026-08"].date_start) == {"2026-08-20"}    # a month clipped to the first day
    nxt = _bd_items(meta_mcp.plan(root, ACCT, today=TODAY))
    assert {tuple(i["window"]) for i in nxt} == {("2026-10-01", "2026-11-01")}
    assert len(nxt) == 8 + 4 + 4  # eight monthly items, assets with one per asset type, four by-day items (PRD 25)
    d = next(i for i in nxt if i["item"] == "bd_campaign_age_gender_daily")["args"]
    assert d["time_increment"] == "1" and d["breakdowns"] == ["age", "gender"]
    dd = landing.read(meta / "insights_campaign_daily_by_device.csv")
    assert list(dd.columns) == HEADERS["insights_campaign_daily_by_device.csv"] and len(dd)


def test_a_short_month_is_asked_again_then_accepted_after_a_second_short_answer(tmp_path):
    root = _brand(tmp_path)
    _answers(root, meta_mcp.plan(root, ACCT, today=TODAY), short={"2026-09"})
    s = meta_mcp.ingest(root, today=TODAY)
    assert s["bd_campaign_region"]["short_months"] == ["2026-09"] and "2026-09" not in s["bd_campaign_region"]["months_done"]
    again = [i for i in _bd_items(meta_mcp.plan(root, ACCT, today=TODAY)) if i["item"] == "bd_campaign_region"]
    assert [tuple(i["window"]) for i in again] == [("2026-09-01", "2026-09-30"), ("2026-10-01", "2026-11-01")]
    # assets have no daily total to add up to: landed is done, even an empty month
    assert not any(i["backfill"] for i in _bd_items(meta_mcp.plan(root, ACCT, today=TODAY)) if i["item"] == "bd_ad_asset")
    _answers(root, {"items": again[:1]}, short={"2026-09"})
    meta_mcp.ingest(root, today=TODAY)
    st = json.loads((root / "meta" / ".sync_state.json").read_text())
    assert st["bd_short"]["bd_campaign_region"]["accepted"] == ["2026-09"]
    last = [i for i in _bd_items(meta_mcp.plan(root, ACCT, today=TODAY)) if i["item"] == "bd_campaign_region"]
    assert [tuple(i["window"]) for i in last] == [("2026-10-01", "2026-11-01")]


def test_lifetime_files_sum_the_months_and_are_left_alone_when_another_pull_wrote_them(tmp_path):
    root = _brand(tmp_path)
    _answers(root, meta_mcp.plan(root, ACCT, today=TODAY))
    meta_mcp.ingest(root, today=TODAY)
    meta = root / "meta"
    life = landing.read(meta / "insights_ad_lifetime_by_placement.csv")
    assert list(life.columns) == HEADERS["insights_ad_lifetime_by_placement.csv"]
    a1 = life[(life.ad_id == "a1") & (life.publisher_platform == "publisher_platform-a")].iloc[0]
    total = sum(_spend(m) for m in ("2026-08", "2026-09", "2026-10", "2026-11"))
    assert float(a1.spend) == round(total * 0.6, 2) and a1.purchases == "4"              # four months summed
    assert float(a1.video_3s_plays_derived) == sum(round(round(_spend(m) * 0.6, 2) / 2)
                                                   for m in ("2026-08", "2026-09", "2026-10", "2026-11"))
    assert float(a1.cost_per_3s_play) == 2.0 and float(a1.roas) == round(1200 / (total * 0.6), 4)
    asset = landing.read(meta / "insights_ad_lifetime_by_asset.csv")
    assert list(asset.columns) == mb.ASSET_COLS and set(asset.asset_type) == {"body", "title", "image", "video"}
    # A brand whose lifetime files came from another pull: kept as they are, and their ad-level calls are not planned.
    other = _brand(tmp_path / "other")
    pd.DataFrame({"ad_id": ["x"]}).to_csv(other / "meta" / "insights_ad_lifetime_by_asset.csv", index=False)
    pd.DataFrame({"ad_id": ["x"]}).to_csv(other / "meta" / "insights_ad_lifetime_by_age_gender.csv", index=False)
    items = {i["item"] for i in _bd_items(meta_mcp.plan(other, ACCT, today=TODAY))}
    assert "bd_ad_asset" not in items and "bd_ad_placement" in items and "bd_ad_age_gender" in items
    _answers(other, meta_mcp.plan(other, ACCT, today=TODAY))
    meta_mcp.ingest(other, today=TODAY)
    assert list(landing.read(other / "meta" / "insights_ad_lifetime_by_age_gender.csv").columns) == ["ad_id"]
    assert len(landing.read(other / "meta" / "insights_ad_monthly_by_age_gender.csv")) > 0    # the monthly file still lands


def test_asset_ids_are_matched_to_text_only_where_exact(tmp_path):
    meta = tmp_path / "meta"
    meta.mkdir()
    cre = pd.DataFrame([
        {"ad_id": "a1", "primary_text": "Only one body", "headline": "", "asset_feed_spec_json": ""},
        {"ad_id": "a2", "primary_text": "", "asset_feed_spec_json": json.dumps({"bodies": [{"text": "First"}, {"text": "Second"}]})},
        {"ad_id": "a3", "primary_text": "Only one body", "asset_feed_spec_json": ""}]).reindex(columns=HEADERS["creatives.csv"])
    cre.to_csv(meta / "creatives.csv", index=False)
    df = pd.DataFrame({"ad_id": ["a1", "a2", "a2", "a3"], "asset_type": "body", "asset_id": ["11", "21", "22", "11"]})
    out = mb.resolve_assets(meta, df).set_index(["ad_id", "asset_id"])
    assert out.loc[("a1", "11"), "asset_text"] == "Only one body" and out.loc[("a1", "11"), "text_match"] == "single_variant_ad"
    assert out.loc[("a1", "11"), "asset_hash"] == mb.text_hash("only  one BODY")
    assert out.loc[("a2", "21"), "text_match"] == "unresolved" and out.loc[("a2", "21"), "inferred_text"] == "First"
    assert out.loc[("a2", "22"), "inferred_text"] == "Second"


def test_placement_months_are_summed_from_placement_days_for_connector_brands_only(tmp_path):
    root = _brand(tmp_path)
    meta = root / "meta"
    days = pd.DataFrame({"date_start": ["2026-09-30", "2026-10-01", "2026-10-02", "2026-10-02"],
                         "month": ["2026-09", "2026-10", "2026-10", "2026-10"], "campaign_id": ["1", "1", "1", "2"],
                         "campaign_name": "C", "publisher_platform": ["facebook", "facebook", "facebook", "null"],
                         "platform_position": ["feed", "feed", "feed", "null"], "spend": ["10", "20", "30", "0"],
                         "impressions": ["1", "2", "3", "0"], "purchases": ["", "1", "1", ""], "purchase_value": ["", "100", "50", ""],
                         "attribution_setting": "1d_view_7d_click"})
    days.to_csv(meta / "insights_campaign_daily_by_placement.csv", index=False)
    out = mb.placement_monthly(meta)
    assert out == {"account": 2, "campaign": 2}                               # the all-zero "null" row is padding
    acc = landing.read(meta / "insights_account_monthly_by_placement.csv")
    assert list(acc.columns) == HEADERS["insights_account_monthly_by_placement.csv"]
    octo = acc[acc.month == "2026-10"].iloc[0]
    assert (octo.date_start, octo.date_stop, octo.spend, octo.purchases, octo.roas) == ("2026-10-01", "2026-10-02", "50", "2", "3")
    assert octo.reach == ""                                                    # reach does not add up across days
    other = _brand(tmp_path / "other")
    pd.DataFrame({"month": ["2026-01"]}).to_csv(other / "meta" / "insights_campaign_monthly_by_placement.csv", index=False)
    days.to_csv(other / "meta" / "insights_campaign_daily_by_placement.csv", index=False)
    assert "skipped" in mb.placement_monthly(other / "meta")


# ------------------------------------------------------------------ the three fixes and the creative backfill

def _ad_days(root: Path, item: str, part: int, ents: list[dict], since: str, until: str) -> None:
    inc = root / "meta" / "incoming"
    inc.mkdir(exist_ok=True)
    args = {"time_range": json.dumps({"since": since, "until": until}), "level": "campaign" if item.startswith("campaign") else "ad"}
    (inc / f"{item}_p{part}.json").write_text(json.dumps({"plan_item": item, "input": args,
                                                          "result_raw": json.dumps({"ad_entities": json.dumps(ents)})}))


def test_a_campaign_repair_lands_before_the_ad_backfill_so_the_month_is_not_marked_done_early(tmp_path):
    root = _brand(tmp_path)
    meta = root / "meta"
    camp = landing.read(meta / "insights_campaign_daily.csv")
    camp = camp[~((camp.campaign_id == "2") & (camp.date_start == "2026-09-10"))]   # a short page lost one campaign-day
    camp.to_csv(meta / "insights_campaign_daily.csv", index=False)
    ad = landing.read(meta / "insights_ad_daily.csv")
    ad = ad[~((ad.ad_id == "a2") & (ad.date_start == "2026-09-10"))]
    ad.to_csv(meta / "insights_ad_daily.csv", index=False)
    sept = [d for d in DAYS if d.startswith("2026-09")]
    ads = [{"date_start": d, "date_stop": d, "amount_spent": _money(50), "impressions": "10", "id": f"a{c}", "name": f"A{c}",
            "campaign_id": c, "adset_id": f"s{c}"} for d in sept for c in ("1", "2")
           if not (c == "2" and d == "2026-09-10")]   # a2 is missing on 10 Sep: adds up only to the short campaign day
    _ad_days(root, "ad_daily", 1, ads, "2026-09-01", "2026-09-30")
    rep = [{"date_start": "2026-09-10", "date_stop": "2026-09-10", "amount_spent": _money(50), "impressions": "10",
            "id": c, "name": f"C{c}"} for c in ("1", "2")]
    _ad_days(root, "campaign_daily_repair", 1, rep, "2026-09-10", "2026-09-10")
    s = meta_mcp.ingest(root, today=TODAY)
    assert s["ad_daily"]["backfill_months_done"] == []          # checked against the repaired campaign days
    # A month marked done before a later repair is opened again when the repair raises its campaign days.
    st = json.loads((meta / ".sync_state.json").read_text())
    st.setdefault("backfill", {})["placement_daily"] = ["2026-09"]
    (meta / ".sync_state.json").write_text(json.dumps(st))
    pl = [{"date_start": d, "date_stop": d, "amount_spent": _money(100 if d != "2026-09-12" else 50), "impressions": "1",
           "id": "1", "name": "C1", "publisher_platform": "facebook", "platform_position": "feed"} for d in sept]
    landing.merge_rows(meta / "insights_campaign_daily_by_placement.csv",
                       pd.DataFrame(meta_mcp.insight_rows("placement_daily", {"result_raw": {"ad_entities": pl}})),
                       meta_mcp.ITEMS["placement_daily"]["key"])
    camp = landing.read(meta / "insights_campaign_daily.csv")
    camp.loc[(camp.date_start == "2026-09-12") & (camp.campaign_id == "2"), "spend"] = "0"
    camp.to_csv(meta / "insights_campaign_daily.csv", index=False)
    rep = [{"date_start": "2026-09-12", "date_stop": "2026-09-12", "amount_spent": _money(50), "impressions": "10",
            "id": c, "name": f"C{c}"} for c in ("1", "2")]
    _ad_days(root, "campaign_daily_repair", 1, rep, "2026-09-12", "2026-09-12")
    s = meta_mcp.ingest(root, today=TODAY)
    assert s["campaign_daily_repair"]["months_reopened"] == {"placement_daily": ["2026-09"]}
    assert "2026-09" in [str(w[0])[:7] for w in meta_mcp.backfill_todo(meta, "placement_daily", TODAY)]


def _structure_brand(tmp_path: Path) -> Path:
    root = _brand(tmp_path)
    meta = root / "meta"
    h = structure_headers(date(2026, 8, 1), date(2026, 11, 1))
    rows = [{"ad_id": f"a{c}", "ad_name": f"A{c}", "adset_id": f"s{c}", "campaign_id": c, "creative_id": f"90{c}",
             "updated_time": "2026-08-20T10:00:00+0530"} for c in ("1", "2")]
    pd.DataFrame(rows).reindex(columns=h["ads.csv"]).to_csv(meta / "ads.csv", index=False)
    for f, key, ids in (("campaigns.csv", "campaign_id", ["1", "2"]), ("adsets.csv", "adset_id", ["s1", "s2"])):
        pd.DataFrame({key: ids, "updated_time": "2026-08-20T10:00:00+0530"}).reindex(columns=h[f]).to_csv(meta / f, index=False)
    ad = landing.read(meta / "insights_ad_daily.csv")              # a2 last spent in September: not a recent ad
    ad[(ad.ad_id == "a1") | (ad.date_start < "2026-10-01")].to_csv(meta / "insights_ad_daily.csv", index=False)
    pd.DataFrame([{"ad_id": "a1", "creative_id": "901"}]).reindex(columns=HEADERS["creatives.csv"]).to_csv(
        meta / "creatives.csv", index=False)
    (meta / ".sync_state.json").write_text(json.dumps({"structure_pulled_at": "2026-08-21 00:00"}))
    return root


def test_media_plan_asks_the_structure_of_new_ads_once(tmp_path):
    root = _structure_brand(tmp_path)
    inc = root / "meta" / "incoming"
    inc.mkdir()
    live = {"plan_item": "live_status", "input": {"level": "ad"},
            "result_raw": json.dumps({"ad_entities": [{"id": "77", "effective_status": "ACTIVE", "campaign_id": "1",
                                                       "adset_id": "s1"}]})}
    (inc / "live_status_p3.json").write_text(json.dumps(live))
    (root / "outputs" / "sync").mkdir(parents=True)
    out = meta_mcp.media_plan(root, ACCT, today=TODAY, backfill=False)
    st = [i for i in out["items"] if i["item"] == "structure"]
    assert [i["args"]["object_ids"] for i in st] == [["77"]] and st[0]["args"]["level"] == "ad"
    (inc / "structure_p1.json").write_text(json.dumps({"plan_item": "structure", "input": st[0]["args"],
                                                       "result_raw": json.dumps({"ad_entities": [
                                                           {"id": "77", "creative_id": "977", "adset_id": "s1"}]})}))
    out = meta_mcp.media_plan(root, ACCT, today=TODAY, backfill=False)
    assert not [i for i in out["items"] if i["item"] == "structure"]           # saved already: not asked again
    assert [i["args"]["creative_ids"] for i in out["items"] if i["item"] == "creatives"] == [["977"]]


def test_creatives_of_every_ad_that_ever_spent_are_backfilled_once(tmp_path):
    root = _structure_brand(tmp_path)
    nightly = [i for i in ms.followup_items(root, ACCT, TODAY, backfill=False) if i["item"] == "creatives"]
    assert nightly == []                                                     # a2 is not recent: the nightly skips it
    first = [i for i in ms.followup_items(root, ACCT, TODAY) if i["item"] == "creatives"]
    assert [i["args"]["creative_ids"] for i in first] == [["902"]] and "backfill" in first[0]["why"]
    inc = root / "meta" / "incoming"
    inc.mkdir()
    (inc / "creatives_p1.json").write_text(json.dumps({"plan_item": "creatives", "input": first[0]["args"],
                                                       "result_raw": json.dumps({"ad_creatives": [
                                                           {"id": "902", "name": "x", "body": "Hello", "object_type": "SHARE"}]})}))
    meta_mcp.ingest(root, today=TODAY)
    cre = landing.read(root / "meta" / "creatives.csv")
    assert set(cre.ad_id) == {"a1", "a2"}
    assert json.loads((root / "meta" / ".sync_state.json").read_text())["creatives_backfill_done"] is True
    assert [i for i in ms.followup_items(root, ACCT, TODAY) if i["item"] == "creatives"] == []


def test_transcript_capture_accepts_catalogue_results():
    assert _is_connector_result(json.dumps({"products": [], "page_info": {}, "catalog_id": "1"}))
    assert _is_connector_result(json.dumps({"product_sets": []}))
    assert not _is_connector_result(json.dumps({"stdout": "products"})) and not _is_connector_result("not json")
