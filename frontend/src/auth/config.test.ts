import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

describe("authentication provider configuration", () => {
  it("keeps the existing local user-service authentication as the default", async () => {
    vi.stubEnv("VITE_AUTH_PROVIDER", "local");
    const config = await import("./config");
    expect(config.authProvider).toBe("local");
  });

  it("requires public Cognito Hosted UI configuration when Cognito is selected", async () => {
    vi.stubEnv("VITE_AUTH_PROVIDER", "cognito");
    await expect(import("./config")).rejects.toThrow(/VITE_COGNITO_DOMAIN is required/i);
  });
});
