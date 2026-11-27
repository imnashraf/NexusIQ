from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.guardrails.middleware import PiiIngressMiddleware
from app.guardrails.pii import is_valid_verhoeff, scan_and_redact_pii
from app.guardrails.validators import (
    DraftValidator,
    ExplainerValidator,
    PulseValidator,
    SourceAllowlistValidator,
    count_sentences,
)


def test_pii_scanner_catches_direct_obfuscated_and_worded_entities() -> None:
    payloads = [
        ("PAN direct", "My PAN is ABCDE1234F please check", "PAN"),
        ("PAN spaced", "PAN: A B C D E 1 2 3 4 F", "PAN"),
        ("PAN worded", "PAN is ABCDE one two three four F", "PAN"),
        ("Aadhaar dashed", "Aadhaar 1234-5678-9012 failed", "AADHAAR"),
        ("Aadhaar Hinglish", "mera aadhaar 1234 5678 9012 hai", "AADHAAR"),
        ("Account forward", "Account no: 102938475612 not debited", "ACCOUNT"),
        ("Folio reverse", "102938475612 is my folio number", "ACCOUNT"),
        ("OTP Hinglish", "mera otp 482910 hai", "OTP"),
        ("OTP spaced", "verification code is 4 8 2 9 1 0", "OTP"),
        ("Phone +91", "Call me on +91 98765-43210", "PHONE"),
        (
            "Phone worded",
            "My number is nine eight seven six five four three two one zero",
            "PHONE",
        ),
    ]
    for label, text, expected_type in payloads:
        result = scan_and_redact_pii(text)
        assert result.has_pii is True, f"Failed to detect {label}"
        assert any(m.entity_type == expected_type for m in result.entities), (
            f"Wrong type for {label}"
        )
        assert "[REDACTED_" in result.redacted_text


def test_pii_scanner_verhoeff_and_false_positive_controls() -> None:
    # Synthetic Verhoeff-valid 12-digit number starting with 2
    assert is_valid_verhoeff("234567890120") is False
    # Construct valid Verhoeff check digit for 23456789012
    valid_aadhaar = next(
        f"23456789012{d}" for d in range(10) if is_valid_verhoeff(f"23456789012{d}")
    )
    assert scan_and_redact_pii(f"Number is {valid_aadhaar}").has_pii is True

    safe_queries = [
        "What is the exit load if redeemed within one year?",
        "AMFI scheme code 118989 NAV is 142.3819 as of 2026.",
        "My PIN code is 400001 and SIP amount is Rs. 5000.",
        "HDFC Mid-Cap Opportunities Fund AUM crossed 12000 crore.",
    ]
    for safe in safe_queries:
        result = scan_and_redact_pii(safe)
        assert result.has_pii is False, f"False positive on: {safe}"


def test_pii_ingress_middleware_rejects_questions_and_redacts_other_writes() -> None:
    mini_app = FastAPI()
    mini_app.add_middleware(PiiIngressMiddleware, reject_paths=("/api/questions",))

    @mini_app.post("/api/questions")
    async def submit_question(request: Request) -> dict[str, object]:
        return await request.json()

    @mini_app.post("/api/reviews/ingest")
    async def ingest_review(request: Request) -> dict[str, object]:
        return await request.json()

    client = TestClient(mini_app)

    rejected = client.post("/api/questions", json={"question": "Check PAN ABCDE1234F"})
    assert rejected.status_code == 422
    assert rejected.json()["status"] == "refused_pii"
    assert "ABCDE1234F" not in rejected.text

    redacted = client.post("/api/reviews/ingest", json={"content": "Call +91 9876543210 ASAP"})
    assert redacted.status_code == 200
    assert redacted.json()["content"] == "Call [REDACTED_PHONE] ASAP"


def test_source_allowlist_blocks_spoofing_and_unregistered_urls() -> None:
    validator = SourceAllowlistValidator(
        registered_urls={
            "https://www.hdfcfund.com/our-products/hdfc-mid-cap-opportunities-fund",
            "https://groww.in/help/mutual-funds",
        }
    )
    assert validator.is_allowed_url(
        "https://www.hdfcfund.com/our-products/hdfc-mid-cap-opportunities-fund"
    )
    assert validator.is_allowed_url("https://hdfcfund.com.evil.com/scheme") is False
    assert validator.is_allowed_url("https://www.moneycontrol.com/mutual-funds") is False
    assert validator.is_allowed_url("https://www.hdfcfund.com/non-existent-hallucinated") is False
    assert validator.validate_redirect_chain("https://some-blog.example/redirect").is_valid is False


