# profit-capi-worker

**Optional add-on.** The agent works fully without it. Switch it on only when a brand wants Meta to optimise for profit and has made a Conversions API token. On Shopify it needs no developer; on other stores a developer (theirs, or ours) points the order system at it.

Sends the gross profit of every confirmed order to the brand's Meta dataset, so Meta can learn which buyers make
money rather than which buyers spend most. The store's own `Purchase` event is never touched (rules.md R14).

| Event | When | Value |
|---|---|---|
| `AIB_GrossProfit` | every confirmed order | gross profit of the order, never below 0 |
| `AIB_GrossProfit_NewCustomer` | the customer's first order only | the same |

Each event's `custom_data` also carries the real gross profit (it can be negative), the revenue, the margin tier, the item
count and the SKUs. Event ids are fixed per order: `aib_gp_<order_id>` and `aib_gpnc_<order_id>`.

## How the profit is worked out

Same formula as the agent's reports (`core/capi/__init__.py`, kept equal by shared test fixtures):

```
line net        = what the customer paid for the line / (1 + tax included in prices)
line profit     = line net - SKU cost x quantity             (POAS_EXACT)
               or line net x category margin                 (POAS_ESTIMATED: no SKU cost, the title gives the category)
order profit    = sum of line profits
                + shipping the customer paid (net of tax)
                - shipping and packaging cost
                - payment gateway fee        (prepaid orders)
                - expected undelivered-COD cost   (COD orders: RTO rate x RTO cost)
                - expected returns           (the brand's refunds / confirmed sales, last 12 months, x (order profit + pickup cost))
```

- If a line has no SKU cost and no margin, the brand has no cost data for it (`ROAS_MER_FALLBACK`). Nothing is sent, and the order is logged as skipped.
- SKU costs follow the brand's cost index (gold, silver, cotton...) to the latest week when it has one.
- Re-export the config weekly.

## Which orders count

- Only confirmed orders. Pending, cancelled and failed orders send nothing.
- Shopify sends `orders/paid` once payment is captured. Cash-on-delivery orders count when the store marks them paid or confirmed.
- Meta accepts website events only up to 7 days old. Older orders are skipped, never backdated.
- Phone, WhatsApp and in-store orders count only if the brand switches them on (`action_sources` in the config). They are sent
  with `action_source` `phone_call`, `business_messaging` or `physical_store`, so Meta knows they did not happen on the website.

## Endpoints

| Path | For |
|---|---|
| `POST /webhooks/shopify/orders-paid` | Shopify `orders/paid` webhook, checked with `X-Shopify-Hmac-Sha256` |
| `POST /webhooks/orders` | any other store, order desk or call-centre tool: the normalised order JSON (shape in `src/adapters.js`), signed with `X-AIB-Signature` = hex HMAC-SHA256 of the body using `AIB_WEBHOOK_SECRET` |
| `GET /health` | mode, config age, enabled channels (no secrets, no customer data) |

## Safety

- **`DRY_RUN` is on by default.** Events are built and returned in the response. Nothing is sent, and nothing is marked as sent.
- **Test mode:** with `META_TEST_EVENT_CODE` set, events appear only in Events Manager → Test events.
- **Replays:** a webhook delivered three times sends one event set. The worker remembers sent orders in KV for 30 days. If two copies arrive in the same instant, Meta still keeps one, because the event id is the same.
- **Errors:** a Meta error returns 502, so the store retries. The order is only marked sent after Meta accepts it.
- **Customer data:** email, phone, name, city, state, postcode, country and customer id are normalised and SHA-256 hashed before they leave the worker. IP address, browser, `fbp` and `fbc` are sent as Meta asks, unhashed. Nothing about the customer is stored.

## Set up (about 20 minutes, one worker per brand)

1. Build the cost config from the brand's files:
   `python -m core.capi config clients/<brand>` writes `clients/<brand>/capi/worker_config.json`.
   Check it with `python -m core.capi dry-run clients/<brand> --days 30`. This prices the last 30 days of confirmed orders,
   shows the margin tiers and the gross profit share, and sends nothing.
2. Create the KV store and paste its id into `wrangler.toml`:
   `npx wrangler kv namespace create AIB`
3. Upload the config (and again every week):
   `npx wrangler kv key put --binding AIB worker_config --path ../../clients/<brand>/capi/worker_config.json`
4. Add the secrets:
   `npx wrangler secret put META_ACCESS_TOKEN`, plus `SHOPIFY_WEBHOOK_SECRET` or `AIB_WEBHOOK_SECRET`.
   - The token is a Conversions API token for the dataset, made in Events Manager → Settings.
   - The token stays in Cloudflare. It never goes in this folder.
5. Set `META_DATASET_ID` in `wrangler.toml`, then deploy with `npx wrangler deploy`.
6. Point the store at it:
   - **Shopify:** Settings → Notifications → Webhooks → Order payment → the worker URL + `/webhooks/shopify/orders-paid`.
   - **Other stores:** have the order system POST confirmed orders to `/webhooks/orders`.
7. **Test, with the owner's yes:**
   - set `META_TEST_EVENT_CODE` from Events Manager → Test events;
   - set `DRY_RUN = "false"` and deploy;
   - place a test order. Events Manager should show one `AIB_GrossProfit` (and `_NewCustomer` for a new buyer), with the event id `aib_gp_<order id>`;
   - send the same webhook again. Nothing new should appear.
8. **Go live, with the owner's yes:** clear `META_TEST_EVENT_CODE` and deploy.
   - After about a week of events, the agent can propose a test campaign optimised for `AIB_GrossProfit` value. That is Phase 7, approved ticket by ticket.

## Tests

```
npm test                      # worker: parity with Python, replays, dry run, signatures, Shopify mapping, Meta errors
pytest core/test/test_capi.py # Python side, and runs the worker tests too
```
