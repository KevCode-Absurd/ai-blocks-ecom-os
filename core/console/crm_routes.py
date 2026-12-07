"""Console routes for the agency CRM (core/crm, PRD-11), under /api/desk/crm/*. Agency installs only, except the access
checklist, which every install has.

GET   desk/crm/meta | today | leads?q&stage&quick&owner | lead?id | calls | transcript?id | docs | doc?id
      | doc/record?id (download) | onboarding | onboarding/one?id | checklist?brand | log?id
POST  lead/add | lead/update {id, patch} | lead/delete {id} | lead/note {id, kind, text, due?} | activity/done {id, done}
      | lead/tags {id, tags} | lead/untag {id, tag}
      | import {kind: csv|calendly_csv|calendly_json|ics|ics_url|meta_csv|meta_json, text?, url?}
      | call/add {lead_id, starts_at, ends_at?, title?, status?} | call/update {id, status?, notes?}
      | transcript/add {lead_id, content, kind?, title?, call_id?} | transcript/analyse {id} | fireflies/pull {limit?}
      | doc/create {lead_id, kind, template?, fields?} | doc/update {id, fields} | doc/link {id, base} | doc/void {id}
      | template/save {name, kind, body}
      | onboarding/start {lead_id} | onboarding/link {id, base, new?} | onboarding/status {id, item, status}
      | onboarding/create_client {id} | onboarding/cancel {id} | settings {patch}

Sales calls and coaching (core/crm/sources.py, core/crm/coach.py):
GET   desk/crm/call?id | clip?id&i | rubrics | reps | learning | digest
POST  transcript/upload {filename, content | data_b64, kind?, title?, lead_id?, rep?} | transcript/score {id, ai?, rubric?}
      | transcript/rep {id, rep} | calls/pull {source: zoom|google_meet|fireflies, days?} | calls/consent {on}
      | rubric/save {text} | playbook/suggest | playbook/decide {id, status, body?} | demo {action: seed|clear}

Who sees which call: the owner, an agent guide and any rep marked manager see every call. A person whose email is a
rep's email sees only that rep's calls (and short, redacted clips of other reps' best moments). Anyone else sees no
transcripts. Pulls and the calls webhook are refused until the owner confirms recording consent.

Every POST goes through the console's role check (editor for day-to-day work, owner for settings, deletes and creating a
client) and the CRM's own change log. No route sends an email or a message: links come back with a draft to copy.
"""

from __future__ import annotations

import base64
from pathlib import Path

from core.console.desk_routes import get, post
from core.crm import calls, coach, docs, envfile, install_mode, intake, onboard, sources
from core.crm.checklist import access_checklist
from core.crm.store import CRM, QUICK, SERVICES, SOURCES, STAGES

AGENCY_KEYS = ("FIREFLIES_API_KEY", "GCAL_ICS_URL", "CALENDLY_WEBHOOK_SIGNING_KEY", "META_WEBHOOK_VERIFY_TOKEN", "META_APP_SECRET",
               "META_LEADS_ACCESS_TOKEN", "ZOOM_ACCOUNT_ID", "ZOOM_CLIENT_ID", "ZOOM_CLIENT_SECRET", "GOOGLE_CLIENT_ID",
               "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN", "CALLS_WEBHOOK_SECRET")


def _repo(root: Path) -> Path:
    return Path(root).resolve().parents[1]


def _crm(root: Path) -> CRM:
    if install_mode(_repo(root)) != "agency":
        raise ValueError("The CRM is part of the agency setup. This install runs one brand, so it shows the access checklist only.")
    return CRM(_repo(root))


def _by(ctx: dict) -> str:
    return str((ctx or {}).get("by") or "owner")


def _scope(crm: CRM, ctx: dict) -> dict:
    """{all, rep, role}. A route called without a role (tests, the command line) is this computer: the owner."""
    ctx = ctx or {}
    role = ctx["role"] if "role" in ctx else "owner"
    by = str(ctx.get("by") or "").strip().lower()
    me = next((r for r in crm.reps() if r.get("email") and r["email"].lower() == by), None)
    if role in ("owner", "guide"):
        return {"all": True, "rep": me["name"] if me else None, "role": role}
    if me:
        return {"all": bool(me.get("manager")), "rep": me["name"], "role": role}
    return {"all": False, "rep": None, "role": role}


