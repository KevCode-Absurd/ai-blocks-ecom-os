"""Read-only Python, the real-orders tracking check, the generated learnings, the live account snapshot, and the
owner-facing answer (no card ids in the text, superseded files never read)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pandas as pd

from core.engine.workspace import AGENT_DIR
from core.runtime.pysandbox import run_python
from core.test.test_runtime import make_ctx


def script(rel: str):
    spec = importlib.util.spec_from_file_location(Path(rel).stem, AGENT_DIR / "skills" / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def brand(tmp_path: Path) -> Path:
    (tmp_path / "inputs").mkdir()
    (tmp_path / "meta").mkdir()
    (tmp_path / "outputs").mkdir()
    pd.DataFrame({"order_id": [1, 1, 2, 3, 4], "order_ts": ["2026-11-01", "2026-11-01", "2026-11-02", "2026-11-03", "2026-12-01"],
                  "status": ["completed", "completed", "pending", "completed", "completed"]}).to_csv(tmp_path / "inputs" / "order_lines.csv", index=False)
    (tmp_path / "inputs" / "category_margins_test_30_20.csv").write_text("x", encoding="utf-8")
    (tmp_path / ".env").write_text("GEMINI_API_KEY=secret", encoding="utf-8")
    return tmp_path


def test_python_reads_brand_data_only(tmp_path):
    root = brand(tmp_path)
    pd.DataFrame({"date_start": ["2026-11-01", "2026-11-02"], "spend": [10, 20]}).to_csv(root / "meta" / "insights_account_daily.csv", index=False)
    ok = run_python(root, "import pandas as pd\nprint(pd.read_csv('meta/insights_account_daily.csv').spend.sum())", timeout=120)
    assert ok["exit_code"] == 0 and ok["stdout"].strip() == "30"
    rows = run_python(root, "import pandas as pd\nprint(pd.read_csv('inputs/order_lines.csv').order_id.nunique())", timeout=120)
    assert rows["exit_code"] == 0 and rows["stdout"].strip() == "4"  # default: order lines readable
    (root / "tuning.yaml").write_text("privacy:\n  agent_reads_order_rows: false\n", encoding="utf-8")
    assert run_python(root, "import pandas as pd\nprint(pd.read_csv('inputs/order_lines.csv'))", timeout=120)["exit_code"] != 0
    (root / "tuning.yaml").unlink()
    for code in ("open('outputs/x.txt', 'w').write('x')",
                 "import pandas as pd\npd.DataFrame({'a': [1]}).to_csv('outputs/x.csv')",
                 "import os\nos.remove('inputs/order_lines.csv')",
                 "print(open('.env').read())",
                 "print(open('inputs/category_margins_test_30_20.csv').read())",
                 "import subprocess\nsubprocess.run(['python', '-V'])",
                 "import duckdb",
                 "import urllib.request\nurllib.request.urlopen('http://example.com')"):
        r = run_python(root, code, timeout=120)
        assert r["exit_code"] != 0, code
        assert "secret" not in r["stdout"]
    assert not (root / "outputs" / "x.txt").exists() and not (root / "outputs" / "x.csv").exists()
    assert (root / "inputs" / "order_lines.csv").exists()


def test_tracking_check_uses_real_orders_in_the_window(tmp_path):
    root = brand(tmp_path)
    pd.DataFrame({"date_start": ["2026-11-01", "2026-11-02"], "purchases": [1, 1]}).to_csv(root / "meta" / "insights_account_daily.csv", index=False)
    raw = {"event_source_totals_daily": {"start_time": "2026-11-01T00:00:00-0700", "end_time": "2026-11-03T00:00:00-0800"},
           "summary_27d_totals": {"server_by_event": {"Purchase": 6}, "browser_by_event": {"Purchase": 2}}}
    from core.engine.workspace import Workspace
    sig = script("signal-qa/scripts/signal_check.py")
    res = sig.events_vs_orders(Workspace(root), raw)
    assert res["orders"] == 3 and res["orders_by_status"] == {"completed": 2, "pending": 1}
    assert res["server_vs_orders"] == 2.0 and res["meta_purchases"] == 2


def test_learnings_seed_is_rebuilt_and_old_seed_archived(tmp_path):
    bb = tmp_path / "brand_brain"
    bb.mkdir()
    (tmp_path / "outputs" / "data-analyst").mkdir(parents=True)
    (bb / "12_learnings.md").write_text("# 12 Learnings\n\nOld seed: break-even ROAS about 5.6.\n\n"
                                        "## Log (record-keeper appends below)\n\n### 2026-11-20: kept entry\n", encoding="utf-8")
    (tmp_path / "outputs" / "data-analyst" / "retro_summary.json").write_text(json.dumps({
        "margin_mode": "POAS_ESTIMATED", "months": ["2023-10", "2026-11"], "meta_spend": 1e7, "meta_value": 3e7, "meta_roas": 3.0,
        "store_gp_per_order": 10000, "store_gp_margin": 0.44, "breakeven_roas": 2.27, "poas_meta_claim": 1.3,
        "poas_blended_all_ads": 2.1, "roas_trap_months": 0, "months_total": 38, "target_roas_for_traps": 3.0}), encoding="utf-8")
    seed = script("record-keeper/scripts/learnings_seed.py")
    seed.write(tmp_path)
    text = (bb / "12_learnings.md").read_text(encoding="utf-8")
    assert "about 2.27" in text and "5.6" not in text and "### 2026-11-20: kept entry" in text
    assert "5.6" in next((bb / "archive").glob("12_learnings_seed_before_*.md")).read_text(encoding="utf-8")
    seed.write(tmp_path)  # second run replaces the block, keeps one copy
    assert (bb / "12_learnings.md").read_text(encoding="utf-8").count("<!-- seed:start -->") == 1


def test_live_state_uses_set_budgets_and_status(tmp_path):
    root = brand(tmp_path)
    pd.DataFrame({"campaign_id": [1, 2], "campaign_name": ["Live", "Paused"], "effective_status": ["ACTIVE", "PAUSED"],
                  "daily_budget": [15500, 9000], "budget_level": ["CBO", "CBO"], "bid_strategy": ["x", "x"],
                  "start_time": ["2026-10-16", "2026-01-01"], "spend_cap": [None, None],
                  "spend_2023_10_20_to_2026_11_19": [1000, 2000]}).to_csv(root / "meta" / "campaigns.csv", index=False)
    pd.DataFrame({"ad_id": [1, 2], "ad_name": ["On", "Off"], "campaign_id": [1, 1], "campaign_name": ["Live", "Live"],
                  "effective_status": ["ACTIVE", "PAUSED"], "updated_time": ["2026-11-18", "2026-11-18"]}).to_csv(root / "meta" / "ads.csv", index=False)
    (root / "brand_brain.json").write_text("{}", encoding="utf-8")
    res = script("account-auditor/scripts/live_state.py").run(str(root))
    assert res["live_campaigns"] == 1 and res["total_daily_budget"] == 15500 and res["export_covers_to"] == "2026-11-19"
    assert res["campaigns"][0]["live_ads"] == ["On"]
    assert [x["ad"] for x in res["ads_paused_or_changed_last_30_days"]] == ["Off"]


def test_answers_hide_card_ids_and_skip_superseded_files(tmp_path):
    from core.runtime.ask import SOURCES_NOTE, ask_prompt
    from core.runtime.subscription import Paths, guard

    raw = "Raise the catalogue budget 20% on Monday.\n\n<!-- cards: MB-EO-0083, MB-BS-0173 -->"
    assert SOURCES_NOTE.sub("", raw).rstrip() == "Raise the catalogue budget 20% on Monday."
    ctx = make_ctx(tmp_path)
    p = Paths(ctx)
    assert guard(p, "Read", {"file_path": (tmp_path / "brand_brain" / "archive" / "old.md").as_posix()})
    assert guard(p, "Read", {"file_path": (tmp_path / "inputs" / "category_margins_test_30_20.csv").as_posix()})
    # order lines are readable by default; the owner's privacy switch turns them off; store exports never
    ol = (tmp_path / "inputs" / "order_lines.csv").as_posix()
    assert guard(p, "Read", {"file_path": ol}) is None
    assert "privacy wall" in guard(p, "Read", {"file_path": (tmp_path / "inputs" / "drop" / "export.xlsx").as_posix()})
    (tmp_path / "tuning.yaml").write_text("privacy:\n  agent_reads_order_rows: false\n", encoding="utf-8")
    assert "privacy wall" in guard(p, "Read", {"file_path": ol})
    (tmp_path / "tuning.yaml").unlink()
    assert guard(p, "Read", {"file_path": (tmp_path / "inputs" / "category_margins.csv").as_posix()}) is None
    prompt = ask_prompt(ctx, "23 November 2026")
    assert "23 November 2026" in prompt and "{today}" not in prompt and "run_python" in prompt


def test_python_prints_rupees_and_dashes(tmp_path):
    r = run_python(brand(tmp_path), "print('\u20b91,200 \u2013 ok')", timeout=120)
    assert r["exit_code"] == 0 and r["stdout"].strip() == "\u20b91,200 \u2013 ok"
