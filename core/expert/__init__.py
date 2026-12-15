"""Expert layer: take in the owner's or a senior buyer's judgement, layer it onto the agent, and learn from it.

    python -m core.expert add clients/brand-01 --type rule "Never raise budget the day after a sale spike"
    python -m core.expert list clients/brand-01
    python -m core.expert confirm clients/brand-01 EX-0003
    python -m core.expert compile clients/brand-01
    python -m core.expert learn clients/brand-01
    python -m core.expert interview clients/brand-01 [--no-model] [--min-rupees 50000]
    python -m core.expert answers clients/brand-01 interview_20261124_1530.json [--no-model]

Eight ways judgement comes in (`--type`), and where each one lands when compiled:
  rule        a judgement call ("never scale the day after a spike")  -> an authority-1 Playbook Card the retriever
              ranks above practitioner cards; marked hard -> a proposal for rules.md / validators.py (code review)
  procedure   how you do a task, step by step, with the checks and decision points ("my Monday review")
              -> a procedure file loaded into that skill's context pack every run
  threshold   a number you use ("for jewellery I kill at 2x target CPA") -> the brand's tuning, within the pack's ranges
  correction  what the agent got wrong in a real output and what is right -> a brand learning in 12_learnings.md and a
              regression case in evals/golden.jsonl that every future version must pass
  preference  which of two answers you prefer and why -> judge calibration (evals/preferences.jsonl) and a learning
  case_label  your verdict on a past decision (good, bad, mixed, and why) -> the case library the decision planner reads
  fact        something about the brand only you know (lead times, offer rules) -> a dated "owner said" note in the brand brain
  case_study  a past win or disaster told in your words -> context, trigger, steps, outcome and when not to use it, as an
              authority-1 card (card_type "case") with cash and team preconditions

Every input is stored first in an append-only, hash-chained log (pack scope: agents/<agent>/expert/inputs.jsonl, shared
by every brand; brand scope: clients/<brand>/expert/inputs.jsonl). A model turns your words into the structured form
(on your Claude plan), you confirm or reject it, and only confirmed inputs are compiled. Compiling rebuilds every
target from the log, so the log is the single source of truth and nothing is edited by hand twice.

`interview` draws out the judgement you use but have never written down, by asking why you made specific past calls in
your own ad account. A deterministic picker (core/expert/interview_cases.py, no model) reads the decision replay, the
activity log, daily results, slow kills and the sales calendar, and picks the calls most worth asking about: the costliest
mistakes (raises that lost money, cuts and pauses of campaigns still earning, losers left running), surprising wins (raises
that paid, slow starters you kept), each sale window, your habits (raise size, how long you wait to switch off a loser),
contrasts (two campaigns that looked alike where you raised one and paused the other) and numbers the agent still uses at
the pack default. Each case carries its dated evidence and rupees at stake (gross profit), ranked largest first; cases
under the bar (default 1% of the last year's ad spend, or --min-rupees) are left out and counted. Questions follow the
critical decision method (what did you see, what did you expect, what told you, what would you do now), each tagged with
the input type its answer becomes; the model phrases them on your plan, or templates do (--no-model). It writes
clients/<brand>/expert/interview_<stamp>.md (to read and fill in) and .json (machine form). `answers` turns each filled
answer into a draft input of its type, linked to its case ("interview <stamp> case <id> question <qid>"), so confirm ->
compile applies as for any input. A live version for a Claude Code session is agents/<agent>/runtime/interview.md.

`learn` closes the loop: each expert card's track record from card_outcomes (were the tickets that cited it right?),
how often each procedure was read and each card cited, corrections that repeat (suggested as a new rule), and rules
whose record is poor (flagged for your review). It never changes your inputs on its own; it asks you.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import yaml

from core.engine.tuning import Tuning
from core.engine.workspace import AGENT_DIR, REPO

TYPES = ("rule", "procedure", "threshold", "correction", "preference", "case_label", "fact", "case_study")
SKILLS = ("signal-qa", "data-analyst", "creative-intel", "account-auditor", "decision-planner", "experiment-manager",
          "deployer", "record-keeper")
GENESIS = "0" * 64
BEGIN, END = "<!-- expert:begin (compiled from expert inputs; edit those, not this) -->", "<!-- expert:end -->"
PACK_CARDS = REPO / "knowledge" / "playbooks" / "meta" / "expert.jsonl"

SCHEMAS = {
    "rule": {"title": "short imperative", "claim": "one sentence: the rule", "body": "why it works, when, how to apply",
             "steps": ["how to apply it"], "exceptions": ["when it does not apply"], "skill": "one of SKILLS",
             "also_skills": ["other skills"], "topic": "snake_case topic",
             "applies_when": {"spend_tier": ["any"], "conversion_volume": ["any"], "aov_tier": ["any"], "market": ["any"]},
             "hard": "true only if it must never be broken and code could check it", "check": "if hard: the check in words"},
    "procedure": {"title": "name of the task", "skill": "one of SKILLS", "when": "when to run it",
                  "steps": [{"step": "what to do", "why": "why", "check": "how you know it is done right"}],
                  "decision_points": [{"if": "situation", "then": "what you do"}],
                  "thresholds": [{"name": "", "value": "", "unit": ""}], "output": "what the procedure produces"},
    "threshold": {"knob": "a tuning.yaml key, e.g. decisions.kill_floor_cpa_multiple", "value": "number or list",
                  "why": "the owner's reason"},
    "correction": {"target": "the output corrected (run id, ticket id, question)", "wrong": "what was wrong (quote)",
                   "right": "what is right", "lesson": "the general lesson, one sentence", "skills": ["skills it applies to"],
                   "eval": {"question": "a question that tests this", "must_include": ["..."], "must_not": ["..."]},
                   "contradicts": ["card ids the correction says are wrong here, if any"]},
    "preference": {"question": "", "preferred": "summary of the preferred answer", "other": "summary of the other",
                   "reason": "why", "lesson": "general lesson"},
    "case_label": {"decision": "which past call (campaign, date, action, ticket id)", "verdict": "good|bad|mixed",
                   "why": "the owner's reason", "lesson": "what to do next time", "situation": ["tags"]},
    "fact": {"file": "brand_brain file, e.g. 05_offers_and_calendar.md", "text": "the fact, as the owner said it"},
    "case_study": {"title": "short name of the case", "context": "the brand and situation: category, AOV, margin, spend, season",
                   "applies_when": {"spend_tier": ["any"], "conversion_volume": ["any"], "aov_tier": ["any"], "market": ["any"]},
                   "preconditions": {"cash": ["tight|normal|strong, only if the play ties up money"],
                                     "team": ["solo|small|full, only if it needs people to make things"]},
                   "trigger": "the numbers or events that set it off", "steps": ["what was done, in order"],
                   "outcome": "what happened, with numbers", "claim": "the lesson in one sentence, with its number",
                   "exceptions": ["when not to apply it: the failure mode"], "skill": "one of SKILLS", "topic": "snake_case topic"},
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def store_path(scope: str, brand_root: Path | None) -> Path:
    return (AGENT_DIR / "expert" / "inputs.jsonl") if scope == "pack" else (Path(brand_root) / "expert" / "inputs.jsonl")


def _rows(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def _hash(prev: str, row: dict) -> str:
    body = json.dumps({k: v for k, v in row.items() if k not in ("prev_hash", "hash")}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256((prev + body).encode("utf-8")).hexdigest()


def append(p: Path, row: dict) -> dict:
    rows = _rows(p)
    prev = rows[-1]["hash"] if rows else GENESIS
    row = {"seq": len(rows) + 1, "at": now(), **row, "prev_hash": prev}
    row["hash"] = _hash(prev, row)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def verify(p: Path) -> bool:
    prev = GENESIS
    for r in _rows(p):
        if r["prev_hash"] != prev or _hash(prev, r) != r["hash"]:
            return False
        prev = r["hash"]
    return True


def state(brand_root: Path | None) -> list[dict]:
    """Current inputs from both logs: each `add` folded with its later status and edit rows."""
    out = {}
    for scope in ("pack", "brand"):
        if scope == "brand" and brand_root is None:
            continue
        for r in _rows(store_path(scope, brand_root)):
            if r["op"] == "add":
                out[r["id"]] = {**r, "status": "draft", "history": []}
            elif r["ref"] in out:
                e = out[r["ref"]]
                e["history"].append({k: r.get(k) for k in ("op", "status", "why", "at", "by")})
                if r["op"] == "status":
                    e["status"] = r["status"]
                elif r["op"] == "edit":
                    e["structured"] = r["structured"]
    return list(out.values())


def next_id(brand_root: Path | None) -> str:
    n = len([e for e in state(brand_root)]) + 1
    return f"EX-{n:04d}"


# ------------------------------------------------------------------ structuring (model, on the Claude plan)

def structure_prompt(kind: str, raw: str, brand_root: Path | None) -> str:
    knobs = ""
    if kind == "threshold":
        knobs = "\nTuning knobs (key: default, range, why):\n" + "\n".join(
            f"- {r['knob']}: {r['default']} ({r['why']})" for r in Tuning(brand_root).table())
    return (f"An expert media buyer gave this {kind} for a D2C Meta ads agent. Turn it into the JSON shape below. "
            f"Keep the expert's meaning and numbers exactly; do not add advice they did not give. Leave a field empty "
            f"when they did not say it. Skills: {', '.join(SKILLS)}. Brand-size values: spend_tier (under_5l, 5l_to_10l, "
            f"10l_to_50l, over_50l, any), conversion_volume (under_50, 50_to_250, over_250, any), aov_tier (under_2k, "
            f"2k_to_10k, over_10k, any), market (india_cod_heavy, india_prepaid, global_prepaid, any).{knobs}\n\n"
            f"Shape:\n{json.dumps(SCHEMAS[kind], indent=1)}\n\nExpert's words:\n{raw}\n\nReply with only the JSON.")


async def _model(prompt: str, model: str, system: str = "You structure expert knowledge faithfully. Output JSON only.") -> str:
    from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

    opts = ClaudeAgentOptions(model=model, tools=[], allowed_tools=[], setting_sources=[], permission_mode="dontAsk",
                              system_prompt=system)
    texts, result = [], None
    async for m in query(prompt=prompt, options=opts):
        if isinstance(m, AssistantMessage):
            texts += [b.text for b in m.content if isinstance(b, TextBlock)]
        elif isinstance(m, ResultMessage):
            result = m.result
    return result or "\n".join(texts)


def parse_json(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        return None


def structure(kind: str, raw: str, brand_root: Path | None, model: str = "claude-opus-5-5") -> dict | None:
    from core.runtime.subscription import subscription_env
    import os

    removed = subscription_env()
    try:
        return parse_json(asyncio.run(_model(structure_prompt(kind, raw, brand_root), model)))
    finally:
        os.environ.update(removed)


def add(brand_root: Path | None, kind: str, raw: str, scope: str = "brand", by: str = "owner",
        structured: dict | None = None, source: str | None = None, skill: str | None = None, auto: bool = True,
        case: dict | None = None) -> dict:
    """`case`: for an interview answer, the case it answers (sheet, case and question ids, the question, the evidence)."""
    if kind not in TYPES:
        raise ValueError(f"type must be one of {TYPES}")
    if structured is None and auto:
        structured = structure(kind, raw, brand_root)
    if structured is not None and skill and not structured.get("skill"):
        structured["skill"] = skill
    row = {"op": "add", "id": next_id(brand_root), "type": kind, "scope": scope, "by": by, "raw": raw,
           "structured": structured, "source": source}
    if case is not None:
        row["case"] = case
    return append(store_path(scope, brand_root), row)


def set_status(brand_root: Path | None, eid: str, status: str, why: str = "", by: str = "owner") -> dict:
    e = next((x for x in state(brand_root) if x["id"] == eid), None)
    if e is None:
        raise KeyError(eid)
    return append(store_path(e["scope"], brand_root), {"op": "status", "ref": eid, "status": status, "why": why, "by": by})


def edit(brand_root: Path | None, eid: str, structured: dict, by: str = "owner") -> dict:
    e = next((x for x in state(brand_root) if x["id"] == eid), None)
    if e is None:
        raise KeyError(eid)
    return append(store_path(e["scope"], brand_root), {"op": "edit", "ref": eid, "structured": structured, "by": by})


# ------------------------------------------------------------------ compiling into the agent's layers

def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:60] or "item"


def card_from(e: dict) -> dict:
    s = e["structured"]
    if e["type"] == "case_study":  # context, trigger and outcome become the body; the procedure the steps
        s = {**s, "body": " ".join(x for x in (s.get("context"), f"Trigger: {s['trigger']}." if s.get("trigger") else "",
                                                f"Outcome: {s['outcome']}." if s.get("outcome") else "") if x)}
    card = {"id": "MB-EX-" + e["id"].split("-")[1], "title": s.get("title"), "claim": s.get("claim"), "body": s.get("body", ""),
            "steps": s.get("steps") or [], "exceptions": s.get("exceptions") or [], "skill": s.get("skill") or "decision-planner",
            "also_skills": s.get("also_skills") or [], "topic": s.get("topic") or "expert_judgement", "card_type": "rule",
            "applies_when": s.get("applies_when") or {"spend_tier": ["any"], "conversion_volume": ["any"], "aov_tier": ["any"], "market": ["any"]},
            "platform_era": "meta_2026", "authority_tier": 1,
            "source": {"kind": "expert", "title": f"{e['by']}, {e['at'][:10]} ({e['id']})", "input": e["id"]}}
    if e["type"] == "case_study":
        card["card_type"] = "case"
        pre = {k: [x for x in v if x in ("tight", "normal", "strong", "solo", "small", "full")]
               for k, v in (s.get("preconditions") or {}).items() if isinstance(v, list)}
        if any(pre.values()):
            card["preconditions"] = {k: v for k, v in pre.items() if v}
    return card


def managed(path: Path, heading: str, lines: list[str]) -> None:
    """Replace this file's compiled block (or append one). The rest of the file is never touched."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    block = "\n".join([BEGIN, heading, "", *lines, END]) if lines else ""
    if BEGIN in text and END in text:
        pre, rest = text.split(BEGIN, 1)
        text = pre.rstrip("\n") + ("\n\n" + block if block else "") + rest.split(END, 1)[1]
    elif block:
        text = text.rstrip("\n") + "\n\n" + block + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def procedure_md(e: dict) -> str:
    s = e["structured"]
    out = [f"# {s.get('title')}  ({e['id']}, {e['by']}, {e['at'][:10]})", "", f"**When:** {s.get('when', '')}", ""]
    for n, st in enumerate(s.get("steps") or [], 1):
        out.append(f"{n}. {st.get('step')}" + (f" — why: {st['why']}" if st.get("why") else "")
                   + (f" — check: {st['check']}" if st.get("check") else ""))
    if s.get("decision_points"):
        out += ["", "**Decision points**"] + [f"- If {d.get('if')}: {d.get('then')}" for d in s["decision_points"]]
    if s.get("thresholds"):
        out += ["", "**Numbers used**"] + [f"- {t.get('name')}: {t.get('value')} {t.get('unit', '')}" for t in s["thresholds"]]
    if s.get("output"):
        out += ["", f"**Produces:** {s['output']}"]
    out += ["", f"_Expert's own words:_ {e['raw']}"]
    return "\n".join(out) + "\n"


