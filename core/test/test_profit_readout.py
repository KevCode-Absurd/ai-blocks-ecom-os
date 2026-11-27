import importlib.util
from pathlib import Path

import pandas as pd

from core.engine.metrics import CostAssumptions
from core.engine.products import focus_from_name
from core.engine.store_gp import type_ratios
from core.engine.workspace import add_gross_profit, gift_cost_per_line

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "retro_poas", ROOT / "agents/d2c-meta-media-buyer/skills/data-analyst/scripts/retro_poas.py")
retro_poas = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(retro_poas)


def _lines():
    return pd.DataFrame({
        "order_id": [1, 1, 2, 3], "line_id": [1, 2, 1, 1], "customer_id": ["a", "a", "b", "a"],
        "order_ts": pd.to_datetime(["2025-10-21", "2025-10-21", "2025-10-21", "2025-12-01"]),
        "sku": ["X", "Y", "X", "X"], "product_group": ["Gold"] * 4, "product_type": ["Rings"] * 4,
        "quantity": [1, 1, 1, 1], "price": [20000.0, 20000.0, 10000.0, 50000.0], "discount": [0.0] * 4,
        "payment_mode": ["prepaid"] * 4, "returned": [False] * 4,
    })


CAL = pd.DataFrame({"event_name": ["Diwali", "Old draft"], "start_date": ["2025-10-20", "2025-12-01"],
                    "end_date": ["2025-10-25", "2025-12-01"], "is_sale": [True, True], "status": ["confirmed", "draft"],
                    "gift_min_order": [35000, None], "gift_cost": [1000, None]})


def test_gift_goes_to_big_orders_inside_the_event_only():
    gift = gift_cost_per_line(_lines(), CAL)
    assert list(gift) == [500.0, 500.0, 0.0, 0.0]     # order 1 (40k) split over 2 lines; order 2 too small; order 3 outside
    rejected = CAL.assign(status=["rejected", "draft"])
    assert gift_cost_per_line(_lines(), rejected).sum() == 0


def test_gift_cost_comes_off_gross_profit():
    c = CostAssumptions()
    cogs = pd.DataFrame({"sku": ["X", "Y"], "unit_cogs": [0.0, 0.0]})
    with_gift = add_gross_profit(_lines(), "POAS_EXACT", c, None, cogs, calendar=CAL)
    without = add_gross_profit(_lines(), "POAS_EXACT", c, None, cogs)
    assert without.gross_profit.sum() - with_gift.gross_profit.sum() == 1000


def test_variant_type_needs_its_own_word_in_the_name():
    import re
    ms = [(re.compile(r"\bbracelet", re.I), "Gold", "Bracelets", 8), (re.compile(r"\bbracelet", re.I), "Gold", "Bracelet - LGD", 13),
          (re.compile(r"\bring", re.I), "Gold", "Rings", 4)]
    assert focus_from_name("TOF - Bracelets Ads - May", ms) == ("Gold", "Bracelets")
    assert focus_from_name("LGD Bracelet launch", ms) == ("Gold", "Bracelet - LGD")
    assert focus_from_name("LGD Bracelets and Rings", ms) is None          # two products: mixed
    assert focus_from_name("Catalogue - all", ms) is None


def test_day_types_confirmed_beats_draft_and_rejected_is_ignored():
    days = pd.date_range("2025-10-19", "2025-12-02")
    cal = pd.concat([CAL, pd.DataFrame({"event_name": ["No"], "start_date": ["2025-11-10"], "end_date": ["2025-11-12"],
                                        "is_sale": [True], "status": ["rejected"]})])
    t = retro_poas.day_types(cal, days)
    assert t[pd.Timestamp("2025-10-19")] == "evergreen" and t[pd.Timestamp("2025-10-22")] == "sale_confirmed"
    assert t[pd.Timestamp("2025-12-01")] == "sale_draft" and t[pd.Timestamp("2025-11-11")] == "evergreen"


def test_first_order_flags_every_line_of_it():
    assert list(retro_poas.first_orders(_lines())) == [True, True, True, False]


def test_type_ratios_by_year_and_all():
    g = _lines().assign(gross_profit=[2000.0, 2000.0, 1000.0, 10000.0])
    tr = type_ratios(g).set_index("year")
    assert abs(tr.loc["2025", "gp_ratio"] - 15000 / 100000) < 1e-9 and "all" in tr.index
