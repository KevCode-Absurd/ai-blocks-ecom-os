"""Blindspot checks: the questions a rupee-only read of the account never asks. Generic for any brand; every check
says what it found, why it matters, and what would settle it. Nothing here is a model call; all numbers are computed.

    python agents/d2c-meta-media-buyer/skills/account-auditor/scripts/blindspots.py clients/<brand>

Checks (each returns status flag | ok | unknown):
  buyers_vs_rupees   orders, units and new customers next to rupees; revenue and ROAS at today's price level when the
                     brand's products track a commodity (inputs/cost_index_*); a price rally can hide fewer buyers
  entry_price        share of items sold under the old entry price point
  product_lines      each line's own margin and break-even ROAS, its Meta spend (matched by campaign name) and ROAS
  incrementality     whether any holdout or lift test has ever been read out, and what the Lift screen measured or estimated
  existing_customers repeat buyers' share of sales, and whether any ad set excludes customers
  view_through       whether purchases counted from views only are measured
  audience_sizes     pixel audiences (visitors, add to cart, purchasers) far smaller than the account's reach
  tracking_tags      share of store orders that carry a UTM source (without it, no order can be tied to a campaign)
  payment_mix        cash-on-delivery share now vs a year earlier
  stated_numbers     break-even and target ROAS written in the brand files vs the number the rules compute
  goal_floor         a goal with no profit floor while its own replay loses gross profit
Writes outputs/account-auditor/blindspots.json.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pandas as pd
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine import currency
from core.engine.workspace import Workspace

OUT = "outputs/account-auditor/blindspots.json"
SEV = {"high": 0, "medium": 1, "low": 2, "info": 3}


def _check(name, status, severity, finding, why="", settle="", **numbers) -> dict:
    w = currency.words   # "rupee" and "₹" in the brand's own money words (INR text unchanged)
    return {"check": name, "status": status, "severity": severity if status == "flag" else "info",
            "finding": w(finding), "why_it_matters": w(why), "what_settles_it": w(settle), "numbers": numbers}


def _money(x) -> str:
    return ("−" if x < 0 else "") + currency.sym() + f"{abs(x):,.0f}"


def _pct(a, b):
    return None if not b else round(100 * (a / b - 1), 1)


def _breakeven(root: Path, brain: dict) -> float | None:
    for rel in ("outputs/decision-planner/replay_summary.json", "outputs/data-analyst/retro_summary.json"):
        p = root / rel
        if p.exists():
            be = json.loads(p.read_text(encoding="utf-8")).get("breakeven_roas")
            if be:
                return float(be)
    return None


def _windows(last_month: pd.Period, n: int = 3) -> list[tuple[str, pd.Period, pd.Period]]:
    """Rolling 12-month windows ending at the last full month: last 12 months, the 12 before, and so on."""
    out = []
    for k in range(n):
        end = last_month - 12 * k
        out.append(("last 12 months" if k == 0 else f"{12 * k + 12}-{12 * k + 1} months ago", end - 11, end))
    return out


def _price_factor(ws: Workspace, lines: pd.DataFrame) -> pd.Series | None:
    """Per line: how much the commodity part of its price has moved, relative to the cost index's as-of date.
    Price tracks cost for indexed products, so price / factor is the line's revenue at today's metal price."""
    from core.engine.cost_index import CostIndex
    ci = CostIndex.load(ws.root)
    if ci is None or not len(lines):
        return None
    f, _ = ci.factor(lines)
    return f.replace(0, 1.0)


# ---------------------------------------------------------------------------------------------------------- checks

def buyers_vs_rupees(lines, meta, factor, last_month) -> tuple[dict, list[dict]]:
    known = lines.customer_id.notna().any()     # some stores export orders without customer ids: new buyers are then unknown
    first = lines.groupby("customer_id").order_ts.min()
    lines = lines.assign(m=lines.order_ts.dt.to_period("M"),
                         is_new_cust=lines.customer_id.map(first).dt.to_period("M") if known else None)
    rows = []
    for label, a, b in _windows(last_month):
        w = lines[(lines.m >= a) & (lines.m <= b)]
        if w.m.nunique() < 12:
            continue
        mm = meta[(meta.mp >= a) & (meta.mp <= b)] if meta is not None else None
        r = {"window": label, "from": str(a), "to": str(b), "orders": int(w.order_id.nunique()), "units": int(w.quantity.sum()),
             "new_customers": int(w[(w.is_new_cust >= a) & (w.is_new_cust <= b)].customer_id.nunique()) if known else None,
             "revenue": round(float(w.price.sum()))}
        if factor is not None:
            r["revenue_at_today_prices"] = round(float((w.price / factor.loc[w.index]).sum()))
            r["price_level"] = round(float((w.price * factor.loc[w.index]).sum() / w.price.sum()), 3) if w.price.sum() else None
        if mm is not None and len(mm):
            r.update(meta_spend=round(float(mm.spend.sum())), meta_purchases=int(mm.purchases.sum()),
                     meta_roas=round(float(mm.purchase_value.sum() / mm.spend.sum()), 2) if mm.spend.sum() else None,
                     meta_cost_per_purchase=round(float(mm.spend.sum() / mm.purchases.sum())) if mm.purchases.sum() else None)
            if factor is not None and r.get("price_level") and r.get("meta_roas"):
                r["meta_roas_at_today_prices"] = round(r["meta_roas"] / r["price_level"], 2)
        rows.append(r)
    if len(rows) < 2:
        return _check("buyers_vs_rupees", "unknown", "info", "Less than two full years of orders: no year-on-year read yet."), rows
    now, old = rows[0], rows[-1]
    d_orders, d_rev = _pct(now["orders"], old["orders"]), _pct(now["revenue"], old["revenue"])
    d_new = _pct(now["new_customers"], old["new_customers"]) if known else None
    pl = f"; the price level of what sold moved ×{now['price_level'] / old['price_level']:.2f}" if now.get("price_level") and old.get("price_level") else ""
    nc = f"new customers {d_new:+.0f}%, " if d_new is not None else ""
    say = (f"{now['window']} vs {old['window']}: orders {d_orders:+.0f}%, {nc}"
           f"revenue {d_rev:+.0f}%{pl}.")
    if now.get("meta_purchases") and old.get("meta_purchases"):
        say += (f" Meta purchases {_pct(now['meta_purchases'], old['meta_purchases']):+.0f}%, cost per purchase "
                f"₹{old['meta_cost_per_purchase']:,} -> ₹{now['meta_cost_per_purchase']:,}, ROAS {old['meta_roas']} -> {now['meta_roas']}.")
    if now.get("meta_roas_at_today_prices") and old.get("meta_roas_at_today_prices"):
        say += f" At today's prices ROAS went {old['meta_roas_at_today_prices']} -> {now['meta_roas_at_today_prices']}."
    hidden = d_orders is not None and d_orders <= -15 and d_rev is not None and d_rev - d_orders >= 15
    return _check("buyers_vs_rupees", "flag" if hidden else "ok", "high" if hidden else "info", say,
                  "Rupee revenue and ROAS rise with prices. If buyers fall while rupees hold, the business is shrinking "
                  "and every rupee goal and rule hides it." if hidden else "",
                  "Track orders, new customers and cost per new customer beside every rupee figure; read ROAS at "
                  "today's prices when a commodity index exists." if hidden else "",
                  orders_change_pct=d_orders, revenue_change_pct=d_rev, new_customers_change_pct=d_new), rows


def entry_price(lines, last_month) -> dict:
    ws_ = _windows(last_month)
    m = lines.order_ts.dt.to_period("M")
    unit = lines.price / lines.quantity.clip(lower=1)
    old = unit[(m >= ws_[-1][1]) & (m <= ws_[-1][2])]
    now = unit[(m >= ws_[0][1]) & (m <= ws_[0][2])]
    if len(old) < 100 or len(now) < 100:
        return _check("entry_price", "unknown", "info", "Not enough order lines in both windows.")
    cut = float(old.quantile(0.4))
    cut = round(cut, -3) if cut >= 2000 else round(cut, -2)
    a, b = float((old < cut).mean()), float((now < cut).mean())
    fell = a - b >= 0.10
    return _check("entry_price", "flag" if fell else "ok", "medium" if fell else "info",
                  f"Items under ₹{cut:,.0f} were {a:.0%} of order lines {ws_[-1][0]} and {b:.0%} in the {ws_[0][0]}.",
                  "First-time buyers usually start at the cheaper end. When the cheap end empties, new customers fall even "
                  "if the ads are fine." if fell else "",
                  "Test an entry-price range (lighter pieces, a cheaper metal, a smaller size) as its own campaign, judged "
                  "on new customers." if fell else "", threshold=cut, share_before=round(a, 3), share_now=round(b, 3))


def _stem(w: str) -> str:
    w = w.lower().strip()
    return w[:-1] if w.endswith("s") and len(w) > 4 else w


def product_lines(lines, camp, last_month) -> dict:
    w = _windows(last_month)[0]
    m = lines.order_ts.dt.to_period("M")
    r = lines[(m >= w[1]) & (m <= w[2])]
    if "gross_profit" not in r or r.gross_profit.isna().all() or not len(r):
        return _check("product_lines", "unknown", "info", "No gross profit per line (margins or SKU costs missing).")
    g = r.groupby(["product_group", "product_type"]).agg(sales=("price", "sum"), gp=("gross_profit", "sum"), units=("quantity", "sum"))
    g = g[g.sales > 0.01 * g.sales.sum()].copy()
    g["margin"] = g.gp / g.sales
    store_margin = float(r.gross_profit.sum() / r.price.sum())
    g["breakeven_roas"] = (1 / g.margin).where(g.margin > 0)
    spend_total = float(camp.spend.sum()) if camp is not None and len(camp) else 0.0
    names = camp.campaign_name.fillna("").str.lower() if spend_total else None
    out = []
    for (grp, typ), x in g.iterrows():
        keys = {_stem(typ)} | ({_stem(grp)} if str(grp).lower() not in ("gold", "all", "other") else set())
        hit = names.map(lambda n, k=keys: any(re.search(rf"\b{re.escape(t)}", n) for t in k if len(t) >= 4)) if spend_total else None
        s = float(camp[hit].spend.sum()) if hit is not None else 0.0
        v = float(camp[hit].purchase_value.sum()) if hit is not None else 0.0
        out.append({"line": f"{grp} / {typ}", "sales_share": round(float(x.sales / g.sales.sum()), 3), "margin": round(float(x.margin), 3),
                    "breakeven_roas": None if pd.isna(x.breakeven_roas) else round(float(x.breakeven_roas), 2),
                    "meta_spend_share": round(s / spend_total, 3) if spend_total else None,
                    "meta_roas_named_campaigns": round(v / s, 2) if s else None})
    out.sort(key=lambda d: -d["margin"])
    unfunded = [d for d in out if d["margin"] >= 1.5 * store_margin and (d["meta_spend_share"] or 0) < 0.02]
    losing = [d for d in out if d["meta_roas_named_campaigns"] and d["breakeven_roas"] and (d["meta_spend_share"] or 0) >= 0.03
              and d["meta_roas_named_campaigns"] < d["breakeven_roas"]]
    say = [f"Store margin after costs {store_margin:.0%}, so break-even ROAS {1 / store_margin:.1f} if every campaign sold the average mix."
           if store_margin > 0 else "Store margin after costs is not positive."]
    if unfunded:
        say.append("High-margin lines with almost no named Meta spend: " + "; ".join(
            f"{d['line']} ({d['margin']:.0%} margin, break-even {d['breakeven_roas']})" for d in unfunded[:4]) + ".")
    if losing:
        say.append("Lines whose named campaigns run below their own break-even: " + "; ".join(
            f"{d['line']} ROAS {d['meta_roas_named_campaigns']} vs {d['breakeven_roas']}" for d in losing[:4]) + ".")
    flag = bool(unfunded or losing)
    return {**_check("product_lines", "flag" if flag else "ok", "high" if losing else "medium" if flag else "info", " ".join(say),
                     "Margins differ by line, so one account-wide break-even calls a profitable low-price line a loser and "
                     "a loss-making high-price line a winner." if flag else "",
                     "Group campaigns by product line where possible and judge each against its own break-even."
                     if flag else "", store_margin=round(store_margin, 3)), "lines": out}


def _measured(root) -> dict:
    """The Lift screen's last result (core/engine/incrementality.py writes outputs/incrementality.json)."""
    if root is None:
        return {}
    try:
        from core.engine.incrementality import measured
        return measured(Path(root)) or {}
    except Exception:
        return {}


