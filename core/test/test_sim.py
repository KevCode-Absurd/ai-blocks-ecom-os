"""Walk-forward simulator (core/sim) and batch email approvals. Synthetic account, no network."""

from __future__ import annotations

import json
from email.message import EmailMessage

import pandas as pd
import pytest

from core.act import approvals, notify
from core.memory.warehouse import connect, init_schema
from core.sim import engine, monthly
from core.sim.run import Sim

BE = 3.0
DAYS = pd.date_range("2025-01-01", "2025-12-31")
CAMPAIGNS = {   # id: (name, start, daily spend, ROAS, purchases a day)
    "A": ("Good evergreen", "2025-01-01", 1000, 4.0, 2),
    "B": ("Bad evergreen", "2025-01-01", 1000, 1.0, 1),
    "C": ("Bad launch", "2025-07-01", 800, 0.8, 1),
    "D": ("Never sells", "2025-08-01", 900, 0.0, 0),
}


def rows():
    out = []
    for cid, (nm, st, s, r, p) in CAMPAIGNS.items():
        for d in DAYS[DAYS >= pd.Timestamp(st)]:
            out.append({"date": d.date(), "level": "campaign", "entity_id": cid, "entity_name": nm, "spend": s,
                        "impressions": s * 50, "link_clicks": s / 10, "add_to_cart": p * 3, "initiate_checkout": p * 2,
                        "purchases": p, "purchase_value": s * r, "video_3s_plays": s * 5, "thruplays": s, "is_promo_day": False})
    df = pd.DataFrame(out)
    acc = df.groupby("date", as_index=False)[["spend", "purchases", "purchase_value"]].sum()
    acc["level"], acc["entity_id"], acc["entity_name"], acc["is_promo_day"] = "account", "act", "account", False
    return pd.concat([df, acc], ignore_index=True).fillna(0)


@pytest.fixture()
def ws(tmp_path):
    con = connect(tmp_path / "warehouse.duckdb")
    init_schema(con)
    d = rows()
    con.execute("DELETE FROM main.meta_daily_insights")
    cols = [c[0] for c in con.execute("DESCRIBE main.meta_daily_insights").fetchall()]
    d["attribution_setting"] = "7d_click_1d_view"
    for c in cols:
        if c not in d:
            d[c] = None
    con.register("d", d[cols])
    con.execute("INSERT INTO main.meta_daily_insights SELECT * FROM d")
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("CREATE TABLE raw.meta_campaign_monthly_by_placement (month VARCHAR, publisher_platform VARCHAR, "
                "platform_position VARCHAR, spend VARCHAR, purchase_value VARCHAR, purchases VARCHAR)")
    for m in pd.period_range("2025-01", "2025-12", freq="M"):
        con.execute("INSERT INTO raw.meta_campaign_monthly_by_placement VALUES (?, 'facebook', 'feed', '60000', '240000', '20'), "
                    "(?, 'facebook', 'facebook_reels', '20000', '20000', '2')", [str(m), str(m)])
    for t, idc, nmc in (("meta_adset_monthly", "adset_id", "adset_name"), ("meta_ad_monthly", "ad_id", "ad_name")):
        con.execute(f"CREATE TABLE raw.{t} (month VARCHAR, campaign_id VARCHAR, {idc} VARCHAR, {nmc} VARCHAR, "
                    "spend VARCHAR, purchase_value VARCHAR)")
        for m in pd.period_range("2025-01", "2025-12", freq="M"):
            con.execute(f"INSERT INTO raw.{t} VALUES (?, 'A', 'g1', 'good', '30000', '120000'), (?, 'B', 'b1', 'bad', '30000', '30000')",
                        [str(m), str(m)])
    con.execute("CREATE TABLE raw.meta_adsets (adset_id VARCHAR, optimization_goal VARCHAR)")
    con.execute("INSERT INTO raw.meta_adsets VALUES ('g1', 'VALUE'), ('b1', 'OFFSITE_CONVERSIONS')")
    (tmp_path / "outputs" / "decision-planner").mkdir(parents=True)
    (tmp_path / "outputs" / "decision-planner" / "replay_summary.json").write_text(json.dumps({"breakeven_roas": BE}))
    yield tmp_path, con
    con.close()


def ctx_of(con, rules=None):
    p = engine.load_panel(con, BE)
    p.V, p.aV = p.V.copy(), p.aV.copy()
    return engine.Context(p, rules or engine.load_rules())


