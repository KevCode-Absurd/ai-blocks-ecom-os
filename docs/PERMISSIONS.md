# Permissions, approvals and safety

This guide is for the brand owner. It explains what access AI Blocks D2C OS needs, how to give it the least access
that still works, how to say yes or no to its proposals, and how to take access back whenever you want. Sections 1 to
9 cover Meta ads and your store data, the first area most brands set up. Section 10 covers the keys for the other
areas, and section 11 covers approvals.

The short version is that **the app only reads**: it studies your ad account, your pixel and your store orders, and
then it writes proposals and drafts for you to review. It cannot change your ads unless you later decide to give it a
separate key, and even then it needs your approval on every single change. It never sends a message to your customers
and never publishes to your store.

## Contents

1. What the agent needs at a glance
2. Meta: a read-only system user and token
3. Meta: pixel (dataset) access for the tracking check
4. Store export: Shopify or WooCommerce order lines
5. Google Analytics 4 (optional)
6. Claude plan (how the agent runs)
7. Gemini key (optional, for creative labels)
8. How much the agent may do: autonomy levels
9. How to take access back
10. Keys for the other areas
11. Approvals: say yes or no in one tap

## 1. What the agent needs at a glance

| Permission | What it lets the agent do | What breaks without it |
|---|---|---|
| Meta `ads_read` on a system user token | Read campaigns, ad sets, ads, creatives, results by month and day, the change history and audiences | Nothing runs. The agent has no account to study. |
| Ad account role "View performance" for that system user | Lets the token see this one ad account | The puller says it cannot see the account. |
| Pixel (dataset) view access | Read event counts and match quality for the last 27 days | Tracking check returns WARN, so no "scale up" proposal can pass. |
| Store order export (hashed customer id) | Repeat buyers, first-product to next-product paths, real profit per campaign through UTMs | Repeat and profit reports run on simulated orders and are stamped SIMULATED. No proposal may use them. |
| Monthly store totals | MER (all sales vs all ad spend) and how much of Meta's claim shows up in real orders | Only Meta's own numbers are used, and every number says so. |
| Product costs (COGS) | Profit per rupee of ads (POAS), not just ROAS | The agent falls back to ROAS and MER and says so on every number. |
| GA4 Viewer (optional) | A second view of traffic and sales by source | Nothing breaks. One cross-check is skipped. |
| Your Claude plan | The agent's thinking runs inside Claude Code on your own plan | Nothing runs. |
| Gemini key (optional) | Labels what is in each ad image and video | Creative analysis uses copy, format and numbers only. |
| Meta `ads_management` (separate key, level 2 only) | Make a change you approved, one ticket at a time | Nothing. This is off by default, and we recommend keeping it off at first. |

## 2. Meta: a read-only system user and token

A **system user** is a robot account that lives inside your Meta Business portfolio. Because it is not a person, it
never logs in, it has no password, and it does not disappear when a staff member leaves the company. You give it the
smallest role that does the job, and you can remove it at any time without touching anyone else's access.

Meta renames its menus from time to time, so if a label below looks a little different on your screen, pick the
closest match and carry on.

### Step 2.1: open Business Settings

Go to business.facebook.com, choose the business that owns your ad account, and open **Settings** (also called
Business Settings). You need to be an admin of the business for the next steps, although your staff do not.

### Step 2.2: make the system user (Employee, not Admin)

1. Go to **Users > System users > Add**, and give the system user a clear name such as `ai-media-buyer-read` so that
   anyone who looks at the list later knows what it is for.
2. Set its role to **Employee** and save. Do **not** pick Admin, because an Admin system user can manage the whole
   business, including people, payment methods and every ad account.

### Step 2.3: give it one ad account, with view access only

1. With the system user selected, click **Assign assets** (or **Add assets**), pick **Ad accounts**, and choose the ad
   account you want the agent to study.
2. Choose partial access and switch on **View performance** only. Leave "Manage campaigns", "Manage ad account" and
   full control switched off, then save.
3. If you run more than one ad account, assign only the one the agent should study, since it never needs the others.

### Step 2.4: make sure there is an app