def _rng(x: dict) -> str:
    lo, hi = x.get("low"), x.get("high")
    return f"{x.get('iroas')}" + (f" ({lo} to {hi})" if lo is not None and hi is not None else "")


def incrementality(con, meta_spend_12m: float, root=None) -> dict:
    n = 0
    if con is not None:
        try:
            n = con.execute("SELECT count(*) FROM main.experiments WHERE regexp_matches(lower(coalesce(CAST(design AS VARCHAR), '') || ' ' || "
                            "coalesce(name, '')), 'holdout|lift|geo|incrementality') AND status = 'read_out'").fetchone()[0]
        except Exception:
            n = 0
    m = _measured(root)
    read = [t for t in m.get("tests") or [] if t.get("state") == "finished" and (t.get("readout") or {}).get("iroas") is not None]
    f = m.get("factor") or {}
    ftxt = (f" Factor {f.get('value')} confirmed by the owner, so true ROAS = Meta ROAS x {f.get('value')}." if f.get("confirmed")
            else " The factor is still off (1.0): no number has changed.")
    if read:
        t = read[-1]
        r = t["readout"]
        return _check("incrementality", "ok", "info",
                      f"{len(read) + n} lift test(s) read out. Last: {t.get('kind', 'test').replace('_', ' ')} {t.get('start')} to "
                      f"{t.get('end')} measured an incremental ROAS of {_rng(r)} against Meta's {r.get('meta_roas_before')}"
                      + (f" (factor {r.get('factor')})" if r.get("factor") is not None else "") + f", confidence {r.get('confidence')}." + ftxt)
    if n:
        return _check("incrementality", "ok", "info", f"{n} holdout or lift test(s) read out.")
    ne, reg = m.get("natural") or {}, m.get("regression") or {}
    hist = ""
    if ne.get("iroas") is not None or reg.get("iroas") is not None:
        parts = []
        if ne.get("iroas") is not None:
            parts.append(f"{ne.get('n')} spend dips suggest an incremental ROAS of {_rng(ne)} against Meta's {ne.get('meta_roas_normal')} "
                         f"on normal days")
        if reg.get("baseline_share") is not None:
            parts.append(f"the regression puts {reg['baseline_share']:.0%} of orders as baseline (organic)"
                         + (f", {reg['baseline_share_low']:.0%} to {reg['baseline_share_high']:.0%}" if reg.get("baseline_share_low") is not None else ""))
        hist = " Estimated from history, not measured: " + "; ".join(parts) + "."
    return _check("incrementality", "flag" if meta_spend_12m > 0 else "unknown", "high",
                  f"No holdout or lift test has ever been read out, on ₹{meta_spend_12m:,.0f} of Meta spend in the last 12 months." + hist
                  + (ftxt if m else ""),
                  "Every ROAS, POAS, replay and regression here takes Meta's credit as real. Retargeting and repeat buyers "
                  "can earn credit for sales that would have happened anyway.",
                  "A geo holdout (Meta off in a matched group of regions for 3 to 4 weeks, store orders compared) or a Meta "
                  "Conversion Lift study; the Lift screen sizes both from this account's own data. Creating either needs the owner's yes.")


