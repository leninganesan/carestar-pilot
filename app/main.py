from __future__ import annotations

import math
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.storage import get_store
from app.api.schemas import (
    ActionIn,
    ActionPatch,
    AskIn,
    ConsentIn,
    FeedbackIn,
    GuideNoteIn,
    LoginIn,
    NoteDecisionIn,
    RecipientIn,
    ReviewIn,
)
from app.config import get_settings
from app.db import Base, engine, get_db
from app.models import (
    ActionItem,
    AITrace,
    AuditEvent,
    Chunk,
    ConsentGrant,
    DeletionReceipt,
    Document,
    Escalation,
    ExtractedFact,
    GuideNote,
    KnowledgeArticle,
    Membership,
    Recipient,
    User,
    now,
)
from app.security import audit
from app.security.auth import current_principal, issue_token, totp, verify_password, verify_totp
from app.security.authz import ALL_SCOPES, Principal, authorize, decide, recipients_for
from app.services import deletion, documents, finance, guidance
from app.services.vectors import ensure_pgvector, index_chunks

STATIC = os.path.join(os.path.dirname(__file__), "static")


def init_db() -> None:
    Base.metadata.create_all(engine())
    from app.db import SessionLocal

    with SessionLocal() as db:
        ensure_pgvector(db)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="CareStar Pilot API", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp: Response = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'"
    )
    return resp


Db = Depends(get_db)
Me = Depends(current_principal)


def _recipient(db: Session, rid: str) -> Recipient:
    r = db.get(Recipient, rid)
    if r is None:
        raise HTTPException(404, "Not found")
    return r


# ---------------- auth ----------------


@app.post("/api/auth/login")
def login(body: LoginIn, db: Session = Db):
    u = db.execute(select(User).where(User.username == body.username)).scalar_one_or_none()
    if u is None or not verify_password(body.password, u.password_hash):
        audit.record(db, actor=None, action="auth.login", decision="deny", reason="bad credentials")
        db.commit()
        raise HTTPException(401, "Invalid credentials")
    mfa = bool(body.totp and u.totp_secret and verify_totp(u.totp_secret, body.totp))
    if u.mfa_required and not mfa:
        audit.record(db, actor=u.id, action="auth.login", decision="deny", reason="mfa required")
        db.commit()
        return JSONResponse({"mfa_required": True}, status_code=401)
    audit.record(db, actor=u.id, action="auth.login", decision="allow", reason=f"mfa={mfa}")
    db.commit()
    return {"token": issue_token(u, mfa), "user": {"id": u.id, "role": u.role, "display_name": u.display_name}}


@app.get("/api/demo/personas")
def demo_personas(db: Session = Db):
    """DEMO ONLY: lists synthetic personas and their current TOTP code so reviewers can walk
    the MFA flow without an authenticator app. Disabled when DEMO_MODE=false."""
    if not get_settings().demo_mode:
        raise HTTPException(404)
    out = []
    for u in db.execute(select(User).order_by(User.role, User.username)).scalars():
        out.append({"username": u.username, "display_name": u.display_name, "role": u.role,
                    "password": "CareStar-demo-2026", "mfa_required": u.mfa_required,
                    "current_totp": totp(u.totp_secret) if u.totp_secret else None})
    return out


@app.get("/api/me")
def me(p: Principal = Me, db: Session = Db):
    rows = []
    for rid in recipients_for(db, p, "recipient.read"):
        r = db.get(Recipient, rid)
        if r is None:
            continue
        perms = [perm for perm in ("facts.read", "facts.confirm", "documents.read", "documents.write", "guidance.ask",
                                   "consent.manage", "notes.write", "notes.decide", "actions.write", "recipient.delete")
                 if decide(db, p, rid, perm).allowed]
        rows.append({"id": r.id, "display_name": r.display_name, "relationship_label": r.relationship_label,
                     "state": r.state, "permissions": perms})
    rows.sort(key=lambda x: x["display_name"])
    return {"user": {"id": p.user_id, "role": p.role, "display_name": p.display_name, "mfa": p.mfa}, "recipients": rows}


# ---------------- recipients ----------------


@app.post("/api/recipients", status_code=201)
def create_recipient(body: RecipientIn, p: Principal = Me, db: Session = Db):
    if p.role != "caregiver":
        raise HTTPException(403, "Only caregivers create recipient profiles")
    r = Recipient(display_name=body.display_name, relationship_label=body.relationship_label,
                  state=body.state.upper(), birth_year=body.birth_year)
    db.add(r)
    db.flush()
    db.add(Membership(user_id=p.user_id, recipient_id=r.id, role="owner"))
    audit.record(db, actor=p.user_id, action="recipient.create", decision="info", reason="owner", recipient_id=r.id)
    db.commit()
    return {"id": r.id}


