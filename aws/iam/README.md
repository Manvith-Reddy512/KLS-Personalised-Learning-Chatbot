# IRSA IAM policies (least privilege, per service)

These four documents replace the previous single combined `irsa-permissions.json`
(removed in this pass). Each file grants only the DynamoDB table/index actions and
S3 bucket/object actions that service's code actually calls, nothing more.

| File | Service | DynamoDB | S3 |
|---|---|---|---|
| `user-service-policy.json` | user-service | `kls-users` (no GSIs used) | none |
| `document-service-policy.json` | document-service | `kls-documents` + `by_owner` GSI | read/write/delete + `ListBucket` (`head_bucket` health ping, 404 vs 403 on missing keys) + `GetBucketLocation` (startup `ensure_bucket()` bucket-region check) |
| `ingestion-service-policy.json` | ingestion-service | `kls-ingestion-jobs` + `by_document`, `by_active` GSIs | **read-only** `GetObject` + `ListBucket` (ingestion only downloads source files, it never writes to S3) |
| `chat-orchestrator-service-policy.json` | chat-orchestrator-service | `kls-conversations` + `by_updated` GSI | none (this service never touches S3) |

Derived by tracing each service's `dynamo_repository.py` / `routers` for the exact
boto3 calls made against `self.table.client` / the shared `S3ObjectStorage`
(`get_item`, `put_item`, `update_item`, `delete_item`, `query`, `batch_write_item`,
`transact_write_items`, `put`/`get`/`delete` -> `PutObject`/`GetObject`/`DeleteObject`,
`ping()` -> `head_bucket` -> `s3:ListBucket`, and document-service's startup
`ensure_bucket()` -> `head_bucket` + `get_bucket_location` -> `s3:ListBucket` +
`s3:GetBucketLocation`).

**Transactions have no `dynamodb:TransactWriteItems` IAM action.** Per AWS's DynamoDB
documentation ("Using IAM with DynamoDB transactions" and the Service Authorization
Reference), each `Put`/`Update`/`Delete` inside a `TransactWriteItems` request is authorised
by the underlying `dynamodb:PutItem` / `UpdateItem` / `DeleteItem` action (and `ConditionCheck`
by `dynamodb:ConditionCheckItem`, which this code does not use). So a service that issues a
transactional `Put` must be granted `dynamodb:PutItem`; this is why `PutItem` is present in all
four policies (user/document/ingestion create records through transactional `Put`s). The earlier
`dynamodb:TransactWriteItems` entries granted nothing and were removed.

`dynamodb:BatchWriteItem` (chat-orchestrator conversation delete, `DeleteRequest`s only) is its own
action and does not additionally require `dynamodb:DeleteItem`.

These policies have been checked against the source and AWS documentation only; they have **not**
been exercised against real IAM. Run them through the IAM Policy Simulator / a real IRSA smoke
test as part of deployment validation. If the document bucket uses SSE-KMS with a customer-managed
key, the document-service role additionally needs `kms:GenerateDataKey` / `kms:Decrypt` on that key
and the ingestion role `kms:Decrypt` (not granted here because the bucket's encryption config is
not part of this repository).

**`dynamodb:CreateTable` is intentionally omitted from every policy.** Table creation
only happens in `shared/common/dynamo.py`'s `ensure_table()`, and only when
`DB_BACKEND=dynamodb-local`; against real AWS (`DB_BACKEND=dynamodb`) that function
only issues `DescribeTable` and raises if the table is missing. Tables are provisioned
out-of-band (existing `kls-users`, `kls-documents`, `kls-ingestion-jobs`,
`kls-conversations` tables) and must stay that way.

Before attaching: replace `REPLACE_WITH_EXISTING_KLS_DOCUMENT_BUCKET` with the real,
already-provisioned S3 bucket name in `document-service-policy.json` and
`ingestion-service-policy.json`. Account ID `463556655498` and region `ap-south-2`
are filled in; update both if the target account/region ever changes.

Attach each document to its own IAM role, and reference that role's ARN from the
matching `eks.amazonaws.com/role-arn` annotation in `k8s/eks/service-accounts.yaml`.

Each role's **trust policy** must allow `sts:AssumeRoleWithWebIdentity` from the cluster's IAM OIDC
provider, restricted to exactly that service's Kubernetes ServiceAccount (placeholders in `<>` are
operator-supplied; none are known to this repository):

| Role (as named in `service-accounts.yaml`) | `<OIDC_PROVIDER>:sub` must equal |
|---|---|
| `kls-user-service` | `system:serviceaccount:kls3:user-service` |
| `kls-document-service` | `system:serviceaccount:kls3:document-service` |
| `kls-ingestion-service` | `system:serviceaccount:kls3:ingestion-service` |
| `kls-chat-orchestrator-service` | `system:serviceaccount:kls3:chat-orchestrator-service` |

and `<OIDC_PROVIDER>:aud` must equal `sts.amazonaws.com`, where `<OIDC_PROVIDER>` is the EKS cluster's
OIDC issuer URL without the `https://` prefix. If you create the roles under different names, update the
`eks.amazonaws.com/role-arn` annotations to match. The other four services (embedding, retrieval,
context-builder, llm) and the frontend call no AWS APIs in the Ollama profile and have no role.
No policy here was attached or applied to any AWS account by this change — these are
JSON documents only.
