export type AuthProvider = "local" | "cognito";

const rawProvider = (import.meta.env.VITE_AUTH_PROVIDER as string | undefined)?.trim().toLowerCase() || "local";
if (rawProvider !== "local" && rawProvider !== "cognito") {
  throw new Error("VITE_AUTH_PROVIDER must be 'local' or 'cognito'");
}

export const authProvider: AuthProvider = rawProvider;

function required(name: string, value: string | undefined): string {
  const result = value?.trim();
  if (!result) throw new Error(`${name} is required when VITE_AUTH_PROVIDER=cognito`);
  return result;
}

const cognitoDomain = (import.meta.env.VITE_COGNITO_DOMAIN as string | undefined)?.trim().replace(/\/$/, "");
const cognitoClientId = (import.meta.env.VITE_COGNITO_CLIENT_ID as string | undefined)?.trim();
const cognitoRedirectUri = (import.meta.env.VITE_COGNITO_REDIRECT_URI as string | undefined)?.trim();
const cognitoLogoutUri = (import.meta.env.VITE_COGNITO_LOGOUT_URI as string | undefined)?.trim();

if (authProvider === "cognito") {
  required("VITE_COGNITO_DOMAIN", cognitoDomain);
  required("VITE_COGNITO_CLIENT_ID", cognitoClientId);
  required("VITE_COGNITO_REDIRECT_URI", cognitoRedirectUri);
  required("VITE_COGNITO_LOGOUT_URI", cognitoLogoutUri);
}

const browserOrigin = typeof window !== "undefined" ? window.location.origin : "http://localhost";

export const cognitoConfig = {
  domain: cognitoDomain ?? "",
  clientId: cognitoClientId ?? "",
  redirectUri: cognitoRedirectUri ?? `${browserOrigin}/auth/callback`,
  logoutUri: cognitoLogoutUri ?? `${browserOrigin}/login`,
  scopes: ((import.meta.env.VITE_COGNITO_SCOPES as string | undefined) || "openid email profile")
    .split(/\s+/).filter(Boolean),
};
