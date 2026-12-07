"""End-to-end and unit tests for the optional 24/7 D2C OS cloud runtime (core/cloud)."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import duckdb
import pytest

from core.cloud import r2_sync, runtime
from core.console import access, router
from core.desktop import app as desktop_app


def _seed_brand(clients_dir: Path, name: str, *, demo: bool = False) -> Path:
    root = clients_dir / name
    root.mkdir(parents=True, exist_ok=True)
    ws = f"brand_id: {name}\ndisplay_name: {name}\ndemo: {'true' if demo else 'false'}\n"
    (root / "workspace.yaml").write_text(ws, encoding="utf-8")
    (root / "connections.yaml").write_text("meta:\n  route: mcp\nstore:\n  route: csv_drop\n", encoding="utf-8")
    (root / "inputs").mkdir(exist_ok=True)
    (root / "inputs" / "notes.txt").write_text("seed-input", encoding="utf-8")
    (root / "memory").mkdir(exist_ok=True)
    (root / "memory" / "facts.md").write_text("# Facts\n- Seeded fact\n", encoding="utf-8")
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    try:
        con.execute("CREATE TABLE IF NOT EXISTS meta_daily_insights (date DATE, spend DOUBLE)")
        con.execute("INSERT INTO meta_daily_insights VALUES ('2026-12-06', 1234.50)")
    finally:
        con.close()
    return root


def _file_cfg(tmp_path: Path, bucket: str = "test-r2-bucket") -> r2_sync.SnapshotConfig:
    store_root = (tmp_path / "r2_store").resolve()
    store_root.mkdir(parents=True, exist_ok=True)
    return r2_sync.SnapshotConfig(endpoint_url=store_root.as_uri(), bucket=bucket, prefix="d2c-os")


def test_s3_sigv4_signature_deterministic() -> None:
    fixed = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    payload_sha = hashlib.sha256(b"hello-r2").hexdigest()
    hdrs = r2_sync.sign_s3_headers(
        "PUT",
        "https://acct123.r2.cloudflarestorage.com/d2c-os-warehouse/d2c-os/brands/b1/snapshot.tar.gz",
        payload_sha256=payload_sha,
        access_key_id="AKIA_TEST",
        secret_access_key="SECRET_TEST",
        region="auto",
        now=fixed,
        content_type="application/gzip",
    )
    assert hdrs["x-amz-date"] == "20261207T120000Z"
    assert hdrs["x-amz-content-sha256"] == payload_sha
    assert hdrs["content-type"] == "application/gzip"
    assert hdrs["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIA_TEST/20261207/auto/s3/aws4_request,")
    assert "Signature=" in hdrs["Authorization"]


def test_r2_snapshot_push_pull_roundtrip_and_secret_exclusion(tmp_path: Path) -> None:
    clients = tmp_path / "clients"
    brand = _seed_brand(clients, "alpha-brand")
    # Sensitive and lock files that must NEVER be uploaded or restored
    (brand / ".env").write_text("META_ACCESS_TOKEN=super-secret-value\n", encoding="utf-8")
    (brand / ".people_salt").write_text("salt-value", encoding="utf-8")
    (brand / ".console_sessions.json").write_text('{"s":"tok"}', encoding="utf-8")
    (brand / "alwayson.lock").write_text("lock", encoding="utf-8")

    cfg = _file_cfg(tmp_path)
    first = r2_sync.checkpoint_and_push(brand, cfg)
    assert first.ok and first.status == "uploaded"
    assert first.sha256 and first.files_packed >= 4

    # Second push with no changes skips re-upload via SHA-256 marker
    second = r2_sync.checkpoint_and_push(brand, cfg)
    assert second.ok and second.status == "skipped"
    assert second.sha256 == first.sha256

    # Simulate ephemeral container cold start into an empty brand directory
    restored_brand = tmp_path / "cold_boot_clients" / "alpha-brand"
    res = r2_sync.pull(restored_brand, cfg)
    assert res.ok and res.status == "restored"
    assert res.sha256 == first.sha256
    assert (restored_brand / "warehouse.duckdb").exists()
    assert (restored_brand / "memory" / "facts.md").read_text(encoding="utf-8").startswith("# Facts")

    # Verify DuckDB rows survived intact
    con = duckdb.connect(str(restored_brand / "warehouse.duckdb"), read_only=True)
    try:
        rows = con.execute("SELECT CAST(date AS VARCHAR), spend FROM meta_daily_insights").fetchall()
    finally:
        con.close()
    assert rows == [("2026-12-06", 1234.5)]

    # Verify NO secret or lock files ever entered the snapshot
    for forbidden in (".env", ".people_salt", ".console_sessions.json", "alwayson.lock"):
        assert not (restored_brand / forbidden).exists()

    # Subsequent pull is a no-op when SHA matches and warehouse exists
    noop = r2_sync.pull(restored_brand, cfg)
    assert noop.ok and noop.status == "up_to_date"

    # Tampering with stored snapshot bytes must fail SHA-256 verification
    snap_key = f"{cfg.prefix}/brands/alpha-brand/snapshot.tar.gz"
    r2_sync.put_bytes(cfg, snap_key, b"corrupted-bytes")
    bad = r2_sync.pull(tmp_path / "tampered" / "alpha-brand", cfg, force=True)
    assert not bad.ok and bad.status == "error"
    assert bad.error and "sha256 mismatch" in bad.error


def test_unpack_rejects_path_traversal(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = b"pwned"
        info = tarfile.TarInfo(name="../escape.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    with pytest.raises(ValueError, match="unsafe snapshot entry"):
        r2_sync.unpack_brand_snapshot(tmp_path / "brand", buf.getvalue())


def test_cloud_supervisor_end_to_end_http_cron_and_cold_boot_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clients = tmp_path / "clients"
    _seed_brand(clients, "live-brand", demo=False)
    _seed_brand(clients, "demo-brand", demo=True)
    cfg = _file_cfg(tmp_path)

    monkeypatch.setenv("AIB_CRON_SECRET", "test-cron-secret-xyz")
    monkeypatch.setenv("AIB_R2_BUCKET", cfg.bucket)
    monkeypatch.setenv("AIB_R2_ENDPOINT", cfg.endpoint_url)
    monkeypatch.setenv("AIB_R2_PREFIX", cfg.prefix)
    monkeypatch.setenv("ECOMOS_AI_OFF", "1")

    sup = runtime.CloudSupervisor(
        clients,
        default_brand="live-brand",
        host="127.0.0.1",
        port=0,
        tick_sec=60,
        r2_config=cfg,
    )
    sup.start()
    assert sup._httpd is not None
    port = sup._httpd.server_address[1]
    srv_thread = Thread(target=sup._httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    srv_thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/healthz", timeout=5) as r:
            assert r.status == 200

        with urllib.request.urlopen(f"{base}/api/cloud/status", timeout=5) as r:
            status = json.loads(r.read().decode("utf-8"))
        assert status["mode"] == "cloud"
        assert status["active_brands"] == ["live-brand"]
        assert "demo-brand" not in status["active_brands"]
        assert status["r2_configured"] is True
        assert status["cron_secret_configured"] is True

        # Fail-closed cron check: wrong secret -> 403
        bad_req = urllib.request.Request(
            f"{base}/api/cloud/cron",
            data=json.dumps({"mode": "tick"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Cloud-Cron-Secret": "wrong"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(bad_req, timeout=5)
        assert exc_info.value.code == 403

        # Valid cron secret -> ticks active brand and pushes R2 snapshot
        ok_req = urllib.request.Request(
            f"{base}/api/cloud/cron",
            data=json.dumps({"mode": "tick"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Cloud-Cron-Secret": "test-cron-secret-xyz"},
            method="POST",
        )
        with urllib.request.urlopen(ok_req, timeout=15) as r:
            assert r.status == 200
            cron_body = json.loads(r.read().decode("utf-8"))
        assert cron_body["ok"] is True
        assert "live-brand" in cron_body["brands"]
        assert "demo-brand" not in cron_body["brands"]
        assert cron_body["backups"]["live-brand"]["ok"] is True
        assert cron_body["backups"]["live-brand"]["status"] in ("uploaded", "skipped")
    finally:
        sup.stop(flush_backup=True)
        srv_thread.join(timeout=3)

    # Cold-boot bootstrap into a brand-new empty clients directory restores live-brand intact
    fresh_clients = tmp_path / "fresh_container_clients"
    restored = runtime.bootstrap_brands(fresh_clients, cfg, brand_ids=["live-brand"])
    assert restored["live-brand"].ok is True
    assert restored["live-brand"].status == "restored"
    assert (fresh_clients / "live-brand" / "warehouse.duckdb").exists()
    assert (fresh_clients / "live-brand" / "alwayson.db").exists()


def test_cloud_doctor_reports_routes_and_auth(tmp_path: Path) -> None:
    clients = tmp_path / "clients"
    brand = _seed_brand(clients, "shop-one")
    before = runtime.doctor(clients)
    assert before["fits_r2_free_tier_10gb"] is True
    assert len(before["brands"]) == 1
    assert before["brands"][0]["cloud_ready"] is False
    assert len(before["brands"][0]["issues"]) >= 2

    # Upgrade to direct read-only Meta API + owner personal link -> cloud_ready becomes True
    (brand / "connections.yaml").write_text("meta:\n  route: api\nstore:\n  route: csv_drop\n", encoding="utf-8")
    (brand / ".env").write_text("META_ACCESS_TOKEN=read-only-token\n", encoding="utf-8")
    access.manage(brand, "add", {"email": "owner@example.com", "role": "owner"}, "owner", 8767, "127.0.0.1")

    after = runtime.doctor(clients)
    assert after["brands"][0]["cloud_ready"] is True
    assert after["brands"][0]["issues"] == []


def test_desktop_remote_server_mode_and_rbac() -> None:
    assert router.verify_rbac_completeness() == []
    assert "cloud/backup" in access.POST_ROLES

    with pytest.raises(ValueError, match="http:// or https://"):
        desktop_app.RemoteServer("ftp://example.com", desktop_app.Timing(None))

    class _HealthHandler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            self.send_response(200 if self.path == "/healthz" else 404)
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

    srv = HTTPServer(("127.0.0.1", 0), _HealthHandler)
    th = Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        remote = desktop_app.RemoteServer(url + "/", desktop_app.Timing(None))
        assert remote.url == url
        remote.start(None)
        assert remote.ready.wait(5.0)
        assert remote.error is None
        assert remote.httpd is not None
        remote.stop()
        assert remote.httpd is None
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)


def test_connections_cloud_toggle_save_and_r2_sync(tmp_path: Path) -> None:
    from core.connect import connections
    from core.console import control_plane_routes as cpr

    clients = tmp_path / "clients"
    brand = _seed_brand(clients, "brand-cloud-ui")
    r2_dir = (tmp_path / "r2_connections_store").resolve()
    r2_dir.mkdir(parents=True, exist_ok=True)

    # Default mode is strictly local
    initial = cpr.get_cloud_connection(brand, {}, {"by": "owner"})
    assert initial["config"]["mode"] == "local"
    assert initial["config"]["provider"] == "cloudflare"
    assert len(initial["providers"]) == 3
    assert len(initial["steps"]) == 5

    # Turn on 24/7 Cloud via Connections API, saving non-secret config to connections.yaml and secrets to .env
    saved = cpr.save_cloud_connection(
        brand,
        {
            "mode": "cloud",
            "provider": "cloudflare",
            "url": "https://os.example.com/",
            "account_id": "acct-demo-123",
            "r2_bucket": "brand-r2-bucket",
            "r2_prefix": "d2c-os",
            "r2_endpoint": r2_dir.as_uri(),
            "schedule": "every_3h",
            "auto_backup": True,
            "secrets": {
                "AIB_R2_ACCESS_KEY_ID": "test-r2-key",
                "AIB_R2_SECRET_ACCESS_KEY": "test-r2-secret",
                "AIB_CRON_SECRET": "test-cron-secret",
            },
        },
        {"by": "owner"},
    )
    assert saved["ok"] is True
    assert set(saved["saved_secrets"]) == {"AIB_CRON_SECRET", "AIB_R2_ACCESS_KEY_ID", "AIB_R2_SECRET_ACCESS_KEY"}
    assert connections.cloud_config(brand)["mode"] == "cloud"
    assert connections.cloud_config(brand)["url"] == "https://os.example.com"
    # Verify secrets NEVER landed in connections.yaml
    conn_raw = (brand / "connections.yaml").read_text(encoding="utf-8")
    assert "test-r2-secret" not in conn_raw
    assert "test-cron-secret" not in conn_raw

    # Brand-aware SnapshotConfig picks up connections.yaml + .env automatically
    bcfg = r2_sync.SnapshotConfig.from_brand(brand)
    assert bcfg is not None and bcfg.bucket == "brand-r2-bucket"

    # Trigger 1-click warehouse push from Connections UI endpoint
    pushed = cpr.sync_cloud_warehouse(brand, {"direction": "push", "force": True}, {"by": "owner"})
    assert pushed["ok"] is True
    assert pushed["result"]["status"] == "uploaded"

    # Switching back to local persists cleanly
    back = cpr.save_cloud_connection(brand, {"mode": "local"}, {"by": "owner"})
    assert back["ok"] is True
    assert connections.cloud_config(brand)["mode"] == "local"


def test_hydrate_ephemeral_secrets_and_password_hash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from core.connect import connections

    clients = tmp_path / "clients"
    brand = _seed_brand(clients, "hydra-brand")

    # Seed a password hash in a temp brand, copy the hash JSON, and hydrate it on cold boot
    src = _seed_brand(tmp_path / "src_clients", "hydra-brand")
    access.set_password(src, "super-secret-passphrase", role="owner")
    pw_payload = json.loads((src / access.PW_FILE).read_text(encoding="utf-8"))

    monkeypatch.setenv("AIB_BRAND_SECRETS_JSON", json.dumps({"hydra-brand": {"SHOPIFY_ACCESS_TOKEN": "shpat_demo_123"}}))
    monkeypatch.setenv("AIB_CONSOLE_PASSWORD_JSON", json.dumps({"hydra-brand": pw_payload}))

    hydrated = runtime.hydrate_ephemeral_secrets(clients)
    assert hydrated == ["hydra-brand"]
    assert connections.env(brand).get("SHOPIFY_ACCESS_TOKEN") == "shpat_demo_123"
    assert access.check_password(brand, "super-secret-passphrase") == "owner"

    # Verify hydrated secrets are STILL excluded from R2 snapshots
    cfg = _file_cfg(tmp_path)
    snap = r2_sync.checkpoint_and_push(brand, cfg, force=True)
    assert snap.ok and snap.status == "uploaded"
    restored = tmp_path / "restored_clients" / "hydra-brand"
    res = r2_sync.pull(restored, cfg)
    assert res.ok and res.status == "restored"
    assert not (restored / ".env").exists()
    assert not (restored / access.PW_FILE).exists()


