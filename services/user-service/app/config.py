"""User-service-only settings (shared/ is untouched). Values come from environment variables."""
import logging
from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("user.config")

# Fallback so the service works under the current docker-compose.yml (which does not pass JWT_SECRET).
# NEVER used when ENVIRONMENT != "development".
_DEV_SECRET = "dev-only-insecure-jwt-secret-change-me-0123456789"


class UserServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    environment: str = "development"
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "kls-user-service"
    access_token_expire_minutes: int = Field(60, ge=1, le=60 * 24 * 7)
    bcrypt_rounds: int = Field(12, ge=4, le=15)

    # Authentication provider: "local" (bcrypt + this service's own HS256 JWT, unchanged
    # Phase-1 behaviour) or "cognito" (Amazon Cognito User Pool; this service validates
    # Cognito-issued JWTs instead of minting its own).
    auth_provider: str = "local"  # "local" | "cognito"
    cognito_region: str = "ap-south-2"
    cognito_user_pool_id: str = ""
    cognito_app_client_id: str = ""
    cognito_jwks_cache_seconds: int = Field(3600, ge=60)

    @model_validator(mode="after")
    def validate_auth_configuration(self):
        if self.auth_provider not in {"local", "cognito"}:
            raise ValueError("AUTH_PROVIDER must be 'local' or 'cognito'")
        if self.auth_provider == "cognito":
            if not self.cognito_user_pool_id or not self.cognito_app_client_id:
                raise ValueError(
                    "COGNITO_USER_POOL_ID and COGNITO_APP_CLIENT_ID are required when AUTH_PROVIDER=cognito"
                )
        return self

    @property
    def cognito_issuer(self) -> str:
        return f"https://cognito-idp.{self.cognito_region}.amazonaws.com/{self.cognito_user_pool_id}"

    @property
    def cognito_jwks_url(self) -> str:
        return f"{self.cognito_issuer}/.well-known/jwks.json"

    @property
    def signing_key(self) -> str:
        if self.jwt_secret:
            if len(self.jwt_secret) < 32:
                logger.warning("JWT_SECRET is shorter than 32 characters; use a longer random value")
            return self.jwt_secret
        if self.environment == "development":
            logger.warning("JWT_SECRET not set: using the INSECURE development secret")
            return _DEV_SECRET
        raise RuntimeError("JWT_SECRET must be set when ENVIRONMENT is not 'development'")


@lru_cache
def get_user_settings() -> UserServiceSettings:
    return UserServiceSettings()