def compile_all(brand_root: Path) -> dict:
    brand_root = Path(brand_root)
    live = [e for e in state(brand_root) if e["status"] == "confirmed" and e.get("structured")]
    rep = {"compiled": Counter(), "refused": [], "proposals": []}

    # rules -> authority-1 cards (pack scope shared by every brand; brand scope only here)
    for scope, path in (("pack", PACK_CARDS), ("brand", brand_root / "knowledge" / "expert_cards.jsonl")):
        cards = [card_from(e) for e in live if e["type"] in ("rule", "case_study") and e["scope"] == scope]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cards), encoding="utf-8")
        rep["compiled"][f"rule cards ({scope})"] += len(cards)
    hard = [e for e in live if e["type"] == "rule" and str(e["structured"].get("hard")).lower() == "true"]
    # Pack-scope proposals go to the pack; a brand's stay in its own folder, so no brand rule lands in a shared pack.
    for scope, prop in (("pack", AGENT_DIR / "expert" / "rule_proposals.md"), ("brand", brand_root / "expert" / "rule_proposals.md")):
        mine = [e for e in hard if e["scope"] == scope]
        if not mine and not prop.exists():
            continue
        prop.parent.mkdir(parents=True, exist_ok=True)
        prop.write_text("# Hard rules proposed by experts (need code review before they enter rules.md and validators.py)\n\n"
                        + "".join(f"- **{e['id']}** {e['structured'].get('claim')} Check: {e['structured'].get('check')}\n" for e in mine),
                        encoding="utf-8")
    rep["proposals"] += [e["id"] for e in hard]

    # procedures -> files loaded into the skill's context pack
    for scope in ("pack", "brand"):
        base = AGENT_DIR / "skills" if scope == "pack" else brand_root / "expert" / "procedures"
        for old in base.glob("*/procedures/EX-*.md" if scope == "pack" else "*/EX-*.md"):
            old.unlink()
        for e in (x for x in live if x["type"] == "procedure" and x["scope"] == scope):
            skill = e["structured"].get("skill") or "decision-planner"
            d = (base / skill / "procedures") if scope == "pack" else (base / skill)
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{e['id']}-{slug(e['structured'].get('title'))}.md").write_text(procedure_md(e), encoding="utf-8")
            rep["compiled"][f"procedures ({scope})"] += 1

    # thresholds -> brand tuning layer, checked against the pack's ranges
    vals = {}
    t = Tuning(brand_root)
    for e in (x for x in live if x["type"] == "threshold"):
        k, v = e["structured"].get("knob"), e["structured"].get("value")
        msg = t._check(k, v) if k else "no knob named"
        if msg:
            rep["refused"].append({"id": e["id"], "why": msg})
            continue
        node = vals
        parts = k.split(".")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = v
        rep["compiled"]["thresholds"] += 1
    (brand_root / "tuning.expert.yaml").write_text(
        "# Compiled from expert inputs (python -m core.expert compile). Edit the inputs, not this file.\n"
        "# Precedence: pack defaults < this file < tuning.yaml.\n" + (yaml.safe_dump(vals, sort_keys=True) if vals else ""),
        encoding="utf-8")

    # corrections, preferences, case labels, facts -> brand brain, evals, case library
    bb = brand_root / "brand_brain"
    learn_lines = []
    for e in (x for x in live if x["type"] == "correction"):
        s = e["structured"]
        learn_lines.append(f"- [owner] {s.get('lesson')} (was: “{s.get('wrong', '')}”; right: “{s.get('right', '')}”; {e['id']}, {e['at'][:10]})")
    for e in (x for x in live if x["type"] == "preference"):
        s = e["structured"]
        learn_lines.append(f"- [owner] Preferred answers do this: {s.get('lesson')} ({s.get('reason', '')}; {e['id']})")
    cases = [e for e in live if e["type"] == "case_label"]
    case_lines = [f"- [owner] {c['structured'].get('verdict', '').upper()}: {c['structured'].get('decision')} — "
                  f"{c['structured'].get('why')} Next time: {c['structured'].get('lesson')} ({c['id']})" for c in cases]
    managed(bb / "12_learnings.md", "## Owner corrections and labelled calls (from expert inputs)",
            learn_lines + ([""] + ["### Past calls the owner labelled"] + case_lines if case_lines else []))
    rep["compiled"]["learnings"] += len(learn_lines) + len(case_lines)
    facts = {}
    for e in (x for x in live if x["type"] == "fact"):
        facts.setdefault(e["structured"].get("file") or "13_open_questions.md", []).append(
            f"- [owner] {e['structured'].get('text')} ({e['id']}, {e['at'][:10]})")
    for f in {p.name for p in bb.glob("*.md")} | set(facts):
        if f in facts or BEGIN in ((bb / f).read_text(encoding="utf-8") if (bb / f).exists() else ""):
            if f != "12_learnings.md":
                managed(bb / f, "## Owner notes (from expert inputs)", facts.get(f, []))
    rep["compiled"]["facts"] += sum(len(v) for v in facts.values())
    ev = brand_root / "evals"
    ev.mkdir(parents=True, exist_ok=True)
    golden = [{"id": e["id"], **(e["structured"].get("eval") or {}), "lesson": e["structured"].get("lesson")}
              for e in live if e["type"] == "correction" and (e["structured"].get("eval") or {}).get("question")]
    (ev / "golden.jsonl").write_text("".join(json.dumps(g, ensure_ascii=False) + "\n" for g in golden), encoding="utf-8")
    (ev / "preferences.jsonl").write_text("".join(json.dumps({"id": e["id"], **e["structured"]}, ensure_ascii=False) + "\n"
                                                  for e in live if e["type"] == "preference"), encoding="utf-8")
    (brand_root / "expert").mkdir(parents=True, exist_ok=True)
    (brand_root / "expert" / "cases.jsonl").write_text("".join(json.dumps({"id": c["id"], **c["structured"]}, ensure_ascii=False) + "\n"
                                                                for c in cases), encoding="utf-8")
    rep["compiled"]["golden eval cases"] += len(golden)
    rep["compiled"] = dict(rep["compiled"])
    write_index(brand_root, live, rep)
    return rep


