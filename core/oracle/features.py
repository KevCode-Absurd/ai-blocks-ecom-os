"""Everything else we know, as as-of features for the Oracle's learner (PRD 19, section 6, learned layer).

The structural model (core.oracle.model) uses spend, revenue, the sale calendar and ad age. This module turns the
rest of the brand's data into numbers the learner can use, each read only up to the origin day t:

  recent      how each entity's last 3 / 7 / 14 / 28 / 56 / 112 days beat or missed the structural forecast
  funnel      click rate, landing-page rate, add-to-cart, checkout, conversion, order value, CPM, frequency,
              video hook rate; recent vs its own month
  parent      the same surprises for the campaign and the funnel pool
  store       the store's own sales and orders (all channels), recent vs month vs year, Meta's share of them
  season      month of the year, sale days and discount in the window, days to the next sale, and what the
              same weeks did last year (account and store)
  budget      the planned spend vs the last week, days since the last budget change and its size
  structure   live ads and ad sets in the campaign, its share of the campaign, pool
  placement   the campaign's last-28-day spend mix (reels, stories, feed, in-stream, other) and how reels did
  audience    the campaign's age and gender mix and how women vs men did (last full month only)
  creative    format mix, video length, copy length, offer, question, price, emoji, Gemini hook tags
  cost        the gold price trend (jewellery prices follow it)

Windows that end before t only. The forecast window's own facts (sale days, discount, planned spend) are plans,
known in advance, so they are allowed.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from core.oracle.model import State
from core.oracle.panel import POOLS, Grid, Panel

FUNNEL_COLS = {"impressions": "impressions", "clicks": "link_clicks", "lpv": "landing_page_views", "atc": "add_to_cart",
               "ic": "initiate_checkout", "v3s": "video_3s_plays", "freq_x_impr": "frequency * impressions"}
PLACEMENT_GROUPS = {"reels": ("reels",), "stories": ("stories", "status"), "feed": ("feed",),
                    "instream": ("instream", "video_feeds", "rewarded"), "other": ()}
_OFFER = re.compile(r"(?:%|\boff\b|\bsale\b|discount|flat|\bcode\b|free)", re.I)
_PRICE = re.compile(r"(?:₹|\brs\.?\s?\d|inr|\d{3,}\s?/-)", re.I)
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
GROUPS = ("recent", "funnel", "parent", "store", "season", "budget", "structure", "placement", "audience", "creative",
          "cost", "horizon")


@dataclass
class Extras:
    funnel: dict[str, dict[str, np.ndarray]] = field(default_factory=dict)   # level -> metric -> (n, D)
    store_rev: np.ndarray = field(default_factory=lambda: np.zeros(0))       # (D,) all-channel store sales
    store_orders: np.ndarray = field(default_factory=lambda: np.zeros(0))
    discount: np.ndarray = field(default_factory=lambda: np.zeros(0))        # (D,) planned discount % that day
    gold: np.ndarray = field(default_factory=lambda: np.zeros(0))            # (D,) gold price known that day
    place_spend: dict[str, np.ndarray] = field(default_factory=dict)          # group -> (n_campaigns, D)
    place_rev: dict[str, np.ndarray] = field(default_factory=dict)
    demo: pd.DataFrame = field(default_factory=pd.DataFrame)                  # campaign_id, month, age, gender, spend, revenue
    creative: pd.DataFrame = field(default_factory=pd.DataFrame)              # ad_id -> creative numbers
    cs: dict[tuple[str, str], np.ndarray] = field(default_factory=dict)       # cumulative sums cache


def _q(con: Any, sql: str, params: list[Any] | None = None) -> pd.DataFrame:
    try:
        return con.execute(sql, params or []).df()
    except Exception:  # a table this brand does not have
        return pd.DataFrame()


def _place_group(pos: str) -> str:
    s = (pos or "").lower()
    for g, keys in PLACEMENT_GROUPS.items():
        if any(k in s for k in keys):
            return g
    return "other"


def load_extras(con: Any, p: Panel, root: Path | None = None) -> Extras:
    ex = Extras()
    if p.is_empty():
        return ex
    days = p.days
    sel = ", ".join(f"sum(coalesce({v}, 0)) as {k}" for k, v in FUNNEL_COLS.items())
    df = _q(con, f"select level, entity_id, date, {sel} from main.meta_daily_insights "
                 "where level in ('campaign', 'adset', 'ad') group by 1, 2, 3")
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"])
        for level, g in p.grids.items():
            d = df[df["level"] == level]
            r = d["entity_id"].astype(str).map(g.index).to_numpy()
            c = days.get_indexer(d["date"])
            ok = ~pd.isna(r) & (c >= 0)
            ex.funnel[level] = {}
            for k in FUNNEL_COLS:
                m = np.zeros((len(g.ids), len(days)))
                np.add.at(m, (r[ok].astype(int), c[ok]), pd.to_numeric(d[k], errors="coerce").fillna(0).to_numpy()[ok])
                ex.funnel[level][k] = m
    st = _q(con, "select order_date as d, sum(net_revenue) as rev, count(distinct order_id) as n from main.orders_enriched "
                 "where coalesce(returned, false) = false group by 1")
    if not st.empty:
        s = st.assign(d=pd.to_datetime(st["d"])).set_index("d")
        ex.store_rev = np.array(s["rev"].reindex(days, fill_value=0.0), dtype=float)
        ex.store_orders = np.array(s["n"].reindex(days, fill_value=0.0), dtype=float)
    else:
        ex.store_rev = np.zeros(len(days))
        ex.store_orders = np.zeros(len(days))
    disc = np.zeros(len(days))
    if not p.events.empty and "discount_pct" in p.events:
        for r in p.events.itertuples(index=False):
            try:
                a, b = pd.Timestamp(r.start_date), pd.Timestamp(r.end_date or r.start_date)
                pct = float(r.discount_pct or 0)
            except (TypeError, ValueError):
                continue
            m = np.asarray((days >= a) & (days <= b), dtype=bool)
            disc[m] = np.maximum(disc[m], pct if pct == pct else 0.0)
    ex.discount = disc
    gold = np.full(len(days), np.nan)
    gp = (root / "inputs" / "cost_index_weekly.csv") if root else None
    if gp and gp.is_file():
        try:
            gw = pd.read_csv(gp)
            gw["week"] = pd.to_datetime(gw["week"])
            s = gw.set_index("week")["gold_inr_10g"].astype(float)
            # known from the week's date on (weekly price published that day)
            gold = s.reindex(s.index.union(days)).ffill().reindex(days).to_numpy(dtype=float)
        except (OSError, ValueError, KeyError):
            pass
    ex.gold = gold
    pl = _q(con, "select cast(campaign_id as varchar) as cid, try_cast(date_start as date) as d, platform_position as pos, "
                 "try_cast(spend as double) as spend, try_cast(purchase_value as double) as rev "
                 "from raw.meta_campaign_daily_by_placement")
    cg = p.grids["campaign"]
    for grp in PLACEMENT_GROUPS:
        ex.place_spend[grp] = np.zeros((len(cg.ids), len(days)))
        ex.place_rev[grp] = np.zeros((len(cg.ids), len(days)))
    if not pl.empty:
        pl["g"] = pl["pos"].map(_place_group)
        pl["d"] = pd.to_datetime(pl["d"])
        r = pl["cid"].map(cg.index).to_numpy()
        c = days.get_indexer(pl["d"])
        for grp in PLACEMENT_GROUPS:
            ok = (~pd.isna(r)) & (c >= 0) & (pl["g"] == grp).to_numpy()
            np.add.at(ex.place_spend[grp], (r[ok].astype(int), c[ok]), pl["spend"].fillna(0).to_numpy()[ok])
            np.add.at(ex.place_rev[grp], (r[ok].astype(int), c[ok]), pl["rev"].fillna(0).to_numpy()[ok])
    ex.demo = _q(con, "select cast(campaign_id as varchar) as cid, month, age, gender, try_cast(spend as double) as spend, "
                      "try_cast(purchase_value as double) as rev from raw.meta_campaign_monthly_by_age_gender")
    ex.creative = creative_numbers(p.ad_facts)
    return ex


def creative_numbers(facts: pd.DataFrame) -> pd.DataFrame:
    """Outcome-free numbers about each ad's creative (format, length, copy, Gemini tags where we have them)."""
    if facts is None or facts.empty:
        return pd.DataFrame()
    f = facts.copy()
    out = pd.DataFrame({"ad_id": f["ad_id"].astype(str)})
    fmt = f["format"].astype(str).str.lower()
    for k in ("video", "single_image", "carousel", "dynamic", "catalog"):
        out["fmt_" + k] = fmt.str.contains(k).astype(float)
    def first_len(v: Any) -> float:
        try:
            nums = [float(x) for x in re.findall(r"[\d.]+", str(v))]
            return nums[0] if nums else float("nan")
        except ValueError:
            return float("nan")
    out["video_len"] = f["video_lengths_s"].map(first_len)
    text = (f["primary_text"].fillna("").astype(str) + " " + f["headline"].fillna("").astype(str))
    out["copy_len"] = text.str.len().map(lambda n: math.log1p(n))
    out["copy_offer"] = text.str.contains(_OFFER).astype(float)
    out["copy_price"] = text.str.contains(_PRICE).astype(float)
    out["copy_question"] = text.str.contains(r"\?").astype(float)
    out["copy_emoji"] = text.map(lambda s: min(len(_EMOJI.findall(s)), 5) / 5.0)
    tagged = f.get("el_hook_type")
    out["tagged"] = (tagged.notna().astype(float) if tagged is not None else 0.0)
    for col, vals in (("el_hook_type", ("model_wearing", "testimonial_review", "text_question", "product_closeup",
                                        "hand_try_on", "pov_creator", "founder_or_maker")),
                      ("el_talent", ("model", "creator", "none", "hands")),
                      ("el_offer_type", ("none", "percent_off", "flat_off", "free_gift"))):
        if col in f:
            v = f[col].astype(str).str.lower()
            for x in vals:
                out[f"{col[3:]}_{x}"] = np.where(f[col].notna(), v.str.contains(x).astype(float), np.nan)
    for col in ("el_thumb_stop_score", "el_product_clarity_score", "el_brand_fit_score"):
        if col in f:
            out[col[3:]] = pd.to_numeric(f[col], errors="coerce")
    return out.drop_duplicates("ad_id").set_index("ad_id")


