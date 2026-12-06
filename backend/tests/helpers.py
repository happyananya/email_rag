"""Test doubles: in-memory S3, a KMS stand-in that enforces encryption context, and a
deterministic bag-of-words embedding so retrieval tests need no Bedrock."""

import hashlib
import io
import math
import os
import re

TENANT_FIELD = 64


class FakeKMS:
    """Wraps data keys with the tenant baked in; unwrapping under another tenant fails like KMS."""

    def __init__(self):
        self.generated = 0
        self.decrypted = 0

    def generate_data_key(self, KeyId, KeySpec, EncryptionContext):  # noqa: N803 (boto3 casing)
        assert KeySpec == "AES_256"
        self.generated += 1
        plaintext = os.urandom(32)
        tenant = EncryptionContext["tenant"].encode().ljust(TENANT_FIELD, b"\0")
        return {"Plaintext": plaintext, "CiphertextBlob": tenant + plaintext}

    def decrypt(self, CiphertextBlob, EncryptionContext):  # noqa: N803
        self.decrypted += 1
        tenant = CiphertextBlob[:TENANT_FIELD].rstrip(b"\0").decode()
        if tenant != EncryptionContext.get("tenant"):
            raise PermissionError("InvalidCiphertextException: encryption context mismatch")
        return {"Plaintext": CiphertextBlob[TENANT_FIELD:]}


class FakeS3:
    def __init__(self):
        self.objects: dict[str, tuple[bytes, dict]] = {}

    def put_object(self, Bucket, Key, Body, ContentType=None, Metadata=None):  # noqa: N803
        self.objects[Key] = (bytes(Body), dict(Metadata or {}))

    def get_object(self, Bucket, Key):  # noqa: N803
        body, meta = self.objects[Key]
        return {"Body": io.BytesIO(body), "Metadata": meta}

    def get_paginator(self, _name):
        objects = self.objects

        class _Paginator:
            def paginate(self, Bucket, Prefix):  # noqa: N803
                keys = [k for k in objects if k.startswith(Prefix)]
                yield {"Contents": [{"Key": k} for k in keys]}

        return _Paginator()

    def delete_objects(self, Bucket, Delete):  # noqa: N803
        for obj in Delete["Objects"]:
            self.objects.pop(obj["Key"], None)


def hash_embedding(text: str, dims: int = 1024) -> list[float]:
    vec = [0.0] * dims
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        vec[int(hashlib.md5(word.encode()).hexdigest(), 16) % dims] += 1.0
    if not any(vec):
        vec[0] = 1.0
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec]
