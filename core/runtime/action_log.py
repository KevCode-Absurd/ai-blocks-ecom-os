"""Every action the agent took, in plain words: what it did, why it said it was doing it, and what came back.

    python -m core.runtime.action_log clients/brand-01/outputs/agent/runs/<run_id>

Reads a run's transcript.jsonl (subscription engine) and writes next to it:
- actions.jsonl  one row per action, hash-chained (each row holds the SHA-256 of the row before), so an edit
                 made afterwards shows up when `verify` re-computes the chain;
- actions.md     the same as a numbered list an owner can read: who acted (the lead agent or a subagent),
                 the action, the reason the agent gave just before it, and the result.
The run's last hash is written to the decision ledger by run.py, tying the readable log to the tamper-evident one.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

GENESIS = "0" * 64


def _short(v, n: int | None = None) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    s = " ".join(s.split())
    return s if n is None or len(s) <= n else s[:n] + "…"


def _virtual(p: str, roots: dict[str, str]) -> str:
    q = (p or "").replace("\\", "/")
    for real, v in roots.items():
        if q.lower().startswith(real.lower().rstrip("/") + "/"):
            return v + q[len(real.rstrip("/")) + 1:]
    return q


def describe(name: str, inp: dict, roots: dict[str, str]) -> str:
    n = name.split("__")[-1]
    if n == "Read":
        rng = ""
        if inp.get("offset") or inp.get("limit"):
            start = int(inp.get("offset") or 1)
            rng = f" (lines {start}–{start + int(inp['limit']) - 1})" if inp.get("limit") else f" (from line {start})"
        return f"Read {_virtual(inp.get('file_path', ''), roots)}{rng}"
    if n == "Grep":
        return f"Searched files for “{inp.get('pattern')}” in {_virtual(inp.get('path') or '.', roots)}"
    if n == "Glob":
        return f"Listed files matching {inp.get('pattern')} in {_virtual(inp.get('path') or '.', roots)}"
    if n in ("Write", "Edit"):
        return f"{'Wrote' if n == 'Write' else 'Edited'} {_virtual(inp.get('file_path', ''), roots)}"
    if n in ("Agent", "Task"):
        return f"Asked the {inp.get('subagent_type')} subagent: {inp.get('description') or _short(inp.get('prompt'), 200)}"
    if n == "run_job_step":
        return f"Ran the {inp.get('skill')} step (its scripts, its expert cards and its context pack)"
    if n == "get_cards":
        return f"Searched the expert library: “{inp.get('question')}”" + (f" (skill {inp['skill']})" if inp.get("skill") else "")
    if n == "read_cards":
        return f"Opened expert cards {', '.join(inp.get('ids') or [])}"
    if n == "similar_ads":
        return f"Looked for past ads like {('ad ' + str(inp['ad_id'])) if inp.get('ad_id') else '“' + str(inp.get('description')) + '”'}"
    if n == "query_warehouse":
        return f"Queried the warehouse: {_short(inp.get('sql'))}"
    if n == "draft_ticket":
        t = inp.get("ticket") or {}
        return f"Proposed ticket {t.get('ticket_id', '(new)')}: {t.get('action')} on {t.get('entity_name') or t.get('entity_id')}"
    if n == "notify_owner":
        return "Sent the owner a summary"
    if n == "meta_write":
        return f"Asked to change the Meta account for ticket {inp.get('ticket_id')}"
    return f"{n} {_short(inp, 300)}"


def summarise(name: str, text: str, is_error: bool, roots: dict[str, str] | None = None) -> str:
    n = name.split("__")[-1]
    text = re.sub(r"<tools-used-before-summary>.*?</tools-used-before-summary>", "", text or "", flags=re.S)
    if "[Subagent hand-back]" in text:  # the harness's framing paragraph, not the subagent's answer
        head, _, rest = text.partition("[Subagent hand-back]")
        text = head + (rest.split("The report follows:", 1)[1] if "The report follows:" in rest else rest)
    text = text.strip()
    if is_error:
        return "REFUSED or failed: " + _short(text, 400)
    try:
        d = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        d = None
    if n == "get_cards" and isinstance(d, dict):
        s = [f"{c['id']} {c['title']}" for c in d.get("strong", [])]
        return f"{len(s)} strong matches: " + "; ".join(s) + (f" (+{len(d.get('possible', []))} possible, by claim)" if d.get("possible") else "")
    if n == "draft_ticket" and isinstance(d, dict):
        fails = [f"{c['rule']}: {c['reason']}" for c in d.get("checks", []) if c.get("status") == "FAIL"]
        return f"validator {d.get('verdict')}" + (" — " + "; ".join(fails) if fails else "")
    if n == "run_job_step" and isinstance(d, dict):
        scripts = d.get("scripts") or []
        bad = [s["script"] for s in scripts if not s.get("ok")]
        return f"{len(scripts)} scripts, {len(bad)} failed{(' (' + ', '.join(bad) + ')') if bad else ''}; {len(d.get('cards') or [])} cards; pack {_virtual(str(d.get('context_pack')), roots or {})}"
    if n == "query_warehouse":
        return f"{max(0, text.count(chr(10)))} rows"
    if n == "similar_ads" and isinstance(d, dict):
        g = d.get("group") or {}
        return f"{g.get('ads')} lookalikes, group index {g.get('index')}"
    if n == "Read":
        return f"{text.count(chr(10)) + 1} lines read"
    if n in ("Agent", "Task"):
        return "answered: " + _short(text, 500)
    return _short(text, 300)


def actions_from_transcript(msgs: list[dict], roots: dict[str, str] | None = None) -> list[dict]:
    roots = roots or {}
    actor_of = {}  # tool_use id of a subagent call -> subagent name
    last_text: dict[str | None, str] = {}
    acts, by_id = [], {}
    for m in msgs:
        kind = m.get("type")
        parent = m.get("parent_tool_use_id")
        actor = actor_of.get(parent, "lead agent") if parent else "lead agent"
        content = m.get("content") if isinstance(m.get("content"), list) else []
        if kind == "AssistantMessage":
            for b in content:
                if not isinstance(b, dict):
                    continue
                if b.get("text"):
                    last_text[parent] = b["text"]
                elif b.get("name") and b.get("id"):
                    inp = b.get("input") or {}
                    if b["name"] in ("Agent", "Task"):
                        actor_of[b["id"]] = inp.get("subagent_type") or "subagent"
                    a = {"n": len(acts) + 1, "actor": actor, "tool": b["name"].split("__")[-1],
                         "action": describe(b["name"], inp, roots), "why": _short(last_text.get(parent, "")),
                         "input": inp, "result": None, "error": False}
                    last_text[parent] = ""
                    acts.append(a)
                    by_id[b["id"]] = a
        elif kind == "UserMessage":
            for b in content:
                if isinstance(b, dict) and b.get("tool_use_id") in by_id:
                    a = by_id[b["tool_use_id"]]
                    c = b.get("content")
                    text = "\n".join(x.get("text", "") for x in c if isinstance(x, dict)) if isinstance(c, list) else str(c or "")
                    a["error"] = bool(b.get("is_error")) or text.startswith(("REFUSED", "SQL ERROR", "TOOL ERROR"))
                    a["result"] = summarise(a["tool"], text, a["error"], roots)
                    a["output"] = text  # the full tool output, kept in actions.jsonl
    return [scrub(a, roots) for a in acts]


def _path_map(roots: dict[str, str]) -> list[tuple[re.Pattern, str]]:
    """The workspace and agent folders become /workspace/ and /agent/; the user's home and the Python install
    (which show up in tracebacks and tool spill-over notes) become ~ and <python>. Longest path first."""
    pairs = {**{r: v for r, v in roots.items()}, str(Path(sys.prefix)): "<python-env>/", str(Path(sys.base_prefix)): "<python>/",
             str(Path.home()): "~/"}
    out = []
    for real, v in sorted(pairs.items(), key=lambda kv: -len(kv[0])):
        body = re.escape(real.replace("\\", "/").rstrip("/")).replace("/", r"[\\/]+")
        out.append((re.compile(body + r"[\\/]*", re.I), v))
    return out


def scrub(obj, roots: dict[str, str], _maps=None):
    """Remove local paths from everything the log keeps, so a log can be shared without exposing the machine."""
    maps = _maps or _path_map(roots)
    if isinstance(obj, str):
        for rx, v in maps:
            obj = rx.sub(v, obj)
        return obj
    if isinstance(obj, dict):
        return {k: scrub(v, roots, maps) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub(v, roots, maps) for v in obj]
    return obj


def chain(acts: list[dict]) -> list[dict]:
    prev = GENESIS
    for a in acts:
        body = json.dumps({k: v for k, v in a.items() if k not in ("prev_hash", "hash")}, ensure_ascii=False,
                          sort_keys=True, default=str)
        a["prev_hash"] = prev
        a["hash"] = prev = hashlib.sha256((prev + body).encode("utf-8")).hexdigest()
    return acts


def verify(path: Path) -> bool:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    stored = [r["hash"] for r in rows]
    return [a["hash"] for a in chain([{k: v for k, v in r.items() if k not in ("prev_hash", "hash")} for r in rows])] == stored


def render(acts: list[dict], title: str) -> str:
    lines = [f"# What the agent did: {title}", "",
             f"{len(acts)} actions. Each line: who acted, what they did, the reason they gave, and what came back. "
             "The tamper-evident copy is actions.jsonl next to this file.", ""]
    for a in acts:
        lines.append(f"{a['n']}. **{a['action']}**" + (f"  _({a['actor']})_" if a["actor"] != "lead agent" else ""))
        if a["why"]:
            lines.append(f"   - Why: {a['why']}")
        if a["result"]:
            lines.append(f"   - {'⚠ ' if a['error'] else ''}Result: {a['result']}")
    return "\n".join(lines) + "\n"


def write(run_dir: Path, roots: dict[str, str] | None = None, title: str | None = None) -> dict:
    t = run_dir / "transcript.jsonl"
    msgs = [json.loads(line) for line in t.read_text(encoding="utf-8").splitlines() if line.strip()] if t.exists() else []
    acts = chain(actions_from_transcript(msgs, roots))
    (run_dir / "actions.jsonl").write_text("".join(json.dumps(a, ensure_ascii=False, default=str) + "\n" for a in acts),
                                           encoding="utf-8")
    (run_dir / "actions.md").write_text(render(acts, title or run_dir.name), encoding="utf-8")
    return {"actions": len(acts), "errors": sum(a["error"] for a in acts), "last_hash": acts[-1]["hash"] if acts else GENESIS,
            "md": str(run_dir / "actions.md")}


if __name__ == "__main__":
    d = Path(sys.argv[1])
    from core.engine.workspace import AGENT_DIR

    ws = d.resolve().parents[3]  # <brand>/outputs/agent/runs/<run_id>
    print(json.dumps(write(d, {ws.as_posix(): "/workspace/", AGENT_DIR.resolve().as_posix(): "/agent/"}), indent=2))
