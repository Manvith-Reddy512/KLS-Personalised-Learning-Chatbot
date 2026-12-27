"""Offline tests: Ollama and Bedrock are replaced by fakes. Run: pytest services/llm-service/tests"""
import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import LLMExtraSettings
from app.main import app
from app.providers import factory
from app.providers.bedrock import BedrockProvider
from app.providers.ollama import OllamaProvider, ThinkFilter
from app.schemas import GenerateRequest

MSG = {"messages": [{"role": "user", "content": "hi"}]}


def make_ollama(handler, **kw) -> OllamaProvider:
    return OllamaProvider("http://ollama:11434", "qwen3:8b", "nomic-embed-text", False, 30,
                          LLMExtraSettings(**kw), transport=httpx.MockTransport(handler))


def ndjson(*chunks) -> bytes:
    return ("\n".join(json.dumps(c) for c in chunks) + "\n").encode()


@pytest.fixture
def client():
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()
    factory._provider = None


def use(provider):
    app.dependency_overrides[factory.get_provider] = lambda: provider


# ---------- ThinkFilter ----------
def test_think_filter_split_tags():
    f = ThinkFilter()
    parts = ["<th", "ink>reason", "ing</thi", "nk>\n\nHel", "lo ", "wor<", "ld"]
    out = "".join(f.feed(p) for p in parts) + f.flush()
    assert out == "Hello wor<ld"


def test_think_filter_passthrough_and_unclosed():
    f = ThinkFilter()
    assert f.feed("plain text") + f.flush() == "plain text"
    f = ThinkFilter()
    assert f.feed("<think>never closed") + f.flush() == ""


# ---------- Ollama: generate ----------
def test_generate_ok_and_think_stripped():
    seen = {}

    def handler(req: httpx.Request):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"message": {"content": "<think>hmm</think>\n\nAnswer"},
                                         "prompt_eval_count": 7, "eval_count": 3})

    r = asyncio.run(make_ollama(handler).generate(GenerateRequest(**MSG)))
    assert r.content == "Answer" and r.usage.prompt_tokens == 7 and r.usage.completion_tokens == 3
    assert seen["think"] is False and seen["options"]["num_ctx"] == 4096 and seen["stream"] is False


def test_generate_errors(client):
    for handler, status, code in [
        (lambda r: httpx.Response(404, json={"error": "model not found"}), 502, "model_not_found"),
        (lambda r: httpx.Response(500, json={}), 502, "llm_error"),
        (lambda r: (_ for _ in ()).throw(httpx.ConnectError("boom")), 503, "llm_unavailable"),
        (lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow")), 504, "llm_timeout"),
    ]:
        use(make_ollama(handler))
        resp = client.post("/v1/generate", json=MSG)
        assert resp.status_code == status and resp.json()["error"]["code"] == code


def test_generate_validation(client):
    use(make_ollama(lambda r: httpx.Response(200, json={})))
    assert client.post("/v1/generate", json={"messages": []}).status_code == 422
    assert client.post("/v1/generate", json={**MSG, "temperature": 9}).status_code == 422


# ---------- Ollama: streaming ----------
def test_stream_sse(client):
    body = ndjson({"message": {"content": "<think>x</think>"}}, {"message": {"content": "Hel"}},
                  {"message": {"content": "lo"}}, {"message": {"content": ""}, "done": True})
    use(make_ollama(lambda r: httpx.Response(200, content=body)))
    resp = client.post("/v1/generate/stream", json=MSG)
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/event-stream")
    events = [l[6:] for l in resp.text.splitlines() if l.startswith("data: ")]
    assert events[-1] == "[DONE]"
    assert "".join(json.loads(e)["token"] for e in events[:-1]) == "Hello"


def test_stream_preflight_error_is_http_error(client):
    use(make_ollama(lambda r: httpx.Response(404, json={"error": "nope"})))
    resp = client.post("/v1/generate/stream", json=MSG)
    assert resp.status_code == 502 and resp.json()["error"]["code"] == "model_not_found"


def test_stream_midstream_error_is_inband(client):
    body = ndjson({"message": {"content": "Hi"}}, {"error": "out of memory"})
    use(make_ollama(lambda r: httpx.Response(200, content=body)))
    text = client.post("/v1/generate/stream", json=MSG).text
    assert '"token": "Hi"' in text and "llm_error" in text and text.strip().endswith("[DONE]")


# ---------- Ollama: embeddings ----------
def test_embed_prefix_batching_dimensions(client):
    calls = []

    def handler(req: httpx.Request):
        b = json.loads(req.content)
        calls.append(b)
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2, 0.3] for _ in b["input"]]})

    use(make_ollama(handler, ollama_embed_batch_size=2))
    resp = client.post("/v1/embed", json={"texts": ["a", "b", "c"], "input_type": "query"})
    j = resp.json()
    assert resp.status_code == 200 and len(j["embeddings"]) == 3 and j["dimensions"] == 3
    assert [len(c["input"]) for c in calls] == [2, 1]
    assert calls[0]["input"][0] == "search_query: a"
    assert client.post("/v1/embed", json={"texts": [""]}).status_code == 422


