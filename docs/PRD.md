# Meta media buyer agent: product requirements

Version 1.4 (28 Nov 2026). This covers the agent, its data pipeline and the local console as one owner installs and
runs them. SPEC.md is the command and file reference; this file says what the product must do and why.

## Who it is for

- **A D2C founder** running Meta ads for one brand, who wants a buyer that watches the account every day, explains what
  it sees in plain words, and changes nothing without a yes.
- **An agency** running many brands from one install. Each brand's keys, data and memory sit behind its own wall.

## The job

Every morning the owner should know, in one screen: what Meta spent yesterday, what the store really sold, the gross
profit after product cost, and the one or two changes worth making, each with the money it moves and a button to say
yes or no. The agent never spends, pauses or publishes on its own until the owner turns that on.

## Principles

1. **Profit, not ROAS.** Every number the agent acts on is gross profit: store sales minus refunds minus cost of goods
   (with input-price moves such as gold) minus shipping, gateway and returns. Meta's own claimed sales are shown, never
   trusted alone.
2. **Owner's yes before any change.** Dry run is on at install. A pause, a budget change or a new ad is a ticket; the
   owner approves it in the console, email, Slack or WhatsApp. With dry run on, an approved ticket only records what it
   would have done.
3. **Read-only by default.** Meta, the store and the cost sheet are read with read-only access. Writing to Meta needs a
   separate switch and the owner's yes per change.
4. **Plain words.** Copy reads at grade 8. Every chart says what it means in one sentence above it.
5. **Brand wall.** One brand's data never reaches another brand's screens, prompts or files.

## The pipeline (one night)

| Time (brand's zone) | Step | How |
|---|---|---|
| 00:01 | Meta, yesterday plus late purchases on the last 28 days | Meta Ads connector in the owner's Claude (no token), or a read-only token on the API route |
| 00:01 | Store daily totals and SKU lines | Store API (Shopify, WooCommerce), the store's Metabase cards, or the newest export in inputs/drop/ |
| 00:01 | Product costs | The owner's Google Sheet (base cost per SKU, metal share), saved by the nightly AI run or read by link |
| 00:01 | Input prices (if any) | Each input material's daily price, for example gold or silver close x USD/INR x import duty for jewellery; past orders are costed at their own day's price |
| 00:01 | Load and check | Warehouse (DuckDB) reload, then checks: Meta days add up, no duplicates, store revenue against the owner's own report, freshness |
| 00:45 | Rules | The agent's rules run on the fresh data and write tickets with the money each one moves |
| Every 5 min | Approvals | A yes from any channel is matched to its ticket; the change is made, or recorded as a dry run |
| Monday 08:00 | Weekly review | Creative labels, slices, kill-or-scale, audiences, lessons |

A step that fails keeps yesterday's data and says why in the sync report and the console's status bar.

## The console (localhost)

| Screen | What the owner does there |
|---|---|
| Today | Yesterday and the last 7 days: spend, store sales, gross profit, POAS; what changed and why |
| Setup | How far the brand is from a working agent; the next command to run |
| Actions | Tickets waiting for a yes, with the money each one moves; approve or reject |
| Ads | Every campaign, ad set and ad with status and 7-day numbers; pause or turn on (a ticket, dry run while it is on); refresh data |
| Budget, Profit, Costs, Signals, Simulator, Goals | The analysis screens: budget steps, profit by campaign, cost model, tracking health, what-if, targets |
| Lessons | What the agent has learned about this account, with the evidence |
| Rules | The rules the agent follows now, the numbers it uses for this brand, when each last fired |
| Data | Every warehouse table with rows and freshness; preview, filter, download |
| Log | One timeline: syncs, agent runs, tickets and dry-run results, and who changed what in Ads Manager |
| Agent | On or off, dry run, sending, last run, next run, the timers |
| Settings | Approval rules, caps, channels (email, Slack, WhatsApp) with set or not set; a test message only while sending is on |

## Safety switches (all off at install)

| Switch | Where | What it allows |
|---|---|---|
| `act.dry_run: false` | brand workspace.yaml | Approved tickets change Meta for real |
| `alwayson.send: true` | brand tuning | The agent sends messages (approval requests, alerts) |
| Agent on | console Agent screen | Timers fire and runs happen (on after install; off stops everything) |

## Done means

- A fresh install reaches a working agent by following the Setup screen alone.
- The warehouse holds yesterday's Meta and store data by 01:00 every day, and the console says so.
- Gross profit for any day uses that day's costs, including metal price.
- Every change the agent proposes, approves or makes appears in the log with who and when.
- With dry run on, nothing reaches Meta, proven by tests.

## Not in this version

- Hosted (cloud) running; the laptop must be on for the nightly run.
- Writing to Meta through the connector without a person's Claude session (an approved change waits for the next AI run).
- Creative generation inside the console.
