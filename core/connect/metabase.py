"""Read a store's daily numbers from its Metabase, through saved questions (cards) on a dashboard. Read-only.

    python -m core.connect.metabase clients/<brand>                      pull the last 14 landed days again, then on to yesterday
    python -m core.connect.metabase clients/<brand> --since 2026-11-23   pull a window again
    python -m core.connect.metabase clients/<brand> --check              sign in and run one card for yesterday
    python -m core.connect.metabase clients/<brand> --browser-js [--since D] [--until D] [--no-skus]
                                     print the script an AI runs in the owner's signed-in Metabase tab (no keys needed)
    python -m core.connect.metabase clients/<brand> --from-json pull.json  land what that script returned

Direct route (the default): the app signs in to Metabase itself with the key or read-only user in the brand's .env
and runs the cards over Metabase's API. No browser, no Claude. It keeps the sign-in (metabase/.session in the brand
folder, never committed) and reuses it until it expires, so Metabase does not email a "new login" alert every run,
and it runs up to 8 cards at once, so a full-history pull takes minutes, not hours.

Browser route (fallback, only when there is no key or user at all; the owner is signed in to Metabase in a browser): the AI opens the Metabase site in its
browser tool, runs the --browser-js script in the page (it starts the pull and returns at once), reads
window.__aibPull until done is true, saves window.__aibPull.payload to a file and lands it with --from-json.

Many stores have no orders API but do have a Metabase. The owner's user may only run saved cards (no SQL); that is
enough. Each card runs once per day with the dashboard's date filter set to that day.

connections.yaml, under store:
    metabase:
      url: https://analyze.example.com
      dashboard: 6
      date_param: a82b2b5d                        # the dashboard's date-range filter id
      cards:                                       # role: [dashcard id, card id]
        sales_by_type:   [289, 133]                # rows: type, sales, avg, items
        orders_by_payment: [294, 131]              # rows: payment mode, orders
        refunds:         [386, 152]                # one row: refund value
        sku_lines:       [[277, 145], [292, 146]]  # rows: price, metal, sku, name, quantity
      custom_label: Custom Made                    # the sales_by_type row that is made-to-order

Sign-in, in this brand's .env (never in chat): METABASE_API_KEY, or METABASE_SESSION, or
METABASE_USERNAME + METABASE_PASSWORD (a read-only user is best).

Writes:
    inputs/store_daily.csv       date, sales, orders, items, custom_sales, refunds, net_sales, payment_mix (the daily truth)
    inputs/order_lines.csv       one line per SKU sold on days after the last full-export day (order_id mb-<date>-<n>)
    inputs/store_monthly.csv     the current month's row, rebuilt from the daily rows when the month has them all
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yaml

from core.connect import connections
from core.connect.landing import merge_rows, read


WORKERS = 8          # cards in flight at once (the browser script uses the same)
TRIES = 3
REREAD_DAYS = 14     # each pull re-reads this many landed days: cancellations keep changing a day for about two weeks


def _session_file(root: Path | None) -> Path | None:
    return Path(root) / "metabase" / ".session" if root else None


def _client(cfg: dict, keys: dict, root: Path | None = None):
    """An httpx client signed in to Metabase, or None when the .env has no sign-in. A user and password sign in once and
    the session (and Metabase's device cookie) is kept in the brand folder, so later runs reuse it."""
    import httpx
    c = httpx.Client(base_url=cfg["url"].rstrip("/"), timeout=60)
    user = keys.get("METABASE_USERNAME") or keys.get("METABASE_USER")
    if keys.get("METABASE_API_KEY"):
        c.headers["X-API-Key"] = keys["METABASE_API_KEY"]
    elif keys.get("METABASE_SESSION"):
        c.headers["X-Metabase-Session"] = keys["METABASE_SESSION"]
    elif user and keys.get("METABASE_PASSWORD"):
        c._aib_login = (user, keys["METABASE_PASSWORD"], _session_file(root))
        saved = _read_session(c._aib_login[2], user)
        if saved.get("device"):
            c.cookies.set("metabase.DEVICE", saved["device"], domain=c.base_url.host)
        if saved.get("id"):
            c.headers["X-Metabase-Session"] = saved["id"]
        else:
            _login(c)
    else:
        c.close()
        return None
    return c


def _read_session(path: Path | None, user: str) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else {}
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) and d.get("user") == user else {"device": d.get("device")} if isinstance(d, dict) else {}


