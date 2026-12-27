"""Small, deterministic intent router for deciding whether a turn needs document RAG."""
import re
from typing import Literal

Route = Literal["direct", "rag"]

# Explicit references to a learner's materials should use RAG. Keep this intentionally
# lightweight: no extra model call, embedding call, or external classifier is required.
_DOCUMENT_REFERENCE = re.compile(
    r"\b(?:my|this|these|the|uploaded|selected|attached)\s+"
    r"(?:documents?|files?|pdfs?|notes?|slides?|pptx?|handouts?|textbook|lecture material|study material)\b",
    re.IGNORECASE,
)
_DOCUMENT_ACTION = re.compile(
    r"\b(?:according to|based on|from|in|within|using|refer(?:ring)? to)\b.{0,70}"
    r"\b(?:document|file|pdf|notes?|slides?|handout|textbook|chapter|page|paragraph|section|unit)\b"
    r"|\b(?:summari[sz]e|summari[sz]ation|extract|quote|cite|make|generate|create)\b.{0,70}"
    r"\b(?:from|of|using|based on)\b.{0,50}"
    r"\b(?:document|file|pdf|notes?|slides?|handout|chapter|page|unit)\b",
    re.IGNORECASE,
)
_LOCATION_REFERENCE = re.compile(
    r"\b(?:page|chapter|slide|paragraph|section|unit|lecture)\s*(?:no\.?\s*)?\d+\b"
    r"|\b(?:the|this|that|above|previous)\s+(?:chapter|page|slide|paragraph|section|unit|lecture)\b",
    re.IGNORECASE,
)
_FOLLOW_UP = re.compile(
    r"\b(?:it|its|this|that|those|these|them|there|above|the same|the second|the first|more|elaborate|explain further)\b",
    re.IGNORECASE,
)


def classify_query(question: str, history: list[dict] | None = None) -> Route:
    """Return 'rag' for explicit document requests; otherwise use the direct LLM path.

    Short follow-ups inherit RAG only when the latest user turn explicitly referenced
    study material. This keeps ordinary follow-up conversation on the direct path.
    """
    text = " ".join((question or "").split())
    if _DOCUMENT_REFERENCE.search(text) or _DOCUMENT_ACTION.search(text) or _LOCATION_REFERENCE.search(text):
        return "rag"

    if history and _FOLLOW_UP.search(text):
        previous_user = next((m.get("content", "") for m in reversed(history) if m.get("role") == "user"), "")
        if (_DOCUMENT_REFERENCE.search(previous_user) or _DOCUMENT_ACTION.search(previous_user)
                or _LOCATION_REFERENCE.search(previous_user)):
            return "rag"
    return "direct"
