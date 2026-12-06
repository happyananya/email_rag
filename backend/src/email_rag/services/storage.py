"""S3 storage for raw MIME bodies, under a per-user prefix.

Bodies are sealed with the owner's per-tenant data key (services/crypto.py) before upload, on top
of the bucket's default SSE-KMS encryption. Objects written before per-tenant encryption have no
`enc` metadata and are read as-is; re-syncing an account rewrites them encrypted.
"""

import boto3

from email_rag.config import settings
from email_rag.services import crypto

_s3 = None


def _client():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3")
    return _s3


def raw_email_key(user_id: str, account_id: str, message_id: str) -> str:
    return f"users/{user_id}/accounts/{account_id}/messages/{message_id}.eml"


def put_raw_email(key: str, raw: bytes, user_id: str) -> None:
    _client().put_object(
        Bucket=settings().email_bucket,
        Key=key,
        Body=crypto.encrypt(user_id, key, raw),
        ContentType="application/octet-stream",
        Metadata={"tenant": str(user_id), "enc": crypto.FORMAT},
    )


def get_raw_email(key: str, user_id: str) -> bytes:
    obj = _client().get_object(Bucket=settings().email_bucket, Key=key)
    meta = obj.get("Metadata", {})
    if meta.get("tenant") not in (None, str(user_id)):
        raise PermissionError(f"{key} does not belong to this tenant")
    body = obj["Body"].read()
    if meta.get("enc") == crypto.FORMAT:
        return crypto.decrypt(user_id, key, body)
    return body  # legacy object stored before per-tenant encryption


def delete_prefix(prefix: str) -> None:
    bucket = settings().email_bucket
    paginator = _client().get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if objs:
            _client().delete_objects(Bucket=bucket, Delete={"Objects": objs})
