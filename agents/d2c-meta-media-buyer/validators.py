"""Hard rule checks for the Meta media buyer. Every [hard] rule in rules.md is a pure function here.

A ticket is a dict (shape in skills/decision-planner/SKILL.md). Each check returns
Check(rule, status, reason) with status PASS, BLOCK or SKIP (not applicable). The model can
argue with a rule in the ticket's text, but it cannot change these results: the deployer
refuses any ticket with a BLOCK, and a live write also needs an owner approval in the ledger.

    python agents/d2c-meta-media-buyer/validators.py ticket.json --brand clients/brand-01
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import parse_qs

SCALE_ACTIONS = {"scale", "reallocate_in", "launch", "launch_test"}
KILL_ACTIONS = {"pause", "kill"}
BUDGET_ACTIONS = SCALE_ACTIONS | {"reduce", "reallocate_out"}
REQUIRED_UTMS = {"utm_source", "utm_medium", "utm_campaign", "utm_content"}
RETIRED_FIELDS = {"total_video_consumption_rate"}


def _S(brain: dict | None = None) -> str:
    """The brand's currency symbol for the reasons below: the Brand Brain's identity.currency, else the brand the caller
    answers for (core/engine/currency.active); "₹" for INR, as always."""
    try:
        from core.engine import currency
    except ImportError:   # run on its own, without the repo on the path
        return "₹"
    cur = ((brain or {}).get("identity") or {}).get("currency") if isinstance(brain, dict) else None
    return currency.symbol(cur) if isinstance(cur, str) and cur.strip() else currency.sym()


@dataclass
class Check:
    rule: str
    status: str  # PASS | BLOCK | SKIP
    reason: str


def _p(rule, ok, why_ok, why_block):
    return Check(rule, "PASS" if ok else "BLOCK", why_ok if ok else why_block)


def _fact(facts: dict | None, key: str):
    return (facts or {}).get(key)


def max_daily_spend(t: dict, brain: dict, facts: dict | None = None) -> Check:
    """`facts` (core/act/spend_facts.py): the account's spend after the change, worked out from the brand's data. When
    it is there it is used instead of the ticket's own number."""
    if t.get("action") not in BUDGET_ACTIONS or t.get("proposed_daily_budget") is None:
        return Check("R3 max daily spend", "SKIP", "no budget change")
    cap = (brain.get("guardrails") or {}).get("max_daily_spend")
    if cap is None:
        return Check("R3 max daily spend", "BLOCK", "no max_daily_spend in the Brand Brain guardrails: set the cap first")
    after = _fact(facts, "account_daily_spend_after")
    if after is None:
        after = t.get("account_daily_spend_after", t["proposed_daily_budget"])
    S = _S(brain)
    return _p("R3 max daily spend", after <= cap, f"account {S}{after:,.0f}/day within cap {S}{cap:,.0f}",
              f"account would spend {S}{after:,.0f}/day, above the {S}{cap:,.0f} cap")


def scale_step(t: dict, brain: dict, facts: dict | None = None) -> Check:
    """The current budget and the raises already made in 48 hours come from `facts` when it has them; a raise the
    ticket under-reports still counts."""
    if t.get("action") not in {"scale", "reallocate_in"}:
        return Check("R4 max scale step", "SKIP", "not a budget increase")
    cur = _fact(facts, "current_daily_budget") or t.get("current_daily_budget")
    new = t.get("proposed_daily_budget")
    if not cur or new is None:
        return Check("R4 max scale step", "BLOCK", "current or proposed budget unknown, cannot size the step")
    pct = 100 * (new - cur) / cur
    prior = max(t.get("increase_pct_last_48h", 0) or 0, _fact(facts, "raised_pct_48h") or 0)
    cap = min(20, (brain.get("guardrails") or {}).get("max_scale_pct_48h", 20))
    return _p("R4 max scale step", pct + prior <= cap + 1e-9, f"+{pct:.0f}% (+{prior:.0f}% already in 48h) within {cap}%",
              f"+{pct:.0f}% plus +{prior:.0f}% in the last 48h exceeds {cap}%")


NUMBERS_TOLERANCE = 0.10   # a ticket's budget number more than 10% away from the brand's own data is blocked