# ---------- health ----------
def test_health_details_and_ready(client):
    tags = {"models": [{"name": "qwen3:8b"}, {"name": "nomic-embed-text:latest"}]}
    p = make_ollama(lambda r: httpx.Response(200, json=tags))
    d = asyncio.run(p.details())
    assert d["healthy"] and d["models"] == {"qwen3:8b": True, "nomic-embed-text": True}

    p = make_ollama(lambda r: httpx.Response(200, json={"models": [{"name": "qwen3:8b"}]}))
    d = asyncio.run(p.details())
    assert not d["healthy"] and d["models"]["nomic-embed-text"] is False and "hint" in d

    def down(r):
        raise httpx.ConnectError("x")

    d = asyncio.run(make_ollama(down).details())
    assert d["reachable"] is False and d["healthy"] is False

    use(make_ollama(down))
    assert client.get("/v1/status").status_code == 200
    assert client.get("/health").status_code == 200


# ---------- Bedrock (fake boto3 client) ----------
class FakeBedrock:
    def converse(self, **kw):
        assert kw["system"] == [{"text": "be brief"}] and kw["messages"][0]["role"] == "user"
        return {"output": {"message": {"content": [{"text": "ok"}]}}, "usage": {"inputTokens": 4, "outputTokens": 2}}

    def converse_stream(self, **kw):
        return {"stream": [{"contentBlockDelta": {"delta": {"text": t}}} for t in ("a", "b")] + [{"messageStop": {}}]}

    def invoke_model(self, **kw):
        self.last_embedding_request = {
            "modelId": kw["modelId"],
            **json.loads(kw["body"]),
        }
        class Body:
            def read(self_):
                return json.dumps({"embedding": [1.0, 2.0]}).encode()
        return {"body": Body()}


def test_bedrock_provider_matches_interface(client):
    provider = BedrockProvider("us-east-1", "m", "e", embedding_dimensions=2, client=FakeBedrock())
    use(provider)
    req = {"messages": [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]}
    r = client.post("/v1/generate", json=req).json()
    assert r["content"] == "ok" and r["provider"] == "bedrock" and r["usage"]["prompt_tokens"] == 4
    text = client.post("/v1/generate/stream", json=req).text
    assert '"token": "a"' in text and '"token": "b"' in text and "[DONE]" in text
    embedded = client.post("/v1/embed", json={"texts": ["x"]}).json()
    assert embedded["dimensions"] == 2
    assert provider._client.last_embedding_request == {
        "modelId": "e", "inputText": "x", "dimensions": 2
    }



def test_bedrock_rejects_embedding_dimension_mismatch():
    class WrongDimensionBedrock(FakeBedrock):
        def invoke_model(self, **kw):
            class Body:
                def read(self_):
                    return json.dumps({"embedding": [1.0, 2.0, 3.0]}).encode()
            return {"body": Body()}

    provider = BedrockProvider("us-east-1", "m", "e", embedding_dimensions=2,
                               client=WrongDimensionBedrock())
    with pytest.raises(Exception) as exc:
        asyncio.run(provider.embed(["text"]))
    assert getattr(exc.value, "code", None) == "dimension_mismatch"