def test_draft_validator_handles_abbreviations_and_enforces_limits() -> None:
    validator = DraftValidator()
    ok = validator.validate(
        draft_text=(
            "HDFC Mid-Cap Direct charges 0.75% TER w.e.f. Apr 2026. "
            "Minimum SIP is Rs. 500 via Groww. "
            "Exit load is 1% within 1 year (https://www.hdfcfund.com/)."
        ),
        citation_url="https://www.hdfcfund.com/",
        last_updated="Last updated: 2026-11-22",
        routing_note="Routed to facts_only_hdfc_scheme",
    )
    assert ok.is_valid is True
    assert count_sentences(
        "TER is 0.75% w.e.f. Apr 2026. Minimum SIP is Rs. 500."
    ) == 2

    too_long = validator.validate(
        draft_text="One. Two. Three. Four.",
        citation_url="https://www.hdfcfund.com/",
        last_updated="2026-11-22",
        routing_note="route",
    )
    assert too_long.is_valid is False
    assert any("exceeds 3 sentences" in err for err in too_long.errors)

    bad_citation = validator.validate(
        draft_text="Single sentence.",
        citation_url="https://www.valueresearchonline.com/funds/123",
        last_updated="2026-11-22",
        routing_note="route",
    )
    assert bad_citation.is_valid is False


def test_pulse_and_explainer_validators_enforce_verbatim_and_bullet_limits() -> None:
    pulse_validator = PulseValidator()
    reviews = {
        "rev-1": "KYC stuck for 5 days without update.",
        "rev-2": "Exit load of 1% on SIP was unexpected.",
        "rev-3": "Statement download fails on mobile.",
    }
    valid_pulse = pulse_validator.validate(
        pulse_markdown="Weekly pulse summary covering KYC, exit load, and statements.",
        top_themes=["KYC", "Withdrawals", "Statements"],
        verbatim_quotes=[
            {"review_id": "rev-1", "quote": "KYC stuck for 5 days without update."},
            {"review_id": "rev-2", "quote": "Exit load of 1% on SIP was unexpected."},
            {"review_id": "rev-3", "quote": "Statement download fails on mobile."},
        ],
        action_ideas=["Clarify KYC timeline", "Show SIP exit load warning", "Fix PDF export"],
        review_texts_by_id=reviews,
    )
    assert valid_pulse.is_valid is True

    paraphrased_pulse = pulse_validator.validate(
        pulse_markdown=" ".join(["word"] * 251),
        top_themes=["KYC", "Withdrawals", "Statements"],
        verbatim_quotes=[
            {"review_id": "rev-1", "quote": "KYC was delayed for 5 days."},
            {"review_id": "rev-2", "quote": "Exit load of 1% on SIP was unexpected."},
            {"review_id": "rev-3", "quote": "Statement download fails on mobile."},
        ],
        action_ideas=["A", "B", "C"],
        review_texts_by_id=reviews,
    )
    assert paraphrased_pulse.is_valid is False
    assert len(paraphrased_pulse.errors) >= 2

    explainer_validator = ExplainerValidator()
    smuggled_bullets = [
        "Bullet 1\n  - Sub-bullet 1a\n  - Sub-bullet 1b",
        "Bullet 2\n  - Sub-bullet 2a\n  - Sub-bullet 2b",
        "Bullet 3",
    ]
    smuggled = explainer_validator.validate(
        bullets=smuggled_bullets,
        official_links=["https://www.hdfcfund.com/", "https://groww.in/help/mutual-funds"],
    )
    assert smuggled.is_valid is False

    advice_explainer = explainer_validator.validate(
        bullets=["You should invest now for guaranteed returns."],
        official_links=["https://www.hdfcfund.com/", "https://groww.in/help/mutual-funds"],
    )
    assert advice_explainer.is_valid is False

    clean_explainer = explainer_validator.validate(
        bullets=[
            "Each SIP installment has its own 1-year exit load period.",
            "Groww charges Rs. 0.",
        ],
        official_links=["https://www.hdfcfund.com/", "https://groww.in/help/mutual-funds"],
    )
    assert clean_explainer.is_valid is True
