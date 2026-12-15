"""Canonical Numbers & Cross-Screen Consistency Engine.

Single backend gatekeeper that:
  1. Applies one canonical live-today overlay (Meta account, Meta campaigns, Store totals) so Overview
     (`api.today`), Profit (`api.profit`), Ads Manager, and Founder always read the exact same numbers
     for any date window [from, to].
  2. Verifies 10 hard mathematical & cross-screen invariants across Overview, Profit, Warehouse, and
     Founder P&L / Balance Sheet / Passbook / RTO economics.
  3. Exposes `GET /api/desk/verify?from=&to=` (or `?windows=standard` for Today, Yesterday, 7d, 30d)
     and writes `outputs/sync/last_verify.json` after live refreshes so silent drift is impossible.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from core.console.desk_routes import get as route_get
from core.engine import currency as _cur


# ------------------------------------------------------------------ 1. Canonical live-today overlay

def live_snapshot(root: Path, frm: str, to: str, *, today_str: str | None = None) -> tuple[bool, dict | None, dict]:
    """Return (includes_today, fresh_snapshot_or_none, raw_snap_info) for a date range [frm, to]."""
    from core.console import live_today
    today_s = today_str or str(pd.Timestamp.today().date())
    inc = bool(str(frm)[:10] <= today_s <= str(to)[:10])
    if not inc:
        return False, None, {}
    info = live_today.snapshot(Path(root))
    snap = info.get("snapshot") if isinstance(info, dict) and info.get("fresh") else None
    return True, (snap if isinstance(snap, dict) else None), (info if isinstance(info, dict) else {})


def overlay_meta_account(df: pd.DataFrame, snap: dict | None, today_str: str, *, extra_cols: tuple[str, ...] = ()) -> pd.DataFrame:
    """Replace today's stale/missing account-level Meta row with live_today.json when live spend is fresher."""
    if not isinstance(snap, dict):
        return df
    from core.console import live_today
    lm = snap.get("meta") or {}
    if not lm:
        return df
    lm = live_today.reconcile_snapshot_meta(lm, snap.get("campaigns") or [])
    out = df.copy()
    if not out.empty:
        out["date"] = pd.to_datetime(out["date"]).dt.strftime("%Y-%m-%d")
    has_today = (not out.empty) and bool((out["date"] == today_str).any())
    wh_spend = float(out.loc[out["date"] == today_str, "spend"].sum()) if has_today else 0.0
    live_spend = float(lm.get("spend") or 0.0)
    if (not has_today) or (live_spend > wh_spend):
        if has_today:
            out = out[out["date"] != today_str].copy()
        row = {
            "date": today_str,
            "spend": live_spend,
            "purchase_value": float(lm.get("revenue") or 0.0),
        }
        for col in ("purchases", "impressions", "link_clicks"):
            if col in out.columns or col in extra_cols:
                row[col] = float(lm.get(col) or 0.0)
        if "is_promo_day" in out.columns or "is_promo_day" in extra_cols:
            row["is_promo_day"] = False
        for c in extra_cols:
            row.setdefault(c, 0.0)
        for c in out.columns:
            row.setdefault(c, 0.0)
        out = pd.concat([out, pd.DataFrame([row])], ignore_index=True)
        out = out.sort_values("date").reset_index(drop=True)
    return out


def overlay_meta_campaigns(df: pd.DataFrame, snap: dict | None, today_str: str) -> pd.DataFrame:
    """Replace today's stale/missing campaign-level Meta rows with live_today.json campaigns when fresher."""
    if not isinstance(snap, dict):
        return df
    live_camps = snap.get("campaigns") or []
    if not live_camps:
        return df
    out = df.copy()
    if not out.empty:
        out["date"] = pd.to_datetime(out["date"]).dt.strftime("%Y-%m-%d")
    has_today = (not out.empty) and bool((out["date"] == today_str).any())
    wh_spend = float(out.loc[out["date"] == today_str, "spend"].sum()) if has_today else 0.0
    lc_spend = sum(float(c.get("spend") or 0.0) for c in live_camps if isinstance(c, dict))
    if (not has_today) or (lc_spend > wh_spend):
        if has_today:
            out = out[out["date"] != today_str].copy()
        rows = [{
            "date": today_str,
            "campaign_id": str(c.get("id") or ""),
            "campaign": str(c.get("name") or c.get("id") or ""),
            "spend": float(c.get("spend") or 0.0),
            "impressions": float(c.get("impressions") or 0.0),
            "reach": float(c.get("reach") or 0.0),
            "link_clicks": float(c.get("link_clicks") or 0.0),
            "landing_page_views": float(c.get("landing_page_views") or 0.0),
            "add_to_cart": float(c.get("add_to_cart") or 0.0),
            "initiate_checkout": 0.0,
            "purchases": float(c.get("purchases") or 0.0),
            "purchase_value": float(c.get("purchase_value") if c.get("purchase_value") is not None else (c.get("revenue") or 0.0)),
            "is_promo_day": False,
        } for c in live_camps if isinstance(c, dict) and c.get("id")]
        if rows:
            out = pd.concat([out, pd.DataFrame(rows)], ignore_index=True)
    return out


