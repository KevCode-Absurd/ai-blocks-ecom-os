# Console design brief

> **Current look (28 Nov 2026, second pass): the Linear direction, section 7.** One font (Inter, tabular figures),
> near-monochrome surfaces with hairlines, one muted indigo accent, good/bad shown only as ▲/▼ arrows, metric headers
> instead of sentences, data-science charts, everything descriptive behind (i). Section 7 wins over everything below,
> including the note that follows (kept for history).
>
> **Earlier look (28 Nov 2026), chosen by the owner from AI mock-ups: a trading desk crossed with a private-bank ledger.**
> Black, white and greys; the only colours are trading green `#0ECB81` (profit) and trading red `#F6465D` (loss), on money only.
> Space Grotesk for text and display numbers, JetBrains Mono for table numbers and IDs. Shell: labelled sidebar, top bar with
> the Ctrl+K menu, the agent tape (its latest moves from `/api/log`, scrolling), a sticky page head with the date range, and a
> status bar (agent, last pull, dry run, Meta API version). Every screen leads with one chart and a one-line takeaway built
> from the data; explanations sit behind (i) tips. Series use the grey ramp `--c1..--c6`. Tokens live at the top of
> `ui/app.css`. Sections below describe the earlier design and its reasoning; where they disagree, this note wins.
> **New screens and redesigns use the kit (`ui/kit.js`, section 7):** takeaway first, tiles, a big chart, cards the
> person can move or hide, help behind "?" tips. Today and Profit are the worked examples.

The owner's console for the Meta ads agent. Plain HTML, CSS and JS, served by the small Python server.
No build step, no frameworks, no CDN. Charts are hand-drawn inline SVG. Fonts come from `/static/`
(reuse `core/sim/static/space-grotesk.woff2` and `jetbrains-mono.woff2`).

**The idea in one line:** a quiet black-and-white AI Blocks shell, where only the money is in colour.
The chrome stays monochrome so the data can be loud. Teal means you made money, rose means you lost it,
and every screen opens with a picture, not a paragraph.

## 1. What we took from each source

**ai-building-blocks (the AI Blocks site).** Read `site/src/styles.css` (tokens lines 7-27, type
`.h1`/`.h2`/`.lede` lines 46-49, cards line 176, drawer motion line 396, reduced-motion guards) and
`brand/README.md` ("The look"). Taken: the neutral ramp exactly (`#fafafa` page, `#ffffff` panel,
`#0a0a0a` ink, `#575757` muted, `#e4e4e4` lines; dark `#0a0a0a`/`#141414`/`#ffffff`/`#a3a3a3`/`#262626`),
Space Grotesk 600 with tight negative tracking for headings, JetBrains Mono for numbers and machine
labels, the solid ink primary button, pill shapes, the 4px hard offset shadow in the text colour, and the
drawer easing `cubic-bezier(.2,.7,.2,1)` at 220ms. The brand rule "green and amber are never decoration"
becomes our rule: status colour only ever means money or state.

**mercatura-client-starter.** Read `src/app/globals.css`, `src/components/variety-lever.tsx`,
`module-nav.tsx`, `empty-next.tsx`, and (from the same lineage) `creative-engine` `docs/SPEED-AND-UI-PLAN-2026-10-12.md`.
Taken: the lever pattern (question as the label, the chosen value named live on the right, plain words at
both ends of the slider, one helper line that changes with the value); "one colour for actions" and a soft
**signal** tint meaning "waiting on you"; a selected nav item as a soft tinted pill, not an underline;
the empty state as title + one-line why + one button; `tabular-nums` on every numeral; the thin progress
line under the top bar on navigation; skeletons that appear only after 150ms; designed controls everywhere
(no native `<select>` or file input next to designed ones, called out in the speed and UI plan); a faint
radial glow behind the dark page (`radial-gradient(70rem 32rem at 50% -14rem, ...)`).

**creative-engine.** The clone's working tree did not fully check out on Windows (long paths), so files
were read with `git show HEAD:<path>`: `src/app/globals.css` (comments record his choices: warm paper,
"1 blue for actions", dark mode "make it premium", chosen from mock-ups on 2026-10-05/06) and
`docs/TASTE-DECISIONS.md`. Taken: every control has a default and the person can always move it;
levers change what happens, never add adjectives; dark mode is a designed second look, drawn without a
light flash. Not taken: the warm cream paper and DM Serif look, because the console sits inside AI Blocks
and should match it.

**Current console** (`core/sim/page.html`). Already on AI Blocks tokens with `data-theme` and `aib-theme` in
localStorage, pill tabs, `.seg` segmented control, ranked bars `.rrow`, `.stat` tiles, mono pills with a
dot. We keep all of that, and add: the data palette below, the left rail, gauges and rings, and sliders.
One change: pills become sentence case (no all-caps mono labels).

**Skills applied.** `dataviz`: form first, colour last; fixed categorical order; one axis; 2px lines; bars
24px max with 4px rounded ends; 2px surface gap; legend for 2+ series; text never in series colour; the
palette below was **run through `validate_palette.js`** in both modes. `frontend-design`: one bold element
per screen (the gauge on Home), no decorative motion, no eyebrow labels, sentence case, plain verbs.

## 2. Design tokens (paste as-is)

Validator results (dataviz `scripts/validate_palette.js`):
- Categorical 6, light on `#ffffff`: all pass, worst adjacent CVD ΔE 9.1. Three slots below 3:1 (aqua,
  yellow, pink), so they need visible labels or the table view.
- Categorical 6, dark on `#141414`: all pass, all 3:1 or better, worst adjacent CVD ΔE 8.4.
- Profit/loss/warn, light, all pairs: all pass (worst CVD ΔE 9.0).
- Profit/loss, dark, all pairs: pass (CVD ΔE 9.1). Adding dark warn gives a CVD WARN (6.1) against loss,
  so warn always ships with its icon and a word, never colour alone.
- Ink versions of status colours (for text) clear 4.5:1: `#08756e` 5.6, `#b42a43` 6.3, `#8a6200` 5.5 on white.

