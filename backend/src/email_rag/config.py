"""Runtime configuration, read from environment variables set by CDK (or .env locally)."""

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    aws_region: str
    # Database: DATABASE_URL for local dev, DB_SECRET_ARN (RDS-generated secret) in AWS.
    database_url: str | None
    db_secret_arn: str | None
    # Role the app switches to after connecting; row-level security applies to it ("" disables).
    db_app_role: str
    # KMS key that wraps the per-tenant data keys (services/crypto.py).
    data_key_id: str
    email_bucket: str
    ingest_queue_url: str
    live_ingest_queue_url: str
    gmail_sync_queue_url: str
    backfill_state_machine_arn: str
    # Bedrock
    llm_model_id: str
    embedding_model_id: str
    embedding_dimensions: int
    # Google OAuth / Gmail
    google_client_secret_arn: str
    oauth_redirect_uri: str
    gmail_pubsub_topic: str
    gmail_pubsub_audience: str
    gmail_pubsub_service_account: str
    frontend_url: str
    # RAG
    rag_top_k: int


@lru_cache
def settings() -> Settings:
    env = os.environ.get
    return Settings(
        aws_region=env("AWS_REGION", "us-east-1"),
        database_url=env("DATABASE_URL"),
        db_secret_arn=env("DB_SECRET_ARN"),
        db_app_role=env("DB_APP_ROLE", "emailrag_app"),
        data_key_id=env("DATA_KEY_ID", "alias/email-rag-data"),
        email_bucket=env("EMAIL_BUCKET", "email-rag-local"),
        ingest_queue_url=env("INGEST_QUEUE_URL", ""),
        live_ingest_queue_url=env("LIVE_INGEST_QUEUE_URL", env("INGEST_QUEUE_URL", "")),
        gmail_sync_queue_url=env("GMAIL_SYNC_QUEUE_URL", ""),
        backfill_state_machine_arn=env("BACKFILL_STATE_MACHINE_ARN", ""),
        llm_model_id=env(
            "LLM_MODEL_ID", "us.anthropic.claude-haiku-4-5-20251001-v1:0"
        ),
        embedding_model_id=env("EMBEDDING_MODEL_ID", "amazon.titan-embed-text-v2:0"),
        embedding_dimensions=int(env("EMBEDDING_DIMENSIONS", "1024")),
        google_client_secret_arn=env("GOOGLE_CLIENT_SECRET_ARN", ""),
        oauth_redirect_uri=env("OAUTH_REDIRECT_URI", "http://localhost:3000/auth/callback"),
        gmail_pubsub_topic=env("GMAIL_PUBSUB_TOPIC", ""),
        gmail_pubsub_audience=env("GMAIL_PUBSUB_AUDIENCE", ""),
        gmail_pubsub_service_account=env("GMAIL_PUBSUB_SERVICE_ACCOUNT", ""),
        frontend_url=env("FRONTEND_URL", "http://localhost:3000"),
        rag_top_k=int(env("RAG_TOP_K", "8")),
    )
