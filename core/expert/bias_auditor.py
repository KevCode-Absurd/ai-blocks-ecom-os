"""Bias audit: check the buyer's habits and stated rules against what actually happened to gross profit.

    python -m core.expert.bias_auditor clients/brand-01 [--propose]

Reads the decision replay (outputs/decision-planner/replay_events.csv, slow_kills.csv), the campaign profit table
(outputs/data-analyst/retro_campaigns.csv), the brand's targets and the tuning knobs. No model: every number is counted.

Each finding is one habit, with the rupees it cost (or made), how often it happened, the stated rule it breaks or
supports, and a proposed guardrail in plain words. Two kinds:
  bias      a habit that cost gross profit (slow kills, raises above the step limit, judging on ROAS not profit,
            launches left running that never paid back, a ROAS target below break-even)
  instinct  a place where the buyer beat the rule (a raise above the limit that paid, a pause that saved money early),
            kept so the guardrail does not throw away judgement that works

`--propose` adds each bias's guardrail to the brand's expert inputs as a draft (by "bias_auditor"); nothing changes the
agent until the owner confirms it (python -m core.expert confirm). A guardrail already proposed is not proposed twice.
Writes clients/<brand>/expert/bias_audit.json and bias_audit.md.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from core.engine.tuning import Tuning
from core.engine import currency as _cur

MIN_EVENTS = 5   # a habit needs at least this many decisions before it is called a habit


def _csv(p: Path) -> pd.DataFrame | None:
    return pd.read_csv(p) if p.exists() else None


def _json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def lakh(x: float) -> str:
    x = float(x)
    if not _cur.is_inr():   # another currency: its own symbol and units; INR below exactly as always
        return _cur.money(x)
    s = "-" if x < 0 else ""
    x = abs(x)
    return f"{s}₹{x / 1e7:.2f} crore" if x >= 1e7 else f"{s}₹{x / 1e5:.1f} lakh" if x >= 1e5 else f"{s}₹{x:,.0f}"


def stated_rules(brand_root: Path) -> list[dict]:
    """Founder and expert cards that say something about kills, raises, profit or launches: what the buyer says they do."""
    out = []
    repo = Path(__file__).resolve().parents[2]
    for p in [repo / "knowledge/playbooks/meta/founder.jsonl", repo / "knowledge/playbooks/meta/expert.jsonl",
              brand_root / "knowledge/expert_cards.jsonl"]:
        if p.exists():
            out += [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    return out


def _match(rules: list[dict], words: tuple[str, ...]) -> list[str]:
    hits = []
    for r in rules:
        t = f"{r.get('title', '')} {r.get('claim', '')}".lower()
        if any(w in t for w in words):
            hits.append(f"{r['id']}: {r.get('title')}")
    return hits


def audit(brand_root: str | Path) -> dict:
    root = Path(brand_root)
    o = root / "outputs"
    ev = _csv(o / "decision-planner/replay_events.csv")
    if ev is None or ev.empty:
        return {"status": "NO_DATA", "why": "run decision-planner/decision_replay.py first", "findings": []}
    rs = _json(o / "decision-planner/replay_summary.json")
    be = rs.get("breakeven_roas")
    t = Tuning(root)
    step = float(t.get("decisions.max_scale_pct_48h", 20))
    rules = stated_rules(root)
    brain = _json(root / "brand_brain.json")
    target = (brain.get("economics") or {}).get("target_roas")
    ev["day"] = pd.to_datetime(ev["day"])
    span = f"{ev.day.min():%d %b %Y} to {ev.day.max():%d %b %Y}"
    f: list[dict] = []

    # 1. Slow kills: the kill rule fired and the pause came days later.
    p = ev[(ev.action == "pause") & ev.kill_rule_fired.notna() & (ev.days_late > 0)]
    if len(p) >= MIN_EVENTS:
        lost = float(-p.gp_lost_while_late.clip(upper=0).sum())
        med = float(p.days_late.median())
        f.append({"id": "slow_kills", "kind": "bias", "title": "Losers paused days after the kill rule fired",
                  "rupees": -lost, "events": int(len(p)),
                  "evidence": f"{len(p)} pauses came after the kill rule had fired, a median {med:.1f} days late "
                              f"(a quarter took over {p.days_late.quantile(.75):.0f} days). Gross profit lost while waiting: {lakh(lost)}.",
                  "stated": _match(rules, ("kill", "pause", "switch off", "turn off")),
                  "guardrail": {"type": "rule", "title": "Pause within 2 days of the kill rule firing",
                                "claim": "When the kill rule fires (1.5x target CPA spent and 7-day ROAS under half of break-even), "
                                         "pause within 2 days unless a confirmed sale starts within 3 days.",
                                "exceptions": ["a confirmed sale starts within 3 days", "tracking is broken (signal QA not PASS)"],
                                "skill": "decision-planner", "topic": "kill_rules"}})

    # 2. Raises above the step limit, and how they did against small raises.
    s = ev[ev.action == "scale_up"].copy()
    if len(s) >= MIN_EVENTS:
        big, small = s[s.change_pct > step], s[s.change_pct <= step]
        if len(big) >= MIN_EVENTS:
            paid_big = float((big.verdict == "paid").mean())
            paid_small = float((small.verdict == "paid").mean()) if len(small) else None
            gp_big = float(big.gp_change_7d.sum())
            f.append({"id": "over_scaling", "kind": "bias", "title": f"Budget raised more than {step:.0f}% at once",
                      "rupees": gp_big, "events": int(len(big)),
                      "evidence": f"{len(big)} of {len(s)} raises were above {step:.0f}% (median +{big.change_pct.median():.0f}%). "
                                  f"{paid_big:.0%} of them paid for the added money, against "
                                  + (f"{paid_small:.0%} of the {len(small)} raises at or under {step:.0f}%. " if paid_small is not None else "no smaller raises to compare. ")
                                  + f"Gross profit in the 7 days after the big raises: {lakh(gp_big)}. The agent already holds "
                                  f"itself to {step:.0f}% (rules.md R4, a hard rule), so this is about raises made by hand.",
                      "stated": _match(rules, ("scale", "raise", "budget", "increase")), "guardrail": None})
            won = big[big.verdict == "paid"]
            if len(won) >= 3:
                f.append({"id": "big_raises_that_paid", "kind": "instinct", "title": "Big raises that did pay",
                          "rupees": float(won.gp_change_7d.sum()), "events": int(len(won)),
                          "evidence": f"{len(won)} raises above {step:.0f}% paid for themselves "
                                      f"(median +{won.change_pct.median():.0f}%, pre-raise ROAS median {won.pre_roas.median():.1f}). "
                                      "Worth asking what you saw in them: that signal can become an exception to the step limit.",
                          "stated": [], "guardrail": None})

    # 3. Judging on ROAS: campaigns that looked fine on ROAS and lost money.
    rc = _csv(o / "data-analyst/retro_campaigns.csv")
    if rc is not None and "last_12m_roas_trap" in rc:
        tr = rc[rc.last_12m_roas_trap.fillna(False).astype(bool)]
        if len(tr):
            f.append({"id": "roas_traps", "kind": "bias", "title": "Campaigns kept on good ROAS that lost money",
                      "rupees": float(tr.last_12m_gp_after_ads.sum()), "events": int(len(tr)),
                      "evidence": f"In the last 12 months {len(tr)} campaigns cleared the ROAS bar but lost money after product "
                                  f"costs ({lakh(tr.last_12m_spend.sum())} spent, {lakh(tr.last_12m_gp_after_ads.sum())} after ads).",
                      "stated": _match(rules, ("gross profit", "roas", "poas", "profit")),
                      "guardrail": {"type": "rule", "title": "Judge campaigns on gross profit after ads, not ROAS",
                                    "claim": f"Keep or raise a campaign only when its ROAS is above break-even ({be}) on 14 days of data; "
                                             "a ROAS above target but below break-even is a loss.",
                                    "skill": "decision-planner", "topic": "roas_traps"}})
    if target and be and float(target) < float(be):
        f.append({"id": "target_below_breakeven", "kind": "bias", "title": "ROAS target below break-even",
                  "rupees": None, "events": None,
                  "evidence": f"The brand's target ROAS is {target} but break-even ROAS is {be}: a campaign can hit target and "
                              "lose money on every sale. Every ROAS trap above passed this target.",
                  "stated": [], "guardrail": {"type": "fact", "file": "02_economics.md",
                                              "text": f"Target ROAS should be at least break-even ({be}) until margins or costs change."}})

    # 4. Launches left running that never paid back.
    la = ev[ev.action == "launch"]
    never = la[la.verdict == "never_paid"]
    if len(never) >= MIN_EVENTS:
        f.append({"id": "launches_never_paid", "kind": "bias", "title": "Launches that never paid back, kept running",
                  "rupees": float(never.lifetime_gp.sum()), "events": int(len(never)),
                  "evidence": f"{len(never)} of {len(la)} launches never paid back; they spent {lakh(never.lifetime_spend.sum())} "
                              f"in their lifetime for {lakh(never.lifetime_gp.sum())} after ads. "
                              f"In their first 14 days they already showed a median ROAS of {never.first14_roas.median():.1f}.",
                  "stated": _match(rules, ("launch", "new campaign", "test")),
                  "guardrail": {"type": "rule", "title": "Give a launch 14 days, then keep it only above break-even",
                                "claim": f"A new campaign whose first 14 days run below half of break-even ROAS ({(be or 0) / 2:.1f}) "
                                         "is paused unless it is a sale-window launch.",
                                "skill": "decision-planner", "topic": "launches"}})
    sk = _csv(o / "decision-planner/slow_kills.csv")
    if sk is not None and len(sk) >= MIN_EVENTS:
        f.append({"id": "losing_months", "kind": "bias", "title": "Campaigns run on through losing months",
                  "rupees": -float(sk.gp_saved_if_cut.sum()), "events": int(len(sk)),
                  "evidence": f"{len(sk)} campaigns kept spending after a run of losing months ({lakh(sk.spend_after_cut_point.sum())} "
                              f"after the point they could have been cut); cutting them then would have saved {lakh(sk.gp_saved_if_cut.sum())}.",
                  "stated": _match(rules, ("kill", "pause", "month")), "guardrail": None})

    # 5. Paused winners: the opposite error.
    pw = ev[(ev.action == "pause") & (ev.verdict == "paused_a_winner")]
    if len(pw):
        f.append({"id": "paused_winners", "kind": "bias", "title": "Campaigns paused while still making money",
                  "rupees": -float(pw.pre14_gp.clip(lower=0).sum() / 2), "events": int(len(pw)),
                  "evidence": f"{len(pw)} pauses stopped campaigns that made {lakh(pw.pre14_gp.clip(lower=0).sum())} of gross "
                              "profit in their last 14 days (the figure above is one week of that).",
                  "stated": [], "guardrail": None})
    right = ev[(ev.action == "pause") & (ev.verdict == "right_pause") & ev.kill_rule_fired.isna()]
    if len(right) >= MIN_EVENTS:
        f.append({"id": "early_pauses", "kind": "instinct", "title": "Pauses made before the rule fired, and right",
                  "rupees": None, "events": int(len(right)),
                  "evidence": f"{len(right)} campaigns were paused below break-even before the kill rule would have fired. "
                              "That is judgement ahead of the rule; worth asking what you looked at.",
                  "stated": [], "guardrail": None})

    f.sort(key=lambda x: (x["kind"] != "bias", x["rupees"] if x["rupees"] is not None else 0))
    return {"status": "OK", "window": span, "breakeven_roas": be, "target_roas": target, "step_limit_pct": step,
            "findings": f,
            "note": "Rupees overlap between findings (a slow kill can also be a ROAS trap), so they are not added up as one "
                    "saving. These are past patterns; a guardrail only applies once the owner confirms it."}


def to_md(r: dict) -> str:
    if r["status"] != "OK":
        return f"# Bias audit\n\nNot run: {r.get('why')}\n"
    lines = ["# Bias audit: your habits against what they earned", "",
             f"Decisions from {r['window']}. Break-even ROAS {r['breakeven_roas']}; target ROAS {r['target_roas']}; "
             f"budget step limit {r['step_limit_pct']:.0f}%.", "", r["note"], ""]
    for x in r["findings"]:
        tag = "Habit that cost money" if x["kind"] == "bias" else "Where you beat the rule"
        lines += [f"## {x['title']}", f"*{tag}*" + (f" · {lakh(x['rupees'])}" if x["rupees"] is not None else ""), "", x["evidence"]]
        if x["stated"]:
            lines.append("Your stated rules on this: " + "; ".join(x["stated"]) + ".")
        g = x.get("guardrail")
        if g:
            lines.append("Proposed guardrail: " + (g.get("claim") or g.get("text") or f"{g.get('knob')} = {g.get('value')} ({g.get('why')})"))
        lines.append("")
    return "\n".join(lines)


def propose(brand_root: Path, r: dict) -> list[str]:
    from core import expert as ex

    seen = {e.get("source") for e in ex.state(brand_root)}
    added = []
    for x in r["findings"]:
        g = x.get("guardrail")
        src = f"bias_audit:{x['id']}"
        if not g or src in seen:
            continue
        kind = g["type"]
        structured = {k: v for k, v in g.items() if k != "type"}
        if kind == "rule":
            structured.setdefault("body", x["evidence"])
        e = ex.add(brand_root, kind, x["evidence"], scope="brand", by="bias_auditor", structured=structured, source=src, auto=False)
        added.append(e["id"])
    return added


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("brand")
    ap.add_argument("--propose", action="store_true", help="add each guardrail as a draft expert input for the owner to confirm")
    a = ap.parse_args(argv)
    root = Path(a.brand)
    r = audit(root)
    d = root / "expert"
    d.mkdir(parents=True, exist_ok=True)
    (d / "bias_audit.json").write_text(json.dumps(r, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (d / "bias_audit.md").write_text(to_md(r), encoding="utf-8")
    if a.propose and r["status"] == "OK":
        r["proposed"] = propose(root, r)
    print(json.dumps({"status": r["status"],
                      "findings": [(x["id"], x["kind"], x["rupees"] and round(x["rupees"]), x["events"]) for x in r["findings"]],
                      "proposed": r.get("proposed")}, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
