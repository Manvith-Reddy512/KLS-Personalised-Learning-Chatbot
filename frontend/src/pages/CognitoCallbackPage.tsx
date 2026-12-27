import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { Alert, Spinner } from "../components/ui";

export default function CognitoCallbackPage() {
  const { completeCognitoLogin } = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const params = new URLSearchParams(window.location.search);
    const code = params.get("code");
    const state = params.get("state");
    const providerError = params.get("error_description") || params.get("error");
    if (providerError || !code || !state) {
      sessionStorage.removeItem("kls.cognito.pkce_verifier");
      sessionStorage.removeItem("kls.cognito.oauth_state");
      window.history.replaceState({}, document.title, window.location.pathname);
      setError(providerError || "Cognito did not return an authorization code.");
      return;
    }
    void completeCognitoLogin(code, state)
      .then(() => {
        window.history.replaceState({}, document.title, window.location.pathname);
        navigate("/", { replace: true });
      })
      .catch((reason: unknown) => {
        sessionStorage.removeItem("kls.cognito.pkce_verifier");
        sessionStorage.removeItem("kls.cognito.oauth_state");
        window.history.replaceState({}, document.title, window.location.pathname);
        setError(reason instanceof Error ? reason.message : "Sign-in failed.");
      });
  }, [completeCognitoLogin, navigate]);

  if (error) return <div className="mx-auto mt-24 max-w-md p-4"><Alert>{error}</Alert><button className="mt-4 text-indigo-600" onClick={() => navigate("/login", { replace: true })}>Return to sign in</button></div>;
  return <div className="flex h-screen items-center justify-center gap-3 text-slate-600"><Spinner /> Completing sign-in…</div>;
}
