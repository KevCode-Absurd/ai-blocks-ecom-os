// Pipeline (agency CRM, PRD-11): every lead as a board (drag a card to move its stage), a table (click a header to sort)
// or a calendar (next steps and calls by day), with quick filters, owner and search. #crm-pipeline/lead/<id> opens one
// lead: details, next step, timeline with notes and tasks, calls and transcripts, proposals and contracts, access, tags
// and the change log. On the board a click opens a side panel (the lead at a glance, its next step, last touches and
// call scores); Ctrl or Cmd click, or Open, goes to the full lead. My leads shows the leads you own. Keys: / searches,
// n adds a lead.
// GET /api/desk/crm/leads | lead?id | log?id; POST lead/* | activity/done | call/* | transcript/* | doc/* | onboarding/*.
// Agency installs only. Styles: screens/crm.css.
(function () {
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="4.5" width="4.5" height="15" rx="1.2"/><rect x="9.75" y="4.5" width="4.5" height="10" rx="1.2"/><rect x="16" y="4.5" width="4.5" height="6.5" rx="1.2"/></svg>';
  const VIEW_KEY = "crm-view", QUICK_KEY = "crm-quick", STAGE_KEY = "crm-stage";

  async function render(el, ctx) {
    const h = UI.h, K = window.K, C = window.CRMUI;
    el.classList.add("crm");
    if (!C.isAgency(ctx)) { C.notAgency(el); return; }
    K.skeleton(el, "dashboard");
    try { await C.meta(); } catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load the CRM", hint: e.message }); return; }
    if (ctx.params && ctx.params[0] === "lead" && ctx.params[1]) return leadPage(el, ctx, decodeURIComponent(ctx.params[1]));
    return listPage(el, ctx);
  }

  /* ================================================================== the list: board, table, calendar */
  async function listPage(el, ctx) {
    const h = UI.h, K = window.K, C = window.CRMUI, M = C.META;
    const st = { view: UI.store.get(VIEW_KEY) || "board", quick: UI.store.get(QUICK_KEY) || "", stage: UI.store.get(STAGE_KEY) || "",
      q: "", owner: "", sort: "updated_at", dir: -1, month: C.todayIso().slice(0, 7) };
    UI.store.set(STAGE_KEY, "");   // a stage picked on Sales today applies once
    let data = { leads: [], calls: [], total: 0 };
    const body = h("div", { class: "crm-view" });
    const count = h("span", { class: "muted crm-small num" });

    async function load() {
      try {
        data = await C.get("leads", { q: st.q, quick: st.quick, owner: st.owner, stage: st.view === "board" ? "" : st.stage });
        draw();
      } catch (e) { K.emptyState(body, { art: "inbox", title: "Could not load leads", hint: e.message }); }
    }

    const search = h("input", { class: "field crm-search", type: "search", placeholder: "Search brand, person, email, tag", "aria-label": "Search leads", autocomplete: "off" });
    let tmr = null;
    search.addEventListener("input", () => { clearTimeout(tmr); tmr = setTimeout(() => { st.q = search.value.trim(); load(); }, 220); });
    const team = [...new Set([...((M.settings && M.settings.team) || []), ...(M.reps || []).map((r) => r.name)])];
    const owner = h("select", { class: "field", "aria-label": "Owner" }, h("option", { value: "" }, "Everyone"), team.map((t) => h("option", { value: t }, t)));
    owner.addEventListener("change", () => { st.owner = owner.value; mine.setAttribute("aria-pressed", String(!!me && st.owner === me)); load(); });
    const me = M.scope && M.scope.rep;
    const mine = h("button", { type: "button", class: "crm-qf", "aria-pressed": "false", hidden: !me || null, title: "Only the leads you own" }, "My leads");
    mine.addEventListener("click", () => { st.owner = st.owner === me ? "" : me; owner.value = st.owner; mine.setAttribute("aria-pressed", String(st.owner === me)); load(); });
    const addLead = async () => { const l = await C.leadForm(); if (l) location.hash = C.leadHref(l.id); };
    const onKey = (e) => {
      if (!el.isConnected) { removeEventListener("keydown", onKey); return; }
      if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector(".modal, .drawer")) return;
      if (e.target.closest && e.target.closest("input, textarea, select, [contenteditable]")) return;
      if (e.key === "/") { e.preventDefault(); search.focus(); }
      else if (e.key === "n") { e.preventDefault(); addLead(); }
    };
    addEventListener("keydown", onKey);
    addEventListener("hashchange", () => removeEventListener("keydown", onKey), { once: true });
    const stageSel = h("select", { class: "field", "aria-label": "Stage" }, h("option", { value: "" }, "All stages"), M.stages.map((s) => h("option", { value: s.id, selected: s.id === st.stage || null }, s.label)));
    stageSel.addEventListener("change", () => { st.stage = stageSel.value; load(); });
    const viewSeg = K.seg([{ value: "board", label: "Board" }, { value: "table", label: "Table" }, { value: "calendar", label: "Calendar" }], st.view,
      (v) => { st.view = v; UI.store.set(VIEW_KEY, v); stageSel.hidden = v === "board"; load(); }, { small: true, label: "View" });
    stageSel.hidden = st.view === "board";
    const quick = h("div", { class: "crm-quick", role: "group", "aria-label": "Quick filters" }, M.quick.map((q) => {
      const b = h("button", { type: "button", class: "crm-qf", "aria-pressed": String(st.quick === q.id) }, q.label);
      b.addEventListener("click", () => {
        st.quick = st.quick === q.id ? "" : q.id; UI.store.set(QUICK_KEY, st.quick);
        quick.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === b && !!st.quick)));
        load();
      });
      return b;
    }));

    el.replaceChildren(
      h("div", { class: "crm-bar-top" },
        h("div", { class: "crm-row wrap" }, search, mine, owner, stageSel, viewSeg.el, count),
        h("div", { class: "crm-row" },
          h("button", { class: "btn line sm", type: "button", onclick: () => C.importDrawer(() => load()) }, "Bring in leads"),
          h("button", { class: "btn primary sm", type: "button", title: "Add a lead (n)", onclick: addLead }, "Add lead"))),
      quick, body);

    function draw() {
      count.textContent = `${data.total} ${data.total === 1 ? "lead" : "leads"}`;
      if (!data.leads.length && st.view !== "calendar") {
        K.emptyState(body, { art: "inbox", title: st.q || st.quick || st.owner || st.stage ? "No lead matches" : "No leads yet",
          hint: st.q || st.quick ? "Clear the search or the filter." : "Add one, or bring them in from a calendar, form or CSV.",
          action: st.q || st.quick ? null : { label: "Bring in leads", onClick: () => C.importDrawer(() => load()) } });
        return;
      }
      if (st.view === "table") return table();
      if (st.view === "calendar") return calendar();
      return board();
    }

    /* ---- board: one column per stage, pointer drag to move cards + drag-to-pan horizontally */
    let drag = null;
    let boardScroll = 0;

    async function moveLeadStage(d, stageId, stageLabel) {
      const prev = d.stage;
      if (!d || prev === stageId) return;
      const curBoard = body.querySelector(".crm-board");
      if (curBoard) boardScroll = curBoard.scrollLeft;
      d.stage = stageId;
      board();
      try {
        await C.post("lead/update", { id: d.id, patch: { stage: stageId } });
        UI.toast(`${d.brand_name}: ${stageLabel}.`);
        load();
      } catch (err) {
        d.stage = prev;
        board();
        UI.toast(err.message, "err");
      }
    }

    function startCardDrag(e, d, cardEl) {
      if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
      const boardEl = body.querySelector(".crm-board");
      const r = cardEl.getBoundingClientRect();
      let raf = 0;
      let lastX = e.clientX;
      let lastY = e.clientY;
      drag = { d, el: cardEl, x0: e.clientX, y0: e.clientY, dx: e.clientX - r.left, dy: e.clientY - r.top, w: r.width, moved: false, ghost: null, over: null };

      const updateOver = (cx, cy) => {
        if (!drag || !drag.moved) return;
        const under = document.elementFromPoint(cx, cy);
        const col = under && under.closest && under.closest(".crm-col");
        if (drag.over && drag.over !== col) drag.over.classList.remove("over");
        drag.over = col && col.dataset.stage !== d.stage ? col : null;
        if (drag.over) drag.over.classList.add("over");
      };

      const autoScroll = () => {
        raf = 0;
        if (!drag || !drag.moved || !boardEl) return;
        const br = boardEl.getBoundingClientRect();
        const edge = 72;
        let step = 0;
        if (lastX < br.left + edge) step = -Math.ceil(((br.left + edge - lastX) / edge) * 16);
        else if (lastX > br.right - edge) step = Math.ceil(((lastX - (br.right - edge)) / edge) * 16);
        if (step) {
          boardEl.scrollLeft += step;
          boardScroll = boardEl.scrollLeft;
          updateOver(lastX, lastY);
          raf = requestAnimationFrame(autoScroll);
        }
      };

      const mv = (ev) => {
        if (!drag) return;
        lastX = ev.clientX;
        lastY = ev.clientY;
        if (!drag.moved && Math.hypot(lastX - drag.x0, lastY - drag.y0) < 6) return;
        if (!drag.moved) {
          drag.moved = true;
          drag.ghost = cardEl.cloneNode(true);
          drag.ghost.classList.add("crm-ghost");
          drag.ghost.style.width = drag.w + "px";
          document.body.append(drag.ghost);
          document.body.classList.add("crm-dragging");
          cardEl.classList.add("dragging");
          body.querySelectorAll(".crm-col").forEach((col) => {
            if (col.dataset.stage !== d.stage) col.classList.add("can");
          });
        }
        ev.preventDefault();
        drag.ghost.style.transform = `translate3d(${lastX - drag.dx}px, ${lastY - drag.dy}px, 0) rotate(1deg)`;
        updateOver(lastX, lastY);
        if (!raf) raf = requestAnimationFrame(autoScroll);
      };

      const up = () => {
        removeEventListener("pointermove", mv);
        removeEventListener("pointerup", up);
        removeEventListener("pointercancel", up);
        if (raf) cancelAnimationFrame(raf);
        const cur = drag;
        if (!cur) return;
        if (cur.ghost) cur.ghost.remove();
        document.body.classList.remove("crm-dragging");
        cardEl.classList.remove("dragging");
        body.querySelectorAll(".crm-col").forEach((col) => col.classList.remove("can", "over"));
        const to = cur.over && cur.over.dataset.stage;
        const toLabel = cur.over && cur.over.dataset.label;
        const moved = cur.moved;
        setTimeout(() => { drag = null; }, 0);
        if (moved && to && to !== d.stage) moveLeadStage(d, to, toLabel || C.stageLabel(to));
      };

      addEventListener("pointermove", mv);
      addEventListener("pointerup", up);
      addEventListener("pointercancel", up);
    }

    function wireBoardPan(boardEl) {
      boardEl.addEventListener("scroll", () => { boardScroll = boardEl.scrollLeft; }, { passive: true });
      boardEl.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 || e.target.closest(".crm-card, a, button, input, select, textarea")) return;
        const x0 = e.clientX;
        const s0 = boardEl.scrollLeft;
        let active = false;
        const mv = (ev) => {
          const dx = ev.clientX - x0;
          if (!active && Math.abs(dx) < 4) return;
          if (!active) {
            active = true;
            boardEl.classList.add("panning");
          }
          ev.preventDefault();
          boardEl.scrollLeft = s0 - dx;
          boardScroll = boardEl.scrollLeft;
        };
        const up = () => {
          removeEventListener("pointermove", mv);
          removeEventListener("pointerup", up);
          removeEventListener("pointercancel", up);
          boardEl.classList.remove("panning");
        };
        addEventListener("pointermove", mv);
        addEventListener("pointerup", up);
        addEventListener("pointercancel", up);
      });
    }

    function board() {
      const prevBoard = body.querySelector(".crm-board");
      if (prevBoard) boardScroll = prevBoard.scrollLeft;
      const cols = M.stages.map((s) => {
        const rows = data.leads.filter((d) => d.stage === s.id);
        const sum = rows.reduce((a, d) => a + (d.deal_value || 0), 0);
        const list = h("div", { class: "crm-col-list", "data-stage": s.id }, rows.map(cardOf));
        const col = h("section", { class: ["crm-col", "st-" + s.id], "data-stage": s.id, "data-label": s.label, "aria-label": s.label },
          h("header", null, C.stageChip(s.id), h("span", { class: "num muted" }, String(rows.length)), sum ? h("span", { class: "num crm-colsum" }, C.money(sum, { short: true })) : null),
          list);
        return col;
      });
      const boardEl = h("div", { class: "crm-board" }, cols);
      wireBoardPan(boardEl);
      body.replaceChildren(boardEl);
      if (boardScroll) boardEl.scrollLeft = boardScroll;
    }
    function cardOf(d) {
      const c = h("a", { class: ["crm-card", d.overdue && "late"], href: C.leadHref(d.id), "data-id": d.id, draggable: "false" },
        h("b", null, d.brand_name, d.hot ? h("span", { class: "crm-hot" }, "Hot") : null),
        h("small", { class: "muted" }, [d.contact_name, d.owner].filter(Boolean).join(" · ") || C.label(M.sources, d.source)),
        h("span", { class: "crm-card-foot" },
          d.deal_value ? h("span", { class: "num" }, C.money(d.deal_value, { short: true })) : h("span"),
          d.next_call ? h("span", { class: "crm-small" }, "Call " + C.when(d.next_call)) :
            d.next_action_date ? h("span", { class: ["crm-small", d.overdue && "late"] }, C.day(d.next_action_date)) : null),
        d.tags && d.tags.length ? h("span", { class: "crm-tags" }, d.tags.slice(0, 3).map((t) => h("span", { class: "crm-tag" }, t))) : null);
      c.addEventListener("dragstart", (e) => e.preventDefault());
      c.addEventListener("pointerdown", (e) => startCardDrag(e, d, c));
      c.addEventListener("click", (e) => {
        if (drag && drag.moved) { e.preventDefault(); return; }
        if (e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;
        e.preventDefault();
        peek(d.id, load);
      });
      return c;
    }

    /* ---- table: sortable */
    function table() {
      const COLS = [["brand_name", "Brand"], ["contact_name", "Contact"], ["stage", "Stage"], ["owner", "Owner"], ["source", "Source"],
        ["service", "Service"], ["deal_value", "Monthly value", "n"], ["next_action_date", "Next step"], ["tags", "Tags"]];
      const order = M.stages.map((s) => s.id);
      const rows = [...data.leads].sort((a, b) => {
        let x = a[st.sort], y = b[st.sort];
        if (st.sort === "stage") { x = order.indexOf(x); y = order.indexOf(y); }
        if (st.sort === "tags") { x = (x || []).join(","); y = (y || []).join(","); }
        if (x === y) return 0;
        if (x === null || x === undefined || x === "") return 1;
        if (y === null || y === undefined || y === "") return -1;
        return (x > y ? 1 : -1) * st.dir;
      });
      const head = h("tr", null, COLS.map(([k, lab, n]) => {
        const th = h("th", { class: n || null, "aria-sort": st.sort === k ? (st.dir > 0 ? "ascending" : "descending") : null },
          h("button", { type: "button", class: "crm-th", onclick: () => { st.dir = st.sort === k ? -st.dir : (k === "deal_value" ? -1 : 1); st.sort = k; table(); } },
            lab, st.sort === k ? (st.dir > 0 ? " ↑" : " ↓") : ""));
        return th;
      }));
      body.replaceChildren(h("div", { class: "crm-tablewrap" }, h("table", { class: "t crm-t" }, h("thead", null, head),
        h("tbody", null, rows.map((d) => h("tr", { class: d.overdue ? "late" : null },
          h("td", null, C.leadLink(d.id, d.brand_name), d.hot ? h("span", { class: "crm-hot" }, "Hot") : null),
          h("td", null, d.contact_name || "", d.email ? h("small", { class: "muted crm-block" }, d.email) : null),
          h("td", null, C.stageChip(d.stage)),
          h("td", null, d.owner || ""),
          h("td", null, C.label(M.sources, d.source)),
          h("td", null, d.service ? C.label(M.services, d.service) : ""),
          h("td", { class: "n num" }, d.deal_value ? C.money(d.deal_value) : ""),
          h("td", { class: d.overdue ? "late" : null }, d.next_action_date ? C.day(d.next_action_date) : "", d.next_action ? h("small", { class: "muted crm-block" }, d.next_action) : null),
          h("td", null, (d.tags || []).slice(0, 4).map((t) => h("span", { class: "crm-tag" }, t)))))))));
    }

    /* ---- calendar: a month of next steps and calls */
    function calendar() {
      const [y, m] = st.month.split("-").map(Number);
      const first = new Date(y, m - 1, 1);
      const start = new Date(first); start.setDate(1 - ((first.getDay() + 6) % 7));   // Monday on or before the 1st
      const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
      const byDay = {};
      for (const d of data.leads) if (d.next_action_date) (byDay[d.next_action_date] ||= []).push({ kind: "step", d });
      const ids = new Set(data.leads.map((d) => d.id));
      for (const c of data.calls) if (c.starts_at && ids.has(c.lead_id)) (byDay[c.starts_at.slice(0, 10)] ||= []).push({ kind: "call", c });
      const today = C.todayIso();
      const cells = [];
      for (let i = 0; i < 42; i++) {
        const d = new Date(start); d.setDate(start.getDate() + i);
        const k = iso(d), items = byDay[k] || [];
        cells.push(h("div", { class: ["crm-cal-day", d.getMonth() !== m - 1 && "out", k === today && "today"] },
          h("span", { class: "crm-cal-n num" }, String(d.getDate())),
          items.slice(0, 4).map((x) => x.kind === "call"
            ? h("a", { class: "crm-cal-item call", href: C.leadHref(x.c.lead_id), title: x.c.title || "Call" }, (x.c.starts_at.slice(11, 16) || "") + " " + x.c.brand_name)
            : h("a", { class: ["crm-cal-item", x.d.overdue && "late"], href: C.leadHref(x.d.id), title: x.d.next_action || "Next step" }, x.d.brand_name)),
          items.length > 4 ? h("small", { class: "muted" }, `+${items.length - 4} more`) : null));
        if (i >= 34 && d.getMonth() !== m - 1 && d.getDay() === 0) break;
      }
      const shift = (n) => { const d = new Date(y, m - 1 + n, 1); st.month = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; calendar(); };
      body.replaceChildren(h("div", { class: "crm-cal" },
        h("div", { class: "crm-row" }, h("button", { class: "btn text sm", type: "button", onclick: () => shift(-1), "aria-label": "Last month" }, "‹"),
          h("b", { class: "crm-cal-m" }, first.toLocaleString("en", { month: "long", year: "numeric" })),
          h("button", { class: "btn text sm", type: "button", onclick: () => shift(1), "aria-label": "Next month" }, "›"),
          h("span", { class: "muted crm-small" }, "Next steps and booked calls")),
        h("div", { class: "crm-cal-grid" }, ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((w) => h("span", { class: "crm-cal-w" }, w)), cells)));
    }

    load();
  }

  /* ================================================================== the side panel: one lead at a glance */
  async function peek(id, onChange) {
    const h = UI.h, C = window.CRMUI, M = C.META, CC = window.CRMCALLS;
    let D;
    try { D = await C.get("lead", { id }); } catch (e) { UI.toast(e.message, "err"); return; }
    const L = D.lead;
    UI.drawer({ title: L.brand_name, sub: [L.contact_name, L.email].filter(Boolean).join(" · ") || C.label(M.sources, L.source), width: "min(480px, 100vw)",
      body: (b) => {
        b.classList.add("crm-form", "crm-peek");
        const stage = C.sel(M.stages, L.stage, { "aria-label": "Stage" });
        stage.addEventListener("change", async () => {
          try { await C.post("lead/update", { id, patch: { stage: stage.value } }); UI.toast(`Stage: ${C.stageLabel(stage.value)}.`); onChange && onChange(); }
          catch (e) { UI.toast(e.message, "err"); stage.value = L.stage; }
        });
        const nText = h("input", { class: "field", value: L.next_action || "", placeholder: "What happens next", "aria-label": "Next step", autocomplete: "off" });
        const nDate = h("input", { class: "field", type: "date", value: L.next_action_date || "", "aria-label": "Next step date" });
        const note = h("input", { class: "field", placeholder: "Add a note and press Enter", "aria-label": "Note", autocomplete: "off" });
        note.addEventListener("keydown", async (e) => {
          if (e.key !== "Enter" || !note.value.trim()) return;
          try { await C.post("lead/note", { id, kind: "note", text: note.value.trim() }); UI.toast("Note added."); note.value = ""; peek(id, onChange); } catch (err) { UI.toast(err.message, "err"); }
        });
        const touches = timelineItems(D).slice(0, 6);
        b.append(...[
          h("div", { class: "crm-row wrap" }, stage, L.deal_value ? h("b", { class: "num" }, C.money(L.deal_value)) : null, L.owner ? h("span", { class: "muted crm-small" }, L.owner) : null),
          h("div", { class: "crm-row" }, nText, nDate, h("button", { class: "btn line sm", type: "button", onclick: async () => {
            try { await C.post("lead/update", { id, patch: { next_action: nText.value.trim(), next_action_date: nDate.value } }); UI.toast("Next step saved."); onChange && onChange(); } catch (e) { UI.toast(e.message, "err"); }
          } }, "Save")),
          note,
          D.transcripts.length ? h("div", null, h("h3", { class: "crm-h3" }, "Recorded calls"), h("ul", { class: "crm-plain crm-peek-calls" }, D.transcripts.slice(0, 4).map((t) => h("li", null,
            h("a", { class: "crm-lead-a", href: "#crm-calls/" + encodeURIComponent(t.id) }, t.title || "Call"), " ", h("span", { class: "muted crm-small" }, C.day(t.started_at || t.created_at)), " ", CC ? CC.scoreChip(t.review_score) : null)))) : null,
          h("h3", { class: "crm-h3" }, "Last touches"),
          touches.length ? h("ol", { class: "crm-tl" }, touches.map(touchRow)) : h("p", { class: "muted crm-small" }, "Nothing yet."),
          h("div", { class: "crm-row end" }, h("a", { class: "btn primary sm", href: C.leadHref(id) }, "Open lead")),
        ].filter(Boolean));
        setTimeout(() => nText.focus(), 40);
      } });
  }

  /** One timeline for a lead: notes, tasks, emails, stage moves, booked calls and recorded calls with their scores. */
  function timelineItems(D) {
    return [
      ...D.activities.map((a) => ({ at: a.at, kind: a.kind, text: a.text, a })),
      ...D.calls.map((c) => ({ at: c.starts_at || c.created_at, kind: "booked", text: `${c.title || "Call"}: ${c.status.replace("_", "-")}` })),
      ...D.transcripts.map((t) => ({ at: t.started_at || t.created_at, kind: "recorded", text: t.title || "Recorded call", score: t.review_score, rep: t.rep,
        href: "#crm-calls/" + encodeURIComponent(t.id) })),
    ].sort((x, y) => String(y.at).localeCompare(String(x.at)));
  }
  function touchRow(x, act) {
    const h = UI.h, C = window.CRMUI, CC = window.CRMCALLS;
    const kind = x.kind === "booked" ? "call" : x.kind === "recorded" ? "recorded call" : x.kind;
    return h("li", { class: ["crm-tl-i", "k-" + x.kind, x.a && x.a.done && "done"] },
      h("span", { class: "crm-tl-dot", "aria-hidden": "true" }),
      h("span", { class: "crm-tl-b" },
        h("small", { class: "muted" }, C.when(x.at), " · ", kind, x.a && x.a.by ? ` · ${x.a.by}` : "", x.rep ? ` · ${x.rep}` : "", x.a && x.a.due_date ? ` · due ${C.day(x.a.due_date)}` : ""),
        x.href ? h("span", null, h("a", { class: "crm-lead-a", href: x.href }, x.text), " ", CC && x.score !== undefined ? CC.scoreChip(x.score) : null) : h("span", null, x.text || "")),
      act && x.a && x.a.kind === "task" ? h("label", { class: "crm-check" }, h("input", { type: "checkbox", checked: !!x.a.done || null,
        onchange: (e) => act("activity/done", { id: x.a.id, done: e.target.checked }) }), " Done") : null);
  }

  /* ================================================================== one lead */
  async function leadPage(el, ctx, id) {
    const h = UI.h, K = window.K, C = window.CRMUI, M = C.META;
    let D;
    try { D = await C.get("lead", { id }); } catch (e) {
      K.emptyState(el, { art: "search", title: "Lead not found", hint: e.message, action: { label: "Back to the pipeline", href: "#crm-pipeline" } });
      return;
    }
    const L = D.lead;
    const reload = () => leadPage(el, ctx, id);
    const act = async (path, bodyArgs, ok) => {
      try { const r = await C.post(path, bodyArgs); if (ok) UI.toast(ok); reload(); return r; }
      catch (e) { UI.toast(e.message, "err"); throw e; }
    };

    const stage = C.sel(M.stages, L.stage, { "aria-label": "Stage" });
    stage.addEventListener("change", () => act("lead/update", { id, patch: { stage: stage.value } }, `Stage: ${C.stageLabel(stage.value)}.`).catch(() => { stage.value = L.stage; }));
    const hot = h("span");
    UI.charts.toggle(hot, { on: !!L.hot, label: "Hot", onChange: (on) => act("lead/update", { id, patch: { hot: on } }) });

    el.replaceChildren(
      h("div", { class: "crm-lead-head" },
        h("a", { class: "btn text sm", href: "#crm-pipeline" }, "‹ Pipeline"),
        h("h2", { class: "crm-lead-t" }, L.brand_name),
        stage, hot,
        h("span", { class: "crm-row" },
          h("button", { class: "btn line sm", type: "button", onclick: async () => { if (await C.leadForm(L)) reload(); } }, "Edit"),
          h("button", { class: "btn text sm", type: "button", onclick: () => removeLead() }, "Delete"))),
      K.takeaway({
        status: C.stageLabel(L.stage), verdict: L.stage === "won" ? "good" : L.stage === "lost" ? "bad" : "neutral",
        numbers: [
          { id: "ld-val", label: "Monthly value", value: L.deal_value ? C.money(L.deal_value) : "-", sub: L.service ? C.label(M.services, L.service) : "no service set" },
          { id: "ld-next", label: "Next step", value: L.next_action_date ? C.day(L.next_action_date) : "-", sub: L.next_action || "none set" },
          { id: "ld-calls", label: "Calls", value: String(D.calls.length), sub: `${D.transcripts.length} transcripts` },
          { id: "ld-docs", label: "Documents", value: String(D.documents.length), sub: D.documents.some((d) => d.status === "signed") ? "signed" : D.documents.length ? "not signed yet" : "none yet" },
        ],
      }));

    async function removeLead() {
      UI.modal({ title: `Delete ${L.brand_name}?`, body: (b) => b.append(h("p", null, "Removes the lead, its notes, calls and transcripts. ", K.help("A lead with a signed document cannot be deleted. The change log keeps a line that it was deleted."))),
        actions: [{ label: "Cancel", kind: "text" }, { label: "Delete", kind: "danger", onClick: async () => {
          await C.post("lead/delete", { id }); UI.toast("Lead deleted."); location.hash = "#crm-pipeline";
        } }] });
    }

    /* ---- details */
    const details = K.stats([
      { label: "Contact", value: L.contact_name || "-", sub: L.email || "" },
      { label: "Phone", value: L.phone || "-" },
      { label: "Website", value: L.website || L.domain || "-" },
      { label: "Owner", value: L.owner || "-" },
      { label: "Source", value: C.label(M.sources, L.source) },
      { label: "Category", value: L.category || "-" },
      { label: "Added", value: C.day(L.created_at), sub: `in stage since ${C.day(L.stage_at)}` },
      L.client_brand_id ? { label: "Client brand", value: L.client_brand_id } : null,
      L.lost_reason ? { label: "Lost reason", value: L.lost_reason } : null,
    ]);
    const contacts = D.contacts.length ? h("ul", { class: "crm-plain" }, D.contacts.map((c) => h("li", null, [c.name, c.email, c.phone, c.role].filter(Boolean).join(" · ")))) : null;

    /* ---- next step */
    const nText = h("input", { class: "field", value: L.next_action || "", placeholder: "What happens next", "aria-label": "Next step", autocomplete: "off" });
    const nDate = h("input", { class: "field", type: "date", value: L.next_action_date || "", "aria-label": "Next step date" });
    const nextBox = h("div", { class: "crm-form" }, h("div", { class: "crm-row" }, nText, nDate,
      h("button", { class: "btn primary sm", type: "button", onclick: () => act("lead/update", { id, patch: { next_action: nText.value.trim(), next_action_date: nDate.value } }, "Next step saved.") }, "Save")),
      L.notes ? h("p", { class: "crm-notes" }, L.notes) : null, contacts);

    /* ---- timeline: notes, tasks, stage moves, calls, documents */
    const kindSel = h("select", { class: "field", "aria-label": "Kind" }, [["note", "Note"], ["task", "Task"], ["email", "Email sent"], ["call", "Call note"], ["meeting", "Meeting"]].map(([v, l]) => h("option", { value: v }, l)));
    const tText = h("input", { class: "field", placeholder: "Add a note or a task", "aria-label": "Note", autocomplete: "off" });
    const tDue = h("input", { class: "field", type: "date", "aria-label": "Due date", hidden: true });
    kindSel.addEventListener("change", () => { tDue.hidden = kindSel.value !== "task"; });
    const addNote = () => { if (!tText.value.trim()) { tText.focus(); return; } act("lead/note", { id, kind: kindSel.value, text: tText.value.trim(), due: tDue.value || null }, "Added."); };
    tText.addEventListener("keydown", (e) => { if (e.key === "Enter") addNote(); });
    const items = timelineItems(D);
    const timeline = h("div", { class: "crm-form" },
      h("div", { class: "crm-row" }, kindSel, tText, tDue, h("button", { class: "btn line sm", type: "button", onclick: addNote }, "Add")),
      items.length ? h("ol", { class: "crm-tl" }, items.slice(0, 80).map((x) => touchRow(x, act))) : h("p", { class: "muted crm-small" }, "Nothing yet."));

    /* ---- calls and transcripts */
    const cStart = h("input", { class: "field", type: "datetime-local", "aria-label": "Call time" });
    const cTitle = h("input", { class: "field", placeholder: "Discovery call", "aria-label": "Call title", autocomplete: "off" });
    const callList = D.calls.length ? h("ol", { class: "crm-list" }, D.calls.map((c) => {
      const s = C.sel([{ id: "booked", label: "Booked" }, { id: "done", label: "Done" }, { id: "no_show", label: "No-show" }, { id: "canceled", label: "Canceled" }], c.status, { "aria-label": "Call status" });
      s.addEventListener("change", () => act("call/update", { id: c.id, status: s.value }, "Call updated."));
      return h("li", { class: "crm-li" }, h("span", { class: "crm-due num" }, C.when(c.starts_at)),
        h("span", { class: "crm-li-main" }, c.title || "Call", h("small", { class: "muted" }, c.source || "", c.has_transcript ? " · transcript" : "")), s);
    })) : h("p", { class: "muted crm-small" }, "No calls yet.");
    const callsBox = h("div", { class: "crm-form" },
      h("div", { class: "crm-row" }, cStart, cTitle, h("button", { class: "btn line sm", type: "button", onclick: () => {
        if (!cStart.value) { cStart.focus(); return; }
        act("call/add", { lead_id: id, starts_at: cStart.value, title: cTitle.value.trim() || "Call" }, "Call added.");
      } }, "Add call")), callList);

    const txList = D.transcripts.length ? h("div", { class: "crm-tx" }, D.transcripts.map((t) => analysisView(t))) : h("p", { class: "muted crm-small" }, "No transcripts yet.");
    const txBox = h("div", { class: "crm-form" },
      h("div", { class: "crm-row" }, h("button", { class: "btn line sm", type: "button", onclick: () => addTranscript() }, "Add transcript"),
        h("a", { class: "btn text sm", href: "#crm-calls" }, "All calls")),
      D.hidden_calls ? h("p", { class: "muted crm-small" }, "You see the calls you ran. ", K.help("Managers and the owner see every call.")) : null, txList);

    function analysisView(t) {
      const a = t.analysis;
      const btn = h("button", { class: "btn line sm", type: "button", onclick: async () => {
        btn.disabled = true; btn.textContent = "Reading the call…";
        try { await C.post("transcript/analyse", { id: t.id }); UI.toast("Call read. Tags saved on the lead."); reload(); }
        catch (e) { UI.toast(e.message, "err"); btn.disabled = false; btn.textContent = a ? "Read again" : "Read this call"; }
      } }, a ? "Read again" : "Read this call");
      const CC = window.CRMCALLS;
      return h("article", { class: "crm-tx-i" },
        h("header", { class: "crm-row" }, h("a", { class: "crm-lead-a", href: "#crm-calls/" + encodeURIComponent(t.id) }, t.title || "Call"),
          CC ? CC.scoreChip(t.review_score) : null,
          h("small", { class: "muted" }, [t.rep, `${t.words || 0} words`, CC ? CC.srcLabel(t.source) : t.source, C.day(t.started_at || t.created_at)].filter(Boolean).join(" · ")), h("span", { class: "grow" }), btn),
        a ? h("div", { class: "crm-an" },
          h("p", null, a.summary || ""),
          h("div", { class: "crm-an-grid" },
            h("div", null, h("b", null, "Fit"), h("span", { class: "num crm-fit" }, `${a.fit_score ?? "-"}/100`), a.fit_why ? h("small", { class: "muted crm-block" }, a.fit_why) : null),
            h("div", null, h("b", null, "Budget"), h("span", null, (a.budget && (a.budget.said || a.budget.amount)) || "Not said")),
            h("div", null, h("b", null, "Next step"), h("span", null, a.next_step || "None agreed"))),
          a.pains && a.pains.length ? h("div", null, h("b", null, "Pains"), h("ul", { class: "crm-plain" }, a.pains.map((p) => h("li", null, p)))) : null,
          a.objections && a.objections.length ? h("div", null, h("b", null, "Objections"), h("ul", { class: "crm-plain" }, a.objections.map((p) => h("li", null, p)))) : null,
          a.tags && a.tags.length ? h("span", { class: "crm-tags" }, a.tags.map((x) => h("span", { class: "crm-tag" }, x))) : null,
          h("small", { class: "muted" }, t.analyzed_by === "rules" ? ["Read with keyword rules ", K.help("Claude was not reachable.")] : `Read by ${t.analyzed_by || "Claude"}, ${C.when(t.analyzed_at)}`))
          : null);
    }

    function addTranscript() {
      UI.modal({ title: "Add a transcript",
        body: (b) => {
          b.classList.add("crm-form");
          const file = h("input", { type: "file", accept: ".txt,.vtt,.srt,.json,.md,.docx", "aria-label": "Transcript file" });
          const title = h("input", { class: "field", placeholder: "Discovery call", "aria-label": "Title", autocomplete: "off" });
          const text = h("textarea", { class: "field", rows: 10, placeholder: "Paste the transcript, a .vtt file or a Fireflies JSON export", "aria-label": "Transcript" });
          let b64 = null, fname = "";
          file.addEventListener("change", async () => {
            const f = file.files && file.files[0];
            if (!f) return;
            if (f.size > 20e6) { UI.toast("That file is over 20 MB.", "warn"); return; }
            fname = f.name;
            if (!title.value) title.value = f.name.replace(/\.[^.]+$/, "");
            if (/\.docx$/i.test(f.name)) { const buf = new Uint8Array(await f.arrayBuffer()); let s = ""; for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000)); b64 = btoa(s); text.value = "(Word file chosen: " + f.name + ")"; }
            else { b64 = null; text.value = await f.text(); }
          });
          b.append(C.field("Title", title), C.field("File (optional)", file, "VTT, SRT, TXT, DOCX or a JSON export"), C.field("Transcript", text));
          b._get = () => (b64 ? { lead_id: id, data_b64: b64, filename: fname, title: title.value.trim() } : { lead_id: id, content: text.value, filename: fname || "pasted.txt", title: title.value.trim() });
        },
        actions: [{ label: "Cancel", kind: "text" }, { label: "Save", kind: "primary", onClick: async ({ el: b }) => {
          const v = b._get();
          if (!v.data_b64 && !String(v.content || "").trim()) { UI.toast("Paste or choose a transcript.", "warn"); return false; }
          const r = await C.post("transcript/upload", v);
          UI.toast(r.new ? "Saved and scored. Open it for the follow-up." : "That call is already here."); reload();
        } }] });
    }

    /* ---- documents */
    const docsBox = h("div", { class: "crm-form" },
      h("div", { class: "crm-row" },
        h("button", { class: "btn line sm", type: "button", onclick: () => newDoc("proposal") }, "New proposal"),
        h("button", { class: "btn line sm", type: "button", onclick: () => newDoc("contract") }, "New contract"),
        h("a", { class: "btn text sm", href: "#crm-contracts" }, "All documents")),
      D.documents.length ? h("ol", { class: "crm-list" }, D.documents.map((d) => h("li", { class: "crm-li" },
        h("span", { class: "crm-li-main" }, h("a", { class: "crm-lead-a", href: "#crm-contracts/" + encodeURIComponent(d.id) }, d.title || d.kind),
          h("small", { class: "muted" }, d.kind, " · ", d.status === "signed" ? `signed by ${d.signer_name} on ${C.day(d.signed_at)}` : d.expired ? "link expired" : d.status)),
        K.chip(d.status === "signed" ? "Signed" : d.expired ? "Expired" : d.status[0].toUpperCase() + d.status.slice(1), d.status === "signed" ? "good" : "line"))))
        : h("p", { class: "muted crm-small" }, "No proposal or contract yet."));
    async function newDoc(kind) {
      try { const d = await C.post("doc/create", { lead_id: id, kind }); location.hash = "#crm-contracts/" + encodeURIComponent(d.id); }
      catch (e) { UI.toast(e.message, "err"); }
    }

    /* ---- access (onboarding) */
    const onb = D.onboarding[0];
    const onbBox = h("div", { class: "crm-form" },
      onb ? h("div", { class: "crm-li" }, h("span", { class: "crm-li-main" }, h("a", { class: "crm-lead-a", href: "#crm-onboarding/" + encodeURIComponent(onb.id) }, onb.brand_name || onb.brand_id),
        h("small", { class: "muted" }, onb.status === "created" ? `Client created as ${onb.brand_id}` : onb.ready ? "Ready to create the client" : `Missing: ${(onb.minimum_missing || []).join(", ") || "optional items only"}`)),
        C.progress(onb.done, onb.total))
        : h("p", { class: "muted crm-small" }, "Starts when a contract is signed, or start it now."),
      !onb ? h("button", { class: "btn line sm", type: "button", onclick: async () => {
        try { const r = await C.post("onboarding/start", { lead_id: id, base: location.origin }); C.linkModal({ title: "Access page ready", ...r }); reload(); }
        catch (e) { UI.toast(e.message, "err"); }
      } }, "Start access page") : null);

    /* ---- tags */
    const tagIn = h("input", { class: "field", placeholder: "Add tags, comma between", "aria-label": "Add tags", autocomplete: "off" });
    const tagsBox = h("div", { class: "crm-form" },
      h("span", { class: "crm-tags" }, (D.tags || L.tags || []).map((t) => h("span", { class: "crm-tag" }, t,
        h("button", { type: "button", class: "crm-tag-x", "aria-label": `Remove ${t}`, onclick: () => act("lead/untag", { id, tag: t }) }, "×")))),
      h("div", { class: "crm-row" }, tagIn, h("button", { class: "btn line sm", type: "button", onclick: () => {
        const add = tagIn.value.split(",").map((x) => x.trim()).filter(Boolean);
        if (!add.length) return;
        act("lead/tags", { id, tags: [...new Set([...(D.tags || L.tags || []), ...add])] }, "Tags saved.");
      } }, "Add")));

    /* ---- change log */
    const logBox = D.events && D.events.length ? h("ol", { class: "crm-log" }, D.events.slice(0, 30).map((e) => h("li", null,
      h("small", { class: "muted num" }, C.when(e.at)), h("span", null, `${e.entity} ${e.action}`), h("small", { class: "muted" }, e.by || "")))) : h("p", { class: "muted crm-small" }, "No changes logged.");

    K.layout(el, "crm-lead", [
      K.card({ id: "next", title: "Next step", span: 6, body: nextBox }),
      K.card({ id: "details", title: "Details", span: 6, body: details }),
      K.card({ id: "timeline", title: "Timeline", span: 12, help: "Notes, tasks, emails, stage moves and calls, newest first.", body: timeline }),
      K.card({ id: "calls", title: "Calls", span: 6, body: callsBox }),
      K.card({ id: "docs", title: "Proposals and contracts", span: 6, body: docsBox }),
      K.card({ id: "transcripts", title: "Recorded calls", span: 12, help: "Open a call for its score against the rubric, the quote behind each part, objections and a follow-up draft. Read this call adds a fit score and tags to the lead.", body: txBox }),
      K.card({ id: "access", title: "Access", span: 6, body: onbBox }),
      K.card({ id: "tags", title: "Tags", span: 6, body: tagsBox }),
      K.card({ id: "log", title: "Change log", span: 12, help: "Every change to this lead, who made it and when. The log is chained, so an edit to an old line shows.", body: logBox }),
    ], { edit: false });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "crm-pipeline", label: "Pipeline", icon: ICON, render, keywords: "crm leads board table calendar deals prospects agency",
    when: (s) => !!(s.brand && s.brand.install === "agency"),
    about: "Every lead as a board, a table or a calendar. Drag a card to move its stage. Open a lead for its timeline, calls, documents and access." });
})();