def ticket_numbers(t: dict, facts: dict | None, for_write: bool = False) -> Check:
    """R3-4 numbers: the ticket's current budget and account spend after the change must match the brand's own data
    (within 10%). When they cannot be checked, a live write is blocked; a draft or dry run goes on with a note."""
    rule = "R3-4 budget numbers checked"
    if t.get("action") not in BUDGET_ACTIONS or t.get("proposed_daily_budget") is None:
        return Check(rule, "SKIP", "no budget change")
    pairs = [("current daily budget", t.get("current_daily_budget"), _fact(facts, "current_daily_budget")),
             ("account spend per day after the change", t.get("account_daily_spend_after"),
              _fact(facts, "account_daily_spend_after"))]
    if all(got is None for _, _, got in pairs):
        if for_write:
            return Check(rule, "BLOCK", "the budget numbers could not be checked against the warehouse (no campaign "
                                        "budgets or recent spend on file): refresh the data before a live change")
        return Check(rule, "SKIP", "could not be checked against the warehouse; checked again before any live change")
    S = _S()
    off = [f"the ticket says {name} {S}{said:,.0f}, the brand's data shows {S}{got:,.0f}"
           for name, said, got in pairs if said is not None and got is not None
           and abs(float(said) - got) > NUMBERS_TOLERANCE * max(abs(got), 1.0)]
    return _p(rule, not off, "ticket budget numbers match the brand's data",
              "; ".join(off) + " (more than 10% apart): refresh the data and rebuild the ticket")


def kill_floor(t: dict, brain: dict) -> Check:
    if t.get("action") not in KILL_ACTIONS:
        return Check("R5 kill floor", "SKIP", "not a pause")
    ev = t.get("evidence", {})
    spend, cpa = ev.get("spend"), ev.get("target_cpa")
    if spend is None or not cpa:
        return Check("R5 kill floor", "BLOCK", "a pause needs evidence.spend and evidence.target_cpa")
    mult = max(1.5, (brain.get("guardrails") or {}).get("kill_floor_cpa_multiple", 1.5))
    early = ev.get("purchases", 0) == 0 and ev.get("add_to_cart", 1) == 0 and spend >= cpa and ev.get("hook_below_half_median", False)
    S = _S(brain)
    return _p("R5 kill floor", spend >= mult * cpa or early,
              f"spent {S}{spend:,.0f} ≥ {mult}x target CPA {S}{cpa:,.0f}" + (" (early-kill exception)" if early and spend < mult * cpa else ""),
              f"spent {S}{spend:,.0f} < {mult}x target CPA {S}{cpa:,.0f}; let it learn")


def signal_gate(t: dict, signal_status: str | None) -> Check:
    if t.get("action") not in SCALE_ACTIONS | KILL_ACTIONS:
        return Check("R6 signal gate", "SKIP", "no scale or kill")
    if t.get("action") == "launch_test" and not t.get("adds_spend"):
        return _p("R6 signal gate", signal_status in ("PASS", "WARN"), f"budget-neutral test allowed at signal QA {signal_status}",
                  f"signal QA is {signal_status or 'not run'}")
    if t.get("action") in SCALE_ACTIONS:
        return _p("R6 signal gate", signal_status == "PASS", "signal QA PASS",
                  f"signal QA is {signal_status or 'not run'}: no scaling until tracking passes")
    return _p("R6 signal gate", signal_status in ("PASS", "WARN"), f"signal QA {signal_status}", f"signal QA is {signal_status or 'not run'}")


def margin_tier_named(t: dict) -> Check:
    mm = t.get("evidence", {}).get("margin_mode")
    return _p("R8 margin tier named", mm in ("POAS_EXACT", "POAS_ESTIMATED", "ROAS_MER_FALLBACK"), f"evidence uses {mm}",
              "evidence must name its margin tier")


def no_simulated_evidence(t: dict) -> Check:
    bad = [k for k, v in t.get("evidence", {}).get("provenance", {}).items() if v == "simulated"]
    return _p("R16 no simulated evidence", not bad, "evidence is real data",
              f"evidence uses simulated {', '.join(bad)}: report only, cannot become a ticket")


