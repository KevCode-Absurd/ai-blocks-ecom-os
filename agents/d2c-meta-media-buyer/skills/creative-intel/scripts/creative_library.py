"""First creative-intel step: rebuild creative_library/ (ad lifetime, monthly rows, manifest, copy library, README) from
the Meta files and media already on disk, so every later step reads today's ads.

    python agents/d2c-meta-media-buyer/skills/creative-intel/scripts/creative_library.py clients/<brand> [--min-spend N]

The work is in core/connect/creative_library.py (the nightly sync runs the same build). Reads local files only; a
library built by hand or by brand scripts (no .built_by.json marker) is left untouched and reported as REFUSED.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.connect.creative_library import main

if __name__ == "__main__":
    raise SystemExit(main())
