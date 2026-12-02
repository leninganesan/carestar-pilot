"""Approved knowledge base. Articles are versioned markdown files with approval metadata;
only files with approval metadata are loaded, and re-loading replaces prior versions in the
index so guidance always cites the current approved version."""
from __future__ import annotations

import glob
import os

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models import Chunk, KnowledgeArticle
from app.services.vectors import index_chunks

KB_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "knowledge")


def parse(path: str) -> tuple[dict, str]:
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    _, fm, body = raw.split("---", 2)
    meta = {}
    for line in fm.strip().splitlines():
        k, v = line.split(":", 1)
        meta[k.strip()] = v.strip()
    return meta, body.strip()


def split_article(body: str) -> list[str]:
    """Paragraph-level chunks; the action-steps list stays one chunk so steps are cited together."""
    if "Action steps:" in body:
        prose, steps = body.split("Action steps:", 1)
        parts = [p.strip() for p in prose.split("\n\n") if p.strip()]
        return parts + ["Action steps:\n" + steps.strip()]
    return [p.strip() for p in body.split("\n\n") if p.strip()]


def load_knowledge(db: Session, kb_dir: str = KB_DIR) -> int:
    n = 0
    new_chunks = []
    for path in sorted(glob.glob(os.path.join(kb_dir, "*.md"))):
        meta, body = parse(path)
        if not meta.get("approved_by"):
            continue
        db.execute(delete(Chunk).where(Chunk.source_type == "knowledge", Chunk.source_id == meta["id"]))
        db.merge(KnowledgeArticle(
            id=meta["id"], title=meta["title"], jurisdiction=meta["jurisdiction"], version=meta["version"],
            approved_by=meta["approved_by"], approved_on=meta["approved_on"], review_status="approved-demo",
            body=body,
        ))
        for part in split_article(body):
            c = Chunk(source_type="knowledge", source_id=meta["id"], jurisdiction=meta["jurisdiction"],
                      title=meta["title"], text=part, source_version=meta["version"])
            db.add(c)
            new_chunks.append(c)
        n += 1
    db.flush()
    index_chunks(db, new_chunks)
    db.commit()
    return n
