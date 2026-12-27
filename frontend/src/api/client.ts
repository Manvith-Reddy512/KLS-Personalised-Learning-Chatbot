/** Single place that talks HTTP: base URL, bearer token, uniform errors, 401 handling. */
import { authProvider } from "../auth/config";
import { refreshCognitoTokens } from "../auth/cognito";

const BASE: string = (import.meta.env?.VITE_API_BASE_URL as string | undefined) ?? "";
const TOKEN_KEY = "kls.token";
const ACCESS_KEY = "kls.cognito.access_token";
const REFRESH_KEY = "kls.cognito.refresh_token";
const EXPIRY_KEY = "kls.cognito.expires_at";
let refreshInFlight: Promise<string> | null = null;

export const tokenStore = {
  get: (): string | null => authProvider === "cognito"
    ? sessionStorage.getItem(ACCESS_KEY) : localStorage.getItem(TOKEN_KEY),
  hasSession: (): boolean => authProvider === "cognito"
    ? Boolean(sessionStorage.getItem(ACCESS_KEY) || sessionStorage.getItem(REFRESH_KEY))
    : localStorage.getItem(TOKEN_KEY) !== null,
  set: (token: string) => localStorage.setItem(TOKEN_KEY, token),
  setCognito: (tokens: { access_token: string; expires_in: number; refresh_token?: string }) => {
    sessionStorage.setItem(ACCESS_KEY, tokens.access_token);
    sessionStorage.setItem(EXPIRY_KEY, String(Date.now() + tokens.expires_in * 1000));
    if (tokens.refresh_token) sessionStorage.setItem(REFRESH_KEY, tokens.refresh_token);
  },
  clear: () => {
    localStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem(ACCESS_KEY);
    sessionStorage.removeItem(REFRESH_KEY);
    sessionStorage.removeItem(EXPIRY_KEY);
  },
};

export async function getAccessToken(): Promise<string | null> {
  const token = tokenStore.get();
  if (!token || authProvider !== "cognito") return token;
  const expiry = Number(sessionStorage.getItem(EXPIRY_KEY) || 0);
  if (expiry > Date.now() + 60_000) return token;
  try { return await refreshAccessToken(); }
  catch {
    tokenStore.clear();
    unauthorizedHandler?.();
    throw new ApiError(401, "token_expired", "Your session has expired. Please sign in again.");
  }
}

export function refreshAccessToken(): Promise<string> {
  if (authProvider !== "cognito") return Promise.reject(new Error("Token refresh is only available for Cognito sessions"));
  if (refreshInFlight) return refreshInFlight;
  const refreshToken = sessionStorage.getItem(REFRESH_KEY);
  if (!refreshToken) return Promise.reject(new Error("Your session has expired. Please sign in again."));
  refreshInFlight = refreshCognitoTokens(refreshToken)
    .then((tokens) => {
      tokenStore.setCognito({ ...tokens, refresh_token: tokens.refresh_token ?? refreshToken });
      return tokens.access_token;
    })
    .finally(() => { refreshInFlight = null; });
  return refreshInFlight;
}

export interface FieldError { field: string | null; message: string }

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details: FieldError[] = []) {
    super(message);
    this.name = "ApiError";
  }
}

let unauthorizedHandler: (() => void) | null = null;
export function setUnauthorizedHandler(fn: (() => void) | null) { unauthorizedHandler = fn; }

export const url = (path: string) => `${BASE}${path}`;
export async function authHeaders(): Promise<Record<string, string>> {
  const token = await getAccessToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/** Backend errors are {error:{...}}; FastAPI defaults (detail) are tolerated. */
export async function parseError(res: Response): Promise<ApiError> {
  let code = "http_error";
  let message = `Request failed (${res.status})`;
  let details: FieldError[] = [];
  try {
    const body = await res.json();
    if (body?.error) {
      code = body.error.code ?? code;
      message = body.error.message ?? message;
      details = body.error.details ?? [];
    } else if (typeof body?.detail === "string") message = body.detail;
  } catch { /* non-JSON body */ }
  return new ApiError(res.status, code, message, details);
}

export const networkError = () => new ApiError(0, "network_error", "Cannot reach the server. Check that the backend is running.");
export function checkUnauthorized(err: ApiError, authenticated: boolean) {
  if (err.status === 401 && authenticated) unauthorizedHandler?.();
}

/** Retries a Cognito 401 once after refreshing; local sessions retain existing behavior. */
export async function authenticatedFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  let token: string | null;
  try { token = await getAccessToken(); }
  catch { tokenStore.clear(); unauthorizedHandler?.(); throw new ApiError(401, "token_expired", "Your session has expired. Please sign in again."); }
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let response = await fetch(input, { ...init, headers });
  if (response.status === 401 && authProvider === "cognito") {
    try {
      const refreshed = await refreshAccessToken();
      headers.set("Authorization", `Bearer ${refreshed}`);
      response = await fetch(input, { ...init, headers });
    } catch {
      tokenStore.clear();
      unauthorizedHandler?.();
    }
  }
  return response;
}

interface Options {
  method?: string;
  json?: unknown;
  form?: FormData;
  signal?: AbortSignal;
  /** false for login/register: a 401 there means wrong credentials, not expired session. */
  auth?: boolean;
}

export async function request<T>(path: string, opts: Options = {}): Promise<T> {
  const authenticated = opts.auth !== false;
  const headers: Record<string, string> = authenticated ? await authHeaders() : {};
  let body: BodyInit | undefined;
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.json);
  } else if (opts.form) body = opts.form;
  let res: Response;
  try {
    res = authenticated
      ? await authenticatedFetch(url(path), { method: opts.method ?? "GET", headers, body, signal: opts.signal })
      : await fetch(url(path), { method: opts.method ?? "GET", headers, body, signal: opts.signal });
  } catch (e) {
    if ((e as Error).name === "AbortError" || e instanceof ApiError) throw e;
    throw networkError();
  }
  if (!res.ok) {
    const err = await parseError(res);
    checkUnauthorized(err, authenticated);
    throw err;
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    const fields = e.details.map((d) => d.message).filter(Boolean);
    return fields.length ? fields.join(". ") : e.message;
  }
  return e instanceof Error ? e.message : "Something went wrong";
}
