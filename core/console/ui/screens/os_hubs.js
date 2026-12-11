/* Unified 10x OS Hubs:
   - #brand-structure (Stage 10: Brand -> Funnel -> Campaign -> Ad Set -> Format -> Ad explorer)
   - #agency-matrix   (Stage 27: Multi-Brand Agency Command Matrix)
   - #onboarding      (Stage 28: Brand Setup Wizard, the one add-brand flow; PRD 21 T13) */
(() => {
  "use strict";
  const UI = window.UI;
  const K = window.K;
  if (!UI || !K) return;
  const { h, fmt, toast } = UI;

  const ICO_TREE = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="6" height="4" rx="1"/><rect x="15" y="4" width="6" height="4" rx="1"/><rect x="15" y="10" width="6" height="4" rx="1"/><rect x="15" y="16" width="6" height="4" rx="1"/><path d="M9 6h6M12 6v12h3M12 12h3"/></svg>';
  const ICO_MATRIX = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="8" height="8" rx="1.5"/><rect x="13" y="3" width="8" height="8" rx="1.5"/><rect x="3" y="13" width="8" height="8" rx="1.5"/><rect x="13" y="13" width="8" height="8" rx="1.5"/></svg>';
  const ICO_WIZ = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l2.4 5.2L20 10.6l-4.2 3.8 1.1 5.6L12 17.2 7.1 20l1.1-5.6L4 10.6l5.6-2.4z"/></svg>';

  const dot = (st) => h("i", { class: ["osh-dot", st || "off"], "aria-hidden": "true" });

  // ---------- Stage 10: Unified Campaign & Brand Structure Explorer ----------
  const ST = { days: 30, openFunnels: new Set(["TOF · Prospecting & Scale"]), openCamps: new Set(), openAdsets: new Set(), data: null };

  async function renderStructure(el, ctx) {
    const api = ctx.api || UI.api;
    el.classList.add("osh-shell");
    K.skeleton(el, "dashboard");

    async function load() {
      ST.data = await api(`/api/desk/os/structure?days=${ST.days}`);
      if (ST.data.funnels && ST.data.funnels.length && !ST.openFunnels.size) {
        ST.openFunnels.add(ST.data.funnels[0].stage);
      }
      draw();
    }

    async function queueAction(level, id, name, action, ev) {
      if (ev) ev.stopPropagation();
      if (action === "clone") {
        location.hash = "#simulator";
        toast(`Opened Simulator to clone winning DNA from ${name}.`, "ok");
        return;
      }
      try {
        const res = await api("/api/desk/os/structure/action", {
          method: "POST",
          body: { level, entity_id: id, entity_name: name, action },
        });
        toast(res.message || `Queued ${action} on ${name}.`, "ok");
      } catch (e) {
        toast(e.message, "err");
      }
    }

    function bar(share, health) {
      const pct = Math.max(4, Math.min(100, Math.round((share || 0) * 100)));
      const col = health === "ok" ? "var(--pos)" : (health === "broken" ? "var(--neg)" : "var(--violet)");
      return h("span", { class: "osh-bar", title: `${pct}% of spend` }, h("i", { style: { width: `${pct}%`, background: col } }));
    }

    function draw() {
      const d = ST.data;
      if (!d) return;
      el.replaceChildren();

      const hdr = h("div", { class: "osh-row" },
        h("div", { class: "osh-sub" },
          d.date_from && d.date_to
            ? `${d.brand} · ${d.date_from} to ${d.date_to} · Break-even ROAS ${fmt.roas(d.breakeven_roas)}`
            : `${d.brand} · No Meta data yet`, d.date_from && d.date_to ? null : K.setup.button("meta", { onDone: () => load() })),
        h("div", { class: "osh-acts" },
          [7, 14, 30, 90].map((n) => h("button", {
            type: "button",
            class: ["btn", "sm", ST.days === n ? "primary" : "line"],
            onclick: () => { ST.days = n; load(); },
          }, `${n}d`)),
          h("a", { class: "btn sm line", href: "#simulator" }, "Vector DNA →")));

      const kpis = h("div", { class: "osh-kpis" },
        h("div", { class: "osh-kpi" }, h("span", null, "Tracked Ad Spend"), h("b", { class: "num" }, fmt.inr(d.total_spend)), h("small", null, `${d.days}d window`)),
        h("div", { class: "osh-kpi" }, h("span", null, "Attributed Revenue"), h("b", { class: "num" }, fmt.inr(d.total_revenue)), h("small", null, `${fmt.roas(d.blended_roas)} ROAS`)),
        h("div", { class: "osh-kpi" }, h("span", null, "Est. Contribution Profit"), h("b", { class: ["num", d.est_profit >= 0 ? "up" : "neg"] }, fmt.inr(d.est_profit, { sign: true })), h("small", null, `vs ${fmt.roas(d.breakeven_roas)} break-even`)),
        h("div", { class: "osh-kpi" }, h("span", null, "Active Formats"), h("b", { class: "num" }, String((d.formats || []).length)), h("small", null, (d.formats && d.formats[0]) ? `Top: ${d.formats[0].format}` : "None yet")));

      // Format strip
      const fmtCard = (d.formats && d.formats.length)
        ? h("div", { class: "osh-card" },
            h("div", { class: "osh-card-h" },
              h("h3", null, "Creative formats", K.help("Which formats scale with profit, and which lose money."))),
            h("div", { class: "osh-grid" }, d.formats.slice(0, 6).map((f) => h("div", { class: "osh-brand-card" },
              h("div", { class: "osh-row" },
                h("strong", { style: { fontSize: "13px", display: "inline-flex", alignItems: "center", gap: "7px" } }, dot(f.health), f.format),
                h("span", { class: "osh-tag num" }, `${f.ads} ads`)),
              h("div", { class: "osh-brand-metrics" },
                h("div", null, h("span", null, "Spend"), h("b", { class: "num" }, fmt.inr(f.spend))),
                h("div", null, h("span", null, "ROAS"), h("b", { class: "num" }, fmt.roas(f.roas))),
                h("div", null, h("span", null, "Est. Profit"), h("b", { class: ["num", f.profit >= 0 ? "up" : "neg"] }, fmt.inr(f.profit, { sign: true }))))))))
        : null;

      // Interactive tree
      const tree = h("div", { class: "osh-tree" });
      if (!d.funnels || !d.funnels.length) {
        tree.append(h("div", { class: "osh-card" },
          h("p", { class: "osh-sub", style: { margin: 0 } }, "No campaign spend in this window.", K.help("Sync Meta Ads, or pick a longer window."))));
      } else {
        for (const fn of d.funnels) {
          const fOpen = ST.openFunnels.has(fn.stage);
          const fBox = h("div", { class: "osh-funnel" },
            h("div", {
              class: "osh-node",
              onclick: () => { if (fOpen) ST.openFunnels.delete(fn.stage); else ST.openFunnels.add(fn.stage); draw(); },
            },
              h("div", { class: "osh-node-left" },
                h("span", { class: "osh-chev" }, fOpen ? "▾" : "▸"),
                dot(fn.health),
                h("span", { class: "osh-node-name" }, fn.stage),
                h("span", { class: "osh-tag" }, `${fn.campaign_count} campaigns`)),
              h("div", { class: "osh-node-meta num" },
                bar(fn.spend_share, fn.health),
                h("span", null, `${Math.round((fn.spend_share || 0) * 100)}% share`),
                h("b", null, fmt.inr(fn.spend)),
                h("b", { class: fn.roas >= d.breakeven_roas ? "up" : "neg" }, fmt.roas(fn.roas)),
                h("span", { class: fn.profit >= 0 ? "up" : "neg" }, fmt.inr(fn.profit, { sign: true })))));

          if (fOpen) {
            for (const c of fn.campaigns) {
              const cOpen = ST.openCamps.has(c.id);
              fBox.append(h("div", {
                class: "osh-node camp",
                onclick: () => { if (cOpen) ST.openCamps.delete(c.id); else ST.openCamps.add(c.id); draw(); },
              },
                h("div", { class: "osh-node-left" },
                  h("span", { class: "osh-chev" }, c.adsets && c.adsets.length ? (cOpen ? "▾" : "▸") : "·"),
                  dot(c.health),
                  h("span", { class: "osh-node-name", title: c.name }, c.name),
                  h("span", { class: "osh-tag" }, "Campaign")),
                h("div", { class: "osh-node-meta num" },
                  bar(c.spend_share, c.health),
                  h("span", null, fmt.inr(c.spend)),
                  h("b", { class: c.roas >= d.breakeven_roas ? "up" : "neg" }, fmt.roas(c.roas)),
                  h("span", { class: c.profit >= 0 ? "up" : "neg" }, fmt.inr(c.profit, { sign: true })),
                  h("div", { class: "osh-acts" },
                    c.health === "broken"
                      ? h("button", { type: "button", class: "btn xs line", onclick: (e) => queueAction("campaign", c.id, c.name, "pause", e) }, "Queue Pause")
                      : h("button", { type: "button", class: "btn xs line", onclick: (e) => queueAction("campaign", c.id, c.name, "scale", e) }, "Scale +20%")))));

              if (cOpen && c.adsets) {
                for (const as of c.adsets) {
                  const aOpen = ST.openAdsets.has(as.id);
                  fBox.append(h("div", {
                    class: "osh-node adset",
                    onclick: () => { if (aOpen) ST.openAdsets.delete(as.id); else ST.openAdsets.add(as.id); draw(); },
                  },
                    h("div", { class: "osh-node-left" },
                      h("span", { class: "osh-chev" }, as.ads && as.ads.length ? (aOpen ? "▾" : "▸") : "·"),
                      dot(as.health),
                      h("span", { class: "osh-node-name", title: as.name }, as.name),
                      h("span", { class: "osh-tag" }, `Ad Set · ${as.dominant_format}`)),
                    h("div", { class: "osh-node-meta num" },
                      h("span", null, fmt.inr(as.spend)),
                      h("b", { class: as.roas >= d.breakeven_roas ? "up" : "neg" }, fmt.roas(as.roas)),
                      h("span", { class: as.profit >= 0 ? "up" : "neg" }, fmt.inr(as.profit, { sign: true })))));

                  if (aOpen && as.ads) {
                    for (const ad of as.ads) {
                      fBox.append(h("div", { class: "osh-node ad" },
                        h("div", { class: "osh-node-left" },
                          dot(ad.health),
                          h("span", { class: "osh-node-name", title: ad.name }, ad.name),
                          h("span", { class: "osh-tag" }, ad.format),
                          ad.hook_rate != null ? h("span", { class: "osh-tag num" }, `3s Hook ${fmt.pct(ad.hook_rate)}`) : null),
                        h("div", { class: "osh-node-meta num" },
                          h("span", null, fmt.inr(ad.spend)),
                          h("b", { class: ad.roas >= d.breakeven_roas ? "up" : "neg" }, fmt.roas(ad.roas)),
                          h("div", { class: "osh-acts" },
                            ad.health === "ok"
                              ? h("button", { type: "button", class: "btn xs line", onclick: (e) => queueAction("ad", ad.id, ad.name, "clone", e) }, "Clone DNA")
                              : h("button", { type: "button", class: "btn xs line", onclick: (e) => queueAction("ad", ad.id, ad.name, "pause", e) }, "Queue Pause")))));
                    }
                  }
                }
              }
            }
          }
          tree.append(fBox);
        }
      }

      const treeCard = h("div", { class: "osh-card" },
        h("div", { class: "osh-card-h" },
          h("h3", null, "Campaign structure", K.help("Funnel, campaign, ad set and ad. Click a row to open it. Actions wait for your approval."))),
        tree);

      // one main thing: the tree leads; the format breakdown sits behind a button
      const fmtBtn = fmtCard ? K.details({ title: "Creative formats", body: (b) => b.append(fmtCard) }, "Formats") : null;
      if (fmtBtn) hdr.querySelector(".osh-acts").append(fmtBtn);
      el.append(hdr, kpis, treeCard);
    }

    try { await load(); }
    catch (e) { el.replaceChildren(h("div", { class: "osh-card" }, h("p", { class: "osh-sub" }, e.message))); }
  }

  // ---------- Stage 27: Agency Multi-Brand Command Matrix ----------
  // Reads GET /api/desk/os/agency-matrix: files already on disk, cached server-side until a brand's files change.
  // Opening it never pulls; "Recheck" rebuilds the cache from disk (still no pull from Meta or the store).
  async function renderAgencyMatrix(el, ctx, opts = {}) {
    const api = ctx.api || UI.api;
    el.classList.add("osh-shell");
    K.skeleton(el, "dashboard");
    let data;
    try { data = await api("/api/desk/os/agency-matrix" + (opts.fresh ? "?fresh=1" : ""), opts.fresh ? { fresh: true } : undefined); }
    catch (e) { el.replaceChildren(h("div", { class: "osh-card" }, h("p", null, e.message))); return; }

    async function switchBrand(brandId, btn) {
      if (btn) { btn.disabled = true; btn.textContent = "Switching…"; }
      try {
        await api("/api/brands/switch", { method: "POST", body: { brand: brandId } });
        toast(`Switched to ${brandId}. Reloading…`, "ok");
        setTimeout(() => location.reload(), 300);
      } catch (e) {
        toast(e.message, "err");
        if (btn) { btn.disabled = false; btn.textContent = "Switch brand"; }
      }
    }
    // Money is never added across currencies: one tile per currency.
    const money = (v, cur) => (cur && cur !== "INR" ? `${cur} ${fmt.num(Math.round(+v || 0))}` : fmt.inr(v));
    const totals = data.totals_by_currency || [];
    const builtAt = data.built_at ? `Read from each brand's files ${fmt.date(data.built_at)}` : "";

    el.replaceChildren(
      h("div", { class: "osh-row" },
        h("div", { class: "osh-sub" }, `${data.brand_count} brand workspace${data.brand_count === 1 ? "" : "s"}. ${builtAt}`),
        h("div", { class: "osh-acts" },
          h("button", { type: "button", class: "btn sm line", title: "Read every brand's files again. Pulls nothing new.",
            onclick: () => renderAgencyMatrix(el, ctx, { fresh: true }) }, "Recheck"),
          h("a", { class: "btn sm primary", href: "#onboarding" }, "+ Add a brand"))),
      h("div", { class: "osh-kpis" },
        h("div", { class: "osh-kpi" }, h("span", null, "Brands"), h("b", { class: "num" }, String(data.brand_count))),
        ...totals.map((t) => h("div", { class: "osh-kpi" },
          h("span", null, `30-day Meta spend${totals.length > 1 ? ` (${t.currency})` : ""}`),
          h("b", { class: "num" }, money(t.spend_30d, t.currency)),
          h("small", null, `${t.brands} brand${t.brands === 1 ? "" : "s"} · Meta-reported sales ${money(t.revenue_30d, t.currency)}`))),
        h("div", { class: "osh-kpi" }, h("span", null, "Waiting for a yes"), h("b", { class: "num" }, String(data.total_waiting || 0)), h("small", null, "cards on the Board")),
        h("div", { class: "osh-kpi" }, h("span", null, "Broken connections"), h("b", { class: ["num", data.total_broken > 0 ? "neg" : "up"] }, String(data.total_broken)))),
      h("div", { class: "osh-card" },
        h("div", { class: "osh-card-h" }, h("h3", null, "Brand Portfolio", K.help("One click to switch. Shows health and cards waiting."))),
        h("div", { class: "osh-grid" }, (data.brands || []).map((b) => h("div", { class: ["osh-brand-card", b.active && "active"] },
          h("div", { class: "osh-row" },
            h("strong", { style: { fontSize: "14px", display: "inline-flex", alignItems: "center", gap: "7px" } }, dot(b.status), b.name),
            b.active ? h("span", { class: "osh-tag" }, "Active") : h("span", { class: "osh-tag" }, b.currency)),
          h("div", { class: "osh-brand-metrics" },
            h("div", null, h("span", null, "30d Meta spend"), h("b", { class: "num" }, money(b.spend_30d, b.currency))),
            h("div", { title: "Meta-reported purchase value divided by Meta spend, last 30 synced days" }, h("span", null, "30d Meta ROAS"), h("b", { class: "num" }, fmt.roas(b.roas_30d))),
            h("div", null, h("span", null, "Waiting"), h("b", { class: "num" }, String(b.pending_actions)))),
          h("div", { class: "osh-row" },
            h("span", { class: "osh-sub" }, b.broken_count > 0 ? `${b.broken_count} broken · Synced ${b.last_synced || "never"}` : `Healthy · Synced ${b.last_synced || "not yet"}`),
            b.active
              ? h("a", { class: "btn xs line", href: "#board" }, "Open Board →")
              : h("button", { type: "button", class: "btn xs primary", onclick: (e) => switchBrand(b.id, e.currentTarget) }, "Switch brand")))))));
  }

  // ---------- Stage 28: Brand Setup Wizard: the one add-brand flow (PRD 21 T13) ----------
  // "+ Add a new brand" (brand menu), Brand setup > Brand details and the Agency Portfolio all open #onboarding.
  // It asks the real cost questions (COGS sheet, gold rate for jewellery, prepaid discount, break-even ROAS) instead of
  // one margin number, posts POST /api/desk/os/onboard, and never starts the agent loop. Switching to the new brand is
  // the owner's choice on the last step.
  const MARKETS = [
    ["india_prepaid", "India: mostly prepaid (some COD)"],
    ["india_cod_heavy", "India: COD heavy"],
    ["global_prepaid", "Outside India: prepaid"],
  ];
  const STORE_ROUTES = [
    ["shopify_mcp", "Shopify MCP (1-click sign-in, zero AI cost, recommended)"],
    ["skip", "Skip for now (connect later in Connections)"],
    ["shopify_api", "Shopify (read-only Admin API token)"],
    ["woocommerce_api", "WooCommerce (read-only REST key)"],
    ["custom_api", "Own site or custom orders API"],
    ["metabase", "Metabase"],
    ["csv_drop", "CSV export upload"],
  ];
  const SHIP_ROUTES = [
    ["none", "Skip for now (add later in Sources)"],
    ["shiprocket_api", "Shiprocket (API user, daily RTO and courier sync)"],
    ["shiprocket_csv", "Shiprocket (CSV export)"],
    ["delhivery_api", "Delhivery (API token)"],
    ["shopify_api", "Shopify fulfillments"],
    ["csv", "Any courier CSV"],
  ];
  const slugify = (s) => String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 36);

  async function renderOnboarding(el, ctx) {
    const api = ctx.api || UI.api;
    el.classList.add("osh-shell");
    let step = 1;
    const f = {
      name: "", slug: "", website: "", currency: "INR", market: "india_prepaid", jewellery: false, logo_b64: null, logo_ext: null, logo_name: "",
      meta_account_id: "", meta_route: "mcp", META_ACCESS_TOKEN: "",
      store_route: "shopify_mcp", store_domain: "", store_api_url: "", SHOPIFY_ACCESS_TOKEN: "", WOO_CONSUMER_KEY: "", WOO_CONSUMER_SECRET: "", STORE_API_KEY: "", METABASE_API_KEY: "",
      mcp_paste: "",
      ship: "none", SHIPROCKET_EMAIL: "", SHIPROCKET_PASSWORD: "", DELHIVERY_API_TOKEN: "",
      cogs: "google_sheet", cogs_sheet: "", gross_margin_pct: "", gold_rate_10g: "", gold_rate_date: "", prepaid_discount: "", prepaid_discount_scope: "all_prepaid_orders", breakeven_roas: "",
    };
    let result = null;

    const field = (label, ctrl, help) => h("div", { class: "cc-field" }, h("label", null, label, help ? K.help(help) : null), ctrl);
    const input = (key, attrs = {}) => {
      const i = h("input", { class: "field", value: f[key] == null ? "" : String(f[key]), autocomplete: "off", ...attrs });
      i.addEventListener("input", () => { f[key] = i.value; });
      return i;
    };
    const select = (key, opts, onChange) => {
      const s = h("select", { class: "field" }, opts.map(([v, l]) => h("option", { value: v, selected: f[key] === v || null }, l)));
      s.addEventListener("change", () => { f[key] = s.value; if (onChange) onChange(); });
      return s;
    };
    const nav = (back, nextLabel, onNext) => h("div", { class: "osh-row" },
      back ? h("button", { type: "button", class: "btn line", onclick: () => { step -= 1; draw(); } }, "← Back") : h("span"),
      h("button", { type: "button", class: "btn primary", onclick: onNext }, nextLabel));

    function stepBrand(card) {
      const nameIn = input("name", { placeholder: "e.g. Lumen Skin" });
      const slugIn = input("slug", { placeholder: "made from the name (e.g. lumen-skin)" });
      let slugTouched = !!f.slug;
      slugIn.addEventListener("input", () => { slugTouched = !!slugIn.value.trim(); });
      nameIn.addEventListener("input", () => { if (!slugTouched) { f.slug = slugify(nameIn.value); slugIn.value = f.slug; } });
      const mktSel = select("market", MARKETS);
      const curSel = select("currency", ["INR", "USD", "GBP", "EUR", "AED", "AUD", "CAD", "SGD"].map((c) => [c, c]), () => {
        if (f.currency !== "INR") { f.market = "global_prepaid"; mktSel.value = f.market; }
        else if (f.market === "global_prepaid") { f.market = "india_prepaid"; mktSel.value = f.market; }
      });
      const jw = h("input", { type: "checkbox", checked: f.jewellery || null });
      jw.addEventListener("change", () => { f.jewellery = jw.checked; });
      const logoFile = h("input", { type: "file", accept: ".svg,.png,.webp,.jpg,.jpeg", style: { display: "none" } });
      const logoLbl = h("small", { class: "osh-sub" }, f.logo_name || ".svg, .png, .webp or .jpg");
      logoFile.addEventListener("change", () => {
        const file = logoFile.files && logoFile.files[0];
        if (!file) return;
        const ext = (file.name.split(".").pop() || "").toLowerCase();
        if (!["svg", "png", "webp", "jpg", "jpeg"].includes(ext)) { toast("Pick a .svg, .png, .webp or .jpg logo.", "warn"); return; }
        const fr = new FileReader();
        fr.onload = () => { f.logo_b64 = String(fr.result || ""); f.logo_ext = ext; f.logo_name = file.name; logoLbl.textContent = file.name; };
        fr.readAsDataURL(file);
      });
      card.append(
        h("div", { class: "osh-mcp-banner" },
          h("div", null,
            h("b", null, "Agency setting up multiple brands?"),
            h("small", null, "Sign in once with Meta or Shopify MCP and auto-create every client brand in one click.")),
          h("button", {
            type: "button", class: "btn line sm",
            onclick: () => { sessionStorage.setItem("aib_cn_panel", "agency"); location.hash = "#connections"; }
          }, "Open Agency Auto-Setup ->")),
        h("div", { class: "osh-card-h" }, h("h3", null, "Step 1 · The brand", K.help("Each brand keeps its own data and keys.")), h("span", { class: "osh-sub" }, "Only the name is needed.")),
        h("div", { class: "osh-form-grid" },
          field("Brand name *", nameIn),
          field("Brand id", slugIn, "A short id, made from the name."),
          field("Website", input("website", { placeholder: "https://yourbrand.com" })),
          field("Currency", curSel),
          field("Market and payment mix", mktSel),
          h("div", { class: "cc-field" }, h("label", null, "What you sell"),
            h("label", { style: { display: "inline-flex", gap: "8px", alignItems: "center", fontSize: "12.5px" } }, jw, "Jewellery", K.help("Product costs follow the gold price."))),
          h("div", { class: "cc-field" }, h("label", null, "Logo (optional)"),
            h("div", { class: "osh-acts" }, h("button", { type: "button", class: "btn line sm", onclick: () => logoFile.click() }, "Upload logo"), logoLbl, logoFile))),
        nav(false, "Next: Connections →", () => {
          if (!String(f.name).trim()) { toast("Enter the brand name first.", "warn"); nameIn.focus(); return; }
          if (!f.slug) f.slug = slugify(f.name);
          step = 2; draw();
        }));
    }

    function stepConnect(card) {
      const tokWrap = h("div");
      const drawTok = () => tokWrap.replaceChildren(...(f.meta_route === "api"
        ? [field("Read-only Meta token", input("META_ACCESS_TOKEN", { type: "password", autocomplete: "new-password", placeholder: "ads_read token" }), "Saved only on this computer.")]
        : [h("p", { class: "osh-sub", style: { margin: "4px 0 0" } }, "No developer app or token needed. You will click Connect Meta Ads on the last step to sign in once.")]));
      drawTok();
      const storeDyn = h("div", { class: "osh-form-grid" });
      const drawStore = () => {
        const v = f.store_route, out = [];
        if (v === "shopify_mcp") out.push(
          field("Shopify store domain", input("store_domain", { placeholder: "yourshop.myshopify.com" }), "You will click Connect Shopify MCP on the last step. No Admin API token needed.")
        );
        else if (v === "shopify_api") out.push(field("Shopify domain", input("store_domain", { placeholder: "yourshop.myshopify.com" })),
          field("Admin API token (optional now)", input("SHOPIFY_ACCESS_TOKEN", { type: "password", autocomplete: "new-password", placeholder: "shpat_..." }), "Needs read_orders and read_products only."));
        else if (v === "woocommerce_api") out.push(field("WooCommerce domain", input("store_domain", { placeholder: "yourstore.com" })),
          field("Consumer key", input("WOO_CONSUMER_KEY", { type: "password", autocomplete: "new-password" })),
          field("Consumer secret", input("WOO_CONSUMER_SECRET", { type: "password", autocomplete: "new-password" })));
        else if (v === "custom_api") out.push(field("Orders API URL", input("store_api_url", { placeholder: "https://yourstore.com/api/orders" })),
          field("Read-only API key", input("STORE_API_KEY", { type: "password", autocomplete: "new-password" })));
        else if (v === "metabase") out.push(field("Metabase URL", input("store_api_url", { placeholder: "https://metabase.yourstore.com" })),
          field("API key (optional)", input("METABASE_API_KEY", { type: "password", autocomplete: "new-password" })));
        else if (v === "csv_drop") out.push(h("p", { class: "osh-sub" }, "Upload the orders CSV after.", K.help("Once the brand is made, drop a store orders CSV on Settings > Sources.")));
        storeDyn.replaceChildren(...out);
      };
      drawStore();
      const mcpTa = h("textarea", {
        class: "field osh-mcp-ta", rows: 3,
        placeholder: 'Optional: paste any extra remote MCP URL (https://mcp.stripe.com) or mcpServers JSON snippet'
      });
      mcpTa.value = f.mcp_paste || "";
      mcpTa.addEventListener("input", () => { f.mcp_paste = mcpTa.value; });
      const shipDyn = h("div", { class: "osh-form-grid" });
      const drawShip = () => {
        const v = f.ship, out = [];
        if (v === "shiprocket_api") out.push(field("Shiprocket API user email", input("SHIPROCKET_EMAIL", { type: "email" })),
          field("Shiprocket API password", input("SHIPROCKET_PASSWORD", { type: "password", autocomplete: "new-password" }), "Make a read-only API user in Shiprocket > Settings > API."));
        else if (v === "delhivery_api") out.push(field("Delhivery API token", input("DELHIVERY_API_TOKEN", { type: "password", autocomplete: "new-password" })));
        else if (v === "shiprocket_csv" || v === "csv") out.push(h("p", { class: "osh-sub" }, "Upload the shipments CSV after.", K.help("Drop it on Settings > Sources. Names, phones and addresses are stripped.")));
        shipDyn.replaceChildren(...out);
      };
      drawShip();
      card.append(
        h("div", { class: "osh-card-h" }, h("h3", null, "Step 2 · Connections (MCP first, zero AI cost)", K.help("Connect or change any of them later in Settings > Connections.")), h("span", { class: "osh-sub" }, "All optional.")),
        h("h4", { class: "osh-sub", style: { margin: 0 } }, "Meta Ads"),
        h("div", { class: "osh-form-grid" },
          field("Meta ad account id (optional)", input("meta_account_id", { placeholder: "act_1234567890" })),
          field("How to connect", select("meta_route", [["mcp", "Meta Ads MCP (1-click sign-in, zero AI cost, recommended)"], ["api", "Meta API with a read-only token"]], drawTok)),
          tokWrap),
        h("h4", { class: "osh-sub", style: { margin: 0 } }, "Store orders"),
        h("div", { class: "osh-form-grid" }, field("Store source", select("store_route", STORE_ROUTES, drawStore))),
        storeDyn,
        h("h4", { class: "osh-sub", style: { margin: 0 } }, "Extra MCP servers (optional)"),
        field("Paste a remote MCP URL or JSON config (Stripe, Klaviyo, GA4, HubSpot, or custom)", mcpTa),
        h("h4", { class: "osh-sub", style: { margin: 0 } }, "Shipping and RTO"),
        h("div", { class: "osh-form-grid" }, field("Shipping source", select("ship", SHIP_ROUTES, drawShip))),
        shipDyn,
        nav(true, "Next: Costs ->", () => { step = 3; draw(); }));
    }

    function stepCosts(card) {
      const costDyn = h("div", { class: "osh-form-grid" });
      const drawCost = () => {
        const out = [];
        if (f.cogs === "google_sheet") out.push(field("COGS Google Sheet link", input("cogs_sheet", { placeholder: "https://docs.google.com/spreadsheets/d/..." }), "Columns: sku, unit_cogs. Optional: valid_from, product_group."));
        else if (f.cogs === "csv") out.push(h("p", { class: "osh-sub" }, "Upload the costs CSV after.", K.help("Once the brand is made, drop the costs CSV on Settings > Sources.")));
        else if (f.cogs === "margin") out.push(field("Rough gross margin (%)", input("gross_margin_pct", { type: "number", min: "5", max: "95", step: "1", placeholder: "e.g. 55" }), "Price minus product cost, before ads and shipping. Swap in SKU costs later."));
        costDyn.replaceChildren(...out);
      };
      drawCost();
      const cod = f.market !== "global_prepaid";
      card.append(
        h("div", { class: "osh-card-h" }, h("h3", null, "Step 3 · Real costs", K.help("Profit after ads and break-even ROAS come from these.")), h("span", { class: "osh-sub" }, "Leave blank what you do not know.")),
        h("div", { class: "osh-form-grid" }, field("Where do product costs live?", select("cogs", [
          ["google_sheet", "A Google Sheet (SKU and unit cost)"], ["csv", "A CSV I will upload"], ["store", "The cost field in my store"], ["margin", "I only know a rough margin"]], drawCost))),
        costDyn,
        f.jewellery ? h("div", { class: "osh-form-grid" },
          field("Gold rate the costs were set at (per 10 g)", input("gold_rate_10g", { type: "number", min: "0", step: "any", placeholder: "e.g. 76000" }), "So profit can re-cost when gold moves."),
          field("Date of that gold rate", input("gold_rate_date", { type: "date" }))) : null,
        cod ? h("div", { class: "osh-form-grid" },
          field("Prepaid discount per order", input("prepaid_discount", { type: "number", min: "0", step: "any", placeholder: "0 if none" }), "A discount prepaid buyers get outside the store price. Store revenue is overstated by this much."),
          field("It applies to", select("prepaid_discount_scope", [["all_prepaid_orders", "Every prepaid order"], ["kit_orders", "Only orders of the main product"]]))) : null,
        h("div", { class: "osh-form-grid" },
          field("Break-even ROAS you work to (if you know it)", input("breakeven_roas", { type: "number", min: "1", max: "50", step: "0.01", placeholder: "e.g. 2.8" }), "Used until SKU costs give the real one.")),
        nav(true, "Next: Review →", () => {
          if (f.cogs === "google_sheet" && f.cogs_sheet && !/^https:\/\/docs\.google\.com\/spreadsheets\//.test(f.cogs_sheet.trim())) { toast("Paste the full Google Sheets link.", "warn"); return; }
          if (f.jewellery && f.gold_rate_10g && !f.gold_rate_date) { toast("Add the date of that gold rate.", "warn"); return; }
          step = 4; draw();
        }));
    }

    function payload() {
      const secrets = {};
      const put = (k) => { if (String(f[k] || "").trim()) secrets[k] = String(f[k]).trim(); };
      if (f.meta_route === "api") put("META_ACCESS_TOKEN");
      ({ shopify_api: ["SHOPIFY_ACCESS_TOKEN"], woocommerce_api: ["WOO_CONSUMER_KEY", "WOO_CONSUMER_SECRET"], custom_api: ["STORE_API_KEY"], metabase: ["METABASE_API_KEY"] }[f.store_route] || []).forEach(put);
      ({ shiprocket_api: ["SHIPROCKET_EMAIL", "SHIPROCKET_PASSWORD"], delhivery_api: ["DELHIVERY_API_TOKEN"] }[f.ship] || []).forEach(put);
      const platform = { shopify_mcp: "shopify", shopify_api: "shopify", woocommerce_api: "woocommerce", custom_api: "custom", metabase: "custom" }[f.store_route] || "unknown";
      const ship = {
        shiprocket_api: ["shiprocket", "api_key"], shiprocket_csv: ["shiprocket", "export"], delhivery_api: ["delhivery", "api_key"],
        shopify_api: ["shopify", "api_key"], csv: ["csv", "export"] }[f.ship] || ["none", "export"];
      const num = (v) => (String(v || "").trim() === "" ? undefined : Number(v));
      return {
        name: String(f.name).trim(), slug: f.slug || slugify(f.name), website: String(f.website).trim(), currency: f.currency, market: f.market,
        meta_account_id: String(f.meta_account_id).trim(), meta_route: f.meta_route,
        store_platform: platform, store_route: f.store_route === "skip" ? "csv_drop" : f.store_route,
        store_domain: String(f.store_domain).trim(), store_api_url: String(f.store_api_url).trim(),
        mcp_paste: String(f.mcp_paste || "").trim() || undefined,
        shipping_provider: ship[0], shipping_via: ship[1], secrets,
        logo_b64: f.logo_b64 || undefined, logo_ext: f.logo_ext || undefined,
        costs_route: f.cogs === "store" ? "store" : (f.cogs === "google_sheet" ? "google_sheet" : "csv"),
        cogs_sheet: f.cogs === "google_sheet" ? String(f.cogs_sheet).trim() : "",
        avg_margin_pct: f.cogs === "margin" ? num(f.gross_margin_pct) : undefined,
        jewellery: !!f.jewellery,
        gold_rate_10g: f.jewellery ? num(f.gold_rate_10g) : undefined,
        gold_rate_date: f.jewellery && f.gold_rate_date ? f.gold_rate_date : undefined,
        prepaid_discount: f.market !== "global_prepaid" ? num(f.prepaid_discount) : undefined,
        prepaid_discount_scope: f.prepaid_discount_scope,
        breakeven_roas: num(f.breakeven_roas),
      };
    }

    function stepReview(card) {
      const p = payload();
      const keyN = Object.keys(p.secrets).length;
      const row = (k, v) => h("div", { class: "osh-kpi" }, h("span", null, k), h("b", null, v));
      const shown = (v, suffix = "") => (v === undefined || v === "" ? "Later" : `${v}${suffix}`);
      card.append(
        h("div", { class: "osh-card-h" }, h("h3", null, "Step 4 · Check and create", K.help("The agents stay off until you run the first sync and turn them on.")), h("span", { class: "osh-sub" }, "Nothing runs on its own.")),
        h("div", { class: "osh-kpis" },
          row("Brand", `${p.name} (${p.slug})`), row("Currency", p.currency), row("Meta", p.meta_account_id || "Later"),
          row("Keys to save", String(keyN)),
          row("Product costs", p.cogs_sheet ? "Google Sheet" : p.costs_route === "store" ? "Store cost field" : p.avg_margin_pct ? `About ${p.avg_margin_pct}% margin` : "Later"),
          f.jewellery ? row("Gold rate per 10 g", shown(p.gold_rate_10g)) : null,
          p.prepaid_discount !== undefined ? row("Prepaid discount", shown(p.prepaid_discount)) : null,
          row("Break-even ROAS", shown(p.breakeven_roas, "x"))),
        h("div", { class: "osh-row" },
          h("button", { type: "button", class: "btn line", onclick: () => { step = 3; draw(); } }, "← Back"),
          h("button", {
            type: "button", class: "btn primary",
            onclick: async (ev) => {
              const btn = ev.currentTarget;
              btn.disabled = true; btn.textContent = "Creating…";
              try {
                result = await api("/api/desk/os/onboard", { method: "POST", body: p });
                toast(`Added ${result.name}.`, "ok");
                step = 5; draw();
              } catch (e) {
                toast(e.message, "err");
                btn.disabled = false; btn.textContent = "Create brand";
              }
            },
          }, "Create brand")));
    }

    function stepDone(card) {
      let switched = false;
      const connectedMap = {};
      const connectRows = h("div", { class: "osh-mcp-connect-list" });
      const serversToOffer = [
        { id: "meta", label: "Meta Ads MCP", desc: "Sync campaigns, pause, restart, and publish ads with zero AI cost.", allow_writes: true },
        { id: "shopify", label: "Shopify MCP", desc: "Sync orders, inventory, and store metrics with zero AI cost.", allow_writes: false },
        { id: "klaviyo", label: "Klaviyo MCP (optional)", desc: "Sync email flows and subscriber lists with zero AI cost.", allow_writes: false },
      ];

      async function ensureSwitched() {
        if (switched || !result || !result.brand_id) return;
        await api("/api/brands/switch", { method: "POST", body: { brand: result.brand_id } });
        switched = true;
      }

      async function quickConnect(srv, btn, badge) {
        const orig = btn.textContent;
        btn.disabled = true;
        btn.textContent = "Opening...";
        try {
          await ensureSwitched();
          const res = await api("/api/desk/mcp/connect", {
            method: "POST",
            body: {
              server: srv.id,
              open_browser: false,
              allow_writes: srv.allow_writes,
              scope: "brand",
              origin: location.origin,
            },
          });
          if (res.error) throw new Error(res.error);
          if (res.authorize_url) {
            window.open(res.authorize_url, "_blank", "noopener,noreferrer");
            btn.textContent = "Waiting for sign-in...";
            toast(`Finish signing in to ${srv.label} in the new tab.`);
            let tries = 0;
            const t = setInterval(async () => {
              tries += 1;
              if (!el.isConnected || tries > 60) { clearInterval(t); return; }
              try {
                const st = await api("/api/desk/mcp/status", { fresh: true });
                const hit = (st.servers || []).find((x) => x.id === srv.id);
                if (hit && hit.connected) {
                  clearInterval(t);
                  connectedMap[srv.id] = true;
                  badge.textContent = "Connected";
                  badge.className = "osh-tag osh-tag-ok";
                  btn.textContent = "Connected";
                  toast(`${srv.label} connected.`, "ok");
                } else if (hit && hit.login_error) {
                  clearInterval(t);
                  btn.disabled = false;
                  btn.textContent = orig;
                  toast(hit.login_error, "err");
                }
              } catch (_) { /* ignore transient poll errors */ }
            }, 2000);
          } else {
            connectedMap[srv.id] = true;
            badge.textContent = "Connected";
            badge.className = "osh-tag osh-tag-ok";
            btn.textContent = "Connected";
            toast(`${srv.label} connected.`, "ok");
          }
        } catch (e) {
          btn.disabled = false;
          btn.textContent = orig;
          toast(e.message || `Could not connect ${srv.label}.`, "err");
        }
      }

      for (const srv of serversToOffer) {
        const badge = h("span", { class: "osh-tag" }, connectedMap[srv.id] ? "Connected" : "Ready to sign in");
        const btn = h("button", { type: "button", class: "btn primary sm" }, `Connect ${srv.label.replace(" (optional)", "")}`);
        btn.addEventListener("click", () => quickConnect(srv, btn, badge));
        connectRows.append(
          h("div", { class: "osh-mcp-connect-row" },
            h("div", null, h("b", null, srv.label), h("small", { class: "osh-sub" }, srv.desc)),
            h("div", { class: "osh-acts" }, badge, btn))
        );
      }

      card.append(
        h("div", { class: "osh-card-h" }, h("h3", null, `${(result && result.name) || f.name} is ready`), h("span", { class: "osh-tag" }, (result && result.brand_id) || "")),
        h("ul", { style: { margin: 0, paddingLeft: "18px", fontSize: "13px", lineHeight: "1.7" } },
          ((result && result.steps_completed) || []).map((s) => h("li", null, s))),
        h("div", { class: "osh-mcp-connect-box" },
          h("b", null, "Step 5 · Connect your MCP accounts in 1 click"),
          h("small", { class: "osh-sub" }, "Click Connect below to sign in with Meta, Shopify, or Klaviyo. Zero AI cost, no API keys needed."),
          connectRows),
        h("div", { class: "osh-acts" },
          h("button", {
            type: "button", class: "btn primary",
            onclick: async (ev) => {
              ev.currentTarget.disabled = true;
              try {
                await ensureSwitched();
                location.hash = "#connections";
                location.reload();
              } catch (e) { toast(e.message, "err"); ev.currentTarget.disabled = false; }
            },
          }, "Open Connections ->"),
          h("button", {
            type: "button", class: "btn line",
            onclick: async (ev) => {
              ev.currentTarget.disabled = true;
              try {
                await ensureSwitched();
                location.hash = "#sources";
                location.reload();
              } catch (e) { toast(e.message, "err"); ev.currentTarget.disabled = false; }
            },
          }, "Open Data Sources"),
          h("a", { class: "btn line", href: "#agency-matrix" }, "Stay here · Brand Portfolio")));
    }

    function draw() {
      el.replaceChildren();
      const stepsBar = h("div", { class: "osh-steps" }, [[1, "1. Brand"], [2, "2. Connections"], [3, "3. Real costs"], [4, "4. Create"]]
        .map(([n, lbl]) => h("div", { class: ["osh-step", step === n && "on", step > n && "done"] }, dot(step > n ? "ok" : (step === n ? "warn" : "off")), lbl)));
      const card = h("div", { class: "osh-card" });
      ({ 1: stepBrand, 2: stepConnect, 3: stepCosts, 4: stepReview, 5: stepDone }[step] || stepDone)(card);
      el.append(stepsBar, card);
    }

    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push(
    {
      id: "brand-structure",
      label: "Campaign Structure",
      icon: ICO_TREE,
      render: renderStructure,
      keywords: "structure hierarchy funnel tof mof bof campaign adset creative format tree",
      about: "Funnel, campaign, ad set and ad as one tree, with spend, ROAS and profit.",
    },
    {
      id: "agency-matrix",
      label: "Brand Portfolio",
      icon: ICO_MATRIX,
      render: renderAgencyMatrix,
      keywords: "agency portfolio multi brand switch client health matrix",
      about: "Every brand side by side: 30-day spend, ROAS, broken links and cards waiting. One click to switch.",
    },
    {
      id: "onboarding",
      label: "Add a brand",
      icon: ICO_WIZ,
      render: renderOnboarding,
      keywords: "add new brand onboard setup wizard create workspace cogs gold prepaid break-even",
      about: "Add a brand: its name, connections and real costs. It never starts the agents by itself.",
    }
  );
})();
