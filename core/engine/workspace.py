"""One brand's workspace (clients/<brand>/): finds inputs, decides the margin tier, adds gross profit.

Skills never open brand files directly; they ask the workspace, so every output knows
whether it stands on real, default or simulated data.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from core.engine.metrics import CostAssumptions, MarginTable, load_cost_assumptions
from core.engine.products import normalize

REPO = Path(__file__).resolve().parents[2]
# Which agent pack to use. A fork lives in agents/<its-id>/; `python -m core.pack run` sets AIB_AGENT from the
# brand's workspace.yaml so every script in that run reads the fork's jobs, rules, tuning and templates.
AGENT_DIR = Path(os.environ["AIB_AGENT_DIR"]) if os.environ.get("AIB_AGENT_DIR") else REPO / "agents" / os.environ.get("AIB_AGENT", "d2c-meta-media-buyer")


@dataclass
class Provenance:
    margin_mode: str
    costs: str
    orders: str  # real | simulated | missing
    notes: list[str] = field(default_factory=list)

    def stamp(self) -> dict:
        return {"margin_mode": self.margin_mode, "costs": self.costs, "orders": self.orders, "notes": self.notes}


class Workspace:
    def __init__(self, path: str | Path):
        self.root = Path(path).resolve()
        if not self.root.exists():
            raise FileNotFoundError(self.root)
        self.inputs = self.root / "inputs"
        self.meta = self.root / "meta"
        self.outputs = self.root / "outputs"
        self.outputs.mkdir(exist_ok=True)

    # --- brand brain -------------------------------------------------------------
    def brain(self) -> dict:
        p = self.root / "brand_brain.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    # --- costs and margins ---------------------------------------------------------
    def costs(self):
        """Dated cost assumptions ([(valid_from, CostAssumptions)]) when the file has a valid_from column, else one set."""
        p = self.inputs / "cost_assumptions.csv"
        if p.exists():
            df = pd.read_csv(p, dtype=str, keep_default_na=False)
            if "valid_from" in df and df.valid_from.str.strip().ne("").any():
                from core.engine.metrics import dated_cost_assumptions  # noqa: PLC0415
                return dated_cost_assumptions(df.to_dict("records"), "brand")
            return load_cost_assumptions(p, "brand")
        return load_cost_assumptions(AGENT_DIR / "templates" / "cost_assumptions.csv", "default")

    def margin_mode(self) -> str:
        if (self.inputs / "sku_cogs.csv").exists():
            return "POAS_EXACT"
        if (self.inputs / "category_margins.csv").exists():
            return "POAS_ESTIMATED"
        return "ROAS_MER_FALLBACK"

    def margins(self) -> MarginTable | None:
        p = self.inputs / "category_margins.csv"
        return MarginTable.from_csv(p) if p.exists() else None

    # --- data ------------------------------------------------------------------------
    def csv(self, rel: str) -> pd.DataFrame | None:
        p = self.root / rel
        return normalize(pd.read_csv(p)) if p.exists() else None

    def order_lines(self) -> tuple[pd.DataFrame | None, str]:
        real = self.inputs / "order_lines.csv"
        sim = self.inputs / "simulated" / "order_lines.csv"
        if real.exists():
            df, kind = normalize(pd.read_csv(real, parse_dates=["order_ts"])), "real"
        elif sim.exists():
            df, kind = normalize(pd.read_csv(sim, parse_dates=["order_ts"])), "simulated"
        else:
            return None, "missing"
        df["returned"] = df.returned.astype(str).str.lower().isin(["true", "1", "yes"])
        return df, kind

    def provenance(self) -> Provenance:
        _, kind = self.order_lines()
        from core.engine.metrics import current  # noqa: PLC0415
        c = current(self.costs())
        notes = []
        if kind == "simulated":
            notes.append("Order lines are SIMULATED from store aggregates: shape only, not facts. No ticket may use them.")
        if c.source == "default":
            notes.append("Per-order costs are industry defaults, not the brand's.")
        return Provenance(self.margin_mode(), c.source, kind, notes)

    # --- Meta data, column names normalised -------------------------------------------------
    @staticmethod
    def norm_meta(df: pd.DataFrame) -> pd.DataFrame:
        """Map whatever the pull wrote to: month/date, spend, purchases, purchase_value, impressions, clicks..."""
        cols = {c: c.lower().strip() for c in df.columns}
        df = df.rename(columns=cols)
        alias = {
            "spend": ["spend", "spend_rs", "amount_spent"],
            "purchases": ["purchases", "purchase", "meta_purchases", "actions_purchase", "omni_purchase", "website_purchases"],
            "purchase_value": ["purchase_value", "purchase_value_rs", "meta_value_rs", "action_values_purchase", "purchases_value", "website_purchase_value", "purchase_conversion_value"],
            "date": ["date", "date_start", "day"],
            "month": ["month", "month_start"],
            "link_clicks": ["link_clicks", "inline_link_clicks"],
            "landing_page_views": ["landing_page_views", "landing_page_view", "lpv"],
            "add_to_cart": ["add_to_cart", "adds_to_cart", "atc"],
            "video_3s": ["video_3s_plays", "video_3_sec_plays", "three_second_plays", "video_plays_3s", "video_3s"],
            "thruplays": ["thruplays", "video_thruplay", "thruplay", "video_thruplay_watched_actions"],
        }
        for target, opts in alias.items():
            if target in df.columns:
                continue
            for o in opts:
                if o in df.columns:
                    df = df.rename(columns={o: target})
                    break
        if "month" not in df.columns and "date" in df.columns:
            df["month"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m")
        elif "month" in df.columns:
            df["month"] = pd.to_datetime(df["month"].astype(str).str[:7] + "-01").dt.strftime("%Y-%m")
        for c in ("spend", "purchases", "purchase_value", "impressions", "reach", "clicks", "link_clicks", "landing_page_views",
                  "add_to_cart", "video_3s", "thruplays"):
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
        return df

    def meta_table(self, name: str) -> pd.DataFrame | None:
        p = self.meta / name
        return self.norm_meta(pd.read_csv(p)) if p.exists() else None

    def meta_account_monthly(self) -> tuple[pd.DataFrame | None, str]:
        for name in ("insights_account_daily.csv", "insights_campaign_monthly.csv", "insights_campaign_daily.csv"):
            d = self.meta_table(name)
            if d is not None and "spend" in d.columns:
                agg = d.groupby("month", as_index=False)[["spend", "purchases", "purchase_value"]].sum()
                return agg, f"meta/{name}"
        legacy = self.root / "meta_monthly.csv"
        if legacy.exists():
            return self.norm_meta(pd.read_csv(legacy))[["month", "spend", "purchases", "purchase_value"]], "meta_monthly.csv"
        return None, "missing"

    # --- gross profit per line ----------------------------------------------------------
    def lines_with_gp(self) -> tuple[pd.DataFrame | None, Provenance]:
        df, kind = self.order_lines()
        prov = self.provenance()
        if df is None:
            return None, prov
        cogs = pd.read_csv(self.inputs / "sku_cogs.csv") if prov.margin_mode == "POAS_EXACT" else None
        from core.engine.cost_index import CostIndex
        return add_gross_profit(df, prov.margin_mode, self.costs(), self.margins(), cogs, prov.notes, CostIndex.load(self.root),
                                self.csv("inputs/sales_calendar.csv")), prov


def gift_cost_per_line(df: pd.DataFrame, calendar: pd.DataFrame | None) -> pd.Series:
    """Cost of a free gift on sale days: an order placed inside an event that names gift_min_order and gift_cost,
    worth at least gift_min_order, carries gift_cost (split across its lines). Rejected events never count."""
    out = pd.Series(0.0, index=df.index)
    if calendar is None or not {"gift_min_order", "gift_cost", "start_date", "end_date"} <= set(calendar.columns):
        return out
    ev = calendar.copy()
    ev["gift_cost"] = pd.to_numeric(ev.gift_cost, errors="coerce")
    ev["gift_min_order"] = pd.to_numeric(ev.gift_min_order, errors="coerce").fillna(0)
    ev = ev[ev.gift_cost.fillna(0) > 0]
    if "status" in ev:
        ev = ev[ev.status.astype(str).str.lower() != "rejected"]
    if ev.empty:
        return out
    day = pd.to_datetime(df.order_ts)
    day = (day.dt.tz_localize(None) if day.dt.tz is not None else day).dt.normalize()
    total = df.groupby("order_id").price.transform("sum")
    n_lines = df.groupby("order_id").price.transform("size")
    gift = pd.Series(0.0, index=df.index)
    for _, e in ev.iterrows():
        inside = day.between(pd.Timestamp(e.start_date), pd.Timestamp(e.end_date)) & (total >= e.gift_min_order)
        gift = gift.where(~inside, gift.clip(lower=float(e.gift_cost)))  # overlapping events: one gift, the dearer
    return gift / n_lines


def add_gross_profit(df: pd.DataFrame, mode: str, c: CostAssumptions, mt: MarginTable | None,
                     sku_cogs: pd.DataFrame | None, notes: list[str] | None = None, cost_index=None,
                     calendar: pd.DataFrame | None = None) -> pd.DataFrame:
    """Gross profit per order line under the margin tier `mode`. Shared by the workspace scripts and the warehouse
    build (core/memory/models.py), so both always agree to the rupee."""
    notes = notes if notes is not None else []
    df = df.copy()
    when = pd.to_datetime(df.order_ts if "order_ts" in df else pd.Series(pd.Timestamp("2000-01-01"), index=df.index))
    # Cost assumptions may be dated ([(valid_from, CostAssumptions)]): each line takes the period its order falls in.
    periods = c if isinstance(c, list) else [("", c)]
    starts = [pd.Timestamp(d) if d else pd.Timestamp.min for d, _ in periods]
    pick = np.searchsorted(np.array(starts, dtype="datetime64[ns]"), when.to_numpy(dtype="datetime64[ns]"), side="right") - 1
    pick = np.clip(pick, 0, len(periods) - 1)
    A = lambda attr: pd.Series([getattr(periods[i][1], attr) for i in pick], index=df.index)  # noqa: E731
    df["net_revenue"] = df.price / (1 + A("tax_pct"))
    if mode == "POAS_EXACT":
        # The imported cost sheet is the base for every date (latest import wins, as before). Costs edited in the
        # console (cogs_source "console") are absolute costs from their valid_from onwards: past orders keep theirs.
        sc = sku_cogs.assign(sku=sku_cogs.sku.astype(str).str.strip().str.upper(),
                             vf_=pd.to_datetime(sku_cogs["valid_from"], errors="coerce") if "valid_from" in sku_cogs else pd.NaT)
        is_edit = sc.get("cogs_source", pd.Series("", index=sc.index)).astype(str).eq("console")
        base = sc[~is_edit].sort_values("vf_", kind="stable").drop_duplicates("sku", keep="last").set_index("sku").unit_cogs.astype(float)
        key = df.sku.astype(str).str.strip().str.upper()
        df["unit_cogs"] = key.map(base)
        if cost_index is not None:  # costs priced "as of" one day: move the indexed part to each order's week
            df["cogs_today"] = df.unit_cogs
            f, _ = cost_index.factor(df)
            df["unit_cogs"] = df.unit_cogs * f
            notes.append(f"SKU costs re-costed to each order's week with the cost index (as of {cost_index.as_of:%Y-%m-%d}).")
        edits = sc[is_edit].sort_values("vf_", kind="stable")
        for r in edits.itertuples():
            df.loc[(key == r.sku) & (when >= r.vf_), "unit_cogs"] = float(r.unit_cogs)
        if len(edits):
            notes.append(f"{len(edits)} cost edit(s) from the console apply from their own dates.")
        missing = df.unit_cogs.isna()
        if missing.any() and mt is not None:  # fall back per line, and say so
            df.loc[missing, "unit_cogs"] = df[missing].apply(lambda r: r.net_revenue * (1 - mt.margin(r.product_group, r.product_type)), axis=1)
            notes.append(f"{missing.mean():.0%} of lines had no SKU cost and used category margins.")
        df["product_gp"] = df.net_revenue - df.unit_cogs * df.quantity
    elif mode == "POAS_ESTIMATED":
        df["margin"] = [mt.margin(m, t) for m, t in zip(df.product_group, df.product_type)]
        df["product_gp"] = df.net_revenue * df.margin
    else:
        df["product_gp"] = float("nan")
    n_lines = df.groupby("order_id").line_id.transform("count")
    is_cod = df.payment_mode.astype(str).str.lower().eq("cod")
    # Losses after the sale (core/engine/post_purchase.py): a loss that is switched off was loaded as 0, so it adds 0.
    df["order_costs"] = (
        A("per_order_fixed") / n_lines
        + (~is_cod) * df.price * A("gateway_pct")
        + is_cod * A("rto_rate_of_cod") * A("rto_cost") / n_lines
    )
    cb_rate, kept_rate = A("chargeback_rate"), A("refund_no_return_rate")
    if cb_rate.any():   # chargebacks on prepaid orders: the fee, and the whole sale when the goods are lost
        lost = df.net_revenue.where(A("chargeback_goods_lost").astype(bool), df.product_gp.fillna(0))
        df["order_costs"] = df.order_costs + (~is_cod) * cb_rate * (A("chargeback_fee") / n_lines + lost)
    if kept_rate.any():  # refunds where the customer keeps the item: the whole sale
        df["order_costs"] = df.order_costs + kept_rate * df.net_revenue
    df["gift_cost"] = gift_cost_per_line(df, calendar)
    if df.gift_cost.any():
        df["order_costs"] = df.order_costs + df.gift_cost
        notes.append(f"Free gifts on sale days cost {df.gift_cost.sum():,.0f} across {df.loc[df.gift_cost > 0, 'order_id'].nunique()} orders.")
    restock = A("restock_loss_pct")
    lost = df.product_gp + A("reverse_shipping")
    if restock.any():    # the share of a returned item's product cost that cannot be sold again
        lost = lost + restock * (df.net_revenue - df.product_gp)
    df["returns_loss"] = (df.returned & A("returns_on").astype(bool)) * lost
    df["gross_profit"] = df.product_gp - df.order_costs - df.returns_loss
    df["net_sales"] = df.price - df.returned * df.price
    return df
