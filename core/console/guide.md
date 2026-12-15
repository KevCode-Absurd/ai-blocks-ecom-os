<!--
The console's reference guide, served at /guide by core/console/guide.py. One source file: edit it here.
Rules for this file:
  - Every heading ends with a stable anchor: {#lowercase-hyphen}. Tooltips link to /guide#<anchor>, so never rename
    an anchor that is in use (core/test/test_desk_guide.py checks every /guide#x link in ui/**/*.js).
  - Plain English, grade 8 to 9. One definition line, then "How we work it out", "How to use it", and a tiny example
    with round, made-up numbers. Never a real brand's name or figures.
  - Supported: # to #### headings, paragraphs, - and 1. lists, | tables |, **bold**, *italic*, `code`, [links](url).
  - {{confidence_rule}} is replaced with CONFIDENCE_RULE from core/console/insights.py when it exists.
-->

# Reference guide {#top}

What every number, card, lever and screen in the console means, how we work it out, and how to use it. Use the search box to jump to a word.

## The goal {#goal}

You set one goal for the account. Every ranking, lever and suggestion in the console follows it.

### Priorities {#priorities}

The order of what matters most to you: first, second and third.

**How we work it out.** You pick a first priority from four: gross profit after ads, revenue, ROAS or new customers. The other three follow in the order you choose. The default is gross profit after ads first, then revenue, then ROAS.

**How to use it.** The first priority decides which finding sits at the top and which lever comes first. The second and third break ties. Change it when the brand's aim changes, for example before a big sale.

**Example.** With revenue first, a lever that adds ₹50k of sales and ₹2k of profit ranks above one that adds ₹5k of profit and ₹10k of sales.

### Floors {#floors}

Lines that must hold while you chase the first priority.

**How we work it out.** There are three: the lowest ROAS you accept, the most you can lose in a day, and the largest budget step. They come from the brand's rules until you change them.

**How to use it.** A lever that would break a floor is not proposed. If you chase revenue, set a ROAS floor so growth doesn't turn into loss.

**Example.** Floors of ROAS 1.6 and loss under ₹5k a day: a budget raise that is likely to drop ROAS to 1.4 is held back.

### Scale fast or protect profit {#strategy-modes}

Two short names for the most common goal settings.

**How we work it out.** "Scale fast" means revenue first, with the floors held. "Protect profit" means gross profit after ads first.

**How to use it.** The strategy line at the top of the Overview says which mode is on. Click Change to switch.

### Only sales campaigns count {#sales-only}

The goal is measured on sales campaigns only.

**How we work it out.** A campaign counts when its objective is sales: OUTCOME_SALES, the older CONVERSIONS, or catalogue sales (PRODUCT_CATALOG_SALES). Traffic, awareness, engagement and lead campaigns are set aside.

**How to use it.** See [Not sales campaigns](#non-sales-campaigns) for what happens to the rest.

## Headline numbers {#metrics}

The numbers on the tiles, rows and cards. All of them are worked out in code from the warehouse. AI never makes a number.

### Revenue {#revenue}

Money from orders. The console shows it two ways: store sales and revenue from ads.

**How we work it out.** Store sales come from the store. Revenue from ads comes from Meta. They are never mixed in one number.

**How to use it.** Use store sales to see the whole business. Use revenue from ads to compare campaigns with each other.

### Store sales {#store-sales}

Every order in the store, from any channel: ads, search, email, word of mouth.

**How we work it out.** The sum of order values in the store for the dates you picked, before returns come off.

**How to use it.** This is the truth for the business. If store sales stay flat while revenue from ads climbs, Meta may be taking credit for sales that would have come anyway.

### Revenue from ads {#revenue-from-ads}

Sales that Meta links to one of your ads.

**How we work it out.** Meta's purchase value for the ads, under the account's [attribution](#attribution) setting.

**How to use it.** Good for comparing one campaign, ad or audience with another. It is not the same as sales the ads caused. See [Why Meta over-credits](#over-credit).

**Example.** Store sales ₹3L, revenue from ads ₹2.4L. Meta claims 80% of the store's sales.

### Ad spend {#ad-spend}

What Meta charged for the ads.

**How we work it out.** The sum of spend from Meta for the dates and campaigns you picked.

**How to use it.** Read it against what it brought back: ROAS, POAS and profit after ads.

### Gross profit {#gross-profit}

What is left of a sale after product cost, tax in the price, shipping, payment fees and losses after the sale (returns, orders that come back).

**How we work it out.** For the store, from the costs on the [Costs](#screen-costs) screen. For ads, we take Meta's revenue and apply the store's gross profit per ₹1 of sales on each day.

**How to use it.** This is the money that can pay for ads. Fix the costs on the Costs screen and every profit number updates.

**Example.** A ₹1,000 order with ₹600 of costs leaves ₹400 of gross profit.

### Profit after ads {#profit-after-ads}

Gross profit minus ad spend. The money the ads really made or lost.

**How we work it out.** For the whole account: store gross profit minus Meta spend. For one campaign: the gross profit on the sales Meta credits to it, minus its spend.

**How to use it.** This is the default first priority. Above zero, the ads pay for themselves and more. Below zero, they cost you money.

**Example.** ₹40k of gross profit from ads and ₹30k of spend gives ₹10k of profit after ads.

### Orders {#orders}

The number of orders.

**How we work it out.** On store views, orders in the store. On campaign rows, purchases Meta counts for the campaign.

**How to use it.** Read it with AOV. More orders at a much lower AOV can mean the same money.

### New customers {#new-customers}

Buyers placing their first order with the brand.

**How we work it out.** From store orders: a customer with no earlier order counts as new.

**How to use it.** Pick it as the first priority when the brand is buying growth and repeat sales pay back later. Meta doesn't report new customers for each placement or audience, so the Analysis cards rank by cost per purchase when this goal is first.

### ROAS {#roas}

Return on ad spend: revenue from ads for each ₹1 spent.

**How we work it out.** Revenue from ads ÷ ad spend.

**How to use it.** Compare it with the [break-even ROAS](#break-even-roas). Above it, the ads make profit. Below it, they lose money, even if ROAS looks high.

**Example.** ₹1L of revenue from ₹40k of spend is a ROAS of 2.5.

### POAS {#poas}

Profit on ad spend: gross profit from ad sales for each ₹1 spent.

**How we work it out.** Gross profit on revenue from ads ÷ ad spend. It equals ROAS ÷ break-even ROAS.

**How to use it.** 1.0 is break-even. Above 1, every rupee of ads earns more than a rupee of gross profit. It is the cleanest number for "is this campaign making money?"

**Example.** ₹50k of gross profit from ₹40k of spend is a POAS of 1.25.

### MER {#mer}

Store return: all store sales for each ₹1 of ad spend.

**How we work it out.** Store sales ÷ all ad spend, not only the sales Meta claims.

**How to use it.** A check on Meta's numbers. If ROAS rises but MER falls, Meta is claiming more while the store sells less per rupee.

### Break-even ROAS {#break-even-roas}

The ROAS where ad spend just pays for itself in gross profit.

**How we work it out.** 1 ÷ gross profit per ₹1 of sales. It moves when costs move.

**How to use it.** The line every campaign is judged against. Pause and scale rules use it, not a ROAS target.

**Example.** If ₹1 of sales leaves ₹0.40 of gross profit, break-even ROAS is 1 ÷ 0.40 = 2.5.

### CPA {#cpa}

Cost per order: what each purchase cost in ads.

**How we work it out.** Ad spend ÷ purchases Meta counted.

**How to use it.** Compare it with the gross profit on an average order. A CPA above that loses money on the first order.

**Example.** ₹30k of spend and 60 purchases is a CPA of ₹500.

### AOV {#aov}

Average order value.

**How we work it out.** Sales ÷ orders.

**How to use it.** A higher AOV lets you pay a higher CPA. Bundles and offers move it.

### CTR {#ctr}

Click rate: how often people click the ad's link.

**How we work it out.** Link clicks ÷ times the ad was shown.

**How to use it.** A low CTR usually means the hook or the image doesn't stop the scroll. A high CTR with few sales points at the page or the offer.

**Example.** 200 clicks from 20,000 views is a CTR of 1%.

### CPC {#cpc}

Cost per link click.

**How we work it out.** Ad spend ÷ link clicks.

**How to use it.** Rising CPC with the same CTR means the auction got more expensive (see CPM).

### CPM {#cpm}

Cost per 1,000 views of the ad.

**How we work it out.** Ad spend ÷ times shown × 1,000.

**How to use it.** CPM rises in sale seasons and with narrow audiences. Lower is better if sales hold.

**Example.** ₹5,000 for 25,000 views is a CPM of ₹200.

### Frequency {#frequency}

How many times, on average, each person saw the ad.

**How we work it out.** Times shown ÷ people reached.

**How to use it.** Rising frequency with falling CTR is a sign of fatigue: the same people are tired of the same ad. Refresh the creative or widen the audience.

### Landing page views {#landing-page-views}

People whose page loaded after a click.

**How we work it out.** Meta's landing page view count.

**How to use it.** Far fewer views than clicks means a slow page or people leaving before it loads.

### Add to cart {#add-to-cart}

People who added a product to the cart after an ad.

**How we work it out.** Meta's add to cart count from the pixel and server events.

**How to use it.** Many adds but few purchases points at checkout: price, shipping cost or payment options.

### Attribution {#attribution}

The rule Meta uses to decide which ad gets credit for a sale.

**How we work it out.** The account's setting, usually 7-day click and 1-day view: a sale counts for an ad if the person clicked it in the 7 days before, or saw it (without clicking) in the day before. When the data holds more than one setting, the console uses one so numbers are never mixed.

**How to use it.** Keep the same setting when you compare periods. A switch in setting changes the numbers without any real change in sales.

### Why Meta over-credits {#over-credit}

Meta's numbers are usually higher than the sales its ads really cause.

**How we work it out.** Three reasons. A 1-day view counts people who saw the ad and would have bought anyway. Other channels (search, email, influencers) claim the same order. Meta also adds modelled sales it can't track one by one.

**How to use it.** Judge the account on store sales and MER, and check what ads really add on the [Lift](#screen-lift) screen. Use Meta's numbers to rank campaigns against each other.

### Arrows and trends {#trends}

▲ and ▼ show the change against the same number of days before.

**How we work it out.** The number for your dates against the number for the period just before, of the same length.

**How to use it.** Only the arrow is coloured. Green means good for that number and red means bad, so a fall in CPA gets a green ▼.

## Overview {#overview}

The first screen: are you making money, and what to do with each live campaign.

### Tiles {#tiles}

The headline numbers at the top of the Overview.

**How we work it out.** Revenue, ad spend, gross profit, profit after ads, orders and ROAS by default, for the dates you picked.

**How to use it.** Click Edit tiles to pick which tiles show and their order. Your choice is saved to you, not to everyone.

### Live campaigns {#live-campaigns}

The campaigns that are really running.

**How we work it out.** A campaign is live when Meta's status is ACTIVE, at least one ad set and one ad inside it are active, and it spent money in the last 7 days of data. Status is read again from Meta on each daily pull and when you click Refresh. If the last status read is older than the data, a campaign that is new and spent in the last 2 days also counts as live.

**How to use it.** Each row shows the structure (CBO or ABO and the budget), spend, the number for your goal, a 14-day trend, what the agent is doing, and the top lever with its effect per week.

### What we're doing {#stance}

The agent's current stance on a campaign: holding, scaling, cutting or watching.

**How we work it out.** From the same pause and scale rules the daily run uses, applied to the last whole days.

**How to use it.** If you disagree, open the levers, change the plan, and give a reason. The reason is kept.

### On but not delivering {#not-delivering}

Campaigns that are switched on but haven't spent in the last 7 days.

**How we work it out.** Meta status ACTIVE, and zero spend in the last 7 days of data. If the last status read is older than the data, no spend in the last 3 days is enough.

**How to use it.** Usually a broken ad, a rejected creative, an audience too small, or a budget too low to win the auction. Pause it in one click, or click Ignore to stop seeing it.

### Not sales campaigns {#non-sales-campaigns}

Campaigns that don't aim at sales: traffic, awareness, engagement or leads.

**How we work it out.** Any campaign whose objective is not sales or catalogue sales. They are kept out of the goal and shown in one row.

**How to use it.** Ask why each one runs. Record the reason (for example "brand awareness for a launch") and it stays quiet after that.

### Analyse {#inline-brief}

A short brief on one campaign, right in its row.

**How we work it out.** 3 to 5 plain lines from the analysis: what works, what doesn't, what to do. All from code.

**How to use it.** Click Analyse for the quick read. Click Full analysis to open the [Analysis](#analysis) screen for that campaign. Click [Explain with AI](#explain-ai) for the same facts as prose.

## This week's moves {#weekly-moves}

Five Meta jobs done for you each week, under Meta Ads.

- **Budget moves by profit:** each live campaign's last 7 days (pick 14, 30, 60 or 90 days on the card), judged on profit after product cost per rupee of spend (1.00 is break-even). Money moves 20% a step from a campaign losing profit to one making it; with no winner, the worst loser is cut; with no loser, the best winner gets 20% more. Each move is a card on the Board, sent each morning on its own or when you press the button. A yes makes the change through the same checks as Ads Manager here, and nothing changes while dry run is on.
- **When each ad will tire:** the click rate's trend over 14 days against its best 3-day stretch gives the date it reaches 70% of that best. Frequency 3.5 or more in 7 days is flagged too. *Brief a replacement* puts a creative brief on the Board.
- **Five briefs from what has worked:** your account's firm winning elements (hook, proof, format, offer and the rest) are paired into five briefs every Monday. The AI writes them and your Brand Brain checks the facts and the voice.
- **Meta's purchases against real orders:** fewer Meta purchases than store orders is normal. More than the store took means duplicate events, and none for two days while the store sells means events stopped. Either goes into the brief.
- **Holdout test plan:** the cheapest test that can show what Meta really adds (a geo holdout when orders carry a region, else Meta Conversion Lift, else a time split), with a start, an end and a read date. *Save the plan* puts it on Incrementality & Lift; you set the test up yourself.

## Bottleneck analysis {#bottleneck}

Net sales went down and you need to say why on Monday. Revenue falling is a symptom: something moved first. This screen walks a fixed method down to the one lever that moved, so you fix that and not ten other things.

1. **The revenue equation.** Net sales = gross sales − discounts − returns − tax in the price + shipping charged. Gross sales = sessions × conversion rate × order value. Discounts, returns, tax and shipping are judged as a share of gross sales, so a busy week with the same discount rate is not a problem.
2. **New vs returning.** The change is split by customer type. A returning drop points at email, SMS and owned channels; a new drop points at paid and cold traffic.
3. **Seasonal or structural.** Every number is also compared with the same weeks last year: *seasonal* (last year moved the same way), *structural* (it did not), or *both* (seasonal, but worse than last year).
4. **Walk the tree.** Each number is a formula, so its change splits exactly into its parts. The page opens already walked down the biggest part at each level. Click any box to walk a different branch.
5. **Three likely causes.** At the bottom of the path the app names up to three causes it knows for that lever.
6. **Try to kill each one.** Each cause gets a data check: *holds*, *killed* (the data rules it out) or *can't check* (with what is missing). The one that survives is the lead.
7. **The fix and the time it needs.** Some fixes work at once (a broken page), some take weeks (an ad account flagged for quality). The time is written down so a fix is not dropped too early.
8. **One change at a time.** *Track this fix* writes the change down with the date to judge it. Another fix can't start until that date passes or you stop it.

How each level splits: a product (sessions × conversion × order value) splits by the log of each part's change, so the parts add up to the whole. A sum (sessions by source) splits by each part's own change. Under Meta, clicks = spend ÷ cost per click, and cost per click = CPM ÷ click-through rate.

Pick **7 days**, **28 days** or **vs last year**, and **all**, **new** or **returning** customers. When sales rose, the page names what drove it and then walks the biggest drag instead.

Watch for loops: lower conversion makes Meta charge more and spend gets cut, which drops sessions too. When the path ends at spend and conversion also fell, fix conversion first.

Sessions come from GA4. Without GA4, orders split into Meta link clicks × orders per click. Bot traffic in either window can make conversion look worse or better, so the bot check looks for a region that jumped with almost no purchases. Shopify's own order value leaves out shipping charged; here shipping has its own line.

## Value rules {#valuerules}

A value rule tells Meta a sale from some people is worth more (or less) to you, so it bids more (or less) for them: age, gender, state, device or placement, from -90% to +1000% (placements -50% to +300%). Up to 10 rules a set, and Meta uses only the first rule that matches a person. Up to 6 sets an account, one per ad set. Not allowed with a ROAS goal or a bid cap. The rules here stay between -50% and +50% unless you change that in tuning.

Pick the **goal** (profit per rupee, ROAS or order value) and the **look-back** (14, 30, 60, 90 or 180 days, any number of days, or all history). Every number follows both.

- **Account rules:** one rule set from every campaign together. A group only makes it when it has enough sales, points the same way in most campaigns (by spend), and recent months agree with older ones. A group that is strong in some campaigns and weak in others is marked *Per campaign*.
- **Live campaigns:** each running campaign's own numbers, pulled toward the account where they are thin. Each rule says if it matches the account rule, is stronger or weaker here, the opposite here, or only here. *Attach to this campaign* puts one rule set on every ad set that can take it, each through your approval.
- **New campaign:** type its name and choose what to learn from: similar past campaigns (the ones whose names share the most words), the whole account, or campaigns you pick. You get the rules and the Ads Manager setup sheet before the campaign has any data.
- **Past campaigns:** each ended campaign is left out, the account rules are rebuilt from the rest, then tried on it: did each rule point the right way, and how much would it have added. This is the realistic size of the gain. The bigger "if Meta fully shifts" number is an upper bound.
- **Per ad set:** the proposals per ad set, with Apply, Publish and Switch off.

Meta reports spend by state but no sales by state, so location rules use your store's orders by state (after RTO and returns for profit) and are account-wide only. Age, gender and device are pulled by day for the last 92 days, so any look-back inside that is exact to the day; an older look-back counts each month by its share of days. Placement is exact to the day.

### Set up a value rule set {#valuerules-setup}

The app makes the rules; Meta's tools cannot create the set itself, so you make it once in Ads Manager. **Attach** on a campaign opens these steps one at a time:

1. **Open Ads Manager.** The button opens your ad account.
2. **Make the set.** Advertising settings, Value rules, Create. Add each rule from the sheet, in the same order (Meta uses the first rule that matches).
3. **Copy its ID.** The number under the set's name.
4. **Paste it.** The app checks it looks right.
5. **Verify.** The app asks for your yes, attaches the set to every ad set that can take it, and shows what changed.

An ad set with a ROAS goal or a bid cap cannot take a value rule set; the app skips it and says so.

## Skills library {#skills-library}

Skills, prompts, agents and workflows for an online store, sorted by the job they do. The picture on each card shows what it makes.

- **Workflow:** a whole job in order, such as image ads from one product photo. It stops where you need to decide.
- **Agent:** a specialist you give work to. It brings its own skills.
- **Skill:** one job your AI learns to do.
- **Prompt:** text you copy, fill in and paste.

**Install** puts the files in the Claude folder on this computer. Then type / and the skill's name in Claude, or describe the job. **Download** gives you a zip to upload on Claude's website or send to a teammate. Nothing runs, sends or spends by itself.

**My skills** lists what you installed. You can also add a folder of skills you bought or wrote. The files stay on your computer.

## Connections {#connections}

Settings, Connections lists every service the app can use: Meta, Conversions API, Google Ads, Shopify, Metabase, Shiprocket, Search Console and GA4, Klaviyo, WhatsApp, email, Slack, Teams, Gemini, OpenAI, PageSpeed, Firecrawl and Clarity.

- **Set up** opens a short dialog: one step a screen, Back and Next, a box to paste into, then **Verify**.
- **Verify** really checks: it reads your Meta ad account name, your Shopify shop, a Klaviyo list, and so on. Slack and Teams are only checked for shape, since a real check would post a message.
- Keys are saved in the brand's own file on this computer and never shown again. **Edit** lets you replace one; leave a box empty to keep what is saved.
- Anywhere in the app that needs a connection shows the same **Set up** button.

## Ad Analytics {#ad-analytics}

Every creative you ran, with its picture or video, spend, sales, hook rate (how many people watched the first 3 seconds) and hold rate (how many kept watching), and the tags that describe it: format, type (founder, gifting, product), hook and offer. Hover a creative to read its script and see which ads use it; the link opens it in Meta's Ad Library.

Combine crosses any two cuts, such as placement by age or age by gender, so you can see where the money works. Cuts Meta does not report together are not offered. Numbers come from the warehouse: the nightly pull adds only yesterday and today, and pictures are fetched only for creatives that are new. Nothing here pulls from Meta when you open it.

## Analysis {#analysis}

What is working inside a campaign, or across the account. Sections come in order of money at stake. Each card has one chart, one takeaway, the top 3 findings, a Detail table and Explain with AI.

### Findings {#findings}

One fact the data supports, such as "Reels earns 2.1× ROAS on 38% of spend".

**How we work it out.** Each finding carries the number for your goal, its share of spend, how much data it rests on, and a confidence label. They are ranked by their [effect per week](#effect-per-week). Anything under 2% of a section's spend never becomes a finding, but stays in the Detail table. The window is the last 30 days of data. Audiences, structure, budget, creatives and copy look back up to a year, and age, gender, regions and devices use the whole months Meta reports.

**How to use it.** Read the top 3. Click Show all for the rest. Early findings are hidden unless you ask for them.

### Confidence labels {#confidence}

How sure we are a finding is real and not luck: Strong, Likely or Early.

**How we work it out.** {{confidence_rule}}

**How to use it.** Act on Strong. Act on Likely when the move is small or easy to undo. Treat Early as an idea to test, not a fact.

### Effect per week {#effect-per-week}

The money a finding or lever could be worth in a week, in your goal's terms, for example "+₹6k gross profit a week".

**How we work it out.** It is in your goal's unit: gross profit for POAS, revenue for ROAS, spend saved for cost per purchase. For something doing worse than its baseline, it is half of what its weekly spend would earn at the baseline instead. We count only half, because moved money rarely keeps the baseline's results. For something doing better, it is what one budget step of its weekly spend would add at its own edge over the baseline.

**How to use it.** Use it to rank what to do first. It is an estimate, not a promise. It assumes the next week looks like the recent weeks. It does not count knock-on effects (a reset in learning, Meta moving spend elsewhere, a sale starting), and the effects of several levers don't simply add up.

**Example.** A placement spends ₹20k a week at POAS 0.6 while the account runs at 1.2. At the baseline that spend would earn ₹12k more gross profit. Half of that: about +₹6k a week.

### Placements {#placements}

Where the ads showed: Feed, Reels, Stories, Explore, Audience Network and so on.

**How we work it out.** Spend and results by placement, from Meta's placement breakdown, for the campaign or its ads.

**How to use it.** Look for a placement with a big share of spend and a ROAS under break-even. It is a candidate to exclude, or to get its own creative (for example a 9:16 video for Reels).

**Example.** "Reels earns 2.1× ROAS on 38% of spend; Audience Network 0.6× on 9%."

### Age and gender {#age-gender}

Results by age band and gender.

**How we work it out.** Meta's age and gender breakdown, compared with the account's average cost per purchase.

**How to use it.** Shape creative and offers for the groups that buy best. Narrow targeting only when the gap is Strong, because Meta's delivery already leans toward buyers.

**Example.** "Women 25-34 bring 52% of purchases at ₹410 CPA vs ₹690 for the account."

### Regions and devices {#regions-devices}

Results by state or region, and by device (phone, tablet, desktop, iOS, Android).

**How we work it out.** Meta's region and device breakdowns.

**How to use it.** A region with high spend and few sales may have delivery or cash on delivery problems (see [Shipping](#screen-shipping)). Device gaps often point at a slow page on one kind of phone.

### Audiences {#audiences}

Who each ad set targets.

**How we work it out.** Each ad set is sorted into one type. **Broad**: age, gender and country only, and Meta finds the buyers. **Interest**: people Meta links to interests you picked. **Lookalike**: people like a list you gave (for example past buyers). **Retargeting**: people who visited, viewed or added to cart. **Past buyers**: people who already bought.

**How to use it.** Compare types on cost per purchase at the same funnel stage. Audience types never tried show up as tests in [Experiments](#experiments).

**Example.** "Broad beats interest stacks by 31% on cost per purchase across 26 ad sets."

### Funnel stage {#funnel-stage}

How close an audience is to buying.

**How we work it out.** **TOF** (top of funnel): new people, such as broad, interest and lookalike. **MOF** (middle): people who engaged or visited. **BOF** (bottom): people who added to cart, and past buyers.

**How to use it.** Don't compare a BOF ROAS with a TOF ROAS: retargeting always looks better because those people were close to buying anyway. Keep most spend at the top so the bottom has people to reach.

### Structure {#structure}

How the campaign is built: budget type, ad sets per campaign, ads per ad set, and learning.

**How we work it out.** From the campaign and ad set settings in Meta, against results.

**How to use it.** Too many ad sets splits the data and keeps them stuck in [learning](#learning-phase). Too few ads gives Meta little to choose from.

**Example.** "CBO campaigns hold ROAS 0.4 higher when scaled past ₹10k a day."

### CBO and ABO {#cbo-abo}

Where the budget sits.

**How we work it out.** **CBO** (campaign budget): one budget on the campaign, and Meta splits it across ad sets. **ABO** (ad set budget): each ad set has its own budget, and you decide the split.

**How to use it.** CBO usually scales more smoothly. ABO is better for tests, where each option needs a fair share of spend.

### Budget and pacing {#budget-pacing}

What happened after past budget changes.

**How we work it out.** Each budget step in the account's history, against the result in the days after it, net of the rest of the account.

**How to use it.** It tells you how big a step this account can take without losing ROAS. The step it learns is used by the budget levers, never above 20%.

**Example.** "Raises above 20% reset learning 4 of 6 times."

### The 20% step {#budget-step}

The largest budget raise the agent proposes at once.

**How we work it out.** A hard rule: never raise a budget more than 20% (or the brand's lower limit) within 48 hours. If the account's own history supports a smaller step, that one is used.

**How to use it.** Scale in steps. Big jumps can push an ad set back into learning and cost more per sale for days.

**Example.** ₹10,000 a day goes to ₹12,000, then two days later to ₹14,400 if results hold.

### Learning phase {#learning-phase}

The period after a launch or a big change when Meta is still finding who buys.

**How we work it out.** Meta reports the status. It usually needs about 50 results a week per ad set to leave learning. A big edit (budget, targeting, creative) can start it again.

**How to use it.** Don't judge an ad set in learning too early, and avoid big edits while it learns. Fewer, bigger ad sets leave learning sooner.

### Creatives {#creatives}

How each ad's content performs: format and elements.

**How we work it out.** Each ad is joined to its creative (format, copy, video length) and, when tagged, its [creative elements](#creative-elements). Results are compared across ads that share an element.

**How to use it.** Brief more of what wins and test what is missing. See [Plan next](#plan-next).

**Example.** "Model shots beat product-only shots: 2.4× vs 1.6× ROAS."

### Creative elements {#creative-elements}

The parts of an ad we compare.

**How we work it out.** **Format**: image, video, carousel or catalogue. **Angle**: the reason to buy the ad leads with (price, quality, gifting). **Hook**: the first seconds or first line. **Talent**: who is in it (model, founder, customer, none). **Shot**: product only, on a model, lifestyle, close-up. **Length**: the video's length band. **Offer**: discount, free gift, free shipping, none. Format and length come from Meta. The rest need [tagging with Gemini](#gemini-key).

**How to use it.** An element is only a winner when it wins across several ads, not in one lucky ad.

### Copy {#copy}

The words in the ad: primary text and headline.

**How we work it out.** Features of each ad's copy (length, an offer, a price, emoji, language), against results.

**How to use it.** Use the winning features in new ads. Test one change at a time.

### Sale vs non-sale {#sale-vs-non-sale}

Every section, split into sale days and normal days.

**How we work it out.** Sale days come from the brand's sales calendar. Each finding is worked out on both sets of days.

**How to use it.** What wins in a sale often loses outside one. Plan sale and non-sale creative and budgets apart.

**Example.** "During sales, catalogue ads lead; outside sales, video leads."

### Gemini key for creative tagging {#gemini-key}

Tags angles, hooks, talent and shots on each ad by looking at its images and video frames.

**How we work it out.** With `GEMINI_API_KEY` in the brand's `.env`, Google's Gemini looks at each ad and fills in its elements. Without it, the Creatives card shows only what Meta gives: format, length, call to action and copy.

**How to use it.** Add the key to the brand's `.env` to unlock element findings. The [Models](#screen-models) screen shows whether it is set. Only tagged ads count toward element findings.

## Levers {#levers}

The action plan for a campaign: 5 to 10 proposed changes, each one row. Nothing changes in Meta until you click.

### What a lever row shows {#lever-row}

The change, its default value, its effect per week, its confidence, and the rule or finding behind it.

**How we work it out.** Levers come from the agent's rules (kill or scale, the 20% step, fatigue) and from the Analysis findings, ranked by your goal.

**How to use it.** Tick the ones you want, edit a value if needed, then Apply.

### Budget up or down {#lever-budget}

Raise or cut a daily budget.

**How we work it out.** A raise is proposed when POAS has held above the scale bar for the last two windows. The step is 20% at most. A cut is proposed when returns fall under the pause bar but the campaign still has a role.

**How to use it.** The new amount is editable before you apply. In Draft mode, budget changes are staged as drafts in Meta.

**Example.** ₹15,500 → ₹18,600 a day, +₹6k gross profit a week, Strong.

### Pause {#lever-pause}

Stop a campaign, ad set or ad.

**How we work it out.** Proposed when, after its launch window, ROAS over the last 14 days is under the pause bar, or it spent about 3× the target CPA with no purchase. Not proposed while a sale is on or about to start.

**How to use it.** Check the reason line. Pausing a winner by mistake costs learning, so read the data under it.

**Example.** Pause "Ad 3": ₹9k spent, 0.4× ROAS over 14 days.

### Restart {#lever-restart}

Turn a paused campaign, ad set or ad back on.

**How we work it out.** Proposed for ads that earned well before they were paused, when the reason for the pause has passed (for example a sale ended, or stock is back).

**How to use it.** A restarted ad may go back into learning. Watch it for a few days.

### Exclude a placement {#lever-exclude-placement}

Stop showing ads in one placement, such as Audience Network.

**How we work it out.** Proposed when a placement has a real share of spend and a ROAS clearly under break-even. It is made as a draft change in Meta.

**How to use it.** Placement changes always ask for your yes, even with autonomy on.

### Shift budget {#lever-shift-budget}

Move money from a campaign whose next rupee earns little to one whose next rupee earns more.

**How we work it out.** From each campaign's response curve on the [Budget](#screen-budget) screen: how ROAS falls as daily spend grows.

**How to use it.** The total stays the same. Each side still follows the 20% step.

### Test {#lever-test}

Start an experiment instead of making a change.

**How we work it out.** Proposed when a finding is Early, or an option has never been tried. It makes a draft test in [Experiments](#experiments).

**How to use it.** Use it when you want proof before you move real budget.

### Hide sold-out products {#lever-catalog-hide}

On a catalogue campaign: take sold-out products out of the catalogue, so no catalogue ad shows them.

**How we work it out.** The products this campaign showed in the last 7 days that are sold out by your stock or by the product page, while Meta still shows them as in stock. The number is the spend on them in those 7 days. See [Sold out but still advertised](#sold-out-advertised).

**How to use it.** Apply hides them in batches of 25 and reads them back from Meta to check. Hidden is not deleted: Show again puts them back.

### Show products again {#lever-catalog-show}

Put products back in the catalogue once they are in stock again.

**How we work it out.** Only products the agent hid, and only when your stock or the product page says they are in stock.

**How to use it.** Apply shows them again and checks it in Meta. Products hidden by hand in Commerce Manager are never touched.

### Accept, reject or modify {#lever-decisions}

What each choice on a lever does.

**How we work it out.** **Accept**: tick it, and it goes into the next Apply. **Modify**: change the value (amount, which ads) before you apply. **Reject**: it is dropped, and you can give a reason. The reason goes to memory, so the same lever isn't proposed again without new data.

**How to use it.** Give a short reason when you reject. "Stock arrives Friday" teaches more than nothing.

### The confirm sheet {#confirm-sheet}

The last check before anything changes.

**How we work it out.** One sheet lists every change you picked, each with before and after. On confirm, the changes run in order and each shows its result.

**How to use it.** Read it once. Cancel if anything looks wrong. Nothing has changed yet at this point.

### Read-back from Meta {#read-back}

Proof that Meta made the change.

**How we work it out.** After each change, the console reads the campaign, ad set or ad back from Meta and shows what Meta now says. If it doesn't match, the change is shown as failed.

**How to use it.** A failed change says why. Fix the cause and apply again.

### The log {#lever-log}

A record of every change.

**How we work it out.** Each applied lever is written to the decision ledger: who, when, what, before and after. Its result is checked 7 days later.

**How to use it.** See it on the [Log](#screen-log) screen. Results feed the [ledger and memory](#ledger).

### Nothing changes without your click {#your-click}

Levers are proposals. A person applies them.

**How we work it out.** Every change goes through one path in code that needs your approval. Autonomy for a lever type comes later and is off by default.

**How to use it.** You can open, read and plan freely. Only Apply and the confirm sheet change Meta.

### Dry run and modes {#dry-run}

What a click may do in Meta.

**How we work it out.** **Read** (dry run): nothing reaches Meta. **Draft**: budget, placement and new ad changes are staged as drafts in Meta. Pause and turn on need Publish, because they change delivery at once. **Publish**: changes go live. Only the owner sets the mode, on [Settings](#screen-settings).

**How to use it.** The owner switches the mode from the mode menu on [Ads Manager](#screen-ads-manager). Start in Read to learn the console. Move to Publish only when you trust the proposals.

## Plan next {#plan-next}

A board of what to launch next, built from the whole account's history, split into sale and normal days.

### The board {#plan-board}

Four parts: who, where, what and how.

**How we work it out.** **Who**: best audiences, ages, genders and regions, each with a bar and its effect. **Where**: placements to include or exclude. **What**: formats, angles, hooks, shots, talent, lengths and offers that won, and what was never tested. **How**: CBO or ABO, launch budget, scale step and test size, from the account's own budget history.

**How to use it.** Start a new campaign from it on [Launch](#launch), or turn it into briefs.

### Creative brief {#creative-brief}

A brief for the design team.

**How we work it out.** Formats, angles, hooks, scripts, a shot list, specs per placement and how many of each, from the board's facts. AI writes the prose.

**How to use it.** Copy or download it in one click and send it to the team.

### Client brief {#client-brief}

A brief for the brand owner.

**How we work it out.** Three parts: what we see, what we'll do, and what we need from you (assets, offers, stock, approvals). Facts from code, prose from AI.

**How to use it.** Send it before a planning call so the owner comes with answers.

## Experiments {#experiments}

Tests that settle questions the data can't answer yet.

### Suggested tests {#suggested-tests}

Tests built from gaps in the data.

**How we work it out.** From things never tried (an angle, an audience type) or with no clean read (a placement mixed with others). Each states a hypothesis, the metric, and the size and length the account can afford.

**How to use it.** Click Create draft to save the test plan. Nothing is sent to Meta: you set the test up yourself, or build it from Launch.

### Running and finished tests {#test-readout}

Where each test stands.

**How we work it out.** Status from Meta, and the readout against the plan: the result, and whether it is clear enough to call.

**How to use it.** Don't stop a test early because one side leads on day 2. Wait for the planned length.

### The ledger and memory {#ledger}

What the account has tried and what happened.

**How we work it out.** Every test and every applied lever, with its result 7 days later, is written to the decision ledger and to lessons. Analysis and levers read it back.

**How to use it.** When a lever was tried before and failed, it says so. See [Memory](#screen-memory) and [Lessons](#screen-lessons).

## Launch {#launch}

A fast campaign builder that starts from the brand's defaults, living playbooks, and the Plan next board.

## Playbooks {#playbooks}

Living brand strategy documents (Ad Copy, Creative Formats, Placements, Audiences & Demographics, Budgets & Structure, and Live Promos) built from your master ad copy doc, top-performing historical ads, and live website offers. Autonomous Launch reads these playbooks and your ad copy repository on every campaign build.

### The steps {#launch-steps}

Four steps.

**How we work it out.** 1. **Campaign**: objective, CBO or ABO, a suggested budget, a name from the naming rule. 2. **Ad sets**: audience presets (broad, lookalike, retargeting), age, gender, suggested placements and exclusions. 3. **Ads**: pick creatives or upload new ones, add text and a headline, and preview each placement. 4. **Review**: everything on one screen.

**How to use it.** Change only what you need. The defaults already follow the account's history.

### Objective {#launch-objective}

What Meta optimises the campaign for.

**How we work it out.** Sales is the default. Only sales campaigns count toward your goal (see [Only sales campaigns count](#sales-only)).

**How to use it.** Pick another objective only with a clear reason, and write it down. It will show in the not sales row on the Overview.

### Structure {#launch-structure}

CBO or ABO for the new campaign.

**How we work it out.** Whichever held the higher ROAS in this account over the last 12 months. ABO is suggested only if it beat CBO by 10% or more on at least 5% of spend. See [CBO and ABO](#cbo-abo).

**How to use it.** Use ABO for a test where each ad set needs a fair share. Use CBO to scale.

### Budget {#launch-budget}

What the new campaign (CBO) or each ad set (ABO) may spend a day.

**How we work it out.** The middle starting budget of the sales campaigns launched in the last 12 months that were still spending 14 days later. The card also shows how many purchases a week that budget buys at your recent cost per purchase.

**How to use it.** Meta's [learning phase](#learning-phase) wants about 50 purchases a week per ad set. If the budget can't get near that, use fewer ad sets.

**Example.** ₹3,000 a day at a ₹600 cost per purchase is about 35 purchases a week. One ad set learns faster than three.

### Naming {#launch-naming}

The campaign's name, built from the way your past campaigns are named.

**How we work it out.** We read your recent campaign names and find the pattern, for example prefix, then stage (TOF, MOF, BOF), then a name, then the date. TOF finds new people. MOF and BOF bring back people who saw or visited.

**How to use it.** Keep the pattern. Clean names make reports and the Analysis cards easier to read.

### Optimisation event {#launch-optimisation}

The action Meta tries to get more of, such as a purchase.

**How we work it out.** The event your recent sales ad sets use.

**How to use it.** Keep purchase for sales campaigns. Optimising for clicks or add to cart brings cheaper actions that often don't buy.

### Attribution setting {#launch-attribution}

The window Meta uses to credit sales to this campaign.

**How we work it out.** The setting your recent sales ad sets use, usually 7-day click and 1-day view. See [Attribution](#attribution).

**How to use it.** Keep it the same as the rest of the account, so new and old campaigns compare fairly.

### Audience {#launch-audience}

Who each new ad set targets: broad, lookalike or retargeting.

**How we work it out.** Broad or lookalike, whichever had the higher ROAS here over the last 12 months. Your audiences in Meta are listed with the ones in use first. See [Audiences](#audiences).

**How to use it.** Start with broad for new people. Add a retargeting ad set only when there are enough visitors to reach.

### Age and gender {#launch-age-gender}

Who may see the ads.

**How we work it out.** The age bands that earned at least 80% of the account's ROAS over 12 months. One gender only when it brings 75% or more of purchases and the other earns under 70% of its ROAS. With Advantage+ audience off, these are hard limits.

**How to use it.** Narrow only when the gap is clear. Meta already leans toward buyers inside a wide range.

### Placements {#launch-placements}

Where the ads may show.

**How we work it out.** Advantage+ placements (Meta picks), unless your launch defaults say manual or a placement lost money here: a ROAS under half of break-even. See [Placements](#placements).

**How to use it.** Leave Advantage+ on unless a placement clearly wastes money. Manual keeps only the places you tick.

### Exclusions {#launch-exclusions}

Audiences that will not see the ads.

**How we work it out.** Past buyers are left out of ad sets that look for new people.

**How to use it.** Keep past buyers out of new-customer ad sets, or you pay again for people who already buy.

### Ads {#launch-ads}

The creatives in the new campaign. Each one runs in every ad set.

**How we work it out.** Pick past creatives (sorted by spend, ROAS or date) or upload new ones. Uploads stay on this computer until the campaign is created.

**How to use it.** 3 to 6 ads that differ in angle or format give Meta real choices. Six near-copies don't.

### Text limits {#launch-text-limits}

How much of your text people see.

**How we work it out.** Primary text: about 125 characters show before "See more", and Meta allows 2,200. Headline: about 40 show in feeds. Description: about 30, and it is often hidden.

**How to use it.** Put the hook and the offer in the first 125 characters.

### Preview {#launch-preview}

A drawing of the ad in each placement, made in the console.

**How we work it out.** Drawn here to check fit and text length. It is not Meta's own preview, which can differ.

**How to use it.** Check that text isn't cut off and the product shows in a square and a tall frame.

### Checks {#launch-checks}

Problems found before the campaign is created.

**How we work it out.** Red dots stop the create: a missing objective, name, audience, gender, placement or ad, a budget under the minimum, or too many ad sets or ads. The rest are warnings worth a look: past buyers not left out, two ad sets that reach the same people and bid against each other, or a budget too small for the learning phase.

**How to use it.** Fix every red dot. Read each warning and decide.

### Created as a draft {#create-paused}

New campaigns go to Meta as a draft, never live.

**How we work it out.** "Create in Meta as a draft" builds the whole campaign in one click: it uploads your new images and videos, then makes the campaign, the ad sets, the new creatives and the ads. When your ad account has Meta's draft mode, all of it waits in the Ads Manager draft. When it does not, Meta makes each one paused. Nothing is published or switched on from here. In Read mode (dry run), the plan is saved and nothing is sent.

**How to use it.** Watch the line under the button: it shows the step it is on. When it says "Staged in Ads Manager as a draft", open Ads Manager, check the campaign, and publish it there. Nothing spends until someone does. If it stops, the line says why and what it made before it stopped.

### The calls to Meta {#launch-create-paused}

The exact steps the create runs, in order.

**How we work it out.** First one upload per new image or video (a video waits until Meta has processed it). Then one call makes the campaign, one call per ad set, one per new creative, and one per ad in each ad set. Each one stages its object in the draft, or makes it paused. Claude runs each call on its own, and the console checks every call before it goes: it may not publish, turn anything on, or set a status. Because of that rule, the word "active" can't be in a name or ad text.

**How to use it.** Read the list on Review if you want to know exactly what will happen in Meta.

### Launch defaults {#launch-defaults}

The brand's starting settings for every new campaign.

**How we work it out.** From the brand's `launch_defaults.yaml` and its recent sales ad sets: placements, Advantage+ audience on or off, and Meta's automatic creative touch-ups, which stay off.

**How to use it.** Change them on [Settings](#screen-settings) so every launch starts right.

## Explain with AI {#explain-ai}

Turns the numbers on a card into plain sentences.

**How we work it out.** It sends only the facts the code worked out (numbers, findings, confidence) to Claude Sonnet, on the owner's Claude plan. No API key, no tools, no web. It is told it may not add a number that isn't in the facts. The answer is saved per campaign per data day, so a second click is instant and free.

**How to use it.** Click it when you want prose to send or read fast. If a sentence and a number disagree, trust the number and tell us.

## Other screens {#screens}

The screens under More. Each has its own short explanation behind the (i) beside its title.

### Profit {#screen-profit}

Which campaigns make money after ads and which lose it.

**How to use it.** Look at profit and loss by size, how returns are spread, which days pay, and how each campaign's profit is built from sales down.

### Costs {#screen-costs}

Where ₹100 of sales goes: tax, product cost, delivery, fees and losses after the sale, down to what is left after ads.

**How to use it.** Edit any cost and see its effect before you save. Every profit number in the console uses these costs. Every edit is logged.

### Input costs {#screen-inputs}

What your product cost follows (for example gold, silver or cotton), and how its price moves gross profit and break-even ROAS.

**How to use it.** Watch it when input prices jump. Hedges are only recorded here, never traded.

### Shipping {#screen-shipping}

Where orders fail after the sale: returns to origin (RTO), returns and chargebacks, by state, pincode, courier and payment mode.

**How to use it.** A region with high RTO makes its ad sales worth less. Everything here is a proposal.

### Stock {#screen-stock}

Ads that spend on products that are sold out, running low or slow to sell.

**How we work it out.** Days of cover = stock on hand (plus stock arriving in time) ÷ units sold a day.

**How to use it.** Move money away from ads for products about to run out.

### Sold out but still advertised {#sold-out-advertised}

Catalogue ads that still show products that are sold out, and ads whose link goes to a sold-out page, with the money spent on them.

**How we work it out.** Each night the agent reads which catalogue products your live catalogue campaigns showed in the last 7 days, and the catalogue rows of only those products (the whole catalogue at most once a week). A product is sold out by the first source that knows: your stock (nothing on hand), then the product page itself (its "in stock" or "out of stock" mark), then Meta's own catalogue. The list says which source decided. Money at stake is the last 7 days' spend on those products.

**How to use it.** Press Hide to take them out of the catalogue. Show again puts back only the products the agent hid, once they are in stock. For an ad that links to a sold-out page, press Pause ad. If Meta warns that your feed may undo a hide on its next sync, set the product out of stock in your store or feed too.

### Every night by itself {#catalog-auto}

Let the agent hide sold-out products and show them again by itself, each night.

**How we work it out.** Off by default. When on, the nightly run makes the same hide and show-again changes you would click, at most twice a day, and logs a ticket for each one, checked against Meta after ([read-back](#read-back)). With dry run on, it only writes the plan.

**How to use it.** Turn it on once the list has looked right for a few days. Turn it off any time; nothing changes without your click while it is off.

### Connect your stock {#stock-connect}

Make every sold-out verdict exact by giving the agent your stock.

**How we work it out.** Three ways: upload a stock file (CSV or Excel, any column names: it finds the SKU and stock columns), link a shared file that refreshes itself (a Google Sheet or any https CSV, read again every night), or connect Shopify or WooCommerce (read only). Store keys go in this brand's .env file only, never in the page. Until then, the product page and Meta's catalogue decide.

**How to use it.** The file needs one row per SKU, matching the retailer ID in your Meta catalogue.

### Pacing {#screen-pacing}

Is this month's spend and sales on track for the target?

**How we work it out.** Where the month lands at the last 7 days' rate, with the brand's weekday pattern and sale days weighted in.

**How to use it.** Act early in the month, not on the last week.

### Budget {#screen-budget}

Where today's budget should go.

**How we work it out.** Each campaign has a response curve: how its ROAS falls as daily spend grows, fitted on normal days. The plan moves money to the campaign whose next rupee earns the most.

**How to use it.** Use the slider to try a total and see the plan. Nothing is sent to Meta from here.

### Simulator {#screen-simulator}

What a budget change would do, and what the rules would have earned over the past year.

**How to use it.** Try a change here before you make it for real. Everything is worked out in code.

### Signals {#screen-signals}

Can you trust the numbers Meta spends your money on?

**How we work it out.** Checks on the pixel, server events, duplicates, match quality, test sites and Meta against the store, scored out of 100.

**How to use it.** Fix the worst problem first. Fixes are tickets you copy. The agent never changes tracking itself.

### Profit to Meta {#screen-capi}

Sends each paid order's real profit to Meta as its own event, so Meta can find orders that make money.

**How to use it.** It stays off until the owner turns it on after four safety checks. The store's purchase event is never touched.

### Lift {#screen-lift}

How many store sales Meta's ads really cause for each ₹1 (incremental ROAS), against what Meta claims and break-even.

**How we work it out.** From dips and jumps in spend and what store orders did then, and from tests.

**How to use it.** If incremental ROAS is far below Meta's ROAS, judge the account on store numbers. It also plans a test to measure lift properly.

### Channels mix {#screen-mix}

Every store and ad channel together: MER, where spend went, and how much of the store's sales Meta claims.

**How to use it.** Check it when Meta's numbers and the store's numbers drift apart.

### Lessons {#screen-lessons}

What this account's own history has proven.

**How to use it.** See which ads to kill or scale, how big a budget step holds ROAS, which audiences were never tried, and which creative elements earn more for whom.

### Rules {#screen-rules}

Every rule the agent follows, with this brand's numbers and how often each one fires.

**How we work it out.** Rules checked in code run before every change and can never be overridden. The others guide its calls, and you can override one with a reason.

**How to use it.** Read a rule when a lever surprises you.

### Goals {#screen-goals}

Rank what the agent aims for and set the lines it may never cross.

**How to use it.** Replay a goal on the past year before you adopt it. See [The goal](#goal).

### Board {#screen-board}

The first place in the console. Every proposal from every desk (Meta, Google, creative, retention, stock and the rest) is a card here, in one of five columns: proposed, approved, running, done and rejected. The desks have no approve buttons of their own; they post cards here.

**How to use it.** Open a card to see its evidence, the money at stake and how to undo it, then approve or reject. Nothing reaches an ad account, store or inbox without your yes. The Board's other tabs: Agents (who does what and when), Always-on (the schedule and the morning brief) and Approval channels (email, Slack, WhatsApp or Teams). Old links to Actions or Agent Command open here.

### Refreshing numbers {#refresh-rule}

Opening a screen never pulls from Meta, the store or an AI model. Screens read what is already saved. New numbers come from the nightly job, the always-on schedule, or the Refresh button on the top bar.

**How to use it.** Click Refresh when you need today's numbers now. A plain click pulls at most once every 15 minutes; Shift-click (or Full Sync in its right-click menu) pulls anyway. Heavy checks (the stock read, the Brand Brain and coherence pulse, the technical SEO audit) run only when you click their own button.

### Agent {#screen-agent}

The always-on agent (Board > Always-on): where it is in its loop, what wakes it next, and what it has learned.

**How to use it.** Ask it questions or tell it facts to keep. It never changes the ad account from here.

### Memory {#screen-memory}

What the agent remembers about this brand: facts, guesses waiting for your yes, and how past changes turned out.

**How to use it.** Confirm or correct guesses so later proposals are right.

### Approvals {#screen-approvals}

How the agent's changes reach you for a yes: email, Slack, WhatsApp or Teams.

**How to use it.** See exactly what each message looks like and what is left to set up. Nothing is sent while sending is off.

### Actions {#screen-actions}

The old Action Queue is now the [Board](#screen-board). Links to Actions open the Board.

**How to use it.** Approve, or reject with a reason it learns from, on the Board. Nothing reaches the ad account without your yes.

### Ads {#screen-ads}

Meta Ads > Ad Analytics > Creatives (it was called Ad Library). Every ad over the last 7 days, shown as its picture or video with its numbers. Breakdowns, the other view in Ad Analytics, splits results by placement, age, gender, region and creative element.

**How to use it.** See what is on, where spend went, how returns are spread, and pause or turn on each one.

### Ads Manager {#screen-ads-manager}

Compare performance by campaign, ad set or ad, with Meta-style columns.

**How to use it.** Open a recommendation to see why it was suggested.

### Log {#screen-log}

Every move the agent and you made, and the changes made in Ads Manager, as one feed.

**How to use it.** Check what changed before a jump or drop in results.

### Data {#screen-data}

What is in the warehouse and how fresh it is.

**How to use it.** If a number looks old, check each source's newest day here. Read only.

### Sources {#screen-sources}

Where every number comes from: each source, how it arrives, the checks it passes and the screens that use it.

**How to use it.** Add a new source at the bottom.

### Channels {#screen-channels}

The message channels (email, Slack, WhatsApp, Teams), each connected or not.

**How to use it.** Follow the Connect guide for the exact lines to add. Send test stays off while the brand's sending switch is off.

### Models {#screen-models}

Which AI model does each of the agent's jobs, and through which connection.

**How to use it.** Claude runs on your Claude plan. Other providers, like Gemini for creative tagging, need their key in the brand's `.env`. The screen shows if a key is set, never its value.

### Traces {#screen-traces}

What the agent ran, step by step, and what it cost.

**How to use it.** Open a run to see why the agent said what it said.

### Learning {#screen-learning}

Is the agent getting better?

**How to use it.** See new versions replayed on your own days, the test suite, past calls scored later, and drafts made from your no's.

### Setup {#screen-setup}

Settings > Brand setup > Brand details. How far this brand is from a working agent: every step in order and the next command to run.

**How to use it.** Work down the list. An agency sees each brand's progress.

### Settings {#screen-settings}

What the agent may do on its own, whether anything can reach Meta or anyone else, launch defaults, and how the console looks to you.

**How to use it.** The owner sets the control mode here (View only, Drafts paused or Owner approves), and what may run by itself. The Meta mode (Read, Draft, Publish) is switched on [Ads Manager](#screen-ads-manager). Your own look (theme, number style, words) is saved to you.

### People and access {#screen-people}

Who can open this console, with which role, and what each role may change.

**How we work it out.** Roles, each with everything below it: viewer, editor, guide, owner. Each person gets their own link. The owner can hide costs and profit from some people.

**How to use it.** Give the least role that does the job. Remove a person to end their link.

## Full-Funnel Growth Desks {#growth-desks}

Every D2C growth channel and studio lives inside one consolidated workspace with sub-tabs, so there is zero overlap between sections.

### Meta Guardrails {#meta-guardrails}

Built-in safety checks integrated directly into Meta Ads Overview, Ads Manager, and Creative Studio.

- **Setup Leak Check:** Flags broken landing URLs, out-of-stock SKUs still receiving spend, expired promo copy, and default Meta settings that waste budget.
- **72h New-Ad Shield:** Protects freshly launched ads during their first 72 hours so normal early variance never triggers a premature pause.
- **Drop Diagnosis & Hypothesis Killer:** Separates media fatigue from non-media issues (broken size curve, site downtime, checkout drop) before you touch bids.

![Meta Ads workspace with integrated MetaGuard checks](/static/guide-shots/meta-ads.webp)

### Google Ads {#google-ads}

Search, Performance Max, Standard Shopping, Demand Gen, and GA4 Search Bridge in one workspace.

- **Overview:** Compare Google-attributed vs overall store impact across all 5 Google campaign buckets.
- **Keywords & Negatives:** Mine search terms, cut wasted clicks with negative keyword lists, and build 4-tier search blueprints.
- **Feed & Bidding Audit:** Rewrite Merchant Center titles, audit RSA headlines, and check bidding targets.

### Creative Studio {#creative-studio}

One workspace for all ad production grounded in your Brand Brain: **Static Ads**, **Video Ads**, **Influencers & UGC**, and **Google Ad Copy**.

- **Static Ads:** Run Static Sprints, Recreate Winner, Tweak a Winner, PDP 12-Slot sets, and Photoshoot briefs.
- **Influencers & UGC:** Discover creators, score past UGC performance, track outreach deals, and manage contracts.
- **Google Ad Copy:** Generate compliant RSA headlines and PMax copy ready for export.

### Video Ads {#video-ads}

The 6-stage Video Ad pipeline inside **Creative Studio > Video Ads**.

1. Pick product, buyer avatar, and winning angle from Brand Brain.
2. Generate hook packs and full UGC/founder scripts.
3. Review scene-by-scene storyboards.
4. Select or upload AI avatars and render video clips.
5. Hand off directly into Meta Ads > Launch Studio as a paused draft.

![Creative Studio Video Ads 6-stage pipeline](/static/guide-shots/creative-video.webp)

### SEO and AEO/GEO {#seo-aeo-geo}

Win both Google organic search and AI-answer engines (ChatGPT, Perplexity, Google AI Overviews).

- **AEO Query Board:** The questions worth money for your store, in five stages from "has a problem" to "ready to buy", each scored 1 to 100 for how close it is to a sale. If you have a shop, you also get city questions ("best <your kind of shop> in <your city>"). Pick 10, 30 or 50 and edit any of them. Ask them all on ChatGPT, Gemini and Claude at once and read the answers side by side. **Sites to reach** ranks every site the answers cite by the value of the questions it controls where you're missing, with the right move for each kind of site.
- **AEO Query Board, after a run:** *Next moves* ranks the three to five things worth the most money. *Rivals* ranks you against each rival by how often the AIs pick the brand first and name it, per AI and per stage, and offers other brands the answers keep naming. *What AI says* lists every sentence that names you, tagged praise or concern by a plain word check, next to wrong facts. *Outreach* drafts a pitch for a site to reach from your Brand Brain facts; you send it yourself, mark it sent, and each rerun shows whether answers that cite that site now name you. *Campaigns* groups questions you are working on and compares how often you are named on them before and after the start against the questions left alone. *Shopping agents* reads five product pages the way an AI shopping agent does (no JavaScript) and checks price, stock, SKU, brand, returns, shipping and ratings in the structured data, with the code to add for your platform. *Changes* shows what you won and lost since the run before. *Make pages quotable* checks one of your pages against one question using a KDD 2024 study of AI answers (GEO: Generative Engine Optimization): quotes raised how much of the answer used a page by 41%, numbers by 31%, easy reading and naming sources by 28%, and keyword stuffing lowered it by 8%. The tab leads with the method that suits the question (numbers for best-pick and comparison questions, sources for price and policy questions, quotes for how-to questions) and can draft a rewrite that uses only your page, your Brand Brain, your store's own order counts and quotes you paste; anything missing is left as an [ADD: ...] gap. *Rivals* also shows *Share of answer*, the study's measure: how much of each answer sits in sentences naming the brand, with early sentences counting more. Tick *Ask again every week* and the rerun happens on its own; the changes go into the 9 a.m. brief.
- **SEO Launch & Watch:** Reads your live store for the basics: one main address, no stray noindex, canonical tags that match the sitemap, a sitemap split by page type, honest dates, brand markup, the favicon, real links and open doors for search bots. Then it lists the Search Console, Bing and GA4 set-up steps, reads a Search Console export (brand vs non-brand, questions, page 2 and 3) and lists the pages to build next.
- **AEO / GEO (AI Search):** Ask the questions shoppers ask before they know your name. Run them on Claude (your plan), OpenAI or Gemini (with keys), or paste answers from ChatGPT, Gemini, Perplexity, Google AI Mode and Copilot. The score counts only questions that don't name you: are you named, recommended (and in what place), and is your own site cited? Each lost answer gets a reason, and the Fix list turns those into one job each. Questions that name you are used to catch wrong prices and policies.
- **Technical Audit:** Check that AI search bots can reach your products, collections, blogs and pages (robots.txt and your CDN), that prices and text show without JavaScript, plus noindex, sitemap dates, metadata and schema. Blocking training bots is your choice and is not counted as a problem. An `llms.txt` file is a cheap extra, not a fix on its own.
- **Content Studio:** Generate brand-voice, fact-checked SEO articles and collection copy ready to export.

![SEO and AEO/GEO workspace](/static/guide-shots/seo-geo.webp)

### Landing Pages and CRO {#landing-pages-cro}

Turn paid and organic clicks into profitable orders.

- **Page Builder & Cloner:** Build 5 proven D2C funnel page types, clone reference URLs, and export Shopify OS 2.0 sections grounded in Brand Brain.
- **CRO & Heatmaps:** Audit above-the-fold clarity, import heatmap signals, and prioritize conversion experiments.
- **Site Speed:** Benchmark Core Web Vitals (LCP, INP, CLS), generate safe speed fixes, and roll back with one click.

![Landing Pages and CRO workspace](/static/guide-shots/lp-builder.webp)

### Retention Desk {#retention-desk}

Grow repeat customer revenue across Email, Automated Flows, SMS, WhatsApp, and Push.

- **Overview & Calendar:** Verify Klaviyo, WhatsApp Business, and OneSignal connections, spot missing core flows, and plan your monthly calendar.
- **Email Studio:** Generate brand-kit HTML emails with live preview, fact-checking, and one-click revision.
- **Automated Flows:** Plan and generate Welcome, Abandoned Cart, Browse, Post-Purchase, and Winback sequences.
- **SMS, WhatsApp & Push:** Write short, compliant messages with character/segment counts and lint checks.

![Retention workspace](/static/guide-shots/retention.webp)

### Coherence Loop {#coherence-loop}

Located inside **Brand Brain > Coherence**. Compares live Ads, Landing Pages, Emails, and SEO pages against your Brand Brain so offers, prices, shipping promises, and claims stay aligned across the entire funnel.

### Add a brand {#add-brand}

Settings > Brand setup > Add a brand is the one way to add a brand. "+ Add a new brand" in the brand menu, on Brand details and on the Agency's Brand Portfolio all open it.

**How we work it out.** Four steps: the brand (name, website, currency, market, and whether it sells gold or silver jewellery), its connections (Meta, the store and shipping), its real costs, then a review. Costs are asked for as they are, not as one margin guess: where product costs live (a Google Sheet link, a CSV, the store's cost field), the gold rate per 10 g and its date for jewellery, the prepaid discount and what it applies to, and the break-even ROAS if you know it. They are saved to the brand's files and its economics.

**How to use it.** Finish the four steps, then open the new brand or stay on the current one. Adding a brand never starts the agents; they run once you switch them on for it.

### Agency and CRM {#agency-crm}

Located inside **Agency**. Combines the Brand Portfolio (every brand's 30-day spend per currency, Meta ROAS, broken connections and cards waiting, with one-click switching) with the Agency Sales CRM: Sales Today, Pipeline, Sales Calls & Scorecards, Rep Coaching, Sales Learning, Contracts, Client Onboarding, and Access Checklists.

