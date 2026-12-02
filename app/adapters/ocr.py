"""Text extraction. Local: text files and PDF text layers (pypdf). AWS: Amazon Textract
(DetectDocumentText) for scanned PDFs/images, preserving page numbers so every extracted
fact can be linked back to its page and character span."""
from __future__ import annotations

import io
from typing import Protocol

from app.config import get_settings


class TextExtractor(Protocol):
    name: str

    def pages(self, data: bytes, content_type: str) -> list[str]: ...


class LocalExtractor:
    name = "local-text+pypdf"

    def pages(self, data: bytes, content_type: str) -> list[str]:
        if content_type.startswith("text/"):
            text = data.decode("utf-8")
            # form feed = page break in our synthetic samples
            return [p.strip("\n") for p in text.split("\f")]
        if content_type == "application/pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            return [(pg.extract_text() or "") for pg in reader.pages]
        raise ValueError(f"local extractor cannot read {content_type}; use OCR_BACKEND=textract")


class TextractExtractor:
    name = "aws-textract"

    def __init__(self, region: str):
        import boto3

        self.client = boto3.client("textract", region_name=region)
        self.fallback = LocalExtractor()

    def pages(self, data: bytes, content_type: str) -> list[str]:
        if content_type.startswith("text/"):
            return self.fallback.pages(data, content_type)
        # Synchronous API handles images and single-page PDFs; multi-page PDFs go through
        # StartDocumentTextDetection from the SQS worker in production.
        resp = self.client.detect_document_text(Document={"Bytes": data})
        by_page: dict[int, list[str]] = {}
        for b in resp.get("Blocks", []):
            if b["BlockType"] == "LINE":
                by_page.setdefault(b.get("Page", 1), []).append(b["Text"])
        return ["\n".join(by_page[k]) for k in sorted(by_page)] or [""]


def get_extractor() -> TextExtractor:
    s = get_settings()
    return TextractExtractor(s.aws_region) if s.ocr_backend == "textract" else LocalExtractor()
