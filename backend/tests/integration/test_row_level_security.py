"""Row-level security: isolation must hold even for queries that forget the user_id filter."""

import psycopg
import pytest

from email_rag import db, repo


def _seed(user, account, message_id="m-1"):
    return repo.insert_email(
        user_id=str(user["id"]), account_id=str(account["id"]), provider_message_id=message_id,
        thread_id="t-1", subject="Quarterly numbers", sender="cfo@example.com", recipients=[],
        sent_at=None, snippet=None, labels=[], s3_key=f"raw/{message_id}",
    )


def _count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def test_unscoped_queries_see_nothing(pg, make_account):
    user, account = make_account()
    _seed(user, account)

    # No tenant set: the policies match no rows (fail closed).
    assert _count(pg.conn, "emails") == 0
    assert _count(pg.conn, "email_accounts") == 0


def test_tenant_sees_only_its_own_rows_without_where_clause(make_account):
    alice, alice_account = make_account()
    bob, bob_account = make_account()
    _seed(alice, alice_account)
    _seed(bob, bob_account)
    _seed(bob, bob_account, "m-2")

    with db.tenant(alice["id"]) as conn:
        assert _count(conn, "emails") == 1
        assert _count(conn, "email_accounts") == 1
    with db.tenant(bob["id"]) as conn:
        assert _count(conn, "emails") == 2


def test_cannot_write_rows_for_another_tenant(make_account):
    alice, alice_account = make_account()
    bob, _ = make_account()

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.tenant(bob["id"]) as conn:
            conn.execute(
                """INSERT INTO emails (user_id, account_id, provider_message_id, thread_id, s3_key)
                   VALUES (%s, %s, 'evil', 't', 'k')""",
                (alice["id"], alice_account["id"]),
            )


def test_cannot_update_or_delete_another_tenants_rows(make_account):
    alice, alice_account = make_account()
    bob, _ = make_account()
    _seed(alice, alice_account)

    with db.tenant(bob["id"]) as conn:
        assert conn.execute("UPDATE emails SET subject = 'pwned'").rowcount == 0
        assert conn.execute(
            "DELETE FROM email_accounts WHERE id = %s", (alice_account["id"],)
        ).rowcount == 0

    with db.tenant(alice["id"]) as conn:
        assert conn.execute("SELECT subject FROM emails").fetchone()["subject"] == "Quarterly numbers"
        assert _count(conn, "email_accounts") == 1


def test_tenant_setting_does_not_leak_between_transactions(pg, make_account):
    alice, alice_account = make_account()
    _seed(alice, alice_account)
    with db.tenant(alice["id"]) as conn:
        assert _count(conn, "emails") == 1
    assert _count(pg.conn, "emails") == 0


def test_system_scope_spans_tenants_for_the_pipeline(make_account):
    alice, alice_account = make_account()
    bob, bob_account = make_account()
    for _user, account in ((alice, alice_account), (bob, bob_account)):
        repo.update_sync_state(str(account["id"]), status="active")

    active_ids = {str(a["id"]) for a in repo.list_active_accounts()}
    assert {str(alice_account["id"]), str(bob_account["id"])} <= active_ids
    assert repo.get_account_by_id(str(bob_account["id"]))["user_id"] == bob["id"]
