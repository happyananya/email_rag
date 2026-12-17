# Email RAG

Email RAG is a cloud-based email assistant that helps users work through a large inbox without
manually reading every message or thread. After a user connects Gmail, the application keeps a
searchable copy of the mailbox and provides thread summaries, editable reply drafts, action-item
extraction, and natural-language inbox questions with links back to the supporting emails.

The project was built as a multi-tenant AWS application, with an asynchronous ingestion pipeline
for reliability and Retrieval-Augmented Generation (RAG) for source-grounded answers.

**Team:** Gurleen Kaur, Aman Kumar, Harindham Sharma, and Ananya Agarwal

## Live application

**Deployed web application:** [https://d1obu7czsxlvos.cloudfront.net](https://d1obu7czsxlvos.cloudfront.net)

The deployment uses the `dev` environment in `us-east-1`. Users can create an application account
through Amazon Cognito. The Google OAuth consent screen is currently in testing mode, so a reviewer
must be added as a Google OAuth test user before connecting a Gmail account. Please contact the team
with the reviewer's Google email address if access is required.

For a quick review of the application:

1. Sign up or sign in.
2. Open **Accounts** and connect a Gmail account.
3. Open **Inbox** to see the newest messages. Older messages continue indexing in the background,
   up to the 2,000-message initial backfill limit. Use **Refresh inbox** to check for new mail.
4. Read messages, summarize a thread, draft a reply, or extract action items.
5. Open **Ask** to query the indexed inbox. Citations and source entries open the referenced email.

## Motivation

Important information is often spread across long email threads and multiple messages. Finding a
decision, deadline, attachment, or follow-up can require repeated searches and manual reading. A
useful email assistant therefore needs to do more than generate text: it must keep the mailbox in
sync, retrieve the correct evidence, isolate each user's data, and let the user verify an answer
against the original message.

Email RAG addresses those requirements with an event-driven ingestion pipeline and grounded inbox
question answering. Generated replies remain editable and are never sent automatically.

## Project goals

The project was designed around five goals:

1. Deliver a working AWS-hosted application with secure Gmail OAuth integration.
2. Reduce routine email-triage effort through concise summaries, contextual reply drafts, and
   structured action items. The proposal set performance targets of roughly 10 seconds for a
   summary and 15 seconds for a reply draft.
3. Answer inbox questions with semantic retrieval and visible citations rather than unsupported
   model output.
4. Protect private mailbox data through encryption, least-privilege access, and strict per-tenant
   isolation.
5. Apply cloud-computing concepts in a complete system: infrastructure as code, elastic compute,
   managed storage, event-driven processing, failure recovery, monitoring, and cost controls.

## What the application supports

- Secure Gmail connection through OAuth 2.0.
- Initial mailbox backfill and continued synchronization through authenticated Google Pub/Sub
  notifications, with a scheduled 15-minute synchronization fallback.
- An inbox view that renders both plain-text and HTML email content.
- In-app inbox refresh without reloading the entire page.
- Thread summaries generated on demand and cached until the thread changes, plus summaries of
  individual emails within a thread.
- Editable reply drafts with selectable tone and length.
- Action-item extraction with open and completed states.
- Semantic inbox questions across all connected Gmail accounts or one selected account.
- Source-grounded answers with clickable citations that open the referenced email and thread.
- Multiple connected Gmail accounts and account disconnection with associated-data cleanup.

## System architecture

```mermaid
flowchart LR
    U[Web browser] --> CF[CloudFront]
    CF --> WEB[S3-hosted Next.js application]
    U -->|Sign in| COG[Amazon Cognito]
    U -->|JWT API calls| APIGW[API Gateway]
    COG -.->|JWT validation| APIGW
    APIGW --> API[API Lambda]

    API --> BEDROCK[Amazon Bedrock]
    API --> DB[(RDS PostgreSQL + pgvector)]
    API --> EMAILS[(Encrypted email storage in S3)]
    API --> SF[Step Functions backfill]
    API -->|Refresh inbox| GMAIL
    API -->|New message IDs| LIVE[Live SQS queue]

    GMAIL[Gmail API] --> PUBSUB[Google Pub/Sub]
    PUBSUB --> APIGW
    EB[EventBridge schedule] --> SYNC[Sync Lambda]
    APIGW --> SYNC
    SYNC --> GMAIL
    SYNC --> LIVE
    SF --> BULK[Backfill SQS queue]
    LIVE --> WORKER[Worker Lambda]
    BULK --> WORKER
    WORKER --> GMAIL
    WORKER --> BEDROCK
    WORKER --> EMAILS
    WORKER --> DB
    LIVE --> DLQ[Dead-letter queue]
    BULK --> DLQ
```

The frontend is a statically exported Next.js application served through CloudFront. Cognito issues
the user token that API Gateway validates before invoking the application API. Connecting Gmail
starts a Step Functions workflow that pages through the mailbox and places message IDs on SQS.
New mail and the first ten messages of a new backfill use a separate queue so they are processed
promptly while older messages are indexed. Workers retrieve, parse, chunk, embed, and store each
message independently. The inbox Refresh button requests an incremental Gmail sync and polls for
newly indexed mail.

New mail normally arrives through Gmail push notifications. Google Pub/Sub sends an authenticated
request to the public webhook, where the Sync Lambda verifies Google's signed OIDC token before
reading Gmail history. EventBridge runs the same synchronization path every 15 minutes so a delayed
or missed push notification does not leave the index stale.

## Retrieval-Augmented Generation

The inbox question-answering flow is deliberately separated into retrieval and generation:

1. Email text is parsed and divided into overlapping chunks during ingestion.
2. Amazon Titan Text Embeddings V2 converts each chunk into a 1,024-dimensional embedding.
3. Embeddings and email metadata are stored in PostgreSQL using the `pgvector` extension and an
   HNSW cosine-similarity index.
4. A question is embedded and matched against the current user's most relevant chunks.
5. Claude Haiku 4.5 generates an answer from those excerpts and returns numbered citations.

The interface displays the supporting subject, sender, and date for each cited result. Clicking a
citation opens the associated thread and highlights the exact source email.

## Architecture decisions and trade-offs

| Decision | Why it was selected | Trade-off |
|---|---|---|
| PostgreSQL with pgvector | Relational data and embeddings share one tenant-aware database, simplifying consistency, filtering, and operations | A dedicated vector engine could scale farther for a much larger corpus |
| Lambda with Step Functions | Lambda suits bursty API and synchronization traffic; Step Functions divides long mailbox backfills into retryable pages | Lambda introduces cold starts and individual invocations have a time limit |
| Asynchronous ingestion through SQS | Synchronization can discover messages quickly while workers process each message independently with retries and DLQ isolation | Newly received email becomes searchable after a short processing delay |
| Pub/Sub push plus scheduled synchronization | Push provides low-latency updates while the schedule repairs missed notifications and renews Gmail watches | The fallback performs periodic provider calls and the push path requires Google Cloud configuration |
| Managed models through Bedrock | The application does not operate model-serving infrastructure and can select smaller models for cost and latency | Inference is usage-based and requires token, latency, and quota monitoring |

These choices favor operational simplicity, recoverability, and course-project cost constraints over
maximum-scale infrastructure. The initial proposal considered Aurora PostgreSQL; the deployed
environment uses a standard encrypted RDS PostgreSQL instance with `pgvector`, while preserving the
same relational and vector-search design.

### Changes from the original proposal

| Proposed | Built | Reason |
|---|---|---|
| Aurora PostgreSQL with pgvector | RDS PostgreSQL 16 with pgvector | Fits the AWS account plan and stays private; same schema and vector search |
| Route 53 domain and ACM certificate | CloudFront URL; custom domain is optional in the CDK stack | No custom domain is configured for the deployment |
| Inbox Q&A reloads source emails from S3 | Q&A uses the chunk text stored next to each vector | Avoids extra S3 reads and decryption per question; citations still open the full email |
| Questions over the full inbox | Initial backfill is capped at 2,000 messages; new mail keeps syncing | Bounds embedding cost and Gmail API quota use |

## AWS services and responsibilities

| Service | Role in the system |
|---|---|
| S3 and CloudFront | Host and deliver the frontend; store encrypted raw email content |
| Cognito | User registration, sign-in, and JWT-based application authentication |
| API Gateway and Lambda | Expose the API and run account, inbox, AI, synchronization, and ingestion logic |
| Step Functions | Coordinate the paginated initial Gmail backfill with retries and failure handling |
| SQS and DLQ | Decouple mailbox discovery from processing and retain repeatedly failed messages |
| EventBridge | Run the 15-minute synchronization and Gmail watch-renewal fallback |
| RDS PostgreSQL and pgvector | Store tenant data, email metadata, application state, and vector embeddings |
| Amazon Bedrock | Run Titan Text Embeddings V2 and Claude Haiku 4.5 |
| KMS and Secrets Manager | Protect data keys, database credentials, OAuth credentials, and account tokens |
| CloudWatch, X-Ray, SNS, and Budgets | Provide logs, tracing, dashboards, alarms, notifications, and cost controls |

The AWS infrastructure is defined with the AWS Cloud Development Kit (CDK) and deployed as
separate frontend, authentication, data, and backend CloudFormation stacks.

## Security and tenant isolation

- API routes require a valid Cognito token, except for the Google Pub/Sub webhook.
- The Pub/Sub webhook validates the Google token signature, audience, expiration, verified email,
  and expected push-service-account identity.
- PostgreSQL row-level security and explicit `user_id` filters isolate tenant-owned rows.
- Composite foreign keys prevent cross-tenant account references.
- Raw email is encrypted before upload with a per-tenant AES-256-GCM data key. KMS wraps each data
  key using a tenant-specific encryption context, in addition to AWS encryption at rest.
- OAuth tokens and application credentials are kept in Secrets Manager rather than source code.
- S3 blocks public access, requires TLS, and separates objects by user and account prefix.
- Email text is treated as untrusted model input and is delimited before being sent to Bedrock.

## Reliability and operations

- SQS gives the ingestion path retryable, at-least-once delivery; database writes are idempotent.
- Failed records move to a dead-letter queue after four receives instead of blocking the batch.
- Expired Gmail history cursors automatically start a fresh backfill.
- Gmail watches are renewed before expiration.
- CloudWatch alarms cover Lambda errors, API failures, queue age, and DLQ depth.
- An operations dashboard, X-Ray tracing, SNS alerts, and an AWS monthly budget are provisioned by
  the CDK application.

## Technology stack

- **Frontend:** Next.js, React, TypeScript, AWS Amplify UI
- **Backend:** Python 3.12, AWS Lambda Powertools, Psycopg, Anthropic Bedrock SDK
- **Data:** PostgreSQL 16, pgvector, Amazon S3
- **Infrastructure:** AWS CDK in Python, CloudFormation
- **External integration:** Gmail API, Google OAuth 2.0, Google Pub/Sub
- **Models:** Claude Haiku 4.5 and Amazon Titan Text Embeddings V2 through Amazon Bedrock

## Local development

Prerequisites are Python 3.12, Node.js 22 or newer, Docker, and AWS credentials when exercising
cloud-backed features.

```bash
make setup
make db-up
make migrate
make test
make lint
```

To run the frontend against the deployed API:

```bash
cp frontend/.env.example frontend/.env.local
# Fill the API URL and Cognito values from `make outputs`.
make frontend-dev
```

The frontend will be available at `http://localhost:3000`. Docker is required only for the local
PostgreSQL integration environment; it is not required to run the frontend against AWS.

## Testing and evaluation

```bash
make test                 # backend unit tests
make test-integration     # PostgreSQL, row-level-security, and API integration tests
make lint                 # Python linting and TypeScript checking
make frontend-build       # production frontend build
make rag-eval             # retrieval and answer-quality evaluation using Bedrock
make latency-eval         # summary and draft latency against proposal targets
make eval-report          # publish the latest JSON results as Markdown and SVG charts
```

The RAG evaluation corpus contains synthetic emails and questions with known evidence. It measures
retrieval hit rate, recall, mean reciprocal rank, answer accuracy, citation precision, abstention,
and latency. Integration tests exercise tenant isolation, encrypted object storage, API behavior,
and the PostgreSQL schema with external services replaced by controlled test doubles.

### Recorded evaluation results

The controlled RAG evaluation achieved 100% retrieval hit rate, recall, answer accuracy, and
abstention accuracy across 24 questions, with 97.7% citation precision. In an authenticated test of
the deployed AWS application, summary and draft p90 latency were 2.60 seconds and 1.55 seconds,
respectively, and all 30 endpoint requests succeeded. These are single-client measurements rather
than a concurrent-user load test. See the
[combined evaluation report](backend/evals/results/published/evaluation-report.md) for the
methodology, complete metrics, raw JSON results, and charts.

## Deployment

The application is deployed in `us-east-1` using AWS CDK:

```bash
npx aws-cdk@latest bootstrap aws://<AWS_ACCOUNT_ID>/us-east-1
make deploy STAGE=dev
make outputs STAGE=dev
```

Google OAuth credentials must be stored in Secrets Manager after the first deployment. Gmail push
synchronization also requires the Google Pub/Sub topic, authenticated push subscription, and Gmail
publisher permission described in the setup guide below.

## Project documentation

- [Project proposal](docs/project-proposal.pdf)
- [Architecture diagram](docs/architecture.pdf)
- [Architecture and implementation overview](docs/architecture.md)
- [Google Pub/Sub synchronization setup](docs/google-pubsub-setup.md)
- [Deployment and operations runbook](docs/operations.md)
- [AWS service configuration and team responsibilities](docs/team-aws-setup.md)

## Current scope

| Proposal item | Current status |
|---|---|
| AWS-hosted web application with authentication | Implemented and deployed |
| Gmail OAuth, initial backfill, and incremental synchronization | Implemented |
| Thread and single-email summaries, configurable reply drafts, and action-item extraction | Implemented |
| Source-cited inbox Q&A using semantic search | Implemented |
| Multiple connected Gmail accounts | Implemented |
| Tenant isolation, encryption, monitoring, and cost controls | Implemented |
| Gmail deletion and label changes | Not synchronized; the incremental sync indexes newly added messages |
| Outlook, Yahoo, and calendar integrations | Stretch goal; not implemented |
| Provider-side reply sending and follow-up reminders | Stretch goal; not implemented |
| Digests, priority classification, and automated PII redaction | Stretch goal; not implemented |

Reply drafts are generated for review and editing but are not sent by the application.
