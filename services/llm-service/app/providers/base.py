"""The ONLY contract the RAG pipeline depends on. Add a provider = implement this class."""
from abc import ABC, abstractmethod
from typing import AsyncIterator, Optional

from app.schemas import EmbedResponse, GenerateRequest, GenerateResponse


class LLMProvider(ABC):
    name: str

    @abstractmethod
    async def generate(self, req: GenerateRequest) -> GenerateResponse: ...

    @abstractmethod
    def stream(self, req: GenerateRequest) -> AsyncIterator[str]:
        """Yield text chunks as they are produced."""

    @abstractmethod
    async def embed(self, texts: list[str], input_type: Optional[str] = None) -> EmbedResponse: ...

    @abstractmethod
    async def health(self) -> bool:
        """True when the provider can serve requests (used for /ready)."""

    # ---- optional hooks with sensible defaults ----
    def info(self) -> dict:
        return {"provider": self.name}

    async def details(self) -> dict:
        return {"provider": self.name, "healthy": await self.health()}

    async def aclose(self) -> None:
        """Release network resources on shutdown."""