```css
@font-face { font-family:"Space Grotesk"; font-weight:300 700; font-display:swap; src:url(/static/space-grotesk.woff2) format("woff2"); }
@font-face { font-family:"JetBrains Mono"; font-weight:100 800; font-display:swap; src:url(/static/jetbrains-mono.woff2) format("woff2"); }

:root {
  color-scheme: light;
  /* surfaces and ink (AI Blocks) */
  --bg:#fafafa; --panel:#ffffff; --panel-2:#f6f6f6; --raise:#eeeeee;
  --line:#e4e4e4; --line-2:#cfcfcf; --grid:#ececec;
  --text:#0a0a0a; --text-2:#262626; --muted:#575757; --faint:#6f6f6f;
  --btn:#0a0a0a; --btn-text:#ffffff; --btn-2:#ececec; --focus:#0a0a0a;
  --signal:#e9eefb; --signal-ink:#1a47c9;          /* waiting on you (Actions badge, pending row) */
  /* money: marks (fills, lines) */
  --pos:#0a8f86; --neg:#d1344f; --warn:#c08a00; --neutral:#9a9a9a;
  /* money: text (values, pill text) */
  --pos-ink:#08756e; --neg-ink:#b42a43; --warn-ink:#8a6200;
  /* money: soft washes (pill and row backgrounds, area fills) */
  --pos-soft:#e2f3f1; --neg-soft:#fbe6ea; --warn-soft:#f7efd9;
  /* the break-even line and "target" marks are ink, never a colour */
  --target:var(--text);
  /* categorical, fixed order, never cycled (campaigns, placements, SKU groups) */
  --c1:#2a78d6; --c2:#eb6834; --c3:#1baf7a; --c4:#eda100; --c5:#e87ba4; --c6:#6250d6;
  /* sequential (heat strip): one blue, light to dark */
  --s1:#cde2fb; --s2:#9ec5f4; --s3:#6da7ec; --s4:#3987e5; --s5:#256abf; --s6:#184f95; --s7:#0d366b;
  /* type */
  --sans:"Space Grotesk", ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
  --mono:"JetBrains Mono", ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  --t-hero:600 clamp(40px,5vw,64px)/1 var(--sans);   /* one per screen: the headline number */
  --t-h1:600 28px/1.1 var(--sans);
  --t-h2:600 20px/1.2 var(--sans);
  --t-num:600 30px/1 var(--sans);                     /* KPI tile value */
  --t-body:400 15px/1.5 var(--sans);
  --t-small:400 13px/1.4 var(--sans);
  --t-label:500 12.5px/1.3 var(--sans);
  --t-mono:500 12.5px/1.3 var(--mono);               /* axis ticks, table numbers, timestamps */
  --track-tight:-0.03em;
  /* space: 4px base */
  --sp-1:4px; --sp-2:8px; --sp-3:12px; --sp-4:16px; --sp-5:20px; --sp-6:24px; --sp-8:32px; --sp-10:40px; --sp-12:48px;
  --rail:72px; --top:60px; --gutter:clamp(16px,3vw,32px); --max:1320px;
  /* radii: by size, not one radius for all */
  --r-xs:4px;   /* bar ends, chips inside tables */
  --r-sm:8px;   /* inputs, table cells in edit */
  --r-md:12px;  /* tiles, segmented control */
  --r-lg:18px;  /* cards, panels */
  --r-pill:999px;
  /* shadows */
  --sh-hard:4px 4px 0 var(--text);                   /* the one card that needs you (top action) */
  --sh-hover:3px 3px 0 var(--text);
  --sh-float:0 30px 80px -40px rgba(0,0,0,.25);      /* menus, drawer, toast */
  --sh-inset:inset 0 0 0 1.5px var(--line-2);
  /* motion */
  --ease:cubic-bezier(.2,.7,.2,1);
  --d-fast:120ms;  /* hover, press */
  --d-mid:220ms;   /* drawer, toggle, segment slide */
  --d-slow:600ms;  /* number count-up, gauge sweep: once, on first load only */
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { /* same block as below */ } }
:root[data-theme="dark"] {
  color-scheme: dark;
  --bg:#0a0a0a; --panel:#141414; --panel-2:#1b1b1b; --raise:#232323;
  --line:#262626; --line-2:#3a3a3a; --grid:#1f1f1f;
  --text:#ffffff; --text-2:#d6d6d6; --muted:#a3a3a3; --faint:#9b9b9b;
  --btn:#ffffff; --btn-text:#0a0a0a; --btn-2:#202020; --focus:#ffffff;
  --signal:#1f2848; --signal-ink:#b3c3ff;
  --pos:#1fa89b; --neg:#e8475e; --warn:#b8860b; --neutral:#6b6b6b;
  --pos-ink:#4fd1c0; --neg-ink:#ff7a8a; --warn-ink:#f0b85a;
  --pos-soft:#0f2725; --neg-soft:#2d1419; --warn-soft:#2a2112;
  --c1:#3987e5; --c2:#d95926; --c3:#199e70; --c4:#c98500; --c5:#d55181; --c6:#9085e9;
  --s1:#0d366b; --s2:#184f95; --s3:#256abf; --s4:#3987e5; --s5:#6da7ec; --s6:#9ec5f4; --s7:#cde2fb; /* dark: low = near surface */
  --sh-float:0 30px 80px -40px rgba(0,0,0,.9);
}
:root[data-theme="dark"] body { background: radial-gradient(70rem 32rem at 50% -14rem, rgb(57 135 229 / .07), transparent 72%) fixed, var(--bg); }
body { margin:0; background:var(--bg); color:var(--text); font:var(--t-body); -webkit-font-smoothing:antialiased; }
.num, td.n { font-family:var(--mono); font-variant-numeric:tabular-nums; }
:focus-visible { outline:2px solid var(--focus); outline-offset:3px; border-radius:6px; }
@media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation:none !important; transition:none !important; } }
```

Copy the dark block into the media query too (the dataviz two-scope rule). Theme key stays `aib-theme`.

**Colour jobs (never mix them in one chart):**
- **Polarity** (profit vs loss, above vs below break-even): `--pos` / `--neg`, with a neutral gray zero.
- **Identity** (which campaign, which placement): `--c1..--c6` in that order. A campaign keeps its colour
  on every screen (hash the campaign id to a slot once, store it). 7th and later fold into "Other" (`--neutral`).
- **Magnitude** (heat strip): `--s1..--s7`, one blue.
- **State** (verdict, alert, saved): status colours with an icon and a word.

## 3. Components

### App shell: left rail + top bar
Rail 72px, icons 22px with a 11px label under each. Selected item: `--signal` pill behind the icon.
The Actions icon carries a count badge in `--signal-ink`. Top bar 60px: brand mark, screen title, the date
range, the theme toggle. A 2px progress line under the top bar while a screen loads. At under 768px the rail
becomes a bottom bar with the same 6 icons.

```html
<div class="app">
  <nav class="rail" aria-label="Screens">
    <a href="#today" aria-current="page"><svg><!-- home --></svg><span>Today</span></a>
    <a href="#profit"><svg/><span>Profit</span></a>
    <a href="#costs"><svg/><span>Costs</span></a>
    <a href="#actions"><svg/><span>Actions</span><b class="badge">4</b></a>
    <a href="#sim"><svg/><span>Simulator</span></a>
    <a href="#settings" class="end"><svg/><span>Settings</span></a>
  </nav>
  <header class="top"><img class="mark" src="/static/favicon.svg" alt=""><h1>Today</h1>
    <div class="range" role="group"><!-- segmented 7d/30d/90d + custom --></div>
    <button class="icon-btn" aria-label="Switch theme"><svg/></button></header>
  <main class="screen">…</main>
</div>
```
```css
.app { display:grid; grid-template-columns:var(--rail) 1fr; grid-template-rows:var(--top) 1fr; min-height:100vh; }
.rail { grid-row:1/3; display:flex; flex-direction:column; gap:var(--sp-2); padding:var(--sp-3) var(--sp-2); border-right:1px solid var(--line); background:var(--panel); }
.rail a { position:relative; display:grid; justify-items:center; gap:4px; padding:10px 0; border-radius:var(--r-md); color:var(--muted); font:var(--t-label); font-size:11px; text-decoration:none; }
.rail a svg { width:22px; height:22px; stroke:currentColor; stroke-width:1.75; fill:none; }
.rail a[aria-current="page"] { background:var(--signal); color:var(--text); }
.rail .end { margin-top:auto; }
.badge { position:absolute; top:4px; right:8px; min-width:18px; height:18px; border-radius:var(--r-pill); background:var(--signal-ink); color:var(--panel); font:600 11px/18px var(--mono); text-align:center; }
.top { display:flex; align-items:center; gap:var(--sp-4); padding:0 var(--gutter); border-bottom:1px solid var(--line); }
.top h1 { font:var(--t-h2); letter-spacing:var(--track-tight); margin:0; }
.top .range { margin-left:auto; }
.screen { padding:var(--sp-6) var(--gutter) var(--sp-12); max-width:var(--max); width:100%; box-sizing:border-box; }
@media (max-width:767px) { .app { grid-template-columns:1fr; } .rail { position:fixed; bottom:0; left:0; right:0; flex-direction:row; z-index:20; border-right:0; border-top:1px solid var(--line); } .rail .end { margin:0; } }
```
Icons: hand-drawn inline SVG, 24 viewBox, 1.75 stroke, round caps. Today = sun, Profit = rising coin stack,
Costs = tag, Actions = check in a circle, Simulator = rewind clock, Settings = sliders.