Every Meta token belongs to an app. Your business may already have one from a Shopify or Klaviyo setup, but a new app
used only for this is cleaner and easier to remove later.

1. Go to developers.facebook.com, open **My Apps > Create app**, choose the **Business** type, and link the app to
   your business.
2. Add the **Marketing API** product to the app. You do not need to submit the app for Meta's review just to read
   your own account.
3. Back in Business Settings, open **Apps**, check that the new app is listed, and assign it to the system user if
   Meta asks you to.

### Step 2.5: make the token with `ads_read` only

1. In **Users > System users**, select your system user, click **Generate new token**, and pick the app.
2. Choose how long the token should last, using the advice in the next step.
3. Tick **`ads_read`** and nothing else. The ad results the agent needs all come with `ads_read`, so only add
   `read_insights` if a later version of this guide tells you to.
4. Make sure `ads_management`, `business_management`, `catalog_management` and every `pages_manage_...` permission are
   left unticked, because the puller refuses to run with a token that holds any of them.
5. Click **Generate token**. Meta shows the token only once, so copy it straight into the `.env` file described in
   step 2.7 rather than anywhere else.

### Step 2.6: choose between no expiry and 60 days

| Choice | Good | Bad |
|---|---|---|
| **Never expires** | Daily pulls keep working. Nothing to remember. | If it leaks, it works until you revoke it. |
| **60 days** | A leaked token stops working by itself. | Pulls stop when it runs out, until you make a new one. |

We suggest picking **60 days** for the first two months, while you get used to the agent and the way it works. Once
you trust the setup and the token sits only in `.env` on one computer, a token that never expires is reasonable, as
long as you check the system user's access every quarter. The puller prints the expiry date at the start of every run,
so you will see the end date coming well before it arrives.

### Step 2.7: store the token in the brand's `.env` file and nowhere else

1. Open the brand folder (`clients/<your-brand>/`) and find the file called `.env`. If it does not exist yet, copy
   `.env.example` and rename the copy to `.env`.
2. Add one line that starts with `META_ACCESS_TOKEN=` and continues with the token itself, with no spaces or quotes,
   and then save the file.
3. Git ignores `.env`, so the token is never committed or shared with the code. You can confirm this by running
   `git check-ignore -v clients/<your-brand>/.env`, which should print the `.gitignore` rule that covers it.

Never put the token in a chat with Claude or with anyone else, and never put it in an email, a Slack message, a
support ticket or a screenshot. It also does not belong in code, in a spreadsheet, or in any file other than `.env`.
If you think it has leaked, revoke it as shown in section 9 and make a new one, which takes about two minutes.

### Step 2.8: check that the token really is read-only

1. Start with a dry run, which calls nothing and simply prints the plan, by running
   `python -m core.pack pull <your-brand> --account act_<your account id> --dry-run`.
2. Then run the real pull with the same command but without `--dry-run`. Your ad account ID is shown in Ads
   Manager, in the account menu at the top left, and you add `act_` in front of the number.
3. Before it reads any ad data, the puller asks Meta which permissions the token holds, using `/me/permissions` and
   `/debug_token`. It stops if the token has any write permission (for example `ads_management`,
   `business_management` or `pages_manage_ads`) and explains how to make a read-only token instead.
4. It also stops if `ads_read` is missing, and it stops if it cannot read the permissions at all, because it never
   guesses about safety. When everything is in order, it prints `token is read-only` with the scopes and the expiry
   date, and then it carries on.
5. The puller itself only sends read requests (GET) to graph.facebook.com. With the optional `--async` flag it also
   starts Meta's "async report" jobs, which read results and change nothing in the account. Every reply is saved in
   `meta/raw/` with the token removed, so you or your accountant can see exactly what was read.

The first full pull reads up to 37 months of results, which is the most Meta keeps, along with about two years of
change history. On a large account this can take an hour or more. If it stops for any reason, run the same command
again and it will pick up where it left off.

## 3. Meta: pixel (dataset) access for the tracking check

Before the agent trusts any idea to spend more, it checks whether your pixel and Conversions API send good purchase
data. For that check, the system user needs to see your pixel, which Meta now calls a **dataset**.

