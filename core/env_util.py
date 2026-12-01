"""Shared, Brand-Wall-safe environment loader for E-Commerce OS tools & AI providers.

Reads credentials from the active brand's `.env` first. For generic AI, media, crawl, and
analytics tool keys ONLY (never store/Meta/shipping/bank credentials), falls back read-only
to the repository `.env`, workspace parent `.env`, and process environment when the brand
folder lives under the workspace `clients/` directory or when explicitly opted in.

Security:
  - Never returns or logs secrets via API responses without masking.
  - Strictly isolates store, Meta, Metabase, courier, and email credentials to `root/.env`.
"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

SHARED_TOOL_KEYS = frozenset({
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "DEEPSEEK_API_KEY",
    "CUSTOM_LLM_API_KEY",
    "CUSTOM_LLM_BASE_URL",
    "SEEDANCE_API_KEY",
    "SEEDANCE_BASE_URL",
    "SEEDANCE_MODEL",
    "HIGGSFIELD_API_KEY",
    "HIGGSFIELD_API_SECRET",
    "VEO_API_KEY",
    "KLING_API_KEY",
    "APIFY_API_KEY",
    "FIRECRAWL_API_KEY",
    "PAGESPEED_API_KEY",
    "GTMETRIX_API_KEY",
    "CLARITY_API_TOKEN",
    "HOTJAR_API_KEY",
})

BRAND_ISOLATED_KEYS = frozenset({
    "META_ACCESS_TOKEN",
    "META_AD_ACCOUNT_ID",
    "SHOPIFY_ACCESS_TOKEN",
    "METABASE_API_KEY",
    "METABASE_USERNAME",
    "METABASE_PASSWORD",
    "SHIPROCKET_EMAIL",
    "SHIPROCKET_PASSWORD",
    "AGENT_EMAIL",
    "AGENT_EMAIL_APP_PASSWORD",
    "APPROVAL_LINK_SECRET",
    "SLACK_BOT_TOKEN",
    "SLACK_SIGNING_SECRET",
})


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a dotenv file into a flat string dict without mutating os.environ."""
    out: dict[str, str] = {}
    if not path or not path.is_file():
        return out
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip()
        val = v.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        if key:
            out[key] = val
    return out


def _is_under_clients(root: Path) -> bool:
    try:
        resolved = root.resolve()
        clients_dir = (REPO_ROOT / "clients").resolve()
        resolved.relative_to(clients_dir)
        return True
    except (OSError, ValueError):
        return False


def load_env(root: Path, *, allow_workspace_fallback: bool | None = None) -> dict[str, str]:
    """Load effective environment keys for `root`.

    `root/.env` takes precedence for every key. For non-brand shared AI/media/crawl tool
    keys only, falls back to `<repo>/.env`, `<workspace>/.env`, and `os.environ` when
    `root` lives inside `<repo>/clients/` (or when `allow_workspace_fallback=True`).
    """
    root_path = Path(root)
    env = parse_env_file(root_path / ".env")
    # Alias GOOGLE_API_KEY <-> GEMINI_API_KEY within brand .env first
    if not env.get("GEMINI_API_KEY") and env.get("GOOGLE_API_KEY"):
        env["GEMINI_API_KEY"] = env["GOOGLE_API_KEY"]
    if not env.get("GOOGLE_API_KEY") and env.get("GEMINI_API_KEY"):
        env["GOOGLE_API_KEY"] = env["GEMINI_API_KEY"]

    use_fallback = _is_under_clients(root_path) if allow_workspace_fallback is None else bool(allow_workspace_fallback)
    if use_fallback:
        for candidate in (REPO_ROOT / ".env", REPO_ROOT.parent / ".env"):
            parsed = parse_env_file(candidate)
            for k in SHARED_TOOL_KEYS:
                if not env.get(k) and parsed.get(k):
                    env[k] = parsed[k]
        for k in SHARED_TOOL_KEYS:
            if not env.get(k) and os.environ.get(k):
                env[k] = os.environ[k]
        if not env.get("GEMINI_API_KEY") and env.get("GOOGLE_API_KEY"):
            env["GEMINI_API_KEY"] = env["GOOGLE_API_KEY"]
        if not env.get("GOOGLE_API_KEY") and env.get("GEMINI_API_KEY"):
            env["GOOGLE_API_KEY"] = env["GEMINI_API_KEY"]

    return env


def get_key(root: Path, *names: str, allow_workspace_fallback: bool | None = None) -> str:
    """Return the first non-empty key matching `names` for `root`, else empty string."""
    env = load_env(root, allow_workspace_fallback=allow_workspace_fallback)
    for name in names:
        val = (env.get(name) or "").strip()
        if val:
            return val
    return ""


def key_status(root: Path, keys: tuple[str, ...] | None = None) -> dict[str, bool]:
    """Return boolean availability flags (never raw secret values) for safe UI status reporting."""
    env = load_env(root)
    target = keys or tuple(sorted(SHARED_TOOL_KEYS))
    return {k: bool((env.get(k) or "").strip()) for k in target}
