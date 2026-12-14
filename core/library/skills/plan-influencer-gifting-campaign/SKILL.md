---
name: plan-influencer-gifting-campaign
description: "A product seeding plan: who gets product and how many units, what to ask for (and what not to), the gift note and disclosure line, tracking codes and links per creator, a dispatch and follow-up calendar, and a payback sheet that says after 30 and 60 days whether the round paid for itself in profit and reusable content. Use before sending free product to creators, when past gifting produced few posts, or when the owner wants to know what a seeding round really costs."
---

# Influencer gifting campaign

**You get:** a seeding plan for one round (usually 20 to 100 creators): the recipient list with units and cost, the ask and gift note, a code and link per creator, a dated dispatch and follow-up calendar, and a payback sheet with the 30-day and 60-day verdict rule.

## When to use

- The store wants creators to try the product before any paid deal.
- A launch needs early posts and real reactions.
- Past gifting sent lots of product and got few posts, and nobody knows why.
- The owner asks "did the last seeding round pay off?"

## Not for

- Finding and checking the creators: run `find-and-vet-influencers` first.
- Paid deals with fees and deliverables: use `write-influencer-outreach` and `influencer-contract-and-usage-rights`.
- Free samples requested through TikTok Shop's affiliate center: use `tiktok-shop-creator-affiliate-outreach`.
- Gifts to customers to drive reorders: use `post-purchase-repeat-sequence`.

## What you need

Required:

1. **Shortlist** with fit scores and who has agreed to receive product, from `find-and-vet-influencers` and `write-influencer-outreach`.
2. **Landed cost per unit** and packaging cost, from `calculate-landed-cost-per-unit`.
3. **Shipping cost** per parcel by zone or postcode band.
4. **Gross profit per order** for the gifted product, from `build-sku-profit-sheet`.
5. **Stock**: units free for gifting without risking orders.

Optional: past gifting results; what a comparable UGC video costs the store to buy (for valuing content).

Access: building codes, links and draft orders needs draft access (level 2) in Shopify. Creating real zero-value orders, sending product and messaging creators each need the client's yes.

## Before you start: the gates

1. **Round cost fits cash.** Total cost = units x (landed cost + packaging + shipping) + any withholding or tax handling. Pass when the client approves that total as cash out. Fail: cut the list.
2. **Gross profit per order known.** Needed for the payback sheet. Fail: run `build-sku-profit-sheet`.
3. **Disclosure ready.** A gift is a material connection, even unsolicited, so any post needs a label: US plain words in the post; elsewhere, the label your market's ad disclosure rules require (for example "#ad" under the UK's ASA rules). Fail: no dispatch without the note in step 4.
4. **Product works on first use.** If the benefit takes weeks, the ask and timing must allow it (step 3).

## Steps

### 1. Choose the round type

| Type | Who | Units | When |
|---|---|---|---|
| Wide seeding | 50 to 100 nano and micro | 1 each | Cheap product, broad buyer, need many posts |
| Tight seeding | 15 to 30 micro and mid with high fit | 1 to 2 each | Considered purchase, need quality reactions |
| Pre-pay test | 10 to 20 high-fit creators | 1 each | Trying creators before paid deals |

Wide seeding suits products cheap enough to send in volume. Expect most recipients not to post: one brand found about 2 in 100 gifted recipients made good content unprompted, and moved those into paid work. Plan the round on that kind of rate, not on hope.

### 2. Gift only to people who opted in

Ask first ("Can I send you one to try?") and send only to yeses. Free product earns more when the person asked for it and gave a little effort, such as filling an address form. Unrequested parcels mostly get ignored.

Before asking, give each shortlisted creator a quick fit check on evidence, one point each, on top of the vetting score:

- They already post about the moment or problem the product touches.
- Their comments hold questions from people like the store's buyers (quote only real comments; never write example comments in quote marks).
- They have said something critical about a product before, so a positive post will be believed.
- Their face, hands and sound are clear enough that a post could run as an ad later.

