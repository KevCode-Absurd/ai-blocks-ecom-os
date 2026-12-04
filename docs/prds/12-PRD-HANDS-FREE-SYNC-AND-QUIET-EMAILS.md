# PRD 12: Hands-free data sync, always on, and one email a day

Status: updated 4 Dec 2026 with the owner's decisions. This covers AI Blocks D2C OS. Phases 1 to 3 are built (see section 8). The free cloud test is written up in [docs/guides/free-cloud-test.md](../guides/free-cloud-test.md).

## 1. The problem in one paragraph

Each brand's data comes in through a **Claude scheduled task** every night: one per brand, at 00:04 for brand A and 00:59 for brand B. Each task is a full Claude session. It pulls everything again, and every connector step can stop and wait for the owner to click Allow. So the "nightly" sync really runs whenever the owner is awake to approve it. A separate set of timers then sends the owner 4 to 5 emails a day, one per suggested change plus a status note. Those emails are hard to read.

What we saw on 4 Dec:

| What | Where it stands |
|---|---|
| Brand A nightly sync | Started 00:04 IST. **Still running at 11:52**, nearly 12 hours later. |
| Brand B nightly sync | Started 11:34 (missed 00:59 because the laptop slept). **Waiting for a click** on a Meta read. |
| Brand B daily run | Ran before the sync, so it emailed "Sync: FAILED". |
| Emails | One email **per suggested change**, plus a daily status email. |

## 2. The owner's rules (4 Dec)

**Data**

1. The history is already in the database. Each pull brings in **only yesterday and today**. Rows are overwritten in place. No new files pile up.
2. **Today first.** It is what the app shows first. Yesterday is checked quietly in the back end.
3. **Yesterday closes on its own** after midnight (about 00:30). It is marked "settled" once the checks pass.
4. **Everything the app shows comes from the database**, never live from a connector. The connectors only bring in what changes fast: yesterday's and today's numbers, and on/off or budget changes.
5. **7 and 14 day numbers** are worked out instantly from the database, never pulled.
6. **Catalog, products and creatives** are pulled only when something new appears, or when the owner asks (a Resync button, or pasting a URL).
7. **Refresh** runs when the app opens, on the Refresh button, and every 2 hours in the day. In the cloud it runs 24/7.

**Messages**

8. **One communications agent** handles everything the owner sees. It collects what every agent has waiting, plus the decision log.
9. Each agent **scores its own items out of 10** on its own rubric: revenue, cost, brand and reputation, plus how sure it is and how urgent it is. The communications agent ranks them **P0 to P4**.
10. **One email a day at 9:00**, in priority order. The only other messages are critical alerts the owner switched on, and answers to his own questions.
11. Each item is written in **plain words**: what is happening now, what we suggest, what it touches, what we expect, the money at stake, the upside, the risks, what happens if he does nothing, and how to undo it.
12. **Sonnet writes the email, then a second pass checks it** before it goes. Every number must come from the data. If a number cannot be traced, that item falls back to a plain template.
13. The owner **replies in his own words**: "yes to all", "YES 1 3", or "no 2 because it's our best seller in the sale". The agent reads the reply, records each yes or no **with the reason**, and routes it to the right task. Rejection reasons go into the agent's memory, so the same idea comes back better or not at all.

## 3. Keys: none needed for now

Pulls go through the **same Claude connectors** the owner already uses (Meta, Shopify), run headless with `claude -p`. They are limited to read-only tools and need **no Allow clicks** (`core/act/mcp_runner.py`: an allow-list of read tools, permission mode `dontAsk`). Metabase is already a direct read where a brand uses it.

| Source | How it is pulled now | Optional key later |
|---|---|---|
| Meta | Meta connector, read-only tools, headless | A system-user token with `ads_read`. Only needed if the cloud server cannot keep a Claude sign-in. |
| Shopify | Shopify connector, read-only, headless | A Shopify app token with `read_orders` |
| Metabase | Direct, read-only user | Done |
| Shiprocket | Browser (still needs a click) | A Shiprocket **API user** (Settings > API) removes the click |
| GA4, COGS sheets | Browser / connector | One Google **service account** as Viewer removes the click |

One catch: connectors only load for a Claude **`/login` sign-in**. A sign-in made with `claude setup-token` loads no connectors. So the runner always uses the normal sign-in, on the laptop and on a server.

## 4. Pull only what changed

| Refresh | When | What it pulls |
|---|---|---|
| **Quick** | App opens (if the last pull is over 60 min old), Refresh button, every 2 hours from 08:00 to 23:00 | Today and yesterday: Meta numbers, on/off status, orders changed since the last pull. Written over the same two days in the database. |
| **Nightly close** | About 00:30 IST | Yesterday one last time, new creatives only, value rules, then the settle check |
| **Weekly re-check** | Monday's nightly close | The last 7 days of Meta again, because Meta credits late sales back to the click day for up to 7 days |

### What changes, and how often we ask for it (owner's rule, 4 Dec: "only what is fast-moving gets updated")

Everything is pulled once at setup. After that, a source is only asked again when it can actually have changed.

