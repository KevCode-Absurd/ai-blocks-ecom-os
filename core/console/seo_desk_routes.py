"""Console desk routes for SEO / AEO / GEO & Content Desk (PRD-03, Frontshelf-aligned).

Routes:
  AEO / GEO Visibility & Outreach:
    GET  /api/desk/seo/geo/state
    POST /api/desk/seo/geo/plan_queries
    POST /api/desk/seo/geo/run
    POST /api/desk/seo/geo/inspect
    POST /api/desk/seo/geo/outreach
    POST /api/desk/seo/geo/wrong_fact
    POST /api/desk/seo/geo/referrals
    GET  /api/desk/seo/geo/export?format=json|csv|md
    GET  /api/desk/seo/geo/paste_pack[?download=1]
    POST /api/desk/seo/geo/answers      (an answer pasted from ChatGPT, Gemini, Perplexity, Google AI Mode or Copilot)
    POST /api/desk/seo/geo/score        (the owner confirms which brands an answer recommends)
    POST /api/desk/seo/geo/settings     (other companies with the same name)
    POST /api/desk/seo/geo/actions      (rebuild the fix list, or mark a card shipped / dismissed)

  Technical SEO, AI-Crawler & llms.txt Audit:
    GET  /api/desk/seo/audit/state
    POST /api/desk/seo/audit/run
    GET  /api/desk/seo/audit/llms_txt[?download=1]

  AEO query board (PRD 23): value questions by stage, background run, side by side, sources to reach:
    GET  /api/desk/seo/aeo/board
    GET  /api/desk/seo/aeo/job
    POST /api/desk/seo/aeo/plan        {count: 10|30|50}
    POST /api/desk/seo/aeo/query       {action: add|edit|delete|toggle|stage, id, query, stage}
    POST /api/desk/seo/aeo/presence    {mode: online|omnichannel, cities, areas, country} or {reset: true}
    POST /api/desk/seo/aeo/run         {engines: [...], query_ids: [...]}

  SEO launch and watch (PRD 23):
    GET  /api/desk/seo/launch/state
    POST /api/desk/seo/launch/run
    POST /api/desk/seo/launch/manual   {id, done}
    POST /api/desk/seo/launch/gsc      {csv}
    GET  /api/desk/seo/launch/google   (what is set up for Search Console and GA4; never a key)
    POST /api/desk/seo/launch/google_settings {gsc_property, ga4_property}
    POST /api/desk/seo/launch/google_pull     (read Search Console and GA4 now, read only)

  Content, Comparison & Interactive Free-Tool Studio:
    GET  /api/desk/seo/content/state
    POST /api/desk/seo/content/generate
    POST /api/desk/seo/content/save
    GET  /api/desk/seo/content/export?asset_id=...&format=html|md|shopify_json
    POST /api/desk/seo/content/publish {asset_id, kind: page|article, confirm: true}  (an unpublished Shopify draft)
"""

from __future__ import annotations

from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import aeo_queries, seo_desk, seo_launch, seo_research


def _opt_int(val, default: int | None = None) -> int | None:
    if val is None or val == "":
        return default
    return int(val)


def _opt_float(val, default: float | None = None) -> float | None:
    if val is None or val == "":
        return default
    return float(val)


# ------------------------------------------------------------------ AEO query board (PRD 23)

@route_get("desk/seo/aeo/board")
def get_aeo_board(root: Path, q: dict, ctx: dict) -> dict:
    return aeo_queries.board_state(root)


get_aeo_board.nocache = True


@route_get("desk/seo/aeo/job")
def get_aeo_job(root: Path, q: dict, ctx: dict) -> dict:
    return {"ok": True, "job": aeo_queries.job_status(root)}


get_aeo_job.nocache = True


