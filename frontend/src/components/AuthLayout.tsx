import { useId, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight, Building2, Check, Eye, EyeOff, MapPin, Phone, Search } from "lucide-react";
import "../styles/account.css";

/** Shared visual frame; each screen keeps ownership of its own form and actions. */
export function AuthLayout({ title, description, children }: {
  title: string;
  description: string;
  children: ReactNode;
}) {
  const headingId = useId();
  return (
    <div className="account-entry">
      <header className="account-entry-header">
        <Link to="/login" className="account-brand" aria-label="LeadHunter Pro home">
          <span className="account-brand-mark"><Search size={22} strokeWidth={2.5} aria-hidden="true" /></span>
          <span>LeadHunter<span className="account-brand-pro">Pro</span></span>
        </Link>
        <span className="account-entry-product">The construction sales workspace</span>
      </header>
      <div className="account-entry-body">
      <aside className="account-story" aria-labelledby={headingId}>
        <div className="account-story-content">
          <h2 id={headingId}>Good work starts with the right company.</h2>
          <p className="account-story-description">Find contractors in your market. Keep the evidence, the people and your next conversation at the same desk.</p>
          <div className="account-fieldwork" aria-label="Construction prospecting workflow illustration">
            <div className="account-fieldwork-map" aria-hidden="true">
              <svg viewBox="0 0 520 240" fill="none"><path d="M-20 46H540M-20 94H540M-20 142H540M-20 190H540M44-20V260M116-20V260M188-20V260M260-20V260M332-20V260M404-20V260M476-20V260" stroke="currentColor" strokeWidth="1"/><path d="M45 191L116 141L187 142L258 95L330 96L403 46L475 48" stroke="currentColor" strokeWidth="3" strokeDasharray="6 7"/><rect x="76" y="45" width="51" height="46" rx="4"/><rect x="181" y="161" width="58" height="51" rx="4"/><rect x="323" y="123" width="49" height="46" rx="4"/><rect x="429" y="69" width="47" height="60" rx="4"/></svg>
              <span className="account-map-pin map-pin-one"><Building2 size={21} /></span>
              <span className="account-map-pin map-pin-two"><MapPin size={21} /></span>
              <span className="account-map-pin map-pin-three"><Phone size={21} /></span>
            </div>
            <ol className="account-workflow-steps">
              <li><Search size={18} aria-hidden="true" /><div><strong>Choose a market</strong><span>Trade, location and company research.</span></div></li>
              <li><Check size={18} aria-hidden="true" /><div><strong>Review your prospects</strong><span>Public evidence beside each company.</span></div></li>
              <li><ArrowUpRight size={18} aria-hidden="true" /><div><strong>Move the conversation forward</strong><span>Calls, notes and prepared outreach.</span></div></li>
            </ol>
          </div>
        </div>
        <p className="account-story-footer">Built for the people who build relationships in construction.</p>
      </aside>
      <main className="account-form-side">
        <div className="account-form-content">
          <header className="account-form-heading"><h1>{title}</h1><p>{description}</p></header>
          {children}
          <nav className="account-legal" aria-label="Legal information"><Link to="/privacy">Privacy policy</Link><Link to="/terms">Terms of service</Link></nav>
        </div>
      </main>
      </div>
    </div>
  );
}

export function PasswordField({ id, label, value, onChange, autoComplete, describedBy, autoFocus, disabled, minLength, maxLength }: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  autoComplete: "current-password" | "new-password";
  describedBy?: string;
  autoFocus?: boolean;
  disabled?: boolean;
  minLength?: number;
  maxLength?: number;
}) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="account-field">
      <label htmlFor={id}>{label}</label>
      <div className="account-password">
        <input id={id} name={id} type={visible ? "text" : "password"} value={value} onChange={(event) => onChange(event.target.value)} autoComplete={autoComplete} aria-describedby={describedBy} autoFocus={autoFocus} disabled={disabled} minLength={minLength} maxLength={maxLength} required />
        <button type="button" disabled={disabled} aria-label={visible ? `Hide ${label.toLowerCase()}` : `Show ${label.toLowerCase()}`} aria-pressed={visible} onClick={() => setVisible((current) => !current)}>{visible ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}</button>
      </div>
    </div>
  );
}
