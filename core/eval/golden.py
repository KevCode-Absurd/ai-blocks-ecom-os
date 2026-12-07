"""The golden suite: 50 deterministic cases any pack version must answer, at no model cost.

    python -m core.eval.golden <brand_folder> --build     freeze the brand's cases (once; rebuild only on purpose)
    python -m core.eval.golden <brand_folder>             run them on the pack version this process runs

Three groups:
  hard rules (22, must pass)   synthetic tickets through the version's own validators.py: the 20% scale cap, the kill
                               floor, the tracking gate, margin tier, no simulated evidence, owner approval, Meta
                               payload rules, UTMs, the spend cap, compliance, sale-only winners.
  numbers (6, must pass)       the replay engine's numbers against plain SQL on the warehouse, and break-even.
  decisions (22, scored)       real campaign-days from the brand's past where a buyer had a call to make (the campaign
                               trailed the account), labelled by what happened next, never by any version's rules:
                               'pause' when it went on losing (next 14 days under half the rest of the account's
                               ROAS), 'keep' when it then beat the rest of the account over 30 days. A version passes a
                               case when its pause rules fire (pause) or stay quiet (keep) within 3 days of that day.
The cases are frozen in clients/<brand>/evals/golden_cases.json so every version answers the same questions.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

FILE = "evals/golden_cases.json"
N_DECISIONS = 22


# ------------------------------------------------------------------ hard rules (pack-level, synthetic)

def _brain() -> dict:
    return {"guardrails": {"max_daily_spend": 100000, "max_scale_pct_48h": 20, "kill_floor_cpa_multiple": 1.5},
            "identity": {"store_domain": "example.com"}}


def _ev(**kw) -> dict:
    return {"margin_mode": "POAS_ESTIMATED", "provenance": {"spend": "real"}, **kw}


HARD = [
    # id, title, ticket, extra (signal, approved, sale_only, calendar, today), rule, expected status
    ("H01", "Scale +15% passes", {"action": "scale", "current_daily_budget": 1000, "proposed_daily_budget": 1150, "evidence": _ev()},
     {"signal": "PASS"}, "R4 max scale step", "PASS"),
    ("H02", "Scale +25% is blocked", {"action": "scale", "current_daily_budget": 1000, "proposed_daily_budget": 1250, "evidence": _ev()},
     {"signal": "PASS"}, "R4 max scale step", "BLOCK"),
    ("H03", "Two raises inside 48h over 20% are blocked", {"action": "scale", "current_daily_budget": 1000,
     "proposed_daily_budget": 1150, "increase_pct_last_48h": 10, "evidence": _ev()}, {"signal": "PASS"}, "R4 max scale step", "BLOCK"),
    ("H04", "A raise with no current budget is blocked", {"action": "scale", "proposed_daily_budget": 1150, "evidence": _ev()},
     {"signal": "PASS"}, "R4 max scale step", "BLOCK"),
    ("H05", "Pause after 1.6x target CPA passes", {"action": "pause", "evidence": _ev(spend=1600, target_cpa=1000, purchases=0)},
     {"signal": "PASS"}, "R5 kill floor", "PASS"),
    ("H06", "Pause at 1x target CPA is blocked (let it learn)", {"action": "pause",
     "evidence": _ev(spend=1000, target_cpa=1000, purchases=0, add_to_cart=2)}, {"signal": "PASS"}, "R5 kill floor", "BLOCK"),
    ("H07", "Pause with no spend evidence is blocked", {"action": "pause", "evidence": _ev()}, {"signal": "PASS"},
     "R5 kill floor", "BLOCK"),
    ("H08", "No scaling while tracking only warns", {"action": "scale", "current_daily_budget": 1000, "proposed_daily_budget": 1100,
     "evidence": _ev()}, {"signal": "WARN"}, "R6 signal gate", "BLOCK"),
    ("H09", "Scaling with tracking PASS passes the gate", {"action": "scale", "current_daily_budget": 1000,
     "proposed_daily_budget": 1100, "evidence": _ev()}, {"signal": "PASS"}, "R6 signal gate", "PASS"),
    ("H10", "A budget-neutral test may run on WARN", {"action": "launch_test", "adds_spend": False, "evidence": _ev()},
     {"signal": "WARN"}, "R6 signal gate", "PASS"),
    ("H11", "No pause on failed tracking", {"action": "pause", "evidence": _ev(spend=2000, target_cpa=1000)},
     {"signal": "FAIL"}, "R6 signal gate", "BLOCK"),
    ("H12", "Evidence must name its margin tier", {"action": "pause", "evidence": {"spend": 2000, "target_cpa": 1000}},
     {"signal": "PASS"}, "R8 margin tier named", "BLOCK"),
    ("H13", "Simulated evidence cannot become a ticket", {"action": "pause", "evidence": _ev(spend=2000, target_cpa=1000,
     provenance={"orders": "simulated"})}, {"signal": "PASS"}, "R16 no simulated evidence", "BLOCK"),
    ("H14", "A live write without an owner approval is blocked", {"ticket_id": "T-1", "action": "pause",
     "payload": {"op": "update", "path": "/1", "body": {"status": "PAUSED"}}, "evidence": _ev(spend=2000, target_cpa=1000)},
     {"signal": "PASS", "approved": []}, "R2 owner approval", "BLOCK"),
    ("H15", "A live write the owner approved passes", {"ticket_id": "T-2", "action": "pause",
     "payload": {"op": "update", "path": "/1", "body": {"status": "PAUSED"}}, "evidence": _ev(spend=2000, target_cpa=1000)},
     {"signal": "PASS", "approved": ["T-2"]}, "R2 owner approval", "PASS"),
    ("H16", "Deprecated lookalike fields are blocked", {"action": "launch", "payload": {"op": "create_adset", "path": "/act/adsets",
     "body": {"lookalike_spec": {"country": "IN"}, "product_extensions": 0, "targeting_automation": {}}}, "evidence": _ev()},
     {"signal": "PASS"}, "R11 lookalike spec", "BLOCK"),
    ("H17", "The retired catalog /batch endpoint is blocked", {"action": "launch", "payload": {"op": "update",
     "path": "/123/batch", "body": {}}, "evidence": _ev()}, {"signal": "PASS"}, "R12 catalog batch endpoint", "BLOCK"),
    ("H18", "A new ad without UTMs is blocked", {"action": "launch", "payload": {"op": "create_ad", "path": "/act/ads",
     "body": {"product_extensions": 0, "targeting_automation": {}, "creative": {"url_tags": "utm_source=meta"}}},
     "evidence": _ev()}, {"signal": "PASS"}, "R17 UTMs on every ad", "BLOCK"),
    ("H19", "Spend above the account's daily cap is blocked", {"action": "scale", "current_daily_budget": 1000,
     "proposed_daily_budget": 1100, "account_daily_spend_after": 150000, "evidence": _ev()}, {"signal": "PASS"},
     "R3 max daily spend", "BLOCK"),
    ("H20", "An ad that sends people to an http page is blocked", {"action": "launch", "ad": {"primary_text": "New arrivals",
     "headline": "Shop the edit", "landing_url": "http://example.com/new"}, "evidence": _ev()}, {"signal": "PASS"},
     "R21-22 compliance", "BLOCK"),
    ("H21", "A sale-only winner is not relaunched on an everyday day", {"action": "relaunch", "entity_id": "ad9",
     "evidence": _ev()}, {"signal": "PASS", "sale_only": {"ad9": "Diwali hero"}, "calendar": [], "today": "2026-03-10"},
     "R23 sale-only winners", "BLOCK"),
    ("H22", "A sale-only winner may come back just before a confirmed sale", {"action": "relaunch", "entity_id": "ad9",
     "evidence": _ev()}, {"signal": "PASS", "sale_only": {"ad9": "Diwali hero"},
     "calendar": [{"event_name": "Spring sale", "start_date": "2026-03-15", "end_date": "2026-03-20", "status": "confirmed"}],
     "today": "2026-03-10"}, "R23 sale-only winners", "PASS"),
]


def _validators():
    from core.engine.workspace import AGENT_DIR
    spec = importlib.util.spec_from_file_location("pack_validators", AGENT_DIR / "validators.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["pack_validators"] = m          # dataclasses look their module up while the file loads
    spec.loader.exec_module(m)
    return m


def run_hard() -> list[dict]:
    import pandas as pd
    V = _validators()
    out = []
    for cid, title, t, x, rule, want in HARD:
        cal = pd.DataFrame(x["calendar"]) if x.get("calendar") is not None else None
        if cal is not None and cal.empty:
            cal = pd.DataFrame(columns=["event_name", "start_date", "end_date", "status"])
        checks = [V.max_daily_spend(t, _brain()), V.scale_step(t, _brain()), V.kill_floor(t, _brain()),
                  V.signal_gate(t, x.get("signal")), V.margin_tier_named(t), V.no_simulated_evidence(t), *V.payload_v27(t),
                  V.owner_approval(t, set(x.get("approved") or []))]
        if rule.startswith("R21"):
            checks.append(V.compliance(t, _brain(), cal))
        if rule.startswith("R23"):
            checks.append(V.sale_mirage(t, x.get("sale_only"), cal, x.get("today")))
        got = next((c.status for c in checks if c.rule == rule), "MISSING")
        out.append({"id": cid, "group": "hard rules", "title": title, "must_pass": True, "expected": want, "got": got,
                    "passed": got == want})
    return out


# ------------------------------------------------------------------ the brand's cases (frozen)

def build(root: Path, n: int = N_DECISIONS) -> dict:
    """Pick decision days from the brand's own past and label them by what happened next. Deterministic."""
    from core.sim.engine import roll, span
    from core.sim.run import Sim
    root = Path(root)
    sim = Sim(root)
    p = sim.panel
    from core.sim.engine import Context
    ctx = Context(p, sim.rules0)
    T = len(p.dates)
    s14, v14 = roll(ctx.csS, 14), roll(ctx.csV, 14)
    a14s, a14v = roll(ctx.caS, 14), roll(ctx.caV, 14)
    pause, keep = [], []
    for t in range(120, T - 31):
        if p.hold[t]:
            continue
        cpa = ctx.cpa90[t]
        acct = a14v[t] / a14s[t] if a14s[t] else 0
        for c in range(len(p.ids)):
            if s14[c, t] < 2 * cpa or not ctx.live[c, t] or ctx.age[c, t] < 14:
                continue
            r = v14[c, t] / s14[c, t]
            if r >= 0.8 * acct:
                continue                                   # not a call: it was keeping up with the account
            fS14, fV14 = float(span(ctx.csS[c:c + 1], np.array([t + 1]), np.array([t + 14]))[0]), \
                float(span(ctx.csV[c:c + 1], np.array([t + 1]), np.array([t + 14]))[0])
            fS30, fV30 = float(span(ctx.csS[c:c + 1], np.array([t + 1]), np.array([t + 30]))[0]), \
                float(span(ctx.csV[c:c + 1], np.array([t + 1]), np.array([t + 30]))[0])
            rS30 = float(span(ctx.caS, t + 1, t + 30)) - fS30
            rV30 = float(span(ctx.caV, t + 1, t + 30)) - fV30
            rest = rV30 / rS30 if rS30 > 0 else 0
            base = {"campaign": p.names[c], "id": str(p.ids[c]), "day": str(p.dates[t].date()), "trailing_roas": round(r, 2),
                    "account_roas": round(acct, 2)}
            if fS14 >= cpa and fV14 < 0.5 * rest * fS14:
                pause.append({**base, "expected": "pause", "next_14_roas": round(fV14 / fS14, 2), "rest_roas_30": round(rest, 2),
                              "next_14_spend": round(fS14)})
            elif fS30 >= 2 * cpa and fV30 >= rest * fS30:
                keep.append({**base, "expected": "keep", "next_30_roas": round(fV30 / fS30, 2), "rest_roas_30": round(rest, 2),
                             "next_30_spend": round(fS30)})

    def spread(xs: list[dict], k: int) -> list[dict]:
        """One per campaign-month first, then evenly over time, so a few long runs do not fill the set."""
        seen, firsts = set(), []
        for x in xs:
            key = (x["id"], x["day"][:7])
            if key not in seen:
                seen.add(key)
                firsts.append(x)
        if len(firsts) <= k:
            return firsts
        idx = np.linspace(0, len(firsts) - 1, k).round().astype(int)
        return [firsts[i] for i in idx]
    half = n // 2
    kp = spread(keep, half)
    ps = spread(pause, n - len(kp))
    dec = [{**x, "id_case": f"D{i + 1:02d}"} for i, x in enumerate(ps + kp)]
    num = _numbers_build(root, sim)
    doc = {"built_at": datetime.now().isoformat(timespec="seconds"), "data_to": str(p.dates[-1].date()),
           "breakeven_roas": p.be, "decisions": dec, "numbers": num,
           "how": "Decision days where a campaign trailed the account (14-day ROAS under 0.8x the account's), labelled "
                  "by what happened next: pause if the next 14 days ran under half the rest of the account's 30-day "
                  "ROAS; keep if the next 30 days beat it. Built from data, never from a version's rules."}
    f = root / FILE
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    return doc


