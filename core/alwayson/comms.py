"""The communications agent: the ONE voice that talks to the owner.

Every agent leaves what it wants from the owner in its own place (the media buyer: its tickets; the always-on agent:
what it noticed; any other desk: outputs/<desk>/owner_queue.json, contract below). Once a day this agent:

  1 collects everything still open,
  2 scores each item with the proposing agent's rubric, 0-10 on five axes, and gives it a priority:
        revenue     how much sales it moves            cost        how much money it saves or stops wasting
        brand       how much it touches what customers see or think of the brand
        confidence  how sure the agent is              urgency     how much it costs to wait a day
        score = 0.35 x max(revenue, cost) + 0.15 x brand + 0.25 x urgency + 0.25 x confidence
        P0 do today (money leaking now, or score >= 8.5)   P1 >= 7   P2 >= 5   P3 >= 3   P4 for your information
  3 has the model chosen for "owner_comms" (Sonnet by default) write each item like a colleague would, in the one
    shape every surface uses (core/orchestrator/explain.py): what is happening, why, the numbers behind it, what
    happens on a yes, pros and cons, how sure we are (out of 10, and why), what it should do for revenue, profit and
    time when the facts give it, what happens if nobody acts, what it touches and the undo,
  4 checks the draft before it goes: every number must be in that item's facts (code, ai_writer.check), then a second
    read flags anything unclear, overstated or not backed by the facts; flagged items are rewritten once and, if still
    flagged, fall back to the plain fact-only text,
  5 reads the owner's reply with the same model (YES 1 3, NO 2 because it is our best seller in the sale...): a
    decision and the reason for each number go to the decision ledger, a rejection's reason to memory, so the agents
    learn from it.

Other desks join by writing outputs/<desk>/owner_queue.json:
    {"agent": "Retention desk", "items": [{"id": "...", "title": "...", "why": "...", "needs_yes": true,
      "facts": {...numbers and names the text may use...}, "rubric": {"revenue": 0-10, ...} (optional)}]}

Numbers in the brief's tables never pass through a model; the model only writes the words around them.
"""

from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta
from pathlib import Path

from core.engine.currency import brand_currency, whole

WEIGHTS = {"impact": 0.35, "brand": 0.15, "urgency": 0.25, "confidence": 0.25}
TASK = "owner_comms"


