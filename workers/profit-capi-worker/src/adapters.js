// Webhook signatures and store payloads -> the normalised order that profit.js and events.js read.
//
// Normalised order:
//   { order_id, created_at (ISO with offset), currency?, payment: "cod" | "prepaid",
//     lines: [{ sku, title, quantity, price (what the customer paid for the line, tax included, after discounts) }],
//     shipping_charged?, customer: { email?, phone?, first_name?, last_name?, city?, state?, zip?, country?, id? },
//     client: { ip?, user_agent?, fbp?, fbc? }, source_url?, customer_order_index? (1 = first order),
//     action_source? ("website" default; "phone_call", "business_messaging", "physical_store" when the brand enables them) }

const enc = new TextEncoder();

async function hmac(secret, body) {
  const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(body)));
}

function same(a, b) { // constant-time compare
  if (a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a[i] ^ b[i];
  return d === 0;
}

const b64 = (u8) => btoa(String.fromCharCode(...u8));
const hex = (u8) => [...u8].map((b) => b.toString(16).padStart(2, "0")).join("");

// Shopify: X-Shopify-Hmac-Sha256 = base64(HMAC-SHA256(raw body, app secret))
export async function verifyShopify(rawBody, header, secret) {
  if (!secret || !header) return false;
  return same(enc.encode(b64(await hmac(secret, rawBody))), enc.encode(header.trim()));
}

// Any other store or a phone/WhatsApp order desk: X-AIB-Signature = hex(HMAC-SHA256(raw body, AIB_WEBHOOK_SECRET))
export async function verifyAib(rawBody, header, secret) {
  if (!secret || !header) return false;
  return same(enc.encode(hex(await hmac(secret, rawBody))), enc.encode(header.trim().toLowerCase()));
}

const COD = /cash.?on.?delivery|\bcod\b/i;
const num = (x) => Number(x || 0);

export function fromShopify(o, { siteUrl = "" } = {}) {
  const taxIncluded = o.taxes_included !== false;
  const lines = (o.line_items || []).map((li) => {
    const qty = num(li.quantity) || 1;
    const discount = (li.discount_allocations || []).reduce((a, d) => a + num(d.amount), 0);
    const tax = taxIncluded ? 0 : (li.tax_lines || []).reduce((a, t) => a + num(t.price), 0);
    return { sku: li.sku || "", title: li.title || li.name || "", quantity: qty, price: num(li.price) * qty - discount + tax };
  });
  const gateways = (o.payment_gateway_names || []).join(" ") + " " + (o.gateway || "");
  const c = o.customer || {};
  const addr = o.billing_address || o.shipping_address || {};
  const notes = Object.fromEntries((o.note_attributes || []).map((n) => [String(n.name).replace(/^_/, ""), n.value]));
  const count = c.orders_count ?? c.number_of_orders;
  return {
    order_id: String(o.id), created_at: o.processed_at || o.created_at, currency: o.currency,
    payment: COD.test(gateways) ? "cod" : "prepaid", lines,
    shipping_charged: (o.shipping_lines || []).reduce((a, s) => a + num(s.discounted_price ?? s.price), 0),
    customer: {
      email: o.email || c.email, phone: o.phone || c.phone || addr.phone,
      first_name: c.first_name || addr.first_name, last_name: c.last_name || addr.last_name,
      city: addr.city, state: addr.province_code || addr.province, zip: addr.zip, country: addr.country_code, id: c.id,
    },
    client: { ip: o.browser_ip, user_agent: o.client_details?.user_agent, fbp: notes.fbp, fbc: notes.fbc },
    source_url: siteUrl || undefined,
    customer_order_index: count === undefined || count === null ? undefined : Number(count),
    action_source: "website",
  };
}

export function fromGeneric(o) {
  return { ...o, order_id: String(o.order_id) };
}
