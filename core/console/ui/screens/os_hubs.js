/* Unified 10x OS Hubs:
   - #brand-structure (Stage 10: Brand -> Funnel -> Campaign -> Ad Set -> Format -> Ad explorer)
   - #agency-matrix   (Stage 27: Multi-Brand Agency Command Matrix)
   - #onboarding      (Stage 28: 3-Minute Zero-CLI Brand Onboarding Wizard) */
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
            : `${d.brand} · Connect or sync Meta Ads to populate live campaign structure.`),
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
              h("h3", null, "Creative Format Breakdown"),
              h("span", { class: "osh-sub" }, "Which formats generate profitable scale vs bleed spend")),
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
          h("p", { class: "osh-sub", style: { margin: 0 } }, "No campaign spend rows found in this window. Sync Meta Ads in Control Plane or expand the date window.")));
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
          h("h3", null, "Brand → Funnel → Campaign → Ad Set → Creative Structure"),
          h("span", { class: "osh-sub" }, "Click any row to drill down · Inline actions queue safely for approval")),
        tree);

      el.append(hdr, kpis, fmtCard, treeCard);
    }

    try { await load(); }
    catch (e) { el.replaceChildren(h("div", { class: "osh-card" }, h("p", { class: "osh-sub" }, e.message))); }
  }

  // ---------- Stage 27: Agency Multi-Brand Command Matrix ----------
  async function renderAgencyMatrix(el, ctx) {
    const api = ctx.api || UI.api;
    el.classList.add("osh-shell");
    K.skeleton(el, "dashboard");
    let data;
    try { data = await api("/api/desk/os/agency-matrix"); }
    catch (e) { el.replaceChildren(h("div", { class: "osh-card" }, h("p", null, e.message))); return; }

    async function switchBrand(brandId, btn) {
      if (btn) { btn.disabled = true; btn.textContent = "Switching…"; }
      try {
        await api("/api/brands/switch", { method: "POST", body: { brand: brandId } });
        toast(`Switched active workspace to ${brandId}. Reloading…`, "ok");
        setTimeout(() => location.reload(), 300);
      } catch (e) {
        toast(e.message, "err");
        if (btn) { btn.disabled = false; btn.textContent = "Switch Brand"; }
      }
    }

    // Each brand keeps its own currency, and totals are never added across currencies: a ₹ brand and a $ brand
    // read "₹1.4Cr + $21,953", not one made-up sum.
    const byCur = {};
    for (const b of data.brands || []) {
      const c = String(b.currency || fmt.currency()).toUpperCase();
      const t = byCur[c] || (byCur[c] = { spend: 0, rev: 0 });
      t.spend += +b.spend_30d || 0;
      t.rev += +b.revenue_30d || 0;
    }
    const total = (k, all) => (Object.keys(byCur).length
      ? Object.entries(byCur).map(([c, t]) => fmt.moneyIn(t[k], c)).join(" + ")
      : fmt.inr(all));

    el.replaceChildren(
      h("div", { class: "osh-row" },
        h("div", { class: "osh-sub" }, `Portfolio overview across ${data.brand_count} configured workspaces.`),
        h("a", { class: "btn sm primary", href: "#onboarding" }, "+ Onboard New Brand")),
      h("div", { class: "osh-kpis" },
        h("div", { class: "osh-kpi" }, h("span", null, "Brands Managed"), h("b", { class: "num" }, String(data.brand_count))),
        h("div", { class: "osh-kpi" }, h("span", null, "Portfolio 30d Spend"), h("b", { class: "num", "data-own-currency": "" }, total("spend", data.total_spend_30d))),
        h("div", { class: "osh-kpi" }, h("span", null, "Portfolio 30d Revenue"), h("b", { class: "num", "data-own-currency": "" }, total("rev", data.total_revenue_30d))),
        h("div", { class: "osh-kpi" }, h("span", null, "Broken Connectors"), h("b", { class: ["num", data.total_broken > 0 ? "neg" : "up"] }, String(data.total_broken)))),
      h("div", { class: "osh-card" },
        h("div", { class: "osh-card-h" }, h("h3", null, "Multi-Brand Command Matrix"), h("span", { class: "osh-sub" }, "1-click switch · Live health & pending P0 moves")),
        h("div", { class: "osh-grid" }, (data.brands || []).map((b) => h("div", { class: ["osh-brand-card", b.active && "active"] },
          h("div", { class: "osh-row" },
            h("strong", { style: { fontSize: "14px", display: "inline-flex", alignItems: "center", gap: "7px" } }, dot(b.status), b.name),
            b.active ? h("span", { class: "osh-tag" }, "Active") : h("span", { class: "osh-tag" }, b.currency)),
          h("div", { class: "osh-brand-metrics" },
            h("div", null, h("span", null, "30d Spend"), h("b", { class: "num", "data-own-currency": "" }, fmt.moneyIn(b.spend_30d, b.currency))),
            h("div", null, h("span", null, "30d ROAS"), h("b", { class: "num" }, fmt.roas(b.roas_30d))),
            h("div", null, h("span", null, "P0 Moves"), h("b", { class: "num" }, String(b.pending_actions)))),
          h("div", { class: "osh-row" },
            h("span", { class: "osh-sub" }, b.broken_count > 0 ? `${b.broken_count} broken · Synced ${b.last_synced || "never"}` : `Healthy · Synced ${b.last_synced || "ready"}`),
            b.active
              ? h("a", { class: "btn xs line", href: "#agent-os" }, "Open Command →")
              : h("button", { type: "button", class: "btn xs primary", onclick: (e) => switchBrand(b.id, e.currentTarget) }, "Switch Brand")))))));
  }

  // ---------- Stage 28: Interactive 3-Minute Zero-CLI Brand Onboarding Wizard ----------
  async function renderOnboarding(el, ctx) {
    const api = ctx.api || UI.api;
    el.classList.add("osh-shell");
    let step = 1;
    const form = { name: "", slug: "", store_url: "", currency: "INR", gross_margin: "0.55", META_ACCESS_TOKEN: "", META_AD_ACCOUNT_ID: "", GEMINI_API_KEY: "", SHOPIFY_STORE_DOMAIN: "", SHOPIFY_ACCESS_TOKEN: "" };
    let result = null;

    function draw() {
      el.replaceChildren();
      const stepsBar = h("div", { class: "osh-steps" }, [
        [1, "1. Brand Identity"],
        [2, "2. API Keys & Connectors"],
        [3, "3. Bootstrap OS"],
        [4, "4. Ready to Run"],
      ].map(([n, lbl]) => h("div", { class: ["osh-step", step === n && "on", step > n && "done"] }, dot(step > n ? "ok" : (step === n ? "warn" : "off")), lbl)));

      const card = h("div", { class: "osh-card" });
      if (step === 1) {
        const nameIn = h("input", { class: "field", value: form.name, placeholder: "e.g. Acme Skincare" });
        const slugIn = h("input", { class: "field", value: form.slug, placeholder: "auto-generated slug (e.g. acme-skincare)" });
        const urlIn = h("input", { class: "field", value: form.store_url, placeholder: "https://yourbrand.com" });
        const curSel = h("select", { class: "field" }, ["INR", "USD", "GBP", "EUR", "AED", "AUD"].map((c) => h("option", { value: c, selected: form.currency === c || null }, c)));
        const gmIn = h("input", { class: "field", type: "number", step: "0.05", min: "0.15", max: "0.95", value: form.gross_margin });
        card.append(
          h("div", { class: "osh-card-h" }, h("h3", null, "Step 1 · Brand & Unit Economics"), h("span", { class: "osh-sub" }, "No YAML files — saved automatically to workspace.yaml")),
          h("div", { class: "osh-form-grid" },
            h("div", { class: "cc-field" }, h("label", null, "Brand Name"), nameIn),
            h("div", { class: "cc-field" }, h("label", null, "Workspace Slug"), slugIn),
            h("div", { class: "cc-field" }, h("label", null, "Store URL"), urlIn),
            h("div", { class: "cc-field" }, h("label", null, "Currency"), curSel),
            h("div", { class: "cc-field" }, h("label", null, "Target Gross Margin (0.55 = 55%)"), gmIn)),
          h("div", { class: "osh-row" }, h("span"), h("button", {
            type: "button", class: "btn primary",
            onclick: () => {
              if (!nameIn.value.trim()) { toast("Enter a brand name first.", "warn"); return; }
              form.name = nameIn.value.trim();
              form.slug = slugIn.value.trim();
              form.store_url = urlIn.value.trim();
              form.currency = curSel.value;
              form.gross_margin = gmIn.value || "0.55";
              step = 2;
              draw();
            },
          }, "Next: Connect Keys →")));
      } else if (step === 2) {
        const metaTok = h("input", { class: "field", type: "password", value: form.META_ACCESS_TOKEN, placeholder: "Optional — can add later in Control Plane" });
        const metaAcc = h("input", { class: "field", value: form.META_AD_ACCOUNT_ID, placeholder: "act_1234567890" });
        const gemKey = h("input", { class: "field", type: "password", value: form.GEMINI_API_KEY, placeholder: "Powers Vector Simulator & Creative DNA" });
        const shopDom = h("input", { class: "field", value: form.SHOPIFY_STORE_DOMAIN, placeholder: "store.myshopify.com" });
        const shopTok = h("input", { class: "field", type: "password", value: form.SHOPIFY_ACCESS_TOKEN, placeholder: "shpat_..." });
        card.append(
          h("div", { class: "osh-card-h" }, h("h3", null, "Step 2 · Credentials (Private Brand .env)"), h("span", { class: "osh-sub" }, "Stored locally per brand — never exposed in GET responses")),
          h("div", { class: "osh-form-grid" },
            h("div", { class: "cc-field" }, h("label", null, "Meta Access Token"), metaTok),
            h("div", { class: "cc-field" }, h("label", null, "Meta Ad Account ID"), metaAcc),
            h("div", { class: "cc-field" }, h("label", null, "Gemini API Key"), gemKey),
            h("div", { class: "cc-field" }, h("label", null, "Shopify Domain"), shopDom),
            h("div", { class: "cc-field" }, h("label", null, "Shopify Admin Token"), shopTok)),
          h("div", { class: "osh-row" },
            h("button", { type: "button", class: "btn line", onclick: () => { step = 1; draw(); } }, "← Back"),
            h("button", {
              type: "button", class: "btn primary",
              onclick: () => {
                form.META_ACCESS_TOKEN = metaTok.value.trim();
                form.META_AD_ACCOUNT_ID = metaAcc.value.trim();
                form.GEMINI_API_KEY = gemKey.value.trim();
                form.SHOPIFY_STORE_DOMAIN = shopDom.value.trim();
                form.SHOPIFY_ACCESS_TOKEN = shopTok.value.trim();
                step = 3;
                draw();
              },
            }, "Next: Review & Launch →")));
      } else if (step === 3) {
        const keyCount = ["META_ACCESS_TOKEN", "META_AD_ACCOUNT_ID", "GEMINI_API_KEY", "SHOPIFY_STORE_DOMAIN", "SHOPIFY_ACCESS_TOKEN"].filter((k) => form[k]).length;
        card.append(
          h("div", { class: "osh-card-h" }, h("h3", null, "Step 3 · Launch Brand Workspace"), h("span", { class: "osh-sub" }, "Auto-creates workspace, Brand Brain, and Specialist → Orchestrator → Comms agents")),
          h("div", { class: "osh-kpis" },
            h("div", { class: "osh-kpi" }, h("span", null, "Brand"), h("b", null, form.name)),
            h("div", { class: "osh-kpi" }, h("span", null, "Currency"), h("b", null, form.currency)),
            h("div", { class: "osh-kpi" }, h("span", null, "Gross Margin"), h("b", { class: "num" }, `${Math.round(parseFloat(form.gross_margin || 0.55) * 100)}%`)),
            h("div", { class: "osh-kpi" }, h("span", null, "Keys Ready"), h("b", { class: "num" }, String(keyCount)))),
          h("div", { class: "osh-row" },
            h("button", { type: "button", class: "btn line", onclick: () => { step = 2; draw(); } }, "← Back"),
            h("button", {
              type: "button", class: "btn primary",
              onclick: async (ev) => {
                const btn = ev.currentTarget;
                btn.disabled = true; btn.textContent = "Bootstrapping…";
                try {
                  result = await api("/api/desk/os/onboard", {
                    method: "POST",
                    body: {
                      name: form.name,
                      slug: form.slug,
                      store_url: form.store_url,
                      currency: form.currency,
                      gross_margin: parseFloat(form.gross_margin) || 0.55,
                      env: {
                        META_ACCESS_TOKEN: form.META_ACCESS_TOKEN,
                        META_AD_ACCOUNT_ID: form.META_AD_ACCOUNT_ID,
                        GEMINI_API_KEY: form.GEMINI_API_KEY,
                        SHOPIFY_STORE_DOMAIN: form.SHOPIFY_STORE_DOMAIN,
                        SHOPIFY_ACCESS_TOKEN: form.SHOPIFY_ACCESS_TOKEN,
                      },
                    },
                  });
                  step = 4;
                  toast(`Onboarded ${result.name}!`, "ok");
                  draw();
                } catch (e) {
                  toast(e.message, "err");
                  btn.disabled = false; btn.textContent = "Create Brand Workspace";
                }
              },
            }, "Create Brand Workspace")));
      } else {
        card.append(
          h("div", { class: "osh-card-h" }, h("h3", null, `Workspace Ready · ${result?.name || form.name}`), h("span", { class: "osh-tag" }, result?.brand_id || "")),
          h("ul", { style: { margin: 0, paddingLeft: "18px", fontSize: "13px", lineHeight: "1.7" } },
            (result?.steps_completed || []).map((s) => h("li", null, s))),
          h("div", { class: "osh-acts" },
            h("button", {
              type: "button", class: "btn primary",
              onclick: async () => {
                await api("/api/brands/switch", { method: "POST", body: { brand: result.brand_id } });
                location.hash = "#control-center";
                location.reload();
              },
            }, "Switch to New Brand →"),
            h("a", { class: "btn line", href: "#agency-matrix" }, "View Agency Matrix")));
      }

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
      about: "Interactive Brand → Funnel → Campaign → Ad Set → Creative Format tree with spend share, ROAS, profit, and inline actions.",
    },
    {
      id: "agency-matrix",
      label: "Agency Matrix",
      icon: ICO_MATRIX,
      render: renderAgencyMatrix,
      keywords: "agency portfolio multi brand switch client health matrix",
      about: "Single portfolio view across every client workspace with 30d ROAS, broken connectors, pending P0 actions, and 1-click brand switching.",
    },
    {
      id: "onboarding",
      label: "Brand Setup Wizard",
      icon: ICO_WIZ,
      render: renderOnboarding,
      keywords: "onboard setup wizard new brand zero cli create workspace",
      about: "3-minute zero-CLI onboarding wizard to launch a new brand workspace, save credentials, seed Brand Brain, and start the Agent OS loop.",
    }
  );
})();
