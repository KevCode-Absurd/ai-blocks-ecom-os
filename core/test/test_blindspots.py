"""Blindspot checks (account-auditor/scripts/blindspots.py) on a synthetic brand: fewer buyers hidden by a price rally,
line break-evens, untested lift, stale numbers in the brand files. No network, no client data."""

from __future__ import annotations

import json
import sys

import pandas as pd
import pytest
import yaml

from core.engine.workspace import REPO

sys.path.insert(0, str(REPO / "agents" / "d2c-meta-media-buyer" / "skills" / "account-auditor" / "scripts"))
import blindspots as B


def _brand(root, *, stale=True, holdout=False):
    (root / "inputs").mkdir(parents=True)
    (root / "meta").mkdir()
    (root / "brand_brain").mkdir()
    rows, oid = [], 1
    months = pd.period_range("2023-01", "2025-12", freq="M")
    for i, m in enumerate(months):
        year = i // 12
        n = 300 - 60 * year                       # buyers fall 300 -> 180 a month
        price = 10000 * (1 + 0.5 * year)           # prices rise with the metal: x2 over two years
        for k in range(n):
            silver = k % 10 == 0
            cust = f"c{oid}" if k % 3 else f"r{k % 40}"   # a third are repeat buyers
            rows.append({"order_id": oid, "line_id": 1, "customer_id": cust, "order_ts": f"{m}-{1 + k % 27:02d}",
                         "sku": f"S{k % 50}", "product_name": "x", "product_group": "Silver" if silver else "Gold",
                         "product_type": "Rings" if silver else "Chain", "quantity": 1,
                         "price": price / 4 if silver else price, "discount": 0, "payment_mode": "unknown",
                         "status": "completed", "returned": False, "refund": 0, "utm_source": ""})
            oid += 1
    pd.DataFrame(rows).to_csv(root / "inputs" / "order_lines.csv", index=False)
    (root / "inputs" / "category_margins.csv").write_text(
        "product_group,product_type,gross_margin_pct,basis\n*,*,20,test\nSilver,*,60,test\n", encoding="utf-8")
    weeks = pd.date_range("2022-12-30", "2026-01-30", freq="7D")
    pd.DataFrame({"week": weeks.strftime("%Y-%m-%d"),
                  "gold_inr_10g": [50000 * (1 + (w - weeks[0]).days / 730 * 0.5) for w in weeks]}).to_csv(
        root / "inputs" / "cost_index_weekly.csv", index=False)
    (root / "inputs" / "cost_index_rules.yaml").write_text(yaml.safe_dump(
        {"as_of": "2026-01-01", "band": 0.1, "rules": [{"name": "gold", "index": "gold_inr_10g", "share": 0.9, "product_group": "Gold"}]}),
        encoding="utf-8")
    camp = []
    for i, m in enumerate(months):
        year = i // 12
        camp += [{"month": str(m), "campaign_id": "1", "campaign_name": "Chains - prospecting", "spend": 100000,
                  "purchases": 40 - 10 * year, "purchase_value": 350000, "reach": 1500000},
                 {"month": str(m), "campaign_id": "2", "campaign_name": "All products catalogue", "spend": 100000,
                  "purchases": 30 - 8 * year, "purchase_value": 400000, "reach": 1000000}]
    pd.DataFrame(camp).to_csv(root / "meta" / "insights_campaign_monthly.csv", index=False)
    pd.DataFrame([{"audience_id": 1, "name": "CA - Purchase - 180 days", "subtype": "WEBSITE", "approx_size_lower": 20,
                   "adsets_excluding_n": 1, "adsets_excluding": "999999:old ad set"},
                  {"audience_id": 2, "name": "CA - Website visitors - 180 days", "subtype": "WEBSITE", "approx_size_lower": 20,
                   "adsets_excluding_n": 0, "adsets_excluding": ""}]).to_csv(root / "meta" / "audiences.csv", index=False)
    pd.DataFrame([{"adset_id": "111111", "effective_status": "ACTIVE", "attribution_setting": "1d_view_7d_click",
                   "attribution_spec": '[{"event_type": "VIEW_THROUGH", "window_days": 1}]'}]).to_csv(root / "meta" / "adsets.csv", index=False)
    (root / "brand_brain.json").write_text(json.dumps({"economics": {"target_roas": 3.0}}), encoding="utf-8")
    md = "# Economics\n\n| **Break-even ROAS** | **about 5.1** |\n"
    if stale:
        md += "\nOld note: a break-even ROAS of about 2.2 means a campaign at 3.0 makes money.\n"
    md += "\n## Superseded\nThe 2024 margins gave break-even ROAS of about 1.9 (do not quote).\n"
    (root / "brand_brain" / "09_economics.md").write_text(md, encoding="utf-8")
    (root / "outputs" / "decision-planner").mkdir(parents=True)
    (root / "outputs" / "decision-planner" / "replay_summary.json").write_text(json.dumps({"breakeven_roas": 5.0}))
    (root / "goal.yaml").write_text(yaml.safe_dump({"goal": {"name": "revenue", "label": "Revenue first",
                                                             "floors": {"min_roas_x_breakeven": None}},
                                                    "replay": {"goal_line": {"gross_profit": -250000}}}), encoding="utf-8")
    if holdout:
        from core.memory.warehouse import connect, init_schema
        con = connect(root / "warehouse.duckdb")
        init_schema(con)
        con.execute("INSERT INTO main.experiments (experiment_id, name, hypothesis, primary_metric, design, status) "
                    "VALUES (?, ?, ?, ?, ?, ?)", ["E1", "Geo holdout south", "Meta adds orders", "store orders",
                                                  json.dumps({"type": "geo holdout", "weeks": 4}), "read_out"])
        con.close()
    return root


