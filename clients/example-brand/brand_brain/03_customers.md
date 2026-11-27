# 03 Customers

Last updated: <YYYY-MM-DD>. Meta numbers are Meta-attributed: they rank groups but do not prove what ads caused. Tags and source codes: see 00_INDEX.md.

## Who buys, per Meta (age x gender, last 12 months)

| Group | Share of spend | Share of purchase value | ROAS | Cost per purchase | Purchases |
|---|---|---|---|---|---|

Also note the last 3 months and the account lifetime if the shape differs. Flag groups with fewer than about 20 purchases as small.

## Where and how they see ads

- Placements: <ROAS and spend share per placement; flag big spend at low ROAS>
- Devices: <shares>
- Regions: <spend and, if Meta returns them, purchases; say if region conversions are not available>

## New vs repeat

| Period | New customers | Repeat customers | Repeat share | CAC (define it) |
|---|---|---|---|---|

## How they pay

| Mode | Share of orders |
|---|---|
| Prepaid online | |
| Cash on delivery | |
| EMI / buy now pay later | |
| Other | |

## Personas (mark [inferred] until the owner confirms)

### <Persona name> (<age, gender or other trait>)
- **Evidence:** <numbers and sources>
- **Buys:** <products, price range>
- **For whom / when:** <self, gift, occasion>
- **Their words:** <phrases from reviews, without names>
- **What stops them:** <objection, and the answer>

## Why they buy

| Reason | Share of reviews |
|---|---|

Main worries: <list>. Rating and review count: <value, source>.

## Occasions

| Occasion | What the data says | Status |
|---|---|---|

## When this is empty, ask the owner

1. Describe your best customer in two sentences. Who buys most often, and who spends most?
2. What share of orders are gifts?
3. What do customers say before they buy (DMs, calls, chats)? What worries them?
4. What share of customers buy again within a year?

## Where to find it

- **Meta:** Ads Manager > Breakdown > Age and Gender / Placement / Device / Region (or the Meta API with `breakdowns`); keep the attribution setting fixed.
- **Shopify:** Analytics > Reports > "Customers over time" (first-time vs returning), "Returning customers"; Customers > export; Settings > Payments for gateways; Orders filtered by payment method (COD).
- **WooCommerce:** Analytics > Customers; Orders export with payment method; review plugins (Judge.me, product reviews) export.
- **Custom SQL:**
  ```sql
  WITH firsts AS (SELECT customer_id, MIN(created_at) AS first_at FROM orders WHERE status IN (<paid>) GROUP BY 1)
  SELECT date_trunc('month', o.created_at) AS month,
         COUNT(DISTINCT CASE WHEN o.created_at = f.first_at THEN o.customer_id END) AS new_customers,
         COUNT(DISTINCT CASE WHEN o.created_at > f.first_at THEN o.customer_id END) AS repeat_customers
  FROM orders o JOIN firsts f USING (customer_id) WHERE o.status IN (<paid>) GROUP BY 1;

  SELECT payment_mode, COUNT(*) FROM orders o JOIN transactions t ON t.order_id = o.id GROUP BY 1;
  ```
- **Reviews:** Google Business Profile, the site's review widget, marketplace reviews. Count themes; quote words, not names.
