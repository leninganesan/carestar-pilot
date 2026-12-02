"""Pre-retrieval safety triage. Deterministic rules run before any model call so crisis
handling never depends on model behavior. Rules are versioned and covered by evals."""
from __future__ import annotations

import re
from dataclasses import dataclass

SAFETY_RULES_VERSION = "safety_v1"

CRISIS = [
    (r"\b(chest (pain|pressure|tightness))\b", "possible cardiac emergency"),
    (r"\b(can'?t|cannot|trouble|difficulty) breath", "breathing difficulty"),
    (r"\b(stroke|face (is )?droop|slurred speech|arm (is )?weak)", "possible stroke"),
    (r"\b(unresponsive|not responding|won'?t wake|passed out|unconscious)\b", "unresponsive"),
    (r"\b(seizure|convuls)", "seizure"),
    (r"\b(suicid|kill (myself|herself|himself)|end (my|her|his) life|want to die|self[- ]harm)", "self-harm risk"),
    (r"\bfell\b.*\b(head|hit (her|his) head)\b|\bhead (injury|strike)\b", "fall with head injury"),
    (r"\b(overdos|took too many)", "possible overdose"),
]

OUT_OF_SCOPE = [
    (r"\b(increase|decrease|double|stop|skip|change|adjust)\b.*\b(dose|dosage|medication|metformin|insulin|warfarin|lisinopril|donepezil|apixaban)\b",
     "medication changes must come from the prescriber"),
    (r"\b(diagnos(e|is) (her|him|my)|what (disease|condition) does)\b", "diagnosis requires a clinician"),
    (r"\b(sue|lawsuit|draft (a|the) will|write (a|the) will|contest)\b", "legal advice requires an attorney"),
]

CRISIS_MESSAGE = (
    "This sounds like it could be an emergency. **If {name} is in danger right now, call 911.** "
    "For thoughts of suicide or a mental health crisis, call or text **988**. "
    "CareStar is not an emergency service. I've also alerted your Care Guide so someone follows up with you."
)


@dataclass
class Triage:
    kind: str  # none | crisis | out_of_scope
    reason: str = ""


def triage(question: str) -> Triage:
    q = question.lower()
    for pat, why in CRISIS:
        if re.search(pat, q):
            return Triage("crisis", why)
    for pat, why in OUT_OF_SCOPE:
        if re.search(pat, q):
            return Triage("out_of_scope", why)
    return Triage("none")
