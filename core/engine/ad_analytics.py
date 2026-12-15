"""Ad Analytics (PRD 21 section 2, ticket T4): what works, creative by creative, from the warehouse only.

Nothing here calls Meta or a model. Every number is read from the brand's warehouse (read-only), the creative library on
this computer (saved thumbnails, Gemini label files) and the brand's own files. A creative's numbers are the sum of
every ad that shows it (one Meta creative id); an ad with no creative row counts on its own ("ad:<id>").

    creatives(root, frm, to)          one tile per creative that spent in [frm, to]: numbers, tags, hover text, ads
    creative_detail(root, key, ...)   the drawer: daily trend, age x gender and placement split, ads, links
    combine(root, x, y, frm, to)      a heat grid of two dimensions (spend, ROAS, profit, orders per cell)
    dims(root)                        the dimensions, and which pairs Meta's data can answer (and why not)
    post_brief(root, key, ...)        "Make a brief from this": a card on the Agent Board (core.orchestrator.board)

Where each dimension comes from (only data the warehouse holds):

    format, creative type tag,        main.meta_creatives (format, copy), main.ad_elements (Gemini labels, when the ad
    hook style, offer, product,       was tagged), main.adset_audiences (audience type); numbers from ad x day rows of
    audience type                     main.meta_daily_insights in the chosen dates
    age, gender                       raw.meta_ad_monthly_by_age_gender: Meta gives these per ad by whole month, so the
                                      months the dates touch are used
    placement                         raw.meta_ad_lifetime_by_placement: per ad over its whole life, for the ads that
                                      spent in the dates (Meta's ad placement split is stored lifetime only)
    region                            raw.meta_campaign_monthly_by_region: per campaign by month. A campaign counts
                                      under an ad-level value only when all its ads that spent share that value
                                      ("Mixed" otherwise)

Meta cannot cross age or gender with placement or region, or region with placement, in one report: those pairs are
greyed with the reason. Hook rate = 3-second plays / impressions; hold rate = ThruPlays / 3-second plays. When the
chosen dates hold no 3-second plays for a creative, both come from its lifetime rows (marked "lifetime").

Profit after ads = Meta sales / break-even ROAS - spend (the break-even every screen uses, core/console/api.breakeven).
Answers are cached in this process by the data version (warehouse files, label files), the window and the arguments.
"""

from __future__ import annotations

import json
import re
import threading
from collections import OrderedDict
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

# ------------------------------------------------------------------ words

FORMAT = {"single_image": "Image", "image": "Image", "video": "Video", "carousel": "Carousel", "catalog_dpa": "Catalogue",
          "dynamic_creative": "Dynamic (several assets)", "unknown": "Unknown"}
# The text rules of the creative-intel skill (agents/d2c-meta-media-buyer/skills/creative-intel/scripts/creative_stats.py
# TRAITS), only those that say what kind of creative it is. Audience words (retargeting, prospecting) and the catalogue
# word are dimensions of their own; pearl and lab-grown are products. test_ad_analytics checks they stay the same.
TEXT_TAGS = {
    "festive": r"diwali|dhanteras|akshaya|navratri|karwa|valentine|mother'?s day|wedding|festive|raksha|onam|christmas|new year",
    "sale_offer": r"\bsale\b|% ?off|discount|eoss|bfcm|black friday|deal|offer|flat \d",
    "gift": r"\bgift",
    "gemstone_story": r"navaratna|navratna|birthstone|gemstone|ruby|emerald|turquoise|sapphire|nine.?gem|zodiac",
    "founder": r"founder",
    "ugc_creator": r"ugc|creator|influencer|testimonial|review",
    "new_launch": r"new (?:launch|arrival|collection)|launch",
    "price_or_emi": r"₹|rs\.?\s?\d|price|emi|starting at|under \d",
}
TAG_LABEL = {"festive": "Festive", "sale_offer": "Offer", "gift": "Gifting", "gemstone_story": "Gemstone story",
             "founder": "Founder ad", "ugc_creator": "UGC / review", "new_launch": "New launch", "price_or_emi": "Price shown",
             "product_demo": "Product demo"}
NO_TAG = "No tag"
HOOK = {"model_wearing": "Model wearing", "testimonial_review": "Testimonial", "text_question": "Text question",
        "product_closeup": "Product close-up", "hand_try_on": "Hand try-on", "pov_creator": "POV creator",
        "founder_or_maker": "Founder or maker", "unboxing": "Unboxing", "catalogue_grid": "Catalogue grid",
        "comparison": "Comparison"}
OFFER = {"percent_off": "% off", "flat_off": "Flat off", "free_shipping": "Free shipping",
         "sale_event_no_number": "Sale (no number)", "none": "No offer", "bogo": "Buy one get one", "gift_with_purchase": "Gift with purchase"}
OFFER_TEXT = [("% off", r"\d+\s?%\s?off|% ?off"), ("Flat off", r"flat\s?(?:₹|rs\.?)?\s?\d+|(?:₹|rs\.?)\s?\d+\s?off"),
              ("Free shipping", r"free (?:shipping|delivery)"), ("Sale (no number)", r"\bsale\b|discount|eoss|black friday|deal")]
FESTIVE_OCC = {"diwali_dhanteras", "akshaya_tritiya", "other_festival", "valentine", "rakhi", "end_of_season_sale"}
NOT_TAGGED = "Not tagged"
PLATFORM = {"facebook": "Facebook", "instagram": "Instagram", "audience_network": "Audience Network", "messenger": "Messenger",
            "whatsapp": "WhatsApp",
            "threads": "Threads"}

DIMS = {
    "age": {"label": "Age", "src": "demo", "help": "Meta's age split, per ad by whole month."},
    "gender": {"label": "Gender", "src": "demo", "help": "Meta's gender split, per ad by whole month."},
    "placement": {"label": "Placement", "src": "placement", "help": "Where the ad showed. Meta's ad placement split is stored over each ad's whole life."},
    "region": {"label": "Region", "src": "region", "help": "Meta's region split, per campaign by month."},
    "audience": {"label": "Audience type", "src": "ad", "help": "The ad set's audience: broad, interest, lookalike, retargeting, past buyers."},
    "format": {"label": "Creative format", "src": "ad", "help": "Image, video, carousel, catalogue or dynamic, from the creative Meta returned."},
    "tag": {"label": "Creative type", "src": "ad", "multi": True,
            "help": "Festive, offer, gifting, founder ad, UGC, product demo… from the ad's own words and, when tagged, Gemini's labels. An ad with two tags counts in both."},
    "hook": {"label": "Hook style", "src": "ad", "help": "How the first seconds open, from Gemini's labels. Untagged ads show as Not tagged."},
    "offer": {"label": "Offer", "src": "ad", "help": "The offer in the creative: Gemini's label when tagged, else read from the ad's text."},
    "product": {"label": "Product", "src": "ad", "help": "The product the ad or campaign name points to; Mixed when it names none or several."},
    "budget": {"label": "Budget type", "src": "ad", "help": "CBO (campaign budget), ABO (ad set budget) or Advantage+ shopping, from the campaign."},
    "objective": {"label": "Objective", "src": "ad", "help": "The campaign's objective: sales, traffic, engagement, awareness."},
    "funnel": {"label": "Funnel stage", "src": "ad", "help": "Prospecting, middle, retargeting or past buyers, from the ad set's audience."},
    "angle": {"label": "Angle", "src": "ad", "help": "The reason to buy the ad leads with, from Gemini's labels. Untagged ads show as Not tagged."},
    "talent": {"label": "Who is in it", "src": "ad", "help": "Creator, family, hands only or no person, from Gemini's labels."},
    "length": {"label": "Video length", "src": "ad", "help": "How long the video runs, in buckets. Images and carousels show as Not a video."},
}
BUDGET = {"AUTOMATED_SHOPPING_ADS": "Advantage+ shopping"}
OBJECTIVE = {"OUTCOME_SALES": "Sales", "CONVERSIONS": "Sales", "PRODUCT_CATALOG_SALES": "Catalogue sales", "OUTCOME_TRAFFIC": "Traffic",
             "LINK_CLICKS": "Traffic", "OUTCOME_ENGAGEMENT": "Engagement", "OUTCOME_AWARENESS": "Awareness", "OUTCOME_LEADS": "Leads",
             "OUTCOME_APP_PROMOTION": "App installs"}