def payload_v27(t: dict) -> list[Check]:
    pl = t.get("payload")
    if not pl:
        return [Check("R10-13 Meta API payload", "SKIP", "no write payload")]
    out, body = [], pl.get("body", {})
    if pl.get("op") in ("create_adset", "create_ad", "create_campaign"):
        missing = [f for f in ("product_extensions", "targeting_automation") if f not in body and f not in body.get("targeting", {})]
        out.append(_p("R10 explicit opt-in/out", not missing, "auto-enable flags set explicitly", f"set {', '.join(missing)} explicitly"))
    lal = body.get("lookalike_spec", {})
    out.append(_p("R11 lookalike spec", not ({"country", "location_spec"} & set(lal)), "no deprecated lookalike fields",
                  "remove country/location_spec from lookalike_spec"))
    out.append(_p("R12 catalog batch endpoint", not str(pl.get("path", "")).rstrip("/").endswith("/batch"), "no retired /batch",
                  "use /{catalog-id}/items_batch"))
    fields = set(pl.get("fields", []))
    out.append(_p("R13 retired fields", not (fields & RETIRED_FIELDS), "no retired fields", f"drop {sorted(fields & RETIRED_FIELDS)}"))
    if pl.get("op") == "create_ad":
        miss = REQUIRED_UTMS - set(parse_qs(body.get("creative", {}).get("url_tags", "")))
        out.append(_p("R17 UTMs on every ad", not miss, "UTMs present", f"url_tags missing {sorted(miss)}"))
    return out


def owner_approval(t: dict, approved_ticket_ids: set[str]) -> Check:
    if not t.get("payload"):
        return Check("R2 owner approval", "SKIP", "no live write")
    return _p("R2 owner approval", t.get("ticket_id") in approved_ticket_ids, "owner approved in ledger",
              "no owner approval event in decision_ledger for this ticket")


def compliance(t: dict, brain: dict, calendar=None) -> Check:
    """R21-22: the ad and its payload through core/governance/compliance_check.py. WARN passes here (the owner sees it
    on the ticket); BLOCK stops the ticket."""
    if not t.get("ad") and not t.get("payload"):
        return Check("R21-22 compliance", "SKIP", "no ad or payload")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from core.governance.compliance_check import check
    ad = {**(t.get("ad") or {}), "payload": t.get("payload")}
    if not t.get("ad"):
        ad["landing_url"] = "https://" + str((brain.get("identity") or {}).get("store_domain") or "x")   # payload-only ticket
    r = check(ad, brain, calendar, t.get("control_mode", "drafts"))
    blocks = [f"{f['check']}: {f['reason']}" for f in r["findings"] if f["status"] == "BLOCK"]
    warns = [f["check"] for f in r["findings"] if f["status"] == "WARN"]
    return _p("R21-22 compliance", not blocks, "compliance PASS" + (f" with warnings: {', '.join(warns)}" if warns else ""),
              "; ".join(blocks)[:600])


MIRAGE_ACTIONS = SCALE_ACTIONS | {"relaunch", "duplicate", "refresh_creative"}
SALE_LEAD_DAYS = 10   # a sale-only winner may come back this many days before a confirmed sale starts


def sale_only_ads(brand_root) -> dict[str, str]:
    """{ad id: ad name} for ads that made money only in sale windows (creative-intel/ad_windows.csv, sale_only_winner)."""
    p = Path(brand_root) / "outputs" / "creative-intel" / "ad_windows.csv"
    if not p.exists():
        return {}
    import pandas as pd
    a = pd.read_csv(p, dtype={"ad_id": str})
    a = a[a.sale_only_winner.astype(str).str.lower().eq("true")]
    return dict(zip(a.ad_id.astype(str), a.ad_name.astype(str)))


def load_calendar(brand_root):
    p = Path(brand_root) / "inputs" / "sales_calendar.csv"
    if not p.exists():
        return None
    import pandas as pd
    return pd.read_csv(p)