def write_index(brand_root: Path, live: list[dict], rep: dict) -> None:
    where = {"rule": "Playbook Card (authority 1)", "procedure": "skill context pack", "threshold": "tuning.expert.yaml",
             "correction": "12_learnings.md + evals/golden.jsonl", "preference": "evals/preferences.jsonl + 12_learnings.md",
             "case_label": "expert/cases.jsonl + 12_learnings.md", "fact": "brand brain note"}
    lines = ["# Expert inputs live in this agent", "", f"Compiled {now()}. {len(live)} confirmed inputs.", "",
             "| id | type | scope | by | what | lands in |", "|---|---|---|---|---|---|"]
    for e in live:
        s = e["structured"]
        what = s.get("title") or s.get("claim") or s.get("lesson") or s.get("knob") or s.get("text") or e["raw"]
        lines.append(f"| {e['id']} | {e['type']} | {e['scope']} | {e['by']} | {str(what).replace('|', '/')} | {where[e['type']]} |")
    if rep["refused"]:
        lines += ["", "**Refused** (outside the pack's allowed range, so a [hard] rule cannot be loosened):"]
        lines += [f"- {r['id']}: {r['why']}" for r in rep["refused"]]
    if rep["proposals"]:
        lines += ["", f"**Hard-rule proposals** waiting for code review: {', '.join(rep['proposals'])} (agents/<agent>/expert/rule_proposals.md)"]
    (brand_root / "expert" / "EXPERT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def expert_block(root: Path | None, skill: str) -> list[str]:
    """Context-pack section: this skill's expert procedures (pack and brand), plus the owner's labelled calls."""
    files = sorted((AGENT_DIR / "skills" / skill / "procedures").glob("EX-*.md"))
    if root is not None:
        files += sorted((Path(root) / "expert" / "procedures" / skill).glob("EX-*.md"))
    lines = []
    if files:
        lines += ["## Expert procedures (follow these; they come from the owner or a senior buyer)", ""]
        for f in files:
            lines += [f.read_text(encoding="utf-8").strip(), ""]
    if root is not None and skill == "decision-planner":
        cp = Path(root) / "expert" / "cases.jsonl"
        cases = _rows(cp)
        if cases:
            lines += ["## Past calls the owner labelled", ""]
            lines += [f"- {c.get('verdict', '').upper()}: {c.get('decision')} — {c.get('why')} Next time: {c.get('lesson')} ({c['id']})"
                      for c in cases] + [""]
    return lines


# ------------------------------------------------------------------ learning from what happened

def learn(brand_root: Path) -> dict:
    from core.knowledge.card_outcomes import load_outcomes

    brand_root = Path(brand_root)
    st = state(brand_root)
    live = [e for e in st if e["status"] == "confirmed"]
    outcomes = load_outcomes(brand_root)
    runs = sorted((brand_root / "outputs" / "agent" / "runs").glob("*/actions.jsonl"))
    reads, cites = Counter(), Counter()
    for p in runs:
        for a in _rows(p):
            if a.get("tool") == "Read":
                m = re.search(r"(EX-\d{4})", a.get("action", ""))
                if m:
                    reads[m.group(1)] += 1
            for cid in re.findall(r"MB-EX-\d{4}", json.dumps(a.get("input"), ensure_ascii=False)):
                cites[cid] += 1
    rules = []
    for e in (x for x in live if x["type"] == "rule"):
        cid = "MB-EX-" + e["id"].split("-")[1]
        rec = outcomes.get(cid, {})
        scored = rec.get("scored", 0)
        score = (rec.get("right", 0) + 1) / (scored + 2)
        flag = "review: its calls have mostly been wrong" if scored >= 3 and score < 0.4 else (
            "unused: never cited yet (check its wording and applies_when)" if not cites[cid] and not rec.get("cited") else "")
        rules.append({"id": e["id"], "card": cid, "title": (e["structured"] or {}).get("title"), "cited": cites[cid] + rec.get("cited", 0),
                      "scored": scored, "right": rec.get("right", 0), "wrong": rec.get("wrong", 0), "record": round(score, 2), "flag": flag})
    procs = [{"id": e["id"], "title": (e["structured"] or {}).get("title"), "times_read": reads[e["id"]]}
             for e in live if e["type"] == "procedure"]
    corr = [e for e in live if e["type"] == "correction"]
    groups = {}
    for e in corr:
        key = frozenset(w for w in re.findall(r"[a-z]{4,}", ((e["structured"] or {}).get("lesson") or "").lower()))
        match = next((g for g in groups if len(g & key) / max(1, len(g | key)) >= 0.5), None)
        groups.setdefault(match or key, []).append(e["id"])
    promote = [ids for ids in groups.values() if len(ids) >= 2]
    contradicted = Counter(c for e in corr for c in ((e["structured"] or {}).get("contradicts") or []))
    out = {"inputs": dict(Counter(e["type"] for e in live)), "drafts_waiting": [e["id"] for e in st if e["status"] == "draft"],
           "rules": rules, "procedures": procs, "suggest_new_rule_from_corrections": promote,
           "cards_you_contradicted": dict(contradicted), "logs_intact": {
               "pack": verify(store_path("pack", None)), "brand": verify(store_path("brand", brand_root))}}
    lines = ["# What the agent learned from your input", "", f"{now()}", "",
             f"Inputs live: {out['inputs']}. Drafts waiting for your yes: {', '.join(out['drafts_waiting']) or 'none'}.", ""]
    if rules:
        lines += ["## Your rules in use", "", "| id | rule | cited | scored | right | wrong | record | note |", "|---|---|---|---|---|---|---|---|"]
        lines += [f"| {r['id']} | {r['title']} | {r['cited']} | {r['scored']} | {r['right']} | {r['wrong']} | {r['record']} | {r['flag']} |" for r in rules]
    if procs:
        lines += ["", "## Your procedures", ""] + [f"- {p['id']} {p['title']}: read in {p['times_read']} runs" for p in procs]
    if promote:
        lines += ["", "## Corrections that repeat (make them a rule?)", ""] + [f"- {', '.join(g)}" for g in promote]
    if contradicted:
        lines += ["", "## Library cards your corrections contradict (their weight should drop for this brand)", ""]
        lines += [f"- {c}: {n} times" for c, n in contradicted.items()]
    (brand_root / "expert").mkdir(parents=True, exist_ok=True)
    (brand_root / "expert" / "learning_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


# ------------------------------------------------------------------ interviews: drawing out what you know but have not said
#
# The picker (core/expert/interview_cases.py) chooses the past calls in the brand's own account most worth asking about,
# each with dated evidence and rupees at stake. interview() turns them into a sheet the owner fills in (or a live
# session fills in, agents/<agent>/runtime/interview.md); answers() turns each filled answer into a draft input of
# the type its question was tagged with, linked to its case, so the usual confirm -> compile flow applies.

PHRASE = """You are preparing an interview with the owner of a D2C brand who runs their own Meta ads. The goal is to capture
the judgement behind their past calls (what they noticed, what they expected, what told them, what they would do now) so an
agent can work the way they do. Below are real cases from their own ad account, with the evidence, and draft questions.

For each case write one or two questions, in plain English, to the owner ("you"), the way a respected senior media buyer
would ask across the table. Use the critical decision method: what did you see, what did you expect, what told you, what
would you do now. Make each question specific to the case (name the date and the call). Rules:
- Use only numbers, dates and names that appear in that case's evidence or draft questions. Never invent a number or a reason.
- Never suggest the answer, never judge the owner, never use internal labels (no "verdict", "replay", "case label", "knob").
- Short: at most two sentences per question.
- Tag each question with what the answer becomes, from that case's allowed list: case_label (their verdict and reason on
  that past call), rule (a rule they follow), threshold (a number they use; keep the draft's knob), procedure (how they do
  a task, step by step), fact (something about the business the numbers do not show).
Reply with only JSON: {"C01": [{"ask": "...", "becomes": "case_label", "knob": null}, ...], ...}

Cases:
"""


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text or "")}