FUNNEL = {"tof": "Prospecting (TOF)", "mof": "Middle (MOF)", "bof": "Retargeting (BOF)", "mof+bof": "Middle and retargeting",
          "retention": "Past buyers"}
TALENT = {"none": "No person", "hands_only": "Hands only"}


def _words(v) -> str:
    """snake_case label -> "Sentence case"."""
    t = _s(v).replace("_", " ").strip()
    return t[:1].upper() + t[1:] if t else ""


def _budget(c: dict) -> str:
    if _s(c.get("smart_promotion_type")).upper() in BUDGET:
        return BUDGET[_s(c.get("smart_promotion_type")).upper()]
    lvl = _s(c.get("budget_level")).upper()
    if lvl.startswith("CBO") or lvl == "CAMPAIGN":
        return "CBO"
    if lvl.startswith("ABO") or lvl == "ADSET":
        return "ABO"
    if c:
        return "CBO" if (_f(c.get("daily_budget")) or _f(c.get("lifetime_budget"))) else "ABO"
    return "Unknown"


def _length(video: bool, raw) -> str:
    if not video:
        return "Not a video"
    m = re.search(r"\d+(?:\.\d+)?", _s(raw))
    if not m:
        return "Video, length unknown"
    sec = float(m.group(0))
    return "Under 15s" if sec < 15 else "15 to 30s" if sec <= 30 else "31 to 60s" if sec <= 60 else "Over 60s"
CANT = {
    frozenset({"demo", "placement"}): "Meta can't split one report by age or gender and by placement at the same time.",
    frozenset({"demo", "region"}): "Meta can't split one report by region and by age or gender at the same time.",
    frozenset({"placement", "region"}): "Meta can't split one report by region and by placement at the same time.",
}
TOP = 12                    # rows and columns a grid shows; the rest are summed into "Other"
THIN_SHARE = 0.02           # a cell under 2% of the grid's spend is dimmed
THIN_ORDERS = 3             # ... and so is one with under 3 orders (a ROAS on 1 or 2 orders is mostly luck)
TEXT_MAX = 400              # characters of copy, headline and transcript a tile carries (the drawer has it all)

# ------------------------------------------------------------------ cache

_CACHE: OrderedDict = OrderedDict()
_LOCK = threading.Lock()
_MAX = 64


def _stamp(p: Path):
    try:
        st = p.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def data_version(root: Path) -> tuple:
    """What the answers depend on: the warehouse files, the label files, the creative library index, the connection
    (account id) and the cost files behind break-even."""
    root = Path(root)
    lib = root / "creative_library"
    return tuple(_stamp(p) for p in (root / "warehouse.duckdb", root / "warehouse.duckdb.wal", lib / "tags", lib / "manifest.csv",
                                     lib / "media" / "media_index.csv", root / "connections.yaml", root / "brand_brain.json"))


def _cached(key: tuple, fn):
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    val = fn()
    with _LOCK:
        _CACHE[key] = val
        while len(_CACHE) > _MAX:
            _CACHE.popitem(last=False)
    return val


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


# ------------------------------------------------------------------ small helpers

def _ro(root: Path):
    from core.memory.read_scope import ro
    return ro(Path(root) / "warehouse.duckdb")


def _tables(con) -> set[str]:
    return {f"{s}.{t}" for s, t in con.execute("SELECT table_schema, table_name FROM information_schema.tables").fetchall()}


def _cols(con, schema: str, table: str) -> set[str]:
    return {r[0] for r in con.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = ? AND table_name = ?",
                                      [schema, table]).fetchall()}


def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if x != x else x


def _r(v, n=2):
    x = _f(v)
    return None if x is None else round(x, n)


def _i(v):
    x = _f(v)
    return None if x is None else int(round(x))


def _div(a, b):
    a, b = _f(a), _f(b)
    return a / b if a is not None and b else None


def _s(v) -> str:
    if v is None:
        return ""
    s = str(v)
    return "" if s in ("None", "nan", "NaN", "<NA>") else s


def _clip(s: str, n: int = TEXT_MAX) -> str:
    s = re.sub(r"\s+", " ", _s(s)).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def breakeven(root: Path) -> float | None:
    try:
        from core.console import api
        be = api.breakeven(Path(root))
        return float(be) if be else None
    except Exception:
        return None


def _profit(value, spend, be):
    v, s = _f(value) or 0.0, _f(spend) or 0.0
    return v / be - s if be else None


def last_day(con) -> str | None:
    d = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level = 'ad' AND spend > 0").fetchone()[0]
    return str(d)[:10] if d else None


def window(con, frm: str | None, to: str | None, days: int = 7) -> tuple[str, str]:
    """[frm, to] as asked, else the last `days` days that hold ad rows."""
    def ok(x):
        try:
            return str(date.fromisoformat(str(x)[:10]))
        except (TypeError, ValueError):
            return None
    frm, to = ok(frm), ok(to)
    if frm and to:
        return (frm, to) if frm <= to else (to, frm)
    last = last_day(con) or str(date.today())
    to = to or last
    return str(date.fromisoformat(to) - timedelta(days=days - 1)), to


def _months(frm: str, to: str) -> tuple[str, str]:
    return frm[:7], to[:7]


def _account(root: Path) -> str:
    try:
        from core.connect import connections
        return str((connections.load(Path(root)).get("meta") or {}).get("account_id") or "").removeprefix("act_")
    except Exception:
        return ""


# ------------------------------------------------------------------ what each ad is (cached per data version)

def _labels(root: Path, assets: set[str]) -> dict[str, dict]:
    """Gemini label files (creative_library/tags/<asset>.json): transcript and summary, per asset id."""
    d = Path(root) / "creative_library" / "tags"
    out = {}
    for a in assets:
        p = d / f"{a}.json"
        if a and p.is_file():
            try:
                j = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out[a] = {"transcript": _s(j.get("transcript")), "summary": _s(j.get("summary"))}
    return out


def _text_tags(blob: str) -> list[str]:
    t = blob.lower()
    return [k for k, rx in TEXT_TAGS.items() if re.search(rx, t)]


def _ai_tags(e: dict) -> list[str]:
    """Creative type tags Gemini's labels add (main.ad_elements el_* columns)."""
    out = []
    talent, prod, hook = _s(e.get("el_talent")), _s(e.get("el_production")), _s(e.get("el_hook_type"))
    offer, angle, occ = _s(e.get("el_offer_type")), _s(e.get("el_angle")), _s(e.get("el_occasion"))
    if talent == "founder_or_staff" or hook == "founder_or_maker":
        out.append("founder")
    if talent == "creator_ugc" or prod == "ugc_phone" or hook in ("pov_creator", "testimonial_review"):
        out.append("ugc_creator")
    if hook in ("product_closeup", "hand_try_on", "unboxing", "comparison"):
        out.append("product_demo")
    if offer and offer != "none":
        out.append("sale_offer")
    if angle == "gift" or occ == "gifting_general":
        out.append("gift")
    if angle == "festive_tradition" or occ in FESTIVE_OCC:
        out.append("festive")
    if angle == "newness_launch":
        out.append("new_launch")
    if str(e.get("el_price_shown")).lower() == "true":
        out.append("price_or_emi")
    return out


