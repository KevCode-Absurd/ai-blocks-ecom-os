"""python -m core.oracle train|daily|live|accuracy|early <brand dir> [options]"""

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
    e = sub.add_parser("early", help="which first-days numbers predict an ad's later result (PRD 22)")
    e.add_argument("brand")
    e.add_argument("--segment", default="all", choices=["all", "video", "static", "carousel", "catalog", "dynamic"])
    e.add_argument("--target", default="roas", choices=["roas", "poas", "profit", "revenue", "purchases", "beat_be"])
    e.add_argument("--window", type=int, default=3, choices=[3, 5, 7])
    e.add_argument("--horizon", type=int, default=28, choices=[14, 28])
    e.add_argument("--campaigns", default="", help="comma-separated campaign ids")
    e.add_argument("--level", default="ad", choices=["ad", "adset", "campaign"])
    e.add_argument("--fresh", action="store_true", help="recompute instead of reading the cache")
    e.add_argument("--json", action="store_true", help="print the full API payload")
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
    elif args.cmd == "early":
        from core.oracle.early_signals import early_signals, summary
        res = early_signals(root, segment=args.segment, target=args.target, window=args.window, horizon=args.horizon,
                            campaign_ids=[c for c in args.campaigns.split(",") if c.strip()], fresh=args.fresh,
                            level=args.level)
        print(json.dumps(res, indent=1, ensure_ascii=False, default=str) if args.json else summary(res))
    else:
        from core.oracle.store import load_report
        rep = load_report(root) or {}
        print(json.dumps({"version": rep.get("version"), "holdout": rep.get("holdout"),
                          "what_matters": rep.get("what_matters")}, indent=1, default=str))


if __name__ == "__main__":
    main()
