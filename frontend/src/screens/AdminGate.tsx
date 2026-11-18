import { AuthLayout, PasswordField } from "../components/AuthLayout";
import { FormEvent, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, LockKeyhole } from "lucide-react";
import { useAuth } from "../contexts/AuthContext";
import { Spinner } from "../components/StatusChip";
import { ApiError } from "../api/client";

/**
 * AdminGate — the secret /admin4269 password door.
 *
 * When login auth is OFF (the admin toggle), the site opens straight into
 * the normal user UI for everyone. The admin panel is reachable ONLY here:
 * the admin password unlocks the admin session; a wrong password leaves the
 * visitor in the normal user UI (link below).
 */
export default function AdminGate() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      // The secret URL names the account; the visitor only supplies the
      // password. The server verifies administrator access and sets the session cookie.
      await login("admin4269", password);
      if (active.current) { setPassword(""); navigate("/admin", { replace: true }); }
    } catch (failure) {
      if (active.current) setError(failure instanceof ApiError && failure.status === 401
        ? "Unable to sign in with those credentials."
        : failure instanceof ApiError && failure.status === 429
          ? `Too many attempts. ${failure.retryAfter ? `Wait ${failure.retryAfter} seconds before trying again.` : "Please wait before trying again."}`
          : "Unable to sign in. Check your connection and try again.");
    } finally {
      pending.current = false;
      if (active.current) setBusy(false);
    }
  }

  return (
    <AuthLayout title="Administrator access" description="Sign in to manage your team, workspace data and account access.">
      <form onSubmit={submit} className="account-form" aria-busy={busy}>
        <PasswordField id="admin-password" autoFocus label="Administrator password" value={password} onChange={setPassword} autoComplete="current-password" disabled={busy} describedBy={error ? "admin-signin-error" : undefined} />
        {error && <p id="admin-signin-error" className="account-alert" role="alert">{error}</p>}
        <button type="submit" disabled={busy} className="account-submit">{busy ? <Spinner /> : <LockKeyhole size={17} aria-hidden="true" />}{busy ? "Signing in…" : "Open admin workspace"}</button>
        <Link to="/" className="account-back"><ArrowLeft size={15} aria-hidden="true" />Continue to the workspace</Link>
      </form>
    </AuthLayout>
  );
}
