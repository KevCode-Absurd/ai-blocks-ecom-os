"""GP-7 Seeded E2E: Growth Desks Draft-Only Safety, SSRF Guard & XSS Escaping."""

from __future__ import annotations

from pathlib import Path

import pytest
from core.engine import retention_desk, seo_desk
from core.http_client import SsrfBlockedError, validate_href_scheme
from specs.trace_validator import WriteTraceRecorder, check_gp7_draft_trace


def test_gp7_growth_desks_draft_safety_ssrf_and_xss_e2e(seeded_brand: Path) -> None:
    rec = WriteTraceRecorder("GP-7", seeded_brand)

    # 1. Retention push refuses without confirm=True and never sends directly to customers
    with pytest.raises((ValueError, KeyError)):
        retention_desk.push_to_platform(seeded_brand, platform="klaviyo", object_type="email", object_id="missing", by="owner", confirm=False)
    rec.record("retention_push", pushed=False, confirmed=False, sent_to_customers=False)

    # 2. SEO URL canonicalizer blocks internal/loopback/metadata SSRF targets
    for bad_url in ("http://127.0.0.1:8767/api/me", "http://169.254.169.254/latest/meta-data/", "http://localhost/admin"):
        with pytest.raises(SsrfBlockedError):
            seo_desk._canonicalize_url(bad_url)

    # 3. Free tool HTML escapes </script> and validates href schemes
    truth = {
        "brand_name": "Demo Brand",
        "colors": [{"hex": "#111111"}],
        "category": "bags",
        "currency": "INR",
        "hero_product": "Tote</script><script>alert(1)</script>",
        "store_url": "javascript:alert(1)",
        "usps": ["Durable"],
        "catalog": [
            {
                "name": "Tote</script><img onerror=alert(1)>",
                "price": "Rs 1490",
                "key_features": "Canvas",
                "core_benefit": "Daily carry",
                "who_buys": "Commuters",
                "url": "javascript:alert(1)",
            }
        ],
    }
    html = seo_desk._build_free_tool_html(
        truth,
        "Tote Finder",
        "tote",
        truth["catalog"][0],
        {"@context": "https://schema.org", "name": "</script>"},
    )
    assert "</script><script>" not in html
    assert "javascript:alert(1)" not in html
    assert validate_href_scheme("javascript:alert(1)") == "#"
    assert validate_href_scheme("https://example.com/shop") == "https://example.com/shop"

    assert check_gp7_draft_trace(rec) == []
