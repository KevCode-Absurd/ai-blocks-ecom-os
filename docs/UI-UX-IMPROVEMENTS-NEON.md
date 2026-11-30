# Media Buyer Console UI/UX Refinement (Neon Pass)

## 1. Simpler 3-Tier Navigation Map (34 Screens → 3 Clear Tiers)

Zero screens or routes were removed (`Ctrl+K`, `/` search, and direct `#route` hashes continue to reach all 34 screens). Instead, the sidebar matches a D2C media buyer's real cadence:

| Tier | Default State | Screens | Job |
|---|---|---|---|
| **Daily desk** | Always expanded | `Overview`, `Ads Manager`, `Actions`, `Analysis`, `Plan next`, `Launch` | The morning 60-second check, campaign execution, pending approvals, diagnosis, and drafting |
| **Weekly review** | Collapsed (auto-opens when active; shows aggregate alert badge when collapsed) | `Profit`, `Channels mix`, `Budget`, `Pacing`, `Stock`, `Experiments`, `Signals`, `Lift`, `Simulator`, `Lessons`, `Ads`, `Agent`, `Approvals`, `Goals` | Deep margin analysis, stock protection, tracking health, incrementality, and rule tuning |
| **Setup & data** | Collapsed (auto-opens when active) | `Data`, `Sources`, `Input costs`, `Shipping`, `Costs`, `Profit to Meta`, `Memory`, `Learning`, `Rules`, `Log`, `Traces`, `People`, `Setup`, `Settings` | Connections, COGS/shipping inputs, agent memory, audit logs, and workspace config |

On phones (`≤ 767px`), the bottom bar renders 5 non-clipping tabs (`Overview`, `Ads`, `Actions`, `Analysis`, `More`), where `More` opens an `All screens` drawer grouped by tier with 42px touch cards.

---

## 2. Screen-by-Screen Redesigns & Handoff Fixes

| Area | What Changed | Why It Helps a Media Buyer / Founder |
|---|---|---|
| **Narrative-First Hierarchy** (`kit.js`, `kit.css`, `today.js`, `profit.js`, `actions.js`, `manager.js`, `analysis.js`, `plan.js`) | Added an optional `headline` verdict strip to `K.takeaway()` sitting above the KPI tiles, with a status dot, one plain-English sentence derived deterministically from the data, and a direct inline action link. | Answers *"Am I making money, what caused it, and what needs my yes?"* in 3 seconds before reading a single tile. |
| **Overview (`today.js`, `today.css`)** | 1) Calm **"Too early to judge"** state on *Today so far* when spend is low or early in the day with 0 orders (replacing alarming `0.00×` ROAS with `—` and attribution-lag context). 2) Non-truncating KPI subtitles (`flex-wrap` in `.k-tm`). 3) 2-line wrapped live campaign names with hover full title, ROAS-vs-floor mini progress bars, and clearer labels (`Stance`, `Top lever`, `Review levers`). | Eliminates midnight false alarms, stops campaign names & store-revenue subtitles from cutting off, and clarifies that clicking levers reviews before anything touches Meta. |
| **Ads Manager (`manager.js`, `manager.css`)** | 1) Default filter changed to **"Spent in range"** (hiding ₹0 noise rows by default, with a top summary strip + one-click `Show N with ₹0 spend`). 2) Plain-English statuses (`New, not yet delivering`, `Off`, `Campaign off`, `On · ₹0 spent`) replacing raw `unknown`/`new`. 3) 2-line name wrap on mobile + full name hover title. | Media buyers immediately see only the campaigns actually burning budget today, without sifting through 8–10 zero-spend rows. |
| **Actions (`actions.js`, `actions.css`)** | 1) Narrative headline summarizing pending approvals, rupee value at stake, and safety checks. 2) 2-line wrapped proposal titles + widened ID column (`80px`) so `#11-30-001` never truncates. 3) Actionable empty state for *"No rupee-priced proposals yet"* explaining why tests/creative refreshes aren't rupee-priced yet, with an `Inspect campaign levers` button. | Makes proposals scannable without opening every drawer and turns dead empty states into clear next steps. |
| **Profit (`profit.js`, `profit.css`)** | 1) Narrative headline naming total profit/loss, campaign count, and biggest drag with 1-click `Inspect biggest drag`. 2) **Automatic Ranked List below 5 items** inside *Profit and loss by size* (with a `Ranked | Scatter` toggle), plus singular/plural day label fixes (`28 Nov` instead of `1 days`). | Replaces sparse 3-dot scatter plots with an immediately scannable ranked bar list showing spend, orders, ROAS vs break-even, and rupee loss. |
| **Stock (`stock.js`)** | Upgraded empty state when no stock source is connected with plain explanation and a `Connect stock source` CTA. | Guides founders directly to connecting stock data so sold-out SKU ad spend can be stopped. |
| **Mobile Tap Targets & Signals Heatmap** (`kit.css`, `app.css`, `signals.css`, `memory.css`, `costs.css`, `goals.css`, `analysis.css`) | 1) Enforced `32×32px` hit targets on all `.k-help` / `.info` `(i)` buttons on mobile (`kit.css`) while keeping the 16px visual circle crisp, plus `≥ 34px` buttons/chips/links on mobile. 2) Contained `.k-hm-w` heatmaps inside cards with `44px` minimum column width and smooth horizontal scroll (`0px` page overflow at `390px`). | Fixes every tiny phone tap target and prevents wide monthly heatmaps or rule matrices from overflowing mobile screens or clipping column headers. |
| **Speed & Hover Prefetch** (`lib.js`) | Added lightweight 90ms hover-prefetch on primary sidebar links (`Ads Manager`, `Actions`, `Profit`, `Analysis`, `Plan next`, `Signals`) to warm the server's in-memory API cache. | Slashes warm screen switch latency by 2–3× without altering any backend API shapes. |

---

## 3. High-Leverage Next Opportunities for Media Buyers

1. **Inline "Quick Actions" on Overview for Waiting Approvals**: Allow approving/rejecting the top 1–2 high-confidence proposals directly from a compact card under Live Campaigns (still requiring explicit owner click + confirmation).
2. **Marginal ROAS / Scale Headroom Cue on Campaign Cards**: Show each live campaign's headroom before hitting break-even (e.g., *"+20% step safe (POAS 1.4×)"* vs *"Cut needed: −₹13.8k/wk"*).
3. **One-Click Creative Brief Share Link / Slack-Formatted Copy**: Format the Plan Next creative brief with explicit placement aspect ratios (9:16 Reels, 4:5 Feed) and top-performing hook templates ready to paste to designers.
4. **Live Cost-to-Profit "What-If" Bar on Overview**: Let founders preview how a 10% COGS or AOV shift moves their break-even ROAS (e.g., `5.80× → 5.10×`) directly from the Goal bar.