### KPI tile with sparkline
Label (≤ 3 words), value, change vs previous period as a signed chip, 30-day sparkline. No helper text.
```html
<article class="kpi">
  <span class="kpi-l">Profit after ads</span>
  <b class="kpi-v num">₹3.4L</b>
  <span class="delta up num">+12%</span>
  <svg class="spark" viewBox="0 0 120 32" preserveAspectRatio="none"><path class="area" d="…Z"/><path class="ln" d="…"/><circle r="3.5" cx="118" cy="9"/></svg>
</article>
```
```css
.kpi { display:grid; grid-template-columns:1fr auto; gap:6px var(--sp-3); padding:var(--sp-4) var(--sp-5); background:var(--panel); border:1px solid var(--line); border-radius:var(--r-md); }
.kpi-l { grid-column:1/-1; font:var(--t-label); color:var(--muted); }
.kpi-v { font:var(--t-num); letter-spacing:var(--track-tight); }
.delta { align-self:end; height:22px; padding:0 8px; border-radius:var(--r-pill); font:var(--t-mono); line-height:22px; }
.delta.up { background:var(--pos-soft); color:var(--pos-ink); } .delta.down { background:var(--neg-soft); color:var(--neg-ink); }
.spark { grid-column:1/-1; width:100%; height:32px; }
.spark .ln { fill:none; stroke:var(--text); stroke-width:2; stroke-linejoin:round; stroke-linecap:round; vector-effect:non-scaling-stroke; }
.spark .area { fill:var(--text); opacity:.06; } .spark circle { fill:var(--text); stroke:var(--panel); stroke-width:2; }
```
The sparkline is ink, not green or red: the chip already says good or bad. "Up" means good for the owner
(cost going down is `.up`). Hover shows a crosshair and the day's value.

### Verdict pill
Sentence case, a shape icon so it never depends on colour: ▲ recommend, ✕ avoid, ● hold, ! check.
```html
<span class="pill pos"><svg class="i"><!-- up triangle --></svg>Recommend</span>
<span class="pill neg"><svg class="i"><!-- cross --></svg>Avoid</span>
```
```css
.pill { display:inline-flex; align-items:center; gap:6px; height:26px; padding:0 10px; border-radius:var(--r-pill); font:600 12.5px var(--sans); white-space:nowrap; }
.pill .i { width:12px; height:12px; }
.pill.pos { background:var(--pos-soft); color:var(--pos-ink); } .pill.neg { background:var(--neg-soft); color:var(--neg-ink); }
.pill.warn { background:var(--warn-soft); color:var(--warn-ink); } .pill.hold { background:var(--raise); color:var(--text-2); }
```

### Gauge: ROAS vs break-even (the signature element)
A 240° arc, 0 to 2 × break-even (0 to 11.64). The track left of break-even is `--neg-soft`, right is
`--pos-soft`. A thick ink tick marks break-even 5.82 with the label "Break-even 5.8×". The needle is a
filled arc from 0 to the current ROAS in `--pos` or `--neg`. The big number sits in the middle with one
word under it: "Profitable" or "Losing money". It sweeps once on first load (600ms), never again.
```html
<figure class="gauge" style="--v:.62" aria-label="ROAS 7.2×, break-even 5.8×">
  <svg viewBox="0 0 200 140">
    <path class="trk neg" d="M30 120 A80 80 0 0 1 100 40"/>      <!-- zero to break-even -->
    <path class="trk pos" d="M100 40 A80 80 0 0 1 170 120"/>     <!-- break-even to 2x -->
    <path class="val" pathLength="1" d="M30 120 A80 80 0 1 1 170 120"/>
    <line class="be" x1="100" y1="28" x2="100" y2="52"/>
  </svg>
  <figcaption><b class="num">7.2×</b><span>Profitable</span></figcaption>
</figure>
```
```css
.gauge { position:relative; margin:0; width:min(340px,100%); }
.gauge .trk { fill:none; stroke-width:18; stroke-linecap:butt; } .trk.neg { stroke:var(--neg-soft); } .trk.pos { stroke:var(--pos-soft); }
.gauge .val { fill:none; stroke:var(--pos); stroke-width:18; stroke-linecap:round; stroke-dasharray:var(--v) 1; transition:stroke-dasharray var(--d-slow) var(--ease); }
.gauge.loss .val { stroke:var(--neg); }
.gauge .be { stroke:var(--target); stroke-width:3; stroke-linecap:round; }
.gauge figcaption { position:absolute; inset:auto 0 8% 0; text-align:center; }
.gauge figcaption b { display:block; font:var(--t-hero); letter-spacing:-0.04em; }
.gauge figcaption span { font:var(--t-label); color:var(--muted); }
```
(Exact arc paths are computed in JS from the angle; the snippet shows the shape. Put break-even at the top,
so "above the line" literally reads as up.)

### Diverging bar (profit after ads per campaign)
Zero line in the middle, ink 1px. Profit grows right in `--pos`, loss grows left in `--neg`. Bars 18px,
4px rounded at the data end, square at zero. Value at the tip, in text ink, with a sign. Sorted by value.
```html
<div class="dv" role="list">
  <div class="dv-row" role="listitem" style="--w:.72"><span class="dv-l">Diwali gold ASC</span><span class="dv-t"><i class="dv-b pos"></i></span><b class="num">+₹1.8L</b></div>
  <div class="dv-row" role="listitem" style="--w:.31"><span class="dv-l">Rings retarget</span><span class="dv-t"><i class="dv-b neg"></i></span><b class="num">−₹42,000</b></div>
</div>
```
```css
.dv-row { display:grid; grid-template-columns:minmax(120px,1fr) 2fr 84px; gap:var(--sp-3); align-items:center; height:36px; }
.dv-t { position:relative; height:18px; } .dv-t::before { content:""; position:absolute; left:50%; top:-9px; bottom:-9px; border-left:1px solid var(--text); }
.dv-b { position:absolute; top:0; height:18px; width:calc(var(--w) * 50%); }
.dv-b.pos { left:50%; background:var(--pos); border-radius:0 var(--r-xs) var(--r-xs) 0; }
.dv-b.neg { right:50%; background:var(--neg); border-radius:var(--r-xs) 0 0 var(--r-xs); }
.dv-row b { text-align:right; font:var(--t-mono); }
```

