"""PRD 27: bottleneck analysis (core/engine/bottleneck.py). A synthetic store, one scenario per branch of the tree:
the path must end on the lever that was changed, its cause must hold, every split must add up exactly."""

from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path

import pytest

from core.console import desk_routes
from core.engine import bottleneck as B

END = date(2026, 12, 14)
TODAY = date(2026, 12, 20)
NOW0 = END - timedelta(days=6)          # the "now" week is NOW0..END; the week before is NOW0-7..END-7


def base(day: date) -> dict:
    return {"sessions": 2000, "view": 0.5, "atc": 0.2, "co": 0.6, "buy": 0.7, "disc": 0.0, "spend": 1000.0, "cpm": 100.0,
            "ctr": 0.02, "multi": 0.25, "returning": 0.3, "freq": 1.2, "ship": 0.0}


def write_brand(root: Path, tweak=None, days: int = 420, ga4: bool = True, meta: bool = True, stockout: bool = False,
                orders_file: bool = True) -> Path:
    inp = root / "inputs"
    (inp / "ga4").mkdir(parents=True, exist_ok=True)
    (root / "meta").mkdir(parents=True, exist_ok=True)
    orders, lines, traffic, funnel, mrows, stock = [], [], [], [], [], []
    pool: list[str] = []
    oid = 1000
    start = END - timedelta(days=days - 1)
    for k in range(days):
        day = start + timedelta(days=k)
        p = base(day)
        if tweak:
            p.update(tweak(day, p) or {})
        s = p["sessions"]
        n = int(round(s * p["view"] * p["atc"] * p["co"] * p["buy"]))
        for i in range(n):
            oid += 1
            if pool and (i % 10) < p["returning"] * 10:
                cid = pool[(oid * 7) % len(pool)]
            else:
                cid = f"c{oid}"
                pool.append(cid)
            units = 2 if (i % 100) < p["multi"] * 100 else 1
            sku, price = ("A", 50.0) if i % 2 == 0 else ("B", 30.0)
            gross = units * price
            disc = round(gross * p["disc"], 2) if (i % 10) < 6 else 0.0
            ship = p["ship"]
            ts = f"{day.isoformat()}T12:{i % 60:02d}:00+05:30"
            orders.append({"order_id": oid, "order_name": f"#{oid}", "created_at": ts, "payment_mode": "prepaid",
                           "gross_total": round(gross - disc + ship, 2), "subtotal": round(gross - disc, 2), "discounts": disc, "tax": 0.0,
                           "shipping_collected": ship, "refunded": 0.0, "cancelled": False, "financial_status": "paid",
                           "fulfillment_status": "fulfilled", "state": "Goa", "pincode": "403001", "products": f"{sku} x {units}",
                           "units": units, "owner_test": False, "excluded_reason": "", "tags": ""})
            lines.append({"order_id": oid, "line_id": 1, "customer_id": cid, "order_ts": ts.replace("T", " ")[:19], "sku": sku,
                          "product_name": f"Product {sku}", "product_group": "", "product_type": "", "quantity": units,
                          "price": round(gross - disc, 2), "discount": disc, "payment_mode": "prepaid", "status": "delivered",
                          "returned": False, "refund": 0.0, "utm_source": "facebook" if i % 3 else "", "utm_medium": "paid" if i % 3 else "",
                          "utm_campaign": "", "utm_content": ""})
        meta_s = round(s * 0.6)
        traffic.append({"date": day.isoformat(), "source_medium": "facebook / paid", "channel": "meta_paid", "is_meta_paid": True,
                        "sessions": meta_s, "purchases": round(n * 0.6)})
        traffic.append({"date": day.isoformat(), "source_medium": "(direct) / (none)", "channel": "direct", "is_meta_paid": False,
                        "sessions": s - meta_s, "purchases": n - round(n * 0.6)})
        v = s * p["view"]
        a = v * p["atc"]
        c = a * p["co"]
        funnel.append({"date": day.isoformat(), "device": "mobile", "sessions": s, "view_item": round(v), "add_to_cart": round(a),
                       "begin_checkout": round(c), "purchase": n})
        imp = p["spend"] / p["cpm"] * 1000
        mrows.append({"date_start": day.isoformat(), "date_stop": day.isoformat(), "spend": p["spend"], "impressions": round(imp),
                      "link_clicks": round(imp * p["ctr"]), "landing_page_views": round(imp * p["ctr"] * 0.8), "add_to_cart": 0,
                      "initiate_checkout": 0, "purchases": n, "purchase_value": n * 60.0, "frequency": p["freq"]})
        for sku in ("A", "B"):
            zero = stockout and sku == "A" and day >= NOW0
            stock.append({"date": day.isoformat(), "sku": sku, "on_hand": 0 if zero else 500})

    def dump(path: Path, rows: list[dict]) -> None:
        with path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)

    if orders_file:
        dump(inp / "orders.csv", orders)
    dump(inp / "order_lines.csv", lines)
    dump(inp / "stock_history.csv", stock)
    if ga4:
        dump(inp / "ga4" / "traffic_daily.csv", traffic)
        dump(inp / "ga4" / "funnel_daily.csv", funnel)
    if meta:
        dump(root / "meta" / "insights_account_daily.csv", mrows)
    return root