def _case_text(c: dict) -> str:
    return "\n".join([c["title"], c.get("change") or "", *c["evidence"], *(q["ask"] for q in c.get("questions") or [])])


def _phrase_ok(c: dict, qs) -> list[dict] | None:
    """The model's questions for one case, or None if any of them breaks the rules (then the templates stay)."""
    if not isinstance(qs, list) or not 1 <= len(qs) <= 3:
        return None
    allowed = {q["becomes"] for q in c["questions"]} | {"case_label", "rule", "fact"}
    knobs = [q.get("knob") for q in c["questions"] if q.get("knob")] + ([c["knob"]] if c.get("knob") else [])
    src = _numbers(_case_text(c))
    out = []
    for q in qs:
        if not isinstance(q, dict) or not str(q.get("ask") or "").strip() or q.get("becomes") not in allowed:
            return None
        if not _numbers(q["ask"]) <= src:  # a number that is not in the evidence: the model made it up
            return None
        knob = q.get("knob") if q.get("knob") in knobs else (knobs[0] if knobs else None)
        if q["becomes"] == "threshold" and not knob:
            return None
        out.append({"ask": q["ask"].strip(), "becomes": q["becomes"], "knob": knob if q["becomes"] == "threshold" else None})
    return out


def phrase_questions(cases: list[dict], model: str = "claude-opus-5-5", batch: int = 12) -> int:
    """Rephrase each case's template questions on the owner's Claude plan. Returns how many cases took the model's wording;
    a case whose model questions break a rule (a number not in its evidence, an unknown answer type) keeps its templates."""
    from core.runtime.subscription import subscription_env
    import os

    done = 0
    removed = subscription_env()
    try:
        for i in range(0, len(cases), batch):
            part = cases[i:i + batch]
            body = json.dumps([{"id": c["id"], "title": c["title"], "change": c.get("change"), "why": c.get("why_interesting"),
                                "evidence": c["evidence"], "draft_questions": c["questions"],
                                "allowed": sorted({q["becomes"] for q in c["questions"]} | {"case_label", "rule", "fact"})}
                               for c in part], ensure_ascii=False, indent=1)
            got = parse_json(asyncio.run(_model(PHRASE + body, model, system="You write interview questions faithfully. Output JSON only."))) or {}
            for c in part:
                qs = _phrase_ok(c, got.get(c["id"]))
                if qs:
                    c["questions"], c["phrased_by"] = qs, "model"
                    done += 1
    finally:
        os.environ.update(removed)
    return done


