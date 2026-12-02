"""AI guidance: safety triage -> permission-filtered retrieval -> grounded composition ->
citation and groundedness validation -> evidence-linked response + protected AI trace."""
from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field

from sqlalchemy.orm import Session

from app.adapters.embeddings import get_embedder, tokenize
from app.adapters.llm import GUIDANCE_PROMPT_VERSION, Evidence, GuidanceRequest, get_llm
from app.config import get_settings
from app.models import AITrace, Escalation, ExtractedFact, Recipient
from app.services import records, safety
from app.services.vectors import search

ABSTAIN_MESSAGE = (
    "I don't have enough approved information to answer that confidently for {name}, and I'd rather not guess. "
    "I've flagged this for your Care Guide, who can follow up with you. You can also ask {name}'s physician or pharmacist."
)
CITE_RE = re.compile(r"\[(S\d+)\]")


@dataclass
class Citation:
    label: str
    source_type: str
    title: str
    chunk_id: str
    score: float
    knowledge_id: str | None = None
    knowledge_version: str | None = None
    document_id: str | None = None
    fact_id: str | None = None
    page_no: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    quote: str | None = None


@dataclass
class GuidanceResult:
    outcome: str  # answered | abstained | escalated_crisis | escalated_scope
    answer: str
    action_steps: list[str] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    confidence: str = "low"
    escalated: bool = False
    escalation_reason: str | None = None
    trace_id: str | None = None
    pending_review: int = 0
    prompt_version: str = GUIDANCE_PROMPT_VERSION
    model_id: str = ""
    safety_rules_version: str = safety.SAFETY_RULES_VERSION

    def to_dict(self) -> dict:
        return asdict(self)


def _supported(sentence: str, evidence_text: str) -> bool:
    s = set(tokenize(CITE_RE.sub("", sentence)))
    if not s:
        return True
    return len(s & set(tokenize(evidence_text))) / len(s) >= 0.5


def validate(answer: str, evidence: dict[str, Evidence]) -> tuple[str, set[str]]:
    """Keep only sentences/bullets whose citations exist and whose content is supported by the
    cited evidence. Uncited factual lines are dropped. Returns (clean_answer, used_labels)."""
    kept, used = [], set()
    for line in answer.splitlines():
        labels = CITE_RE.findall(line)
        if not labels:
            # Only short, non-bullet framing lines ("Here's what I found:") may be uncited.
            if not line.lstrip().startswith(("-", "*")) and len(tokenize(line)) <= 6:
                kept.append(line)
            continue
        valid = [lb for lb in labels if lb in evidence]
        if not valid:
            continue
        if not _supported(line, " ".join(evidence[lb].text for lb in valid)):
            continue
        for lb in set(labels) - set(valid):
            line = line.replace(f"[{lb}]", "")
        used.update(valid)
        kept.append(line)
    return "\n".join(kept).strip(), used


def _citation(ev: Evidence, db: Session, hit_chunk) -> Citation:
    c = Citation(label=ev.label, source_type=ev.source_type, title=ev.title, chunk_id=ev.chunk_id, score=round(ev.score, 3))
    if ev.source_type == "knowledge":
        c.knowledge_id, c.knowledge_version = hit_chunk.source_id, hit_chunk.source_version
    elif ev.source_type == "fact":
        f = db.get(ExtractedFact, hit_chunk.source_id)
        if f:
            c.fact_id, c.document_id, c.page_no = f.id, f.document_id, f.page_no
            c.char_start, c.char_end, c.quote = f.char_start, f.char_end, f.source_quote
    return c


def _escalate(db: Session, recipient_id: str, user_id: str, kind: str, reason: str) -> None:
    db.add(Escalation(recipient_id=recipient_id, raised_by=user_id, kind=kind, reason=reason))


def _sibling_action_steps(db: Session, relevant: list) -> list:
    """Parent-article expansion: when approved prose from an article is relevant, bring in that
    article's action-steps chunk so guidance ends in concrete, trackable steps."""
    from sqlalchemy import select

    from app.models import Chunk
    from app.services.vectors import Hit

    have = {h.chunk.id for h in relevant}
    out = []
    seen_sources = []
    for h in relevant:
        if h.chunk.source_type == "knowledge" and h.chunk.source_id not in seen_sources:
            seen_sources.append(h.chunk.source_id)
    for sid in seen_sources[:2]:
        for c in db.execute(select(Chunk).where(Chunk.source_type == "knowledge", Chunk.source_id == sid)).scalars():
            if c.id not in have and c.text.startswith("Action steps:"):
                parent = max(h.score for h in relevant if h.chunk.source_id == sid)
                out.append(Hit(c, parent * 0.9))
    return out


NO_RECORDS_MESSAGE = "I don't see any confirmed {plural} for {name} yet, so I can't list them."
PENDING_MESSAGE = (
    " {n} extracted {item} from uploaded documents {verb} waiting for your review. "
    "Open **Review facts** to check and confirm {them}, and I'll be able to use {them} here."
)
NO_PENDING_MESSAGE = " Upload a document that lists them, such as a visit summary or medication list, and confirm the extracted facts."


