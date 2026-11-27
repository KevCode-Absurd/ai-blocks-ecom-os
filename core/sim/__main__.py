"""python -m core.sim run|learn|adopt|agent|goal|serve <brand dir> ..."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from core.sim.run import SCENARIOS, Sim, adopt, learn_now, summary_md, write


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m core.sim")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="replay a test period with the base rules, walk-forward")
    r.add_argument("brand")
    r.add_argument("--test-from", required=True)
    r.add_argument("--test-to")
    r.add_argument("--money", choices=["move", "cut"])
    r.add_argument("--efficiency", type=float)
    r.add_argument("--only", nargs="*", choices=SCENARIOS)
    lr = sub.add_parser("learn", help="the learner's knobs for next month, with its track record")
    lr.add_argument("brand")
    lr.add_argument("--months", type=int, default=12)
    ad = sub.add_parser("adopt", help="owner adopts the learner's knobs for one rule")
    ad.add_argument("brand")
    ad.add_argument("rule")
    ad.add_argument("--by", required=True)
    ad.add_argument("--why", default="")
    ag = sub.add_parser("agent", help="what the agent asks the simulator: now, or a what-if")
    ag.add_argument("brand")
    ag.add_argument("what", choices=["now", "whatif"])
    ag.add_argument("--rule")
    ag.add_argument("--knobs", default="{}")
    ag.add_argument("--test-from")
    ag.add_argument("--test-to")
    ag.add_argument("--money", choices=["move", "cut"])
    ag.add_argument("--fresh", action="store_true", help="recompute even if today's answer is cached")
    gl = sub.add_parser("goal", help="the business goal: show it, test one on the past, or set it")
    gl.add_argument("brand")
    gl.add_argument("--priority", nargs="*", help="metrics in order: revenue gross_profit roas orders")
    gl.add_argument("--weights", nargs="*", type=float)
    gl.add_argument("--preset", choices=["revenue", "gross_profit", "roas", "revenue_profit", "orders"])
    gl.add_argument("--freed", choices=["auto", "move", "cut"], default="auto")
    gl.add_argument("--min-roas-x-breakeven", type=float)
    gl.add_argument("--max-gp-drop-pct", type=float)
    gl.add_argument("--max-revenue-drop-pct", type=float)
    gl.add_argument("--test-from")
    gl.add_argument("--set", action="store_true", help="adopt it (writes goal.yaml, tuning.yaml, a ledger event)")
    gl.add_argument("--by")
    gl.add_argument("--why", default="")
    sv = sub.add_parser("serve", help="the scenario picker page on this computer")
    sv.add_argument("brand")
    sv.add_argument("--port", type=int, default=8766)
    a = ap.parse_args(argv)
    if a.cmd == "run":
        s = Sim(Path(a.brand))
        res = s.run(a.test_from, a.test_to, a.money, a.efficiency, a.only)
        p = write(s.root, res)
        print(summary_md(res))
        print(f"Full result: {p}")
    elif a.cmd == "learn":
        out = learn_now(Sim(Path(a.brand)), a.months)
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    elif a.cmd == "adopt":
        print(json.dumps(adopt(Path(a.brand), a.rule, a.by, a.why), indent=2))
    elif a.cmd == "agent":
        from core.sim import agent  # noqa: PLC0415
        s = Sim(Path(a.brand))
        out = (agent.now(s, cache=not a.fresh) if a.what == "now" else
               agent.whatif(s, a.rule, json.loads(a.knobs), a.test_from, a.test_to, a.money))
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    elif a.cmd == "goal":
        from core.sim import goals  # noqa: PLC0415
        root = Path(a.brand)
        if not (a.priority or a.preset):
            print(json.dumps(goals.load(root), indent=2, ensure_ascii=False))
            return
        fl = {k: v for k, v in (("min_roas_x_breakeven", a.min_roas_x_breakeven), ("max_gross_profit_drop_pct", a.max_gp_drop_pct),
                                ("max_revenue_drop_pct", a.max_revenue_drop_pct)) if v is not None}
        g = goals.preset(a.preset) if a.preset else goals.make(a.priority, a.weights, fl, a.freed)
        if a.preset and (fl or a.freed != "auto"):
            g = goals.make(g["priority"], list(g["weights"].values()), fl, a.freed, g["name"], g["label"])
        s = Sim(root)
        sp = goals.Space(s)
        ev = goals.evaluate(s, g, a.test_from, space=sp)
        comp = goals.compare(s, [g] + [x for x in goals.presets() if x["name"] != g["name"]], a.test_from, space=sp)
        files = goals.write_report(root, ev, comp)
        print(goals.report_md(ev, comp))
        print(f"Report: {files['html']}")
        if a.set:
            if not a.by or not a.why:
                raise SystemExit("--set needs --by and --why")
            print(json.dumps(goals.adopt(root, g, ev, a.by, a.why), indent=2, ensure_ascii=False))
    elif a.cmd == "serve":
        from core.sim.serve import serve  # noqa: PLC0415
        serve(Path(a.brand), a.port)


if __name__ == "__main__":
    main()
