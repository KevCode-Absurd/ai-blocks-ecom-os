"""Monthly store gross profit. With real order lines and SKU costs (POAS_EXACT) it adds up the exact profit of every
line (core/engine/workspace.add_gross_profit, the same numbers as the warehouse). Otherwise it works from aggregates
(no order lines needed). Shared by retro-attribution,
signal QA and the dashboard so every view uses the same numbers.

gross profit per month = product GP (sales net of tax x mix margin)
                         - (shipping + packaging) x orders
                         - gateway fee on prepaid sales
                         - the losses after the sale that are switched on (core/engine/post_purchase.py):
                           expected RTO cost on COD orders, chargebacks on prepaid orders, refunds where the item is
                           kept, and product GP lost on refunds + reverse shipping per returned item
"""

from __future__ import annotations

import pandas as pd

from core.engine.workspace import Workspace


def lines_monthly(g: pd.DataFrame) -> pd.DataFrame:
    """Month totals from order lines that already carry gross_profit (workspace.lines_with_gp)."""
    m = g.order_ts.dt.strftime("%Y-%m")
    st = g.groupby(m).agg(sales=("price", "sum"), orders=("order_id", "nunique"), product_gp=("product_gp", "sum"),
                          order_costs=("order_costs", "sum"), gift_cost=("gift_cost", "sum"),
                          returns_loss=("returns_loss", "sum"), gp=("gross_profit", "sum"))
    st = st.rename_axis("month").reset_index()
    st["mix_margin"] = st.product_gp / st.sales  # product GP per rupee of sales
    return st


def type_ratios(g: pd.DataFrame, min_sales: float = 0.0) -> pd.DataFrame:
    """Gross profit per rupee of sales for each product type, by year and over all years (year = 'all').
    Used to turn what Meta says a campaign sold into profit when orders carry no campaign tag."""
    g = g.assign(year=g.order_ts.dt.strftime("%Y"))
    keys = ["product_group", "product_type"]
    by_year = g.groupby(["year", *keys]).agg(sales=("price", "sum"), gp=("gross_profit", "sum")).reset_index()
    every = g.groupby(keys).agg(sales=("price", "sum"), gp=("gross_profit", "sum")).reset_index().assign(year="all")
    out = pd.concat([by_year, every], ignore_index=True)
    out = out[out.sales > max(min_sales, 0)]
    out["gp_ratio"] = out.gp / out.sales
    return out


def monthly_gp(ws: Workspace) -> pd.DataFrame | None:
    mode = ws.margin_mode()
    no_report = not (ws.inputs / "store_monthly.csv").exists()
    if mode == "POAS_EXACT" or (mode == "POAS_ESTIMATED" and no_report):
        lines, kind = ws.order_lines()
        if lines is not None and kind == "real":
            g, prov = ws.lines_with_gp()
            st = lines_monthly(g)
            st["gp_ratio"] = st.gp / st.sales
            st["product_ratio"] = st.product_gp / st.sales
            st["overhead_ratio"] = st.product_ratio - st.gp_ratio
            st["gp_per_order"] = st.gp / st.orders
            st["breakeven_roas"] = st.sales / st.gp
            st["margin_mode"] = mode
            st["gp_source"] = "order_lines"
            return st
    st = ws.csv("inputs/store_monthly.csv")
    if st is None:
        return None
    from core.engine.metrics import current
    c = current(ws.costs())
    mt = ws.margins()
    cat = ws.csv("inputs/sales_by_category_monthly.csv")
    if mt is not None and cat is not None:
        cat = cat.assign(margin=[mt.margin(m, t) for m, t in zip(cat.product_group, cat.product_type)])
        mix = cat.groupby("month").apply(lambda g: (g.sales * g.margin).sum() / g.sales.sum(), include_groups=False).rename("mix_margin")
        st = st.merge(mix, on="month", how="left")
        st["mix_margin"] = st.mix_margin.fillna(st.mix_margin.mean())
        mode = "POAS_ESTIMATED"
    elif mt is not None:
        st["mix_margin"] = mt.margin("*", "*")
        mode = "POAS_ESTIMATED"
    else:
        st["mix_margin"] = float("nan")
        mode = "ROAS_MER_FALLBACK"
    cod = st.get("cod_share_pct", pd.Series(0, index=st.index)).fillna(0) / 100
    st["product_gp"] = st.sales / (1 + c.tax_pct) * st.mix_margin
    st["ship_pack"] = st.orders * c.per_order_fixed
    st["gateway"] = st.sales * (1 - cod) * c.gateway_pct
    st["rto"] = st.orders * cod * c.rto_rate_of_cod * c.rto_cost
    st["refund_loss"] = (st.get("refunds", 0) / (1 + c.tax_pct) * st.mix_margin + st.get("return_items", 0) * c.reverse_shipping
                         if c.returns_on else 0.0)
    net = st.sales / (1 + c.tax_pct)
    st["chargebacks"] = (st.orders * (1 - cod) * c.chargeback_fee
                         + net * (1 - cod) * (1.0 if c.chargeback_goods_lost else st.mix_margin)) * c.chargeback_rate
    st["refunds_kept"] = net * c.refund_no_return_rate
    st["gp"] = st.product_gp - st.ship_pack - st.gateway - st.rto - st.refund_loss - st.chargebacks - st.refunds_kept
    st["gp_ratio"] = st.gp / st.sales                     # gross profit per rupee of sales
    st["product_ratio"] = st.product_gp / st.sales        # before order-level costs
    st["overhead_ratio"] = st.product_ratio - st.gp_ratio  # order-level costs per rupee of sales
    st["gp_per_order"] = st.gp / st.orders
    st["breakeven_roas"] = st.sales / st.gp
    st["margin_mode"] = mode
    st["gp_source"] = "store_monthly"
    return st
