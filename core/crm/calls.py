"""Sales calls: transcripts in, and what was said, pulled out and tagged.

    parse_transcript(content, kind="auto")     Fireflies JSON, WebVTT or SRT captions, or plain text -> {title, text, ...}
    fireflies_transcripts(key, limit, post)    Fireflies' GraphQL API, a read-only query (key in agency/.env)
    import_fireflies(crm, items)               each transcript goes to the lead whose email took part
    analyse(root, transcript, lead, caller)    summary, pains, budget, objections, next step, fit score (0 to 100), tags

The analysis runs on Claude through the owner's plan (core.models.complete, job "sales_calls", which is locked to
Claude on the plan: no API key). With no model reachable (or ECOMOS_AI_OFF=1 in tests) a rule-based reading gives the
same fields, marked method "rules", so the screen never waits on a model.
"""

from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path

SYSTEM = ("You read sales call transcripts for a performance marketing agency that runs ads for D2C brands. You pull out "
          "only what was said. You never invent a number, a name or a promise. You reply with one JSON object and nothing else.")
PROMPT = """Read this call between the agency and a prospect, then reply with JSON only:
{{"summary": "2 to 3 plain sentences: who they are, what they need, where it stands",
  "pains": ["each problem the prospect named, in their words, short"],
  "budget": {{"said": "the exact words about budget or ad spend, or empty", "amount": number or null, "per": "month|once|unknown"}},
  "objections": ["each worry or reason to wait, short"],
  "next_step": "the step both sides agreed, or empty",
  "fit_score": 0 to 100 (how well this prospect fits a D2C ads agency: spend, decision maker, urgency, fit of need),
  "fit_why": "one sentence",
  "tags": ["3 to 8 short lowercase tags, from: meta-ads, google-ads, creative, retention, shopify, woocommerce, cod, rto,
           scaling, new-brand, price-objection, timing-objection, has-agency, decision-maker, needs-approval, budget-ok,
           budget-low, audit-first, urgent, or a short tag of your own"]}}

Known facts about the lead (from the CRM, may be empty): {facts}

Transcript:
{text}"""

PAIN = re.compile(r"\b(struggl\w*|problem\w*|issue\w*|not working|isn'?t working|too high|expensive|dropp\w*|down|stuck|can'?t|"
                  r"hard to|losing|wast\w*|burn\w*|poor|low roas|fatigue|plateau\w*|inconsistent|no idea|frustrat\w*)\b", re.I)
OBJ = re.compile(r"\b(too expensive|costly|out of (our|my) budget|not sure|think about it|need to (check|discuss|talk)|"
                 r"already (have|work with) an? agency|bad experience|lock[- ]?in|long contract|commit\w*|next quarter|"
                 r"later|not now|after (the )?(sale|festive|diwali)|partner has to|co-?founder)\b", re.I)
NEXT = re.compile(r"\b(send (you|over|the)|share (the|a)|proposal|follow up|next (week|call|step)|call (on|again)|"
                  r"audit|sample|tomorrow|monday|tuesday|wednesday|thursday|friday|by end of)\b", re.I)
MONEY = re.compile(r"(?:₹|rs\.?|inr|\$|usd)\s*([\d,]+(?:\.\d+)?)\s*(k|l|lakh|lakhs|lac|cr|crore|m)?|"
                   r"([\d,]+(?:\.\d+)?)\s*(k|l|lakh|lakhs|lac|cr|crore)\b", re.I)
TAG_RULES = [
    ("meta-ads", r"\b(meta|facebook|instagram|fb ads|advantage\+?)\b"), ("google-ads", r"\b(google ads|search ads|pmax|performance max|youtube ads)\b"),
    ("creative", r"\b(creative|ugc|video ads|static|hooks?)\b"), ("retention", r"\b(email|klaviyo|sms|whatsapp|retention|repeat)\b"),
    ("shopify", r"\bshopify\b"), ("woocommerce", r"\bwoo ?commerce\b"), ("cod", r"\b(cod|cash on delivery)\b"),
    ("rto", r"\b(rto|returns?|undelivered)\b"), ("scaling", r"\b(scal\w+|grow\w*|double)\b"), ("new-brand", r"\b(just launched|new brand|launch\w*)\b"),
    ("has-agency", r"\b(current agency|our agency|another agency|freelancer)\b"), ("audit-first", r"\b(audit|sample)\b"),
    ("urgent", r"\b(asap|urgent|this week|right away|immediately)\b"),
]


