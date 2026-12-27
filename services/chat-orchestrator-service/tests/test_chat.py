"""Offline tests. Run from the project root:  pytest services/chat-orchestrator-service/tests"""
import asyncio
import json

import pytest

from app.config import ChatSettings
from app.rag import NO_ANSWER, _clean_rewrite, extract_citations, make_title
from shared.common.errors import AppError
from tests.conftest import A, B, HIT1
from tests.fakes import FakeCollection, FakeMongoClient

MSG, CONV, STREAM = "/api/v1/chat/messages", "/api/v1/conversations", "/api/v1/chat/stream"


def err(r):
    return r.json()["error"]


# ---------------- core RAG flow ----------------
def test_first_question_end_to_end(env):
    r = env.ask("According to my uploaded notes, what produces ATP?", document_ids=["d1"])
    j = r.json()
    assert r.status_code == 200, r.text
    assert j["message"]["content"].startswith("Mitochondria produce ATP [1]") and j["model"] == "qwen3:8b"
    assert j["message"]["grounded"] is True and j["query_used"] == "According to my uploaded notes, what produces ATP?"
    assert [s["id"] for s in j["message"]["sources"]] == [1, 2] and j["message"]["sources"][0]["page"] == 2
    assert j["message"]["citations"] == [1, 2]                      # [9] was invented -> dropped
    assert j["usage"] == {"prompt_tokens": 100, "completion_tokens": 20}
    # retrieval: owner comes from the token; defaults from settings
    assert env.retrieval.calls == [{"query": "According to my uploaded notes, what produces ATP?", "owner_id": "user-a", "top_k": 6,
                                    "min_score": 0.4, "document_ids": ["d1"]}]
    # context builder got the chunks, the user's preferences and an explicit budget; no history yet
    ctx = env.context.calls[0]
    assert ctx["question"] == "According to my uploaded notes, what produces ATP?" and ctx["history"] == [] and len(ctx["chunks"]) == 2
    assert ctx["preferences"] is None and "beginner" in ctx["personalization_instructions"] and ctx["max_prompt_tokens"] == 2800
    # the LLM receives exactly the built messages, with the configured limits; no rewrite call for a first question
    assert len(env.llm.calls) == 1 and env.llm.calls[0]["messages"][0]["content"] == "SYSTEM"
    assert env.llm.calls[0]["max_tokens"] == 700 and env.llm.calls[0]["temperature"] == 0.2


def test_exchange_is_stored_with_sources_and_ordering(env):
    j = env.ask("According to my uploaded notes, what produces ATP?", document_ids=["d1"]).json()
    assert len(env.convs.docs) == 1 and env.convs.docs[0]["title"] == "According to my uploaded notes, what produces ATP?"
    assert env.convs.docs[0]["message_count"] == 2 and env.convs.docs[0]["owner_id"] == "user-a"
    user_msg, bot_msg = sorted(env.msgs.docs, key=lambda m: m["seq"])
    assert (user_msg["seq"], user_msg["role"], user_msg["content"]) == (0, "user", "According to my uploaded notes, what produces ATP?")
    assert (bot_msg["seq"], bot_msg["role"], bot_msg["citations"], bot_msg["grounded"]) == (1, "assistant", [1, 2], True)
    assert len(bot_msg["sources"]) == 2 and bot_msg["_id"] == j["message"]["id"] and user_msg["_id"] == j["user_message_id"]


@pytest.mark.parametrize('question', ['what about the second one?', 'How long does its document review take?'])
def test_follow_up_uses_history_and_rewritten_query(env, question):
    first = env.ask("Explain Newton's laws from my uploaded notes", document_ids=["d1"]).json()
    env.llm.calls.clear()
    r = env.ask(question, conversation_id=first["conversation_id"])
    j = r.json()
    assert r.status_code == 200 and j["conversation_id"] == first["conversation_id"]
    assert j["query_used"] == "what are the three laws of motion"
    assert env.retrieval.calls[-1]["query"] == "what are the three laws of motion"
    ctx = env.context.calls[-1]
    assert ctx["question"] == question                                          # the model still sees the real question
    assert [m["role"] for m in ctx["history"]] == ["user", "assistant"] and ctx["history"][0]["content"] == "Explain Newton's laws from my uploaded notes"
    assert set(ctx["history"][0]) == {"role", "content"}                          # no ids/sources leak into the prompt
    assert len(env.llm.calls) == 2                                                # rewrite + answer
    assert env.convs.docs[0]["message_count"] == 4 and len(env.msgs.docs) == 4
    assert sorted(m["seq"] for m in env.msgs.docs) == [0, 1, 2, 3]


