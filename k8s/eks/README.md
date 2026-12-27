# KLS on EKS — AWS architecture profile

This directory is the cloud deployment profile for KLS. It deliberately keeps the existing
Compose/Minikube manifests intact. Do not apply the development infrastructure manifest
(`../infrastructure.yaml`) in this AWS profile: it deploys MongoDB and S3-compatible MinIO, whereas
this profile uses DynamoDB and Amazon S3. Redis, Qdrant and Ollama are persistent in-cluster
services. **Amazon Bedrock is intentionally not configured or used in this milestone.**

## Architecture mapping

| Diagram component | EKS/AWS configuration |
|---|---|
| React + NGINX gateway | Existing frontend image and `frontend.yaml`; NGINX routes `/api/v1/*` to the eight ClusterIP services |
| Cognito | `AUTH_PROVIDER=cognito`; user-service validates Cognito access-token JWTs |
| User/document/chat/job records | `DB_BACKEND=dynamodb`, region `ap-south-2`; four pre-provisioned tables described in `../../docs/AWS_INTEGRATION.md` |
| Uploaded learning materials | `STORAGE_BACKEND=s3`; pre-existing bucket, no auto-create |
| Ingestion queue | Redis (`REDIS_URL`); job state remains durable in DynamoDB |
| Vector search | Qdrant with persistent volume |
| Embeddings + answer generation | Self-hosted Ollama (`nomic-embed-text`, 768 dimensions + `qwen3:1.7b`) |
| Metrics | Prometheus/Grafana for local/application dashboards; see [CloudWatch integration](CLOUDWATCH.md) for the EKS Observability add-on handoff |
| Container registry | Existing ECR repositories; use `../../scripts/build-and-push-ecr.ps1` |

## Before applying

See [`CLOUDWATCH.md`](CLOUDWATCH.md) for the AWS-native logging and metrics integration handoff.

1. Confirm the existing EKS cluster, namespace, node capacity, VPC/subnet routing and ECR repository names.
2. Create/verify the four DynamoDB tables and indexes; runtime pods must not have `CreateTable` permission.
3. Verify the existing S3 bucket, encryption, versioning/lifecycle policy and service-scoped bucket permissions.
4. Configure Cognito pool/client IDs and Hosted UI callback/logout URLs. Frontend `VITE_*` values are public build-time settings; never use a client secret in the SPA.
5. Confirm an NGINX Ingress Controller already exists, set the hostname/TLS secret in `ingress.yaml`, and provision the certificate/secret. This manifest does not install a controller or create a public load balancer.
6. Configure the EKS OIDC provider and IRSA roles. Replace role ARN placeholders in `service-accounts.yaml` with actual roles. Scope each role to only the required DynamoDB table/index and S3 bucket/prefix actions. The LLM service does not need an AWS role in this Ollama-based profile.
7. Replace the bucket and Cognito placeholders in `configmap.yaml`.
8. Create the `kls3-secrets` Kubernetes Secret using `scripts/create-k8s-secret.ps1`. Only the internal service-to-service key is stored there; do not put AWS access keys in Kubernetes Secrets.
9. **Ollama capacity:** the included `ollama` StatefulSet downloads `qwen3:1.7b` and `nomic-embed-text` into a persistent 40 GiB PVC. Its runtime requests 1 CPU and 4 GiB and limits 2 CPU and 6 GiB; verify node allocatable capacity and system overhead. CPU-only inference works but may be slow; choose an appropriately sized node or add GPU scheduling/resources after selecting your instance type.
10. **Vector migration safety:** this profile selects `document_chunks_nomic_768`, a dedicated 768-dimensional collection. Do not delete, resize, or recreate any existing Qdrant collection. Existing vectors created with another embedding model must be re-ingested into this collection before querying them with Nomic.
11. Build and push images only after verifying the exact existing ECR repository names. The script refuses to create repositories and verifies the authenticated AWS account matches `AWS_ACCOUNT_ID`.

## Apply sequence (after review)

The local `k8s/configmap.yaml` is intentionally development-oriented. Apply the production ConfigMap instead so its resource name replaces the same `kls3-config` consumed by existing service Deployments. Apply the base namespace/storage/Redis/Qdrant/service manifests, but **exclude** the MongoDB and MinIO portions of `../infrastructure.yaml` and do not apply `../silo-bucket-job.yaml`.

Example order after replacing placeholders and image references:

```powershell
# Create the namespace first, then set INTERNAL_API_KEY and create the application Secret.
kubectl apply -f k8s/eks/namespace.yaml
$env:INTERNAL_API_KEY = '<random-32+-character-value>'
.\scripts\create-k8s-secret.ps1
# Replace the IMAGE_TAG placeholder in kustomization.yaml with the immutable tag just
# pushed by build-and-push-ecr.ps1 (see "ECR image build and publish" below), and fill
# in the configmap/IRSA bucket + Cognito values first.
# The kustomization pulls in ../services-batch*.yaml and ../frontend.yaml from outside k8s/eks,
# which kustomize only allows with the load restrictor relaxed:
kustomize build --load-restrictor LoadRestrictionsNone k8s/eks | kubectl apply -f -
```