### Stacked funnel
Four horizontal bars stacked top to bottom, each centred, width = share of impressions on a log-ish scale
(sqrt), so purchases stay visible. Ordinal blue `--s4 → --s7` (light) so later stages are darker. Between
bars, the step rate in mono ("2.1% click"). The worst step vs the 90-day median gets a `warn` pill.
```html
<ol class="funnel">
  <li style="--w:1"><i></i><b class="num">48.2L</b><span>Impressions</span></li>
  <li class="step">1.9% click</li>
  <li style="--w:.42"><i></i><b class="num">91,600</b><span>Clicks</span></li>
</ol>
```
```css
.funnel { list-style:none; margin:0; padding:0; display:grid; gap:2px; }
.funnel li:not(.step) { display:grid; grid-template-columns:1fr auto auto; align-items:center; gap:var(--sp-3); }
.funnel i { justify-self:center; height:28px; width:calc(var(--w) * 100%); border-radius:var(--r-xs); background:var(--s4); }
.funnel li:nth-of-type(3) i { background:var(--s5); } .funnel li:nth-of-type(5) i { background:var(--s6); } .funnel li:nth-of-type(7) i { background:var(--s7); }
.funnel .step { font:var(--t-mono); color:var(--muted); text-align:center; padding:2px 0; }
```

### Donut / ring
Use only for one part of a whole with 2 to 5 parts (for example where spend went: prospecting, retargeting,
tests). Ring 14px thick, 2px surface gap between segments, the total in the middle. Single-value rings
(budget used today, 62%) use one colour on a `--raise` track.
```html
<svg class="ring" viewBox="0 0 42 42"><circle class="trk" r="15.9" cx="21" cy="21"/>
  <circle class="seg" r="15.9" cx="21" cy="21" pathLength="100" stroke="var(--c1)" stroke-dasharray="54 46" stroke-dashoffset="25"/>
  <circle class="seg" r="15.9" cx="21" cy="21" pathLength="100" stroke="var(--c2)" stroke-dasharray="28 72" stroke-dashoffset="-30"/></svg>
```
```css
.ring { width:140px; } .ring circle { fill:none; stroke-width:5; } .ring .trk { stroke:var(--raise); }
.ring .seg { stroke-linecap:butt; } /* leave 1 unit between segments for the surface gap */
```

### Heat strip (weekday × week)
7 rows (Mon to Sun) × N week columns, 14px square cells, 2px gap, radius 3px. Value = profit after ads
per day on the sequential blue. Sale days get a small ink dot in the corner. Hover shows date and value.
Legend: a 5-step swatch row "Low → High" under it.
```css
.heat { display:grid; grid-auto-flow:column; grid-template-rows:repeat(7,14px); gap:2px; }
.heat i { width:14px; height:14px; border-radius:3px; background:var(--s1); position:relative; }
.heat i[data-l="2"] { background:var(--s2); } /* … data-l 1 to 7 */
.heat i.sale::after { content:""; position:absolute; right:2px; top:2px; width:3px; height:3px; border-radius:50%; background:var(--text); }
```
For a profit-or-loss heat strip use the diverging pair (`--neg-soft → --neutral → --pos`) instead; never both.

### Editable table cell
Looks like text until hovered (dashed underline appears), becomes an input on click or Enter. Changed and
unsaved cells get a `--signal` background and a dot. Saved shows a toast "Saved. Applies from today."
```html
<td class="n edit" tabindex="0" data-field="cost"><span class="num">₹1,240</span></td>
<td class="n edit editing"><input class="num" inputmode="decimal" value="1240"></td>
```
```css
td.edit { cursor:text; } td.edit:hover span { text-decoration:underline dashed var(--line-2); text-underline-offset:4px; }
td.edit.dirty { background:var(--signal); } td.edit.dirty::after { content:"•"; color:var(--signal-ink); margin-left:4px; }
td.edit input { width:100%; height:32px; box-sizing:border-box; border:1.5px solid var(--text); border-radius:var(--r-sm); padding:0 8px; font:var(--t-mono); text-align:right; background:var(--panel); color:var(--text); }
```

### Slider with live value
Question as label, live value named on the right in mono, words at both ends, one helper line that
changes with the value. The filled part of the track is ink; the thumb is a 20px ink circle with a 3px
panel ring.
```html
<div class="lever"><label for="p">How far back?</label><output class="num" for="p">90 days</output>
  <span>30d</span><input id="p" type="range" min="30" max="365" step="15" value="90" style="--f:18%"><span>1 yr</span>
  <p class="hint">Covers last Diwali sale.</p></div>
```
```css
.lever { display:grid; grid-template-columns:auto 1fr auto; gap:var(--sp-2) var(--sp-3); align-items:center; }
.lever label { grid-column:1/3; font:var(--t-label); } .lever output { font:600 14px var(--mono); justify-self:end; }
.lever > span { font:var(--t-small); color:var(--muted); } .lever .hint { grid-column:1/-1; margin:0; font:var(--t-small); color:var(--muted); }
.lever input { -webkit-appearance:none; appearance:none; height:6px; border-radius:var(--r-pill); background:linear-gradient(var(--text),var(--text)) 0/var(--f) 100% no-repeat, var(--raise); }
.lever input::-webkit-slider-thumb { -webkit-appearance:none; width:20px; height:20px; border-radius:50%; background:var(--text); box-shadow:0 0 0 3px var(--panel); cursor:grab; }
.lever input::-moz-range-thumb { width:20px; height:20px; border:0; border-radius:50%; background:var(--text); box-shadow:0 0 0 3px var(--panel); }
```
JS sets `--f` and the `<output>` text on `input`; charts that depend on it re-draw on `input` (live), the
server is asked on `change` (on release), debounced 250ms.

### Segmented control
The existing `.seg` from `core/sim/page.html`, with a sliding indicator (220ms) and `aria-pressed`. Up to
5 options; more becomes a menu.
```css
.seg { display:inline-flex; gap:4px; padding:4px; background:var(--panel-2); border:1px solid var(--line); border-radius:var(--r-md); }
.seg button { border:0; background:transparent; height:34px; padding:0 14px; border-radius:9px; font:500 14px var(--sans); color:var(--muted); cursor:pointer; }
.seg button[aria-pressed="true"] { background:var(--panel); color:var(--text); box-shadow:0 0 0 1px var(--line-2); }
```

### Toggle switch
```html
<label class="sw"><input type="checkbox" role="switch" checked><i></i>Creative enhancements</label>
```
```css
.sw { display:inline-flex; align-items:center; gap:var(--sp-3); font:var(--t-body); cursor:pointer; }
.sw input { position:absolute; opacity:0; } .sw i { width:40px; height:24px; border-radius:var(--r-pill); background:var(--line-2); position:relative; transition:background var(--d-mid) var(--ease); }
.sw i::after { content:""; position:absolute; top:3px; left:3px; width:18px; height:18px; border-radius:50%; background:var(--panel); transition:transform var(--d-mid) var(--ease); }
.sw input:checked + i { background:var(--text); } .sw input:checked + i::after { transform:translateX(16px); }
.sw input:focus-visible + i { outline:2px solid var(--focus); outline-offset:3px; }
```

