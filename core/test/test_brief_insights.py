"""The morning brief's performance analyst (core/alwayson/brief_insights.py): 7-day tables and the changes to make."""

from datetime import date, timedelta

import duckdb

from core.alwayson import brief_insights as B

Y = date(2026, 12, 9)
BE = 3.0


def _wh(tmp_path, rows):
    con = duckdb.connect(str(tmp_path / "warehouse.duckdb"))
    con.execute("CREATE TABLE meta_daily_insights (date DATE, level VARCHAR, entity_id VARCHAR, entity_name VARCHAR, "
                "campaign_id VARCHAR, adset_id VARCHAR, ad_id VARCHAR, spend DOUBLE, purchase_value DOUBLE, "
                "purchases DOUBLE, link_clicks DOUBLE, add_to_cart DOUBLE, is_promo_day BOOLEAN)")
    con.executemany("INSERT INTO meta_daily_insights VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.close()
    return tmp_path


def _day(i):
    return Y - timedelta(days=i)


def _rows(*, loser_runs_yesterday=True):
    out = []
    for i in range(14):
        d = _day(i)
        # ad set L loses money (ROAS 1.0), ad set W wins (ROAS 5.0); both in campaign C
        l_sp = 0.0 if (i == 0 and not loser_runs_yesterday) else 3000.0
        out += [(d, "adset", "L", "Losing set", "C", "L", None, l_sp, l_sp * 1.0, 1, 50, 5, False),
                (d, "adset", "W", "Winning set", "C", "W", None, 2000.0, 10000.0, 2, 40, 6, False),
                (d, "campaign", "C", "Campaign one", "C", None, None, l_sp + 2000, l_sp + 10000, 3, 90, 11, False),
                (d, "account", "A", "Account", None, None, None, l_sp + 2000, l_sp + 10000, 3, 90, 11, False),
                (d, "ad", "a1", "Ad one", "C", "L", "a1", l_sp, l_sp, 1, 50, 5, False),
                (d, "ad", "w1", "Ad two", "C", "W", "w1", 2000.0, 10000.0, 2, 40, 6, False)]
    return out


def test_performance_gives_seven_days_two_weeks_and_campaigns(tmp_path):
    root = _wh(tmp_path, _rows())
    p = B.performance(root, Y)
    assert [d["day"] for d in p["days"]] == [(_day(6 - i)).isoformat() for i in range(7)]
    assert p["week"]["spend"] == 7 * 5000 and p["prev_week"]["spend"] == 7 * 5000
    assert p["campaigns"][0]["name"] == "Campaign one" and abs(p["campaigns"][0]["share"] - 1.0) < 1e-9


def test_losing_ad_set_and_winner_are_found_and_ranked_by_money(tmp_path):
    root = _wh(tmp_path, _rows())
    acts = B.actions(root, Y, BE)
    kinds = {a["kind"]: a for a in acts}
    assert "losing_adset" in kinds and kinds["losing_adset"]["entity_id"] == "L"
    assert "winner" in kinds and kinds["winner"]["entity_id"] == "W"
    loss = kinds["losing_adset"]["money_per_month"]
    assert abs(loss - (21000 - 21000 / BE) * 30 / 7) < 2
    assert acts == sorted(acts, key=lambda a: (-a["money_per_month"], -a["confidence"]))


def test_paused_ad_set_gets_no_budget_advice(tmp_path):
    root = _wh(tmp_path, _rows(loser_runs_yesterday=False))
    assert all(a["entity_id"] != "L" for a in B.actions(root, Y, BE))


def test_open_ticket_and_no_break_even_suppress_actions(tmp_path):
    root = _wh(tmp_path, _rows())
    assert all(a["entity_id"] != "L" for a in B.actions(root, Y, BE, open_entities={"L"}))
    assert B.actions(root, Y, None) == []


def test_items_say_honestly_that_a_yes_does_not_change_meta(tmp_path):
    root = _wh(tmp_path, _rows())
    items = B.as_items(B.actions(root, Y, BE), "Brand")
    assert items and all(i["needs_yes"] and "not made in Meta automatically" in i["facts"]["what_happens_on_a_yes"]
                         for i in items)
