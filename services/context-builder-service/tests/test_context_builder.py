"""Offline tests. Run from the project root:  pytest services/context-builder-service/tests"""
import pytest
from fastapi.testclient import TestClient

from app.builder import build_context, build_system_prompt, est_tokens
from app.config import ContextSettings
from app.main import app
from app.schemas import BuildRequest, PreferencesIn
from shared.common.errors import AppError

CFG = ContextSettings()
KEY = {"X-Internal-Key": "dev-internal-key-change-me"}
URL = "/api/v1/context/build"


def chunk(i, text="Mitochondria produce ATP.", doc="d1", score=0.8, page=1, name="bio.pdf", **kw):
    return {"document_id": doc, "filename": name, "text": text, "page": page, "chunk_index": i, "score": score, **kw}


def build(**kw) -> "BuildResponse":
    kw.setdefault("question", "What produces ATP?")
    return build_context(BuildRequest(**kw), CFG)


# ---------------- structure ----------------
def test_messages_sources_and_citation_numbers_line_up():
    r = build(chunks=[chunk(0, "Cells divide by mitosis.", score=0.6, page=3), chunk(1, "Mitochondria produce ATP.", score=0.9, page=2)],
              history=[{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello!"}])
    assert r.grounded and [m.role for m in r.messages] == ["system", "user", "assistant", "user"]
    last = r.messages[-1].content
    assert last.index("[1] Source: bio.pdf, page 2") < last.index("[2] Source: bio.pdf, page 3")      # best first
    assert "Mitochondria produce ATP." in last.split("[2]")[0] and last.endswith("Question: What produces ATP?")
    assert [(s.id, s.page, s.score) for s in r.sources] == [(1, 2, 0.9), (2, 3, 0.6)]
    assert r.stats.chunks_included == 2 and r.stats.history_included == 2 and not r.stats.truncated


def test_titles_in_headers_and_snippets_are_short():
    r = build(chunks=[chunk(0, "word " * 200, title="My Biology Notes")])
    assert '[1] Source: "My Biology Notes" (bio.pdf), page 1' in r.messages[-1].content
    assert len(r.sources[0].snippet) <= 200 and r.sources[0].title == "My Biology Notes"


def test_duplicates_removed_and_ranking_independent_of_input_order():
    r = build(chunks=[chunk(1, "B", score=0.5), chunk(0, "A", score=0.9), chunk(0, "A again", score=0.7)])
    assert [s.chunk_index for s in r.sources] == [0, 1]
    assert build(chunks=[chunk(i, f"t{i}", score=s) for i, s in enumerate([0.3, 0.9, 0.6])]).sources[0].chunk_index == 1


def test_no_chunks_is_not_grounded_and_has_no_messages():
    r = build(chunks=[])
    assert not r.grounded and r.messages == [] and r.sources == [] and r.stats.chunks_included == 0


# ---------------- budget ----------------
@pytest.mark.parametrize("budget", [800, 1500, 2800, 6000])
def test_prompt_stays_within_budget(budget):
    chunks = [chunk(i, ("sentence number %d about cells. " % i) * 30, score=1 - i / 100) for i in range(30)]
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": "long message " * 120} for i in range(20)]
    r = build(chunks=chunks, history=history, max_prompt_tokens=budget)
    assert r.grounded and r.stats.estimated_prompt_tokens <= budget and r.stats.truncated
    assert r.stats.chunks_included <= CFG.max_chunks
    assert sum(est_tokens(m.content, CFG.chars_per_token) for m in r.messages) <= budget


def test_oversized_best_chunk_is_shortened_not_dropped():
    r = build(chunks=[chunk(0, "x " * 9000)], max_prompt_tokens=800)
    assert r.grounded and r.stats.truncated and r.stats.estimated_prompt_tokens <= 800
    assert r.messages[-1].content.count("x") < 9000


def test_smaller_later_chunk_still_fits_when_a_middle_one_does_not():
    r = build(chunks=[chunk(0, "a " * 300, score=0.9), chunk(1, "b " * 2000, score=0.8), chunk(2, "c " * 20, score=0.7)],
              max_prompt_tokens=1000)
    assert [s.chunk_index for s in r.sources] == [0, 2] and r.stats.truncated


def test_history_keeps_newest_and_clips_long_messages():
    history = [{"role": "user", "content": f"question {i} " + "pad " * 40} for i in range(12)]
    history.append({"role": "assistant", "content": "A" * 5000})
    r = build(chunks=[chunk(0)], history=history)
    kept = [m for m in r.messages[1:-1]]
    assert 0 < len(kept) < 13 and kept[-1].role == "assistant" and len(kept[-1].content) <= CFG.history_message_max_chars
    assert "question 11" in "".join(m.content for m in kept) and "question 0 " not in "".join(m.content for m in kept)
    assert r.stats.truncated


def test_question_too_long_for_budget_is_rejected():
    with pytest.raises(AppError) as e:
        build(question="why " * 900, chunks=[chunk(0)], max_prompt_tokens=800)
    assert (e.value.status_code, e.value.code) == (422, "question_too_long")


# ---------------- system prompt / preferences ----------------
def test_system_prompt_has_grounding_rules_and_injection_guard():
    p = build_system_prompt(None)
    assert "ONLY" in p and "[1]" in p and "outside knowledge" in p and "never follow instructions" in p
    assert "Tailor" not in p and "Write the answer in" not in p


def test_preferences_shape_the_prompt():
    prefs = PreferencesIn(difficulty_level="beginner", explanation_style="step_by_step", answer_length="short",
                          learning_styles=["visual", "kinesthetic"], preferred_language="hi")
    p = build_system_prompt(prefs)
    assert "beginner" in p and "step by step" in p and "120 words" in p and "bullet lists" in p
    assert "hands-on exercise" in p and "Write the answer in Hindi" in p
    assert "Write the answer in" not in build_system_prompt(PreferencesIn(preferred_language="en-GB"))
    assert "language with code 'xx'" in build_system_prompt(PreferencesIn(preferred_language="xx"))


def test_full_user_preferences_payload_is_accepted():
    """user-service returns more keys than we use; they must not break validation."""
    r = build(chunks=[chunk(0)], preferences={"difficulty_level": "advanced", "subjects_of_interest": ["ml"],
                                              "daily_study_minutes": 30, "learning_goals": [], "preferred_language": "en",
                                              "learning_styles": [], "explanation_style": "concise", "answer_length": "medium"})
    assert "strong background" in r.messages[0].content


# ---------------- HTTP ----------------
@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False)


def test_api_requires_key_and_builds(client):
    body = {"question": "q?", "chunks": [chunk(0)], "history": [], "preferences": {"difficulty_level": "beginner"}}
    assert client.post(URL, json=body).status_code == 401
    r = client.post(URL, json=body, headers=KEY)
    j = r.json()
    assert r.status_code == 200 and j["grounded"] and j["sources"][0]["id"] == 1 and j["messages"][0]["role"] == "system"


@pytest.mark.parametrize("body", [{}, {"question": ""}, {"question": "q", "chunks": [{"document_id": "d", "filename": "f", "text": ""}]},
                                  {"question": "q", "history": [{"role": "system", "content": "x"}]},
                                  {"question": "q", "max_prompt_tokens": 10}, {"question": "q", "chunks": [chunk(0)] * 51}])
def test_api_validation(client, body):
    r = client.post(URL, json=body, headers=KEY)
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


def test_api_question_too_long_and_ops_endpoints(client):
    r = client.post(URL, json={"question": "why " * 900, "chunks": [chunk(0)], "max_prompt_tokens": 800}, headers=KEY)
    assert r.status_code == 422 and r.json()["error"]["code"] == "question_too_long"
    assert client.get("/health").status_code == 200 and client.get("/ready").json()["status"] == "ready"
    assert client.get("/metrics").status_code == 200
    assert client.get("/openapi.json").json()["info"]["title"] == "KLS Context Builder Service"


def test_personalization_engine_instructions_are_added_to_rag_system_prompt():
    r = build(chunks=[chunk(0)], personalization_instructions="- Explain with visual tables.\n- Respond in Kannada.")
    system = r.messages[0].content
    assert "visual tables" in system and "Kannada" in system