def _stamp(d: Path) -> str:
    base = datetime.now().strftime("%Y%m%d_%H%M")
    s, n = base, 2
    while (d / f"interview_{s}.json").exists():
        s, n = f"{base}_{n}", n + 1
    return s


def interview(brand_root: Path, skill: str | None = None, model: str = "claude-opus-5-5", use_model: bool = True,
              min_rupees: float | None = None) -> Path:
    """Pick the cases, phrase the questions (model on the plan, or templates), write interview_<stamp>.md and .json.
    Returns the .md path; the .json sits next to it."""
    from core.expert.interview_cases import BECOMES, pick, template_questions

    brand_root = Path(brand_root)
    res = pick(brand_root, min_rupees)
    sym, be = res["sym"], res["basis"]["breakeven_roas"]
    for c in res["cases"]:
        c["questions"], c["phrased_by"] = template_questions(c, sym, be), "template"
    n_model = phrase_questions(res["cases"], model) if use_model and res["cases"] else 0
    for c in res["cases"]:
        c["questions"] = [{"id": f"{c['id']}.{i}", **q, "becomes_words": BECOMES.get(q["becomes"], q["becomes"]), "answer": "",
                           "input_id": None} for i, q in enumerate(c["questions"], 1)]
    out = brand_root / "expert"
    out.mkdir(parents=True, exist_ok=True)
    stamp = _stamp(out)
    sheet = {"sheet": f"interview_{stamp}", "stamp": stamp, "brand": brand_root.name, "created": now(), "skill": skill,
             "phrased_by": (f"the model ({model}) for {n_model} of {len(res['cases'])} cases, templates for the rest" if use_model
                            else "templates (offline, --no-model)"),
             **{k: v for k, v in res.items() if k != "sym"}, "sym": sym}
    jp = out / f"interview_{stamp}.json"
    _write_sheet(jp, sheet, brand_root)
    return jp.with_suffix(".md")