| Data | Changes how fast | Pulled when | Never |
|---|---|---|---|
| Today's Meta numbers (account, campaign, ad), on/off status | Every few minutes | Quick refresh, app open, Refresh button | Older days |
| Today's orders | Every few minutes | Same quick refresh (orders changed since the last pull only) | Old orders |
| Yesterday's Meta and orders | Until about midnight | Quick refreshes until it is final, then once at the nightly close | After it is settled |
| Yesterday's ad and placement rows | Once a day | Nightly close only | On every quick refresh |
| Last 7 days of Meta (account and campaign) | Late sales credited back | Monday night only | Other nights |
| Gold and silver price | Once a day | Nightly close (one number) | |
| Stock | Daily | Nightly close | |
| COGS sheet | Rarely | Only when the sheet changed since the last read | Every night |
| New campaigns, ad sets, ads, their creatives and media | When you launch something | Only the new or edited IDs, when they appear | Ones already held |
| Catalogue, product pages | Rarely | Resync button or a pasted URL | On a schedule |
| Age, gender and placement breakdowns | Slowly | Resync button | Every night |
| 7, 14, 30 day totals, ranks, charts | Derived | Worked out from the database | Pulled |

The local work follows the same rule. The nightly close rebuilds only yesterday's rows in the warehouse, not the whole history. A full rebuild runs only on Resync, a first install, or when the short update fails. The two scheduled AI looks a day (10:30, 17:30) are skipped when the checks found nothing and no new numbers arrived since the last look.

The biggest waste today is outside this app. The two Claude nightly tasks re-pull everything every night, and the old Media Buyer repo's Windows tasks run their own pulls on top. Both go away at the switch-over (section 8, phase 4).

**Settled.** Yesterday is marked settled (`outputs/sync/settle.json`) only when Meta and the store both have the full day and every number check passes. If not, the app shows why, and the next quick refresh tries again. No email.

## 5. Where it runs

| Option | Always on? | Cost | Status |
|---|---|---|---|
| **A. Laptop** | While the laptop is on. A missed night catches up when it wakes. | ₹0 | Built. Needs one Windows task per brand, which waits for his yes. |
| **B. Free cloud test** | Yes, 24/7 | ₹0 on Oracle Always Free (a card is held to check identity) | Guide written: [free-cloud-test.md](../guides/free-cloud-test.md) |
| **C. Paid cloud** | Yes | About €6 a month (Hetzner) or AWS free credits for up to 6 months | Fallback if Oracle has no capacity |

The same code runs in all three. The only extra step on a server is signing Claude in once with `/login` (it shows a link, you open it on your phone, paste back the code).

## 6. The communications agent

Code: `core/alwayson/comms.py` (collect, score, write, check, read replies) and `core/alwayson/brief.py` (lay out and queue the email).

**Collect.** Tickets from the media buyer's daily run that wait for the owner, `outputs/<desk>/owner_queue.json` from any other desk, notes the alert gate held back, and notes from the always-on worker. Anything already decided in the decision log is skipped.

**Score.** Each item gets 0-10 on revenue, cost, brand, confidence and urgency. Money is on a log scale: 4 at ₹5k a month, 6 at ₹25k, 8 at ₹1 lakh, 10 at ₹5 lakh and above. Overall = 35% the bigger of revenue and cost, 15% brand, 25% urgency, 25% confidence.

| Priority | Rule |
|---|---|
| P0 | Urgency 9+ (for example, losing money right now), or overall 8.5+ |
| P1 | Overall 7+ |
| P2 | Overall 5+ |
| P3 | Overall 3+ |
| P4 | Below 3 |

**Write and check.** Sonnet writes each item from its facts only. Then (1) a hard check: every number in the text must appear in that item's facts, and (2) a model check for anything unclear or overclaimed. Flagged items get one rewrite. If that still fails, the item uses the plain template.

**Reply.** "YES 1 3" or "yes to all" is read by simple rules, without a model. Anything with words or reasons goes to Sonnet, which returns each decision, each reason and any question. Each decision is written to the decision log in the warehouse, to `outputs/comms/log.jsonl`, and rejection reasons go to memory. The owner gets one short confirmation ("Recorded: 1. Pause …: approved"). A question in the reply goes to the agent and gets its own answer.

**Settings > Notifications** in the console: brief on or off and its time, which alerts may interrupt, the alert cap, quiet hours, wake-me, refresh interval and window, refresh on open, the weekly re-check. It also has a brief preview (plain or AI-written, never sent), the last messages, and the last decisions with reasons. Saved in `clients/<brand>/notifications.yaml`.

Defaults: brief on at 09:00; alerts on for "tracking broken" and "overspend" only; at most 2 alerts a day; quiet 22:00-08:00.

## 7. What "done" means

- 7 nights in a row with **zero clicks**, and yesterday settled by 01:00 IST (or within minutes of the laptop waking).
- Opening the app shows today's numbers no older than the refresh window.
- **One email a day per brand**, plus only the alerts he switched on.
- Every number in the email traces to the data. Every reply is logged with its reason.

## 8. Build status

| Phase | What | Status |
|---|---|---|
| 1 | Pulls narrowed to yesterday and today, overwrite in place, settle check, nightly close, quick refresh | Built (`core/alwayson/autosync.py`, `core/connect/sync.py`, `core/memory/models.py`). Tested live, read-only, on both brands: a quick refresh went from 173 s to 36 s on one brand. |
| 2 | Refresh on open, every 2 hours, Resync button for catalog and creatives | Built ("updated N min ago" in the top bar, Resync on the Ads screen) |
| 3 | Communications agent, morning brief, alert gate, reply reading, Notifications screen | Built and tested (`core/test/test_brief_comms.py`, 13 tests). Live Sonnet check passed on a pilot brand. |
| 4 | Switch over: D2C OS always-on tasks on, old tasks and Claude nightly tasks paused | **Waits for the owner's yes** |
| 5 | Free cloud test | Guide written; he signs up himself |

## 9. Decisions for the owner

1. Turn on the D2C OS always-on task for each brand, and pause the old ones (the old repo's Windows tasks and the two Claude nightly tasks)?
2. Try the free Oracle server now, or after a week on the laptop?
3. Which alerts start switched on (default: tracking broken, overspend)?
