"""Google Analytics 4 lander: a read-only pull from the owner's signed-in GA4 tab -> the brand's landing files,
the warehouse (schema ga4), a weekly reconciliation and per-segment conversion rates. Generic: any brand with a GA4
property. Brand facts (property ids, notes) live only in clients/<brand>/.

    python -m core.connect.ga4_ingest clients/<brand> --browser-js [--since D] [--until D]
            prints the script an AI runs in a signed-in analytics.google.com tab that is open on the brand's property
            (the address holds #/a<account>p<property>/...). It starts the pull and returns at once; read
            window.__aibGa4 until done is true, then save window.__aibGa4.text (read it in slices if it is long) to
            inputs/source/ga4_pull.txt and land it with the next command.
    python -m core.connect.ga4_ingest clients/<brand> [--pull P]
            lands inputs/source/ga4_pull.txt (or P; the newest inputs/source/ga4_*.txt|json by default) into
            inputs/ga4/*.csv, then writes outputs/ga4/{reconciliation_weekly.csv, reconciliation.json,
            segment_conversion.csv}.
    python -m core.connect.ga4_ingest clients/<brand> --load
            loads inputs/ga4/*.csv and the outputs into the warehouse (schema ga4). The sync does this on every run
            (core/memory/models.build); a brand with no GA4 files is skipped quietly.

How the pull reads GA4
    The GA4 report screens fetch their numbers with POST /analytics/app/data/v2/venus?accessmode=read (a read call;
    the same one every standard report uses). The script replays it from the page with the page's own XSRF cookie
    (GA_XSRF_TOKEN, sent as X-GAFE4-XSRF-TOKEN), 10,000 rows a page, for the QUERIES below. It never calls anything
    that writes: no settings, links, audiences, explorations or exports. Internal field names (not the Data API's):
    date, session_source_medium, session_campaign_name, session_manual_ad_content, device_category,
    operating_system, country, region, landing_page, event_name; total_sessions, total_engaged_sessions,
    user_engagement_duration (seconds), add_to_carts, checkouts, ecommerce_purchases, revenue (micros), event_count.

Privacy
    Aggregates only: no user, client, session or transaction ids are requested. In the page, landing pages lose their
    query string and fragment (click ids such as fbclid ride there) and are summed by path; any value that looks like
    an email, a phone number or a long token is replaced before it leaves the page. The parser applies the same guard
    again (pii_clean) and refuses city-level data (region is the finest location kept).

Writes (whole files; each pull is a full history for its window)
    inputs/ga4/traffic_daily.csv    date x source/medium x campaign x utm_content (TRAFFIC_COLUMNS)
    inputs/ga4/funnel_daily.csv     date x device: sessions and the shop funnel events (FUNNEL_COLUMNS)
    inputs/ga4/geo_daily.csv        date x country x region x device x OS x source/medium (GEO_COLUMNS)
    inputs/ga4/landing_pages.csv    landing path x source/medium over the window (LANDING_COLUMNS)
    inputs/ga4/pull_meta.json       property, window, pulled_at, row counts, GA's own totals vs the landed sums
    outputs/ga4/reconciliation_weekly.csv / reconciliation.json   GA vs store orders vs Meta-reported purchases
    outputs/ga4/segment_conversion.csv   conversion by region, device, OS (and pairs), all traffic and paid Meta

Paid Meta rows: is_meta_paid is true when the session's source/medium is one the brand's own Meta ads use (read from
the url_tags in meta/creatives.csv, e.g. utm_source=facebook&utm_medium=paid) or a Meta source with a paid medium.
Clicks from Ads Manager previews or Meta referrals (adsmanager.facebook.com / referral, l.facebook.com / referral) are
channel meta_other, not paid.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

GA_DIR = Path("inputs") / "ga4"
OUT_DIR = Path("outputs") / "ga4"
SOURCE_GLOB = "ga4_*"

# ------------------------------------------------------------------ what the browser pulls

QUERIES = [
    {"name": "traffic", "dims": ["date", "session_source_medium", "session_campaign_name", "session_manual_ad_content"],
     "mets": ["total_sessions", "total_engaged_sessions", "user_engagement_duration", "add_to_carts", "checkouts",
              "ecommerce_purchases", "revenue"]},
    {"name": "funnel_sessions", "dims": ["date", "device_category"],
     "mets": ["total_sessions", "total_engaged_sessions", "ecommerce_purchases", "revenue"]},
    {"name": "funnel_events", "dims": ["date", "device_category", "event_name"], "mets": ["event_count"]},
    {"name": "geo", "dims": ["date", "country", "region", "device_category", "operating_system", "session_source_medium"],
     "mets": ["total_sessions", "total_engaged_sessions", "add_to_carts", "checkouts", "ecommerce_purchases", "revenue"]},
    {"name": "landing", "dims": ["landing_page", "session_source_medium"],
     "mets": ["total_sessions", "total_engaged_sessions", "ecommerce_purchases", "revenue"]},
]
MICROS = {"revenue"}          # GA's internal revenue comes in micros of the property currency
BANNED_DIMS = {"city", "client_id", "user_id", "user_pseudo_id", "transaction_id", "session_id", "stream_id"}
FUNNEL_EVENTS = ["view_item", "add_to_cart", "view_cart", "begin_checkout", "add_shipping_info", "add_payment_info",
                 "purchase"]

TRAFFIC_COLUMNS = ["date", "source_medium", "source", "medium", "campaign", "ad_content", "channel", "is_meta_paid",
                   "sessions", "engaged_sessions", "engagement_rate", "avg_engagement_s", "add_to_carts", "checkouts",
                   "purchases", "revenue"]
FUNNEL_COLUMNS = ["date", "device", "sessions", "engaged_sessions", "engagement_rate"] + FUNNEL_EVENTS + \
                 ["ecommerce_purchases", "revenue"]
GEO_COLUMNS = ["date", "country", "region", "meta_region", "device", "meta_device", "os", "meta_os", "source_medium",
               "channel", "is_meta_paid", "sessions", "engaged_sessions", "add_to_carts", "checkouts", "purchases", "revenue"]
LANDING_COLUMNS = ["landing_page", "source_medium", "channel", "is_meta_paid", "sessions", "engaged_sessions",
                   "engagement_rate", "purchases", "revenue"]
RECON_COLUMNS = ["week", "week_start", "week_end", "ga_purchases", "ga_revenue", "ga_meta_paid_purchases",
                 "ga_meta_paid_revenue", "store_orders", "store_orders_not_cancelled", "store_revenue", "owner_test_orders",
                 "meta_purchases",
                 "meta_purchase_value", "meta_spend", "ga_vs_store_pct", "meta_vs_store_pct", "ga_meta_paid_vs_meta_pct"]
SEGMENT_COLUMNS = ["scope", "window", "date_from", "date_to", "dimension", "segment", "meta_criterion", "sessions",
                   "engaged_sessions", "add_to_carts", "checkouts", "purchases", "revenue", "engagement_rate",
                   "atc_rate", "checkout_rate", "cvr", "revenue_per_session", "base_cvr", "cvr_shrunk", "cvr_index",
                   "enough"]

# ------------------------------------------------------------------ Meta vocabulary (generic)

META_SOURCES = {"facebook", "fb", "instagram", "ig", "meta", "threads", "messenger", "msg", "an", "audience_network",
                "facebook.com", "instagram.com"}
PAID_MEDIUMS = {"paid", "ads", "ad", "cpc", "cpm", "ppc", "paid_social", "paidsocial", "social_paid", "paid-social",
                "social-paid", "paid social"}
SEARCH_SOURCES = {"google", "bing", "yahoo", "duckduckgo", "yandex", "ecosia", "baidu"}
# GA4 region name -> the name Meta's region breakdown and value rules use (only where they differ)
META_REGION_ALIAS = {"Punjab": "Punjab region", "National Capital Territory of Delhi": "Delhi", "NCT of Delhi": "Delhi",
                     "Orissa": "Odisha", "Pondicherry": "Puducherry",
                     "Dadra and Nagar Haveli and Daman and Diu": "Dadra and Nagar Haveli",
                     # GA sometimes names a division instead of its state
                     "Delhi Division": "Delhi", "Ropar Division": "Punjab region", "Nagaland Division": "Nagaland"}

# ------------------------------------------------------------------ privacy guard (also run in the page)

_EMAIL = re.compile(r"[^\s@/?&=]+@[^\s@/?&=]+\.[a-z]{2,}", re.I)
_PHONE = re.compile(r"(?<!\d)(?:\+?\d[\d\s-]{8,}\d)(?!\d)")
_TOKEN_SEG = re.compile(r"^(?=.*\d)[A-Za-z0-9_\-]{20,}$")
_HEXISH = re.compile(r"^[0-9a-f]{12,}$", re.I)
_DIGITS = re.compile(r"^\+?\d{10,}$")
_PATH_TOKEN = re.compile(r"^(?=.*\d)(?=.*[A-Za-z])[A-Za-z0-9_]{16,}$")   # checkout / order tokens; product handles keep
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)   # their hyphens and stay
BRAND_SET = {"session_campaign_name", "session_manual_ad_content"}   # values the brand writes into its own ad links


def clean_path(v: str) -> str:
    """A landing page as a path: no query string or fragment, token-like segments replaced by ':id'."""
    s = str(v or "").split("?", 1)[0].split("#", 1)[0]
    if not s:
        return "/" if str(v or "").startswith(("?", "#")) else "(not set)"
    segs = [(":id" if (_PATH_TOKEN.match(p) or _HEXISH.match(p) or _DIGITS.match(p) or _UUID.match(p) or _EMAIL.search(p))
             else p)
            for p in s.split("/")]
    return "/".join(segs)[:200] or "/"


def pii_clean(dim: str, v) -> str:
    """One dimension value, safe to store: no emails, phone numbers or long tokens; landing pages as paths."""
    s = "" if v is None else str(v)
    if dim == "landing_page":
        return clean_path(s)
    if _EMAIL.search(s):
        return "(redacted)"
    if dim not in BRAND_SET and (_PHONE.search(s) or any(_TOKEN_SEG.match(p) for p in re.split(r"[\s/?&=]+", s) if p)):
        return "(redacted)"
    return s[:200]


# ------------------------------------------------------------------ the signed-in GA4 tab

BROWSER_JS = r"""(() => {
  // Read-only GA4 pull from a signed-in analytics.google.com tab open on the property (#/a<account>p<property>/...).
  // Replays the report screens' own read call (POST .../venus?accessmode=read) with the page's XSRF cookie.
  // Aggregates only; landing pages lose query strings (click ids) and are summed by path; emails, phones and long
  // tokens never leave the page.
  const FROM = %(start)s, TO = %(end)s, QUERIES = %(queries)s, MICROS = %(micros)s, PAGE = 10000;
  const st = window.__aibGa4 = {done: false, error: null, warnings: [], calls: 0, text: null, length: 0, tables: {}};
  const m = location.hash.match(/#\/a(\d+)p(\d+)/);
  if (!m) { st.error = "open the GA4 property in this tab first (the address must hold #/a<account>p<property>)"; st.done = true; return st.error; }
  const ACCOUNT = m[1], PROPERTY = m[2];
  const AUTHUSER = new URLSearchParams(location.search).get("authuser") || "0";
  const xsrf = () => decodeURIComponent((document.cookie.match(/(?:^|;\s*)GA_XSRF_TOKEN=([^;]*)/) || [])[1] || "");
  if (!xsrf()) { st.error = "no GA_XSRF_TOKEN cookie: open any report in this tab first, then run again"; st.done = true; return st.error; }
  const URL_ = `/analytics/app/data/v2/venus?accessmode=read&reportId=explorer_card_explorerCard&dataset=a${ACCOUNT}p${PROPERTY}&authuser=${AUTHUSER}&hl=en_GB&gamonitor=gafe`;
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  const EMAIL = /[^\s@\/?&=]+@[^\s@\/?&=]+\.[a-z]{2,}/i, PHONE = /(^|\D)\+?\d[\d\s-]{8,}\d(\D|$)/;
  const TOKEN = /^(?=.*\d)[A-Za-z0-9_\-]{20,}$/, HEX = /^[0-9a-f]{12,}$/i, DIGITS = /^\+?\d{10,}$/;
  const PTOKEN = /^(?=.*\d)(?=.*[A-Za-z])[A-Za-z0-9_]{16,}$/, UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const path = (v) => { let s = String(v || "").split("?")[0].split("#")[0]; if (!s) return /^[?#]/.test(String(v || "")) ? "/" : "(not set)";
    return s.split("/").map(p => (PTOKEN.test(p) || HEX.test(p) || DIGITS.test(p) || UUID.test(p) || EMAIL.test(p)) ? ":id" : p).join("/").slice(0, 200) || "/"; };
  const clean = (dim, v) => { const s = v == null ? "" : String(v);
    if (dim === "landing_page") return path(s);
    if (EMAIL.test(s)) return "(redacted)";
    if (dim !== "session_campaign_name" && dim !== "session_manual_ad_content" && (PHONE.test(s) || s.split(/[\s\/?&=]+/).some(p => TOKEN.test(p)))) return "(redacted)";
    return s.slice(0, 200); };
  const q1 = async (q, offset) => {
    const req = {dimensions: q.dims.map(n => ({name: n, isSecondary: false})), dimensionFilters: [],
      metrics: q.mets.map(n => ({name: n, isInvisible: false, isSecondary: false})), metricFilters: [],
      cardName: "explorer_card", cardId: "explorerCard", requestGrandTotal: true, dateRanges: [{startDate: FROM, endDate: TO}],
      rowAxis: {fieldNames: q.dims, sorts: q.dims.map(d => ({fieldName: d, sortType: 1, isDesc: false, pivotSortInfos: []})),
                limit: PAGE, offset, metaAggTypes: []}};
    const body = {entity: {propertyId: PROPERTY, identityBlendingStrategy: 2}, requests: [req], reportId: "explorer_card_explorerCard",
      reportTitle: "read-only pull", reportingRequestMetadata: {isDefault: true, reportType: 0, hasNonDefaultFilter: false, comparisonCount: 1, isFromFirebase: false}};
    for (let i = 0; i < 3; i++) {
      const r = await fetch(URL_, {method: "POST", credentials: "include", body: JSON.stringify(body),
        headers: {"Accept": "application/json, text/plain, */*", "Content-Type": "application/json;charset=utf-8", "X-GAFE4-XSRF-TOKEN": xsrf()}});
      st.calls++;
      const t = await r.text();
      if (r.status === 401) throw new Error("Google refused the session: sign in again in this tab");
      if (r.ok) return JSON.parse(t.replace(/^\)\]\}',?\s*/, ""));
      if (i === 2) throw new Error(`${q.name} offset ${offset}: HTTP ${r.status} ${t.slice(0, 160)}`);
      await sleep(1500 * (i + 1));
    }
  };
  const num = (c) => { const v = c && c.value; return v == null || v === "" ? 0 : Number(v); };
  const csvq = (v) => { const s = String(v); return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; };
  (async () => {
    try {
      const lines = [`#GA4 account=${ACCOUNT} property=${PROPERTY} from=${FROM} to=${TO} pulled_at=${new Date().toISOString()}`];
      for (const q of QUERIES) {
        const agg = new Map(); let total = null, overall = null, flags = {};
        for (let off = 0; off < 500000; off += PAGE) {
          const j = await q1(q, off);
          const res = ((j.default || {}).responses || [])[0] || {};
          if (total === null && res.totalsRow) total = (res.totalsRow.metricCompoundValues || []).map(num);
          overall = Number(res.overallRowCount || 0);
          const md = res.metadata || {};
          flags = {modeled: !!md.isBehavioralModelingApplied, truncated: (md.dataTruncationReasons || []).length > 0,
                   sampled: (res.numberOfSamplesRead || []).length > 0};
          const rows = res.responseRows || [];
          for (const r of rows) {
            const dv = (r.dimensionCompoundValues || []).map((c, i) => clean(q.dims[i], c && c.value));
            const mv = (r.metricCompoundValues || []).map(num);
            const k = JSON.stringify(dv);
            const a = agg.get(k); if (a) mv.forEach((v, i) => a[i] += v); else agg.set(k, mv);
          }
          if (!rows.length || off + PAGE >= overall) break;
          await sleep(400);
        }
        const fix = (v, i) => MICROS.includes(q.mets[i]) ? Math.round(v / 10000) / 100 : v;
        lines.push(`#TABLE ${q.name} rows=${agg.size} ga_rows=${overall} modeled=${flags.modeled} truncated=${flags.truncated} sampled=${flags.sampled}`);
        lines.push(`#TOTAL ${(total || []).map(fix).join(",")}`);
        lines.push(q.dims.concat(q.mets).join(","));
        for (const [k, mv] of agg) lines.push(JSON.parse(k).map(csvq).concat(mv.map(fix)).join(","));
        st.tables[q.name] = agg.size;
      }
      st.text = lines.join("\n") + "\n"; st.length = st.text.length;
    } catch (e) { st.error = String(e.message || e); }
    st.done = true;
  })();
  return "started GA4 property pull " + FROM + " to " + TO;
})()"""


def _yaml(p: Path) -> dict:
    if not p.exists():
        return {}
    import yaml  # noqa: PLC0415
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def browser_js(root: Path, since: date | None = None, until: date | None = None) -> str:
    root = Path(root)
    settings = _yaml(root / "founder.yaml")
    wa = (_yaml(root / "connections.yaml").get("web_analytics") or {})
    start = since or date.fromisoformat(str(wa.get("start_date") or settings.get("start_date")
                                            or (date.today() - timedelta(days=120))))
    end = until or (date.today() - timedelta(days=1))
    for q in QUERIES:
        bad = BANNED_DIMS.intersection(q["dims"])
        if bad:
            raise ValueError(f"query {q['name']} asks for {sorted(bad)}: not allowed (privacy)")
    return BROWSER_JS % {"start": json.dumps(start.isoformat()), "end": json.dumps(end.isoformat()),
                         "queries": json.dumps(QUERIES), "micros": json.dumps(sorted(MICROS))}


# ------------------------------------------------------------------ parse the pull

def parse_pull(text: str) -> dict:
    """The compact pull text (#GA4 header, then per table: #TABLE name ..., #TOTAL ..., a CSV header and rows) ->
    {"meta": {...}, "tables": {name: {"rows": [dict], "total": [float], "info": {...}}}}. Dimension values pass
    pii_clean again; a table holding a banned dimension (city, any id) is refused."""
    meta: dict = {}
    tables: dict = {}
    cur = None
    buf: list[str] = []

    def flush():
        if cur is None:
            return
        rows = list(csv.DictReader(buf))
        hdr = next(csv.reader(buf[:1]), []) if buf else []
        bad = BANNED_DIMS.intersection(hdr)
        if bad:
            raise ValueError(f"table {cur['name']} holds {sorted(bad)}: refused (privacy)")
        q = next((x for x in QUERIES if x["name"] == cur["name"]), None)
        dims = q["dims"] if q else [h for h in hdr if not _is_metric(h)]
        out = []
        for r in rows:
            d = {k: (pii_clean(k, v) if k in dims else _num(v)) for k, v in r.items() if k is not None}
            out.append(d)
        tables[cur["name"]] = {"rows": out, "total": cur.get("total", []), "info": cur["info"], "dims": dims,
                               "mets": [h for h in hdr if h not in dims]}

    for raw in str(text or "").splitlines():
        line = raw.rstrip("\r")
        if line.startswith("#GA4"):
            meta = dict(kv.split("=", 1) for kv in line[4:].split() if "=" in kv)
            continue
        if line.startswith("#TABLE"):
            flush()
            parts = line.split()
            cur = {"name": parts[1], "info": dict(kv.split("=", 1) for kv in parts[2:] if "=" in kv)}
            buf = []
            continue
        if line.startswith("#TOTAL"):
            if cur is not None:
                cur["total"] = [_num(x) for x in line[6:].strip().split(",") if x != ""]
            continue
        if line.startswith("#") or not line.strip():
            continue
        if cur is not None:
            buf.append(line)
    flush()
    return {"meta": meta, "tables": tables}


def _is_metric(h: str) -> bool:
    return any(h in q["mets"] for q in QUERIES)


def _num(v) -> float:
    try:
        return float(str(v).replace(",", "")) if v not in (None, "") else 0.0
    except ValueError:
        return 0.0


# ------------------------------------------------------------------ channel and paid-Meta marking

def brand_utm_pairs(root: Path) -> set[tuple[str, str]]:
    """(utm_source, utm_medium) pairs the brand's own Meta ads carry, from meta/creatives.csv url_tags or the
    destination URLs. Lowercase."""
    pairs: set[tuple[str, str]] = set()
    p = Path(root) / "meta" / "creatives.csv"
    if not p.exists():
        return pairs
    with p.open(encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            for col in ("url_tags", "destination_url"):
                s = str(r.get(col) or "")
                src = re.search(r"utm_source=([^&\s\"]+)", s)
                med = re.search(r"utm_medium=([^&\s\"]+)", s)
                if src and med and "{{" not in src.group(1):
                    pairs.add((src.group(1).strip().lower(), med.group(1).strip().lower()))
    return pairs


def split_sm(sm: str) -> tuple[str, str]:
    s = str(sm or "")
    if " / " in s:
        a, b = s.split(" / ", 1)
        return a.strip(), b.strip()
    return s.strip(), ""


def channel_of(sm: str, pairs: set[tuple[str, str]] | None = None) -> tuple[str, bool]:
    """source / medium -> (channel, is_meta_paid). Channels: meta_paid, meta_other, direct, search, referral,
    email, other, unknown."""
    src, med = (x.lower() for x in split_sm(sm))
    host = src.split(":")[0]
    meta_src = src in META_SOURCES or any(host == d or host.endswith("." + d) for d in ("facebook.com", "instagram.com",
                                                                                         "threads.net", "fb.com", "fb.me"))
    if (src, med) in (pairs or set()) or (src in META_SOURCES and med in PAID_MEDIUMS):
        return "meta_paid", True
    if meta_src:
        return "meta_other", False
    if src == "(direct)":
        return "direct", False
    if src in ("", "(not set)", "(data not available)"):
        return "unknown", False
    if med == "organic" or src in SEARCH_SOURCES:
        return "search", False
    if med in ("email", "e-mail", "newsletter", "sms", "whatsapp"):
        return "email", False
    if med == "referral":
        return "referral", False
    return "other", False


def meta_device(device: str) -> str:
    d = str(device or "").lower()
    return "mobile" if d in ("mobile", "tablet") else ("desktop" if d == "desktop" else "other")


def meta_os(os_: str) -> str:
    o = str(os_ or "").lower()
    return "ios" if o in ("ios", "ipados") else ("android" if o == "android" else "other")


def meta_region(region: str) -> str:
    return META_REGION_ALIAS.get(str(region or ""), str(region or ""))


# ------------------------------------------------------------------ build the landing rows

def _iso(d: str) -> str:
    s = str(d or "")
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if re.fullmatch(r"\d{8}", s) else s


def _rate(a: float, b: float, nd: int = 4) -> str:
    return f"{a / b:.{nd}f}" if b else ""


def _i(v: float) -> str:
    return str(int(round(v)))


def _m(v: float) -> str:
    return f"{v:.2f}"


def traffic_rows(t: dict, pairs: set) -> list[dict]:
    out = []
    for r in t["rows"]:
        sm = r.get("session_source_medium", "")
        src, med = split_sm(sm)
        ch, paid = channel_of(sm, pairs)
        s, e = r.get("total_sessions", 0.0), r.get("total_engaged_sessions", 0.0)
        out.append({"date": _iso(r.get("date")), "source_medium": sm, "source": src, "medium": med,
                    "campaign": r.get("session_campaign_name", ""), "ad_content": r.get("session_manual_ad_content", ""),
                    "channel": ch, "is_meta_paid": "true" if paid else "false", "sessions": _i(s),
                    "engaged_sessions": _i(e), "engagement_rate": _rate(e, s),
                    "avg_engagement_s": _rate(r.get("user_engagement_duration", 0.0), s, 1),
                    "add_to_carts": _i(r.get("add_to_carts", 0)), "checkouts": _i(r.get("checkouts", 0)),
                    "purchases": _i(r.get("ecommerce_purchases", 0)), "revenue": _m(r.get("revenue", 0.0))})
    out.sort(key=lambda x: (x["date"], x["source_medium"], x["campaign"], x["ad_content"]))
    return out


def funnel_rows(ts: dict | None, te: dict | None) -> list[dict]:
    base: dict = defaultdict(lambda: defaultdict(float))
    for r in (ts or {}).get("rows", []):
        k = (_iso(r.get("date")), r.get("device_category", ""))
        for m in ("total_sessions", "total_engaged_sessions", "ecommerce_purchases", "revenue"):
            base[k][m] += r.get(m, 0.0)
    for r in (te or {}).get("rows", []):
        ev = r.get("event_name", "")
        if ev in FUNNEL_EVENTS:
            base[(_iso(r.get("date")), r.get("device_category", ""))][ev] += r.get("event_count", 0.0)
    out = []
    for (d, dev), v in sorted(base.items()):
        s, e = v["total_sessions"], v["total_engaged_sessions"]
        row = {"date": d, "device": dev, "sessions": _i(s), "engaged_sessions": _i(e), "engagement_rate": _rate(e, s)}
        row |= {ev: _i(v[ev]) for ev in FUNNEL_EVENTS}
        row |= {"ecommerce_purchases": _i(v["ecommerce_purchases"]), "revenue": _m(v["revenue"])}
        out.append(row)
    return out


def geo_rows(t: dict, pairs: set) -> list[dict]:
    out = []
    for r in t["rows"]:
        sm = r.get("session_source_medium", "")
        ch, paid = channel_of(sm, pairs)
        reg, dev, os_ = r.get("region", ""), r.get("device_category", ""), r.get("operating_system", "")
        out.append({"date": _iso(r.get("date")), "country": r.get("country", ""), "region": reg,
                    "meta_region": meta_region(reg), "device": dev, "meta_device": meta_device(dev), "os": os_,
                    "meta_os": meta_os(os_), "source_medium": sm, "channel": ch, "is_meta_paid": "true" if paid else "false",
                    "sessions": _i(r.get("total_sessions", 0)), "engaged_sessions": _i(r.get("total_engaged_sessions", 0)),
                    "add_to_carts": _i(r.get("add_to_carts", 0)), "checkouts": _i(r.get("checkouts", 0)),
                    "purchases": _i(r.get("ecommerce_purchases", 0)), "revenue": _m(r.get("revenue", 0.0))})
    out.sort(key=lambda x: (x["date"], x["country"], x["region"], x["device"], x["os"], x["source_medium"]))
    return out


def landing_rows(t: dict, pairs: set) -> list[dict]:
    agg: dict = defaultdict(lambda: defaultdict(float))
    for r in t["rows"]:   # the page already summed by path; summing again keeps a re-cleaned path merged
        agg[(r.get("landing_page", ""), r.get("session_source_medium", ""))]
        for m in ("total_sessions", "total_engaged_sessions", "ecommerce_purchases", "revenue"):
            agg[(r.get("landing_page", ""), r.get("session_source_medium", ""))][m] += r.get(m, 0.0)
    out = []
    for (lp, sm), v in agg.items():
        ch, paid = channel_of(sm, pairs)
        s, e = v["total_sessions"], v["total_engaged_sessions"]
        out.append({"landing_page": lp, "source_medium": sm, "channel": ch, "is_meta_paid": "true" if paid else "false",
                    "sessions": _i(s), "engaged_sessions": _i(e), "engagement_rate": _rate(e, s),
                    "purchases": _i(v["ecommerce_purchases"]), "revenue": _m(v["revenue"])})
    out.sort(key=lambda x: (-int(x["sessions"]), x["landing_page"], x["source_medium"]))
    return out


DISTINCT_METRICS = {"total_sessions", "total_engaged_sessions", "total_users", "active_users"}
DISTINCT_TOLERANCE = 0.05


def totals_check(tb: dict) -> dict:
    """GA's grand total per metric against the sum of the landed rows. Event counts, purchases and revenue must match
    (to 0.1%). Sessions and users are distinct counts that GA estimates (HyperLogLog), so the rows of a breakdown do
    not add up to its total exactly: they pass within DISTINCT_TOLERANCE."""
    sums = [round(sum(r.get(m, 0.0) for r in tb["rows"]), 2) for m in tb["mets"]]
    tot = [round(x, 2) for x in tb.get("total") or []]
    ok = bool(tot)
    for m, a, b in zip(tb["mets"], tot, sums):
        tol = DISTINCT_TOLERANCE * abs(a) if m in DISTINCT_METRICS else max(1.0, 0.001 * abs(a))
        ok = ok and abs(a - b) <= tol
    return {"ga": dict(zip(tb["mets"], tot)), "landed": dict(zip(tb["mets"], sums)), "ok": ok}


def _write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def _read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def default_pull(root: Path) -> Path | None:
    src = Path(root) / "inputs" / "source"
    found = [p for p in src.glob(SOURCE_GLOB) if p.suffix.lower() in (".txt", ".json")] if src.is_dir() else []
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def _load_pull(p: Path) -> dict:
    text = p.read_text(encoding="utf-8")
    if p.suffix.lower() == ".json":
        j = json.loads(text)
        text = j.get("text") if isinstance(j, dict) and "text" in j else text
    return parse_pull(text)


def land(root: Path, pull: Path | None = None) -> dict:
    """Parse the pull into inputs/ga4/*.csv and write the outputs. Returns counts (or {"skipped": why})."""
    root = Path(root)
    p = Path(pull) if pull else default_pull(root)
    if not p or not p.exists():
        return {"skipped": "no GA4 pull in inputs/source (ga4_*.txt)"}
    data = _load_pull(p)
    t = data["tables"]
    pairs = brand_utm_pairs(root)
    gdir = root / GA_DIR
    out: dict = {"pull_file": p.name, "property": data["meta"].get("property"), "from": data["meta"].get("from"),
                 "to": data["meta"].get("to"), "pulled_at": data["meta"].get("pulled_at"),
                 "brand_utm_pairs": sorted("/".join(x) for x in pairs), "rows": {}, "totals_check": {}, "flags": {}}
    built = {}
    if "traffic" in t:
        built["traffic_daily"] = (TRAFFIC_COLUMNS, traffic_rows(t["traffic"], pairs))
    if "funnel_sessions" in t or "funnel_events" in t:
        built["funnel_daily"] = (FUNNEL_COLUMNS, funnel_rows(t.get("funnel_sessions"), t.get("funnel_events")))
    if "geo" in t:
        built["geo_daily"] = (GEO_COLUMNS, geo_rows(t["geo"], pairs))
    if "landing" in t:
        built["landing_pages"] = (LANDING_COLUMNS, landing_rows(t["landing"], pairs))
    for name, (cols, rows) in built.items():
        _write_csv(gdir / f"{name}.csv", cols, rows)
        out["rows"][name] = len(rows)
    for name, tb in t.items():   # GA's own grand totals against what landed (guards paging and the in-page merge)
        out["totals_check"][name] = totals_check(tb)
        out["flags"][name] = tb["info"]
    (gdir / "pull_meta.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    out["reconciliation"] = reconcile(root)
    out["segments"] = segment_conversion(root)
    return out


# ------------------------------------------------------------------ reconciliation: GA vs store vs Meta, per week

def _week(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _excluded_order_names(root: Path) -> set[str]:
    ex = (_yaml(Path(root) / "founder.yaml").get("exclude") or {})
    return {str(x) for x in (ex.get("order_names") or [])}


def reconcile(root: Path) -> dict:
    """Per ISO week (Monday start): GA purchases and revenue (all traffic and paid Meta), the store's own orders
    (owner test orders out), and Meta-reported purchases. Writes outputs/ga4/reconciliation_weekly.csv and
    reconciliation.json. GA revenue includes tax and shipping as the store reports it to GA."""
    root = Path(root)
    traffic = _read_csv(root / GA_DIR / "traffic_daily.csv")
    if not traffic:
        return {"skipped": "no inputs/ga4/traffic_daily.csv"}
    wk: dict = defaultdict(lambda: defaultdict(float))
    days = sorted({r["date"] for r in traffic})
    first, last = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    try:   # the pull's own window (days with no visits still count for the store and Meta)
        pm = json.loads((root / GA_DIR / "pull_meta.json").read_text(encoding="utf-8"))
        first, last = date.fromisoformat(pm["from"]), date.fromisoformat(pm["to"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    for r in traffic:
        w = _week(date.fromisoformat(r["date"]))
        wk[w]["ga_purchases"] += _num(r["purchases"])
        wk[w]["ga_revenue"] += _num(r["revenue"])
        if r["is_meta_paid"] == "true":
            wk[w]["ga_meta_paid_purchases"] += _num(r["purchases"])
            wk[w]["ga_meta_paid_revenue"] += _num(r["revenue"])
    names = _excluded_order_names(root)
    test_orders = 0
    for o in _read_csv(root / "inputs" / "orders.csv"):
        try:
            d = date.fromisoformat(str(o.get("created_at", ""))[:10])
        except ValueError:
            continue
        if not first <= d <= last:
            continue
        w = _week(d)
        if str(o.get("owner_test", "")).lower() == "true" or o.get("order_name") in names:
            test_orders += 1        # placed through the real checkout, so GA's tag may count them as purchases
            wk[w]["owner_test_orders"] += 1
            continue
        wk[w]["store_orders"] += 1
        wk[w]["store_revenue"] += _num(o.get("gross_total"))
        if str(o.get("cancelled", "")).lower() != "true":
            wk[w]["store_orders_not_cancelled"] += 1
    for r in _read_csv(root / "meta" / "insights_account_daily.csv"):
        try:
            d = date.fromisoformat(str(r.get("date_start", ""))[:10])
        except ValueError:
            continue
        if not first <= d <= last:
            continue
        w = _week(d)
        wk[w]["meta_purchases"] += _num(r.get("purchases"))
        wk[w]["meta_purchase_value"] += _num(r.get("purchase_value"))
        wk[w]["meta_spend"] += _num(r.get("spend"))

    def pct(a, b):
        return f"{100 * (a / b - 1):.1f}" if b else ""

    rows = []
    tot: dict = defaultdict(float)
    for w in sorted(wk):
        v = wk[w]
        for k, x in v.items():
            tot[k] += x
        rows.append({"week": w.strftime("%G-W%V"), "week_start": w.isoformat(),
                     "week_end": min(w + timedelta(days=6), last).isoformat(),
                     **{k: (_m(v[k]) if "revenue" in k or "value" in k or "spend" in k else _i(v[k]))
                        for k in RECON_COLUMNS[3:14]},
                     "ga_vs_store_pct": pct(v["ga_purchases"], v["store_orders"]),
                     "meta_vs_store_pct": pct(v["meta_purchases"], v["store_orders"]),
                     "ga_meta_paid_vs_meta_pct": pct(v["ga_meta_paid_purchases"], v["meta_purchases"])})
    _write_csv(root / OUT_DIR / "reconciliation_weekly.csv", RECON_COLUMNS, rows)
    summary = {"window": [first.isoformat(), last.isoformat()], "owner_test_orders_excluded": test_orders,
               "totals": {k: round(v, 2) for k, v in tot.items()},
               "ga_vs_store_pct": float(pct(tot["ga_purchases"], tot["store_orders"]) or 0) if tot["store_orders"] else None,
               "ga_revenue_vs_store_pct": float(pct(tot["ga_revenue"], tot["store_revenue"]) or 0) if tot["store_revenue"] else None,
               "meta_vs_store_pct": float(pct(tot["meta_purchases"], tot["store_orders"]) or 0) if tot["store_orders"] else None,
               "ga_meta_paid_vs_meta_pct": float(pct(tot["ga_meta_paid_purchases"], tot["meta_purchases"]) or 0)
               if tot["meta_purchases"] else None,
               "weeks": len(rows),
               "reading": ("GA counts a purchase when the store's tag fires on the thank-you page (consent, ad blockers "
                           "and closed tabs lose some); the store counts every order; Meta counts purchases it can tie "
                           "to an ad click or view (1-day view, 7-day click), from any source. GA's paid-Meta purchases "
                           "are last-click sessions with the brand's Meta UTMs, so they sit below Meta's own count. "
                           "The owner's own test orders are left out of the store count; GA has no order ids here, so "
                           "any it tracked stay in its count (compare with owner_test_orders).")}
    (root / OUT_DIR / "reconciliation.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


# ------------------------------------------------------------------ conversion by segment, for the value rules

SEG_DIMS = {"region": ("meta_region",), "device": ("meta_device",), "os": ("meta_os",),
            "device_os": ("meta_device", "meta_os"), "region_device": ("meta_region", "meta_device")}
META_CRITERION = {"region": "LOCATION", "device": "DEVICE_PLATFORM", "os": "OS_TYPE", "device_os": "DEVICE_PLATFORM+OS_TYPE",
                  "region_device": "LOCATION+DEVICE_PLATFORM"}
PRIOR_PURCHASES = 2.0     # shrinkage: each segment is pulled toward the base rate as if it had 2 purchases' worth of
                          # extra sessions at the base rate
ENOUGH_PURCHASES = 5
ENOUGH_SESSIONS = 300


def segment_conversion(root: Path, recent_days: int = 28) -> dict:
    """outputs/ga4/segment_conversion.csv: for each scope (all traffic, paid Meta) x window (all, last N days) x
    dimension (region, device, OS, device x OS, region x device), the funnel and the purchase rate per session,
    shrunk toward the scope's base rate. Region rows keep the brand's main country only (most sessions) and use
    Meta's region names (meta_region); device and OS use Meta's value-rule vocabulary (mobile/desktop, ios/android)."""
    root = Path(root)
    geo = _read_csv(root / GA_DIR / "geo_daily.csv")
    if not geo:
        return {"skipped": "no inputs/ga4/geo_daily.csv"}
    by_country: dict = defaultdict(float)
    for r in geo:
        by_country[r["country"]] += _num(r["sessions"])
    home = max(by_country, key=by_country.get)
    last = max(r["date"] for r in geo)
    first = min(r["date"] for r in geo)
    recent_from = (date.fromisoformat(last) - timedelta(days=recent_days - 1)).isoformat()
    mets = ("sessions", "engaged_sessions", "add_to_carts", "checkouts", "purchases", "revenue")
    out = []
    for scope in ("all_traffic", "meta_paid"):
        for window, frm in (("all", first), (f"last_{recent_days}d", recent_from)):
            rows = [r for r in geo if r["date"] >= frm and (scope == "all_traffic" or r["is_meta_paid"] == "true")]
            base_s = sum(_num(r["sessions"]) for r in rows)
            base_p = sum(_num(r["purchases"]) for r in rows)
            base = base_p / base_s if base_s else 0.0
            k = PRIOR_PURCHASES / base if base else 0.0
            for dim, keys in SEG_DIMS.items():
                agg: dict = defaultdict(lambda: defaultdict(float))
                for r in rows:
                    if "meta_region" in keys and (r["country"] != home or r["region"] in ("", "(not set)")):
                        continue
                    seg = " | ".join(r[x] for x in keys)
                    for m in mets:
                        agg[seg][m] += _num(r[m])
                for seg, v in sorted(agg.items(), key=lambda kv: -kv[1]["sessions"]):
                    s, p = v["sessions"], v["purchases"]
                    shr = (p + k * base) / (s + k) if (s + k) else 0.0
                    out.append({"scope": scope, "window": window, "date_from": frm, "date_to": last, "dimension": dim,
                                "segment": seg, "meta_criterion": META_CRITERION[dim], "sessions": _i(s),
                                "engaged_sessions": _i(v["engaged_sessions"]), "add_to_carts": _i(v["add_to_carts"]),
                                "checkouts": _i(v["checkouts"]), "purchases": _i(p), "revenue": _m(v["revenue"]),
                                "engagement_rate": _rate(v["engaged_sessions"], s), "atc_rate": _rate(v["add_to_carts"], s),
                                "checkout_rate": _rate(v["checkouts"], s), "cvr": _rate(p, s, 5),
                                "revenue_per_session": _rate(v["revenue"], s, 2), "base_cvr": f"{base:.5f}",
                                "cvr_shrunk": f"{shr:.5f}", "cvr_index": _rate(shr, base, 3),
                                "enough": "true" if (p >= ENOUGH_PURCHASES and s >= ENOUGH_SESSIONS) else "false"})
    _write_csv(root / OUT_DIR / "segment_conversion.csv", SEGMENT_COLUMNS, out)
    return {"rows": len(out), "home_country": home, "window": [first, last], "recent_from": recent_from}


# ------------------------------------------------------------------ the warehouse (schema ga4)

WAREHOUSE_TABLES = {"traffic_daily": GA_DIR / "traffic_daily.csv", "funnel_daily": GA_DIR / "funnel_daily.csv",
                    "geo_daily": GA_DIR / "geo_daily.csv", "landing_pages": GA_DIR / "landing_pages.csv",
                    "reconciliation_weekly": OUT_DIR / "reconciliation_weekly.csv",
                    "segment_conversion": OUT_DIR / "segment_conversion.csv"}


def _stale(root: Path) -> bool:
    """True when the newest pull is newer than the landed traffic file (a pull saved but not landed yet)."""
    p = default_pull(root)
    t = root / GA_DIR / "traffic_daily.csv"
    return bool(p) and (not t.exists() or p.stat().st_mtime > t.stat().st_mtime)


def load_warehouse(root: Path, con=None) -> dict:
    """inputs/ga4/*.csv and outputs/ga4/*.csv -> ga4.* tables (replaced whole). Lands a newer pull first. A brand with
    no GA4 files gets {"skipped": ...} and no ga4 schema."""
    root = Path(root)
    if _stale(root):
        land(root)
    have = {n: root / p for n, p in WAREHOUSE_TABLES.items() if (root / p).exists() and (root / p).stat().st_size > 0}
    if not have:
        return {"skipped": "no GA4 data for this brand"}
    own = con is None
    if own:
        from core.memory import warehouse  # noqa: PLC0415
        con = warehouse.connect(root / "warehouse.duckdb")
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS ga4")
        out = {}
        for name, p in have.items():
            con.execute(f"CREATE OR REPLACE TABLE ga4.{name} AS SELECT * FROM read_csv(?, header=true, auto_detect=true, "
                        f"sample_size=-1, all_varchar=false)", [str(p)])
            out[f"ga4.{name}"] = con.execute(f"SELECT count(*) FROM ga4.{name}").fetchone()[0]
        return out
    finally:
        if own:
            con.close()


# ------------------------------------------------------------------ the Sources screen

def source_info(root: Path) -> dict:
    """What the Sources screen shows for web analytics: used, route, newest day, rows, files, notes."""
    root = Path(root)
    cfg = _yaml(root / "connections.yaml").get("web_analytics") or {}
    t = root / GA_DIR / "traffic_daily.csv"
    meta = {}
    if (root / GA_DIR / "pull_meta.json").exists():
        try:
            meta = json.loads((root / GA_DIR / "pull_meta.json").read_text(encoding="utf-8"))
        except ValueError:
            meta = {}
    used = bool(cfg) or t.exists()
    return {"used": used, "provider": str(cfg.get("provider") or ("ga4" if t.exists() else "")),
            "property_id": str(cfg.get("property_id") or meta.get("property") or ""),
            "newest": meta.get("to"), "pulled_at": meta.get("pulled_at"),
            "rows": sum((meta.get("rows") or {}).values()) if meta else None,
            "files": [str(GA_DIR / f"{n}.csv").replace("\\", "/") for n in ("traffic_daily", "funnel_daily", "geo_daily",
                                                                            "landing_pages")],
            "totals_ok": all(v.get("ok") for v in (meta.get("totals_check") or {}).values()) if meta else None}


def sources_entry(root: Path, con=None) -> dict:
    """The Sources screen lane for web analytics (core/console/sources.py), built on its _entry like the other lanes.
    Grey ("Not used") until the brand has a web_analytics block or landed GA4 files."""
    from core.console import sources as src  # noqa: PLC0415
    root = Path(root)
    si = source_info(root)
    used = si["used"]
    newest = si["newest"] if used else None
    old = (date.today() - date.fromisoformat(newest)).days if newest else None
    fresh = {"newest": newest, "label": ("up to " + newest) if newest else "nothing yet", "stale": bool(old and old > 8),
             "days_old": old, "stale_after_days": 8}
    rows = None
    if used:
        rows = si["rows"]
        if con is not None:
            try:
                rows = con.execute("SELECT count(*) FROM ga4.traffic_daily").fetchone()[0]
            except Exception:  # noqa: BLE001
                rows = si["rows"]
    pid = si["property_id"]
    detail = (f"Google Analytics 4 property {pid}, read in your signed-in browser tab (read only); the pull lands in "
              "inputs/ga4/") if used else "Not set: optional, for site visits, checkouts and purchases"
    notes = []
    if used:
        notes.append("Pull: python -m core.connect.ga4_ingest <brand> --browser-js, run the script in the GA4 tab, save "
                     "window.__aibGa4.text as inputs/source/ga4_pull.txt, then python -m core.connect.ga4_ingest <brand>.")
        if si["totals_ok"] is False:
            notes.append("The last pull did not add up to GA's own totals: pull again.")
        notes.append("Aggregates only: no user or click ids; landing pages without their query strings.")
    return src._entry("web_analytics", "web_analytics", "Web analytics (GA4)", used,  # noqa: SLF001
                      "browser" if used else "none", detail, fresh, rows,
                      [src._rel(root, *f.split("/")) for f in si["files"]] if used else [],  # noqa: SLF001
                      [f"ga4.{t}" for t in WAREHOUSE_TABLES] if used else [], False,
                      link=({"url": f"https://analytics.google.com/analytics/web/#/p{pid}/reports/intelligenthome",
                             "label": "Google Analytics"} if (used and pid.isdigit()) else None),
                      notes=notes)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.connect.ga4_ingest")
    ap.add_argument("brand_folder")
    ap.add_argument("--browser-js", action="store_true")
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--pull", help="the saved pull (.txt from the browser script); default: newest inputs/source/ga4_*")
    ap.add_argument("--load", action="store_true", help="load inputs/ga4 and outputs/ga4 into the warehouse")
    a = ap.parse_args(argv)
    root = Path(a.brand_folder).resolve()
    if a.browser_js:
        print(browser_js(root, date.fromisoformat(a.since) if a.since else None,
                         date.fromisoformat(a.until) if a.until else None))
        return 0
    if a.load:
        print(json.dumps(load_warehouse(root), indent=2, default=str))
        return 0
    print(json.dumps(land(root, Path(a.pull) if a.pull else None), indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
