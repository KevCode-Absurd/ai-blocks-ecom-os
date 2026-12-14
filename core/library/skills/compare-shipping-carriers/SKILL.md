---
name: compare-shipping-carriers
description: "A carrier comparison priced on the store's own last three months of parcels: each courier, aggregator or label service costed per order across real weights, box sizes, zones and payment mix, then scored on delivery speed, postcode or ZIP coverage, failed deliveries and returns, return pickup, damage claims, surcharges and, where pay on delivery is offered, its fees and remittance days. Ends with a main carrier, a backup, routing rules and a short pilot plan. Use when shipping costs feel high, deliveries are slow or lost, pay-on-delivery cash arrives late, a new region opens, or an aggregator or courier pitches a new rate card."
---

# Compare shipping carriers

**You get:** a comparison sheet that prices each carrier or aggregator on the store's real shipment mix, a scorecard on speed, coverage, failed deliveries, returns and claims, a one-screen recommendation (main carrier, backup and routing rules), and a 2 to 4 week pilot plan with pass or fail lines.

## When to use

- Shipping cost per order has crept up, or shipping eats a big share of gross profit.
- Late, lost or damaged parcels are showing in tickets and reviews.
- Pay-on-delivery cash is slow to arrive, or failed-delivery and return charges are high.
- The store starts shipping to a new region or country.
- A courier or aggregator sends a new rate card and the owner wants to know if it is better.

## Not for

- Shipping rates and free-shipping line shown to buyers at checkout: use `set-up-shipping-rates-and-delivery-promise`.
- Choosing whether to use a 3PL at all: use `choose-3pl-or-self-fulfil`.
- Rules for which pay-on-delivery orders to confirm or block: use `cut-rto-on-cod-orders`.
- The full cost of returns and failed deliveries by product: use `returns-and-rto-cost-analysis`.

## What you need

Required (read access, level 1):

1. **Shopify order export**, last 3 months: Name, Created at, Shipping Zip, Shipping Province, Shipping Country, Payment Method, Total, Lineitem sku, Lineitem quantity, Fulfilled at.
2. **Parcel data:** weight and box size per order, or per SKU and box rule. If the store uses calculated rates, check every box is saved with its empty weight and size; missing ones undercharge shipping quietly.
3. **Current carrier invoices** for 3 months, with weight disputes, surcharges, pay-on-delivery fees and failed-delivery or return charges.
4. **Tracking outcomes:** delivered date, delivery attempts, returned to origin, lost or damaged, per shipment, from the carrier or aggregator panel.
5. **Rate cards** from 3 to 5 options, requested on the store's shipment profile.

Optional: support tickets tagged delivery, review mentions of delivery, the 3PL's own carrier rates.

Asking for rate cards is fine at level 1 with the client's go-ahead. Signing up for an account, accepting terms, switching the default carrier or paying a deposit needs the client's yes; the client creates any account and signs in.

## Before you start: the gates

1. **Gross profit per order on delivered cost.** Pass when shipping, pay-on-delivery fees and failed-delivery costs feed gross profit per order. Fail: compute it in step 6 before recommending; a cheaper carrier with more failed deliveries can cost more.
2. **Clean parcel data.** Pass when 90% of orders have a weight and box size. Fail: weigh and measure the top 20 SKUs and box sizes before pricing.
3. **Capacity.** Pass when the team can run two carriers during a pilot (two pickup times, two label flows). Fail: pilot on one product line or one region only.

## Steps

### 1. Build the shipment profile

From the export and parcel data, count orders by:

- **Weight slab** (for example 0.5 kg steps on many metric rate cards; 1 lb steps in the US) using the billable weight, which is the higher of actual and size-based weight. Many couriers divide length x width x height in centimetres by 5,000 to get kilograms, and some use 4,000 or 6,000; check each rate card for its own divisor. USPS Priority Mail charges by size for parcels over 1 cubic foot, dividing cubic inches by 139.
- **Zone:** the carrier's own zones. US zones 1 to 8 from the ship-from ZIP; UK mainland versus Highlands, islands and Northern Ireland; domestic versus cross-border zones in the EU; metro versus regional and remote areas in Canada and Australia.
- **Payment:** prepaid, or pay on delivery where the store offers it.

This profile, not the headline rate, is what every option is priced on.

### 2. Make the long list

US: USPS, UPS, FedEx, regional carriers, and label services (Shopify Shipping, free label tools or paid ones) that resell discounted rates. UK: Royal Mail, Evri, DPD, DHL and Parcelforce. EU: the national post (such as DHL and Deutsche Post, PostNL or La Poste and Colissimo), DPD, GLS and UPS. Canada: Canada Post, Purolator, UPS and FedEx. Australia: Australia Post, Sendle, Aramex and CouriersPlease. Multi-carrier platforms and aggregators give one panel and courier switching; direct contracts can be cheaper at volume. Pick 3 to 5 that serve the store's main zones.

### 3. Price each option on the profile

For each option: cost per order = sum over the profile of (orders in cell x rate for that weight and zone) + fuel and other surcharges + pay-on-delivery fee on those orders where offered + expected failed-delivery and return cost, divided by orders.

- **Pay-on-delivery fee (where offered):** usually a percentage of order value or a flat minimum, whichever is higher.
- **Failed delivery and return to sender:** many rate cards charge the forward rate again for the return leg; some charge less. Use each carrier's real return-to-sender rate from tracking data, not the store average.
- **Surcharges:** residential delivery, remote or delivery area, fuel, peak season and additional handling for large or heavy boxes; cross-border parcels add customs clearance and duty handling fees. Read each in the rate guide.
- **Insurance:** some label services include cover; Shopify Shipping includes up to $200 per label on Grow and higher plans with Shopify Payments. Check the store's plan.

