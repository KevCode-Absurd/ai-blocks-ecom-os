"""Optional 24/7 cloud runtime for AI Blocks D2C OS.

Keeps 100% local-first mode as the default while enabling an opt-in always-on cloud
deployment (Cloudflare Containers + R2 + Cron Triggers, or any Docker/VPS host):

- ``core.cloud.r2_sync``: Zero-egress Cloudflare R2 / S3-compatible (or ``file://``)
  DuckDB warehouse + brand-state snapshot push/pull with SHA-256 verification and
  automatic ``.env`` secret exclusion.
- ``core.cloud.runtime``: Multi-brand 24/7 supervisor combining the Console HTTP server,
  the ``core.alwayson`` agent loop across all active non-demo brands, cron-triggered
  Tier-1 delta / nightly close passes, and graceful R2 checkpoint flushing.
"""

from __future__ import annotations

__all__ = ["r2_sync", "runtime"]
