import { request } from "./client";
import type { LearnerPreferences } from "./types";

export const getPreferences = (signal?: AbortSignal) =>
  request<LearnerPreferences>("/api/v1/users/me/preferences", { signal });

export const updatePreferences = (preferences: LearnerPreferences) =>
  request<LearnerPreferences>("/api/v1/users/me/preferences", { method: "PATCH", json: preferences });