def test_history_window_is_limited(env):
    env.cfg.history_messages = 2
    cid = env.ask("According to my notes, explain q1", document_ids=["d1"]).json()["conversation_id"]
    for i in range(2, 5):
        env.ask(f"According to my notes, explain q{i}", conversation_id=cid)
    assert len(env.context.calls[-1]["history"]) == 2
    assert env.context.calls[-1]["history"][-1]["role"] == "assistant"


def test_rewrite_failure_or_garbage_falls_back_to_original_question(env):
    cid = env.ask("Explain the first topic from my uploaded notes", document_ids=["d1"]).json()["conversation_id"]
    env.llm.rewrite_fail = True
    assert env.ask("what about page 2?", conversation_id=cid).json()["query_used"] == "what about page 2?"
    env.llm.rewrite_fail, env.llm.rewrite_result = False, "x" * 400
    assert env.ask("what about page 3?", conversation_id=cid).json()["query_used"] == "what about page 3?"
    env.cfg.rewrite_follow_ups = False
    n = len(env.llm.calls)
    env.ask("what about page 4?", conversation_id=cid)
    assert len(env.llm.calls) == n + 1                                            # answer only, no rewrite call


def test_unit_helpers():
    sources = [{"id": 1}, {"id": 2}, {"id": 3}]
    assert extract_citations("A [3] B [1][3] C [7] [0] [x]", sources) == [1, 3]
    assert extract_citations("no markers", sources) == []
    assert make_title("  hello   world ") == "hello world" and make_title("w" * 100).endswith("…") and len(make_title("w" * 100)) == 60
    assert _clean_rewrite('  "Query: laws of motion"  ', "orig") == "laws of motion" and _clean_rewrite("", "orig") == "orig"


def test_request_options_are_passed_through(env):
    env.ask("According to my PDF, q", document_ids=["d1", "d2"], top_k=3)
    assert env.retrieval.calls[0]["document_ids"] == ["d1", "d2"] and env.retrieval.calls[0]["top_k"] == 3


def test_general_question_uses_direct_llm_without_rag(env):
    response = env.ask("Explain recursion with a simple example")
    payload = response.json()
    assert response.status_code == 200
    assert payload["message"]["response_mode"] == "direct"
    assert payload["message"]["grounded"] is False
    assert payload["message"]["sources"] == [] and payload["message"]["citations"] == []
    assert env.retrieval.calls == [] and env.context.calls == []
    assert len(env.llm.calls) == 1
    assert "educational study assistant" in env.llm.calls[0]["messages"][0]["content"]
    assert "beginner" in env.llm.calls[0]["messages"][0]["content"]
    assert env.llm.calls[0]["messages"][-1]["content"] == "Explain recursion with a simple example"


def test_document_specific_question_uses_rag(env):
    payload = env.ask("Summarize chapter 2 from my uploaded PDF", document_ids=["d1"]).json()
    assert payload["message"]["response_mode"] == "rag"
    assert len(env.retrieval.calls) == 1 and len(env.context.calls) == 1


def test_ordinary_question_about_document_technology_stays_direct(env):
    payload = env.ask("What is a document database?").json()
    assert payload["message"]["response_mode"] == "direct"
    assert env.retrieval.calls == []