1. In Business Settings, open **Data sources > Datasets** (or **Pixels**) and pick the pixel your ads optimise for.
2. Click **Assign people** (or **Assign partners**), choose your system user, and pick the view-only option while
   leaving "Manage" switched off.
3. You do not need a new token, because the same `ads_read` token can read the pixel once the system user has access.

If you skip this section, the pull still works, but `meta/signal.json` records the error and the tracking check
returns WARN, which means no proposal to spend more can pass.

## 4. Store export: Shopify or WooCommerce order lines

Meta only sees part of your sales, while your store sees all of them. The agent therefore needs one row for every item
sold since you started running ads, with the columns below (the template is
`agents/d2c-meta-media-buyer/templates/order_lines.csv`):

`order_id, line_id, customer_id, order_ts, sku, product_name, metal, product_type, quantity, price, discount,
payment_mode, status, returned, refund, utm_source, utm_medium, utm_campaign, utm_content`

The `status` column matters a great deal, because cancelled, pending and refunded orders have to be told apart from
orders that were actually paid.

### Who should do the export

Use a staff account for the export rather than the owner login, so that access can be removed later without any risk
to the store itself.

- On **Shopify**, go to Settings > Users and permissions and use a staff member who has **Orders** access, including
  export, and **Analytics** or **Reports** access for the monthly totals. Export the orders from **Orders > Export >
  All orders > CSV for Excel**, and get the monthly totals from **Analytics > Reports > Sales over time**, grouped by
  month.
- On **WooCommerce**, a **Shop manager** account is enough. Line items usually need an order export plugin (or the
  **WooCommerce > Orders > Export** screen if your version has one), and the monthly totals come from
  **Analytics > Orders**.
- For a **custom store**, the SQL in `agents/d2c-meta-media-buyer/data_contract.yaml` (under `order_lines`) already
  hashes the email for you.

### Personal data: hash it or drop it before it enters the folder

The agent never needs to know who a customer is; it only needs to know that two orders came from the same person, and
a one-way hash gives it exactly that without revealing anyone's identity.

1. Export the file to a folder **outside** the brand folder, such as Downloads, so that raw personal data never sits
   next to the agent's files.
2. Replace each email (or the phone number, when there is no email) with a **SHA-256 hash**. Trim the email and turn
   it into lower case first, so that the same person always ends up with the same id.
3. **Drop** names, emails, phone numbers, street addresses and order notes. Keep the city or state only if you want
   the agent to look at regions. State and postal code are the finest location the app ever keeps; GA4 data keeps
   region only.
4. Save only the cleaned file as `clients/<your-brand>/inputs/order_lines.csv`, and delete the raw export from
   Downloads once you are done.

Here is a starting script for a Shopify CSV. Column names vary by store and by the apps you use, so check them against
your own export before you run it.

```python
import hashlib, pandas as pd
raw = pd.read_csv("orders_export.csv")  # your store export, saved next to this script
def h(x):
    x = str(x or "").strip().lower()
    return hashlib.sha256(x.encode()).hexdigest() if x and x != "nan" else None
out = pd.DataFrame({
    "order_id": raw["Name"], "line_id": raw.index, "customer_id": raw["Email"].map(h),
    "order_ts": raw["Created at"], "sku": raw["Lineitem sku"], "product_name": raw["Lineitem name"],
    "quantity": raw["Lineitem quantity"], "price": raw["Lineitem price"], "discount": raw["Discount Amount"],
    "payment_mode": raw["Payment Method"], "status": raw["Financial Status"], "refund": raw["Refunded Amount"],
})
out.to_csv(r"clients\your-brand\inputs\order_lines.csv", index=False)   # no names, emails, phones or addresses
```

Fill in `metal`, `product_type`, `returned` and the `utm_*` columns from your product list and your order notes or
attribution app, if you have them. Leaving them empty is fine, because the agent states clearly what it could not do
without them.

## 5. Google Analytics 4 (optional)

