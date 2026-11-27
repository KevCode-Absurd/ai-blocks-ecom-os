# 10 Channels, tracking and data systems

Last updated: <YYYY-MM-DD>. Read-only facts only. Never paste tokens, keys or passwords: name the env var or connection instead. Tags and source codes: see 00_INDEX.md.

## Meta account

| Item | Value | Status | Source |
|---|---|---|---|
| Ad account (name, id, currency, time zone) | | | |
| Business, page, Instagram account (linked?) | | | |
| First spend date | | | |
| Spend level and weekly purchases | | | |
| Attribution setting | | | |
| Structure and naming | | | |
| Catalogue (products, sets, blocked items) | | | |

## Pixel and Conversions API

| Item | Value | Status | Source |
|---|---|---|---|
| Dataset / pixel id | | | |
| Browser and server events firing? | | | |
| CAPI route (direct, Gateway, partner app) | | | |
| Deduplication (event_id) | | | |
| Event match quality per event | | | |
| Purchase events vs real orders (last 28 days) | | | |
| Custom conversions | | | |

## Other channels

| Channel | What we know | Status | Source |
|---|---|---|---|
| Google Ads | | | |
| Email / SMS / WhatsApp | | | |
| Instagram organic | | | |
| Marketplaces | | | |
| Physical stores / events | | | |
| Agencies or creators | | | |

## Data systems

| System | What it holds | Access | Trust |
|---|---|---|---|

## What is trusted

- Trust: <list>
- Use with care: <list>
- Do not trust: <list>

## When this is empty, ask the owner

1. Can you give read access to the Meta ad account and the pixel/dataset?
2. Is Conversions API set up? Who set it up, and which order statuses send Purchase?
3. Where do orders live, and can we get read-only access or a monthly export?
4. Which number does finance use for monthly sales?
5. Do orders store UTM parameters?

## Where to find it

- **Meta:** Events Manager (dataset, EMQ, event sources, dedup, test events); Ads Manager > account settings (attribution); Commerce Manager (catalogue diagnostics); the Meta Ads API read tools.
- **Shopify:** the Facebook & Instagram app (data sharing level: Maximum = CAPI); Settings > Customer events; order `landing_site` and `referring_site`; Shopify Analytics vs GA4.
- **WooCommerce:** the Meta for WooCommerce plugin (CAPI toggle); UTM fields in order meta (for example `_wc_order_attribution_utm_source`); GA4 plugin.
- **Custom SQL:**
  ```sql
  SELECT status, COUNT(*) FROM orders WHERE created_at >= now() - interval '28 days' GROUP BY 1;  -- compare with Meta Purchase events
  SELECT utm_source, utm_campaign, COUNT(*), SUM(total) FROM orders WHERE status IN (<paid>) GROUP BY 1, 2;
  ```
