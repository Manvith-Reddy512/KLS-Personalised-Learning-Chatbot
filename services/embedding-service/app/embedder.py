"""Turns text into vectors by calling llm-service /v1/embed (the only service that talks to Ollama/Bedrock)."""
from typing import Any, Protocol

from shared.common.errors import AppError


class _Poster(Protocol):
    async def post(self, path: str, **kwargs: Any) -> Any: ...


class Embedder:
    def __init__(self, llm: _Poster, expected_dimensions: int, batch_size: int):
        self.llm = llm
        self.expected_dimensions = expected_dimensions
        self.batch_size = batch_size

    async def embed(self, texts: list[str], input_type: str) -> tuple[list[list[float]], str]:
        """Returns (vectors in input order, model name). Raises AppError on any provider problem."""
        vectors: list[list[float]] = []
        model = ""
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i : i + self.batch_size]
            data = await self.llm.post("/v1/embed", json={"texts": batch, "input_type": input_type})
            got = data.get("embeddings", [])
            if len(got) != len(batch):
                raise AppError(502, "embedding_failed", "LLM service returned the wrong number of embeddings")
            if any(len(v) != self.expected_dimensions for v in got):
                raise AppError(502, "dimension_mismatch",
                               f"Embedding model returned {len(got[0])}-dimension vectors, expected "
                               f"{self.expected_dimensions}. Check the active embedding provider and EMBEDDING_DIMENSIONS.")
            vectors.extend(got)
            model = data.get("model", model)
        return vectors, model