If you use GA4, add whoever operates the agent (you or your analyst) as a **Viewer** on the property, under Admin >
Property access management. A Viewer can read reports but cannot change any settings. Export the traffic acquisition
report by month as a CSV into `inputs/`. Skipping this step breaks nothing, and the agent simply leaves out one
cross-check.

## 6. Claude plan (how the agent runs)

The agent runs inside **Claude Code on your own Claude plan**, such as Pro or Max. You sign in to Claude Code once on
the computer that holds the brand folder, and the default engine (`--engine subscription`) uses that sign-in for every
run.

You do **not** need an Anthropic API key, and you should not put one in `.env`. The runner removes API keys before it
starts, so a run cannot bill an API account by accident. The brand folder stays on your computer, and Claude reads the
files a job needs only while that job runs. Usage counts toward your plan's limits, where a full history review is the
heaviest job and the daily checks are light.

## 7. Gemini key (optional, for creative labels)

The creative analysis can label what appears in each ad, such as people, product close-ups, text on screen and the
hook in the first few seconds. It uses Google's Gemini model to do this.

1. Make a key at aistudio.google.com under **Get API key**, using a Google account that belongs to the business
   rather than a personal one.
2. Set a monthly spending cap, or stay on the free tier while you try it, so that a mistake cannot run up a large bill.
3. Add a line that starts with `GEMINI_API_KEY=` to the brand's `.env` file, followed by the key.

Only your ad images, video frames and ad copy are sent to Gemini, and no customer data is ever included. Without a
key, the creative analysis uses copy, format and numbers only, and `python -m core.pack doctor <brand>` tells you so.

## 8. How much the agent may do: autonomy levels

The pack has two levels, set by `autonomy.level` in `tuning.yaml`. There is no level 3, so the agent never acts on its
own.

### Level 1: shadow (the default)

At level 1 the agent reads your data and writes **proposals**, which it calls tickets. A ticket might suggest pausing
an ad set, moving 15% of a budget to another campaign, or testing a new creative, and each one shows the numbers behind
it and the rule it was checked against. Nothing changes in your account, so you either act on a ticket yourself in
Ads Manager or ignore it, and only the read-only token from section 2 is ever used.

### Level 2: you approve each change

At level 2 the agent prepares the exact change as a dry-run diff that shows the old value, the new value and the
reason. To apply it, the agent needs a **second, separate token** with `ads_management`, kept apart from the read
token (for example as `META_WRITE_TOKEN` in a different file that you only load when you approve a change). The
read-only puller refuses to use any token that can write, on purpose, so that the two can never be mixed up.

Every single change at level 2 needs your recorded approval for that ticket. The hard rules are also checked in code
before anything is sent: no budget jump above 20% within 48 hours, nothing above your daily spending cap, no pausing
before an ad set reaches 1.5 times your target cost per purchase, and no scaling or pausing while the tracking check
is failing.

### Why we recommend keeping write access out at first

We recommend keeping the pack at level 1, with no write token anywhere on the computer, until you have **reviewed at
least four weeks of proposals**. During those weeks, mark each ticket as agree or disagree based on whether you would
have made the same call. Check whether the tickets you acted on actually worked after 7, 14 and 30 days, which the
record keeper tracks for you. If the agent ever proposes something that breaks one of your own rules, add that rule to
`knowledge/founder_rules.jsonl` so that it never happens again.

Four weeks covers a full budget cycle and usually at least one sale or slow week, and it produces enough tickets to
judge the agent fairly. There is also a simple difference in risk: if a read-only token leaks, the worst case is that
someone sees your numbers, but if a write token leaks, someone can spend your money. A write token should therefore
exist only once you know the agent is worth it, and even then it should expire after 60 days.

## 9. How to take access back

Any one of the steps below stops the agent from reading your account, and if you think a token has leaked, you should
do the first one straight away.

1. **Revoke the token** in Business Settings > Users > System users, by selecting your system user and clicking
   **Revoke tokens** (or by removing the app from the system user). Then delete the token line from `.env`.
