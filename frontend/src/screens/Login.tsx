import { AuthLayout, PasswordField } from "../components/AuthLayout";
import { ArrowRight } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, Navigate } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext";
import { ApiError } from "../api/client";

export default function Login() {
  const { login, authEnabled } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const pending = useRef(false);
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);

  // Open mode (admin toggled the login page off): the login page is dead —
  // bounce straight into the app.
  if (authEnabled === false) {
    return <Navigate to="/" replace />;
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (pending.current) return;
    pending.current = true;
    setError("");
    setLoading(true);
    try {
      await login(username.trim(), password);
      if (active.current) { setPassword(""); navigate("/", { replace: true }); }
    } catch (failure) {
      if (active.current) setError(failure instanceof ApiError && failure.status === 401
        ? "Username or password is incorrect."
        : failure instanceof ApiError && failure.status === 429
          ? `Too many attempts. ${failure.retryAfter ? `Wait ${failure.retryAfter} seconds before trying again.` : "Please wait before trying again."}`
          : "Unable to sign in. Check your connection and try again.");
    } finally {
      pending.current = false;
      if (active.current) setLoading(false);
    }
  };

  return (
    <AuthLayout title="Welcome back" description="Sign in to pick up your research, leads and conversations.">
      <form onSubmit={handleSubmit} className="account-form" aria-busy={loading}>
        {error && <div id="login-error" className="account-alert" role="alert">{error}</div>}
        <div className="account-field"><label htmlFor="login-username">Username</label><input id="login-username" name="username" autoComplete="username" type="text" value={username} disabled={loading} onChange={(event) => setUsername(event.target.value)} aria-describedby={error ? "login-error" : undefined} placeholder="Your username" maxLength={100} required autoFocus /></div>
        <PasswordField id="login-password" label="Password" value={password} onChange={setPassword} autoComplete="current-password" disabled={loading} describedBy={error ? "login-error" : undefined} />
        <div className="account-form-links"><span>Ready for your next opportunity?</span><Link to="/reset-password">Forgot password?</Link></div>
        <button type="submit" disabled={loading} className="account-submit">{loading ? "Signing in…" : "Sign in"}{!loading && <ArrowRight size={17} aria-hidden="true" />}</button>
        <div className="account-form-links account-form-links-center"><span>New to LeadHunter Pro?</span><Link to="/signup">Create an account</Link></div>
      </form>
    </AuthLayout>
  );
}
