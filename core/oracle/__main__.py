"""python -m core.oracle train|daily|live|accuracy <brand dir> [options]"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m core.oracle")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("train", help="backtest, hill climb, ranges; promote only if the challenger wins")
    t.add_argument("brand")
    t.add_argument("--quick", action="store_true", help="re-score the champion without tuning")
    d = sub.add_parser("daily", help="score matured forecasts, write today's, re-tune on Mondays")
    d.add_argument("brand")
    lv = sub.add_parser("live", help="print live forecasts")
    lv.add_argument("brand")
    lv.add_argument("--level", default="campaign", choices=["campaign", "adset", "ad"])
    lv.add_argument("--from", dest="start")
    lv.add_argument("--to", dest="end")
    a = sub.add_parser("accuracy", help="print the last backtest headline numbers")
    a.add_argument("brand")
    args = ap.parse_args(argv)
    root = Path(args.brand)
    if args.cmd == "train":
        from core.oracle.train import train
        rep = train(root, quick=args.quick)
        print(json.dumps({k: rep.get(k) for k in ("ok", "version", "promoted", "promotion_reason", "seconds", "holdout",
                                                  "what_matters")}, indent=1, default=str))
    elif args.cmd == "daily":
        from core.oracle.live import daily
        print(json.dumps(daily(root)))
    elif args.cmd == "live":
        from core.oracle.live import forecast_level
        f = forecast_level(root, args.level, args.start, args.end)
        for r in f.get("rows", []):
            print(f"{r['name'][:60]:60} {r['pool_label']:12} spend {r['spend']:>10,} roas {r['roas']:.2f} "
                  f"({r['roas_p10']:.2f}-{r['roas_p90']:.2f}) gp {r['gross_profit']:>10,} {r['grade']}")
        print(json.dumps(f.get("totals"), default=str))
    else:
        from core.oracle.store import load_report
        rep = load_report(root) or {}
        print(json.dumps({"version": rep.get("version"), "holdout": rep.get("holdout"),
                          "what_matters": rep.get("what_matters")}, indent=1, default=str))


if __name__ == "__main__":
    main()