Do not run this as a blind bulk apply: review each manifest, image name, storage class and PVC
binding against the existing cluster first. `kustomize build --load-restrictor LoadRestrictionsNone k8s/eks` is a client-side render (the flag is required
because the kustomization references manifests one directory up); follow it
with `kubectl apply --dry-run=server -f -` and inspect the rendered output before a real apply. Applying PVCs/StatefulSets can create billable storage
and must be approved. The optional Ingress requires an existing NGINX ingress controller, DNS and TLS secret; those are not created here. The Kustomize profile includes the `kls3` Namespace manifest. If your cluster already uses a different namespace, update all namespaced resources and the Kustomize namespace setting consistently before rendering.

## ECR image build and publish

From Windows PowerShell at the project root:

```powershell
# Build nine local images, tagged kls/<service>:<timestamp> (Docker Desktop must be running)
.\scripts\build-and-push-ecr.ps1

# AWS_ACCOUNT_ID (463556655498) and the ap-south-2 region are already the script's
# defaults. After authenticating via AWS SSO, push with an explicit immutable tag
# (every repository is IMAGE_TAG_MUTABILITY=IMMUTABLE, so "latest"/re-pushing an
# existing tag is rejected -- the script also refuses -Tag/$env:IMAGE_TAG='latest'):
$env:IMAGE_TAG = (git rev-parse --short HEAD)   # or any other immutable, versioned tag
.\scripts\build-and-push-ecr.ps1 -Push
```

After pushing, replace the `IMAGE_TAG` placeholder in every entry of
`k8s/eks/kustomization.yaml`'s `images:` block with the exact tag that was just published
(`$env:IMAGE_TAG` above). A find/replace is simplest and keeps the file's comments:

```powershell
(Get-Content k8s/eks/kustomization.yaml -Raw) -replace 'newTag: IMAGE_TAG', "newTag: $env:IMAGE_TAG" |
  Set-Content k8s/eks/kustomization.yaml -NoNewline
```

If you prefer `kustomize edit set image`, its left-hand side must be the image name used in
the manifests (`kls3/<service>`), not the ECR path:
`kustomize edit set image kls3/user-service=463556655498.dkr.ecr.ap-south-2.amazonaws.com/kls/user-service:$env:IMAGE_TAG`
(run once per service from `k8s/eks/`; it rewrites the file and drops its comments).
`newName` already points at the real, existing repositories; the tag must match the script's
output exactly. `scripts/preflight-eks.ps1` fails while any `newTag: IMAGE_TAG` remains.

The nine existing ECR repositories are `kls/user-service`, `kls/document-service`,
`kls/ingestion-service`, `kls/embedding-service`, `kls/retrieval-service`,
`kls/context-builder-service`, `kls/llm-service`, `kls/chat-orchestrator-service`, and
`kls/frontend`, all in account `463556655498` / region `ap-south-2`. If your existing names
ever differ, set `ECR_REPO_USER_SERVICE`, `ECR_REPO_DOCUMENT_SERVICE`,
`ECR_REPO_INGESTION_SERVICE`, `ECR_REPO_EMBEDDING_SERVICE`, `ECR_REPO_RETRIEVAL_SERVICE`,
`ECR_REPO_CONTEXT_BUILDER_SERVICE`, `ECR_REPO_LLM_SERVICE`,
`ECR_REPO_CHAT_ORCHESTRATOR_SERVICE`, and `ECR_REPO_FRONTEND` respectively (and update
`kustomization.yaml` to match). The script never creates an ECR repository, uses the active
AWS CLI identity, and does not request or store keys.

For Cognito frontend image builds, set `VITE_AUTH_PROVIDER=cognito`, `VITE_COGNITO_DOMAIN`,
`VITE_COGNITO_CLIENT_ID`, `VITE_COGNITO_REDIRECT_URI`, `VITE_COGNITO_LOGOUT_URI`, and optionally
`VITE_COGNITO_SCOPES` in the environment before building. These public settings are embedded at
build time; rebuild the frontend image whenever they change.

## Required verification before production

- Validate manifests with `kubectl apply --dry-run=server` against the target cluster.
- Confirm IRSA identity from each AWS-enabled pod and test least-privilege access.
- Run the complete upload → Redis queue → extraction/chunking → Ollama embeddings → Qdrant →
  retrieval → context builder → Ollama answer → DynamoDB chat-history workflow.
- Test Cognito access-token validation and cross-user document/chat isolation.
- Test S3 upload/download and DynamoDB reads/writes in `ap-south-2`.
- Verify Qdrant collection dimensions and ensure existing collection/data remains untouched.
- Confirm CloudWatch logs/alarms and Prometheus/Grafana dashboards. No live AWS operation is
  performed by the local test scripts.

## Bedrock scope

The `bedrock` provider implementation remains in the source tree for a future phase, but the EKS
profile in this handover is deliberately configured for Ollama. No Bedrock model ID, permissions,
IRSA policy, or invocation is required for this deployment.
