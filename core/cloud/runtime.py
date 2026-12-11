"""24/7 Cloud Supervisor for AI Blocks D2C OS (Cloudflare Containers, Docker, or VPS).

Runs ONE lightweight process combining:
1. The Console HTTP server (``core.console.serve.make_server`` on ``0.0.0.0:$PORT``) with
   automatic non-localhost personal-link auth (``core.console.access``).
2. A background multi-brand Always-On supervisor thread that initializes timers and ticks
   ``core.alwayson`` across every active non-demo brand in ``clients/``.
3. Cron-trigger entrypoint (``run_cron_pass``) called either locally or by Cloudflare
   Worker Cron Triggers (``POST /api/cloud/cron``) for intraday ``[yesterday, today]``
   refresh, nightly close, and R2 warehouse checkpoint snapshots.
4. Graceful ``SIGTERM`` / ``SIGINT`` flush to Cloudflare R2 so ephemeral scale-to-zero
   containers never lose DuckDB warehouse updates or agent memory.
"""

from __future__ import annotations

import hmac
import json
import os
import signal
import threading
import time
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from core.cloud import r2_sync

CronMode = Literal["refresh", "nightly", "tick"]

_STATE_LOCK = threading.Lock()
_STARTED_AT = datetime.now(timezone.utc).isoformat(timespec="seconds")
_RUNTIME_STATE: dict[str, object] = {
    "mode": "local",
    "started_at": _STARTED_AT,
    "last_supervisor_pass": None,
    "last_cron_pass": None,
    "brands": {},
    "backups": {},
}


@dataclass(frozen=True)
class BrandTickStatus:
    brand: str
    ok: bool
    skipped: str | None = None
    timers_fired: int = 0
    runs: int = 0
    at: str = ""
    error: str | None = None


@dataclass(frozen=True)
class CronPassResult:
    ok: bool
    mode: CronMode
    started_at: str
    finished_at: str
    brands: dict[str, dict[str, object]] = field(default_factory=dict)
    backups: dict[str, dict[str, object]] = field(default_factory=dict)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_brand_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [b.strip() for b in raw.split(",") if b.strip()]


def is_demo_brand(brand_root: Path) -> bool:
    """Delegate demo-brand detection to ``sync_desk._is_demo_brand`` (single source of truth)."""
    from core.console import sync_desk

    return bool(sync_desk._is_demo_brand(Path(brand_root)))


