/* Actions, retired into the Agent Board (PRD 21, section 1). The old Action Queue's tickets are cards on the board
   now (kind meta_action): approving or rejecting one still goes through the decision ledger. This file stays so old
   links (#actions, the Town's links, the "On the table" pill) keep working: it loads screens/board.js and board.css
   when the hub has not, and draws the board. The badge is the board's Proposed count. */
(() => {
  "use strict";
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="5" height="16" rx="1.5"/><rect x="9.5" y="4" width="5" height="11" rx="1.5"/><rect x="16" y="4" width="5" height="7" rx="1.5"/></svg>';
  let loading = null;

  function addCss(href) {
    if ([...document.querySelectorAll('link[rel="stylesheet"]')].some((l) => (l.getAttribute("href") || "").endsWith(href))) return;
    document.head.append(Object.assign(document.createElement("link"), { rel: "stylesheet", href }));
  }

  function ensureBoard() {
    if (window.AIB_BOARD) return Promise.resolve(window.AIB_BOARD);
    if (loading) return loading;
    addCss("screens/board.css");
    loading = new Promise((resolve, reject) => {
      const s = Object.assign(document.createElement("script"), { src: "screens/board.js", defer: true });
      s.onload = () => (window.AIB_BOARD ? resolve(window.AIB_BOARD) : reject(new Error("the board did not load")));
      s.onerror = () => { loading = null; reject(new Error("could not load the board")); };
      document.head.append(s);
    });
    return loading;
  }

  async function render(el, ctx) {
    try {
      const b = await ensureBoard();
      return b.render(el, ctx);
    } catch (e) {
      window.K.emptyState(el, { art: "inbox", title: "Could not open the board: " + e.message, action: { label: "Try again", onClick: () => render(el, ctx) } });
    }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "actions", label: "Board", icon: ICON, render,
    about: "Every proposal is a card on the Agent Board: approve, or reject with a reason the agent learns from. Nothing reaches the ad account without your yes.",
    badge: async (ctx) => {
      const d = await ((ctx && ctx.api) || window.UI.api)("/api/desk/board");
      return (d.counts && d.counts.proposed) || 0;
    },
  });
})();
