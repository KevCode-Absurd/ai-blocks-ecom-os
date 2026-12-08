// Calls (agency CRM, PRD-11): every recorded sales call with its score, filters by rep, stage and outcome, the booked
// calls, and where calls come from (Zoom, Google Meet, Fireflies, recorder webhooks, a file upload, or audio when
// faster-whisper is installed). #crm-calls/<id> opens one call (screens/crm_call.js).
// A rep sees only their own calls; the owner, agent guides and managers see all (the server decides, crm_routes._scope).
// Pulls are read only and refused until the owner confirms recording consent. Nothing is sent to a prospect from here.
// GET /api/desk/crm/calls | leads; POST transcript/upload | calls/pull | calls/consent | call/update | demo.
// Agency installs only. Styles: screens/crm.css.
(function () {
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4.5h3.2l1.6 4-2 1.3a10 10 0 0 0 6.4 6.4l1.3-2 4 1.6V19a1.5 1.5 0 0 1-1.6 1.5A15.5 15.5 0 0 1 3.5 6.1 1.5 1.5 0 0 1 5 4.5Z"/></svg>';
  const FKEY = "crm-calls-f";
  const TEXT_EXT = /\.(vtt|srt|txt|md|json|csv)$/i;
  const AUDIO_EXT = /\.(mp3|m4a|wav|webm|mp4|ogg|aac|flac)$/i;

  async function render(el, ctx) {
    const K = window.K, C = window.CRMUI;
    el.classList.add("crm");
    if (!C.isAgency(ctx)) { C.notAgency(el); return; }
    K.skeleton(el, "dashboard");
    try { await C.meta(); } catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load calls", hint: e.message }); return; }
    if (ctx.params && ctx.params[0]) {
      if (!window.CRMCALL) { K.emptyState(el, { art: "inbox", title: "The call page did not load", hint: "Reload the console." }); return; }
      return window.CRMCALL.page(el, ctx, decodeURIComponent(ctx.params[0]));
    }
    return listPage(el, ctx);
  }

  /** A score as a chip: ink, the accent from 70 up, faint under 50. Never green or red (those are for money). */
  function scoreChip(v) {
    const h = UI.h;
    if (v === null || v === undefined) return h("span", { class: "crm-score none" }, "Not scored");
    const n = Math.round(+v);
    return h("span", { class: ["crm-score", n >= 70 ? "hi" : n < 50 ? "lo" : "mid"], title: `${n} out of 100` }, h("b", { class: "num" }, String(n)));
  }
  const mins = (s) => (s ? `${Math.max(1, Math.round(+s / 60))} min` : "");
  const OUTCOME = (st) => (st === "won" ? "won" : st === "lost" ? "lost" : "open");

  async function listPage(el, ctx) {
    const h = UI.h, K = window.K, C = window.CRMUI, M = C.META;
    let D, leads;
    try { [D, leads] = await Promise.all([C.get("calls"), C.get("leads")]); }
    catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load calls", hint: e.message }); return; }
    const reload = () => listPage(el, ctx);
    const owner = D.scope.role === "owner";
    const saved = (() => { try { return JSON.parse(UI.store.get(FKEY) || "{}"); } catch (e) { return {}; } })();
    const f = { q: "", rep: saved.rep || "", stage: saved.stage || "", outcome: saved.outcome || "", rubric: saved.rubric || "" };
    const keep = () => UI.store.set(FKEY, JSON.stringify({ rep: f.rep, stage: f.stage, outcome: f.outcome, rubric: f.rubric }));

    const tx = D.transcripts;
    const scored = tx.filter((t) => t.review_score !== null && t.review_score !== undefined);
    const avg = scored.length ? scored.reduce((a, t) => a + +t.review_score, 0) / scored.length : null;
    const month = C.todayIso().slice(0, 7);
    const thisMonth = tx.filter((t) => String(t.started_at || t.created_at || "").startsWith(month)).length;
    const now = new Date().toISOString().slice(0, 10);
    const upcoming = D.calls.filter((c) => c.status === "booked" && (c.starts_at || "") >= now).reverse();

    // ---- header
    const upBtn = h("button", { class: "btn primary sm", type: "button", onclick: () => upload(D, leads, reload) }, "Upload a call");
    const srcBtn = h("button", { class: "btn line sm", type: "button", onclick: () => sourcesDrawer(D, owner, reload) }, "Sources");
    const head = K.takeaway({
      status: D.scope.all ? `${tx.length} calls` : `Your calls: ${tx.length}`,
      numbers: [
        { id: "cl-n", label: "Calls this month", value: String(thisMonth), sub: `${tx.length} in all` },
        { id: "cl-avg", label: "Average score", value: avg === null ? "-" : String(Math.round(avg)), sub: "out of 100", help: "Each call is scored against its rubric (Learning > Rubrics). Every score needs a quote from the call." },
        { id: "cl-ai", label: "Read by Claude", value: String(scored.filter((t) => t.review_method === "claude").length), sub: "the rest by rules" },
        { id: "cl-up", label: "Booked", value: String(upcoming.length), sub: upcoming[0] ? "next " + C.when(upcoming[0].starts_at) : "none ahead" },
      ],
      tools: [srcBtn, upBtn],
    });

    const notes = h("div", { class: "crm-banners" });
    if (!D.consent) notes.append(h("p", { class: "crm-warn", role: "note" }, h("b", null, "Recording is not confirmed. "),
      "Pulls from Zoom, Google Meet and Fireflies, and recorder webhooks, stay off until the owner confirms everyone on a call is told it is recorded. ",
      h("button", { class: "btn text sm", type: "button", onclick: () => sourcesDrawer(D, owner, reload) }, "Open sources")));
    if (D.demo) notes.append(h("p", { class: "crm-note", role: "note" }, h("b", null, "Demo data is on. "),
      "The reps, leads and calls marked demo are made up, to try the screens. ",
      owner ? h("button", { class: "btn text sm", type: "button", onclick: () => demo("clear", reload) }, "Clear demo data") : null));
    if (!D.scope.all) notes.append(h("p", { class: "crm-note", role: "note" },
      D.scope.rep ? `You see your own calls, ${D.scope.rep}. Managers and the owner see the whole team.` : "Your calls show here once the owner adds your email to a rep in CRM settings."));

    // ---- filters
    const reps = [...new Set([...D.reps.map((r) => r.name), ...tx.map((t) => t.rep).filter(Boolean)])].sort();
    const search = h("input", { class: "field crm-search", type: "search", placeholder: "Search brand or call", "aria-label": "Search calls", autocomplete: "off" });
    const repSel = h("select", { class: "field", "aria-label": "Rep", hidden: !D.scope.all || null }, h("option", { value: "" }, "Every rep"), reps.map((r) => h("option", { value: r, selected: r === f.rep || null }, r)));
    const stageSel = h("select", { class: "field", "aria-label": "Stage" }, h("option", { value: "" }, "All stages"), M.stages.map((s) => h("option", { value: s.id, selected: s.id === f.stage || null }, s.label)));
    const rubSel = h("select", { class: "field", "aria-label": "Call type" }, h("option", { value: "" }, "Every call type"), (D.rubrics || []).map((r) => h("option", { value: r.id, selected: r.id === f.rubric || null }, r.title)));
    const outSeg = K.seg([{ value: "", label: "All" }, { value: "open", label: "Open" }, { value: "won", label: "Won" }, { value: "lost", label: "Lost" }], f.outcome,
      (v) => { f.outcome = v; keep(); draw(); }, { small: true, label: "Outcome" });
    let tmr = null;
    search.addEventListener("input", () => { clearTimeout(tmr); tmr = setTimeout(() => { f.q = search.value.trim().toLowerCase(); draw(); }, 150); });
    for (const [s, k] of [[repSel, "rep"], [stageSel, "stage"], [rubSel, "rubric"]]) s.addEventListener("change", () => { f[k] = s.value; keep(); draw(); });
    const count = h("span", { class: "muted crm-small num" });

    const tableBox = h("div", { class: "crm-tablewrap" });
    function rows() {
      return tx.filter((t) => (!f.rep || t.rep === f.rep) && (!f.stage || t.lead_stage === f.stage) && (!f.outcome || OUTCOME(t.lead_stage) === f.outcome)
        && (!f.rubric || t.review_rubric === f.rubric)
        && (!f.q || `${t.brand_name} ${t.title} ${t.rep || ""}`.toLowerCase().includes(f.q)));
    }
    function draw() {
      const list = rows();
      count.textContent = `${list.length} of ${tx.length}`;
      if (!tx.length) {
        K.emptyState(tableBox, { art: "inbox", title: "No calls yet",
          hint: "Upload a transcript, connect a source, or add demo data to see how scoring and coaching work.",
          action: owner ? { label: "Add demo data", onClick: () => demo("seed", reload) } : { label: "Upload a call", onClick: () => upload(D, leads, reload) } });
        return;
      }
      if (!list.length) { tableBox.replaceChildren(h("p", { class: "muted crm-small crm-pad" }, "No calls match these filters.")); return; }
      tableBox.replaceChildren(h("table", { class: "t crm-t crm-calls-t" },
        h("thead", null, h("tr", null, ["When", "Call", "Lead", "Rep", "Length", "Score"].map((x, i) => h("th", { class: i >= 4 ? "n" : null }, x)))),
        h("tbody", null, list.map((t) => {
          const href = "#crm-calls/" + encodeURIComponent(t.id);
          return h("tr", { class: "crm-click", tabindex: "0", onclick: (e) => { if (!e.target.closest("a")) location.hash = href; },
            onkeydown: (e) => { if (e.key === "Enter") location.hash = href; } },
            h("td", { class: "num" }, C.day(t.started_at || t.created_at)),
            h("td", null, h("a", { class: "crm-lead-a", href }, t.title || "Call"), h("small", { class: "muted crm-block" }, srcLabel(t.source), t.demo ? " · demo" : "")),
            h("td", null, C.leadLink(t.lead_id, t.brand_name), " ", C.stageChip(t.lead_stage)),
            h("td", null, t.rep || h("span", { class: "muted" }, "Not set")),
            h("td", { class: "n num" }, mins(t.duration_s) || "-"),
            h("td", { class: "n" }, scoreChip(t.review_score)));
        }))));
    }

    const callRow = (c) => {
      const s = C.sel([{ id: "booked", label: "Booked" }, { id: "done", label: "Done" }, { id: "no_show", label: "No-show" }, { id: "canceled", label: "Canceled" }], c.status, { "aria-label": "Call status" });
      s.addEventListener("change", async () => { try { await C.post("call/update", { id: c.id, status: s.value }); UI.toast("Call updated."); reload(); } catch (e) { UI.toast(e.message, "err"); s.value = c.status; } });
      return h("li", { class: "crm-li" }, h("span", { class: "crm-due num" }, C.when(c.starts_at)),
        h("span", { class: "crm-li-main" }, C.leadLink(c.lead_id, c.brand_name), h("small", { class: "muted" }, [c.title, c.contact_name, c.owner].filter(Boolean).join(" · "))), s);
    };

    el.replaceChildren(head, notes,
      h("div", { class: "crm-bar-top" }, h("div", { class: "crm-row wrap" }, search, repSel, stageSel, rubSel, outSeg.el, count)));
    draw();
    K.layout(el, "crm-calls", [
      K.card({ id: "tx", title: "Recorded calls", span: 12, help: "Click a call to see its lines, the score for each part of the rubric with the quote behind it, what went well and what to do next.", body: tableBox }),
      K.card({ id: "up", title: "Booked calls", sub: String(upcoming.length), span: 12, body: upcoming.length ? h("ol", { class: "crm-list" }, upcoming.slice(0, 30).map(callRow)) : h("p", { class: "muted crm-small" }, "No calls booked. Bring in Calendly or Google Calendar on Pipeline.") }),
    ]);
  }

  const SRC = { zoom: "Zoom", google_meet: "Google Meet", fireflies: "Fireflies", fathom: "Fathom", tldv: "tl;dv", otter: "Otter", readai: "Read.ai", upload: "Upload", audio: "Audio", demo: "Demo", manual: "Typed in" };
  const srcLabel = (s) => SRC[s] || s || "Upload";

  async function demo(action, reload) {
    const C = window.CRMUI;
    if (action === "clear" && !window.confirm("Take out every lead, call and rep marked demo? Your real rows stay.")) return;
    try {
      const r = await C.post("demo", { action });
      UI.toast(action === "seed" ? (r.already ? "Demo data is already in." : `Added ${r.leads} demo leads and ${r.calls} calls.`) : `Took out ${r.leads} demo leads and ${r.transcripts} calls.`);
      await C.meta(true);
      reload();
    } catch (e) { UI.toast(e.message, "err"); }
  }

  /** Read a file for upload: text as text, anything else (DOCX, audio) as base64. */
  function readFile(file) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onerror = () => reject(new Error("Could not read that file."));
      if (TEXT_EXT.test(file.name)) {
        r.onload = () => {
          const b = new Uint8Array(r.result);
          const enc = b[0] === 0xff && b[1] === 0xfe ? "utf-16le" : b[0] === 0xfe && b[1] === 0xff ? "utf-16be" : "utf-8";
          resolve({ content: new TextDecoder(enc).decode(r.result) });
        };
        r.readAsArrayBuffer(file);
      } else {
        r.onload = () => resolve({ data_b64: String(r.result).split(",")[1] || "" });
        r.readAsDataURL(file);
      }
    });
  }

  function upload(D, leads, reload) {
    const h = UI.h, C = window.CRMUI;
    UI.modal({
      title: "Upload a call",
      body: (b) => {
        b.classList.add("crm-form");
        const file = h("input", { type: "file", accept: ".vtt,.srt,.txt,.docx,.json,.md,.mp3,.m4a,.wav,.webm,.mp4,.ogg", "aria-label": "Transcript or recording" });
        const paste = h("textarea", { class: "field", rows: 6, placeholder: "Or paste the transcript here", "aria-label": "Transcript text" });
        const lead = C.sel([{ id: "", label: "Match it for me (attendee email, then call time)" },
          ...leads.leads.map((l) => ({ id: l.id, label: l.brand_name + (l.contact_name ? ` (${l.contact_name})` : "") }))], "", { "aria-label": "Lead" });
        const rep = C.sel([{ id: "", label: "Work it out from the speakers" }, ...D.reps.map((r) => ({ id: r.name, label: r.name }))], D.scope.all ? "" : (D.scope.rep || ""), { "aria-label": "Rep", disabled: !D.scope.all || null });
        const title = h("input", { class: "field", placeholder: "Discovery call", "aria-label": "Title", autocomplete: "off" });
        const audioNote = h("p", { class: "crm-note", hidden: true },
          D.sources.audio ? "Audio is turned into text on this computer with faster-whisper. A long call can take a few minutes." :
            "Audio needs faster-whisper on this computer: run  .venv/Scripts/python -m pip install faster-whisper  then try again. Or upload the transcript your recorder makes.");
        file.addEventListener("change", () => {
          const fl = file.files && file.files[0];
          audioNote.hidden = !(fl && AUDIO_EXT.test(fl.name));
          if (fl && !title.value) title.value = fl.name.replace(/\.[^.]+$/, "");
        });
        b.append(C.field("File", file, "VTT, SRT, TXT, DOCX, or a JSON export from Fathom, tl;dv, Otter, Read.ai or Fireflies"), audioNote, paste,
          h("div", { class: "crm-grid2" }, C.field("Lead", lead), C.field("Rep", rep)), C.field("Title", title),
          h("p", { class: "muted crm-small" }, "The file stays in this agency's folder on this computer. It is scored with the rules at once; open the call to score it with Claude."));
        b._get = async () => {
          const fl = file.files && file.files[0];
          let v = {};
          if (fl) {
            if (fl.size > 40e6) throw new Error("That file is over 40 MB.");
            v = await readFile(fl);
            v.filename = fl.name;
          } else if (paste.value.trim()) v = { content: paste.value, filename: "pasted.txt" };
          else throw new Error("Choose a file or paste a transcript.");
          return { ...v, lead_id: lead.value, rep: rep.value, title: title.value.trim() };
        };
      },
      actions: [{ label: "Cancel", kind: "text" }, { label: "Upload", kind: "primary", onClick: async ({ el: b }) => {
        let v;
        try { v = await b._get(); } catch (e) { UI.toast(e.message, "warn"); return false; }
        const r = await C.post("transcript/upload", v);
        if (!r.ok) { UI.toast("No lead matched. Pick the lead and upload again.", "warn"); return false; }
        UI.toast(r.new ? `Saved and scored${r.matched_by && r.matched_by !== "given" ? ` (matched by ${r.matched_by})` : ""}.` : "That call is already here.");
        location.hash = "#crm-calls/" + encodeURIComponent(r.transcript);
      } }],
    });
  }

  /** Where calls come from, the consent switch and what each source needs. Keys are named, never shown. */
  function sourcesDrawer(D, owner, reload) {
    const h = UI.h, C = window.CRMUI, M = C.META || {};
    const pub = (M.settings && M.settings.public_url) || "<public address>";
    UI.drawer({
      title: "Where calls come from", sub: "Read only. Transcripts stay in this agency's folder on this computer.", width: "min(560px, 100vw)",
      body: (el) => {
        el.classList.add("crm-form", "crm-src");
        const consent = h("div", { class: D.consent ? "crm-note" : "crm-warn", role: "note" },
          h("b", null, D.consent ? "Recording consent confirmed. " : "Before you connect a recorder: "),
          "Tell everyone on a call that it is recorded and why, at the start, every time. Many places require it by law. Clients and prospects can ask you to delete a recording. ",
          owner ? h("button", { class: "btn line sm", type: "button", onclick: () => consentModal(!D.consent) }, D.consent ? "Turn recording off" : "I confirm") : h("span", { class: "muted" }, "Only the owner can confirm this."));
        const pull = (src, label) => {
          const ok = D.sources[src];
          const b = h("button", { class: "btn line sm", type: "button", disabled: !ok || !D.consent || null,
            title: !ok ? "Add the keys to agency/.env first" : !D.consent ? "Confirm recording consent first" : `Bring in the last 14 days from ${label}` }, "Pull last 14 days");
          b.addEventListener("click", async () => {
            b.disabled = true; b.textContent = "Pulling...";
            try {
              const r = await C.post("calls/pull", { source: src, days: 14 });
              UI.toast(`${label}: ${r.found} found, ${r.added} new, ${r.already} already here${r.unmatched.length ? `, ${r.unmatched.length} with no matching lead` : ""}.`);
              reload();
            } catch (e) { UI.toast(e.message, "err"); }
            finally { b.disabled = false; b.textContent = "Pull last 14 days"; }
          });
          return b;
        };
        const row = (label, on, hint, tools) => h("li", { class: "crm-src-li" },
          h("div", { class: "crm-row" }, h("b", null, label), h("span", { class: "grow" }), on === null ? null : on ? K().chip("Ready", "line") : K().chip("Not set", "neutral"), tools || null),
          h("p", { class: "muted crm-small" }, hint));
        const hook = (s) => `${pub}/p/hook/calls/${s}/<CALLS_WEBHOOK_SECRET>`;
        el.append(consent,
          h("h3", { class: "crm-h3" }, "Pull (read only, keys in agency/.env)"),
          h("ul", { class: "crm-src-list" },
            row("Zoom", D.sources.zoom, "A Server-to-Server OAuth app (Zoom Marketplace) with the cloud recording read scopes. Turn on cloud recording and the audio transcript. Keys: ZOOM_ACCOUNT_ID, ZOOM_CLIENT_ID, ZOOM_CLIENT_SECRET.", pull("zoom", "Zoom")),
            row("Google Meet", D.sources.google_meet, "Turn on transcripts in Meet. On Google Workspace the Meet API gives each line with its speaker; otherwise the Transcript Docs Meet saves in Drive are read. Keys: GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN (read-only scopes).", pull("google_meet", "Google Meet")),
            row("Fireflies", D.sources.fireflies, "Fireflies > Integrations > Fireflies API. Key: FIREFLIES_API_KEY.", pull("fireflies", "Fireflies"))),
          h("h3", { class: "crm-h3" }, "Recorders that send calls (webhook) or export a file"),
          h("ul", { class: "crm-src-list" },
            ...[["fathom", "Fathom"], ["tldv", "tl;dv"], ["otter", "Otter"], ["readai", "Read.ai"]].map(([s, lab]) =>
              row(lab, D.sources.webhook, `Point its webhook (or a Zapier step) at ${hook(s)}. Or export the transcript and upload it here.`))),
          h("p", { class: "muted crm-small" }, "Put a long random value in CALLS_WEBHOOK_SECRET in agency/.env. The console never shows it."),
          h("h3", { class: "crm-h3" }, "Upload"),
          h("ul", { class: "crm-src-list" },
            row("Transcript file", null, "VTT, SRT, TXT, DOCX, or a JSON export. Use Upload a call."),
            row("Audio file", D.sources.audio, D.sources.audio ? "Turned into text on this computer with faster-whisper. Nothing leaves the machine." : "Optional: install faster-whisper (.venv/Scripts/python -m pip install faster-whisper) to upload MP3, M4A or WAV."),
            row("Wispr Flow", null, "Wispr Flow is a dictation tool: it types what you say. It does not record calls, so it cannot be a source here.")));
      },
    });
    function consentModal(on) {
      UI.modal({ title: on ? "Confirm recording consent" : "Turn recording off",
        body: (b) => b.append(h("p", null, on ? "You confirm your team tells everyone on a sales call that it is recorded, before recording starts, and deletes a recording when asked. Pulls and recorder webhooks turn on." :
          "Pulls and recorder webhooks stop. Calls already here stay until you delete them.")),
        actions: [{ label: "Cancel", kind: "text" }, { label: on ? "I confirm" : "Turn off", kind: "primary", onClick: async () => {
          await C.post("calls/consent", { on }); UI.toast(on ? "Recording consent confirmed." : "Recording is off."); reload();
        } }] });
    }
  }
  const K = () => window.K;

  window.CRMCALLS = { scoreChip, srcLabel, mins };
  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "crm-calls", label: "Calls", icon: ICON, render, keywords: "crm sales calls transcripts score rubric zoom meet fireflies fathom otter coaching agency",
    when: (s) => !!(s.brand && s.brand.install === "agency"),
    about: "Every recorded sales call with its score. Open one to see each line, the quote behind each score and what to do next." });
})();
