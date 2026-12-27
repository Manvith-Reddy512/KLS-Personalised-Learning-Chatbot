"""The RAG flow shared by the blocking and streaming endpoints:
follow-up rewrite -> retrieval -> context building. Generation and persistence live in the router."""
import logging
import re
from dataclasses import dataclass
from typing import Optional

from app.clients import ContextClient, LLMClient, RetrievalClient
from app.config import ChatSettings
from app.routing import classify_query
from app.personalization import PersonalizationEngine
from shared.common.errors import AppError

logger = logging.getLogger("chat.rag")

NO_ANSWER = ("I couldn't find a relevant passage in the documents selected for this conversation. Check the selection "
             "and processing status, or ask a general question for a direct answer from the AI tutor.")

_REWRITE_SYSTEM = ("Rewrite the student's last question as one standalone search query that is understandable without "
                   "the conversation. Use the conversation to resolve pronouns and references. Output ONLY the query, "
                   "no quotes, no explanation.")
_CITATION = re.compile(r"\[(\d{1,3})\]")


@dataclass
class Prepared:
    query_used: str
    build: dict           # context-builder response: messages, sources, grounded, stats
    retrieved: int
    response_mode: str = "rag"


def extract_citations(answer: str, sources: list[dict]) -> list[int]:
    """Source ids cited in the answer as [n]; invented numbers are ignored."""
    valid = {s["id"] for s in sources}
    seen: list[int] = []
    for m in _CITATION.finditer(answer):
        n = int(m.group(1))
        if n in valid and n not in seen:
            seen.append(n)
    return sorted(seen)


def make_title(message: str, limit: int = 60) -> str:
    text = " ".join(message.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _clean_rewrite(raw: str, original: str) -> str:
    text = " ".join((raw or "").split()).strip().strip("\"'`").strip()
    text = re.sub(r"^(standalone )?(search )?query\s*:\s*", "", text, flags=re.I)
    return text if 3 <= len(text) <= 300 else original


class RagPipeline:
    def __init__(self, retrieval: RetrievalClient, context: ContextClient, llm: LLMClient, cfg: ChatSettings):
        self.retrieval, self.context, self.llm, self.cfg = retrieval, context, llm, cfg
        self.personalization = PersonalizationEngine()

    async def rewrite(self, question: str, history: list[dict]) -> str:
        if not history or not self.cfg.rewrite_follow_ups:
            return question
        convo = "\n".join(f"{'Student' if m['role'] == 'user' else 'Assistant'}: {m['content'][:300]}" for m in history[-4:])
        try:
            result = await self.llm.generate(
                [{"role": "system", "content": _REWRITE_SYSTEM},
                 {"role": "user", "content": f"Conversation:\n{convo}\n\nLast question: {question}\n\nStandalone query:"}],
                0.0, 80)
        except AppError as exc:  # rewriting is an optimisation: never fail the request because of it
            logger.warning("Follow-up rewrite failed (%s); using the original question", exc.code)
            return question
        return _clean_rewrite(result.get("content", ""), question)

    @staticmethod
    def _direct_messages(question: str, history: list[dict], preferences: Optional[dict]) -> list[dict]:
        """Build a personalized tutor prompt without retrieval or document chunks."""
        lines = [
            "You are KLS, a helpful educational study assistant.",
            "Answer the student's question using your general knowledge and the conversation history.",
            "Explain concepts clearly, accurately, and at an appropriate educational level.",
            "Do not claim that an answer came from the student's uploaded documents, and do not invent citations.",
            "If the question is ambiguous, ask a concise clarifying question.",
        ]
        prefs = preferences or {}
        difficulty = {
            "beginner": "Explain for a beginner; avoid jargon and define technical terms.",
            "intermediate": "Assume basic familiarity with the subject.",
            "advanced": "Assume a strong background and be precise and technical.",
        }.get(prefs.get("difficulty_level"))
        style = {
            "concise": "Be concise and get straight to the point.",
            "detailed": "Give a thorough, detailed explanation.",
            "step_by_step": "Explain step by step.",
            "analogy_based": "Use a short, clearly labelled analogy when it helps.",
        }.get(prefs.get("explanation_style"))
        length = {
            "short": "Keep the answer under about 120 words.",
            "medium": "Keep the answer to roughly 250 words.",
            "long": "A longer answer of up to about 500 words is welcome.",
        }.get(prefs.get("answer_length"))
        learning_styles = {
            "visual": "use bullet lists or small tables where they help",
            "auditory": "write in a natural, conversational tone",
            "reading_writing": "use well-organized prose with short headings where useful",
            "kinesthetic": "end with one small hands-on exercise the student can try",
        }
        style_preferences = [learning_styles[item] for item in (prefs.get("learning_styles") or [])
                             if item in learning_styles]
        if difficulty or style or length or style_preferences:
            lines.extend(["", "Tailor the answer to this student:"])
            lines.extend(f"- {item}" for item in (difficulty, style, length) if item)
            if style_preferences:
                lines.append("- Where useful, " + "; ".join(style_preferences) + ".")
        language = prefs.get("preferred_language")
        language_names = {"en": "English", "hi": "Hindi", "kn": "Kannada", "ta": "Tamil",
                          "te": "Telugu", "ml": "Malayalam", "mr": "Marathi", "bn": "Bengali"}
        if language and language.lower().split("-")[0] != "en":
            code = language.lower().split("-")[0]
            lines.append(f"Write the answer in {language_names.get(code, language)}.")
        return [{"role": "system", "content": "\n".join(lines)}, *history[-12:],
                {"role": "user", "content": question}]

    async def prepare(self, user: dict, question: str, history: list[dict], document_ids: Optional[list[str]],
                      top_k: Optional[int]) -> Prepared:
        route = classify_query(question, history)
        if route == "direct":
            direct_messages = self._direct_messages(question, history, None)
            direct_messages = self.personalization.apply(direct_messages, user.get("preferences"))
            build = {"messages": direct_messages,
                     "sources": [], "grounded": False, "stats": {}}
            logger.info("Query routed to direct LLM path (no retrieval)")
            return Prepared(query_used=question, build=build, retrieved=0, response_mode="direct")

        query = await self.rewrite(question, history)
        hits = await self.retrieval.search(query, user["id"], top_k or self.cfg.retrieval_top_k,
                                           self.cfg.retrieval_min_score, document_ids)
        build = await self.context.build({
            "question": question,
            "chunks": hits,
            "history": history,
            "preferences": None,
            "personalization_instructions": self.personalization.build_instructions(user.get("preferences")),
            "max_prompt_tokens": self.cfg.context_max_prompt_tokens,
        })
        return Prepared(query_used=query, build=build, retrieved=len(hits), response_mode="rag")
