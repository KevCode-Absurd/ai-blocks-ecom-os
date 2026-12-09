"""The Oracle's data panel: one daily grid per level, built from the brand's warehouse (PRD 19, section 4).

Channel-agnostic on purpose. Meta fills it today from `main.meta_daily_insights`; a Google adapter fills the
same shape later (`load_panel(..., channel="google")` returns an empty panel until Google rows exist).

As-of rule: the panel holds every day, but every model reads it through an origin index `t` and never touches a
column after `t` (see `core.oracle.model`). Entity facts that come from today's settings snapshot (funnel pool,
format, creative tags) describe the creative or the audience, not results, so they are safe to use at any origin.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

LEVELS = ("campaign", "adset", "ad")
POOLS = ("prospecting", "retargeting", "past_buyers")
POOL_LABEL = {"prospecting": "Prospecting", "retargeting": "Retargeting", "past_buyers": "Past buyers"}

_STAGE_POOL = {"TOF": "prospecting", "MOF": "retargeting", "BOF": "retargeting", "MOF+BOF": "retargeting",
               "retention": "past_buyers"}
_RT_NAME = re.compile(r"\b(rt|retarget\w*|remarket\w*|bof|mof|warm|visitors?|atc|cart|engagers?)\b", re.I)
_PB_NAME = re.compile(r"\b(past buyers?|existing customers?|repeat|retention|purchasers?)\b", re.I)


@dataclass
class Grid:
    """One level: entity x day matrices, plus per-entity facts. Row i of every array is entity ids[i]."""
    level: str
    ids: list[str]
    spend: np.ndarray          # (n, D)
    revenue: np.ndarray        # (n, D)
    purchases: np.ndarray      # (n, D)
    first_day: np.ndarray      # (n,) day index of the first day with spend, -1 if never
    parent: list[str]          # campaign id for adsets, adset id for ads, "" for campaigns
    campaign: list[str]
    pool: list[str]
    names: list[str]
    index: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.index = {e: i for i, e in enumerate(self.ids)}


@dataclass
class Panel:
    channel: str
    days: pd.DatetimeIndex
    grids: dict[str, Grid]
    event_day: np.ndarray            # (D,) bool: a sale or festival day (from the calendar and the promo flag)
    margin: np.ndarray               # (D,) trailing-90-day gross margin known on that day (gross profit / net revenue)
    budget_events: pd.DataFrame      # date, campaign_id, old_budget, new_budget
    ad_facts: pd.DataFrame           # one row per ad: format, copy, tags, audience
    events: pd.DataFrame             # the sales calendar
    attribution: str = "1d_view_7d_click"
    aov_cv: float = 0.8              # spread of order values (sd / mean), sets the noise floor
    aov: float = 0.0                 # typical value of one Meta purchase
    version: tuple | None = field(default=None, compare=False, repr=False)   # set by load_cached

    @property
    def n_days(self) -> int:
        return len(self.days)

    def day_index(self, d: date | str | pd.Timestamp) -> int:
        ts = pd.Timestamp(d)
        i = int(self.days.searchsorted(ts, side="right")) - 1
        return max(0, min(i, self.n_days - 1))

    def is_empty(self) -> bool:
        g = self.grids.get("campaign")
        return g is None or not g.ids or self.n_days == 0

    def event_share(self, start: date, end: date) -> float:
        """Share of days in [start, end] that are sale or festival days: known days from the panel, future days
        from the published sales calendar."""
        rng = pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="D")
        if not len(rng):
            return 0.0
        hit = np.zeros(len(rng), dtype=bool)
        if self.n_days:
            idx = self.days.get_indexer(rng)
            known = idx >= 0
            hit[known] = self.event_day[idx[known]]
        if not self.events.empty:
            for r in self.events.itertuples(index=False):
                try:
                    a, b = pd.Timestamp(r.start_date), pd.Timestamp(r.end_date or r.start_date)
                except (TypeError, ValueError):
                    continue
                hit |= np.asarray((rng >= a) & (rng <= b), dtype=bool)
        return float(hit.mean())

    def breakeven(self, t: int) -> float:
        m = float(self.margin[t]) if self.n_days else 0.0
        return 1.0 / m if m > 0.01 else 0.0


def _pool_from(stage: Any, audience: Any, name: str) -> str:
    s = str(stage or "").strip()
    if s in _STAGE_POOL:
        return _STAGE_POOL[s]
    a = str(audience or "")
    if "retarget" in a:
        return "retargeting"
    if "past_buyer" in a:
        return "past_buyers"
    if _PB_NAME.search(name or ""):
        return "past_buyers"
    if _RT_NAME.search(name or ""):
        return "retargeting"
    return "prospecting"


def _q(con: Any, sql: str) -> pd.DataFrame:
    try:
        return con.execute(sql).df()
    except Exception:  # a table this brand does not have yet
        return pd.DataFrame()


def _matrix(df: pd.DataFrame, ids: list[str], days: pd.DatetimeIndex, col: str) -> np.ndarray:
    out = np.zeros((len(ids), len(days)))
    if df.empty:
        return out
    pos = {e: i for i, e in enumerate(ids)}
    r = df["entity_id"].map(pos).to_numpy()
    c = days.get_indexer(pd.to_datetime(df["date"]))
    ok = (c >= 0) & ~pd.isna(r)
    np.add.at(out, (r[ok].astype(int), c[ok]), df[col].to_numpy(dtype=float)[ok])
    return out


def _margin_series(orders: pd.DataFrame, days: pd.DatetimeIndex, fallback: float) -> np.ndarray:
    """Gross margin known on each day: trailing 90 days of orders before that day (no look-ahead)."""
    if orders.empty or not len(days):
        return np.full(len(days), fallback)
    o = orders.copy()
    o["d"] = pd.to_datetime(o["d"])
    full = pd.date_range(min(o["d"].min(), days[0] - pd.Timedelta(days=90)), days[-1], freq="D")
    rev = o.set_index("d")["rev"].reindex(full, fill_value=0.0).rolling(90, min_periods=1).sum()
    gp = o.set_index("d")["gp"].reindex(full, fill_value=0.0).rolling(90, min_periods=1).sum()
    m = (gp / rev.where(rev > 0)).shift(1)      # known the morning of the day, so up to yesterday
    s = m.reindex(days).ffill().fillna(fallback).clip(0.02, 0.9)
    return s.to_numpy(dtype=float)


def load_panel(con: Any, channel: str = "meta") -> Panel:
    """Build the panel from an open warehouse connection (read-only is fine)."""
    if channel != "meta":
        return _empty(channel)   # Google: the adapter lands with PRD 19 phase O7; until then the screen says "no data yet"
    daily = _q(con, """
        select level, entity_id, any_value(entity_name) as name, any_value(campaign_id) as campaign_id,
               any_value(adset_id) as adset_id, date, sum(spend) as spend, sum(purchase_value) as revenue,
               sum(purchases) as purchases, bool_or(coalesce(is_promo_day, false)) as promo
        from main.meta_daily_insights
        where level in ('campaign', 'adset', 'ad', 'account')
        group by level, entity_id, date""")
    if daily.empty:
        return _empty(channel)
    daily["date"] = pd.to_datetime(daily["date"])
    for c in ("spend", "revenue", "purchases"):
        daily[c] = pd.to_numeric(daily[c], errors="coerce").fillna(0.0)
    days = pd.date_range(daily["date"].min(), daily["date"].max(), freq="D")

    aud = _q(con, "select adset_id, campaign_id, campaign_name, adset_name, funnel_stage, audience_type, age_range, "
                  "gender_target, placements from main.adset_audiences")
    adset_pool: dict[str, str] = {}
    for r in aud.itertuples(index=False):
        adset_pool[str(r.adset_id)] = _pool_from(r.funnel_stage, r.audience_type, f"{r.campaign_name} {r.adset_name}")

    names = daily.groupby("entity_id")["name"].first().to_dict()
    grids: dict[str, Grid] = {}
    # Ad sets first, so ads and campaigns can take their pool from them.
    for level in ("adset", "ad", "campaign"):
        d = daily[daily["level"] == level]
        spend_tot = d.groupby("entity_id")["spend"].sum()
        ids = [str(e) for e in spend_tot[spend_tot > 0].index]
        meta = d.groupby("entity_id")[["campaign_id", "adset_id"]].first()
        sp = _matrix(d, ids, days, "spend")
        first = np.where((sp > 0).any(axis=1), (sp > 0).argmax(axis=1), -1)
        camp = [str(meta.at[e, "campaign_id"] or "") if e in meta.index else "" for e in ids]
        if level == "campaign":
            parent = ["" for _ in ids]
            camp = list(ids)
        elif level == "adset":
            parent = camp
        else:
            parent = [str(meta.at[e, "adset_id"] or "") for e in ids]
        nm = [str(names.get(e) or e) for e in ids]
        if level == "adset":
            pool = [adset_pool.get(e) or _pool_from(None, None, n) for e, n in zip(ids, nm)]
        elif level == "ad":
            pool = [adset_pool.get(p) or _pool_from(None, None, n) for p, n in zip(parent, nm)]
        else:
            pool = _campaign_pools(ids, nm, grids.get("adset"))
        grids[level] = Grid(level=level, ids=ids, spend=sp, revenue=_matrix(d, ids, days, "revenue"),
                            purchases=_matrix(d, ids, days, "purchases"), first_day=first, parent=parent,
                            campaign=camp, pool=pool, names=nm)

    acct = daily[daily["level"] == "account"].groupby("date")["promo"].any()
    event_day = acct.reindex(days, fill_value=False).to_numpy(dtype=bool).copy()
    events = _q(con, "select event_name, start_date, end_date, event_type, is_sale, discount_pct from main.sales_calendar")
    for r in events.itertuples(index=False):
        try:
            a, b = pd.Timestamp(r.start_date), pd.Timestamp(r.end_date or r.start_date)
        except (TypeError, ValueError):
            continue
        event_day |= np.asarray((days >= a) & (days <= b), dtype=bool)

    orders = _q(con, "select order_date as d, sum(net_revenue) as rev, sum(gross_profit) as gp "
                     "from main.orders_enriched where coalesce(returned, false) = false group by 1")
    fallback = _fallback_margin(con)
    margin = _margin_series(orders, days, fallback)

    be = _q(con, "select date, cast(entity_id as varchar) as campaign_id, old_budget, new_budget "
                 "from main.budget_events where level = 'campaign'")
    facts = _q(con, """
        select c.ad_id, c.adset_id, c.campaign_id, c.ad_name, c.campaign_name, c.format, c.primary_text, c.headline,
               c.cta, c.video_lengths_s, e.* exclude (ad_id, adset_id, campaign_id, format, video_lengths_s, cta_button,
               asset_id)
        from main.meta_creatives c left join main.ad_elements e using (ad_id)""")
    if not facts.empty:
        facts["ad_id"] = facts["ad_id"].astype(str)
        aud2 = aud.rename(columns={"adset_id": "adset_id"})[["adset_id", "audience_type", "age_range", "gender_target",
                                                               "placements"]] if not aud.empty else pd.DataFrame()
        if not aud2.empty:
            aud2["adset_id"] = aud2["adset_id"].astype(str)
            facts["adset_id"] = facts["adset_id"].astype(str)
            facts = facts.merge(aud2, on="adset_id", how="left")
    # spread of one purchase's value, from ad-days with exactly one purchase (Meta's own values)
    cv = _q(con, "select stddev_samp(purchase_value) / nullif(avg(purchase_value), 0) as cv, avg(purchase_value) as aov "
                 "from main.meta_daily_insights where level = 'ad' and purchases = 1 and purchase_value > 0")
    try:
        aov_cv = float(cv["cv"].iloc[0])
        aov_cv = aov_cv if aov_cv == aov_cv and 0.05 < aov_cv < 5 else 0.8
    except (KeyError, IndexError, TypeError, ValueError):
        aov_cv = 0.8
    try:
        aov = float(cv["aov"].iloc[0])
        aov = aov if aov == aov else 0.0
    except (KeyError, IndexError, TypeError, ValueError):
        aov = 0.0
    return Panel(channel=channel, days=days, grids=grids, event_day=event_day, margin=margin,
                 budget_events=be, ad_facts=facts, events=events, aov_cv=aov_cv, aov=aov)


def _campaign_pools(ids: list[str], names: list[str], adsets: Grid | None) -> list[str]:
    """A campaign takes the pool that most of its ad set spend sits in."""
    by: dict[str, dict[str, float]] = {}
    if adsets is not None:
        tot = adsets.spend.sum(axis=1)
        for i, c in enumerate(adsets.campaign):
            by.setdefault(c, {}).setdefault(adsets.pool[i], 0.0)
            by[c][adsets.pool[i]] += float(tot[i])
    out: list[str] = []
    for e, n in zip(ids, names):
        b = by.get(e)
        out.append(max(b, key=lambda k: b[k]) if b else _pool_from(None, None, n))
    return out


def _fallback_margin(con: Any) -> float:
    """Margin when there are no orders yet: 1 / the brand's break-even ROAS if the vector store or rules know it."""
    df = _q(con, "select sum(gross_profit) / nullif(sum(net_revenue), 0) as m from main.orders_enriched")
    try:
        m = float(df["m"].iloc[0])
        if m == m and 0.02 < m < 0.9:
            return m
    except (KeyError, IndexError, TypeError, ValueError):
        pass
    return 0.2


