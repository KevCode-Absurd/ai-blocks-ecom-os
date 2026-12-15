"""Data, Rules and Channels for the owner's console, and two more streams for the Log (the always-on ticks and the
changes people and Meta made in Ads Manager).

Read-only. The warehouse is opened read_only for one call at a time, so the daily sync can still write. The browser
never sends SQL: it names a table, and the name must be one the warehouse lists itself (schema.table); columns for a
filter or a sort must be columns of that table. Values from the browser only ever go in as query parameters.
Secrets in the brand's .env are reported as set or not set, never shown.

    catalog(root)                 every table and view by schema: rows, newest date, stale or not; the pipeline strip
    table(root, name, ...)        the first rows of one table (filter one column or all, sort), as JSON
    table_csv(root, name, ...)    the same rows as a CSV download
    rules(root)                   the rules the agent follows now, this brand's numbers, on or off, when each last fired
    channels(root)                Email, Slack, WhatsApp, Teams: connected or not, the .env lines to add, test or why not
    channel_test(root, channel)   one test message to the owner, only while the brand's sending switch is on
    tick_items(root)              always-on runs, for the Log
    activity_items(root)          Meta's activity log (who changed what in Ads Manager), for the Log
"""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import yaml

from core.engine.workspace import AGENT_DIR
from core.engine import currency as _cur

SHOW_ROWS = 200
CSV_ROWS = 100_000
STALE_DAYS = 2
# the column that says how new a table is, in order of preference
DATE_COLS = ("date", "order_date", "event_time", "date_start", "datetime_ist", "snapshot_date", "week", "month",
             "valid_from", "start_date", "created_at", "computed_at", "inserted_at", "updated_time", "created_time")
SCHEMA_NOTE = {"main": "Clean tables the agent reads", "safe": "Totals with no order rows",
               "raw": "As loaded from each source", "raw_staging": "The loader's scratch copy"}
SCHEMA_ORDER = ("main", "safe", "raw", "raw_staging")


# ------------------------------------------------------------------ small helpers

def _today(today) -> date:
    if isinstance(today, date):
        return today
    return date.fromisoformat(str(today)[:10]) if today else date.today()


def _connect(root: Path):
    p = Path(root) / "warehouse.duckdb"
    if not p.exists():
        raise FileNotFoundError(f"No warehouse yet for {Path(root).name}. Run the first sync.")
    from core.memory.warehouse import connect
    return connect(p, read_only=True)


def _qi(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _json(p: Path):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _yaml(p: Path) -> dict:
    try:
        return yaml.safe_load(Path(p).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}


def _cell(v):
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return None if v != v else v
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray)):
        return v.hex()
    return str(v)


def _as_date(v) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v)
    try:
        return date.fromisoformat(s[:10]) if len(s) >= 10 else date.fromisoformat(s[:7] + "-01")
    except ValueError:
        return None


def _month_end(d: date) -> date:
    nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return nxt - timedelta(days=1)


# ------------------------------------------------------------------ the whitelist

def _listing(con) -> dict[str, dict]:
    """Every table and view the warehouse lists, keyed 'schema.table', with its columns. This is the whitelist."""
    out: dict[str, dict] = {}
    for s, n, t in con.execute("SELECT table_schema, table_name, table_type FROM information_schema.tables "
                               "WHERE table_catalog = current_database() ORDER BY 1, 2").fetchall():
        out[f"{s}.{n}"] = {"schema": s, "name": n, "type": "view" if "VIEW" in str(t).upper() else "table", "columns": []}
    for s, n, c, dt in con.execute("SELECT table_schema, table_name, column_name, data_type FROM information_schema.columns "
                                   "WHERE table_catalog = current_database() ORDER BY table_schema, table_name, ordinal_position").fetchall():
        k = f"{s}.{n}"
        if k in out:
            out[k]["columns"].append({"name": c, "type": str(dt)})
    return out


def _pick(listing: dict, name: str) -> dict:
    t = listing.get(str(name or ""))
    if t is None:
        raise KeyError(f"unknown table {name!r}")
    return t


def _newest(con, t: dict) -> tuple[str | None, date | None, str]:
    """(column, newest date, 'day' | 'month') from the first date-like column that has a value."""
    types = {c["name"]: c["type"].upper() for c in t["columns"]}
    ref = f"{_qi(t['schema'])}.{_qi(t['name'])}"
    for col in DATE_COLS:
        if col not in types:
            continue
        ty = types[col]
        if "DATE" in ty or "TIMESTAMP" in ty:
            expr = f"max(CAST({_qi(col)} AS DATE))"
        else:
            expr = f"max(try_cast(left(CAST({_qi(col)} AS VARCHAR), 10) AS DATE))"
            if col in ("month",):
                expr = f"max(try_cast(left(CAST({_qi(col)} AS VARCHAR), 7) || '-01' AS DATE))"
        try:
            v = con.execute(f"SELECT {expr} FROM {ref}").fetchone()[0]
        except Exception:
            continue
        d = _as_date(v)
        if d is not None:
            return col, d, "month" if col == "month" else "day"
    return None, None, "day"