# ---------------- grounding ----------------
def test_no_relevant_passages_means_no_llm_call_and_a_clear_answer(env):
    env.retrieval.hits = []
    j = env.ask("According to my uploaded document, what is the capital of Mars?", document_ids=["d1"]).json()
    assert j["message"]["content"] == NO_ANSWER and j["message"]["grounded"] is False
    assert j["message"]["sources"] == [] and j["message"]["citations"] == [] and j["model"] is None
    assert env.llm.calls == []
    assert env.convs.docs[0]["message_count"] == 2                                # still stored in the history


# ---------------- authentication & isolation ----------------
def test_authentication_required(env):
    assert env.client.post(MSG, json={"message": "hi"}).status_code == 401
    r = env.client.post(MSG, headers={"Authorization": "Bearer nope"}, json={"message": "hi"})
    assert r.status_code == 401 and err(r)["code"] == "invalid_token"
    for path in (CONV, f"{CONV}/x"):
        assert env.client.get(path).status_code == 401
    assert env.client.post(STREAM, json={"message": "hi"}).status_code == 401


def test_owner_id_cannot_be_chosen_by_the_client(env):
    env.ask("According to my PDF, q", document_ids=["d1"], owner_id="user-b", user_id="user-b")
    assert env.retrieval.calls[0]["owner_id"] == "user-a" and env.convs.docs[0]["owner_id"] == "user-a"
    env.ask("According to my PDF, q", headers=B, document_ids=["d1"])
    assert env.retrieval.calls[1]["owner_id"] == "user-b"


def test_conversations_are_isolated_between_users(env):
    cid = env.ask("Explain this from my uploaded notes: secret question", document_ids=["d1"]).json()["conversation_id"]
    assert env.client.get(f"{CONV}/{cid}", headers=B).status_code == 404
    assert env.client.delete(f"{CONV}/{cid}", headers=B).status_code == 404
    r = env.ask("hijack", headers=B, conversation_id=cid)
    assert r.status_code == 404 and err(r)["code"] == "conversation_not_found"
    assert env.client.get(CONV, headers=B).json()["total"] == 0
    assert len(env.msgs.docs) == 2 and env.retrieval.calls[-1]["owner_id"] == "user-a"   # nothing leaked or written


def test_conversation_scope_is_persisted_and_cannot_be_overridden(env):
    first = env.ask("Summarize my uploaded PDF", document_ids=["d1"]).json()
    cid = first["conversation_id"]
    assert env.convs.docs[0]["selected_document_ids"] == ["d1"]
    detail = env.client.get(f"{CONV}/{cid}", headers=A).json()
    assert detail["conversation"]["selected_document_ids"] == ["d1"]

    before = len(env.retrieval.calls)
    rejected = env.ask("Summarize this other file", conversation_id=cid, document_ids=["d2"])
    assert rejected.status_code == 409 and err(rejected)["code"] == "conversation_scope_mismatch"
    assert len(env.retrieval.calls) == before

    foreign_update = env.client.patch(f"{CONV}/{cid}/scope", headers=B, json={"selected_document_ids": ["d2"]})
    assert foreign_update.status_code == 404
    updated = env.client.patch(f"{CONV}/{cid}/scope", headers=A, json={"selected_document_ids": ["d2"]})
    assert updated.status_code == 200 and updated.json()["selected_document_ids"] == ["d2"]
    env.ask("Summarize my uploaded PDF", conversation_id=cid, document_ids=["d2"])
    assert env.retrieval.calls[-1]["document_ids"] == ["d2"]
    assert env.context.calls[-1]["history"] == []  # old-scope answer is not injected into the new prompt


def test_direct_follow_up_does_not_depend_on_document_service(env):
    cid = env.ask("Explain the first topic from my uploaded notes", document_ids=["d1"]).json()["conversation_id"]
    env.documents.fail = AppError(503, "document_service_unavailable", "down")
    response = env.ask("Explain recursion generally", conversation_id=cid)
    assert response.status_code == 200 and response.json()["message"]["response_mode"] == "direct"
    assert len(env.retrieval.calls) == 1  # no additional retrieval call was made


def test_empty_scope_is_saved_as_no_document_access(env):
    response = env.ask("Explain this from my uploaded notes")
    assert response.status_code == 200
    cid = response.json()["conversation_id"]
    assert env.convs.docs[0]["selected_document_ids"] == []
    assert env.retrieval.calls[-1]["document_ids"] == []


