"""Sales calls and coaching in the agency CRM (core/crm/sources.py, core/crm/coach.py, core/crm/demo.py and their routes in
core/console/crm_routes.py): transcript parsers for every source, read-only Zoom and Google Meet pulls with a fake network,
matching a call to its lead, the rules scoring and its metrics, the Claude scoring with a fake model (quotes are checked),
rep scorecards, company learning with "too few deals", redaction, who may see which call, the consent gate, the calls
webhook and the demo data. Temp installs only; every name is made up."""

from __future__ import annotations

import base64
import io
import json
import zipfile

import pytest

from core.console import crm_routes as R
from core.console import desk_routes
from core.crm import coach, demo, public, sources
from core.crm.store import CRM

KEY = "zoom-FAKE-secret-0123456789"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    from core.pack import __main__ as cli
    (tmp_path / "clients" / "brand-x").mkdir(parents=True)
    (tmp_path / "agency").mkdir()
    (tmp_path / "agency" / "brands.yaml").write_text("version: 1\nmode: agency\nbrands: []\n", encoding="utf-8")
    monkeypatch.setattr(cli, "REPO", tmp_path)
    monkeypatch.setattr(cli, "CLIENTS", tmp_path / "clients")
    monkeypatch.setenv("ECOMOS_AI_OFF", "1")
    public._hits.clear()
    return tmp_path


@pytest.fixture
def root(repo):
    return repo / "clients" / "brand-x"


@pytest.fixture
def crm(repo):
    c = CRM(repo)
    c.set_settings({"agency_name": "North Media", "agency_email": "team@northmedia.example",
                    "reps": [{"name": "Asha Rao", "email": "asha@northmedia.example", "manager": True},
                             {"name": "Ravi Sen", "email": "ravi@northmedia.example"}]}, by="test")
    return c


CALL = [
    ("Asha Rao", "Thanks for joining. Here's the plan for today: your numbers, then a next step by the end of this call."),
    ("Maya Shah", "Sure. Our ROAS dropped from 3 to 1.8 since August and we are losing money on every order."),
    ("Asha Rao", "What's your monthly spend right now, and who runs the ads?"),
    ("Maya Shah", "About 4 lakh a month. A freelancer runs them. Honestly it is too expensive to hire an agency."),
    ("Asha Rao", "Fair point. What are you comparing it to? Other brands in skincare got ROAS back to 2.6 in two months. Does that help?"),
    ("Maya Shah", "It does. Who else decides? My co-founder signs off on anything over a lakh."),
    ("Asha Rao", "Then let's book a call with both of you on Thursday at 4 and I will send the audit before it."),
    ("Maya Shah", "Great, Thursday works. You can reach me at maya@lumen.example or +91 98765 43210."),
]


def _segs(lines=CALL, step=30):
    return [{"t": i * step, "s": s, "x": x} for i, (s, x) in enumerate(lines)]


def _lead(crm, **kw):
    lead, _ = crm.add_lead({"brand_name": "Lumen Skin", "contact_name": "Maya Shah", "email": "maya@lumen.example", **kw}, by="test")
    return lead


# ------------------------------------------------------------------ parsers
def test_vtt_and_srt_keep_times_and_speakers():
    vtt = ("WEBVTT\n\n1\n00:00:01.000 --> 00:00:04.000\n<v Asha Rao>Hi Maya, thanks for joining.</v>\n\n"
           "00:01:05.500 --> 00:01:09.000\nMaya Shah: Our ROAS dropped.\n")
    p = sources.parse_any(vtt, "call.vtt")
    assert [(g["t"], g["s"]) for g in p["segments"]] == [(1, "Asha Rao"), (65, "Maya Shah")]
    assert p["duration_s"] == 65 and "ROAS dropped" in p["text"]
    srt = "1\n00:00:02,000 --> 00:00:05,000\nAsha Rao: Hello there.\n\n2\n00:00:07,000 --> 00:00:09,000\nMaya Shah: Hi.\n"
    p = sources.parse_any(srt, "call.srt")
    assert [(g["t"], g["s"], g["x"]) for g in p["segments"]] == [(2, "Asha Rao", "Hello there."), (7, "Maya Shah", "Hi.")]


