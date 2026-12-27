from fastapi import APIRouter, Depends

from app.dependencies import get_current_user, get_repo
from app.repository import UserRepository
from app.schemas import Preferences, ProfileUpdate, PreferencesUpdate, UserPublic, to_public
from shared.common.errors import AppError

router = APIRouter(prefix="/api/v1/users", tags=["users"])

_PROFILE_NESTED = {"bio", "institution", "education_level"}


def _require_changes(data: dict) -> None:
    if not data:
        raise AppError(422, "no_fields_to_update", "Provide at least one field to update")


@router.get("/me", response_model=UserPublic)
async def get_me(user: dict = Depends(get_current_user)):
    return to_public(user)


@router.patch("/me", response_model=UserPublic)
async def update_me(
    body: ProfileUpdate,
    user: dict = Depends(get_current_user),
    repo: UserRepository = Depends(get_repo),
):
    data = body.model_dump(exclude_none=True)
    _require_changes(data)
    fields = {(f"profile.{k}" if k in _PROFILE_NESTED else k): v for k, v in data.items()}
    updated = await repo.update(user["_id"], fields)
    if updated is None:
        raise AppError(404, "user_not_found", "User no longer exists")
    return to_public(updated)


@router.get("/me/preferences", response_model=Preferences)
async def get_preferences(user: dict = Depends(get_current_user)):
    return to_public(user).preferences


@router.patch("/me/preferences", response_model=Preferences)
async def update_preferences(
    body: PreferencesUpdate,
    user: dict = Depends(get_current_user),
    repo: UserRepository = Depends(get_repo),
):
    data = body.model_dump(exclude_none=True)
    _require_changes(data)
    updated = await repo.update(user["_id"], {f"preferences.{k}": v for k, v in data.items()})
    if updated is None:
        raise AppError(404, "user_not_found", "User no longer exists")
    return to_public(updated).preferences
