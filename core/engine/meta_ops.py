"""5-Job Meta Ads Operations Engine + Per-Brand House Rules & Part A Evidence Discipline.

Implements the deterministic analyst workflows:
  - Step 0: Brand House Rules (Part B) & Part A Evidence Receipts
  - Job 1: Daily Setup Sweep (technical error audit, NOT performance; surfaces "Couldn't check" first)
  - Job 2: Weekly Creative Read (72-hour protection shield, 4 buckets max 5 each, max 3 actions, 1-click Stress-Test)
  - Job 3: Concept Sorter (Persona + Angle + Offer, honest visual/copy/unsure tagging, spend-share trends)
  - Job 4: Hypothesis-Driven Drop Diagnosis (Revenue = Sessions x CVR x AOV + Strategist Hypothesis Killer)
  - Job 5: SOP-Locked Draft Campaign Builder (Learn live SOP -> Plan Table -> PAUSED Draft Gate -> Readback Diff)
"""

from __future__ import annotations

import csv
import ipaddress
import json
import math
import re
import socket
import statistics
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from core.common import strip_em_dashes
from core.memory import read_scope

HOUSE_RULES_FILE = "house_rules.yaml"
ACCOUNT_BUILD_RULES_REL = Path("outputs") / "meta_ops" / "account_build_rules.json"
CONCEPT_MAP_REL = Path("outputs") / "meta_ops" / "concept_map.json"
CONCEPT_MAP_MD_REL = Path("brand_brain") / "concept-map.md"
LAUNCH_DRAFTS_REL = Path("outputs") / "launch" / "drafts"

DEFAULT_PROMO_KEYWORDS = [
    "SALE", "PROMO", "BFCM", "FLASH", "DISCOUNT", "OFF", "%", "FESTIVE", "CLEARANCE",
]
PLACEHOLDER_TOKENS = ("copy", "test", "tbd", "lorem", "placeholder", "untitled", "draft")
CORE_SIZES = ("XS", "S", "M", "L", "XL", "XXL")

DEFAULT_HOUSE_RULES: dict[str, Any] = {
    "markets_destinations": [],
    "attribution_setting": "7d_click",
    "target_cpa": None,
    "naming_convention": "Market_Objective_Audience_Concept_Date",
    "broad_only": True,
    "require_cold_exclusions": True,
    "creative_enhancements_off": True,
    "promo_requires_end_date": True,
    "new_ad_grace_hours": 72,
    "not_working_cpa_multiple": 2.0,
    "broken_size_curve_missing_min": 2,
    "promo_keywords": list(DEFAULT_PROMO_KEYWORDS),
    "notes": "",
}

PART_A_RULES: list[str] = [
    "Read-only by default. Nothing is created, edited, paused, or published without explicit draft build confirmation.",
    "Account name, ID, currency, and timezone are confirmed directly from the brand workspace.",
    "Every metric cites its data source, date range, and attribution setting.",
    "Anything that could not be checked is surfaced first under Couldn't check.",
    "Comparisons use this account's own history and targets, never generic benchmarks.",
    "Platform-originated suggestions are labeled Meta recommends and never sold blindly.",
]


def _ro(root: Path):
    return read_scope.ro(Path(root) / "warehouse.duckdb")


def _safe_float(v: Any, default: float = 0.0) -> float:
    if v is None:
        return default
    try:
        f = float(v)
        return default if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return default


def _opt_float(v: Any) -> float | None:
    if v is None:
        return None
    try:
        f = float(v)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return None


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _table_cols(con, schema: str, table: str) -> set[str]:
    try:
        rows = con.execute(
            "SELECT lower(column_name) FROM information_schema.columns "
            "WHERE lower(table_schema) = ? AND lower(table_name) = ?",
            [schema.lower(), table.lower()],
        ).fetchall()
        return {str(r[0]) for r in rows}
    except Exception:
        return set()


