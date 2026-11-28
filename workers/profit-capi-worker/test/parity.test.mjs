// Same fixtures, same answers as core/capi/__init__.py (expected.json is written by core/test/test_capi.py --regen).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { buildEvents } from "../src/events.js";

const F = new URL("./fixtures/", import.meta.url);
const cfg = JSON.parse(readFileSync(new URL("config.json", F)));
const orders = JSON.parse(readFileSync(new URL("orders.json", F)));
const { now, results } = JSON.parse(readFileSync(new URL("expected.json", F)));
const plain = (x) => JSON.parse(JSON.stringify(x));

for (const o of orders) {
  test(`order ${o.order_id} matches Python`, async () => {
    assert.deepEqual(plain(await buildEvents(o, cfg, now)), results[o.order_id]);
  });
}

test("no cost and no margin: no event, skipped cleanly (tier 3)", async () => {
  const bare = { ...cfg, category_margins: [], default_margin: null };
  const r = plain(await buildEvents(orders[2], bare, now));
  assert.deepEqual(r, results["1003_no_margins"]);
  assert.equal(r.skipped, "no_cost_data");
});

test("never a Purchase event; event ids are fixed per order", async () => {
  for (const o of orders) {
    const r = await buildEvents(o, cfg, now);
    for (const e of r.events) {
      assert.notEqual(e.event_name, "Purchase");
      assert.match(e.event_id, new RegExp(`^aib_gp(nc)?_${o.order_id}$`));
    }
  }
});

test("customer data is hashed; ip, user agent, fbp and fbc are not", async () => {
  const r = await buildEvents(orders[0], cfg, now);
  const u = r.events[0].user_data;
  for (const k of ["em", "ph", "fn", "ln", "ct", "st", "zp", "country", "external_id"]) assert.match(u[k][0], /^[0-9a-f]{64}$/);
  assert.equal(u.client_ip_address, "203.0.113.5");
  assert.ok(!JSON.stringify(u).toLowerCase().includes("asha"));
});

// Post-purchase losses and region-aware RTO (core/test/test_post_purchase.py asserts the same numbers in Python).
test("losses after the sale and the region RTO rate match the Python numbers", async () => {
  const { orderProfit } = await import("../src/profit.js");
  const c = { ...cfg, rto_by_region: { len: 3, rates: { "600": 0.41 } }, chargeback_rate: 0.006, chargeback_fee: 15,
    chargeback_goods_lost: true, refund_no_return_rate: 0.005 };
  const cod = plain(orderProfit({ ...orders[1], customer: { zip: "600 042" } }, c));
  assert.equal(cod.rto_basis, "region 600");
  assert.equal(cod.expected_rto, Math.round(0.41 * c.rto_cost * 100) / 100);
  const pre = plain(orderProfit(orders[0], c));
  assert.equal(pre.expected_chargeback, 150.09);    // 0.6% x (15 fee + 25,000 net sale)
  assert.equal(pre.expected_refund_kept, 125);       // 0.5% x 25,000
  const off = plain(orderProfit(orders[0], { ...cfg, chargeback_rate: 0, refund_no_return_rate: 0 }));
  assert.equal(off.expected_chargeback, undefined);
});
