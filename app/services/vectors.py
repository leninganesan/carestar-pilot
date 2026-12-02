"""Permission-filtered vector retrieval.

The authorization filter is part of the query itself: candidate rows are restricted to
approved knowledge for the recipient's jurisdictions plus chunks whose recipient_id is the
single selected recipient that the caller is authorized for. Unauthorized rows are never
scored, so they can never reach a prompt.

Backends: `numpy` (portable; SQLite or Postgres) and `pgvector` (Aurora PostgreSQL with
pgvector, HNSW index, cosine distance)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from app.adapters.embeddings import get_embedder
from app.config import get_settings
from app.db import is_postgres
from app.models import Chunk


@dataclass
class Hit:
    chunk: Chunk
    score: float


def _backend() -> str:
    b = get_settings().vector_backend
    if b == "auto":
        return "pgvector" if is_postgres() else "numpy"
    return b


def ensure_pgvector(db: Session) -> None:
    if _backend() != "pgvector":
        return
    dim = get_settings().embedding_dim
    db.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    db.execute(text(f"ALTER TABLE chunks ADD COLUMN IF NOT EXISTS embedding_v vector({dim})"))
    db.execute(text("CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON chunks USING hnsw (embedding_v vector_cosine_ops)"))
    db.commit()


def index_chunks(db: Session, chunks: list[Chunk]) -> None:
    if not chunks:
        return
    emb = get_embedder()
    vecs = emb.embed([f"{c.title}\n{c.text}" for c in chunks])
    for c, v in zip(chunks, vecs, strict=True):
        c.embedding = v
        c.embedding_model = emb.model_id
    db.flush()
    if _backend() == "pgvector":
        for c, v in zip(chunks, vecs, strict=True):
            db.execute(
                text("UPDATE chunks SET embedding_v = CAST(:v AS vector) WHERE id = :id"),
                {"v": "[" + ",".join(f"{x:.6f}" for x in v) + "]", "id": c.id},
            )


def search(db: Session, query: str, *, recipient_id: str, jurisdictions: list[str], top_k: int) -> list[Hit]:
    qv = get_embedder().embed([query])[0]
    scope = or_(
        (Chunk.source_type == "knowledge") & Chunk.jurisdiction.in_(jurisdictions),
        (Chunk.source_type != "knowledge") & (Chunk.recipient_id == recipient_id),
    )
    if _backend() == "pgvector":
        qs = "[" + ",".join(f"{x:.6f}" for x in qv) + "]"
        rows = db.execute(
            select(Chunk, text("1 - (chunks.embedding_v <=> CAST(:q AS vector)) AS score"))
            .where(scope)
            .order_by(text("chunks.embedding_v <=> CAST(:q AS vector)"))
            .limit(top_k),
            {"q": qs},
        ).all()
        return [Hit(c, float(s)) for c, s in rows]
    rows = db.execute(select(Chunk).where(scope, Chunk.embedding.is_not(None))).scalars().all()
    if not rows:
        return []
    m = np.array([r.embedding for r in rows], dtype=np.float32)
    scores = m @ np.array(qv, dtype=np.float32)
    order = np.argsort(-scores)[:top_k]
    return [Hit(rows[i], float(scores[i])) for i in order]
