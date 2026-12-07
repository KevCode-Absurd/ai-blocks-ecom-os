import tempfile
import threading
from pathlib import Path

from core.console import bundle


def _start() -> int:
    # Reuse cached bundles across browser launches while pandas and duckdb import below.
    cache_dir = Path(tempfile.gettempdir()) / "aiblocks-console-bundle-cache"
    bundles = bundle.Bundles(Path(bundle.__file__).with_name("ui"), cache_dir=cache_dir)
    t = threading.Thread(target=bundles.fresh, name="console-bundles", daemon=True)
    t.start()
    from core.console.serve import main

    t.join()
    return main(bundles=bundles if bundles.stamp is not None else None)


raise SystemExit(_start())
