"""The owner's profit and tracking brief: every Phase 2 table turned into a few plain sentences, numbers filled in by code.

    python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/owner_brief.py clients/<brand>

Reads   outputs/signal-qa/signal.json, outputs/data-analyst/retro_summary.json, retro_campaigns.csv, poas_summary.json,
        inputs/cost_assumptions.csv, inputs/sales_calendar.csv, brand_brain.json; and, when Phase 3 has run,
        seasonality_summary.json, slices_summary.json, ltv_summary.json, creative-intel/format_models.json and
        creative_regression.json, decision-planner/scenarios_summary.json,
        drivers_summary.json
Writes  outputs/data-analyst/owner_brief.md and owner_brief.json (the same facts, for the agent and the report)

Run signal_check.py, retro_attribution.py and retro_poas.py first. Nothing here is typed in by hand: a section whose
data is missing says what would turn it on. Under ROAS_MER_FALLBACK (no costs) it never prints a profit number.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.workspace import Workspace

SYMBOL = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£", "AUD": "A$", "CAD": "C$", "AED": "AED "}
TIER_WORDS = {
    "POAS_EXACT": "from your own cost for each product (SKU costs)",
    "POAS_ESTIMATED": "from a margin per product type, not exact product costs",
    "ROAS_MER_FALLBACK": "not at all: there are no product costs yet, so only sales per rupee of ads are shown",
}


def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except json.JSONDecodeError:
        return None


class Money:
    def __init__(self, currency: str | None):
        self.cur = (currency or "").upper()
        self.sym = SYMBOL.get(self.cur, (self.cur + " ") if self.cur else "")

    def __call__(self, x: float | None) -> str:
        if x is None or pd.isna(x):
            return "unknown"
        neg, x = x < 0, abs(float(x))
        if self.cur == "INR" and x >= 1e7:
            s = f"{x / 1e7:.2f} Cr"
        elif self.cur == "INR" and x >= 1e5:
            s = f"{x / 1e5:.1f} lakh"
        elif x >= 1e6:
            s = f"{x / 1e6:.2f}M"
        elif x < 100 and x != int(x):
            s = f"{x:.2f}"          # per-rupee figures need paise
        else:
            s = f"{x:,.0f}"
        return ("-" if neg else "") + self.sym + s


def _cell(c: str) -> str:
    """'facebook facebook_reels' -> 'facebook reels'; '35-44 female' unchanged."""
    a, _, b = str(c).partition(" ")
    return f"{a} {b[len(a) + 1:]}" if b.startswith(a + "_") else str(c).replace("_", " ")


def _trait(t: str) -> str:
    """'copy_guarantee=True' -> 'guarantee wording in the copy'; 'tag_hook_type=x' -> 'hook type x'."""
    name, _, val = t.partition("=")
    note = ""
    if " (same ads as " in val:
        val, note = val.split(" (same ads as ", 1)
        note = " (the same ads also use " + ", ".join(_trait(x.strip()) for x in note.rstrip(")").split(",")) + ")"
    if name.startswith("copy_") and val == "True":
        return f"{name[5:].replace('_', ' ')} wording in the copy" + note
    return f"{name.replace('tag_', '').replace('copy_', '').replace('_', ' ')} {val}".strip() + note


def phase3_sections(ws: Workspace, money: Money, profit_known: bool) -> list[tuple[str, list[str]]]:
    """When to spend, who buys, what creative works, which first product brings buyers back, what if: one short
    section per Phase 3 table that exists, numbers from the scripts' own summaries."""
    o, out = ws.outputs, []
    sea = _load(o / "data-analyst" / "seasonality_summary.json")
    if sea and sea.get("status") == "OK":
        out.append(("When to spend", sea.get("owner_lines") or []))
    sl = _load(o / "data-analyst" / "slices_summary.json")
    if sl and sl.get("slices"):
        lines = []
        for dim, label in (("age_gender", "age and gender"), ("placement", "placement"), ("device", "device")):
            d = sl["slices"].get(dim)
            d = d if isinstance(d, dict) else {}    # slice_analysis writes "missing" for a breakdown not pulled yet
            cells = (d.get("last_12m") or d.get("lifetime") or {}).get("top_spend") or []
            big = [c for c in cells if c.get("spend_share", 0) >= 0.05]
            if len(big) < 2:
                continue
            hi = max(big, key=lambda c: c["return_index"])
            lo = min(big, key=lambda c: c["return_index"])
            lines.append(f"By {label}: {_cell(hi['cell'])} returns {hi['return_index']:.2f}x its share of spend; {_cell(lo['cell'])} "
                         f"returns {lo['return_index']:.2f}x ({lo['spend_share']:.0%} of spend).")
        if lines:
            lines.append("1.00 = a group returns exactly its share of spend, by Meta's own count. These rank groups; they do not "
                         "prove extra sales.")
            out.append(("Who buys", lines))
    fm = _load(o / "creative-intel" / "format_models.json")
    cr = _load(o / "creative-intel" / "creative_regression.json")
    if fm or cr:
        lines = []
        shares = (cr or {}).get("funnel_decomposition", {}).get("share_of_cpa_variation") or {}
        if shares:
            words = {"cpm": "the cost of views", "click_rate": "the click rate", "conversion_rate": "how many clicks buy"}
            top = max(shares, key=shares.get)
            lines.append(f"What makes one ad's purchases cheaper than another's is mostly {words.get(top, top)}, "
                         "so judge new ads on purchases per click, not on cheap views or clicks alone.")
        if fm:
            firm = [t for t in fm.get("firm_traits", []) if t.get("model", "").startswith("poas")]
            for t in firm[:5]:
                where = "everyday ads" if t["model"].endswith("everyday") else "all ads"
                lines.append(f"{t['format'].title()} ads with {_trait(t['trait'])}: {t['times']:.2f}x the gross profit per rupee of "
                             f"similar {t['format']} ads ({where}; 90% range {math.exp(t['lo90']):.2f}x to {math.exp(t['hi90']):.2f}x).")
            if not firm:
                lines.append("No creative trait clears the false-discovery bar on profit yet: differences between ads are real but not "
                             "explained by any one label. More ads per format, or Gemini labels on more of them, would sharpen this.")
            lines.append(f"{fm.get('sale_only_winners', 0)} ads made money only in sale windows. They are kept for the next sale and "
                         "never offered as everyday relaunches.")
        if cr and cr.get("fatigue_ctr_half_life_months"):
            lines.append(f"Click rate falls below 70% of an ad's first month after about {cr['fatigue_ctr_half_life_months']} months.")
        out.append(("Which creative works", lines))
    ltv = _load(o / "data-analyst" / "ltv_summary.json")
    if ltv and ltv.get("status") == "OK" and profit_known:
        top = (ltv.get("top_gateways_by_365d_gp") or [])[:3]
        lines = [f"Customers whose first buy is {g['gateway']} bring {money(g['gp_ltv_365d'])} of gross profit in a year "
                 f"({g['repeat_rate_365d']:.0%} buy again)." for g in top]
        cpa = ltv.get("meta_cost_per_purchase_12m")
        if cpa:
            pays = ltv.get("gateways_that_pay_back_meta_cpa_365d") or []
            lines.append(f"Meta's cost per purchase over the last 12 months is {money(cpa)}; "
                         + (f"first products that pay it back within a year: {', '.join(pays)}." if pays
                            else "no first product pays it back within a year."))
        out.append(("Which first product brings buyers back", lines))
    sc = _load(o / "decision-planner" / "scenarios_summary.json")
    if sc and sc.get("status") == "OK":
        lines = list(sc.get("owner_lines") or [])
        tor = sc.get("tornado") or []
        if tor:
            lines.append("What moves yearly profit most: " + "; ".join(f"{t['driver']} ({money(t['swing'])})" for t in tor[:3]) + ".")
        out.append(("What if we change spend", lines))
    dr = _load(o / "data-analyst" / "drivers_summary.json")
    if dr and dr.get("status") == "OK" and dr.get("owner_lines"):
        out.append(("What moves ROAS and profit", dr["owner_lines"]))
    return out