def existing_customers(lines, meta_dir: Path, last_month) -> dict:
    if not lines.customer_id.notna().any():
        return _check("existing_customers", "unknown", "info",
                      "Order lines have no customer ids, so repeat buyers cannot be told apart from new ones.")
    w = _windows(last_month)[0]
    first = lines.groupby("customer_id").order_ts.transform("min")
    m = lines.order_ts.dt.to_period("M")
    r = lines[(m >= w[1]) & (m <= w[2])]
    rep = float(r[r.order_ts > first.loc[r.index]].price.sum() / r.price.sum()) if r.price.sum() else 0.0
    excl, live_n = None, None
    ap, sp = meta_dir / "audiences.csv", meta_dir / "adsets.csv"
    if ap.exists():
        a = pd.read_csv(ap, dtype=str)
        cust = a[a.name.fillna("").str.contains(r"purchas|customer|buyer|client list", case=False)]
        ids = set(re.findall(r"(\d{6,}):", " ".join(cust.get("adsets_excluding", pd.Series(dtype=str)).fillna(""))))
        if sp.exists():
            s_ = pd.read_csv(sp, dtype=str)
            live = set(s_[s_.effective_status.eq("ACTIVE")].adset_id) if "effective_status" in s_ else set()
            live_n, excl = len(live), len(live & ids)
        else:
            excl = len(ids)
    flag = rep >= 0.3 and excl == 0
    where = (f"{excl} of {live_n} live ad sets exclude customers or purchasers." if live_n is not None else
             f"{excl} ad set(s) have ever excluded customers." if excl is not None else "audience exclusions were not pulled.")
    return _check("existing_customers", "flag" if flag else "ok", "medium" if flag else "info",
                  f"Repeat buyers made {rep:.0%} of sales in the last 12 months; " + where,
                  "Meta's ROAS then includes buyers who were coming back anyway, so it overstates what ads add." if flag else "",
                  "Upload the customer list as 'existing customers' in Advantage+ audience settings and report new-customer ROAS."
                  if flag else "", repeat_share=round(rep, 3), live_adsets_excluding_customers=excl, live_adsets=live_n)


