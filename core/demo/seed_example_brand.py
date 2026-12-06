"""Populate clients/example-brand with a compact, realistic 90-day synthetic D2C dataset.

Gives anyone who clones the repository an instant, turnkey, deletable end-to-end brand
showcasing every screen of AI Blocks D2C OS (Brand Overview, Morning Coffee, Campaign Structure,
Vector Space Simulator, Growth Lab MER/Fatigue/LTV, Multi-Agent Command, Control Plane, Profit & Costs).

Strictly 100% synthetic data; zero real client data or secrets.
Usage:
    python -m core.demo.seed_example_brand
"""

from __future__ import annotations

import math
import random
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

from core.memory import warehouse


def seed(root: Path | None = None) -> Path:
    repo = Path(__file__).resolve().parents[2]
    brand_dir = Path(root) if root else (repo / "clients" / "example-brand")
    (brand_dir / "config").mkdir(parents=True, exist_ok=True)

    # Rich workspace.yaml for example-brand
    ws = {
        "agent": "d2c-meta-media-buyer",
        "brand": "example-brand",
        "name": "Example D2C Brand (Demo)",
        "demo": True,
        "currency": "INR",
        "store_platform": "shopify",
        "store_url": "https://example-d2c-brand.example.com",
        "gross_margin": 0.56,
        "created": "2026-09-01",
    }
    (brand_dir / "workspace.yaml").write_text(yaml.safe_dump(ws, sort_keys=False), encoding="utf-8")

    # Seed clean tuning.yaml & mcp_servers.json
    tuning = {
        "guardrails": {
            "control_mode": "dry_run",
            "max_daily_spend_delta_pct": 20,
            "roas_kill_floor": 1.9,
            "max_auto_actions_per_day": 3,
            "require_simulator_positive": True,
            "pause_on_stockout_days": 5,
        }
    }
    (brand_dir / "config" / "tuning.yaml").write_text(yaml.safe_dump(tuning, sort_keys=False), encoding="utf-8")

    wh_path = brand_dir / "warehouse.duckdb"
    if wh_path.exists():
        wh_path.unlink()

    con = warehouse.connect(wh_path)
    warehouse.init_schema(con)

    rng = random.Random(20261206)
    end_day = date.today() - timedelta(days=1)
    n_days = 90
    start_day = end_day - timedelta(days=n_days - 1)

    # 6 realistic campaigns across TOF / MOF / BOF with winners, steady core, fatiguing ad, and a leak
    campaigns = [
        # (cid, cname, funnel, base_spend, base_roas, adsets)
        ("cmp_tof_hero", "TOF · Hero Collection Prospecting", "TOF", 14500, 4.35, [
            ("as_tof_broad", "Broad 25-44 Female", [
                ("ad_ugc_hook_01", "UGC 3s Problem-Solution Demo", "Video", 5500, 4.9, 0.36, 0.32, False),
                ("ad_founder_story", "Founder Craftsmanship Reel", "Video", 4800, 4.2, 0.31, 0.28, True),   # fatiguing
                ("ad_hero_static", "Hero Product Benefit Static", "Single Image", 4200, 3.8, 0.0, 0.0, False),
            ]),
        ]),
        ("cmp_tof_bundle", "TOF · Starter Bundle Scale", "TOF", 9800, 3.65, [
            ("as_tof_lal", "Lookalike 2% Repeat Buyers", [
                ("ad_bundle_car", "3-Step Routine Carousel", "Carousel", 5400, 4.1, 0.0, 0.0, False),
                ("ad_unbox_vid", "Customer Unboxing UGC", "Video", 4400, 3.15, 0.29, 0.24, True),            # fatiguing
            ]),
        ]),
        ("cmp_mof_social", "MOF · Social Proof & Reviews", "MOF", 5400, 3.95, [
            ("as_mof_eng", "IG & Video Engagers 30d", [
                ("ad_reviews_car", "5-Star Reviews Mashup", "Carousel", 3100, 4.3, 0.0, 0.0, False),
                ("ad_faq_vid", "Dermatologist Q&A Clip", "Video", 2300, 3.5, 0.33, 0.35, False),
            ]),
        ]),
        ("cmp_bof_dpa", "BOF · Retargeting Dynamic Catalog DPA", "BOF", 6200, 5.45, [
            ("as_bof_atc", "ViewContent + ATC 14d", [
                ("ad_dpa_main", "Dynamic Bestsellers DPA", "Catalog DPA", 3800, 5.9, 0.0, 0.0, False),
                ("ad_offer_stat", "10% First-Order Reminder", "Single Image", 2400, 4.7, 0.0, 0.0, False),
            ]),
        ]),
        ("cmp_tof_test_leak", "TOF · Broad Generic Awareness Test", "TOF", 4600, 1.15, [
            ("as_leak_int", "Broad Interest Stack", [
                ("ad_leak_vid", "Slow Brand Montage 45s", "Video", 2900, 1.05, 0.16, 0.12, False),
                ("ad_leak_stat", "Minimal Text Poster", "Single Image", 1700, 1.32, 0.0, 0.0, False),
            ]),
        ]),
        ("cmp_bof_winback", "BOF · 60d Customer Winback", "BOF", 2800, 4.85, [
            ("as_bof_wb", "Past Purchasers 45-90d", [
                ("ad_wb_refill", "Refill Reminder Static", "Single Image", 2800, 4.85, 0.0, 0.0, False),
            ]),
        ]),
    ]

    # Insert creatives metadata
    cre_rows = []
    for cid, cname, funnel, _, _, adsets in campaigns:
        for asid, asname, ads in adsets:
            for aid, aname, fmt, _, _, hook_r, _, _ in ads:
                cre_rows.append((
                    aid, f"cr_{aid}", aname, asid, cid, cname, fmt,
                    "VIDEO" if fmt == "Video" else ("SHARE" if fmt == "Carousel" else "PHOTO"),
                    f"Discover why 25,000+ customers switched to {aname}. Free shipping + 30-day guarantee.",
                    aname, "Trusted daily essentials with clean transparent ingredients.", "SHOP_NOW",
                    "https://example-d2c-brand.example.com/collections/bestsellers",
                    0 if fmt == "Video" else 1, 1 if fmt == "Video" else 0, 4 if fmt == "Carousel" else 0,
                    f"vid_{aid}" if fmt == "Video" else "", "22" if fmt == "Video" else "", "", "",
                ))
    con.executemany(
        "INSERT INTO meta_creatives VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        cre_rows,
    )

    # Insert SKU COGS master
    skus = [
        ("SKU-HERO-01", "Hero Daily Serum 30ml", "Skincare", 1299.0, 340.0),
        ("SKU-BUNDLE-02", "Complete 3-Step Starter Kit", "Bundles", 2499.0, 720.0),
        ("SKU-REFILL-03", "Barrier Repair Cream 50ml", "Skincare", 1199.0, 310.0),
        ("SKU-CLEANSER-04", "Gentle Gel Cleanser 150ml", "Skincare", 799.0, 210.0),
        ("SKU-SPF-05", "Invisible Mineral SPF 50", "Sun Care", 999.0, 260.0),
    ]
    con.executemany(
        "INSERT INTO sku_cogs_master (sku, variant_id, product_title, unit_cogs, currency, cogs_source, valid_from) VALUES (?,?,?,?,?,?,?)",
        [(s, f"{s}-V1", title, ucost, "INR", "csv", start_day) for s, title, _, _, ucost in skus],
    )
    con.executemany(
        "INSERT INTO category_margins (product_group, product_type, gross_margin_pct, basis) VALUES (?,?,?,?)",
        [("Skincare", "*", 58.0, "demo_seed"), ("Bundles", "*", 54.0, "demo_seed"), ("Sun Care", "*", 56.0, "demo_seed")],
    )

    # Insert daily insights (ad -> adset -> campaign -> account exact rollups!) + orders_enriched with repeat cohorts
    mdi_rows = []
    order_rows = []
    customer_pool = [f"cust_{i:05d}" for i in range(1, 14000)]
    seen_customers: list[str] = []
    next_cust_idx = 0
    order_seq = 10000

    for d_idx in range(n_days):
        day = start_day + timedelta(days=d_idx)
        dow_mult = 1.14 if day.weekday() in (5, 6) else 0.97
        is_promo = (d_idx in range(38, 43)) or (d_idx in range(72, 76))
        promo_mult = 1.28 if is_promo else 1.0
        promo_ev = "Mid-Season Sale" if d_idx in range(38, 43) else ("Payday Bundle Drop" if d_idx in range(72, 76) else None)
        days_from_end = (end_day - day).days

        acct_sp = acct_rev = acct_pur = 0.0
        acct_imp = acct_clk = acct_v3s = acct_thru = 0

        for cid, cname, funnel, _, _, adsets in campaigns:
            c_sp = c_rev = c_pur = 0.0
            c_imp = c_clk = c_v3s = c_thru = 0

            for asid, asname, ads in adsets:
                as_sp = as_rev = as_pur = 0.0
                as_imp = as_clk = as_v3s = as_thru = 0

                for aid, aname, fmt, b_sp, b_roas, hook_r, hold_r, fatiguing in ads:
                    noise = rng.uniform(0.88, 1.13)
                    sp = round(b_sp * dow_mult * promo_mult * noise, 2)
                    # Fatiguing ads taper in the last 8 days so Fatigue Radar triggers realistically!
                    fat_mult = max(0.56, 1.0 - (0.36 * (8 - days_from_end) / 8.0)) if (fatiguing and days_from_end < 8) else 1.0
                    roas_d = b_roas * fat_mult * (1.12 if is_promo else 1.0) * rng.uniform(0.90, 1.12)
                    rev = round(sp * roas_d, 2)
                    aov = rng.uniform(1350, 1750)
                    pur = round(rev / aov, 2)
                    cpm = rng.uniform(240, 340)
                    imp = max(200, int(sp / cpm * 1000))
                    freq = round((2.9 + (8 - days_from_end) * 0.14) if (fatiguing and days_from_end < 8) else rng.uniform(1.3, 2.0), 2)
                    clk = max(5, int(imp * rng.uniform(0.014, 0.026)))
                    lpv = int(clk * 0.78)
                    atc = max(1, int(pur * 3.1))
                    ic = max(1, int(pur * 1.7))
                    v3s = int(imp * hook_r * rng.uniform(0.92, 1.08)) if hook_r > 0 else 0
                    thru = int(v3s * hold_r * rng.uniform(0.92, 1.08)) if v3s > 0 else 0

                    mdi_rows.append((
                        day, "ad", aid, aname, cid, asid, aid, "default",
                        sp, imp, int(imp / max(1.0, freq)), freq, clk, lpv, atc, ic, pur, rev, v3s, thru,
                        is_promo, promo_ev, "promo" if is_promo else None, 15.0 if is_promo else 0.0,
                    ))
                    as_sp += sp; as_rev += rev; as_pur += pur; as_imp += imp; as_clk += clk; as_v3s += v3s; as_thru += thru

                mdi_rows.append((
                    day, "adset", asid, asname, cid, asid, None, "default",
                    round(as_sp, 2), as_imp, int(as_imp / 1.7), 1.7, as_clk, int(as_clk * 0.78), int(as_pur * 3.1), int(as_pur * 1.7),
                    round(as_pur, 2), round(as_rev, 2), as_v3s, as_thru,
                    is_promo, promo_ev, "promo" if is_promo else None, 15.0 if is_promo else 0.0,
                ))
                c_sp += as_sp; c_rev += as_rev; c_pur += as_pur; c_imp += as_imp; c_clk += as_clk; c_v3s += as_v3s; c_thru += as_thru

            mdi_rows.append((
                day, "campaign", cid, cname, cid, None, None, "default",
                round(c_sp, 2), c_imp, int(c_imp / 1.8), 1.8, c_clk, int(c_clk * 0.78), int(c_pur * 3.1), int(c_pur * 1.7),
                round(c_pur, 2), round(c_rev, 2), c_v3s, c_thru,
                is_promo, promo_ev, "promo" if is_promo else None, 15.0 if is_promo else 0.0,
            ))
            acct_sp += c_sp; acct_rev += c_rev; acct_pur += c_pur; acct_imp += c_imp; acct_clk += c_clk; acct_v3s += c_v3s; acct_thru += c_thru

        mdi_rows.append((
            day, "account", "act_demo_001", "Example D2C Ad Account", None, None, None, "default",
            round(acct_sp, 2), acct_imp, int(acct_imp / 1.9), 1.9, acct_clk, int(acct_clk * 0.78), int(acct_pur * 3.1), int(acct_pur * 1.7),
            round(acct_pur, 2), round(acct_rev, 2), acct_v3s, acct_thru,
            is_promo, promo_ev, "promo" if is_promo else None, 15.0 if is_promo else 0.0,
        ))

        # Generate store orders (blended: Meta + Google + Organic/Repeat) for orders_enriched
        day_orders = max(14, int(acct_pur * 1.38))
        for _ in range(day_orders):
            order_seq += 1
            # ~24% repeat orders from prior buyers so 30/60/90d LTV multiplier is realistic (~1.24x–1.32x)
            if seen_customers and rng.random() < 0.24:
                cid_cust = rng.choice(seen_customers)
            else:
                cid_cust = customer_pool[next_cust_idx % len(customer_pool)]
                next_cust_idx += 1
                seen_customers.append(cid_cust)
            sku, pname, cat, mrp, ucost = rng.choice(skus)
            qty = 1 if rng.random() < 0.82 else 2
            disc = round(mrp * qty * (0.15 if is_promo else 0.05), 2)
            net_rev = round(mrp * qty - disc, 2)
            cogs = round(ucost * qty, 2)
            ship = 85.0
            pay_fee = round(net_rev * 0.02, 2)
            gp = round(net_rev - cogs - ship - pay_fee, 2)
            ch = rng.choices(["meta_paid", "google_cpc", "organic", "email_sms"], weights=[55, 16, 18, 11])[0]
            is_cod = rng.random() >= 0.68
            order_rows.append((
                f"ORD-{order_seq}", f"L-{order_seq}", cid_cust,
                datetime(day.year, day.month, day.day, rng.randint(8, 22), rng.randint(0, 59)),
                day, sku, pname, cat, cat, qty,
                round(mrp, 2), disc, net_rev, False, 0.0,
                "cod" if is_cod else "prepaid", is_cod, "fulfilled",
                ch, "paid" if "paid" in ch or "cpc" in ch else "organic", "hero_campaign", "ugc_01",
                ucost, round(net_rev - cogs, 2), round(ship + pay_fee, 2), 0.0, gp,
                "POAS_EXACT", is_promo, promo_ev, "shopify_demo",
            ))

    con.executemany(
        """INSERT INTO meta_daily_insights (
            date, level, entity_id, entity_name, campaign_id, adset_id, ad_id, attribution_setting,
            spend, impressions, reach, frequency, link_clicks, landing_page_views, add_to_cart,
            initiate_checkout, purchases, purchase_value, video_3s_plays, thruplays,
            is_promo_day, promo_event, confounder_type, discount_pct
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        mdi_rows,
    )

    con.executemany(
        """INSERT INTO orders_enriched (
            order_id, line_id, customer_key, order_ts, order_date, sku, product_name, product_type, product_group,
            quantity, price, discount, net_revenue, returned, refund, payment_mode, is_cod, status,
            utm_source, utm_medium, utm_campaign, utm_content, unit_cogs, product_gp, order_costs, returns_loss,
            gross_profit, margin_mode, is_promo_day, promo_event, source_system
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        order_rows,
    )

    con.execute("CHECKPOINT")
    con.close()
    return wh_path


if __name__ == "__main__":
    p = seed()
    print(f"Seeded turnkey demo warehouse at {p} ({p.stat().st_size / 1024:.1f} KB)")
