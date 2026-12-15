"""Incrementality: how many store sales Meta's ads really cause, not how many Meta takes credit for.

Every number here is an ESTIMATE and says so. History can only suggest (confidence low or medium); a test read-out
is the only thing that can measure (confidence up to high). Nothing here writes to Meta: every test is a PROPOSAL
ticket that needs the owner's yes, and the owner sets it up (or approves it later as its own change).

    1. History, two ways (numpy only):
       natural_experiments(d)  days when Meta spend dropped (outages, budget cuts, pauses) against matched normal days
                               (same weekday, close in time, same sale status, from inputs/sales_calendar.csv):
                               incremental ROAS (iROAS) = store revenue lost / spend not spent, with a 90% range from
                               a bootstrap over the dips.
       regression(d)           a small marketing-mix style fit: daily store orders (and revenue) on carried-over
                               spend (adstock), with year-month, weekday and sale-day controls. Gives the baseline
                               (organic) share: the orders that would come with Meta at zero.
    2. Test designer (proposals only): a geo holdout (matched region groups when orders carry a state, pincode or
       ZIP; otherwise what data is needed), a Meta Conversion Lift study, and an on/off time split as the cheapest
       fallback. Each with duration, minimum detectable effect from the brand's own daily noise, and expected cost.
    3. Read-out: tests the owner records (clients/<brand>/inputs/lift_tests.yaml) are read once they finish:
       difference-in-differences with a block bootstrap for geo, on-vs-off days for a time split, Meta's own
       numbers for a Conversion Lift study.
    4. Feed back: an incrementality factor (default 1.0 = off). true ROAS = Meta ROAS x factor, shown beside the
       break-even and target ROAS. No existing number changes until the owner confirms a measured factor.

Routes (core/console/serve.py): GET /api/lift, POST /api/lift/design (saves nothing), POST /api/lift/test,
POST /api/lift/factor. The result is cached to outputs/incrementality.json, which blindspots.py reads.
"""

from __future__ import annotations

import json
import math
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from core.engine import currency as _cur
import yaml

TESTS = "lift_tests.yaml"
OUT = "outputs/incrementality.json"

DIP = 0.6            # a day is a dip when spend is at or under 60% of its usual level (median of the 28 days before)
NORMAL = 0.8         # a comparison day spends at least 80% of its usual level
TAIL = 2             # days after a dip still counted: ads keep selling for a few days after they stop
WINDOW = 35          # comparison days come from within 35 days either side
MAX_COMP = 4         # up to 4 same-weekday comparison days on each side
POST_SALE = 5        # days after a sale ends are neither dips nor comparisons (demand falls after a sale anyway)
BOOT = 500
LEVEL = 0.9          # ranges are 90% ranges
Z_MDE = 1.96 + 0.84  # 5% two-sided test, 80% power
ADSTOCK = (0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8)
REACHABLE = 0.8      # share of store buyers Meta can reach (for the Conversion Lift power estimate)
FACTOR_RANGE = (0.05, 3.0)

WHY = {
    "natural": {"label": "Natural experiments", "what": "Days when Meta spend fell by 40% or more (an outage, a budget cut, a pause) "
                "against normal days with the same weekday, close in time and with the same sale status. Store revenue lost "
                "divided by spend not spent is the incremental ROAS.",
                "why": "Meta counts every buyer who saw or clicked an ad. When the ads stop, the sales that really came from them "
                "stop too, and the rest keep coming. Each dip is a small, unplanned test. It is history, not a planned test, "
                "so something else may have changed on those days."},
    "regression": {"label": "Regression baseline", "what": "Daily store orders fitted on spend carried over a few days, with "
                   "controls for each month, weekday and sale days. The part left at zero spend is the baseline (organic) share.",
                   "why": "It uses every day, not only the dips. But budgets usually go up when sales are already good, so "
                   "spend and sales move together even when ads cause nothing: read it as an upper bound more than a fact."},
    "geo": {"label": "Geo holdout", "what": "Meta off in a matched group of regions for a few weeks; store orders there are "
            "compared with the other regions, before and during the test (difference in differences).",
            "why": "The cleanest test a brand can run on its own data: the regions that lose the ads show what the ads were "
            "really adding. It needs the order's state, pincode or ZIP in the store data."},
    "lift": {"label": "Meta Conversion Lift", "what": "Meta keeps a random share of people from seeing the ads and compares "
             "their purchases with the people who could see them.",
             "why": "Randomised at the person level by Meta, so it is fair. But Meta runs and grades it, it needs the Purchase "
             "event to arrive well (pixel and server), and not every account can start one."},
    "time_split": {"label": "On/off time split", "what": "Meta spend cut to near zero on planned blocks of days and kept "
                   "normal on the others; orders on the two kinds of days are compared.",
                   "why": "The cheapest test: no regions, no Meta study. But every switch can restart Meta's learning, "
                   "sales carry over between blocks, and other things change from week to week, so it needs more days."},
}


# ------------------------------------------------------------------ small helpers
def _r(x, nd=2):
    try:
        if x is None or (isinstance(x, float) and not math.isfinite(x)) or pd.isna(x):
            return None
        return round(float(x), nd)
    except (TypeError, ValueError):
        return None


def _q(a, lv=LEVEL):
    a = np.asarray([x for x in a if x is not None and np.isfinite(x)], float)
    if len(a) < 20:
        return None, None
    return float(np.quantile(a, (1 - lv) / 2)), float(np.quantile(a, 1 - (1 - lv) / 2))


def adstock(x: np.ndarray, lam: float) -> np.ndarray:
    """Carry-over: a_t = (1 - lam) * x_t + lam * a_(t-1). Normalised, so a steady spend keeps its level."""
    out = np.empty(len(x), float)
    a = float(x[0]) if len(x) else 0.0
    for i, v in enumerate(x):
        a = (1 - lam) * float(v) + lam * a if i else float(v)
        out[i] = a
    return out


def confidence(est, lo, hi, n: int, source: str) -> str:
    """Plain label. History is never 'high': only a planned test can be."""
    if est is None or lo is None or hi is None or n < 1:
        return "none"
    half = (hi - lo) / 2
    excludes0 = lo > 0 or hi < 0
    if source == "test":
        if excludes0 and half <= 0.35 * abs(est):
            return "high"
        return "medium" if excludes0 else "low"
    if n >= 5 and excludes0 and half <= 0.5 * abs(est):
        return "medium"
    return "low"


# ------------------------------------------------------------------ data
def _con(root: Path):
    db = Path(root) / "warehouse.duckdb"
    if not db.exists():
        return None
    try:
        from core.memory.warehouse import connect
        return connect(db, read_only=True)
    except Exception:
        return None


def _sql(con, sql: str, args=None) -> pd.DataFrame:
    if con is None:
        return pd.DataFrame()
    try:
        return con.execute(sql, args or []).df()
    except Exception:
        return pd.DataFrame()


def _calendar(root: Path, con) -> pd.DataFrame | None:
    p = Path(root) / "inputs" / "sales_calendar.csv"
    if p.exists():
        return pd.read_csv(p)
    d = _sql(con, "SELECT * FROM main.sales_calendar")
    return d if len(d) else None


def frame(store: pd.DataFrame, meta: pd.DataFrame, calendar: pd.DataFrame | None) -> pd.DataFrame:
    """One row per day over the days Meta data covers: orders, revenue, gp, spend, meta_value, meta_purchases,
    day_type, sale, post_sale, weekday. Missing store days are zero orders; days before Meta data starts are dropped
    (no data is not zero spend)."""
    from core.engine.days import day_types
    s = store.copy()
    s["date"] = pd.to_datetime(s["date"]).dt.normalize()
    s = s.groupby("date")[[c for c in ("orders", "revenue", "gp") if c in s]].sum()
    m = meta.copy()
    m["date"] = pd.to_datetime(m["date"]).dt.normalize()
    m = m.groupby("date")[[c for c in ("spend", "meta_value", "meta_purchases") if c in m]].sum()
    if m.empty or s.empty:
        return pd.DataFrame()
    start, end = m.index.min(), min(m.index.max(), s.index.max())
    days = pd.date_range(start, end, freq="D")
    d = pd.DataFrame(index=days).join(s).join(m).fillna(0.0)
    for c in ("revenue", "gp", "meta_value", "meta_purchases"):
        if c not in d:
            d[c] = 0.0
    d["day_type"] = day_types(calendar, days)
    d["sale"] = d.day_type.ne("evergreen")
    ends = d.index[d.sale & ~d.sale.shift(-1, fill_value=False)]
    post = pd.Series(False, index=days)
    for e in ends:
        post[(days > e) & (days <= e + pd.Timedelta(days=POST_SALE))] = True
    d["post_sale"] = post & ~d.sale
    d["weekday"] = d.index.day_of_week
    return d


