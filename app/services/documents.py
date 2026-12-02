"""Secure document workflow (Appendix A.2):
upload -> permission check -> safety scan -> private original store -> queued processing ->
page text (derivative store) -> source-linked fact candidates (pending) -> human confirmation
-> only confirmed facts become retrievable for AI guidance."""
from __future__ import annotations

import hashlib
import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.adapters import queue
from app.adapters.llm import get_llm
from app.adapters.ocr import get_extractor
from app.adapters.scanner import scan
from app.adapters.storage import get_store
from app.db import SessionLocal
from app.models import Chunk, Document, DocumentPage, ExtractedFact, now
from app.security import audit
from app.services import extraction
from app.services.vectors import index_chunks


def create_document(
    db: Session, *, recipient_id: str, user_id: str, filename: str, content_type: str, data: bytes, category: str,
    replaces: str | None = None,
) -> Document:
    sha = hashlib.sha256(data).hexdigest()
    doc_id = uuid.uuid4().hex
    key = f"recipients/{recipient_id}/documents/{doc_id}/original"
    version = 1
    if replaces:
        old = db.get(Document, replaces)
        if old is None or old.recipient_id != recipient_id:
            raise ValueError("document to replace not found for this recipient")
        version = old.version + 1
    doc = Document(
        id=doc_id, recipient_id=recipient_id, uploaded_by=user_id, filename=filename[:255], category=category,
        content_type=content_type, size_bytes=len(data), sha256=sha, storage_key=key, status="scanning",
        version=version, replaces_document_id=replaces,
    )
    db.add(doc)
    result = scan(data, content_type)
    if not result.clean:
        doc.status, doc.status_detail = "quarantined", result.detail
        audit.record(db, actor=user_id, action="document.quarantine", decision="info", reason=result.detail,
                     recipient_id=recipient_id, resource=f"document:{doc_id}")
        db.commit()
        return doc
    get_store().put(key, data, content_type)
    doc.status = "processing"
    audit.record(db, actor=user_id, action="document.upload", decision="info", reason="stored original",
                 recipient_id=recipient_id, resource=f"document:{doc_id}")
    db.commit()
    queue.enqueue("process_document", {"document_id": doc_id})
    db.refresh(doc)
    return doc


@queue.handler("process_document")
def process_document_job(payload: dict) -> None:
    db = SessionLocal()
    try:
        process_document(db, payload["document_id"])
    finally:
        db.close()


def process_document(db: Session, document_id: str) -> None:
    doc = db.get(Document, document_id)
    if doc is None or doc.status != "processing":
        return
    try:
        data = get_store().get(doc.storage_key)
        pages = get_extractor().pages(data, doc.content_type)
        llm = get_llm()
        for i, text in enumerate(pages, start=1):
            db.add(DocumentPage(document_id=doc.id, recipient_id=doc.recipient_id, page_no=i, text=text))
            cands = extraction.rule_extract(text, i)
            proposals = llm.extract(text)
            if proposals:
                known = {(c.char_start, c.char_end) for c in cands}
                cands += [c for c in extraction.from_llm(text, i, proposals, llm.model_id)
                          if (c.char_start, c.char_end) not in known]
            for c in cands:
                if not extraction.verify_span(text, c):
                    continue
                db.add(ExtractedFact(
                    document_id=doc.id, recipient_id=doc.recipient_id, fact_type=c.fact_type, label=c.label,
                    value=c.value, page_no=c.page_no, char_start=c.char_start, char_end=c.char_end,
                    source_quote=c.source_quote, extractor=c.extractor, confidence=c.confidence,
                ))
        doc.status = "ready"
        audit.record(db, actor=None, action="document.processed", decision="info", reason=f"{len(pages)} pages",
                     recipient_id=doc.recipient_id, resource=f"document:{doc.id}")
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        doc = db.get(Document, document_id)
        if doc:
            doc.status, doc.status_detail = "failed", type(e).__name__
            db.commit()


def fact_chunk_text(f: ExtractedFact, doc: Document) -> str:
    # One sentence, no file names (they can contain personal names), label included so the
    # composer can match questions like "what is her member ID?".
    if f.value.lower().startswith(f.label.lower()):
        head = f.fact_type.title()
    else:
        head = f"{f.label} ({f.fact_type})"
    return f"{head}: {f.value.rstrip('.')} - confirmed from {doc.category} document, page {f.page_no}."


def review_fact(db: Session, fact: ExtractedFact, *, user_id: str, decision: str, corrected_value: str | None) -> ExtractedFact:
    if decision not in ("confirm", "reject"):
        raise ValueError("decision must be confirm or reject")
    # Remove any previous index entry for this fact (re-review is idempotent).
    db.execute(delete(Chunk).where(Chunk.source_type == "fact", Chunk.source_id == fact.id))
    fact.reviewed_by, fact.reviewed_at = user_id, now()
    if decision == "reject":
        fact.status = "rejected"
    else:
        if corrected_value and corrected_value.strip() != fact.value:
            fact.original_value = fact.original_value or fact.value
            fact.value = corrected_value.strip()
        fact.status = "confirmed"
        doc = db.get(Document, fact.document_id)
        assert doc is not None
        ch = Chunk(
            source_type="fact", source_id=fact.id, recipient_id=fact.recipient_id, document_id=fact.document_id,
            title=f"{fact.label} ({fact.fact_type})", text=fact_chunk_text(fact, doc), source_version="1",
        )
        db.add(ch)
        db.flush()
        index_chunks(db, [ch])
    audit.record(db, actor=user_id, action=f"fact.{decision}", decision="info", reason="human review",
                 recipient_id=fact.recipient_id, resource=f"fact:{fact.id}")
    db.commit()
    return fact


def pending_count(db: Session, recipient_id: str) -> int:
    return len(db.execute(select(ExtractedFact.id).where(
        ExtractedFact.recipient_id == recipient_id, ExtractedFact.status == "pending")).all())
