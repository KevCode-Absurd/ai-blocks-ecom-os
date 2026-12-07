"""CLI entrypoint for the optional 24/7 D2C OS cloud runtime.

Usage:
    python -m core.cloud run [--clients-dir clients] [--brand <id>] [--host 0.0.0.0] [--port 8767] [--tick-sec 60]
    python -m core.cloud push <brand_folder> [--force]
    python -m core.cloud pull <brand_folder> [--force]
    python -m core.cloud cron --mode refresh|nightly|tick [--clients-dir clients]
    python -m core.cloud doctor [--clients-dir clients]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Literal, cast

from core.cloud import r2_sync, runtime

REPO = Path(__file__).resolve().parents[2]


def _resolve_brand(raw: str, clients_dir: Path) -> Path:
    p = Path(raw)
    return (p if p.exists() else clients_dir / raw).resolve()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.cloud", description="AI Blocks D2C OS optional 24/7 cloud runtime")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run Console HTTP + multi-brand 24/7 Always-On supervisor + R2 lifecycle")
    p_run.add_argument("--clients-dir", default=os.environ.get("AIB_CLIENTS_DIR", str(REPO / "clients")))
    p_run.add_argument("--brand", default=os.environ.get("AIB_DEFAULT_BRAND") or None)
    p_run.add_argument("--host", default=os.environ.get("AIB_HOST", "0.0.0.0"))
    p_run.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8767")))
    p_run.add_argument("--tick-sec", type=int, default=int(os.environ.get("AIB_TICK_SEC", "60")))

    p_push = sub.add_parser("push", help="Checkpoint DuckDB and push one brand snapshot to Cloudflare R2 / S3")
    p_push.add_argument("brand", help="Brand folder path or brand id under clients/")
    p_push.add_argument("--clients-dir", default=os.environ.get("AIB_CLIENTS_DIR", str(REPO / "clients")))
    p_push.add_argument("--force", action="store_true")

    p_pull = sub.add_parser("pull", help="Restore one brand snapshot from Cloudflare R2 / S3")
    p_pull.add_argument("brand", help="Brand folder path or brand id under clients/")
    p_pull.add_argument("--clients-dir", default=os.environ.get("AIB_CLIENTS_DIR", str(REPO / "clients")))
    p_pull.add_argument("--force", action="store_true")

    p_cron = sub.add_parser("cron", help="Run one scheduled sync + always-on tick + R2 snapshot pass")
    p_cron.add_argument("--mode", choices=("refresh", "nightly", "tick"), default="refresh")
    p_cron.add_argument("--clients-dir", default=os.environ.get("AIB_CLIENTS_DIR", str(REPO / "clients")))

    p_doc = sub.add_parser("doctor", help="Check cloud readiness (direct APIs, auth links, R2, warehouse size)")
    p_doc.add_argument("--clients-dir", default=os.environ.get("AIB_CLIENTS_DIR", str(REPO / "clients")))

    args = ap.parse_args(argv)
    clients_dir = Path(args.clients_dir).resolve()

    if args.cmd == "run":
        sup = runtime.CloudSupervisor(
            clients_dir,
            default_brand=args.brand,
            host=args.host,
            port=args.port,
            tick_sec=args.tick_sec,
        )
        sup.serve_forever()
        return 0

    if args.cmd == "doctor":
        print(json.dumps(runtime.doctor(clients_dir), indent=2))
        return 0

    cfg = r2_sync.SnapshotConfig.from_env()
    if args.cmd in ("push", "pull"):
        target = _resolve_brand(args.brand, clients_dir)
        brand_cfg = r2_sync.SnapshotConfig.from_brand(target) or cfg
        if brand_cfg is None:
            print(json.dumps({"ok": False, "error": "Configure R2 in Control Plane > 24/7 Cloud or set AIB_R2_BUCKET + CLOUDFLARE_ACCOUNT_ID"}))
            return 2
        res = (
            r2_sync.checkpoint_and_push(target, brand_cfg, force=args.force)
            if args.cmd == "push"
            else r2_sync.pull(target, brand_cfg, force=args.force)
        )
        print(json.dumps(asdict(res), indent=2))
        return 0 if res.ok else 1

    if args.cmd == "cron":
        mode = cast(Literal["refresh", "nightly", "tick"], args.mode)
        res = runtime.run_cron_pass(clients_dir, mode=mode, cfg=cfg)
        print(json.dumps(asdict(res), indent=2))
        return 0 if res.ok else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
