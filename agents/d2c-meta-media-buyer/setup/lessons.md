# Lessons from real setups

Both setup skills read this file: `media-buyer-setup` (ads only) and `founder-brand-setup` (ads plus the whole
business). Each lesson is a question to ask or a check to run, never a fact about one brand. Brand facts go in
`clients/<brand>/`, not here.

Each lesson is tagged with who it is for:

- **[both]**: it changes the margin, so it changes break-even ROAS for every setup.
- **[founder]**: it only matters for the whole-business view (net income, cash, stock).

When a setup teaches something new, add it here in the same shape: a bold name, the tag, what goes wrong, and what to
ask or check. Then rebuild the manifest (`python -m core.pack manifest`).

## Money in

- **Off-store discounts [both].** Some brands give prepaid buyers a discount at the payment step (in the gateway, not
  the store). The store shows the full price but less is collected. Ask. If you miss it, revenue is overstated on every
  prepaid order and break-even looks easier than it is.
- **Test orders [both].** Owners test their own checkout. Ask for the order numbers and the name they used, and
  exclude them. A young brand's first orders are often mostly tests.
- **Price changes [both].** Break-even depends on today's price. Ask for every recent price change with its date.
  Show break-even at the current price, and blended over all orders. Give the creative agent today's prices, or it
  will quote an old average as the price.
- **Two store sources that disagree [both].** A reporting tool (a BI dashboard, a sheet) can count fewer orders than
  the store admin, for example by leaving out custom or offline orders. Check one month's order count and revenue
  against the store's own report before trusting either.
- **Refunds on cancelled prepaid orders [founder].** Ask whether paid-then-cancelled orders were refunded, and when.

## Costs

- **Product cost that moves [both].** Some products are priced from a commodity (gold, silver, cotton). The cost of
  the same item changes week to week. Keep costs dated, so a change starts from its date and old orders keep the old
  cost.
- **Kits and bundles [both].** A kit's cost is the sum of what is inside it. Ask for the bill of materials (each part
  and its cost), not one guessed number.
- **Packaging [both].** Boxes, inserts and tape per order are a real cost per order. Ask for it.
- **Stock purchases [founder].** Ask for each batch: date, units, amount, and whether tax is included. Without them,
  stock and cash flow go wrong. Stock can even show as negative.
- **Monthly and one-off costs [founder].** Software, the store plan, staff, rent, the accountant, samples, design.
  Ask whether each amount includes tax.

## Shipping and COD (mostly India)

- **Courier wallets include tax [both].** In India, aggregator wallet amounts usually already include GST. Adding GST
  on top overstates shipping. Check one invoice.
- **Per-shipment quotes are not costs [both].** The courier's quote per shipment can include a COD fee that the
  wallet never charged. Book what the wallet or passbook shows.
- **COD payout fees [both].** Couriers can keep a fee from each COD cash payout (a COD remittance fee). It is its own
  cost line.
- **Failed COD deliveries (RTO) [both].** A COD order that comes back costs shipping both ways and earns nothing. Use
  the courier's real return rate per state when there is one, and the owner's guess (written down as a guess) until
  then. US and other prepaid markets: ask about returns and chargebacks instead.
- **Weight disputes [founder].** Couriers sometimes bill a far heavier weight than the box. Book them as a cost, show
  net income with and without them, and ask whether the owner is disputing them.

## Fees and tax

- **Platform fees [both].** A hosted store can charge a fee on every order paid through another gateway, plus a
  monthly plan (sometimes discounted for the first months) and app charges. Read the billing page instead of guessing.
- **Gateway fees [both].** Read the settlement export when there is one. Rates differ by payment method.
- **Tax credit [both].** A tax-registered brand may claim input tax credit on ads, product cost, shipping and fees.
  Then those costs count without the tax. A brand that is not registered pays the tax as a cost. Ask; never assume.
- **Tax on ads [both].** In some countries the ad platform bills tax on top of the spend. Ask whether it is billed and
  whether it is claimed back.

## Ads and tracking

- **Young accounts [both].** Under 120 days of data, some analyses (goal replay, ad-level trait tests) cannot run
  yet. Say when they open instead of showing thin numbers as firm.
- **Live campaigns [both].** Check which campaigns and ads are live today from the account itself, not from old
  exports. Old exports keep paused ads looking live.
- **Sale-only results [both].** Results from a sale or festival week do not hold at full price. Mark sale periods in
  the sales calendar so the agent does not scale on them.
- **No holdout [both].** Without a holdout or a lift test, Meta's own numbers are the only proof that ads cause sales.
  Say so, and suggest a geo holdout when spend allows.
- **Ad URL tags [both].** Check that every ad's URL parameters are plain (not URL-encoded) and name the campaign the
  same way Meta does. If not, GA cannot tie its sessions to the right campaign.

## Google Analytics

- **GA under another login [both].** The live property is often under the brand-domain Google login, with an empty
  property under the owner's personal login. Match the property's tag id to the one on the store's pages.
- **Internal traffic [both].** Owner and team test checkouts inflate desktop conversion. Suggest excluding internal
  traffic in GA. That is the owner's call; never change GA settings yourself.

## Creative and copy

- **No invented proof [both].** Customer counts, ratings and named quotes must come from the brand's data. If they
  are not there, the ads make no proof claims.
- **The brand's "never allowed" list [both].** Ask what the brand never says or shows (urgency, discounts, certain
  claims), file it in `brand_brain/`, and check every idea against it.
