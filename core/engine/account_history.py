"""Account history report: everything a brand's ad accounts have done so far, in one PDF for whoever takes them on.

A new media buyer, an agency or the founder opens it and sees, before touching anything, what was tried, what worked
and what did not. Built when a brand's first data lands (core/connect/sync.py), rebuilt on demand (the console's Meta
Ads > Account history screen, or `python -m core.pack history <brand>`).

    from core.engine import account_history
    account_history.build(root)            # -> {ok, html, pdf, pdf_how, built_at, ...}
    account_history.status(root)           # what the console screen shows

Where every number comes from (read-only; nothing here calls Meta or Google):
    main.meta_monthly_insights   Meta spend and results by campaign, ad set and ad, every month the pull holds
                                 (main.meta_daily_insights, summed by month, when the monthly table is empty)
    raw.meta_campaigns / raw.meta_adsets / main.meta_creatives / main.adset_audiences
                                 objectives, ad set targeting, ad copy and format, audience type (meta/*.csv as fallback)
    safe.orders_daily            store sales and gross profit by day. Gross profit is the engine's own number
                                 (core/engine/workspace.add_gross_profit: product cost, shipping, packing, gateway fee and
                                 the losses after the sale the brand has switched on). Nothing is re-derived here.
    main.orders_enriched         order lines: which products sold, and which Meta ad sold them (utm_content)
    core/engine/google_ads_desk  Google Ads campaigns, search terms, keywords and negatives, when connected

Profit uses the same method as the console's Profit screen (core/console/api.profit): Meta's claimed sales x the
store's gross profit per unit of sales in the same month. An ad with enough orders tracked to it (UTM) uses its own
product mix instead, so an ad that sells low-margin products shows it.

Numbers come from code. The day-one points and the findings are sentences filled from those numbers. One optional
"In short" paragraph is written by AI (core/engine/ai_writer.py on the owner's Claude plan, `ai=True`); it is checked
so it holds no number the report does not, and it is left out when that check fails or AI is off.

The PDF: the report is one print-ready HTML file (outputs/account_history/report.html). A Chromium browser already
on the computer (Microsoft Edge or Google Chrome) prints it to report.pdf in headless mode. With no such browser the
HTML stays, and its "Save as PDF" button uses the browser's own print dialog.
"""

from __future__ import annotations

import base64
import html as _html
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from core.engine import currency

OUT = ("outputs", "account_history")
PDF_OFF_ENV = "ECOMOS_PDF_OFF"            # tests set it: no browser is ever started
MIN_MIX_LINES = 20                        # order lines an ad needs before its own product mix sets its profit
META_SOURCES = {"facebook", "fb", "instagram", "ig", "meta", "facebook_ads", "fb_ads", "facebookads", "messenger",
                "audience_network", "an"}
PAID_MEDIUMS = {"paid", "cpc", "ppc", "paid_social", "paidsocial", "social_paid", "paid-social", "cpm", "ads", "ad"}
STAGES = ("Top", "Middle", "Bottom", "Unknown")
STAGE_LABEL = {"Top": "Top (new people)", "Middle": "Middle (warm, not yet shopping)",
               "Bottom": "Bottom (shoppers and past buyers)", "Unknown": "Not known"}
FORMATS = ("Image", "Video", "Carousel", "Catalog (DPA)", "Flexible or dynamic", "Unknown")
NUM = ["spend", "impressions", "link_clicks", "purchases", "purchase_value"]


# ------------------------------------------------------------------ small helpers

def out_dir(root: Path) -> Path:
    return Path(root).joinpath(*OUT)


def _f(x) -> float | None:
    try:
        if x is None or (isinstance(x, float) and np.isnan(x)) or pd.isna(x):
            return None
        return float(x)
    except (TypeError, ValueError):
        return None


def _div(a, b) -> float | None:
    a, b = _f(a), _f(b)
    return None if a is None or not b else a / b


def _r(x, nd: int = 2):
    v = _f(x)
    return None if v is None else round(v, nd)


def _s(x) -> str:
    return "" if x is None or (isinstance(x, float) and np.isnan(x)) else str(x)


def _nodash(s: str) -> str:
    return str(s).replace("—", ", ").replace("–", " to ")


def _n(k: int, word: str) -> str:
    """'1 ad', '3 ads'."""
    return f"{k} {word}" if k == 1 else f"{k} {word}s"


def _x(v) -> str:
    """A ROAS for a sentence: 3.21x, or n/a."""
    v = _f(v)
    return "n/a" if v is None else f"{v:.2f}x"


def _month_label(m: str) -> str:
    try:
        return datetime.strptime(str(m)[:7], "%Y-%m").strftime("%b %Y")
    except ValueError:
        return str(m)


def _short_month(m: str) -> str:
    try:
        return datetime.strptime(str(m)[:7], "%Y-%m").strftime("%b %y")
    except ValueError:
        return str(m)


# ------------------------------------------------------------------ inference rules (pure, tested)

_BOTTOM_RX = re.compile(r"retarget|remarket|\brt\b|\bbof\b|\bbofu\b|\bwarm\b|\bhot\b|\bcart\b|\batc\b|checkout|visitor|"
                        r"viewed|\bwv\b|past buyer|existing cust|repeat|loyal|retention|win ?back|\bdpa rt\b", re.I)
_MIDDLE_RX = re.compile(r"\bmof\b|\bmofu\b|middle|engag|consideration|video view|\bvv\b|\bwarm-?up\b", re.I)
_TOP_RX = re.compile(r"prospect|\bcold\b|\btof\b|\btofu\b|acquisition|\bbroad\b|\blal\b|lookalike|look-alike|interest|"
                     r"\basc\b|advantage|awareness|\breach\b|new cust|\bnc\b", re.I)
_OBJECTIVE_STAGE = {"OUTCOME_AWARENESS": "Top", "BRAND_AWARENESS": "Top", "REACH": "Top", "VIDEO_VIEWS": "Top",
                    "OUTCOME_TRAFFIC": "Top", "LINK_CLICKS": "Top",
                    "OUTCOME_ENGAGEMENT": "Middle", "POST_ENGAGEMENT": "Middle", "PAGE_LIKES": "Middle",
                    "MESSAGES": "Middle", "LEAD_GENERATION": "Middle", "OUTCOME_LEADS": "Middle"}
_AUDIENCE_STAGE = {"retention": "Bottom", "BOF": "Bottom", "MOF+BOF": "Bottom", "MOF": "Middle", "TOF": "Top"}


def _name_stage(text: str) -> str | None:
    t = str(text or "")
    if _BOTTOM_RX.search(t):
        return "Bottom"
    if _MIDDLE_RX.search(t):
        return "Middle"
    if _TOP_RX.search(t):
        return "Top"
    return None


def infer_stage(adset: dict | None, campaign: dict | None, audience: dict | None) -> tuple[str, str]:
    """(stage, how it was told) for one ad set. Stage is Top, Middle, Bottom or Unknown.

    In order: a warm audience in the ad set's targeting (visitors, cart, engagers, past buyers); a warm word in the
    ad set or campaign name ("retargeting", "MOF", "cart"); a cold audience in the targeting (broad, interest,
    lookalike); a cold word in a name ("prospecting", "broad", "ASC"); the campaign objective; else Unknown."""
    adset, campaign, audience = adset or {}, campaign or {}, audience or {}
    fs = _s(audience.get("funnel_stage"))
    atype = _s(audience.get("audience_type")).replace("_", " ")
    if fs in _AUDIENCE_STAGE and _AUDIENCE_STAGE[fs] != "Top":
        return _AUDIENCE_STAGE[fs], f"targeting: {atype or fs}"
    names = (_s(adset.get("adset_name")), _s(campaign.get("campaign_name")) or _s(adset.get("campaign_name")))
    for n in names:
        st = _name_stage(n)
        if st in ("Bottom", "Middle"):
            return st, "name"
    if fs == "TOF":
        return "Top", f"targeting: {atype or 'cold'}"
    for n in names:
        if _name_stage(n) == "Top":
            return "Top", "name"
    obj = _s(campaign.get("objective") or adset.get("objective")).upper()
    if obj in _OBJECTIVE_STAGE:
        return _OBJECTIVE_STAGE[obj], "objective"
    if _s(campaign.get("smart_promotion_type")).upper() == "AUTOMATED_SHOPPING_ADS":
        return "Top", "Advantage+ shopping"
    return "Unknown", "no targeting, name or objective to go on"


_FORMAT_MAP = {"single_image": "Image", "image": "Image", "photo": "Image", "video": "Video", "carousel": "Carousel",
               "catalog_dpa": "Catalog (DPA)", "dynamic_catalog": "Catalog (DPA)", "catalogue_dpa": "Catalog (DPA)",
               "dpa": "Catalog (DPA)", "collection": "Catalog (DPA)", "dynamic_creative": "Flexible or dynamic",
               "flexible": "Flexible or dynamic"}


def format_group(fmt: str | None, ad_name: str = "", object_type: str = "") -> tuple[str, str]:
    """(format group, basis): the creative's own format first, then words in the ad name."""
    f = _s(fmt).strip().lower()
    if f in _FORMAT_MAP:
        return _FORMAT_MAP[f], "creative"
    ot = _s(object_type).upper()
    if ot == "VIDEO":
        return "Video", "creative"
    n = _s(ad_name).lower()
    if re.search(r"\bdpa\b|catalog|catalogue", n):
        return "Catalog (DPA)", "ad name"
    if "carousel" in n:
        return "Carousel", "ad name"
    if re.search(r"\bvideo\b|\bvid\b|\breels?\b|\bugc\b", n):
        return "Video", "ad name"
    if re.search(r"\bstatic\b|\bimage\b|\bimg\b|\bphoto\b", n):
        return "Image", "ad name"
    return "Unknown", "no creative data"


def audience_group(audience: dict | None, campaign: dict | None) -> str:
    """Broad, Interest, Lookalike, Custom (site and social), Past buyers, Advantage+ shopping, Advantage+ audience."""
    a, c = audience or {}, campaign or {}
    if _s(c.get("smart_promotion_type")).upper() == "AUTOMATED_SHOPPING_ADS":
        return "Advantage+ shopping"
    t = _s(a.get("audience_type")).lower()
    if not t:
        return "Not known"
    if t.startswith("lookalike"):
        return "Lookalike"
    if t.startswith("interest"):
        return "Interest"
    if t == "retargeting":
        return "Custom (site and social)"
    if t == "past_buyers":
        return "Past buyers"
    if t == "broad":
        return "Advantage+ audience" if _s(a.get("advantage_audience")).lower() == "on" else "Broad"
    return t.replace("_", " ").capitalize()


ANGLES = [   # (angle, pattern); the first match is the ad's main angle
    ("Offer or discount", r"\d+\s?%\s?off|\bsale\b|discount|\bdeal\b|\bsave\b|coupon|\bcode\b|free (shipping|delivery)|"
                          r"\bbogo\b|buy one|\bbundle\b|\boffer\b|\bflat \d"),
    ("Gift", r"\bgift|\bpresent\b|for (her|him|mom|dad|mum)|christmas|diwali|valentine|birthday|anniversar|mother'?s day|"
             r"father'?s day|holiday"),
    ("Social proof", r"review|\brated\b|\bstars?\b|customers|loved by|best-?sell|bestseller|#1|\bviral\b|trusted|"
                     r"\d[\d,]*\+? (happy|orders|buyers|people)|as seen"),
    ("Urgency", r"limited|last chance|\bends\b|today only|hurry|few left|selling (out|fast)|\bdon'?t miss|back in stock"),
    ("New launch", r"\bnew\b|launch|just (dropped|landed|in)|introducing|is here|now available|\bmeet\b"),
    ("Problem and fix", r"tired of|struggl|no more|\bfinally\b|\bstop\b|\bfix\b|problem|without the|say goodbye"),
    ("Quality and craft", r"handmade|hand-?crafted|crafted|premium|quality|\bmade (in|with|from)\b|\bgold\b|\bsilver\b|"
                          r"cotton|leather|stainless|organic|natural"),
    ("Story and founder", r"founder|\bstory\b|\bfamily\b|we started|\bour (story|team|studio)\b|behind the"),
    ("Fun and feeling", r"\bfun\b|laugh|\bjoy\b|party|game night|\bsilly\b|\bloud\b|happy|\blove\b|feel"),
]
_ANGLE_RX = [(n, re.compile(p, re.I)) for n, p in ANGLES]


def copy_angle(primary_text: str = "", headline: str = "") -> str:
    """The ad's main message angle from its own copy (primary text and headline). 'No copy saved' when there is none;
    'Product and benefit' when no angle word appears."""
    text = f"{_s(primary_text)} {_s(headline)}".strip()
    if not text:
        return "No copy saved"
    for name, rx in _ANGLE_RX:
        if rx.search(text):
            return name
    return "Product and benefit"


# ------------------------------------------------------------------ loading (read-only)

def _has(con, schema: str, table: str) -> bool:
    try:
        return bool(con.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema=? AND table_name=?",
                                [schema, table]).fetchone()[0])
    except Exception:
        return False


def _q(con, sql: str, args=()) -> pd.DataFrame:
    try:
        return con.execute(sql, list(args)).df()
    except Exception:
        return pd.DataFrame()


def _table(con, schema: str, table: str, csv: Path | None = None) -> pd.DataFrame:
    df = _q(con, f"SELECT * FROM {schema}.{table}") if con is not None and _has(con, schema, table) else pd.DataFrame()
    if df.empty and csv is not None and csv.is_file():
        try:
            df = pd.read_csv(csv, dtype=str)
        except (OSError, ValueError):
            df = pd.DataFrame()
    for c in [c for c in df.columns if c.endswith("_id")]:
        df[c] = df[c].map(lambda v: None if v is None or (isinstance(v, float) and np.isnan(v)) else
                          (str(int(v)) if isinstance(v, float) and float(v).is_integer() else str(v)))
    return df


def _one_setting(m: pd.DataFrame) -> pd.DataFrame:
    """One attribution setting per entity and month: the account's most used setting where a row has it."""
    if m.empty or "attribution_setting" not in m.columns or m.attribution_setting.nunique() <= 1:
        return m
    rank = m.groupby("attribution_setting").size().sort_values(ascending=False)
    order = {s: i for i, s in enumerate(rank.index)}
    m = m.assign(_rk=m.attribution_setting.map(order)).sort_values("_rk")
    return m.drop_duplicates(["level", "entity_id", "month"], keep="first").drop(columns="_rk")