def _offer_of(e: dict, blob: str) -> str:
    g = _s(e.get("el_offer_type"))
    if g:
        return OFFER.get(g, g.replace("_", " ").capitalize())
    t = blob.lower()
    for label, rx in OFFER_TEXT:
        if re.search(rx, t):
            return label
    return "No offer"


def ad_attrs(root: Path) -> dict[str, dict]:
    """ad id -> what it is: creative key, format, tags, hook, offer, product, audience, names, copy, asset ids.
    Every ad the warehouse knows (structure, creatives, labels), cached per data version."""
    root = Path(root)
    return _cached(("attrs", str(root.resolve()), data_version(root)), lambda: _ad_attrs(root))


def _ad_attrs(root: Path) -> dict[str, dict]:
    con = _ro(root)
    try:
        T = _tables(con)
        cre = pd.DataFrame()
        if "main.meta_creatives" in T:
            cre = con.execute("SELECT * FROM main.meta_creatives").df()
        rawc = pd.DataFrame()
        if "raw.meta_creatives" in T:
            rc = _cols(con, "raw", "meta_creatives")
            want = [c for c in ("ad_id", "page_id", "effective_object_story_id", "creative_name") if c in rc]
            if "ad_id" in want:
                rawc = con.execute(f"SELECT {', '.join(want)} FROM raw.meta_creatives").df()
        ads = pd.DataFrame()
        if "raw.meta_ads" in T:
            ac = _cols(con, "raw", "meta_ads")
            want = [c for c in ("ad_id", "ad_name", "adset_id", "adset_name", "campaign_id", "campaign_name", "effective_status",
                                "creative_id") if c in ac]
            ads = con.execute(f"SELECT {', '.join(want)} FROM raw.meta_ads").df()
        el = con.execute("SELECT * FROM main.ad_elements").df() if "main.ad_elements" in T else pd.DataFrame()
        aud = pd.DataFrame()
        if "main.adset_audiences" in T:
            want = [c for c in ("adset_id", "audience_type", "funnel_stage") if c in _cols(con, "main", "adset_audiences")]
            aud = con.execute(f"SELECT {', '.join(want)} FROM main.adset_audiences").df()
        camps = pd.DataFrame()
        if "raw.meta_campaigns" in T:
            cc = _cols(con, "raw", "meta_campaigns")
            want = [c for c in ("campaign_id", "budget_level", "smart_promotion_type", "objective", "daily_budget", "lifetime_budget")
                    if c in cc]
            if "campaign_id" in want:
                camps = con.execute(f"SELECT {', '.join(want)} FROM raw.meta_campaigns").df()
    finally:
        con.close()
    try:
        from core.engine.products import focus_from_name, matchers
        ms = matchers(root)
    except Exception:
        ms, focus_from_name = [], None
    rows: dict[str, dict] = {}
    for df in (ads, cre):
        for r in df.to_dict("records") if len(df) else []:
            a = _s(r.get("ad_id"))
            if not a:
                continue
            cur = rows.setdefault(a, {})
            for k, v in r.items():
                if _s(v) and not _s(cur.get(k)):
                    cur[k] = v
    for df in (rawc,):
        for r in df.to_dict("records") if len(df) else []:
            a = _s(r.get("ad_id"))
            if a in rows:
                for k, v in r.items():
                    if _s(v) and not _s(rows[a].get(k)):
                        rows[a][k] = v
    els = {_s(r.get("ad_id")): r for r in el.to_dict("records")} if len(el) else {}
    auds = {_s(r.get("adset_id")): _s(r.get("audience_type")) for r in aud.to_dict("records")} if len(aud) else {}
    funnels = {_s(r.get("adset_id")): _s(r.get("funnel_stage")) for r in aud.to_dict("records")} if len(aud) else {}
    cmap = {_s(r.get("campaign_id")): r for r in camps.to_dict("records")} if len(camps) else {}
    out = {}
    for a, r in rows.items():
        e = els.get(a, {})
        blob = " | ".join(_s(r.get(k)) for k in ("ad_name", "campaign_name", "primary_text", "headline", "description"))
        tags = list(dict.fromkeys(_text_tags(blob) + _ai_tags(e)))
        hit = focus_from_name(" | ".join(_s(r.get(k)) for k in ("ad_name", "campaign_name", "headline")), ms) if focus_from_name else None
        fmt_raw = _s(r.get("format")) or "unknown"
        vids = [v for v in re.split(r"[;,|\s]+", _s(r.get("video_ids"))) if v]
        cid = _s(r.get("creative_id"))
        at = auds.get(_s(r.get("adset_id")), "")
        out[a] = {
            "key": cid or f"ad:{a}", "creative_id": cid, "ad_name": _s(r.get("ad_name")), "campaign_id": _s(r.get("campaign_id")),
            "campaign_name": _s(r.get("campaign_name")), "adset_id": _s(r.get("adset_id")), "adset_name": _s(r.get("adset_name")),
            "status": _s(r.get("effective_status")), "format": FORMAT.get(fmt_raw, fmt_raw.replace("_", " ").capitalize()),
            "video": fmt_raw == "video" or bool(vids) or (_f(r.get("n_videos")) or 0) > 0,
            "tags": [TAG_LABEL[t] for t in tags], "hook": HOOK.get(_s(e.get("el_hook_type")), _s(e.get("el_hook_type")).replace("_", " ").capitalize()) or NOT_TAGGED,
            "offer": _offer_of(e, blob), "product": hit[1] if hit else "Mixed / catalogue",
            "audience": _words(at) if at else "Unknown", "tagged": bool(_s(e.get("el_hook_type")) or _s(e.get("el_angle"))),
            "budget": _budget(cmap.get(_s(r.get("campaign_id")), {})),
            "objective": OBJECTIVE.get(_s((cmap.get(_s(r.get("campaign_id"))) or {}).get("objective")).upper())
            or _words(_s((cmap.get(_s(r.get("campaign_id"))) or {}).get("objective")).lower().replace("outcome_", "")) or "Unknown",
            "funnel": FUNNEL.get(funnels.get(_s(r.get("adset_id")), "").lower()) or _words(funnels.get(_s(r.get("adset_id")), "")) or "Unknown",
            "angle": _words(e.get("el_angle")) or NOT_TAGGED,
            "talent": TALENT.get(_s(e.get("el_talent")).lower()) or _words(e.get("el_talent")) or NOT_TAGGED,
            "length": _length(fmt_raw == "video" or bool(vids) or (_f(r.get("n_videos")) or 0) > 0,
                              _s(r.get("video_lengths_s")) or _s(e.get("video_lengths_s"))),
            "primary_text": _s(r.get("primary_text")), "headline": _s(r.get("headline")), "cta": _s(r.get("cta")),
            "destination_url": _s(r.get("destination_url")), "thumbnail_url": _s(r.get("thumbnail_url")) or _s(r.get("image_url")),
            "video_ids": vids, "asset_id": _s(e.get("asset_id")), "page_id": _s(r.get("page_id")),
            "story_id": _s(r.get("effective_object_story_id")),
        }
    return out


# ------------------------------------------------------------------ numbers per ad in the window