def _empty(channel: str) -> Panel:
    days = pd.DatetimeIndex([])
    return Panel(channel=channel, days=days, grids={}, event_day=np.zeros(0, dtype=bool), margin=np.zeros(0),
                 budget_events=pd.DataFrame(), ad_facts=pd.DataFrame(), events=pd.DataFrame())


def open_warehouse(root: Path) -> Any:
    from core.memory.warehouse import connect
    return connect(Path(root) / "warehouse.duckdb", read_only=True)


def load(root: Path, channel: str = "meta") -> Panel:
    con = open_warehouse(root)
    try:
        return load_panel(con, channel)
    finally:
        con.close()


def warehouse_version(root: Path) -> tuple:
    """Changes whenever the warehouse does: its file and its write-ahead log (a sync writes the log first)."""
    out = []
    for name in ("warehouse.duckdb", "warehouse.duckdb.wal"):
        try:
            st = (Path(root) / name).stat()
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


# (brand folder, channel) -> (warehouse version, panel): one panel per brand, rebuilt when the warehouse changes.
_PANELS: dict[tuple[str, str], tuple[tuple, Panel]] = {}
_PANELS_LOCK = threading.Lock()


def load_cached(root: Path, channel: str = "meta") -> Panel:
    """load(), shared between requests while the warehouse is unchanged. Readers must not change the panel."""
    key = (str(Path(root).resolve()), channel)
    ver = warehouse_version(root)
    with _PANELS_LOCK:
        hit = _PANELS.get(key)
    if hit is not None and hit[0] == ver:
        return hit[1]
    p = load(root, channel)
    if warehouse_version(root) == ver:   # nothing was written while it was read
        p.version = (key, ver)
        with _PANELS_LOCK:
            _PANELS[key] = (ver, p)
    return p


def last_complete_day(p: Panel) -> date:
    return (p.days[-1] - timedelta(days=0)).date() if p.n_days else date.today()
