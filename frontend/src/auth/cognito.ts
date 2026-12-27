import { cognitoConfig } from "./config";

const VERIFIER_KEY = "kls.cognito.pkce_verifier";
const STATE_KEY = "kls.cognito.oauth_state";

function base64Url(bytes: Uint8Array): string {
  let binary = "";
  bytes.forEach((byte) => { binary += String.fromCharCode(byte); });
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function randomValue(size = 32): string {
  return base64Url(crypto.getRandomValues(new Uint8Array(size)));
}

async function challengeFor(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return base64Url(new Uint8Array(digest));
}

export interface CognitoTokens {
  access_token: string;
  expires_in: number;
  refresh_token?: string;
  id_token?: string;
  token_type?: string;
}

export function beginCognitoLogin(): void {
  const verifier = randomValue(64);
  const state = randomValue(32);
  sessionStorage.setItem(VERIFIER_KEY, verifier);
  sessionStorage.setItem(STATE_KEY, state);
  void challengeFor(verifier).then((challenge) => {
    const authorize = new URL(`${cognitoConfig.domain}/oauth2/authorize`);
    authorize.search = new URLSearchParams({
      response_type: "code",
      client_id: cognitoConfig.clientId,
      redirect_uri: cognitoConfig.redirectUri,
      scope: cognitoConfig.scopes.join(" "),
      code_challenge_method: "S256",
      code_challenge: challenge,
      state,
    }).toString();
    window.location.assign(authorize.toString());
  });
}

export async function exchangeCognitoCode(code: string, returnedState: string): Promise<CognitoTokens> {
  const verifier = sessionStorage.getItem(VERIFIER_KEY);
  const expectedState = sessionStorage.getItem(STATE_KEY);
  sessionStorage.removeItem(VERIFIER_KEY);
  sessionStorage.removeItem(STATE_KEY);
  if (!verifier || !expectedState || returnedState !== expectedState) {
    throw new Error("Cognito sign-in could not be verified. Please try again.");
  }
  const body = new URLSearchParams({
    grant_type: "authorization_code",
    client_id: cognitoConfig.clientId,
    code,
    redirect_uri: cognitoConfig.redirectUri,
    code_verifier: verifier,
  });
  return postToken(body);
}

async function postToken(body: URLSearchParams): Promise<CognitoTokens> {
  const response = await fetch(`${cognitoConfig.domain}/oauth2/token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body,
  });
  if (!response.ok) throw new Error("Cognito authentication failed. Please sign in again.");
  const tokens = await response.json() as CognitoTokens;
  if (!tokens.access_token || !Number.isFinite(tokens.expires_in)) {
    throw new Error("Cognito returned an incomplete token response.");
  }
  return tokens;
}

export async function refreshCognitoTokens(refreshToken: string): Promise<CognitoTokens> {
  return postToken(new URLSearchParams({
    grant_type: "refresh_token",
    client_id: cognitoConfig.clientId,
    refresh_token: refreshToken,
  }));
}

export function cognitoLogout(): void {
  const logout = new URL(`${cognitoConfig.domain}/logout`);
  logout.search = new URLSearchParams({
    client_id: cognitoConfig.clientId,
    logout_uri: cognitoConfig.logoutUri,
  }).toString();
  window.location.assign(logout.toString());
}
