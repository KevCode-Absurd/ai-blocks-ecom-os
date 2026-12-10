"""AEO insights routes (PRD 24): rivals, what the AIs say, changes, outreach, campaigns, shopping agents, weekly rerun.

    GET  /api/desk/seo/aeo/insights
    POST /api/desk/seo/aeo/rival       {name, remove}
    POST /api/desk/seo/aeo/pitch       {site, url}                     draft a pitch for a site to reach
    POST /api/desk/seo/aeo/pitch/update {site, status, contact, email, subject, body, note}
    POST /api/desk/seo/aeo/campaign    {name, query_ids, note, id, delete, start}
    POST /api/desk/seo/aeo/agents      {}                              check product pages for shopping agents (read only)
    POST /api/desk/seo/aeo/weekly      {on, weekday, engines}

Nothing here sends a pitch or changes the store: pitches are drafts the owner sends, fixes are snippets to paste.
"""

from __future__ import annotations

from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import aeo_insights


@route_get("desk/seo/aeo/insights")
def get_insights(root: Path, q: dict, ctx: dict) -> dict:
    return aeo_insights.insights_state(root)


get_insights.nocache = True


@route_post("desk/seo/aeo/rival", role="editor", write=True)
def post_rival(root: Path, body: dict, ctx: dict) -> dict:
    return aeo_insights.track_rival(root, str(body.get("name") or ""), remove=bool(body.get("remove")))


@route_post("desk/seo/aeo/pitch", role="editor", write=True)
def post_pitch(root: Path, body: dict, ctx: dict) -> dict:
    return aeo_insights.pitch_site(root, str(body.get("site") or ""), url=str(body.get("url") or ""))


@route_post("desk/seo/aeo/pitch/update", role="editor", write=True)
def post_pitch_update(root: Path, body: dict, ctx: dict) -> dict:
    return aeo_insights.update_pitch(root, str(body.get("site") or ""), status=str(body.get("status") or ""),
                                     contact=str(body.get("contact") or ""), email=str(body.get("email") or ""),
                                     subject=body.get("subject"), body=body.get("body"), note=str(body.get("note") or ""))


@route_post("desk/seo/aeo/campaign", role="editor", write=True)
def post_campaign(root: Path, body: dict, ctx: dict) -> dict:
    ids = body.get("query_ids")
    if ids is not None and not isinstance(ids, list):
        raise ValueError("query_ids must be a list")
    return aeo_insights.save_campaign(root, name=str(body.get("name") or ""), query_ids=ids, note=str(body.get("note") or ""),
                                      campaign_id=str(body.get("id") or ""), delete=bool(body.get("delete")),
                                      start=str(body.get("start") or ""))


@route_post("desk/seo/aeo/agents", role="editor", write=True)
def post_agents(root: Path, body: dict, ctx: dict) -> dict:
    return aeo_insights.agent_ready_check(root)


@route_post("desk/seo/aeo/weekly", role="editor", write=True)
def post_weekly(root: Path, body: dict, ctx: dict) -> dict:
    eng = body.get("engines")
    return aeo_insights.set_weekly(root, on=bool(body.get("on")), weekday=str(body.get("weekday") or "mon"),
                                   engines=eng if isinstance(eng, list) else None)


@route_post("desk/seo/aeo/geo/check", role="editor", write=True)
def post_geo_check(root: Path, body: dict, ctx: dict) -> dict:
    from core.engine import aeo_geo
    return aeo_geo.page_check(root, str(body.get("url") or ""), str(body.get("query_id") or ""))


@route_post("desk/seo/aeo/geo/rewrite", role="editor", write=True)
def post_geo_rewrite(root: Path, body: dict, ctx: dict) -> dict:
    from core.engine import aeo_geo
    return aeo_geo.rewrite(root, str(body.get("url") or ""), str(body.get("query_id") or ""),
                           owner_quotes=str(body.get("quotes") or "")[:4000])
