"""What reaches the owner, and when: clients/<brand>/notifications.yaml (the console's Settings > Notifications).

    brief          ONE morning message per brand: yesterday settled or not, today so far, the changes waiting for a
                   yes (numbered; reply YES 1 3 / NO 2), what the agent noticed, and how fresh each source is.
                   On by default. While it is on, nothing else goes out on its own: a ticket, a daily-run note or a
                   failed step waits for the next brief.
    alerts         the only messages allowed between briefs, each one switchable. At most max_alerts_per_day,
                   never in quiet hours unless wake_me is on. Answers to the owner's own questions always go.
    refresh        the hands-free data pull (core/alwayson/autosync.py): every N hours between `from` and `to`, and
                   when the app opens if the last pull is older than on_open_if_older_min. Each pull reads only
                   yesterday and today; recheck_week re-reads the last 7 days once a week (Monday's nightly pull),
                   because Meta keeps crediting late purchases to the day of the click for up to 7 days.

Missing keys take the defaults below, so an old brand folder behaves sensibly without the file.
"""

from __future__ import annotations

import copy
from pathlib import Path

import yaml

FILE = "notifications.yaml"

ALERTS = {   # key -> (the watcher signal types it covers, what the owner reads in Settings)
    "tracking_broken": (("conversions_pending", "orders_drop"),
                        "Sales stop arriving while ads keep spending (tracking or the store may be broken)"),
    "overspend": (("spend_jump",), "Spend jumps well above normal for the day"),
    "money_leak": (("spend_no_sales",), "A campaign spends with no sale for days"),
    "roas_crash": (("roas_drop",), "Return on ad spend falls to under half of normal"),
    "data_stale": (("data_stale",), "Data has not come in for 3 days or more"),
}

DEFAULTS = {
    "brief": {"on": True, "at": "09:00", "channel": "", "include_changes": True},
    "alerts": {k: k in ("tracking_broken", "overspend") for k in ALERTS},
    "max_alerts_per_day": 2,
    "quiet_hours": "22:00-08:00",
    "wake_me": False,
    "evening_digest": False,
    "refresh": {"on": True, "every_hours": 2, "from": "08:00", "to": "23:00", "on_open_if_older_min": 60,
                "recheck_week": True},
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif k in out:
            out[k] = v
    return out


def load(root: Path) -> dict:
    """The brand's settings. A brand folder with no notifications.yaml yet keeps the older behaviour (no brief: each
    message goes out as before); `python -m core.alwayson init` writes the file with the brief on."""
    p = Path(root) / FILE
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) if p.is_file() else None
    except (OSError, yaml.YAMLError):
        raw = {}
    if raw is None:
        return _merge(DEFAULTS, {"brief": {"on": False}})
    return _merge(DEFAULTS, raw if isinstance(raw, dict) else {})


def ensure(root: Path) -> dict:
    """Write the default settings (brief on) when the brand has none yet; returns what is in force."""
    if not (Path(root) / FILE).is_file():
        return save(root, DEFAULTS)
    return load(root)


def _hhmm(s, default: str) -> str:
    try:
        parts = str(s).strip().split(":")[:2]
        h, m = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0   # "23" reads as 23:00
        if 0 <= h < 24 and 0 <= m < 60:
            return f"{h:02d}:{m:02d}"
    except (TypeError, ValueError):
        pass
    return default


def clean(d: dict) -> dict:
    """The owner's edit, checked: known keys only, sane times and numbers."""
    c = _merge(DEFAULTS, d if isinstance(d, dict) else {})
    c["brief"]["on"] = bool(c["brief"]["on"])
    c["brief"]["at"] = _hhmm(c["brief"]["at"], "09:00")
    c["brief"]["channel"] = str(c["brief"].get("channel") or "") if c["brief"].get("channel") in ("", None, "email", "slack",
                                                                                                  "whatsapp", "teams") else ""
    c["brief"]["include_changes"] = bool(c["brief"]["include_changes"])
    c["alerts"] = {k: bool(c["alerts"].get(k)) for k in ALERTS}
    c["max_alerts_per_day"] = max(0, min(10, int(c.get("max_alerts_per_day") or 0)))
    qh = str(c.get("quiet_hours") or "")
    if qh:
        a, _, b = qh.partition("-")
        qh = f"{_hhmm(a, '22:00')}-{_hhmm(b, '08:00')}"
    c["quiet_hours"] = qh
    c["wake_me"] = bool(c["wake_me"])
    c["evening_digest"] = bool(c["evening_digest"])
    r = c["refresh"]
    r["on"] = bool(r["on"])
    r["every_hours"] = max(1, min(12, int(r.get("every_hours") or 2)))
    r["from"], r["to"] = _hhmm(r["from"], "08:00"), _hhmm(r["to"], "23:00")
    r["on_open_if_older_min"] = max(5, min(24 * 60, int(r.get("on_open_if_older_min") or 60)))
    r["recheck_week"] = bool(r.get("recheck_week"))
    return c


def save(root: Path, d: dict) -> dict:
    c = clean(d)
    p = Path(root) / FILE
    head = ("# What reaches the owner, and when. Edited in the app: Settings > Notifications.\n"
            "# See core/alwayson/notifications.py for what each key does.\n")
    p.write_text(head + yaml.safe_dump(c, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return c


def brief_mode(root: Path) -> bool:
    """True when the morning brief is on: then nothing but the brief, switched-on alerts and replies goes out."""
    return bool(load(root)["brief"]["on"])


def alert_key(signal_type: str) -> str | None:
    for k, (types, _) in ALERTS.items():
        if signal_type in types:
            return k
    return None


def alert_allowed(root: Path, signal_type: str) -> bool:
    k = alert_key(signal_type)
    return bool(k and load(root)["alerts"].get(k))


def in_refresh_window(root: Path, local_hhmm: str) -> bool:
    r = load(root)["refresh"]
    a, b = r["from"], r["to"]
    return (a <= local_hhmm <= b) if a <= b else (local_hhmm >= a or local_hhmm <= b)
