// AIB profit worker: paid order in -> AIB_GrossProfit (+ _NewCustomer) to the brand's Meta dataset.
//
//   POST /webhooks/shopify/orders-paid   Shopify orders/paid webhook (X-Shopify-Hmac-Sha256)
//   POST /webhooks/orders                any store or order desk, normalised order JSON (X-AIB-Signature)
//   GET  /health                         config age, mode, enabled channels; no secrets, no customer data
//
// Safety: DRY_RUN defaults to "true" (events are built and returned, nothing is sent and nothing is marked sent);
// every event has a fixed event_id so Meta keeps one copy; a KV record stops a replayed webhook from sending again;
// the store's own Purchase event is never touched.
//
// Bindings (wrangler.toml): KV `AIB` (config under "worker_config", sent orders under "sent:<order_id>").
// Secrets: SHOPIFY_WEBHOOK_SECRET, AIB_WEBHOOK_SECRET, META_ACCESS_TOKEN. Vars: META_DATASET_ID, META_API_VERSION,
// DRY_RUN, META_TEST_EVENT_CODE (optional; sends to Events Manager's Test Events tab), SITE_URL.

import { buildEvents } from "./events.js";
import { fromGeneric, fromShopify, verifyAib, verifyShopify } from "./adapters.js";

const SENT_TTL = 60 * 60 * 24 * 30;
const STALE_DAYS = 14;
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

async function loadConfig(env) {
  const raw = (env.AIB && (await env.AIB.get("worker_config"))) || env.WORKER_CONFIG;
  return raw ? JSON.parse(raw) : null;
}

export async function sendToMeta(env, events, fetchFn = fetch) {
  const v = env.META_API_VERSION || "v25.0";
  const body = { data: events, access_token: env.META_ACCESS_TOKEN };
  if (env.META_TEST_EVENT_CODE) body.test_event_code = env.META_TEST_EVENT_CODE;
  const r = await fetchFn(`https://graph.facebook.com/${v}/${env.META_DATASET_ID}/events`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
  });
  const text = await r.text();
  let out;
  try { out = JSON.parse(text); } catch { out = { raw: text.slice(0, 500) }; }
  return { ok: r.ok, status: r.status, body: out };
}

export async function handleOrder(order, env, { fetchFn = fetch, now } = {}) {
  const cfg = await loadConfig(env);
  if (!cfg) return json({ error: "no worker_config in KV; run python -m core.capi config and upload it" }, 500);
  const key = `sent:${order.order_id}`;
  if (env.AIB && (await env.AIB.get(key))) return json({ order_id: order.order_id, duplicate: true });
  const r = await buildEvents(order, cfg, now);
  const summary = { order_id: order.order_id, gross_profit: r.profit.gross_profit, margin_tier: r.profit.margin_tier,
    events: r.events.map((e) => e.event_name), skipped: r.skipped };
  if (r.skipped) return json(summary);                         // 200: a retry would not change the answer
  if (String(env.DRY_RUN ?? "true") !== "false") return json({ ...summary, dry_run: true, payload: r.events });
  if (!env.META_ACCESS_TOKEN || !env.META_DATASET_ID) return json({ ...summary, error: "META_ACCESS_TOKEN or META_DATASET_ID missing" }, 500);
  const m = await sendToMeta(env, r.events, fetchFn);
  if (!m.ok) return json({ ...summary, meta_status: m.status, meta: m.body }, 502); // the store retries; event_id dedupes
  if (env.AIB) await env.AIB.put(key, JSON.stringify({ at: new Date().toISOString(), gp: r.profit.gross_profit }), { expirationTtl: SENT_TTL });
  return json({ ...summary, sent: true, events_received: m.body.events_received, test: !!env.META_TEST_EVENT_CODE });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/health") {
      const cfg = await loadConfig(env);
      const age = cfg ? Math.floor((Date.now() - Date.parse(cfg.built_at)) / 86400000) : null;
      return json({ ok: !!cfg, dry_run: String(env.DRY_RUN ?? "true") !== "false", test_mode: !!env.META_TEST_EVENT_CODE,
        config_built_at: cfg?.built_at, costs_priced_for: cfg?.costs_priced_for, config_age_days: age,
        config_stale: age !== null && age > STALE_DAYS, action_sources: cfg?.action_sources });
    }
    if (request.method !== "POST") return json({ error: "not found" }, 404);
    const raw = await request.text();
    let order;
    if (url.pathname === "/webhooks/shopify/orders-paid") {
      if (!(await verifyShopify(raw, request.headers.get("x-shopify-hmac-sha256"), env.SHOPIFY_WEBHOOK_SECRET))) return json({ error: "bad signature" }, 401);
      order = fromShopify(JSON.parse(raw), { siteUrl: env.SITE_URL });
    } else if (url.pathname === "/webhooks/orders") {
      if (!(await verifyAib(raw, request.headers.get("x-aib-signature"), env.AIB_WEBHOOK_SECRET))) return json({ error: "bad signature" }, 401);
      order = fromGeneric(JSON.parse(raw));
    } else {
      return json({ error: "not found" }, 404);
    }
    return handleOrder(order, env);
  },
};