def load(root: Path, con=None) -> tuple[pd.DataFrame, dict]:
    """The daily frame for a brand: warehouse first (main.orders_enriched, main.meta_daily_insights), the brand's
    files second (inputs/store_daily.csv, meta/insights_account_daily.csv)."""
    root = Path(root)
    own = con is None
    con = con if con is not None else _con(root)
    src = {}
    try:
        store = _sql(con, "SELECT order_date AS date, count(DISTINCT order_id) AS orders, sum(price)::DOUBLE AS revenue, "
                          "sum(gross_profit)::DOUBLE AS gp FROM main.orders_enriched GROUP BY 1")
        src["store"] = "main.orders_enriched"
        if store.empty and (root / "inputs" / "store_daily.csv").exists():
            sd = pd.read_csv(root / "inputs" / "store_daily.csv")
            store = pd.DataFrame({"date": sd["date"], "orders": pd.to_numeric(sd.get("orders"), errors="coerce"),
                                  "revenue": pd.to_numeric(sd.get("sales"), errors="coerce")}).fillna(0)
            src["store"] = "inputs/store_daily.csv"
        meta = _sql(con, "SELECT date, max(spend)::DOUBLE AS spend, max(purchase_value)::DOUBLE AS meta_value, "
                         "max(purchases)::DOUBLE AS meta_purchases FROM main.meta_daily_insights WHERE level = 'account' GROUP BY 1")
        src["meta"] = "main.meta_daily_insights"
        if meta.empty and (root / "meta" / "insights_account_daily.csv").exists():
            from core.engine.workspace import Workspace
            md = Workspace.norm_meta(pd.read_csv(root / "meta" / "insights_account_daily.csv"))
            meta = md.rename(columns={"purchase_value": "meta_value", "purchases": "meta_purchases"})[
                [c for c in ("date", "spend", "meta_value", "meta_purchases") if c in md.rename(columns={"purchase_value": "meta_value", "purchases": "meta_purchases"})]]
            src["meta"] = "meta/insights_account_daily.csv"
        cal = _calendar(root, con)
        if store.empty or meta.empty:
            return pd.DataFrame(), src
        d = frame(store, meta, cal)
        if len(d) and d.index[-1].date() >= date.today():   # today is not over yet
            d = d.iloc[:-1]
        return d, src
    finally:
        if own and con is not None:
            con.close()


# ------------------------------------------------------------------ 1a. natural experiments
def usual_spend(d: pd.DataFrame) -> pd.Series:
    """Each day's usual spend: the median of the 28 days before it, sale days left out."""
    s = d.spend.where(~d.sale)
    return s.rolling(28, min_periods=10).median().shift(1).ffill()


def find_dips(d: pd.DataFrame, dip: float = DIP) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    base = usual_spend(d)
    is_dip = (d.spend <= dip * base) & (base > 0) & ~d.sale & ~d.post_sale
    days = list(d.index[is_dip.fillna(False)])
    out: list[list[pd.Timestamp]] = []
    for t in days:
        if out and (t - out[-1][1]).days <= 2:   # a one-day gap joins two dips
            out[-1][1] = t
        else:
            out.append([t, t])
    return [(a, b) for a, b in out]


def _comparisons(d: pd.DataFrame, blocked: pd.Series, base: pd.Series) -> pd.Series:
    return (~blocked) & ~d.sale & ~d.post_sale & (d.spend >= NORMAL * base) & base.gt(0)


def natural_experiments(d: pd.DataFrame, aov: float | None = None, reps: int = BOOT, seed: int = 11) -> dict:
    """Each dip against matched normal days, then pooled. iROAS from orders x average order value (steadier for
    high-ticket brands) and from revenue directly."""
    if d.empty:
        return {"periods": [], "n": 0}
    base = usual_spend(d)
    dips = find_dips(d)
    blocked = pd.Series(False, index=d.index)
    for a, b in dips:
        blocked[(d.index >= a) & (d.index <= b + pd.Timedelta(days=TAIL))] = True
    comp_ok = _comparisons(d, blocked, base)
    aov = aov or _aov(d)
    rows, effects = [], []
    for a, b in dips:
        win = d.index[(d.index >= a) & (d.index <= b + pd.Timedelta(days=TAIL)) & ~d.sale]
        diffs = {k: 0.0 for k in ("orders", "revenue", "spend", "meta_value")}
        n_used, comp_days = 0, set()
        per_day = []
        for t in win:
            near = d.index[comp_ok & (d.weekday == t.day_of_week) & (abs((d.index - t).days) <= WINDOW)]
            before, after = near[near < t][-MAX_COMP:], near[near > t][:MAX_COMP]
            cs = before.append(after)
            if len(cs) < 2:
                continue
            n_used += 1
            comp_days.update(cs)
            day = {k: float(d.at[t, k] - d.loc[cs, k].mean()) for k in diffs}
            per_day.append(day)
            for k in diffs:
                diffs[k] += day[k]
        if not n_used or diffs["spend"] >= 0:
            continue
        cs = sorted(comp_days)
        exp_spend = float(d.loc[win, "spend"].sum() - diffs["spend"])
        row = {"start": str(a.date()), "end": str(b.date()), "days": int((b - a).days + 1), "days_read": n_used,
               "spend": _r(d.loc[a:b, "spend"].sum(), 0), "usual_spend": _r(base.loc[a:b].sum(), 0),
               "drop_pct": _r(-diffs["spend"] / exp_spend if exp_spend > 0 else None, 3),
               "spend_not_spent": _r(-diffs["spend"], 0), "orders_lost": _r(-diffs["orders"], 1),
               "revenue_lost": _r(-diffs["revenue"], 0), "meta_value_lost": _r(-diffs["meta_value"], 0),
               "comparison_days": len(cs),
               "iroas": _r(diffs["orders"] * aov / diffs["spend"]) if -diffs["spend"] >= 0.15 * exp_spend else None,
               "iroas_revenue": _r(diffs["revenue"] / diffs["spend"]) if -diffs["spend"] >= 0.15 * exp_spend else None,
               "meta_roas_normal": _r(d.loc[cs, "meta_value"].sum() / d.loc[cs, "spend"].sum() if d.loc[cs, "spend"].sum() else None),
               "zero_spend": bool((d.loc[a:b, "spend"] <= 1).any())}
        row["kind"] = "outage or pause" if row["zero_spend"] else "budget cut"
        rows.append(row)
        effects.append((diffs["orders"], diffs["revenue"], diffs["spend"], diffs["meta_value"],
                        float(d.loc[cs, "meta_value"].sum()), float(d.loc[cs, "spend"].sum())))
    out = {"periods": rows, "n": len(rows), "aov": _r(aov, 0), "why": WHY["natural"],
           "rule": f"A dip: spend at or under {DIP:.0%} of the median of the 28 days before, not a sale day and not within "
                   f"{POST_SALE} days after a sale. Counted: the dip and the {TAIL} days after. Compared with up to "
                   f"{MAX_COMP} same-weekday days before and after, within {WINDOW} days, spending at least {NORMAL:.0%} of usual."}
    if not effects:
        return out
    E = np.array(effects)
    def pooled(M):
        if M[:, 2].sum() >= 0:
            return None, None, None, None
        return (M[:, 0].sum() * aov / M[:, 2].sum(), M[:, 1].sum() / M[:, 2].sum(),
                M[:, 4].sum() / M[:, 5].sum() if M[:, 5].sum() else None, M[:, 3].sum() / M[:, 2].sum())
    est, est_rev, meta_roas, meta_drop = pooled(E)
    rng = np.random.default_rng(seed)
    bs, bs_rev = [], []
    for _ in range(reps):
        M = E[rng.integers(0, len(E), len(E))]
        a, b, _, _ = pooled(M)
        bs.append(a)
        bs_rev.append(b)
    lo, hi = _q(bs)
    lo_r, hi_r = _q(bs_rev)
    out.update({"iroas": _r(est), "low": _r(lo), "high": _r(hi), "iroas_revenue": _r(est_rev), "low_revenue": _r(lo_r),
                "high_revenue": _r(hi_r), "meta_roas_normal": _r(meta_roas), "meta_iroas_claimed": _r(meta_drop),
                "orders_lost": _r(-E[:, 0].sum(), 1), "spend_not_spent": _r(-E[:, 2].sum(), 0),
                "factor": _r(est / meta_roas if est is not None and meta_roas else None, 3),
                "confidence": confidence(est, lo, hi, len(E), "history")})
    return out