def test_text_exports_otter_meet_and_bracket_times():
    otter = "Asha Rao  0:03\nHi Maya, how is the store doing?\n\nMaya Shah  0:09\nSlow since August.\n"
    p = sources.parse_any(otter, "otter.txt")
    assert [(g["t"], g["s"]) for g in p["segments"]] == [(3, "Asha Rao"), (9, "Maya Shah")]
    meet = "Transcript\n00:00:00\nAsha Rao: Hello.\nMaya Shah: Hi there.\n00:01:10\nAsha Rao: What is your spend?\n"
    p = sources.parse_any(meet, "meet.txt")
    assert [(g["t"], g["s"]) for g in p["segments"]] == [(0, "Asha Rao"), (0, "Maya Shah"), (70, "Asha Rao")]
    p = sources.parse_any("[00:00:05] Asha Rao: First.\n[00:00:12] Maya Shah: Second.\n", "x.txt")
    assert [(g["t"], g["s"]) for g in p["segments"]] == [(5, "Asha Rao"), (12, "Maya Shah")]


def test_docx_is_read_with_the_standard_library():
    xml = ('<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
           '<w:p><w:r><w:t>Asha Rao: What is your ROAS?</w:t></w:r></w:p><w:p><w:r><w:t>Maya Shah: About 1.8.</w:t></w:r></w:p>'
           '</w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    p = sources.parse_any(buf.getvalue(), "call.docx")
    assert [g["s"] for g in p["segments"]] == ["Asha Rao", "Maya Shah"] and "1.8" in p["text"]
    with pytest.raises(ValueError):
        sources.parse_any(b"PK\x03\x04 not a real zip", "bad.docx")


def test_json_exports_from_recorders():
    fathom = {"id": "rec-1", "title": "Lumen intro", "recording_start_time": "2026-11-20T10:00:00Z",
              "attendees": [{"email": "maya@lumen.example"}, {"email": "asha@northmedia.example"}],
              "transcript": [{"speaker": {"display_name": "Asha Rao"}, "text": "Hello Maya.", "timestamp": "00:00:04"},
                             {"speaker": {"display_name": "Maya Shah"}, "text": "Hi Asha.", "timestamp": "00:00:09"}]}
    p = sources.parse_any(json.dumps(fathom), "export.json", "fathom")
    assert p["source"] == "fathom" and p["external_id"] == "fathom:rec-1"
    assert [(g["t"], g["s"]) for g in p["segments"]] == [(4, "Asha Rao"), (9, "Maya Shah")]
    assert set(p["participants"]) == {"maya@lumen.example", "asha@northmedia.example"} and p["started_at"]
    ff = {"data": {"transcript": {"id": "ff9", "title": "Call", "sentences": [{"speaker_name": "Asha Rao", "text": "Hi.", "start_time": 1.5},
                                                                             {"speaker_name": "Maya Shah", "text": "Hello.", "start_time": 3}]}}}
    p = sources.parse_any(json.dumps(ff), "ff.json")
    assert p["source"] == "fireflies" and p["external_id"] == "fireflies:ff9" and p["segments"][1]["t"] == 3
    with pytest.raises(ValueError):
        sources.parse_any(json.dumps({"nothing": "here"}), "x.json")


def test_audio_without_faster_whisper_says_how_to_add_it(monkeypatch):
    import builtins
    real = builtins.__import__

    def no_whisper(name, *a, **k):
        if name == "faster_whisper":
            raise ImportError("no")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_whisper)
    with pytest.raises(ValueError, match="faster-whisper"):
        sources.parse_any(b"\x00\x01fake-audio", "call.m4a")


