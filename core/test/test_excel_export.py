"""Tests for core/console/excel_export.py and GET /api/export/excel."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from openpyxl import load_workbook

from core.console import excel_export


def _fake_bundle(*, founder_mode: bool = True, nomoney: bool = False) -> dict:
    founder = {}
    if founder_mode and not nomoney:
        founder = {
            "enabled": True,
            "as_of": "2026-12-01",
            "headline": {
                "net_revenue": 250000.0,
                "gross_profit": 180000.0,
                "contribution": 140000.0,
                "contribution_after_marketing": 25000.0,
                "net_income": 18000.0,
                "net_income_if_weight_disputes_refunded": 20000.0,
                "cac_meta": 920.0,
                "breakeven_cac": 1150.0,
                "breakeven_roas": 2.15,
                "rto_rate": {"cod": 0.11, "prepaid": 0.02},
                "orders_open": 12,
                "cod_receivable": 18500.0,
            },
            "income_statement": {
                "months": ["2026-10", "2026-11"],
                "lines": [
                    {"key": "gross_sales", "label": "Gross sales (incl. GST)", "values": {"2026-10": 150000.0, "2026-11": 180000.0}, "total": 330000.0, "basis": "fact", "level": 0, "kind": "revenue", "sign": 1, "pct_of_net_revenue": 1.32},
                    {"key": "gst_collected", "label": "GST collected", "values": {"2026-10": 22000.0, "2026-11": 28000.0}, "total": 50000.0, "basis": "estimate", "level": 1, "kind": "cost", "sign": -1, "pct_of_net_revenue": 0.20},
                    {"key": "net_revenue", "label": "Net revenue", "values": {"2026-10": 115000.0, "2026-11": 135000.0}, "total": 250000.0, "basis": "fact", "level": 0, "kind": "subtotal", "sign": 1, "pct_of_net_revenue": 1.0},
                    {"key": "net_income", "label": "Net income", "values": {"2026-10": 6000.0, "2026-11": 12000.0}, "total": 18000.0, "basis": "estimate", "level": 0, "kind": "subtotal", "sign": 1, "pct_of_net_revenue": 0.072},
                ],
            },
            "balance_sheet": {
                "as_of": "2026-12-01",
                "assets": [
                    {"key": "cash", "label": "Cash", "value": 45000.0, "basis": "estimate"},
                    {"key": "inventory", "label": "Inventory at cost", "value": 30000.0, "basis": "fact"},
                ],
                "liabilities": [
                    {"key": "loans", "label": "Loans", "value": 15000.0, "basis": "owner"},
                ],
                "equity": [
                    {"key": "founder_equity", "label": "Founder money in", "value": 42000.0, "basis": "owner"},
                    {"key": "retained_earnings", "label": "Retained earnings", "value": 18000.0, "basis": "estimate"},
                ],
                "totals": {"assets": 75000.0, "liabilities": 15000.0, "equity": 60000.0},
                "check": 0.0,
            },
            "cash_flow": {
                "months": ["2026-10", "2026-11"],
                "opening_cash": 10000.0,
                "closing_cash": {"2026-10": 25000.0, "2026-11": 45000.0},
                "lines": [
                    {"key": "cash_in_prepaid", "label": "Prepaid orders", "values": {"2026-10": 60000.0, "2026-11": 75000.0}, "total": 135000.0, "kind": "revenue", "level": 1, "sign": 1, "basis": "fact"},
                    {"key": "meta_ads", "label": "Meta ads", "values": {"2026-10": 45000.0, "2026-11": 55000.0}, "total": 100000.0, "kind": "cost", "level": 1, "sign": -1, "basis": "fact"},
                ],
            },
            "gst": {
                "months": ["2026-10", "2026-11"],
                "lines": [
                    {"key": "output_gst", "label": "Output GST", "values": {"2026-10": 22000.0, "2026-11": 28000.0}, "total": 50000.0, "kind": "revenue", "basis": "estimate"},
                    {"key": "itc_ads", "label": "Input credit: Meta ads", "values": {"2026-10": 8000.0, "2026-11": 10000.0}, "total": 18000.0, "kind": "cost", "sign": -1, "basis": "fact"},
                ],
            },
            "unit_economics": {
                "windows": ["last_14d", "all_time"],
                "by_mode": {
                    "prepaid": {
                        "all_time": {"orders": 50, "price": 2500.0, "discount": 100.0, "gst": 366.0, "net_revenue": 2034.0, "cogs": 500.0, "shipping": 210.0, "gateway": 50.0, "platform": 40.0, "rto_cost": 5.0, "contribution": 1229.0, "cac_meta": 920.0, "contribution_after_marketing": 309.0},
                    },
                },
            },
            "break_even": {
                "basis": "Economic contribution per order.",
                "blended": {"orders": 100, "from": "2026-10-01", "to": "2026-11-30", "contribution_per_order": 1150.0, "cac": 1150.0, "roas": 2.15},
            },
            "orders": [
                {"order": "#1001", "date": "2026-11-28", "mode": "prepaid", "status": "delivered", "outcome": "delivered", "products": "Starter Kit x1", "gross_price": 2500.0, "discount": 100.0, "gst": 366.0, "net_revenue": 2034.0, "cogs": 500.0, "shipping": 210.0, "gateway": 50.0, "platform_fee": 40.0, "contribution": 1234.0, "state": "Karnataka", "courier": "BlueDart", "excluded": False},
            ],
            "cogs": {
                "bom": [{"component": "main_unit", "unit": "pc", "unit_cost": 460.0, "pieces_per_kit": 1.0, "kit_line_cost": 460.0, "source": "bom.csv"}],
                "recipes": [{"product": "Starter Kit", "is_kit": True, "unit_cogs": 500.0, "components": [{"component": "main_unit", "qty": 1, "cost": 460.0}]}],
            },
        }

    return {
        "brand": {"id": "demo-brand", "name": "Demo Brand", "currency": "INR", "founder_mode": founder_mode, "data_to": "2026-11-30"},
        "from": "2026-11-01",
        "to": "2026-11-30",
        "founder_all_time": True,
        "today": {
            "from": "2026-11-01",
            "to": "2026-11-30",
            "prev_from": "2026-10-02",
            "prev_to": "2026-10-31",
            "breakeven_roas": 2.15,
            "includes_today": True,
            "kpis": {
                "spend": 100000.0, "revenue": 320000.0, "roas": 3.2, "purchases": 120.0, "cpa": 833.33,
                "gross_profit": 176000.0, "profit_after_ads": 76000.0, "profit_roas": 1.76,
                "cpm": 140.0, "cpc": 4.2, "aov": 2666.67, "impressions": 714285.0, "reach": 500000.0,
                "frequency": 1.43, "link_clicks": 23809.0, "ctr": 3.33, "lpv": 18000.0, "atc": 540.0, "ic": 300.0, "cvr": 0.50, "lpv_cvr": 0.67,
            },
            "previous": {"spend": 90000.0, "revenue": 250000.0, "roas": 2.78, "purchases": 95.0, "gross_profit": 137500.0, "profit_after_ads": 47500.0, "profit_roas": 1.53},
            "change": {"spend": 0.111, "revenue": 0.28, "roas": 0.151, "profit_roas": 0.15},
            "store": {"revenue": 410000.0, "orders": 155},
        },
        "profit": {} if nomoney else {
            "breakeven_roas": 2.15,
            "margin_tier": "POAS_EXACT",
            "gp_rate": 0.55,
            "how": "Exact SKU costs",
            "totals": {"spend": 100000.0, "purchase_value": 320000.0, "roas": 3.2, "gross_profit": 176000.0, "profit_after_ads": 76000.0, "profit_roas": 1.76, "store_revenue": 410000.0, "store_orders": 155, "mer": 4.10, "purchases": 120},
            "campaigns": [],
        },
        "founder": founder,
        "campaigns_mgr": {
            "rows": [
                {"id": "111", "name": "TOF - Broad Scaling", "effective": "ACTIVE", "budget": 3500.0, "spend": 70000.0, "purchase_value": 245000.0, "roas": 3.5, "poas": 1.92, "purchases": 90, "cpa": 777.78, "aov": 2722.22, "impressions": 500000, "link_clicks": 17000, "ctr": 3.4, "cpc": 4.12, "cpm": 140.0, "landing_page_views": 13000, "add_to_cart": 400},
                {"id": "222", "name": "BOF - Catalog", "effective": "ACTIVE", "budget": 1500.0, "spend": 30000.0, "purchase_value": 75000.0, "roas": 2.5, "poas": 1.38, "purchases": 30, "cpa": 1000.0, "aov": 2500.0, "impressions": 214285, "link_clicks": 6809, "ctr": 3.18, "cpc": 4.41, "cpm": 140.0, "landing_page_views": 5000, "add_to_cart": 140},
            ],
        },
        "adsets_mgr": {
            "rows": [
                {"id": "a1", "campaign_id": "111", "name": "Broad 25-54", "effective": "ACTIVE", "budget": 3500.0, "spend": 70000.0, "purchase_value": 245000.0, "roas": 3.5, "poas": 1.92, "purchases": 90, "cpa": 777.78, "aov": 2722.22, "impressions": 500000, "link_clicks": 17000, "ctr": 3.4, "cpc": 4.12, "cpm": 140.0},
            ],
        },
        "mix": {
            "ready": True,
            "note": "Blended MER across all store orders.",
            "windows": {
                "7": {"days": 7, "from": "2026-11-24", "to": "2026-11-30", "store_revenue": 105000.0, "store_orders": 40, "meta_spend": 25000.0, "total_spend": 25000.0, "mer": 4.2, "meta_share": 1.0, "meta_claimed_value": 82000.0, "meta_claimed_purchases": 31, "meta_roas_claimed": 3.28, "claimed_vs_store": 0.781, "unclaimed_revenue": 23000.0},
            },
        },
        "analysis": {
            "window": {"from": "2026-11-01", "to": "2026-11-30"},
            "sections": [
                {
                    "id": "audiences",
                    "title": "Audiences",
                    "takeaway": "Broad outperforms interest targeting by 1.4x.",
                    "table": {
                        "columns": ["Audience", "Spend", "Share of spend", "Purchases", "Cost per purchase", "ROAS", "POAS", "Confidence"],
                        "rows": [["Broad", 70000, 70.0, 90, 778, 3.5, 1.92, "strong"]],
                    },
                    "findings": [{"text": "Broad delivers strong POAS.", "metric": "poas", "value": 1.92, "baseline": 1.76, "effect_week_inr": 4500, "direction": "good", "confidence": "strong"}],
                },
            ],
        },
        "plan": {"metric": "poas", "blueprints": [{"title": "Scale Broad Winner", "kind": "scale", "audience": "Broad 25-54", "effect_week_inr": 8000, "why": "Strong POAS headroom"}]},
        "value_rules": {"adsets": [{"campaign_name": "TOF - Broad Scaling", "adset_name": "Broad 25-54", "status": "ready", "spend_30d": 70000.0, "rules": [{"segment": "Female 25-34", "adjustment": 0.2, "why": "+22% higher POAS"}]}]},
        "actions": {"items": [{"ticket_id": "T-1", "status": "waiting", "action": "scale", "level": "campaign", "entity": "TOF - Broad Scaling", "title": "Raise budget +20%", "why": "POAS 1.92x > 1.0x", "facts": ["90 purchases"]}]},
        "pacing": {"month": "2026-11", "as_of": "2026-11-30", "takeaway": "On pace.", "spend": {"target": 110000, "to_date": 100000, "pace_to_date": 106000, "projected": 103000, "gap": -7000, "gap_pct": -0.064, "run_rate_day": 3333, "need_day": 10000}},
        "lift": {"ready": True, "factor": {"value": 1.0, "confirmed": False}, "suggested_factor": 0.92, "estimate": {"iroas": 2.9, "low": 2.4, "high": 3.4, "confidence": "medium", "label": "Natural experiments"}, "roas_view": {"meta_roas_30d": 3.2, "true_roas_30d": 3.2, "if_suggested": 2.94, "breakeven_roas": 2.15}},
        "costs": {} if nomoney else {
            "assumptions": [{"key": "tax_pct_included_in_price", "value": 18.0, "unit": "%", "basis": "Standard GST"}],
            "margins": [{"product_group": "Core", "product_type": "Kit", "gross_margin_pct": 55.0, "basis": "Measured"}],
            "skus": [{"sku": "SKU-1", "title": "Starter Kit", "group": "Core", "type": "Kit", "unit_cost": 500.0, "units_sold": 120, "revenue": 320000.0}],
        },
        "shipping": {
            "connected": True,
            "summary": {"from": "2026-11-01", "to": "2026-11-30", "orders": 155, "finished": 143, "delivered": 130, "rto": 13, "in_transit": 12, "rto_rate": 0.091, "cod_orders": 90, "cod_rto_rate": 0.11, "money_lost": 3900.0},
            "by": {"payment_mode": [{"key": "cod", "label": "COD", "orders": 90, "open": 8, "delivered": 72, "rto": 10, "rto_rate": 0.122, "cod_orders": 90, "cod_rto_rate": 0.122, "money_lost": 3000.0}]},
        },
        "inputs": {"configured": False} if nomoney else {"configured": True, "materials": [{"key": "resin", "name": "Resin", "unit": "kg", "qty_unit": "g", "qty_per_price_unit": 1000.0, "booked": True}], "hedges": []},
        "stock": {"configured": False, "empty": True},
    }


def test_complete_workbook_founder_mode(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(excel_export, "_load_bundle", lambda root, f, t, sc, nm, founder_period="auto": _fake_bundle(founder_mode=True, nomoney=nm))
    data, mime, fname = excel_export.build_workbook(tmp_path, from_day="2026-11-01", to_day="2026-11-30", scope="all")

    assert mime == excel_export.XLSX_MIME
    assert data[:4] == b"PK\x03\x04"
    assert fname == "demo-brand-complete-report-2026-11-01-to-2026-11-30.xlsx"

    wb = load_workbook(io.BytesIO(data), data_only=False)
    names = wb.sheetnames
    for expected in (
        "Executive Summary",
        "P&L Statement",
        "Balance Sheet",
        "Cash Flow",
        "GST Summary",
        "Unit Economics",
        "Campaigns (ROAS & POAS)",
        "Ad Sets",
        "Profit & Funnel",
        "Channels Mix & MER",
        "Deep Analysis",
        "Actions & Levers",
        "Pacing & Lift",
        "COGS & Margins",
        "Shipping & RTO",
        "Input Costs & Stock",
        "Orders Ledger",
    ):
        assert expected in names, f"Missing sheet {expected}"

    # Verify Balance Sheet contains live SUM and tie-out formula
    bs_ws = wb["Balance Sheet"]
    bs_values = [bs_ws.cell(r, 2).value for r in range(1, bs_ws.max_row + 1)]
    assert any(isinstance(v, str) and v.startswith("=SUM(") for v in bs_values)
    assert any(isinstance(v, str) and v.startswith("=ROUND(") for v in bs_values)

    # Verify Campaigns sheet has live SUM & IFERROR ROAS/POAS formulas
    camp_ws = wb["Campaigns (ROAS & POAS)"]
    tot_row = camp_ws.max_row
    assert str(camp_ws.cell(tot_row, 1).value).startswith("TOTAL")
    assert str(camp_ws.cell(tot_row, 4).value).startswith("=SUM(")
    assert str(camp_ws.cell(tot_row, 6).value).startswith("=IFERROR(")
    assert str(camp_ws.cell(tot_row, 9).value).startswith("=IFERROR(")

    # Verify Executive Summary TOC contains hyperlinks to every included sheet
    ex_ws = wb["Executive Summary"]
    links = [ex_ws.cell(r, 4).value for r in range(1, ex_ws.max_row + 1) if isinstance(ex_ws.cell(r, 4).value, str) and ex_ws.cell(r, 4).value.startswith("=HYPERLINK(")]
    assert len(links) == len(names) - 1


def test_nomoney_strips_financials_and_profit_columns(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(excel_export, "_load_bundle", lambda root, f, t, sc, nm, founder_period="auto": _fake_bundle(founder_mode=True, nomoney=nm))
    data, _, _ = excel_export.build_workbook(tmp_path, from_day="2026-11-01", to_day="2026-11-30", scope="all", nomoney=True)
    wb = load_workbook(io.BytesIO(data), data_only=False)

    for forbidden in ("P&L Statement", "Balance Sheet", "Cash Flow", "GST Summary", "Unit Economics", "COGS & Margins", "Orders Ledger", "Input Costs & Stock"):
        assert forbidden not in wb.sheetnames

    # Campaigns header must NOT contain POAS or Gross Profit
    assert "Campaigns (ROAS)" in wb.sheetnames
    camp_ws = wb["Campaigns (ROAS)"]
    headers = [camp_ws.cell(4, c).value for c in range(1, camp_ws.max_column + 1)]
    assert "ROAS" in headers
    assert "POAS" not in headers
    assert "Gross Profit" not in headers
    assert "Profit After Ads" not in headers

    # Deep Analysis must omit POAS column
    an_ws = wb["Deep Analysis"]
    all_cells = [str(an_ws.cell(r, c).value or "") for r in range(1, an_ws.max_row + 1) for c in range(1, an_ws.max_column + 1)]
    assert "POAS" not in all_cells


def test_scopes_and_invalid_scope(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(excel_export, "_load_bundle", lambda root, f, t, sc, nm, founder_period="auto": _fake_bundle(founder_mode=True, nomoney=nm))

    for scope, must_have, must_skip in (
        ("executive", {"Executive Summary", "Campaigns (ROAS & POAS)", "Channels Mix & MER"}, {"P&L Statement", "Balance Sheet"}),
        ("financials", {"Executive Summary", "P&L Statement", "Balance Sheet", "Cash Flow", "Orders Ledger"}, {"Deep Analysis"}),
        ("analysis", {"Executive Summary", "Deep Analysis", "Actions & Levers", "Pacing & Lift"}, {"Balance Sheet", "Orders Ledger"}),
        ("operations", {"Executive Summary", "COGS & Margins", "Shipping & RTO"}, {"Balance Sheet", "Deep Analysis"}),
    ):
        data, _, fname = excel_export.build_workbook(tmp_path, scope=scope)
        wb = load_workbook(io.BytesIO(data), data_only=False)
        assert must_have.issubset(set(wb.sheetnames)), f"Scope {scope} missing {must_have - set(wb.sheetnames)}"
        assert not (must_skip & set(wb.sheetnames)), f"Scope {scope} should skip {must_skip & set(wb.sheetnames)}"
        assert f"-{scope}-" in fname

    with pytest.raises(ValueError, match="Unknown export scope"):
        excel_export.build_workbook(tmp_path, scope="unknown_pack")


def test_http_export_excel_route(monkeypatch, tmp_path: Path):
    import http.client
    import threading
    from core.console import serve

    brand_dir = tmp_path / "clients" / "demo-brand"
    brand_dir.mkdir(parents=True)
    monkeypatch.setattr(excel_export, "_load_bundle", lambda root, f, t, sc, nm, founder_period="auto": _fake_bundle(founder_mode=True, nomoney=nm))

    httpd = serve.make_server(brand_dir, port=0, host="127.0.0.1")
    port = httpd.server_address[1]
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", "/api/export/excel?scope=all&from=2026-11-01&to=2026-11-30&founder_period=all")
        resp = conn.getresponse()
        body = resp.read()
        ctype = resp.getheader("Content-Type") or ""
        cdisp = resp.getheader("Content-Disposition") or ""
        xbrand = resp.getheader("X-Brand-Id") or ""
        conn.close()

        assert resp.status == 200
        assert ctype == excel_export.XLSX_MIME
        assert "charset" not in ctype.lower()
        assert ".xlsx" in cdisp
        assert xbrand == "demo-brand"
        assert body[:4] == b"PK\x03\x04"

        wb = load_workbook(io.BytesIO(body), data_only=False)
        assert "Executive Summary" in wb.sheetnames
        assert "Balance Sheet" in wb.sheetnames
        assert "Campaigns (ROAS & POAS)" in wb.sheetnames
    finally:
        httpd.shutdown()
        httpd.server_close()

