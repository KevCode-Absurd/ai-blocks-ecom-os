"""Value rules: which ages, genders, places, devices and placements are worth bidding more (or less) for, per ad set,
from this brand's own history, ready for the owner to apply from the console.

    python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/value_rules.py clients/<brand>

The maths lives in core/engine/value_rules.py (shrinkage, clamping, rule order, eligibility, the location economics,
the Ads Manager sheet). This step reads the warehouse and the brand's files and writes:
  outputs/value_rules/proposals.json      per ad set: eligible or why not, the ordered rules with their evidence,
                                          the expected impact (an estimate), the Ads Manager sheet and API body
  outputs/value_rules/segment_stats.csv   every segment behind them: spend, purchases, Meta value, true value,
                                          ratio, shrunk ratio, 90% range, confidence, adjustment
  warehouse value_rules.segment_stats / value_rules.proposals (rebuilt each run; value_rules.actions is kept)
Nothing is sent to Meta. Applying a rule set is the owner's click on the console's Value rules screen.
Without breakdown files it says what is missing and stops (status DEGRADED).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine import value_rules


def main(path: str) -> dict:
    return value_rules.summary(value_rules.run(Path(path)))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(main(sys.argv[1]), indent=1, default=str))