# ------------------------------------------------------------------ read-only pulls (fake network)
def test_zoom_pull_reads_recordings_and_never_leaks_the_secret():
    seen = []

    def http(method, url, headers=None, data=None, timeout=30):
        seen.append((method, url))
        if "oauth/token" in url:
            assert headers["Authorization"].startswith("Basic ") and KEY not in url
            return json.dumps({"access_token": "tok-1"}).encode()
        if url.startswith(sources.ZOOM_RECORDINGS):
            return json.dumps({"meetings": [{"uuid": "u1", "topic": "Lumen Skin intro", "start_time": "2026-11-20T10:00:00Z", "duration": 30,
                                             "host_email": "asha@northmedia.example",
                                             "recording_files": [{"file_type": "MP4", "download_url": "https://zoom.example/v"},
                                                                 {"file_type": "TRANSCRIPT", "download_url": "https://zoom.example/t"}]}]}).encode()
        if url == "https://zoom.example/t":
            return b"WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nAsha Rao: Hello.\n\n00:00:04.000 --> 00:00:06.000\nMaya Shah: Hi.\n"
        if "participants" in url:
            return json.dumps({"participants": [{"user_email": "maya@lumen.example"}]}).encode()
        raise AssertionError(url)
    env = {"ZOOM_ACCOUNT_ID": "acc", "ZOOM_CLIENT_ID": "cid", "ZOOM_CLIENT_SECRET": KEY}
    out = sources.zoom_recordings(env, 14, http=http)
    assert len(out) == 1 and out[0]["source"] == "zoom" and out[0]["participants"] == ["maya@lumen.example"]
    assert out[0]["host_email"] == "asha@northmedia.example" and out[0]["duration_s"] == 1800
    assert all(m in ("GET", "POST") for m, _ in seen) and [m for m, _ in seen].count("POST") == 1   # the token only
    with pytest.raises(ValueError, match="ZOOM_ACCOUNT_ID") as e:
        sources.zoom_recordings({"ZOOM_CLIENT_SECRET": KEY}, http=http)
    assert KEY not in str(e.value)

    def bad(method, url, headers=None, data=None, timeout=30):
        raise OSError(f"401 for {url} with {headers}")
    with pytest.raises(ValueError) as e:
        sources.zoom_recordings(env, http=bad)
    assert KEY not in str(e.value) and "cid" not in str(e.value)


def test_google_meet_uses_the_meet_api_then_drive_docs():
    def http(method, url, headers=None, data=None, timeout=30):
        if "oauth2.googleapis.com/token" in url:
            return json.dumps({"access_token": "g-tok"}).encode()
        if url.startswith("https://meet.googleapis.com/v2/conferenceRecords?"):
            return json.dumps({"conferenceRecords": [{"name": "conferenceRecords/c1", "startTime": "2026-11-21T09:00:00Z"}]}).encode()
        if url.endswith("/participants"):
            return json.dumps({"participants": [{"name": "p/1", "signedinUser": {"displayName": "Asha Rao"}}]}).encode()
        if url.endswith("/transcripts"):
            return json.dumps({"transcripts": [{"name": "conferenceRecords/c1/transcripts/t1"}]}).encode()
        if "/entries" in url:
            return json.dumps({"transcriptEntries": [{"participant": "p/1", "text": "Hello Maya.", "startTime": "2026-11-21T09:00:05Z"}]}).encode()
        raise AssertionError(url)
    env = {"GOOGLE_CLIENT_ID": "id", "GOOGLE_CLIENT_SECRET": "sec", "GOOGLE_REFRESH_TOKEN": "ref"}
    out = sources.google_meet_transcripts(env, 7, http=http)
    assert len(out) == 1 and out[0]["source"] == "google_meet" and out[0]["segments"][0]["s"] == "Asha Rao"

    def http2(method, url, headers=None, data=None, timeout=30):
        if "oauth2.googleapis.com/token" in url:
            return json.dumps({"access_token": "g-tok"}).encode()
        if "meet.googleapis.com" in url:
            raise OSError("403 not a Workspace account")
        if "/drive/v3/files?" in url:
            return json.dumps({"files": [{"id": "d1", "name": "Lumen intro - Transcript", "createdTime": "2026-11-21T09:40:00Z"}]}).encode()
        if "/drive/v3/files/d1/export" in url:
            return b"Transcript\n00:00:00\nAsha Rao: Hello.\nMaya Shah: Hi.\n"
        raise AssertionError(url)
    out = sources.google_meet_transcripts(env, 7, http=http2)
    assert out[0]["title"] == "Lumen intro" and out[0]["external_id"] == "google_meet:d1" and len(out[0]["segments"]) == 2