# ------------------------------------------------------------------ transcripts in
def _clean_lines(lines: list[tuple[str, str]]) -> str:
    out: list[str] = []
    last = None
    for spk, txt in lines:
        txt = re.sub(r"\s+", " ", txt).strip()
        if not txt:
            continue
        if spk and spk == last and out:
            out[-1] += " " + txt
        else:
            out.append(f"{spk}: {txt}" if spk else txt)
            last = spk
    return "\n".join(out)


def parse_vtt(text: str) -> str:
    """WebVTT or SRT captions to 'Speaker: words' lines (cue numbers, times and notes dropped)."""
    lines, skip = [], False
    for raw in str(text or "").replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line:
            skip = False
            continue
        if line.startswith("WEBVTT") or line.startswith("NOTE") or line.startswith("STYLE"):
            skip = line.startswith(("NOTE", "STYLE"))
            continue
        if skip or re.fullmatch(r"\d+", line) or "-->" in line:
            continue
        m = re.match(r"<v(?:\.[^ >]*)?\s+([^>]+)>(.*?)(?:</v>)?$", line)
        if m:
            lines.append((m.group(1).strip(), re.sub(r"<[^>]+>", "", m.group(2))))
            continue
        m = re.match(r"^([A-Z][\w .'-]{0,40}):\s+(.+)$", line)
        lines.append((m.group(1), m.group(2)) if m else ("", re.sub(r"<[^>]+>", "", line)))
    return _clean_lines(lines)


def _fireflies_obj(obj) -> dict | None:
    if isinstance(obj, dict) and "data" in obj:
        d = obj["data"] or {}
        obj = d.get("transcript") or (d.get("transcripts") or [None])[0]
    return obj if isinstance(obj, dict) and (obj.get("sentences") is not None or obj.get("title")) else None


def from_fireflies(t: dict) -> dict:
    sents = t.get("sentences") or []
    text = _clean_lines([(str(s.get("speaker_name") or ""), str(s.get("text") or s.get("raw_text") or "")) for s in sents])
    parts = [p for p in (t.get("participants") or []) if isinstance(p, str)]
    return {"title": str(t.get("title") or "Fireflies call")[:200], "text": text, "source": "fireflies",
            "external_id": f"fireflies:{t['id']}" if t.get("id") else None, "participants": [p.lower() for p in parts if "@" in p],
            "summary": (t.get("summary") or {}).get("overview") if isinstance(t.get("summary"), dict) else None}


def parse_transcript(content, kind: str = "auto", title: str = "") -> dict:
    """{title, text, source, external_id, participants}. kind: auto | fireflies | vtt | text."""
    s = content.decode("utf-8-sig", errors="replace") if isinstance(content, bytes) else str(content or "")
    s = s.lstrip("\ufeff")
    if kind in ("auto", "fireflies") and s.strip()[:1] in ("{", "["):
        try:
            obj = json.loads(s)
        except ValueError:
            obj = None
        t = _fireflies_obj(obj[0] if isinstance(obj, list) and obj else obj)
        if t is not None:
            out = from_fireflies(t)
            if title:
                out["title"] = title
            return out
        if kind == "fireflies":
            raise ValueError("that is not a Fireflies transcript (it needs sentences)")
    if kind == "vtt" or (kind == "auto" and (s.lstrip().startswith("WEBVTT") or re.search(r"\d\d:\d\d:\d\d[.,]\d{3}\s+-->", s))):
        return {"title": title or "Call recording", "text": parse_vtt(s), "source": "vtt", "external_id": None, "participants": []}
    return {"title": title or "Call notes", "text": s.strip(), "source": "text", "external_id": None, "participants": []}


