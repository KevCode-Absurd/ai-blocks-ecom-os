/* The steps of the console tour (tour.js runs them). Edit this file to change the tour: no other file needs to change.

   Each step:
     screen   the screen id to open first (the part after # in the address), or leave it out to stay where you are
     find     the visible heading or label to point at, exactly as it reads on screen. The tour lights up the box
              around it. Use * for a part that changes, like the currency in "Where * of sales goes". A list such as
              ["POAS", "Recommendation"] is tried in order, for screens that hide a column when a brand has no data
              for it. If none is on the page, the tip shows in the middle instead, so the tour never gets stuck.
     title    a short title for the tip
     text     one or two plain sentences (grade 8 to 9, no em dashes, no made-up numbers)

   The order follows the data: what the brand made, where the money went, what the AI knows, the Board where every
   suggestion waits for the owner's yes, then the many-brands view. Screen ids follow hubs.js (old ids redirect). */
window.TOUR_STEPS = [
  {
    screen: "brand-overview",
    title: "Welcome to your console",
    text: "This short tour shows how your numbers turn into clear daily moves. It takes about two minutes. Use the arrow keys or the buttons, and press Esc to leave at any time.",
  },
  {
    screen: "brand-overview",
    find: "Executive Brand Summary",
    title: "Start here every morning",
    text: "Store sales, total ad spend and the profit left after all ads, for the dates you pick. One look tells you if the business made money.",
  },
  {
    screen: "brand-overview",
    find: "What Worked",
    title: "What worked, what leaked, what to do",
    text: "The campaign making the most profit, any campaign losing money, and today's top moves. Each card links to the screen with the details.",
  },
  {
    screen: "brand-overview",
    find: "Channel Comparison Matrix",
    title: "Ad claims next to real sales",
    text: "Meta and Google each claim credit for sales. This table puts their claims beside what your store really sold, so you can see what is real.",
  },
  {
    screen: "costs",
    find: "Where * of sales goes",
    title: "Where the money goes",
    text: "Product cost, shipping and fees come out of every sale first. What is left has to pay for ads. That is how the console works out your break-even ROAS.",
  },
  {
    screen: "manager",
    find: ["POAS", "Recommendation"],
    title: "Ads Manager, judged on profit",
    text: "It looks like Meta Ads Manager, with two extras: POAS (profit for each unit spent on ads) next to ROAS, and a suggested move for each campaign.",
  },
  {
    screen: "brandbrain",
    find: "Health Score",
    title: "What the AI knows about the brand",
    text: "The Brand Brain holds the brand's facts: products, prices, voice and offers. The AI writes only from these facts. When one is missing, it asks instead of guessing.",
  },
  {
    screen: "board",
    find: ["Proposed", "Board"],
    title: "Nothing changes without your yes",
    text: "Every desk posts its ideas here as cards. Open a card for its evidence, its risk and how to undo it, then approve or reject. Nothing reaches your ad account on its own.",
  },
  {
    screen: "agent-os",
    find: ["Agents", "Roster"],
    title: "The team of agents",
    text: "Each agent watches one area and posts cards to the Board. Here you see who does what, which AI model it uses and when it runs.",
  },
  {
    screen: "chat",
    find: "Ask Atlas AI",
    title: "Ask in plain words",
    text: "Ask Atlas AI anything about your numbers, like which ad lost money last week. Open it from any screen with Ctrl+J.",
  },
  {
    screen: "agency-matrix",
    find: "Brand Portfolio",
    title: "Many brands, one view",
    text: "For agencies: every brand's spend, return and urgent moves side by side. Switch brands with one click. Each brand's data stays in its own folder.",
  },
  {
    screen: "brand-overview",
    title: "That is the whole loop",
    text: "Data comes in, code works out real profit, the AI suggests, and you say yes. Replay this tour any time from the Tour button at the bottom left.",
  },
];
