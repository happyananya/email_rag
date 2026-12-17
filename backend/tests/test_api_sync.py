from email_rag.handlers import api


def test_refresh_seeds_empty_inbox_from_newest_gmail_messages(monkeypatch):
    class Gmail:
        def __init__(self, _secret_arn):
            pass

        def list_message_ids(self, *, max_results):
            assert max_results == 10
            return ["newest-1", "newest-2"], None

    calls = []
    monkeypatch.setattr(api, "current_user", lambda: {"id": "user-1"})
    monkeypatch.setattr(
        api,
        "require_account",
        lambda user_id, account_id: {"id": account_id, "secret_arn": "secret"},
    )
    monkeypatch.setattr(api, "sync_account", lambda _account: 0)
    monkeypatch.setattr(api.repo, "has_emails", lambda user_id, account_id: False)
    monkeypatch.setattr(api.gmail, "GmailClient", Gmail)
    monkeypatch.setattr(
        api.queue,
        "enqueue_messages",
        lambda account_id, ids, **kwargs: calls.append((account_id, ids, kwargs)) or len(ids),
    )

    assert api.sync_inbox("account-1") == {"queued": 2}
    assert calls == [("account-1", ["newest-1", "newest-2"], {"live": True})]
