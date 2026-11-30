"""The console as a desktop app (core/desktop/PRD.md).

    python -m core.desktop [brand_folder]        open the console in its own window (pywebview, Edge WebView2 on Windows)
    python -m core.desktop --add-shortcut         add "AI Blocks Media Buyer" to the Start menu (Windows, no admin)
    python -m core.desktop build                  the Windows app: dist/AIBlocks-MediaBuyer-<version>-win64.zip
    python -m core.desktop.smoke [--exe PATH]     end to end: start, overview answers, page loads, close, port free

core/desktop/state.py holds the rules (port, single copy, brand order, links, window place) without a window, so the
tests run headless; app.py is the window; build.py makes the exe; entry.py is the exe's first code.
Install the window and the builder with: pip install -e ".[desktop]"
"""

APP_NAME = "AI Blocks Media Buyer"