def view_through(meta_dir: Path) -> dict:
    counts_views = False
    ap = meta_dir / "adsets.csv"
    if ap.exists():
        a = pd.read_csv(ap, dtype=str)
        live = a[a.get("effective_status", pd.Series(dtype=str)).eq("ACTIVE")] if "effective_status" in a else a
        txt = " ".join(live.get("attribution_spec", pd.Series(dtype=str)).fillna("").tolist() + live.get("attribution_setting", pd.Series(dtype=str)).fillna("").tolist())
        counts_views = "VIEW_THROUGH" in txt or "view" in txt.lower()
    split = any(re.search(r"1d_view|view_through|click_only|7d_click_purch", h, re.I)
                for p in meta_dir.glob("insights_*.csv") for h in pd.read_csv(p, nrows=0).columns)
    if split:
        return _check("view_through", "ok", "info", "Purchases are split by click and view.")
    if not counts_views:
        return _check("view_through", "unknown", "info", "Attribution settings of live ad sets not pulled.")
    return _check("view_through", "flag", "medium",
                  "Live ad sets count purchases from views without a click, and the split was never pulled.",
                  "View-only purchases are the least likely to be extra sales, and they are largest on retargeting and catalogue ads.",
                  "Pull purchases with action_attribution_windows ['7d_click', '1d_view'] by campaign (read-only).")


