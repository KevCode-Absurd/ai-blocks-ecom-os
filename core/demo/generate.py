"""Write every raw file a demo brand needs, from clients/<brand>/demo_spec.yaml, then run the normal sync.

All money is in the brand's currency. The generator is seeded: the same spec gives the same files. It never calls a
network. What it reads besides the spec:
    inputs/source/products.json          the store's public product feed (names, SKUs, list prices, publish dates)
    inputs/source/ad_library/ads.json    public ads (copy, format, media links) saved from the Meta Ad Library
    creative_library/media/ad_library/   the ads' media files (<library id>.mp4, <id>_poster.jpg, <id>.jpg)
    inputs/source/product_photos/        product photos (<sku>.jpg), used for catalog (DPA) ads

The money ties out like a real account: ad-level days add up to ad sets, campaigns and the account to the cent; the
store report is the sum of the order lines; Meta and Google claim part of the store's sales, never more than it.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

# ------------------------------------------------------------------ fixed shapes

AGE_GENDER = [  # (age, gender, spend share, return multiplier)
    ("18-24", "female", .060, .80), ("18-24", "male", .040, .65), ("25-34", "female", .175, 1.12), ("25-34", "male", .095, .92),
    ("35-44", "female", .190, 1.18), ("35-44", "male", .095, .98), ("45-54", "female", .120, 1.08), ("45-54", "male", .055, .90),
    ("55-64", "female", .070, .95), ("55-64", "male", .030, .80), ("65+", "female", .040, .85), ("65+", "male", .015, .70),
    ("18-24", "unknown", .003, .6), ("25-34", "unknown", .004, .7), ("35-44", "unknown", .004, .7), ("45-54", "unknown", .002, .7),
    ("55-64", "unknown", .001, .6), ("65+", "unknown", .001, .6)]
PLACEMENTS = [  # (publisher_platform, platform_position, spend share, return multiplier)
    ("facebook", "feed", .30, 1.08), ("instagram", "feed", .17, 1.10), ("instagram", "instagram_reels", .17, .95),
    ("instagram", "instagram_stories", .10, .90), ("facebook", "facebook_reels", .09, .85), ("facebook", "video_feeds", .06, .80),
    ("facebook", "marketplace", .04, .78), ("threads", "threads_feed", .03, .70), ("audience_network", "an_classic", .03, .35),
    ("messenger", "messenger_inbox", .01, .55)]
DEVICES = [("iphone", .52, 1.08), ("android_smartphone", .30, .84), ("desktop", .10, 1.22), ("ipad", .06, 1.05),
           ("android_tablet", .015, .70), ("other", .005, .50)]
STATES = [  # (state, population millions, ZIP prefix, a city)
    ("California", 39.0, "9", "Los Angeles"), ("Texas", 30.5, "7", "Houston"), ("Florida", 22.6, "3", "Miami"),
    ("New York", 19.6, "1", "Brooklyn"), ("Pennsylvania", 13.0, "1", "Philadelphia"), ("Illinois", 12.5, "6", "Chicago"),
    ("Ohio", 11.8, "4", "Columbus"), ("Georgia", 11.0, "3", "Atlanta"), ("North Carolina", 10.8, "2", "Charlotte"),
    ("Michigan", 10.0, "4", "Detroit"), ("New Jersey", 9.3, "0", "Newark"), ("Virginia", 8.7, "2", "Virginia Beach"),
    ("Washington", 7.8, "9", "Seattle"), ("Arizona", 7.4, "8", "Phoenix"), ("Tennessee", 7.1, "3", "Nashville"),
    ("Massachusetts", 7.0, "0", "Boston"), ("Indiana", 6.9, "4", "Indianapolis"), ("Missouri", 6.2, "6", "Kansas City"),
    ("Maryland", 6.2, "2", "Baltimore"), ("Wisconsin", 5.9, "5", "Milwaukee"), ("Colorado", 5.9, "8", "Denver"),
    ("Minnesota", 5.7, "5", "Minneapolis"), ("South Carolina", 5.4, "2", "Columbia"), ("Alabama", 5.1, "3", "Birmingham"),
    ("Louisiana", 4.6, "7", "New Orleans"), ("Kentucky", 4.5, "4", "Louisville"), ("Oregon", 4.2, "9", "Portland"),
    ("Oklahoma", 4.1, "7", "Oklahoma City"), ("Connecticut", 3.6, "0", "Hartford"), ("Utah", 3.4, "8", "Salt Lake City"),
    ("Iowa", 3.2, "5", "Des Moines"), ("Nevada", 3.2, "8", "Las Vegas"), ("Arkansas", 3.1, "7", "Little Rock"),
    ("Mississippi", 2.9, "3", "Jackson"), ("Kansas", 2.9, "6", "Wichita"), ("New Mexico", 2.1, "8", "Albuquerque"),
    ("Nebraska", 2.0, "6", "Omaha"), ("Idaho", 2.0, "8", "Boise"), ("West Virginia", 1.8, "2", "Charleston"),
    ("Hawaii", 1.4, "9", "Honolulu"), ("New Hampshire", 1.4, "0", "Manchester"), ("Maine", 1.4, "0", "Portland"),
    ("Montana", 1.1, "5", "Billings"), ("Rhode Island", 1.1, "0", "Providence"), ("Delaware", 1.0, "1", "Wilmington"),
    ("South Dakota", .9, "5", "Sioux Falls"), ("North Dakota", .8, "5", "Fargo"), ("Alaska", .7, "9", "Anchorage"),
    ("District of Columbia", .7, "2", "Washington"), ("Vermont", .6, "0", "Burlington"), ("Wyoming", .6, "8", "Cheyenne")]
COURIERS = [("USPS Ground Advantage", .58, 0.0), ("UPS Ground", .30, .6), ("FedEx Home Delivery", .12, .9)]
CHANNELS = {  # key: (utm_source, utm_medium, GA4 source / medium, GA4 channel, conversion rate of sessions)
    "meta_paid": ("facebook", "paid", "facebook / paid", "meta_paid", .016),
    "google_cpc": ("google", "cpc", "google / cpc", "paid_search", .034),
    "email": ("klaviyo", "email", "klaviyo / email", "email", .046),
    "sms": ("postscript", "sms", "postscript / sms", "sms", .052),
    "organic_search": ("", "", "google / organic", "organic_search", .027),
    "direct": ("", "", "(direct) / (none)", "direct", .036),
    "social_organic": ("instagram", "social", "instagram / social", "organic_social", .010),
    "referral": ("", "", "reddit.com / referral", "referral", .022)}
ID_BASE = {"campaign": 120230000000000000, "adset": 120231000000000000, "ad": 120232000000000000,
           "creative": 120233000000000000}


def _spec(root: Path) -> dict:
    s = yaml.safe_load((root / "demo_spec.yaml").read_text(encoding="utf-8"))
    if not s.get("demo"):
        raise SystemExit("demo_spec.yaml must say demo: true")
    return s


def _w(path: Path, df: pd.DataFrame) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, lineterminator="\n")
    return len(df)


def _r2(x):
    return np.round(np.asarray(x, dtype=float), 2)


def _h(*parts, n: int = 20) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:n]


# ------------------------------------------------------------------ calendar and the revenue curve

def _events(spec: dict) -> pd.DataFrame:
    ev = pd.DataFrame(spec.get("calendar") or [])
    ev["start_date"] = pd.to_datetime(ev.start_date)
    ev["end_date"] = pd.to_datetime(ev.end_date)
    return ev


def _thanksgiving(y: int) -> date:
    d = date(y, 11, 1)
    while d.weekday() != 3:
        d += timedelta(days=1)
    return d + timedelta(days=21)


def day_shape(spec: dict, days: pd.DatetimeIndex) -> pd.DataFrame:
    """Per day: event multiplier on sales, sitewide discount, and whether it is a sale day."""
    ev = _events(spec)
    mult = np.ones(len(days))
    disc = np.zeros(len(days))
    sale = np.zeros(len(days), dtype=bool)
    for _, e in ev.iterrows():
        m = (days >= e.start_date) & (days <= e.end_date)
        pct = float(e.discount_pct or 0)
        kind = str(e.event_type)
        up = {"sale": 1.25 + pct / 25, "gifting": 1.18, "launch": 1.08, "seasonal": 1.08}.get(kind, 1.0)
        mult[m] = np.maximum(mult[m], up)
        disc[m] = np.maximum(disc[m], pct)
        sale[m] |= bool(e.is_sale) and pct > 0
    for i, d in enumerate(days.date):
        tg = _thanksgiving(d.year)
        if d == tg:
            mult[i] = 2.6
        elif d == tg + timedelta(days=1):
            mult[i] = 4.2
        elif d == tg + timedelta(days=4):
            mult[i] = 3.4
        elif tg + timedelta(days=2) <= d <= tg + timedelta(days=3):
            mult[i] = 2.4
        if d.month == 12 and d.day >= 20:   # after the last ship-by date for Christmas
            mult[i] *= 0.62 if d.day not in (24, 25) else 0.40
    return pd.DataFrame({"date": days, "mult": mult, "discount_pct": disc, "is_sale": sale})


def revenue_curve(spec: dict, days: pd.DatetimeIndex, rng) -> pd.DataFrame:
    r = spec["revenue"]
    mw = np.array(r["month_weights"], dtype=float)
    mw = mw / mw.sum()
    dow = np.array(r["dow_weights"], dtype=float)
    shape = day_shape(spec, days)
    noise = rng.lognormal(0, r.get("noise_pct", 7) / 100, len(days))
    w = dow[days.day_of_week] * shape.mult.to_numpy() * noise
    out = shape.copy()
    out["target_revenue"] = 0.0
    for (y, m), idx in pd.Series(range(len(days)), index=days).groupby([days.year, days.month]):
        full = pd.date_range(date(y, m, 1), periods=pd.Timestamp(y, m, 1).days_in_month)
        ann = float(r["annual"].get(y) or r["annual"].get(str(y)) or list(r["annual"].values())[-1])
        month_total = ann * mw[m - 1]
        # weight of the days not in history (the rest of this month) at their expected shape
        missing = len(full) - len(idx)
        exp_w = float(np.mean(w[idx.values])) if len(idx) else 1.0
        out.loc[idx.values, "target_revenue"] = month_total * w[idx.values] / (w[idx.values].sum() + missing * exp_w)
    return out


# ------------------------------------------------------------------ products

def _family(title: str, ptype: str, tags: list[str], p: dict) -> tuple[str, str]:
    """(product_group, product_type) from the spec: products.groups maps the store's product type to a group, and
    products.families names a family by words in the title (or a tag), first match wins."""
    t = title.lower()
    groups = p.get("groups") or {}
    main = p.get("main_group") or next(iter(groups.values()), "Products")
    group = groups.get(ptype, p.get("other_group", "Other"))
    if group != main:
        return group, group if ptype in groups else (ptype or group)
    for f in p.get("families") or []:
        if any(w.lower() in t for w in f.get("title_words") or []) or any(
                w.lower() in x.lower() for w in f.get("tag_words") or [] for x in tags):
            return group, f["name"]
    return group, p.get("default_family", group)


def products(spec: dict, root: Path, rng) -> pd.DataFrame:
    p = spec["products"]
    raw = json.loads((root / "inputs" / "source" / "products.json").read_text(encoding="utf-8"))["products"]
    rows, seen = [], set()
    for x in raw:
        v = (x.get("variants") or [{}])[0]
        sku = str(v.get("sku") or "").strip()
        price = float(v.get("price") or 0)
        if not sku or sku in seen or price <= 0 or x.get("product_type") in (p.get("skip_types") or []):
            continue
        seen.add(sku)
        tags = [str(t) for t in x.get("tags") or []]
        best = any("bestseller" in t.lower() or t.lower() == "best sellers" for t in tags)
        group, family = _family(x["title"], x.get("product_type") or "", tags, p)
        w = float(rng.lognormal(0, .6)) * (3.0 if best else 1.0) * (p.get("hero_weight", 6) if sku in p.get("heroes", []) else 1.0)
        if group != p.get("main_group"):
            w *= .45
        pct = float(p["cogs_pct"].get(x.get("product_type"), p["cogs_pct"]["default"]))
        rows.append({"sku": sku, "title": x["title"].strip(), "handle": x.get("handle"), "product_group": group,
                     "product_type": family, "price": price, "unit_cogs": round(price * pct * float(rng.uniform(.9, 1.1)), 2),
                     "published": pd.Timestamp(str(x.get("published_at") or "2020-01-01")[:10]), "weight": w,
                     "best": best})
    df = pd.DataFrame(rows).sort_values("weight", ascending=False).head(int(p.get("top_n", 70))).reset_index(drop=True)
    return df


# ------------------------------------------------------------------ ads from the library

_DOMAIN = re.compile(r"^[A-Z0-9.\-]+\.[A-Z]{2,}$")
CTAS = {"Shop now", "Learn more", "Shop Now", "Learn More", "Order now", "Get offer", "See more", "Sign up", "Buy now"}


def parse_copy(text: str) -> dict:
    """Ad Library card text -> primary text, headline, description, call to action, display link."""
    lines = [ln.strip() for ln in str(text or "").replace("​", "").split("\n") if ln.strip()]
    lines = [ln for ln in lines if not re.match(r"^\d+:\d+ / \d+:\d+$", ln)]
    cta = lines.pop() if lines and lines[-1] in CTAS else ""
    k = next((i for i, ln in enumerate(lines) if _DOMAIN.match(ln)), None)
    if k is None:
        return {"primary_text": "\n".join(lines), "headline": "", "description": "", "cta": cta, "display_link": ""}
    rest = lines[k + 1:]
    return {"primary_text": "\n".join(lines[:k]), "display_link": lines[k].lower(), "headline": rest[0] if rest else "",
            "description": " ".join(rest[1:]), "cta": cta}


def library_ads(root: Path, rng) -> pd.DataFrame:
    a = pd.DataFrame(json.loads((root / "inputs" / "source" / "ad_library" / "ads.json").read_text(encoding="utf-8")))
    parsed = pd.DataFrame([parse_copy(t) for t in a["copy"]])
    a = pd.concat([a.reset_index(drop=True), parsed], axis=1)
    a["started"] = pd.to_datetime(a.started, format="%d %b %Y", errors="coerce")
    a = a.drop_duplicates("id").reset_index(drop=True)
    # each asset's latent strength: a few great ads, most average or weak (the shape every account has)
    a["q"] = rng.lognormal(0, .75, len(a)) * np.where(a.kind == "video", 1.12, 1.0)
    a["hook"] = np.clip(rng.normal(.30, .07, len(a)) + .05 * np.log(a.q), .12, .55)
    a["hold"] = np.clip(rng.normal(.26, .06, len(a)) + .03 * np.log(a.q), .08, .5)
    a["video_len"] = np.where(a.kind == "video", rng.integers(8, 46, len(a)), 0)
    a["image_hash"] = [hashlib.md5(f"img{i}".encode()).hexdigest() for i in a.id]
    return a


def _match(text: str, words: list[str]) -> bool:
    t = text.lower()
    return any(w.lower() in t for w in words)


# ------------------------------------------------------------------ Meta: structure and days

def plan_meta(spec: dict, days: pd.DatetimeIndex, lib: pd.DataFrame, prods: pd.DataFrame, rng):
    """Campaigns, ad sets and ads with their live dates."""
    end = days[-1]
    camps, adsets, ads = [], [], []
    n = {k: 0 for k in ID_BASE}

    def nid(kind):
        n[kind] += 1
        return str(ID_BASE[kind] + n[kind] * 7919)

    lib_left = set(lib.id)
    for c in spec["meta"]["campaigns"]:
        cid = nid("campaign")
        start = pd.Timestamp(c["start"])
        stop = pd.Timestamp(c["end"]) if c.get("end") else end
        if c["key"] in (spec["meta"].get("paused_after_spending") or []):
            stop = end - pd.Timedelta(days=1)
        camps.append({**c, "campaign_id": cid, "start": start, "stop": stop})
        aud = {"asc": ["Advantage+ shopping (US)"], "dpa": ["Viewed or added to cart, 30 days"],
               "test": ["Creative test (broad, US)"], "sale": ["Broad US 18-65", "Past buyers 365 days"],
               "seasonal": ["Broad US 25-54 gift buyers", "Advantage+ audience"],
               "launch": ["Broad US 21-55", f"Interest: {spec['meta'].get('interests', ['category'])[0]}"],
               "broad": ["Broad US 18-65", "Advantage+ audience", f"Interest: {spec['meta'].get('interests', ['category'])[-1]}"]}[c["type"]]
        sets = []
        for name in aud:
            sid = nid("adset")
            sets.append(sid)
            adsets.append({"adset_id": sid, "adset_name": name, "campaign_id": cid, "campaign_name": c["name"],
                           "start": start, "stop": stop, "type": c["type"], "role": c["role"]})
        # library ads that belong here (live in the last weeks)
        mine = [] if c["type"] in ("dpa",) else [
            r for r in lib.itertuples() if r.id in lib_left and (r.started if pd.notna(r.started) else end) >= start
            and (r.started if pd.notna(r.started) else end) <= stop
            and c.get("match") and _match(f"{r.copy}", c["match"])]
        for r in mine:
            lib_left.discard(r.id)
        waves = []
        if c["type"] == "dpa":
            for i, sku in enumerate(prods.sku.head(3)):
                waves.append((start, stop, "dpa", sku))
        else:
            first_lib = min([r.started for r in mine if pd.notna(r.started)], default=stop + pd.Timedelta(days=1))
            t = start
            every = 14 if c["type"] == "test" else (6 if c["type"] in ("sale",) else 35)
            while t < min(first_lib, stop + pd.Timedelta(days=1)):
                for _ in range(int(rng.integers(3, 6))):
                    life = int(rng.integers(25, 90)) if c["type"] not in ("sale", "seasonal") else int((stop - t).days) + 1
                    waves.append((t, min(t + pd.Timedelta(days=life), stop), "hist", None))
                t += pd.Timedelta(days=every)
            for r in mine:
                waves.append((max(r.started, start) if pd.notna(r.started) else start, stop, "lib", r.id))
        for j, (a0, a1, kind, ref) in enumerate(waves):
            if kind == "lib":
                asset = lib.loc[lib.id == ref].iloc[0]
            elif kind == "hist":
                pool = lib[[_match(x, c.get("match") or []) for x in lib["copy"]]] if c.get("match") else lib
                if pool.empty:
                    pool = lib
                asset = pool.iloc[int(rng.integers(0, len(pool)))]
            else:
                asset = None
            ads.append({"ad_id": nid("ad"), "creative_id": nid("creative"), "campaign_id": cid, "campaign_name": c["name"],
                        "adset_id": sets[j % len(sets)], "start": a0, "stop": a1, "kind": kind,
                        "asset_id": None if asset is None else asset.id, "sku": ref if kind == "dpa" else None,
                        "q": float(rng.lognormal(0, .25)) * (float(asset.q) if asset is not None else 1.6)})
    # library ads no campaign matched go to the evergreen prospecting and holiday campaigns
    home = [c for c in camps if c["key"] in ("asc", "hol26", "test", "bfcm26") and c["stop"] >= end - pd.Timedelta(days=2)]
    for i, aid in enumerate(sorted(lib_left)):
        asset = lib.loc[lib.id == aid].iloc[0]
        c = home[i % len(home)]
        s = [x["adset_id"] for x in adsets if x["campaign_id"] == c["campaign_id"]]
        a0 = max(asset.started, c["start"]) if pd.notna(asset.started) else c["start"]
        ads.append({"ad_id": nid("ad"), "creative_id": nid("creative"), "campaign_id": c["campaign_id"],
                    "campaign_name": c["name"], "adset_id": s[i % len(s)], "start": a0, "stop": c["stop"], "kind": "lib",
                    "asset_id": aid, "sku": None, "q": float(rng.lognormal(0, .25)) * float(asset.q)})
    return pd.DataFrame(camps), pd.DataFrame(adsets), pd.DataFrame(ads)


def meta_days(spec: dict, curve: pd.DataFrame, camps: pd.DataFrame, ads: pd.DataFrame, lib: pd.DataFrame, rng) -> pd.DataFrame:
    """One row per ad per live day with every metric; campaign and account days are sums of these."""
    m = spec["meta"]
    libi = lib.set_index("id")
    camps = camps.set_index("campaign_id")
    rows = []
    for i, d in enumerate(curve.date):
        live_c = camps[(camps.start <= d) & (camps.stop >= d)]
        if live_c.empty:
            continue
        season = 1.0 + (.35 if d.month in (11, 12) else (-.12 if d.month == 1 else 0.0))
        spend_day = curve.target_revenue.iat[i] * m["spend_share"] * float(rng.lognormal(0, .06))
        sh = live_c.share.to_numpy(dtype=float)
        sh = sh / sh.sum()
        for (cid, c), cs in zip(live_c.iterrows(), sh):
            cspend = spend_day * cs
            live_a = ads[(ads.campaign_id == cid) & (ads.start <= d) & (ads.stop >= d)]
            if live_a.empty:
                continue
            age = (d - live_a.start).dt.days.to_numpy()
            q = live_a.q.to_numpy()
            fat = np.exp(-age / np.where(q > 1.3, 160, 70))
            learn = np.where(age < 4, .45, 1.0)
            w = (q ** 1.7) * fat * learn
            w = w / w.sum()
            spend = _r2(cspend * w)
            roas_day = c.roas * (1.06 if d.month in (11, 12) else (.92 if d.month == 1 else 1.0)) * \
                (1.08 if curve.is_sale.iat[i] else 1.0) * float(rng.lognormal(0, .10))
            rel = (q / np.average(q, weights=w)) ** .6 * np.maximum(.55, 1 - age / 420) * rng.lognormal(0, .28, len(q))
            rel = rel / np.average(rel, weights=w)
            value_target = spend * roas_day * rel
            aov = m["aov"] * (1.12 if curve.is_sale.iat[i] else 1.0) * rng.uniform(.9, 1.1, len(q))
            purch = rng.poisson(value_target / aov)
            value = _r2(purch * aov * rng.uniform(.97, 1.03, len(q)))
            cpm = m["cpm"] * season * {"dpa": 1.55, "asc": 1.0, "test": .95, "sale": 1.15}.get(c.type, 1.0) * rng.lognormal(0, .1, len(q))
            impr = np.round(spend / cpm * 1000).astype(int)
            ctr = m["link_ctr"] * q ** .3 * rng.lognormal(0, .15, len(q)) * (1.4 if c.type == "dpa" else 1.0)
            clicks = rng.binomial(np.maximum(impr, 0), np.clip(ctr, 0, .2))
            freq = np.where(c.type == "dpa", rng.uniform(2.4, 3.6, len(q)), rng.uniform(1.12, 1.55, len(q)))
            assets = live_a.asset_id.to_numpy()
            is_vid = np.array([a is not None and a in libi.index and libi.at[a, "kind"] == "video" for a in assets])
            hook = np.array([libi.at[a, "hook"] if a in libi.index else 0 for a in assets], dtype=float)
            hold = np.array([libi.at[a, "hold"] if a in libi.index else 0 for a in assets], dtype=float)
            v3 = np.where(is_vid, np.round(impr * hook), 0)
            thru = np.where(is_vid, np.round(v3 * hold), 0)
            for k in range(len(q)):
                if spend[k] <= 0:
                    continue
                rows.append((d, cid, live_a.adset_id.iat[k], live_a.ad_id.iat[k], spend[k], impr[k], int(impr[k] / freq[k]),
                             freq[k], int(clicks[k] * 1.65), clicks[k], int(clicks[k] * .79), int(purch[k] * 3.3 + rng.poisson(1)),
                             int(purch[k] * 1.8), purch[k], value[k], int(v3[k]), int(thru[k]), bool(is_vid[k])))
    cols = ["date", "campaign_id", "adset_id", "ad_id", "spend", "impressions", "reach", "frequency", "clicks", "link_clicks",
            "landing_page_views", "add_to_cart", "initiate_checkout", "purchases", "purchase_value", "video_3s_plays",
            "thruplays", "is_video"]
    return pd.DataFrame(rows, columns=cols)


# ------------------------------------------------------------------ Meta: files

MET = ["spend", "impressions", "reach", "clicks", "link_clicks", "landing_page_views", "add_to_cart", "initiate_checkout",
       "purchases", "purchase_value", "video_3s_plays", "thruplays"]


def _ratios(df: pd.DataFrame) -> pd.DataFrame:
    s = df.spend.replace(0, np.nan)
    df["roas"] = (df.purchase_value / s).round(6)
    df["cost_per_purchase"] = (df.spend / df.purchases.replace(0, np.nan)).round(4)
    df["frequency"] = (df.impressions / df.reach.replace(0, np.nan)).round(6)
    return df


def _monthly(df: pd.DataFrame, keys: list[str], names: dict) -> pd.DataFrame:
    g = df.assign(month=df.date.dt.strftime("%Y-%m")).groupby(["month", *keys])
    out = g[MET].sum().reset_index()
    span = g.date.agg(["min", "max"]).reset_index()
    out["date_start"] = span["min"].dt.strftime("%Y-%m-%d").to_numpy()
    out["date_stop"] = span["max"].dt.strftime("%Y-%m-%d").to_numpy()
    for k, mp in names.items():
        out[k] = out[mp[0]].map(mp[1])
    s = out.spend.replace(0, np.nan)
    out["purchase_roas"] = (out.purchase_value / s).round(6)
    out["cpm"] = (out.spend / out.impressions.replace(0, np.nan) * 1000).round(4)
    out["link_ctr_pct"] = (out.link_clicks / out.impressions.replace(0, np.nan) * 100).round(6)
    out["cost_per_link_click"] = (out.spend / out.link_clicks.replace(0, np.nan)).round(4)
    out["clicks_all"] = out.clicks
    out["ctr_all_pct"] = (out.clicks / out.impressions.replace(0, np.nan) * 100).round(6)
    out["cpc_all"] = (out.spend / out.clicks.replace(0, np.nan)).round(4)
    out["outbound_clicks"] = out.link_clicks
    out["website_purchases"] = out.purchases
    out["website_purchase_value"] = out.purchase_value
    out["results"] = out.purchases
    out["result_value"] = out.purchase_value
    out["frequency"] = (out.impressions / out.reach.replace(0, np.nan)).round(6)
    out["video_plays"] = (out.video_3s_plays * 1.9).round()
    out["video_p25"] = (out.video_3s_plays * .55).round()
    out["video_p50"] = (out.video_3s_plays * .34).round()
    out["video_p75"] = (out.video_3s_plays * .22).round()
    out["video_p95"] = (out.video_3s_plays * .14).round()
    out["video_p100"] = (out.video_3s_plays * .12).round()
    out["video_avg_watch_time_s"] = np.where(out.video_3s_plays > 0, np.round(3 + 6 * out.thruplays / out.video_3s_plays.replace(0, np.nan), 2), np.nan)
    out["result_type"] = "actions:offsite_conversion.fb_pixel_purchase"
    out["attribution_setting"] = "7d_click_1d_view"
    out["spend"] = _r2(out.spend)
    out["purchase_value"] = _r2(out.purchase_value)
    return out


def _split(parent: pd.DataFrame, keys: list[str], segs: list[tuple], seg_cols: list[str], rng) -> pd.DataFrame:
    """Split each parent row across segments: spend by share (with noise), value by share x return multiplier, so the
    segment rows add back up to the parent row."""
    out = []
    shares = np.array([s[-2] for s in segs], dtype=float)
    mults = np.array([s[-1] for s in segs], dtype=float)
    for r in parent.itertuples(index=False):
        sh = shares * rng.lognormal(0, .12, len(segs))
        sh = sh / sh.sum()
        vw = sh * mults * rng.lognormal(0, .15, len(segs))
        vw = vw / vw.sum()
        rd = r._asdict()
        for j, s in enumerate(segs):
            row = {k: rd[k] for k in keys}
            row.update(dict(zip(seg_cols, s[:len(seg_cols)])))
            for mcol in MET:
                if mcol not in rd:
                    continue
                f = vw[j] if mcol in ("purchases", "purchase_value", "add_to_cart", "initiate_checkout") else sh[j]
                row[mcol] = rd[mcol] * f
            out.append(row)
    df = pd.DataFrame(out)
    for mcol in MET:
        if mcol in df:
            df[mcol] = _r2(df[mcol]) if mcol in ("spend", "purchase_value") else np.round(df[mcol]).astype(int)
    return df


def write_meta(root: Path, spec: dict, camps, adsets, ads, md: pd.DataFrame, lib: pd.DataFrame, prods, rng, today) -> dict:
    meta = root / "meta"
    meta.mkdir(parents=True, exist_ok=True)
    acct = spec["brand"]["meta_account_id"].replace("act_", "")
    cname = dict(zip(camps.campaign_id, camps.name))
    sname = dict(zip(adsets.adset_id, adsets.adset_name))
    libi = lib.set_index("id")
    ads = ads.copy()

    def adname(r):
        if r.kind == "dpa":
            return f"DPA | Catalog | {r.sku}"
        a = libi.loc[r.asset_id]
        head = (a.headline or a.primary_text.split("\n")[0])[:48].strip() or "Ad"
        return f"{head} | {'Video' if a.kind == 'video' else 'Static'} | {r.ad_id[-4:]}"
    ads["ad_name"] = [adname(r) for r in ads.itertuples()]
    aname = dict(zip(ads.ad_id, ads.ad_name))
    end = md.date.max()
    last = md.groupby("ad_id").date.max()
    ads["live"] = ads.ad_id.map(last).ge(end - pd.Timedelta(days=1)) & ads.stop.ge(end)
    camps = camps.copy()
    camps["live"] = camps.stop >= end
    spent = md.groupby("campaign_id").spend.sum()
    n = {}

    # structure
    c = pd.DataFrame({
        "campaign_id": camps.campaign_id, "campaign_name": camps.name, "objective": np.where(camps.type == "asc", "OUTCOME_SALES", "OUTCOME_SALES"),
        "status": np.where(camps.live, "ACTIVE", "PAUSED"), "effective_status": np.where(camps.live, "ACTIVE", "PAUSED"),
        "buying_type": "AUCTION", "smart_promotion_type": np.where(camps.type == "asc", "AUTOMATED_SHOPPING_ADS", "GUIDED_CREATION"),
        "budget_level": np.where(camps.budget == "CBO", "CBO (campaign budget)", "ABO (ad set budget)"),
        "daily_budget": [round(float(spent.get(x, 0)) / max(1, (min(s, end) - a).days + 1) * 1.1, -1) if b == "CBO" else None
                         for x, a, s, b in zip(camps.campaign_id, camps.start, camps.stop, camps.budget)],
        "lifetime_budget": None, "spend_cap": None, "budget_remaining": None, "bid_strategy": "Highest volume",
        "pacing_type": '["standard"]', "attribution_setting": "7d_click_1d_view",
        "product_catalog_id": np.where(camps.type == "dpa", "900000000000001", None), "promoted_object": None,
        "special_ad_category_country": None, "created_time": (camps.start - pd.Timedelta(days=1)).dt.strftime("%Y-%m-%dT10:00:00+0000"),
        "start_time": camps.start.dt.strftime("%Y-%m-%dT08:00:00+0000"),
        "stop_time": [None if (s >= end) else s.strftime("%Y-%m-%dT07:59:00+0000") for s in camps.stop],
        "updated_time": camps.stop.clip(upper=end).dt.strftime("%Y-%m-%dT12:00:00+0000"),
        "n_adsets": camps.campaign_id.map(adsets.groupby("campaign_id").size()),
        "adset_optimization_goals": "OFFSITE_CONVERSIONS", "adset_conversion_events": "PURCHASE",
        "adset_attribution_settings": "7d_click_1d_view", "n_ads": camps.campaign_id.map(ads.groupby("campaign_id").size())})
    n["campaigns"] = _w(meta / "campaigns.csv", c)
    live_c = set(camps.campaign_id[camps.live])
    s = pd.DataFrame({
        "adset_id": adsets.adset_id, "adset_name": adsets.adset_name, "campaign_id": adsets.campaign_id,
        "campaign_name": adsets.campaign_name, "status": "ACTIVE",
        "effective_status": np.where(adsets.campaign_id.isin(live_c), "ACTIVE", "CAMPAIGN_PAUSED"),
        "optimization_goal": "OFFSITE_CONVERSIONS", "billing_event": "IMPRESSIONS", "bid_strategy": None,
        "daily_budget": None, "attribution_setting": "7d_click_1d_view", "conversion_event": "PURCHASE",
        "pixel_id": spec["brand"]["pixel_id"], "destination_type": "WEBSITE", "is_dynamic_creative": False,
        "created_time": adsets.start.dt.strftime("%Y-%m-%dT09:00:00+0000"), "start_time": adsets.start.dt.strftime("%Y-%m-%dT08:00:00+0000"),
        "age_min": 18, "age_max": 65, "genders": "all", "geo_countries": "US",
        "advantage_audience": np.where(adsets.adset_name.str.contains("Advantage"), 1, 0),
        "custom_audiences": np.where(adsets.adset_name.str.contains("Viewed|Past buyers"), adsets.adset_name, None),
        "detailed_targeting": np.where(adsets.adset_name.str.contains("Interest"), adsets.adset_name.str.replace("Interest: ", ""), None),
        "placements_mode": "advantage_plus_placements", "publisher_platforms": "facebook,instagram,audience_network,messenger,threads"})
    # Every column a real pull writes (core/connect/meta_structure.py), so agents that read bid or budget fields work.
    lvl = dict(zip(camps.campaign_id, camps.budget))
    days_live = dict(zip(camps.campaign_id, [max(1, (min(st, end) - a).days + 1) for a, st in zip(camps.start, camps.stop)]))
    per = adsets.groupby("campaign_id").size()
    s["budget_level"] = s.campaign_id.map(lambda x: "ABO" if lvl.get(x) == "ABO" else "CBO")
    s["daily_budget"] = [round(float(spent.get(cid, 0)) / per.get(cid, 1) / days_live.get(cid, 1) * 1.1, -1)
                         if lvl.get(cid) == "ABO" else None for cid in s.campaign_id]
    s["objective"] = "OUTCOME_SALES"
    s["n_ads"] = s.adset_id.map(ads.groupby("adset_id").size()).fillna(0).astype(int)
    for col in ("bid_amount", "bid_constraints", "lifetime_budget", "daily_min_spend_target", "daily_spend_cap",
                "budget_remaining", "attribution_spec", "promoted_object", "product_set_id", "frequency_control_specs",
                "end_time", "updated_time", "geo_regions", "geo_cities", "lookalike_audiences", "excluded_custom_audiences",
                "detailed_exclusions", "facebook_positions", "instagram_positions", "device_platforms"):
        s[col] = None
    s["n_custom_audiences"] = s.custom_audiences.notna().astype(int)
    s["pacing_type"] = '["standard"]'
    n["adsets"] = _w(meta / "adsets.csv", s)
    a = pd.DataFrame({
        "ad_id": ads.ad_id, "ad_name": ads.ad_name, "adset_id": ads.adset_id, "adset_name": ads.adset_id.map(sname),
        "campaign_id": ads.campaign_id, "campaign_name": ads.campaign_name,
        "status": np.where(ads.live, "ACTIVE", "PAUSED"), "effective_status": np.where(ads.live, "ACTIVE", np.where(ads.campaign_id.isin(live_c), "PAUSED", "CAMPAIGN_PAUSED")),
        "creative_id": ads.creative_id, "objective": "OUTCOME_SALES", "attribution_setting": "7d_click_1d_view",
        "conversion_domain": spec["brand"]["store_domain"], "created_time": ads.start.dt.strftime("%Y-%m-%dT09:30:00+0000"),
        "updated_time": ads.stop.clip(upper=end).dt.strftime("%Y-%m-%dT12:00:00+0000")})
    n["ads"] = _w(meta / "ads.csv", a)
    cr = []
    for r in ads.itertuples():
        if r.kind == "dpa":
            p = prods.loc[prods.sku == r.sku].iloc[0] if (prods.sku == r.sku).any() else prods.iloc[0]
            cr.append({"ad_id": r.ad_id, "ad_name": r.ad_name, "adset_id": r.adset_id, "campaign_id": r.campaign_id,
                       "campaign_name": r.campaign_name, "creative_id": r.creative_id, "creative_name": f"Catalog {r.sku}",
                       "creative_found": True, "object_type": "SHARE", "format": "dynamic_catalog", "ad_formats": "AUTOMATIC_FORMAT",
                       "n_primary_texts": 1, "primary_text": spec["meta"].get("dpa_primary_text", "{{product.name}}. Free shipping over $35."),
                       "n_headlines": 1, "headline": "{{product.name}}", "description": "{{product.price}}", "cta": "SHOP_NOW",
                       "destination_url": f"https://www.{spec['brand']['store_domain']}/products/{p.handle}", "n_images": 1,
                       "n_videos": 0, "image_hash": hashlib.md5(f"sku{r.sku}".encode()).hexdigest(),
                       "product_set_id": "900000000000101", "page_id": spec["brand"]["page_id"], "creative_status": "ACTIVE"})
            continue
        L = libi.loc[r.asset_id]
        vid = L.kind == "video"
        cr.append({"ad_id": r.ad_id, "ad_name": r.ad_name, "adset_id": r.adset_id, "campaign_id": r.campaign_id,
                   "campaign_name": r.campaign_name, "creative_id": r.creative_id,
                   "creative_name": f"{(L.headline or 'Ad')[:40]} {r.asset_id}", "creative_found": True,
                   "object_type": "VIDEO" if vid else "SHARE", "format": "video" if vid else "single_image",
                   "asset_optimization_type": "PLACEMENT", "ad_formats": "AUTOMATIC_FORMAT", "placement_customized": False,
                   "n_primary_texts": 1, "primary_text": L.primary_text, "n_headlines": 1 if L.headline else 0, "headline": L.headline,
                   "description": L.description, "cta": (L.cta or "Shop now").upper().replace(" ", "_"),
                   "destination_url": f"https://www.{spec['brand']['store_domain']}/", "display_link": L.display_link,
                   "url_tags": "utm_source=facebook&utm_medium=paid&utm_campaign={{campaign.id}}&utm_content={{ad.id}}",
                   "n_images": 0 if vid else 1, "n_videos": 1 if vid else 0, "n_carousel_cards": 0,
                   "video_ids": str(L.name) if vid else None, "video_lengths_s": int(L.video_len) if vid else None,
                   "image_hash": hashlib.md5(f"poster{L.name}".encode()).hexdigest() if vid else L.image_hash,
                   "page_id": spec["brand"]["page_id"], "advantage_plus_creative_on": True, "creative_status": "ACTIVE"})
    n["creatives"] = _w(meta / "creatives.csv", pd.DataFrame(cr))

    # days
    d = md.copy()
    d["date_start"] = d.date.dt.strftime("%Y-%m-%d")
    d["date_stop"] = d.date_start
    d["month"] = d.date.dt.strftime("%Y-%m")
    ad_d = _ratios(d.copy())
    ad_d["ad_name"] = ad_d.ad_id.map(aname)
    ad_d["attribution_setting"] = "7d_click_1d_view"
    ad_d["video_plays"] = np.where(ad_d.is_video, np.round(ad_d.impressions * .9), np.nan)
    ad_d["video_avg_watch_time_s"] = np.where(ad_d.is_video & (ad_d.video_3s_plays > 0), np.round(3 + 6 * ad_d.thruplays / ad_d.video_3s_plays.replace(0, np.nan), 2), np.nan)
    cols = ["date_start", "date_stop", "month", "spend", "impressions", "reach", "frequency", "link_clicks", "landing_page_views",
            "add_to_cart", "initiate_checkout", "purchases", "purchase_value", "video_3s_plays", "thruplays", "video_plays",
            "video_avg_watch_time_s", "roas", "cost_per_purchase", "campaign_id", "adset_id", "ad_id", "ad_name", "attribution_setting"]
    n["insights_ad_daily"] = _w(meta / "insights_ad_daily.csv", ad_d[cols].sort_values(["date_start", "ad_id"]))
    cd = d.groupby(["date", "date_start", "date_stop", "month", "campaign_id"])[MET].sum().reset_index()
    cd = _ratios(cd)
    cd["spend"] = _r2(cd.spend)
    cd["purchase_value"] = _r2(cd.purchase_value)
    cd["campaign_name"] = cd.campaign_id.map(cname)
    cd["objective"] = "OUTCOME_SALES"
    cd["attribution_setting"] = "7d_click_1d_view"
    ccols = ["date_start", "date_stop", "month", "spend", "impressions", "reach", "frequency", "link_clicks", "landing_page_views",
             "add_to_cart", "initiate_checkout", "purchases", "purchase_value", "video_3s_plays", "thruplays", "roas",
             "cost_per_purchase", "campaign_id", "campaign_name", "objective", "attribution_setting"]
    n["insights_campaign_daily"] = _w(meta / "insights_campaign_daily.csv", cd[ccols].sort_values(["date_start", "campaign_id"]))
    ac = d.groupby(["date", "date_start", "date_stop", "month"])[MET].sum().reset_index()
    ac = _ratios(ac)
    ac["spend"] = _r2(ac.spend)
    ac["purchase_value"] = _r2(ac.purchase_value)
    acols = ["date_start", "date_stop", "month", "spend", "impressions", "reach", "clicks", "link_clicks", "landing_page_views",
             "add_to_cart", "initiate_checkout", "purchases", "purchase_value", "roas", "frequency", "video_3s_plays", "thruplays",
             "cost_per_purchase"]
    n["insights_account_daily"] = _w(meta / "insights_account_daily.csv", ac[acols])

    # months
    cm = _monthly(d, ["campaign_id"], {"campaign_name": ("campaign_id", cname)})
    cm["objective"] = "OUTCOME_SALES"
    n["insights_campaign_monthly"] = _w(meta / "insights_campaign_monthly.csv", cm)
    sm = _monthly(d, ["campaign_id", "adset_id"], {"campaign_name": ("campaign_id", cname), "adset_name": ("adset_id", sname)})
    n["insights_adset_monthly"] = _w(meta / "insights_adset_monthly.csv", sm)
    am = _monthly(d, ["campaign_id", "adset_id", "ad_id"], {"campaign_name": ("campaign_id", cname), "adset_name": ("adset_id", sname),
                                                            "ad_name": ("ad_id", aname)})
    am["creative_id"] = am.ad_id.map(dict(zip(ads.ad_id, ads.creative_id)))
    am["video_2s_continuous_plays"] = (am.video_3s_plays * 1.15).round()
    n["insights_ad_monthly"] = _w(meta / "insights_ad_monthly.csv", am)

    # breakdowns
    acm = cm.groupby(["month"])[[*MET]].sum().reset_index()
    acm = acm.merge(cm.groupby("month").agg(date_start=("date_start", "min"), date_stop=("date_stop", "max")).reset_index())
    for name, segs, cols_ in (("age_gender", AGE_GENDER, ["age", "gender"]), ("device", DEVICES, ["device_platform"]),
                              ("region", [(s[0], s[1] / 330, 1.0 + .25 * np.sin(i)) for i, s in enumerate(STATES)], ["region"]),
                              ("placement", PLACEMENTS, ["publisher_platform", "platform_position"])):
        b = _ratios(_split(acm, ["month", "date_start", "date_stop"], segs, cols_, rng))
        n[f"insights_account_monthly_by_{name}"] = _w(meta / f"insights_account_monthly_by_{name}.csv", b)
        cb = _ratios(_split(cm, ["month", "date_start", "date_stop", "campaign_id", "campaign_name"], segs, cols_, rng))
        cb["attribution_setting"] = "7d_click_1d_view"
        n[f"insights_campaign_monthly_by_{name}"] = _w(meta / f"insights_campaign_monthly_by_{name}.csv", cb)
    cdp = cd.copy()
    cdp = _ratios(_split(cdp, ["date_start", "date_stop", "month", "campaign_id", "campaign_name", "objective"], PLACEMENTS,
                         ["publisher_platform", "platform_position"], rng))
    cdp["attribution_setting"] = "7d_click_1d_view"
    n["insights_campaign_daily_by_placement"] = _w(meta / "insights_campaign_daily_by_placement.csv", cdp)
    amg = _ratios(_split(am, ["month", "date_start", "date_stop", "campaign_id", "adset_id", "ad_id", "ad_name"], AGE_GENDER,
                         ["age", "gender"], rng))
    amg["attribution_setting"] = "7d_click_1d_view"
    n["insights_ad_monthly_by_age_gender"] = _w(meta / "insights_ad_monthly_by_age_gender.csv", amg)
    life = d.groupby(["ad_id", "adset_id", "campaign_id"])[MET].sum().reset_index()
    life["ad_name"] = life.ad_id.map(aname)
    for name, segs, cols_ in (("age_gender", AGE_GENDER, ["age", "gender"]), ("placement", PLACEMENTS, ["publisher_platform", "platform_position"])):
        b = _split(life, ["ad_id", "ad_name", "adset_id", "campaign_id"], segs, cols_, rng)
        b["roas"] = (b.purchase_value / b.spend.replace(0, np.nan)).round(6)
        b["video_plays"] = np.round(b.video_3s_plays * 1.9)
        b["video_3s_plays_derived"] = b.video_3s_plays
        b["cost_per_3s_play"] = (b.spend / b.video_3s_plays.replace(0, np.nan)).round(4)
        b["video_2s_continuous_plays"] = np.round(b.video_3s_plays * 1.15)
        n[f"insights_ad_lifetime_by_{name}"] = _w(meta / f"insights_ad_lifetime_by_{name}.csv", b.drop(columns=["reach", "clicks"], errors="ignore"))

    # rankings: a snapshot of the last 7 days each week for the last 8 weeks
    rk = []
    for wk in range(8):
        snap = end - pd.Timedelta(days=7 * wk)
        win = d[(d.date > snap - pd.Timedelta(days=7)) & (d.date <= snap)].groupby("ad_id")[["spend", "impressions"]].sum().reset_index()
        win = win[win.impressions >= 500]
        q = win.ad_id.map(dict(zip(ads.ad_id, ads.q))).rank(pct=True)
        lab = lambda p: "ABOVE_AVERAGE" if p > .66 else ("AVERAGE" if p > .25 else "BELOW_AVERAGE_35")
        for r, p in zip(win.itertuples(), q):
            rk.append({"snapshot_date": snap.strftime("%Y-%m-%d"), "since": (snap - pd.Timedelta(days=6)).strftime("%Y-%m-%d"),
                       "ad_id": r.ad_id, "ad_name": aname[r.ad_id], "spend": round(r.spend, 2), "impressions": int(r.impressions),
                       "quality_ranking": lab(p), "engagement_rate_ranking": lab(min(1, p * 1.1)),
                       "conversion_rate_ranking": lab(max(0, p * .95))})
    n["ad_rankings"] = _w(meta / "ad_rankings.csv", pd.DataFrame(rk))

    # activity log: launches, pauses, budget moves and monthly billing (times are local)
    log, cur = [], spec["brand"]["currency"]   # budget text as Meta writes it: "800.0 USD Per day"
    for r in camps.itertuples():
        log.append((r.start.strftime("%Y-%m-%d 09:12"), "Campaign created", r.campaign_id, r.name, r.campaign_id, "create", "", "ACTIVE"))
        if r.stop < end:
            log.append((r.stop.strftime("%Y-%m-%d 23:40"), "Campaign status updated", r.campaign_id, r.name, r.campaign_id, "status", "ACTIVE", "PAUSED"))
        if r.budget == "CBO":
            sp = cd[cd.campaign_id == r.campaign_id].set_index("date").spend
            wk = sp.resample("7D").mean()
            prev = None
            for t, v in wk.items():
                b = round(float(v) * 1.1, -1)
                if prev and abs(b / prev - 1) > .12:
                    log.append(((t + pd.Timedelta(hours=10)).strftime("%Y-%m-%d %H:%M"), "Campaign budget updated", r.campaign_id,
                                r.name, r.campaign_id, "composite_data", f"{prev:.1f} {cur} Per day", f"{b:.1f} {cur} Per day"))
                prev = b
    for r in ads.itertuples():
        if not r.live and r.stop < end:
            log.append((r.stop.strftime("%Y-%m-%d 18:05"), "Ad status updated", r.ad_id, r.ad_name, r.campaign_id, "status", "ACTIVE", "PAUSED"))
    for mth, v in ac.groupby(ac.date.dt.to_period("M")).spend.sum().items():
        t = min(mth.to_timestamp() + pd.offsets.MonthEnd(0), pd.Timestamp(end)).strftime("%Y-%m-%d 06:30")   # never in the future
        log.append((t, "Account billed", "0", "Meta", acct, "payment_amount", "", f"{v:.2f}"))
    lg = pd.DataFrame(log, columns=["datetime_ist", "event_type", "actor_id", "object_name", "object_id", "change_type", "old_value", "new_value"])
    lg["actor_name"] = np.where(lg.actor_id == "0", "Meta", "Media buyer (demo)")
    lg["actor_id"] = np.where(lg.actor_id == "0", "0", "100000000000009")
    lg["application_name"] = ""
    lg["campaign_id"] = lg.object_id.where(lg.object_id.isin(set(camps.campaign_id)), "")
    lg["extra_data"] = [json.dumps({"currency": spec["brand"]["currency"], "new_value": nv, "type": ct}) for nv, ct in zip(lg.new_value, lg.change_type)]
    lg = lg[["datetime_ist", "event_type", "actor_id", "actor_name", "application_name", "object_id", "object_name", "campaign_id",
             "change_type", "old_value", "new_value", "extra_data"]].sort_values("datetime_ist", ascending=False)
    n["activity_log"] = _w(meta / "activity_log.csv", lg)
    (meta / ".sync_state.json").write_text(json.dumps({"demo": True, "built": str(today)}), encoding="utf-8")
    return {"files": n, "ad_names": aname}


# ------------------------------------------------------------------ Google Ads

def google_days(spec: dict, curve: pd.DataFrame, rng) -> pd.DataFrame:
    g = spec["google"]
    cpc = {"SEARCH": 1.05, "PERFORMANCE_MAX": .82, "SHOPPING": .74, "DEMAND_GEN": .38}
    rows = []
    for i, d in enumerate(curve.date):
        total = curve.target_revenue.iat[i] * g["spend_share"] * float(rng.lognormal(0, .07))
        for c in g["campaigns"]:
            sp = round(total * c["share"] * float(rng.lognormal(0, .08)), 2)
            k = cpc[c["type"]] * (.45 if c.get("brand") else 1.0) * (1.25 if d.month in (11, 12) else 1.0)
            clicks = int(sp / k * float(rng.lognormal(0, .06)))
            ctr = {"SEARCH": .072 if c.get("brand") else .041, "PERFORMANCE_MAX": .018, "SHOPPING": .012, "DEMAND_GEN": .006}[c["type"]]
            val = sp * c["roas"] * (1.08 if curve.is_sale.iat[i] else 1.0) * float(rng.lognormal(0, .14))
            conv = round(val / 52.0 * float(rng.uniform(.95, 1.05)), 2)
            rows.append((d, c["id"], c["name"], c["type"], sp, int(clicks / ctr), clicks, conv, round(val, 2)))
    return pd.DataFrame(rows, columns=["date", "campaign_id", "campaign", "campaign_type", "spend", "impressions", "clicks",
                                       "conversions", "conversion_value"])


def write_google(root: Path, spec: dict, gd: pd.DataFrame, prods: pd.DataFrame, rng) -> dict:
    inp = root / "inputs"
    n = {}
    cs = gd.assign(date=gd.date.dt.strftime("%Y-%m-%d"), channel="google_ads", source="Google Ads export (demo)")
    n["channel_spend_google_ads"] = _w(inp / "channel_spend_google_ads.csv",
                                       cs[["date", "channel", "campaign_id", "campaign", "spend", "clicks", "conversions", "conversion_value", "source"]])
    n["google_ads/campaigns"] = _w(inp / "google_ads" / "campaigns.csv",
                                   cs[["date", "campaign_id", "campaign", "campaign_type", "spend", "impressions", "clicks", "conversions", "conversion_value"]])
    last30 = gd[gd.date > gd.date.max() - pd.Timedelta(days=30)].groupby("campaign")[["spend", "clicks", "conversions", "conversion_value"]].sum()
    # search terms and ads come from the spec: [term, match type, campaign, ad group, share of campaign spend, return
    # multiplier, quality score] and [campaign, ad group, type, headlines, descriptions, ad strength]
    terms = [tuple(x) for x in spec["google"].get("search_terms") or []]
    st = []
    for t, mt, camp, grp, sh, mult, _qs in terms:
        base = last30.loc[camp]
        sp = float(base.spend) * sh * float(rng.lognormal(0, .1))
        cl = int(float(base.clicks) * sh)
        val = float(base.conversion_value) * sh * mult
        st.append({"search_term": t, "match_type": mt, "campaign": camp, "ad_group": grp, "impressions": int(cl / .05),
                   "clicks": cl, "ctr": .05, "spend": round(sp, 2), "conversions": round(val / 52, 1), "conversion_value": round(val, 2)})
    n["google_ads/search_terms"] = _w(inp / "google_ads" / "search_terms.csv", pd.DataFrame(st))
    kw = pd.DataFrame(st).rename(columns={"search_term": "keyword"})
    kw["status"] = "ENABLED"
    kw["quality_score"] = [x[6] for x in terms]
    brand_camps = {c["name"] for c in spec["google"]["campaigns"] if c.get("brand")}
    kw["max_cpc"] = np.where(kw.campaign.isin(brand_camps), .6, 1.6)
    n["google_ads/keywords"] = _w(inp / "google_ads" / "keywords.csv", kw[["keyword", "match_type", "campaign", "ad_group", "status", "quality_score", "max_cpc", "impressions", "clicks", "spend", "conversions", "conversion_value"]])
    assets = [tuple(x) for x in spec["google"].get("rsas") or []]
    aa = []
    for camp, grp, typ, hl, ds, strength in assets:
        base = last30.loc[camp]
        aa.append({"campaign": camp, "ad_group": grp, "ad_type": typ, "headlines": hl, "descriptions": ds,
                   "final_url": f"https://www.{spec['brand']['store_domain']}/", "ad_strength": strength,
                   "impressions": int(base.clicks / .05 / 2), "clicks": int(base.clicks / 2), "spend": round(float(base.spend) / 2, 2),
                   "conversions": round(float(base.conversions) / 2, 1), "conversion_value": round(float(base.conversion_value) / 2, 2)})
    n["google_ads/ads_assets"] = _w(inp / "google_ads" / "ads_assets.csv", pd.DataFrame(aa))
    feed = pd.DataFrame({"id": prods.sku, "title": prods.title, "price": prods.price.map(lambda p: f"{p:.2f} USD"),
                         "availability": "in_stock", "condition": "new",
                         "gtin": [("" if i % 11 == 3 else f"81{int(_h('gtin', s), 16) % 10**10:010d}") for i, s in enumerate(prods.sku)],
                         "brand": spec["brand"]["name"], "product_type": prods.product_group + " > " + prods.product_type,
                         "status": ["disapproved: missing GTIN" if i % 11 == 3 else "approved" for i in range(len(prods))]})
    n["google_ads/feed"] = _w(inp / "google_ads" / "feed.csv", feed)
    return n


# ------------------------------------------------------------------ store: orders and lines

def orders(spec: dict, curve: pd.DataFrame, prods: pd.DataFrame, md: pd.DataFrame, gd: pd.DataFrame, camps: pd.DataFrame,
           today: date, rng) -> tuple[pd.DataFrame, pd.DataFrame]:
    r = spec["revenue"]
    sizes = np.array([int(k) for k in r["items_per_order"]])
    psz = np.array(list(r["items_per_order"].values()), dtype=float)
    psz = psz / psz.sum()
    ch_keys = list(spec["channels"])
    ch_p = np.array([spec["channels"][k] for k in ch_keys], dtype=float)
    price = prods.price.to_numpy()
    base_w = prods.weight.to_numpy()
    pub = prods.published.to_numpy()
    hours = np.array([.6, .4, .25, .2, .2, .3, .6, 1.2, 2, 2.6, 3, 3.3, 3.6, 3.5, 3.3, 3.3, 3.5, 4, 4.8, 5.6, 6.1, 5.8, 4.2, 2.1])
    hours = hours / hours.sum()
    st_p = np.array([s[1] for s in STATES])
    st_p = st_p / st_p.sum()
    md_by_day = {d: g for d, g in md[md.purchases > 0].groupby("date")}
    gd_by_day = {d: g for d, g in gd.groupby("date")}
    lines, ords = [], []
    next_order, cust_n = 100001, 0
    pool = np.zeros(0, dtype=np.int64)
    events = _events(spec)
    for i, d in enumerate(curve.date):
        boost = np.where((pub <= d.to_datetime64()) & (pub >= (d - pd.Timedelta(days=60)).to_datetime64()), spec["products"].get("new_launch_boost", 2.5), 1.0)
        live = pub <= d.to_datetime64()
        live |= pub < np.datetime64(spec["history"]["start"])
        w = base_w * boost * live
        w = w / w.sum()
        disc_day = float(curve.discount_pct.iat[i])
        exp_line = float((w * price).sum()) * (1 - disc_day / 100) * 1.06
        exp_order = exp_line * float((sizes * psz).sum())
        n = int(rng.poisson(curve.target_revenue.iat[i] / exp_order))
        if n == 0:
            continue
        k = rng.choice(sizes, n, p=psz)
        L = int(k.sum())
        oi = np.repeat(np.arange(n), k)
        sku_i = rng.choice(len(prods), L, p=w)
        qty = np.where(rng.random(L) < .06, 2, 1)
        code = np.where(rng.random(n) < r.get("code_use_share", .1), rng.choice([10.0, 15.0], n), 0.0)
        disc_o = np.maximum(code, disc_day) if disc_day else code
        lst = price[sku_i] * qty
        paid = _r2(lst * (1 - disc_o[oi] / 100))
        # customers: repeat buyers come from the pool of earlier buyers
        rshare = float(r["repeat_share"].get(d.year, list(r["repeat_share"].values())[-1]))
        rep = (rng.random(n) < rshare) & (len(pool) > 50)
        cid = np.empty(n, dtype=np.int64)
        cid[rep] = pool[rng.integers(0, len(pool), int(rep.sum()))] if rep.any() else []
        new_n = int((~rep).sum())
        cid[~rep] = np.arange(cust_n, cust_n + new_n)
        cust_n += new_n
        pool = np.concatenate([pool, cid[~rep]])
        # channel and UTMs (sale days lean on email and SMS)
        p = ch_p.copy()
        if curve.is_sale.iat[i]:
            p[ch_keys.index("email")] *= 1.7
            p[ch_keys.index("sms")] *= 1.8
        p = p / p.sum()
        ch = rng.choice(len(ch_keys), n, p=p)
        utm_c = np.full(n, "", dtype=object)
        utm_a = np.full(n, "", dtype=object)
        mm = ch == ch_keys.index("meta_paid")
        if mm.any() and d in md_by_day:
            g = md_by_day[d]
            pw = g.purchases.to_numpy(dtype=float)
            j = rng.choice(len(g), int(mm.sum()), p=pw / pw.sum())
            utm_c[mm] = g.campaign_id.to_numpy()[j]
            utm_a[mm] = g.ad_id.to_numpy()[j]
        gm = ch == ch_keys.index("google_cpc")
        if gm.any() and d in gd_by_day:
            g = gd_by_day[d]
            pw = g.conversions.to_numpy(dtype=float) + .01
            utm_c[gm] = g.campaign_id.to_numpy()[rng.choice(len(g), int(gm.sum()), p=pw / pw.sum())]
        em = ch == ch_keys.index("email")
        utm_c[em] = np.where(rng.random(int(em.sum())) < .55, f"campaign_{d:%Y_%m_%d}",
                             rng.choice(["flow_welcome_series", "flow_abandoned_checkout", "flow_browse_abandon", "flow_post_purchase", "flow_winback"], int(em.sum())))
        sm = ch == ch_keys.index("sms")
        utm_c[sm] = np.where(rng.random(int(sm.sum())) < .6, f"sms_{d:%Y_%m_%d}", "sms_flow_abandoned_cart")
        secs = (rng.choice(24, n, p=hours) * 3600 + rng.integers(0, 3600, n)).astype(int)
        ts = d + pd.to_timedelta(secs, unit="s")
        ids = np.arange(next_order, next_order + n)
        next_order += n
        ret = rng.random(n) < r.get("return_rate", .02)
        first_line = np.r_[0, np.cumsum(k)[:-1]]
        ret_line = np.zeros(L, dtype=bool)
        ret_line[first_line[ret]] = True
        st = rng.choice(len(STATES), n, p=st_p)
        age = (pd.Timestamp(today) - d).days
        lines.append(pd.DataFrame({
            "order_id": ids[oi], "line_id": np.concatenate([np.arange(1, x + 1) for x in k]), "cust": cid[oi], "order_ts": ts[oi],
            "sku_i": sku_i, "quantity": qty, "price": paid, "discount": _r2(lst - paid),
            "returned": ret_line, "refund": np.where(ret_line, paid, 0.0), "ch": ch[oi], "utm_campaign": utm_c[oi], "utm_content": utm_a[oi],
            "status": "delivered" if age > 6 else "open"}))
        ords.append(pd.DataFrame({"order_id": ids, "cust": cid, "ts": ts, "state_i": st, "ch": ch, "items": k, "ret": ret,
                                  "disc": disc_o, "age": age}))
    ln = pd.concat(lines, ignore_index=True)
    od = pd.concat(ords, ignore_index=True)
    ln["sku"] = prods.sku.to_numpy()[ln.sku_i]
    ln["product_name"] = prods.title.to_numpy()[ln.sku_i]
    ln["product_group"] = prods.product_group.to_numpy()[ln.sku_i]
    ln["product_type"] = prods.product_type.to_numpy()[ln.sku_i]
    cmap = {c: _h("cust", spec["seed"], c) for c in np.unique(od.cust)}
    ln["customer_id"] = ln.cust.map(cmap)
    od["customer_id"] = od.cust.map(cmap)
    src = np.array([CHANNELS[k][0] for k in ch_keys], dtype=object)
    med = np.array([CHANNELS[k][1] for k in ch_keys], dtype=object)
    ln["utm_source"] = src[ln.ch]
    ln["utm_medium"] = med[ln.ch]
    ln["payment_mode"] = "prepaid"
    ln["order_ts"] = ln.order_ts.dt.strftime("%Y-%m-%d %H:%M:%S")
    ln = ln[["order_id", "line_id", "customer_id", "order_ts", "sku", "product_name", "product_group", "product_type", "quantity",
             "price", "discount", "payment_mode", "status", "returned", "refund", "utm_source", "utm_medium", "utm_campaign",
             "utm_content"]]
    od["channel"] = np.array(ch_keys, dtype=object)[od.ch]
    return ln, od


def write_store(root: Path, spec: dict, ln: pd.DataFrame, od: pd.DataFrame, prods: pd.DataFrame, today: date, rng) -> dict:
    inp = root / "inputs"
    r = spec["revenue"]
    n = {"order_lines": _w(inp / "order_lines.csv", ln)}
    ln_d = pd.to_datetime(ln.order_ts.str[:10])
    m = ln.assign(month=ln_d.dt.strftime("%Y-%m"), date=ln_d.dt.strftime("%Y-%m-%d"))
    mo = m.groupby("month").agg(sales=("price", "sum"), orders=("order_id", "nunique"), items=("quantity", "sum"),
                                return_items=("returned", "sum"), refunds=("refund", "sum")).reset_index()
    mo["cod_share_pct"] = 0.0
    mo["net_sales"] = mo.sales - mo.refunds
    for c in ("sales", "refunds", "net_sales"):
        mo[c] = _r2(mo[c])
    n["store_monthly"] = _w(inp / "store_monthly.csv", mo)
    dy = m.groupby("date").agg(sales=("price", "sum"), orders=("order_id", "nunique"), refunds=("refund", "sum"),
                               items=("quantity", "sum")).reset_index()
    dy["net_sales"] = dy.sales - dy.refunds
    for c in ("sales", "refunds", "net_sales"):
        dy[c] = _r2(dy[c])
    n["store_daily"] = _w(inp / "store_daily.csv", dy)
    cat = m.groupby(["month", "product_group", "product_type"]).agg(sales=("price", "sum"), items=("quantity", "sum")).reset_index()
    cat["sales"] = _r2(cat.sales)
    n["sales_by_category_monthly"] = _w(inp / "sales_by_category_monthly.csv", cat)

    # order level (the founder money view) and shipments
    tot = ln.groupby("order_id").agg(subtotal=("price", "sum"), discounts=("discount", "sum"), refunded=("refund", "sum"),
                                     units=("quantity", "sum")).reset_index()
    od = od.merge(tot, on="order_id")
    names = (ln.product_name + " \u00d7 " + ln.quantity.astype(str)).groupby(ln.order_id).agg("; ".join)
    ship_charge = np.where(od.subtotal < r.get("free_shipping_over", 35), r.get("shipping_charge", 5.99), 0.0)
    off = spec["brand"].get("utc_offset", "-08:00")
    st = np.array([s[0] for s in STATES], dtype=object)
    zp = np.array([s[2] for s in STATES], dtype=object)
    city = np.array([s[3] for s in STATES], dtype=object)
    zips = [f"{zp[i]}{int(x):04d}" for i, x in zip(od.state_i, rng.integers(0, 10000, len(od)))]
    o = pd.DataFrame({
        "order_id": od.order_id, "order_name": "#" + od.order_id.astype(str), "created_at": od.ts.dt.strftime("%Y-%m-%dT%H:%M:%S") + off,
        "payment_mode": "prepaid", "gross_total": _r2(od.subtotal + ship_charge), "subtotal": _r2(od.subtotal),
        "discounts": _r2(od.discounts), "tax": 0.0, "shipping_collected": ship_charge, "refunded": _r2(od.refunded), "cancelled": False,
        "financial_status": np.where(od.refunded > 0, "partially_refunded", "paid"),
        "fulfillment_status": np.where(od.age > 1, "fulfilled", "unfulfilled"), "state": st[od.state_i], "pincode": zips,
        "products": od.order_id.map(names), "units": od.units, "owner_test": False, "excluded_reason": "", "tags": od.channel})
    n["orders"] = _w(inp / "orders.csv", o)
    cour = rng.choice(len(COURIERS), len(od), p=[c[1] for c in COURIERS])
    u = rng.random(len(od))
    cb = u < r.get("chargeback_rate", .003)
    lost = (u >= .003) & (u < .006)
    status = np.where(od.ret, "returned", np.where(cb, "chargeback", np.where(lost, "lost", "delivered")))
    status = np.where(od.age <= 4, "in_transit", status)
    ship_dt = od.ts.dt.normalize() + pd.to_timedelta(np.where(od.ts.dt.day_of_week >= 5, 7 - od.ts.dt.day_of_week, 1), unit="D")
    deliv = ship_dt + pd.to_timedelta(rng.integers(2, 6, len(od)) + np.array([c[2] for c in COURIERS])[cour].round().astype(int), unit="D")
    status_dt = np.where(status == "returned", (deliv + pd.to_timedelta(rng.integers(6, 20, len(od)), unit="D")).dt.strftime("%Y-%m-%d"),
                         deliv.dt.strftime("%Y-%m-%d"))
    s = pd.DataFrame({"order_id": od.order_id, "ship_date": ship_dt.dt.strftime("%Y-%m-%d"), "pincode": "", "zip": zips,
                      "city": city[od.state_i], "state": st[od.state_i], "country": "US",
                      "courier": np.array([c[0] for c in COURIERS], dtype=object)[cour], "payment_mode": "prepaid", "status": status,
                      "status_date": np.where(status == "in_transit", "", status_dt),
                      "shipping_cost": _r2(4.15 + .55 * (od.units - 1) + np.array([c[2] for c in COURIERS])[cour] + rng.normal(0, .35, len(od)).clip(-.8, .8))})
    n["shipments"] = _w(inp / "shipments.csv", s)
    return {"files": n, "orders": od}


def write_costs(root: Path, spec: dict, prods: pd.DataFrame, start: str) -> dict:
    inp = root / "inputs"
    c = spec["costs"]
    cur = spec["brand"]["currency"]
    n = {}
    sk = pd.DataFrame({"sku": prods.sku, "product_title": prods.title, "product_group": prods.product_group,
                       "product_type": prods.product_type, "unit_cogs": prods.unit_cogs, "valid_from": start, "currency": cur,
                       "cogs_source": "csv"})
    n["sku_cogs"] = _w(inp / "sku_cogs.csv", sk)
    cm = prods.groupby(["product_group", "product_type"]).apply(lambda g: 100 * (1 - (g.unit_cogs / g.price).mean()), include_groups=False).reset_index(name="gross_margin_pct")
    cm["gross_margin_pct"] = cm.gross_margin_pct.round(1)
    cm["basis"] = "demo: average of the SKU costs in sku_cogs.csv over list price"
    n["category_margins"] = _w(inp / "category_margins.csv", cm)
    rows = [("tax_pct_included_in_price", 0, "%", "US prices exclude sales tax; tax is collected on top and paid to the states"),
            ("shipping_per_order", c["shipping_per_order"], cur, "3PL pick, pack and postage after shipping the customer paid (demo)"),
            ("packaging_per_order", c["packaging_per_order"], cur, "mailer box and filler (demo)"),
            ("gateway_fee_pct_prepaid", round(c["gateway_fee_pct"] + 100 * c["gateway_fee_fixed"] / 49, 2), "%", "Shopify Payments 2.9% + 30c on a $49 order (demo)"),
            ("return_rate_pct", round(100 * spec["revenue"]["return_rate"], 2), "%", "orders with an item returned (demo)"),
            ("reverse_shipping_per_return", c["reverse_shipping_per_return"], cur, "prepaid return label (demo)"),
            ("chargeback_rate_pct_prepaid", round(100 * spec["revenue"]["chargeback_rate"], 2), "%", "card disputes lost (demo)"),
            ("chargeback_fee", c["chargeback_fee"], cur, "Shopify Payments dispute fee (demo)"),
            ("rto_rate_of_cod_pct", 0, "%", "no cash on delivery in the US"), ("rto_cost_per_rto_order", 0, cur, "no cash on delivery"),
            ("restock_loss_pct", c["restock_loss_pct"], "%", "returned items that cannot be resold (opened, damaged)"),
            ("cod_rto_on", 0, "on/off", "Default for global_prepaid: off"), ("returns_on", 1, "on/off", "Default for global_prepaid: on"),
            ("chargebacks_on", 1, "on/off", "Default for global_prepaid: on"), ("refunds_no_return_on", 0, "on/off", "off")]
    n["cost_assumptions"] = _w(inp / "cost_assumptions.csv", pd.DataFrame(rows, columns=["key", "value", "unit", "basis"]).assign(valid_from=""))
    # founder view: one bill-of-materials line per SKU, so the founder engine costs each order exactly
    n["bom"] = _w(inp / "bom.csv", pd.DataFrame({"component": prods.sku.str.lower(), "unit": "unit", "unit_cost": prods.unit_cogs,
                                                 "pieces_per_kit": 0, "kit_line_cost": 0, "valid_from": start,
                                                 "source": "demo: landed cost per unit (factory, freight, duty)"}))
    n["sku_recipe"] = _w(inp / "sku_recipe.csv", pd.DataFrame({"product_match": prods.title, "component": prods.sku.str.lower(),
                                                               "qty_per_unit": 1, "note": "one unit"}))
    return n


def write_ops(root: Path, spec: dict, ln: pd.DataFrame, prods: pd.DataFrame, today: date, rng) -> dict:
    """Stock today and its history, the sales calendar."""
    inp = root / "inputs"
    n = {}
    t = pd.Timestamp(today)
    dd = pd.to_datetime(ln.order_ts.str[:10])
    units = ln.assign(d=dd).groupby(["d", "sku"]).quantity.sum()
    v30 = ln[dd > t - pd.Timedelta(days=30)].groupby("sku").quantity.sum() / 30
    lead = int(spec["costs"].get("stock_lead_time_days", 75))
    rows, hist = [], []
    for i, p in enumerate(prods.itertuples()):
        v = float(v30.get(p.sku, 0))
        cover = float(rng.lognormal(np.log(70), .45))
        if i in (1, 4):
            cover = 9.0        # two bestsellers running low: reorder now
        if i in (17,):
            cover = 0.0        # one sold out
        on = int(round(v * cover))
        inc = int(round(v * 90)) if cover < 40 or i % 5 == 0 else 0
        inc_d = (t + pd.Timedelta(days=int(rng.integers(12, 55)))).strftime("%Y-%m-%d") if inc else ""
        rows.append({"sku": p.sku, "on_hand": on, "incoming": inc, "incoming_date": inc_d, "lead_time_days": lead,
                     "location": "3PL West (Ontario, CA)", "name": p.title})
        cur = on
        for k in range(120):
            d = t - pd.Timedelta(days=k)
            hist.append({"date": d.strftime("%Y-%m-%d"), "sku": p.sku, "on_hand": max(0, cur)})
            cur += int(units.get((d, p.sku), 0))
            if k and k % 45 == 0:
                cur -= int(v * 45)     # a delivery landed: before it, there was less on hand
    n["stock"] = _w(inp / "stock.csv", pd.DataFrame(rows))
    n["stock_history"] = _w(inp / "stock_history.csv", pd.DataFrame(hist).sort_values(["date", "sku"]))
    ev = pd.DataFrame(spec["calendar"])
    # the warehouse allows sale, festival, launch, stockout, tracking_bug, other
    ev["event_type"] = ev.event_type.map(lambda t: t if t in ("sale", "festival", "launch", "stockout", "tracking_bug") else
                                         "festival" if t == "gifting" else "other")
    ev["status"] = "confirmed"
    ev["source"] = "owner"
    ev["evidence"] = "demo calendar"
    ev["notes"] = np.where(ev.is_sale, "sitewide code, free shipping over $35", "")
    ev["gift_min_order"] = ""
    ev["gift_cost"] = ""
    n["sales_calendar"] = _w(inp / "sales_calendar.csv", ev[["event_name", "start_date", "end_date", "event_type", "discount_pct",
                                                              "is_sale", "status", "source", "evidence", "notes", "gift_min_order", "gift_cost"]])
    return n


def write_ga4(root: Path, spec: dict, od: pd.DataFrame, ln: pd.DataFrame, today: date, rng) -> dict:
    g = root / "inputs" / "ga4"
    g.mkdir(parents=True, exist_ok=True)
    rev = ln.groupby("order_id").price.sum()
    od = od.assign(rev=od.order_id.map(rev), date=od.ts.dt.strftime("%Y-%m-%d"))
    seen = .92   # GA4 sees about 92% of orders (consent and ad blockers)
    t = od.groupby(["date", "channel"]).agg(purchases=("order_id", "size"), revenue=("rev", "sum")).reset_index()
    t["purchases"] = np.round(t.purchases * seen).astype(int)
    t["revenue"] = _r2(t.revenue * seen)
    cvr = t.channel.map({k: v[4] for k, v in CHANNELS.items()})
    t["sessions"] = np.round(t.purchases / cvr * rng.lognormal(0, .05, len(t))).astype(int)
    t["engaged_sessions"] = np.round(t.sessions * np.where(t.channel == "meta_paid", .48, .66)).astype(int)
    t["engagement_rate"] = (t.engaged_sessions / t.sessions.replace(0, np.nan)).round(4)
    t["avg_engagement_s"] = np.round(rng.uniform(38, 95, len(t)), 1)
    t["add_to_carts"] = np.round(t.purchases * 3.1).astype(int)
    t["checkouts"] = np.round(t.purchases * 1.7).astype(int)
    t["source_medium"] = t.channel.map({k: v[2] for k, v in CHANNELS.items()})
    t["source"] = t.source_medium.str.split(" / ").str[0]
    t["medium"] = t.source_medium.str.split(" / ").str[1]
    t["campaign"] = np.where(t.channel == "meta_paid", "(meta campaigns)", np.where(t.channel == "google_cpc", "(google campaigns)", "(not set)"))
    t["ad_content"] = "(not set)"
    t["is_meta_paid"] = t.channel.eq("meta_paid")
    t["channel"] = t.channel.map({k: v[3] for k, v in CHANNELS.items()})
    n = {"traffic_daily": _w(g / "traffic_daily.csv", t[["date", "source_medium", "source", "medium", "campaign", "ad_content", "channel",
                                                        "is_meta_paid", "sessions", "engaged_sessions", "engagement_rate", "avg_engagement_s",
                                                        "add_to_carts", "checkouts", "purchases", "revenue"]])}
    day = t.groupby("date")[["sessions", "engaged_sessions", "add_to_carts", "checkouts", "purchases", "revenue"]].sum().reset_index()
    fr = []
    for dev, sh, cv in (("mobile", .73, .85), ("desktop", .23, 1.45), ("tablet", .04, 1.0)):
        x = day.copy()
        x["device"] = dev
        x["sessions"] = np.round(x.sessions * sh).astype(int)
        x["engaged_sessions"] = np.round(x.engaged_sessions * sh).astype(int)
        x["engagement_rate"] = (x.engaged_sessions / x.sessions.replace(0, np.nan)).round(4)
        x["purchase"] = np.round(x.purchases * sh * cv / 1.0).astype(int)
        x["view_item"] = np.round(x.sessions * .62).astype(int)
        x["add_to_cart"] = np.round(x.add_to_carts * sh).astype(int)
        x["view_cart"] = np.round(x.add_to_cart * .7).astype(int)
        x["begin_checkout"] = np.round(x.checkouts * sh).astype(int)
        x["add_shipping_info"] = np.round(x.begin_checkout * .82).astype(int)
        x["add_payment_info"] = np.round(x.begin_checkout * .7).astype(int)
        x["ecommerce_purchases"] = x.purchase
        x["revenue"] = _r2(x.revenue * sh * cv)
        fr.append(x)
    f = pd.concat(fr)
    n["funnel_daily"] = _w(g / "funnel_daily.csv", f[["date", "device", "sessions", "engaged_sessions", "engagement_rate", "view_item",
                                                     "add_to_cart", "view_cart", "begin_checkout", "add_shipping_info", "add_payment_info",
                                                     "purchase", "ecommerce_purchases", "revenue"]])
    geo = []
    top = STATES[:15]
    pop = np.array([s[1] for s in top])
    for meta_flag in (True, False):
        x = t[t.is_meta_paid == meta_flag].groupby("date")[["sessions", "engaged_sessions", "add_to_carts", "checkouts", "purchases", "revenue"]].sum().reset_index()
        for (stn, popm, _, _), sh in zip(top, pop / 330):
            for dev, dsh in (("mobile", .76), ("desktop", .24)):
                y = x.copy()
                k = sh * dsh * float(rng.lognormal(0, .1))
                for col in ("sessions", "engaged_sessions", "add_to_carts", "checkouts", "purchases"):
                    y[col] = np.round(y[col] * k).astype(int)
                y["revenue"] = _r2(y.revenue * k)
                y["country"], y["region"], y["meta_region"] = "United States", stn, stn
                y["device"], y["meta_device"] = dev, "iphone" if dev == "mobile" else "desktop"
                y["os"], y["meta_os"] = ("iOS", "ios") if dev == "mobile" else ("Windows", "desktop")
                y["source_medium"] = "facebook / paid" if meta_flag else "(all other)"
                y["channel"] = "meta_paid" if meta_flag else "other"
                y["is_meta_paid"] = meta_flag
                geo.append(y)
    gdf = pd.concat(geo)
    n["geo_daily"] = _w(g / "geo_daily.csv", gdf[["date", "country", "region", "meta_region", "device", "meta_device", "os", "meta_os",
                                                 "source_medium", "channel", "is_meta_paid", "sessions", "engaged_sessions",
                                                 "add_to_carts", "checkouts", "purchases", "revenue"]])
    pages = spec.get("site", {}).get("landing_pages") or ["/"]
    lp = []
    tot = t.groupby(["source_medium", "channel", "is_meta_paid"])[["sessions", "engaged_sessions", "purchases", "revenue"]].sum().reset_index()
    pw = rng.dirichlet(np.ones(len(pages)) * 1.5)
    for r in tot.itertuples():
        for pg, w in zip(pages, pw):
            lp.append({"landing_page": pg, "source_medium": r.source_medium, "channel": r.channel, "is_meta_paid": r.is_meta_paid,
                       "sessions": int(r.sessions * w), "engaged_sessions": int(r.engaged_sessions * w),
                       "engagement_rate": round(r.engaged_sessions / max(1, r.sessions), 4), "purchases": int(r.purchases * w),
                       "revenue": round(float(r.revenue) * w, 2)})
    n["landing_pages"] = _w(g / "landing_pages.csv", pd.DataFrame(lp))
    (g / "pull_meta.json").write_text(json.dumps({"pull_file": "demo", "property": "000000000", "from": str(t.date.min()),
                                                  "to": str(t.date.max()), "pulled_at": f"{today}T06:00:00Z",
                                                  "brand_utm_pairs": ["facebook/paid"], "rows": n, "demo": True}, indent=2), encoding="utf-8")
    return n


def write_tracker(root: Path, spec: dict, od: pd.DataFrame, ln: pd.DataFrame, md: pd.DataFrame, gd: pd.DataFrame, today: date) -> dict:
    bt = root / "inputs" / "business_tracker"
    rev = ln.groupby("order_id").price.sum()
    o = od.assign(rev=od.order_id.map(rev), month=od.ts.dt.strftime("%Y-%m"))
    first = o.groupby("customer_id").ts.min()
    o["new"] = o.ts.eq(o.customer_id.map(first))
    m = o.groupby("month").agg(new_customers=("new", "sum"), orders=("order_id", "size"), total_sales=("rev", "sum")).reset_index()
    m["repeat_customers"] = o[~o.new].groupby("month").customer_id.nunique().reindex(m.month).fillna(0).to_numpy()
    m["facebook_spend"] = m.month.map(md.groupby(md.date.dt.strftime("%Y-%m")).spend.sum()).round(2)
    m["google_spend"] = m.month.map(gd.groupby(gd.date.dt.strftime("%Y-%m")).spend.sum()).round(2)
    m["ads_spend"] = (m.facebook_spend + m.google_spend).round(2)
    m["direct_sales"] = m.month.map(o[o.channel.isin(["direct", "organic_search"])].groupby("month").rev.sum()).round(2)
    m["aov"] = (m.total_sales / m.orders).round(2)
    m["cac"] = (m.ads_spend / m.new_customers).round(2)
    m["repeat_share"] = (m.repeat_customers / (m.repeat_customers + m.new_customers)).round(4)
    m["mer"] = (m.total_sales / m.ads_spend).round(3)
    m["total_sales"] = m.total_sales.round(2)
    m["source_sheet"] = "demo tracker"
    n = {"monthly_tracker": _w(bt / "monthly_tracker.csv", m[["month", "source_sheet", "new_customers", "repeat_customers", "ads_spend",
                                                              "direct_sales", "total_sales", "aov", "orders", "google_spend",
                                                              "facebook_spend", "cac", "repeat_share", "mer"]])}
    y = str(today.year)
    tg = []
    ann = float(spec["revenue"]["annual"].get(int(y)) or list(spec["revenue"]["annual"].values())[-1])
    mw = np.array(spec["revenue"]["month_weights"], dtype=float)
    mw = mw / mw.sum()
    ev = _events(spec)
    for i in range(12):
        mo = f"{y}-{i + 1:02d}"
        e = ev[ev.start_date.dt.strftime("%Y-%m") == mo].event_name.tolist()
        sales = round(ann * mw[i] * 1.03, -3)
        tg.append({"month": mo, "key_event": " + ".join(e), "planned_total_ad_spend": round(sales * (spec["meta"]["spend_share"] + spec["google"]["spend_share"]), -2),
                   "expected_blended_roas": round(1 / (spec["meta"]["spend_share"] + spec["google"]["spend_share"]), 2), "sales_target": sales})
    n["targets"] = _w(bt / f"targets_{y}.csv", pd.DataFrame(tg))
    return n


def write_retention(root: Path, spec: dict, od: pd.DataFrame, ln: pd.DataFrame, today: date, rng) -> dict:
    from core.connect import messaging_platforms as mp
    rev = ln.groupby("order_id").price.sum()
    o = od.assign(rev=od.order_id.map(rev))
    t = pd.Timestamp(today)
    flows = [("Welcome Series", "List", "live"), ("Abandoned Checkout", "Metric", "live"), ("Browse Abandonment", "Metric", "live"),
             ("Post-Purchase Thank You", "Metric", "live"), ("Winback 120 days", "Metric", "live"), ("Review Request", "Metric", "draft"),
             ("SMS Abandoned Cart", "Metric", "live")]
    fl = [{"id": f"F{i:04d}", "name": nme, "status": stt, "trigger_type": trg, "created": "2025-01-10", "updated": f"{today}"}
          for i, (nme, trg, stt) in enumerate(flows)]
    camps, reports = [], {"flows": {}, "campaigns": {}}
    themes = spec.get("retention", {}).get("campaign_themes") or ["New arrivals", "Best sellers"]
    for w, days in (("last_30_days", 30), ("last_90_days", 90)):
        win = o[o.ts > t - pd.Timedelta(days=days)]
        em = win[win.channel == "email"].rev.sum()
        sm = win[win.channel == "sms"].rev.sum()
        fshare = [.11, .19, .06, .05, .05, 0, .0]
        res = []
        for f, sh in zip(fl, fshare):
            if not sh and f["name"] != "SMS Abandoned Cart":
                continue
            ch = "sms" if "SMS" in f["name"] else "email"
            val = (sm * .35) if ch == "sms" else em * sh
            rcp = int(val / (.9 if ch == "email" else .35) * float(rng.uniform(.8, 1.2)) / 4)
            res.append({"groupings": {"flow_id": f["id"], "send_channel": ch},
                        "statistics": {"recipients": rcp, "conversion_value": round(float(val), 2), "open_rate": .52 if ch == "email" else None,
                                       "click_rate": .041 if ch == "email" else .09, "conversion_rate": .018, "unsubscribe_rate": .002,
                                       "spam_complaint_rate": .0001}})
        reports["flows"][w] = res
        cres = []
        for k in range(days // 3):
            d = t - pd.Timedelta(days=3 * k + 1)
            cid = f"C{d:%Y%m%d}"
            ch = "sms" if k % 4 == 3 else "email"
            if w == "last_90_days" or k < 10:
                if not any(c["id"] == cid for c in camps):
                    camps.append({"id": cid, "name": f"{'SMS' if ch == 'sms' else 'Email'} | {d:%b %d} | " +
                                  ("Black Friday early access" if d.month == 11 and d.day > 18 else themes[0] if k % 5 == 0 else themes[-1]),
                                  "channel": ch, "status": "Sent", "send_time": d.strftime("%Y-%m-%dT17:00:00Z")})
                val = (em if ch == "email" else sm) * .45 / (days / 3)
                cres.append({"groupings": {"campaign_id": cid, "send_channel": ch},
                             "statistics": {"recipients": int(rng.integers(180000, 260000)) if ch == "email" else int(rng.integers(60000, 90000)),
                                            "conversion_value": round(float(val) * float(rng.uniform(.6, 1.4)), 2), "open_rate": .44 if ch == "email" else None,
                                            "click_rate": .021 if ch == "email" else .07, "conversion_rate": .004, "unsubscribe_rate": .0025,
                                            "spam_complaint_rate": .00012}})
        reports["campaigns"][w] = cres
    lists = [{"id": "L001", "name": "Newsletter", "profile_count": 412000}, {"id": "L002", "name": "SMS subscribers", "profile_count": 96000}]
    segs = [{"id": "S001", "name": "Engaged 90 days", "profile_count": 188000}, {"id": "S002", "name": "VIP (3+ orders)", "profile_count": 14200}]
    metrics = [{"id": "M001", "name": "Placed Order"}, {"id": "M002", "name": "Started Checkout"}, {"id": "M003", "name": "Viewed Product"}]
    summ = mp.save_klaviyo_snapshot(root, flows=fl, campaigns=camps, lists=lists, segments=segs, metrics=metrics, reports=reports,
                                    source="demo", gaps=["Demo brand: every number in this snapshot is made up."],
                                    now=datetime.combine(today, datetime.min.time()))
    return {"klaviyo_snapshot": summ.get("flows")}


def write_signal(root: Path, spec: dict, md: pd.DataFrame, today: date) -> dict:
    d = md.groupby("date").purchases.sum().tail(28)
    daily = [{"day": k.strftime("%Y-%m-%d"), "browser": int(v * 1.02), "server": int(v * 1.01)} for k, v in d.items()]
    q = lambda name, s: {"event_name": name, "event_match_quality": {"composite_score": s, "match_key_feedback": [
        {"identifier": k, "coverage": {"percentage": p}, "issues": []} for k, p in
        (("email", 91), ("phone", 64), ("ip_address", 100), ("user_agent", 100), ("fbp", 97), ("fbc", 38), ("external_id", 88))]},
        "event_coverage": {"percentage": 96}, "acr": {"percentage": 7.5},
        "dedupe_key_feedback": [{"dedupe_key": "event_id", "overall_browser_coverage_from_dedupe_key": {"percentage": 98.6}}],
        "data_freshness": {"upload_frequency": "real_time"}, "event_delay": {"pct_delayed_over_24h": 0.2}}
    sig = {"dataset_id": spec["brand"]["pixel_id"], "pulled_at": str(today), "demo": True,
           "source": "demo: made-up pixel and Conversions API health (Shopify's Meta channel, server events on)",
           "window_note": "Purchase events by source, daily, last 28 days.",
           "details": {"metadata": {"dataset_id": spec["brand"]["pixel_id"], "name": f"{spec['brand']['name']} Pixel (demo)",
                                    "is_active": True, "last_fired_time": f"{today}T05:55:27-0800",
                                    "server_last_fired_time": f"{today}T05:56:10-0800",
                                    "first_party_cookie_status": "first_party_cookie_enabled", "enable_automatic_matching": True}},
           "quality": {"web": [q("Purchase", 8.6), q("InitiateCheckout", 8.1), q("AddToCart", 7.4), q("ViewContent", 6.8)]},
           "purchase_daily_by_source": daily,
           "purchase_daily_by_host": [{"day": x["day"], "host": f"www.{spec['brand']['store_domain']}", "count": x["browser"]} for x in daily]}
    (root / "meta" / "signal.json").write_text(json.dumps(sig, indent=1), encoding="utf-8")
    return {"signal_days": len(daily)}


def copy_media(root: Path, lib: pd.DataFrame, prods: pd.DataFrame) -> dict:
    """The library's media into creative_library/media/assets/ under the names the creative library expects:
    <video_id>.mp4 and its poster <video_id>_picture.jpg, <image_hash>.jpg; catalog photos as md5('sku'+sku).jpg."""
    src = root / "creative_library" / "media" / "ad_library"
    dst = root / "creative_library" / "media" / "assets"
    dst.mkdir(parents=True, exist_ok=True)
    n = 0
    for r in lib.itertuples():
        pairs = [(src / f"{r.id}.mp4", dst / f"{r.id}.mp4"), (src / f"{r.id}_poster.jpg", dst / f"{r.id}_picture.jpg")] if r.kind == "video" \
            else [(src / f"{r.id}.jpg", dst / f"{r.image_hash}.jpg")]
        for a, b in pairs:
            if a.exists() and not b.exists():
                shutil.copy2(a, b)
                n += 1
    ph = root / "inputs" / "source" / "product_photos"
    for p in prods.itertuples():
        a = ph / f"{p.sku}.jpg"
        b = dst / f"{hashlib.md5(f'sku{p.sku}'.encode()).hexdigest()}.jpg"
        if a.exists() and not b.exists():
            shutil.copy2(a, b)
            n += 1
    return {"copied": n, "assets": len(list(dst.iterdir()))}


def write_founder(root: Path, spec: dict, od: pd.DataFrame, ln: pd.DataFrame, today: date, start: str) -> dict:
    """founder.yaml (US: no GST, Shopify Payments), the card processor's fee per order, the Shopify bills."""
    inp = root / "inputs"
    c = spec["costs"]
    n = {}
    tot = ln.groupby("order_id").price.sum()
    amt = od.order_id.map(tot)
    fee = _r2(amt * c["gateway_fee_pct"] / 100 + c["gateway_fee_fixed"])
    n["gateway_ledger"] = _w(inp / "gateway_ledger.csv", pd.DataFrame({
        "payment_id": "pay_" + od.order_id.astype(str), "order_id": od.order_id, "amount": _r2(amt), "fee": fee, "tax": 0.0,
        "method": "card", "created_at": od.ts.dt.strftime("%Y-%m-%dT%H:%M:%S"), "status": "captured"}))
    rows = []
    for m in pd.period_range(start, pd.Timestamp(today), freq="M"):
        d0, d1 = m.start_time.date(), m.end_time.date()
        inv = f"DEMO-{m.strftime('%Y%m')}"
        rows.append({"date": str(d0), "category": "plan", "amount": c["platform"]["monthly"], "invoice": inv, "paid_on": str(d0),
                     "orders": "", "rate": "", "service_period": f"{d0}..{d1}", "description": f"{c['platform']['name']} plan"})
        for a in c["apps_monthly"]:
            rows.append({"date": str(d0), "category": "app", "amount": a["amount"], "invoice": inv, "paid_on": str(d0), "orders": "",
                         "rate": "", "service_period": f"{d0}..{d1}", "description": a["name"]})
    n["platform_billing"] = _w(inp / "platform_billing.csv", pd.DataFrame(rows))
    fy = {
        "founder_mode": True, "demo": True, "currency": spec["brand"]["currency"], "start_date": start,
        "gst": {"rate": 0.0, "prices_include_gst": False, "registered": False, "input_credit_on": [],
                "show": {"ads": "before_gst", "cogs": "before_gst", "shipping": "after_gst", "gateway": "before_gst"},
                "shipping_rates_include_gst": False, "ads_gst_billed_on_top": False},
        "pricing": {"prepaid_discount_per_order": 0, "prepaid_discount_applies_to": "all_prepaid_orders", "cod_extra_fee": 0},
        "payment_gateway": {"name": "Shopify Payments", "fee_pct": round(c["gateway_fee_pct"] / 100 + c["gateway_fee_fixed"] / 49, 4), "fee_gst": 0},
        "platform_fee": {"name": c["platform"]["name"], "fee_pct": 0.0, "applies_to": "prepaid", "fee_gst": 0,
                         "plan_monthly": c["platform"]["monthly"]},
        "exclude": {"owner_name_patterns": [], "order_names": [], "shopify_test_orders": True},
        "returns": {"method": "observed_by_payment_mode", "lookback_days": 120, "min_finished_orders": 10,
                    "fallback_rto_rate": {"cod": 0.0, "prepaid": 0.02}, "rto_product_recovered": True,
                    "rto_restock_loss_pct": c["restock_loss_pct"] / 100},
        "cogs": {"source": "inputs/bom.csv", "recipes": "inputs/sku_recipe.csv", "part_order_packaging": c["packaging_per_order"]},
        "opex_items": [{"name": o["name"], "amount": o["amount"], "category": o["category"], "gst_included": False, "from": start[:7]}
                       for o in c["opex_items"]],
        "capital": {"founder_equity_in": None, "opening_cash": c["opening_cash"],
                    "loans": [{"name": l["name"], "amount": l["amount"], "rate_pct": l["rate_pct"], "date": l["from"], "note": l.get("note", "")}
                              for l in c.get("loans", [])]},
        "inventory": {"amounts_include_gst": False, "purchases": []},
        "income_tax": {"provision_rate": 0.25},
    }
    # stock buys: a container landed before each season, sized to the next 90 days of product cost
    cogs = ln.assign(m=pd.to_datetime(ln.order_ts.str[:10]).dt.to_period("M"))
    unit = dict(zip(*_sku_cost(root)))
    cogs["c"] = cogs.sku.map(unit).fillna(0) * cogs.quantity
    by_m = cogs.groupby("m").c.sum()
    for m in pd.period_range(start, pd.Timestamp(today), freq="Q"):
        nxt = by_m[(by_m.index >= m.asfreq("M", "start")) & (by_m.index <= m.asfreq("M", "end"))].sum()
        if nxt > 0:
            d = (m.start_time - pd.Timedelta(days=20)).date()
            fy["inventory"]["purchases"].append({"date": str(max(d, date.fromisoformat(start))),
                                                 "item": f"Stock for {m} (demo: factory, freight and duty)", "amount": round(float(nxt), -2)})
    head = ("# DEMO BRAND founder settings. Every amount is made up by core/demo (demo_spec.yaml).\n"
            "# US store: prices exclude sales tax (collected for the states, never revenue), no GST, card fees by Shopify Payments.\n")
    (root / "founder.yaml").write_text(head + yaml.safe_dump(fy, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return n


def _sku_cost(root: Path):
    s = pd.read_csv(root / "inputs" / "sku_cogs.csv")
    return s.sku.tolist(), s.unit_cogs.tolist()


def write_brand(root: Path, spec: dict, prods: pd.DataFrame, lib: pd.DataFrame, today: date) -> dict:
    b = spec["brand"]
    cur = b["currency"]
    (root / "workspace.yaml").write_text(yaml.safe_dump({
        "agent": "d2c-meta-media-buyer", "brand": b["id"], "created": str(today), "currency": cur, "store_platform": "shopify",
        "market": b["market"], "demo": True,
        "demo_note": "Demo brand: every spend, sale, order, customer and cost number is made up (core/demo)."}, sort_keys=False), encoding="utf-8")
    (root / "connections.yaml").write_text(
        "# DEMO BRAND: offline on purpose. No token, no store that resolves, so no refresh can reach Meta, Shopify or Google.\n"
        "# The files under meta/ and inputs/ are written by python -m core.demo build. For a real brand, see INSTRUCTIONS.md.\n"
        + yaml.safe_dump({
            "meta": {"route": "api", "account_id": ""},
            "store": {"route": "csv_drop", "domain": "", "revenue_truth": "inputs/store_monthly.csv",
                      "revenue_basis": "Demo: order lines after discounts, before sales tax and shipping charged."},
            "costs": {"route": "csv"}, "stock": {"route": "csv", "file": "inputs/stock.csv"},
            "ad_channels": {"google_ads": {"route": "csv"}}, "calendar": {"market": "us"}}, sort_keys=False), encoding="utf-8")
    heroes = prods[prods.sku.isin(spec["products"]["heroes"])].title.tolist()
    cm = pd.read_csv(root / "inputs" / "category_margins.csv")
    brain = {
        "schema_version": "0.1", "brand_id": b["id"], "updated_at": f"{today}T00:00:00-08:00", "demo": True,
        "identity": {"name": b["name"], "store_domain": b["store_domain"], "store_platform": "shopify",
                     "order_source": {"kind": "csv_drop", "connection_ref": "demo generator (core/demo)"},
                     "currency": cur, "timezone": b["timezone"], "market": b["market"], "category": b["category"],
                     "spend_tier": "over_1m_usd_year", "conversion_volume": "over_500_a_day", "aov_tier": "40_to_60_usd",
                     "cash_position": "comfortable", "team_capacity": "team"},
        "economics": {"margin_mode": "POAS_EXACT", "cogs_source": {"kind": "csv", "path": "inputs/sku_cogs.csv"},
                      "category_margins_pct": {**{r.product_type: float(r.gross_margin_pct) for r in cm.itertuples()}, "default": 70.0},
                      "category_margins_basis": "Demo: made-up landed cost per SKU (inputs/sku_cogs.csv) over the public list price.",
                      "flat_fulfillment_cost": spec["costs"]["shipping_per_order"] + spec["costs"]["packaging_per_order"],
                      "payment_gateway_fee_pct": spec["costs"]["gateway_fee_pct"], "cod_rto_pct": 0},
        "catalog": {"hero_skus": heroes, "gateway_skus": prods[prods.price < 20].title.head(5).tolist(), "excluded_skus": [],
                    "notes": f"{len(prods)} products from the public store feed; prices are the real list prices; costs are made up."},
        "creative": {
            "voice": spec["creative"]["voice"], "personas": spec["creative"]["personas"],
            "banned_claims": spec["creative"].get("banned_claims", []), "must_use": spec["creative"].get("must_use", [])},
        "guardrails": {"autonomy_level": 1, "max_daily_spend": 9000, "max_scale_pct_48h": 20,
                       "kill_floor_cpa_multiple": 3, "owner_rules": ["Demo brand: nothing is ever sent to Meta, Shopify or Google."]},
    }
    (root / "brand_brain.json").write_text(json.dumps(brain, indent=2), encoding="utf-8")
    (root / "brand_theme.json").write_text(json.dumps({
        "accent": "#E8402A", "ink": "#1B1B1B", "deep": "#FFC72C", "paper": "#FFF4D6", "page": "#FFFBF2",
        "heading_font": "Arial Black", "body_font": "Helvetica Neue", "name": b["name"], "accent_text": "#C2311E",
        "muted": "#6B6257", "line": "#EADFC8", "source": "demo", "locked": False}, indent=1), encoding="utf-8")
    bb = root / "brand_brain"
    bb.mkdir(exist_ok=True)
    top = prods.head(12)
    docs = {
        "00_INDEX.md": f"# {b['name']} brand brain (DEMO)\n\nDemo brand. Product names, prices and ads are public; every sales, "
                       "cost and customer number is made up.\n\n01 identity, 02 products, 03 customers, 04 voice, "
                       "05 offers and calendar, 09 economics, 13 open questions.\n",
        "01_identity.md": f"# Identity\n\n- Store: {b['store_domain']} (Shopify), US, prices in {cur}.\n- Category: {b['category']}.\n"
                          f"- Founded {b.get('founded', '')}.\n",
        "02_products.md": "# Products\n\nTop sellers (public list prices; costs made up):\n\n" +
                          "\n".join(f"- {r.title}: ${r.price:.2f}, cost ${r.unit_cogs:.2f}" for r in top.itertuples()) + "\n",
        "03_customers.md": "# Customers\n\n" + "\n".join(f"- {p['name']}: {p['description']}" for p in brain["creative"]["personas"]) + "\n",
        "04_voice.md": "# Voice\n\n" + brain["creative"]["voice"] + "\n",
        "05_offers_and_calendar.md": "# Offers and calendar\n\n" + "\n".join(
            f"- {e['event_name']}: {e['start_date']} to {e['end_date']}" + (f", {e['discount_pct']}% off" if e.get("is_sale") else "")
            for e in spec["calendar"]) + "\n",
        "09_economics.md": f"# Economics (made up)\n\n- Revenue: about ${spec['revenue']['annual'][2026] / 1e6:.1f}M in 2026.\n"
                           f"- Product cost about 30% of price; shipping ${spec['costs']['shipping_per_order']:.2f} an order after what "
                           f"the customer paid; card fees {spec['costs']['gateway_fee_pct']}% + ${spec['costs']['gateway_fee_fixed']:.2f}.\n"
                           f"- Meta about {spec['meta']['spend_share']:.1%} of sales, Google about {spec['google']['spend_share']:.1%}.\n",
        "13_open_questions.md": "# Open questions\n\n- None: demo brand.\n",
    }
    # The nine files the Brand Brain screen reads (core/engine/brand_brain.CANONICAL_FILES); the numbered files above
    # are the older layout some agents still read.
    cr = spec["creative"]
    best = lib.sort_values("q", ascending=False).head(6)
    docs |= {
        "README.md": f"# {b['name']} (DEMO)\n\nDemo brand: product names, prices and ads are public; every sales, cost and "
                     "customer number is made up by core/demo. Files: brand-guidelines, products-and-positioning, "
                     "customer-avatars, competitors, brain, recent-changes, winning-ads.\n",
        "brand-guidelines.md": "# Brand guidelines\n\n## Voice\n\n" + cr["voice"] + "\n\n## Never say\n\n" +
                               "\n".join(f"- {x}" for x in cr.get("banned_claims") or []) + "\n\n## Always show\n\n" +
                               "\n".join(f"- {x}" for x in cr.get("must_use") or []) + "\n",
        "products-and-positioning.md": f"# Products and positioning\n\n{b['category']}.\n\nTop sellers (public list prices; "
                                       "costs made up):\n\n" + "\n".join(f"- {r.title}: ${r.price:.2f}" for r in top.itertuples()) + "\n",
        "customer-avatars.md": "# Customer avatars\n\n" + "\n".join(f"## {p['name']}\n\n{p['description']}\n" for p in cr["personas"]),
        "competitors.md": "# Competitors\n\n" + ("\n".join(f"- {c}" for c in spec.get("competitors") or []) or
                                                 "- Not filled in for the demo brand.") + "\n",
        "brain.md": "# Brain\n\n" + docs["09_economics.md"].split("\n", 2)[2] + "\n" + docs["05_offers_and_calendar.md"],
        "recent-changes.md": f"# Recent changes\n\n- {today}: demo brand built by core/demo (every number made up).\n",
        "winning-ads.md": "# Winning ads (by the demo's made-up results)\n\n" + "\n".join(
            f"- {str(r.headline or r.primary_text)[:120].strip()} ({r.kind})" for r in best.itertuples()) + "\n",
    }
    (bb / ".claude").mkdir(exist_ok=True)
    (bb / ".claude" / "CLAUDE.md").write_text(
        f"# {b['name']} brand brain\n\nDemo brand. Every sales, cost and customer number is made up: never quote them as "
        "real. Read brand-guidelines.md before writing copy.\n", encoding="utf-8")
    for k, v in docs.items():
        (bb / k).write_text(v, encoding="utf-8")
    (root / "goal.yaml").write_text(yaml.safe_dump({
        "goal": {"name": "gross_profit", "label": "Profit first", "priority": ["gross_profit", "revenue"],
                 "weights": {"gross_profit": 0.7, "revenue": 0.3},
                 "floors": {"min_roas_x_breakeven": None, "max_gross_profit_drop_pct": 10.0, "max_revenue_drop_pct": 15.0},
                 "freed_budget": "auto"},
        "set_by": "demo", "set_at": f"{today}T00:00:00", "why": "Demo brand default: profit first.", "freed_budget_now": "auto",
        "knobs_written": {}, "knobs_refused": {}, "replay": None}, sort_keys=False), encoding="utf-8")
    (root / "tuning.yaml").write_text(
        "# DEMO BRAND overrides. Money knobs are in the brand's currency (USD). Safety knobs stay on the pack defaults:\n"
        "# act.dry_run stays true and alwayson.send stays false.\n" + yaml.safe_dump({
            "creative": {"library_min_spend": 5000, "min_spend_per_label": 25000, "min_spend_per_segment_cell": 10000,
                         "trait_test_min_ads": 5, "trait_test_min_spend": 25000, "format_model_min_spend": 5000}}, sort_keys=False),
        encoding="utf-8")
    ag = root.parent.parent / "agency" / "brands.yaml"
    if ag.exists():
        a = yaml.safe_load(ag.read_text(encoding="utf-8")) or {}
        if not any(x.get("id") == b["id"] for x in a.get("brands") or []):
            a.setdefault("brands", []).append({"id": b["id"], "label": f"{b['name']} (demo)", "agent": "d2c-meta-media-buyer",
                                               "currency": cur, "store_platform": "shopify", "added": str(today), "demo": True})
            txt = ag.read_text(encoding="utf-8")
            head = "".join(l + "\n" for l in txt.splitlines() if l.startswith("#"))
            ag.write_text(head + yaml.safe_dump(a, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return {"brand_files": 8 + len(docs)}


# ------------------------------------------------------------------ the made-up example brand

EXAMPLE_GAMES = ["Midnight Heist", "Pocket Dragons", "Taco Tumble", "Word Volcano", "Space Llamas", "Cheese Thieves",
                 "Haunted Hotel", "Robot Picnic", "Laser Ducks", "Pirate Pancakes", "Ninja Sloths", "Dino Disco",
                 "Wizard Wars", "Penguin Panic", "Moon Mice", "Banana Bandits", "Cactus Crew", "Yeti Yoga"]
EXAMPLE_HOOKS = ["Game night, sorted.", "Learn it in 2 minutes. Argue about it for 2 hours.", "The gift they will actually play.",
                 "Screens off. Cards out.", "Your new family tradition.", "Loud, fast and a little silly."]


def write_example(root: Path) -> dict:
    """A made-up brand anyone can build with no accounts: core/demo/example_spec.yaml, a product list and ads, all
    invented (no real brand, product or person). Files already there are kept."""
    root = Path(root)
    src = root / "inputs" / "source"
    (src / "ad_library").mkdir(parents=True, exist_ok=True)
    spec = root / "demo_spec.yaml"
    if not spec.exists():
        shutil.copy(Path(__file__).with_name("example_spec.yaml"), spec)
    feed = src / "products.json"
    if not feed.exists():
        prods = [{"title": t, "handle": t.lower().replace(" ", "-"), "product_type": "Games", "tags": ["bestseller"] if i < 4 else [],
                  "published_at": f"2025-{1 + i % 12:02d}-01T00:00:00-05:00",
                  "variants": [{"sku": f"SC-{i + 1:03d}", "price": f"{15 + (i * 7) % 20}.99"}]}
                 for i, t in enumerate(EXAMPLE_GAMES)]
        feed.write_text(json.dumps({"products": prods}, indent=1), encoding="utf-8")
    ads = src / "ad_library" / "ads.json"
    if not ads.exists():
        rows = []
        for i in range(24):
            g, h = EXAMPLE_GAMES[i % len(EXAMPLE_GAMES)], EXAMPLE_HOOKS[i % len(EXAMPLE_HOOKS)]
            rows.append({"id": str(900000 + i), "status": "Active" if i % 3 else "Inactive",
                         "started": (date(2026, 1, 5) + timedelta(days=13 * i)).strftime("%d %b %Y"),
                         "kind": "video" if i % 2 else "image",
                         "copy": f"{h} {g} is here.\nSAMPLE-CARD-CO.EXAMPLE\n{g}\nFree shipping over $35\nShop now"})
        ads.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return {"spec": str(spec), "products": str(feed), "ads": str(ads)}


# ------------------------------------------------------------------ build and check

def build(root: Path, today: date | None = None, sync: bool = True) -> dict:
    import time
    root = Path(root).resolve()
    spec = _spec(root)
    today = today or date.today()
    rng = np.random.default_rng(int(spec["seed"]))
    start = str(spec["history"]["start"])
    end = pd.Timestamp(spec["history"].get("end") or (today - timedelta(days=1)))
    days = pd.date_range(start, end, freq="D")
    t0, log = time.time(), {}

    def step(name, v):
        log[name] = {"took_s": round(time.time() - t0, 1), **(v if isinstance(v, dict) else {"n": v})}
        print(f"[demo] {name} {log[name]}", flush=True)

    curve = revenue_curve(spec, days, rng)
    prods = products(spec, root, rng)
    lib = library_ads(root, rng)
    step("curve", {"days": len(days), "target_revenue": round(float(curve.target_revenue.sum()))})
    camps, adsets, ads = plan_meta(spec, days, lib, prods, rng)
    md = meta_days(spec, curve, camps, ads, lib, rng)
    step("meta_days", {"rows": len(md), "spend": round(float(md.spend.sum()))})
    mres = write_meta(root, spec, camps, adsets, ads, md, lib, prods, rng, today)
    step("meta_files", {"files": len(mres["files"])})
    gd = google_days(spec, curve, rng)
    step("google", write_google(root, spec, gd, prods, rng))
    ln, od = orders(spec, curve, prods, md, gd, camps, today, rng)
    step("orders", {"orders": len(od), "lines": len(ln), "sales": round(float(ln.price.sum()))})
    sres = write_store(root, spec, ln, od, prods, today, rng)
    od = sres["orders"]
    step("store", sres["files"])
    step("costs", write_costs(root, spec, prods, start))
    step("ops", write_ops(root, spec, ln, prods, today, rng))
    step("ga4", write_ga4(root, spec, od, ln, today, rng))
    step("tracker", write_tracker(root, spec, od, ln, md, gd, today))
    step("retention", write_retention(root, spec, od, ln, today, rng))
    step("signal", write_signal(root, spec, md, today))
    step("founder", write_founder(root, spec, od, ln, today, start))
    step("brand", write_brand(root, spec, prods, lib, today))
    step("media", copy_media(root, lib, prods))
    out = {"steps": log, "economics": economics(root)}
    if sync:
        import subprocess
        import sys
        r = subprocess.run([sys.executable, "-m", "core.pack", "sync", root.name, "--no-fetch"], cwd=root.parent.parent,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        out["sync"] = {"code": r.returncode, "tail": (r.stdout or "")[-3000:] + (r.stderr or "")[-2000:]}
    (root / "outputs").mkdir(exist_ok=True)
    (root / "outputs" / "demo_build.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    return out


def economics(root: Path) -> dict:
    """The demo brand's year in money, from the files it wrote: revenue, product cost, ads, gross and net margin."""
    root = Path(root)
    spec = _spec(root)
    inp = root / "inputs"
    ln = pd.read_csv(inp / "order_lines.csv", usecols=["order_id", "order_ts", "sku", "quantity", "price", "refund"])
    cost = dict(zip(*_sku_cost(root)))
    ln["y"] = ln.order_ts.str[:4]
    ln["cogs"] = ln.sku.map(cost).fillna(0) * ln.quantity
    meta = pd.read_csv(root / "meta" / "insights_account_daily.csv", usecols=["date_start", "spend"]).rename(columns={"date_start": "date"})
    g = pd.read_csv(inp / "channel_spend_google_ads.csv", usecols=["date", "spend"])
    sh = pd.read_csv(inp / "shipments.csv", usecols=["order_id", "ship_date", "shipping_cost", "status"])
    gw = pd.read_csv(inp / "gateway_ledger.csv", usecols=["created_at", "fee"])
    oc = pd.read_csv(inp / "orders.csv", usecols=["created_at", "shipping_collected"])
    c = spec["costs"]
    out = {}
    for y in sorted(ln.y.unique()):
        x = ln[ln.y == y]
        rev = float(x.price.sum())
        ref = float(x.refund.sum())
        net = rev - ref
        cogs = float(x.cogs.sum())
        n_o = x.order_id.nunique()
        ship = float(sh[sh.ship_date.str[:4] == y].shipping_cost.sum()) + n_o * c["packaging_per_order"]             - float(oc[oc.created_at.str[:4] == y].shipping_collected.sum())
        fees = float(gw[gw.created_at.str[:4] == y].fee.sum())
        ms = float(meta[meta.date.astype(str).str[:4] == y].spend.sum())
        gs = float(g[g.date.astype(str).str[:4] == y].spend.sum())
        months = x.order_ts.str[:7].nunique()
        fixed = months * (c["platform"]["monthly"] + sum(a["amount"] for a in c["apps_monthly"]) + sum(o["amount"] for o in c["opex_items"]))
        gross = net - cogs
        contrib = gross - ship - fees - ms - gs
        out[y] = {"orders": n_o, "revenue": round(rev), "refunds": round(ref), "net_revenue": round(net), "aov": round(rev / n_o, 2),
                  "cogs": round(cogs), "gross_margin_pct": round(100 * gross / net, 1), "net_shipping_and_packing": round(ship),
                  "card_fees": round(fees), "meta_spend": round(ms), "google_spend": round(gs),
                  "meta_share_pct": round(100 * ms / net, 1), "google_share_pct": round(100 * gs / net, 1),
                  "contribution_after_ads_pct": round(100 * contrib / net, 1), "fixed_costs": round(fixed),
                  "net_before_tax_pct": round(100 * (contrib - fixed) / net, 1), "months": months}
    return out