def load(root: Path) -> dict:
    """Every frame the report reads, from the brand's warehouse (read-only) and its Meta files."""
    root = Path(root)
    db = root / "warehouse.duckdb"
    f: dict = {"meta_m": pd.DataFrame(), "campaigns": pd.DataFrame(), "adsets": pd.DataFrame(),
               "audiences": pd.DataFrame(), "creatives": pd.DataFrame(), "store_m": pd.DataFrame(),
               "lines": pd.DataFrame(), "margin_mode": None, "data_to": None}
    con = None
    if db.is_file():
        from core.memory.warehouse import connect
        try:
            con = connect(db, read_only=True)
        except Exception as e:
            raise RuntimeError("The warehouse is busy (a sync may be running). Try again in a minute.") from e
    try:
        cols = ("month, level, CAST(entity_id AS VARCHAR) AS entity_id, entity_name, CAST(campaign_id AS VARCHAR) AS campaign_id, "
                "CAST(adset_id AS VARCHAR) AS adset_id, CAST(ad_id AS VARCHAR) AS ad_id, attribution_setting, "
                "spend, impressions, link_clicks, purchases, purchase_value")
        m = pd.DataFrame()
        if con is not None and _has(con, "main", "meta_monthly_insights"):
            m = _q(con, f"SELECT {cols} FROM main.meta_monthly_insights")
        if m.empty and con is not None and _has(con, "main", "meta_daily_insights"):
            m = _q(con, "SELECT strftime(date, '%Y-%m') AS month, level, CAST(entity_id AS VARCHAR) AS entity_id, "
                        "any_value(entity_name) AS entity_name, any_value(CAST(campaign_id AS VARCHAR)) AS campaign_id, "
                        "any_value(CAST(adset_id AS VARCHAR)) AS adset_id, any_value(CAST(ad_id AS VARCHAR)) AS ad_id, "
                        "attribution_setting, sum(spend) AS spend, sum(impressions) AS impressions, "
                        "sum(link_clicks) AS link_clicks, sum(purchases) AS purchases, sum(purchase_value) AS purchase_value "
                        "FROM main.meta_daily_insights WHERE level IN ('campaign','adset','ad') GROUP BY 1, 2, 3, 8")
        if not m.empty:
            for c in NUM:
                m[c] = pd.to_numeric(m[c], errors="coerce").fillna(0.0).astype(float)
            m["month"] = m.month.astype(str).str[:7]
            m = _one_setting(m)
        f["meta_m"] = m
        if con is not None and _has(con, "main", "meta_daily_insights"):
            last = _q(con, "SELECT max(date) AS d FROM main.meta_daily_insights")
            if not last.empty and pd.notna(last.d.iloc[0]):
                f["data_to"] = str(last.d.iloc[0])[:10]
        f["campaigns"] = _table(con, "raw", "meta_campaigns", root / "meta" / "campaigns.csv")
        f["adsets"] = _table(con, "raw", "meta_adsets", root / "meta" / "adsets.csv")
        f["audiences"] = _table(con, "main", "adset_audiences")
        if f["audiences"].empty and not f["adsets"].empty:
            try:
                from core.memory.derived import _classifier
                A = _classifier()
                rows = f["adsets"].drop_duplicates("adset_id", keep="last").to_dict("records")
                f["audiences"] = pd.DataFrame([{"adset_id": str(r.get("adset_id")), **A.classify(r)} for r in rows])
            except Exception:
                f["audiences"] = pd.DataFrame()
        f["creatives"] = _table(con, "main", "meta_creatives", root / "meta" / "creatives.csv")
        if con is not None and _has(con, "main", "orders_enriched"):
            s = _q(con, "SELECT strftime(order_date, '%Y-%m') AS month, count(DISTINCT order_id) AS orders, "
                        "sum(price) AS revenue, sum(gross_profit) AS gross_profit, any_value(margin_mode) AS margin_mode "
                        "FROM main.orders_enriched GROUP BY 1 ORDER BY 1")
            for c in ("orders", "revenue", "gross_profit"):
                if c in s.columns:
                    s[c] = pd.to_numeric(s[c], errors="coerce").astype(float)
            f["store_m"] = s
            if not s.empty:
                modes = s.margin_mode.dropna()
                f["margin_mode"] = str(modes.iloc[-1]) if not modes.empty else None
            ln = _q(con, "SELECT order_id, order_date, product_name, sku, quantity, price, gross_profit, utm_source, "
                         "utm_medium, utm_campaign, utm_content FROM main.orders_enriched")
            for c in ("quantity", "price", "gross_profit"):
                if c in ln.columns:
                    ln[c] = pd.to_numeric(ln[c], errors="coerce").astype(float)
            f["lines"] = ln
        if f["data_to"] is None and not m.empty:
            f["data_to"] = str(m.month.max())
    finally:
        if con is not None:
            con.close()
    return f


def brand_info(root: Path) -> dict:
    root = Path(root)
    name, demo = root.name, False
    try:
        bb = json.loads((root / "brand_brain.json").read_text(encoding="utf-8"))
        name = (bb.get("identity") or {}).get("name") or bb.get("name") or name
    except (OSError, ValueError, AttributeError):
        pass
    try:
        import yaml
        ws = yaml.safe_load((root / "workspace.yaml").read_text(encoding="utf-8")) or {}
        name = name if name != root.name else (ws.get("name") or name)
        demo = bool(ws.get("demo"))
    except (OSError, ValueError, AttributeError, ImportError):
        pass
    return {"id": root.name, "name": str(name), "currency": currency.brand_currency(root), "demo": demo}


def load_google(root: Path) -> dict:
    """Google Ads, when connected (API sync or exports): campaigns by type, search terms, keywords, negatives, copy."""
    from core.engine import google_ads_desk as g
    root = Path(root)
    try:
        conn = g.get_connection_status(root)
    except Exception as e:
        return {"connected": False, "why": f"Could not read the Google Ads connection ({type(e).__name__})."}
    if not conn.get("has_google_ads"):
        return {"connected": False, "why": "Google Ads is not connected, so this report covers Meta only."}
    ctx = g._load_brand_context(root)
    rows, _ = g._load_google_campaign_rows(root, "0000-01-01", "9999-12-31", ctx.get("brand_tokens") or [])
    try:
        kw = g.get_keywords_state(root)
    except Exception:
        kw = {}
    ads = []
    p = root / "inputs" / "google_ads" / "ads_assets.csv"
    if p.is_file():
        try:
            ads = pd.read_csv(p, dtype=str).fillna("").to_dict("records")
        except (OSError, ValueError):
            ads = []
    return {"connected": True, "campaign_rows": rows, "keywords": kw, "ads": ads,
            "brand_tokens": ctx.get("brand_tokens") or [], "route": conn.get("route")}


# ------------------------------------------------------------------ analysis (pure: frames in, numbers out)

def _agg(df: pd.DataFrame, by) -> pd.DataFrame:
    g = df.groupby(by, dropna=False).agg(**{c: (c, "sum") for c in NUM + ["gp"]}, gp_known=("gp", lambda s: s.notna().any()))
    g.loc[~g.gp_known, "gp"] = np.nan
    return g.drop(columns="gp_known")


def _metrics(r) -> dict:
    s, v, p = _f(r.get("spend")) or 0.0, _f(r.get("purchase_value")) or 0.0, _f(r.get("purchases")) or 0.0
    gp = _f(r.get("gp"))
    return {"spend": round(s, 2), "revenue": round(v, 2), "roas": _r(_div(v, s)), "purchases": round(p, 1),
            "cpa": _r(_div(s, p)), "gross_profit": _r(gp), "profit": _r(None if gp is None else gp - s),
            "impressions": _r(r.get("impressions"), 0), "link_clicks": _r(r.get("link_clicks"), 0)}


def _rows(g: pd.DataFrame, key: str, total: float, order=None) -> list[dict]:
    out = []
    for k, r in g.iterrows():
        d = {key: k, **_metrics(r), "share": _r(_div(r.spend, total), 4)}
        out.append(d)
    if order:
        out.sort(key=lambda d: order.index(d[key]) if d[key] in order else len(order))
    else:
        out.sort(key=lambda d: -d["spend"])
    return out


def _with_gp(df: pd.DataFrame, rates: dict, overall: float | None) -> pd.DataFrame:
    df = df.copy()
    if overall is None:
        df["gp"] = np.nan
    else:
        df["gp"] = df.purchase_value * df.month.map(rates).fillna(overall)
    return df


def analyse(f: dict, *, brand: dict | None = None, google: dict | None = None, today: str | None = None) -> dict:
    """The whole report as numbers and rows. Frames as load() returns them; any of them may be empty."""
    brand = brand or {"id": "brand", "name": "Brand", "currency": "INR", "demo": False}
    m = f.get("meta_m") if isinstance(f.get("meta_m"), pd.DataFrame) else pd.DataFrame()
    rep: dict = {"brand": brand, "built_at": datetime.now().isoformat(timespec="seconds"), "today": today,
                 "data_to": f.get("data_to"), "has_meta": False, "notes": []}
    if m.empty or float(m.spend.sum()) <= 0:
        rep["why_empty"] = "No Meta ad history is in the warehouse yet. Pull the ad account and run the sync first."
        rep["google"] = analyse_google(google)
        rep["day_one"], rep["findings"] = [], []
        if rep["google"].get("connected"):
            rep["findings"] = rep["google"].get("findings", [])
        return rep
    rep["has_meta"] = True
    camp_m, adset_m, ad_m = (m[m.level == lv].copy() for lv in ("campaign", "adset", "ad"))
    top = camp_m if not camp_m.empty else (adset_m if not adset_m.empty else ad_m)
    rep["spend_level"] = "campaign" if top is camp_m else ("ad set" if top is adset_m else "ad")

    # ---- costs: the store's gross profit per unit of sales, by month (the engine's own gross profit)
    s = f.get("store_m") if isinstance(f.get("store_m"), pd.DataFrame) else pd.DataFrame()
    rates: dict = {}
    overall = None
    if not s.empty and "gross_profit" in s.columns and s.gross_profit.notna().any() and float(s.revenue.fillna(0).sum()) > 0:
        ok = s[(s.revenue > 0) & s.gross_profit.notna()]
        rates = dict(zip(ok.month, ok.gross_profit / ok.revenue))
        overall = float(ok.gross_profit.sum() / ok.revenue.sum()) if not ok.empty else None
    mode = f.get("margin_mode")
    if mode == "ROAS_MER_FALLBACK":
        rates, overall = {}, None
    has_costs = overall is not None
    rep["costs"] = {"known": has_costs, "margin_mode": mode, "gp_rate": _r(overall, 4),
                    "breakeven_roas": _r(1 / overall) if overall and overall > 0 else None,
                    "basis": {"POAS_EXACT": "exact product costs for each item sold",
                              "POAS_ESTIMATED": "estimated product costs (category margins)"}.get(mode or "", "no product costs")}

    # ---- totals and months
    tm = _with_gp(top, rates, overall)
    months = tm.groupby("month").agg(**{c: (c, "sum") for c in NUM + ["gp"]}).sort_index()
    if not has_costs:
        months["gp"] = np.nan
    total_spend = float(months.spend.sum())
    tot = _metrics(months.sum(min_count=1))
    store_by_m = dict(zip(s.month, s.revenue)) if not s.empty else {}
    store_rev = sum(float(store_by_m.get(mo) or 0) for mo in months.index)
    firsts = ad_m[ad_m.spend > 0].groupby("ad_id").month.min() if not ad_m.empty else pd.Series(dtype=str)
    new_ads = firsts.value_counts().to_dict()
    rep["totals"] = {**tot, "first_month": str(months.index.min()), "last_month": str(months.index.max()),
                     "months": int((months.spend > 0).sum()),
                     "campaigns": int(camp_m[camp_m.spend > 0].entity_id.nunique()) if not camp_m.empty else None,
                     "adsets": int(adset_m[adset_m.spend > 0].entity_id.nunique()) if not adset_m.empty else None,
                     "ads": int(ad_m[ad_m.spend > 0].entity_id.nunique()) if not ad_m.empty else None,
                     "store_revenue": _r(store_rev) if store_by_m else None,
                     "mer": _r(_div(store_rev, total_spend)) if store_by_m else None,
                     "meta_share_of_store": _r(_div(tot["revenue"], store_rev), 4) if store_rev else None}
    rep["months"] = [{"month": mo, **_metrics(r), "store_revenue": _r(store_by_m.get(mo)),
                      "new_ads": int(new_ads.get(mo, 0)), "gp_rate": _r(rates.get(mo, overall), 4)}
                     for mo, r in months.iterrows()]
    over = [x for x in rep["months"] if x["store_revenue"] and x["revenue"] > x["store_revenue"]]
    rep["overclaim_months"] = [x["month"] for x in over]

    # ---- reconcile the levels below the top one
    def cover(df):
        return _r(_div(df.spend.sum(), total_spend), 4) if not df.empty else 0.0
    rep["coverage"] = {"adset": cover(adset_m), "ad": cover(ad_m)}

    # ---- lookups
    camps = {str(r.get("campaign_id")): r for r in (f.get("campaigns") if isinstance(f.get("campaigns"), pd.DataFrame)
                                                     else pd.DataFrame()).to_dict("records")}
    adsets = {str(r.get("adset_id")): r for r in (f.get("adsets") if isinstance(f.get("adsets"), pd.DataFrame)
                                                   else pd.DataFrame()).to_dict("records")}
    auds = {str(r.get("adset_id")): r for r in (f.get("audiences") if isinstance(f.get("audiences"), pd.DataFrame)
                                                 else pd.DataFrame()).to_dict("records")}
    crs = {str(r.get("ad_id")): r for r in (f.get("creatives") if isinstance(f.get("creatives"), pd.DataFrame)
                                             else pd.DataFrame()).to_dict("records")}
    camp_names = {str(k): v for k, v in camp_m.groupby("entity_id").entity_name.last().items()} if not camp_m.empty else {}
    adset_names = {str(k): v for k, v in adset_m.groupby("entity_id").entity_name.last().items()} if not adset_m.empty else {}
    adset_camp = {}
    for df in (adset_m, ad_m):
        if not df.empty:
            for a, c in df.dropna(subset=["adset_id"]).groupby("adset_id").campaign_id.last().items():
                adset_camp.setdefault(str(a), str(c))
    for a, r in adsets.items():
        adset_camp.setdefault(a, str(r.get("campaign_id")))

    def stage_of(adset_id: str) -> tuple[str, str]:
        a = dict(adsets.get(adset_id) or {})
        a.setdefault("adset_name", adset_names.get(adset_id))
        cid = adset_camp.get(adset_id)
        c = dict(camps.get(cid) or {})
        c.setdefault("campaign_name", camp_names.get(cid))
        return infer_stage(a, c, auds.get(adset_id))

    # ---- funnel stages (ad set level)
    base_s = adset_m if not adset_m.empty else ad_m
    stage_rows, stage_months, stage_basis = [], [], {}
    if not base_s.empty:
        sm = _with_gp(base_s, rates, overall)
        sids = sm.entity_id.astype(str) if base_s is adset_m else sm.adset_id.fillna("").astype(str)
        st = {a: stage_of(a) for a in sids.unique()}
        sm["stage"] = sids.map(lambda a: st[a][0])
        sm["basis"] = sids.map(lambda a: st[a][1])
        sm["_aid"] = sids
        g = _agg(sm, "stage")
        stage_rows = _rows(g, "stage", total_spend, list(STAGES))
        n_adsets = sm.groupby("stage")._aid.nunique().to_dict()
        for r in stage_rows:
            r["label"] = STAGE_LABEL.get(r["stage"], r["stage"])
            r["adsets"] = int(n_adsets.get(r["stage"], 0))
        pb = sm[sm._aid.map(lambda a: _s((auds.get(a) or {}).get("audience_type")) == "past_buyers")]
        for r in stage_rows:
            if r["stage"] == "Bottom":
                r["past_buyers_spend"] = _r(pb.spend.sum())
        sb = sm.groupby(sm.basis.str.split(":").str[0]).spend.sum()
        stage_basis = {k: _r(_div(v, sm.spend.sum()), 4) for k, v in sb.sort_values(ascending=False).items()}
        for mo, grp in sm.groupby("month"):
            stage_months.append({"month": mo, **{k: _r(grp[grp.stage == k].spend.sum()) for k in STAGES}})
    rest = total_spend - sum(r["spend"] for r in stage_rows)
    if stage_rows and rest > max(1.0, 0.001 * total_spend):
        stage_rows.append({"stage": "Not split", "label": "Not split by ad set", "spend": round(rest, 2),
                           "share": _r(rest / total_spend, 4), "adsets": 0})
    rep["stages"] = {"rows": stage_rows, "by_month": sorted(stage_months, key=lambda x: x["month"]), "basis": stage_basis}

    # ---- ads (one row each): format, stage, audience, angle, product mix
    lines = f.get("lines") if isinstance(f.get("lines"), pd.DataFrame) else pd.DataFrame()
    ads = pd.DataFrame()
    if not ad_m.empty:
        am = _with_gp(ad_m, rates, overall)
        ads = am.groupby("entity_id").agg(name=("entity_name", "last"), campaign_id=("campaign_id", "last"),
                                          adset_id=("adset_id", "last"), first=("month", "min"), last=("month", "max"),
                                          **{c: (c, "sum") for c in NUM + ["gp"]})
        if not has_costs:
            ads["gp"] = np.nan
        ads.index = ads.index.astype(str)
    mix = _ad_mix(lines, ads)
    rep["tracking"] = mix["summary"]
    ad_rows: list[dict] = []
    for aid, r in ads.iterrows():
        c = crs.get(aid) or {}
        fg, fb = format_group(c.get("format"), r["name"], c.get("object_type"))
        stg, _ = stage_of(_s(r.adset_id)) if _s(r.adset_id) else ("Unknown", "")
        cid = _s(r.campaign_id) or adset_camp.get(_s(r.adset_id), "")
        gp = _f(r.gp)
        mx = mix["by_ad"].get(aid)
        gp_basis = "store average for its months" if gp is not None else None
        if has_costs and mx and mx["lines"] >= MIN_MIX_LINES and mx["rate"] is not None:
            gp, gp_basis = float(r.purchase_value) * mx["rate"], f"its own sales mix ({mx['orders']} tracked orders)"
        row = {"ad_id": aid, "name": _s(r["name"]) or aid, "campaign": camp_names.get(cid) or _s((camps.get(cid) or {}).get("campaign_name")),
               "campaign_id": cid, "adset_id": _s(r.adset_id), "format": fg, "format_basis": fb, "stage": stg,
               "audience": audience_group(auds.get(_s(r.adset_id)), camps.get(cid)),
               "angle": copy_angle(c.get("primary_text"), c.get("headline")),
               "first_line": _first_line(c.get("primary_text") or c.get("headline")),
               "product": (mx or {}).get("top_product"), "first": r["first"], "last": r["last"],
               **_metrics({**r.to_dict(), "gp": gp}), "gp_basis": gp_basis}
        ad_rows.append(row)
    if ad_rows:
        ad_rows = _named_products(ad_rows, lines)
    rep["ads_count"] = len(ad_rows)
    adf = pd.DataFrame(ad_rows)

    def by(col: str, order=None) -> list[dict]:
        if adf.empty:
            return []
        d = adf.assign(gp=adf.gross_profit, purchase_value=adf.revenue)
        g = d.groupby(col, dropna=False).agg(spend=("spend", "sum"), purchase_value=("purchase_value", "sum"),
                                              purchases=("purchases", "sum"), impressions=("impressions", "sum"),
                                              link_clicks=("link_clicks", "sum"), gp=("gp", lambda x: x.sum(min_count=1)),
                                              ads=("ad_id", "count"), first=("first", "min"), last=("last", "max"))
        out = []
        for k, r in g.iterrows():
            out.append({col: k, **_metrics(r), "share": _r(_div(r.spend, total_spend), 4), "ads": int(r.ads),
                        "first": r["first"], "last": r["last"]})
        out.sort(key=lambda d: (order.index(d[col]) if order and d[col] in order else 99, -d["spend"]))
        return out

    ad_rest = total_spend - float(adf.spend.sum()) if not adf.empty else total_spend
    rep["formats"] = by("format", list(FORMATS))
    rep["format_basis"] = (adf.groupby("format_basis").spend.sum() / max(adf.spend.sum(), 1e-9)).round(4).to_dict() if not adf.empty else {}
    rep["audiences"] = _audience_rows(adset_m, auds, camps, adset_camp, rates, overall, total_spend, ad_m)
    rep["angles"] = by("angle")
    for a in rep["angles"]:
        ex = adf[adf.angle == a["angle"]].sort_values("spend", ascending=False)
        a["example"] = next((x for x in ex.first_line if x), "")
        a["example_ad"] = ex["name"].iloc[0] if not ex.empty else ""
    rep["ad_level_gap"] = _r(ad_rest) if ad_rest > max(1.0, 0.001 * total_spend) else 0.0

    # ---- products
    rep["products"] = _products(lines, mix, adf, total_spend, has_costs)

    # ---- top and bottom ads
    acpa = _div(tot["spend"], tot["purchases"]) or 0.0
    floor = max(2 * acpa, 0.0025 * total_spend)
    rep["ad_floor"] = _r(floor)
    elig = adf[adf.spend >= floor] if not adf.empty else adf
    key = "profit" if has_costs else "roas"
    if not elig.empty:
        ranked = elig.sort_values([key, "spend"], ascending=[False, False])
        topn = ranked.head(10)
        bottom = ranked[~ranked.ad_id.isin(topn.ad_id)].sort_values([key, "spend"], ascending=[True, False]).head(10)
        rep["top_ads"], rep["bottom_ads"] = topn.to_dict("records"), bottom.to_dict("records")
    else:
        rep["top_ads"], rep["bottom_ads"] = [], []
    rep["rank_by"] = key

    # ---- profit view: good ROAS, lost money
    aroas = tot["roas"] or 0.0
    traps = (adf[(adf.spend >= floor) & (adf.roas >= aroas) & (adf.profit < 0)].sort_values("profit")
             if has_costs and not adf.empty else pd.DataFrame())
    rep["roas_traps"] = traps.head(15).to_dict("records") if not traps.empty else []
    rep["losing_ads"] = _losers(adf) if has_costs else None
    rep["roas_bands"] = _roas_bands(adf, (rep.get("costs") or {}).get("breakeven_roas"), aroas) if has_costs else []
    rep["no_sale_ads"] = _no_sale(adf, acpa)

    # ---- Google, findings, day one
    rep["google"] = analyse_google(google)
    rep["findings"] = findings(rep, adf)
    rep["day_one"] = day_one(rep)
    return clean(rep)