def _login(c) -> None:
    """Sign in with the user and password; keep the session and device cookie. A wrong password is a PermissionError."""
    user, pw, path = getattr(c, "_aib_login", (None, None, None))
    if not user:
        raise PermissionError("the Metabase key or session in .env was refused: ask for a new read-only key")
    r = c.post("/api/session", json={"username": user, "password": pw})
    if r.status_code in (400, 401, 403):
        raise PermissionError(f"Metabase refused the sign-in for METABASE_USERNAME ({r.status_code}): "
                              "check METABASE_USERNAME and METABASE_PASSWORD in the brand's .env")
    r.raise_for_status()
    c.headers["X-Metabase-Session"] = r.json()["id"]
    device = next((k.value for k in reversed(list(c.cookies.jar)) if k.name == "metabase.DEVICE"), None)
    if path:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"user": user, "id": r.json()["id"], "device": device}), encoding="utf-8")
        except OSError:
            pass


def _run(c, cfg: dict, dc: int, card: int, day: str) -> list:
    body = {"parameters": [{"id": cfg["date_param"], "type": "date/range", "value": f"{day}~{day}",
                            "target": ["dimension", ["template-tag", "date_range"]]}]}
    url = f"/api/dashboard/{cfg['dashboard']}/dashcard/{dc}/card/{card}/query"
    err = ""
    for i in range(TRIES):
        try:
            r = c.post(url, json=body)
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            time.sleep(1.5 * (i + 1))
            continue
        code = getattr(r, "status_code", 200)
        if code == 401 and i == 0:     # the kept session expired: sign in again once
            with _LOGIN_LOCK:
                if c.headers.get("X-Metabase-Session") == r.request.headers.get("X-Metabase-Session"):
                    _login(c)
            continue
        if code == 401:
            raise PermissionError("Metabase refused the sign-in in .env")
        if code == 403:
            raise PermissionError(f"this Metabase user may not run card {card} on dashboard {cfg['dashboard']}")
        if code >= 500 or code == 429:
            err = f"HTTP {code}"
            time.sleep(1.5 * (i + 1))
            continue
        r.raise_for_status()
        j = r.json()
        if "data" in j:
            return j["data"]["rows"]
        err = str(j)[:200]             # a query error inside a 202: Metabase can be busy, try again
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"card {card} on {day} failed {TRIES} times: {err}")


_LOGIN_LOCK = threading.Lock()