### 4. Check coverage

Take every postcode or ZIP the store shipped to in 12 months. For each option, the share it serves, the share it serves for pay on delivery where offered, and the share it serves for return pickup. Weight by orders. A carrier with 98% of postcodes but weak in the store's top three states or regions is worse than it looks.

### 5. Measure speed and delivery quality

From tracking data, or from 20 test parcels per option to the store's top destinations:

- days from pickup to delivery by zone (median and 90th percentile);
- first-attempt delivery rate;
- pickup reliability (missed pickups per month);
- lost and damaged per 1,000 parcels, and how fast claims are paid.

Shoppers check tracking several times per order; slow or missing scans drive "where is my order" contacts, which are healthy under 3% of orders.

### 6. Check cash, failed deliveries and disputes

- **Remittance cycle (pay on delivery only):** days from delivery to cash in the bank, and whether early remittance costs a fee.
- **Weight disputes:** how the carrier re-weighs, how to contest, how often the store was charged a higher slab.
- **Non-delivery reports:** how failed deliveries are reported and how many reattempts are allowed before return to sender.

Put the remittance gap into the cash forecast: slower remittance means more cash tied up every week.

### 7. Score and decide

| Factor | Weight (practitioner default, adjust to the store) |
|---|---|
| Cost per order on profile | 35 |
| Speed and first-attempt delivery | 20 |
| Coverage (incl. pay on delivery and returns) | 15 |
| Failed delivery, returns and claims | 15 |
| Remittance and weight disputes | 10 |
| Panel, tracking page and integration | 5 |

Recommend one main carrier and one backup. Add routing rules where they pay: for example, a faster courier for metro prepaid orders, a wider-reach one for rural or remote areas, or a cheaper ground service for US zones 1 to 4. Products that are heavy, bulky or fragile ship worse and cost more; route them separately if needed.

### 8. Plan the pilot

Run 2 to 4 weeks on a slice (one region, or 20% of orders). Pass lines:

- cost per order within 5% of the modelled figure;
- delivery days at or better than the current carrier;
- first-attempt delivery and failed-delivery rate no worse than the current carrier;
- zero missed pickups in the last week.

If it passes, switch the main flow. Then update the delivery promise on the site to what the new carrier really achieves, padded so the store usually beats it. Audit invoices against order data every month.

## Checks before you hand it over

- Every option is priced on the store's own shipment profile, not the rate card headline.
- Billable weight uses each carrier's own size divisor.
- Pay-on-delivery fees, surcharges and failed-delivery returns are in the cost per order.
- Coverage is weighted by the store's real orders, including pay on delivery and return pickup.
- Speed comes from tracking data or test parcels, not carrier claims.
- There is a main carrier, a backup and written routing rules.
- The pilot has pass or fail lines and a date.
- No account opened or carrier switched without the client's yes.

## Output

1. **One-screen recommendation:** main carrier, backup, routing rules, cost per order before and after, expected change in gross profit per order and per month, and the pilot dates.
2. **Pricing sheet:** Option, Weight slab, Zone, Payment, Orders, Rate, Surcharges, Pay-on-delivery fee, Failed-delivery cost, Cost per order.
3. **Scorecard:** Option, Cost per order, Median days, 90th percentile days, First-attempt %, Coverage %, Pay-on-delivery coverage %, Return pickup %, Failed-delivery %, Lost or damaged per 1,000, Remittance days, Score.
4. **Pilot plan:** slice, dates, pass lines, owner.
5. **Monthly audit template:** invoice line, weight charged, weight measured, zone charged, zone expected, difference.

## Common mistakes

- **Comparing headline rates.** Step 3 prices the store's real weights, zones and payment mix.
- **Ignoring size-based weight.** Step 1 uses billable weight with each carrier's divisor.
- **Counting coverage by postcode count.** Step 4 weights by the store's orders.
- **Leaving out failed deliveries and returns to sender.** Step 3 adds each carrier's own rate.
- **Switching everything at once.** Step 8 pilots a slice with pass lines.
- **Not updating the delivery promise.** Step 8 resets it to real delivery times.

## Sources

- USPS size-based weight over 1 cubic foot.
- Saved package weights and sizes on Shopify.
- Shopify Shipping label billing and insurance.
- Specific, padded delivery dates.
- Healthy order-status contact rates.
- Shoppers check tracking often; proactive updates.
- Monthly invoice audits.
- Gross margin on delivered cost.
- Bulky products are hard to ship profitably.

What makes this skill ours: every option is priced on the store's own three-month parcel mix with billable weight and payment mix; coverage is weighted by real orders, including return pickup; each carrier's own failed-delivery rate and remittance days go into cost and cash; and the switch runs as a pilot with pass lines before the delivery promise is reset.

## Selling in India

Selling in India? Ishita (ishita-india-commerce) owns COD, RTO, quick commerce, Indian marketplaces and GST; hand those parts to her.

- Indian rate cards usually use 0.5 kg slabs, and many divide length x width x height in centimetres by 5,000.
- Zones run within city, within state, metro to metro, rest of India and special zones (north-east, Jammu and Kashmir, islands).
- Long list: direct couriers (Delhivery, Blue Dart, DTDC, Xpressbees, India Post Speed Post and others) and aggregators such as Shiprocket that route across couriers and handle COD remittance.
- Many Indian rate cards charge the forward rate again for the RTO leg. Use each courier's own RTO rate, COD fee, remittance days and NDR reattempt rules.
- A common route: a faster courier for metro prepaid orders and a wider-reach one for rest-of-India COD.