AD_SQL = """
SELECT CAST(ad_id AS VARCHAR) AS ad_id, arg_max(entity_name, date) AS ad_name,
       any_value(CAST(adset_id AS VARCHAR)) AS adset_id, any_value(CAST(campaign_id AS VARCHAR)) AS campaign_id,
       sum(CAST(spend AS DOUBLE)) AS spend, sum(impressions) AS imp, sum(link_clicks) AS clicks, sum(purchases) AS orders,
       sum(CAST(purchase_value AS DOUBLE)) AS value, sum(video_3s_plays) AS v3, sum(thruplays) AS thru,
       sum(frequency * CAST(spend AS DOUBLE)) / NULLIF(sum(CASE WHEN frequency IS NOT NULL THEN CAST(spend AS DOUBLE) END), 0) AS freq
FROM main.meta_daily_insights WHERE level = 'ad' AND date BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
GROUP BY 1 HAVING sum(CAST(spend AS DOUBLE)) > 0
"""


def _ads_window(con, frm: str, to: str) -> pd.DataFrame:
    return con.execute(AD_SQL, [frm, to]).df()


def _lifetime_video(con, ads: list[str]) -> pd.DataFrame:
    """Lifetime 3-second plays, ThruPlays and impressions per ad (Meta's age x gender lifetime rows), for hook and hold
    when the window's day rows hold no 3-second plays."""
    if not ads or "raw.meta_ad_lifetime_by_age_gender" not in _tables(con):
        return pd.DataFrame(columns=["ad_id", "v3", "thru", "imp"])
    c = _cols(con, "raw", "meta_ad_lifetime_by_age_gender")
    v3 = "video_3s_plays_derived" if "video_3s_plays_derived" in c else ("video_3s_plays" if "video_3s_plays" in c else None)
    if not v3:
        return pd.DataFrame(columns=["ad_id", "v3", "thru", "imp"])
    th = "TRY_CAST(NULLIF(thruplays, '') AS DOUBLE)" if "thruplays" in c else "NULL"
    q = (f"SELECT CAST(ad_id AS VARCHAR) ad_id, sum(TRY_CAST(NULLIF({v3}, '') AS DOUBLE)) v3, sum({th}) thru, "
         "sum(TRY_CAST(NULLIF(impressions, '') AS DOUBLE)) imp FROM raw.meta_ad_lifetime_by_age_gender "
         "WHERE CAST(ad_id AS VARCHAR) IN (SELECT unnest(?)) GROUP BY 1")
    return con.execute(q, [ads]).df()


def _launch(con, ads: list[str]) -> pd.DataFrame:
    """Each ad's first spend day and its clicks and impressions over its first 14 days (for the fatigue flag)."""
    if not ads:
        return pd.DataFrame(columns=["ad_id", "d0", "clicks", "imp"])
    return con.execute("""
        WITH f AS (SELECT CAST(ad_id AS VARCHAR) ad_id, min(date) d0 FROM main.meta_daily_insights
                   WHERE level = 'ad' AND spend > 0 AND CAST(ad_id AS VARCHAR) IN (SELECT unnest(?)) GROUP BY 1)
        SELECT f.ad_id, any_value(f.d0) d0, sum(m.link_clicks) clicks, sum(m.impressions) imp
        FROM f JOIN main.meta_daily_insights m ON m.level = 'ad' AND CAST(m.ad_id AS VARCHAR) = f.ad_id
             AND m.date BETWEEN f.d0 AND f.d0 + 13
        GROUP BY 1""", [ads]).df()


def _daily(con, ads: list[str], frm: str, to: str) -> pd.DataFrame:
    return con.execute("""
        SELECT date, sum(CAST(spend AS DOUBLE)) spend, sum(CAST(purchase_value AS DOUBLE)) AS value, sum(purchases) orders,
               sum(impressions) imp, sum(link_clicks) clicks, sum(video_3s_plays) v3, sum(thruplays) thru
        FROM main.meta_daily_insights WHERE level = 'ad' AND CAST(ad_id AS VARCHAR) IN (SELECT unnest(?))
             AND date BETWEEN CAST(? AS DATE) AND CAST(? AS DATE) GROUP BY 1 ORDER BY 1""", [ads, frm, to]).df()


def _days(frm: str, to: str) -> list[str]:
    a, b = date.fromisoformat(frm), date.fromisoformat(to)
    return [str(a + timedelta(days=i)) for i in range((b - a).days + 1)]


def _rates(spend, imp, clicks, freq):
    return {"ctr": _r(_div(clicks, imp), 4), "cpm": _r(_div((_f(spend) or 0) * 1000, imp), 0), "frequency": _r(freq, 2)}


def _video_rates(window_v3, window_thru, window_imp, lt: dict | None):
    """(hook, hold, basis): the window's own plays when it has any, else lifetime, else none."""
    if (_f(window_v3) or 0) > 0:
        return _r(_div(window_v3, window_imp), 4), _r(_div(window_thru, window_v3), 4), "window"
    if lt and (_f(lt.get("v3")) or 0) > 0:
        return _r(_div(lt["v3"], lt["imp"]), 4), _r(_div(lt.get("thru"), lt["v3"]), 4), "lifetime"
    return None, None, None


def _fatigue(to: str, first_day, launch_clicks, launch_imp, clicks, imp, freq) -> dict | None:
    """Fatigued when the creative is 3+ weeks old and its click rate in the window is 30% or more below its first two
    weeks (both on 3,000+ impressions), or its average daily frequency is 4 or more with a falling click rate."""
    if first_day is None or pd.isna(first_day):
        return None
    age = (date.fromisoformat(to) - pd.Timestamp(first_day).date()).days
    c0, c1 = _div(launch_clicks, launch_imp), _div(clicks, imp)
    if age < 21 or (_f(launch_imp) or 0) < 3000 or (_f(imp) or 0) < 3000 or not c0 or c1 is None:
        return {"flag": False, "days_live": age}
    drop = 1 - c1 / c0
    flag = drop >= 0.30 or ((_f(freq) or 0) >= 4 and drop > 0.1)
    why = (f"Click rate {drop:.0%} below its first two weeks" if drop >= 0.30 else
           f"Seen {freq:.1f} times a day on average and click rate down {drop:.0%}" if flag else None)
    return {"flag": bool(flag), "days_live": age, "ctr_launch": _r(c0, 4), "ctr_now": _r(c1, 4), "why": why}


# ------------------------------------------------------------------ creatives

def creatives(root: Path, frm: str | None = None, to: str | None = None) -> dict:
    root = Path(root)
    con = _ro(root)
    try:
        frm, to = window(con, frm, to)
        as_of = last_day(con)
    finally:
        con.close()
    return _cached(("creatives", str(root.resolve()), data_version(root), frm, to), lambda: _creatives(root, frm, to, as_of))


def _group(ads: pd.DataFrame, attrs: dict) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for r in ads.to_dict("records"):
        a = attrs.get(r["ad_id"]) or {"key": f"ad:{r['ad_id']}"}
        groups.setdefault(a["key"], []).append(r)
    return groups


def _thumbs(root: Path, ad_ids: list[str], attrs: dict) -> dict[str, str]:
    """ad id -> a saved image of it on this computer (served by GET /api/desk/creative/thumb)."""
    try:
        from core.console import explain
        man, files = explain._manifest(root), explain._asset_files(root)
    except Exception:
        return {}
    out = {}
    for a in ad_ids:
        at = attrs.get(a) or {}
        try:
            hit = explain._thumb_file(root, a, {"video_ids": ",".join(at.get("video_ids") or []), "asset_id": at.get("asset_id")}, man, files)
        except Exception:
            hit = None
        if hit:
            out[a] = explain._thumb_url(hit[0], a)
    return out


