# PRD-11: The agency CRM, with call scoring and coaching

Status: built (3 Dec 2026), not committed. Owner: the founder. Builder: Claude Code.

## Why

An agency runs two businesses at once: the ads it runs for clients, and the sales that win those clients. The console
covers the first. The second lives in spreadsheets, a calendar, a call recorder and a chat app, so leads slip, calls are
never reviewed, and the team does not learn from the deals it wins or loses.

So, for agency installs only, one sales area in the same console, with the same look, roles and rules:

1. **A pipeline** from first contact to a signed contract, fed by the tools agencies already use.
2. **Calls that teach.** Every sales call is matched to its lead, scored against a rubric with a quote behind every
   score, and turned into coaching for the rep and a playbook for the team.
3. **From yes to access.** A proposal and a contract with a signing link, then an access page that collects what the
   app needs for the new client, then **Create client**.

Founder installs get none of this, only the access **Checklist** for their own brand.

## What "done" looks like

- An agency owner sees every lead on a board, a table or a calendar, with quick filters, search, My leads, a side panel
  per lead and one timeline of every touch. Keys: `/` searches, `n` adds a lead.
- Leads come in from a CSV, Calendly (CSV or signed webhook), Google Calendar (ICS file or feed) and Meta lead forms (CSV
  or signed webhook). The same email, then the same domain, merges into one lead.
- Calls come in from Zoom, Google Meet, Fireflies, recorder webhooks (Fathom, tl;dv, Otter, Read.ai), a file upload
  (VTT, SRT, TXT, DOCX, JSON) or audio (faster-whisper, optional). Each is matched to its lead and rep.
- Each call has a score out of 100 against an editable rubric, a quote and a line for every part, what went well and
  wrong, missed moments, objections and how they were handled, buying signals, risks, next steps, a follow-up email
  draft and a suggested stage.
- Each rep has a coaching card. The team has a playbook the owner approves, objections with win rates, and which parts
  of a call go with winning, each with its sample size.
- Proposals and contracts are signed through a link; a signed contract starts the access page; Create client makes the
  brand folder.
- Demo data (3 reps, 25 leads, about 35 calls) shows every screen working and comes out again in one click.

## Part A: the pipeline (built first)

- `core/crm/store.py`: SQLite in `agency/crm/crm.sqlite`. Leads, contacts, activities, calls, transcripts, tags,
  documents, onboarding, reviews, playbook, settings and a hash-chained change log. Columns added later are added in
  place (`MIGRATE`).
- Stages: New lead, Call booked, Discovery done, Sample or audit, Proposal sent, Negotiation, Won, Lost, Nurture.
- `core/crm/intake.py`: CSV, Calendly, ICS (https only) and Meta lead forms. Webhooks check their signatures.
- Screens: Sales today, Pipeline (board, table, calendar, lead page, side panel).

## Part B: call sources (`core/crm/sources.py`)

| Source | Method | Notes |
|---|---|---|
| Zoom | Server-to-Server OAuth, `users/me/recordings`, the TRANSCRIPT file (VTT), past meeting participants | Read only. The token POST changes nothing |
| Google Meet | Meet REST API `conferenceRecords` > `transcripts` > `entries`, with participant names; else Drive Docs named "Transcript", exported as text | Read-only scopes (`meetings.space.readonly`, `drive.readonly`) |
| Fireflies | GraphQL `transcripts` with sentences and start times | Read only |
| Fathom, tl;dv, Otter, Read.ai | Webhook `POST /p/hook/calls/<source>/<secret>`, or an export file | `CALLS_WEBHOOK_SECRET`, constant-time compare |
| Upload | VTT, SRT, TXT (Otter, Meet Docs, `[hh:mm:ss] Name:`, `Name (mm:ss):`), DOCX (standard library), JSON | |
| Audio | faster-whisper on this computer | Optional. Without it, a clear message with the install line |

Wispr Flow is a dictation tool, not a call recorder, so it is not a source.

**Matching.** Lead: an outside attendee's email, then a booked call within 45 minutes, then a brand name in the title.
Rep: the host's email, then a speaker's first name. A pulled call with no match is listed, not added.

**Consent.** Pulls and the calls webhook are refused until the owner confirms recording consent
(`recording_consent`). Uploading a file you already have is allowed.

## Part C: rubrics and scoring (`core/crm/coach.py`)

