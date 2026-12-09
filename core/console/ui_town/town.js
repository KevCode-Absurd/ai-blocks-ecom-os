/* AI Blocks D2C Town: the Town screen (id "town"). The brand's agents live in a pixel town, one building each, and
   play out this morning's real work in front of you: the night watch reports, the profit keeper closes the numbers,
   each specialist walks its finding to Atlas HQ, the forecaster prices it, Atlas ranks it, and Kit carries the brief
   home. Every line comes from the same APIs as the rest of the console (/api/actions, /api/today, /api/signals,
   /api/stock, /api/desk/...). Nothing here changes anything: links open the screen that does.

   People walk on the roads only: roads.js holds the walkable cells (sand roads, the plaza, door steps), and every
   walk is an A* path over those cells, kept to the middle of the road and smoothed only where the straight line stays
   on the road. Styles: town.css (tw- prefix). */
(() => {
  "use strict";
  const UI = window.UI || {};
  const fmt = UI.fmt || {};
  const MW = 1536, MH = 1024;
  const ART = "art/";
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
  const CREW = [
    { id: "atlas", n: "Atlas", s: "mayor", pet: "mossy", petn: "Hexling", agent: "orchestrator", b: "hq", role: "Orchestrator", go: "#agent-os", goN: "Agent Command",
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
    { id: "kit", n: "Kit", s: "courier", pet: "crane", petn: "Origrane", agent: "comms_agent", b: "hq", role: "Comms agent", go: "#actions", goN: "Actions",
      job: "I carry one short ranked brief to you, and bring your yes or no back to the crew." },
    { id: "you", n: "You", s: "founder", pet: "sheep", petn: "Snoozebun", agent: null, b: "home", role: "The owner", go: "#actions", goN: "Actions",
      job: "You make the calls. Nothing goes live without your yes." },
  ];
  const CR = Object.fromEntries(CREW.map((c) => [c.id, c]));

  /* What the town already said today, per brand. A return visit (or a restart) shows those lines at once and plays
     only what is new, so the round never starts over; a new day starts a new morning round. */
  const HEARD_KEY = "aib-town-heard";
  const dayKey = () => { const d = new Date(); return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`; };
  const beatKey = (b) => b.key || `${b.who}>${b.to || ""}:${b.say}`;
  function heardLoad(brand) {
    try {
      const h = JSON.parse(localStorage.getItem(HEARD_KEY) || "null");
      if (h && h.day === dayKey() && h.brand === brand && Array.isArray(h.lines)) return h;
    } catch (e) { /* a bad entry starts the day afresh */ }
    return { day: dayKey(), brand, lines: [] };
  }
  function heardSave(h) { try { h.lines = h.lines.slice(-60); localStorage.setItem(HEARD_KEY, JSON.stringify(h)); } catch (e) { /* private window */ } }
  /** every line the town says also streams through the activity tape at the top of the app */
  const toTape = (beat, at) => {
    const c = CR[beat.who], to = beat.to && CR[beat.to];
    try { dispatchEvent(new CustomEvent("aib:tape", { detail: { at, href: beat.link || "#town", title: `${c.n}${to ? " → " + to.n : ""}: ${beat.say}` } })); } catch (e) { /* old webview */ }
  };

  /* Buildings: the art box (for the sign and the click area) and the screen it opens. */
  const BLD = [
    { id: "store", n: "Online store", box: [205, 180, 480, 340], go: "#brand-overview" },
    { id: "hq", n: "Atlas HQ", box: [580, 145, 945, 375], go: "#agent-os" },
    { id: "meta", n: "Meta Ads studio", box: [1080, 155, 1310, 335], go: "#today" },
    { id: "google", n: "Google lighthouse", box: [1300, 280, 1485, 595], go: "#google-overview" },
    { id: "creative", n: "Creative greenhouse", box: [105, 390, 390, 612], go: "#creative-static" },
    { id: "lab", n: "Test lab", box: [430, 315, 595, 465], go: "#lp-builder" },
    { id: "library", n: "Library", box: [935, 325, 1110, 460], go: "#brandbrain" },
    { id: "radio", n: "Radio tower", box: [845, 645, 990, 870], go: "#ret-overview" },
    { id: "warehouse", n: "Warehouse", box: [85, 635, 425, 885], go: "#stock" },
    { id: "bank", n: "Bank", box: [540, 650, 795, 870], go: "#profit" },
    { id: "observatory", n: "Observatory", box: [1020, 675, 1180, 855], go: "#simulator" },
    { id: "tower", n: "Watchtower", box: [80, 0, 195, 125], go: "#control-center" },
    { id: "home", n: "Your home", box: [1305, 680, 1505, 855], go: "#actions" },
  ];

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

  /* ---------------------------------------------------------------- data: one read of everything the round needs */
  async function load(api) {
    const get = (p) => api(p).catch(() => null);
    const [brand, actions, today, signals, stock, agents, overview, pulse, ret, google, creative, sync, agent] = await Promise.all([
      get("/api/brand"), get("/api/actions"), get("/api/today"), get("/api/signals"), get("/api/stock"),
      get("/api/desk/agents/overview"), get("/api/desk/brand/overview?pulse=later"), get("/api/desk/brand/overview/pulse"),
      get("/api/desk/ret/state"), get("/api/desk/google/state"), get("/api/desk/meta-ops/creative-read"), get("/api/desk/sync/status"),
      get("/api/agent"),
    ]);
    return { brand, actions, today, signals, stock, agents, overview, pulse, ret, google, creative, sync, agent };
  }
  const short = (name) => {   // "BL - TOF - New Video Ads - Scale test - 18/11" -> "New Video Ads - Scale test"
    let s = String(name || "").replace(/^(BL|AL|PL)\s*[-–]\s*/i, "").replace(/^(TOF|MOF|BOF)\s*[-–]\s*/i, "");
    s = s.replace(/\s*[-–]\s*\d{1,2}\/\d{1,2}(\/\d{2,4})?$/, "");
    return s.length > 46 ? s.slice(0, 44) + "…" : s;
  };
  const owner = (it) => {   // which crew member raised an action
    const a = String((it && (it.specialist_id || it.desk || it.source || "")) || "").toLowerCase();
    if (/google/.test(a)) return "juno";
    if (/store|profit/.test(a)) return "penny";
    if (/creative/.test(a)) return "coco";
    if (/ret|crm/.test(a)) return "pip";
    return "remy";
  };
  const pri = (it, i) => it.priority || (["P0", "P1", "P2", "P3"][Math.min(i, 3)]);

  /** The morning round as a list of beats: who walks where, who says what, and where to read more. */
  function script(D) {
    const S = [];
    const be = D.brand && D.brand.breakeven_roas;
    const k = (D.today && D.today.kpis) || {};
    const ov = (D.overview && D.overview.overall) || {};
    const sig = D.signals || {};
    const items = waiting(D).slice(0, 3);
    const loop = (D.agents && D.agents.loop) || {};
    // 1. the night watch
    if (sig.status) {
      const prob = (sig.problems || [])[0];
      S.push({ who: "bram", say: `Tracking check: ${sig.score}/100${sig.status === "BLOCK_SCALE" ? ". No scaling until it's fixed" : ""}.`, link: "#signals", linkN: "Signals" });
      if (prob) S.push({ who: "bram", say: `${prob.title}.`, to: "atlas", link: "#signals", linkN: "Signals" });
    }
    if (D.sync && D.sync.last_refreshed) S.push({ who: "bram", key: `bram:sync@${D.sync.last_refreshed}`, say: `Data pulled ${D.sync.minutes_since_last != null ? Math.round(D.sync.minutes_since_last) + " min ago" : "today"}. ${D.sync.stale ? "It's stale." : "All fresh."}`, link: "#control-center", linkN: "Sync" });
    // 2. the profit keeper closes the numbers
    if (Number.isFinite(+ov.store_revenue)) {
      S.push({ who: "penny", walk: "hq", say: `Last 30 days: ${money(ov.store_revenue)} in store sales, ${money(ov.profit_after_all_ads)} kept after all ads.`, to: "atlas", link: "#profit", linkN: "Profit" });
      if (Number.isFinite(+k.roas) && be) S.push({ who: "penny", say: `Meta ROAS ${num(k.roas)} against break-even ${num(be, 1)}. ${k.roas < be ? "Below the line." : "Above the line."}`, to: "atlas", link: "#profit", linkN: "Profit" });
    }
    // 3. each finding walks to HQ, gets a forecast and a rank
    let simWalked = false;
    items.forEach((it, i) => {
      const who = owner(it);
      const p = pri(it, i);
      const what = it.action === "pause" ? `Pause “${short(it.entity)}”` : it.title ? short(it.title) : `${it.action} ${short(it.entity)}`;
      const why = it.roas_window != null && it.breakeven_roas ? `ROAS ${num(it.roas_window)} vs break-even ${num(it.breakeven_roas, 1)}` : (it.why || "").split(".")[0];
      S.push({ who, walk: "hq", say: `${what}. ${why}.`, to: "atlas", link: "#actions", linkN: "Actions", item: it });
      if (it.sim_note || it.money) {
        if (!simWalked) { S.push({ who: "atlas", say: "Sable, how does this play out?", to: "sable" }); simWalked = true; }
        S.push({ who: "sable", walk: simWalked && i === 0 ? "hq" : null, say: it.sim_note ? it.sim_note.replace(/^Simulator:\s*/, "").split(";")[0] + "." : `About ${it.money}.`, to: "atlas", link: "#simulator", linkN: "Simulator" });
      }
      S.push({ who: "atlas", say: `${p}. ${it.money ? it.money.replace(/^About /, "About ") : "On the list"}. Into the brief.`, link: "#actions", linkN: "Actions" });
    });
    if (!items.length) S.push({ who: "atlas", say: "Nothing waits for a yes this morning.", link: "#actions", linkN: "Actions" });
    // 4. the specialists talk to each other
    const cr = D.creative && (D.creative.top_actions || [])[0];
    if (cr) {
      S.push({ who: "coco", walk: "meta", say: `${cr.title.replace(/'/g, "“").replace(/“([^“]*)“/, "“$1”")}.`, to: "remy", link: "#creative-static", linkN: "Creative" });
      S.push({ who: "remy", say: "Send them over. They go live as paused drafts.", to: "coco", link: "#launch", linkN: "Launch" });
    }
    if (D.stock && D.stock.configured === false) {
      S.push({ who: "otto", walk: "meta", say: "No stock file yet, so I can't see sold-out sizes.", to: "remy", link: "#stock", linkN: "Stock" });
      S.push({ who: "remy", say: "Then I can't stop ads on empty shelves. Flagging it.", to: "otto" });
    } else if (D.stock && D.stock.configured) {
      S.push({ who: "otto", walk: "meta", say: "Stock is in. I'll shout if an ad sells a sold-out size.", to: "remy", link: "#stock", linkN: "Stock" });
    }
    if (D.google && D.google.status === "not_connected") S.push({ who: "juno", walk: "hq", say: "Google Ads isn't connected yet. Nothing to read.", to: "atlas", link: "#control-center", linkN: "Connect" });
    const pu = D.pulse || {};
    if (pu.coherence && pu.coherence.audited) {
      S.push({ who: "wren", walk: "creative", say: `Ads, pages and emails disagree in ${pu.coherence.open_mismatches} places, ${pu.coherence.critical_flags} critical.`, to: "coco", link: "#coherence", linkN: "Coherence" });
      S.push({ who: "coco", say: "Show me. I'll fix the copy before the next sprint.", to: "wren" });
    } else if (pu.brand_brain) S.push({ who: "wren", say: `Brand Brain: ${pu.brand_brain.score}/100, ${pu.brand_brain.files_ok} of ${pu.brand_brain.files_total} files.`, link: "#brandbrain", linkN: "Brand Brain" });
    if (D.ret && D.ret.connections) {
      const any = ["klaviyo", "whatsapp", "onesignal"].some((x) => D.ret.connections[x] && D.ret.connections[x].ready);
      S.push({ who: "pip", walk: "library", say: any ? "Flows are connected. Drafting this week's win-back." : "Klaviyo, WhatsApp and push aren't connected. I can draft, not read.", to: "wren", link: "#ret-overview", linkN: "Retention" });
      if (pu.brand_brain) S.push({ who: "wren", say: `The voice is ready: ${pu.brand_brain.score}/100. Write away.`, to: "pip", link: "#brandbrain", linkN: "Brand Brain" });
    }
    // 5. the brief goes home
    const n = waiting(D).length;
    S.push({ who: "atlas", say: n ? `Kit, ${n} call${n > 1 ? "s" : ""} for the 9am brief. P0 first.` : "Kit, a quiet brief today.", to: "kit" });
    S.push({ who: "kit", walk: "home", say: n ? `Your brief: ${n} call${n > 1 ? "s" : ""}, ranked by money at stake.` : "All quiet. Nothing needs you.", to: "you", link: "#actions", linkN: "Actions" });
    S.push({ who: "you", say: n ? "Let me look." : "Back to the product.", link: "#actions", linkN: "Actions" });
    if (loop.calibration && Number.isFinite(+loop.calibration.accuracy_pct)) S.push({ who: "sable", say: `Last check: my forecasts were ${Math.round(loop.calibration.accuracy_pct)}% accurate. I'm adjusting.`, link: "#agent-os", linkN: "Agents" });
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
  // a free spot next to someone at a building (so two people never stand on one pixel)
  const MEET = Object.fromEntries(Object.entries({ hq: [[735, 410], [800, 410], [705, 445], [830, 445], [765, 470]], meta: [[1170, 362], [1235, 362]],
    home: [[1380, 870], [1440, 870]], library: [[965, 485], [1025, 485]], creative: [[215, 585], [275, 585]] })
    .map(([k, v]) => [k, v.map(onRoad)]));

  /** the calls still waiting for the owner (as the Actions badge counts them) */
  const waiting = (D) => ((D.actions && D.actions.items) || []).filter((x) => x.status === "waiting");

  function hud(D) {
    const k = (D.today && D.today.kpis) || {}, be = D.brand && D.brand.breakeven_roas, sig = D.signals || {};
    const n = waiting(D).length;
    const ov = (D.overview && D.overview.overall) || {};
    const chip = (label, val, cls, go) => `<a class="tw-chip ${cls || ""}" href="${go}"><span>${esc(label)}</span><b class="num">${esc(val)}</b></a>`;
    return chip("Calls waiting", String(n), n ? "hot" : "", "#actions") +
      chip("Kept after ads, 30d", money(ov.profit_after_all_ads), +ov.profit_after_all_ads < 0 ? "neg" : "pos", "#profit") +
      chip("Meta ROAS", be ? `${num(k.roas)} / ${num(be, 1)}` : num(k.roas), +k.roas < +be ? "neg" : "", "#today") +
      chip("Tracking", sig.score != null ? `${sig.score}/100` : "—", sig.status === "BLOCK_SCALE" ? "warn" : "", "#signals") +
      chip("Data to", (D.brand && D.brand.data_to) || "—", "", "#control-center");
  }

  async function render(page, ctx) {
    roads();
    const theme = () => (document.documentElement.getAttribute("data-theme") === "dark" ? "night" : "day");
    page.classList.add("tw");
    page.innerHTML = `
      <div class="tw-top">
        <div class="tw-hud" id="tw-hud"><span class="tw-chip ghost">Reading the town…</span></div>
        <div class="tw-ctl">
          <button class="tw-btn go" type="button" id="tw-play">▶ Play the morning round</button>
          <button class="tw-btn" type="button" id="tw-speed" aria-label="Speed">1×</button>
        </div>
      </div>
      <div class="tw-main">
        <div class="tw-stage" id="tw-stage" role="group" aria-label="The town: your agents at work. Click a building or a person.">
          <img class="tw-art day" src="${ART}day-1536.webp" srcset="${ART}day-960.webp 960w, ${ART}day-1536.webp 1536w" sizes="(max-width: 900px) 100vw, 70vw" alt="" draggable="false">
          <img class="tw-art night" src="${ART}night-1536.webp" srcset="${ART}night-960.webp 960w, ${ART}night-1536.webp 1536w" sizes="(max-width: 900px) 100vw, 70vw" alt="" draggable="false" loading="lazy">
          <div class="tw-spots">${BLD.map((b) => `<a class="tw-spot" href="${b.go}" style="--x0:${b.box[0]};--y0:${b.box[1]};--x1:${b.box[2]};--y1:${b.box[3]}" aria-label="${esc(b.n)}"><span class="tw-sign">${esc(b.n)}</span></a>`).join("")}</div>
          <div class="tw-actors"></div>
          <div class="tw-caption" id="tw-caption" aria-live="polite"></div>
        </div>
        <aside class="tw-log" aria-label="Town chat">
          <div class="tw-log-h"><b>Town chat</b><span id="tw-log-n">live from your data</span></div>
          <ol class="tw-lines" id="tw-lines"></ol>
        </aside>
      </div>
      <div class="tw-crew" id="tw-crew" aria-label="The crew"></div>`;
    const $ = (s) => page.querySelector(s);
    const stage = $("#tw-stage"), lines = $("#tw-lines"), cap = $("#tw-caption");
    const town = new Town(stage);
    const A = {};
    for (const c of CREW) {
      const [x, y] = SPOTS[c.id];
      const a = town.add(c.s, x, y, { tap: true, label: `${c.n}, ${c.role}`, tag: c.n });
      a.crew = c; A[c.id] = a;
      a.el.addEventListener("click", () => card(c));
      if (c.pet && c.id !== "bram") { const ok = onRoadPx(x - 24, y + 4), p = town.add(c.pet, ok ? x - 24 : x, ok ? y + 4 : y); p.lead = a; }
    }
    A.bram.el.classList.add("on-tower");

    // the crew roster under the map
    const said = {};
    function roster(D) {
      const cfg = Object.fromEntries((((D && D.agents && D.agents.config) || {}).agents || []).map((x) => [x.id, x]));
      $("#tw-crew").innerHTML = CREW.map((c) => {
        const ag = c.agent && cfg[c.agent];
        const state = ag ? (ag.enabled ? (ag.autonomy === "ask" ? "asks first" : ag.autonomy) : "off") : (c.id === "you" ? "you decide" : "on");
        return `<button class="tw-mate" type="button" data-id="${c.id}">
          <img class="px" src="${ART}hd/${c.s}.png" alt="" width="40" height="52">
          <span class="tw-mate-t"><b>${esc(c.n)}</b><span>${esc(ag ? ag.name : c.role)}</span></span>
          <span class="tw-mate-s ${state === "off" ? "off" : ""}">${esc(ag ? ag.schedule || state : state)}</span>
          <span class="tw-mate-last" data-last="${c.id}">${esc(said[c.id] || c.job)}</span>
        </button>`;
      }).join("");
      $("#tw-crew").querySelectorAll(".tw-mate").forEach((b) => b.addEventListener("click", () => card(CR[b.dataset.id])));
    }
    roster(null);

    // a person's card: who they are, what they said this round, where their work lives
    function card(c) {
      const old = page.querySelector(".tw-card"); if (old) old.remove();
      const mine = [...lines.querySelectorAll(`li[data-who="${c.id}"] .tw-say`)].map((x) => x.textContent).slice(-4);
      const el = document.createElement("div");
      el.className = "tw-card"; el.setAttribute("role", "dialog"); el.setAttribute("aria-label", c.n);
      el.innerHTML = `<button class="tw-x" type="button" aria-label="Close">✕</button>
        <div class="tw-card-h"><img class="px" src="${ART}hd/${c.s}.png" alt="" width="58" height="76"><img class="px pet" src="${ART}hd/${c.pet}.png" alt="" width="44" height="44">
          <div><b>${esc(c.n)}</b><span>${esc(c.role)}</span><small>with ${esc(c.petn)}</small></div></div>
        <p>${esc(c.job)}</p>
        ${mine.length ? `<h4>This round</h4><ul>${mine.map((m) => `<li>${esc(m)}</li>`).join("")}</ul>` : ""}
        <a class="tw-btn go" href="${c.go}">Open ${esc(c.goN)} →</a>`;
      stage.appendChild(el);
      el.querySelector(".tw-x").addEventListener("click", () => el.remove());
      A[c.id].say(c.job.split(".")[0] + ".", 2600);
    }

    // the chat log beside the map
    function logLine(beat, old) {
      const c = CR[beat.who], to = beat.to && CR[beat.to];
      const li = document.createElement("li");
      li.dataset.who = beat.who;
      const t = old && beat.t ? new Date(beat.t) : new Date();
      if (!old && heard) {
        heard.lines.push({ who: beat.who, to: beat.to, say: beat.say, link: beat.link, linkN: beat.linkN, key: beatKey(beat), t: t.toISOString() });
        heardSave(heard);
      }
      toTape(beat, t.toISOString());
      li.innerHTML = `<img class="px" src="${ART}hd/${c.s}.png" alt="" width="26" height="34">
        <div><span class="tw-who"><b>${esc(c.n)}</b>${to ? ` <i>→ ${esc(to.n)}</i>` : ""}<time>${String(t.getHours()).padStart(2, "0")}:${String(t.getMinutes()).padStart(2, "0")}</time></span>
        <span class="tw-say">${esc(beat.say)}</span>${beat.link ? ` <a href="${beat.link}">${esc(beat.linkN || "Open")} →</a>` : ""}</div>`;
      // follow the newest line, unless the reader has scrolled up to read an older one
      const atEnd = lines.scrollHeight - lines.scrollTop - lines.clientHeight < 40;
      lines.appendChild(li);
      while (lines.children.length > 60) lines.firstChild.remove();
      if (atEnd) lines.scrollTo({ top: lines.scrollHeight, behavior: reduce || old ? "auto" : "smooth" });
      said[beat.who] = beat.say;
      const last = page.querySelector(`[data-last="${beat.who}"]`); if (last) last.textContent = beat.say;
    }

    let D = null, running = false, stop = false, heard = null;
    const isHeard = (b) => !!heard && heard.lines.some((l) => l.key === beatKey(b));
    /** play the given beats (default: the whole round, as a replay). Lines already in the chat are acted, not repeated. */
    async function playRound(beats) {
      if (running || !D) return;
      running = true; stop = false;
      $("#tw-play").disabled = true; $("#tw-play").textContent = "The round is on…";
      if (!Array.isArray(beats)) beats = script(D);
      for (const beat of beats) {
        if (stop || !page.isConnected) break;
        const a = A[beat.who];
        if (beat.walk && beat.who !== "bram") {
          const spots = MEET[beat.walk];
          const taken = Object.values(A).map((x) => x.x + "," + x.y);
          const free = spots ? spots.find((p) => !taken.includes(p[0] + "," + p[1])) || spots[0] : doorOf(beat.walk);
          const dest = beat.walk === beat.home ? SPOTS[beat.who] : free;
          cap.textContent = `${CR[beat.who].n} heads to the ${(BLD.find((b) => b.id === beat.walk) || {}).n || "square"}…`;
          await a.walk(dest);
        }
        if (beat.to && A[beat.to] && beat.to !== "bram") { const b = A[beat.to]; a.face(b.x < a.x ? -1 : 1); b.face(a.x < b.x ? -1 : 1); }
        cap.textContent = "";
        if (!isHeard(beat)) logLine(beat);
        await a.say(beat.say);
      }
      // everyone heads home along the roads
      await Promise.all(CREW.filter((c) => c.id !== "bram").map((c) => A[c.id].walk(SPOTS[c.id])));
      running = false;
      if (page.isConnected) { $("#tw-play").disabled = false; $("#tw-play").textContent = "▶ Play the round again"; }
    }
    $("#tw-play").addEventListener("click", () => playRound());
    $("#tw-speed").addEventListener("click", (e) => {
      town.speed = town.speed === 1 ? 2 : town.speed === 2 ? 4 : 1;
      e.currentTarget.textContent = town.speed + "×";
      for (const a of town.actors) a.speed = 70;
    });
    // walking speed follows the speed button (the loop already scales time)

    // idle life between rounds: a few people stroll the roads and chat
    const IDLE = [["remy", "meta", "Scaling only what earns."], ["penny", "bank", "Every coin counted."], ["coco", "lab", "New hooks drying."],
      ["otto", "warehouse", "Boxes counted."], ["pip", "radio", "Drafts, never sends."], ["wren", "library", "That's on brand."], ["juno", "google", "Lighthouse is on."]];
    (async function idle() {
      await sleep(9000);
      while (page.isConnected) {
        if (!running && !document.hidden) {
          const [who, , line] = IDLE[Math.floor(Math.random() * IDLE.length)];
          const a = A[who], home = SPOTS[who];
          const plaza = onRoad([[700, 560], [830, 560], [765, 640], [765, 480]][Math.floor(Math.random() * 4)]);
          await a.walk(plaza);
          if (!running) await a.say(line, 2200);
          if (!running) await a.walk(home);
        }
        await sleep(4000 + Math.random() * 5000);
      }
    })();

    // theme: the art follows day and night
    const syncArt = () => stage.dataset.mode = theme();
    syncArt();
    new MutationObserver(syncArt).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

    // the data, then the round starts on its own
    const show = (data) => {
      D = data;
      $("#tw-hud").innerHTML = hud(D);
      roster(D);
      const nb = waiting(D).length;
      $("#tw-log-n").textContent = `${(D.brand && D.brand.name) || "Your brand"} · ${nb} call${nb === 1 ? "" : "s"} waiting`;
    };
    const playNew = (wait) => {
      const fresh = script(D).filter((b) => !isHeard(b));
      if (fresh.length) setTimeout(() => playRound(fresh), wait);
      return fresh.length;
    };
    show(await load(ctx.api));
    if (!page.isConnected) return;
    heard = heardLoad(String((D.brand && (D.brand.id || D.brand.name)) || ""));
    for (const l of heard.lines) logLine(l, true);   // what was already said today, at once
    for (const l of heard.lines) if (l.say) said[l.who] = l.say;
    roster(D);
    if (!playNew(reduce ? 0 : 1400)) $("#tw-play").textContent = "▶ Play the round again";
    // while the town is open, new events join the chat as they happen (a sync, a new call, a changed number)
    const recheck = async () => {
      if (!page.isConnected || running || document.hidden) return;
      const data = await load(ctx.api);
      if (!page.isConnected) return;
      show(data);
      playNew(0);
    };
    const onSynced = () => recheck();
    addEventListener("aib:live-synced", onSynced);
    (async function watch() {
      while (page.isConnected) { await sleep(120000); await recheck(); }
      removeEventListener("aib:live-synced", onSynced);
    })();
  }

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 20h18M5 20V10l4-3 4 3v10M13 20v-7l3-2 3 2v7M8 13h2M8 16h2"/></svg>';
  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "town", label: "Town", icon: ICON, render, keywords: "town agents crew map morning round chat",
    about: "Your agents at work: watch this morning's round play out on your real numbers, then click a building or a person to open their screen." });
  window.AIB_TOWN = { route, script, onRoad, spots: () => ({ SPOTS, MEET }) };   // for tests: the path finder and the round's beats
})();