def _query_dicts(con, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
    try:
        cur = con.execute(sql, params or [])
        cols = [d[0] for d in (cur.description or [])]
        return [dict(zip(cols, row, strict=False)) for row in cur.fetchall()]
    except Exception:
        return []


def _parse_iso_dt(val: Any) -> datetime | None:
    if not val:
        return None
    s = str(val).strip()
    if not s or s.lower() in ("none", "nan", "nat"):
        return None
    s = s.replace("Z", "+00:00")
    for fmt in (None, "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            if fmt is None:
                dt = datetime.fromisoformat(s)
            else:
                dt = datetime.strptime(s[:19], fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def _account_context(root: Path, con=None) -> dict[str, Any]:
    root = Path(root)
    ws = _read_yaml(root / "workspace.yaml")
    bb = _read_json(root / "brand_brain.json")
    conn = _read_yaml(root / "connections.yaml")
    goal = _read_yaml(root / "goal.yaml")

    ident = bb.get("identity") if isinstance(bb.get("identity"), dict) else {}
    econ = bb.get("economics") if isinstance(bb.get("economics"), dict) else {}
    meta_cfg = conn.get("meta") if isinstance(conn.get("meta"), dict) else {}

    account_name = str(ws.get("brand_name") or ws.get("name") or root.name)
    account_id = str(meta_cfg.get("ad_account_id") or ws.get("ad_account_id") or "")
    currency = str(ws.get("currency") or ident.get("currency") or "INR").upper()
    tz_name = str(ws.get("timezone") or ident.get("timezone") or "Asia/Kolkata")
    store_domain = str(ident.get("store_domain") or ws.get("store_domain") or "").strip().lower()
    market = str(ident.get("market") or ws.get("market") or "IN").upper()
    target_cpa = _opt_float(econ.get("target_cpa") or goal.get("target_cpa"))
    target_roas = _opt_float(econ.get("target_roas") or goal.get("target_roas") or goal.get("roas"))

    attribution = "7d_click"
    latest_date: str | None = None
    if con is not None:
        cols = _table_cols(con, "main", "meta_daily_insights")
        if "date" in cols:
            r = _query_dicts(
                con,
                "SELECT max(date) AS max_d FROM main.meta_daily_insights WHERE level = 'account'",
            )
            if r and r[0].get("max_d"):
                latest_date = str(r[0]["max_d"])[:10]
            if not latest_date:
                r2 = _query_dicts(con, "SELECT max(date) AS max_d FROM main.meta_daily_insights")
                if r2 and r2[0].get("max_d"):
                    latest_date = str(r2[0]["max_d"])[:10]
        if "attribution_setting" in cols:
            ra = _query_dicts(
                con,
                "SELECT attribution_setting, count(*) AS c FROM main.meta_daily_insights "
                "WHERE attribution_setting IS NOT NULL AND trim(cast(attribution_setting AS VARCHAR)) <> '' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            )
            if ra and ra[0].get("attribution_setting"):
                attribution = str(ra[0]["attribution_setting"])

    return {
        "account_name": account_name,
        "account_id": account_id or "workspace-default",
        "currency": currency,
        "timezone": tz_name,
        "store_domain": store_domain,
        "market": market,
        "target_cpa": target_cpa,
        "target_roas": target_roas,
        "attribution_setting": attribution,
        "latest_date": latest_date or (date.today() - timedelta(days=1)).isoformat(),
    }


def _make_receipt(
    acct: dict[str, Any],
    *,
    source: str,
    date_range: str,
    attribution_setting: str | None = None,
    rows_read: int = 0,
    rows_total: int | None = None,
    read_only: bool = True,
) -> dict[str, Any]:
    return {
        "account_name": acct["account_name"],
        "account_id": acct["account_id"],
        "currency": acct["currency"],
        "timezone": acct["timezone"],
        "source": source,
        "date_range": date_range,
        "attribution_setting": attribution_setting or acct.get("attribution_setting") or "7d_click",
        "rows_read": int(rows_read),
        "rows_total": int(rows_read if rows_total is None else rows_total),
        "paginated_or_capped": bool(rows_total is not None and rows_total > rows_read),
        "read_only": read_only,
    }


# ------------------------------------------------------------------ Step 0: House Rules


def get_house_rules(root: Path) -> dict[str, Any]:
    root = Path(root)
    saved = _read_yaml(root / HOUSE_RULES_FILE)
    con = None
    try:
        if (root / "warehouse.duckdb").exists():
            con = _ro(root)
        acct = _account_context(root, con)
    finally:
        if con is not None:
            con.close()

    rules = dict(DEFAULT_HOUSE_RULES)
    rules.update({k: v for k, v in saved.items() if k in DEFAULT_HOUSE_RULES})

    if not rules["markets_destinations"] and acct.get("store_domain"):
        rules["markets_destinations"] = [
            {"market": acct.get("market") or "IN", "domain": acct["store_domain"]}
        ]
    if rules["target_cpa"] is None and acct.get("target_cpa") is not None:
        rules["target_cpa"] = acct["target_cpa"]
    if not saved.get("attribution_setting") and acct.get("attribution_setting"):
        rules["attribution_setting"] = acct["attribution_setting"]

    # Normalize promo keywords
    kws = rules.get("promo_keywords")
    if isinstance(kws, str):
        rules["promo_keywords"] = [x.strip().upper() for x in kws.split(",") if x.strip()]
    elif isinstance(kws, list):
        rules["promo_keywords"] = [str(x).strip().upper() for x in kws if str(x).strip()]
    else:
        rules["promo_keywords"] = list(DEFAULT_PROMO_KEYWORDS)

    return {
        "rules": rules,
        "part_a": PART_A_RULES,
        "configured": (root / HOUSE_RULES_FILE).exists(),
        "receipt": _make_receipt(
            acct,
            source="house_rules.yaml + brand workspace",
            date_range=acct["latest_date"],
            attribution_setting=rules["attribution_setting"],
            rows_read=1,
            rows_total=1,
        ),
    }


def save_house_rules(root: Path, payload: dict[str, Any]) -> dict[str, Any]:
    root = Path(root)
    current = get_house_rules(root)["rules"]
    if not isinstance(payload, dict):
        raise ValueError("House rules payload must be an object")

    updated = dict(current)
    for bool_key in (
        "broad_only",
        "require_cold_exclusions",
        "creative_enhancements_off",
        "promo_requires_end_date",
    ):
        if bool_key in payload:
            updated[bool_key] = bool(payload[bool_key])

    for str_key in ("attribution_setting", "naming_convention", "notes"):
        if str_key in payload:
            updated[str_key] = strip_em_dashes(str(payload[str_key] or "").strip())

    if "target_cpa" in payload:
        tc = payload["target_cpa"]
        if tc in (None, ""):
            updated["target_cpa"] = None
        else:
            v = _opt_float(tc)
            if v is None or v <= 0:
                raise ValueError("target_cpa must be a positive number")
            updated["target_cpa"] = round(v, 2)

    if "new_ad_grace_hours" in payload:
        h = int(_safe_float(payload["new_ad_grace_hours"], 72))
        updated["new_ad_grace_hours"] = max(24, min(336, h))

    if "not_working_cpa_multiple" in payload:
        m = _safe_float(payload["not_working_cpa_multiple"], 2.0)
        updated["not_working_cpa_multiple"] = max(1.0, min(10.0, round(m, 2)))

    if "broken_size_curve_missing_min" in payload:
        s = int(_safe_float(payload["broken_size_curve_missing_min"], 2))
        updated["broken_size_curve_missing_min"] = max(1, min(6, s))

    if "promo_keywords" in payload:
        raw_kw = payload["promo_keywords"]
        if isinstance(raw_kw, str):
            kws = [x.strip().upper() for x in raw_kw.split(",") if x.strip()]
        elif isinstance(raw_kw, list):
            kws = [str(x).strip().upper() for x in raw_kw if str(x).strip()]
        else:
            kws = list(DEFAULT_PROMO_KEYWORDS)
        updated["promo_keywords"] = kws or list(DEFAULT_PROMO_KEYWORDS)

    if "markets_destinations" in payload:
        md = payload["markets_destinations"]
        cleaned: list[dict[str, str]] = []
        if isinstance(md, list):
            for item in md:
                if isinstance(item, dict):
                    mk = str(item.get("market") or "").strip().upper()
                    dom = str(item.get("domain") or "").strip().lower()
                    dom = re.sub(r"^https?://", "", dom).split("/")[0]
                    if mk and dom:
                        cleaned.append({"market": mk, "domain": dom})
        updated["markets_destinations"] = cleaned

    (root / HOUSE_RULES_FILE).write_text(
        yaml.safe_dump(updated, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    out = get_house_rules(root)
    out["saved"] = True
    return out


# ------------------------------------------------------------------ Stock & Live URL helpers


def _read_stock_summary(root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    stock_path = Path(root) / "inputs" / "stock.csv"
    rows: list[dict[str, Any]] = []
    if stock_path.exists():
        try:
            with stock_path.open("r", encoding="utf-8", errors="replace", newline="") as f:
                for r in csv.DictReader(f):
                    sku = str(r.get("sku") or "").strip()
                    if not sku:
                        continue
                    on_hand = _safe_float(r.get("on_hand"), 0.0)
                    rows.append({
                        "sku": sku,
                        "name": str(r.get("name") or sku).strip(),
                        "on_hand": on_hand,
                        "incoming": _safe_float(r.get("incoming"), 0.0),
                    })
        except Exception:
            rows = []

    page_checks = _read_json(Path(root) / "outputs" / "stock" / "page_checks.json")
    return rows, page_checks


def _detect_size_curve_breaks(stock_rows: list[dict[str, Any]], min_missing: int = 2) -> list[dict[str, Any]]:
    """Group variant SKUs by base product stem (e.g. TEE-BLK-S / TEE-BLK-M) to spot broken size curves."""
    size_pat = re.compile(r"^(.*?)[-_/\s](XXS|XS|S|M|L|XL|XXL|2XL|3XL|\d{2})$", re.IGNORECASE)
    groups: dict[str, dict[str, float]] = defaultdict(dict)
    names: dict[str, str] = {}
    for row in stock_rows:
        m = size_pat.match(row["sku"])
        if not m:
            continue
        base = m.group(1).strip().upper()
        sz = m.group(2).strip().upper()
        groups[base][sz] = groups[base].get(sz, 0.0) + row["on_hand"]
        names.setdefault(base, row["name"])

    breaks: list[dict[str, Any]] = []
    for base, sz_map in groups.items():
        if len(sz_map) < 3:
            continue
        oos_sizes = [sz for sz, qty in sz_map.items() if qty <= 0]
        in_sizes = [sz for sz, qty in sz_map.items() if qty > 0]
        if len(oos_sizes) >= min_missing:
            breaks.append({
                "product_stem": base,
                "name": names.get(base, base),
                "oos_sizes": sorted(oos_sizes),
                "in_stock_sizes": sorted(in_sizes),
                "fully_oos": len(in_sizes) == 0,
            })
    return breaks


def _is_public_host(host: str) -> bool:
    """Reject loopback, link-local, RFC1918 private, and multicast destinations (SSRF guard)."""
    h = (host or "").strip().lower().rstrip(".")
    if not h or h in ("localhost", "localhost.localdomain") or h.endswith(".local") or h.endswith(".internal"):
        return False
    try:
        infos = socket.getaddrinfo(h, None)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return False
    return True


def _probe_landing_url(url: str, timeout_s: float = 5.0) -> dict[str, Any]:
    """Optional live HTTP check for Job 1 destination + stock + size curve signals."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        return {"url": url, "ok": False, "status": 0, "error": "invalid_url"}
    if not _is_public_host(parsed.hostname):
        return {"url": url, "ok": False, "status": 0, "error": "blocked_private_host"}
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; AIBlocksSetupSweep/1.0)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            final_url = resp.geturl()
            final_parsed = urllib.parse.urlparse(final_url)
            if final_parsed.hostname and not _is_public_host(final_parsed.hostname):
                return {"url": url, "ok": False, "status": 0, "error": "blocked_redirect_host"}
            status = int(getattr(resp, "status", 200) or 200)
            body = resp.read(200_000).decode("utf-8", errors="ignore")
            low = body.lower()
            final_path = (urllib.parse.urlparse(final_url).path or "/").rstrip("/")
            orig_path = (parsed.path or "/").rstrip("/")
            redirected_home = bool(orig_path and orig_path != "/" and final_path in ("", "/"))
            out_of_stock = bool(
                "schema.org/outofstock" in low
                or '"available":false' in low.replace(" ", "")
                or ">sold out<" in low
            )
            # Detect Shopify-style variant JSON size curve breaks
            oos_sizes: list[str] = []
            for m in re.finditer(
                r'"title"\s*:\s*"(XXS|XS|S|M|L|XL|XXL|2XL|3XL)"[^\}]{0,160}"available"\s*:\s*false',
                body,
                re.IGNORECASE,
            ):
                sz = m.group(1).upper()
                if sz not in oos_sizes:
                    oos_sizes.append(sz)
            has_pixel = bool("fbq(" in body or "connect.facebook.net" in low)
            return {
                "url": url,
                "final_url": final_url,
                "ok": 200 <= status < 400,
                "status": status,
                "redirected_home": redirected_home,
                "out_of_stock": out_of_stock,
                "oos_sizes": oos_sizes,
                "has_pixel": has_pixel,
            }
    except urllib.error.HTTPError as exc:
        return {"url": url, "ok": False, "status": int(exc.code), "error": f"HTTP {exc.code}"}
    except Exception as exc:
        return {"url": url, "ok": False, "status": 0, "error": str(exc)[:120]}


# ------------------------------------------------------------------ Job 1: Daily Setup Sweep


def _is_active_status(status: Any, effective: Any = None) -> bool:
    eff = str(effective or status or "").strip().upper()
    return eff in ("ACTIVE", "IN_PROCESS", "WITH_ISSUES", "PENDING_REVIEW", "DISAPPROVED", "PREAPPROVED")


def run_setup_sweep(
    root: Path,
    *,
    live_url_check: bool = False,
    max_live_urls: int = 12,
) -> dict[str, Any]:
    """Job 1: Purely technical setup sweep against Part B house rules (NOT a performance review)."""
    root = Path(root)
    hr_pack = get_house_rules(root)
    rules = hr_pack["rules"]
    promo_kws = [k.upper() for k in (rules.get("promo_keywords") or DEFAULT_PROMO_KEYWORDS)]

    red_flags: list[dict[str, Any]] = []
    flags: list[dict[str, Any]] = []
    minor: list[dict[str, Any]] = []
    could_not_check: list[dict[str, Any]] = []

    def add_finding(
        bucket: str,
        section: str,
        entity_type: str,
        entity_id: str,
        entity_name: str,
        issue: str,
        evidence: str,
        fix: str,
        meta_default: bool = False,
    ) -> None:
        item = {
            "section": section,
            "entity_type": entity_type,
            "entity_id": str(entity_id or ""),
            "entity_name": strip_em_dashes(str(entity_name or entity_id or "Unnamed")),
            "issue": strip_em_dashes(issue),
            "evidence": strip_em_dashes(evidence),
            "fix": strip_em_dashes(fix),
            "meta_default": bool(meta_default),
        }
        if bucket == "red":
            red_flags.append(item)
        elif bucket == "flag":
            flags.append(item)
        else:
            minor.append(item)

    campaigns: list[dict[str, Any]] = []
    adsets: list[dict[str, Any]] = []
    ads: list[dict[str, Any]] = []
    creatives: dict[str, dict[str, Any]] = {}
    recent_impr: dict[str, float] = {}
    sales_cal: list[dict[str, Any]] = []

    con = None
    try:
        if (root / "warehouse.duckdb").exists():
            con = _ro(root)
        acct = _account_context(root, con)
        if con is not None:
            if _table_cols(con, "raw", "meta_campaigns"):
                campaigns = _query_dicts(con, "SELECT * FROM raw.meta_campaigns")
            else:
                could_not_check.append({
                    "area": "Campaign structure & settings",
                    "entity_id": "raw.meta_campaigns",
                    "reason": "raw.meta_campaigns table not yet synced in warehouse.",
                })

            if _table_cols(con, "raw", "meta_adsets"):
                adsets = _query_dicts(con, "SELECT * FROM raw.meta_adsets")
            else:
                could_not_check.append({
                    "area": "Ad set targeting, exclusions & attribution",
                    "entity_id": "raw.meta_adsets",
                    "reason": "raw.meta_adsets table not yet synced in warehouse.",
                })

            if _table_cols(con, "raw", "meta_ads"):
                ads = _query_dicts(con, "SELECT * FROM raw.meta_ads")
            else:
                could_not_check.append({
                    "area": "Ad delivery & review status",
                    "entity_id": "raw.meta_ads",
                    "reason": "raw.meta_ads table not yet synced in warehouse.",
                })

            if _table_cols(con, "raw", "meta_creatives"):
                for cr in _query_dicts(con, "SELECT * FROM raw.meta_creatives"):
                    cid = str(cr.get("creative_id") or cr.get("ad_id") or "")
                    if cid:
                        creatives[cid] = cr
            elif _table_cols(con, "main", "meta_creatives"):
                for cr in _query_dicts(con, "SELECT * FROM main.meta_creatives"):
                    cid = str(cr.get("creative_id") or cr.get("ad_id") or "")
                    if cid:
                        creatives[cid] = cr
                could_not_check.append({
                    "area": "Advantage+ creative enhancements & post IDs",
                    "entity_id": "raw.meta_creatives",
                    "reason": "Only main.meta_creatives is present; run a structure sync to inspect Advantage+ flags and post IDs.",
                })
            else:
                could_not_check.append({
                    "area": "Creative URLs, UTMs & copy",
                    "entity_id": "meta_creatives",
                    "reason": "No creatives table synced yet.",
                })

            if _table_cols(con, "main", "meta_daily_insights"):
                anchor = date.fromisoformat(acct["latest_date"])
                d3 = (anchor - timedelta(days=2)).isoformat()
                for row in _query_dicts(
                    con,
                    "SELECT entity_id, sum(coalesce(impressions, 0)) AS impr "
                    "FROM main.meta_daily_insights WHERE level = 'ad' AND date >= ? GROUP BY 1",
                    [d3],
                ):
                    recent_impr[str(row["entity_id"])] = _safe_float(row.get("impr"))

            if _table_cols(con, "main", "sales_calendar"):
                sales_cal = _query_dicts(con, "SELECT * FROM main.sales_calendar")
        else:
            could_not_check.append({
                "area": "Meta account warehouse",
                "entity_id": "warehouse.duckdb",
                "reason": "Warehouse file not initialized for this brand yet.",
            })
    finally:
        if con is not None:
            con.close()

    active_campaigns = [
        c for c in campaigns if _is_active_status(c.get("status"), c.get("effective_status"))
    ]
    active_adsets = [
        a for a in adsets if _is_active_status(a.get("status"), a.get("effective_status"))
    ]
    active_ads = [
        ad for ad in ads if _is_active_status(ad.get("status"), ad.get("effective_status"))
    ]

    # Billing & account status cannot be read purely from warehouse tables
    could_not_check.append({
        "area": "Account billing & payment method status",
        "entity_id": acct["account_id"],
        "reason": "Meta billing status is not stored in local warehouse snapshots; verify in Ads Manager Billing.",
    })

    # Allowed market domains from House Rules
    allowed_domains = {
        str(m.get("domain") or "").lower().lstrip("www.")
        for m in (rules.get("markets_destinations") or [])
        if isinstance(m, dict) and m.get("domain")
    }
    market_map = {
        str(m.get("market") or "").upper(): str(m.get("domain") or "").lower().lstrip("www.")
        for m in (rules.get("markets_destinations") or [])
        if isinstance(m, dict) and m.get("market") and m.get("domain")
    }

    now_utc = datetime.now(timezone.utc)
    today_d = date.today()

    # Track active ads by campaign & adset
    ads_by_campaign: dict[str, list[dict[str, Any]]] = defaultdict(list)
    ads_by_adset: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ad in active_ads:
        ads_by_campaign[str(ad.get("campaign_id") or "")].append(ad)
        ads_by_adset[str(ad.get("adset_id") or "")].append(ad)

    # ---- Section D & B on Campaigns ----
    daily_budgets = [
        _safe_float(c.get("daily_budget"))
        for c in active_campaigns
        if _safe_float(c.get("daily_budget")) > 0
    ]
    med_budget = statistics.median(daily_budgets) if len(daily_budgets) >= 3 else 0.0

    for c in active_campaigns:
        cid = str(c.get("campaign_id") or "")
        cname = str(c.get("campaign_name") or cid)
        up_name = cname.upper()

        if len(ads_by_campaign.get(cid, [])) == 0:
            add_finding(
                "flag",
                "Structure",
                "campaign",
                cid,
                cname,
                "Active campaign has zero active ads",
                f"status={c.get('effective_status') or c.get('status')}, active_ads=0",
                "Pause the empty campaign or activate at least one ad inside it.",
            )

        if rules.get("promo_requires_end_date", True) and any(k in up_name for k in promo_kws):
            stop_dt = _parse_iso_dt(c.get("stop_time"))
            if stop_dt is None:
                add_finding(
                    "red",
                    "Settings",
                    "campaign",
                    cid,
                    cname,
                    "Promo campaign has no end date set",
                    f"Campaign name matches promo rule ({cname}) but stop_time is empty.",
                    "Set an explicit campaign end date in Ads Manager so the sale cannot run past midnight.",
                )
            elif stop_dt.date() < today_d:
                add_finding(
                    "red",
                    "Settings",
                    "campaign",
                    cid,
                    cname,
                    "Promo campaign end date has already passed",
                    f"stop_time={stop_dt.date().isoformat()} while campaign is still active.",
                    "Pause the campaign immediately or update its schedule if the promo was extended.",
                )

        bgt = _safe_float(c.get("daily_budget"))
        if med_budget > 0 and bgt > med_budget * 3.0:
            add_finding(
                "flag",
                "Settings",
                "campaign",
                cid,
                cname,
                "Daily budget is far outside this account's normal range",
                f"daily_budget={bgt:.0f} vs account median {med_budget:.0f} ({bgt / med_budget:.1f}x).",
                "Confirm this budget was intentional and not a decimal/zero typo.",
            )

        for tok in PLACEHOLDER_TOKENS:
            if re.search(rf"\b{tok}\b", cname, re.IGNORECASE):
                add_finding(
                    "minor",
                    "Copy",
                    "campaign",
                    cid,
                    cname,
                    f"Placeholder word '{tok}' in live campaign name",
                    f"name={cname}",
                    "Rename to match your House Rules naming convention.",
                )
                break

    # ---- Section B & D on Ad Sets ----
    attr_by_camp: dict[str, set[str]] = defaultdict(set)
    rule_attr = str(rules.get("attribution_setting") or "").strip().lower()

    for aset in active_adsets:
        asid = str(aset.get("adset_id") or "")
        asname = str(aset.get("adset_name") or asid)
        cid = str(aset.get("campaign_id") or "")
        up_name = asname.upper()

        attr = str(aset.get("attribution_setting") or "").strip()
        if attr:
            attr_by_camp[cid].add(attr.lower())
            if rule_attr and rule_attr not in attr.lower():
                add_finding(
                    "flag",
                    "Settings",
                    "adset",
                    asid,
                    asname,
                    "Attribution setting differs from House Rules",
                    f"Ad set uses '{attr}', House Rules specify '{rules.get('attribution_setting')}'.",
                    "Standardize attribution setting or document the exception in House Rules.",
                )

        if rules.get("promo_requires_end_date", True) and any(k in up_name for k in promo_kws):
            end_dt = _parse_iso_dt(aset.get("end_time"))
            if end_dt is None:
                add_finding(
                    "red",
                    "Settings",
                    "adset",
                    asid,
                    asname,
                    "Promo ad set has no end date set",
                    f"Ad set name matches promo rule ({asname}) but end_time is missing.",
                    "Add an end date on the ad set so promo traffic stops on time.",
                )
            elif end_dt.date() < today_d:
                add_finding(
                    "red",
                    "Settings",
                    "adset",
                    asid,
                    asname,
                    "Ad set end date has passed while still active",
                    f"end_time={end_dt.date().isoformat()}",
                    "Turn off the expired ad set.",
                )

        # Interest targeting check when broad_only
        detailed = str(aset.get("detailed_targeting") or "").strip()
        if rules.get("broad_only", True) and detailed and detailed not in ("[]", "{}", "None", "null"):
            add_finding(
                "flag",
                "Structure",
                "adset",
                asid,
                asname,
                "Interest targeting active despite Broad-Only House Rule",
                f"detailed_targeting={detailed[:120]}",
                "Remove detailed interest stack to keep targeting broad.",
            )

        # Cold exclusion check
        is_retarget = any(
            kw in up_name for kw in ("RTG", "RETARGET", "WARM", "BOF", "REMARKET", "DPA")
        )
        excl = str(aset.get("excluded_custom_audiences") or "").strip()
        if (
            rules.get("require_cold_exclusions", True)
            and not is_retarget
            and (not excl or excl in ("[]", "{}", "None", "null"))
        ):
            add_finding(
                "flag",
                "Structure",
                "adset",
                asid,
                asname,
                "Cold ad set missing purchaser/customer exclusions",
                "excluded_custom_audiences is empty on a prospecting ad set.",
                "Exclude recent purchasers (e.g. 180d buyers + customer list) on cold ad sets.",
            )

        # Geo mismatch against market prefix in campaign/adset name
        geo_val = str(aset.get("geo_countries") or aset.get("geo_locations") or "").upper()
        for mk in market_map:
            if re.search(rf"(^|[^A-Z]){re.escape(mk)}([^A-Z]|$)", up_name) and geo_val and mk not in geo_val:
                add_finding(
                    "red",
                    "Structure",
                    "adset",
                    asid,
                    asname,
                    f"Geo targeting does not match campaign market ({mk})",
                    f"Name indicates {mk} but geo targeting is '{geo_val[:80]}'.",
                    f"Update location targeting to {mk} immediately to prevent cross-market spend waste.",
                )

    for cid, attrs in attr_by_camp.items():
        if len(attrs) > 1:
            cname = next((str(c.get("campaign_name") or cid) for c in active_campaigns if str(c.get("campaign_id")) == cid), cid)
            add_finding(
                "flag",
                "Settings",
                "campaign",
                cid,
                cname,
                "Mixed attribution settings inside one campaign",
                f"Ad sets use mixed settings: {', '.join(sorted(attrs))}.",
                "Align all ad sets in this campaign to one attribution setting.",
            )

    # ---- Section A, B, C, D, E on Ads & Creatives ----
    unique_urls: list[str] = []
    seen_urls: set[str] = set()
    url_to_ads: dict[str, list[dict[str, Any]]] = defaultdict(list)
    story_by_adset: dict[str, Counter[str]] = defaultdict(Counter)
    copy_to_urls: dict[str, set[str]] = defaultdict(set)
    utm_sig_to_ads: dict[str, list[str]] = defaultdict(list)

    # Expired sales events from sales_calendar
    expired_promos = []
    for ev in sales_cal:
        end_d = _parse_iso_dt(ev.get("end_date"))
        ev_name = str(ev.get("event_name") or "").strip()
        if end_d and end_d.date() < today_d and ev_name:
            expired_promos.append((ev_name, end_d.date().isoformat()))

    for ad in active_ads:
        adid = str(ad.get("ad_id") or "")
        adname = str(ad.get("ad_name") or adid)
        asid = str(ad.get("adset_id") or "")
        eff = str(ad.get("effective_status") or ad.get("status") or "").upper()
        cr = creatives.get(str(ad.get("creative_id") or "")) or creatives.get(adid) or {}

        # C. Delivery issues
        if eff in ("DISAPPROVED", "WITH_ISSUES", "PENDING_REVIEW"):
            add_finding(
                "red" if eff == "DISAPPROVED" else "flag",
                "Delivery",
                "ad",
                adid,
                adname,
                f"Ad delivery issue ({eff.replace('_', ' ').title()})",
                f"effective_status={eff}",
                "Inspect policy reason in Ads Manager, fix or replace creative, and resubmit.",
            )
        elif eff == "ACTIVE" and recent_impr and recent_impr.get(adid, 0.0) <= 0:
            created = _parse_iso_dt(ad.get("created_time"))
            if created is None or (now_utc - created).total_seconds() >= 72 * 3600:
                add_finding(
                    "minor",
                    "Delivery",
                    "ad",
                    adid,
                    adname,
                    "Active ad has zero impressions in the last 3 days",
                    "impressions_3d=0",
                    "Confirm if Meta chose not to serve it or pause to keep ad set clean.",
                )

        # B. Duplicate post IDs / split social proof inside ad set
        story_id = str(cr.get("effective_object_story_id") or "").strip()
        if story_id:
            story_by_adset[asid][story_id] += 1

        # D. Advantage+ creative enhancements ON
        adv_on = cr.get("advantage_plus_creative_on")
        if rules.get("creative_enhancements_off", True) and str(adv_on).strip().lower() in ("true", "1", "yes"):
            add_finding(
                "flag",
                "Settings",
                "ad",
                adid,
                adname,
                "Advantage+ creative enhancements are ON (House Rules require OFF)",
                f"advantage_plus_creative_on={adv_on}",
                "Turn off Advantage+ creative enhancements manually in Ads Manager for this ad.",
                meta_default=True,
            )

        # A. Destination URL & UTMs
        dest = str(cr.get("destination_url") or "").strip()
        url_tags = str(cr.get("url_tags") or "").strip()
        if not dest:
            add_finding(
                "flag",
                "Destination & Stock",
                "ad",
                adid,
                adname,
                "Missing destination URL on active ad",
                "destination_url is empty in creative metadata.",
                "Verify the ad links to the intended product or collection page.",
            )
        else:
            parsed = urllib.parse.urlparse(dest)
            host = (parsed.netloc or "").lower().lstrip("www.")
            path_clean = (parsed.path or "/").rstrip("/")
            if parsed.scheme.lower() == "http":
                add_finding(
                    "flag",
                    "Destination & Stock",
                    "ad",
                    adid,
                    adname,
                    "Insecure HTTP landing URL (should be HTTPS)",
                    f"destination_url={dest[:100]}",
                    "Update the destination URL to https:// to avoid redirect latency and browser security warnings.",
                )
            if allowed_domains and host and not any(host == d or host.endswith("." + d) for d in allowed_domains):
                add_finding(
                    "red",
                    "Destination & Stock",
                    "ad",
                    adid,
                    adname,
                    "Landing URL domain does not match House Rules markets",
                    f"url={dest[:100]} (host={host}, allowed={', '.join(sorted(allowed_domains))})",
                    "Fix the destination URL to point to the correct market storefront.",
                )
            if path_clean in ("", "/"):
                add_finding(
                    "flag",
                    "Destination & Stock",
                    "ad",
                    adid,
                    adname,
                    "Ad sends traffic directly to the homepage",
                    f"destination_url={dest[:100]}",
                    "Route traffic to a specific product or collection landing page matching the ad.",
                )
            # UTMs check
            qparams = urllib.parse.parse_qs(parsed.query)
            has_utm = bool("utm_source" in qparams or "utm_source=" in url_tags.lower())
            if not has_utm:
                add_finding(
                    "flag",
                    "Destination & Stock",
                    "ad",
                    adid,
                    adname,
                    "Missing UTM tracking parameters",
                    "Neither destination_url nor url_tags contains utm_source.",
                    "Apply standard UTM template with dynamic {{ad.id}} and {{campaign.name}} tags.",
                )
            else:
                utm_sig = url_tags or parsed.query
                if "{{ad.id}}" not in utm_sig and "{{ad.name}}" not in utm_sig and utm_sig:
                    utm_sig_to_ads[utm_sig].append(adname)

            if dest not in seen_urls:
                seen_urls.add(dest)
                unique_urls.append(dest)
            url_to_ads[dest].append({"ad_id": adid, "ad_name": adname})

        # E. Copy checks
        ptext = str(cr.get("primary_text") or "").strip()
        headline = str(cr.get("headline") or "").strip()
        combined = f"{adname} {headline} {ptext}"

        for tok in PLACEHOLDER_TOKENS:
            if re.search(rf"\b{tok}\b", f"{adname} {headline}", re.IGNORECASE):
                add_finding(
                    "minor",
                    "Copy",
                    "ad",
                    adid,
                    adname,
                    f"Placeholder text '{tok}' in live ad name or headline",
                    f"headline='{headline[:60]}'",
                    "Clean up ad name and headline before scaling.",
                )
                break

        for ev_name, end_iso in expired_promos:
            if len(ev_name) >= 5 and ev_name.lower() in combined.lower():
                add_finding(
                    "red",
                    "Copy",
                    "ad",
                    adid,
                    adname,
                    f"Expired promo copy still live ({ev_name})",
                    f"Sale '{ev_name}' ended on {end_iso}, but live ad copy still references it.",
                    "Pause the ad or update copy immediately so customers do not see an expired offer.",
                )
                break

        if ptext and len(ptext) >= 40 and dest:
            norm_dest = (urllib.parse.urlparse(dest).path or "/").rstrip("/").lower()
            copy_to_urls[ptext[:140]].add(norm_dest)

    # Duplicate static UTMs copied across ads
    for sig, ad_list in utm_sig_to_ads.items():
        if len(ad_list) >= 3:
            add_finding(
                "minor",
                "Destination & Stock",
                "ad",
                "utm-dup",
                ad_list[0],
                f"Static UTM string copied across {len(ad_list)} active ads",
                f"utm='{sig[:90]}' shared by {', '.join(ad_list[:3])}",
                "Use dynamic Meta parameters ({{ad.id}}, {{adset.name}}) so attribution is never blended.",
            )

    # Duplicate ad copy pasted across 3+ different product paths
    for snippet, paths in copy_to_urls.items():
        if len(paths) >= 3:
            add_finding(
                "minor",
                "Copy",
                "creative",
                "copy-reuse",
                snippet[:55] + "...",
                f"Identical primary text pasted across {len(paths)} different landing pages",
                f"Paths: {', '.join(sorted(paths)[:4])}",
                "Verify copy matches the specific product on every destination page.",
            )

    # Duplicate post IDs inside the same ad set
    for asid, cnts in story_by_adset.items():
        for sid, count in cnts.items():
            if count > 1:
                add_finding(
                    "flag",
                    "Structure",
                    "adset",
                    asid,
                    f"Ad set {asid}",
                    f"Duplicate ads ({count}x) sharing the same creative inside one ad set",
                    f"effective_object_story_id={sid} appears {count} times in ad set {asid}.",
                    "Remove duplicate ads inside the ad set to stop self-competition.",
                )

    # ---- Section A: Stock, Size Curve & Cached/Live Landing Page Checks ----
    stock_rows, page_checks = _read_stock_summary(root)
    size_breaks = _detect_size_curve_breaks(
        stock_rows,
        min_missing=int(rules.get("broken_size_curve_missing_min") or 2),
    )
    for sb in size_breaks[:10]:
        add_finding(
            "red" if sb["fully_oos"] else "flag",
            "Destination & Stock",
            "product",
            sb["product_stem"],
            sb["name"],
            "Product completely out of stock" if sb["fully_oos"] else "Broken size curve on active SKU family",
            f"Out of stock sizes: {', '.join(sb['oos_sizes'])} (in stock: {', '.join(sb['in_stock_sizes']) or 'none'}).",
            "Pause paid traffic to this product until core sizes are restocked.",
        )

    # Cached page checks from outputs/stock/page_checks.json
    pages_checked = 0
    cached_map = page_checks.get("urls") if isinstance(page_checks.get("urls"), dict) else {}
    for u, info in list(cached_map.items()):
        if not isinstance(info, dict):
            continue
        pages_checked += 1
        if info.get("error") or str(info.get("status") or "").startswith(("4", "5")):
            add_finding(
                "red",
                "Destination & Stock",
                "landing_page",
                u,
                u[:70],
                "Landing page returned an error or 404",
                f"Cached page check reported: {info.get('error') or info.get('status')}",
                "Fix the broken URL or pause ads pointing to it immediately.",
            )
        elif info.get("out_of_stock") or info.get("available") is False:
            add_finding(
                "red",
                "Destination & Stock",
                "landing_page",
                u,
                u[:70],
                "Landing page product is Out of Stock",
                "Page stock scanner marked this PDP unavailable.",
                "Stop directing ad spend to this URL until stock returns.",
            )

    if live_url_check and unique_urls:
        probe_urls = unique_urls[:max_live_urls]
        for u in probe_urls:
            res = _probe_landing_url(u)
            pages_checked += 1
            linked = url_to_ads.get(u) or []
            ref_name = linked[0]["ad_name"] if linked else u[:60]
            if not res.get("ok"):
                add_finding(
                    "red",
                    "Destination & Stock",
                    "landing_page",
                    u,
                    ref_name,
                    f"Landing page broken ({res.get('error') or res.get('status')})",
                    f"Live check on {u[:90]} failed with {res.get('error') or res.get('status')}.",
                    "Fix the URL or pause ads pointing to this destination today.",
                )
            elif res.get("redirected_home"):
                add_finding(
                    "red",
                    "Destination & Stock",
                    "landing_page",
                    u,
                    ref_name,
                    "Landing URL redirects to the homepage",
                    f"{u[:70]} redirected to {res.get('final_url', '')[:70]}",
                    "Update destination URL to the live product page.",
                )
            if res.get("out_of_stock"):
                add_finding(
                    "red",
                    "Destination & Stock",
                    "landing_page",
                    u,
                    ref_name,
                    "Product on landing page is Out of Stock",
                    f"Live HTML/JSON-LD on {u[:90]} shows OutOfStock / Sold Out.",
                    "Pause ads sending paid traffic to this out-of-stock PDP.",
                )
            elif len(res.get("oos_sizes") or []) >= int(rules.get("broken_size_curve_missing_min") or 2):
                add_finding(
                    "flag",
                    "Destination & Stock",
                    "landing_page",
                    u,
                    ref_name,
                    f"Broken size curve on landing page ({', '.join(res['oos_sizes'])} unavailable)",
                    f"Unavailable sizes detected on {u[:90]}: {', '.join(res['oos_sizes'])}.",
                    "Review inventory before scaling spend on this product.",
                )
            if res.get("ok") and not res.get("has_pixel"):
                add_finding(
                    "flag",
                    "Destination & Stock",
                    "landing_page",
                    u,
                    ref_name,
                    "Meta Pixel script not detected in landing page HTML",
                    f"No fbq/facebook pixel reference detected on {u[:90]}.",
                    "Verify Meta Pixel / CAPI fires on PageView and ViewContent.",
                )
        if len(unique_urls) > max_live_urls:
            could_not_check.append({
                "area": "Remaining landing pages (live HTTP cap)",
                "entity_id": f"{len(unique_urls) - max_live_urls} URLs",
                "reason": f"Live URL probe checked {max_live_urls} of {len(unique_urls)} unique active landing URLs.",
            })
    elif unique_urls and not cached_map:
        could_not_check.append({
            "area": "Live HTTP 404, pixel & PDP stock probe",
            "entity_id": f"{len(unique_urls)} unique URLs",
            "reason": "Offline warehouse mode: click 'Run Live URL & Stock Check' to fetch PDPs for 404s, OOS, and size curves.",
        })

    if not stock_rows and not cached_map:
        could_not_check.append({
            "area": "SKU inventory & size-curve table",
            "entity_id": "inputs/stock.csv",
            "reason": "No local stock.csv synced; size-curve check requires inventory feed or live PDP probe.",
        })

    if red_flags:
        verdict_line = f"{len(red_flags)} Red Flag{'s' if len(red_flags) != 1 else ''} to fix today, {len(flags)} Flag{'s' if len(flags) != 1 else ''}, {len(minor)} minor."
    elif flags:
        verdict_line = f"Zero red flags. {len(flags)} setup flag{'s' if len(flags) != 1 else ''} to review this week."
    else:
        verdict_line = "Clean technical setup across all checked entities. Review Couldn't check below."

    return {
        "verdict_line": verdict_line,
        "could_not_check": could_not_check,
        "red_flags": red_flags,
        "flags": flags,
        "minor": minor,
        "counts": {
            "red_flags": len(red_flags),
            "flags": len(flags),
            "minor": len(minor),
            "could_not_check": len(could_not_check),
        },
        "coverage": {
            "campaigns": len(active_campaigns),
            "adsets": len(active_adsets),
            "ads": len(active_ads),
            "landing_pages": pages_checked if live_url_check or cached_map else len(unique_urls),
            "live_url_checked": bool(live_url_check),
        },
        "receipt": _make_receipt(
            acct,
            source="raw.meta_{campaigns,adsets,ads,creatives} + stock + sales_calendar",
            date_range=f"Live snapshot as of {acct['latest_date']}",
            attribution_setting=rules.get("attribution_setting"),
            rows_read=len(active_campaigns) + len(active_adsets) + len(active_ads),
            rows_total=len(campaigns) + len(adsets) + len(ads),
            read_only=True,
        ),
    }


# ------------------------------------------------------------------ Job 2: Weekly Creative Read + Stress-Test


def run_weekly_creative_read(
    root: Path,
    *,
    scope: str = "all",
    target_cpa_override: float | None = None,
) -> dict[str, Any]:
    """Job 2: Weekly Creative Read with strict 72h protection, 4 buckets (max 5 each), and max 3 weekly actions."""
    root = Path(root)
    hr_pack = get_house_rules(root)
    rules = hr_pack["rules"]
    grace_hours = int(rules.get("new_ad_grace_hours") or 72)
    not_working_mult = _safe_float(rules.get("not_working_cpa_multiple"), 2.0)

    could_not_check: list[dict[str, Any]] = []
    ad_rows: list[dict[str, Any]] = []
    ad_meta: dict[str, dict[str, Any]] = {}
    creative_meta: dict[str, dict[str, Any]] = {}
    has_video_3s = False

    con = None
    try:
        if (root / "warehouse.duckdb").exists():
            con = _ro(root)
        acct = _account_context(root, con)
        anchor = date.fromisoformat(acct["latest_date"])
        d7_start = (anchor - timedelta(days=6)).isoformat()
        d14_start = (anchor - timedelta(days=13)).isoformat()
        d48h_start = (anchor - timedelta(days=1)).isoformat()
        p28_end = (anchor - timedelta(days=14)).isoformat()
        p28_start = (anchor - timedelta(days=41)).isoformat()

        if con is not None and _table_cols(con, "main", "meta_daily_insights"):
            cols = _table_cols(con, "main", "meta_daily_insights")
            has_video_3s = "video_3s_plays" in cols
            v3_expr = "sum(CASE WHEN date >= ? THEN coalesce(video_3s_plays, 0) ELSE 0 END)" if has_video_3s else "NULL"
            if not has_video_3s:
                could_not_check.append({
                    "area": "Video thumb-stop rate",
                    "entity_id": "meta_daily_insights.video_3s_plays",
                    "reason": "Video view plays column is unavailable in warehouse; shown as Not available.",
                })
            # Also explicitly note 2-second vs 3-second definition
            video_label = "3s video plays / impressions (Meta 2s continuous view column not in API snapshot)" if has_video_3s else "Not available"

            sql = f"""
                SELECT
                    entity_id AS ad_id,
                    max(entity_name) AS ad_name,
                    max(campaign_id) AS campaign_id,
                    min(CASE WHEN coalesce(spend, 0) > 0 THEN date ELSE NULL END) AS first_spend_date,
                    max(date) AS last_date,
                    sum(CASE WHEN date >= ? THEN coalesce(spend, 0) ELSE 0 END) AS spend_7d,
                    sum(CASE WHEN date >= ? THEN coalesce(spend, 0) ELSE 0 END) AS spend_14d,
                    sum(CASE WHEN date BETWEEN ? AND ? THEN coalesce(spend, 0) ELSE 0 END) AS spend_p28,
                    sum(CASE WHEN date >= ? THEN coalesce(spend, 0) ELSE 0 END) AS spend_48h,
                    sum(CASE WHEN date >= ? THEN coalesce(purchases, 0) ELSE 0 END) AS conv_7d,
                    sum(CASE WHEN date >= ? THEN coalesce(purchases, 0) ELSE 0 END) AS conv_14d,
                    sum(CASE WHEN date BETWEEN ? AND ? THEN coalesce(purchases, 0) ELSE 0 END) AS conv_p28,
                    sum(CASE WHEN date >= ? THEN coalesce(purchase_value, 0) ELSE 0 END) AS rev_7d,
                    sum(CASE WHEN date >= ? THEN coalesce(impressions, 0) ELSE 0 END) AS impr_7d,
                    sum(CASE WHEN date >= ? THEN coalesce(link_clicks, 0) ELSE 0 END) AS clicks_7d,
                    {v3_expr} AS video_views_7d
                FROM main.meta_daily_insights
                WHERE level = 'ad' AND date >= ?
                GROUP BY entity_id
                HAVING sum(coalesce(spend, 0)) > 0
                ORDER BY spend_7d DESC
            """
            params = [
                d7_start, d14_start, p28_start, p28_end, d48h_start,
                d7_start, d14_start, p28_start, p28_end,
                d7_start, d7_start, d7_start,
            ]
            if has_video_3s:
                params.append(d7_start)
            params.append(p28_start)
            ad_rows = _query_dicts(con, sql, params)

            if _table_cols(con, "raw", "meta_ads"):
                for r in _query_dicts(con, "SELECT ad_id, ad_name, campaign_name, status, effective_status, created_time FROM raw.meta_ads"):
                    ad_meta[str(r["ad_id"])] = r
            if _table_cols(con, "main", "meta_creatives"):
                for r in _query_dicts(con, "SELECT ad_id, format, primary_text, headline, campaign_name FROM main.meta_creatives"):
                    creative_meta[str(r["ad_id"])] = r
        else:
            video_label = "Not available"
            could_not_check.append({
                "area": "Ad-level daily performance",
                "entity_id": "main.meta_daily_insights",
                "reason": "No ad-level daily insights available in warehouse.",
            })
    finally:
        if con is not None:
            con.close()

    # Optional scope filter (prospecting only excludes RTG/retarget/warm)
    if scope == "prospecting":
        filtered = []
        for r in ad_rows:
            cid_name = str(
                ad_meta.get(str(r["ad_id"]), {}).get("campaign_name")
                or creative_meta.get(str(r["ad_id"]), {}).get("campaign_name")
                or r.get("ad_name")
                or ""
            ).upper()
            if not any(k in cid_name for k in ("RTG", "RETARGET", "WARM", "BOF", "REMARKET")):
                filtered.append(r)
        ad_rows = filtered

    total_spend_7d = sum(_safe_float(r.get("spend_7d")) for r in ad_rows)
    total_conv_7d = sum(_safe_float(r.get("conv_7d")) for r in ad_rows)
    total_spend_p28 = sum(_safe_float(r.get("spend_p28")) for r in ad_rows)

    # Determine target CPA: override -> House Rules -> account baseline CPA
    target_cpa = _opt_float(target_cpa_override) or _opt_float(rules.get("target_cpa"))
    target_cpa_source = "House Rules"
    if target_cpa_override is not None:
        target_cpa_source = "Custom override"
    if target_cpa is None:
        if total_conv_7d > 0 and total_spend_7d > 0:
            target_cpa = round(total_spend_7d / total_conv_7d, 2)
            target_cpa_source = "Account 7d blended CPA (set exact target in House Rules)"
        else:
            target_cpa = 1000.0
            target_cpa_source = "Fallback placeholder (set target CPA in House Rules)"

    now_anchor = datetime.combine(anchor, datetime.max.time(), tzinfo=timezone.utc)
    table_rows: list[dict[str, Any]] = []
    too_new: list[dict[str, Any]] = []
    carrying: list[dict[str, Any]] = []
    fading: list[dict[str, Any]] = []
    not_working: list[dict[str, Any]] = []

    for r in ad_rows:
        adid = str(r["ad_id"])
        am = ad_meta.get(adid, {})
        cm = creative_meta.get(adid, {})
        ad_name = str(am.get("ad_name") or r.get("ad_name") or adid)
        launch_dt = _parse_iso_dt(am.get("created_time"))
        first_spend_str = str(r.get("first_spend_date") or "")[:10] or None
        first_spend_dt = _parse_iso_dt(first_spend_str)

        # Conservative age check: if EITHER launch_dt OR first_spend_dt is < grace_hours, protect it!
        ages = []
        if launch_dt is not None:
            ages.append(max(0.0, (now_anchor - launch_dt).total_seconds() / 3600.0))
        if first_spend_dt is not None:
            ages.append(max(0.0, (now_anchor - first_spend_dt).total_seconds() / 3600.0))
        hours_live = round(min(ages), 1) if ages else 168.0

        sp7 = _safe_float(r.get("spend_7d"))
        sp14 = _safe_float(r.get("spend_14d"))
        sp28 = _safe_float(r.get("spend_p28"))
        sp48 = _safe_float(r.get("spend_48h"))
        c7 = _safe_float(r.get("conv_7d"))
        c14 = _safe_float(r.get("conv_14d"))
        c28 = _safe_float(r.get("conv_p28"))
        impr7 = _safe_float(r.get("impr_7d"))
        clicks7 = _safe_float(r.get("clicks_7d"))
        vv7 = _opt_float(r.get("video_views_7d")) if has_video_3s else None

        share_7d = (sp7 / total_spend_7d * 100.0) if total_spend_7d > 0 else 0.0
        share_p28 = (sp28 / total_spend_p28 * 100.0) if total_spend_p28 > 0 else 0.0
        cpa_7d = round(sp7 / c7, 2) if c7 > 0 else None
        cpa_14d = round(sp14 / c14, 2) if c14 > 0 else None
        cpa_p28 = round(sp28 / c28, 2) if c28 > 0 else None
        thumb_stop = round(vv7 / impr7 * 100.0, 2) if (vv7 is not None and impr7 > 0) else None
        outbound_ctr = round(clicks7 / impr7 * 100.0, 2) if impr7 > 0 else None
        recent_48h_share = round(sp48 / sp7 * 100.0, 1) if sp7 > 0 else 0.0

        row_obj = {
            "ad_id": adid,
            "ad_name": strip_em_dashes(ad_name),
            "campaign_name": strip_em_dashes(str(am.get("campaign_name") or cm.get("campaign_name") or "")),
            "format": str(cm.get("format") or "Unknown"),
            "launch_date": launch_dt.date().isoformat() if launch_dt else first_spend_str,
            "first_spend_date": first_spend_str,
            "hours_live": hours_live,
            "spend_7d": round(sp7, 2),
            "spend_14d": round(sp14, 2),
            "spend_prior_28d": round(sp28, 2),
            "spend_share_pct": round(share_7d, 1),
            "prior_spend_share_pct": round(share_p28, 1),
            "conversions_7d": int(round(c7)),
            "conversions_14d": int(round(c14)),
            "cpa_7d": cpa_7d,
            "cpa_14d": cpa_14d,
            "cpa_prior_28d": cpa_p28,
            "thumb_stop_pct": thumb_stop,
            "outbound_ctr_pct": outbound_ctr,
            "recent_48h_spend_pct": recent_48h_share,
            "bucket": "monitor",
        }
        table_rows.append(row_obj)

        # HARD 72-HOUR SHIELD: Never classify an ad < grace_hours as Not Working!
        if hours_live < grace_hours:
            row_obj["bucket"] = "too_new"
            too_new.append({
                **row_obj,
                "reason": f"Live for {hours_live:.0f}h (< {grace_hours}h shield). Protected from early kill.",
            })
            continue

        # Bucket 1: Carrying (real spend + conversion volume + CPA <= target)
        if sp7 > 0 and c7 >= 2 and cpa_7d is not None and cpa_7d <= target_cpa * 1.05:
            # Check if it's actually fading despite still being below target
            share_dropped = share_p28 >= 4.0 and share_7d <= share_p28 * 0.72
            cpa_creeping = cpa_p28 is not None and cpa_7d >= cpa_p28 * 1.18
            if share_dropped or cpa_creeping:
                row_obj["bucket"] = "fading"
                fading.append({
                    **row_obj,
                    "still_below_target": True,
                    "signal": (
                        f"Spend share fell {share_p28:.1f}% -> {share_7d:.1f}%"
                        if share_dropped
                        else f"CPA crept {cpa_p28:.0f} -> {cpa_7d:.0f} (still below target)"
                    ),
                    "recommendation": "Keep running (still profitable) and produce 2-3 fresh variants under this concept.",
                })
            else:
                row_obj["bucket"] = "carrying"
                carrying.append({
                    **row_obj,
                    "signal": f"{share_7d:.1f}% of 7d spend, {int(round(c7))} conv at {cpa_7d:.0f} CPA.",
                })
            continue

        # Bucket 2: Fading (spent meaningfully prior 28d or 14d, share dropping or CPA creeping up)
        if sp28 >= target_cpa * 2.0 and (
            (share_p28 >= 3.0 and share_7d < share_p28 * 0.75)
            or (cpa_p28 is not None and cpa_7d is not None and cpa_7d > cpa_p28 * 1.15)
        ):
            still_ok = bool(cpa_7d is not None and cpa_7d <= target_cpa)
            row_obj["bucket"] = "fading"
            fading.append({
                **row_obj,
                "still_below_target": still_ok,
                "signal": (
                    f"Prior 28d share {share_p28:.1f}% -> 7d {share_7d:.1f}%"
                    + (f"; CPA {cpa_p28:.0f} -> {cpa_7d:.0f}" if (cpa_p28 and cpa_7d) else "")
                ),
                "recommendation": (
                    "Keep live (still below target CPA) and brief fresh creative under this concept."
                    if still_ok
                    else "Refresh hook/edit or trim budget before CPA drifts further above target."
                ),
            })
            continue

        # Bucket 3: Not working (live >= 72h, spent >= 2x target CPA, never reached target)
        eval_spend = sp14 if sp14 > sp7 else sp7
        eval_conv = c14 if sp14 > sp7 else c7
        eval_cpa = (eval_spend / eval_conv) if eval_conv > 0 else None
        if eval_spend >= target_cpa * not_working_mult and (eval_cpa is None or eval_cpa > target_cpa * 1.15):
            # Pick concrete verdict based on thumb-stop & CTR
            if thumb_stop is not None and thumb_stop < 20.0:
                verdict = "new_hook"
                why = f"Low thumb-stop ({thumb_stop:.1f}%) across {int(round(eval_conv))} conversions."
            elif outbound_ctr is not None and outbound_ctr < 0.8:
                verdict = "rework_middle"
                why = f"Weak outbound CTR ({outbound_ctr:.2f}%) despite spend; body/CTA is not converting attention."
            elif recent_48h_share >= 65.0:
                verdict = "watch"
                why = f"{recent_48h_share:.0f}% of 7d spend happened in the last 48h; wait for attribution lag."
            else:
                verdict = "kill"
                why = f"Spent {eval_spend:.0f} ({eval_spend / target_cpa:.1f}x target CPA) with {int(round(eval_conv))} conversions."
            row_obj["bucket"] = "not_working"
            not_working.append({
                **row_obj,
                "verdict": verdict,
                "verdict_conversions": int(round(eval_conv)),
                "reason": why,
            })

    # Cap each bucket to max 5 ads (sorted by highest spend) to eliminate 20-page overwhelm
    carrying.sort(key=lambda x: x["spend_7d"], reverse=True)
    fading.sort(key=lambda x: x["spend_prior_28d"], reverse=True)
    not_working.sort(key=lambda x: x["spend_14d"], reverse=True)
    too_new.sort(key=lambda x: x["spend_7d"], reverse=True)

    carrying_top = carrying[:5]
    fading_top = fading[:5]
    not_working_top = not_working[:5]

    # Bucket 4: Gaps (from fading concepts + format/angle concentration)
    gaps: list[dict[str, Any]] = []
    if fading_top and not too_new:
        gaps.append({
            "gap": "Fatiguing winners with zero fresh tests launched in the last 72h",
            "evidence": f"{len(fading_top)} fading ad(s), led by '{fading_top[0]['ad_name']}', with 0 new ads ramping.",
            "basis": "Based on spend trajectory and ad launch dates.",
        })
    fmt_counts = Counter(r["format"] for r in table_rows if r["spend_7d"] > 0)
    if fmt_counts:
        top_fmt, top_cnt = fmt_counts.most_common(1)[0]
        total_active_fmt = sum(fmt_counts.values())
        if total_active_fmt >= 4 and top_cnt / total_active_fmt >= 0.75:
            gaps.append({
                "gap": f"Format concentration: {int(top_cnt / total_active_fmt * 100)}% of active ads are {top_fmt}",
                "evidence": f"{top_cnt} of {total_active_fmt} spending ads use {top_fmt}.",
                "basis": "Judged from creative format metadata only.",
            })
    if carrying_top and carrying_top[0]["spend_share_pct"] >= 45.0:
        gaps.append({
            "gap": f"Single-ad dependency: top ad carries {carrying_top[0]['spend_share_pct']:.0f}% of 7d spend",
            "evidence": f"'{carrying_top[0]['ad_name']}' absorbs {carrying_top[0]['spend_share_pct']:.1f}% of spend.",
            "basis": "Judged from ad-level spend share.",
        })
    if not gaps:
        gaps.append({
            "gap": "Run Concept Sorter to verify angle, persona, and offer diversity",
            "evidence": "Ad names and copy alone cannot confirm visual hook variety across video ads.",
            "basis": "Judged from names and copy only.",
        })

    # Step 4: Strictly MAX 3 priority actions for this week
    top_actions: list[dict[str, Any]] = []
    kill_candidates = [x for x in not_working_top if x["verdict"] == "kill"]
    if kill_candidates:
        wasted = sum(x["spend_7d"] for x in kill_candidates[:3])
        top_actions.append({
            "priority": 1,
            "title": f"Cut or rework {len(kill_candidates[:3])} non-working ad(s) after stress-testing",
            "impact": f"Reclaims ~{wasted:,.0f} {acct['currency']}/wk in wasted spend",
            "target_entities": [x["ad_name"] for x in kill_candidates[:3]],
        })
    if fading_top:
        top_actions.append({
            "priority": len(top_actions) + 1,
            "title": f"Produce 3 fresh variants under fading winner '{fading_top[0]['ad_name'][:42]}'",
            "impact": "Protects account volume before top concept fatigues further",
            "target_entities": [x["ad_name"] for x in fading_top[:2]],
        })
    if carrying_top:
        top_actions.append({
            "priority": len(top_actions) + 1,
            "title": f"Protect & feed budget toward '{carrying_top[0]['ad_name'][:42]}'",
            "impact": f"Carrying {carrying_top[0]['spend_share_pct']:.0f}% of spend below target CPA",
            "target_entities": [x["ad_name"] for x in carrying_top[:2]],
        })
    if len(top_actions) < 3 and too_new:
        top_actions.append({
            "priority": len(top_actions) + 1,
            "title": f"Leave {len(too_new)} new ad(s) untouched until they clear the {grace_hours}h shield",
            "impact": "Prevents premature kills during initial attribution ramp",
            "target_entities": [x["ad_name"] for x in too_new[:3]],
        })
    top_actions = top_actions[:3]

    return {
        "scope": scope,
        "target_cpa": target_cpa,
        "target_cpa_source": target_cpa_source,
        "grace_hours": grace_hours,
        "video_metric_label": video_label,
        "top_actions": top_actions,
        "buckets": {
            "carrying": carrying_top,
            "fading": fading_top,
            "not_working": not_working_top,
            "too_new": too_new[:8],
            "gaps": gaps[:5],
        },
        "totals": {
            "ads_evaluated": len(table_rows),
            "carrying": len(carrying),
            "fading": len(fading),
            "not_working": len(not_working),
            "too_new": len(too_new),
            "spend_7d": round(total_spend_7d, 2),
        },
        "table": table_rows[:40],
        "could_not_check": could_not_check,
        "receipt": _make_receipt(
            acct,
            source="main.meta_daily_insights (7d, 14d, prior 28d) + raw.meta_ads",
            date_range=f"{d7_start} to {acct['latest_date']} (vs prior 28d: {p28_start} to {p28_end})",
            attribution_setting=rules.get("attribution_setting"),
            rows_read=min(len(table_rows), 40),
            rows_total=len(table_rows),
            read_only=True,
        ),
    }


def stress_test_creative_read(
    root: Path,
    *,
    scope: str = "all",
    target_cpa_override: float | None = None,
) -> dict[str, Any]:
    """One-click Stress-Test prompt: challenges every 'Not working' and 'Fading' verdict for attribution lag & sample size."""
    read = run_weekly_creative_read(root, scope=scope, target_cpa_override=target_cpa_override)
    target_cpa = _safe_float(read.get("target_cpa"), 1000.0)
    grace_hours = int(read.get("grace_hours") or 72)

    results: list[dict[str, Any]] = []
    flipped_count = 0

    for item in read["buckets"]["not_working"]:
        orig = item.get("verdict", "kill")
        new_verdict = orig
        flip_reason = ""
        if item["hours_live"] < grace_hours:
            new_verdict = "too_new"
            flip_reason = f"Only live {item['hours_live']:.0f}h (< {grace_hours}h shield)."
        elif item["recent_48h_spend_pct"] >= 55.0 and orig != "watch":
            new_verdict = "watch"
            flip_reason = f"{item['recent_48h_spend_pct']:.0f}% of 7d spend ran in the last 48h; attribution lag likely explains high CPA."
        elif item["conversions_14d"] > 0 and item["cpa_14d"] is not None and item["cpa_14d"] <= target_cpa * 1.15 and orig == "kill":
            new_verdict = "watch"
            flip_reason = f"14-day CPA ({item['cpa_14d']:.0f}) is still near target ({target_cpa:.0f}); do not hard-kill."
        elif item["conversions_7d"] <= 1 and item["spend_7d"] < target_cpa * 2.5 and orig == "kill":
            new_verdict = "watch"
            flip_reason = f"Verdict rested on {item['conversions_7d']} conversion(s) with < 2.5x target CPA spend in 7d."

        flipped = new_verdict != orig
        if flipped:
            flipped_count += 1
        results.append({
            "ad_id": item["ad_id"],
            "ad_name": item["ad_name"],
            "bucket": "not_working",
            "launch_date": item["launch_date"],
            "first_spend_date": item["first_spend_date"],
            "hours_live": item["hours_live"],
            "conversions": item["verdict_conversions"],
            "recent_48h_spend_pct": item["recent_48h_spend_pct"],
            "original_verdict": orig,
            "final_verdict": new_verdict,
            "flipped": flipped,
            "reason": flip_reason or "Verdict survived attribution-lag, age, and spend-depth checks.",
        })

    for item in read["buckets"]["fading"]:
        orig = "refresh_and_keep" if item.get("still_below_target") else "trim_or_refresh"
        new_verdict = orig
        flip_reason = ""
        if item.get("still_below_target"):
            new_verdict = "keep_and_brief_variants"
            flip_reason = "CPA is still below target; keep live while launching fresh variants under this concept."
        elif item["recent_48h_spend_pct"] >= 60.0:
            new_verdict = "watch"
            flip_reason = f"{item['recent_48h_spend_pct']:.0f}% of 7d spend is within 48h; wait for delayed conversions before cutting."
        elif item["conversions_7d"] < 3:
            new_verdict = "watch"
            flip_reason = f"Only {item['conversions_7d']} conversions in 7d; sample size is too thin to confirm real fatigue."
        flipped = new_verdict not in (orig, "keep_and_brief_variants")
        if flipped:
            flipped_count += 1
        results.append({
            "ad_id": item["ad_id"],
            "ad_name": item["ad_name"],
            "bucket": "fading",
            "launch_date": item["launch_date"],
            "first_spend_date": item["first_spend_date"],
            "hours_live": item["hours_live"],
            "conversions": item["conversions_7d"],
            "recent_48h_spend_pct": item["recent_48h_spend_pct"],
            "original_verdict": orig,
            "final_verdict": new_verdict,
            "flipped": flipped,
            "reason": flip_reason or (
                "Still below target CPA: keep running and feed new creative under this concept."
                if item.get("still_below_target")
                else "Fading signal survived attribution-lag check."
            ),
        })

    return {
        "checked": len(results),
        "flipped": flipped_count,
        "survived": len(results) - flipped_count,
        "summary": (
            f"Stress-test checked {len(results)} verdict(s): {flipped_count} flipped after attribution-lag/sample checks, "
            f"{len(results) - flipped_count} survived."
        ),
        "results": results,
        "receipt": read["receipt"],
    }


# ------------------------------------------------------------------ Job 3: Concept Sorter & Spend-Share Trends


def _infer_concept_from_text(
    ad_name: str,
    primary_text: str,
    headline: str,
    elements: dict[str, Any] | None,
) -> tuple[str, str, str, str]:
    """Return (persona, angle, offer, evidence_mode). Never guesses when evidence is absent."""
    el = elements or {}
    if el.get("el_angle") or el.get("el_offer_type") or el.get("el_occasion"):
        persona = str(el.get("el_talent") or el.get("el_occasion") or "Broad shopper").replace("_", " ").strip().title()
        angle = str(el.get("el_angle") or el.get("el_hook_type") or "Product showcase").replace("_", " ").strip().title()
        offer = str(el.get("el_offer_type") or ("Price shown" if el.get("el_price_shown") else "Core offer")).replace("_", " ").strip().title()
        return persona, angle, offer, "visual_tags"

    blob = f"{ad_name} {headline} {primary_text}".strip()
    low = blob.lower()
    if len(blob) < 8:
        return "Unsure", "Unsure", "Unsure", "unsure"

    # Extract offer conservatively from explicit copy/name cues
    offer = "Core product offer"
    pct = re.search(r"(\d{1,2}%\s*off|flat\s*\d+%)", low)
    if pct:
        offer = pct.group(1).upper()
    elif any(k in low for k in ("free gift", "free shipping", "bogo", "buy 1", "bundle", "combo")):
        offer = "Bundle / Freebie offer"
    elif any(k in low for k in ("sale", "festive", "bfcm", "clearance")):
        offer = "Seasonal promo"

    # Extract angle conservatively
    angle = "Unsure"
    angle_rules = [
        ("Founder / Brand Story", ("founder", "story", "craft", "handmade", "artisan", "why we")),
        ("Social Proof / Review", ("review", "customer", "loved by", "testimonial", "5 star", "rated")),
        ("Gift / Occasion", ("gift", "wedding", "anniversary", "birthday", "festive", "diwali", "bridal")),
        ("Problem / Solution", ("problem", "tired of", "stop ", "finally", "never ", "without ")),
        ("Comparison / Us vs Them", ("vs ", "unlike", "compared", "switch to")),
        ("Styling / How-To", ("how to", "style ", "wear ", "lookbook", "outfit")),
        ("Bestseller / Hero Product", ("bestseller", "best seller", "most loved", "trending", "new drop", "launch")),
    ]
    for label, kws in angle_rules:
        if any(k in low for k in kws):
            angle = label
            break

    # Extract persona conservatively
    persona = "Core Buyer"
    persona_rules = [
        ("Gift Buyer", ("gift", "for her", "for him", "mom", "wife", "husband", "anniversary")),
        ("Bridal / Festive Shopper", ("bridal", "wedding", "sangeet", "festive", "occasion")),
        ("Everyday Wearer", ("daily", "everyday", "office", "workwear", "minimal", "comfort")),
        ("Value / Deal Seeker", ("save", "% off", "sale", "deal", "under ", "budget")),
    ]
    for label, kws in persona_rules:
        if any(k in low for k in kws):
            persona = label
            break

    if angle == "Unsure" and not primary_text and not headline:
        return "Unsure", "Unsure", "Unsure", "unsure"
    if angle == "Unsure":
        # Fall back to first meaningful naming segment if structured with _ or |
        parts = [p.strip() for p in re.split(r"[_|\-/]+", ad_name) if len(p.strip()) >= 3]
        if len(parts) >= 2:
            angle = parts[1][:28].title()
        else:
            return persona, "Unsure", offer, "unsure"

    return persona, angle, offer, "copy_and_name"


def run_concept_sort(root: Path, *, days: int = 28) -> dict[str, Any]:
    """Job 3: Sort ads into true concepts (Persona + Angle + Offer) with spend-share trends over time."""
    root = Path(root)
    days = max(7, min(365, int(days)))
    could_not_check: list[dict[str, Any]] = []
    ad_spend_rows: list[dict[str, Any]] = []
    monthly_rows: list[dict[str, Any]] = []
    creatives: dict[str, dict[str, Any]] = {}
    elements: dict[str, dict[str, Any]] = {}

    con = None
    try:
        if (root / "warehouse.duckdb").exists():
            con = _ro(root)
        acct = _account_context(root, con)
        anchor = date.fromisoformat(acct["latest_date"])
        start_d = (anchor - timedelta(days=days - 1)).isoformat()
        trend_start = (anchor - timedelta(days=max(days, 89))).isoformat()
        recent_14 = (anchor - timedelta(days=13)).isoformat()

        if con is not None and _table_cols(con, "main", "meta_daily_insights"):
            ad_spend_rows = _query_dicts(
                con,
                "SELECT entity_id AS ad_id, max(entity_name) AS ad_name, "
                "min(date) AS first_date, sum(coalesce(spend, 0)) AS spend, "
                "sum(coalesce(purchases, 0)) AS purchases, sum(coalesce(purchase_value, 0)) AS revenue "
                "FROM main.meta_daily_insights WHERE level = 'ad' AND date >= ? "
                "GROUP BY entity_id HAVING sum(coalesce(spend, 0)) > 0",
                [start_d],
            )
            monthly_rows = _query_dicts(
                con,
                "SELECT strftime(date, '%Y-%m') AS ym, entity_id AS ad_id, sum(coalesce(spend, 0)) AS spend "
                "FROM main.meta_daily_insights WHERE level = 'ad' AND date >= ? "
                "GROUP BY 1, 2 HAVING sum(coalesce(spend, 0)) > 0",
                [trend_start],
            )
            if _table_cols(con, "main", "meta_creatives"):
                for r in _query_dicts(con, "SELECT ad_id, format, primary_text, headline, destination_url FROM main.meta_creatives"):
                    creatives[str(r["ad_id"])] = r
            if _table_cols(con, "main", "ad_elements"):
                for r in _query_dicts(con, "SELECT * FROM main.ad_elements"):
                    elements[str(r["ad_id"])] = r
            else:
                could_not_check.append({
                    "area": "Video frame & visual element tags",
                    "entity_id": "main.ad_elements",
                    "reason": "No visual/video tag table synced; concepts are grouped from copy and ad names only.",
                })
        else:
            could_not_check.append({
                "area": "Ad spend history",
                "entity_id": "main.meta_daily_insights",
                "reason": "No ad-level insights present in warehouse.",
            })
    finally:
        if con is not None:
            con.close()

    total_spend = sum(_safe_float(r.get("spend")) for r in ad_spend_rows)
    concepts_acc: dict[str, dict[str, Any]] = {}
    ad_to_concept: dict[str, str] = {}
    unsure_ads: list[dict[str, Any]] = []

    for r in ad_spend_rows:
        adid = str(r["ad_id"])
        ad_name = str(r.get("ad_name") or adid)
        cr = creatives.get(adid, {})
        el = elements.get(adid)
        persona, angle, offer, mode = _infer_concept_from_text(
            ad_name,
            str(cr.get("primary_text") or ""),
            str(cr.get("headline") or ""),
            el,
        )
        one_line = f"{persona} · {angle} · {offer}"
        key = one_line.lower()
        ad_to_concept[adid] = key

        if mode == "unsure":
            unsure_ads.append({
                "ad_id": adid,
                "ad_name": strip_em_dashes(ad_name),
                "spend": round(_safe_float(r.get("spend")), 2),
                "reason": "Ad name and copy did not clearly identify angle/offer; watch creative before tagging.",
            })

        bucket = concepts_acc.setdefault(key, {
            "one_line": one_line,
            "persona": persona,
            "angle": angle,
            "offer": offer,
            "ad_count": 0,
            "spend": 0.0,
            "purchases": 0.0,
            "revenue": 0.0,
            "formats": Counter(),
            "evidence_modes": Counter(),
            "fresh_creative_14d": 0,
            "sample_ads": [],
        })
        bucket["ad_count"] += 1
        bucket["spend"] += _safe_float(r.get("spend"))
        bucket["purchases"] += _safe_float(r.get("purchases"))
        bucket["revenue"] += _safe_float(r.get("revenue"))
        bucket["formats"][str(cr.get("format") or "Unknown")] += 1
        bucket["evidence_modes"][mode] += 1
        if str(r.get("first_date") or "")[:10] >= recent_14:
            bucket["fresh_creative_14d"] += 1
        if len(bucket["sample_ads"]) < 4:
            bucket["sample_ads"].append({"ad_id": adid, "ad_name": strip_em_dashes(ad_name)})

    # Build monthly spend-share trend per concept
    months = sorted({str(r["ym"]) for r in monthly_rows if r.get("ym")})
    month_totals: dict[str, float] = defaultdict(float)
    concept_month: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in monthly_rows:
        ym = str(r["ym"])
        sp = _safe_float(r.get("spend"))
        month_totals[ym] += sp
        ckey = ad_to_concept.get(str(r["ad_id"]))
        if ckey:
            concept_month[ckey][ym] += sp

    concepts_list: list[dict[str, Any]] = []
    sorted_keys = sorted(concepts_acc.keys(), key=lambda k: concepts_acc[k]["spend"], reverse=True)
    for idx, k in enumerate(sorted_keys, start=1):
        b = concepts_acc[k]
        share = round((b["spend"] / total_spend * 100.0) if total_spend > 0 else 0.0, 1)
        roas = round(b["revenue"] / b["spend"], 2) if b["spend"] > 0 else 0.0
        cpa = round(b["spend"] / b["purchases"], 2) if b["purchases"] > 0 else None

        series = []
        peak_m = None
        peak_share = -1.0
        for ym in months:
            ms = round((concept_month[k].get(ym, 0.0) / month_totals[ym] * 100.0) if month_totals[ym] > 0 else 0.0, 1)
            series.append({"period": ym, "share_pct": ms})
            if ms > peak_share:
                peak_share = ms
                peak_m = ym

        status = "stable"
        if len(series) >= 2:
            delta = series[-1]["share_pct"] - series[-2]["share_pct"]
            if delta >= 4.0:
                status = "rising"
            elif delta <= -4.0:
                status = "fatigued" if b["fresh_creative_14d"] == 0 else "declining"

        dominant_mode = b["evidence_modes"].most_common(1)[0][0] if b["evidence_modes"] else "copy_and_name"
        concepts_list.append({
            "concept_id": f"C{idx:02d}",
            "one_line": b["one_line"],
            "persona": b["persona"],
            "angle": b["angle"],
            "offer": b["offer"],
            "ad_count": b["ad_count"],
            "spend": round(b["spend"], 2),
            "spend_share_pct": share,
            "purchases": int(round(b["purchases"])),
            "roas": roas,
            "cpa": cpa,
            "format_mix": dict(b["formats"]),
            "evidence_mode": dominant_mode,
            "status": status,
            "peak_period": peak_m,
            "fresh_creative_14d": b["fresh_creative_14d"],
            "series": series,
            "sample_ads": b["sample_ads"],
        })

    top_share = concepts_list[0]["spend_share_pct"] if concepts_list else 0.0
    present_angles = {c["angle"] for c in concepts_list}
    present_offers = {c["offer"] for c in concepts_list}
    present_formats = {f for c in concepts_list for f in (c.get("format_mix") or [])}
    missing_angles = [
        a for a in ("Founder / Brand Story", "Social Proof / Review", "Problem / Solution", "Comparison / Us vs Them", "Gift / Occasion")
        if a not in present_angles
    ]
    missing_offers = [
        o for o in ("Bundle / Value Pack", "First-Order Offer", "Risk-Free Guarantee / Free Returns")
        if not any(o.split()[0].lower() in po.lower() for po in present_offers)
    ]
    missing_formats = [
        f for f in ("video", "static", "carousel")
        if f not in {pf.lower() for pf in present_formats}
    ]

    return {
        "days": days,
        "true_concept_count": len([c for c in concepts_list if c["evidence_mode"] != "unsure"]),
        "total_ads_sorted": len(ad_spend_rows),
        "top_concept_share_pct": top_share,
        "concentration_warning": top_share >= 45.0,
        "months": months,
        "concepts": concepts_list[:20],
        "unsure_ads": unsure_ads[:15],
        "missing_angles": missing_angles,
        "missing_dimensions": {
            "angles": missing_angles,
            "offers": missing_offers,
            "formats": missing_formats,
        },
        "saved_map_exists": (root / CONCEPT_MAP_REL).exists(),
        "could_not_check": could_not_check,
        "receipt": _make_receipt(
            acct,
            source="main.meta_daily_insights + meta_creatives + ad_elements",
            date_range=f"{start_d} to {acct['latest_date']}",
            rows_read=len(ad_spend_rows),
            rows_total=len(ad_spend_rows),
            read_only=True,
        ),
    }


def save_concept_map(root: Path, *, days: int = 28) -> dict[str, Any]:
    """Persist Concept Map into outputs/meta_ops/concept_map.json and brand_brain/concept-map.md."""
    root = Path(root)
    data = run_concept_sort(root, days=days)
    out_json = root / CONCEPT_MAP_REL
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(data, indent=2), encoding="utf-8")

    md_path = root / CONCEPT_MAP_MD_REL
    md_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Concept Map",
        "",
        f"Updated: {date.today().isoformat()} | Window: last {days} days | True concepts: {data['true_concept_count']}",
        "",
        "| ID | Concept | Ads | Spend Share | Status | Evidence |",
        "|---|---|---:|---:|---|---|",
    ]
    for c in data["concepts"]:
        lines.append(
            f"| {c['concept_id']} | {c['one_line']} | {c['ad_count']} | {c['spend_share_pct']:.1f}% | {c['status']} | {c['evidence_mode']} |"
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "saved": True,
        "json_path": str(CONCEPT_MAP_REL).replace("\\", "/"),
        "md_path": str(CONCEPT_MAP_MD_REL).replace("\\", "/"),
        "true_concept_count": data["true_concept_count"],
        "receipt": data["receipt"],
    }


# ------------------------------------------------------------------ Job 4: Hypothesis-Driven Drop Diagnosis


def _pct_delta(cur: float, prev: float) -> float | None:
    if prev <= 0:
        return None
    return round((cur - prev) / prev * 100.0, 1)


def run_drop_diagnosis(
    root: Path,
    *,
    mode: str = "guided",
    days: int = 7,
    hypotheses: list[str] | None = None,
) -> dict[str, Any]:
    """Job 4: Guided Revenue = Sessions x CVR x AOV decomposition + Strategist Hypothesis Killer."""
    root = Path(root)
    days = max(3, min(90, int(days)))
    could_not_check: list[dict[str, Any]] = []

    con = None
    try:
        if (root / "warehouse.duckdb").exists():
            con = _ro(root)
        acct = _account_context(root, con)
        anchor = date.fromisoformat(acct["latest_date"])
        cur_to = anchor
        cur_from = anchor - timedelta(days=days - 1)
        prev_to = cur_from - timedelta(days=1)
        prev_from = prev_to - timedelta(days=days - 1)
        yoy_from = cur_from - timedelta(days=364)
        yoy_to = cur_to - timedelta(days=364)

        def fetch_window(f_d: date, t_d: date) -> dict[str, float]:
            res = {
                "revenue": 0.0, "orders": 0.0, "discount": 0.0,
                "sessions": 0.0, "sessions_source": 0.0,
                "spend": 0.0, "impressions": 0.0, "clicks": 0.0, "lpv": 0.0, "atc": 0.0, "ic": 0.0,
            }
            if con is None:
                return res
            if _table_cols(con, "safe", "orders_daily"):
                r = _query_dicts(
                    con,
                    "SELECT sum(coalesce(revenue,0)) AS rev, sum(coalesce(orders,0)) AS ord, "
                    "sum(coalesce(discount,0)) AS disc FROM safe.orders_daily WHERE date BETWEEN ? AND ?",
                    [f_d.isoformat(), t_d.isoformat()],
                )
                if r:
                    res["revenue"] = _safe_float(r[0].get("rev"))
                    res["orders"] = _safe_float(r[0].get("ord"))
                    res["discount"] = _safe_float(r[0].get("disc"))
            if _table_cols(con, "ga4", "traffic_daily"):
                rg = _query_dicts(
                    con,
                    "SELECT sum(coalesce(sessions,0)) AS sess FROM ga4.traffic_daily WHERE date BETWEEN ? AND ?",
                    [f_d.isoformat(), t_d.isoformat()],
                )
                if rg and _safe_float(rg[0].get("sess")) > 0:
                    res["sessions"] = _safe_float(rg[0].get("sess"))
                    res["sessions_source"] = 1.0  # GA4
            if _table_cols(con, "main", "meta_daily_insights"):
                cols = _table_cols(con, "main", "meta_daily_insights")
                lpv_col = "sum(coalesce(landing_page_views,0))" if "landing_page_views" in cols else "sum(coalesce(link_clicks,0))"
                atc_col = "sum(coalesce(add_to_cart,0))" if "add_to_cart" in cols else "0"
                ic_col = "sum(coalesce(initiate_checkout,0))" if "initiate_checkout" in cols else "0"
                rm = _query_dicts(
                    con,
                    f"SELECT sum(coalesce(spend,0)) AS sp, sum(coalesce(impressions,0)) AS impr, "
                    f"sum(coalesce(link_clicks,0)) AS clk, {lpv_col} AS lpv, {atc_col} AS atc, {ic_col} AS ic, "
                    f"sum(coalesce(purchase_value,0)) AS pval, sum(coalesce(purchases,0)) AS pur "
                    f"FROM main.meta_daily_insights WHERE level='account' AND date BETWEEN ? AND ?",
                    [f_d.isoformat(), t_d.isoformat()],
                )
                if rm:
                    res["spend"] = _safe_float(rm[0].get("sp"))
                    res["impressions"] = _safe_float(rm[0].get("impr"))
                    res["clicks"] = _safe_float(rm[0].get("clk"))
                    res["lpv"] = _safe_float(rm[0].get("lpv"))
                    res["atc"] = _safe_float(rm[0].get("atc"))
                    res["ic"] = _safe_float(rm[0].get("ic"))
                    if res["revenue"] <= 0:
                        res["revenue"] = _safe_float(rm[0].get("pval"))
                    if res["orders"] <= 0:
                        res["orders"] = _safe_float(rm[0].get("pur"))
            if res["sessions"] <= 0:
                res["sessions"] = res["lpv"] if res["lpv"] > 0 else res["clicks"]
            return res

        cur = fetch_window(cur_from, cur_to)
        prev = fetch_window(prev_from, prev_to)
        yoy = fetch_window(yoy_from, yoy_to)

        sessions_label = "GA4 Sessions" if cur["sessions_source"] > 0 else "Meta Landing Page Views / Clicks (GA4 not connected)"
        if cur["sessions_source"] <= 0:
            could_not_check.append({
                "area": "Storewide organic & direct sessions (GA4)",
                "entity_id": "ga4.traffic_daily",
                "reason": "GA4 is not connected; using Meta traffic as sessions proxy.",
            })
        if yoy["revenue"] <= 0:
            could_not_check.append({
                "area": "Year-over-year seasonality comparison",
                "entity_id": f"{yoy_from.isoformat()}..{yoy_to.isoformat()}",
                "reason": "No warehouse data for the matching window 1 year earlier.",
            })
        could_not_check.append({
            "area": "Session recordings / checkout UI diffs (Microsoft Clarity)",
            "entity_id": "clarity",
            "reason": "Session replay integration is not connected; confirm recent site/cart changes manually.",
        })

        # Compute core formula pillars
        def pillars(w: dict[str, float]) -> dict[str, float]:
            rev = w["revenue"]
            sess = w["sessions"]
            ord_n = w["orders"]
            cvr = (ord_n / sess * 100.0) if sess > 0 else 0.0
            aov = (rev / ord_n) if ord_n > 0 else 0.0
            cpm = (w["spend"] / w["impressions"] * 1000.0) if w["impressions"] > 0 else 0.0
            cpc = (w["spend"] / w["clicks"]) if w["clicks"] > 0 else 0.0
            disc_rate = (w["discount"] / (rev + w["discount"]) * 100.0) if (rev + w["discount"]) > 0 else 0.0
            return {
                "revenue": round(rev, 2),
                "orders": round(ord_n, 1),
                "sessions": round(sess, 1),
                "cvr_pct": round(cvr, 2),
                "aov": round(aov, 2),
                "spend": round(w["spend"], 2),
                "cpm": round(cpm, 2),
                "cpc": round(cpc, 2),
                "discount_rate_pct": round(disc_rate, 1),
            }

        p_cur = pillars(cur)
        p_prev = pillars(prev)
        p_yoy = pillars(yoy) if yoy["revenue"] > 0 else None

        deltas = {
            "revenue_pct": _pct_delta(p_cur["revenue"], p_prev["revenue"]),
            "sessions_pct": _pct_delta(p_cur["sessions"], p_prev["sessions"]),
            "cvr_pct": _pct_delta(p_cur["cvr_pct"], p_prev["cvr_pct"]),
            "aov_pct": _pct_delta(p_cur["aov"], p_prev["aov"]),
            "spend_pct": _pct_delta(p_cur["spend"], p_prev["spend"]),
            "cpc_pct": _pct_delta(p_cur["cpc"], p_prev["cpc"]),
            "cpm_pct": _pct_delta(p_cur["cpm"], p_prev["cpm"]),
            "yoy_revenue_pct": _pct_delta(p_cur["revenue"], p_yoy["revenue"]) if p_yoy else None,
        }

        # Pick dominant moving lever
        lever_candidates = [
            ("sessions", abs(deltas["sessions_pct"] or 0.0), deltas["sessions_pct"] or 0.0),
            ("cvr", abs(deltas["cvr_pct"] or 0.0), deltas["cvr_pct"] or 0.0),
            ("aov", abs(deltas["aov_pct"] or 0.0), deltas["aov_pct"] or 0.0),
        ]
        lever_candidates.sort(key=lambda x: x[1], reverse=True)
        dominant_lever = lever_candidates[0][0]
        sample_noise = bool(p_cur["orders"] < 20 and p_prev["orders"] < 20)

        # Stock / size curve context for non-media hypotheses
        stock_rows, _ = _read_stock_summary(root)
        oos_skus = [s for s in stock_rows if s["on_hand"] <= 0]
        size_breaks = _detect_size_curve_breaks(stock_rows)

        # Sales calendar confounder check
        promo_diff = []
        if con is not None and _table_cols(con, "main", "sales_calendar"):
            promo_diff = _query_dicts(
                con,
                "SELECT event_name, start_date, end_date, discount_pct FROM main.sales_calendar "
                "WHERE end_date >= ? AND start_date <= ?",
                [prev_from.isoformat(), cur_to.isoformat()],
            )

        # 1-level drill-down under dominant lever
        drilldown: list[dict[str, Any]] = []
        if dominant_lever == "sessions":
            drilldown.append({"label": "Paid Spend", "current": p_cur["spend"], "prior": p_prev["spend"], "delta_pct": deltas["spend_pct"]})
            drilldown.append({"label": "Meta CPM", "current": p_cur["cpm"], "prior": p_prev["cpm"], "delta_pct": deltas["cpm_pct"]})
            drilldown.append({"label": "Meta CPC", "current": p_cur["cpc"], "prior": p_prev["cpc"], "delta_pct": deltas["cpc_pct"]})
        elif dominant_lever == "cvr":
            drilldown.append({"label": "Orders", "current": p_cur["orders"], "prior": p_prev["orders"], "delta_pct": _pct_delta(p_cur["orders"], p_prev["orders"])})
            drilldown.append({"label": "OOS SKUs in stock feed", "current": len(oos_skus), "prior": 0, "delta_pct": None})
            drilldown.append({"label": "Broken size curves", "current": len(size_breaks), "prior": 0, "delta_pct": None})
        else:
            drilldown.append({"label": "Average Order Value", "current": p_cur["aov"], "prior": p_prev["aov"], "delta_pct": deltas["aov_pct"]})
            drilldown.append({"label": "Discount Depth %", "current": p_cur["discount_rate_pct"], "prior": p_prev["discount_rate_pct"], "delta_pct": _pct_delta(p_cur["discount_rate_pct"], p_prev["discount_rate_pct"])})

        # Evaluate competing explanations (always includes at least 1 non-media cause)
        competing: list[dict[str, Any]] = []

        # 1. Media / CPC / Spend explanation
        cpc_up = (deltas["cpc_pct"] or 0.0) >= 10.0
        spend_down = (deltas["spend_pct"] or 0.0) <= -10.0
        competing.append({
            "explanation": "Paid traffic volume dropped (budget cut or rising CPCs)",
            "category": "media",
            "status": "survived" if (cpc_up or spend_down) else "killed",
            "confidence": "high" if (spend_down or cpc_up) else "medium",
            "evidence_for": f"Spend {deltas['spend_pct'] or 0:+.1f}%, CPC {deltas['cpc_pct'] or 0:+.1f}%, Sessions {deltas['sessions_pct'] or 0:+.1f}%.",
            "evidence_against": "Paid spend and CPC stayed flat or improved." if not (cpc_up or spend_down) else "Confirm whether organic traffic also moved.",
        })

        # 2. Non-media: Stock / Size Curve
        has_stock_issue = len(oos_skus) > 0 or len(size_breaks) > 0
        competing.append({
            "explanation": "Out-of-stock hero SKUs or broken size curves depressed conversion rate",
            "category": "non_media_stock",
            "status": "survived" if has_stock_issue else ("inconclusive" if not stock_rows else "killed"),
            "confidence": "medium" if has_stock_issue else "low",
            "evidence_for": (
                f"{len(oos_skus)} OOS SKU(s) and {len(size_breaks)} broken size curve(s) found in stock.csv."
                if has_stock_issue
                else "No local stock.csv loaded to confirm SKU/size availability." if not stock_rows else "All tracked SKUs have stock on hand."
            ),
            "evidence_against": "CVR did not drop." if (deltas["cvr_pct"] or 0.0) >= 0 else "Map OOS SKUs directly to top-spending landing pages to confirm impact.",
        })

        # 3. Non-media: Promo / Discount / Seasonality
        promo_shift = bool(promo_diff) or abs((p_cur["discount_rate_pct"] or 0) - (p_prev["discount_rate_pct"] or 0)) >= 2.0
        competing.append({
            "explanation": "Promo calendar rollover, discount depth shift, or YoY seasonality",
            "category": "non_media_promo",
            "status": "survived" if promo_shift else "killed",
            "confidence": "high" if promo_diff else "medium",
            "evidence_for": (
                f"Active/ended promo in window: {', '.join(str(x.get('event_name')) for x in promo_diff[:2])}; discount rate {p_prev['discount_rate_pct']:.1f}% -> {p_cur['discount_rate_pct']:.1f}%."
                if promo_shift
                else "No promo events overlapped the comparison window."
            ),
            "evidence_against": (
                f"YoY revenue delta is {deltas['yoy_revenue_pct']:+.1f}%." if deltas["yoy_revenue_pct"] is not None else "YoY baseline not available in warehouse."
            ),
        })

        # 4. Non-media: Site / Checkout / AOV mix
        cvr_drop = (deltas["cvr_pct"] or 0.0) <= -10.0
        competing.append({
            "explanation": "Site, landing page, or checkout conversion friction",
            "category": "non_media_site",
            "status": "survived" if cvr_drop else "killed",
            "confidence": "medium" if cvr_drop else "high",
            "evidence_for": f"CVR moved {deltas['cvr_pct'] or 0:+.1f}% ({p_prev['cvr_pct']:.2f}% -> {p_cur['cvr_pct']:.2f}%).",
            "evidence_against": "Check recent theme/cart deploys and Clarity recordings to rule in or out.",
        })

        survived = [c for c in competing if c["status"] == "survived"]
        if sample_noise:
            primary_cause = f"Order volume ({int(p_cur['orders'])} orders) is small enough that this move may be statistical noise. Widen to 14-28 days to confirm."
        elif survived:
            primary_cause = survived[0]["explanation"]
        else:
            primary_cause = f"Primary mathematical mover is {dominant_lever.upper()} ({lever_candidates[0][2]:+.1f}%). Connect GA4 & stock feeds to settle root cause."

        # Path 2: Strategist Hypothesis Killer
        hyp_results: list[dict[str, Any]] = []
        unlisted_signals: list[str] = []
        if mode == "hypotheses" or hypotheses:
            user_hyps = [strip_em_dashes(str(h).strip()) for h in (hypotheses or []) if str(h).strip()][:5]
            all_hyps_low = " ".join(h.lower() for h in user_hyps)
            if has_stock_issue and not any(k in all_hyps_low for k in ("size", "stock", "oos", "inventory")):
                unlisted_signals.append(f"Inventory alert not in your hypotheses: {len(oos_skus)} OOS SKU(s) and {len(size_breaks)} broken size curve(s) found in stock.csv.")
            if promo_shift and not any(k in all_hyps_low for k in ("season", "yoy", "promo", "sale")):
                unlisted_signals.append(f"Promo calendar shift not in your hypotheses: {len(promo_diff)} sales event(s) differed between windows.")
            if spend_down and not any(k in all_hyps_low for k in ("budget", "spend", "market", "geo")):
                unlisted_signals.append(f"Spend pullback not in your hypotheses: Meta spend moved {deltas['spend_pct'] or 0:+.1f}%.")
            if cpc_up and not any(k in all_hyps_low for k in ("cpc", "cpm", "fatigue", "creative", "traffic", "meta")):
                unlisted_signals.append(f"Traffic cost spike not in your hypotheses: Meta CPC jumped {deltas['cpc_pct'] or 0:+.1f}%.")
            if cvr_drop and not any(k in all_hyps_low for k in ("checkout", "cart", "cvr", "conversion", "landing", "site")):
                unlisted_signals.append(f"Storefront conversion drop not in your hypotheses: CVR fell {deltas['cvr_pct'] or 0:+.1f}%.")
            for idx, h_text in enumerate(user_hyps, start=1):
                hl = h_text.lower()
                if any(k in hl for k in ("size", "stock", "oos", "inventory")):
                    st = "survived" if has_stock_issue else ("inconclusive" if not stock_rows else "killed")
                    conf = "medium" if stock_rows else "low"
                    ev_for = f"{len(oos_skus)} OOS SKU(s), {len(size_breaks)} broken size curve(s)." if stock_rows else "stock.csv missing."
                    ev_ag = "CVR rose or held steady." if (deltas["cvr_pct"] or 0) >= 0 else "Need SKU-to-LP mapping to prove causality."
                    data_pulled = "inputs/stock.csv + size-curve scanner"
                elif any(k in hl for k in ("cpc", "cpm", "fatigue", "creative", "traffic", "meta")):
                    st = "survived" if (cpc_up or (deltas["cpm_pct"] or 0) >= 10.0 or (deltas["sessions_pct"] or 0) <= -10.0) else "killed"
                    conf = "high"
                    ev_for = f"Meta CPC {deltas['cpc_pct'] or 0:+.1f}%, CPM {deltas['cpm_pct'] or 0:+.1f}%, Sessions {deltas['sessions_pct'] or 0:+.1f}%."
                    ev_ag = "Traffic cost did not worsen materially." if st == "killed" else "Check concept-level CPC inside Concept Sorter."
                    data_pulled = "main.meta_daily_insights (CPC, CPM, traffic)"
                elif any(k in hl for k in ("season", "yoy", "year", "weather", "promo", "sale")):
                    st = "survived" if promo_shift else ("inconclusive" if p_yoy is None else "killed")
                    conf = "high" if promo_diff else ("low" if p_yoy is None else "medium")
                    ev_for = f"Promo events: {len(promo_diff)}; YoY delta: {deltas['yoy_revenue_pct']}."
                    ev_ag = "No promo rollover detected." if not promo_diff else "Weather data is not connected."
                    data_pulled = "main.sales_calendar + YoY safe.orders_daily"
                elif any(k in hl for k in ("budget", "spend", "market", "geo")):
                    st = "survived" if spend_down else "killed"
                    conf = "high"
                    ev_for = f"Spend moved {deltas['spend_pct'] or 0:+.1f}% ({p_prev['spend']:,.0f} -> {p_cur['spend']:,.0f})."
                    ev_ag = "Spend stayed flat or increased." if not spend_down else "Check if efficiency also fell."
                    data_pulled = "main.meta_daily_insights (spend)"
                elif any(k in hl for k in ("checkout", "cart", "cvr", "conversion", "landing", "site")):
                    st = "survived" if cvr_drop else "killed"
                    conf = "medium" if cvr_drop else "high"
                    ev_for = f"CVR moved {deltas['cvr_pct'] or 0:+.1f}% ({p_prev['cvr_pct']:.2f}% -> {p_cur['cvr_pct']:.2f}%)."
                    ev_ag = "Clarity recordings not connected; check checkout step drop manually."
                    data_pulled = "orders / sessions CVR + checkout proxy"
                else:
                    st = "inconclusive"
                    conf = "low"
                    ev_for = f"Window summary: Rev {deltas['revenue_pct'] or 0:+.1f}%, Sessions {deltas['sessions_pct'] or 0:+.1f}%, CVR {deltas['cvr_pct'] or 0:+.1f}%, AOV {deltas['aov_pct'] or 0:+.1f}%."
                    ev_ag = "Custom hypothesis requires external/manual check beyond warehouse tables."
                    data_pulled = "Store + Meta window summary"

                hyp_results.append({
                    "rank": idx,
                    "hypothesis": h_text,
                    "status": st,
                    "confidence": conf,
                    "data_pulled": data_pulled,
                    "evidence_for": ev_for,
                    "evidence_against": ev_ag,
                })

        questions = [
            "Did a promo, coupon code, or free-shipping threshold start or end during either window?",
            "Were any theme, cart drawer, checkout, or payment-gateway changes shipped in the last 14 days?",
            "Did any top-selling hero SKU or core size run out of stock on the storefront?",
        ]
    finally:
        if con is not None:
            con.close()

    return {
        "mode": mode,
        "days": days,
        "windows": {
            "current": f"{cur_from.isoformat()} to {cur_to.isoformat()}",
            "prior": f"{prev_from.isoformat()} to {prev_to.isoformat()}",
            "yoy": f"{yoy_from.isoformat()} to {yoy_to.isoformat()}" if p_yoy else None,
        },
        "sessions_label": sessions_label,
        "current": p_cur,
        "prior": p_prev,
        "yoy": p_yoy,
        "deltas": deltas,
        "dominant_lever": dominant_lever,
        "sample_noise": sample_noise,
        "drilldown": drilldown,
        "competing_explanations": competing,
        "primary_cause": primary_cause,
        "hypothesis_results": hyp_results,
        "unlisted_signals": unlisted_signals,
        "questions_for_operator": questions,
        "could_not_check": could_not_check,
        "receipt": _make_receipt(
            acct,
            source="safe.orders_daily + main.meta_daily_insights + ga4 + stock.csv",
            date_range=f"{cur_from.isoformat()} to {cur_to.isoformat()} vs {prev_from.isoformat()} to {prev_to.isoformat()}",
            rows_read=days * 2,
            rows_total=days * 2,
            read_only=True,
        ),
    }


# ------------------------------------------------------------------ Job 5: SOP-Locked Draft Campaign Builder


def learn_account_sop(root: Path, *, save: bool = True) -> dict[str, Any]:
    """Job 5 Step 1: Read up to 3 live campaigns and extract the account's real SOP & naming rules (Read-Only)."""
    root = Path(root)
    hr = get_house_rules(root)["rules"]
    samples: list[dict[str, Any]] = []
    con = None
    try:
        if (root / "warehouse.duckdb").exists():
            con = _ro(root)
        acct = _account_context(root, con)
        if con is not None and _table_cols(con, "raw", "meta_campaigns"):
            camps = _query_dicts(
                con,
                "SELECT campaign_id, campaign_name, objective, budget_level, daily_budget, attribution_setting, status, effective_status "
                "FROM raw.meta_campaigns ORDER BY CASE WHEN upper(coalesce(effective_status, status))='ACTIVE' THEN 0 ELSE 1 END, "
                "coalesce(daily_budget, 0) DESC LIMIT 3",
            )
            adsets_all = _query_dicts(con, "SELECT * FROM raw.meta_adsets") if _table_cols(con, "raw", "meta_adsets") else []
            ads_all = _query_dicts(con, "SELECT * FROM raw.meta_ads") if _table_cols(con, "raw", "meta_ads") else []
            cr_all = _query_dicts(con, "SELECT * FROM raw.meta_creatives") if _table_cols(con, "raw", "meta_creatives") else []
            cr_map = {str(c.get("creative_id") or c.get("ad_id") or ""): c for c in cr_all}

            for c in camps:
                cid = str(c.get("campaign_id") or "")
                c_adsets = [a for a in adsets_all if str(a.get("campaign_id") or "") == cid]
                c_ads = [ad for ad in ads_all if str(ad.get("campaign_id") or "") == cid]
                first_as = c_adsets[0] if c_adsets else {}
                first_ad = c_ads[0] if c_ads else {}
                first_cr = cr_map.get(str(first_ad.get("creative_id") or first_ad.get("ad_id") or ""), {})
                samples.append({
                    "campaign_name": str(c.get("campaign_name") or ""),
                    "objective": str(c.get("objective") or "OUTCOME_SALES"),
                    "budget_level": str(c.get("budget_level") or ("CBO" if _safe_float(c.get("daily_budget")) > 0 else "ABO")),
                    "daily_budget": _safe_float(c.get("daily_budget") or first_as.get("daily_budget")),
                    "attribution_setting": str(first_as.get("attribution_setting") or c.get("attribution_setting") or hr.get("attribution_setting") or "7d_click"),
                    "adset_name": str(first_as.get("adset_name") or ""),
                    "exclusions": str(first_as.get("excluded_custom_audiences") or "180d purchasers + customer list"),
                    "placements": str(first_as.get("placements_mode") or "Manual (Feed, Reels, Stories)"),
                    "ad_name": str(first_ad.get("ad_name") or ""),
                    "url_tags": str(first_cr.get("url_tags") or "utm_source=meta&utm_medium=paid&utm_campaign={{campaign.name}}&utm_content={{ad.id}}"),
                    "destination_url": str(first_cr.get("destination_url") or ""),
                    "creative_enhancements_on": str(first_cr.get("advantage_plus_creative_on") or "false"),
                })
    finally:
        if con is not None:
            con.close()

    # Synthesize SOP rules from samples + House Rules
    delimiters = Counter()
    for s in samples:
        for ch in ("_", "|", " - "):
            if ch in s["campaign_name"]:
                delimiters[ch] += 1
    delim = delimiters.most_common(1)[0][0] if delimiters else "_"
    budget_level = samples[0]["budget_level"] if samples else "CBO"
    attribution = samples[0]["attribution_setting"] if samples else str(hr.get("attribution_setting") or "7d_click")
    utm_template = (
        next((s["url_tags"] for s in samples if s.get("url_tags")), "")
        or "utm_source=meta&utm_medium=paid&utm_campaign={{campaign.name}}&utm_content={{ad.id}}"
    )
    rules_doc = {
        "learned_at": datetime.now(timezone.utc).isoformat(),
        "account_name": acct["account_name"],
        "account_id": acct["account_id"],
        "currency": acct["currency"],
        "timezone": acct["timezone"],
        "naming_delimiter": delim,
        "naming_pattern": hr.get("naming_convention") or f"Market{delim}Objective{delim}Audience{delim}Concept{delim}Date",
        "budget_level": budget_level,
        "attribution_setting": attribution,
        "audience_rule": "Broad only (no interest stacks)" if hr.get("broad_only", True) else "Custom / Broad",
        "exclusions": "Exclude 180d purchasers + customer list on cold ad sets" if hr.get("require_cold_exclusions", True) else "Per campaign",
        "placements": "Manual: Facebook/Instagram Feed, Reels, Stories (no Audience Network)",
        "creative_enhancements": "ALL OFF (verify manually in Ads Manager after draft upload)" if hr.get("creative_enhancements_off", True) else "Account default",
        "utm_template": utm_template,
        "samples": samples,
    }

    if save:
        p = root / ACCOUNT_BUILD_RULES_REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rules_doc, indent=2), encoding="utf-8")

    return {
        "rules": rules_doc,
        "saved": save,
        "receipt": _make_receipt(
            acct,
            source="raw.meta_{campaigns,adsets,ads,creatives} (top 3 live campaigns)",
            date_range=f"Live snapshot as of {acct['latest_date']}",
            attribution_setting=attribution,
            rows_read=len(samples),
            rows_total=len(samples),
            read_only=True,
        ),
    }


def get_account_build_rules(root: Path) -> dict[str, Any]:
    root = Path(root)
    saved = _read_json(root / ACCOUNT_BUILD_RULES_REL)
    if saved:
        con = _ro(root) if (root / "warehouse.duckdb").exists() else None
        try:
            acct = _account_context(root, con)
        finally:
            if con is not None:
                con.close()
        return {
            "rules": saved,
            "learned": True,
            "receipt": _make_receipt(
                acct,
                source=str(ACCOUNT_BUILD_RULES_REL).replace("\\", "/"),
                date_range="Saved account build SOP",
                rows_read=len(saved.get("sample_campaigns") or []),
                rows_total=len(saved.get("sample_campaigns") or []),
                read_only=True,
            ),
        }
    return {**learn_account_sop(root, save=False), "learned": False}


def plan_draft_campaign(root: Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Job 5 Step 2a: Generate Pre-Build Plan Table (strictly PAUSED) and flag any Meta defaults."""
    root = Path(root)
    sop_wrap = get_account_build_rules(root)
    sop = sop_wrap["rules"]
    hr = get_house_rules(root)["rules"]
    delim = str(sop.get("naming_delimiter") or "_")
    today_tag = date.today().strftime("%Y%m%d")

    default_market = (
        str(hr["markets_destinations"][0].get("market") or "IN").strip().upper()
        if hr.get("markets_destinations")
        else "IN"
    )
    market = str(payload.get("market") or default_market).strip().upper()
    objective = str(payload.get("objective") or "OUTCOME_SALES").strip().upper()
    offer = strip_em_dashes(str(payload.get("offer") or "HeroOffer").strip())
    audience = strip_em_dashes(str(payload.get("audience") or "Broad").strip())
    budget = _safe_float(payload.get("daily_budget"), 3000.0)
    if budget <= 0:
        raise ValueError("daily_budget must be greater than 0")
    end_date = str(payload.get("end_date") or "").strip() or None
    ads_in = payload.get("ads") if isinstance(payload.get("ads"), list) else []
    if not ads_in:
        ads_in = [{
            "label": "Concept01_HookA",
            "landing_url": (
                f"https://{hr['markets_destinations'][0]['domain']}/products/hero"
                if hr.get("markets_destinations")
                else "https://store.example.com/products/hero"
            ),
            "headline": f"{offer} - Shop Now",
            "primary_text": f"Discover {offer} crafted for daily wear.",
        }]

    safe_offer = re.sub(r"[^A-Za-z0-9]+", "", offer)[:24] or "Offer"
    camp_name = f"{market}{delim}{objective.replace('OUTCOME_', '')}{delim}{audience}{delim}{safe_offer}{delim}{today_tag}"
    adset_name = f"{market}{delim}{audience}{delim}Excl180d{delim}{today_tag}"
    utm_tpl = str(sop.get("utm_template") or "utm_source=meta&utm_medium=paid&utm_campaign={{campaign.name}}&utm_content={{ad.id}}")

    promo_kws = [k.upper() for k in (hr.get("promo_keywords") or DEFAULT_PROMO_KEYWORDS)]
    promo_haystack = f"{offer} {audience}".upper()
    is_promo = any(k in promo_haystack for k in promo_kws)
    warnings: list[str] = []
    if is_promo and not end_date:
        warnings.append("Promo keyword detected with no end_date set. Add an end date before building.")

    planned_ads = []
    for idx, ad in enumerate(ads_in[:20], start=1):
        lbl = re.sub(r"[^A-Za-z0-9_-]+", "", str(ad.get("label") or f"Ad{idx:02d}"))[:32] or f"Ad{idx:02d}"
        planned_ads.append({
            "ad_name": f"{market}{delim}{safe_offer}{delim}{lbl}{delim}{today_tag}",
            "status": "PAUSED",
            "landing_url": str(ad.get("landing_url") or "").strip(),
            "url_tags": utm_tpl,
            "headline": strip_em_dashes(str(ad.get("headline") or "").strip()),
            "primary_text": strip_em_dashes(str(ad.get("primary_text") or "").strip()),
            "creative_enhancements": "OFF (Meta default is ON; must verify manually in Ads Manager)",
            "meta_default_flag": True,
        })

    plan = {
        "campaign_name": camp_name,
        "status": "PAUSED",
        "objective": objective,
        "budget_level": sop.get("budget_level") or "CBO",
        "daily_budget": round(budget, 2),
        "end_date": end_date,
        "attribution_setting": sop.get("attribution_setting") or hr.get("attribution_setting") or "7d_click",
        "adset_name": adset_name,
        "audience": sop.get("audience_rule") or "Broad only",
        "exclusions": sop.get("exclusions") or "180d purchasers + customer list",
        "placements": sop.get("placements") or "Manual (Feed, Reels, Stories)",
        "ads": planned_ads,
        "meta_defaults_flagged": [
            {
                "setting": "Advantage+ Creative Enhancements",
                "meta_default": "ON (Meta recommends)",
                "required_action": "Turn OFF manually in Ads Manager after draft upload.",
            },
            {
                "setting": "Advantage+ Audience Expansion",
                "meta_default": "ON (Meta recommends)",
                "required_action": "Switch to original audience controls if House Rules require strict exclusions.",
            },
        ],
        "manual_qa_checklist": [
            "Names match account SOP convention at campaign, ad set, and ad level.",
            "Every ad has the exact product landing URL and dynamic UTMs ({{ad.id}}).",
            "Copy matches the product and offer on the landing page.",
            "All Advantage+ creative enhancements switched OFF manually in Ads Manager.",
            "Cold exclusions (180d buyers + customer list) and manual placements verified.",
            "Daily budget, attribution setting, and promo end date confirmed before publishing.",
        ],
        "warnings": warnings,
        "always_paused": True,
    }
    return {"plan": plan, "warnings": warnings, "receipt": sop_wrap.get("receipt")}


def build_draft_campaign(root: Path, payload: dict[str, Any], *, by: str = "operator") -> dict[str, Any]:
    """Job 5 Step 2b: Persist strictly PAUSED draft + Readback Diff Table. NEVER publishes live."""
    if not payload.get("confirm_build"):
        raise ValueError("Explicit confirmation (confirm_build=true) is required to build a draft.")

    root = Path(root)
    planned = plan_draft_campaign(root, payload)
    plan = planned["plan"]

    # Hard invariant: strictly PAUSED everywhere
    plan["status"] = "PAUSED"
    for ad in plan["ads"]:
        ad["status"] = "PAUSED"

    draft_id = f"DRAFT-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
    draft_record = {
        "draft_id": draft_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "created_by": by,
        "live_published": False,
        "status": "PAUSED",
        "plan": plan,
    }
    drafts_dir = root / LAUNCH_DRAFTS_REL
    drafts_dir.mkdir(parents=True, exist_ok=True)
    draft_path = drafts_dir / f"{draft_id}.json"
    draft_path.write_text(json.dumps(draft_record, indent=2), encoding="utf-8")

    # Read back from disk to build honest Readback Diff Table
    readback = _read_json(draft_path)
    rb_plan = readback.get("plan") if isinstance(readback.get("plan"), dict) else {}
    diff_rows = []
    for field in ("campaign_name", "status", "objective", "budget_level", "daily_budget", "attribution_setting", "end_date", "exclusions", "placements"):
        p_val = plan.get(field)
        a_val = rb_plan.get(field)
        diff_rows.append({
            "field": field,
            "planned": p_val,
            "actual": a_val,
            "matches": p_val == a_val,
        })

    return {
        "draft_id": draft_id,
        "status": "PAUSED",
        "live_published": False,
        "draft_path": str(LAUNCH_DRAFTS_REL / f"{draft_id}.json").replace("\\", "/"),
        "readback_diff": diff_rows,
        "manual_qa_checklist": plan["manual_qa_checklist"],
        "meta_defaults_flagged": plan["meta_defaults_flagged"],
        "plan": rb_plan,
        "receipt": planned.get("receipt"),
    }


def list_saved_drafts(root: Path) -> list[dict[str, Any]]:
    drafts_dir = Path(root) / LAUNCH_DRAFTS_REL
    if not drafts_dir.exists():
        return []
    out = []
    for p in sorted(drafts_dir.glob("DRAFT-*.json"), reverse=True)[:15]:
        d = _read_json(p)
        pl = d.get("plan") if isinstance(d.get("plan"), dict) else {}
        out.append({
            "draft_id": d.get("draft_id") or p.stem,
            "created_at": d.get("created_at"),
            "status": "PAUSED",
            "campaign_name": pl.get("campaign_name") or p.stem,
            "daily_budget": pl.get("daily_budget"),
            "ad_count": len(pl.get("ads") or []),
        })
    return out


# ------------------------------------------------------------------ Cross-Category Adaptation Helper


def build_adaptation_brief(root: Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Structured Cross-Category Creative Adaptation worksheet (frames AI honestly as adaptation, not net-new invention)."""
    product = strip_em_dashes(str(payload.get("product") or "").strip())
    customer = strip_em_dashes(str(payload.get("customer") or "").strip())
    refs = [strip_em_dashes(str(x).strip()) for x in (payload.get("references") or []) if str(x).strip()][:3]
    if not product:
        raise ValueError("product is required")
    if not refs:
        refs = ["Reference Ad Library 1"]

    slots = []
    archetypes = [
        ("Problem -> Visual Proof", "Open on the exact everyday frustration, prove the fix in frame 2."),
        ("Founder / Craft Breakdown", "Show why the material or build beats category defaults in 15 seconds."),
        ("Side-by-Side Comparison", "Split screen: generic alternative vs your product outcome."),
        ("Customer Reaction / Unboxing", "Lead with genuine first reaction before naming the offer."),
        ("Objection Killer Q&A", "Answer the #1 reason hesitant buyers abandon cart in the first 3 seconds."),
    ]
    for idx, (angle, cue) in enumerate(archetypes, start=1):
        src = refs[(idx - 1) % len(refs)]
        slots.append({
            "slot": idx,
            "source_reference": src,
            "one_line_concept": f"{customer or 'Core Buyer'} · {angle} · {product}",
            "persona": customer or "Core Buyer",
            "angle": angle,
            "offer": product,
            "execution_cue": cue,
        })

    con = _ro(root) if (Path(root) / "warehouse.duckdb").exists() else None
    try:
        acct = _account_context(Path(root), con)
    finally:
        if con is not None:
            con.close()
    return {
        "guardrail_note": "Adaptation only: AI translates existing external formats into your category. Net-new breakout formats still come from your creative strategist.",
        "slots": slots,
        "receipt": _make_receipt(
            acct,
            source="Cross-Category Adaptation Brief (read-only)",
            date_range=date.today().isoformat(),
            rows_read=len(slots),
            rows_total=len(slots),
            read_only=True,
        ),
    }
