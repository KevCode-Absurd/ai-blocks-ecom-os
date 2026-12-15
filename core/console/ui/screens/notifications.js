/* Settings, Notifications panel: what reaches the owner, and when (core/alwayson/notifications.py).
   window.NotificationsPanel(api) returns the panel; settings.js puts it in its Notifications card.
   Three groups: the one morning brief, the few alerts allowed between briefs, and the hands-free data refresh.
   Below them: preview the brief (plain wording in seconds, or written by the AI in about a minute; never sent),
   the last messages in the outbox and the owner's last decisions.
   Reads GET /api/desk/notifications. Writes POST /api/desk/notifications/save and /preview (owner). Styles: screens/notifications.css (ntf-). */
(() => {
  "use strict";
  const { h } = window.UI;
  const toast = (m, k, o) => window.UI.toast(m, k, o);
  const STATUS = { sent: "Sent", pending: "Waiting", for_brief: "In the brief", in_brief: "In the brief", failed: "Failed", held: "Held", dead: "Gave up" };
  const KIND = { brief: "Morning brief", alert: "Alert", reply: "Answer", note: "Note" };

  // label: a string, or [label when on, label when off] so the words follow the switch
  function sw(on, label, onChange) {
    const input = h("input", { type: "checkbox", role: "switch" });
    input.checked = !!on;
    const words = (v) => (Array.isArray(label) ? label[v ? 0 : 1] : label);
    const txt = h("span", null, words(on));
    input.addEventListener("change", () => { txt.textContent = words(input.checked); onChange(input.checked); });
    return h("label", { class: "sw ntf-sw" }, input, h("i", { "aria-hidden": "true" }), txt);
  }
  function time(v, label, onChange) {
    const i = h("input", { class: "field sm ntf-time num", type: "time", value: v || "", "aria-label": label });
    i.addEventListener("change", () => onChange(i.value));
    return i;
  }
  // a bounded count or time: a slider that shows its value (PRD 26), feeding the same setting
  function range(v, min, max, step, label, f, onChange) {
    const box = h("span", { class: "ntf-range" });
    window.UI.charts.slider(box, { min, max, step, value: Math.max(min, Math.min(max, +v || min)), label, fmt: f, onChange: (x) => onChange(Math.round(x)) });
    return box;
  }
  const mins = (m) => (m < 60 ? `${m} min` : m % 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m / 60} h`);
  const when = (s) => String(s || "").replace("T", " ").slice(0, 16);
  const help = (t) => (window.K && window.K.help ? window.K.help(t) : null);
  const lbl = (t, tipText) => h("span", null, t, help(tipText));

  function NotificationsPanel(api) {
    const wrap = h("div", { class: "ntf-wrap" });
    window.UI.skeleton(wrap, 4);
    let D = null, S = null;
    const saveBtn = h("button", { type: "button", class: "btn primary sm", "data-role": "owner", disabled: true }, "Save");
    const touch = () => { saveBtn.disabled = false; };
    const set = (path, v) => { let o = S; const k = path.split("."); for (const p of k.slice(0, -1)) o = o[p]; o[k[k.length - 1]] = v; touch(); };
    const previewBox = h("div", { class: "ntf-prev", hidden: true });

    const load = async () => {
      try { D = await api("/api/desk/notifications"); S = JSON.parse(JSON.stringify(D.settings)); saveBtn.disabled = true; draw(); }
      catch (e) { wrap.replaceChildren(h("p", { class: "ntf-small" }, "Could not load the notification settings", help(e.message))); }
    };

    saveBtn.addEventListener("click", async () => {
      saveBtn.disabled = true;
      try {
        const r = await api("/api/desk/notifications/save", { method: "POST", body: S });
        toast(r.brief_timer_moved ? `Saved. The morning brief now goes at ${r.settings.brief.at}.` : "Saved.", "ok");
        await load();
      } catch (e) { toast(e.message, "err", { ms: 7000 }); saveBtn.disabled = false; }
    });

    async function preview(ai, btn) {
      btn.disabled = true; btn.setAttribute("aria-busy", "true");
      toast(ai ? "Writing the brief, about a minute. Not sent." : "Building the preview. Not sent.");
      try {
        const r = await api("/api/desk/notifications/preview", { method: "POST", body: { ai } });
        const fr = h("iframe", { class: "ntf-frame", title: "Morning brief preview", sandbox: "" });
        fr.srcdoc = r.html;
        previewBox.hidden = false;
        previewBox.replaceChildren(
          h("div", { class: "ntf-prev-h" }, h("b", null, r.subject), h("span", { class: "ntf-small" },
            `${r.items} items, ${r.asks} need a yes. Preview only, not sent.`)),
          fr);
        fr.addEventListener("load", () => { try { fr.style.height = Math.min(1400, fr.contentDocument.body.scrollHeight + 32) + "px"; } catch { /* sandboxed */ } });
        previewBox.scrollIntoView({ behavior: "smooth", block: "start" });
      } catch (e) { toast(e.message, "err", { ms: 7000 }); }
      finally { btn.disabled = false; btn.removeAttribute("aria-busy"); }
    }

    function group(title, line, ...rows) {
      return h("section", { class: "ntf-g" }, h("header", null, h("b", null, title, help(line))), h("div", { class: "ntf-rows" }, rows));
    }
    const row = (label, ...ctl) => h("div", { class: "ntf-row" }, h("span", { class: "ntf-l" }, label), h("span", { class: "ntf-c" }, ctl));

    function draw() {
      const b = S.brief, r = S.refresh;
      const [qa, qb] = String(S.quiet_hours || "22:00-08:00").split("-");
      const brief = group("Morning brief", "One message a day: yesterday's numbers, today so far, and the changes waiting for your yes.",
        row("Send the brief", sw(b.on, ["On", "Off"], (v) => set("brief.on", v))),
        row("Time", time(b.at, "Brief time", (v) => set("brief.at", v))),
        row(lbl("Changes that need a yes", "Numbered, so you can reply YES 1 3 or NO 2."), sw(b.include_changes, "Include them, numbered", (v) => set("brief.include_changes", v))));
      const alerts = group("Alerts between briefs", "Only what cannot wait for the morning. Answers to your own questions always go.",
        ...D.alerts.map((a) => row(a.label, sw(S.alerts[a.key], ["On", "Off"], (v) => set("alerts." + a.key, v)))),
        row("At most", range(S.max_alerts_per_day, 0, 10, 1, "Alerts a day", (v) => `${v} a day`, (v) => set("max_alerts_per_day", v))),
        row("Quiet hours", time(qa, "Quiet from", (v) => set("quiet_hours", `${v}-${S.quiet_hours.split("-")[1] || "08:00"}`)), h("span", { class: "ntf-small" }, "to"),
          time(qb, "Quiet until", (v) => set("quiet_hours", `${S.quiet_hours.split("-")[0] || "22:00"}-${v}`))),
        row("Wake me in quiet hours", sw(S.wake_me, ["Yes, if urgent", "No, hold till morning"], (v) => set("wake_me", v))));
      const refresh = group("Data refresh", "Reads only yesterday and today, read-only. Longer ranges come from saved data.",
        row("Refresh on its own", sw(r.on, ["On", "Off"], (v) => set("refresh.on", v))),
        row("Every", h("select", { class: "field sm ntf-sel", "aria-label": "Refresh every", onchange: (e) => set("refresh.every_hours", parseInt(e.target.value, 10)) },
          [1, 2, 3, 4, 6, 12].map((n) => h("option", { value: String(n), selected: n === r.every_hours || null }, n === 1 ? "hour" : `${n} hours`))),
          h("span", { class: "ntf-small" }, "from"), time(r.from, "Refresh from", (v) => set("refresh.from", v)),
          h("span", { class: "ntf-small" }, "to"), time(r.to, "Refresh until", (v) => set("refresh.to", v))),
        row(lbl("When the app opens", "Refresh if the last pull is older than this."),
          range(r.on_open_if_older_min, 5, 1440, 5, "Older than", mins, (v) => set("refresh.on_open_if_older_min", v))),
        row(lbl("Weekly re-check", "Meta credits late sales to the click day, so last week can change."), sw(r.recheck_week, "Re-read last 7 days each Monday", (v) => set("refresh.recheck_week", v))));

      // the two previews share one menu; neither is ever sent
      const prev = window.K.menuBtn({ label: "Preview", items: [
        { label: "Preview the brief", hint: "Plain wording, in seconds. Never sent.", onClick: () => preview(false, prev) },
        { label: "Preview as the AI writes it", hint: "About a minute. Never sent.", onClick: () => preview(true, prev) },
      ] });
      prev.dataset.role = "owner";

      const msgs = D.messages.length ? h("table", { class: "ntf-t" },
        h("thead", null, h("tr", null, ["When", "What", "Subject", "Status"].map((x) => h("th", null, x)))),
        h("tbody", null, D.messages.map((m) => h("tr", null,
          h("td", { class: "num" }, when(m.sent_at || m.created_at)), h("td", null, KIND[m.kind] || m.kind),
          h("td", { class: "ntf-subj", title: m.text }, m.subject || m.text), h("td", null, STATUS[m.status] || m.status)))))
        : h("p", { class: "ntf-small" }, "No messages yet.");
      const dec = D.decisions.length ? h("ul", { class: "ntf-dec" }, D.decisions.map((d) => h("li", null,
        h("span", { class: "ntf-tag " + d.event }, d.event === "approved" ? "Yes" : "No"), h("span", { class: "num ntf-small" }, d.day),
        h("span", null, d.id), d.reason ? h("span", { class: "ntf-why" }, "“" + d.reason + "”") : null)))
        : h("p", { class: "ntf-small" }, "No replies yet.", help("Each yes or no, with your reason, is kept here and in the agent's memory."));

      wrap.replaceChildren(
        D.saved ? null : h("p", { class: "ntf-warn" }, "Not saved yet: messages go out one by one.", help("Save once to switch to the morning brief.")),
        h("div", { class: "ntf-grid" }, brief, alerts, refresh),
        h("div", { class: "ntf-act" }, saveBtn, prev, help("A preview is never sent. Sending stays as set on the Agent screen.")),
        previewBox,
        h("details", { class: "ntf-more" }, h("summary", null, "Last messages and decisions"),
          h("div", { class: "ntf-grid two" },
            h("section", { class: "ntf-g" }, h("header", null, h("b", null, "Last messages")), msgs),
            h("section", { class: "ntf-g" }, h("header", null, h("b", null, "Your last decisions")), dec))));
    }
    load();
    return wrap;
  }
  window.NotificationsPanel = NotificationsPanel;
})();
