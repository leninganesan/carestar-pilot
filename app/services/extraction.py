"""Source-linked fact extraction.

Every fact carries (page_no, char_start, char_end, source_quote) and `verify_span` proves the
quote is literally present at that span in the derived page text. LLM-proposed facts whose
quote cannot be located verbatim are discarded: the model can suggest, but only the source
document can substantiate.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

SECTION_TYPES = {
    "medications": "medication",
    "current medications": "medication",
    "medication list": "medication",
    "allergies": "allergy",
    "diagnoses": "diagnosis",
    "assessment": "diagnosis",
    "problem list": "diagnosis",
    "follow-up": "appointment",
    "follow up": "appointment",
    "upcoming appointments": "appointment",
    "instructions": "instruction",
    "care instructions": "instruction",
    "discharge instructions": "instruction",
}

KEY_VALUE = {
    "member id": ("insurance", "Member ID"),
    "group number": ("insurance", "Group number"),
    "plan name": ("insurance", "Plan"),
    "plan": ("insurance", "Plan"),
    "insurer": ("insurance", "Insurer"),
    "copay": ("insurance", "Copay"),
    "specialist copay": ("insurance", "Specialist copay"),
    "prior authorization": ("insurance", "Prior authorization"),
    "pharmacy benefit": ("insurance", "Pharmacy benefit"),
    "agent": ("legal", "Agent"),
    "alternate agent": ("legal", "Alternate agent"),
    "principal": ("legal", "Principal"),
    "document type": ("legal", "Document type"),
    "effective date": ("legal", "Effective date"),
    "primary care physician": ("provider", "Primary care physician"),
    "attending physician": ("provider", "Attending physician"),
    "provider": ("provider", "Provider"),
}

SECTION_RE = re.compile(r"^\s*([A-Za-z][A-Za-z /-]{2,40}):\s*(.*)$")
BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.+?)\s*$")


@dataclass
class FactCandidate:
    fact_type: str
    label: str
    value: str
    page_no: int
    char_start: int
    char_end: int
    source_quote: str
    extractor: str
    confidence: float


def _label_for(fact_type: str, value: str) -> str:
    if fact_type == "medication":
        return value.split()[0].strip(",;").title()
    if fact_type == "allergy":
        return value.split("(")[0].strip().title()
    if fact_type == "appointment":
        return value[:60]
    return value[:60]


def rule_extract(page_text: str, page_no: int) -> list[FactCandidate]:
    out: list[FactCandidate] = []
    section: str | None = None
    pos = 0
    for line in page_text.splitlines(keepends=True):
        start = pos
        pos += len(line)
        raw = line.rstrip("\r\n")
        if not raw.strip():
            section = None if section in ("allergy",) else section
            continue
        b = BULLET_RE.match(raw)
        if b and section:
            val = b.group(1)
            s = start + raw.index(val)
            out.append(FactCandidate(section, _label_for(section, val), val, page_no, s, s + len(val), val, "rules_v1", 0.9))
            continue
        m = SECTION_RE.match(raw)
        if m:
            key = m.group(1).strip().lower()
            rest = m.group(2).strip()
            if key in SECTION_TYPES:
                section = SECTION_TYPES[key]
                if rest:  # inline list "Allergies: Penicillin (rash); Sulfa"
                    off = start + raw.index(rest)
                    for part in re.split(r";\s*", rest):
                        if not part.strip():
                            continue
                        ps = off + rest.index(part)
                        if part.lower().startswith(("none", "nkda", "no known")):
                            # An explicit "none" is a consequential fact too (e.g. no known allergies).
                            label = f"No known {section if section != 'allergy' else 'allergies'}"
                            out.append(FactCandidate(section, label, label, page_no, ps, ps + len(part), part, "rules_v1", 0.85))
                            continue
                        out.append(
                            FactCandidate(section, _label_for(section, part), part, page_no, ps, ps + len(part), part, "rules_v1", 0.85)
                        )
                continue
            if key in KEY_VALUE and rest:
                ftype, label = KEY_VALUE[key]
                s = start + raw.index(rest)
                out.append(FactCandidate(ftype, label, rest, page_no, s, s + len(rest), raw.strip(), "rules_v1", 0.95))
                # make the quote span the whole "Key: value" line for reviewer context
                out[-1].char_start = start + raw.index(raw.strip())
                out[-1].char_end = out[-1].char_start + len(raw.strip())
                section = None
                continue
            section = None
    return out


def verify_span(page_text: str, c: FactCandidate) -> bool:
    return 0 <= c.char_start < c.char_end <= len(page_text) and page_text[c.char_start : c.char_end] == c.source_quote


def from_llm(page_text: str, page_no: int, proposals: list[dict], model_id: str) -> list[FactCandidate]:
    """Anchor LLM proposals to the page. Unanchorable quotes are dropped (hallucination guard)."""
    out = []
    for p in proposals:
        quote = str(p.get("quote", "")).strip()
        if not quote:
            continue
        idx = page_text.find(quote)
        if idx < 0:
            continue
        out.append(
            FactCandidate(
                str(p.get("fact_type", "instruction")),
                str(p.get("label", quote[:60])),
                str(p.get("value", quote)),
                page_no,
                idx,
                idx + len(quote),
                quote,
                f"llm:{model_id}",
                0.75,
            )
        )
    return out
