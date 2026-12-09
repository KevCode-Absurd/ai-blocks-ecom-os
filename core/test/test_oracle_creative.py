"""The Oracle's new-creative forecast and concepts (core/oracle/creative.py) on small synthetic panels. No warehouse,
no model calls (ECOMOS_AI_OFF=1 from conftest)."""

from __future__ import annotations

import json
import re

import numpy as np
import pandas as pd
import pytest

from core.console import access
from core.oracle import creative as C
from core.oracle.model import Params
from core.oracle.panel import Grid, Panel

D = 420
DAYS = pd.date_range("2025-01-06", periods=D)        # a Monday
AOV = 2000.0
QUALITY = {"winner": 2.0, "plain": 1.0, "loser": 0.45}


def synth(seed: int = 3) -> Panel:
    """Prospecting campaigns start every 6 days with 3 ads (one more added 20 days in); retargeting campaigns start
    every 15 days with 2 ads that share a hook found only in retargeting and earn far more. An ad's ROAS is its
    campaign's base x the quality of its hook, with orders drawn by chance."""
    rng = np.random.default_rng(seed)
    camps: list[dict] = []
    ads: list[dict] = []
    k = 0
    for start in range(0, D - 20, 6):
        camps.append({"id": f"p{k}", "pool": "prospecting", "start": start, "len": 40, "base": 3.0})
        k += 1
    for j, start in enumerate(range(3, D - 20, 15)):
        camps.append({"id": f"r{j}", "pool": "retargeting", "start": start, "len": 30, "base": 9.0})
    for c in camps:
        n_ads = 3 if c["pool"] == "prospecting" else 2
        launches = [c["start"]] * n_ads + ([c["start"] + 20] if c["pool"] == "prospecting" else [])
        for a, l0 in enumerate(launches):
            if c["pool"] == "prospecting":
                hook = str(rng.choice(list(QUALITY)))
                q = QUALITY[hook]
            else:
                hook, q = "retarget_special", (3.0 if a == 0 else 1.0)
            ads.append({"id": f"{c['id']}a{a}", "camp": c["id"], "pool": c["pool"], "start": l0,
                        "end": min(c["start"] + c["len"], D), "hook": hook, "q": q, "base": c["base"],
                        "fmt": str(rng.choice(["video", "single_image", "carousel"])),
                        "angle": str(rng.choice(["everyday_wear", "gift", "craft_quality"])),
                        "talent": str(rng.choice(["model", "hands_only", "creator_ugc"])),
                        "setting": str(rng.choice(["home_indoor", "plain_studio", "outdoor_nature", "festive_decor"]))})
    n = len(ads)
    sp = np.zeros((n, D))
    rv = np.zeros((n, D))
    pu = np.zeros((n, D))
    for i, a in enumerate(ads):
        s = np.zeros(D)
        s[a["start"]:a["end"]] = 1000.0
        orders = rng.poisson(s * a["base"] * a["q"] / AOV)
        sp[i], pu[i], rv[i] = s, orders, orders * AOV
    first = np.where((sp > 0).any(axis=1), (sp > 0).argmax(axis=1), -1)
    cids = [c["id"] for c in camps]
    ci = {c: j for j, c in enumerate(cids)}
    cs = np.zeros((len(cids), D))
    cr = np.zeros((len(cids), D))
    cp = np.zeros((len(cids), D))
    for i, a in enumerate(ads):
        cs[ci[a["camp"]]] += sp[i]
        cr[ci[a["camp"]]] += rv[i]
        cp[ci[a["camp"]]] += pu[i]
    cfirst = np.where((cs > 0).any(axis=1), (cs > 0).argmax(axis=1), -1)
    pools = [c["pool"] for c in camps]
    camp_g = Grid("campaign", cids, cs, cr, cp, cfirst, [""] * len(cids), list(cids), pools, [f"Campaign {c}" for c in cids])
    set_g = Grid("adset", [f"s{c}" for c in cids], cs.copy(), cr.copy(), cp.copy(), cfirst.copy(), list(cids), list(cids),
                 pools, [f"Ad set {c}" for c in cids])
    ad_g = Grid("ad", [a["id"] for a in ads], sp, rv, pu, first, [f"s{a['camp']}" for a in ads], [a["camp"] for a in ads],
                [a["pool"] for a in ads], [f"Ad {a['id']}" for a in ads])
    facts = pd.DataFrame([{
        "ad_id": a["id"], "adset_id": f"s{a['camp']}", "campaign_id": a["camp"], "ad_name": f"Ad {a['id']}",
        "campaign_name": f"Campaign {a['camp']}", "format": a["fmt"],
        "primary_text": f"{a['hook'].replace('_', ' ')} story for {a['angle'].replace('_', ' ')}",
        "headline": "Made by hand", "video_lengths_s": "12" if a["fmt"] == "video" else None,
        "el_hook_type": a["hook"], "el_angle": a["angle"], "el_talent": a["talent"], "el_v2_setting": a["setting"],
        "audience_type": "broad" if a["pool"] == "prospecting" else "retargeting", "age_range": "18-65",
        "gender_target": "women only"} for a in ads])
    return Panel(channel="meta", days=DAYS, grids={"campaign": camp_g, "adset": set_g, "ad": ad_g},
                 event_day=np.zeros(D, dtype=bool), margin=np.full(D, 0.25),
                 budget_events=pd.DataFrame(columns=["date", "campaign_id", "old_budget", "new_budget"]),
                 ad_facts=facts, events=pd.DataFrame(columns=["event_name", "start_date", "end_date", "event_type",
                                                              "is_sale", "discount_pct"]))


