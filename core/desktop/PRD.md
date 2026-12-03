# Desktop app: AI Blocks D2C OS in its own window

The console as a real app: double-click an icon and AI Blocks D2C OS opens in its own window in about a second, with
the brand's numbers. No terminal, no browser tab, no port numbers. Phones use the same console as an installable web
app (docs/prds/09-PRD-LEAN-FAST-PREMIUM.md), so there is one codebase.

## Who and what "done" means

- A founder, operator or media buyer on Windows (Mac and Linux run the same code from source).
- Done: unzip, double-click **AI Blocks D2C OS**, pick or create a brand once, and the Overview is on screen.
  Every console screen works inside the window, including uploads, downloads, links and the guide.
- The always-on agent (nightly pull, rules, tickets) keeps running as a scheduled task whether the window is open or not.

## Choice of technology

| Option | Window engine on Windows | Size | Verdict |
|---|---|---|---|
| Tauri (Rust shell) | WebView2 (Edge) | ~10 MB + our Python | Same engine as pywebview, so no speed gain; needs the Rust and MSVC toolchains (several GB) on every build machine |
| Electron | its own Chromium | 150 MB+, more memory | Heavier and slower to start |
| **pywebview (chosen)** | WebView2 (Edge), already on Windows 11 | small | The console server is the same Python, in its own process: no second runtime, fastest start |

The console's speed limits were network round trips and opening the database (fixed in the buyer-desk sprint: 3
requests, gzip, caches). Rendering is the same Edge engine in every option above, so a Rust rewrite buys nothing here.

## How it works

1. `python -m core.desktop` (and the packaged `.exe`) starts.
2. One copy only: a second launch brings the open window forward instead of starting another server.
3. The window appears at once with a still "Opening <brand>" screen; the console server starts on a free local port
   (127.0.0.1 only) in its own process (core/desktop/server_proc.py), which stops when the app does, even if the app
   is killed; the window switches to it as soon as it answers. `AIB_DESKTOP_INPROCESS=1` runs it in a thread instead.
4. Brand: the last one used, else the brand menu, else the console's Setup screen (first run).
5. Links to other sites open in the normal browser. File inputs and downloads work in the window.
6. Window size and position are remembered. Closing the window stops the server; the scheduled agent is separate.
7. A Start menu shortcut is offered on first run.

## Packaging

- PyInstaller one-folder build with an icon and the pack version: `python -m core.desktop build` writes the zip to
  `dist/` (its folder and app names are set in `core/desktop/build.py` and `core/desktop/__init__.py`).
- The pack zip (core/pack/bundle.py) includes the app folder for Windows.

## Speed budget (measured, not guessed)

| Moment | Budget | Measured 30 Nov (exe / from source) | |
|---|---|---|---|
| Double-click to window visible | under 0.5 s | 0.18-0.28 s / 0.20-0.25 s (the real window: 0.87-0.98 s / 0.93-1.07 s) | met |
| Double-click to Overview with numbers (cold) | under 2 s | 1.94-2.29 s / 1.84-2.39 s (median about 2.1 s) | borderline |
| 3 Dec: double-click to Overall Brand with numbers | under 2 s | 1.93-2.14 s / 2.29-2.31 s (was about 3.0 s on 3 Dec before the server's own process); Brand Brain and desk cards about 2 s later; 2 of 9 runs had a 6 s server start, all of it in the imports, cause not found | borderline |
| 3 Dec: switching screens | under 300 ms | 29-275 ms on a warm app | met |
| Switching screens | under 300 ms | 50-270 ms for Actions, Ads Manager, Agent, Overview; Profit 250-480 ms | Profit misses |
| Memory with the window open | under 300 MB | 570-610 MB private working set (Task Manager), 910-950 MB working set summed | missed |

How it was measured: `python -m core.desktop.smoke <brand> --measure [--exe ...]` on this laptop (Windows 11, other
agents running), brand: a sandbox copy of a real brand's folder (730 MB warehouse, read mode, no ad account id so
nothing reaches Meta), 4 runs each, the first with a new app folder (new WebView2 profile). Times are from the moment
the process started (Windows' own process start time), read from the window's own clock: "window visible" is the
first window on screen, "Overview" is when the console's progress bar says the Overview has drawn with its numbers,
screen switches are timed the same way 4 s after the Overview (when its follow-up reads have settled).

What was fixed to get here:
- A plain Win32 window ("Opening <brand>", same place, size and colours) goes up about 0.2 s after the double-click
  (core/desktop/splash.py). The real window needs .NET and WebView2, about 0.55 s on their own, and replaces it.
- The server starts before the window, in a thread; the page's two bundles are built in a second thread while pandas
  and duckdb import (the build is mostly a node syntax check and gzip, which leave Python free): server ready went
  from 1.9 s to about 1.1 s.
- The Overview no longer waits for `/api/impact` (the simulator, 1.1 to 1.9 s cold): it draws with its own reads and
  the money-on-the-table line fills in after (ui/screens/today.js). Rendered went from 4.4 s to about 2 s.
- The ticker and status line ask after the first screen has drawn (lib.js), and a fresh `/api/impact` asked within
  5 s of the last reuses it, so two simulator runs no longer compete with the first screens.
- Child programs (node, claude, powershell, python jobs) start without console windows, which also made the bundle
  build twice as fast in the exe.
- Exit ends the process directly once the window, the server and the settings are done: a normal exit sometimes
  hung or crashed in the window engine's .NET teardown.
- 3 Dec: the console server runs in its own process (core/desktop/server_proc.py). In the window's process its
  reads waited on the window engine's threads: a cold Overall Brand read took about 1.5 s there against 1.0 s alone.
- 3 Dec: Overall Brand draws its numbers first (`?pulse=later`) and fills Brand Brain, coherence and the desk cards
  from their own read (`/api/desk/brand/overview/pulse`): the cross-desk summary behind them was 0.7 s of a cold 1 s.
- 3 Dec: the page's bundles are read back from the last build on disk (about 40 ms) instead of rebuilt (0.3-0.6 s
  next to the server's imports); jsonschema loads only when a pack is checked; the app's icon is drawn once, not on
  every start (it took 1.6 s).

What is left, and why:
- Memory: the WebView2 GPU process is 250-290 MB and the console's Python (pandas, duckdb, data) about 210 MB; the
  page's renderer about 70 MB. `--disable-gpu` (WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS) brings the total to about
  330 MB but software drawing makes screen switches 400+ ms. Kept the GPU on: speed first. The lead's call.
- Overall Brand at about 2.3 s (3 Dec, from source, quiet laptop): window 1.05-1.12 s, server ready 1.37-1.47 s,
  page loaded 1.58-1.68 s, numbers drawn 2.29-2.31 s; Brand Brain and the desk cards fill about 2 s later. The
  floor is the server's imports (pandas, duckdb: about 0.8 s, more while WebView2 starts on the other cores),
  `/api/brand` (about 0.2 s cold, most of it opening the warehouse) and the overview's own cold read (about 0.5 s).
  Below 2 s would need the numbers read without pandas or a saved first screen shown while the server starts.
- Profit: its read is slower while the simulator is still warming in the background.

## Checks before it is called done

- Unit tests: port choice, single copy, brand choice, server start and stop, external links.
- End to end: build the exe, start it, confirm the server answers and the Overview loads, close it, confirm the
  server is gone.
- UI/UX pass on every screen in the window, light and dark, wide and narrow.
- Speed pass against the budget above.
- UI rules for any further polish: `core/console/DESIGN.md`.