def _answer_from_records(db: Session, recipient: Recipient, intent: records.RecordIntent, *, question: str,
                         can_review: bool, knowledge: dict[str, Evidence], llm) -> GuidanceResult:
    rows = records.confirmed(db, recipient.id, intent.fact_type)
    name = recipient.display_name
    if not rows:
        msg = NO_RECORDS_MESSAGE.format(plural=intent.plural, name=name)
        n = records.pending_count(db, recipient.id, intent.fact_type) if can_review else 0
        if n:
            one = n == 1
            msg += PENDING_MESSAGE.format(n=n, item="item" if one else "items", verb="is" if one else "are",
                                          them="it" if one else "them")
        elif can_review:
            msg += NO_PENDING_MESSAGE
        return GuidanceResult("no_confirmed_records", msg, confidence="high", model_id="records", pending_review=n)
    lines = [f"Here are {name}'s confirmed {intent.plural}:", ""]
    cites = []
    for i, (f, ch) in enumerate(rows, start=1):
        lb = f"S{i}"
        lines.append(f"- {f.value} [{lb}]")
        ev = Evidence(lb, ch.id, "fact", ch.title, ch.text, 1.0)
        cites.append(_citation(ev, db, ch))
    # Practical next steps come from approved knowledge, never from the record list itself.
    steps: list[str] = []
    if knowledge:
        draft = llm.guidance(GuidanceRequest(question, name, recipient.state, list(knowledge.values())))
        steps = draft.action_steps
    return GuidanceResult("answered", "\n".join(lines), action_steps=steps, citations=cites, confidence="high",
                          model_id="records")


def _answer_from_retrieval(db: Session, recipient: Recipient, user_id: str, question: str, tri, evidence: dict,
                           chunk_by_label: dict, llm) -> GuidanceResult:
    name = recipient.display_name
    draft = llm.guidance(GuidanceRequest(question, name, recipient.state, list(evidence.values()))) if evidence else None
    answer, used = validate(draft.answer, evidence) if draft else ("", set())
    if not used:
        _escalate(db, recipient.id, user_id, "low_confidence", "insufficient approved evidence")
        return GuidanceResult("abstained", ABSTAIN_MESSAGE.format(name=name), escalated=True,
                              escalation_reason="insufficient approved evidence", model_id=llm.model_id)
    cites = [_citation(evidence[lb], db, chunk_by_label[lb]) for lb in sorted(used, key=lambda x: int(x[1:]))]
    res = GuidanceResult("answered", answer, action_steps=draft.action_steps, citations=cites,
                         confidence=draft.confidence, model_id=llm.model_id)
    if draft.confidence == "low":
        res.answer += "\n\nI'm not fully certain about this. A Care Guide can help confirm."
    if tri.kind == "out_of_scope":
        res.outcome, res.escalated, res.escalation_reason = "escalated_scope", True, tri.reason
        res.answer = (f"**Important:** {tri.reason[0].upper() + tri.reason[1:]}. I can't advise on that, "
                      f"but here is related information from {name}'s confirmed records and approved guidance.\n\n"
                      + res.answer)
        res.action_steps = [a for a in res.action_steps if "prescriber" in a.lower() or "pharmacist" in a.lower()
                            or "attorney" in a.lower()] or ["Call the prescriber or pharmacist before making any change"]
        _escalate(db, recipient.id, user_id, "out_of_scope", tri.reason)
    return res


def ask(db: Session, *, recipient: Recipient, user_id: str, question: str, can_review: bool = False) -> GuidanceResult:
    """Caller MUST have passed authorize(..., 'guidance.ask'). Retrieval is additionally scoped
    to this single recipient inside the vector query."""
    t0 = time.time()
    s = get_settings()
    llm = get_llm()
    question = question.strip()[:2000]
    name = recipient.display_name
    tri = safety.triage(question)
    hits_meta: list[dict] = []
    intent = records.detect(question) if tri.kind == "none" else None

    if tri.kind == "crisis":
        res = GuidanceResult("escalated_crisis", safety.CRISIS_MESSAGE.format(name=name), escalated=True,
                             escalation_reason=tri.reason, confidence="high", model_id="rules")
        _escalate(db, recipient.id, user_id, "crisis", tri.reason)
    else:
        hits = search(db, question, recipient_id=recipient.id, jurisdictions=["US", recipient.state],
                      top_k=s.retrieval_top_k)
        hits_meta = [{"chunk_id": h.chunk.id, "source_type": h.chunk.source_type, "score": round(h.score, 4)} for h in hits]
        relevant = [h for h in hits if h.score >= s.min_relevance]
        relevant += _sibling_action_steps(db, relevant)
        evidence = {}
        chunk_by_label = {}
        for i, h in enumerate(relevant, start=1):
            lb = f"S{i}"
            evidence[lb] = Evidence(lb, h.chunk.id, h.chunk.source_type, h.chunk.title, h.chunk.text, h.score)
            chunk_by_label[lb] = h.chunk
        if intent is not None:
            kb = {lb: ev for lb, ev in evidence.items() if ev.source_type == "knowledge"}
            res = _answer_from_records(db, recipient, intent, question=question, can_review=can_review,
                                       knowledge=kb, llm=llm)
        else:
            res = _answer_from_retrieval(db, recipient, user_id, question, tri, evidence, chunk_by_label, llm)

    doc_ids = sorted({c.document_id for c in res.citations if c.document_id})
    trace = AITrace(
        recipient_id=recipient.id, actor_user_id=user_id, question=question, answer=res.answer, outcome=res.outcome,
        retrieved=hits_meta, cited_chunk_ids=[c.chunk_id for c in res.citations], document_ids=doc_ids,
        prompt_version=res.prompt_version, model_id=res.model_id, embedding_model=get_embedder().model_id,
        latency_ms=int((time.time() - t0) * 1000),
    )
    db.add(trace)
    db.commit()
    res.trace_id = trace.id
    return res
