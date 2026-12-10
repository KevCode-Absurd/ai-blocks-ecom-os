"""Per-person console preferences (look and layout only, never data): GET /api/prefs and POST /api/prefs.

Stored at <brand>/outputs/console/prefs/<person>.json, where <person> is "owner" on this computer or a short,
non-reversible name made from the person's email (so the file name never shows the email). Any role may save its
own preferences (viewer in access.POST_ROLES): they change only how the console looks to that person.

Known keys (anything else is dropped):
  theme        "system" | "light" | "dark"
  density      "comfortable" | "compact"
  numbers      "indian" (lakh, crore) | "intl" (K, M)
  terms        "plain" ("return on ad spend") | "expert" ("ROAS")
  range        "7d" | "30d" | "90d" | "12m"   (the default date range)
  motion       "full" | "less"
  rail         {"pinned": [screen id], "hidden": [screen id], "order": [screen id]}
  layout       {"<screen id>": {"order": [card id], "hidden": [card id]}}
  metrics      {"<screen id>": [metric id]}   the headline numbers the person chose for that screen, in their order
  charts       {"<chart id>": [line id]}      the lines the person chose for one chart (K.chart), up to 6
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

CHOICES = {
    "theme": ("system", "light", "dark"),
    "density": ("comfortable", "compact"),
    "numbers": ("indian", "intl"),
    "terms": ("plain", "expert"),
    "range": ("7d", "30d", "90d", "12m"),
    "motion": ("full", "less"),
}
ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
MAX_IDS = 80


def person(by: str | None) -> str:
    """'owner' for this computer (or no email); 'password-session' for web password; else 'p-<12 hex>' from email."""
    s = str(by or "").strip().lower()
    if s == "password sign-in":
        return "password-session"
    if not s or s == "owner" or "@" not in s:
        return "owner"
    return "p-" + hashlib.sha256(s.encode()).hexdigest()[:12]


def path(root: Path, by: str | None) -> Path:
    return Path(root) / "outputs" / "console" / "prefs" / f"{person(by)}.json"


def _ids(v) -> list[str]:
    out: list[str] = []
    for x in v if isinstance(v, list) else []:
        x = str(x)
        if ID.match(x) and x not in out:
            out.append(x)
    return out[:MAX_IDS]


def clean(d) -> dict:
    """Only the known keys, with known values; ids must look like screen or card ids."""
    d = d if isinstance(d, dict) else {}
    out: dict = {}
    for k, allowed in CHOICES.items():
        if d.get(k) in allowed:
            out[k] = d[k]
    rail = d.get("rail")
    if isinstance(rail, dict):
        out["rail"] = {k: _ids(rail.get(k)) for k in ("pinned", "hidden", "order")}
    layout = d.get("layout")
    if isinstance(layout, dict):
        lay = {}
        for sid, v in list(layout.items())[:MAX_IDS]:
            if ID.match(str(sid)) and isinstance(v, dict):
                lay[str(sid)] = {"order": _ids(v.get("order")), "hidden": _ids(v.get("hidden"))}
        out["layout"] = lay
    metrics = d.get("metrics")
    if isinstance(metrics, dict):
        out["metrics"] = {str(sid): _ids(v)[:12] for sid, v in list(metrics.items())[:MAX_IDS] if ID.match(str(sid))}
    charts = d.get("charts")
    if isinstance(charts, dict):
        out["charts"] = {str(cid): _ids(v)[:6] for cid, v in list(charts.items())[:MAX_IDS] if ID.match(str(cid))}
    return out


def get(root: Path, by: str | None) -> dict:
    f = path(root, by)
    try:
        saved = clean(json.loads(f.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        saved = {}
    return {"person": person(by), "prefs": saved, "choices": {k: list(v) for k, v in CHOICES.items()}}


def save(root: Path, by: str | None, body: dict) -> dict:
    """Merge body["prefs"] (or the body itself) over what is saved; {"reset": true} clears it."""
    body = body if isinstance(body, dict) else {}
    f = path(root, by)
    if body.get("reset"):
        if f.exists():
            f.unlink()
        return get(root, by)
    cur = get(root, by)["prefs"]
    new = clean(body.get("prefs", body))
    cur.update(new)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(f)
    return get(root, by)
