"""Cards, approvals and briefs speak the brand's own currency, and the packet uses the brand's own break-even."""
import json
from datetime import date

import duckdb
import pytest

from core.act import notify
from core.engine import currency, weekly_moves
from core.orchestrator import agent_os, board, board_exec, explain

TICKET = {"ticket_id": "T-1", "action": "pause", "entity_name": "Prospecting", "level": "campaign", "confidence": "high",
          "gp_at_stake_per_month": 78981, "revenue_at_stake_per_month": 459672,
          "evidence": {"roas_window": 1.56, "breakeven_roas": 5.82, "spend": 21000, "purchases": 6, "window_days": 7}}


def _brand(tmp_path, cur):
    root = tmp_path / f"brand-{cur.lower()}"
    root.mkdir()
    (root / "workspace.yaml").write_text(f"name: Brand X\ncurrency: {cur}\ngross_margin: 0.5\n", encoding="utf-8")
    return root


@pytest.mark.parametrize(("cur", "has", "never"), [("USD", "$3,000 a day", "₹"), ("AED", "AED 3,000 a day", "₹"),
                                                   ("INR", "₹3,000 a day", "$")])
def test_a_ticket_card_uses_the_brands_currency_everywhere(cur, has, never):
    c = notify.card(TICKET, "", cur)
    words = json.dumps(c, ensure_ascii=False) + notify.slack(c, "C1")["blocks"][0]["text"]["text"]
    assert has in words and never not in words
    assert f"for every {currency.symbol(cur)}1" in words


def test_a_board_card_uses_the_brands_currency(tmp_path):
    root = _brand(tmp_path, "USD")
    c = board.post_card(root, agent="store_commerce", kind="stock_visibility", title="Hide 2 sold-out products",
                        why="Sold out.", money_at_stake=4200, confidence="high", payload={"action": "hide", "spend": 900})
    words = json.dumps(c["explain"], ensure_ascii=False)
    assert "$4,200" in words and "$900" in words and "₹" not in words
    assert board_exec._money(root, 1200) == "$1,200" and agent_os._fmt_money(root, 1200, sign=True) == "+$1,200"
    assert board_exec._money(_brand(tmp_path, "INR"), 1200) == "₹1,200"


def test_money_stays_hidden_in_every_currency(tmp_path):
    root = _brand(tmp_path, "AED")
    board.post_card(root, agent="store_commerce", kind="stock_visibility", title="Hide 2 sold-out products",
                    why="Sold out. AED 4,200 spent on them.", money_at_stake=4200, confidence="high",
                    payload={"action": "hide", "spend": 900})
    v = json.dumps(board.view(root, money=False)["cards"][0]["explain"], ensure_ascii=False)
    assert "4,200" not in v and "900" not in v


def test_the_writer_is_told_the_brands_currency():
    assert "per rupee" in explain.voice("INR") and "Rupees as ₹ with Indian commas." in explain.explain_rules("INR")
    usd = explain.voice("USD") + explain.explain_rules("USD")
    assert "per dollar" in usd and "$12,345" in usd and "upee" not in usd and "{" not in usd


def test_weekly_moves_name_the_brands_money(tmp_path):
    prof = {"breakeven_roas": 2.0, "campaigns": [{"campaign_id": "1", "campaign": "A", "live": True, "spend": 7000,
                                                  "purchases": 9, "profit_roas": 0.5}]}
    for cur, unit in (("USD", "dollar"), ("INR", "rupee")):
        out = weekly_moves.budget_moves(_brand(tmp_path, cur), date(2026, 12, 1), prof, budget_of=lambda _c: 1000.0)
        assert f"per {unit} spent" in out["moves"][0]["why"] and f"per {unit} " in out["rule"]


def test_the_packet_uses_the_brands_own_break_even(tmp_path):
    root = _brand(tmp_path, "USD")
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    con.execute("CREATE TABLE meta_daily_insights (date DATE, level VARCHAR, entity_id VARCHAR, entity_name VARCHAR, "
                "spend DOUBLE, purchase_value DOUBLE)")
    con.execute("INSERT INTO meta_daily_insights VALUES ('2026-12-01', 'account', 'a', 'Account', 100, 220), "
                "('2026-12-01', 'campaign', '1', 'Prospecting', 100, 220)")
    con.close()
    from core.console.api import breakeven
    be = breakeven(root)
    assert be and be != 2.5
    snap = agent_os._warehouse_yesterday_snapshot(root)
    assert snap["breakeven_roas"] == round(be, 2)
    assert snap["top_winner"]["name"] == "Prospecting"      # 2.2x beats this brand's 2.0; against the old 2.5 it was a leak
