import { AuthLayout, PasswordField } from "../components/AuthLayout";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { useAuth } from "../contexts/AuthContext";
import { passwordPolicyError, readRecoveryLink } from "../lib/authSecurity";
import { ArrowLeft, Mail } from "lucide-react";

const LINK_ERROR = "Reset link is invalid or expired. Request a new link.";

export default function ResetPassword() {
  const location = useLocation();
  const navigate = useNavigate();
  const { resetPassword } = useAuth();
  const initialRecovery = readRecoveryLink(location.search, location.hash);
  const [resetToken, setResetToken] = useState(initialRecovery.token);
  const [mode, setMode] = useState<"request" | "sent" | "reset" | "complete">(initialRecovery.tokenPresent ? "reset" : "request");
  const [email, setEmail] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState(initialRecovery.invalid ? LINK_ERROR : "");
  const [loading, setLoading] = useState(false);
  const pending = useRef(false);
  const active = useRef(true);
  const linkVersion = useRef(0);

  useLayoutEffect(() => {
    const recovery = readRecoveryLink(location.search, location.hash);
    // A new email link may navigate to this same mounted route.
    if (!recovery.tokenPresent) return;
    ++linkVersion.current;
    setResetToken(recovery.token); setNewPassword(""); setConfirmPassword("");
    setError(recovery.invalid ? LINK_ERROR : ""); setMode("reset");
    navigate({ pathname: location.pathname, search: recovery.cleanSearch, hash: recovery.cleanHash }, { replace: true });
  }, [location.pathname, location.search, location.hash, navigate]);

  useLayoutEffect(() => {
    const existing = document.querySelector<HTMLMetaElement>('meta[name="referrer"]');
    const previous = existing?.content;
    const meta = existing ?? document.createElement("meta");
    meta.name = "referrer";
    meta.content = "no-referrer";
    if (!existing) document.head.appendChild(meta);
    return () => {
      if (existing) meta.content = previous ?? "";
      else meta.remove();
    };
  }, []);

  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  function requestNewLink() {
    ++linkVersion.current;
    setResetToken(""); setNewPassword(""); setConfirmPassword(""); setError(""); setMode("request");
  }

  async function submitRequest(event: React.FormEvent) {
    event.preventDefault();
    if (pending.current || mode !== "request") return;
    const version = linkVersion.current;
    pending.current = true; setLoading(true); setError("");
    try {
      await api.forgotPassword(email.trim());
      if (active.current && version === linkVersion.current) setMode("sent");
    } catch (failure) {
      if (active.current && version === linkVersion.current) setError(failure instanceof ApiError && failure.status === 429
        ? "Too many requests. Please wait before requesting another reset link."
        : "Reset email could not be requested. Please try again, or contact your administrator.");
    } finally {
      pending.current = false;
      if (active.current) setLoading(false);
    }
  }

  async function submitReset(event: React.FormEvent) {
    event.preventDefault();
    if (pending.current || !resetToken || mode !== "reset") return;
    const version = linkVersion.current;
    const problem = passwordPolicyError(newPassword);
    if (problem) { setError(problem); return; }
    if (newPassword !== confirmPassword) { setError("Passwords do not match."); return; }
    pending.current = true; setLoading(true); setError("");
    try {
      await resetPassword(resetToken, newPassword);
      if (!active.current || version !== linkVersion.current) return;
      setResetToken(""); setNewPassword(""); setConfirmPassword(""); setMode("complete");
    } catch (failure) {
      if (!active.current || version !== linkVersion.current) return;
      if (failure instanceof ApiError && failure.status === 400) {
        setResetToken(""); setNewPassword(""); setConfirmPassword(""); setError(LINK_ERROR);
      } else if (failure instanceof ApiError && failure.status === 422) setError(failure.message || "Choose a stronger password and try again.");
      else if (failure instanceof ApiError && failure.status === 429) setError("Too many attempts. Please wait before trying again.");
      else setError("Password could not be reset. Please try again.");
    } finally {
      pending.current = false;
      if (active.current) setLoading(false);
    }
  }

  const title = mode === "sent" ? "Check your email" : mode === "complete" ? "Password updated" : "Reset your password";
  const description = mode === "reset" ? "Choose a new, unique password for your account."
    : mode === "complete" ? "Sign in with your new password to return to your workspace."
    : "Request a secure reset link using the email address on your account.";

  return (
    <AuthLayout title={title} description={description}>
      <form onSubmit={mode === "reset" ? submitReset : submitRequest} className="account-form" aria-busy={loading}>
        {error && <div id="reset-error" className="account-alert" role="alert">{error}</div>}
        {mode === "request" && <>
          <div className="account-field"><label htmlFor="reset-email">Account email address</label><input id="reset-email" name="email" type="email" autoComplete="email" inputMode="email" value={email} disabled={loading} onChange={(event) => setEmail(event.target.value)} aria-describedby={error ? "reset-error" : undefined} placeholder="you@company.com" maxLength={254} required autoFocus /></div>
          <button type="submit" disabled={loading} className="account-submit">{loading ? "Requesting link…" : "Send reset link"}{!loading && <Mail size={17} aria-hidden="true" />}</button>
          <p className="account-form-guidance">The link expires after 15 minutes and can be used once.</p>
        </>}
        {mode === "sent" && <>
          <div className="account-alert account-alert-success" role="status">If an account uses that email address, a reset link will arrive shortly. Check your spam folder too.</div>
          <button type="button" className="account-back" onClick={requestNewLink}>Use a different email address</button>
        </>}
        {mode === "reset" && (resetToken ? <>
          <p id="reset-password-guidance" className="account-form-guidance">Use at least 12 characters. A longer, unique passphrase works well. Maximum 72 bytes.</p>
          <PasswordField id="reset-new-password" autoFocus label="New password" value={newPassword} onChange={setNewPassword} autoComplete="new-password" minLength={12} maxLength={100} disabled={loading} describedBy={error ? "reset-error reset-password-guidance" : "reset-password-guidance"} />
          <PasswordField id="reset-confirm-password" label="Confirm new password" value={confirmPassword} onChange={setConfirmPassword} autoComplete="new-password" minLength={12} maxLength={100} disabled={loading} describedBy={error ? "reset-error" : undefined} />
          <button type="submit" disabled={loading} className="account-submit">{loading ? "Updating password…" : "Update password"}</button>
          <button type="button" disabled={loading} className="account-back" onClick={requestNewLink}>Request a new reset link</button>
        </> : <button type="button" className="account-submit" onClick={requestNewLink}>Request a new reset link</button>)}
        {mode === "complete" && <div className="account-alert account-alert-success" role="status">Your password has been updated and existing sessions have been signed out.</div>}
        <Link to="/login" className="account-back"><ArrowLeft size={15} aria-hidden="true" />Back to sign in</Link>
      </form>
    </AuthLayout>
  );
}
