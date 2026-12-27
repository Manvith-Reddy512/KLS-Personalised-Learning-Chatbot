import { afterEach, describe, expect, it, vi } from "vitest";

const store = new Map<string, string>();
Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: {
  getItem: (key: string) => store.get(key) ?? null,
  setItem: (key: string, value: string) => store.set(key, value),
  removeItem: (key: string) => store.delete(key),
} });
Object.defineProperty(globalThis, "window", { configurable: true, value: {
  location: { origin: "http://localhost:5173", assign: vi.fn() },
} });

vi.stubEnv("VITE_AUTH_PROVIDER", "cognito");
vi.stubEnv("VITE_COGNITO_DOMAIN", "https://kls-test.auth.ap-south-2.amazoncognito.com");
vi.stubEnv("VITE_COGNITO_CLIENT_ID", "public-client-id");
vi.stubEnv("VITE_COGNITO_REDIRECT_URI", "http://localhost:5173/auth/callback");
vi.stubEnv("VITE_COGNITO_LOGOUT_URI", "http://localhost:5173/login");

const { beginCognitoLogin, exchangeCognitoCode, refreshCognitoTokens } = await import("./cognito");

afterEach(() => { store.clear(); vi.restoreAllMocks(); vi.unstubAllEnvs(); });

describe("Cognito hosted UI OAuth", () => {
  it("starts authorization-code flow with PKCE S256 and state", async () => {
    beginCognitoLogin();
    await vi.waitFor(() => expect(window.location.assign).toHaveBeenCalledOnce());
    const target = new URL((window.location.assign as ReturnType<typeof vi.fn>).mock.calls[0][0] as string);
    expect(target.pathname).toBe("/oauth2/authorize");
    expect(target.searchParams.get("response_type")).toBe("code");
    expect(target.searchParams.get("code_challenge_method")).toBe("S256");
    expect(target.searchParams.get("code_challenge")).toBeTruthy();
    expect(target.searchParams.get("state")).toBeTruthy();
    expect(store.has("kls.cognito.pkce_verifier")).toBe(true);
  });

  it("rejects callback state mismatch before exchanging the code", async () => {
    store.set("kls.cognito.pkce_verifier", "verifier");
    store.set("kls.cognito.oauth_state", "expected");
    await expect(exchangeCognitoCode("auth-code", "attacker-state")).rejects.toThrow(/could not be verified/i);
  });

  it("exchanges an authorization code using the PKCE verifier", async () => {
    store.set("kls.cognito.pkce_verifier", "saved-verifier");
    store.set("kls.cognito.oauth_state", "state-1");
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ access_token: "access", refresh_token: "refresh", expires_in: 3600 }), { status: 200 }));
    const result = await exchangeCognitoCode("auth-code", "state-1");
    expect(result.access_token).toBe("access");
    const body = fetchMock.mock.calls[0][1]?.body as URLSearchParams;
    expect(body.get("grant_type")).toBe("authorization_code");
    expect(body.get("code_verifier")).toBe("saved-verifier");
  });

  it("uses the refresh-token grant without requiring a client secret", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ access_token: "new-access", expires_in: 3600 }), { status: 200 }));
    await refreshCognitoTokens("refresh-value");
    const body = fetchMock.mock.calls[0][1]?.body as URLSearchParams;
    expect(body.get("grant_type")).toBe("refresh_token");
    expect(body.get("client_id")).toBe("public-client-id");
    expect(body.has("client_secret")).toBe(false);
  });
});
