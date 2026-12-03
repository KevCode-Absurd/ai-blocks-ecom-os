# Data contract: what the agent reads, and what happens without it

This is the input list for the ads and profit engine (the Meta agent, `agents/d2c-meta-media-buyer/data_contract.yaml`).
The other areas read the Brand Brain and their own connections; [SPEC.md](SPEC.md), section 5, lists them.

Every input lives in your brand folder (`clients/<brand>/`). The agent checks this list before every run (`python -m core.pack doctor <brand>`). Missing data never stops a run: the agent falls back, says so on every number it touches, and writes the question to ask you in `outputs/data_requests.md`.

| Input | Files | Comes from | Used by | If missing |
|---|---|---|---|---|
| **Meta campaigns, ad sets, ads and creatives** | `meta/campaigns.csv`, `meta/adsets.csv`, `meta/ads.csv`, `meta/creatives.csv` | meta-ads MCP (read only), pulled automatically | account-auditor, creative-intel, decision-planner, deployer | the run stops and asks |
| **Monthly Meta results by campaign, ad set and ad** | `meta/insights_campaign_monthly.csv`, `meta/insights_adset_monthly.csv`, `meta/insights_ad_monthly.csv` | meta-ads MCP, pulled automatically | data-analyst, account-auditor, creative-intel, decision-planner | the run stops and asks |
| **Daily Meta results by campaign** | `meta/insights_campaign_daily.csv` | meta-ads MCP | data-analyst, decision-planner, record-keeper | runs with less: Day-level pacing, fatigue curves and 7/14/30-day outcome checks are skipped. |
| **Age, gender, placement, device and region splits** | `meta/insights_account_monthly_by_age_gender.csv`, `meta/insights_campaign_monthly_by_placement.csv` (optional: `meta/insights_ad_monthly_by_age_gender.csv`, `meta/insights_account_monthly_by_device.csv`, `meta/insights_account_monthly_by_region.csv`) | meta-ads MCP | data-analyst, creative-intel | runs with less: Audience x format winners are skipped. |
| **Pixel and Conversions API health** | `meta/signal.json` | meta-ads MCP (dataset stats and match quality) | signal-qa | runs with less: Signal QA returns WARN, so no scale ticket can pass. |
| **Monthly store sales, orders, items, returns and refunds (all channels, not just Meta)** | `inputs/store_monthly.csv` |  | signal-qa, data-analyst, record-keeper | runs with less: Only Meta-reported revenue is used. MER and the Meta-vs-store check are skipped and every number is Meta's claim. |
| **What the owner's revenue report counts (the source of truth for revenue)** | `connections.yaml` |  | data-analyst, record-keeper | runs with less: Revenue is taken from the owner's report as is; the report says the basis is not stated. |
| **Sales, festivals, launches, stockouts and tracking outages, with dates and discount depth** | `inputs/sales_calendar.csv` |  | data-analyst, creative-intel, decision-planner | default: The sync drafts the calendar from sale-named campaigns, discounts and order spikes; until the owner confirms rows, sale tags are marked draft. |
| **How data comes in (Meta connector or token; store export, Shopify or WooCommerce; costs file or sheet)** | `connections.yaml` |  | record-keeper | default: Defaults to the Meta connector and a CSV drop folder; see agents/d2c-meta-media-buyer/CONNECT_DATA.md. |
| **Monthly sales and items by product category** | `inputs/sales_by_category_monthly.csv` |  | data-analyst | runs with less: One average margin is used for every month. |
| **Product cost (COGS)** |  |  | data-analyst, decision-planner, account-auditor | uses a lower tier: Falls back one tier at a time. With no costs at all the agent runs on ROAS and MER only and says so on every number. |
| **Per-order costs (shipping, packaging, gateway fee, tax in price) and the losses after the sale, each with its own switch** | `inputs/cost_assumptions.csv` |  | data-analyst | default: Industry defaults are used and every gross profit figure says "default costs". |
| **Shipping status per order (optional; where orders fail after the sale)** | `inputs/shipments.csv` |  | data-analyst | runs with less: The Shipping screen shows how to connect it; profit uses the account RTO rate and no location change is proposed. |
| **Order lines with a hashed customer id (one row per item sold)** | `inputs/order_lines.csv` |  | data-analyst, decision-planner, creative-intel | simulate_for_demo: Without real order lines the LTV and sequence reports run on SIMULATED orders built from store aggregates. They show what the report will look like, not facts about the brand. No ticket may use them. |
| **Targets and guardrails (target ROAS or CPA, max daily spend, autonomy level)** | `brand_brain.json` |  | decision-planner, deployer, account-auditor | the run stops and asks |
| **The owner's own buying rules** | `knowledge/founder_rules.jsonl` |  | decision-planner, account-auditor | runs with less: Only library cards and rules.md are used. |
| **The owner's own monthly tracker (new vs repeat customers, Google and Meta spend, attributed vs total sales, CAC, targets, sale calendar)** | `inputs/business_tracker/monthly_tracker.csv` (optional: `inputs/business_tracker/targets_2026.csv`, `inputs/business_tracker/sales_calendar.csv`) |  | data-analyst, decision-planner, signal-qa, record-keeper | runs with less: MER uses Meta spend only (Google and other channels unseen); no plan-vs-actual; LTV simulation guesses the repeat share. |
| **Ad video and image files** | `creative_library/media/assets/` | meta-ads MCP (video and image URLs) | creative-intel | runs with less: Creative DNA uses copy, format and metrics only, without frame or transcript analysis. |

