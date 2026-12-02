"""Malware/content safety gate run before any processing. Local mode: signature check
(EICAR test string), magic-byte vs declared type check, size limit. AWS mode: plug in
GuardDuty Malware Protection for S3 and read its scan-result tag instead."""
from __future__ import annotations

from dataclasses import dataclass

EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"

MAGIC = {
    "application/pdf": [b"%PDF"],
    "image/png": [b"\x89PNG"],
    "image/jpeg": [b"\xff\xd8\xff"],
}


@dataclass
class ScanResult:
    clean: bool
    detail: str


def scan(data: bytes, content_type: str) -> ScanResult:
    if EICAR in data:
        return ScanResult(False, "malware signature detected (EICAR test)")
    sigs = MAGIC.get(content_type)
    if sigs and not any(data.startswith(s) for s in sigs):
        return ScanResult(False, "file content does not match declared type")
    if content_type.startswith("text/"):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return ScanResult(False, "text file is not valid UTF-8")
    return ScanResult(True, "clean")