@app.get("/api/recipients/{rid}")
def get_recipient(rid: str, p: Principal = Me, db: Session = Db):
    authorize(db, p, rid, "recipient.read")
    r = _recipient(db, rid)
    pending = documents.pending_count(db, rid) if decide(db, p, rid, "facts.confirm").allowed else 0
    confirmed = db.scalar(select(func.count()).where(ExtractedFact.recipient_id == rid, ExtractedFact.status == "confirmed"))
    open_actions = db.scalar(select(func.count()).where(ActionItem.recipient_id == rid, ActionItem.done.is_(False)))
    return {"id": r.id, "display_name": r.display_name, "relationship_label": r.relationship_label, "state": r.state,
            "birth_year": r.birth_year, "pending_facts": pending, "confirmed_facts": confirmed, "open_actions": open_actions}


@app.delete("/api/recipients/{rid}")
def delete_recipient(rid: str, p: Principal = Me, db: Session = Db):
    authorize(db, p, rid, "recipient.delete")
    rec = deletion.delete_recipient(db, _recipient(db, rid), user_id=p.user_id)
    return {"receipt_id": rec.id, "counts": rec.counts, "verified_clean": rec.verified_clean}


# ---------------- documents ----------------


def _doc_out(d: Document) -> dict:
    return {"id": d.id, "filename": d.filename, "category": d.category, "status": d.status, "status_detail": d.status_detail,
            "size_bytes": d.size_bytes, "version": d.version, "replaces_document_id": d.replaces_document_id,
            "content_type": d.content_type, "created_at": d.created_at.isoformat()}


@app.get("/api/recipients/{rid}/documents")
def list_documents(rid: str, p: Principal = Me, db: Session = Db):
    authorize(db, p, rid, "documents.read")
    docs = db.execute(select(Document).where(Document.recipient_id == rid).order_by(Document.created_at.desc())).scalars()
    return [_doc_out(d) for d in docs]


@app.post("/api/recipients/{rid}/documents", status_code=201)
async def upload_document(
    rid: str, file: UploadFile = File(...), category: str = Form("medical"), replaces: str | None = Form(None),
    p: Principal = Me, db: Session = Db,
):
    s = get_settings()
    authorize(db, p, rid, "documents.write")
    if category not in ("medical", "legal", "insurance", "other"):
        raise HTTPException(422, "invalid category")
    ctype = (file.content_type or "").split(";")[0]
    if ctype not in s.allowed_content_types:
        raise HTTPException(415, f"Unsupported type {ctype}")
    data = await file.read(s.max_upload_bytes + 1)
    if len(data) > s.max_upload_bytes:
        raise HTTPException(413, "File too large")
    try:
        doc = documents.create_document(db, recipient_id=rid, user_id=p.user_id, filename=file.filename or "upload",
                                        content_type=ctype, data=data, category=category, replaces=replaces or None)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return _doc_out(doc)


def _load_doc(db: Session, did: str) -> Document:
    d = db.get(Document, did)
    if d is None:
        raise HTTPException(404, "Not found")
    return d


@app.get("/api/documents/{did}")
def get_document(did: str, p: Principal = Me, db: Session = Db):
    d = _load_doc(db, did)
    authorize(db, p, d.recipient_id, "documents.read", resource=f"document:{did}")
    return _doc_out(d) | {"pages": [{"page_no": pg.page_no, "text": pg.text} for pg in d.pages]}


@app.get("/api/documents/{did}/original")
def download_original(did: str, p: Principal = Me, db: Session = Db):
    d = _load_doc(db, did)
    authorize(db, p, d.recipient_id, "documents.read", resource=f"document:{did}:original")
    if d.status == "quarantined":
        raise HTTPException(409, "Quarantined")
    return Response(get_store().get(d.storage_key), media_type=d.content_type,
                    headers={"Content-Disposition": f'attachment; filename="{d.filename}"'})


@app.delete("/api/documents/{did}")
def delete_document(did: str, p: Principal = Me, db: Session = Db):
    d = _load_doc(db, did)
    authorize(db, p, d.recipient_id, "documents.delete", resource=f"document:{did}")
    rec = deletion.delete_document(db, d, user_id=p.user_id)
    return {"receipt_id": rec.id, "counts": rec.counts, "verified_clean": rec.verified_clean}


