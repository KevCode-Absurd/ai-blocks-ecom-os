"""Sales coaching: score each call against a rubric, show each rep what to work on, and turn winning calls into the
company's playbook.

    rubrics(crm)                 the rubrics: core/crm/rubrics/*.yaml, replaced or added to by agency/crm/rubrics/*.yaml
    metrics(segments, rep)       numbers that need no AI: talk share per speaker, longest monologue, questions, filler words,
                                 next step (and whether it has a date), price and competitor mentions
    review(crm, tid, use_ai)     one call: a score per criterion with a quote and a time, what went well and wrong, missed
                                 moments, objections and how they were handled, buying signals, risks, next steps, a
                                 follow-up email DRAFT (never sent) and a stage move the owner confirms. Claude on the
                                 owner's plan scores it when asked (job "sales_calls", never an API key); the rules always
                                 give a first reading so nothing waits on a model.
    scorecards(crm, scope)       per rep: trend, criteria against the team, win rate by call score, talk share, the two
                                 things to coach first, and moments from teammates to learn from
    learning(crm)                winning moments, objections ranked with win rate, which criteria go with winning (with the
                                 sample size, and "too few deals" when it is), playbook suggestions, the weekly digest
    redact(text)                 emails and phone numbers out, for clips shared beyond the rep and managers

Scores: each criterion 1 to 5 (5 = what "good" says). A score above 1 needs a quote from the call; with no quote the
criterion stays at 1. The call score is the weighted average, out of 100.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

from core.crm.store import CRM, new_id, now

RUBRIC_DIR = Path(__file__).with_name("rubrics")
METRICS = ("talk_ratio", "questions", "next_step")
MIN_DEALS = 5          # fewer closed deals than this on either side: say "too few deals"
FILLER = re.compile(r"\b(um+|uh+|erm|you know|basically|actually|sort of|kind of|i mean|literally)\b", re.I)
QWORD = re.compile(r"^(what|how|why|when|who|where|which|can you|could you|would you|do you|does|did|is|are|have you|tell me|walk me)\b", re.I)
NEXT_RX = re.compile(r"\b(send|share|book|schedule|set up|call you|speak (on|again)|meet|follow[- ]up|proposal|audit|agreement|next step|"
                     r"calendar invite|invite)\b", re.I)
DATE_RX = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|today|next week|this week|"
                     r"\d{1,2}(st|nd|rd|th)\b|\d{1,2}(:\d{2})?\s?(am|pm)|end of (the )?(day|week)|by (mon|tue|wed|thu|fri)\w*|"
                     r"january|february|march|april|june|july|august|september|october|november|december|"
                     r"(jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\b\.?\s?\d)", re.I)
PRICE_RX = re.compile(r"(₹|\brs\.?\s?\d|\$\s?\d|\blakh|\bprice|\bpricing|\bfee\b|\bfees\b|\bretainer|\bper month\b|\bcost\b)", re.I)
COMPETE_RX = r"\b(other agency|another agency|current agency|our agency|freelancer|in-?house team|tried an agency)\b"
SIGNAL_RX = re.compile(r"(when can (we|you) start|send (me|us|over) the (proposal|agreement|contract)|how soon|what'?s the next step|"
                       r"what is the next step|sounds good|let'?s do (it|this)|makes sense|how does onboarding|what do you need from us|"
                       r"can we start|we'?re in|happy to go ahead|send (it|the (proposal|agreement|contract)) over|that works|go ahead)", re.I)
OBJECTIONS = [
    ("price", "It costs too much", r"\b(too )?(expensive|costly|pricey)\b|out of (our|my) budget|can'?t afford|cheaper|lower (the )?(fee|price)",
     "Ask what they compare the price to, then tie the fee to the money they said they are losing."),
    ("timing", "Not the right time", r"\bnext (quarter|month|year)\b|\blater\b|not now|after (the )?(sale|festive|diwali|launch)|busy right now",
     "Ask what has to happen first, and book a date to speak again."),
    ("agency", "Already have someone", r"already (have|work with) (an? )?(agency|freelancer)|in-?house|our (current )?agency|another agency",
     "Ask what works and what does not with them now, and why they took this call."),
    ("trust", "Burned before", r"bad experience|burn(ed|t) before|tried (an agency|this) before|didn'?t work|did not work|got nothing",
     "Ask what went wrong last time, then show how this would be different with a number or a case."),
    ("contract", "Worried about the contract", r"lock[- ]?in|long contract|commit(ment)?|notice period|minimum term",
     "Ask what term would feel safe, and explain the exit terms plainly."),
    ("approval", "Someone else decides", r"co-?founder|my partner|need to (check|discuss|talk)|run it by|board|investor",
     "Ask to bring that person to the next call, and what they will care about."),
]
PAIN_RX = re.compile(r"\b(struggl\w*|problem\w*|not working|isn'?t working|too high|dropp\w*|stuck|losing|wast\w*|burn\w*|poor|"
                     r"fatigue|plateau\w*|inconsistent|frustrat\w*|going down|falling)\b", re.I)
MONEY_RX = re.compile(r"(₹\s?[\d,.]+|\b[\d,.]+\s?(lakh|lakhs|l|k|cr|crore)\b|\b\d+(\.\d+)?\s?(x|%)|roas (is|of|around|about) [\d.]+)", re.I)
MISS = [
    (PAIN_RX, "Ask what it costs them each month and how long it has been going on."),
    (MONEY_RX, "Ask how that number compares to where they want it, and what closing the gap is worth."),
    (re.compile(COMPETE_RX, re.I), "Ask what works and what does not with them, and why they are looking now."),
]


# ------------------------------------------------------------------ rubrics
def _check_rubric(d: dict, src: str) -> dict:
    if not isinstance(d, dict) or not re.fullmatch(r"[a-z0-9_-]{2,40}", str(d.get("id") or "")):
        raise ValueError(f"{src}: a rubric needs an id (letters, numbers, - and _)")
    crit = d.get("criteria")
    if not isinstance(crit, list) or not crit:
        raise ValueError(f"{src}: a rubric needs criteria")
    out = []
    for c in crit:
        if not isinstance(c, dict) or not re.fullmatch(r"[a-z0-9_]{2,40}", str(c.get("id") or "")):
            raise ValueError(f"{src}: each criterion needs an id")
        w = float(c.get("weight", 1))
        if not 0 < w <= 10:
            raise ValueError(f"{src}: weight for {c['id']} must be between 0 and 10")
        if c.get("metric") and c["metric"] not in METRICS:
            raise ValueError(f"{src}: metric for {c['id']} is one of {', '.join(METRICS)}")
        sig = [str(x) for x in c.get("signals") or []]
        for x in sig:
            try:
                re.compile(x)
            except re.error as e:
                raise ValueError(f"{src}: signal {x!r} for {c['id']} is not a valid pattern") from e
        if c.get("applies_if") not in (None, "objection"):
            raise ValueError(f"{src}: applies_if for {c['id']} can only be objection")
        out.append({"id": c["id"], "title": str(c.get("title") or c["id"]), "weight": w, "good": str(c.get("good") or ""),
                    "signals": sig, "metric": c.get("metric"), "who": c.get("who") if c.get("who") in ("rep", "prospect") else "rep",
                    "applies_if": c.get("applies_if")})
    return {"id": d["id"], "title": str(d.get("title") or d["id"]), "kind": str(d.get("kind") or d["id"]), "criteria": out}


def rubrics(crm: CRM) -> dict[str, dict]:
    out = {}
    for folder, builtin in ((RUBRIC_DIR, True), (crm.dir / "rubrics", False)):
        for p in sorted(folder.glob("*.yaml")) if folder.is_dir() else []:
            try:
                r = _check_rubric(yaml.safe_load(p.read_text(encoding="utf-8")) or {}, p.name)
            except (ValueError, yaml.YAMLError):
                continue
            out[r["id"]] = {**r, "builtin": builtin, "file": p.name}
    return out


def rubric_text(crm: CRM, rid: str) -> str:
    for folder in (crm.dir / "rubrics", RUBRIC_DIR):
        p = folder / f"{rid}.yaml"
        if p.exists():
            return p.read_text(encoding="utf-8")
    raise KeyError(f"no rubric {rid}")


def save_rubric(crm: CRM, text: str, by: str = "owner") -> dict:
    try:
        d = yaml.safe_load(text or "") or {}
    except yaml.YAMLError as e:
        raise ValueError("that is not valid YAML") from e
    r = _check_rubric(d, "rubric")
    folder = crm.dir / "rubrics"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{r['id']}.yaml").write_text(text, encoding="utf-8")
    with crm.db() as con:
        crm.log(con, by, "rubric", r["id"], "save", {"criteria": len(r["criteria"])})
    return r


def pick_rubric(crm: CRM, t: dict, lead: dict | None) -> str:
    rs = rubrics(crm)
    title = str(t.get("title") or "").lower()
    late = (lead or {}).get("stage") in ("proposal", "negotiation") or re.search(r"clos|proposal|pricing|negotiat|contract|agreement", title)
    want = "closing" if late else "discovery"
    return want if want in rs else next(iter(rs), "discovery")


# ------------------------------------------------------------------ who is the rep in the room
def rep_speaker(segs: list[dict], rep: str | None, lead: dict | None, reps: list[dict] | None = None) -> str:
    speakers = defaultdict(int)
    for g in segs:
        speakers[g.get("s") or ""] += len(g["x"].split())
    names = [s for s in speakers if s]
    if not names:
        return ""
    if rep:
        first = rep.split(" ")[0].lower()
        for s in names:
            if s.lower().split(" ")[0] == first:
                return s
    for r in reps or []:
        first = r["name"].split(" ")[0].lower()
        for s in names:
            if s.lower().split(" ")[0] == first:
                return s
    contact = ((lead or {}).get("contact_name") or "").split(" ")[0].lower()
    others = [s for s in names if not contact or s.lower().split(" ")[0] != contact]
    return others[0] if others else names[0]


def _cut(x: str, n: int) -> str:
    """Shorten a line for display at a word break, with "..." when cut."""
    x = x or ""
    if len(x) <= n:
        return x
    cut = x[:n].rsplit(" ", 1)[0].rstrip(",;:- ")
    return (cut or x[:n]) + "..."


def _around(x: str, rxs: list, n: int) -> str:
    """A display quote from a long line that starts at the first sentence that shows the point, so the part that
    matters is not cut off. Short lines come back whole."""
    x = x or ""
    if len(x) <= n:
        return x
    sents = _sentences(x)
    for k, s in enumerate(sents):
        if any(r.search(s) for r in rxs):
            return ("..." if k else "") + _cut(" ".join(sents[k:]), n)
    return _cut(x, n)


def _sentences(x: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.?!])\s+", x) if s.strip()]


def _is_q(sent: str) -> bool:
    # A "?" counts. A sentence that ends in "." or "!" does not, even if it starts with "what". The question words are
    # only for transcripts that drop punctuation.
    if sent.endswith("?"):
        return True
    return not sent.endswith((".", "!")) and bool(QWORD.match(sent))


# ------------------------------------------------------------------ numbers that need no AI
def metrics(segs: list[dict], rep: str, competitors: list[str] | None = None) -> dict:
    words, turns = defaultdict(int), defaultdict(int)
    for g in segs:
        words[g.get("s") or "?"] += len(g["x"].split())
        turns[g.get("s") or "?"] += 1
    total = sum(words.values()) or 1
    speakers = [{"name": s, "words": n, "share": round(100 * n / total, 1), "turns": turns[s]} for s, n in sorted(words.items(), key=lambda x: -x[1])]
    rep_segs = [(i, g) for i, g in enumerate(segs) if g.get("s") == rep]
    rep_words = sum(len(g["x"].split()) for _, g in rep_segs) or 0
    # longest stretch the rep talks: by time when the lines have times, else 150 words a minute
    longest, at = 0.0, None
    for i, g in rep_segs:
        nxt = segs[i + 1]["t"] if i + 1 < len(segs) and isinstance(segs[i + 1].get("t"), (int, float)) else None
        dur = (nxt - g["t"]) if isinstance(g.get("t"), (int, float)) and nxt is not None and nxt > g["t"] else len(g["x"].split()) / 2.5
        if dur > longest:
            longest, at = dur, i
    qs = [(i, s) for i, g in rep_segs for s in _sentences(g["x"]) if _is_q(s)]
    pq = sum(1 for g in segs if g.get("s") != rep for s in _sentences(g["x"]) if _is_q(s))
    fillers = sum(len(FILLER.findall(g["x"])) for _, g in rep_segs)
    ns = None
    tail = int(len(segs) * 0.5)
    for i in range(len(segs) - 1, -1, -1):
        if i < tail and ns is not None:
            break  # a next step is agreed near the end; an earlier line with a day in it is not one
        g = segs[i]
        if NEXT_RX.search(g["x"]):
            cand = {"i": i, "t": g.get("t"), "quote": _around(g["x"], [NEXT_RX], 220), "has_date": bool(DATE_RX.search(g["x"])) or
                    any(DATE_RX.search(segs[j]["x"]) for j in range(i + 1, min(i + 3, len(segs))))}
            if ns is None or (cand["has_date"] and not ns["has_date"]):
                ns = cand
            if ns["has_date"] and i >= tail:
                break
    comp_rx = re.compile(COMPETE_RX + ("|" + "|".join(re.escape(c) for c in competitors) if competitors else ""), re.I)
    price = [{"i": i, "t": g.get("t"), "s": g.get("s"), "quote": _cut(g["x"], 160)} for i, g in enumerate(segs) if PRICE_RX.search(g["x"])][:12]
    comp = [{"i": i, "t": g.get("t"), "s": g.get("s"), "quote": _cut(g["x"], 160)} for i, g in enumerate(segs) if comp_rx.search(g["x"])][:12]
    ts = [g["t"] for g in segs if isinstance(g.get("t"), (int, float))]
    return {"speakers": speakers, "rep": rep, "rep_share": round(100 * rep_words / total, 1) if rep else None,
            "longest_monologue_s": round(longest), "longest_at": at, "questions": len(qs), "question_at": [i for i, _ in qs][:40],
            "prospect_questions": pq, "fillers": fillers, "fillers_per_100": round(100 * fillers / rep_words, 1) if rep_words else 0,
            "next_step": ns or {"i": None, "t": None, "quote": "", "has_date": False}, "price": price, "competitors": comp,
            "duration_s": max(ts) if ts else None, "words": total}


# ------------------------------------------------------------------ the rules reading
def _metric_score(c: dict, m: dict, segs: list[dict]) -> tuple[int, dict | None, str]:
    if c["metric"] == "talk_ratio":
        sh = m.get("rep_share")
        if sh is None:
            return 1, None, "No rep found among the speakers."
        sc = 5 if 30 <= sh <= 50 else 4 if 50 < sh <= 58 else 3 if (58 < sh <= 65 or 20 <= sh < 30) else 2 if sh <= 75 else 1
        at = m.get("longest_at")
        ev = {"i": at, "t": segs[at].get("t") if at is not None else None, "quote": _cut(segs[at]["x"], 200)} if at is not None else None
        return sc, ev, f"The rep talked {sh:.0f}% of the time (aim for under 50%). Longest stretch {m['longest_monologue_s']} seconds."
    if c["metric"] == "questions":
        q = m["questions"]
        sc = 5 if q >= 10 else 4 if q >= 7 else 3 if q >= 4 else 2 if q >= 1 else 1
        first = m["question_at"][0] if m["question_at"] else None
        ev = {"i": first, "t": segs[first].get("t"), "quote": _cut(segs[first]["x"], 200)} if first is not None else None
        return sc, ev, f"The rep asked {q} questions."
    ns = m["next_step"]
    if ns.get("i") is None:
        return 1, None, "No next step was said."
    ev = {"i": ns["i"], "t": ns["t"], "quote": ns["quote"]}
    return (5, ev, "A next step with a date.") if ns["has_date"] else (3, ev, "A next step, but no date or time was set.")


def rules_criteria(rubric: dict, segs: list[dict], rep: str, m: dict) -> list[dict]:
    out = []
    raised = bool(objections_in(segs, rep))
    for c in rubric["criteria"]:
        if c.get("applies_if") == "objection" and not raised:
            out.append({"id": c["id"], "title": c["title"], "weight": c["weight"], "score": None, "quote": "", "i": None, "t": None,
                        "why": "No objection came up, so this does not count.", "good": c["good"], "na": True})
            continue
        if c["metric"]:
            sc, ev, why = _metric_score(c, m, segs)
        else:
            rx = [re.compile(x, re.I) for x in c["signals"]]
            hits = [(i, g) for i, g in enumerate(segs) if (g.get("s") == rep if c["who"] == "rep" else g.get("s") != rep)
                    and any(r.search(g["x"]) for r in rx)]
            n = len(hits)
            sc = 1 if n == 0 else 3 if n == 1 else 4 if n <= 3 else 5
            ev = {"i": hits[0][0], "t": hits[0][1].get("t"), "quote": _around(hits[0][1]["x"], rx, 220)} if hits else None
            why = f"{n} {'moment that shows' if n == 1 else 'moments that show'} it." if n else "Nothing in the call shows this."
        if ev is None and sc > 1 and not c["metric"]:
            sc = 1
        out.append({"id": c["id"], "title": c["title"], "weight": c["weight"], "score": sc, "quote": (ev or {}).get("quote", ""),
                    "i": (ev or {}).get("i"), "t": (ev or {}).get("t"), "why": why, "good": c["good"]})
    return out


def score_of(criteria: list[dict]) -> float:
    """The weighted average out of 100. A criterion that does not apply to this call (score None) does not count."""
    on = [c for c in criteria if c.get("score") is not None]
    w = sum(c["weight"] for c in on) or 1
    return round(100 * sum(c["weight"] * c["score"] for c in on) / (5 * w), 1)


def _next_rep(segs, i, rep):
    for j in range(i + 1, min(i + 4, len(segs))):
        if segs[j].get("s") == rep:
            return j
    return None


def objections_in(segs: list[dict], rep: str) -> list[dict]:
    out = []
    for i, g in enumerate(segs):
        if g.get("s") == rep:
            continue
        for cat, label, rx, ask in OBJECTIONS:
            if re.search(rx, g["x"], re.I):
                j = _next_rep(segs, i, rep)
                ans = segs[j]["x"] if j is not None else ""
                asked = any(_is_q(s) for s in _sentences(ans))
                proof = bool(re.search(r"\d|brands?|case|example|client|last (month|year)", ans, re.I))
                handled = "good" if j is not None and asked and (proof or len(ans.split()) >= 25) else "weak" if j is not None and len(ans.split()) >= 8 else "missed"
                out.append({"category": cat, "label": label, "i": i, "t": g.get("t"), "quote": _cut(g["x"], 220), "handled": handled,
                            "answer": ans[:300], "answer_i": j, "better": ask})
                break
    return out[:12]


def missed_moments(segs: list[dict], rep: str) -> list[dict]:
    out, seen = [], set()
    for i, g in enumerate(segs):
        if g.get("s") == rep or not g.get("s"):
            continue
        for rx, ask in MISS:
            if rx.search(g["x"]) and ask not in seen:
                j = _next_rep(segs, i, rep)
                follow = segs[j]["x"] if j is not None else ""
                if j is None or not any(_is_q(s) for s in _sentences(follow)):
                    out.append({"i": i, "t": g.get("t"), "they_said": _cut(g["x"], 200), "should_ask": ask})
                    seen.add(ask)
                break
    return out[:6]


def rules_review(rubric: dict, segs: list[dict], rep: str, m: dict, lead: dict | None, rep_name: str | None) -> dict:
    crit = rules_criteria(rubric, segs, rep, m)
    objs = objections_in(segs, rep)
    good = sorted([c for c in crit if (c["score"] or 0) >= 4], key=lambda c: -c["weight"] * c["score"])
    bad = sorted([c for c in crit if c["score"] is not None and c["score"] <= 2], key=lambda c: -c["weight"] * (5 - c["score"]))
    signals = [{"i": i, "t": g.get("t"), "quote": _around(g["x"], [SIGNAL_RX], 200)} for i, g in enumerate(segs) if g.get("s") != rep and SIGNAL_RX.search(g["x"])][:6]
    by = {c["id"]: c for c in crit}
    risks = []
    if (by.get("decision", {}).get("score") or 5) <= 2:
        risks.append("We do not know who decides.")
    if (by.get("budget", {}).get("score") or 5) <= 2:
        risks.append("No budget number yet.")
    if m["competitors"]:
        risks.append("They use or are talking to someone else.")
    if not m["next_step"].get("has_date"):
        risks.append("No next step with a date.")
    if (m.get("rep_share") or 0) > 65:
        risks.append("The rep did most of the talking.")
    if any(o["handled"] == "missed" for o in objs):
        risks.append("An objection was left open.")
    nexts = [m["next_step"]["quote"]] if m["next_step"].get("quote") else []
    return {"criteria": crit, "score": score_of(crit), "summary": "",
            "went_well": [f"{c['title']}: {c['why']}" for c in good[:4]],
            "went_wrong": [f"{c['title']}: {c['why']}" for c in bad[:4]],
            "missed": missed_moments(segs, rep), "objections": objs, "buying_signals": signals, "risks": risks, "next_steps": nexts,
            "follow_up": follow_up(lead, segs, rep, m, rep_name), "suggested_stage": suggest_stage(rubric, lead, m, signals)}


LEAD_IN = re.compile(r"^(so|and|well|yeah|honestly),?\s+", re.I)


def follow_up(lead: dict | None, segs: list[dict], rep: str, m: dict, rep_name: str | None) -> dict:
    """A draft only: the owner reads it, edits it and sends it from their own email. Nothing here sends."""
    lead = lead or {}
    first = (lead.get("contact_name") or "").split(" ")[0] or "there"
    pains = [g["x"] for g in segs if g.get("s") != rep and PAIN_RX.search(g["x"])][:3]
    lines = [f"Hi {first},", "", f"Thanks for your time today. Here is what I took away for {lead.get('brand_name') or 'your brand'}:"]
    lines += ["- " + LEAD_IN.sub("", p[:160]) for p in pains] or ["- (add the main points you heard)"]
    ns = m["next_step"].get("quote")
    lines += ["", "Next step: " + (ns[:200] if ns else "(add the next step and a date)"), "", rep_name or "(your name)"]
    return {"subject": f"Next steps for {lead.get('brand_name') or 'you'}", "body": "\n".join(lines), "draft": True}


def suggest_stage(rubric: dict, lead: dict | None, m: dict, signals: list) -> dict | None:
    st = (lead or {}).get("stage")
    q = (m["next_step"].get("quote") or "").lower()
    if st in ("new", "booked"):
        to = "audit" if re.search(r"audit|sample", q) else "discovery"
        return {"to": to, "why": "The call happened" + (" and an audit was agreed." if to == "audit" else ".")}
    if st in ("discovery", "audit") and re.search(r"proposal", q):
        return {"to": "proposal", "why": "A proposal was agreed. It moves by itself when you make its signing link."}
    if rubric["kind"] == "closing" and st in ("proposal",) and signals:
        return {"to": "negotiation", "why": "Buying signals on a closing call."}
    return None


# ------------------------------------------------------------------ Claude on the plan
SYSTEM = ("You coach salespeople at a performance marketing agency that runs ads for D2C brands. You score one sales call "
          "against a rubric. Every score must rest on an exact quote from the transcript. You never invent words that were "
          "not said. Reply with one JSON object and nothing else.")
PROMPT = """Score this sales call. The salesperson is "{rep}". Lines are numbered: [line] (time) Speaker: words.

