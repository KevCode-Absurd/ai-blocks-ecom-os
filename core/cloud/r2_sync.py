"""Zero-egress Cloudflare R2 / S3-compatible warehouse and brand-state snapshot sync.

Why local NVMe DuckDB + R2 snapshots instead of a remote SQL warehouse:
- Analytical SQL queries run in 1-5 ms directly against local NVMe ``warehouse.duckdb``.
- Cloudflare R2 provides 10 GB free storage and $0 egress forever, holding compressed
  brand snapshots across ephemeral Cloudflare Container restarts or multi-device syncs.
- Pure stdlib + ``httpx`` AWS Signature Version 4 signing (zero ``boto3`` bloat).
- Supports ``file:///path`` endpoints for offline / CI end-to-end verification.
"""

from __future__ import annotations

import gzip
import hashlib
import hmac
import io
import json
import os
import shutil
import tarfile
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, quote, urlparse

import httpx

from core.memory.warehouse import open_db

# Relative paths inside a brand workspace included in snapshots.
SNAPSHOT_INCLUDE: tuple[str, ...] = (
    "warehouse.duckdb",
    "alwayson.db",
    "workspace.yaml",
    "connections.yaml",
    "mcp_servers.yaml",
    "people.yaml",
    "tuning.yaml",
    "notifications.yaml",
    "inputs",
    "memory",
    "outputs/sync",
    "outputs/alwayson",
    "outputs/act",
    "outputs/console/scheduled_actions.json",
    "outputs/console/reminders.jsonl",
)

# Secret files, lock files, and ephemeral WAL/temp artifacts that must NEVER leave the host.
EXCLUDED_BASENAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".mcp_oauth",
        ".people_salt",
        ".console_sessions.json",
        ".console_password.json",
        ".pull.lock",
        "alwayson.lock",
        ".r2_snapshot_sha256",
    }
)
EXCLUDED_SUFFIXES: tuple[str, ...] = (".wal", ".tmp", ".lock", ".bak")
MARKER_FILE = ".r2_snapshot_sha256"


@dataclass(frozen=True)
class SnapshotConfig:
    """Configuration for Cloudflare R2, S3-compatible object storage, or local ``file://`` store."""

    endpoint_url: str
    bucket: str
    access_key_id: str = ""
    secret_access_key: str = ""
    region: str = "auto"
    prefix: str = "d2c-os"
    timeout_sec: float = 600.0

    @property
    def is_local(self) -> bool:
        return self.endpoint_url.startswith("file://")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> SnapshotConfig | None:
        src = env if env is not None else dict(os.environ)
        bucket = (src.get("AIB_R2_BUCKET") or src.get("R2_BUCKET") or "").strip()
        if not bucket:
            return None
        endpoint = (src.get("AIB_R2_ENDPOINT") or src.get("R2_ENDPOINT") or "").strip()
        if not endpoint:
            acct = (src.get("CLOUDFLARE_ACCOUNT_ID") or src.get("R2_ACCOUNT_ID") or "").strip()
            if acct:
                endpoint = f"https://{acct}.r2.cloudflarestorage.com"
        if not endpoint:
            return None
        return cls(
            endpoint_url=endpoint.rstrip("/"),
            bucket=bucket,
            access_key_id=(src.get("AIB_R2_ACCESS_KEY_ID") or src.get("R2_ACCESS_KEY_ID") or "").strip(),
            secret_access_key=(src.get("AIB_R2_SECRET_ACCESS_KEY") or src.get("R2_SECRET_ACCESS_KEY") or "").strip(),
            region=(src.get("AIB_R2_REGION") or "auto").strip() or "auto",
            prefix=(src.get("AIB_R2_PREFIX") or "d2c-os").strip().strip("/") or "d2c-os",
        )

    @classmethod
    def from_brand(cls, brand_root: Path, env: dict[str, str] | None = None) -> SnapshotConfig | None:
        """Build R2/S3 config from ``connections.yaml`` (cloud section) + ``<brand>/.env``, falling back to process env."""
        from core.connect import connections

        root = Path(brand_root).resolve()
        merged: dict[str, str] = dict(os.environ)
        if env is not None:
            merged.update(env)
        brand_env = connections.env(root)
        merged.update(brand_env)
        try:
            cloud = connections.cloud_config(root)
        except Exception:
            cloud = {}
        if cloud.get("r2_bucket") and not merged.get("AIB_R2_BUCKET"):
            merged["AIB_R2_BUCKET"] = str(cloud["r2_bucket"])
        if cloud.get("r2_prefix") and not merged.get("AIB_R2_PREFIX"):
            merged["AIB_R2_PREFIX"] = str(cloud["r2_prefix"])
        if cloud.get("r2_endpoint") and not merged.get("AIB_R2_ENDPOINT"):
            merged["AIB_R2_ENDPOINT"] = str(cloud["r2_endpoint"])
        if cloud.get("account_id") and not merged.get("CLOUDFLARE_ACCOUNT_ID"):
            merged["CLOUDFLARE_ACCOUNT_ID"] = str(cloud["account_id"])
        return cls.from_env(merged)