def audience_sizes(meta_dir: Path, reach_month: float | None) -> dict:
    ap = meta_dir / "audiences.csv"
    if not ap.exists():
        return _check("audience_sizes", "unknown", "info", "Audiences not pulled.")
    a = pd.read_csv(ap)
    px = a[a.name.fillna("").str.contains(r"website|visitor|add to cart|view content|checkout|purchase", case=False)
           & ~a.subtype.fillna("").str.upper().eq("LOOKALIKE")].copy()
    px["lo"] = pd.to_numeric(px.approx_size_lower, errors="coerce")
    tiny = px[px.lo.notna() & (px.lo < 1000)]
    big_reach = (reach_month or 0) >= 1_000_000
    flag = len(tiny) > 0 and big_reach
    return _check("audience_sizes", "flag" if flag else "ok", "medium" if flag else "info",
                  (f"{len(tiny)} pixel audience(s) show fewer than 1,000 people (e.g. " + "; ".join(
                      f"{n}: {int(s)}" for n, s in zip(tiny.name.head(3), tiny.lo.head(3))) +
                   f") while the account reaches about {reach_month:,.0f} people a month.") if flag else "Pixel audience sizes look plausible.",
                  "Either Meta is masking the size or the pixel audiences are not filling; retargeting reads are unsafe until checked." if flag else "",
                  "Open the audiences in Ads Manager and check their size and source events." if flag else "",
                  tiny=tiny.name.head(10).tolist())


