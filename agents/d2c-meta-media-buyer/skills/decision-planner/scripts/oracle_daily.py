"""Oracle daily step (docs/prds/19-PRD-ORACLE.md, section 8): score the forecasts whose window has closed, write
today's forecasts for every live campaign, ad set and ad, and on Mondays re-run the backtest and hill climb.

    python oracle_daily.py <brand dir>

Writes only outputs/oracle/. Reads the warehouse read-only. Never calls Meta.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))


def run(brand: str) -> dict:
    from core.oracle.live import daily

    root = Path(brand)
    res = daily(root)
    out = root / "outputs" / "decision-planner"
    out.mkdir(parents=True, exist_ok=True)
    (out / "oracle_daily.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    return res


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1])))