### Action card (approve / reject / override)
Top: icon for the action type + a verb title ("Pause Rings retarget"). Middle: a before → after visual
(budget bar from ₹8,000 to ₹0, or a ROAS mini-gauge), the money at stake as the biggest text, the simulator
record as a tiny win/loss strip (last 10 replays: ▮ teal win, ▮ rose loss). Reason: one line, ≤ 12 words,
expandable. Bottom: Approve (primary ink pill), Reject (line pill), Override (text button that opens a
reason field). The first pending card gets the hard shadow; all others are flat.
```html
<article class="act first">
  <header><svg class="i"/><h3>Pause Rings retarget</h3><span class="pill neg">−₹42,000 in 30 days</span></header>
  <div class="ba"><span class="num">₹8,000/day</span><i></i><span class="num">₹0</span></div>
  <div class="rec" aria-label="Simulator: 8 of 10 wins"><i class="w"></i><i class="w"></i><i class="l"></i>…</div>
  <p class="why">Below break-even for 21 days, fatigue rising.</p>
  <footer><button class="btn primary">Approve</button><button class="btn line">Reject</button><button class="btn text">Override…</button></footer>
</article>
```
```css
.act { display:grid; gap:var(--sp-3); padding:var(--sp-5); background:var(--panel); border:1px solid var(--line); border-radius:var(--r-lg); }
.act.first { border-color:var(--text); box-shadow:var(--sh-hard); }
.act header { display:flex; align-items:center; gap:var(--sp-3); } .act h3 { font:var(--t-h2); letter-spacing:var(--track-tight); margin:0; flex:1; }
.rec { display:flex; gap:2px; } .rec i { width:8px; height:16px; border-radius:2px; } .rec .w { background:var(--pos); } .rec .l { background:var(--neg); }
.why { margin:0; font:var(--t-small); color:var(--muted); }
.btn { height:42px; padding:0 20px; border:0; border-radius:var(--r-pill); font:500 15px var(--sans); cursor:pointer; transition:transform var(--d-fast), box-shadow var(--d-fast); }
.btn.primary { background:var(--btn); color:var(--btn-text); } .btn.primary:hover { transform:translateY(-2px); box-shadow:var(--sh-hover); }
.btn.line { background:transparent; color:var(--text); box-shadow:var(--sh-inset); } .btn.text { background:transparent; color:var(--muted); }
```
On approve the card collapses (220ms) into a one-line "Approved · 10:42" row and the Actions badge counts
down. Nothing is sent to Meta from the console without this click (owner yes before any spend).

### Toast
Bottom centre, ink pill, white text, 4s, one line, names the result with the button's own verb
("Approved. Rings retarget pauses at 11:00."). Has Undo when undo is possible.
```css
.toast { position:fixed; left:50%; bottom:24px; transform:translateX(-50%); display:flex; gap:var(--sp-4); align-items:center; padding:12px 18px; border-radius:var(--r-pill); background:var(--btn); color:var(--btn-text); font:500 14px var(--sans); box-shadow:var(--sh-float); animation:up var(--d-mid) var(--ease); }
@keyframes up { from { opacity:0; transform:translate(-50%,8px); } }
```

### Empty state
A simple line drawing (48px, ink 1.5 stroke), a title, one line of why, one button. No mascots.
"Nothing to approve" / "The agent checks again at 7:00." / [Run a check now].

### Skeleton
Same shape as the content it replaces (tile, bar row, gauge ring). Shown only if loading passes 150ms.
```css
.sk { border-radius:var(--r-sm); background:linear-gradient(90deg,var(--raise),var(--panel-2),var(--raise)); background-size:200% 100%; animation:sh 1.2s linear infinite; }
@keyframes sh { to { background-position:-200% 0; } }
```

## 4. Chart rules

**Which form:**
| Question | Form |
|---|---|
| One number that matters now | KPI tile (number + signed chip + sparkline) |
| Above or below a line (ROAS vs break-even) | Gauge on Home; bullet bar in tables |
| Which campaigns make or lose money | Diverging bar, sorted |
| Change over time | Line, 2px; area wash at 6-10%; break-even as an ink 1px line |
| Meta says vs store says | Paired bars per day (ink outline = Meta, solid `--c1` = store), gap as a chip |
| Where the drop-off is | Stacked funnel with step rates |
| Share of a whole, ≤ 5 parts | Ring; more than 5 → ranked bars |
| Day-of-week patterns | Heat strip |
| Ranking rules or SKUs | Ranked horizontal bars, value at tip |
| Exact numbers to edit | Table (the only text-first view) |

**Never:** two y-axes, 3D, pie with more than 5 slices, rainbow scales, a number on every point, colour
without a label, red/green for anything that is not money.

**Marks:** bars ≤ 24px thick, 4px rounded at the data end, square at the baseline; 2px surface gap between
touching marks; lines 2px round; end dots r=4 with 2px surface ring; gridlines 1px `--grid`, solid, 3 to 4
lines max; axis text `--t-mono` in `--faint`. Every chart has hover: crosshair on lines, per-mark tooltip on
bars and cells; hit targets at least 24px tall. Each chart has a "Table" toggle in its corner.

**Indian rupee formatting** (one function, used everywhere):
```js
const inr = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
function rupees(v, { compact = true, sign = false } = {}) {
  const a = Math.abs(v), s = v < 0 ? "−" : sign && v > 0 ? "+" : "";
  if (!compact || a < 1e5) return s + "₹" + inr.format(Math.round(a));     // ₹45,200  ₹1,23,456 when not compact
  if (a < 1e7) return s + "₹" + trim(a / 1e5) + "L";                        // ₹1.2L  ₹48L
  return s + "₹" + trim(a / 1e7) + "Cr";                                    // ₹3.4Cr
}
const trim = (x) => (x >= 100 ? Math.round(x) : x.toFixed(1).replace(/\.0$/, ""));
const roas = (x) => x.toFixed(1) + "×";            // 5.8×  (break-even shows 5.82× only in its tooltip)
const pct  = (x) => (x * 100).toFixed(x < 0.1 ? 1 : 0) + "%";
const count = (n) => n >= 1e5 ? trim(n / 1e5) + "L" : inr.format(n);     // impressions 48.2L
```
- Tiles and charts: compact (`₹3.4L`). Tables and edit fields: full with lakh grouping (`₹3,40,120`).
- Money always has a sign when it is a change or a profit/loss: `+₹1.8L`. Under ₹1L
  write it in full (`−₹42,000`), never "K". Use the real minus `−` (U+2212).
- Never "Rs", never "INR" in the UI. Dates: `26 Nov`, ranges `1–26 Nov`, times `10:42`.

**How much text:**
- Labels ≤ 4 words. Tile labels ≤ 3 words. Buttons are 1 to 2 word verbs.
- One helper line max per block, ≤ 12 words, only where a number needs a reason.
- No paragraphs on any screen except inside an expanded "Why" in an action card.
- Plain words: "profit after ads", "store sales", "Meta says", "break-even"; not "attributed revenue",
  "POAS", "CPA". Grade 8 to 9 reading level.
- Sentence case everywhere. No all-caps labels, no eyebrows above headings.

## 5. Screens

Each screen opens with one visual that answers its main question. Text sits under the visual, never above.