@route_post("desk/seo/aeo/plan", role="editor", write=True)
def post_aeo_plan(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return aeo_queries.plan_value_queries(root, count=_opt_int(body.get("count"), aeo_queries.DEFAULT_COUNT) or aeo_queries.DEFAULT_COUNT,
                                          keep_custom=bool(body.get("keep_custom", True)))


@route_post("desk/seo/aeo/query", role="editor", write=True)
def post_aeo_query(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return aeo_queries.edit_query(root, action=str(body.get("action") or ""), query_id=str(body.get("id") or ""),
                                  query=str(body.get("query") or ""), stage=str(body.get("stage") or ""),
                                  enabled=body.get("enabled"))


@route_post("desk/seo/aeo/presence", role="editor", write=True)
def post_aeo_presence(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    if body.get("reset"):
        return aeo_queries.reset_presence(root)
    return aeo_queries.save_presence(root, mode=str(body.get("mode") or ""), cities=body.get("cities"),
                                     areas=body.get("areas"), country=str(body.get("country") or ""))


@route_post("desk/seo/aeo/run", role="editor", write=True)
def post_aeo_run(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    engines = body.get("engines")
    if isinstance(engines, str):
        engines = [x.strip() for x in engines.split(",") if x.strip()]
    ids = body.get("query_ids") if isinstance(body.get("query_ids"), list) else None
    return {"ok": True, "job": aeo_queries.start_run(root, engines=engines or None, query_ids=ids)}


# ------------------------------------------------------------------ SEO launch and watch (PRD 23)

@route_get("desk/seo/launch/state")
def get_launch_state(root: Path, q: dict, ctx: dict) -> dict:
    return seo_launch.get_state(root)


get_launch_state.nocache = True


@route_post("desk/seo/launch/run", role="editor", write=True)
def post_launch_run(root: Path, body: dict, ctx: dict) -> dict:
    return seo_launch.run_checks(root)


@route_post("desk/seo/launch/manual", role="editor", write=True)
def post_launch_manual(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return seo_launch.set_manual(root, str(body.get("id") or ""), bool(body.get("done")))


@route_post("desk/seo/launch/gsc", role="editor", write=True)
def post_launch_gsc(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return seo_launch.import_gsc(root, str(body.get("csv") or ""), period=str(body.get("period") or ""))


@route_get("desk/seo/launch/google")
def get_launch_google(root: Path, q: dict, ctx: dict) -> dict:
    from core.connect import google_search
    return {"ok": True, **google_search.status(root)}


get_launch_google.nocache = True


@route_post("desk/seo/launch/google_settings", role="editor", write=True)
def post_launch_google_settings(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return seo_launch.set_google_settings(
        root,
        gsc_property=str(body["gsc_property"]) if "gsc_property" in body and body["gsc_property"] is not None else None,
        ga4_property=str(body["ga4_property"]) if "ga4_property" in body and body["ga4_property"] is not None else None,
    )


@route_post("desk/seo/launch/google_pull", role="editor", write=True)
def post_launch_google_pull(root: Path, body: dict, ctx: dict) -> dict:
    return seo_launch.pull_google(root)


# ------------------------------------------------------------------ Module 1: AEO / GEO

@route_get("desk/seo/geo/state")
def get_geo_state(root: Path, q: dict, ctx: dict) -> dict:
    return seo_desk.get_geo_state(root)


get_geo_state.nocache = True


@route_post("desk/seo/geo/plan_queries", role="editor", write=True)
def post_geo_plan_queries(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    action = str(body.get("action") or "").strip().lower()
    if action in ("add", "edit", "toggle", "delete"):
        return seo_desk.upsert_geo_prompts(
            root,
            action=action,
            prompt_id=str(body.get("prompt_id") or body.get("id") or "").strip() or None,
            qtype=str(body.get("type") or "").strip(),
            words=str(body.get("words") or "").strip(),
            stage=str(body.get("stage") or "").strip(),
            query=str(body.get("query") or ""),
            enabled=body.get("enabled") if "enabled" in body else (None if action in ("toggle", "edit") else True),
        )
    preserve_custom = bool(body.get("preserve_custom", True))
    if body.get("count_per_stage") not in (None, "") and body.get("count") in (None, ""):
        return seo_desk.plan_buyer_queries(root, count_per_stage=_opt_int(body.get("count_per_stage"), 4) or 4,
                                           preserve_custom=preserve_custom)
    count = _opt_int(body.get("count"), 24) or 24
    return seo_desk.plan_buyer_queries(root, count=count, preserve_custom=preserve_custom,
                                       include_branded=bool(body.get("include_branded", True)))


@route_post("desk/seo/geo/run", role="editor", write=True)
def post_geo_run(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    engines = body.get("engines")
    if isinstance(engines, str):
        engines = [x.strip() for x in engines.split(",") if x.strip()]
    query_ids = body.get("query_ids") if isinstance(body.get("query_ids"), list) else None
    max_calls = _opt_int(body.get("max_calls"), 30) or 30
    budget_usd = _opt_float(body.get("budget_usd"), 2.0)
    if budget_usd is None:
        budget_usd = 2.0
    return seo_desk.run_geo_visibility(
        root,
        engines=tuple(engines) if engines else ("openai", "gemini", "claude"),
        query_ids=query_ids,
        max_calls=max_calls,
        budget_usd=budget_usd,
    )


@route_post("desk/seo/geo/inspect", role="editor", write=True)
def post_geo_inspect(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    url = str(body.get("url") or "").strip()
    if not url:
        raise ValueError("Missing field: url")
    return seo_desk.inspect_citation_url(root, url)


@route_post("desk/seo/geo/outreach", role="editor", write=True)
def post_geo_outreach(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    if body.get("wrong_fact_id"):
        return seo_desk.resolve_wrong_fact(
            root,
            str(body["wrong_fact_id"]).strip(),
            status=str(body.get("status") or "resolved").strip(),
        )
    url = str(body.get("url") or body.get("canonical_url") or "").strip()
    if not url:
        raise ValueError("Missing field: url")
    prepare_pitch = bool(body.get("prepare_pitch", True))
    patch = body.get("patch") if isinstance(body.get("patch"), dict) else {}
    # Also accept flat fields for convenience
    for k in ("status", "kind", "contact_name", "contact_email", "subject", "body", "notes", "title", "force_regenerate"):
        if k in body and k not in patch:
            patch[k] = body[k]
    return seo_desk.upsert_outreach_draft(root, url, prepare_pitch=prepare_pitch, patch=patch)


@route_post("desk/seo/geo/wrong_fact", role="editor", write=True)
def post_geo_wrong_fact(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    wf_id = str(body.get("id") or body.get("wrong_fact_id") or "").strip()
    if not wf_id:
        raise ValueError("Missing field: id")
    status = str(body.get("status") or "resolved").strip()
    return seo_desk.resolve_wrong_fact(root, wf_id, status=status)


@route_post("desk/seo/geo/referrals", role="editor", write=True)
def post_geo_referrals(root: Path, body: dict, ctx: dict) -> dict:
    return seo_desk.record_telemetry_snapshot(root, body or {})


@route_get("desk/seo/geo/export")
def get_geo_export(root: Path, q: dict, ctx: dict) -> tuple[bytes, str, str]:
    q = q or {}
    fmt = str(q.get("format") or q.get("fmt") or "json").strip().lower()
    return seo_desk.export_geo_pack(root, fmt=fmt)


get_geo_export.nocache = True


@route_get("desk/seo/geo/paste_pack")
def get_geo_paste_pack(root: Path, q: dict, ctx: dict):
    q = q or {}
    pack = seo_desk.build_paste_pack(root)
    if str(q.get("download") or "").strip().lower() in ("1", "true", "yes"):
        return pack["markdown"].encode("utf-8"), "text/markdown", "aeo-paste-pack.md"
    return pack


get_geo_paste_pack.nocache = True


@route_post("desk/seo/geo/answers", role="editor", write=True)
def post_geo_answers(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    prompt_id = str(body.get("prompt_id") or body.get("query_id") or "").strip()
    if not prompt_id:
        raise ValueError("Missing field: prompt_id")
    return seo_desk.record_pasted_answer(
        root,
        prompt_id,
        str(body.get("engine") or "").strip(),
        str(body.get("text") or body.get("answer") or ""),
        sample=_opt_int(body.get("sample"), 1) or 1,
        links=str(body.get("links") or ""),
        delete=bool(body.get("delete", False)),
    )


@route_post("desk/seo/geo/score", role="editor", write=True)
def post_geo_score(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    for k in ("run_id", "query_id", "engine"):
        if not str(body.get(k) or "").strip():
            raise ValueError(f"Missing field: {k}")
    rec = body.get("recommended")
    if isinstance(rec, str):
        rec = [x.strip() for x in rec.split(",") if x.strip()]
    if body.get("reset"):
        rec = None
    elif not isinstance(rec, list):
        raise ValueError("Missing field: recommended (a list of brand names, in order; empty if none)")
    return seo_desk.confirm_recommended(
        root, str(body["run_id"]).strip(), str(body["query_id"]).strip(), str(body["engine"]).strip(), rec,
        sample=_opt_int(body.get("sample"), 1) or 1,
    )


@route_post("desk/seo/geo/settings", role="editor", write=True)
def post_geo_settings(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    entries = body.get("not_confused_with")
    if not isinstance(entries, list):
        raise ValueError("Missing field: not_confused_with (a list)")
    return seo_desk.update_geo_settings(root, not_confused_with=entries)


@route_post("desk/seo/geo/actions", role="editor", write=True)
def post_geo_actions(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return seo_desk.update_action_card(
        root,
        str(body.get("card_id") or body.get("id") or "").strip(),
        status=str(body.get("status") or "").strip(),
        shipped_url=str(body.get("shipped_url") or body.get("url") or "").strip(),
        notes=str(body.get("notes") or ""),
        rebuild=bool(body.get("rebuild", False)),
    )


# ------------------------------------------------------------------ Module 2: Technical SEO & llms.txt Audit

@route_get("desk/seo/audit/state")
def get_audit_state(root: Path, q: dict, ctx: dict) -> dict:
    return seo_desk.get_audit_state(root)


get_audit_state.nocache = True


@route_post("desk/seo/audit/run", role="editor", write=True)
def post_audit_run(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    base_url = str(body.get("base_url") or body.get("url") or "").strip()
    max_pages = _opt_int(body.get("max_pages"), 15) or 15
    extra_urls = body.get("extra_urls") if isinstance(body.get("extra_urls"), list) else None
    return seo_desk.run_seo_audit(root, base_url=base_url, max_pages=max_pages, extra_urls=extra_urls)


@route_get("desk/seo/audit/llms_txt")
def get_audit_llms_txt(root: Path, q: dict, ctx: dict):
    q = q or {}
    txt = seo_desk.generate_llms_txt(root)
    raw = txt.encode("utf-8")
    dl = str(q.get("download") or "").strip().lower()
    if dl in ("1", "true", "yes"):
        return raw, "text/plain", "llms.txt"
    return raw, "text/plain"


get_audit_llms_txt.nocache = True


# ------------------------------------------------------------------ Module 3: Content Studio

@route_get("desk/seo/content/state")
def get_content_state(root: Path, q: dict, ctx: dict) -> dict:
    return seo_desk.get_content_state(root)


get_content_state.nocache = True


@route_post("desk/seo/content/generate", role="editor", write=True)
def post_content_generate(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    ctype = str(body.get("content_type") or body.get("type") or "blog_post").strip()
    return seo_desk.generate_content_asset(
        root,
        content_type=ctype,
        topic=str(body.get("topic") or ""),
        target_keyword=str(body.get("target_keyword") or body.get("keyword") or ""),
        competitor=str(body.get("competitor") or ""),
        product=str(body.get("product") or ""),
        target_url=str(body.get("target_url") or ""),
        use_ai=bool(body.get("use_ai", True)),
    )


@route_post("desk/seo/content/save", role="editor", write=True)
def post_content_save(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    asset_id = str(body.get("asset_id") or body.get("id") or "").strip()
    if not asset_id:
        raise ValueError("Missing field: asset_id")
    patch = body.get("patch") if isinstance(body.get("patch"), dict) else {}
    for k in ("title", "meta_title", "meta_description", "target_keyword", "answer_first_summary", "markdown", "html", "status", "slug"):
        if k in body and k not in patch:
            patch[k] = body[k]
    return seo_desk.save_content_asset(root, asset_id, patch)


@route_get("desk/seo/content/export")
def get_content_export(root: Path, q: dict, ctx: dict) -> tuple[bytes, str, str]:
    q = q or {}
    asset_id = str(q.get("asset_id") or q.get("id") or "").strip()
    if not asset_id:
        raise ValueError("Missing query parameter: asset_id")
    fmt = str(q.get("format") or q.get("fmt") or "html").strip().lower()
    return seo_desk.export_content_asset(root, asset_id, fmt=fmt)


get_content_export.nocache = True


@route_post("desk/seo/content/publish", role="editor", write=True)
def post_content_publish(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    asset_id = str(body.get("asset_id") or body.get("id") or "").strip()
    if not asset_id:
        raise ValueError("Missing field: asset_id")
    # Only a real true counts: the owner's click on "Send to store as a draft" is the approval.
    return seo_desk.publish_content_draft(root, asset_id, confirm=body.get("confirm") is True,
                                          kind=str(body.get("kind") or "article"))


# ------------------------------------------------------------------ D2C Open-SEO Research & Competitor Spy

@route_get("desk/seo/research/state")
def get_seo_research_state(root: Path, q: dict, ctx: dict) -> dict:
    return seo_research.get_state(root)


get_seo_research_state.nocache = True


@route_post("desk/seo/research/settings", role="editor", write=True)
def post_seo_research_settings(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    comps = body.get("competitors")
    if isinstance(comps, str):
        comps = [x.strip() for x in comps.replace("\n", ",").split(",") if x.strip()]
    return seo_research.save_settings(
        root,
        monthly_cap_usd=_opt_float(body.get("monthly_cap_usd")),
        location_code=_opt_int(body.get("location_code")),
        language_code=str(body.get("language_code")) if body.get("language_code") is not None else None,
        domain=str(body.get("domain")) if body.get("domain") is not None else None,
        competitors=comps if isinstance(comps, list) else None,
    )


@route_post("desk/seo/research/keywords", role="editor", write=True)
def post_seo_research_keywords(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    raw_seeds = body.get("seeds")
    if isinstance(raw_seeds, str):
        seeds = [x.strip() for x in raw_seeds.replace("\n", ",").split(",") if x.strip()]
    elif isinstance(raw_seeds, list):
        seeds = [str(x).strip() for x in raw_seeds if str(x).strip()]
    else:
        seeds = []
    return seo_research.research_keywords(
        root,
        seeds,
        limit=_opt_int(body.get("limit"), 40) or 40,
        mode=str(body.get("mode") or "auto"),
    )


@route_post("desk/seo/research/competitor", role="editor", write=True)
def post_seo_research_competitor(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return seo_research.spy_competitor(
        root,
        str(body.get("domain") or body.get("competitor") or ""),
        limit=_opt_int(body.get("limit"), 50) or 50,
    )


@route_post("desk/seo/research/track", role="editor", write=True)
def post_seo_research_track(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    raw_kws = body.get("keywords")
    if isinstance(raw_kws, str):
        kws = [x.strip() for x in raw_kws.replace("\n", ",").split(",") if x.strip()]
    elif isinstance(raw_kws, list):
        kws = [str(x).strip() for x in raw_kws if str(x).strip()]
    elif body.get("keyword"):
        kws = [str(body.get("keyword")).strip()]
    else:
        kws = []
    return seo_research.manage_tracked(
        root,
        action=str(body.get("action") or "add"),
        keywords=kws,
        target_url=str(body.get("target_url") or ""),
    )


@route_post("desk/seo/research/overlap", role="editor", write=True)
def post_seo_research_overlap(root: Path, body: dict, ctx: dict) -> dict:
    return seo_research.analyze_paid_organic_overlap(root)
