import { useEffect, useRef, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { LayoutDashboard, Building2, Users, Search, History, Settings, ShieldCheck, LogOut, Send, Phone, Briefcase, Mail, MailCheck, Menu, X, Plus, Layers3, Compass } from "lucide-react";
import { useAuth } from "../contexts/AuthContext";
import { canSeeEmails, canSeePhones } from "../lib/verticals";

const ITEMS = [
  { to: "/", label: "Overview", icon: LayoutDashboard, section: "Workspace", end: true },
  { to: "/research", label: "Research", icon: Search, section: "Prospecting" },
  { to: "/phones", label: "Phone workspace", icon: Phone, section: "" },
  { to: "/leads", label: "Companies", icon: Building2, section: "" },
  { to: "/contacts", label: "Contacts", icon: Users, section: "" },
  { to: "/linkedin", label: "LinkedIn", icon: Briefcase, section: "" },
  { to: "/campaigns", label: "Campaigns", icon: Send, section: "Outreach" },
  { to: "/email", label: "Inbox", icon: Mail, section: "" },
  { to: "/email-history", label: "Email activity", icon: MailCheck, section: "" },
  { to: "/history", label: "Research history", icon: History, section: "Manage" },
  { to: "/settings", label: "Settings", icon: Settings, section: "" },
  { to: "/admin", label: "Administration", icon: ShieldCheck, section: "" },
];

export default function WorkspaceNavigation() {
  const { user, logout, tenantMode, tenants, activeTenantId } = useAuth();
  const [open, setOpen] = useState(false);
  const drawer = useRef<HTMLDialogElement>(null);
  const location = useLocation();
  const emails = canSeeEmails(user?.category, user?.is_admin, Boolean(user));
  const phones = canSeePhones(user?.category, user?.is_admin, Boolean(user));
  const nav = ITEMS.filter(item => item.to === "/phones" ? phones : item.to === "/admin" ? Boolean(user?.is_admin) : emails);
  const workspaceName = tenantMode ? tenants.find(t => t.id === activeTenantId)?.name || "Your workspace" : "Sales workspace";
  const displayName = user?.name || user?.username || "Open access";
  useEffect(() => { setOpen(false); }, [location.pathname, location.search]);
  useEffect(() => { if (open && !drawer.current?.open) drawer.current?.showModal(); else if (!open) drawer.current?.close(); }, [open]);
  useEffect(() => {
    const desktop = matchMedia("(min-width: 1024px)");
    const close = () => { if (desktop.matches) setOpen(false); };
    desktop.addEventListener("change", close);
    return () => desktop.removeEventListener("change", close);
  }, []);

  function rail(mobile = false) {
    return <aside className={`workspace-sidebar ${mobile ? "mobile-rail" : "desktop-rail"}`} aria-label="Workspace navigation">
      <div className="brand-lockup"><NavLink to={emails ? "/" : "/phones"} className="flex items-center gap-2.5" aria-label="LeadHunter Pro home">
        <img className="brand-icon" src="/leadhunter-mark.svg" alt="" width={34} height={34} />
        <div><div className="brand-name" translate="no">LeadHunter<span> Pro</span></div><div className="brand-subtitle">Sales intelligence, connected.</div></div>
      </NavLink>{mobile && <button type="button" aria-label="Close navigation" className="ml-auto text-slate-300 p-2" onClick={() => setOpen(false)}><X size={18} aria-hidden="true" /></button>}</div>
      <div className="workspace-switcher"><span className="workspace-switcher-icon"><Layers3 size={15} aria-hidden="true" /></span><div className="min-w-0"><strong className="truncate">{workspaceName}</strong><small>{user?.is_admin ? "Administrator workspace" : "Your prospecting workspace"}</small></div></div>
      {emails && <NavLink to="/research" className="sidebar-create"><Plus size={15} aria-hidden="true" /> New research</NavLink>}
      <nav>{nav.map(({ to, label, icon: Icon, section, end }) => <div key={to}>
        {section && <p className="nav-section-label">{section}</p>}
        <NavLink to={to} end={end} className="sidebar-link"><Icon size={17} strokeWidth={1.7} aria-hidden="true" />{label}</NavLink>
      </div>)}</nav>
      <div className="sidebar-footer">
        <div className="rail-guide"><Compass size={18} color="#b5a6fa" aria-hidden="true" /><p>One workspace. Better leads.</p><span>From the first company search to your next conversation.</span></div>
        <div className="rail-account"><span className="rail-avatar">{displayName.slice(0, 2).toUpperCase()}</span><div><strong title={displayName}>{displayName}</strong><small>{user?.is_admin ? "Administrator" : "Sales team"}</small></div>{user && <button type="button" onClick={logout} aria-label="Sign out" title="Sign out"><LogOut size={15} aria-hidden="true" /></button>}</div>
      </div>
    </aside>;
  }
  return <>{rail()}<button type="button" className="mobile-nav-toggle" aria-label="Open navigation" aria-expanded={open} onClick={() => setOpen(true)}><Menu size={19} aria-hidden="true" /></button><dialog ref={drawer} className="navigation-drawer" aria-label="Navigation" onCancel={() => setOpen(false)} onClick={e => { if (e.target === drawer.current) setOpen(false); }}>{rail(true)}</dialog></>;
}
