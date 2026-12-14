/* Simulator v2 (PRDs 13-16): Dual-Space 3D Vector Map, Live Composite Forecaster, Upload & Test, Proposed vs Baseline.
   Exposed on window.SIM2 and mounted cleanly by screens/simulator.js. Plain JS, IIFE-wrapped, no external libraries.
   Features: Top-level date & horizon picker (7d-365d + custom dates), Full-screen Expand modal everywhere,
   human-readable cluster & axis interpretation, and direct audited fix/launch/studio actions on every insight. */
(() => {
  "use strict";

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const inr = (v, o = {}) => (v == null || Number.isNaN(+v) ? "–" : window.UI.fmt.inr(+v, o));
  const inrFull = (v, o = {}) => (v == null || Number.isNaN(+v) ? "–" : window.UI.fmt.inrFull(+v, o));
  const roas = (v) => (v == null || Number.isNaN(+v) ? "–" : (+v).toFixed(2) + "×");
  const roas1 = (v) => (v == null || Number.isNaN(+v) ? "–" : (+v).toFixed(1) + "×");
  const pct = (v, sign = false) => {
    if (v == null || Number.isNaN(+v)) return "–";
    const n = +v;
    return `${sign && n > 0 ? "+" : ""}${n.toFixed(1)}%`;
  };
  const arrowDelta = (v, suffix = "%") => {
    if (v == null || Number.isNaN(+v)) return "–";
    const n = +v;
    const cls = n >= 0 ? "sim2-pos" : "sim2-neg";
    const glyph = n >= 0 ? "▲" : "▼";
    return `<span class="num"><span class="${cls}">${glyph}</span> ${n >= 0 ? "+" : "−"}${Math.abs(n).toFixed(1)}${suffix}</span>`;
  };
  const moneySpan = (v, sign = true) => {
    if (v == null || Number.isNaN(+v)) return "–";
    const n = +v;
    return `<span class="num ${n >= 0 ? "sim2-pos" : "sim2-neg"}" title="${esc(inrFull(n, { sign }))}">${esc(inr(n, { sign }))}</span>`;
  };

  const EXPAND_SVG = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10 2h4v4M14 2l-5 5M6 14H2v-4M2 14l5-5" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  const expandBtnHtml = (id, label = "Expand") => `<button type="button" class="sim2-expand-btn" id="${id}" title="View full screen">${EXPAND_SVG}<span>${esc(label)}</span></button>`;

  /* (i) inside template HTML: info(text) leaves a placeholder that becomes a real K.help button once it is in the page
     (PRD 25: explanations live behind the (i), not as visible sentences). */
  const info = (text) => (text ? `<span class="sim2-i" data-sim2-help="${esc(text)}"></span>` : "");
  function hydrateHelp(root) {
    if (!root || root.nodeType !== 1) return;
    const list = root.matches && root.matches("[data-sim2-help]") ? [root] : [];
    list.push(...root.querySelectorAll("[data-sim2-help]"));
    list.forEach((n) => {
      const t = n.getAttribute("data-sim2-help");
      n.removeAttribute("data-sim2-help");
      if (window.K && K.help) n.replaceWith(K.help(t));
      else { n.textContent = "ⓘ"; n.title = t; }
    });
  }
  let helpObs = null;
  function watchHelp() {
    if (helpObs || !window.MutationObserver || !document.body) return;
    helpObs = new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach(hydrateHelp)));
    helpObs.observe(document.body, { childList: true, subtree: true });
  }

  const HORIZON_PRESETS = [7, 14, 30, 60, 90, 180];
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const addDaysIso = (iso, days) => {
    if (!iso || iso.length < 10) return "";
    const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d) + days * 864e5);
    return dt.toISOString().slice(0, 10);
  };
  const diffDaysIso = (a, b) => {
    if (!a || !b || a.length < 10 || b.length < 10) return 30;
    const pa = a.slice(0, 10).split("-").map(Number);
    const pb = b.slice(0, 10).split("-").map(Number);
    return Math.round((Date.UTC(pb[0], pb[1] - 1, pb[2]) - Date.UTC(pa[0], pa[1] - 1, pa[2])) / 864e5);
  };
  const shortDay = (iso) => {
    if (!iso || iso.length < 10) return "–";
    const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
    return `${d} ${MON[(m || 1) - 1] || ""}${y ? " " + String(y).slice(2) : ""}`;
  };

  const BUCKET_META = {
    evergreen_scaler: { label: "Evergreen scaler", dot: "good" },
    steady_core: { label: "Steady core", dot: "vio" },
    fast_burner: { label: "Fast burner", dot: "warn" },
    sub_breakeven: { label: "Below break-even", dot: "bad" },
    early_signal: { label: "Early signal", dot: "" },
  };
  const VERDICT_META = {
    holds_up: { label: "Holds up", dot: "good" },
    gradual_taper: { label: "Gradual taper", dot: "warn" },
    fast_taper: { label: "Fast taper", dot: "bad" },
    below_breakeven: { label: "Below break-even", dot: "bad" },
  };
  const SPACE_GUIDE = {
    joint: "Close dots look alike and performed alike.",
    sem: "Close dots share visuals, product, angle and copy.",
    perf: "Close dots share ROAS, staying power and fatigue.",
  };
  const bucketBadge = (b) => {
    const m = BUCKET_META[b] || { label: b || "Unknown", dot: "" };
    return `<span class="sim2-status"><i class="sim2-dot ${m.dot}"></i>${esc(m.label)}</span>`;
  };
  const verdictBadge = (v) => {
    const m = VERDICT_META[v] || { label: v || "Unknown", dot: "" };
    return `<span class="sim2-status"><i class="sim2-dot ${m.dot}"></i>${esc(m.label)}</span>`;
  };
  const cssVar = (name, fb) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fb;

  /* Persistent state across tab switches */
  const ST = {
    api: null,
    nav: null,
    global: {
      cutoff: "",       // "" means latest warehouse date
      latestCutoff: "",
      minDate: "",
      maxDate: "",
      horizon: 30,      // 7..365 days
      backtest: false,
      managerMode: null,
    },
    space: {
      mode: "joint", level: "ad", dim: "quad", filter: "all", density: "top150",
      clusterId: "", showClusters: false, search: "",
      data: null, selectedId: null, selectedLevel: "ad", neighborData: null,
      yaw: 0.62, pitch: 0.36, zoom: 1.0,
    },
    live: {
      metric: "roas",
      overview: null, selected: null, forecast: null, budget: null, busy: false,
      expandedCamps: new Set(), expandedAdsets: new Set(),
    },
    upload: {
      files: [],
      samples: null,
      budget: 5000, campaignName: "New Creative Test", objective: "roas",
      result: null, busy: false, scope: "consolidated", metric: "roas", chartMode: "time",
      disabledLevers: new Set(),
    },
    proposed: {
      metric: "roas", chartMode: "time",
      data: null, selectedId: null, activeProp: null, activeBaseline: null,
      budget: null, audience: "", ageRange: "", gender: "", busy: false,
    },
  };

  function ensureCss() {
    watchHelp();
    if (document.querySelector('link[href$="screens/simulator_v2.css"]')) return;
    const l = document.createElement("link");
    l.rel = "stylesheet";
    l.href = "/screens/simulator_v2.css";
    document.head.append(l);
  }

  function effectiveCutoff() {
    return ST.global.cutoff || ST.global.latestCutoff || ST.global.maxDate || "";
  }

  function syncDateMeta(meta) {
    if (!meta) return;
    if (meta.max_date) ST.global.maxDate = meta.max_date;
    if (meta.min_date) ST.global.minDate = meta.min_date;
    if (!ST.global.backtest && !ST.global.cutoff && meta.cutoff_date) {
      ST.global.latestCutoff = meta.cutoff_date;
    } else if (!ST.global.latestCutoff && meta.max_date) {
      ST.global.latestCutoff = meta.max_date;
    }
    if (ST.nav && ST.nav.refreshGlobalBar) ST.nav.refreshGlobalBar();
  }

  /* ================================================================ Top Global Date & Horizon Bar */
  function mountGlobalDateBar(host, onChange) {
    if (!host) return;
    const G = ST.global;
    const cutVal = G.backtest
      ? addDaysIso(G.latestCutoff || G.maxDate || "", -30)
      : (G.cutoff || G.latestCutoff || G.maxDate || "");
    const startForecast = cutVal ? addDaysIso(cutVal, 1) : "";
    const endForecast = cutVal ? addDaysIso(cutVal, G.horizon) : "";
    const minEnd = cutVal ? addDaysIso(cutVal, 7) : "";
    const maxEnd = cutVal ? addDaysIso(cutVal, 365) : "";

    host.innerHTML = `<div class="sim2-global-bar">
      <div class="sim2-date-group">
        <label class="sim2-date-lbl">As-of date
          <input type="date" class="sim2-date-input num" id="sim-g-cut" value="${esc(cutVal)}" ${G.minDate ? `min="${esc(G.minDate)}"` : ""} ${G.maxDate ? `max="${esc(G.maxDate)}"` : ""}/>
        </label>
        <button type="button" class="sim2-btn sm ${G.backtest ? "active" : ""}" id="sim-g-bt" title="Hide the last 30 days to test forecast accuracy">${G.backtest ? "Backtest −30d: ON" : "Backtest −30d"}</button>
        ${G.cutoff && !G.backtest ? '<button type="button" class="sim2-btn sm" id="sim-g-latest">Reset latest</button>' : ""}
      </div>
      <div class="sim2-date-group">
        <span class="sim2-date-lbl">Forecast window</span>
        <div class="sim2-seg" id="sim-g-hor">
          ${HORIZON_PRESETS.map((d) => `<button type="button" data-h="${d}" class="${G.horizon === d ? "on" : ""}">${d}d</button>`).join("")}
        </div>
        <label class="sim2-date-lbl">End date
          <input type="date" class="sim2-date-input num" id="sim-g-end" value="${esc(endForecast)}" ${minEnd ? `min="${esc(minEnd)}"` : ""} ${maxEnd ? `max="${esc(maxEnd)}"` : ""}/>
        </label>
        ${startForecast && endForecast ? `<span class="sim2-span-pill num">${esc(shortDay(startForecast))} → ${esc(shortDay(endForecast))} (${G.horizon}d)</span>` : `<span class="sim2-span-pill num">${G.horizon} days</span>`}
      </div>
    </div>`;

    const triggerCutoff = () => {
      ST.space.data = null;
      ST.live.overview = null;
      ST.proposed.data = null;
      if (onChange) onChange();
    };
    const triggerHorizon = () => {
      ST.live.overview = null;
      ST.proposed.data = null;
      if (onChange) onChange();
    };

    const cutInp = host.querySelector("#sim-g-cut");
    if (cutInp) {
      cutInp.onchange = () => {
        if (!cutInp.value) return;
        G.backtest = false;
        G.cutoff = (G.latestCutoff && cutInp.value === G.latestCutoff) ? "" : cutInp.value;
        triggerCutoff();
      };
    }
    const btBtn = host.querySelector("#sim-g-bt");
    if (btBtn) {
      btBtn.onclick = () => {
        G.backtest = !G.backtest;
        if (G.backtest) G.cutoff = "";
        triggerCutoff();
      };
    }
    const latBtn = host.querySelector("#sim-g-latest");
    if (latBtn) {
      latBtn.onclick = () => {
        G.cutoff = "";
        G.backtest = false;
        triggerCutoff();
      };
    }
    host.querySelectorAll("#sim-g-hor button").forEach((b) => {
      b.onclick = () => {
        G.horizon = +b.dataset.h;
        mountGlobalDateBar(host, onChange);
        triggerHorizon();
      };
    });
    const endInp = host.querySelector("#sim-g-end");
    if (endInp) {
      endInp.onchange = () => {
        if (!endInp.value || !cutVal) return;
        const days = Math.max(7, Math.min(365, diffDaysIso(cutVal, endInp.value)));
        G.horizon = days;
        mountGlobalDateBar(host, onChange);
        triggerHorizon();
      };
    }
  }

  /* ================================================================ Full-Screen Expand Lightbox */
  let activeFsClose = null;
  function openFullscreen({ title, subtitle = "", renderBody }) {
    if (activeFsClose) activeFsClose();
    if (window.UI && UI.tip) UI.tip.hide();
    const bd = document.createElement("div");
    bd.className = "sim2-fs-backdrop";
    bd.innerHTML = `<div class="sim2-fs-modal" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <div class="sim2-fs-head">
        <div>
          <h2>${esc(title)}</h2>
          ${subtitle ? `<p>${esc(subtitle)}</p>` : ""}
        </div>
        <div class="sim2-controls">
          <span class="sim2-sub">Esc to close</span>
          <button type="button" class="sim2-btn sm" data-fs-close>✕ Close</button>
        </div>
      </div>
      <div class="sim2-fs-body"></div>
    </div>`;
    document.body.appendChild(bd);
    const body = bd.querySelector(".sim2-fs-body");
    const cleanups = [];
    const close = () => {
      if (!bd.isConnected) return;
      document.removeEventListener("keydown", onKey, true);
      if (window.UI && UI.tip) UI.tip.hide();
      cleanups.forEach((fn) => { try { fn(); } catch (e) { /* ignore */ } });
      bd.remove();
      activeFsClose = null;
    };
    const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
    document.addEventListener("keydown", onKey, true);
    bd.onclick = (e) => { if (e.target === bd) close(); };
    bd.querySelector("[data-fs-close]").onclick = close;
    activeFsClose = close;
    if (renderBody) {
      const cleanup = renderBody(body, { close, addCleanup: (fn) => cleanups.push(fn) });
      if (typeof cleanup === "function") cleanups.push(cleanup);
    }
    return close;
  }

  /* ================================================================ Audited Action Helpers (Launch, Studio, Controls) */
  function openInLaunch(blueprint, toastMsg) {
    try { sessionStorage.setItem("aib-launch-blueprint", JSON.stringify(blueprint)); } catch (e) { /* ignore */ }
    if (window.UI && UI.toast) UI.toast(toastMsg || "Campaign blueprint loaded in Launch. Review before staging as Meta draft.");
    if (window.MetaGuard) window.MetaGuard.openDraftBuilder({ api: window.UI.api }, { offer: (blueprint && blueprint.title) || "SimDraft" });
    else location.hash = "#manager";
  }

  function openInCreativeStudio(brief) {
    try { sessionStorage.setItem("aib-creative-prefill", JSON.stringify(brief || {})); } catch (e) { /* ignore */ }
    if (window.UI && UI.toast) UI.toast(`Opening Static Ads Studio for ${brief.title || brief.angle || "creative refresh"}…`);
    location.hash = "#creative-static";
  }

  async function ensureManagerMode(api) {
    if (ST.global.managerMode) return ST.global.managerMode;
    try {
      const m = await api("/api/ads");
      ST.global.managerMode = (m && (m.mode || (m.dry_run ? "read" : "draft"))) || "read";
    } catch (e) {
      ST.global.managerMode = "read";
    }
    return ST.global.managerMode;
  }

  async function openControlModal(api, { level, entity_id, entity_name, action, value, current_budget, why, onDone }) {
    const mode = await ensureManagerMode(api);
    const verb = action === "pause" ? "Pause" : action === "budget" ? "Update daily budget" : "Apply change";
    const modeLabels = {
      read: "Dry run: logs a preview, nothing sent to Meta.",
      draft: "Draft mode: stages the change for review.",
      publish: "Live mode: applies in Meta after money checks.",
    };
    const safeLine = modeLabels[mode] || modeLabels.read;
    const ctaLabel = mode === "read" ? "Record preview ticket" : (action === "pause" ? "Confirm pause" : "Confirm budget change");

    if (!(window.UI && UI.modal)) {
      try {
        const res = await api("/api/controls", { method: "POST", body: { level, entity_id, action, ...(value != null ? { value } : {}), why } });
        if (window.UI && UI.toast) UI.toast(res.result || "Action logged.", "ok");
        if (onDone) onDone(res);
      } catch (e) {
        if (window.UI && UI.toast) UI.toast(e.message, "err");
      }
      return;
    }

    UI.modal({
      title: `${verb}: ${entity_name || entity_id}`,
      body(el) {
        el.innerHTML = `<div style="display:flex;flex-direction:column;gap:10px;font-size:12.5px">
          <div class="sim2-kv">
            <div><dt>Target (${esc(level)})</dt><dd>${esc(entity_name || entity_id)}</dd></div>
            <div><dt>Action</dt><dd>${action === "pause" ? '<span class="sim2-neg">Pause delivery</span>' : `${esc(inr(current_budget))}/d → <b class="sim2-vio">${esc(inr(value))}/d</b>`}</dd></div>
          </div>
          ${why ? `<p class="sim2-sub" style="color:var(--text-2)"><b>Why</b> ${info(why)}</p>` : ""}
          <p class="sim2-takeaway" style="margin:0"><span><b>Safety mode (${esc(mode)}):</b> ${esc(safeLine)}</span></p>
        </div>`;
      },
      actions: [
        { label: "Cancel", kind: "line" },
        {
          label: ctaLabel,
          kind: "primary",
          async onClick() {
            try {
              const res = await api("/api/controls", {
                method: "POST",
                body: { level, entity_id, action, ...(value != null ? { value: Math.round(value) } : {}), why: why || "Simulator recommendation" },
              });
              const msg = res.result || `${verb} recorded (ticket ${res.ticket_id || "ok"}).`;
              if (window.UI && UI.toast) UI.toast(msg, res.status === "blocked" || res.status === "failed" ? "warn" : "ok", { ms: 6000 });
              if (window.UI && UI.refreshTape) UI.refreshTape();
              if (onDone) onDone(res);
              return true;
            } catch (e) {
              if (window.UI && UI.toast) UI.toast(e.message || "Control action failed", "err");
              return false;
            }
          },
        },
      ],
    });
  }

  /* ================================================================ Generic SVG Line Chart Helper */
  function renderLineChart(container, cfg) {
    const W = Math.max(320, container.clientWidth || 640);
    const H = cfg.height || 275;
    const L = 66, R = 20, T = 18, B = 28;
    const allVals = [];
    cfg.series.forEach((s) => (s.vals || []).forEach((v) => { if (v != null && Number.isFinite(+v)) allVals.push(+v); }));
    if (cfg.band) {
      (cfg.band.lo || []).forEach((v) => { if (v != null && Number.isFinite(+v)) allVals.push(+v); });
      (cfg.band.hi || []).forEach((v) => { if (v != null && Number.isFinite(+v)) allVals.push(+v); });
    }
    if (cfg.refLine && cfg.refLine.val != null && Number.isFinite(+cfg.refLine.val)) allVals.push(+cfg.refLine.val);
    if (!allVals.length) {
      container.innerHTML = '<div class="sim2-sub" style="padding:36px 0;text-align:center">No points to chart</div>';
      return;
    }
    let lo = Math.min(...allVals);
    let hi = Math.max(...allVals);
    if (cfg.zeroFloor) lo = Math.min(0, lo);
    if (Math.abs(hi - lo) < 1e-6) { hi += 1; lo = Math.max(0, lo - 1); }
    const pad = (hi - lo) * 0.1;
    hi += pad;
    if (!(cfg.zeroFloor && lo >= 0)) lo -= pad;
    const ticks = window.UI && UI.charts && UI.charts.ticks ? UI.charts.ticks(lo, hi, 4) : [lo, (lo + hi) / 2, hi];
    lo = Math.min(lo, ticks[0]);
    hi = Math.max(hi, ticks[ticks.length - 1]);
    const n = Math.max(2, (cfg.xLabels || []).length);
    const X = (i) => L + (W - L - R) * (n === 1 ? 0.5 : i / (n - 1));
    const Y = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo || 1));

    const pathOf = (vals) => {
      let d = "", open = false;
      for (let i = 0; i < vals.length; i++) {
        const v = vals[i];
        if (v == null || !Number.isFinite(+v)) { open = false; continue; }
        d += `${open ? "L" : "M"}${X(i).toFixed(1)},${Y(+v).toFixed(1)}`;
        open = true;
      }
      return d;
    };

    let bandPath = "";
    if (cfg.band && cfg.band.lo && cfg.band.hi) {
      const pts = [];
      for (let i = 0; i < cfg.band.hi.length; i++) {
        if (cfg.band.hi[i] != null && cfg.band.lo[i] != null) pts.push({ i, hi: +cfg.band.hi[i], lo: +cfg.band.lo[i] });
      }
      if (pts.length > 1) {
        bandPath = pts.map((p, k) => `${k ? "L" : "M"}${X(p.i).toFixed(1)},${Y(p.hi).toFixed(1)}`).join("")
          + pts.slice().reverse().map((p) => `L${X(p.i).toFixed(1)},${Y(p.lo).toFixed(1)}`).join("") + "Z";
      }
    }

    const maxTicks = W < 480 ? 4 : W > 900 ? 9 : 6;
    const xStep = Math.max(1, Math.ceil((n - 1) / maxTicks));
    const xTicks = [];
    for (let i = 0; i < n; i += xStep) xTicks.push(i);
    if (xTicks.length && xTicks[xTicks.length - 1] !== n - 1) {
      if ((X(n - 1) - X(xTicks[xTicks.length - 1])) < 56) {
        xTicks[xTicks.length - 1] = n - 1;
      } else {
        xTicks.push(n - 1);
      }
    }

    const refY = cfg.refLine && cfg.refLine.val != null ? Y(+cfg.refLine.val) : null;
    const splitX = cfg.splitIndex != null ? X(cfg.splitIndex) : null;

    container.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">
      ${ticks.map((v) => `<line class="gridline" x1="${L}" x2="${W - R}" y1="${Y(v).toFixed(1)}" y2="${Y(v).toFixed(1)}"/>
        <text class="tick" x="${L - 8}" y="${(Y(v) + 3.5).toFixed(1)}" text-anchor="end">${esc(cfg.yFmt(v))}</text>`).join("")}
      ${xTicks.map((i) => `<text class="tick" x="${X(i).toFixed(1)}" y="${H - 8}" text-anchor="middle">${esc(cfg.xLabels[i] ?? "")}</text>`).join("")}
      ${splitX != null ? `<line x1="${splitX.toFixed(1)}" x2="${splitX.toFixed(1)}" y1="${T}" y2="${H - B}" stroke="var(--line-2)" stroke-dasharray="3 3"/>
        <text class="tick" x="${(splitX + 5).toFixed(1)}" y="${T + 10}" text-anchor="start">Forecast →</text>` : ""}
      ${bandPath ? `<path d="${bandPath}" fill="${cfg.band.color || "var(--violet)"}" fill-opacity="0.14"/>` : ""}
      ${refY != null ? `<line x1="${L}" x2="${W - R}" y1="${refY.toFixed(1)}" y2="${refY.toFixed(1)}" stroke="var(--neg)" stroke-width="1" stroke-dasharray="4 4" opacity="0.75"/>
        <text class="tick" x="${W - R - 2}" y="${Math.max(T + 10, refY - 5).toFixed(1)}" text-anchor="end">${esc(cfg.refLine.label || "")}</text>` : ""}
      ${cfg.series.map((s) => `<path d="${pathOf(s.vals || [])}" fill="none" stroke="${s.color || "var(--violet)"}" stroke-width="${s.width || 2}" stroke-linecap="round" stroke-linejoin="round" ${s.dash ? `stroke-dasharray="${s.dash}"` : ""}/>`).join("")}
      <line class="sim2-hair" x1="0" x2="0" y1="${T}" y2="${H - B}" stroke="var(--line-2)" stroke-width="1" visibility="hidden"/>
      <circle class="sim2-hdot" r="4" fill="var(--violet)" stroke="var(--panel)" stroke-width="2" visibility="hidden"/>
    </svg>`;

    const svg = container.querySelector("svg");
    const hair = svg.querySelector(".sim2-hair");
    const hdot = svg.querySelector(".sim2-hdot");
    svg.addEventListener("pointermove", (e) => {
      const r = svg.getBoundingClientRect();
      const px = (e.clientX - r.left) * W / r.width;
      const idx = Math.max(0, Math.min(n - 1, Math.round((px - L) / (W - L - R) * (n - 1))));
      const cx = X(idx);
      hair.setAttribute("x1", cx); hair.setAttribute("x2", cx); hair.setAttribute("visibility", "visible");
      const firstVal = cfg.series[0] && cfg.series[0].vals ? cfg.series[0].vals[idx] : null;
      if (firstVal != null && Number.isFinite(+firstVal)) {
        hdot.setAttribute("cx", cx); hdot.setAttribute("cy", Y(+firstVal)); hdot.setAttribute("visibility", "visible");
      } else hdot.setAttribute("visibility", "hidden");
      if (cfg.tipRows && window.UI && UI.tip) {
        const t = cfg.tipRows(idx);
        if (t) UI.tip.show(UI.tip.rows(t.title, t.rows), e.clientX, e.clientY);
      }
    });
    svg.addEventListener("pointerleave", () => {
      hair.setAttribute("visibility", "hidden");
      hdot.setAttribute("visibility", "hidden");
      if (window.UI && UI.tip) UI.tip.hide();
    });
  }

  /* ================================================================ 3D / 2D Interactive Vector Canvas (Interpretable & Clean) */
  function drawPillLabel(ctx, text, x, y, bg, border, fg, font = "600 11px Inter, system-ui, sans-serif") {
    ctx.save();
    ctx.font = font;
    const tw = ctx.measureText(text).width;
    const padX = 6, h = 19, w = tw + padX * 2;
    const rx = x, ry = y - h / 2;
    ctx.fillStyle = bg;
    ctx.strokeStyle = border;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect ? ctx.roundRect(rx, ry, w, h, 4) : ctx.rect(rx, ry, w, h);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = fg;
    ctx.textBaseline = "middle";
    ctx.fillText(text, rx + padX, y + 0.5);
    ctx.restore();
    return { x: rx, y: ry, w, h };
  }

  function mountVectorCanvas(hostBox, opts) {
    // opts: { nodes, overlayNodes?, neighborIds?, clusters?, axisLabels?, showClusters?, space, dim ("quad"|"3d"|"2d"), be, selectedId, mini?, fs?, onSelect, yaw, pitch, zoom, onCamera }
    const isQuad = (opts.dim || "quad") === "quad";
    const wrapCls = `sim2-canvas-wrap${opts.mini ? " mini" : ""}${opts.fs ? " fs" : ""}`;
    const ax = opts.axisLabels || {};
    hostBox.innerHTML = `<div class="sim2-canvas-box">
      <div class="${wrapCls}" style="${isQuad ? "cursor:default" : ""}">
        <canvas></canvas>
        ${!isQuad ? `<div class="sim2-canvas-actions">
          <button type="button" class="sim2-btn xs" data-act="zoomin" title="Zoom in">+</button>
          <button type="button" class="sim2-btn xs" data-act="zoomout" title="Zoom out">−</button>
          <button type="button" class="sim2-btn xs" data-act="reset" title="Reset camera">Reset</button>
        </div>` : ""}
      </div>
      <div class="sim2-canvas-footer">
        <div class="sim2-canvas-legend">
          <span><i class="sim2-dot good"></i>Above break-even (${esc(roas1(opts.be))})</span>
          <span><i class="sim2-dot bad"></i>Below break-even</span>
          <span><i class="sim2-ring-ic"></i>${opts.overlayNodes && opts.overlayNodes.length ? "Closest vector lookalikes" : "Open today / vector twins"}</span>
          ${opts.overlayNodes && opts.overlayNodes.length ? '<span class="sim2-vio"><b>★</b> Uploaded creative (optimized ROAS)</span>' : ""}
        </div>
        <span>${isQuad ? "Hover any dot · Click to inspect & trace vector neighbors" : opts.dim === "3d" ? "Drag to rotate · Scroll to zoom · Click dot to inspect" : "2D vector projection · Scroll to zoom · Click dot to inspect"}</span>
      </div>
      ${(!isQuad && !opts.mini && ax.x && ax.y) ? `<div class="sim2-axis-strip">
        <span><b>Left ↔ Right:</b> ${esc(ax.x.neg)} ↔ ${esc(ax.x.pos)}</span>
        <span><b>Bottom ↔ Top:</b> ${esc(ax.y.neg)} ↔ ${esc(ax.y.pos)}</span>
      </div>` : ""}
    </div>`;

    const wrap = hostBox.querySelector(".sim2-canvas-wrap");
    const canvas = wrap.querySelector("canvas");
    const ctx = canvas.getContext("2d");
    let yaw = opts.yaw ?? 0.62, pitch = opts.pitch ?? 0.36, zoom = opts.zoom ?? 1.0;
    let projected = [];
    let hoverIdx = -1;

    const lookalikeSet = new Set();
    if (opts.overlayNodes) {
      opts.overlayNodes.forEach((ov) => (ov.lookalikeIds || []).forEach((id) => lookalikeSet.add(id)));
    }
    const selNeighborSet = new Set(opts.neighborIds || []);

    const spKey = opts.space || "joint";
    // Compute robust center & spread of visible points for 3D/2D PCA views
    const allPtsForFit = [
      ...(opts.nodes || []).map((n) => (n.coords && n.coords[spKey]) || [n.x || 0, n.y || 0, n.z || 0]),
      ...(opts.overlayNodes || []).map((ov) => (ov.coords && ov.coords[spKey]) || [0, 0, 0]),
    ];
    let cx0 = 0, cy0 = 0, cz0 = 0, normScale = 1.0;
    if (!isQuad && allPtsForFit.length >= 3) {
      const qVal = (arr, p) => {
        const s = arr.slice().sort((a, b) => a - b);
        return s[Math.max(0, Math.min(s.length - 1, Math.floor(p * (s.length - 1))))];
      };
      const xs = allPtsForFit.map((p) => p[0]), ys = allPtsForFit.map((p) => p[1]), zs = allPtsForFit.map((p) => p[2]);
      cx0 = qVal(xs, 0.5); cy0 = qVal(ys, 0.5); cz0 = qVal(zs, 0.5);
      const sx = Math.max(0.08, (qVal(xs, 0.94) - qVal(xs, 0.06)) / 2);
      const sy = Math.max(0.08, (qVal(ys, 0.94) - qVal(ys, 0.06)) / 2);
      const sz = Math.max(0.08, (qVal(zs, 0.94) - qVal(zs, 0.06)) / 2);
      normScale = 0.88 / Math.max(sx, sy, sz, 0.12);
      normScale = Math.max(0.85, Math.min(4.2, normScale));
    }
    const normCoord = (c) => [
      Math.max(-1.35, Math.min(1.35, ((c[0] || 0) - cx0) * normScale)),
      Math.max(-1.35, Math.min(1.35, ((c[1] || 0) - cy0) * normScale)),
      Math.max(-1.35, Math.min(1.35, ((c[2] || 0) - cz0) * normScale)),
    ];

    const projectPt = (x, y, z, w, h) => {
      if (opts.dim === "2d") {
        const sc = Math.min(w, h) * 0.37 * zoom;
        return { sx: w / 2 + x * sc, sy: h / 2 - y * sc, depth: 0, scale: 1 };
      }
      const cy = Math.cos(yaw), sy = Math.sin(yaw);
      const cp = Math.cos(pitch), sp = Math.sin(pitch);
      const x1 = x * cy - z * sy;
      const z1 = x * sy + z * cy;
      const y2 = y * cp - z1 * sp;
      const z2 = y * sp + z1 * cp;
      const fov = 3.1;
      const persp = fov / (fov + z2 + 1.45);
      const sc = Math.min(w, h) * 0.42 * zoom;
      return { sx: w / 2 + x1 * sc * persp, sy: h / 2 - y2 * sc * persp, depth: z2, scale: persp };
    };

    function draw() {
      const rect = wrap.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(260, rect.width || 600);
      const h = Math.max(220, rect.height || 440);
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      const cLine = cssVar("--grid", "rgba(128,128,128,0.18)");
      const cFaint = cssVar("--faint", "#777");
      const cPos = cssVar("--pos", "#22c55e");
      const cNeg = cssVar("--neg", "#ef4444");
      const cVio = cssVar("--violet", "#7c6cf0");
      const cText = cssVar("--text", "#eee");
      const cPanel = cssVar("--panel", "#15171d");
      const cBorder = cssVar("--line-2", "rgba(128,128,128,0.35)");
      const be = Math.max(0.5, opts.be || 2.5);
      const hasOverlay = !!(opts.overlayNodes && opts.overlayNodes.length);

      if (isQuad) {
        // ---- INTERPRETABLE QUADRANT MAP: X = Spend scale (log), Y = ROAS, horizontal Break-even line, glowing Vector Similarity arcs ----
        const padL = opts.mini ? 44 : 52, padR = 16, padT = 18, padB = 34;
        const pw = Math.max(120, w - padL - padR), ph = Math.max(100, h - padT - padB);
        const spends = [
          ...(opts.nodes || []).map((n) => Math.max(100, +(n.spend || 0))),
          ...(opts.overlayNodes || []).map((ov) => Math.max(100, +(ov.est_spend || 15000))),
        ];
        const roases = [
          be * 1.45,
          ...(opts.nodes || []).map((n) => Math.min(be * 2.8, Math.max(0, +(n.roas || 0)))),
          ...(opts.overlayNodes || []).map((ov) => Math.min(be * 2.8, Math.max(0, +(ov.with_roas || 0)))),
        ];
        const minLogS = Math.floor(Math.log10(Math.max(100, Math.min(...(spends.length ? spends : [1000])))));
        const maxLogS = Math.ceil(Math.log10(Math.max(10000, Math.max(...(spends.length ? spends : [100000])))));
        const spanLog = Math.max(1, maxLogS - minLogS);
        const yMax = Math.max(be * 1.6, Math.ceil(Math.max(...roases, be * 1.5) * 1.1));
        const qX = (sp) => padL + ((Math.log10(Math.max(100, sp)) - minLogS) / spanLog) * pw;
        const qY = (rv) => padT + (1 - Math.max(0, Math.min(yMax, rv)) / yMax) * ph;

        const sortedSp = spends.slice().sort((a, b) => a - b);
        const medSp = sortedSp.length ? sortedSp[Math.floor(sortedSp.length * 0.55)] : 15000;
        const beY = qY(be);
        const splitX = qX(medSp);

        // Soft quadrant background tints
        ctx.fillStyle = cPos; ctx.globalAlpha = 0.05;
        ctx.fillRect(splitX, padT, padL + pw - splitX, Math.max(0, beY - padT));
        ctx.fillStyle = cVio; ctx.globalAlpha = 0.045;
        ctx.fillRect(padL, padT, Math.max(0, splitX - padL), Math.max(0, beY - padT));
        ctx.fillStyle = cNeg; ctx.globalAlpha = 0.048;
        ctx.fillRect(splitX, beY, padL + pw - splitX, Math.max(0, padT + ph - beY));
        ctx.globalAlpha = 1;

        // Live counts per quadrant for instant portfolio balance comprehension
        let qGems = 0, qScale = 0, qTests = 0, qLeaks = 0;
        (opts.nodes || []).forEach((n) => {
          const sp = Math.max(100, +(n.spend || 100)), rv = Math.max(0, +(n.roas || 0));
          if (rv >= be && sp >= medSp) qScale++;
          else if (rv >= be && sp < medSp) qGems++;
          else if (rv < be && sp >= medSp) qLeaks++;
          else qTests++;
        });

        // Horizontal Y grid & ROAS labels
        const yStep = yMax > 14 ? 4 : yMax > 8 ? 2 : 1;
        ctx.strokeStyle = cLine; ctx.lineWidth = 1;
        ctx.font = "500 10.5px Inter, system-ui, sans-serif";
        ctx.fillStyle = cFaint; ctx.textAlign = "right"; ctx.textBaseline = "middle";
        for (let v = 0; v <= yMax; v += yStep) {
          const yy = qY(v);
          ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(padL + pw, yy); ctx.stroke();
          ctx.fillText(v + "×", padL - 7, yy);
        }

        // Vertical X log-spend grid & labels
        ctx.textAlign = "center"; ctx.textBaseline = "top";
        for (let p10 = minLogS; p10 <= maxLogS; p10++) {
          const val = Math.pow(10, p10);
          const xx = qX(val);
          ctx.beginPath(); ctx.moveTo(xx, padT); ctx.lineTo(xx, padT + ph); ctx.stroke();
          ctx.fillText(inr(val), xx, padT + ph + 7);
        }
        ctx.fillStyle = cFaint; ctx.textAlign = "right";
        ctx.fillText("Spend scale →", padL + pw, padT + ph + 20);

        // Median spend split line
        ctx.save();
        ctx.setLineDash([3, 4]); ctx.strokeStyle = cBorder; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(splitX, padT); ctx.lineTo(splitX, padT + ph); ctx.stroke();
        ctx.restore();

        // Break-even horizontal rule
        ctx.save();
        ctx.setLineDash([5, 4]); ctx.strokeStyle = cNeg; ctx.lineWidth = 1.3; ctx.globalAlpha = 0.85;
        ctx.beginPath(); ctx.moveTo(padL, beY); ctx.lineTo(padL + pw, beY); ctx.stroke();
        ctx.setLineDash([]); ctx.globalAlpha = 1;
        ctx.font = "600 10.5px Inter, system-ui, sans-serif";
        ctx.fillStyle = cNeg; ctx.textAlign = "right"; ctx.textBaseline = "bottom";
        ctx.fillText(`Break-even ${roas1(be)}`, padL + pw - 4, beY - 3);
        ctx.restore();

        // Clean corner quadrant labels with live counts (never block dots)
        ctx.save();
        ctx.font = "600 10px Inter, system-ui, sans-serif";
        ctx.globalAlpha = 0.82;
        ctx.textBaseline = "top";
        ctx.textAlign = "left"; ctx.fillStyle = cVio;
        ctx.fillText(opts.mini ? `HIGH ROAS · ${qGems}` : `HIDDEN GEMS · SCALE UP (${qGems})`, padL + 8, padT + 6);
        ctx.textAlign = "right"; ctx.fillStyle = cPos;
        ctx.fillText(opts.mini ? `SCALED WINNERS · ${qScale}` : `SCALE & PROTECT (${qScale})`, padL + pw - 8, padT + 6);
        ctx.textBaseline = "bottom";
        ctx.textAlign = "left"; ctx.fillStyle = cFaint;
        ctx.fillText(`SMALL TESTS (${qTests})`, padL + 8, padT + ph - 6);
        ctx.textAlign = "right"; ctx.fillStyle = cNeg;
        ctx.fillText(opts.mini ? `HIGH-SPEND LEAKS · ${qLeaks}` : `MONEY LEAKS · PAUSE / FIX (${qLeaks})`, padL + pw - 8, padT + ph - 6);
        ctx.restore();

        // Project nodes into quadrant coords
        projected = (opts.nodes || []).map((n) => {
          const sx = qX(Math.max(100, +(n.spend || 100)));
          const sy = qY(Math.max(0, +(n.roas || 0)));
          const baseR = Math.max(3.2, Math.min(8.5, 2.6 + Math.log10(Math.max(100, +(n.spend || 100))) * 0.95));
          return { n, sx, sy, depth: 0, scale: 1, r: baseR, overlay: false, isLookalike: lookalikeSet.has(n.id) || selNeighborSet.has(n.id) };
        });
        if (hasOverlay) {
          opts.overlayNodes.forEach((ov, idx) => {
            const estSp = ov.est_spend || (medSp * (0.7 + idx * 0.22));
            const sx = qX(estSp);
            const sy = qY(ov.with_roas || 0);
            const rawY = qY(ov.without_roas || 0);
            projected.push({ n: ov, sx, sy, rawY, depth: 0, scale: 1, r: 9.5, overlay: true, isLookalike: false });
          });
        }
      } else {
        // ---- 3D / 2D VECTOR PROJECTION VIEW ----
        const axes = [
          { a: [-1.05, 0, 0], b: [1.05, 0, 0] },
          { a: [0, -1.05, 0], b: [0, 1.05, 0] },
          ...(opts.dim === "3d" ? [{ a: [0, 0, -1.05], b: [0, 0, 1.05] }] : []),
        ];
        ctx.strokeStyle = cLine;
        ctx.lineWidth = 1;
        axes.forEach((a) => {
          const p1 = projectPt(a.a[0], a.a[1], a.a[2], w, h);
          const p2 = projectPt(a.b[0], a.b[1], a.b[2], w, h);
          ctx.beginPath(); ctx.moveTo(p1.sx, p1.sy); ctx.lineTo(p2.sx, p2.sy); ctx.stroke();
        });

        projected = (opts.nodes || []).map((n) => {
          const c = normCoord((n.coords && n.coords[spKey]) || [n.x || 0, n.y || 0, n.z || 0]);
          const p = projectPt(c[0], c[1], c[2], w, h);
          const baseR = Math.max(2.6, Math.min(9.2, 2.2 + Math.log10(Math.max(10, (n.spend || 0) + 10)) * 1.2));
          return { n, ...p, r: baseR * (opts.dim === "3d" ? Math.max(0.68, p.scale * 1.12) : 1), overlay: false, isLookalike: lookalikeSet.has(n.id) || selNeighborSet.has(n.id) };
        });
        if (hasOverlay) {
          opts.overlayNodes.forEach((ov) => {
            const c = normCoord((ov.coords && ov.coords[spKey]) || [0, 0, 0]);
            const p = projectPt(c[0], c[1], c[2], w, h);
            projected.push({ n: ov, ...p, r: 9.5, overlay: true, isLookalike: false });
          });
        }
        projected.sort((a, b) => (a.overlay !== b.overlay ? (a.overlay ? 1 : -1) : b.depth - a.depth));
      }

      // Draw glowing curved Constellation Vector Similarity arcs:
      // (a) from uploaded stars to their closest historical lookalikes
      // (b) from selected creative dot to its nearest vector neighbors
      const byId = new Map(projected.filter((p) => !p.overlay).map((p) => [p.n.id, p]));
      const drawArc = (x1, y1, x2, y2, alpha, lw) => {
        const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
        const dx = x2 - x1, dy = y2 - y1;
        const bend = Math.min(34, Math.hypot(dx, dy) * 0.16);
        const cx = mx - (dy / (Math.hypot(dx, dy) || 1)) * bend;
        const cy = my + (dx / (Math.hypot(dx, dy) || 1)) * bend;
        ctx.save();
        ctx.beginPath();
        ctx.setLineDash([4, 3]);
        ctx.strokeStyle = cVio;
        ctx.lineWidth = lw;
        ctx.globalAlpha = alpha;
        ctx.moveTo(x1, y1);
        ctx.quadraticCurveTo(cx, cy, x2, y2);
        ctx.stroke();
        ctx.restore();
      };
      if (hasOverlay) {
        projected.filter((p) => p.overlay).forEach((ov) => {
          if (isQuad && ov.rawY != null && Math.abs(ov.rawY - ov.sy) > 4) {
            ctx.save();
            ctx.strokeStyle = cVio; ctx.lineWidth = 2; ctx.globalAlpha = 0.85;
            ctx.beginPath(); ctx.moveTo(ov.sx, ov.rawY); ctx.lineTo(ov.sx, ov.sy); ctx.stroke();
            ctx.fillStyle = cBorder;
            ctx.beginPath(); ctx.arc(ov.sx, ov.rawY, 3.2, 0, Math.PI * 2); ctx.fill();
            ctx.restore();
          }
          (ov.n.lookalikeIds || []).slice(0, 3).forEach((lid) => {
            const t = byId.get(lid);
            if (!t) return;
            drawArc(ov.sx, ov.sy, t.sx, t.sy, 0.65, 1.35);
          });
        });
      } else if (opts.selectedId && selNeighborSet.size) {
        const src = byId.get(opts.selectedId);
        if (src) {
          // Subtle constellation spotlight radial glow behind selected creative
          const radGlow = ctx.createRadialGradient(src.sx, src.sy, 2, src.sx, src.sy, 46);
          radGlow.addColorStop(0, cVio);
          radGlow.addColorStop(1, "rgba(124,108,240,0)");
          ctx.save();
          ctx.globalAlpha = 0.18;
          ctx.fillStyle = radGlow;
          ctx.beginPath(); ctx.arc(src.sx, src.sy, 46, 0, Math.PI * 2); ctx.fill();
          ctx.restore();
          selNeighborSet.forEach((nid) => {
            const t = byId.get(nid);
            if (!t || nid === opts.selectedId) return;
            drawArc(src.sx, src.sy, t.sx, t.sy, 0.72, 1.45);
          });
        }
      }

      // Draw regular dots with subtle personality: constellation beacon rings for live open ads & spotlight glow for selected
      projected.forEach((pt, idx) => {
        if (pt.overlay) return;
        const isSel = opts.selectedId && pt.n.id === opts.selectedId;
        const isHov = idx === hoverIdx;
        const prof = (pt.n.roas || 0) >= be;
        let alpha;
        if (hasOverlay) {
          alpha = (pt.isLookalike || isSel || isHov) ? 0.94 : (opts.mini ? 0.2 : 0.24);
        } else if (opts.selectedId && selNeighborSet.size) {
          alpha = (isSel || isHov || pt.isLookalike || pt.n.is_live) ? 0.95 : 0.30;
        } else {
          alpha = (pt.n.is_live || isSel || isHov) ? 0.95 : Math.max(0.32, Math.min(0.84, 0.72 - pt.depth * 0.16));
        }
        const dotR = pt.r + (isSel ? 3.0 : isHov ? 2.0 : pt.isLookalike ? 1.2 : 0);
        if (!hasOverlay && pt.n.is_live && !opts.mini) {
          ctx.save();
          ctx.beginPath();
          ctx.arc(pt.sx, pt.sy, dotR + 6.5, 0, Math.PI * 2);
          ctx.strokeStyle = cVio;
          ctx.globalAlpha = 0.22;
          ctx.lineWidth = 1.2;
          ctx.stroke();
          ctx.restore();
        }
        ctx.beginPath();
        ctx.arc(pt.sx, pt.sy, dotR, 0, Math.PI * 2);
        ctx.fillStyle = prof ? cPos : cNeg;
        ctx.globalAlpha = alpha;
        ctx.fill();
        ctx.globalAlpha = 1;
        if (isSel || isHov || pt.isLookalike || (!hasOverlay && pt.n.is_live)) {
          ctx.beginPath();
          ctx.arc(pt.sx, pt.sy, dotR + (isSel ? 3.2 : 2.2), 0, Math.PI * 2);
          ctx.strokeStyle = isSel ? cText : cVio;
          ctx.lineWidth = isSel ? 2.2 : 1.5;
          ctx.stroke();
        }
      });

      // Optional cluster badges in 3D/2D mode ONLY when explicitly toggled ON (off by default to avoid clutter!)
      const placedBoxes = [];
      const overlaps = (b) => placedBoxes.some((a) => !(b.x + b.w + 4 < a.x || a.x + a.w + 4 < b.x || b.y + b.h + 4 < a.y || a.y + a.h + 4 < b.y));

      if (!isQuad && opts.showClusters && opts.clusters && opts.clusters.length && !hasOverlay) {
        opts.clusters.slice(0, opts.fs ? 6 : 4).forEach((cl) => {
          const c = normCoord((cl.coords && cl.coords[spKey]) || [0, 0, 0]);
          const p = projectPt(c[0], c[1], c[2], w, h);
          const lbl = `${cl.label} · ${roas1(cl.avg_roas)}`;
          ctx.font = "600 10.5px Inter, system-ui, sans-serif";
          const tw = ctx.measureText(lbl).width + 12;
          const bx = Math.max(8, Math.min(w - tw - 8, p.sx - tw / 2));
          const by = Math.max(14, Math.min(h - 14, p.sy));
          const shifts = [[0, 0], [0, -26], [0, 26], [56, -18], [-56, 18], [0, -52], [0, 52]];
          for (const [dx, dy] of shifts) {
            const cx = Math.max(8, Math.min(w - tw - 8, bx + dx));
            const cy = Math.max(14, Math.min(h - 14, by + dy));
            const cand = { x: cx, y: cy - 9.5, w: tw, h: 19 };
            if (!overlaps(cand)) {
              const b = drawPillLabel(ctx, lbl, cx, cy, cPanel, cl.avg_roas >= be ? cPos : cBorder, cText, "600 10.5px Inter, system-ui, sans-serif");
              placedBoxes.push(b);
              break;
            }
          }
        });
      }

      // Draw uploaded creative stars + compact non-overlapping labels (numbered pills in mini mode so nothing clips)
      projected.filter((p) => p.overlay).forEach((pt, oi) => {
        ctx.save();
        ctx.translate(pt.sx, pt.sy);
        ctx.fillStyle = cVio;
        ctx.strokeStyle = cText;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        for (let k = 0; k < 10; k++) {
          const rad = k % 2 === 0 ? 9.5 : 4.2;
          const ang = (k * Math.PI) / 5 - Math.PI / 2;
          const px = Math.cos(ang) * rad, py = Math.sin(ang) * rad;
          if (k === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
        }
        ctx.closePath(); ctx.fill(); ctx.stroke();
        ctx.restore();

        const rawShort = String(pt.n.name || "").replace(/\.(png|jpg|jpeg|webp|mp4|mov)$/i, "");
        const shortName = rawShort.length > 16 ? rawShort.slice(0, 15) + "…" : rawShort;
        const lblText = opts.mini ? `#${oi + 1} · ${roas1(pt.n.with_roas)}` : (isQuad ? `${shortName} (${roas1(pt.n.with_roas)})` : shortName);
        ctx.font = "600 10.5px Inter, system-ui, sans-serif";
        const tw = ctx.measureText(lblText).width + 12;
        const minX = isQuad ? (opts.mini ? 46 : 54) : 8;
        const candidates = [
          [pt.sx + 12, pt.sy],
          [pt.sx - tw - 12, pt.sy],
          [pt.sx + 12, pt.sy - 22],
          [pt.sx + 12, pt.sy + 22],
          [pt.sx - tw - 12, pt.sy - 22],
          [pt.sx - tw - 12, pt.sy + 22],
        ];
        let chosen = candidates[0];
        for (const [cx, cy] of candidates) {
          const clampedX = Math.max(minX, Math.min(w - tw - 8, cx));
          const clampedY = Math.max(24, Math.min(h - 38, cy));
          const cand = { x: clampedX, y: clampedY - 9.5, w: tw, h: 19 };
          if (!overlaps(cand)) { chosen = [clampedX, clampedY]; break; }
        }
        const box = drawPillLabel(ctx, lblText, Math.max(minX, Math.min(w - tw - 8, chosen[0])), Math.max(24, Math.min(h - 38, chosen[1])), cPanel, cVio, cText, "600 10.5px Inter, system-ui, sans-serif");
        placedBoxes.push(box);
      });
    }

    const hitTest = (mx, my) => {
      let best = -1, bestD = 16;
      for (let i = projected.length - 1; i >= 0; i--) {
        const p = projected[i];
        const d = Math.hypot(mx - p.sx, my - p.sy);
        if (d < Math.max(p.r + 5, 10) && d < bestD) { best = i; bestD = d; }
      }
      return best;
    };

    let dragging = false, moved = false, lx = 0, ly = 0;
    canvas.addEventListener("pointerdown", (e) => {
      dragging = true; moved = false; lx = e.clientX; ly = e.clientY;
      canvas.setPointerCapture?.(e.pointerId);
    });
    canvas.addEventListener("pointermove", (e) => {
      const r = canvas.getBoundingClientRect();
      const mx = e.clientX - r.left, my = e.clientY - r.top;
      if (dragging && opts.dim === "3d") {
        const dx = e.clientX - lx, dy = e.clientY - ly;
        if (Math.abs(dx) + Math.abs(dy) > 2) moved = true;
        lx = e.clientX; ly = e.clientY;
        yaw += dx * 0.008;
        pitch = Math.max(-1.4, Math.min(1.4, pitch + dy * 0.008));
        if (opts.onCamera) opts.onCamera(yaw, pitch, zoom);
        draw();
        return;
      }
      const hi = hitTest(mx, my);
      if (hi !== hoverIdx) { hoverIdx = hi; draw(); }
      if (hi >= 0 && window.UI && UI.tip) {
        const p = projected[hi];
        const n = p.n;
        if (p.overlay) {
          UI.tip.show(UI.tip.rows("★ " + n.name, [
            { value: roas(n.with_roas), name: "with optimizations", color: "var(--violet)" },
            { value: roas(n.without_roas), name: "without optimizations", color: "var(--muted)" },
            { value: n.bucket_label || n.bucket, name: "predicted bucket", color: "var(--text)" },
          ]), e.clientX, e.clientY);
        } else {
          UI.tip.show(UI.tip.rows(String(n.name || n.id).slice(0, 44), [
            { value: roas(n.roas), name: "ROAS", color: n.roas >= opts.be ? "var(--pos)" : "var(--neg)" },
            { value: inr(n.spend), name: "spend", color: "var(--text)" },
            { value: inr(n.gp, { sign: true }), name: "profit after ads", color: n.gp >= 0 ? "var(--pos)" : "var(--neg)" },
            ...(n.cluster_label ? [{ value: n.cluster_label, name: "cluster", color: "var(--violet)" }] : []),
            ...(n.is_live ? [{ value: "Open today", name: "status", color: "var(--violet)" }] : []),
          ]), e.clientX, e.clientY);
        }
      } else if (window.UI && UI.tip) UI.tip.hide();
    });
    canvas.addEventListener("pointerup", (e) => {
      if (dragging && !moved) {
        const r = canvas.getBoundingClientRect();
        const hi = hitTest(e.clientX - r.left, e.clientY - r.top);
        if (hi >= 0 && !projected[hi].overlay && opts.onSelect) opts.onSelect(projected[hi].n);
      }
      dragging = false;
    });
    canvas.addEventListener("pointerleave", () => { dragging = false; hoverIdx = -1; draw(); if (window.UI && UI.tip) UI.tip.hide(); });
    canvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      zoom = Math.max(0.55, Math.min(2.8, zoom * (e.deltaY < 0 ? 1.1 : 0.91)));
      if (opts.onCamera) opts.onCamera(yaw, pitch, zoom);
      draw();
    }, { passive: false });
    const zIn = wrap.querySelector('[data-act="zoomin"]');
    const zOut = wrap.querySelector('[data-act="zoomout"]');
    const zRst = wrap.querySelector('[data-act="reset"]');
    if (zIn) zIn.onclick = () => { zoom = Math.min(2.8, zoom * 1.18); opts.onCamera?.(yaw, pitch, zoom); draw(); };
    if (zOut) zOut.onclick = () => { zoom = Math.max(0.55, zoom * 0.85); opts.onCamera?.(yaw, pitch, zoom); draw(); };
    if (zRst) zRst.onclick = () => { yaw = 0.62; pitch = 0.36; zoom = 1.0; opts.onCamera?.(yaw, pitch, zoom); draw(); };
    const ro = new ResizeObserver(() => draw());
    ro.observe(wrap);
    draw();
    return { redraw: draw, disconnect: () => ro.disconnect() };
  }

  /* ================================================================ TAB 1: VECTOR SPACE MAP (PRD 13) */
  async function renderVectorTab(host, api, onJumpToLive, nav) {
    ST.api = api;
    ST.nav = nav || ST.nav;
    const S = ST.space;
    const G = ST.global;
    host.innerHTML = `<div class="sim2-shell" id="sim2-vec-root">
      <div class="sim2-topbar">
        <div class="sim2-controls">
          <div class="sim2-seg" id="sv-space" role="tablist" aria-label="Vector space">
            ${[["joint", "Joint"], ["sem", "Semantic"], ["perf", "Performance"]].map(([v, l]) => `<button type="button" data-v="${v}" class="${S.mode === v ? "on" : ""}">${l}</button>`).join("")}
          </div>
          <div class="sim2-seg" id="sv-level" role="tablist" aria-label="Hierarchy level">
            ${[["ad", "Ads"], ["adset", "Ad sets"], ["campaign", "Campaigns"]].map(([v, l]) => `<button type="button" data-v="${v}" class="${S.level === v ? "on" : ""}">${l}</button>`).join("")}
          </div>
          <div class="sim2-seg" id="sv-dim" aria-label="Map view">
            ${[["quad", "Quadrant"], ["3d", "3D Vector"], ["2d", "2D Vector"]].map(([v, l]) => `<button type="button" data-v="${v}" class="${S.dim === v ? "on" : ""}">${l}</button>`).join("")}
          </div>
          <select class="sim2-select" id="sv-density" aria-label="Map clarity">
            <option value="top150" ${S.density === "top150" ? "selected" : ""}>Top 150 by spend (clear)</option>
            <option value="live" ${S.density === "live" ? "selected" : ""}>Open today only</option>
            <option value="winners" ${S.density === "winners" ? "selected" : ""}>Winners above break-even</option>
            <option value="all" ${S.density === "all" ? "selected" : ""}>Show all indexed</option>
          </select>
          <select class="sim2-select" id="sv-filter" aria-label="Bucket filter">
            <option value="all" ${S.filter === "all" ? "selected" : ""}>All buckets</option>
            <option value="evergreen_scaler" ${S.filter === "evergreen_scaler" ? "selected" : ""}>Evergreen scalers</option>
            <option value="fast_burner" ${S.filter === "fast_burner" ? "selected" : ""}>Fast burners</option>
            <option value="sub_breakeven" ${S.filter === "sub_breakeven" ? "selected" : ""}>Below break-even</option>
          </select>
          <button type="button" class="sim2-btn sm ${S.showClusters ? "active" : ""}" id="sv-cl-tog">Clusters: ${S.showClusters ? "ON" : "OFF"}</button>
          <input type="search" class="sim2-input" id="sv-search" placeholder="Search creative or campaign…" value="${esc(S.search)}" style="width:185px"/>
        </div>
        <span class="sim2-meta-pill" id="sv-meta">Loading…</span>
      </div>
      <div id="sv-kpis"></div>
      <div id="sv-dna-playbook" class="sim2-dna-wrap"></div>
      <div id="sv-bt-box"></div>
      <div id="sv-clusters-strip" class="sim2-clusters-bar"></div>
      <div class="sim2-grid-2">
        <div class="sim2-card">
          <div class="sim2-card-hd">
            <div>
              <h3>Creative Vector Space <span class="sim2-tag" id="sv-var"></span></h3>
              <p class="sim2-sub" id="sv-guide">${esc(SPACE_GUIDE[S.mode] || "")}</p>
            </div>
            <div class="sim2-card-hd-r">
              <span class="sim2-sub" id="sv-count"></span>
              ${expandBtnHtml("sv-expand", "Full screen")}
            </div>
          </div>
          <div id="sv-canvas"><div class="sk" style="height:450px"></div></div>
        </div>
        <div class="sim2-card">
          <div class="sim2-card-hd"><h3>Selected Creative &amp; Nearest Neighbors</h3></div>
          <div class="sim2-inspector" id="sv-insp"><p class="sim2-sub">Click a dot to see its closest matches.</p></div>
        </div>
      </div>
    </div>`;

    const bindSeg = (id, fn) => host.querySelectorAll(`#${id} button`).forEach((b) => {
      b.onclick = () => {
        host.querySelectorAll(`#${id} button`).forEach((x) => x.classList.toggle("on", x === b));
        fn(b.dataset.v);
      };
    });
    bindSeg("sv-space", (v) => { S.mode = v; host.querySelector("#sv-guide").textContent = SPACE_GUIDE[v] || ""; loadAndDraw(); });
    bindSeg("sv-level", (v) => { S.level = v; S.selectedId = null; S.neighborData = null; S.clusterId = ""; loadAndDraw(); });
    bindSeg("sv-dim", (v) => { S.dim = v; drawMap(); });
    host.querySelector("#sv-density").onchange = (e) => { S.density = e.target.value; drawMap(); };
    host.querySelector("#sv-filter").onchange = (e) => { S.filter = e.target.value; drawMap(); };
    host.querySelector("#sv-cl-tog").onclick = (e) => {
      S.showClusters = !S.showClusters;
      e.currentTarget.classList.toggle("active", S.showClusters);
      e.currentTarget.textContent = `Clusters: ${S.showClusters ? "ON" : "OFF"}`;
      drawMap();
    };
    host.querySelector("#sv-search").oninput = (e) => { S.search = e.target.value.trim().toLowerCase(); drawMap(); };
    host.querySelector("#sv-expand").onclick = () => openVectorFullscreen();

    function filteredNodes() {
      if (!S.data) return [];
      const be = S.data.meta.breakeven_roas;
      let list = (S.data.nodes || []).filter((n) => {
        if (S.clusterId && n.cluster_id !== S.clusterId) return false;
        if (S.density === "live" && !n.is_live) return false;
        if (S.density === "winners" && (n.roas || 0) < be) return false;
        if (S.filter !== "all" && n.bucket !== S.filter) return false;
        if (S.search && !`${n.name} ${n.campaign_name} ${n.adset_name} ${n.angle} ${n.format || ""} ${n.cluster_label || ""}`.toLowerCase().includes(S.search)) return false;
        return true;
      });
      if (S.density === "top150" && !S.search && !S.clusterId && S.filter === "all" && list.length > 150) {
        const live = list.filter((n) => n.is_live);
        const rest = list.filter((n) => !n.is_live).slice(0, Math.max(0, 150 - live.length));
        list = [...live, ...rest];
      }
      return list;
    }

    function drawDnaPlaybook() {
      const box = host.querySelector("#sv-dna-playbook");
      if (!box || !S.data || !(S.data.nodes || []).length) return;
      const nodes = S.data.nodes || [];
      const clusters = S.data.clusters || [];
      const be = S.data.meta.breakeven_roas || 2.5;
      const totalSpend = Math.max(1, nodes.reduce((s, n) => s + (+n.spend || 0), 0));

      // Aggregate creative formats for instant brand structure visibility
      const byFmt = new Map();
      nodes.forEach((n) => {
        const rawF = String(n.format || "Other").trim() || "Other";
        const key = rawF.replace(/_/g, " ");
        const cur = byFmt.get(key) || { name: key, count: 0, spend: 0, rev: 0, wins: 0, live: 0 };
        cur.count++;
        cur.spend += (+n.spend || 0);
        cur.rev += (+n.revenue || (+n.spend || 0) * (+n.roas || 0));
        if ((+n.roas || 0) >= be) cur.wins++;
        if (n.is_live) cur.live++;
        byFmt.set(key, cur);
      });
      const fmts = [...byFmt.values()]
        .map((f) => ({ ...f, roas: f.spend > 0 ? f.rev / f.spend : 0, share: f.spend / totalSpend, winRate: f.count ? (f.wins / f.count) * 100 : 0 }))
        .sort((a, b) => b.spend - a.spend)
        .slice(0, 6);

      // 1. What Worked: highest-spend profitable cluster or top profitable node
      const winCluster = clusters.filter((c) => (c.avg_roas || 0) >= be).sort((a, b) => (b.spend || 0) - (a.spend || 0))[0]
        || clusters.slice().sort((a, b) => (b.avg_roas || 0) - (a.avg_roas || 0))[0];
      const topWinner = nodes.filter((n) => (n.roas || 0) >= be).sort((a, b) => (b.spend || 0) - (a.spend || 0))[0] || nodes[0];

      // 2. What Didn't Work: highest-spend losing cluster
      const leakCluster = clusters.filter((c) => (c.avg_roas || 0) < be).sort((a, b) => (b.spend || 0) - (a.spend || 0))[0];
      const leakNodes = nodes.filter((n) => (n.roas || 0) < be);
      const leakSpend = leakNodes.reduce((s, n) => s + (+n.spend || 0), 0);
      // No losing cluster: the weak ads' own ROAS, weighted by spend
      const leakRoas = leakCluster ? leakCluster.avg_roas : leakSpend > 0 ? leakNodes.reduce((s, n) => s + (+n.roas || 0) * (+n.spend || 0), 0) / leakSpend : null;

      // 3. Launch Next: highest ROAS under-scaled pocket (Hidden Gem)
      const medSpend = nodes.map((n) => +n.spend || 0).sort((a, b) => a - b)[Math.floor(nodes.length * 0.5)] || 10000;
      const gemNodes = nodes.filter((n) => (n.roas || 0) >= be * 1.05 && (+n.spend || 0) < medSpend * 1.4).sort((a, b) => (b.roas || 0) - (a.roas || 0));
      const topGem = gemNodes[0] || topWinner;

      box.innerHTML = `
        <div class="sim2-dna-trio">
          <div class="sim2-dna-card win">
            <div class="sim2-dna-eyebrow"><span><i class="sim2-dot good"></i>1 · What worked</span><b class="num sim2-pos">${winCluster ? esc(roas1(winCluster.avg_roas)) : esc(roas1(topWinner.roas))} ROAS</b></div>
            <div class="sim2-dna-title">${esc(winCluster ? winCluster.label : topWinner.name)}</div>
            <div class="sim2-dna-meta">
              <span>Spend <b>${esc(inr(winCluster ? winCluster.spend : topWinner.spend))}</b></span>
              <span>Win rate <b>${winCluster ? winCluster.pct_above_be : 100}%</b></span>
              <span>Count <b>${winCluster ? winCluster.count : 1}</b></span>
            </div>
            <div class="sim2-dna-act">
              <button type="button" class="sim2-btn sm" id="dna-focus-win">Spotlight on map</button>
              <button type="button" class="sim2-btn sm primary" id="dna-clone-win">Clone DNA → Studio</button>
            </div>
          </div>
          <div class="sim2-dna-card leak">
            <div class="sim2-dna-eyebrow"><span><i class="sim2-dot bad"></i>2 · What didn't work</span><b class="num sim2-neg">${esc(inr(leakSpend))} below b/e</b></div>
            <div class="sim2-dna-title">${esc(leakCluster ? leakCluster.label : `${leakNodes.length} underperforming creatives`)}</div>
            <div class="sim2-dna-meta">
              <span>Pocket ROAS <b class="sim2-neg">${esc(leakRoas == null ? "—" : roas1(leakRoas))}</b></span>
              <span>Break-even <b>${esc(roas1(be))}</b></span>
              <span>Affected <b>${leakNodes.length}</b></span>
            </div>
            <div class="sim2-dna-act">
              <button type="button" class="sim2-btn sm" id="dna-focus-leak">Show leaks on map</button>
              <button type="button" class="sim2-btn sm" id="dna-fix-live">Review live cuts →</button>
            </div>
          </div>
          <div class="sim2-dna-card next">
            <div class="sim2-dna-eyebrow"><span><i class="sim2-dot vio"></i>3 · Launch next (Hidden gem)</span><b class="num sim2-vio">${gemNodes.length} high-ROAS gems</b></div>
            <div class="sim2-dna-title">${esc(topGem ? (topGem.cluster_label || topGem.name) : "Explore proposed blueprints")}</div>
            <div class="sim2-dna-meta">
              <span>Observed <b class="sim2-pos">${esc(roas1(topGem ? topGem.roas : be))}</b></span>
              <span>Low spend <b>${esc(inr(topGem ? topGem.spend : 0))}</b></span>
              <span>Format <b>${esc(topGem ? (topGem.format || "Mixed") : "–")}</b></span>
            </div>
            <div class="sim2-dna-act">
              <button type="button" class="sim2-btn sm primary" id="dna-open-prop">Proposed campaigns →</button>
              <button type="button" class="sim2-btn sm" id="dna-open-upload">Test creative</button>
            </div>
          </div>
        </div>
        ${fmts.length ? `<div class="sim2-fmt-strip">
          <div class="sim2-fmt-head">
            <h4>Brand Creative Structure · Formats &amp; Win Rates</h4>
            <span class="sim2-sub">Click a format to filter the map ${info(`Green means above ${roas1(be)} break-even ROAS.`)}</span>
          </div>
          <div class="sim2-fmt-grid">
            ${fmts.map((f) => {
              const active = S.search && S.search === f.name.toLowerCase();
              const good = f.roas >= be;
              return `<button type="button" class="sim2-fmt-tile ${active ? "on" : ""}" data-fmt="${esc(f.name)}" title="Filter map to ${esc(f.name)} creatives">
                <div class="sim2-fmt-top">
                  <span class="sim2-fmt-name">${esc(f.name)}</span>
                  <b class="num ${good ? "sim2-pos" : "sim2-neg"}">${esc(roas1(f.roas))}</b>
                </div>
                <div class="sim2-fmt-bar"><i style="width:${Math.max(4, Math.min(100, Math.round(f.share * 100)))}%;background:${good ? "var(--pos)" : "var(--neg)"}"></i></div>
                <div class="sim2-fmt-foot">
                  <span class="num">${Math.round(f.share * 100)}% spend · ${f.count} ads</span>
                  <span class="num">${Math.round(f.winRate)}% win</span>
                </div>
              </button>`;
            }).join("")}
          </div>
        </div>` : ""}`;

      box.querySelector("#dna-focus-win")?.addEventListener("click", () => {
        S.clusterId = winCluster ? winCluster.id : "";
        S.filter = "all";
        S.density = "all";
        drawClustersBar();
        if (topWinner) selectNode(topWinner);
        else drawMap();
      });
      box.querySelector("#dna-clone-win")?.addEventListener("click", () => {
        try {
          sessionStorage.setItem("aib-creative-prefill", JSON.stringify({
            source: "simulator_dna",
            angle: (winCluster && winCluster.label) || (topWinner && topWinner.angle) || "",
            format: (topWinner && topWinner.format) || "static",
            reference_ad: topWinner ? topWinner.name : "",
            notes: `Clone the winner (${roas1(winCluster ? winCluster.avg_roas : topWinner.roas)} ROAS).`,
          }));
        } catch (e) {}
        if (window.UI && UI.toast) UI.toast("Winner loaded. Opening Creative Studio.", "ok");
        location.hash = "#creative-static";
      });
      box.querySelector("#dna-focus-leak")?.addEventListener("click", () => {
        S.clusterId = leakCluster ? leakCluster.id : "";
        S.filter = "sub_breakeven";
        host.querySelector("#sv-filter").value = "sub_breakeven";
        drawClustersBar();
        drawMap();
      });
      box.querySelector("#dna-fix-live")?.addEventListener("click", () => { if (onJumpToLive) onJumpToLive(null); });
      box.querySelector("#dna-open-prop")?.addEventListener("click", () => {
        if (ST.nav && ST.nav.switchTab) ST.nav.switchTab("proposed");
      });
      box.querySelector("#dna-open-upload")?.addEventListener("click", () => {
        if (ST.nav && ST.nav.switchTab) ST.nav.switchTab("upload");
      });
      box.querySelectorAll("[data-fmt]").forEach((btn) => {
        btn.onclick = () => {
          const v = btn.dataset.fmt.toLowerCase();
          S.search = S.search === v ? "" : v;
          const inp = host.querySelector("#sv-search");
          if (inp) inp.value = S.search;
          drawDnaPlaybook();
          drawMap();
        };
      });
    }

    function drawClustersBar() {
      const bar = host.querySelector("#sv-clusters-strip");
      const clusters = (S.data && S.data.clusters) || [];
      if (!clusters.length) { bar.innerHTML = ""; return; }
      const be = S.data.meta.breakeven_roas;
      bar.innerHTML = `<span class="sim2-sub" style="margin-right:2px">Pockets:</span>
        <button type="button" class="sim2-cluster-pill ${!S.clusterId ? "on" : ""}" data-cid="">All pockets</button>`
        + clusters.map((cl) => `<button type="button" class="sim2-cluster-pill ${S.clusterId === cl.id ? "on" : ""}" data-cid="${esc(cl.id)}" title="${cl.count} creatives · ${esc(inr(cl.spend))} spend · ${cl.pct_above_be}% above break-even">
          <i class="sim2-dot ${cl.avg_roas >= be ? "good" : "bad"}"></i>
          <span>${esc(cl.label)}</span>
          <b class="num ${cl.avg_roas >= be ? "sim2-pos" : "sim2-neg"}">${esc(roas1(cl.avg_roas))}</b>
          <span class="sim2-mute num">(${cl.count})</span>
        </button>`).join("");
      bar.querySelectorAll("[data-cid]").forEach((b) => {
        b.onclick = () => {
          S.clusterId = b.dataset.cid;
          drawDnaPlaybook();
      drawClustersBar();
          drawMap();
        };
      });
    }

    async function loadAndDraw() {
      const cutQs = (!G.backtest && G.cutoff) ? `&cutoff=${encodeURIComponent(G.cutoff)}` : "";
      const qs = `?space=${encodeURIComponent(S.mode)}&level=${encodeURIComponent(S.level)}&backtest=${G.backtest ? 1 : 0}&metrics=${G.backtest ? 1 : 0}${cutQs}`;
      try {
        S.data = await api(`/api/desk/sim2/space${qs}`);
      } catch (e) {
        const cv = host.querySelector("#sv-canvas");
        if (cv) cv.innerHTML = `<div style="padding:20px" class="sim2-neg">${esc(e.message)}</div>`;
        return;
      }
      if (!host.isConnected || !host.querySelector("#sv-meta")) return;
      const m = S.data.meta;
      syncDateMeta(m);
      host.querySelector("#sv-meta").innerHTML = `Cutoff <b>${esc(m.cutoff_date)}</b> · ${esc(m.embedding_mode === "gemini" ? "AI match" : "Basic match")}`;
      const pill = host.querySelector("#sv-meta");
      const oldSetup = host.querySelector("#sv-ai-setup");
      if (oldSetup) oldSetup.remove();
      if (m.embedding_mode !== "gemini" && window.K && K.setup && pill) {
        const b = K.setup.button("gemini", { label: "Set up AI match", kind: "line", onDone: () => { ST.space.data = null; loadAndDraw(); } });
        b.id = "sv-ai-setup";
        const ctl = host.querySelector(".sim2-topbar .sim2-controls");
        if (ctl) ctl.append(b); else pill.after(b);
      }
      const ev = (S.data.explained_variance || []).map((x) => Math.round(x * 100) + "%").join(" / ");
      host.querySelector("#sv-var").textContent = `Spread ${ev}`;
      const bc = m.bucket_counts || {};
      host.querySelector("#sv-kpis").innerHTML = `<div class="sim2-kpis">
        <div class="sim2-kpi"><span class="sim2-kpi-l">Indexed universe</span><span class="sim2-kpi-v num">${m.n_ads}</span><span class="sim2-kpi-s">${m.n_adsets} ad sets · ${m.n_campaigns} campaigns</span></div>
        <div class="sim2-kpi"><span class="sim2-kpi-l">Open on ${esc(shortDay(m.cutoff_date))}</span><span class="sim2-kpi-v num sim2-vio">${m.n_live_campaigns} / ${m.n_live_ads}</span><span class="sim2-kpi-s">campaigns / ads with spend</span></div>
        <div class="sim2-kpi"><span class="sim2-kpi-l">Evergreen &amp; steady</span><span class="sim2-kpi-v num sim2-pos">${(bc.evergreen_scaler || 0) + (bc.steady_core || 0)}</span><span class="sim2-kpi-s">${bc.evergreen_scaler || 0} evergreen · ${bc.fast_burner || 0} fast burners</span></div>
        <div class="sim2-kpi"><span class="sim2-kpi-l">Account baseline ROAS</span><span class="sim2-kpi-v num">${esc(roas(m.baseline_roas))}</span><span class="sim2-kpi-s">Break-even ${esc(roas(m.breakeven_roas))}</span></div>
      </div>`;

      const btBox = host.querySelector("#sv-bt-box");
      if (G.backtest && S.data.backtest && S.data.backtest.available) {
        const b = S.data.backtest;
        btBox.innerHTML = `<div class="sim2-bt-strip">
          <div><span>30d holdout window</span><b class="num">${esc(b.cutoff_date)} → ${esc(b.test_end)}</b></div>
          <div><span>Evaluated ads</span><b class="num">${b.n_evaluated_ads}</b></div>
          <div><span>Hold-up vs taper accuracy</span><b class="num sim2-pos">${esc(pct(b.taper_hit_rate * 100))}</b></div>
          <div><span>Profit direction hit rate</span><b class="num">${esc(pct(b.profit_direction_hit_rate * 100))}</b></div>
          <div><span>Aggregate revenue error</span><b class="num">${esc(pct(b.agg_revenue_error * 100))} (naive ${esc(pct(b.naive_agg_revenue_error * 100))})</b></div>
        </div>`;
      } else btBox.innerHTML = "";

      drawDnaPlaybook();
      drawClustersBar();
      if (!S.selectedId && S.data.nodes && S.data.nodes.length) {
        const first = S.data.nodes.find((n) => n.is_live) || S.data.nodes[0];
        selectNode(first);
      } else {
        drawMap();
        if (S.neighborData) {
          renderInspector(host.querySelector("#sv-insp"), S.neighborData, S.data.meta.breakeven_roas, (n) => selectNode(n));
        } else if (S.selectedId) {
          const found = (S.data.nodes || []).find((n) => n.id === S.selectedId);
          if (found) selectNode(found);
        }
      }
    }

    function drawMap() {
      if (!S.data) return;
      const nodes = filteredNodes();
      const total = (S.data.nodes || []).length;
      host.querySelector("#sv-count").textContent = `${nodes.length} of ${total} shown`;
      const nbIds = (S.neighborData && S.neighborData.neighbors) ? S.neighborData.neighbors.slice(0, 6).map((x) => x.entity_id) : [];
      mountVectorCanvas(host.querySelector("#sv-canvas"), {
        nodes, neighborIds: nbIds, clusters: S.data.clusters, axisLabels: S.data.axis_labels, showClusters: S.showClusters,
        space: S.mode, dim: S.dim, be: S.data.meta.breakeven_roas,
        selectedId: S.selectedId, yaw: S.yaw, pitch: S.pitch, zoom: S.zoom,
        onCamera: (y, p, z) => { S.yaw = y; S.pitch = p; S.zoom = z; },
        onSelect: (n) => selectNode(n),
      });
    }

    async function selectNode(node, targetInsp) {
      S.selectedId = node.id;
      S.selectedLevel = node.level || S.level;
      drawMap();
      const insp = targetInsp || host.querySelector("#sv-insp");
      if (!insp) return;
      insp.innerHTML = '<div class="sk" style="height:260px"></div>';
      try {
        const cutQs = (!G.backtest && G.cutoff) ? `&cutoff=${encodeURIComponent(G.cutoff)}` : "";
        const nb = await api(`/api/desk/sim2/neighbors?entity_id=${encodeURIComponent(node.id)}&level=${encodeURIComponent(S.selectedLevel)}&space=${encodeURIComponent(S.mode)}&backtest=${G.backtest ? 1 : 0}&limit=8${cutQs}`);
        S.neighborData = nb;
        drawMap();
        renderInspector(insp, nb, S.data.meta.breakeven_roas, (n) => selectNode(n, targetInsp));
      } catch (e) {
        insp.innerHTML = `<p class="sim2-neg">${esc(e.message)}</p>`;
      }
    }

    function renderInspector(box, nb, be, onPickNode) {
      const t = nb.target || {};
      const ab = t.age_buckets || {};
      const abMax = Math.max(be, ab.w1 || 0, ab.w2 || 0, ab.w34 || 0, ab.mature || 0, 1);
      const isProf = (t.roas || 0) >= be;
      const dailyEst = Math.max(500, Math.round((t.spend || 0) / Math.max(t.active_days || 1, 1) / 100) * 100);
      box.innerHTML = `
        <div>
          <div style="font-size:13.5px;font-weight:600;color:var(--text)">${esc(t.entity_name || t.entity_id)}</div>
          <div class="sim2-sub">${esc(t.campaign_name || "")}${t.adset_name ? " › " + esc(t.adset_name) : ""}</div>
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">
          ${bucketBadge(t.bucket)}
          <span class="sim2-tag">${esc(t.format || "ad")}</span>
          <span class="sim2-tag">${esc(t.funnel_stage || "TOF")} · ${esc(t.audience_type || "broad")}</span>
          ${t.is_live ? '<span class="sim2-tag vio">Open today</span>' : ""}
        </div>
        <div class="sim2-action-btns">
          ${t.is_live ? `<button type="button" class="sim2-btn sm primary" data-va="forecast">Forecast &amp; Scale →</button>` : ""}
          ${t.is_live && !isProf ? `<button type="button" class="sim2-btn sm danger" data-va="pause">Pause</button>` : ""}
          <button type="button" class="sim2-btn sm ${!t.is_live ? "primary" : ""}" data-va="clone">Clone in Launch →</button>
          <button type="button" class="sim2-btn sm" data-va="studio">Make Similar in Studio →</button>
          <button type="button" class="sim2-btn sm" data-va="test">Test New Ad →</button>
        </div>
        <dl class="sim2-kv">
          <div><dt>Lifetime spend</dt><dd class="num">${esc(inr(t.spend))}</dd></div>
          <div><dt>ROAS (break-even ${esc(roas1(be))})</dt><dd class="num ${isProf ? "sim2-pos" : "sim2-neg"}">${esc(roas(t.roas))}</dd></div>
          <div><dt>Profit after ads</dt><dd>${moneySpan(t.gp)}</dd></div>
          <div><dt>Fatigue / Scale curve</dt><dd class="num">${esc(((t.decay_lambda || 0) * 100).toFixed(2))}%/d · b=${esc((t.elasticity_b || 0).toFixed(2))}</dd></div>
        </dl>
        ${t.level === "ad" ? `<div>
          <div class="sim2-sub" style="margin-bottom:6px">Lifecycle ROAS retention (W1 → Mature)</div>
          <div class="sim2-age-bars">
            ${[["W1 (d1-7)", ab.w1], ["W2 (d8-14)", ab.w2], ["W3-4", ab.w34], ["31d+", ab.mature]].map(([l, v]) => `
              <div class="sim2-age-bar"><span>${l}</span><b class="num">${v != null ? esc(roas(v)) : "–"}</b>
              <div class="sim2-age-track"><i style="width:${v != null ? Math.min(100, Math.round(v / abMax * 100)) : 0}%"></i></div></div>`).join("")}
          </div>
        </div>` : ""}
        <div>
          <div class="sim2-sub" style="margin-bottom:6px">Nearest neighbors · Cohort ROAS <b class="num" style="color:var(--text)">${esc(roas(nb.cohort && nb.cohort.weighted_roas))}</b></div>
          <div class="sim2-tbl-wrap"><table class="sim2-tbl">
            <thead><tr><th>Creative</th><th class="r">Lookalike</th><th class="r">Perf match</th><th class="r">ROAS</th><th class="r">Spend</th></tr></thead>
            <tbody>${(nb.neighbors || []).map((x) => `
              <tr class="click" data-nid="${esc(x.entity_id)}" data-nlvl="${esc(x.level)}">
                <td><span class="sim2-clip" title="${esc(x.entity_name)}">${esc(x.entity_name)}</span><span class="sim2-sub">${esc(x.format)} · ${esc((BUCKET_META[x.bucket] || {}).label || x.bucket)}</span></td>
                <td class="r num">${esc(Math.round((x.sem_similarity || 0) * 100))}%</td>
                <td class="r num">${x.perf_similarity != null ? esc(Math.round(x.perf_similarity * 100)) + "%" : "–"}</td>
                <td class="r num ${(x.roas || 0) >= be ? "sim2-pos" : "sim2-neg"}">${esc(roas(x.roas))}</td>
                <td class="r num">${esc(inr(x.spend))}</td>
              </tr>`).join("")}</tbody>
          </table></div>
        </div>`;

      const bindAct = (a, fn) => { const el = box.querySelector(`[data-va="${a}"]`); if (el) el.onclick = fn; };
      bindAct("forecast", () => { if (activeFsClose) activeFsClose(); if (onJumpToLive) onJumpToLive(t.entity_id, t.level); });
      bindAct("pause", () => openControlModal(api, {
        level: t.level, entity_id: t.entity_id, entity_name: t.entity_name,
        action: "pause", why: `Below break-even (${roas(t.roas)} vs ${roas(be)} break-even) in Vector Map`,
      }));
      bindAct("clone", () => {
        if (activeFsClose) activeFsClose();
        openInLaunch({
          title: `Clone: ${t.entity_name || t.entity_id}`,
          prompt: `Clone winning ${t.format || "ad"} creative "${t.entity_name}" (${roas(t.roas)} ROAS, ${t.audience_type || "broad"} ${t.funnel_stage || "TOF"}). Keep all Meta creative enhancements OFF.`,
          campaign: { name: `Clone - ${(t.entity_name || "Winner").slice(0, 40)}`, stage: t.funnel_stage || "TOF", budget_level: "CBO", daily_budget: Math.max(1500, dailyEst) },
          adsets: [{ name: `${t.audience_type || "Broad"} - ${t.format || "Creative"}` }],
        });
      });
      bindAct("studio", () => {
        if (activeFsClose) activeFsClose();
        openInCreativeStudio({
          mode: isProf ? "recreate_winner" : "iterate_winner",
          title: t.entity_name,
          angle: t.campaign_name || t.entity_name,
        });
      });
      bindAct("test", () => {
        if (activeFsClose) activeFsClose();
        if (ST.nav && ST.nav.switchTab) ST.nav.switchTab("upload", { budget: Math.max(1500, dailyEst) });
      });
      box.querySelectorAll("tr[data-nid]").forEach((tr) => {
        tr.onclick = () => {
          const found = (S.data.nodes || []).find((n) => n.id === tr.dataset.nid);
          onPickNode(found || { id: tr.dataset.nid, level: tr.dataset.nlvl || "ad" });
        };
      });
    }

    function openVectorFullscreen() {
      if (!S.data) return;
      openFullscreen({
        title: `Creative Vector Space (${S.mode.toUpperCase()} · ${S.level}s)`,
        subtitle: SPACE_GUIDE[S.mode] || "",
        renderBody(body, { addCleanup }) {
          body.innerHTML = `<div class="sim2-topbar">
            <div class="sim2-controls">
              <div class="sim2-seg" id="fs-sv-dim">
                <button type="button" data-v="quad" class="${S.dim === "quad" ? "on" : ""}">Quadrant</button>
                <button type="button" data-v="3d" class="${S.dim === "3d" ? "on" : ""}">3D Vector</button>
                <button type="button" data-v="2d" class="${S.dim === "2d" ? "on" : ""}">2D Vector</button>
              </div>
              <select class="sim2-select" id="fs-sv-den">
                <option value="top150" ${S.density === "top150" ? "selected" : ""}>Top 150 by spend</option>
                <option value="live" ${S.density === "live" ? "selected" : ""}>Open today only</option>
                <option value="winners" ${S.density === "winners" ? "selected" : ""}>Winners above break-even</option>
                <option value="all" ${S.density === "all" ? "selected" : ""}>All indexed (${(S.data.nodes || []).length})</option>
              </select>
              <button type="button" class="sim2-btn sm ${S.showClusters ? "active" : ""}" id="fs-sv-cl">Clusters: ${S.showClusters ? "ON" : "OFF"}</button>
            </div>
            <span class="sim2-sub" id="fs-sv-cnt"></span>
          </div>
          <div class="sim2-fs-grid">
            <div id="fs-sv-canvas"></div>
            <div class="sim2-card"><div class="sim2-inspector" id="fs-sv-insp" style="max-height:70vh"></div></div>
          </div>`;

          let cvInst = null;
          const drawFs = () => {
            if (cvInst) cvInst.disconnect();
            const nodes = filteredNodes();
            body.querySelector("#fs-sv-cnt").textContent = `${nodes.length} of ${(S.data.nodes || []).length} creatives shown`;
            const nbIds = (S.neighborData && S.neighborData.neighbors) ? S.neighborData.neighbors.slice(0, 6).map((x) => x.entity_id) : [];
            cvInst = mountVectorCanvas(body.querySelector("#fs-sv-canvas"), {
              nodes, neighborIds: nbIds, clusters: S.data.clusters, axisLabels: S.data.axis_labels, showClusters: S.showClusters,
              space: S.mode, dim: S.dim, be: S.data.meta.breakeven_roas, fs: true,
              selectedId: S.selectedId, yaw: S.yaw, pitch: S.pitch, zoom: S.zoom,
              onCamera: (y, p, z) => { S.yaw = y; S.pitch = p; S.zoom = z; },
              onSelect: (n) => { selectNode(n, body.querySelector("#fs-sv-insp")).then(drawFs); },
            });
          };
          addCleanup(() => { if (cvInst) cvInst.disconnect(); });
          body.querySelectorAll("#fs-sv-dim button").forEach((b) => {
            b.onclick = () => {
              S.dim = b.dataset.v;
              body.querySelectorAll("#fs-sv-dim button").forEach((x) => x.classList.toggle("on", x === b));
              drawFs(); drawMap();
            };
          });
          body.querySelector("#fs-sv-den").onchange = (e) => {
            S.density = e.target.value;
            const mainSel = host.querySelector("#sv-density"); if (mainSel) mainSel.value = S.density;
            drawFs(); drawMap();
          };
          body.querySelector("#fs-sv-cl").onclick = (e) => {
            S.showClusters = !S.showClusters;
            e.currentTarget.classList.toggle("active", S.showClusters);
            e.currentTarget.textContent = `Clusters: ${S.showClusters ? "ON" : "OFF"}`;
            drawFs(); drawMap();
          };
          drawFs();
          if (S.neighborData) {
            renderInspector(body.querySelector("#fs-sv-insp"), S.neighborData, S.data.meta.breakeven_roas, (n) => selectNode(n, body.querySelector("#fs-sv-insp")).then(drawFs));
          }
        },
      });
    }

    await loadAndDraw();
  }

  /* ================================================================ TAB 2: LIVE CAMPAIGNS (PRD 14) */
  async function renderLiveTab(host, api, preselect, nav) {
    ST.api = api;
    ST.nav = nav || ST.nav;
    const S = ST.live;
    const G = ST.global;
    if (preselect && preselect.entity_id) {
      S.selected = { entity_id: preselect.entity_id, level: preselect.level || "campaign" };
      S.budget = null;
    }
    host.innerHTML = `<div class="sim2-shell">
      <div class="sim2-topbar">
        <div class="sim2-controls">
          <div class="sim2-seg" id="lv-met">${[["roas", "ROAS"], ["revenue", "Revenue"], ["gp", "Gross profit"]].map(([v, l]) => `<button type="button" data-v="${v}" class="${S.metric === v ? "on" : ""}">${l}</button>`).join("")}</div>
          <span class="sim2-sub">Forecast: ${G.horizon} days ${info("Change the window or dates at the top.")}</span>
        </div>
        <div class="sim2-controls">
          <a class="sim2-btn sm" href="#manager">Open Ads Manager →</a>
          <span class="sim2-meta-pill" id="lv-meta">Loading open campaigns…</span>
        </div>
      </div>
      <div id="lv-kpis"></div>
      <div class="sim2-grid-split">
        <div class="sim2-card">
          <div class="sim2-card-hd"><h3>Open Hierarchy</h3><span class="sim2-sub">Campaign → Ad set → Single ad</span></div>
          <div class="sim2-tree" id="lv-tree"><div class="sk" style="height:360px"></div></div>
        </div>
        <div class="sim2-card" id="lv-detail"><div class="sk" style="height:420px"></div></div>
      </div>
    </div>`;

    host.querySelectorAll("#lv-met button").forEach((b) => {
      b.onclick = () => {
        S.metric = b.dataset.v;
        host.querySelectorAll("#lv-met button").forEach((x) => x.classList.toggle("on", x === b));
        drawDetail();
      };
    });

    async function loadOverview() {
      try {
        const cutQs = (!G.backtest && G.cutoff) ? `&cutoff=${encodeURIComponent(G.cutoff)}` : "";
        S.overview = await api(`/api/desk/sim2/live?horizon=${G.horizon}&backtest=${G.backtest ? 1 : 0}${cutQs}`);
      } catch (e) {
        host.querySelector("#lv-tree").innerHTML = `<p class="sim2-neg">${esc(e.message)}</p>`;
        return;
      }
      const sm = S.overview.summary;
      syncDateMeta({ cutoff_date: sm.cutoff_date });
      host.querySelector("#lv-meta").innerHTML = `Open on <b>${esc(sm.cutoff_date)}</b> · Break-even ${esc(roas(sm.breakeven_roas))}`;
      host.querySelector("#lv-kpis").innerHTML = `<div class="sim2-kpis">
        <div class="sim2-kpi"><span class="sim2-kpi-l">Open on ${esc(shortDay(sm.cutoff_date))}</span><span class="sim2-kpi-v num">${sm.live_campaigns} <small style="font-size:12px;color:var(--muted)">camp</small></span><span class="sim2-kpi-s">${sm.live_adsets} ad sets · ${sm.live_ads} ads</span></div>
        <div class="sim2-kpi"><span class="sim2-kpi-l">Ad health split</span><span class="sim2-kpi-v num"><span class="sim2-pos">${sm.holds_up_count}</span> / <span class="sim2-neg">${sm.taper_count + sm.below_be_count}</span></span><span class="sim2-kpi-s">${sm.holds_up_count} hold up · ${sm.taper_count} taper · ${sm.below_be_count} under b/e</span></div>
        <div class="sim2-kpi"><span class="sim2-kpi-l">Open daily spend</span><span class="sim2-kpi-v num">${esc(inr(sm.current_daily_spend))}/d</span><span class="sim2-kpi-s">${esc(inr(sm.projected_30d_spend))} over ${G.horizon}d</span></div>
        <div class="sim2-kpi"><span class="sim2-kpi-l">Projected ${G.horizon}d ROAS</span><span class="sim2-kpi-v num ${sm.projected_30d_roas >= sm.breakeven_roas ? "sim2-pos" : "sim2-neg"}">${esc(roas(sm.projected_30d_roas))}</span><span class="sim2-kpi-s">Revenue ${esc(inr(sm.projected_30d_revenue))}</span></div>
        <div class="sim2-kpi"><span class="sim2-kpi-l">Projected ${G.horizon}d profit</span><span class="sim2-kpi-v">${moneySpan(sm.projected_30d_gp)}</span><span class="sim2-kpi-s">After ad spend</span></div>
      </div>`;

      if (S.overview.campaigns && S.overview.campaigns.length && !S.expandedCamps.size) {
        S.expandedCamps.add(S.overview.campaigns[0].entity_id);
        if (S.overview.campaigns[0].adsets && S.overview.campaigns[0].adsets.length) {
          S.expandedAdsets.add(S.overview.campaigns[0].adsets[0].entity_id);
        }
      }
      if (!S.selected && S.overview.default_forecast) {
        S.selected = { entity_id: S.overview.default_forecast.entity_id, level: S.overview.default_forecast.level };
        S.forecast = S.overview.default_forecast;
        S.budget = S.forecast.target_daily_spend;
        drawTree();
        drawDetail();
      } else if (S.selected) {
        drawTree();
        await runForecast(S.selected.entity_id, S.selected.level, S.budget);
      } else {
        drawTree();
        host.querySelector("#lv-detail").innerHTML = `<p class="sim2-sub">No spend on this day ${info("Pick another as-of date at the top to see past runs.")}</p>`;
      }
    }

    function drawTree() {
      const box = host.querySelector("#lv-tree");
      const camps = (S.overview && S.overview.campaigns) || [];
      if (!camps.length) { box.innerHTML = '<p class="sim2-sub">No open campaigns with spend on cutoff day.</p>'; return; }
      const isSel = (id, lvl) => S.selected && S.selected.entity_id === id && S.selected.level === lvl;
      box.innerHTML = camps.map((c) => {
        const cOpen = S.expandedCamps.has(c.entity_id);
        return `<div class="sim2-node-camp">
          <div class="sim2-node-row ${isSel(c.entity_id, "campaign") ? "sel" : ""}" data-eid="${esc(c.entity_id)}" data-lvl="campaign">
            <div class="sim2-node-main">
              <div class="sim2-node-title" title="${esc(c.entity_name)}">${cOpen ? "▾" : "▸"} ${esc(c.entity_name)}</div>
              <div class="sim2-node-sub">${verdictBadge(c.verdict)}<span>${c.adset_count} ad sets · ${c.ad_count} ads</span></div>
            </div>
            <div class="sim2-node-vals num"><b>${esc(inr(c.daily_spend))}/d</b><span>${esc(roas(c.trailing_roas))}</span></div>
          </div>
          ${cOpen ? (c.adsets || []).map((as) => {
            const aOpen = S.expandedAdsets.has(as.entity_id);
            return `<div class="sim2-node-row adset ${isSel(as.entity_id, "adset") ? "sel" : ""}" data-eid="${esc(as.entity_id)}" data-lvl="adset">
              <div class="sim2-node-main">
                <div class="sim2-node-title" title="${esc(as.entity_name)}">${aOpen ? "▾" : "▸"} ${esc(as.entity_name)}</div>
                <div class="sim2-node-sub">${verdictBadge(as.verdict)}<span>${(as.ads || []).length} ads</span></div>
              </div>
              <div class="sim2-node-vals num"><b>${esc(inr(as.daily_spend))}/d</b><span>${esc(roas(as.trailing_roas))}</span></div>
            </div>
            ${aOpen ? (as.ads || []).map((ad) => `
              <div class="sim2-node-row ad ${isSel(ad.entity_id, "ad") ? "sel" : ""}" data-eid="${esc(ad.entity_id)}" data-lvl="ad">
                <div class="sim2-node-main">
                  <div class="sim2-node-title" title="${esc(ad.entity_name)}">• ${esc(ad.entity_name)}</div>
                  <div class="sim2-node-sub">${verdictBadge(ad.verdict)}<span>${esc(ad.format)} · ${ad.active_days}d</span></div>
                </div>
                <div class="sim2-node-vals num"><b>${esc(inr(ad.daily_spend))}/d</b><span>${esc(roas(ad.trailing_roas))}</span></div>
              </div>`).join("") : ""}`;
          }).join("") : ""}
        </div>`;
      }).join("");

      box.querySelectorAll(".sim2-node-row").forEach((row) => {
        row.onclick = () => {
          const eid = row.dataset.eid, lvl = row.dataset.lvl;
          if (lvl === "campaign") { if (S.expandedCamps.has(eid)) S.expandedCamps.delete(eid); else S.expandedCamps.add(eid); }
          if (lvl === "adset") { if (S.expandedAdsets.has(eid)) S.expandedAdsets.delete(eid); else S.expandedAdsets.add(eid); }
          S.selected = { entity_id: eid, level: lvl };
          S.budget = null;
          drawTree();
          runForecast(eid, lvl, null);
        };
      });
    }

    async function runForecast(eid, lvl, budget) {
      const box = host.querySelector("#lv-detail");
      S.busy = true;
      try {
        S.forecast = await api("/api/desk/sim2/live/forecast", {
          method: "POST",
          body: {
            entity_id: eid, level: lvl, daily_budget: budget,
            horizon_days: G.horizon, backtest: G.backtest,
            ...(!G.backtest && G.cutoff ? { cutoff: G.cutoff } : {}),
          },
        });
        S.budget = S.forecast.target_daily_spend;
        drawDetail();
      } catch (e) {
        box.innerHTML = `<p class="sim2-neg">${esc(e.message)}</p>`;
      } finally { S.busy = false; }
    }

    function renderLiveChartInto(chartEl, f, height = 275) {
      const hist = (f.history || []).slice(-14);
      const traj = f.trajectory || [];
      const mKey = S.metric;
      const p20Key = mKey === "roas" ? "roas_p20" : mKey === "revenue" ? "rev_p20" : "gp_p20";
      const p80Key = mKey === "roas" ? "roas_p80" : mKey === "revenue" ? "rev_p80" : "gp_p80";
      const xLabels = [...hist.map((h) => (h.date || "").slice(5)), ...traj.map((t) => (G.horizon > 45 ? (t.date || `D+${t.day}`).slice(5) : `D+${t.day}`))];
      const histVals = [...hist.map((h) => h[mKey]), ...traj.map(() => null)];
      const fcVals = [...hist.map((_, idx) => (idx === hist.length - 1 ? hist[idx][mKey] : null)), ...traj.map((t) => t[mKey])];
      const loVals = [...hist.map(() => null), ...traj.map((t) => t[p20Key])];
      const hiVals = [...hist.map(() => null), ...traj.map((t) => t[p80Key])];
      const yFmt = mKey === "roas" ? (v) => roas1(v) : (v) => inr(v);
      renderLineChart(chartEl, {
        height,
        xLabels,
        splitIndex: hist.length ? hist.length - 1 : null,
        zeroFloor: mKey !== "gp",
        series: [
          { name: "Forecast", vals: fcVals, color: "var(--violet)", width: 2.2 },
          { name: "History", vals: histVals, color: "var(--muted)", dash: "4 3", width: 1.6 },
        ],
        band: { lo: loVals, hi: hiVals, color: "var(--violet)" },
        refLine: mKey === "roas" ? { val: f.breakeven_roas, label: `Break-even ${roas(f.breakeven_roas)}` } : (mKey === "gp" ? { val: 0, label: "Break-even ₹0" } : null),
        yFmt,
        tipRows: (idx) => {
          if (idx < hist.length) {
            const h = hist[idx];
            return { title: `${h.date} (actual)`, rows: [
              { value: roas(h.roas), name: "ROAS", color: h.roas >= f.breakeven_roas ? "var(--pos)" : "var(--neg)" },
              { value: inr(h.revenue), name: "revenue", color: "var(--text)" },
              { value: inr(h.gp, { sign: true }), name: "profit after ads", color: h.gp >= 0 ? "var(--pos)" : "var(--neg)" },
              { value: inr(h.spend), name: "spend", color: "var(--muted)" },
            ] };
          }
          const t = traj[idx - hist.length];
          if (!t) return null;
          return { title: `Day +${t.day} (${t.date})`, rows: [
            { value: roas(t.roas), name: "projected ROAS", color: t.roas >= f.breakeven_roas ? "var(--pos)" : "var(--neg)" },
            { value: `${roas(t.roas_p20)} – ${roas(t.roas_p80)}`, name: "likely range", color: "var(--violet)" },
            { value: inr(t.revenue), name: "revenue/day", color: "var(--text)" },
            { value: inr(t.gp, { sign: true }), name: "profit/day", color: t.gp >= 0 ? "var(--pos)" : "var(--neg)" },
          ] };
        },
      });
    }

    function nextActionHint(f) {
      if (f.verdict === "holds_up") return { label: "Safe to scale", text: `Holds above break-even over ${G.horizon}d. Safe to raise budget.`, primary: "scale" };
      if (f.verdict === "below_breakeven") return { label: "Pause or cut", text: `Projected ${roas(f.totals.avg_roas)} vs ${roas(f.breakeven_roas)} break-even. Cut spend and swap in fresh creatives.`, primary: "pause" };
      return { label: "Refresh creatives", text: `Fading ${((f.weights?.effective_decay || 0) * 100).toFixed(2)}% a day. Refresh creatives before scaling.`, primary: "refresh" };
    }

    function drawDetail() {
      const f = S.forecast;
      const box = host.querySelector("#lv-detail");
      if (!f) return;
      const tot = f.totals || {};
      const w = f.weights || {};
      const ownPct = Math.round((w.own_weight || 0) * 100);
      const maxSlider = Math.max(1000, Math.round((f.current_daily_spend || 1000) * 3 / 100) * 100);
      const lvlName = f.level === "campaign" ? "Campaign composite" : f.level === "adset" ? "Ad set composite" : "Isolated single ad";
      const curBud = Math.round(S.budget ?? f.current_daily_spend);
      const canBudget = f.level === "campaign" || f.level === "adset";
      const hint = nextActionHint(f);
      const budChanged = Math.abs(curBud - Math.round(f.current_daily_spend || 0)) >= 50;

      box.innerHTML = `
        <div class="sim2-card-hd">
          <div>
            <h3>${esc(f.entity_name)} <span class="sim2-tag vio">${lvlName}</span></h3>
            <p class="sim2-sub">${verdictBadge(f.verdict)} · ${bucketBadge(f.bucket)} · ${f.active_days}d history · ${w.budget_events_count || 0} budget edits logged</p>
          </div>
          <div class="sim2-card-hd-r">
            <div style="text-align:right;margin-right:6px">
              <div style="font-size:19px;font-weight:500" class="num ${tot.avg_roas >= f.breakeven_roas ? "sim2-pos" : "sim2-neg"}">${esc(roas(tot.avg_roas))} <small style="font-size:11px;color:var(--muted)">avg ${G.horizon}d</small></div>
              <div class="sim2-sub">${arrowDelta(tot.delta_roas_pct)} vs trailing · Profit ${moneySpan(tot.total_gp)}</div>
            </div>
            ${expandBtnHtml("lv-expand", "Full screen")}
          </div>
        </div>
        <div class="sim2-action-bar">
          <span class="sim2-sub" style="color:var(--text-2);flex:1;min-width:200px"><b>Next:</b> ${esc(hint.label)} ${info(hint.text)}</span>
          <div class="sim2-action-btns">
            ${canBudget && hint.primary === "scale" ? `<button type="button" class="sim2-btn sm primary" id="lv-act-scale">Scale +25% (${esc(inr(Math.round(f.current_daily_spend * 1.25)))})</button>` : ""}
            ${canBudget && hint.primary !== "scale" ? `<button type="button" class="sim2-btn sm" id="lv-act-cut">Cut −30% (${esc(inr(Math.round(f.current_daily_spend * 0.7)))})</button>` : ""}
            ${hint.primary !== "scale" ? `<button type="button" class="sim2-btn sm ${hint.primary === "pause" ? "danger" : ""}" id="lv-act-pause">Pause ${esc(f.level)}</button>` : ""}
            <button type="button" class="sim2-btn sm ${hint.primary === "refresh" ? "primary" : ""}" id="lv-act-refresh">Refresh Creative in Studio →</button>
            <button type="button" class="sim2-btn sm" id="lv-act-test">Test Replacement →</button>
          </div>
        </div>
        <div class="sim2-slider-row">
          <span class="sim2-sub" style="min-width:86px">Daily budget</span>
          <input type="range" id="lv-rng" min="0" max="${maxSlider}" step="100" value="${curBud}"/>
          <b class="num" id="lv-rng-v" style="min-width:82px;text-align:right">${esc(inr(curBud))}/d</b>
          ${[["Pause", 0], ["−30%", 0.7], ["Today", 1.0], ["+25%", 1.25], ["+50%", 1.5], ["2×", 2.0]].map(([l, m]) => `
            <button type="button" class="sim2-btn xs ${Math.abs((f.budget_mult || 1) - m) < 0.04 ? "active" : ""}" data-bm="${m}">${l}</button>`).join("")}
          ${budChanged && (curBud === 0 || canBudget) ? `<button type="button" class="sim2-btn sm ${curBud === 0 ? "danger" : "primary"}" id="lv-apply-slider">${curBud === 0 ? "Pause Now" : `Apply ${esc(inr(curBud))}/d`}</button>` : ""}
        </div>
        <div class="sim2-chart" id="lv-chart"></div>
        <div class="sim2-legend">
          <span><i></i>Projected ${S.metric === "roas" ? "ROAS" : S.metric === "revenue" ? "Revenue/day" : "Gross profit/day"} (${G.horizon}d)</span>
          <span><i class="dash"></i>Trailing history</span>
          <span><i class="band"></i>Likely range (p20–p80)</span>
          <span><i class="be"></i>Break-even (${S.metric === "roas" ? esc(roas(f.breakeven_roas)) : "₹0"})</span>
        </div>
        <div>
          <div class="sim2-sub" style="display:flex;justify-content:space-between;margin-bottom:4px">
            <span>Weight: <b style="color:var(--text)">${ownPct}% own</b> (${esc(roas(w.own_roas))}) · ${100 - ownPct}% lookalikes (${esc(roas(w.cohort_roas))}) ${info("The forecast blends this ad's own history with similar past ads.")}</span>
            <span class="num">Decay ${esc(((w.effective_decay || 0) * 100).toFixed(2))}%/d · Elasticity b=${esc((w.elasticity_b || 0).toFixed(2))}</span>
          </div>
          <div class="sim2-weight-bar"><div class="own" style="width:${ownPct}%"></div><div class="coh" style="width:${100 - ownPct}%"></div></div>
        </div>
        <div>
          <div class="sim2-sub" style="margin-bottom:6px">Budget vs result (${G.horizon}d)</div>
          <div class="sim2-sweep">
            ${(f.budget_sweep || []).map((s) => `<button type="button" class="sim2-sweep-cell ${Math.abs((f.budget_mult || 1) - s.mult) < 0.05 ? "on" : ""}" data-sw="${s.daily_spend}">
              <span>${esc(s.label)} · ${esc(inr(s.daily_spend))}/d</span>
              <b class="num ${s.avg_roas >= f.breakeven_roas ? "sim2-pos" : "sim2-neg"}">${esc(roas(s.avg_roas))}</b>
              <span class="num">${moneySpan(s.total_gp)}</span>
            </button>`).join("")}
          </div>
        </div>
        ${(f.constituents && f.constituents.length) ? `<div>
          <div class="sim2-sub" style="margin-bottom:6px">Ads in this ${esc(f.level)} ${info("Click a row to forecast one ad alone, or fix it here.")}</div>
          <div class="sim2-tbl-wrap"><table class="sim2-tbl">
            <thead><tr><th>Ad</th><th>Verdict</th><th class="r">Share</th><th class="r">Spend/d</th><th class="r">Proj ROAS</th><th class="r">${G.horizon}d Profit</th><th class="r">Action</th></tr></thead>
            <tbody>${f.constituents.map((a) => `<tr class="click" data-iso="${esc(a.entity_id)}">
              <td><span class="sim2-clip" title="${esc(a.entity_name)}">${esc(a.entity_name)}</span><span class="sim2-sub">${esc(a.adset_name || "")}</span></td>
              <td>${verdictBadge(a.verdict)}</td>
              <td class="r num">${esc(Math.round((a.spend_share || 0) * 100))}%</td>
              <td class="r num">${esc(inr(a.allocated_daily_spend))}</td>
              <td class="r num ${a.projected_roas >= f.breakeven_roas ? "sim2-pos" : "sim2-neg"}">${esc(roas(a.projected_roas))}</td>
              <td class="r">${moneySpan(a.projected_gp)}</td>
              <td class="r" data-noiso="1">${a.verdict === "below_breakeven"
                ? `<button type="button" class="sim2-btn xs danger" data-ad-pause="${esc(a.entity_id)}" data-ad-name="${esc(a.entity_name)}">Pause</button>`
                : a.verdict === "holds_up"
                  ? `<button type="button" class="sim2-btn xs" data-ad-iso="${esc(a.entity_id)}">Isolate</button>`
                  : `<button type="button" class="sim2-btn xs" data-ad-refresh="${esc(a.entity_name)}">Refresh</button>`}</td>
            </tr>`).join("")}</tbody>
          </table></div>
        </div>` : ""}
        ${(f.neighbors && f.neighbors.length) ? `<div>
          <div class="sim2-sub" style="margin-bottom:6px">Most similar past ads</div>
          <div class="sim2-tbl-wrap"><table class="sim2-tbl">
            <thead><tr><th>Past creative</th><th class="r">Lookalike</th><th class="r">Perf match</th><th class="r">ROAS</th><th class="r">Decay/d</th><th class="r">Spend</th></tr></thead>
            <tbody>${f.neighbors.slice(0, 5).map((n) => `<tr>
              <td><span class="sim2-clip" title="${esc(n.entity_name)}">${esc(n.entity_name)}</span><span class="sim2-sub">${esc(n.campaign_name || "")}</span></td>
              <td class="r num">${esc(Math.round((n.sem_similarity || 0) * 100))}%</td>
              <td class="r num">${n.perf_similarity != null ? esc(Math.round(n.perf_similarity * 100)) + "%" : "–"}</td>
              <td class="r num ${n.roas >= f.breakeven_roas ? "sim2-pos" : "sim2-neg"}">${esc(roas(n.roas))}</td>
              <td class="r num">${esc(((n.decay_lambda || 0) * 100).toFixed(2))}%</td>
              <td class="r num">${esc(inr(n.spend))}</td>
            </tr>`).join("")}</tbody>
          </table></div>
        </div>` : ""}`;

      renderLiveChartInto(box.querySelector("#lv-chart"), f, 275);

      const rng = box.querySelector("#lv-rng"), rngV = box.querySelector("#lv-rng-v");
      rng.oninput = () => { rngV.textContent = inr(+rng.value) + "/d"; };
      rng.onchange = () => { S.budget = +rng.value; runForecast(f.entity_id, f.level, S.budget); };
      box.querySelectorAll("[data-bm]").forEach((b) => {
        b.onclick = () => { S.budget = Math.round(f.current_daily_spend * (+b.dataset.bm)); runForecast(f.entity_id, f.level, S.budget); };
      });
      box.querySelectorAll("[data-sw]").forEach((b) => {
        b.onclick = () => { S.budget = Math.round(+b.dataset.sw); runForecast(f.entity_id, f.level, S.budget); };
      });

      const bindId = (id, fn) => { const el = box.querySelector("#" + id); if (el) el.onclick = fn; };
      bindId("lv-expand", () => openLiveFullscreen(f));
      bindId("lv-act-scale", () => openControlModal(api, {
        level: f.level, entity_id: f.entity_id, entity_name: f.entity_name, action: "budget",
        current_budget: f.current_daily_spend, value: Math.round(f.current_daily_spend * 1.25),
        why: `Projected to hold up at ${roas(tot.avg_roas)} over ${G.horizon}d (+25% scale step).`,
      }));
      bindId("lv-act-cut", () => openControlModal(api, {
        level: f.level, entity_id: f.entity_id, entity_name: f.entity_name, action: "budget",
        current_budget: f.current_daily_spend, value: Math.max(500, Math.round(f.current_daily_spend * 0.7)),
        why: `Projected ${f.verdict.replace(/_/g, " ")} (${roas(tot.avg_roas)} over ${G.horizon}d). Trim budget 30%.`,
      }));
      bindId("lv-act-pause", () => openControlModal(api, {
        level: f.level, entity_id: f.entity_id, entity_name: f.entity_name, action: "pause",
        why: `Projected ${roas(tot.avg_roas)} vs ${roas(f.breakeven_roas)} break-even over ${G.horizon}d.`,
      }));
      bindId("lv-apply-slider", () => openControlModal(api, {
        level: f.level, entity_id: f.entity_id, entity_name: f.entity_name,
        action: curBud === 0 ? "pause" : "budget",
        current_budget: f.current_daily_spend, value: curBud === 0 ? undefined : curBud,
        why: `Simulated ${G.horizon}d budget plan: projected ${roas(tot.avg_roas)} ROAS, ${inr(tot.total_gp, { sign: true })} profit.`,
      }));
      bindId("lv-act-refresh", () => openInCreativeStudio({ mode: "iterate_winner", title: f.entity_name, angle: f.entity_name }));
      bindId("lv-act-test", () => ST.nav?.switchTab("upload", { budget: Math.max(1500, Math.round(f.current_daily_spend || 5000)) }));

      box.querySelectorAll("[data-iso]").forEach((tr) => {
        tr.onclick = (e) => {
          if (e.target.closest("[data-noiso]")) return;
          S.selected = { entity_id: tr.dataset.iso, level: "ad" };
          S.budget = null; drawTree(); runForecast(tr.dataset.iso, "ad", null);
        };
      });
      box.querySelectorAll("[data-ad-iso]").forEach((b) => {
        b.onclick = (e) => { e.stopPropagation(); S.selected = { entity_id: b.dataset.adIso, level: "ad" }; S.budget = null; drawTree(); runForecast(b.dataset.adIso, "ad", null); };
      });
      box.querySelectorAll("[data-ad-pause]").forEach((b) => {
        b.onclick = (e) => {
          e.stopPropagation();
          openControlModal(api, { level: "ad", entity_id: b.dataset.adPause, entity_name: b.dataset.adName, action: "pause", why: `Below break-even in ${f.entity_name} (${G.horizon}d forecast).` });
        };
      });
      box.querySelectorAll("[data-ad-refresh]").forEach((b) => {
        b.onclick = (e) => { e.stopPropagation(); openInCreativeStudio({ mode: "iterate_winner", title: b.dataset.adRefresh, angle: b.dataset.adRefresh }); };
      });
    }

    function openLiveFullscreen(f) {
      openFullscreen({
        title: `${f.entity_name}: ${G.horizon}d forecast and budget`,
        subtitle: `${f.level} · Current ${inr(f.current_daily_spend)}/d · Projected ${roas(f.totals.avg_roas)} ROAS · Profit ${inr(f.totals.total_gp, { sign: true })}`,
        renderBody(body) {
          body.innerHTML = `<div class="sim2-topbar">
            <div class="sim2-controls">
              <div class="sim2-seg" id="fs-lv-met">
                ${[["roas", "ROAS"], ["revenue", "Revenue"], ["gp", "Gross profit"]].map(([v, l]) => `<button type="button" data-v="${v}" class="${S.metric === v ? "on" : ""}">${l}</button>`).join("")}
              </div>
              <div class="sim2-seg" id="fs-lv-hor">
                ${HORIZON_PRESETS.map((d) => `<button type="button" data-h="${d}" class="${G.horizon === d ? "on" : ""}">${d}d</button>`).join("")}
              </div>
            </div>
            <div class="sim2-action-btns">
              ${(f.level === "campaign" || f.level === "adset") ? `<button type="button" class="sim2-btn sm primary" id="fs-lv-apply">Apply ${esc(inr(Math.round(S.budget ?? f.current_daily_spend)))}/d</button>` : ""}
              <button type="button" class="sim2-btn sm" id="fs-lv-studio">Refresh Creative in Studio →</button>
            </div>
          </div>
          <div class="sim2-chart fs" id="fs-lv-chart"></div>
          <div class="sim2-legend">
            <span><i></i>Projected ${S.metric === "roas" ? "ROAS" : S.metric === "revenue" ? "Revenue/day" : "Gross profit/day"}</span>
            <span><i class="dash"></i>Trailing history</span>
            <span><i class="band"></i>Likely range (p20–p80)</span>
            <span><i class="be"></i>Break-even</span>
          </div>
          <div class="sim2-sweep">
            ${(f.budget_sweep || []).map((s) => `<div class="sim2-sweep-cell ${Math.abs((f.budget_mult || 1) - s.mult) < 0.05 ? "on" : ""}">
              <span>${esc(s.label)} · ${esc(inr(s.daily_spend))}/d</span>
              <b class="num ${s.avg_roas >= f.breakeven_roas ? "sim2-pos" : "sim2-neg"}">${esc(roas(s.avg_roas))}</b>
              <span class="num">${moneySpan(s.total_gp)}</span>
            </div>`).join("")}
          </div>`;
          renderLiveChartInto(body.querySelector("#fs-lv-chart"), f, 430);
          body.querySelectorAll("#fs-lv-met button").forEach((b) => {
            b.onclick = () => {
              S.metric = b.dataset.v;
              body.querySelectorAll("#fs-lv-met button").forEach((x) => x.classList.toggle("on", x === b));
              renderLiveChartInto(body.querySelector("#fs-lv-chart"), f, 430);
              drawDetail();
            };
          });
          body.querySelectorAll("#fs-lv-hor button").forEach((b) => {
            b.onclick = async () => {
              G.horizon = +b.dataset.h;
              ST.nav?.refreshGlobalBar();
              await runForecast(f.entity_id, f.level, S.budget);
              if (S.forecast) openLiveFullscreen(S.forecast);
            };
          });
          const ap = body.querySelector("#fs-lv-apply");
          if (ap) ap.onclick = () => openControlModal(api, {
            level: f.level, entity_id: f.entity_id, entity_name: f.entity_name,
            action: (S.budget ?? f.current_daily_spend) <= 0 ? "pause" : "budget",
            current_budget: f.current_daily_spend, value: Math.round(S.budget ?? f.current_daily_spend),
            why: `Full-screen ${G.horizon}d simulator plan.`,
          });
          body.querySelector("#fs-lv-studio").onclick = () => { if (activeFsClose) activeFsClose(); openInCreativeStudio({ mode: "iterate_winner", title: f.entity_name, angle: f.entity_name }); };
        },
      });
    }

    await loadOverview();
  }

  /* ================================================================ TAB 3: UPLOAD & TEST (PRD 15) */
  function readImageFileResized(file) {
    return new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => {
        const dataUrl = String(reader.result || "");
        if (!file.type.startsWith("image/")) {
          const b64 = dataUrl.includes(",") ? dataUrl.split(",")[1] : "";
          resolve({ name: file.name, mime: file.type || "application/octet-stream", data_b64: b64, previewUrl: "", size_kb: Math.round(file.size / 1024) });
          return;
        }
        const img = new Image();
        img.onload = () => {
          const w0 = img.naturalWidth, h0 = img.naturalHeight;
          const maxDim = 960;
          const scale = Math.min(1, maxDim / Math.max(w0, h0, 1));
          const c = document.createElement("canvas");
          c.width = Math.max(1, Math.round(w0 * scale));
          c.height = Math.max(1, Math.round(h0 * scale));
          c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
          const jpg = c.toDataURL("image/jpeg", 0.84);
          resolve({
            name: file.name, mime: "image/jpeg", data_b64: jpg.split(",")[1],
            previewUrl: jpg, width: w0, height: h0, size_kb: Math.round(file.size / 1024),
          });
        };
        img.onerror = () => resolve({ name: file.name, mime: file.type, data_b64: dataUrl.split(",")[1] || "", previewUrl: dataUrl });
        img.src = dataUrl;
      };
      reader.readAsDataURL(file);
    });
  }

  async function renderUploadTab(host, api, preselect, nav) {
    ST.api = api;
    ST.nav = nav || ST.nav;
    const S = ST.upload;
    const G = ST.global;
    if (preselect && preselect.budget) S.budget = Math.max(500, Math.round(preselect.budget));
    if (preselect && preselect.campaignName) S.campaignName = preselect.campaignName;

    host.innerHTML = `<div class="sim2-shell">
      <div class="sim2-card">
        <div class="sim2-card-hd">
          <div>
            <h3>Upload New Creative or Campaign Batch ${info("AI scans each creative, places it among your past ads, and compares raw vs optimized results.")}</h3>
            <p class="sim2-sub">Simulating ${G.horizon} days ${info("Change the window or end date at the top.")}</p>
          </div>
          <div class="sim2-controls">
            <label class="sim2-sub">Daily budget <input type="number" id="up-bud" class="sim2-input num" value="${S.budget}" min="500" step="500" style="width:96px"/></label>
            <button type="button" class="sim2-btn primary" id="up-run" ${S.busy ? "disabled" : ""}>${S.busy ? "Scanning…" : "Simulate Campaign"}</button>
          </div>
        </div>
        <div class="sim2-drop" id="up-drop">
          <input type="file" id="up-inp" accept="image/*,video/*" multiple hidden/>
          <div style="font-size:13px;font-weight:500;color:var(--text)">Drop a creative or a batch of ads</div>
          <div class="sim2-sub">Post and Story pairs welcome</div>
        </div>
        <div class="sim2-file-chips" id="up-chips"></div>
        <div id="up-samples-box"></div>
      </div>
      <div id="up-results"></div>
    </div>`;

    const drop = host.querySelector("#up-drop");
    const inp = host.querySelector("#up-inp");
    drop.onclick = () => inp.click();
    drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
    drop.ondragleave = () => drop.classList.remove("over");
    drop.ondrop = async (e) => {
      e.preventDefault(); drop.classList.remove("over");
      const added = await Promise.all([...e.dataTransfer.files].slice(0, 12).map(readImageFileResized));
      S.files = [...S.files, ...added].slice(0, 12);
      drawChips();
    };
    inp.onchange = async () => {
      const added = await Promise.all([...inp.files].slice(0, 12).map(readImageFileResized));
      S.files = [...S.files, ...added].slice(0, 12);
      drawChips();
    };
    host.querySelector("#up-bud").onchange = (e) => { S.budget = Math.max(500, +e.target.value || 5000); };
    host.querySelector("#up-run").onclick = () => runSim();

    function drawChips() {
      const box = host.querySelector("#up-chips");
      if (!S.files.length) { box.innerHTML = ""; return; }
      box.innerHTML = S.files.map((f, i) => `<span class="sim2-file-chip">
        ${f.previewUrl ? `<img src="${f.previewUrl}" alt=""/>` : ""}
        <span>${esc(f.name)}</span>
        ${f.width && f.height ? `<span class="sim2-mute">${f.width}×${f.height}</span>` : ""}
        <button type="button" data-rm="${i}" aria-label="Remove">×</button>
      </span>`).join("") + `<button type="button" class="sim2-btn sm" id="up-clear">Clear</button>`;
      box.querySelectorAll("[data-rm]").forEach((b) => { b.onclick = () => { S.files.splice(+b.dataset.rm, 1); drawChips(); drawSamples(); }; });
      const clr = box.querySelector("#up-clear");
      if (clr) clr.onclick = () => { S.files = []; drawChips(); drawSamples(); };
    }

    function drawSamples() {
      const box = host.querySelector("#up-samples-box");
      if (!S.samples || !S.samples.length) { box.innerHTML = ""; return; }
      const pickedPaths = new Set(S.files.map((f) => f.path).filter(Boolean));
      box.innerHTML = `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px;flex-wrap:wrap">
        <span class="sim2-sub">Quick pick: ${S.samples.length} files ready to test</span>
        <div class="sim2-controls">
          <button type="button" class="sim2-btn sm" id="up-pick-1">Load 1 Creative</button>
          <button type="button" class="sim2-btn sm" id="up-pick-6">Load 6-Creative Campaign Batch</button>
        </div>
      </div>
      <div class="sim2-sample-grid">
        ${S.samples.slice(0, 16).map((s, idx) => `<button type="button" class="sim2-sample-item ${pickedPaths.has(s.path) ? "on" : ""}" data-si="${idx}">
          <span class="sim2-clip" title="${esc(s.name)}">${esc(s.name)}</span>
          <span class="sim2-tag">${esc(s.aspect_hint || s.format)}</span>
        </button>`).join("")}
      </div>`;
      box.querySelector("#up-pick-1").onclick = () => {
        const s = S.samples[0];
        S.files = [{ name: s.name, path: s.path, width: s.width, height: s.height, size_kb: s.size_kb }];
        drawChips(); drawSamples(); runSim();
      };
      box.querySelector("#up-pick-6").onclick = () => {
        S.files = S.samples.slice(0, 6).map((s) => ({ name: s.name, path: s.path, width: s.width, height: s.height, size_kb: s.size_kb }));
        drawChips(); drawSamples(); runSim();
      };
      box.querySelectorAll("[data-si]").forEach((b) => {
        b.onclick = () => {
          const s = S.samples[+b.dataset.si];
          const existing = S.files.findIndex((f) => f.path === s.path);
          if (existing >= 0) S.files.splice(existing, 1);
          else S.files.push({ name: s.name, path: s.path, width: s.width, height: s.height, size_kb: s.size_kb });
          drawChips(); drawSamples();
        };
      });
    }

    async function runSim() {
      if (!S.files.length) {
        if (window.UI && UI.toast) UI.toast("Drop or select at least one creative first.", "warn");
        return;
      }
      S.busy = true;
      const btn = host.querySelector("#up-run");
      if (btn) { btn.disabled = true; btn.textContent = `Analyzing ${S.files.length} creative${S.files.length > 1 ? "s" : ""}…`; }
      host.querySelector("#up-results").innerHTML = '<div class="sim2-card"><div class="sk" style="height:340px"></div></div>';
      try {
        S.result = await api("/api/desk/sim2/upload/simulate", {
          method: "POST",
          body: {
            files: S.files.map((f) => ({ name: f.name, mime: f.mime, data_b64: f.data_b64, path: f.path, width: f.width, height: f.height })),
            daily_budget: S.budget,
            horizon_days: G.horizon,
            campaign_name: S.files.length > 1 ? `${S.files.length}-Creative Campaign` : S.files[0].name,
            ...(!G.backtest && G.cutoff ? { cutoff: G.cutoff } : {}),
          },
        });
        S.scope = S.files.length > 1 ? "consolidated" : "0";
        S.disabledLevers.clear();
        if (S.result.meta) syncDateMeta(S.result.meta);
        if (!ST.space.data) {
          try { ST.space.data = await api("/api/desk/sim2/space?space=sem&level=ad"); } catch (e) { /* optional bg */ }
        }
        drawResults();
      } catch (e) {
        host.querySelector("#up-results").innerHTML = `<div class="sim2-card"><p class="sim2-neg">${esc(e.message)}</p></div>`;
      } finally {
        S.busy = false;
        if (btn) { btn.disabled = false; btn.textContent = "Simulate Campaign"; }
      }
    }

    function activeLeverScale(opt) {
      const levers = (opt && opt.levers) || [];
      const fullLift = levers.reduce((s, lv) => s + Math.max(0, lv.roas_lift_pct || 0), 0);
      if (fullLift <= 0) return 1.0;
      const onLift = levers.reduce((s, lv, idx) => s + (S.disabledLevers.has(lv.key || String(idx)) ? 0 : Math.max(0, lv.roas_lift_pct || 0)), 0);
      return onLift / fullLift;
    }

    function buildUploadBlueprint(r, singleCreative) {
      const opt = r.optimization_plan || {};
      const setup = opt.recommended_setup || {};
      const activeLevers = (opt.levers || []).filter((lv, i) => !S.disabledLevers.has(lv.key || String(i))).map((lv) => lv.label);
      const list = singleCreative ? [singleCreative] : r.creatives;
      const title = singleCreative ? `Launch: ${singleCreative.name}` : `${r.campaign_name || "Simulated Batch"} (${list.length} creatives)`;
      return {
        title,
        prompt: `Pre-launch simulated campaign (${r.horizon_days}d forecast, ${inr(r.daily_budget)}/d). Creatives: ${list.map((c) => `${c.name} [${c.aspect_ratio}]`).join(", ")}. Applied account optimizations: ${activeLevers.join("; ")}. Keep all 22 Advantage+ Creative Enhancements OFF.`,
        campaign: {
          name: title.slice(0, 60),
          stage: setup.funnel_stage || "TOF",
          budget_level: setup.budget_level || "CBO",
          daily_budget: Math.round(r.daily_budget || S.budget),
        },
        adsets: [{ name: `${setup.audience_type || "Broad"} · ${setup.age_range || "25-54"} · Aspect-routed` }],
      };
    }

    function renderUploadChartInto(chartEl, r, cur, scale, height = 275) {
      const be = r.meta.breakeven_roas;
      const wo = cur.without_opt, wi = cur.with_opt;
      const mKey = S.metric;
      const yFmt = mKey === "roas" ? (v) => roas1(v) : (v) => inr(v);
      const blend = (raw, optVal) => raw + (optVal - raw) * scale;

      if (S.chartMode === "time") {
        const dWi = wi.daily || [], dWo = wo.daily || [];
        const optSeries = dWi.map((d, i) => {
          const rRaw = (dWo[i] && dWo[i][mKey]) ?? d[mKey];
          return blend(rRaw, d[mKey]);
        });
        const loVals = dWi.map((d, i) => {
          const rawR = (dWo[i] && dWo[i].roas) ?? d.roas;
          const adjP20 = blend(rawR * 0.85, d.p20_roas);
          return mKey === "roas" ? adjP20 : mKey === "revenue" ? d.spend * adjP20 : (d.spend * adjP20 / be - d.spend);
        });
        const hiVals = dWi.map((d, i) => {
          const rawR = (dWo[i] && dWo[i].roas) ?? d.roas;
          const adjP80 = blend(rawR * 1.15, d.p80_roas);
          return mKey === "roas" ? adjP80 : mKey === "revenue" ? d.spend * adjP80 : (d.spend * adjP80 / be - d.spend);
        });
        renderLineChart(chartEl, {
          height,
          xLabels: dWi.map((d) => `D${d.day}`),
          zeroFloor: mKey !== "gp",
          series: [
            { name: "With optimizations", vals: optSeries, color: "var(--violet)", width: 2.3 },
            { name: "Without optimizations", vals: dWo.map((d) => d[mKey]), color: "var(--muted)", dash: "4 3", width: 1.8 },
          ],
          band: { lo: loVals, hi: hiVals, color: "var(--violet)" },
          refLine: mKey === "roas" ? { val: be, label: `Break-even ${roas(be)}` } : (mKey === "gp" ? { val: 0, label: "Break-even ₹0" } : null),
          yFmt,
          tipRows: (i) => {
            const a = dWi[i], b = dWo[i];
            if (!a || !b) return null;
            const adjRoas = blend(b.roas, a.roas);
            const adjGp = blend(b.gp, a.gp);
            return { title: `Day ${a.day} of ${r.horizon_days}`, rows: [
              { value: roas(adjRoas), name: "with optimizations", color: "var(--violet)" },
              { value: roas(b.roas), name: "without optimizations", color: "var(--muted)" },
              { value: inr(adjGp, { sign: true }), name: "profit/d (opt)", color: adjGp >= 0 ? "var(--pos)" : "var(--neg)" },
              { value: inr(b.gp, { sign: true }), name: "profit/d (raw)", color: b.gp >= 0 ? "var(--pos)" : "var(--neg)" },
            ] };
          },
        });
      } else {
        const tiers = cur.budget_tiers || [];
        renderLineChart(chartEl, {
          height,
          xLabels: tiers.map((t) => `${t.label} (${inr(t.daily_budget)})`),
          zeroFloor: mKey !== "gp",
          series: [
            { name: "With optimizations", vals: tiers.map((t) => blend(t.without_opt[mKey], t.with_opt[mKey])), color: "var(--violet)", width: 2.3 },
            { name: "Without optimizations", vals: tiers.map((t) => t.without_opt[mKey]), color: "var(--muted)", dash: "4 3", width: 1.8 },
          ],
          refLine: mKey === "roas" ? { val: be, label: `Break-even ${roas(be)}` } : (mKey === "gp" ? { val: 0, label: "Break-even ₹0" } : null),
          yFmt,
          tipRows: (i) => {
            const t = tiers[i]; if (!t) return null;
            const adjR = blend(t.without_opt.roas, t.with_opt.roas);
            const adjGp = blend(t.without_opt.gp, t.with_opt.gp);
            return { title: `${inr(t.daily_budget)}/day (${t.label})`, rows: [
              { value: roas(adjR), name: "ROAS (opt)", color: "var(--violet)" },
              { value: roas(t.without_opt.roas), name: "ROAS (raw)", color: "var(--muted)" },
              { value: inr(adjGp, { sign: true }), name: `${r.horizon_days}d profit (opt)`, color: adjGp >= 0 ? "var(--pos)" : "var(--neg)" },
              { value: inr(adjGp - t.without_opt.gp, { sign: true }), name: "optimization lift", color: "var(--pos)" },
            ] };
          },
        });
      }
    }

    function placementVerdictText(r) {
      const allLks = [];
      const seen = new Set();
      r.creatives.forEach((c) => (c.lookalikes || []).slice(0, 3).forEach((l) => {
        if (!seen.has(l.entity_id)) { seen.add(l.entity_id); allLks.push(l); }
      }));
      if (!allLks.length) return `Placed among your past ads ${info("Click Full screen to see the closest matches.")}`;
      const be = r.meta.breakeven_roas;
      const winners = allLks.filter((l) => (l.roas || 0) >= be).length;
      const avgRoas = allLks.reduce((s, l) => s + (l.roas || 0), 0) / allLks.length;
      const topCamp = allLks[0].campaign_name || allLks[0].entity_name || "past ads";
      return `<b>${winners} of ${allLks.length}</b> closest past ads beat break-even ${info(`Closest to ${topCamp.slice(0, 34)}. Their average ROAS is ${roas1(avgRoas)}.`)}`;
    }

    function drawResults() {
      const r = S.result;
      const box = host.querySelector("#up-results");
      if (!r) { box.innerHTML = ""; return; }
      const be = r.meta.breakeven_roas;
      const isCons = S.scope === "consolidated";
      const cur = isCons ? r.consolidated : r.creatives[+S.scope] || r.creatives[0];
      const wo = cur.without_opt, wi = cur.with_opt;
      const opt = r.optimization_plan || {};
      const scale = activeLeverScale(opt);

      const adjRoas = wo.roas + (wi.roas - wo.roas) * scale;
      const adjRev = wo.total_revenue + (wi.total_revenue - wo.total_revenue) * scale;
      const adjGp = wo.total_gp + (wi.total_gp - wo.total_gp) * scale;
      const extraGp = adjGp - wo.total_gp;
      const extraRev = adjRev - wo.total_revenue;
      const extraRoasPct = wo.roas > 0 ? ((adjRoas - wo.roas) / wo.roas) * 100 : 0;

      // Filter clean background nodes for mini-map: all lookalikes + top 80 context dots
      const allSpaceNodes = (ST.space.data && ST.space.data.nodes) || [];
      const lkIds = new Set();
      r.creatives.forEach((c) => (c.lookalikes || []).slice(0, 4).forEach((l) => lkIds.add(l.entity_id)));
      const miniNodes = [
        ...allSpaceNodes.filter((n) => lkIds.has(n.id)),
        ...allSpaceNodes.filter((n) => !lkIds.has(n.id)).slice(0, 80),
      ];
      const overlayNodes = r.creatives.map((c) => ({
        id: c.id, name: c.name, coords: c.coords,
        with_roas: c.with_opt.roas, without_roas: c.without_opt.roas,
        bucket: c.bucket, bucket_label: c.bucket_label,
        lookalikeIds: (c.lookalikes || []).slice(0, 4).map((l) => l.entity_id),
      }));

      box.innerHTML = `<div class="sim2-shell">
        <div class="sim2-action-bar">
          <div class="sim2-controls">
            <div class="sim2-seg" id="up-scope">
              ${r.creatives.length > 1 ? `<button type="button" data-v="consolidated" class="${isCons ? "on" : ""}">Consolidated (${r.creatives.length} ads)</button>` : ""}
              ${r.creatives.map((c, i) => {
                const nm = String(c.name || "").replace(/\.(png|jpg|jpeg|webp|mp4|mov)$/i, "");
                const lbl = nm.length > 16 ? nm.slice(0, 15) + "…" : nm;
                return `<button type="button" data-v="${i}" class="${S.scope === String(i) ? "on" : ""}" title="${esc(c.name)}">${esc(lbl)}</button>`;
              }).join("")}
            </div>
          </div>
          <div class="sim2-controls">
            <div class="sim2-seg" id="up-cmode">
              <button type="button" data-v="time" class="${S.chartMode === "time" ? "on" : ""}">Over time</button>
              <button type="button" data-v="budget" class="${S.chartMode === "budget" ? "on" : ""}">Across budgets</button>
            </div>
            <div class="sim2-seg" id="up-met">
              ${[["roas", "ROAS"], ["revenue", "Revenue"], ["gp", "Gross profit"]].map(([v, l]) => `<button type="button" data-v="${v}" class="${S.metric === v ? "on" : ""}">${l}</button>`).join("")}
            </div>
            <button type="button" class="sim2-btn primary" id="up-launch-all">Stage Optimized Campaign in Launch →</button>
          </div>
        </div>
        <div class="sim2-kpis">
          <div class="sim2-kpi"><span class="sim2-kpi-l">Without optimizations</span><span class="sim2-kpi-v num ${wo.roas >= be ? "sim2-pos" : "sim2-neg"}">${esc(roas(wo.roas))}</span><span class="sim2-kpi-s">Rev ${esc(inr(wo.total_revenue))} · Profit ${esc(inr(wo.total_gp, { sign: true }))}</span></div>
          <div class="sim2-kpi"><span class="sim2-kpi-l">With selected optimizations</span><span class="sim2-kpi-v num ${adjRoas >= be ? "sim2-pos" : "sim2-neg"}">${esc(roas(adjRoas))}</span><span class="sim2-kpi-s">${arrowDelta(extraRoasPct)} lift vs raw launch</span></div>
          <div class="sim2-kpi"><span class="sim2-kpi-l">Optimization profit lift</span><span class="sim2-kpi-v">${moneySpan(extraGp)}</span><span class="sim2-kpi-s">Extra rev ${esc(inr(extraRev, { sign: true }))} over ${r.horizon_days}d</span></div>
          <div class="sim2-kpi"><span class="sim2-kpi-l">Predicted bucket</span><span class="sim2-kpi-v" style="font-size:15px">${bucketBadge(cur.bucket)}</span><span class="sim2-kpi-s">Range ${esc(roas(wi.p20_roas))} – ${esc(roas(wi.p80_roas))}</span></div>
          <div class="sim2-kpi"><span class="sim2-kpi-l">Account break-even</span><span class="sim2-kpi-v num">${esc(roas(be))}</span><span class="sim2-kpi-s">Baseline ${esc(roas(r.meta.baseline_roas))}</span></div>
        </div>
        <div class="sim2-grid-2">
          <div class="sim2-card">
            <div class="sim2-card-hd">
              <h3>With vs Without Optimizations (${S.chartMode === "time" ? `${r.horizon_days}d Trajectory` : "Budget Tiers"})</h3>
              <div class="sim2-card-hd-r">
                <span class="sim2-tag vio">${esc(inr(r.daily_budget))}/day</span>
                ${expandBtnHtml("up-exp-chart", "Full screen")}
              </div>
            </div>
            <div class="sim2-chart" id="up-chart"></div>
            <div class="sim2-legend">
              <span><i></i>With selected optimizations</span>
              <span><i class="dash"></i>Without optimizations (raw)</span>
              <span><i class="band"></i>Likely range (p20–p80)</span>
              <span><i class="be"></i>Break-even</span>
            </div>
          </div>
          <div class="sim2-card">
            <div class="sim2-card-hd">
              <h3>Vector Space Placement</h3>
              <div class="sim2-card-hd-r">
                ${expandBtnHtml("up-exp-map", "Full screen")}
              </div>
            </div>
            <div class="sim2-takeaway"><span>${placementVerdictText(r)}</span></div>
            <div id="up-map"></div>
          </div>
        </div>
        <div class="sim2-grid-equal">
          <div class="sim2-card">
            <div class="sim2-card-hd">
              <div>
                <h3>Account-Learned Optimizations ${info("Turn each fix on or off to see its effect, or apply it in Launch.")}</h3>
              </div>
              <span class="sim2-tag vio">${arrowDelta(extraRoasPct)} active</span>
            </div>
            <div class="sim2-levers">
              ${(opt.levers || []).map((lv, idx) => {
                const lkey = lv.key || String(idx);
                const on = !S.disabledLevers.has(lkey);
                const isAspect = /aspect|placement/i.test(`${lv.key} ${lv.label}`);
                const isBudget = /budget|pacing/i.test(`${lv.key} ${lv.label}`);
                return `<div class="sim2-lever ${on ? "" : "off"}">
                  <div class="sim2-lever-top">
                    <label class="sim2-lever-chk">
                      <input type="checkbox" data-lv-tog="${esc(lkey)}" ${on ? "checked" : ""}/>
                      <span>${esc(lv.label)}</span>
                      ${info(lv.detail)}
                    </label>
                    ${arrowDelta(on ? lv.roas_lift_pct : 0)}
                  </div>
                  <div class="sim2-lever-bar"><i style="width:${on ? Math.min(100, Math.max(8, Math.round((lv.roas_lift_pct || 0) * 5))) : 0}%"></i></div>
                  <div class="sim2-lever-foot">
                    <span class="sim2-lever-sub" style="color:var(--text-2)">Proof ${info(lv.basis)}</span>
                    <div class="sim2-action-btns">
                      ${isAspect ? `<button type="button" class="sim2-btn xs" data-lv-act="studio">Make Missing Size →</button>` : ""}
                      ${isBudget && opt.recommended_setup && opt.recommended_setup.recommended_daily_budget ? `<button type="button" class="sim2-btn xs" data-lv-act="snapbud" data-val="${opt.recommended_setup.recommended_daily_budget}">Use ${esc(inr(opt.recommended_setup.recommended_daily_budget))}/d</button>` : ""}
                      <button type="button" class="sim2-btn xs" data-lv-act="launch">Apply in Launch →</button>
                    </div>
                  </div>
                </div>`;
              }).join("")}
            </div>
          </div>
          <div class="sim2-card">
            <div class="sim2-card-hd">
              <h3>${isCons ? "Meta Spend Concentration & Creative Actions" : "AI Visual Breakdown & Lookalikes"}</h3><span id="up-ai-setup"></span>
              ${expandBtnHtml("up-exp-cards", "Expand")}
            </div>
            <div class="sim2-creative-cards">
              ${r.creatives.map((c, i) => {
                const sc = c.scan || {};
                const alloc = (r.consolidated.spend_allocation || []).find((a) => a.index === c.index);
                const localFile = S.files[i] || {};
                const needsWork = (c.with_opt.roas < be) || ((sc.thumb_stop_score ?? 8) < 7);
                return `<div class="sim2-ccard ${S.scope === String(i) ? "on" : ""}" data-ci="${i}">
                  <div class="sim2-ccard-hd">
                    ${localFile.previewUrl ? `<img class="sim2-ccard-thumb" src="${localFile.previewUrl}" alt=""/>` : `<div class="sim2-ccard-thumb">${esc(c.aspect_ratio)}</div>`}
                    <div style="min-width:0;flex:1">
                      <div class="sim2-node-title">${esc(c.name)}</div>
                      <div class="sim2-sub">${esc(c.aspect_ratio)} · ${esc(sc.angle || "creative")} · ${esc(sc.model_used || c.scan_source)}</div>
                    </div>
                    ${alloc ? `<span class="sim2-tag vio num">${esc(alloc.share_pct)}% spend</span>` : ""}
                  </div>
                  ${sc.visual_summary ? `<div class="sim2-sub" data-nocard="1">What the AI sees ${info(sc.visual_summary)}</div>` : ""}
                  <div class="sim2-scores num">
                    <div><span>Thumb-stop</span><b>${sc.thumb_stop_score ?? "–"}/10</b></div>
                    <div><span>Clarity</span><b>${sc.product_clarity_score ?? "–"}/10</b></div>
                    <div><span>Brand fit</span><b>${sc.brand_fit_score ?? "–"}/10</b></div>
                  </div>
                  <div style="display:flex;justify-content:space-between;font-size:12px">
                    <span>Raw: <b class="num">${esc(roas(c.without_opt.roas))}</b></span>
                    <span>Optimized: <b class="num ${c.with_opt.roas >= be ? "sim2-pos" : "sim2-neg"}">${esc(roas(c.with_opt.roas))}</b></span>
                  </div>
                  <div class="sim2-ccard-acts" data-nocard="1">
                    <button type="button" class="sim2-btn xs primary" data-ca-launch="${i}">Launch Ad →</button>
                    <button type="button" class="sim2-btn xs ${needsWork ? "active" : ""}" data-ca-studio="${i}">${needsWork ? "Fix in Studio →" : "Make Variants →"}</button>
                  </div>
                </div>`;
              }).join("")}
            </div>
            ${!isCons && cur.lookalikes && cur.lookalikes.length ? `<div style="margin-top:8px">
              <div class="sim2-sub" style="margin-bottom:4px">Closest past creatives</div>
              <div class="sim2-tbl-wrap"><table class="sim2-tbl">
                <thead><tr><th>Historical ad</th><th class="r">Similarity</th><th class="r">ROAS</th><th class="r">Spend</th></tr></thead>
                <tbody>${cur.lookalikes.slice(0, 5).map((lk) => `<tr>
                  <td><span class="sim2-clip" title="${esc(lk.entity_name)}">${esc(lk.entity_name)}</span><span class="sim2-sub">${esc(lk.campaign_name)}</span></td>
                  <td class="r num">${esc(Math.round((lk.sem_similarity || lk.similarity || 0) * 100))}%</td>
                  <td class="r num ${lk.roas >= be ? "sim2-pos" : "sim2-neg"}">${esc(roas(lk.roas))}</td>
                  <td class="r num">${esc(inr(lk.spend))}</td>
                </tr>`).join("")}</tbody>
              </table></div>
            </div>` : ""}
          </div>
        </div>
      </div>`;

      // Bind toggles & actions
      box.querySelectorAll("#up-scope button").forEach((b) => { b.onclick = () => { S.scope = b.dataset.v; drawResults(); }; });
      box.querySelectorAll("#up-cmode button").forEach((b) => { b.onclick = () => { S.chartMode = b.dataset.v; drawResults(); }; });
      box.querySelectorAll("#up-met button").forEach((b) => { b.onclick = () => { S.metric = b.dataset.v; drawResults(); }; });
      box.querySelectorAll("[data-ci]").forEach((el) => {
        el.onclick = (e) => { if (e.target.closest("[data-nocard]")) return; S.scope = el.dataset.ci; drawResults(); };
      });
      box.querySelector("#up-launch-all").onclick = () => openInLaunch(buildUploadBlueprint(r, isCons ? null : cur));
      box.querySelectorAll("[data-lv-tog]").forEach((cb) => {
        cb.onchange = () => {
          if (cb.checked) S.disabledLevers.delete(cb.dataset.lvTog);
          else S.disabledLevers.add(cb.dataset.lvTog);
          drawResults();
        };
      });
      box.querySelectorAll("[data-lv-act]").forEach((b) => {
        b.onclick = () => {
          const act = b.dataset.lvAct;
          if (act === "launch") openInLaunch(buildUploadBlueprint(r, null));
          else if (act === "studio") openInCreativeStudio({ mode: "static_sprint", title: "Aspect-ratio pair refresh", angle: r.creatives[0]?.scan?.angle || r.campaign_name });
          else if (act === "snapbud") {
            S.budget = Math.max(500, Math.round(+b.dataset.val || 3000));
            const budInp = host.querySelector("#up-bud"); if (budInp) budInp.value = S.budget;
            runSim();
          }
        };
      });
      box.querySelectorAll("[data-ca-launch]").forEach((b) => {
        b.onclick = (e) => { e.stopPropagation(); openInLaunch(buildUploadBlueprint(r, r.creatives[+b.dataset.caLaunch])); };
      });
      box.querySelectorAll("[data-ca-studio]").forEach((b) => {
        b.onclick = (e) => {
          e.stopPropagation();
          const c = r.creatives[+b.dataset.caStudio];
          openInCreativeStudio({ mode: "iterate_winner", title: c.name, angle: (c.scan && c.scan.angle) || c.name });
        };
      });

      const aiSlot = box.querySelector("#up-ai-setup");
      if (aiSlot && window.K && K.setup && r.creatives.length && r.creatives.every((c) => (c.scan_source || "") === "offline_heuristic")) {
        aiSlot.replaceWith(K.setup.button("gemini", { label: "Set up AI scan", kind: "line", onDone: () => runSim() }));
      }
      renderUploadChartInto(box.querySelector("#up-chart"), r, cur, scale, 275);
      const upOverlay = overlayNodes.map((ov, idx) => {
        const alloc = (r.consolidated.spend_allocation || []).find((a) => a.index === idx);
        const share = alloc ? (alloc.share_pct / 100) : (1 / Math.max(1, overlayNodes.length));
        return { ...ov, est_spend: Math.max(1500, r.daily_budget * r.horizon_days * share) };
      });
      mountVectorCanvas(box.querySelector("#up-map"), {
        nodes: miniNodes, overlayNodes: upOverlay, clusters: ST.space.data && ST.space.data.clusters,
        space: "sem", dim: "quad", be, mini: true,
      });

      // Full-screen Expand modals
      box.querySelector("#up-exp-chart").onclick = () => {
        openFullscreen({
          title: `With vs Without Optimizations (${r.horizon_days}d · ${inr(r.daily_budget)}/d)`,
          subtitle: `Raw ${roas(wo.roas)} → Optimized ${roas(adjRoas)} (${pct(extraRoasPct, true)} · ${inr(extraGp, { sign: true })} extra profit)`,
          renderBody(fsBody) {
            fsBody.innerHTML = `<div class="sim2-topbar">
              <div class="sim2-controls">
                <div class="sim2-seg" id="fs-up-cm">
                  <button type="button" data-v="time" class="${S.chartMode === "time" ? "on" : ""}">Over time</button>
                  <button type="button" data-v="budget" class="${S.chartMode === "budget" ? "on" : ""}">Across budgets</button>
                </div>
                <div class="sim2-seg" id="fs-up-met">
                  ${[["roas", "ROAS"], ["revenue", "Revenue"], ["gp", "Gross profit"]].map(([v, l]) => `<button type="button" data-v="${v}" class="${S.metric === v ? "on" : ""}">${l}</button>`).join("")}
                </div>
              </div>
              <button type="button" class="sim2-btn primary" id="fs-up-launch">Stage Optimized Campaign in Launch →</button>
            </div>
            <div class="sim2-chart fs" id="fs-up-ch"></div>
            <div class="sim2-legend">
              <span><i></i>With selected optimizations</span>
              <span><i class="dash"></i>Without optimizations (raw)</span>
              <span><i class="band"></i>Likely range (p20–p80)</span>
              <span><i class="be"></i>Break-even</span>
            </div>`;
            const drawCh = () => renderUploadChartInto(fsBody.querySelector("#fs-up-ch"), r, cur, scale, 450);
            drawCh();
            fsBody.querySelectorAll("#fs-up-cm button").forEach((b) => { b.onclick = () => { S.chartMode = b.dataset.v; fsBody.querySelectorAll("#fs-up-cm button").forEach((x) => x.classList.toggle("on", x === b)); drawCh(); drawResults(); }; });
            fsBody.querySelectorAll("#fs-up-met button").forEach((b) => { b.onclick = () => { S.metric = b.dataset.v; fsBody.querySelectorAll("#fs-up-met button").forEach((x) => x.classList.toggle("on", x === b)); drawCh(); drawResults(); }; });
            fsBody.querySelector("#fs-up-launch").onclick = () => { if (activeFsClose) activeFsClose(); openInLaunch(buildUploadBlueprint(r, isCons ? null : cur)); };
          },
        });
      };

      box.querySelector("#up-exp-map").onclick = () => {
        openFullscreen({
          title: `Vector Space Placement: ${r.creatives.length} Uploaded Creative${r.creatives.length > 1 ? "s" : ""}`,
          subtitle: "★ your uploads · dashed lines to closest past ads",
          renderBody(fsBody, { addCleanup }) {
            let dim = "quad";
            fsBody.innerHTML = `<div class="sim2-topbar">
              <div class="sim2-takeaway" style="flex:1"><span>${placementVerdictText(r)}</span></div>
              <div class="sim2-controls">
                <div class="sim2-seg" id="fs-um-dim">
                  <button type="button" data-v="quad" class="on">Quadrant</button>
                  <button type="button" data-v="3d">3D Vector</button>
                  <button type="button" data-v="2d">2D Vector</button>
                </div>
                <button type="button" class="sim2-btn primary" id="fs-um-launch">Stage in Launch →</button>
              </div>
            </div>
            <div class="sim2-fs-grid">
              <div id="fs-um-cv"></div>
              <div class="sim2-card">
                <div class="sim2-card-hd"><h3>Closest Historical Lookalikes</h3></div>
                <div class="sim2-tbl-wrap" style="max-height:60vh;overflow-y:auto"><table class="sim2-tbl">
                  <thead><tr><th>Uploaded → Match</th><th class="r">Sim</th><th class="r">ROAS</th><th class="r">Spend</th></tr></thead>
                  <tbody>${r.creatives.flatMap((c) => (c.lookalikes || []).slice(0, 3).map((lk) => `<tr>
                    <td><span class="sim2-clip" title="${esc(lk.entity_name)}">${esc(lk.entity_name)}</span><span class="sim2-sub">★ ${esc(c.name.slice(0, 20))} · ${esc(lk.campaign_name)}</span></td>
                    <td class="r num">${esc(Math.round((lk.sem_similarity || lk.similarity || 0) * 100))}%</td>
                    <td class="r num ${lk.roas >= be ? "sim2-pos" : "sim2-neg"}">${esc(roas(lk.roas))}</td>
                    <td class="r num">${esc(inr(lk.spend))}</td>
                  </tr>`)).join("")}</tbody>
                </table></div>
              </div>
            </div>`;
            let cv = null;
            const drawCv = () => {
              if (cv) cv.disconnect();
              const nodes = allSpaceNodes.slice(0, 220);
              cv = mountVectorCanvas(fsBody.querySelector("#fs-um-cv"), {
                nodes, overlayNodes: upOverlay, clusters: ST.space.data && ST.space.data.clusters,
                axisLabels: ST.space.data && ST.space.data.axis_labels,
                space: "sem", dim, be, fs: true,
              });
            };
            addCleanup(() => { if (cv) cv.disconnect(); });
            drawCv();
            fsBody.querySelectorAll("#fs-um-dim button").forEach((b) => {
              b.onclick = () => { dim = b.dataset.v; fsBody.querySelectorAll("#fs-um-dim button").forEach((x) => x.classList.toggle("on", x === b)); drawCv(); };
            });
            fsBody.querySelector("#fs-um-launch").onclick = () => { if (activeFsClose) activeFsClose(); openInLaunch(buildUploadBlueprint(r, null)); };
          },
        });
      };

      box.querySelector("#up-exp-cards").onclick = () => {
        openFullscreen({
          title: `Creative Breakdown & AI Scores (${r.creatives.length} ads)`,
          subtitle: `${r.horizon_days}d simulation at ${inr(r.daily_budget)}/day`,
          renderBody(fsBody) {
            fsBody.innerHTML = `<div class="sim2-creative-cards" style="grid-template-columns:repeat(auto-fill,minmax(320px,1fr))">
              ${r.creatives.map((c, i) => {
                const sc = c.scan || {};
                return `<div class="sim2-ccard">
                  <div class="sim2-ccard-hd">
                    <div class="sim2-ccard-thumb">${esc(c.aspect_ratio)}</div>
                    <div style="min-width:0;flex:1"><div class="sim2-node-title">${esc(c.name)}</div><div class="sim2-sub">${esc(sc.angle || "")} · ${esc(sc.model_used || c.scan_source)}</div></div>
                    ${bucketBadge(c.bucket)}
                  </div>
                  <div class="sim2-sub">
                    ${sc.visual_summary ? `What the AI sees ${info(sc.visual_summary)}` : ""}
                    ${(sc.risks && sc.risks.length) ? ` · <b style="color:var(--neg)">${sc.risks.length} risks</b> ${info(sc.risks.join(". "))}` : ""}
                    ${(sc.strengths && sc.strengths.length) ? ` · <b style="color:var(--pos)">${sc.strengths.length} strengths</b> ${info(sc.strengths.join(". "))}` : ""}
                  </div>
                  <div class="sim2-scores num">
                    <div><span>Thumb-stop</span><b>${sc.thumb_stop_score ?? "–"}/10</b></div>
                    <div><span>Clarity</span><b>${sc.product_clarity_score ?? "–"}/10</b></div>
                    <div><span>Brand fit</span><b>${sc.brand_fit_score ?? "–"}/10</b></div>
                  </div>
                  <div style="display:flex;justify-content:space-between;font-size:12px">
                    <span>Raw: <b class="num">${esc(roas(c.without_opt.roas))}</b></span>
                    <span>Optimized: <b class="num ${c.with_opt.roas >= be ? "sim2-pos" : "sim2-neg"}">${esc(roas(c.with_opt.roas))}</b></span>
                  </div>
                  <div class="sim2-ccard-acts">
                    <button type="button" class="sim2-btn xs primary" data-fsc-l="${i}">Stage in Launch →</button>
                    <button type="button" class="sim2-btn xs" data-fsc-s="${i}">Improve in Studio →</button>
                  </div>
                </div>`;
              }).join("")}
            </div>`;
            fsBody.querySelectorAll("[data-fsc-l]").forEach((b) => { b.onclick = () => { if (activeFsClose) activeFsClose(); openInLaunch(buildUploadBlueprint(r, r.creatives[+b.dataset.fscL])); }; });
            fsBody.querySelectorAll("[data-fsc-s]").forEach((b) => { b.onclick = () => { if (activeFsClose) activeFsClose(); const c = r.creatives[+b.dataset.fscS]; openInCreativeStudio({ mode: "iterate_winner", title: c.name, angle: (c.scan && c.scan.angle) || c.name }); }; });
          },
        });
      };
    }

    drawChips();
    if (!S.samples) {
      try {
        const res = await api("/api/desk/sim2/sample_files?limit=16");
        S.samples = res.files || [];
      } catch (e) { S.samples = []; }
    }
    drawSamples();
    if (S.result) {
      if (S.result.horizon_days !== G.horizon && S.files.length) runSim();
      else drawResults();
    }
  }

  /* ================================================================ TAB 4: PROPOSED CAMPAIGNS (PRD 16) */
  async function renderProposedTab(host, api, preselect, nav) {
    ST.api = api;
    ST.nav = nav || ST.nav;
    const S = ST.proposed;
    const G = ST.global;
    host.innerHTML = `<div class="sim2-shell">
      <div class="sim2-topbar">
        <div class="sim2-controls">
          <div class="sim2-seg" id="pr-cmode">
            <button type="button" data-v="time" class="${S.chartMode === "time" ? "on" : ""}">Over time</button>
            <button type="button" data-v="budget" class="${S.chartMode === "budget" ? "on" : ""}">Across budgets</button>
          </div>
          <div class="sim2-seg" id="pr-met">
            ${[["roas", "ROAS"], ["revenue", "Revenue"], ["gp", "Gross profit"]].map(([v, l]) => `<button type="button" data-v="${v}" class="${S.metric === v ? "on" : ""}">${l}</button>`).join("")}
          </div>
          <span class="sim2-sub">Comparing ${G.horizon} days ${info("Pick other dates or windows at the top.")}</span>
        </div>
        <span class="sim2-meta-pill" id="pr-meta">Loading proposals…</span>
      </div>
      <div id="pr-kpis"></div>
      <div class="sim2-grid-split">
        <div class="sim2-card">
          <div class="sim2-card-hd"><h3>Agent-Proposed Campaigns</h3><span class="sim2-sub">Ranked by lift vs account baseline</span></div>
          <div class="sim2-prop-list" id="pr-list"><div class="sk" style="height:360px"></div></div>
        </div>
        <div class="sim2-card" id="pr-detail"><div class="sk" style="height:420px"></div></div>
      </div>
    </div>`;

    host.querySelectorAll("#pr-cmode button").forEach((b) => {
      b.onclick = () => { S.chartMode = b.dataset.v; host.querySelectorAll("#pr-cmode button").forEach((x) => x.classList.toggle("on", x === b)); drawDetail(); };
    });
    host.querySelectorAll("#pr-met button").forEach((b) => {
      b.onclick = () => { S.metric = b.dataset.v; host.querySelectorAll("#pr-met button").forEach((x) => x.classList.toggle("on", x === b)); drawDetail(); };
    });

    function buildProposalBlueprint(p) {
      const bp = p.launch_blueprint ? JSON.parse(JSON.stringify(p.launch_blueprint)) : {};
      const bud = Math.round(S.budget || p.simulated_daily_budget || p.recommended_daily_budget || 3000);
      return {
        ...bp,
        title: p.title,
        prompt: bp.prompt || `${p.title} (${S.audience || p.audience_type}, age ${S.ageRange || p.age_range}, ${S.gender || p.gender}, ${p.format_mix}). ${p.why || ""}`,
        campaign: {
          ...(bp.campaign || {}),
          name: (bp.campaign && bp.campaign.name) || p.title.slice(0, 60),
          daily_budget: bud,
        },
        adsets: (bp.adsets && bp.adsets.length) ? bp.adsets : [{ name: `${S.audience || p.audience_type} · ${S.ageRange || p.age_range}` }],
      };
    }

    async function loadProposals() {
      try {
        const cutQs = (!G.backtest && G.cutoff) ? `&cutoff=${encodeURIComponent(G.cutoff)}` : "";
        S.data = await api(`/api/desk/sim2/proposed?horizon=${G.horizon}${cutQs}`);
      } catch (e) {
        host.querySelector("#pr-list").innerHTML = `<p class="sim2-neg">${esc(e.message)}</p>`;
        return;
      }
      const b = S.data.baseline || {};
      const m = S.data.meta || {};
      syncDateMeta(m);
      host.querySelector("#pr-meta").innerHTML = `Cutoff <b>${esc(m.cutoff_date)}</b> · ${m.n_proposals} proposals`;
      host.querySelector("#pr-kpis").innerHTML = `<div class="sim2-kpis">
        <div class="sim2-kpi"><span class="sim2-kpi-l">Account baseline ROAS</span><span class="sim2-kpi-v num">${esc(roas(b.baseline_roas))}</span><span class="sim2-kpi-s">Trailing live average</span></div>
        <div class="sim2-kpi"><span class="sim2-kpi-l">Break-even ROAS</span><span class="sim2-kpi-v num">${esc(roas(b.breakeven_roas))}</span><span class="sim2-kpi-s">Gross margin ${esc(pct(b.gross_margin_pct))}</span></div>
        <div class="sim2-kpi"><span class="sim2-kpi-l">Top proposal lift</span><span class="sim2-kpi-v">${arrowDelta(m.top_roas_lift_pct)}</span><span class="sim2-kpi-s">vs current baseline ROAS</span></div>
        <div class="sim2-kpi"><span class="sim2-kpi-l">Top extra ${G.horizon}d profit</span><span class="sim2-kpi-v">${moneySpan(m.top_extra_gp)}</span><span class="sim2-kpi-s">Above baseline at same spend</span></div>
      </div>`;

      const props = S.data.proposals || [];
      if (!S.selectedId || !props.some((p) => p.proposal_id === S.selectedId)) {
        if (props.length) pickProposal(props[0]);
      } else {
        pickProposal(props.find((p) => p.proposal_id === S.selectedId));
      }
      drawList();
    }

    function pickProposal(p) {
      S.selectedId = p.proposal_id;
      S.activeProp = p;
      S.activeBaseline = S.data.baseline;
      S.budget = p.simulated_daily_budget || p.recommended_daily_budget;
      S.audience = p.audience_type || "";
      S.ageRange = p.age_range || "";
      S.gender = p.gender_target || p.gender || "";
      drawList();
      drawDetail();
    }

    function drawList() {
      const props = (S.data && S.data.proposals) || [];
      const box = host.querySelector("#pr-list");
      box.innerHTML = props.map((p) => {
        const beatsBase = (p.summary.roas_lift_pct || 0) >= 0 && (p.summary.extra_gp || 0) >= 0;
        return `<div class="sim2-prop-card ${p.proposal_id === S.selectedId ? "sel" : ""}" data-pid="${esc(p.proposal_id)}">
        <div class="sim2-prop-top">
          <div class="sim2-prop-title">${esc(p.title)}</div>
          ${arrowDelta(p.summary.roas_lift_pct)}
        </div>
        <div class="sim2-prop-tags">
          <span class="sim2-tag">${esc(p.audience_type)}</span>
          <span class="sim2-tag">Age ${esc(p.age_range)}</span>
          <span class="sim2-tag">${esc(p.gender)}</span>
          <span class="sim2-tag">${esc(p.format_mix)}</span>
        </div>
        <div style="display:flex;justify-content:space-between;font-size:12px">
          <span>Predicted <b class="num">${esc(roas(p.summary.pred_roas))}</b> <span class="sim2-mute">vs ${esc(roas(p.summary.baseline_roas))}</span></span>
          <span>${moneySpan(p.summary.extra_gp)} <span class="sim2-mute">vs base</span></span>
        </div>
        <div class="sim2-prop-foot" data-noprop="1">
          <span class="sim2-sub num">${esc(inr(p.recommended_daily_budget))}/d${beatsBase ? " rec." : " · below base"}</span>
          <div class="sim2-action-btns">
            <button type="button" class="sim2-btn xs" data-p-studio="${esc(p.proposal_id)}">Make Ads →</button>
            <button type="button" class="sim2-btn xs ${beatsBase ? "primary" : ""}" data-p-launch="${esc(p.proposal_id)}">${beatsBase ? "Launch →" : "Tune & Stage →"}</button>
          </div>
        </div>
      </div>`;
      }).join("");
      box.querySelectorAll("[data-pid]").forEach((c) => {
        c.onclick = (e) => {
          if (e.target.closest("[data-noprop]")) return;
          const p = props.find((x) => x.proposal_id === c.dataset.pid);
          if (p) pickProposal(p);
        };
      });
      box.querySelectorAll("[data-p-launch]").forEach((b) => {
        b.onclick = (e) => { e.stopPropagation(); const p = props.find((x) => x.proposal_id === b.dataset.pLaunch); if (p) openInLaunch(buildProposalBlueprint(p)); };
      });
      box.querySelectorAll("[data-p-studio]").forEach((b) => {
        b.onclick = (e) => { e.stopPropagation(); const p = props.find((x) => x.proposal_id === b.dataset.pStudio); if (p) openInCreativeStudio({ mode: "static_sprint", title: p.title, angle: p.creative_angle || p.title }); };
      });
    }

    async function resimulate() {
      if (!S.selectedId) return;
      S.busy = true;
      try {
        const res = await api("/api/desk/sim2/proposed/simulate", {
          method: "POST",
          body: {
            proposal_id: S.selectedId,
            daily_budget: S.budget,
            horizon_days: G.horizon,
            audience_type: S.audience || undefined,
            age_range: S.ageRange || undefined,
            gender: S.gender || undefined,
            ...(!G.backtest && G.cutoff ? { cutoff: G.cutoff } : {}),
          },
        });
        S.activeProp = res.proposal;
        S.activeBaseline = res.baseline;
        drawDetail();
      } catch (e) {
        if (window.UI && UI.toast) UI.toast(e.message, "err");
      } finally { S.busy = false; }
    }

    function renderPropChartInto(chartEl, p, be, height = 275) {
      const mKey = S.metric;
      const yFmt = mKey === "roas" ? (v) => roas1(v) : (v) => inr(v);
      if (S.chartMode === "time") {
        const tr = p.trajectory || [];
        const baseKey = mKey === "roas" ? "baseline_roas" : mKey === "revenue" ? "baseline_revenue" : "baseline_gp";
        const loVals = tr.map((d) => (mKey === "roas" ? d.roas_p20 : mKey === "revenue" ? d.spend * d.roas_p20 : d.spend * d.roas_p20 / be - d.spend));
        const hiVals = tr.map((d) => (mKey === "roas" ? d.roas_p80 : mKey === "revenue" ? d.spend * d.roas_p80 : d.spend * d.roas_p80 / be - d.spend));
        renderLineChart(chartEl, {
          height,
          xLabels: tr.map((d) => (G.horizon > 45 ? (d.date || `D${d.day}`).slice(5) : `D${d.day}`)),
          zeroFloor: mKey !== "gp",
          series: [
            { name: "Proposed", vals: tr.map((d) => d[mKey]), color: "var(--violet)", width: 2.3 },
            { name: "Account baseline", vals: tr.map((d) => d[baseKey]), color: "var(--muted)", dash: "4 3", width: 1.8 },
          ],
          band: { lo: loVals, hi: hiVals, color: "var(--violet)" },
          refLine: mKey === "roas" ? { val: be, label: `Break-even ${roas(be)}` } : (mKey === "gp" ? { val: 0, label: "Break-even ₹0" } : null),
          yFmt,
          tipRows: (i) => {
            const d = tr[i]; if (!d) return null;
            return { title: `Day ${d.day} (${d.date})`, rows: [
              { value: roas(d.roas), name: "proposed ROAS", color: "var(--violet)" },
              { value: roas(d.baseline_roas), name: "baseline ROAS", color: "var(--muted)" },
              { value: inr(d.gp, { sign: true }), name: "proposed profit/d", color: d.gp >= 0 ? "var(--pos)" : "var(--neg)" },
              { value: inr(d.baseline_gp, { sign: true }), name: "baseline profit/d", color: "var(--muted)" },
            ] };
          },
        });
      } else {
        const tiers = p.budget_tiers || [];
        const pVals = tiers.map((t) => (mKey === "roas" ? t.pred_roas : mKey === "revenue" ? t.total_revenue : t.total_gp));
        const bVals = tiers.map((t) => (mKey === "roas" ? t.baseline_roas : mKey === "revenue" ? t.total_spend * t.baseline_roas : t.total_gp - t.extra_gp_vs_baseline));
        renderLineChart(chartEl, {
          height,
          xLabels: tiers.map((t) => `${t.label} (${inr(t.daily_budget)})`),
          zeroFloor: mKey !== "gp",
          series: [
            { name: "Proposed", vals: pVals, color: "var(--violet)", width: 2.3 },
            { name: "Account baseline", vals: bVals, color: "var(--muted)", dash: "4 3", width: 1.8 },
          ],
          refLine: mKey === "roas" ? { val: be, label: `Break-even ${roas(be)}` } : (mKey === "gp" ? { val: 0, label: "Break-even ₹0" } : null),
          yFmt,
          tipRows: (i) => {
            const t = tiers[i]; if (!t) return null;
            return { title: `${inr(t.daily_budget)}/day (${t.label})`, rows: [
              { value: roas(t.pred_roas), name: "proposed ROAS", color: "var(--violet)" },
              { value: roas(t.baseline_roas), name: "baseline ROAS", color: "var(--muted)" },
              { value: pct(t.roas_lift_pct, true), name: "lift vs baseline", color: t.roas_lift_pct >= 0 ? "var(--pos)" : "var(--neg)" },
              { value: inr(t.extra_gp_vs_baseline, { sign: true }), name: "extra profit vs base", color: t.extra_gp_vs_baseline >= 0 ? "var(--pos)" : "var(--neg)" },
            ] };
          },
        });
      }
    }

    function drawDetail() {
      const p = S.activeProp;
      const box = host.querySelector("#pr-detail");
      if (!p) return;
      const sm = p.summary || {};
      const be = (S.activeBaseline && S.activeBaseline.breakeven_roas) || 3.0;
      const opts = (S.data && S.data.audience_options) || {};
      const maxBud = Math.max(5000, Math.round((p.recommended_daily_budget || 3000) * 3.5 / 500) * 500);

      box.innerHTML = `
        <div class="sim2-card-hd">
          <div>
            <h3>${esc(p.title)} <span class="sim2-tag vio">${esc(p.source_label || p.source)}</span> ${info(p.why || "")}</h3>
          </div>
          <div class="sim2-card-hd-r">
            ${expandBtnHtml("pr-expand", "Full screen")}
            <button type="button" class="sim2-btn sm" id="pr-studio">Create Ads in Studio →</button>
            <button type="button" class="sim2-btn sm" id="pr-test">Test Creatives →</button>
            <button type="button" class="sim2-btn primary" id="pr-launch">Stage in Launch →</button>
          </div>
        </div>
        <div class="sim2-kpis">
          <div class="sim2-kpi"><span class="sim2-kpi-l">Predicted ROAS</span><span class="sim2-kpi-v num ${sm.pred_roas >= be ? "sim2-pos" : "sim2-neg"}">${esc(roas(sm.pred_roas))}</span><span class="sim2-kpi-s">${arrowDelta(sm.roas_lift_pct)} vs baseline ${esc(roas(sm.baseline_roas))}</span></div>
          <div class="sim2-kpi"><span class="sim2-kpi-l">Extra ${G.horizon}d profit</span><span class="sim2-kpi-v">${moneySpan(sm.extra_gp)}</span><span class="sim2-kpi-s">Total profit ${esc(inr(sm.total_gp, { sign: true }))}</span></div>
          <div class="sim2-kpi"><span class="sim2-kpi-l">Projected revenue</span><span class="sim2-kpi-v num">${esc(inr(sm.total_revenue))}</span><span class="sim2-kpi-s">Spend ${esc(inr(sm.total_spend))}</span></div>
          <div class="sim2-kpi"><span class="sim2-kpi-l">Confidence / Bucket</span><span class="sim2-kpi-v" style="font-size:14px">${bucketBadge(sm.bucket)}</span><span class="sim2-kpi-s">${esc(sm.confidence_label || "Medium")} · Enhancements OFF</span></div>
        </div>
        <div class="sim2-slider-row">
          <span class="sim2-sub">Budget</span>
          <input type="range" id="pr-rng" min="500" max="${maxBud}" step="250" value="${Math.round(S.budget || p.recommended_daily_budget)}"/>
          <b class="num" id="pr-rng-v" style="min-width:82px">${esc(inr(S.budget || p.recommended_daily_budget))}/d</b>
          <select class="sim2-select" id="pr-aud" aria-label="Audience">
            ${(opts.audience_type || []).map((o) => `<option value="${esc(o.value)}" ${o.value === S.audience ? "selected" : ""}>${esc(o.label)} (${roas1(o.roas)})</option>`).join("")}
          </select>
          <select class="sim2-select" id="pr-age" aria-label="Age range">
            ${(opts.age_range || []).map((o) => `<option value="${esc(o.value)}" ${o.value === S.ageRange ? "selected" : ""}>Age ${esc(o.label)}</option>`).join("")}
          </select>
          <select class="sim2-select" id="pr-gen" aria-label="Gender">
            ${(opts.gender_target || []).map((o) => `<option value="${esc(o.value)}" ${o.value === S.gender ? "selected" : ""}>${esc(o.label)}</option>`).join("")}
          </select>
        </div>
        <div class="sim2-chart" id="pr-chart"></div>
        <div class="sim2-legend">
          <span><i></i>Proposed campaign (${G.horizon}d)</span>
          <span><i class="dash"></i>Account baseline (same budget)</span>
          <span><i class="band"></i>Likely range (p20–p80)</span>
          <span><i class="be"></i>Break-even</span>
        </div>
        <div>
          <div class="sim2-sub" style="margin-bottom:6px">Past ads behind this idea</div>
          <div class="sim2-tbl-wrap"><table class="sim2-tbl">
            <thead><tr><th>Historical ad</th><th>Audience / Age</th><th class="r">ROAS</th><th class="r">Spend</th><th class="r">Days</th></tr></thead>
            <tbody>${(p.evidence_ads || []).map((e) => `<tr>
              <td><span class="sim2-clip" title="${esc(e.ad_name)}">${esc(e.ad_name)}</span><span class="sim2-sub">${esc(e.campaign_name)}</span></td>
              <td>${esc(e.audience_type)} · ${esc(e.age_range)}</td>
              <td class="r num ${e.roas >= be ? "sim2-pos" : "sim2-neg"}">${esc(roas(e.roas))}</td>
              <td class="r num">${esc(inr(e.spend))}</td>
              <td class="r num">${e.active_days}d</td>
            </tr>`).join("")}</tbody>
          </table></div>
        </div>`;

      renderPropChartInto(box.querySelector("#pr-chart"), p, be, 275);

      const rng = box.querySelector("#pr-rng"), rngV = box.querySelector("#pr-rng-v");
      rng.oninput = () => { rngV.textContent = inr(+rng.value) + "/d"; };
      rng.onchange = () => { S.budget = +rng.value; resimulate(); };
      box.querySelector("#pr-aud").onchange = (e) => { S.audience = e.target.value; resimulate(); };
      box.querySelector("#pr-age").onchange = (e) => { S.ageRange = e.target.value; resimulate(); };
      box.querySelector("#pr-gen").onchange = (e) => { S.gender = e.target.value; resimulate(); };
      box.querySelector("#pr-launch").onclick = () => openInLaunch(buildProposalBlueprint(p));
      box.querySelector("#pr-studio").onclick = () => openInCreativeStudio({ mode: "static_sprint", title: p.title, angle: p.creative_angle || p.title });
      box.querySelector("#pr-test").onclick = () => ST.nav?.switchTab("upload", { budget: Math.round(S.budget || p.recommended_daily_budget), campaignName: p.title });
      box.querySelector("#pr-expand").onclick = () => {
        openFullscreen({
          title: `${p.title}: ${G.horizon}d forecast vs baseline`,
          subtitle: `Predicted ${roas(sm.pred_roas)} vs ${roas(sm.baseline_roas)} baseline (${pct(sm.roas_lift_pct, true)} · ${inr(sm.extra_gp, { sign: true })} extra profit)`,
          renderBody(fsBody) {
            fsBody.innerHTML = `<div class="sim2-topbar">
              <div class="sim2-controls">
                <div class="sim2-seg" id="fs-pr-cm">
                  <button type="button" data-v="time" class="${S.chartMode === "time" ? "on" : ""}">Over time</button>
                  <button type="button" data-v="budget" class="${S.chartMode === "budget" ? "on" : ""}">Across budgets</button>
                </div>
                <div class="sim2-seg" id="fs-pr-met">
                  ${[["roas", "ROAS"], ["revenue", "Revenue"], ["gp", "Gross profit"]].map(([v, l]) => `<button type="button" data-v="${v}" class="${S.metric === v ? "on" : ""}">${l}</button>`).join("")}
                </div>
                <div class="sim2-seg" id="fs-pr-hor">
                  ${HORIZON_PRESETS.map((d) => `<button type="button" data-h="${d}" class="${G.horizon === d ? "on" : ""}">${d}d</button>`).join("")}
                </div>
              </div>
              <div class="sim2-action-btns">
                <button type="button" class="sim2-btn sm" id="fs-pr-studio">Create Ads in Studio →</button>
                <button type="button" class="sim2-btn primary" id="fs-pr-launch">Stage in Launch →</button>
              </div>
            </div>
            <div class="sim2-chart fs" id="fs-pr-ch"></div>
            <div class="sim2-legend">
              <span><i></i>Proposed campaign</span>
              <span><i class="dash"></i>Account baseline (same budget)</span>
              <span><i class="band"></i>Likely range (p20–p80)</span>
              <span><i class="be"></i>Break-even</span>
            </div>`;
            const drawCh = () => renderPropChartInto(fsBody.querySelector("#fs-pr-ch"), S.activeProp || p, be, 450);
            drawCh();
            fsBody.querySelectorAll("#fs-pr-cm button").forEach((b) => { b.onclick = () => { S.chartMode = b.dataset.v; fsBody.querySelectorAll("#fs-pr-cm button").forEach((x) => x.classList.toggle("on", x === b)); drawCh(); drawDetail(); }; });
            fsBody.querySelectorAll("#fs-pr-met button").forEach((b) => { b.onclick = () => { S.metric = b.dataset.v; fsBody.querySelectorAll("#fs-pr-met button").forEach((x) => x.classList.toggle("on", x === b)); drawCh(); drawDetail(); }; });
            fsBody.querySelectorAll("#fs-pr-hor button").forEach((b) => {
              b.onclick = async () => {
                G.horizon = +b.dataset.h;
                ST.nav?.refreshGlobalBar();
                await resimulate();
                fsBody.querySelectorAll("#fs-pr-hor button").forEach((x) => x.classList.toggle("on", +x.dataset.h === G.horizon));
                drawCh();
              };
            });
            fsBody.querySelector("#fs-pr-launch").onclick = () => { if (activeFsClose) activeFsClose(); openInLaunch(buildProposalBlueprint(S.activeProp || p)); };
            fsBody.querySelector("#fs-pr-studio").onclick = () => { if (activeFsClose) activeFsClose(); openInCreativeStudio({ mode: "static_sprint", title: p.title, angle: p.creative_angle || p.title }); };
          },
        });
      };
    }

    await loadProposals();
  }

  /* ═══════════════════════════════════════════════════════════════════════════
     GROWTH LAB TAB (Stages 19–24: Cross-Channel MER, Fatigue Radar, LTV Overlay, Creative Gallery & Clone DNA)
     ═══════════════════════════════════════════════════════════════════════════ */
  async function renderGrowthLabTab(el, api, nav) {
    ensureCss();
    el.innerHTML = '<div class="sim2-card"><p class="sim2-sub">Loading Growth Lab…</p></div>';
    const [gallery, fatigue, ltv, mer0] = await Promise.all([
      api("/api/desk/sim2/gallery?limit=16").catch(() => ({ items: [] })),
      api("/api/desk/sim2/fatigue-radar").catch(() => ({ alerts: [] })),
      api("/api/desk/sim2/ltv-overlay").catch(() => ({ campaigns: [], ltv_90d_mult: 1.25 })),
      api("/api/desk/sim2/blended", { method: "POST", body: { meta_spend: 300000, google_spend: 80000, retention_spend: 20000 } }).catch(() => null),
    ]);

    const merState = { meta: 300000, google: 80000, ret: 20000, data: mer0 };

    el.innerHTML = `<div class="sim2-shell">
      <div class="sim2-card">
        <div class="sim2-card-hd">
          <div>
            <h3>Blended MER Across Channels ${info("Move monthly spend between Meta, Google and retention. See blended MER and profit, with diminishing returns.")}</h3>
          </div>
          <span class="sim2-tag vio" id="lab-mer-badge">${mer0 ? `${roas(mer0.blended_mer)} Blended MER` : "Ready"}</span>
        </div>
        <div class="sim2-kpis" id="lab-mer-kpis"></div>
        <div class="sim2-slider-row">
          <span class="sim2-sub">Meta</span><input type="range" id="lab-s-meta" min="0" max="1500000" step="25000" value="${merState.meta}"/><b class="num" id="lab-v-meta">${esc(inr(merState.meta))}</b>
          <span class="sim2-sub">Google</span><input type="range" id="lab-s-goog" min="0" max="600000" step="10000" value="${merState.google}"/><b class="num" id="lab-v-goog">${esc(inr(merState.google))}</b>
          <span class="sim2-sub">Retention</span><input type="range" id="lab-s-ret" min="0" max="200000" step="5000" value="${merState.ret}"/><b class="num" id="lab-v-ret">${esc(inr(merState.ret))}</b>
        </div>
      </div>

      <div class="sim2-split">
        <div class="sim2-card">
          <div class="sim2-card-hd">
            <div><h3>Fatigue Early Warning ${info("Live ads fading 5 to 7 days before they drop below break-even ROAS.")}</h3></div>
            <span class="sim2-tag">${(fatigue.alerts || []).length} flagged</span>
          </div>
          ${(fatigue.alerts || []).length
            ? `<div class="sim2-tbl-wrap"><table class="sim2-tbl"><thead><tr><th>Ad</th><th class="r">30d</th><th class="r">7d</th><th class="r">Decay</th><th></th></tr></thead><tbody>
                ${(fatigue.alerts || []).slice(0, 8).map((a) => `<tr>
                  <td><span class="sim2-clip" title="${esc(a.name)}">${esc(a.name)}</span><span class="sim2-sub">~${a.est_days_before_breakeven}d to floor · Freq ${a.freq_7d}</span></td>
                  <td class="r num">${esc(roas(a.roas_30d))}</td>
                  <td class="r num sim2-neg">${esc(roas(a.roas_7d))}</td>
                  <td class="r num sim2-neg">${a.decay_pct}%</td>
                  <td class="r"><button type="button" class="sim2-btn xs" data-clone-name="${esc(a.name)}" data-clone-roas="${a.roas_30d}">Clone 3 Briefs</button></td>
                </tr>`).join("")}
              </tbody></table></div>`
            : `<p class="sim2-sub">No winners fading right now.</p>`}
        </div>

        <div class="sim2-card">
          <div class="sim2-card-hd">
            <div><h3>30 / 60 / 90-Day Cohort LTV ${info("Repeat buyers can make a weak day-1 ROAS profitable. This stops early kills.")}</h3></div>
            <span class="sim2-tag vio num">90d LTV ×${esc(ltv.ltv_90d_mult || 1.25)}</span>
          </div>
          ${(ltv.campaigns || []).length
            ? `<div class="sim2-tbl-wrap"><table class="sim2-tbl"><thead><tr><th>Campaign</th><th class="r">Day-1</th><th class="r">60d LTV</th><th class="r">90d LTV</th></tr></thead><tbody>
                ${(ltv.campaigns || []).slice(0, 8).map((c) => `<tr>
                  <td><span class="sim2-clip" title="${esc(c.name)}">${esc(c.name)}</span>${c.protected_by_ltv ? '<span class="sim2-tag vio">LTV Protected</span>' : ""}</td>
                  <td class="r num">${esc(roas(c.day1_roas))}</td>
                  <td class="r num">${esc(roas(c.ltv60_roas))}</td>
                  <td class="r num sim2-pos">${esc(roas(c.ltv90_roas))}</td>
                </tr>`).join("")}
              </tbody></table></div>`
            : `<div id="lab-ltv-setup"><p class="sim2-sub">No repeat-order data yet.</p></div>`}
        </div>
      </div>

      <div class="sim2-card">
        <div class="sim2-card-hd">
          <div><h3>Creative Gallery &amp; 3s Hooks ${info("Each card shows its 3-second hook type. Clone a winner into 3 new briefs.")}</h3></div>
          <span class="sim2-tag">${(gallery.items || []).length} creatives</span>
        </div>
        <div class="sim2-creative-cards">
          ${(gallery.items || []).map((g) => `<div class="sim2-ccard">
            <div class="sim2-ccard-hd">
              ${g.thumbnail_url
                ? `<img class="sim2-ccard-thumb" loading="lazy" src="${esc(g.thumbnail_url)}" data-fb="${esc((g.format || "AD").slice(0, 3).toUpperCase())}" alt="${esc(g.name)}" onerror="var d=document.createElement('div');d.className='sim2-ccard-thumb';d.textContent=this.dataset.fb||'AD';this.replaceWith(d);"/>`
                : `<div class="sim2-ccard-thumb">${esc((g.format || "AD").slice(0, 3).toUpperCase())}</div>`}
              <div style="min-width:0;flex:1">
                <div class="sim2-clip" style="font-weight:600" title="${esc(g.name)}">${esc(g.name)}</div>
                <div class="sim2-sub">${esc(g.format)} · ${esc(g.hook_pattern)}</div>
              </div>
            </div>
            <div class="sim2-scores">
              <div><span>ROAS</span><b class="num ${g.roas >= (gallery.breakeven_roas || 2.2) ? "sim2-pos" : "sim2-neg"}">${esc(roas(g.roas))}</b></div>
              <div><span>Spend</span><b class="num">${esc(inr(g.spend))}</b></div>
              <div><span>3s Hook</span><b class="num">${g.hook_rate_3s != null ? `${Math.round(g.hook_rate_3s * 100)}%` : "Static"}</b></div>
            </div>
            <div class="sim2-ccard-acts">
              <button type="button" class="sim2-btn xs primary" data-clone-name="${esc(g.name)}" data-clone-fmt="${esc(g.format)}" data-clone-angle="${esc(g.angle)}" data-clone-roas="${g.roas}">Clone DNA → 3 Briefs</button>
              <button type="button" class="sim2-btn xs" data-test-upload="${esc(g.name)}">Test in Upload Sim</button>
            </div>
          </div>`).join("")}
        </div>
      </div>
    </div>`;

    const ltvSlot = el.querySelector("#lab-ltv-setup");
    if (ltvSlot && window.K && K.setup) K.setup.gate(ltvSlot, "shopify", { title: "No store orders yet", onDone: () => renderGrowthLabTab(el, api, nav) });

    function drawMer(d) {
      if (!d) return;
      const badge = el.querySelector("#lab-mer-badge");
      if (badge) badge.textContent = `${roas(d.blended_mer)} Blended MER`;
      const kpis = el.querySelector("#lab-mer-kpis");
      if (kpis) {
        kpis.innerHTML = `
          <div class="sim2-kpi"><span class="sim2-kpi-l">Total Monthly Spend</span><span class="sim2-kpi-v num">${esc(inr(d.total_spend))}</span></div>
          <div class="sim2-kpi"><span class="sim2-kpi-l">Predicted Revenue</span><span class="sim2-kpi-v num">${esc(inr(d.total_revenue))}</span></div>
          <div class="sim2-kpi"><span class="sim2-kpi-l">Blended MER</span><span class="sim2-kpi-v num sim2-pos">${esc(roas(d.blended_mer))}</span></div>
          <div class="sim2-kpi"><span class="sim2-kpi-l">Est. Contribution Profit</span><span class="sim2-kpi-v">${moneySpan(d.contribution_profit)}</span></div>`;
      }
    }
    drawMer(merState.data);

    let merTimer = 0;
    const recalcMer = () => {
      clearTimeout(merTimer);
      merTimer = setTimeout(async () => {
        try {
          merState.data = await api("/api/desk/sim2/blended", {
            method: "POST",
            body: { meta_spend: merState.meta, google_spend: merState.google, retention_spend: merState.ret },
          });
          drawMer(merState.data);
        } catch (e) { /* ignore */ }
      }, 120);
    };
    const bindSl = (id, vid, key) => {
      const inp = el.querySelector(id), lbl = el.querySelector(vid);
      if (!inp) return;
      inp.oninput = () => { merState[key] = +inp.value; if (lbl) lbl.textContent = inr(merState[key]); recalcMer(); };
    };
    bindSl("#lab-s-meta", "#lab-v-meta", "meta");
    bindSl("#lab-s-goog", "#lab-v-goog", "google");
    bindSl("#lab-s-ret", "#lab-v-ret", "ret");

    el.querySelectorAll("[data-clone-name]").forEach((btn) => {
      btn.onclick = async () => {
        try {
          const res = await api("/api/desk/sim2/clone-dna", {
            method: "POST",
            body: { name: btn.dataset.cloneName, format: btn.dataset.cloneFmt || "Video", angle: btn.dataset.cloneAngle || "Winning DNA", roas: parseFloat(btn.dataset.cloneRoas) || 3.5 },
          });
          if (window.UI && UI.modal) {
            UI.modal({
              title: `Cloned Winning DNA · ${res.source}`,
              body(b) {
                b.innerHTML = (res.briefs || []).map((br) => `<div style="padding:10px 12px;margin-bottom:8px;border:1px solid var(--line);border-radius:8px;background:var(--bg)">
                  <div style="font-weight:600;font-size:13px">${esc(br.title)}</div>
                  <div style="font-size:11.5px;color:var(--muted);margin:3px 0">${esc(br.format)} · ${esc(br.angle)} · CTA: ${esc(br.cta)}</div>
                  ${br.hypothesis ? `<div style="font-size:12px">Why it may work ${info(br.hypothesis)}</div>` : ""}
                </div>`).join("");
              },
              actions: [
                { label: "Close", kind: "line" },
                { label: "Open Upload Simulator →", kind: "primary", onClick: () => nav?.switchTab("upload", { campaignName: res.source + " Remix" }) },
              ],
            });
          }
        } catch (e) { if (window.UI?.toast) UI.toast(e.message, "err"); }
      };
    });
    el.querySelectorAll("[data-test-upload]").forEach((btn) => {
      btn.onclick = () => nav?.switchTab("upload", { campaignName: btn.dataset.testUpload });
    });
  }

  window.SIM2 = {
    ensureCss,
    mountGlobalDateBar,
    openFullscreen,
    renderVectorTab,
    renderLiveTab,
    renderUploadTab,
    renderProposedTab,
    renderGrowthLabTab,
    resetCache() {
      ST.space.data = null; ST.space.selectedId = null;
      ST.live.overview = null; ST.live.selected = null; ST.live.forecast = null;
      ST.upload.result = null; ST.proposed.data = null; ST.proposed.selectedId = null;
    },
  };
  if (document.body) watchHelp(); else addEventListener("DOMContentLoaded", watchHelp);
})();