FIREFLIES_QUERY = ("query Recent($limit: Int) { transcripts(limit: $limit) { id title date duration organizer_email participants "
                   "sentences { speaker_name text start_time } summary { overview } } }")


def fireflies_transcripts(key: str, limit: int = 10, post=None, raw: bool = False) -> list[dict]:
    """The latest transcripts from Fireflies (a read-only GraphQL query; it changes nothing there)."""
    if not key:
        raise ValueError("add FIREFLIES_API_KEY to agency/.env first (Fireflies > Integrations > Fireflies API)")
    body = json.dumps({"query": FIREFLIES_QUERY, "variables": {"limit": max(1, min(int(limit), 50))}}).encode()
    if post is not None:
        j = post(body)
    else:
        req = urllib.request.Request("https://api.fireflies.ai/graphql", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            j = json.loads(r.read(20_000_000))
    if j.get("errors"):
        raise ValueError("Fireflies said: " + str((j["errors"][0] or {}).get("message") or "error")[:200])
    items = (j.get("data") or {}).get("transcripts") or []
    return [t for t in items if isinstance(t, dict)] if raw else [from_fireflies(t) for t in items]


def import_fireflies(crm, items: list[dict], by: str = "owner") -> dict:
    """Each transcript joins the lead one of its participants is (by email). Unmatched ones are listed, not added."""
    res = {"added": 0, "already": 0, "unmatched": []}
    for t in items:
        lead_id = next((crm.find_match(p) for p in t.get("participants") or [] if crm.find_match(p)), None)
        if not lead_id:
            res["unmatched"].append(t.get("title"))
            continue
        r = crm.add_transcript(lead_id, t["text"], "fireflies", t.get("title") or "", external_id=t.get("external_id"), by=by)
        res["added" if r["new"] else "already"] += 1
    return res


# ------------------------------------------------------------------ the analysis
def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip() for p in parts if len(p.strip()) > 8]


def _strip_speaker(s: str) -> str:
    return re.sub(r"^[A-Z][\w .'-]{0,40}:\s+", "", s).strip()


def _amount(m) -> float | None:
    num = (m.group(1) or m.group(3) or "").replace(",", "")
    unit = (m.group(2) or m.group(4) or "").lower()
    try:
        v = float(num)
    except ValueError:
        return None
    mult = {"k": 1e3, "l": 1e5, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "cr": 1e7, "crore": 1e7, "m": 1e6}.get(unit, 1)
    return v * mult


def rules_analysis(text: str, lead: dict | None = None) -> dict:
    """The same fields as the model gives, from keyword rules. Used when no model is reachable."""
    sents = _sentences(text)
    pains = [_strip_speaker(s)[:160] for s in sents if PAIN.search(s)][:5]
    objections = [_strip_speaker(s)[:160] for s in sents if OBJ.search(s)][:5]
    nexts = [_strip_speaker(s)[:200] for s in sents if NEXT.search(s)]
    budget = {"said": "", "amount": None, "per": "unknown"}
    for s in sents:
        if re.search(r"budget|spend|spending|retainer|per month|a month|monthly|/month|pm\b", s, re.I):
            m = MONEY.search(s)
            if m:
                budget = {"said": _strip_speaker(s)[:200], "amount": _amount(m),
                          "per": "month" if re.search(r"month|monthly|/mo|pm\b", s, re.I) else "unknown"}
                break
    low = text.lower()
    tags = [t for t, rx in TAG_RULES if re.search(rx, low)]
    if budget["amount"]:
        tags.append("budget-ok")
    if any(re.search(r"expensive|costly|budget", o, re.I) for o in objections):
        tags.append("price-objection")
    if any(re.search(r"later|next quarter|not now|after", o, re.I) for o in objections):
        tags.append("timing-objection")
    if re.search(r"\b(i decide|my call|i own|i'm the founder|i am the founder|my brand|our brand)\b", low):
        tags.append("decision-maker")
    tags = list(dict.fromkeys(tags))[:8]
    score = 50 + (15 if budget["amount"] else 0) + (10 if "meta-ads" in tags or "google-ads" in tags else 0) \
        + (10 if "decision-maker" in tags else 0) + (10 if nexts else 0) - min(30, 10 * len(objections))
    score = max(5, min(95, score))
    who = (lead or {}).get("brand_name") or "The prospect"
    bits = [f"{who} talked about {len(pains)} problem{'s' if len(pains) != 1 else ''}" + (f", mainly: {pains[0]}" if pains else ".")]
    if budget["said"]:
        bits.append(f"On budget: {budget['said']}")
    bits.append(f"Next: {nexts[-1]}" if nexts else "No next step was agreed.")
    summary = " ".join(b if b.endswith(".") else b + "." for b in bits)
    return {"summary": summary[:600], "pains": pains, "budget": budget, "objections": objections,
            "next_step": nexts[-1] if nexts else "", "fit_score": score,
            "fit_why": "Worked out from keyword rules (no model was reachable): budget named, ads spend, decision maker, a next step, minus objections.",
            "tags": tags, "method": "rules"}