def overlay_store_daily(df: pd.DataFrame, snap: dict | None, today_str: str, gp_rate: float | None) -> pd.DataFrame:
    """Replace today's stale/missing store daily row with live_today.json store totals when fresher."""
    if not isinstance(snap, dict):
        return df
    ls = snap.get("store")
    if not isinstance(ls, dict) or ls.get("revenue") is None:
        return df
    out = df.copy()
    if not out.empty:
        out["date"] = pd.to_datetime(out["date"]).dt.strftime("%Y-%m-%d")
    has_today = (not out.empty) and bool((out["date"] == today_str).any())
    wh_rev = float(out.loc[out["date"] == today_str, "revenue"].sum()) if has_today else 0.0
    wh_ord = float(out.loc[out["date"] == today_str, "orders"].sum()) if has_today else 0.0
    l_rev = float(ls.get("revenue") or 0.0)
    l_ord = float(ls.get("orders") or 0.0)
    if (not has_today) or (l_rev > wh_rev) or (l_ord > wh_ord):
        if has_today:
            out = out[out["date"] != today_str].copy()
        out = pd.concat([out, pd.DataFrame([{
            "date": today_str,
            "revenue": l_rev,
            "gross_profit": l_rev * float(gp_rate) if gp_rate is not None else 0.0,
            "orders": l_ord,
        }])], ignore_index=True).sort_values("date").reset_index(drop=True)
    return out


# ------------------------------------------------------------------ 2. Cross-screen invariant verifier

