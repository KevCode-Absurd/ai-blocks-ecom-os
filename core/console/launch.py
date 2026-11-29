"""Launch: a fast campaign builder (PRD-buyer-desk.md 5.6). Every field starts from the brand's launch defaults and its
own history; the buyer can change anything; "Create in Meta as paused" turns the draft into one ticket.

    GET  /api/desk/launch/defaults            the suggested values, each with where it came from ("From your data: ...")
    GET  /api/desk/launch/creatives?format=&q=&sort=spend|roas|recent&limit=   past creatives with spend and ROAS
    GET  /api/desk/launch/drafts              saved drafts (newest first);  ?id=<draft id> one draft
    GET  /api/desk/launch/upload?name=        an uploaded file (for the preview)
    POST /api/desk/launch/draft   {draft}     autosave to <root>/outputs/launch/drafts/<id>.json, plus its checks
    POST /api/desk/launch/upload  {name, type, data (base64)}   a new image or video, kept on this computer only
    POST /api/desk/launch/check   {draft}     the checks and the call plan, nothing saved or sent
    POST /api/desk/launch/create  {draft}     owner only: the ticket

Where a suggestion comes from (all deterministic, from the warehouse):
    budget       median starting daily budget of the sales campaigns launched in the last 12 months that were still
                 spending 14 days after their first spend (starting budget = the old value of its first budget change,
                 else today's budget)
    structure    CBO or ABO, whichever held the higher ROAS over 12 months (ABO only if it beat CBO by 10% on 5%+ of spend)
    audience     broad or lookalike, the one with the higher ROAS over 12 months; past buyers excluded from prospecting
    age, gender  the age bands earning at least 80% of the account ROAS (12 months); one gender only when it brings 75%+
                 of purchases and the other earns under 70% of its ROAS
    placements   Advantage+ placements, unless the launch defaults say manual or a placement lost money
                 (core.act.launch_defaults.placement_review: ROAS under half of break-even)
    attribution, optimisation event, pixel, country, Page   the ones recent sales ad sets use
When core.console.insights exists, its account findings are attached to the matching suggestion (`insight`).

Create, one ticket `LA-...` (the same path as owner controls, core.act.deploy):
    mode read (dry run)   deploy.execute(dry_run=True): the plan goes to outputs/act/dry_run/<ticket>.json, nothing sent
    mode draft / publish  deploy.execute(executor=None): the calls are queued in outputs/act/mcp_queue.json for a Claude
                          session with the Meta connector (core.act.mcp_runner does not run create calls today, so the
                          ticket waits for the agent). run_queued() is the hook that runs them with an injected runner.
The plan is ads_create_campaign, ads_create_ad_set per ad set, ads_create_creative per new creative and ads_create_ad
per ad set x ad. Meta's create tools make every object PAUSED; the plan never holds an activate call or an ACTIVE status
(assert_paused), so nothing spends until the buyer switches it on in Ads Manager.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import statistics
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from core.console import api
from core.console.desk_routes import get, post

LIMITS = {"primary_text": (125, 2200), "headline": (40, 255), "description": (30, 255)}   # (shown before "See more", hard max)
LEARNING_EVENTS_WEEK = 50          # Meta's learning phase wants about 50 optimisation events a week per ad set
MIN_DAILY_BUDGET = 100             # account currency; Meta's own minimum is higher for some currencies
MAX_ADSETS, MAX_ADS = 3, 6
CREATE_TOOLS = ("ads_create_campaign", "ads_create_ad_set", "ads_create_creative", "ads_create_ad")
UPLOAD_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "video/mp4": ".mp4", "video/quicktime": ".mov"}
MAX_UPLOAD = 30 * 1024 * 1024
OBJECTIVES = {"OUTCOME_SALES": "OFFSITE_CONVERSIONS", "OUTCOME_TRAFFIC": "LINK_CLICKS", "OUTCOME_ENGAGEMENT": "POST_ENGAGEMENT",
              "OUTCOME_AWARENESS": "REACH", "OUTCOME_LEADS": "OFFSITE_CONVERSIONS"}
PRESETS = {"broad": "Broad", "lookalike": "Lookalike", "retargeting": "Retargeting"}
AGES = [(18, 24), (25, 34), (35, 44), (45, 54), (55, 64), (65, 65)]
CTAS = ["SHOP_NOW", "BUY_NOW", "ORDER_NOW", "LEARN_MORE", "SEE_MORE", "SIGN_UP", "GET_OFFER", "CONTACT_US"]
PLATFORMS = ("facebook", "instagram", "messenger", "audience_network", "threads")
GENDERS = {"all": None, "women": [2], "men": [1]}   # Meta: 1 men, 2 women
BUYERS = re.compile(r"purchas|buyer|customer", re.I)
NOT_BUYERS = re.compile(r"no buyer|non.?buyer|excl|without", re.I)
SLOT = re.compile(r"\{\{(campaign_id|ad_set_id:\d+|creative_id:\d+|upload:[^}]+)\}\}")   # ids from earlier replies (not Meta's {{ad.name}})
_cache: dict = {}


# ------------------------------------------------------------------ small helpers

def _dir(root: Path, *parts) -> Path:
    p = Path(root, "outputs", "launch", *parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _q(con, sql: str, args=()) -> pd.DataFrame:
    try:
        return con.execute(sql, list(args)).df()
    except Exception:  # noqa: BLE001  (a brand without that table yet)
        return pd.DataFrame()


def _f(v, nd=2):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if v != v else round(v, nd)


def _r(v):
    v = _f(v, 0)
    return None if v is None else int(v)


def _mode(series: pd.Series, default=None):
    s = series.dropna().astype(str)
    s = s[(s != "") & (s.str.lower() != "nan")]
    return s.value_counts().index[0] if len(s) else default


def _step(v: float) -> int:
    """A budget people would type: nearest 100 under 2,000, else nearest 500."""
    return int(round(v / 100) * 100) if v < 2000 else int(round(v / 500) * 500)


def _wh_key(root: Path) -> tuple:
    p = Path(root) / "warehouse.duckdb"
    return (str(p), p.stat().st_mtime if p.exists() else 0)


def _one(frame: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """One attribution setting per entity (the most recent), as the Ads Manager screen does."""
    if frame.empty or "attribution_setting" not in frame or frame.attribution_setting.nunique() <= 1:
        return frame
    from core.console import manager  # noqa: PLC0415
    return manager._one_setting(frame, keys)  # noqa: SLF001


def _sums(df: pd.DataFrame) -> dict:
    s, p, v = (float(pd.to_numeric(df[c], errors="coerce").fillna(0).sum()) if c in df else 0.0
               for c in ("spend", "purchases", "purchase_value"))
    return {"spend": round(s), "purchases": round(p), "roas": round(v / s, 2) if s else None, "cpa": round(s / p) if p else None}


# ------------------------------------------------------------------ defaults from the data

def _naming(con) -> dict:
    names = _q(con, "SELECT campaign_name FROM raw.meta_campaigns ORDER BY created_time DESC LIMIT 80")
    parts = [[x.strip() for x in str(n).replace("–", "-").split(" - ")] for n in names.get("campaign_name", [])]
    parts = [p for p in parts if len(p) >= 3]
    prefix = pd.Series([p[0] for p in parts if len(p) >= 4]).value_counts()
    stage_s = pd.Series([p[1] for p in parts if len(p) >= 4])
    stages = [s for s in stage_s.value_counts().index.tolist() if re.fullmatch(r"[A-Z+]{2,8}", s)][:4]
    dated = sum(1 for p in parts if re.fullmatch(r"\d{1,2}/\d{1,2}", p[-1]))
    pre = prefix.index[0] if len(prefix) and prefix.iloc[0] >= 3 else ""
    return {"prefix": pre, "stages": stages or ["TOF", "MOF", "BOF"], "dated": bool(parts) and dated >= len(parts) / 2,
            "template": ("{prefix} - " if pre else "") + "{stage} - {name} - {dd/mm}",
            "examples": [" - ".join(p) for p in parts[:2]]}


def campaign_name(d: dict, naming: dict, today: date | None = None) -> str:
    c = d.get("campaign") or {}
    when = c.get("date") or (today or date.today()).strftime("%d/%m")
    bits = [naming.get("prefix") or "", c.get("stage") or "", (c.get("name") or "New campaign").strip(), when if naming.get("dated", True) else ""]
    return " - ".join(b for b in bits if b)


def _window(con) -> tuple[str, str]:
    r = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='campaign'").fetchone()
    to = pd.Timestamp(r[0]).date() if r and r[0] else date.today()
    return str(to - timedelta(days=364)), str(to)


def _budget(con, frm: str, to: str) -> dict:
    d = _q(con, """SELECT entity_id campaign_id, date, attribution_setting, spend FROM main.meta_daily_insights
                   WHERE level='campaign' AND spend > 0""")
    if d.empty:
        return {"value": None, "n": 0}
    d = _one(d, ["campaign_id"])
    life = d.groupby("campaign_id").date.agg(first="min", last="max").reset_index()
    life["first"], life["last"] = pd.to_datetime(life["first"]), pd.to_datetime(life["last"])
    camp = _q(con, "SELECT campaign_id, objective, daily_budget FROM raw.meta_campaigns")
    life = life.merge(camp, on="campaign_id", how="left")
    life = life[(life["first"] >= pd.Timestamp(frm)) & (life["first"] <= pd.Timestamp(to) - pd.Timedelta(days=14))
                & life.objective.astype(str).str.contains("SALES|CONVERSION|PRODUCT", case=False)]
    ev = _q(con, "SELECT entity_id campaign_id, event_time, old_budget FROM main.budget_events WHERE level='campaign' ORDER BY event_time")
    first_ev = ev.drop_duplicates("campaign_id").set_index("campaign_id").old_budget if not ev.empty else pd.Series(dtype=float)
    life["start"] = [(_f(first_ev.get(c)) if c in first_ev.index else None) or _f(b) for c, b in zip(life.campaign_id, life.daily_budget)]
    life["survived"] = (life["last"] - life["first"]).dt.days >= 14
    kept = life[life.survived & life.start.notna() & (life.start > 0)]
    vals = kept.start.astype(float).tolist()
    return {"value": _step(statistics.median(vals)) if vals else None, "n": len(vals), "launched": int(len(life)),
            "survived": int(life.survived.sum()), "low": _step(min(vals)) if vals else None, "high": _step(max(vals)) if vals else None}


def _structure(con, frm: str, to: str) -> dict:
    d = _q(con, """SELECT i.entity_id campaign_id, i.date, i.attribution_setting, i.spend, i.purchases, i.purchase_value,
                          c.budget_level FROM main.meta_daily_insights i JOIN raw.meta_campaigns c ON c.campaign_id = i.entity_id
                   WHERE i.level='campaign' AND i.date BETWEEN ? AND ?""", [frm, to])
    if d.empty:
        return {"value": "CBO", "by": {}}
    d = _one(d, ["campaign_id"])
    d["k"] = d.budget_level.astype(str).str.upper().str[:3].where(lambda s: s.isin(["CBO", "ABO"]), "CBO")
    by = {k: _sums(g) for k, g in d.groupby("k")}
    tot = sum(x["spend"] for x in by.values()) or 1
    c, a = by.get("CBO"), by.get("ABO")
    pick = "ABO" if a and c and a["roas"] and c["roas"] and a["roas"] > c["roas"] * 1.1 and a["spend"] / tot >= 0.05 else "CBO"
    return {"value": pick, "by": {k: {**v, "share": round(v["spend"] / tot, 3)} for k, v in by.items()}}


def _audiences_perf(con, frm: str, to: str) -> dict:
    d = _q(con, """SELECT i.entity_id adset_id, i.date, i.attribution_setting, i.spend, i.purchases, i.purchase_value,
                          a.audience_type FROM main.meta_daily_insights i JOIN main.adset_audiences a ON a.adset_id = i.entity_id
                   WHERE i.level='adset' AND i.date BETWEEN ? AND ?""", [frm, to])
    if d.empty:
        return {"value": "broad", "by": {}}
    d = _one(d, ["adset_id"])
    d["t"] = d.audience_type.astype(str).str.replace(r"\s*\(suggested\)", "", regex=True).str.replace("past_buyers", "retargeting")
    by = {k: _sums(g) for k, g in d.groupby("t")}
    tot = sum(x["spend"] for x in by.values()) or 1
    by = {k: {**v, "share": round(v["spend"] / tot, 3)} for k, v in by.items()}
    cands = [(v["roas"] or 0, k) for k, v in by.items() if k in ("broad", "lookalike") and v["share"] >= 0.05]
    return {"value": max(cands)[1] if cands else "broad", "by": by}


def _audience_lists(con) -> dict:
    a = _q(con, """SELECT audience_id, name, subtype, delivery_status, approx_size_lower, adsets_including_lifetime_spend_inr spend,
                          adsets_excluding_n n_excl, time_created FROM raw.meta_audiences""")
    out = {"lookalike": [], "retargeting": [], "buyers": []}
    if a.empty:
        return out
    a["ready"] = a.delivery_status.astype(str).str.upper().eq("ACTIVE")
    a["spend"] = pd.to_numeric(a.spend, errors="coerce").fillna(0)
    a["n_excl"] = pd.to_numeric(a.n_excl, errors="coerce").fillna(0)
    a = a.sort_values(["ready", "spend", "n_excl", "time_created"], ascending=False)
    row = lambda r: {"id": str(r.audience_id), "name": str(r.name)[:90], "size": _r(r.approx_size_lower), "ready": bool(r.ready)}  # noqa: E731
    lal = a[a.subtype.astype(str).str.upper().eq("LOOKALIKE")]
    rest = a[~a.subtype.astype(str).str.upper().eq("LOOKALIKE")]
    buyers = rest[rest.name.astype(str).str.contains(BUYERS) & ~rest.name.astype(str).str.contains(NOT_BUYERS)]
    buyers = buyers.sort_values(["ready", "n_excl", "spend"], ascending=False)
    retarget = rest[~rest.audience_id.isin(buyers.audience_id)]
    out["lookalike"] = [row(r) for r in lal.head(8).itertuples()]
    out["retargeting"] = [row(r) for r in retarget.head(8).itertuples()]
    out["buyers"] = [row(r) for r in buyers.head(6).itertuples()]
    return out


def _age_gender(con, frm: str, to: str) -> dict:
    d = _q(con, """SELECT age, gender, try_cast(spend AS DOUBLE) spend, try_cast(purchases AS DOUBLE) purchases,
                          try_cast(purchase_value AS DOUBLE) purchase_value FROM raw.meta_account_monthly_by_age_gender
                   WHERE month >= ? AND month <= ?""", [frm[:7], to[:7]])
    out = {"age_min": 18, "age_max": 65, "gender": "all", "ages": [], "genders": {}}
    if d.empty or not d.spend.sum():
        return out
    acct = _sums(d)
    ages = []
    for lo, hi in AGES:
        key = "65+" if lo == 65 else f"{lo}-{hi}"
        s = _sums(d[d.age.astype(str) == key])
        ages.append({"age": key, "lo": lo, "hi": hi, **s, "share": round(s["spend"] / acct["spend"], 3)})
    good = [x for x in ages if x["roas"] and x["roas"] >= 0.8 * (acct["roas"] or 0) and x["share"] >= 0.03]
    if good:
        out["age_min"], out["age_max"] = max(18, good[0]["lo"]), min(65, good[-1]["hi"])
    g = {k: _sums(d[d.gender.astype(str).str.lower() == k]) for k in ("female", "male")}
    tot_p = (g["female"]["purchases"] + g["male"]["purchases"]) or 1
    for a_, b_, word in (("female", "male", "women"), ("male", "female", "men")):
        ra, rb = g[a_]["roas"] or 0, g[b_]["roas"] or 0
        if g[a_]["purchases"] / tot_p >= 0.75 and rb < 0.7 * ra:
            out["gender"] = word
    out["ages"] = ages
    out["genders"] = {k: {**v, "share_purchases": round(v["purchases"] / tot_p, 3)} for k, v in g.items()}
    out["account"] = acct
    return out


def _placements(con, preset: dict, be: float | None) -> dict:
    from core.act import launch_defaults  # noqa: PLC0415
    pl = preset["placements"]
    ex = {f"{a}:{b}" for a, b in launch_defaults.excluded(preset)}
    positions = [f"{p}:{x}" for p in pl["publisher_platforms"] for x in pl.get(f"{p}_positions") or []
                 if f"{p}:{x}" not in ex and f"{p}:*" not in ex]
    losers = []
    if be:
        try:
            losers = [r for r in launch_defaults.placement_review(con, preset, be) if not r["already_excluded"]]
        except Exception:  # noqa: BLE001  (no placement table yet)
            losers = []
    cut = {r["placement"] for r in losers if r["proposal"] == "exclude"}
    manual = not pl["advantage_plus_placements"] or bool(cut)
    return {"value": "manual" if manual else "advantage", "positions": [p for p in positions if p not in cut],
            "excluded": sorted(ex | cut), "losing": losers[:5], "preset_manual": not pl["advantage_plus_placements"]}


def _adset_defaults(con, frm: str, to: str) -> dict:
    s = _q(con, """SELECT optimization_goal, conversion_event, attribution_setting, pixel_id, geo_countries, created_time
                   FROM raw.meta_adsets WHERE objective ILIKE '%SALES%' ORDER BY created_time DESC LIMIT 120""")
    perf = _q(con, """SELECT i.entity_id adset_id, i.date, i.attribution_setting, i.spend, i.purchases, i.purchase_value, a.optimization_goal
                      FROM main.meta_daily_insights i JOIN raw.meta_adsets a ON a.adset_id = i.entity_id
                      WHERE i.level='adset' AND i.date BETWEEN ? AND ?""", [frm, to])
    by = {}
    if not perf.empty:
        perf = _one(perf, ["adset_id"])
        by = {k: _sums(g) for k, g in perf.groupby("optimization_goal")}
        tot = sum(x["spend"] for x in by.values()) or 1
        by = {k: {**v, "share": round(v["spend"] / tot, 3)} for k, v in by.items() if k in ("OFFSITE_CONVERSIONS", "VALUE")}
    goal = _mode(s.get("optimization_goal", pd.Series(dtype=str)), "OFFSITE_CONVERSIONS")
    o, v = by.get("OFFSITE_CONVERSIONS"), by.get("VALUE")
    if o and v and v["roas"] and o["roas"] and v["share"] >= 0.05:
        goal = "VALUE" if v["roas"] > o["roas"] else "OFFSITE_CONVERSIONS"
    attr = _mode(s.get("attribution_setting", pd.Series(dtype=str)), "1d_view_7d_click")
    return {"optimization_goal": goal if goal in ("OFFSITE_CONVERSIONS", "VALUE") else "OFFSITE_CONVERSIONS", "goals": by,
            "event": _mode(s.get("conversion_event", pd.Series(dtype=str)), "PURCHASE"),
            "attribution": attr, "pixel_id": _mode(s.get("pixel_id", pd.Series(dtype=str))),
            "countries": [x.strip() for x in str(_mode(s.get("geo_countries", pd.Series(dtype=str)), "IN")).split(",") if x.strip()]}


def attribution_spec(setting: str) -> list[dict]:
    s = str(setting or "")
    out = []
    m = re.search(r"(\d+)d_click", s)
    out.append({"event_type": "CLICK_THROUGH", "window_days": int(m.group(1)) if m else 7})
    m = re.search(r"(\d+)d_view", s)
    if m:
        out.append({"event_type": "VIEW_THROUGH", "window_days": int(m.group(1))})
    m = re.search(r"(\d+)d_ev", s)
    if m:
        out.append({"event_type": "ENGAGED_VIDEO_VIEW", "window_days": int(m.group(1))})
    return out


def _account(con, to: str) -> dict:
    frm = str(pd.Timestamp(to).date() - timedelta(days=29))
    d = _q(con, """SELECT entity_id, date, attribution_setting, spend, purchases, purchase_value FROM main.meta_daily_insights
                   WHERE level='campaign' AND date BETWEEN ? AND ?""", [frm, to])
    d = _one(d, ["entity_id"]) if not d.empty else d
    return {**_sums(d), "from": frm, "to": to} if not d.empty else {"spend": 0, "purchases": 0, "roas": None, "cpa": None, "from": frm, "to": to}


def _identity(con) -> dict:
    r = _q(con, "SELECT page_id, instagram_user_id FROM raw.meta_creatives WHERE page_id IS NOT NULL")
    c = _q(con, """SELECT destination_url, cta FROM main.meta_creatives m JOIN raw.meta_ads a USING (ad_id)
                   ORDER BY a.created_time DESC LIMIT 100""")
    url = _mode(c.get("destination_url", pd.Series(dtype=str)).astype(str).str.extract(r"^(https?://[^/?#]+)")[0]) if not c.empty else None
    return {"page_id": _mode(r.get("page_id", pd.Series(dtype=str))), "instagram_user_id": _mode(r.get("instagram_user_id", pd.Series(dtype=str))),
            "link_url": url, "cta": _mode(c.get("cta", pd.Series(dtype=str)), "SHOP_NOW")}


def _insights(root: Path) -> dict:
    """T2's insights engine (core/console/insights.py): each account section's takeaway, with its top finding's
    confidence, labels the matching suggestion. {slot: {"text", "confidence", "section"}}; {} when it is not there."""
    try:
        from core.console import insights  # noqa: PLC0415
        res = insights.analyse(root, "account")
    except Exception:  # noqa: BLE001  (not built yet, or no data: the screen's own numbers still stand)
        return {}
    slots = {"age_gender": "age_gender", "placements": "placements", "audiences": "audience", "structure": "structure",
             "budget": "budget", "copy": "copy", "creatives": "creatives"}
    found: dict = {}
    for sec in (res.get("sections") or []) if isinstance(res, dict) else []:
        if not isinstance(sec, dict) or sec.get("id") not in slots or not sec.get("takeaway"):
            continue
        top = next((f for f in sec.get("findings") or [] if isinstance(f, dict)), {})
        found[slots[sec["id"]]] = {"text": "From your data: " + str(sec["takeaway"])[:220], "confidence": top.get("confidence"),
                                   "section": sec["id"]}
    return found


def defaults(root: Path) -> dict:
    root = Path(root)
    key = ("defaults", _wh_key(root), (root / "launch_defaults.yaml").stat().st_mtime if (root / "launch_defaults.yaml").exists() else 0)
    if _cache.get("defaults_key") == key:
        return _cache["defaults"]
    from core.act import launch_defaults  # noqa: PLC0415
    from core.console import controls  # noqa: PLC0415
    preset = launch_defaults.load(root)
    be = api.breakeven(root)
    con = api._ro(root)  # noqa: SLF001
    try:
        frm, to = _window(con)
        naming = _naming(con)
        bud, struct, aud = _budget(con, frm, to), _structure(con, frm, to), _audiences_perf(con, frm, to)
        lists, ag, plc = _audience_lists(con), _age_gender(con, frm, to), _placements(con, preset, be)
        ads_d, acct, ident = _adset_defaults(con, frm, to), _account(con, to), _identity(con)
    finally:
        con.close()
    cfg = controls.config(root)
    budget = bud["value"] or (_step(LEARNING_EVENTS_WEEK * acct["cpa"] / 7) if acct.get("cpa") else 1000)
    stage = naming["stages"][0]
    why = {
        "budget": (f"From your data: median start of {bud['n']} sales launches that kept spending past 14 days"
                   + (f" (range {_money(bud['low'])} to {_money(bud['high'])})" if bud.get("n") else "")) if bud["value"]
                  else "No past launches to learn from: 50 purchases a week at your cost per purchase",
        "structure": _why_split("From your data", struct["by"], struct["value"]),
        "audience": _why_split("From your data", {k: v for k, v in aud["by"].items() if k in ("broad", "lookalike")}, aud["value"]),
        "age_gender": (f"From your data: ages {ag['age_min']}-{ag['age_max']} earn at least 80% of the account ROAS"
                       + (f"; {ag['gender']} bring {round(100 * ag['genders'][('female' if ag['gender'] == 'women' else 'male')]['share_purchases'])}% of purchases"
                          if ag["gender"] != "all" and ag.get("genders") else "")) if ag.get("ages") else "No age data yet: all adults",
        "placements": _why_placements(plc, be),
        "optimisation": _why_split("From your data", {("Purchases" if k == "OFFSITE_CONVERSIONS" else "Value"): v for k, v in ads_d["goals"].items()},
                                   "Purchases" if ads_d["optimization_goal"] == "OFFSITE_CONVERSIONS" else "Value"),
        "attribution": "From your data: what your recent sales ad sets use, " + _attr_words(attribution_spec(ads_d["attribution"])),
        "exclusions": "From your data: your past-buyer audiences, so new-customer ad sets skip people who already bought" if lists["buyers"] else "No past-buyer audience found",
    }
    insight = _insights(root)
    preset_name = aud["value"]
    adset = {"name": "", "preset": preset_name, "age_min": ag["age_min"], "age_max": ag["age_max"], "gender": ag["gender"],
             "placements": plc["value"], "positions": plc["positions"], "include": [x["id"] for x in lists["lookalike"][:3]] if preset_name == "lookalike" else [],
             "exclusions": [x["id"] for x in lists["buyers"][:2]], "daily_budget": None}
    out = {
        "mode": cfg["mode"], "dry_run": cfg["dry_run"], "account_id": cfg["account_id"].removeprefix("act_"),
        "window": {"from": frm, "to": to},
        "naming": naming,
        "campaign": {"objective": "OUTCOME_SALES", "budget_level": struct["value"], "daily_budget": budget, "stage": stage, "name": "",
                     "bid_strategy": "LOWEST_COST_WITHOUT_CAP"},
        "adset": adset,
        "ad": {"cta": ident["cta"] if ident["cta"] in CTAS else "SHOP_NOW", "link_url": ident["link_url"] or ""},
        "setup": {"optimization_goal": ads_d["optimization_goal"], "event": ads_d["event"], "attribution": ads_d["attribution"],
                  "attribution_spec": attribution_spec(ads_d["attribution"]), "pixel_id": ads_d["pixel_id"], "countries": ads_d["countries"],
                  "page_id": ident["page_id"], "instagram_user_id": ident["instagram_user_id"],
                  "advantage_audience": int(preset["audience"]["advantage_audience"]), "url_tags": preset["utms"]["url_tags"]},
        "why": why, "insight": insight,
        "data": {"budget": bud, "structure": struct["by"], "audience": aud["by"], "ages": ag.get("ages", []), "genders": ag.get("genders", {}),
                 "placements_losing": plc["losing"], "optimisation": ads_d["goals"], "account": acct, "breakeven_roas": be},
        "audiences": lists,
        "positions": {"preset": plc["positions"], "excluded": plc["excluded"],
                      "all": [f"{p}:{x}" for p in ("facebook", "instagram") for x in _all_positions(p)]},
        "options": {"objectives": list(OBJECTIVES), "presets": PRESETS, "ctas": CTAS, "limits": LIMITS,
                    "max_adsets": MAX_ADSETS, "max_ads": MAX_ADS, "min_daily_budget": MIN_DAILY_BUDGET, "learning_events_week": LEARNING_EVENTS_WEEK},
    }
    _cache.update(defaults_key=key, defaults=out)
    return out


def _why_placements(plc: dict, be) -> str:
    seen = lambda x: f"{_place(x['placement'])} {x['roas']:.1f}× on {_money(x['spend'])}"  # noqa: E731
    cut = [x for x in plc["losing"] if x["proposal"] == "exclude"]
    test = [x for x in plc["losing"] if x["proposal"] == "test"]
    if cut:
        return "From your data: left out " + "; ".join(seen(x) for x in cut[:2]) + (f", under half of break-even {be:.1f}×" if be else "")
    head = "From your launch defaults: manual placements" if plc["preset_manual"] else "No placement lost money: Advantage+ placements"
    return head + (f"; test {seen(test[0])} before cutting it" if test else "")


def _attr_words(spec: list[dict]) -> str:
    w = {"CLICK_THROUGH": "click", "VIEW_THROUGH": "view", "ENGAGED_VIDEO_VIEW": "engaged view"}
    return ", ".join(f"{x['window_days']}-day {w[x['event_type']]}" for x in spec)


def _place(p: str) -> str:
    plat, _, pos = str(p).partition(":")
    names = {"facebook": "Facebook", "instagram": "Instagram", "audience_network": "Audience Network", "messenger": "Messenger", "threads": "Threads"}
    pos = {"facebook_reels": "reels", "stream": "feed", "story": "stories", "*": "all"}.get(pos, pos.replace("_", " "))
    return f"{names.get(plat, plat)} {pos}"


def _all_positions(plat: str) -> list[str]:
    from core.act import deploy  # noqa: PLC0415
    return deploy.ALL_POSITIONS.get(plat, [])


def _money(v) -> str:
    if v is None:
        return "-"
    v = float(v)
    return f"₹{v / 1e5:.1f}L".replace(".0L", "L") if abs(v) >= 1e5 else f"₹{v:,.0f}"


def _why_split(head: str, by: dict, pick: str) -> str:
    """'From your data: broad 2.9× on ₹46L vs lookalike 2.3× on ₹25L' (the pick first)."""
    rows = sorted(by.items(), key=lambda kv: (kv[0] != pick, -(kv[1].get("spend") or 0)))
    parts = [f"{k} {v['roas']:.1f}× on {_money(v['spend'])}" for k, v in rows if v.get("roas")]
    if not parts:
        return f"No history yet: {pick}, Meta's default"
    if len(parts) == 1:
        return f"{head}: all of it ran as {parts[0]}"
    return f"{head}: " + " vs ".join(parts[:3])


# ------------------------------------------------------------------ creatives with their past numbers

def creatives(root: Path, q: dict | None = None) -> dict:
    q = q or {}
    key = ("creatives", _wh_key(root))
    if _cache.get("creatives_key") != key:
        con = api._ro(root)  # noqa: SLF001
        try:
            c = _q(con, """SELECT m.ad_id, m.creative_id, m.ad_name, m.format, m.primary_text, m.headline, m.cta, m.destination_url,
                                  coalesce(m.thumbnail_url, m.image_url) thumb, m.video_lengths_s, a.effective_status, a.created_time
                           FROM main.meta_creatives m LEFT JOIN raw.meta_ads a USING (ad_id)""")
            p = _q(con, "SELECT entity_id ad_id, date, attribution_setting, spend, purchases, purchase_value FROM main.meta_daily_insights WHERE level='ad'")
        finally:
            con.close()
        if not p.empty:
            p = _one(p, ["ad_id"])
            p = p.groupby("ad_id").agg(spend=("spend", "sum"), purchases=("purchases", "sum"), value=("purchase_value", "sum"),
                                       last=("date", "max")).reset_index()
            c = c.merge(p, on="ad_id", how="left")
        for k in ("spend", "purchases", "value"):
            c[k] = pd.to_numeric(c.get(k), errors="coerce").fillna(0.0)
        c["live"] = c.effective_status.astype(str).str.upper().eq("ACTIVE")
        c["cid"] = c.creative_id.fillna(c.ad_id).astype(str)
        g = c.sort_values("created_time").groupby("cid")
        rows = g.agg(ad_id=("ad_id", "last"), name=("ad_name", "last"), format=("format", "last"), text=("primary_text", "last"),
                     headline=("headline", "last"), cta=("cta", "last"), link=("destination_url", "last"), thumb=("thumb", "last"),
                     length=("video_lengths_s", "last"), spend=("spend", "sum"), purchases=("purchases", "sum"), value=("value", "sum"),
                     last=("last", "max"), live=("live", "max"), n_ads=("ad_id", "count"), created=("created_time", "max")).reset_index()
        _cache.update(creatives_key=key, creatives=rows)
    rows = _cache["creatives"]
    local = _local_thumbs(root)
    fmts = rows.format.fillna("unknown").value_counts().to_dict()
    r = rows
    if q.get("format"):
        r = r[r.format.astype(str) == q["format"]]
    if q.get("q"):
        s = str(q["q"]).lower()
        r = r[r.name.astype(str).str.lower().str.contains(s, regex=False) | r.text.astype(str).str.lower().str.contains(s, regex=False)
              | r.headline.astype(str).str.lower().str.contains(s, regex=False)]
    if q.get("live") in ("1", "true", True):
        r = r[r.live]
    sort = q.get("sort") or "spend"
    if sort == "roas":   # only creatives with at least the median spend, so a lucky small one does not lead
        floor = float(r.spend[r.spend > 0].median()) if (r.spend > 0).any() else 0.0
        r = r[r.spend >= floor].assign(_r=(r.value / r.spend.where(r.spend > 0)).fillna(-1)).sort_values(["_r", "spend"], ascending=False)
    elif sort == "recent":
        r = r.sort_values("created", ascending=False, na_position="last")
    else:
        r = r.sort_values("spend", ascending=False)
    try:
        limit = max(1, min(96, int(q.get("limit") or 24)))
    except ValueError:
        limit = 24
    out = []
    for x in r.head(limit).itertuples():
        out.append({"creative_id": x.cid, "ad_id": str(x.ad_id), "name": _txt(x.name, 80), "format": _txt(x.format, 20) or "unknown",
                    "text": _txt(x.text, 180), "headline": _txt(x.headline, 80), "cta": _txt(x.cta, 30), "link": _txt(x.link, 300),
                    "thumb": local.get(str(x.ad_id)) or local.get(x.cid) or _txt(x.thumb, 1200), "spend": round(x.spend), "purchases": round(x.purchases),
                    "roas": round(x.value / x.spend, 2) if x.spend else None, "live": bool(x.live), "n_ads": int(x.n_ads),
                    "last": str(x.last)[:10] if isinstance(x.last, (str, date, pd.Timestamp)) and str(x.last) != "NaT" else None})
    return {"creatives": out, "formats": fmts, "total": int(len(r))}


THUMB_DIR = ("outputs", "report", "img")   # images an earlier report saved, named by ad or creative id


def _local_thumbs(root: Path) -> dict:
    """Meta's image links expire; a copy saved on this computer wins (served by desk/launch/thumb)."""
    d = Path(root, *THUMB_DIR)
    if not d.is_dir():
        return {}
    return {p.stem: f"/api/desk/launch/thumb?id={p.stem}" for p in d.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")}


def read_thumb(root: Path, q: dict):
    i = str(q.get("id") or "")
    if not i.isdigit():
        raise ValueError("bad id")
    for ext, typ in ((".jpg", "image/jpeg"), (".jpeg", "image/jpeg"), (".png", "image/png"), (".webp", "image/webp")):
        p = Path(root, *THUMB_DIR, i + ext)
        if p.is_file():
            return (p.read_bytes(), typ, p.name)
    raise ValueError("no saved image")


def _txt(v, n):
    if v is None or (isinstance(v, float) and v != v):
        return None
    s = str(v)
    return s if len(s) <= n else s[: n - 1] + "…"


# ------------------------------------------------------------------ checks

def _int(v, default=None):
    try:
        return int(round(float(str(v).replace(",", ""))))
    except (TypeError, ValueError):
        return default


def check(draft: dict, d: dict) -> dict:
    """errors block the create; warnings are shown on Review. Each: {where, text}."""
    errs, warns = [], []
    c = draft.get("campaign") or {}
    adsets = draft.get("adsets") or []
    ads = draft.get("ads") or []
    cbo = str(c.get("budget_level") or "CBO").upper() == "CBO"
    if c.get("objective") not in OBJECTIVES:
        errs.append({"where": "campaign", "text": "Pick an objective."})
    if not str(c.get("name") or "").strip():
        errs.append({"where": "campaign", "text": "Give the campaign a name."})
    budgets = []
    if cbo:
        b = _int(c.get("daily_budget"))
        if b is None or b < MIN_DAILY_BUDGET:
            errs.append({"where": "campaign", "text": f"Daily budget must be at least {_money(MIN_DAILY_BUDGET)}."})
        else:
            budgets = [b / max(1, len(adsets))] * len(adsets)
    if not adsets:
        errs.append({"where": "adsets", "text": "Add at least one ad set."})
    if len(adsets) > MAX_ADSETS:
        errs.append({"where": "adsets", "text": f"Keep it to {MAX_ADSETS} ad sets or fewer."})
    for i, a in enumerate(adsets, 1):
        w = f"adset:{i}"
        if a.get("preset") not in PRESETS:
            errs.append({"where": w, "text": f"Ad set {i}: pick an audience."})
        lo, hi = _int(a.get("age_min"), 18), _int(a.get("age_max"), 65)
        if not (18 <= lo <= hi <= 65):
            errs.append({"where": w, "text": f"Ad set {i}: ages must be between 18 and 65."})
        if a.get("gender", "all") not in GENDERS:
            errs.append({"where": w, "text": f"Ad set {i}: pick a gender."})
        if a.get("placements") == "manual" and not a.get("positions"):
            errs.append({"where": w, "text": f"Ad set {i}: pick at least one placement."})
        if a.get("preset") in ("lookalike", "retargeting") and not a.get("include"):
            errs.append({"where": w, "text": f"Ad set {i}: pick the {PRESETS.get(a.get('preset'), '').lower()} audiences to use."})
        if not cbo:
            b = _int(a.get("daily_budget"))
            if b is None or b < MIN_DAILY_BUDGET:
                errs.append({"where": w, "text": f"Ad set {i}: daily budget must be at least {_money(MIN_DAILY_BUDGET)}."})
            else:
                budgets.append(b)
        if a.get("preset") in ("broad", "lookalike") and not a.get("exclusions") and (d.get("audiences") or {}).get("buyers"):
            warns.append({"where": w, "text": f"Ad set {i} does not leave out past buyers."})
        if a.get("preset") == "retargeting" and set(a.get("include") or []) & set(a.get("exclusions") or []):
            errs.append({"where": w, "text": f"Ad set {i} includes and leaves out the same audience."})
    # overlap: two ad sets reaching the same people
    for i in range(len(adsets)):
        for j in range(i + 1, len(adsets)):
            a, b = adsets[i], adsets[j]
            same_pre = a.get("preset") == b.get("preset") and a.get("preset") != "lookalike"
            shared = set(a.get("include") or []) & set(b.get("include") or [])
            if same_pre or shared:
                warns.append({"where": f"adset:{j + 1}", "text": f"Ad sets {i + 1} and {j + 1} reach the same people, so they bid against each other."})
            elif {a.get("preset"), b.get("preset")} == {"broad", "lookalike"}:
                warns.append({"where": f"adset:{j + 1}", "text": f"Broad already covers lookalike people; ad sets {i + 1} and {j + 1} overlap."})
    cpa = ((d.get("data") or {}).get("account") or {}).get("cpa")
    if cpa and budgets:
        per = min(budgets) * 7 / cpa
        if per < LEARNING_EVENTS_WEEK:
            need = LEARNING_EVENTS_WEEK * cpa / 7 * (len(adsets) if cbo else 1)
            warns.append({"where": "campaign" if cbo else "adsets",
                          "text": f"About {per:.0f} purchases a week per ad set at your {_money(cpa)} cost per purchase; Meta's learning phase wants about "
                                  f"{LEARNING_EVENTS_WEEK}. That needs about {_money(_step(need))} a day{' for the campaign' if cbo else ' per ad set'}."})
    if not ads:
        errs.append({"where": "ads", "text": "Add at least one ad."})
    if len(ads) > MAX_ADS:
        errs.append({"where": "ads", "text": f"Keep it to {MAX_ADS} ads or fewer."})
    setup = _setup(draft, d)
    for k, a in enumerate(ads, 1):
        w = f"ad:{k}"
        if a.get("source") == "existing":
            if not str(a.get("creative_id") or "").strip():
                errs.append({"where": w, "text": f"Ad {k}: pick a creative."})
        else:
            if not a.get("upload"):
                errs.append({"where": w, "text": f"Ad {k}: add an image or video."})
            if not re.match(r"^https?://\S+\.\S+", str(a.get("link_url") or "")):
                errs.append({"where": w, "text": f"Ad {k}: add the website link people go to."})
            if not str(a.get("primary_text") or "").strip():
                errs.append({"where": w, "text": f"Ad {k}: write the primary text."})
            if not setup.get("page_id"):
                errs.append({"where": w, "text": "No Facebook Page found for new creatives; pull the account first."})
            if a.get("cta") and a["cta"] not in CTAS:
                errs.append({"where": w, "text": f"Ad {k}: pick a button."})
        for field, (soft, hard) in LIMITS.items():
            n = len(str(a.get(field) or ""))
            label = field.replace("_", " ")
            if n > hard:
                errs.append({"where": w, "text": f"Ad {k}: {label} is {n} characters; Meta allows {hard}."})
            elif n > soft and a.get("source") != "existing":
                warns.append({"where": w, "text": f"Ad {k}: {label} is {n} characters; people see about {soft} before \"See more\"."})
    if c.get("objective") == "OUTCOME_SALES" and not setup.get("pixel_id"):
        errs.append({"where": "campaign", "text": "No pixel found for a sales campaign."})
    return {"errors": errs, "warnings": warns, "ok": not errs}


# ------------------------------------------------------------------ the plan

def _setup(draft: dict, d: dict) -> dict:
    """The brand's setup, with the one choice the buyer may change on the screen: what Meta optimises for."""
    own = draft.get("setup") or {}
    goal = own.get("optimization_goal")
    return {**(d.get("setup") or {}), **({"optimization_goal": goal} if goal in ("OFFSITE_CONVERSIONS", "VALUE") else {})}


def _adset_name(a: dict, i: int) -> str:
    if str(a.get("name") or "").strip():
        return str(a["name"]).strip()[:120]
    g = {"all": "All", "women": "Women", "men": "Men"}.get(a.get("gender", "all"), "All")
    return f"{PRESETS.get(a.get('preset'), 'Broad')} - {g} {a.get('age_min', 18)}-{a.get('age_max', 65)}"


def _targeting(a: dict, setup: dict, preset: dict) -> tuple[dict, str | None]:
    t: dict = {"geo_locations": {"countries": setup.get("countries") or ["IN"]},
               "age_min": _int(a.get("age_min"), 18), "age_max": _int(a.get("age_max"), 65)}
    if GENDERS.get(a.get("gender", "all")):
        t["genders"] = GENDERS[a["gender"]]
    if a.get("preset") in ("lookalike", "retargeting") and a.get("include"):
        t["custom_audiences"] = [{"id": str(x)} for x in a["include"]]
    if a.get("exclusions"):
        t["excluded_custom_audiences"] = [{"id": str(x)} for x in a["exclusions"]]
    if a.get("placements") == "manual":
        pos = [str(p).split(":", 1) for p in a.get("positions") or [] if ":" in str(p)]
        have = {p for p, _ in pos}
        plats = [p for p in PLATFORMS if p in have] + sorted(have - set(PLATFORMS))
        t["publisher_platforms"] = plats
        for p in plats:
            t[f"{p}_positions"] = [x for q, x in pos if q == p]
    aa = int(setup.get("advantage_audience", preset["audience"]["advantage_audience"]))
    reason = None
    if a.get("preset") == "retargeting":
        aa, reason = 0, "CUSTOM_AUDIENCE_ONLY"
    elif aa == 0:
        reason = preset["audience"].get("off_reason") or "ADVERTISER_REQUESTED_OFF"
    t["targeting_automation"] = {"advantage_audience": aa}
    return t, reason


def build_plan(draft: dict, d: dict, ticket_id: str, preset: dict | None = None, today: date | None = None) -> dict:
    """The exact connector calls, in order. Later calls name earlier results as {{campaign_id}}, {{ad_set_id:N}},
    {{creative_id:N}} and new uploads as {{upload:<file>}}; whoever runs the plan fills them from the replies."""
    from core.act import deploy, launch_defaults  # noqa: PLC0415
    preset = preset or launch_defaults.load()
    acct = str(d.get("account_id") or "").removeprefix("act_")
    setup = _setup(draft, d)
    c = draft.get("campaign") or {}
    cbo = str(c.get("budget_level") or "CBO").upper() == "CBO"
    name = campaign_name(draft, d.get("naming") or {}, today)
    obj = c.get("objective") or "OUTCOME_SALES"
    calls = []
    camp = {"ad_account_id": acct, "campaign_name": name, "objective": obj, "buying_type": "AUCTION", "special_ad_categories": "[]"}
    if cbo:
        camp["campaign_daily_budget"] = deploy.minor(_int(c.get("daily_budget"), 0))
        camp["campaign_bid_strategy"] = c.get("bid_strategy") or "LOWEST_COST_WITHOUT_CAP"
    calls.append({"ref": "campaign", "tool": "ads_create_campaign", "args": camp, "status_after": "PAUSED"})
    goal = setup.get("optimization_goal") if obj == "OUTCOME_SALES" else OBJECTIVES[obj]
    for i, a in enumerate(draft.get("adsets") or [], 1):
        tgt, reason = _targeting(a, setup, preset)
        args = {"ad_account_id": acct, "campaign_id": "{{campaign_id}}", "ad_set_name": _adset_name(a, i), "billing_event": "IMPRESSIONS",
                "optimization_goal": goal or "OFFSITE_CONVERSIONS", "targeting": json.dumps(tgt)}
        if obj in ("OUTCOME_SALES", "OUTCOME_LEADS") and setup.get("pixel_id"):
            args["promoted_object"] = json.dumps({"pixel_id": str(setup["pixel_id"]), "custom_event_type": setup.get("event") or "PURCHASE"})
        if setup.get("attribution_spec") and obj in ("OUTCOME_SALES", "OUTCOME_LEADS"):
            args["attribution_spec"] = json.dumps(setup["attribution_spec"])
        if reason:
            args["advantage_audience_off_reason"] = reason
        if not cbo:
            args["daily_budget"] = deploy.minor(_int(a.get("daily_budget"), 0))
            args["bid_strategy"] = c.get("bid_strategy") or "LOWEST_COST_WITHOUT_CAP"
        calls.append({"ref": f"ad_set:{i}", "tool": "ads_create_ad_set", "args": args, "status_after": "PAUSED"})
    fields = launch_defaults.ad_fields(preset)
    dof = {"creative_features_spec": {f: {"enroll_status": "OPT_OUT"} for f in fields["advantage_plus_creative_opt_out_features"]}}
    new_k = 0
    ad_creative = []
    pending = []
    for k, a in enumerate(draft.get("ads") or [], 1):
        if a.get("source") == "existing":
            ad_creative.append(json.dumps({"creative_id": str(a["creative_id"])}))
            continue
        new_k += 1
        up = str(a.get("upload") or "")
        video = up.lower().endswith((".mp4", ".mov"))
        args = {"ad_account_id": acct, "page_id": str(setup.get("page_id") or ""), "name": str(a.get("name") or f"{name} - ad {k}")[:120],
                "link_url": a.get("link_url") or "", "primary_texts": [a.get("primary_text") or ""],
                "call_to_action_type": a.get("cta") or "SHOP_NOW", "url_tags": fields["url_tags"],
                "degrees_of_freedom_spec": json.dumps(dof)}
        if a.get("headline"):
            args["headlines"] = [a["headline"]]
        if a.get("description"):
            args["descriptions"] = [a["description"]]
        if setup.get("instagram_user_id"):
            args["instagram_user_id"] = str(setup["instagram_user_id"])
        args["video_id" if video else "image_hash"] = f"{{{{upload:{up}}}}}"
        pending.append({"upload": up, "kind": "video" if video else "image",
                        "what": f"Upload outputs/launch/uploads/{up} to the ad account's {'videos' if video else 'images'} first; its "
                                f"{'video id' if video else 'image hash'} replaces {{{{upload:{up}}}}}."})
        calls.append({"ref": f"creative:{new_k}", "tool": "ads_create_creative", "args": args, "status_after": "PAUSED"})
        ad_creative.append(json.dumps({"creative_id": f"{{{{creative_id:{new_k}}}}}"}))
    ads = draft.get("ads") or []
    for i, a in enumerate(draft.get("adsets") or [], 1):
        for k, ad in enumerate(ads, 1):
            nm = str(ad.get("name") or "").strip() or (f"Ad {k}" if ad.get("source") != "existing" else str(ad.get("label") or f"Ad {k}"))
            calls.append({"ref": f"ad:{i}.{k}", "tool": "ads_create_ad", "status_after": "PAUSED",
                          "args": {"ad_account_id": acct, "ad_set_id": f"{{{{ad_set_id:{i}}}}}", "ad_name": nm[:120], "creative": ad_creative[k - 1]}})
    plan = {"ticket_id": ticket_id, "op": "launch_new", "entity_type": "campaign", "entity_id": "new", "account_id": acct,
            "before": {}, "after": {"status": "PAUSED", "campaign_name": name, "ad_sets": len(draft.get("adsets") or []), "ads": len(ads) * len(draft.get("adsets") or [])},
            "mcp": calls, "api": [], "readback": {"status": "PAUSED"}, "status_after": "PAUSED", "pending": pending,
            "note": "Everything is created paused. Nothing spends until someone switches the campaign on in Ads Manager."}
    assert_paused(plan)
    return plan


def assert_paused(plan: dict) -> None:
    """Refuse any plan that could make something live."""
    if plan.get("status_after") != "PAUSED":
        raise ValueError("a launch plan must end paused")
    for c in plan.get("mcp") or []:
        if c.get("tool") not in CREATE_TOOLS:
            raise ValueError(f"{c.get('tool')} is not a create call; a launch only creates paused objects")
        if c.get("status_after") != "PAUSED":
            raise ValueError("every created object must be paused")
        blob = json.dumps(c.get("args") or {}).upper()
        if "ACTIVE" in blob.replace("INACTIVE", "") or "PUBLISH_AS_ACTIVE" in blob:
            raise ValueError("a launch call may not set anything active")


# ------------------------------------------------------------------ drafts and uploads

def _draft_id(v) -> str:
    s = str(v or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,40}", s):
        raise ValueError("bad draft id")
    return s


def save_draft(root: Path, body: dict, by: str = "owner") -> dict:
    draft = body.get("draft") if isinstance(body.get("draft"), dict) else body
    did = draft.get("id") or f"d{datetime.now().strftime('%Y%m%d%H%M%S')}{secrets.token_hex(2)}"
    did = _draft_id(did)
    draft = {**draft, "id": did, "updated": datetime.now().isoformat(timespec="seconds"), "by": by}
    raw = json.dumps(draft, ensure_ascii=False)
    if len(raw) > 200_000:
        raise ValueError("draft is too big")
    (_dir(root, "drafts") / f"{did}.json").write_text(raw, encoding="utf-8")
    d = defaults(root)
    return {"id": did, "updated": draft["updated"], "name": campaign_name(draft, d["naming"]), **check(draft, d)}


def drafts(root: Path, q: dict | None = None) -> dict:
    q = q or {}
    folder = _dir(root, "drafts")
    if q.get("id"):
        p = folder / f"{_draft_id(q['id'])}.json"
        if not p.exists():
            raise ValueError("no such draft")
        return {"draft": json.loads(p.read_text(encoding="utf-8"))}
    out = []
    for p in sorted(folder.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:20]:
        try:
            x = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        out.append({"id": x.get("id"), "name": (x.get("campaign") or {}).get("name") or "Untitled", "updated": x.get("updated"),
                    "status": x.get("status") or "draft", "ticket_id": x.get("ticket_id")})
    return {"drafts": out}


def save_upload(root: Path, body: dict) -> dict:
    typ = str(body.get("type") or "").lower()
    if typ not in UPLOAD_TYPES:
        raise ValueError("upload a JPG, PNG or WebP image, or an MP4 or MOV video")
    data = body.get("data") or ""
    if "," in data[:100]:
        data = data.split(",", 1)[1]
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        raise ValueError("the file did not arrive whole; try again") from None
    if not raw or len(raw) > MAX_UPLOAD:
        raise ValueError(f"the file must be under {MAX_UPLOAD // (1024 * 1024)} MB")
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(str(body.get("name") or "file")).stem).strip("-")[:40] or "file"
    name = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}-{stem}{UPLOAD_TYPES[typ]}"
    (_dir(root, "uploads") / name).write_bytes(raw)
    return {"upload": name, "kind": "video" if typ.startswith("video") else "image", "bytes": len(raw)}