def build(path: str) -> dict:
    ws = Workspace(path)
    o = ws.outputs
    brain = ws.brain()
    money = Money((brain.get("identity") or {}).get("currency"))
    mode = ws.margin_mode()
    profit_known = mode != "ROAS_MER_FALLBACK"
    sig = _load(o / "signal-qa" / "signal.json")
    retro = _load(o / "data-analyst" / "retro_summary.json")
    poas = _load(o / "data-analyst" / "poas_summary.json")
    camps = ws.csv("outputs/data-analyst/retro_campaigns.csv")
    sections, asks, facts = [], [], {"margin_mode": mode}

    # 1. can we trust the numbers
    if sig:
        warn = [f["text"] + (f" ({', '.join(map(str, f['months']))})" if f.get("months") else "")
                for f in sig.get("findings", []) if f.get("level") in ("WARN", "BLOCK_SCALE")]
        good = [f["text"] for f in sig.get("findings", []) if f.get("kind") == "purchase_tracking"]
        word = {"PASS": "Yes.", "WARN": "Mostly, with the warnings below.",
                "BLOCK_SCALE": "Not yet. Do not raise budgets until these are fixed."}[sig.get("status", "WARN")]
        lines = [f"**{word}** (status {sig.get('status')})"] + [f"- {t}" for t in good] + [f"- Watch: {t}" for t in warn[:5]]
        sections.append(("Can we trust the numbers?", lines))
        facts["signal_status"] = sig.get("status")
    else:
        sections.append(("Can we trust the numbers?", ["Not checked yet: run signal-qa/scripts/signal_check.py."]))

    # 2. how profit was worked out
    from core.engine import post_purchase as pp
    from core.engine.metrics import current
    c = current(ws.costs())
    ca = ws.csv("inputs/cost_assumptions.csv")
    pp_rows = pp.for_brand(ws.root)
    on = pp.state(pp_rows)
    off_keys = {k for x in pp.LOSSES if not on[x["id"]] for k in x["fields"]}
    guesses = []
    if ca is not None and "basis" in ca:
        guesses = [k for k in ca[ca.basis.astype(str).str.lower().str.startswith("guess")].key.tolist() if k not in off_keys]
    losses = [{"cod_rto": "cash-on-delivery orders that come back", "returns": "returns", "chargebacks": "chargebacks",
               "refunds_no_return": "refunds where the item is kept"}[x["id"]] for x in pp.LOSSES if on[x["id"]]]
    lines = [f"Profit is worked out {TIER_WORDS[mode]}.",
             "Gross profit here means sales, less tax, product cost, shipping and packing, payment fees"
             + "".join(f", {w}" for w in losses) + " and free gifts. It is before ad spend, salaries and rent."]
    if guesses:
        lines.append(f"{len(guesses)} order costs are still our guesses, not your numbers: {', '.join(guesses)}.")
        asks.append("Send your real order costs (" + ", ".join(guesses) + ").")
    if c.source == "default":
        asks.append("Send your order costs; industry defaults are in use.")
    sections.append(("How profit was worked out", lines))

    # 3. does Meta make money
    if retro and retro.get("status") == "OK":
        lines = []
        if profit_known and retro.get("breakeven_roas"):
            be = retro["breakeven_roas"]
            lines.append(f"Out of every {money(100)} of sales you keep {money(100 / be)} as gross profit. So ads must bring "
                         f"about {money(be)} of sales for every {money(1)} spent just to break even (break-even ROAS {be:.1f}).")
        lines.append(f"Meta reports {money(retro['meta_value'])} of sales from {money(retro['meta_spend'])} of spend "
                     f"(ROAS {retro['meta_roas']:.2f}) from {retro['months'][0]} to {retro['months'][1]}.")
        ms = (poas or {}).get("meta_vs_store") or []
        if profit_known and ms:
            lines.append("Gross profit for every " + money(1) + " spent on Meta, by year (low: only the sales Meta claims; "
                         "high: as if Meta drove every store sale):")
            for r in ms:
                tail = ""
                if r.get("gp_after_meta_and_google") is not None and not pd.isna(r.get("gp_after_meta_and_google")):
                    tail = f"; after Meta and Google ads {money(r['gp_after_meta_and_google'])}"
                lines.append(f"- {r['year']}: {money(r['poas_on_meta_claim'])} to {money(r['poas_if_meta_drove_all'])} "
                             f"(break-even ROAS {r['breakeven_roas']:.1f}, Meta ROAS {r['meta_roas']:.2f}){tail}")
            facts["poas_range_by_year"] = {r["year"]: [r["poas_on_meta_claim"], r["poas_if_meta_drove_all"]] for r in ms}
            last = ms[-1]
            if last["poas_if_meta_drove_all"] < 1:
                lines.append(f"**In {last['year']}, even crediting Meta with every sale, Meta spend cost more than the profit it could "
                             "have made.**")
            elif last["poas_on_meta_claim"] < 1:
                lines.append(f"**In {last['year']}, Meta pays back only if it caused most of the sales it does not claim.** "
                             "A holdout test (Phase 3) is how to find out.")
        elif not profit_known:
            lines.append("Profit per rupee of ads is unknown until product costs arrive.")
            asks.append("Send product costs (a SKU and cost sheet), or a margin per product type.")
        sections.append(("Does Meta make money?", lines))

    # 4. campaigns
    if camps is not None and len(camps) and profit_known:
        live = camps[camps.last_12m_spend > 0]
        traps = live[live.last_12m_roas_trap.astype(bool)]
        losers = live.sort_values("last_12m_gp_after_ads").head(3)
        winners = live[live.last_12m_poas >= 1].sort_values("last_12m_gp_after_ads", ascending=False).head(3)
        lines = [f"In the last 12 months {len(live)} campaigns spent {money(live.last_12m_spend.sum())}. "
                 f"{len(live[live.last_12m_poas >= 1])} made more gross profit than they cost.",
                 f"{len(traps)} looked fine on ROAS but lost money (ROAS traps), with {money(traps.last_12m_spend.sum())} of spend."]
        lines += ["Biggest losses after ad spend:"] + [
            f"- {r.campaign_name}: spent {money(r.last_12m_spend)}, ROAS {r.last_12m_roas:.2f}, {money(r.last_12m_gp_after_ads)} after ads"
            for r in losers.itertuples()]
        if len(winners):
            lines += ["Made money:"] + [f"- {r.campaign_name}: spent {money(r.last_12m_spend)}, ROAS {r.last_12m_roas:.2f}, "
                                        f"+{money(r.last_12m_gp_after_ads)} after ads" for r in winners.itertuples()]
        lines.append("Campaign profit uses Meta's own claimed sales times the profit rate of what the campaign sells, because "
                     "orders carry no campaign tags. Tag links with utm_campaign to make this exact.")
        sections.append(("Which campaigns make money?", lines))
        facts["campaigns_last_12m"] = {"count": int(len(live)), "profitable": int((live.last_12m_poas >= 1).sum()),
                                       "traps": int(len(traps)), "trap_spend": float(traps.last_12m_spend.sum())}

    # 5. sale days and 6. new customers
    if poas and poas.get("status") == "OK" and profit_known:
        t = ws.csv("outputs/data-analyst/poas_by_day_type.csv")
        if t is not None and len(t):
            y = t.year.max()
            ty = t[t.year == y].set_index("day_type")
            lines = []
            for k, label in (("sale_confirmed", "Sale days"), ("sale_draft", "Unconfirmed sale days"), ("evergreen", "Everyday days")):
                if k in ty.index:
                    r = ty.loc[k]
                    lines.append(f"- {label} ({int(r.days)} days in {y}): {r.orders_per_day:.1f} orders a day, {r.discount_pct:.0f}% "
                                 f"average discount, {r.gp_margin:.0%} profit margin, {money(r.gp_after_meta_per_day)} a day after Meta")
            if "sale_confirmed" in ty.index and "evergreen" in ty.index:
                better = ty.loc["sale_confirmed", "gp_after_meta_per_day"] > ty.loc["evergreen", "gp_after_meta_per_day"]
                lines.append("Sale days left more profit after Meta than everyday days." if better else
                             "Sale days left less profit after Meta than everyday days: the discount and gifts cost more than the extra orders brought.")
            sections.append(("Do sales pay?", lines))
        nr = pd.DataFrame(poas.get("new_vs_repeat") or [])
        if len(nr):
            lines = []
            for r in nr.itertuples():
                if pd.isna(r.meta_spend_per_new_customer):
                    continue
                y365 = "" if pd.isna(r.gp_365d_per_new_customer) else f", and brought {money(r.gp_365d_per_new_customer)} of profit in their first year"
                lines.append(f"- {r.year}: Meta spend per new customer {money(r.meta_spend_per_new_customer)}; a new customer's "
                             f"first order made {money(r.first_order_gp_per_new_customer)}{y365}. Repeat buyers were "
                             f"{r.repeat_share_of_sales:.0%} of sales.")
            lines.append("Spend per new customer counts every new customer, not only those Meta found, so Meta's true cost is higher.")
            sections.append(("What does a new customer cost, and what do they bring?", lines))

    sections += phase3_sections(ws, money, profit_known)

    # asks from the calendar and the brain
    cal = ws.csv("inputs/sales_calendar.csv")
    if cal is not None and "status" in cal:
        drafts = int(cal.status.astype(str).str.lower().eq("draft").sum())
        if drafts:
            asks.append(f"Confirm, fix or reject the {drafts} draft sale events in inputs/sales_calendar.csv.")
    brain_mode = (brain.get("economics") or {}).get("margin_mode")
    if brain_mode and brain_mode != mode:
        asks.append(f"The brand brain still says profit is {brain_mode}; the data now supports {mode}. Update it.")
    sections.append(("What we need from you", [f"- {a}" for a in asks] or ["Nothing right now."]))

    md = ["# Profit, tracking and planning brief", "", f"Brand: {(brain.get('identity') or {}).get('name') or ws.root.name}. "
          f"Built by code from the latest tables; profit tier {mode}.", ""]
    for title, lines in sections:
        md += [f"## {title}", "", *lines, ""]
    out = o / "data-analyst"
    out.mkdir(parents=True, exist_ok=True)
    (out / "owner_brief.md").write_text("\n".join(md), encoding="utf-8")
    facts["asks"] = asks
    facts["sections"] = [t for t, _ in sections]
    (out / "owner_brief.json").write_text(json.dumps(facts, indent=2, default=str), encoding="utf-8")
    return facts


if __name__ == "__main__":
    print(json.dumps(build(sys.argv[1]), indent=2, default=str))
