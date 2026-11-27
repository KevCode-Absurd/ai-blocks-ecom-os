# 05 Offers and calendar

Last updated: <YYYY-MM-DD>. Tags and source codes: see 00_INDEX.md.

## Offer rules

- Usual discount depth: <e.g. up to X%>; deepest ever: <X% and when>.
- Codes: <codes, what they give, still valid?>
- Gifts with purchase, thresholds, bundles, free shipping thresholds: <list>
- Offers never allowed: <list>
- Is a sale running today? <yes/no, date checked>

## Offers by year

| Year | Event | Dates | Offer | Extras | Source |
|---|---|---|---|---|---|

Mark years [inferred] when the copy has no date and you matched it to festival dates.

## Yearly calendar for the category, joined to the brand's data

Pick the events that matter for this category and market (for example in India: Valentine's Day, Holi, Women's Day, Akshaya Tritiya, Mother's Day, Rakhi, Independence Day sales, Onam, Navratri, Karwa Chauth, Dhanteras, Diwali, wedding season, Black Friday / Cyber Monday, Christmas and New Year, end-of-season sales; elsewhere: Valentine's, Mother's Day, Prime Day, back to school, BFCM, holidays). Festival dates move every year: check them.

| Event (usual timing) | Type (major / minor) | Last year: month sales, orders / Meta ROAS during (before) | This year | Plan (spend, ROAS, sales target) |
|---|---|---|---|---|

What the history says: <which events lift results, which do not, late conversions after a sale>.

## Lead times

<creative lead time, stock or production lead time, shipping cut-off dates>

## When this is empty, ask the owner

1. List every sale you ran in the last two years: dates, discount, extras.
2. Which events matter most for you, and which ones never work?
3. What is planned for the next 6 months (sales, launches)?
4. How many days does your team or agency need to make sale creatives?

## Where to find it

- **Ads:** the Meta Ad Library and the ad account's creatives (primary text, headlines), campaign names with dates.
- **Shopify:** Discounts (codes and automatic discounts, with dates and usage); Analytics > "Sales by discount"; Marketing > campaigns.
- **WooCommerce:** Marketing > Coupons (usage, dates); Analytics > Coupons.
- **Custom SQL:**
  ```sql
  SELECT coupon_code, MIN(created_at), MAX(created_at), COUNT(*), SUM(discount) FROM orders WHERE coupon_code IS NOT NULL GROUP BY 1;
  SELECT date_trunc('month', created_at) AS month, SUM(total), COUNT(*) FROM orders WHERE status IN (<paid>) GROUP BY 1;
  ```
- **Owner files:** marketing calendars, monthly trackers, targets sheets. Save as `inputs/business_tracker/sales_calendar.csv` (year, event, start, end, type, notes).