def _fresh(d: date | None, kind: str, today: date, stale_days: int = STALE_DAYS) -> dict:
    if d is None:
        return {"newest": None, "label": "no dates", "stale": False, "days_old": None}
    end = _month_end(d) if kind == "month" else d
    old = (today - end).days
    label = ("to " + d.strftime("%b %Y")) if kind == "month" else ("to " + f"{d.day} {d.strftime('%b')}" +
                                                                    ("" if d.year == today.year else f" {d.year}"))
    return {"newest": d.isoformat(), "label": label, "stale": old > stale_days, "days_old": old}


# ------------------------------------------------------------------ the Data screen

def catalog(root: Path, today=None) -> dict:
    root, today = Path(root), _today(today)
    con = _connect(root)
    try:
        listing = _listing(con)
        tables = []
        for k, t in listing.items():
            try:
                n = con.execute(f"SELECT count(*) FROM {_qi(t['schema'])}.{_qi(t['name'])}").fetchone()[0]
            except Exception:
                n = None
            col, d, kind = _newest(con, t)
            tables.append({"id": k, "schema": t["schema"], "name": t["name"], "type": t["type"], "rows": n,
                           "columns": len(t["columns"]), "date_column": col, **_fresh(d, kind, today)})
        strip = pipeline(root, con, today)
    finally:
        con.close()
    rank = {s: i for i, s in enumerate(SCHEMA_ORDER)}
    tables.sort(key=lambda x: (rank.get(x["schema"], 9), x["schema"], x["name"]))
    schemas = []
    for s in sorted({t["schema"] for t in tables}, key=lambda s: (rank.get(s, 9), s)):
        schemas.append({"schema": s, "note": SCHEMA_NOTE.get(s, ""), "tables": sum(t["schema"] == s for t in tables)})
    last = _json(root / "outputs" / "sync" / "last_sync.json") or {}
    return {"brand": root.name, "today": today.isoformat(), "stale_after_days": STALE_DAYS, "schemas": schemas,
            "tables": tables, "pipeline": strip, "last_sync": {"finished": last.get("finished"), "mode": last.get("mode")}}


ROUTE_WORDS = {"mcp": "Read-only Meta connector", "api": "Meta Marketing API, read-only token", "csv": "CSV export",
               "csv_drop": "A file you drop in inputs/drop", "shopify": "Shopify, read-only app", "metabase": "Metabase export",
               "google_sheet": "Google Sheet", "sheet": "Google Sheet", "woocommerce": "WooCommerce, read-only key"}


def _route(r) -> str:
    return ROUTE_WORDS.get(str(r or ""), str(r or "not set").replace("_", " ").capitalize())


def _max(con, sql: str):
    try:
        return con.execute(sql).fetchone()[0]
    except Exception:
        return None