2. **Remove the ad account** from the same screen, under the system user's assigned assets.
3. **Remove the pixel** under Data sources > Datasets, by taking the system user off that pixel.
4. **Delete the system user** under Users > System users, which ends every token it ever had in one step.
5. **Delete the Gemini key** at aistudio.google.com if you made one.
6. **Remove the store and GA4 access** by deleting the staff account or the Viewer access you added.

To confirm that access is really gone, run `python -m core.pack pull <your-brand> --account act_...` once more. It
should stop with "the token is not valid" or "could not read this token's permissions", which proves the agent can no
longer read anything.

The data you already pulled stays in `clients/<your-brand>/` on your computer. Delete that folder as well if you want
the data gone too.

## 10. Keys for the other areas

Every key goes in the brand's own `clients/<brand>/.env`, typed by you. The app never asks you to paste a key into a
chat, and the console shows only whether a key is set, never its value. Store, Meta, courier, email and approval keys
are walled to one brand. Tool keys (AI, media, crawl and speed tools) may be shared from the install's own `.env`
(`core/env_util.py` lists both groups).

| Area | Keys in `.env` | What they turn on | Without them |
|---|---|---|---|
| Store | `SHOPIFY_ACCESS_TOKEN` (read scopes), or `WOO_CONSUMER_KEY` and `WOO_CONSUMER_SECRET` (read) | Orders, products and stock read straight from the store | A CSV export in `inputs/drop/` works the same |
| Store reports | `METABASE_API_KEY`, or `METABASE_USERNAME` and `METABASE_PASSWORD` | Daily store totals and SKU lines from the store's Metabase | CSV exports |
| Google Ads | `GOOGLE_ADS_DEVELOPER_TOKEN`, `GOOGLE_ADS_CLIENT_ID`, `GOOGLE_ADS_CLIENT_SECRET`, `GOOGLE_ADS_REFRESH_TOKEN`, `GOOGLE_ADS_LOGIN_CUSTOMER_ID` | Read-only sync of campaigns, search terms and keywords | A CSV export; the Google screens stay blank until one is added |
| Email and SMS | `KLAVIYO_PRIVATE_API_KEY`; `WHATSAPP_TOKEN` and `WABA_ID`; `ONESIGNAL_API_KEY` | Pull what is live, and push drafts after you see the exact payload | Drafts and exports still work; Claude's Klaviyo connector also works |
| Creative renders | `GEMINI_API_KEY`, and the image and video tool keys you choose | Image labels, images and video clips | Briefs, scripts and copy still work |
| SEO and pages | `FIRECRAWL_API_KEY`, `PAGESPEED_API_KEY`, `GTMETRIX_API_KEY` | Site crawls and speed tests | Audits run on what can be read without them, and missing numbers stay marked as not measured |
| Founder money | `SHIPROCKET_EMAIL` and `SHIPROCKET_PASSWORD` (an API user, not your own login) | Courier orders, charges and COD payouts | Files from a signed-in browser tab or an export |

Writes to these platforms are drafts only: a Klaviyo template or draft campaign, a WhatsApp template submitted for
review, a OneSignal draft. A push needs your click, follows the brand's `retention.platform_writes` setting, and is
logged with who and when. Pages and theme sections are files you install yourself; the app never edits a live store
theme.

## 11. Approvals: say yes or no in one tap

The app never changes your ads on its own unless you told it it may. Every other change waits for your yes. This
guide shows how to get those questions where you already are: email, Slack, WhatsApp or Teams.

Pick one channel. Email is free and works today. You can switch later.

Open the console's **Approvals** screen while you set up. It shows which channel is set, who may approve, which
`.env` names are filled in (it never shows the values), exactly what each waiting change would look like on each
channel, the outbox and every decision so far. The same steps as below are there, ticked when your files show them
done.

### Before you start

- Two files hold the setup, both in your brand folder (`clients/<brand>/`):
  - `approvals.yaml`: which channel, and who may approve. Copy it from
    `agents/d2c-meta-media-buyer/templates/approvals.example.yaml`.
  - `.env`: keys and passwords. One `NAME=value` per line, no quotes. Never share this file or put it in git.
- Nothing is sent while the brand's sending switch is off (Agent screen). Until then every message goes to
  `outputs/act/outbox/` so you can read it first.