# ------------------------------------------------------------------ 1b. regression baseline
def _design(d: pd.DataFrame, lam: float) -> tuple[np.ndarray, list[str]]:
    ym = d.index.strftime("%Y-%m")
    cols, names = [], []
    for m in sorted(set(ym)):
        cols.append((ym == m).astype(float))
        names.append(f"month:{m}")
    for w in range(1, 7):
        cols.append((d.weekday.to_numpy() == w).astype(float))
        names.append(f"weekday:{w}")
    for k, v in (("sale_confirmed", d.day_type.eq("sale_confirmed")), ("sale_draft", d.day_type.eq("sale_draft")),
                 ("post_sale", d.post_sale)):
        cols.append(v.to_numpy().astype(float))
        names.append(k)
    cols.append(adstock(d.spend.to_numpy() / 1e5, lam))
    names.append("spend_lakh")
    return np.column_stack(cols), names


def _fit(y, X):
    b, *_ = np.linalg.lstsq(X, y, rcond=None)
    return b


def _blocks(n: int, size: int, rng) -> np.ndarray:
    starts = rng.integers(0, max(1, n - size + 1), int(math.ceil(n / size)))
    return np.concatenate([np.arange(s, min(n, s + size)) for s in starts])[:n]


def regression(d: pd.DataFrame, aov: float | None = None, reps: int = 200, seed: int = 5) -> dict:
    """Orders (and revenue, the top 1% of days capped) on adstocked spend with year-month, weekday and sale controls.
    The carry-over rate is picked from ADSTOCK by the best fit. 90% ranges from a 28-day block bootstrap that picks the
    carry-over again in every draw (the rate is hard to pin down, and the range should say so)."""
    if len(d) < 90:
        return {"n": len(d), "why": WHY["regression"], "note": "Needs at least 90 days of Meta and store data."}
    aov = aov or _aov(d)
    y = d.orders.to_numpy(float)
    rev = d.revenue.to_numpy(float)
    rev = np.minimum(rev, np.quantile(rev, 0.99))
    X0, _ = _design(d, 0.0)
    base = X0[:, :-1]
    A = np.column_stack([adstock(d.spend.to_numpy() / 1e5, lam) for lam in ADSTOCK])

    def pick(rows):
        best = None
        for j in range(A.shape[1]):
            X = np.column_stack([base[rows], A[rows, j]])
            b = _fit(y[rows], X)
            sse = float(((y[rows] - X @ b) ** 2).sum())
            if best is None or sse < best[0]:
                best = (sse, j, X, b)
        return best
    allrows = np.arange(len(y))
    sse, j, X, b = pick(allrows)
    lam = ADSTOCK[j]
    k = X.shape[1] - 1
    beta, beta_rev = float(b[k]), float(_fit(rev, X)[k])
    resid = y - X @ b
    sst = float(((y - y.mean()) ** 2).sum())
    rng = np.random.default_rng(seed)
    draws = [_blocks(len(y), 28, rng) for _ in range(reps)]   # drawn in order first, so the results do not change

    def one(i):
        _, jj, Xi, bi = pick(i)
        return (float(bi[k]), float(_fit(rev[i], Xi)[k]),
                1 - float(bi[k]) * A[:, jj].sum() / y.sum() if y.sum() else None)
    # each draw is about ten least-squares fits; numpy lets go of the GIL inside them, so on a long history (a year or
    # more, where one fit is slow) threads share the work. On a short one the threads cost more than they save.
    workers = max(1, min(8, (os.cpu_count() or 2) - 1)) if len(y) >= 365 else 1
    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            res = list(ex.map(one, draws))
    else:
        res = [one(i) for i in draws]
    bs, bs_rev, bs_share = [r[0] for r in res], [r[1] for r in res], [r[2] for r in res]
    lo, hi = _q(bs)
    lo_r, hi_r = _q(bs_rev)
    sh_lo, sh_hi = _q(bs_share)
    a = A[:, j]
    inc = beta * a.sum()
    share = lambda bb: 1 - bb * a.sum() / y.sum() if y.sum() else None
    meta_roas = d.meta_value.sum() / d.spend.sum() if d.spend.sum() else None
    io = beta * aov / 1e5
    nonsale = ~d.sale.to_numpy()
    mu = float(y[nonsale].mean()) if nonsale.any() else float(y.mean())
    return {"n": int(len(y)), "from": str(d.index[0].date()), "to": str(d.index[-1].date()), "adstock": lam,
            "orders_per_lakh": _r(beta, 3), "orders_per_lakh_low": _r(lo, 3), "orders_per_lakh_high": _r(hi, 3),
            "iroas": _r(io), "low": _r(lo * aov / 1e5 if lo is not None else None), "high": _r(hi * aov / 1e5 if hi is not None else None),
            "iroas_revenue": _r(beta_rev / 1e5), "low_revenue": _r(lo_r / 1e5 if lo_r is not None else None),
            "high_revenue": _r(hi_r / 1e5 if hi_r is not None else None),
            "baseline_share": _r(share(beta), 3), "baseline_share_low": _r(sh_lo, 3), "baseline_share_high": _r(sh_hi, 3),
            "incremental_orders": _r(inc, 0), "orders": _r(y.sum(), 0), "r2": _r(1 - sse / sst if sst else None, 3),
            "resid_sd": _r(resid.std(ddof=X.shape[1]) if len(y) > X.shape[1] else resid.std(), 3), "mean_orders": _r(mu, 2),
            "meta_roas": _r(meta_roas), "factor": _r(io / meta_roas if meta_roas else None, 3), "aov": _r(aov, 0),
            "confidence": "low",   # budgets follow demand, so spend and sales move together anyway: never more than low
            "why": WHY["regression"],
            "rule": f"orders = month + weekday + sale days + spend with {lam:.0%} carry-over to the next day, x b. "
                    f"b is the orders one more {'lakh' if _cur.is_inr() else _cur.money(1e5)} of daily spend adds; "
                    "the baseline is what is left at zero spend."}


def _aov(d: pd.DataFrame) -> float:
    m = ~d.sale
    o = d.orders[m].sum()
    return float(d.revenue[m].sum() / o) if o else float(d.revenue.sum() / max(d.orders.sum(), 1))


# ------------------------------------------------------------------ 2. test designer
GEO_COLS = ("state", "ship_state", "shipping_state", "province", "region", "dma", "pincode", "ship_pincode", "zip",
            "ship_zip", "postal_code", "postal_prefix")


