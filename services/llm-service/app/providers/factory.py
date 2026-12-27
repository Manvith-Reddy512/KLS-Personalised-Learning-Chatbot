from typing import Optional

from app.config import get_extra_settings
from app.providers.base import LLMProvider
from shared.common.config import get_settings

_provider: Optional[LLMProvider] = None


def _build() -> LLMProvider:
    s = get_settings()
    if s.llm_provider == "ollama":
        from app.providers.ollama import OllamaProvider

        return OllamaProvider(
            s.ollama_base_url, s.ollama_model, s.ollama_embed_model, s.ollama_think,
            get_extra_settings().ollama_request_timeout or s.llm_timeout_seconds, get_extra_settings(),
        )
    if s.llm_provider == "bedrock":
        from app.providers.bedrock import BedrockProvider

        return BedrockProvider(s.bedrock_region, s.bedrock_model_id, s.bedrock_embed_model_id, s.bedrock_embedding_dimensions)
    raise RuntimeError(f"Unknown LLM_PROVIDER '{s.llm_provider}' (use 'ollama' or 'bedrock')")


def get_provider() -> LLMProvider:
    """Singleton; also used as a FastAPI dependency (overridable in tests)."""
    global _provider
    if _provider is None:
        _provider = _build()
    return _provider


async def close_provider() -> None:
    global _provider
    if _provider is not None:
        await _provider.aclose()
        _provider = None
