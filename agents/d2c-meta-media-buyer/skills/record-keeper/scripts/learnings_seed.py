"""Rebuild the "what the account history says" part of brand_brain/12_learnings.md from today's script outputs.

    python agents/d2c-meta-media-buyer/skills/record-keeper/scripts/learnings_seed.py clients/brand-01

The seed used to be written by hand once, so it kept old numbers after margins or data changed (break-even 5.6
on test margins stayed in the packs after the owner set real margins). Now it is a managed block between
`<!-- seed:start -->` and `<!-- seed:end -->`, rewritten on every record-keeper run from the JSON the scripts just
wrote. The dated log below the block is never touched. A hand-written seed found without markers is moved to
brand_brain/archive/ (kept for history, never loaded into a context pack) and replaced.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine import currency  # noqa: E402

START, END = "<!-- seed:start -->", "<!-- seed:end -->"
MARGIN_BASIS = {   # where this brand's margins come from; never another brand's figures
    "POAS_EXACT": "product cost per SKU from the brand's cost sheet",
    "POAS_ESTIMATED": "the owner's category margins (inputs/category_margins.csv); costs per order are still estimates",
    "ROAS_MER_FALLBACK": "no product costs yet, so profit lines are rough; ask the owner for product costs per SKU or a "
                         "margin per category",
    "unknown": "not known yet; ask the owner what a typical order costs to make and ship",
}
LOG = "## Log (record-keeper appends below)"


def rs(x: float | None) -> str:
    """Rupees the way an Indian owner reads them: ₹9,614 / ₹8.8L / ₹3.76 Cr."""
    if x is None:
        return "n/a"
    if not currency.is_inr():   # another currency: its own symbol and thousand/million units
        return currency.money(x)
    a = abs(x)
    sign = "-" if x < 0 else ""
    if a >= 1e7:
        return f"{sign}₹{a / 1e7:.2f} Cr"
    if a >= 1e5:
        return f"{sign}₹{a / 1e5:.1f}L"
    return f"{sign}₹{a:,.0f}"


def pct(x: float | None, d: int = 0) -> str:
    return "n/a" if x is None else f"{100 * x:.{d}f}%"


def load(out: Path, rel: str) -> dict:
    p = out / rel
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except json.JSONDecodeError:
        return {}


def lines(root: Path) -> list[str]:
    out = root / "outputs"
    retro, sig = load(out, "data-analyst/retro_summary.json"), load(out, "signal-qa/signal.json")
    tl, sl = load(out, "data-analyst/timeline_summary.json"), load(out, "data-analyst/slices_summary.json")
    cs, au = load(out, "creative-intel/creative_stats.json"), load(out, "account-auditor/audit.json")
    tp, ltv = load(out, "experiment-manager/test_plan.json"), load(out, "data-analyst/ltv_summary.json")
    lessons = {x.get("lesson"): x for x in load(out, "decision-planner/lessons.json").get("lessons", [])}
    margin = retro.get("margin_mode", "unknown")
    L = [f"Rebuilt {date.today():%d %b %Y} by record-keeper/scripts/learnings_seed.py from the latest job outputs. "
         f"Margin basis: {margin} ({MARGIN_BASIS.get(margin, MARGIN_BASIS['unknown'])}). ROAS and purchases are Meta-attributed unless a line says store. Do not edit by hand: change "
         "the inputs and rerun.", ""]

    L.append("### Money and attribution")
    if retro:
        m = retro.get("months", ["?", "?"])
        L.append(f"- {m[0]} to {m[-1]}: Meta spend {rs(retro.get('meta_spend'))}, Meta-claimed sales "
                 f"{rs(retro.get('meta_value'))}, ROAS {retro.get('meta_roas', 0):.2f}. [observed] out:data-analyst/retro_summary.json")
        L.append(f"- Store gross profit per order {rs(retro.get('store_gp_per_order'))} after shipping, gateway, RTO and returns "
                 f"({pct(retro.get('store_gp_margin'), 1)} of sales), so **break-even ROAS is about "
                 f"{retro.get('breakeven_roas', 0):.2f}**. Profit per {currency.unit_word()} of ads (POAS) is {retro.get('poas_meta_claim', 0):.2f} "
                 f"on Meta's claim and {retro.get('poas_blended_all_ads', 0):.2f} if all ad spend is set against all website "
                 "sales; the truth is between. [observed sales, estimated margin] retro_summary.json")
        L.append(f"- {retro.get('roas_trap_months', 0)} of {retro.get('months_total', 0)} months had ROAS at or above the "
                 f"{retro.get('target_roas_for_traps')} target but lost money after ads. [estimated margin] retro_summary.json")
    for f in sig.get("findings", []):
        if f.get("text", "").startswith("Meta-claimed share"):
            sh = [r["meta_order_share_pct"] for r in f.get("last_6_months", [])]
            if sh:
                L.append(f"- Meta claims {min(sh):.0f}% to {max(sh):.0f}% of store orders a month in the last 6 months "
                         f"({f.get('all_months_order_share_pct')}% across all months). [observed] out:signal-qa/signal.json")
        elif f.get("kind") == "purchase_events_vs_orders" or f.get("text", "").startswith("Purchase events vs real"):
            L.append(f"- {f['text']} [observed] out:signal-qa/signal.json")
    yearly = tl.get("yearly", [])
    if yearly:
        L.append("- Cost per Meta purchase by year: " + ", ".join(f"{rs(y['cpa'])} ({y['year']})" for y in yearly)
                 + "; ROAS " + ", ".join(f"{y['roas']:.2f}" for y in yearly) + ". [observed] out:data-analyst/timeline_summary.json")

    L += ["", "### Campaigns"]
    for key, label in (("campaigns_lifetime", "Lifetime"), ("campaigns_last_12m", "Last 12 months"), ("campaigns_last_3m", "Last 3 months")):
        c = retro.get(key)
        if c:
            L.append(f"- {label}: {c['poas_ge_1']} of {c['count']} campaigns returned more gross profit than they cost "
                     f"({rs(c['poas_ge_1_spend'])} of {rs(c['spend'])} spend); gross profit after ads about "
                     f"{rs(c.get('est_gp_after_ads'))}. [estimated margin] retro_summary.json")
    for key, label in (("best_campaigns", "Best lifetime earners"), ("worst_campaigns", "Worst lifetime")):
        rows = retro.get(key) or []
        if rows:
            L.append(f"- {label}: " + "; ".join(
                f"\"{r['campaign_name']}\" ({rs(r['lifetime_spend'])}, ROAS {r['lifetime_roas']}, POAS {r['lifetime_poas']}, "
                f"{rs(r['lifetime_gp_after_ads'])} after ads, last ran {r['last_month']})" for r in rows)
                + ". [estimated margin] retro_summary.json")
    if retro.get("by_focus"):
        L.append("- By product focus (lifetime): " + ", ".join(
            f"{r['focus']} ROAS {r['roas']} (POAS {r['poas']}, {rs(r['spend'])})" for r in retro["by_focus"])
            + ". [estimated margin] retro_summary.json")
    sk = lessons.get("slow kills")
    if sk:
        L.append(f"- Slow kills: {sk['campaigns']} campaigns kept running after two losing months; cutting them then would "
                 f"have saved about {rs(sk['gp_saved_if_cut_after_2_losing_months'])} of gross profit. [estimated margin] "
                 "out:decision-planner/lessons.json")

    sc = lessons.get("scaling")
    if sc:
        L += ["", "### Scaling",
              f"- {sc['events']} budget raises (7-day spend jumps; median spend change {pct(sc['median_spend_change'], 0)}): "
              f"ROAS held in {pct(sc['held_roas_share'])} of them; median ROAS change after a raise "
              f"{pct(sc['median_roas_change_after_scale'])}. [observed] lessons.json"]

    L += ["", "### Audiences, placements, formats"]
    s = sl.get("slices", {})
    for dim, label in (("age_gender", "Age and gender"), ("placement", "Placements")):
        d = s.get(dim)
        cells = (d if isinstance(d, dict) else {}).get("last_12m") or {}    # "missing" when the breakdown was not pulled
        top, over = cells.get("top_spend") or [], cells.get("over_funded") or []
        if top:
            L.append(f"- {label}, last 12 months, by spend: " + "; ".join(
                f"{c['cell']} {pct(c['spend_share'])} of spend at ROAS {c['roas']:.2f}" for c in top) + ". [observed] slices_summary.json")
        if over:
            L.append(f"- Over-funded {label.lower()} (spend share well above sales share): " + "; ".join(
                f"{c['cell']} ({pct(c['spend_share'])} of spend, {pct(c['value_share'])} of sales)" for c in over) + ". [observed]")
    if cs.get("by_format"):
        L.append("- By format (lifetime, ads with real spend): " + "; ".join(
            f"{f['format']} {rs(f['spend'])} at ROAS {f['roas']:.2f}, POAS {f['poas']:.2f}" for f in cs["by_format"])
            + ". [estimated margin] out:creative-intel/creative_stats.json")
    for key, label in (("top_ads_by_gp_after_ads", "Top ads by gross profit after ads"),
                       ("worst_ads_by_gp_after_ads", "Worst ads by gross profit after ads")):
        rows = cs.get(key) or []
        if rows:
            L.append(f"- {label}: " + "; ".join(
                f"\"{r['ad_name']}\" ({r['format']}, {rs(r['spend'])}, ROAS {r['roas']:.2f}, {rs(r['gp_after_ads'])})" for r in rows)
                + ". [estimated margin] creative_stats.json")
    if cs:
        na = cs.get("new_ads_per_month_last_12")
        if isinstance(na, list):  # one row per month
            na = round(sum(r.get("new_ads", 0) for r in na) / len(na)) if na else None
        L.append(f"- {cs.get('ads_with_real_spend')} of {cs.get('ads_total')} ads ever got {rs(cs.get('real_spend_threshold'))}+ "
                 f"spend; the top 10 ads took {pct(cs.get('spend_in_top_10_ads_share'))} of spend; about "
                 f"{na} new ads a month; the median ad loses 30% of its CTR after about "
                 f"{cs.get('median_ctr_half_life_months')} month(s). [observed] creative_stats.json")
    for c in au.get("checks", []):
        if c.get("severity") in ("high", "medium"):
            L.append(f"- Audit ({c['area']}): {c['finding']}. [observed] out:account-auditor/audit.json")

    sw = lessons.get("sale windows")
    if sw:
        lift, flat = [], []
        for e in sw.get("events", []):
            b, d = (e.get("before") or {}).get("roas"), (e.get("during") or {}).get("roas")
            if b is None or d is None:
                continue
            (lift if d > b * 1.2 else flat).append(f"{e['event']} ({b:.2f} before, {d:.2f} during, "
                                                     f"{int((e.get('during') or {}).get('purchases') or 0)} purchases)")
        L += ["", "### Sales windows"]
        if lift:
            L.append("- Lifted Meta ROAS: " + "; ".join(lift) + ". [observed] lessons.json")
        if flat:
            L.append("- Did not lift Meta ROAS: " + "; ".join(flat) + ". [observed] lessons.json")

    if ltv:
        prov = ltv.get("provenance", {})
        L += ["", "### Customers and repeat buying",
              f"- {ltv.get('customers')} customers and {ltv.get('orders')} website orders to {ltv.get('as_of')} (orders: "
              f"{prov.get('orders')}); {pct(ltv.get('repeat_customer_share'))} of customers bought again and they placed "
              f"{pct(ltv.get('orders_from_repeat_customers'))} of orders. Gross profit per order {rs(ltv.get('gp_per_order'))}. "
              "[observed orders, estimated margin] out:data-analyst/ltv_summary.json"]
        if ltv.get("gateways_that_pay_back_meta_cpa_365d"):
            L.append(f"- First products whose buyers' first-year gross profit covers the 12-month Meta cost per purchase "
                     f"({rs(ltv.get('meta_cost_per_purchase_12m'))}): " + ", ".join(ltv["gateways_that_pay_back_meta_cpa_365d"])
                     + ". [estimated margin] ltv_summary.json")

    if tp:
        b = tp.get("creative_batches") or []
        L += ["", "### Testing capacity",
              f"- Last {tp.get('window_days')} days: about {tp.get('purchases_per_week')} Meta purchases a week at "
              f"{rs(tp.get('cpa'))} each, {rs(tp.get('spend_per_day'))} a day. "
              + ("; ".join(f"{'A' if i == 0 else 'a'} {pct(x['test_budget_share'])} test budget ({rs(x['weekly_test_budget'])} a week) can kill "
                           f"{x['concepts_per_week_to_kill_floor']} losing concepts and confirm {x['concepts_per_week_to_confirm_winner']} "
                           "winner(s) a week" for i, x in enumerate(b)))
              + f". {tp.get('rule', '')} [observed] out:experiment-manager/test_plan.json"]
    return L


def write(root: Path) -> Path:
    page = root / "brand_brain" / "12_learnings.md"
    text = page.read_text(encoding="utf-8") if page.exists() else "# 12 Learnings\n\n" + LOG + "\n"
    with currency.use(currency.brand_currency(root)):   # money in the brand's own currency (INR reads as always)
        body = "\n".join(lines(root))
    block = START + "\n## What the account history says\n\n" + body + "\n" + END
    if START in text and END in text:
        text = re.sub(re.escape(START) + r".*?" + re.escape(END), lambda _: block, text, flags=re.S)
    else:
        head, sep, log = text.partition(LOG)
        title = head.split("\n", 1)[0] if head.startswith("#") else "# 12 Learnings"
        old = head[len(title):].strip()
        kept = re.findall(r"<!-- expert:begin.*?<!-- expert:end -->", old, flags=re.S)  # compiled expert input stays
        for k in kept:
            old = old.replace(k, "").strip()
        if old:  # the hand-written seed: keep it for history, out of every context pack
            arch = root / "brand_brain" / "archive"
            arch.mkdir(exist_ok=True)
            (arch / f"12_learnings_seed_before_{date.today():%Y%m%d}.md").write_text(
                "# Superseded: hand-written learnings seed\n\nReplaced by the generated seed in 12_learnings.md. Its numbers "
                "use old margins or old data; never quote them as current.\n\n" + old + "\n", encoding="utf-8")
        intro = ("The block below is rebuilt from the latest outputs on every record-keeper run. The record-keeper "
                 "appends dated entries to the log at the bottom; never edit an old log entry, add a correction instead.")
        extra = "".join(k + "\n\n" for k in kept)
        text = f"{title}\n\n{intro}\n\n{block}\n\n{extra}{LOG}{log if sep else chr(10)}"
    page.write_text(text, encoding="utf-8")
    return page


if __name__ == "__main__":
    p = write(Path(sys.argv[1]))
    print(json.dumps({"status": "OK", "wrote": str(p)}))