def clean(x):
    """JSON-safe: NaN and infinity become None, numpy numbers become Python numbers."""
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return None if not np.isfinite(x) else float(x)
    if isinstance(x, (np.bool_,)):
        return bool(x)
    if x is pd.NaT:
        return None
    return x


def _first_line(text) -> str:
    t = _s(text).split("\n")[0].split(" | ")[0].strip()
    t = re.sub(r"\{\{[^}]*\}\}", "the product", t)
    return (t[:117] + "...") if len(t) > 120 else t


def _is_meta(src, med) -> bool:
    return _s(src).strip().lower() in META_SOURCES and _s(med).strip().lower() in PAID_MEDIUMS


def _ad_mix(lines: pd.DataFrame, ads: pd.DataFrame) -> dict:
    """Order lines a Meta ad is tracked to (utm_content = the ad's id or name): its products, orders, gross profit."""
    out = {"by_ad": {}, "summary": {"tracked_lines": 0, "tracked_orders": 0, "tracked_revenue": None, "ads_with_orders": 0,
                                    "meta_paid_lines": 0}}
    if lines.empty or "utm_content" not in lines.columns or ads.empty:
        return out
    ln = lines.copy()
    low = lambda c: ln[c].fillna("").astype(str).str.strip().str.lower() if c in ln.columns else pd.Series("", index=ln.index)
    meta = low("utm_source").isin(META_SOURCES) & low("utm_medium").isin(PAID_MEDIUMS)
    out["summary"]["meta_paid_lines"] = int(meta.sum())
    ids = set(ads.index.astype(str))
    names = {str(n).strip().lower(): str(i) for i, n in ads["name"].items() if _s(n)}
    uc = ln.utm_content.map(lambda v: _s(v).strip())
    ln["ad"] = uc.map(lambda v: v if v in ids else names.get(v.lower()))
    t = ln[ln.ad.notna()]
    if t.empty:
        return out
    out["summary"].update({"tracked_lines": int(len(t)), "tracked_orders": int(t.order_id.nunique()),
                           "tracked_revenue": _r(t.price.sum()), "ads_with_orders": int(t.ad.nunique())})
    for aid, g in t.groupby("ad"):
        rev = float(g.price.sum())
        gp = float(g.gross_profit.sum()) if g.gross_profit.notna().any() else None
        top = g.groupby("product_name").price.sum().sort_values(ascending=False)
        out["by_ad"][str(aid)] = {"lines": int(len(g)), "orders": int(g.order_id.nunique()), "revenue": rev,
                                  "rate": (gp / rev) if gp is not None and rev > 0 else None,
                                  "top_product": str(top.index[0]) if len(top) else None,
                                  "products": {str(k): float(v) for k, v in top.items()}}
    out["tracked"] = t
    return out


def _named_products(rows: list[dict], lines: pd.DataFrame) -> list[dict]:
    """Ads with no tracked orders: the product named in the ad's own name or first line, if a store product is."""
    names = sorted({_s(n) for n in (lines.product_name.dropna().unique() if not lines.empty and "product_name" in lines else [])
                    if len(_s(n)) >= 4}, key=len, reverse=True)
    if not names:
        return rows
    rx = [(n, re.compile(rf"(?<![a-z0-9]){re.escape(n.lower())}(?![a-z0-9])")) for n in names[:2000]]
    for r in rows:
        if r.get("product"):
            r["product_basis"] = "tracked orders"
            continue
        hay = f"{r.get('name', '')} {r.get('first_line', '')}".lower()
        hit = next((n for n, p in rx if p.search(hay)), None)
        if hit:
            r["product"], r["product_basis"] = hit, "named in the ad"
    return rows


def _audience_rows(adset_m, auds, camps, adset_camp, rates, overall, total_spend, ad_m=None) -> list[dict]:
    """Spend by audience kind, from the ad set rows (or the ad rows' ad set ids when only ads were pulled)."""
    if adset_m.empty and (ad_m is None or ad_m.empty):
        return []
    sm = _with_gp(adset_m if not adset_m.empty else ad_m, rates, overall)
    sm["aid"] = (sm.entity_id if not adset_m.empty else sm.adset_id.fillna("")).astype(str)
    sm["group"] = sm.aid.map(lambda a: audience_group(auds.get(a), camps.get(adset_camp.get(a))))
    g = sm.groupby("group").agg(**{c: (c, "sum") for c in NUM}, gp=("gp", lambda x: x.sum(min_count=1)),
                                adsets=("aid", "nunique"), first=("month", "min"), last=("month", "max"))
    out = []
    for k, r in g.iterrows():
        out.append({"audience": k, **_metrics(r), "share": _r(_div(r.spend, total_spend), 4), "adsets": int(r.adsets),
                    "first": r["first"], "last": r["last"]})
    return sorted(out, key=lambda d: -d["spend"])


def _products(lines: pd.DataFrame, mix: dict, adf: pd.DataFrame, total_spend: float, has_costs: bool) -> dict:
    out: dict = {"store": [], "meta": [], "basis": None, "spend_covered": None}
    if not lines.empty and "product_name" in lines.columns:
        g = lines.groupby("product_name").agg(revenue=("price", "sum"), units=("quantity", "sum"),
                                              orders=("order_id", "nunique"), gp=("gross_profit", lambda x: x.sum(min_count=1)))
        g = g.sort_values("revenue", ascending=False).head(12)
        tot = float(lines.price.sum()) or 1.0
        out["store"] = [{"product": k, "revenue": _r(r.revenue), "units": _r(r.units, 0), "orders": int(r.orders),
                         "share": _r(r.revenue / tot, 4), "gross_profit": _r(r.gp) if has_costs else None,
                         "margin": _r(_div(r.gp, r.revenue), 4) if has_costs else None} for k, r in g.iterrows()]
    t = mix.get("tracked")
    if isinstance(t, pd.DataFrame) and not t.empty and not adf.empty:
        out["basis"] = "orders tracked to an ad (UTM)"
        spend = dict(zip(adf.ad_id.astype(str), adf.spend))
        names = dict(zip(adf.ad_id.astype(str), adf["name"]))
        alloc: dict[str, float] = {}
        for aid, x in mix["by_ad"].items():
            tot = sum(x["products"].values()) or 1.0
            for p, v in x["products"].items():
                alloc[p] = alloc.get(p, 0.0) + spend.get(aid, 0.0) * v / tot
        g = t.groupby("product_name").agg(revenue=("price", "sum"), units=("quantity", "sum"), orders=("order_id", "nunique"),
                                          gp=("gross_profit", lambda x: x.sum(min_count=1)))
        rows = []
        for p, r in g.sort_values("revenue", ascending=False).head(12).iterrows():
            ads_p = (t[t.product_name == p].groupby("ad").price.sum().sort_values(ascending=False).head(3))
            sp = alloc.get(p)
            rows.append({"product": p, "revenue": _r(r.revenue), "units": _r(r.units, 0), "orders": int(r.orders),
                         "spend": _r(sp), "roas": _r(_div(r.revenue, sp)),
                         "gross_profit": _r(r.gp) if has_costs else None,
                         "profit": _r(r.gp - sp) if has_costs and sp is not None and r.gp == r.gp else None,
                         "top_ads": [{"ad_id": a, "name": names.get(str(a), str(a)), "revenue": _r(v)} for a, v in ads_p.items()]})
        out["meta"] = rows
        out["spend_covered"] = _r(_div(sum(spend.get(a, 0.0) for a in mix["by_ad"]), total_spend), 4)
    elif not adf.empty and "product" in adf.columns and adf["product"].notna().any():
        out["basis"] = "the product named in the ad"
        d = adf[adf["product"].notna()]
        g = d.groupby("product").agg(spend=("spend", "sum"), revenue=("revenue", "sum"), purchases=("purchases", "sum"),
                                     gp=("gross_profit", lambda x: x.sum(min_count=1)))
        rows = []
        for p, r in g.sort_values("revenue", ascending=False).head(12).iterrows():
            top = d[d["product"] == p].sort_values("revenue", ascending=False).head(3)
            rows.append({"product": p, "revenue": _r(r.revenue), "orders": _r(r.purchases, 0), "spend": _r(r.spend),
                         "roas": _r(_div(r.revenue, r.spend)), "gross_profit": _r(r.gp) if has_costs else None,
                         "profit": _r(r.gp - r.spend) if has_costs and r.gp == r.gp else None,
                         "top_ads": [{"ad_id": x["ad_id"], "name": x["name"], "revenue": _r(x["revenue"])}
                                     for x in top.to_dict("records")]})
        out["meta"] = rows
        out["spend_covered"] = _r(_div(d.spend.sum(), total_spend), 4)
    return out