### Today
```
┌rail┐┌ Today ───────────────────────────── [7d|30d|90d|⋯]  ◐ ┐
│ ☀  ││ ┌──────────── gauge ────────────┐  ┌ agent today ─────┐ │
│ ◎  ││ │        ╭───── │ ─────╮        │  │      ( 4 )       │ │
│ ⌗  ││ │      ╭╯   break-even  ╰╮      │  │  actions waiting │ │
│ ✓4 ││ │     │       7.2×        │     │  │ ▮▮▮▯ ₹2.1L at stake│
│ ↺  ││ │           Profitable          │  │   [Review all]    │ │
│    ││ └───────────────────────────────┘  └──────────────────┘ │
│    ││ ┌Spend──────┐┌Store sales─┐┌Profit after┐┌Gross profit┐ │
│    ││ │₹5.9L +4%  ││₹42.6L +9%  ││₹3.4L +12%  ││₹14.1L +7%  │ │
│    ││ │╱╲╱‾╲_╱‾   ││_╱‾╲╱‾‾     ││╲_╱‾╱‾      ││‾╲╱‾╱‾      │ │
│    ││ └───────────┘└────────────┘└────────────┘└────────────┘ │
│    ││ ┌ profit after ads, 90 days (line + break-even) ───────┐ │
│ ⚙  ││ │ ‾‾╲__╱‾‾╲╱‾‾‾‾‾‾╲___╱‾  ── break-even ─────────────  │ │
└────┘│ └──────────────────────────────────────────────────────┘ │
      │ Alerts:  ! Pixel lost 18% purchases since Mon   [See]    │
      │          ! Rings retarget below break-even 21 days [See] │
```
Bold element: the gauge. Alerts are at most 3 rows, each with a warn icon, ≤ 8 words, one button.

### Profit
```
│ Profit   [All days|Sale|Non-sale]  [7d|30d|90d|⋯]           │
│ ┌ profit after ads by campaign (diverging) ───────────────┐ │
│ │ Diwali gold ASC      │████████████  +₹1.8L               │ │
│ │ Bangles prospect     │██████        +₹92,400             │ │
│ │ Rings retarget  ████│               −₹42,000             │ │
│ └─────────────────────────────────────────────────────────┘ │
│ ┌ Meta says vs store ──────────┐ ┌ funnel ────────────────┐ │
│ │ ▯▮ ▯▮ ▯▮ ▯▮ ▯▮  gap +23%     │ │ ██████████ 48.2L impr. │ │
│ │ (paired bars by week)        │ │   1.9% click           │ │
│ └──────────────────────────────┘ │   ██████  91,600 clicks │ │
│                                  │   ! 3.1% add to cart   │ │
│                                  │     ███   2,840 carts  │ │
│                                  │      █    612 orders   │ │
│                                  └────────────────────────┘ │
│ ▸ Table (spend · ROAS · gross profit · profit after · profit ROAS · tier) │
```
Clicking a campaign bar filters the funnel and the Meta-vs-store chart to it. Margin tier shows as a small
ring per row in the table. The table is collapsed by default.

### Costs
```
│ Costs                                [Restate history…]     │
│ ┌ margin by category (ranked bars) ┐ ┌ per order costs ────┐ │
│ │ Gold      ████████ 38%           │ │ Shipping  ₹85  ━━●━ │ │
│ │ Silver    ██████   29%           │ │ Gateway   2.0% ━●━━ │ │
│ │ Fashion   ████     21%           │ │ RTO rate  14%  ━━━● │ │
│ └──────────────────────────────────┘ └ sliders, live ───────┘ │
│  Break-even ROAS now 5.82×  →  with your edits 6.10×  (chip)│
│ ┌ SKU costs (search ▢) ───────────────────────────────────┐ │
│ │ SKU        Name          Cost   Price   Margin           │ │
│ │ GJ-1042    Kada set     ₹1,240  ₹4,990  ▮▮▮▮▯ 75%  •     │ │
│ └─────────────────────────────────────────────────────────┘ │
│ [Save changes] applies from today   ▸ Edit log (who, what, when) │
```
Sliders preview the effect on break-even live before saving. "Restate history" is a line button with a
warning icon that opens a dialog: date picker + "This rewrites profit before that date" + typed confirm;
it is logged.

### Actions
```
│ Actions   [Waiting 4|Done|Rejected]          sorted by ₹ at stake │
│ ┌═ Pause Rings retarget ══════════ −₹42,000/30d ┐  (hard shadow) │
│ │ ₹8,000/day ━━━━━━━━━▶ ₹0                       │                │
│ │ sim ▮▮▮▮▮▮▮▮▯▯ 8/10   Below break-even 21 days │                │
│ │ [Approve] [Reject] Override…                   │                │
│ └────────────────────────────────────────────────┘                │
│ ┌ Scale Diwali gold ASC  +₹1.1L ┐ ┌ Refresh creative  +₹30,000 ┐   │
│ │ ₹20,000 ━▶ ₹24,000 (+20%)      │ │ fatigue ring 82%        │     │
│ │ sim ▮▮▮▮▮▮▮▯▯▯ 7/10           │ │ sim ▮▮▮▮▮▯▯▯▯▯ 5/10     │     │
│ └───────────────────────────────┘ └─────────────────────────┘     │
```
Each action type has its own before/after picture: pause = budget to zero, scale = budget bar growing,
test = a split bar 50/50, refresh = a fatigue ring. Money at stake is the largest text on the card.

### Settings
```
│ Settings                                                    │
│ Control mode   [ View only | Drafts, paused | Owner approves ]   │
│ ┌ autonomy per action ───────────────────────────────────┐ │
│ │ Pause ad set     [Ask | Auto within limits | Never]  ≤ ₹10,000/day │
│ │ Scale budget     [Ask | Auto within limits | Never]  ≤ 20%      │
│ │ Launch test      [Ask | Auto | Never]                           │
│ │ Refresh creative [Ask | Auto | Never]                           │
│ └─────────────────────────────────────────────────────────┘ │
│ Approvals go to   (✉ Email) (# Slack) (◯ WhatsApp) (▦ Teams)     │
│ Launch defaults   ◯━ Creative enhancements   ━◯ All placements   │
```
Control mode is a large three-step segmented control with an icon each (eye, pause, check). Choosing
"Auto within limits" reveals a slider for the limit in place. Channels are selectable tiles with icons.

### Simulator
```
│ Simulator   How far back? 30d ━━━●━━━━━ 1 yr  90 days          │
│             Count money as  [Store sales | Meta says]          │
│ ┌ rule ranking by gain (bars, value at tip) ──────────────┐ │
│ │ Cut losers after 7 days  ██████████████ +₹2.4L  ▲ Recommend │
│ │ Scale winners 20%        █████████      +₹1.5L  ▲ Recommend │
│ │ Pause on sale days       ██▏            −₹18,000 ✕ Avoid   │
│ └─────────────────────────────────────────────────────────┘ │
│ ┌ rule card ───────┐ ┌ rule card ───────┐ ┌ rule card ───────┐ │
│ │ ▲ Recommend      │ │ ▲ Recommend      │ │ ✕ Avoid          │ │
│ │ +₹2.4L           │ │ +₹1.5L           │ │ −₹18,000         │ │
│ │ ╱‾╲╱‾ vs ink line│ │ sparkline        │ │ sparkline        │ │
│ └──────────────────┘ └──────────────────┘ └──────────────────┘ │
```
Moving the period slider re-ranks the bars live with a 220ms reorder (bars keep their colour: colour follows
the rule, not its rank). Each rule card shows the rule's cumulative gain line against an ink "did nothing" line.

