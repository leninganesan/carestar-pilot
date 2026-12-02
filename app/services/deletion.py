"""Deletion across originals, derived text, extracted facts, retrieval index entries, and AI
evidence, with a verification pass and a receipt (RFP section 3: deletion across originals,
derived data, indexes and AI evidence)."""
from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.adapters.storage import get_store
from app.models import (
    ActionItem,
    AITrace,
    Chunk,
    ConsentGrant,
    DeletionReceipt,
    Document,
    DocumentPage,
    Escalation,
    ExtractedFact,
    GuideNote,
    Membership,
    Recipient,
)
from app.security import audit


def _traces_touching(db: Session, recipient_id: str, document_ids: set[str]) -> list[AITrace]:
    out = []
    for t in db.execute(select(AITrace).where(AITrace.recipient_id == recipient_id)).scalars():
        if document_ids & set(t.document_ids or []):
            out.append(t)
    return out


def delete_document(db: Session, doc: Document, *, user_id: str) -> DeletionReceipt:
    store = get_store()
    counts = {
        "pages": db.scalar(select(func.count()).where(DocumentPage.document_id == doc.id)),
        "facts": db.scalar(select(func.count()).where(ExtractedFact.document_id == doc.id)),
        "index_chunks": db.scalar(select(func.count()).where(Chunk.document_id == doc.id)),
    }
    traces = _traces_touching(db, doc.recipient_id, {doc.id})
    counts["ai_traces"] = len(traces)
    for t in traces:
        db.delete(t)
    db.execute(delete(Chunk).where(Chunk.document_id == doc.id))
    db.execute(delete(ExtractedFact).where(ExtractedFact.document_id == doc.id))
    db.execute(delete(DocumentPage).where(DocumentPage.document_id == doc.id))
    key, rid, did = doc.storage_key, doc.recipient_id, doc.id
    db.delete(doc)
    store.delete(key)
    counts["originals"] = 1
    db.flush()
    clean = (
        not store.exists(key)
        and db.scalar(select(func.count()).where(Chunk.document_id == did)) == 0
        and db.scalar(select(func.count()).where(ExtractedFact.document_id == did)) == 0
        and db.scalar(select(func.count()).where(DocumentPage.document_id == did)) == 0
        and not _traces_touching(db, rid, {did})
    )
    r = DeletionReceipt(requested_by=user_id, scope="document", target_id=did, counts=counts, verified_clean=clean)
    db.add(r)
    audit.record(db, actor=user_id, action="document.delete", decision="info",
                 reason=f"verified_clean={clean}", recipient_id=rid, resource=f"document:{did}")
    db.commit()
    return r


def delete_recipient(db: Session, recipient: Recipient, *, user_id: str) -> DeletionReceipt:
    rid = recipient.id
    store = get_store()
    docs = db.execute(select(Document).where(Document.recipient_id == rid)).scalars().all()
    counts: dict[str, int] = {"originals": len(docs)}
    for model, name in [
        (DocumentPage, "pages"), (ExtractedFact, "facts"), (Chunk, "index_chunks"), (AITrace, "ai_traces"),
        (ActionItem, "action_items"), (GuideNote, "guide_notes"), (Escalation, "escalations"),
        (ConsentGrant, "consent_grants"), (Membership, "memberships"),
    ]:
        counts[name] = db.scalar(select(func.count()).where(model.recipient_id == rid)) or 0
        db.execute(delete(model).where(model.recipient_id == rid))
    keys = [d.storage_key for d in docs]
    db.execute(delete(Document).where(Document.recipient_id == rid))
    db.delete(recipient)
    for k in keys:
        store.delete(k)
    db.flush()
    clean = all(not store.exists(k) for k in keys) and all(
        (db.scalar(select(func.count()).where(m.recipient_id == rid)) or 0) == 0
        for m in (DocumentPage, ExtractedFact, Chunk, AITrace, Document, GuideNote, ConsentGrant)
    )
    r = DeletionReceipt(requested_by=user_id, scope="recipient", target_id=rid, counts=counts, verified_clean=clean)
    db.add(r)
    audit.record(db, actor=user_id, action="recipient.delete", decision="info",
                 reason=f"verified_clean={clean}", recipient_id=rid, resource=f"recipient:{rid}")
    db.commit()
    return r
