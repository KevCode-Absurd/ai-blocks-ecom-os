"""Write-only .env handling for the CRM. Values go in; nothing here ever returns, prints or logs a value.

    set_keys(path, {"SHOPIFY_ACCESS_TOKEN": "..."})   -> ["SHOPIFY_ACCESS_TOKEN"]   (names only)
    has(path, "KLAVIYO_API_KEY")                      -> True | False
    read_one(path, "FIREFLIES_API_KEY")               -> the value, for a read-only call made right here (never sent on)

The agency's own keys (Fireflies, the Google Calendar feed address, webhook signing keys) live in agency/.env. A client's
keys live in clients/<brand>/.env. Git ignores both.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

SLOT = re.compile(r"^[A-Z][A-Z0-9_]{2,60}$")
LINE = re.compile(r"^[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*=(.*)$")


def agency_env(repo: Path) -> Path:
    return Path(repo) / "agency" / ".env"


def has(path: Path, key: str) -> bool:
    p = Path(path)
    if not p.exists():
        return False
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = LINE.match(line)
        if m and m.group(1) == key and m.group(2).strip().strip('"').strip("'"):
            return True
    return False


def present(path: Path, keys) -> dict[str, bool]:
    return {k: has(path, k) for k in keys}


def read_one(path: Path, key: str) -> str | None:
    p = Path(path)
    if not p.exists():
        return None
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = LINE.match(line)
        if m and m.group(1) == key:
            v = m.group(2).strip().strip('"').strip("'")
            return v or None
    return None


def set_keys(path: Path, values: dict[str, str]) -> list[str]:
    """Put each KEY=value in the file (replacing an old line for the same key). Returns the key names written."""
    path = Path(path)
    updates: dict[str, str] = {}
    for k, v in (values or {}).items():
        k = str(k or "").strip()
        if not SLOT.match(k):
            raise ValueError("unsupported key name")
        val = str(v or "").strip()
        if not val:
            continue
        if any(ch in val for ch in ("\r", "\n", "\x00")) or len(val) > 4000:
            raise ValueError(f"{k}: paste it as one line")
        updates[k] = val
    if not updates:
        return []
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines() if path.exists() else [
        "# Keys for this brand only. Git ignores this file. Never paste these into chat or code."]
    seen, out = set(), []
    for line in lines:
        m = LINE.match(line)
        if m and m.group(1) in updates:
            if m.group(1) not in seen:
                out.append(f"{m.group(1)}={updates[m.group(1)]}")
                seen.add(m.group(1))
            continue
        out.append(line)
    out += [f"{k}={v}" for k, v in updates.items() if k not in seen]
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return sorted(updates)