def now_window(day: date) -> bool:
    return day >= NOW0


def run(root: Path, **kw) -> dict:
    B._CACHE.clear()
    B._RESULT.clear()
    return B.analyse(root, today=TODAY, **kw)


def walk_nodes(n: dict):
    yield n
    for k in n["children"]:
        yield from walk_nodes(k)


def test_every_split_adds_up_to_its_parent(tmp_path):
    root = write_brand(tmp_path, lambda d, p: {"sessions": 1500, "atc": 0.17, "disc": 0.1} if now_window(d) else None)
    res = run(root)
    for n in walk_nodes(res["tree"]):
        if n["children"] and n["kind"] in ("sum", "product"):
            assert sum(k["impact"] for k in n["children"]) == pytest.approx(n["impact"], abs=0.5), n["id"]
    assert res["tree"]["impact"] == pytest.approx(res["headline"]["net"]["change"], abs=0.01)


def test_conversion_drop_from_a_stockout_walks_to_add_to_cart_and_names_the_stockout(tmp_path):
    root = write_brand(tmp_path, lambda d, p: {"atc": 0.12} if now_window(d) else None, stockout=True)
    res = run(root)
    assert res["mode"] == "fall"
    assert res["path"][:4] == ["net", "gross", "cvr", "cvr_atc"]
    bn = res["bottleneck"]
    assert bn["id"] == "cvr_atc"
    first = bn["hypotheses"][0]
    assert first["id"] == "stockout" and first["verdict"] == "holds" and "Product A" in first["reason"]
    assert bn["best"] == "stockout"


def test_spend_cut_walks_through_meta_sessions_to_spend(tmp_path):
    root = write_brand(tmp_path, lambda d, p: {"spend": 500.0, "sessions": 1400} if now_window(d) else None)
    res = run(root)
    assert res["path"] == ["net", "gross", "sessions", "src_meta", "meta_clicks", "meta_spend"]
    hy = {h["id"]: h for h in res["bottleneck"]["hypotheses"]}
    assert hy["spend_cut"]["verdict"] == "holds"
    assert {"spend_cut", "spend_results", "sale_over"} <= set(hy), "spend gets three causes, each checked"
    assert hy["sale_over"]["verdict"] in ("killed", "cant")   # no sale ended in this brand


def test_discount_spread_is_judged_as_a_rate_of_gross_sales(tmp_path):
    root = write_brand(tmp_path, lambda d, p: {"disc": 0.3} if now_window(d) else None)
    res = run(root)
    assert res["path"] == ["net", "disc"]
    disc = next(k for k in res["tree"]["children"] if k["id"] == "disc")
    assert disc["fmt"] == "pct" and disc["now"] > disc["before"]
    assert res["bottleneck"]["hypotheses"][0]["id"] == "code"
    assert "pts)" in res["sentence"], "a share of gross sales moves in points, not percent of a percent"


def test_sales_growing_with_flat_discount_rate_is_not_a_drag(tmp_path):
    # more sessions, same 10% discount on every order: discounts rise in money but not as a rate, so no drag
    root = write_brand(tmp_path, lambda d, p: {"disc": 0.1, "sessions": 2600 if now_window(d) else 2000})
    res = run(root)
    assert res["tree"]["pct"] > 0
    assert res["mode"] == "none" and res["bottleneck"] is None
    assert res["drivers"][:3] == ["net", "gross", "sessions"]


