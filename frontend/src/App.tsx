import WorkspaceFrame from "./components/WorkspaceFrame";
import { lazy, Suspense } from "react";
import { RouteLoading } from "./components/WorkspaceUi";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
const Dashboard = lazy(() => import("./screens/Dashboard"));
const Execute = lazy(() => import("./screens/Execute"));
const Leads = lazy(() => import("./screens/Leads"));
const Contacts = lazy(() => import("./screens/Contacts"));
const Campaigns = lazy(() => import("./screens/Campaigns"));
const EmailHistory = lazy(() => import("./screens/EmailHistory"));
const EmailInbox = lazy(() => import("./screens/EmailInbox"));
const LeadDetail = lazy(() => import("./screens/LeadDetail"));
const History = lazy(() => import("./screens/History"));
const Settings = lazy(() => import("./screens/Settings"));
const Admin = lazy(() => import("./screens/Admin"));
const AdminGate = lazy(() => import("./screens/AdminGate"));
const Login = lazy(() => import("./screens/Login"));
const Signup = lazy(() => import("./screens/Signup"));
const Phones = lazy(() => import("./screens/Phones"));
const LinkedIn = lazy(() => import("./screens/LinkedIn"));
const ResetPassword = lazy(() => import("./screens/ResetPassword"));
const PrivacyPolicy = lazy(() => import("./screens/Legal").then(m => ({ default: m.PrivacyPolicy })));
const TermsOfService = lazy(() => import("./screens/Legal").then(m => ({ default: m.TermsOfService })));
import { useAuth } from "./contexts/AuthContext";
import { canSeeEmails, canSeePhones, isPhoneOnly } from "./lib/verticals";

