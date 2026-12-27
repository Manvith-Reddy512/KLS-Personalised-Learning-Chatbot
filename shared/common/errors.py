class AppError(Exception):
    """Domain error rendered as {"error": {"code", "message"}} by the app factory."""

    def __init__(self, status_code: int, code: str, message: str):
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(message)
