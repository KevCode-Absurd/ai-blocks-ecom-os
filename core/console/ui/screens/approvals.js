/* Approval channels: how the agent's changes reach the owner for a yes, and how the answer comes back (Linear direction,
   28 Nov; reply loop 10 Dec, PRD 21 section 5). Metric header (waiting, channel, keys set, replies used, decisions; one
   status label; "Send a test email"), then cards the person can move or hide:
   0. Email replies: the agent reads replies to its approval emails from its own mailbox every 5 minutes (no public
      address needed): which keys are there (names only), the last read, and "Check the mailbox" (a read-only login:
      counts unread mail and replies waiting, marks nothing read). Links and Slack buttons: on only with a public address.
   0b. Waiting on you: each pending card with chips like "Email 2×" (how often it went out; "written" when it only reached
      the outbox) and "answered" or "waiting".
   1. What you would get: exactly the email, Slack card, WhatsApp message (reply buttons, or the template outside 24 hours)
      and Teams card each pending change would produce. Signed with a preview key, so a copied link approves nothing.
   2. Channel readiness: each channel's keys set and setup steps done as meters; a row opens its steps.
   3. Set up a channel: the exact steps per channel, ticked when the brand's files already show them done, and the optional
      public address for links and buttons.
   4. Who may approve (addresses masked). 5. Filled in .env (names only: set or not set, never a value).
   6. Outbox by day (columns) and the outbox list (a row opens the file). 7. Your calls (donut) and the decision history.
   "Send a test email": while sending is off it writes the email to the outbox and shows it; nothing leaves this computer.
   Reads GET /api/approvals and /api/approvals/outbox?name=. Writes only POST /api/approvals/test_email and the read-only
   POST /api/desk/approvals/imap_check. Styles: approvals.css (apv-). */