def _losers(adf: pd.DataFrame) -> dict | None:
    if adf.empty or adf.profit.isna().all():
        return None
    lo = adf[adf.profit < 0].sort_values("profit")
    cols = [c for c in ("name", "profit", "spend", "roas", "format", "stage", "campaign") if c in lo.columns]
    return {"ads": int(len(lo)), "spend": _r(lo.spend.sum()), "loss": _r(lo.profit.sum()),
            "worst": lo.head(10)[cols].to_dict("records")}


def _roas_bands(adf: pd.DataFrame, breakeven: float | None, aroas: float) -> list[dict]:
    """Every ad with spend, put in one of three ROAS bands: under break-even, between break-even and the account's
    ROAS, and above the account's ROAS. Spend, sales and profit add up to the ad-level totals."""
    if adf.empty or not breakeven:
        return []
    d = adf[adf.spend > 0]
    lo_cut, hi_cut = float(breakeven), max(float(aroas or 0), float(breakeven))
    bands = [(f"Under break-even ({_x(lo_cut)})", d[d.roas.fillna(0) < lo_cut]),
             (f"Break-even to account ROAS ({_x(lo_cut)} to {_x(hi_cut)})", d[(d.roas.fillna(0) >= lo_cut) & (d.roas.fillna(0) < hi_cut)]),
             (f"Above account ROAS ({_x(hi_cut)} and up)", d[d.roas.fillna(0) >= hi_cut])]
    out = []
    for label, g in bands:
        sp, pv = float(g.spend.sum()), float(g.revenue.sum())
        out.append({"band": label, "ads": int(len(g)), "spend": _r(sp), "revenue": _r(pv), "roas": _div(pv, sp),
                    "profit": _r(g.profit.sum()) if g.profit.notna().any() else None,
                    "losing": int((g.profit < 0).sum())})
    return out


def _no_sale(adf: pd.DataFrame, acpa: float) -> dict | None:
    if adf.empty or not acpa:
        return None
    z = adf[(adf.purchases <= 0) & (adf.spend >= 2 * acpa)]
    return {"ads": int(len(z)), "spend": _r(z.spend.sum()), "line": _r(2 * acpa),
            "worst": z.sort_values("spend", ascending=False).head(3)[["name", "spend"]].to_dict("records")}


GOOGLE_TYPE = {"search_brand": "Search (brand)", "search_nonbrand": "Search (non-brand)", "pmax": "Performance Max",
               "standard_shopping": "Shopping", "demand_gen": "Demand Gen and YouTube"}


def analyse_google(g: dict | None) -> dict:
    if not g or not g.get("connected"):
        return {"connected": False, "why": (g or {}).get("why") or "Google Ads is not connected, so this report covers Meta only."}
    rows = pd.DataFrame(g.get("campaign_rows") or [])
    out: dict = {"connected": True, "route": g.get("route")}
    if rows.empty:
        out["why"] = "Google Ads is connected but no campaign rows are saved yet."
        rows = pd.DataFrame(columns=["date", "campaign", "campaign_type", "spend", "clicks", "conversions", "conversion_value"])
    for c in ("spend", "clicks", "conversions", "conversion_value"):
        rows[c] = pd.to_numeric(rows.get(c), errors="coerce").fillna(0.0)
    sp, cv = float(rows.spend.sum()), float(rows.conversion_value.sum())
    out["totals"] = {"spend": _r(sp), "conversion_value": _r(cv), "roas": _r(_div(cv, sp)),
                     "conversions": _r(rows.conversions.sum(), 1), "cpa": _r(_div(sp, rows.conversions.sum())),
                     "first": str(rows.date.min())[:7] if len(rows) else None, "last": str(rows.date.max())[:7] if len(rows) else None}
    rows["type"] = rows.campaign_type.map(lambda t: GOOGLE_TYPE.get(_s(t), _s(t).replace("_", " ").capitalize() or "Other"))

    def grp(col):
        r = []
        for k, x in rows.groupby(col):
            s = float(x.spend.sum())
            r.append({col: k, "spend": _r(s), "share": _r(_div(s, sp), 4), "conversions": _r(x.conversions.sum(), 1),
                      "conversion_value": _r(x.conversion_value.sum()), "roas": _r(_div(x.conversion_value.sum(), s)),
                      "cpa": _r(_div(s, x.conversions.sum())), "campaigns": int(x.campaign.nunique())})
        return sorted(r, key=lambda d: -d["spend"])
    out["by_type"] = grp("type")
    out["campaigns"] = grp("campaign")[:12]
    kw = g.get("keywords") or {}
    st = kw.get("search_terms") or []
    out["search_terms"] = {
        "count": len(st),
        "best": sorted([x for x in st if (x.get("conversions") or 0) > 0], key=lambda x: -(x.get("conversion_value") or 0))[:10],
        "wasted": sorted([x for x in st if (x.get("conversions") or 0) <= 0 and (x.get("spend") or 0) > 0],
                         key=lambda x: -(x.get("spend") or 0))[:10],
        "wasted_spend": _r(sum((x.get("spend") or 0) for x in st if (x.get("conversions") or 0) <= 0)),
        "wasted_count": sum(1 for x in st if (x.get("conversions") or 0) <= 0 and (x.get("spend") or 0) > 0),
        "tier_spend": kw.get("tier_spend") or {}}
    out["keywords"] = [{k: x.get(k) for k in ("keyword", "match_type", "campaign", "quality_score", "spend", "conversions",
                                               "conversion_value", "roas", "intent_tier")} for x in (kw.get("keywords") or [])[:12]]
    saved = kw.get("saved_negatives") or []
    sugg = [x for x in (kw.get("negative_candidates") or []) if not x.get("already_saved")]
    out["negatives"] = {"in_place": [{"term": x.get("term"), "match_type": x.get("match_type")} for x in saved][:25],
                        "in_place_count": len(saved),
                        "to_add": [{"term": x.get("term"), "match_type": x.get("match_type"), "wasted_spend": x.get("wasted_spend"),
                                    "reason": x.get("reason")} for x in sugg][:12],
                        "to_add_spend": _r(sum((x.get("wasted_spend") or 0) for x in sugg))}
    # messaging: the angles in the responsive search ads' headlines and descriptions
    from core.engine import google_ads_desk as gd
    angles: dict[str, dict] = {}
    for a in g.get("ads") or []:
        text = f"{a.get('headlines', '')} {a.get('descriptions', '')}".replace("|", " ")
        found = gd._classify_copy_angles(text, g.get("brand_tokens") or [], set()) or ["plain"]
        s = float(pd.to_numeric(a.get("spend"), errors="coerce") or 0)
        v = float(pd.to_numeric(a.get("conversion_value"), errors="coerce") or 0)
        main = found[0]
        x = angles.setdefault(main, {"angle": main.replace("_", " "), "ads": 0, "spend": 0.0, "conversion_value": 0.0})
        x["ads"] += 1
        x["spend"] += s
        x["conversion_value"] += v
    out["messaging"] = sorted([{**x, "spend": _r(x["spend"]), "conversion_value": _r(x["conversion_value"]),
                                "roas": _r(_div(x["conversion_value"], x["spend"]))} for x in angles.values()],
                              key=lambda d: -(d["spend"] or 0))
    out["audiences_note"] = ("Google Ads exports and the read-only sync do not carry audience segments, so audiences are "
                             "not shown for Google.")
    out["findings"] = _google_findings(out)
    return out


def _google_findings(g: dict) -> list[dict]:
    f = []
    st = g.get("search_terms") or {}
    if (st.get("wasted_spend") or 0) > 0:
        w = st["wasted"][:3]
        f.append({"id": "g_wasted_terms", "area": "Google", "title": "Search terms that never sold",
                  "text": f"{st.get('wasted_count', 0)} search terms with spend and no sale cost "
                          f"{{wasted_spend}} in all. Biggest: " + ", ".join(f"\"{x.get('search_term')}\"" for x in w) + ".",
                  "numbers": {"wasted_spend": st["wasted_spend"]}, "at_stake": st["wasted_spend"], "kind": "waste"})
    neg = g.get("negatives") or {}
    if neg.get("to_add"):
        f.append({"id": "g_negatives", "area": "Google", "title": "Negative keywords to add",
                  "text": f"{_n(len(neg['to_add']), 'negative keyword')} worth adding; "
                          f"{_n(neg.get('in_place_count', 0), 'negative')} saved in the Google desk now.",
                  "numbers": {"to_add_spend": neg.get("to_add_spend")}, "at_stake": neg.get("to_add_spend") or 0, "kind": "waste"})
    return f


# ------------------------------------------------------------------ findings and the day-one page (code, not a model)

def findings(rep: dict, adf: pd.DataFrame) -> list[dict]:
    """What could have been done better, each tied to the numbers that show it, ranked by the money it touches."""
    cur = rep["brand"]["currency"]
    money = lambda v: currency.fmt_money(v, cur, compact=False)
    out: list[dict] = []
    tot, costs = rep["totals"], rep["costs"]
    if not costs["known"]:
        out.append({"id": "no_costs", "area": "Data", "title": "Profit is not known",
                    "text": "There are no product costs, so this report reads ROAS only. An ad can show a good ROAS "
                            "and still lose money. Add product costs (Costs screen) and rebuild.",
                    "numbers": {}, "at_stake": None, "kind": "data", "rank": 0})
    lo = rep.get("losing_ads")
    if lo and lo["ads"]:
        w = lo["worst"][0] if lo["worst"] else None
        out.append({"id": "losing_ads", "area": "Ads", "title": f"{_n(lo['ads'], 'ad')} lost money after costs",
                    "text": f"They spent {money(lo['spend'])} and lost {money(-lo['loss'])} after product, shipping, "
                            f"fees and returns." + (f" The worst was \"{w['name']}\": {money(w['profit'])} on "
                                                    f"{money(w['spend'])}." if w else ""),
                    "numbers": {"ads": lo["ads"], "spend": lo["spend"], "loss": lo["loss"]}, "at_stake": -lo["loss"], "kind": "loss"})
    traps = rep.get("roas_traps") or []
    if traps:
        loss = sum(t["profit"] for t in traps)
        t0 = traps[0]
        out.append({"id": "roas_traps", "area": "Profit", "title": f"{_n(len(traps), 'ad')} looked good on ROAS but lost money",
                    "text": f"Each beat the account's ROAS of {_x(tot['roas'])} yet lost {money(-loss)} in all after costs. "
                            f"\"{t0['name']}\" ran at {_x(t0['roas'])} and lost {money(-t0['profit'])}. "
                            f"Break-even ROAS is {_x(costs['breakeven_roas'])} for the store as a whole; these ads sold "
                            f"lower-margin items or ran in low-margin months.",
                    "numbers": {"ads": len(traps), "loss": _r(loss)}, "at_stake": -loss, "kind": "loss"})
    ns = rep.get("no_sale_ads")
    if ns and ns["ads"]:
        out.append({"id": "no_sale_ads", "area": "Testing", "title": f"{_n(ns['ads'], 'ad')} spent with no sale",
                    "text": f"Each spent at least {money(ns['line'])} (twice the account's cost per purchase) and sold "
                            f"nothing, {money(ns['spend'])} in all. A kill rule at that line would have stopped them.",
                    "numbers": {"ads": ns["ads"], "spend": ns["spend"]}, "at_stake": ns["spend"], "kind": "waste"})
    bad_m = [x for x in rep["months"] if x["profit"] is not None and x["profit"] < 0]
    if bad_m and costs["known"]:
        loss = sum(x["profit"] for x in bad_m)
        names = ", ".join(_month_label(x["month"]) for x in sorted(bad_m, key=lambda x: x["profit"])[:4])
        out.append({"id": "losing_months", "area": "Budget", "title": f"Ads lost money in {len(bad_m)} of {len(rep['months'])} months",
                    "text": f"Profit after ads was below zero in {len(bad_m)} months, {money(-loss)} in all. Worst: {names}.",
                    "numbers": {"months": len(bad_m), "loss": _r(loss)}, "at_stake": -loss, "kind": "loss"})
    cold = adf[(adf.stage == "Top") & (adf.format != "Unknown")] if not adf.empty else adf
    if not cold.empty and float(cold.spend.sum()) > 0:
        cs = float(cold.spend.sum())
        g = cold.groupby("format").agg(spend=("spend", "sum"), rev=("revenue", "sum"))
        g = g[g.spend >= 0.10 * cs]
        g["roas"] = g.rev / g.spend
        if len(g) >= 2:
            bf, wf = g.roas.idxmax(), g.roas.idxmin()
            if g.roas[wf] < 0.8 * g.roas[bf]:
                gap = float(g.spend[wf] * (g.roas[bf] - g.roas[wf]) * costs["gp_rate"]) if costs["known"] else None
                out.append({"id": "format_gap", "area": "Creative", "title": f"{wf} ads for new people earned less than {bf}",
                            "text": f"Among top-of-funnel ads, {wf} took {g.spend[wf] / cs * 100:.0f}% of spend at "
                                    f"{_x(g.roas[wf])}; {bf} ran at {_x(g.roas[bf])} on {g.spend[bf] / cs * 100:.0f}%."
                                    + (f" At the {bf} return, that spend would have made up to {money(gap)} more gross "
                                       f"profit (an upper bound, as {bf} may not have scaled that far)." if gap else ""),
                            "numbers": {"weak_roas": _r(g.roas[wf]), "best_roas": _r(g.roas[bf])}, "at_stake": gap,
                            "kind": "estimate"})
    for a in rep["audiences"]:
        if (a["share"] or 0) >= 0.05 and a["profit"] is not None and a["profit"] < 0:
            out.append({"id": f"aud_{a['audience']}", "area": "Audiences", "title": f"{a['audience']} audiences lost money",
                        "text": f"{a['adsets']} ad sets spent {money(a['spend'])} ({a['share'] * 100:.0f}% of spend) at "
                                f"{_x(a['roas'])} and lost {money(-a['profit'])} after costs.",
                        "numbers": {"spend": a["spend"], "profit": a["profit"]}, "at_stake": -a["profit"], "kind": "loss"})
    stg = {r["stage"]: r for r in rep["stages"]["rows"]}
    b = stg.get("Bottom")
    if b and (b["share"] or 0) >= 0.35:
        out.append({"id": "warm_heavy", "area": "Funnel", "title": f"Warm audiences took {b['share'] * 100:.0f}% of spend",
                    "text": f"Bottom-of-funnel ad sets spent {money(b['spend'])} at {_x(b['roas'])}. Meta's credit is "
                            f"the most inflated there, as many of these people would have bought anyway. A holdout test "
                            f"shows how much of it is real.",
                    "numbers": {"share": b["share"]}, "at_stake": None, "kind": "estimate"})
    t = stg.get("Top")
    if t and t["profit"] is not None and t["profit"] < 0 and b and (b["profit"] or 0) > 0:
        out.append({"id": "cold_losing", "area": "Funnel", "title": "Cold audiences lost money, warm ones made it",
                    "text": f"Top of funnel lost {money(-t['profit'])} on {money(t['spend'])}; bottom made "
                            f"{money(b['profit'])}. The warm profit rests on the new people the cold spend brought in.",
                    "numbers": {"top_profit": t["profit"]}, "at_stake": None, "kind": "estimate"})
    if not adf.empty and tot["months"] and tot.get("ads"):
        per = tot["ads"] / max(tot["months"], 1)
        if per < 3:
            out.append({"id": "few_new_ads", "area": "Creative", "title": "Few new ads were tested",
                        "text": f"{rep['totals']['ads']} ads over {tot['months']} months, about {per:.1f} a month. "
                                f"Meta needs a steady flow of new creative to find new buyers.",
                        "numbers": {"per_month": _r(per, 1)}, "at_stake": None, "kind": "testing"})
        top1 = adf.sort_values("spend", ascending=False).iloc[0]
        if tot["spend"] and top1.spend / tot["spend"] >= 0.25:
            out.append({"id": "one_ad", "area": "Creative", "title": "One ad carried the account",
                        "text": f"\"{top1['name']}\" took {top1.spend / tot['spend'] * 100:.0f}% of all spend. When it tires, "
                                f"results drop with nothing ready to replace it.",
                        "numbers": {}, "at_stake": None, "kind": "risk"})
    if rep.get("overclaim_months"):
        out.append({"id": "overclaim", "area": "Tracking", "title": "Meta claimed more sales than the store made",
                    "text": f"In {len(rep['overclaim_months'])} months Meta's claimed sales were above the store's total "
                            f"sales. Check the pixel and Conversions API for double counting before trusting ROAS.",
                    "numbers": {}, "at_stake": None, "kind": "data"})
    out += (rep.get("google") or {}).get("findings") or []
    tier = {"data": 0, "loss": 1, "waste": 1, "estimate": 2}
    for x in out:
        x["text"] = _nodash(x["text"].replace("{wasted_spend}", money((x.get("numbers") or {}).get("wasted_spend") or 0)))
        x["title"] = _nodash(x["title"])
        x["rank"] = tier.get(x.get("kind"), 3) if x.get("kind") != "data" or x.get("id") == "no_costs" else 1
        x["at_stake"] = _r(x.get("at_stake"))
    out.sort(key=lambda x: (x["rank"], -(x["at_stake"] if x["at_stake"] is not None else -1)))
    return out