### Learning
```
│ [Running Pack 1.2.0] [Golden 42/50] [Past calls 0 right · 0 wrong] [Your blind grades 0 of 20] │
│ ┌ Waiting for you ─ 2 waiting ┐  draft from a "no": the reason, the change, its 12-month check │
│ │ "Too early, it just launched."  launch_grace_days: 14 -> 21     [Decline] [Accept the change]│
│ ┌ Pack versions ─ [Roll back to 1.0.0] ┐  1.2.0 Running · Same calls · scorecard link         │
│ ┌ Golden suite ─ [Run again] ┐  Hard rules ███████ 22/22   Past days ████▌ 14/22              │
│ ┌ Past calls, scored later ┐  call · day · 7 / 14 / 30 days (Right / Wrong / Waiting)          │
│ ┌ Is it better than plain Claude? ┐  your gate (+30%) [Start grading]  · Claude judges (guide) │
```
#learn/grade is the blind grading page: one question at a time, answers A and B side by side (markdown),
six 1-10 pickers per answer, Save and next. Which answer is the agent is never sent to the page until
every question is graded; then a result card, grade-by-grade bars and the reveal table.

### Lessons

`#lessons`, after Learning. What this account has taught the agent, read from stored history (GET /api/lessons; "Recompute" posts /api/lessons/refresh and reads only the warehouse).
1. Kill or scale: one dot per prospecting ad, spend on a log x-axis, CPA up to 4x target, a top strip for no purchase or CPA over 4x. Poisson cut line (red) and scale line (green), shaded zones, then a bar of each zone's share of spend.
2. Budget steps: one dot per past change by step band (clean ones in colour), the pooled net ROAS change per band with its 90% range, a 10% tolerance band, and a verdict card for the step the agent will use.
3. Audiences: coverage chips per group (green scaled, grey tested, amber under-tested, red never tried) with test ideas; ROAS against spend level per audience type; firm better/worse lists.
4. Creative elements: element chips, then a heatmap of value x age-gender (index colour, firm cells solid and outlined, hunches faded and hatched); the CTA button reading; firm lists.

### Agent

`#agent`, second in the rail. This is the always-on agent, shown while it works (GET /api/agent). A new brand with no
warehouse still opens the console, and lands here. The screen has six parts:
1. **How it works, live.** One SVG shows the loop: timers, then the inbox, the worker (with memory below it), the
   outbox, and you. A dashed arrow runs back from you to the inbox. Each box shows its real count. The worker pulses
   amber while a pass runs, the outbox has a dashed border while sending is off, and every box explains itself on hover.
2. **Talk to your agent.** A thread of your questions and notes and its replies, including replies held while
   sending is off. A segmented control switches between Ask (uses the AI; shows "n of 10 today") and Remember (no
   AI). Replies show bold text, and nothing else in them is treated as markup.
3. **What wakes it next.** The pending timers in plain words ("every day 07:00"), each cancellable, plus a
   follow-up question set for 1 hour, 1 day, 3 days or 1 week ahead.
4. **What it has learned.** One timeline, with a tag for each kind:
   - Memory: notes you gave it;
   - To check: calls waiting to be scored at 7, 14 and 30 days;
   - Checked: calls marked right or wrong;
   - From your no: rejections drafted as rule changes;
   - From your account: the learned scale step and kill line;
   - Problem: failed runs.
5. **Memory.** The standing instructions, which you can edit and save; the notes, each expandable; and what it has
   already told you.
6. **Every wake-up.** One row per run: when, what, whether it used the AI, the result, and what it said.

The header has the state pill (Asleep, with the next wake time, or Working), the sending switch (it asks before
turning on), and Run a pass now. While a pass runs or a question waits, the screen refreshes every 3 seconds.

## 6. Checks before shipping a screen
- Both themes looked at, and the palette in this file not changed without re-running the validator.
- 375px wide: no sideways page scroll, tables scroll inside their own box, rail at the bottom.
- Every colour has a word or icon beside it. Every chart has hover and a table view.
- Counted text: no label over 4 words, no helper over one line.
- Reduced motion: gauge and count-ups appear at their final value.

## 7. The Linear direction (28 Nov): how every screen is built

The owner's brief, in short: much sleeker, ONE font, very consistent, few reds and greens (arrows instead), no dynamic
sentences, many more metrics and graphs. We are data scientists for ads: an analytics platform in Linear's style, where
anything descriptive sits behind an (i) tooltip. This section wins over every earlier section (palette, fonts, takeaway).
Reference screens: **Today, Profit, Ads** (`ui/screens/today.js`, `profit.js`, `ads.js`). The full kit API is the comment at
the top of `ui/kit.js`. Tokens: top of `ui/app.css`; the chosen values and validator results: section 7.9.

### 7.1 Foundation (do not override in screen CSS)
- **One family: Inter** 400/500/600 (Google Fonts link in `index.html`, system sans fallback). `--mono` is the same
  family; every number gets tabular figures from `body` (`font-feature-settings: "cv11","ss01","tnum"`). Never set
  Space Grotesk, JetBrains Mono, a monospace stack, weight 300 or 700, or tracking tighter than `-0.02em`.
- **Type scale** 11 / 12 / 13 / 14 / 16 / 20 / 24 / 32 px. UI text 13px. Labels 12px 500 `--muted`. Card titles 13px 600.
  Page title 14px 600. Headline metrics 24px 500. A hero number at most 32px 500.
- **Surfaces**: `--bg` (sidebar), `--panel` (page and cards), `--panel-2` (row hover, wells), `--raise` (selected nav,
  chips, tracks). 1px hairlines `--line` / `--line-2`. Radius 6 (controls) and 8 (cards). Shadows only on floating
  things (tooltip, menu, modal, drawer: `--sh-float`). Spacing on the 4px grid (`--sp-1..--sp-12`); card padding 16px.
- **One accent** `--accent` (muted indigo): focus ring, selection, the active nav icon, the primary chart series and
  profit marks, sparklines. Nothing else is coloured.
- **Good/bad = an arrow.** `K.delta` prints `▲ +12%` with the number in ink and only the glyph tinted (`--up` muted
  green, `--down` muted red). Status = a 7px dot + a word. **Never**: green/red numbers, filled red/green chips, banners,
  or red buttons. `.pos-t` / `.neg-t` are now ink (kept for old markup); `--pos-soft` / `--neg-soft` are neutral.
- **Charts**: profit marks `--pos` (= the accent), loss marks `--neg` (muted red), everything else greys `--s1..--s7`
  with a legend; magnitude uses the single-hue ramp `--seq1..--seq5` (low → high), never a rainbow.

### 7.2 The shell (lib.js + index.html)
Linear-style full-height sidebar: brand switcher (avatar + name; agencies get a menu) and the Ctrl+K search at the top;
grouped nav with group labels (lib.js `GROUPS`: Performance, Data, Agent, Workspace); at the foot the agent status, money
on the table, who is signed in (access.js) and the **theme switch** (also Settings > Appearance). Then the slim agent tape,
the one-row page header (breadcrumb brand › group, title, the screen's (i), then "Edit layout" and the date range on the
right) and the status bar. Under 1180px the sidebar collapses to icons; under 768px it becomes a top bar + bottom tab bar.