Rubric "{title}". For each criterion give a score from 1 to 5 (5 = the "good" description), the line number and an
exact quote (copied word for word, under 25 words) that shows it, and one short sentence why. If nothing in the call
shows it, score 1 with an empty quote.
{criteria}

Reply with JSON only:
{{"criteria": [{{"id": "...", "score": 1-5, "line": number or null, "quote": "...", "why": "..."}}],
  "summary": "2 plain sentences on how the call went",
  "went_well": ["short points"], "went_wrong": ["short points"],
  "missed": [{{"line": number, "they_said": "exact words", "should_ask": "the question the rep should have asked"}}],
  "objections": [{{"line": number, "quote": "exact words", "category": "price|timing|agency|trust|contract|approval|other",
                  "handled": "good|weak|missed", "better": "what would have worked better"}}],
  "buying_signals": [{{"line": number, "quote": "exact words"}}], "risks": ["short points"], "next_steps": ["short points"],
  "follow_up": {{"subject": "...", "body": "a short, plain follow-up email from the rep, from what was said only"}},
  "suggested_stage": {{"to": "new|booked|discovery|audit|proposal|negotiation|won|lost|nurture" or null, "why": "..."}}}}

What we know about the lead (from the CRM): {facts}

Transcript:
{lines}"""


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", re.sub(r"\s+", " ", str(s or "").lower())).strip()


def _find(segs: list[dict], quote: str, hint) -> int | None:
    q = _norm(quote)
    if len(q) < 6:
        return None
    if isinstance(hint, int) and 0 <= hint < len(segs) and q in _norm(segs[hint]["x"]):
        return hint
    for i, g in enumerate(segs):
        if q in _norm(g["x"]):
            return i
    return None


def ai_review(root, rubric: dict, segs: list[dict], rep: str, lead: dict | None, caller=None) -> dict | None:
    """Claude scores the call (on the plan) or None when no model is reachable. Quotes are checked against the
    transcript: a quote that is not there caps that criterion at 2."""
    lines = "\n".join(f"[{i}] ({_clock(g.get('t'))}) {g.get('s') or '?'}: {g['x']}" for i, g in enumerate(segs))[:70000]
    crit = "\n".join(f"- {c['id']} ({c['title']}, weight {c['weight']:g}): {c['good']}" for c in rubric["criteria"])
    facts = {k: (lead or {}).get(k) for k in ("brand_name", "stage", "category", "service", "deal_value") if (lead or {}).get(k)}
    prompt = PROMPT.format(rep=rep or "the agency", title=rubric["title"], criteria=crit, facts=json.dumps(facts, ensure_ascii=False), lines=lines)
    reply, model = "", ""
    if caller is not None:
        reply, model = str(caller(SYSTEM, prompt) or ""), "injected"
    else:
        from core.engine.ai_writer import ai_on  # noqa: PLC0415
        if not ai_on() or root is None:
            return None
        from core import models  # noqa: PLC0415
        r = models.complete(root, "sales_calls", SYSTEM, prompt, max_tokens=4000, timeout=300)
        if not r.get("ok"):
            return None
        reply, model = r.get("text") or "", str(r.get("model") or "")
    from core.engine.ai_writer import parse_json  # noqa: PLC0415
    d = parse_json(reply)
    if not isinstance(d, dict) or not isinstance(d.get("criteria"), list):
        return None
    got = {str(c.get("id")): c for c in d["criteria"] if isinstance(c, dict)}
    raised = bool(objections_in(segs, rep)) or bool(d.get("objections"))
    out = []
    for c in rubric["criteria"]:
        a = got.get(c["id"]) or {}
        if c.get("applies_if") == "objection" and not raised:
            out.append({"id": c["id"], "title": c["title"], "weight": c["weight"], "score": None, "quote": "", "i": None, "t": None,
                        "why": "No objection came up, so this does not count.", "good": c["good"], "na": True})
            continue
        try:
            sc = max(1, min(5, int(round(float(a.get("score") or 1)))))
        except (TypeError, ValueError):
            sc = 1
        q = str(a.get("quote") or "")[:300]
        i = _find(segs, q, a.get("line")) if q else None
        why = str(a.get("why") or "")[:300]
        if sc > 1 and i is None:
            sc, why = min(sc, 2), (why + " (The quote was not found in the transcript, so the score is capped.)").strip()
        out.append({"id": c["id"], "title": c["title"], "weight": c["weight"], "score": sc, "quote": segs[i]["x"][:220] if i is not None else "",
                    "i": i, "t": segs[i].get("t") if i is not None else None, "why": why, "good": c["good"]})

    def lined(items, keys):
        res = []
        for x in items if isinstance(items, list) else []:
            if not isinstance(x, dict):
                continue
            q = str(x.get("quote") or x.get("they_said") or "")
            i = _find(segs, q, x.get("line"))
            if i is None:
                continue
            res.append({**{k: str(x.get(k) or "")[:300] for k in keys}, "i": i, "t": segs[i].get("t")})
        return res[:10]
    strs = lambda v: [str(x)[:240] for x in v if isinstance(x, (str, int, float))][:8] if isinstance(v, list) else []  # noqa: E731
    fu = d.get("follow_up") if isinstance(d.get("follow_up"), dict) else {}
    ss = d.get("suggested_stage") if isinstance(d.get("suggested_stage"), dict) else {}
    from core.crm.store import STAGE_IDS  # noqa: PLC0415
    return {"criteria": out, "score": score_of(out), "summary": str(d.get("summary") or "")[:800],
            "went_well": strs(d.get("went_well")), "went_wrong": strs(d.get("went_wrong")),
            "missed": lined(d.get("missed"), ("they_said", "should_ask")),
            "objections": [{**o, "label": dict((c, lb) for c, lb, _, _ in OBJECTIONS).get(o.get("category"), "Other"),
                            "handled": o["handled"] if o.get("handled") in ("good", "weak", "missed") else "weak"}
                           for o in lined(d.get("objections"), ("quote", "category", "handled", "better"))],
            "buying_signals": lined(d.get("buying_signals"), ("quote",)), "risks": strs(d.get("risks")), "next_steps": strs(d.get("next_steps")),
            "follow_up": {"subject": str(fu.get("subject") or "")[:150], "body": str(fu.get("body") or "")[:3000], "draft": True} if fu.get("body") else None,
            "suggested_stage": {"to": ss["to"], "why": str(ss.get("why") or "")[:200]} if ss.get("to") in STAGE_IDS else None,
            "model": model}


def _clock(t) -> str:
    if not isinstance(t, (int, float)):
        return "--:--"
    t = int(t)
    return f"{t // 60}:{t % 60:02d}"


# ------------------------------------------------------------------ one call
def segments_of(t: dict) -> list[dict]:
    if t.get("segments"):
        return t["segments"]
    from core.crm.sources import _plain  # noqa: PLC0415
    return _plain(t.get("text") or "")


def review(crm: CRM, tid: str, use_ai: bool = False, by: str = "owner", root=None, rubric_id: str | None = None, caller=None) -> dict:
    t = crm.transcript(tid)
    lead = crm.get(t["lead_id"])
    segs = segments_of(t)
    if not segs:
        raise ValueError("this transcript has no lines to score")
    rs = rubrics(crm)
    rid = rubric_id if rubric_id in rs else pick_rubric(crm, t, lead)
    rub = rs[rid]
    rep = rep_speaker(segs, t.get("rep"), lead, crm.reps())
    m = metrics(segs, rep, crm.settings().get("competitors") or [])
    base = rules_review(rub, segs, rep, m, lead, t.get("rep"))
    method, model = "rules", ""
    if use_ai:
        ai = ai_review(root, rub, segs, rep, lead, caller=caller)
        if ai:
            method, model = "claude", ai.pop("model", "")
            for k, v in ai.items():
                if v not in (None, [], ""):
                    base[k] = v
            base["score"] = score_of(base["criteria"])
        else:
            base["note"] = "Claude was not reachable, so this is the rules reading."
    crit = base.pop("criteria")
    score = base.pop("score")
    with crm.db() as con:
        con.execute("INSERT INTO reviews (transcript_id, rubric, score, criteria, metrics, review, method, model, at, by) VALUES (?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(transcript_id) DO UPDATE SET rubric=excluded.rubric, score=excluded.score, criteria=excluded.criteria, "
                    "metrics=excluded.metrics, review=excluded.review, method=excluded.method, model=excluded.model, at=excluded.at, by=excluded.by",
                    (tid, rid, score, json.dumps(crit, ensure_ascii=False), json.dumps(m, ensure_ascii=False),
                     json.dumps(base, ensure_ascii=False), method, model, now(), by))
        crm.log(con, by, "transcript", tid, "score", {"rubric": rid, "score": score, "method": method})
    return get_review(crm, tid)


def get_review(crm: CRM, tid: str) -> dict | None:
    with crm.db() as con:
        r = con.execute("SELECT * FROM reviews WHERE transcript_id=?", (tid,)).fetchone()
    if not r:
        return None
    return {"rubric": r["rubric"], "score": r["score"], "criteria": json.loads(r["criteria"] or "[]"), "metrics": json.loads(r["metrics"] or "{}"),
            **json.loads(r["review"] or "{}"), "method": r["method"], "model": r["model"], "at": r["at"], "by": r["by"]}


# ------------------------------------------------------------------ who may see what
def visible(rows: list[dict], scope: dict) -> list[dict]:
    """scope {all: bool, rep: name | None}. A rep sees only calls where they are the rep."""
    if scope.get("all"):
        return rows
    r = (scope.get("rep") or "").lower()
    return [x for x in rows if r and (x.get("rep") or "").lower() == r]


def _all_reviews(crm: CRM, scope: dict | None = None) -> list[dict]:
    with crm.db() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT t.id, t.lead_id, t.rep, t.title, t.started_at, t.created_at, t.demo, t.duration_s, l.brand_name, l.stage, l.stage_at, "
            "r.rubric, r.score, r.criteria, r.metrics, r.review, r.method FROM transcripts t JOIN leads l ON l.id=t.lead_id "
            "JOIN reviews r ON r.transcript_id=t.id ORDER BY coalesce(t.started_at, t.created_at)")]
    for x in rows:
        x["criteria"] = json.loads(x["criteria"] or "[]")
        x["metrics"] = json.loads(x["metrics"] or "{}")
        x["review"] = json.loads(x["review"] or "{}")
        x["when"] = (x["started_at"] or x["created_at"] or "")[:10]
    return visible(rows, scope) if scope is not None else rows


def redact(text: str) -> str:
    s = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[email]", str(text or ""))
    return re.sub(r"(?<!\w)(\+?\d[\d\s().-]{8,}\d)(?!\w)", lambda m: "[phone]" if len(re.sub(r"\D", "", m.group(1))) >= 10 else m.group(1), s)


# ------------------------------------------------------------------ scorecards
def _week(d: str) -> str:
    try:
        y, w, _ = date.fromisoformat(d[:10]).isocalendar()
        return f"{y}-W{w:02d}"
    except ValueError:
        return ""


def _bucket(s: float) -> str:
    return "70+" if s >= 70 else "50-69" if s >= 50 else "under 50"


def scorecards(crm: CRM, scope: dict) -> dict:
    allrows = _all_reviews(crm)                  # team averages use every call; each rep card is filtered below
    team = defaultdict(list)
    for x in allrows:
        for c in x["criteria"]:
            if c.get("score") is not None:
                team[c["id"]].append(c["score"])
    team_avg = {k: round(sum(v) / len(v), 2) for k, v in team.items() if v}
    titles = {c["id"]: c["title"] for x in allrows for c in x["criteria"]}
    weights = {c["id"]: c["weight"] for x in allrows for c in x["criteria"]}
    goods = {c["id"]: c.get("good", "") for x in allrows for c in x["criteria"]}
    reps = sorted({x["rep"] for x in allrows if x["rep"]} | {r["name"] for r in crm.reps()})
    if not scope.get("all"):
        reps = [r for r in reps if r.lower() == (scope.get("rep") or "").lower()]
    cards = []
    for rep in reps:
        mine = [x for x in allrows if (x["rep"] or "") == rep]
        crit = defaultdict(list)
        for x in mine:
            for c in x["criteria"]:
                if c.get("score") is not None:
                    crit[c["id"]].append(c["score"])
        avg = {k: round(sum(v) / len(v), 2) for k, v in crit.items()}
        weeks = defaultdict(list)
        for x in mine:
            weeks[_week(x["when"])].append(x["score"])
        trend = [{"week": w, "score": round(sum(v) / len(v), 1), "n": len(v)} for w, v in sorted(weeks.items()) if w][-10:]
        deals = {}
        for x in mine:
            if x["stage"] in ("won", "lost"):
                deals.setdefault(x["lead_id"], {"won": x["stage"] == "won", "scores": []})["scores"].append(x["score"])
        buckets = defaultdict(lambda: {"won": 0, "n": 0})
        for d in deals.values():
            b = buckets[_bucket(sum(d["scores"]) / len(d["scores"]))]
            b["n"] += 1
            b["won"] += int(d["won"])
        focus = sorted(avg, key=lambda k: -((team_avg.get(k, avg[k]) - avg[k]) * weights.get(k, 1) + (5 - avg[k]) * weights.get(k, 1) * 0.5))[:2]
        learn = {}
        for k in focus:
            moments = [{"tid": x["id"], "rep": x["rep"], "brand": x["brand_name"], "won": x["stage"] == "won", "i": c["i"], "t": c["t"],
                        "quote": redact(c["quote"]), "score": c["score"]}
                       for x in allrows if x["rep"] and x["rep"] != rep for c in x["criteria"] if c["id"] == k and (c["score"] or 0) >= 4 and c["quote"]]
            moments.sort(key=lambda mo: (not mo["won"], -mo["score"]))
            learn[k] = moments[:3]
        shares = [x["metrics"].get("rep_share") for x in mine if x["metrics"].get("rep_share") is not None]
        cards.append({"rep": rep, "calls": len(mine), "score": round(sum(x["score"] for x in mine) / len(mine), 1) if mine else None,
                      "trend": trend, "criteria": [{"id": k, "title": titles.get(k, k), "rep": avg[k], "team": team_avg.get(k), "weight": weights.get(k, 1)}
                                                   for k in sorted(avg, key=lambda k: -weights.get(k, 1))],
                      "talk_share": round(sum(shares) / len(shares), 1) if shares else None,
                      "questions": round(sum(x["metrics"].get("questions", 0) for x in mine) / len(mine), 1) if mine else None,
                      "win_by_score": [{"bucket": b, **v, "rate": round(100 * v["won"] / v["n"]) if v["n"] else None}
                                       for b, v in sorted(buckets.items())],
                      "closed": len(deals), "won": sum(d["won"] for d in deals.values()),
                      "focus": [{"id": k, "title": titles.get(k, k), "rep": avg[k], "team": team_avg.get(k), "teach": goods.get(k, ""),
                                 "learn_from": learn.get(k, [])} for k in focus],
                      "recent": [{"tid": x["id"], "brand": x["brand_name"], "when": x["when"], "score": x["score"], "stage": x["stage"]} for x in mine[-6:]][::-1]})
    team_score = round(sum(x["score"] for x in allrows) / len(allrows), 1) if allrows else None
    return {"reps": cards, "team": {"score": team_score, "calls": len(allrows), "criteria": [{"id": k, "title": titles.get(k, k), "avg": v} for k, v in team_avg.items()]}}


# ------------------------------------------------------------------ company learning
def learning(crm: CRM) -> dict:
    rows = _all_reviews(crm)
    closed = {}
    for x in rows:
        if x["stage"] in ("won", "lost"):
            closed.setdefault(x["lead_id"], {"won": x["stage"] == "won", "calls": []})["calls"].append(x)
    # winning moments: high scores with a quote, won deals first
    moments = [{"tid": x["id"], "rep": x["rep"], "brand": x["brand_name"], "outcome": x["stage"], "criterion": c["id"], "title": c["title"],
                "i": c["i"], "t": c["t"], "quote": redact(c["quote"]), "score": c["score"]}
               for x in rows for c in x["criteria"] if (c["score"] or 0) >= 4 and c["quote"]]
    moments.sort(key=lambda m: (m["outcome"] != "won", -m["score"]))
    # objections, ranked by how often they come up, with the win rate where we know the outcome
    obj = defaultdict(lambda: {"calls": 0, "won": 0, "closed": 0, "answers": [], "handled": defaultdict(int), "label": ""})
    for x in rows:
        seen = set()
        for o in x["review"].get("objections") or []:
            cat = o.get("category") or "other"
            o_ = obj[cat]
            o_["label"] = o.get("label") or cat
            o_["handled"][o.get("handled") or "weak"] += 1
            if cat in seen:
                continue
            seen.add(cat)
            o_["calls"] += 1
            if x["stage"] in ("won", "lost"):
                o_["closed"] += 1
                o_["won"] += int(x["stage"] == "won")
            if x["stage"] == "won" and o.get("handled") == "good" and o.get("answer"):
                o_["answers"].append({"tid": x["id"], "rep": x["rep"], "brand": x["brand_name"], "objection": redact(o.get("quote", "")),
                                      "answer": redact(o["answer"]), "i": o.get("answer_i"), "t": o.get("t")})
    objections = sorted([{"category": k, "label": v["label"], "calls": v["calls"], "closed": v["closed"], "won": v["won"],
                          "win_rate": round(100 * v["won"] / v["closed"]) if v["closed"] >= 3 else None,
                          "note": None if v["closed"] >= 3 else "too few closed deals", "handled": dict(v["handled"]), "answers": v["answers"][:3]}
                         for k, v in obj.items()], key=lambda o: -o["calls"])
    # which criteria go with winning: each closed deal's average per criterion, won against lost
    per = defaultdict(lambda: {"won": [], "lost": []})
    titles = {}
    for d in closed.values():
        acc = defaultdict(list)
        for x in d["calls"]:
            for c in x["criteria"]:
                if c.get("score") is not None:
                    acc[c["id"]].append(c["score"])
                titles[c["id"]] = c["title"]
        for k, v in acc.items():
            per[k]["won" if d["won"] else "lost"].append(sum(v) / len(v))
    crit = []
    for k, v in per.items():
        nw, nl = len(v["won"]), len(v["lost"])
        aw = round(sum(v["won"]) / nw, 2) if nw else None
        al = round(sum(v["lost"]) / nl, 2) if nl else None
        enough = min(nw, nl) >= MIN_DEALS
        crit.append({"id": k, "title": titles.get(k, k), "won_avg": aw, "lost_avg": al, "n_won": nw, "n_lost": nl,
                     "gap": round(aw - al, 2) if aw is not None and al is not None else None, "enough": enough,
                     "note": None if enough else f"too few deals ({nw} won, {nl} lost; {MIN_DEALS} of each needed)"})
    crit.sort(key=lambda c: (not c["enough"], -(c["gap"] or -9)))
    return {"moments": moments[:40], "objections": objections, "criteria": crit, "closed": len(closed),
            "won": sum(d["won"] for d in closed.values()), "playbook": playbook(crm)}


def playbook(crm: CRM, status: str | None = None) -> list[dict]:
    with crm.db() as con:
        q = "SELECT * FROM playbook" + (" WHERE status=?" if status else "") + " ORDER BY status='approved' DESC, created_at DESC"
        return [dict(r) for r in con.execute(q, (status,) if status else ())]


def suggest(crm: CRM, by: str = "owner") -> dict:
    """New suggestions from the evidence. The owner approves each before it is part of the playbook."""
    L = learning(crm)
    have = {(p["kind"], p["criterion"] or "", p["objection"] or "", p["quote"] or "") for p in playbook(crm)}
    new = []
    for o in L["objections"]:
        for a in o["answers"][:1]:
            key = ("objection", "", o["category"], a["answer"])
            if key in have:
                continue
            new.append({"kind": "objection", "title": f"When they say: {o['label'].lower()}", "objection": o["category"],
                        "body": f"What worked in a won deal ({a['brand']}): {a['answer']}", "quote": a["answer"], "source_tid": a["tid"],
                        "wins": o["won"], "n": o["closed"], "criterion": None})
    for c in L["criteria"]:
        if c["enough"] and (c["gap"] or 0) >= 0.8:
            key = ("rule", c["id"], "", "")
            if key in have:
                continue
            new.append({"kind": "rule", "title": f"Teach: {c['title'].lower()}", "criterion": c["id"],
                        "body": f"Won deals score {c['won_avg']} on this, lost deals {c['lost_avg']} ({c['n_won']} won, {c['n_lost']} lost).",
                        "quote": "", "source_tid": None, "wins": c["n_won"], "n": c["n_won"] + c["n_lost"], "objection": None})
    for m in L["moments"][:20]:
        if m["outcome"] != "won" or m["score"] < 5:
            continue
        key = ("moment", m["criterion"], "", m["quote"])
        if key in have or any(n["kind"] == "moment" and n["criterion"] == m["criterion"] for n in new):
            continue
        new.append({"kind": "moment", "title": f"How to do it: {m['title'].lower()}", "criterion": m["criterion"], "objection": None,
                    "body": f"{m['rep']} on a won deal: {m['quote']}", "quote": m["quote"], "source_tid": m["tid"], "wins": None, "n": None})
    with crm.db() as con:
        for s in new[:20]:
            con.execute("INSERT INTO playbook (id, kind, title, body, criterion, objection, quote, source_tid, wins, n, status, created_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (new_id("P"), s["kind"], s["title"], s["body"], s["criterion"], s["objection"],
                                                              s["quote"], s["source_tid"], s["wins"], s["n"], "suggested", now()))
        crm.log(con, by, "playbook", "all", "suggest", {"new": min(len(new), 20)})
    return {"added": min(len(new), 20), "playbook": playbook(crm)}


def decide(crm: CRM, pid: str, status: str, by: str = "owner", body: str | None = None) -> dict:
    if status not in ("approved", "rejected", "suggested"):
        raise ValueError("status is approved, rejected or suggested")
    with crm.db() as con:
        r = con.execute("SELECT id FROM playbook WHERE id=?", (pid,)).fetchone()
        if not r:
            raise KeyError(f"no playbook item {pid}")
        if body is not None:
            con.execute("UPDATE playbook SET body=? WHERE id=?", (str(body)[:2000], pid))
        con.execute("UPDATE playbook SET status=?, decided_at=?, decided_by=? WHERE id=?", (status, now(), by, pid))
        crm.log(con, by, "playbook", pid, status, {})
    return {"ok": True, "playbook": playbook(crm)}


def digest(crm: CRM, today: date | None = None) -> dict:
    """The weekly coaching note, as a draft on screen. Nothing is sent."""
    today = today or date.today()
    since = (today - timedelta(days=7)).isoformat()
    rows = [x for x in _all_reviews(crm) if x["when"] >= since]
    sc = scorecards(crm, {"all": True})
    L = learning(crm)
    lines = [f"Sales coaching, week to {today.strftime('%d %b').lstrip('0')}", ""]
    if not rows:
        lines.append("No calls were scored this week.")
    else:
        avg = sum(x["score"] for x in rows) / len(rows)
        lines.append(f"{len(rows)} calls scored. Team average {avg:.0f} out of 100.")
        best = max(rows, key=lambda x: x["score"])
        lines.append(f"Best call: {best['rep'] or 'a rep'} with {best['brand_name']} ({best['score']:.0f}).")
    if L["objections"]:
        o = L["objections"][0]
        lines += ["", f"Most common objection: {o['label'].lower()} ({o['calls']} calls)."]
        if o["answers"]:
            lines.append(f"An answer that worked: {o['answers'][0]['answer'][:200]}")
    lines += ["", "One thing for each person this week:"]
    for c in sc["reps"]:
        if c["focus"]:
            f = c["focus"][0]
            lines.append(f"- {c['rep']}: {f['title'].lower()}. {f['teach']}")
    approved = [p for p in L["playbook"] if p["status"] == "approved"][:3]
    if approved:
        lines += ["", "From the playbook:"] + [f"- {p['title']}: {p['body'][:200]}" for p in approved]
    return {"text": "\n".join(lines), "calls": len(rows), "draft": True}
