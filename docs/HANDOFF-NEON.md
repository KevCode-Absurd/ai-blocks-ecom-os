# Handoff: refine the media buyer console's UI

For a design-and-code model picking up the console's interface. Read this, then the files it points to. Ask before
changing anything listed under "Do not change".

## What the product is

An AI Meta media buyer for D2C brands. One person (the brand owner or their media buyer) opens it every morning and
needs three answers in under a minute:

1. Am I making money on Meta? (profit after ad spend, not just ROAS)
2. What should I do to each live campaign today? (raise, hold, cut, pause, test)
3. What is waiting for my yes? (the agent proposes; nothing reaches Meta until the owner clicks)

Everything else is depth behind those three. The same UI runs in a browser tab (served by Python on 127.0.0.1) and
inside the Windows desktop app (pywebview / Edge WebView2, `core/desktop/`). There is no framework and no build step:
plain JS modules, one CSS bundle and one JS bundle made by `core/console/bundle.py` at start-up.

## Who uses it

- A D2C founder who is not a media buyer. Reads money, not jargon. Uses it on a laptop and sometimes a phone.
- A media buyer running several brands. Wants density and keyboard speed (Ctrl+K jump, `/` search).

Copy is plain English at a grade 8 to 9 reading level. Tooltips explain every number (`UI.info`, `[[anchor]]` links
into `/guide`).

## Design direction (decided; keep it)

- Black and white, premium and calm: think Linear, Polar, Laravel Cloud. Dark is the default; light must be equal.
- Colour means money only: green = makes money, red = loses money. Linear purple (`--violet`) is the one accent for
  marks that are not profit or loss (selected state, focus, "above average" bars).
- Text never shouts in colour. Numbers use Inter with tabular figures.
- No gradients, no glass, no skins, no decorative illustrations.

Tokens live at the top of `core/console/ui/app.css` (`:root` light, `[data-theme=dark]` dark): surfaces `--bg/--panel/
--raise`, lines, text levels `--text/--text-2/--muted/--faint`, money `--pos/--neg/--warn`, chart steps `--c1..6`,
greys `--s1..7`, purple sequential `--seq1..5`, type scale `--fs-*` and `--t-*`, spacing `--sp-*`, radii `--r-*`.

## File map

| What | Where |
|---|---|
| Shell: sidebar, header, range picker, ticker, status bar, routing, charts (hand-drawn SVG) | `ui/lib.js` |
| Components (cards, KPI strip, tables, layout editor, rail) | `ui/kit.js`, `ui/kit.css` |
| Global styles and tokens | `ui/app.css` |
| One file pair per screen | `ui/screens/<screen>.js` + `.css` (each pushes itself onto `window.SCREENS`) |
| The page | `ui/index.html` |
| API the screens read | `serve.py` (`/api/*`), `desk_routes.py` (`/api/desk/*`) |
| Help text the `[[anchors]]` open | `guide.md` |
| Product spec for the buyer desk | `PRD-buyer-desk.md` |
| Desktop app (window, splash, packaging) | `core/desktop/` |

## Screens (34) and the job of each

Main: Overview (the three answers), Analysis (why a campaign is up or down), Plan next (what to launch, from the
account's own history), Experiments, Launch (4-step campaign builder; stages a Meta draft), Ads Manager (Meta's table
with the agent's advice per row), Actions (proposals waiting for a yes).
Performance: Ads, Approvals, Agent (the always-on loop and its switches), Profit, Channels mix, Goals, Pacing,
Budget, Stock (sold-out products still advertised), Simulator, Signals (what Meta rewards now), Lift, Lessons.
Data: Data, Sources, Input costs, Shipping, Costs, Profit to Meta, Memory, Learning, Rules, Log, Traces, People,
Setup, Settings.

## What the 30 Nov check found

Checked in the browser at 1280x800 and 390x844, dark and light, all 34 screens, on a sandbox copy of a real brand:

- No script errors, no horizontal page scroll, no "undefined" / "NaN" text on any screen.
- Screen switch times (warm): most 60-400 ms; Plan next 1.2 s and Lift 3.9 s on first open (server-side reads).

What would make it better (your brief):

1. **Too many screens in the sidebar.** 34 items in three groups is a lot for a founder. Propose a simpler map:
   which screens are daily (keep in the sidebar), which are weekly (one level down), and which are setup (Settings).
   Do not delete a screen's function; move it.
2. **Tap targets on a phone.** Many buttons and links are under 24 px tall at 390 px wide (info icons, chips, table
   links; worst on Memory, Costs, Goals, Signals). Make them 32 px or more without making the desktop view looser.
3. **Overview "Today so far" just after midnight** shows a spend with 0 revenue and 0.00x ROAS, which reads as
   alarming. Show "Too early to judge" until a minimum spend or hour.
4. **Ads Manager**: under "Active or delivered", many rows show 0 spend and status "unknown" / "new". Make the
   default view only what spent in the range, and make the status words plain ("Off", "New, not yet delivering").
5. **Long names get cut** (Actions proposal titles, Analysis campaign chips, Ads Manager names). Show the full name
   on hover and on a phone wrap to two lines.
6. **Sparse charts**: Profit's bubble chart with 3 campaigns is mostly empty. Below 5 points, a ranked list reads
   better than a scatter.
7. **Signals heatmap** on a phone runs past the screen edge; let it scroll inside its card.
8. **Empty states** (Actions "No priced proposals yet", Stock when no stock source is connected) should say what to
   do next, with the button to do it.
9. **Overall hierarchy**: every screen opens with a KPI strip of 5-6 tiles. Consider one headline sentence first
   ("You lost 32,202 yesterday; 3 campaigns caused it") with tiles under it.

## Do not change

- Anything that sends a change to Meta: every such button needs the owner's click and shows what will change first.
  Never add auto-apply, never default a switch to on.
- The money colours (green/red only for profit and loss) and the black/white base.
- API shapes in `serve.py` / `desk_routes.py` (other screens and tests read them). Ask for a new field instead.
- The guide anchors (`[[name]]`) that tooltips link to.
- No new frameworks, fonts from a CDN, or build steps; the app must start fast offline.

## How to run it

```
python -m core.console clients/<brand> --port 8767      # browser
python -m core.desktop <brand>                           # the window
python -m pytest core/test -q                            # tests (keep them passing)
```

Screenshots of the 30 Nov state come separately: they contain a real brand's numbers, so do not publish them.
