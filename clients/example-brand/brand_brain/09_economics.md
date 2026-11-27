# 09 Economics

Last updated: <YYYY-MM-DD>. Mark every margin and cost [test-value] until the owner gives real ones. Scripts compute every number; the model never does the maths. Tags and source codes: see 00_INDEX.md.

## Margin mode

<POAS_EXACT (real cost per SKU or order line) / POAS_ESTIMATED (category or average margins) / ROAS_MER_FALLBACK (no costs)>. Must match `economics.margin_mode` in brand_brain.json.

## Product margins by category

| Category | Gross margin | Status | Basis |
|---|---|---|---|

Keep the CSV in `inputs/category_margins.csv` (template: `templates/category_margins.csv`) or per-SKU costs in `templates/sku_cogs.csv`.

## Cost per order

| Item | Value | Status | Source |
|---|---|---|---|
| Tax inside the price | | | |
| Shipping | | | |
| Packaging | | | |
| Payment gateway fee | | | |
| COD return-to-origin rate and cost | | | |
| Reverse pickup per return | | | |
| Refunds | | | |

Keep these in `inputs/cost_assumptions.csv` (template: `templates/cost_assumptions.csv`).

## Unit economics

| Measure | Value |
|---|---|
| AOV | |
| Product gross profit per order | |
| minus shipping, packing, gateway, RTO, refunds | |
| **Gross profit per order** | |
| Gross profit margin | |
| **Break-even ROAS** (1 / margin) | |

## Targets

| Month | Key event | Planned ad spend | Expected ROAS / MER | Sales target | Actual sales | Actual ROAS / MER |
|---|---|---|---|---|---|---|

Mirror the confirmed values in brand_brain.json: `target_roas`, `target_mer`, `target_cpa`, `target_cm3_pct`, `guardrails.max_daily_spend`. Say which are assumed in `brand_brain.assumptions.json`.

## Channel spend split

<Meta vs Google vs others, by month or year, and the source>

## When this is empty, ask the owner

1. What does each product cost you? A sheet with SKU and unit cost is best; rough margins by category are enough to start.
2. What do you pay per order for shipping, packaging and payment fees? What share of COD orders come back?
3. What return do you need from ads: a ROAS, a cost per order, or a profit per order?
4. What is the most you will spend on Meta in a day?
5. Do you have a monthly plan with spend and sales targets?

## Where to find it

- **Shopify:** Products > variant > "Cost per item", then Analytics > "Profit by product" (needs costs); Settings > Shipping; Shopify Payments / gateway fee statements; Finance reports.
- **WooCommerce:** a cost-of-goods plugin (meta `_wc_cog_cost`); gateway fee reports from Razorpay, Stripe or PayPal; shipping invoices.
- **Custom SQL:**
  ```sql
  SELECT p.product_type, SUM(oi.selling_price - oi.cost_price) / NULLIF(SUM(oi.selling_price), 0) AS margin
  FROM order_items oi JOIN products p ON p.id = oi.product_id JOIN orders o ON o.id = oi.order_id
  WHERE o.status IN (<paid>) GROUP BY 1;
  ```
- **Owner files:** P&L, monthly tracker, targets sheet.
