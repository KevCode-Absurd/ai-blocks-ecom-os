"""The console's data: every number the screens show, computed here in Python from the brand's warehouse.

The page only draws. Reads open the warehouse read-only for the length of one call (so the daily run can write);
owner actions (approve, reject, autonomy, control mode) open it for one write and land in the decision ledger.
Cost edits go to the brand's input files with a valid_from date and are logged; profit is then rebuilt from the
files already on disk (no Meta call).

    today(root, frm, to)        KPIs, daily series, previous-period change, what waits on the owner, alerts
    profit(root, frm, to, days) one row per campaign (funnel, results, profit), Meta vs store by day, funnel totals
    costs(root)                 SKU costs (current + history), category margins, cost assumptions, edit log, and the
                                losses after the sale (post_purchase: each loss on or off, its numbers, why)
    edit_post_purchase(root, body)   switch a loss after the sale on or off, change its numbers, or take a market's defaults
    shipping(root)              the Shipping screen (core/engine/shipping.py): rates by area, courier, campaign; proposals
    actions(root)               the queue: each proposal as a card, its decision if any, the simulator's record
    settings(root)              control mode, autonomy per action, channel (secrets only as present / missing), launch defaults
    goals_info / goals_test / goals_set / goals_report   the business goal: build, test on the past, set, download
    bench_info / bench_run / bench_track / bench_rule     the regression bench: what explains ROAS, profit, revenue
"""

from __future__ import annotations

import csv
import json
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pandas as pd
import yaml

from core.engine import currency
from core.memory.read_scope import REQ as _REQ   # serve.py's read scope (read_scope below), shared with the engine

_build_lock = threading.Lock()
JOB = {"state": "idle", "started": None, "finished": None, "message": ""}


class read_scope:
    """`with api.read_scope():` around one GET. Opening the warehouse file costs about 0.1 s on a big brand, but DuckDB
    reuses a database that is already open in this process. So the first _ro() of a warehouse inside the scope also
    opens one anchor connection; every later _ro() in the same GET opens in well under a millisecond. Each caller still
    gets its own connection (results never mix). The anchors close when the scope ends, so the daily run can write."""

    def __enter__(self):
        self.outer = getattr(_REQ, "anchors", None) is not None
        if not self.outer:
            _REQ.anchors = {}
        return self

    def __exit__(self, *exc) -> None:
        if not self.outer:
            _release()


def _release(key: str | None = None) -> None:
    anchors = getattr(_REQ, "anchors", None) or {}
    for k in [key] if key else list(anchors):
        con = anchors.pop(k, None)
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
    if key is None:
        _REQ.anchors = None


def _ro(root: Path):
    from core.memory.read_scope import ro
    return ro(Path(root) / "warehouse.duckdb")


_TUNING: dict = {}   # brand -> (stamps of the three tuning files, Tuning)


def _stamp(p: Path):
    try:
        st = p.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def tuning(root: Path):
    """The brand's Tuning (core/engine/tuning.py) for a read screen, kept until one of its three YAML files changes
    (parsing them takes about 0.1 s). Read values from it; never change it. Safety switches read Tuning() directly."""
    from core.engine.tuning import Tuning
    from core.engine.workspace import AGENT_DIR
    root = Path(root)
    key = tuple(_stamp(p) for p in (AGENT_DIR / "tuning.yaml", root / "tuning.expert.yaml", root / "tuning.yaml"))
    hit = _TUNING.get(str(root.resolve()))
    if hit and hit[0] == key:
        return hit[1]
    t = Tuning(root)
    _TUNING[str(root.resolve())] = (key, t)
    return t


def _rw(root: Path):
    from core.memory.warehouse import connect, init_schema
    if getattr(_REQ, "anchors", None):   # DuckDB will not open a file for writing while this process holds it read-only
        _release(str((Path(root) / "warehouse.duckdb").resolve()))
    con = connect(Path(root) / "warehouse.duckdb")
    init_schema(con)
    return con


def _num(x, nd=2):
    try:
        if x is None or pd.isna(x):
            return None
        return round(float(x), nd)
    except (TypeError, ValueError):
        return None


def _div(a, b):
    return None if not b or a is None else float(a) / float(b)


def breakeven(root: Path) -> float | None:
    try:
        from core.sim.run import breakeven as be
        return be(Path(root))
    except BaseException:
        return None


_LOGO_FILES = (
    ("logo.svg", "image/svg+xml", True),
    ("logo.png", "image/png", True),
    ("logo.webp", "image/webp", True),
    ("logo.jpg", "image/jpeg", False),
    ("logo.jpeg", "image/jpeg", False),
    ("assets/logo.svg", "image/svg+xml", True),
    ("assets/logo.png", "image/png", True),
    ("assets/logo.webp", "image/webp", True),
)


def local_brand_logo(root: Path) -> tuple[bytes, str, bool, int] | None:
    """Return (bytes, content_type, is_transparent, mtime_sec) if the brand folder has a local logo file."""
    root = Path(root)
    for rel, mime, transparent in _LOGO_FILES:
        p = root / rel
        if p.is_file():
            try:
                st = p.stat()
                if 0 < st.st_size <= 5 * 1024 * 1024:
                    return (p.read_bytes(), mime, transparent, int(st.st_mtime))
            except OSError:
                continue
    return None


def _brand_logo_url(identity: dict, root: Path | None = None) -> tuple[str | None, bool]:
    """Use a local crisp brand mark if present, otherwise the configured logo_url or storefront icon."""
    if root is not None:
        loc = local_brand_logo(root)
        if loc is not None:
            return (f"/api/brand/logo?v={loc[3]}", loc[2])
    for key in ("logo_url", "store_domain"):
        value = identity.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        value = value.strip()
        try:
            url = urlsplit(value if "://" in value else f"https://{value}")
            if url.scheme != "https" or not url.hostname or url.username is not None:
                continue
        except ValueError:
            continue
        if key == "logo_url":
            is_svg_png = url.path.lower().endswith((".svg", ".png", ".webp"))
            return (url.geturl(), is_svg_png)
        return (urlunsplit((url.scheme, url.netloc, "/favicon.ico", "", "")), False)
    return (None, False)


