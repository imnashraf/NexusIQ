from __future__ import annotations

import logging

from fastapi.testclient import TestClient

from app.config import get_settings, load_allowlist_config
from app.logging_config import PiiRedactingFilter, scrub_log_text
from app.main import app


def test_health_endpoints_return_constraints_and_allowlist() -> None:
    client = TestClient(app)

    for path in ("/health", "/api/health"):
        response = client.get(path)
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "ok"
        assert payload["service"] == "NexusIQ"
        assert payload["constraints"] == {
            "max_draft_sentences": 3,
            "draft_citation_count": 1,
            "max_pulse_words": 250,
            "max_explainer_bullets": 6,
            "explainer_link_count": 2,
            "recurring_query_threshold": 5,
            "recurring_window_days": 7,
        }
        assert payload["allowlist_summary"]["hdfc_schemes_count"] == 5
        assert payload["allowlist_summary"]["allowed_domains_count"] >= 4


def test_allowlist_contains_only_official_domains() -> None:
    allowlist = load_allowlist_config(get_settings())
    domains = set(allowlist["allowed_domains"])
    assert {"hdfcfund.com", "amfiindia.com", "sebi.gov.in", "groww.in"}.issubset(domains)
    for forbidden in ("moneycontrol.com", "valueresearchonline.com", "livemint.com"):
        assert forbidden not in domains


def test_log_pii_filter_masks_sensitive_tokens() -> None:
    sample = (
        "User PAN ABCDE1234F aadhaar 1234 5678 9012 "
        "phone +91 9876543210 otp: 482910 account no: 102938475612"
    )
    scrubbed = scrub_log_text(sample)
    for raw_token in ("ABCDE1234F", "1234 5678 9012", "9876543210", "482910", "102938475612"):
        assert raw_token not in scrubbed

    record = logging.LogRecord(
        name="nexusiq.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Payload %s",
        args=(sample,),
        exc_info=None,
    )
    assert PiiRedactingFilter().filter(record) is True
    assert "ABCDE1234F" not in str(record.args)