def test_bad_campaign_paused_good_one_kept(ws):
    _, con = ws
    ctx = ctx_of(con)
    p = ctx.p
    a, b = p.idx("2025-06-01"), p.idx("2025-12-31")
    fire = engine.first_fire(ctx.below_breakeven(7, 1.0, 14), a, b)
    by = dict(zip(p.ids, fire))
    assert by["A"] == -1 and by["B"] == a          # B is under break-even from the first test day
    assert by["C"] >= p.idx("2025-07-14")          # a launch is not judged inside its 14-day window
    g = ctx.gains(fire, b)
    i = p.ids.index("B")
    assert g["spend"][i] == 1000 * (b - a)         # its real spend after the pause
    assert g["cut"][i] == pytest.approx(g["spend"][i] - g["value"][i] / BE)


def test_no_hindsight_future_data_does_not_change_a_decision(ws):
    _, con = ws
    ctx = ctx_of(con)
    a, b = ctx.p.idx("2025-06-01"), ctx.p.idx("2025-12-31")
    before = engine.first_fire(ctx.below_baseline(7, 0.75, 14), a, b)
    ctx.p.V[:, ctx.p.idx("2025-09-01"):] *= 10      # the future gets much better
    ctx.p.aV[ctx.p.idx("2025-09-01"):] *= 10
    after = engine.first_fire(engine.Context(ctx.p, ctx.rules).below_baseline(7, 0.75, 14), a, b)
    early = before < ctx.p.idx("2025-09-01")
    assert (before[early & (before >= 0)] == after[early & (before >= 0)]).all()


def test_learner_never_sees_the_test_month(ws):
    _, con = ws
    ctx = ctx_of(con)
    a, b = ctx.p.idx("2025-09-01"), ctx.p.idx("2025-12-31")
    settings = engine.combos(ctx.rules["campaign_rules"]["below_breakeven"]["grid"])
    L1 = engine.learn(ctx, [ctx.below_breakeven(**k) for k in settings], settings, a, b, "cut")
    ctx.p.V[:, a:] = 0
    ctx.p.aV[a:] = 0
    c2 = engine.Context(ctx.p, ctx.rules)
    L2 = engine.learn(c2, [c2.below_breakeven(**k) for k in settings], settings, a, b, "cut")
    assert L1["by_month"][0]["knobs"] == L2["by_month"][0]["knobs"]     # September's pick uses only data before it


def test_full_run_is_deterministic_and_complete(ws):
    root, con = ws
    con.close()
    s = Sim(root)
    r1 = s.run("2025-07-01", "2025-12-31", "cut")
    r2 = s.run("2025-07-01", "2025-12-31", "cut")
    strip = lambda r: {k: v for k, v in r.items() if k != "ran_at"}
    assert json.dumps(strip(r1), default=str) == json.dumps(strip(r2), default=str)
    sc = r1["scenarios"]
    assert sc["below_breakeven"]["lines"]["learned"]["gain"] > 0
    assert {d["campaign"] for d in sc["below_breakeven"]["decisions"]} >= {"Bad evergreen"}
    assert sc["no_purchase"]["lines"]["learned"]["pauses"] == 1
    assert "facebook:facebook_reels" in sc["placements"]["lines"]["learned"]["by_month"][-1]["excluded"]
    assert sc["ads"]["lines"]["learned"]["pauses"] == 1
    assert sc["goals"]["available"] is True
    m = s.run("2025-07-01", "2025-12-31", "move", 0.8)
    assert m["money_mode"] == "move" and "early_read" in m["scenarios"]


def test_placement_move_mode_counts_kept_placements(ws):
    _, con = ws
    rules = engine.load_rules()
    r = monthly.placements(con, BE, rules, "2025-07-01", "2025-12-31", "move")
    last = r["lines"]["fixed_defaults"]["by_month"][-1]
    # 20,000 moves to feed at ROAS 4 x 0.8 = 64,000 revenue against 20,000 lost: +44,000 / 3
    assert last["gain"] == round((20000 * 4 * 0.8 - 20000) / BE)


# ------------------------------------------------------------------ batch email approvals

def tk(i):
    return {"ticket_id": f"T-{i}", "action": "pause", "entity_name": f"Campaign {i}", "why": "Under break-even.",
            "evidence": {"roas_window": 1.0, "breakeven_roas": 3.0, "window_days": 7}}