Ask only creators with 3 or 4 points. A creator who normally charges for posts goes on the paid list for `write-influencer-outreach`, not the gift list. Round size is the approved round budget divided by the full cost of one box (product, packaging, postage), never the other way round.

### 3. Set the ask

Default: **no posting obligation.** Say: "No need to post. If you love it and share it, please tag us and label it." This keeps goodwill and is honest.

Add a light ask only when the product is cheap and the round is wide: "If you post, a 15 to 30 second video showing it in use helps us most." For slow-benefit products (skincare, supplements), ask for a check-in at day 14 to 21, not a day-1 review. Never ask for a positive review or tie anything to a positive opinion; endorsements must reflect honest views and real use.

### 4. Write the gift note

One card in the box and the same text in a message:

- Thanks and why you picked them (one line).
- How to use it for the best result (two lines).
- "No posting needed. If you share, please label it 'Gifted' or 'Ad' at the start, and tag us." For video, ask for the gift to be said out loud and shown on screen in plain words ("[Brand] sent me this for free"); a tag or a line under the video is easy to miss.
- One open question buyers really ask, as a prompt they can answer in their own words ("Does it hold up after a week of daily use?"), never a script.
- Their personal code and link (step 5).
- Who to message with questions.

Keep unboxing cost sensible; a branded moment can cost under 0.50 US dollars per parcel at the basic level.

### 5. Set up tracking per creator

- **Code:** one per creator (STORE-NAME10), with a small buyer discount only if the profit sheet allows it. Codes leak to coupon sites, so treat code sales as a floor, not the full picture.
- **Link:** a UTM link per creator built with `set-up-utm-tracking-for-all-channels` (utm_source = platform, utm_medium = creator, utm_campaign = round name, utm_content = handle).
- **Survey:** add "a creator I follow" with a free-text name to the post-purchase survey; channel shares in survey answers are a check on what codes miss.
- **Posts log:** a sheet where the team logs every post found (link, date, views at 7 days).

### 6. Dispatch and follow-up calendar

- Day 0: dispatch, tracking number sent.
- Delivery day + 3: "Did it arrive OK? Any questions on using it?" Nothing about posting.
- Day 21: one check-in for slow-benefit products.
- Day 30: first payback read.
- Day 60: final verdict and rebook list.

### 7. Read payback

At day 30 and day 60, for the round and per creator:

- **Cost:** units x (landed cost + packaging + shipping) + any fees.
- **Sales profit:** attributed orders (codes + links + survey names) x gross profit per order.
- **Content value:** for each post the store has written rights to reuse, what a comparable UGC video would cost to buy. A post that beats about 5 times the account's usual views has earned a place in ads.
- **Verdict:** paid off when sales profit + content value is at or above cost. Practitioner default: if sales profit alone covers at least half the cost and content fills the gap, repeat the round type.

Rebook list: creators who posted, drew good comments or sales, and labelled correctly go to paid deals via `write-influencer-outreach`.

Read each post against the creator's own normal, not the store's: compare its views at 7 days with the median of their last 10 posts. Then sort every recipient:

| Group | When | Next |
|---|---|---|
| Ask to run | Labelled correctly, above their own median, at least one buyer comment (where to buy, price, does it work on) | Ask for ad permission and a written agreement |
| Fix first | Posted without a clear label | Ask them to fix it; do not share or run it until they do |
| Send again | Posted and labelled, no lift | Keep for the next round |
| Stop | No post by the cutoff date | Thank them; do not send again |

A post runs as an ad only with both in place: the platform's own permission (Meta partnership ad approval, or a TikTok authorization code for that video) and a written agreement covering where it runs, for how long, any fee, whether it may be cut, and what happens when it ends. Record both on the recipient sheet before the ad goes live; hand the paperwork to `influencer-contract-and-usage-rights`.