def sale_mirage(t: dict, sale_only: dict[str, str] | None, calendar=None, today=None) -> Check:
    """R23: an ad that made money only in sale windows is never launched, relaunched, duplicated or scaled on everyday
    days. It may come back from SALE_LEAD_DAYS before a confirmed sale until that sale ends."""
    if t.get("action") not in MIRAGE_ACTIONS or not sale_only:
        return Check("R23 sale-only winners", "SKIP", "not a launch or scale of a known ad")
    ad = t.get("ad") or {}
    ids = {str(x) for x in [t.get("entity_id"), ad.get("source_ad_id"), *(t.get("source_ad_ids") or [])] if x}
    names = {str(x).strip().lower() for x in [t.get("entity_name"), ad.get("source_ad_name")] if x}
    hit = [i for i in ids if i in sale_only] + [i for i, n in sale_only.items() if n.strip().lower() in names]
    if not hit:
        return Check("R23 sale-only winners", "PASS", "no sale-only winner in this ticket")
    from datetime import date as _d, timedelta
    import pandas as pd
    day = pd.Timestamp(today or _d.today()).date()
    nxt = None
    if calendar is not None and len(calendar):
        st = calendar["status"] if "status" in calendar else pd.Series("confirmed", index=calendar.index)
        c = calendar[st.astype(str).str.lower().eq("confirmed")].copy()
        c["s"], c["e"] = pd.to_datetime(c.start_date).dt.date, pd.to_datetime(c.end_date).dt.date
        open_ = c[(c.s - timedelta(days=SALE_LEAD_DAYS) <= day) & (c.e >= day)]
        if len(open_):
            r = open_.iloc[0]
            return Check("R23 sale-only winners", "PASS", f"sale window: {r.event_name} ({r.s} to {r.e})")
        up = c[c.s > day].sort_values("s")
        nxt = f"{up.iloc[0].event_name} on {up.iloc[0].s}" if len(up) else None
    ad_name = sale_only.get(hit[0], hit[0])
    return Check("R23 sale-only winners", "BLOCK",
                 f"'{ad_name}' made money only in sale windows (sale_only_winner). It is kept in the sale playbook and comes "
                 f"back from {SALE_LEAD_DAYS} days before a confirmed sale"
                 + (f"; next confirmed sale: {nxt}." if nxt else "; no confirmed sale is on the calendar."))


def spend_facts_for(t: dict, brand_root) -> dict | None:
    """The ticket's budget numbers worked out again from the brand's warehouse (core/act/spend_facts.py), or None
    when the ticket changes no budget or there is no brand folder."""
    if not brand_root or t.get("action") not in BUDGET_ACTIONS or t.get("proposed_daily_budget") is None:
        return None
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from core.act import spend_facts
    return spend_facts.recompute(brand_root, t)


def run_spend(t: dict, brain: dict, signal_status: str | None = None, facts: dict | None = None,
              for_write: bool = False, brand_root=None, today=None, calendar=None) -> list[Check]:
    """The money rules alone (R3, R4, R6, R23 and the numbers check): for changes with no evidence of their own, such
    as the owner's buttons on the Ads screen."""
    sale_only = sale_only_ads(brand_root) if brand_root else {}
    if calendar is None and brand_root:
        calendar = load_calendar(brand_root)
    return [max_daily_spend(t, brain, facts), scale_step(t, brain, facts), signal_gate(t, signal_status),
            sale_mirage(t, sale_only, calendar, today), ticket_numbers(t, facts, for_write)]


def run_all(t: dict, brain: dict, signal_status: str | None = None, approved: set[str] | None = None, calendar=None,
            brand_root=None, today=None, facts: dict | None = None, for_write: bool = False) -> dict:
    """`brand_root`: the brand folder, to read its sale-only winners (and its sales calendar when none is passed) and
    to work out the budget numbers again (`facts`, when the caller has not). `for_write`: a live change is about to
    be made, so budget numbers that cannot be checked block it."""
    sale_only = sale_only_ads(brand_root) if brand_root else {}
    if calendar is None and brand_root:
        calendar = load_calendar(brand_root)
    if facts is None:
        facts = spend_facts_for(t, brand_root)
    checks = [max_daily_spend(t, brain, facts), scale_step(t, brain, facts), kill_floor(t, brain),
              signal_gate(t, signal_status), margin_tier_named(t), no_simulated_evidence(t), *payload_v27(t),
              compliance(t, brain, calendar), sale_mirage(t, sale_only, calendar, today),
              ticket_numbers(t, facts, for_write), owner_approval(t, approved or set())]
    return {"ticket_id": t.get("ticket_id"), "verdict": "BLOCK" if any(c.status == "BLOCK" for c in checks) else "PASS",
            "checks": [asdict(c) for c in checks]}


if __name__ == "__main__":
    ticket = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    brand = sys.argv[sys.argv.index("--brand") + 1] if "--brand" in sys.argv else None
    brain = json.loads((Path(brand) / "brand_brain.json").read_text(encoding="utf-8")) if brand else {"guardrails": {"max_daily_spend": 0}}
    print(json.dumps(run_all(ticket, brain, brand_root=brand), indent=2))
