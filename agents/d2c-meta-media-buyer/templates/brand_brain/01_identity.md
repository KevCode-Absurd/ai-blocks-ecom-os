# 01 Identity

Last updated: <YYYY-MM-DD>. Tags and source codes: see 00_INDEX.md.

## In one paragraph

<Who the brand is, what it sells, to whom, where, since when. Three to five plain sentences.>

## Facts

| Fact | Value | Status | Source |
|---|---|---|---|
| Name | | | |
| Website / store domain | | | |
| Physical stores | <none / count and cities> | | |
| Founder(s) | <as named publicly> | | |
| Years in business | <start year; note every version seen> | | |
| Category | <what is sold; materials or ingredients> | | |
| Price tier | <entry / mid / premium; typical price range; AOV> | | |
| Store platform | <Shopify / WooCommerce / custom (stack)> | | |
| Data systems | <admin, BI tool, warehouse, GA4> | | |
| Currency and time zone | | | |
| Main markets | <countries, top regions by ad spend> | | |
| International shipping | <yes/no, terms> | | |
| Sales channels | <site, stores, marketplaces, WhatsApp, events> | | |

## Positioning in the brand's own words

- "<exact line>" [observed] <source>

## What makes it different

1. <difference> [status] <source>

## Not known yet

- <item> [missing]

## When this is empty, ask the owner

1. In one sentence, what do you sell and who buys it?
2. When did the business start, and what number of years should ads use?
3. Why do customers pick you over the big names in your category?
4. Where do you sell besides the website (stores, marketplaces, events)?
5. Which countries or regions matter most?

## Where to find it

- **Any platform:** the site's home, about, FAQ and policy pages; the Meta page "About" tab; past ad copy.
- **Shopify:** Settings > Store details (name, currency, time zone); Settings > Markets (countries); Online Store > Pages (about, policies).
- **WooCommerce:** WooCommerce > Settings > General (address, currency); Pages (about); Settings > Shipping zones (markets).
- **Custom SQL:** `SELECT country, COUNT(*) FROM orders GROUP BY 1;` for markets; `SELECT MIN(created_at) FROM orders;` for the first online order.
