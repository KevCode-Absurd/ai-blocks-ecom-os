"""GP-5 Seeded E2E: Launch Draft Safety, Simulator Path Confinement & CAPI 4-Gate Switch."""

from __future__ import annotations

from pathlib import Path

import pytest
from core.capi import send as capi_send
from core.console import launch_studio, manager, sim_v2_routes
from specs.trace_validator import WriteTraceRecorder, check_gp5_launch_capi_trace


def test_gp5_launch_draft_safety_sim_and_capi_e2e(seeded_brand: Path) -> None:
    rec = WriteTraceRecorder("GP-5", seeded_brand)

    # 1. Ads Manager in "draft" mode MUST block publish_campaign()
    manager.set_mode(seeded_brand, "draft", "owner")
    with pytest.raises(ValueError, match="Publish"):
        launch_studio.publish_campaign(seeded_brand, {"campaign_id": "998877"}, by="owner")
    rec.record("publish_attempt", mode="draft", succeeded=False)

    # 2. Simulator upload/simulate refuses arbitrary path outside uploads/ or creative_library/
    secret_file = seeded_brand / ".env"
    secret_file.write_text("META_ACCESS_TOKEN=secret\n", encoding="utf-8")
    with pytest.raises(ValueError, match="uploads"):
        sim_v2_routes.sim2_upload_simulate(
            seeded_brand,
            {"files": [{"path": str(secret_file), "name": ".env"}]},
            {"role": "viewer"},
        )

    # 3. Simulator blended MER handles NaN / invalid numbers safely
    blended = sim_v2_routes.sim2_blended_mer(
        seeded_brand,
        {"meta_spend": float("nan"), "google_spend": "not-a-number", "gross_margin": 0.55},
        {"role": "viewer"},
    )
    assert isinstance(blended, dict)

    # 4. CAPI 4-gate switch refuses enabling without all 4 fresh gates
    with pytest.raises(ValueError):
        capi_send.set_switch(seeded_brand, on=True, by="owner")
    rec.record("capi_switch_attempt", gates_passed=0, on=False)

    assert check_gp5_launch_capi_trace(rec) == []