- Rubrics are YAML: default `discovery` and `closing` in `core/crm/rubrics/`, the agency's own in
  `agency/crm/rubrics/` (same id replaces). Each criterion: weight, what "good" looks like, signals (patterns for the
  rules), optional `metric` (talk_ratio, questions, next_step) and optional `applies_if: objection`.
- **Rules scoring** (every call, at once): metrics (talk share per speaker, longest monologue, questions each side,
  filler words, next step and whether it has a date, price talk, other agencies named), a 1 to 5 score per criterion
  with the first line that shows it, objections by category and how they were handled, missed moments, buying signals,
  risks, a follow-up draft and a suggested stage.
- **Claude scoring** (one click): `models.complete(root, "sales_calls", ...)` on the owner's Claude plan through Claude
  Code, never an API key. Every quote is checked against the transcript; a score above 2 with a quote that is not there
  is capped at 2 and says so. If Claude is not reachable, the rules reading stays, with a note.
- A criterion that does not apply (no objection came up) does not count toward the score.
- The follow-up email is always a draft. The suggested stage moves the lead only when someone clicks Apply.

## Part D: coaching and company learning

- **Rep cards** (Coaching screen, name order, not a leaderboard): the two focuses (furthest below the team, weighted),
  what a 5 looks like, up to three "learn from" clips of teammates (won deals first), score by week, each criterion
  against the team, talk share, questions per call, win rate by call-score bucket with the deal count.
- **Learning screen**: the playbook (suggestions from objections answered in won deals, criteria with a gap between won
  and lost, strong moments; owner approves, edits or rejects), objections ranked with win rate once 3 or more deals
  that raised it have closed, criteria won against lost with "too few deals" below 5 a side, winning moments, rubric
  editor.
- **Weekly coaching note**: a draft on screen for managers and the owner. Nothing is sent.

## Part E: privacy and access

- Transcripts stay in `agency/crm/` on the agency's machine. They are never copied into a brand folder or a pack.
- Roles come from the console's People screen. Owner, agent guide and reps marked manager see every call. A person
  whose email is a rep's sees that rep's calls and short clips of teammates' high-scoring moments only. Anyone else
  sees no transcripts. A rep's upload is always filed as theirs.
- Clips, quotes on the Coaching and Learning screens, and the clip copy have emails and phone numbers taken out.
- Keys live only in `agency/.env` (`core/crm/envfile.py`). The console shows set or not set, never a value. Errors from
  Zoom and Google never echo the request.

## Part F: proposals, contracts and access

- Templates (proposal, contract) filled from the lead, edited per document, a signing link with an expiry, a typed name
  and agree box, a signed record with the document's hash. A signed proposal moves the lead to Negotiation; a signed
  contract moves it to Won and starts the access page.
- The access page collects Meta, orders and costs (needed) and Google Ads, GA4, Klaviyo and courier (optional). Keys
  pasted there go only to `clients/<brand>/.env`. Create client makes the brand; the Checklist shows what is reachable.

## Screens and routes

Screens (`core/console/ui/screens/`): `crm_today.js`, `crm_pipeline.js`, `crm_calls.js`, `crm_call.js` (the call page),
`crm_reps.js` (Coaching), `crm_learning.js`, `crm_contracts.js`, `crm_onboarding.js`, `access.js` (Checklist), styles in
`crm.css`. Routes: `core/console/crm_routes.py` under `/api/desk/crm/*`; public pages and webhooks in
`core/crm/public.py` under `/p/*`, refused on founder installs.

## Rules this work keeps

- Nothing is sent to a prospect or client without the owner sending it themselves: links and emails are drafts to copy.
- No write calls to Meta, Shopify or Google. Every pull is read only.
- No Anthropic API key. Claude runs on the plan.
- No client or real brand names in code, docs or tests. Demo data is made up and on example domains.
- Black and white; the one accent marks strong scores, late follow-ups and Won. Green and red stay for money.

## Not built, or not tested live

- Live Zoom, Google Meet and Fireflies pulls and the recorder webhooks are tested with a fake network and sample
  payloads, not against the real services. Field names in the Fathom, tl;dv, Otter and Read.ai payloads are read by a
  tolerant walker; a new export shape may need a small change.
- Audio needs faster-whisper, which is not installed by setup.
- The e-signature is simple (typed name, agree box, time, hash). It is not a certified signature service.
