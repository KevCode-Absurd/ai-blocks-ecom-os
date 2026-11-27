// The worker end to end with a fake KV and a fake Meta: signatures, dry run, replays, errors.
import { test } from "node:test";
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import worker, { handleOrder } from "../src/index.js";
import { fromShopify } from "../src/adapters.js";

const F = new URL("./fixtures/", import.meta.url);
const cfgRaw = readFileSync(new URL("config.json", F), "utf8");
const orders = JSON.parse(readFileSync(new URL("orders.json", F)));

function kv() {
  const m = new Map([["worker_config", cfgRaw]]);
  return { get: async (k) => m.get(k) ?? null, put: async (k, v) => void m.set(k, v), m };
}
function env(extra = {}) {
  return { AIB: kv(), DRY_RUN: "false", META_ACCESS_TOKEN: "test-token", META_DATASET_ID: "123", AIB_WEBHOOK_SECRET: "s3cret",
    SHOPIFY_WEBHOOK_SECRET: "shp", ...extra };
}
function fakeMeta(status = 200) {
  const calls = [];
  const fn = async (url, init) => {
    const body = JSON.parse(init.body);
    calls.push({ url, body });
    const out = status === 200 ? { events_received: body.data.length } : { error: { message: "bad" } };
    return new Response(JSON.stringify(out), { status });
  };
  return { fn, calls };
}
const fresh = (o) => ({ ...o, created_at: new Date(Date.now() - 3600e3).toISOString() });

test("a webhook delivered three times sends one event set", async () => {
  const e = env();
  const meta = fakeMeta();
  const o = fresh(orders[0]);
  const res = [];
  for (let i = 0; i < 3; i++) res.push(await (await handleOrder(o, e, { fetchFn: meta.fn })).json());
  assert.equal(meta.calls.length, 1);
  assert.equal(res[0].sent, true);
  assert.deepEqual(res[0].events, ["AIB_GrossProfit", "AIB_GrossProfit_NewCustomer"]);
  assert.equal(res[1].duplicate, true);
  assert.equal(res[2].duplicate, true);
  assert.equal(meta.calls[0].body.data[0].event_id, "aib_gp_1001");
  assert.match(meta.calls[0].url, /graph\.facebook\.com\/v25\.0\/123\/events$/);
});

test("dry run is the default: nothing sent, nothing marked sent", async () => {
  const e = env({ DRY_RUN: undefined });
  const meta = fakeMeta();
  const r = await (await handleOrder(fresh(orders[0]), e, { fetchFn: meta.fn })).json();
  assert.equal(r.dry_run, true);
  assert.equal(meta.calls.length, 0);
  assert.equal(e.AIB.m.has("sent:1001"), false);
  assert.equal(r.payload[0].event_name, "AIB_GrossProfit");
});

test("test event code goes to Meta when set", async () => {
  const meta = fakeMeta();
  await handleOrder(fresh(orders[0]), env({ META_TEST_EVENT_CODE: "TEST123" }), { fetchFn: meta.fn });
  assert.equal(meta.calls[0].body.test_event_code, "TEST123");
});

test("Meta error: 502 so the store retries, and the order is not marked sent", async () => {
  const e = env();
  const r = await handleOrder(fresh(orders[0]), e, { fetchFn: fakeMeta(400).fn });
  assert.equal(r.status, 502);
  assert.equal(e.AIB.m.has("sent:1001"), false);
});

test("no cost data: 200, skipped, nothing sent", async () => {
  const e = env();
  const meta = fakeMeta();
  e.AIB.m.set("worker_config", JSON.stringify({ ...JSON.parse(cfgRaw), category_margins: [], default_margin: null }));
  const r = await handleOrder(fresh(orders[2]), e, { fetchFn: meta.fn });
  assert.equal(r.status, 200);
  assert.equal((await r.json()).skipped, "no_cost_data");
  assert.equal(meta.calls.length, 0);
});

test("generic orders: bad signature refused, good one accepted", async () => {
  const body = JSON.stringify(fresh(orders[1]));
  const good = createHmac("sha256", "s3cret").update(body).digest("hex");
  const bad = await worker.fetch(new Request("https://w/webhooks/orders", { method: "POST", body, headers: { "x-aib-signature": "00" } }), env());
  assert.equal(bad.status, 401);
  const ok = await worker.fetch(new Request("https://w/webhooks/orders", { method: "POST", body, headers: { "x-aib-signature": good } }),
    env({ DRY_RUN: "true" }));
  assert.equal(ok.status, 200);
  assert.equal((await ok.json()).dry_run, true);
});

test("Shopify orders/paid: HMAC checked, order normalised", async () => {
  const shop = {
    id: 5550001, processed_at: new Date(Date.now() - 600e3).toISOString(), currency: "INR", taxes_included: true,
    email: "x@example.com", payment_gateway_names: ["Cash on Delivery (COD)"], browser_ip: "198.51.100.1",
    client_details: { user_agent: "UA" }, note_attributes: [{ name: "_fbp", value: "fb.1.2.3" }],
    customer: { id: 77, orders_count: 1, first_name: "R" },
    billing_address: { city: "Pune", province_code: "MH", zip: "411001", country_code: "IN", phone: "9876543210" },
    shipping_lines: [{ price: "100.00", discounted_price: "0.00" }],
    line_items: [{ sku: "RING-1", title: "Ring", quantity: 1, price: "26000.00", discount_allocations: [{ amount: "250.00" }] }],
  };
  const n = fromShopify(shop);
  assert.equal(n.payment, "cod");
  assert.equal(n.lines[0].price, 25750);
  assert.equal(n.shipping_charged, 0);
  assert.equal(n.customer_order_index, 1);
  assert.equal(n.client.fbp, "fb.1.2.3");
  const body = JSON.stringify(shop);
  const sig = createHmac("sha256", "shp").update(body).digest("base64");
  const r = await worker.fetch(new Request("https://w/webhooks/shopify/orders-paid", { method: "POST", body,
    headers: { "x-shopify-hmac-sha256": sig } }), env({ DRY_RUN: "true" }));
  assert.equal(r.status, 200);
  assert.deepEqual((await r.json()).events, ["AIB_GrossProfit", "AIB_GrossProfit_NewCustomer"]);
  const bad = await worker.fetch(new Request("https://w/webhooks/shopify/orders-paid", { method: "POST", body,
    headers: { "x-shopify-hmac-sha256": "AAAA" } }), env());
  assert.equal(bad.status, 401);
});

test("health shows mode and config age, no secrets", async () => {
  const r = await (await worker.fetch(new Request("https://w/health"), env({ META_TEST_EVENT_CODE: "T1" }))).json();
  assert.equal(r.ok, true);
  assert.equal(r.dry_run, false);
  assert.equal(r.test_mode, true);
  assert.ok(!JSON.stringify(r).includes("test-token"));
});