# ----------------------------------------------------------------- the builder

def _cs(ex: Extras, key: tuple[str, str], m: np.ndarray) -> np.ndarray:
    c = ex.cs.get(key)
    if c is None:
        c = np.concatenate([np.zeros((m.shape[0], 1)), np.cumsum(m, axis=1)], axis=1) if m.ndim == 2 else \
            np.concatenate([[0.0], np.cumsum(m)])
        ex.cs[key] = c
    return c


def _win(c: np.ndarray, t: int, k: int) -> np.ndarray:
    """Sum over days t-k+1 .. t from a cumulative-sum array."""
    lo = max(0, t + 1 - k)
    return c[..., t + 1] - c[..., lo]


def _lr(num: np.ndarray, den: np.ndarray, a: float) -> np.ndarray:
    return np.log((num + a) / (den + a))


def build(p: Panel, ex: Extras, t: int, level: str, h: int, st: State, sts: dict[str, State], roas_struct: np.ndarray,
          window_daily_spend: np.ndarray, start_offset: int = 1, event_share: float | None = None,
          discount: float | None = None) -> tuple[np.ndarray, list[str], list[str]]:
    """Feature matrix (n entities of the level, f features), names, and each feature's group."""
    g: Grid = p.grids[level]
    n = len(g.ids)
    cols: list[np.ndarray] = []
    names: list[str] = []
    groups: list[str] = []
    a = max(p.aov, 1.0) * 0.5

    def add(name: str, grp: str, v: Any) -> None:
        arr = np.broadcast_to(np.asarray(v, dtype=float), (n,)).astype(float)
        cols.append(arr)
        names.append(name)
        groups.append(grp)

    cs_s = _cs(ex, (level, "spend"), g.spend)
    cs_r = _cs(ex, (level, "revenue"), g.revenue)
    cs_k = _cs(ex, (level, "purchases"), g.purchases)
    # recent: surprise vs the structural forecast over several windows
    for k in (3, 7, 14, 28, 56, 112):
        s, r = _win(cs_s, t, k), _win(cs_r, t, k)
        add(f"surprise_{k}d", "recent", np.where(s > 0, _lr(r, s * roas_struct, a), 0.0))
    s3, s7, s28 = _win(cs_s, t, 3), _win(cs_s, t, 7), _win(cs_s, t, 28)
    add("spend_trend_7_28", "recent", _lr(s7 * 4, s28, 1.0))
    add("spend_trend_3_7", "recent", _lr(s3 * 7 / 3, s7, 1.0))
    add("orders_28d_log", "recent", np.log1p(_win(cs_k, t, 28)))
    add("spend_28d_log", "recent", np.log1p(s28))
    add("age_log", "recent", np.log1p(st.age))
    add("struct_roas_log", "recent", np.log(np.maximum(roas_struct, 1e-3)))
    # funnel signals: rates in the last 7 days vs the last 28 days, and their level
    fn = ex.funnel.get(level) or {}
    if fn:
        cw = {k: _cs(ex, (level, k), m) for k, m in fn.items()}
        imp7, imp28 = _win(cw["impressions"], t, 7), _win(cw["impressions"], t, 28)
        clk7, clk28 = _win(cw["clicks"], t, 7), _win(cw["clicks"], t, 28)
        k7, k28 = _win(cs_k, t, 7), _win(cs_k, t, 28)
        r7, r28 = _win(cs_r, t, 7), _win(cs_r, t, 28)
        def rate(num: np.ndarray, den: np.ndarray, prior: float) -> np.ndarray:
            return (num + prior) / (den + 1.0)
        add("ctr_28", "funnel", np.log(rate(clk28, imp28, 0.01)))
        add("ctr_trend", "funnel", np.log(rate(clk7, imp7, 0.01)) - np.log(rate(clk28, imp28, 0.01)))
        for nm in ("lpv", "atc", "ic"):
            n7, n28 = _win(cw[nm], t, 7), _win(cw[nm], t, 28)
            add(f"{nm}_rate_28", "funnel", np.log(rate(n28, clk28, 0.05)))
            add(f"{nm}_trend", "funnel", np.log(rate(n7, clk7, 0.05)) - np.log(rate(n28, clk28, 0.05)))
        atc7, atc28 = _win(cw["atc"], t, 7), _win(cw["atc"], t, 28)
        add("cvr_from_atc_28", "funnel", np.log(rate(k28, atc28, 0.1)))
        add("atc_per_spend_trend", "funnel", _lr(atc7 / np.maximum(s7, 1), atc28 / np.maximum(s28, 1), 1e-4))
        add("cpm_trend", "funnel", _lr(s7 / np.maximum(imp7, 1), s28 / np.maximum(imp28, 1), 1e-4))
        add("cpm_28_log", "funnel", np.log1p(s28 / np.maximum(imp28, 1) * 1000))
        add("aov_trend", "funnel", _lr(r7 / np.maximum(k7, 1), r28 / np.maximum(k28, 1), a))
        add("freq_7", "funnel", _win(cw["freq_x_impr"], t, 7) / np.maximum(imp7, 1))
        add("hook_rate_28", "funnel", _win(cw["v3s"], t, 28) / np.maximum(imp28, 1))
    # parent: the campaign's and the pool's own surprise (for ad sets and ads)
    cg, cst = p.grids["campaign"], sts["campaign"]
    cs_cs, cs_cr = _cs(ex, ("campaign", "spend"), cg.spend), _cs(ex, ("campaign", "revenue"), cg.revenue)
    cidx = np.array([cg.index.get(c, -1) for c in g.campaign])
    for k in (7, 28):
        cs_, cr_ = _win(cs_cs, t, k), _win(cs_cr, t, k)
        camp_sur = np.where(cs_ > 0, _lr(cr_, cs_ * cst.roas, a), 0.0)
        add(f"campaign_surprise_{k}d", "parent", np.where(cidx >= 0, camp_sur[np.maximum(cidx, 0)], 0.0))
        pool_s = {q: float(cs_[np.array([x == q for x in cg.pool])].sum()) for q in POOLS}
        pool_r = {q: float(cr_[np.array([x == q for x in cg.pool])].sum()) for q in POOLS}
        pool_e = {q: float((cs_ * cst.roas)[np.array([x == q for x in cg.pool])].sum()) for q in POOLS}
        add(f"pool_surprise_{k}d", "parent",
            np.array([math.log((pool_r[q] + a) / (pool_e[q] + a)) if pool_s[q] > 0 else 0.0 for q in g.pool]))
    acc_s, acc_r = cg.spend.sum(axis=0), cg.revenue.sum(axis=0)
    ca_s, ca_r = _cs(ex, ("account", "spend"), acc_s), _cs(ex, ("account", "revenue"), acc_r)
    add("account_roas_trend", "parent", _lr(_win(ca_r, t, 7) / max(_win(ca_s, t, 7), 1), _win(ca_r, t, 28) / max(_win(ca_s, t, 28), 1), 0.05))
    # store demand (all channels)
    if len(ex.store_rev):
        csr, cso = _cs(ex, ("store", "rev"), ex.store_rev), _cs(ex, ("store", "orders"), ex.store_orders)
        sr7, sr28, sr365 = _win(csr, t, 7), _win(csr, t, 28), _win(csr, t, 365)
        add("store_rev_trend_7_28", "store", _lr(sr7 * 4, sr28, 1.0))
        add("store_rev_28_vs_year", "store", _lr(sr28 * 365 / 28, sr365, 1.0))
        add("store_orders_trend", "store", _lr(_win(cso, t, 7) * 4, _win(cso, t, 28), 0.5))
        add("meta_share_of_store", "store", float(_win(ca_r, t, 28)) / max(float(sr28), 1.0))
    # season: window month, sale days and discount in the window, days to the next sale, last year's same weeks
    mid = p.days[min(t, p.n_days - 1)] + pd.Timedelta(days=start_offset - 1 + h / 2)
    add("month_sin", "season", math.sin(2 * math.pi * mid.day_of_year / 365.25))
    add("month_cos", "season", math.cos(2 * math.pi * mid.day_of_year / 365.25))
    if event_share is None:
        win = p.event_day[t + 1 : t + 1 + h]
        event_share = float(win.mean()) if len(win) else 0.0
    if discount is None:
        dwin = ex.discount[t + 1 : t + 1 + h]
        discount = float(dwin.max()) if len(dwin) else 0.0
    add("sale_share_window", "season", event_share)
    add("discount_window", "season", discount)
    ev = p.event_day[: t + 1]
    add("sale_share_last_28", "season", float(ev[-28:].mean()) if len(ev) else 0.0)
    nxt = np.flatnonzero(p.event_day[t + 1 : t + 61])
    add("days_to_next_sale", "season", float(nxt[0] + 1) if len(nxt) else 61.0)
    ly = t - 364
    if ly - 28 >= 0:
        a1 = float(_win(ca_r, ly + h, h)) / max(float(_win(ca_s, ly + h, h)), 1.0)
        a0 = float(_win(ca_r, ly, 28)) / max(float(_win(ca_s, ly, 28)), 1.0)
        add("last_year_roas_change", "season", math.log((a1 + 0.05) / (a0 + 0.05)))
        if len(ex.store_rev):
            s1 = float(_win(csr, ly + h, h)) / h
            s0 = float(_win(csr, ly, 28)) / 28
            add("last_year_store_change", "season", math.log((s1 + 1) / (s0 + 1)))
        else:
            add("last_year_store_change", "season", 0.0)
    else:
        add("last_year_roas_change", "season", np.nan)
        add("last_year_store_change", "season", np.nan)
    # budget: the plan vs the last week, and recent budget moves (campaign level)
    recent_daily = s7 / 7.0
    add("planned_spend_ratio", "budget", np.log((window_daily_spend + 1) / (recent_daily + 1)))
    be = p.budget_events
    last_change = np.full(len(cg.ids), 120.0)
    last_step = np.zeros(len(cg.ids))
    if be is not None and not be.empty:
        bd = be.assign(t=[p.day_index(x) if pd.Timestamp(x) >= p.days[0] else -1 for x in be["date"]])
        bd = bd[(bd["t"] >= 0) & (bd["t"] <= t)].sort_values("t")
        for r in bd.itertuples(index=False):
            j = cg.index.get(str(r.campaign_id))
            if j is not None:
                last_change[j] = min(120.0, float(t - int(r.t)))
                last_step[j] = math.log(max(float(r.new_budget or 1), 1) / max(float(r.old_budget or 1), 1))
    add("days_since_budget_change", "budget", np.where(cidx >= 0, last_change[np.maximum(cidx, 0)], 120.0))
    add("last_budget_step", "budget", np.where(cidx >= 0, last_step[np.maximum(cidx, 0)], 0.0))
    # structure
    ag = p.grids["ad"]
    ad_live = _win(_cs(ex, ("ad", "spend"), ag.spend), t, 7) > 0
    n_live_ads = pd.Series(ad_live.astype(float)).groupby(pd.Series(ag.campaign)).sum().to_dict()
    add("live_ads_in_campaign", "structure", np.log1p([n_live_ads.get(c, 0.0) for c in g.campaign]))
    csum7 = _win(cs_cs, t, 7)
    add("share_of_campaign_7d", "structure",
        np.where(cidx >= 0, s7 / np.maximum(csum7[np.maximum(cidx, 0)], 1.0), 1.0) if level != "campaign" else 1.0)
    for q in POOLS[1:]:
        add(f"pool_{q}", "structure", np.array([x == q for x in g.pool], dtype=float))
    # placement mix (campaign, last 28 days), copied down to its ad sets and ads
    if ex.place_spend:
        tot = sum(_win(_cs(ex, ("pl", k), v), t, 28) for k, v in ex.place_spend.items())
        for grp, m in ex.place_spend.items():
            share = _win(_cs(ex, ("pl", grp), m), t, 28) / np.maximum(tot, 1.0)
            add(f"placement_{grp}_share", "placement", np.where(cidx >= 0, share[np.maximum(cidx, 0)], np.nan))
        rs = _win(_cs(ex, ("plr", "reels"), ex.place_rev["reels"]), t, 28)
        ss = _win(_cs(ex, ("pl", "reels"), ex.place_spend["reels"]), t, 28)
        allr = sum(_win(_cs(ex, ("plr", k), v), t, 28) for k, v in ex.place_rev.items())
        reels_vs = np.log(((rs + a) / (ss + 1)) / ((allr + a) / (tot + 1)))
        add("reels_roas_vs_campaign", "placement", np.where(cidx >= 0, reels_vs[np.maximum(cidx, 0)], np.nan))
    # audience mix (campaign, last full month before t)
    _audience(add, ex, p, t, g, cg)
    # creative (own ad, or the spend-weighted mix of the live ads under the entity)
    _creative(add, ex, p, t, level, g)
    # cost: gold price trend
    if len(ex.gold) and not np.isnan(ex.gold[t]):
        g4 = ex.gold[max(0, t - 28)]
        g26 = ex.gold[max(0, t - 182)]
        add("gold_4w_change", "cost", math.log(ex.gold[t] / g4) if g4 == g4 and g4 > 0 else np.nan)
        add("gold_26w_change", "cost", math.log(ex.gold[t] / g26) if g26 == g26 and g26 > 0 else np.nan)
    else:
        add("gold_4w_change", "cost", np.nan)
        add("gold_26w_change", "cost", np.nan)
    add("horizon_log", "horizon", math.log(h))
    add("start_offset", "horizon", float(start_offset))
    return np.column_stack(cols), names, groups