def _may_see(crm: CRM, ctx: dict, t: dict) -> bool:
    return bool(coach.visible([t], _scope(crm, ctx)))


def _base(crm: CRM, body: dict) -> str:
    pub = crm.settings().get("public_url") or ""
    if pub:
        return pub
    b = str(body.get("base") or "").rstrip("/")
    return b if b.startswith(("http://", "https://")) else "http://127.0.0.1:8767"


def nocache(fn):
    fn.nocache = True   # the CRM changes from public pages and webhooks too, so its reads are never cached
    return fn


# ------------------------------------------------------------------ reads
@get("desk/crm/meta")
@nocache
def meta(root, q, ctx):
    repo = _repo(root)
    mode = install_mode(repo)
    out = {"mode": mode, "enabled": mode == "agency", "stages": [{"id": s, "label": lbl} for s, lbl in STAGES],
           "sources": [{"id": s, "label": lbl} for s, lbl in SOURCES], "services": [{"id": s, "label": lbl} for s, lbl in SERVICES],
           "quick": [{"id": s, "label": lbl} for s, lbl in QUICK], "esign_note": docs.ESIGN_NOTE}
    if mode == "agency":
        crm = CRM(repo)
        out["settings"] = crm.settings()
        out["agency_keys"] = envfile.present(envfile.agency_env(repo), AGENCY_KEYS)   # set or not, never the value
        out["templates"] = [{k: v for k, v in t.items() if k != "body"} for t in docs.templates(crm)]
        out["items"] = onboard.spec(out["settings"])
        out["log"] = crm.verify_log()
        out["scope"] = _scope(crm, ctx)
        out["reps"] = crm.reps()
    return out


@get("desk/crm/today")
@nocache
def today(root, q, ctx):
    return _crm(root).today()


@get("desk/crm/leads")
@nocache
def leads(root, q, ctx):
    crm = _crm(root)
    rows = crm.leads(q=q.get("q") or "", stage=q.get("stage") or None, quick=q.get("quick") or None, owner=q.get("owner") or None)
    with crm.db() as con:
        calls_ = [dict(r) for r in con.execute("SELECT c.id, c.lead_id, c.title, c.starts_at, c.status, l.brand_name FROM calls c "
                                                "JOIN leads l ON l.id=c.lead_id WHERE c.starts_at IS NOT NULL ORDER BY c.starts_at")]
    return {"leads": rows, "calls": calls_, "total": len(rows)}


@get("desk/crm/lead")
@nocache
def lead(root, q, ctx):
    crm = _crm(root)
    d = crm.detail(str(q.get("id") or ""))
    d["documents"] = docs.documents(crm, d["lead"]["id"])
    d["onboarding"] = [onboard.summary({**o, "lead_id": d["lead"]["id"]}) for o in d["onboarding"]]
    d["events"] = crm.events(d["lead"]["id"], 50)
    sc = _scope(crm, ctx)
    d["transcripts"] = coach.visible(d["transcripts"], sc)
    d["hidden_calls"] = not sc["all"]
    return d


