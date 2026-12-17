"""Sync Lambda (diagram steps 12-18): incremental sync via the Gmail History API.

Triggered by:
  * EventBridge Scheduler (periodic): syncs every active account and renews expiring watches.
  * SQS notifications from the Gmail Pub/Sub webhook: syncs matching mailboxes.
New message ids are put on the SQS ingestion queue for the Worker Lambda.
"""

import base64
import binascii
import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import boto3
import httpx
from aws_lambda_powertools import Logger
from google.auth.exceptions import GoogleAuthError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from email_rag import repo
from email_rag.config import settings
from email_rag.services import queue
from email_rag.services.gmail import GmailClient

logger = Logger()


@lru_cache(maxsize=16)
def _verify_google_token(token: str, audience: str) -> dict:
    """Verify a Google-signed OIDC token; cached tokens are still expiry-checked per request."""
    return id_token.verify_oauth2_token(token, google_requests.Request(), audience=audience)


def _authenticate_pubsub(event: dict) -> bool:
    config = settings()
    if not config.gmail_pubsub_audience or not config.gmail_pubsub_service_account:
        logger.error("Pub/Sub OIDC authentication is not configured")
        return False

    headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
    authorization = headers.get("authorization", "")
    if not authorization.startswith("Bearer "):
        return False

    try:
        claims = _verify_google_token(
            authorization.removeprefix("Bearer ").strip(), config.gmail_pubsub_audience
        )
    except (GoogleAuthError, ValueError):
        logger.warning("Pub/Sub supplied an invalid OIDC token")
        return False

    return (
        claims.get("email", "").lower() == config.gmail_pubsub_service_account.lower()
        and claims.get("email_verified") is True
        and int(claims.get("exp", 0)) > int(time.time())
    )


def _decode_push_data(value: str) -> dict:
    padded = value + "=" * (-len(value) % 4)
    return json.loads(base64.urlsafe_b64decode(padded))


def sync_account(account: dict, renew_watch: bool = False) -> int:
    gmail = GmailClient(account["secret_arn"])
    account_id = str(account["id"])
    if not account["history_id"]:
        # A newly connected account has not yet reached the Start backfill step.
        return 0
    try:
        ids, latest = gmail.history_since(account["history_id"])
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:  # history id too old: needs a fresh backfill
            if account.get("status") == "backfilling":
                return 0
            logger.warning("history expired", extra={"account_id": account_id})
            repo.update_sync_state(account_id, status="backfilling")
            boto3.client("stepfunctions").start_execution(
                stateMachineArn=settings().backfill_state_machine_arn,
                input=json.dumps({"account_id": account_id}),
            )
            return 0
        raise
    queued = queue.enqueue_messages(account_id, ids, live=True)

    watch_exp = None
    expiring = account["watch_expiration"] is None or account["watch_expiration"] < (
        datetime.now(UTC) + timedelta(days=1)
    )
    if renew_watch and expiring and settings().gmail_pubsub_topic:
        w = gmail.watch(settings().gmail_pubsub_topic)
        watch_exp = datetime.fromtimestamp(int(w["expiration"]) / 1000, tz=UTC)

    repo.update_sync_state(account_id, history_id=latest, watch_expiration=watch_exp)
    return queued


def _handle_webhook(event: dict) -> dict:
    if not _authenticate_pubsub(event):
        return {"statusCode": 401, "body": "unauthorized"}

    try:
        push = json.loads(event.get("body") or "{}")
        data = _decode_push_data(push["message"]["data"])
        email_address = data["emailAddress"]
        history_id = str(data["historyId"])
    except (binascii.Error, KeyError, TypeError, ValueError):
        logger.warning("Pub/Sub supplied a malformed Gmail notification")
        return {"statusCode": 400, "body": "invalid notification"}
    if not isinstance(email_address, str) or not email_address or not history_id:
        return {"statusCode": 400, "body": "invalid notification"}

    boto3.client("sqs").send_message(
        QueueUrl=settings().gmail_sync_queue_url,
        MessageBody=json.dumps({"email_address": email_address, "history_id": history_id}),
        MessageGroupId=hashlib.sha256(email_address.lower().encode()).hexdigest(),
    )
    # Acknowledge only after SQS accepts the notification. EventBridge remains the fallback.
    return {"statusCode": 204, "body": ""}


@logger.inject_lambda_context
def webhook_handler(event, context):
    return _handle_webhook(event)


def _handle_queued_notifications(event: dict) -> dict:
    failures = []
    for record in event["Records"]:
        try:
            notification = json.loads(record["body"])
            for account in repo.get_accounts_by_email(notification["email_address"]):
                sync_account(account)
        except Exception:
            logger.exception("queued Gmail sync failed", extra={"message_id": record["messageId"]})
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}


@logger.inject_lambda_context
def handler(event, context):
    if "Records" in event:
        return _handle_queued_notifications(event)

    total = 0
    for account in repo.list_active_accounts():
        try:
            total += sync_account(account, renew_watch=True)
        except Exception:
            logger.exception("sync failed", extra={"account_id": str(account["id"])})
    logger.info("scheduled sync complete", extra={"queued": total})
    return {"queued": total}