def brand(root: Path) -> dict:
    from core.act.notify import load_config
    from core.engine.workspace import Workspace
    root = Path(root)
    try:
        ident = Workspace(str(root)).brain().get("identity") or {}
    except Exception:
        ident = {}
    import yaml
    ws = (yaml.safe_load((root / "workspace.yaml").read_text(encoding="utf-8")) or {}) if (root / "workspace.yaml").exists() else {}
    name = load_config(root).get("brand_name") or ident.get("brand_name") or ident.get("name") or ws.get("name") or root.name
    logo_url, logo_transparent = _brand_logo_url(ident, root)
    from core.console.founder_routes import founder_on
    from core.engine.currency import brand_currency
    from core.crm import install_mode
    identity = {"id": root.name, "name": name, "logo_url": logo_url, "logo_transparent": logo_transparent,
                "founder_mode": founder_on(root), "currency": brand_currency(root, ident),
                "install": install_mode(root.resolve().parents[1]), "demo": bool(ws.get("demo"))}
    if not (root / "warehouse.duckdb").exists():   # a new brand: the console still opens (Agent, Settings), data screens wait
        return {**identity, "breakeven_roas": None, "data_from": None, "data_to": None, "orders_to": None,
                "margin_tier": None, "no_data":"No data yet. Run the first sync: python -m core.pack sync " + root.name}
    con = _ro(root)
    try:
        last = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()[0]
        first = con.execute("SELECT min(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()[0]
        tier = con.execute("SELECT any_value(margin_mode) FROM main.orders_enriched").fetchone()[0]
        orders_to = con.execute("SELECT max(order_date) FROM main.orders_enriched").fetchone()[0]
    finally:
        con.close()
    try:
        be = breakeven(root)
    except Exception:
        be = None
    from core.connect.meta_pull import API_VERSION
    out = {**identity, "breakeven_roas": be, "data_from": str(first), "data_to": str(last), "orders_to": str(orders_to),
           "margin_tier": tier, "meta_api": API_VERSION}
    if last is None:   # the warehouse exists but no Meta days are in it yet
        out.update(data_from=None, data_to=None, no_data="No Meta days in the warehouse yet. Pull the history, then sync: "
                                                         "python -m core.pack pull " + root.name + " --account act_<id>")
    return out


# ------------------------------------------------------------------ the profit model (shared by today and profit)

def _window(con, frm: str | None, to: str | None) -> tuple[str, str]:
    last = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()[0]
    to = to or str(last)
    frm = frm or str(pd.Timestamp(to) - pd.Timedelta(days=29))[:10]
    return frm, to


def _gp_ratio_from_rows(rows: list[tuple[str, float, float]]) -> tuple[pd.Series, float | None]:
    if not rows:
        return pd.Series(dtype=float), None
    d = pd.DataFrame(rows, columns=["date", "revenue", "gross_profit"])
    for c in ("revenue", "gross_profit"):
        d[c] = pd.to_numeric(d[c], errors="coerce").fillna(0.0).astype(float)
    if d.empty or not d.revenue.sum():
        return pd.Series(dtype=float), None
    win = float(d.gross_profit.sum() / d.revenue.sum())
    r = (d.gross_profit / d.revenue).where(d.revenue > 0)
    w = (d.revenue / (d.revenue + d.revenue.mean())).fillna(0)
    return pd.Series((w * r.fillna(win) + (1 - w) * win).values, index=d.date), win


def _gp_ratio(con, frm: str, to: str) -> tuple[pd.Series, float | None]:
    """Store gross profit per rupee of sales, by day, and over the window. Meta-credited revenue is turned into gross
    profit with the margin of what the store actually sold that day (costs as they stood that day)."""
    import duckdb
    try:
        d = con.execute("SELECT date, revenue, gross_profit FROM safe.orders_daily WHERE date BETWEEN ? AND ?", [frm, to]).df()
    except duckdb.CatalogException:
        return pd.Series(dtype=float), None
    for c in ("revenue", "gross_profit"):
        d[c] = pd.to_numeric(d[c], errors="coerce").fillna(0.0).astype(float)
    if d.empty or not d.revenue.sum():
        return pd.Series(dtype=float), None
    win = float(d.gross_profit.sum() / d.revenue.sum())
    d["date"] = pd.to_datetime(d.date).dt.strftime("%Y-%m-%d")
    r = (d.gross_profit / d.revenue).where(d.revenue > 0)
    # a day with one or two orders swings wildly: blend each day toward the window ratio by its sales weight
    w = (d.revenue / (d.revenue + d.revenue.mean())).fillna(0)
    return pd.Series((w * r.fillna(win) + (1 - w) * win).values, index=d.date), win


def _days_filter(days: str) -> str:
    return {"sale": " AND is_promo_day", "nonsale": " AND NOT is_promo_day"}.get(days or "all", "")


def _with_gp(df: pd.DataFrame, ratio: pd.Series, win: float | None) -> pd.DataFrame:
    df = df.copy()
    df["date"] = pd.to_datetime(df.date).dt.strftime("%Y-%m-%d")
    df["gp_rate"] = df.date.map(ratio).fillna(win if win is not None else float("nan"))
    df["gross_profit"] = df.purchase_value * df.gp_rate
    return df


def today(root: Path, frm: str | None = None, to: str | None = None) -> dict:
    root = Path(root)
    today_str = date.today().isoformat()
    con = _ro(root)
    try:
        last_wh = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()[0]
        last_wh_str = str(last_wh)[:10] if last_wh is not None else None
        frm, to = _window(con, frm, to)
        n = (pd.Timestamp(to) - pd.Timestamp(frm)).days + 1
        pfrm, pto = str(pd.Timestamp(frm) - pd.Timedelta(days=n))[:10], str(pd.Timestamp(frm) - pd.Timedelta(days=1))[:10]
        opt_cols = ("reach", "landing_page_views", "add_to_cart", "initiate_checkout", "video_3s_plays", "thruplays")
        try:
            avail = {str(r[0]).lower() for r in con.execute("DESCRIBE main.meta_daily_insights").fetchall()}
        except Exception:
            avail = set()
        extra = "".join(f", {c}" for c in opt_cols if c in avail)
        q = (f"SELECT date, spend, purchase_value, purchases, impressions, link_clicks, is_promo_day{extra} "
             "FROM main.meta_daily_insights WHERE level='account' AND date BETWEEN ? AND ? ORDER BY date")
        cur, prev = con.execute(q, [frm, to]).df(), con.execute(q, [pfrm, pto]).df()
        num_cols = ("spend", "purchase_value", "purchases", "impressions", "link_clicks", *opt_cols)
        for df in (cur, prev):
            for c in num_cols:
                df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0) if c in df.columns else 0.0
        import duckdb
        try:
            ord_rows = con.execute(
                "SELECT date, sum(revenue), sum(gross_profit), sum(orders) "
                "FROM safe.orders_daily WHERE date BETWEEN ? AND ? GROUP BY date",
                [pfrm, to],
            ).fetchall()
        except duckdb.CatalogException:
            ord_rows = []
        c_rev = c_gp = c_ord = 0.0
        p_rev = p_gp = p_ord = 0.0
        c_any = p_any = False
        sday: dict[str, tuple[object, object]] = {}
        cur_gp_rows: list[tuple[str, float, float]] = []
        prev_gp_rows: list[tuple[str, float, float]] = []
        for row in ord_rows:
            ds = str(row[0])[:10]
            rv, gp, od = row[1], row[2], row[3]
            if frm <= ds <= to:
                sday[ds] = (rv, od)
                cur_gp_rows.append((ds, float(rv or 0.0), float(gp or 0.0)))
                if rv is not None:
                    c_rev += float(rv)
                    c_any = True
                if gp is not None:
                    c_gp += float(gp)
                if od is not None:
                    c_ord += float(od)
            elif pfrm <= ds <= pto:
                prev_gp_rows.append((ds, float(rv or 0.0), float(gp or 0.0)))
                if rv is not None:
                    p_rev += float(rv)
                    p_any = True
                if gp is not None:
                    p_gp += float(gp)
                if od is not None:
                    p_ord += float(od)
        r1, w1 = _gp_ratio_from_rows(cur_gp_rows)
        w_fallback = w1
        if w_fallback is None and last_wh_str:
            _, w_fallback = _gp_ratio(con, str(pd.Timestamp(last_wh_str) - pd.Timedelta(days=29))[:10], last_wh_str)
        r0, w0 = _gp_ratio_from_rows(prev_gp_rows)
        store = (c_rev, c_gp, c_ord) if c_any else (None, None, None)
        store0 = (p_rev, p_gp, p_ord) if p_any else (None, None, None)
    finally:
        con.close()

    from core.console import numbers_engine as _ne
    today_only = bool(str(frm)[:10] == today_str and str(to)[:10] == today_str)
    includes_today, snap_obj, snap_info = _ne.live_snapshot(root, frm, to, today_str=today_str)
    today_live_as_of = snap_obj.get("as_of") if isinstance(snap_obj, dict) else None
    today_live_fresh = bool(snap_obj)
    today_live_state = snap_info.get("state") if isinstance(snap_info, dict) else None
    today_live_message = snap_info.get("message") if isinstance(snap_info, dict) else None

    st_rev, st_gp, st_ord = (store[0], store[1], store[2]) if store else (None, None, None)
    if includes_today and isinstance(snap_obj, dict):
        cur = _ne.overlay_meta_account(cur, snap_obj, today_str, extra_cols=tuple(opt_cols))
        ls = snap_obj.get("store")
        if isinstance(ls, dict) and ls.get("revenue") is not None:
            l_rev = float(ls.get("revenue") or 0.0)
            l_ord = float(ls.get("orders") or 0.0)
            wh_rev, wh_ord = sday.get(today_str, (0.0, 0.0))
            wh_rev, wh_ord = float(wh_rev or 0.0), float(wh_ord or 0.0)
            if (today_str not in sday) or (l_rev > wh_rev) or (l_ord > wh_ord):
                st_rev = float(st_rev or 0.0) - wh_rev + l_rev
                st_ord = float(st_ord or 0.0) - wh_ord + l_ord
                if w_fallback is not None:
                    st_gp = float(st_gp or 0.0) + ((l_rev - wh_rev) * float(w_fallback))
                sday[today_str] = (l_rev, l_ord)

    cur, prev = _with_gp(cur, r1, w_fallback), _with_gp(prev, r0, w0 if w0 is not None else w_fallback)
    be = breakeven(root)

    def kpis(df):
        if df.empty:
            return {"spend": None, "revenue": None, "roas": None, "purchases": None,
                    "cpa": None, "gross_profit": None, "profit_after_ads": None, "profit_roas": None,
                    "cpm": None, "cpc": None, "aov": None, "impressions": None, "reach": None,
                    "frequency": None, "link_clicks": None, "ctr": None, "lpv": None,
                    "cost_per_lpv": None, "atc": None, "cost_per_atc": None, "ic": None,
                    "cvr": None, "lpv_cvr": None, "ad_aov": None, "thumbstop_rate": None, "hook_hold_rate": None}
        s, v, p = df.spend.sum(), df.purchase_value.sum(), df.purchases.sum()
        gp_known = df.gross_profit.notna().any()
        gp = df.gross_profit.sum() if gp_known else None
        imp, clicks = df.impressions.sum(), df.link_clicks.sum()
        reach = df.reach.sum()
        lpv, atc, ic = df.landing_page_views.sum(), df.add_to_cart.sum(), df.initiate_checkout.sum()
        v3s, thru = df.video_3s_plays.sum(), df.thruplays.sum()
        return {"spend": _num(s, 0), "revenue": _num(v, 0), "roas": _num(_div(v, s)), "purchases": _num(p, 0),
                "cpa": _num(_div(s, p), 0), "gross_profit": _num(gp, 0) if gp_known else None,
                "profit_after_ads": _num(gp - s, 0) if gp_known else None,
                "profit_roas": _num(_div(gp, s)) if gp_known else None, "cpm": _num(_div(s * 1000, imp), 0),
                "cpc": _num(_div(s, clicks), 1), "aov": _num(_div(v, p), 0),
                "impressions": _num(imp, 0), "reach": _num(reach, 0) if reach > 0 else None,
                "frequency": _num(_div(imp, reach), 2), "link_clicks": _num(clicks, 0),
                "ctr": _num(_div(clicks * 100, imp), 2), "lpv": _num(lpv, 0) if lpv > 0 else None,
                "cost_per_lpv": _num(_div(s, lpv), 0), "atc": _num(atc, 0) if atc > 0 else None,
                "cost_per_atc": _num(_div(s, atc), 0), "ic": _num(ic, 0) if ic > 0 else None,
                "cvr": _num(_div(p * 100, clicks), 2), "lpv_cvr": _num(_div(p * 100, lpv), 2),
                "ad_aov": _num(_div(v, p), 0),
                "thumbstop_rate": _num(_div(v3s * 100, imp), 2) if v3s > 0 else None,
                "hook_hold_rate": _num(_div(thru * 100, v3s), 2) if thru > 0 else None}

    k, kp = kpis(cur), kpis(prev)
    change = {key: (_num((k[key] - kp[key]) / abs(kp[key]), 3) if k[key] is not None and kp[key] else None) for key in k}
    series = [{"date": r.date, "spend": _num(r.spend, 0), "revenue": _num(r.purchase_value, 0),
               "gross_profit": _num(r.gross_profit, 0), "roas": _num(_div(r.purchase_value, r.spend)), "purchases": _num(r.purchases, 0),
               "store_revenue": _num((sday.get(str(r.date)[:10]) or (None, None))[0], 0),
               "store_orders": _num((sday.get(str(r.date)[:10]) or (None, None))[1], 0), "sale_day": bool(r.is_promo_day)}
              for r in cur.itertuples()]

    def _chg(a, b):
        return _num((a - b) / abs(b), 3) if a is not None and b else None
    st = {"revenue": _num(st_rev, 0), "gross_profit": _num(st_gp, 0), "orders": _num(st_ord, 0),
          "mer": _num(_div(st_rev, k["spend"])) if st_rev is not None else None}
    st0 = {"revenue": _num(store0[0], 0), "gross_profit": _num(store0[1], 0), "orders": _num(store0[2], 0),
           "mer": _num(_div(store0[0], kp["spend"])) if store0[0] is not None else None}
    st["aov"], st0["aov"] = _num(_div(st["revenue"] or 0, st["orders"]), 0), _num(_div(st0["revenue"] or 0, st0["orders"]), 0)
    st["change"] = {key: _chg(st[key], st0[key]) for key in ("revenue", "gross_profit", "orders", "mer", "aov")}
    act = actions(root)
    waiting = [a for a in act["items"] if a["status"] == "waiting"]
    alerts = []
    if k["roas"] is not None and be and k["roas"] < be and not today_only:
        alerts.append({"level": "warn", "text": f"ROAS {k['roas']}× is under break-even {be}×"})
    if len(cur) >= 7:
        last7 = cur.tail(7)
        r7 = _div(last7.purchase_value.sum(), last7.spend.sum())
        if r7 is not None and k["roas"] and r7 < 0.6 * k["roas"]:
            alerts.append({"level": "warn", "text": f"Last 7 days ROAS {r7:.2f}×, well under the period's {k['roas']}×"})
    overdue = [a for a in waiting if (a.get("days_overdue") or 0) > 0]
    if overdue:
        alerts.append({"level": "warn", "text": f"{len(overdue)} proposal(s) overdue"})
    return {"from": frm, "to": to, "prev_from": pfrm, "prev_to": pto, "breakeven_roas": be, "kpis": k, "previous": kp,
            "change": change, "series": series,
            "store": st,
            "includes_today": includes_today, "today_only": today_only, "today_live_fresh": today_live_fresh,
            "today_live_as_of": today_live_as_of, "today_live_state": today_live_state, "today_live_message": today_live_message,
            "data_to": last_wh_str,
            "waiting": len(waiting), "waiting_gp_at_stake": _num(sum(a.get("gp_at_stake") or 0 for a in waiting), 0),
            "alerts": alerts}