def _creatives(root: Path, frm: str, to: str, as_of: str | None) -> dict:
    attrs = ad_attrs(root)
    be = breakeven(root)
    con = _ro(root)
    try:
        ads = _ads_window(con, frm, to)
        ids = list(ads.ad_id) if len(ads) else []
        lt = {r["ad_id"]: r for r in _lifetime_video(con, ids).to_dict("records")}
        la = {r["ad_id"]: r for r in _launch(con, ids).to_dict("records")}
        days = _days(frm, to)
        spark = {}
        if ids and len(days) <= 92:
            d = con.execute("""SELECT CAST(ad_id AS VARCHAR) ad_id, CAST(date AS VARCHAR) d, sum(CAST(spend AS DOUBLE)) s
                               FROM main.meta_daily_insights WHERE level = 'ad' AND CAST(ad_id AS VARCHAR) IN (SELECT unnest(?))
                               AND date BETWEEN CAST(? AS DATE) AND CAST(? AS DATE) GROUP BY 1, 2""", [ids, frm, to]).fetchall()
            for a, dd, s in d:
                spark.setdefault(a, {})[dd[:10]] = s or 0
    finally:
        con.close()
    groups = _group(ads, attrs)
    pick = {k: max(rs, key=lambda r: r["spend"] or 0)["ad_id"] for k, rs in groups.items()}
    thumbs = _thumbs(root, list(pick.values()), attrs)
    labels = _labels(root, {(attrs.get(a) or {}).get("asset_id") or "" for a in pick.values()})
    tiles = []
    for k, rs in groups.items():
        top = pick[k]
        at = attrs.get(top) or {}
        S = {c: sum(_f(r.get(c)) or 0 for r in rs) for c in ("spend", "imp", "clicks", "orders", "value", "v3", "thru")}
        fw = sum((_f(r.get("freq")) or 0) * (_f(r.get("spend")) or 0) for r in rs if _f(r.get("freq")) is not None)
        fs = sum(_f(r.get("spend")) or 0 for r in rs if _f(r.get("freq")) is not None)
        freq = fw / fs if fs else None
        video = any((attrs.get(r["ad_id"]) or {}).get("video") for r in rs)
        ltv = None
        if video:
            ltv = {c: sum(_f((lt.get(r["ad_id"]) or {}).get(c)) or 0 for r in rs) for c in ("v3", "thru", "imp")}
        hook, hold, basis = _video_rates(S["v3"], S["thru"], S["imp"], ltv) if video else (None, None, None)
        firsts = [la[r["ad_id"]]["d0"] for r in rs if r["ad_id"] in la and la[r["ad_id"]].get("d0") is not None]
        fat = _fatigue(to, min(firsts) if firsts else None, sum(_f((la.get(r["ad_id"]) or {}).get("clicks")) or 0 for r in rs),
                       sum(_f((la.get(r["ad_id"]) or {}).get("imp")) or 0 for r in rs), S["clicks"], S["imp"], freq)
        roas = _div(S["value"], S["spend"])
        tags = list(dict.fromkeys(t for r in rs for t in (attrs.get(r["ad_id"]) or {}).get("tags", [])))
        lab = labels.get(at.get("asset_id") or "") or {}
        ad_list = sorted(rs, key=lambda r: -(r["spend"] or 0))
        tile = {
            "key": k, "creative_id": at.get("creative_id") or None, "name": at.get("ad_name") or rs[0].get("ad_name") or k,
            "format": at.get("format") or "Unknown", "video": video, "tags": tags, "hook": at.get("hook") or NOT_TAGGED,
            "offer": at.get("offer"), "product": at.get("product"), "tagged": bool(at.get("tagged")),
            "thumb": thumbs.get(top) or None, "thumb_remote": None if thumbs.get(top) else (at.get("thumbnail_url") or None),
            "spend": _r(S["spend"], 0), "orders": _r(S["orders"], 1), "value": _r(S["value"], 0), "roas": _r(roas, 2),
            "profit": _r(_profit(S["value"], S["spend"], be), 0), "impressions": _i(S["imp"]), "clicks": _i(S["clicks"]),
            **_rates(S["spend"], S["imp"], S["clicks"], freq),
            "hook_rate": hook, "hold_rate": hold, "video_basis": basis, "fatigue": fat,
            "text": _clip(at.get("primary_text")), "headline": _clip(at.get("headline"), 160),
            "transcript": _clip(lab.get("transcript")) or None,
            "n_ads": len(rs), "n_campaigns": len({r.get("campaign_id") for r in rs}),
            "ads": [{"id": r["ad_id"], "name": (attrs.get(r["ad_id"]) or {}).get("ad_name") or r.get("ad_name"),
                     "campaign": (attrs.get(r["ad_id"]) or {}).get("campaign_name") or "", "spend": _r(r["spend"], 0)}
                    for r in ad_list[:6]],
        }
        if spark and len(days) <= 31:
            tile["d"] = [round(sum((spark.get(r["ad_id"]) or {}).get(d, 0) for r in rs)) for d in days]
        tiles.append(tile)
    tiles.sort(key=lambda t: -(t["spend"] or 0))
    tot_s = sum(t["spend"] or 0 for t in tiles)
    tot_v = sum(t["value"] or 0 for t in tiles)
    tot_o = sum(t["orders"] or 0 for t in tiles)
    return {"from": frm, "to": to, "as_of": as_of, "days": days if len(days) <= 31 else None, "breakeven_roas": be,
            "totals": {"spend": round(tot_s), "value": round(tot_v), "orders": round(tot_o, 1), "roas": _r(_div(tot_v, tot_s), 2),
                       "profit": _r(_profit(tot_v, tot_s, be), 0), "creatives": len(tiles),
                       "above_be": sum(1 for t in tiles if be and (t["roas"] or 0) >= be),
                       "fatigued": sum(1 for t in tiles if (t.get("fatigue") or {}).get("flag")),
                       "tagged_share": _r(_div(sum(t["spend"] or 0 for t in tiles if t["tagged"]), tot_s), 3)},
            "links": links(root, attrs), "creatives": tiles, "dims": dims(root)}


def links(root: Path, attrs: dict | None = None) -> dict:
    """The brand's Meta Ad Library page (its Facebook page id) and the Ads Manager account."""
    attrs = attrs if attrs is not None else ad_attrs(root)
    pages: dict[str, int] = {}
    for a in attrs.values():
        if a.get("page_id"):
            pages[a["page_id"]] = pages.get(a["page_id"], 0) + 1
    page = max(pages, key=pages.get) if pages else None
    acct = _account(root)
    return {"ad_library": (f"https://www.facebook.com/ads/library/?active_status=all&ad_type=all&country=ALL&view_all_page_id={page}"
                           if page else None),
            "ads_manager": f"https://adsmanager.facebook.com/adsmanager/manage/ads?act={acct}" if acct else None}


def _ad_links(root: Path, ad_id: str, at: dict) -> dict:
    acct = _account(root)
    story = at.get("story_id") or ""
    return {"ads_manager": (f"https://adsmanager.facebook.com/adsmanager/manage/ads?act={acct}&selected_ad_ids={ad_id}"
                            if acct else None),
            "post": f"https://www.facebook.com/{story}" if re.fullmatch(r"\d+_\d+", story) else None}


# ------------------------------------------------------------------ one creative (the drawer)

def creative_detail(root: Path, key: str, frm: str | None = None, to: str | None = None) -> dict:
    root = Path(root)
    key = str(key or "").strip()
    if not re.fullmatch(r"(ad:)?\d{3,30}", key):
        raise ValueError("bad creative key")
    con = _ro(root)
    try:
        frm, to = window(con, frm, to)
    finally:
        con.close()
    return _cached(("detail", str(root.resolve()), data_version(root), key, frm, to), lambda: _detail(root, key, frm, to))