// h-screen (a FIXED height), not min-h-screen: with a minimum the shell grew with
// its content, <main> never got a bounded height, and its overflow-y-auto did
// nothing — the window scrolled instead. That left the scroll container ambiguous
// and broke scroll restoration. Now the shell is exactly the viewport, the
// sidebar/topbar stay put, and <main> is the one real scroller. `min-h-0` on the
// flex children lets them shrink: flex items default to min-height:auto and will
// otherwise refuse to scroll.
export default function App() {
  const { user, token, loading, authEnabled, tenantMode, activeTenantId,
    tenantError, sessionError, retrySession, logout } = useAuth();
  const location = useLocation();

  // Recovery remains reachable with an expired/current session and in open mode.
  if (location.pathname.replace(/\/+$/, "") === "/reset-password") {
    return <Suspense fallback={<RouteLoading />}><ResetPassword /></Suspense>;
  }

  // While checking auth state, show nothing (prevents flash)
  if (loading) {
    return (
      <div className="h-screen w-full flex items-center justify-center bg-canvas">
        <RouteLoading />
      </div>
    );
  }

  if (sessionError) {
    return <main className="h-screen w-full flex flex-col items-center justify-center gap-4 bg-canvas px-6 text-center text-slate-200">
      <h1 className="text-xl font-semibold">Session could not be verified</h1>
      <p role="alert" className="max-w-md text-sm text-slate-400">{sessionError}</p>
      <button type="button" onClick={retrySession} className="primary-action">Check session again</button>
      {user && <button type="button" onClick={logout} className="directory-secondary-action">Try signing out</button>}
    </main>;
  }

  // Not logged in — only show auth pages
  if (!token || !user) {
    const phonesVisible = canSeePhones(null, false, false); // open mode: shared account
    // Login auth is OFF (the admin toggle): the site opens straight into the
    // normal user UI. The admin panel is reachable ONLY through the secret
    // /admin4269 password gate.
    if (authEnabled === false) {
      return (
        <WorkspaceFrame>
              <Suspense fallback={<RouteLoading />}><Routes>
                <Route path="/admin4269" element={<AdminGate />} />
                <Route path="/" element={<Dashboard />} />
                <Route path="/research" element={<Execute />} />
                {phonesVisible && <Route path="/phones" element={<Phones />} />}
                {/* P4: the LinkedIn byproduct lane — every account, no gate. */}
                <Route path="/linkedin" element={<LinkedIn />} />
                <Route path="/leads" element={<Leads />} />
                <Route path="/contacts" element={<Contacts />} />
                <Route path="/campaigns" element={<Campaigns />} />
                <Route path="/email-history" element={<EmailHistory />} />
                {/* Phase E7: the connected Gmail's mail inside the app. */}
                <Route path="/email" element={<EmailInbox />} />
                <Route path="/leads/:email" element={<LeadDetail />} />
                <Route path="/history" element={<History />} />
                <Route path="/settings" element={<Settings />} />
                {/* The login pages are OFF in open mode — they just bounce
                    back into the app. */}
                <Route path="/login" element={<Navigate to="/" replace />} />
                <Route path="/signup" element={<Navigate to="/" replace />} />
                {/* Public legal pages (E6 Google verification — reachable
                    without a session, from any branch). */}
                <Route path="/privacy" element={<PrivacyPolicy embedded />} />
                <Route path="/terms" element={<TermsOfService embedded />} />
                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes></Suspense></WorkspaceFrame>
      );
    }

    return (
      <Suspense fallback={<RouteLoading />}><Routes>
        <Route path="/admin4269" element={<AdminGate />} />
        <Route path="/login" element={<Login />} />
        <Route path="/signup" element={<Signup />} />
        {/* Public legal pages (E6 Google verification). */}
        <Route path="/privacy" element={<PrivacyPolicy />} />
        <Route path="/terms" element={<TermsOfService />} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes></Suspense>
    );
  }

  if (tenantMode && !activeTenantId) {
    return (
      <div className="h-screen w-full flex flex-col items-center justify-center gap-4 bg-canvas text-slate-200">
        <p>{tenantError || "No active workspace is assigned to this account."}</p>
        <button type="button" onClick={logout} className="rounded-lg bg-indigo-600 px-4 py-2 text-white">Sign out</button>
      </div>
    );
  }

  // Logged in — normal app shell
  // P3: the Phones route exists only for accounts whose category includes
  // phones (phones | both) or the admin — the nav link uses the same rule.
  const phonesVisible = canSeePhones(user.category, user.is_admin, true);
  const emailsVisible = canSeeEmails(user.category, user.is_admin, true);
  const phoneOnly = isPhoneOnly(user.category, user.is_admin, true);
  return (
    <WorkspaceFrame>
          <Suspense fallback={<RouteLoading />}><Routes>
            <Route path="/" element={phoneOnly ? <Navigate to="/phones" replace /> : <Dashboard />} />
            {emailsVisible && <Route path="/research" element={<Execute />} />}
            {phonesVisible && <Route path="/phones" element={<Phones />} />}
            {/* P4: the LinkedIn byproduct lane — every authenticated account,
                no signup-category gate (matches the backend's user gate). */}
            {emailsVisible && <Route path="/linkedin" element={<LinkedIn />} />}
            {emailsVisible && <Route path="/leads" element={<Leads />} />}
            {emailsVisible && <Route path="/contacts" element={<Contacts />} />}
            {emailsVisible && <Route path="/campaigns" element={<Campaigns />} />}
            {emailsVisible && <Route path="/email-history" element={<EmailHistory />} />}
            {/* Phase E7: the connected Gmail's mail inside the app. */}
            {emailsVisible && <Route path="/email" element={<EmailInbox />} />}
            {emailsVisible && <Route path="/leads/:email" element={<LeadDetail />} />}
            {emailsVisible && <Route path="/history" element={<History />} />}
            {emailsVisible && <Route path="/settings" element={<Settings />} />}
            {/* The secret gate doubles as an admin-login shortcut for a
                session that's already admin. */}
            <Route path="/admin4269" element={<Navigate to="/admin" replace />} />
            {user.is_admin && <Route path="/admin" element={<Admin />} />}
            {/* Public legal pages (E6 Google verification). */}
            <Route path="/privacy" element={<PrivacyPolicy embedded />} />
            <Route path="/terms" element={<TermsOfService embedded />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes></Suspense></WorkspaceFrame>
  );
}
