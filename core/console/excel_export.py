"""Formatted multi-sheet Excel (.xlsx) workbook export for the console.

Builds an executive-grade, brand-isolated, date-range-synced Excel workbook
containing all analytical, ROAS/POAS, financial (P&L, Balance Sheet, Cash Flow,
GST, Unit Economics, Orders), channel mix, deep analysis, value rules, levers,
shipping/RTO, COGS/margins, pacing, lift, and input-cost tables available for
the active brand. Deliberately omits raw day-by-day Meta ad-level dumps.

    body, ctype, fname = build_workbook(root, from_day=..., to_day=..., scope="all", nomoney=False)

Scopes:
  - "all"        Complete workbook with every available sheet for this brand
  - "executive"  Executive Summary, Campaigns (ROAS & POAS), Ad Sets, Profit & Funnel, Channels Mix
  - "financials" Executive Summary + Founder P&L, Balance Sheet, Cash Flow, GST, Unit Economics, Orders
  - "analysis"   Executive Summary + Deep Analysis (8 dimensions), Actions & Levers, Pacing & Lift
  - "operations" Executive Summary + COGS & Margins, Shipping & RTO, Input Costs & Stock

Respects `nomoney=True` strictly: financial statements, COGS, profit, GP, and POAS
columns/sheets are omitted when costs and profit are hidden for the requester.
"""

from __future__ import annotations

import io
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SCOPES = ("all", "executive", "financials", "analysis", "operations")
SCOPE_LABELS = {
    "all": "Complete Report",
    "executive": "Performance & ROAS-POAS",
    "financials": "Financial Statements",
    "analysis": "Deep Analysis & Levers",
    "operations": "COGS, Shipping & Ops",
}

CURRENCY_SYMBOLS = {
    "INR": "₹",
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "AED": "AED ",
    "AUD": "A$",
    "CAD": "C$",
    "SGD": "S$",
}

# Palette: restrained financial-executive navy & slate
NAVY_DARK = "0F172A"
NAVY_SUB = "1E293B"
NAVY_SEC = "1E3A5F"
HEADER_BG = "E2E8F0"
ZEBRA_BG = "F8FAFC"
SUBTOTAL_BG = "EEF2FF"
TOTAL_BG = "DBEAFE"
POS_BG = "DCFCE7"
NEG_BG = "FEE2E2"
WARN_BG = "FEF3C7"

INK = "0F172A"
MUTED = "475569"
EST_INK = "64748B"
POS_INK = "15803D"
NEG_INK = "B91C1C"
LINK_INK = "1D4ED8"
BORDER_LIGHT = "CBD5E1"
BORDER_MED = "94A3B8"
BORDER_DARK = "1E3A5F"

THIN_LIGHT = Side(style="thin", color=BORDER_LIGHT)
THIN_MED = Side(style="thin", color=BORDER_MED)
THIN_DARK = Side(style="thin", color=BORDER_DARK)
DOUBLE_DARK = Side(style="double", color=BORDER_DARK)

BORDER_CELL = Border(left=THIN_LIGHT, right=THIN_LIGHT, top=THIN_LIGHT, bottom=THIN_LIGHT)
BORDER_HEADER = Border(left=THIN_LIGHT, right=THIN_LIGHT, top=THIN_MED, bottom=THIN_DARK)
BORDER_SUBTOTAL = Border(top=THIN_MED, bottom=THIN_MED, left=THIN_LIGHT, right=THIN_LIGHT)
BORDER_TOTAL = Border(top=THIN_DARK, bottom=DOUBLE_DARK, left=THIN_LIGHT, right=THIN_LIGHT)

FONT_FAMILY = "Calibri"
F_TITLE = Font(name=FONT_FAMILY, size=14, bold=True, color="FFFFFF")
F_SUBTITLE = Font(name=FONT_FAMILY, size=10, italic=False, color="CBD5E1")
F_SECTION = Font(name=FONT_FAMILY, size=11, bold=True, color="FFFFFF")
F_HEADER = Font(name=FONT_FAMILY, size=10, bold=True, color=INK)
F_BODY = Font(name=FONT_FAMILY, size=10, color=INK)
F_BODY_BOLD = Font(name=FONT_FAMILY, size=10, bold=True, color=INK)
F_MUTED = Font(name=FONT_FAMILY, size=9, italic=True, color=EST_INK)
F_POS = Font(name=FONT_FAMILY, size=10, bold=True, color=POS_INK)
F_NEG = Font(name=FONT_FAMILY, size=10, bold=True, color=NEG_INK)
F_LINK = Font(name=FONT_FAMILY, size=10, bold=True, color=LINK_INK, underline="single")

FILL_TITLE = PatternFill("solid", fgColor=NAVY_DARK)
FILL_SUBTITLE = PatternFill("solid", fgColor=NAVY_SUB)
FILL_SECTION = PatternFill("solid", fgColor=NAVY_SEC)
FILL_HEADER = PatternFill("solid", fgColor=HEADER_BG)
FILL_ZEBRA = PatternFill("solid", fgColor=ZEBRA_BG)
FILL_SUBTOTAL = PatternFill("solid", fgColor=SUBTOTAL_BG)
FILL_TOTAL = PatternFill("solid", fgColor=TOTAL_BG)
FILL_POS = PatternFill("solid", fgColor=POS_BG)
FILL_NEG = PatternFill("solid", fgColor=NEG_BG)
FILL_WARN = PatternFill("solid", fgColor=WARN_BG)

AL_LEFT = Alignment(horizontal="left", vertical="center", wrap_text=False)
AL_LEFT_WRAP = Alignment(horizontal="left", vertical="center", wrap_text=True)
AL_RIGHT = Alignment(horizontal="right", vertical="center", wrap_text=False)
AL_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=False)
AL_HEADER_L = Alignment(horizontal="left", vertical="center", wrap_text=True)
AL_HEADER_R = Alignment(horizontal="right", vertical="center", wrap_text=True)
AL_HEADER_C = Alignment(horizontal="center", vertical="center", wrap_text=True)


# ------------------------------------------------------------------ formatting helpers

def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x or x in (float("inf"), float("-inf")):
        return None
    return x


def _clean_text(v: Any) -> str:
    if v is None:
        return ""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(v)).strip()


def _safe_sheet_title(wb: Workbook, title: str) -> str:
    s = re.sub(r"[\[\]:*?/\\]", "-", title).strip()[:31] or "Sheet"
    base = s
    i = 2
    while s in wb.sheetnames:
        suffix = f" ({i})"
        s = base[: 31 - len(suffix)] + suffix
        i += 1
    return s


def _money_fmt(sym: str, decimals: int = 0) -> str:
    q = f'"{sym}"'
    if decimals == 2:
        return f'{q}#,##0.00;({q}#,##0.00);"-"'
    return f'{q}#,##0;({q}#,##0);"-"'


def _money_signed_fmt(sym: str) -> str:
    q = f'"{sym}"'
    return f'+{q}#,##0;-{q}#,##0;"-"'


def _fmt_code(kind: str, sym: str) -> str | None:
    if kind == "money":
        return _money_fmt(sym, 0)
    if kind == "money2":
        return _money_fmt(sym, 2)
    if kind == "money_signed":
        return _money_signed_fmt(sym)
    if kind == "mult":
        return '0.00"×"'
    if kind == "pct":
        return "0.0%"
    if kind == "pct_signed":
        return "+0.0%;-0.0%;0.0%"
    if kind == "int":
        return "#,##0"
    if kind == "dec2":
        return "#,##0.00"
    return None


def _is_numeric_kind(kind: str) -> bool:
    return kind in ("money", "money2", "money_signed", "mult", "pct", "pct_signed", "int", "dec2")


