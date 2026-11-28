/* Settings, Models: which model does each of the agent's jobs, and through which connection (core/models.py).
   Connections: Claude (your Claude plan, or a Claude API key), OpenAI, Google Gemini, DeepSeek, and any other
   OpenAI-compatible service by base URL. Each shows whether its key is set in the brand's .env (never the value) and,
   for the others, a Load models button that asks the provider which models the key can use (a free call).
   Jobs: one row each, with provider, connection (Claude only) and model, and a Save (owner).
   window.ModelsPanel(api) returns the panel; settings.js puts it in its Models card.
   Reads GET /api/models. Writes POST /api/models/set (owner) and /api/models/load (editor). */
(() => {
  "use strict";
  const { h } = window.UI;
  const toast = (m, k, o) => window.UI.toast(m, k, o);

  function ModelsPanel(api) {
    const wrap = h("div", { class: "mdl-wrap" }, h("p", { class: "mdl-small" }, "Loading models…"));
    let D = null;
    const load = async () => {
      try { D = await api("/api/models"); draw(); }
      catch (e) { wrap.replaceChildren(h("p", { class: "mdl-small" }, "Could not load the model settings: " + e.message)); }
    };

    function provTile(id, p) {
      const isClaude = id === "anthropic";
      const ready = isClaude || (p.key_set && (p.base_set !== false));
      const n = (p.models || []).length;
      const btn = !isClaude ? h("button", { type: "button", class: "btn line sm", disabled: !ready || null,
        title: ready ? "Ask " + p.label + " which models your key can use (free)" : "Add the key to .env first" },
        n ? "Reload models" : "Load models") : null;
      if (btn && ready) btn.addEventListener("click", async () => {
        btn.disabled = true; btn.textContent = "Loading…";
        try { const r = await api("/api/models/load", { method: "POST", body: { provider: id } });
          toast(`${p.label}: ${r.models.length} models your key can use.`, "ok"); await load(); }
        catch (e) { toast(e.message, "err", { ms: 7000 }); btn.disabled = false; btn.textContent = n ? "Reload models" : "Load models"; }
      });
      const keys = [...p.keys, ...(p.base_key ? [p.base_key] : [])];
      return h("article", { class: ["mdl-p", ready && "ok"] },
        h("header", { class: "mdl-ph" }, h("i", { class: ["mdl-dot", ready && "on"], "aria-hidden": "true" }), h("b", null, p.label)),
        isClaude ? h("p", { class: "mdl-small" }, "Your Claude plan: always on, through Claude Code on this computer.") : null,
        h("ul", { class: "mdl-kl" }, keys.map((k, i) => {
          const set = k === p.base_key ? p.base_set : (i === 0 || !p.key_set ? p.key_set : null);
          return set === null ? null : h("li", null, h("code", null, k), h("span", { class: ["mdl-set", set && "on"] }, set ? "set" : "not set"));
        })),
        !isClaude ? h("p", { class: "mdl-small" }, n ? `${n} models · checked ${String(p.models_at || "").replace("T", " ")}` : (p.hint || "Add the key to the brand's .env, then load its models.")) : null,
        btn ? h("div", { class: "mdl-act" }, btn) : null);
    }

    function jobRow(id, t) {
      const cur = t.current;
      const provs = D.providers;
      const pSel = h("select", { class: "field sm mdl-sel", "aria-label": t.label + ": provider", disabled: t.claude_only || null },
        Object.entries(provs).map(([k, p]) => h("option", { value: k, selected: k === cur.provider || null }, p.label)));
      const cSel = h("select", { class: "field sm mdl-sel", "aria-label": t.label + ": connection", disabled: t.claude_only || null },
        h("option", { value: "plan", selected: cur.connection === "plan" || null }, "Your Claude plan"),
        h("option", { value: "api", selected: cur.connection === "api" || null }, "Claude API key"));
      const OTHER = "__other";
      const mSel = h("select", { class: "field sm mdl-sel mdl-msel", "aria-label": t.label + ": model" });
      const mIn = h("input", { class: "field sm mdl-in num", type: "text", value: cur.model || "", maxlength: "120",
        "aria-label": t.label + ": model name", autocomplete: "off", spellcheck: "false" });
      const model = () => (mSel.value && mSel.value !== OTHER ? mSel.value : mIn.value.trim());
      const note = h("p", { class: "mdl-note" });
      const save = h("button", { type: "button", class: "btn primary sm", "data-role": "owner" }, "Save");
      const fill = () => {
        const pv = pSel.value, p = provs[pv];
        cSel.hidden = pv !== "anthropic";
        const ms = p.models || [];
        const want = model();
        mSel.replaceChildren(...ms.map((m) => h("option", { value: m.id, selected: m.id === want || null }, m.label && m.label !== m.id ? `${m.label}` : m.id)),
          h("option", { value: OTHER, selected: !ms.some((m) => m.id === want) || null }, ms.length ? "Type another model…" : "Type a model name…"));
        mSel.hidden = !ms.length;
        mIn.hidden = mSel.value !== OTHER;
        mIn.placeholder = pv === "anthropic" ? "claude-…" : (ms.length ? "model name" : "Load the models, or type a name");
        const claudeNote = pv === "anthropic" ? (ms.find((m) => m.id === model()) || {}).note : "";
        const conn = pv === "anthropic" ? cSel.value : "api";
        const bill = conn === "plan" ? "Uses your Claude plan's limits, no bill per call." : `Billed by ${p.label.replace(/ \(.*\)$/, "")} per call, on your key. Traces shows the tokens used.`;
        const needKey = conn === "api" && !p.key_set ? ` Add ${p.keys[0]} to .env first.` : "";
        note.textContent = [t.claude_only ? t.why_locked : (pv !== "anthropic" || conn === "api") && t.other ? t.other : "", claudeNote ? claudeNote[0].toUpperCase() + claudeNote.slice(1) + "." : "", bill + needKey].filter(Boolean).join(" ");
      };
      pSel.addEventListener("change", () => {
        const ms = provs[pSel.value].models || [];
        const m = pSel.value === cur.provider ? cur.model : (pSel.value === "anthropic" ? t.default : (ms[0] ? ms[0].id : ""));
        mIn.value = m; mSel.value = "";
        mSel.replaceChildren(h("option", { value: m, selected: true }, m));
        fill();
      });
      mSel.addEventListener("change", () => { if (mSel.value === OTHER) { mIn.value = ""; fill(); mIn.focus(); } else { mIn.value = mSel.value; fill(); } });
      cSel.addEventListener("change", fill);
      mIn.addEventListener("input", fill);
      save.addEventListener("click", async () => {
        const body = { task: id, provider: pSel.value, model: model(), connection: pSel.value === "anthropic" ? cSel.value : "api" };
        if (!body.model) { toast("Pick or type a model first.", "warn"); mIn.focus(); return; }
        save.disabled = true;
        try { const r = await api("/api/models/set", { method: "POST", body });
          t.current = r.current; Object.assign(cur, r.current);
          toast(`${t.label}: ${provs[r.current.provider].label}, ${r.current.model}.`, "ok"); }
        catch (e) { toast(e.message, "err", { ms: 7000 }); }
        finally { save.disabled = false; }
      });
      fill();
      return h("div", { class: "mdl-row", role: "row" },
        h("div", { class: "mdl-job", role: "cell" }, h("b", null, t.label), h("span", { class: "mdl-small" }, t.what)),
        h("div", { class: "mdl-pick", role: "cell" }, pSel, cSel, mSel, mIn, save),
        h("div", { class: "mdl-why", role: "cell" }, note));
    }

    function draw() {
      wrap.replaceChildren(
        h("div", { class: "mdl-grid" }, Object.entries(D.providers).map(([k, p]) => provTile(k, p))),
        h("div", { class: "mdl-rows", role: "table", "aria-label": "Model for each job" }, Object.entries(D.tasks).map(([k, t]) => jobRow(k, t))),
        h("p", { class: "mdl-small" }, "Keys go in the brand's .env file, one per line (for example ", h("code", null, "OPENAI_API_KEY=..."),
          "). The console only checks whether each one is set; it never shows it. Choices are saved in ", h("code", null, D.file), "."));
    }
    load();
    return wrap;
  }
  window.ModelsPanel = ModelsPanel;
})();