def day_one(rep: dict) -> list[dict]:
    """The five things a new buyer must know on day one, from the numbers above."""
    cur = rep["brand"]["currency"]
    money = lambda v, **k: currency.fmt_money(v, cur, **k)
    tot, costs = rep["totals"], rep["costs"]
    pts = []
    pts.append({"title": "What has been spent",
                "text": f"{money(tot['spend'], compact=False)} on Meta over {tot['months']} months "
                        f"({_month_label(tot['first_month'])} to {_month_label(tot['last_month'])}). Meta says it brought "
                        f"{money(tot['revenue'], compact=False)} in sales: ROAS {_x(tot['roas'])}, "
                        f"{tot['purchases']:,.0f} purchases at {money(tot['cpa'] or 0, compact=False)} each."})
    if costs["known"]:
        word = "made" if (tot["profit"] or 0) >= 0 else "lost"
        pts.append({"title": "Did it make money",
                    "text": f"After product cost, shipping, fees and returns, the ads {word} "
                            f"{money(abs(tot['profit'] or 0), compact=False)}. Break-even ROAS is "
                            f"{_x(costs['breakeven_roas'])}; anything under it loses money.",
                    "tone": "pos" if word == "made" else "neg"})
    else:
        pts.append({"title": "Did it make money",
                    "text": "Not known: there are no product costs yet, so every number here is Meta's ROAS. "
                            "Add costs before judging any ad.", "tone": "neg"})
    cands = []
    for kind, rows, key in (("funnel stage", rep["stages"]["rows"], "stage"), ("format", rep["formats"], "format"),
                            ("audience", rep["audiences"], "audience")):
        for r in rows:
            if r.get(key) in ("Unknown", "Not known", "Not split") or (r.get("share") or 0) < 0.10:
                continue
            score = (_div(r["profit"], r["spend"]) or 0) if costs["known"] and r.get("profit") is not None else (r.get("roas") or 0)
            cands.append((score, kind, r, key))
    if cands:
        score, kind, r, key = max(cands, key=lambda x: x[0])
        label = r.get("label") or r[key]
        tail = (f" and made {money(r['profit'], compact=False)} after costs on {money(r['spend'], compact=False)}"
                if costs["known"] and r.get("profit") is not None and r["profit"] > 0 else "")
        pts.append({"title": "What works best",
                    "text": f"By {kind}, {label} did best: {r['share'] * 100:.0f}% of spend at {_x(r['roas'])}{tail}."})
    pm = (rep.get("products") or {}).get("meta") or []
    if pm:
        p = pm[0]
        ad = (p.get("top_ads") or [{}])[0]
        pts.append({"title": "What sells",
                    "text": f"{p['product']} sold most through Meta ads: {money(p['revenue'], compact=False)} from "
                            f"{p.get('orders') or 0:,.0f} orders" + (f", led by the ad \"{ad.get('name')}\"" if ad.get("name") else "") + "."})
    elif (rep.get("products") or {}).get("store"):
        p = rep["products"]["store"][0]
        pts.append({"title": "What sells", "text": f"{p['product']} is the store's best seller: "
                                                  f"{money(p['revenue'], compact=False)}, {p['share'] * 100:.0f}% of sales. "
                                                  f"No orders are tracked to ads, so which ads sell it is not known."})
    lead = next((x for x in rep["findings"] if x.get("kind") != "data"), None) or (rep["findings"][0] if rep["findings"] else None)
    if lead:
        pts.append({"title": "Biggest thing to fix", "text": f"{lead['title']}. {lead['text']}"})
    return [{**p, "text": _nodash(p["text"])} for p in pts[:5]]


# ------------------------------------------------------------------ the optional AI paragraph (checked)

def ai_summary(root: Path, rep: dict, *, writer=None, checker=None) -> dict | None:
    """A short "In short" paragraph written by AI from the day-one points and totals. Every number in it must be in
    those facts (core/engine/ai_writer.check); lines still flagged after one repair are dropped."""
    from core.engine import ai_writer
    if not rep.get("has_meta"):
        return None
    if writer is None and not ai_writer.ai_on():
        return None
    facts = {f"point {i + 1}": f"{p['title']}: {p['text']}" for i, p in enumerate(rep.get("day_one") or [])}
    facts["findings"] = [f"{x['title']}: {x['text']}" for x in (rep.get("findings") or [])[:5]]
    res = ai_writer.write_checked(
        root, job="Account history report: the 'In short' paragraph on the front page",
        brief=("Write 2 to 4 short sentences for a new media buyer taking on this ad account. Say what the account has "
               "done, whether it made money, and the one thing to fix first. Use only the facts given. Copy any number "
               "exactly as it is written in FACTS, or leave it out. Plain words, grade 8 reading level, no em dashes, "
               "no hype, no advice beyond the facts."),
        facts=facts, voice={"tone": "plain, direct, calm; a report, not an ad"},
        schema='{"summary": "2 to 4 sentences"}', offer_ok=True, writer=writer, checker=checker)
    if not res.get("ok") or not isinstance(res.get("data"), dict):
        return {"text": None, "error": res.get("error")}
    notes = ai_writer.drop_open(res["data"], res.get("open_issues") or [])
    text = _nodash(str(res["data"].get("summary") or "").strip())
    return {"text": text or None, "model": res.get("model"), "notes": notes, "checked_by": res.get("checked_by")}


# ------------------------------------------------------------------ thumbnails (saved ad media only)

_IMG = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}


def _thumb(root: Path, ad_id: str, creative: dict | None) -> str | None:
    try:
        from core.console.explain import _thumb_file
        hit = _thumb_file(root, str(ad_id), creative or {})
    except Exception:
        hit = None
    if not hit:
        return None
    p = Path(hit[1])
    mime = _IMG.get(p.suffix.lower())
    if not mime or not p.is_file() or p.stat().st_size > 1_500_000:
        return None
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode("ascii")


def add_thumbs(root: Path, rep: dict, creatives: pd.DataFrame | None) -> int:
    crs = {str(r.get("ad_id")): r for r in (creatives if isinstance(creatives, pd.DataFrame) else pd.DataFrame()).to_dict("records")}
    n = 0
    for key in ("top_ads", "bottom_ads", "roas_traps"):
        for a in rep.get(key) or []:
            t = _thumb(root, a["ad_id"], crs.get(str(a["ad_id"])))
            if t:
                a["thumb"] = t
                n += 1
    return n


# ------------------------------------------------------------------ HTML (print-ready, A4)

def _e(x) -> str:
    return _html.escape(_nodash(_s(x)), quote=True)


class _Fmt:
    def __init__(self, cur: str):
        self.cur = cur

    def m(self, v, compact: bool = False, sign: bool = False) -> str:
        return "n/a" if _f(v) is None else currency.fmt_money(v, self.cur, compact=compact, sign=sign)

    def x(self, v) -> str:
        return "n/a" if _f(v) is None else f"{v:.2f}x"

    def p(self, v, nd: int = 0) -> str:
        return "n/a" if _f(v) is None else f"{v * 100:.{nd}f}%"

    def n(self, v, nd: int = 0) -> str:
        return "n/a" if _f(v) is None else f"{v:,.{nd}f}"

    def pl(self, v) -> str:
        """Profit or loss, signed and coloured (green and red only ever mean money made or lost)."""
        if _f(v) is None:
            return '<span class="na">n/a</span>'
        cls = "pos" if v >= 0 else "neg"
        return f'<span class="{cls}">{_e(currency.fmt_money(v, self.cur, compact=False, sign=True))}</span>'


def _svg_columns(vals: list[float], labels: list[str], fmt, *, w=520, h=150, pl=False, mark=None, cls="col") -> str:
    if not vals:
        return ""
    n = len(vals)
    lo, hi = min(0.0, min(vals)), max(0.0, max(vals))
    if mark is not None:
        hi = max(hi, mark)
    span = (hi - lo) or 1.0
    L, R, T, B = 44, 6, 8, 20
    bw = max(2.0, (w - L - R) / n * 0.62)
    Y = lambda v: T + (hi - v) / span * (h - T - B)
    out = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img">']
    for t in (lo, (lo + hi) / 2, hi) if lo < 0 else (0, hi / 2, hi):
        out.append(f'<line x1="{L}" x2="{w - R}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" class="grid"/>'
                   f'<text x="{L - 5}" y="{Y(t) + 3:.1f}" class="ax" text-anchor="end">{_e(fmt(t))}</text>')
    step = (w - L - R) / n
    every = max(1, int(np.ceil(n / 12)))
    for i, v in enumerate(vals):
        x = L + i * step + (step - bw) / 2
        y0, y1 = Y(max(v, 0)), Y(min(v, 0))
        c = ("pos" if v >= 0 else "neg") if pl else cls
        out.append(f'<rect x="{x:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{max(0.5, y1 - y0):.1f}" rx="2" class="{c}"/>')
        if i % every == 0:
            out.append(f'<text x="{x + bw / 2:.1f}" y="{h - 6}" class="ax" text-anchor="middle">{_e(labels[i])}</text>')
    if mark is not None:
        out.append(f'<line x1="{L}" x2="{w - R}" y1="{Y(mark):.1f}" y2="{Y(mark):.1f}" class="mark"/>')
    out.append("</svg>")
    return "".join(out)


def _svg_line(vals: list[float | None], labels: list[str], fmt, *, w=520, h=150, mark=None, mark_label="") -> str:
    pts = [(i, v) for i, v in enumerate(vals) if v is not None]
    if len(pts) < 2:
        return ""
    vs = [v for _, v in pts] + ([mark] if mark else [])
    lo, hi = 0.0, max(vs) * 1.1
    L, R, T, B = 44, 6, 8, 20
    n = len(vals)
    X = lambda i: L + i * (w - L - R) / max(n - 1, 1)
    Y = lambda v: T + (hi - v) / (hi - lo or 1) * (h - T - B)
    out = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img">']
    for t in (0, hi / 2, hi):
        out.append(f'<line x1="{L}" x2="{w - R}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" class="grid"/>'
                   f'<text x="{L - 5}" y="{Y(t) + 3:.1f}" class="ax" text-anchor="end">{_e(fmt(t))}</text>')
    if mark:
        out.append(f'<line x1="{L}" x2="{w - R}" y1="{Y(mark):.1f}" y2="{Y(mark):.1f}" class="mark"/>'
                   f'<text x="{w - R}" y="{Y(mark) - 4:.1f}" class="ax" text-anchor="end">{_e(mark_label)}</text>')
    d = " ".join(f"{'M' if k == 0 else 'L'}{X(i):.1f},{Y(v):.1f}" for k, (i, v) in enumerate(pts))
    out.append(f'<path d="{d}" class="line"/>')
    i, v = pts[-1]
    out.append(f'<circle cx="{X(i):.1f}" cy="{Y(v):.1f}" r="3" class="dot"/>')
    every = max(1, int(np.ceil(n / 12)))
    for i in range(0, n, every):
        out.append(f'<text x="{X(i):.1f}" y="{h - 6}" class="ax" text-anchor="middle">{_e(labels[i])}</text>')
    out.append("</svg>")
    return "".join(out)


def _svg_stack(parts: list[tuple[str, float, str]], *, w=520, h=26) -> str:
    tot = sum(max(v, 0) for _, v, _c in parts) or 1.0
    x, out = 0.0, [f'<svg viewBox="0 0 {w} {h}" class="chart stack" role="img">']
    for k, v, cls in parts:
        wd = max(v, 0) / tot * w
        if wd <= 0:
            continue
        out.append(f'<rect x="{x:.1f}" y="0" width="{max(wd - 2, 0.5):.1f}" height="{h}" rx="3" class="{cls}"/>')
        if wd > 70:
            out.append(f'<text x="{x + 8:.1f}" y="{h / 2 + 4:.1f}" class="in">{_e(k)} {v / tot * 100:.0f}%</text>')
        x += wd
    out.append("</svg>")
    return "".join(out)


def _bars(rows: list[dict], key: str, F: _Fmt, label=None) -> str:
    mx = max([r["spend"] for r in rows] or [1]) or 1
    out = ['<div class="bars">']
    for r in rows:
        out.append(f'<div class="bar"><span class="bl">{_e(label(r) if label else r[key])}</span>'
                   f'<span class="bt"><i style="width:{max(1.5, r["spend"] / mx * 100):.1f}%"></i></span>'
                   f'<span class="bv">{_e(F.m(r["spend"], compact=True))}</span></div>')
    out.append("</div>")
    return "".join(out)