- Dry run stays on until you say go live. Even an approved change is not made in Meta while it is on.
- Every approve, reject or edit is saved twice: in the decision ledger (who, when, which channel) and as an eval case
  labelled with your call. Traces > Evals re-checks those cases each time the rules change.

### Email (free, works today)

You get one email after each daily run. It lists every change that waits on you, numbered. You reply with one line:

| Reply      | What happens                         |
|------------|--------------------------------------|
| `YES`      | approve all of them                  |
| `YES 1 3`  | approve only numbers 1 and 3         |
| `NO 2`     | reject number 2                      |
| `NO`       | reject all of them                   |

Anything you do not name keeps waiting. A reply works for 72 hours. A second reply about a change you already
decided is refused, so an old email can never undo a decision.

Steps:

1. Make a mailbox just for the agent. A new Gmail account is fine. Using a separate mailbox matters: your replies
   then carry your mail server's DMARC result, which the agent checks before it counts a reply.
2. In that Google account, turn on 2-Step Verification. Then open https://myaccount.google.com/apppasswords, make an
   app password and copy the 16 letters.
3. Add to `.env`:

   ```
   AGENT_EMAIL=the-agent-mailbox@gmail.com
   AGENT_EMAIL_APP_PASSWORD=the 16 letters
   APPROVAL_LINK_SECRET=any long random text
   ```

   Make the random text with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
   Not Gmail? Use `SMTP_URL=smtps://user%40host:password@smtp.host:465` and
   `IMAP_URL=imaps://user%40host:password@imap.host:993` instead of the first two lines.
4. In `approvals.yaml`:

   ```yaml
   channel: email
   email_batch: true
   email_to: you@yourbrand.com          # where the email goes
   email_approvers: [you@yourbrand.com] # only replies from these count
   ```

5. Check the mailbox logs in. This sends nothing: `python -m core.act mail-check <brand>`
6. On the Approvals screen press **Send a test email**. While sending is off it writes the email to the outbox and
   shows it to you. Read it.
7. When you are happy, turn sending on (Agent screen). The agent reads your replies from its own mailbox
   (`python -m core.act inbox <brand>`, which the always-on agent runs for you).

Optional: if you also want Approve and Reject links in the email, set `link_base_url` and `link_approvers` and make
the approvals address reachable (see "Make the approvals address reachable" below).

### Slack

You get one card per change in a channel, with **Approve**, **Reject** and **Why**. Approve asks once more before it
counts. After a tap the card changes to show who decided, and the buttons go away.

1. Go to https://api.slack.com/apps, **Create New App**, **From scratch**, and pick your workspace.
2. **OAuth & Permissions**: under Bot Token Scopes add `chat:write`. Press **Install to Workspace**. Copy the
   **Bot User OAuth Token** (it starts `xoxb-`).
3. **Basic Information**: copy the **Signing Secret**. It proves a button tap really came from Slack.
4. Add to `.env`:

   ```
   SLACK_BOT_TOKEN=the bot token
   SLACK_SIGNING_SECRET=the signing secret
   ```

5. **Interactivity & Shortcuts**: turn it on. Set the Request URL to your approvals address plus `/slack`, for example
   `https://approvals.yourbrand.com/slack` (see "Make the approvals address reachable" below).
6. In Slack, invite the app to the channel you read: `/invite @your-app`. Open the channel's details; the channel ID is
   at the bottom. Copy each approver's member ID (their profile, **More**, **Copy member ID**).
7. In `approvals.yaml`:

   ```yaml
   channel: slack
   slack_channel_id: C0123456789
   slack_approvers: [U0123456789]     # only these people's taps count
   ```

A tap from anyone not on the list is refused. A tap with a bad signature, or one older than 5 minutes, is refused.

### WhatsApp

You get the change as a WhatsApp message with **Approve**, **Reject** and **Why** buttons. WhatsApp allows buttons
like these only within 24 hours of your last message to the agent's number. Outside that window the agent sends an
approved template with **Approve** and **Reject** quick replies instead. Both work the same way.

