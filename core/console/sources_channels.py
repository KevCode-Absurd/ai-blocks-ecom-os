"""Sources screen nodes for the ad channels outside Meta: Google Ads (API or CSV) and the channel CSV (TikTok,
Snapchat, affiliates, influencers, any other). Both optional: grey ("Not used") until the brand sets them up.
Called from core/console/sources.sources(); built on its _entry so the flow map draws them like every other lane."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from core.connect import ad_channels


def _fresh(newest: str | None, stale_days: int = 3) -> dict:
    if not newest:
        return {"newest": None, "label": "nothing yet", "stale": False, "days_old": None, "stale_after_days": stale_days}
    old = (date.today() - date.fromisoformat(str(newest)[:10])).days
    return {"newest": str(newest)[:10], "label": f"to {str(newest)[:10]}", "stale": old > stale_days, "days_old": old,
            "stale_after_days": stale_days}


def entries(root: Path, cn: dict, con) -> list[dict]:
    from core.console import sources as src  # noqa: PLC0415
    root = Path(root)
    blk = cn.get("ad_channels") if isinstance(cn.get("ad_channels"), dict) else {}
    st = {s["id"]: s for s in ad_channels.setup(root)}
    rows = src._count(con, "main.channel_spend") if con is not None else None  # noqa: SLF001
    out = []
    g = st["google_ads"]
    gcfg = blk.get("google_ads") if isinstance(blk.get("google_ads"), dict) else None
    used = gcfg is not None or g["connected"]
    api = (gcfg or {}).get("route", "api") == "api" and gcfg is not None
    if api:
        route, detail = "api_key", "Google Ads API, read only (GAQL), keys in .env"
        landing = [src._rel(root, *ad_channels.GOOGLE_FILE.split("/"))]  # noqa: SLF001
    elif used:
        route, detail = "file", "Rows with channel google_ads in inputs/channel_spend.csv"
        landing = [src._rel(root, *ad_channels.CSV_FILE.split("/"))]  # noqa: SLF001
    else:
        route, detail, landing = "none", "Not set: optional, for spend outside Meta", []
    signin = api and not all(k["set"] for k in g["env"] if k["name"] in ad_channels.GOOGLE_ENV)
    e = src._entry("google_ads", "ad_channel", "Google Ads", used, route, detail,  # noqa: SLF001
                   _fresh(g["newest"]) if used else _fresh(None), g["rows"] if used else None, landing,
                   ["main.channel_spend"] if used else [], signin,
                   link={"url": "https://ads.google.com/aw/overview", "label": "Google Ads"} if used else None,
                   env=[{"name": k["name"], "set": k["set"]} for k in g["env"]] if api else [], why_key="google_ads",
                   notes=[g.get("error"), "Spend, clicks and conversions per campaign and day. Nothing is ever changed in Google Ads."
                          if used else None])
    out.append(e)
    c = st["channel_csv"]
    used = c["configured"] or c["connected"]
    e = src._entry("channel_csv", "ad_channel", "Other ad channels", used, "file" if used else "none",  # noqa: SLF001
                   (f"A CSV you keep in {c['file']}" + (f": {', '.join(ad_channels.label(x) for x in c['channels'])}" if c["channels"] else ""))
                   if used else "Not set: optional, TikTok, Snapchat, affiliates, influencers",
                   _fresh(c["newest"], 8) if used else _fresh(None), c["rows"] if used else None,
                   [src._rel(root, *c["file"].split("/"))] if used else [],  # noqa: SLF001
                   ["main.channel_spend"] if used else [], False, why_key="channel_csv",
                   notes=list(c.get("problems") or []) + (["Columns: date, channel, spend, clicks, conversions, conversion_value."] if used else []))
    out.append(e)
    if rows is not None:
        for e in out:
            e["warehouse_rows"] = rows
    return out