## How to ask for each one

### Meta campaigns, ad sets, ads and creatives
- **Ask:** Connect the Meta ad account (read access is enough).
- **Why:** Every audit and recommendation starts from the account itself.
- **How:** Add the Meta Ads connector and name the ad account, or export Ads Manager with campaign, ad set and ad rows.

### Monthly Meta results by campaign, ad set and ad
- **Ask:** Connect the Meta ad account so I can read results back to the first month of spend.
- **Why:** Retro-attribution and the history review compare every month and campaign.
- **How:** Meta Ads connector, or an Ads Manager export by month with spend, purchases and purchase value.

### Monthly store sales, orders, items, returns and refunds (all channels, not just Meta)
- **Ask:** Can you share monthly store totals (sales, orders, items, returns, refunds) since you started Meta ads?
- **Why:** Meta only sees part of your orders. Real store totals give MER and show how much of Meta's claim is real.
- **How:** {'shopify': 'Analytics > Reports > Sales over time, by month; Returns report for refunds.', 'woocommerce': 'WooCommerce > Reports > Orders, grouped by month.', 'custom': "SELECT date_trunc('month', created_at) AS month, sum(total) AS sales, count(*) AS orders FROM orders WHERE status IN (<paid statuses>) GROUP BY 1", 'metabase': 'Run the sales and orders cards for each month and export.'}

### What the owner's revenue report counts (the source of truth for revenue)
- **Ask:** Which report do you treat as the truth for revenue, and does it count sales before or after GST, returns and cancellations? Which date does it use for an order (placed, paid, shipped)?
- **Why:** Two reports of the same store rarely agree month by month. Knowing which one you trust, and what it counts, stops the agent arguing with your own numbers.
- **How:** {'any': 'Name the report (e.g. "Metabase dashboard 6, monthly sales") and answer in plain words; it goes into connections.yaml as store.revenue_basis.'}

### Sales, festivals, launches, stockouts and tracking outages, with dates and discount depth
- **Ask:** Here is the sales calendar I drafted from your campaigns and orders. For each row, is it right? Was there a discount, and how deep? Did you add anything else, like a free gift above an order value, free shipping or a bundle? Did I miss any sale, launch, stockout or tracking problem?
- **Why:** An ad that sold well during a sale is not proof it sells at full price. The agent will not relaunch a sale winner as an everyday ad, but only if it knows when your sales were.
- **How:** {'any': 'Confirm, fix or reject each row in inputs/sales_calendar.csv (status confirmed or rejected), five at a time. Put gifts and thresholds in notes. Event names the drafter does not know (your own sale names) go in inputs/calendar_rules.yaml.'}

### How data comes in (Meta connector or token; store export, Shopify or WooCommerce; costs file or sheet)
- **Ask:** Should I read your Meta account through the Meta Ads connector in your AI, or through a read-only token you create? And where do your store orders live (Shopify, WooCommerce, another platform, or exports you can drop in a folder)?
- **Why:** The connector needs no setup but only works while your AI is open; a token lets the sync run every morning on its own.
- **How:** {'any': 'See agents/d2c-meta-media-buyer/CONNECT_DATA.md for both routes, step by step.'}

### Monthly sales and items by product category
- **Ask:** Can you share monthly sales by product category?
- **Why:** Margins differ by category, so the product mix decides real profit.
- **How:** {'shopify': 'Analytics > Reports > Sales by product type, by month.', 'custom': 'SELECT month, product_type, sum(line_total), sum(qty) FROM order_items ... GROUP BY 1,2'}

