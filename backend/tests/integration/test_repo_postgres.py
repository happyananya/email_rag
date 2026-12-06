"""Repository checks against a migrated PostgreSQL database (see conftest.py)."""

from email_rag import db, repo


def _insert_email(user, account, message_id: str, created_offset: str) -> None:
    with db.tenant(user["id"]) as conn:
        conn.execute(
            f"""INSERT INTO emails
               (user_id, account_id, provider_message_id, thread_id, s3_key, created_at)
               VALUES (%s, %s, %s, 'thread-1', %s, now() + interval '{created_offset}')""",
            (user["id"], account["id"], message_id, f"raw/{message_id}"),
        )


def test_action_item_extraction_is_idempotent(make_account):
    user, account = make_account()
    item = {"description": "Run the smoke test", "owner": "Bob", "due_date": "2026-11-30"}

    first = repo.save_action_items(user["id"], account["id"], "thread-1", [item])
    second = repo.save_action_items(user["id"], account["id"], "thread-1", [item])

    assert first[0]["id"] == second[0]["id"]
    assert len(repo.list_action_items(user["id"])) == 1


def test_summary_cache_invalidates_when_a_new_email_arrives(make_account):
    user, account = make_account()
    _insert_email(user, account, "message-1", "-1 minute")
    saved = repo.save_summary(user["id"], account["id"], "thread-1", "Summary", "model-1")
    assert repo.latest_summary(user["id"], account["id"], "thread-1", "model-1")["id"] == saved["id"]

    _insert_email(user, account, "message-2", "1 second")
    assert repo.latest_summary(user["id"], account["id"], "thread-1", "model-1") is None


def test_tenant_data_key_is_stored_once(make_user):
    user = make_user()
    assert repo.get_user_data_key(user["id"]) is None

    assert repo.set_user_data_key_if_absent(user["id"], b"first") == b"first"
    assert repo.set_user_data_key_if_absent(user["id"], b"second") == b"first"
    assert "encrypted_data_key" not in repo.upsert_user(user["cognito_sub"], "x@example.com")
