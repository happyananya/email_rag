"""Per-tenant envelope encryption for raw email stored in S3.

Each user has their own AES-256 data key:
  * generated once by KMS under the project CMK with encryption context {"tenant": user_id};
  * stored only in KMS-wrapped form (users.encrypted_data_key);
  * unwrapped with the same context, so KMS refuses to release one tenant's key for another's.

Objects are sealed with AES-256-GCM. The associated data binds each ciphertext to its tenant and
S3 key, so a blob copied to another user's prefix or another object fails authentication.
Deleting the user's row destroys their key, which makes all of their stored mail unreadable.

Plaintext keys are cached in memory for a few minutes to keep KMS calls (and cost) low.
"""

import os
import time

import boto3
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from email_rag import repo
from email_rag.config import settings

FORMAT = "aes256gcm-v1"
NONCE_BYTES = 12
CACHE_SECONDS = 300

_kms = None
_cache: dict[str, tuple[bytes, float]] = {}


class DecryptionError(Exception):
    pass


def _client():
    global _kms
    if _kms is None:
        _kms = boto3.client("kms", region_name=settings().aws_region)
    return _kms


def _context(user_id: str) -> dict[str, str]:
    return {"tenant": str(user_id)}


def tenant_key(user_id: str) -> bytes:
    user_id = str(user_id)
    cached = _cache.get(user_id)
    if cached and cached[1] > time.monotonic():
        return cached[0]

    wrapped = repo.get_user_data_key(user_id)
    plaintext = None
    if wrapped is None:
        resp = _client().generate_data_key(
            KeyId=settings().data_key_id, KeySpec="AES_256", EncryptionContext=_context(user_id)
        )
        wrapped = repo.set_user_data_key_if_absent(user_id, resp["CiphertextBlob"])
        if wrapped == resp["CiphertextBlob"]:
            plaintext = resp["Plaintext"]
    if plaintext is None:
        plaintext = _client().decrypt(
            CiphertextBlob=wrapped, EncryptionContext=_context(user_id)
        )["Plaintext"]

    _cache[user_id] = (plaintext, time.monotonic() + CACHE_SECONDS)
    return plaintext


def forget(user_id: str) -> None:
    _cache.pop(str(user_id), None)


def _aad(user_id: str, object_key: str) -> bytes:
    return f"{FORMAT}|{user_id}|{object_key}".encode()


def encrypt(user_id: str, object_key: str, data: bytes) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    sealed = AESGCM(tenant_key(user_id)).encrypt(nonce, data, _aad(str(user_id), object_key))
    return nonce + sealed


def decrypt(user_id: str, object_key: str, blob: bytes) -> bytes:
    from cryptography.exceptions import InvalidTag

    nonce, sealed = blob[:NONCE_BYTES], blob[NONCE_BYTES:]
    try:
        return AESGCM(tenant_key(user_id)).decrypt(nonce, sealed, _aad(str(user_id), object_key))
    except InvalidTag as exc:
        raise DecryptionError(f"cannot decrypt {object_key} for this tenant") from exc
