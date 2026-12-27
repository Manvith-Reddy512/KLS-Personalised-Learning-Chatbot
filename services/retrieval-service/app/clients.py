from shared.common.errors import AppError
from shared.common.http import ServiceClient
from shared.common.internal import internal_headers


class QueryEmbedder:
    """Embeds a search question via embedding-service (input_type=query -> nomic 'search_query:' prefix)."""

    def __init__(self, base_url: str, timeout: float):
        self._c = ServiceClient("embedding-service", base_url, timeout)

    async def embed_query(self, text: str) -> list[float]:
        data = await self._c.post("/api/v1/embeddings", headers=internal_headers(),
                                  json={"texts": [text], "input_type": "query"})
        vectors = data.get("embeddings") or []
        if len(vectors) != 1 or not vectors[0]:
            raise AppError(502, "embedding_failed", "Embedding service returned no vector")
        return vectors[0]
