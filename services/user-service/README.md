# User Service

Registration, login (bcrypt + JWT), profile and personalized-learning preferences. FastAPI + MongoDB (`users` collection in the `kls` database). Host port **8001** (container 8000). Swagger UI: `http://localhost:8001/docs`.

```
app/
├── main.py          # app factory, Mongo lifespan, error handlers, readiness
├── config.py        # service-local settings (JWT, bcrypt rounds)
├── schemas.py       # Pydantic models + validation
├── security.py      # bcrypt hashing, JWT create/verify
├── repository.py    # UserRepository interface + MongoUserRepository
├── dependencies.py  # get_repo, get_current_user (bearer auth)
└── routers/         # auth.py, users.py
tests/               # 33 offline tests (no MongoDB needed)
```

## Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/health` | – | Liveness |
| GET | `/ready` | – | Readiness (pings MongoDB; 503 if down) |
| GET | `/metrics` | – | Prometheus |
| POST | `/api/v1/auth/register` | – | Create a student account → `201` user |
| POST | `/api/v1/auth/login` | – | Email + password → `{access_token, token_type, expires_in, user}` |
| GET | `/api/v1/users/me` | Bearer | Current user (profile + preferences) |
| PATCH | `/api/v1/users/me` | Bearer | Partial update: `full_name`, `bio`, `institution`, `education_level` |
| GET | `/api/v1/users/me/preferences` | Bearer | Learning preferences |
| PATCH | `/api/v1/users/me/preferences` | Bearer | Partial update (omitted/null = unchanged, `[]` clears a list) |

**Preferences fields:** `learning_styles` (visual, auditory, reading_writing, kinesthetic), `difficulty_level` (beginner/intermediate/advanced), `explanation_style` (concise, detailed, step_by_step, analogy_based), `answer_length` (short/medium/long), `preferred_language` (`en`, `hi`, `pt-BR`…), `subjects_of_interest` (≤20 × ≤50 chars), `learning_goals` (≤10 × ≤200 chars), `daily_study_minutes` (5–600). Defaults are applied at registration.

**Rules:** password 8–72 bytes with at least one letter and one digit; emails are lower-cased; access token lifetime 60 min.

**Errors** always use `{"error": {"code": "...", "message": "..."}}`; validation errors add `details: [{field, message}]`. Codes: `validation_error` 422, `no_fields_to_update` 422, `not_authenticated` / `invalid_token` / `token_expired` / `invalid_credentials` 401, `account_disabled` 403, `email_already_registered` 409, `database_unavailable` 503.

## Configuration (environment variables)

| Variable | Default | Notes |
|---|---|---|
| `JWT_SECRET` | *(dev fallback)* | **Required when `ENVIRONMENT` ≠ `development`** (service refuses to start). Use 32+ random chars. |
| `JWT_ALGORITHM` | `HS256` | |
| `JWT_ISSUER` | `kls-user-service` | |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `60` | |
| `BCRYPT_ROUNDS` | `12` | |
| `MONGO_URI`, `MONGO_DB`, `ENVIRONMENT` | from shared config / compose | unchanged |

> The current `docker-compose.yml` does not pass `JWT_SECRET` to this service, so locally it runs with the **insecure development secret** (a warning is logged). Add `JWT_SECRET: ${JWT_SECRET}` to the `user-service` environment before sharing the stack or moving to Kubernetes.

## Build, run, test (PowerShell, from the project root)

```powershell
# Build and start (MongoDB starts automatically via depends_on)
docker compose build user-service
docker compose up -d user-service
docker compose logs -f user-service          # Ctrl+C to leave

# Offline unit tests (throwaway container, no local Python needed)
docker run --rm -v "${PWD}:/work" -w /work python:3.12-slim `
  sh -c "pip install -q -r shared/requirements.txt -r services/user-service/requirements.txt pytest && pytest services/user-service/tests -q"
```
Run the tests per service (the LLM and user services each have their own `app` package, so don't combine them in one pytest run).

## Manual API test

```powershell
$base = "http://localhost:8001"
Invoke-RestMethod "$base/health"
Invoke-RestMethod "$base/ready"

# Register
$reg = @{ email = "student@example.com"; password = "StrongPass123"; full_name = "Test Student" } | ConvertTo-Json
Invoke-RestMethod -Method Post "$base/api/v1/auth/register" -ContentType "application/json" -Body $reg

# Login -> keep the token
$login = Invoke-RestMethod -Method Post "$base/api/v1/auth/login" -ContentType "application/json" `
  -Body (@{ email = "student@example.com"; password = "StrongPass123" } | ConvertTo-Json)
$headers = @{ Authorization = "Bearer $($login.access_token)" }

# Profile
Invoke-RestMethod "$base/api/v1/users/me" -Headers $headers | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Patch "$base/api/v1/users/me" -Headers $headers -ContentType "application/json" `
  -Body (@{ bio = "B.Tech CSE student"; institution = "Amrita"; education_level = "undergraduate" } | ConvertTo-Json)

# Preferences
$prefs = @{
  learning_styles = @("visual", "reading_writing"); difficulty_level = "advanced"
  explanation_style = "analogy_based"; subjects_of_interest = @("Machine Learning", "Databases")
  daily_study_minutes = 90
} | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Patch "$base/api/v1/users/me/preferences" -Headers $headers -ContentType "application/json" -Body $prefs | ConvertTo-Json
Invoke-RestMethod "$base/api/v1/users/me/preferences" -Headers $headers | ConvertTo-Json

# See the error format (duplicate email, bad password, no token)
try { Invoke-RestMethod -Method Post "$base/api/v1/auth/register" -ContentType "application/json" -Body $reg } catch { $_.ErrorDetails.Message }
try { Invoke-RestMethod -Method Post "$base/api/v1/auth/login" -ContentType "application/json" -Body (@{ email = "student@example.com"; password = "wrong" } | ConvertTo-Json) } catch { $_.ErrorDetails.Message }
try { Invoke-RestMethod "$base/api/v1/users/me" } catch { $_.ErrorDetails.Message }
```

Inspect MongoDB / promote an admin (the API never grants admin):
```powershell
docker compose exec mongo mongosh kls --quiet --eval "db.users.find({}, {password_hash:0}).toArray()"
docker compose exec mongo mongosh kls --quiet --eval "db.users.updateOne({email:'student@example.com'},{`$set:{role:'admin'}})"
```
The role is embedded in the JWT, so log in again after promotion.

## Design notes and limits

- Login returns the same error and takes similar time whether the email or the password is wrong (no account enumeration). The unique-email index is created at startup and retried on first write.
- Tokens are HS256 JWTs (`sub`, `email`, `role`, `iss`, `iat`, `exp`, `jti`); the algorithm is pinned on decode. Every protected request re-loads the user, so disabled accounts lose access immediately.
- **Not included yet:** refresh tokens, logout/revocation, change-password, login rate limiting, email verification. Other services cannot verify HS256 tokens without sharing the secret; the planned move to Keycloak/Cognito (OIDC, asymmetric keys) replaces this, and the `/users/me/preferences` endpoint is what the orchestrator will read for personalization.
- The validation-error envelope is registered in this service only (shared code is untouched); it is worth moving into `shared/common/app_factory.py` later so all services match.
