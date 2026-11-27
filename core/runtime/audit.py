"""Harness audit for a Deep Agents run: was the work actually done, and do the brief's numbers trace back?

Lesson from the 16 Nov evals: a run that never opened its inputs looks exactly like a bad agent. So before
anyone reads a brief, this checks which steps ran, which context packs were read, whether the reviewer and
notify_owner were called, and which numbers in the brief cannot be found in any script output.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

NUM = re.compile(r"(?<![\w.])(₹\s?)?(-?\d[\d,]*(?:\.\d+)?)\s?(%|x|lakh|lac|l|cr|crore|k)?(?![\w])", re.I)
SCALE = {"lakh": 1e5, "lac": 1e5, "l": 1e5, "cr": 1e7, "crore": 1e7, "k": 1e3}
SRC_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def brief_numbers(text: str) -> list[tuple[str, float, int]]:
    """(as written, value, decimals shown) for each number worth tracing in the brief."""
    text = re.sub(r"\b(T|A)-[\w-]+", " ", text)          # ticket ids
    text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", " ", text)    # dates
    text = re.sub(r"\b\d{6,}\b", lambda m: m.group(0) if "," in m.group(0) else " ", text)  # Meta entity ids
    out = []
    for m in NUM.finditer(text):
        raw, unit = m.group(2), (m.group(3) or "").lower()
        try:
            v = float(raw.replace(",", ""))
        except ValueError:
            continue
        dec = len(raw.split(".")[1]) if "." in raw else 0
        if not m.group(1) and not unit and dec == 0 and abs(v) <= 31:
            continue  # counts, ranks, days, list numbers
        if not unit and dec == 0 and 1900 <= v <= 2100:
            continue  # years
        if unit in SCALE:
            v *= SCALE[unit]
        out.append((m.group(0).strip(), v, dec if unit not in SCALE else -1))
    return out


def source_numbers(paths: list[Path]) -> list[float]:
    vals: set[float] = set()
    for p in paths:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = re.sub(r"\\u[0-9a-fA-F]{4}", " ", text)  # JSON escapes (the rupee sign is ₹) would glue digits on
        for s in SRC_NUM.findall(text.replace(",", "")):
            try:
                vals.add(abs(float(s)))  # the brief says 'lost ₹1.5 lakh' for -154,266
            except ValueError:
                pass
    return sorted(vals)


def traced(value: float, decimals: int, sources: list[float], is_pct: bool) -> bool:
    value = abs(value)
    cands = [value] + ([value / 100] if is_pct else [])
    for c in cands:
        tol = (0.5 * 10 ** -decimals) if decimals >= 0 else abs(c) * 0.01  # lakh/crore: 1% for rounding
        tol = max(tol, abs(c) * 0.005)
        lo, hi = c - tol, c + tol
        # sources are sorted: binary search would do, a scan is fast enough for one brief
        import bisect
        i = bisect.bisect_left(sources, lo)
        if i < len(sources) and sources[i] <= hi:
            return True
    return False


def trace_brief(brief: Path, sources: list[Path]) -> dict:
    if not brief.exists():
        return {"brief": False, "numbers": 0, "untraced": []}
    src = source_numbers(sources)
    nums = brief_numbers(brief.read_text(encoding="utf-8"))
    untraced = [raw for raw, v, d in nums if not traced(v, d, src, raw.endswith("%"))]
    return {"brief": True, "numbers": len(nums), "untraced": sorted(set(untraced))}


def run_audit(ws_root: Path, job_steps: list[str], steps_run: list[str], tool_calls: list[dict]) -> dict:
    outputs = ws_root / "outputs"
    reads = [c["input"] for c in tool_calls if c["name"] == "read_file"]
    read_paths = {str(r.get("file_path") or r.get("path") or "") for r in reads if isinstance(r, dict)}
    packs = {s: f"/workspace/outputs/{s}/context.md" for s in job_steps}
    unread = [s for s, p in packs.items() if s in steps_run and p not in read_paths]
    # Context packs and script summaries only: the big CSVs hold so many numbers that almost anything would match.
    sources = list(outputs.glob("*/context.md")) + list(outputs.glob("*/*.json"))
    sources = [p for p in sources if p.parent.name not in ("agent", "dashboard")]
    names = [c["name"] for c in tool_calls]
    return {
        "steps_required": job_steps,
        "steps_run": steps_run,
        "steps_missed": [s for s in job_steps if s not in steps_run],
        "context_packs_unread": unread,
        "subagents_called": [c["input"].get("subagent_type") for c in tool_calls if c["name"] == "task" and isinstance(c["input"], dict)],
        "reviewer_called": any(c["name"] == "task" and isinstance(c["input"], dict) and c["input"].get("subagent_type") == "reviewer" for c in tool_calls),
        "notify_owner_called": "notify_owner" in names,
        "tool_calls": {n: names.count(n) for n in sorted(set(names))},
        "number_trace": trace_brief(outputs / "agent" / "brief.md", sources),
    }


def summary_line(a: dict) -> str:
    parts = [f"steps {len(a['steps_run'])}/{len(a['steps_required'])}"]
    if a["context_packs_unread"]:
        parts.append(f"MISSED {len(a['context_packs_unread'])} OF {len(a['steps_run'])} CONTEXT PACKS: {a['context_packs_unread']}")
    nt = a["number_trace"]
    parts.append(f"brief {'written' if nt['brief'] else 'MISSING'}; {nt['numbers']} numbers, {len(nt['untraced'])} untraced")
    parts.append(f"reviewer {'yes' if a['reviewer_called'] else 'NO'}; notify {'yes' if a['notify_owner_called'] else 'NO'}")
    return " | ".join(parts)


if __name__ == "__main__":
    import sys
    print(json.dumps(trace_brief(Path(sys.argv[1]), [Path(p) for p in sys.argv[2:]]), indent=2))
