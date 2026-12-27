"""Offline tests (no MongoDB). Run from the project root:  pytest services/user-service/tests"""
import asyncio
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app import security
from app.config import UserServiceSettings
from app.main import app
from app.repository import DuplicateEmailError, MongoUserRepository
from app.tests.conftest import CREDS, TEST_SECRET
from app.tests.fakes import FakeCollection

REG, LOGIN, ME, PREFS = "/api/v1/auth/register", "/api/v1/auth/login", "/api/v1/users/me", "/api/v1/users/me/preferences"


def err(resp):
    return resp.json()["error"]


# ---------------- registration ----------------
def test_register_success(client, repo):
    r = client.post(REG, json=CREDS)
    j = r.json()
    assert r.status_code == 201
    assert j["email"] == "student@example.com" and j["role"] == "student"
    assert j["preferences"]["difficulty_level"] == "intermediate"
    assert "password" not in j and "password_hash" not in j
    stored = repo.docs[j["id"]]
    assert stored["password_hash"].startswith("$2") and stored["password_hash"] != CREDS["password"]


def test_register_duplicate_email_case_insensitive(client, registered):
    r = client.post(REG, json={**CREDS, "email": "STUDENT@example.COM"})
    assert r.status_code == 409 and err(r)["code"] == "email_already_registered"


@pytest.mark.parametrize("patch,field", [
    ({"password": "short1"}, "password"),
    ({"password": "onlyletters"}, "password"),
    ({"password": "12345678"}, "password"),
    ({"password": "a1" * 40}, "password"),            # > 72 bytes
    ({"email": "not-an-email"}, "email"),
    ({"full_name": "   "}, "full_name"),
])
def test_register_validation(client, patch, field):
    r = client.post(REG, json={**CREDS, **patch})
    e = err(r)
    assert r.status_code == 422 and e["code"] == "validation_error"
    assert e["details"][0]["field"] == field
    assert "input" not in str(e)  # submitted values are never echoed


# ---------------- login & JWT ----------------
def test_login_success_and_token_claims(client, registered, cfg):
    r = client.post(LOGIN, json={"email": "student@example.com", "password": CREDS["password"]})
    j = r.json()
    assert r.status_code == 200 and j["token_type"] == "bearer" and j["expires_in"] == 3600
    claims = jwt.decode(j["access_token"], TEST_SECRET, algorithms=["HS256"], issuer=cfg.jwt_issuer)
    assert claims["sub"] == registered["id"] and claims["role"] == "student"
    assert j["user"]["last_login_at"] is not None


def test_login_failures_are_indistinguishable(client, registered):
    wrong_pw = client.post(LOGIN, json={"email": "student@example.com", "password": "WrongPass999"})
    no_user = client.post(LOGIN, json={"email": "nobody@example.com", "password": "WrongPass999"})
    assert wrong_pw.status_code == no_user.status_code == 401
    assert err(wrong_pw) == err(no_user) and err(wrong_pw)["code"] == "invalid_credentials"


def test_login_disabled_account(client, registered, repo):
    repo.docs[registered["id"]]["is_active"] = False
    r = client.post(LOGIN, json={"email": "student@example.com", "password": CREDS["password"]})
    assert r.status_code == 403 and err(r)["code"] == "account_disabled"


def _token(sub, secret=TEST_SECRET, alg="HS256", iss="kls-user-service", exp=None):
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": sub, "iss": iss, "iat": now, "exp": exp or now + timedelta(minutes=5)}, secret, algorithm=alg)


def test_protected_routes_reject_bad_tokens(client, registered):
    uid = registered["id"]
    cases = {
        "missing": ({}, "not_authenticated"),
        "garbage": ({"Authorization": "Bearer abc.def.ghi"}, "invalid_token"),
        "wrong_secret": ({"Authorization": f"Bearer {_token(uid, secret='x' * 40)}"}, "invalid_token"),
        "wrong_issuer": ({"Authorization": f"Bearer {_token(uid, iss='evil')}"}, "invalid_token"),
        "expired": ({"Authorization": f"Bearer {_token(uid, exp=datetime.now(timezone.utc) - timedelta(minutes=1))}"}, "token_expired"),
        "unknown_user": ({"Authorization": f"Bearer {_token('nope')}"}, "invalid_token"),
        "alg_none": ({"Authorization": "Bearer " + jwt.encode({"sub": uid, "iss": "kls-user-service", "exp": 9999999999}, None, algorithm="none")}, "invalid_token"),
    }
    for name, (headers, code) in cases.items():
        r = client.get(ME, headers=headers)
        assert r.status_code == 401 and err(r)["code"] == code, name


def test_token_of_disabled_user_rejected(client, registered, auth, repo):
    repo.docs[registered["id"]]["is_active"] = False
    assert client.get(ME, headers=auth).status_code == 401


# ---------------- profile ----------------
def test_get_me(client, auth, registered):
    r = client.get(ME, headers=auth)
    assert r.status_code == 200 and r.json()["id"] == registered["id"] and "password_hash" not in r.json()


def test_update_profile_partial(client, auth):
    r = client.patch(ME, headers=auth, json={"bio": "CS student", "education_level": "undergraduate"})
    j = r.json()
    assert r.status_code == 200 and j["profile"]["bio"] == "CS student" and j["full_name"] == "Test Student"
    r = client.patch(ME, headers=auth, json={"full_name": "  New Name "})
    assert r.json()["full_name"] == "New Name" and r.json()["profile"]["bio"] == "CS student"  # earlier change kept


