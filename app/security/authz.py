"""Recipient-level authorization: the single policy decision point used by every screen,
API, file download, search, messaging, and AI-retrieval path.

Rules
- Caregivers act on recipients they are members of (owner or shared caregiver).
- Care Guides (named staff) act on a recipient ONLY through an active, unexpired,
  unrevoked ConsentGrant, and only within the granted scopes.
- Admins operate the service (audit, quality analytics) but get NO recipient data access.
- Default deny. Every decision is written to the audit log.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ConsentGrant, Membership, User
from app.security import audit

# permission -> consent scope a Care Guide needs
GUIDE_SCOPE_FOR = {
    "recipient.read": "profile",
    "facts.read": "facts",
    "facts.confirm": "facts_confirm",
    "documents.read": "documents",
    "guidance.ask": "guidance_context",
    "notes.write": "notes",
    "actions.read": "profile",
}

OWNER_ONLY = {"consent.manage", "recipient.delete", "documents.delete"}

CAREGIVER_PERMS = {
    "recipient.read",
    "facts.read",
    "facts.confirm",
    "documents.read",
    "documents.write",
    "guidance.ask",
    "actions.read",
    "actions.write",
    "notes.decide",
}

ALL_SCOPES = sorted(set(GUIDE_SCOPE_FOR.values()))


@dataclass(frozen=True)
class Principal:
    user_id: str
    role: str
    display_name: str
    mfa: bool


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str


def _active_grant(db: Session, user_id: str, recipient_id: str) -> ConsentGrant | None:
    grants = db.execute(
        select(ConsentGrant).where(
            ConsentGrant.grantee_user_id == user_id,
            ConsentGrant.recipient_id == recipient_id,
            ConsentGrant.revoked_at.is_(None),
        )
    ).scalars()
    t = datetime.now(UTC)
    for g in grants:
        exp = g.expires_at
        if exp is not None and exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        if exp is None or exp > t:
            return g
    return None


def decide(db: Session, p: Principal, recipient_id: str, permission: str) -> Decision:
    if p.role == "caregiver":
        m = db.execute(
            select(Membership).where(Membership.user_id == p.user_id, Membership.recipient_id == recipient_id)
        ).scalar_one_or_none()
        if m is None:
            return Decision(False, "not a member of this recipient")
        if permission in OWNER_ONLY:
            return Decision(m.role == "owner", f"membership role={m.role}")
        if permission in CAREGIVER_PERMS:
            return Decision(True, f"membership role={m.role}")
        return Decision(False, f"permission {permission} not granted to caregivers")
    if p.role == "guide":
        if not p.mfa:
            return Decision(False, "staff session without MFA")
        scope = GUIDE_SCOPE_FOR.get(permission)
        if scope is None:
            return Decision(False, f"permission {permission} not available to guides")
        g = _active_grant(db, p.user_id, recipient_id)
        if g is None:
            return Decision(False, "no active consent grant")
        if scope not in g.scopes:
            return Decision(False, f"consent grant lacks scope {scope}")
        return Decision(True, f"consent grant {g.id} scope {scope}")
    # admin and anything else: no recipient data
    return Decision(False, f"role {p.role} has no recipient data access")


def authorize(db: Session, p: Principal, recipient_id: str, permission: str, resource: str | None = None) -> None:
    """Raise 403/404 unless allowed. Always audited. Denials return 404 for recipients the
    caller has no relationship with, so existence is not leaked."""
    d = decide(db, p, recipient_id, permission)
    audit.record(
        db,
        actor=p.user_id,
        action=permission,
        decision="allow" if d.allowed else "deny",
        reason=d.reason,
        recipient_id=recipient_id,
        resource=resource,
    )
    db.commit()
    if not d.allowed:
        if d.reason in ("not a member of this recipient", "no active consent grant"):
            raise HTTPException(status_code=404, detail="Not found")
        raise HTTPException(status_code=403, detail=f"Forbidden: {d.reason}")


def recipients_for(db: Session, p: Principal, permission: str) -> list[str]:
    """All recipient ids the principal may use for `permission`. Used to build the
    retrieval filter so authorization is enforced inside the vector query itself."""
    if p.role == "caregiver":
        ids = db.execute(select(Membership.recipient_id).where(Membership.user_id == p.user_id)).scalars().all()
    elif p.role == "guide":
        ids = db.execute(
            select(ConsentGrant.recipient_id).where(
                ConsentGrant.grantee_user_id == p.user_id, ConsentGrant.revoked_at.is_(None)
            )
        ).scalars().all()
    else:
        ids = []
    return [r for r in set(ids) if decide(db, p, r, permission).allowed]


def principal_from_user(u: User, mfa: bool) -> Principal:
    return Principal(user_id=u.id, role=u.role, display_name=u.display_name, mfa=mfa)