def _f(v) -> float:
    try:
        return float(v or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _chk(cid: str, name: str, ok: bool, expected, actual, *, tol: float = 1.0, severity: str = "error", detail: str = "") -> dict:
    diff = None
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        diff = round(float(actual) - float(expected), 2)
    return {
        "id": cid, "name": name, "ok": bool(ok), "severity": "ok" if ok else severity,
        "expected": expected, "actual": actual, "diff": diff, "tolerance": tol, "detail": detail,
    }


def verify_window(root: Path, frm: str, to: str) -> dict:
    """Verify mathematical and cross-screen consistency across Overview, Profit, and Founder for [frm, to]."""
    from core.console import api, founder_routes

    root = Path(root)
    today_s = date.today().isoformat()
    ov = api.today(root, frm, to)
    pf = api.profit(root, frm, to)
    checks: list[dict] = []

    ov_k, pf_t = ov.get("kpis") or {}, pf.get("totals") or {}
    ov_st = ov.get("store") or {}

    # 1. Meta Spend parity: Overview vs Profit
    ov_sp, pf_sp = _f(ov_k.get("spend")), _f(pf_t.get("spend"))
    checks.append(_chk(
        "meta_spend_parity", "Overview vs Profit: Meta spend",
        abs(ov_sp - pf_sp) <= 2.0, round(ov_sp, 2), round(pf_sp, 2), tol=2.0,
        detail="Overview and Profit must report identical Meta spend for the same date range.",
    ))

    # 2. Meta Revenue parity: Overview vs Profit
    ov_mr, pf_mr = _f(ov_k.get("revenue")), _f(pf_t.get("purchase_value"))
    checks.append(_chk(
        "meta_revenue_parity", "Overview vs Profit: Meta revenue",
        abs(ov_mr - pf_mr) <= 2.0, round(ov_mr, 2), round(pf_mr, 2), tol=2.0,
        detail="Overview and Profit must report identical Meta-attributed sales.",
    ))

    # 3. Meta Purchases parity: Overview vs Profit
    ov_mp, pf_mp = _f(ov_k.get("purchases")), _f(pf_t.get("purchases"))
    checks.append(_chk(
        "meta_purchases_parity", "Overview vs Profit: Meta purchases",
        abs(ov_mp - pf_mp) <= 0.5, round(ov_mp, 2), round(pf_mp, 2), tol=0.5,
        detail="Overview and Profit must report identical Meta purchase counts.",
    ))

    # 4. Store Revenue parity: Overview vs Profit
    ov_sr, pf_sr = _f(ov_st.get("revenue")), _f(pf_t.get("store_revenue"))
    checks.append(_chk(
        "store_revenue_parity", "Overview vs Profit: Store revenue",
        abs(ov_sr - pf_sr) <= 2.0, round(ov_sr, 2), round(pf_sr, 2), tol=2.0,
        detail="Overview and Profit must report identical store sales for the same dates.",
    ))

    # 5. Store Orders parity: Overview vs Profit
    ov_so, pf_so = _f(ov_st.get("orders")), _f(pf_t.get("store_orders"))
    checks.append(_chk(
        "store_orders_parity", "Overview vs Profit: Store orders",
        abs(ov_so - pf_so) <= 0.5, round(ov_so, 2), round(pf_so, 2), tol=0.5,
        detail="Overview and Profit must report identical store order counts.",
    ))

    founder_summary = None
    if founder_routes.founder_on(root):
        fr = founder_routes.build_report(root, frm, to)
        if fr.get("enabled"):
            h = fr.get("headline") or {}
            t = {ln["key"]: _f(ln.get("total")) for ln in (fr.get("income_statement") or {}).get("lines") or []}
            founder_summary = {
                "gross_sales": t.get("gross_sales", 0.0),
                "net_revenue": h.get("net_revenue"),
                "gross_profit": h.get("gross_profit"),
                "profit_after_ads": h.get("contribution_after_marketing"),
                "fixed_costs": h.get("fixed_costs_total"),
                "net_income": h.get("net_income"),
                "orders_real": h.get("orders_real"),
                "meta_spend": h.get("meta_spend"),
            }

            # 6. Founder vs Overview Meta spend parity
            fd_sp = _f(h.get("meta_spend"))
            checks.append(_chk(
                "founder_meta_spend_parity", "Overview vs Founder: Meta spend",
                abs(ov_sp - fd_sp) <= 2.0, round(ov_sp, 2), round(fd_sp, 2), tol=2.0,
                detail="Founder P&L Meta spend must match Overview Meta spend.",
            ))

            # 7. Founder P&L waterfall identities (every subtotal ties to the paisa)
            net_rev_calc = t.get("gross_sales", 0.0) - t.get("discounts", 0.0) - t.get("returns", 0.0) - t.get("gst_collected", 0.0)
            gp_calc = t.get("net_revenue", 0.0) - t.get("cogs", 0.0)
            contrib_calc = gp_calc - t.get("shipping", 0.0) - t.get("cod_remittance_fee", 0.0) - t.get("payment_fees", 0.0) - t.get("platform_fees", 0.0)
            mkt = t.get("marketing_meta", 0.0) + t.get("marketing_influencer", 0.0) + t.get("marketing_other", 0.0)
            cam_calc = contrib_calc - mkt
            opex_sum = sum(t.get(k, 0.0) for k in ("opex_employees", "opex_software", "opex_rent", "opex_professional", "opex_other", "opex_one_off"))
            ni_calc = cam_calc - opex_sum - t.get("depreciation", 0.0) - t.get("income_tax", 0.0)
            max_err = max(
                abs(net_rev_calc - t.get("net_revenue", 0.0)),
                abs(gp_calc - t.get("gross_profit", 0.0)),
                abs(contrib_calc - t.get("contribution", 0.0)),
                abs(cam_calc - t.get("contribution_after_marketing", 0.0)),
                abs(ni_calc - t.get("net_income", 0.0)),
            )
            checks.append(_chk(
                "founder_pnl_identity", "Founder P&L waterfall identity",
                max_err <= 0.10, 0.0, round(max_err, 2), tol=0.10,
                detail="Gross -> Net revenue -> Gross profit -> Contribution -> Profit after ads -> Net income must tie exactly.",
            ))

            # 8. Balance sheet check == 0
            bs_chk = abs(_f((fr.get("balance_sheet") or {}).get("check")))
            checks.append(_chk(
                "balance_sheet_identity", "Balance sheet (Assets = Liabilities + Equity)",
                bs_chk <= 0.05, 0.0, round(bs_chk, 2), tol=0.05,
                detail="Assets minus liabilities minus equity must equal 0.00.",
            ))

            # 9. Courier passbook reconciliation (when available)
            rec = ((fr.get("shipping") or {}).get("reconciliation") or {})
            if rec.get("available"):
                diff = abs(_f(rec.get("difference")))
                checks.append(_chk(
                    "courier_passbook_tie", "Courier passbook vs booked shipping",
                    diff <= 0.50, 0.0, round(diff, 2), tol=0.50,
                    detail="Every passbook line must reconcile against booked shipping.",
                ))

            # 10. RTO economics invariant: returned orders owe ₹0 GST, collect ₹0, recover COGS
            bad_rto = []
            for o in fr.get("orders") or []:
                if o.get("outcome") == "rto":
                    if abs(_f(o.get("collected"))) > 0.01 or abs(_f(o.get("gst"))) > 0.01 or abs(_f(o.get("net_revenue"))) > 0.01:
                        bad_rto.append(o.get("order"))
            checks.append(_chk(
                "rto_economics_identity", f"Return packages: {_cur.sym()}0 collected, {_cur.sym()}0 GST owed, stock recovered",
                len(bad_rto) == 0, 0, len(bad_rto), tol=0,
                detail=f"Returned (RTO) orders must have {_cur.sym()}0 collected, {_cur.sym()}0 GST owed, and only freight as loss."
                       + (f" Offending: {', '.join(map(str, bad_rto[:5]))}" if bad_rto else ""),
            ))

            # 11. Live-today store freshness vs Meta purchases (catches stale store pull immediately!)
            if frm <= today_s <= to:
                inc_today, snap, _ = live_snapshot(root, frm, to, today_str=today_s)
                if inc_today and isinstance(snap, dict):
                    st_live = snap.get("store")
                    st_note = snap.get("store_note") or ""
                    meta_today_pu = _f((snap.get("meta") or {}).get("purchases"))
                    today_orders = sum(1 for o in (fr.get("orders") or []) if o.get("date") == today_s and not o.get("excluded") and o.get("outcome") != "cancelled")
                    stale_store = (st_live is None and meta_today_pu > today_orders)
                    checks.append(_chk(
                        "live_store_freshness", "Live today: Store orders synced with Meta",
                        not stale_store,
                        f">= {int(meta_today_pu)} store orders (live)",
                        f"{today_orders} landed store orders" + (f" ({st_note})" if st_note else ""),
                        tol=0, severity="warn",
                        detail="Store orders for today are behind live Meta purchases; reconnect the store connector and click Refresh.",
                    ))

    errors = [c for c in checks if not c["ok"] and c["severity"] == "error"]
    warnings = [c for c in checks if not c["ok"] and c["severity"] == "warn"]
    return {
        "ok": len(errors) == 0,
        "clean": len(errors) == 0 and len(warnings) == 0,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "brand": root.name,
        "from": frm,
        "to": to,
        "errors": len(errors),
        "warnings": len(warnings),
        "checks": checks,
        "canonical": {
            "overview": {"meta_spend": ov_sp, "meta_revenue": ov_mr, "meta_purchases": ov_mp, "store_revenue": ov_sr, "store_orders": ov_so},
            "profit": {"meta_spend": pf_sp, "meta_revenue": pf_mr, "meta_purchases": pf_mp, "store_revenue": pf_sr, "store_orders": pf_so},
            "founder": founder_summary,
        },
    }


def verify_standard_windows(root: Path, *, today: date | None = None) -> dict:
    """Verify Today, Yesterday, Last 7 days, and Last 30 days in one call."""
    t = today or date.today()
    y = t - timedelta(days=1)
    wins = {
        "today": (t.isoformat(), t.isoformat()),
        "yesterday": (y.isoformat(), y.isoformat()),
        "7d": ((y - timedelta(days=6)).isoformat(), y.isoformat()),
        "30d": ((y - timedelta(days=29)).isoformat(), y.isoformat()),
    }
    results = {name: verify_window(root, a, b) for name, (a, b) in wins.items()}
    return {
        "ok": all(r["ok"] for r in results.values()),
        "clean": all(r["clean"] for r in results.values()),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "brand": Path(root).name,
        "windows": results,
    }


def write_last_verify(root: Path) -> dict | None:
    """Run standard-window verification and persist outputs/sync/last_verify.json (best-effort)."""
    root = Path(root)
    try:
        res = verify_standard_windows(root)
        p = root / "outputs" / "sync" / "last_verify.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        return res
    except Exception:
        return None


@route_get("desk/verify")
def _r_verify(root, q, ctx):
    if ctx.get("nomoney"):
        return {"ok": False, "why": "Hidden when costs and profit are private."}
    if (q.get("windows") or "").strip().lower() in ("standard", "all"):
        return verify_standard_windows(root)
    frm = (q.get("from") or q.get("start") or "").strip()
    to = (q.get("to") or q.get("end") or "").strip()
    if not (frm and to):
        y = (date.today() - timedelta(days=1)).isoformat()
        frm, to = y, y
    return verify_window(root, frm, to)


_r_verify.nocache = True