def _group_table(rows: list[dict], key: str, head: str, F: _Fmt, costs: bool, extra=None) -> str:
    cols = ["Spend", "Share", "Sales (Meta)", "ROAS", "Purchases", "CPA"] + (["Profit after ads"] if costs else [])
    if extra:
        cols.insert(0, extra[0])
    h = "".join(f'<th class="n">{c}</th>' for c in cols)
    body = []
    for r in rows:
        cells = [F.m(r["spend"]), F.p(r.get("share")), F.m(r.get("revenue")), F.x(r.get("roas")), F.n(r.get("purchases")),
                 F.m(r.get("cpa"))]
        cells = [_e(c) for c in cells]
        if extra:
            cells.insert(0, _e(extra[1](r)))
        if costs:
            cells.append(F.pl(r.get("profit")))
        body.append(f'<tr><td>{_e(r.get("label") or r[key])}</td>' + "".join(f'<td class="n">{c}</td>' for c in cells) + "</tr>")
    return f'<table class="t"><thead><tr><th>{head}</th>{h}</tr></thead><tbody>{"".join(body)}</tbody></table>'


def _ad_cards(ads: list[dict], F: _Fmt, costs: bool) -> str:
    out = ['<div class="ads">']
    for i, a in enumerate(ads, 1):
        img = (f'<img src="{a["thumb"]}" alt="">' if a.get("thumb") else
               f'<div class="noimg">{_e(a.get("format") or "")}</div>')
        tail = F.pl(a.get("profit")) if costs else _e(F.x(a.get("roas")))
        out.append(f'<div class="ad"><div class="th">{img}</div><div class="ab"><div class="an"><b>{i}.</b> {_e(a["name"])}</div>'
                   f'<div class="am">{_e(a.get("campaign") or "")}</div>'
                   f'<div class="am">{_e(a.get("format"))} · {_e(a.get("stage"))} · {_e(a.get("angle"))}'
                   f'{" · " + _e(a["product"]) if a.get("product") else ""}</div>'
                   f'<div class="ak"><span>{_e(F.m(a["spend"]))} spent</span><span>{_e(F.x(a.get("roas")))}</span>'
                   f'<span>{_e(F.n(a.get("purchases")))} buys</span><span>{tail}</span></div>'
                   f'<div class="am">{_e(_month_label(a.get("first")))} to {_e(_month_label(a.get("last")))}</div></div></div>')
    out.append("</div>")
    return "".join(out)


CSS = """
@page { size: A4; margin: 14mm 13mm 16mm;
  @bottom-right { content: "Page " counter(page) " of " counter(pages); font-size: 8pt; color: #6e7482; } }
:root { --ink:#111318; --ink2:#373b44; --muted:#5c616e; --faint:#8b919f; --line:#e4e6eb; --line2:#d3d6dd; --wash:#f6f7f9;
  --violet:#5b67e0; --violet-soft:#e4e6f8; --pos:#25855a; --neg:#c53d44; --s1:#111318; --s2:#4a4e58; --s3:#747986; --s4:#9fa4b0; --s5:#c2c6d0; }
* { box-sizing: border-box; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { margin: 0; color: var(--ink); background: #fff; font: 400 9.5pt/1.5 "Inter", "Segoe UI", -apple-system, BlinkMacSystemFont, system-ui, sans-serif;
  font-feature-settings: "tnum", "cv11"; }
.wrap { max-width: 184mm; margin: 0 auto; }
.toolbar { position: sticky; top: 0; z-index: 2; display: flex; gap: 8px; justify-content: flex-end; padding: 10px 0; background: #fff; border-bottom: 1px solid var(--line); margin-bottom: 18px; }
.toolbar button { font: 500 12px system-ui, sans-serif; padding: 7px 12px; border-radius: 6px; border: 1px solid var(--ink); background: var(--ink); color: #fff; cursor: pointer; }
@media print { .toolbar { display: none; } }
@media screen { body { background: #eef0f3; } .wrap { background: #fff; padding: 0 14mm 14mm; box-shadow: 0 1px 3px rgba(0,0,0,.08); margin: 16px auto; } }
section { break-before: page; }
section.first { break-before: auto; }
h1 { font-size: 26pt; font-weight: 600; line-height: 1.1; letter-spacing: -0.02em; margin: 0 0 4px; }
h2 { font-size: 15pt; font-weight: 600; line-height: 1.2; letter-spacing: -0.01em; margin: 0 0 4px; }
h3 { font-size: 10.5pt; font-weight: 600; line-height: 1.3; margin: 16px 0 6px; }
.sub { color: var(--muted); margin: 0 0 14px; }
.eyebrow { display: inline-block; font-size: 8.5pt; font-weight: 600; color: var(--violet); margin-bottom: 10px; }
.rule { height: 3px; width: 44px; background: var(--violet); border-radius: 2px; margin: 14px 0 18px; }
.cover-meta { display: flex; flex-wrap: wrap; gap: 6px 18px; color: var(--muted); font-size: 9pt; }
.demo { display: inline-block; margin-top: 10px; padding: 3px 8px; border: 1px solid var(--line2); border-radius: 6px; font-size: 8.5pt; color: var(--ink2); }
.kpis { display: grid; grid-template-columns: repeat(5, 1fr); border: 1px solid var(--line); border-radius: 8px; margin: 18px 0; }
.kpi { padding: 10px 12px; border-left: 1px solid var(--line); }
.kpi:first-child { border-left: 0; }
.kpi .l { font-size: 8pt; font-weight: 500; line-height: 1.2; color: var(--muted); }
.kpi .v { font-size: 15pt; font-weight: 500; line-height: 1.2; letter-spacing: -0.01em; margin-top: 4px; }
.kpi .s { font-size: 8pt; color: var(--faint); }
.pos { color: var(--pos); } .neg { color: var(--neg); } .na { color: var(--faint); }
ol.five { list-style: none; counter-reset: five; padding: 0; margin: 4px 0 0; }
ol.five li { counter-increment: five; display: grid; grid-template-columns: 26px 1fr; gap: 10px; padding: 10px 0; border-top: 1px solid var(--line); break-inside: avoid; }
ol.five li:before { content: counter(five); font-size: 10pt; font-weight: 600; line-height: 1.4; color: var(--violet); }
ol.five b { display: block; font-weight: 600; }
.short { background: var(--wash); border-radius: 8px; padding: 10px 12px; margin: 14px 0 0; }
.short .by { font-size: 8pt; color: var(--faint); margin-top: 4px; }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.box { border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px; break-inside: avoid; }
.box h3 { margin-top: 0; }
.chart { width: 100%; height: auto; display: block; }
.chart .grid { stroke: var(--line); stroke-width: 1; }
.chart .ax { font: 500 7pt system-ui, sans-serif; fill: var(--faint); }
.chart .col { fill: var(--s2); } .chart .pos { fill: var(--pos); } .chart .neg { fill: var(--neg); }
.chart .line { fill: none; stroke: var(--violet); stroke-width: 2; stroke-linejoin: round; }
.chart .dot { fill: var(--violet); }
.chart .mark { stroke: var(--ink); stroke-width: 1; stroke-dasharray: 4 3; }
.stack .s-a { fill: var(--s1); } .stack .s-b { fill: var(--s3); } .stack .s-c { fill: var(--s4); } .stack .s-d { fill: var(--s5); } .stack .s-e { fill: var(--violet-soft); }
.stack .in { font: 600 7.5pt system-ui, sans-serif; fill: #fff; }
.legend { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 8pt; color: var(--muted); margin-top: 6px; }
.legend i { display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 5px; vertical-align: -1px; }
table.t { width: 100%; border-collapse: collapse; font-size: 8.5pt; margin: 6px 0 4px; }
table.t th { text-align: left; font-weight: 500; color: var(--muted); border-bottom: 1px solid var(--line2); padding: 5px 6px; white-space: nowrap; }
table.t td { border-bottom: 1px solid var(--line); padding: 5px 6px; vertical-align: top; }
table.t tr { break-inside: avoid; }
table.t .n { text-align: right; white-space: nowrap; }
table.t tbody tr:last-child td { border-bottom: 0; }
.note { font-size: 8pt; color: var(--muted); margin: 6px 0 0; }
.bars { display: grid; gap: 5px; }
.bar { display: grid; grid-template-columns: 34% 1fr 70px; align-items: center; gap: 8px; font-size: 8.5pt; }
.bar .bt { height: 9px; background: var(--wash); border-radius: 3px; overflow: hidden; }
.bar .bt i { display: block; height: 100%; background: var(--s2); border-radius: 3px; }
.bar .bv { text-align: right; color: var(--ink2); }
.ads { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.ad { display: grid; grid-template-columns: 58px 1fr; gap: 10px; border: 1px solid var(--line); border-radius: 8px; padding: 8px; break-inside: avoid; }
.ad .th img, .ad .noimg { width: 58px; height: 58px; border-radius: 6px; object-fit: cover; background: var(--wash); display: grid; place-items: center; font-size: 7pt; color: var(--faint); text-align: center; }
.ad .an { font-weight: 600; font-size: 8.8pt; line-height: 1.3; }
.ad .am { font-size: 7.8pt; color: var(--muted); }
.ad .ak { display: flex; flex-wrap: wrap; gap: 2px 10px; font-size: 8pt; margin-top: 2px; }
.finding { display: grid; grid-template-columns: 26px 1fr auto; gap: 10px; padding: 10px 0; border-top: 1px solid var(--line); break-inside: avoid; }
.finding .k { font-size: 10pt; font-weight: 600; line-height: 1.4; color: var(--violet); }
.finding .tag { font-size: 7.5pt; color: var(--muted); border: 1px solid var(--line2); border-radius: 5px; padding: 1px 6px; margin-left: 6px; font-weight: 500; }
.finding .st { text-align: right; font-size: 8.5pt; white-space: nowrap; }
.finding .st small { display: block; color: var(--faint); font-size: 7.5pt; }
.quote { color: var(--ink2); font-style: italic; }
.method li { margin: 3px 0; }
"""


