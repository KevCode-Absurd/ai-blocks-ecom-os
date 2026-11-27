"""Baseline pause / hold / scale rules (rules.md R24): judged on the pause bar after a launch window.

Most cases add a steady reference campaign (REF, ROAS 8) so the account sits above break-even and the pause bar is
break-even; tests/test_sim.py covers an account under break-even, where the bar follows the account."""

import importlib.util
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
_p = ROOT / "agents/d2c-meta-media-buyer/skills/decision-planner/scripts/pause_rules.py"
_spec = importlib.util.spec_from_file_location("pause_rules", _p)
pr = importlib.util.module_from_spec(_spec)
sys.modules["pause_rules"] = pr
_spec.loader.exec_module(pr)

K = pr.knobs()
END = pd.Timestamp("2026-11-20")


def _camp(cid, days, roas_fn, spend=10000, buys=1):
    rows = []
    for i in range(days):
        d = END - pd.Timedelta(days=days - 1 - i)
        rows.append({"date": d, "campaign_id": cid, "campaign_name": f"C{cid}", "spend": spend,
                     "purchase_value": spend * roas_fn(i, days), "purchases": buys})
    return rows


def _ref(days):
    return _camp("REF", days, lambda i, n: 8.0)


def _v(rows, be=5.0, cpa=20000, k=K, **kw):
    return pr.judge(pd.DataFrame(rows), be, cpa, k, **kw).set_index("campaign_id").loc["1"]


def test_new_campaign_is_not_judged_inside_the_launch_window():
    d = pd.DataFrame(_camp("1", 10, lambda i, n: 1.0))
    v = pr.judge(d, 5.0, 20000, K).iloc[0]
    assert v.verdict == "launch_window" and K["launch_days"] == 14


def test_launch_window_stretches_for_a_long_purchase_cycle_but_dead_spend_still_pauses():
    k = pr.knobs(); k["purchase_cycle_days"] = 10; k = {**k, "launch_days": max(k["launch_grace_days"], 20)}
    d = pd.DataFrame(_camp("1", 18, lambda i, n: 1.0))
    assert pr.judge(d, 5.0, 20000, k).iloc[0].verdict == "launch_window"
    dead = pd.DataFrame(_camp("2", 5, lambda i, n: 0.0, spend=13000, buys=0))
    assert pr.judge(dead, 5.0, 20000, K).iloc[0].verdict == "pause"       # 65k spent, no purchase, past 3x CPA
    early = pd.DataFrame(_camp("2", 5, lambda i, n: 0.0, spend=8000, buys=0))
    assert pr.judge(early, 5.0, 20000, K).iloc[0].verdict == "launch_window"   # 40k: past 1.5x but not 3x


def test_two_weeks_under_the_bar_after_launch_pauses_and_reports_overdue_days():
    v = _v(_camp("1", 40, lambda i, n: 8.0 if i < 25 else 3.0) + _ref(40))
    assert v.verdict == "pause" and v.roas_window == 3.0 and v.pause_bar <= 5.0
    fired = pd.Timestamp(v.fired_on)
    assert pd.Timestamp("2026-11-06") < fired < END and v.days_overdue == (END - fired).days - K["pause_within_days"]


def test_under_target_but_over_breakeven_is_kept_and_a_sale_holds_a_pause():
    assert _v(_camp("1", 30, lambda i, n: 5.5) + _ref(30)).verdict == "keep"
    cal = pd.DataFrame([{"event_name": "Black Friday", "start_date": "2026-11-22", "end_date": "2026-11-30", "status": "confirmed"}])
    bad = _camp("1", 30, lambda i, n: 2.0) + _ref(30)
    v = _v(bad, calendar=cal)
    assert v.verdict == "hold_for_sale" and "Black Friday" in v.sale
    cal.loc[0, "status"] = "draft"
    assert _v(bad, calendar=cal).verdict == "pause"


def test_scale_needs_two_windows_over_headroom():
    assert pr.judge(pd.DataFrame(_camp("1", 30, lambda i, n: 6.0)), 5.0, 20000, K).iloc[0].verdict == "scale"
    one = pd.DataFrame(_camp("1", 30, lambda i, n: 6.0 if i >= 23 else 5.2))
    assert pr.judge(one, 5.0, 20000, K).iloc[0].verdict == "keep"
    assert K["scale_step_pct"] <= 20