def test_parse_reply():
    assert approvals.parse_reply("YES", 3)["decisions"] == {1: "approved", 2: "approved", 3: "approved"}
    assert approvals.parse_reply("yes all please", 2)["decisions"] == {1: "approved", 2: "approved"}
    assert approvals.parse_reply("Yes 1, 3\nno 2\n\nThanks\nSam", 3)["decisions"] == {1: "approved", 3: "approved", 2: "rejected"}
    assert approvals.parse_reply("NO", 2)["decisions"] == {1: "rejected", 2: "rejected"}
    assert "error" in approvals.parse_reply("YES 4", 3)
    assert "error" in approvals.parse_reply("YES 1\nNO 1", 3)
    assert "error" in approvals.parse_reply("looks good", 3)
    assert "error" in approvals.parse_reply("yes maybe", 3)


def reply(subject, frm, body, auth="mx.google.com; dkim=pass header.i=@gmail.com; spf=pass; dmarc=pass (p=NONE) header.from=gmail.com"):
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = "Re: " + subject, frm, "agent@example.com"
    if auth:
        m["Authentication-Results"] = auth
    m.set_content(body + "\n\nOn Wed, 26 Nov 2026 the agent wrote:\n> YES 99\n")
    return m.as_bytes()


def test_batch_email_round_trip(tmp_path):
    con = connect(tmp_path / "warehouse.duckdb")
    init_schema(con)
    (tmp_path / "approvals.yaml").write_text("channel: email\nemail_to: owner@gmail.com\nemail_approvers: [owner@gmail.com]\n")
    env = {"APPROVAL_LINK_SECRET": "s3cret"}
    sent = []
    r = notify.send_batch(tmp_path, [(tk(1), "ask"), (tk(2), "ask"), (tk(3), "ask")], env, dry_run=False,
                          smtp=lambda e, c, m: sent.append(m) or {"ok": True})
    assert r["sent"] and r["tickets"] == {"1": "T-1", "2": "T-2", "3": "T-3"}
    subj = sent[0]["subject"]
    assert "3 changes to approve" in subj and "YES 1 3" in sent[0]["body"]
    cfg = notify.load_config(tmp_path)
    got = approvals.handle_email_reply(con, tmp_path, reply(subj, "Owner <owner@gmail.com>", "Yes 1 3\nNo 2"), cfg, "s3cret")
    assert got["ok"] and [x["decision"] for x in got["results"]] == ["approved", "rejected", "approved"]
    assert approvals.decided(con, "T-2") == "rejected"
    again = approvals.handle_email_reply(con, tmp_path, reply(subj, "owner@gmail.com", "YES"), cfg, "s3cret")
    assert all(not x["ok"] for x in again["results"])                       # a ticket is decided once
    assert approvals.handle_email_reply(con, tmp_path, reply(subj, "evil@gmail.com", "YES"), cfg, "s3cret")["status"] == 403
    forged = subj.replace(subj[subj.index(".") + 1:subj.index("]")], "0" * 10)
    assert approvals.handle_email_reply(con, tmp_path, reply(forged, "owner@gmail.com", "YES"), cfg, "s3cret")["status"] == 401
    bad_auth = "mx.google.com; dkim=fail header.i=@gmail.com; dmarc=fail"
    assert approvals.handle_email_reply(con, tmp_path, reply(subj, "owner@gmail.com", "YES", bad_auth), cfg, "s3cret")["status"] == 401
    assert approvals.handle_email_reply(con, tmp_path, reply(subj, "owner@gmail.com", "YES", None), cfg, "s3cret")["status"] == 401
    con.close()


def test_send_batch_dry_run_sends_nothing(tmp_path):
    (tmp_path / "approvals.yaml").write_text("channel: email\nemail_to: o@x.com\n")
    r = notify.send_batch(tmp_path, [(tk(1), "ask")], {}, dry_run=True, smtp=lambda *a: pytest.fail("sent"))
    assert r["sent"] is False and (tmp_path / "outputs" / "act" / "outbox" / f"batch_{r['batch']}.email.json").exists()


