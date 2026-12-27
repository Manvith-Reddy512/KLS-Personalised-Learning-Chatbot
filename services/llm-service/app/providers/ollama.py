import json
import logging
import re
from typing import AsyncIterator, Optional

import httpx

from app.config import LLMExtraSettings
from app.providers.base import LLMProvider
from app.schemas import EmbedResponse, GenerateRequest, GenerateResponse, Usage
from shared.common.errors import AppError

logger = logging.getLogger("llm.ollama")

_THINK_RE = re.compile(r"<think>.*?(</think>\s*|$)", re.DOTALL)  # also drops an unclosed block

# nomic-embed-text was trained with task prefixes; using them noticeably improves retrieval.
_NOMIC_PREFIX = {"document": "search_document: ", "query": "search_query: "}


def _partial_suffix(buf: str, tag: str) -> int:
    """Length of the longest proper prefix of `tag` that `buf` ends with (0 if none)."""
    for k in range(min(len(tag) - 1, len(buf)), 0, -1):
        if buf.endswith(tag[:k]):
            return k
    return 0


class ThinkFilter:
    """Removes <think>...</think> from a token stream; tags may be split across chunks."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self.buf = ""
        self.inside = False
        self.lead = False  # strip whitespace right after a closed think block

    def _emit(self, text: str) -> str:
        if self.lead:
            text = text.lstrip()
            if text:
                self.lead = False
        return text

    def feed(self, text: str) -> str:
        self.buf += text
        out = ""
        while True:
            if self.inside:
                i = self.buf.find(self.CLOSE)
                if i == -1:
                    keep = _partial_suffix(self.buf, self.CLOSE)
                    self.buf = self.buf[len(self.buf) - keep:] if keep else ""
                    return out
                self.buf = self.buf[i + len(self.CLOSE):]
                self.inside, self.lead = False, True
            else:
                i = self.buf.find(self.OPEN)
                if i == -1:
                    keep = _partial_suffix(self.buf, self.OPEN)
                    cut = len(self.buf) - keep
                    out += self._emit(self.buf[:cut])
                    self.buf = self.buf[cut:]
                    return out
                out += self._emit(self.buf[:i])
                self.buf = self.buf[i + len(self.OPEN):]
                self.inside = True

    def flush(self) -> str:
        out = "" if self.inside else self._emit(self.buf)
        self.buf = ""
        return out


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(
        self,
        base_url: str,
        model: str,
        embed_model: str,
        think: bool,
        timeout: float,
        extras: LLMExtraSettings,
        transport: Optional[httpx.AsyncBaseTransport] = None,  # injectable for tests
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.embed_model = embed_model
        self.think = think
        self.extras = extras
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout, connect=extras.ollama_connect_timeout),
            transport=transport,
        )

    # ---------- helpers ----------
    def _payload(self, req: GenerateRequest, stream: bool) -> dict:
        options: dict = {"temperature": req.temperature, "num_ctx": self.extras.ollama_num_ctx}
        if req.max_tokens:
            options["num_predict"] = req.max_tokens
        return {
            "model": self.model,
            "messages": [m.model_dump() for m in req.messages],
            "stream": stream,
            "think": self.think,
            "keep_alive": self.extras.ollama_keep_alive,
            "options": options,
        }

    def _fail(self, exc: Exception, model: Optional[str] = None) -> AppError:
        model = model or self.model
        if isinstance(exc, httpx.TimeoutException):
            return AppError(504, "llm_timeout", "Ollama timed out (the model may still be loading, retry shortly)")
        if isinstance(exc, httpx.HTTPStatusError):
            if exc.response.status_code == 404:
                return AppError(502, "model_not_found", f"Model '{model}' not found in Ollama. Run: ollama pull {model}")
            return AppError(502, "llm_error", f"Ollama returned HTTP {exc.response.status_code}")
        return AppError(503, "llm_unavailable", f"Cannot reach Ollama at {self.base_url}")

    # ---------- generation ----------
    async def generate(self, req: GenerateRequest) -> GenerateResponse:
        try:
            r = await self._client.post("/api/chat", json=self._payload(req, False))
            r.raise_for_status()
        except httpx.HTTPError as exc:
            raise self._fail(exc)
        data = r.json()
        if "error" in data:
            raise AppError(502, "llm_error", str(data["error"]))
        usage = Usage(prompt_tokens=data.get("prompt_eval_count", 0), completion_tokens=data.get("eval_count", 0))
        if usage.prompt_tokens >= self.extras.ollama_num_ctx:
            logger.warning("Prompt used %s tokens >= num_ctx=%s: context was likely truncated. "
                           "Raise OLLAMA_NUM_CTX or send less context.", usage.prompt_tokens, self.extras.ollama_num_ctx)
        text = _THINK_RE.sub("", data["message"]["content"]).strip()
        return GenerateResponse(content=text, provider=self.name, model=self.model, usage=usage)

    async def stream(self, req: GenerateRequest) -> AsyncIterator[str]:
        flt = ThinkFilter()
        try:
            async with self._client.stream("POST", "/api/chat", json=self._payload(req, True)) as r:
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if not line:
                        continue
                    chunk = json.loads(line)
                    if "error" in chunk:
                        raise AppError(502, "llm_error", str(chunk["error"]))
                    piece = chunk.get("message", {}).get("content", "")
                    if piece and (out := flt.feed(piece)):
                        yield out
                    if chunk.get("done"):
                        break
        except httpx.HTTPError as exc:
            raise self._fail(exc)
        if tail := flt.flush():
            yield tail

    # ---------- embeddings ----------
    async def embed(self, texts: list[str], input_type: Optional[str] = None) -> EmbedResponse:
        prefix = _NOMIC_PREFIX.get(input_type or "", "") if self.embed_model.startswith("nomic-embed") else ""
        inputs = [prefix + t for t in texts]
        step = max(1, self.extras.ollama_embed_batch_size)
        vectors: list[list[float]] = []
        try:
            for i in range(0, len(inputs), step):
                r = await self._client.post(
                    "/api/embed",
                    json={
                        "model": self.embed_model,
                        "input": inputs[i : i + step],
                        "truncate": True,
                        "keep_alive": self.extras.ollama_keep_alive,
                    },
                )
                r.raise_for_status()
                vectors.extend(r.json()["embeddings"])
        except httpx.HTTPError as exc:
            raise self._fail(exc, self.embed_model)
        if len(vectors) != len(texts) or not vectors[0]:
            raise AppError(502, "llm_error", "Ollama returned an unexpected number of embeddings")
        return EmbedResponse(embeddings=vectors, provider=self.name, model=self.embed_model, dimensions=len(vectors[0]))

    # ---------- health ----------
    @staticmethod
    def _tag(name: str) -> str:
        return name if ":" in name else f"{name}:latest"

    async def details(self) -> dict:
        info = {"provider": self.name, "base_url": self.base_url, "reachable": False, "models": {}, "healthy": False}
        try:
            r = await self._client.get("/api/tags", timeout=3.0)
            r.raise_for_status()
            installed = {m.get("name") for m in r.json().get("models", [])}
        except (httpx.HTTPError, ValueError):
            return info
        info["reachable"] = True
        info["models"] = {n: self._tag(n) in installed for n in dict.fromkeys([self.model, self.embed_model])}
        info["healthy"] = all(info["models"].values())
        if not info["healthy"]:
            info["hint"] = "Missing model(s): run `ollama pull <name>`"
        return info

    async def health(self) -> bool:
        return (await self.details())["healthy"]

    def info(self) -> dict:
        return {"provider": self.name, "model": self.model, "embed_model": self.embed_model,
                "think": self.think, "num_ctx": self.extras.ollama_num_ctx}

    async def aclose(self) -> None:
        await self._client.aclose()
