import { afterEach, describe, expect, it, vi } from "vitest";

vi.stubEnv("VITE_AUTH_PROVIDER", "local");
vi.stubEnv("VITE_COGNITO_DOMAIN", "https://kls-test.auth.ap-south-2.amazoncognito.com");
const { cognitoDisplayProfile } = await import("./display-profile");
const id = "046684b8-00b1-701e-3c9c-57dd95746ea3";
const user = { id: "stable-account-id", email: `${id}@cognito.local`, full_name: `${id}@cognito.local`, role: "student" as const, created_at: "2026-12-01" };
afterEach(() => vi.restoreAllMocks());

describe("Cognito display profile", () => {
  it("uses the real email when Cognito has no display name and preserves account identity", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ email: "student@example.com" })));
    expect(await cognitoDisplayProfile(user, "access")).toEqual({ ...user, email: "student@example.com", full_name: "student@example.com" });
  });
  it("prefers the Cognito name over the technical username", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ name: "Manvith Student", email: "student@example.com" })));
    expect((await cognitoDisplayProfile({ ...user, full_name: id }, "access")).full_name).toBe("Manvith Student");
  });
  it("retains an explicitly saved display name", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ name: "Provider Name", email: "student@example.com" })));
    expect((await cognitoDisplayProfile({ ...user, full_name: "My chosen name" }, "access")).full_name).toBe("My chosen name");
  });
  it("does not break sign-in or expose generated identifiers when lookup fails", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("network unavailable"));
    expect((await cognitoDisplayProfile(user, "access")).full_name).toBe("Student");
  });
  it("ignores identity and privilege fields returned by userInfo", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ email: "student@example.com", id: "other-id", role: "admin" })));
    const result = await cognitoDisplayProfile(user, "access");
    expect(result.id).toBe(user.id);
    expect(result.role).toBe("student");
    expect(fetchMock.mock.calls[0][0]).toBe("https://kls-test.auth.ap-south-2.amazoncognito.com/oauth2/userInfo");
  });
});
