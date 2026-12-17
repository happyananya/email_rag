# Gmail Pub/Sub push synchronization

> Dev status: deployed and end-to-end validated on 2026-12-07. An explicit Sync Lambda invocation
> registered the Gmail watch, and authenticated Pub/Sub deliveries received HTTP `204` responses.

The selected design is **authenticated Google Pub/Sub push plus the existing 15-minute
EventBridge synchronization fallback**. Gmail push provides low-latency notifications; the Gmail
History API remains authoritative, and the scheduled job repairs delayed or missed notifications.
The scheduled job also renews Gmail watches when they are within one day of expiry.

## Fixed values for the dev environment

| Setting | Value |
|---|---|
| Google Cloud project | `cc-project-515319` |
| Topic ID | `email-rag-gmail` |
| Full topic name | `projects/cc-project-515319/topics/email-rag-gmail` |
| Push service account | `email-rag-pubsub-push@cc-project-515319.iam.gserviceaccount.com` |
| Subscription ID | `email-rag-gmail-push` |
| Push endpoint | `https://ujubbnss87.execute-api.us-east-1.amazonaws.com/v1/webhooks/gmail` |
| OIDC audience | `https://ujubbnss87.execute-api.us-east-1.amazonaws.com/v1/webhooks/gmail` |

The audience and endpoint must match these strings exactly, including `https://` and with no
trailing slash.

## One-time Google Cloud Console setup

1. Select project **CC-Project** (`cc-project-515319`) and enable the **Cloud Pub/Sub API**.
2. Open **Pub/Sub → Topics** and create topic `email-rag-gmail`.
3. On the topic's **Permissions** tab, add principal
   `gmail-api-push@system.gserviceaccount.com` with role **Pub/Sub Publisher**.
4. Open **IAM & Admin → Service Accounts** and create service account
   `email-rag-pubsub-push`. Do not grant it a broad project role.
5. Grant the Pub/Sub service agent permission to mint OIDC tokens:
   - Find the Google-managed principal
     `service-PROJECT_NUMBER@gcp-sa-pubsub.iam.gserviceaccount.com` in IAM. Enable
     **Include Google-provided role grants** if it is hidden.
   - Grant it **Service Account Token Creator** on the
     `email-rag-pubsub-push` service account. A project-level grant also works but is broader.
6. Open **Pub/Sub → Subscriptions** and create `email-rag-gmail-push`:
   - Topic: `email-rag-gmail`
   - Delivery type: **Push**
   - Endpoint URL: the push endpoint in the table above
   - Enable authentication: **Yes**
   - Service account: `email-rag-pubsub-push@cc-project-515319.iam.gserviceaccount.com`
   - Audience: the OIDC audience in the table above
   - Payload unwrapping: **Off** (the application expects the standard wrapped Pub/Sub message)
   - Leave retry and acknowledgment defaults unless testing shows a reason to tune them.

The person creating the authenticated subscription must be allowed to act as the selected service
account (the **Service Account User** role supplies that permission).

## AWS deployment after Google setup

Put these values in `infra/cdk.json`:

```json
"gmailPubsubTopic": "projects/cc-project-515319/topics/email-rag-gmail",
"gmailPubsubAudience": "https://ujubbnss87.execute-api.us-east-1.amazonaws.com/v1/webhooks/gmail",
"gmailPubsubServiceAccount": "email-rag-pubsub-push@cc-project-515319.iam.gserviceaccount.com"
```

Then run:

```bash
make deploy STAGE=dev
```

Newly connected accounts register `users.watch` as their backfill starts. The 15-minute scheduled
Sync Lambda run renews expiring watches and recovers missed notifications. For accounts connected
before push was configured, invoke the deployed Sync Lambda once with an empty event to register
their watch immediately.

## Validation

1. In Pub/Sub, confirm the subscription is active and its push endpoint is correct.
2. Invoke the Sync Lambda once, or wait for its next scheduled run.
3. Send a new email to the connected Gmail account.
4. Check the Sync Lambda CloudWatch log for a successful invocation and verify the message appears
   in the application. Pub/Sub considers any `2xx` response acknowledged; authentication or
   malformed-payload failures return `401` or `400` so Pub/Sub retries them.
5. Leave the EventBridge 15-minute schedule enabled. It is the recovery path when a push is delayed
   or lost and also renews expiring Gmail watches.

## Security behavior implemented in the webhook

The webhook rejects a request unless its bearer token:

- has a valid Google signature;
- has the exact configured audience;
- is unexpired;
- has a verified email claim; and
- belongs to the configured Pub/Sub push service account.

No shared token is placed in the webhook URL.