def _by(res):
    return {c["check"]: c for c in res["checks"]}


@pytest.fixture()
def res(tmp_path):
    return B.run(_brand(tmp_path / "brand-x"))


def test_fewer_buyers_hidden_by_prices_is_flagged(res):
    c = _by(res)["buyers_vs_rupees"]
    assert c["status"] == "flag" and c["severity"] == "high"
    n = c["numbers"]                     # Dec-Nov windows: the last full month is Nov 2025
    assert n["orders_change_pct"] == pytest.approx(-24.5, abs=1)
    assert n["revenue_change_pct"] >= n["orders_change_pct"] + 15          # rupees held while buyers fell
    now, old = res["years"][0], res["years"][-1]
    assert now["price_level"] > old["price_level"]
    assert now["meta_roas_at_today_prices"] < old["meta_roas_at_today_prices"]   # at one price level, ROAS fell
    assert old["meta_roas_at_today_prices"] > old["meta_roas"]             # old rupees were worth more metal


def test_each_line_is_judged_at_its_own_break_even(res):
    c = _by(res)["product_lines"]
    lines = {d["line"]: d for d in c["lines"]}
    assert lines["Silver / Rings"]["margin"] > lines["Gold / Chain"]["margin"]
    assert lines["Silver / Rings"]["breakeven_roas"] < lines["Gold / Chain"]["breakeven_roas"]
    assert lines["Gold / Chain"]["meta_spend_share"] == pytest.approx(0.5, abs=0.01)
    assert c["status"] == "flag" and "Silver / Rings" in c["finding"]      # high margin, no named spend
    assert "Gold / Chain ROAS 3.5" in c["finding"]                          # named campaigns under their own break-even


def test_untested_lift_tags_views_audiences_and_goal(res):
    by = _by(res)
    assert by["incrementality"]["status"] == "flag"
    assert by["existing_customers"]["status"] == "flag" and "0 of 1 live ad sets" in by["existing_customers"]["finding"]
    assert by["view_through"]["status"] == "flag"
    assert by["audience_sizes"]["status"] == "flag"
    assert by["tracking_tags"]["status"] == "flag"
    assert by["goal_floor"]["status"] == "flag" and "−₹250,000" in by["goal_floor"]["finding"]
    assert res["flags"] == sum(c["status"] == "flag" for c in res["checks"]) and res["say"]


def test_stale_numbers_in_brand_files_are_named(res, tmp_path):
    c = _by(res)["stated_numbers"]
    assert c["status"] == "flag"
    assert [f["says"] for f in c["numbers"]["files"]] == [2.2]             # 5.1 agrees with 5.0; superseded 1.9 skipped
    assert "target ROAS 3.0 is below break-even" in c["finding"]
    clean = B.run(_brand(tmp_path / "brand-y", stale=False))
    assert _by(clean)["stated_numbers"]["numbers"]["files"] == []


def test_a_read_out_holdout_clears_the_lift_flag(tmp_path):
    r = B.run(_brand(tmp_path / "brand-z", holdout=True))
    assert _by(r)["incrementality"]["status"] == "ok"
    saved = json.loads((tmp_path / "brand-z" / B.OUT).read_text(encoding="utf-8"))
    assert saved["checks"] and saved["breakeven_roas"] == 5.0
