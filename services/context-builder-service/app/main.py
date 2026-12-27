from app.api import router
from shared.common.app_factory import create_app
from shared.common.config import get_settings
from shared.common.internal import internal_key
from shared.common.validation import install_validation_handler

settings = get_settings()
internal_key()  # fail fast at import if production has no INTERNAL_API_KEY

app = create_app(
    settings,
    readiness_checks={},  # stateless: no dependencies
)
app.title = "KLS Context Builder Service"
app.description = ("Combines retrieved chunks, source metadata, conversation history and learner preferences into a "
                   "token-budgeted, citation-ready prompt. Internal service: /api/v1 routes need X-Internal-Key.")
install_validation_handler(app)
app.include_router(router)
