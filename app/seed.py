"""Synthetic demo data only. No real people or records.

Personas
- alice (caregiver): owns Rose Alvarez (mother, PA) and Frank Alvarez (father, OH)
- ben   (caregiver): owns Maria Chen (aunt, PA). Used to prove cross-account isolation.
- gina  (Care Guide, MFA): consent from Alice for Rose only, scopes without raw documents
- adam  (admin, MFA): audit + aggregate quality analytics, no recipient data
"""
from __future__ import annotations

import base64
import hashlib
import os
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import Base, SessionLocal, engine
from app.models import ConsentGrant, Document, ExtractedFact, Membership, Recipient, User, now
from app.security.auth import hash_password
from app.services import documents
from app.services.knowledge import load_knowledge
from app.services.vectors import ensure_pgvector

DEMO_PASSWORD = "CareStar-demo-2026"
SAMPLES = os.path.join(os.path.dirname(__file__), "..", "sample_docs")


def _secret(name: str) -> str:
    # deterministic demo TOTP secrets so the demo is reproducible
    return base64.b32encode(hashlib.sha256(f"demo-totp-{name}".encode()).digest()[:20]).decode().rstrip("=")


def _upload(db: Session, rid: str, uid: str, fname: str, category: str) -> Document:
    with open(os.path.join(SAMPLES, fname), "rb") as f:
        data = f.read()
    return documents.create_document(db, recipient_id=rid, user_id=uid, filename=fname, content_type="text/plain",
                                     data=data, category=category)


def confirm_all(db: Session, doc: Document, uid: str) -> None:
    for f in db.execute(select(ExtractedFact).where(ExtractedFact.document_id == doc.id)).scalars().all():
        documents.review_fact(db, f, user_id=uid, decision="confirm", corrected_value=None)


def seed(db: Session, *, confirm_everything: bool = False) -> dict:
    pw = hash_password(DEMO_PASSWORD)
    users = {
        "alice": User(username="alice", display_name="Alice Alvarez", role="caregiver", password_hash=pw, totp_secret=_secret("alice")),
        "ben": User(username="ben", display_name="Ben Chen", role="caregiver", password_hash=pw, totp_secret=_secret("ben")),
        "gina": User(username="gina", display_name="Gina Park (Care Guide)", role="guide", password_hash=pw,
                     totp_secret=_secret("gina"), mfa_required=True),
        "adam": User(username="adam", display_name="Adam Lee (Admin)", role="admin", password_hash=pw,
                     totp_secret=_secret("adam"), mfa_required=True),
    }
    db.add_all(users.values())
    rose = Recipient(display_name="Rose Alvarez", relationship_label="Mother", state="PA", birth_year=1944)
    frank = Recipient(display_name="Frank Alvarez", relationship_label="Father", state="OH", birth_year=1941)
    maria = Recipient(display_name="Maria Chen", relationship_label="Aunt", state="PA", birth_year=1950)
    db.add_all([rose, frank, maria])
    db.flush()
    db.add_all([
        Membership(user_id=users["alice"].id, recipient_id=rose.id, role="owner"),
        Membership(user_id=users["alice"].id, recipient_id=frank.id, role="owner"),
        Membership(user_id=users["ben"].id, recipient_id=maria.id, role="owner"),
        ConsentGrant(recipient_id=rose.id, grantee_user_id=users["gina"].id, granted_by_user_id=users["alice"].id,
                     scopes=["facts", "guidance_context", "notes", "profile"], purpose="Care planning support",
                     expires_at=now() + timedelta(days=90)),
    ])
    db.commit()
    load_knowledge(db)

    a, b = users["alice"].id, users["ben"].id
    rose_visit = _upload(db, rose.id, a, "rose_visit_summary.txt", "medical")
    rose_ins = _upload(db, rose.id, a, "rose_insurance_card.txt", "insurance")
    frank_dc = _upload(db, frank.id, a, "frank_discharge.txt", "medical")
    frank_poa = _upload(db, frank.id, a, "frank_poa.txt", "legal")
    maria_meds = _upload(db, maria.id, b, "maria_med_list.txt", "medical")
    for d in (rose_ins, frank_dc, frank_poa, maria_meds):
        confirm_all(db, d, a if d.recipient_id != maria.id else b)
    if confirm_everything:
        confirm_all(db, rose_visit, a)
    return {"users": {k: v.id for k, v in users.items()}, "recipients": {"rose": rose.id, "frank": frank.id, "maria": maria.id},
            "documents": {"rose_visit": rose_visit.id, "rose_ins": rose_ins.id, "frank_dc": frank_dc.id,
                          "frank_poa": frank_poa.id, "maria_meds": maria_meds.id}}


def reset_and_seed(confirm_everything: bool = False) -> dict:
    Base.metadata.drop_all(engine())
    Base.metadata.create_all(engine())
    with SessionLocal() as db:
        ensure_pgvector(db)
        return seed(db, confirm_everything=confirm_everything)


if __name__ == "__main__":
    import json

    print(json.dumps(reset_and_seed(), indent=2))
