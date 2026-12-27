import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import * as authApi from "../api/auth";
import { setUnauthorizedHandler, tokenStore } from "../api/client";
import type { User } from "../api/types";
import { authProvider } from "./config";
import { beginCognitoLogin, cognitoLogout, exchangeCognitoCode } from "./cognito";
import { cognitoDisplayProfile } from "./display-profile";

async function loadProfile(signal?: AbortSignal): Promise<User> {
  const profile = await authApi.getMe(signal);
  return authProvider === "cognito" ? cognitoDisplayProfile(profile, tokenStore.get(), signal) : profile;
}

interface AuthState {
  user: User | null;
  /** true while a stored token is being validated on page load */
  loading: boolean;
  /** true after the server rejected the token (expired or revoked) */
  sessionExpired: boolean;
  login(email: string, password: string): Promise<void>;
  loginWithCognito(): void;
  completeCognitoLogin(code: string, state: string): Promise<void>;
  /** Creates the account, then signs in. */
  register(email: string, password: string, fullName: string): Promise<void>;
  logout(): void;
}

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState<boolean>(() => tokenStore.hasSession() || (authProvider === "cognito" && window.location.pathname === "/auth/callback"));
  const [sessionExpired, setSessionExpired] = useState(false);

  // A rejected access token ends the session; Cognito refresh is attempted in the API client first.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      tokenStore.clear();
      setUser(null);
      setSessionExpired(true);
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  // Validate a stored token once on startup.
  useEffect(() => {
    if (!tokenStore.hasSession()) { setLoading(false); return; }
    const ctrl = new AbortController();
    loadProfile(ctrl.signal)
      .then((profile) => { if (!ctrl.signal.aborted) setUser(profile); })
      .catch((e) => { if ((e as Error).name !== "AbortError") { tokenStore.clear(); setSessionExpired(true); } })
      .finally(() => { if (!ctrl.signal.aborted) setLoading(false); });
    return () => ctrl.abort();
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    const res = await authApi.login(email.trim(), password);
    tokenStore.set(res.access_token);
    setSessionExpired(false);
    setUser(res.user);
  }, []);

  const loginWithCognito = useCallback(() => {
    if (authProvider !== "cognito") throw new Error("Cognito authentication is not enabled");
    beginCognitoLogin();
  }, []);

  const completeCognitoLogin = useCallback(async (code: string, state: string) => {
    const tokens = await exchangeCognitoCode(code, state);
    tokenStore.setCognito(tokens);
    try {
      const profile = await loadProfile();
      setUser(profile);
      setSessionExpired(false);
      setLoading(false);
    } catch (error) {
      tokenStore.clear();
      throw error;
    }
  }, []);

  const register = useCallback(async (email: string, password: string, fullName: string) => {
    await authApi.register(email.trim(), password, fullName.trim());
    await login(email, password);
  }, [login]);

  const logout = useCallback(() => {
    tokenStore.clear();
    setSessionExpired(false);
    setUser(null);
    if (authProvider === "cognito") cognitoLogout();
  }, []);

  const value = useMemo(() => ({ user, loading, sessionExpired, login, loginWithCognito, completeCognitoLogin, register, logout }),
    [user, loading, sessionExpired, login, loginWithCognito, completeCognitoLogin, register, logout]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth must be used inside <AuthProvider>");
  return v;
}
