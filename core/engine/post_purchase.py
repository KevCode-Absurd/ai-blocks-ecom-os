"""Losses after the sale: the money an order can still lose once it is paid, each with its own on/off switch.

They live as rows in the brand's inputs/cost_assumptions.csv (the post_purchase block), next to the other per-order
costs, so they are dated, logged and loaded into the warehouse the same way:

    cod_rto            cod_rto_on               rto_rate_of_cod_pct, rto_cost_per_rto_order
    returns            returns_on               return_rate_pct (optional), reverse_shipping_per_return, restock_loss_pct
    chargebacks        chargebacks_on           chargeback_rate_pct_prepaid, chargeback_fee, chargeback_goods_lost
    refunds_no_return  refunds_no_return_on     refund_no_return_rate_pct

A brand with no switch rows behaves exactly as before this block existed: COD returns-to-origin and returns on,
chargebacks and refunds without a return off. A loss that is off is zero everywhere (gross profit in the scripts, the
warehouse, store_gp and the profit value sent to Meta) and hidden on the Costs screen, in memory and in the prompts.

Defaults by market (setup and the Costs screen's "Use the defaults for ..." button):
    india_cod_heavy   COD RTO on, returns on, chargebacks off
    india_prepaid     COD RTO on only when the store takes any COD, returns on, chargebacks off
    global_prepaid    COD RTO off, returns on, chargebacks on at an assumed 0.6% of prepaid orders (see CHARGEBACK_BASIS)
"""

from __future__ import annotations

LOSSES: list[dict] = [
    {"id": "cod_rto", "switch": "cod_rto_on", "default_on": True, "label": "COD orders that come back", "phrase": "COD orders that come back undelivered (RTO)",
     "short": "Failed COD", "applies": "cash-on-delivery orders",
     "why": "A cash-on-delivery order that is refused or never delivered comes back to you (return to origin, RTO). "
            "You pay shipping both ways and sell nothing. Common in India and other COD markets; most US and card-paid "
            "stores have none.",
     "fields": ["rto_rate_of_cod_pct", "rto_cost_per_rto_order"]},
    {"id": "returns", "switch": "returns_on", "default_on": True, "label": "Customer returns", "phrase": "customer returns",
     "short": "Returns", "applies": "delivered orders",
     "why": "A customer sends a delivered order back. You refund the sale, pay the pickup, and some goods cannot be "
            "sold again. Real returns in your order data are counted; the rate is only for orders too new to tell.",
     "fields": ["return_rate_pct", "reverse_shipping_per_return", "restock_loss_pct"]},
    {"id": "chargebacks", "switch": "chargebacks_on", "default_on": False, "label": "Chargebacks", "phrase": "chargebacks",
     "short": "Chargebacks", "applies": "prepaid (card) orders",
     "why": "In the US most failed payments show up as chargebacks: the card holder disputes the charge, the bank "
            "takes the money back and adds a fee, and the goods rarely come back. COD returns-to-origin are mostly an "
            "India thing.",
     "fields": ["chargeback_rate_pct_prepaid", "chargeback_fee", "chargeback_goods_lost"]},
    {"id": "refunds_no_return", "switch": "refunds_no_return_on", "default_on": False, "label": "Refunds without a return", "phrase": "refunds where the customer keeps the item",
     "short": "Refunds kept", "applies": "every order",
     "why": "Money back where the customer keeps the item: damaged in transit, a 'did not arrive' claim, a goodwill "
            "refund. Leave it off unless you see these often.",
     "fields": ["refund_no_return_rate_pct"]},
]
BY_ID = {x["id"]: x for x in LOSSES}
SWITCHES = {x["switch"]: x["id"] for x in LOSSES}

CHARGEBACK_BASIS = ("Assumption, not measured: US card stores usually see well under 1% of orders disputed, and Visa "
                    "and Mastercard start monitoring a merchant near 1%. Fee: Stripe and Shopify Payments charge about "
                    "USD 15 a dispute. Use your payment provider's dispute report.")
# key -> label, unit (% | money | yes_no), slider range and step, default value per market group, basis for that default
FIELDS: dict[str, dict] = {
    "rto_rate_of_cod_pct": {"label": "Share of COD orders that come back", "unit": "%", "min": 0, "max": 60, "step": 1,
                            "default": {"india": 20, "global": 20},
                            "basis": "Guess: share of COD orders that come back undelivered"},
    "rto_cost_per_rto_order": {"label": "Cost of each one (shipping both ways, packing)", "unit": "money", "min": 0, "max": 2000,
                               "step": 10, "default": {"india": 150, "global": 15},
                               "basis": "Guess: forward plus return shipping on a failed COD order"},
    "return_rate_pct": {"label": "Expected return rate (new orders)", "unit": "%", "min": 0, "max": 50, "step": 0.5,
                        "default": None, "optional": True,
                        "basis": "Optional: share of sales refunded; left out, the profit sent to Meta uses the last 12 months of refunds"},
    "reverse_shipping_per_return": {"label": "Pickup cost per return", "unit": "money", "min": 0, "max": 1000, "step": 10,
                                    "default": {"india": 80, "global": 8},
                                    "basis": "Guess: pickup cost on a customer return"},
    "restock_loss_pct": {"label": "Goods that cannot be resold", "unit": "%", "min": 0, "max": 100, "step": 5,
                         "default": {"india": 0, "global": 0},
                         "basis": "Share of a returned item's product cost written off (damaged, used, custom-made)"},
    "chargeback_rate_pct_prepaid": {"label": "Share of prepaid orders charged back", "unit": "%", "min": 0, "max": 5, "step": 0.1,
                                    "default": {"india": 0.2, "global": 0.6}, "basis": CHARGEBACK_BASIS},
    "chargeback_fee": {"label": "Fee per chargeback", "unit": "money", "min": 0, "max": 2000, "step": 1,
                       "default": {"india": 0, "global": 15}, "basis": CHARGEBACK_BASIS},
    "chargeback_goods_lost": {"label": "Goods are lost too", "unit": "yes_no", "min": 0, "max": 1, "step": 1,
                              "default": {"india": 1, "global": 1},
                              "basis": "Yes: the customer keeps the item, so the whole sale is lost, not only the profit"},
    "refund_no_return_rate_pct": {"label": "Share of orders refunded, item kept", "unit": "%", "min": 0, "max": 10, "step": 0.1,
                                  "default": {"india": 0.5, "global": 0.5},
                                  "basis": "Guess: refunds where the customer keeps the item"},
}
MARKETS = ("india_cod_heavy", "india_prepaid", "global_prepaid")


