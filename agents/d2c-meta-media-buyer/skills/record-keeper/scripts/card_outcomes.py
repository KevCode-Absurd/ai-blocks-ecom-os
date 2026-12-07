"""Score past tickets against what happened next and keep each Playbook Card's track record.

    python agents/d2c-meta-media-buyer/skills/record-keeper/scripts/card_outcomes.py clients/brand-01

Thin wrapper over core/knowledge/card_outcomes.py so it runs as a job step.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.knowledge.card_outcomes import run

if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), default=str))
