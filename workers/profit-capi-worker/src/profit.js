// Gross profit of one normalised order. Mirrors core/capi/__init__.py (order_profit) line for line, so the same
// order gives the same rupees in Python and here; test/parity.test.mjs checks both against shared fixtures.

export const TIERS = ["POAS_EXACT", "POAS_ESTIMATED", "ROAS_MER_FALLBACK"];

// Round half away from zero to 2 places, the same in Python and JavaScript.
export function r2(x) {
  return Math.sign(x) * (Math.floor(Math.abs(x) * 100 + 0.5) / 100) || 0;
}

export function derive(title, cfg) {
  const text = String(title || "").toLowerCase();
  const out = {};
  for (const std of ["product_group", "product_type"]) {
    const r = (cfg.derive || {})[std];
    if (!r) { out[std] = "*"; continue; }
    let val = r.default ?? "";
    const blocked = !!r.unless && new RegExp(r.unless).test(text);
    if (!blocked) {
      for (const [v, rx] of r.rules || []) {
        if (new RegExp(rx).test(text)) { val = v; break; }
      }
    }
    out[std] = val;
  }
  for (const ov of cfg.overrides || []) {
    const f = ov.field;
    const ok = Object.entries(ov.when).every(([col, rx]) =>
      new RegExp(rx).test(col === "product_name" ? text : String(out[col] ?? "").toLowerCase()));
    if (ok && Object.prototype.hasOwnProperty.call(ov.map, out[f])) out[f] = ov.map[out[f]];
  }
  return [out.product_group, out.product_type];
}

export function margin(group, ptype, cfg) {
  let best = null, score = -1;
  for (const [g, t, m] of cfg.category_margins || []) {
    if ((g !== "*" && g !== group) || (t !== "*" && t !== ptype)) continue;
    const s = (g !== "*") * 2 + (t !== "*");
    if (s > score) { best = m; score = s; }
  }
  return best !== null ? best : (cfg.default_margin ?? null);
}

export function orderProfit(order, cfg) {
  const tax = cfg.tax_pct || 0;
  const lines = [];
  let productGp = 0, revenue = 0, worst = 0;
  for (const ln of order.lines || []) {
    const qty = Number(ln.quantity || 1);
    const gross = Number(ln.price || 0);
    const net = gross / (1 + tax);
    const sku = String(ln.sku || "").trim().toUpperCase();
    const cost = (cfg.sku_costs || {})[sku];
    let gp, tier, basis;
    if (cost !== undefined && cost !== null) {
      gp = net - cost * qty; tier = 0; basis = "sku_cost";
    } else {
      const [g, t] = derive(ln.title || "", cfg);
      const m = margin(g, t, cfg);
      if (m === null) { gp = 0; tier = 2; basis = "no_cost"; }
      else { gp = net * m; tier = 1; basis = `margin ${g}/${t}`; }
    }
    revenue += gross;
    productGp += gp;
    worst = Math.max(worst, tier);
    lines.push({ sku, quantity: qty, price: r2(gross), product_gp: r2(gp), basis });
  }
  const cod = order.payment === "cod";
  const gateway = cod ? 0 : revenue * (cfg.gateway_pct || 0);
  const [rtoRate, rtoBasis] = cod ? regionRtoRate(order, cfg) : [0, null];
  const rto = cod ? rtoRate * (cfg.rto_cost || 0) : 0;
  const rr = cfg.return_rate || 0;
  const net = revenue / (1 + tax);
  const restock = (cfg.restock_loss_pct || 0) * (net - productGp);
  const returns = productGp > 0 ? rr * (productGp + (cfg.reverse_shipping || 0) + restock) : 0;
  const cbr = cod ? 0 : (cfg.chargeback_rate || 0);
  const goodsLost = cfg.chargeback_goods_lost === undefined || cfg.chargeback_goods_lost === null ? true : !!cfg.chargeback_goods_lost;
  const chargeback = cbr * ((cfg.chargeback_fee || 0) + (goodsLost ? net : productGp));
  const kept = (cfg.refund_no_return_rate || 0) * net;
  const shipIn = Number(order.shipping_charged || 0) / (1 + tax);
  const gp = productGp + shipIn - (cfg.shipping || 0) - (cfg.packaging || 0) - gateway - rto - returns - chargeback - kept;
  const out = {
    order_id: String(order.order_id), revenue: r2(revenue), product_gp: r2(productGp),
    shipping_packaging: r2((cfg.shipping || 0) + (cfg.packaging || 0)), gateway_fee: r2(gateway),
    expected_rto: r2(rto), expected_returns: r2(returns), gross_profit: r2(gp),
    margin_tier: lines.length ? TIERS[worst] : TIERS[2], lines,
  };
  if (chargeback || kept) { out.expected_chargeback = r2(chargeback); out.expected_refund_kept = r2(kept); }
  if (rtoBasis) out.rto_basis = rtoBasis;
  return out;
}

// The area part of a postcode: first n digits of a pincode or ZIP (ZIP3); for letter postcodes the first n characters.
export function postalPrefix(code, n = 3) {
  const s = String(code ?? "").replace(/[^0-9A-Za-z]/g, "").toUpperCase();
  if (!s || s === "NAN" || s === "NONE") return null;
  return s.length >= n ? s.slice(0, n) : null;
}

// The COD return-to-origin rate for this order: its postcode area's rate when cfg.rto_by_region has it, else the account's.
export function regionRtoRate(order, cfg) {
  const acct = cfg.rto_rate_of_cod || 0;
  const reg = cfg.rto_by_region || {};
  const rates = reg.rates || {};
  if (!Object.keys(rates).length || !cfg.rto_cost) return [acct, null];
  const pre = postalPrefix((order.customer || {}).zip, Number(reg.len || 3));
  if (pre && Object.prototype.hasOwnProperty.call(rates, pre)) return [Number(rates[pre]), `region ${pre}`];
  return [acct, "account"];
}
