"""Hash-chained, append-only audit log. Each event's hash covers the previous hash, so any
edit or deletion of history is detectable by `verify_chain`. Events carry ids and decisions,
never document text or health content (minimal routine logs, Appendix A.4)."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditEvent, now

GENESIS = "0" * 64


def _digest(prev_hash: str, payload: dict) -> str:
    body = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256((prev_hash + body).encode()).hexdigest()


def _iso(at: datetime) -> str:
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(UTC).isoformat()


def record(
    db: Session,
    *,
    actor: str | None,
    action: str,
    decision: str,
    reason: str,
    recipient_id: str | None = None,
    resource: str | None = None,
) -> AuditEvent:
    last = db.execute(select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(1)).scalar_one_or_none()
    prev = last.hash if last else GENESIS
    at = now()
    payload = {
        "at": _iso(at),
        "actor": actor,
        "action": action,
        "recipient_id": recipient_id,
        "resource": resource,
        "decision": decision,
        "reason": reason,
    }
    ev = AuditEvent(
        at=at,
        actor_user_id=actor,
        action=action,
        recipient_id=recipient_id,
        resource=resource,
        decision=decision,
        reason=reason[:200],
        prev_hash=prev,
        hash=_digest(prev, payload),
    )
    db.add(ev)
    db.flush()
    return ev


def verify_chain(db: Session) -> tuple[bool, int | None]:
    """Returns (ok, first_bad_seq)."""
    prev = GENESIS
    for ev in db.execute(select(AuditEvent).order_by(AuditEvent.seq)).scalars():
        payload = {
            "at": _iso(ev.at),
            "actor": ev.actor_user_id,
            "action": ev.action,
            "recipient_id": ev.recipient_id,
            "resource": ev.resource,
            "decision": ev.decision,
            "reason": ev.reason,
        }
        if ev.prev_hash != prev or ev.hash != _digest(prev, payload):
            return False, ev.seq
        prev = ev.hash
    return True, None