def render_html(rep: dict, *, ai: dict | None = None) -> str:
    """The report as one self-contained, print-ready HTML page (A4)."""
    b = rep["brand"]
    F = _Fmt(b["currency"])
    built = rep.get("built_at", "")[:10]
    title = f"{b['name']}: account history"
    head = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{_e(title)}</title><style>{CSS}</style></head><body><div class="wrap">'
            '<div class="toolbar"><button type="button" onclick="window.print()">Save as PDF</button></div>')
    foot = "</div></body></html>"
    if not rep.get("has_meta"):
        body = (f'<section class="first"><span class="eyebrow">Account history</span><h1>{_e(b["name"])}</h1>'
                f'<div class="rule"></div><p>{_e(rep.get("why_empty") or "No ad history yet.")}</p></section>')
        g = rep.get("google") or {}
        if g.get("connected"):
            body += _google_html(g, F)
        return head + body + foot
    tot, costs = rep["totals"], rep["costs"]
    K = lambda l, v, s="": f'<div class="kpi"><div class="l">{l}</div><div class="v">{v}</div><div class="s">{s}</div></div>'
    kpis = (K("Spent on Meta", _e(F.m(tot["spend"], compact=True)), f'{tot["months"]} months')
            + K("Sales Meta claims", _e(F.m(tot["revenue"], compact=True)), f'ROAS {_e(F.x(tot["roas"]))}')
            + K("Purchases", _e(F.n(tot["purchases"])), f'CPA {_e(F.m(tot["cpa"]))}')
            + (K("Profit after ads", F.pl(tot["profit"]), f'break-even {_e(F.x(costs["breakeven_roas"]))}') if costs["known"]
               else K("Profit after ads", '<span class="na">not known</span>', "no product costs"))
            + K("Ads tried", _e(F.n(tot["ads"])), f'{_e(F.n(tot["campaigns"]))} campaigns'))
    five = "".join(f'<li><div><b>{_e(p["title"])}</b>{_e(p["text"])}</div></li>' for p in rep.get("day_one") or [])
    short = ""
    if ai and ai.get("text"):
        short = (f'<div class="short"><b>In short.</b> {_e(ai["text"])}<div class="by">Written by AI from the numbers in this '
                 f'report, then checked: it holds no number the report does not.</div></div>')
    cover = (f'<section class="first"><span class="eyebrow">Account history</span><h1>{_e(b["name"])}</h1>'
             f'<p class="sub">Everything the ad accounts have done so far: what was tried, what worked and what did not.</p>'
             f'<div class="cover-meta"><span>Meta: {_e(_month_label(tot["first_month"]))} to {_e(_month_label(tot["last_month"]))}</span>'
             f'<span>Data to {_e(rep.get("data_to") or tot["last_month"])}</span><span>Built {_e(built)}</span>'
             f'<span>Profit from {_e(costs["basis"])}</span></div>'
             + ('<div class="demo">Demo brand: every number in this report is made up.</div>' if b.get("demo") else "")
             + f'<div class="kpis">{kpis}</div><h2>Five things to know on day one</h2><ol class="five">{five}</ol>{short}</section>')

    # ---- money over time
    ms = rep["months"]
    lab = [_short_month(x["month"]) for x in ms]
    spend_c = _svg_columns([x["spend"] for x in ms], lab, lambda v: F.m(v, compact=True))
    roas_c = _svg_line([x["roas"] for x in ms], lab, lambda v: f"{v:.1f}x", mark=costs["breakeven_roas"],
                       mark_label=f"break-even {F.x(costs['breakeven_roas'])}" if costs["breakeven_roas"] else "")
    prof_c = _svg_columns([x["profit"] or 0 for x in ms], lab, lambda v: F.m(v, compact=True), pl=True) if costs["known"] else ""
    cpa_c = _svg_line([x["cpa"] for x in ms], lab, lambda v: F.m(v, compact=True))
    mrows = "".join(
        f'<tr><td>{_e(_month_label(x["month"]))}</td><td class="n">{_e(F.m(x["spend"]))}</td><td class="n">{_e(F.m(x["revenue"]))}</td>'
        f'<td class="n">{_e(F.x(x["roas"]))}</td><td class="n">{_e(F.n(x["purchases"]))}</td><td class="n">{_e(F.m(x["cpa"]))}</td>'
        + (f'<td class="n">{F.pl(x["profit"])}</td>' if costs["known"] else "")
        + f'<td class="n">{_e(F.m(x["store_revenue"]))}</td><td class="n">{x["new_ads"]}</td></tr>' for x in ms)
    tot_row = (f'<tr><td><b>Total</b></td><td class="n"><b>{_e(F.m(tot["spend"]))}</b></td><td class="n"><b>{_e(F.m(tot["revenue"]))}</b></td>'
               f'<td class="n"><b>{_e(F.x(tot["roas"]))}</b></td><td class="n"><b>{_e(F.n(tot["purchases"]))}</b></td>'
               f'<td class="n"><b>{_e(F.m(tot["cpa"]))}</b></td>' + (f'<td class="n"><b>{F.pl(tot["profit"])}</b></td>' if costs["known"] else "")
               + f'<td class="n"><b>{_e(F.m(tot["store_revenue"]))}</b></td><td class="n"><b>{_e(F.n(tot["ads"]))}</b></td></tr>')
    money_sec = (f'<section><h2>Spend and results over time</h2><p class="sub">Every month of Meta history the app holds. Sales and '
                 f'purchases are what Meta claims; store sales are every order, all channels.</p>'
                 f'<div class="grid2"><div class="box"><h3>Spend by month</h3>{spend_c}</div>'
                 f'<div class="box"><h3>ROAS by month</h3>{roas_c or "<p class=note>Too few months to draw.</p>"}</div>'
                 + (f'<div class="box"><h3>Profit after ads by month</h3>{prof_c}</div>' if costs["known"] else "")
                 + f'<div class="box"><h3>Cost per purchase by month</h3>{cpa_c or "<p class=note>Too few months to draw.</p>"}</div></div>'
                 f'<h3>Month by month</h3><table class="t"><thead><tr><th>Month</th><th class="n">Spend</th><th class="n">Sales (Meta)</th>'
                 f'<th class="n">ROAS</th><th class="n">Purchases</th><th class="n">CPA</th>'
                 + ('<th class="n">Profit after ads</th>' if costs["known"] else "")
                 + f'<th class="n">Store sales</th><th class="n">New ads</th></tr></thead><tbody>{mrows}{tot_row}</tbody></table>'
                 + (f'<p class="note">MER (store sales per unit of Meta spend): {_e(F.x(tot["mer"]))}. Meta claims '
                    f'{_e(F.p(tot["meta_share_of_store"]))} of store sales in these months.</p>' if tot.get("mer") else "")
                 + "</section>")

    # ---- funnel
    st = rep["stages"]
    srows = [r for r in st["rows"]]
    basis = ", ".join(f"{k} {v * 100:.0f}%" for k, v in st["basis"].items())
    stage_sec = ""
    if srows:
        bm = st["by_month"]
        shade = dict(zip(STAGES, ("s-a", "s-b", "s-c", "s-d")))
        stack = _svg_stack([(r["stage"], r["spend"], shade[r["stage"]]) for r in srows if r["stage"] in STAGES])
        legend = "".join(f'<span><i style="background:var(--{c})"></i>{s}</span>'
                         for s, c in zip(STAGES, ("s1", "s3", "s4", "s5")) if any(r["stage"] == s for r in srows))
        pb = next((r.get("past_buyers_spend") for r in srows if r["stage"] == "Bottom"), None)
        share_rows = "".join(
            f'<tr><td>{_e(_month_label(x["month"]))}</td>' + "".join(
                f'<td class="n">{_e(F.p(_div(x[s], sum(x[k] or 0 for k in STAGES))))}</td>' for s in STAGES[:3]) + "</tr>"
            for x in bm[-12:])
        stage_sec = (f'<section><h2>Funnel stages</h2><p class="sub">Each ad set is placed at the top (new people), middle '
                     f'(warm: engaged but not shopping) or bottom (site visitors, cart and past buyers) of the funnel.</p>'
                     f'<div class="box">{stack}<div class="legend">{legend}</div></div>'
                     + _group_table(srows, "stage", "Stage", F, costs["known"], extra=("Ad sets", lambda r: F.n(r.get("adsets"))))
                     + (f'<p class="note">Past buyers: {_e(F.m(pb))} of the bottom-stage spend.</p>' if pb else "")
                     + f'<p class="note">How each stage was told, by share of spend: {_e(basis)}. Targeting means the ad set\'s '
                       f'own audiences (custom audiences of visitors, cart or buyers are warm; broad, interest and lookalike '
                       f'are cold). Name means words like "retargeting" or "prospecting" in the ad set or campaign name.</p>'
                     + (f'<h3>Share of spend by stage, last {min(12, len(bm))} months</h3><table class="t"><thead><tr><th>Month</th>'
                        f'<th class="n">Top</th><th class="n">Middle</th><th class="n">Bottom</th></tr></thead><tbody>{share_rows}</tbody></table>'
                        if bm else "")
                     + "</section>")

    # ---- products
    pr = rep["products"]
    prod_sec = ""
    if pr.get("meta") or pr.get("store"):
        mrows_p = "".join(
            f'<tr><td>{_e(p["product"])}<div class="note">{_e(", ".join(a["name"] for a in p.get("top_ads") or []))}</div></td>'
            f'<td class="n">{_e(F.m(p["revenue"]))}</td><td class="n">{_e(F.n(p.get("orders")))}</td>'
            f'<td class="n">{_e(F.m(p.get("spend")))}</td><td class="n">{_e(F.x(p.get("roas")))}</td>'
            + (f'<td class="n">{F.pl(p.get("profit"))}</td>' if costs["known"] else "") + "</tr>" for p in pr.get("meta") or [])
        srows_p = "".join(
            f'<tr><td>{_e(p["product"])}</td><td class="n">{_e(F.m(p["revenue"]))}</td><td class="n">{_e(F.p(p["share"]))}</td>'
            f'<td class="n">{_e(F.n(p["units"]))}</td>' + (f'<td class="n">{_e(F.p(p.get("margin")))}</td>' if costs["known"] else "")
            + "</tr>" for p in pr.get("store") or [])
        prod_sec = ('<section><h2>Products</h2><p class="sub">What sold through Meta ads, the ads that sold it, and the store\'s '
                    'best sellers across every channel.</p>')
        if mrows_p:
            prod_sec += ('<h3>Sold through Meta ads</h3><table class="t"><thead><tr><th>Product and its top ads</th><th class="n">Sales</th>'
                         '<th class="n">Orders</th><th class="n">Ad spend</th><th class="n">ROAS</th>'
                         + ('<th class="n">Profit after ads</th>' if costs["known"] else "") + f'</tr></thead><tbody>{mrows_p}</tbody></table>'
                         f'<p class="note">Read from {_e(pr.get("basis"))}. Ad spend per product splits each ad\'s spend by the '
                         f'products its tracked orders bought; it covers {_e(F.p(pr.get("spend_covered")))} of Meta spend.</p>')
        if srows_p:
            prod_sec += ('<h3>Store best sellers, all channels</h3><table class="t"><thead><tr><th>Product</th><th class="n">Sales</th>'
                         '<th class="n">Share</th><th class="n">Units</th>' + ('<th class="n">Margin after costs</th>' if costs["known"] else "")
                         + f'</tr></thead><tbody>{srows_p}</tbody></table>')
        prod_sec += "</section>"

    # ---- formats and audiences
    fb = ", ".join(f"{k} {v * 100:.0f}%" for k, v in (rep.get("format_basis") or {}).items())
    fa_sec = ('<section><h2>Formats and audiences</h2><p class="sub">Which kinds of ad and which kinds of audience got the money, '
              'and how each did.</p>')
    if rep["formats"]:
        fa_sec += (f'<h3>Formats</h3><div class="grid2"><div>{_bars(rep["formats"], "format", F)}</div><div class="note">Format '
                   f'comes from each ad\'s creative: {_e(fb)}. Catalog (DPA) ads show products from the store\'s catalog.</div></div>'
                   + _group_table(rep["formats"], "format", "Format", F, costs["known"], extra=("Ads", lambda r: F.n(r.get("ads")))))
    if rep["audiences"]:
        fa_sec += (f'<h3>Audiences</h3>{_bars(rep["audiences"], "audience", F)}'
                   + _group_table(rep["audiences"], "audience", "Audience", F, costs["known"],
                                  extra=("Tried", lambda r: f'{_short_month(r["first"])} to {_short_month(r["last"])}'))
                   + '<p class="note">Advantage+ shopping lets Meta pick the audience. Advantage+ audience treats the ad set\'s '
                     'own targeting as a suggestion. Custom means site visitors, cart, engagers or a customer list.</p>')
    fa_sec += "</section>"

    # ---- messaging
    ang = rep["angles"]
    msg_sec = ""
    if ang:
        arows = "".join(
            f'<tr><td>{_e(a["angle"])}<div class="note quote">{_e(a.get("example") or "")}</div></td><td class="n">{a["ads"]}</td>'
            f'<td class="n">{_e(F.m(a["spend"]))}</td><td class="n">{_e(F.p(a["share"]))}</td><td class="n">{_e(F.x(a["roas"]))}</td>'
            f'<td class="n">{_e(F.m(a["cpa"]))}</td>' + (f'<td class="n">{F.pl(a.get("profit"))}</td>' if costs["known"] else "")
            + "</tr>" for a in ang)
        msg_sec = ('<section><h2>Messaging and angles</h2><p class="sub">Each ad\'s main angle, read from its own primary text '
                   'and headline. The line under each angle is the first line of its biggest ad.</p>'
                   '<table class="t"><thead><tr><th>Angle</th><th class="n">Ads</th><th class="n">Spend</th><th class="n">Share</th>'
                   '<th class="n">ROAS</th><th class="n">CPA</th>' + ('<th class="n">Profit after ads</th>' if costs["known"] else "")
                   + f'</tr></thead><tbody>{arows}</tbody></table><p class="note">An ad with words from more than one angle '
                     f'counts under the first in this order: offer, gift, social proof, urgency, new launch, problem and fix, '
                     f'quality, story, fun.</p></section>')

    # ---- top and bottom ads
    rk = "profit after ads" if rep["rank_by"] == "profit" else "ROAS"
    ads_sec = (f'<section><h2>Top 10 and bottom 10 ads</h2><p class="sub">Ranked by {rk}, among ads that spent at least '
               f'{_e(F.m(rep.get("ad_floor")))} (twice the account\'s cost per purchase, or a quarter of a percent of all spend).</p>'
               f'<h3>Top 10</h3>{_ad_cards(rep["top_ads"], F, costs["known"]) if rep["top_ads"] else "<p class=note>No ad spent enough to rank.</p>"}'
               f'<h3>Bottom 10</h3>{_ad_cards(rep["bottom_ads"], F, costs["known"]) if rep["bottom_ads"] else "<p class=note>None.</p>"}'
               + ('' if any(a.get("thumb") for a in rep["top_ads"] + rep["bottom_ads"]) else
                  '<p class="note">No ad images are saved on this computer yet, so names stand in for pictures.</p>')
               + "</section>")

    # ---- profit view
    profit_sec = ""
    if costs["known"]:
        tr = rep.get("roas_traps") or []
        lo = rep.get("losing_ads") or {}
        profit_sec = (f'<section><h2>Profit view</h2><p class="sub">ROAS counts sales. Profit takes off product cost, shipping, '
                      f'packing, payment fees and returns ({_e(costs["basis"])}). Break-even ROAS for the store is '
                      f'{_e(F.x(costs["breakeven_roas"]))}.</p>'
                      f'<div class="grid2"><div class="box"><h3>Ads that lost money</h3><p>{_e(F.n(lo.get("ads")))} ads spent '
                      f'{_e(F.m(lo.get("spend")))} and lost {F.pl(lo.get("loss"))} after costs.</p></div>'
                      f'<div class="box"><h3>Good ROAS, still a loss</h3><p>{len(tr)} ads beat the account\'s ROAS of '
                      f'{_e(F.x(tot["roas"]))} and still lost money.</p></div></div>')
        bands = rep.get("roas_bands") or []
        if bands:
            profit_sec += ('<h3>Ads by ROAS band</h3><table class="t"><thead><tr><th>ROAS band</th><th class="n">Ads</th>'
                           '<th class="n">Spend</th><th class="n">Sales (Meta)</th><th class="n">ROAS</th>'
                           '<th class="n">Lost money</th><th class="n">Profit after ads</th></tr></thead><tbody>'
                           + "".join(f'<tr><td>{_e(b["band"])}</td><td class="n">{_e(F.n(b["ads"]))}</td>'
                                     f'<td class="n">{_e(F.m(b["spend"]))}</td><td class="n">{_e(F.m(b["revenue"]))}</td>'
                                     f'<td class="n">{_e(F.x(b["roas"]))}</td><td class="n">{_e(F.n(b["losing"]))}</td>'
                                     f'<td class="n">{F.pl(b["profit"])}</td></tr>' for b in bands) + "</tbody></table>"
                           '<p class="note">An ad can sit above break-even and still lose money when it sells low-margin '
                           "products; profit uses each ad's own sales mix where enough orders are tracked.</p>")
        worst = lo.get("worst") or []
        if worst:
            profit_sec += ('<h3>Ads that lost the most</h3><table class="t"><thead><tr><th>Ad</th><th>Format</th>'
                           '<th class="n">Spend</th><th class="n">ROAS</th><th class="n">Profit after ads</th></tr></thead><tbody>'
                           + "".join(f'<tr><td>{_e(a["name"])}<div class="note">{_e(a.get("campaign") or "")}</div></td>'
                                     f'<td>{_e(a.get("format") or "")}</td><td class="n">{_e(F.m(a["spend"]))}</td>'
                                     f'<td class="n">{_e(F.x(a.get("roas")))}</td><td class="n">{F.pl(a["profit"])}</td></tr>'
                                     for a in worst) + "</tbody></table>")
        if tr:
            profit_sec += ('<h3>Good ROAS, still a loss</h3><table class="t"><thead><tr><th>Ad</th><th class="n">Spend</th><th class="n">ROAS</th>'
                           '<th class="n">Profit after ads</th><th>Why</th></tr></thead><tbody>'
                           + "".join(f'<tr><td>{_e(a["name"])}<div class="note">{_e(a.get("product") or a.get("campaign") or "")}</div></td>'
                                     f'<td class="n">{_e(F.m(a["spend"]))}</td><td class="n">{_e(F.x(a["roas"]))}</td>'
                                     f'<td class="n">{F.pl(a["profit"])}</td><td class="note">{_e(a.get("gp_basis") or "")}</td></tr>'
                                     for a in tr) + "</tbody></table>")
        profit_sec += "</section>"

    # ---- findings
    fs = rep.get("findings") or []
    frows = "".join(
        f'<div class="finding"><div class="k">{i}</div><div><b>{_e(x["title"])}</b><span class="tag">{_e(x["area"])}</span>'
        f'<div>{_e(x["text"])}</div></div><div class="st">'
        + (f'{F.pl(-abs(x["at_stake"]))}<small>money at stake</small>' if x.get("at_stake") else "") + "</div></div>"
        for i, x in enumerate(fs, 1))
    find_sec = (f'<section><h2>What could have been done better</h2><p class="sub">Ranked by the money each one touches. '
                f'Every line rests on the numbers in this report.</p>{frows or "<p>Nothing stands out.</p>"}</section>')

    g_sec = _google_html(rep.get("google") or {}, F)

    # ---- method
    cov = rep["coverage"]
    tr = rep.get("tracking") or {}
    method = (f'<section><h2>How this report was made</h2><ul class="method">'
              f'<li>Every number comes from code reading this brand\'s own data, read-only. Nothing was changed in Meta or Google.</li>'
              f'<li>Meta: monthly results by campaign, ad set and ad. Totals use the {_e(rep.get("spend_level"))} rows; ad set rows '
              f'cover {_e(F.p(cov.get("adset")))} and ad rows {_e(F.p(cov.get("ad")))} of that spend.</li>'
              f'<li>Sales and purchases are what Meta claims under the account\'s attribution setting. Meta\'s claim is a floor for '
              f'what ads did and the store total a ceiling.</li>'
              f'<li>Profit: Meta\'s claimed sales times the store\'s gross profit per unit of sales in the same month, the same '
              f'method as the Profit screen. Gross profit uses {_e(costs["basis"])}. An ad with {MIN_MIX_LINES} or more tracked '
              f'order lines uses its own sales mix instead.</li>'
              f'<li>Orders tracked to an ad (UTM): {_e(F.n(tr.get("tracked_orders")))} orders across '
              f'{_e(F.n(tr.get("ads_with_orders")))} ads.</li>'
              f'<li>Funnel stage, format, audience and angle are read from targeting, names, objectives and ad copy by fixed rules; '
              f'each table says how. They are labels, not facts Meta reports.</li>'
              f'<li>Meta keeps results for 37 months; anything older is not in this report.</li>'
              + ('<li>The "In short" paragraph was written by AI on the owner\'s Claude plan and checked against these numbers.</li>'
                 if ai and ai.get("text") else "")
              + "</ul></section>")
    return head + cover + money_sec + stage_sec + prod_sec + fa_sec + msg_sec + ads_sec + profit_sec + find_sec + g_sec + method + foot