def test_a_call_matches_its_lead_by_email_then_time_then_title(crm):
    lead = _lead(crm)
    other, _ = crm.add_lead({"brand_name": "Oakember Coffee", "email": "dev@oakember.example"}, by="test")
    assert sources.match_lead(crm, ["asha@northmedia.example", "maya@lumen.example"], None) == (lead["id"], "email")
    crm.add_call(other["id"], "2026-11-22T15:00", None, "Discovery", "manual", None, "booked", None, by="test")
    assert sources.match_lead(crm, ["asha@northmedia.example"], "2026-11-22T15:20:00")[0] == other["id"]
    assert sources.match_lead(crm, [], None, "Proposal call with Lumen Skin") == (lead["id"], "title")
    assert sources.match_lead(crm, ["asha@northmedia.example"], None, "Weekly sync") == (None, "")
    assert sources.match_rep(crm, "ravi@northmedia.example") == "Ravi Sen"
    assert sources.match_rep(crm, "", ["Asha", "Maya Shah"]) == "Asha Rao"


# ------------------------------------------------------------------ scoring
def test_rules_metrics_and_score(crm):
    lead = _lead(crm)
    segs = _segs()
    m = coach.metrics(segs, "Asha Rao", ["Growth Rival"])
    assert m["rep"] == "Asha Rao" and 40 < m["rep_share"] < 70 and m["questions"] >= 3
    assert m["next_step"]["has_date"] and m["next_step"]["i"] == 6
    assert m["competitors"] and m["competitors"][0]["i"] == 3          # "a freelancer"
    assert any(p["i"] == 3 for p in m["price"])
    rub = coach.rubrics(crm)["discovery"]
    rv = coach.rules_review(rub, segs, "Asha Rao", m, lead, "Asha Rao")
    by = {c["id"]: c for c in rv["criteria"]}
    assert by["agenda"]["score"] >= 3 and by["agenda"]["i"] == 0 and by["agenda"]["quote"]
    assert by["next_step"]["score"] == 5
    assert all(c["quote"] for c in rv["criteria"] if (c["score"] or 0) > 1 and c["id"] not in ("talk_ratio",))
    assert rv["objections"][0]["category"] == "price" and rv["objections"][0]["handled"] == "good"
    assert rv["follow_up"]["draft"] is True and rv["follow_up"]["body"].startswith("Hi Maya")
    assert 0 < rv["score"] <= 100


def test_objection_criterion_does_not_count_when_none_came_up(crm):
    segs = _segs([("Asha Rao", "What is your spend?"), ("Maya Shah", "Two lakh a month."), ("Asha Rao", "Let's book Friday at 3.")])
    rub = coach.rubrics(crm)["discovery"]
    crit = coach.rules_criteria(rub, segs, "Asha Rao", coach.metrics(segs, "Asha Rao"))
    obj = next(c for c in crit if c["id"] == "objections")
    assert obj["score"] is None and obj["na"]
    assert coach.score_of(crit) == coach.score_of([c for c in crit if c["id"] != "objections"])


