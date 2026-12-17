from email_rag.handlers import backfill


def test_first_backfill_page_sends_newest_messages_to_live_queue(monkeypatch):
    class Gmail:
        def __init__(self, _secret_arn):
            pass

        def list_message_ids(self, page_token):
            assert page_token is None
            return [f"message-{i}" for i in range(100)], "next-page"

    calls = []
    monkeypatch.setattr(backfill.repo, "get_account_by_id", lambda _id: {"secret_arn": "secret"})
    monkeypatch.setattr(backfill, "GmailClient", Gmail)
    monkeypatch.setattr(
        backfill.queue,
        "enqueue_messages",
        lambda account_id, ids, **kwargs: calls.append((account_id, ids, kwargs)) or len(ids),
    )

    result = backfill.list_page(
        {"account_id": "account-1", "page_token": None, "queued": 0}, None
    )

    assert result["queued"] == 100
    assert calls[0] == ("account-1", [f"message-{i}" for i in range(10)], {"live": True})
    assert calls[1] == ("account-1", [f"message-{i}" for i in range(10, 100)], {})
