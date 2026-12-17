"""End-to-end API tests: API Gateway events -> route handlers -> PostgreSQL (with row-level
security) -> encrypted S3 bodies. Only the external services are faked: Bedrock (LLM and
embeddings), Gmail, S3, KMS and Secrets Manager."""

import json
from email.message import EmailMessage
from types import SimpleNamespace

import pytest

from email_rag.handlers import api
from email_rag.services import embeddings, ingest, llm, secrets
from tests.helpers import hash_embedding

ORIGIN = "http://localhost:3000"


class FakeGmail:
    def __init__(self):
        self.messages: dict[str, dict] = {}

    def add(self, message_id, thread_id, subject, body, sender="alice@example.com", date=None):
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = "me@example.com"
        msg["Date"] = date or "Mon, 23 Nov 2026 09:00:00 +0000"
        msg.set_content(body)
        self.messages[message_id] = {
            "raw": msg.as_bytes(), "internalDate": "1795600000000", "threadId": thread_id,
            "labelIds": ["INBOX"], "snippet": body[:50],
        }

    def get_message(self, message_id):
        return self.messages[message_id]


@pytest.fixture
def ai(monkeypatch, fake_kms, fake_s3):
    calls = SimpleNamespace(summary=0, draft=0, actions=0, answer=0)

    def summarize(emails):
        calls.summary += 1
        return f"- {len(emails)} email(s) about {emails[0]['subject']}"

    def summarize_one(email):
        return f"- Single email: {email['subject']}"

    def draft(emails, tone, length, instructions):
        calls.draft += 1
        return f"[{tone}/{length}] Thanks, {emails[-1]['sender']}"

    def actions(_emails):
        calls.actions += 1
        return [{"description": "Send the Q3 deck", "owner": "Bob", "due_date": "2026-12-01"}]

    def answer(question, sources):
        calls.answer += 1
        return f"See [1] for: {question}"

    monkeypatch.setattr(llm, "summarize_thread", summarize)
    monkeypatch.setattr(llm, "summarize_email", summarize_one)
    monkeypatch.setattr(llm, "draft_reply", draft)
    monkeypatch.setattr(llm, "extract_action_items", actions)
    monkeypatch.setattr(llm, "answer_question", answer)
    monkeypatch.setattr(embeddings, "embed", hash_embedding)
    monkeypatch.setattr(embeddings, "embed_many", lambda texts: [hash_embedding(t) for t in texts])
    monkeypatch.setattr(secrets, "delete_secret", lambda _arn: None)
    monkeypatch.setattr(api, "settings", lambda: SimpleNamespace(
        llm_model_id="test-model", frontend_url=ORIGIN, backfill_state_machine_arn="",
    ))
    return calls


def call(user: dict, method: str, path: str, body=None, query=None):
    event = {
        "resource": "/{proxy+}",
        "path": path,
        "httpMethod": method,
        "headers": {"Content-Type": "application/json", "Origin": ORIGIN},
        "multiValueHeaders": {},
        "queryStringParameters": query,
        "multiValueQueryStringParameters": {k: [v] for k, v in query.items()} if query else None,
        "pathParameters": {"proxy": path.lstrip("/")},
        "stageVariables": None,
        "requestContext": {
            "resourcePath": "/{proxy+}", "httpMethod": method, "path": f"/v1{path}",
            "stage": "v1", "requestId": "test",
            "authorizer": {"claims": {"sub": user["cognito_sub"], "email": user["email"]}},
        },
        "body": json.dumps(body) if body is not None else None,
        "isBase64Encoded": False,
    }
    resp = api.app.resolve(event, SimpleNamespace())
    payload = json.loads(resp["body"]) if resp.get("body") else None
    return resp["statusCode"], payload


@pytest.fixture
def inbox(ai, make_account):
    """Alice has two threads ingested through the real ingestion path."""
    user, account = make_account()
    gmail = FakeGmail()
    gmail.add("m1", "thread-q3", "Q3 planning", "The Q3 planning meeting is on Thursday at 3pm.")
    gmail.add("m2", "thread-q3", "Re: Q3 planning", "Bob will present the revenue deck.",
              sender="bob@example.com", date="Tue, 24 Nov 2026 09:00:00 +0000")
    gmail.add("m3", "thread-trip", "Offsite travel", "Flights to Denver are booked for May 4.")
    for message_id in gmail.messages:
        assert ingest.ingest_message(account, gmail, message_id)
    return SimpleNamespace(user=user, account=account, account_id=str(account["id"]))


def test_inbox_browsing(inbox):
    status, accounts = call(inbox.user, "GET", "/accounts")
    assert status == 200 and [a["id"] for a in accounts] == [inbox.account_id]

    status, threads = call(inbox.user, "GET", f"/accounts/{inbox.account_id}/threads")
    assert status == 200
    assert [t["thread_id"] for t in threads] == ["thread-q3", "thread-trip"]

    status, thread = call(inbox.user, "GET", f"/accounts/{inbox.account_id}/threads/thread-q3")
    assert status == 200
    assert [e["subject"] for e in thread["emails"]] == ["Q3 planning", "Re: Q3 planning"]
    assert "Thursday at 3pm" in thread["emails"][0]["body"]  # decrypted from S3


def test_manual_sync_requires_owned_account(inbox, make_account, monkeypatch):
    calls = []
    monkeypatch.setattr(api, "sync_account", lambda account: calls.append(account["id"]) or 1)

    status, result = call(inbox.user, "POST", f"/accounts/{inbox.account_id}/sync")
    assert status == 200 and result == {"queued": 1}
    assert calls == [inbox.account["id"]]

    other_user, other_account = make_account()
    assert other_user["id"] != inbox.user["id"]
    status, _ = call(inbox.user, "POST", f"/accounts/{other_account['id']}/sync")
    assert status == 404
    assert calls == [inbox.account["id"]]