@pytest.fixture(scope="module")
def panel() -> Panel:
    return synth()


def _money_keys(x, path="") -> list[str]:
    out = []
    if isinstance(x, dict):
        for k, v in x.items():
            if access.is_money_key(k):
                out.append(f"{path}.{k}")
            out += _money_keys(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            out += _money_keys(v, f"{path}[{i}]")
    return out


def test_features_are_outcome_free(panel):
    fs = C.creative_features(panel)
    S = fs.sim_matrix().copy()
    p2 = synth()
    p2.grids["ad"].revenue[:] = 0.0                   # wipe every result: the features must not move
    fs2 = C.creative_features(p2)
    assert np.allclose(S, fs2.sim_matrix())
    assert fs.n == len(panel.grids["ad"].ids) and "embed" not in fs.blocks     # no library given: no embeddings
    i, j = 0, 1
    assert -1e-9 <= S[i, j] <= 1 + 1e-9


def test_no_neighbour_launched_after_the_origin_is_used(panel):
    rep = C.cold_start_backtest(panel, Params(), keep_rows=True)
    assert rep["ok"] and rep["rows"]
    for r in rep["rows"]:
        assert r["launch"] > r["origin"]                               # the target is new at its origin
        assert all(nl < r["origin"] for nl in r["neighbour_launch"])   # every neighbour launched before it
    json.dumps({k: v for k, v in rep.items()})                         # JSON as it stands, no default needed


def test_results_after_the_origin_never_move_the_prediction(panel):
    rep = C.cold_start_backtest(panel, Params(), keep_rows=True)
    t0 = rep["rows"][len(rep["rows"]) // 2]["origin"]
    before = {r["ad_id"]: r["r_hat"] for r in rep["rows"] if r["origin"] == t0}
    p2 = synth()
    for g in p2.grids.values():                                        # scramble everything after day t0
        g.revenue[:, t0 + 1:] *= np.random.default_rng(1).uniform(0, 5, g.revenue[:, t0 + 1:].shape)
    fs2 = C.creative_features(p2)
    oc2 = C.outcomes(p2)
    cases = C._cases(p2, Params(), fs2, oc2, [t0])
    t = rep["tuned"]
    rk, _ = C._knn_predict(cases, t["K"], t["T"], t["kappa"], t["recency_half_life"])
    after = {p2.grids["ad"].ids[i]: float(v) for i, v in zip(cases.ad, rk)}
    assert before and set(before) <= set(after)
    for a, v in before.items():
        assert after[a] == pytest.approx(v, abs=1e-12)


def test_knn_finds_a_planted_creative_signal(panel):
    rep = C.cold_start_backtest(panel, Params())
    h = rep["holdout"]
    assert h["knn"]["ads"] > 10
    assert h["knn"]["spearman_r"] > 0.2                              # hooks really decide quality here
    assert h["knn"]["auc_beats_campaign"] > 0.6
    assert h["zero"]["auc_beats_campaign"] == 0.5
    assert set(rep["verdict"]) >= {"rank_above_zero", "passes_prd_o5", "words"}
    ev = rep["existing_vs_new"]
    assert ev["n_existing"] > 0 and ev["n_new"] > 0 and ev["low"] <= ev["multiplier"] <= ev["high"]


def test_concepts_never_come_from_the_retargeting_pool(panel, tmp_path):
    out = C.concepts(tmp_path, n=6, panel=panel)
    assert out["ok"] and out["concepts"] and out["pool"] == "prospecting"
    pool_of = dict(zip(panel.grids["ad"].ids, panel.grids["ad"].pool))
    for c in out["concepts"]:
        assert c["pool"] == "prospecting"
        assert "retarget_special" not in json.dumps(c)             # the retargeting-only hook never shows up
        assert all(pool_of[a] == "prospecting" for a in c["evidence_ad_ids"])
        assert (c["tried"] < 3) == (c["mix"] == "untried")
        assert c["roas"]["p10"] <= c["roas"]["p50"] <= c["roas"]["p90"]
        assert re.fullmatch(r"c-[0-9a-f]{8}", c["id"])
    assert all(e["value"] != "retarget_special" for e in out["elements"])
    assert out["concepts"][0]["elements"]["hook"] == "winner" and out["concepts"][0]["mix"] == "untried"
    assert (tmp_path / "outputs" / "oracle" / "concepts" / "concepts.json").is_file()


def test_generate_works_offline_and_writes_files(panel, tmp_path):
    out = C.concepts(tmp_path, n=3, panel=panel)
    cid = out["concepts"][0]["id"]
    s = C.generate(tmp_path, cid, "script")
    assert s["ok"] and s["source"] == "template" and len(s["script"]["beats"]) == 5
    folder = tmp_path / "outputs" / "oracle" / "concepts" / cid
    md = (folder / "script.md").read_bytes()
    assert b"\r\n" not in md and "\u2014" not in md.decode("utf-8")
    im = C.generate(tmp_path, cid, "image")
    assert im["ok"] and im["status"] == "prompt_only" and "No image key" in im["note"]
    assert (folder / "image_prompt.json").is_file()
    ug = C.generate(tmp_path, cid, "ugc")
    assert ug["ok"] and ug["status"] == "draft" and "Nothing was rendered, published or spent" in ug["note"]
    job = json.loads((folder / "ugc_job.json").read_text(encoding="utf-8"))
    assert (tmp_path / "outputs" / "creative_desk" / "video" / f"{job['video_project_id']}.json").is_file()
    with pytest.raises(ValueError):
        C.generate(tmp_path, cid, "publish")
    with pytest.raises(ValueError):
        C.generate(tmp_path, "../../etc", "script")


def test_forecast_creative_shapes_and_new_vs_existing(panel, tmp_path, monkeypatch):
    monkeypatch.setattr(C, "load", lambda root: panel)
    cg = panel.grids["campaign"]
    live = [c for i, c in enumerate(cg.ids) if cg.pool[i] == "prospecting" and cg.spend[i, -7:].sum() > 0]
    out = C.forecast_creative(tmp_path, ad_like={"format": "video", "hook_type": "winner", "primary_text": "winner story"},
                              campaign_id=live[0], daily_budget=1000, optimizations={"gender": ["male"]})
    assert out["ok"] and out["placement"]["mode"] == "existing"
    f = out["forecast"]
    assert f["roas"]["p10"] <= f["roas"]["p50"] <= f["roas"]["p90"]
    assert f["spend"]["p50"] == pytest.approx(1000 * out["days"])
    assert set(out["alternatives"]) == {"existing", "new"}
    assert len(out["neighbours"]) == 5 and all(n["similarity"] <= 1.0 for n in out["neighbours"])
    assert out["relative_effect"]["r"] > 0                              # similar ads with the winning hook did better
    assert out["optimizations"][0]["label"] == "Test idea"
    new = C.forecast_creative(tmp_path, ad_like={"format": "video", "hook_type": "loser"}, new_campaign=True,
                              daily_budget=500)
    assert new["ok"] and new["placement"]["mode"] == "new" and new["relative_effect"]["r"] < 0
    json.dumps(out)
    json.dumps(new)
    png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
    up = C.forecast_creative(tmp_path, files=[{"name": "winner_review_ugc.png", "data_b64": png,
                                               "primary_text": "winner story"}], new_campaign=True, daily_budget=500)
    assert up["ok"] and up["creative"]["source"] == "files"
    assert up["creative"]["files"][0]["scan_source"] == "offline_heuristic"     # AI is off: no Gemini call
    assert any("without AI" in n for n in up["notes"])


def test_routes_hide_money_for_nomoney(panel, tmp_path, monkeypatch):
    from core.console import desk_routes
    from core.console import oracle_creative_routes as R
    monkeypatch.setattr(C, "load", lambda root: panel)
    assert desk_routes.POST["desk/oracle/creative"]["role"] == "viewer"
    assert desk_routes.POST["desk/oracle/concepts/generate"]["role"] == "owner"
    assert desk_routes.POST["desk/oracle/concepts/generate"]["write"] is True
    body = {"ad_like": {"format": "video", "hook_type": "winner"}, "new_campaign": True, "daily_budget": 800}
    full = R.post_creative(tmp_path, body, {"nomoney": False})
    assert full["forecast"]["gross_profit"] and full["breakeven_roas"] > 0
    hid = R.post_creative(tmp_path, body, {"nomoney": True})
    assert hid["money_hidden"] and _money_keys(hid) == [] and "roas" in hid["forecast"]
    cons = R.get_concepts(tmp_path, {"n": "3"}, {"nomoney": True})
    assert cons["money_hidden"] and _money_keys(cons) == []
    cs = R.get_coldstart(tmp_path, {}, {"nomoney": True})
    assert cs["money_hidden"] and _money_keys(cs) == [] and "rows" not in cs
    assert (tmp_path / "outputs" / "oracle" / "coldstart.json").is_file()
    cid = cons["concepts"][0]["id"]
    g = R.post_generate(tmp_path, {"concept_id": cid, "kind": "script"}, {"nomoney": True})
    assert g["ok"] and _money_keys(g) == []
    with pytest.raises(ValueError):
        R.post_creative(tmp_path, {**body, "daily_budget": "lots"}, {})


def test_concept_file_route_serves_only_concept_images(tmp_path):
    import pytest as _pt

    from core.console import oracle_creative_routes as R
    d = tmp_path / "outputs" / "oracle" / "concepts" / "c-1"
    d.mkdir(parents=True)
    (d / "sample.png").write_bytes(b"\x89PNG")
    (tmp_path / "secret.png").write_bytes(b"x")
    body, typ, name = R.get_concept_file(tmp_path, {"path": "outputs/oracle/concepts/c-1/sample.png"}, {})
    assert body == b"\x89PNG" and typ == "image/png" and name == "sample.png"
    for bad in ("secret.png", "outputs/oracle/concepts/../../../secret.png", "outputs/oracle/report.json", ""):
        with _pt.raises(ValueError):
            R.get_concept_file(tmp_path, {"path": bad}, {})
