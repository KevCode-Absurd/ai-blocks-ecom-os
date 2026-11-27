# 02 Products

Last updated: <YYYY-MM-DD>. Say which orders count (channel, statuses, before or after returns). Tags and source codes: see 00_INDEX.md.

## Structure

- **Categories / product types:** <list>
- **Materials, variants, sizes:** <list>
- **Catalogue size:** <products, variants, product sets in the Meta catalogue; items blocked from ads>

## Price bands

| Band | Products sold | Share of sales |
|---|---|---|
| <band> | | |

Average price per item by category: <table or list>.

## Average order value (AOV)

| Measure | Value | Status | Source |
|---|---|---|---|
| Store AOV, last 12 months | | | |
| AOV by year | | | |
| Meta-attributed value per purchase | | | |
| Other AOV figures (finance, tracker) | | [conflict?] | |

## Category sales mix over time

| Category | <period 1> | <period 2> |
|---|---|---|
| <category> | <sales (share)> | |

What changed: <one or two lines>.

## Stock vs made-to-order / bundles / subscriptions

<shares if they apply>

## Best sellers and heroes

| SKU | Name | Sales | Units |
|---|---|---|---|

- Hero SKUs (mirror `catalog.hero_skus` in brand_brain.json): <list>
- Gateway SKUs (first purchases that lead to repeat; from order lines): <list or [missing]>
- Excluded SKUs (never advertise): <list and reason>
- Watch-outs: <high-return items, low stock>

## Named collections

<names, launch dates, where seen>

## Returns

<return rate by units and value; top returned SKUs; reasons if known>

## When this is empty, ask the owner

1. What are your top 10 products by sales, and which ones bring people back?
2. Which products should never be advertised (low stock, low margin, discontinued)?
3. Which collections or launches are coming in the next 3 months?
4. Why do customers return things most often?

## Where to find it

- **Shopify:** Analytics > Reports > "Sales by product" and "Sales by product variant SKU"; "Average order value over time"; "Returns by product". Products > export CSV for types, tags, vendors. Meta catalogue via Facebook & Instagram channel.
- **WooCommerce:** Analytics > Products, Categories, Variations; Analytics > Revenue (AOV); Products > Export CSV; refunds in Orders.
- **Custom SQL:**
  ```sql
  SELECT p.product_type, date_trunc('month', o.created_at) AS month,
         SUM(oi.selling_price) AS sales, SUM(oi.quantity) AS items
  FROM orders o JOIN order_items oi ON oi.order_id = o.id JOIN products p ON p.id = oi.product_id
  WHERE o.status IN (<paid statuses>) GROUP BY 1, 2;

  SELECT oi.sku, SUM(oi.selling_price) AS sales, SUM(oi.quantity) AS units
  FROM order_items oi JOIN orders o ON o.id = oi.order_id
  WHERE o.status IN (<paid statuses>) GROUP BY 1 ORDER BY 2 DESC LIMIT 40;

  SELECT SUM(total) / COUNT(*) AS aov FROM orders WHERE status IN (<paid statuses>) AND created_at >= now() - interval '12 months';
  ```
- Save monthly mixes in `templates/sales_by_category_monthly.csv` format.
