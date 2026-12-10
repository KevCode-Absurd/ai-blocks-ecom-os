/* Plan next (PRD-buyer-desk.md 5.4): what to launch next, from the whole account's history (the last 365 days), on
   all days, sale days or other days. Four blocks, each a ranked bar chart per dimension, the takeaway and "next":
   Who (audiences, funnel, age and gender, gender, regions), Where (placements), What (formats, lengths, angles,
   hooks, talent, shots, offers, production), How (CBO or ABO, ads per ad set, ad sets per campaign, launch budget,
   budget steps). Then what was never tried and how fast winners fade. The two briefs open from the header: the
   creative brief for the design team and the client brief, each with Copy, Download (.md) and Write with AI.
   Reads GET /api/desk/plan, /api/desk/plan/brief?kind=creative|client. Writes POST /api/desk/plan/brief {kind, ai} (editor).
   Styles: screens/plan.css (prefix pn-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4 3 6.5v13.5L9 17.5l6 2.5 6-2.5V4L15 6.5z"/><path d="M9 4v13.5M15 6.5V20"/></svg>';
  const SPARK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/></svg>';
  const ABOUT = "What to launch next, from the account's last 365 days: who to aim at, where to show, what to make and how to set it up. Sale days and other days can be read apart.";
  const HELP = {
    who: "Who buys: audience types, funnel stage, age, gender and regions, ranked by your goal metric. [[audiences]]",
    where: "Where the ads showed, and which placements to keep or leave out. [[placements]]",
    what: "What to make: formats, lengths, angles, hooks, talent, shots and offers that sold. [[creative-elements]]",
    how: "How to set it up: budget type, ads per ad set, launch budget and budget steps. [[structure]]",
  };
  const SHORT = { audiences: "Audience", funnel: "Funnel", age_gender: "Age", gender: "Gender", regions: "Region", placements: "Placement",
    formats: "Format", lengths: "Length", angle: "Angle", hook_type: "Hook", talent: "Talent", v2_shot_type: "Shot", model_product: "Model or product",
    offer_type: "Offer", production: "Production", budget_level: "CBO or ABO", ads_per_adset: "Ads per ad set", adsets_per_campaign: "Ad sets",
    launch_budget: "Launch budget", scale_step: "Budget step" };
  const CONF = { strong: "Strong", likely: "Likely", early: "Early" };
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const S = {
    el: null, ctx: null, period: "all", token: 0, redraw: [], view: "studio",
    planData: null, studio: null, studioBusy: "", genObj: "roas", genNote: "", cardBusy: {},
    visibleCount: 5, filterFmt: "all", filterStage: "all", filterLp: "all", filterTab: "active",
  };

  const x2 = (v) => (ok(v) ? (+v).toFixed(2) + "×" : "—");
  function mfmt(metric) {
    if (metric === "cpa") return (v) => (ok(v) ? fmt.inr(v) : "—");
    if (metric === "held_share" || metric === "share") return (v) => (ok(v) ? fmt.pct(v) : "—");
    return x2;
  }
  const metricWord = (m) => ({ roas: "ROAS", poas: "POAS", cpa: "Cost per purchase", held_share: "Held ROAS", share: "Share of spend" }[m] || m);
  const better = (m, v, b) => ok(v) && ok(b) && (m === "cpa" ? +v < +b : +v > +b);

  /* ---------------------------------------------------------------- render */
  async function render(el, ctx) {
    S.el = el; S.ctx = ctx;
    const my = ++S.token;
    K.pageInfo({ title: "Plan next", body: ABOUT, more: "plan-next" });
    K.skeleton(el, "dashboard");
    let d, st;
    try {
      [d, st] = await Promise.all([
        ctx.api("/api/desk/plan"),
        ctx.api("/api/desk/studio/state").catch(() => ({ analysis: null, campaigns: [], archived_campaigns: [], existing_vs_new: null, landing_pages: null, models: null })),
      ]);
    } catch (e) {
      if (my !== S.token) return;
      el.replaceChildren();
      K.emptyState(el, { art: "chart", title: e.message || "The plan did not load.", action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    S.planData = d;
    S.studio = st;
    S.genObj = (st && st.objective) || S.genObj || "roas";
    if (!d.periods[S.period]) S.period = "all";
    drawRoot();
  }

  function drawRoot() {
    const el = S.el, d = S.planData;
    if (!el || !d) return;
    S.redraw = [];
    const viewSeg = K.seg([
      { value: "studio", label: "Creative Studio" },
      { value: "patterns", label: "Account Patterns" },
    ], S.view, (v) => { S.view = v; drawRoot(); }, { small: true });
    const topNav = h("div", { class: "pn-vbar" },
      viewSeg.el,
      h("span", { class: "grow" }),
      h("a", { href: "#playbooks", class: "btn line sm" }, "13 Playbooks →"),
      h("a", { href: "#launch", class: "btn line sm" }, "Launch →"));

    if (S.view === "studio") {
      el.replaceChildren(topNav, renderStudio());
      return;
    }

    el.replaceChildren(topNav, header(d), periodBar(d));
    const blocks = Object.fromEntries((d.blocks || []).map((b) => [b.id, b]));
    const cards = [];
    if ((d.blueprints || []).length) cards.push(blueprintsCard(d));
    cards.push(...["who", "where", "what", "how"].filter((k) => blocks[k]).map((k) => blockCard(blocks[k], d)));
    if ((d.production_queue || []).length) cards.push(productionQueueCard(d));
    if (blocks.what) cards.push(gapsCard(blocks.what), fatigueCard(blocks.what, d));
    K.layout(el, "plan", cards);
  }

  /* ---------------------------------------------------------------- Creative Studio v6 */
  function safeUrl(u) {
    const s = String(u || "").trim();
    return /^https?:\/\//i.test(s) ? s : "";
  }

  function shortUrl(u) {
    const s = safeUrl(u);
    if (!s) return "";
    const clean = s.replace(/^https?:\/\/(www\.)?/i, "").replace(/\/$/, "");
    return clean.length > 52 ? clean.slice(0, 49) + "…" : clean;
  }

  function shortModelLabel(id) {
    const s = String(id || "").trim();
    if (!s) return "AI";
    const clean = s.replace(/^models\//i, "").replace(/-latest$/i, "");
    const toks = clean.split("-").filter(Boolean);
    const out = [];
    for (let i = 0; i < toks.length; i++) {
      const cur = toks[i], nxt = toks[i + 1];
      if (/^\d+$/.test(cur) && /^\d+$/.test(nxt) && cur.length <= 2 && nxt.length <= 2) {
        out.push(`${cur}.${nxt}`);
        i++;
      } else if (/^gpt$/i.test(cur)) {
        out.push("GPT");
      } else {
        out.push(cur.replace(/^[a-z]/, (c) => c.toUpperCase()));
      }
    }
    return out.join(" ");
  }

  function connLabel(conn) {
    if (!conn) return "";
    if (conn === "plan") return "your plan";
    if (conn === "api") return "API key";
    return String(conn);
  }

  function normLpType(val) {
    const s = String(val || "").toLowerCase();
    if (!s) return "";
    if (s.includes("home") || s.includes("general")) return "homepage_general";
    if (s.includes("cat") || s.includes("coll")) return "category_collection";
    if (s.includes("pdp") || s.includes("prod")) return "product_pdp";
    if (s.includes("sale") || s.includes("event") || s.includes("promo") || s.includes("offer")) return "sale_event_lp";
    return "search_or_other";
  }

  function lpTypeLabel(type, explicit) {
    if (explicit) return explicit;
    return {
      homepage_general: "Homepage / General",
      category_collection: "Category / Collection",
      product_pdp: "Product Page (PDP)",
      sale_event_lp: "Sale / Event LP",
      search_or_other: "Other Page",
    }[normLpType(type)] || "Landing Page";
  }

  function normFmtKind(c) {
    const fk = String(c.format_kind || "").toLowerCase();
    if (fk === "video" || fk === "static" || fk === "carousel") return fk;
    const f = String(c.format || "").toLowerCase();
    if (f.includes("carousel")) return "carousel";
    if (f.includes("video") || f.includes("reel") || f.includes("ugc") || f.includes("motion")) return "video";
    if (f.includes("static") || f.includes("image") || f.includes("single")) return "static";
    return fk || "";
  }

  function studioBriefModelInfo() {
    const m = (S.studio && S.studio.models && S.studio.models.brief) || {};
    const id = m.model || "claude-opus-5-5";
    return { id, label: shortModelLabel(id), connection: m.connection || "", provider: m.provider || "" };
  }

  function studioAnalysisModelInfo() {
    const st = S.studio || {};
    const m = (st.models && st.models.analysis) || {};
    const id = m.model || st.generation_model || (st.analysis && st.analysis.analysis_model) || "gemini-4-hydrogen";
    return { id, label: shortModelLabel(id), connection: m.connection || "", provider: m.provider || "" };
  }

  function syncCampaignInStore(camp, patch) {
    if (!camp) return;
    if (patch && typeof patch === "object") Object.assign(camp, patch);
    if (!S.studio) return;
    for (const key of ["campaigns", "archived_campaigns"]) {
      const arr = S.studio[key];
      if (!Array.isArray(arr)) continue;
      const idx = arr.findIndex((x) => x.id === camp.id);
      if (idx >= 0) arr[idx] = { ...arr[idx], ...(patch || {}) };
    }
  }

  function mdToClipboardHtml(text, title) {
    const wrap = h("div", { style: { fontFamily: "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif", fontSize: "14px", lineHeight: "1.6", color: "#111318" } });
    const rendered = md(text);
    rendered.querySelectorAll("h2, h3, h4, h5").forEach((hd) => {
      const sz = hd.tagName === "H2" ? "20px" : hd.tagName === "H3" ? "16px" : "14px";
      hd.setAttribute("style", `margin:18px 0 8px;font-size:${sz};font-weight:700;color:#111318;`);
    });
    rendered.querySelectorAll("p").forEach((p) => p.setAttribute("style", "margin:0 0 10px;"));
    rendered.querySelectorAll("ul, ol").forEach((l) => l.setAttribute("style", "margin:0 0 10px;padding-left:22px;"));
    rendered.querySelectorAll("li").forEach((li) => li.setAttribute("style", "margin:3px 0;"));
    rendered.querySelectorAll("blockquote").forEach((bq) => bq.setAttribute("style", "margin:10px 0;padding:8px 12px;border:1px solid #d8dde6;border-radius:6px;background:#f4f5f9;color:#373b44;"));
    rendered.querySelectorAll("code").forEach((cd) => cd.setAttribute("style", "padding:1px 5px;border-radius:4px;background:#f1f3f7;font-family:monospace;font-size:12.5px;"));
    rendered.querySelectorAll("a").forEach((a) => a.setAttribute("style", "color:#4b56d2;text-decoration:underline;"));
    rendered.querySelectorAll("hr").forEach((hr) => hr.setAttribute("style", "border:0;border-top:1px solid #d8dde6;margin:16px 0;"));
    rendered.querySelectorAll("table").forEach((t) => t.setAttribute("style", "border-collapse:collapse;width:100%;margin:12px 0;font-size:13px;"));
    rendered.querySelectorAll("th").forEach((th) => th.setAttribute("style", "border:1px solid #d0d5dd;padding:7px 10px;background:#f4f5f7;text-align:left;font-weight:600;"));
    rendered.querySelectorAll("td").forEach((td) => td.setAttribute("style", "border:1px solid #d0d5dd;padding:7px 10px;text-align:left;vertical-align:top;"));
    if (title && !/^#\s+/m.test(String(text || "").trim())) {
      wrap.append(h("h1", { style: { margin: "0 0 12px", fontSize: "22px", fontWeight: "700", color: "#111318" } }, title));
    }
    wrap.append(rendered);
    return wrap.outerHTML;
  }

  async function copyFormattedBrief(mdText, htmlOverride, title) {
    const plain = String(mdText || "");
    const htmlStr = htmlOverride || mdToClipboardHtml(plain, title);
    try {
      if (navigator.clipboard && typeof navigator.clipboard.write === "function" && typeof ClipboardItem === "function") {
        await navigator.clipboard.write([
          new ClipboardItem({
            "text/html": new Blob([htmlStr], { type: "text/html" }),
            "text/plain": new Blob([plain], { type: "text/plain" }),
          }),
        ]);
        return true;
      }
    } catch (e) { /* fall through to plain text */ }
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(plain);
        return true;
      }
    } catch (e) { /* fall through to textarea */ }
    const t = h("textarea", { style: { position: "fixed", opacity: "0", top: "0", left: "0" } }, plain);
    document.body.append(t); t.select();
    let copied = false;
    try { copied = document.execCommand("copy"); } catch (e2) { copied = false; }
    t.remove();
    return copied;
  }

  function printBriefPdf(mdText, camp) {
    const w = window.open("", "_blank");
    if (!w) { K.toast("Allow popups to print or save PDF, or use Download (.md).", "warn"); return; }
    const escTitle = String(camp.title || "Campaign Brief").replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]));
    const subParts = [camp.format, camp.category_or_product, camp.stage, camp.daily_budget ? `${fmt.inr(camp.daily_budget)}/day` : null].filter(Boolean).join(" · ");
    const escSub = subParts.replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]));
    const bodyHtml = mdToClipboardHtml(mdText, "");
    w.document.open();
    w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${escTitle}</title><style>
      @page { margin: 16mm 18mm; }
      body { margin:0; padding:24px 32px; max-width:820px; margin-inline:auto; font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif; font-size:13.5px; line-height:1.6; color:#111318; background:#fff; }
      header { padding-bottom:12px; margin-bottom:18px; border-bottom:1px solid #e2e6ee; }
      header h1 { margin:0 0 4px; font-size:21px; line-height:1.25; }
      header p { margin:0; font-size:12.5px; color:#5c616e; }
      @media print { body { padding:0; max-width:none; } }
    </style></head><body><header><h1>${escTitle}</h1><p>${escSub}</p></header>${bodyHtml}</body></html>`);
    w.document.close();
    setTimeout(() => { try { w.focus(); w.print(); } catch (e) { /* ignore */ } }, 180);
  }

  function openStudioBrief(camp, opts = {}) {
    let closeDrawer = () => {};
    let currentMd = camp.brief_md || "";
    let busy = false;
    const defModel = studioBriefModelInfo();

    const sub = [camp.format, camp.category_or_product, camp.stage ? `${camp.stage} · ${camp.audience_preset || ""}`.replace(/ · $/, "") : null].filter(Boolean).join(" · ");
    closeDrawer = UI.drawer({
      title: `Campaign Brief · ${camp.title}`,
      sub,
      width: "min(860px, 100vw)",
      body: (el) => {
        const metaLeft = h("div", { class: "pn-bmeta-l" });
        const regenBtn = h("button", { type: "button", class: "btn line sm" }, "Regenerate Brief");
        const cfgLink = h("a", { href: "#settings", class: "pn-cs-mlnk", onclick: () => closeDrawer() }, "Change model →");
        const metaBar = h("div", { class: "pn-bmeta" }, metaLeft, h("div", { class: "pn-bmeta-r" }, regenBtn, cfgLink));

        const copyBtn = h("button", { type: "button", class: "btn primary sm" }, "Copy Brief (Formatted)");
        const gdocBtn = h("button", { type: "button", class: "btn line sm" }, safeUrl(camp.gdoc_url) ? "Open Google Doc ↗" : "Create Google Doc ↗");
        const dlBtn = h("button", { type: "button", class: "btn line sm" }, "Download (.md)");
        const pdfBtn = h("button", { type: "button", class: "btn line sm" }, "Print / Save PDF");
        const toolsBar = h("div", { class: "pn-btools" }, copyBtn, gdocBtn, dlBtn, pdfBtn);

        const statusNote = h("div", { class: "pn-bnote", hidden: true });
        const doc = h("article", { class: "pn-md pn-cs-briefdoc" });
        el.append(metaBar, toolsBar, statusNote, doc);

        const syncControls = () => {
          const ready = !!currentMd && !busy;
          copyBtn.disabled = !ready;
          gdocBtn.disabled = !ready;
          dlBtn.disabled = !ready;
          pdfBtn.disabled = !ready;
          regenBtn.disabled = busy;
          gdocBtn.textContent = safeUrl(camp.gdoc_url) ? "Open Google Doc ↗" : "Create Google Doc ↗";

          const mId = camp.brief_model || defModel.id;
          const mLabel = shortModelLabel(mId);
          const cLbl = connLabel(camp.brief_connection || (camp.brief_provider === defModel.provider ? defModel.connection : "") || defModel.connection);
          const secLbl = ok(camp.brief_seconds) && +camp.brief_seconds > 0 ? `${(+camp.brief_seconds).toFixed(1)}s` : "";
          const parts = [mLabel, cLbl, secLbl].filter(Boolean);
          metaLeft.replaceChildren(...[
            h("span", { class: "pn-cs-mpill" }, busy ? `Writing with ${defModel.label}…` : parts.join(" · ")),
            !busy && camp.brief_ai === false ? h("small", { class: "muted" }, "Template fallback") : null,
          ].filter(Boolean));
        };

        const renderBody = () => {
          syncControls();
          if (!currentMd) {
            doc.replaceChildren(h("p", { class: "pn-muted" }, "No brief generated yet."));
            return;
          }
          statusNote.hidden = true;
          doc.replaceChildren(md(currentMd));
        };

        const generate = async (regenerate) => {
          busy = true;
          syncControls();
          statusNote.hidden = true;
          doc.replaceChildren(
            h("div", { class: "pn-cs-prog" },
              h("i", { class: "pn-cs-dot" }),
              h("span", null, `${regenerate ? "Regenerating" : "Generating"} deep brief with ${defModel.label} (reading all 13 Playbooks + reference creatives)…`)),
            h("div", { style: { marginTop: "14px" } })
          );
          K.skeleton(doc.lastChild, 7);
          try {
            const r = await S.ctx.api("/api/desk/studio/brief", {
              method: "POST",
              body: { campaign_id: camp.id, regenerate: !!regenerate, use_ai: true },
            });
            if (r.error && !r.brief_md) throw new Error(r.error);
            currentMd = r.brief_md || (r.campaign && r.campaign.brief_md) || "";
            const patch = {
              ...(r.campaign || {}),
              brief_md: currentMd,
              brief_model: r.model || (r.campaign && r.campaign.brief_model) || defModel.id,
              brief_provider: r.provider || (r.campaign && r.campaign.brief_provider) || defModel.provider,
              brief_connection: r.connection || defModel.connection,
              brief_seconds: r.seconds != null ? r.seconds : (r.campaign && r.campaign.brief_seconds),
              brief_ai: r.ai != null ? r.ai : (r.campaign && r.campaign.brief_ai),
            };
            if (regenerate && !(r.campaign && r.campaign.gdoc_url)) patch.gdoc_url = "";
            syncCampaignInStore(camp, patch);
            busy = false;
            renderBody();
            if (r.error) {
              statusNote.hidden = false;
              statusNote.textContent = `Note: ${r.error}`;
            }
            drawRoot();
          } catch (e) {
            busy = false;
            syncControls();
            const retry = h("button", { type: "button", class: "btn line sm", onclick: () => generate(regenerate) }, "Try again");
            doc.replaceChildren(
              h("div", { class: "pn-bnote" }, e.message || "Could not generate brief right now."),
              h("div", { class: "pn-btools" }, retry, h("a", { href: "#settings", class: "btn line sm", onclick: () => closeDrawer() }, "Check model in Settings →"))
            );
          }
        };

        regenBtn.addEventListener("click", () => generate(true));

        copyBtn.addEventListener("click", async () => {
          if (!currentMd) return;
          const okCopy = await copyFormattedBrief(currentMd, null, camp.title);
          if (okCopy) K.toast("Formatted brief copied — ready to paste into Google Docs, Notion, Slack, or Gmail.", "ok");
          else K.toast("Copy failed — use Download (.md).", "warn");
        });

        gdocBtn.addEventListener("click", async () => {
          if (!currentMd) return;
          if (safeUrl(camp.gdoc_url)) {
            window.open(camp.gdoc_url, "_blank", "noopener");
            return;
          }
          gdocBtn.disabled = true;
          gdocBtn.textContent = "Exporting to Google Docs…";
          try {
            const r = await S.ctx.api("/api/desk/studio/export_gdoc", { method: "POST", body: { campaign_id: camp.id } });
            if (r.mode === "google_doc" && safeUrl(r.url)) {
              syncCampaignInStore(camp, { gdoc_url: r.url, gdoc_id: r.doc_id || camp.gdoc_id || "" });
              window.open(r.url, "_blank", "noopener");
              K.toast("Google Doc created & opened!", "ok");
              drawRoot();
            } else {
              await copyFormattedBrief(r.markdown || currentMd, r.html || null, r.title || camp.title);
              window.open(safeUrl(r.url) || "https://docs.new", "_blank", "noopener");
              K.toast("Formatted brief copied! Press Ctrl+V in Google Docs to paste with full formatting.", "ok");
            }
          } catch (e) {
            K.toast(e.message || "Google Docs export failed — try Copy Brief (Formatted).", "err");
          } finally {
            syncControls();
          }
        });

        dlBtn.addEventListener("click", () => {
          if (!currentMd) return;
          const slug = String(camp.title || "brief").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 44) || "brief";
          const a = h("a", { href: URL.createObjectURL(new Blob([currentMd], { type: "text/markdown;charset=utf-8" })), download: `campaign-brief-${slug}.md` });
          document.body.append(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
        });

        pdfBtn.addEventListener("click", () => {
          if (!currentMd) return;
          printBriefPdf(currentMd, camp);
        });

        if (!currentMd || opts.regenerate) generate(!!opts.regenerate);
        else renderBody();
      },
    });
  }

  async function runAnalyze() {
    S.studioBusy = "Analyzing historical ads, visual elements & landing pages with Gemini (using your Playbook filters)…";
    drawRoot();
    try {
      const res = await S.ctx.api("/api/desk/studio/analyze", { method: "POST", body: {} });
      S.studio = await S.ctx.api("/api/desk/studio/state").catch(() => ({ ...(S.studio || {}), analysis: res }));
      K.toast(`Analyzed ${fmt.num(res.stats?.total_ads_analyzed || 0)} ads.`, "ok");
    } catch (e) { K.toast(e.message || "Analysis failed", "err"); }
    S.studioBusy = "";
    drawRoot();
  }

  async function runGenerate() {
    S.studioBusy = "Generating 18 diverse campaign & creative ideas from all 13 Playbooks & Gemini intelligence…";
    drawRoot();
    try {
      const res = await S.ctx.api("/api/desk/studio/generate", {
        method: "POST",
        body: { objective: S.genObj, note: (S.genNote || "").trim(), count: 18 },
      });
      S.studio = await S.ctx.api("/api/desk/studio/state");
      S.visibleCount = 5;
      S.filterTab = "active";
      S.filterFmt = "all";
      S.filterStage = "all";
      S.filterLp = "all";
      const n = (S.studio.campaigns || res.campaigns || []).length;
      K.toast(`Generated ${n} strategy & creative campaign ideas.`, "ok");
    } catch (e) { K.toast(e.message || "Generation failed", "err"); }
    S.studioBusy = "";
    drawRoot();
  }

  async function runReplenish() {
    S.studioBusy = "Generating a fresh campaign idea to add to your queue…";
    drawRoot();
    try {
      const r = await S.ctx.api("/api/desk/studio/replenish", { method: "POST", body: { count: 1 } });
      if (Array.isArray(r.campaigns)) S.studio = { ...(S.studio || {}), campaigns: r.campaigns };
      else S.studio = await S.ctx.api("/api/desk/studio/state");
      S.filterTab = "active";
      const addedTitle = r.added && r.added[0] && r.added[0].title;
      K.toast(addedTitle ? `Added fresh idea: "${addedTitle}"` : "Added a fresh idea to your queue.", "ok");
    } catch (e) { K.toast(e.message || "Could not add a fresh idea", "err"); }
    S.studioBusy = "";
    drawRoot();
  }

  async function markCampaignStatus(camp, status, autoReplenish = true) {
    S.cardBusy[camp.id] = status === "launched" ? "Marking launched & slotting fresh idea…" : status === "dismissed" ? "Dismissing & replacing…" : "Restoring to Active Queue…";
    drawRoot();
    try {
      const r = await S.ctx.api("/api/desk/studio/status", {
        method: "POST",
        body: { campaign_id: camp.id, status, auto_replenish: !!autoReplenish },
      });
      if (Array.isArray(r.campaigns) || Array.isArray(r.archived_campaigns)) {
        S.studio = {
          ...(S.studio || {}),
          campaigns: Array.isArray(r.campaigns) ? r.campaigns : (S.studio?.campaigns || []),
          archived_campaigns: Array.isArray(r.archived_campaigns) ? r.archived_campaigns : (S.studio?.archived_campaigns || []),
        };
      } else {
        S.studio = await S.ctx.api("/api/desk/studio/state");
      }
      if (status === "launched") {
        K.toast(r.replacement ? "Marked launched — a fresh idea took its place!" : "Marked as launched.", "ok");
      } else if (status === "dismissed") {
        K.toast(r.replacement ? "Dismissed — a fresh idea took its place!" : "Idea dismissed.", "ok");
      } else {
        K.toast("Restored to Active Queue.", "ok");
      }
    } catch (e) {
      K.toast(e.message || "Could not update campaign status", "err");
    } finally {
      delete S.cardBusy[camp.id];
      drawRoot();
    }
  }

  async function attachCreativeToCard(camp, files, driveUrl) {
    const uploads = [];
    S.cardBusy[camp.id] = driveUrl ? "Importing Drive asset & building campaign…" : `Uploading ${files.length} file(s) & building campaign…`;
    drawRoot();
    try {
      for (const f of (files || [])) {
        if (f.size > 120 * 1024 * 1024) { K.toast(`${f.name}: over 120 MB limit`, "err"); continue; }
        const data = await new Promise((resolve, reject) => {
          const fr = new FileReader();
          fr.onload = () => resolve(String(fr.result || ""));
          fr.onerror = () => reject(new Error("Could not read file"));
          fr.readAsDataURL(f);
        });
        const j = await S.ctx.api("/api/desk/launch/upload", { method: "POST", body: { name: f.name, type: f.type || "", data } });
        uploads.push(j.upload || j.file);
      }
      if (!uploads.length && !driveUrl) {
        K.toast("Drop a creative file or paste a Drive link first.", "err");
        delete S.cardBusy[camp.id];
        drawRoot();
        return;
      }
      const res = await S.ctx.api("/api/desk/studio/attach", {
        method: "POST",
        body: { campaign_id: camp.id, uploads, drive_url: driveUrl || undefined },
      });
      try { sessionStorage.setItem("aib-studio-proposal", JSON.stringify(res.proposal || {})); } catch (e) { /* private */ }
      K.toast(`Campaign ready for '${camp.title}' — opening Launch for 1-click publish.`, "ok");
      delete S.cardBusy[camp.id];
      location.hash = "#launch";
    } catch (e) {
      K.toast(e.message || "Could not build campaign from creative", "err");
      delete S.cardBusy[camp.id];
      drawRoot();
    }
  }

  async function sendIdeaToCreativeDesk(camp) {
    S.cardBusy[camp.id] = "Sending to Creative Desk…";
    drawRoot();
    try {
      const res = await S.ctx.api("/api/desk/creative/from_idea", {
        method: "POST",
        body: { idea: camp },
      });
      K.toast(`Sent '${camp.title}' to Creative Desk (${res.target || "creative"}).`, "ok");
      S.ctx.go(res.redirect_hash || "#creative-video");
    } catch (e) {
      K.toast(e.message || "Could not send to Creative Desk", "err");
    } finally {
      delete S.cardBusy[camp.id];
      if (S.el && S.el.isConnected) drawRoot();
    }
  }

  function renderLandingPageInsight(lp) {
    if (!lp || (!lp.summary_line && !(lp.by_type || []).length && !(lp.untested_types || []).length)) return null;
    const pills = [];
    for (const row of (lp.by_type || []).slice(0, 4)) {
      const lbl = row.label || lpTypeLabel(row.lp_type || row.type);
      const bits = [ok(row.roas) ? `${x2(row.roas)} ROAS` : null, ok(row.aov) && +row.aov > 0 ? `AOV ${fmt.inr(row.aov)}` : null].filter(Boolean);
      if (bits.length) pills.push(h("span", { class: "pn-cs-pill num" }, h("b", null, lbl), ` · ${bits.join(" · ")}`));
    }
    for (const u of (lp.untested_types || []).slice(0, 2)) {
      const lbl = typeof u === "string" ? lpTypeLabel(u) : (u.label || lpTypeLabel(u.lp_type || u.type));
      pills.push(h("span", { class: "pn-cs-pill gap" }, `Gap: ${lbl} untested`));
    }
    return h("div", { class: "pn-cs-lpban" },
      h("div", { class: "pn-cs-lpban-h" },
        h("strong", null, "Landing Page Routing Insight (Playbook #13)"),
        h("a", { href: "#playbooks", class: "pn-cs-mlnk" }, "View Playbook #13 →")),
      lp.summary_line ? h("p", { class: "pn-cs-exec" }, lp.summary_line) : null,
      pills.length ? h("div", { class: "pn-cs-badges" }, pills) : null);
  }

  function renderStudioCard(c, idx, briefModel) {
    const av = c.avatar || {};
    const sc = c.bare_bones_script || {};
    const lp = c.suggested_landing_page || null;
    const refs = (c.reference_creatives || []).filter(Boolean);
    const busyMsg = S.cardBusy[c.id];
    const isArchived = c.status === "launched" || c.status === "dismissed";

    const statusLabel = { planned: "Planned", brief_sent: "Brief Ready", creative_ready: "Creative Ready", launched: "Launched", dismissed: "Dismissed" }[c.status] || "Planned";
    const formatText = c.aspect_ratio && c.format && !String(c.format).includes(c.aspect_ratio) ? `${c.format} (${c.aspect_ratio})` : (c.format || "Creative");
    const avDemo = [av.gender ? String(av.gender).replace(/^./, (x) => x.toUpperCase()) : "", av.age_range || ""].filter(Boolean).join(" ");
    const optLabel = c.optimization_label || (c.optimization_goal === "OFFSITE_CONVERSIONS" ? "Max Conversions" : "Max Value");
    const pitch = c.one_line_hook || c.why_it_will_win || "";

    // Suggested Landing Page strip
    let lpStrip = null;
    if (lp && (lp.url || lp.utm_url || lp.lp_type || lp.why)) {
      const lpHref = safeUrl(lp.url || lp.utm_url);
      const lpCanon = normLpType(lp.lp_type);
      lpStrip = h("div", { class: "pn-cs-lp" },
        h("div", { class: "pn-cs-lprow" },
          h("span", { class: "pn-cs-lbl" }, "Landing Page"),
          h("span", { class: ["pn-cs-lptag", lpCanon] }, lpTypeLabel(lp.lp_type, lp.lp_type_label)),
          ok(lp.lp_roas) && +lp.lp_roas > 0 ? h("span", { class: "pn-cs-lpm num" }, `${x2(lp.lp_roas)} ROAS`) : null,
          ok(lp.lp_aov) && +lp.lp_aov > 0 ? h("span", { class: "pn-cs-lpm num" }, `AOV ${fmt.inr(lp.lp_aov)}`) : null,
          lpHref ? h("a", { href: lpHref, target: "_blank", rel: "noopener", class: "pn-cs-lpurl", title: lpHref },
            `${lp.title || shortUrl(lpHref)} ↗`) : (lp.title ? h("span", { class: "pn-cs-lpurl muted" }, lp.title) : null)),
        lp.why ? h("p", { class: "pn-cs-lpwhy" }, lp.why) : null);
    }

    // Reference Creatives strip
    let refsStrip = null;
    if (refs.length) {
      refsStrip = h("div", { class: "pn-cs-refs" },
        h("span", { class: "pn-cs-lbl" }, refs.length === 1 ? "Reference Creative" : "Reference Creatives"),
        h("div", { class: "pn-cs-reflist" }, refs.slice(0, 3).map((ref) => {
          const thumbSrc = safeUrl(ref.thumbnail_url) || safeUrl(ref.image_url);
          const primaryHref = safeUrl(ref.destination_url) || safeUrl(ref.image_url);
          const imgHref = safeUrl(ref.image_url);
          const metrics = [
            ok(ref.roas) ? `${x2(ref.roas)} ROAS` : null,
            ok(ref.spend) && +ref.spend > 0 ? fmt.inr(ref.spend) : null,
            ok(ref.purchases) && +ref.purchases > 0 ? `${fmt.num(ref.purchases)} orders` : null,
          ].filter(Boolean).join(" · ");
          let imgEl = null;
          if (thumbSrc) {
            imgEl = h("img", { class: "pn-cs-rthumb", src: thumbSrc, alt: "", loading: "lazy", hidden: true });
            imgEl.addEventListener("load", () => { if (imgEl.naturalWidth > 0) imgEl.hidden = false; else imgEl.remove(); });
            imgEl.addEventListener("error", () => { imgEl.remove(); });
          }
          const nameNode = primaryHref
            ? h("a", { href: primaryHref, target: "_blank", rel: "noopener", class: "pn-cs-rname", title: ref.ad_name || primaryHref }, `${ref.ad_name || ref.headline || "Proven creative"} ↗`)
            : h("span", { class: "pn-cs-rname" }, ref.ad_name || ref.headline || "Proven creative");
          return h("div", { class: "pn-cs-ref" },
            imgEl,
            h("div", { class: "pn-cs-rbody" },
              h("div", { class: "pn-cs-rtop" },
                nameNode,
                imgHref && imgHref !== primaryHref ? h("a", { href: imgHref, target: "_blank", rel: "noopener", class: "pn-cs-rimglnk" }, "Preview ↗") : null),
              metrics ? h("div", { class: "pn-cs-rmet num" }, metrics, ref.format ? ` · ${ref.format}` : "") : null,
              ref.why_relevant ? h("div", { class: "pn-cs-rwhy", title: ref.why_relevant }, ref.why_relevant) : null));
        })));
    }

    // Collapsible Strategy Preview (Avatar, Elements, Flexible Concept Outline)
    const beats = [
      ["0–3s Hook", sc.hook_0_3s],
      ["3–12s Story / Product", sc.body_3_12s],
      ["12–20s Proof & Offer", sc.proof_offer_12_20s],
      ["End CTA", sc.cta_end],
    ].filter(([, v]) => v);
    const onScreen = Array.isArray(sc.on_screen_text) ? sc.on_screen_text.filter(Boolean).join(" · ") : (sc.on_screen_text || "");
    const previewDetails = h("details", { class: "pn-cs-scr" },
      h("summary", null, "Strategy preview: avatar, winning elements & flexible concept outline"),
      h("div", { class: "pn-cs-prev" },
        c.why_it_will_win && c.why_it_will_win !== pitch ? h("p", { class: "pn-cs-why" }, c.why_it_will_win) : null,
        h("div", { class: "pn-cs-meta2" },
          h("div", { class: "pn-cs-avb" },
            h("small", { class: "pn-cs-lbl" }, "Customer Avatar"),
            h("strong", null, `${av.name || "Core Buyer"}${avDemo ? ` · ${avDemo}` : ""}`),
            av.psychographics ? h("p", null, av.psychographics) : null,
            av.core_desire ? h("small", { class: "muted" }, h("b", null, "Desire: "), av.core_desire) : null,
            (av.key_objection || av.main_objection) ? h("small", { class: "muted" }, h("b", null, "Overcome: "), av.key_objection || av.main_objection) : null),
          h("div", { class: "pn-cs-elb" },
            h("small", { class: "pn-cs-lbl" }, "Winning Elements & Guardrails"),
            (c.winning_elements || []).length ? h("div", { class: "pn-cs-tags" }, (c.winning_elements || []).map((t) => h("span", { class: "pn-cs-tag win" }, t))) : null,
            (c.avoid_elements || []).length ? h("div", { class: "pn-cs-tags" }, (c.avoid_elements || []).map((t) => h("span", { class: "pn-cs-tag lose" }, `Avoid: ${t}`))) : null)),
        (sc.visual_direction || beats.length || onScreen || (sc.starter_headlines || []).length) ? h("div", { class: "pn-cs-outline" },
          h("small", { class: "pn-cs-lbl" }, `Flexible Concept Outline${c.angle ? ` · ${c.angle}` : ""}`),
          sc.visual_direction ? h("p", { class: "pn-cs-vdir" }, h("b", null, "Visual direction: "), sc.visual_direction) : null,
          beats.length ? h("ol", { class: "pn-cs-beats" }, beats.map(([k, v]) => h("li", null, h("b", null, `${k}: `), v))) : null,
          onScreen ? h("p", { class: "pn-cs-vdir" }, h("b", null, "On-screen text ideas: "), onScreen) : null,
          (sc.starter_headlines || []).length ? h("div", { class: "pn-cs-hls" },
            h("small", { class: "muted" }, "Starter headlines: "),
            ...(sc.starter_headlines || []).map((hl) => h("span", { class: "pn-cs-pill" }, hl))) : null) : null));

    // Action Footer: Brief CTA + Google Doc + Mark Launched & Replace + Compact Dropzone/Drive
    const briefBtnLabel = c.brief_md
      ? `✓ Open Full Brief${c.brief_model ? ` (${shortModelLabel(c.brief_model)})` : ""}`
      : `Generate Full Brief (${briefModel.label})`;
    const briefBtn = h("button", {
      type: "button",
      class: c.brief_md ? "btn line sm pn-cs-bready" : "btn primary sm",
      disabled: !!busyMsg,
      onclick: () => openStudioBrief(c),
    }, briefBtnLabel);

    const creativeBtn = h("button", {
      type: "button",
      class: "btn line sm",
      disabled: !!busyMsg,
      title: "Send this campaign idea to Creative Desk (Video, Static, or Influencers)",
      onclick: () => sendIdeaToCreativeDesk(c),
    }, "Send to Creative Desk →");

    const gdocLink = safeUrl(c.gdoc_url)
      ? h("a", { href: c.gdoc_url, target: "_blank", rel: "noopener", class: "btn line sm" }, "Google Doc ↗")
      : null;

    const statusActions = isArchived
      ? [h("button", { type: "button", class: "btn line sm", disabled: !!busyMsg, onclick: () => markCampaignStatus(c, "planned", false) }, "Restore to Queue")]
      : [
          h("button", { type: "button", class: "btn line sm", disabled: !!busyMsg, onclick: () => markCampaignStatus(c, "launched", true) }, "Mark Launched & Replace"),
          h("button", { type: "button", class: "btn text sm pn-cs-dimbtn", disabled: !!busyMsg, title: "Dismiss & replace with a fresh idea", onclick: () => markCampaignStatus(c, "dismissed", true) }, "Dismiss"),
        ];

    const fInp = h("input", { type: "file", multiple: true, accept: "image/*,video/*,.jpg,.jpeg,.png,.webp,.gif,.avif,.heic,.heif,.bmp,.mp4,.mov,.m4v,.webm,.mkv,.avi,.mpeg,.mpg,.3gp,.wmv,.flv", hidden: true });
    fInp.addEventListener("change", () => { if (fInp.files && fInp.files.length) attachCreativeToCard(c, Array.from(fInp.files), ""); fInp.value = ""; });
    const drvInp = h("input", { class: "field sm pn-cs-drv", type: "url", placeholder: "Paste Drive link…" });
    const dropEl = h("div", {
      class: "pn-cs-drop compact",
      ondragover: (e) => { e.preventDefault(); dropEl.classList.add("over"); },
      ondragleave: () => dropEl.classList.remove("over"),
      ondrop: (e) => { e.preventDefault(); dropEl.classList.remove("over"); if (e.dataTransfer?.files?.length) attachCreativeToCard(c, Array.from(e.dataTransfer.files), ""); },
      onclick: () => !busyMsg && fInp.click(),
    },
      h("strong", null, busyMsg || "Drop finished creative(s) → Launch"),
      h("small", { class: "muted" }, "Any image or video up to 120 MB"),
      fInp);

    const uploadRow = !isArchived ? h("div", { class: "pn-cs-fupload" },
      dropEl,
      h("div", { class: "pn-cs-drvrow" }, drvInp,
        h("button", { type: "button", class: "btn line sm", disabled: !!busyMsg, onclick: () => {
          const u = drvInp.value.trim();
          if (!u) { K.toast("Paste a Google Drive link first.", "err"); return; }
          attachCreativeToCard(c, [], u);
        } }, "Drive → Launch"))) : null;

    return h("article", { class: ["card pn-cs-card", isArchived && "archived"] },
      h("div", { class: "pn-cs-ch" },
        h("div", { class: "pn-cs-ct" },
          h("span", { class: "pn-cs-rank num" }, `#${c.rank || (idx + 1)}`),
          h("h3", null, c.title),
          c.strategy_track ? h("span", { class: "pn-cs-track" }, c.strategy_track) : null,
          h("span", { class: ["pn-cs-st", c.status || "planned"] }, statusLabel)),
        pitch ? h("p", { class: "pn-cs-hook" }, pitch) : null,
        h("div", { class: "pn-cs-badges" },
          h("span", { class: "pn-cs-pill" }, formatText),
          h("span", { class: "pn-cs-pill" }, `${c.stage || "TOF"} · ${c.audience_preset || "Broad"}${avDemo ? ` · ${avDemo}` : ""}`),
          h("span", { class: "pn-cs-pill num" }, `${c.budget_level || "ABO"} · ${fmt.inr(c.daily_budget)}/day · ${optLabel}`),
          h("span", { class: ["pn-cs-pill", c.launch_mode === "existing_campaign" ? "ex" : "new"] },
            c.launch_mode === "existing_campaign" ? `Existing: ${(c.target_campaign_name || "running").slice(0, 26)}` : "New Campaign"),
          c.category_or_product ? h("span", { class: "pn-cs-pill" }, c.category_or_product) : null)),
      lpStrip,
      refsStrip,
      previewDetails,
      h("div", { class: "pn-cs-foot" },
        h("div", { class: "pn-cs-factions" }, briefBtn, creativeBtn, gdocLink, ...statusActions),
        uploadRow));
  }

  function renderStudio() {
    const st = S.studio || {};
    const an = st.analysis;
    const syn = (an && an.synthesis) || null;
    const stats = (an && an.stats) || null;
    const camps = st.campaigns || [];
    const archived = st.archived_campaigns || [];
    const evn = st.existing_vs_new || {};
    const lpData = st.landing_pages || null;
    const briefModel = studioBriefModelInfo();
    const anModel = studioAnalysisModelInfo();

    // 1. Hero Card
    const objSeg = K.seg([
      { value: "roas", label: "ROAS first" },
      { value: "poas", label: "Profit margin" },
      { value: "gp_per_order", label: "Gross profit / order" },
    ], S.genObj, (v) => { S.genObj = v; }, { small: true });
    const noteInp = h("input", { class: "field sm pn-cs-note", type: "text",
      placeholder: "Optional focus (e.g. 'festive gifting reels', 'high-margin bestsellers', 'women 35-54')…", value: S.genNote || "" });
    noteInp.addEventListener("input", () => { S.genNote = noteInp.value; });

    const briefConn = connLabel(briefModel.connection);
    const anConn = connLabel(anModel.connection);
    const modelStrip = h("div", { class: "pn-cs-mstrip" },
      h("span", { class: "pn-cs-mpill" }, `Analysis: ${anModel.id}${anConn ? ` (${anConn})` : ""}`),
      h("span", { class: "pn-cs-mpill" }, `Briefs: ${briefModel.id}${briefConn ? ` (${briefConn})` : ""}`),
      h("a", { href: "#settings", class: "pn-cs-mlnk" }, "Change models in Settings →"));

    const heroCard = h("section", { class: "card pn-cs-hero" },
      h("div", { class: "pn-cs-htop" },
        h("div", { class: "pn-cs-hcopy" },
          h("div", { class: "pn-cs-htitle" },
            h("span", { class: "pn-bp-tag" }, "Creative Studio v6"),
            h("h2", null, "What creatives & campaigns to build next")),
          h("p", { class: "muted" }, `Generates 18 diverse strategy & creative ideas from all 13 Playbooks (including Landing Page ROAS) + Gemini creative intelligence — with on-demand deep briefs via ${briefModel.label}.`),
          modelStrip),
        h("div", { class: "pn-cs-hacts" },
          h("button", { type: "button", class: "btn line sm", disabled: !!S.studioBusy, onclick: runAnalyze }, an ? "Refresh Gemini Analysis" : "Run Gemini Analysis"),
          h("button", { type: "button", class: "btn primary sm", disabled: !!S.studioBusy, onclick: runGenerate }, camps.length ? "Regenerate 18 Ideas" : "Generate 18 Campaign Ideas"))),
      h("div", { class: "pn-cs-bar" }, objSeg.el, noteInp),
      S.studioBusy ? h("div", { class: "pn-cs-prog" }, h("i", { class: "pn-cs-dot" }), h("span", null, S.studioBusy)) : null);

    // 2. Compact Collapsible Intelligence Bar (Gemini 2-Year + Landing Page Routing Insight)
    const lpInsightEl = renderLandingPageInsight(lpData);
    let analysisCard = null;
    if (an && syn) {
      const boosters = (syn.must_include_elements || []).slice(0, 6);
      const killers = (syn.avoid_elements || []).slice(0, 5);
      const avatars = (syn.customer_avatars || []).slice(0, 3);
      analysisCard = h("details", { class: "card pn-cs-an", open: !camps.length },
        h("summary", { class: "pn-cs-ansum" },
          h("div", { class: "pn-cs-ant" },
            h("strong", null, "2-Year Gemini Creative & Landing Page Intelligence"),
            h("span", { class: "pn-cs-pill num" }, `${fmt.num(stats?.total_ads_analyzed || 0)} ads · ${fmt.inr(stats?.total_spend || 0)}`),
            h("span", { class: "pn-cs-pill num" }, `Baseline ${stats?.baseline_roas || "—"}× ROAS`),
            evn.existing_starvation_pct != null ? h("span", { class: "pn-cs-pill num" }, `Existing-camp starvation: ${evn.existing_starvation_pct}%`) : null),
          h("small", { class: "muted" }, an.analyzed_at ? `Updated ${fmt.date(an.analyzed_at)}` : "")),
        h("div", { class: "pn-cs-anbody" },
          lpInsightEl,
          syn.executive_summary ? h("p", { class: "pn-cs-exec" }, syn.executive_summary) : null,
          h("div", { class: "pn-cs-2col" },
            h("div", { class: "pn-cs-box win" },
              h("h4", null, "Proven ROAS Boosters (Include)"),
              h("ul", null, boosters.map((b) => h("li", null, h("strong", null, b.element), " — ", b.why_it_lifts_roas, b.proof ? h("small", { class: "muted" }, ` (${b.proof})`) : null)))),
            h("div", { class: "pn-cs-box lose" },
              h("h4", null, "Proven ROAS Killers (Avoid)"),
              h("ul", null, killers.map((k) => h("li", null, h("strong", null, k.element), " — ", k.why_it_hurts, k.proof ? h("small", { class: "muted" }, ` (${k.proof})`) : null))))),
          avatars.length ? h("div", { class: "pn-cs-avs" },
            h("h4", { class: "pn-cs-subh" }, "Target Customer Avatars (Demographics & Psychographics)"),
            h("div", { class: "pn-cs-avgrid" }, avatars.map((av) => h("article", { class: "pn-cs-av" },
              h("strong", null, av.name),
              h("small", { class: "pn-cs-demo" }, av.demographics),
              h("p", null, av.psychographics),
              h("small", { class: "muted" }, h("b", null, "Desire: "), av.core_desire || ""),
              h("small", { class: "muted" }, h("b", null, "Objection: "), av.main_objection || ""))))) : null));
    } else if (lpInsightEl) {
      analysisCard = h("details", { class: "card pn-cs-an", open: !camps.length },
        h("summary", { class: "pn-cs-ansum" },
          h("div", { class: "pn-cs-ant" },
            h("strong", null, "Landing Page Routing Intelligence (Playbook #13)"),
            evn.existing_starvation_pct != null ? h("span", { class: "pn-cs-pill num" }, `Existing-camp starvation: ${evn.existing_starvation_pct}%`) : null),
          h("small", { class: "muted" }, "Expand for breakdown")),
        h("div", { class: "pn-cs-anbody" }, lpInsightEl));
    }

    // 3. Filter Bar + Progressive Disclosure Queue (Top 5 + Show More)
    let filterBar = null;
    let queueBlock = null;
    const hasAny = camps.length > 0 || archived.length > 0;

    if (hasAny) {
      const pillGroup = (opts, cur, onPick) => h("div", { class: "pn-cs-fgrp" }, opts.map(([val, label]) =>
        h("button", {
          type: "button",
          class: ["pn-cs-fpill", cur === val && "on"],
          onclick: () => { onPick(val); S.visibleCount = 5; drawRoot(); },
        }, label)));

      const activeFilters = S.filterFmt !== "all" || S.filterStage !== "all" || S.filterLp !== "all";
      const sourceList = S.filterTab === "archived" ? archived : camps;
      const filtered = sourceList.filter((c) => {
        if (S.filterFmt !== "all" && normFmtKind(c) !== S.filterFmt) return false;
        if (S.filterStage !== "all" && String(c.stage || "").toUpperCase() !== S.filterStage) return false;
        if (S.filterLp !== "all" && normLpType(c.suggested_landing_page?.lp_type || c.lp_type) !== S.filterLp) return false;
        return true;
      });

      filterBar = h("div", { class: "pn-cs-fbar" },
        h("div", { class: "pn-cs-frow" },
          h("div", { class: "pn-cs-ftabs", role: "tablist" },
            h("button", { type: "button", role: "tab", "aria-selected": S.filterTab === "active", class: ["pn-cs-ftab", S.filterTab === "active" && "on"],
              onclick: () => { S.filterTab = "active"; S.visibleCount = 5; drawRoot(); } }, `Active Queue (${camps.length})`),
            h("button", { type: "button", role: "tab", "aria-selected": S.filterTab === "archived", class: ["pn-cs-ftab", S.filterTab === "archived" && "on"],
              onclick: () => { S.filterTab = "archived"; S.visibleCount = 5; drawRoot(); } }, `Launched & Archived (${archived.length})`)),
          h("span", { class: "grow" }),
          activeFilters ? h("span", { class: "pn-cs-fcount muted" }, `${filtered.length} of ${sourceList.length}`) : null,
          activeFilters ? h("button", { type: "button", class: "btn text sm", onclick: () => { S.filterFmt = "all"; S.filterStage = "all"; S.filterLp = "all"; S.visibleCount = 5; drawRoot(); } }, "Reset filters") : null,
          h("button", { type: "button", class: "btn line sm", disabled: !!S.studioBusy, onclick: runReplenish }, "+ Add Fresh Idea")),
        h("div", { class: "pn-cs-ffacets" },
          pillGroup([["all", "All"], ["video", "Video / Reel"], ["static", "Static"], ["carousel", "Carousel"]], S.filterFmt, (v) => { S.filterFmt = v; }),
          h("span", { class: "pn-cs-fsep", "aria-hidden": "true" }),
          pillGroup([["all", "All stages"], ["TOF", "TOF"], ["MOF", "MOF"], ["BOF", "BOF"]], S.filterStage, (v) => { S.filterStage = v; }),
          h("span", { class: "pn-cs-fsep", "aria-hidden": "true" }),
          pillGroup([["all", "All pages"], ["homepage_general", "Homepage"], ["category_collection", "Category"], ["product_pdp", "Product PDP"], ["sale_event_lp", "Sale LP"]], S.filterLp, (v) => { S.filterLp = v; })));

      if (!filtered.length) {
        queueBlock = h("section", { class: "card pn-cs-empty" },
          h("h3", null, S.filterTab === "archived" && !archived.length ? "No launched or archived ideas yet" : "No ideas match these filters"),
          h("p", { class: "muted" }, S.filterTab === "archived" && !archived.length
            ? "When you click 'Mark Launched & Replace' on any active idea, it moves here and a fresh idea automatically takes its place."
            : "Try clearing one of the format, stage, or landing page filters to see all ideas."),
          activeFilters ? h("button", { type: "button", class: "btn line sm", onclick: () => { S.filterFmt = "all"; S.filterStage = "all"; S.filterLp = "all"; S.visibleCount = 5; drawRoot(); } }, "Clear all filters") : null);
      } else {
        const shown = filtered.slice(0, S.visibleCount);
        const remaining = Math.max(0, filtered.length - shown.length);
        const moreBar = (remaining > 0 || S.visibleCount > 5) ? h("div", { class: "pn-cs-more" },
          remaining > 0 ? h("button", { type: "button", class: "btn primary sm", onclick: () => { S.visibleCount += 5; drawRoot(); } },
            `Show ${Math.min(5, remaining)} more ideas (${remaining} remaining)`) : null,
          remaining > 0 ? h("button", { type: "button", class: "btn line sm", onclick: () => { S.visibleCount = filtered.length; drawRoot(); } },
            `Show all ${filtered.length} ideas`) : null,
          S.visibleCount > 5 ? h("button", { type: "button", class: "btn text sm", onclick: () => { S.visibleCount = 5; drawRoot(); } },
            "Collapse to top 5") : null) : null;

        queueBlock = h("div", { class: "pn-cs-grid" },
          ...shown.map((c, idx) => renderStudioCard(c, idx, briefModel)),
          moreBar);
      }
    } else {
      queueBlock = h("section", { class: "card pn-cs-empty" },
        h("h3", null, "Ready to generate your next 18 campaign & creative ideas"),
        h("p", { class: "muted" }, `Click 'Generate 18 Campaign Ideas' above. The studio reads all 13 Playbooks (including Landing Page ROAS) + Gemini creative intelligence to build a prioritized queue shown 5 at a time, with on-demand ${briefModel.label} briefs and 1-click Google Docs export.`),
        h("button", { type: "button", class: "btn primary", disabled: !!S.studioBusy, onclick: runGenerate }, "Generate 18 Campaign Ideas"));
    }

    return h("div", { class: "pn-cs-wrap" }, heroCard, analysisCard, filterBar, queueBlock);
  }

  function blueprintsCard(d) {
    const bps = d.blueprints || [];
    const loadBp = (bp) => {
      try { sessionStorage.setItem("aib-launch-blueprint", JSON.stringify(bp.launch_payload || {})); } catch (e) { /* private */ }
      location.hash = "#launch";
    };
    const postBp = async (bp, btn) => {
      btn.disabled = true;
      try {
        const r = await S.ctx.api("/api/desk/plan/post", { method: "POST", body: { blueprint_id: bp.id } });
        btn.textContent = `On the board · ${r.stage}`;
        UI.toast(r.deduped ? "Already on the board." : "Posted to the board.");
      } catch (e) { btn.disabled = false; UI.toast(e.message, "err"); }
    };
    const grid = h("div", { class: "pn-bp-grid" }, bps.map((bp) => h("article", { class: "pn-bp" },
      h("div", { class: "pn-bp-h" },
        h("span", { class: "pn-bp-tag" }, bp.tag || "Blueprint"),
        bp.weekly_upside ? h("span", { class: "pn-bp-up num" }, `+${fmt.inr(Math.abs(bp.weekly_upside))}/wk`) : null),
      h("h3", { class: "pn-bp-t" }, bp.title),
      h("p", { class: "pn-bp-why" }, bp.why),
      h("dl", { class: "pn-bp-meta" },
        h("div", null, h("dt", null, "Audience"), h("dd", null, bp.audience)),
        h("div", null, h("dt", null, "Placements"), h("dd", null, bp.placements)),
        h("div", null, h("dt", null, "Creatives"), h("dd", null, bp.creative_spec)),
        h("div", null, h("dt", null, "Budget"), h("dd", { class: "num" }, `${fmt.inr(bp.daily_budget)}/day CBO`))),
      h("div", { class: "pn-bp-actions" },
        bp.grounded === false
          ? h("span", { class: "muted", title: "Missing: " + (bp.missing || []).join(", ") }, "Needs account numbers")
          : h("button", { type: "button", class: "btn primary sm pn-bp-go", disabled: !!bp.board, onclick: (e) => postBp(bp, e.currentTarget) },
              bp.board ? `On the board · ${bp.board.stage}` : "Post to board"),
        h("button", { type: "button", class: "btn ghost sm", onclick: () => loadBp(bp) }, "Open in Launch")))));
    return K.card({ id: "pn-blueprints", title: "Ready-to-launch blueprints", sub: "Data-backed campaigns you can pre-fill into Launch Studio in one click", span: 12, body: grid });
  }

  function productionQueueCard(d) {
    const rows = d.production_queue || [];
    const tbl = h("div", { class: "pn-tw" }, h("table", { class: "t pn-tbl" },
      h("thead", null, h("tr", null, ["Deliverable", "Aspect ratio", "Qty / mo", "Winning hook", "Angle", "Shot", "Placements"].map((x) => h("th", null, x)))),
      h("tbody", null, rows.map((r) => h("tr", null,
        h("td", null, h("strong", null, r.deliverable)),
        h("td", { class: "num" }, r.aspect),
        h("td", { class: "num" }, `${r.qty} ads`),
        h("td", null, r.hook),
        h("td", null, r.angle),
        h("td", null, r.shot),
        h("td", { class: "muted" }, r.placement))))));
    return K.card({ id: "pn-queue", title: "Creative production queue", sub: "Exact formats, ratios, hooks & quantities to shoot/edit next", span: 12, body: tbl });
  }

  function header(d) {
    const n = d.numbers || {};
    const m = d.metric;
    const val = { id: "goal", label: metricWord(m), value: mfmt(m)(n.value), sub: m === "roas" ? "account" : `${x2(n.roas)} ROAS` };
    const btn = (kind, label) => {
      const b = h("button", { type: "button", class: "btn line sm pn-brief-btn" }, label);
      b.addEventListener("click", () => openBrief(kind, label));
      K.tip(b, kind === "creative" ? "What the design team should make next, with sizes per placement. [[creative-brief]]"
        : "What we see, what we'll do and what we need from the brand. [[client-brief]]");
      return b;
    };
    const fz = n.per_month ? { id: "per_month", label: "New creatives a month", value: fmt.num(n.per_month), sub: ok(n.life_days) ? `winners last ${n.life_days} days` : "",
      help: "Enough new ads to keep replacing winners as they fade, capped by what the budget can test." } : null;
    const hdText = `Next-test plan · ${d.window.days}d`;
    return K.takeaway({
      headline: { text: hdText, action: { label: "Draft in Launch", href: "#launch" } },
      verdict: "neutral", status: `Last ${d.window.days} days`, say: d.goal && d.goal.mode_line,
      numbers: [
        { id: "spend", label: K.term("spend"), value: fmt.inr(n.spend), sub: `${fmt.num(n.campaigns)} campaigns` },
        { id: "purchases", label: "Purchases", value: fmt.num(n.purchases), sub: ok(n.cpa) ? `${fmt.inr(n.cpa)} each` : "" },
        val, fz].filter(Boolean),
      tools: [btn("creative", "Creative brief"), btn("client", "Client brief")],
    });
  }

  function periodBar(d) {
    const opts = ["all", "sale", "non_sale"].filter((p) => d.periods[p]).map((p) => {
      const x = d.periods[p];
      return { value: p, label: (d.period_names && d.period_names[p]) || p, title: `${x.days} days, ${fmt.inr(x.spend)} spend` };
    });
    const bar = h("div", { class: "pn-bar" });
    if (opts.length > 1) {
      const seg = K.seg(opts, S.period, (v) => { S.period = v; S.redraw.forEach((f) => f()); }, { small: true, label: "Which days" });
      K.tip(seg.el, "Read the board on sale days or on other days, from the sales calendar. [[sale-vs-non-sale]]");
      bar.append(seg.el);
    }
    const conf = h("span", { class: "pn-key" }, "Strong, likely or early read");
    K.tip(conf, "How much data backs each bar: the same rule as the Analysis screen. [[confidence]]");
    bar.append(h("span", { class: "grow" }), conf);
    return bar;
  }

  /* ---------------------------------------------------------------- a block: dimension tabs, the chart, next */
  function blockCard(b, d) {
    const charts = b.charts || [];
    let cur = charts[0] ? charts[0].id : null;
    const take = h("p", { class: "pn-take" }, b.takeaway);
    const box = h("div", { class: "pn-chart" });
    const sub = h("p", { class: "pn-sub" });
    const extra = h("div", { class: "pn-extra" });
    const draw = () => {
      const ch = charts.find((c) => c.id === cur);
      if (!ch) { box.replaceChildren(h("p", { class: "pn-muted" }, "Not enough data yet.")); return; }
      ranked(box, ch, S.period, d);
      const p = ch.periods[S.period] ? S.period : "all";
      const fell = p !== S.period;
      sub.replaceChildren(...[ch.takeaway && p === "all" ? h("span", null, ch.takeaway) : null,
        fell ? h("span", { class: "pn-note" }, ch.note || "All days shown") : ch.note ? h("span", { class: "pn-note" }, ch.note) : null].filter(Boolean));
    };
    S.redraw.push(draw);
    const tools = [];
    if (charts.length > 1) {
      const sel = h("select", { class: "pn-dim", "aria-label": `${b.title}: which chart` },
        charts.map((c) => h("option", { value: c.id }, SHORT[c.id] || c.title)));
      sel.addEventListener("change", () => { cur = sel.value; draw(); });
      tools.push(sel);
    }
    const next = h("ol", { class: "pn-next", "aria-label": "What to do next" }, (b.next || []).map((t) => h("li", null, t)));
    if (b.id === "where") whereExtra(extra, b, d);
    if (b.id === "how") howExtra(extra, b);
    const card = K.card({ id: "pn-" + b.id, title: b.title, help: HELP[b.id], span: 6, tools, cls: "pn-card",
      body: (el) => el.append(take, extra, box, sub, (b.next || []).length ? h("h3", { class: "pn-h3" }, "Next") : null, next) });
    draw();
    return card;
  }

  function whereExtra(box, b, d) {
    const f = mfmt(d.metric);
    const chips = (list, word) => list.length ? h("div", { class: "pn-chips" }, h("span", { class: "pn-chl" }, word),
      list.map((x) => h("span", { class: "pn-chip" }, x.label, h("small", null, " " + f(x.value))))) : null;
    box.append(...[chips(b.include || [], "Keep"), chips(b.exclude || [], "Leave out")].filter(Boolean));
  }

  function howExtra(box, b) {
    if (!(b.facts || []).length) return;
    box.append(K.stats(b.facts.map((x) => ({ label: x.label, value: x.value, sub: x.sub }))));
  }

  /** Ranked bars: the goal metric per slice, the baseline as a line, thicker = more of the spend; the meta line says
      the read's confidence, how many campaigns and how much spend it rests on, and the money at stake a week. */
  function ranked(el, ch, period, d) {
    const p = ch.periods[period] || ch.periods.all || {};
    const metric = ch.metric;
    const f = mfmt(metric);
    const R = (p.items || []).filter((r) => ok(r.value));
    const base = p.baseline;
    el.replaceChildren();
    if (!R.length) { el.append(h("p", { class: "pn-muted" }, "Nothing to chart for these days.")); return; }
    const max = Math.max(1e-9, ...R.map((r) => +r.value), ok(base) ? +base : 0) * 1.04;
    const maxShare = Math.max(1e-9, ...R.map((r) => +r.share || 0));
    const list = h("div", { class: "pn-bars", role: "list", "aria-label": `${ch.title}: ${metricWord(metric)}` });
    for (const r of R) {
      const share = ok(r.share) && metric !== "share" ? +r.share : null;
      const thick = share === null ? 10 : Math.round(5 + 13 * Math.sqrt(share / maxShare));
      const hi = metric === "share" ? false : better(metric, r.value, base);
      const meta = [r.conf ? CONF[r.conf] : null,
        ok(r.camps) && r.camps ? `${fmt.num(r.camps)} campaign${r.camps === 1 ? "" : "s"}` : null,
        ok(r.spend) ? fmt.inr(r.spend) : null,
        metric === "held_share" && ok(r.n) ? `${r.n} clean of ${r.changes || r.n}` : null].filter(Boolean).join(" · ");
      const bar = h("i", { class: ["pn-b", hi && "hi"], style: { width: Math.max(0.5, (+r.value / max) * 100) + "%", height: thick + "px" } });
      const track = h("span", { class: "pn-t" }, bar, ok(base) ? h("i", { class: "pn-base", style: { left: (+base / max) * 100 + "%" }, "aria-hidden": "true" }) : null);
      const row = h("div", { class: ["pn-r", r.conf === "early" && "early"], role: "listitem", tabindex: "0",
        "aria-label": `${r.label}: ${f(r.value)}. ${meta}` },
        h("span", { class: "pn-l" }, h("span", { class: "pn-ln", title: r.label }, r.label), meta ? h("small", null, meta) : null),
        track, h("span", { class: "pn-v num" }, h("b", null, f(r.value)), share !== null ? h("small", null, fmt.pct(share)) : null));
      UI.hover(row, () => UI.tip.rows(r.label, [
        { value: f(r.value), color: hi ? "var(--violet)" : "var(--s4)", name: metricWord(metric) },
        share !== null ? { value: fmt.pct(share), name: "of spend" } : null,
        ok(r.n) && metric !== "held_share" && metric !== "share" ? { value: fmt.num(r.n), name: "purchases" } : null,
        ok(r.camps) ? { value: `From ${fmt.num(r.camps)} campaigns / ${fmt.inr(r.spend)} spend`, name: "" } : null,
        r.conf ? { value: CONF[r.conf], name: "read" } : null,
        ok(r.eff) && r.eff ? { value: `≈ ${fmt.inr(Math.abs(r.eff))} a week`, name: "at stake (an estimate)" } : null,
        ok(base) ? { value: f(base), name: metric === "held_share" ? "even" : "account", rule: true, color: "var(--text-2)" } : null].filter(Boolean)));
      list.append(row);
    }
    const legend = h("div", { class: "pn-legend" },
      ok(base) ? h("span", null, h("i", { class: "pn-lk base", "aria-hidden": "true" }), metric === "held_share" ? "Even (50%)" : `Account ${f(base)}`) : null,
      share_legend(R, metric),
      metric !== "share" ? h("span", null, h("i", { class: "pn-lk hi", "aria-hidden": "true" }), metric === "cpa" ? "Cheaper than the account" : metric === "held_share" ? "Held more often than not" : "Above the account") : null);
    el.append(list, legend);
  }
  const share_legend = (R, metric) => (metric !== "share" && metric !== "held_share" && R.some((r) => ok(r.share))
    ? h("span", null, h("i", { class: "pn-lk thick", "aria-hidden": "true" }), "Thicker: more of the spend") : null);

  /* ---------------------------------------------------------------- never tried, fatigue */
  function gapsCard(what) {
    const gaps = what.gaps || [];
    const go = h("button", { type: "button", class: "btn text sm" }, "Suggested tests");
    go.addEventListener("click", () => S.ctx.go("#experiments"));
    return K.card({ id: "pn-gaps", title: "Never tried", span: 6, help: "Angles, hooks, offers, shots and formats this account has spent little or nothing on. [[suggested-tests]]",
      sub: ok(what.tagged_share) && what.tagged_share < 0.5 ? `${fmt.pct(what.tagged_share)} of spend tagged` : null, tools: [go],
      body: (b) => {
        if (!gaps.length) { b.append(h("p", { class: "pn-muted" }, "Every tagged value has had some spend.")); return; }
        const groups = {};
        gaps.forEach((g) => { (groups[g.element] = groups[g.element] || []).push(g); });
        b.append(h("div", { class: "pn-gaps" }, Object.entries(groups).map(([el, list]) => h("div", { class: "pn-gap" },
          h("span", { class: "pn-chl" }, el),
          h("div", { class: "pn-chips" }, list.map((g) => {
            const c = h("span", { class: ["pn-chip", g.never && "never"] }, g.label.split(": ").slice(1).join(": ") || g.label,
              h("small", null, g.never ? " never" : " " + fmt.inr(g.spend)));
            K.tip(c, g.never ? "No spend at all in the last 365 days." : `Only ${fmt.inr(g.spend)} (${fmt.pct(g.share)} of tagged spend).`);
            return c;
          }))))));
      } });
  }

  function fatigueCard(what, d) {
    const fz = what.fatigue;
    return K.card({ id: "pn-fatigue", title: "How fast winners fade", span: 6,
      help: "ROAS and click-through rate by week since launch, against each ad's first two weeks (1 = as good as launch). [[creatives]]",
      body: (b) => {
        if (!fz || !(fz.curve || []).length) { b.append(h("p", { class: "pn-muted" }, "Not enough new ads in the window to read it yet.")); return; }
        b.append(K.stats([
          { label: "Winner life", value: ok(fz.life_days) ? `${fz.life_days} days` : "—", sub: fz.still_running ? `${fz.still_running} still running` : "median" },
          { label: "Winners", value: `${fmt.num(fz.winners)} of ${fmt.num(fz.tested)}`, sub: "tested ads" },
          { label: "New a month", value: ok(fz.per_month) ? fmt.num(fz.per_month) : "—",
            sub: ok(fz.replace_need) && ok(fz.affordable) && fz.replace_need > fz.affordable ? `budget tests ${fz.affordable}` : "to replace winners" },
        ]));
        const box = h("div", { class: "pn-line" });
        b.append(box);
        const pts = (k) => fz.curve.filter((c) => ok(c[k])).map((c) => ({ x: c.week, y: c[k] }));
        UI.charts.line(box, [{ name: "ROAS", points: pts("roas"), color: "var(--violet)" }, { name: "Click-through rate", points: pts("ctr"), color: "var(--s4)" }],
          { yFmt: (v) => (+v).toFixed(2) + "×", xFmt: (x) => `Week ${x}`, marks: [{ y: 1, label: "Launch" }, { y: fz.decay || 0.7, label: "Faded" }],
            height: 200, label: "ROAS and click-through rate by week since launch", legend: true, dualAxis: false });
      } });
  }

  /* ---------------------------------------------------------------- the briefs */
  function openBrief(kind, title) {
    let cur = null;
    UI.drawer({ title, sub: "Built from the account's data", width: "min(780px, 100vw)", body: (el) => {
      const bar = h("div", { class: "pn-btools" });
      const note = h("p", { class: "pn-bnote", hidden: true });
      const doc = h("article", { class: "pn-md" });
      el.append(bar, note, doc);
      K.skeleton(doc, 6);
      const copy = h("button", { type: "button", class: "btn line sm" }, "Copy");
      const dl = h("button", { type: "button", class: "btn line sm" }, "Download (.md)");
      const ai = h("button", { type: "button", class: "btn line sm pn-ai", "data-role": "editor" }, h("span", { html: SPARK, style: { display: "contents" } }), "Write with AI");
      K.tip(ai, "Claude turns these facts into plain prose on your plan. It may not add a number. [[explain-ai]]");
      bar.append(copy, dl, ai);
      const show = (r) => {
        cur = r;
        doc.replaceChildren(md(r.markdown || ""));
        note.hidden = !r.note && !r.ai;
        note.textContent = r.note || (r.ai ? "Written with AI from the same facts. Numbers it could not back were left out." : "");
      };
      copy.addEventListener("click", async () => {
        if (!cur) return;
        try { await navigator.clipboard.writeText(cur.markdown); K.toast("Copied", "ok"); }
        catch (e) { const t = h("textarea", { style: { position: "fixed", opacity: "0" } }, cur.markdown); document.body.append(t); t.select();
          try { document.execCommand("copy"); K.toast("Copied", "ok"); } catch (e2) { K.toast("Copy did not work: select the text instead", "warn"); } t.remove(); }
      });
      dl.addEventListener("click", () => {
        if (!cur) return;
        const a = h("a", { href: URL.createObjectURL(new Blob([cur.markdown], { type: "text/markdown;charset=utf-8" })), download: cur.filename || `${kind}-brief.md` });
        document.body.append(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
      });
      ai.addEventListener("click", async () => {
        ai.disabled = true;
        const was = ai.lastChild.textContent;
        ai.lastChild.textContent = "Writing…";
        try { show(await S.ctx.api("/api/desk/plan/brief", { method: "POST", body: { kind, ai: true } })); }
        catch (e) { K.toast(e.message || "AI writing did not work", "err"); }
        finally { ai.disabled = false; ai.lastChild.textContent = was; }
      });
      S.ctx.api(`/api/desk/plan/brief?kind=${kind}`).then(show).catch((e) => {
        doc.replaceChildren(h("p", { class: "pn-muted" }, e.message || "The brief did not load."));
      });
    } });
  }

  /** Rich Markdown reader for briefs: headings (#-####), hr, blockquotes, links, inline bold/italic/code, ordered & unordered lists, and tables. */
  function md(text) {
    const out = h("div", { class: "pn-mdb" });
    const lines = String(text || "").split(/\r?\n/);
    let list = null, olist = null, sub = null, table = null, para = [];
    const makeLink = (label, href) => {
      const s = String(href || "").trim();
      if (/^https?:\/\//i.test(s)) return h("a", { href: s, target: "_blank", rel: "noopener", class: "pn-mlink" }, label);
      if (/^#[a-z0-9/_-]+$/i.test(s)) return h("a", { href: s, class: "pn-mlink" }, label);
      return document.createTextNode(label);
    };
    const inline = (txt) => {
      const frag = document.createDocumentFragment();
      const re = /(\[[^\]]+\]\((?:https?:\/\/[^\s)]+|#[a-z0-9/_-]+)\)|\*\*[^*]+\*\*|`[^`]+`|\*[^*\n]+\*|https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/gi;
      const str = String(txt || "");
      let last = 0, m;
      while ((m = re.exec(str)) !== null) {
        if (m.index > last) frag.append(document.createTextNode(str.slice(last, m.index)));
        const tok = m[0];
        if (tok.startsWith("[")) {
          const lm = tok.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
          if (lm) frag.append(makeLink(lm[1], lm[2]));
          else frag.append(document.createTextNode(tok));
        } else if (tok.startsWith("**") && tok.endsWith("**")) {
          frag.append(h("strong", null, tok.slice(2, -2)));
        } else if (tok.startsWith("`") && tok.endsWith("`")) {
          frag.append(h("code", { class: "pn-code" }, tok.slice(1, -1)));
        } else if (tok.startsWith("*") && tok.endsWith("*")) {
          frag.append(h("em", null, tok.slice(1, -1)));
        } else if (/^https?:\/\//i.test(tok)) {
          frag.append(makeLink(shortUrl(tok) || tok, tok));
        } else {
          frag.append(document.createTextNode(tok));
        }
        last = m.index + tok.length;
      }
      if (last < str.length) frag.append(document.createTextNode(str.slice(last)));
      return frag;
    };
    const flush = () => {
      if (para.length) { out.append(h("p", null, inline(para.join(" ")))); para = []; }
      if (table) { out.append(h("div", { class: "pn-tw" }, table)); table = null; }
      list = null; olist = null; sub = null;
    };
    for (const raw of lines) {
      const line = raw.replace(/\s+$/, "");
      if (!line.trim()) { flush(); continue; }
      if (/^([-*_])\1{2,}$/.test(line.trim())) { flush(); out.append(h("hr", { class: "pn-hr" })); continue; }
      if (/^\|/.test(line)) {
        if (/^\|\s*:?-/.test(line) || /^\|(:?-+:?\|)+$/.test(line.replace(/\s/g, ""))) continue;
        const cells = line.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        if (!table) {
          flush();
          table = h("table", { class: "t pn-tbl" }, h("thead", null, h("tr", null, cells.map((c) => h("th", { scope: "col" }, inline(c))))), h("tbody"));
          table._cols = cells;
        } else table.tBodies[0].append(h("tr", null, cells.map((c, i) => h("td", { "data-label": table._cols[i] || "" }, inline(c)))));
        continue;
      }
      if (table) { out.append(h("div", { class: "pn-tw" }, table)); table = null; }
      let m;
      if ((m = line.match(/^(#{1,4})\s+(.*)$/))) {
        flush();
        const lvl = m[1].length;
        const tag = lvl === 1 ? "h2" : lvl === 2 ? "h3" : lvl === 3 ? "h4" : "h5";
        out.append(h(tag, { class: `pn-mh pn-mh${lvl}` }, inline(m[2])));
        continue;
      }
      if ((m = line.match(/^>\s?(.*)$/))) { flush(); out.append(h("blockquote", { class: "pn-bq" }, inline(m[1]))); continue; }
      if ((m = line.match(/^ {2,}[-*]\s+(.*)$/)) && list) {
        if (!sub) { sub = h("ul"); list.lastChild && list.lastChild.append(sub); }
        sub.append(h("li", null, inline(m[1]))); continue;
      }
      if ((m = line.match(/^[-*]\s+(.*)$/))) {
        if (para.length) { out.append(h("p", null, inline(para.join(" ")))); para = []; }
        olist = null;
        if (!list) { list = h("ul"); out.append(list); }
        sub = null; list.append(h("li", null, inline(m[1]))); continue;
      }
      if ((m = line.match(/^\d+\.\s+(.*)$/))) {
        if (para.length) { out.append(h("p", null, inline(para.join(" ")))); para = []; }
        list = null; sub = null;
        if (!olist) { olist = h("ol"); out.append(olist); }
        olist.append(h("li", null, inline(m[1]))); continue;
      }
      list = null; olist = null; sub = null; para.push(line.trim());
    }
    flush();
    return out;
  }

  window.SCREENS.push({ id: "plan", label: "Plan next", icon: ICON, render, about: ABOUT, keywords: "plan next launch creative brief client brief who where what how fatigue" });
})();
