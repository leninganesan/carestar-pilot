"""Runtime configuration. Every external dependency is selected by an env var so the
same code runs locally (no AWS account) or on AWS (Appendix A reference architecture)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    env: str = field(default_factory=lambda: _env("CARESTAR_ENV", "local"))
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", "sqlite:///./data/carestar.db"))
    data_dir: str = field(default_factory=lambda: _env("CARESTAR_DATA_DIR", "./data"))

    # Adapter selection: "local" or the AWS service name
    identity_provider: str = field(default_factory=lambda: _env("IDENTITY_PROVIDER", "local"))  # local | cognito
    storage_backend: str = field(default_factory=lambda: _env("STORAGE_BACKEND", "local"))  # local | s3
    ocr_backend: str = field(default_factory=lambda: _env("OCR_BACKEND", "local"))  # local | textract
    llm_backend: str = field(default_factory=lambda: _env("LLM_BACKEND", "local"))  # local | bedrock
    embedding_backend: str = field(default_factory=lambda: _env("EMBEDDING_BACKEND", "local"))  # local | bedrock
    queue_backend: str = field(default_factory=lambda: _env("QUEUE_BACKEND", "inline"))  # inline | sqs
    vector_backend: str = field(default_factory=lambda: _env("VECTOR_BACKEND", "auto"))  # auto | numpy | pgvector

    # Local identity (demo only). In AWS mode Cognito issues tokens.
    jwt_secret: str = field(default_factory=lambda: _env("JWT_SECRET", "local-dev-only-secret-change-me-in-any-deployed-env"))
    token_ttl_minutes: int = field(default_factory=lambda: int(_env("TOKEN_TTL_MINUTES", "60")))
    demo_mode: bool = field(default_factory=lambda: _env("DEMO_MODE", "true").lower() == "true")

    # AWS
    aws_region: str = field(default_factory=lambda: _env("AWS_REGION", "us-east-1"))
    s3_bucket: str = field(default_factory=lambda: _env("S3_BUCKET", ""))
    s3_kms_key_id: str = field(default_factory=lambda: _env("S3_KMS_KEY_ID", ""))
    sqs_queue_url: str = field(default_factory=lambda: _env("SQS_QUEUE_URL", ""))
    cognito_user_pool_id: str = field(default_factory=lambda: _env("COGNITO_USER_POOL_ID", ""))
    cognito_app_client_id: str = field(default_factory=lambda: _env("COGNITO_APP_CLIENT_ID", ""))
    bedrock_model_id: str = field(default_factory=lambda: _env("BEDROCK_MODEL_ID", "qwen.qwen3-32b-v1:0"))
    bedrock_embedding_model_id: str = field(
        default_factory=lambda: _env("BEDROCK_EMBEDDING_MODEL_ID", "amazon.titan-embed-text-v2:0")
    )
    bedrock_guardrail_id: str = field(default_factory=lambda: _env("BEDROCK_GUARDRAIL_ID", ""))
    bedrock_guardrail_version: str = field(default_factory=lambda: _env("BEDROCK_GUARDRAIL_VERSION", "DRAFT"))

    # AI / retrieval policy
    embedding_dim: int = 256
    retrieval_top_k: int = 8
    min_relevance: float = field(default_factory=lambda: float(_env("MIN_RELEVANCE", "0.18")))
    ai_trace_retention_days: int = field(default_factory=lambda: int(_env("AI_TRACE_RETENTION_DAYS", "90")))

    # Upload safety
    max_upload_bytes: int = 10 * 1024 * 1024
    allowed_content_types: tuple[str, ...] = (
        "text/plain",
        "text/markdown",
        "application/pdf",
        "image/png",
        "image/jpeg",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
