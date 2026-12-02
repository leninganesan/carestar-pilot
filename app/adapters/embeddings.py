"""Embeddings. Local: deterministic feature-hashing embedder (no network, reproducible
evals). AWS: Amazon Titan Text Embeddings V2 on Bedrock at the same dimension (256), so
the pgvector schema is identical across environments."""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Protocol

from app.config import get_settings

_STOP = set(
    "a an the and or of to in on for with is are was were be been my our your his her their it this that what "
    "how do does can could should would i me we you he she they at by from as about any if not".split()
)
# Light domain normalization so caregivers' plain words meet clinical words.
_SYN = {
    "meds": "medication", "medicine": "medication", "medicines": "medication", "medications": "medication",
    "pills": "medication", "drug": "medication", "drugs": "medication", "dose": "dosage", "doses": "dosage",
    "allergic": "allergy", "allergies": "allergy", "doctor": "physician", "dr": "physician",
    "appointment": "appointment", "appointments": "appointment", "visit": "appointment", "followup": "appointment",
    "pay": "cost", "afford": "cost", "costs": "cost", "price": "cost", "expensive": "cost", "money": "cost",
    "insurance": "insurance", "coverage": "insurance", "covered": "insurance", "cover": "insurance",
    "medicare": "medicare", "medicaid": "medicaid", "falls": "fall", "fell": "fall", "falling": "fall",
    "tired": "burnout", "exhausted": "burnout", "overwhelmed": "burnout", "stress": "burnout", "stressed": "burnout",
    "break": "respite", "respite": "respite", "nursing": "nursing", "home": "home", "aide": "aide",
    "memory": "dementia", "alzheimers": "dementia", "alzheimer": "dementia", "forgetful": "dementia",
    "poa": "power_of_attorney", "attorney": "power_of_attorney", "power": "power_of_attorney",
    "discharged": "discharge", "hospitalized": "hospital", "hospitalization": "hospital",
    "diabetic": "diabetes", "sugar": "diabetes", "glucose": "diabetes",
}


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    out = []
    for w in words:
        if w in _STOP or len(w) < 2:
            continue
        w = _SYN.get(w, w)
        if len(w) > 6 and w.endswith("ing"):
            w = w[:-3]
        elif len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


class Embedder(Protocol):
    model_id: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    def __init__(self, dim: int = 256):
        self.dim = dim
        self.model_id = f"local-hash-v1-{dim}"

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        toks = tokenize(text)
        feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:], strict=False)]
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            idx = h % self.dim
            sign = 1.0 if (h >> 32) & 1 else -1.0
            v[idx] += sign * (1.0 if "_" not in f else 0.5)
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]


class BedrockTitanEmbedder:
    def __init__(self, model_id: str, region: str, dim: int = 256):
        import boto3

        self.client = boto3.client("bedrock-runtime", region_name=region)
        self.model_id = model_id
        self.dim = dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            body = json.dumps({"inputText": t[:8000], "dimensions": self.dim, "normalize": True})
            r = self.client.invoke_model(modelId=self.model_id, body=body)
            out.append(json.loads(r["body"].read())["embedding"])
        return out


_emb: Embedder | None = None


def get_embedder() -> Embedder:
    global _emb
    if _emb is None:
        s = get_settings()
        if s.embedding_backend == "bedrock":
            _emb = BedrockTitanEmbedder(s.bedrock_embedding_model_id, s.aws_region, s.embedding_dim)
        else:
            _emb = HashingEmbedder(s.embedding_dim)
    return _emb