def test_seasonal_when_last_year_fell_the_same_way(tmp_path):
    def tw(d, p):
        in_now = d >= NOW0 or (NOW0 - timedelta(days=B.LY) <= d <= END - timedelta(days=B.LY))
        return {"sessions": 1500} if in_now else None
    res = run(write_brand(tmp_path, tw))
    assert res["headline"]["season"]["verdict"] == "seasonal"
    sess = next(n for n in walk_nodes(res["tree"]) if n["id"] == "sessions")
    assert sess["season"]["verdict"] == "seasonal"


def test_structural_when_last_year_was_flat(tmp_path):
    res = run(write_brand(tmp_path, lambda d, p: {"sessions": 1500} if now_window(d) else None))
    assert res["headline"]["season"]["verdict"] == "structural"


def test_new_customers_drive_the_fall(tmp_path):
    res = run(write_brand(tmp_path, lambda d, p: {"sessions": 1300, "returning": 0.6} if now_window(d) else None))
    assert res["headline"]["drove"] == "new"
    assert res["split"]["new"]["change"] < res["split"]["returning"]["change"]


def test_no_sessions_splits_orders_by_meta_clicks_and_orders_per_click(tmp_path):
    root = write_brand(tmp_path, lambda d, p: {"buy": 0.45} if now_window(d) else None, ga4=False)
    # every order from one source: no UTMs
    lines = (root / "inputs" / "order_lines.csv").read_text(encoding="utf-8").replace(",facebook,paid,", ",,,")
    (root / "inputs" / "order_lines.csv").write_text(lines, encoding="utf-8")
    res = run(root)
    assert res["sources"]["sessions"] is False
    assert res["path"] == ["net", "gross", "orders", "opc"]
    ids = [n["id"] for n in walk_nodes(res["tree"])]
    assert "meta_clicks" in ids and "meta_cpm" in ids


def test_lines_only_store_gives_the_same_net_sales_as_orders_file(tmp_path):
    a = run(write_brand(tmp_path / "a"))
    b = run(write_brand(tmp_path / "b", orders_file=False))
    assert a["headline"]["net"]["now"] == pytest.approx(b["headline"]["net"]["now"], rel=1e-9)


def test_python_loader_matches_duckdb(tmp_path):
    root = write_brand(tmp_path, lambda d, p: {"disc": 0.2} if now_window(d) else None)
    d1, d2 = B.Data(), B.Data()
    d1.orders_path = d2.orders_path = root / "inputs" / "orders.csv"
    d1.lines_path = d2.lines_path = root / "inputs" / "order_lines.csv"
    B._orders_duck(d1, root / "inputs")
    B._orders_py(d2, root / "inputs")
    assert d1.orders.keys() == d2.orders.keys()
    for day in d1.orders:
        for seg, v in d1.orders[day].items():
            for k, x in v.items():
                assert d2.orders[day][seg][k] == pytest.approx(x), (day, seg, k)


def test_one_fix_at_a_time(tmp_path):
    root = write_brand(tmp_path, lambda d, p: {"atc": 0.12} if now_window(d) else None, stockout=True)
    res = run(root)
    bn = res["bottleneck"]
    out = B.track(root, bn["id"], "stockout", today=TODAY)
    assert out["fix"]["check_on"] == (TODAY + timedelta(days=7)).isoformat()
    with pytest.raises(ValueError, match="One change at a time"):
        B.track(root, bn["id"], "stockout", today=TODAY)
    assert run(root)["fix"]["hypothesis"] == "stockout"
    B.stop(root, today=TODAY)
    assert run(root)["fix"] is None
    with pytest.raises(ValueError, match="changed since"):
        B.track(root, "meta_cpm", "fatigue", today=TODAY)


def test_not_ready_without_orders(tmp_path):
    res = B.analyse(tmp_path, today=TODAY)
    assert res["ready"] is False and "orders" in res["reason"].lower()


def test_routes_are_registered():
    desk_routes.load()
    assert "desk/bottleneck" in desk_routes.GET
    assert desk_routes.post_role("desk/bottleneck/track") == "editor"
    assert desk_routes.post_role("desk/bottleneck/stop") == "editor"