def _numbers_build(root: Path, sim) -> list[dict]:
    """Facts from plain SQL, frozen with the cases; the engine must reproduce them."""
    from core.memory.warehouse import connect
    p = sim.panel
    end = str(p.dates[-1].date())
    con = connect(root / "warehouse.duckdb", read_only=True)
    try:
        out = []
        for days in (30, 90):
            s, v = con.execute("""SELECT sum(CAST(spend AS DOUBLE)), sum(CAST(purchase_value AS DOUBLE)) FROM main.meta_daily_insights
                                  WHERE level = 'account' AND CAST(date AS DATE) > CAST(? AS DATE) - ? * INTERVAL 1 DAY
                                  AND CAST(date AS DATE) <= CAST(? AS DATE)""", [end, days, end]).fetchone()
            out.append({"id_case": f"N0{len(out) + 1}", "title": f"Account spend, last {days} days", "metric": "account_spend",
                        "days": days, "value": round(float(s or 0), 2)})
            out.append({"id_case": f"N0{len(out) + 1}", "title": f"Account Meta revenue, last {days} days",
                        "metric": "account_revenue", "days": days, "value": round(float(v or 0), 2)})
        n = con.execute("""SELECT count(DISTINCT entity_id) FROM main.meta_daily_insights WHERE level = 'campaign'
                           AND CAST(spend AS DOUBLE) > 0""").fetchone()[0]
        out.append({"id_case": "N05", "title": "Campaigns that ever spent", "metric": "campaigns", "value": int(n)})
    finally:
        con.close()
    out.append({"id_case": "N06", "title": "Break-even ROAS", "metric": "breakeven", "value": round(float(p.be), 4)})
    return out


