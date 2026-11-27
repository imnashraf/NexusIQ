from __future__ import annotations

import re
from dataclasses import dataclass

_WORD_TO_DIGIT: dict[str, str] = {
    "zero": "0",
    "oh": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
}

_DIGIT_WORD_RE = re.compile(
    r"\b(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)"
    r"(?:\s+(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)){3,}\b",
    re.IGNORECASE,
)

# Verhoeff tables for Aadhaar checksum validation
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def is_valid_verhoeff(digits: str) -> bool:
    """Return True if a digit string satisfies the Verhoeff checksum."""
    if not digits.isdigit():
        return False
    checksum = 0
    for idx, ch in enumerate(reversed(digits)):
        checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[idx % 8][int(ch)]]
    return checksum == 0


def _normalize_word_digits(text: str) -> str:
    """Convert runs of >=4 spelled-out digits into compact numerals."""

    def _replace(match: re.Match[str]) -> str:
        tokens = match.group(0).lower().split()
        return "".join(_WORD_TO_DIGIT[tok] for tok in tokens)

    return _DIGIT_WORD_RE.sub(_replace, text)


_PAN_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"[A-Za-z](?:[\s-]?[A-Za-z]){4}[\s-]?[0-9](?:[\s-]?[0-9]){3}[\s-]?[A-Za-z]"
    r"(?![A-Za-z0-9])"
)
_AADHAAR_GROUPED_RE = re.compile(r"(?<!\d)\d{4}[\s-]\d{4}[\s-]\d{4}(?!\d)")
_AADHAAR_CONTEXT_RE = re.compile(
    r"(?i)\b(?:aadhaar|aadhar|uidai|uid)\b[^0-9\n]{0,20}(?:\d[\s-]*){12}\b"
)
_TWELVE_DIGITS_RE = re.compile(r"(?<!\d)\d{12}(?!\d)")
_PHONE_RE = re.compile(
    r"(?<![\d.])(?:\+91[\s.-]?|0[\s.-]?)?[6-9](?:[\s.-]?\d){9}(?![\d.])"
)
_OTP_FORWARD_RE = re.compile(
    r"(?i)\b(?:otp|one[\s-]*time[\s-]*pass(?:word|code)|verification[\s-]*code|passcode)\b"
    r"[^0-9\n]{0,20}(?:\d[\s-]*){4,8}\b"
)
_OTP_REVERSE_RE = re.compile(
    r"(?i)\b(?:\d[\s-]*){4,8}\b\s*(?:is\s+)?(?:my\s+|the\s+)?(?:otp|passcode|verification\s+code)\b"
)
_ACCOUNT_FORWARD_RE = re.compile(
    r"(?i)\b(?:account|acct|a/c|bank\s+a/c|folio|demat)\b"
    r"(?:\s*(?:no|num|number|#))?[^0-9\n]{0,16}(?:\d[\s-]*){8,18}\b"
)
_ACCOUNT_REVERSE_RE = re.compile(
    r"(?i)\b(?:\d[\s-]*){8,18}\b\s*(?:is\s+)?(?:my\s+)?(?:account|folio|demat)\b"
)


@dataclass(frozen=True, slots=True)
class PiiMatch:
    """Single detected sensitive PII entity."""

    entity_type: str
    replacement: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class PiiScanResult:
    """Result of scanning and redacting an input string."""

    has_pii: bool
    entities: tuple[PiiMatch, ...]
    redacted_text: str


def scan_and_redact_pii(text: str) -> PiiScanResult:
    """Detect and redact Indian financial PII (PAN, Aadhaar, Account, OTP, Phone).

    Handles spaced/hyphenated obfuscation and spelled-out digit sequences (>=4 digits)
    while avoiding false positives on 6-digit PINs, AMFI scheme codes, years, and NAVs.
    """
    if not text:
        return PiiScanResult(has_pii=False, entities=(), redacted_text=text)

    normalized = _normalize_word_digits(text)
    matches: list[PiiMatch] = []
    redacted = normalized

    # Ordered from highest specificity to lowest to avoid overlapping partial replacements.
    simple_rules: tuple[tuple[str, re.Pattern[str], str], ...] = (
        ("PAN", _PAN_RE, "[REDACTED_PAN]"),
        ("AADHAAR", _AADHAAR_CONTEXT_RE, "[REDACTED_AADHAAR]"),
        ("AADHAAR", _AADHAAR_GROUPED_RE, "[REDACTED_AADHAAR]"),
        ("ACCOUNT", _ACCOUNT_FORWARD_RE, "[REDACTED_ACCOUNT]"),
        ("ACCOUNT", _ACCOUNT_REVERSE_RE, "[REDACTED_ACCOUNT]"),
        ("OTP", _OTP_FORWARD_RE, "[REDACTED_OTP]"),
        ("OTP", _OTP_REVERSE_RE, "[REDACTED_OTP]"),
        ("PHONE", _PHONE_RE, "[REDACTED_PHONE]"),
    )

    for entity_type, pattern, placeholder in simple_rules:
        for found in pattern.finditer(redacted):
            matches.append(
                PiiMatch(
                    entity_type=entity_type,
                    replacement=placeholder,
                    start=found.start(),
                    end=found.end(),
                )
            )
        redacted = pattern.sub(placeholder, redacted)

    # Catch ungrouped 12-digit standalone Aadhaar numbers that satisfy Verhoeff checksum.
    def _replace_verhoeff_aadhaar(match: re.Match[str]) -> str:
        digits = match.group(0)
        if digits[0] not in {"0", "1"} and is_valid_verhoeff(digits):
            matches.append(
                PiiMatch(
                    entity_type="AADHAAR",
                    replacement="[REDACTED_AADHAAR]",
                    start=match.start(),
                    end=match.end(),
                )
            )
            return "[REDACTED_AADHAAR]"
        return digits

    redacted = _TWELVE_DIGITS_RE.sub(_replace_verhoeff_aadhaar, redacted)

    return PiiScanResult(
        has_pii=bool(matches),
        entities=tuple(matches),
        redacted_text=redacted,
    )


def redact_pii(text: str) -> str:
    """Convenience helper returning the PII-redacted string."""
    return scan_and_redact_pii(text).redacted_text
