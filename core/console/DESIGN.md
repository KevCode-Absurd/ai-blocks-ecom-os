# Console design rules

How every screen of AI Blocks D2C OS looks and is built. Plain HTML, CSS and JS served by the small Python server: no
build step, no frameworks, no CDN scripts. Charts are hand-drawn inline SVG. Tokens live at the top of `ui/app.css`;
the kit API is the comment at the top of `ui/kit.js`.

**The direction (decided; keep it).** Black and white, premium and calm, in the style of Linear and Polar. Dark is the
default and light is its equal. Green and red only ever mean profit and loss. Purple (`--violet`) is the one accent for
everything else: selection, focus, the primary chart series, "above average" marks. No gradients, glass, skins or
decorative drawings. One font, Inter, with tabular figures. Every screen has a clear title, one main action, a real
empty state, and loading that never jumps. Ctrl+K reaches every screen and action; on a phone the main screens are one
tap away.

Sections 1 to 3, 5 and 6 described an earlier look and were removed on 2 Dec 2026. Code comments cite sections 4 and
7, so those numbers stay. Where section 4 and section 7 disagree, section 7 wins.

## 4. Chart rules

**Which form:** see section 7.4, rule 3.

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
- Never "Rs", never "INR" in the UI. Dates: `26 Nov`, ranges `1 to 26 Nov`, times `10:42`.
- Other currencies: the brand's currency comes from `GET /api/brand` (brand brain, then `workspace.yaml`, then
  `founder.yaml`, else INR). `UI.fmt.inr` / `inrFull` / `num` then print its symbol in thousand, million and billion
  (`$45,200`, `$120K`, `$1.2M`); INR keeps lakh and crore. Write a fixed symbol as `fmt.sym()` and fixed words with ₹ or
  "rupee" through `fmt.cur(text)`. Python text uses `core/engine/currency.py` (`brand_currency`, `symbol`, `fmt_money`).

**How much text:**
- Labels ≤ 4 words. Tile labels ≤ 3 words. Buttons are 1 to 2 word verbs.
- One helper line max per block, ≤ 12 words, only where a number needs a reason.
- No paragraphs on any screen except inside an expanded "Why" in an action card.
- Plain words: "profit after ads", "store sales", "Meta says", "break-even"; not "attributed revenue",
  "POAS", "CPA". Grade 8 to 9 reading level.
- Sentence case everywhere. No all-caps labels, no eyebrows above headings.

## 7. How every screen is built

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
- **One accent** `--violet` (purple): focus ring, selection, the active nav icon, the primary chart series,
  sparklines. Green (`--pos`) and red (`--neg`) are for profit and loss only. Nothing else is coloured.
- **Good/bad = an arrow.** `K.delta` prints `▲ +12%` with the number in ink and only the glyph tinted (`--up` green,
  `--down` red). Status = a 7px dot + a word. **Never**: filled red/green chips, banners, red buttons, or thick colored
  left-accent borders/stripes (`border-left: 2px–4px solid …` or left-edge `::before` bars) on cards, callouts, or
  rounded boxes — always use uniform 1px `--line` hairlines + a 7px status dot instead.
  `--pos-soft` / `--neg-soft` are neutral.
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
a chart from 7.4; move every explanation behind (i); colour only profit and loss; screenshot 1440 + 390, light + dark.

### 7.9 Tokens
The values live only at the top of `ui/app.css` (light, then dark). If you change a colour, rerun the dataviz palette
validator in both modes: the accent against loss red must pass the colour-blind check, and grey series always carry a
legend. `--up` and `--down` never carry meaning alone: they only tint a ▲/▼ glyph or a dot next to a word.