def test_claude_scoring_checks_every_quote(crm, root):
    lead = _lead(crm)
    t = crm.add_transcript(lead["id"], sources.text_of(_segs()), "upload", "Discovery call", None, None, by="test", rep="Asha Rao", segments=_segs())
    reply = {"criteria": [{"id": "agenda", "score": 5, "line": 0, "quote": "Here's the plan for today", "why": "Clear plan."},
                          {"id": "budget", "score": 5, "line": 2, "quote": "What is your total budget for next year", "why": "Made up."},
                          {"id": "next_step", "score": 4, "line": 6, "quote": "book a call with both of you on Thursday at 4", "why": "Date set."}],
             "summary": "A solid first call.", "went_well": ["Agenda"], "went_wrong": ["Budget"],
             "objections": [{"line": 3, "quote": "too expensive to hire an agency", "category": "price", "handled": "good", "better": ""}],
             "buying_signals": [{"line": 7, "quote": "Thursday works"}, {"line": 2, "quote": "words nobody said at all"}],
             "follow_up": {"subject": "Next steps", "body": "Hi Maya, thanks for today."}, "suggested_stage": {"to": "audit", "why": "Audit agreed."}}
    prompts = []

    def fake(system, prompt):
        prompts.append(prompt)
        return json.dumps(reply)
    rv = coach.review(crm, t["id"], use_ai=True, by="test", root=root, caller=fake)
    by = {c["id"]: c for c in rv["criteria"]}
    assert rv["method"] == "claude" and "[0] (0:00) Asha Rao:" in prompts[0]
    assert by["agenda"]["score"] == 5 and by["agenda"]["i"] == 0
    assert by["budget"]["score"] == 2 and "capped" in by["budget"]["why"] and by["budget"]["quote"] == ""   # not in the call
    assert by["next_step"]["i"] == 6 and by["decision"]["score"] == 1                                        # left out: 1
    assert [s["i"] for s in rv["buying_signals"]] == [7]
    assert rv["follow_up"]["draft"] and rv["suggested_stage"]["to"] == "audit"
    assert crm.get(lead["id"])["stage"] == lead["stage"]          # a suggestion only: the stage moves on Apply
    rv2 = coach.review(crm, t["id"], use_ai=True, by="test", root=root, caller=lambda s, p: "not json")
    assert rv2["method"] == "rules" and "not reachable" in rv2["note"]


def test_claude_path_goes_through_the_plan_task(crm, root, monkeypatch):
    lead = _lead(crm)
    t = crm.add_transcript(lead["id"], sources.text_of(_segs()), "upload", "Discovery call", None, None, by="test", rep="Asha Rao", segments=_segs())
    calls = []
    monkeypatch.setattr("core.engine.ai_writer.ai_on", lambda: True)

    def complete(r, task, system, prompt, **kw):
        calls.append(task)
        return {"ok": True, "model": "claude-test", "text": json.dumps({"criteria": [{"id": "agenda", "score": 4, "line": 0, "quote": "Here's the plan for today"}]})}
    monkeypatch.setattr("core.models.complete", complete)
    rv = R.transcript_score(root, {"id": t["id"], "ai": True}, {"by": "owner"})
    assert calls == ["sales_calls"] and rv["method"] == "claude" and rv["model"] == "claude-test"


# ------------------------------------------------------------------ who sees what
def test_reps_see_their_own_calls_and_managers_see_all(crm, root):
    lead = _lead(crm)
    mine = sources.ingest(crm, {"segments": _segs(), "text": "x", "title": "Discovery call", "source": "upload"}, lead_id=lead["id"], rep="Ravi Sen")
    theirs = sources.ingest(crm, {"segments": _segs(), "text": "y", "title": "Closing call", "source": "upload", "external_id": "u:2"},
                            lead_id=lead["id"], rep="Asha Rao")
    ravi = {"by": "ravi@northmedia.example", "role": "editor"}
    asha = {"by": "asha@northmedia.example", "role": "editor"}
    viewer = {"by": "someone@northmedia.example", "role": "viewer"}
    assert [t["id"] for t in R.calls_list(root, {}, ravi)["transcripts"]] == [mine["transcript"]]
    assert len(R.calls_list(root, {}, asha)["transcripts"]) == 2          # a manager
    assert len(R.calls_list(root, {}, {"by": "x@y.example", "role": "guide"})["transcripts"]) == 2
    assert R.calls_list(root, {}, viewer)["transcripts"] == []
    assert R.call_detail(root, {"id": mine["transcript"]}, ravi)["call"]["rep"] == "Ravi Sen"
    with pytest.raises(ValueError, match="another rep"):
        R.call_detail(root, {"id": theirs["transcript"]}, ravi)
    with pytest.raises(ValueError):
        R.transcript(root, {"id": theirs["transcript"]}, ravi)
    with pytest.raises(ValueError):
        R.transcript_score(root, {"id": theirs["transcript"]}, ravi)
    assert [t["id"] for t in R.lead(root, {"id": lead["id"]}, ravi)["transcripts"]] == [mine["transcript"]]
    assert [c["rep"] for c in R.reps_cards(root, {}, ravi)["reps"]] == ["Ravi Sen"]
    with pytest.raises(ValueError):
        R.digest(root, {}, ravi)
    with pytest.raises(ValueError):
        R.transcript_rep(root, {"id": mine["transcript"], "rep": "Asha Rao"}, ravi)
    # a teammate's high-scoring moment is open as a short clip; any other line of their call is not
    rv = coach.get_review(crm, theirs["transcript"])
    good = next(c for c in rv["criteria"] if (c["score"] or 0) >= 4 and c["quote"])
    clip = R.clip(root, {"id": theirs["transcript"], "i": good["i"]}, ravi)
    assert clip["lines"] and all(abs(x["i"] - good["i"]) <= 2 for x in clip["lines"])
    with pytest.raises(ValueError):
        R.clip(root, {"id": theirs["transcript"], "i": 7}, ravi)