def test_personalization_engine_uses_explicit_learner_preferences(env):
    from app.personalization import PersonalizationEngine
    engine = PersonalizationEngine()
    instructions = engine.build_instructions({
        "difficulty_level": "advanced", "explanation_style": "analogy_based",
        "answer_length": "short", "learning_styles": ["visual", "kinesthetic"],
        "preferred_language": "kn", "subjects_of_interest": ["AI", "Networks"],
        "learning_goals": ["Prepare for exams"], "daily_study_minutes": 45,
    })
    for expected in ("precise terminology", "analogy", "short", "tables", "exercise", "Kannada", "AI", "Prepare for exams", "45 minutes"):
        assert expected.lower() in instructions.lower()


# ---------------- validation ----------------
@pytest.mark.parametrize("body", [{}, {"message": ""}, {"message": "x" * 2001}, {"message": "q", "top_k": 0},
                                  {"message": "q", "top_k": 13}, {"message": "q", "document_ids": [""]},
                                  {"message": "q", "document_ids": ["d"] * 21}])
def test_validation(env, body):
    r = env.client.post(MSG, headers=A, json=body)
    assert r.status_code == 422 and err(r)["code"] == "validation_error"
    assert env.retrieval.calls == []


# ---------------- failures leave nothing half-written ----------------
@pytest.mark.parametrize("which,exc,status,code", [
    ("retrieval", AppError(503, "vector_store_unavailable", "Cannot reach Qdrant"), 503, "vector_store_unavailable"),
    ("retrieval", AppError(502, "upstream_unavailable", "retrieval-service unreachable"), 502, "upstream_unavailable"),
    ("llm", AppError(503, "llm_unavailable", "Cannot reach Ollama"), 503, "llm_unavailable"),
    ("llm", AppError(504, "llm_timeout", "Ollama timed out"), 504, "llm_timeout"),
])
def test_upstream_failures_are_reported_and_nothing_is_stored(env, which, exc, status, code):
    setattr(env.retrieval if which == "retrieval" else env.llm, "fail", exc)
    r = env.ask("According to my uploaded PDF, q", document_ids=["d1"])
    assert r.status_code == status and err(r)["code"] == code
    assert env.convs.docs == [] and env.msgs.docs == []


def test_empty_model_answer_is_an_error(env):
    env.llm.answer = "   "
    r = env.ask("What does my uploaded PDF say about q?", document_ids=["d1"])
    assert r.status_code == 502 and err(r)["code"] == "empty_answer" and env.msgs.docs == []


def test_database_outage_returns_503(env):
    from pymongo.errors import ServerSelectionTimeoutError

    async def boom(*a, **k):
        raise ServerSelectionTimeoutError("down")

    env.repo.get_conversation = boom
    r = env.ask("q", conversation_id="whatever")
    assert r.status_code == 503 and err(r)["code"] == "database_unavailable"


# ---------------- conversations API ----------------
def test_list_get_and_delete_conversations(env):
    c1 = env.ask("Summarize my uploaded notes for first conversation", document_ids=["d1"]).json()["conversation_id"]
    c2 = env.ask("Summarize my uploaded notes for second conversation", document_ids=["d2"]).json()["conversation_id"]
    env.ask("what about page 2?", conversation_id=c1)                                       # c1 becomes the most recently active
    listing = env.client.get(CONV, headers=A).json()
    assert listing["total"] == 2 and [c["id"] for c in listing["items"]] == [c1, c2]
    assert listing["items"][0]["message_count"] == 4 and listing["items"][0]["title"].startswith("Summarize my uploaded notes")
    assert len(env.client.get(f"{CONV}?limit=1&offset=1", headers=A).json()["items"]) == 1
    detail = env.client.get(f"{CONV}/{c1}", headers=A).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant", "user", "assistant"]
    bot = detail["messages"][1]
    assert bot["citations"] == [1, 2] and bot["sources"][0]["filename"] == "bio.pdf" and bot["grounded"] is True
    assert env.client.get(f"{CONV}/{c1}?limit=2&offset=2", headers=A).json()["messages"][0]["seq"] == 2
    assert env.client.delete(f"{CONV}/{c1}", headers=A).status_code == 204
    assert env.client.get(f"{CONV}/{c1}", headers=A).status_code == 404
    assert all(m["conversation_id"] != c1 for m in env.msgs.docs) and len(env.msgs.docs) == 2
    assert env.client.delete(f"{CONV}/{c1}", headers=A).status_code == 404


