import { request } from "./client";
import type { TokenResponse, User } from "./types";

export const login = (email: string, password: string) =>
  request<TokenResponse>("/api/v1/auth/login", { method: "POST", json: { email, password }, auth: false });

export const register = (email: string, password: string, full_name: string) =>
  request<User>("/api/v1/auth/register", { method: "POST", json: { email, password, full_name }, auth: false });

export const getMe = (signal?: AbortSignal) => request<User>("/api/v1/users/me", { signal });