def pull(cfg: dict, keys: dict, start: date, end: date, client=None, root: Path | None = None,
         workers: int = WORKERS, skip_sku_for_day: date | None = None) -> dict:
    """Run the cards for every day in [start, end], several at once. Returns the same shape --from-json reads.
    When `skip_sku_for_day` is given (e.g. today during a quick refresh), skips heavy SKU-line and refund cards for
    that partial day so today's revenue + orders return in ~2 cards instead of 5."""
    c = client or _client(cfg, keys, root)
    if c is None:
        raise PermissionError("no Metabase sign-in in this brand's .env (METABASE_API_KEY, METABASE_SESSION, "
                              "or METABASE_USERNAME + METABASE_PASSWORD)")
    cards, custom = cfg["cards"], cfg.get("custom_label", "Custom Made")
    skip_day = skip_sku_for_day.isoformat() if skip_sku_for_day else None
    days = [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
    jobs = []
    for day in days:
        role_pairs = [("sales_by_type", [cards["sales_by_type"]]), ("orders_by_payment", [cards["orders_by_payment"]])]
        if day != skip_day:
            role_pairs.append(("refunds", [cards["refunds"]]))
            role_pairs.append(("sku_lines", cards.get("sku_lines", [])))
        for role, pairs in role_pairs:
            for dc, card in pairs:
                jobs.append((day, role, dc, card))
    try:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            rows = list(ex.map(lambda j: _run(c, cfg, j[2], j[3], j[0]), jobs))
    finally:
        if client is None:
            c.close()
    got: dict = {}
    for (day, role, _dc, _card), r in zip(jobs, rows):   # back in day and card order, so line ids stay stable
        got.setdefault(day, {}).setdefault(role, []).append(r)
    daily, lines = [], []
    for day in days:
        g = got.get(day, {})
        st = g["sales_by_type"][0]
        ref = (g.get("refunds") or [[]])[0]
        pay = {r[0]: r[1] for r in g["orders_by_payment"][0]}
        daily.append([day, sum(r[1] or 0 for r in st), sum(pay.values()), sum(r[1] or 0 for r in st if r[0] == custom),
                      (ref[0][0] if ref and ref[0] else 0) or 0, pay, sum(r[3] or 0 for r in st)])
        for part in g.get("sku_lines", []):
            for r in part:
                lines.append([day, r[2], str(r[1]).split(",")[0], r[4], r[0], (r[3] or "").strip()])
    return {"daily": daily, "sku_lines": lines, "sku_from": "0000" if cards.get("sku_lines") else ""}


def check(root: Path, conn: dict) -> dict:
    """Sign in the way the nightly pull does and run the sales card for yesterday: proves the direct route works."""
    cfg = (conn.get("store") or {}).get("metabase")
    if not cfg:
        return {"ok": False, "why": "no store.metabase in connections.yaml"}
    try:
        c = _client(cfg, connections.env(root), root)
    except PermissionError as e:
        return {"ok": False, "why": str(e)}
    if c is None:
        return {"ok": False, "why": "no Metabase sign-in in this brand's .env"}
    try:
        me = c.get("/api/user/current")
        if me.status_code == 401:
            _login(c)
            me = c.get("/api/user/current")
        day = (date.today() - timedelta(days=1)).isoformat()
        rows = _run(c, cfg, *cfg["cards"]["sales_by_type"], day)
        return {"ok": True, "signed_in_as": (me.json() or {}).get("common_name"), "day": day,
                "sales": sum(r[1] or 0 for r in rows), "rows": len(rows)}
    except PermissionError as e:
        return {"ok": False, "why": str(e)}
    finally:
        c.close()


def _derive(root: Path, df: pd.DataFrame) -> pd.DataFrame:
    """Give Metabase lines the same product_type / product_group the brand's export mapping gives."""
    from core.connect.store_map import apply
    m = yaml.safe_load((root / "inputs" / "store_mapping.yaml").read_text(encoding="utf-8")) if (
        root / "inputs" / "store_mapping.yaml").exists() else {}
    keep = {k: m[k] for k in ("derive", "overrides", "lowercase") if k in m}
    mapping = {"columns": {c: c for c in df.columns}, **keep,
               "constants": {"payment_mode": "unknown", "returned": False, "refund": 0, "discount": 0, "customer_id": "",
                             "status": "completed", "utm_source": "", "utm_medium": "", "utm_campaign": "", "utm_content": ""},
               "line_id": "per_order"}
    return apply(df, mapping, root.name)


def land(root: Path, payload: dict) -> dict:
    root = Path(root)
    out: dict = {}
    daily = pd.DataFrame([r[:6] for r in payload["daily"]],
                         columns=["date", "sales", "orders", "custom_sales", "refunds", "payment_mix"])
    if daily.empty:
        return {"days": 0}
    daily["items"] = [r[6] if len(r) > 6 else "" for r in payload["daily"]]
    daily["net_sales"] = daily.sales.astype(float) - daily.refunds.astype(float)
    daily["payment_mix"] = daily.payment_mix.map(lambda x: json.dumps(x, sort_keys=True))
    out["daily"] = merge_rows(root / "inputs" / "store_daily.csv", daily, ["date"])

    ol = read(root / "inputs" / "order_lines.csv")
    export_last = ""
    if ol is not None and not ol.empty:
        mb = ol.order_id.astype(str).str.startswith("mb-")
        export_last = str(ol.loc[~mb, "order_ts"].max())[:10]
    lines = [r for r in payload.get("sku_lines", []) if r[0] > export_last]
    # The days this pull covered for SKU lines: every day after the export that the daily rows cover. A re-pull
    # replaces those days' lines (late orders and cancellations change them), so a line is never counted twice.
    sku_from = payload.get("sku_from")  # SKU lines were asked for every day after this one ("" or missing: not asked)
    covered = sorted(r[0] for r in payload["daily"] if r[0] > max(export_last, sku_from)) if sku_from else []
    if lines or covered:
        df = pd.DataFrame(lines, columns=["order_ts", "sku", "product_group", "quantity", "price", "product_name"])
        seen: dict = {}
        ids = []
        for r in lines:  # stable id: day + SKU + the how-many-th line of that SKU that day
            k = (r[0], r[1])
            seen[k] = seen.get(k, 0) + 1
            ids.append(f"mb-{r[0]}-{r[1]}-{seen[k]}")
        df.insert(0, "order_id", ids)
        new = _derive(root, df).astype(str) if len(df) else df.assign(line_id="")
        window = (covered[0], covered[-1] + " 99") if covered else None
        out["lines"] = merge_rows(root / "inputs" / "order_lines.csv", new, ["order_id", "line_id"],
                                  window=window, window_col="order_ts" if window else None)
    out["lines_from"] = (lines[0][0] if lines else None)
    out["monthly"] = _monthly(root)
    out["days"] = len(daily)
    out["last_day"] = daily.date.max()
    return out


def _monthly(root: Path) -> str:
    """Rebuild a month's row in store_monthly.csv from store_daily.csv once the daily rows start on the 1st."""
    d = read(root / "inputs" / "store_daily.csv")
    sm_path = root / "inputs" / "store_monthly.csv"
    sm = read(sm_path)
    if d is None or sm is None:
        return "skipped"
    d["month"] = d.date.str[:7]
    done = []
    for month, g in d.groupby("month"):
        if not (g.date.min().endswith("-01")):
            continue
        row = {"month": month, "sales": round(g.sales.astype(float).sum(), 2), "orders": int(g.orders.astype(float).sum()),
               "refunds": round(g.refunds.astype(float).sum()), "net_sales": round(g.net_sales.astype(float).sum(), 2)}
        if (g["items"] != "").all():
            row["items"] = int(g["items"].astype(float).sum())
        mix = {}
        for x in g.payment_mix:
            for k, v in json.loads(x).items():
                mix[k] = mix.get(k, 0) + v
        if row["orders"]:
            row["cod_share_pct"] = round(100 * mix.get("Cash on Delivery", 0) / row["orders"], 1)
        old = sm[sm.month == month]
        base = old.iloc[0].to_dict() if len(old) else {c: "" for c in sm.columns}
        base.update({k: str(v) for k, v in row.items()})
        merge_rows(sm_path, pd.DataFrame([base]), ["month"])
        done.append(f"{month} ({g.date.min()[8:]}-{g.date.max()[8:]})")
    return ", ".join(done) or "no full month"


def fetch(root: Path, conn: dict, today: date, since: date | None = None) -> dict:
    cfg = (conn.get("store") or {}).get("metabase")
    if not cfg:
        return {"skipped": "no store.metabase in connections.yaml"}
    keys = connections.env(root)
    d = read(root / "inputs" / "store_daily.csv")
    last = date.fromisoformat(d.date.max()) if d is not None and not d.empty else today - timedelta(days=28)
    start = since or (last - timedelta(days=REREAD_DAYS))  # late orders, cancellations and refunds change recent days
    end = today - timedelta(days=1)
    if start > end:
        return {"skipped": "already up to date", "last_day": str(last)}
    try:
        payload = pull(cfg, keys, start, end, root=root)
    except PermissionError as e:
        return {"skipped": str(e)}
    (root / "metabase").mkdir(exist_ok=True)
    (root / "metabase" / f"pull_{today.isoformat()}.json").write_text(json.dumps(payload), encoding="utf-8")
    return {"window": [str(start), str(end)], **land(root, payload)}


BROWSER_JS = r"""(() => {
  const cfg = %(cfg)s, skuFrom = %(sku_from)s, days = [];
  for (let d = new Date(%(start)s + "T00:00:00Z"); d <= new Date(%(end)s + "T00:00:00Z"); d.setUTCDate(d.getUTCDate() + 1))
    days.push(d.toISOString().slice(0, 10));
  const skus = skuFrom ? days.filter(x => x > skuFrom) : [];
  const q = async (dc, card, day) => {
    const body = {parameters: [{id: cfg.date_param, type: "date/range", value: day + "~" + day,
                  target: ["dimension", ["template-tag", "date_range"]]}]};
    for (let i = 0; i < 3; i++) {
      const r = await fetch(`/api/dashboard/${cfg.dashboard}/dashcard/${dc}/card/${card}/query`,
        {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
      const j = await r.json().catch(() => ({}));
      if (j.data) return j.data.rows;
      if (r.status === 401 || r.status === 403) throw new Error("not signed in to Metabase in this browser");
    }
    throw new Error(`card ${card} on ${day} failed 3 times`);
  };
  const st = window.__aibPull = {done: false, error: null, progress: 0, total: days.length, payload: {daily: [], sku_lines: [], sku_from: skuFrom}};
  const C = cfg.cards, custom = cfg.custom_label || "Custom Made";
  const one = async (day) => {
    const [a, b, c] = await Promise.all([q(...C.sales_by_type, day), q(...C.orders_by_payment, day), q(...C.refunds, day)]);
    const pay = Object.fromEntries(b.map(r => [r[0], r[1]]));
    st.payload.daily.push([day, a.reduce((s, r) => s + (r[1] || 0), 0), b.reduce((s, r) => s + (r[1] || 0), 0),
      a.filter(r => r[0] === custom).reduce((s, r) => s + (r[1] || 0), 0), (c[0] && c[0][0]) || 0, pay,
      a.reduce((s, r) => s + (r[3] || 0), 0)]);
    if (skus.includes(day)) for (const [dc, card] of (C.sku_lines || []))
      for (const r of await q(dc, card, day)) st.payload.sku_lines.push([day, r[2], String(r[1]).split(",")[0], r[4], r[0], String(r[3] || "").trim()]);
    st.progress++;
  };
  (async () => {
    try { const list = days.slice(); const run = async () => { while (list.length) await one(list.shift()); };
          await Promise.all(Array.from({length: 8}, run));
          st.payload.daily.sort((x, y) => x[0] < y[0] ? -1 : 1); st.payload.sku_lines.sort((x, y) => x[0] < y[0] ? -1 : 1); }
    catch (e) { st.error = String(e.message || e); }
    st.done = true;
  })();
  return "started " + days.length + " days";
})()"""


def browser_js(conn: dict, root: Path, since: date | None, until: date | None, skus: bool = True) -> str:
    cfg = (conn.get("store") or {}).get("metabase")
    if not cfg:
        raise SystemExit("no store.metabase in connections.yaml")
    d = read(root / "inputs" / "store_daily.csv")
    last = date.fromisoformat(d.date.max()) if d is not None and not d.empty else date.today() - timedelta(days=28)
    start, end = since or (last - timedelta(days=REREAD_DAYS)), until or (date.today() - timedelta(days=1))
    ol = read(root / "inputs" / "order_lines.csv")
    export_last = ""
    if ol is not None and not ol.empty:
        export_last = str(ol.loc[~ol.order_id.astype(str).str.startswith("mb-"), "order_ts"].max())[:10]
    return BROWSER_JS % {"cfg": json.dumps({k: cfg[k] for k in ("dashboard", "date_param", "cards", "custom_label") if k in cfg}),
                         "start": json.dumps(start.isoformat()), "end": json.dumps(end.isoformat()),
                         "sku_from": json.dumps((export_last or "0000") if skus else "")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.connect.metabase")
    ap.add_argument("brand_folder")
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--from-json")
    ap.add_argument("--browser-js", action="store_true")
    ap.add_argument("--no-skus", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.brand_folder).resolve()
    if a.check:
        res = check(root, connections.load(root))
        print(json.dumps(res, indent=2, default=str))
        return 0 if res.get("ok") else 1
    if a.browser_js:
        print(browser_js(connections.load(root), root, date.fromisoformat(a.since) if a.since else None,
                         date.fromisoformat(a.until) if a.until else None, skus=not a.no_skus))
        return 0
    if a.from_json:
        res = land(root, json.loads(Path(a.from_json).read_text(encoding="utf-8")))
    else:
        res = fetch(root, connections.load(root), date.today(), date.fromisoformat(a.since) if a.since else None)
    print(json.dumps(res, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