def _brand_arg(brand_root: Path) -> str:
    try:
        return Path(brand_root).resolve().relative_to(REPO.resolve()).as_posix()
    except ValueError:
        return Path(brand_root).as_posix()


def _when(c: dict) -> str:
    from core.expert.interview_cases import day

    if not c.get("date"):
        return "—"
    return day(c["date"]) + (f" to {day(c['date_to'])}" if c.get("date_to") and c["date_to"] != c["date"] else "")


def sheet_md(s: dict, brand_root: Path) -> str:
    """The readable sheet: each case's evidence, its questions and a blank slot under each (read back by `answers`)."""
    from core.expert.interview_cases import inr, unit

    sym, m, cases, b, lo = s["sym"], s["materiality"], s["cases"], s["basis"], s["left_out"]
    ranked = [c for c in cases if c.get("rupees") is not None]
    bar = (f"{m['default_basis']}" if m["set_by"] == "default" else "the bar you set")
    lines = ["# Your calls, and why you made them", "",
             f"Interview sheet `{s['sheet']}` for {s['brand']}, made {s['created'][:10]}. Account data to {b.get('data_to') or 'n/a'}. "
             f"Questions written by {s['phrased_by']}.", "",
             "**How this works.** Each case below is a real call from your own ad account, with the numbers before and after. "
             "Answer in your own words in the space under each question: what you saw, what you expected, what told you, what "
             "you would do now. Short answers are fine; skip anything you do not want to answer. Nothing you write changes the "
             "agent until you confirm it.", "",
             f"When you are done, run `python -m core.expert answers {_brand_arg(brand_root)} {s['sheet']}.json`. Each answer "
             "becomes a draft; you check each one (`python -m core.expert show`, then `confirm`), and `compile` puts it into the "
             "agent. Or open Claude Code and say \"run my interview\": it asks you one case at a time and fills this in with you.", "",
             f"**What is in here.** {len(ranked)} cases ranked by {unit(sym)}s at stake (gross profit, never spend), then "
             f"{len(cases) - len(ranked)} about habits and numbers with no {unit(sym)} figure. The bar is {inr(m['bar'], sym)}: {bar}."
             + (f" {lo['n']} smaller cases, worth {inr(lo['rupees'], sym)} together, were left out; to see them, run the interview "
                "with `--min-rupees 0`." if lo["n"] else ""), "",
             f"**Words used.** ROAS = sales per {unit(sym)} of ads, as Meta reports them. Break-even ROAS = {b['breakeven_roas']}: below "
             f"it, ads lose money after product costs. Gross profit = {b['gross_profit']}. "
             + (f"Target cost per sale: {inr(b['target_cpa'], sym)}. " if b.get("target_cpa") else "")
             + "\"The agent's switch-off point\" = a campaign has spent at least 1.5 times your target cost per sale and its "
             "7-day ROAS is under half of break-even.", ""]
    if s.get("missing"):
        lines += ["**Not available, so some kinds of question are missing:** " + "; ".join(s["missing"]) + ".", ""]
    lines += ["| # | Case | When | At stake |", "|---|---|---|---|"]
    for c in cases:
        at = inr(c["rupees"], sym) if c.get("rupees") is not None else "—"
        lines.append(f"| {c['id']} | {c['title'].replace('|', '/')} | {_when(c)} | {at} |")
    for c in cases:
        lines += ["", "---", "", f"## {c['id']} · {c['title']}", ""]
        meta = [f"**When:** {_when(c)}"] if c.get("date") else []
        if c.get("change") and c["change"] not in ("your usual way", "pack default"):
            meta.append(f"**What changed:** {c['change']}")
        if c.get("rupees") is not None:
            meta.append(f"**At stake:** {inr(c['rupees'], sym)} ({c['rupees_basis']})")
        meta.append(f"**Why ask:** {c['why_interesting']}")
        lines += ["  \n".join(meta), "", "**What the numbers show**", ""]
        for e in c["evidence"]:
            lines.append(("    - " + e.strip()) if e.startswith("    ") else f"- {e}")
        for q in c["questions"]:
            lines += ["", f"**{q['id']}** {q['ask']}", "", f"_Your answer becomes {q['becomes_words']}._", "",
                      f"<!-- answer {q['id']}: write your answer between this line and the end line -->",
                      q.get("answer") or "", f"<!-- end answer {q['id']} -->"]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ answers: a filled-in sheet becomes draft inputs