def profit(root: Path, frm: str | None = None, to: str | None = None, days: str = "all") -> dict:
    root = Path(root)
    today_str = str(pd.Timestamp.today().date())
    con = _ro(root)
    try:
        last_wh = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()[0]
        last_wh_str = str(last_wh)[:10] if last_wh else None
        frm, to = _window(con, frm, to)
        f = _days_filter(days)
        d = con.execute(f"""SELECT date, entity_id AS campaign_id, entity_name AS campaign, spend, impressions, reach, link_clicks,
                landing_page_views, add_to_cart, initiate_checkout, purchases, purchase_value, is_promo_day
            FROM main.meta_daily_insights WHERE level='campaign' AND date BETWEEN ? AND ?{f}""", [frm, to]).df()
        acct = con.execute(f"""SELECT date, spend, impressions, reach, link_clicks,
                landing_page_views, add_to_cart, initiate_checkout, purchases, purchase_value, is_promo_day
            FROM main.meta_daily_insights
            WHERE level='account' AND date BETWEEN ? AND ?{f} ORDER BY date""", [frm, to]).df()
        import duckdb
        try:
            store = con.execute(f"""SELECT date, revenue, gross_profit, orders FROM safe.orders_daily
                WHERE date BETWEEN ? AND ?{f} ORDER BY date""", [frm, to]).df()
        except duckdb.CatalogException:
            store = pd.DataFrame(columns=["date", "revenue", "gross_profit", "orders"])
        for c in ("revenue", "gross_profit", "orders"):
            store[c] = pd.to_numeric(store[c], errors="coerce").fillna(0.0).astype(float)
        acct_num_cols = ("spend", "impressions", "reach", "link_clicks", "landing_page_views",
                         "add_to_cart", "initiate_checkout", "purchases", "purchase_value")
        for c in acct_num_cols:
            acct[c] = pd.to_numeric(acct[c], errors="coerce").fillna(0.0).astype(float)
        ratio, win = _gp_ratio(con, frm, to)
        w_fallback = win
        if w_fallback is None and last_wh_str:
            _, w_fallback = _gp_ratio(con, str(pd.Timestamp(last_wh_str) - pd.Timedelta(days=29))[:10], last_wh_str)
        try:
            row_tier = con.execute("SELECT any_value(margin_mode) FROM main.orders_enriched").fetchone()
            tier = row_tier[0] if row_tier else None
        except duckdb.CatalogException:
            tier = None
    finally:
        con.close()
    num = ["spend", "impressions", "reach", "link_clicks", "landing_page_views", "add_to_cart", "initiate_checkout", "purchases",
           "purchase_value"]
    for c in num:
        d[c] = pd.to_numeric(d[c], errors="coerce").fillna(0.0)
    # Keep Today 1-to-1 with Overview & live_today.json through the shared canonical numbers engine
    from core.console import numbers_engine as _ne
    includes_today, snap_obj, _ = _ne.live_snapshot(root, frm, to, today_str=today_str) if days != "promo" else (False, None, {})
    if includes_today and isinstance(snap_obj, dict):
        acct = _ne.overlay_meta_account(acct, snap_obj, today_str, extra_cols=("purchases", "impressions", "link_clicks"))
        d = _ne.overlay_meta_campaigns(d, snap_obj, today_str)
        store = _ne.overlay_store_daily(store, snap_obj, today_str, w_fallback)
    be = breakeven(root)
    d = _with_gp(d, ratio, w_fallback)
    # Totals follow the account row, the same one Overview reads. Where the account is ahead of its campaign rows on a
    # day, the rest goes into the totals only (no fake campaign card). Two ways that happens: a partial sync or midnight
    # rollover (no campaign rows yet), and today's live read, which lists only campaigns still live, so a campaign
    # paused after spending today is in the account total but not in the list.
    d_tot = d
    if not acct.empty:
        a = acct.copy()
        a["date"] = pd.to_datetime(a["date"]).dt.strftime("%Y-%m-%d")
        for col in num:
            if col not in a.columns:
                a[col] = 0.0
        rest = a.groupby("date")[list(num)].sum()
        if not d.empty:
            camp = d.groupby("date")[list(num)].sum().reindex(rest.index).fillna(0.0)
            rest = (rest - camp).clip(lower=0.0)
        rest = rest[(rest["spend"] > 0.005) | (rest["purchase_value"] > 0.005) | (rest["purchases"] > 0.005)]
        if not rest.empty:
            promo = (a.groupby("date")["is_promo_day"].max() if "is_promo_day" in a.columns
                     else pd.Series(False, index=rest.index))
            rest = rest.reset_index()
            rest["is_promo_day"] = rest["date"].map(promo).fillna(False).astype(bool)
            d_tot = pd.concat([d, _with_gp(rest, ratio, w_fallback)], ignore_index=True)
    g = d.groupby("campaign_id").agg(campaign=("campaign", "last"), first=("date", "min"), last=("date", "max"),
                                    gross_profit=("gross_profit", "sum"), **{c: (c, "sum") for c in num})
    g = g[g.spend > 0].sort_values("spend", ascending=False)
    # each campaign's own days, for the day strip on Today and the Profit table (profit after ads = gross profit - spend)
    dd = d.groupby(["campaign_id", "date"]).agg(spend=("spend", "sum"), gp=("gross_profit", "sum")).reset_index()
    daily = {cid: [{"date": r.date, "spend": _num(r.spend, 0), "profit": _num(r.gp - r.spend, 0)} for r in grp.sort_values("date").itertuples()]
             for cid, grp in dd.groupby("campaign_id")}
    rows = []
    for cid, r in g.iterrows():
        gp = r.gross_profit
        rows.append({"campaign_id": cid, "campaign": r.campaign, "first_day": r["first"], "last_day": r["last"],
                     "live": r["last"] == to,
                     "spend": _num(r.spend, 0), "impressions": _num(r.impressions, 0), "reach": _num(r.reach, 0),
                     "cpm": _num(_div(r.spend * 1000, r.impressions), 0), "ctr": _num(_div(r.link_clicks, r.impressions), 4),
                     "cpc": _num(_div(r.spend, r.link_clicks), 1), "lpv": _num(r.landing_page_views, 0),
                     "cost_per_lpv": _num(_div(r.spend, r.landing_page_views), 1),
                     "add_to_cart": _num(r.add_to_cart, 0), "cost_per_atc": _num(_div(r.spend, r.add_to_cart), 0),
                     "atc_to_purchase": _num(_div(r.purchases, r.add_to_cart), 3),
                     "purchases": _num(r.purchases, 0), "cpa": _num(_div(r.spend, r.purchases), 0),
                     "revenue": _num(r.purchase_value, 0), "roas": _num(_div(r.purchase_value, r.spend)),
                     "gross_profit": _num(gp, 0), "profit_after_ads": _num(gp - r.spend, 0),
                     "profit_roas": _num(_div(gp, r.spend)),
                     "verdict": ("profit" if gp - r.spend > 0 else "loss"), "daily": daily.get(cid, [])})
    tot = {c: _num(d_tot[c].sum(), 0) for c in num}
    tot_gp = float(d_tot.gross_profit.sum())
    meta_vs_store = []
    st = store.assign(date=pd.to_datetime(store.date).dt.strftime("%Y-%m-%d")).set_index("date")
    for r in acct.itertuples():
        k = pd.Timestamp(r.date).strftime("%Y-%m-%d")
        meta_vs_store.append({"date": k, "meta_revenue": _num(r.purchase_value, 0),
                              "store_revenue": _num(st.revenue.get(k, 0), 0), "spend": _num(r.spend, 0),
                              "meta_purchases": _num(getattr(r, "purchases", 0), 0),
                              "store_orders": _num(st.orders.get(k, 0), 0) if "orders" in st.columns else None})
    funnel = [{"step": "Impressions", "value": tot["impressions"]}, {"step": "Link clicks", "value": tot["link_clicks"]},
              {"step": "Landing views", "value": tot["landing_page_views"]}, {"step": "Add to cart", "value": tot["add_to_cart"]},
              {"step": "Checkout", "value": tot["initiate_checkout"]}, {"step": "Purchase", "value": tot["purchases"]}]
    return {"from": frm, "to": to, "days": days, "breakeven_roas": be, "margin_tier": tier, "gp_rate": _num(w_fallback, 4),
            "how": f"Gross profit = Meta-credited revenue × the store's profit per {currency.unit_word()} of sales on the same days "
                   "(costs as they stood each day).",
            "totals": {**tot, "roas": _num(_div(tot["purchase_value"], tot["spend"])), "gross_profit": _num(tot_gp, 0),
                       "profit_after_ads": _num(tot_gp - (tot["spend"] or 0), 0), "profit_roas": _num(_div(tot_gp, tot["spend"])),
                       "store_revenue": _num(store.revenue.sum(), 0), "store_orders": _num(store.orders.sum(), 0),
                       "mer": _num(_div(store.revenue.sum(), tot["spend"]))},
            "campaigns": rows, "meta_vs_store": meta_vs_store, "funnel": funnel}