# ---------------- streaming ----------------
def parse(resp):
    return [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]


def test_stream_events_and_persistence(env):
    r = env.client.post(STREAM, headers=A, json={"message": "According to my uploaded notes, what produces ATP?", "document_ids": ["d1"]})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = parse(r)
    assert [e["type"] for e in events] == ["meta", "token", "token", "done"]
    assert events[0]["grounded"] is True and events[0]["response_mode"] == "rag" and [s["id"] for s in events[0]["sources"]] == [1, 2]
    assert "".join(e["text"] for e in events if e["type"] == "token") == "Mitochondria [1]"
    assert events[-1]["citations"] == [1] and events[-1]["conversation_id"] == events[0]["conversation_id"]
    stored = sorted(env.msgs.docs, key=lambda m: m["seq"])
    assert [m["content"] for m in stored] == ["According to my uploaded notes, what produces ATP?", "Mitochondria [1]"] and stored[1]["_id"] == events[-1]["message_id"]
    assert env.convs.docs[0]["_id"] == events[0]["conversation_id"]


def test_stream_direct_question_skips_rag(env):
    events = parse(env.client.post(STREAM, headers=A, json={"message": "Explain recursion simply"}))
    assert events[0]["response_mode"] == "direct" and events[0]["grounded"] is False
    assert [e["type"] for e in events] == ["meta", "token", "token", "done"]
    assert env.retrieval.calls == [] and env.context.calls == []
    assert env.llm.calls[0]["stream"] is True
    assert env.msgs.docs[-1]["response_mode"] == "direct"


def test_stream_not_grounded_skips_llm(env):
    env.retrieval.hits = []
    events = parse(env.client.post(STREAM, headers=A, json={"message": "According to my uploaded notes, unknown topic", "document_ids": ["d1"]}))
    assert [e["type"] for e in events] == ["meta", "token", "done"] and events[1]["text"] == NO_ANSWER
    assert events[0]["grounded"] is False and env.llm.calls == [] and len(env.msgs.docs) == 2


def test_stream_start_error_is_a_normal_http_error_and_midstream_error_is_inband(env):
    env.llm.stream_start_error = AppError(503, "llm_unavailable", "Cannot reach Ollama")
    r = env.client.post(STREAM, headers=A, json={"message": "According to my uploaded PDF, q", "document_ids": ["d1"]})
    assert r.status_code == 503 and err(r)["code"] == "llm_unavailable" and env.msgs.docs == []
    env.llm.stream_start_error, env.llm.stream_fail_after = None, 1
    r = env.client.post(STREAM, headers=A, json={"message": "According to my uploaded PDF, q", "document_ids": ["d1"]})
    events = parse(r)
    assert r.status_code == 200 and [e["type"] for e in events] == ["meta", "token", "error"]
    assert events[-1]["error"]["code"] == "llm_error" and env.msgs.docs == [] and env.convs.docs == []


def test_stream_follow_up_and_isolation(env):
    cid = env.ask("Explain the first topic from my uploaded notes", document_ids=["d1"]).json()["conversation_id"]
    assert env.client.post(STREAM, headers=B, json={"message": "x", "conversation_id": cid}).status_code == 404
    events = parse(env.client.post(STREAM, headers=A, json={"message": "what about page 2?", "conversation_id": cid}))
    assert events[0]["query_used"] == "what are the three laws of motion" and events[-1]["type"] == "done"
    assert env.convs.docs[0]["message_count"] == 4