# ---------------- facts ----------------


def _fact_out(f: ExtractedFact, doc: Document | None) -> dict:
    return {"id": f.id, "fact_type": f.fact_type, "label": f.label, "value": f.value, "status": f.status,
            "document_id": f.document_id, "document_filename": doc.filename if doc else None, "page_no": f.page_no,
            "char_start": f.char_start, "char_end": f.char_end, "source_quote": f.source_quote,
            "extractor": f.extractor, "confidence": f.confidence, "original_value": f.original_value}


@app.get("/api/recipients/{rid}/facts")
def list_facts(rid: str, status: str | None = None, p: Principal = Me, db: Session = Db):
    authorize(db, p, rid, "facts.read")
    q = select(ExtractedFact).where(ExtractedFact.recipient_id == rid)
    # Staff without confirm scope see only approved (confirmed) facts (Appendix A.2).
    if not decide(db, p, rid, "facts.confirm").allowed:
        q = q.where(ExtractedFact.status == "confirmed")
    elif status:
        q = q.where(ExtractedFact.status == status)
    facts = db.execute(q.order_by(ExtractedFact.fact_type, ExtractedFact.label)).scalars().all()
    docs = {d.id: d for d in db.execute(select(Document).where(Document.recipient_id == rid)).scalars()}
    return [_fact_out(f, docs.get(f.document_id)) for f in facts]


@app.post("/api/facts/{fid}/review")
def review_fact(fid: str, body: ReviewIn, p: Principal = Me, db: Session = Db):
    f = db.get(ExtractedFact, fid)
    if f is None:
        raise HTTPException(404, "Not found")
    authorize(db, p, f.recipient_id, "facts.confirm", resource=f"fact:{fid}")
    f = documents.review_fact(db, f, user_id=p.user_id, decision=body.decision, corrected_value=body.corrected_value)
    return _fact_out(f, db.get(Document, f.document_id))


# ---------------- guidance ----------------


@app.post("/api/recipients/{rid}/guidance")
def ask_guidance(rid: str, body: AskIn, p: Principal = Me, db: Session = Db):
    authorize(db, p, rid, "guidance.ask")
    can_review = decide(db, p, rid, "facts.confirm").allowed
    return guidance.ask(db, recipient=_recipient(db, rid), user_id=p.user_id, question=body.question,
                        can_review=can_review).to_dict()


@app.post("/api/guidance/{trace_id}/feedback")
def guidance_feedback(trace_id: str, body: FeedbackIn, p: Principal = Me, db: Session = Db):
    t = db.get(AITrace, trace_id)
    if t is None or t.actor_user_id != p.user_id:
        raise HTTPException(404, "Not found")
    t.feedback = body.rating
    db.commit()
    return {"ok": True}


@app.post("/api/cost-scenarios")
def cost_scenarios(body: finance.CostInputs, p: Principal = Me):
    return finance.scenarios(body)


# ---------------- actions ----------------


@app.get("/api/recipients/{rid}/actions")
def list_actions(rid: str, p: Principal = Me, db: Session = Db):
    authorize(db, p, rid, "actions.read")
    rows = db.execute(select(ActionItem).where(ActionItem.recipient_id == rid).order_by(ActionItem.done, ActionItem.created_at)).scalars()
    return [{"id": a.id, "text": a.text, "source": a.source, "due_date": a.due_date, "done": a.done} for a in rows]


@app.post("/api/recipients/{rid}/actions", status_code=201)
def add_action(rid: str, body: ActionIn, p: Principal = Me, db: Session = Db):
    authorize(db, p, rid, "actions.write")
    a = ActionItem(recipient_id=rid, created_by=p.user_id, text=body.text, source=body.source, due_date=body.due_date)
    db.add(a)
    db.commit()
    return {"id": a.id}


@app.patch("/api/actions/{aid}")
def patch_action(aid: str, body: ActionPatch, p: Principal = Me, db: Session = Db):
    a = db.get(ActionItem, aid)
    if a is None:
        raise HTTPException(404, "Not found")
    authorize(db, p, a.recipient_id, "actions.write")
    a.done = body.done
    db.commit()
    return {"ok": True}


# ---------------- consent ----------------