def pipeline(root: Path, con=None, today=None) -> list[dict]:
    """Each source: the last date loaded and how it arrives. A source this brand does not use is left out."""
    root, today = Path(root), _today(today)
    own = con is None
    con = con or _connect(root)
    try:
        cn = _yaml(root / "connections.yaml")
        sched = cn.get("schedule") or {}
        every = f", every day at {sched['daily_at']}" if sched.get("daily_at") else ""
        last = _json(root / "outputs" / "sync" / "last_sync.json") or {}
        store_src = ((last.get("fetch") or {}).get("store") or {}).get("source")
        meta_r, store_r, cost_r = (cn.get("meta") or {}).get("route"), (cn.get("store") or {}).get("route"), (cn.get("costs") or {}).get("route")
        out = []

        def add(sid, name, d, how, table, kind="day", rows=None, stale_days=STALE_DAYS):
            out.append({"id": sid, "name": name, "table": table, "how": how, "rows": rows, "stale_after_days": stale_days,
                        **_fresh(_as_date(d), kind, today, stale_days)})

        add("meta_insights", "Meta insights", _max(con, "SELECT max(date) FROM main.meta_daily_insights"),
            _route(meta_r) + every, "main.meta_daily_insights")
        add("meta_activity", "Meta activity log", _max(con, "SELECT max(event_time) FROM main.meta_activity_log"),
            _route(meta_r) + ", last 10 days each sync", "main.meta_activity_log")
        add("store_orders", "Store orders", _max(con, "SELECT max(order_date) FROM main.orders_enriched"),
            _route(store_r) + (f" ({store_src})" if store_src else "")
            + ("; days after the export from the store's Metabase, each night" if (cn.get("store") or {}).get("metabase") else ""),
            "main.orders_enriched")
        m = _max(con, "SELECT max(month) FROM main.store_monthly_report")
        add("store_daily", "Store daily totals", _max(con, "SELECT max(date) FROM safe.orders_daily"),
            "Added up from store orders on each sync" + (f"; checked against the monthly report to {m}" if m else ""),
            "safe.orders_daily")
        cogs_file = root / "inputs" / "sku_cogs.csv"
        cogs_how = ("Google Sheet" if (cn.get("costs") or {}).get("google_sheet_id") else
                    "Cost sheet file inputs/sku_cogs.csv" if cogs_file.exists() else _route(cost_r))
        add("cogs", "COGS sheet", _max(con, "SELECT max(valid_from) FROM main.sku_cogs_master"),
            cogs_how + ", read each night; base costs dated when they were set, re-costed daily by metal price", "main.sku_cogs_master",
            rows=_max(con, "SELECT count(DISTINCT sku) FROM main.sku_cogs_master"), stale_days=31)   # prices change when the sheet does
        idx = root / "inputs" / "cost_index_weekly.csv"
        if idx.exists():
            with idx.open(encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            cols = [c for c in (rows[0].keys() if rows else []) if c != "week"]
            rules = _yaml(root / "inputs" / "cost_index_rules.yaml")
            sym = [v.get("symbol") for v in (rules.get("fetch") or {}).values() if isinstance(v, dict) and v.get("symbol")]
            name = "Gold price" if any(c.startswith("gold") for c in cols) else "Cost index"
            how = "Daily rate, refreshed each night (inputs/cost_index_weekly.csv)" + (f" (world price {', '.join(sym)} x {_cur.unit_word()} rate + import duty)" if sym else "")
            add("gold", name, rows[-1]["week"] if rows else None, how, None, rows=len(rows), stale_days=8)   # weekly
    finally:
        if own:
            con.close()
    return out


def _where(t: dict, col: str | None, q: str | None) -> tuple[str, list]:
    if not q:
        return "", []
    names = [c["name"] for c in t["columns"]]
    if col:
        if col not in names:
            raise KeyError(f"unknown column {col!r}")
        return f" WHERE CAST({_qi(col)} AS VARCHAR) ILIKE ?", [f"%{q}%"]
    if not names:
        return "", []
    return " WHERE (" + " OR ".join(f"CAST({_qi(c)} AS VARCHAR) ILIKE ?" for c in names) + ")", [f"%{q}%"] * len(names)


def _select(root: Path, name: str, col=None, q=None, sort=None, desc=False, limit=SHOW_ROWS):
    con = _connect(root)
    try:
        t = _pick(_listing(con), name)
        names = [c["name"] for c in t["columns"]]
        where, args = _where(t, col or None, (q or "").strip() or None)
        order = ""
        if sort:
            if sort not in names:
                raise KeyError(f"unknown column {sort!r}")
            order = f" ORDER BY {_qi(sort)} {'DESC' if str(desc).lower() in ('1', 'true', 'desc') else 'ASC'} NULLS LAST"
        ref = f"{_qi(t['schema'])}.{_qi(t['name'])}"
        total = con.execute(f"SELECT count(*) FROM {ref}{where}", args).fetchone()[0]
        rows = con.execute(f"SELECT * FROM {ref}{where}{order} LIMIT {int(limit)}", args).fetchall()
    finally:
        con.close()
    return t, total, rows


def table(root: Path, name: str, col: str | None = None, q: str | None = None, sort: str | None = None,
          desc=False, limit=SHOW_ROWS) -> dict:
    try:
        n = max(1, min(SHOW_ROWS, int(limit)))
    except (TypeError, ValueError):
        n = SHOW_ROWS
    t, total, rows = _select(Path(root), name, col, q, sort, desc, n)
    return {"id": f"{t['schema']}.{t['name']}", "schema": t["schema"], "name": t["name"], "type": t["type"],
            "columns": t["columns"], "rows": [[_cell(v) for v in r] for r in rows], "total": total, "shown": len(rows),
            "limit": n, "filter": {"col": col or None, "q": q or ""}, "sort": {"col": sort or None, "desc": bool(sort) and str(desc).lower() in ("1", "true", "desc")}}


def table_csv(root: Path, name: str, col=None, q=None, sort=None, desc=False) -> tuple[bytes, str, str]:
    t, _, rows = _select(Path(root), name, col, q, sort, desc, CSV_ROWS)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([c["name"] for c in t["columns"]])
    for r in rows:
        w.writerow(["" if v is None else _cell(v) for v in r])
    return buf.getvalue().encode("utf-8-sig"), "text/csv", f"{t['schema']}.{t['name']}.csv"


# ------------------------------------------------------------------ the Rules screen

# The rules in plain words (agents/<agent>/rules.md holds the full text, shown under each one).
PLAIN = {
    1: "Starts at view only. You set how far it may go: view only, paused drafts, or act after your yes.",
    2: "No change reaches Meta without a rules check and a yes: yours, or a standing yes you gave inside its limits.",
    3: "Never lets the account spend more than the daily cap.",
    4: "Never raises a budget by more than the step limit within 48 hours.",
    5: "Does not pause an ad set on cost per purchase until it has spent enough to judge.",
    6: "Tracking must pass its check before any raise or pause.",
    7: "All the maths runs in code. The AI explains numbers, it never makes them up.",
    8: "Every number says how sure the profit figure is: exact costs, estimated costs, or ROAS only.",
    9: "Flags a ROAS trap: ROAS looks on target but the campaign loses money after costs.",
    10: "Switches Meta's automatic extras on or off on purpose, never by default.",
    11: "Leaves out lookalike fields Meta has retired.",
    12: "Uses Meta's current catalogue endpoint.",
    13: "Never asks Meta for a retired video field.",
    14: "Never touches your store's own Purchase event. Profit goes to Meta as separate events, only for paid orders.",
    15: "Uses playbook advice only when it fits your size, budget and team.",
    16: "No proposal may rest on made-up or simulated data.",
    17: "Every new ad carries tracking tags, so store sales can be matched to ads.",
    18: "Reviews the account's history before its first proposal.",
    19: "Every number says whether it is Meta's claim (a floor) or the store's total (a ceiling).",
    20: "Meta's own docs and the founder's rules outrank general advice. Your brand rules outrank both.",
    21: "No change while the pinned Meta API version has expired.",
    22: "Every new or edited ad passes the ad checks first: Meta's standards, your banned claims, offers only in a real sale.",
    23: "An ad that only made money in sales is never run or raised on everyday days.",
    24: "Pauses a campaign that loses money once it is past its launch days, holds during sales, and raises only clear winners.",
    25: "Approvals count only from your approver list, through a signed link or button. Each change is decided once.",
    26: "Every change saves the before-state, is read back from Meta, and can be undone. Dry run stays on until you go live.",
    27: "New campaigns, ad sets and ads get your launch defaults and are created paused.",
    28: "The early-read model may suggest an early pause only while it passes its own test. You always decide.",
    29: "Works toward your business goal, in your order and inside your floors. Only you set the goal.",
    30: "Patterns from the past are clues, not causes. It acts on one only through a test or a rule you wrote.",
    31: "Learns only through you: your reasons become drafts you approve, and a new version runs only after a replay.",
    32: "Before any answer on spend or results, it names the blind spots that bear on the question.",
    33: "Learns from your own account first. Budget steps, kill or scale calls and audience tests come from your history.",
    34: "The always-on loop adds no new power. Messages go only to you, and only when sending is on.",
}
SECTION_WORD = {"Autonomy": "Control", "Money": "Money", "Measurement": "Measurement", "Meta API": "Meta API", "CAPI": "Profit events",
                "Evidence": "Evidence", "Knowledge": "Knowledge"}


def _parse_rules(text: str) -> list[dict]:
    out, sec = [], ""
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*(\(.*\))?\s*$", line)
        if m:
            sec = m.group(1).strip()
            continue
        m = re.match(r"^(\d+)\.\s+(\*\*\[hard\]\*\*\s+)?(.*)$", line)
        if m:
            full = re.sub(r"\*\*|`", "", m.group(3)).strip()
            out.append({"n": int(m.group(1)), "hard": bool(m.group(2)), "section": SECTION_WORD.get(sec, sec), "full": full})
    return sorted(out, key=lambda r: r["n"])


def _rule_ids(label: str) -> list[int]:
    m = re.match(r"R(\d+)(?:-(\d+))?", str(label or ""))
    if not m:
        return []
    a, b = int(m.group(1)), int(m.group(2) or m.group(1))
    return list(range(a, b + 1))


def _ledger(root: Path) -> list[tuple]:
    try:
        con = _connect(root)
    except FileNotFoundError:
        return []
    try:
        return con.execute("SELECT event_type, skill, actor, CAST(payload AS VARCHAR), created_at FROM main.decision_ledger "
                           "ORDER BY seq").fetchall()
    except Exception:
        return []
    finally:
        con.close()


def _fired(rows: list[tuple]) -> dict[int, dict]:
    """rule number -> {last, times, last_block, how}: when the ledger shows the rule doing its job."""
    f: dict[int, dict] = {}

    def hit(n, at, how, block=False):
        x = f.setdefault(n, {"last": None, "times": 0, "last_block": None, "blocks": 0, "how": how})
        x["times"] += 1
        if x["last"] is None or at >= x["last"]:
            x["last"], x["how"] = at, how
        if block:
            x["blocks"] += 1
            x["last_block"] = max(x["last_block"] or at, at)

    for et, skill, actor, payload, created in rows:
        at = str(created)[:19].replace(" ", "T")
        try:
            p = json.loads(payload or "{}")
        except ValueError:
            p = {}
        kind = p.get("kind") if isinstance(p, dict) else None
        if et in ("validated", "blocked"):
            for c in p.get("checks") or []:
                if c.get("status") in ("PASS", "BLOCK"):
                    for n in _rule_ids(c.get("rule")):
                        hit(n, at, "stopped a change" if c["status"] == "BLOCK" else "checked a change", c["status"] == "BLOCK")
        elif et == "proposed" and p.get("action") in ("pause", "scale", "reduce", "restart"):
            hit(24, at, f"proposed a {str(p['action']).replace('_', ' ')}")
        elif et == "approved":
            hit(2, at, "a change was approved" + (" by your standing yes" if actor == "autonomy" else ""))
        elif et in ("executed", "rolled_back") or (et == "outcome" and kind in ("verified", "readback_mismatch")):
            hit(26, at, "read a change back from Meta" if et == "outcome" else "saved a before-state")
        if kind in ("control_mode_set", "autonomy_set"):
            hit(1, at, "you changed what it may do")
        elif kind == "goal_set":
            hit(29, at, "you set the goal")
        elif kind and str(kind).startswith("version_"):
            hit(31, at, str(kind).replace("version_", "a version was ").replace("_", " "))
        elif kind in ("rule_tuning_adopted", "rule_adopted", "founder_rule_added"):
            hit(31, at, "you accepted a drafted change")
    return f


def _account_roas(root: Path, days: int) -> float | None:
    try:
        con = _connect(root)
    except FileNotFoundError:
        return None
    try:
        r = con.execute("WITH a AS (SELECT date, sum(spend) s, sum(purchase_value) v FROM main.meta_daily_insights "
                        "WHERE level = 'account' GROUP BY date) SELECT sum(v) / nullif(sum(s), 0) FROM a "
                        "WHERE date > (SELECT max(date) FROM a) - CAST(? AS INTEGER)", [int(days)]).fetchone()
        return float(r[0]) if r and r[0] is not None else None
    except Exception:
        return None
    finally:
        con.close()


def _inr(x) -> str:
    try:
        return f"{_cur.sym()}{float(x):,.0f}"
    except (TypeError, ValueError):
        return "—"


def rules(root: Path) -> dict:
    """The rules the agent follows for this brand right now."""
    from core.console.api import tuning
    root = Path(root)
    tu = tuning(root)
    g = lambda k, d=None: tu.get(k, d)
    brain = _json(root / "brand_brain.json") or {}
    guard, econ = brain.get("guardrails") or {}, brain.get("economics") or {}
    from core.console.api import breakeven
    be = breakeven(root)
    pr = _json(root / "outputs" / "decision-planner" / "pause_rules.json") or {}
    ks = _json(root / "outputs" / "decision-planner" / "kill_scale.json") or {}
    bs = _json(root / "outputs" / "decision-planner" / "budget_summary.json") or {}
    sig = _json(root / "outputs" / "signal-qa" / "signal.json") or {}
    goal = _yaml(root / "goal.yaml")
    target_cpa = pr.get("target_cpa") or ks.get("target_cpa")
    rows = _ledger(root)
    fired = _fired(rows)
    try:
        con = _connect(root)
        try:
            from core.act import autonomy
            ctrl = autonomy.current(con)
        finally:
            con.close()
    except Exception:
        ctrl = {"control_mode": "view_only", "actions": {}}
    modes = [a.get("mode") for a in ctrl["actions"].values()]
    acct_days = int(g("decisions.account_window_days", 7) or 7)
    acct = _account_roas(root, acct_days)
    sh_be, sh_ac = g("decisions.pause_share_of_breakeven"), g("decisions.pause_share_of_account")
    bars = [x for x in ((sh_be * be) if (sh_be and be) else None, (sh_ac * acct) if (sh_ac and acct) else None) if x]
    grace = max(int(g("decisions.launch_grace_days", 0) or 0), 2 * int(g("decisions.purchase_cycle_days", 0) or 0))
    ld = _yaml(root / "launch_defaults.yaml") or _yaml(AGENT_DIR / "launch_defaults.yaml")
    try:
        from core.connect.meta_pull import API_VERSION
    except Exception:
        API_VERSION = None
    sale_only = 0
    aw = root / "outputs" / "creative-intel" / "ad_windows.csv"
    if aw.exists():
        with aw.open(encoding="utf-8") as fh:
            sale_only = sum(1 for r in csv.DictReader(fh) if str(r.get("sale_only_winner", "")).lower() in ("true", "1"))
    dry = bool(g("act.dry_run", True))
    send = bool(g("alwayson.send", False))
    learned = (bs.get("learned") or {})

    def n(label, value, src):
        return {"label": label, "value": value, "from": src}

    nums: dict[int, list] = {
        1: [n("Control mode", str(ctrl["control_mode"]).replace("_", " ").capitalize(), "decision ledger")],
        2: [n("Actions that ask you", f"{modes.count('ask')} of {len(modes)}", "Settings"),
            n("Actions on their own", str(modes.count("auto")), "Settings")],
        3: [n("Daily cap", _inr(guard.get("max_daily_spend")) + " a day", "brand_brain.json")] if guard.get("max_daily_spend") else [],
        4: [n("Biggest step", f"{min(20, guard.get('max_scale_pct_48h', 20))}% in 48 hours", "brand_brain.json")],
        5: [n("Pause floor", f"{max(1.5, guard.get('kill_floor_cpa_multiple', 1.5))}x target cost per purchase", "brand_brain.json")]
           + ([n("Target cost per purchase", _inr(target_cpa), "decision-planner")] if target_cpa else []),
        6: [n("Tracking check now", str(sig.get("status") or "not run"), "signal-qa")],
        9: [n("Target ROAS", f"{econ['target_roas']}x", "brand_brain.json")] if econ.get("target_roas") else [],
        21: [n("Pinned Meta API", API_VERSION, "core/connect/meta_pull.py")] if API_VERSION else [],
        23: [n("Sale-only ads found", str(sale_only), "creative-intel")],
        24: [x for x in (
            n("Break-even ROAS", f"{be:.2f}x", "costs and margins") if be else None,
            n("Pause bar", f"ROAS under {min(bars):.2f}x over {g('decisions.pause_window_days')} days", "tuning") if bars else None,
            n("Account ROAS", f"{acct:.2f}x, last {acct_days} days", "warehouse") if acct else None,
            n("No sale yet", f"pause at {g('decisions.no_purchase_cpa_multiple')}x target cost per purchase"
              + (f" ({_inr(g('decisions.no_purchase_cpa_multiple') * target_cpa)})" if target_cpa else ""), "tuning"),
            n("Launch days", f"no profit call for {grace} days", "tuning"),
            n("Hold for a sale", f"{g('decisions.sale_hold_days')} days before it starts", "tuning"),
            n("Pause due within", f"{g('decisions.pause_within_days')} days", "tuning"),
            n("Raise", f"+{g('decisions.scale_step_pct')}% when two windows clear {g('decisions.scale_headroom')}x break-even"
              + (f" ({g('decisions.scale_headroom') * be:.2f}x)" if be else ""), "tuning")) if x],
        26: [n("Dry run", "on: nothing goes to Meta" if dry else "off: approved changes go to Meta", "tuning")],
        27: [n("Meta extras off", str(len(((ld.get("creative_enhancements") or {}).get("opt_out") or []))), "launch_defaults.yaml"),
             n("Tracking tags", "set" if (ld.get("utms") or {}).get("url_tags") else "not set", "launch_defaults.yaml")],
        29: [n("Goal", goal.get("goal", {}).get("label") or "Profit first (no goal set)", "goal.yaml")]
            + ([n("Order", " then ".join(str(x).replace("_", " ") for x in goal["goal"].get("priority") or []), "goal.yaml")]
               if (goal.get("goal") or {}).get("priority") else []),
        33: [n("Budget step", f"{learned.get('step_pct', g('decisions.scale_step_pct'))}%"
               + (" (learned from your account)" if learned.get("firm") else " (default: not enough clean changes yet)"), "decision-planner")],
        34: [n("Sending", "on, to you only" if send else "off: messages stay in the outbox", "tuning"),
             n("AI runs a day", str(g("alwayson.max_ai_runs_per_day")), "tuning")],
    }
    state = {26: "Dry run on" if dry else "Live", 34: "Sending on" if send else "Sending off"}
    text = (AGENT_DIR / "rules.md").read_text(encoding="utf-8") if (AGENT_DIR / "rules.md").exists() else ""
    text = _cur.words(text, _cur.of_root(root))   # the pack's rules speak of rupees; another brand reads its own money
    items = []
    for r in _parse_rules(text):
        k = r["n"]
        fr = fired.get(k)
        items.append({"id": f"R{k}", "n": k, "section": r["section"], "hard": r["hard"],
                      "rule": PLAIN.get(k) or r["full"].split(". ")[0] + ".", "full": r["full"],
                      "on": True, "state": state.get(k) or ("Always on, checked in code" if r["hard"] else "On"),
                      "numbers": nums.get(k, []), "fired": fr})
    return {"brand": root.name, "pack": AGENT_DIR.name, "rules": items,
            "counts": {"total": len(items), "hard": sum(i["hard"] for i in items),
                       "fired_30d": sum(1 for i in items if i["fired"] and i["fired"]["last"] and
                                        i["fired"]["last"][:10] >= (date.today() - timedelta(days=30)).isoformat())},
            "tuning_problems": tu.problems(), "learned": learned_summary(root, rows)}


def learned_summary(root: Path, rows: list[tuple] | None = None) -> dict:
    """What it has learned: the account lessons, the brand's own rules, accepted drafts and the always-on memory."""
    root = Path(root)
    out: dict = {}
    ls = _json(root / "outputs" / "decision-planner" / "lessons.json") or {}
    ks = _json(root / "outputs" / "decision-planner" / "kill_scale.json") or {}
    bs = _json(root / "outputs" / "decision-planner" / "budget_summary.json") or {}
    zones: dict[str, int] = {}
    for a in ks.get("ads") or []:
        zones[a.get("zone", "?")] = zones.get(a.get("zone", "?"), 0) + 1
    out["account"] = {"lessons": len(ls.get("lessons") or []), "kill_scale": zones, "window": ks.get("window"),
                      "budget_step": (bs.get("learned") or {}).get("step_pct"), "budget_firm": bool((bs.get("learned") or {}).get("firm")),
                      "budget_changes": bs.get("changes")}
    lf = root / "brand_brain" / "12_learnings.md"
    bullets = []
    if lf.exists():
        for line in lf.read_text(encoding="utf-8").splitlines():
            if line.startswith("- "):
                t = re.sub(r"\[[a-z ,]+\]|out:\S+|\S+\.json|\*\*", "", line[2:]).strip()
                bullets.append(t[:220] + ("…" if len(t) > 220 else ""))
    out["brand_brain"] = {"file": "brand_brain/12_learnings.md" if lf.exists() else None, "count": len(bullets), "top": bullets[:6]}
    fr = root / "knowledge" / "founder_rules.jsonl"
    brand_rules = []
    if fr.exists():
        for line in fr.read_text(encoding="utf-8").splitlines():
            try:
                x = json.loads(line)
            except ValueError:
                continue
            brand_rules.append({"id": x.get("id"), "text": x.get("rule") or x.get("text") or x.get("title"), "at": x.get("added_at") or x.get("at")})
    out["brand_rules"] = brand_rules
    rows = rows if rows is not None else _ledger(root)
    adopted = []
    for et, _, actor, payload, created in rows:
        try:
            p = json.loads(payload or "{}")
        except ValueError:
            continue
        if isinstance(p, dict) and p.get("kind") in ("rule_tuning_adopted", "rule_adopted", "founder_rule_added"):
            adopted.append({"at": str(created)[:10], "what": p.get("rule") or p.get("title") or "", "why": p.get("why") or "",
                            "knobs": p.get("knobs")})
    out["adopted"] = adopted[-10:][::-1]
    m = root / "memory"
    notes = []
    if (m / "notes").exists():
        for p in sorted((m / "notes").glob("*.md"), key=lambda p: -p.stat().st_mtime)[:8]:
            t = p.read_text(encoding="utf-8")
            notes.append({"title": (t.splitlines() or [""])[0].lstrip("# ").strip(), "at": datetime.fromtimestamp(p.stat().st_mtime).date().isoformat()})
    instr = []
    if (m / "instructions.md").exists():
        instr = [l[2:].strip() for l in (m / "instructions.md").read_text(encoding="utf-8").splitlines() if l.startswith("- ")]
    out["memory"] = {"notes": notes, "instructions": instr}
    return out


# ------------------------------------------------------------------ Settings: channels

CHANNELS = {
    "email": {"label": "Email", "need": [("AGENT_EMAIL", "The agent's own mailbox, for example agent@gmail.com"),
                                         ("AGENT_EMAIL_APP_PASSWORD", "An app password for that mailbox (Gmail: Google account, Security, App passwords)")],
              "or": [("SMTP_URL", "Instead of the two above: smtps://user:password@smtp.host:465")],
              "approve": [("APPROVAL_LINK_SECRET", "Any long random text. It signs the Approve and Reject links")],
              "steps": ["Make a mailbox just for the agent (a new Gmail is fine).", "Turn on 2-step sign-in, then make an app password.",
                        "Add the lines below to the brand's .env file, then reload this page."]},
    "slack": {"label": "Slack", "need": [("SLACK_WEBHOOK_URL", "An incoming webhook URL (api.slack.com/apps, Incoming Webhooks, Add new webhook)")],
              "approve": [("SLACK_BOT_TOKEN", "Bot token xoxb-..., for Approve and Reject buttons"),
                          ("SLACK_SIGNING_SECRET", "The app's signing secret, so a button press can be trusted")],
              "steps": ["Make a Slack app for your workspace at api.slack.com/apps.", "Turn on Incoming Webhooks and add one for the channel you read.",
                        "Add the line below to the brand's .env file, then reload this page."]},
    "whatsapp": {"label": "WhatsApp", "need": [("WHATSAPP_TOKEN", "A WhatsApp Cloud API access token (Meta for Developers, your app, WhatsApp)"),
                                               ("WHATSAPP_PHONE_NUMBER_ID", "The phone number ID the messages come from"),
                                               ("WHATSAPP_OWNER_NUMBER", "Your own number with country code, for example 919800000000")],
                 "approve": [("WHATSAPP_APP_SECRET", "The app secret, so a button press can be trusted")],
                 "steps": ["Add WhatsApp to a Meta for Developers app and add a sending number.", "Make a permanent access token for it.",
                           "Add the lines below to the brand's .env file, then reload this page."]},
    "teams": {"label": "Teams", "need": [("TEAMS_WEBHOOK_URL", "An incoming webhook URL for the Teams channel you read")],
              "approve": [("APPROVAL_LINK_SECRET", "Any long random text. It signs the Approve and Reject links")],
              "steps": ["In the Teams channel, add an Incoming Webhook (Workflows).", "Add the line below to the brand's .env file, then reload this page."]},
}


def _env(root: Path) -> dict:
    from core.act import refresh
    return refresh.env(root)


def channels(root: Path) -> dict:
    """Each channel: connected or not (from .env as set / not set only), the lines to add, and whether a test can go."""
    from core.act import notify
    from core.engine.tuning import Tuning
    root = Path(root)
    env = _env(root)
    cfg = notify.load_config(root)
    send = bool(Tuning(root).get("alwayson.send", False))
    out = []
    for cid, c in CHANNELS.items():
        keys = [{"name": k, "set": bool(env.get(k)), "what": w} for k, w in c["need"]]
        alt = [{"name": k, "set": bool(env.get(k)), "what": w} for k, w in c.get("or", [])]
        appr = [{"name": k, "set": bool(env.get(k)), "what": w} for k, w in c["approve"]]
        connected = all(k["set"] for k in keys) or (bool(alt) and all(k["set"] for k in alt))
        missing = [k["name"] for k in keys if not k["set"]]
        extra = []
        if cid == "email" and not cfg.get("email_to"):
            extra.append("Add your own address (Settings: change email address), so it knows where to write.")
        if cid == "slack" and env.get("SLACK_BOT_TOKEN") and not cfg.get("slack_channel_id"):
            extra.append("For buttons, add slack_channel_id to approvals.yaml.")
        if not connected:
            why = "Not connected yet: add " + ", ".join(missing) + " to .env."
        elif not send:
            why = "Sending is off for this brand. Turn it on from the Agent screen to send a test."
        elif extra and cid == "email":
            why = extra[0]
        else:
            why = None
        out.append({"id": cid, "label": c["label"], "connected": connected, "in_use": cfg.get("channel") == cid,
                    "keys": keys, "or": alt, "approve_keys": appr, "approve_ready": connected and all(k["set"] for k in appr),
                    "env_lines": "\n".join(f"{k}=" for k, _ in c["need"]), "steps": c["steps"], "notes": extra,
                    "can_test": why is None, "why_not": why})
    return {"brand": root.name, "send": send, "env_file": f"clients/{root.name}/.env", "env_exists": (root / ".env").exists(),
            "in_use": cfg.get("channel"), "channels": out}


def channel_test(root: Path, channel: str, post=None, smtp=None) -> dict:
    """One test message to the owner. Refused while the brand's sending switch is off, or the channel is not connected."""
    from core.act import notify
    root = Path(root)
    info = {c["id"]: c for c in channels(root)["channels"]}
    if channel not in info:
        raise ValueError(f"channel must be one of {', '.join(info)}")
    c = info[channel]
    if not c["can_test"]:
        return {"sent": False, "channel": channel, "why": c["why_not"]}
    return notify.send_test(root, channel, _env(root), send=channels(root)["send"], post=post, smtp=smtp)


# ------------------------------------------------------------------ more streams for the Log

def _ro_sqlite(root: Path):
    p = Path(root) / "alwayson.db"
    if not p.exists():
        return None
    try:
        con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        return con
    except sqlite3.Error:
        return None


TICK_LABEL = {"job:daily": "Daily run", "job:weekly_review": "Weekly review", "watch:approvals": "Approval watch",
              "watch:email": "Email replies", "question": "Your question", "note": "Your note", "approval": "Approved change"}


def _local(ts: str | None) -> str:
    """Always-on times are UTC; the Log shows this computer's time."""
    if not ts:
        return ""
    try:
        d = datetime.fromisoformat(str(ts))
    except ValueError:
        return str(ts)
    if d.tzinfo is not None:
        d = d.astimezone().replace(tzinfo=None)
    return d.isoformat(timespec="seconds")


def tick_items(root: Path, limit: int = 300) -> list[dict]:
    """One item per always-on run: what woke it, how it ended, what it said."""
    con = _ro_sqlite(root)
    if con is None:
        return []
    try:
        rows = con.execute("SELECT id, kind, status, started_at, ended_at, ai, summary FROM runs ORDER BY id DESC LIMIT ?",
                           (int(limit),)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    out = []
    for r in rows:
        label = TICK_LABEL.get(r["kind"]) or str(r["kind"]).replace("job:", "").replace("_", " ").capitalize()
        ok = r["status"] in ("done", "ok", "running")
        title = f"{label}: {'still running' if r['status'] == 'running' else 'done' if ok else r['status']}"
        out.append({"at": _local(r["ended_at"] or r["started_at"]), "who": "agent", "actor": "always-on", "kind": "tick",
                    "title": title + (" (used the AI)" if r["ai"] else ""), "detail": (r["summary"] or "")[:600],
                    "status": "PASS" if ok else "FAIL", "money": None, "run_id": r["id"]})
    return out


def activity_items(root: Path, days: int = 30, limit: int = 1500) -> list[dict]:
    """Meta's activity log, the last `days` days of it: who changed what in Ads Manager (a person, an app, or Meta)."""
    try:
        con = _connect(root)
    except FileNotFoundError:
        return []
    try:
        rows = con.execute(
            "SELECT event_time, event_type, actor_name, application_name, object_name, change_type, old_value, new_value "
            "FROM main.meta_activity_log WHERE event_time > (SELECT max(event_time) FROM main.meta_activity_log) - "
            "to_days(CAST(? AS INTEGER)) ORDER BY event_time DESC LIMIT ?", [int(days), int(limit)]).fetchall()
    except Exception:
        return []
    finally:
        con.close()
    out = []
    for at, et, actor, app, obj, ch, old, new in rows:
        who = "meta" if str(actor or "") in ("Meta", "Facebook", "") else "brand"
        change = f"{old} → {new}" if (old or new) and len(f"{old}{new}") < 120 else ""
        out.append({"at": str(at)[:19].replace(" ", "T"), "who": who, "actor": actor or "Meta", "kind": "meta_change",
                    "title": f"{et}: {obj or ''}".strip(": ")[:110],
                    "detail": " · ".join(x for x in (f"by {actor}" + (f" in {app}" if app else "") if actor else "", change,
                                                     str(ch or "").replace("_", " ")) if x),
                    "money": None})
    return out