def truthy(v, default: bool = False) -> bool:
    s = str(v if v is not None else "").strip().lower()
    if s in ("1", "1.0", "true", "yes", "y", "on"):
        return True
    if s in ("0", "0.0", "false", "no", "n", "off"):
        return False
    return default


def state(rows: dict) -> dict[str, bool]:
    """{loss id: on?} from cost_assumptions rows {key: value}. A missing switch takes today's default."""
    return {x["id"]: truthy(rows.get(x["switch"]), x["default_on"]) for x in LOSSES}


def has_switches(rows: dict) -> bool:
    return any(k in rows for k in SWITCHES)


def market_defaults(market: str | None, cod_share_pct: float | None = None) -> dict[str, bool]:
    """Which losses a market starts with. india_prepaid keeps COD RTO only when the store takes some COD (unknown: on)."""
    m = market if market in MARKETS else "india_prepaid"
    if m == "india_cod_heavy":
        cod = True
    elif m == "india_prepaid":
        cod = cod_share_pct is None or cod_share_pct > 0
    else:
        cod = bool(cod_share_pct) and cod_share_pct > 0   # a global store that does take COD can still count it
    return {"cod_rto": cod, "returns": True, "chargebacks": m == "global_prepaid", "refunds_no_return": False}


def rows_for(market: str | None, cod_share_pct: float | None, existing: dict, unit: str = "INR") -> list[dict]:
    """cost_assumptions rows that set the market's switches, plus any number an on loss needs and the file lacks."""
    on = market_defaults(market, cod_share_pct)
    grp = "india" if str(market or "").startswith("india") else "global"
    out = [{"key": x["switch"], "value": "1" if on[x["id"]] else "0", "unit": "on/off",
            "basis": f"Default for {market or 'india_prepaid'}: {'on' if on[x['id']] else 'off'}"} for x in LOSSES]
    for x in LOSSES:
        if not on[x["id"]]:
            continue
        for k in x["fields"]:
            f = FIELDS[k]
            if k in existing or not f.get("default"):
                continue
            out.append({"key": k, "value": str(f["default"][grp]), "basis": f["basis"],
                        "unit": {"%": "%", "money": unit, "yes_no": "yes/no"}[f["unit"]]})
    return out


def words(rows: dict) -> str:
    """One plain line for prompts and briefs: which losses gross profit counts for this brand, and which it does not."""
    st = state(rows)

    def num(k):
        try:
            return float(rows.get(k))
        except (TypeError, ValueError):
            return None
    on, off = [], []
    for x in LOSSES:
        if not st[x["id"]]:
            off.append(x["phrase"])
            continue
        bits = []
        if x["id"] == "cod_rto" and num("rto_rate_of_cod_pct") is not None:
            bits.append(f"{num('rto_rate_of_cod_pct'):g}% of COD orders")
        if x["id"] == "chargebacks" and num("chargeback_rate_pct_prepaid") is not None:
            bits.append(f"{num('chargeback_rate_pct_prepaid'):g}% of prepaid orders")
        if x["id"] == "refunds_no_return" and num("refund_no_return_rate_pct") is not None:
            bits.append(f"{num('refund_no_return_rate_pct'):g}% of orders")
        on.append(x["phrase"] + (f" ({', '.join(bits)})" if bits else ""))
    s = "Losses after the sale that gross profit counts for this brand: " + (", ".join(on) if on else "none") + "."
    if off:
        s += " Switched off, so never count or mention them as a cost: " + ", ".join(off) + "."
    return s


def from_csv(path) -> dict:
    """Latest value per key of a cost_assumptions.csv (latest valid_from wins; blank = from the start)."""
    import csv
    from pathlib import Path
    p = Path(path)
    if not p.exists():
        return {}
    with open(p, encoding="utf-8", newline="") as f:
        recs = sorted(csv.DictReader(f), key=lambda r: str(r.get("valid_from") or ""))
    return {r["key"]: r.get("value") for r in recs if r.get("key")}


def for_brand(root) -> dict:
    """The current cost_assumptions rows of a brand folder (the pack's defaults when the brand has none)."""
    from pathlib import Path
    p = Path(root) / "inputs" / "cost_assumptions.csv"
    return from_csv(p)
