import uuid

from fastapi import APIRouter, Depends

from app.config import UserServiceSettings, get_user_settings
from app.dependencies import get_repo
from app.repository import DuplicateEmailError, UserRepository, utcnow
from app.schemas import LoginRequest, Preferences, Profile, RegisterRequest, TokenResponse, UserPublic, to_public
from app.security import create_access_token, dummy_hash, hash_password, verify_password
from shared.common.errors import AppError

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/register", response_model=UserPublic, status_code=201)
async def register(
    body: RegisterRequest,
    repo: UserRepository = Depends(get_repo),
    cfg: UserServiceSettings = Depends(get_user_settings),
):
    if cfg.auth_provider == "cognito":
        raise AppError(404, "route_not_available", "Use Cognito Hosted UI for registration")
    now = utcnow()
    doc = {
        "_id": str(uuid.uuid4()),
        "email": body.email,
        "password_hash": await hash_password(body.password, cfg.bcrypt_rounds),
        "full_name": body.full_name,
        "role": "student",  # admins are promoted out-of-band, never via the API
        "is_active": True,
        "profile": Profile().model_dump(),
        "preferences": Preferences().model_dump(),
        "created_at": now,
        "updated_at": now,
        "last_login_at": None,
    }
    try:
        await repo.create(doc)
    except DuplicateEmailError:
        raise AppError(409, "email_already_registered", "An account with this email already exists")
    return to_public(doc)


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    repo: UserRepository = Depends(get_repo),
    cfg: UserServiceSettings = Depends(get_user_settings),
):
    if cfg.auth_provider == "cognito":
        raise AppError(404, "route_not_available", "Use Cognito Hosted UI for authentication")
    user = await repo.get_by_email(body.email)
    # Same error + similar timing whether the email or the password is wrong (no user enumeration).
    hashed = user["password_hash"] if user else dummy_hash(cfg.bcrypt_rounds)
    password_ok = await verify_password(body.password, hashed)
    if user is None or not password_ok:
        raise AppError(401, "invalid_credentials", "Incorrect email or password")
    if not user.get("is_active", True):
        raise AppError(403, "account_disabled", "This account has been disabled")

    user = await repo.update(user["_id"], {"last_login_at": utcnow()}) or user
    token, expires_in = create_access_token(user, cfg)
    return TokenResponse(access_token=token, expires_in=expires_in, user=to_public(user))