def _audience(add: Any, ex: Extras, p: Panel, t: int, g: Grid, cg: Grid) -> None:
    keys = ("age_18_24_share", "age_45_plus_share", "female_share", "female_vs_male_roas")
    d = ex.demo
    if d is None or d.empty:
        for k in keys:
            add(k, "audience", np.nan)
        return
    cur = p.days[t]
    prev_month = (cur.to_period("M") - 1).strftime("%Y-%m")
    m = d[d["month"].astype(str) <= prev_month]
    m = m[m["month"].astype(str) >= (cur.to_period("M") - 2).strftime("%Y-%m")]
    by: dict[str, tuple[float, float, float, float]] = {}
    if not m.empty:
        for cid, x in m.groupby("cid"):
            tot = float(x["spend"].fillna(0).sum()) or 1.0
            young = float(x.loc[x["age"].astype(str).str.startswith("18"), "spend"].sum()) / tot
            old = float(x.loc[x["age"].astype(str).str[:2].isin(["45", "55", "65"]), "spend"].sum()) / tot
            fem = x[x["gender"] == "female"]
            mal = x[x["gender"] == "male"]
            fs = float(fem["spend"].sum()) / tot
            fr = (float(fem["rev"].sum()) + 1) / (float(fem["spend"].sum()) + 1)
            mr = (float(mal["rev"].sum()) + 1) / (float(mal["spend"].sum()) + 1)
            by[str(cid)] = (young, old, fs, math.log(fr / mr))
    for j, k in enumerate(keys):
        add(k, "audience", np.array([by[c][j] if c in by else np.nan for c in g.campaign]))


def _creative(add: Any, ex: Extras, p: Panel, t: int, level: str, g: Grid) -> None:
    cr = ex.creative
    if cr is None or cr.empty:
        add("creative_missing", "creative", 1.0)
        return
    ag = p.grids["ad"]
    cols = list(cr.columns)
    mat = cr.reindex(ag.ids)[cols].to_numpy(dtype=float)        # (n_ads, f), NaN when unknown
    w28 = _win(_cs(ex, ("ad", "spend"), ag.spend), t, 28)
    if level == "ad":
        vals = mat
    else:
        key = ag.campaign if level == "campaign" else ag.parent
        idx = np.array([g.index.get(k, -1) for k in key])
        vals = np.full((len(g.ids), len(cols)), np.nan)
        for j in range(len(cols)):
            v = mat[:, j]
            ok = (idx >= 0) & ~np.isnan(v) & (w28 > 0)
            num = np.bincount(idx[ok], weights=v[ok] * w28[ok], minlength=len(g.ids))
            den = np.bincount(idx[ok], weights=w28[ok], minlength=len(g.ids))
            vals[:, j] = np.where(den > 0, num / np.maximum(den, 1e-9), np.nan)
    for j, c in enumerate(cols):
        add("creative_" + c, "creative", vals[:, j])
