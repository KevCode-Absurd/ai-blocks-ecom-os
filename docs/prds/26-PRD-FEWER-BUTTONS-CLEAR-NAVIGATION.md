# PRD 26: Fewer buttons, clear navigation

Owner ask (15 Dec 2026): "Eliminate the need for buttons. Use dropdowns, sliders, pickers. Make navigation
backward-able: main, then sub, then sub. Remove clutter and redundancy. Polished and clean."

## 1. The problem

- A Meta Ads page stacks five rows of navigation before any number: the brand breadcrumb, the place's tab row (8
  tabs), a sub-pill row, the tab's title and hint row, and often the screen's own tab bar. Each is a row of buttons.
- Screens use rows of pill buttons for choices that are really one pick from a list (which metric, which trait, which
  window), one button per row for row actions, and a "Refresh" button on many screens.
- The breadcrumb is plain text: you can't click back up a level.
- Long dropdowns (16 traits, 40 campaigns) have no search.

## 2. Rules: the right element for each job

| The job | Use | Not |
| --- | --- | --- |
| Go to a place, then a tab | Sidebar tree: place, its tabs nested under it | A tab row on the page |
| Go back up a level | Clickable breadcrumb, each level a link | Back buttons |
| Jump to a sibling tab or sub-tab | Breadcrumb switcher (the last levels open a list of siblings) | Another tab row |
| Pick one of 2 to 4 views | Segmented control | Separate buttons |
| Pick one of 5 or more | Dropdown, searchable past 8 options | A row of pills |
| Add a filter, a trait, a column | A "+ Add" dropdown that adds a chip or another dropdown (pivot bar) | A panel of pill buttons |
| Show active filters | Chips with × (click the chip to edit it) | Text plus a "Clear" button per filter |
| Turn something on or off | Switch | A pair of On / Off buttons |
| A number, a threshold, a budget step | Slider (with the value shown) or stepper | A free text box |
| Open a row | Click the row (a › at the end) | An "Open" or "Explore" button per row |
| Secondary actions on a card or row | One ⋯ menu | Three or four buttons |
| The one action that changes something | One primary button (Save, Approve, Launch, Apply) | Several equal buttons |
| Rarely used detail | Disclosure (details) or the (i) hint | Always-open text |

Buttons stay for actions that change state (save, approve, launch, send, apply, delete) and for Cancel next to them.

## 3. Navigation

- **Sidebar tree.** Groups (Growth Channels, Intelligence, Agency, Workspace) hold places. The place you are in
  opens to show its tabs underneath, indented. Clicking a place opens its first tab (Meta Ads opens Overview).
- **One row on the page.** The place's tab row leaves the page (it is in the sidebar now). The page keeps only the
  third level, a tab's views (Account Insights: Account Insights, Creatives), as one quiet underline row.
- **Breadcrumb you can click.** `Uvola › Meta Ads › Account Insights › Creatives`. Every level is a link. The last
  two levels carry a ▾ that lists their siblings, so you can jump across without going up.
- **Back and forward.** Every level is its own `#hash`, so the browser's back button and Alt+Left walk back up the
  path you took.
- **Title row.** The tab's name, its one-line hint behind an (i), and "Learn more" in the same line.

## 4. Kit changes (every screen gets them)

- `enhanceSelect`: a search box at the top of any dropdown with more than 8 options; disabled options show their
  reason on hover.
- `K.seg`: 5 or more options draw as a dropdown instead of a pill row; 2 to 4 stay segmented.
- `K.menuBtn` (⋯): the home for secondary card and row actions.
- `K.switch`: an accessible on/off switch for settings that are on or off.

## 5. Screens done by hand

The most crowded screens first (counts from the audit), then the rest by pattern:

1. Ad Analytics Explore (done first, the model for the rest): filters are chips plus a "+ Add filter" dropdown with
   a searchable value list; rows, columns and layers are searchable dropdowns; view and colour are dropdowns; Best
   combinations is a pivot bar of dropdowns with a minimum-orders slider; rows open on click.
2. The rest of the top 20 from the audit: launch, SEO & AEO, control center, plan, AEO board, chat, creative video,
   founder, connections, brand brain, traces, CRM, hubs, Meta ops, Google keywords, library.

## 6. Done means

- No page shows more than one row of navigation under the breadcrumb.
- Every breadcrumb level is a link; back walks up.
- Every screen opens with no console errors (crawl of all screens).
- Tests pass; the console, the desktop app and the demo site are rebuilt; the Uvola walkthrough's screenshots are
  retaken where the screen changed.

## 7. Not in scope

- Changing what any screen computes.
- Removing a feature to cut buttons.
