"""Object storage for original documents. Local filesystem for dev; private S3 with
SSE-KMS in AWS. Originals and derivatives are kept in separate prefixes/stores."""
from __future__ import annotations

import os
from typing import Protocol

from app.config import get_settings


class ObjectStore(Protocol):
    name: str

    def put(self, key: str, data: bytes, content_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def exists(self, key: str) -> bool: ...


class LocalStore:
    name = "local-fs"

    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    def _path(self, key: str) -> str:
        p = os.path.abspath(os.path.join(self.root, key))
        if not p.startswith(self.root + os.sep):
            raise ValueError("invalid key")
        return p

    def put(self, key: str, data: bytes, content_type: str) -> None:
        p = self._path(key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)

    def get(self, key: str) -> bytes:
        with open(self._path(key), "rb") as f:
            return f.read()

    def delete(self, key: str) -> None:
        p = self._path(key)
        if os.path.exists(p):
            os.remove(p)

    def exists(self, key: str) -> bool:
        return os.path.exists(self._path(key))


class S3Store:
    name = "s3"

    def __init__(self, bucket: str, kms_key_id: str, region: str):
        import boto3

        self.s3 = boto3.client("s3", region_name=region)
        self.bucket = bucket
        self.kms_key_id = kms_key_id

    def put(self, key: str, data: bytes, content_type: str) -> None:
        extra = {"ServerSideEncryption": "aws:kms"}
        if self.kms_key_id:
            extra["SSEKMSKeyId"] = self.kms_key_id
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type, **extra)

    def get(self, key: str) -> bytes:
        return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def delete(self, key: str) -> None:
        # With versioning on, also remove all versions so deletion is real.
        versions = self.s3.list_object_versions(Bucket=self.bucket, Prefix=key).get("Versions", [])
        for v in versions:
            if v["Key"] == key:
                self.s3.delete_object(Bucket=self.bucket, Key=key, VersionId=v["VersionId"])
        self.s3.delete_object(Bucket=self.bucket, Key=key)

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.s3.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError:
            return False


_store: ObjectStore | None = None


def get_store() -> ObjectStore:
    global _store
    if _store is None:
        s = get_settings()
        if s.storage_backend == "s3":
            _store = S3Store(s.s3_bucket, s.s3_kms_key_id, s.aws_region)
        else:
            _store = LocalStore(os.path.join(s.data_dir, "originals"))
    return _store


def reset_store() -> None:
    global _store
    _store = None
