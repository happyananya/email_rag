"""Shared fixtures (test doubles live in tests/helpers.py)."""

import pytest

from email_rag.services import crypto, storage
from tests.helpers import FakeKMS, FakeS3


@pytest.fixture
def fake_kms(monkeypatch):
    kms = FakeKMS()
    monkeypatch.setattr(crypto, "_kms", kms)
    monkeypatch.setattr(crypto, "_cache", {})
    return kms


@pytest.fixture
def fake_s3(monkeypatch):
    s3 = FakeS3()
    monkeypatch.setattr(storage, "_s3", s3)
    return s3
