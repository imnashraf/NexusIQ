from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import AuditLog


def hash_state(payload: Any) -> str:
    """Compute deterministic SHA-256 hash of a PII-free state dictionary."""
    encoded = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def record_audit_log(
    session: Session,
    *,
    actor: str,
    event_type: str,
    target_table: str,
    target_id: str,
    before_state: Any | None,
    after_state: Any,
) -> AuditLog:
    """Append an immutable, PII-free state transition entry to audit_logs."""
    entry = AuditLog(
        actor=actor,
        event_type=event_type,
        target_table=target_table,
        target_id=target_id,
        before_state_hash=hash_state(before_state) if before_state is not None else None,
        after_state_hash=hash_state(after_state),
    )
    session.add(entry)
    return entry
