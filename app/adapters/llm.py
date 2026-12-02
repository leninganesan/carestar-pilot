"""LLM access layer. `local` is a deterministic, extractive composer (no network) used for
dev, CI and reproducible evals. `bedrock` calls the Bedrock Converse API with the configured
model (the RFP's existing Qwen-on-Bedrock baseline by default) and an optional Bedrock
Guardrail. Both return the same Draft shape and go through the same post-validation."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Protocol

from app.adapters.embeddings import tokenize
from app.config import get_settings

PROMPT_DIR = os.path.join(os.path.dirname(__file__), "..", "prompts")
GUIDANCE_PROMPT_VERSION = "guidance_v1"
EXTRACTION_PROMPT_VERSION = "extraction_v1"


def load_prompt(version: str) -> str:
    with open(os.path.join(PROMPT_DIR, f"{version}.txt"), encoding="utf-8") as f:
        return f.read()


@dataclass
class Evidence:
    label: str  # S1, S2...
    chunk_id: str
    source_type: str  # knowledge | fact | note
    title: str
    text: str
    score: float


@dataclass
class GuidanceRequest:
    question: str
    recipient_name: str
    jurisdiction: str
    evidence: list[Evidence]


@dataclass
class Draft:
    answer: str
    action_steps: list[str] = field(default_factory=list)
    confidence: str = "medium"


class LLM(Protocol):
    model_id: str

    def guidance(self, req: GuidanceRequest) -> Draft: ...
    def extract(self, page_text: str) -> list[dict] | None: ...


_SENT = re.compile(r"(?<!\bDr\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)(?<!\bSt\.)(?<!\be\.g\.)(?<=[.!?])\s+")
_ACTION_VERBS = (
    "ask", "call", "bring", "keep", "contact", "review", "consider", "schedule", "write", "check", "request",
    "apply", "talk", "share", "set", "store", "make", "use", "plan", "list", "update", "remove", "install",
)


class LocalComposer:
    """Extractive and deterministic: selects the evidence sentences that best overlap the
    question and stitches them into an empathetic, cited answer."""

    model_id = "local-extractive-v1"

    def guidance(self, req: GuidanceRequest) -> Draft:
        q = set(tokenize(req.question)) - set(tokenize(req.recipient_name))
        scored: list[tuple[float, int, str, str]] = []
        steps: list[str] = []
        for i, ev in enumerate(req.evidence):
            body = ev.text
            if "Action steps:" in body:
                body, acts = body.split("Action steps:", 1)
                topical = bool(set(tokenize(ev.title)) & q)
                for a in acts.strip().splitlines():
                    a = a.strip(" -*\t")
                    if a and len(steps) < 6 and (topical or set(tokenize(a)) & q):
                        steps.append(a)
            for s in _SENT.split(body.strip()):
                s = " ".join(s.split())
                if len(s) < 25 or s.startswith("#"):
                    continue
                overlap = len(q & set(tokenize(s)))
                if overlap:
                    # Recipient-specific confirmed records outrank general knowledge.
                    bonus = 0.75 if ev.source_type in ("fact", "note") else 0.0
                    scored.append((overlap + ev.score + bonus, -i, s, ev.label))
        scored.sort(reverse=True)
        chosen, seen, per_source = [], set(), {}
        for _, _, s, label in scored:
            if s in seen or per_source.get(label, 0) >= 2:
                continue
            seen.add(s)
            per_source[label] = per_source.get(label, 0) + 1
            chosen.append((s, label))
            if len(chosen) == 5:
                break
        if not chosen:
            return Draft(answer="", confidence="low")
        lines = [f"Here's what I found for {req.recipient_name}:", ""]
        for s, label in chosen:
            lines.append(f"- {s} [{label}]")
        if not steps:
            for s, _ in chosen:
                if s.split()[0].lower() in _ACTION_VERBS:
                    steps.append(s.rstrip("."))
        top = max(ev.score for ev in req.evidence)
        conf = "high" if top >= 0.40 else "medium" if top >= 0.22 else "low"
        return Draft(answer="\n".join(lines), action_steps=steps[:5], confidence=conf)

    def extract(self, page_text: str) -> list[dict] | None:
        return None  # rule-based extractor is used locally


class BedrockLLM:
    def __init__(self, model_id: str, region: str, guardrail_id: str = "", guardrail_version: str = "DRAFT"):
        import boto3

        self.client = boto3.client("bedrock-runtime", region_name=region)
        self.model_id = model_id
        self.guardrail = (
            {"guardrailIdentifier": guardrail_id, "guardrailVersion": guardrail_version} if guardrail_id else None
        )

    def _converse(self, system: str, user: str, max_tokens: int = 900) -> str:
        kwargs = {
            "modelId": self.model_id,
            "system": [{"text": system}],
            "messages": [{"role": "user", "content": [{"text": user}]}],
            "inferenceConfig": {"maxTokens": max_tokens, "temperature": 0.1},
        }
        if self.guardrail:
            kwargs["guardrailConfig"] = self.guardrail
        r = self.client.converse(**kwargs)
        return "".join(c.get("text", "") for c in r["output"]["message"]["content"])

    @staticmethod
    def _json(text: str) -> dict:
        m = re.search(r"\{.*\}", text, re.S)
        return json.loads(m.group(0)) if m else {}

    def guidance(self, req: GuidanceRequest) -> Draft:
        ev = "\n\n".join(f"[{e.label}] ({e.source_type}) {e.title}\n{e.text}" for e in req.evidence)
        user = (
            f"Care recipient: {req.recipient_name} (jurisdiction: {req.jurisdiction})\n\n"
            f"Evidence:\n{ev}\n\nCaregiver question: {req.question}"
        )
        data = self._json(self._converse(load_prompt(GUIDANCE_PROMPT_VERSION), user))
        return Draft(
            answer=str(data.get("answer", "")),
            action_steps=[str(s) for s in data.get("action_steps", [])][:5],
            confidence=str(data.get("confidence", "low")),
        )

    def extract(self, page_text: str) -> list[dict] | None:
        data = self._json(self._converse(load_prompt(EXTRACTION_PROMPT_VERSION), page_text, 1500))
        return data.get("facts", [])


_llm: LLM | None = None


def get_llm() -> LLM:
    global _llm
    if _llm is None:
        s = get_settings()
        if s.llm_backend == "bedrock":
            _llm = BedrockLLM(s.bedrock_model_id, s.aws_region, s.bedrock_guardrail_id, s.bedrock_guardrail_version)
        else:
            _llm = LocalComposer()
    return _llm