def test_update_profile_errors(client, auth):
    assert err(client.patch(ME, headers=auth, json={}))["code"] == "no_fields_to_update"
    assert client.patch(ME, headers=auth, json={"education_level": "wizard"}).status_code == 422
    assert client.patch(ME, headers=auth, json={"bio": "x" * 501}).status_code == 422
    assert client.patch(ME, json={"bio": "x"}).status_code == 401


# ---------------- preferences ----------------
def test_default_preferences(client, auth):
    p = client.get(PREFS, headers=auth).json()
    assert p == {"learning_styles": [], "difficulty_level": "intermediate", "explanation_style": "step_by_step",
                 "answer_length": "medium", "preferred_language": "en", "subjects_of_interest": [],
                 "learning_goals": [], "daily_study_minutes": 30}


def test_update_preferences_partial_merge_and_cleanup(client, auth):
    r = client.patch(PREFS, headers=auth, json={
        "learning_styles": ["visual", "visual", "reading_writing"],
        "difficulty_level": "advanced",
        "subjects_of_interest": ["Machine Learning", " machine learning ", "Databases", "   "],
    })
    p = r.json()
    assert r.status_code == 200
    assert p["learning_styles"] == ["visual", "reading_writing"] and p["subjects_of_interest"] == ["Machine Learning", "Databases"]
    r = client.patch(PREFS, headers=auth, json={"answer_length": "short", "subjects_of_interest": []})
    p = r.json()
    assert p["answer_length"] == "short" and p["difficulty_level"] == "advanced" and p["subjects_of_interest"] == []
    assert client.get(PREFS, headers=auth).json() == p  # persisted
    assert client.get(ME, headers=auth).json()["preferences"] == p


@pytest.mark.parametrize("body", [
    {"difficulty_level": "godlike"}, {"daily_study_minutes": 2}, {"daily_study_minutes": 601},
    {"preferred_language": "english"}, {"learning_styles": ["telepathic"]},
    {"subjects_of_interest": ["x" * 51]}, {"subjects_of_interest": [""]}, {"subjects_of_interest": [f"s{i}" for i in range(21)]},
])
def test_update_preferences_validation(client, auth, body):
    r = client.patch(PREFS, headers=auth, json=body)
    assert r.status_code == 422 and err(r)["code"] == "validation_error"


def test_update_preferences_empty_body(client, auth):
    assert err(client.patch(PREFS, headers=auth, json={}))["code"] == "no_fields_to_update"


def test_users_are_isolated(client, auth):
    other = {"email": "b@example.com", "password": "AnotherPass1", "full_name": "B"}
    client.post(REG, json=other)
    tok = client.post(LOGIN, json={"email": other["email"], "password": other["password"]}).json()["access_token"]
    client.patch(PREFS, headers=auth, json={"difficulty_level": "advanced"})
    assert client.get(PREFS, headers={"Authorization": f"Bearer {tok}"}).json()["difficulty_level"] == "intermediate"


# ---------------- security helpers ----------------
def test_bcrypt_hash_verify_and_salting():
    h1, h2 = (asyncio.run(security.hash_password("StrongPass123", 4)) for _ in range(2))
    assert h1 != h2 and h1.startswith("$2")
    assert asyncio.run(security.verify_password("StrongPass123", h1)) is True
    assert asyncio.run(security.verify_password("wrong", h1)) is False
    assert asyncio.run(security.verify_password("x", "not-a-hash")) is False


def test_signing_key_rules(monkeypatch):
    assert UserServiceSettings(jwt_secret="s" * 40).signing_key == "s" * 40
    assert UserServiceSettings(environment="development").signing_key  # dev fallback
    with pytest.raises(RuntimeError):
        UserServiceSettings(environment="production").signing_key


# ---------------- Mongo repository (fake collection) ----------------
def test_mongo_repository_with_fake_collection():
    col = FakeCollection()
    repo = MongoUserRepository(col)
    doc = {"_id": "1", "email": "a@x.com", "profile": {}, "preferences": {}}

    async def run():
        await repo.create(doc)
        assert col.indexes == [
            ("email", True, False, "uniq_email"),
            ("cognito_sub", True, True, "uniq_cognito_sub"),
        ]
        with pytest.raises(DuplicateEmailError):
            await repo.create({**doc, "_id": "2"})
        assert (await repo.get_by_email("a@x.com"))["_id"] == "1"
        assert await repo.get_by_id("zzz") is None
        new = await repo.update("1", {"preferences.difficulty_level": "advanced", "full_name": "N"})
        assert new["preferences"]["difficulty_level"] == "advanced" and "updated_at" in new
        assert await repo.update("zzz", {"a": 1}) is None

    asyncio.run(run())


# ---------------- health / readiness ----------------
def test_health_and_ready(client, repo):
    assert client.get("/health").json()["status"] == "ok"
    r = client.get("/ready")
    assert r.status_code == 200 and r.json()["checks"] == {"mongo": True}
    repo.ping_ok = False
    r = client.get("/ready")
    assert r.status_code == 503 and r.json()["status"] == "degraded"
    assert client.get("/metrics").status_code == 200


def test_database_outage_returns_503(client, repo):
    from pymongo.errors import ServerSelectionTimeoutError

    async def boom(*a, **k):
        raise ServerSelectionTimeoutError("mongo down")

    repo.get_by_email = boom
    r = client.post(LOGIN, json={"email": "a@example.com", "password": "StrongPass123"})
    assert r.status_code == 503 and err(r)["code"] == "database_unavailable"