def read_upload(root: Path, q: dict):
    name = str(q.get("name") or "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{5,120}", name) or ".." in name:
        raise ValueError("bad file name")
    p = _dir(root, "uploads") / name
    if not p.is_file():
        raise ValueError("no such upload")
    typ = next((t for t, ext in UPLOAD_TYPES.items() if name.lower().endswith(ext)), "application/octet-stream")
    return (p.read_bytes(), typ, name)


# ------------------------------------------------------------------ create

def _log(root: Path, rec: dict) -> None:
    with (_dir(root) / "launches.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


def create(root: Path, body: dict, by: str = "owner") -> dict:
    """One ticket for the whole launch, approved by the person who pressed Create. Dry run writes the plan only."""
    from core.act import deploy, launch_defaults  # noqa: PLC0415
    from core.console import controls  # noqa: PLC0415
    from core.memory.episodic_ledger import append_event  # noqa: PLC0415
    root = Path(root)
    draft = body.get("draft") if isinstance(body.get("draft"), dict) else body
    d = defaults(root)
    chk = check(draft, d)
    if chk["errors"]:
        raise ValueError("Fix these first: " + " ".join(e["text"] for e in chk["errors"]))
    cfg = controls.config(root)
    if not cfg.get("account_id"):
        raise ValueError("No Meta ad account is set for this brand (connections.yaml).")
    d = {**d, "account_id": cfg["account_id"]}
    tid = f"LA-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
    plan = build_plan(draft, d, tid, launch_defaults.load(root))
    prepared = {"status": "ready", "plan": plan}
    con = api._rw(root)  # noqa: SLF001
    try:
        append_event(con, ticket_id=tid, event_type="approved", actor=by,
                     payload={"why": "Created on the Launch screen", "channel": "console", "source": "launch", "action": "launch_new",
                              "campaign_name": plan["after"]["campaign_name"], "calls": len(plan["mcp"]), "status_after": "PAUSED"})
        if cfg["dry_run"]:
            r = deploy.execute(con, root, prepared, dry_run=True, actor=by, entity_name=plan["after"]["campaign_name"])
            status = "dry_run" if r.get("dry_run") else "failed"
            result = (f"Dry run: would create {plan['after']['campaign_name']} with {plan['after']['ad_sets']} ad sets and "
                      f"{plan['after']['ads']} ads, all paused. Nothing was sent to Meta.") if r.get("dry_run") else f"Not recorded: {r.get('why')}"
        else:
            r = deploy.execute(con, root, prepared, dry_run=False, executor=None, actor=by, entity_name=plan["after"]["campaign_name"])
            status = "waiting_for_agent" if r.get("queued") else "failed"
            result = (f"Queued for the agent: {len(plan['mcp'])} Meta calls create {plan['after']['campaign_name']} paused."
                      if r.get("queued") else f"Not queued: {r.get('why')}")
        append_event(con, ticket_id=tid, event_type="note", actor="launch",
                     payload={"kind": "launch", "status": status, "result": result, "calls": len(plan["mcp"])})
    finally:
        con.close()
    rec = {"ticket_id": tid, "at": datetime.now().isoformat(timespec="seconds"), "by": by, "mode": cfg["mode"], "status": status,
           "result": result, "campaign_name": plan["after"]["campaign_name"], "calls": len(plan["mcp"]), "draft_id": draft.get("id")}
    _log(root, rec)
    if draft.get("id"):
        try:
            p = _dir(root, "drafts") / f"{_draft_id(draft['id'])}.json"
            saved = json.loads(p.read_text(encoding="utf-8")) if p.exists() else dict(draft)
            p.write_text(json.dumps({**saved, "status": status, "ticket_id": tid}, ensure_ascii=False), encoding="utf-8")
        except (ValueError, OSError):
            pass
    plan_file = f"outputs/act/dry_run/{tid}.json" if status == "dry_run" else "outputs/act/mcp_queue.json"
    return {**rec, "dry_run": cfg["dry_run"], "plan_file": plan_file, "warnings": chk["warnings"],
            "calls": [{"ref": c["ref"], "tool": c["tool"]} for c in plan["mcp"]], "pending": plan["pending"]}


def _fill(v, ids: dict):
    if isinstance(v, str):
        return SLOT.sub(lambda m: ids.get(m.group(1), m.group(0)), v)
    if isinstance(v, list):
        return [_fill(x, ids) for x in v]
    if isinstance(v, dict):
        return {k: _fill(x, ids) for k, x in v.items()}
    return v


def _new_id(resp, keys=("id", "campaign_id", "ad_set_id", "adset_id", "creative_id", "ad_id")) -> str | None:
    if isinstance(resp, str):
        try:
            resp = json.loads(resp)
        except ValueError:
            m = re.search(r'"(?:id|\w+_id)"\s*:\s*"?(\d{6,})', resp)
            return m.group(1) if m else None
    if isinstance(resp, dict):
        for k in keys:
            if str(resp.get(k) or "").isdigit():
                return str(resp[k])
        for v in resp.values():
            x = _new_id(v, keys)
            if x:
                return x
    return None


def run_queued(root: Path, ticket_id: str, runner, uploads: dict | None = None) -> dict:
    """Run a queued launch through `runner.run_call(tool, args, cwd=...)` (injected: a Claude session with the Meta
    connector, or a fake in tests), filling each {{...}} from the earlier replies. Refuses in read mode, and refuses
    any call that is not a paused create. `uploads` maps a file name to its Meta image hash or video id."""
    from core.console import controls  # noqa: PLC0415
    if runner is None:
        raise ValueError("no runner")
    if controls.config(root)["dry_run"]:
        raise ValueError("read mode (dry run): nothing is sent to Meta")
    q = Path(root) / "outputs" / "act" / "mcp_queue.json"
    items = json.loads(q.read_text(encoding="utf-8")) if q.exists() else []
    item = next((i for i in items if i.get("ticket_id") == ticket_id), None)
    if item is None:
        raise ValueError(f"{ticket_id} is not in the queue")
    plan = {"status_after": "PAUSED", "mcp": item["calls"]}
    assert_paused(plan)
    ids = {f"upload:{k}": str(v) for k, v in (uploads or {}).items()}
    done = []
    for c in item["calls"]:
        args = _fill(c["args"], ids)
        if SLOT.search(json.dumps(args)):
            raise ValueError(f"{c['ref']}: {json.dumps(args)[:120]} still needs an earlier id or an upload")
        r = runner.run_call(c["tool"], args, cwd=root)
        if not r.get("ok"):
            return {"done": False, "steps": done, "why": f"{c['tool']} failed: {r.get('error')}"}
        new = _new_id(r.get("response"))
        if not new:
            return {"done": False, "steps": done, "why": f"{c['tool']} gave no id"}
        key = {"campaign": "campaign_id"}.get(c["ref"]) or c["ref"].replace("ad_set:", "ad_set_id:").replace("creative:", "creative_id:").replace("ad:", "ad_id:")
        ids[key] = new
        done.append({"ref": c["ref"], "tool": c["tool"], "id": new})
    q.write_text(json.dumps([i for i in items if i.get("ticket_id") != ticket_id], indent=2), encoding="utf-8")
    _log(root, {"ticket_id": ticket_id, "at": datetime.now().isoformat(timespec="seconds"), "status": "created_paused", "steps": done})
    return {"done": True, "steps": done, "campaign_id": ids.get("campaign_id")}


# ------------------------------------------------------------------ routes

@get("desk/launch/defaults")
def _r_defaults(root, q, ctx):
    return defaults(root)


@get("desk/launch/creatives")
def _r_creatives(root, q, ctx):
    return creatives(root, q)


@get("desk/launch/drafts")
def _r_drafts(root, q, ctx):
    return drafts(root, q)


@get("desk/launch/thumb")
def _r_thumb(root, q, ctx):
    return read_thumb(root, q)


@get("desk/launch/upload")
def _r_upload_get(root, q, ctx):
    return read_upload(root, q)


@post("desk/launch/draft", role="editor", write=True)
def _r_draft(root, body, ctx):
    return save_draft(root, body, ctx.get("by") or "owner")


@post("desk/launch/upload", role="editor", write=True)
def _r_upload(root, body, ctx):
    return save_upload(root, body)


@post("desk/launch/check", role="editor")
def _r_check(root, body, ctx):
    draft = body.get("draft") if isinstance(body.get("draft"), dict) else body
    d = defaults(root)
    out = check(draft, d)
    if out["ok"]:
        from core.act import launch_defaults  # noqa: PLC0415
        plan = build_plan(draft, d, "preview", launch_defaults.load(root))
        out["calls"] = [{"ref": c["ref"], "tool": c["tool"]} for c in plan["mcp"]]
        out["campaign_name"] = plan["after"]["campaign_name"]
        out["pending"] = plan["pending"]
    return out


@post("desk/launch/create", role="owner", write=True)
def _r_create(root, body, ctx):
    return create(root, body, ctx.get("by") or "owner")
