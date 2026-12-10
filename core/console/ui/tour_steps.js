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
    text: "Two minutes: how numbers become daily moves. Esc leaves.",
  },
  {
    screen: "brand-overview",
    find: "Executive Brand Summary",
    title: "Start here every morning",
    text: "Sales, ad spend and profit after ads. Did we make money?",
  },
  {
    screen: "brand-overview",
    find: "What Worked",
    title: "What worked, what leaked, what to do",
    text: "Best campaign, worst campaign, today's top moves.",
  },
  {
    screen: "brand-overview",
    find: "Channel Comparison Matrix",
    title: "Ad claims next to real sales",
    text: "What Meta and Google claim, beside what the store sold.",
  },
  {
    screen: "costs",
    find: "Where * of sales goes",
    title: "Where the money goes",
    text: "Costs come out first. What is left pays for ads.",
  },
  {
    screen: "manager",
    find: ["POAS", "Recommendation"],
    title: "Ads Manager, judged on profit",
    text: "Ads Manager plus profit per rupee spent and a move.",
  },
  {
    screen: "brandbrain",
    find: "Health Score",
    title: "What the AI knows about the brand",
    text: "The brand's facts. The AI writes only from these.",
  },
  {
    screen: "board",
    find: ["Proposed", "Board"],
    title: "Nothing changes without your yes",
    text: "Every idea is a card. You approve or reject.",
  },
  {
    screen: "agent-os",
    find: ["Agents", "Roster"],
    title: "The team of agents",
    text: "Who watches what, which model, and when it runs.",
  },
  {
    screen: "chat",
    find: "Ask Atlas AI",
    title: "Ask in plain words",
    text: "Ask anything about your numbers. Ctrl+J from any screen.",
  },
  {
    screen: "agency-matrix",
    find: "Brand Portfolio",
    title: "Many brands, one view",
    text: "Every brand side by side. Switch in one click.",
  },
  {
    screen: "brand-overview",
    title: "That is the whole loop",
    text: "Data in, real profit, AI suggests, you decide.",
  },
];
