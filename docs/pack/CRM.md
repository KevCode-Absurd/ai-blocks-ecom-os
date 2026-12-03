# Clients and pipeline: the agency CRM

This guide is for agencies. It covers the sales side of the console: leads, calls, call scoring and coaching,
proposals and contracts, and getting access from a new client. If you run one brand (founder mode), you only get the
**Checklist** screen, which shows what the app can reach for your brand.

Everything here runs on your own computer or server. Leads, calls and transcripts are kept in `agency/crm/`. They
never go into a client's brand folder, and they never ship in a handover pack.

## The screens

You find them in the sidebar under **Clients & pipeline**.

| Screen | What it is for |
|---|---|
| **Sales today** | Your sales day: calls, follow-ups that are late or due, no-shows to chase, new leads and clients giving access |
| **Pipeline** | Every lead as a board, a table or a calendar. Drag a card to move it. Click a card for a side panel |
| **Calls** | Every recorded sales call with its score. Upload calls, and connect where calls come from |
| **Coaching** | One card per salesperson: the two things to work on next, with clips of teammates doing them well |
| **Learning** | The playbook, objections and how often they are won, what goes with winning, and the rubrics |
| **Contracts** | Proposals and contracts made from templates, each with a signing link |
| **Onboarding** | The access page for a new client, then **Create client** |
| **Checklist** | (under Setup & data) What the app can reach for a brand, and what is still missing |

## The pipeline

A lead moves through nine stages: New lead, Call booked, Discovery done, Sample or audit, Proposal sent, Negotiation,
Won, Lost and Nurture.

- **Board, Table, Calendar.** Pick one at the top. The board shows each stage as a column with its total monthly value.
  The table sorts when you click a header. The calendar shows next steps and booked calls by day.
- **Quick filters.** Open, Overdue next step, Due this week, Hot, High value, New this week, No-show follow-up and
  Nurture. Click one again to turn it off.
- **My leads.** Shows only the leads you own. It appears when your email is on a rep in CRM settings.
- **Search.** Brand, person, email or tag.
- **Side panel.** Click a card on the board to see the lead at a glance: stage, next step, a quick note, its recorded
  calls with scores and the last few touches. Ctrl or Cmd click, or **Open lead**, opens the full page.
- **Keys.** Press `/` to search and `n` to add a lead. On a call page, `j` and `k` step through the marked moments.

The full lead page has the next step, details, one timeline of every touch (notes, tasks, emails, stage moves, booked
calls and recorded calls with their scores), calls, recorded calls, proposals and contracts, access, tags and a change
log. The change log is chained, so if someone edits an old line in the database, the console shows it.

### Bringing leads in

Use **Bring in leads** on the Pipeline screen. All of these are read only.

| From | How |
|---|---|
| Any sheet | A CSV with columns like brand, name, email, phone, website, source, value, next step and date |
| Calendly | Export scheduled events as CSV. Or, for live bookings, point a Calendly webhook at `<public address>/p/hook/calendly` and put its signing key in `CALENDLY_WEBHOOK_SIGNING_KEY` |
| Google Calendar | Export an .ics file, or paste the calendar's secret iCal address (or set `GCAL_ICS_URL`). Calls with guests outside your own domain become leads |
| Meta lead forms | Download leads as CSV (UTF-16 is fine). Or, for live leads, point the app's leadgen webhook at `<public address>/p/hook/meta` with `META_WEBHOOK_VERIFY_TOKEN`, `META_APP_SECRET` and a read-only `META_LEADS_ACCESS_TOKEN` |

The same email, then the same web domain, merges into one lead, so a person who books twice is still one lead.

## Calls: where they come from

Open **Calls**, then **Sources**.

**First, recording consent.** Before any recorder is connected, the owner must confirm that the team tells everyone on
a call that it is recorded, at the start, every time. Many places require this by law. Until the owner confirms it,
pulls from Zoom, Google Meet and Fireflies, and recorder webhooks, are refused. Uploading a file you already have still
works.

