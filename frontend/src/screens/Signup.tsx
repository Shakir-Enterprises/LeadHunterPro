import { AuthLayout, PasswordField } from "../components/AuthLayout";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext";
import { ArrowRight, Mail, Phone, Layers } from "lucide-react";
import type { SignupCategory } from "../types";
import { ApiError } from "../api/client";
import { passwordPolicyError } from "../lib/authSecurity";

const CATEGORY_OPTIONS: {
  value: SignupCategory;
  label: string;
  hint: string;
  icon: typeof Mail;
}[] = [
  {
    value: "emails",
    label: "Email leads",
    hint: "Company research and email outreach",
    icon: Mail,
  },
  {
    value: "phones",
    label: "Phone leads",
    hint: "Phone sheets and calling tools",
    icon: Phone,
  },
  {
    value: "both",
    label: "Both",
    hint: "One workspace for email and phone",
    icon: Layers,
  },
];

export default function Signup() {
  const { signup } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [category, setCategory] = useState<SignupCategory>("both");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const pending = useRef(false);
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (pending.current) return;
    setError("");
    const problem = passwordPolicyError(password);
    if (problem) { setError(problem); return; }
    if (password !== confirmPassword) {
      setError("Passwords do not match");
      return;
    }
    pending.current = true;
    setLoading(true);
    try {
      await signup(username.trim(), email.trim(), password, name.trim(), category);
      if (active.current) { setPassword(""); setConfirmPassword(""); navigate("/", { replace: true }); }
    } catch (failure) {
      if (active.current) setError(failure instanceof ApiError && failure.status === 429
        ? `Too many attempts. ${failure.retryAfter ? `Wait ${failure.retryAfter} seconds before trying again.` : "Please wait before trying again."}`
        : failure instanceof ApiError && [400, 409, 422].includes(failure.status)
          ? failure.message
          : "Unable to create an account. Check your connection and try again.");
    } finally {
      pending.current = false;
      if (active.current) setLoading(false);
    }
  };

  return (
    <AuthLayout title="Create your workspace" description="Set up your account and choose the prospecting tools you need.">
      <form onSubmit={handleSubmit} className="account-form" aria-busy={loading}>
        {error && <div id="signup-error" className="account-alert" role="alert">{error}</div>}
        <div className="account-form-row">
          <div className="account-field"><label htmlFor="signup-name">Full name</label><input id="signup-name" name="name" type="text" value={name} disabled={loading} maxLength={100} onChange={(event) => setName(event.target.value)} autoComplete="name" placeholder="Your name" required /></div>
          <div className="account-field"><label htmlFor="signup-username">Username</label><input id="signup-username" name="username" type="text" value={username} disabled={loading} minLength={3} maxLength={30} onChange={(event) => setUsername(event.target.value)} autoComplete="username" placeholder="Choose a username" required autoFocus /></div>
        </div>
        <div className="account-field"><label htmlFor="signup-email">Email address</label><input id="signup-email" name="email" type="email" value={email} disabled={loading} maxLength={100} onChange={(event) => setEmail(event.target.value)} autoComplete="email" placeholder="you@company.com" required /></div>
        <p id="signup-password-guidance" className="account-form-guidance">Use at least 12 characters. A longer, unique passphrase works well. Maximum 72 bytes.</p>
        <div className="account-form-row"><PasswordField id="signup-password" label="Password" value={password} onChange={setPassword} autoComplete="new-password" disabled={loading} minLength={12} maxLength={100} describedBy={error ? "signup-error signup-password-guidance" : "signup-password-guidance"} /><PasswordField id="signup-confirm-password" label="Confirm password" value={confirmPassword} onChange={setConfirmPassword} autoComplete="new-password" disabled={loading} minLength={12} maxLength={100} describedBy={error ? "signup-error" : undefined} /></div>
        <fieldset className="account-category" disabled={loading}><legend>Which leads will you work with?</legend><div className="account-category-options">{CATEGORY_OPTIONS.map(({ value, label, hint, icon: Icon }) => <label key={value} className="account-category-choice"><input type="radio" name="signup-category" value={value} checked={category === value} onChange={() => setCategory(value)} /><span><Icon size={18} aria-hidden="true" /><strong>{label}</strong><small>{hint}</small></span></label>)}</div></fieldset>
        <button type="submit" disabled={loading} className="account-submit">{loading ? "Creating account…" : "Create account"}{!loading && <ArrowRight size={17} aria-hidden="true" />}</button>
        <div className="account-form-links account-form-links-center"><span>Already have an account?</span><Link to="/login">Sign in</Link></div>
      </form>
    </AuthLayout>
  );
}