def _coerce(d: dict) -> dict:
    lst = lambda v: [str(x).strip()[:200] for x in (v if isinstance(v, list) else []) if str(x).strip()][:8]
    b = d.get("budget") if isinstance(d.get("budget"), dict) else {}
    amt = b.get("amount")
    try:
        amt = float(amt) if amt not in (None, "") else None
    except (TypeError, ValueError):
        amt = None
    try:
        fit = int(round(float(d.get("fit_score"))))
    except (TypeError, ValueError):
        fit = 50
    tags = [re.sub(r"[^a-z0-9-]+", "-", str(t).lower()).strip("-")[:40] for t in (d.get("tags") or []) if str(t).strip()]
    return {"summary": str(d.get("summary") or "")[:800], "pains": lst(d.get("pains")), "objections": lst(d.get("objections")),
            "budget": {"said": str(b.get("said") or "")[:300], "amount": amt, "per": str(b.get("per") or "unknown")[:10]},
            "next_step": str(d.get("next_step") or "")[:300], "fit_score": max(0, min(100, fit)),
            "fit_why": str(d.get("fit_why") or "")[:300], "tags": list(dict.fromkeys(t for t in tags if t))[:8]}


def analyse(root: Path | None, text: str, lead: dict | None = None, caller=None) -> dict:
    """Claude on the plan when it is reachable (or `caller(system, prompt)` in tests); else the rule-based reading."""
    facts = {k: (lead or {}).get(k) for k in ("brand_name", "category", "service", "deal_value", "currency", "website") if (lead or {}).get(k)}
    prompt = PROMPT.format(facts=json.dumps(facts, ensure_ascii=False) or "{}", text=str(text)[:60000])
    reply, model, err = "", "", None
    if caller is not None:
        try:
            reply, model = str(caller(SYSTEM, prompt) or ""), "injected"
        except Exception as e:
            err = str(e)[:200]
    else:
        from core.engine.ai_writer import ai_on
        if ai_on() and root is not None:
            from core import models
            r = models.complete(root, "sales_calls", SYSTEM, prompt, max_tokens=1500, timeout=180)
            reply, model, err = (r.get("text") or "") if r.get("ok") else "", str(r.get("model") or ""), r.get("error")
        else:
            err = "AI is off on this computer"
    if reply:
        from core.engine.ai_writer import parse_json
        d = parse_json(reply)
        if isinstance(d, dict) and d.get("summary"):
            return {**_coerce(d), "method": "claude", "model": model}
        err = "the model's reply was not the JSON asked for"
    out = rules_analysis(text, lead)
    out["note"] = f"Rule-based reading: {err}" if err else "Rule-based reading"
    return out
