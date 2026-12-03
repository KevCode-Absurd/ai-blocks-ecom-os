# Profit to Meta

This guide is for the owner. Profit to Meta is part of the Meta ads area of AI Blocks D2C OS. This guide explains what it does, how to set it up, how to check it, and how to use it in your ads without hurting them.

It is **off** until you turn it on. Nothing is sent to Meta before that.

## What it is

When someone buys from your store, your Meta pixel sends a `Purchase` event. That event tells Meta how much the order was worth in sales.

Profit to Meta sends a second, separate event for each paid order. It tells Meta how much **profit** the order made. The event is called `AIB_GrossProfit`. A customer's first order also sends `AIB_GrossProfit_NewCustomer`.

Your `Purchase` event is never changed, replaced or turned off.

## Why profit beats revenue

Meta finds more people like the buyers you tell it about. If you only tell it about sales, it hunts for big baskets. But a big basket is not always a good order.

- A heavy product with thin margins can sell for a lot and make almost nothing.
- A cash on delivery order may come back undelivered, so you pay shipping twice.
- A product that gets returned often looks good on the day and loses money later.

When Meta sees profit instead, it can learn which buyers actually make you money. Over time, that can mean more profit for the same ad spend.

## What is sent for each order

The value of each event is the order's gross profit:

| Step | What it means |
|---|---|
| Price paid | What the customer paid |
| minus tax | The tax included in your prices |
| minus product cost | Your cost for each item, or your category margin when an item has no exact cost |
| minus shipping and packing | Your cost to send the order |
| minus payment fee | The gateway fee on prepaid orders |
| minus expected losses | Only the losses you switched on in Costs: failed COD orders, returns, chargebacks, refunds where the item is kept |

If an order loses money, the value sent is 0. The real figure is kept beside it, so reports stay honest.

If an item has no cost and no margin, the order is not sent at all. You can see these on the screen.

The event also carries the order id, the revenue, the number of items, the product codes and the margin tier (exact cost or estimated cost).

## What is never sent

- No raw personal data. Email and phone are cleaned up and turned into a SHA-256 hash first. A hash is a one-way scramble. Meta can match it to its own users, but nobody can turn it back into the email.
- Only what your store gives. If the order export has no email or phone, none is sent.
- No names, addresses or card details in plain text.
- Nothing about your customers is stored in the sent log. It keeps only the event id, order id, value and tier.
- Your token is never written to a log or shown on screen.

## Two ways to set it up

Pick one. The console screen is **Profit to Meta**. It has the steps and ticks them off as you go.

### Way 1: from this computer (batch)

This needs nothing new. The always-on agent sends new paid orders on each tick, about every 5 minutes.

1. In Meta Events Manager, open your dataset (your pixel). Copy its id.
2. In the same place, go to Settings, then Conversions API, and make an access token.
3. Open the brand's `.env` file and add two lines: `META_DATASET_ID=` your id, and `META_CAPI_TOKEN=` your token.
4. On the Profit to Meta screen, press **Run the dry run**. It prices the last 7 days of orders and sends nothing.
5. Press **Send a test event** (see below).
6. Turn the switch on.

Good to know: a store export has no browser details, so these events are marked with the action source "other". They match on hashed email, phone or customer id. Meta only takes events up to 7 days old, so keep the nightly data sync running.

### Way 2: the Cloudflare worker (live webhooks)

This sends each order the moment it is paid. It also carries browser details, so Meta matches more buyers. Cloudflare's free plan is enough for most stores. You need about 20 minutes, or a developer.

1. Build the cost file: `python -m core.capi config clients/<brand>`. Do this again every week.
2. Make a free Cloudflare account. Follow `workers/profit-capi-worker/README.md` to make the storage, upload the cost file, add the token as a secret and deploy.
3. Point your store at the worker:
   - Shopify: Settings, Notifications, Webhooks, Order payment. Use the worker address plus `/webhooks/shopify/orders-paid`.
   - WooCommerce or other stores: send paid orders to `/webhooks/orders` (a developer can do this).
4. Test with the test code set (see below). Then set `DRY_RUN` to `"false"` and deploy.
5. On the Profit to Meta screen, choose **Cloudflare worker** and turn the switch on. That records your yes.

## How to check it in Events Manager

**Test events first.** In Events Manager, open your dataset and go to **Test events**. Copy the test code you see there (it looks like `TEST12345`). Paste it on the screen and press **Send a test event**. Within a minute you should see one `AIB_GrossProfit` event in the Test events tab. Test events never count as real ones.

**Then, once it is on:**

- Overview shows `AIB_GrossProfit` beside `Purchase`. The counts should be close, a bit lower, because orders that are not paid yet or have no cost are left out.
- Open the event and look at **event match quality**. Six or more out of ten is good. Low match quality means Meta cannot tie many events to people. The worker route usually scores higher.
- The sent log on the screen lists every event Meta accepted. Errors show there too.

## How to use it in campaigns, safely

Go slow. Changing what a campaign optimises for resets its learning.

1. **Report on it first.** In Events Manager, make a custom conversion on `AIB_GrossProfit`. Add it as a column in Ads Manager. For two weeks, compare profit per campaign with what ROAS was telling you.
2. **Then run a test.** Start a new campaign, or a copy of one, that optimises for the custom conversion with value optimisation (highest value). Give it its own budget. It needs roughly 50 conversions a week to learn.
3. **Switch only when it wins.** If the test makes more profit after ads than your Purchase campaign for 2 to 3 weeks, move budget over in steps.
4. **Never switch a scaling campaign mid-flight.** A new optimisation event restarts learning. Expect about a week of shaky results and higher costs. Do it at a quiet time, never during a sale.

The agent never makes these changes by itself. Any change in Meta is a proposal that waits for your yes.

## How to turn it off

Turn the switch off on the Profit to Meta screen. Nothing more is sent from that moment. Events already sent stay in Meta.

If you use the worker, also set `DRY_RUN` back to `"true"` in `wrangler.toml` and deploy, or remove the store webhook.

If a campaign already optimises for the profit event, switch it back to Purchase first. Otherwise it stops getting signals.

## What it costs

- The batch route: nothing. It runs on your computer with the agent.
- The worker route: Cloudflare's free plan covers 100,000 requests a day, far more than most stores need.
- Meta charges nothing for Conversions API events.
- The real cost is learning time: about a week of weaker results each time a campaign switches what it optimises for.

## The safety checks

The switch only turns on when all four pass:

1. The dataset id and token are in `.env`.
2. A dry run on the last 7 days passes: every order is priced, the tiers are shown, no value is negative or bigger than the sale, and most orders carry customer data Meta can match.
3. Only `AIB_GrossProfit` events are built. Your `Purchase` event is untouched.
4. A test event reached Meta's Test events tab.

Only the owner can turn it on. The screen logs who turned it on and when.
