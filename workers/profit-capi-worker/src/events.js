// Customer data normalised and SHA-256 hashed the way Meta asks, and the two profit events built from one order.
// Mirrors core/capi/__init__.py (norm_user, user_data, build_events). Never builds a Purchase event (rules.md R14).

import { orderProfit } from "./profit.js";

export const EVENT_GP = "AIB_GrossProfit";
export const EVENT_GP_NEW = "AIB_GrossProfit_NewCustomer";
export const ACTION_SOURCES = ["website", "phone_call", "business_messaging", "physical_store", "system_generated"];
export const MAX_EVENT_AGE_DAYS = 7;

export async function sha256(s) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export function normUser(c, defaultCc = "") {
  const out = {};
  if (c.email) out.em = String(c.email).trim().toLowerCase();
  if (c.phone) {
    let d = String(c.phone).replace(/\D/g, "").replace(/^0+/, "");
    if (defaultCc && d.length <= 10) d = defaultCc + d;
    out.ph = d;
  }
  for (const [k, src] of [["fn", "first_name"], ["ln", "last_name"]]) {
    if (c[src]) out[k] = String(c[src]).trim().toLowerCase().replace(/[^\p{L}\p{N}_]/gu, "");
  }
  if (c.city) out.ct = String(c.city).toLowerCase().replace(/[^a-z]/g, "");
  if (c.state) out.st = String(c.state).toLowerCase().replace(/[^a-z]/g, "");
  if (c.zip) out.zp = String(c.zip).toLowerCase().replace(/\s/g, "");
  if (c.country) out.country = String(c.country).trim().toLowerCase().slice(0, 2);
  if (c.id) out.external_id = String(c.id).trim();
  return out;
}

export async function userData(order, defaultCc = "") {
  const u = {};
  for (const [k, v] of Object.entries(normUser(order.customer || {}, defaultCc))) {
    if (v) u[k] = [await sha256(v)];
  }
  const cl = order.client || {};
  for (const [k, src] of [["client_ip_address", "ip"], ["client_user_agent", "user_agent"], ["fbp", "fbp"], ["fbc", "fbc"]]) {
    if (cl[src]) u[k] = String(cl[src]); // Meta wants these unhashed
  }
  return u;
}

// {events, profit, skipped}. `now` in seconds.
export async function buildEvents(order, cfg, now = Date.now() / 1000) {
  const p = orderProfit(order, cfg);
  if (p.margin_tier === "ROAS_MER_FALLBACK") return { events: [], profit: p, skipped: "no_cost_data" };
  const t = Math.floor(Date.parse(order.created_at) / 1000);
  if (now - t > MAX_EVENT_AGE_DAYS * 86400) return { events: [], profit: p, skipped: "older_than_7_days" };
  const src = order.action_source || "website";
  if (!ACTION_SOURCES.includes(src) || !(cfg.action_sources || ["website"]).includes(src)) {
    return { events: [], profit: p, skipped: "source_not_enabled" };
  }
  const custom = {
    value: Math.max(p.gross_profit, 0), currency: order.currency || cfg.currency || "INR", order_id: p.order_id,
    gross_profit: p.gross_profit, revenue: p.revenue, margin_tier: p.margin_tier,
    num_items: Math.trunc(p.lines.reduce((a, ln) => a + ln.quantity, 0)),
    content_ids: p.lines.filter((ln) => ln.sku).map((ln) => ln.sku),
  };
  const base = { event_time: t, action_source: src, user_data: await userData(order, cfg.default_country_code || ""), custom_data: custom };
  if (src === "website" && order.source_url) base.event_source_url = order.source_url;
  const events = [{ event_name: EVENT_GP, event_id: `aib_gp_${p.order_id}`, ...base }];
  if (order.customer_order_index === 1) events.push({ event_name: EVENT_GP_NEW, event_id: `aib_gpnc_${p.order_id}`, ...base });
  return { events, profit: p, skipped: null };
}