# ---------------- repository ----------------
def test_repository_sequence_reservation_ordering_and_cascade():
    from app.repository import MongoChatRepository, utcnow
    convs, msgs = FakeCollection(), FakeCollection()
    repo = MongoChatRepository(convs, msgs, FakeMongoClient())

    async def go():
        await repo.create_conversation({"_id": "c", "owner_id": "u", "title": "t", "created_at": utcnow(), "updated_at": utcnow(), "message_count": 0})
        assert convs.indexes == ["owner_updated"] and msgs.indexes == ["conv_seq"]      # created lazily on first write
        for i in range(3):
            base = {"conversation_id": "c", "owner_id": "u", "created_at": utcnow()}
            await repo.add_exchange("c", "u", {**base, "_id": f"u{i}", "role": "user", "content": f"q{i}"},
                                    {**base, "_id": f"a{i}", "role": "assistant", "content": f"a{i}"})
        assert (await repo.get_conversation("c", "u"))["message_count"] == 6
        assert [m["seq"] for m in await repo.list_messages("c", "u", 100, 0)] == [0, 1, 2, 3, 4, 5]
        assert [m["content"] for m in await repo.recent_messages("c", "u", 3)] == ["a1", "q2", "a2"]   # oldest first
        assert await repo.recent_messages("c", "u", 0) == []
        assert await repo.get_conversation("c", "other") is None and await repo.recent_messages("c", "other", 5) == []
        assert await repo.delete_conversation("c", "other") is False and len(msgs.docs) == 6
        assert await repo.delete_conversation("c", "u") is True and msgs.docs == [] and convs.docs == []

    asyncio.run(go())


# ---------------- preserved endpoints, health ----------------
def test_existing_system_endpoints_are_preserved(env, monkeypatch):
    from app.routers import system

    async def fake_probe(name, url):
        return name, {"status": "up"}

    monkeypatch.setattr(system, "_probe", fake_probe)
    r = env.client.get("/api/v1/system/status")
    assert r.status_code == 200 and r.json()["status"] == "up" and set(r.json()["services"]) == set(system.SERVICES)

    class FakeServiceClient:
        async def post(self, path, **kw):
            assert path == "/v1/generate" and kw["json"]["messages"][1]["content"] == "ping"
            return {"content": "pong"}

    monkeypatch.setattr(system, "llm", FakeServiceClient())
    assert env.client.post("/api/v1/dev/llm-test", json={"message": "ping"}).json() == {"content": "pong"}


def test_health_ready_metrics_docs(env):
    assert env.client.get("/health").json()["status"] == "ok"
    ready = env.client.get("/ready").json()
    assert set(ready["checks"]) == {"mongo", "llm_service", "retrieval_service", "context_builder_service"}
    env.mongo.ok = False
    assert env.client.get("/ready").json()["checks"]["mongo"] is False
    assert env.client.get("/metrics").status_code == 200
    spec = env.client.get("/openapi.json").json()
    assert {"/api/v1/chat/messages", "/api/v1/chat/stream", "/api/v1/conversations"} <= set(spec["paths"])


def test_mongo_exchange_transaction_rolls_back_counter_when_message_insert_fails():
    from app.repository import MongoChatRepository, utcnow
    from tests.fakes import FakeCollection, FakeMongoClient

    conversations, messages, client = FakeCollection(), FakeCollection(), FakeMongoClient()
    repo = MongoChatRepository(conversations, messages, client)
    now = utcnow()

    async def run():
        await repo.create_conversation({"_id": "tx-conv", "owner_id": "user-a", "title": "t",
                                        "created_at": now, "updated_at": now, "message_count": 0})
        messages.insert_many_error = RuntimeError("simulated message write failure")
        with pytest.raises(RuntimeError, match="simulated message write failure"):
            await repo.add_exchange(
                "tx-conv", "user-a",
                {"_id": "u1", "conversation_id": "tx-conv", "owner_id": "user-a", "role": "user"},
                {"_id": "a1", "conversation_id": "tx-conv", "owner_id": "user-a", "role": "assistant"},
            )

    asyncio.run(run())
    assert conversations.docs[0]["message_count"] == 0
    assert messages.docs == []
