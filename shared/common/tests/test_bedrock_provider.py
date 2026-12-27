import asyncio
import json

import pytest

from app.providers.bedrock import BedrockProvider
from shared.common.errors import AppError


class FakeBedrock:
    def __init__(self, vector):
        self.vector = vector
        self.embedding_request = None

    def invoke_model(self, **kwargs):
        self.embedding_request = json.loads(kwargs["body"])
        class Body:
            def read(inner):
                return json.dumps({"embedding": self.vector}).encode()
        return {"body": Body()}

    def converse(self, **kwargs):
        return {
            "output": {"message": {"content": [{"text": "answer"}]}},
            "usage": {"inputTokens": 2, "outputTokens": 3},
        }

    def converse_stream(self, **kwargs):
        return {"stream": [
            {"contentBlockDelta": {"delta": {"text": "one"}}},
            {"contentBlockDelta": {"delta": {"text": " two"}}},
        ]}


def test_bedrock_embedding_requests_configured_dimension_and_reports_it():
    client = FakeBedrock([1.0, 2.0, 3.0])
    provider = BedrockProvider("ap-south-2", "chat-model", "embed-model",
                               embedding_dimensions=3, client=client)
    result = asyncio.run(provider.embed(["text"]))
    assert client.embedding_request == {"inputText": "text", "dimensions": 3}
    assert result.dimensions == 3
    assert provider.info()["embedding_dimensions"] == 3


def test_bedrock_embedding_rejects_dimension_mismatch():
    provider = BedrockProvider("ap-south-2", "chat-model", "embed-model",
                               embedding_dimensions=3, client=FakeBedrock([1.0, 2.0]))
    with pytest.raises(AppError) as exc:
        asyncio.run(provider.embed(["text"]))
    assert exc.value.code == "dimension_mismatch"


def test_bedrock_generation_and_streaming_contract():
    provider = BedrockProvider("ap-south-2", "chat-model", "embed-model",
                               embedding_dimensions=2, client=FakeBedrock([1.0, 2.0]))
    from app.schemas import GenerateRequest
    req = GenerateRequest(messages=[{"role": "user", "content": "hello"}])
    result = asyncio.run(provider.generate(req))
    assert result.content == "answer"
    async def collect():
        return [chunk async for chunk in provider.stream(req)]
    assert asyncio.run(collect()) == ["one", " two"]



def test_titan_v2_rejects_unsupported_configured_dimension():
    with pytest.raises(ValueError, match="supports dimensions"):
        BedrockProvider("ap-south-2", "chat-model", "amazon.titan-embed-text-v2:0",
                        embedding_dimensions=768, client=FakeBedrock([1.0]))