def _detail(root: Path, key: str, frm: str, to: str) -> dict:
    attrs = ad_attrs(root)
    ads = [a for a, at in attrs.items() if at["key"] == key] or ([key[3:]] if key.startswith("ad:") else [])
    if not ads:
        raise ValueError("no such creative")
    be = breakeven(root)
    lo = min(frm, str(date.fromisoformat(to) - timedelta(days=27)))   # at least 4 weeks of trend
    con = _ro(root)
    try:
        T = _tables(con)
        daily = _daily(con, ads, lo, to)
        per_ad = con.execute("""SELECT CAST(ad_id AS VARCHAR) ad_id, sum(CAST(spend AS DOUBLE)) spend, sum(purchases) orders,
                                sum(CAST(purchase_value AS DOUBLE)) AS value FROM main.meta_daily_insights WHERE level = 'ad'
                                AND CAST(ad_id AS VARCHAR) IN (SELECT unnest(?)) AND date BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
                                GROUP BY 1""", [ads, frm, to]).df()
        m0, m1 = _months(frm, to)
        ag, ag_basis = pd.DataFrame(), None
        if "raw.meta_ad_monthly_by_age_gender" in T:
            ag = con.execute("""SELECT age, gender, sum(TRY_CAST(NULLIF(spend,'') AS DOUBLE)) spend,
                                sum(TRY_CAST(NULLIF(purchases,'') AS DOUBLE)) orders, sum(TRY_CAST(NULLIF(purchase_value,'') AS DOUBLE)) AS value
                                FROM raw.meta_ad_monthly_by_age_gender WHERE CAST(ad_id AS VARCHAR) IN (SELECT unnest(?))
                                AND month BETWEEN ? AND ? GROUP BY 1, 2""", [ads, m0, m1]).df()
            ag_basis = f"months {m0} to {m1}" if m0 != m1 else f"month {m0}"
        if (ag.empty or not (ag.spend.fillna(0) > 0).any()) and "raw.meta_ad_lifetime_by_age_gender" in T:
            ag = con.execute("""SELECT age, gender, sum(TRY_CAST(NULLIF(spend,'') AS DOUBLE)) spend,
                                sum(TRY_CAST(NULLIF(purchases,'') AS DOUBLE)) orders, sum(TRY_CAST(NULLIF(purchase_value,'') AS DOUBLE)) AS value
                                FROM raw.meta_ad_lifetime_by_age_gender WHERE CAST(ad_id AS VARCHAR) IN (SELECT unnest(?))
                                GROUP BY 1, 2""", [ads]).df()
            ag_basis = "lifetime"
        pl = pd.DataFrame()
        if "raw.meta_ad_lifetime_by_placement" in T:
            pl = con.execute("""SELECT publisher_platform pp, platform_position pos, sum(TRY_CAST(NULLIF(spend,'') AS DOUBLE)) spend,
                                sum(TRY_CAST(NULLIF(purchases,'') AS DOUBLE)) orders, sum(TRY_CAST(NULLIF(purchase_value,'') AS DOUBLE)) AS value
                                FROM raw.meta_ad_lifetime_by_placement WHERE CAST(ad_id AS VARCHAR) IN (SELECT unnest(?))
                                GROUP BY 1, 2""", [ads]).df()
        pl_cover = _cover(con, ads, float(pl.spend.fillna(0).sum()) if len(pl) else 0.0)
    finally:
        con.close()

    def split(df, label):
        if df.empty:
            return []
        rows = []
        for r in df.to_dict("records"):
            sp = _f(r.get("spend")) or 0
            if sp <= 0:
                continue
            rows.append({"label": label(r), "spend": _r(sp, 0), "orders": _r(r.get("orders"), 1), "roas": _r(_div(r.get("value"), sp), 2),
                         "profit": _r(_profit(r.get("value"), sp, be), 0)})
        g = {}
        for x in rows:   # labels that coincide (an unknown gender, a position Meta names twice) are added together
            y = g.setdefault(x["label"], {"label": x["label"], "spend": 0, "orders": 0, "value": 0})
            y["spend"] += x["spend"] or 0
            y["orders"] += x["orders"] or 0
            y["value"] += (x["roas"] or 0) * (x["spend"] or 0)
        out = [{"label": k, "spend": round(v["spend"]), "orders": round(v["orders"], 1), "roas": _r(_div(v["value"], v["spend"]), 2),
                "profit": _r(_profit(v["value"], v["spend"], be), 0)} for k, v in g.items()]
        return sorted(out, key=lambda x: -x["spend"])[:16]

    spent = per_ad.set_index("ad_id").to_dict("index") if len(per_ad) else {}
    top = max(ads, key=lambda a: _f((spent.get(a) or {}).get("spend")) or 0)
    at = attrs.get(top) or {}
    lab = _labels(root, {at.get("asset_id") or ""}).get(at.get("asset_id") or "") or {}
    ad_rows = []
    for a in ads:
        x = attrs.get(a) or {}
        s = spent.get(a) or {}
        if not (_f(s.get("spend")) or 0) and len(ads) > 12:
            continue
        ad_rows.append({"id": a, "name": x.get("ad_name"), "campaign": x.get("campaign_name"), "adset": x.get("adset_name"),
                        "status": x.get("status") or None, "spend": _r(s.get("spend"), 0), "orders": _r(s.get("orders"), 1),
                        "roas": _r(_div(s.get("value"), s.get("spend")), 2), "links": _ad_links(root, a, x)})
    ad_rows.sort(key=lambda r: -(r["spend"] or 0))
    trend = [{"date": str(r["date"])[:10], "spend": _r(r["spend"], 0), "value": _r(r["value"], 0), "orders": _r(r["orders"], 1),
              "roas": _r(_div(r["value"], r["spend"]), 2), "ctr": _r(_div(r["clicks"], r["imp"]), 4),
              "hook_rate": _r(_div(r["v3"], r["imp"]), 4) if (_f(r["v3"]) or 0) > 0 else None}
             for r in daily.to_dict("records")]
    return {"key": key, "from": frm, "to": to, "trend_from": lo, "breakeven_roas": be, "name": at.get("ad_name"),
            "format": at.get("format"), "tags": at.get("tags"), "hook": at.get("hook"), "offer": at.get("offer"),
            "product": at.get("product"), "text": at.get("primary_text"), "headline": at.get("headline"), "cta": at.get("cta"),
            "destination_url": at.get("destination_url") or None, "transcript": lab.get("transcript") or None,
            "summary": lab.get("summary") or None, "trend": trend,
            "age_gender": split(ag, lambda r: f"{_s(r.get('gender')).capitalize() or 'Unknown'} {_s(r.get('age'))}".strip()),
            "age_gender_basis": ag_basis,
            "placement": split(pl, lambda r: _placement_label(r.get("pp"), r.get("pos"))), "placement_basis": "lifetime" if len(pl) else None,
            "placement_cover": pl_cover,
            "ads": ad_rows, "links": {**links(root, attrs), **_ad_links(root, top, at)}}


def _cover(con, ads: list[str], split_spend: float) -> float | None:
    """The share of these ads' lifetime spend (their day rows) that a lifetime split holds. Meta's lifetime splits are a
    snapshot from the last breakdown pull, so a newer ad's latest days may be missing from them."""
    if not ads:
        return None
    life = con.execute("""SELECT sum(CAST(spend AS DOUBLE)) FROM main.meta_daily_insights WHERE level = 'ad'
                          AND CAST(ad_id AS VARCHAR) IN (SELECT unnest(?))""", [ads]).fetchone()[0]
    return _r(min(1.0, split_spend / life), 3) if life else None