def tracking_tags(lines, last_month) -> dict:
    w = _windows(last_month)[0]
    m = lines.order_ts.dt.to_period("M")
    r = lines[(m >= w[1]) & (m <= w[2])]
    if "utm_source" not in r or not len(r):
        return _check("tracking_tags", "unknown", "info", "The order export has no UTM column.")
    has = r.utm_source.astype("string").fillna("").str.strip().ne("")
    tagged = float(has.groupby(r.order_id).any().mean())
    flag = tagged < 0.05
    return _check("tracking_tags", "flag" if flag else "ok", "medium" if flag else "info",
                  f"{tagged:.0%} of store orders in the last 12 months carry a UTM source.",
                  "No order can be tied to a campaign, so each campaign's profit is worked out at the store's average margin." if flag else "",
                  "Add UTM fields (or the Meta click id) to the order export, or read utm values from the store database." if flag else "",
                  tagged_share=round(float(tagged), 3))


def payment_mix(lines, root: Path, last_month) -> dict:
    s = None
    pm = lines.payment_mode.astype(str).str.lower() if "payment_mode" in lines else None
    if pm is not None and pm.isin(["cod", "prepaid", "upi", "card", "netbanking", "emi", "wallet"]).mean() >= 0.5:
        s = lines.assign(m=lines.order_ts.dt.to_period("M"), cod=pm.eq("cod")).groupby(["m", "order_id"]).cod.max().groupby("m").mean() * 100
    else:
        p = root / "inputs" / "store_monthly.csv"
        if p.exists():
            sm = pd.read_csv(p)
            if "cod_share_pct" in sm:
                s = pd.Series(pd.to_numeric(sm.cod_share_pct, errors="coerce").values, index=pd.PeriodIndex(sm.month.astype(str).str[:7], freq="M")).dropna()
    if s is None or len(s) < 18:
        return _check("payment_mix", "unknown", "info", "Cash-on-delivery share by month not available for 18 months.")
    now = float(s[(s.index > last_month - 6) & (s.index <= last_month)].mean())
    then = float(s[(s.index > last_month - 18) & (s.index <= last_month - 12)].mean())
    flag = abs(now - then) >= 8
    return _check("payment_mix", "flag" if flag else "ok", "low" if flag else "info",
                  f"Cash on delivery was {then:.0f}% of orders a year ago and {now:.0f}% in the last 6 months.",
                  "If cash on delivery was limited, part of any change in orders is policy, not ads." if flag else "",
                  "Ask the owner whether COD rules changed, and when." if flag else "", then=round(then, 1), now=round(now, 1))


BE_RX = re.compile(r"break-?even(?:\s+meta)?\s+roas[^0-9\n]{0,40}?(?:\*\*)?(?:about|of|is|=|~)?\s*(?:\*\*)?\s*(\d+(?:\.\d+)?)", re.I)


def stated_numbers(root: Path, brain: dict, be: float | None) -> dict:
    if not be:
        return _check("stated_numbers", "unknown", "info", "No computed break-even yet.")
    bad = []
    for p in sorted((root / "brand_brain").glob("*.md")):
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"superseded|do not quote|archive", line, re.I):
                continue
            for mm in BE_RX.finditer(line):
                v = float(mm.group(1))
                if 1.2 < v < 50 and abs(v / be - 1) > 0.15:   # under 1.2 is a formula ("1 / margin"), not a break-even
                    bad.append({"file": f"brand_brain/{p.name}", "line": i, "says": v})
    tr = (brain.get("economics") or {}).get("target_roas")
    low_target = tr is not None and float(tr) < 0.95 * be
    flag = bool(bad or low_target)
    parts = []
    if bad:
        parts.append(f"{len(bad)} line(s) in the brand files give a break-even ROAS other than the computed {be:.2f}: "
                     + "; ".join(f"{b['file']}:{b['line']} says {b['says']}" for b in bad[:4]) + ".")
    if low_target:
        parts.append(f"brand_brain.json target ROAS {tr} is below break-even {be:.2f}, so a campaign at target loses money.")
    return _check("stated_numbers", "flag" if flag else "ok", "high" if flag else "info",
                  " ".join(parts) or f"The brand files agree with the computed break-even {be:.2f}.",
                  "The agent reads these files when it answers; a stale number makes it tell the owner the opposite of the data." if flag else "",
                  "Update the lines named, or mark the old section as superseded." if flag else "", files=bad, target_roas=tr, breakeven=be)


