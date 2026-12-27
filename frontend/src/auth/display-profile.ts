import type { User } from "../api/types";
import { cognitoConfig } from "./config";

const generatedId = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const text = (value: unknown): string => typeof value === "string" ? value.trim() : "";
const usable = (value: string): boolean => Boolean(value) && !value.endsWith("@cognito.local") && !generatedId.test(value);

/** Display attributes only. Backend IDs, roles and authorization remain authoritative. */
export async function cognitoDisplayProfile(user: User, accessToken: string | null, signal?: AbortSignal): Promise<User> {
  const fallback = { ...user, full_name: usable(user.full_name) ? user.full_name : usable(user.email) ? user.email : "Student" };
  if (!accessToken) return fallback;
  try {
    const response = await fetch(`${cognitoConfig.domain}/oauth2/userInfo`, {
      headers: { Authorization: `Bearer ${accessToken}` },
      signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(5000)]) : AbortSignal.timeout(5000),
      cache: "no-store",
      credentials: "omit",
    });
    if (!response.ok) return fallback;
    const info = await response.json() as Record<string, unknown>;
    const email = text(info.email);
    const name = text(info.name) || [text(info.given_name), text(info.family_name)].filter(Boolean).join(" ");
    return { ...user,
      email: usable(email) ? email : user.email,
      full_name: usable(user.full_name) && user.full_name !== user.email ? user.full_name
        : usable(name) ? name : usable(email) ? email : fallback.full_name,
    };
  } catch (error) {
    if (signal?.aborted) throw error;
    // A profile lookup failure must not invalidate a successfully authenticated session.
    return fallback;
  }
}
