# Founder mode: PRD and tickets (1 Dec 2026)

## Why

A brand owner running their own D2C store needs more than a media buyer's view. They need to know what is left after
everything: GST, stock, shipping, returns, payment fees, Meta, influencers, salaries. Founder mode adds that to
AI Blocks D2C OS. Any brand can turn it on (`founder_mode: true` in `clients/<id>/founder.yaml`). The pilot
is the second brand in the brand menu.

## Principles

1. **Real money, not claimed money.** Revenue comes from the store's orders minus the owner's test orders. Meta's
   claimed purchases are never used as revenue.
2. **Every number says where it came from.** It is either a fact (an order, a courier charge, an owner answer) or an
   estimate (the RTO forecast for open orders, an average shipping cost). Estimates are labelled in the API and in
   the UI.
3. **Owner facts win.** When the owner states a fact that the systems do not record (for example "prepaid always got
   ₹299 off, collected outside Shopify"), it goes in `founder.yaml` with the date and the owner's words, and the
   engine applies it.
4. **Generic code, brand facts in the brand folder.** `core/` and `agents/` never name a client. Prices, BOM, recipes,
   exclusions and owner answers live in `clients/<id>/`.
5. **Read-only.** Founder mode never writes to Shopify, Shiprocket, Meta or the sheet.

## Sources (pilot brand)

| Source | How it gets in | Lands as |
|---|---|---|
| Shopify orders (all since launch) | Claude Shopify connector (GraphQL), landed with `--from-json` | `inputs/source/shopify_orders.json` → `inputs/orders.csv`, `inputs/order_lines.csv` |
| Shiprocket orders + shipment charges | signed-in Shiprocket tab (`--browser-js`) or an API user (`SHIPROCKET_EMAIL`) | `inputs/source/shiprocket_pull.json` → `inputs/shipments.csv` (contract + charge columns) |
| Bill of materials | Google Sheet 'Product Details', tab BOM | `inputs/bom.csv` |
| What is in each product | owner, editable | `inputs/sku_recipe.csv` |
| Shiprocket wallet passbook + COD payouts (what the courier really billed and paid out) | same signed-in tab (`--browser-js` now also pulls `account/details/passbook` and `account/details/remittance`, UTR dropped) or a compact export (`--passbook file.txt`) | `inputs/shipping_ledger.csv`, `inputs/cod_remittances.csv` |
| Store platform bills (plan, credits, apps, transaction fees) | admin Settings > Billing, saved as `inputs/source/<platform>_billing.txt` (#BILLS + #CHARGES) | `inputs/platform_billing.csv` |
| Payment gateway payments export (optional) | the gateway dashboard (steps below) | `inputs/gateway_ledger.csv` |
| Meta spend | Claude Meta connector | `meta/insights_account_daily.csv` (+ campaign/ad files for creative work) |
| Influencers, opex, loans, stock purchases, owner facts | owner | `founder.yaml` |

### Payment gateway export (Razorpay), for exact gateway fees

1. Razorpay Dashboard > Transactions > Payments (or Reports > Payments), pick the date range from the first order.
2. Download as CSV. Keep the columns: payment id, order receipt or notes (the store order number), amount, fee, tax,
   method, created at, status. No customer columns are needed; delete email and contact before saving.
3. Save it as `clients/<id>/inputs/gateway_ledger.csv`. Amounts in rupees (the API gives paise: divide by 100).
4. Razorpay's `fee` includes its GST; `tax` is that GST. The engine books `fee - tax` as the fee and `tax` as input
   credit. Failed payments are skipped. Orders found in the export are `fact`; all other prepaid orders keep
   `payment_gateway.fee_pct` on what was collected (`estimate`).

## The money model (per order)

```
gross_price          = Shopify total (GST included)
- owner discounts    = prepaid_discount_per_order on prepaid orders (owner fact)
= collected          (what the customer actually paid)
- output GST         = collected × rate / (1 + rate)
= net revenue        (ex GST)
- COGS               = Σ recipe(component qty × unit_cost) + part-order packaging   (ex GST)
= gross profit
- shipping           = forward freight + COD fee billed + weight-dispute charges + RTO return freight, shown AFTER GST
                       (from the courier's wallet passbook when landed; see "Courier costs, exactly")
- payment gateway    = the gateway export's fee, else collected × fee_pct (prepaid only), ex GST
- platform fee       = the platform's billed transaction fees, else store price × platform_fee.fee_pct
= contribution before marketing (per order); the P&L also takes off the COD remittance fee (on payout dates)
```

Order outcomes:
- **delivered**: full revenue, COGS, shipping.
- **rto / returned**: revenue 0, output GST 0, COGS reversed if `rto_product_recovered` (less `rto_restock_loss_pct`),
  forward + return freight still paid, gateway fee still paid (prepaid refund).
- **cancelled before shipping**: dropped entirely (no revenue, no cost). Shipments with a charge still count the charge.
- **open** (new / picked up / in transit / undelivered attempts): expected value. P(rto) = the brand's observed RTO
  rate for that payment mode over finished orders in the lookback window (fallback rates when too few). Revenue,
  GST and COGS are weighted by P(delivered); expected return freight by P(rto). Labelled `estimate`.
- **missing freight** (no charge yet): average freight of the last `window_days` for that payment mode and zone, plus
  `remote_state_uplift` for far states. Labelled `estimate`.

### Courier costs, exactly (from the wallet passbook)

When `inputs/shipping_ledger.csv` exists, every passbook row is booked once, on its order (reshipments like `1073-C`
fold into 1073) or, for owner tests and references that match no store order, on `ship_other`. The ledger wins over
the shipment record; a shipment's COD charge is only a quote and is never booked. Per order, in courier units
(`gst.shipping_rates_include_gst`: true = amounts include 18% GST, credit 18/118; false = 18% on top):

```
forward freight   = Freight Charges + Freight Charge Reversed (AWB re-assigned) + Cancelled credits
COD handling fee  = COD Charge + COD Charge Reversed (reversed on RTO)
weight disputes   = Forward Excess Weight (accepted / rejected) + RTO Excess Weight   (own P&L line; owner expects most back)
RTO return freight= RTO Freight Charge
```

Estimates (tagged): forward freight for orders with no rows yet; on open COD orders the chance the COD fee is reversed
(P(rto) x fee) and, for orders not labelled yet, the brand's observed share of COD orders billed a fee x the observed
fee rate (a fee posted after the freight is expected only if the brand's history shows late fees); expected return
freight = P(rto) x the brand's average return freight (incl. return weight charge); an RTO whose return leg is not
billed yet gets the average. COD payouts (`cod_remittances.csv`) put COD cash on the payout dates, the payout fee on
its own line ("COD remittance fee", a courier charge), and `cod_receivable` = COD on delivered orders - paid out.
Platform bills (`platform_billing.csv`) book the plan net of credits and the apps under Software (child lines) and the
transaction fees on their own line, as paid (no GST credit); unpaid charges are payables. `opex_items` in founder.yaml
are named monthly costs, each its own child line, GST-inclusive when `gst_included` (credit with `opex` in
`input_credit_on`).

### Break-even, no assumptions (`break_even` in the report)

- `price_periods`: runs of the single-kit store price read from the orders (a run under 3 orders folds into the one
  before it).
- `blended`: every real order to date; contribution per order on the economic basis (costs before GST where it is
  credited, output GST off what was collected, courier payout and platform fees spread over the orders they belong
  to) = break-even CAC; break-even ROAS = Meta's value per purchase over the same days / CAC.
- `current`: today's kit price; collected per mode (prepaid less the off-store discount); prepaid share of the last
  `break_even.window_days` (30) days; the brand's RTO rates; forward freight, COD fee per shipped COD order and weight
  charges from the passbook (window, else all time); average return freight; kit cost from the BOM; gateway rate
  (export, else fee_pct); platform fee rate; payout fee per rupee of COD. CAC = mix-weighted expected contribution
  per order placed; ROAS = kit price (what Meta's pixel records: the store total incl. GST, prepaid too) / CAC.
  Also `roas_at_meta_value`, `if_weight_disputes_refunded` and `after_fixed_costs` (monthly fixed costs incl. the
  platform plan's list price, spread over the current order rate). Every input is listed in `current.inputs`.
- The media-buyer pack uses `current.roas` for a founder-mode brand: `core.engine.founder.pack_breakeven(root)` is
  read first by `pause_rules.breakeven_for` (console, simulator, daily run), `decision_replay` and
  `retro_attribution` (which keeps its own figure as `store_breakeven_roas`). `python -m core.engine.founder` also
  writes the measured per-order costs into `inputs/cost_assumptions.csv` (marked `[observed]`) and the
  "Break-even (measured)" section of `brand_brain/09_economics.md`.

GST ledger (monthly): output GST on collected revenue of delivered (and expected) orders − input credit on Meta spend
(18% on top of reported spend), COGS (18% of BOM cost of goods sold, a simplification of purchase-time credit),
shipping (18%) and gateway fees (18%) = net GST payable. If `registered: false`, input GST becomes part of each cost.

## Statements

- **Income statement** (by month and total): gross sales (incl. GST) → discounts → returns (RTO reversals) → GST
  collected → net revenue → COGS → gross profit → shipping & fulfilment → payment fees → contribution → marketing
  (Meta ex GST, influencers, other) → contribution after marketing → opex (employees, software, rent, professional
  fees, other, one-off) → EBITDA → depreciation (0) → profit before tax → income tax provision → net income.
  Each line has `value`, `basis` (fact / estimate / owner), `pct_of_net_revenue`.
- **Cash flow** (by month): cash in = prepaid at order + COD remitted (COD delivered; remittance lag ignored in v1,
  labelled). Cash out = stock purchases (at purchase date), Meta incl. GST, shipping incl. GST, influencers, opex,
  GST paid (net payable, settled the next month), gateway fees. Operating / investing (none) / financing (loans,
  founder money). Closing cash.
- **Balance sheet** (as of a date): Assets: cash (derived), COD receivable (delivered COD not yet remitted, if known;
  else 0), inventory at cost (stock bought − COGS of goods shipped and not returned), GST input credit carried. 
  Liabilities: GST payable, loans, payables. Equity: founder money in + retained earnings. Must balance; the API
  returns `check: assets - liabilities - equity` and the UI shows it.
- **Unit economics**: per kit, by payment mode (prepaid vs COD), for the last 14 days and all time: price, discount,
  GST, net revenue, COGS, shipping, gateway, RTO cost per order (expected), contribution, then Meta CAC (Meta spend ÷
  real orders) and contribution after marketing per order. Break-even CAC and break-even ROAS on Meta.
- **COGS calculator**: recipe table editor + "price an order" tool (choose products and quantities → COGS).
- **Shipping & RTO**: freight by courier, zone, state and payment mode; last-14-days average; RTO rate by payment mode
  and state (with counts so small samples are visible); open orders and their expected outcome.

## API contract

All under `/api/desk/founder…` (module `core/console/founder_routes.py`, registered in `desk_routes.MODULES`).
The engine function `core.engine.founder.report(root, start=None, end=None) -> dict` returns:

```json
{
  "brand": "…", "currency": "INR", "as_of": "2026-12-01", "range": {"start": "…", "end": "…"},
  "enabled": true,
  "sources": [{"name": "Shopify orders", "rows": 129, "last": "2026-12-01", "status": "ok", "note": "…"}],
  "assumptions": [{"key": "prepaid_discount_per_order", "value": 299, "basis": "owner", "said": "…", "date": "2026-12-01"}],
  "headline": {"net_revenue": 0, "gross_profit": 0, "contribution_after_marketing": 0, "net_income": 0,
                "orders_real": 0, "orders_excluded": 0, "rto_rate": {"cod": 0, "prepaid": 0},
                "meta_spend": 0, "cac_meta": 0, "breakeven_roas": 0, "cash": 0, "estimate_share": 0},
  "income_statement": {"months": ["2026-08", "…"], "lines": [{"key": "gross_sales", "label": "Gross sales (incl. GST)",
                        "values": {"2026-08": 0}, "total": 0, "basis": "fact", "level": 0, "kind": "revenue|cost|subtotal",
                        "pct_of_net_revenue": 0.0}]},
  "gst": {"months": [], "lines": [{"key": "output_gst", "values": {}, "total": 0}, {"key": "itc_ads"}, {"key": "itc_cogs"},
           {"key": "itc_shipping"}, {"key": "itc_gateway"}, {"key": "net_payable"}]},
  "cash_flow": {"months": [], "lines": [ "same shape as income_statement" ], "closing_cash": {}},
  "balance_sheet": {"as_of": "…", "assets": [{"key": "cash", "label": "Cash", "value": 0, "basis": "estimate"}],
                     "liabilities": [], "equity": [], "totals": {"assets": 0, "liabilities": 0, "equity": 0}, "check": 0},
  "unit_economics": {"windows": ["last_14d", "all_time"], "by_mode": {"prepaid": {"last_14d": {"orders": 0, "price": 0,
                      "discount": 0, "gst": 0, "net_revenue": 0, "cogs": 0, "shipping": 0, "gateway": 0, "rto_cost": 0,
                      "contribution": 0, "cac_meta": 0, "contribution_after_marketing": 0}}, "cod": {}, "all": {}},
                      "breakeven_cac": 0, "breakeven_roas": 0},
  "orders": [{"order": "#1139", "date": "…", "mode": "cod", "status": "in_transit", "outcome": "open",
              "products": "Kit ×1", "collected": 0, "net_revenue": 0, "cogs": 0, "shipping": 0, "shipping_basis": "fact|estimate",
              "gateway": 0, "p_rto": 0.0, "contribution": 0, "state": "…", "zone": "…", "courier": "…", "excluded": false}],
  "shipping": {"by_courier": [], "by_zone": [], "by_state": [], "by_mode": [], "avg_last_14d": {"cod": 0, "prepaid": 0},
                "rto_by_mode": [], "rto_by_state": []},
  "cogs": {"bom": [{"component": "…", "unit_cost": 0, "pieces_per_kit": 0}], "kit_cost": 573,
           "recipes": [{"product": "…", "components": [{"component": "…", "qty": 0, "cost": 0}], "unit_cogs": 0}]},
  "warnings": ["…"],
  "break_even": {"basis": "…", "roas_base": "…", "price_periods": [{"price": 2799, "from": "…", "to": "…", "orders": 0, "current": true}],
                 "blended": {"orders": 0, "cac": 0, "roas": 0, "meta_value_per_purchase": 0},
                 "current": {"price": 0, "mix": {}, "per_mode": {"cod": {"delivered": {}, "rto": {}, "expected_contribution": 0}},
                             "cac": 0, "roas": 0, "roas_at_meta_value": 0, "if_weight_disputes_refunded": {}, "after_fixed_costs": {},
                             "inputs": [{"name": "…", "value": 0, "basis": "fact|owner|estimate", "source": "…"}]}},
  "sensitivity": {"shipping_rates_include_gst": {"setting": true, "net_income": 0, "net_income_other_reading": 0}}
}
```

Additions (1 Dec): income statement lines may carry `parent` (a breakdown of that line: `ship_forward`,
`ship_cod_fee`, `ship_weight`, `ship_rto`, `ship_other` under `shipping`; `opex_item_*`, `opex_platform_plan`,
`opex_platform_apps` under their opex category); new lines `cod_remittance_fee` and `platform_fees`. Headline adds
`net_income_if_weight_disputes_refunded`, `weight_disputes`, `breakeven_*_blended`, `cod_receivable`; headline
`breakeven_roas` / `breakeven_cac` are `break_even.current`. `unit_economics.by_outcome` (prepaid/COD x
delivered/RTO, real finished orders); `shipping.reconciliation` (passbook by category vs booked, COD payouts),
`shipping.courier_stats`, `shipping.weight_dispute_totals`. GST adds `itc_opex`.

Endpoints:
- `GET /api/desk/founder?start=&end=` → the report (cached per brand until inputs change).
- `GET /api/desk/founder/cogs` and `POST /api/desk/founder/cogs/price` `{items: [{product, qty}]}` → `{lines, total}`.
- `POST /api/desk/founder/settings` (owner) → updates allowed keys in `founder.yaml` (opex lines, marketing_other,
  capital, gateway fee, prepaid discount, fallback RTO). Writes a `.bak` first.
- `POST /api/desk/founder/recipe` (owner) → replaces `inputs/sku_recipe.csv` rows for one product.

## Console

One sidebar entry **Founder** (shown only when the active brand has founder mode on). Tabs: Overview · P&L ·
Unit economics · Orders · Cash flow · Balance sheet · GST · Shipping & RTO · COGS · Settings. Uses the kit
(`K.takeaway`, `K.metricStrip`, `K.card`, `table.t`), black and white, green/red only for profit and loss.
Estimates show a small "est." tag and a dotted underline with a tooltip naming the assumption.

## Tickets

| # | Ticket | Owner | Files |
|---|---|---|---|
| F1 | Brand folder, connections, founder.yaml, BOM, recipes, raw pulls (Shopify, Shiprocket, Meta daily) | Claude (lead) | `clients/<id>/…` (git-ignored) |
| F2 | Landers: Shopify JSON → orders.csv + order_lines.csv (tax, shipping, gateway, test flag, no PII); Shiprocket JSON → shipments.csv with charge columns; `--browser-js` snippet for Shiprocket; BOM sheet → bom.csv | subagent A | `core/connect/founder_ingest.py`, tests |
| F3 | Engine: per-order economics, RTO forecast, shipping estimate, income statement, GST, cash flow, balance sheet, unit economics, COGS calculator; `report()`; CLI `python -m core.engine.founder <brand>` writes `outputs/founder/report.json` | subagent A | `core/engine/founder.py`, `core/test/test_founder.py` |
| F4 | Console: routes module, brand gating (`founder_mode`), Founder screen with tabs, settings and recipe editing | subagent B | `core/console/founder_routes.py`, `desk_routes.py`, `api.py` brand flag, `ui/screens/founder.js`, `ui/founder.css`, `ui/index.html`, `lib.js` ORDER + `when` |
| F5 | Creative intelligence: per-ad Meta pull, media download, match to the owner's local ad files, Gemini tagging, creative report | subagent C | `clients/<id>/meta`, `creative_library`, `outputs/creative`; pack scripts only if a bug blocks |
| F6 | Nightly sync for the brand (Claude task: Shopify + Shiprocket + Meta + sheet → landers → report) | Claude (lead) | scheduled task, `clients/<id>/` |
| F7 | Ship: tests, desktop exe rebuild + install, console restart, web link, handoff doc, how-it-works guide | Claude (lead) | done; the handoff was folded into `docs/` on 2 Dec 2026 |

## Done means

- Brand menu shows the first brand and the new brand in the console and the desktop app; switching keeps data walled.
- Founder screen shows the statements for the new brand from its real data; numbers tie out (balance sheet check 0,
  income statement total = sum of per-order contributions − marketing − opex).
- Owner test orders excluded and listed. Every estimate labelled.
- The first brand unchanged (no founder screen unless turned on).
- `python -m pytest core/test -q` passes, including the client-name ban.

## Stock & reorder (T9.8, 2 Dec)

One more founder-only screen, **Stock & reorder** (`founder-stock`, right after Founder in the nav): when to buy or
start making stock, how many, what it costs and where it sits. Engine `core/engine/reorder.py`, routes
`core/console/reorder_routes.py`, screen `ui/screens/founder_stock.js`. Read-only: it suggests, it never places an
order. Its only writes are `outputs/reorder/settings.json` and `outputs/reorder/orders.jsonl`; never `founder.yaml`.

Inputs: `inputs/stock.csv` (stock.py's columns plus optional `location`/`warehouse` and `supplier`), order lines, the BOM
and recipes, `founder.yaml` stock purchases (`units_kits`), optional `inputs/stock_history.csv` (date, sku, on_hand) and
`inputs/sales_calendar.csv`. With no stock file, a BOM brand gets parts on hand as an estimate: bought (purchases x
pieces per kit) minus used by orders since launch (returns put back when `rto_product_recovered`).

Forecast per item (a part's daily use = each product's daily units x pieces in its recipe):

```
sales by day     zero-filled from the first sale; sold-out days are missing, not zero (stock history, the parts
                 estimate, and the days since the last sale for an item sold out now)
level            weighted average of the last 7/14/28/56 days (0.4/0.3/0.2/0.1), weekday-adjusted, brought to today
trend            least-squares slope over 8 weeks (21+ days), capped at max_trend_per_month (30%) of the level,
                 damped 0.98 a day (adds at most ~49 days of slope)
weekday index    8+ weeks: sales / centred 7-day average per weekday, shrunk a third toward 1
forecast(day)    max(0, level + slope x damped days) x weekday index x sale multiplier (settings bumps)
new item         < 14 days: low confidence, category (product type) average mixed in, no trend
slow item        no sale in 30+ days (and stock on hand): forecast 0, cash tied up at cost
safety stock     z(service level, default 95% = 1.645) x sigma (daily swing around the fit) x sqrt(lead time);
                 too little history: safety_days x forecast
confidence       high: 56+ days and weekly swing <= 35%; medium: 28+ days and <= 70%; else low
back-test        forecast the last 14 days from the data before them: error = |forecast total - sold| / sold,
                 daily error = sum of daily misses / sold (shown on the screen)
```

Plan per item (C(a, b) = forecast units from day a to day b):

```
position         on hand + incoming (stock file, later purchases, orders marked here)
order by         the day t with C(0, t + lead) = position - safety stock
suggested qty    C(0, order day + lead + target cover) + safety stock - position, up to the MOQ, then whole case packs
status           sold out / order now (order by <= now_days, 3) / order soon (<= soon_days, 14) / slow / fine
cash             qty x unit cost (settings, sku_cogs, recipe BOM cost, or BOM part cost) + GST as founder._purchase
make/buy plan    weekly for plan_weeks (12): a batch for target cover lands when stock would end a week under safety
transfer         a place under lead + safety days and another with spare: equalise days of cover if the sender keeps
                 more than lead + safety days (sales split by settings shares, else equally, labelled)
cash check       now + soon vs founder cash (headline cash); if short: items that sell out before new stock could
                 land first (highest margin per unit first), then soonest to sell out
```

Lead time: stock file `lead_time_days`, else item setting, else supplier setting, else default, else 14 days shown as
assumed. Endpoints: `GET /api/desk/reorder/plan`, `GET /api/desk/reorder/export.csv`, `POST desk/reorder/settings`
(owner), `POST desk/reorder/mark_ordered` and `POST desk/reorder/order_status` (editor).