| Source | How it works | Keys in `agency/.env` |
|---|---|---|
| **Zoom** | Server-to-Server OAuth app with the cloud recording read scopes. Turn on cloud recording and the audio transcript. **Pull last 14 days** reads each recording's transcript (VTT) | `ZOOM_ACCOUNT_ID`, `ZOOM_CLIENT_ID`, `ZOOM_CLIENT_SECRET` |
| **Google Meet** | Turn on transcripts in Meet. On Google Workspace the Meet API gives each line with its speaker. Otherwise the "Transcript" Docs that Meet saves in Drive are read | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN` (read-only scopes) |
| **Fireflies** | The Fireflies API, read only | `FIREFLIES_API_KEY` |
| **Fathom, tl;dv, Otter, Read.ai** | Point the tool's webhook (or a Zapier step) at `<public address>/p/hook/calls/<tool>/<secret>`, where tool is `fathom`, `tldv`, `otter` or `readai`. Or export the transcript and upload it | `CALLS_WEBHOOK_SECRET` (a long random value) |
| **A file** | **Upload a call**: VTT, SRT, TXT, DOCX, or a JSON export from any of the tools above | none |
| **Audio** | MP3, M4A or WAV, turned into text on this computer with faster-whisper. It is optional: install it with `.venv/Scripts/python -m pip install faster-whisper`. Without it, the console says so and asks for the transcript instead | none |

**Wispr Flow** is a dictation tool: it types what you say. It does not record calls, so it cannot be a source.

Keys go only in `agency/.env`. You add them yourself with a text editor. The console shows whether each key is set, never
its value, and never writes one into a log or the CRM database.

### Matching a call to a lead

Each call is matched to a lead in this order:

1. The email of someone on the call who is not on your team.
2. A call booked in the CRM within 45 minutes of the recording's start time.
3. A lead's brand name in the call's title.

If none matches, a pull lists the call as "no matching lead" and does not add it. When you upload a call yourself you
can pick the lead. The rep is the host's email if it matches a rep in CRM settings, else the first name of a speaker.

## Scoring a call

Every new call is scored at once with **rules**: fast, on this computer, no model. Open the call and press **Score with
Claude** for the full reading. Claude runs on your Claude plan through Claude Code, never with an API key. It takes a
minute or so.

A score is out of 100. It is the weighted average of each part of the **rubric**, scored 1 to 5. Every score must rest on
a quote from the call. When Claude gives a quote that is not in the transcript, that part is capped at 2 and says why.
A part marked "only when an objection comes up" does not count on a call with no objection.

### The call page

- **Transcript.** Every line with its time. The rep's lines are shaded. A bar on top marks the moments worth a look:
  objections, buying signals, price talk, another agency named, the next step and missed moments. Click a marker, or
  press `j` and `k`, to jump to the line.
- **Rubric.** Each part with its score, why, and the quote. Click the quote to jump to its line.
- **What went well** and **What to work on.**
- **Objections.** What worried the prospect, the rep's answer, and whether it was handled well, weakly or left open.
- **Missed moments.** Where the prospect opened a door and the rep did not ask about it, with a question to try.
- **Buying signals, risks and next steps.**
- **Follow-up email.** A draft only. Edit it, copy it and send it from your own email. Nothing is ever sent from here.
- **Suggested stage.** For example "Move to Sample or audit?". The lead only moves when someone clicks **Apply**.
- **Talk and questions.** Talk share per speaker, the longest stretch the rep talked, questions asked by each side,
  filler words, price talk and other agencies named.
- **Copy clip.** Copies a few lines around one moment, with emails and phone numbers taken out.

### Rubrics

Two rubrics come with the app: **Discovery call** and **Closing call**. A call's title and the lead's stage pick one;
you can pick the other on the call page. Edit them on **Learning > Rubrics** (owner only). Your version is saved to
`agency/crm/rubrics/<id>.yaml` and replaces the default with the same id.

```yaml
id: discovery
title: Discovery call
criteria:
  - id: budget
    title: Budget asked
    weight: 2                      # how much it counts
    good: The rep asks what they spend now and what they can spend, and gets a number.
    signals: ['budget', 'monthly spend', 'ad spend']   # words that show it, used by the rules
  - id: objections
    title: Objections handled
    weight: 2
    applies_if: objection          # only counts when an objection comes up
    good: The rep asks what is behind the worry, answers with proof and checks it landed.
  - id: talk_ratio
    title: Listens more than talks
    weight: 2
    metric: talk_ratio             # worked out from the transcript: talk_ratio, questions or next_step
    good: The rep talks less than about half the time.
