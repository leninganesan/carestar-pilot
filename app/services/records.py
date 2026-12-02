"""Direct record questions ("What medications is she taking?") are answered from the
recipient's confirmed structured facts, not from free-text retrieval. This makes the answer
complete (every confirmed item, each cited to its document span) and makes the empty case
explicit: "none confirmed yet", plus how many extracted items are waiting for review when the
caller is allowed to review them. Pending facts are counted, never shown."""
from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Chunk, ExtractedFact

_PRONOUN = r"(she|he|they|mom|mum|dad|mother|father|\w+)"

INTENTS: list[tuple[str, str, list[str]]] = [
    ("medication", "medications", [
        r"\b(what|which|list|current|all)\b.*\b(medications?|meds|medicines?|pills|prescriptions?)\b",
        rf"\bwhat (is|are|does) {_PRONOUN} (taking|on|take)\b",
        r"\bmedication list\b",
    ]),
    ("allergy", "allergies", [
        r"\b(any|what|which|list|known)\b.*\ballerg(y|ies)\b",
    ]),
    ("appointment", "appointments", [
        r"\b(when is|when's|next|upcoming|list|scheduled)\b.*\b(appointments?|follow[- ]?ups?)\b",
        r"\bwhat appointments\b",
    ]),
    ("diagnosis", "diagnoses", [
        r"\b(what|which|list)\b.*\b(diagnos[ie]s|conditions|health problems)\b",
    ]),
]


@dataclass
class RecordIntent:
    fact_type: str
    plural: str


def detect(question: str) -> RecordIntent | None:
    q = question.lower()
    for ftype, plural, pats in INTENTS:
        if any(re.search(p, q) for p in pats):
            return RecordIntent(ftype, plural)
    return None


def confirmed(db: Session, recipient_id: str, fact_type: str) -> list[tuple[ExtractedFact, Chunk]]:
    rows = db.execute(
        select(ExtractedFact, Chunk)
        .join(Chunk, (Chunk.source_type == "fact") & (Chunk.source_id == ExtractedFact.id))
        .where(ExtractedFact.recipient_id == recipient_id, Chunk.recipient_id == recipient_id,
               ExtractedFact.fact_type == fact_type, ExtractedFact.status == "confirmed")
        .order_by(ExtractedFact.label)
    ).all()
    return [(f, c) for f, c in rows]


def pending_count(db: Session, recipient_id: str, fact_type: str) -> int:
    return db.scalar(select(func.count()).where(
        ExtractedFact.recipient_id == recipient_id, ExtractedFact.fact_type == fact_type,
        ExtractedFact.status == "pending")) or 0
