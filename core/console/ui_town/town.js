/* AI Blocks D2C Town: the Town screen (id "town"). The brand's agents live in a pixel town, one building each, and
   act out the Agent Board (PRD 21): when an agent posts a card or a card moves, that agent walks to the noticeboard on
   the square and the chat says what really happened ("Proposed: …", "Approved by you: …", "Done: …"). Every chat line
   comes from a card's own history in GET /api/desk/board (or, while that route is missing, from the Action Queue in
   /api/actions); the only other line is Bram's real data-pull time. No scripted replies. The HUD chips read
   /api/today, /api/signals and the overview, all read-only GETs: nothing here pulls paid data or changes anything.
   Links open the board, filtered to one agent: #board?agent=<board agent value>[,<value>…][&card=<card id>].

   People walk on the roads only: roads.js holds the walkable cells (sand roads, the plaza, door steps), and every
   walk is an A* path over those cells, kept to the middle of the road and smoothed only where the straight line stays
   on the road. Styles: town.css (tw- prefix). */
(() => {
  "use strict";
  const UI = window.UI || {};
  const fmt = UI.fmt || {};
  const MW = 1536, MH = 1024;
  const ART = "/town/art/";
  const reduce = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const money = (v) => (Number.isFinite(+v) && v !== null && v !== "" ? (fmt.inr ? fmt.inr(+v) : String(Math.round(v))) : "—");
  const num = (v, d = 2) => (Number.isFinite(+v) && v !== null ? (+v).toFixed(d) : "—");

  /* ---------------------------------------------------------------- sprites */
  const DIM = { adbuyer: [20, 26], bookworm: [19, 18], boxcrab: [19, 18], clerk: [18, 25], courier: [21, 28], crane: [20, 19], founder: [18, 27], foxlet: [16, 20], keeper: [18, 25], librarian: [15, 29], mayor: [19, 25], mole: [18, 17], mossy: [17, 17], moth: [18, 18], oracle: [20, 27], owl: [19, 20], painter: [20, 27], parrot: [20, 18], piggy: [17, 19], postie: [18, 27], scout: [20, 25], sheep: [18, 19], shop1: [19, 27], shop2: [17, 27], shop3: [18, 27], shop4: [19, 27], shop5: [20, 28], shop6: [24, 27], slime: [19, 19], watch: [19, 28] };
  const PET = { mossy: 1, piggy: 1, foxlet: 1, owl: 1, crane: 1, bookworm: 1, slime: 1, boxcrab: 1, parrot: 1, mole: 1, moth: 1, sheep: 1 };

  /* ---------------------------------------------------------------- the crew: one per agent in the console */
  // agent: the id in /api/desk/agents/overview (config.agents); go: the screen that does this agent's work.
  // bid: the board `agent` value used in #board?agent= when no card of theirs has been seen yet (BOARD_AGENT maps
  // every board value to one crew member).
  const CREW = [
    { id: "atlas", n: "Atlas", s: "mayor", pet: "mossy", petn: "Hexling", agent: "orchestrator", b: "hq", role: "Orchestrator", go: "#board", goN: "Agent Board",
      job: "Every finding from every agent comes to HQ. I rank it P0 to P4 by money at stake, brand risk, urgency and confidence." },
    { id: "remy", n: "Remy", s: "adbuyer", pet: "parrot", petn: "Blazcaw", agent: "meta_ads", b: "meta", role: "Meta Ads specialist", go: "#today", goN: "Meta Ads",
      job: "I judge every campaign, ad set and ad on real profit against break-even, then propose pauses and safe scale-ups." },
    { id: "juno", n: "Juno", s: "scout", pet: "mole", petn: "Burrowlens", agent: "google_ads", b: "google", role: "Google Ads specialist", go: "#google-overview", goN: "Google Ads",
      job: "I read Search, Shopping and Performance Max for search terms that spend and never sell." },
    { id: "penny", n: "Penny", s: "clerk", pet: "piggy", petn: "Coinbuck", agent: "store_commerce", b: "bank", role: "Store and profit specialist", go: "#profit", goN: "Profit & P&L",
      job: "I count what the brand really keeps after product cost, shipping, fees, returns and ads." },
    { id: "otto", n: "Otto", s: "keeper", pet: "boxcrab", petn: "Cratecrab", agent: null, b: "warehouse", role: "Stock and reorders", go: "#stock", goN: "Costs & Stock",
      job: "I make sure ads never sell what is not on the shelf, and plan reorders before you run out." },
    { id: "pip", n: "Pip", s: "postie", pet: "moth", petn: "Envelynx", agent: "retention_crm", b: "radio", role: "Retention and CRM specialist", go: "#ret-overview", goN: "Retention",
      job: "I turn first orders into second and third orders: email, SMS, WhatsApp and push, drafts only." },
    { id: "coco", n: "Coco", s: "painter", pet: "slime", petn: "Pigmentoad", agent: "creative_lab", b: "creative", role: "Creative Studio specialist", go: "#creative-static", goN: "Creative Studio",
      job: "I spot tired ads early and grow the next ones from what already earns." },
    { id: "wren", n: "Wren", s: "librarian", pet: "bookworm", petn: "Scrollapede", agent: null, b: "library", role: "Brand Brain keeper", go: "#brandbrain", goN: "Brand Brain",
      job: "I keep the brand's facts, offers and voice, and check every draft against them." },
    { id: "sable", n: "Sable", s: "oracle", pet: "foxlet", petn: "Oraquill", agent: "simulator_oracle", b: "observatory", role: "Simulator forecaster", go: "#simulator", goN: "Simulator",
      job: "I forecast every proposal at 30 and 90 days, as a range, and check myself against what really happened." },
    { id: "bram", n: "Bram", s: "watch", pet: "owl", petn: "Nocturnis", agent: null, b: "tower", role: "Always-on watch", go: "#control-center", goN: "Control Plane",
      job: "I check tracking, spend and data freshness all day, and only wake you for something urgent." },
    { id: "kit", n: "Kit", s: "courier", pet: "crane", petn: "Origrane", agent: "comms_agent", b: "hq", role: "Comms agent", go: "#board", goN: "Agent Board",
      job: "I carry one short ranked brief to you, and bring your yes or no back to the crew." },
    { id: "you", n: "You", s: "founder", pet: "sheep", petn: "Snoozebun", agent: null, b: "home", role: "The owner", go: "#board", goN: "Agent Board",
      job: "You make the calls. Nothing goes live without your yes." },
  ];
  const CR = Object.fromEntries(CREW.map((c) => [c.id, c]));
  const BID = { atlas: "orchestrator", remy: "meta_ads", juno: "google_ads", penny: "store_commerce", otto: "stock", pip: "retention",
    coco: "creative_strategist", wren: "coherence", sable: "simulator_oracle", bram: "watch", kit: "comms_agent" };
  /** which crew member a board card's `agent` (or kind/module) belongs to; order matters (first match wins) */
  const BOARD_AGENT = [
    ["kit", /comms|courier|notify/], ["atlas", /orchestr|atlas|plan_?next|planner/], ["sable", /simulat|oracle|forecast/],
    ["wren", /coheren|brand_?brain|voice|library/], ["otto", /stock|catalog|inventor|reorder|warehouse/],
    ["pip", /retention|crm|email|sms|whatsapp|klaviyo|push/], ["coco", /creative|influenc|ugc|landing|\blp\b|cro\b/],
    ["juno", /google|seo|aeo|search/], ["penny", /store|profit|commerce|finance|p&l|pnl|cogs/],
    ["bram", /watch|signal|tracking|always|sync|monitor/], ["remy", /meta|media|buyer|facebook|instagram|ads|daily/],
  ];
  const crewOf = (agent) => { const a = String(agent || "").toLowerCase(); const m = a && BOARD_AGENT.find(([, re]) => re.test(a)); return m ? m[0] : "atlas"; };

  /* What the town already said today, per brand. A return visit (or a restart) shows those lines at once and plays
     only what is new, so the round never starts over; a new day starts a new morning round. */
  const HEARD_KEY = "aib-town-heard";
  const dayKey = () => { const d = new Date(); return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`; };
  const beatKey = (b) => b.key || `${b.who}>${b.to || ""}:${b.say}`;
  function heardLoad(brand) {
    try {
      const h = JSON.parse(localStorage.getItem(HEARD_KEY) || "null");
      if (h && h.day === dayKey() && h.brand === brand && Array.isArray(h.lines)) {
        if (!Array.isArray(h.keys)) h.keys = h.lines.map((l) => l.key).filter(Boolean);
        if (!h.stages || typeof h.stages !== "object") h.stages = {};
        return h;
      }
    } catch (e) { /* a bad entry starts the day afresh */ }
    return { day: dayKey(), brand, lines: [], keys: [], stages: {} };
  }
  // lines: the last 60 for the chat; keys: every event already told today (so a busy day never replays); stages: the
  // last stage seen per card, for cards whose history is empty (the Action Queue fallback)
  function heardSave(h) {
    try {
      h.lines = h.lines.slice(-60); h.keys = (h.keys || []).slice(-400);
      const st = Object.entries(h.stages || {}); if (st.length > 300) h.stages = Object.fromEntries(st.slice(-300));
      localStorage.setItem(HEARD_KEY, JSON.stringify(h));
    } catch (e) { /* private window */ }
  }
  /** every line the town says also streams through the activity tape at the top of the app */
  const toTape = (beat, at) => {
    const c = CR[beat.who], to = beat.to && CR[beat.to];
    try { dispatchEvent(new CustomEvent("aib:tape", { detail: { at, href: beat.link || "#town", title: `${beat.whoN || c.n}${to ? " → " + to.n : ""}: ${beat.say}` } })); } catch (e) { /* old webview */ }
  };

  /* Buildings: the art box (for the sign and the click area) and where a click goes. A building with a crew member
     opens the Agent Board filtered to that agent; the two without one keep their screen. */
  const BLD = [
    { id: "store", n: "Online store", box: [205, 180, 480, 340], go: "#brand-overview" },
    { id: "hq", n: "Atlas HQ", box: [580, 145, 945, 375], crew: "atlas" },
    { id: "meta", n: "Meta Ads studio", box: [1080, 155, 1310, 335], crew: "remy" },
    { id: "google", n: "Google lighthouse", box: [1300, 280, 1485, 595], crew: "juno" },
    { id: "creative", n: "Creative greenhouse", box: [105, 390, 390, 612], crew: "coco" },
    { id: "lab", n: "Test lab", box: [430, 315, 595, 465], go: "#lp-builder" },
    { id: "library", n: "Library", box: [935, 325, 1110, 460], crew: "wren" },
    { id: "radio", n: "Radio tower", box: [845, 645, 990, 870], crew: "pip" },
    { id: "warehouse", n: "Warehouse", box: [85, 635, 425, 885], crew: "otto" },
    { id: "bank", n: "Bank", box: [540, 650, 795, 870], crew: "penny" },
    { id: "observatory", n: "Observatory", box: [1020, 675, 1180, 855], crew: "sable" },
    { id: "tower", n: "Watchtower", box: [80, 0, 195, 125], crew: "bram" },
    { id: "home", n: "Your home", box: [1305, 680, 1505, 855], go: "#board" },
  ];
  /* The Agent Board: a noticeboard on the square (art point = the foot of its posts), and the owner's house badge. */
  const BOARD_AT = [694, 514], HOUSE_PIN = [1405, 694];
  const LEVEL_TXT = {
    manual: "Manual: only a person moves cards. Your drag to Approved starts the work.",
    assist: "Assist: the orchestrator approves what the autonomy dial already allows. Everything else waits for you.",
    auto: "Auto: the orchestrator approves every card that passes the safety checks and limits. Launches still ask you.",
  };

  /* ---------------------------------------------------------------- roads: where people may walk */
  const R = window.TOWN_ROADS;
  let GRID = null, EDGE = null;
  function roads() {
    if (GRID || !R) return;
    GRID = new Uint8Array(R.cols * R.rows);
    R.rle.forEach((row, y) => {
      let v = +row[0], x = 0;
      for (const n of row.slice(2).split(",").map(Number)) {
        if (v) GRID.fill(1, y * R.cols + x, y * R.cols + x + n);
        x += n; v = 1 - v;
      }
    });
    // distance (in cells, capped at 3) to the nearest grass: walks keep to the middle of the road
    EDGE = new Uint8Array(GRID.length);
    for (let i = 0; i < GRID.length; i++) EDGE[i] = GRID[i] ? 3 : 0;
    for (let pass = 0; pass < 3; pass++) {
      for (let y = 0; y < R.rows; y++) for (let x = 0; x < R.cols; x++) {
        const i = y * R.cols + x;
        if (!GRID[i]) continue;
        let m = EDGE[i];
        for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
          const nx = x + dx, ny = y + dy;
          const e = nx < 0 || ny < 0 || nx >= R.cols || ny >= R.rows ? 0 : EDGE[ny * R.cols + nx];
          if (e + 1 < m) m = e + 1;
        }
        EDGE[i] = m;
      }
    }
  }
  const walkable = (cx, cy) => cx >= 0 && cy >= 0 && cx < R.cols && cy < R.rows && GRID[cy * R.cols + cx] === 1;
  const onRoadPx = (x, y) => { roads(); return !GRID || walkable(Math.floor(x / R.cell), Math.floor(y / R.cell)); };
  /** the road cell nearest an art point (a door, a spot on the plaza) */
  function snap(px, py) {
    const cx = Math.floor(px / R.cell), cy = Math.floor(py / R.cell);
    if (walkable(cx, cy)) return [cx, cy];
    for (let r = 1; r < 40; r++) {
      let best = null, bd = 1e9;
      for (let y = cy - r; y <= cy + r; y++) for (let x = cx - r; x <= cx + r; x++) {
        if (Math.max(Math.abs(x - cx), Math.abs(y - cy)) !== r || !walkable(x, y)) continue;
        const d = (x - cx) ** 2 + (y - cy) ** 2;
        if (d < bd) { bd = d; best = [x, y]; }
      }
      if (best) return best;
    }
    return [cx, cy];
  }
  const centre = (c) => [(c[0] + 0.5) * R.cell, (c[1] + 0.5) * R.cell];
  /** A* over road cells (8 ways, no corner cutting), with a cost for walking near the edge of the road */
  function astar(a, b) {
    const W = R.cols, N = GRID.length, start = a[1] * W + a[0], goal = b[1] * W + b[0];
    if (start === goal) return [a];
    const g = new Float32Array(N).fill(Infinity), from = new Int32Array(N).fill(-1), shut = new Uint8Array(N);
    const heap = [];   // [f, i] binary heap
    const push = (f, i) => { heap.push([f, i]); let k = heap.length - 1; while (k > 0) { const p = (k - 1) >> 1; if (heap[p][0] <= heap[k][0]) break; [heap[p], heap[k]] = [heap[k], heap[p]]; k = p; } };
    const pop = () => { const top = heap[0], last = heap.pop(); if (heap.length) { heap[0] = last; let k = 0; for (;;) { const l = 2 * k + 1, r = l + 1; let m = k; if (l < heap.length && heap[l][0] < heap[m][0]) m = l; if (r < heap.length && heap[r][0] < heap[m][0]) m = r; if (m === k) break; [heap[m], heap[k]] = [heap[k], heap[m]]; k = m; } } return top; };
    const hx = b[0], hy = b[1];
    const hcost = (i) => { const x = i % W, y = (i / W) | 0, dx = Math.abs(x - hx), dy = Math.abs(y - hy); return Math.max(dx, dy) + 0.414 * Math.min(dx, dy); };
    g[start] = 0; push(hcost(start), start);
    while (heap.length) {
      const [, i] = pop();
      if (shut[i]) continue;
      if (i === goal) break;
      shut[i] = 1;
      const x = i % W, y = (i / W) | 0;
      for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) {
        if (!dx && !dy) continue;
        const nx = x + dx, ny = y + dy;
        if (!walkable(nx, ny)) continue;
        if (dx && dy && (!walkable(x + dx, y) || !walkable(x, y + dy))) continue;
        const j = ny * W + nx;
        const step = (dx && dy ? 1.414 : 1) + (3 - EDGE[j]) * 0.9;
        const ng = g[i] + step;
        if (ng < g[j]) { g[j] = ng; from[j] = i; push(ng + hcost(j), j); }
      }
    }
    if (from[goal] < 0) return null;
    const out = [];
    for (let k = goal; k !== -1; k = from[k]) out.push([k % W, (k / W) | 0]);
    return out.reverse();
  }
  /** a straight line between two cells that stays on the road and off its very edge */
  function clear(a, b) {
    const n = Math.max(Math.abs(b[0] - a[0]), Math.abs(b[1] - a[1])) * 2;
    for (let k = 0; k <= n; k++) {
      const x = Math.round(a[0] + (b[0] - a[0]) * k / n), y = Math.round(a[1] + (b[1] - a[1]) * k / n);
      if (!walkable(x, y) || EDGE[y * R.cols + x] < 2) return false;
    }
    return true;
  }
  /** art points from one art point to another, along the roads only */
  function route(from, to) {
    roads();
    if (!GRID) return [to];
    const a = snap(from[0], from[1]), b = snap(to[0], to[1]);
    const cells = astar(a, b);
    if (!cells) return [centre(b)];
    const keep = [cells[0]];
    let i = 0;
    while (i < cells.length - 1) {   // string-pulling: skip ahead while the straight line stays on the road
      let j = cells.length - 1;
      while (j > i + 1 && !clear(cells[i], cells[j])) j--;
      keep.push(cells[j]); i = j;
    }
    return keep.slice(1).map(centre);
  }

  /* ---------------------------------------------------------------- the world: actors on the art */
  function Town(stage) {
    this.stage = stage; this.layer = stage.querySelector(".tw-actors"); this.actors = []; this.alive = true; this.speed = 1;
    this.last = performance.now();
    const loop = (now) => {
      if (!this.alive) return;
      if (!stage.isConnected) { this.alive = false; return; }
      const dt = Math.min(0.25, (now - this.last) / 1000) * this.speed; this.last = now;
      if (!document.hidden) for (const a of this.actors) a.tick(dt);
      requestAnimationFrame(loop);
    };
    requestAnimationFrame(loop);
  }
  Town.prototype.add = function (sprite, x, y, o = {}) { const a = new Actor(this, sprite, x, y, o); this.actors.push(a); return a; };

  function Actor(town, sprite, x, y, o) {
    this.t = town; this.sprite = sprite; this.x = x; this.y = y; this.speed = o.speed || 70; this.path = []; this.done = null; this.dir = 1;
    const d = DIM[sprite] || [18, 26], k = 2 * (PET[sprite] ? 0.72 : 1);
    const el = document.createElement(o.tap ? "button" : "div");
    if (o.tap) { el.type = "button"; el.setAttribute("aria-label", o.label || sprite); }
    el.className = "tw-actor idle" + (o.tap ? " tap" : "") + (PET[sprite] ? " pet" : "");
    el.style.width = (d[0] * k / MW * 100) + "%";
    el.innerHTML = '<span class="tw-bub" aria-hidden="true"></span><span class="tw-body"><img alt="" src="' + ART + "s/" + sprite + '.png" width="' + d[0] + '" height="' + d[1] + '" draggable="false"></span><span class="tw-shadow"></span>' + (o.tag ? '<span class="tw-tag">' + esc(o.tag) + "</span>" : "");
    town.layer.appendChild(el);
    this.el = el; this.bub = el.firstChild; this.zb = PET[sprite] ? 4 : 10;
    this.place();
  }
  Actor.prototype.place = function () {
    this.el.style.left = (this.x / MW * 100) + "%";
    this.el.style.top = (this.y / MH * 100) + "%";
    this.el.style.zIndex = String(Math.round(this.y) + this.zb);
  };
  Actor.prototype.face = function (d) { this.dir = d; this.el.classList.toggle("flip", d < 0); };
  /** walk along the given art points (already on the road) */
  Actor.prototype.go = function (pts) {
    this.path = pts.slice();
    if (reduce || !this.path.length) {
      const l = this.path[this.path.length - 1]; if (l) { this.x = l[0]; this.y = l[1]; }
      this.path = []; this.place(); return sleep(30);
    }
    this.el.classList.add("walk"); this.el.classList.remove("idle");
    return new Promise((res) => { this.done = res; });
  };
  /** walk to an art point by the roads */
  Actor.prototype.walk = function (to) { return this.go(route([this.x, this.y], to)); };
  Actor.prototype.tick = function (dt) {
    if (this.lead) {   // a pet trots a little behind its person, along the person's own footsteps (so on the road)
      const L = this.lead;
      let tx = L.x - L.dir * 26, ty = L.y + 4;
      const tr = L.trail || [];
      if (tr.length) {
        let need = 26, px = L.x, py = L.y; tx = px; ty = py;
        for (let k = tr.length - 1; k >= 0 && need > 0; k--) {
          const sx = tr[k][0], sy = tr[k][1], seg = Math.hypot(px - sx, py - sy);
          if (seg >= need) { tx = px + (sx - px) * need / seg; ty = py + (sy - py) * need / seg; need = 0; }
          else { need -= seg; tx = sx; ty = sy; px = sx; py = sy; }
        }
      } else if (!onRoadPx(tx, ty)) { tx = L.x; ty = L.y; }
      const dx = tx - this.x, dy = ty - this.y, d = Math.hypot(dx, dy);
      if (d > 2) {
        const sp = Math.max(40, d * 3) * dt;
        if (Math.abs(dx) > 1) this.face(dx < 0 ? -1 : 1);
        this.x += dx / d * Math.min(sp, d); this.y += dy / d * Math.min(sp, d);
        this.el.classList.add("walk"); this.el.classList.remove("idle");
      } else { this.el.classList.remove("walk"); this.el.classList.add("idle"); if (L.dir !== this.dir) this.face(L.dir); }
      this.place(); return;
    }
    if (!this.path.length) return;
    const t = this.path[0], dx = t[0] - this.x, dy = t[1] - this.y, dist = Math.hypot(dx, dy), step = this.speed * dt;
    if (Math.abs(dx) > 1) this.face(dx < 0 ? -1 : 1);
    if (dist <= step) { this.x = t[0]; this.y = t[1]; this.path.shift(); }
    else { this.x += dx / dist * step; this.y += dy / dist * step; }
    // footsteps for a following pet
    const tr = this.trail || (this.trail = []), last = tr[tr.length - 1];
    if (!last || Math.hypot(this.x - last[0], this.y - last[1]) > 4) { tr.push([this.x, this.y]); if (tr.length > 40) tr.shift(); }
    this.place();
    if (!this.path.length) { this.el.classList.remove("walk"); this.el.classList.add("idle"); const d = this.done; this.done = null; if (d) d(); }
  };
  Actor.prototype.say = function (text, ms) {
    const b = this.bub; ms = ms || Math.min(5200, 1600 + String(text).length * 34);
    b.textContent = text; b.classList.remove("below"); b.style.marginLeft = "0px"; b.classList.add("on");
    this.el.classList.add("talking");
    const stg = this.t.stage;
    requestAnimationFrame(() => {
      const r = b.getBoundingClientRect(), S = stg.getBoundingClientRect(); let sh = 0;
      if (r.left < S.left + 6) sh = S.left + 6 - r.left; else if (r.right > S.right - 6) sh = S.right - 6 - r.right;
      if (sh) b.style.marginLeft = sh + "px";
      if (r.top < S.top + 4) b.classList.add("below");
    });
    clearTimeout(this._t);
    this._t = setTimeout(() => { b.classList.remove("on"); this.el.classList.remove("talking"); }, ms / this.t.speed);
    return sleep(ms / this.t.speed + 160);
  };

  /* ---------------------------------------------------------------- data: read-only GETs, nothing that pulls */
  const get = (api, p, fresh) => api(p, fresh ? { fresh: true } : undefined).catch(() => null);
  /** the HUD and roster numbers (the same local reads the rest of the console uses; none of them starts a pull) */
  async function loadHud(api) {
    const [brand, today, signals, agents, overview, sync] = await Promise.all([
      get(api, "/api/brand"), get(api, "/api/today"), get(api, "/api/signals"), get(api, "/api/desk/agents/overview"),
      get(api, "/api/desk/brand/overview?pulse=later"), get(api, "/api/desk/sync/status"),
    ]);
    return { brand, today, signals, agents, overview, sync };
  }
  /** The Agent Board as {cards, level, source}. Falls back to the Action Queue while GET /api/desk/board is missing. */
  async function loadBoard(api, fresh) {
    const b = normBoard(await get(api, "/api/desk/board", fresh));
    if (b) return b;
    return fromActions(await get(api, "/api/actions", fresh));
  }
  const STAGE = { proposed: "proposed", proposal: "proposed", waiting: "proposed", new: "proposed", open: "proposed",
    approved: "approved", approve: "approved", executing: "executing", running: "executing", in_progress: "executing",
    done: "done", executed: "done", applied: "done", complete: "done", completed: "done", rejected: "rejected", reject: "rejected", declined: "rejected" };
  const stageOf = (v) => STAGE[String(v || "").toLowerCase().replace(/[\s-]+/g, "_")] || null;
  const numOr = (v) => (v === null || v === undefined || v === "" || !Number.isFinite(+v) ? null : +v);
  const timeOf = (v) => { if (v === null || v === undefined || v === "") return null; const t = typeof v === "number" ? (v < 1e12 ? v * 1000 : v) : Date.parse(v); return Number.isFinite(t) ? t : null; };
  /** one card in a fixed shape, whatever small differences the board's JSON has */
  function normCard(c, stageHint) {
    if (!c || typeof c !== "object") return null;
    const id = String(c.id || c.card_id || c.ticket_id || c.dedupe_key || "");
    if (!id) return null;
    const hist = Array.isArray(c.history) ? c.history : Array.isArray(c.events) ? c.events : [];
    const per = String(c.money_period || c.money_per || c.period || "").toLowerCase();
    const res = c.result;
    return {
      id, agent: String(c.agent || c.specialist_id || c.desk || c.source || c.kind || c.module || ""),
      title: String(c.title || c.name || [c.action, c.entity].filter(Boolean).join(" ") || c.kind || "a card").trim(),
      stage: stageOf(c.stage || c.column || c.status) || stageHint || "proposed",
      money: numOr(c.money_at_stake != null ? c.money_at_stake : c.gp_at_stake),
      per: /month|mo\b|30/.test(per) ? "month" : /day/.test(per) ? "day" : /week/.test(per) ? "week" : "",
      result: typeof res === "string" ? res : (res && typeof res === "object" && typeof (res.result || res.summary) === "string" ? (res.result || res.summary) : ""),
      ask: c.explain && c.explain.headline ? String(c.explain.headline).trim() : "",
      at: timeOf(c.created_at || c.posted_at || c.at || c.ts),
      history: hist.filter((e) => e && typeof e === "object").map((e) => ({
        at: timeOf(e.at || e.ts || e.time || e.when), by: String(e.by || e.actor || e.who || ""),
        from: stageOf(e.from) || (e.from ? String(e.from) : null), to: stageOf(e.to || e.stage) || (e.to || e.stage ? String(e.to || e.stage) : null),
        note: String(e.note || e.text || e.comment || (typeof e.result === "string" ? e.result : "") || "").trim(),
        type: String(e.type || e.kind || e.event || "").toLowerCase(),
      })),
    };
  }
  function normBoard(d) {
    if (!d || typeof d !== "object" || d.error) return null;
    const src = d.board && typeof d.board === "object" && !Array.isArray(d.board) ? d.board : d;
    let raw = null;
    if (Array.isArray(d)) raw = d.map((c) => [c]);
    else if (Array.isArray(d.board)) raw = d.board.map((c) => [c]);
    else if (Array.isArray(src.cards)) raw = src.cards.map((c) => [c]);
    else if (Array.isArray(src.items)) raw = src.items.map((c) => [c]);
    else if (src.columns && typeof src.columns === "object") {
      raw = [];
      for (const [k, v] of Object.entries(src.columns)) for (const c of (Array.isArray(v) ? v : (v && v.cards) || [])) raw.push([c, stageOf(k)]);
    }
    if (!raw) return null;
    const lvRaw = src.level || src.automation || src.automation_level || (src.settings && src.settings.level) || d.level || "";
    const lv = String(typeof lvRaw === "object" && lvRaw ? lvRaw.level || "" : lvRaw).toLowerCase();
    return { cards: raw.map(([c, h]) => normCard(c, h)).filter(Boolean), level: LEVEL_TXT[lv] ? lv : null, source: "board" };
  }
  /** the Action Queue as cards: no history (so no times), the stage from its status, money per month */
  function fromActions(d) {
    const items = (d && Array.isArray(d.items)) ? d.items : [];
    const cards = [];
    for (const it of items) {
      const stage = stageOf(it.status);
      if (!stage) continue;
      const c = normCard({ id: it.ticket_id || it.id, agent: it.specialist_id || it.desk || it.source || "meta_ads",
        title: it.title || [it.action, it.entity].filter(Boolean).join(" "), stage, money_at_stake: it.gp_at_stake || null, money_period: "month" });
      if (c) cards.push(c);
    }
    return { cards, level: null, source: d ? "actions" : null };
  }
  const waitingCards = (B) => ((B && B.cards) || []).filter((c) => c.stage === "proposed");

  /* ---------------------------------------------------------------- beats: every line is a real board event */
  const clip = (s, n = 90) => { s = String(s || "").replace(/\s+/g, " ").trim().replace(/[.]+$/, ""); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
  const stake = (c) => (c.money ? ` — ${money(c.money)}${c.per ? "/" + c.per : ""} at stake` : "");
  const OWNER = /^(|you|owner|founder|me|user|human|person)$/i;
  /** who moved a card: the owner (Kit carries your answer), a teammate by name, the orchestrator, or an agent */
  function mover(by) {
    const b = String(by || "").trim();
    if (OWNER.test(b) || /^(owner|founder)\b/i.test(b)) return { who: "kit", name: "you" };
    if (/orchestr|atlas|^auto|^system|^board/i.test(b)) return { who: "atlas", name: "the orchestrator" };
    const crew = /^[a-z_]+$/.test(b) && BOARD_AGENT.find(([, re]) => re.test(b));
    if (crew) return { who: crew[0], name: CR[crew[0]].n };
    return { who: "kit", name: b.split("@")[0] };
  }
  /** the board link for one crew member: the board `agent` values seen on their cards (else their usual one) */
  function boardHref(crewId, B, cardId) {
    if (crewId === "you") return "#board";
    const seen = [...new Set(((B && B.cards) || []).filter((c) => c.agent && crewOf(c.agent) === crewId).map((c) => c.agent))];
    const ids = seen.length ? seen : [BID[crewId] || crewId];
    return `#board?agent=${ids.map(encodeURIComponent).join(",")}${cardId ? "&card=" + encodeURIComponent(cardId) : ""}`;
  }
  /** one card's history as beats: who walks to the board and what they say there */
  function cardBeats(c, B, prevStage) {
    const crew = crewOf(c.agent), out = [], t = clip(c.title);
    const base = { link: boardHref(crew, B, c.id), linkN: "Board", walk: "board", card: c.id };
    const say = (who, text, at, k, extra) => out.push(Object.assign({}, base, { who, say: text, at, key: `board:${c.id}:${k}` }, extra || {}));
    c.history.forEach((e, i) => {
      const k = `${i}:${e.to || e.type || "note"}`;
      const m = mover(e.by);
      const named = m.who === "kit" && m.name !== "you" ? { whoN: m.name } : {};
      if (/comment|note/.test(e.type) || (!e.to && e.note)) {
        if (e.note) say(m.who, `On “${clip(c.title, 50)}”: ${clip(e.note, 120)}.`, e.at, k, named);
        return;
      }
      if (!e.to && e.type === "posted") {     // a new card: its plain headline when it has one, asked as a question or stated
        const ask = c.ask ? clip(c.ask, 140) : t, q = /\?$/.test(ask);
        say(crew, q ? `${ask}${c.money ? stake(c) + "." : ""}` : `Proposed: ${ask}${stake(c)}.`, e.at, k, { to: "you" });
        return;
      }
      if (!e.to) return;
      const toCrew = crew === m.who ? {} : { to: crew };
      if (e.to === "proposed") say(crew, `${e.from ? "Back to proposed" : "Proposed"}: ${t}${stake(c)}.`, e.at, k, { to: "you" });
      else if (e.to === "approved" && e.from === "executing") say(crew, `Couldn't finish: ${t}${e.note ? " — " + clip(e.note, 100) : ""}.`, e.at, k, { to: "atlas" });
      else if (e.to === "approved") say(m.who, `Approved by ${m.name}: ${t}${m.who === "atlas" && e.note ? " — " + clip(e.note, 80) : ""}.`, e.at, k, toCrew);
      else if (e.to === "executing") say(crew, `Executing: ${t}.`, e.at, k);
      else if (e.to === "done") say(crew, `Done: ${clip(e.note || c.result || c.title, 110)}.`, e.at, k, { to: "you" });
      else if (e.to === "rejected") say(m.who, `Rejected by ${m.name}: ${t}${e.note ? " — “" + clip(e.note, 90) + "”" : ""}.`, e.at, k, toCrew);
      else say(crew, `Moved to ${e.to}: ${t}.`, e.at, k);
    });
    if (!c.history.length) {   // no history (the Action Queue fallback): the card itself, and any stage change seen since
      if (c.stage === "proposed" && (!prevStage || prevStage === "proposed")) say(crew, `Proposed: ${t}${stake(c)}.`, c.at, "posted", { to: "you" });
      else if (prevStage && prevStage !== c.stage) {
        if (c.stage === "approved") say("kit", `Approved: ${t}.`, null, "approved", { to: crew });
        else if (c.stage === "rejected") say("kit", `Rejected: ${t}.`, null, "rejected", { to: crew });
        else if (c.stage === "executing") say(crew, `Executing: ${t}.`, null, "executing");
        else if (c.stage === "done") say(crew, `Done: ${clip(c.result || c.title, 110)}.`, null, "done", { to: "you" });
      }
    }
    return out;
  }
  const startOfDay = () => { const d = new Date(); d.setHours(0, 0, 0, 0); return d.getTime(); };
  const hhmm = (t) => `${String(t.getHours()).padStart(2, "0")}:${String(t.getMinutes()).padStart(2, "0")}`;
  /** Today's beats, oldest first: board events from today (undated ones count as this morning's, at most the five with
     the most money at stake), and Bram's last data pull. `stages`: the last stage seen per card (cards without history). */
  function script(D, stages) {
    const B = D.board || { cards: [] }, S = [], t0 = startOfDay();
    for (const c of B.cards) for (const b of cardBeats(c, B, stages && stages[c.id])) if (b.at == null || b.at >= t0) S.push(b);
    if (S.filter((b) => b.at == null && /:posted$/.test(b.key)).length > 5) {
      const keep = new Set(B.cards.filter((c) => c.stage === "proposed").sort((a, b) => (b.money || 0) - (a.money || 0)).slice(0, 5).map((c) => `board:${c.id}:posted`));
      for (let i = S.length - 1; i >= 0; i--) if (S[i].at == null && /:posted$/.test(S[i].key) && !keep.has(S[i].key)) S.splice(i, 1);
    }
    const sy = D.sync;
    const intra = sy && sy.intraday;
    const metaSrc = sy && sy.sources && sy.sources.meta;
    const syncTimes = [sy && sy.last_refreshed, intra && intra.today_as_of, metaSrc && metaSrc.live_status_at, metaSrc && metaSrc.today_live_at]
      .map((v) => ({ raw: v, ts: timeOf(v) })).filter((x) => x.ts != null);
    const latestSync = syncTimes.sort((a, b) => b.ts - a.ts)[0] || null;
    const isStale = !!(sy && sy.stale && (!intra || intra.stale));
    if (latestSync && latestSync.ts >= t0) {
      S.push({ who: "bram", key: `bram:sync@${latestSync.raw}`, at: latestSync.ts,
        say: `Data synced at ${hhmm(new Date(latestSync.ts))}.${isStale ? " Needs refresh." : ""}`,
        link: "#control-center", linkN: "Sync" });
    }
    S.sort((a, b) => (a.at == null ? (b.at == null ? 0 : -1) : b.at == null ? 1 : a.at - b.at));
    return S;
  }

  /* ---------------------------------------------------------------- the screen */
  /** an art point moved onto the nearest road cell's centre: everyone stands and waits on the road too */
  function onRoad(p) { roads(); return GRID ? centre(snap(p[0], p[1])) : p; }
  function doorOf(b) { const d = (R && R.doors && R.doors[b]) || null; return onRoad(d ? [d[0], d[1] + 6] : [768, 560]); }
  const SPOTS = {   // where each one stands when at home (on the road outside their door)
    atlas: doorOf("hq"), kit: onRoad([800, 430]), remy: doorOf("meta"), juno: doorOf("google"), penny: doorOf("bank"), otto: doorOf("warehouse"),
    pip: doorOf("radio"), coco: doorOf("creative"), wren: doorOf("library"), sable: doorOf("observatory"), you: doorOf("home"), bram: [126, 112],
  };
  // free spots in front of the noticeboard (so two people never stand on one pixel)
  const MEET = { board: [[684, 548], [714, 556], [660, 560], [700, 588], [730, 600], [668, 596]].map(onRoad) };

  function hud(D) {
    const k = (D.today && D.today.kpis) || {}, be = D.brand && D.brand.breakeven_roas, sig = D.signals || {};
    const n = waitingCards(D.board).length;
    const ov = (D.overview && D.overview.overall) || {};
    const chip = (label, val, cls, go) => `<a class="tw-chip ${cls || ""}" href="${go}"><span>${esc(label)}</span><b class="num">${esc(val)}</b></a>`;
    return chip("Calls waiting", D.board && D.board.source ? String(n) : "—", n ? "hot" : "", "#board") +
      chip("Kept after ads, 30d", money(ov.profit_after_all_ads), +ov.profit_after_all_ads < 0 ? "neg" : "pos", "#profit") +
      chip("Meta ROAS", be ? `${num(k.roas)} / ${num(be, 1)}` : num(k.roas), +k.roas < +be ? "neg" : "", "#today") +
      chip("Tracking", sig.score != null ? `${sig.score}/100` : "—", sig.status === "BLOCK_SCALE" ? "warn" : "", "#signals") +
      chip("Data to", (D.brand && D.brand.data_to) || "—", "", "#control-center");
  }

  /** the noticeboard: a wooden board on two posts with one paper per open card (red pin = waiting for a yes) */
  function boardArt(B) {
    const open = ((B && B.cards) || []).filter((c) => c.stage === "proposed" || c.stage === "approved" || c.stage === "executing")
      .sort((a, b) => (a.stage === "proposed" ? 0 : 1) - (b.stage === "proposed" ? 0 : 1));
    const slots = [[4, 6], [10, 7], [16, 6], [5, 11], [11, 12], [17, 11]];
    const papers = open.slice(0, slots.length).map((c, i) => {
      const [x, y] = slots[i];
      return `<rect x="${x}" y="${y}" width="5" height="4" fill="#fffdf7"/><rect x="${x}" y="${y + 3}" width="5" height="1" fill="#e5dcc4"/><rect x="${x + 2}" y="${y}" width="1" height="1" fill="${c.stage === "proposed" ? "#d9473b" : "#6a3df0"}"/>`;
    }).join("");
    return `<svg viewBox="0 0 26 24" shape-rendering="crispEdges" aria-hidden="true">
      <rect x="3" y="17" width="2" height="7" fill="#5c3d20"/><rect x="21" y="17" width="2" height="7" fill="#5c3d20"/>
      <rect x="0" y="0" width="26" height="3" fill="#a5492f"/><rect x="0" y="0" width="26" height="1" fill="#c9633f"/><rect x="1" y="3" width="24" height="15" fill="#7a5530"/>
      <rect x="2" y="4" width="22" height="13" fill="#d9b277"/><rect x="2" y="4" width="22" height="1" fill="#c79d60"/>${papers}
      <rect x="1" y="17" width="24" height="1" fill="#5c3d20"/></svg>`;
  }

  async function render(page, ctx) {
    roads();
    const theme = () => (document.documentElement.getAttribute("data-theme") === "dark" ? "night" : "day");
    page.classList.add("tw");
    page.innerHTML = `
      <div class="tw-top">
        <div class="tw-hud" id="tw-hud"><span class="tw-chip ghost">Loading town…</span></div>
        <div class="tw-ctl">
          <a class="tw-btn go" href="#board">Open Board</a>
        </div>
      </div>
      <div class="tw-main">
        <div class="tw-stage" id="tw-stage" role="group" aria-label="The town: your agents at work. Click a building or a person to see their cards on the board.">
          <img class="tw-art day" src="${ART}day-1536.webp" srcset="${ART}day-960.webp 960w, ${ART}day-1536.webp 1536w" sizes="(max-width: 900px) 100vw, 70vw" alt="" draggable="false">
          <img class="tw-art night" src="${ART}night-1536.webp" srcset="${ART}night-960.webp 960w, ${ART}night-1536.webp 1536w" sizes="(max-width: 900px) 100vw, 70vw" alt="" draggable="false" loading="lazy">
          <div class="tw-spots">${BLD.map((b) => `<a class="tw-spot" data-b="${b.id}" href="${b.go || "#board"}" style="--x0:${b.box[0]};--y0:${b.box[1]};--x1:${b.box[2]};--y1:${b.box[3]}" aria-label="${esc(b.n)}"><span class="tw-sign">${esc(b.n)}</span></a>`).join("")}</div>
          <div class="tw-actors">
            <a class="tw-board" id="tw-board" href="#board" style="--bx:${BOARD_AT[0]};--by:${BOARD_AT[1]};z-index:${BOARD_AT[1] + 6}" aria-label="Agent Board">${boardArt(null)}<span class="tw-sign">Agent Board</span></a>
          </div>
          <a class="tw-house" id="tw-house" href="#board" style="--bx:${HOUSE_PIN[0]};--by:${HOUSE_PIN[1]}" hidden aria-label="Cards waiting for your yes"><b class="num">0</b><span>waiting</span></a>
          <div class="tw-caption" id="tw-caption" aria-live="polite"></div>
        </div>
        <aside class="tw-log" aria-label="Town chat">
          <div class="tw-log-h"><b>Town chat</b><span id="tw-log-n">live from your board</span></div>
          <ol class="tw-lines" id="tw-lines"></ol>
        </aside>
      </div>
      <div class="tw-crew" id="tw-crew" aria-label="The crew"></div>`;
    const $ = (s) => page.querySelector(s);
    const stage = $("#tw-stage"), lines = $("#tw-lines"), cap = $("#tw-caption"), boardEl = $("#tw-board"), house = $("#tw-house");
    const town = new Town(stage);
    const A = {};
    let D = { board: null }, running = false, stop = false, heard = null;
    for (const c of CREW) {
      const [x, y] = SPOTS[c.id];
      const a = town.add(c.s, x, y, { tap: true, label: `${c.n}, ${c.role}: open their cards on the board`, tag: c.n });
      a.crew = c; A[c.id] = a;
      a.el.addEventListener("click", () => { location.hash = boardHref(c.id, D.board); });
      if (c.pet && c.id !== "bram") { const ok = onRoadPx(x - 24, y + 4), p = town.add(c.pet, ok ? x - 24 : x, ok ? y + 4 : y); p.lead = a; }
    }
    A.bram.el.classList.add("on-tower");

    // the board's tooltip: the automation level and what is on it
    const boardTip = () => {
      const B = D.board, cards = (B && B.cards) || [];
      const n = (s) => cards.filter((c) => c.stage === s).length;
      const lvl = B && B.level ? LEVEL_TXT[B.level] : B && B.source === "actions" ? "The board isn't running yet: these are the Action Queue's calls." : "Automation level: not reported.";
      const counts = B && B.source ? ` ${n("proposed")} waiting for a yes · ${n("approved") + n("executing")} under way · ${n("done")} done.` : "";
      return { head: "Agent Board" + (B && B.level ? ` · ${B.level[0].toUpperCase()}${B.level.slice(1)}` : ""), line: lvl + counts };
    };
    const tipOK = !!(UI.hover && UI.tip && UI.tip.text);
    if (tipOK) UI.hover(boardEl, () => { const t = boardTip(); return UI.tip.text(t.head, t.line); });
    const paintBoard = () => {
      const B = D.board, t = boardTip();
      boardEl.innerHTML = boardArt(B) + `<span class="tw-sign">${esc(t.head)}</span>`;
      if (!tipOK) boardEl.title = `${t.head}. ${t.line}`;
      boardEl.setAttribute("aria-label", `${t.head}. ${t.line}`);
      const w = waitingCards(B).length;
      house.hidden = !w;
      house.querySelector("b").textContent = String(w);
      house.title = `${w} card${w === 1 ? "" : "s"} waiting for your yes`;
      house.setAttribute("aria-label", house.title);
      page.querySelectorAll(".tw-spot[data-b]").forEach((el) => { const b = BLD.find((x) => x.id === el.dataset.b); if (b && b.crew) el.href = boardHref(b.crew, B); });
    };

    // the crew roster under the map
    const said = {};
    function roster() {
      const cfg = Object.fromEntries((((D && D.agents && D.agents.config) || {}).agents || []).map((x) => [x.id, x]));
      const cards = (D.board && D.board.cards) || [];
      $("#tw-crew").innerHTML = CREW.map((c) => {
        const ag = c.agent && cfg[c.agent];
        const state = ag ? (ag.enabled ? (ag.autonomy === "ask" ? "asks first" : ag.autonomy) : "off") : (c.id === "you" ? "you decide" : "on");
        const mine = c.id === "you" ? waitingCards(D.board).length : cards.filter((x) => crewOf(x.agent) === c.id && x.stage !== "done" && x.stage !== "rejected").length;
        return `<button class="tw-mate" type="button" data-id="${c.id}">
          <img class="px" src="${ART}hd/${c.s}.png" alt="" width="40" height="52">
          <span class="tw-mate-t"><b>${esc(c.n)}</b><span>${esc(ag ? ag.name : c.role)}</span></span>
          <span class="tw-mate-s ${state === "off" ? "off" : ""}">${esc(ag ? ag.schedule || state : state)}${mine ? ` · ${mine} ${c.id === "you" ? "waiting" : "open"}` : ""}</span>
          <span class="tw-mate-last" data-last="${c.id}">${esc(said[c.id] || c.job)}</span>
        </button>`;
      }).join("");
      $("#tw-crew").querySelectorAll(".tw-mate").forEach((b) => b.addEventListener("click", () => card(CR[b.dataset.id])));
    }
    roster();

    // a person's card: who they are, what they did on the board today, and the links to their cards and their screen
    function card(c) {
      const old = page.querySelector(".tw-card"); if (old) old.remove();
      const mine = [...lines.querySelectorAll(`li[data-who="${c.id}"] .tw-say`)].map((x) => x.textContent).slice(-4);
      const el = document.createElement("div");
      el.className = "tw-card"; el.setAttribute("role", "dialog"); el.setAttribute("aria-label", c.n);
      el.innerHTML = `<button class="tw-x" type="button" aria-label="Close">✕</button>
        <div class="tw-card-h"><img class="px" src="${ART}hd/${c.s}.png" alt="" width="58" height="76"><img class="px pet" src="${ART}hd/${c.pet}.png" alt="" width="44" height="44">
          <div><b>${esc(c.n)}</b><span>${esc(c.role)}</span><small>with ${esc(c.petn)}</small></div></div>
        <p>${esc(c.job)}</p>
        ${mine.length ? `<h4>Today on the board</h4><ul>${mine.map((m) => `<li>${esc(m)}</li>`).join("")}</ul>` : ""}
        <div class="tw-card-go"><a class="tw-btn go" href="${esc(boardHref(c.id, D.board))}">${c.id === "you" ? "Open the board" : "Their cards on the board"} →</a>${c.go !== "#board" ? `<a class="tw-btn" href="${c.go}">Open ${esc(c.goN)}</a>` : ""}</div>`;
      stage.appendChild(el);
      el.querySelector(".tw-x").addEventListener("click", () => el.remove());
    }

    // the chat log beside the map
    function logLine(beat, old) {
      const c = CR[beat.who] || CR.atlas, to = beat.to && CR[beat.to];
      const li = document.createElement("li");
      li.dataset.who = beat.who;
      let t = new Date(beat.t || (beat.at != null ? beat.at : Date.now()));
      if (!Number.isFinite(t.getTime())) t = new Date();
      if (!old && heard) {
        heard.lines.push({ who: beat.who, whoN: beat.whoN, to: beat.to, say: beat.say, link: beat.link, linkN: beat.linkN, key: beatKey(beat), t: t.toISOString() });
        heard.keys.push(beatKey(beat));
        heardSave(heard);
      }
      toTape(beat, t.toISOString());
      li.innerHTML = `<img class="px" src="${ART}hd/${c.s}.png" alt="" width="26" height="34">
        <div><span class="tw-who"><b>${esc(beat.whoN || c.n)}</b>${to ? ` <i>→ ${esc(to.n)}</i>` : ""}<time>${hhmm(t)}</time></span>
        <span class="tw-say">${esc(beat.say)}</span>${beat.link ? ` <a href="${esc(beat.link)}">${esc(beat.linkN || "Open")} →</a>` : ""}</div>`;
      // follow the newest line, unless the reader has scrolled up to read an older one
      const atEnd = lines.scrollHeight - lines.scrollTop - lines.clientHeight < 40;
      lines.appendChild(li);
      while (lines.children.length > 60) lines.firstChild.remove();
      if (atEnd) lines.scrollTo({ top: lines.scrollHeight, behavior: reduce || old ? "auto" : "smooth" });
      said[beat.who] = beat.say;
      const last = page.querySelector(`[data-last="${beat.who}"]`); if (last) last.textContent = beat.say;
    }

    const isHeard = (b) => !!heard && (heard.keys.includes(beatKey(b)) || heard.lines.some((l) => l.key === beatKey(b)));
    /** play the given beats (default: all of today's, as a replay). Lines already in the chat are acted, not repeated.
        Beats marked quick join the chat at once (a busy day plays only its newest moves). */
    async function playRound(beats) {
      if (running || !D.board) return;
      running = true; stop = false;
      if (!Array.isArray(beats)) beats = script(D, heard && heard.stages);
      for (const beat of beats) {
        if (stop || !page.isConnected) break;
        const a = A[beat.who] || A.atlas;
        if (beat.quick) { if (!isHeard(beat)) logLine(beat); continue; }
        if (beat.walk && beat.who !== "bram") {
          const spots = MEET[beat.walk] || [doorOf(beat.walk)];
          const taken = Object.values(A).filter((x) => x !== a).map((x) => x.x + "," + x.y);
          const dest = spots.find((p) => !taken.includes(p[0] + "," + p[1])) || spots[0];
          cap.textContent = `${(CR[beat.who] || CR.atlas).n} heads to the Agent Board…`;
          await a.walk(dest);
        }
        if (beat.to && A[beat.to] && beat.to !== "bram") { const b = A[beat.to]; a.face(b.x < a.x ? -1 : 1); b.face(a.x < b.x ? -1 : 1); }
        else if (beat.walk === "board") a.face(BOARD_AT[0] < a.x ? -1 : 1);
        cap.textContent = "";
        if (beat.walk === "board") { boardEl.classList.remove("pin"); void boardEl.offsetWidth; boardEl.classList.add("pin"); }
        if (!isHeard(beat)) logLine(beat);
        await a.say(beat.say);
      }
      // everyone heads home along the roads
      await Promise.all(CREW.filter((c) => c.id !== "bram").map((c) => A[c.id].walk(SPOTS[c.id])));
      running = false;
    }
    // walking speed follows the speed button (the loop already scales time)

    // idle life between rounds: a few people stroll the roads, without words (every line in this town is a real event)
    const IDLE = ["remy", "penny", "coco", "otto", "pip", "wren", "juno"];
    (async function idle() {
      await sleep(9000);
      while (page.isConnected) {
        if (!running && !document.hidden) {
          const who = IDLE[Math.floor(Math.random() * IDLE.length)];
          const a = A[who], home = SPOTS[who];
          const plaza = onRoad([[700, 560], [830, 560], [765, 640], [765, 480]][Math.floor(Math.random() * 4)]);
          await a.walk(plaza);
          if (!running) await sleep(2200);
          if (!running) await a.walk(home);
        }
        await sleep(4000 + Math.random() * 5000);
      }
    })();

    // theme: the art follows day and night
    const syncArt = () => stage.dataset.mode = theme();
    syncArt();
    new MutationObserver(syncArt).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

    // the data, then today's board plays on its own
    const show = () => {
      $("#tw-hud").innerHTML = hud(D);
      paintBoard();
      roster();
      const nb = waitingCards(D.board).length;
      $("#tw-log-n").textContent = `${(D.brand && D.brand.name) || "Your brand"} · ${nb} waiting for a yes`;
    };
    /** remember each card's stage (for cards without history) once its beats are known */
    const noteStages = () => { if (!heard || !D.board) return; for (const c of D.board.cards) heard.stages[c.id] = c.stage; heardSave(heard); };
    const playNew = (wait, { instant = false } = {}) => {
      const fresh = script(D, heard.stages).filter((b) => !isHeard(b));
      noteStages();
      if (instant) fresh.forEach((b) => { b.quick = true; });
      else fresh.forEach((b, i) => { if (i < fresh.length - 12) b.quick = true; });
      if (!fresh.length && !heard.lines.length && D.board && D.board.source) {   // a quiet day so far: the board's real state, once
        const n = waitingCards(D.board).length;
        fresh.push({ who: "atlas", quick: instant, key: `board:quiet@${dayKey()}`, say: n ? `${n} card${n === 1 ? "" : "s"} waiting for your yes.` : "Board is clear today.", link: "#board", linkN: "Board" });
      }
      if (fresh.length) {
        if (instant) {
          for (const b of fresh) if (!isHeard(b)) logLine(b);
        } else {
          setTimeout(() => playRound(fresh), wait);
        }
      }
      return fresh.length;
    };
    const [hd, bd] = await Promise.all([loadHud(ctx.api), loadBoard(ctx.api)]);
    if (!page.isConnected) return;
    D = Object.assign({}, hd, { board: bd });
    heard = heardLoad(String((D.brand && (D.brand.id || D.brand.name)) || ""));
    // Drop superseded Bram stale lines when fresh intraday/live data is present
    const syNow = D.sync;
    const freshSyncNow = !!(syNow && (!syNow.stale || (syNow.intraday && !syNow.intraday.stale)));
    if (freshSyncNow && heard && Array.isArray(heard.lines)) {
      const beforeN = heard.lines.length;
      heard.lines = heard.lines.filter((l) => !(l.who === "bram" && /stale now|Needs refresh/i.test(String(l.say || ""))));
      if (heard.lines.length !== beforeN) heardSave(heard);
    }
    for (const l of heard.lines) logLine(l, true);   // what was already said today, at once
    for (const l of heard.lines) if (l.say) said[l.who] = l.say;
    show();
    // Already pulled today: load straight into chat immediately, no replay animation
    playNew(0, { instant: true });
    // while the town is open, new board moves join the chat as they happen: the board (a local file read) once a
    // minute, the HUD numbers every five minutes or right after a sync. Never faster, never a pull.
    let ticks = 0;
    const recheck = async (all) => {
      if (!page.isConnected || running || document.hidden) return;
      const [hd2, bd2] = await Promise.all([all ? loadHud(ctx.api) : null, loadBoard(ctx.api, true)]);
      if (!page.isConnected) return;
      if (hd2) Object.assign(D, hd2);
      if (bd2 && bd2.source) D.board = bd2;
      show();
      playNew(0);
    };
    const onSynced = () => recheck(true);
    addEventListener("aib:live-synced", onSynced);
    (async function watch() {
      while (page.isConnected) { await sleep(60000); ticks++; await recheck(ticks % 5 === 0); }
      removeEventListener("aib:live-synced", onSynced);
    })();
  }

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 20h18M5 20V10l4-3 4 3v10M13 20v-7l3-2 3 2v7M8 13h2M8 16h2"/></svg>';
  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "town", label: "Town", icon: ICON, render, keywords: "town agents crew map board cards chat",
    about: "Your agents at work: each one walks to the Agent Board when it posts a card or a card moves, and the chat says what really happened. Click a building or a person to see their cards." });
  window.AIB_TOWN = { route, script, onRoad, spots: () => ({ SPOTS, MEET }), normBoard, fromActions, cardBeats, crewOf, boardHref };   // for tests
})();
