"""python -m core.demo build clients/<brand> [--no-sync] [--today YYYY-MM-DD]
python -m core.demo example [clients/sample-card-co] [--no-sync]     a made-up brand, ready to open, in one step
python -m core.demo check clients/<brand>"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.demo")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="write every raw file for a demo brand from its demo_spec.yaml, then sync")
    b.add_argument("brand_root")
    b.add_argument("--no-sync", action="store_true", help="write the files only")
    b.add_argument("--today", help="pretend today is this day (default: today)")
    e = sub.add_parser("example", help="make the made-up example brand (spec, product list, ads), then build it")
    e.add_argument("brand_root", nargs="?", default="clients/sample-card-co")
    e.add_argument("--no-sync", action="store_true", help="write the files only")
    e.add_argument("--today", help="pretend today is this day (default: today)")
    c = sub.add_parser("check", help="print the demo brand's economics from the files it wrote")
    c.add_argument("brand_root")
    a = ap.parse_args(argv)
    from core.demo import generate
    root = Path(a.brand_root).resolve()
    if a.cmd == "check":
        print(json.dumps(generate.economics(root), indent=2, default=str))
        return 0
    if a.cmd == "example":
        generate.write_example(root)
    today = date.fromisoformat(a.today) if a.today else None
    res = generate.build(root, today=today, sync=not a.no_sync)
    print(json.dumps(res, indent=2, default=str))
    if a.cmd == "example":
        print(f"\nDone. Open it:  python -m core.console {a.brand_root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