class _SheetWriter:
    """Consistent executive sheet builder with banners, sections, tables, and auto-fit."""

    def __init__(self, wb: Workbook, title: str, tab_color: str, sym: str, brand_name: str, subtitle: str):
        self.ws = wb.create_sheet(title=_safe_sheet_title(wb, title))
        self.ws.sheet_properties.tabColor = tab_color
        self.ws.views.sheetView[0].showGridLines = True
        self.sym = sym
        self.row = 1
        self.max_col = 4
        self.title = title
        self.brand_name = brand_name
        self.subtitle = subtitle
        self._banner_rows = (1, 2)
        self._write_banner(title, subtitle)

    def _write_banner(self, title: str, subtitle: str) -> None:
        self.ws.cell(1, 1, f"{self.brand_name} — {title}").font = F_TITLE
        self.ws.cell(1, 1).fill = FILL_TITLE
        self.ws.cell(1, 1).alignment = AL_LEFT
        self.ws.row_dimensions[1].height = 28

        self.ws.cell(2, 1, subtitle).font = F_SUBTITLE
        self.ws.cell(2, 1).fill = FILL_SUBTITLE
        self.ws.cell(2, 1).alignment = AL_LEFT
        self.ws.row_dimensions[2].height = 20
        self.row = 4

    def section(self, heading: str, cols: int | None = None) -> int:
        c_end = max(cols or self.max_col, 2)
        self.max_col = max(self.max_col, c_end)
        r = self.row
        for c in range(1, c_end + 1):
            cell = self.ws.cell(r, c)
            cell.fill = FILL_SECTION
        self.ws.cell(r, 1, heading).font = F_SECTION
        self.ws.cell(r, 1).alignment = AL_LEFT
        self.ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=c_end)
        self.ws.row_dimensions[r].height = 22
        self.row += 1
        return r

    def note(self, text: str, cols: int | None = None) -> int:
        c_end = max(cols or self.max_col, 2)
        self.max_col = max(self.max_col, c_end)
        r = self.row
        cell = self.ws.cell(r, 1, _clean_text(text))
        cell.font = F_MUTED
        cell.alignment = AL_LEFT_WRAP
        self.ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=c_end)
        self.ws.row_dimensions[r].height = max(18, min(48, 15 * (1 + len(str(text)) // 110)))
        self.row += 1
        return r

    def gap(self, n: int = 1) -> None:
        self.row += n

    def header(self, columns: list[tuple[str, str]]) -> int:
        """columns: [(label, kind), ...]. Returns the header row index."""
        r = self.row
        self.max_col = max(self.max_col, len(columns))
        for idx, (label, kind) in enumerate(columns, 1):
            cell = self.ws.cell(r, idx, label)
            cell.font = F_HEADER
            cell.fill = FILL_HEADER
            cell.border = BORDER_HEADER
            cell.alignment = AL_HEADER_R if _is_numeric_kind(kind) else (AL_HEADER_C if kind == "center" else AL_HEADER_L)
        self.ws.row_dimensions[r].height = 24
        self.row += 1
        return r

    def data_row(
        self,
        values: list[Any],
        kinds: list[str],
        *,
        zebra: bool = False,
        style: str = "body",
        indent: int = 0,
        sign_color: bool = False,
        wrap_cols: set[int] | None = None,
    ) -> int:
        """style: 'body' | 'subtotal' | 'total' | 'muted'."""
        r = self.row
        self.max_col = max(self.max_col, len(values))
        fill = None
        border = BORDER_CELL
        base_font = F_BODY
        if style == "subtotal":
            fill = FILL_SUBTOTAL
            border = BORDER_SUBTOTAL
            base_font = F_BODY_BOLD
        elif style == "total":
            fill = FILL_TOTAL
            border = BORDER_TOTAL
            base_font = F_BODY_BOLD
        elif style == "muted":
            base_font = F_MUTED
        elif zebra:
            fill = FILL_ZEBRA

        wrap_cols = wrap_cols or set()
        for idx, (val, kind) in enumerate(zip(values, kinds), 1):
            cell = self.ws.cell(r, idx)
            is_formula = isinstance(val, str) and val.startswith("=")
            if is_formula:
                cell.value = val
            elif _is_numeric_kind(kind):
                num = _num(val)
                cell.value = num if num is not None else None
            else:
                cell.value = _clean_text(val) if val is not None else ""

            fmt = _fmt_code(kind, self.sym)
            if fmt:
                cell.number_format = fmt

            # Font & semantic color
            font = base_font
            if sign_color and kind in ("money_signed", "pct_signed", "money") and isinstance(cell.value, (int, float)):
                if cell.value > 0:
                    font = F_POS
                elif cell.value < 0:
                    font = F_NEG
            elif style == "body" and kind in ("money_signed", "pct_signed") and isinstance(cell.value, (int, float)):
                if cell.value > 0:
                    font = F_POS
                elif cell.value < 0:
                    font = F_NEG
            cell.font = font

            if fill is not None:
                cell.fill = fill
            cell.border = border

            if _is_numeric_kind(kind):
                cell.alignment = AL_RIGHT
            elif kind == "center":
                cell.alignment = AL_CENTER
            else:
                if idx == 1 and indent > 0:
                    cell.alignment = Alignment(horizontal="left", vertical="center", indent=indent, wrap_text=(idx in wrap_cols))
                else:
                    cell.alignment = AL_LEFT_WRAP if idx in wrap_cols else AL_LEFT

        self.ws.row_dimensions[r].height = 20 if style in ("subtotal", "total") else 19
        self.row += 1
        return r

    def finalize(self, *, freeze_cell: str | None = None, filter_row: int | None = None, filter_cols: int | None = None) -> None:
        # Stretch banner across full table width
        c_end = max(self.max_col, 4)
        for r in self._banner_rows:
            for c in range(2, c_end + 1):
                self.ws.cell(r, c).fill = FILL_TITLE if r == 1 else FILL_SUBTITLE
            try:
                self.ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=c_end)
            except ValueError:
                pass

        if freeze_cell:
            self.ws.freeze_panes = freeze_cell

        if filter_row and filter_cols and self.row > filter_row + 1:
            end_col = get_column_letter(filter_cols)
            self.ws.auto_filter.ref = f"A{filter_row}:{end_col}{self.row - 1}"

        # Auto-fit column widths (ignoring merged banner/section rows)
        merged_ranges = list(self.ws.merged_cells.ranges)
        for c in range(1, c_end + 1):
            best = 10
            for r in range(3, self.row):
                # skip merged cells that span multiple columns
                in_multi_merge = False
                for mr in merged_ranges:
                    if mr.min_row <= r <= mr.max_row and mr.min_col <= c <= mr.max_col and mr.max_col > mr.min_col:
                        in_multi_merge = True
                        break
                if in_multi_merge:
                    continue
                val = self.ws.cell(r, c).value
                if val is None:
                    continue
                s = str(val)
                if s.startswith("="):
                    # Estimate rendered length of formula outputs (currency/ratios)
                    est_len = 14
                elif isinstance(val, (int, float)):
                    est_len = len(f"{val:,.2f}") + 4
                else:
                    lines = s.splitlines() or [s]
                    est_len = max(len(x) for x in lines)
                if est_len > best:
                    best = est_len
            self.ws.column_dimensions[get_column_letter(c)].width = min(46, max(11, best + 4))

        # Print setup: crisp landscape 1-page-wide
        self.ws.page_setup.orientation = self.ws.ORIENTATION_LANDSCAPE
        self.ws.page_setup.fitToWidth = 1
        self.ws.page_setup.fitToHeight = 0
        self.ws.sheet_properties.pageSetUpPr.fitToPage = True


# ------------------------------------------------------------------ safe data loaders

def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _load_bundle(
    root: Path,
    from_day: str | None,
    to_day: str | None,
    scope: str,
    nomoney: bool,
    founder_period: str = "auto",
) -> dict[str, Any]:
    from core.console import api, founder_routes, manager, mix_screen

    brand = _safe(lambda: api.brand(root), {}) or {}
    today = _safe(lambda: api.today(root, from_day, to_day), {}) or {}

    eff_from = from_day or today.get("from") or ""
    eff_to = to_day or today.get("to") or ""

    want_exec = scope in ("all", "executive")
    want_fin = scope in ("all", "financials")
    want_an = scope in ("all", "analysis")
    want_ops = scope in ("all", "operations")

    profit = _safe(lambda: api.profit(root, eff_from or None, eff_to or None, "all"), {}) if (not nomoney and (want_exec or want_fin or scope == "all")) else {}

    # For financial statements (P&L, Cash Flow, Balance Sheet, GST), default to full multi-month history
    # when founder_period == "all", or when the user is viewing a single-day ("Today") slice in "auto" mode.
    use_all_time_founder = founder_period == "all" or (founder_period == "auto" and (not eff_from or eff_from == eff_to))
    f_start = None if use_all_time_founder else (eff_from or None)
    f_end = None if use_all_time_founder else (eff_to or None)

    founder = {}
    if not nomoney and (want_fin or scope == "all" or brand.get("founder_mode")):
        f = _safe(lambda: founder_routes.build_report(root, start=f_start, end=f_end), {})
        if isinstance(f, dict) and f.get("enabled"):
            founder = f

    campaigns_mgr = {}
    adsets_mgr = {}
    if (want_exec or want_fin) and len(eff_from) == 10 and len(eff_to) == 10:
        campaigns_mgr = _safe(lambda: manager.rows(root, eff_from, eff_to, "campaign", None, show="delivery", include_profit=not nomoney), {}) or {}
        if want_exec:
            adsets_mgr = _safe(lambda: manager.rows(root, eff_from, eff_to, "adset", None, show="delivery", include_profit=not nomoney), {}) or {}

    mix = _safe(lambda: mix_screen.mix(root), {}) if want_exec else {}

    analysis = {}
    plan = {}
    value_rules = {}
    actions = {}
    pacing = {}
    lift = {}
    if want_an:
        from core.console import desk_routes
        desk_routes.load()
        ctx_d = {"by": "export", "nomoney": nomoney}
        q_an = {"scope": "account"}
        if len(eff_from) == 10 and len(eff_to) == 10:
            q_an["from"] = eff_from
            q_an["to"] = eff_to
        analysis = _safe(lambda: desk_routes.handle_get(root, "desk/analysis", q_an, ctx_d), {}) or {}
        plan = _safe(lambda: desk_routes.handle_get(root, "desk/plan", {}, ctx_d), {}) or {}
        value_rules = _safe(lambda: desk_routes.handle_get(root, "desk/value-rules", {}, ctx_d), {}) or {}
        actions = _safe(lambda: api.actions(root), {}) or {}
        from core.engine import incrementality, pacing as pacing_eng
        pacing = _safe(lambda: pacing_eng.pacing(root), {}) or {}
        lift = _safe(lambda: incrementality.lift(root), {}) or {}

    costs = {}
    shipping = {}
    inputs = {}
    stock = {}
    if want_ops or (want_fin and not founder):
        if not nomoney:
            costs = _safe(lambda: api.costs(root, ""), {}) or {}
        shipping = _safe(lambda: api.shipping(root), {}) or {}
        from core.engine import input_costs, stock as stock_eng
        if not nomoney:
            inputs = _safe(lambda: input_costs.inputs(root), {}) or {}
        stock = _safe(lambda: stock_eng.stock(root), {}) or {}

    return {
        "brand": brand,
        "from": eff_from,
        "to": eff_to,
        "founder_all_time": use_all_time_founder,
        "today": today,
        "profit": profit or {},
        "founder": founder,
        "campaigns_mgr": campaigns_mgr,
        "adsets_mgr": adsets_mgr,
        "mix": mix or {},
        "analysis": analysis,
        "plan": plan,
        "value_rules": value_rules,
        "actions": actions,
        "pacing": pacing,
        "lift": lift,
        "costs": costs,
        "shipping": shipping,
        "inputs": inputs,
        "stock": stock,
    }


# ------------------------------------------------------------------ sheet builders

def _write_statement_sheet(
    wb: Workbook,
    title: str,
    tab_color: str,
    sym: str,
    brand_name: str,
    subtitle: str,
    sec: dict[str, Any],
    *,
    show_pct: bool = True,
    opening_cash: float | None = None,
    closing_cash: dict[str, Any] | None = None,
    section_heading: str = "",
) -> tuple[str, int]:
    months = list(sec.get("months") or [])
    lines = list(sec.get("lines") or [])
    sw = _SheetWriter(wb, title, tab_color, sym, brand_name, subtitle)

    cols: list[tuple[str, str]] = [("Line Item", "text")]
    for m in months:
        cols.append((str(m), "money"))
    cols.append(("Total", "money"))
    if show_pct:
        cols.append(("% of Net Rev", "pct"))
    cols.append(("Basis", "center"))
    cols.append(("Notes", "text"))

    if section_heading:
        sw.section(section_heading, len(cols))

    hdr_row = sw.header(cols)
    kinds = [k for _, k in cols]

    if opening_cash is not None and months:
        vals = ["Opening Cash"] + [opening_cash if i == 0 else None for i in range(len(months))] + [opening_cash]
        if show_pct:
            vals.append(None)
        vals += ["owner", "Starting cash balance"]
        sw.data_row(vals, kinds, style="subtotal")

    pl_subtotals = {"gross_profit", "contribution", "contribution_after_marketing", "ebitda", "profit_before_tax", "net_income", "net_cash_flow"}
    rows_written = 0
    for i, ln in enumerate(lines):
        if not isinstance(ln, dict):
            continue
        key = str(ln.get("key") or "")
        label = _clean_text(ln.get("label") or key.replace("_", " ").title())
        kind_ln = str(ln.get("kind") or "")
        level = int(ln.get("level") or 0)
        is_cost = kind_ln == "cost" and int(ln.get("sign") or 1) < 0
        is_sub = kind_ln == "subtotal" or key in pl_subtotals
        is_final = key in ("net_income", "net_cash_flow", "net_payable")

        vmap = ln.get("values") or {}
        row_vals: list[Any] = [label]
        for m in months:
            raw = _num(vmap.get(m))
            if raw is not None and is_cost and raw > 0:
                raw = -raw
            row_vals.append(raw)
        tot = _num(ln.get("total"))
        if tot is not None and is_cost and tot > 0:
            tot = -tot
        row_vals.append(tot)

        if show_pct:
            row_vals.append(_num(ln.get("pct_of_net_revenue")))
        row_vals.append(_clean_text(ln.get("basis") or ""))
        row_vals.append(_clean_text(ln.get("note") or ""))

        row_style = "total" if is_final else ("subtotal" if is_sub else "body")
        sw.data_row(
            row_vals,
            kinds,
            zebra=(row_style == "body" and i % 2 == 1),
            style=row_style,
            indent=min(level, 3),
            sign_color=(key in pl_subtotals or is_final),
            wrap_cols={len(cols)},
        )
        rows_written += 1

    if closing_cash and months:
        last_val = _num(closing_cash.get(months[-1]))
        vals = ["Closing Cash"] + [_num(closing_cash.get(m)) for m in months] + [last_val]
        if show_pct:
            vals.append(None)
        vals += ["estimate", "Derived end-of-month cash balance"]
        sw.data_row(vals, kinds, style="total", sign_color=True)
        rows_written += 1

    sw.finalize(freeze_cell=f"B{hdr_row + 1}")
    return sw.ws.title, rows_written


def _build_balance_sheet(wb: Workbook, founder: dict, sym: str, brand_name: str, subtitle: str) -> tuple[str, int]:
    bs = founder.get("balance_sheet") or {}
    as_of = bs.get("as_of") or founder.get("as_of") or ""
    sw = _SheetWriter(wb, "Balance Sheet", "3730A3", sym, brand_name, f"{subtitle}  |  As of {as_of}")
    cols = [("Line Item", "text"), ("Amount", "money2"), ("Basis", "center"), ("Audit Note", "text")]
    kinds = [k for _, k in cols]

    rows_written = 0
    total_rows: dict[str, int] = {}

    for sec_key, sec_title in (("assets", "ASSETS"), ("liabilities", "LIABILITIES"), ("equity", "EQUITY")):
        items = list(bs.get(sec_key) or [])
        sw.section(sec_title, len(cols))
        sw.header(cols)
        start_r = sw.row
        for idx, it in enumerate(items):
            if not isinstance(it, dict):
                continue
            sw.data_row(
                [it.get("label") or it.get("key"), it.get("value"), it.get("basis") or "", it.get("note") or ""],
                kinds,
                zebra=(idx % 2 == 1),
                wrap_cols={4},
            )
            rows_written += 1
        end_r = sw.row - 1
        formula = f"=SUM(B{start_r}:B{end_r})" if end_r >= start_r else 0
        tot_r = sw.data_row([f"Total {sec_title.title()}", formula, "", ""], kinds, style="total")
        total_rows[sec_key] = tot_r
        sw.gap(1)

    # Accounting equation check
    sw.section("BALANCE SHEET RECONCILIATION CHECK", len(cols))
    sw.header([("Verification", "text"), ("Amount", "money2"), ("Status", "center"), ("Formula / Note", "text")])
    a_r, l_r, e_r = total_rows.get("assets"), total_rows.get("liabilities"), total_rows.get("equity")
    if a_r and l_r and e_r:
        liab_eq_r = sw.data_row(["Total Liabilities + Equity", f"=B{l_r}+B{e_r}", "", "Must equal Total Assets"], kinds, style="subtotal")
        chk_val = _num(bs.get("check"))
        ok_chk = chk_val is not None and abs(chk_val) < 0.05
        chk_r = sw.data_row(
            ["Balance Check (Assets − (Liabilities + Equity))", f"=ROUND(B{a_r}-B{liab_eq_r},2)", "BALANCED" if ok_chk else "CHECK", "Zero confirms exact accounting tie-out"],
            kinds,
            style="total",
        )
        sw.ws.cell(chk_r, 3).fill = FILL_POS if ok_chk else FILL_NEG
        sw.ws.cell(chk_r, 3).font = F_POS if ok_chk else F_NEG

    sw.finalize(freeze_cell="A6")
    return sw.ws.title, rows_written


def _build_unit_economics(wb: Workbook, founder: dict, sym: str, brand_name: str, subtitle: str) -> tuple[str, int]:
    ue = founder.get("unit_economics") or {}
    be = founder.get("break_even") or {}
    sens = founder.get("sensitivity") or {}
    sw = _SheetWriter(wb, "Unit Economics", "B45309", sym, brand_name, subtitle)
    rows_written = 0

    # 1. Break-even summary
    sw.section("Break-Even Economics Summary", 5)
    cols_be = [("Basis", "text"), ("Orders", "int"), ("Contribution / Order", "money2"), ("Break-even CAC", "money2"), ("Break-even ROAS", "mult")]
    sw.header(cols_be)
    kinds_be = [k for _, k in cols_be]

    blended = be.get("blended") or {}
    if blended:
        sw.data_row(
            [f"All-Time Blended ({blended.get('from', '')} to {blended.get('to', '')})", blended.get("orders"),
             blended.get("contribution_per_order"), blended.get("cac"), blended.get("roas")],
            kinds_be,
            style="subtotal",
        )
        rows_written += 1

    current = be.get("current") or {}
    if current:
        mix_c = current.get("mix") or {}
        mix_txt = f"Prepaid {(mix_c.get('prepaid') or 0) * 100:.0f}% / COD {(mix_c.get('cod') or 0) * 100:.0f}%"
        sw.data_row(
            [f"Current {current.get('window_days', 30)}d Mix ({mix_txt})", current.get("orders_in_window"),
             current.get("contribution_per_order") or founder.get("headline", {}).get("breakeven_cac"),
             current.get("cac") or founder.get("headline", {}).get("breakeven_cac"),
             current.get("roas") or founder.get("headline", {}).get("breakeven_roas")],
            kinds_be,
        )
        rows_written += 1
    if be.get("basis"):
        sw.note(be["basis"], 5)
    sw.gap(1)

    # 2. Per-order unit economics by payment mode & window
    by_mode = ue.get("by_mode") or {}
    windows = ue.get("windows") or ["last_14d", "all_time"]
    if by_mode:
        sw.section("Per-Order Unit Economics by Payment Mode & Window", 14)
        cols_m = [
            ("Payment Mode", "text"),
            ("Window", "center"),
            ("Orders", "int"),
            ("Avg Price", "money2"),
            ("Discount", "money2"),
            ("GST", "money2"),
            ("Net Revenue", "money2"),
            ("COGS", "money2"),
            ("Shipping Total", "money2"),
            ("Gateway + Platform", "money2"),
            ("RTO Expected Loss", "money2"),
            ("Contribution / Order", "money2"),
            ("Real Meta CAC", "money2"),
            ("Contribution After Ads", "money_signed"),
        ]
        sw.header(cols_m)
        kinds_m = [k for _, k in cols_m]
        row_i = 0
        for mode_k, win_map in by_mode.items():
            if not isinstance(win_map, dict):
                continue
            for w in windows:
                d = win_map.get(w)
                if not isinstance(d, dict):
                    continue
                gw_pf = (_num(d.get("gateway")) or 0.0) + (_num(d.get("platform")) or 0.0) + (_num(d.get("cod_remittance_fee")) or 0.0)
                sw.data_row(
                    [
                        mode_k.upper(),
                        w.replace("_", " ").title(),
                        d.get("orders"),
                        d.get("price"),
                        d.get("discount"),
                        d.get("gst"),
                        d.get("net_revenue"),
                        d.get("cogs"),
                        d.get("shipping"),
                        gw_pf,
                        d.get("rto_cost"),
                        d.get("contribution"),
                        d.get("cac_meta"),
                        d.get("contribution_after_marketing"),
                    ],
                    kinds_m,
                    zebra=(row_i % 2 == 1),
                    sign_color=True,
                )
                row_i += 1
                rows_written += 1
        sw.gap(1)

    # 3. Delivered vs RTO mode breakdown from break_even.current.per_mode
    per_mode = (current.get("per_mode") or {}) if isinstance(current, dict) else {}
    if per_mode:
        sw.section("Delivered vs RTO Order Economics (Current Mix)", 11)
        cols_p = [
            ("Mode", "text"), ("RTO Rate", "pct"), ("Delivered Price", "money2"), ("Discount", "money2"),
            ("GST", "money2"), ("Net Rev", "money2"), ("COGS", "money2"), ("Fwd Freight", "money2"),
            ("COD + Weight", "money2"), ("Gateway + Platform", "money2"), ("Delivered Contribution", "money2"),
        ]
        sw.header(cols_p)
        kinds_p = [k for _, k in cols_p]
        for idx, (mk, md) in enumerate(per_mode.items()):
            if not isinstance(md, dict):
                continue
            dl = md.get("delivered") or {}
            cod_wt = (_num(dl.get("cod_fee")) or 0.0) + (_num(dl.get("weight")) or 0.0)
            gw_pf = (_num(dl.get("gateway")) or 0.0) + (_num(dl.get("platform")) or 0.0) + (_num(dl.get("cod_remittance_fee")) or 0.0)
            sw.data_row(
                [mk.upper(), md.get("rto_rate"), dl.get("price"), dl.get("discount"), dl.get("gst"),
                 dl.get("net_revenue"), dl.get("goods"), dl.get("forward_freight"), cod_wt, gw_pf, dl.get("contribution")],
                kinds_p,
                zebra=(idx % 2 == 1),
            )
            rows_written += 1
        sw.gap(1)

    # 4. GST Sensitivity if present
    if isinstance(sens, dict) and sens.get("shipping_rates_include_gst"):
        sg = sens["shipping_rates_include_gst"]
        sw.section("Tax & Sensitivity Check", 4)
        sw.header([("Metric", "text"), ("Current Reading", "money2"), ("Alternate Reading", "money2"), ("Note", "text")])
        sw.data_row(["Net Income", sg.get("net_income"), sg.get("net_income_other_reading"), sg.get("note") or ""],
                    ["text", "money2", "money2", "text"], wrap_cols={4})
        sw.data_row(["Shipping Shown", sg.get("shipping_as_shown"), sg.get("shipping_as_shown_other_reading"), ""],
                    ["text", "money2", "money2", "text"], zebra=True)
        rows_written += 2

    sw.finalize(freeze_cell="A6")
    return sw.ws.title, rows_written


def _build_campaigns_sheet(
    wb: Workbook,
    campaigns_mgr: dict,
    profit: dict,
    sym: str,
    brand_name: str,
    subtitle: str,
    nomoney: bool,
) -> tuple[str, int] | None:
    mgr_rows = list(campaigns_mgr.get("rows") or [])
    prof_map = {str(c.get("campaign_id") or ""): c for c in (profit.get("campaigns") or []) if isinstance(c, dict)}

    if not mgr_rows and not prof_map:
        return None

    sw = _SheetWriter(wb, "Campaigns (ROAS)" if nomoney else "Campaigns (ROAS & POAS)", "1D4ED8", sym, brand_name, subtitle)
    cols: list[tuple[str, str]] = [
        ("Campaign", "text"),
        ("Status", "center"),
        ("Daily Budget", "money"),
        ("Ad Spend", "money"),
        ("Meta Revenue", "money"),
        ("ROAS", "mult"),
    ]
    if not nomoney:
        cols += [
            ("Gross Profit", "money"),
            ("Profit After Ads", "money_signed"),
            ("POAS", "mult"),
        ]
    cols += [
        ("Purchases", "int"),
        ("CPA", "money"),
        ("AOV", "money"),
        ("Impressions", "int"),
        ("Link Clicks", "int"),
        ("CTR", "pct"),
        ("CPC", "money2"),
        ("CPM", "money"),
        ("LPV", "int"),
        ("ATC", "int"),
    ]

    hdr_row = sw.header(cols)
    kinds = [k for _, k in cols]
    start_r = sw.row

    # Use manager rows (includes live today); fallback to profit.campaigns if manager empty
    source_rows = mgr_rows
    if not source_rows:
        for cid, c in prof_map.items():
            source_rows.append({
                "id": cid,
                "name": c.get("campaign"),
                "effective": c.get("status") or "",
                "budget": c.get("budget"),
                "spend": c.get("spend"),
                "purchase_value": c.get("purchase_value") or c.get("revenue"),
                "roas": c.get("roas"),
                "poas": c.get("profit_roas") or c.get("poas"),
                "purchases": c.get("purchases"),
                "cpa": c.get("cpa"),
                "aov": c.get("aov"),
                "impressions": c.get("impressions"),
                "link_clicks": c.get("link_clicks"),
                "ctr": c.get("ctr"),
                "cpc": c.get("cpc"),
                "cpm": c.get("cpm"),
                "landing_page_views": c.get("landing_page_views"),
                "add_to_cart": c.get("add_to_cart"),
            })

    source_rows.sort(key=lambda r: _num(r.get("spend")) or 0.0, reverse=True)

    rows_written = 0
    for idx, r in enumerate(source_rows):
        cid = str(r.get("id") or r.get("campaign_id") or "")
        pc = prof_map.get(cid) or {}
        spend = _num(r.get("spend")) or 0.0
        rev = _num(r.get("purchase_value")) or 0.0
        poas = _num(r.get("poas"))
        # Prefer manager's live-today-synced POAS * spend so GP/Profit After Ads stay 100% consistent with live spend/revenue
        if poas is not None and spend > 0:
            gp = round(poas * spend, 2)
        else:
            gp = _num(pc.get("gross_profit"))
        pa = round(gp - spend, 2) if gp is not None else _num(pc.get("profit_after_ads"))
        ctr_raw = _num(r.get("ctr"))
        ctr_ratio = (ctr_raw / 100.0) if (ctr_raw is not None and ctr_raw > 1.0) else ctr_raw
        # manager.rows returns ctr as percentage points (e.g. 5.46 for 5.46%); always divide by 100 when from manager
        if mgr_rows and ctr_raw is not None:
            ctr_ratio = ctr_raw / 100.0

        row_vals: list[Any] = [
            r.get("name") or cid,
            r.get("effective") or r.get("status") or "",
            r.get("budget"),
            spend,
            rev,
            r.get("roas"),
        ]
        if not nomoney:
            row_vals += [gp, pa, poas]
        row_vals += [
            r.get("purchases"),
            r.get("cpa"),
            r.get("aov"),
            r.get("impressions"),
            r.get("link_clicks"),
            ctr_ratio,
            r.get("cpc"),
            r.get("cpm"),
            r.get("landing_page_views"),
            r.get("add_to_cart"),
        ]
        sw.data_row(row_vals, kinds, zebra=(idx % 2 == 1), sign_color=True)
        rows_written += 1

    # Dynamic Excel formula Totals Row
    end_r = sw.row - 1
    if end_r >= start_r:
        tot_r = sw.row
        if not nomoney:
            # Cols: A=Name, B=Status, C=Budget, D=Spend, E=Rev, F=ROAS, G=GP, H=ProfitAfterAds, I=POAS,
            # J=Purchases, K=CPA, L=AOV, M=Impr, N=Clicks, O=CTR, P=CPC, Q=CPM, R=LPV, S=ATC
            tot_vals = [
                f"TOTAL ({rows_written} campaigns)",
                "",
                f"=SUM(C{start_r}:C{end_r})",
                f"=SUM(D{start_r}:D{end_r})",
                f"=SUM(E{start_r}:E{end_r})",
                f"=IFERROR(E{tot_r}/D{tot_r},0)",
                f"=SUM(G{start_r}:G{end_r})",
                f"=SUM(H{start_r}:H{end_r})",
                f"=IFERROR(G{tot_r}/D{tot_r},0)",
                f"=SUM(J{start_r}:J{end_r})",
                f"=IFERROR(D{tot_r}/J{tot_r},0)",
                f"=IFERROR(E{tot_r}/J{tot_r},0)",
                f"=SUM(M{start_r}:M{end_r})",
                f"=SUM(N{start_r}:N{end_r})",
                f"=IFERROR(N{tot_r}/M{tot_r},0)",
                f"=IFERROR(D{tot_r}/N{tot_r},0)",
                f"=IFERROR(D{tot_r}/M{tot_r}*1000,0)",
                f"=SUM(R{start_r}:R{end_r})",
                f"=SUM(S{start_r}:S{end_r})",
            ]
        else:
            # A=Name, B=Status, C=Budget, D=Spend, E=Rev, F=ROAS, G=Purchases, H=CPA, I=AOV, J=Impr, K=Clicks, L=CTR, M=CPC, N=CPM, O=LPV, P=ATC
            tot_vals = [
                f"TOTAL ({rows_written} campaigns)",
                "",
                f"=SUM(C{start_r}:C{end_r})",
                f"=SUM(D{start_r}:D{end_r})",
                f"=SUM(E{start_r}:E{end_r})",
                f"=IFERROR(E{tot_r}/D{tot_r},0)",
                f"=SUM(G{start_r}:G{end_r})",
                f"=IFERROR(D{tot_r}/G{tot_r},0)",
                f"=IFERROR(E{tot_r}/G{tot_r},0)",
                f"=SUM(J{start_r}:J{end_r})",
                f"=SUM(K{start_r}:K{end_r})",
                f"=IFERROR(K{tot_r}/J{tot_r},0)",
                f"=IFERROR(D{tot_r}/K{tot_r},0)",
                f"=IFERROR(D{tot_r}/J{tot_r}*1000,0)",
                f"=SUM(O{start_r}:O{end_r})",
                f"=SUM(P{start_r}:P{end_r})",
            ]
        sw.data_row(tot_vals, kinds, style="total")

    sw.finalize(freeze_cell=f"B{hdr_row + 1}", filter_row=hdr_row, filter_cols=len(cols))
    return sw.ws.title, rows_written


def _build_adsets_sheet(
    wb: Workbook,
    adsets_mgr: dict,
    campaigns_mgr: dict,
    sym: str,
    brand_name: str,
    subtitle: str,
    nomoney: bool,
) -> tuple[str, int] | None:
    rows = list(adsets_mgr.get("rows") or [])
    if not rows:
        return None
    camp_names = {str(c.get("id") or ""): _clean_text(c.get("name")) for c in (campaigns_mgr.get("rows") or []) if isinstance(c, dict)}

    sw = _SheetWriter(wb, "Ad Sets", "0369A1", sym, brand_name, subtitle)
    cols: list[tuple[str, str]] = [
        ("Campaign", "text"),
        ("Ad Set", "text"),
        ("Status", "center"),
        ("Daily Budget", "money"),
        ("Ad Spend", "money"),
        ("Meta Revenue", "money"),
        ("ROAS", "mult"),
    ]
    if not nomoney:
        cols.append(("POAS", "mult"))
    cols += [
        ("Purchases", "int"),
        ("CPA", "money"),
        ("AOV", "money"),
        ("Impressions", "int"),
        ("Link Clicks", "int"),
        ("CTR", "pct"),
        ("CPC", "money2"),
        ("CPM", "money"),
    ]

    hdr_row = sw.header(cols)
    kinds = [k for _, k in cols]
    rows.sort(key=lambda r: _num(r.get("spend")) or 0.0, reverse=True)
    start_r = sw.row

    for idx, r in enumerate(rows):
        ctr_raw = _num(r.get("ctr"))
        ctr_ratio = (ctr_raw / 100.0) if ctr_raw is not None else None
        vals: list[Any] = [
            camp_names.get(str(r.get("campaign_id") or r.get("parent") or ""), str(r.get("campaign_id") or "")),
            r.get("name") or r.get("id"),
            r.get("effective") or r.get("status") or "",
            r.get("budget"),
            r.get("spend"),
            r.get("purchase_value"),
            r.get("roas"),
        ]
        if not nomoney:
            vals.append(r.get("poas"))
        vals += [
            r.get("purchases"),
            r.get("cpa"),
            r.get("aov"),
            r.get("impressions"),
            r.get("link_clicks"),
            ctr_ratio,
            r.get("cpc"),
            r.get("cpm"),
        ]
        sw.data_row(vals, kinds, zebra=(idx % 2 == 1))

    end_r = sw.row - 1
    if end_r >= start_r:
        tot_r = sw.row
        if not nomoney:
            tot_vals = [
                f"TOTAL ({len(rows)} ad sets)", "", "",
                f"=SUM(D{start_r}:D{end_r})", f"=SUM(E{start_r}:E{end_r})", f"=SUM(F{start_r}:F{end_r})",
                f"=IFERROR(F{tot_r}/E{tot_r},0)", None,
                f"=SUM(I{start_r}:I{end_r})", f"=IFERROR(E{tot_r}/I{tot_r},0)", f"=IFERROR(F{tot_r}/I{tot_r},0)",
                f"=SUM(L{start_r}:L{end_r})", f"=SUM(M{start_r}:M{end_r})", f"=IFERROR(M{tot_r}/L{tot_r},0)",
                f"=IFERROR(E{tot_r}/M{tot_r},0)", f"=IFERROR(E{tot_r}/L{tot_r}*1000,0)",
            ]
        else:
            tot_vals = [
                f"TOTAL ({len(rows)} ad sets)", "", "",
                f"=SUM(D{start_r}:D{end_r})", f"=SUM(E{start_r}:E{end_r})", f"=SUM(F{start_r}:F{end_r})",
                f"=IFERROR(F{tot_r}/E{tot_r},0)",
                f"=SUM(H{start_r}:H{end_r})", f"=IFERROR(E{tot_r}/H{tot_r},0)", f"=IFERROR(F{tot_r}/H{tot_r},0)",
                f"=SUM(K{start_r}:K{end_r})", f"=SUM(L{start_r}:L{end_r})", f"=IFERROR(L{tot_r}/K{tot_r},0)",
                f"=IFERROR(E{tot_r}/L{tot_r},0)", f"=IFERROR(E{tot_r}/K{tot_r}*1000,0)",
            ]
        sw.data_row(tot_vals, kinds, style="total")

    sw.finalize(freeze_cell=f"C{hdr_row + 1}", filter_row=hdr_row, filter_cols=len(cols))
    return sw.ws.title, len(rows)


def _build_funnel_and_profit_sheet(
    wb: Workbook,
    profit: dict,
    today: dict,
    sym: str,
    brand_name: str,
    subtitle: str,
    nomoney: bool,
) -> tuple[str, int] | None:
    totals = profit.get("totals") or {}
    kpis = today.get("kpis") or {}
    if not totals and not kpis:
        return None

    sw = _SheetWriter(wb, "Profit & Funnel", "15803D", sym, brand_name, subtitle)
    rows_written = 0

    # 1. Conversion Funnel (using reconciled today/profit totals)
    spend = _num(kpis.get("spend")) if _num(kpis.get("spend")) is not None else _num(totals.get("spend"))
    impr = _num(kpis.get("impressions")) if _num(kpis.get("impressions")) is not None else _num(totals.get("impressions"))
    clicks = _num(kpis.get("link_clicks")) if _num(kpis.get("link_clicks")) is not None else _num(totals.get("link_clicks"))
    lpv = _num(kpis.get("lpv")) if _num(kpis.get("lpv")) is not None else _num(totals.get("landing_page_views"))
    atc = _num(kpis.get("atc")) if _num(kpis.get("atc")) is not None else _num(totals.get("add_to_cart"))
    ic = _num(kpis.get("ic")) if _num(kpis.get("ic")) is not None else _num(totals.get("initiate_checkout"))
    purch = _num(kpis.get("purchases")) if _num(kpis.get("purchases")) is not None else _num(totals.get("purchases"))

    sw.section("Meta Acquisition Funnel", 5)
    cols_f = [("Funnel Stage", "text"), ("Volume", "int"), ("Step Conversion %", "pct"), ("Cost per Action", "money2"), ("Notes", "text")]
    sw.header(cols_f)
    kinds_f = [k for _, k in cols_f]
    stages = [
        ("Impressions", impr, None, (spend / impr * 1000) if (spend and impr) else None, "Cost shown as CPM (per 1,000 impressions)"),
        ("Link Clicks", clicks, (clicks / impr) if (clicks is not None and impr) else None, (spend / clicks) if (spend and clicks) else None, "Click-Through Rate (CTR) = Clicks / Impressions"),
        ("Landing Page Views", lpv, (lpv / clicks) if (lpv is not None and clicks) else None, (spend / lpv) if (spend and lpv) else None, "Click-to-LPV Load Rate"),
        ("Add to Cart", atc, (atc / lpv) if (atc is not None and lpv) else None, (spend / atc) if (spend and atc) else None, "LPV-to-ATC Rate"),
        ("Initiate Checkout", ic, (ic / atc) if (ic is not None and atc) else None, (spend / ic) if (spend and ic) else None, "ATC-to-Checkout Rate"),
        ("Purchases (Meta)", purch, (purch / ic) if (purch is not None and ic) else ((purch / lpv) if (purch is not None and lpv) else None), (spend / purch) if (spend and purch) else None, "Checkout-to-Purchase Rate & CPA"),
    ]
    for idx, (st_name, vol, conv, cpa_s, note) in enumerate(stages):
        sw.data_row([st_name, vol, conv, cpa_s, note], kinds_f, zebra=(idx % 2 == 1), style=("subtotal" if idx == len(stages) - 1 else "body"))
        rows_written += 1
    sw.gap(1)

    # 2. Profit & Attribution Summary
    if not nomoney and totals:
        sw.section("Profitability & Meta vs Store Attribution Summary", 4)
        sw.header([("Metric", "text"), ("Value", "text"), ("Benchmark / Context", "text"), ("Notes", "text")])
        summary_items = [
            ("Margin Costing Tier", str(profit.get("margin_tier") or "—").replace("_", " "), f"Effective GP Rate: {(profit.get('gp_rate') or 0) * 100:.1f}%" if _num(profit.get("gp_rate")) is not None else "", profit.get("how") or ""),
            ("Break-even ROAS", _num(profit.get("breakeven_roas")), "mult", "Minimum ROAS for gross profit to cover ad spend"),
            ("Meta Spend", _num(totals.get("spend")), "money", "Total Meta spend in selected range"),
            ("Meta Attributed Revenue", _num(totals.get("purchase_value")), "money", "Sales attributed by Meta pixel/CAPI"),
            ("Meta ROAS", _num(totals.get("roas")), "mult", "Meta Revenue / Meta Spend"),
            ("Gross Profit (on Meta Sales)", _num(totals.get("gross_profit")), "money", "Meta Revenue × Margin after variable costs"),
            ("Profit After Ads", _num(totals.get("profit_after_ads")), "money_signed", "Gross Profit − Meta Spend"),
            ("Meta POAS", _num(totals.get("profit_roas")), "mult", "Gross Profit / Meta Spend (1.00× = break-even)"),
            ("Store Revenue (All Channels)", _num(totals.get("store_revenue")), "money", "Actual store orders revenue in range"),
            ("Store Orders (All Channels)", _num(totals.get("store_orders")), "int", "Total store orders in range"),
            ("Blended MER", _num(totals.get("mer")), "mult", "Store Revenue / Ad Spend"),
        ]
        for idx, item in enumerate(summary_items):
            if idx == 0:
                sw.data_row([item[0], item[1], item[2], item[3]], ["text", "text", "text", "text"], zebra=False, wrap_cols={4})
            else:
                lbl, val, vkind, note = item
                sw.data_row([lbl, val, "", note], ["text", vkind, "text", "text"], zebra=(idx % 2 == 1), sign_color=(vkind == "money_signed"))
            rows_written += 1

    sw.finalize(freeze_cell="A6")
    return sw.ws.title, rows_written


def _build_channels_mix_sheet(wb: Workbook, mix: dict, sym: str, brand_name: str, subtitle: str) -> tuple[str, int] | None:
    windows = mix.get("windows") or {}
    if not windows:
        return None

    sw = _SheetWriter(wb, "Channels Mix & MER", "6D28D9", sym, brand_name, subtitle)
    rows_written = 0

    sw.section("Blended MER & Channel Attribution Across Windows", 13)
    cols = [
        ("Window", "center"),
        ("Date Range", "text"),
        ("Store Revenue", "money"),
        ("Store Orders", "int"),
        ("Meta Spend", "money"),
        ("Total Ad Spend", "money"),
        ("Blended MER", "mult"),
        ("Meta Share of Spend", "pct"),
        ("Meta Claimed Rev", "money"),
        ("Meta Claimed Orders", "int"),
        ("Meta Claimed ROAS", "mult"),
        ("Claimed / Store %", "pct"),
        ("Unclaimed / Organic Rev", "money"),
    ]
    hdr_row = sw.header(cols)
    kinds = [k for _, k in cols]

    def _win_sort_key(k: str) -> int:
        try:
            return int(k)
        except ValueError:
            return 9999

    for idx, wk in enumerate(sorted(windows.keys(), key=_win_sort_key)):
        w = windows[wk]
        if not isinstance(w, dict):
            continue
        sw.data_row(
            [
                f"{w.get('days', wk)}d",
                f"{w.get('from', '')} to {w.get('to', '')}",
                w.get("store_revenue"),
                w.get("store_orders"),
                w.get("meta_spend"),
                w.get("total_spend"),
                w.get("mer"),
                w.get("meta_share"),
                w.get("meta_claimed_value"),
                w.get("meta_claimed_purchases"),
                w.get("meta_roas_claimed"),
                w.get("claimed_vs_store"),
                w.get("unclaimed_revenue"),
            ],
            kinds,
            zebra=(idx % 2 == 1),
        )
        rows_written += 1

    if mix.get("note"):
        sw.gap(1)
        sw.note(mix["note"], len(cols))

    sw.finalize(freeze_cell=f"B{hdr_row + 1}")
    return sw.ws.title, rows_written


def _build_deep_analysis_sheet(
    wb: Workbook,
    analysis: dict,
    sym: str,
    brand_name: str,
    subtitle: str,
    nomoney: bool,
) -> tuple[str, int] | None:
    sections = list(analysis.get("sections") or [])
    if not sections:
        return None

    win = analysis.get("window") or {}
    w_txt = f"{win.get('from', '')} to {win.get('to', '')}" if win.get("from") else subtitle
    sw = _SheetWriter(wb, "Deep Analysis", "7E22CE", sym, brand_name, f"Account Diagnostic Breakdowns  |  Window: {w_txt}")
    rows_written = 0

    for sec in sections:
        if not isinstance(sec, dict):
            continue
        title = _clean_text(sec.get("title") or sec.get("id") or "Section")
        tbl = sec.get("table") or {}
        raw_cols = list(tbl.get("columns") or [])
        raw_rows = list(tbl.get("rows") or [])
        findings = list(sec.get("findings") or [])

        if not raw_cols and not findings:
            continue

        # Filter out POAS/profit columns when nomoney=True
        keep_idx = [i for i, c in enumerate(raw_cols) if not (nomoney and re.search(r"poas|profit|margin|gp", str(c), re.I))]
        disp_cols = [raw_cols[i] for i in keep_idx]

        def _col_kind(c_name: str) -> str:
            cl = c_name.lower()
            if cl in ("spend", "cost per purchase", "cpa", "cpc", "cpm", "revenue", "profit"):
                return "money"
            if cl in ("roas", "poas", "mer"):
                return "mult"
            if "share" in cl or "%" in cl or "rate" in cl or "ctr" in cl:
                return "pct"
            if cl in ("purchases", "orders", "ad sets", "ads", "campaigns", "clicks", "impressions", "count"):
                return "int"
            if cl in ("confidence",):
                return "center"
            return "text"

        col_specs = [(c, _col_kind(c)) for c in disp_cols]
        width_cols = max(len(col_specs), 5)
        sw.section(title, width_cols)
        if sec.get("takeaway"):
            sw.note(f"Takeaway: {sec['takeaway']}", width_cols)

        if col_specs and raw_rows:
            sw.header(col_specs)
            kinds = [k for _, k in col_specs]
            for r_i, r in enumerate(raw_rows):
                if not isinstance(r, (list, tuple)):
                    continue
                vals = []
                for col_i, (_, k) in zip(keep_idx, col_specs):
                    v = r[col_i] if col_i < len(r) else None
                    if k == "pct":
                        nv = _num(v)
                        # analysis tables store percentage points like 77.7 for 77.7%
                        vals.append((nv / 100.0) if nv is not None else None)
                    else:
                        vals.append(v)
                sw.data_row(vals, kinds, zebra=(r_i % 2 == 1))
                rows_written += 1

        if findings:
            visible_findings = [
                f for f in findings
                if isinstance(f, dict) and not (nomoney and re.search(r"poas|profit|margin|gp", str(f.get("metric") or ""), re.I))
            ]
        else:
            visible_findings = []
        if visible_findings:
            f_cols = [
                ("Key Finding", "text"),
                ("Metric", "center"),
                ("Slice Value", "dec2"),
                ("Account Baseline", "dec2"),
                ("Est. Weekly Impact", "money_signed") if not nomoney else ("Confidence", "center"),
            ]
            sw.header(f_cols)
            f_kinds = [k for _, k in f_cols]
            for fi, f in enumerate(visible_findings[:8]):
                if not isinstance(f, dict):
                    continue
                imp = _num(f.get("effect_week_inr"))
                if imp is not None and f.get("direction") == "bad" and imp > 0:
                    imp = -imp
                sw.data_row(
                    [
                        f.get("text") or "",
                        str(f.get("metric") or "").upper(),
                        f.get("value"),
                        f.get("baseline"),
                        imp if not nomoney else f.get("confidence", ""),
                    ],
                    f_kinds,
                    zebra=(fi % 2 == 1),
                    sign_color=(not nomoney),
                    wrap_cols={1},
                )
                rows_written += 1
        sw.gap(1)

    sw.finalize(freeze_cell="A4")
    return sw.ws.title, rows_written


def _build_actions_and_levers_sheet(
    wb: Workbook,
    actions: dict,
    plan: dict,
    value_rules: dict,
    sym: str,
    brand_name: str,
    subtitle: str,
    nomoney: bool,
) -> tuple[str, int] | None:
    act_items = list(actions.get("items") or [])
    vr_adsets = list(value_rules.get("adsets") or [])
    plan_blocks = list(plan.get("blocks") or [])
    plan_bps = list(plan.get("blueprints") or [])

    if not act_items and not vr_adsets and not plan_blocks and not plan_bps:
        return None

    sw = _SheetWriter(wb, "Actions & Levers", "BE123C", sym, brand_name, subtitle)
    rows_written = 0

    # 1. Pending Actions Queue
    sw.section(f"Action Queue ({len(act_items)} items)", 7)
    if act_items:
        cols_a = [
            ("Ticket ID", "center"), ("Status", "center"), ("Action", "center"), ("Level", "center"),
            ("Entity", "text"), ("Recommendation", "text"), ("Reason & Evidence", "text"),
        ]
        sw.header(cols_a)
        kinds_a = [k for _, k in cols_a]
        for idx, it in enumerate(act_items):
            if not isinstance(it, dict):
                continue
            facts = " | ".join(str(x) for x in (it.get("facts") or [])[:3])
            reason = _clean_text(it.get("why") or "")
            if facts:
                reason = f"{reason}  [{facts}]" if reason else facts
            sw.data_row(
                [it.get("ticket_id"), it.get("status") or "waiting", it.get("action"), it.get("level"),
                 it.get("entity"), it.get("title"), reason],
                kinds_a,
                zebra=(idx % 2 == 1),
                wrap_cols={6, 7},
            )
            rows_written += 1
    else:
        sw.note("No pending action tickets right now.", 7)
    sw.gap(1)

    # 2. Value Rules Recommendations
    if vr_adsets:
        sw.section("Meta Value Rules Recommendations", 7)
        cols_v = [
            ("Campaign", "text"), ("Ad Set", "text"), ("Status", "center"), ("30d Spend", "money"),
            ("Segment / Rule", "text"), ("Bid Adjustment", "pct_signed"), ("Rationale", "text"),
        ]
        sw.header(cols_v)
        kinds_v = [k for _, k in cols_v]
        v_i = 0
        for adset in vr_adsets:
            if not isinstance(adset, dict):
                continue
            rules = list(adset.get("rules") or adset.get("recommendations") or [])
            if rules:
                for rl in rules:
                    if not isinstance(rl, dict):
                        continue
                    adj = _num(rl.get("adjustment") if rl.get("adjustment") is not None else (
                        rl.get("adj") if rl.get("adj") is not None else (
                            rl.get("bid_adjustment") if rl.get("bid_adjustment") is not None else rl.get("delta")
                        )
                    ))
                    if adj is not None and abs(adj) > 2.0:
                        adj = adj / 100.0
                    sw.data_row(
                        [adset.get("campaign_name"), adset.get("adset_name"), adset.get("status"),
                         adset.get("spend_30d"), rl.get("segment") or rl.get("label") or rl.get("dimension"),
                         adj, rl.get("why") or rl.get("reason") or rl.get("confidence") or ""],
                        kinds_v,
                        zebra=(v_i % 2 == 1),
                        wrap_cols={7},
                    )
                    v_i += 1
                    rows_written += 1
            else:
                sw.data_row(
                    [adset.get("campaign_name"), adset.get("adset_name"), adset.get("status") or "no_rules",
                     adset.get("spend_30d"), "—", None, adset.get("why") or adset.get("reason") or "Not enough segment spread for a value rule"],
                    kinds_v,
                    zebra=(v_i % 2 == 1),
                    wrap_cols={7},
                )
                v_i += 1
                rows_written += 1
        sw.gap(1)

    # 3. Plan Next Blueprints / Priority Blocks
    if plan_bps or plan_blocks:
        sw.section("Next-Test Blueprints & Priority Plan", 6)
        cols_p = [
            ("Title / Blueprint", "text"), ("Category", "center"), ("Target Audience / Angle", "text"),
            ("Metric", "center"), ("Expected Lift", "money_signed") if not nomoney else ("Confidence", "center"), ("Notes", "text"),
        ]
        sw.header(cols_p)
        kinds_p = [k for _, k in cols_p]
        items_p = plan_bps or plan_blocks
        for idx, b in enumerate(items_p[:25]):
            if not isinstance(b, dict):
                continue
            sw.data_row(
                [
                    b.get("title") or b.get("name") or b.get("heading") or "",
                    b.get("kind") or b.get("category") or b.get("stage") or "",
                    b.get("audience") or b.get("angle") or b.get("target") or b.get("summary") or "",
                    str(b.get("metric") or plan.get("metric") or "").upper(),
                    b.get("effect_week_inr") or b.get("expected_impact") if not nomoney else b.get("confidence", ""),
                    b.get("why") or b.get("takeaway") or b.get("body") or "",
                ],
                kinds_p,
                zebra=(idx % 2 == 1),
                wrap_cols={3, 6},
            )
            rows_written += 1

    sw.finalize(freeze_cell="A6")
    return sw.ws.title, rows_written


def _build_shipping_sheet(wb: Workbook, shipping: dict, sym: str, brand_name: str, subtitle: str, nomoney: bool) -> tuple[str, int] | None:
    if not shipping.get("connected"):
        return None
    summary = shipping.get("summary") or {}
    by = shipping.get("by") or {}
    sw = _SheetWriter(wb, "Shipping & RTO", "C2410C", sym, brand_name, subtitle)
    rows_written = 0

    # Summary table
    sw.section("Delivery & RTO Overview", 4)
    sw.header([("Metric", "text"), ("Value", "text"), ("Window", "center"), ("Notes", "text")])
    win_str = f"{summary.get('from', '')} to {summary.get('to', '')}"
    sum_rows = [
        ("Total Tracked Orders", summary.get("orders"), "int", "All courier-tracked orders"),
        ("Finished Orders", summary.get("finished"), "int", "Delivered + RTO + Returned + Lost"),
        ("Delivered Orders", summary.get("delivered"), "int", "Successfully delivered"),
        ("In Transit (Open)", summary.get("in_transit"), "int", "Currently on the road"),
        ("RTO Orders", summary.get("rto"), "int", "Returned to origin"),
        ("Overall RTO Rate", summary.get("rto_rate"), "pct", "RTO / Finished orders"),
        ("COD Orders", summary.get("cod_orders"), "int", "Cash-on-Delivery shipments"),
        ("COD RTO Rate", summary.get("cod_rto_rate"), "pct", "RTO rate on COD shipments"),
    ]
    if not nomoney:
        sum_rows.append(("Estimated Money Lost to RTO/Returns", summary.get("money_lost"), "money", "Forward + return freight + packaging lost"))

    for idx, (lbl, val, vkind, note) in enumerate(sum_rows):
        sw.data_row([lbl, val, win_str, note], ["text", vkind, "center", "text"], zebra=(idx % 2 == 1))
        rows_written += 1
    sw.gap(1)

    # Breakdowns
    for dim_key, dim_title in (
        ("payment_mode", "By Payment Mode"),
        ("courier", "By Courier"),
        ("product_group", "By Product Group"),
        ("state", "By State (Top 30)"),
        ("campaign", "By Campaign"),
    ):
        items = list(by.get(dim_key) or [])
        if not items:
            continue
        items.sort(key=lambda x: _num(x.get("orders")) or 0, reverse=True)
        items = items[:30]
        cols_d: list[tuple[str, str]] = [
            (dim_title.replace("By ", ""), "text"),
            ("Orders", "int"),
            ("Open", "int"),
            ("Delivered", "int"),
            ("RTO", "int"),
            ("RTO Rate", "pct"),
            ("COD Orders", "int"),
            ("COD RTO Rate", "pct"),
        ]
        if not nomoney:
            cols_d.append(("Money Lost", "money"))
        sw.section(dim_title, len(cols_d))
        sw.header(cols_d)
        kinds_d = [k for _, k in cols_d]
        for idx, it in enumerate(items):
            vals = [
                it.get("label") or it.get("key"),
                it.get("orders"),
                it.get("open"),
                it.get("delivered"),
                it.get("rto"),
                it.get("rto_rate"),
                it.get("cod_orders"),
                it.get("cod_rto_rate"),
            ]
            if not nomoney:
                vals.append(it.get("money_lost"))
            sw.data_row(vals, kinds_d, zebra=(idx % 2 == 1))
            rows_written += 1
        sw.gap(1)

    sw.finalize(freeze_cell="A6")
    return sw.ws.title, rows_written


def _build_cogs_sheet(
    wb: Workbook,
    costs: dict,
    founder: dict,
    sym: str,
    brand_name: str,
    subtitle: str,
) -> tuple[str, int] | None:
    assump = list(costs.get("assumptions") or [])
    margins = list(costs.get("margins") or [])
    skus = list(costs.get("skus") or [])
    fcogs = founder.get("cogs") or {}
    bom = list(fcogs.get("bom") or [])
    recipes = list(fcogs.get("recipes") or [])

    if not assump and not margins and not skus and not bom and not recipes:
        return None

    sw = _SheetWriter(wb, "COGS & Margins", "57534E", sym, brand_name, subtitle)
    rows_written = 0

    # 1. Cost Assumptions
    if assump:
        sw.section("Unit Cost & Tax Assumptions", 4)
        sw.header([("Assumption", "text"), ("Value", "dec2"), ("Unit", "center"), ("Basis / Source", "text")])
        for idx, a in enumerate(assump):
            if not isinstance(a, dict):
                continue
            sw.data_row(
                [str(a.get("key") or "").replace("_", " ").title(), a.get("value"), a.get("unit") or "", a.get("basis") or ""],
                ["text", "dec2", "center", "text"],
                zebra=(idx % 2 == 1),
                wrap_cols={4},
            )
            rows_written += 1
        sw.gap(1)

    # 2. Bill of Materials (Founder)
    if bom:
        sw.section("Bill of Materials (BOM)", 6)
        cols_b = [
            ("Component", "text"), ("Unit", "center"), ("Unit Cost", "money2"),
            ("Pieces / Kit", "dec2"), ("Kit Line Cost", "money2"), ("Source", "text"),
        ]
        sw.header(cols_b)
        kinds_b = [k for _, k in cols_b]
        b_start = sw.row
        for idx, b in enumerate(bom):
            if not isinstance(b, dict):
                continue
            sw.data_row(
                [str(b.get("component") or "").replace("_", " ").title(), b.get("unit") or "",
                 b.get("unit_cost"), b.get("pieces_per_kit"), b.get("kit_line_cost"), b.get("source") or ""],
                kinds_b,
                zebra=(idx % 2 == 1),
            )
            rows_written += 1
        b_end = sw.row - 1
        if b_end >= b_start:
            sw.data_row(["Total Kit COGS", "", None, None, f"=SUM(E{b_start}:E{b_end})", ""], kinds_b, style="total")
        sw.gap(1)

    # 3. Product Recipes (Founder)
    if recipes:
        sw.section("Product Recipes & Unit COGS", 4)
        sw.header([("Product", "text"), ("Is Kit", "center"), ("Unit COGS", "money2"), ("Components", "text")])
        for idx, rc in enumerate(recipes):
            if not isinstance(rc, dict):
                continue
            comps = ", ".join(f"{c.get('component')} ×{c.get('qty')} ({sym}{c.get('cost')})" for c in (rc.get("components") or []))
            sw.data_row(
                [rc.get("product"), "Yes" if rc.get("is_kit") else "No", rc.get("unit_cogs"), comps],
                ["text", "center", "money2", "text"],
                zebra=(idx % 2 == 1),
                wrap_cols={4},
            )
            rows_written += 1
        sw.gap(1)

    # 4. Category Margins (non-BOM / category-margin brands)
    if margins:
        sw.section("Category Gross Margins", 4)
        sw.header([("Product Group", "text"), ("Product Type", "text"), ("Gross Margin %", "pct"), ("Basis", "text")])
        for idx, m in enumerate(margins):
            if not isinstance(m, dict):
                continue
            gm = _num(m.get("gross_margin_pct"))
            sw.data_row(
                [m.get("product_group"), m.get("product_type"), (gm / 100.0) if gm is not None else None, m.get("basis") or ""],
                ["text", "text", "pct", "text"],
                zebra=(idx % 2 == 1),
                wrap_cols={4},
            )
            rows_written += 1
        sw.gap(1)

    # 5. SKU Cost Catalog (capped at top 500 by revenue/cost so workbook stays snappy)
    if skus:
        skus_sorted = sorted(skus, key=lambda x: (_num(x.get("revenue")) or 0.0, _num(x.get("unit_cost")) or 0.0), reverse=True)[:500]
        sw.section(f"SKU Cost Catalog (Showing {len(skus_sorted)} of {len(skus)} SKUs)", 7)
        cols_s = [
            ("SKU", "text"), ("Title", "text"), ("Group", "text"), ("Type", "text"),
            ("Unit Cost", "money2"), ("Units Sold", "int"), ("Revenue", "money"),
        ]
        sw.header(cols_s)
        kinds_s = [k for _, k in cols_s]
        for idx, s in enumerate(skus_sorted):
            if not isinstance(s, dict):
                continue
            sw.data_row(
                [s.get("sku"), s.get("title"), s.get("group"), s.get("type"),
                 s.get("unit_cost"), s.get("units_sold"), s.get("revenue")],
                kinds_s,
                zebra=(idx % 2 == 1),
            )
            rows_written += 1

    sw.finalize(freeze_cell="A6")
    return sw.ws.title, rows_written


def _build_pacing_and_lift_sheet(
    wb: Workbook,
    pacing: dict,
    lift: dict,
    sym: str,
    brand_name: str,
    subtitle: str,
    nomoney: bool,
) -> tuple[str, int] | None:
    has_pacing = isinstance(pacing, dict) and bool(pacing.get("spend") or pacing.get("revenue"))
    has_lift = isinstance(lift, dict) and bool(lift.get("ready"))
    if not has_pacing and not has_lift:
        return None

    sw = _SheetWriter(wb, "Pacing & Lift", "0E7490", sym, brand_name, subtitle)
    rows_written = 0

    if has_pacing:
        sw.section(f"Monthly Pacing ({pacing.get('month', '')}  |  As of {pacing.get('as_of', '')})", 9)
        if pacing.get("takeaway"):
            sw.note(pacing["takeaway"], 9)
        cols_p = [
            ("Metric", "text"), ("Monthly Target", "money"), ("To Date", "money"), ("Expected Pace", "money"),
            ("Projected Month-End", "money"), ("Projected Gap", "money_signed"), ("Gap %", "pct_signed"),
            ("Current Daily Rate", "money"), ("Needed / Day", "money"),
        ]
        sw.header(cols_p)
        kinds_p = [k for _, k in cols_p]
        for idx, mk in enumerate(("spend", "revenue", "profit")):
            if nomoney and mk == "profit":
                continue
            d = pacing.get(mk)
            if not isinstance(d, dict):
                continue
            sw.data_row(
                [mk.title(), d.get("target"), d.get("to_date"), d.get("pace_to_date"),
                 d.get("projected"), d.get("gap"), d.get("gap_pct"), d.get("run_rate_day"), d.get("need_day")],
                kinds_p,
                zebra=(idx % 2 == 1),
                sign_color=True,
            )
            rows_written += 1
        sw.gap(1)

    if has_lift:
        rv = lift.get("roas_view") or {}
        est = lift.get("estimate") or {}
        sw.section("Incrementality & True ROAS Lift", 4)
        sw.header([("Metric", "text"), ("Value", "text"), ("Confidence / Status", "center"), ("Notes", "text")])
        lift_rows = [
            ("Meta 30d Claimed ROAS", rv.get("meta_roas_30d"), "mult", "", "Platform-reported ROAS"),
            ("Active Lift Factor", (lift.get("factor") or {}).get("value"), "dec2", "Confirmed" if (lift.get("factor") or {}).get("confirmed") else "Unconfirmed (1.0× default)", rv.get("rule") or ""),
            ("Suggested Lift Factor", lift.get("suggested_factor"), "dec2", str(est.get("confidence") or "").title(), est.get("label") or ""),
            ("True 30d ROAS (at Active Factor)", rv.get("true_roas_30d"), "mult", "", "Meta ROAS × Active Lift Factor"),
            ("True 30d ROAS (at Suggested Factor)", rv.get("if_suggested"), "mult", "", "If suggested incrementality factor is applied"),
            ("Estimated iROAS", est.get("iroas"), "mult", f"Range: {est.get('low', '—')}× to {est.get('high', '—')}×", est.get("label_note") or ""),
        ]
        if not nomoney:
            lift_rows.append(("Break-even ROAS", rv.get("breakeven_roas"), "mult", "", "Minimum true ROAS to break even"))
        for idx, (lbl, val, vkind, st_txt, note) in enumerate(lift_rows):
            sw.data_row([lbl, val, st_txt, note], ["text", vkind, "center", "text"], zebra=(idx % 2 == 1), wrap_cols={4})
            rows_written += 1

    sw.finalize(freeze_cell="A6")
    return sw.ws.title, rows_written


def _build_inputs_and_stock_sheet(
    wb: Workbook,
    inputs: dict,
    stock: dict,
    sym: str,
    brand_name: str,
    subtitle: str,
    nomoney: bool,
) -> tuple[str, int] | None:
    has_inputs = (not nomoney) and isinstance(inputs, dict) and bool(inputs.get("configured"))
    has_stock = isinstance(stock, dict) and bool(stock.get("configured")) and not stock.get("empty")
    if not has_inputs and not has_stock:
        return None

    sw = _SheetWriter(wb, "Input Costs & Stock", "92400E", sym, brand_name, subtitle)
    rows_written = 0

    if has_inputs:
        mats = list(inputs.get("materials") or [])
        if mats:
            sw.section("Tracked Commodity / Input Materials", 5)
            sw.header([("Material", "text"), ("Price Unit", "center"), ("Qty Unit", "center"), ("Qty / Price Unit", "dec2"), ("Booked", "center")])
            for idx, m in enumerate(mats):
                if not isinstance(m, dict):
                    continue
                sw.data_row(
                    [m.get("name") or m.get("key"), m.get("unit"), m.get("qty_unit"), m.get("qty_per_price_unit"), "Yes" if m.get("booked") else "No"],
                    ["text", "center", "center", "dec2", "center"],
                    zebra=(idx % 2 == 1),
                )
                rows_written += 1
            sw.gap(1)

        hedges = list(inputs.get("hedges") or [])
        if hedges:
            sw.section("Active Commodity Hedges", 6)
            sw.header([("Input", "text"), ("Kind", "center"), ("Quantity", "dec2"), ("Locked Rate", "money2"), ("Window", "center"), ("Note", "text")])
            for idx, hg in enumerate(hedges):
                if not isinstance(hg, dict):
                    continue
                sw.data_row(
                    [hg.get("input"), hg.get("kind"), hg.get("quantity"), hg.get("locked_rate"),
                     f"{hg.get('start', '')} to {hg.get('end', '')}", hg.get("note") or ""],
                    ["text", "center", "dec2", "money2", "center", "text"],
                    zebra=(idx % 2 == 1),
                )
                rows_written += 1
            sw.gap(1)

    if has_stock:
        items = list(stock.get("items") or stock.get("products") or stock.get("skus") or stock.get("rows") or [])
        if items:
            sw.section(f"Inventory & Stock Cover ({len(items)} items)", 6)
            sw.header([("SKU / Product", "text"), ("On Hand", "int"), ("Daily Sales", "dec2"), ("Days of Cover", "dec2"), ("Ad Spend at Risk", "money"), ("Status", "center")])
            for idx, it in enumerate(items[:200]):
                if not isinstance(it, dict):
                    continue
                sw.data_row(
                    [it.get("title") or it.get("sku") or it.get("name"), it.get("on_hand") or it.get("stock"),
                     it.get("daily_sales") if it.get("daily_sales") is not None else it.get("rate_per_day"),
                     it.get("days_cover") if it.get("days_cover") is not None else it.get("cover_days"),
                     it.get("spend_at_risk") or it.get("spend"),
                     it.get("status") or it.get("band") or ""],
                    ["text", "int", "dec2", "dec2", "money", "center"],
                    zebra=(idx % 2 == 1),
                )
                rows_written += 1

    sw.finalize(freeze_cell="A6")
    return sw.ws.title, rows_written


def _build_orders_ledger_sheet(wb: Workbook, founder: dict, sym: str, brand_name: str, subtitle: str) -> tuple[str, int] | None:
    orders = list(founder.get("orders") or [])
    if not orders:
        return None

    sw = _SheetWriter(wb, "Orders Ledger", "334155", sym, brand_name, subtitle)
    cols = [
        ("Order #", "center"),
        ("Date", "center"),
        ("Payment Mode", "center"),
        ("Status", "center"),
        ("Outcome", "center"),
        ("Products", "text"),
        ("Gross Price", "money2"),
        ("Discount", "money2"),
        ("GST", "money2"),
        ("Net Revenue", "money2"),
        ("COGS", "money2"),
        ("Shipping Total", "money2"),
        ("Gateway + Platform", "money2"),
        ("Contribution", "money_signed"),
        ("State", "text"),
        ("Courier", "text"),
        ("Excluded", "center"),
    ]
    hdr_row = sw.header(cols)
    kinds = [k for _, k in cols]
    start_r = sw.row

    for idx, o in enumerate(orders):
        if not isinstance(o, dict):
            continue
        gw_pf = (_num(o.get("gateway")) or 0.0) + (_num(o.get("platform_fee")) or 0.0)
        sw.data_row(
            [
                o.get("order"),
                o.get("date"),
                str(o.get("mode") or "").upper(),
                o.get("status"),
                o.get("outcome"),
                o.get("products"),
                o.get("gross_price") if _num(o.get("gross_price")) is not None else o.get("collected"),
                o.get("discount"),
                o.get("gst"),
                o.get("net_revenue"),
                o.get("cogs"),
                o.get("shipping"),
                gw_pf,
                o.get("contribution"),
                o.get("state"),
                o.get("courier"),
                "Yes" if o.get("excluded") else "No",
            ],
            kinds,
            zebra=(idx % 2 == 1),
            sign_color=True,
        )

    end_r = sw.row - 1
    if end_r >= start_r:
        sw.data_row(
            [
                f"TOTAL ({len(orders)})", "", "", "", "", "",
                f"=SUM(G{start_r}:G{end_r})",
                f"=SUM(H{start_r}:H{end_r})",
                f"=SUM(I{start_r}:I{end_r})",
                f"=SUM(J{start_r}:J{end_r})",
                f"=SUM(K{start_r}:K{end_r})",
                f"=SUM(L{start_r}:L{end_r})",
                f"=SUM(M{start_r}:M{end_r})",
                f"=SUM(N{start_r}:N{end_r})",
                "", "", "",
            ],
            kinds,
            style="total",
        )

    sw.finalize(freeze_cell=f"C{hdr_row + 1}", filter_row=hdr_row, filter_cols=len(cols))
    return sw.ws.title, len(orders)


def _populate_executive_summary(
    sw: _SheetWriter,
    bundle: dict[str, Any],
    toc: list[tuple[str, str, int, str]],
    nomoney: bool,
) -> None:
    brand = bundle["brand"]
    today = bundle["today"]
    profit = bundle["profit"]
    founder = bundle["founder"]
    kpis = today.get("kpis") or {}
    prev = today.get("previous") or {}
    chg = today.get("change") or {}
    store = today.get("store") or {}

    # Section 1: Report Context
    sw.section("Report Context & Configuration", 5)
    sw.header([("Field", "text"), ("Value", "text"), ("Field", "text"), ("Value", "text"), ("Notes", "text")])
    ctx_rows = [
        ("Brand", brand.get("name") or brand.get("id") or "Workspace", "Selected Period", f"{bundle['from']} to {bundle['to']}", f"Comparison period: {today.get('prev_from', '—')} to {today.get('prev_to', '—')}"),
        ("Currency", brand.get("currency") or "INR", "Founder Mode", "Enabled (Full Financial Statements)" if founder else "Media Buyer Mode", f"Data through: {today.get('data_to') or brand.get('data_to') or '—'}"),
        ("Break-even ROAS", f"{_num(today.get('breakeven_roas')):.2f}×" if (not nomoney and _num(today.get("breakeven_roas")) is not None) else "—", "Includes Live Today", "Yes" if today.get("includes_today") else "No", f"Margin tier: {profit.get('margin_tier') or '—'}" if not nomoney else "Profit metrics restricted"),
    ]
    for idx, r in enumerate(ctx_rows):
        sw.data_row(list(r), ["text", "text", "text", "text", "text"], zebra=(idx % 2 == 1))
    sw.gap(1)

    # Section 2: Meta & Store Performance KPIs (Selected Range vs Previous Period)
    sw.section("Ad Performance, ROAS & POAS Summary (Selected Period vs Previous Period)", 5)
    sw.header([("Metric", "text"), ("Selected Period", "text"), ("Previous Period", "text"), ("Change %", "pct_signed"), ("Definition", "text")])

    def _pct_pts(v):
        n = _num(v)
        return (n / 100.0) if n is not None else None

    kpi_rows: list[tuple[str, Any, Any, Any, str, str]] = [
        ("Meta Ad Spend", kpis.get("spend"), prev.get("spend"), chg.get("spend"), "money", "Total Meta ad spend in selected period"),
        ("Meta Attributed Revenue", kpis.get("revenue"), prev.get("revenue"), chg.get("revenue"), "money", "Revenue attributed by Meta"),
        ("Meta ROAS", kpis.get("roas"), prev.get("roas"), chg.get("roas"), "mult", "Meta Revenue ÷ Meta Ad Spend"),
    ]
    if not nomoney:
        kpi_rows += [
            ("Gross Profit (Meta Sales)", kpis.get("gross_profit"), prev.get("gross_profit"), chg.get("gross_profit"), "money", "Gross profit on Meta attributed revenue"),
            ("Profit After Ads", kpis.get("profit_after_ads"), prev.get("profit_after_ads"), chg.get("profit_after_ads"), "money_signed", "Gross Profit − Meta Ad Spend"),
            ("Meta POAS", kpis.get("profit_roas"), prev.get("profit_roas"), chg.get("profit_roas"), "mult", "Gross Profit ÷ Meta Ad Spend (1.00× = break-even)"),
        ]
    store_rev = _num(store.get("revenue"))
    spend_v = _num(kpis.get("spend"))
    mer_v = (store_rev / spend_v) if (store_rev is not None and spend_v and spend_v > 0) else None
    kpi_rows += [
        ("Store Revenue (Total)", store_rev, None, None, "money", "Total store revenue across all channels"),
        ("Store Orders (Total)", store.get("orders"), None, None, "int", "Total store orders across all channels"),
        ("Blended MER", mer_v, None, None, "mult", "Total Store Revenue ÷ Meta Ad Spend"),
        ("Meta Purchases", kpis.get("purchases"), prev.get("purchases"), chg.get("purchases"), "int", "Purchases attributed by Meta"),
        ("Cost per Acquisition (CPA)", kpis.get("cpa"), prev.get("cpa"), chg.get("cpa"), "money", "Meta Spend ÷ Meta Purchases"),
        ("Average Order Value (AOV)", kpis.get("aov"), prev.get("aov"), chg.get("aov"), "money", "Meta Revenue ÷ Meta Purchases"),
        ("Impressions", kpis.get("impressions"), prev.get("impressions"), chg.get("impressions"), "int", "Total ad impressions"),
        ("Reach", kpis.get("reach"), prev.get("reach"), chg.get("reach"), "int", "Unique people reached"),
        ("Frequency", kpis.get("frequency"), prev.get("frequency"), chg.get("frequency"), "dec2", "Impressions ÷ Reach"),
        ("Link Clicks", kpis.get("link_clicks"), prev.get("link_clicks"), chg.get("link_clicks"), "int", "Outbound ad link clicks"),
        ("CTR", _pct_pts(kpis.get("ctr")), _pct_pts(prev.get("ctr")), chg.get("ctr"), "pct", "Link Clicks ÷ Impressions"),
        ("CPC", kpis.get("cpc"), prev.get("cpc"), chg.get("cpc"), "money2", "Meta Spend ÷ Link Clicks"),
        ("CPM", kpis.get("cpm"), prev.get("cpm"), chg.get("cpm"), "money", "Cost per 1,000 impressions"),
        ("Landing Page Views (LPV)", kpis.get("lpv"), prev.get("lpv"), chg.get("lpv"), "int", "Confirmed landing page loads"),
        ("Add to Cart (ATC)", kpis.get("atc"), prev.get("atc"), chg.get("atc"), "int", "Add-to-cart events"),
        ("Initiate Checkout (IC)", kpis.get("ic"), prev.get("ic"), chg.get("ic"), "int", "Checkout initiations"),
        ("Click-to-Purchase CVR", _pct_pts(kpis.get("cvr")), _pct_pts(prev.get("cvr")), chg.get("cvr"), "pct", "Purchases ÷ Link Clicks"),
        ("LPV-to-Purchase CVR", _pct_pts(kpis.get("lpv_cvr")), _pct_pts(prev.get("lpv_cvr")), chg.get("lpv_cvr"), "pct", "Purchases ÷ Landing Page Views"),
    ]
    for idx, (lbl, cur_v, prev_v, chg_v, vkind, defn) in enumerate(kpi_rows):
        is_key = lbl in ("Meta ROAS", "Meta POAS", "Profit After Ads", "Blended MER")
        sw.data_row(
            [lbl, cur_v, prev_v, chg_v, defn],
            ["text", vkind, vkind, "pct_signed", "text"],
            zebra=(not is_key and idx % 2 == 1),
            style=("subtotal" if is_key else "body"),
            sign_color=(vkind == "money_signed"),
        )
    sw.gap(1)

    # Section 3: Founder Business Pulse (if enabled)
    if founder and not nomoney:
        hl = founder.get("headline") or {}
        bs_tot = (founder.get("balance_sheet") or {}).get("totals") or {}
        rto = hl.get("rto_rate") or {}
        sw.section("Founder Financial Ledger Pulse (Real Store Books)", 5)
        sw.header([("Financial Metric", "text"), ("Value", "text"), ("Benchmark / Secondary", "text"), ("Status", "center"), ("Notes", "text")])
        f_rows = [
            ("Net Revenue", hl.get("net_revenue"), "money", "", "", "After discounts, RTO reversals, and output GST"),
            ("Gross Profit", hl.get("gross_profit"), "money", "", "", "Net Revenue minus product COGS"),
            ("Contribution Before Marketing", hl.get("contribution"), "money", "", "", "After COGS, shipping, gateway & platform fees"),
            ("Contribution After Marketing", hl.get("contribution_after_marketing"), "money_signed", "", "", "Before fixed monthly operating expenses"),
            ("Net Income", hl.get("net_income"), "money_signed", f"If weight disputes refunded: {sw.sym}{_num(hl.get('net_income_if_weight_disputes_refunded')) or 0:,.0f}", "", "Bottom-line profit after all costs"),
            ("Real Meta CAC", hl.get("cac_meta"), "money", f"Break-even CAC: {sw.sym}{_num(hl.get('breakeven_cac')) or 0:,.0f}", "OK" if (_num(hl.get("cac_meta")) or 0) <= (_num(hl.get("breakeven_cac")) or 0) else "OVER B/E", "Meta Spend ÷ Real counted store orders"),
            ("COD / Prepaid RTO Rate", rto.get("cod"), "pct", f"Prepaid RTO: {(_num(rto.get('prepaid')) or 0) * 100:.1f}%", "", f"{hl.get('orders_open', 0)} open orders currently in transit"),
            ("Total Assets (Balance Sheet)", bs_tot.get("assets"), "money", f"Liabilities: {sw.sym}{_num(bs_tot.get('liabilities')) or 0:,.0f}", f"Equity: {sw.sym}{_num(bs_tot.get('equity')) or 0:,.0f}", f"COD receivable: {sw.sym}{_num(hl.get('cod_receivable')) or 0:,.0f}"),
        ]
        for idx, (lbl, val, vkind, sec_txt, st_txt, note) in enumerate(f_rows):
            sw.data_row([lbl, val, sec_txt, st_txt, note], ["text", vkind, "text", "center", "text"],
                        zebra=(idx % 2 == 1), sign_color=(vkind == "money_signed"), wrap_cols={5})
        sw.gap(1)

    # Section 4: Hyperlinked Table of Contents
    sw.section("Included Sheets (Click to Jump)", 5)
    sw.header([("Sheet Name", "text"), ("Category", "center"), ("Rows", "int"), ("Jump", "center"), ("What's Inside", "text")])
    for idx, (s_name, cat, r_cnt, desc) in enumerate(toc):
        r_idx = sw.data_row([s_name, cat, r_cnt, "Open →", desc], ["text", "center", "int", "center", "text"], zebra=(idx % 2 == 1), wrap_cols={5})
        link_cell = sw.ws.cell(r_idx, 4)
        safe_ref = s_name.replace("'", "''")
        link_cell.value = f'=HYPERLINK("#\'{safe_ref}\'!A1","Open →")'
        link_cell.font = F_LINK

    sw.finalize(freeze_cell="A6")


# ------------------------------------------------------------------ main entry point

def build_workbook(
    root: Path,
    from_day: str | None = None,
    to_day: str | None = None,
    scope: str = "all",
    nomoney: bool = False,
    founder_period: str = "auto",
) -> tuple[bytes, str, str]:
    """Build the formatted Excel workbook and return (xlsx_bytes, mime_type, filename)."""
    scope = (scope or "all").strip().lower()
    if scope not in SCOPES:
        raise ValueError(f"Unknown export scope '{scope}'. Choose from: {', '.join(SCOPES)}")
    founder_period = (founder_period or "auto").strip().lower()
    if founder_period not in ("auto", "all", "range"):
        founder_period = "auto"

    root = Path(root).resolve()
    bundle = _load_bundle(root, from_day, to_day, scope, nomoney, founder_period=founder_period)
    brand = bundle["brand"]
    brand_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(brand.get("id") or root.name)).strip("-") or "brand"
    brand_name = _clean_text(brand.get("name") or brand_id)
    currency = str(brand.get("currency") or "INR").upper()
    sym = CURRENCY_SYMBOLS.get(currency, currency + " ")

    eff_from = bundle["from"] or "start"
    eff_to = bundle["to"] or datetime.now().strftime("%Y-%m-%d")
    gen_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    scope_label = SCOPE_LABELS.get(scope, "Complete Report")
    subtitle = f"{scope_label}  |  Range: {eff_from} to {eff_to}  |  Currency: {currency}  |  Generated: {gen_ts}"
    fin_range_lbl = "All-Time History" if bundle.get("founder_all_time") else f"{eff_from} to {eff_to}"
    fin_subtitle = f"{scope_label}  |  Financials: {fin_range_lbl}  |  Currency: {currency}  |  Generated: {gen_ts}"

    wb = Workbook()
    # Remove default empty sheet; create Executive Summary as sheet #1
    wb.remove(wb.active)
    exec_sw = _SheetWriter(wb, "Executive Summary", "1E3A5F", sym, brand_name, subtitle)

    toc: list[tuple[str, str, int, str]] = []
    founder = bundle["founder"]

    # Financial Statements (Founder Mode)
    if founder and not nomoney and scope in ("all", "financials"):
        if founder.get("income_statement"):
            t, n = _write_statement_sheet(
                wb, "P&L Statement", "0F766E", sym, brand_name, fin_subtitle,
                founder["income_statement"], show_pct=True, section_heading="Profit & Loss (Income Statement)",
            )
            toc.append((t, "Financials", n, "Monthly P&L: Gross sales, returns, GST, COGS, shipping, marketing, EBITDA & Net Income"))
        if founder.get("balance_sheet"):
            t, n = _build_balance_sheet(wb, founder, sym, brand_name, fin_subtitle)
            toc.append((t, "Financials", n, "Assets, Liabilities, Equity & automated Assets = Liabilities + Equity tie-out"))
        if founder.get("cash_flow"):
            cf = founder["cash_flow"]
            t, n = _write_statement_sheet(
                wb, "Cash Flow", "0E7490", sym, brand_name, fin_subtitle,
                cf, show_pct=False, opening_cash=_num(cf.get("opening_cash")),
                closing_cash=cf.get("closing_cash"), section_heading="Monthly Cash Flow Statement",
            )
            toc.append((t, "Financials", n, "Cash inflows (prepaid, COD remittances), outflows (stock, ads, shipping) & closing cash"))
        if founder.get("gst"):
            t, n = _write_statement_sheet(
                wb, "GST Summary", "475569", sym, brand_name, fin_subtitle,
                founder["gst"], show_pct=False, section_heading="Monthly GST Output vs Input Tax Credit",
            )
            toc.append((t, "Tax", n, "Output GST collected vs ITC on ads, goods, and courier charges"))
        if founder.get("unit_economics") or founder.get("break_even"):
            t, n = _build_unit_economics(wb, founder, sym, brand_name, fin_subtitle)
            toc.append((t, "Unit Economics", n, "Break-even CAC & ROAS, Prepaid vs COD delivered/RTO unit contribution"))

    # Executive & Ad Performance (ROAS & POAS)
    if scope in ("all", "executive") or (scope == "financials" and not founder):
        res = _build_campaigns_sheet(wb, bundle["campaigns_mgr"], bundle["profit"], sym, brand_name, subtitle, nomoney)
        if res:
            toc.append((res[0], "Performance", res[1], "Campaign-level Spend, Revenue, ROAS, POAS, Profit After Ads, CPA, AOV & funnel metrics"))
        res = _build_adsets_sheet(wb, bundle["adsets_mgr"], bundle["campaigns_mgr"], sym, brand_name, subtitle, nomoney)
        if res:
            toc.append((res[0], "Performance", res[1], "Ad-set level Spend, Revenue, ROAS, POAS, CPA, CTR, CPC & CPM"))
        res = _build_funnel_and_profit_sheet(wb, bundle["profit"], bundle["today"], sym, brand_name, subtitle, nomoney)
        if res:
            toc.append((res[0], "Performance", res[1], "Impressions → Clicks → LPV → ATC → Checkout → Purchases funnel & Meta vs Store summary"))
        res = _build_channels_mix_sheet(wb, bundle["mix"], sym, brand_name, subtitle)
        if res:
            toc.append((res[0], "Channels Mix", res[1], "Multi-window Blended MER, Meta spend share, claimed vs store revenue & organic share"))

    # Deep Analysis, Value Rules, Levers, Pacing & Lift
    if scope in ("all", "analysis"):
        res = _build_deep_analysis_sheet(wb, bundle["analysis"], sym, brand_name, subtitle, nomoney)
        if res:
            toc.append((res[0], "Analysis", res[1], "Audiences, Placements, Age/Gender, Regions/Devices, Structure, Budget, Creatives & Copy"))
        res = _build_actions_and_levers_sheet(wb, bundle["actions"], bundle["plan"], bundle["value_rules"], sym, brand_name, subtitle, nomoney)
        if res:
            toc.append((res[0], "Actions & Levers", res[1], "Pending action tickets, Meta Value Rules recommendations & next-test blueprints"))
        res = _build_pacing_and_lift_sheet(wb, bundle["pacing"], bundle["lift"], sym, brand_name, subtitle, nomoney)
        if res:
            toc.append((res[0], "Pacing & Lift", res[1], "Monthly Spend/Revenue/Profit pacing projections & Incrementality true-ROAS lift"))

    # Operations: COGS, Shipping & RTO, Input Costs & Stock
    if scope in ("all", "operations") or (scope == "financials" and not founder):
        if not nomoney:
            res = _build_cogs_sheet(wb, bundle["costs"], founder, sym, brand_name, subtitle)
            if res:
                toc.append((res[0], "COGS & Costs", res[1], "Tax/shipping assumptions, BOM, product recipes, category margins & SKU unit costs"))
        res = _build_shipping_sheet(wb, bundle["shipping"], sym, brand_name, subtitle, nomoney)
        if res:
            toc.append((res[0], "Shipping & RTO", res[1], "Delivery & RTO rates by payment mode, courier, product group, state & campaign"))
        res = _build_inputs_and_stock_sheet(wb, bundle["inputs"], bundle["stock"], sym, brand_name, subtitle, nomoney)
        if res:
            toc.append((res[0], "Inputs & Stock", res[1], "Commodity/input cost tracking, active hedges & inventory cover"))

    # Orders Ledger (Founder Mode — placed at the end so executive sheets come first)
    if founder and not nomoney and scope in ("all", "financials"):
        res = _build_orders_ledger_sheet(wb, founder, sym, brand_name, fin_subtitle)
        if res:
            toc.append((res[0], "Ledger", res[1], "Order-level store ledger with revenue, GST, COGS, shipping, fees & net contribution"))

    # Now populate Executive Summary with the full TOC
    _populate_executive_summary(exec_sw, bundle, toc, nomoney)

    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()

    slug_scope = "complete-report" if scope == "all" else scope
    fname = f"{brand_id}-{slug_scope}-{eff_from}-to-{eff_to}.xlsx"
    return data, XLSX_MIME, fname