(() => {
  "use strict";
  const { h, fmt, dates } = window.UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="5.5" width="17" height="13" rx="2"/><path d="M4 7l8 6 8-6"/><path d="M14.5 17.5l2 2 4-4"/></svg>';
  const CH = [["email", "Email"], ["slack", "Slack"], ["whatsapp", "WhatsApp"], ["teams", "Teams"]];
  const S = { ch: null, view: null, setup: null };
  const when = (s) => (s ? `${fmt.date(String(s).slice(0, 10))} ${String(s).slice(11, 16)}` : "");
  const dot = (done) => h("i", { class: ["apv-dot", done === true ? "ok" : done === false ? "no" : "info"], role: "img",
    "aria-label": done === true ? "done" : done === false ? "not done yet" : "a step to do once" });
  const state = (t, word) => h("span", { class: "apv-st" }, h("i", { class: ["apv-sd", t], "aria-hidden": "true" }), word);
  const th = (t, tipText, n) => { const c = h("th", { scope: "col", class: n ? "n" : null }, t); if (tipText) K.tip(c, tipText); return c; };

  function render(el, ctx) {
    el.classList.add("apv");
    K.skeleton(el, "dashboard");
    return ctx.api("/api/approvals").then((d) => draw(el, d, ctx),
      () => K.emptyState(el, { art: "inbox", title: "Could not read approvals", action: { label: "Try again", onClick: () => render(el, ctx) } }));
  }

  async function copy(text) {
    try { await navigator.clipboard.writeText(text); K.toast("Copied.", "ok"); }
    catch (e) { K.toast("Could not copy: select the text and press Ctrl+C.", "warn"); }
  }
  const codeBox = (text) => h("div", { class: "apv-code" }, h("pre", null, text),
    h("button", { type: "button", class: "btn line sm", onclick: () => copy(text) }, "Copy"));

  /** per channel: keys set of all its keys, checked setup steps done of all checked steps */
  function readiness(d) {
    return CH.map(([id, label]) => {
      const env = (d.env || []).filter((r) => r.channel === id);
      const steps = ((d.checklists || {})[id] || []).filter((s) => s.done === true || s.done === false);
      return { id, label, keys: env.filter((r) => r.set).length, keysN: env.length, steps: steps.filter((s) => s.done).length, stepsN: steps.length,
        ready: !!(d.ready || {})[id], inUse: d.channel === id };
    });
  }

  /* ------------------------------------------------------------ metric header */
  async function testEmail(ctx, btn, reload) {
    if (btn) btn.disabled = true;
    try {
      const r = await ctx.api("/api/approvals/test_email", { method: "POST", body: {} });
      if (r.rendered) { showEmail("Test email (not sent)", r.email, r.why); reload(); }
      else if (r.sent) K.toast("Test email sent to the owner.", "ok");
      else K.toast(r.why || "Not sent.", "warn");
    } catch (e) { K.toast(e.message, "err"); }
    if (btn) btn.disabled = false;
  }

  function header(d, ctx, reload) {
    const cur = readiness(d).find((r) => r.inUse);
    const calls = (k) => d.history.filter((x) => (x.call || x.decision) === k).length;
    return K.takeaway({
      verdict: !d.channel || !d.ready[d.channel] ? "attention" : d.send ? "good" : "neutral",
      status: !d.channel ? "No channel set" : !d.ready[d.channel] ? "Keys missing" : d.send ? "Sending on" : "Sending off",
      say: (!d.channel ? "No channel is set yet. Email is free and works today."
        : `${d.channel_label} is set${d.ready[d.channel] ? "" : ", but some keys are still missing from .env"}. `
          + (d.send ? "Sending is on: approval messages go out after each daily run." : "Sending is off, so nothing leaves this computer: messages go to the outbox."))
        + (d.dry_run ? " Dry run is on: an approved change is not made in Meta." : ""),
      notes: d.approvers && d.approvers.unverified_sender_ok ? ["Unverified email senders allowed (testing only)"] : [],
      numbers: [
        { id: "apv-wait", label: "Waiting on you", value: String(d.pending.length), sub: d.batch ? "one email" : "one each",
          help: "Changes the agent wants that wait for your yes. Email: reply YES, YES 1 3 or NO 2. Slack, WhatsApp and Teams: tap a button." },
        { id: "apv-ch", label: "Channel", value: d.channel_label || "None", sub: d.dry_run ? "dry run" : "live",
          help: "The one channel approvals reach you on. While dry run is on, an approved change is not made in Meta." },
        { id: "apv-keys", label: "Keys set", value: cur ? `${cur.keys}/${cur.keysN}` : "—", sub: cur ? (cur.ready ? "ready" : "missing") : "pick a channel",
          help: `Names filled in ${d.env_file} for the channel in use. Values never leave this computer and are never shown.` },
        { id: "apv-replies", label: "Email replies", value: String((d.replies || {}).used || 0), sub: replySub(d),
          help: "Replies to the approval emails the agent has read and used. It reads its own mailbox every 5 minutes, only replies from your approvers, and moves the cards on the Board." },
        { id: "apv-dec", label: "Decisions", value: String(d.history.length), sub: `${calls("approved")} yes · ${calls("rejected")} no`,
          help: "Every approve, reject or edit from any channel or this console. Each one is also an eval case labelled with your call (Traces > Evals)." },
      ],
      action: { label: "Send a test email", onClick: (e) => testEmail(ctx, e && e.currentTarget, reload) },
    });
  }

  function replySub(d) {
    const r = d.replies || {};
    if (!r.mailbox_set) return "no mailbox";
    const p = r.last_poll;
    if (!p) return "not read yet";
    return p.ok ? `read ${when(p.at)}` : "last read failed";
  }

  /* ------------------------------------------------------------ chips: how often a card went out, and whether it was answered */
  const CHL = { email: "Email", slack: "Slack", whatsapp: "WhatsApp", teams: "Teams" };
  function chipRow(c) {
    if (!c) return null;
    const out = Object.entries(c.channels || {}).map(([ch, x]) => {
      const t = K.chip(`${CHL[ch] || ch} ${x.n}×${x.sent ? "" : " · written"}`, x.sent ? "neutral" : "line");
      K.tip(t, x.sent === x.n ? `Went out by ${CHL[ch] || ch} ${x.n} time${x.n === 1 ? "" : "s"}.`
        : `${CHL[ch] || ch}: made ${x.n} time${x.n === 1 ? "" : "s"}; ${x.sent} really left this computer, the rest only reached the outbox (sending was off).`);
      return t;
    });
    const a = c.answer;
    const ans = a ? K.chip(a.decision === "approved" ? "Answered · yes" : a.decision === "rejected" ? "Answered · no" : "Answered", a.decision === "approved" ? "good" : "bad")
      : K.chip("Waiting", "attention");
    if (a && a.via) K.tip(ans, a.via === "email reply" ? `Answered by email reply${a.at ? " " + when(a.at) : ""}.` : "Decided in the app or by a tap.");
    return h("span", { class: "apv-chips" }, out.length ? out : K.chip("Not sent yet", "line"), ans);
  }

  /* ------------------------------------------------------------ email replies: the loop that brings the answer back */
  function repliesCard(d, ctx, reload) {
    const r = d.replies || {};
    const box = h("div", { class: "apv-rep" });
    const res = h("p", { class: "apv-note", role: "status" });
    const env = (name) => ((d.env || []).find((x) => x.name === name) || {}).set;
    const row = (label, ok, word, tipText) => {
      const dt = h("dt", null, label);
      if (tipText) K.tip(dt, tipText);
      return [dt, h("dd", null, state(ok === true ? "ok" : ok === false ? "off" : "part", word))];
    };
    const p = r.last_poll, c = r.last_check;
    const check = h("button", { type: "button", class: "btn line sm", onclick: async () => {
      check.disabled = true; res.textContent = "Logging in, read only…";
      try {
        const x = await ctx.api("/api/desk/approvals/imap_check", { method: "POST", body: {} });
        res.textContent = x.ok ? `Logged in to ${x.mailbox || "the mailbox"}. ${x.unseen} unread in the last ${x.lookback_days} days; ${x.replies_waiting} ${x.replies_waiting === 1 ? "reply" : "replies"} to approval emails waiting. Nothing was marked read.`
          : `Could not check: ${x.why || "unknown error"}`;
        K.toast(x.ok ? "Mailbox checked. Nothing was marked read." : "Mailbox check failed.", x.ok ? "ok" : "warn");
      } catch (e) { res.textContent = e.message; K.toast(e.message, "err"); }
      check.disabled = false;
    } }, "Check the mailbox");
    box.append(
      h("p", { class: "apv-note" }, "Reply to the approval email in your own words: YES 1 3, NO 2 because a sale starts Friday. The agent reads its own mailbox every 5 minutes, takes replies only from your approvers, and moves the cards on the Board. No public address is needed."),
      h("dl", { class: "kv apv-kv" },
        ...row("Agent mailbox", !!r.mailbox_set, r.mailbox_set ? "Set" : "Not set", "AGENT_EMAIL and AGENT_EMAIL_APP_PASSWORD (or IMAP_URL) in .env. Names only; values are never shown."),
        ...row("Reply signature", !!r.secret_set, r.secret_set ? "Set" : "Not set", "APPROVAL_LINK_SECRET signs each email's reference, so a reply proves the person saw it."),
        ...row("Approvers", r.approvers ? true : false, r.approvers ? `${r.approvers}` : "None", "approvals.yaml email_approvers: only their replies count."),
        ...row("Last read", p ? (p.ok ? true : false) : null, p ? (p.ok ? `${when(p.at)} · ${p.recorded || 0} used` : (p.why || "failed")) : "Not yet", "The always-on worker reads replies every 5 minutes."),
        ...row("Last check", c ? (c.ok ? true : false) : null, c ? (c.ok ? `${when(c.at)} · ${c.replies_waiting || 0} waiting` : "failed") : "Not yet"),
        ...row("Approve links", d.public_url ? true : null, d.public_url ? "On" : "Off · reply instead", "Links appear only when APPROVAL_PUBLIC_URL (or link_base_url) is a public https address. Without one, emails say: reply to approve."),
        ...row("Slack buttons", d.slack_buttons ? true : null, d.slack_buttons ? "On" : "Off", "Buttons appear only when Slack interactivity is set up (signing secret and a public address)."),
        ...row("Replies used", null, `${r.used || 0} used · ${r.refused || 0} refused`)),
      h("div", { class: "apv-acts" }, check), res);
    return K.card({ id: "replies", title: "Email replies", span: 4, sub: r.mailbox_set ? (p && p.ok ? "reading" : "set") : "not set", body: box,
      help: "How answers come back. Check the mailbox logs in read-only (it marks nothing read and sends nothing) and counts replies waiting." });
  }

  function waitingCard(d) {
    const box = h("div");
    const card = K.card({ id: "waiting", title: "Waiting on you", span: 8, sub: `${d.pending.length}`, body: box,
      help: "Every change that waits for your yes, with how often it went out on each channel (\"written\": it only reached the outbox because sending was off) and whether it was answered." });
    if (!d.pending.length) { K.emptyState(box, { art: "calm", title: "Nothing is waiting on you" }); return card; }
    box.append(h("div", { class: "tw apv-tw" }, h("table", { class: "led" },
      h("thead", null, h("tr", null, th("#", null, true), th("Change"), th("Sent and answered"))),
      h("tbody", null, d.pending.map((p, i) => {
        const t = h("td", { class: "apv-chg" }, p.title);
        if (p.why) K.tip(t, { title: p.ticket_id, body: p.why });
        return h("tr", null, h("td", { class: "n" }, String(i + 1)), t, h("td", null, chipRow(p.chips)));
      })))));
    return card;
  }

  function showEmail(title, m, note) {
    window.UI.modal({
      title,
      body(b) { b.append(h("div", { class: "apv" }, note ? h("p", { class: "apv-note" }, note) : null, emailView(m))); },
      actions: [{ label: "Done", kind: "primary" }],
    });
  }

  /* ------------------------------------------------------------ previews */
  function emailView(m) {
    return h("div", { class: "apv-mail" },
      h("div", { class: "apv-mail-h" }, h("span", null, "Subject"), h("b", null, m.subject)),
      m.to ? h("div", { class: "apv-mail-h" }, h("span", null, "To"), h("b", null, m.to)) : null,
      h("pre", { class: "apv-mail-b" }, m.body));
  }
  function slackView(p) {
    const blocks = p.blocks || [];
    const txt = (s) => String(s || "").replace(/\*([^*]+)\*/g, "$1");
    return h("div", { class: "apv-slack" }, blocks.map((b) => {
      if (b.type === "section") return h("p", { class: "apv-sl-t" }, txt(b.text && b.text.text));
      if (b.type === "actions") return h("div", { class: "apv-btns" }, b.elements.map((e) =>
        h("span", { class: ["apv-fake", e.style === "primary" && "pri", e.style === "danger" && "dan"] }, e.text.text, e.confirm ? h("small", null, " asks again") : null)));
      if (b.type === "context") return h("p", { class: "apv-sl-c" }, txt(b.elements.map((x) => x.text).join(" ")));
      return null;
    }));
  }
  function waView(p) {
    if (p.type === "template") {
      const body = p.template.components.find((c) => c.type === "body");
      const v = body.parameters.map((x) => x.text);
      return h("div", { class: "apv-wa" },
        h("p", { class: "apv-wa-b" }, `Your media buyer asks: ${v[0]}. Why: ${v[1]}. ${v[2]}. Ticket ${v[3]}.`),
        h("div", { class: "apv-btns" }, h("span", { class: "apv-fake" }, "Approve"), h("span", { class: "apv-fake" }, "Reject")),
        h("p", { class: "apv-sl-c" }, `Template ${p.template.name} (${p.template.language.code}), outside the 24-hour window.`));
    }
    return h("div", { class: "apv-wa" },
      h("p", { class: "apv-wa-b" }, p.interactive.body.text),
      h("div", { class: "apv-btns" }, p.interactive.action.buttons.map((b) => h("span", { class: "apv-fake" }, b.reply.title))));
  }
  function teamsView(p) {
    const c = p.attachments[0].content;
    return h("div", { class: "apv-teams" }, c.body.map((b) => h("p", { class: [b.weight === "Bolder" && "b", b.isSubtle && "sub"] }, b.text)),
      h("div", { class: "apv-btns" }, c.actions.map((a) => h("span", { class: "apv-fake" }, a.title))));
  }
  const raw = (obj) => h("details", { class: "apv-raw" }, h("summary", null, "Payload"), h("pre", null, JSON.stringify(obj, null, 2)));

  const VIEWS = [
    { value: "batch", label: "Email" }, { value: "slack", label: "Slack" }, { value: "whatsapp", label: "WhatsApp" },
    { value: "whatsapp_template", label: "WA template" }, { value: "teams", label: "Teams" }];

  function previewCard(d) {
    const box = h("div", { class: "apv-pv" });
    const paint = (v) => {
      if (!d.pending.length) { K.emptyState(box, { art: "inbox", title: "Nothing is waiting on you", action: { label: "Open Actions", href: "#actions" } }); return; }
      if (v === "batch") { box.replaceChildren(emailView(d.batch_preview), raw(d.batch_preview)); return; }
      box.replaceChildren(...d.pending.map((p, i) => {
        const m = p.previews[v];
        const view = v === "slack" ? slackView(m) : v === "teams" ? teamsView(m) : waView(m);
        const t = h("span", { class: "apv-one-t" }, p.title);
        if (p.why) K.tip(t, { title: p.ticket_id, body: p.why });
        return h("article", { class: "apv-one" }, h("div", { class: "apv-one-h" }, h("b", null, String(i + 1)), t), view, raw(m));
      }));
    };
    const first = S.view || (d.channel === "slack" ? "slack" : d.channel === "whatsapp" ? (d.whatsapp_window_open ? "whatsapp" : "whatsapp_template") : d.channel === "teams" ? "teams" : "batch");
    const seg = K.seg(VIEWS, first, (v) => { S.view = v; paint(v); }, { small: true, label: "Preview channel" });
    paint(first);
    return K.card({ id: "preview", title: "What you would get", span: 8, hero: true, sub: `${d.pending.length} waiting`, tools: [seg.el], body: box,
      help: `${d.preview_note || ""} Email: one message for all changes, numbered; reply YES, YES 1 3 or NO 2. WhatsApp allows reply buttons only within 24 hours of your last message to the number; outside that the approved template goes instead.` });
  }

  /* ------------------------------------------------------------ channel readiness */
  function meter(n, of) {
    return h("span", { class: "apv-m" }, h("span", { class: "apv-mt" }, h("i", { class: "k-anim", style: { width: (of ? Math.max(n ? 4 : 0, (n / of) * 100) : 0) + "%" } })),
      h("b", null, of ? `${n}/${of}` : "—"));
  }
  function readyCard(d, openSetup) {
    const R = readiness(d);
    const rows = R.map((r) => {
      const tr = h("tr", { tabindex: "0", class: r.inUse ? "on" : null, "aria-label": `${r.label}: ${r.keys} of ${r.keysN} keys, ${r.steps} of ${r.stepsN} steps. Open its steps.` },
        h("td", null, h("span", { class: "apv-chn" }, r.label, r.inUse ? h("small", null, "in use") : null)),
        h("td", null, meter(r.keys, r.keysN)), h("td", null, meter(r.steps, r.stepsN)),
        h("td", { class: "n" }, state(r.ready ? "ok" : r.keys ? "part" : "off", r.ready ? "Ready" : r.keys ? "Partly" : "Not set")));
      const go = () => openSetup(r.id);
      tr.addEventListener("click", go);
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
      return tr;
    });
    return K.card({ id: "ready", title: "Channel readiness", span: 4, sub: `${R.filter((r) => r.ready).length}/${R.length} ready`,
      body: h("div", { class: "tw apv-tw" }, h("table", { class: "led apv-rt" },
        h("thead", null, h("tr", null, th("Channel"), th("Keys", "Names filled in .env for that channel (never the values)."), th("Steps", "Setup steps the brand's files already show done."), th("", null, true))),
        h("tbody", null, rows))),
      help: "Each channel's keys set and checked setup steps done. Only one channel is used at a time. Click a row for its steps." });
  }

  /* ------------------------------------------------------------ setup */
  function setupCard(d) {
    const box = h("div");
    const TABS = CH.map(([value, label]) => ({ value, label })).concat([{ value: "expose", label: "Your address" }]);
    let sub = null;
    const paint = (v) => {
      const steps = (d.checklists || {})[v] || [];
      const n = steps.filter((s) => s.done !== null && s.done !== undefined).length, done = steps.filter((s) => s.done === true).length;
      if (sub) sub.textContent = n ? `${done}/${n} done` : "";
      box.replaceChildren(...[
        h("ol", { class: "apv-steps" }, steps.map((s) => h("li", null, dot(s.done),
          h("div", null, h("p", null, s.text, s.link ? [" ", h("a", { href: s.link, target: "_blank", rel: "noopener noreferrer" }, "Open ↗")] : null),
            s.code ? codeBox(s.code) : null)))),
        v === "expose" && d.endpoint ? h("dl", { class: "kv apv-kv" },
          h("dt", null, "Slack"), h("dd", null, h("code", null, d.endpoint.paths.slack)),
          h("dt", null, "WhatsApp"), h("dd", null, h("code", null, d.endpoint.paths.whatsapp)),
          h("dt", null, "Teams, email links"), h("dd", null, h("code", null, d.endpoint.paths.links))) : null].filter(Boolean));
    };
    const first = S.setup || d.channel || "email";
    const seg = K.seg(TABS, first, (v) => { S.setup = v; paint(v); }, { small: true, label: "Set up" });
    const card = K.card({ id: "setup", title: "Set up a channel", span: 8, sub: " ", tools: [seg.el], body: box,
      help: "The exact steps. A filled dot: the brand's files already show that step done. A hollow ring: not yet. Grey: a step you do once outside this console. Full guide: docs/PERMISSIONS.md, section 11." });
    sub = card.querySelector(".k-sub");
    paint(first);
    card._pick = (v) => { S.setup = v; seg.set(v); paint(v); };
    return card;
  }

  /* ------------------------------------------------------------ who and keys */
  function whoCard(d) {
    const a = d.approvers || {};
    const none = (t = "nobody yet") => h("span", { class: "apv-none" }, t);
    const list = (xs) => (xs && xs.length ? xs.join(", ") : none());
    const row = (k, v, tipText) => { const dt = h("dt", null, k); if (tipText) K.tip(dt, tipText); return [dt, h("dd", null, v)]; };
    const n = (a.email || []).length + (a.link || []).length + (a.slack || []).length + (a.whatsapp ? +a.whatsapp || 1 : 0);
    return K.card({ id: "who", title: "Who may approve", span: 4, sub: `${n} allowed`,
      body: h("dl", { class: "kv apv-kv" },
        row("Email goes to", a.email_to || none("not set")),
        row("Replies from", list(a.email), "Only replies from these addresses count, and only when the mail server confirms the sender (DMARC or DKIM)."),
        row("Links", list(a.link), "Teams and email approve links."),
        row("Slack", list(a.slack)),
        row("WhatsApp", a.whatsapp ? `${a.whatsapp} (hashed)` : none()),
        a.unverified_sender_ok ? row("Unverified", K.chip("On · testing only", "attention")) : null),
      help: "From approvals.yaml. Anyone not on these lists is refused, and the refusal is logged. Addresses are masked." });
  }

  function keysCard(d) {
    const box = h("div");
    const paint = (c) => {
      const rows = (d.env || []).filter((r) => r.channel === c);
      box.replaceChildren(...[!d.env_exists ? h("p", { class: "apv-note" }, "No .env yet: ", h("code", null, d.env_file)) : null,
        h("div", { class: "tw apv-tw" }, h("table", { class: "led apv-kt" },
          h("thead", null, h("tr", null, th("Name"), th("Used for"), th("", null, true))),
          h("tbody", null, rows.map((r) => h("tr", null, h("td", null, h("code", null, r.name)), h("td", { class: "apv-what" }, r.what),
            h("td", { class: "n" }, state(r.set ? "ok" : "off", r.set ? "Set" : "Not set")))))))].filter(Boolean));
    };
    const first = S.ch || d.channel || "email";
    const seg = K.seg(CH.map(([value, label]) => ({ value, label })), first, (v) => { S.ch = v; paint(v); }, { small: true, label: "Channel" });
    paint(first);
    return K.card({ id: "keys", title: "Filled in .env", span: 6, tools: [seg.el], body: box,
      help: `Only whether each name is set in ${d.env_file}. Values never leave this computer and are never shown.` });
  }

  /* ------------------------------------------------------------ outbox and decisions */
  function activityCard(d) {
    const box = h("div");
    const by = new Map();
    for (const f of d.outbox) { const k = String(f.at || "").slice(0, 10); if (/^\d{4}-\d\d-\d\d$/.test(k)) by.set(k, (by.get(k) || 0) + 1); }
    const end = [...by.keys()].sort().pop() || new Date().toISOString().slice(0, 10);
    const rows = [];
    for (let i = 13; i >= 0; i--) { const iso = dates.add(end, -i); rows.push({ label: fmt.date(iso), value: by.get(iso) || 0 }); }
    const card = K.card({ id: "activity", title: "Outbox by day", span: 6, sub: `${d.outbox.length} files`, body: box,
      help: "Files the agent wrote to outputs/act/outbox per day over 14 days: emails, cards and batch records, sent or not." });
    if (!d.outbox.length) K.emptyState(box, { art: "inbox", title: "Outbox is empty" });
    else K.charts.vbars(box, rows, { fmt: (v) => fmt.num(v), height: 180, label: "Outbox files by day", labelCol: "Day", valueCol: "Files" });
    return card;
  }

  function outboxCard(d, ctx) {
    const box = h("div");
    const card = K.card({ id: "outbox", title: "Outbox", span: 12, sub: `${d.outbox.length}`, body: box,
      help: "outputs/act/outbox: every card and email the agent made, sent or not. Batch records map the email's numbers to tickets. Click a row to read it." });
    if (!d.outbox.length) { K.emptyState(box, { art: "inbox", title: "Empty while nothing is sent" }); return card; }
    const open = async (f) => {
      try {
        const r = await ctx.api("/api/approvals/outbox?name=" + encodeURIComponent(f.name));
        const c = r.content || {};
        window.UI.drawer({ title: f.name, sub: `${f.kind}${f.channel ? " · " + f.channel : ""} · ${when(f.at)}`,
          body(b) {
            b.append(h("div", { class: "apv" },
              c.subject && c.body ? emailView(c) : f.channel === "slack" && c.blocks ? slackView(c) : f.channel === "whatsapp" && (c.interactive || c.template) ? waView(c)
                : f.channel === "teams" && c.attachments ? teamsView(c) : null,
              h("details", { class: "apv-raw", open: !(c.subject || c.blocks || c.interactive || c.template || c.attachments) || null },
                h("summary", null, "The file"), h("pre", null, JSON.stringify(c, null, 2)))));
          } });
      } catch (e) { K.toast(e.message, "err"); }
    };
    const rows = d.outbox.slice(0, 40).map((f) => {
      const tr = h("tr", { tabindex: "0", "aria-label": `${f.name}. Open it.` },
        h("td", { class: "apv-when" }, when(f.at)), h("td", null, f.kind), h("td", null, f.channel || "—"),
        h("td", { class: "apv-fn" }, h("code", null, f.name)));
      tr.addEventListener("click", () => open(f));
      tr.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); open(f); } });
      return tr;
    });
    box.append(h("div", { class: "tw apv-tw apv-out" }, h("table", { class: "led" },
      h("thead", null, h("tr", null, th("When"), th("What"), th("Channel"), th("File"))), h("tbody", null, rows))));
    return card;
  }

  function callsCard(d) {
    const box = h("div", { class: "apv-calls" });
    const word = { approved: "Approved", rejected: "Rejected", edited: "Edited" };
    const color = { approved: "var(--pos)", rejected: "var(--neg)", edited: "var(--s5)" };
    const by = new Map();
    for (const x of d.history) { const k = x.call || x.decision; by.set(k, (by.get(k) || 0) + 1); }
    const card = K.card({ id: "calls", title: "Your calls", span: 4, body: box,
      help: "Every decision by call. Each one is saved as an eval case labelled with your call, so the agent is graded on what you would have done." });
    if (!d.history.length) { K.emptyState(box, { art: "calm", title: "No decisions yet" }); return card; }
    const ring = h("div");
    K.charts.donut(ring, [...by.entries()].map(([k, v]) => ({ name: word[k] || k, value: v, color: color[k] })),
      { center: fmt.pct((by.get("approved") || 0) / d.history.length).replace(/\.\d+%/, "%"), sub: "approved", fmt: (v) => fmt.num(v), size: 116, label: "Decisions by call" });
    box.append(ring, K.stats([{ label: "Eval cases", value: String((d.eval || {}).total || 0) },
      ...Object.entries((d.eval || {}).by_channel || {}).slice(0, 2).map(([k, v]) => ({ label: k, value: String(v) }))]));
    return card;
  }

  function historyCard(d) {
    const word = { approved: "Approved", rejected: "Rejected", edited: "Edited" };
    const box = h("div");
    const card = K.card({ id: "history", title: "Decisions", span: 8, sub: `${d.history.length}`, body: box, tools: [h("a", { class: "btn line sm", href: "#traces/evals" }, "Open evals")],
      help: "Every approve and reject from any channel or this console, newest first, from the decision ledger. Hover a change for your reason." });
    if (!d.history.length) { K.emptyState(box, { art: "inbox", title: "No decisions yet", action: { label: "Open Actions", href: "#actions" } }); return card; }
    box.append(h("div", { class: "tw apv-tw" }, h("table", { class: "led" },
      h("thead", null, h("tr", null, th("When"), th("Change"), th("Decision"), th("By"), th("Channel"), th("Sent", "How often this change went out, per channel."), th("Eval", "Saved as an eval case labelled with your call."))),
      h("tbody", null, d.history.map((x) => {
        const t = h("td", { class: "apv-chg" }, x.title);
        if (x.why) K.tip(t, { title: "Your reason", body: x.why });
        return h("tr", null, h("td", { class: "apv-when" }, x.at), t,
          h("td", null, state(x.decision === "approved" ? "ok" : "bad", word[x.call] || word[x.decision] || x.decision)),
          h("td", { class: "apv-by" }, x.by), h("td", null, x.channel),
          h("td", null, x.chips ? h("span", { class: "apv-chips" }, Object.entries(x.chips.channels || {}).map(([ch, c]) => K.chip(`${CHL[ch] || ch} ${c.n}×`, c.sent ? "neutral" : "line"))) : "—"),
          h("td", null, x.eval_case ? "Saved" : "—"));
      })))));
    return card;
  }

  function draw(el, d, ctx) {
    const reload = () => render(el, ctx);
    const setup = setupCard(d);
    const openSetup = (id) => { setup._pick(id); setup.scrollIntoView({ block: "start", behavior: "smooth" }); };
    el.replaceChildren(header(d, ctx, reload));
    K.layout(el, "approvals", [waitingCard(d), repliesCard(d, ctx, reload), previewCard(d), readyCard(d, openSetup), setup, whoCard(d),
      keysCard(d), activityCard(d), callsCard(d), historyCard(d), outboxCard(d, ctx)]);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "approvals", label: "Approval channels", icon: ICON, render, keywords: "email slack whatsapp teams approve reject outbox channel reply imap mailbox",
    about: "How the agent's changes reach you for a yes (email, Slack, WhatsApp or Teams), how your reply comes back (the agent reads its mailbox), what each message looks like, and what is still to set up. Nothing is sent while sending is off." });
})();
