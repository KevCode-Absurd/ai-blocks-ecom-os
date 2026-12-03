"""Where the repo and the agent pack live. Kept apart from core/engine/workspace.py (which loads pandas) so that light
modules (tuning, the always-on tick, the guards) can find the pack without loading pandas first.
core/engine/workspace.py re-exports both names, so `from core.engine.workspace import AGENT_DIR` still works."""

from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# Which agent pack to use. A fork lives in agents/<its-id>/; `python -m core.pack run` sets AIB_AGENT from the
# brand's workspace.yaml so every script in that run reads the fork's jobs, rules, tuning and templates.
AGENT_DIR = Path(os.environ["AIB_AGENT_DIR"]) if os.environ.get("AIB_AGENT_DIR") else REPO / "agents" / os.environ.get("AIB_AGENT", "d2c-meta-media-buyer")
