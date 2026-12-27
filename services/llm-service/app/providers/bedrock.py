"""Amazon Bedrock provider (Converse API). Written against the same interface as Ollama.
NOT exercised against real AWS yet (unit-tested with a fake client only).
Uses the default AWS credential chain (IAM role / IRSA on EKS). Requires boto3."""
import asyncio
import json
from typing import AsyncIterator, Optional

from botocore.config import Config

from app.providers.base import LLMProvider
from app.schemas import EmbedResponse, GenerateRequest, GenerateResponse, Usage
from shared.common.errors import AppError

_END = object()


class BedrockProvider(LLMProvider):
    name = "bedrock"

    def __init__(self, region: str, model_id: str, embed_model_id: str, embedding_dimensions: int = 1024, client=None):
        if client is None:
            try:
                import boto3
            except ImportError:
                raise RuntimeError("boto3 is not installed. Add it to services/llm-service/requirements.txt")
            client = boto3.client(
                "bedrock-runtime",
                region_name=region,
                config=Config(
                    connect_timeout=5,
                    read_timeout=180,
                    retries={"max_attempts": 3, "mode": "standard"},
                ),
            )
        self._client = client
        self.region = region
        self.model_id = model_id
        self.embed_model_id = embed_model_id
        if embedding_dimensions < 1:
            raise ValueError("embedding_dimensions must be positive")
        if embed_model_id.startswith("amazon.titan-embed-text-v2") and embedding_dimensions not in {256, 512, 1024}:
            raise ValueError("Titan Embeddings V2 supports dimensions 256, 512, or 1024")
        self.embedding_dimensions = embedding_dimensions

    def _kwargs(self, req: GenerateRequest) -> dict:
        system = [{"text": m.content} for m in req.messages if m.role == "system"]
        messages = [{"role": m.role, "content": [{"text": m.content}]} for m in req.messages if m.role != "system"]
        kwargs = {
            "modelId": self.model_id,
            "messages": messages,
            "inferenceConfig": {"temperature": req.temperature, "maxTokens": req.max_tokens or 1024},
        }
        if system:
            kwargs["system"] = system
        return kwargs

    async def generate(self, req: GenerateRequest) -> GenerateResponse:
        try:
            resp = await asyncio.to_thread(self._client.converse, **self._kwargs(req))
        except Exception as exc:
            raise AppError(502, "llm_error", f"Bedrock call failed: {exc.__class__.__name__}")
        usage = resp.get("usage", {})
        return GenerateResponse(
            content=resp["output"]["message"]["content"][0]["text"],
            provider=self.name,
            model=self.model_id,
            usage=Usage(prompt_tokens=usage.get("inputTokens", 0), completion_tokens=usage.get("outputTokens", 0)),
        )

    async def stream(self, req: GenerateRequest) -> AsyncIterator[str]:
        """True token streaming: blocking boto3 iterator runs in a thread, bridged via a queue."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()

        def worker() -> None:
            try:
                resp = self._client.converse_stream(**self._kwargs(req))
                for event in resp["stream"]:
                    text = event.get("contentBlockDelta", {}).get("delta", {}).get("text")
                    if text:
                        loop.call_soon_threadsafe(queue.put_nowait, text)
            except Exception as exc:
                loop.call_soon_threadsafe(queue.put_nowait, exc)
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, _END)

        loop.run_in_executor(None, worker)
        while True:
            item = await queue.get()
            if item is _END:
                return
            if isinstance(item, Exception):
                raise AppError(502, "llm_error", f"Bedrock streaming failed: {item.__class__.__name__}")
            yield item

    async def embed(self, texts: list[str], input_type: Optional[str] = None) -> EmbedResponse:
        def _one(text: str) -> list[float]:
            # Titan Embeddings V2 supports an explicit output dimension (256/512/1024).
            # This is intentionally configured, never inferred by truncating a vector.
            payload = {"inputText": text, "dimensions": self.embedding_dimensions}
            r = self._client.invoke_model(
                modelId=self.embed_model_id,
                contentType="application/json",
                accept="application/json",
                body=json.dumps(payload),
            )
            return json.loads(r["body"].read())["embedding"]

        try:
            vectors = [await asyncio.to_thread(_one, t) for t in texts]
        except Exception as exc:
            raise AppError(502, "llm_error", f"Bedrock embedding failed: {exc.__class__.__name__}")
        if not vectors or any(len(vector) != self.embedding_dimensions for vector in vectors):
            actual = len(vectors[0]) if vectors else 0
            raise AppError(
                502,
                "dimension_mismatch",
                f"Bedrock embedding model returned {actual}-dimension vectors, expected {self.embedding_dimensions}",
            )
        return EmbedResponse(
            embeddings=vectors,
            provider=self.name,
            model=self.embed_model_id,
            dimensions=self.embedding_dimensions,
        )

    async def health(self) -> bool:
        return True  # credentials/model access are validated on first call

    def info(self) -> dict:
        return {
            "provider": self.name,
            "model": self.model_id,
            "embed_model": self.embed_model_id,
            "embedding_dimensions": self.embedding_dimensions,
            "region": self.region,
        }