@get("desk/crm/calls")
@nocache
def calls_list(root, q, ctx):
    crm = _crm(root)
    sc = _scope(crm, ctx)
    env = envfile.agency_env(_repo(root))
    have = envfile.present(env, AGENCY_KEYS)
    st = crm.settings()
    return {"calls": crm.calls(), "transcripts": coach.visible(crm.transcripts(), sc), "scope": sc, "reps": crm.reps(),
            "rubrics": [{"id": r["id"], "title": r["title"]} for r in coach.rubrics(crm).values()],
            "consent": bool(st.get("recording_consent")), "demo": bool(st.get("demo")),
            "sources": {"zoom": all(have.get(k) for k in ("ZOOM_ACCOUNT_ID", "ZOOM_CLIENT_ID", "ZOOM_CLIENT_SECRET")),
                        "google_meet": all(have.get(k) for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN")),
                        "fireflies": bool(have.get("FIREFLIES_API_KEY")), "webhook": bool(have.get("CALLS_WEBHOOK_SECRET")),
                        "audio": _has_whisper()},
            "fireflies": bool(have.get("FIREFLIES_API_KEY"))}


def _has_whisper() -> bool:
    import importlib.util
    return importlib.util.find_spec("faster_whisper") is not None


@get("desk/crm/transcript")
@nocache
def transcript(root, q, ctx):
    crm = _crm(root)
    t = crm.transcript(str(q.get("id") or ""))
    if not _may_see(crm, ctx, t):
        raise ValueError("This call belongs to another rep. Ask a manager or the owner.")
    return t


@get("desk/crm/call")
@nocache
def call_detail(root, q, ctx):
    """One recorded call: its lines, the review and the lead, for the call page."""
    crm = _crm(root)
    t = crm.transcript(str(q.get("id") or ""))
    if not _may_see(crm, ctx, t):
        raise ValueError("This call belongs to another rep. Ask a manager or the owner.")
    lead_ = crm.get(t["lead_id"])
    segs = coach.segments_of(t)
    rv = coach.get_review(crm, t["id"])
    rep_spk = coach.rep_speaker(segs, t.get("rep"), lead_, crm.reps()) if segs else ""
    t.pop("text", None)
    t.pop("analysis", None)
    return {"call": {**t, "segments": segs}, "review": rv, "rep_speaker": rep_spk, "stages": [{"id": s, "label": lbl} for s, lbl in STAGES],
            "lead": {k: lead_.get(k) for k in ("id", "brand_name", "contact_name", "stage", "owner", "email", "website", "demo")},
            "rubrics": [{"id": r["id"], "title": r["title"]} for r in coach.rubrics(crm).values()], "scope": _scope(crm, ctx)}


@get("desk/crm/clip")
@nocache
def clip(root, q, ctx):
    """A few lines around one moment, with emails and phone numbers taken out, to share or learn from. Another rep's call
    only shows when the moment is one of its high-scoring quotes."""
    crm = _crm(root)
    t = crm.transcript(str(q.get("id") or ""))
    try:
        i = int(q.get("i"))
    except (TypeError, ValueError) as e:
        raise ValueError("which line? (i)") from e
    if not _may_see(crm, ctx, t):
        rv = coach.get_review(crm, t["id"]) or {}
        good = {c.get("i") for c in rv.get("criteria") or [] if (c.get("score") or 0) >= 4 and c.get("quote")}
        good |= {o.get("answer_i") for o in rv.get("objections") or [] if o.get("handled") == "good"}
        if i not in good:
            raise ValueError("This call belongs to another rep.")
    segs = coach.segments_of(t)
    lines = [{"i": j, "t": g.get("t"), "s": g.get("s"), "x": coach.redact(g.get("x"))} for j, g in enumerate(segs) if i - 2 <= j <= i + 2]
    text = "\n".join(f"[{sources.clock(g['t'])}] {g['s']}: {g['x']}" for g in lines)
    return {"lines": lines, "text": text, "brand": t["brand_name"], "rep": t.get("rep"), "title": t.get("title")}


@get("desk/crm/docs")
@nocache
def docs_list(root, q, ctx):
    crm = _crm(root)
    return {"documents": docs.documents(crm), "templates": docs.templates(crm), "esign_note": docs.ESIGN_NOTE}


@get("desk/crm/doc")
@nocache
def doc(root, q, ctx):
    return docs.get(_crm(root), str(q.get("id") or ""))


@get("desk/crm/doc/record")
@nocache
def doc_record(root, q, ctx):
    data, fname = docs.record(_crm(root), str(q.get("id") or ""))
    return data, "text/html", fname


@get("desk/crm/onboarding")
@nocache
def onboarding_list(root, q, ctx):
    crm = _crm(root)
    return {"onboarding": onboard.all_(crm), "items": onboard.spec(crm.settings()), "minimum": list(onboard.MINIMUM)}


@get("desk/crm/onboarding/one")
@nocache
def onboarding_one(root, q, ctx):
    crm = _crm(root)
    o = onboard.get(crm, str(q.get("id") or ""))
    if o["status"] == "created":
        ws = _repo(root) / "clients" / o["brand_id"]
        o["checklist"] = access_checklist(ws) if ws.is_dir() else None
    return o


@get("desk/crm/checklist")
@nocache
def checklist(root, q, ctx):
    """Any install: the access checklist for the brand on screen (an agency may name another of its brands)."""
    root = Path(root).resolve()
    b = str(q.get("brand") or "")
    if b and b != root.name:
        from core.pack.agency import Agency, check_brand_id
        check_brand_id(b)
        ag = Agency(_repo(root))
        if b not in ag.ids() or not (ag.clients / b).is_dir():
            raise ValueError(f"{b} is not one of this install's brands")
        root = ag.clients / b
    return {**access_checklist(root, install_mode(_repo(root))), "mode": install_mode(_repo(root))}


@get("desk/crm/log")
@nocache
def log(root, q, ctx):
    crm = _crm(root)
    return {"events": crm.events(q.get("id") or None, 200), "chain": crm.verify_log()}


# ------------------------------------------------------------------ leads
@post("desk/crm/lead/add", role="editor", write=True)
def lead_add(root, body, ctx):
    lead_, merged = _crm(root).add_lead(body.get("lead") or body, by=_by(ctx), source=None)
    return {"lead": lead_, "merged": merged}


@post("desk/crm/lead/update", role="editor", write=True)
def lead_update(root, body, ctx):
    return {"lead": _crm(root).update_lead(str(body.get("id") or ""), body.get("patch") or {}, by=_by(ctx))}


@post("desk/crm/lead/delete", role="owner", write=True)
def lead_delete(root, body, ctx):
    return _crm(root).delete_lead(str(body.get("id") or ""), by=_by(ctx))


@post("desk/crm/lead/note", role="editor", write=True)
def lead_note(root, body, ctx):
    return _crm(root).add_activity(str(body.get("id") or ""), str(body.get("kind") or "note"), str(body.get("text") or ""),
                                   body.get("due") or None, by=_by(ctx))


@post("desk/crm/activity/done", role="editor", write=True)
def activity_done(root, body, ctx):
    return _crm(root).done_activity(str(body.get("id") or ""), bool(body.get("done", True)), by=_by(ctx))


@post("desk/crm/lead/tags", role="editor", write=True)
def lead_tags(root, body, ctx):
    tags = body.get("tags") or []
    return {"tags": _crm(root).set_tags(str(body.get("id") or ""), tags if isinstance(tags, list) else str(tags).split(","), source=_by(ctx))}


@post("desk/crm/lead/untag", role="editor", write=True)
def lead_untag(root, body, ctx):
    return {"tags": _crm(root).remove_tag(str(body.get("id") or ""), str(body.get("tag") or ""), by=_by(ctx))}


@post("desk/crm/import", role="editor", write=True)
def import_(root, body, ctx):
    crm, by, kind = _crm(root), _by(ctx), str(body.get("kind") or "")
    text = str(body.get("text") or "")
    if len(text) > 20_000_000:
        raise ValueError("that file is too large")
    if kind == "csv":
        return intake.import_csv(crm, text, by=by)
    if kind == "calendly_csv":
        return intake.import_calendly_csv(crm, text, by=by)
    if kind == "calendly_json":
        import json
        try:
            payload = json.loads(text)
        except ValueError as e:
            raise ValueError("paste the webhook body as JSON") from e
        items = payload if isinstance(payload, list) else [payload]
        return {"results": [intake.apply_calendly(crm, p, by=by) for p in items]}
    if kind in ("ics", "ics_url"):
        if kind == "ics_url":
            url = str(body.get("url") or "") or envfile.read_one(envfile.agency_env(_repo(root)), "GCAL_ICS_URL") or ""
            text = intake.fetch_ics(url)
        return intake.import_ics(crm, text, by=by, match=str(body.get("match") or ""))
    if kind == "meta_csv":
        return intake.import_meta_csv(crm, text, by=by)
    if kind == "meta_json":
        import json
        try:
            payload = json.loads(text)
        except ValueError as e:
            raise ValueError("paste the webhook body or lead as JSON") from e
        tok = envfile.read_one(envfile.agency_env(_repo(root)), "META_LEADS_ACCESS_TOKEN")
        return intake.apply_meta_webhook(crm, payload, by=by, fetch=intake.meta_lead_fetcher(tok) if tok else None)
    raise ValueError("kind is csv, calendly_csv, calendly_json, ics, ics_url, meta_csv or meta_json")


# ------------------------------------------------------------------ calls
@post("desk/crm/call/add", role="editor", write=True)
def call_add(root, body, ctx):
    crm = _crm(root)
    lid = str(body.get("lead_id") or "")
    crm.get(lid)
    start = str(body.get("starts_at") or "")[:16] or None
    return crm.add_call(lid, start, str(body.get("ends_at") or "")[:16] or None, str(body.get("title") or "Call"), "manual",
                        None, str(body.get("status") or "booked"), body.get("join_url"), by=_by(ctx))


@post("desk/crm/call/update", role="editor", write=True)
def call_update(root, body, ctx):
    return _crm(root).set_call(str(body.get("id") or ""), {k: body[k] for k in ("status", "notes", "title", "starts_at") if k in body}, by=_by(ctx))


@post("desk/crm/transcript/add", role="editor", write=True)
def transcript_add(root, body, ctx):
    crm = _crm(root)
    t = calls.parse_transcript(str(body.get("content") or ""), str(body.get("kind") or "auto"), str(body.get("title") or ""))
    return crm.add_transcript(str(body.get("lead_id") or ""), t["text"], t["source"], t["title"], body.get("call_id") or None,
                              t.get("external_id"), by=_by(ctx))


@post("desk/crm/transcript/analyse", role="editor")
def transcript_analyse(root, body, ctx):
    """Claude on the owner's plan reads the call (a minute or so), else the rule-based reading."""
    crm = _crm(root)
    t = crm.transcript(str(body.get("id") or ""))
    a = calls.analyse(root, t["text"], crm.get(t["lead_id"]))
    by_model = a.get("model") or a.get("method") or "rules"
    return crm.save_analysis(t["id"], a, by_model, by=_by(ctx))


@post("desk/crm/fireflies/pull", role="editor")
def fireflies_pull(root, body, ctx):
    return calls_pull(root, {"source": "fireflies", "limit": body.get("limit")}, ctx)


# ------------------------------------------------------------------ proposals and contracts
@post("desk/crm/doc/create", role="editor", write=True)
def doc_create(root, body, ctx):
    return docs.create(_crm(root), str(body.get("lead_id") or ""), str(body.get("kind") or "proposal"), body.get("template") or None,
                       body.get("fields") or {}, by=_by(ctx))


@post("desk/crm/doc/update", role="editor", write=True)
def doc_update(root, body, ctx):
    return docs.update(_crm(root), str(body.get("id") or ""), body.get("fields") or {}, by=_by(ctx))


@post("desk/crm/doc/link", role="editor", write=True)
def doc_link(root, body, ctx):
    crm = _crm(root)
    return docs.issue_link(crm, str(body.get("id") or ""), _base(crm, body), by=_by(ctx))


@post("desk/crm/doc/void", role="editor", write=True)
def doc_void(root, body, ctx):
    return docs.void(_crm(root), str(body.get("id") or ""), by=_by(ctx))


@post("desk/crm/template/save", role="owner", write=True)
def template_save(root, body, ctx):
    return docs.save_template(_crm(root), str(body.get("name") or ""), str(body.get("body") or ""), str(body.get("kind") or "proposal"), by=_by(ctx))


# ------------------------------------------------------------------ onboarding
@post("desk/crm/onboarding/start", role="editor", write=True)
def onboarding_start(root, body, ctx):
    crm = _crm(root)
    o = onboard.ensure(crm, str(body.get("lead_id") or ""), by=_by(ctx))
    return {**onboard.summary(o), **onboard.link(crm, o["id"], _base(crm, body), by=_by(ctx))}


@post("desk/crm/onboarding/link", role="editor", write=True)
def onboarding_link(root, body, ctx):
    crm = _crm(root)
    return onboard.link(crm, str(body.get("id") or ""), _base(crm, body), new=bool(body.get("new")), by=_by(ctx))


@post("desk/crm/onboarding/status", role="editor", write=True)
def onboarding_status(root, body, ctx):
    return onboard.set_status(_crm(root), str(body.get("id") or ""), str(body.get("item") or ""), str(body.get("status") or ""), by=_by(ctx))


@post("desk/crm/onboarding/create_client", role="owner", write=True)
def onboarding_create(root, body, ctx):
    return onboard.create_client(_crm(root), str(body.get("id") or ""), by=_by(ctx))


@post("desk/crm/onboarding/cancel", role="owner", write=True)
def onboarding_cancel(root, body, ctx):
    return onboard.cancel(_crm(root), str(body.get("id") or ""), by=_by(ctx))


@post("desk/crm/settings", role="owner", write=True)
def settings(root, body, ctx):
    return _crm(root).set_settings(body.get("patch") or {}, by=_by(ctx))


# ------------------------------------------------------------------ recorded calls and coaching
def _consent(crm: CRM) -> None:
    if not crm.settings().get("recording_consent"):
        raise ValueError("Confirm recording consent first (Calls > Sources). Everyone on a recorded call must know it is recorded.")


@post("desk/crm/transcript/upload", role="editor", write=True)
def transcript_upload(root, body, ctx):
    """A file from any recorder (VTT, SRT, TXT, DOCX, a JSON export, or audio when faster-whisper is installed)."""
    crm = _crm(root)
    if body.get("data_b64"):
        try:
            data = base64.b64decode(str(body["data_b64"]), validate=False)
        except ValueError as e:
            raise ValueError("that file did not arrive whole; try again") from e
    else:
        data = str(body.get("content") or "")
    if len(data) > 60_000_000:
        raise ValueError("that file is too large (60 MB at most)")
    p = sources.parse_any(data, str(body.get("filename") or ""), str(body.get("kind") or "auto"), str(body.get("title") or ""))
    lid = str(body.get("lead_id") or "") or None
    if lid:
        crm.get(lid)
    sc = _scope(crm, ctx)
    rep = str(body.get("rep") or "") or None
    if not sc["all"] and sc["rep"]:
        rep = sc["rep"]          # a rep's upload is their own call
    return sources.ingest(crm, p, by=_by(ctx), lead_id=lid, rep=rep, create_lead=bool(body.get("create_lead", True)))


@post("desk/crm/transcript/score", role="editor")
def transcript_score(root, body, ctx):
    """ai: Claude on the owner's plan reads the call against the rubric (a minute or so), else the rules reading."""
    crm = _crm(root)
    t = crm.transcript(str(body.get("id") or ""))
    if not _may_see(crm, ctx, t):
        raise ValueError("This call belongs to another rep.")
    return coach.review(crm, t["id"], use_ai=bool(body.get("ai")), by=_by(ctx), root=root, rubric_id=body.get("rubric") or None)


@post("desk/crm/transcript/rep", role="editor", write=True)
def transcript_rep(root, body, ctx):
    crm = _crm(root)
    sc = _scope(crm, ctx)
    if not sc["all"]:
        raise ValueError("Only a manager or the owner can change who ran a call.")
    t = crm.transcript(str(body.get("id") or ""))
    rep = str(body.get("rep") or "").strip()[:80] or None
    if rep and rep not in {r["name"] for r in crm.reps()}:
        raise ValueError("pick one of the reps in Settings")
    with crm.db() as con:
        con.execute("UPDATE transcripts SET rep=? WHERE id=?", (rep, t["id"]))
        crm.log(con, _by(ctx), "transcript", t["id"], "rep", {"rep": rep})
    try:
        coach.review(crm, t["id"], use_ai=False, by=_by(ctx))
    except ValueError:
        pass
    return {"ok": True, "rep": rep}


@post("desk/crm/calls/pull", role="editor")
def calls_pull(root, body, ctx):
    """Read-only: fetch recent calls from Zoom, Google Meet or Fireflies, match each to a lead and score it with the rules."""
    crm = _crm(root)
    _consent(crm)
    src = str(body.get("source") or "")
    path = envfile.agency_env(_repo(root))
    env = {k: envfile.read_one(path, k) or "" for k in AGENCY_KEYS}   # kept in memory for this pull only, never returned
    days = int(body.get("days") or 14)
    if src == "zoom":
        items = sources.zoom_recordings(env, days)
    elif src == "google_meet":
        items = sources.google_meet_transcripts(env, days)
    elif src == "fireflies":
        raw = calls.fireflies_transcripts(env.get("FIREFLIES_API_KEY") or "", int(body.get("limit") or 10), raw=True)
        items = []
        for t in raw:
            try:
                p = sources._from_json(t, "fireflies", "")
            except ValueError:
                continue
            p["participants"] = sorted({str(x).lower() for x in t.get("participants") or [] if "@" in str(x)} | set(p["participants"]))
            p["host_email"] = str(t.get("organizer_email") or "").lower()
            ts = [g["t"] for g in p["segments"] if isinstance(g.get("t"), (int, float))]
            p["duration_s"] = max(ts) if ts else None
            items.append(p)
    else:
        raise ValueError("source is zoom, google_meet or fireflies")
    res = {"source": src, "found": len(items), "added": 0, "already": 0, "unmatched": []}
    for p in items:
        r = sources.ingest(crm, p, by=_by(ctx), create_lead=bool(body.get("create_lead", False)))
        if not r["ok"]:
            res["unmatched"].append(p.get("title") or "a call")
        else:
            res["added" if r["new"] else "already"] += 1
    return res


@post("desk/crm/calls/consent", role="owner", write=True)
def calls_consent(root, body, ctx):
    return _crm(root).set_settings({"recording_consent": bool(body.get("on"))}, by=_by(ctx))


@get("desk/crm/rubrics")
@nocache
def rubrics_list(root, q, ctx):
    crm = _crm(root)
    return {"rubrics": [{**r, "text": coach.rubric_text(crm, r["id"])} for r in coach.rubrics(crm).values()]}


@post("desk/crm/rubric/save", role="owner", write=True)
def rubric_save(root, body, ctx):
    return coach.save_rubric(_crm(root), str(body.get("text") or ""), by=_by(ctx))


@get("desk/crm/reps")
@nocache
def reps_cards(root, q, ctx):
    crm = _crm(root)
    sc = _scope(crm, ctx)
    return {**coach.scorecards(crm, sc), "scope": sc}


@get("desk/crm/learning")
@nocache
def learning(root, q, ctx):
    crm = _crm(root)
    return {**coach.learning(crm), "scope": _scope(crm, ctx)}


@get("desk/crm/digest")
@nocache
def digest(root, q, ctx):
    crm = _crm(root)
    if not _scope(crm, ctx)["all"]:
        raise ValueError("The weekly coaching note is for managers and the owner.")
    return coach.digest(crm)


@post("desk/crm/playbook/suggest", role="owner", write=True)
def playbook_suggest(root, body, ctx):
    return coach.suggest(_crm(root), by=_by(ctx))


@post("desk/crm/playbook/decide", role="owner", write=True)
def playbook_decide(root, body, ctx):
    return coach.decide(_crm(root), str(body.get("id") or ""), str(body.get("status") or ""), by=_by(ctx),
                        body=body.get("body") if isinstance(body.get("body"), str) else None)


@post("desk/crm/demo", role="owner", write=True)
def demo_data(root, body, ctx):
    """Made-up sales team, leads and calls to try the screens with, marked demo. clear removes every demo row."""
    from core.crm import demo
    crm = _crm(root)
    act = str(body.get("action") or "")
    if act == "seed":
        return demo.seed(crm, by=_by(ctx))
    if act == "clear":
        return demo.clear(crm, by=_by(ctx))
    raise ValueError("action is seed or clear")
