"""PostgreSQL connection, reused across warm Lambda invocations, plus row-level-security scopes.

Every query that touches tenant data runs inside `tenant(user_id)` or `system()`:

    with db.tenant(user_id) as conn:      # RLS limits rows to this user
        conn.execute(...)
    with db.system() as conn:             # cross-tenant pipeline work (sync, backfill)
        conn.execute(...)

Both open a transaction and set a transaction-local setting that the policies in
migrations/003_row_level_security.sql read, so nothing carries over to the next request.
"""

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager

import boto3
import psycopg
from pgvector.psycopg import register_vector
from psycopg import sql
from psycopg.rows import dict_row

from email_rag.config import settings

_conn: psycopg.Connection | None = None
log = logging.getLogger(__name__)
log.setLevel(logging.INFO)


def _dsn() -> str:
    s = settings()
    if s.database_url:
        return s.database_url
    if not s.db_secret_arn:
        raise RuntimeError("Set DATABASE_URL or DB_SECRET_ARN")
    log.info("db stage=secret_fetch_start")
    secret = json.loads(
        boto3.client("secretsmanager").get_secret_value(SecretId=s.db_secret_arn)["SecretString"]
    )
    log.info("db stage=secret_fetch_complete")
    return (
        f"postgresql://{secret['username']}:{secret['password']}@{secret['host']}:"
        f"{secret['port']}/{secret.get('dbname', 'emailrag')}?sslmode=require"
    )


def get_conn() -> psycopg.Connection:
    global _conn
    if _conn is None or _conn.closed:
        dsn = _dsn()
        log.info("db stage=connect_start")
        conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row, connect_timeout=5)
        log.info("db stage=connect_complete")
        role = settings().db_app_role
        if role:
            # Drop the master user's privileges so row-level security always applies.
            log.info("db stage=set_role_start")
            conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
            log.info("db stage=set_role_complete")
        register_vector(conn)
        log.info("db stage=ready")
        _conn = conn
    return _conn


@contextmanager
def tenant(user_id) -> Iterator[psycopg.Connection]:
    """Transaction in which row-level security exposes only `user_id`'s rows."""
    if not user_id:
        raise ValueError("tenant scope requires a user_id")
    conn = get_conn()
    with conn.transaction():
        conn.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id),))
        yield conn


@contextmanager
def system() -> Iterator[psycopg.Connection]:
    """Transaction for pipeline work that legitimately spans tenants (never for API requests)."""
    conn = get_conn()
    with conn.transaction():
        conn.execute("SELECT set_config('app.rls_bypass', 'on', true)")
        yield conn