### Product cost (COGS)
- **Ask:** What does each product cost you? A Google Sheet with SKU and unit cost is best; average margin by category is enough to start.
- **Why:** ROAS can look great while you lose money on low-margin products. Cost turns ROAS into gross profit per rupee of ads (POAS).
- **How:** {'sheet': 'Make a Google Sheet with columns sku, unit_cogs, valid_from and share it (view access).', 'shopify': 'Products > each variant > Cost per item, then export products CSV.', 'custom': 'SELECT sku, cost_price FROM products  -- some stores keep cost on the order line, e.g. order_items.cost_price_cents', 'quick_start': 'Tell me rough margins by category, e.g. bracelets 30%, earrings 20%.'}

### Per-order costs (shipping, packaging, gateway fee, tax in price) and the losses after the sale, each with its own switch
- **Ask:** What do you pay per order for shipping, packaging and the payment gateway? Do you take cash on delivery, and how many COD orders come back? In the US, how many card orders are charged back?
- **Why:** These come off every order before profit; on a ₹20,000 order they can be ₹1,000 or more.
- **How:** Your courier invoice, packaging supplier and gateway settlement report each give one number.

### Shipping status per order (optional; where orders fail after the sale)
- **Ask:** Do you have a shipping or courier report (Shiprocket, Delhivery, ShipStation, AfterShip, Shopify fulfillments) with each order's delivery status?
- **Why:** It shows where orders come back or get charged back, so ads stop paying for areas that never pay you.
- **How:** {'shiprocket': "Reports > Shipments, last 60 days or more (or an API user's email and password in .env as SHIPROCKET_EMAIL, SHIPROCKET_PASSWORD).", 'delhivery': 'The shipment status report (or DELHIVERY_API_TOKEN in .env).', 'shipstation': 'Shipments export (or SHIPSTATION_API_KEY and SHIPSTATION_API_SECRET in .env).', 'aftership': 'Shipments export (or AFTERSHIP_API_KEY in .env).', 'store': "The store's orders with shipping state, city, pincode or ZIP and fulfillment status (Shopify fulfillments, Metabase)."}

### Order lines with a hashed customer id (one row per item sold)
- **Ask:** Can you export every order line since you started ads, with a hashed customer id?
- **Why:** It shows which first product brings customers back, what they buy next and how long it takes, and which campaigns really made profit (through UTMs).
- **How:** {'shopify': 'Orders > Export > All orders (CSV for Excel). I hash emails before anything else reads them.', 'woocommerce': 'WooCommerce > Orders > Export (or the Order Export plugin) with line items and UTM meta.', 'custom': "SELECT o.id AS order_id, oi.id AS line_id, sha256(lower(o.email)) AS customer_id,\n       o.created_at AS order_ts, oi.sku, oi.name AS product_name, oi.product_group, oi.product_type,\n       oi.quantity, oi.selling_price AS price, oi.discount, t.payment_mode, o.status,\n       (r.id IS NOT NULL) AS returned, r.refund_amount AS refund,\n       o.utm_source, o.utm_medium, o.utm_campaign, o.utm_content\nFROM orders o JOIN order_items oi ON oi.order_id = o.id\nLEFT JOIN transactions t ON t.order_id = o.id\nLEFT JOIN return_orders r ON r.order_item_id = oi.id\nWHERE o.created_at >= '<first ad month>'\n"}

### Targets and guardrails (target ROAS or CPA, max daily spend, autonomy level)
- **Ask:** What is the most you will spend on Meta in a day, and what return do you need (ROAS, or profit per order)?
- **Why:** Kill, scale and budget tickets are checked against these numbers in code.
- **How:** 

### The owner's own buying rules
- **Ask:** Any rules you always follow on Meta? (e.g. "never run interest targeting", "launch on Maximise Purchases")
- **Why:** Your rules outrank every other source.
- **How:** 

### The owner's own monthly tracker (new vs repeat customers, Google and Meta spend, attributed vs total sales, CAC, targets, sale calendar)
- **Ask:** Do you keep a monthly sheet of ad spend by channel, new vs repeat customers and sales targets? Please share it as it is.
- **Why:** It gives true MER across Google and Meta, real CAC, how many buyers come back, and the targets I should plan against.
- **How:** Share the Google Sheet or Excel file; I map the columns myself.

## Templates

Blank CSVs with the exact columns are in `clients/<brand>/inputs/_templates/` after `python -m core.pack init <brand>`, and in `agents/<agent>/templates/`.

## Product costs (COGS)

Until you add `inputs/sku_cogs.csv`, profit uses your category margins (`inputs/category_margins.csv`). Add the SKU sheet and rerun the weekly job: every profit number, ticket and the report update on their own.