def test_imap_poll_marks_read(tmp_path):
    con = connect(tmp_path / "warehouse.duckdb")
    init_schema(con)
    (tmp_path / "approvals.yaml").write_text("channel: email\nemail_to: o@gmail.com\nemail_approvers: [o@gmail.com]\n")
    env = {"APPROVAL_LINK_SECRET": "k"}
    r = notify.send_batch(tmp_path, [(tk(1), "ask")], env, dry_run=True)
    subj = json.loads((tmp_path / "outputs/act/outbox" / f"batch_{r['batch']}.email.json").read_text(encoding="utf-8"))["subject"]
    raw = reply(subj, "o@gmail.com", "YES")

    class Fake:
        seen = []
        def select(self, *_): pass
        def search(self, *_): return "OK", [b"7"]
        def fetch(self, i, _): return "OK", [(b"7 (RFC822)", raw)]
        def store(self, i, *_): self.seen.append(i)
        def logout(self): pass
    f = Fake()
    out = approvals.poll_imap(con, tmp_path, env, notify.load_config(tmp_path), imap=f)
    assert out[0]["ok"] and f.seen == [b"7"] and approvals.decided(con, "T-1") == "approved"
    con.close()


def _pause_rules():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents/d2c-meta-media-buyer/skills/decision-planner/scripts"))
    import pause_rules
    return pause_rules


def _camps(**roas):
    return pd.concat([pd.DataFrame({"date": pd.date_range("2025-01-01", periods=40), "campaign_id": c, "campaign_name": c,
                                    "spend": 1000.0, "purchase_value": 1000.0 * r, "purchases": 1.0 if r else 0.0})
                      for c, r in roas.items()])


def test_pause_bar_is_break_even_when_the_account_is_above_it():
    pr = _pause_rules()
    v = pr.judge(_camps(A=2.5, B=8.0), 3.0, 500, pr.knobs()).set_index("campaign_id")   # account 5.25: bar = 3.0
    assert v.verdict["A"] == "pause" and v.pause_bar["A"] == 3.0 and "break-even" in v.reason["A"]
    assert v.verdict["B"] == "scale"


def test_pause_bar_follows_the_account_when_it_is_under_break_even():
    pr = _pause_rules()
    v = pr.judge(_camps(A=2.5, B=1.0), 5.82, 500, pr.knobs()).set_index("campaign_id")  # account 1.75: bar = 1.31
    assert v.pause_bar["A"] == 1.31 and v.verdict["A"] == "keep"        # under break-even, but beats the account
    assert v.verdict["B"] == "pause" and "account" in v.reason["B"]
    k = pr.knobs()
    k["pause_share_of_account"] = 1.0
    assert pr.judge(_camps(A=2.5, B=1.0), 5.82, 500, k).set_index("campaign_id").verdict["B"] == "pause"


def test_no_purchase_at_three_cpa_and_never_under_the_r5_floor():
    pr = _pause_rules()
    d = _camps(A=2.5, Z=0)
    d = d[(d.campaign_id == "A") | (d.date >= "2025-02-08")]              # Z: last 2 days, 2,000 spent, no purchase
    v = pr.judge(d, 3.0, 500, pr.knobs()).set_index("campaign_id")        # 3x 500 = 1,500: pause
    assert v.verdict["Z"] == "pause" and "no purchase" in v.reason["Z"]
    assert pr.judge(d, 3.0, 800, pr.knobs()).set_index("campaign_id").verdict["Z"] == "launch_window"  # 2,400 not reached
    class Loose:   # a brand file that tries to go under R5
        def get(self, key, default=None):
            return 1.0 if key == "decisions.no_purchase_cpa_multiple" else default
    assert pr.knobs()["no_purchase_cpa_multiple"] == 3.0 and pr.knobs(Loose())["no_purchase_cpa_multiple"] == 1.5


def test_agent_whatif_and_ticket_note(ws):
    from core.sim import agent
    root, con = ws
    con.close()
    s = Sim(root)
    w = agent.whatif(s, "below_breakeven", {"window_days": 7, "share_of_breakeven": 1.0, "launch_days": 14}, "2025-07-01", money="cut")
    assert w["pauses"] >= 2 and w["gain"] > 0
    with pytest.raises(ValueError):
        agent.whatif(s, "made_up", {}, "2025-07-01")
    nw = {"months_back": 12, "money_mode": "move", "rules": {"below_bar": {"gain_learned_12m": -575984, "verdict": "avoid"}}}
    note = agent.ticket_note(nw, {"rule": "baseline_pause_rules"})
    assert "lost ₹575,984" in note and "avoid" in note
    assert agent.ticket_note(nw, {"rule": "something_else"}) == "" and agent.ticket_note(None, {}) == ""