ANSWER_RE = re.compile(r"<!-- answer (C\d+\.\d+)[^>]*-->(.*?)<!-- end answer \1 -->", re.S)
DIRECT_UNITS = {"decisions.max_scale_pct_48h", "decisions.replay_window_days", "decisions.kill_floor_cpa_multiple",
                "creative.library_min_spend"}  # a lone number in the answer is already in the knob's own unit


def read_md_answers(p: Path) -> dict[str, str]:
    if not p.exists():
        return {}
    return {qid: txt.strip() for qid, txt in ANSWER_RE.findall(p.read_text(encoding="utf-8"))}


def sheet_path(brand_root: Path, sheet: str) -> Path:
    """The sheet's .json from a path or a bare name (interview_<stamp>, with .json or .md), also looked up in <brand>/expert/."""
    p = Path(sheet)
    stem = (p.with_suffix(".json") if p.suffix in (".json", ".md") else Path(str(p) + ".json")).name
    for d in (p.parent, Path(brand_root) / "expert"):
        if (d / stem).exists():
            return d / stem
    raise FileNotFoundError(f"no interview sheet {sheet} (also looked in {Path(brand_root) / 'expert'})")


def _sentences(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", text) if x.strip()]


def template_structured(kind: str, answer: str, c: dict, q: dict) -> dict:
    """The structured form without a model: the owner's words kept whole, nothing guessed. A threshold gets a value only
    when the answer holds exactly one number already in the knob's unit; otherwise you fill it in before confirming."""
    first = (_sentences(answer) or [answer])[0]
    if kind == "case_label":
        return {"decision": c["title"] + (f", {_when(c)}" if c.get("date") else ""), "verdict": "", "why": answer, "lesson": "",
                "situation": [c["category"]] + ([c["sale"]] if c.get("sale") else [])}
    if kind == "rule":
        return {"title": first[:90], "claim": first, "body": answer, "steps": [], "exceptions": [], "skill": "decision-planner",
                "also_skills": [], "topic": c["category"], "hard": "false",
                "applies_when": {"spend_tier": ["any"], "conversion_volume": ["any"], "aov_tier": ["any"], "market": ["any"]}}
    if kind == "threshold":
        nums = re.findall(r"\d+(?:\.\d+)?", answer.replace(",", ""))
        value = None
        if q.get("knob") in DIRECT_UNITS and len(nums) == 1:
            value = float(nums[0]) if "." in nums[0] else int(nums[0])
        return {"knob": q.get("knob"), "value": value, "why": answer}
    if kind == "procedure":
        return {"title": f"How I run {c['sale']}" if c.get("sale") else c["title"], "skill": "decision-planner",
                "when": c.get("sale") or "", "steps": [{"step": x, "why": "", "check": ""} for x in _sentences(answer)],
                "decision_points": [], "thresholds": [], "output": ""}
    if kind == "fact":
        return {"file": "05_offers_and_calendar.md" if c.get("sale") else "02_products.md", "text": answer}
    return {"lesson": answer}


def structure_answer(kind: str, answer: str, c: dict, q: dict, brand_root: Path, model: str) -> dict | None:
    text = (f"Interview question: {q['ask']}\n\nWhat the owner's own ad account showed ({c['title']}):\n"
            + "\n".join(f"- {e.strip()}" for e in c["evidence"])
            + (f"\n\nThe number this is about: tuning knob {q['knob']}." if q.get("knob") else "")
            + f"\n\nThe owner's answer (the expert's words; structure only what they said):\n{answer}")
    s = structure(kind, text, brand_root, model)
    if s and kind == "threshold" and not s.get("knob"):
        s["knob"] = q.get("knob")
    if s and kind == "case_label" and not s.get("decision"):
        s["decision"] = c["title"]
    return s


def _sha(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def _write_sheet(jp: Path, sheet: dict, brand_root: Path) -> None:
    """Write the sheet's .json and readable .md; the .json keeps a fingerprint of the .md so a later owner edit is
    recognised even when both files share a timestamp (file times are too coarse on some systems)."""
    md = sheet_md(sheet, brand_root)
    sheet["md_sha"] = _sha(md)
    jp.write_text(json.dumps(sheet, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    jp.with_suffix(".md").write_text(md, encoding="utf-8")


def answers(brand_root: Path, sheet: str, use_model: bool = True, by: str = "owner", model: str = "claude-opus-5-5") -> dict:
    """Every filled answer in the sheet (its .json, or the edited .md next to it) becomes a draft input of its tagged type,
    linked to its case (source "interview <stamp> case <id> question <qid>", plus the case's evidence). Running it again
    adds only new or changed answers; a changed answer replaces its earlier draft. Unanswered questions stay open."""
    brand_root = Path(brand_root)
    jp = sheet_path(brand_root, sheet)
    s = json.loads(jp.read_text(encoding="utf-8"))
    mp = jp.with_suffix(".md")
    md = read_md_answers(mp)
    if mp.exists() and s.get("md_sha"):  # the owner edited the .md if it is no longer what we last wrote
        md_newer = _sha(mp.read_text(encoding="utf-8")) != s["md_sha"]
    else:
        md_newer = mp.exists() and mp.stat().st_mtime > jp.stat().st_mtime
    st = state(brand_root)
    rep = {"sheet": str(jp), "added": [], "already": [], "replaced": [], "open": [], "conflicts": []}
    for c in s["cases"]:
        for q in c["questions"]:
            a_json, a_md = (q.get("answer") or "").strip(), md.get(q["id"], "").strip()
            if a_json and a_md and a_json != a_md:
                rep["conflicts"].append({"id": q["id"], "used": "the .md" if md_newer else "the .json"})
                ans = a_md if md_newer else a_json
            else:
                ans = a_json or a_md
            if not ans:
                rep["open"].append({"id": q["id"], "case": c["title"], "ask": q["ask"]})
                continue
            src = f"interview {s['stamp']} case {c['id']} question {q['id']}"
            prior = [e for e in st if e.get("source") == src]
            if prior and prior[-1]["raw"].strip() == ans:
                rep["already"].append({"id": q["id"], "input": prior[-1]["id"]})
                q["answer"], q["input_id"] = ans, prior[-1]["id"]
                continue
            for e in prior:
                if e["status"] == "draft":
                    set_status(brand_root, e["id"], "rejected", f"answer to {q['id']} changed in the interview sheet", by)
                    rep["replaced"].append(e["id"])
            kind = q["becomes"]
            structured = (structure_answer(kind, ans, c, q, brand_root, model) if use_model else None) \
                or template_structured(kind, ans, c, q)
            e = add(brand_root, kind, ans, by=by, structured=structured, source=src, skill="decision-planner", auto=False,
                    case={"sheet": s["sheet"], "id": c["id"], "question": q["id"], "ask": q["ask"], "title": c["title"],
                          "category": c["category"], "date": c.get("date"), "date_to": c.get("date_to"),
                          "campaign": c.get("campaign"), "rupees": c.get("rupees"), "evidence": c["evidence"]})
            st = state(brand_root)
            q["answer"], q["input_id"] = ans, e["id"]
            rep["added"].append({"id": q["id"], "input": e["id"], "type": kind})
    s["answers_read"] = now()
    _write_sheet(jp, s, brand_root)  # keep the readable sheet in step with what was read
    return rep


# ------------------------------------------------------------------ Phase 5 exit gate

GATE_RULES = 30   # confirmed founder and expert rules (incl. case studies) the playbook asks for before the gate opens


def gate(brand_root: Path, today=None) -> dict:
    """Where the founder-reasoning gate stands: confirmed founder/expert rules, brand preferences, verified sales-calendar
    confounders, and the anti-mirage proof (every sale-only winner of this brand blocked on an everyday day)."""
    import importlib.util

    import pandas as pd

    brand_root = Path(brand_root)
    st = state(brand_root)
    conf = [e for e in st if e["status"] == "confirmed"]
    founder = REPO / "knowledge" / "playbooks" / "meta" / "founder.jsonl"
    n_founder = sum(1 for line in founder.read_text(encoding="utf-8").splitlines() if line.strip()) if founder.exists() else 0
    rules = [e for e in conf if e["type"] in ("rule", "case_study")]
    prefs = [e for e in conf if e["scope"] == "brand"]
    drafts = Counter(e["by"] for e in st if e["status"] == "draft")
    cal = brand_root / "inputs" / "sales_calendar.csv"
    c = pd.read_csv(cal) if cal.exists() else pd.DataFrame()
    status = c["status"].astype(str).str.lower().value_counts().to_dict() if "status" in c else {}
    import sys

    v = sys.modules.get("validators")
    if v is None:
        spec = importlib.util.spec_from_file_location("validators", AGENT_DIR / "validators.py")
        v = importlib.util.module_from_spec(spec)
        sys.modules["validators"] = v
        spec.loader.exec_module(v)
    so = v.sale_only_ads(brand_root)
    day = pd.Timestamp(today) if today else None
    if day is None:  # an everyday day: the first day of the last 120 with no confirmed sale within the lead time
        conf_c = c[c.get("status", pd.Series(dtype=str)).astype(str).str.lower().eq("confirmed")] if len(c) else c
        for d in pd.date_range(end=pd.Timestamp.today().normalize(), periods=120)[::-1]:
            if not len(conf_c) or not ((pd.to_datetime(conf_c.start_date) - pd.Timedelta(days=v.SALE_LEAD_DAYS) <= d)
                                       & (pd.to_datetime(conf_c.end_date) >= d)).any():
                day = d
                break
    blocked = [aid for aid in so
               if v.sale_mirage({"action": "relaunch", "entity_id": aid}, so, c if len(c) else None, day).status == "BLOCK"]
    out = {"founder_cards": n_founder, "confirmed_rules": len(rules) + n_founder, "rules_needed": GATE_RULES,
           "brand_preferences": len(prefs), "drafts_waiting": dict(drafts),
           "calendar": {"confirmed": int(status.get("confirmed", 0)), "draft": int(status.get("draft", 0))},
           "anti_mirage": {"sale_only_winners": len(so), "blocked_on_everyday_day": len(blocked),
                           "day_tested": str(day.date()) if day is not None else None, "ok": len(blocked) == len(so)}}
    out["open"] = ([f"{GATE_RULES - out['confirmed_rules']} more confirmed rules"] if out["confirmed_rules"] < GATE_RULES else []) \
        + ([f"{out['calendar']['draft']} draft calendar events to confirm"] if out["calendar"]["draft"] else []) \
        + ([] if out["anti_mirage"]["ok"] else ["a sale-only winner got past R23"])
    return out
