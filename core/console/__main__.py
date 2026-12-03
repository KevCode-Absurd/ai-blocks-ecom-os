import threading
from pathlib import Path

from core.console import bundle

# Build the page's two bundles (a node syntax check and gzip, mostly outside Python's lock) while pandas and duckdb
# import below: about half a second off the time to the first answer.
_bundles = bundle.Bundles(Path(bundle.__file__).with_name("ui"))
_t = threading.Thread(target=_bundles.fresh, name="console-bundles", daemon=True)
_t.start()

from core.console.serve import main  # noqa: E402

_t.join()
raise SystemExit(main(bundles=_bundles if _bundles.stamp is not None else None))
