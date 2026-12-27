"""Central settings. Every value comes from environment variables (12-factor),
so the same image runs in Docker Compose, Minikube and later EKS."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    service_name: str = "service"
    environment: str = "development"
    log_level: str = "INFO"
    version: str = "0.1.0"

    # Data stores
    mongo_uri: str = "mongodb://mongo:27017"
    mongo_db: str = "kls"
    redis_url: str = "redis://redis:6379/0"
    qdrant_url: str = "http://qdrant:6333"
    qdrant_collection: str = "document_chunks"

    # Object storage: S3-compatible API (MinIO locally, Amazon S3 in AWS).
    # storage_backend is the ONLY switch that controls credential wiring:
    #   "minio" -> local dev: uses s3_endpoint_url + the explicit access/secret keys below.
    #   "s3"    -> AWS: s3_access_key/s3_secret_key are IGNORED even if non-empty, so a forgotten
    #              or leftover local credential can never be sent to real AWS. Auth is always via
    #              boto3's default credential provider chain (IAM role / IRSA on EKS).
    storage_backend: str = "minio"  # "minio" | "s3"
    s3_auto_create_bucket: bool = False  # explicit opt-in; MinIO local startup may still create buckets
    s3_endpoint_url: str = "http://minio:9000"  # only used when storage_backend == "minio"
    s3_access_key: str = ""   # only used when storage_backend == "minio"; set via MINIO_ROOT_USER locally
    s3_secret_key: str = ""   # only used when storage_backend == "minio"; set via MINIO_ROOT_PASSWORD locally
    s3_bucket: str = "documents"
    s3_region: str = "ap-south-2"  # Asia Pacific (Hyderabad) — target architecture region

    # Auth: any OIDC provider (Keycloak now, Cognito later)
    oidc_issuer_url: str = "http://keycloak:8080/realms/kls"

    # Primary data store for user/conversation/document/job records.
    # db_backend is the ONLY switch that controls which repository + credential wiring is used
    # (mirrors storage_backend above):
    #   "mongo"            -> local dev default: unchanged MongoDB behaviour.
    #   "dynamodb-local"   -> local DynamoDB Local container, via dynamodb_endpoint_url + the
    #                         explicit access/secret keys below (DynamoDB Local ignores their
    #                         values but boto3 requires something be set).
    #   "dynamodb"         -> AWS: dynamodb_access_key/dynamodb_secret_key are IGNORED even if
    #                         non-empty and no endpoint_url is ever passed, so a forgotten local
    #                         credential can never reach real AWS. Auth is always via boto3's
    #                         default credential provider chain (IAM role / IRSA on EKS).
    db_backend: str = "mongo"  # "mongo" | "dynamodb-local" | "dynamodb"
    dynamodb_endpoint_url: str = "http://dynamodb-local:8000"  # only used when db_backend == "dynamodb-local"
    dynamodb_access_key: str = "local"   # only used when db_backend == "dynamodb-local"
    dynamodb_secret_key: str = "local"   # only used when db_backend == "dynamodb-local"
    dynamodb_region: str = "ap-south-2"  # Asia Pacific (Hyderabad) — target architecture region
    dynamodb_table_prefix: str = "kls-"

    # LLM provider selection ("ollama" | "bedrock")
    llm_provider: str = "ollama"
    ollama_base_url: str = "http://host.docker.internal:11434"
    ollama_model: str = "qwen3:1.7b"
    ollama_embed_model: str = "nomic-embed-text"
    ollama_think: bool = False  # Qwen3 "thinking" mode off = faster answers
    llm_timeout_seconds: float = 180.0
    bedrock_region: str = "ap-south-2"  # Asia Pacific (Hyderabad) — target architecture region
    # Claude text-generation models are NOT invocable with a bare model ID from ap-south-2 (or
    # ap-south-1): Bedrock only exposes them there through the India geographic cross-Region
    # inference profile ("in.<provider>.<model-id>"), which routes to ap-south-1/ap-south-2.
    # A bare "anthropic.claude-..." modelId will fail with ValidationException/AccessDenied from
    # this region. Titan Text Embeddings V2 IS directly in-region in ap-south-2, so it keeps a
    # bare model ID. See docs: https://docs.aws.amazon.com/bedrock/latest/userguide/cross-region-inference-support.html
    bedrock_model_id: str = "in.anthropic.claude-3-haiku-20240307-v1:0"
    bedrock_embed_model_id: str = "amazon.titan-embed-text-v2:0"
    bedrock_embedding_dimensions: int = 1024  # Titan Embeddings V2 default; set EMBEDDING_DIMENSIONS to match Qdrant

    # Internal service URLs (Docker/K8s DNS names)
    user_service_url: str = "http://user-service:8000"
    document_service_url: str = "http://document-service:8000"
    ingestion_service_url: str = "http://ingestion-service:8000"
    embedding_service_url: str = "http://embedding-service:8000"
    retrieval_service_url: str = "http://retrieval-service:8000"
    context_builder_service_url: str = "http://context-builder-service:8000"
    llm_service_url: str = "http://llm-service:8000"
    chat_orchestrator_service_url: str = "http://chat-orchestrator-service:8000"


@lru_cache
def get_settings() -> Settings:
    return Settings()