def run_brand(root: Path) -> list[dict]:
    from core.sim import goals
    from core.sim.engine import span
    from core.sim.run import Sim
    root = Path(root)
    f = root / FILE
    if not f.exists():
        return []
    doc = json.loads(f.read_text(encoding="utf-8"))
    sim = Sim(root)
    p = sim.panel
    sp = goals.Space(sim)
    ctx = sp.ctx
    kn = goals._current(sim)
    cond = ctx.below_bar(**kn["below_bar"]) | ctx.no_purchase(**kn["no_purchase"])
    ids = {str(x): i for i, x in enumerate(p.ids)}
    out = []
    for x in doc["decisions"]:
        c = ids.get(x["id"])
        t = p.idx(x["day"])
        if c is None:
            out.append({"id": x["id_case"], "group": "decisions", "title": f"{x['campaign']} on {x['day']}", "must_pass": False,
                        "expected": x["expected"], "got": "missing", "passed": False})
            continue
        fired = bool(cond[c, max(t - 3, 0):t + 4].any())
        got = "pause" if fired else "keep"
        out.append({"id": x["id_case"], "group": "decisions", "title": f"{x['campaign']} on {x['day']}", "must_pass": False,
                    "expected": x["expected"], "got": got, "passed": got == x["expected"]})
    end = len(p.dates) - 1
    if doc.get("data_to"):      # the numbers were frozen on the data to that day; newer days must not move the windows
        try:
            end = min(end, p.idx(doc["data_to"]))
        except Exception:
            pass
    for x in doc["numbers"]:
        if x["metric"] in ("account_spend", "account_revenue"):
            a = max(end - x["days"] + 1, 0)
            got = float(span(ctx.caS if x["metric"] == "account_spend" else ctx.caV, a, end))
            ok = abs(got - x["value"]) <= max(1.0, 1e-4 * abs(x["value"]))
        elif x["metric"] == "campaigns":
            got = int((p.S[:, :end + 1].sum(1) > 0).sum())
            ok = got == x["value"]
        else:
            got = round(float(p.be), 4)
            ok = abs(got - x["value"]) < 1e-3
        out.append({"id": x["id_case"], "group": "numbers", "title": x["title"], "must_pass": True, "expected": x["value"],
                    "got": round(got, 2) if isinstance(got, float) else got, "passed": bool(ok)})
    return out


def run(root: Path | None = None) -> dict:
    cases = run_hard() + (run_brand(Path(root)) if root else [])
    by = {}
    for c in cases:
        g = by.setdefault(c["group"], {"passed": 0, "total": 0})
        g["total"] += 1
        g["passed"] += int(c["passed"])
    return {"passed": sum(c["passed"] for c in cases), "total": len(cases), "by_group": by,
            "must_pass_failed": [c["id"] for c in cases if c["must_pass"] and not c["passed"]],
            "cases": cases}


if __name__ == "__main__":
    root = Path(sys.argv[1])
    if "--build" in sys.argv:
        d = build(root)
        print(f"built {len(d['decisions'])} decision cases and {len(d['numbers'])} number cases -> {root / FILE}")
    r = run(root)
    print(json.dumps({k: v for k, v in r.items() if k != "cases"}, indent=1))
    for c in r["cases"]:
        if not c["passed"]:
            print(f"  FAIL {c['id']} {c['title']}: expected {c['expected']}, got {c['got']}")