1. At https://developers.facebook.com/apps make a **Business** app and add the **WhatsApp** product. Add the number
   the agent sends from and verify it.
2. In Business settings, **System users**: make a system user, give it the app, and generate a permanent token with
   `whatsapp_business_messaging`. That is `WHATSAPP_TOKEN`.
3. **WhatsApp, API Setup**: copy the **Phone number ID**.
4. **App settings, Basic**: copy the **App secret**. It proves a tap really came from WhatsApp.
5. Add to `.env`:

   ```
   WHATSAPP_TOKEN=the permanent token
   WHATSAPP_PHONE_NUMBER_ID=the phone number id
   WHATSAPP_APP_SECRET=the app secret
   WHATSAPP_VERIFY_TOKEN=any text you choose
   WHATSAPP_OWNER_NUMBER=your number, digits only, with country code
   ```

6. **WhatsApp, Configuration**: set the callback URL to your approvals address plus `/whatsapp`, the verify token to
   the same text as `WHATSAPP_VERIFY_TOKEN`, and subscribe to **messages**.
7. In WhatsApp Manager, **Message templates**, make a template:
   - name `aib_approval`, category **Utility**, language **English**
   - body: `Your media buyer asks: {{1}}. Why: {{2}}. {{3}}. Ticket {{4}}.`
   - two quick-reply buttons: `Approve` and `Reject`

   Wait for Meta to approve it (often minutes, sometimes a day).
8. Approver numbers are kept only as a hash. Make yours with
   `python -c "from core.act.approvals import hashed; print(hashed('+<your number>'))"` and put it in
   `approvals.yaml`:

   ```yaml
   channel: whatsapp
   whatsapp_approver_hashes: [the hash]
   ```

Tip: send any message to the agent's number each morning. That opens the 24-hour window, so you get the richer card
with the Why button.

### Microsoft Teams

You get a card in a Teams channel with **Approve** and **Reject**. Each opens a one-time link that asks for your
work email before it counts.

1. In the Teams channel: **More options**, **Workflows**, "Post to a channel when a webhook request is received".
   Copy the URL.
2. Add to `.env`:

   ```
   TEAMS_WEBHOOK_URL=the workflow URL
   APPROVAL_LINK_SECRET=any long random text
   ```

3. In `approvals.yaml`:

   ```yaml
   channel: teams
   link_base_url: https://approvals.yourbrand.com
   link_approvers: [you@yourbrand.com]
   ```

Links expire after 72 hours and work once.

### Make the approvals address reachable

Email replies need none of this: the agent reads its own mailbox. Slack buttons, WhatsApp buttons and Teams or email
links need an https address that reaches the small approvals endpoint on your computer.

1. Start the endpoint. It listens on this computer only:

   ```
   python -m core.act serve <brand> --port 8787
   ```

   It answers `/slack`, `/whatsapp` and `/approve` (links).
2. Put https in front of it with a Cloudflare tunnel (free). Install `cloudflared`, then:

   ```
   cloudflared tunnel --url http://127.0.0.1:8787
   ```

   It prints an address like `https://something.trycloudflare.com`. That quick address changes each time you start it.
   For an address that never changes, make a named tunnel on your own domain (Cloudflare Zero Trust, Networks,
   Tunnels) and point, say, `approvals.yourbrand.com` at `http://127.0.0.1:8787`.
3. Put that address in `approvals.yaml` as `link_base_url`, in Slack's Request URL (plus `/slack`) and in WhatsApp's
   callback URL (plus `/whatsapp`).
4. Keep both running, for example as a task that starts when you sign in. While they are off, taps fail and the
   change keeps waiting; nothing is approved by accident.

### Safety, in short

- Every tap or reply is checked: Slack's signing secret, WhatsApp's app secret, our own signature on email subjects
  and links, the approver list, and for email the sender's DMARC or DKIM result.
- A change decided once cannot be decided again from an old card or email.
- Keys live only in `.env`. The console shows whether a name is set, never its value. Approver addresses are masked
  on screen and phone numbers are stored only as hashes.
- Previews on the Approvals screen are signed with a preview key, so a link copied from there approves nothing.
