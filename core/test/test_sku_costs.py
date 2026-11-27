import pandas as pd

from core.connect.sku_costs import match, read_costs


def test_cost_sheet_gets_names_from_sales_and_nearest_size(tmp_path):
    f = tmp_path / "costs.csv"
    f.write_text("SKU,COGS\nab-1,100\nRING-9_12,50\nRING-9_16,70\nNEVER-1,10\n", encoding="utf-8")
    costs = read_costs(f)
    lines = pd.DataFrame({
        "order_ts": ["2026-01-01", "2026-02-01", "2026-03-01", "2026-03-02"],
        "sku": ["AB-1", "RING-9_13", "OTHER-2", "AB-1"],
        "product_name": ["Blue Top", "Gold Ring", "Mystery", "Blue Top v2"],
        "product_group": ["Women", "Gold", "Gold", "Women"], "product_type": ["Tops", "Rings", "Rings", "Tops"],
        "price": [200, 100, 300, 0], "quantity": [1, 1, 1, 0],
    })
    staged, unmatched, rep = match(costs, lines, "2026-11-25")
    row = staged.set_index("sku").loc["AB-1"]
    assert row.product_title == "Blue Top" and row.unit_cogs == 100 and row.valid_from == "2026-11-25"
    assert staged.set_index("sku").loc["NEVER-1", "match"] == "not_sold"
    assert staged.set_index("sku").loc["RING-9_12", "product_title"] == "Gold Ring"  # size 13 -> nearest costed size 12
    assert rep["match_kinds_by_line"] == {"exact": 1, "other_size": 1, "unmatched": 1}
    assert list(unmatched.sku_key) == ["OTHER-2"]
    assert abs(rep["revenue_covered"] - 0.5) < 1e-9
