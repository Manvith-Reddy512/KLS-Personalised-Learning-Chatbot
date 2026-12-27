# KLS Frontend

React 19 + Vite + TypeScript + Tailwind CSS 4. Requires **Node 22.12+**.

```powershell
cd frontend
npm install
npm run dev        # http://localhost:5173
npm test           # 15 unit tests (SSE parser, citations, validation, message rendering)
npm run build      # type-check + production bundle in dist/
```

## How it talks to the backend
There is no API gateway, so the Vite dev server **proxies by path prefix** (one browser origin, no CORS issues):

| Path prefix | Service (port) |
|---|---|
| `/api/v1/auth`, `/api/v1/users` | user-service (8001) |
| `/api/v1/documents` | document-service (8002) |
| `/api/v1/chat`, `/api/v1/conversations`, `/api/v1/system` | chat-orchestrator-service (8008) |

Different ports? Copy `.env.example` to `.env.local` and set `KLS_USER_SERVICE`, `KLS_DOCUMENT_SERVICE`, `KLS_CHAT_SERVICE`. For a production build, put a reverse proxy with the same route table in front, or set `VITE_API_BASE_URL` (services allow CORS in development only).

## Structure
```
src/
├── api/         client.ts (fetch wrapper, errors, 401 handling) · auth.ts · documents.ts (XHR upload w/ progress) · chat.ts (SSE streaming) · types.ts
├── auth/        AuthContext (token in localStorage, validated on load) · RequireAuth
├── components/  Layout · MessageBubble (markdown + [n] citation chips) · SourceCard · UploadPanel · ScopePicker · StatusBadge · ui
├── lib/         sse.ts · citations.ts · validation.ts   (pure, unit-tested)
└── pages/       AuthPages (login/register) · DashboardPage · DocumentsPage · ChatPage · HistoryPage
```

## Behaviour worth knowing
- Sessions last as long as the access token (60 min by default; there is no refresh endpoint). A 401 on any call signs the user out with a notice.
- Chat streams tokens. A **new** conversation only appears in the URL/history once the answer completes (the server saves nothing on failure). **Stop** keeps the partial text on screen but it is not saved.
- Assistant text is rendered as markdown **without raw HTML**; `[n]` markers matching a real source become clickable chips that open that source's passage.
- The access token is kept in `localStorage` (simple, but readable by any script on the page). Fine for local development; use httpOnly cookies for production.

## Authentication provider selection

The frontend defaults to the existing local user-service authentication flow. Set `VITE_AUTH_PROVIDER=local` to keep email/password login against `/api/v1/auth/login` and `/api/v1/auth/register`.

For Amazon Cognito Hosted UI / Managed Login, set `VITE_AUTH_PROVIDER=cognito` and configure:

- `VITE_COGNITO_DOMAIN`: the User Pool Hosted UI domain in `ap-south-2` (include `https://`, no trailing slash).
- `VITE_COGNITO_CLIENT_ID`: a public SPA app-client ID; do not configure a client secret in browser code.
- `VITE_COGNITO_REDIRECT_URI`: exact registered callback URL, normally `http://localhost:5173/auth/callback` locally.
- `VITE_COGNITO_LOGOUT_URI`: exact registered sign-out URL, normally `http://localhost:5173/login` locally.
- `VITE_COGNITO_SCOPES`: defaults to `openid email profile`.

Cognito uses OAuth 2.0 authorization-code flow with PKCE (S256). The frontend sends only the Cognito **access token** as the bearer token; it never sends the ID token to KLS APIs. Access and refresh tokens are held in tab-scoped `sessionStorage`, proactively refreshed through the Cognito token endpoint, and cleared on failed refresh or backend 401. The backend `/api/v1/users/me` response remains the source of the KLS profile: the first valid Cognito access-token request triggers user-service JIT provisioning keyed by Cognito `sub`, not email.

The Cognito User Pool must allow the selected callback/sign-out URLs, authorization-code grant, and the requested scopes. The backend must be configured with `AUTH_PROVIDER=cognito`, `COGNITO_REGION=ap-south-2`, `COGNITO_USER_POOL_ID`, and `COGNITO_APP_CLIENT_ID` matching this frontend app client. These are configuration instructions only; no AWS resources are created by this project code.

**Local authentication note:** the current frontend's working local mode is the user-service's email/password + local JWT flow. Although Docker Compose can start a Keycloak container and shared config contains `OIDC_ISSUER_URL`, the current frontend does not contain a Keycloak OIDC client or use Keycloak tokens. The user-service currently accepts only its local JWT or Cognito access tokens. Do not describe the existing local frontend login as Keycloak SSO.
