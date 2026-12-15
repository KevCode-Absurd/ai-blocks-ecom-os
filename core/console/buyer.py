"""Read-only buying reports built from the brand's warehouse and existing decision records."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

from core.console import api, controls, manager
from core.engine import compare_range

FIELDS = (*manager.SUMS, "initiate_checkout")
AGGREGATES = ", ".join(f"CAST(sum({key}) AS DOUBLE) {key}" for key in FIELDS)
MIN_PURCHASES = 20  # Review cue, not a statistical or publishing gate.
SETTLE_DAYS = 2  # Recent-day warning buffer, not a claimed Meta attribution window.
REVIEW_DAYS = 7
VIEWS = {"review", "diagnose", "plan", "creative", "commerce", "followup"}


def _records(con, sql, args=()):
    cursor = con.execute(sql, args)
    keys = [column[0] for column in cursor.description]
    return [dict(zip(keys, row)) for row in cursor.fetchall()]


def _dates(frm, to):
    try:
        start, end = date.fromisoformat(frm), date.fromisoformat(to)
    except (TypeError, ValueError):
        raise ValueError("Choose a valid report date range.") from None
    if start > end:
        raise ValueError("The start date must come before the end date.")
    return start, end


def _coverage(con, start, end, level="account", entity=None, setting=None):
    settings = _records(con, """
        SELECT attribution_setting AS setting, count(DISTINCT date) AS days,
               min(date) AS first, max(date) AS last,
               count(DISTINCT date) FILTER (WHERE is_promo_day) AS sale_days, count(*) AS rows
        FROM main.meta_daily_insights WHERE level=? AND date BETWEEN ? AND ?
          AND (? IS NULL OR CAST(entity_id AS VARCHAR)=?)
        GROUP BY 1 ORDER BY last DESC, rows DESC, setting
    """, [level, start, end, entity, entity])
    if setting is not None:
        selected = next((r for r in settings if r["setting"] == setting), None)
    elif level == "account":
        selected = settings[0] if len(settings) == 1 else next((r for r in settings if r["setting"] == "default"), None)
    else:
        selected = settings[0] if settings else None
    return {"setting": selected["setting"] if selected else None, "settings": sorted(r["setting"] for r in settings),
            "days": selected["days"] if selected else 0, "expected": (end - start).days + 1,
            "first": selected["first"] if selected else None, "last": selected["last"] if selected else None,
            "sale_days": selected["sale_days"] if selected else None}


def _latest(con):
    return con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()[0]


def _store(con, start, end):
    row = _records(con, """
        SELECT count(*) AS days, max(date) AS data_to, sum(revenue) AS revenue,
               sum(gross_profit) AS contribution_before_ads
        FROM safe.orders_daily WHERE date BETWEEN ? AND ?
    """, [start, end])[0]
    row["revenue"] = api._num(row["revenue"])
    row["contribution_before_ads"] = api._num(row["contribution_before_ads"])
    return row


def _margin(con, start, end):
    # The fallback model is revenue-only. Keep cost-based evidence unavailable in that mode.
    supported = con.execute("""
        SELECT count(*) FILTER (WHERE margin_mode IN ('POAS_EXACT', 'POAS_ESTIMATED')),
               count(*) FILTER (WHERE margin_mode = 'ROAS_MER_FALLBACK')
        FROM main.orders_enriched WHERE order_date BETWEEN ? AND ?
    """, [start, end]).fetchone()
    if not supported[0] or supported[1]:
        return None
    _, ratio = api._gp_ratio(con, start, end)
    return ratio


def _economics(metrics, margin):
    if margin is None or metrics.get("purchase_value") is None or metrics.get("spend") is None:
        return {}
    contribution = metrics["purchase_value"] * margin
    return {"profit_after_ads": api._num(contribution - metrics["spend"]),
            "profit_per_ad_rupee": api._num(api._div(contribution, metrics["spend"])),
            "profit_break_even_cpa": api._num(api._div(contribution, metrics.get("purchases")))}


def _metrics(con, start, end, setting, level, entity=None):
    if setting is None:
        return {}
    rows = _records(con, f"""
        SELECT {AGGREGATES}, count(DISTINCT date) AS days
        FROM main.meta_daily_insights
        WHERE level=? AND date BETWEEN ? AND ? AND attribution_setting=?
          AND (? IS NULL OR CAST(entity_id AS VARCHAR)=?)
    """, [level, start, end, setting, entity, entity])
    if not rows[0]["days"]:
        return {}
    row = rows[0]
    return {**manager.derive(row), "days": row["days"], "initiate_checkout": row["initiate_checkout"]}


def _funnel(current, before):
    stages = (
        ("View → click", "impressions", "link_clicks", "Inspect the creative and audience fit."),
        ("Click → landing page", "link_clicks", "landing_page_views", "Check the destination URL and mobile page load."),
        ("Landing page → cart", "landing_page_views", "add_to_cart", "Review the product page, price and offer."),
        ("Cart → checkout", "add_to_cart", "initiate_checkout", "Check the cart, discount and shipping experience."),
        ("Checkout → purchase", "initiate_checkout", "purchases", "Check payment, shipping and purchase tracking."),
    )
    out = []
    for label, denominator, numerator, next_step in stages:
        c, p = current.get(denominator), before.get(denominator)
        x, y = current.get(numerator), before.get(numerator)
        rate = lambda n, d: n / d if n is not None and d else None
        cr, pr = rate(x, c), rate(y, p)
        # Attributed event counts need not be a nested cohort. Flag ratios above one as non-comparable.
        usable = bool(c and p and min(c, p) >= 20 and cr is not None and pr and cr <= 1 and pr <= 1)
        out.append({"label": label, "current": cr, "previous": pr, "volume": c,
                    "change": (cr / pr - 1) if usable else None, "next_step": next_step})
    return out


def _events(con, before, end, entity=None):
    sales = _records(con, """
        SELECT event_name AS name, start_date AS start, end_date AS "end" FROM main.sales_calendar
        WHERE status='confirmed' AND is_sale AND start_date <= ? AND end_date >= ?
        ORDER BY start_date LIMIT 10
    """, [end, before])
    changes = _records(con, """
        SELECT CAST(event_time AS DATE) AS day, event_type AS type, object_name AS name
        FROM main.meta_activity_log
        WHERE CAST(event_time AS DATE) BETWEEN ? AND ?
          AND regexp_matches(lower(event_type), 'budget|status|targeting|adset|launch|creative|create')
          AND (? IS NULL OR lower(object_name)=lower(?))
        ORDER BY event_time DESC LIMIT 10
    """, [before, end, entity, entity])
    return {"sales": sales, "activity": changes}


def _entities(con):
    out = {}
    for level, (table, id_column, name_column, parent) in manager.LEVELS.items():
        relation = f"CAST({parent} AS VARCHAR)" if parent else "NULL"
        budget = "try_cast(daily_budget AS DOUBLE)" if level != "ad" else "NULL"
        for row in _records(con, f"""
            SELECT CAST({id_column} AS VARCHAR) AS id, {name_column} AS name, {relation} AS parent,
                   CAST(campaign_id AS VARCHAR) AS campaign_id, effective_status AS effective, {budget} AS budget
            FROM {table}
        """):
            out[(level, row["id"])] = {**row, "level": level}
    return out


def _review(root, con, entities, last, coverage, money):
    recommendations = manager.recommendations(root, con)
    muted = manager._muted(root)
    ranked = []
    for (level, entity_id), entity in entities.items():
        rec = recommendations.get((level, entity_id))
        if not rec or (level, entity_id, rec["verdict"]) in muted or entity["effective"] != "ACTIVE":
            continue
        public_rec = dict(rec) if money else {k: v for k, v in rec.items() if k not in {"why", "means", "pause_bar"}}
        ranked.append({**entity, "rec": public_rec})
    # Keep one actionable recommendation per branch when a parent change would overlap its child.
    parent_actions = {(r["level"], r["id"]) for r in ranked if r["rec"]["action"]}
    kept = [r for r in ranked if not (r["level"] != "campaign" and ("campaign", r["campaign_id"]) in parent_actions)
            and not (r["level"] == "ad" and ("adset", r["parent"]) in parent_actions)]
    kept.sort(key=lambda r: (not bool(r["rec"]["action"]), -(r["rec"].get("spend_window") or 0), r["level"], r["id"]))
    items = kept[:20]
    basis = recommendations.get("_basis")
    days = (basis or {}).get("window_days") or REVIEW_DAYS
    for r in items:
        end = date.fromisoformat(r["rec"]["evidence_to"]) if r["rec"].get("evidence_to") else last
        start = end - timedelta(days=days - 1)
        v = _coverage(con, start, end, r["level"], r["id"], setting=r["rec"].get("evidence_attribution"))
        comparable = v["setting"] is not None and v["days"] == v["expected"]
        observed = _metrics(con, start, end, v["setting"], r["level"], r["id"]) if v["setting"] else {}
        r.update(purchases=observed.get("purchases"), sample="limited" if (observed.get("purchases") or 0) < MIN_PURCHASES else "observed",
                 incomplete_evidence=not comparable)
    return {"items": items, "shown": len(items), "total": len(kept), "grouped": len(ranked) - len(kept),
            "basis": basis, "mode": manager.mode(root), "sample_purchases": MIN_PURCHASES,
            "mixed_attribution": len(coverage["settings"]) > 1}


def _diagnose(con, start, end, coverage, entities, level, entity_id, money, vs="previous", cmp_from=None, cmp_to=None):
    rng = compare_range.spec(start, end, vs, cmp_from, cmp_to)
    previous_start, previous_end = rng.cmp_start, rng.cmp_end
    setting = coverage["setting"]
    prior = _coverage(con, previous_start, previous_end, level, entity_id, setting=setting)
    # no Meta rows at all in the compare window (often last year, before the account ran): no data, not zeros
    previous_empty = not prior["settings"]
    comparable = setting is not None and prior["setting"] == setting
    current = _metrics(con, start, end, setting, level, entity_id)
    previous = _metrics(con, previous_start, previous_end, setting, level, entity_id) if comparable else {}
    if money:
        current.update(_economics(current, _margin(con, start, end)))
        if previous:
            previous.update(_economics(previous, _margin(con, previous_start, previous_end)))
    stages = _funnel(current, previous)
    full_comparison = comparable and coverage["days"] == coverage["expected"] and prior["days"] == prior["expected"]
    candidates = [s for s in stages if s["change"] is not None and s["change"] <= -0.1] if full_comparison else []
    entity = entities.get((level, entity_id)) if entity_id else None
    return {"current": current, "previous": previous, "previous_from": previous_start, "previous_to": previous_end,
            "vs": rng.mode, "previous_empty": previous_empty, "previous_coverage": prior, "same_attribution": comparable, "complete_comparison": full_comparison,
            "funnel": stages, "focus": min(candidates, key=lambda r: r["change"], default=None),
            "events": _window_events(con, (previous_start, previous_end), (start, end), entity["name"] if entity else None)}


def _window_events(con, before, now, entity=None):
    """Sales and Meta changes in both windows. Next to each other (the previous period): one span. Apart (last year,
    a custom range): each window on its own, so a year between them does not crowd out the ten rows."""
    (a, b), (c, d) = sorted([before, now])
    if c <= b + timedelta(days=1):
        return _events(con, a, max(b, d), entity)
    one, two = _events(con, a, b, entity), _events(con, c, d, entity)
    return {"sales": one["sales"] + two["sales"], "activity": two["activity"] + one["activity"]}   # sales oldest first, changes newest first


def _plan(root, con, start, end, coverage, entities, money):
    setting = coverage["setting"]
    margin = _margin(con, start, end) if money else None
    r = _records(con, f"""
        SELECT CAST(entity_id AS VARCHAR) AS id, {AGGREGATES}
        FROM main.meta_daily_insights WHERE level='campaign' AND date BETWEEN ? AND ? AND attribution_setting=?
        GROUP BY 1 ORDER BY spend DESC NULLS LAST
    """, [start, end, setting]) if setting else []
    by_id = {row["id"]: row for row in r}
    eligible = [e for (level, _), e in entities.items() if level == "campaign" and e["effective"] == "ACTIVE" and (e["budget"] or 0) > 0]
    items = []
    for e in eligible:
        row = by_id.get(e["id"]) or {}
        metrics = manager.derive(row)
        items.append({"id": e["id"], "name": e["name"], "budget": e["budget"], "spend": metrics["spend"],
                      "purchases": metrics["purchases"], **_economics(metrics, margin)})
    from core.engine import pacing
    spend = pacing.pacing(root)["spend"]
    return {"items": sorted(items, key=lambda r: (-(r["spend"] or 0), r["id"])),
            "pacing": {k: spend.get(k) for k in ("target", "to_date", "projected", "state")},
            "eligible_estimate": len(coverage["settings"]) == 1 and coverage["days"] == coverage["expected"],
            "minimum_purchases": MIN_PURCHASES}


def _creative(con, start, end, coverage):
    setting = coverage["setting"]
    if not setting:
        return {"formats": [], "ads": []}
    length = end - start + timedelta(days=1)
    previous_start = start - length
    prior = _coverage(con, previous_start, start - timedelta(days=1), "ad", setting=setting)
    rows = _records(con, f"""
        WITH insights AS (
            SELECT CAST(entity_id AS VARCHAR) AS id, any_value(entity_name) AS name,
                   date >= ? AS present, {AGGREGATES}
            FROM main.meta_daily_insights
            WHERE level='ad' AND date BETWEEN ? AND ? AND attribution_setting=?
            GROUP BY 1, 3
        ),
        formats AS (SELECT ad_id, max(nullif(format, '')) AS format FROM main.meta_creatives GROUP BY 1)
        SELECT i.*, coalesce(f.format, 'Unknown') AS format
        FROM insights i LEFT JOIN formats f ON i.id=f.ad_id
    """, [start, previous_start, end, setting])
    before = {r["id"]: r for r in rows if not r["present"]}
    groups = {}
    ads = []
    for row in (r for r in rows if r["present"] and r["spend"]):
        actual = manager.derive(row)
        prior_row = before.get(row["id"]) if setting == prior["setting"] else None
        old = manager.derive(prior_row) if prior_row else {}
        c, p = actual["ctr"], old.get("ctr")
        enough = bool(p and c is not None and min(row["link_clicks"] or 0, (prior_row or {}).get("link_clicks") or 0) >= 20)
        ads.append({"id": row["id"], "name": row["name"], "format": row["format"], **actual,
                    "ctr_change": (c / p - 1) if enough else None,
                    "delivery_softened": bool(enough and c / p <= 0.8 and actual["cpm"] and old.get("cpm")
                                              and actual["cpm"] >= old["cpm"] * 1.1)})
        bucket = groups.setdefault(row["format"], {"ads": 0, "spend": 0, "purchases": 0, "purchase_value": 0})
        bucket["ads"] += 1
        for key in ("spend", "purchases", "purchase_value"):
            bucket[key] += row[key] or 0
    return {"formats": sorted([{"format": k, **v, "roas": api._num(api._div(v["purchase_value"], v["spend"]))}
                                for k, v in groups.items()], key=lambda r: -r["spend"]),
            "ads": sorted(ads, key=lambda r: (not r["delivery_softened"], -r["spend"]))[:25]}


def _commerce(root, con, start, end, money):
    from core.engine import stock
    sales = _events(con, start, end)["sales"]
    source = stock.source(root)
    inventory = {"configured": False}
    if source["route"] != "none" and source["path"].exists():
        current = stock.stock(root)
        inventory = {k: current.get(k) for k in ("configured", "counts", "stock_updated", "as_of")}
        trusted = [a for a in (current.get("ads") or []) if str(a.get("how", "")).startswith(
            ("your map", "orders from this ad", "orders from its campaign")) and (a.get("share_low") or a.get("share_sold_out"))]
        inventory["ads"] = [{k: ad.get(k) for k in ("ad_name", "ad_id", "how", "share_low", "share_sold_out")} for ad in trusted[:10]]
    groups = _records(con, """
        SELECT coalesce(nullif(product_group,''), 'Unclassified') AS name, count(DISTINCT order_id) AS orders,
               count(DISTINCT order_id) FILTER (WHERE returned OR coalesce(refund,0)>0) AS returned_orders,
               CAST(sum(net_revenue) AS DOUBLE) AS revenue,
               CAST(sum(gross_profit) FILTER (WHERE margin_mode != 'ROAS_MER_FALLBACK') AS DOUBLE) AS gross_profit
        FROM main.orders_enriched
        WHERE order_date BETWEEN ? AND ? AND coalesce(source_system,'') NOT ILIKE '%simulat%'
        GROUP BY 1 HAVING count(DISTINCT order_id) >= 5 ORDER BY revenue DESC NULLS LAST LIMIT 12
    """, [start, end])
    cohort = _records(con, """
        WITH orders AS (
            SELECT order_id, max(customer_key) AS customer, min(order_date) AS day,
                   count(DISTINCT try_cast(utm_campaign AS BIGINT)) FILTER (
                       WHERE lower(utm_source) IN ('facebook','instagram','fb','ig','meta')
                         AND lower(utm_medium) IN ('paid','paid_social','cpc','ppc','cpm')
                         AND try_cast(utm_campaign AS BIGINT) IN (SELECT try_cast(campaign_id AS BIGINT) FROM raw.meta_campaigns)
                   ) = 1 AS paid_meta
            FROM main.orders_enriched WHERE order_date <= ? AND coalesce(source_system,'') NOT ILIKE '%simulat%'
              AND lower(coalesce(status,'')) NOT IN ('cancelled','canceled','failed','pending')
            GROUP BY 1 HAVING count(DISTINCT customer_key) <= 1
        ), first_seen AS (SELECT customer, min(day) AS first_day FROM orders GROUP BY 1)
        SELECT count(*) AS orders, count(o.customer) AS identified,
               count(DISTINCT o.customer) FILTER (WHERE f.first_day >= ?) AS first_seen,
               count(DISTINCT o.customer) FILTER (WHERE f.first_day = o.day AND o.paid_meta) AS paid_meta_first_seen,
               (SELECT min(day) FROM orders) AS history_from
        FROM orders o LEFT JOIN first_seen f USING(customer) WHERE o.day BETWEEN ? AND ?
    """, [end, start, start, end])[0]
    coverage = _coverage(con, start, end)
    history = cohort["history_from"]
    if (cohort["orders"] and cohort["identified"] >= 0.9 * cohort["orders"] and cohort["paid_meta_first_seen"] >= 5
            and history and history <= start - timedelta(days=90)
            and coverage["days"] == coverage["expected"] and len(coverage["settings"]) == 1):
        spend = _metrics(con, start, end, coverage["setting"], "account").get("spend")
        if spend and spend > 0:
            cohort["new_buyer_cac"] = api._num(spend / cohort["paid_meta_first_seen"])
    if cohort["first_seen"] < 5:
        cohort["first_seen"] = None
    del cohort["paid_meta_first_seen"]
    if not money:
        for group in groups:
            group.pop("gross_profit", None)
    return {"inventory": inventory, "sales": sales, "products": groups, "customers": cohort}


def _followups(root, con, last):
    items = []
    for t in controls.controls(root, limit=100):
        if t.get("mode") != "publish" or t.get("status") != "done" or not t.get("finished"):
            continue
        level, eid = t.get("level"), t.get("new_ad_id") if t.get("action") == "launch" else t.get("entity_id")
        if level not in manager.LEVELS or not str(eid).isdigit():
            continue
        try:
            applied = datetime.fromisoformat(t["finished"]).date()
        except (TypeError, ValueError):
            continue
        pre, before = applied - timedelta(days=REVIEW_DAYS), applied - timedelta(days=1)
        after, post = applied + timedelta(days=1), applied + timedelta(days=REVIEW_DAYS)
        review_on = post + timedelta(days=SETTLE_DAYS)
        if len(items) == 12:
            break
        c, p = _coverage(con, after, post), _coverage(con, pre, before)
        matched = c["setting"] is not None and p["setting"] == c["setting"] and c["days"] == p["days"] == REVIEW_DAYS
        ready = bool(last and last >= review_on)
        recorded = t.get("review") or {}
        before_metrics = _metrics(con, pre, before, p["setting"], level, eid) if p["days"] == REVIEW_DAYS else {}
        after_metrics = _metrics(con, after, post, c["setting"], level, eid) if ready and matched else {}
        items.append({"id": t["ticket_id"], "name": t["entity_name"], "action": t["action"], "applied": applied,
                      "review_on": review_on, "state": "ready" if ready and matched else ("missing data" if ready else "waiting"),
                      "before": before_metrics, "after": after_metrics, "before_from": pre, "before_to": before, "after_from": after,
                      "after_to": post, "expected": recorded.get("expected"), "profit_rollback_roas": recorded.get("profit_rollback_roas"),
                      "other_changes": len([e for e in _events(con, after, post, t["entity_name"])["activity"]]),
                      "readback": bool(((t.get("receipt") or {}).get("readback") or {}).get("ok"))})
    return items


def report(root: Path, frm: str, to: str, view="review", level="account", entity_id=None, include_profit=True,
           vs="previous", cmp_from=None, cmp_to=None):
    """vs, cmp_from, cmp_to (diagnose only): compare with the previous period (default), the same period last year
    or a custom range (core/engine/compare_range.py)."""
    if view not in VIEWS or level not in {"account", *manager.LEVELS}:
        raise ValueError("Choose a buying desk view and a valid ad level.")
    if (level == "account" and entity_id) or (level != "account" and not str(entity_id).isdigit()):
        raise ValueError("Select a valid campaign, ad set or ad.")
    start, end = _dates(frm, to)
    con = api._ro(root)
    try:
        latest = _latest(con)
        coverage_level = {"diagnose": level, "plan": "campaign", "creative": "ad"}.get(view, "account")
        current = _coverage(con, start, end, coverage_level, entity_id if view == "diagnose" else None)
        store = _store(con, start, end)
        store_latest = con.execute("SELECT max(date) FROM safe.orders_daily").fetchone()[0]
        overview = {"from": start, "to": end, "meta_to": latest, "store_to": store_latest,
                    "coverage": current, "store": store if include_profit else {"days": store["days"]},
                    "settling": bool(latest and end > latest - timedelta(days=SETTLE_DAYS)), "settle_days": SETTLE_DAYS,
                    "meta_age_days": max(0, (date.today() - latest).days) if latest else None}
        if view == "review":
            result = _review(root, con, _entities(con), latest, current, include_profit)
        elif view == "diagnose":
            result = _diagnose(con, start, end, current, _entities(con) if entity_id else {}, level, entity_id, include_profit,
                               vs, cmp_from, cmp_to)
        elif view == "plan":
            result = _plan(root, con, start, end, current, _entities(con), include_profit)
        elif view == "creative":
            result = _creative(con, start, end, current)
        elif view == "commerce":
            result = _commerce(root, con, start, end, include_profit)
        else:
            result = {"items": _followups(root, con, latest)}
        return {**overview, **result}
    finally:
        con.close()