def _read(p: Path, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _f(x, d=0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def money_score(rupees_per_month: float) -> float:
    """0 at nothing, 4 at about 5k a month, 6 at 25k, 8 at 1 lakh, 10 at 5 lakh and above."""
    r = max(0.0, _f(rupees_per_month))
    if r < 500:
        return 0.0
    if r >= 500000:
        return 10.0
    anchors = ((500, 0.0), (5000, 4.0), (25000, 6.0), (100000, 8.0), (500000, 10.0))
    for (a, sa), (z, sz) in zip(anchors, anchors[1:]):
        if r < z:
            return round(sa + (sz - sa) * math.log10(r / a) / math.log10(z / a), 1)
    return 10.0


def priority(score: float, urgency: float) -> str:
    if urgency >= 9 or score >= 8.5:
        return "P0"
    return "P1" if score >= 7 else "P2" if score >= 5 else "P3" if score >= 3 else "P4"


def overall(r: dict) -> float:
    return round(WEIGHTS["impact"] * max(r["revenue"], r["cost"]) + WEIGHTS["brand"] * r["brand"]
                 + WEIGHTS["urgency"] * r["urgency"] + WEIGHTS["confidence"] * r["confidence"], 1)


# ------------------------------------------------------------------ rubric: the media buyer's tickets
CONF_WORDS = {"high": 8, "very sure": 9, "fairly sure": 7, "medium": 6, "moderate": 6, "low": 4, "not sure": 3}
BRAND_BY_ACTION = {"refresh_creative": 6, "launch_test": 4, "duplicate_draft": 3, "exclude_placements": 3,
                   "exclude_locations": 3, "pause": 2, "restart": 2, "scale": 3, "reduce": 2, "bid_strategy": 1,
                   "enhancements_off": 4}


def media_buyer_rubric(t: dict, card: dict) -> dict:
    ev = t.get("evidence") or {}
    stake = _f(t.get("gp_at_stake_per_month"))
    rev_stake = _f(t.get("revenue_at_stake_per_month") or ev.get("revenue_at_stake_per_month"))
    days = max(1.0, _f(ev.get("window_days"), 7.0))
    spend_month = _f(ev.get("spend")) / days * 30 if ev.get("spend") is not None else 0.0
    act = str(t.get("action") or "")
    saves = act in ("pause", "reduce", "exclude_placements", "exclude_locations", "enhancements_off")
    roas, be = _f(ev.get("roas_window"), -1), _f(ev.get("breakeven_roas"), -1)
    losing_now = saves and roas >= 0 and be > 0 and roas < be
    conf_raw = t.get("confidence")
    conf = _f(conf_raw, -1)
    if conf < 0:
        conf = next((v for k, v in CONF_WORDS.items() if k in str(conf_raw or card.get("sure") or "").lower()), 5)
    elif conf <= 1:
        conf *= 10
    overdue = _f(t.get("days_overdue"))
    urgency = 3.0 + (4.0 if losing_now else 0.0) + (2.0 if losing_now and stake >= 25000 else 0.0) + min(3.0, overdue / 2.0)
    if act in ("launch_test", "refresh_creative", "duplicate_draft"):
        urgency = min(urgency, 4.0)
    r = {"revenue": money_score(rev_stake) if rev_stake else (0.0 if saves else money_score(stake)),
         "cost": money_score(stake) if saves else 0.0,
         "brand": float(BRAND_BY_ACTION.get(act, 3)),
         "confidence": round(max(0.0, min(10.0, conf)), 1),
         "urgency": round(min(10.0, urgency), 1)}
    return r


def notice_rubric(money: float, urgent: bool) -> dict:
    m = money_score(_f(money) * 30)
    return {"revenue": m, "cost": m, "brand": 2.0, "confidence": 6.0, "urgency": 9.0 if urgent else 3.0}


# ------------------------------------------------------------------ collect
def _ticket_facts(t: dict, card: dict, brand: str) -> dict:
    ev = t.get("evidence") or {}
    keep = {k: v for k, v in ev.items() if isinstance(v, (int, float, str)) and len(str(v)) < 80}
    f = {"brand": brand, "change": card.get("title"), "campaign_or_ad_set": t.get("entity_name"), "level": t.get("level"),
         "why_the_rules_flag_it": card.get("why"), "money_at_stake": card.get("money"),
         "what_happens_on_yes": card.get("happens"), "undo": card.get("undo"), "how_sure": card.get("sure"),
         "current_daily_budget": t.get("current_daily_budget"), "proposed_daily_budget": t.get("proposed_daily_budget"),
         "gross_profit_at_stake_per_month": t.get("gp_at_stake_per_month"), "days_overdue": t.get("days_overdue"),
         "evidence": keep, "details": card.get("detail") if isinstance(card.get("detail"), list) else None}
    return {k: v for k, v in f.items() if v not in (None, "", [], {})}


def decided_ids(root: Path, ids: list) -> set:
    """Tickets the owner already approved or rejected (the decision ledger): never asked again."""
    ids = [i for i in ids if i]
    if not ids:
        return set()
    try:
        from core.memory.warehouse import open_db
        w = open_db(str(Path(root) / "warehouse.duckdb"), read_only=True)
    except Exception:
        return set()
    try:
        q = ",".join("?" * len(ids))
        return {r[0] for r in w.execute(f"SELECT DISTINCT ticket_id FROM decision_ledger WHERE ticket_id IN ({q}) AND "
                                        "event_type IN ('approved','rejected')", ids).fetchall()}
    except Exception:
        return set()
    finally:
        w.close()


def collect(root: Path, con=None) -> list[dict]:
    """Every open item, scored and sorted (P0 first, then score)."""
    from core.act import notify
    root = Path(root)
    brand = notify.load_config(root).get("brand_name") or root.name
    items: list[dict] = []
    run = _read(root / "outputs" / "act" / "daily_run.json", {}) or {}
    full = _read(root / "outputs" / "act" / "tickets.json", []) or []
    by_id = {t.get("ticket_id"): t for t in (full if isinstance(full, list) else full.values()) if isinstance(t, dict)}
    cur = brand_currency(root)
    done = decided_ids(root, [e.get("ticket_id") for e in run.get("tickets") or []])
    for e in run.get("tickets") or []:
        t = by_id.get(e.get("ticket_id"))
        if not t or e.get("route") not in ("ask_owner", "view_only") or t["ticket_id"] in done:
            continue
        c = notify.card(t, e.get("why", ""), cur)
        r = media_buyer_rubric(t, c)
        facts = _ticket_facts(t, c, brand)
        facts["raised_on"] = run.get("day")
        items.append({"id": t["ticket_id"], "agent": "Media buyer", "kind": "change", "needs_yes": e["route"] == "ask_owner",
                      "you_do_it": e["route"] == "view_only", "title": c["title"], "card": c, "rubric": r,
                      "facts": facts, "raised_on": run.get("day")})
    # the performance analyst: 7-day changes worth making today (core/alwayson/brief_insights.py), never one the
    # media buyer already has a ticket for. Each goes on the Board too (brief.queue), where the owner approves it.
    try:
        from core.alwayson import brief_insights
        from core.engine import ad_analytics
        open_ids = {str(by_id[e["ticket_id"]].get("entity_id")) for e in run.get("tickets") or [] if by_id.get(e.get("ticket_id"))}
        acts = brief_insights.actions(root, date.today() - timedelta(days=1), ad_analytics.breakeven(root),
                                      open_entities=open_ids)
        for it, x in zip(brief_insights.as_items(acts, brand), acts):
            it["act"] = x
            items.append(it)
    except Exception:
        pass
    # other desks' queues (contract in the docstring)
    for q in sorted((root / "outputs").glob("*/owner_queue.json")):
        d = _read(q, {}) or {}
        for it in d.get("items") or []:
            if not isinstance(it, dict) or not it.get("title"):
                continue
            r = {k: _f((it.get("rubric") or {}).get(k), 3.0) for k in ("revenue", "cost", "brand", "confidence", "urgency")}
            items.append({"id": str(it.get("id") or it["title"])[:80], "agent": d.get("agent") or q.parent.name,
                          "kind": "change" if it.get("needs_yes") else "suggestion", "needs_yes": bool(it.get("needs_yes")),
                          "you_do_it": False, "title": it["title"], "rubric": r,
                          "card": {"title": it["title"], "why": it.get("why", "")},
                          "facts": {"brand": brand, **(it.get("facts") or {}), "why": it.get("why", "")}})
    # what the always-on agent noticed (the gate's digest) and notes that waited for the brief
    if con is not None:
        rows = con.execute("SELECT id, kind, text, money FROM digest WHERE sent_at IS NULL ORDER BY money DESC, id").fetchall()
        # The same notice raised on two days ("Meta data is 4 days old", then "5 days old") is one thing: keep the
        # newest, and still mark the older one sent with this brief.
        same = lambda row: (row["kind"], re.sub(r"\d+", "#", (row["text"].strip().splitlines() or [""])[0]))
        newest: dict[tuple, int] = {}
        for row in rows:
            newest[same(row)] = max(newest.get(same(row), 0), row["id"])
        for row in rows:
            first = row["text"].strip().splitlines()[0][:400]
            if newest[same(row)] != row["id"]:
                items.append({"id": f"notice-{row['id']}", "kind": "skip", "digest_id": row["id"]})
                continue
            r = notice_rubric(row["money"] or 0, False)
            items.append({"id": f"notice-{row['id']}", "agent": "Always-on watch", "kind": "notice", "needs_yes": False,
                          "you_do_it": False, "title": first[:120], "rubric": r, "card": {"title": first[:120], "why": first},
                          "facts": {"brand": brand, "what_was_noticed": first, "money_at_stake_per_day": row["money"]},
                          "digest_id": row["id"]})
        for row in con.execute("SELECT id, text FROM outbox WHERE status='for_brief' ORDER BY id").fetchall():
            lines = [x for x in row["text"].strip().splitlines() if x.strip()]
            if lines and lines[0].startswith("Daily run "):
                lines = [x for x in lines[1:] if x.startswith("Needs a look")]
            if not lines:
                items.append({"id": f"note-{row['id']}", "kind": "skip", "outbox_id": row["id"]})
                continue
            txt = " ".join(lines)[:400]
            r = notice_rubric(0, "failed" in txt.lower())
            items.append({"id": f"note-{row['id']}", "agent": "System", "kind": "notice", "needs_yes": False,
                          "you_do_it": False, "title": txt[:120], "rubric": r, "card": {"title": txt[:120], "why": txt},
                          "facts": {"brand": brand, "note": txt}, "outbox_id": row["id"]})
    for it in items:
        if it.get("kind") == "skip":
            continue
        it["score"] = overall(it["rubric"])
        it["priority"] = priority(it["score"], it["rubric"]["urgency"])
    live = [i for i in items if i.get("kind") != "skip"]
    live.sort(key=lambda i: (i["priority"], -i["score"]))
    return live + [i for i in items if i.get("kind") == "skip"]


# ------------------------------------------------------------------ write and check
# 10 Dec (owner): every message reads like a person wrote it and carries the whole picture: what is happening, why,
# the numbers behind it, pros and cons, how sure we are, what it should do for revenue, profit and time. One shape for
# every surface: core/orchestrator/explain.py.
OPENING = """Also write "opening": 2-3 sentences, like the first lines of a note from a colleague: how yesterday went and
what most needs the founder today. Use only numbers in CONTEXT."""

CHECK_SYSTEM = """You check a morning note to a founder before it is sent. For each item, compare the text with that
item's FACTS and RULES DRAFT. Flag an item when: a number, date or name is not in them; it overstates certainty or the
result; it is unclear what the founder is being asked to do; it hides the risk; or it reads like a form or a robot
rather than a person. Reply with JSON only."""

CHECK_SCHEMA = {"type": "object", "required": ["flags"], "properties": {"flags": {"type": "array", "items": {
    "type": "object", "required": ["id", "why"], "properties": {"id": {"type": "string"}, "why": {"type": "string"}}}}}}


def _write_schema() -> dict:
    from core.orchestrator import explain
    return {"type": "object", "required": ["opening", "items"], "properties": {
        "opening": {"type": "string"}, "items": {"type": "array", "items": explain.ITEM_SCHEMA}}}


def template_text(it: dict, cur: str = "INR") -> dict:
    """The rules version of one item (core/orchestrator/explain shape), used when no model is reachable or an item
    stays flagged. A media-buyer ticket already carries its explanation on the card."""
    from core.orchestrator import explain
    c = it.get("card") or {}
    if c.get("explain"):
        ex = explain.merge(c["explain"], None)
    else:
        f = it.get("facts") or {}
        ex = explain.blank()
        ex["headline"] = c.get("title") or it.get("title") or ""
        ex["summary"] = c.get("why") or f.get("why") or ""
        ex["confidence"] = explain.confidence((it.get("rubric") or {}).get("confidence"))
        if f.get("money_at_stake_per_day"):
            ex["outcomes"]["profit"] = f"About {whole(f['money_at_stake_per_day'], cur)} a day at stake."
        if it.get("you_do_it"):
            ex["steps"] = ["Make this change yourself in Ads Manager."]
        elif it.get("needs_yes"):
            ex["steps"] = ["Say yes and the agent does it."]
        if c.get("undo"):
            ex["undo"] = c["undo"]
    if it.get("you_do_it") and not ex["steps"]:
        ex["steps"] = ["Make this change yourself in Ads Manager."]
    ex["written_by"] = "template"
    return ex


def write(root: Path, items: list[dict], context: dict, *, caller=None, checker=None) -> dict:
    """{opening, texts: {id: explain dict}, model, checked, flagged, error}. One model call writes every item in a
    human voice from its facts and the rules draft; code checks every number; a second read flags anything unclear,
    overstated, robotic or unsupported; flagged items get one rewrite, then the rules version stands."""
    from core.engine import ai_writer
    from core.orchestrator import explain
    from core.runtime.data_block import data_block
    cur = brand_currency(root)
    drafts = {it["id"]: template_text(it, cur) for it in items}
    texts = dict(drafts)
    out = {"opening": "", "texts": texts, "model": "", "checked": False, "flagged": [], "error": None}
    if not items:
        return out
    payload = [{"id": it["id"], "priority": it["priority"], "agent": it["agent"], "kind": it["kind"],
                "needs_yes": it["needs_yes"], "you_do_it": it.get("you_do_it", False),
                "confidence_score": (it.get("rubric") or {}).get("confidence"), "facts": it["facts"],
                "rules_draft": drafts[it["id"]]} for it in items]
    prompt = (explain.explain_rules(cur) + "\n\n" + OPENING
              + "\n\nCONTEXT (yesterday and today, for the opening)\n"
              + data_block("context", json.dumps(context, ensure_ascii=False, default=str))
              + "\n\nITEMS (in priority order)\n" + data_block("items", json.dumps(payload, ensure_ascii=False, default=str))
              + "\n\nReturn JSON: {\"opening\": str, \"items\": [{\"id\", " + ", ".join(f'"{f}"' for f in explain.AI_FIELDS)
              + "}]} with one entry per item id, same order.")
    schema = _write_schema()
    data, model, err, _errs = ai_writer.ask_json(root, TASK, explain.voice(cur), prompt, caller, 12000, 480, schema)
    out["model"] = model
    if not isinstance(data, dict):
        out["error"] = err or "no reply"
        return out
    got = {str(x.get("id")): x for x in data.get("items") or [] if isinstance(x, dict)}
    facts_by = {it["id"]: {"facts": it["facts"], "draft": explain.text_lines(drafts[it["id"]]), "ctx": context}
                for it in items}
    flagged: dict[str, str] = {}
    for it in items:   # 1 hard rule, in code: every number in the words must be in that item's facts or draft
        g = got.get(it["id"])
        if g:
            bad = explain.bad_numbers(g, facts_by[it["id"]])
            if bad:
                flagged[it["id"]] = "; ".join(f"{b} is not in the facts" for b in bad[:3])
    # 2 a second read by a model: unclear, overstated, hidden risk, robotic, unsupported
    draft = [{"id": i, **explain.flat(got[i]), "facts": facts_by[i]} for i in got if i in facts_by]
    chk, _m, _cerr, _e = ai_writer.ask_json(root, TASK, CHECK_SYSTEM, data_block("draft", json.dumps(
        draft, ensure_ascii=False, default=str)), checker or caller, 3000, 300, CHECK_SCHEMA)
    if isinstance(chk, dict):
        out["checked"] = True
        for f in chk.get("flags") or []:
            if isinstance(f, dict) and str(f.get("id")) in got:
                flagged.setdefault(str(f["id"]), str(f.get("why", ""))[:200])
    if flagged:   # one rewrite of the flagged items, then the hard rule decides
        fix = (prompt + "\n\nYOUR DRAFT\n" + data_block("draft", json.dumps([got[i] for i in flagged if i in got],
                                                                             ensure_ascii=False))
               + "\n\nTHE CHECK FLAGGED THESE ITEMS\n" + data_block("flags", "\n".join(f"- {i}: {w}" for i, w in flagged.items()))
               + "\n\nRewrite only these items so every number is in their FACTS or draft, the ask and the risk are "
                 "clear, and it reads like a person. Return {\"opening\": \"\", \"items\": [...]} with only these items.")
        d2, _m2, _e2, _x = ai_writer.ask_json(root, TASK, explain.voice(cur), fix, caller, 8000, 300, schema)
        for x in (d2 or {}).get("items") or [] if isinstance(d2, dict) else []:
            i = str(x.get("id"))
            if i in flagged and not explain.bad_numbers(x, facts_by.get(i, {})):
                got[i] = x
                flagged.pop(i)
    for it in items:
        g = got.get(it["id"])
        if g and it["id"] not in flagged:
            texts[it["id"]] = explain.from_ai(g, drafts[it["id"]], model)
    out["flagged"] = [{"id": i, "why": w} for i, w in flagged.items()]
    op = ai_writer.scrub(str(data.get("opening") or ""))
    bad_op = [b for b in ai_writer.check({"opening": op}, {"ctx": context}, offer_ok=True)
              if b["kind"] == "claim" and "number" in b["why"]] if op else []
    if op and not bad_op:
        out["opening"] = op
    elif bad_op:
        out["flagged"].append({"id": "opening", "why": "; ".join(f"{x['quote']} is not in the facts" for x in bad_op[:3])})
    return out


# ------------------------------------------------------------------ the owner's reply
REPLY_SYSTEM = """You read a founder's email reply to the morning brief. The brief listed numbered items. Work out,
for each number they mention (or all of them, if they say "yes to all" or similar), whether they approved, rejected,
or want to wait, and their reason in their own words (empty if none). Do not guess: a number they did not mention is
not decided. If the reply asks a question instead of deciding, put it in "question". Reply with JSON only."""
REPLY_SCHEMA = {"type": "object", "required": ["decisions"], "properties": {
    "decisions": {"type": "array", "items": {"type": "object", "required": ["n", "decision"], "properties": {
        "n": {"type": "number"}, "decision": {"type": "string", "enum": ["approved", "rejected", "later"]},
        "reason": {"type": "string"}}}},
    "question": {"type": "string"}}}


def read_reply(root: Path, text: str, numbered: dict[str, str], titles: dict[str, str] | None = None,
               caller=None) -> dict:
    """{'decisions': {n: 'approved'|'rejected'}, 'reasons': {n: str}, 'question': str} or {'error': ...}.
    numbered: {"1": ticket_id, ...}. The plain parser runs first; the model reads anything it cannot."""
    from core.act import approvals
    from core.engine import ai_writer
    from core.runtime.data_block import data_block
    n = len(numbered)
    plain = approvals.parse_reply(text, n)
    has_words = bool(re.search(r"\b(because|since|as|reason|but|don't|dont|not now|wait|why)\b", text, re.I))
    if "error" not in plain and not has_words:
        return {"decisions": plain["decisions"], "reasons": {}, "question": "", "read_by": "rules"}
    listing = {k: (titles or {}).get(v, v) for k, v in numbered.items()}
    prompt = ("THE NUMBERED ITEMS\n" + data_block("items", json.dumps(listing, ensure_ascii=False))
              + "\n\nTHE REPLY\n" + data_block("reply", text[:4000]))
    data, _m, err, _e = ai_writer.ask_json(root, TASK, REPLY_SYSTEM, prompt, caller, 1500, 180, REPLY_SCHEMA)
    if not isinstance(data, dict):
        return plain if "error" not in plain else {"error": plain["error"] + (f" (and the reader failed: {err})" if err else "")}
    dec, why = {}, {}
    for d in data.get("decisions") or []:
        k = int(_f(d.get("n"), 0))
        if 1 <= k <= n and d.get("decision") in ("approved", "rejected"):
            dec[k] = d["decision"]
            if d.get("reason"):
                why[k] = str(d["reason"])[:500]
    if not dec and not data.get("question"):
        return plain if "error" not in plain else {"error": "I could not tell which changes you meant; nothing was recorded."}
    return {"decisions": dec, "reasons": why, "question": str(data.get("question") or "")[:500], "read_by": "model"}


# ------------------------------------------------------------------ the log
def log_sent(root: Path, items: list[dict], batch: dict | None) -> None:
    p = Path(root) / "outputs" / "comms" / "log.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    nums = {v: k for k, v in ((batch or {}).get("tickets") or {}).items()}
    with p.open("a", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps({"day": date.today().isoformat(), "event": "sent", "id": it["id"], "agent": it["agent"],
                                "priority": it["priority"], "score": it["score"], "rubric": it["rubric"],
                                "title": it["title"], "n": nums.get(it["id"])}, ensure_ascii=False) + "\n")


def log_decision(root: Path, ticket_id: str, decision: str, reason: str, who: str) -> None:
    p = Path(root) / "outputs" / "comms" / "log.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"day": date.today().isoformat(), "event": decision, "id": ticket_id, "reason": reason,
                            "who": who}, ensure_ascii=False) + "\n")