def order_geo(root: Path, con) -> tuple[pd.DataFrame | None, str]:
    """(date, region, orders, revenue) per day and region when the orders carry a place; else (None, what is missing).
    State first; else the first 2 digits of an Indian pincode (a postal region) or ZIP3 in the US."""
    def shape(df: pd.DataFrame, col: str, src: str):
        df = df.dropna(subset=[col])
        if df.empty:
            return None, ""
        v = df[col].astype(str).str.strip()
        if col in ("pincode", "ship_pincode", "zip", "ship_zip", "postal_code"):
            digits = v.str.replace(r"\D", "", regex=True)
            v = np.where(digits.str.len() >= 6, "PIN " + digits.str[:2], "ZIP3 " + digits.str[:3])
        df = df.assign(region=v)
        df = df[df.region.astype(str).str.len() > 0]
        g = df.groupby([pd.to_datetime(df.date).dt.normalize(), "region"]).agg(orders=("order_id", "nunique"), revenue=("price", "sum")).reset_index()
        return g.rename(columns={g.columns[0]: "date"}), f"{src} ({col})"
    cols = set(_sql(con, "SELECT column_name FROM information_schema.columns WHERE table_schema = 'main' AND table_name = 'orders_enriched'")
               .get("column_name", pd.Series(dtype=str)).tolist())
    for c in GEO_COLS:
        if c in cols:
            df = _sql(con, f"SELECT order_date AS date, order_id, price::DOUBLE AS price, {c} FROM main.orders_enriched")
            g, s = shape(df, c, "main.orders_enriched")
            if g is not None:
                return g, s
    for c in ("state", "postal_prefix"):
        df = _sql(con, f"SELECT o.order_date AS date, o.order_id, o.price::DOUBLE AS price, s.{c} FROM main.orders_enriched o "
                       f"JOIN main.shipments s USING (order_id)")
        if len(df):
            g, s = shape(df, c, "main.shipments")
            if g is not None:
                return g, s
    p = Path(root) / "inputs" / "order_lines.csv"
    if p.exists():
        head = pd.read_csv(p, nrows=0).columns
        for c in GEO_COLS:
            if c in head:
                df = pd.read_csv(p, usecols=["order_id", "order_ts", "price", c]).rename(columns={"order_ts": "date"})
                g, s = shape(df, c, "inputs/order_lines.csv")
                if g is not None:
                    return g, s
    return None, ("Store orders carry no state, pincode or ZIP. A geo test needs the shipping state or postcode on every "
                  "order: add it to the order export (Shopify: shipping province and ZIP), or connect shipping data "
                  "(inputs/shipments.csv with order_id and state or pincode).")


def meta_region_share(root: Path, con) -> dict[str, float]:
    """Each region's share of Meta spend over the last 3 months of the region breakdown (empty when there is none)."""
    d = _sql(con, "SELECT month, region, sum(CAST(spend AS DOUBLE)) AS spend FROM raw.meta_account_monthly_by_region GROUP BY 1, 2")
    if d.empty:
        p = Path(root) / "meta" / "insights_account_monthly_by_region.csv"
        if not p.exists():
            return {}
        d = pd.read_csv(p)
        d["spend"] = pd.to_numeric(d.spend, errors="coerce")
        d = d.groupby(["month", "region"], as_index=False).spend.sum()
    last = sorted(d.month.astype(str).unique())[-3:]
    d = d[d.month.astype(str).isin(last)].groupby("region").spend.sum()
    d = d[d > 0]
    return {str(k): float(v / d.sum()) for k, v in d.sort_values(ascending=False).items()} if d.sum() else {}


def match_regions(pivot: pd.DataFrame, share: float = 0.2, tries: int = 3000, seed: int = 3, min_orders: float = 0.0) -> dict:
    """Split regions into a test group (Meta off) holding about `share` of orders and a control group, so that
    the test group's weekly orders track a fixed multiple of the control's as closely as possible before the test.
    pivot: rows = days, columns = regions, values = orders."""
    tot = pivot.sum()
    regs = [r for r in tot.index if tot[r] > min_orders]
    if len(regs) < 4:
        return {"ok": False, "note": "Fewer than 4 regions with orders: too few to split."}
    wk = pivot[regs].resample("W").sum()
    w = (tot[regs] / tot[regs].sum()).to_numpy()
    rng = np.random.default_rng(seed)
    M = wk.to_numpy(float)
    best = None
    for _ in range(tries):
        order = rng.permutation(len(regs))
        pick = np.zeros(len(regs), bool)
        acc = 0.0
        for i in order:
            if acc + w[i] <= share * 1.15 or acc < share * 0.85:
                pick[i] = True
                acc += w[i]
            if acc >= share * 0.95:
                break
        if not pick.any() or pick.all() or abs(acc - share) > 0.1:
            continue
        t, c = M[:, pick].sum(1), M[:, ~pick].sum(1)
        if c.sum() == 0 or t.sum() == 0:
            continue
        k = t.sum() / c.sum()
        err = float(np.sqrt(((t - k * c) ** 2).mean()) / max(t.mean(), 1e-9))
        corr = float(np.corrcoef(t, c)[0, 1]) if t.std() > 0 and c.std() > 0 else 0.0
        if best is None or err < best[0]:
            best = (err, pick.copy(), acc, corr, k)
    if best is None:
        return {"ok": False, "note": "No split reached the share asked for."}
    err, pick, acc, corr, k = best
    return {"ok": True, "test": [regs[i] for i in range(len(regs)) if pick[i]], "control": [regs[i] for i in range(len(regs)) if not pick[i]],
            "test_share": _r(acc, 3), "weekly_error_pct": _r(err, 3), "weekly_corr": _r(corr, 3), "ratio": _r(k, 4)}


def geo_power(mu: float, share: float, days: int, pre_days: int, overdispersion: float = 1.5, sd_day: float | None = None) -> float:
    """Minimum detectable total orders lost in the test group (80% power, 5% two-sided). sd_day: the measured daily sd
    of test - ratio x control before the test; else a count model: test and scaled control noise, times overdispersion."""
    if sd_day is None:
        q = max(1e-9, 1 - share)
        var_day = overdispersion * (share * mu + (share / q) ** 2 * q * mu)
    else:
        var_day = sd_day ** 2
    return Z_MDE * math.sqrt(var_day * days * (1 + days / max(pre_days, 1)))