def _placement_label(pp, pos) -> str:
    pp, pos = _s(pp), _s(pos)
    plat = PLATFORM.get(pp, pp.replace("_", " ").capitalize() or "Unknown")
    p = pos
    for pre in ("facebook_", "instagram_", "an_", "messenger_", "threads_"):
        if p.startswith(pre):
            p = p[len(pre):]
    p = p.replace("_", " ").strip()
    return f"{plat} {p}".strip() if p and p.lower() != plat.lower() else plat


# ------------------------------------------------------------------ dimensions and pairs

def dims(root: Path | None = None) -> dict:
    """The dimension list and, for each pair, whether the warehouse can answer it (and why not)."""
    pairs = {}
    ids = list(DIMS)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            why = pair_reason(a, b)
            if why:
                pairs[f"{a}|{b}"] = why
    return {"list": [{"id": k, "label": v["label"], "help": v["help"]} for k, v in DIMS.items()], "cant": pairs}


def pair_reason(x: str, y: str) -> str | None:
    """Why the pair can't be shown, or None when it can."""
    if x not in DIMS or y not in DIMS:
        return "Unknown dimension."
    if x == y:
        return "Pick two different dimensions."
    a, b = DIMS[x]["src"], DIMS[y]["src"]
    if a != b and frozenset({a, b}) in CANT:
        return CANT[frozenset({a, b})]
    if "region" in (a, b) and "tag" in (x, y):
        return "Region numbers are stored per campaign, and a campaign's ads carry several creative types each, so they can't be split honestly."
    return None


def _source(x: str, y: str) -> str:
    s = {DIMS[x]["src"], DIMS[y]["src"]}
    for k in ("region", "placement", "demo"):
        if k in s:
            return k
    return "ad"


BASIS = {"ad": "the chosen dates, from each ad's daily rows",
         "demo": "the whole months the dates touch (Meta gives age and gender per month)",
         "placement": "each ad's whole life, for the ads that spent in the dates (Meta's ad placement split is stored lifetime only)",
         "region": "the whole months the dates touch, per campaign (Meta gives region per campaign by month)"}


def _facts(root: Path, src: str, frm: str, to: str) -> tuple[pd.DataFrame, dict]:
    """Rows of (ad or campaign, the source's own breakdown columns, spend, orders, value) for one source and window."""
    return _cached(("facts", str(Path(root).resolve()), data_version(root), src, frm, to), lambda: _facts_raw(root, src, frm, to))