@dataclass(frozen=True)
class SnapshotResult:
    ok: bool
    brand: str
    status: Literal["uploaded", "skipped", "error"]
    sha256: str = ""
    bytes_written: int = 0
    files_packed: int = 0
    key: str = ""
    error: str | None = None


@dataclass(frozen=True)
class RestoreResult:
    ok: bool
    brand: str
    status: Literal["restored", "up_to_date", "not_found", "error"]
    sha256: str = ""
    files_extracted: int = 0
    error: str | None = None


# ---------------------------------------------------------------------------
# AWS Signature Version 4 (Cloudflare R2 / S3 REST)
# ---------------------------------------------------------------------------


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def sign_s3_headers(
    method: str,
    url: str,
    *,
    payload_sha256: str,
    access_key_id: str,
    secret_access_key: str,
    region: str = "auto",
    service: str = "s3",
    now: datetime | None = None,
    content_type: str | None = None,
) -> dict[str, str]:
    """Compute AWS Signature Version 4 headers for an S3 / Cloudflare R2 REST request."""
    ts = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    amz_date = ts.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = ts.strftime("%Y%m%d")

    parsed = urlparse(url)
    host = parsed.netloc
    canonical_uri = quote(parsed.path or "/", safe="/-_.~")
    if parsed.query:
        q_pairs = parse_qsl(parsed.query, keep_blank_values=True)
        q_pairs.sort(key=lambda kv: (kv[0], kv[1]))
        canonical_query = "&".join(
            f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in q_pairs
        )
    else:
        canonical_query = ""

    hdrs: dict[str, str] = {
        "host": host,
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": amz_date,
    }
    if content_type:
        hdrs["content-type"] = content_type

    signed_keys = sorted(hdrs)
    canonical_headers = "".join(f"{k}:{hdrs[k]}\n" for k in signed_keys)
    signed_headers = ";".join(signed_keys)
    canonical_request = "\n".join(
        [method.upper(), canonical_uri, canonical_query, canonical_headers, signed_headers, payload_sha256]
    )
    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    k_date = _hmac_sha256(("AWS4" + secret_access_key).encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    k_signing = _hmac_sha256(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    out = {
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": amz_date,
        "Authorization": (
            f"AWS4-HMAC-SHA256 Credential={access_key_id}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        ),
    }
    if content_type:
        out["content-type"] = content_type
    return out


# ---------------------------------------------------------------------------
# Storage backend helpers (R2 HTTPS or file:// local store)
# ---------------------------------------------------------------------------


def _local_object_path(cfg: SnapshotConfig, key: str) -> Path:
    parsed = urlparse(cfg.endpoint_url)
    base_str = parsed.path
    # Handle Windows file:///C:/... URIs cleanly
    if os.name == "nt" and len(base_str) >= 3 and base_str[0] == "/" and base_str[2] == ":":
        base_str = base_str[1:]
    base = Path(base_str).resolve() / cfg.bucket
    target = (base / key).resolve()
    if base not in target.parents and target != base:
        raise ValueError(f"invalid object key outside bucket root: {key!r}")
    return target


def _object_url(cfg: SnapshotConfig, key: str) -> str:
    clean_key = key.lstrip("/")
    return f"{cfg.endpoint_url}/{cfg.bucket}/{clean_key}"


MULTIPART_THRESHOLD_BYTES = 50 * 1024 * 1024
MULTIPART_PART_BYTES = 32 * 1024 * 1024


def _put_bytes_multipart(
    cfg: SnapshotConfig,
    url: str,
    data: bytes,
    *,
    content_type: str,
    part_size: int = MULTIPART_PART_BYTES,
) -> None:
    """Upload large payloads to R2 / S3 using standard S3 Multipart Upload with per-part retries."""
    empty_sha = hashlib.sha256(b"").hexdigest()
    init_url = f"{url}?uploads="
    init_hdrs = sign_s3_headers(
        "POST",
        init_url,
        payload_sha256=empty_sha,
        access_key_id=cfg.access_key_id,
        secret_access_key=cfg.secret_access_key,
        region=cfg.region,
        content_type=content_type,
    )
    with httpx.Client(timeout=cfg.timeout_sec) as client:
        init_resp = client.post(init_url, content=b"", headers=init_hdrs)
        init_resp.raise_for_status()
        root = ET.fromstring(init_resp.text)
        upload_id = ""
        for elem in root.iter():
            if elem.tag.endswith("UploadId") and elem.text:
                upload_id = elem.text.strip()
                break
        if not upload_id:
            raise RuntimeError("S3 multipart init response missing UploadId")

        enc_uid = quote(upload_id, safe="-_.~")
        etags: list[tuple[int, str]] = []
        try:
            total = len(data)
            part_num = 1
            offset = 0
            while offset < total:
                chunk = data[offset : offset + part_size]
                chunk_sha = hashlib.sha256(chunk).hexdigest()
                part_url = f"{url}?partNumber={part_num}&uploadId={enc_uid}"
                last_exc: Exception | None = None
                for _attempt in range(3):
                    try:
                        p_hdrs = sign_s3_headers(
                            "PUT",
                            part_url,
                            payload_sha256=chunk_sha,
                            access_key_id=cfg.access_key_id,
                            secret_access_key=cfg.secret_access_key,
                            region=cfg.region,
                        )
                        p_resp = client.put(part_url, content=chunk, headers=p_hdrs)
                        p_resp.raise_for_status()
                        etag = (p_resp.headers.get("etag") or p_resp.headers.get("ETag") or "").strip()
                        if not etag:
                            raise RuntimeError(f"missing ETag for part {part_num}")
                        etags.append((part_num, etag))
                        last_exc = None
                        break
                    except Exception as exc:
                        last_exc = exc
                if last_exc is not None:
                    raise last_exc
                offset += part_size
                part_num += 1

            parts_xml = "".join(
                f"<Part><PartNumber>{n}</PartNumber><ETag>{et}</ETag></Part>" for n, et in etags
            )
            complete_body = f"<CompleteMultipartUpload>{parts_xml}</CompleteMultipartUpload>".encode("utf-8")
            complete_url = f"{url}?uploadId={enc_uid}"
            c_hdrs = sign_s3_headers(
                "POST",
                complete_url,
                payload_sha256=hashlib.sha256(complete_body).hexdigest(),
                access_key_id=cfg.access_key_id,
                secret_access_key=cfg.secret_access_key,
                region=cfg.region,
                content_type="application/xml",
            )
            c_resp = client.post(complete_url, content=complete_body, headers=c_hdrs)
            c_resp.raise_for_status()
        except Exception:
            try:
                abort_url = f"{url}?uploadId={enc_uid}"
                a_hdrs = sign_s3_headers(
                    "DELETE",
                    abort_url,
                    payload_sha256=empty_sha,
                    access_key_id=cfg.access_key_id,
                    secret_access_key=cfg.secret_access_key,
                    region=cfg.region,
                )
                client.delete(abort_url, headers=a_hdrs)
            except Exception:
                pass
            raise


def put_bytes(cfg: SnapshotConfig, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> None:
    if cfg.is_local:
        dest = _local_object_path(cfg, key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(dest)
        return

    if not cfg.access_key_id or not cfg.secret_access_key:
        raise ValueError("R2 credentials (AIB_R2_ACCESS_KEY_ID and AIB_R2_SECRET_ACCESS_KEY) are required")
    url = _object_url(cfg, key)
    if len(data) >= MULTIPART_THRESHOLD_BYTES:
        _put_bytes_multipart(cfg, url, data, content_type=content_type)
        return
    digest = hashlib.sha256(data).hexdigest()
    headers = sign_s3_headers(
        "PUT",
        url,
        payload_sha256=digest,
        access_key_id=cfg.access_key_id,
        secret_access_key=cfg.secret_access_key,
        region=cfg.region,
        content_type=content_type,
    )
    with httpx.Client(timeout=cfg.timeout_sec) as client:
        resp = client.put(url, content=data, headers=headers)
        resp.raise_for_status()


def get_bytes(cfg: SnapshotConfig, key: str) -> bytes | None:
    if cfg.is_local:
        src = _local_object_path(cfg, key)
        return src.read_bytes() if src.exists() else None

    if not cfg.access_key_id or not cfg.secret_access_key:
        raise ValueError("R2 credentials (AIB_R2_ACCESS_KEY_ID and AIB_R2_SECRET_ACCESS_KEY) are required")
    url = _object_url(cfg, key)
    empty_sha = hashlib.sha256(b"").hexdigest()
    headers = sign_s3_headers(
        "GET",
        url,
        payload_sha256=empty_sha,
        access_key_id=cfg.access_key_id,
        secret_access_key=cfg.secret_access_key,
        region=cfg.region,
    )
    with httpx.Client(timeout=cfg.timeout_sec) as client:
        resp = client.get(url, headers=headers)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.content


# ---------------------------------------------------------------------------
# Brand snapshot pack / unpack
# ---------------------------------------------------------------------------


def _is_excluded(rel_path: Path) -> bool:
    for part in rel_path.parts:
        low = part.lower()
        if low in EXCLUDED_BASENAMES or low.startswith(".env"):
            return True
    name_low = rel_path.name.lower()
    return name_low.endswith(EXCLUDED_SUFFIXES)


def _checkpoint_warehouse(brand_root: Path) -> None:
    db = brand_root / "warehouse.duckdb"
    if db.exists():
        try:
            con = open_db(str(db), read_only=False)
            try:
                con.execute("CHECKPOINT")
            finally:
                con.close()
        except Exception:
            # Another reader/writer may hold the lock briefly; proceed with existing file state.
            pass
    ao_db = brand_root / "alwayson.db"
    if ao_db.exists():
        import sqlite3

        try:
            scon = sqlite3.connect(str(ao_db), timeout=2.0)
            try:
                scon.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                scon.close()
        except Exception:
            pass


def pack_brand_snapshot(brand_root: Path) -> tuple[bytes, int]:
    """Create a deterministic gzipped tar snapshot of one brand workspace (excluding secrets/locks)."""
    root = Path(brand_root).resolve()
    _checkpoint_warehouse(root)
    files: list[Path] = []
    for rel in SNAPSHOT_INCLUDE:
        candidate = root / rel
        if not candidate.exists():
            continue
        if candidate.is_file():
            rp = candidate.relative_to(root)
            if not _is_excluded(rp):
                files.append(rp)
        elif candidate.is_dir():
            for child in sorted(candidate.rglob("*")):
                if child.is_file():
                    rp = child.relative_to(root)
                    if not _is_excluded(rp):
                        files.append(rp)

    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, compresslevel=5, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tf:
            for rp in sorted(set(files)):
                full = root / rp
                info = tf.gettarinfo(str(full), arcname=rp.as_posix())
                if not info.isfile():
                    continue
                info.mtime = 0
                with full.open("rb") as fh:
                    tf.addfile(info, fh)
    return buf.getvalue(), len(set(files))


def unpack_brand_snapshot(brand_root: Path, archive_bytes: bytes) -> int:
    """Safely extract a verified brand snapshot into ``brand_root`` without path traversal."""
    root = Path(brand_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    extracted = 0
    with tempfile.TemporaryDirectory(prefix="aib-r2-restore-") as td:
        stage = Path(td)
        with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tf:
            members = tf.getmembers()
            for m in members:
                if not m.isfile():
                    continue
                rel = Path(m.name)
                if rel.is_absolute() or ".." in rel.parts or _is_excluded(rel):
                    raise ValueError(f"unsafe snapshot entry rejected: {m.name!r}")
                dest_stage = (stage / rel).resolve()
                if stage.resolve() not in dest_stage.parents:
                    raise ValueError(f"snapshot path escapes staging root: {m.name!r}")
                dest_stage.parent.mkdir(parents=True, exist_ok=True)
                src_fh = tf.extractfile(m)
                if src_fh is None:
                    continue
                dest_stage.write_bytes(src_fh.read())
                extracted += 1

        # Move staged files into brand_root atomically per file
        for staged_file in sorted(stage.rglob("*")):
            if not staged_file.is_file():
                continue
            rel = staged_file.relative_to(stage)
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".restore.tmp")
            shutil.copy2(staged_file, tmp)
            tmp.replace(target)
    return extracted


def _brand_keys(cfg: SnapshotConfig, brand_id: str) -> tuple[str, str]:
    base = f"{cfg.prefix}/brands/{brand_id}"
    return f"{base}/snapshot.tar.gz", f"{base}/manifest.json"


def checkpoint_and_push(brand_root: Path, cfg: SnapshotConfig, *, force: bool = False) -> SnapshotResult:
    """Checkpoint DuckDB, pack the brand state (without secrets), and push to R2/S3."""
    root = Path(brand_root).resolve()
    brand_id = root.name
    snap_key, manifest_key = _brand_keys(cfg, brand_id)
    try:
        payload, n_files = pack_brand_snapshot(root)
        digest = hashlib.sha256(payload).hexdigest()
        marker = root / MARKER_FILE
        if not force and marker.exists() and marker.read_text(encoding="utf-8").strip() == digest:
            return SnapshotResult(
                ok=True,
                brand=brand_id,
                status="skipped",
                sha256=digest,
                bytes_written=len(payload),
                files_packed=n_files,
                key=snap_key,
            )
        put_bytes(cfg, snap_key, payload, content_type="application/gzip")
        manifest = {
            "brand": brand_id,
            "sha256": digest,
            "bytes": len(payload),
            "files": n_files,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "snapshot_key": snap_key,
        }
        put_bytes(
            cfg,
            manifest_key,
            json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"),
            content_type="application/json",
        )
        marker.write_text(digest, encoding="utf-8")
        return SnapshotResult(
            ok=True,
            brand=brand_id,
            status="uploaded",
            sha256=digest,
            bytes_written=len(payload),
            files_packed=n_files,
            key=snap_key,
        )
    except Exception as exc:
        return SnapshotResult(
            ok=False,
            brand=brand_id,
            status="error",
            key=snap_key,
            error=f"{type(exc).__name__}: {str(exc)[:240]}",
        )


def pull(brand_root: Path, cfg: SnapshotConfig, *, force: bool = False) -> RestoreResult:
    """Restore a brand snapshot from R2/S3 if missing locally or newer in cloud storage."""
    root = Path(brand_root).resolve()
    brand_id = root.name
    snap_key, manifest_key = _brand_keys(cfg, brand_id)
    try:
        raw_manifest = get_bytes(cfg, manifest_key)
        if raw_manifest is None:
            return RestoreResult(ok=True, brand=brand_id, status="not_found")
        manifest = json.loads(raw_manifest.decode("utf-8"))
        remote_sha = str(manifest.get("sha256") or "")
        marker = root / MARKER_FILE
        warehouse = root / "warehouse.duckdb"
        if not force and warehouse.exists() and marker.exists() and marker.read_text(encoding="utf-8").strip() == remote_sha:
            return RestoreResult(ok=True, brand=brand_id, status="up_to_date", sha256=remote_sha)

        archive = get_bytes(cfg, snap_key)
        if archive is None:
            return RestoreResult(ok=False, brand=brand_id, status="error", error="manifest exists but snapshot archive missing")
        actual_sha = hashlib.sha256(archive).hexdigest()
        if remote_sha and not hmac.compare_digest(actual_sha, remote_sha):
            return RestoreResult(
                ok=False,
                brand=brand_id,
                status="error",
                error=f"snapshot sha256 mismatch: expected {remote_sha[:12]}, got {actual_sha[:12]}",
            )
        count = unpack_brand_snapshot(root, archive)
        marker.write_text(actual_sha, encoding="utf-8")
        return RestoreResult(ok=True, brand=brand_id, status="restored", sha256=actual_sha, files_extracted=count)
    except Exception as exc:
        return RestoreResult(
            ok=False,
            brand=brand_id,
            status="error",
            error=f"{type(exc).__name__}: {str(exc)[:240]}",
        )


# ---------------------------------------------------------------------------
# AES-256-GCM Encrypted OAuth Token Vault (survives ephemeral container restarts)
# ---------------------------------------------------------------------------

_VAULT_AAD = b"aib-mcp-oauth-vault-v1"
_VAULT_KEY_ENV = "AIB_VAULT_KEY"


def vault_key_from_env(env: dict[str, str] | None = None) -> bytes | None:
    """Derive a 32-byte AES-256 key from `AIB_VAULT_KEY` (returns None if unset or too short)."""
    src = env if env is not None else os.environ
    raw = str(src.get(_VAULT_KEY_ENV) or "").strip()
    if len(raw) < 16:
        return None
    return hashlib.sha256(raw.encode("utf-8")).digest()


def encrypt_oauth_vault(payload: dict[str, object], key: bytes) -> bytes:
    """Encrypt a scope's `.mcp_oauth/*.json` dictionary using AES-256-GCM with authenticated metadata."""
    import base64

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if len(key) != 32:
        raise ValueError("vault key must be 32 bytes")
    nonce = os.urandom(12)
    plaintext = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")
    ct = AESGCM(key).encrypt(nonce, plaintext, _VAULT_AAD)
    envelope = {
        "v": 1,
        "alg": "AES-256-GCM",
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    return json.dumps(envelope, sort_keys=True).encode("utf-8")


def decrypt_oauth_vault(blob: bytes, key: bytes) -> dict[str, object]:
    """Decrypt and authenticate an AES-256-GCM OAuth vault envelope."""
    import base64

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if len(key) != 32:
        raise ValueError("vault key must be 32 bytes")
    env_doc = json.loads(blob.decode("utf-8"))
    if not isinstance(env_doc, dict) or env_doc.get("v") != 1 or env_doc.get("alg") != "AES-256-GCM":
        raise ValueError("unsupported encrypted vault envelope")
    nonce = base64.b64decode(str(env_doc["nonce"]))
    ct = base64.b64decode(str(env_doc["ct"]))
    raw = AESGCM(key).decrypt(nonce, ct, _VAULT_AAD)
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("decrypted vault payload is not a JSON object")
    return parsed


def _vault_key(cfg: SnapshotConfig, scope_id: str) -> str:
    clean = scope_id.strip().replace("/", "_").replace("\\", "_")
    return f"{cfg.prefix}/vault/{clean}.enc.json"


def push_oauth_vault(target_root: Path, scope_id: str, cfg: SnapshotConfig, key: bytes) -> bool:
    """Encrypt all `.mcp_oauth/*.json` files under `target_root` and upload to R2/S3."""
    oauth_dir = Path(target_root).resolve() / ".mcp_oauth"
    servers: dict[str, object] = {}
    if oauth_dir.is_dir():
        for p in sorted(oauth_dir.glob("*.json")):
            if not p.is_file():
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data:
                servers[p.stem] = data
    blob = encrypt_oauth_vault({"scope": scope_id, "servers": servers}, key)
    put_bytes(cfg, _vault_key(cfg, scope_id), blob, content_type="application/json")
    return True


def pull_oauth_vault(target_root: Path, scope_id: str, cfg: SnapshotConfig, key: bytes) -> int:
    """Download and decrypt `.mcp_oauth/*.json` files from R2/S3 into `target_root` (`chmod 0600`)."""
    blob = get_bytes(cfg, _vault_key(cfg, scope_id))
    if blob is None:
        return 0
    doc = decrypt_oauth_vault(blob, key)
    servers = doc.get("servers")
    if not isinstance(servers, dict):
        return 0
    oauth_dir = Path(target_root).resolve() / ".mcp_oauth"
    oauth_dir.mkdir(parents=True, exist_ok=True)
    restored = 0
    for srv_id, payload in servers.items():
        sid = str(srv_id or "").strip().lower()
        if not sid or "/" in sid or "\\" in sid or ".." in sid or not isinstance(payload, dict):
            continue
        dest = oauth_dir / f"{sid}.json"
        dest.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(dest, 0o600)
        except OSError:
            pass
        restored += 1
    return restored