def _grant_out(g: ConsentGrant, db: Session) -> dict:
    u = db.get(User, g.grantee_user_id)
    exp = g.expires_at.replace(tzinfo=UTC) if g.expires_at and g.expires_at.tzinfo is None else g.expires_at
    active = g.revoked_at is None and (exp is None or exp > datetime.now(UTC))
    return {"id": g.id, "grantee": u.display_name if u else "?", "grantee_username": u.username if u else "?",
            "scopes": g.scopes, "purpose": g.purpose, "granted_at": g.granted_at.isoformat(),
            "expires_at": exp.isoformat() if exp else None, "revoked_at": g.revoked_at.isoformat() if g.revoked_at else None,
            "active": active}


@app.get("/api/recipients/{rid}/consents")
def list_consents(rid: str, p: Principal = Me, db: Session = Db):
    authorize(db, p, rid, "consent.manage")
    rows = db.execute(select(ConsentGrant).where(ConsentGrant.recipient_id == rid).order_by(ConsentGrant.granted_at.desc())).scalars()
    return {"available_scopes": ALL_SCOPES, "grants": [_grant_out(g, db) for g in rows]}


@app.post("/api/recipients/{rid}/consents", status_code=201)
def grant_consent(rid: str, body: ConsentIn, p: Principal = Me, db: Session = Db):
    authorize(db, p, rid, "consent.manage")
    bad = set(body.scopes) - set(ALL_SCOPES)
    if bad or not body.scopes:
        raise HTTPException(422, f"invalid scopes {sorted(bad)}")
    g_user = db.execute(select(User).where(User.username == body.grantee_username)).scalar_one_or_none()
    if g_user is None or g_user.role != "guide":
        raise HTTPException(422, "Consent can only be granted to a named Care Guide")
    g = ConsentGrant(recipient_id=rid, grantee_user_id=g_user.id, granted_by_user_id=p.user_id, scopes=sorted(set(body.scopes)),
                     purpose=body.purpose, expires_at=now() + timedelta(days=body.days))
    db.add(g)
    db.flush()
    audit.record(db, actor=p.user_id, action="consent.grant", decision="info", reason=",".join(g.scopes),
                 recipient_id=rid, resource=f"consent:{g.id}")
    db.commit()
    return _grant_out(g, db)


@app.post("/api/consents/{gid}/revoke")
def revoke_consent(gid: str, p: Principal = Me, db: Session = Db):
    g = db.get(ConsentGrant, gid)
    if g is None:
        raise HTTPException(404, "Not found")
    authorize(db, p, g.recipient_id, "consent.manage")
    g.revoked_at = now()
    audit.record(db, actor=p.user_id, action="consent.revoke", decision="info", reason="revoked by caregiver",
                 recipient_id=g.recipient_id, resource=f"consent:{g.id}")
    db.commit()
    return _grant_out(g, db)


# ---------------- care guide workspace ----------------


@app.get("/api/guide/caseload")
def caseload(p: Principal = Me, db: Session = Db):
    if p.role != "guide":
        raise HTTPException(403, "Care Guides only")
    out = []
    for rid in recipients_for(db, p, "recipient.read"):
        r = db.get(Recipient, rid)
        g = db.execute(select(ConsentGrant).where(ConsentGrant.recipient_id == rid, ConsentGrant.grantee_user_id == p.user_id,
                                                  ConsentGrant.revoked_at.is_(None))).scalars().first()
        esc = db.scalar(select(func.count()).where(Escalation.recipient_id == rid, Escalation.status == "open"))
        out.append({"recipient_id": rid, "display_name": r.display_name if r else "?", "scopes": g.scopes if g else [],
                    "purpose": g.purpose if g else "", "open_escalations": esc})
    return out


@app.get("/api/recipients/{rid}/escalations")
def list_escalations(rid: str, p: Principal = Me, db: Session = Db):
    authorize(db, p, rid, "recipient.read")
    rows = db.execute(select(Escalation).where(Escalation.recipient_id == rid).order_by(Escalation.created_at.desc())).scalars()
    return [{"id": e.id, "kind": e.kind, "reason": e.reason, "status": e.status, "created_at": e.created_at.isoformat()} for e in rows]


@app.get("/api/recipients/{rid}/guide-notes")
def list_notes(rid: str, p: Principal = Me, db: Session = Db):
    authorize(db, p, rid, "recipient.read")
    rows = db.execute(select(GuideNote).where(GuideNote.recipient_id == rid).order_by(GuideNote.created_at.desc())).scalars()
    out = []
    for n in rows:
        a = db.get(User, n.author_user_id)
        out.append({"id": n.id, "author": a.display_name if a else "?", "summary": n.summary, "next_steps": n.next_steps,
                    "status": n.status, "created_at": n.created_at.isoformat()})
    return out