def test_redact_takes_out_emails_and_phone_numbers(crm, root):
    assert coach.redact("Mail maya@lumen.example or call +91 98765 43210, ROAS 2.6 in 2 months") == \
        "Mail [email] or call [phone], ROAS 2.6 in 2 months"
    lead = _lead(crm)
    r = sources.ingest(crm, {"segments": _segs(), "text": "x", "title": "Discovery call", "source": "upload"}, lead_id=lead["id"], rep="Asha Rao")
    clip = R.clip(root, {"id": r["transcript"], "i": 7}, {"by": "owner"})
    assert "maya@lumen.example" not in clip["text"] and "98765" not in clip["text"] and "[email]" in clip["text"]


def test_write_routes_need_the_right_role():
    for p in ("desk/crm/transcript/upload", "desk/crm/transcript/score", "desk/crm/calls/pull", "desk/crm/transcript/rep"):
        assert desk_routes.post_role(p) == "editor", p
    for p in ("desk/crm/calls/consent", "desk/crm/rubric/save", "desk/crm/playbook/suggest", "desk/crm/playbook/decide", "desk/crm/demo"):
        assert desk_routes.post_role(p) == "owner", p


# ------------------------------------------------------------------ consent, pulls, upload and the webhook
def test_pulls_wait_for_recording_consent(crm, root, monkeypatch):
    with pytest.raises(ValueError, match="consent"):
        R.calls_pull(root, {"source": "zoom"}, {"by": "owner"})
    R.calls_consent(root, {"on": True}, {"by": "owner"})
    (root.parents[1] / "agency" / ".env").write_text(f"ZOOM_ACCOUNT_ID=acc\nZOOM_CLIENT_ID=cid\nZOOM_CLIENT_SECRET={KEY}\n", encoding="utf-8")
    lead = _lead(crm)
    got = {}

    def fake(env, days):
        got["env"] = env
        return [{**sources.parse_any("Asha Rao: Hello Maya.\nMaya Shah: Hi.", "z.txt"), "source": "zoom", "external_id": "zoom:1",
                 "participants": ["maya@lumen.example"], "host_email": "asha@northmedia.example"},
                {**sources.parse_any("Asha Rao: Hello.\nSomeone: Hi.", "z.txt"), "source": "zoom", "external_id": "zoom:2",
                 "title": "Team sync", "participants": []}]
    monkeypatch.setattr(sources, "zoom_recordings", fake)
    r = R.calls_pull(root, {"source": "zoom"}, {"by": "owner"})
    assert r == {"source": "zoom", "found": 2, "added": 1, "already": 0, "unmatched": ["Team sync"]}
    assert got["env"]["ZOOM_CLIENT_SECRET"] == KEY and KEY not in json.dumps(r)
    t = R.calls_list(root, {}, {"by": "owner"})["transcripts"][0]
    assert t["lead_id"] == lead["id"] and t["rep"] == "Asha Rao" and t["review_score"] is not None
    assert R.calls_pull(root, {"source": "zoom"}, {"by": "owner"})["already"] == 1
    assert R.calls_list(root, {}, {"by": "owner"})["sources"]["zoom"] is True
    assert KEY not in json.dumps(R.meta(root, {}, {"by": "owner"}))