def test_raw_mail_is_encrypted_in_s3(inbox, fake_s3):
    prefix = f"users/{inbox.user['id']}/accounts/{inbox.account_id}/"
    stored = [body for key, (body, _meta) in fake_s3.objects.items() if key.startswith(prefix)]
    assert len(stored) == 3
    assert all(b"Denver" not in body and b"Q3 planning" not in body for body in stored)


def test_summary_is_cached(inbox, ai):
    path = f"/accounts/{inbox.account_id}/threads/thread-q3/summary"
    first = call(inbox.user, "POST", path)
    second = call(inbox.user, "POST", path)

    assert first[0] == second[0] == 200
    assert first[1]["content"] == "- 2 email(s) about Q3 planning"
    assert second[1]["id"] == first[1]["id"]
    assert ai.summary == 1


def test_single_email_summary(inbox, make_user):
    thread = f"/accounts/{inbox.account_id}/threads/thread-q3"
    emails = call(inbox.user, "GET", thread)[1]["emails"]
    path = f"{thread}/emails/{emails[1]['id']}/summary"

    status, result = call(inbox.user, "POST", path)
    assert status == 200
    assert result == {"email_id": emails[1]["id"], "content": "- Single email: Re: Q3 planning"}

    assert call(inbox.user, "POST", f"{thread}/emails/not-an-email/summary")[0] == 404
    assert call(make_user(), "POST", path)[0] == 404


def test_action_item_with_unparseable_due_date_is_kept(inbox, monkeypatch):
    monkeypatch.setattr(llm, "extract_action_items", lambda _emails: [
        {"description": "Book the room", "owner": None, "due_date": "next Friday"},
    ])
    status, items = call(
        inbox.user, "POST", f"/accounts/{inbox.account_id}/threads/thread-q3/action-items"
    )
    assert status == 200
    assert items[0]["description"] == "Book the room" and items[0]["due_date"] is None


def test_draft_reply(inbox):
    status, draft = call(
        inbox.user, "POST", f"/accounts/{inbox.account_id}/threads/thread-q3/draft",
        {"tone": "friendly", "length": "short"},
    )
    assert status == 200
    assert draft["content"] == "[friendly/short] Thanks, bob@example.com"

    status, _ = call(inbox.user, "POST", f"/accounts/{inbox.account_id}/threads/thread-q3/draft",
                     {"tone": "sarcastic"})
    assert status == 400


def test_action_item_lifecycle(inbox):
    path = f"/accounts/{inbox.account_id}/threads/thread-q3/action-items"
    _, first = call(inbox.user, "POST", path)
    _, again = call(inbox.user, "POST", path)
    assert first[0]["id"] == again[0]["id"]  # idempotent extraction

    item_id = first[0]["id"]
    status, updated = call(inbox.user, "PATCH", f"/action-items/{item_id}", {"status": "done"})
    assert status == 200 and updated["status"] == "done"

    _, open_items = call(inbox.user, "GET", "/action-items", query={"status": "open"})
    _, done_items = call(inbox.user, "GET", "/action-items", query={"status": "done"})
    assert open_items == []
    assert [i["id"] for i in done_items] == [item_id]


def test_ask_returns_cited_sources(inbox):
    status, result = call(inbox.user, "POST", "/ask", {"question": "When are the Denver flights?"})

    assert status == 200
    assert result["answer"].startswith("See [1]")
    top = result["sources"][0]
    assert top["subject"] == "Offsite travel" and top["cited"] is True
    assert all(not s["cited"] for s in result["sources"][1:])


def test_other_users_cannot_reach_alices_data(inbox, make_user, ai):
    mallory = make_user()
    acct = inbox.account_id

    assert call(mallory, "GET", "/accounts")[1] == []
    assert call(mallory, "GET", f"/accounts/{acct}/threads")[0] == 404
    assert call(mallory, "GET", f"/accounts/{acct}/threads/thread-q3")[0] == 404
    assert call(mallory, "POST", f"/accounts/{acct}/threads/thread-q3/summary")[0] == 404
    assert call(mallory, "DELETE", f"/accounts/{acct}")[0] == 404
    assert call(mallory, "POST", "/ask", {"question": "Q3", "account_id": acct})[0] == 404

    _, answer = call(mallory, "POST", "/ask", {"question": "Denver flights"})
    assert answer["sources"] == []

    _, items = call(inbox.user, "POST", f"/accounts/{acct}/threads/thread-q3/action-items")
    assert call(mallory, "PATCH", f"/action-items/{items[0]['id']}", {"status": "done"})[0] == 404
    assert ai.summary == 0


def test_disconnect_deletes_mail_and_derived_data(inbox, fake_s3):
    acct = inbox.account_id
    call(inbox.user, "POST", f"/accounts/{acct}/threads/thread-q3/summary")

    status, body = call(inbox.user, "DELETE", f"/accounts/{acct}")

    assert status == 200 and body == {"deleted": acct}
    assert call(inbox.user, "GET", "/accounts")[1] == []
    assert not [k for k in fake_s3.objects if f"/accounts/{acct}/" in k]
    _, answer = call(inbox.user, "POST", "/ask", {"question": "Q3 planning"})
    assert answer["sources"] == []


def test_input_validation(inbox):
    assert call(inbox.user, "POST", "/ask", {"question": "  "})[0] == 400
    assert call(inbox.user, "POST", "/ask", {"question": "x" * 2001})[0] == 400
    assert call(inbox.user, "GET", "/action-items", query={"status": "maybe"})[0] == 400
    assert call(inbox.user, "GET", f"/accounts/{inbox.account_id}/threads",
                query={"before": "yesterday"})[0] == 400