def goal_floor(root: Path) -> dict:
    p = root / "goal.yaml"
    if not p.exists():
        return _check("goal_floor", "unknown", "info", "No goal set.")
    g = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    floors = (g.get("goal") or {}).get("floors") or {}
    gp = ((g.get("replay") or {}).get("goal_line") or {}).get("gross_profit")
    no_floor = not floors.get("min_roas_x_breakeven")
    flag = no_floor and gp is not None and gp < 0
    name = (g.get("goal") or {}).get("label") or (g.get("goal") or {}).get("name")
    return _check("goal_floor", "flag" if flag else "ok", "medium" if flag else "info",
                  (f"The goal '{name}' has no profit floor, and its own replay of the test year ends at {_money(gp)} gross "
                   "profit after Meta ads.") if flag else "The goal has a profit floor or its replay makes money.",
                  "The owner chose this goal; the cost of it should be said, not hidden." if flag else "",
                  "Keep the goal and say the cost each week, or add a floor (ROAS at least break-even) on the Goals screen."
                  if flag else "", replay_gross_profit=gp)


# ---------------------------------------------------------------------------------------------------------- run

def run(path: str | Path) -> dict:
    with currency.use(currency.brand_currency(Path(path))):   # every amount and money word in the brand's currency
        return _run(path)


def _run(path: str | Path) -> dict:
    ws = Workspace(path)
    root = ws.root
    brain = ws.brain()
    be = _breakeven(root, brain)
    lines, prov = ws.lines_with_gp()
    checks: list[dict] = []
    years: list[dict] = []
    camp = ws.meta_table("insights_campaign_monthly.csv")
    acct, _ = ws.meta_account_monthly()
    meta = acct.assign(mp=pd.PeriodIndex(acct.month, freq="M")) if acct is not None else None
    reach = None
    if camp is not None and "reach" in camp:
        full = sorted(camp.month.unique())[-4:-1] or sorted(camp.month.unique())    # last 3 full months
        reach = float(camp[camp.month.isin(full)].groupby("month").reach.sum().max())
    if lines is not None and len(lines):
        lines = lines.copy()
        lines["order_ts"] = pd.to_datetime(lines.order_ts)
        if lines.order_ts.dt.tz is not None:
            lines["order_ts"] = lines.order_ts.dt.tz_localize(None)
        last_month = lines.order_ts.max().to_period("M") - 1           # the last full month
        lines = lines[lines.order_ts.dt.to_period("M") <= last_month]
        factor = _price_factor(ws, lines)
        c, years = buyers_vs_rupees(lines, meta, factor, last_month)
        checks += [c, entry_price(lines, last_month)]
        c12 = None
        if camp is not None:
            cm = pd.PeriodIndex(camp.month, freq="M")
            c12 = camp[(cm > last_month - 12) & (cm <= last_month)]
        checks += [product_lines(lines, c12, last_month), existing_customers(lines, ws.meta, last_month),
                   tracking_tags(lines, last_month), payment_mix(lines, root, last_month)]
        spend12 = float(meta[(meta.mp > last_month - 12) & (meta.mp <= last_month)].spend.sum()) if meta is not None else 0.0
    else:
        checks.append(_check("buyers_vs_rupees", "unknown", "info", "No order lines: buyers cannot be counted."))
        spend12 = float(meta.spend.tail(12).sum()) if meta is not None else 0.0
    con = None
    db = root / "warehouse.duckdb"
    if db.exists():
        from core.memory.warehouse import connect
        try:
            con = connect(db, read_only=True)
        except Exception:
            con = None
    try:
        checks.append(incrementality(con, spend12, root))
    finally:
        if con is not None:
            con.close()
    checks += [view_through(ws.meta), audience_sizes(ws.meta, reach), stated_numbers(root, brain, be), goal_floor(root)]
    checks.sort(key=lambda c: (c["status"] != "flag", SEV.get(c["severity"], 9)))
    flags = [c for c in checks if c["status"] == "flag"]
    res = {"status": "OK", "margin_mode": prov.margin_mode, "breakeven_roas": be, "years": years, "checks": checks,
           "flags": len(flags), "say": [f"[{c['severity']}] {c['finding']}" for c in flags]}
    p = root / OUT
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(res, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return res


if __name__ == "__main__":
    r = run(sys.argv[1])
    print("\n".join(r["say"]) or "no blindspots flagged")