# ------------------------------------------------------------------ costs: edits apply from a date, every edit logged

def _read_csv(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with open(p, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _write_csv(p: Path, rows: list[dict], fields: list[str]) -> None:
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def _log_path(root: Path) -> Path:
    return Path(root) / "inputs" / "cost_edits.jsonl"


def costs(root: Path, q: str = "", limit: int = 400) -> dict:
    root = Path(root)
    inp = root / "inputs"
    sku = _read_csv(inp / "sku_cogs.csv")
    by: dict[str, list[dict]] = {}
    for r in sku:
        by.setdefault(r["sku"].strip().upper(), []).append(r)
    items = []
    for k, rs in by.items():
        rs = sorted(rs, key=lambda r: r.get("valid_from") or "")
        cur = rs[-1]
        title = next((r.get("product_title") for r in rs if r.get("product_title")), "")
        if q and q.lower() not in (k + " " + title).lower():
            continue
        items.append({"sku": k, "title": title, "group": next((r.get("product_group") for r in rs if r.get("product_group")), ""),
                      "type": next((r.get("product_type") for r in rs if r.get("product_type")), ""),
                      "unit_cost": _num(cur.get("unit_cogs"), 2), "from": cur.get("valid_from") or "",
                      "history": [{"from": r.get("valid_from") or "", "unit_cost": _num(r.get("unit_cogs"), 2)} for r in rs],
                      "units_sold": _num(next((r.get("units_sold") for r in rs if r.get("units_sold")), None), 0),
                      "revenue": _num(next((r.get("revenue") for r in rs if r.get("revenue")), None), 0)})
    items.sort(key=lambda x: -(x["revenue"] or 0))
    ca = _read_csv(inp / "cost_assumptions.csv")
    cur_ca = _current_assumptions(ca)
    log = [json.loads(x) for x in _log_path(root).read_text(encoding="utf-8").splitlines()] if _log_path(root).exists() else []
    from core.engine import post_purchase as pp
    pp_keys = set(pp.FIELDS) | set(pp.SWITCHES)
    return {"skus": items[:limit], "sku_count": len(by), "margins": [{**r, "gross_margin_pct": _num(r.get("gross_margin_pct"), 1)}
                                                                      for r in _read_csv(inp / "category_margins.csv")],
            "assumptions": [a for a in cur_ca.values() if a["key"] not in pp_keys], "log": log[-50:][::-1], "rebuild": JOB,
            "post_purchase": post_purchase_view(root, ca, cur_ca)}


def _market(root: Path) -> str | None:
    root = Path(root)
    try:
        m = (json.loads((root / "brand_brain.json").read_text(encoding="utf-8")).get("identity") or {}).get("market")
    except (OSError, ValueError):
        m = None
    if not m and (root / "workspace.yaml").exists():
        m = (yaml.safe_load((root / "workspace.yaml").read_text(encoding="utf-8")) or {}).get("market")
    return m


def cod_share_pct(root: Path) -> float | None:
    """The store's share of cash-on-delivery orders: its monthly report's cod_share_pct, else the order lines' payment
    mode. None when nothing says (payment mode unknown)."""
    root = Path(root)
    sm = root / "inputs" / "store_monthly.csv"
    if sm.exists():
        m = pd.read_csv(sm)
        if "cod_share_pct" in m and pd.to_numeric(m.cod_share_pct, errors="coerce").notna().any():
            return float(pd.to_numeric(m.cod_share_pct, errors="coerce").tail(12).mean())
    ol = root / "inputs" / "order_lines.csv"
    if ol.exists():
        pm = pd.read_csv(ol, usecols=lambda c: c in ("order_id", "payment_mode"), dtype=str)
        if "payment_mode" in pm:
            o = pm.drop_duplicates("order_id") if "order_id" in pm else pm
            v = o.payment_mode.fillna("").str.strip().str.lower()
            known = v[~v.isin(["", "unknown", "nan", "none"])]
            if len(known):
                return round(100 * float(known.str.contains("cod|cash").mean()), 1)
    return None


def post_purchase_view(root: Path, rows: list[dict], cur: dict) -> dict:
    """The "Losses after the sale" card: each loss, on or off, with its numbers, a why, and the market's defaults."""
    from core.engine import post_purchase as pp
    latest = {}
    for r in sorted(rows, key=lambda r: r.get("valid_from") or ""):
        latest[r["key"]] = r.get("value")
    on = pp.state(latest)
    market = _market(root)
    share = cod_share_pct(root)
    sug = pp.market_defaults(market, share)
    out = []
    for x in pp.LOSSES:
        fields = []
        for k in x["fields"]:
            f = pp.FIELDS[k]
            c = cur.get(k) or {}
            fields.append({"key": k, "label": f["label"], "unit": f["unit"], "min": f["min"], "max": f["max"], "step": f["step"],
                           "value": c.get("value"), "set": k in cur, "basis": c.get("basis") or f["basis"],
                           "from": c.get("from") or "", "history": c.get("history") or [], "optional": bool(f.get("optional"))})
        out.append({"id": x["id"], "label": x["label"], "short": x["short"], "applies": x["applies"], "why": x["why"],
                    "on": on[x["id"]], "switch_set": x["switch"] in latest, "suggested": sug[x["id"]], "fields": fields})
    return {"market": market, "cod_share_pct": share, "losses": out, "has_switches": pp.has_switches(latest),
            "words": pp.words(latest), "markets": list(pp.MARKETS)}


def edit_post_purchase(root: Path, body: dict, by: str) -> dict:
    """{loss, on} switches one loss on or off for every day (a switch is about whether the brand has this loss at all);
    {loss, values: {key: number}, from?, why?} changes its numbers from today (or restates from a date, with a reason);
    {defaults: market} takes that market's switches and fills any number an on loss needs. Logged, then profit rebuilt."""
    from core.engine import post_purchase as pp
    root = Path(root)
    if not isinstance(body, dict):
        raise ValueError("send {loss, on} or {loss, values} or {defaults: market}")
    p = root / "inputs" / "cost_assumptions.csv"
    rows = _read_csv(p)
    fields = list(rows[0].keys()) if rows else ["key", "value", "unit", "basis"]
    for f in ("unit", "basis"):
        if f not in fields:
            fields.append(f)
    latest = {}
    for r in sorted(rows, key=lambda r: r.get("valid_from") or ""):
        latest[r["key"]] = r.get("value")
    from core.engine.currency import brand_currency
    unit = brand_currency(root)
    changed = []

    def set_switch(loss: str, on: bool, why_text: str):
        x = pp.BY_ID[loss]
        nonlocal rows
        old = pp.state(latest)[loss]
        rows = [r for r in rows if r["key"] != x["switch"]]
        rows.append({"key": x["switch"], "value": "1" if on else "0", "unit": "on/off", "basis": why_text,
                     **({"valid_from": ""} if "valid_from" in fields else {})})
        latest[x["switch"]] = "1" if on else "0"
        if on:   # a loss switched on needs its numbers: the market's default for any the file lacks
            grp = "india" if str(_market(root) or "india").startswith("india") else "global"
            for k in x["fields"]:
                f = pp.FIELDS[k]
                if k not in latest and f.get("default"):
                    rows.append({"key": k, "value": str(f["default"][grp]), "basis": f["basis"],
                                 "unit": {"%": "%", "money": unit, "yes_no": "yes/no"}[f["unit"]],
                                 **({"valid_from": ""} if "valid_from" in fields else {})})
                    latest[k] = str(f["default"][grp])
        changed.append({"what": "loss_switch", "key": loss, "old": old, "new": on})

    if body.get("defaults"):
        market = str(body["defaults"])
        if market not in pp.MARKETS:
            raise ValueError(f"defaults: one of {', '.join(pp.MARKETS)}")
        want = pp.market_defaults(market, cod_share_pct(root))
        for loss, on in want.items():
            set_switch(loss, on, f"Default for {market}, set in the console by {by}")
    elif body.get("loss") is not None:
        loss = str(body["loss"])
        if loss not in pp.BY_ID:
            raise ValueError(f"unknown loss {loss!r}: one of {', '.join(pp.BY_ID)}")
        if "on" in body:
            set_switch(loss, bool(body["on"]), f"{'On' if body['on'] else 'Off'}: set in the console by {by}")
        vals = body.get("values") or {}
        if not isinstance(vals, dict):
            raise ValueError("values must be an object {key: number}")
        if vals:
            day = (body.get("from") or str(date.today()))[:10]
            restate = day < str(date.today())
            why = str(body.get("why") or "")
            if restate and not why.strip():
                raise ValueError("restating history needs a reason")
            if "valid_from" not in fields:
                fields.append("valid_from")
            for k, v in vals.items():
                if k not in pp.BY_ID[loss]["fields"]:
                    raise ValueError(f"{k} is not one of {loss}'s numbers")
                f = pp.FIELDS[k]
                v = float(v)
                if v < f["min"] or v > max(f["max"], 10 * f["max"]):
                    raise ValueError(f"{k}: {v:g} is out of range")
                old = latest.get(k)
                rows = [r for r in rows if not (r["key"] == k and (r.get("valid_from") or "") == day)]
                rows.append({"key": k, "value": f"{v:g}", "unit": {"%": "%", "money": unit, "yes_no": "yes/no"}[f["unit"]],
                             "basis": f"Edited in the console by {by}", "valid_from": day})
                latest[k] = f"{v:g}"
                changed.append({"what": "assumption", "key": k, "old": _num(old), "new": v, "from": day, "restate": restate, "why": why})
    else:
        raise ValueError("send {loss, on} or {loss, values} or {defaults: market}")
    if not changed:
        return {"ok": True, "changed": 0}
    p.parent.mkdir(parents=True, exist_ok=True)
    _write_csv(p, rows, fields)
    for c in changed:
        _log(root, {"by": by, **c})
    out = rebuild(root) if (root / "warehouse.duckdb").exists() else {"ok": True}
    return {**out, "changed": len(changed), "post_purchase": post_purchase_view(root, rows, _current_assumptions(rows))}


def shipping(root: Path) -> dict:
    """GET /api/shipping: the Shipping screen (core/engine/shipping.py). Without shipping data, the empty state."""
    from core.engine import shipping as sh
    root = Path(root)
    r = sh.analyse(root, breakeven=breakeven(root))
    r["source"] = sh.source(root)
    if r.get("proposals"):
        st = r["proposals"].get("store") or {}
        st["has_csv"] = bool(st.pop("csv", ""))
    return r


def shipping_cod_csv(root: Path) -> tuple[bytes, str, str]:
    from core.engine import shipping as sh
    r = sh.analyse(Path(root), breakeven=breakeven(Path(root)))
    csv_text = (((r.get("proposals") or {}).get("store") or {}).get("csv") or "pincode,cod_orders,rto,rto_rate\n")
    return csv_text.encode("utf-8"), "text/csv", f"{Path(root).name}_cod_off_pincodes.csv"


def _current_assumptions(ca: list[dict]) -> dict[str, dict]:
    cur_ca: dict[str, dict] = {}
    for r in sorted(ca, key=lambda r: r.get("valid_from") or ""):
        cur_ca[r["key"]] = {"key": r["key"], "value": _num(r["value"], 2), "unit": r.get("unit", ""), "basis": r.get("basis", ""),
                            "from": r.get("valid_from") or "",
                            "history": cur_ca.get(r["key"], {}).get("history", []) + [{"from": r.get("valid_from") or "", "value": _num(r["value"], 2)}]}
    return cur_ca


def _log(root: Path, entry: dict) -> None:
    with open(_log_path(root), "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), **entry}, ensure_ascii=False) + "\n")


def edit_sku_cost(root: Path, sku: str, unit_cost: float, by: str, valid_from: str | None = None, why: str = "") -> dict:
    """A new cost row from `valid_from` (today unless restating history, which needs a reason). Past orders keep the
    cost they had before that day."""
    root = Path(root)
    p = root / "inputs" / "sku_cogs.csv"
    rows = _read_csv(p)
    fields = list(rows[0].keys()) if rows else ["sku", "unit_cogs", "valid_from"]
    fields += [f for f in ("valid_from", "cogs_source") if f not in fields]
    mine = [r for r in rows if r["sku"].strip().upper() == sku.strip().upper()]
    if not mine:
        raise ValueError(f"unknown SKU {sku}")
    day = (valid_from or str(date.today()))[:10]
    restate = day < str(date.today())
    if restate and not why.strip():
        raise ValueError("restating history needs a reason")
    old = sorted(mine, key=lambda r: r.get("valid_from") or "")[-1]
    new = {**old, "unit_cogs": str(float(unit_cost)), "valid_from": day, "cogs_source": "console"}
    rows = [r for r in rows if not (r["sku"].strip().upper() == sku.strip().upper() and (r.get("valid_from") or "") == day)] + [new]
    _write_csv(p, rows, fields)
    _log(root, {"by": by, "what": "sku_cost", "sku": sku, "old": _num(old.get("unit_cogs")), "new": float(unit_cost),
                "from": day, "restate": restate, "why": why})
    return rebuild(root)


def edit_assumption(root: Path, key: str, value: float, by: str, valid_from: str | None = None, why: str = "") -> dict:
    root = Path(root)
    p = root / "inputs" / "cost_assumptions.csv"
    rows = _read_csv(p)
    if key not in {r["key"] for r in rows}:
        raise ValueError(f"unknown cost {key}")
    fields = list(rows[0].keys()) + (["valid_from"] if "valid_from" not in rows[0] else [])
    day = (valid_from or str(date.today()))[:10]
    restate = day < str(date.today())
    if restate and not why.strip():
        raise ValueError("restating history needs a reason")
    old = sorted([r for r in rows if r["key"] == key], key=lambda r: r.get("valid_from") or "")[-1]
    rows = [r for r in rows if not (r["key"] == key and (r.get("valid_from") or "") == day)]
    rows.append({**old, "value": str(value), "valid_from": day, "basis": f"Edited in the console by {by}"})
    _write_csv(p, rows, fields)
    _log(root, {"by": by, "what": "assumption", "key": key, "old": _num(old.get("value")), "new": float(value),
                "from": day, "restate": restate, "why": why})
    return rebuild(root)


def rebuild(root: Path) -> dict:
    """Reload costs and orders into the warehouse and recompute profit, from the files on disk (no Meta call)."""
    def run():
        with _build_lock:
            JOB.update(state="running", started=datetime.now().isoformat(timespec="seconds"), finished=None, message="")
            try:
                from core.connect.sync import sync
                sync(Path(root), no_fetch=True)
                JOB.update(state="done", message="Profit recomputed with the new costs.")
            except Exception as e:
                JOB.update(state="failed", message=f"{type(e).__name__}: {str(e)[:200]}")
            JOB["finished"] = datetime.now().isoformat(timespec="seconds")
    threading.Thread(target=run, daemon=True).start()
    return {"ok": True, "rebuild": "started"}


# ------------------------------------------------------------------ actions

def _tickets(root: Path) -> dict:
    p = Path(root) / "outputs" / "act" / "tickets.json"
    tk = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    tk = tk.get("tickets", tk) if isinstance(tk, dict) else tk
    return {t["ticket_id"]: t for t in tk}


def actions(root: Path) -> dict:
    from core.act import notify
    root = Path(root)
    run_p = root / "outputs" / "act" / "daily_run.json"
    run = json.loads(run_p.read_text(encoding="utf-8")) if run_p.exists() else {}
    tk = _tickets(root)
    con = _ro(root)
    try:
        run_tickets = run.get("tickets", [])
        dec_map: dict[str, str] = {}
        tids = [r["ticket_id"] for r in run_tickets if r.get("ticket_id")]
        if tids:
            ph = ",".join(["?"] * len(tids))
            for tid, ev_t in con.execute(
                f"SELECT ticket_id, event_type FROM decision_ledger WHERE ticket_id IN ({ph}) "
                "AND event_type IN ('approved','rejected') ORDER BY seq ASC",
                tids,
            ).fetchall():
                dec_map[str(tid)] = str(ev_t)
        from core.engine.currency import brand_currency
        cur = brand_currency(root)
        items = []
        for r in run_tickets:
            t = tk.get(r["ticket_id"], {"ticket_id": r["ticket_id"], "action": r.get("action")})
            c = notify.card(t, r.get("why", ""), cur)
            dec = dec_map.get(str(r["ticket_id"]))
            ev = t.get("evidence") or {}
            items.append({"ticket_id": r["ticket_id"], "action": t.get("action"), "level": t.get("level"),
                          "entity": t.get("entity_name") or r.get("entity"), "title": c.get("title"),
                          "why": t.get("why"), "facts": c.get("facts", []), "undo": c.get("undo"),
                          "route": r.get("route"), "route_why": r.get("why"),
                          "status": dec or ("waiting" if r.get("route") == "ask_owner" else r.get("route")),
                          "gp_at_stake": _num(t.get("gp_at_stake_per_month"), 0), "confidence": t.get("confidence"),
                          "revenue_at_stake": _num(t.get("revenue_at_stake_per_month"), 0), "goal_points": t.get("goal_points"),
                          "money": c.get("money"),
                          "days_overdue": t.get("days_overdue"), "sim_note": t.get("sim_note"),
                          "budget_now": _num(t.get("current_daily_budget"), 0), "budget_after": _num(t.get("proposed_daily_budget"), 0),
                          "roas_window": _num(ev.get("roas_window")), "breakeven_roas": _num(ev.get("breakeven_roas")),
                          "spend": _num(ev.get("spend"), 0), "purchases": _num(ev.get("purchases"), 0),
                          "checks": [{"rule": x.get("rule"), "status": x.get("status")} for x in (t.get("validator") or {}).get("checks", [])],
                          "override_allowed": bool(t.get("override_allowed", True))})
    finally:
        con.close()
    try:   # what a click does now (Ads Manager: read / draft / publish), not what the last daily run had
        from core.console import manager
        mode = manager.mode(root)
    except Exception:
        mode = "read" if run.get("dry_run", True) else "publish"
    return {"day": run.get("day"), "dry_run": mode == "read", "mode": mode, "run_dry_run": run.get("dry_run", True), "items": items}


def decide(root: Path, ticket_id: str, decision: str, by: str, why: str = "", edit: dict | None = None) -> dict:
    """Approve or reject from the console. A rejection of a rule's proposal is the owner's override: it needs a reason,
    which is logged and comes back as an interview question if the same override repeats. Nothing is sent to Meta here:
    the deployer acts on approved tickets, and dry run stays on until the owner says go live."""
    from core.act import approvals
    if decision not in ("approved", "rejected"):
        raise ValueError("decision must be approved or rejected")
    items = {i["ticket_id"]: i for i in actions(root)["items"]}
    if ticket_id not in items:
        raise ValueError(f"unknown ticket {ticket_id}")
    if decision == "approved" and (
        str(items[ticket_id].get("status") or "").upper() in ("BLOCK", "BLOCKED")
        or str(items[ticket_id].get("route") or "").lower() == "blocked"
    ):
        raise ValueError(f"ticket {ticket_id} is BLOCKED by safety validators and cannot be approved")
    if decision == "rejected" and not why.strip():
        raise ValueError("say why (one line): it is logged as your override")
    con = _rw(root)
    try:
        return approvals.record(con, ticket_id, decision, by, "console", why,
                                edit=edit if isinstance(edit, dict) and edit and decision == "approved" else None, root=root)
    finally:
        con.close()


# ------------------------------------------------------------------ settings

def settings(root: Path) -> dict:
    from core.act import autonomy, launch_defaults, notify, refresh
    root = Path(root)
    con = _ro(root)
    try:
        cur = autonomy.current(con)
    finally:
        con.close()
    cfg = notify.load_config(root)
    env = refresh.env(root)
    need = {"email": ["AGENT_EMAIL", "AGENT_EMAIL_APP_PASSWORD", "APPROVAL_LINK_SECRET"],
            "slack": ["SLACK_BOT_TOKEN", "SLACK_SIGNING_SECRET"],
            "whatsapp": ["WHATSAPP_TOKEN", "WHATSAPP_APP_SECRET"], "teams": ["TEAMS_WEBHOOK_URL", "APPROVAL_LINK_SECRET"]}
    channels = {ch: {"keys": {k: bool(env.get(k)) or (k.startswith("AGENT_EMAIL") and bool(env.get("SMTP_URL"))) for k in ks}}
                for ch, ks in need.items()}
    for ch in channels:
        channels[ch]["ready"] = all(channels[ch]["keys"].values())
    ld = launch_defaults.load(root)
    return {"control_mode": cur["control_mode"], "control_modes": list(autonomy.CONTROL_MODES),
            "autonomy": cur["actions"], "autonomy_modes": list(autonomy.MODES),
            "always_ask": [a for a, lim in autonomy.DEFAULT_LIMITS.items() if lim.get("max_per_day") == 0],
            "channel": {"current": cfg.get("channel"), "email_to": cfg.get("email_to"), "approvers": cfg.get("email_approvers"),
                        "batch": cfg.get("email_batch", False), "available": channels,
                        "sending": "off (dry run): approval messages are written to the outbox only"},
            "launch_defaults": {"enhancements_off": (ld.get("creative_enhancements") or {}).get("opt_out", []),
                                "enhancements_on": (ld.get("creative_enhancements") or {}).get("turned_on", []),
                                "placements": ld.get("placements", {}), "utms": (ld.get("utms") or {}).get("url_tags")}}


def set_control_mode(root: Path, mode: str, by: str, why: str = "") -> dict:
    from core.act import autonomy
    con = _rw(root)
    try:
        return autonomy.set_control_mode(con, mode, by=by, why=why)
    finally:
        con.close()


def set_autonomy(root: Path, action: str, mode: str, by: str, why: str = "") -> dict:
    from core.act import autonomy
    con = _rw(root)
    try:
        return autonomy.set_mode(con, action, mode, by=by, why=why)
    finally:
        con.close()


def set_channel(root: Path, channel: str, email_to: str | None = None, by: str = "owner") -> dict:
    """Which channel approval messages go to. Sending itself stays off until the owner says go live."""
    if channel not in ("email", "slack", "whatsapp", "teams"):
        raise ValueError("channel must be email, slack, whatsapp or teams")
    p = Path(root) / "approvals.yaml"
    cfg = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    cfg = cfg or {}
    cfg["channel"] = channel
    if email_to:
        cfg["email_to"] = email_to
        cfg["email_approvers"] = sorted(set((cfg.get("email_approvers") or []) + [email_to]))
    p.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return {"ok": True, "channel": channel}


def set_enhancement(root: Path, name: str, on: bool, by: str) -> dict:
    """Switch one of Meta's automatic creative extras on or off brand-wide (clients/<brand>/launch_defaults.yaml)."""
    from core.act import launch_defaults
    root = Path(root)
    allowed = set((launch_defaults.load(root).get("creative_enhancements") or {}).get("opt_out", [])) | \
        set((launch_defaults.load(root).get("creative_enhancements") or {}).get("turned_on", []))
    if name not in allowed:
        raise ValueError(f"unknown enhancement {name}")
    p = root / "launch_defaults.yaml"
    cfg = (yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}) or {}
    ce = cfg.setdefault("creative_enhancements", {})
    on_list = set(ce.get("turned_on") or (launch_defaults.load(root).get("creative_enhancements") or {}).get("turned_on", []))
    (on_list.add if on else on_list.discard)(name)
    ce["turned_on"] = sorted(on_list)
    p.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    _log(root, {"by": by, "what": "enhancement", "name": name, "on": on})
    return {"ok": True, "turned_on": ce["turned_on"]}


def parse_period(days: int | None, to: str | None) -> tuple[str | None, str | None]:
    if not days:
        return None, to
    end = pd.Timestamp(to) if to else None
    return (str((end or pd.Timestamp(date.today())) - timedelta(days=int(days) - 1))[:10] if end else None), to


# ------------------------------------------------------------------ impact: what the agent can move, in rupees a month

def impact(root: Path, sim=None) -> dict:
    """The money levers, each in ₹ of gross profit a month, computed by the same rules and replay the agent uses.

    save  Cut losing campaigns   live campaigns under the pause bar today (pack rule): their last 30 days of spend and
                                 revenue, counted as moved to the rest of the account (the owner's choice), x efficiency
    save  Stop no-sale spend     live campaigns past 3x target CPA with no purchase: same counting
    grow  Move budget            the budget planner's gross-profit change at the same total spend (core/sim/curves.py)
    save  Placements / weak ads / ad sets   the 12-month walk-forward replay gain / 12 (a record, not a promise)
    Approvals waiting is shown on its own: its tickets come from the same rules, so it is not added to the total.
    Levers overlap a little, so the headline sums the campaign-level levers and only the largest level lever."""
    import numpy as np
    from core.sim.agent import load_now
    from core.sim.engine import Context, combos
    root = Path(root)
    if sim is None:
        from core.sim.run import Sim
        sim = Sim(root)
    p, rules = sim.panel, sim.rules0
    ctx = Context(p, rules)
    t = len(p.dates) - 1
    a = max(0, t - 29)
    live = p.S[:, t] > 0
    eff = float(rules["money"].get("move_efficiency", 0.8))
    rest = float(np.nan_to_num(ctx.acct_roas7[t]))
    levers = []

    def moved_gain(mask):
        S, V = float(p.S[mask, a:t + 1].sum()), float(p.V[mask, a:t + 1].sum())
        return (S * rest * eff - V) / p.be, S, V

    from core.engine.currency import brand_currency, symbol
    sym = symbol(brand_currency(root))
    for rid, label in (("below_bar", "Cut losing campaigns"), ("no_purchase", "Stop no-sale spend")):
        k = combos(rules["campaign_rules"][rid]["grid"])[0]
        cond = getattr(ctx, rid)(**k)[:, t] & live
        g, S, V = moved_gain(cond)
        names = [p.names[c] for c in np.where(cond)[0]]
        levers.append({"id": rid, "kind": "save", "label": label, "per_month": round(max(g, 0)),
                       "detail": (f"{len(names)} live campaign(s) under the rule: {sym}{S:,.0f} spent for {sym}{V:,.0f} in 30 days"
                                  if names else "Nothing live is under the rule today"),
                       "items": names[:8], "go": "#actions", "source": "pack rule, last 30 days"})
    try:
        from core.sim import curves
        plan = curves.plan(sim, 0.0)
        rel = curves.curves(sim).get("curve_reliability") or {}
        trusted = (rel.get("median_mape") is not None and rel.get("naive_median_mape") is not None
                   and rel["median_mape"] < rel["naive_median_mape"])
        g = float((plan.get("totals") or {}).get("gross_profit_change") or 0) * 30
        levers.append({"id": "budget", "kind": "grow", "label": "Move budget", "per_month": round(max(g, 0)),
                       "confidence": "ok" if trusted else "low", "in_total": trusted,
                       "detail": ("Same total spend, moved to campaigns that lose least ROAS as they scale" if trusted else
                                  "Curves did not beat 'ROAS stays the same' on this brand: a step test comes first"),
                       "items": [str(x) for x in (plan.get("summary") or [])[:3]], "go": "#budget", "source": "budget curves",
                       "reliability": rel})
        if not trusted:
            levers.append({"id": "budget_test", "kind": "learn", "label": "Run a budget step test", "per_month": None,
                           "in_total": False, "detail": "Raise one steady campaign 20% for 14 non-sale days, then re-read its curve",
                           "items": [], "go": "#budget", "source": "budget curves reliability"})
    except Exception:
        pass
    nw = load_now(root) or {}
    lv = []
    pl = nw.get("placements") or {}
    if pl.get("verdict") == "recommend":
        lv.append({"id": "placements", "kind": "save", "label": "Exclude weak placements",
                   "per_month": round(max(pl.get("gain_learned_12m") or 0, 0) / 12),
                   "detail": "Replay of the last 12 months, per month", "items": (pl.get("exclude_next_month") or [])[:6],
                   "go": "#simulator", "source": "12-month replay"})
    for sc, x in (nw.get("levels") or {}).items():
        if x.get("verdict") == "recommend":
            lv.append({"id": sc, "kind": "save", "label": {"adsets": "Pause weak ad sets", "ads": "Pause weak ads"}.get(sc, sc),
                       "per_month": round(max(x.get("gain_learned_12m") or 0, 0) / 12),
                       "detail": "Replay of the last 12 months, per month",
                       "items": [f["name"] for f in x.get("fires_today", [])][:6], "go": "#simulator", "source": "12-month replay"})
    levers += lv
    act = actions(root)
    waiting = [i for i in act["items"] if i["status"] == "waiting"]
    level_max = max([x["per_month"] for x in lv] or [0])
    save = sum(x["per_month"] for x in levers if x["id"] in ("below_bar", "no_purchase")) + level_max
    grow = sum(x["per_month"] or 0 for x in levers if x["kind"] == "grow" and x.get("in_total", True))
    by_rule = {k: v.get("gain_learned_12m") for k, v in (nw.get("rules") or {}).items() if v.get("verdict") == "recommend"}
    rec = {"label": "Agent's rules, last 12 months (replay)", "by_rule": by_rule, "money_mode": nw.get("money_mode"),
           "data_through": nw.get("data_through"),
           "gain_12m": round(sum(v or 0 for k, v in by_rule.items() if k in ("below_bar", "no_purchase")))}
    con = _ro(root)
    try:
        ev = con.execute("""SELECT ticket_id, event_type, actor, CAST(payload AS VARCHAR), created_at FROM decision_ledger
                            WHERE event_type IN ('approved', 'rejected') ORDER BY created_at DESC LIMIT 30""").fetchall()
    finally:
        con.close()
    tk = _tickets(root)
    decisions = [{"ticket_id": tid, "title": (tk.get(tid) or {}).get("entity_name"), "action": (tk.get(tid) or {}).get("action"),
                  "decided": et, "by": actor, "at": str(at)[:16], "why": (json.loads(pay or "{}") or {}).get("why"),
                  "expected_per_month": _num((tk.get(tid) or {}).get("gp_at_stake_per_month"), 0), "live": False,
                  "note": "Not live yet: dry run is on, nothing was sent to Meta"}
                 for tid, et, actor, pay, at in ev if not str(tid).startswith(("SIM", "AUTONOMY"))]
    return {"period": {"from": str(p.dates[a].date()), "to": str(p.dates[t].date())}, "breakeven_roas": p.be,
            "headline": {"save_per_month": round(save), "grow_per_month": round(grow), "total_per_month": round(save + grow)},
            "levers": levers, "waiting": {"count": len(waiting), "per_month": _num(sum(i.get("gp_at_stake") or 0 for i in waiting), 0)},
            "record": rec, "decisions": decisions, "dry_run": act.get("dry_run", True)}


# ------------------------------------------------------------------ goals: what the agent optimises for

def goals_info(root: Path, sim) -> dict:
    """The brand's goal now, the metrics and presets to build one from, the floors, and the last test if any."""
    from core.sim import goals
    root = Path(root)
    last = root / "outputs" / "goals" / "latest.json"
    return {"goal": goals.load(root), "metrics": goals.metrics(), "presets": goals.presets(),
            "floors": {k: {"label": v, "default": goals.DEFAULT_FLOORS[k]} for k, v in goals.FLOOR_LABELS.items()},
            "freed_budget": list(goals.FREED), "rank_weights": goals.RANK_WEIGHTS, "breakeven_roas": sim.be,
            "last_test": json.loads(last.read_text(encoding="utf-8")) if last.exists() else None}


def goals_test(root: Path, sim, body: dict) -> dict:
    """Test a goal on the brand's past, next to every preset on the same months; write the downloadable report."""
    from core.sim import goals
    g = goals.from_dict(body.get("goal") or {})
    sp = goals.Space(sim)
    ev = goals.evaluate(sim, g, body.get("test_from"), body.get("test_to"), space=sp)
    others = [x for x in goals.presets() if (x["priority"], x["weights"]) != (g["priority"], g["weights"])]
    comp = goals.compare(sim, [g] + others, body.get("test_from"), body.get("test_to"), space=sp)
    files = goals.write_report(root, ev, comp)
    out = {"evaluation": ev, "comparison": comp, "report": {k: Path(v).name for k, v in files.items()}}
    (Path(root) / "outputs" / "goals" / "latest.json").write_text(json.dumps(out, ensure_ascii=False, default=str), encoding="utf-8")
    return out


def goals_set(root: Path, sim, body: dict, by: str) -> dict:
    """The owner sets the goal. It is tested first (the knobs it writes are the ones it picked on the past); a reason
    is required, as for any rule change."""
    from core.sim import goals
    from core.sim.engine import load_rules
    why = (body.get("why") or "").strip()
    if not why:
        raise ValueError("say why you are changing the goal (it goes in the log)")
    g = goals.from_dict(body.get("goal") or {})
    ev = _last_test_for(Path(root), g)
    reused = ev is not None
    if ev is None:
        ev = goals.evaluate(sim, g, body.get("test_from"), body.get("test_to"))
    res = goals.adopt(root, g, ev, by, why)
    sim.rules0 = load_rules(Path(root))          # freed-money counting may have changed
    return {**res, "verdict": ev["verdict"], "goal_line": ev["goal_line"], "current_rules": ev["current_rules"],
            "reused_test": reused}


def _last_test_for(root: Path, g: dict) -> dict | None:
    """The evaluation the owner just looked at, when it is for this same goal and no data has loaded since: setting
    then writes exactly the settings on screen (and takes no time)."""
    last = root / "outputs" / "goals" / "latest.json"
    wh = root / "warehouse.duckdb"
    if not last.exists() or (wh.exists() and wh.stat().st_mtime > last.stat().st_mtime):
        return None
    ev = (json.loads(last.read_text(encoding="utf-8")) or {}).get("evaluation") or {}
    t = ev.get("goal") or {}
    same = all(t.get(k) == g.get(k) for k in ("priority", "weights", "floors", "freed_budget"))
    return ev if same and ev.get("verdict") else None


def goals_report(root: Path, fmt: str = "html") -> tuple[bytes, str, str]:
    d = Path(root) / "outputs" / "goals"
    md = fmt == "md"
    f = d / ("latest.md" if md else "latest.html")
    if not f.exists():
        raise KeyError("no goal test yet: test a goal first")
    return f.read_bytes(), ("text/markdown" if md else "text/html"), f"goal-test-{date.today()}.{'md' if md else 'html'}"


# ------------------------------------------------------------------ the regression bench: what explains the goal

def bench_info(root: Path) -> dict:
    """Outcomes, levels, the driver catalogue per level, the pre-made questions, what the agent tracks and how those
    tracked drivers moved this week."""
    from core.sim import bench
    root = Path(root)
    last = root / "outputs" / "bench" / "latest.json"
    try:
        watch = bench.watch(root)
    except Exception as e:
        watch = {"error": str(e)}
    try:
        ranks = bench.rankings(root)
    except Exception as e:
        ranks = {"status": "ERROR", "say": str(e)}
    return {"outcomes": bench.outcomes(), "levels": bench.LEVELS, "rankings": ranks,
            "catalog": {lv: bench.catalog(lv) for lv in bench.LEVELS}, "presets": bench.presets(),
            "tracked": bench.tracked(root), "watch": watch,
            "last": json.loads(last.read_text(encoding="utf-8")) if last.exists() else None}


def _bench_args(body: dict) -> tuple[str, list[str], str, int]:
    from core.sim import bench
    if body.get("preset"):
        pr = bench.PRESETS[body["preset"]]
        return pr["outcome"], list(pr["drivers"]), pr["level"], int(body.get("months", 24))
    return body["outcome"], list(body.get("drivers") or []), body.get("level", "campaign_week"), int(body.get("months", 24))


def bench_run(root: Path, body: dict) -> dict:
    from core.sim import bench
    o, d, lv, m = _bench_args(body)
    res = bench.run(Path(root), o, d, lv, m)
    if res.get("status") == "OK":
        bench.save(Path(root), res)
    return res


def bench_track(root: Path, body: dict, by: str) -> dict:
    """The agent starts (or stops) watching drivers from a result. The regression is re-run here from the same
    settings, so what is stored is the server's numbers, not the page's."""
    from core.sim import bench
    o, d, lv, m = _bench_args(body)
    res = bench.run(Path(root), o, d, lv, m)
    if res.get("status") != "OK":
        raise ValueError(res.get("status", "the regression did not run"))
    return bench.track(Path(root), res, list(body.get("track") or []), by, on=bool(body.get("on", True)))


def bench_rule(root: Path, body: dict, by: str) -> dict:
    """A finding becomes an owner rule the agent follows (an authority-1 card), with the regression as its evidence."""
    from core.sim import bench
    text = (body.get("text") or "").strip()
    if not text:
        raise ValueError("write the rule in your own words (one sentence)")
    o, d, lv, m = _bench_args(body)
    res = bench.run(Path(root), o, d, lv, m)
    if res.get("status") != "OK":
        raise ValueError(res.get("status", "the regression did not run"))
    return bench.rule_from(Path(root), res, body["driver"], by, text)


# ------------------------------------------------------------------ Learning: versions, golden suite, scored calls, drafts

def learn_info(root: Path) -> dict:
    """Everything the Learning screen shows: the pack versions (active, staged, replay scorecards), the golden suite's
    last run, every past call scored at 7/14/30 days and the drafts from the owner's rejections. (The blind bench and the
    owner's grading sheet left the screen on 28 Nov; _bench_summary, grade_sheet and grade_save stay for the CLI.)"""
    from core.pack import versions
    root = Path(root)
    st = versions.status(root)
    vd = root / "outputs" / "versions"
    cards = {}
    for p in sorted(vd.glob("replay_*.json")) if vd.exists() else []:
        c = json.loads(p.read_text(encoding="utf-8"))
        c.pop("detail", None)
        cards[c["staged"]] = c
    gold = root / "outputs" / "learn" / "golden_latest.json"
    co = root / "outputs" / "record-keeper" / "card_outcomes.json"
    outcomes = json.loads(co.read_text(encoding="utf-8")) if co.exists() else None
    if outcomes:
        outcomes = {"data_runs_to": outcomes.get("data_runs_to"), "horizons": outcomes.get("horizons"),
                    "by_action": outcomes.get("by_action"),
                    "tickets": [{k: t.get(k) for k in ("ticket_id", "action", "entity_name", "day", "verdict", "status",
                                                        "gp_after", "horizons")} for t in outcomes.get("tickets", [])],
                    "cards": sorted(({"id": k, **{x: v.get(x) for x in ("cited", "scored", "right", "wrong", "waiting")}}
                                     for k, v in (outcomes.get("cards") or {}).items()), key=lambda c: -c["cited"])[:30]}
    dr = root / "outputs" / "learn" / "drafts.json"
    return {"versions": {**st, "scorecards": cards},
            "golden": json.loads(gold.read_text(encoding="utf-8")) if gold.exists() else None,
            "outcomes": outcomes,
            "drafts": json.loads(dr.read_text(encoding="utf-8"))["drafts"] if dr.exists() else []}


_BENCH_CACHE: dict = {}    # (run, judge files, newest mtime) -> that run's summary; judge files hold whole transcripts
_BENCH_MAX = 256           # one entry per run folder (an older version of a run is dropped)


def _bench_summary(root: Path) -> dict | None:
    """The newest blind bench (agent vs plain Claude on the brand's own questions), from clients/<brand>/evals/."""
    ev = Path(root) / "evals"
    runs = sorted((p for p in ev.glob("ask_bench_*") if p.is_dir()), key=lambda p: p.name) if ev.exists() else []
    if not runs:
        return None
    out = []
    for run in runs:
        files = sorted(run.glob("Q*_judge*.json"))
        key = (str(run), len(files), max((f.stat().st_mtime_ns for f in files), default=0))
        if key in _BENCH_CACHE:
            if _BENCH_CACHE[key]:
                out.append(_BENCH_CACHE[key])
            continue
        for k in [k for k in list(_BENCH_CACHE) if k[0] == key[0]]:
            _BENCH_CACHE.pop(k, None)
        while len(_BENCH_CACHE) >= _BENCH_MAX:
            _BENCH_CACHE.pop(next(iter(_BENCH_CACHE)), None)
        _BENCH_CACHE[key] = None
        wins = {"agent": 0, "plain": 0, "tie": 0}
        sc = {"agent": [], "plain": []}
        for f in files:
            j = json.loads(f.read_text(encoding="utf-8"))
            v = j.get("verdict") or {}
            if not v:
                continue                       # no verdict (plan limit or unparsed reply): not counted
            ag = j.get("agent_is")
            w = v.get("winner")
            wins["tie" if w not in ("A", "B") else ("agent" if w == ag else "plain")] += 1
            for side, arm in (("A", "agent" if ag == "A" else "plain"), ("B", "agent" if ag == "B" else "plain")):
                if isinstance(v.get(side), dict) and v[side].get("overall") is not None:
                    sc[arm].append(float(v[side]["overall"]))
        n = sum(wins.values())
        if not n:
            continue
        ma = sum(sc["agent"]) / len(sc["agent"]) if sc["agent"] else None
        mp = sum(sc["plain"]) / len(sc["plain"]) if sc["plain"] else None
        _BENCH_CACHE[key] = {"run": run.name, "verdicts": n, "wins": wins, "agent_mean": None if ma is None else round(ma, 2),
                             "plain_mean": None if mp is None else round(mp, 2),
                             "lift_pct": None if not (ma and mp) else round(100 * (ma / mp - 1), 1),
                             "win_rate": round(wins["agent"] / n, 3)}
        out.append(_BENCH_CACHE[key])
    from core.eval import owner_grades
    return {"runs": out, "gate": {"needs_lift_pct": owner_grades.NEEDS_LIFT_PCT, "measured_on": "owner grades (blind)",
                                  "note": "Judges are Claude on the owner's plan. The gate counts the owner's own blind grades.",
                                  "owner": owner_grades.gate(root, write=False)}}


def grade_sheet(root: Path, run: str | None = None) -> dict:
    """The owner's blind grading page: answers A and B per question (which is the agent stays on the server)."""
    from core.eval import owner_grades
    return owner_grades.sheet(Path(root), run or None)


def grade_save(root: Path, body: dict, by: str) -> dict:
    from core.eval import owner_grades
    return owner_grades.save(Path(root), body["run"], body["qid"], body.get("A"), body.get("B"), by, body.get("note", ""))


def golden_run(root: Path) -> dict:
    """The golden suite on the version this console runs; saved for the Learning screen."""
    from core.eval import golden
    from core.engine.workspace import AGENT_DIR
    import yaml
    r = golden.run(Path(root))
    r["version"] = yaml.safe_load((AGENT_DIR / "agent.yaml").read_text(encoding="utf-8")).get("version")
    r["ran_at"] = datetime.now().isoformat(timespec="seconds")
    p = Path(root) / "outputs" / "learn" / "golden_latest.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(r, ensure_ascii=False, default=str), encoding="utf-8")
    return r


def learn_draft(root: Path, body: dict, by: str) -> dict:
    from core.learn import rejections
    return rejections.decide(Path(root), body["ticket_id"], bool(body.get("accept")), by, (body.get("why") or "").strip())


def versions_action(root: Path, action: str, body: dict, by: str) -> dict:
    """stage | replay | promote | rollback. Promote and roll back move only the brand's pointer; the daily run uses
    the new version from its next start, and this console from its next restart."""
    from core.pack import versions
    root = Path(root)
    if action == "stage":
        return versions.stage(root, body["version"], by)
    if action == "replay":
        c = versions.replay(root, body.get("version"), int(body.get("last_n", 10)), int(body.get("horizon", versions.HORIZON)))
        c.pop("detail", None)
        return c
    if action == "promote":
        return {**versions.promote(root, body["version"], by, body.get("why", ""), bool(body.get("force")),
                                         bool(body.get("force_gate"))),
                "note": "The daily run uses it from its next start; restart the console to see its screens on it."}
    if action == "rollback":
        return {**versions.rollback(root, by, body.get("why", ""), body.get("to")),
                "note": "The daily run uses it from its next start; restart the console to see its screens on it."}
    raise ValueError(f"unknown action {action}")


def versions_scorecard(root: Path, version: str) -> tuple[bytes, str, str]:
    p = Path(root) / "outputs" / "versions" / f"replay_{version}.md"
    if not p.exists():
        raise KeyError(f"no replay of {version} yet")
    return p.read_bytes(), "text/markdown", f"replay-{version}.md"
