"""The owner's full report: built in the brand's own design, from whatever tables exist, never naming paid sources."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from core.engine.workspace import AGENT_DIR

SCRIPTS = AGENT_DIR / "skills" / "record-keeper" / "scripts"


def load(name: str):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DESIGN = """# 07 Design
| Role | Colour | Hex | Status | Source |
|---|---|---|---|---|
| Brand accent, buttons | Teal | #1A9E8F | [observed] | site |
| Text, footer | Navy | #1B2A41 | [observed] | site |
| Reviews band | Coral | #E4572E | [observed] | site |
| Page backgrounds | Sand, white | #F3E9DC, #FFFFFF | [observed] | site |

- Headings: **Playfair Display** (serif)
- Body and buttons: **Inter**
"""


def brand(tmp_path: Path, tables: dict) -> Path:
    (tmp_path / "brand_brain").mkdir()
    (tmp_path / "brand_brain" / "07_design.md").write_text(DESIGN, encoding="utf-8")
    (tmp_path / "workspace.yaml").write_text("brand: acme\ncurrency: INR\n", encoding="utf-8")
    (tmp_path / "brand_brain.json").write_text(json.dumps({"identity": {"name": "Acme Silver"}}), encoding="utf-8")
    d = tmp_path / "outputs" / "dashboard"
    d.mkdir(parents=True)
    (d / "desk_data.json").write_text(json.dumps({"tables": tables, "meta": [{"label": "Margins", "value": "Owner: 50%"}]}), encoding="utf-8")
    a = tmp_path / "outputs" / "agent"
    a.mkdir(parents=True)
    (a / "brief.md").write_text("# Plan\n\n**Do this.**\n\n- one\n   - nested\n- two\n\n| A | B |\n|---|---|\n| 1 | 2 |\n", encoding="utf-8")
    (a / "agent_tickets.json").write_text(json.dumps([{"ticket_id": "T-2026-11-20-001", "entity_name": "old"},
                                                      {"ticket_id": "T-2026-11-24-001", "entity_name": "new", "verdict": "PASS"}]), encoding="utf-8")
    return tmp_path


def test_theme_comes_from_the_design_file_and_stays_readable(tmp_path):
    th = load("brand_theme").build(brand(tmp_path, {}))
    assert (th["accent"], th["ink"], th["deep"], th["page"], th["paper"]) == ("#1A9E8F", "#1B2A41", "#E4572E", "#FFFFFF", "#F3E9DC")
    assert th["heading_font"] == "Playfair Display" and th["body_font"] == "Inter" and th["name"] == "Acme Silver"
    bt = load("brand_theme")
    assert bt.contrast(th["accent_text"], th["page"]) >= 4.5 and bt.contrast(th["muted"], th["page"]) >= 4.5
    p = tmp_path / "brand_theme.json"
    p.write_text(json.dumps({**th, "accent": "#000000", "locked": True}), encoding="utf-8")
    assert bt.build(tmp_path)["accent"] == "#000000"  # a locked theme is the owner's; never overwritten


def test_report_builds_from_partial_data_in_brand_design(tmp_path):
    tables = {
        "monthly": [{"month": "2026-01", "meta_spend": 100000, "meta_value": 300000, "meta_purchases": 10, "meta_roas": 3, "total_sales": 500000},
                    {"month": "2026-02", "meta_spend": 120000, "meta_value": 300000, "meta_purchases": 12, "meta_roas": 2.5, "total_sales": 450000}],
        "summary": [{"customers": 900, "orders": 1200, "repeat_customer_share": 0.3, "orders_from_repeat_customers": 0.4,
                     "gp_per_order": 5000, "meta_cost_per_purchase_12m": 9000}],
        "gateways": [{"gateway": "Rings", "customers": 300, "gp_ltv_365d": 12000, "day0_gp_per_customer": 8000, "pays_back_365d": True},
                     {"gateway": "Anklets", "customers": 200, "gp_ltv_365d": 6000, "day0_gp_per_customer": 5000, "pays_back_365d": False}],
        "creative_traits_tested": [{"trait": "tag_hook_type", "value": "text_question", "spend_share": 0.1, "roas_ratio": 2.0, "ci90_lo": 1.5,
                                    "ci90_hi": 2.5, "discovery_fdr10": True, "direction": "better"},
                                   {"trait": "role", "value": "retargeting", "spend_share": 0.3, "roas_ratio": 1.7, "ci90_lo": 1.4,
                                    "ci90_hi": 2.0, "discovery_fdr10": True, "direction": "better"}],
        "cards_by_skill": [{"source": "Practitioner library", "skill": "creative-intel", "cards": 5}],
        "audit": [{"area": "budget", "check": "x", "finding": "y", "severity": "high", "rupees_per_month": 1000}],
    }
    page = load("build_owner_report").run(brand(tmp_path, tables)).read_text(encoding="utf-8")
    assert "#1A9E8F" in page and "Playfair+Display" in page and "Acme Silver" in page
    assert "Lead new-customer ads with Rings" in page and "Anklets" in page
    assert "Hook type: text question" in page and "Brief more ads with: Hook type: text question." in page
    assert "Role: retargeting" not in page.split("Brief more ads with")[1].split("</li>")[0]  # where an ad ran is not a creative brief
    assert "Practitioner library" in page
    assert "<strong>Do this.</strong>" in page and "<table>" in page  # the agent's brief, rendered
    assert ">new<" in page and ">old<" not in page  # only the latest run's tickets
    notes = json.loads((tmp_path / "outputs" / "report" / "build_notes.json").read_text(encoding="utf-8"))
    assert notes["notes"] == [] and "customers" in notes["sections"]


def test_markdown_lists_nest_and_close():
    md = load("build_owner_report").md("1. a\n   - b\n2. c\n\ntext")
    assert md.count("<ol>") == 1 and md.count("</ol>") == 1 and md.count("<ul>") == 1 and md.count("</ul>") == 1 and "<p>text</p>" in md
