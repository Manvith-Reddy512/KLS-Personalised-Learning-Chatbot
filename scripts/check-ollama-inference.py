"""Run via kubectl exec -i deployment/llm-service -- python - (stdlib only)."""
import json
import math
import os
import time
import urllib.request


def post(path, payload):
    request = urllib.request.Request(
        os.environ["OLLAMA_BASE_URL"].rstrip("/") + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(
        request, timeout=float(os.environ.get("OLLAMA_REQUEST_TIMEOUT", "300"))
    ) as response:
        return json.load(response)


started = time.monotonic()
generation = post("/api/chat", {
    "model": os.environ["OLLAMA_MODEL"],
    "messages": [{"role": "user", "content": "Reply with the word ready."}],
    "stream": False,
    "think": False,
    "options": {"num_predict": 16, "num_ctx": int(os.environ.get("OLLAMA_NUM_CTX", "4096"))},
})
if not generation.get("done") or not generation.get("message", {}).get("content", "").strip():
    raise RuntimeError("Generation did not produce a completed nonempty response")
print(f"Generation passed in {time.monotonic() - started:.2f}s", flush=True)
started = time.monotonic()
embedding = post("/api/embed", {
    "model": os.environ["OLLAMA_EMBED_MODEL"],
    "input": ["search_query: learning materials"],
})
vectors = embedding.get("embeddings", [])
dimensions = int(os.environ["EMBEDDING_DIMENSIONS"])
if (len(vectors) != 1 or len(vectors[0]) != dimensions
        or not all(isinstance(value, (float, int)) and math.isfinite(value) for value in vectors[0])
        or not any(vectors[0])):
    raise RuntimeError("Embedding response has invalid dimensions or values")
print(f"Embedding passed: {dimensions} dimensions in {time.monotonic() - started:.2f}s", flush=True)