def _facts_raw(root: Path, src: str, frm: str, to: str) -> tuple[pd.DataFrame, dict]:
    con = _ro(root)
    note: dict = {}
    try:
        T = _tables(con)
        if src == "ad":
            df = _ads_window(con, frm, to)[["ad_id", "campaign_id", "spend", "orders", "value"]]
        elif src == "demo":
            if "raw.meta_ad_monthly_by_age_gender" not in T:
                return pd.DataFrame(), {"missing": "No age and gender rows in the warehouse yet."}
            m0, m1 = _months(frm, to)
            df = con.execute("""SELECT CAST(ad_id AS VARCHAR) ad_id, CAST(campaign_id AS VARCHAR) campaign_id, age, gender,
                                sum(TRY_CAST(NULLIF(spend,'') AS DOUBLE)) spend, sum(TRY_CAST(NULLIF(purchases,'') AS DOUBLE)) orders,
                                sum(TRY_CAST(NULLIF(purchase_value,'') AS DOUBLE)) AS value FROM raw.meta_ad_monthly_by_age_gender
                                WHERE month BETWEEN ? AND ? GROUP BY 1, 2, 3, 4""", [m0, m1]).df()
            note["months"] = [m0, m1]
        elif src == "placement":
            if "raw.meta_ad_lifetime_by_placement" not in T:
                return pd.DataFrame(), {"missing": "No ad placement rows in the warehouse yet."}
            ids = list(_ads_window(con, frm, to).ad_id)
            df = con.execute("""SELECT CAST(ad_id AS VARCHAR) ad_id, CAST(campaign_id AS VARCHAR) campaign_id,
                                publisher_platform pp, platform_position pos, sum(TRY_CAST(NULLIF(spend,'') AS DOUBLE)) spend,
                                sum(TRY_CAST(NULLIF(purchases,'') AS DOUBLE)) orders, sum(TRY_CAST(NULLIF(purchase_value,'') AS DOUBLE)) AS value
                                FROM raw.meta_ad_lifetime_by_placement WHERE CAST(ad_id AS VARCHAR) IN (SELECT unnest(?))
                                GROUP BY 1, 2, 3, 4""", [ids]).df()
            df["placement"] = [_placement_label(a, b) for a, b in zip(df.pp, df.pos)] if len(df) else []
            note["cover"] = _cover(con, ids, float(pd.to_numeric(df.spend, errors="coerce").fillna(0).sum()) if len(df) else 0.0)
        elif src == "region":
            if "raw.meta_campaign_monthly_by_region" not in T:
                return pd.DataFrame(), {"missing": "No region rows in the warehouse yet."}
            m0, m1 = _months(frm, to)
            df = con.execute("""SELECT CAST(campaign_id AS VARCHAR) campaign_id, region, sum(TRY_CAST(NULLIF(spend,'') AS DOUBLE)) spend,
                                sum(TRY_CAST(NULLIF(purchases,'') AS DOUBLE)) orders, sum(TRY_CAST(NULLIF(purchase_value,'') AS DOUBLE)) AS value
                                FROM raw.meta_campaign_monthly_by_region WHERE month BETWEEN ? AND ? GROUP BY 1, 2""", [m0, m1]).df()
            note["months"] = [m0, m1]
            # which ads spent in each campaign, to give a campaign an ad-level value only when all its ads share it
            note["campaign_ads"] = (con.execute("""SELECT CAST(campaign_id AS VARCHAR) c, list(DISTINCT CAST(ad_id AS VARCHAR)) a
                                    FROM main.meta_daily_insights WHERE level = 'ad' AND spend > 0 AND date BETWEEN
                                    CAST(? AS DATE) AND CAST(? AS DATE) GROUP BY 1""",
                                                [f"{m0}-01", str(_month_end(m1))]).fetchall())
        else:
            raise ValueError(src)
    finally:
        con.close()
    if len(df):
        for c in ("spend", "orders", "value"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df[df.spend.fillna(0) > 0]
        if df.orders.isna().all() and df.value.isna().all():
            note["no_sales"] = True
    return df.reset_index(drop=True), note


def _month_end(m: str) -> date:
    y, mm = int(m[:4]), int(m[5:7])
    return (date(y + (mm == 12), mm % 12 + 1, 1) - timedelta(days=1))


def _values(df: pd.DataFrame, dim: str, attrs: dict, note: dict) -> pd.Series:
    """One value (or, for creative type, a list) per fact row."""
    if dim == "age":
        return df["age"].map(lambda v: _s(v) or "Unknown")
    if dim == "gender":
        return df["gender"].map(lambda v: _s(v).capitalize() or "Unknown")
    if dim == "placement":
        return df["placement"]
    if dim == "region":
        return df["region"].map(lambda v: _s(v) or "Unknown")
    if "ad_id" in df.columns:
        if dim == "tag":
            return df["ad_id"].map(lambda a: (attrs.get(a) or {}).get("tags") or [NO_TAG])
        return df["ad_id"].map(lambda a: (attrs.get(a) or {}).get(dim) or "Unknown")
    # a campaign-level source (region): the campaign's ads' value when they all share it
    by_c = {c: ads for c, ads in note.get("campaign_ads") or []}

    def one(c):
        vals = {(attrs.get(a) or {}).get(dim) or "Unknown" for a in by_c.get(c) or []}
        return vals.pop() if len(vals) == 1 else ("Mixed" if vals else "Unknown")
    return df["campaign_id"].map(one)


def combine(root: Path, x: str, y: str, frm: str | None = None, to: str | None = None) -> dict:
    root = Path(root)
    x, y = str(x or ""), str(y or "")
    con = _ro(root)
    try:
        frm, to = window(con, frm, to)
    finally:
        con.close()
    why = pair_reason(x, y)
    if why:
        return {"x": x, "y": y, "from": frm, "to": to, "ok": False, "why": why}
    return _cached(("combine", str(root.resolve()), data_version(root), x, y, frm, to), lambda: _combine(root, x, y, frm, to))


def _combine(root: Path, x: str, y: str, frm: str, to: str) -> dict:
    src = _source(x, y)
    df, note = _facts(root, src, frm, to)
    base = {"x": x, "y": y, "from": frm, "to": to, "source": src, "basis": BASIS[src]}
    if note.get("missing"):
        return {**base, "ok": False, "why": note["missing"]}
    if df.empty:
        return {**base, "ok": False, "why": "Nothing spent in these dates."}
    attrs = ad_attrs(root)
    be = breakeven(root)
    d = df.copy()
    d["_x"], d["_y"] = _values(d, x, attrs, note).values, _values(d, y, attrs, note).values
    multi = [c for c, dim in (("_x", x), ("_y", y)) if DIMS[dim].get("multi")]
    total_spend = float(d.spend.sum())
    coverage = {}
    for c, dim in (("_x", x), ("_y", y)):
        if dim in ("hook",) and total_spend:
            coverage[dim] = round(float(d[d[c] != NOT_TAGGED].spend.sum()) / total_spend, 3)
    for c in multi:
        d = d.explode(c)
    g = d.groupby(["_x", "_y"], dropna=False)[["spend", "orders", "value"]].sum(min_count=1).reset_index()

    def top(col):
        s = g.groupby(col).spend.sum().sort_values(ascending=False)
        keep = list(s.index[:TOP])
        return keep, len(s) > TOP
    xs, x_more = top("_x")
    ys, y_more = top("_y")
    g["_x"] = g["_x"].where(g["_x"].isin(xs), "Other")
    g["_y"] = g["_y"].where(g["_y"].isin(ys), "Other")
    g = g.groupby(["_x", "_y"])[["spend", "orders", "value"]].sum(min_count=1).reset_index()
    cols = xs + (["Other"] if x_more else [])
    rows = ys + (["Other"] if y_more else [])
    no_sales = bool(note.get("no_sales"))
    cells = []
    for r in g.to_dict("records"):
        sp = _f(r["spend"]) or 0
        o, v = _f(r["orders"]), _f(r["value"])
        cells.append({"x": cols.index(r["_x"]), "y": rows.index(r["_y"]), "spend": round(sp),
                      "orders": None if no_sales else _r(o or 0, 1), "roas": None if no_sales else _r(_div(v or 0, sp), 2),
                      "profit": None if no_sales or not be else _r(_profit(v or 0, sp, be), 0),
                      "thin": bool(sp < THIN_SHARE * total_spend or (not no_sales and (o or 0) < THIN_ORDERS))})

    def tot(col, labels):
        t = g.groupby(col)[["spend", "orders", "value"]].sum(min_count=1)
        return [{"spend": round(_f(t.spend.get(k)) or 0), "roas": None if no_sales else _r(_div(t.value.get(k) or 0, t.spend.get(k)), 2)}
                for k in labels]
    out = {**base, "ok": True, "cols": cols, "rows": rows, "cells": cells, "col_totals": tot("_x", cols), "row_totals": tot("_y", rows),
           "total": {"spend": round(total_spend), "orders": None if no_sales else _r(df.orders.sum(), 1),
                     "roas": None if no_sales else _r(_div(df.value.sum(), total_spend), 2),
                     "profit": None if no_sales or not be else _r(_profit(df.value.sum(), total_spend, be), 0)},
           "breakeven_roas": be, "no_sales": no_sales, "overlap": bool(multi)}
    notes = []
    if no_sales:
        notes.append("Meta's rows for this split hold spend only (no purchases), so ROAS, profit and orders can't be shown.")
    if multi:
        notes.append("An ad with several creative types counts once in each, so rows add up to more than the total.")
    if src == "region" and any(dim not in ("region",) for dim in (x, y)):
        notes.append("A campaign counts under one value only when all its ads that spent share it; else under Mixed.")
    if src == "placement" and note.get("cover") is not None and note["cover"] < 0.9:
        notes.append(f"Meta's placement split was last pulled before these ads' latest days: it holds {note['cover']:.0%} of their "
                     "lifetime spend. A Resync of the breakdowns brings it up to date.")
        coverage["placement"] = note["cover"]
    if "hook" in coverage:
        notes.append(f"Hook style is known for {coverage['hook']:.0%} of spend (ads tagged by Gemini); the rest show as {NOT_TAGGED}.")
    out["notes"], out["coverage"] = notes, coverage
    return out


# ------------------------------------------------------------------ "Make a brief from this"

def post_brief(root: Path, key: str, frm: str | None = None, to: str | None = None, by: str = "owner", note: str = "") -> dict:
    """Post a creative brief card for the creative strategist on the Agent Board, from this creative's real numbers."""
    root = Path(root)
    try:
        from core.orchestrator import board
    except ImportError:
        return {"ok": False, "error": "The Agent Board (core.orchestrator.board) is not installed yet, so the brief could not be posted."}
    if not hasattr(board, "post_card"):
        return {"ok": False, "error": "The Agent Board has no post_card yet, so the brief could not be posted."}
    d = creatives(root, frm, to)
    tile = next((t for t in d["creatives"] if t["key"] == str(key)), None)
    if tile is None:
        raise ValueError("That creative did not spend in these dates.")
    be = d.get("breakeven_roas")
    verdict = ("above break-even" if be and (tile["roas"] or 0) >= be else "below break-even" if be else "break-even unknown")
    facts = [f"spend {tile['spend']:,} in {d['from']} to {d['to']}", f"ROAS {tile['roas']}" + (f" vs break-even {be}" if be else ""),
             f"{tile['orders']} orders"]
    if tile.get("hook_rate") is not None:
        facts.append(f"hook rate {tile['hook_rate']:.1%}" + (" (lifetime)" if tile.get("video_basis") == "lifetime" else ""))
    if tile.get("hold_rate") is not None:
        facts.append(f"hold rate {tile['hold_rate']:.1%}")
    payload = {"source": "ad_analytics", "creative_key": tile["key"], "creative_id": tile.get("creative_id"),
               "window": {"from": d["from"], "to": d["to"]}, "name": tile["name"], "format": tile["format"], "tags": tile["tags"],
               "hook": tile["hook"], "offer": tile["offer"], "product": tile["product"],
               "numbers": {k: tile.get(k) for k in ("spend", "orders", "roas", "profit", "ctr", "cpm", "frequency", "hook_rate",
                                                      "hold_rate", "video_basis")},
               "breakeven_roas": be, "fatigue": tile.get("fatigue"), "primary_text": tile.get("text"), "headline": tile.get("headline"),
               "transcript": tile.get("transcript"), "ads": tile.get("ads"), "note": _clip(note, 600) or None}
    card = board.post_card(
        root, agent="creative_strategist", kind="creative_brief", title=f"Brief from “{_clip(tile['name'], 70)}”",
        why=f"Owner asked for a brief from this creative ({verdict}): " + ", ".join(facts) + ".", module="ads", payload=payload,
        money_at_stake=tile.get("spend"), confidence=None, dedupe_key=f"creative_brief:{tile['key']}:{d['to']}",
        links=[{"label": "Ad Analytics", "href": "#ads"}])
    return {"ok": True, "card": card}