```

A rubric with a bad weight or a broken signal pattern is refused with the reason.

## Coaching

The **Coaching** screen has one card per salesperson, in name order. It is for picking what to practise next, not for
ranking people.

- **Coach on these next.** The two parts where the rep is furthest below the team, weighted by how much each counts.
  Each shows what a 5 looks like and up to three clips of teammates doing it well (won deals first).
- **Score by week**, **talk share** (aim under 50%) and **questions per call**.
- **Each part against the team.** A bar for the rep and a mark for the team average.
- **Win rate by call score.** Deals grouped by their average call score, with how many deals each rests on. With fewer
  than five closed deals it says "too few deals to read much into this yet".
- **Weekly coaching note** (managers and the owner). A draft to read out or paste into your team chat. Nothing is sent.

## Learning

- **Playbook.** Suggestions from the evidence: an answer that won a deal for a common objection, a part of the call that
  goes with winning, a strong moment to copy. Only the owner can approve, edit or reject them. **Find new suggestions**
  looks again.
- **Objections.** Most common first, with how they were handled. The win rate shows once at least three deals that
  raised it have closed; before that it says "too few closed deals".
- **What goes with winning.** Each closed deal's average score per part, won against lost, with the number of deals.
  A row is only worth reading when both sides have at least five deals; until then it says "too few deals".
- **Winning moments.** Lines that scored 4 or 5, won deals first. Filter by part of the call.
- **Rubrics.** See above.

## Who sees what

The CRM uses the console's own roles (People screen): Viewer, Editor, Agent guide and Owner.

| Person | Calls they see |
|---|---|
| The owner, an agent guide, or a rep marked **manager** in CRM settings | Every call |
| A person whose email is a rep's email | Only that rep's calls, plus short clips of teammates' best moments |
| Anyone else | No transcripts |

Add reps in **CRM settings > Sales reps**, one a line: `Name, email, manager` (leave out "manager" for a rep). A rep's
upload is always filed as their own call. Only a manager or the owner can change who ran a call.

Editors can add leads, notes, calls and uploads, and score calls. Settings, deleting a lead, rubrics, the playbook,
recording consent, demo data and **Create client** are for the owner.

**Privacy.** Transcripts stay in `agency/crm/` on this computer or server. Clips and quotes on the Coaching and Learning
screens have emails and phone numbers taken out. A prospect can ask you to delete a recording: delete the lead or ask
whoever runs the install to remove that transcript.

## Proposals and contracts

On a lead, choose **New proposal** or **New contract**. It fills a template with the lead's details. Edit the fields,
then **Get signing link**. The console shows the link and a draft message to copy into your email or chat. It does not
send anything.

The client opens the link, reads the document, types their full name and ticks the agree box. The console keeps the
time, the document's fingerprint and a signed record you can download. A signed proposal moves the lead to Negotiation.
A signed contract moves it to Won and starts the access page.

This is a simple electronic signature. Check that it suits your country and the kind of agreement. Links only work for
the client when **Public web address** is set in CRM settings (for example your Cloudflare tunnel).

## Getting access from a new client

The **Onboarding** screen makes an access page for each new client: Meta ads, store orders and product costs (needed),
then Google Ads, GA4, Klaviyo and courier (optional). The client picks a way for each one, for example "add us as a
partner" or "paste a read-only token". A pasted key goes straight to `clients/<brand>/.env`. It is never shown again,
never logged and never stored in the CRM.

When the three needed items are in, **Create client** makes the brand folder. The **Checklist** then shows what the app
can reach for that brand and what is still missing, with the fix for each.

## Demo data

To try the screens, the owner can press **Add demo data** on Calls (when there are no calls yet), or run
`python -m core.crm.demo seed`. It adds three made-up reps, 25 made-up leads on example domains and about 35 calls,
some won and some lost, all marked demo. **Clear demo data** (or `python -m core.crm.demo clear`) takes every demo row
out and leaves your real leads and calls alone.

## What is not done for you

- Nothing is sent to a prospect or client: no email, no message, no invite. Links and follow-ups are drafts to copy.
- No write calls to Meta, Shopify or Google. Pulls only read.
- Live Zoom and Google Meet pulls depend on your apps and scopes. If a pull fails, the console says which key or scope to
  check, without showing the key.

## Files

| Path | What it holds |
|---|---|
| `agency/crm/crm.sqlite` | Leads, calls, transcripts, scores, the playbook and the change log |
| `agency/crm/rubrics/` | Your edited rubrics |
| `agency/crm/templates/` | Your edited proposal and contract templates |
| `agency/.env` | The CRM's keys (never shown by the console) |
| `core/crm/` | The code; `core/crm/rubrics/` holds the default rubrics |
