import base64
import json
import time
from types import SimpleNamespace

import httpx
from google.auth.exceptions import GoogleAuthError

from email_rag.handlers import sync


class _ExpiredGmail:
    def __init__(self, _secret_arn):
        pass

    def history_since(self, _history_id):
        request = httpx.Request("GET", "https://gmail.test/history")
        response = httpx.Response(404, request=request)
        raise httpx.HTTPStatusError("expired", request=request, response=response)


class _StepFunctions:
    def __init__(self):
        self.calls = []

    def start_execution(self, **kwargs):
        self.calls.append(kwargs)


def test_expired_history_starts_fresh_backfill(monkeypatch):
    states = _StepFunctions()
    updates = []
    monkeypatch.setattr(sync, "GmailClient", _ExpiredGmail)
    monkeypatch.setattr(
        sync.repo, "update_sync_state", lambda *args, **kwargs: updates.append((args, kwargs))
    )
    monkeypatch.setattr(sync.boto3, "client", lambda service: states if service == "stepfunctions" else None)
    monkeypatch.setattr(
        sync,
        "settings",
        lambda: SimpleNamespace(backfill_state_machine_arn="arn:aws:states:test", gmail_pubsub_topic=""),
    )

    result = sync.sync_account(
        {
            "id": "account-1",
            "secret_arn": "secret",
            "history_id": "old",
            "watch_expiration": None,
        }
    )

    assert result == 0
    assert updates == [(('account-1',), {"status": "backfilling"})]
    assert states.calls[0]["stateMachineArn"] == "arn:aws:states:test"
    assert '"account_id": "account-1"' in states.calls[0]["input"]


def test_incremental_sync_uses_live_queue(monkeypatch):
    class Gmail:
        def __init__(self, _secret_arn):
            pass

        def history_since(self, history_id):
            assert history_id == "before"
            return ["new-message"], "after"

    enqueued = []
    updates = []
    monkeypatch.setattr(sync, "GmailClient", Gmail)
    monkeypatch.setattr(
        sync.queue,
        "enqueue_messages",
        lambda account_id, ids, **kwargs: enqueued.append((account_id, ids, kwargs)) or len(ids),
    )
    monkeypatch.setattr(
        sync.repo, "update_sync_state", lambda *args, **kwargs: updates.append((args, kwargs))
    )

    assert sync.sync_account({
        "id": "account-1", "secret_arn": "secret", "history_id": "before",
        "watch_expiration": None, "status": "backfilling",
    }) == 1
    assert enqueued == [("account-1", ["new-message"], {"live": True})]
    assert updates[0][1]["history_id"] == "after"


def _webhook_event(payload=None, authorization="Bearer signed-token"):
    data = payload or {"emailAddress": "person@example.com", "historyId": "123"}
    encoded = base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    return {
        "httpMethod": "POST",
        "headers": {"Authorization": authorization},
        "body": json.dumps({"message": {"data": encoded, "messageId": "message-1"}}),
    }


def _oidc_settings():
    return SimpleNamespace(
        gmail_pubsub_audience="https://api.example/webhooks/gmail",
        gmail_pubsub_service_account="email-rag-push@example.iam.gserviceaccount.com",
        gmail_sync_queue_url="https://sqs.example/sync.fifo",
    )


def test_authenticated_webhook_queues_notification_without_syncing(monkeypatch):
    monkeypatch.setattr(sync, "settings", _oidc_settings)
    monkeypatch.setattr(
        sync,
        "_verify_google_token",
        lambda token, audience: {
            "email": "email-rag-push@example.iam.gserviceaccount.com",
            "email_verified": True,
            "exp": int(time.time()) + 3600,
        },
    )
    calls = []
    monkeypatch.setattr(
        sync.boto3, "client", lambda service: SimpleNamespace(
            send_message=lambda **kwargs: calls.append((service, kwargs))
        )
    )

    response = sync._handle_webhook(_webhook_event())

    assert response["statusCode"] == 204
    assert len(calls) == 1
    assert calls[0][0] == "sqs"
    assert calls[0][1]["QueueUrl"] == "https://sqs.example/sync.fifo"
    assert json.loads(calls[0][1]["MessageBody"]) == {
        "email_address": "person@example.com", "history_id": "123",
    }
    assert len(calls[0][1]["MessageGroupId"]) == 64


def test_queued_notifications_sync_matching_account(monkeypatch):
    monkeypatch.setattr(
        sync.repo, "get_accounts_by_email",
        lambda email: [{"id": "account-1"}] if email == "person@example.com" else [],
    )
    synced = []
    monkeypatch.setattr(sync, "sync_account", lambda account: synced.append(account) or 0)

    result = sync._handle_queued_notifications({"Records": [{
        "messageId": "message-1",
        "body": json.dumps({"email_address": "person@example.com", "history_id": "123"}),
    }]})

    assert result == {"batchItemFailures": []}
    assert synced == [{"id": "account-1"}]


def test_queued_notification_failure_is_retried(monkeypatch):
    monkeypatch.setattr(
        sync.repo, "get_accounts_by_email", lambda _email: [{"id": "account-1"}],
    )

    def fail_sync(_account):
        raise RuntimeError("Gmail unavailable")

    monkeypatch.setattr(sync, "sync_account", fail_sync)
    result = sync._handle_queued_notifications({"Records": [{
        "messageId": "message-1",
        "body": json.dumps({"email_address": "person@example.com", "history_id": "123"}),
    }]})

    assert result == {"batchItemFailures": [{"itemIdentifier": "message-1"}]}


def test_webhook_rejects_missing_bearer_token(monkeypatch):
    monkeypatch.setattr(sync, "settings", _oidc_settings)

    response = sync._handle_webhook(_webhook_event(authorization=""))

    assert response["statusCode"] == 401


def test_webhook_rejects_invalid_google_signature(monkeypatch):
    monkeypatch.setattr(sync, "settings", _oidc_settings)

    def reject_token(_token, _audience):
        raise GoogleAuthError("invalid signature")

    monkeypatch.setattr(sync, "_verify_google_token", reject_token)

    response = sync._handle_webhook(_webhook_event())

    assert response["statusCode"] == 401


def test_webhook_rejects_wrong_service_account(monkeypatch):
    monkeypatch.setattr(sync, "settings", _oidc_settings)
    monkeypatch.setattr(
        sync,
        "_verify_google_token",
        lambda token, audience: {
            "email": "attacker@example.iam.gserviceaccount.com",
            "email_verified": True,
            "exp": int(time.time()) + 3600,
        },
    )

    response = sync._handle_webhook(_webhook_event())

    assert response["statusCode"] == 401


def test_webhook_rejects_expired_token(monkeypatch):
    monkeypatch.setattr(sync, "settings", _oidc_settings)
    monkeypatch.setattr(
        sync,
        "_verify_google_token",
        lambda token, audience: {
            "email": "email-rag-push@example.iam.gserviceaccount.com",
            "email_verified": True,
            "exp": int(time.time()) - 1,
        },
    )

    response = sync._handle_webhook(_webhook_event())

    assert response["statusCode"] == 401


def test_webhook_rejects_malformed_notification(monkeypatch):
    monkeypatch.setattr(sync, "settings", _oidc_settings)
    monkeypatch.setattr(
        sync,
        "_verify_google_token",
        lambda token, audience: {
            "email": "email-rag-push@example.iam.gserviceaccount.com",
            "email_verified": True,
            "exp": int(time.time()) + 3600,
        },
    )
    event = _webhook_event()
    event["body"] = json.dumps({"message": {}})

    response = sync._handle_webhook(event)

    assert response["statusCode"] == 400
