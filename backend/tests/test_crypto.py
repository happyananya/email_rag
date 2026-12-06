import pytest

from email_rag.services import crypto, storage


@pytest.fixture
def key_store(monkeypatch):
    """Stands in for users.encrypted_data_key."""
    store: dict[str, bytes | None] = {"user-a": None, "user-b": None}
    monkeypatch.setattr(crypto.repo, "get_user_data_key", lambda uid: store[uid])

    def set_if_absent(uid, wrapped):
        if store[uid] is None:
            store[uid] = wrapped
        return store[uid]

    monkeypatch.setattr(crypto.repo, "set_user_data_key_if_absent", set_if_absent)
    return store


def test_round_trip_and_key_is_generated_once(fake_kms, key_store):
    blob = crypto.encrypt("user-a", "users/user-a/m1.eml", b"secret mail")

    assert b"secret mail" not in blob
    assert crypto.decrypt("user-a", "users/user-a/m1.eml", blob) == b"secret mail"
    crypto.encrypt("user-a", "users/user-a/m2.eml", b"more")
    assert fake_kms.generated == 1
    assert key_store["user-a"] is not None


def test_tenants_get_different_keys(fake_kms, key_store):
    assert crypto.tenant_key("user-a") != crypto.tenant_key("user-b")
    assert fake_kms.generated == 2


def test_other_tenant_cannot_decrypt(fake_kms, key_store):
    blob = crypto.encrypt("user-a", "users/user-a/m1.eml", b"secret mail")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt("user-b", "users/user-a/m1.eml", blob)


def test_ciphertext_is_bound_to_its_object_key(fake_kms, key_store):
    blob = crypto.encrypt("user-a", "users/user-a/m1.eml", b"secret mail")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt("user-a", "users/user-a/m2.eml", blob)


def test_cold_cache_unwraps_with_tenant_context(fake_kms, key_store, monkeypatch):
    blob = crypto.encrypt("user-a", "k", b"data")
    monkeypatch.setattr(crypto, "_cache", {})  # new Lambda container

    assert crypto.decrypt("user-a", "k", blob) == b"data"
    assert fake_kms.decrypted == 1


def test_wrapped_key_cannot_be_unwrapped_for_another_tenant(fake_kms, key_store, monkeypatch):
    crypto.tenant_key("user-a")
    key_store["user-b"] = key_store["user-a"]  # e.g. a bad copy between rows
    monkeypatch.setattr(crypto, "_cache", {})
    with pytest.raises(PermissionError):
        crypto.tenant_key("user-b")


def test_storage_encrypts_at_rest(fake_kms, key_store, fake_s3):
    key = storage.raw_email_key("user-a", "acct-1", "msg-1")
    storage.put_raw_email(key, b"Subject: hi\n\nbody text", "user-a")

    stored, meta = fake_s3.objects[key]
    assert b"body text" not in stored
    assert meta == {"tenant": "user-a", "enc": crypto.FORMAT}
    assert storage.get_raw_email(key, "user-a") == b"Subject: hi\n\nbody text"


def test_storage_rejects_other_tenant(fake_kms, key_store, fake_s3):
    key = storage.raw_email_key("user-a", "acct-1", "msg-1")
    storage.put_raw_email(key, b"mail", "user-a")
    with pytest.raises(PermissionError):
        storage.get_raw_email(key, "user-b")


def test_storage_reads_legacy_unencrypted_objects(fake_s3):
    fake_s3.objects["old.eml"] = (b"plain legacy mail", {"tenant": "user-a"})
    assert storage.get_raw_email("old.eml", "user-a") == b"plain legacy mail"