def time_split_power(sd_day: float, days: int, block: int = 3, carry: float = 1.2) -> float:
    """Minimum detectable orders/day between on and off days when half the blocks are off."""
    n_off = (days // block // 2) * block
    n_on = days - n_off
    if n_off <= 0:
        return float("inf")
    return Z_MDE * carry * sd_day * math.sqrt(1 / n_on + 1 / n_off)


def lift_power(conv_per_day: float, holdout: float, days: int) -> float:
    """Minimum detectable relative lift for a person-level holdout: sd of log(rate ratio) ~ sqrt(1/C_test + 1/C_hold)."""
    ct, ch = (1 - holdout) * conv_per_day * days, holdout * conv_per_day * days
    if ct <= 0 or ch <= 0:
        return float("inf")
    return Z_MDE * math.sqrt(1 / ct + 1 / ch)


def _ticket(kind: str, title: str, plan: dict, today: date) -> dict:
    return {"ticket_id": f"lift-{kind}-{today:%Y%m%d}", "type": "PROPOSAL", "action": f"{kind}_test", "title": title,
            "needs": "owner_yes", "status": "proposal",
            "meta_writes": "none: the agent does not create or change anything in Meta. The owner sets the test up in Ads "
                           "Manager (or approves each change later as its own ticket), then records it on this screen.",
            "plan": plan}


def design(d: pd.DataFrame, reg: dict, best_iroas: float | None, root: Path | None = None, con=None,
           share: float = 0.2, days: int = 28, holdout: float = 0.1, block: int = 3, today: date | None = None) -> dict:
    """The three test plans with power and cost from the brand's own data. Proposals only."""
    today = today or date.today()
    last = d.tail(90)
    spend_day = float(last.spend.mean()) if len(last) else 0.0
    meta_roas = float(last.meta_value.sum() / last.spend.sum()) if len(last) and last.spend.sum() else None
    aov = _aov(d) if len(d) else None
    mu = float(last.orders[~last.sale].mean()) if len(last) and (~last.sale).any() else (float(last.orders.mean()) if len(last) else 0.0)
    gp_margin = float(last.gp.sum() / last.revenue.sum()) if len(last) and last.revenue.sum() else None
    sd = float(reg.get("resid_sd") or math.sqrt(max(mu, 1e-9)))
    od = min(3.0, max(1.0, sd ** 2 / mu)) if mu > 0 else 1.5
    assumed = best_iroas if best_iroas is not None else (0.5 * meta_roas if meta_roas else None)
    target = 0.5 * meta_roas if meta_roas else None   # "can we tell if at least half of Meta's credit is real?"

    def cost(saved: float, lost_share: float = 1.0) -> dict:
        lost_rev = saved * (assumed or 0) * lost_share
        lost_gp = lost_rev * (gp_margin or 0)
        return {"spend_saved": _r(saved, 0), "revenue_lost": _r(lost_rev, 0), "gross_profit_lost": _r(lost_gp, 0),
                "net_profit_effect": _r(saved - lost_gp, 0),
                "assumes_iroas": _r(assumed), "gp_margin": _r(gp_margin, 3)}

    # ---- geo holdout
    geo, gsrc = (None, "No brand folder given, so the order places are unknown.") if root is None else order_geo(root, con)
    shares = meta_region_share(root, con) if root is not None else {}
    options = []
    for sh in (0.15, 0.2, 0.3):
        for dd in (21, 28, 42, 56):
            mde = geo_power(mu, sh, dd, 2 * dd, od)
            saved = sh * spend_day * dd
            mde_iroas = mde * (aov or 0) / saved if saved else None
            options.append({"share": sh, "days": dd, "mde_orders": _r(mde, 1), "mde_pct": _r(mde / (sh * mu * dd) if mu else None, 3),
                            "mde_iroas": _r(mde_iroas), "detects_half_of_meta": bool(target and mde_iroas is not None and mde_iroas <= target),
                            **cost(saved)})
    ok_opts = [o for o in options if o["detects_half_of_meta"]]
    rec = min(ok_opts, key=lambda o: (o["spend_saved"] or 0)) if ok_opts else max(options, key=lambda o: (o["share"], o["days"]))
    chosen = next((o for o in options if o["share"] == share and o["days"] == days), None) or {
        "share": share, "days": days, **cost(share * spend_day * days)}
    if "mde_orders" not in chosen:
        mde = geo_power(mu, share, days, 2 * days, od)
        chosen.update({"mde_orders": _r(mde, 1), "mde_iroas": _r(mde * (aov or 0) / (share * spend_day * days) if spend_day else None)})
    groups = None
    if geo is not None:
        pv = geo.pivot_table(index="date", columns="region", values="orders", aggfunc="sum").fillna(0.0)
        pv = pv[pv.index >= pv.index.max() - pd.Timedelta(days=120)]
        groups = match_regions(pv, share)
        if groups.get("ok"):
            t, c = pv[groups["test"]].sum(1), pv[groups["control"]].sum(1)
            k = t.sum() / c.sum() if c.sum() else 0
            sd_day = float((t - k * c).std())
            mde = geo_power(mu, share, days, 2 * days, sd_day=sd_day)
            sp_share = sum(shares.get(r, 0.0) for r in groups["test"]) or groups["test_share"] or share
            saved = sp_share * spend_day * days
            groups.update({"meta_spend_share": _r(sp_share, 3), "sd_day": _r(sd_day, 2), "mde_orders": _r(mde, 1),
                           "mde_iroas": _r(mde * (aov or 0) / saved if saved else None), **cost(saved)})
        groups["source"] = gsrc
    elif shares:
        # No order places: a starting split from Meta's own region spend (the read-out still needs order places).
        regs = list(shares)
        pick, acc = [], 0.0
        for i, r_ in enumerate(regs):
            if i % 3 == 1 and acc + shares[r_] <= share * 1.1:
                pick.append(r_)
                acc += shares[r_]
        groups = {"ok": False, "proposed_from": "Meta spend by region (last 3 months)", "test": pick,
                  "control": [r_ for r_ in regs if r_ not in pick], "test_share_of_meta_spend": _r(acc, 3),
                  "note": "A starting split only, by Meta spend. Store orders by region are needed to match the groups and to read the test."}
    geo_plan = {"why": WHY["geo"], "ready": bool(geo is not None and groups and groups.get("ok")),
                "needs_data": None if geo is not None else gsrc, "groups": groups, "options": options,
                "recommended": rec, "chosen": chosen, "mean_orders_per_day": _r(mu, 2), "spend_per_day": _r(spend_day, 0),
                "aov": _r(aov, 0), "meta_roas": _r(meta_roas), "target_iroas": _r(target),
                "steps": ["Pick the test regions (Meta off) and control regions (Meta as usual).",
                          f"Exclude the test regions from every live campaign's locations for {chosen['days']} days. That is a "
                          "Meta change: the owner makes it, or approves it as its own ticket.",
                          "Change nothing else on purpose during the test (budgets, offers, prices).",
                          "Record the dates and regions here. The read-out runs when the test ends."],
                "power_note": ("Minimum detectable effect from your own daily orders: the count noise of the test and "
                               f"control groups, {od:.1f}x a plain count model as your days vary that much. "
                               + ("Measured from your regions' own daily orders." if geo is not None else ""))}
    geo_plan["verdict"] = (f"{_pct(rec['share'])} of regions for {rec['days']} days can tell whether at least half of Meta's "
                           f"credit is real (it detects an iROAS of {rec['mde_iroas']} or more)." if rec.get("detects_half_of_meta") else
                           f"At {_r(mu, 1)} orders a day, even {_pct(rec['share'])} of regions for {rec['days']} days only detects an "
                           f"iROAS of {rec['mde_iroas']} or more, against Meta's {_r(meta_roas)}. A geo test here can catch a big "
                           "gap, not a small one.")

    # ---- Meta Conversion Lift
    conv = REACHABLE * mu
    lift_opts = []
    for hd in (0.1, 0.2):
        for dd in (14, 21, 28, 42):
            m = lift_power(conv, hd, dd)
            lift_opts.append({"holdout": hd, "days": dd, "conversions": _r(conv * dd, 0), "mde_lift": _r(m, 3)})
    implied = None
    if assumed is not None and aov and mu:
        inc_per_day = spend_day * assumed / aov
        implied = inc_per_day / max(mu - inc_per_day, 0.2 * mu)
    mde_l = lift_power(conv, holdout, days)
    lift_verdict = (f"A {_pct(holdout)} holdout for {days} days detects a lift of {_pct(mde_l)} or more. If the ads add what the "
                    f"best estimate says, the lift is about {_pct(implied)}, so the study should see it." if implied is not None and mde_l <= implied else
                    f"A {_pct(holdout)} holdout for {days} days only detects a lift of {_pct(mde_l)} or more" +
                    (f", above the {_pct(implied)} the best estimate expects: run it longer or with a bigger holdout." if implied is not None else "."))
    lift_plan = {"why": WHY["lift"], "options": lift_opts, "holdout": holdout, "days": days, "verdict": lift_verdict,
                 "mde_lift": _r(mde_l, 3), "expected_lift": _r(implied, 3), "conversions_per_day": _r(conv, 2),
                 "budget": _r(spend_day * days, 0), "spend_per_day": _r(spend_day, 0),
                 "eligibility": ["Ads Manager > Experiments. Not every account can start a Conversion Lift study; some need a "
                                 "minimum spend or a Meta representative. Check there first.",
                                 "The Purchase event must arrive reliably from the pixel and the server (Conversions API), with "
                                 "one event_id per purchase, or the study measures noise.",
                                 "Keep budgets and campaigns steady during the study, and do not run another test on the same people.",
                                 f"The power numbers here assume {_pct(REACHABLE)} of your store buyers are people Meta can reach. "
                                 "Meta shows its own estimate before the study starts."],
                 "cost_note": "No extra budget: the same spend reaches the other people. The holdout share misses the ads, so "
                              "a small part of the sales the ads cause is given up for the test.",
                 "steps": ["Check eligibility in Ads Manager > Experiments.",
                           f"Set up a Conversion Lift study on the Purchase event: {_pct(holdout)} holdout, {days} days, all "
                           "prospecting and retargeting campaigns. The owner does this in Ads Manager.",
                           "When Meta shows the result, enter its lift, incremental purchases and iROAS here."]}

    # ---- on/off time split
    ts_opts = []
    for dd in (28, 42, 56, 84):
        m = time_split_power(sd, dd, block)
        n_off = (dd // block // 2) * block
        ts_opts.append({"days": dd, "off_days": n_off, "mde_orders_per_day": _r(m, 2),
                        "mde_iroas": _r(m * (aov or 0) / spend_day if spend_day else None),
                        **cost(spend_day * n_off)})
    ts_ok = [o for o in ts_opts if target and o["mde_iroas"] is not None and o["mde_iroas"] <= target]
    ts_rec = ts_ok[0] if ts_ok else ts_opts[-1]
    start = today + timedelta(days=7)
    rng = np.random.default_rng(int(start.strftime("%Y%m%d")))
    nb = days // block
    pattern = np.array([i % 2 for i in range(nb)], bool)
    for i in range(0, nb - 1, 2):   # shuffle within each pair so off blocks fall on all weekdays
        if rng.random() < 0.5:
            pattern[i], pattern[i + 1] = pattern[i + 1], pattern[i]
    off_days = [str(start + timedelta(days=b * block + j)) for b in range(nb) if pattern[b] for j in range(block)]
    ts_plan = {"why": WHY["time_split"], "block_days": block, "options": ts_opts, "recommended": ts_rec,
               "schedule": {"start": str(start), "days": days, "off_days": off_days},
               "steps": [f"Cut every campaign's budget to its floor on the off blocks ({block} days each), normal on the others.",
                         "Leave the first day of each block out of the read-out (sales carry over).",
                         "Expect Meta's learning to restart after big budget changes: keep the switches to the planned days.",
                         "Record the dates and off days here. The read-out runs when the test ends."]}
    ts_plan["verdict"] = (f"{ts_rec['days']} days can tell whether at least half of Meta's credit is real." if ts_ok else
                          f"Even {ts_rec['days']} days only detects an iROAS of {ts_rec['mde_iroas']} or more, against Meta's "
                          f"{_r(meta_roas)}: day-to-day orders vary too much for a short test.")
    return {"geo": geo_plan, "lift": lift_plan, "time_split": ts_plan,
            "tickets": [_ticket("geo_holdout", "Geo holdout test", {"share": chosen["share"], "days": chosen["days"],
                                                                        "groups": (groups or {}).get("test")}, today),
                        _ticket("conversion_lift", "Meta Conversion Lift study", {"holdout": holdout, "days": days}, today),
                        _ticket("time_split", "On/off time split test", ts_plan["schedule"], today)]}


def _pct(x) -> str:
    return f"{x:.0%}" if x is not None else "—"


# ------------------------------------------------------------------ 3. read-out
def did_readout(t: pd.Series, c: pd.Series, pre: tuple, during: tuple, spend_saved: float | None,
                rev_t: pd.Series | None = None, rev_c: pd.Series | None = None, reps: int = BOOT, seed: int = 9) -> dict:
    """Difference in differences: the test group's counterfactual during the test is the control x the pre-period
    ratio. Orders (and revenue) lost = counterfactual - actual. 90% range from a 7-day block bootstrap within each period."""
    def window(s, a, b):
        return s[(s.index >= pd.Timestamp(a)) & (s.index <= pd.Timestamp(b))]
    tp, cp, td, cd = window(t, *pre), window(c, *pre), window(t, *during), window(c, *during)
    if len(tp) < 7 or len(td) < 7 or cp.sum() <= 0:
        return {"ok": False, "note": "Needs at least 7 days before and 7 days during the test."}
    rng = np.random.default_rng(seed)

    def lost(tp_, cp_, td_, cd_):
        k = tp_.sum() / cp_.sum() if cp_.sum() else np.nan
        return float((k * cd_ - td_).sum() * (len(td) / max(len(td_), 1)))

    est = lost(tp, cp, td, cd)
    bs = []
    a1, a2, b1, b2 = tp.to_numpy(), cp.to_numpy(), td.to_numpy(), cd.to_numpy()
    for _ in range(reps):
        i, j = _blocks(len(a1), 7, rng), _blocks(len(b1), 7, rng)
        bs.append(lost(a1[i], a2[i], b1[j], b2[j]))
    lo, hi = _q(bs)
    k = tp.sum() / cp.sum()
    out = {"ok": True, "orders_lost": _r(est, 1), "orders_lost_low": _r(lo, 1), "orders_lost_high": _r(hi, 1),
           "lift_pct": _r(est / max(float((k * cd).sum()), 1e-9), 3), "pre_ratio": _r(k, 4),
           "days_pre": len(tp), "days_test": len(td)}
    if rev_t is not None and rev_c is not None:
        rtp, rcp, rtd, rcd = window(rev_t, *pre), window(rev_c, *pre), window(rev_t, *during), window(rev_c, *during)
        rev = lost(rtp, rcp, rtd, rcd)
        aov = float(rtp.sum() / max(tp.sum(), 1e-9))
        out["revenue_lost"] = _r(rev, 0)
        out["revenue_lost_orders_x_aov"] = _r(est * aov, 0)
        if spend_saved:
            out["iroas"] = _r(est * aov / spend_saved)
            out["low"] = _r(lo * aov / spend_saved if lo is not None else None)
            out["high"] = _r(hi * aov / spend_saved if hi is not None else None)
            out["iroas_revenue"] = _r(rev / spend_saved)
    out["spend_saved"] = _r(spend_saved, 0)
    out["confidence"] = confidence(out.get("iroas", est), out.get("low", lo), out.get("high", hi), 1, "test")
    return out


def time_split_readout(d: pd.DataFrame, start: str, end: str, off_days: list[str] | None = None, aov: float | None = None,
                       reps: int = BOOT, seed: int = 13) -> dict:
    """On days vs off days inside the test, each day first taken against its weekday's average of the 90 days before.
    The first day of each block is left out (carry-over). 90% range from a bootstrap over blocks."""
    a, b = pd.Timestamp(start), pd.Timestamp(end)
    w = d[(d.index >= a) & (d.index <= b)].copy()
    if len(w) < 7:
        return {"ok": False, "note": "Needs at least 7 days of data inside the test."}
    before = d[(d.index < a) & (d.index >= a - pd.Timedelta(days=90)) & ~d.sale]
    base = usual_spend(d).reindex(w.index)
    off = w.index.isin(pd.to_datetime(off_days)) if off_days else (w.spend <= 0.3 * base).to_numpy()
    w["off"] = off
    w["block"] = (w.off != w.off.shift()).cumsum()
    w = w[w.block.duplicated()]   # drop each block's first day
    wd_o = before.groupby("weekday").orders.mean() if len(before) else pd.Series(dtype=float)
    wd_r = before.groupby("weekday").revenue.mean() if len(before) else pd.Series(dtype=float)
    w["ro"] = w.orders - w.weekday.map(wd_o).fillna(w.orders.mean())
    w["rr"] = w.revenue - w.weekday.map(wd_r).fillna(w.revenue.mean())
    if w.off.sum() < 2 or (~w.off).sum() < 2:
        return {"ok": False, "note": "Needs at least 2 off days and 2 on days after the first day of each block."}
    aov = aov or _aov(d)

    def eff(x):
        on, of = x[~x.off], x[x.off]
        ds = on.spend.mean() - of.spend.mean()
        return on.ro.mean() - of.ro.mean(), on.rr.mean() - of.rr.mean(), ds
    do, dr, ds = eff(w)
    rng = np.random.default_rng(seed)
    blocks = [g for _, g in w.groupby("block")]
    bs = []
    for _ in range(reps):
        x = pd.concat([blocks[i] for i in rng.integers(0, len(blocks), len(blocks))])
        if x.off.any() and (~x.off).any():
            o, _, s = eff(x)
            bs.append(o * aov / s if s > 0 else None)
    lo, hi = _q(bs)
    io = do * aov / ds if ds > 0 else None
    return {"ok": True, "orders_per_day": _r(do, 2), "spend_per_day": _r(ds, 0), "iroas": _r(io), "low": _r(lo), "high": _r(hi),
            "iroas_revenue": _r(dr / ds if ds > 0 else None), "days_on": int((~w.off).sum()), "days_off": int(w.off.sum()),
            "confidence": confidence(io, lo, hi, 1, "test")}


def _tests_doc(root: Path) -> dict:
    p = Path(root) / "inputs" / TESTS
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, yaml.YAMLError):
        doc = {}
    doc = doc if isinstance(doc, dict) else {}
    doc["tests"] = [t for t in (doc.get("tests") or []) if isinstance(t, dict)]
    doc["factor"] = doc.get("factor") if isinstance(doc.get("factor"), dict) else {}
    return doc


def _write_doc(root: Path, doc: dict) -> str | None:
    p = Path(root) / "inputs" / TESTS
    p.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if p.exists():
        shutil.copy2(p, p.with_name(TESTS + ".bak"))
        backup = f"inputs/{TESTS}.bak"
    head = ("# Lift tests the owner recorded in the console (Lift screen) and the incrementality factor.\n"
            "# factor.value multiplies Meta ROAS only while factor.confirmed is true; 1.0 means off.\n")
    p.write_text(head + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return backup


def _state(t: dict, last: date | None) -> str:
    if str(t.get("status", "")).lower() == "cancelled":
        return "cancelled"
    try:
        a, b = date.fromisoformat(str(t["start"])), date.fromisoformat(str(t["end"]))
    except (KeyError, ValueError):
        return "planned"
    if last is None or a > last:
        return "planned"
    return "running" if b > last else "finished"


def read_test(t: dict, d: pd.DataFrame, root: Path | None, con, last: date | None) -> dict:
    state = _state(t, last)
    out = {**t, "state": state}
    if state != "finished":
        return out
    kind = t.get("kind")
    a, b = str(t["start"]), str(t["end"])
    days = (date.fromisoformat(b) - date.fromisoformat(a)).days + 1
    meta_roas = None
    win = d[(d.index >= pd.Timestamp(a)) & (d.index <= pd.Timestamp(b))] if len(d) else d
    before = d[(d.index < pd.Timestamp(a)) & (d.index >= pd.Timestamp(a) - pd.Timedelta(days=days * 2))] if len(d) else d
    if len(before) and before.spend.sum():
        meta_roas = float(before.meta_value.sum() / before.spend.sum())
    r: dict = {"ok": False}
    if kind == "geo_holdout":
        geo, src = order_geo(root, con) if root is not None else (None, "")
        if geo is None:
            r = {"ok": False, "note": src}
        else:
            pv = geo.pivot_table(index="date", columns="region", values="orders", aggfunc="sum").fillna(0.0)
            pr = geo.pivot_table(index="date", columns="region", values="revenue", aggfunc="sum").fillna(0.0)
            full = pd.date_range(pv.index.min(), pv.index.max(), freq="D")
            pv, pr = pv.reindex(full, fill_value=0.0), pr.reindex(full, fill_value=0.0)
            tr = [x for x in (t.get("test_regions") or []) if x in pv.columns]
            cr = [x for x in (t.get("control_regions") or []) if x in pv.columns] or [x for x in pv.columns if x not in tr]
            if not tr:
                r = {"ok": False, "note": "None of the test regions appear in the orders."}
            else:
                pre_a = str((pd.Timestamp(a) - pd.Timedelta(days=int(t.get("pre_days") or 2 * days))).date())
                pre_b = str((pd.Timestamp(a) - pd.Timedelta(days=1)).date())
                saved = t.get("spend_saved")
                if not saved and len(before) and root is not None:
                    sh = meta_region_share(root, con)
                    saved = sum(sh.get(x, 0.0) for x in tr) * float(before.spend.mean()) * days or None
                    r_note = "Spend saved estimated from the test regions' share of Meta spend." if saved else None
                else:
                    r_note = None
                r = did_readout(pv[tr].sum(1), pv[cr].sum(1), (pre_a, pre_b), (a, b), float(saved) if saved else None,
                                pr[tr].sum(1), pr[cr].sum(1))
                if r_note:
                    r["note"] = r_note
    elif kind == "time_split":
        r = time_split_readout(d, a, b, t.get("off_days"))
    elif kind == "conversion_lift":
        m = t.get("meta_result") or {}
        io = m.get("iroas")
        r = {"ok": io is not None or m.get("lift_pct") is not None, "iroas": _r(io), "low": _r(m.get("low")), "high": _r(m.get("high")),
             "lift_pct": _r(m.get("lift_pct"), 3), "incremental_purchases": _r(m.get("incremental_purchases"), 0),
             "source": "Meta's own read-out, entered by the owner"}
        if not r["ok"]:
            r["note"] = "Enter Meta's result (lift, incremental purchases, iROAS) when the study ends."
        r["confidence"] = confidence(r["iroas"], r["low"], r["high"], 1, "test") if r["iroas"] is not None and r["low"] is not None else ("medium" if r["ok"] else "none")
    r["meta_roas_before"] = _r(meta_roas)
    if r.get("iroas") is not None and meta_roas:
        r["factor"] = _r(r["iroas"] / meta_roas, 3)
    out["readout"] = r
    return out


# ------------------------------------------------------------------ 4. the factor
def factor(root: Path) -> dict:
    """The incrementality factor in force: 1.0 (off) unless the owner confirmed a measured one."""
    f = _tests_doc(root).get("factor") or {}
    if f.get("confirmed") and f.get("value") is not None:
        try:
            v = float(f["value"])
            if FACTOR_RANGE[0] <= v <= FACTOR_RANGE[1]:
                return {"value": v, "confirmed": True, **{k: f.get(k) for k in ("source", "set_by", "set_at", "why")}}
        except (TypeError, ValueError):
            pass
    return {"value": 1.0, "confirmed": False}


def true_roas(meta_roas: float | None, root: Path) -> float | None:
    """Meta ROAS x the confirmed factor (unchanged while the factor is off)."""
    return None if meta_roas is None else float(meta_roas) * factor(root)["value"]


def set_factor(root: Path, body: dict, by: str = "owner") -> dict:
    root = Path(root)
    doc = _tests_doc(root)
    if body.get("off"):
        doc["factor"] = {"value": 1.0, "confirmed": False, "set_by": by, "set_at": datetime.now().isoformat(timespec="seconds"),
                         "why": str(body.get("why") or "turned off")[:300]}
    else:
        try:
            v = float(body.get("value"))
        except (TypeError, ValueError):
            raise ValueError("value must be a number") from None
        if not FACTOR_RANGE[0] <= v <= FACTOR_RANGE[1]:
            raise ValueError(f"value must be between {FACTOR_RANGE[0]} and {FACTOR_RANGE[1]}")
        why = str(body.get("why") or "").strip()
        if not why:
            raise ValueError("say why (which test or estimate this factor comes from)")
        doc["factor"] = {"value": round(v, 3), "confirmed": True, "source": str(body.get("source") or "")[:200], "set_by": by,
                         "set_at": datetime.now().isoformat(timespec="seconds"), "why": why[:300]}
    backup = _write_doc(root, doc)
    _forget(root)
    return {"saved": True, "factor": factor(root), "file": f"inputs/{TESTS}", "backup": backup}


KINDS = ("geo_holdout", "conversion_lift", "time_split")


def record_test(root: Path, body: dict, by: str = "owner") -> dict:
    """Add a test (or update one by id): kind, start, end, regions or off days, spend saved, Meta's result."""
    root = Path(root)
    doc = _tests_doc(root)
    tid = str(body.get("id") or "").strip()
    old = next((t for t in doc["tests"] if t.get("id") == tid), None) if tid else None
    kind = str(body.get("kind") or (old or {}).get("kind") or "")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    try:
        a = date.fromisoformat(str(body.get("start") or (old or {}).get("start")))
        b = date.fromisoformat(str(body.get("end") or (old or {}).get("end")))
    except ValueError:
        raise ValueError("start and end must be dates (YYYY-MM-DD)") from None
    if b < a:
        raise ValueError("end must be on or after start")
    if (b - a).days > 180:
        raise ValueError("a test longer than 180 days is not a test")

    def lst(x):
        if x is None:
            return None
        xs = x if isinstance(x, list) else str(x).replace("\n", ",").split(",")
        return [str(v).strip() for v in xs if str(v).strip()]
    t = dict(old or {})
    t.update({"kind": kind, "start": str(a), "end": str(b)})
    if kind == "geo_holdout":
        tr = lst(body.get("test_regions")) if "test_regions" in body else t.get("test_regions")
        if not tr:
            raise ValueError("a geo holdout needs the test regions (where Meta is off)")
        t["test_regions"] = tr
        cr = lst(body.get("control_regions")) if "control_regions" in body else t.get("control_regions")
        if cr:
            t["control_regions"] = cr
    if kind == "time_split" and "off_days" in body:
        offs = lst(body.get("off_days")) or []
        for x in offs:
            date.fromisoformat(x)
        t["off_days"] = offs
    if body.get("spend_saved") not in (None, ""):
        t["spend_saved"] = float(body["spend_saved"])
    if kind == "conversion_lift" and isinstance(body.get("meta_result"), dict):
        m = {k: float(v) for k, v in body["meta_result"].items() if k in ("iroas", "low", "high", "lift_pct", "incremental_purchases")
             and v not in (None, "")}
        if m:
            t["meta_result"] = m
    if body.get("status") == "cancelled":
        t["status"] = "cancelled"
    t["note"] = str(body.get("note") if "note" in body else t.get("note", ""))[:300]
    if old is None:
        n = sum(1 for x in doc["tests"] if str(x.get("id", "")).startswith(f"lt-{date.today():%Y%m%d}")) + 1
        t = {"id": f"lt-{date.today():%Y%m%d}-{n}", **t, "recorded_by": by, "recorded_at": datetime.now().isoformat(timespec="seconds")}
        doc["tests"].append(t)
    else:
        t["updated_by"], t["updated_at"] = by, datetime.now().isoformat(timespec="seconds")
        doc["tests"] = [t if x.get("id") == tid else x for x in doc["tests"]]
    backup = _write_doc(root, doc)
    _forget(root)
    return {"saved": True, "test": t, "file": f"inputs/{TESTS}", "backup": backup}


# ------------------------------------------------------------------ the screen
_CACHE: dict = {}


def _forget(root: Path) -> None:
    for k in [k for k in _CACHE if k[0] == str(Path(root).resolve())]:
        _CACHE.pop(k, None)


def _stamp(root: Path) -> tuple:
    root = Path(root)
    return tuple((p.stat().st_mtime if p.exists() else 0) for p in (root / "warehouse.duckdb", root / "inputs" / TESTS,
                                                                    root / "inputs" / "sales_calendar.csv"))


def _breakeven(root: Path) -> tuple[float | None, float | None]:
    try:
        from core.console.api import breakeven
        be = breakeven(Path(root))
    except Exception:
        be = None
    tr = None
    try:
        from core.engine.workspace import Workspace
        tr = (Workspace(str(root)).brain().get("economics") or {}).get("target_roas")
    except Exception:
        tr = None
    return be, (float(tr) if tr not in (None, "") else None)


def lift(root, share=None, days=None, holdout=None, today=None, **_) -> dict:
    """Everything the Lift screen shows. Cached per brand until the warehouse, the tests file or the calendar change."""
    root = Path(root).resolve()
    share = float(share) if share not in (None, "") else 0.2
    days = int(days) if days not in (None, "") else 28
    holdout = float(holdout) if holdout not in (None, "") else 0.1
    if not (0.05 <= share <= 0.5) or not (7 <= days <= 120) or not (0.05 <= holdout <= 0.5):
        raise ValueError("share 5-50%, days 7-120, holdout 5-50%")
    key = (str(root), _stamp(root), share, days, holdout, str(today))
    if key in _CACHE:
        return _CACHE[key]
    con = _con(root)
    try:
        d, src = load(root, con)
        if d.empty:
            return {"ready": False, "note": "Needs daily Meta spend and store orders. Run the sync first.", "why": WHY,
                    "factor": factor(root), "tests": []}
        aov = _aov(d)
        ne = natural_experiments(d, aov)
        reg = regression(d, aov)
        last = d.index[-1].date()
        doc = _tests_doc(root)
        tests = [read_test(t, d, root, con, last) for t in doc["tests"]]
        done = [t for t in tests if t["state"] == "finished" and (t.get("readout") or {}).get("ok") and (t["readout"].get("iroas") is not None)]
        if done:
            t = done[-1]
            best = {"method": "test", "label": f"{WHY[{'geo_holdout': 'geo', 'conversion_lift': 'lift', 'time_split': 'time_split'}[t['kind']]]['label']} {t['start']} to {t['end']}",
                    **{k: t["readout"].get(k) for k in ("iroas", "low", "high", "confidence", "factor")}}
        elif ne.get("n", 0) >= 3 and ne.get("iroas") is not None:
            best = {"method": "natural", "label": WHY["natural"]["label"], **{k: ne.get(k) for k in ("iroas", "low", "high", "confidence", "factor")}}
        elif reg.get("iroas") is not None:
            best = {"method": "regression", "label": WHY["regression"]["label"], **{k: reg.get(k) for k in ("iroas", "low", "high", "confidence", "factor")}}
        else:
            best = {"method": None, "label": "No estimate yet", "iroas": None, "low": None, "high": None, "confidence": "none", "factor": None}
        agree = None
        if ne.get("low") is not None and reg.get("low") is not None:
            agree = not (ne["high"] < reg["low"] or reg["high"] < ne["low"])
        l30 = d.tail(30)
        meta_roas_30 = float(l30.meta_value.sum() / l30.spend.sum()) if l30.spend.sum() else None
        be, target = _breakeven(root)
        f = factor(root)
        dz = design(d, reg, best.get("iroas"), root, con, share=share, days=days, holdout=holdout, today=date.fromisoformat(today) if today else None)
        res = {"ready": True, "as_of": str(last), "from": str(d.index[0].date()), "sources": src, "why": WHY,
               "estimate": {**best, "agree": agree, "meta_roas_30d": _r(meta_roas_30),
                            "label_note": "An estimate from history, not a measurement." if best["method"] in ("natural", "regression") else
                                          "Measured by a test." if best["method"] == "test" else ""},
               "natural": ne, "regression": reg, "design": dz, "tests": tests,
               "factor": f, "suggested_factor": best.get("factor"),
               "roas_view": {"meta_roas_30d": _r(meta_roas_30), "factor": f["value"], "confirmed": f["confirmed"],
                             "true_roas_30d": _r(meta_roas_30 * f["value"] if meta_roas_30 is not None else None),
                             "if_suggested": _r(meta_roas_30 * best["factor"] if meta_roas_30 is not None and best.get("factor") else None),
                             "breakeven_roas": _r(be), "target_roas": _r(target),
                             "rule": "true ROAS = Meta ROAS x factor. The factor stays 1.0 (off) until the owner confirms a measured one; "
                                     "no other screen's number changes before that."},
               "spend_daily": [{"date": str(t.date()), "spend": _r(r.spend, 0), "orders": int(r.orders), "sale": bool(r.sale)}
                               for t, r in d.tail(180).iterrows()]}
        res = json.loads(json.dumps(res, default=str))
        try:
            p = root / OUT
            p.parent.mkdir(parents=True, exist_ok=True)
            slim = {k: res[k] for k in ("as_of", "estimate", "factor", "suggested_factor")}
            slim["natural"] = {k: ne.get(k) for k in ("n", "iroas", "low", "high", "confidence", "factor", "meta_roas_normal")}
            slim["regression"] = {k: reg.get(k) for k in ("iroas", "low", "high", "baseline_share", "baseline_share_low", "baseline_share_high", "confidence")}
            slim["tests"] = [{k: t.get(k) for k in ("id", "kind", "start", "end", "state", "readout")} for t in tests]
            p.write_text(json.dumps(slim, indent=2, default=str), encoding="utf-8")
        except OSError:
            pass
        _CACHE[key] = res
        return res
    finally:
        if con is not None:
            con.close()


def measured(root: Path) -> dict:
    """What has been measured (for blindspots.py): read-out tests and the history estimate, from outputs/incrementality.json."""
    p = Path(root) / OUT
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, ValueError):
        return {}


if __name__ == "__main__":
    import sys
    r = lift(sys.argv[1])
    e = r.get("estimate") or {}
    print(json.dumps({"estimate": e, "natural": {k: r["natural"].get(k) for k in ("n", "iroas", "low", "high", "factor")},
                      "regression": {k: r["regression"].get(k) for k in ("iroas", "low", "high", "baseline_share", "adstock", "r2")}},
                     indent=2, default=str) if r.get("ready") else r.get("note"))
