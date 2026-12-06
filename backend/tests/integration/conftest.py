"""PostgreSQL integration fixtures.

Needs a migrated database (pgvector image, `make migrate`):
    TEST_DATABASE_URL=postgresql://emailrag:emailrag@localhost:5433/emailrag pytest -q tests/integration

The connection switches to the `emailrag_app` role exactly as production does, so row-level
security is enforced (the docker superuser would otherwise bypass it). Each test creates users
with unique Cognito subs and deletes them afterwards (FK cascade removes everything else).
"""

import os
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row

from email_rag import db, repo


@pytest.fixture
def pg(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TEST_DATABASE_URL to run PostgreSQL integration tests")
    conn = psycopg.connect(url, autocommit=True, row_factory=dict_row)
    conn.execute("SET ROLE emailrag_app")
    register_vector(conn)
    monkeypatch.setattr(db, "_conn", conn)
    state = SimpleNamespace(conn=conn, user_ids=[])
    try:
        yield state
    finally:
        conn.execute("RESET ROLE")
        conn.execute("SELECT set_config('app.rls_bypass', 'on', false)")
        for user_id in state.user_ids:
            conn.execute("DELETE FROM users WHERE id = %s", (user_id,))
        conn.close()


@pytest.fixture
def make_user(pg):
    def _make() -> dict:
        sub = f"it-{uuid4()}"
        user = repo.upsert_user(sub, f"{sub}@example.com")
        pg.user_ids.append(user["id"])
        return user

    return _make


@pytest.fixture
def make_account(make_user):
    def _make(user: dict | None = None) -> tuple[dict, dict]:
        user = user or make_user()
        account = repo.create_account(str(user["id"]), f"{user['cognito_sub']}@gmail.test", "arn:test")
        return user, account

    return _make