def discover_active_brands(clients_dir: Path, *, include_demo: bool = False) -> list[Path]:
    """Return sorted brand directories under ``clients_dir`` (excluding demo brands by default)."""
    base = Path(clients_dir).resolve()
    if not base.exists():
        return []
    found: list[Path] = []
    for child in sorted(base.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if not ((child / "workspace.yaml").exists() or (child / "warehouse.duckdb").exists()):
            continue
        if not include_demo and is_demo_brand(child):
            continue
        found.append(child)
    return found


def hydrate_ephemeral_secrets(clients_dir: Path) -> list[str]:
    """Hydrate brand-scoped `.env` and console password from cloud secrets on cold boot.

    Secrets stay strictly in container-local files that ``r2_sync.EXCLUDED_BASENAMES``
    never uploads to R2.
    """
    from core.console import access

    base = Path(clients_dir).resolve()
    hydrated: list[str] = []

    raw_map = (os.environ.get("AIB_BRAND_SECRETS_JSON") or "").strip()
    if raw_map:
        try:
            parsed = json.loads(raw_map)
        except ValueError:
            parsed = {}
        if isinstance(parsed, dict):
            for bid, kv in parsed.items():
                if not isinstance(bid, str) or not bid or "/" in bid or "\\" in bid or ".." in bid:
                    continue
                if not isinstance(kv, dict):
                    continue
                bdir = base / bid
                if not bdir.is_dir():
                    continue
                lines: list[str] = []
                for k, v in kv.items():
                    ks = str(k or "").strip()
                    vs = str(v or "").replace("\r", "").replace("\n", "")
                    if ks and vs:
                        lines.append(f"{ks}={vs}")
                if lines:
                    env_path = bdir / ".env"
                    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                    try:
                        os.chmod(env_path, 0o600)
                    except OSError:
                        pass
                    hydrated.append(bid)

    pw_json = (os.environ.get("AIB_CONSOLE_PASSWORD_JSON") or "").strip()
    if pw_json:
        try:
            pw_parsed = json.loads(pw_json)
        except ValueError:
            pw_parsed = {}
        if isinstance(pw_parsed, dict):
            for bdir in discover_active_brands(base):
                entry = pw_parsed.get(bdir.name) if isinstance(pw_parsed.get(bdir.name), dict) else (
                    pw_parsed if pw_parsed.get("hash") and pw_parsed.get("salt") else None
                )
                if entry and entry.get("hash") and entry.get("salt") and not access.password_info(bdir).get("set"):
                    pw_file = bdir / access.PW_FILE
                    pw_file.write_text(json.dumps(entry), encoding="utf-8")
                    try:
                        os.chmod(pw_file, 0o600)
                    except OSError:
                        pass

    console_pw = (os.environ.get("AIB_CONSOLE_PASSWORD") or "").strip()
    if console_pw and len(console_pw) >= 10:
        for bdir in discover_active_brands(base):
            if not access.password_info(bdir).get("set"):
                access.set_password(bdir, console_pw, role="owner")

    raw_mcp = (os.environ.get("AIB_MCP_OAUTH_JSON") or "").strip()
    if raw_mcp:
        try:
            mcp_parsed = json.loads(raw_mcp)
        except ValueError:
            mcp_parsed = {}
        if isinstance(mcp_parsed, dict):
            from core.connect import mcp_client

            for scope_id, servers in mcp_parsed.items():
                if not isinstance(scope_id, str) or not isinstance(servers, dict):
                    continue
                if "/" in scope_id or "\\" in scope_id or ".." in scope_id:
                    continue
                target_dir = (base.parent / "agency") if scope_id == "agency" else (base / scope_id)
                if scope_id != "agency" and not target_dir.is_dir():
                    continue
                oauth_root = target_dir / mcp_client.OAUTH_DIR_NAME
                oauth_root.mkdir(parents=True, exist_ok=True)
                for srv_id, payload in servers.items():
                    if not isinstance(srv_id, str) or not mcp_client.SERVER_ID_RE.fullmatch(srv_id.strip().lower()):
                        continue
                    if not isinstance(payload, dict):
                        continue
                    p = oauth_root / f"{srv_id.strip().lower()}.json"
                    p.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                    try:
                        os.chmod(p, 0o600)
                    except OSError:
                        pass
                if scope_id not in hydrated:
                    hydrated.append(scope_id)

    return hydrated


def bootstrap_brands(
    clients_dir: Path,
    cfg: r2_sync.SnapshotConfig | None,
    brand_ids: list[str] | None = None,
) -> dict[str, r2_sync.RestoreResult]:
    """Restore configured brands from Cloudflare R2 / S3 if missing locally (e.g. cold container boot)."""
    if cfg is None:
        return {}
    base = Path(clients_dir).resolve()
    base.mkdir(parents=True, exist_ok=True)
    targets = list(brand_ids or _parse_brand_list(os.environ.get("AIB_CLOUD_BRANDS")))
    if not targets:
        targets = [p.name for p in discover_active_brands(base)]
    vkey = r2_sync.vault_key_from_env()
    out: dict[str, r2_sync.RestoreResult] = {}
    for bid in targets:
        if not bid or "/" in bid or "\\" in bid or ".." in bid:
            continue
        out[bid] = r2_sync.pull(base / bid, cfg)
        if vkey is not None and (base / bid).is_dir():
            try:
                r2_sync.pull_oauth_vault(base / bid, bid, cfg, vkey)
            except Exception:
                pass
    if vkey is not None:
        ag_dir = base.parent / "agency"
        ag_dir.mkdir(parents=True, exist_ok=True)
        try:
            r2_sync.pull_oauth_vault(ag_dir, "agency", cfg, vkey)
        except Exception:
            pass
    return out


def ensure_alwayson_ready(brand_root: Path) -> bool:
    """Initialize always-on memory and schedules for a brand if not initialized yet."""
    from core.alwayson import __main__ as alwayson_main
    from core.alwayson import store

    root = Path(brand_root).resolve()
    con = store.connect(root)
    try:
        count = con.execute("SELECT COUNT(*) FROM timers").fetchone()[0]
    finally:
        con.close()
    if count > 0:
        return False
    alwayson_main.init(root)
    return True


def run_alwayson_tick(brand_root: Path) -> BrandTickStatus:
    """Run one safe, lock-guarded always-on tick for a single brand."""
    from core.alwayson import __main__ as alwayson_main

    root = Path(brand_root).resolve()
    lock = alwayson_main.Lock(root)
    try:
        if not lock.acquire():
            return BrandTickStatus(brand=root.name, ok=True, skipped="locked_by_another_worker", at=_utc_now())
        try:
            ensure_alwayson_ready(root)
            res = alwayson_main.tick(root)
            return BrandTickStatus(
                brand=root.name,
                ok=True,
                skipped=str(res["skipped"]) if res.get("skipped") else None,
                timers_fired=int(res.get("timers_fired") or 0),
                runs=len(res.get("runs") or []),
                at=str(res.get("at") or _utc_now()),
            )
        except Exception as exc:
            return BrandTickStatus(
                brand=root.name,
                ok=False,
                at=_utc_now(),
                error=f"{type(exc).__name__}: {str(exc)[:240]}",
            )
    finally:
        try:
            lock.f.close()
        except OSError:
            pass


def verify_cron_secret(provided: str | None, expected: str | None = None) -> bool:
    """Constant-time validation of ``X-Cloud-Cron-Secret`` against ``AIB_CRON_SECRET`` (fails closed)."""
    secret = expected if expected is not None else os.environ.get("AIB_CRON_SECRET", "")
    if not secret or not provided:
        return False
    return hmac.compare_digest(provided.strip().encode("utf-8"), secret.strip().encode("utf-8"))


def run_cron_pass(
    clients_dir: Path,
    *,
    mode: CronMode = "refresh",
    cfg: r2_sync.SnapshotConfig | None = None,
    brand_ids: list[str] | None = None,
    include_demo: bool = False,
) -> CronPassResult:
    """Execute one scheduled cloud pass across active brands and flush snapshots to R2 if configured."""
    from core.alwayson import autosync

    started = _utc_now()
    base = Path(clients_dir).resolve()
    if brand_ids:
        brands = [base / b for b in brand_ids if (base / b).is_dir()]
    else:
        brands = discover_active_brands(base, include_demo=include_demo)

    brand_results: dict[str, dict[str, object]] = {}
    backup_results: dict[str, dict[str, object]] = {}
    all_ok = True

    for brand in brands:
        entry: dict[str, object] = {"mode": mode}
        if mode == "refresh":
            try:
                sync_res = autosync.quick(brand)
                entry["sync_ok"] = bool(autosync.ok(sync_res))
                entry["sync_state"] = (sync_res.get("meta_store") or {}).get("state")
            except Exception as exc:
                entry["sync_ok"] = False
                entry["sync_error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
                all_ok = False
        elif mode == "nightly":
            try:
                sync_res = autosync.nightly(brand)
                entry["sync_ok"] = bool(autosync.ok(sync_res))
                entry["sync_state"] = (sync_res.get("meta_store") or {}).get("state")
            except Exception as exc:
                entry["sync_ok"] = False
                entry["sync_error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
                all_ok = False

        tick_res = run_alwayson_tick(brand)
        entry["tick"] = asdict(tick_res)
        if not tick_res.ok:
            all_ok = False
        brand_results[brand.name] = entry

        if cfg is not None:
            snap = r2_sync.checkpoint_and_push(brand, cfg)
            backup_results[brand.name] = asdict(snap)
            if not snap.ok:
                all_ok = False
            vkey = r2_sync.vault_key_from_env()
            if vkey is not None:
                try:
                    r2_sync.push_oauth_vault(brand, brand.name, cfg, vkey)
                except Exception:
                    pass

    if cfg is not None:
        vkey = r2_sync.vault_key_from_env()
        ag_dir = base.parent / "agency"
        if vkey is not None and (ag_dir / ".mcp_oauth").is_dir():
            try:
                r2_sync.push_oauth_vault(ag_dir, "agency", cfg, vkey)
            except Exception:
                pass

    finished = _utc_now()
    with _STATE_LOCK:
        _RUNTIME_STATE["last_cron_pass"] = {
            "mode": mode,
            "started_at": started,
            "finished_at": finished,
            "ok": all_ok,
        }
        cur_brands = dict(_RUNTIME_STATE.get("brands") or {}) if isinstance(_RUNTIME_STATE.get("brands"), dict) else {}
        cur_brands.update(brand_results)
        _RUNTIME_STATE["brands"] = cur_brands
        cur_backups = dict(_RUNTIME_STATE.get("backups") or {}) if isinstance(_RUNTIME_STATE.get("backups"), dict) else {}
        cur_backups.update(backup_results)
        _RUNTIME_STATE["backups"] = cur_backups

    return CronPassResult(
        ok=all_ok,
        mode=mode,
        started_at=started,
        finished_at=finished,
        brands=brand_results,
        backups=backup_results,
    )


def backup_all_brands(
    clients_dir: Path,
    cfg: r2_sync.SnapshotConfig | None = None,
    *,
    force: bool = False,
    include_demo: bool = False,
) -> dict[str, dict[str, object]]:
    """Push R2 snapshots for all active brands."""
    effective = cfg if cfg is not None else r2_sync.SnapshotConfig.from_env()
    if effective is None:
        return {}
    out: dict[str, dict[str, object]] = {}
    for brand in discover_active_brands(clients_dir, include_demo=include_demo):
        res = r2_sync.checkpoint_and_push(brand, effective, force=force)
        out[brand.name] = asdict(res)
    with _STATE_LOCK:
        _RUNTIME_STATE["backups"] = dict(out)
    return out


def doctor(clients_dir: Path) -> dict[str, object]:
    """Inspect cloud-readiness for all active brands (direct APIs, auth, R2, cron secret, disk size)."""
    from core.connect import connections
    from core.console import access

    base = Path(clients_dir).resolve()
    cfg = r2_sync.SnapshotConfig.from_env()
    brands_report: list[dict[str, object]] = []
    total_mb = 0.0

    for brand in discover_active_brands(base):
        db = brand / "warehouse.duckdb"
        db_mb = round(db.stat().st_size / (1024 * 1024), 2) if db.exists() else 0.0
        total_mb += db_mb
        try:
            conn = connections.load(brand)
        except Exception:
            conn = {}
        env_keys = set(connections.env(brand))
        meta_route = str((conn.get("meta") or {}).get("route") or "mcp")
        store_route = str((conn.get("store") or {}).get("route") or "csv_drop")
        ppl = access.load(brand)
        has_owner_link = any(p.get("role") == "owner" and p.get("key_hash") for p in ppl.get("people") or [])

        issues: list[str] = []
        if meta_route == "mcp":
            from core.connect import mcp_client

            if not mcp_client.is_ready(brand, "meta"):
                issues.append(
                    "meta.route is 'mcp' but Meta MCP is not signed in yet; click Connect on Settings > Connections "
                    "(or set route: api + META_ACCESS_TOKEN for headless cloud sync)"
                )
        elif "META_ACCESS_TOKEN" not in env_keys:
            issues.append("meta.route is 'api' but META_ACCESS_TOKEN is missing in brand .env")
        if store_route == "shopify_api" and "SHOPIFY_ACCESS_TOKEN" not in env_keys:
            issues.append("store.route is 'shopify_api' but SHOPIFY_ACCESS_TOKEN is missing in brand .env")
        if not has_owner_link:
            issues.append("No owner personal link in people.yaml yet (required when serving on 0.0.0.0)")

        brands_report.append(
            {
                "brand": brand.name,
                "warehouse_mb": db_mb,
                "meta_route": meta_route,
                "store_route": store_route,
                "owner_link_ready": has_owner_link,
                "cloud_ready": len(issues) == 0,
                "issues": issues,
            }
        )

    return {
        "clients_dir": str(base),
        "r2_configured": cfg is not None,
        "r2_bucket": cfg.bucket if cfg is not None else None,
        "cron_secret_configured": bool(os.environ.get("AIB_CRON_SECRET", "").strip()),
        "total_warehouse_mb": round(total_mb, 2),
        "fits_r2_free_tier_10gb": total_mb < 9500.0,
        "brands": brands_report,
    }


def status_snapshot(clients_dir: Path) -> dict[str, object]:
    """Read-only status payload for ``GET /api/cloud/status``."""
    cfg = r2_sync.SnapshotConfig.from_env()
    active = [p.name for p in discover_active_brands(clients_dir)]
    with _STATE_LOCK:
        snap = dict(_RUNTIME_STATE)
    return {
        "mode": snap.get("mode", "local"),
        "started_at": snap.get("started_at"),
        "active_brands": active,
        "r2_configured": cfg is not None,
        "r2_bucket": cfg.bucket if cfg is not None else None,
        "cron_secret_configured": bool(os.environ.get("AIB_CRON_SECRET", "").strip()),
        "last_supervisor_pass": snap.get("last_supervisor_pass"),
        "last_cron_pass": snap.get("last_cron_pass"),
        "brands": snap.get("brands") or {},
        "backups": snap.get("backups") or {},
    }


class CloudSupervisor:
    """Unified 24/7 cloud runtime: Console HTTP server + multi-brand Always-On loop + R2 lifecycle."""

    def __init__(
        self,
        clients_dir: Path,
        *,
        default_brand: str | None = None,
        host: str = "0.0.0.0",
        port: int = 8767,
        tick_sec: int = 60,
        backup_interval_sec: int = 1800,
        r2_config: r2_sync.SnapshotConfig | None = None,
    ) -> None:
        self.clients_dir = Path(clients_dir).resolve()
        self.default_brand = default_brand
        self.host = host
        self.port = port
        self.tick_sec = max(5, int(tick_sec))
        self.backup_interval_sec = max(60, int(backup_interval_sec))
        self.r2_config = r2_config if r2_config is not None else r2_sync.SnapshotConfig.from_env()
        self._stop = threading.Event()
        self._httpd = None
        self._thread: threading.Thread | None = None
        self._last_backup_ts = 0.0

    def _pick_initial_brand(self) -> Path:
        if self.default_brand:
            cand = self.clients_dir / self.default_brand
            if cand.is_dir():
                return cand
        active = discover_active_brands(self.clients_dir)
        if active:
            return active[0]
        fallback = discover_active_brands(self.clients_dir, include_demo=True)
        if fallback:
            return fallback[0]
        raise FileNotFoundError(f"no brand workspace found under {self.clients_dir}")

    def _supervisor_loop(self) -> None:
        while not self._stop.is_set():
            try:
                brands = discover_active_brands(self.clients_dir)
                ticks: dict[str, dict[str, object]] = {}
                for b in brands:
                    if self._stop.is_set():
                        break
                    ticks[b.name] = {"tick": asdict(run_alwayson_tick(b))}
                now_ts = time.monotonic()
                backups: dict[str, dict[str, object]] = {}
                if self.r2_config is not None and (now_ts - self._last_backup_ts) >= self.backup_interval_sec:
                    backups = backup_all_brands(self.clients_dir, self.r2_config)
                    self._last_backup_ts = now_ts
                with _STATE_LOCK:
                    _RUNTIME_STATE["last_supervisor_pass"] = _utc_now()
                    if ticks:
                        cur = dict(_RUNTIME_STATE.get("brands") or {}) if isinstance(_RUNTIME_STATE.get("brands"), dict) else {}
                        cur.update(ticks)
                        _RUNTIME_STATE["brands"] = cur
                    if backups:
                        _RUNTIME_STATE["backups"] = backups
            except Exception:
                traceback.print_exc()
            self._stop.wait(self.tick_sec)

    def start(self) -> None:
        """Bootstrap from R2, start Console HTTP server, and launch the 24/7 supervisor thread."""
        from core.console.serve import make_server

        with _STATE_LOCK:
            _RUNTIME_STATE["mode"] = "cloud"
            _RUNTIME_STATE["started_at"] = _utc_now()

        if self.r2_config is not None:
            restored = bootstrap_brands(self.clients_dir, self.r2_config)
            if restored:
                print(
                    "  cloud bootstrap: "
                    + ", ".join(f"{k}={v.status}" for k, v in restored.items())
                )

        hydrated = hydrate_ephemeral_secrets(self.clients_dir)
        if hydrated:
            print("  cloud secrets hydrated: " + ", ".join(hydrated))

        initial = self._pick_initial_brand()
        self._httpd = make_server(initial, port=self.port, host=self.host)
        self._thread = threading.Thread(target=self._supervisor_loop, name="cloud-alwayson-supervisor", daemon=True)
        self._thread.start()
        print(f"  cloud supervisor: http://{self.host}:{self.port} (initial={initial.name}, tick={self.tick_sec}s)")

    def stop(self, *, flush_backup: bool = True) -> None:
        """Stop supervisor and HTTP server, optionally flushing R2 snapshots before exit."""
        self._stop.set()
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        if flush_backup and self.r2_config is not None:
            backup_all_brands(self.clients_dir, self.r2_config)

    def serve_forever(self) -> None:
        """Run until SIGTERM or SIGINT, flushing R2 snapshots cleanly before container sleep."""
        self.start()
        assert self._httpd is not None

        def _handle_signal(_signum: int, _frame: object) -> None:
            threading.Thread(target=self.stop, kwargs={"flush_backup": True}, daemon=True).start()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, _handle_signal)
            except (ValueError, OSError):
                pass
        try:
            self._httpd.serve_forever(poll_interval=0.5)
        finally:
            self.stop(flush_backup=True)