After round one, write down the store's own rates: share who posted, share worth running, cost per usable video. Plan round two on those numbers, not on any outside ratio.

### 8. Market notes

- **Every market:** send gifts prepaid, never as pay on delivery. Use a courier that covers the creator's postcode reliably. Products creators keep can count as taxable income or carry withholding rules in some countries; log the value per creator per tax year and check with the accountant. Ask health and nutrition creators not to give advice unless they hold and state a qualification. Cross-border gifts may carry duty and import VAT; say who pays.
- **US:** a gifted post counts as an endorsement even if the creator was not asked to post, so the label request in the note matters. Reposting a creator's video in ads needs a written licence; organic tagging does not give it.

## Checks before you hand it over

- Every recipient said yes to receiving the gift and scored 3 or 4 on the fit check.
- Every post is sorted into ask to run, fix first, send again or stop, read against the creator's own median.
- No post runs as an ad without platform permission and a written agreement on file.
- The ask says posting is optional and never asks for a positive review.
- Every parcel has a note with the label request and a personal code and link.
- Total round cost is shown and approved as cash out.
- Payback rule (sales profit + content value against cost) is written down before dispatch.
- Gift parcels are prepaid and their value logged per creator for tax.
- No dispatch, order or message happened without the client's yes.

## Output

**One-screen summary:** round type, number of creators, units, total cost, expected posting rate used for planning, payback rule and the two dates it gets read.

**Recipient sheet:** Creator, Handle, Tier, Fit score, Opted in (date), Units, Unit cost, Packaging, Shipping, Total cost, Code, UTM link, Dispatch date, Delivered date, Posted (Y/N, link), Label used (Y/N), Views at 7 days, Attributed orders, Gross profit, Content reuse right (Y/N), Rebook (Y/N).

**Gift note:** full text, in each language used.

**Calendar:** the five dated touchpoints above.

**Payback tab:** Round cost, Sales profit, Content value, Total value, Verdict at day 30, Verdict at day 60.

## Common mistakes

- **Sending to people who never asked.** Step 2 gifts only to opted-in creators.
- **Hidden strings.** Step 3 removes the posting obligation and never asks for positive reviews.
- **No tracking.** Step 5 gives every creator a code, a link and a survey option before dispatch.
- **Judging on views.** Step 7 judges on profit plus reusable content.
- **Judging against the store's numbers.** Step 7 compares each post with the creator's own median, so a small creator's lift is not missed.
- **Gifting by follower count.** Step 2 sends only to creators with fit evidence, and moves usual paid posters to the paid list.
- **Counting content you cannot use.** Only posts with written reuse rights get a content value.
- **Pay on delivery gifts.** Step 8 sends prepaid only.

## Sources

- Seeding at scale suits cheap products.
- About 2 in 100 gifted recipients make good content unprompted.
- Free product pays when people request it.
- Endorsements must be honest and from real use.
- Unboxing cost bands per order.
- Post-purchase survey as a channel check.
- Posts with about 5 times usual views belong in ads.
- FTC disclosure including free products.
- Local ad labels; unsolicited gifts count.
- Health influencer qualifications.
- Tax on products creators keep.

What makes this skill ours: the payback rule (sales profit plus reusable content against full landed cost) is set before a single parcel ships; gifts go only to creators who asked and carry no posting obligation, which keeps reactions honest and legal; the plan assumes a realistic posting rate instead of hoping for one; and gift parcels are prepaid and logged for tax.

## Selling in India

Selling in India? Ishita (ishita-india-commerce) owns COD, RTO, quick commerce, Indian marketplaces and GST; hand those parts to her. Send prepaid, never COD. Use a courier that covers the creator's pincode reliably. Products creators keep can fall under Section 194R TDS at 10%; log value per creator per financial year and check the threshold with the accountant. Gifted posts need an ASCI label, and ASCI asks health creators to hold and state a qualification.