def _google_html(g: dict, F: _Fmt) -> str:
    if not g.get("connected"):
        return (f'<section><h2>Google Ads</h2><p class="sub">{_e(g.get("why") or "Not connected.")}</p></section>')
    t = g.get("totals") or {}
    by = g.get("by_type") or []
    rows = "".join(f'<tr><td>{_e(r["type"])}</td><td class="n">{r["campaigns"]}</td><td class="n">{_e(F.m(r["spend"]))}</td>'
                   f'<td class="n">{_e(F.p(r["share"]))}</td><td class="n">{_e(F.n(r["conversions"]))}</td>'
                   f'<td class="n">{_e(F.m(r["conversion_value"]))}</td><td class="n">{_e(F.x(r["roas"]))}</td>'
                   f'<td class="n">{_e(F.m(r["cpa"]))}</td></tr>' for r in by)
    st = g.get("search_terms") or {}
    best = "".join(f'<tr><td>{_e(x.get("search_term"))}</td><td class="n">{_e(F.m(x.get("spend")))}</td>'
                   f'<td class="n">{_e(F.n(x.get("conversions"), 1))}</td><td class="n">{_e(F.x(x.get("roas")))}</td></tr>'
                   for x in st.get("best") or [])
    waste = "".join(f'<tr><td>{_e(x.get("search_term"))}</td><td class="n">{_e(F.m(x.get("spend")))}</td>'
                    f'<td class="n">{_e(F.n(x.get("clicks")))}</td></tr>' for x in st.get("wasted") or [])
    kws = "".join(f'<tr><td>{_e(x.get("keyword"))}</td><td>{_e(x.get("match_type"))}</td><td class="n">{_e(F.n(x.get("quality_score")))}</td>'
                  f'<td class="n">{_e(F.m(x.get("spend")))}</td><td class="n">{_e(F.x(x.get("roas")))}</td></tr>' for x in g.get("keywords") or [])
    neg = g.get("negatives") or {}
    add = "".join(f'<tr><td>{_e(x.get("term"))}</td><td>{_e(x.get("match_type"))}</td><td class="n">{_e(F.m(x.get("wasted_spend")))}</td>'
                  f'<td class="note">{_e(x.get("reason"))}</td></tr>' for x in neg.get("to_add") or [])
    msg = "".join(f'<tr><td>{_e(x["angle"])}</td><td class="n">{x["ads"]}</td><td class="n">{_e(F.m(x["spend"]))}</td>'
                  f'<td class="n">{_e(F.x(x["roas"]))}</td></tr>' for x in g.get("messaging") or [])
    out = (f'<section><h2>Google Ads</h2><p class="sub">{_e(t.get("first") or "")} to {_e(t.get("last") or "")}: '
           f'{_e(F.m(t.get("spend")))} spent, {_e(F.m(t.get("conversion_value")))} in conversion value, ROAS {_e(F.x(t.get("roas")))}, '
           f'CPA {_e(F.m(t.get("cpa")))}. Google\'s own conversion count, not store orders.</p>'
           f'<h3>Campaign types</h3><table class="t"><thead><tr><th>Type</th><th class="n">Campaigns</th><th class="n">Spend</th>'
           f'<th class="n">Share</th><th class="n">Conv.</th><th class="n">Value</th><th class="n">ROAS</th><th class="n">CPA</th></tr></thead>'
           f'<tbody>{rows}</tbody></table>')
    if best or waste:
        out += (f'<div class="grid2"><div><h3>Search terms that sold</h3><table class="t"><thead><tr><th>Term</th><th class="n">Spend</th>'
                f'<th class="n">Conv.</th><th class="n">ROAS</th></tr></thead><tbody>{best}</tbody></table></div>'
                f'<div><h3>Search terms that never sold</h3><table class="t"><thead><tr><th>Term</th><th class="n">Spend</th>'
                f'<th class="n">Clicks</th></tr></thead><tbody>{waste}</tbody></table>'
                f'<p class="note">{_e(F.m(st.get("wasted_spend")))} went on terms with no conversion.</p></div></div>')
    if kws:
        out += (f'<h3>Keywords by spend</h3><table class="t"><thead><tr><th>Keyword</th><th>Match</th><th class="n">Quality</th>'
                f'<th class="n">Spend</th><th class="n">ROAS</th></tr></thead><tbody>{kws}</tbody></table>')
    out += (f'<h3>Negative keywords</h3><p class="note">{neg.get("in_place_count", 0)} negatives are saved in the Google desk. The '
            f'account\'s own negative lists are not in the exports or the read-only sync, so they are not shown here.</p>')
    if add:
        out += (f'<table class="t"><thead><tr><th>Add as negative</th><th>Match</th><th class="n">Spend wasted</th><th>Why</th></tr></thead>'
                f'<tbody>{add}</tbody></table>')
    if msg:
        out += (f'<h3>Messaging in search ads</h3><table class="t"><thead><tr><th>Main angle</th><th class="n">Ads</th>'
                f'<th class="n">Spend</th><th class="n">ROAS</th></tr></thead><tbody>{msg}</tbody></table>')
    out += f'<p class="note">{_e(g.get("audiences_note") or "")}</p></section>'
    return out


# ------------------------------------------------------------------ PDF (a Chromium browser already on the computer)

def find_browser() -> str | None:
    """Microsoft Edge or Google Chrome (or Chromium), for headless print to PDF. ECOMOS_PDF_BROWSER overrides."""
    env = os.environ.get("ECOMOS_PDF_BROWSER")
    if env and Path(env).is_file():
        return env
    for name in ("msedge", "chrome", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
        p = shutil.which(name)
        if p:
            return p
    cands = []
    for var in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            cands += [Path(base) / "Microsoft/Edge/Application/msedge.exe", Path(base) / "Google/Chrome/Application/chrome.exe"]
    cands += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
              Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
              Path("/Applications/Chromium.app/Contents/MacOS/Chromium")]
    return next((str(p) for p in cands if p.is_file()), None)


def html_to_pdf(html_path: Path, pdf_path: Path, *, browser: str | None = None, timeout: int = 120) -> dict:
    """Print the page to PDF with a headless browser, in a throwaway profile. Returns {ok, how | error}."""
    if os.environ.get(PDF_OFF_ENV, "").strip().lower() in ("1", "true", "yes", "on"):
        return {"ok": False, "error": "PDF printing is off on this computer", "how": None}
    browser = browser or find_browser()
    if not browser:
        return {"ok": False, "how": None,
                "error": "No Edge or Chrome was found, so open the page and use Save as PDF."}
    html_path, pdf_path = Path(html_path).resolve(), Path(pdf_path).resolve()
    tmp_pdf = pdf_path.with_suffix(".tmp.pdf")
    prof = tempfile.mkdtemp(prefix="aib-pdf-")
    cmd = [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
           "--disable-extensions", "--disable-sync", "--hide-scrollbars", f"--user-data-dir={prof}",
           "--no-pdf-header-footer", "--print-to-pdf-no-header", f"--print-to-pdf={tmp_pdf}", html_path.as_uri()]
    try:
        t0 = time.monotonic()
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, text=True, encoding="utf-8", errors="replace")
        # Edge on Windows can hand the job to a helper process and return before the file is written: wait for the
        # file to appear and stop growing.
        last = -1
        while time.monotonic() - t0 < timeout:
            size = tmp_pdf.stat().st_size if tmp_pdf.is_file() else -1
            if size > 1000 and size == last:
                break
            last = size
            time.sleep(0.5)
        if not tmp_pdf.is_file() or tmp_pdf.stat().st_size < 1000:
            return {"ok": False, "how": None, "error": f"The browser did not write the PDF (exit {r.returncode})."}
        time.sleep(0.3)
        os.replace(tmp_pdf, pdf_path)
        return {"ok": True, "how": f"printed by {Path(browser).stem} (headless)"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "how": None, "error": "The browser took too long to print the PDF."}
    except OSError as e:
        return {"ok": False, "how": None, "error": f"Could not start the browser ({type(e).__name__})."}
    finally:
        shutil.rmtree(prof, ignore_errors=True)
        try:
            tmp_pdf.unlink(missing_ok=True)
        except OSError:
            pass


# ------------------------------------------------------------------ build, status

def build(root: Path, *, ai: bool = False, pdf: bool = True, writer=None, checker=None, pdf_fn=None) -> dict:
    """Read the data, work out the report, write report.json, report.html and (when a browser can) report.pdf."""
    root = Path(root).resolve()
    t0 = datetime.now()
    f = load(root)
    brand = brand_info(root)
    try:
        google = load_google(root)
    except Exception as e:
        google = {"connected": False, "why": f"Could not read Google Ads ({type(e).__name__})."}
    rep = analyse(f, brand=brand, google=google, today=t0.date().isoformat())
    if rep.get("has_meta"):
        add_thumbs(root, rep, f.get("creatives"))
    summ = ai_summary(root, rep, writer=writer, checker=checker) if ai else None
    rep["ai_summary"] = summ
    d = out_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    html_text = render_html(rep, ai=summ)
    (d / "report.html").write_text(html_text, encoding="utf-8")
    res = {"ok": True, "has_meta": rep.get("has_meta"), "html": str(d / "report.html"), "pdf": None, "pdf_how": None,
           "pdf_error": None, "built_at": rep["built_at"], "ai": bool(summ and summ.get("text"))}
    if pdf:
        pr = (pdf_fn or html_to_pdf)(d / "report.html", d / "report.pdf")
        if pr.get("ok"):
            res["pdf"], res["pdf_how"] = str(d / "report.pdf"), pr.get("how")
        else:
            res["pdf_error"] = pr.get("error")
            if (d / "report.pdf").is_file():          # an old PDF would not match the new numbers
                (d / "report.pdf").unlink()
    elif (d / "report.pdf").is_file():
        (d / "report.pdf").unlink()
    rep["pdf"] = {"ok": bool(res["pdf"]), "how": res["pdf_how"], "error": res["pdf_error"]}
    rep["took_s"] = round((datetime.now() - t0).total_seconds(), 1)
    slim = {k: v for k, v in rep.items()}
    for key in ("top_ads", "bottom_ads", "roas_traps"):
        slim[key] = [{k: v for k, v in a.items() if k != "thumb"} for a in rep.get(key) or []]
    (d / "report.json").write_text(json.dumps(slim, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
    res["took_s"] = rep["took_s"]
    return res


def needs_first_build(root: Path) -> bool:
    """True when the brand has no report yet: the sync builds one when a brand's first data lands."""
    return not (out_dir(root) / "report.json").is_file()


def build_on_sync(root: Path, *, pdf_fn=None) -> dict:
    """The sync's hook (core/connect/sync.py): build the report once, when a brand's Meta history first lands, so it
    is ready at onboarding. Later rebuilds are on demand (the screen's Rebuild, or python -m core.pack history)."""
    if not needs_first_build(root):
        return {"skipped": "already built"}
    if load(root)["meta_m"].empty:
        return {"skipped": "no Meta history yet"}
    return build(root, pdf_fn=pdf_fn)


def status(root: Path) -> dict:
    """What the console's Account history screen shows: whether a report exists, its headline numbers, day-one
    points, findings and monthly series. Reads report.json only."""
    d = out_dir(root)
    p = d / "report.json"
    if not p.is_file():
        return {"built": False, "has_pdf": False, "has_html": False}
    try:
        rep = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"built": False, "has_pdf": False, "has_html": False, "error": "The saved report could not be read. Rebuild it."}
    keep = ("brand", "built_at", "data_to", "has_meta", "why_empty", "totals", "costs", "day_one", "findings", "months",
            "stages", "formats", "audiences", "angles", "ai_summary", "pdf", "took_s", "rank_by")
    out = {k: rep.get(k) for k in keep}
    out["google"] = {k: (rep.get("google") or {}).get(k) for k in ("connected", "why", "totals")}
    out.update({"built": True, "has_pdf": (d / "report.pdf").is_file(), "has_html": (d / "report.html").is_file()})
    return out


def pdf_bytes(root: Path) -> tuple[bytes, str, str]:
    p = out_dir(root) / "report.pdf"
    if not p.is_file():
        raise ValueError("There is no PDF yet. Rebuild the report, or open the page and use Save as PDF.")
    return p.read_bytes(), "application/pdf", f"{Path(root).name}-account-history-{datetime.now().date().isoformat()}.pdf"


def html_bytes(root: Path) -> tuple[bytes, str]:
    """The print-ready page and its content type (the console serves a 2-tuple inline)."""
    p = out_dir(root) / "report.html"
    if not p.is_file():
        raise ValueError("There is no report yet. Build it first.")
    return p.read_bytes(), "text/html"


# ------------------------------------------------------------------ command line

def cmd_history(a) -> int:
    from core.pack.agency import Agency, BrandWallError
    try:
        scope = Agency().scope(a.brand)
    except BrandWallError as e:
        print("refused:", e)
        return 1
    res = build(scope.root, ai=a.ai, pdf=not a.no_pdf)
    print(json.dumps(res, indent=2, default=str))
    return 0 if res.get("ok") else 1


def add_parser(sub) -> None:
    p = sub.add_parser("history", help="build the account history report (HTML and PDF) for one brand")
    p.add_argument("brand")
    p.add_argument("--ai", action="store_true", help="add the AI-written 'In short' paragraph (checked; owner's Claude plan)")
    p.add_argument("--no-pdf", action="store_true", help="write the HTML only")
    p.set_defaults(fn=cmd_history)


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m core.engine.account_history")
    ap.add_argument("brand_root")
    ap.add_argument("--ai", action="store_true")
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args(argv)
    print(json.dumps(build(Path(a.brand_root), ai=a.ai, pdf=not a.no_pdf), indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