### 7.3 A screen, in order
```js
window.SCREENS.push({ id: "thing", label: "Thing", icon, render, dates: true,
  about: "What this screen answers, in one or two plain sentences." });   // shown behind the (i) by the page title

async function render(el, ctx) {
  K.skeleton(el, "dashboard");
  const d = await ctx.api(`/api/thing?from=${ctx.range.from}&to=${ctx.range.to}`);
  el.replaceChildren();
  el.append(K.takeaway({                                   // 1. the METRIC HEADER, always first
    verdict: "bad",                                        //    good | bad | attention | neutral -> the status dot
    status: "43% below break-even",                        //    ONE short label, never a sentence
    numbers: [                                             //    3-5 headline metrics
      { id: "pa", label: K.term("pa"), num: pa, fmt: (v) => fmt.inr(v, { sign: true }), delta: 0.34, sub: "₹8.2L GP",
        spark: days.map((x) => x.profit), labels: days.map((x) => x.date), help: "How it is worked out." },
      { id: "roas", label: K.term("roas"), value: fmt.roas(r, { exact: true }), delta: 0.24, sub: "b/e 5.82×" },
    ],
    say: "Optional old sentence: only ever shown inside the status (i).",
    notes: ["Pixel lost 18% of purchases"],                //    quiet "N alerts" marker; the text sits in the (i)
    action: { label: "Biggest drag", onClick },            //    one action, optional (a line button)
    more: { title: "How profit is worked out", body: (b) => b.append(…) },
  }));
  K.layout(el, "thing", [                                  // 2. cards; "Edit layout" (move, hide) is automatic
    K.card({ id: "bubble", title: "Profit and loss by size", span: 8, hero: true, help: "…", tools: [seg.el], body: box }),
    K.card({ id: "dist", title: "ROAS distribution", span: 4, help: "…", body: box2 }),
  ]);
}
```

### 7.4 Rules
1. **No sentences on the page.** Headline numbers, labels, charts. Explanations go behind (i): the screen's `about`
   (or `K.pageInfo(text)`), a card's `help`, `K.tip(el, text)` on column headers and labels, `K.term(key)` for jargon,
   long how-tos in `K.details` / the header's `more` drawer. A card may carry one short `sub` (e.g. "7/11 losing").
2. **Metric header first** (`K.takeaway`): 3-5 numbers, each with an arrow delta vs the previous period where one exists,
   a sparkline where a daily series exists, and a short sub line (≤ 3 words + a number). One status label. No KPI-tile
   row underneath that repeats the same numbers.
3. **Pick the chart for the question** (all in `K.charts`, all with hover, a Table toggle and axis labels):
   | Question | Chart |
   |---|---|
   | Is it getting better? | `trend` (daily columns + 7-day rolling average + ±1 sd band); `UI.charts.line` for 2-3 series |
   | How is it spread? Outliers? | `hist` (bins, mean solid, median dashed, `split` at break-even in red) or `box` per group |
   | Where is the money made and lost? | `bubble` (x spend, y ROAS, size = \|profit\|, quadrants at break-even and median spend) |
   | When does it pay? | `heatmap` weekday × week (single hue, losses muted red) or `calendar` |
   | What share? | `donut` (centre number) / `pie`; ≤ 5 parts, legend with value and share |
   | How is it built up? | `waterfall` (accent adds, red takes away, grey totals) |
   | Who is biggest? | `UI.charts.bars` (ranked; `diverging: true` for profit/loss) or `vbars` |
   | Same shape across many? | `multiples` (shared y scale) |
   | Per-row trend in a table | `UI.charts.spark(values, {w, h, labels, fmt})` in a cell (Today's campaigns, Ads' "By day") |
4. **Tables are dense**: 13px rows ~36px, numbers right-aligned in tabular figures, quiet row hover, header tooltips,
   a ▲/▼ glyph (not a coloured number) beside a value that beats or misses its line. Under 860px they stack as cards.
5. **Cards**: `K.card` with a stable `id`; spans 12 / 8 / 6 / 4 / 3. Main chart `span: 8, hero: true`; secondary 4 or 3.
   Fill rows (8+4, 6+6, 6+3+3) so the grid has no holes at 1440.
6. **Status and chips**: `K.chip(text, kind)` is a neutral pill whose icon is tinted; prefer a dot + word.
7. **Empty states**: `K.emptyState(el, {art, title, action})`: one line, one button, a small line drawing. No hint paragraph.
8. **Motion** only enhances: entrances move 4px and never start invisible (a background tab must show every card);
   count-ups land on the value by timer; reduced motion and "Less motion" turn all of it off.
9. **Check** every screen at 1440 and 390, light and dark: no console errors, no horizontal page scroll, the metric header
   above the fold. `node --check` every JS file you touch.

### 7.5 Do / don't
- Do: `fmt.inr(v, { sign: true })` with an arrow delta. Don't: `h("b", { class: "neg-t" }, …)` to make a loss red.
- Do: `status: "43% below break-even"`. Don't: `say: "Ads lost ₹2.7L after costs in 30 days. ROAS is 43% under…"` on the page.
- Do: put the definition in `help`. Don't: a `<p>` under a card title.
- Do: `K.charts.hist(box, values, { split: be })`. Don't: a table of 40 ROAS values when the question is "how spread".

### 7.6 Kit API added 28 Nov (Linear direction)
`K.takeaway` (now a metric header; `status`, numbers with `spark`/`num`+`fmt`; `say`/`notes` only in the (i)), `K.metric(n)`,
`K.pageInfo(content)`, SCREENS `about`, `K.charts.hist | heatmap | box | bubble | pie | trend | multiples`,
`scatter` options `vline`, `quads`, `rMax`, `bubble`; `K.help` shows "i"; `K.kpi` ignores `tone`; span 3 in the grid.

### 7.7 What changed for existing screens
Every screen picked up the new tokens, font and shell automatically. Old `K.takeaway({say, numbers})` calls render as a
metric header (their sentence moves into the status (i)); old `tone` colouring is dropped. Screens still using their own
headers, big 300-weight numbers (now 500) or `--pos`/`--neg` text should move to the pattern above during the rollout.

### 7.8 Checklist for a rollout agent
Read this section and the three reference screens; give your screen an `about`; replace any prose block with metrics and
a chart from 7.4; move every explanation behind (i); remove coloured numbers; screenshot 1440 + 390, light + dark.

### 7.9 Tokens and validator results (28 Nov)
Light / dark: `--bg #f7f7f8 / #0b0c0e`, `--panel #fff / #111214`, `--panel-2 #f9f9fa / #16171a`, `--raise #f0f0f2 / #1d1e22`,
`--line` 8% / 7% ink, `--text #16171a / #eceef1`, `--muted #6b6f76 / #8a8f98`, `--accent #5e6ad2 / #7c86e0`,
`--neg #c94d52 / #e5676c`, `--up #2f8f5f / #4cb782`, `--down #c94d52 / #e5676c`, `--seq1..5` indigo ramp (reversed in dark).
dataviz validator: accent vs loss red PASS in both modes (CVD ΔE 20.2 light, 17.4 dark); sequential ramps PASS both modes;
greys as series 2+ fail the chroma check by design (near-monochrome), so grey series always have a legend; `--up`/`--down`
fail CVD (ΔE 3.7), so they only ever tint a ▲/▼ glyph or a dot next to a word, never carry meaning alone.
