from fastapi import APIRouter, Depends

from app.builder import build_context
from app.config import ContextSettings, get_context_settings
from app.schemas import BuildRequest, BuildResponse
from shared.common.internal import require_internal_key

router = APIRouter(prefix="/api/v1", tags=["context"], dependencies=[Depends(require_internal_key)])


@router.post("/context/build", response_model=BuildResponse, summary="Build the grounded LLM prompt",
             description="Ranks and de-duplicates retrieved chunks, numbers them as citable sources, adds the most "
                         "recent conversation history that fits, applies the learner's preferences, and keeps the whole "
                         "prompt inside the token budget. Stateless. When no passage is available `grounded` is false "
                         "and `messages` is empty, so the caller must not ask the LLM. Requires `X-Internal-Key`.")
async def build(body: BuildRequest, cfg: ContextSettings = Depends(get_context_settings)):
    return build_context(body, cfg)
