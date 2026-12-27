import { useState, type FormEvent, type ReactNode } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { errorMessage } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { authProvider } from "../auth/config";
import { Alert, Button, Field } from "../components/ui";
import { validateEmail, validatePassword } from "../lib/validation";

function Shell({ title, subtitle, children, footer }: { title: string; subtitle: string; children: ReactNode; footer: ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-gradient-to-br from-indigo-50 to-slate-100 p-4">
      <div className="w-full max-w-sm">
        <div className="mb-6 text-center">
          <div className="text-3xl">📚</div>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight">{title}</h1>
          <p className="mt-1 text-sm text-slate-500">{subtitle}</p>
        </div>
        <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">{children}</div>
        <p className="mt-4 text-center text-sm text-slate-500">{footer}</p>
      </div>
    </div>
  );
}

export function LoginPage() {
  const { user, login, loginWithCognito, sessionExpired } = useAuth();
  const navigate = useNavigate();
  const from = (useLocation().state as { from?: string } | null)?.from ?? "/";
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (user) return <Navigate to={from} replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (validateEmail(email)) return setError(validateEmail(email));
    if (!password) return setError("Enter your password");
    setBusy(true);
    try { await login(email, password); navigate(from, { replace: true }); }
    catch (err) { setError(errorMessage(err)); setBusy(false); }
  };

  return (
    <Shell title="Welcome back" subtitle="Sign in to your study workspace"
      footer={authProvider === "local" ? <>New here? <Link to="/register" className="font-medium text-indigo-600 hover:underline">Create an account</Link></> : <>Secure sign-in powered by Amazon Cognito</>}>
      {authProvider === "cognito" ? <div className="space-y-4">
        {sessionExpired && <Alert kind="info">Your session expired. Please sign in again.</Alert>}
        {error && <Alert>{error}</Alert>}
        <Button type="button" className="w-full" onClick={loginWithCognito}>Continue with Cognito</Button>
      </div> : <form onSubmit={submit} className="space-y-4" noValidate>
        {sessionExpired && <Alert kind="info">Your session expired. Please sign in again.</Alert>}
        {error && <Alert>{error}</Alert>}
        <Field label="Email" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus />
        <Field label="Password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        <Button type="submit" loading={busy} className="w-full">Sign in</Button>
      </form>}
    </Shell>
  );
}

export function RegisterPage() {
  const { user, register } = useAuth();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<{ name?: string; email?: string; password?: string }>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (user) return <Navigate to="/" replace />;
  if (authProvider === "cognito") return <Navigate to="/login" replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const next = {
      name: name.trim() ? undefined : "Enter your name",
      email: validateEmail(email) ?? undefined,
      password: validatePassword(password) ?? undefined,
    };
    setErrors(next);
    if (next.name || next.email || next.password) return;
    setBusy(true);
    try { await register(email, password, name); navigate("/", { replace: true }); }
    catch (err) { setError(errorMessage(err)); setBusy(false); }
  };

  return (
    <Shell title="Create your account" subtitle="Upload your notes and ask questions about them"
      footer={<>Already registered? <Link to="/login" className="font-medium text-indigo-600 hover:underline">Sign in</Link></>}>
      <form onSubmit={submit} className="space-y-4" noValidate>
        {error && <Alert>{error}</Alert>}
        <Field label="Full name" autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} error={errors.name} autoFocus />
        <Field label="Email" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} error={errors.email} />
        <Field label="Password" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} error={errors.password} />
        <p className="text-xs text-slate-500">At least 8 characters with a letter and a digit.</p>
        <Button type="submit" loading={busy} className="w-full">Create account</Button>
      </form>
    </Shell>
  );
}
