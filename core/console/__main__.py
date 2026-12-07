import threading
from pathlib import Path

from core.console import bundle


def _start() -> int:
    # Build the page's two bundles while pandas and duckdb import below.
    bundles = bundle.Bundles(Path(bundle.__file__).with_name("ui"))
    t = threading.Thread(target=bundles.fresh, name="console-bundles", daemon=True)
    t.start()
    from core.console.serve import main

    t.join()
    return main(bundles=bundles if bundles.stamp is not None else None)


raise SystemExit(_start())
