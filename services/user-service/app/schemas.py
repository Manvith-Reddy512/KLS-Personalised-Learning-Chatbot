from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import AfterValidator, BaseModel, EmailStr, Field, field_validator

LearningStyle = Literal["visual", "auditory", "reading_writing", "kinesthetic"]
Difficulty = Literal["beginner", "intermediate", "advanced"]
ExplanationStyle = Literal["concise", "detailed", "step_by_step", "analogy_based"]
AnswerLength = Literal["short", "medium", "long"]
EducationLevel = Literal["high_school", "undergraduate", "postgraduate", "professional", "other"]
Role = Literal["student", "admin"]


def _normalise_email(v: str) -> str:
    return v.strip().lower()


Email = Annotated[EmailStr, AfterValidator(_normalise_email)]


def _clean_list(values: list[str]) -> list[str]:
    """Trim, drop blanks, de-duplicate case-insensitively (keeps first spelling and order)."""
    seen, out = set(), []
    for v in values:
        v = v.strip()
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
    return out


# ---------------- auth ----------------
class RegisterRequest(BaseModel):
    email: Email
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=100)

    @field_validator("password")
    @classmethod
    def strong_enough(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72:  # bcrypt only uses the first 72 bytes
            raise ValueError("Password must be at most 72 bytes")
        if not any(c.isalpha() for c in v) or not any(c.isdigit() for c in v):
            raise ValueError("Password must contain at least one letter and one digit")
        return v

    @field_validator("full_name")
    @classmethod
    def name_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Name must not be blank")
        return v


class LoginRequest(BaseModel):
    email: Email
    password: str = Field(min_length=1, max_length=128)


# ---------------- profile ----------------
class Profile(BaseModel):
    bio: Optional[str] = Field(None, max_length=500)
    institution: Optional[str] = Field(None, max_length=120)
    education_level: Optional[EducationLevel] = None


class ProfileUpdate(BaseModel):
    """Partial update: omitted/null fields are left unchanged."""

    full_name: Optional[str] = Field(None, min_length=1, max_length=100)
    bio: Optional[str] = Field(None, max_length=500)
    institution: Optional[str] = Field(None, max_length=120)
    education_level: Optional[EducationLevel] = None

    @field_validator("full_name")
    @classmethod
    def name_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("Name must not be blank")
        return v.strip() if v else v


# ---------------- learning preferences ----------------
_Subject = Annotated[str, Field(min_length=1, max_length=50)]
_Goal = Annotated[str, Field(min_length=1, max_length=200)]
_LANG = r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$"


class Preferences(BaseModel):
    learning_styles: list[LearningStyle] = Field(default_factory=list, max_length=4)
    difficulty_level: Difficulty = "intermediate"
    explanation_style: ExplanationStyle = "step_by_step"
    answer_length: AnswerLength = "medium"
    preferred_language: str = Field("en", pattern=_LANG)
    subjects_of_interest: list[_Subject] = Field(default_factory=list, max_length=20)
    learning_goals: list[_Goal] = Field(default_factory=list, max_length=10)
    daily_study_minutes: int = Field(30, ge=5, le=600)


class PreferencesUpdate(BaseModel):
    """Partial update: omitted/null fields are left unchanged; a list sent as [] clears it."""

    learning_styles: Optional[list[LearningStyle]] = Field(None, max_length=4)
    difficulty_level: Optional[Difficulty] = None
    explanation_style: Optional[ExplanationStyle] = None
    answer_length: Optional[AnswerLength] = None
    preferred_language: Optional[str] = Field(None, pattern=_LANG)
    subjects_of_interest: Optional[list[_Subject]] = Field(None, max_length=20)
    learning_goals: Optional[list[_Goal]] = Field(None, max_length=10)
    daily_study_minutes: Optional[int] = Field(None, ge=5, le=600)

    @field_validator("subjects_of_interest", "learning_goals")
    @classmethod
    def tidy(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        return None if v is None else _clean_list(v)

    @field_validator("learning_styles")
    @classmethod
    def unique_styles(cls, v):
        return None if v is None else list(dict.fromkeys(v))


# ---------------- responses ----------------
class UserPublic(BaseModel):
    id: str
    email: str
    full_name: str
    role: Role
    profile: Profile
    preferences: Preferences
    created_at: datetime
    last_login_at: Optional[datetime] = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int  # seconds
    user: UserPublic


def to_public(doc: dict) -> UserPublic:
    """Mongo document -> API model. Never exposes password_hash."""
    return UserPublic(
        id=doc["_id"],
        email=doc["email"],
        full_name=doc["full_name"],
        role=doc.get("role", "student"),
        profile=Profile(**doc.get("profile", {})),
        preferences=Preferences(**doc.get("preferences", {})),
        created_at=doc["created_at"],
        last_login_at=doc.get("last_login_at"),
    )