def test_upload_scores_at_once_and_a_rep_upload_is_their_own(crm, root):
    lead = _lead(crm)
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nAsha Rao: Here's the plan for today.\n\n00:00:05.000 --> 00:00:08.000\nMaya Shah: Great.\n"
    assert R.transcript_upload(root, {"filename": "c.vtt", "content": vtt}, {"by": "owner"})["ok"] is False   # nothing to match on
    r = R.transcript_upload(root, {"filename": "c.vtt", "content": vtt, "title": "Lumen Skin discovery"}, {"by": "owner"})
    assert r["ok"] and r["lead"] == lead["id"] and r["matched_by"] == "title" and r["rep"] == "Asha Rao"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="x"><w:body><w:p><w:r><w:t>Asha Rao: What is your spend?</w:t></w:r></w:p></w:body></w:document>')
    r2 = R.transcript_upload(root, {"filename": "c.docx", "data_b64": base64.b64encode(buf.getvalue()).decode(), "lead_id": lead["id"], "rep": "Asha Rao"},
                             {"by": "ravi@northmedia.example", "role": "editor"})
    assert r2["ok"] and r2["rep"] == "Ravi Sen"                    # a rep cannot file a call under someone else
    assert coach.get_review(crm, r2["transcript"]) is not None


def test_calls_webhook_needs_the_secret_and_consent(crm, repo):
    secret = "hook-secret-abcdef0123456789"
    body = json.dumps({"id": "fa-1", "title": "Lumen Skin intro", "attendees": [{"email": "maya@lumen.example"}],
                       "transcript": [{"speaker": "Asha Rao", "text": "Here's the plan for today.", "timestamp": 2},
                                      {"speaker": "Maya Shah", "text": "Sounds good.", "timestamp": 6}]}).encode()
    _lead(crm)
    s, d, *_ = public.handle_post(repo, f"/p/hook/calls/fathom/{secret}", body, {}, "203.0.113.9")
    assert s == 403
    (repo / "agency" / ".env").write_text(f"CALLS_WEBHOOK_SECRET={secret}\n", encoding="utf-8")
    s, d, *_ = public.handle_post(repo, f"/p/hook/calls/fathom/{secret}", body, {}, "203.0.113.9")
    assert s == 403 and b"consent" in d
    crm.set_settings({"recording_consent": True}, by="test")
    s, d, *_ = public.handle_post(repo, "/p/hook/calls/fathom/wrong-secret-0000000000", body, {}, "203.0.113.9")
    assert s == 403
    s, d, *_ = public.handle_post(repo, f"/p/hook/calls/fathom/{secret}", body, {}, "203.0.113.9")
    assert s == 200 and json.loads(d) == {"ok": True, "new": True, "matched": True}
    assert crm.transcripts()[0]["source"] == "fathom"
    s, d, *_ = public.handle_post(repo, f"/p/hook/calls/upload/{secret}", body, {}, "203.0.113.9")
    assert s == 404