@app.post("/api/recipients/{rid}/guide-notes", status_code=201)
def add_note(rid: str, body: GuideNoteIn, p: Principal = Me, db: Session = Db):
    authorize(db, p, rid, "notes.write")
    n = GuideNote(recipient_id=rid, author_user_id=p.user_id, summary=body.summary, next_steps=body.next_steps)
    db.add(n)
    db.commit()
    return {"id": n.id, "status": n.status}


@app.post("/api/guide-notes/{nid}/decision")
def decide_note(nid: str, body: NoteDecisionIn, p: Principal = Me, db: Session = Db):
    n = db.get(GuideNote, nid)
    if n is None:
        raise HTTPException(404, "Not found")
    authorize(db, p, n.recipient_id, "notes.decide", resource=f"note:{nid}")
    if n.status != "proposed":
        raise HTTPException(409, "Already decided")
    n.status, n.decided_at = ("accepted" if body.decision == "accept" else "declined"), now()
    if n.status == "accepted":
        for step in n.next_steps:
            db.add(ActionItem(recipient_id=n.recipient_id, created_by=p.user_id, text=step, source="guide_note"))
        ch = Chunk(source_type="note", source_id=n.id, recipient_id=n.recipient_id, title="Care Guide session summary",
                   text=n.summary + ("\nNext steps: " + "; ".join(n.next_steps) if n.next_steps else ""))
        db.add(ch)
        db.flush()
        index_chunks(db, [ch])
    audit.record(db, actor=p.user_id, action=f"note.{n.status}", decision="info", reason="caregiver decision",
                 recipient_id=n.recipient_id, resource=f"note:{nid}")
    db.commit()
    return {"id": n.id, "status": n.status}


# ---------------- admin (no recipient content) ----------------


def _admin(p: Principal) -> None:
    if p.role != "admin" or not p.mfa:
        raise HTTPException(403, "Admin with MFA only")


@app.get("/api/admin/audit")
def admin_audit(limit: int = 100, p: Principal = Me, db: Session = Db):
    _admin(p)
    rows = db.execute(select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(min(limit, 500))).scalars()
    users = {u.id: u.username for u in db.execute(select(User)).scalars()}
    return [{"seq": e.seq, "at": e.at.isoformat(), "actor": users.get(e.actor_user_id or "", e.actor_user_id), "action": e.action,
             "recipient_id": e.recipient_id, "resource": e.resource, "decision": e.decision, "reason": e.reason,
             "hash": e.hash[:12]} for e in rows]


@app.get("/api/admin/audit/verify")
def admin_audit_verify(p: Principal = Me, db: Session = Db):
    _admin(p)
    ok, bad = audit.verify_chain(db)
    return {"chain_intact": ok, "first_bad_seq": bad, "events": db.scalar(select(func.count()).select_from(AuditEvent))}


@app.get("/api/admin/quality")
def admin_quality(p: Principal = Me, db: Session = Db):
    """Aggregate AI quality/usage analytics only. No questions, answers, or recipient ids."""
    _admin(p)
    traces = db.execute(select(AITrace.outcome, AITrace.feedback, AITrace.latency_ms, AITrace.prompt_version, AITrace.model_id)).all()
    by_outcome: dict[str, int] = {}
    fb = {"helpful": 0, "not_helpful": 0}
    for o, f, _, _, _ in traces:
        by_outcome[o] = by_outcome.get(o, 0) + 1
        if f in fb:
            fb[f] += 1
    lat = sorted(t[2] for t in traces) or [0]
    return {
        "total_requests": len(traces), "by_outcome": by_outcome, "feedback": fb,
        "p50_latency_ms": lat[len(lat) // 2], "p95_latency_ms": lat[min(len(lat) - 1, max(0, math.ceil(len(lat) * 0.95) - 1))],
        "prompt_versions": sorted({t[3] for t in traces}), "models": sorted({t[4] for t in traces}),
        "knowledge_articles": db.scalar(select(func.count()).select_from(KnowledgeArticle)),
        "deletion_receipts": db.scalar(select(func.count()).select_from(DeletionReceipt)),
        "open_escalations": db.scalar(select(func.count()).where(Escalation.status == "open")),
    }


@app.get("/api/health")
def health():
    s = get_settings()
    return {"ok": True, "adapters": {"identity": s.identity_provider, "storage": s.storage_backend, "ocr": s.ocr_backend,
                                     "llm": s.llm_backend, "embeddings": s.embedding_backend, "queue": s.queue_backend,
                                     "vector": s.vector_backend}}


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))
