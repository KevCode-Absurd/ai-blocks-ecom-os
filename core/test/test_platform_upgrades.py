"""Unit tests for encrypted R2 OAuth vault, Google Ads & GA4 direct MCP pulls,
signed Slack/WhatsApp approval webhook bridge, and website embed CSP headers.
Offline and deterministic; no network or live API calls."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.parse

import pytest

from core.act import approvals, webhook_bridge
from core.cloud import r2_sync, runtime
from core.connect import ad_channels, mcp_client
from core.console import serve


# ------------------------------------------------------------------ 1. Encrypted R2 OAuth Vault

def test_encrypted_oauth_vault_roundtrip_and_tamper_rejection():
    payload = {
        "scope": "gehna",
        "servers": {
            "meta": {"access_token": "tok_secret_123"},
            "servers": {"custom": {"url": "https://mcp.example.com"}},
        },
    }

    key = r2_sync.vault_key_from_env({"AIB_VAULT_KEY": "super-secret-agency-passphrase-2026"})
    assert key is not None and len(key) == 32

    blob = r2_sync.encrypt_oauth_vault(payload, key)
    assert isinstance(blob, bytes)
    assert b"tok_secret_123" not in blob  # never plaintext

    # Tampered ciphertext must fail authentication
    env_doc = json.loads(blob.decode("utf-8"))
    env_doc["ct"] = env_doc["ct"][:-2] + ("AA" if not env_doc["ct"].endswith("AA") else "BB")
    with pytest.raises(Exception):
        r2_sync.decrypt_oauth_vault(json.dumps(env_doc).encode("utf-8"), key)

    # Wrong key must fail authentication
    wrong_key = r2_sync.vault_key_from_env({"AIB_VAULT_KEY": "wrong-passphrase-2026"})
    assert wrong_key is not None
    with pytest.raises(Exception):
        r2_sync.decrypt_oauth_vault(blob, wrong_key)

    # Valid decrypt restores exact payload
    restored = r2_sync.decrypt_oauth_vault(blob, key)
    assert restored == payload


def test_r2_oauth_vault_push_pull_with_fake_r2(tmp_path, monkeypatch):
    store: dict[str, bytes] = {}
    monkeypatch.setattr(r2_sync, "put_bytes", lambda cfg, k, b, content_type="": store.__setitem__(k, b))
    monkeypatch.setattr(r2_sync, "get_bytes", lambda cfg, k: store.get(k))

    key = r2_sync.vault_key_from_env({"AIB_VAULT_KEY": "vault-test-key-999-long-secret"})
    assert key is not None
    cfg = r2_sync.SnapshotConfig(
        bucket="bkt",
        prefix="d2c-os",
        endpoint_url="https://example.r2.cloudflarestorage.com",
        access_key_id="ak",
        secret_access_key="sk",
    )

    src = tmp_path / "src"
    (src / ".mcp_oauth").mkdir(parents=True)
    (src / ".mcp_oauth" / "shopify.json").write_text('{"access_token":"sh_tok"}', encoding="utf-8")

    pushed = r2_sync.push_oauth_vault(src, "gehna", cfg, key)
    assert pushed is True
    assert "d2c-os/vault/gehna.enc.json" in store
    assert b"sh_tok" not in store["d2c-os/vault/gehna.enc.json"]

    dst = tmp_path / "dst"
    count = r2_sync.pull_oauth_vault(dst, "gehna", cfg, key)
    assert count == 1
    assert json.loads((dst / ".mcp_oauth" / "shopify.json").read_text(encoding="utf-8"))["access_token"] == "sh_tok"


def test_cloud_runtime_restores_oauth_vault(tmp_path, monkeypatch):
    calls: list[str] = []
    cfg = r2_sync.SnapshotConfig(
        bucket="bkt",
        prefix="d2c-os",
        endpoint_url="https://example.r2.cloudflarestorage.com",
        access_key_id="ak",
        secret_access_key="sk",
    )
    clients = tmp_path / "clients"
    (clients / "acme").mkdir(parents=True)
    monkeypatch.setenv("AIB_VAULT_KEY", "unit-test-vault-key-12345")
    monkeypatch.setattr(r2_sync, "pull", lambda root, c: {"restored": True})
    monkeypatch.setattr(r2_sync, "pull_oauth_vault", lambda root, scope, c, key: calls.append(scope) or 1)

    out = runtime.bootstrap_brands(clients, cfg, ["acme"])
    assert "acme" in out
    assert "acme" in calls and "agency" in calls


# ------------------------------------------------------------------ 2. Google Ads & GA4 Direct MCP

def test_google_ads_and_ga4_direct_mcp_pulls(tmp_path, monkeypatch):
    root = tmp_path / "brand-g"
    root.mkdir(parents=True)

    assert "google_ads" in mcp_client.BUILTIN_SERVERS
    assert "ga4" in mcp_client.BUILTIN_SERVERS

    def fake_call_tool(r, sid, tool_name, arguments=None, **kw):
        if sid == "google_ads":
            return {
                "ok": True,
                "parsed": {
                    "results": [
                        {
                            "segments": {"date": "2026-12-10"},
                            "campaign": {"id": "101", "name": "Brand Search"},
                            "metrics": {
                                "costMicros": 1500000000,
                                "impressions": 12000,
                                "clicks": 450,
                                "conversions": 18,
                                "conversionsValue": 5400.0,
                            },
                        }
                    ]
                },
            }
        return {
            "ok": True,
            "parsed": {
                "rows": [
                    {
                        "date": "20261210",
                        "sessionSourceMedium": "google / organic",
                        "sessionCampaignName": "(organic)",
                        "sessions": 320,
                        "engagedSessions": 280,
                        "addToCarts": 40,
                        "checkouts": 20,
                        "ecommercePurchases": 11,
                        "purchaseRevenue": 4200.5,
                    }
                ]
            },
        }

    monkeypatch.setattr(mcp_client, "call_tool", fake_call_tool)
    monkeypatch.setattr(mcp_client, "is_ready", lambda r, sid: sid in ("google_ads", "ga4"))

    gads = mcp_client.pull_google_ads_mcp(root, since="2026-12-01", until="2026-12-10", customer_id="123-456-7890")
    assert gads["ok"] is True and gads["rows"] == 1
    csv_path = root / "inputs" / "channel_spend_google_ads.csv"
    assert csv_path.is_file()
    txt = csv_path.read_text(encoding="utf-8")
    assert "Brand Search" in txt and "1500.0" in txt

    # ad_channels.fetch delegates straight to MCP when ready
    from datetime import date

    res = ad_channels.fetch(root, today=date(2026, 12, 10))
    assert res["google_ads"]["ok"] is True and res["google_ads"]["via"] == "direct_mcp"

    ga4 = mcp_client.pull_ga4_mcp(root, since="2026-12-01", until="2026-12-10", property_id="998877")
    assert ga4["ok"] is True and ga4["rows"] == 1
    ga4_csv = root / "inputs" / "ga4" / "traffic_daily.csv"
    assert ga4_csv.is_file() and "google / organic" in ga4_csv.read_text(encoding="utf-8")


# ------------------------------------------------------------------ 3. Signed Slack/WhatsApp Webhooks + Website Embed CSP

def test_webhook_bridge_slack_and_whatsapp_signature_verification(tmp_path, monkeypatch):
    clients = tmp_path / "clients"
    brand = clients / "gehna"
    brand.mkdir(parents=True)

    # Path matcher
    assert webhook_bridge.match_hook_path("/hooks/approvals/gehna/slack") == ("gehna", "slack")
    assert webhook_bridge.match_hook_path("/hooks/approvals/gehna/whatsapp") == ("gehna", "whatsapp")
    assert webhook_bridge.match_hook_path("/api/health") is None

    # WhatsApp GET verify
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "verify-tok-123")
    st, body, ctype = webhook_bridge.handle_whatsapp_verify(
        clients,
        "gehna",
        {"hub.mode": "subscribe", "hub.verify_token": "verify-tok-123", "hub.challenge": "998877"},
    )
    assert st == 200 and ctype.startswith("text/plain") and body == b"998877"

    st_bad, _, _ = webhook_bridge.handle_whatsapp_verify(
        clients,
        "gehna",
        {"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "1"},
    )
    assert st_bad == 403

    # Slack signed interactive callback -> delegates to canonical approvals.handle_slack
    secret = "slack_signing_secret_xyz"
    monkeypatch.setenv("SLACK_SIGNING_SECRET", secret)
    payload_obj = {"type": "block_actions", "user": {"id": "U1"}, "actions": [{"action_id": "approve", "value": "T-1"}]}
    raw = urllib.parse.urlencode({"payload": json.dumps(payload_obj)}).encode("utf-8")
    ts = str(int(time.time()))
    sig = "v0=" + hmac.new(secret.encode("utf-8"), f"v0:{ts}:".encode("utf-8") + raw, hashlib.sha256).hexdigest()

    st_unauth, _, _ = webhook_bridge.handle_slack_webhook(
        clients, "gehna", raw, {"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": "v0=bad"}
    )
    assert st_unauth == 401

    monkeypatch.setattr(
        approvals,
        "handle_slack",
        lambda con, b, h, sec, appr, tix, root=None: {"ok": True, "status": 200, "message": "Approved T-1."},
    )
    st_ok, body_ok, _ = webhook_bridge.handle_slack_webhook(
        clients, "gehna", raw, {"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig}
    )
    assert st_ok == 200 and b"Approved T-1" in body_ok

    # WhatsApp signed POST callback -> rejects bad sig, accepts valid HMAC-SHA256
    app_secret = "wa_app_secret_abc"
    monkeypatch.setenv("WHATSAPP_APP_SECRET", app_secret)
    wa_body = json.dumps({
        "entry": [{"changes": [{"value": {"messages": [{"from": "919999999999", "type": "interactive", "interactive": {"type": "button_reply", "button_reply": {"id": "approve:T-1"}}}]}}]}]
    }).encode("utf-8")
    wa_sig = "sha256=" + hmac.new(app_secret.encode("utf-8"), wa_body, hashlib.sha256).hexdigest()

    st_wa_bad, _, _ = webhook_bridge.handle_whatsapp_webhook(clients, "gehna", wa_body, {"X-Hub-Signature-256": "sha256=bad"})
    assert st_wa_bad == 401

    monkeypatch.setattr(
        approvals,
        "handle_whatsapp",
        lambda con, b, h, sec, appr, tix: {"ok": True, "status": 200, "handled": 1},
    )
    st_wa_ok, body_wa_ok, _ = webhook_bridge.handle_whatsapp_webhook(clients, "gehna", wa_body, {"X-Hub-Signature-256": wa_sig})
    assert st_wa_ok == 200 and json.loads(body_wa_ok.decode("utf-8"))["handled"] == 1


def test_embed_origins_csp_header_helper(monkeypatch):
    monkeypatch.delenv("AIB_EMBED_ORIGINS", raising=False)
    assert serve._embed_origins() == []
    assert serve._frame_ancestors_csp() == "frame-ancestors 'self'"

    monkeypatch.setenv("AIB_EMBED_ORIGINS", "https://agency.example.com, https://client.example.com/portal, bad-origin")
    assert serve._embed_origins() == ["https://agency.example.com", "https://client.example.com"]
    assert serve._frame_ancestors_csp() == "frame-ancestors 'self' https://agency.example.com https://client.example.com"
