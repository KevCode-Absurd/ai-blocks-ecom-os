# Approvals: say yes or no in one tap

The agent never changes your ads on its own unless you told it it may. Every other change waits for your yes. This
guide shows how to get those questions where you already are: email, Slack, WhatsApp or Teams.

Pick one channel. Email is free and works today. You can switch later.

Open the console's **Approvals** screen while you set up. It shows which channel is set, who may approve, which
`.env` names are filled in (it never shows the values), exactly what each waiting change would look like on each
channel, the outbox and every decision so far. The same steps as below are there, ticked when your files show them
done.

## Before you start

- Two files hold the setup, both in your brand folder (`clients/<brand>/`):
  - `approvals.yaml`: which channel, and who may approve. Copy it from
    `agents/d2c-meta-media-buyer/templates/approvals.example.yaml`.
  - `.env`: keys and passwords. One `NAME=value` per line, no quotes. Never share this file or put it in git.
- Nothing is sent while the brand's sending switch is off (Agent screen). Until then every message goes to
  `outputs/act/outbox/` so you can read it first.
- Dry run stays on until you say go live. Even an approved change is not made in Meta while it is on.
- Every approve, reject or edit is saved twice: in the decision ledger (who, when, which channel) and as an eval case
  labelled with your call. Traces > Evals re-checks those cases each time the rules change.

## Email (free, works today)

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
the approvals address reachable (see the last section).

## Slack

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
   `https://approvals.yourbrand.com/slack` (see the last section).
6. In Slack, invite the app to the channel you read: `/invite @your-app`. Open the channel's details; the channel ID is
   at the bottom. Copy each approver's member ID (their profile, **More**, **Copy member ID**).
7. In `approvals.yaml`:

   ```yaml
   channel: slack
   slack_channel_id: C0123456789
   slack_approvers: [U0123456789]     # only these people's taps count
   ```

A tap from anyone not on the list is refused. A tap with a bad signature, or one older than 5 minutes, is refused.

## WhatsApp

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

## Microsoft Teams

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

## Make the approvals address reachable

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

## Safety, in short

- Every tap or reply is checked: Slack's signing secret, WhatsApp's app secret, our own signature on email subjects
  and links, the approver list, and for email the sender's DMARC or DKIM result.
- A change decided once cannot be decided again from an old card or email.
- Keys live only in `.env`. The console shows whether a name is set, never its value. Approver addresses are masked
  on screen and phone numbers are stored only as hashes.
- Previews on the Approvals screen are signed with a preview key, so a link copied from there approves nothing.
