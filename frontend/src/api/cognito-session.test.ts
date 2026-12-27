import { afterEach, describe, expect, it, vi } from "vitest";

const session = new Map<string, string>();
const local = new Map<string, string>();
const storage = (map: Map<string, string>) => ({
  getItem: (key: string) => map.get(key) ?? null,
  setItem: (key: string, value: string) => map.set(key, value),
  removeItem: (key: string) => map.delete(key),
});
Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: storage(session) });
Object.defineProperty(globalThis, "localStorage", { configurable: true, value: storage(local) });
vi.stubEnv("VITE_AUTH_PROVIDER", "cognito");
vi.stubEnv("VITE_COGNITO_DOMAIN", "https://kls-test.auth.ap-south-2.amazoncognito.com");
vi.stubEnv("VITE_COGNITO_CLIENT_ID", "public-client-id");
vi.stubEnv("VITE_COGNITO_REDIRECT_URI", "http://localhost:5173/auth/callback");
vi.stubEnv("VITE_COGNITO_LOGOUT_URI", "http://localhost:5173/login");

const { authenticatedFetch, tokenStore } = await import("./client");

afterEach(() => { session.clear(); local.clear(); vi.restoreAllMocks(); vi.unstubAllEnvs(); });

describe("Cognito API session", () => {
  it("stores Cognito tokens in tab session storage, not local storage", () => {
    tokenStore.setCognito({ access_token: "access-only", refresh_token: "refresh-only", expires_in: 3600 });
    expect(session.get("kls.cognito.access_token")).toBe("access-only");
    expect(session.get("kls.cognito.refresh_token")).toBe("refresh-only");
    expect(local.size).toBe(0);
  });

  it("refreshes an expired access token and retries a protected request once", async () => {
    tokenStore.setCognito({ access_token: "old-access", refresh_token: "refresh-only", expires_in: 3600 });
    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response("", { status: 401 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ access_token: "fresh-access", expires_in: 3600 }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));

    const response = await authenticatedFetch("https://kls.local/api/v1/users/me");
    expect(response.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(3);
    const retryHeaders = new Headers(fetchMock.mock.calls[2][1]?.headers);
    expect(retryHeaders.get("Authorization")).toBe("Bearer fresh-access");
    expect(session.get("kls.cognito.refresh_token")).toBe("refresh-only");
  });

  it("clears a Cognito session when refresh fails", async () => {
    tokenStore.setCognito({ access_token: "expired-access", refresh_token: "bad-refresh", expires_in: 0 });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("{}", { status: 400 }));
    await expect(authenticatedFetch("https://kls.local/api/v1/users/me")).rejects.toThrow(/session has expired/i);
    expect(session.has("kls.cognito.access_token")).toBe(false);
    expect(session.has("kls.cognito.refresh_token")).toBe(false);
  });
});