# ------------------------------------------------------------------ scorecards, learning and the demo
def test_demo_data_scorecards_learning_and_clear(crm, root):
    real = _lead(crm)
    r = R.demo_data(root, {"action": "seed"}, {"by": "owner"})
    assert r["ok"] and r["leads"] == 25 and 25 <= r["calls"] <= 45
    assert R.demo_data(root, {"action": "seed"}, {"by": "owner"})["already"]
    names = {x["rep"] for x in R.reps_cards(root, {}, {"by": "owner"})["reps"]}
    assert {"Nina Park", "Omar Reyes", "Leela Iyer"} <= names
    card = next(x for x in R.reps_cards(root, {}, {"by": "owner"})["reps"] if x["rep"] == "Leela Iyer")
    assert len(card["focus"]) == 2 and card["focus"][0]["teach"] and card["trend"]
    assert all(m["rep"] != "Leela Iyer" for f in card["focus"] for m in f["learn_from"])
    L = R.learning(root, {}, {"by": "owner"})
    assert L["closed"] == 11 and L["won"] == 6
    assert any(c["note"] and "too few deals" in c["note"] for c in L["criteria"])   # 6 won, 5 lost: the 5-a-side rule holds
    assert L["objections"] and all(o["win_rate"] is not None or o["note"] for o in L["objections"])
    assert all("@" not in m["quote"] for m in L["moments"])
    sug = [p for p in L["playbook"] if p["status"] == "suggested"]
    assert sug
    R.playbook_decide(root, {"id": sug[0]["id"], "status": "approved", "body": "Ask what they compare the fee to."}, {"by": "owner"})
    pb = {p["id"]: p for p in coach.playbook(crm)}
    assert pb[sug[0]["id"]]["status"] == "approved" and pb[sug[0]["id"]]["body"].startswith("Ask what")
    note = R.digest(root, {}, {"by": "owner"})
    assert note["draft"] and "One thing for each person" in note["text"]
    out = R.demo_data(root, {"action": "clear"}, {"by": "owner"})
    assert out["leads"] == 25
    assert [x["id"] for x in crm.leads()] == [real["id"]]
    assert {r["name"] for r in crm.reps()} == {"Asha Rao", "Ravi Sen"} and not crm.settings()["demo"]


def test_learning_says_too_few_deals_on_a_small_book(crm):
    lead = _lead(crm)
    sources.ingest(crm, {"segments": _segs(), "text": "x", "title": "Discovery call", "source": "upload"}, lead_id=lead["id"], rep="Asha Rao")
    crm.update_lead(lead["id"], {"stage": "won"}, by="test")
    L = coach.learning(crm)
    assert L["closed"] == 1 and all(not c["enough"] and "too few deals" in c["note"] for c in L["criteria"])
    assert all(o["win_rate"] is None and o["note"] == "too few closed deals" for o in L["objections"])


def test_rubrics_load_save_and_refuse_bad_ones(crm, root):
    rs = R.rubrics_list(root, {}, {})["rubrics"]
    assert {r["id"] for r in rs} == {"discovery", "closing"} and all(r["builtin"] for r in rs)
    text = next(r["text"] for r in rs if r["id"] == "discovery").replace("weight: 3\n    good: The rep asks about the pain", "weight: 5\n    good: The rep asks about the pain")
    R.rubric_save(root, {"text": text}, {"by": "owner"})
    d = coach.rubrics(crm)["discovery"]
    assert not d["builtin"] and next(c for c in d["criteria"] if c["id"] == "discovery_depth")["weight"] == 5
    assert (crm.dir / "rubrics" / "discovery.yaml").exists()
    for bad in ("id: x\ncriteria: []\n", "id: ok\ncriteria:\n  - id: a1\n    weight: 99\n", "id: ok\ncriteria:\n  - id: a1\n    signals: ['(']\n", ": : :"):
        with pytest.raises(ValueError):
            R.rubric_save(root, {"text": bad}, {"by": "owner"})


def test_follow_up_is_only_ever_a_draft(crm, root):
    lead = _lead(crm)
    r = sources.ingest(crm, {"segments": _segs(), "text": "x", "title": "Discovery call", "source": "upload"}, lead_id=lead["id"], rep="Asha Rao")
    d = R.call_detail(root, {"id": r["transcript"]}, {"by": "owner"})
    assert d["review"]["follow_up"]["draft"] is True
    src = (R.__file__, coach.__file__, sources.__file__, demo.__file__)
    for f in src:
        text = open(f, encoding="utf-8").read()
        assert "smtplib" not in text and "sendmail" not in text and "send_message" not in text, f
